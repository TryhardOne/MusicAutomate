"""The CPU fallback of structnet when the card runs out of memory (paket A7), as crnn has it.

There is no graphics card on the test machine. Two ways to simulate one:
- _fail_on_cuda: the attempt with device "cuda" raises at once (as tests/test_fitcontrol_models.py
  does for crnn);
- _Card: the attempt with device "cuda" runs the real code on the CPU and raises at one chosen
  place (moving the tensors to the device, the second seed model, the validation), so whatever
  that attempt built before is really there when the fallback starts.
What only a real card shows (how much memory, which call fails, whether empty_cache gives the
memory back) is not tested here.
"""

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import torch
from test_fitcontrol_models import CARD_OUT_OF_MEMORY, OTHER_ERRORS, STRUCT, train  # noqa: F401 - train: fixture
from test_fitcontrol_models import SMALL as CRNN_SMALL
from test_train import audio_cache, call, lib, small  # noqa: F401 - fixtures

import autocue.models.crnn as crnn
import autocue.models.structnet as structnet
from autocue import device, registry, train as train_run, trainstate
from autocue.dataset import TrackData
from autocue.fitcontrol import ComponentStart, EpochDone, TrainingStopped
from autocue.models.crnn import CrnnModel
from autocue.models.structnet import StructNetModel

ONE = replace(STRUCT, n_seeds=1, max_epochs=1)


def _on_card(config: structnet.StructNetConfig = STRUCT, seed: int = 0) -> StructNetModel:
    model = StructNetModel(config, seed=seed)
    model.device = torch.device("cuda")
    return model


def _fail_on_cuda(monkeypatch: pytest.MonkeyPatch, exc: BaseException) -> list[str]:
    original = StructNetModel._fit_on_device
    devices: list[str] = []

    def fake(self: StructNetModel, train: Sequence[TrackData], progress: object) -> None:
        devices.append(self.device.type)
        if self.device.type == "cuda":
            raise exc
        original(self, train, progress)

    monkeypatch.setattr(StructNetModel, "_fit_on_device", fake)
    return devices


def _states(model: StructNetModel) -> list[dict[str, torch.Tensor]]:
    return [net.state_dict() for net in model.nets]


def _assert_same_weights(a: StructNetModel, b: StructNetModel) -> None:
    assert len(a.nets) == len(b.nets)
    for sa, sb in zip(_states(a), _states(b)):
        assert sa.keys() == sb.keys()
        assert all(torch.equal(sa[k], sb[k]) for k in sa), "weights differ"


# ---------------------------------------------------------------- the shared recognition


def test_crnn_and_structnet_ask_the_same_function() -> None:
    assert crnn.card_out_of_memory is device.card_out_of_memory
    assert structnet.card_out_of_memory is device.card_out_of_memory


@pytest.mark.parametrize("exc", CARD_OUT_OF_MEMORY + [torch.cuda.OutOfMemoryError("x")], ids=lambda e: str(e)[:30])
def test_every_form_of_card_out_of_memory_is_recognised(exc: RuntimeError) -> None:
    assert device.card_out_of_memory(exc)


@pytest.mark.parametrize("exc", [e for e in OTHER_ERRORS if isinstance(e, RuntimeError)], ids=lambda e: str(e)[:30])
def test_other_runtime_errors_are_not_out_of_memory(exc: RuntimeError) -> None:
    assert not device.card_out_of_memory(exc)


# ---------------------------------------------------------------- structnet: CUDA out of memory


def test_structnet_falls_back_to_the_cpu_once_when_cuda_runs_out_of_memory(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch
) -> None:
    error = "CUDA out of memory. Tried to allocate 2.00 GiB\nIf reserved but unallocated memory is large try setting"
    devices = _fail_on_cuda(monkeypatch, torch.cuda.OutOfMemoryError(error))
    model = _on_card(ONE)
    messages: list[str] = []
    model.log = messages.append
    model.fit(train)
    assert devices == ["cuda", "cpu"]
    assert model.device.type == "cpu" and len(model.nets) == 1
    assert model.fallback == (
        "structnet: Grafikspeicher reicht nicht (CUDA out of memory); "  # A10: the first sentence only
        "die Komponente wurde einmal auf der CPU gerechnet"
    )
    assert model.fallback in messages
    assert model.predict_proba(train[0].input).shape == (train[0].input.n_bars, 4)


