"""predict with the model registry: which version load_production loads, and the end rule of proposals.

The factory is a fake production in tmp_path (registry.FACTORY_DIR is pointed at it); the
state folder is the test's own (conftest). Files with a beat grid are silent copies built
by tests/serato_fixtures.py.
"""

import json
import shutil
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pytest

from autocue import predict, registry
from autocue.dataset import TrackInput
from autocue.decode import DecodeParams
from autocue.grid import Grid
from fake_cue_model import FakeCueModel, write_production

V1, V2 = "v-20270301-0310", "v-20270401-0400"


@pytest.fixture(autouse=True)
def factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = write_production(tmp_path / "werk", gain=1.0)
    monkeypatch.setattr(registry, "FACTORY_DIR", folder)
    return folder


def add_version(version_id: str, gain: float) -> Path:
    write_production(registry.stage_dir(version_id), gain=gain)
    return registry.commit(version_id, {"parent": registry.FACTORY_VERSION}).path


# ----------------------------------------------------------------------------- which model


def test_without_a_pointer_the_factory_is_loaded(factory):
    production = predict.load_production()
    assert (production.version, production.warning, production.path, production.model.gain) == (
        registry.FACTORY_VERSION, None, factory, 1.0
    )
    assert predict.load_production(None).version == registry.FACTORY_VERSION


def test_load_production_follows_the_pointer():
    one, two = add_version(V1, 2.0), add_version(V2, 3.0)
    registry.switch(V1, reason="gate", ledger=None)
    production = predict.load_production()
    assert (production.version, production.path, production.model.gain, production.warning) == (V1, one, 2.0, None)
    assert isinstance(production.model, FakeCueModel) and production.model_name == "fake_cue_model.FakeCueModel"
    registry.switch(V2, reason="gate", ledger=None)
    assert (predict.load_production().version, predict.load_production().path) == (V2, two)
    registry.rollback(ledger=None)
    assert predict.load_production().version == V1


def test_an_explicit_path_wins(factory, tmp_path):
    one = add_version(V1, 2.0)
    registry.switch(V1, reason="gate", ledger=None)
    explicit = predict.load_production(factory)
    assert (explicit.version, explicit.path, explicit.model.gain, explicit.warning) == (registry.FACTORY_VERSION, factory, 1.0, None)
    assert predict.load_production(one).version == V1
    other = write_production(tmp_path / "cv_only", gain=4.0)
    loaded = predict.load_production(other)
    assert (loaded.version, loaded.model.gain) == ("extern-cv_only", 4.0)
    assert predict.load_production(str(other)).version == "extern-cv_only"  # a str path works as before
    with pytest.raises(predict.ProductionError, match="noch nicht trainiert"):
        predict.load_production(tmp_path / "fehlt")  # no fallback for an explicit path


def test_a_broken_pointer_loads_the_factory_with_a_warning(factory):
    add_version(V1, 2.0)
    registry.switch(V1, reason="gate", ledger=None)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    production = predict.load_production()
    assert (production.version, production.path, production.model.gain) == (registry.FACTORY_VERSION, factory, 1.0)
    assert "beschädigt" in production.warning and "es gilt das Werksmodell werk-20261116" in production.warning


def test_a_version_that_does_not_load_falls_back_to_the_factory(factory):
    one = add_version(V1, 2.0)
    registry.switch(V1, reason="gate", ledger=None)
    (one / predict.MODEL_SUBPATH / "fake.json").write_text("{kaputt", encoding="utf-8")
    production = predict.load_production()
    assert (production.version, production.path, production.model.gain) == (registry.FACTORY_VERSION, factory, 1.0)
    assert production.warning.startswith(f"Modellversion {V1} nicht ladbar (") and "es gilt das Werksmodell" in production.warning
    with pytest.raises(predict.ProductionError, match="nicht ladbar"):
        predict.load_production(one)  # explicitly: the error itself


def test_without_a_usable_factory_it_is_a_production_error(factory):
    add_version(V1, 2.0)
    registry.switch(V1, reason="gate", ledger=None)
    (registry.version_dir(V1) / predict.MODEL_SUBPATH / "fake.json").write_text("{kaputt", encoding="utf-8")
    shutil.rmtree(factory / predict.MODEL_SUBPATH)
    # a factory without model/ is no factory (registry.factory_available): nothing to fall back to,
    # the error is the active version's own
    with pytest.raises(predict.ProductionError, match=f"{V1} nicht ladbar"):
        predict.load_production()


@pytest.mark.parametrize(
    "decode_params",
    [{"end_rule": "gibt_es_nicht"}, {"end_rule": "cluster", "end_rule_clusters": ["jazz"]}, {"end_rule_clusters": "house"}],
    ids=["regel", "cluster", "text-statt-liste"],
)
def test_decode_params_that_decode_refuses_are_a_production_error(factory, decode_params):
    file = factory / predict.PRODUCTION_FILE
    document = json.loads(file.read_text(encoding="utf-8"))
    document["decode_params"].update(decode_params)
    file.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(predict.ProductionError, match="passt nicht zu dieser autocue-Version"):
        predict.load_production(factory)


def _broken_module(folder: Path, module_name) -> None:
    file = folder / predict.PRODUCTION_FILE
    document = json.loads(file.read_text(encoding="utf-8"))
    document["model_module"] = module_name
    file.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize("module_name", ["", 5, "autocue.commands._common_gibt_es_nicht"], ids=["leer", "zahl", "fehlt"])
