"""The note after a CPU fallback is readable, and running out of graphics memory in the evaluation is no failure (A10).

1. The note of a component (fallback -> EnsembleModel.notes -> detail at the end of the training ->
last.message -> notes of version.json) carries a short reason: the first sentence of torch's message, at
most fitcontrol.REASON_MAX characters. Several notes are sentences. torch's whole text is in lauf.log
exactly once, at the moment the component starts over.
2. crnn / structnet that learnt on the card and run out of its memory in predict_proba move to the CPU
once and go on there; nothing is refitted.

There is no graphics card on the test machine. As in tests/test_rueckfall_sichtbar.py the card is
simulated: an attempt with device "cuda" either raises (the card runs out of memory) or runs the real
code on the CPU (the card computes). What only a real card shows (which call fails, whether
empty_cache gives the memory back, the numbers of bfloat16 on the card) is not tested here.
The two long texts below are torch's messages from a run on a card (04.12.2026,
graphics memory of the process limited to 32 MiB), word for word.
"""

import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import lernlauf_audio as la
import numpy as np
import pytest
import torch
from test_fitcontrol_models import CARD_OUT_OF_MEMORY, OTHER_ERRORS, STRUCT, train  # noqa: F401 - train: fixture
from test_fitcontrol_models import SMALL as CRNN_SMALL
from test_train import audio_cache, call, small  # noqa: F401 - fixtures

from autocue import cli, device, fitcontrol, paths, predict, registry, state, train as train_run, trainstate
from autocue.dataset import TrackData
from autocue.ensemble import Component, EnsembleModel
from autocue.fitcontrol import ComponentRestart
from autocue.models.crnn import CrnnModel
from autocue.models.structnet import StructNetModel

REAL = {
    "crnn": "CUDA out of memory. Tried to allocate 20.00 MiB. GPU 0 has a total capacity of 31.82 GiB of which 30.11 "
            "GiB is free. 32.00 MiB allowed; Of the allocated memory 19.88 MiB is allocated by PyTorch, and 2.12 MiB "
            "is reserved by PyTorch but unallocated. If reserved but unallocated memory is large try setting "
            "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True to avoid fragmentation.  See documentation for Memory "
            "Management  (https://docs.pytorch.org/docs/stable/notes/cuda.html#optimizing-memory-usage-with-pytorch-"
            "cuda-alloc-conf)",
    "structnet": "CUDA out of memory. Tried to allocate 20.00 MiB. GPU 0 has a total capacity of 31.82 GiB of which "
                 "30.10 GiB is free. 32.00 MiB allowed; Of the allocated memory 28.07 MiB is allocated by PyTorch, and "
                 "1.93 MiB is reserved by PyTorch but unallocated. If reserved but unallocated memory is large try "
                 "setting PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True to avoid fragmentation.  See documentation "
                 "for Memory Management  (https://docs.pytorch.org/docs/stable/notes/cuda.html#optimizing-memory-usage-"
                 "with-pytorch-cuda-alloc-conf)",
}
LONG_FIRST = "CUDA out of memory while allocating the workspace of " + "a very long kernel name " * 4
# torch's message -> the short reason (what device.card_out_of_memory recognises, and the edge cases)
FORMS = [
    (torch.cuda.OutOfMemoryError(REAL["crnn"]), "CUDA out of memory"),
    (torch.cuda.OutOfMemoryError(REAL["structnet"]), "CUDA out of memory"),
    (torch.AcceleratorError(
        "CUDA error: out of memory\nCUDA kernel errors might be asynchronously reported at some other API call, so "
        "the stacktrace below might be incorrect.\nFor debugging consider passing CUDA_LAUNCH_BLOCKING=1\n"),
     "CUDA error: out of memory"),
    (RuntimeError("CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling `cublasCreate(handle)`"),
     "CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling `cublasCreate(handle)`"),
    (RuntimeError("cuDNN error: CUDNN_STATUS_ALLOC_FAILED"), "cuDNN error: CUDNN_STATUS_ALLOC_FAILED"),
    (torch.cuda.OutOfMemoryError(), "OutOfMemoryError"),
    (torch.cuda.OutOfMemoryError("CUDA out of memory (ohne Punkt)"), "CUDA out of memory (ohne Punkt)"),
    (torch.cuda.OutOfMemoryError("CUDA out of memory."), "CUDA out of memory"),
    (torch.cuda.OutOfMemoryError(LONG_FIRST + ". Rest"), LONG_FIRST[:79] + "…"),
]
NAMES = ("crnn", "structnet")
CRNN_ONE = replace(CRNN_SMALL, epochs=1, members=1)
STRUCT_ONE = replace(STRUCT, n_seeds=1, max_epochs=1)
MODELS = {"crnn": (CrnnModel, CRNN_ONE), "structnet": (StructNetModel, STRUCT_ONE)}


