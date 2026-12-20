"""Tests of autocue.ensemble: blend arithmetic, the recipe, EnsembleModel and the CV rebuild."""

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np
import pytest
from test_dataset import bar_ms, make_folds, make_record, write_features

from autocue.dataset import Dataset, TrackData, TrackInput
from autocue.decode import DecodeParams
from autocue.ensemble import NAMED_ONLY, RECIPE, RECIPE_FILE, Component, EnsembleModel, blend, blend_experiments
from autocue.predict import load_production, propose, save_production
from autocue.probs import probs_path, read_probs, run_cv_probs, write_probs


@dataclass(frozen=True)
class FakeConfig:
    level: float = 0.1  # probability put into every column
    peak_row: int = 16
    columns: tuple[int, ...] = (0, 1, 2, 3)


class FakeModel:
    """Constant probabilities plus the share of cue bars seen in fit() on peak_row."""

    def __init__(self, config: FakeConfig = FakeConfig(), seed: int = 0) -> None:
        self.config, self.seed = config, seed
        self.cue_share: float | None = None

    def fit(self, train: Sequence[TrackData]) -> None:
        self.cue_share = float(np.mean(np.concatenate([t.y_cue for t in train])))

    def predict_proba(self, track: TrackInput) -> np.ndarray:
        if self.cue_share is None:
            raise RuntimeError("not fitted")
        p = np.zeros((track.n_bars, 4))
        p[:, list(self.config.columns)] = self.config.level
        p[self.config.peak_row, 0] += self.cue_share + 0.01 * self.seed
        return p

    def save(self, path: Path) -> None:
        state = {"config": asdict(self.config), "seed": self.seed, "cue_share": self.cue_share}
        Path(path).write_text(json.dumps(state), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "FakeModel":
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        config = FakeConfig(**{k: tuple(v) if isinstance(v, list) else v for k, v in state["config"].items()})
        model = cls(config, state["seed"])
        model.cue_share = state["cue_share"]
        return model


def _fake(name: str, weights: tuple[float, ...] = (1.0, 1.0, 1.0, 1.0), seed: int = 0, **config: object) -> Component:
    return Component(name, __name__, "FakeModel", "FakeConfig", config=dict(config), seed=seed, weights=weights, experiment=name)


@pytest.fixture
def cv_dataset(tmp_path: Path) -> Dataset:
    """15 CV tracks (3 per fold) with features."""
    records, fold_of = [], {}
    for i in range(15):
        tid = f"t{i:02d}"
        records.append(make_record(tid, [(bar_ms(16), ""), (bar_ms(60 + i), "last 32")]))
        fold_of[tid] = i % 5
    features_dir = tmp_path / "features"
    for record in records:
        write_features(features_dir, record)
    return Dataset(records, make_folds(fold_of), features_dir=features_dir)


def test_blend_is_the_per_column_mean() -> None:
    a = np.array([[0.2, 0.4, 0.0, 0.1]])
    b = np.array([[0.4, 0.0, 0.2, 0.3]])
    np.testing.assert_allclose(blend([a, b], [(1, 1, 1, 1), (1, 1, 1, 1)]), [[0.3, 0.2, 0.1, 0.2]], atol=1e-6)


def test_weights_are_normalised_per_column() -> None:
    a = np.array([[0.3, 0.6, 0.0, 0.0]])
    b = np.array([[0.0, 0.0, 0.3, 0.2]])
    out = blend([a, b], [(2, 1, 1, 0), (1, 1, 1, 1)])
    np.testing.assert_allclose(out, [[0.2, 0.3, 0.15, 0.2]], atol=1e-6)
    assert out.dtype == np.float32


def test_a_component_without_a_column_does_not_dilute_it() -> None:
    full = np.array([[0.4, 0.2, 0.2, 0.0]])
    named = np.array([[0.1, 0.6, 0.0, 0.2]])  # column 0 of a named-only component is ignored
    np.testing.assert_allclose(blend([full, named], [(1, 1, 1, 1), NAMED_ONLY]), [[0.4, 0.4, 0.1, 0.1]], atol=1e-6)


def test_a_column_nobody_fills_is_an_error() -> None:
    with pytest.raises(ValueError, match="column"):
        blend([np.zeros((3, 4))], [NAMED_ONLY])
    with pytest.raises(ValueError):
        blend([np.zeros((3, 4)), np.zeros((4, 4))], [(1, 1, 1, 1), (1, 1, 1, 1)])
    with pytest.raises(ValueError):
        blend([np.zeros((3, 4))], [(1, 1, 1)])


def test_blend_rows_stay_marginals() -> None:
    a = np.array([[0.9, 0.0, 0.0, 0.0]])
    b = np.array([[0.0, 0.9, 0.0, 0.0]])
    out = blend([a, b], [(1, 0, 1, 1), (0, 1, 1, 1)])  # each column taken from one component
    np.testing.assert_allclose(out, [[0.5, 0.5, 0.0, 0.0]], atol=1e-6)


def test_recipe_components_build_and_fill_every_column() -> None:
    weights = np.array([c.weights for c in RECIPE])
    assert weights.shape == (len(RECIPE), 4) and np.all(weights.sum(axis=0) > 0)
    assert len({c.name for c in RECIPE}) == len(RECIPE)
    endcue = next(c for c in RECIPE if c.name == "endcue")
    assert endcue.weights[0] == 0.0
    for component in RECIPE:
        model = component.build()
        assert hasattr(model, "fit") and hasattr(model, "predict_proba") and hasattr(model, "save")
        assert model.seed == component.seed


def test_fit_predict_save_load_roundtrip(cv_dataset: Dataset, tmp_path: Path) -> None:
    recipe = [_fake("a", level=0.1), _fake("b", NAMED_ONLY, seed=3, level=0.3, columns=[1, 2, 3])]
    model = EnsembleModel(recipe)
    model.fit(list(cv_dataset.iter_tracks(cv_dataset.train_ids(0))))
    assert set(model.fit_seconds) == {"a", "b"}
    track = cv_dataset.load_input(cv_dataset.ids(0)[0])
    p = model.predict_proba(track)
    share = model.models[0].cue_share
    assert p.shape == (track.n_bars, 4)
    np.testing.assert_allclose(p[0], [0.1, 0.2, 0.2, 0.2], atol=1e-6)
    assert p[16, 0] == pytest.approx(0.1 + share, abs=1e-6)  # column 0 only from component a
    model.save(tmp_path / "ens")
    saved = json.loads((tmp_path / "ens" / RECIPE_FILE).read_text(encoding="utf-8"))
    assert [c["name"] for c in saved["components"]] == ["a", "b"]
    assert (tmp_path / "ens" / "a").exists() and (tmp_path / "ens" / "b").exists()
    back = EnsembleModel.load(tmp_path / "ens")
    assert back.recipe == model.recipe
    assert back.models[1].config.columns == (1, 2, 3) and back.models[1].seed == 3
    np.testing.assert_array_equal(back.predict_proba(track), p)


def test_unfitted_model_refuses(cv_dataset: Dataset, tmp_path: Path) -> None:
    model = EnsembleModel([_fake("a")])
    with pytest.raises(RuntimeError):
        model.predict_proba(cv_dataset.load_input(cv_dataset.ids(0)[0]))
    with pytest.raises(RuntimeError):
        model.save(tmp_path / "x")


def test_cv_rebuild_equals_the_model_blend(cv_dataset: Dataset, tmp_path: Path) -> None:
    """blend_experiments on the components' fold files gives what EnsembleModel predicts per fold."""
    recipe = [_fake("a", level=0.1), _fake("b", NAMED_ONLY, level=0.3, columns=[1, 2, 3], peak_row=20)]
    for component in recipe:
        run_cv_probs(component.experiment, lambda f, c=component: c.build(), cv_dataset, out_dir=tmp_path, log=lambda _: None)
    run_cv_probs("direct", lambda f: EnsembleModel(recipe), cv_dataset, out_dir=tmp_path, log=lambda _: None)
    blend_experiments(recipe, "ens", cv_dataset, out_dir=tmp_path)
    for fold in range(5):
        rebuilt = read_probs(probs_path("ens", fold, tmp_path))
        direct = read_probs(probs_path("direct", fold, tmp_path))
        assert set(rebuilt) == set(direct) == set(cv_dataset.ids(fold))
        for tid in rebuilt:
            np.testing.assert_allclose(rebuilt[tid], direct[tid], atol=1e-6)


def test_cv_rebuild_refuses_components_with_different_tracks(cv_dataset: Dataset, tmp_path: Path) -> None:
    recipe = [_fake("a"), _fake("b")]
    for component in recipe:
        run_cv_probs(component.experiment, lambda f, c=component: c.build(), cv_dataset, out_dir=tmp_path, log=lambda _: None)
    first = read_probs(probs_path("b", 0, tmp_path))
    write_probs(probs_path("b", 0, tmp_path), dict(list(first.items())[1:]))
    with pytest.raises(ValueError, match="different tracks"):
        blend_experiments(recipe, "ens", cv_dataset, out_dir=tmp_path)


TINY_CONFIGS = {  # the real RECIPE classes, shrunk to seconds
    "gbm": {"max_iter": 5, "stage2_max_iter": 5, "min_samples_leaf": 2, "max_leaf_nodes": 7, "neg_rate": 1.0},
    "crnn": {
        "channels": [8], "bar_dim": 16, "model_dim": 32, "hidden": 16, "layers": 1, "dropout": 0.0,
        "augment": False, "epochs": 2, "batch_bars": 4096, "members": 2,
    },
    "structnet": {"d_model": 16, "n_heads": 2, "n_layers": 1, "n_seeds": 2, "max_epochs": 2, "patience": 2},
    "endcue": {"max_iter": 10, "exist_max_iter": 5},
}


def test_real_recipe_round_trips_through_the_production_directory(cv_dataset: Dataset, tmp_path: Path) -> None:
    """RECIPE's own model classes (tiny configs): fit -> save_production -> load_production -> propose."""
    recipe = [replace(c, config={**c.config, **TINY_CONFIGS[c.name]}) for c in RECIPE]
    assert set(TINY_CONFIGS) == {c.name for c in RECIPE}
    model = EnsembleModel(recipe)
    model.fit(list(cv_dataset.iter_tracks(cv_dataset.cv_ids())))
    track = cv_dataset.load_input(cv_dataset.ids(0)[0])
    p = model.predict_proba(track)
    assert p.shape == (track.n_bars, 4) and np.all(np.isfinite(p)) and p.sum(axis=1).max() <= 1.0 + 1e-5
    params = DecodeParams(t_cue=0.0, min_gap=4)
    production = load_production(save_production(model, params, {"note": "test"}, tmp_path / "production").parent)
    assert production.model_name == "autocue.ensemble.EnsembleModel" and production.params == params
    assert [type(m).__name__ for m in production.model.models] == [c.cls for c in RECIPE]
    np.testing.assert_allclose(production.model.predict_proba(track), p, atol=1e-6)
    cues = propose(production, track)
    assert 0 < len(cues) <= 8 and len({c.bar for c in cues}) == len(cues)
