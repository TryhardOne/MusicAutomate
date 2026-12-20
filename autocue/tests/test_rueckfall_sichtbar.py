"""The CPU fallback of crnn and structnet is visible at once (paket A8): event, detail, learning state, lauf.log.

There is no graphics card on the test machine. The card is simulated as in
tests/test_structnet_fallback.py: the attempt with device "cuda" either raises at once (the card
fails before the first epoch: moving the tracks, the first batch) or runs the real fit on the CPU
and raises after one chosen epoch (the card fails in the middle of the training). What only a real
card shows (which call fails, whether empty_cache gives the memory back, how long the CPU takes) is
not tested here.
"""

from collections.abc import Sequence
from dataclasses import replace

import pytest
import torch
from test_fitcontrol_models import SMALL as CRNN_SMALL
from test_fitcontrol_models import STRUCT, train  # noqa: F401 - train: fixture
from test_train import audio_cache, call, lib, small  # noqa: F401 - fixtures

from autocue import device, train as train_run, trainstate
from autocue.dataset import TrackData
from autocue.fitcontrol import ComponentRestart, ComponentStart, EpochDone, TrainingStopped
from autocue.models.crnn import CrnnModel
from autocue.models.structnet import StructNetModel

CRNN = replace(CRNN_SMALL, epochs=2, members=2)
STRUCTNET = replace(STRUCT, n_seeds=2, max_epochs=2)  # patience 60: no seed model stops early
MODELS = {"crnn": (CrnnModel, CRNN), "structnet": (StructNetModel, STRUCTNET)}

RESTART_DETAIL = {"crnn": "crnn: neu ohne Grafikkarte", "structnet": "structnet: neu ohne Grafikkarte"}
RESTART_LOG = {name: f"{name}: Grafikspeicher reicht nicht – die Komponente wird jetzt ohne Grafikkarte neu gerechnet"
               for name in MODELS}


def _epochs(name: str) -> list[EpochDone]:
    """Every EpochDone of a complete fit of the small configuration, in order."""
    cls, config = MODELS[name]
    members = config.members if cls is CrnnModel else config.n_seeds
    epochs = config.epochs if cls is CrnnModel else config.max_epochs
    return [EpochDone(name, m, members, e, epochs) for m in range(1, members + 1) for e in range(1, epochs + 1)]


def _card(monkeypatch: pytest.MonkeyPatch, cls: type, fail_after: EpochDone | None) -> list[str]:
    """The attempt on "cuda" runs out of memory: at once (fail_after None) or right after the epoch fail_after."""
    original = cls._fit_on_device
    devices: list[str] = []

    def fake(self: object, train: Sequence[TrackData], progress: object) -> None:
        devices.append(self.device.type)
        if self.device.type != "cuda":
            return original(self, train, progress)
        if fail_after is None:
            raise torch.cuda.OutOfMemoryError("CUDA out of memory. Tried to allocate 1.00 GiB")

        def watched(event: object) -> None:
            if progress is not None:
                progress(event)
            if event == fail_after:
                raise torch.cuda.OutOfMemoryError("CUDA out of memory. Tried to allocate 1.00 GiB")

        self.device = torch.device("cpu")  # the real code computes here, as if on the card
        try:
            return original(self, train, watched)
        finally:
            self.device = torch.device("cuda")

    monkeypatch.setattr(cls, "_fit_on_device", fake)
    return devices


def _on_card(name: str) -> CrnnModel | StructNetModel:
    cls, config = MODELS[name]
    model = cls(config, seed=2)
    model.device = torch.device("cuda")
    return model


# ---------------------------------------------------------------- the models report the restart