def test_a_version_whose_model_module_cannot_be_imported_falls_back_to_the_factory(factory, module_name):
    """Fixed bug: model_module '' raised ValueError ('Empty module name') out of load_production."""
    one = add_version(V1, 2.0)
    registry.switch(V1, reason="gate", ledger=None)
    _broken_module(one, module_name)
    production = predict.load_production()
    assert (production.version, production.model.gain) == (registry.FACTORY_VERSION, 1.0)
    assert production.warning.startswith(f"Modellversion {V1} nicht ladbar (Modellklasse")
    with pytest.raises(predict.ProductionError, match="Modellklasse .* nicht gefunden"):
        predict.load_production(one)


def test_a_model_module_that_fails_while_importing_is_a_production_error(factory, tmp_path, monkeypatch):
    (tmp_path / "kaputtes_modell.py").write_text("raise RuntimeError('Fehler beim Import')\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    _broken_module(factory, "kaputtes_modell")
    with pytest.raises(predict.ProductionError, match="Fehler beim Import"):
        predict.load_production(factory)


def test_production_built_by_hand_has_no_version():
    production = predict.Production(None, DecodeParams(), {}, Path("."), "x.Y")
    assert (production.version, production.warning) == ("", None)


# ----------------------------------------------------------------------------- end rule of proposals


class EndCueModel:
    """Unnamed cues on bars 0 and 8, "last 32/24/16" on n-20 / n-12 / n-4 (n: the track's bars)."""

    def predict_proba(self, track: TrackInput) -> np.ndarray:
        n = track.n_bars
        p = np.zeros((n, 4), np.float32)
        p[[0, 8], 0] = 0.8
        for column, row in ((1, n - 20), (2, n - 12), (3, n - 4)):
            p[row, column] = 0.9
        return p


def end_cue_production(params: DecodeParams = DecodeParams()) -> predict.Production:
    return predict.Production(EndCueModel(), params, {}, Path("."), "test.EndCueModel", version="test")


def synthetic_input(n_bars: int = 60) -> TrackInput:
    grid = Grid((0.0,), (), 120.0)  # 2 s per bar
    bars = np.arange(n_bars, dtype=np.int64)
    return TrackInput("synthetisch", "other", grid, n_bars * 2.0, bars, np.asarray(grid.bar_time(bars)), None)


def names(cues) -> list[str]:
    return [c.name for c in cues]


def test_the_default_end_rule_of_proposals_is_never():
    assert predict.DEFAULT_END_RULE == "never"
    params = DecodeParams(t_cue=0.45, min_gap=2, end_rule="model", end_rule_clusters=("house",))
    production = end_cue_production(params)
    assert predict.proposal_params(production) == replace(params, end_rule="never")
    assert predict.proposal_params(production, "always") == replace(params, end_rule="always")
    assert predict.proposal_params(production, "model") == params
    with pytest.raises(ValueError, match="end_rule"):
        predict.proposal_params(production, "nie")  # the CLI maps its German names; predict takes decode's


def test_propose_leaves_out_last24_and_last16_by_default():
    production, track = end_cue_production(), synthetic_input()
    model = predict.propose(production, track, end_rule="model")
    assert names(model) == ["", "", "last 32", "last 24", "last 16"]
    default = predict.propose(production, track)
    assert default == [c for c in model if c.name not in ("last 24", "last 16")]
    assert predict.propose(production, track, end_rule="never") == default
    # stored params that say "always" do not change the proposal default
    stored_always = end_cue_production(DecodeParams(end_rule="always"))
    assert predict.propose(stored_always, track) == default


def test_propose_file_uses_and_reports_the_end_rule(serato_mp3):
    path = serato_mp3("Neu/track.mp3", seconds=60)
    production = end_cue_production(DecodeParams(t_cue=0.3, min_gap=4, end_rule_clusters=("house",)))
    proposals = {rule: predict.propose_file(production, path, end_rule=rule) for rule in (None, "never", "model", "always")}
    assert all(p.status == predict.OK for p in proposals.values()), proposals
    assert names(proposals["model"].proposed) == ["", "", "last 32", "last 24", "last 16"]
    assert names(proposals[None].proposed) == ["", "", "last 32"] and proposals[None].proposed == proposals["never"].proposed
    assert proposals["always"].proposed == proposals["model"].proposed  # all three pass the thresholds here
    for rule, proposal in proposals.items():
        expected = replace(production.params, end_rule=rule or predict.DEFAULT_END_RULE)
        assert proposal.decode_params == expected
        assert asdict(proposal.decode_params)["end_rule_clusters"] == ("house",)
    copy_with_cues = serato_mp3("Neu/mit_cues.mp3", seconds=60, cues=[(1000, "")])
    assert predict.propose_file(production, copy_with_cues).status == predict.HAS_CUES
    assert predict.propose_file(production, copy_with_cues).decode_params is None  # nothing was decoded


def test_an_unknown_end_rule_is_refused_before_any_file_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(predict, "scan_file", lambda *args, **kwargs: pytest.fail("the file was read"))
    with pytest.raises(ValueError, match="end_rule"):
        predict.propose_file(end_cue_production(), tmp_path / "x.mp3", end_rule="gelernt")


def test_the_loaded_version_proposes_with_the_default_end_rule(serato_mp3):
    """End to end through the registry: load_production() of a switched version, then propose_file."""
    add_version(V1, 2.0)
    registry.switch(V1, reason="gate", ledger=None)
    production = predict.load_production()
    proposal = predict.propose_file(production, serato_mp3("Neu/track.mp3", seconds=60))
    assert (production.version, proposal.status) == (V1, predict.OK)
    assert proposal.decode_params == replace(production.params, end_rule="never")
    assert not {"last 24", "last 16"} & set(names(proposal.proposed))
