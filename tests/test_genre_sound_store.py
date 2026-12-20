"""genre_sound.store: Ablage, Zustand eines Baus, Modellzeiger (nur Standardbibliothek)."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from musicautomate.genre_sound import store as store_mod
from musicautomate.genre_sound.store import BuildLock, LockBusy, Store, StatusWriter


def _model(store: Store, version: str, **meta) -> Path:
    folder = store.models_dir / version
    folder.mkdir(parents=True)
    (folder / "head.npz").write_bytes(b"x")
    (folder / "meta.json").write_text(json.dumps({"version": version, **meta}), encoding="utf-8")
    return folder


def test_paths_below_root(tmp_path):
    s = Store(tmp_path / "genre")
    assert s.maest_dir == s.root / "maest"
    assert s.features_dir == s.root / "features"
    assert s.models_dir == s.root / "models"
    assert s.wheels_dir == s.root / "wheels"
    assert s.log_path == s.root / "build.log"


def test_status_of_empty_store_is_ready(tmp_path):
    st = Store(tmp_path / "nichts").status()
    assert st["state"] == "bereit"
    assert st["last"] is None
    assert st["stop_requested"] is False


def test_status_never_raises_on_garbage(tmp_path):
    s = Store(tmp_path)
    s.root.mkdir(exist_ok=True)
    (s.root / "status.json").write_bytes(b"\xff\x00{kaputt")
    st = s.status()
    assert st["state"] == "bereit"
    assert st["last"] is None
    (s.root / "status.json").write_text("[1, 2]", encoding="utf-8")
    assert s.status()["state"] == "bereit"


def test_dead_build_reports_interrupted(tmp_path):
    s = Store(tmp_path)
    (s.root / "status.json").write_text(json.dumps({
        "state": "laeuft", "run": "r1", "phase": "merkmale", "device": "cuda", "updated_at": "2026-12-15T10:00:00+01:00",
    }), encoding="utf-8")
    st = s.status()
    assert st["state"] == "bereit"
    assert st["last"]["result"] == "fehler"
    assert st["last"]["reason"] == "unterbrochen"
    assert st["last"]["run"] == "r1"


def test_running_build_shows_progress_while_lock_held(tmp_path):
    s = Store(tmp_path)
    previous = {"run": "r0", "result": "fertig", "version": "v-1", "activated": False}
    (s.root / "status.json").write_text(json.dumps({
        "state": "laeuft", "run": "r1", "phase": "merkmale", "phase_n": 2, "phase_total": 5, "unit": "tracks",
        "done": 10, "total": 50, "eta_s": 30, "device": "cuda", "pid": 1234, "last": previous,
    }), encoding="utf-8")
    with BuildLock(s.lock_path):
        st = s.status()
    assert st["state"] == "laeuft"
    assert (st["phase"], st["done"], st["total"], st["eta_s"], st["pid"]) == ("merkmale", 10, 50, 30, 1234)
    assert st["last"]["version"] == "v-1"
    assert Store(tmp_path).status()["state"] == "bereit"


def test_lock_held_before_status_written(tmp_path):
    s = Store(tmp_path)
    with BuildLock(s.lock_path):
        st = s.status()
    assert st["state"] == "laeuft"
    assert st["phase"] is None


def test_second_lock_is_busy(tmp_path):
    s = Store(tmp_path)
    with BuildLock(s.lock_path):
        with pytest.raises(LockBusy):
            BuildLock(s.lock_path).acquire()


def test_lock_held_by_other_process(tmp_path):
    s = Store(tmp_path)
    s.root.mkdir(exist_ok=True)
    code = textwrap.dedent(f"""
        import sys, time
        from musicautomate.genre_sound.store import BuildLock
        with BuildLock({str(s.lock_path)!r}):
            print("ok", flush=True)
            sys.stdin.readline()
    """)
    root = str(Path(__file__).resolve().parents[1])
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             env={**os.environ, "PYTHONPATH": root}, cwd=root)
    try:
        assert child.stdout.readline().strip() == b"ok"
        assert s.status()["state"] == "laeuft"
    finally:
        child.stdin.close()
        child.wait(timeout=20)
    assert s.status()["state"] == "bereit"


def test_request_stop(tmp_path):
    s = Store(tmp_path / "neu")
    s.request_stop()
    assert s.stop_path.exists()
    assert s.status()["stop_requested"] is True


def test_use_and_active_version(tmp_path):
    s = Store(tmp_path)
    assert s.active_version() is None
    with pytest.raises(ValueError):
        s.use("v-gibtsnicht")
    _model(s, "v-20261215-100000", classes=["A", "B"])
    _model(s, "v-20261215-110000")
    s.use("v-20261215-100000")
    assert s.active_version() == "v-20261215-100000"
    s.use("v-20261215-110000")
    assert s.active_version() == "v-20261215-110000"
    pointer = json.loads((s.root / "current.json").read_text(encoding="utf-8"))
    assert pointer["previous"] == "v-20261215-100000"
    assert s.meta()["version"] == "v-20261215-110000"
    assert s.meta("v-20261215-100000")["classes"] == ["A", "B"]
    assert s.meta("v-fehlt") is None


def test_use_rejects_path_tricks(tmp_path):
    s = Store(tmp_path)
    _model(s, "v-1")
    for bad in ("..", "../v-1", "", "v-1/../v-1"):
        with pytest.raises(ValueError):
            s.use(bad)


def test_active_version_none_on_broken_pointer_or_missing_model(tmp_path):
    s = Store(tmp_path)
    (s.root / "current.json").write_text("{kaputt", encoding="utf-8")
    assert s.active_version() is None
    (s.root / "current.json").write_text(json.dumps({"version": "v-weg"}), encoding="utf-8")
    assert s.active_version() is None
    folder = _model(s, "v-halb")
    (folder / "head.npz").unlink()
    (s.root / "current.json").write_text(json.dumps({"version": "v-halb"}), encoding="utf-8")
    assert s.active_version() is None


def test_last_activated_follows_pointer(tmp_path):
    s = Store(tmp_path)
    _model(s, "v-2")
    (s.root / "status.json").write_text(json.dumps({
        "state": "beendet", "last": {"run": "r", "result": "fertig", "version": "v-2", "activated": False},
    }), encoding="utf-8")
    assert s.status()["last"]["activated"] is False
    s.use("v-2")
    assert s.status()["last"]["activated"] is True


def test_library_counts_from_active_else_newest_model(tmp_path):
    s = Store(tmp_path)
    assert s.library_counts() is None
    old = _model(s, "v-20261201-000000")
    new = _model(s, "v-20261215-000000")
    (old / "library_counts.json").write_text(json.dumps({"alt": 1}), encoding="utf-8")
    (new / "library_counts.json").write_text(json.dumps({"neu": 1}), encoding="utf-8")
    assert s.library_counts() == {"neu": 1}
    s.use("v-20261201-000000")
    assert s.library_counts() == {"alt": 1}


def test_status_writer_merges_and_final(tmp_path):
    path = tmp_path / "status.json"
    clock = [0.0]
    w = StatusWriter({"state": "laeuft", "run": "r"}, path=path, clock=lambda: clock[0])
    assert w.update(phase="merkmale", done=1) is True
    assert w.update(done=2) is False  # gedrosselt
    clock[0] = 5.0
    assert w.update(done=1) is True  # done geht innerhalb der Phase nie zurueck
    assert json.loads(path.read_text(encoding="utf-8"))["done"] == 2
    w.finish({"state": "beendet", "last": {"result": "fertig"}})
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["state"] == "beendet" and data["last"]["result"] == "fertig"
    assert w.update(done=9, force=True) is False  # nach finish wird nichts mehr geschrieben


def test_default_store_below_appdata():
    s = store_mod.default_store()
    assert s.root.name == "genre"
    assert s.root.parent.name == "MusicAutomate"
    assert os.path.normcase(str(s.root)).startswith(os.path.normcase(os.environ["APPDATA"]))


def test_store_imports_only_stdlib():
    root = str(Path(__file__).resolve().parents[1])
    code = ("import sys; import musicautomate.genre_sound.store; "
            "bad = [m for m in ('numpy', 'torch', 'transformers', 'soundfile', 'PySide6') if m in sys.modules]; "
            "print(','.join(bad))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=root,
                         env={**os.environ, "PYTHONPATH": root}, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == ""