@pytest.mark.parametrize("cls", [StructNetModel, CrnnModel])
def test_only_the_first_line_of_the_error_goes_into_the_message(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, cls: type
) -> None:
    """torch's out-of-memory text runs over several lines; the message keeps the first sentence of the first one."""
    exc = torch.cuda.OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB\nzweite Zeile")
    original = cls._fit_on_device

    def fake(self: object, train: Sequence[TrackData], progress: object) -> None:
        if self.device.type == "cuda":
            raise exc
        original(self, train, progress)

    monkeypatch.setattr(cls, "_fit_on_device", fake)
    model = cls(ONE) if cls is StructNetModel else cls(replace(CRNN_SMALL, epochs=1, members=1))
    model.device = torch.device("cuda")
    model.fit(train)
    assert model.fallback is not None and "(CUDA out of memory);" in model.fallback and "2.00 GiB" not in model.fallback
    assert "zweite Zeile" not in model.fallback and "\n" not in model.fallback


@pytest.mark.parametrize("exc", CARD_OUT_OF_MEMORY, ids=lambda e: str(e)[:30])
def test_structnet_falls_back_to_the_cpu_for_every_form_of_card_out_of_memory(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    devices = _fail_on_cuda(monkeypatch, exc)
    model = _on_card(ONE)
    model.fit(train)
    assert devices == ["cuda", "cpu"] and len(model.nets) == 1
    assert model.fallback is not None and str(exc) in model.fallback


@pytest.mark.parametrize("cls", [StructNetModel, CrnnModel])
def test_the_out_of_memory_class_is_a_fallback_whatever_its_text(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, cls: type
) -> None:
    """torch.cuda.OutOfMemoryError counts by its class, not only by the words "out of memory"."""
    exc = torch.cuda.OutOfMemoryError("Tried to allocate 2.00 GiB")
    original = cls._fit_on_device
    devices: list[str] = []

    def fake(self: object, train: Sequence[TrackData], progress: object) -> None:
        devices.append(self.device.type)
        if self.device.type == "cuda":
            raise exc
        original(self, train, progress)

    monkeypatch.setattr(cls, "_fit_on_device", fake)
    model = cls(ONE) if cls is StructNetModel else cls(replace(CRNN_SMALL, epochs=1, members=1))
    model.device = torch.device("cuda")
    model.fit(train)
    assert devices == ["cuda", "cpu"] and model.fallback is not None and "2.00 GiB" in model.fallback


@pytest.mark.parametrize("exc", OTHER_ERRORS, ids=lambda e: str(e)[:30])
def test_structnet_other_errors_on_cuda_are_not_a_fallback(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    devices = _fail_on_cuda(monkeypatch, exc)
    model = _on_card(ONE)
    with pytest.raises(type(exc)) as raised:
        model.fit(train)
    assert raised.value is exc
    assert devices == ["cuda"] and model.fallback is None and model.nets == []


@pytest.mark.parametrize("exc", CARD_OUT_OF_MEMORY + [torch.cuda.OutOfMemoryError("simulated")], ids=lambda e: str(e)[:30])
def test_structnet_card_out_of_memory_forms_on_the_cpu_are_not_retried(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    calls: list[str] = []

    def fake(self: StructNetModel, train: Sequence[TrackData], progress: object) -> None:
        calls.append(self.device.type)
        if len(calls) > 3:  # a retry loop would otherwise never end
            raise AssertionError("structnet rechnet immer wieder neu")
        raise exc

    monkeypatch.setattr(StructNetModel, "_fit_on_device", fake)
    model = StructNetModel(ONE)
    assert model.device.type == "cpu"
    with pytest.raises(type(exc)) as raised:
        model.fit(train)
    assert raised.value is exc
    assert calls == ["cpu"] and model.fallback is None


def test_structnet_second_attempt_fails_its_error_comes_through(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch
) -> None:
    """As crnn: the message is set before the CPU attempt and stays; the CPU's error propagates, no model."""
    on_cpu = RuntimeError("Fehler beim zweiten Versuch")
    calls: list[str] = []

    def fake(self: StructNetModel, train: Sequence[TrackData], progress: object) -> None:
        calls.append(self.device.type)
        raise torch.cuda.OutOfMemoryError("CUDA out of memory") if self.device.type == "cuda" else on_cpu

    monkeypatch.setattr(StructNetModel, "_fit_on_device", fake)
    model = _on_card(ONE)
    with pytest.raises(RuntimeError) as raised:
        model.fit(train)
    assert raised.value is on_cpu and calls == ["cuda", "cpu"]
    assert model.fallback is not None and model.fallback.startswith("structnet: Grafikspeicher reicht nicht")
    assert model.nets == []


def test_structnet_card_runs_out_of_memory_and_the_cpu_too_is_not_retried_again(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Out of memory on the card, then an out-of-memory form on the CPU: one CPU attempt, its error comes through."""
    on_cpu = torch.cuda.OutOfMemoryError("CUDA out of memory (CPU-Versuch)")
    calls: list[str] = []

    def fake(self: StructNetModel, train: Sequence[TrackData], progress: object) -> None:
        calls.append(self.device.type)
        if len(calls) > 3:  # a retry loop would otherwise never end
            raise AssertionError("structnet rechnet immer wieder neu")
        raise torch.cuda.OutOfMemoryError("CUDA out of memory (Kartenversuch)") if self.device.type == "cuda" else on_cpu

    monkeypatch.setattr(StructNetModel, "_fit_on_device", fake)
    model = _on_card(ONE)
    with pytest.raises(torch.cuda.OutOfMemoryError) as raised:
        model.fit(train)
    assert raised.value is on_cpu and calls == ["cuda", "cpu"]
    assert model.nets == []


def test_structnet_stop_on_the_card_is_never_a_fallback(train: list[TrackData], monkeypatch: pytest.MonkeyPatch) -> None:
    """TrainingStopped (the user's stop) comes through, even when its text speaks of memory."""
    stop = TrainingStopped("out of memory")
    devices = _fail_on_cuda(monkeypatch, stop)
    model = _on_card(ONE)
    with pytest.raises(TrainingStopped) as raised:
        model.fit(train)
    assert raised.value is stop and devices == ["cuda"] and model.fallback is None and model.nets == []


def test_structnet_without_fallback_has_no_message(train: list[TrackData]) -> None:
    model = StructNetModel(ONE)
    model.fit(train)
    assert model.fallback is None


def test_a_second_fit_without_trouble_clears_the_message(train: list[TrackData], monkeypatch: pytest.MonkeyPatch) -> None:
    _fail_on_cuda(monkeypatch, torch.cuda.OutOfMemoryError("CUDA out of memory"))
    model = _on_card(ONE)
    model.fit(train)
    assert model.fallback is not None and model.device.type == "cpu"
    model.fit(train)
    assert model.fallback is None


# ---------------------------------------------------------------- the card fails inside the real fit


class _Card:
    """The attempt with device "cuda" runs the real fit on the CPU and raises exc at one place."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, place: str, exc: BaseException) -> None:
        self.on_card = False
        self.devices: list[str] = []
        self.raised = 0
        fit, to_device, fit_one, val_loss = (StructNetModel._fit_on_device, StructNetModel._to_device,
                                             StructNetModel._fit_one, StructNetModel._val_loss)
        card = self

        def fake_fit(self: StructNetModel, train: Sequence[TrackData], progress: object) -> None:
            card.devices.append(self.device.type)
            if self.device.type != "cuda":
                return fit(self, train, progress)
            card.on_card, self.device = True, torch.device("cpu")
            try:
                return fit(self, train, progress)
            finally:
                card.on_card, self.device = False, torch.device("cuda")

        def fail(where: str) -> None:
            if card.on_card and place == where:
                card.raised += 1
                raise exc

        def fake_to_device(self: StructNetModel, p: object) -> object:
            fail("verschieben")
            return to_device(self, p)

        def fake_fit_one(self: StructNetModel, *args: object) -> object:
            if args[5] == 2:  # member: the second seed model
                fail("zweiter_seed")
            return fit_one(self, *args)

        def fake_val_loss(self: StructNetModel, net: object, batches: object) -> float:
            fail("validieren")
            return val_loss(self, net, batches)

        monkeypatch.setattr(StructNetModel, "_fit_on_device", fake_fit)
        monkeypatch.setattr(StructNetModel, "_to_device", fake_to_device)
        monkeypatch.setattr(StructNetModel, "_fit_one", fake_fit_one)
        monkeypatch.setattr(StructNetModel, "_val_loss", fake_val_loss)


@pytest.mark.parametrize("place", ["verschieben", "zweiter_seed", "validieren"])
def test_out_of_memory_anywhere_in_the_fit_refits_everything_on_the_cpu(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    """All seed models from scratch: the result is the plain CPU fit of the same seed, weight for weight."""
    card = _Card(monkeypatch, place, torch.cuda.OutOfMemoryError("CUDA out of memory. Tried to allocate 1.00 GiB"))
    model = _on_card(STRUCT, seed=5)
    model.fit(train)
    assert card.raised == 1 and card.devices == ["cuda", "cpu"]
    assert model.fallback is not None and "(CUDA out of memory);" in model.fallback  # A10: the first sentence
    plain = StructNetModel(STRUCT, seed=5)
    assert plain.device.type == "cpu"
    plain.fit(train)
    assert len(model.nets) == STRUCT.n_seeds  # nothing of the attempt on the card is left
    _assert_same_weights(model, plain)
    np.testing.assert_array_equal(model.mean, plain.mean)
    np.testing.assert_array_equal(model.std, plain.std)


def test_after_the_fallback_predict_save_and_load_work_as_on_the_cpu(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _Card(monkeypatch, "zweiter_seed", torch.cuda.OutOfMemoryError("CUDA out of memory"))
    model = _on_card(STRUCT, seed=1)
    model.fit(train)
    assert model.device.type == "cpu"
    assert {p.device.type for net in model.nets for p in net.parameters()} == {"cpu"}
    track = train[0].input
    before = model.predict_proba(track)
    model.save(tmp_path / "structnet")
    loaded = StructNetModel.load(tmp_path / "structnet")
    assert loaded.device.type == "cpu" and len(loaded.nets) == STRUCT.n_seeds
    np.testing.assert_array_equal(loaded.predict_proba(track), before)


def test_the_epoch_detail_never_runs_backwards_after_the_structnet_fallback(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """train._seen_again with the events of a real structnet fallback (the card fails in seed model 2)."""
    _Card(monkeypatch, "zweiter_seed", torch.cuda.OutOfMemoryError("CUDA out of memory"))
    run = train_run.TrainingRun("20261204-101500")
    run.writer = trainstate.StatusWriter({}, path=tmp_path / "status.json")
    details: list[str] = []

    def progress(event: object) -> None:
        run._fit_event(event)
        details.append(run.writer.fields["detail"])

    progress(ComponentStart(3, 4, "structnet"))
    _on_card(STRUCT).fit(train, progress=progress)
    epochs = range(1, STRUCT.max_epochs + 1)
    first = [f"structnet: Teilmodell 1 von 2, Epoche {e} von höchstens 4" for e in epochs]
    again = [f"structnet: neu ohne Grafikkarte, Teilmodell {m} von 2, Epoche {e} von höchstens 4"
             for m in (1, 2) for e in epochs]
    assert details == ["structnet", *first, "structnet: neu ohne Grafikkarte", *again]  # A8: the restart at once


# ---------------------------------------------------------------- the run as a whole


def _cards(monkeypatch: pytest.MonkeyPatch, *models: type) -> None:
    """The run decides "cuda"; the given component classes start on cuda and run out of memory there."""
    monkeypatch.setattr(device, "probe", lambda: {"device": "cuda", "problem": None, "detail": None})
    for cls in models:
        init, fit = cls.__init__, cls._fit_on_device

        def on_card(self: object, *args: object, _init=init, **kwargs: object) -> None:
            _init(self, *args, **kwargs)
            self.device = torch.device("cuda")

        def fit_on_device(self: object, train: object, progress: object, _fit=fit, _name=cls.__name__) -> None:
            if self.device.type == "cuda":
                raise torch.cuda.OutOfMemoryError(f"CUDA out of memory ({_name})")
            _fit(self, train, progress)

        monkeypatch.setattr(cls, "__init__", on_card)
        monkeypatch.setattr(cls, "_fit_on_device", fit_on_device)


def _run(capsys: pytest.CaptureFixture[str]) -> tuple[dict, str]:
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    assert train_run.child_main(run) == train_run.EXIT_DONE
    printed = capsys.readouterr().out  # what the child writes to lauf.log
    code, document = call(capsys, "lernstand")
    assert code == 0
    return document["learning"]["last"], printed


STRUCT_NOTE = ("structnet: Grafikspeicher reicht nicht (CUDA out of memory (StructNetModel)); die Komponente wurde "
               "einmal auf der CPU gerechnet")
CRNN_NOTE = ("crnn: Grafikspeicher reicht nicht (CUDA out of memory (CrnnModel)); die Komponente wurde einmal auf "
             "der CPU gerechnet")


def test_a_run_whose_structnet_runs_out_of_memory_is_accepted_on_cuda(lib, monkeypatch, capsys) -> None:
    _cards(monkeypatch, StructNetModel)
    last, printed = _run(capsys)
    assert last["result"] == "uebernommen"
    assert (last["device"], last["device_problem"]) == ("cuda", "speicher_reicht_nicht")
    assert last["message"].endswith(f"{STRUCT_NOTE}.") and "crnn:" not in last["message"]  # A10: a sentence
    assert STRUCT_NOTE in printed
    meta = registry.read_version(last["version"]).path.joinpath("version.json").read_text(encoding="utf-8")
    assert meta.count(STRUCT_NOTE) == 1


def test_a_run_whose_crnn_and_structnet_run_out_of_memory_names_both(lib, monkeypatch, capsys) -> None:
    _cards(monkeypatch, CrnnModel, StructNetModel)
    last, printed = _run(capsys)
    assert last["result"] == "uebernommen"
    assert (last["device"], last["device_problem"]) == ("cuda", "speicher_reicht_nicht")
    assert last["message"].endswith(f"{CRNN_NOTE}. {STRUCT_NOTE}.")  # A10: one sentence per component
    assert CRNN_NOTE in printed and STRUCT_NOTE in printed
