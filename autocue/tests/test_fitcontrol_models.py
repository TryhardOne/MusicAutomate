"""Long fits on machines without a graphics card: crnn without padding on the CPU, progress and
stop callbacks per epoch / component, the CPU fallback of crnn when CUDA runs out of memory."""

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import torch
from test_dataset import bar_ms, make_folds, make_record, write_features
from test_ensemble import FakeConfig, FakeModel, _fake  # noqa: F401 - FakeConfig: config_cls of _component

import autocue.models.crnn as crnn
from autocue.dataset import Dataset, TrackData
from autocue.ensemble import EnsembleModel
from autocue.fitcontrol import ComponentStart, EpochDone, TrainingStopped
from autocue.models.crnn import CrnnConfig, CrnnModel
from autocue.models.structnet import DEFAULT_CONFIG, StructNetModel

# The parts of the network that depend on the padded rows are all switched on: augmentation
# (random draws per row), dropout between the two GRU layers (mask over the padded tensor).
SMALL = CrnnConfig(
    channels=(8,), bar_dim=16, model_dim=32, hidden=16, layers=2, dropout=0.3, augment=True,
    epochs=3, lr=1e-2, batch_bars=4096, members=2,
)
STRUCT = replace(
    DEFAULT_CONFIG, d_model=16, n_heads=2, n_layers=1, n_seeds=2, max_epochs=4, patience=60, lr=1e-2,
)


@pytest.fixture(scope="module")
def train(tmp_path_factory: pytest.TempPathFactory) -> list[TrackData]:
    """20 training tracks (inner folds 0..3) whose only cue is the bar where the music gets loud."""
    features_dir = tmp_path_factory.mktemp("features")
    records, fold_of = [], {}
    for i in range(20):
        tid = f"j{i:02d}"
        jump = 20 + 4 * (i % 12)
        record = make_record(tid, [(bar_ms(jump), "")])
        write_features(features_dir, record, np.where(np.arange(120) < jump, -40.0, -10.0))
        records.append(record)
        fold_of[tid] = i % 4
    dataset = Dataset(records, make_folds(fold_of), features_dir=features_dir)
    return list(dataset.iter_tracks(dataset.cv_ids()))


def _states(nets: Sequence[torch.nn.Module]) -> list[dict[str, torch.Tensor]]:
    return [net.state_dict() for net in nets]


def _assert_same_weights(a: Sequence[torch.nn.Module], b: Sequence[torch.nn.Module]) -> None:
    assert len(a) == len(b)
    for sa, sb in zip(_states(a), _states(b)):
        assert sa.keys() == sb.keys()
        assert all(torch.equal(sa[k], sb[k]) for k in sa), "weights differ"


# ---------------------------------------------------------------- crnn: padding


def test_padding_rule_cuda_pads_and_cpu_does_not() -> None:
    """cuda keeps the batches padded to batch_bars (as before); every other device does not."""
    assert crnn.fill_bars(SMALL, torch.device("cuda")) == SMALL.batch_bars
    assert crnn.fill_bars(SMALL, torch.device("cuda:0")) == SMALL.batch_bars
    assert crnn.fill_bars(SMALL, torch.device("cpu")) == 0