@pytest.mark.parametrize("name", ["crnn", "structnet"])
@pytest.mark.parametrize("where", ["vor_der_ersten_epoche", "mitten_im_training"])
def test_the_fallback_reports_one_restart_between_the_two_attempts(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, name: str, where: str
) -> None:
    cls = MODELS[name][0]
    fail_after = None if where == "vor_der_ersten_epoche" else _epochs(name)[1]
    devices = _card(monkeypatch, cls, fail_after)
    model = _on_card(name)
    seen: list[tuple[object, str | None, str]] = []  # event, model.fallback and model.device at that moment
    model.fit(train, progress=lambda event: seen.append((event, model.fallback, model.device.type)))
    events = [event for event, _, _ in seen]
    first = [] if fail_after is None else _epochs(name)[:2]
    assert devices == ["cuda", "cpu"]
    assert events == [*first, ComponentRestart(name, model.fallback), *_epochs(name)]
    assert model.fallback is not None and model.fallback.startswith(f"{name}: Grafikspeicher reicht nicht")
    restart = [(fallback, on) for event, fallback, on in seen if isinstance(event, ComponentRestart)]
    assert restart == [(model.fallback, "cpu")]  # after the fallback was set, before the CPU attempt
    assert model.nets and len(model.nets) == 2


@pytest.mark.parametrize("name", ["crnn", "structnet"])
def test_without_a_fallback_there_is_no_restart(train: list[TrackData], name: str) -> None:
    cls, config = MODELS[name]
    events: list[object] = []
    cls(config, seed=2).fit(train, progress=events.append)
    assert events == _epochs(name)


