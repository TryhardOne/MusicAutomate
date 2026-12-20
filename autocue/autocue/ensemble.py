"""Production recipe: the blend of the four model families.

RECIPE
Each component is a ProbModel class (autocue.models.*) with its configuration overrides and
seed, the CV experiment that holds its out-of-fold probabilities, and one weight per
probability column (0 unnamed cue, 1 "last 32", 2 "last 24", 3 "last 16"). A weight of 0
means the component does not fill that column (EndCueModel models the last-N cues only).

BLEND
Every component's output is first made marginal (autocue.probs.as_marginals, as run_cv_probs
does before writing a fold file). Column c of the blend is the weighted mean of column c over
the components with a positive weight in that column; the rows are then made marginal again.
The weights are fixed (equal), not fitted. Measured on the CV folds (exact F1, decoder
cross-fitted): the plain mean 0.7940 against 0.7765 (gbm) and 0.7755 (structnet) for the
best single families. The alternatives were measured with the earlier gbm, whose stage 2
ran on the mean of its stage-1 models (that blend: 0.7930, experiment ensemble_gbm_s2 in the
author's data root, not part of this folder):
per-column weights chosen by nested CV 0.7912, averaging in logit space 0.7927, logistic
stacking on the component logits 0.7926 (0.7930 with neighbour-bar context). Leaving out
any one component cost 0.0018 (endcue) to 0.0060 (crnn).

CV AND PRODUCTION
"python -m autocue.ensemble" applies exactly this arithmetic to the components' fold files,
writes experiments/ensemble/probs/fold<f>.npz and decodes them with autocue.decode.decode_cv
(cross-fitted decoder parameters). Nothing is retrained. EnsembleModel implements
autocue.probs.ProbModel for production: fit() fits every component on the given tracks,
predict_proba() returns the blend; save() / load() use a directory with recipe.json and one
model file per component (the layout autocue.predict.save_production expects of a model).
The decoder parameters for production are the ones decode_cv tuned on all CV folds:
autocue.decode.load_final_params("ensemble").
fit() takes an optional callback (autocue.fitcontrol): one ComponentStart before each component,
passed on to the components whose fit() takes a progress callback (crnn, structnet); it stops
the fit by raising TrainingStopped. Messages of a component about how it was fitted (the CPU
fallback of crnn and structnet) are collected in notes, and so is the note of a component that
moved to the CPU in predict_proba (fitcontrol.ComponentMoved: the card ran out of memory); each
such move is passed on to on_moved (None: nobody is told).
"""

import argparse
import importlib
import inspect
import json
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from autocue.dataset import Dataset, TrackData, TrackInput, default_dataset
from autocue.decode import decode_cv
from autocue.evaluate import compare_reports, summary_text
from autocue.fitcontrol import ComponentMoved, ComponentStart, ProgressCallback
from autocue.folds import CV_FOLDS
from autocue.paths import EXPERIMENTS_DIR, REPORTS_DIR
from autocue.probs import N_PROB_CLASSES, ProbModel, as_marginals, probs_path, read_probs, write_probs

EXPERIMENT = "ensemble"
RECIPE_FILE = "recipe.json"
NAMED_ONLY = (0.0, 1.0, 1.0, 1.0)  # weights of a component that fills the last-N columns only
ALL_COLUMNS = (1.0, 1.0, 1.0, 1.0)


@dataclass(frozen=True)
class Component:
    """One model of the recipe (see module docstring)."""

    name: str  # model file name inside a saved ensemble directory
    module: str
    cls: str
    config_cls: str
    config: dict = field(default_factory=dict)  # overrides of the config class's defaults
    seed: int = 0
    weights: tuple[float, ...] = ALL_COLUMNS
    experiment: str = ""  # CV experiment with this component's out-of-fold probabilities
    fit_minutes: float = 0.0  # measured fit on all CV tracks of the development library (6 CPU threads, high-end GPU)

    def build(self) -> ProbModel:
        module = importlib.import_module(self.module)
        config_cls = getattr(module, self.config_cls)
        return getattr(module, self.cls)(config=_make_config(config_cls, self.config), seed=self.seed)

    def load(self, path: Path) -> ProbModel:
        return getattr(importlib.import_module(self.module), self.cls).load(path)