def test_cpu_fit_builds_unpadded_batches(train: list[TrackData], monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    original = crnn._Store.batch

    def spy(self: crnn._Store, tracks: Sequence[int], fill: int = 0) -> dict[str, torch.Tensor]:
        seen.append(fill)
        out = original(self, tracks, fill)
        assert len(out["lengths"]) == len(tracks)  # no empty rows
        return out

    monkeypatch.setattr(crnn._Store, "batch", spy)
    CrnnModel(replace(SMALL, epochs=1, members=1)).fit(train)
    assert seen and set(seen) == {0}


def test_fit_without_padding_equals_the_padded_fit(train: list[TrackData], monkeypatch: pytest.MonkeyPatch) -> None:
    """Same seed, same random draws: the only difference left is float rounding of the GRU over a
    different number of rows (measured below 1e-7 per output on a single GRU call; the tolerance
    leaves room for three epochs of training on top of that)."""
    unpadded = CrnnModel(SMALL, seed=1)
    unpadded.fit(train)
    monkeypatch.setattr(crnn, "fill_bars", lambda config, device: config.batch_bars)  # the cuda rule on the CPU
    padded = CrnnModel(SMALL, seed=1)
    padded.fit(train)
    for a, b in zip(unpadded.history, padded.history):
        assert a["best_epoch"] == b["best_epoch"]
        assert a["val_loss"] == pytest.approx(b["val_loss"], abs=1e-5)
    track = train[0].input
    np.testing.assert_allclose(unpadded.predict_proba(track), padded.predict_proba(track), atol=1e-5)


# ---------------------------------------------------------------- crnn: progress and stop


def test_crnn_reports_every_epoch_of_every_member(train: list[TrackData]) -> None:
    calls: list[EpochDone] = []
    CrnnModel(SMALL).fit(train, progress=calls.append)
    assert calls == [EpochDone("crnn", m, 2, e, 3) for m in (1, 2) for e in (1, 2, 3)]


def test_crnn_without_callback_is_bitwise_the_same(train: list[TrackData]) -> None:
    config = replace(SMALL, epochs=2, members=1)
    plain, watched = CrnnModel(config, seed=3), CrnnModel(config, seed=3)
    plain.fit(train)
    watched.fit(train, progress=lambda _: None)
    _assert_same_weights(plain.nets, watched.nets)
    assert [h["val_loss"] for h in plain.history] == [h["val_loss"] for h in watched.history]


@pytest.mark.parametrize("member", [1, 2])
def test_crnn_stop_ends_the_fit_at_once_and_keeps_no_half_model(train: list[TrackData], member: int) -> None:
    """Stopped in the second member, the first one is complete; it must not be left as a model."""
    calls: list[EpochDone] = []

    def stop(event: EpochDone) -> None:
        calls.append(event)
        if event.member == member:
            raise TrainingStopped

    model = CrnnModel(replace(SMALL, epochs=3))
    with pytest.raises(TrainingStopped):
        model.fit(train, progress=stop)
    assert calls == [EpochDone("crnn", m, 2, e, 3) for m in range(1, member) for e in (1, 2, 3)] + [
        EpochDone("crnn", member, 2, 1, 3)
    ]
    assert model.nets == [] and model.history == []
    with pytest.raises(RuntimeError, match="nicht trainiert"):
        model.predict_proba(train[0].input)


# ---------------------------------------------------------------- crnn: CUDA out of memory


def test_crnn_falls_back_to_the_cpu_once_when_cuda_runs_out_of_memory(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulated: there is no graphics card here. The component is refitted on the CPU once."""
    original = CrnnModel._fit_on_device
    devices: list[str] = []

    def fake(self: CrnnModel, train: Sequence[TrackData], progress: object) -> None:
        devices.append(self.device.type)
        if self.device.type == "cuda":
            raise torch.cuda.OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB")
        original(self, train, progress)

    monkeypatch.setattr(CrnnModel, "_fit_on_device", fake)
    model = CrnnModel(replace(SMALL, epochs=1, members=1))
    model.device = torch.device("cuda")
    messages: list[str] = []
    model.log = messages.append
    model.fit(train)
    assert devices == ["cuda", "cpu"]
    assert model.device.type == "cpu" and len(model.nets) == 1
    assert model.fallback is not None and "Grafikspeicher" in model.fallback and "CPU" in model.fallback
    assert model.fallback in messages
    assert model.predict_proba(train[0].input).shape == (train[0].input.n_bars, 4)


# The other forms in which the card runs out of memory, as torch words them: a failed CUDA call
# (C10_CUDA_CHECK -> "CUDA error: " + cudaGetErrorString, include/c10/cuda/CUDAException.h:40),
# cuDNN (AT_CUDNN_CHECK, include/ATen/cuda/Exceptions.h:43-56) and cuBLAS (TORCH_CUDABLAS_CHECK, :62-69).
CARD_OUT_OF_MEMORY = [
    torch.AcceleratorError("CUDA error: out of memory"),
    RuntimeError("cuDNN error: CUDNN_STATUS_ALLOC_FAILED"),
    RuntimeError("CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling `cublasCreate(handle)`"),
]
OTHER_ERRORS = [
    torch.AcceleratorError("CUDA error: an illegal memory access was encountered"),
    RuntimeError(
        "cuDNN error: CUDNN_STATUS_NOT_SUPPORTED. This error may appear if you passed in a non-contiguous input."
    ),
    ValueError("out of memory"),  # not a torch error, whatever it says
]


def _fail_on_cuda(monkeypatch: pytest.MonkeyPatch, exc: BaseException) -> list[str]:
    original = CrnnModel._fit_on_device
    devices: list[str] = []

    def fake(self: CrnnModel, train: Sequence[TrackData], progress: object) -> None:
        devices.append(self.device.type)
        if self.device.type == "cuda":
            raise exc
        original(self, train, progress)

    monkeypatch.setattr(CrnnModel, "_fit_on_device", fake)
    return devices


@pytest.mark.parametrize("exc", CARD_OUT_OF_MEMORY, ids=lambda e: str(e)[:30])
def test_crnn_falls_back_to_the_cpu_for_every_form_of_card_out_of_memory(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    devices = _fail_on_cuda(monkeypatch, exc)
    model = CrnnModel(replace(SMALL, epochs=1, members=1))
    model.device = torch.device("cuda")
    model.fit(train)
    assert devices == ["cuda", "cpu"] and len(model.nets) == 1
    assert model.fallback is not None and str(exc) in model.fallback


@pytest.mark.parametrize("exc", OTHER_ERRORS, ids=lambda e: str(e)[:30])
def test_crnn_other_errors_on_cuda_are_not_a_fallback(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    devices = _fail_on_cuda(monkeypatch, exc)
    model = CrnnModel(replace(SMALL, epochs=1, members=1))
    model.device = torch.device("cuda")
    with pytest.raises(type(exc)):
        model.fit(train)
    assert devices == ["cuda"] and model.fallback is None and model.nets == []


@pytest.mark.parametrize("exc", CARD_OUT_OF_MEMORY, ids=lambda e: str(e)[:30])
def test_crnn_card_out_of_memory_forms_on_the_cpu_are_not_retried(
    train: list[TrackData], monkeypatch: pytest.MonkeyPatch, exc: BaseException
) -> None:
    calls: list[str] = []

    def fake(self: CrnnModel, train: Sequence[TrackData], progress: object) -> None:
        calls.append(self.device.type)
        raise exc

    monkeypatch.setattr(CrnnModel, "_fit_on_device", fake)
    model = CrnnModel(SMALL)
    with pytest.raises(type(exc)):
        model.fit(train)
    assert calls == ["cpu"] and model.fallback is None


def test_crnn_out_of_memory_on_the_cpu_is_not_retried(train: list[TrackData], monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake(self: CrnnModel, train: Sequence[TrackData], progress: object) -> None:
        calls.append(self.device.type)
        raise torch.cuda.OutOfMemoryError("simulated")

    monkeypatch.setattr(CrnnModel, "_fit_on_device", fake)
    model = CrnnModel(SMALL)
    with pytest.raises(torch.cuda.OutOfMemoryError):
        model.fit(train)
    assert calls == ["cpu"] and model.fallback is None


def test_crnn_without_fallback_has_no_message(train: list[TrackData]) -> None:
    model = CrnnModel(replace(SMALL, epochs=1, members=1))
    model.fit(train)
    assert model.fallback is None


# ---------------------------------------------------------------- structnet


def test_structnet_reports_every_epoch_of_every_seed_model(train: list[TrackData]) -> None:
    calls: list[EpochDone] = []
    StructNetModel(STRUCT, seed=0).fit(train, progress=calls.append)
    assert calls == [EpochDone("structnet", k, 2, e, 4) for k in (1, 2) for e in (1, 2, 3, 4)]


def test_structnet_reports_the_epoch_that_stops_early(train: list[TrackData]) -> None:
    """Early stopping ends a seed model before max_epochs; its last report is that epoch."""
    config = replace(STRUCT, n_seeds=1, max_epochs=40, patience=1, lr=3e-1)
    calls: list[EpochDone] = []
    model = StructNetModel(config, seed=0)
    logs: list[str] = []
    model.log = logs.append
    model.fit(train, progress=calls.append)
    last = int(logs[-1].split(" von ")[1].split(",")[0])  # "beste Epoche b von <last>, ..."
    assert last < 40 and [c.epoch for c in calls] == list(range(1, last + 1))
    assert all(c.epochs == 40 and c.member == 1 and c.members == 1 for c in calls)


def test_structnet_without_callback_is_bitwise_the_same(train: list[TrackData]) -> None:
    config = replace(STRUCT, n_seeds=1, max_epochs=2)
    plain, watched = StructNetModel(config, seed=2), StructNetModel(config, seed=2)
    plain.fit(train)
    watched.fit(train, progress=lambda _: None)
    _assert_same_weights(plain.nets, watched.nets)


@pytest.mark.parametrize("member", [1, 2])
def test_structnet_stop_ends_the_fit_and_keeps_no_half_model(train: list[TrackData], member: int) -> None:
    """Stopped in the second seed, the first net is complete; it must not be left as a model."""
    calls: list[EpochDone] = []

    def stop(event: EpochDone) -> None:
        calls.append(event)
        if event.member == member:
            raise TrainingStopped

    model = StructNetModel(STRUCT, seed=0)
    with pytest.raises(TrainingStopped):
        model.fit(train, progress=stop)
    assert calls[-1].member == member and calls[-1].epoch == 1 and len(calls) == 1 + (member - 1) * STRUCT.max_epochs
    assert model.nets == []
    with pytest.raises(RuntimeError, match="nicht trainiert"):
        model.predict_proba(train[0].input)


# ---------------------------------------------------------------- ensemble


class ProgressFake(FakeModel):
    """A fake component whose fit takes a progress callback (like crnn / structnet)."""

    def fit(self, train: Sequence[TrackData], progress: object = None) -> None:
        super().fit(train)
        if progress is not None:
            progress(EpochDone("fake", 1, 1, 1, 1))


class FallbackFake(FakeModel):
    def fit(self, train: Sequence[TrackData]) -> None:
        super().fit(train)
        self.fallback = "crnn: Grafikspeicher reicht nicht, einmal auf der CPU gerechnet"


def _component(name: str, cls: str):  # noqa: ANN202 - a Component
    return replace(_fake(name), module=__name__, cls=cls, config_cls="FakeConfig")


def test_ensemble_reports_each_component_and_passes_the_callback_on(train: list[TrackData]) -> None:
    recipe = [_fake("a"), _component("b", "ProgressFake"), _fake("c")]
    events: list[object] = []
    EnsembleModel(recipe).fit(train, progress=events.append)
    assert events == [
        ComponentStart(1, 3, "a"),
        ComponentStart(2, 3, "b"),
        EpochDone("fake", 1, 1, 1, 1),
        ComponentStart(3, 3, "c"),
    ]


def test_ensemble_without_callback_fits_as_before(train: list[TrackData]) -> None:
    recipe = [_fake("a"), _component("b", "ProgressFake")]
    model = EnsembleModel(recipe)
    model.fit(train)
    assert len(model.models) == 2 and model.notes == []


def test_ensemble_stop_between_components_leaves_nothing_to_save(train: list[TrackData], tmp_path: Path) -> None:
    def stop(event: object) -> None:
        if isinstance(event, ComponentStart) and event.index == 2:
            raise TrainingStopped

    model = EnsembleModel([_fake("a"), _fake("b")])
    with pytest.raises(TrainingStopped):
        model.fit(train, progress=stop)
    with pytest.raises(RuntimeError, match="nichts zu speichern"):
        model.save(tmp_path / "model")
    assert not (tmp_path / "model").exists()


def test_ensemble_collects_the_fallback_message(train: list[TrackData]) -> None:
    messages: list[str] = []
    model = EnsembleModel([_fake("a"), _component("b", "FallbackFake")], log=messages.append)
    model.fit(train)
    assert model.notes == ["crnn: Grafikspeicher reicht nicht, einmal auf der CPU gerechnet"]
    assert model.notes[0] in messages

