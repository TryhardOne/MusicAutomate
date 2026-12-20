"""features.run_batch inside a learning process: the thread settings of the caller survive the
feature step, a callback per track reports progress and can stop the batch cleanly."""

import json
import multiprocessing
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import torch
from test_features import make_mp3, make_record
from threadpoolctl import ThreadpoolController, threadpool_limits

import autocue.features as F
from autocue.fitcontrol import TrackDone, TrainingStopped, set_fit_threads
from autocue.grid import Grid

PROJECT = Path(__file__).resolve().parents[1]
THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS")


@pytest.fixture
def restore_threads():  # noqa: ANN201 - fixture
    """set_fit_threads changes process-wide settings; put them back for the other tests."""
    torch_threads = torch.get_num_threads()
    limits: dict[str, int] = {}
    for pool in ThreadpoolController().info():
        limits[pool["user_api"]] = max(limits.get(pool["user_api"], 0), pool["num_threads"])
    yield
    torch.set_num_threads(torch_threads)
    threadpool_limits(limits)


@pytest.fixture
def mp3_records(tmp_path: Path) -> list:
    onsets = np.asarray(Grid((0.3,), (), 150.0).beat_time(np.arange(0, 40)))
    grid = Grid((0.3 + F.SERATO_BASE_LAG_S + (1152 + 576 + 529) / 44100,), (), 150.0)
    return [make_record(make_mp3(tmp_path / f"t{i}.mp3", onsets, 15.0), grid) for i in range(4)]


# ---------------------------------------------------------------- threads


def test_run_batch_restores_the_thread_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMP_NUM_THREADS", "7")
    monkeypatch.delenv("MKL_NUM_THREADS", raising=False)
    before = {var: os.environ.get(var) for var in THREAD_VARS}
    F.run_batch([], tmp_path / "cache", workers=1)
    assert {var: os.environ.get(var) for var in THREAD_VARS} == before


def test_torch_imported_after_the_feature_step_keeps_its_threads(tmp_path: Path) -> None:
    """L5: torch reads OMP_NUM_THREADS on import; after run_batch it must not see the workers' 1."""
    code = (
        "import sys, autocue.features as F\n"
        "if sys.argv[1] == 'batch': F.run_batch([], sys.argv[2], workers=1)\n"
        "import torch; print(torch.get_num_threads())\n"
    )
    env = {k: v for k, v in os.environ.items() if k not in THREAD_VARS} | {"PYTHONDONTWRITEBYTECODE": "1"}

    def threads(mode: str) -> int:
        out = subprocess.run(
            [sys.executable, "-B", "-c", code, mode, str(tmp_path / "cache")],
            cwd=PROJECT, env=env, capture_output=True, text=True, check=True, timeout=120,
        )
        return int(out.stdout.split()[-1])

    assert threads("batch") == threads("plain")


def test_set_fit_threads_uses_the_feature_workers_rule(monkeypatch: pytest.MonkeyPatch, restore_threads: None) -> None:
    monkeypatch.setattr(F, "default_workers", lambda: 2)
    assert set_fit_threads() == 2
    assert torch.get_num_threads() == 2
    pools = ThreadpoolController().info()
    assert pools and all(pool["num_threads"] == 2 for pool in pools), pools


def test_threads_are_the_set_ones_after_the_feature_step(
    mp3_records: list, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_threads: None
) -> None:
    monkeypatch.setattr(F, "default_workers", lambda: 2)
    for var in THREAD_VARS:
        monkeypatch.delenv(var, raising=False)
    set_fit_threads()
    F.run_batch(mp3_records[:1], tmp_path / "cache", workers=1)
    assert torch.get_num_threads() == 2
    assert all(pool["num_threads"] == 2 for pool in ThreadpoolController().info())
    assert all(var not in os.environ for var in THREAD_VARS)


# ---------------------------------------------------------------- progress and stop


def test_run_batch_reports_every_track(mp3_records: list, tmp_path: Path) -> None:
    calls: list[TrackDone] = []
    entries = F.run_batch(mp3_records, tmp_path / "cache", workers=2, progress=calls.append)
    assert [c.done for c in calls] == [1, 2, 3, 4] and {c.total for c in calls} == {4}
    assert sorted(c.path for c in calls) == sorted(r.path for r in mp3_records)
    assert all(c.ok for c in calls) and len(entries) == 4


def test_run_batch_without_callback_gives_the_same_cache(mp3_records: list, tmp_path: Path) -> None:
    plain = F.run_batch(mp3_records[:2], tmp_path / "a", workers=1)
    watched = F.run_batch(mp3_records[:2], tmp_path / "b", workers=1, progress=lambda _: None)
    assert [e.id for e in plain] == [e.id for e in watched]
    for record in mp3_records[:2]:
        a, b = F.load_features(record.id, tmp_path / "a"), F.load_features(record.id, tmp_path / "b")
        assert a.keys() == b.keys() and all(np.array_equal(a[k], b[k]) for k in a)


def test_stop_ends_the_batch_and_keeps_what_was_computed(mp3_records: list, tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    calls: list[TrackDone] = []

    def stop(event: TrackDone) -> None:
        calls.append(event)
        raise TrainingStopped

    with pytest.raises(TrainingStopped):
        F.run_batch(mp3_records, cache, workers=1, progress=stop)
    assert len(calls) == 1
    assert multiprocessing.active_children() == []  # the workers are gone
    manifest = [json.loads(line) for line in (cache / F.MANIFEST_NAME).read_text(encoding="utf-8").splitlines()]
    ids = [entry["id"] for entry in manifest]
    assert calls[0].path in {entry["path"] for entry in manifest}
    assert len(ids) == len(set(ids)) and len(ids) < len(mp3_records)  # not every track was started
    assert all(entry["ok"] for entry in manifest)
    assert sorted(p.stem for p in cache.glob("*.npz")) == sorted(ids)  # every cache file is in the manifest
    assert not list(cache.glob("*.tmp"))
    assert F.pending_records(mp3_records, cache) == [r for r in mp3_records if r.id not in ids]


def test_stop_finishes_at_most_the_tracks_the_workers_hold(tmp_path: Path) -> None:
    """A stop must not wait for tracks that were only queued: with n workers, at most n tracks
    (the one reported plus the n - 1 still running) end up in the manifest."""
    onsets = np.asarray(Grid((0.3,), (), 150.0).beat_time(np.arange(0, 40)))
    grid = Grid((0.3 + F.SERATO_BASE_LAG_S + (1152 + 576 + 529) / 44100,), (), 150.0)
    records = [make_record(make_mp3(tmp_path / f"t{i}.mp3", onsets, 15.0), grid) for i in range(8)]
    cache = tmp_path / "cache"

    def stop(_: TrackDone) -> None:
        raise TrainingStopped

    with pytest.raises(TrainingStopped):
        F.run_batch(records, cache, workers=2, progress=stop)
    manifest = (cache / F.MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
    assert 1 <= len(manifest) <= 2, manifest
    assert len(list(cache.glob("*.npz"))) == len(manifest)
    assert multiprocessing.active_children() == []