RECIPE: tuple[Component, ...] = (
    Component("gbm", "autocue.models.gbm", "GbmModel", "GbmConfig", experiment="gbm", fit_minutes=2.7),
    Component("crnn", "autocue.models.crnn", "CrnnModel", "CrnnConfig", experiment="crnn", fit_minutes=5.9),
    Component(
        "structnet",
        "autocue.models.structnet",
        "StructNetModel",
        "StructNetConfig",
        config={"rank_weight": 0.5, "alternate_rank": True, "n_seeds": 4},
        experiment="structnet",
        fit_minutes=1.8,
    ),
    Component(
        "endcue", "autocue.models.endcue", "EndCueModel", "EndCueConfig", weights=NAMED_ONLY, experiment="endcue",
        fit_minutes=0.6,
    ),
)


def blend(probs: Sequence[NDArray[np.floating]], weights: Sequence[Sequence[float]]) -> NDArray[np.float32]:
    """Per-column weighted mean of the components' marginals, made marginal again."""
    if len(probs) != len(weights) or not probs:
        raise ValueError(f"{len(probs)} probability arrays for {len(weights)} weight rows")
    w = np.asarray(weights, dtype=np.float64)
    if w.shape[1] != N_PROB_CLASSES or np.any(w < 0):
        raise ValueError(f"weights need {N_PROB_CLASSES} non-negative values per component")
    total = w.sum(axis=0)
    if np.any(total <= 0):
        raise ValueError(f"no component fills column(s) {np.flatnonzero(total <= 0).tolist()}")
    shapes = {np.shape(p) for p in probs}
    if len(shapes) != 1:
        raise ValueError(f"components disagree on the shape: {sorted(shapes)}")
    out = np.zeros(shapes.pop(), dtype=np.float64)
    for p, row in zip(probs, w):
        out += as_marginals(p) * (row / total)
    return as_marginals(out)