@pytest.mark.parametrize("name", ["crnn", "structnet"])
def test_the_fallback_without_a_callback_runs_as_before(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    devices = _card(monkeypatch, MODELS[name][0], None)
    model = _on_card(name)
    model.fit(train)
    assert devices == ["cuda", "cpu"] and model.fallback is not None and len(model.nets) == 2


@pytest.mark.parametrize("name", ["crnn", "structnet"])
def test_a_caller_that_ignores_the_restart_still_gets_the_cpu_fit(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    devices = _card(monkeypatch, MODELS[name][0], None)
    model = _on_card(name)
    epochs: list[EpochDone] = []

    def knows_epochs_only(event: object) -> None:
        if isinstance(event, EpochDone):
            epochs.append(event)

    model.fit(train, progress=knows_epochs_only)
    assert devices == ["cuda", "cpu"] and epochs == _epochs(name) and len(model.nets) == 2


@pytest.mark.parametrize("name", ["crnn", "structnet"])
@pytest.mark.parametrize("where", ["vor_der_ersten_epoche", "mitten_im_training"])
def test_a_stop_at_the_restart_ends_the_fit_without_a_half_model(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, name: str, where: str
) -> None:
    fail_after = None if where == "vor_der_ersten_epoche" else _epochs(name)[1]
    devices = _card(monkeypatch, MODELS[name][0], fail_after)
    model = _on_card(name)

    def stop(event: object) -> None:
        if isinstance(event, ComponentRestart):
            raise TrainingStopped

    with pytest.raises(TrainingStopped):
        model.fit(train, progress=stop)
    assert devices == ["cuda"] and model.fallback is not None and model.nets == []
    with pytest.raises(RuntimeError, match="nicht trainiert"):
        model.predict_proba(train[0].input)


@pytest.mark.parametrize("name", ["crnn", "structnet"])
def test_no_restart_on_the_cpu_for_other_errors_or_for_a_stop(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    cls = MODELS[name][0]
    raised: list[BaseException] = []

    def fake(self: object, train: Sequence[TrackData], progress: object) -> None:
        raise raised[-1]

    monkeypatch.setattr(cls, "_fit_on_device", fake)
    for on, exc in (("cpu", torch.cuda.OutOfMemoryError("CUDA out of memory")),
                    ("cuda", RuntimeError("CUDA error: an illegal memory access was encountered")),
                    ("cuda", TrainingStopped("out of memory"))):
        raised.append(exc)
        model = cls(MODELS[name][1])
        model.device = torch.device(on)
        events: list[object] = []
        with pytest.raises(type(exc)):
            model.fit(train, progress=events.append)
        assert events == [] and model.fallback is None


# ---------------------------------------------------------------- the run shows it at once


def _run_for(tmp_path, device_name: str, problem: str | None) -> train_run.TrainingRun:  # noqa: ANN001
    run = train_run.TrainingRun("20261204-101500")
    run.writer = trainstate.StatusWriter({}, path=tmp_path / "status.json")
    run.device, run.device_problem = device_name, problem
    run.writer.update(force=True, device=device_name, device_problem=problem)
    return run


def test_the_restart_sets_detail_problem_and_log_line_at_once(tmp_path, capsys) -> None:
    run = _run_for(tmp_path, "cuda", None)
    note = "crnn: Grafikspeicher reicht nicht (CUDA out of memory); die Komponente wurde einmal auf der CPU gerechnet"
    run._fit_event(ComponentStart(2, 4, "crnn"))
    capsys.readouterr()
    run._fit_event(ComponentRestart("crnn", note))
    on_disk = trainstate.read_status(tmp_path / "status.json")  # written at once, not only within a second
    assert (on_disk["detail"], on_disk["device"], on_disk["device_problem"]) == (
        "crnn: neu ohne Grafikkarte", "cuda", "speicher_reicht_nicht")
    assert (run.device, run.device_problem) == ("cuda", "speicher_reicht_nicht")
    assert capsys.readouterr().out.endswith(f" {RESTART_LOG['crnn']}\n")
    run._fit_event(EpochDone("crnn", 1, 3, 1, 50))
    assert run.writer.fields["detail"] == "crnn: neu ohne Grafikkarte, Teilmodell 1 von 3, Epoche 1 von 50"
    run._fit_event(ComponentStart(3, 4, "structnet"))
    run._fit_event(EpochDone("structnet", 1, 4, 1, 40))
    assert run.writer.fields["detail"] == "structnet: Teilmodell 1 von 4, Epoche 1 von höchstens 40"


@pytest.mark.parametrize("problem", ["erzwungen", "keine_karte"])
def test_a_restart_on_the_cpu_leaves_the_problem_alone(tmp_path, problem: str) -> None:
    run = _run_for(tmp_path, "cpu", problem)
    run._fit_event(ComponentRestart("crnn", "crnn: Grafikspeicher reicht nicht"))
    assert (run.device, run.device_problem) == ("cpu", problem)
    assert trainstate.read_status(tmp_path / "status.json")["device_problem"] == problem


def _run_on_card(monkeypatch, capsys, *failing: type, force_cpu: bool = False) -> dict:  # noqa: ANN001
    """A whole run whose probe finds a card; the given classes run out of memory at once on it.

    Returns what was seen: the lernstand and lauf.log when each CPU attempt started, the detail after
    every fit event, the fit events, the final last and the whole of lauf.log.
    """
    monkeypatch.setattr(device, "probe", lambda: {"device": "cuda", "problem": None, "detail": None})
    seen: dict = {"at_cpu_attempt": [], "details": [], "events": []}
    printed: list[str] = []
    for cls in failing:
        init, fit = cls.__init__, cls._fit_on_device

        def on_card(self: object, *args: object, _init=init, **kwargs: object) -> None:
            _init(self, *args, **kwargs)
            self.device = torch.device("cuda")

        def fit_on_device(self: object, train: object, progress: object, _fit=fit, _name=cls.__name__) -> None:
            if self.device.type == "cuda":
                raise torch.cuda.OutOfMemoryError(f"CUDA out of memory ({_name})")
            printed.append(capsys.readouterr().out)
            code, document = call(capsys, "lernstand")
            assert code == 0
            seen["at_cpu_attempt"].append((document["learning"], "".join(printed)))
            _fit(self, train, progress)

        monkeypatch.setattr(cls, "__init__", on_card)
        monkeypatch.setattr(cls, "_fit_on_device", fit_on_device)
    fit_event = train_run.TrainingRun._fit_event

    def watched(self: train_run.TrainingRun, event: object) -> None:
        fit_event(self, event)
        seen["events"].append(event)
        seen["details"].append((event, self.writer.fields["detail"]))

    monkeypatch.setattr(train_run.TrainingRun, "_fit_event", watched)
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    assert train_run.child_main(run, force_cpu=force_cpu) == train_run.EXIT_DONE
    printed.append(capsys.readouterr().out)
    code, document = call(capsys, "lernstand")
    assert code == 0
    seen["last"], seen["log"] = document["learning"]["last"], "".join(printed)
    return seen


NOTE = {
    "crnn": "crnn: Grafikspeicher reicht nicht (CUDA out of memory (CrnnModel)); die Komponente wurde einmal auf der "
            "CPU gerechnet",
    "structnet": "structnet: Grafikspeicher reicht nicht (CUDA out of memory (StructNetModel)); die Komponente wurde "
                 "einmal auf der CPU gerechnet",
}


@pytest.mark.parametrize("name", ["crnn", "structnet"])
def test_a_card_that_fails_before_the_first_epoch_shows_at_once(lib, monkeypatch, capsys, name: str) -> None:
    seen = _run_on_card(monkeypatch, capsys, MODELS[name][0])
    [(learning, log_so_far)] = seen["at_cpu_attempt"]
    assert learning["state"] == "laeuft"
    assert (learning["device"], learning["device_problem"]) == ("cuda", "speicher_reicht_nicht")
    assert learning["detail"] == RESTART_DETAIL[name]
    assert log_so_far.count(RESTART_LOG[name]) == 1  # before the first epoch of the CPU attempt
    assert NOTE[name] not in log_so_far  # the line in the past tense comes when the component is done
    restart = [i for i, e in enumerate(seen["events"]) if isinstance(e, ComponentRestart)]
    assert [seen["events"][i] for i in restart] == [ComponentRestart(name, NOTE[name])]
    after = [d for e, d in seen["details"][restart[0]:] if isinstance(e, EpochDone) and e.component == name]
    assert after and all(d.startswith(f"{name}: neu ohne Grafikkarte, ") for d in after)
    others = [d for e, d in seen["details"] if isinstance(e, EpochDone) and e.component != name]
    assert others and not any("neu ohne Grafikkarte" in d for d in others)
    last = seen["last"]
    assert last["result"] == "uebernommen"
    assert (last["device"], last["device_problem"]) == ("cuda", "speicher_reicht_nicht")
    assert last["message"].endswith(f"{NOTE[name]}.")  # A10: the note is a sentence
    log = seen["log"]
    lines = log.splitlines()
    restart_line = [i for i, line in enumerate(lines) if line.endswith(f" {RESTART_LOG[name]}")]
    note_line = [i for i, line in enumerate(lines) if line.endswith(f" {NOTE[name]}") and " Ende: " not in line]
    end_line = [i for i, line in enumerate(lines) if " Ende: uebernommen" in line]
    assert len(restart_line) == len(note_line) == len(end_line) == 1  # EnsembleModel's line in the past, unchanged
    assert restart_line[0] < note_line[0] < end_line[0] and lines[end_line[0]].endswith(f"{NOTE[name]}.")


def test_a_run_without_fallback_shows_nothing_of_it(lib, monkeypatch, capsys) -> None:
    seen = _run_on_card(monkeypatch, capsys)
    assert not any(isinstance(e, ComponentRestart) for e in seen["events"])
    assert not any("neu ohne Grafikkarte" in (d or "") for _, d in seen["details"])
    assert "ohne Grafikkarte" not in seen["log"] and "Grafikspeicher" not in seen["log"]
    last = seen["last"]
    assert (last["result"], last["device"], last["device_problem"]) == ("uebernommen", "cuda", None)


def test_a_cpu_run_has_no_restart_and_stays_forced(lib, monkeypatch, capsys) -> None:
    """--cpu: the models are built for the CPU, so a card that would run out of memory is never asked."""
    seen = _run_on_card(monkeypatch, capsys, CrnnModel, StructNetModel, force_cpu=True)
    assert not any(isinstance(e, ComponentRestart) for e in seen["events"])
    assert len(seen["at_cpu_attempt"]) == 2  # each fitted once, on the CPU
    assert all(learning["device_problem"] == "erzwungen" for learning, _ in seen["at_cpu_attempt"])
    assert "Grafikspeicher" not in seen["log"]
    last = seen["last"]
    assert (last["result"], last["device"], last["device_problem"]) == ("uebernommen", "cpu", "erzwungen")


# ---------------------------------------------------------------- runs that end without a new model


def _crnn_falls_back_then(monkeypatch, capsys, then: str) -> dict:  # noqa: ANN001
    """A whole run in which crnn runs out of memory on the card at once; then the CPU attempt fails ("cpu_fehler"),
    the stop file appears at its first epoch ("stopp"), or the evaluation after the training fails ("bewertung")."""
    monkeypatch.setattr(device, "probe", lambda: {"device": "cuda", "problem": None, "detail": None})
    run = trainstate.new_run_id()
    init, fit = CrnnModel.__init__, CrnnModel._fit_on_device

    def on_card(self: CrnnModel, *args: object, **kwargs: object) -> None:
        init(self, *args, **kwargs)
        self.device = torch.device("cuda")

    def fit_on_device(self: CrnnModel, train: object, progress: object) -> None:
        if self.device.type == "cuda":
            raise torch.cuda.OutOfMemoryError("CUDA out of memory (CrnnModel)")
        if then == "cpu_fehler":
            raise RuntimeError("DefaultCPUAllocator: can't allocate memory: you tried to allocate 1 bytes")

        def watched(event: object) -> None:
            if then == "stopp" and isinstance(event, EpochDone):
                trainstate.stop_path(run).write_text("")
            progress(event)

        fit(self, train, watched)

    def evaluation(self: train_run.TrainingRun, *args: object) -> None:
        raise RuntimeError("simulated failure in the evaluation")

    monkeypatch.setattr(CrnnModel, "__init__", on_card)
    monkeypatch.setattr(CrnnModel, "_fit_on_device", fit_on_device)
    if then == "bewertung":
        monkeypatch.setattr(train_run.TrainingRun, "_evaluation", evaluation)
    trainstate.run_dir(run).mkdir(parents=True)
    assert train_run.child_main(run) == train_run.EXIT_NOT_DONE
    log = capsys.readouterr().out
    code, document = call(capsys, "lernstand")
    assert code == 0
    assert log.count(RESTART_LOG["crnn"]) == 1
    return document["learning"]["last"]


@pytest.mark.parametrize(("then", "result", "message"), [
    ("cpu_fehler", "fehler", "Lernlauf mit internem Fehler beendet (siehe lauf.log)"),
    ("stopp", "abgebrochen", "Lernlauf abgebrochen – nichts übernommen."),
    ("bewertung", "fehler", "Lernlauf mit internem Fehler beendet (siehe lauf.log)"),  # so already before A8
])
def test_a_run_that_ends_without_a_model_keeps_the_problem_without_the_sentence(
        lib, monkeypatch, capsys, then: str, result: str, message: str) -> None:
    """Contract 5: once the card ran out of memory, last.device_problem says so whatever the result; the sentence
    about it is in last.message only when the run ends with "uebernommen"."""
    last = _crnn_falls_back_then(monkeypatch, capsys, then)
    assert (last["result"], last["device"], last["device_problem"]) == (result, "cuda", "speicher_reicht_nicht")
    assert last["message"] == message