def fallback_note(name: str, reason: str = "CUDA out of memory") -> str:
    return f"{name}: Grafikspeicher reicht nicht ({reason}); die Komponente wurde einmal auf der CPU gerechnet"


def moved_note(name: str, reason: str = "CUDA out of memory") -> str:
    return f"{name}: Grafikspeicher reichte bei der Bewertung nicht ({reason}); die Komponente hat ab da auf der CPU gerechnet"


RESTART_LOG = {n: f"{n}: Grafikspeicher reicht nicht – die Komponente wird jetzt ohne Grafikkarte neu gerechnet"
               for n in NAMES}
MOVE_LOG = {n: f"{n}: Grafikspeicher reicht bei der Bewertung nicht – die Komponente rechnet ab jetzt ohne Grafikkarte"
            for n in NAMES}


def torch_line(name: str, exc: BaseException) -> str:
    """The line of lauf.log with torch's whole message."""
    whole = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    return f"{name}: Meldung von torch: {whole}"


def _whole(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


# ================================================================ 1: the short reason


def test_the_limit_is_a_named_design_value() -> None:
    assert fitcontrol.REASON_MAX == 80
    assert len("CUBLAS_STATUS_ALLOC_FAILED when calling `cublasCreate(handle)`") == 62 < fitcontrol.REASON_MAX


@pytest.mark.parametrize(("exc", "reason"), FORMS, ids=lambda v: str(v)[:30])
def test_the_short_reason_is_the_first_sentence_of_torch(exc: BaseException, reason: str) -> None:
    assert fitcontrol.short_reason(exc) == reason
    assert len(reason) <= fitcontrol.REASON_MAX and "\n" not in reason


def test_the_long_first_sentence_is_cut_to_the_limit() -> None:
    reason = fitcontrol.short_reason(torch.cuda.OutOfMemoryError(LONG_FIRST + ". Rest"))
    assert len(reason) == fitcontrol.REASON_MAX and reason.endswith("…") and "Rest" not in reason


def _fail_fit_on_card(monkeypatch: pytest.MonkeyPatch, cls: type, exc: BaseException) -> None:
    original = cls._fit_on_device

    def fake(self: object, train: Sequence[TrackData], progress: object) -> None:
        if self.device.type == "cuda":
            raise exc
        original(self, train, progress)

    monkeypatch.setattr(cls, "_fit_on_device", fake)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("exc", "reason"), FORMS, ids=lambda v: str(v)[:30])
def test_the_fallback_note_carries_the_short_reason_and_the_restart_the_whole_text(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, name: str, exc: BaseException, reason: str
) -> None:
    cls, config = MODELS[name]
    _fail_fit_on_card(monkeypatch, cls, exc)
    model = cls(config)
    model.device = torch.device("cuda")
    events: list[object] = []
    model.fit(train, progress=events.append)
    assert model.fallback == fallback_note(name, reason)
    [restart] = [e for e in events if isinstance(e, ComponentRestart)]
    assert restart == ComponentRestart(name, model.fallback)
    assert restart.cause == _whole(exc)