class EnsembleModel:
    """Fits every component of a recipe and predicts their blend; implements autocue.probs.ProbModel."""

    def __init__(self, recipe: Sequence[Component] = RECIPE, log: Callable[[str], None] = lambda _: None) -> None:
        self.recipe = tuple(recipe)
        self.log = log
        self.models: list[ProbModel] = []
        self.fit_seconds: dict[str, float] = {}
        self.notes: list[str] = []  # how components were fitted when it differs (e.g. crnn on the CPU)
        self.on_moved: Callable[[ComponentMoved], None] | None = None  # a component moved to the CPU predicting

    def fit(self, train: Sequence[TrackData], progress: ProgressCallback | None = None) -> None:
        self.models, self.fit_seconds, self.notes = [], {}, []
        for index, component in enumerate(self.recipe, start=1):
            if progress is not None:
                progress(ComponentStart(index, len(self.recipe), component.name))
            start = time.time()
            model = component.build()
            if progress is not None and "progress" in inspect.signature(model.fit).parameters:
                model.fit(train, progress=progress)
            else:
                model.fit(train)
            note = getattr(model, "fallback", None)
            if note:
                self.notes.append(note)
                self.log(note)
            self._watch(model)
            self.models.append(model)
            self.fit_seconds[component.name] = time.time() - start
            self.log(f"Komponente {component.name}: trainiert in {self.fit_seconds[component.name]:.0f} s")

    def _watch(self, model: ProbModel) -> None:
        """A component that can move to the CPU while predicting (crnn, structnet) tells the ensemble."""
        if hasattr(model, "on_moved"):
            model.on_moved = self._moved

    def _moved(self, event: ComponentMoved) -> None:
        self.notes.append(event.note)
        if self.on_moved is not None:
            self.on_moved(event)

    def predict_proba(self, track: TrackInput) -> NDArray[np.float32]:
        if len(self.models) != len(self.recipe):
            raise RuntimeError("Ensemble ist nicht trainiert: erst fit() oder load()")
        return blend([model.predict_proba(track) for model in self.models], [c.weights for c in self.recipe])

    def save(self, path: Path) -> None:
        if len(self.models) != len(self.recipe):
            raise RuntimeError("nichts zu speichern: erst fit() oder load()")
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        for component, model in zip(self.recipe, self.models):
            model.save(path / component.name)
        recipe = {"components": [asdict(c) for c in self.recipe], "fit_seconds": self.fit_seconds}
        (path / RECIPE_FILE).write_text(json.dumps(recipe, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "EnsembleModel":
        path = Path(path)
        data = json.loads((path / RECIPE_FILE).read_text(encoding="utf-8"))
        recipe = [replace(Component(**c), weights=tuple(c["weights"])) for c in data["components"]]
        model = cls(recipe)
        model.models = [component.load(path / component.name) for component in recipe]
        for component_model in model.models:
            model._watch(component_model)
        model.fit_seconds = data.get("fit_seconds", {})
        return model


def blend_experiments(
    recipe: Sequence[Component],
    name: str,
    dataset: Dataset,
    *,
    out_dir: Path = EXPERIMENTS_DIR,
    folds: Sequence[int] = CV_FOLDS,
) -> Path:
    """Write experiments/<name>/probs/fold<f>.npz as the blend of the components' fold files."""
    weights = [c.weights for c in recipe]
    for fold in folds:
        parts = [read_probs(probs_path(c.experiment, fold, out_dir)) for c in recipe]
        ids = set(parts[0])
        if any(set(p) != ids for p in parts[1:]):
            raise ValueError(f"fold {fold}: the components cover different tracks")
        missing = set(dataset.ids(fold)) - ids
        if any(dataset.has_features(t) for t in missing):
            raise ValueError(f"fold {fold}: {len(missing)} tracks with features have no probabilities")
        write_probs(probs_path(name, fold, out_dir), {tid: blend([p[tid] for p in parts], weights) for tid in sorted(ids)})
    return probs_path(name, folds[0], out_dir).parent


def _make_config(config_cls: type, overrides: dict) -> object:
    """Config dataclass with overrides; JSON lists become tuples where the default is one."""
    defaults = {f.name: getattr(config_cls(), f.name) for f in fields(config_cls)}
    values = {k: tuple(v) if isinstance(defaults.get(k), tuple) and isinstance(v, list) else v for k, v in overrides.items()}
    return replace(config_cls(), **values)


def _de(value: float, sign: str = "", digits: int = 4) -> str:
    """German decimal comma."""
    return f"{value:{sign}.{digits}f}".replace(".", ",")


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Ensemble aus den vorhandenen Fold-Wahrscheinlichkeiten neu bauen und auswerten (CV).")
    parser.add_argument("--name", default=EXPERIMENT, help="Experimentname unter experiments/")
    args = parser.parse_args(argv)
    dataset = default_dataset()
    print("Rezept:")
    for c in RECIPE:
        print(f"  {c.name}: {c.module}.{c.cls}, Konfiguration {c.config or 'Standard'}, Seed {c.seed}, "
              f"Gewichte je Spalte {list(c.weights)}, CV-Experiment {c.experiment}")
    print(f"Gemessene Trainingszeit auf allen CV-Tracks: {_de(sum(c.fit_minutes for c in RECIPE), digits=1)} min")
    blend_experiments(RECIPE, args.name, dataset)
    print(f"Wahrscheinlichkeiten geschrieben: experiments/{args.name}/probs (keine Komponente neu trainiert)")
    report = decode_cv(args.name, dataset, report_dir=REPORTS_DIR)
    print(summary_text(report))
    for c in RECIPE:
        path = REPORTS_DIR / f"{c.experiment}_cv.json"
        if c.weights[0] > 0 and path.exists():  # a last-N-only component is no stand-alone cue model
            diff = compare_reports(json.loads(path.read_text(encoding="utf-8")), report)
            low, high = diff["delta_ci95"]
            print(
                f"Gegen {c.experiment} allein (F1 {_de(diff['f1_base'])}): {_de(diff['delta'], '+')} "
                f"(gepaartes 95-%-KI {_de(low, '+')} bis {_de(high, '+')})"
            )


if __name__ == "__main__":
    main()