def _run_for(tmp_path: Path, device_name: str = "cuda", problem: str | None = None) -> train_run.TrainingRun:
    run = train_run.TrainingRun("20261204-101500")
    run.writer = trainstate.StatusWriter({}, path=tmp_path / "status.json")
    run.device, run.device_problem = device_name, problem
    run.writer.update(force=True, device=device_name, device_problem=problem)
    return run


def test_the_restart_logs_the_short_line_and_then_torchs_whole_text(tmp_path, capsys) -> None:
    run = _run_for(tmp_path)
    exc = torch.cuda.OutOfMemoryError(REAL["crnn"])
    run._fit_event(ComponentRestart("crnn", fallback_note("crnn"), _whole(exc)))
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[0].endswith(f" {RESTART_LOG['crnn']}") and lines[1].endswith(f" {torch_line('crnn', exc)}")
    status = (tmp_path / "status.json").read_text(encoding="utf-8")
    assert "Tried to allocate" not in status and "https://" not in status


def test_several_notes_are_sentences() -> None:
    assert train_run.notes_text([]) is None
    assert train_run.notes_text([fallback_note("crnn")]) == f"{fallback_note('crnn')}."
    assert train_run.notes_text([fallback_note("crnn"), fallback_note("structnet")]) == (
        f"{fallback_note('crnn')}. {fallback_note('structnet')}.")
    assert train_run.notes_text(["schon ein Satz."]) == "schon ein Satz."


# ================================================================ whole runs on a simulated card


@pytest.fixture
def lib15(tmp_path, monkeypatch, audio_cache, small) -> Path:  # noqa: F811 - fixtures of test_train
    """15 tracks of the rule library: three held-out tracks, so there is a first, a middle and a last one."""
    root = tmp_path / "Musik" / "Library"
    la.write_library(root, la.rule_tracks(15), audio_cache)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", root)
    monkeypatch.setenv(paths.LIBRARY_ENV, str(root))
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    return root


class Card:
    """crnn and structnet start on "cuda"; their fit and predict there run the real code on the CPU unless told to fail.

    fit_fails: components whose fit runs out of memory on the card at once (the A2a/A8 fallback).
    predict_fails: component -> number of its prediction (from 1) that runs out of memory on the card.
    cpu_error: raised by every prediction on the CPU of a component in predict_fails (the CPU fails, too).
    stop_at: component -> number of its prediction at which the stop file appears.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *,
                 fit_fails: Sequence[str] = (), predict_fails: dict[str, int] | None = None,
                 card_error: dict[str, BaseException] | None = None, cpu_error: BaseException | None = None,
                 stop_at: dict[str, int] | None = None) -> None:
        monkeypatch.setattr(device, "probe", lambda: {"device": "cuda", "problem": None, "detail": None})
        self.capsys = capsys
        self.active = True
        self.run = trainstate.new_run_id()
        self.printed: list[str] = []
        self.errors: list[str] = []
        self.calls: dict[str, list[str]] = {n: [] for n in NAMES}
        self.steps: list[tuple[int, str | None, str | None]] = []  # evaluation: done, device, device_problem
        self.at_cpu_fit: dict[str, str] = {}  # lauf.log when the CPU attempt of a fit starts
        self.end_of_training: dict = {}
        self.inputs: list[object] = []
        predict_fails, stop_at = predict_fails or {}, stop_at or {}
        card_error = card_error or {n: torch.cuda.OutOfMemoryError(REAL[n]) for n in NAMES}
        card = self
        for name, cls in (("crnn", CrnnModel), ("structnet", StructNetModel)):
            init, fit, predict_ = cls.__init__, cls._fit_on_device, getattr(cls, "_predict_on_device", None)

            def on_card(self: object, *args: object, _init=init, **kwargs: object) -> None:
                _init(self, *args, **kwargs)
                if card.active:
                    self.device = torch.device("cuda")

            def fit_on_device(self: object, train: object, progress: object, _fit=fit, _name=name) -> None:
                if self.device.type != "cuda":
                    if _name in fit_fails:
                        card.at_cpu_fit[_name] = card.log_so_far()
                    return _fit(self, train, progress)
                if _name in fit_fails:
                    raise card_error[_name]
                self.device = torch.device("cpu")  # the real code computes here, as if on the card
                try:
                    return _fit(self, train, progress)
                finally:
                    self.device = torch.device("cuda")

            def predict_on_device(self: object, track: object, _predict=predict_, _name=name) -> object:
                if not card.active:
                    return _predict(self, track)
                calls = card.calls[_name]
                calls.append(self.device.type)
                if stop_at.get(_name) == len(calls):
                    trainstate.stop_path(card.run).write_text("")
                if self.device.type != "cuda":
                    if cpu_error is not None and _name in predict_fails:
                        raise cpu_error
                    return _predict(self, track)
                if predict_fails.get(_name) == len(calls):
                    raise card_error[_name]
                self.device = torch.device("cpu")
                try:
                    return _predict(self, track)
                finally:
                    self.device = torch.device("cuda")

            monkeypatch.setattr(cls, "__init__", on_card)
            monkeypatch.setattr(cls, "_fit_on_device", fit_on_device)
            monkeypatch.setattr(cls, "_predict_on_device", predict_on_device, raising=False)

        progress, training, evaluation = (train_run.TrainingRun._progress, train_run.TrainingRun._training,
                                          train_run.TrainingRun._evaluation)
        blend = EnsembleModel.predict_proba

        def watched_progress(self: train_run.TrainingRun, done: int, total: int, **kwargs: object) -> None:
            progress(self, done, total, **kwargs)
            if card.active and self.writer.fields.get("phase") == "bewertung":
                learning = card.lernstand()
                card.steps.append((done, learning["device"], learning["device_problem"]))

        def watched_training(self: train_run.TrainingRun, used: object) -> object:
            out = training(self, used)
            if card.active:
                card.end_of_training = {"detail": self.writer.fields["detail"], "learning": card.lernstand()}
            return out

        def watched_evaluation(self: train_run.TrainingRun, model: object, used: object, split: tuple) -> object:
            card.held = len(split[1])
            return evaluation(self, model, used, split)

        def recorded(self: EnsembleModel, track: object) -> object:
            if card.active:
                card.inputs.append(track)
            return blend(self, track)

        monkeypatch.setattr(train_run.TrainingRun, "_progress", watched_progress)
        monkeypatch.setattr(train_run.TrainingRun, "_training", watched_training)
        monkeypatch.setattr(train_run.TrainingRun, "_evaluation", watched_evaluation)
        monkeypatch.setattr(EnsembleModel, "predict_proba", recorded)

    def log_so_far(self) -> str:
        """lauf.log so far: what the child printed (its stderr, with a traceback, is collected in errors)."""
        captured = self.capsys.readouterr()
        self.printed.append(captured.out)
        self.errors.append(captured.err)
        return "".join(self.printed)

    def lernstand(self) -> dict:
        self.log_so_far()
        code, document = call(self.capsys, "lernstand")
        assert code == 0
        return document["learning"]

    def execute(self, expected: int) -> tuple[dict, str]:
        trainstate.run_dir(self.run).mkdir(parents=True, exist_ok=True)
        assert train_run.child_main(self.run) == expected
        log = self.log_so_far()
        learning = self.lernstand()
        self.active = False
        return learning["last"], log


def _version_json(last: dict) -> dict:
    return json.loads(registry.read_version(last["version"]).path.joinpath("version.json").read_text(encoding="utf-8"))


def _no_whole_text(*texts: str) -> None:
    for text in texts:
        assert "Tried to allocate" not in text and "https://" not in text and "PYTORCH_CUDA_ALLOC_CONF" not in text


def test_g1_a_run_whose_two_components_fall_back_names_them_in_short_sentences(lib15, monkeypatch, capsys) -> None:
    card = Card(monkeypatch, capsys, fit_fails=NAMES)
    last, log = card.execute(train_run.EXIT_DONE)
    both = f"{fallback_note('crnn')}. {fallback_note('structnet')}."
    assert last["result"] == "uebernommen"
    assert last["message"] == f"Neues Modell aus {last['trained']} Tracks gebaut (noch nicht aktiv). {both}"
    assert card.end_of_training["detail"] == both and card.end_of_training["learning"]["detail"] == both
    assert _version_json(last)["notes"] == [fallback_note("crnn"), fallback_note("structnet")]
    _no_whole_text(json.dumps(last, ensure_ascii=False), json.dumps(_version_json(last), ensure_ascii=False),
                   trainstate.status_path().read_text(encoding="utf-8"),
                   json.dumps(card.end_of_training, ensure_ascii=False))
    lines = log.splitlines()
    for name in NAMES:
        whole = torch_line(name, torch.cuda.OutOfMemoryError(REAL[name]))
        assert log.count(REAL[name]) == 1  # torch's whole text, exactly once
        [restart] = [i for i, line in enumerate(lines) if line.endswith(f" {RESTART_LOG[name]}")]
        assert lines[restart + 1].endswith(f" {whole}")  # at the moment the component starts over
        assert card.at_cpu_fit[name].count(REAL[name]) == 1  # before the first epoch on the CPU


# ================================================================ 2: the models move to the CPU once


def _fitted(name: str, train: list[TrackData]) -> CrnnModel | StructNetModel:
    cls, config = MODELS[name]
    model = cls(config, seed=3)
    model.fit(train)
    return model


def _predict_on_card(monkeypatch: pytest.MonkeyPatch, cls: type, card: BaseException | None,
                     cpu: BaseException | None = None) -> list[str]:
    """predict on "cuda" raises card (None: computes on the CPU as if on the card); on the CPU raises cpu if given."""
    original = getattr(cls, "_predict_on_device", None)
    calls: list[str] = []

    def fake(self: object, track: object) -> object:
        calls.append(self.device.type)
        if self.device.type == "cuda":
            if card is not None:
                raise card
            self.device = torch.device("cpu")
            try:
                return original(self, track)
            finally:
                self.device = torch.device("cuda")
        if cpu is not None:
            raise cpu
        return original(self, track)

    monkeypatch.setattr(cls, "_predict_on_device", fake, raising=False)
    return calls


def _weights(model: CrnnModel | StructNetModel) -> list[dict[str, torch.Tensor]]:
    return [{k: v.detach().clone() for k, v in net.state_dict().items()} for net in model.nets]


@pytest.mark.parametrize("name", NAMES)
def test_out_of_memory_in_predict_moves_the_component_to_the_cpu_once(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    model = _fitted(name, train)
    tracks = [t.input for t in train[:3]]
    expected = [model.predict_proba(t) for t in tracks]
    weights = _weights(model)
    exc = torch.cuda.OutOfMemoryError(REAL[name])
    calls = _predict_on_card(monkeypatch, MODELS[name][0], exc)
    model.device = torch.device("cuda")
    moved: list[object] = []
    model.on_moved = moved.append
    got = [model.predict_proba(t) for t in tracks]
    for a, b in zip(got, expected):
        np.testing.assert_array_equal(a, b)
    assert calls == ["cuda", "cpu", "cpu", "cpu"]  # once on the card, then the CPU for this and every next track
    assert model.device.type == "cpu"
    assert {p.device.type for net in model.nets for p in net.parameters()} == {"cpu"}
    assert moved == [fitcontrol.ComponentMoved(name, moved_note(name))] and moved[0].cause == _whole(exc)
    assert model.moved == moved[0]
    assert all(torch.equal(a[k], b[k]) for a, b in zip(_weights(model), weights) for k in a)  # nothing refitted


@pytest.mark.parametrize("name", NAMES)
def test_the_move_gives_the_cards_memory_back(train, monkeypatch, name: str) -> None:  # noqa: F811
    model = _fitted(name, train)
    _predict_on_card(monkeypatch, MODELS[name][0], torch.cuda.OutOfMemoryError("CUDA out of memory"))
    emptied: list[int] = []
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: emptied.append(1))
    model.device = torch.device("cuda")
    model.predict_proba(train[0].input)
    model.predict_proba(train[1].input)
    assert emptied == [1]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(("exc", "reason"), FORMS, ids=lambda v: str(v)[:30])
def test_every_form_of_card_out_of_memory_in_predict_is_a_move(train, monkeypatch, name, exc, reason) -> None:  # noqa: F811
    model = _fitted(name, train)
    calls = _predict_on_card(monkeypatch, MODELS[name][0], exc)
    model.device = torch.device("cuda")
    model.predict_proba(train[0].input)
    assert calls == ["cuda", "cpu"] and model.moved.note == moved_note(name, reason)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("exc", OTHER_ERRORS, ids=lambda e: str(e)[:30])
def test_other_errors_in_predict_come_through_unchanged(train, monkeypatch, name, exc) -> None:  # noqa: F811
    model = _fitted(name, train)
    calls = _predict_on_card(monkeypatch, MODELS[name][0], exc)
    model.device = torch.device("cuda")
    with pytest.raises(type(exc)) as raised:
        model.predict_proba(train[0].input)
    assert raised.value is exc and calls == ["cuda"] and model.device.type == "cuda" and model.moved is None


@pytest.mark.parametrize("name", NAMES)
def test_out_of_memory_on_the_cpu_too_comes_through(train, monkeypatch, name: str) -> None:  # noqa: F811
    model = _fitted(name, train)
    on_cpu = torch.cuda.OutOfMemoryError("CUDA out of memory (CPU-Versuch)")
    calls = _predict_on_card(monkeypatch, MODELS[name][0], torch.cuda.OutOfMemoryError("CUDA out of memory"), on_cpu)
    model.device = torch.device("cuda")
    with pytest.raises(torch.cuda.OutOfMemoryError) as raised:
        model.predict_proba(train[0].input)
    assert raised.value is on_cpu and calls == ["cuda", "cpu"] and model.moved is not None


@pytest.mark.parametrize("name", NAMES)
def test_a_component_on_the_cpu_never_moves(train, monkeypatch, name: str) -> None:  # noqa: F811
    """A component that fell back in the training computes on the CPU already: no second note."""
    model = _fitted(name, train)
    exc = torch.cuda.OutOfMemoryError("CUDA out of memory")
    calls = _predict_on_card(monkeypatch, MODELS[name][0], None, exc)
    with pytest.raises(torch.cuda.OutOfMemoryError) as raised:
        model.predict_proba(train[0].input)
    assert raised.value is exc and calls == ["cpu"] and model.moved is None


CRNN_COMPONENT = Component("crnn", "autocue.models.crnn", "CrnnModel", "CrnnConfig",
                           config={"channels": (8,), "bar_dim": 16, "model_dim": 32, "hidden": 16, "epochs": 1,
                                   "members": 1})


def test_the_ensemble_collects_the_move_once_and_passes_it_on(train, monkeypatch, tmp_path) -> None:  # noqa: F811
    ensemble = EnsembleModel([CRNN_COMPONENT])
    ensemble.fit(train)
    assert ensemble.notes == []
    _predict_on_card(monkeypatch, CrnnModel, torch.cuda.OutOfMemoryError(REAL["crnn"]))
    ensemble.models[0].device = torch.device("cuda")
    events: list[object] = []
    ensemble.on_moved = events.append
    ensemble.predict_proba(train[0].input)
    ensemble.predict_proba(train[1].input)
    assert ensemble.notes == [moved_note("crnn")]
    assert events == [fitcontrol.ComponentMoved("crnn", moved_note("crnn"))]


def test_a_loaded_ensemble_moves_too(train, monkeypatch, tmp_path) -> None:  # noqa: F811
    """Outside the run (vorschlag without --cpu): no failure, the proposal is computed on the CPU."""
    ensemble = EnsembleModel([CRNN_COMPONENT])
    ensemble.fit(train)
    expected = ensemble.predict_proba(train[0].input)
    ensemble.save(tmp_path / "modell")
    loaded = EnsembleModel.load(tmp_path / "modell")
    calls = _predict_on_card(monkeypatch, CrnnModel, torch.cuda.OutOfMemoryError(REAL["crnn"]))
    loaded.models[0].device = torch.device("cuda")
    np.testing.assert_array_equal(loaded.predict_proba(train[0].input), expected)
    assert calls == ["cuda", "cpu"] and loaded.notes == [moved_note("crnn")]


# ================================================================ 2: whole runs


WHERE = {"erster": lambda held: 1, "mittlerer": lambda held: 2, "letzter": lambda held: held}
WHICH = {"crnn": ("crnn",), "structnet": ("structnet",), "beide": NAMES}


@pytest.mark.parametrize("which", list(WHICH))
@pytest.mark.parametrize("where", list(WHERE))
def test_g2_out_of_memory_in_the_evaluation_keeps_the_run(lib15, monkeypatch, capsys, where: str, which: str) -> None:
    held = 3  # lib15: asserted below
    k = WHERE[where](held)
    names = WHICH[which]
    card = Card(monkeypatch, capsys, predict_fails={n: k for n in names})
    last, log = card.execute(train_run.EXIT_DONE)
    assert card.held == held == last["held_out"]
    assert (last["result"], last["device"], last["device_problem"]) == ("uebernommen", "cuda", "speicher_reicht_nicht")
    notes = [moved_note(n) for n in names]
    assert last["message"] == (f"Neues Modell aus {last['trained']} Tracks gebaut (noch nicht aktiv). "
                               + " ".join(f"{n}." for n in notes))
    assert _version_json(last)["notes"] == notes
    for name in NAMES:
        on_card = name in names
        assert card.calls[name] == (["cuda"] * k + ["cpu"] * (held - k + 1) if on_card else ["cuda"] * held)
    # the learning state: from the step after the track that failed (done counts finished tracks)
    assert [s[0] for s in card.steps] == list(range(held + 1))
    assert all(device_name == "cuda" for _, device_name, _ in card.steps)
    assert [problem for _, _, problem in card.steps] == [None] * k + ["speicher_reicht_nicht"] * (held + 1 - k)
    lines = log.splitlines()
    begin = next(i for i, line in enumerate(lines) if line.endswith(" Phase 4/5: bewertung"))
    end = next(i for i, line in enumerate(lines) if line.endswith(" Phase 5/5: speichern"))
    for name in names:
        [moved] = [i for i, line in enumerate(lines) if line.endswith(f" {MOVE_LOG[name]}")]
        assert begin < moved < end
        assert lines[moved + 1].endswith(f" {torch_line(name, torch.cuda.OutOfMemoryError(REAL[name]))}")
        assert log.count(REAL[name]) == 1
    for name in set(NAMES) - set(names):
        assert MOVE_LOG[name] not in log
    _no_whole_text(json.dumps(last, ensure_ascii=False), json.dumps(_version_json(last), ensure_ascii=False),
                   trainstate.status_path().read_text(encoding="utf-8"))


def test_g2_the_saved_model_is_the_one_without_a_move(lib15, monkeypatch, capsys) -> None:
    plain = Card(monkeypatch, capsys)
    plain_last, _ = plain.execute(train_run.EXIT_DONE)  # its fakes stay, inactive
    moved = Card(monkeypatch, capsys, predict_fails={"crnn": 1, "structnet": 2})
    moved_last, _ = moved.execute(train_run.EXIT_DONE)
    assert moved_last["device_problem"] == "speicher_reicht_nicht" and plain_last["device_problem"] is None
    assert moved_last["quality"] == plain_last["quality"]
    a = predict.load_production(registry.read_version(plain_last["version"]).path)
    b = predict.load_production(registry.read_version(moved_last["version"]).path)
    assert {m.device.type for m in b.model.models if hasattr(m, "device")} == {"cpu"}
    for track in moved.inputs:
        np.testing.assert_array_equal(a.model.predict_proba(track), b.model.predict_proba(track))


def test_g2_another_error_in_the_evaluation_is_still_intern(lib15, monkeypatch, capsys) -> None:
    other = RuntimeError("CUDA error: an illegal memory access was encountered")
    card = Card(monkeypatch, capsys, predict_fails={"crnn": 1}, card_error={"crnn": other})
    last, log = card.execute(train_run.EXIT_NOT_DONE)
    assert (last["result"], last["reason"], last["device"], last["device_problem"]) == ("fehler", "intern", "cuda", None)
    assert last["message"] == "Lernlauf mit internem Fehler beendet (siehe lauf.log)"
    assert card.calls["crnn"] == ["cuda"] and "Grafikspeicher" not in log
    assert "illegal memory access" in "".join(card.errors)  # the traceback, as before


def test_g2_out_of_memory_on_the_cpu_too_ends_as_intern_with_the_problem(lib15, monkeypatch, capsys) -> None:
    on_cpu = RuntimeError("DefaultCPUAllocator: can't allocate memory: you tried to allocate 1 bytes")
    card = Card(monkeypatch, capsys, predict_fails={"crnn": 1}, cpu_error=on_cpu)
    last, log = card.execute(train_run.EXIT_NOT_DONE)
    assert (last["result"], last["reason"], last["device"], last["device_problem"]) == (
        "fehler", "intern", "cuda", "speicher_reicht_nicht")
    assert last["message"] == "Lernlauf mit internem Fehler beendet (siehe lauf.log)"
    assert card.calls["crnn"] == ["cuda", "cpu"] and log.count(MOVE_LOG["crnn"]) == 1
    assert "DefaultCPUAllocator" in "".join(card.errors)  # the CPU's error comes through with its traceback


def test_g2_a_component_that_fell_back_in_the_training_gives_no_second_note(lib15, monkeypatch, capsys) -> None:
    card = Card(monkeypatch, capsys, fit_fails=("crnn",), predict_fails={"crnn": 1})
    last, log = card.execute(train_run.EXIT_DONE)
    assert (last["result"], last["device"], last["device_problem"]) == ("uebernommen", "cuda", "speicher_reicht_nicht")
    assert card.calls["crnn"] == ["cpu"] * card.held and card.calls["structnet"] == ["cuda"] * card.held
    assert last["message"] == (f"Neues Modell aus {last['trained']} Tracks gebaut (noch nicht aktiv). "
                               f"{fallback_note('crnn')}.")
    assert "bei der Bewertung" not in log and _version_json(last)["notes"] == [fallback_note("crnn")]


@pytest.mark.parametrize("moved", [False, True])
def test_g2_a_stop_in_the_evaluation_works_as_before(lib15, monkeypatch, capsys, moved: bool) -> None:
    card = Card(monkeypatch, capsys, predict_fails={"crnn": 1} if moved else {}, stop_at={"structnet": 2})
    last, log = card.execute(train_run.EXIT_NOT_DONE)
    assert (last["result"], last["version"]) == ("abgebrochen", None)
    assert last["message"] == "Lernlauf abgebrochen – nichts übernommen."
    assert last["device_problem"] == ("speicher_reicht_nicht" if moved else None)
    assert len(card.calls["structnet"]) == 2  # the stop is seen before the third track, as before
    assert log.count(MOVE_LOG["crnn"]) == (1 if moved else 0)
    assert not [p.name for p in state.models_dir().glob("v-*")]  # the staged version is removed


def test_g2_a_run_without_trouble_is_unchanged(lib15, monkeypatch, capsys) -> None:
    card = Card(monkeypatch, capsys)
    last, log = card.execute(train_run.EXIT_DONE)
    assert (last["result"], last["device"], last["device_problem"]) == ("uebernommen", "cuda", None)
    assert last["message"] == f"Neues Modell aus {last['trained']} Tracks gebaut (noch nicht aktiv)."
    assert "Grafikspeicher" not in log and "Meldung von torch" not in log
    assert [p for _, _, p in card.steps] == [None] * (card.held + 1)
    assert card.calls == {"crnn": ["cuda"] * card.held, "structnet": ["cuda"] * card.held}
