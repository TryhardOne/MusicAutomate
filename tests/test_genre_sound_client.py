"""core.genre_sound_client: Beispielwahl, Bau-Start, Geraet, Vorhersage ueber einen falschen Kindprozess."""

import json
import os
import subprocess
import sys
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from musicautomate.core import genre_sound_client as gsc
from musicautomate.genre_sound.store import Store


@dataclass(frozen=True)
class Track:  # wie library_genres.LibraryTrack (Task 1)
    path: str
    artist: str
    title: str
    genre: str
    added: float | None = None


def _tracks(genre, n, start=0.0, spelling=None):
    return [Track(f"C:/m/{genre}{i}.mp3", f"A{i}", f"T{i}", spelling or genre, start + i) for i in range(n)]


# --------------------------------------------------------------------------- select_examples


def test_select_examples_counts_and_too_few():
    tracks = _tracks("Hardcore", 20) + _tracks("Hard Techno", 15) + _tracks("Psy-Trance", 7)
    choice = gsc.select_examples(tracks)
    assert choice.ready is True
    assert choice.per_genre == {"Hardcore": 20, "Hard Techno": 15}
    assert choice.too_few == (("Psy-Trance", 7),)
    assert len(choice.tracks) == 35
    assert {t.genre for t in choice.tracks} == {"Hardcore", "Hard Techno"}


def test_select_examples_merges_spellings_most_common_wins():
    tracks = _tracks("Hard Techno", 10) + _tracks("x", 4, spelling="hard-techno") + _tracks("y", 3, spelling="HardTechno")
    tracks += _tracks("Hardcore", 15)
    choice = gsc.select_examples(tracks)
    assert choice.per_genre == {"Hard Techno": 17, "Hardcore": 15}
    assert {t.genre for t in choice.tracks} == {"Hard Techno", "Hardcore"}


def test_select_examples_skips_placeholders_and_bad_folders():
    tracks = (_tracks("Hardcore", 15) + _tracks("Techno", 15) + _tracks("x", 30, spelling="CONFLICT")
              + _tracks("y", 30, spelling="unusual") + _tracks("z", 30, spelling="Dance / Pop")
              + _tracks("w", 30, spelling="   "))
    choice = gsc.select_examples(tracks)
    assert set(choice.per_genre) == {"Hardcore", "Techno"}
    assert choice.too_few == ()


def test_select_examples_caps_newest_first(monkeypatch):
    monkeypatch.setattr(gsc, "MAX_PER_GENRE", 5)
    tracks = _tracks("Hardcore", 20) + _tracks("Techno", 15)
    tracks.append(Track("C:/m/undatiert.mp3", "A", "T", "Hardcore", None))
    choice = gsc.select_examples(tracks)
    hc = [t for t in choice.tracks if t.genre == "Hardcore"]
    assert [t.added for t in hc] == [19.0, 18.0, 17.0, 16.0, 15.0]
    assert choice.per_genre["Hardcore"] == 21  # natuerliche Zahl, nicht gekappt


def test_select_examples_not_ready_with_one_genre():
    choice = gsc.select_examples(_tracks("Hardcore", 40) + _tracks("Techno", 3))
    assert choice.ready is False
    assert choice.too_few == (("Techno", 3),)


def test_constants():
    assert (gsc.MIN_PER_GENRE, gsc.MIN_GENRES, gsc.MAX_PER_GENRE) == (8, 2, 100)


def test_write_examples(tmp_path):
    choice = gsc.select_examples(_tracks("Hardcore", 15) + _tracks("Techno", 16) + _tracks("Rar", 2))
    path = tmp_path / "ex.json"
    gsc.write_examples(path, "N:/Musik ø", choice, {"format": 1, "artists": {}})
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["format"] == "musicautomate-genre-examples/1"
    assert doc["library_dir"] == "N:/Musik ø"
    assert doc["min_per_genre"] == gsc.MIN_PER_GENRE
    assert doc["per_genre"] == {"Hardcore": 15, "Techno": 16}
    assert doc["too_few"] == [["Rar", 2]]
    assert len(doc["tracks"]) == 31
    assert set(doc["tracks"][0]) == {"path", "artist", "title", "genre", "added"}
    assert doc["library_counts"] == {"format": 1, "artists": {}}


# --------------------------------------------------------------------------- unavailable_reason


def _model(store, version="v-1"):
    folder = store.models_dir / version
    folder.mkdir(parents=True)
    (folder / "head.npz").write_bytes(b"x")
    (folder / "meta.json").write_text("{}", encoding="utf-8")
    store.use(version)


def test_unavailable_reason(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr(gsc, "missing_packages", lambda: ())
    assert gsc.unavailable_reason({"genre_sound_enabled": False}, store) == "aus"
    assert gsc.unavailable_reason({}, store) == "aus"
    on = {"genre_sound_enabled": True}
    assert gsc.unavailable_reason(on, store) == "kein_modell"
    _model(store)
    assert gsc.unavailable_reason(on, store) is None
    assert gsc.unavailable_reason(on, store, installing=lambda: True) == "installation"
    monkeypatch.setattr(gsc, "missing_packages", lambda: ("torch",))
    assert gsc.unavailable_reason(on, store) == "pakete"
    monkeypatch.setattr(gsc, "missing_packages", lambda: ())
    from musicautomate.genre_sound.store import BuildLock
    with BuildLock(store.lock_path):
        assert gsc.unavailable_reason(on, store) == "bau"


# --------------------------------------------------------------------------- start_build, device_info


class _Recorder:
    def __init__(self, fail=0):
        self.calls = []
        self.fail = fail

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if len(self.calls) <= self.fail:
            raise OSError("verboten")
        return object()


def test_start_build_detached_without_window(tmp_path):
    store = Store(tmp_path / "genre")
    rec = _Recorder()
    gsc.start_build(store, tmp_path / "ex.json", device="cpu", popen=rec)
    cmd, kw = rec.calls[0]
    assert cmd[1:4] == ["-m", "musicautomate.genre_sound", "build"]
    assert cmd[cmd.index("--store") + 1] == str(store.root)
    assert cmd[cmd.index("--examples") + 1] == str(tmp_path / "ex.json")
    assert cmd[cmd.index("--device") + 1] == "cpu"
    if sys.platform == "win32":
        assert kw["creationflags"] & 0x08000000  # CREATE_NO_WINDOW
        assert kw["creationflags"] & 0x01000000  # Breakaway: ueberlebt das Schliessen der App
    assert kw["stdin"] == subprocess.DEVNULL
    assert store.log_path.exists()


def test_start_build_passes_the_time_of_the_click(tmp_path):
    rec = _Recorder()
    gsc.start_build(Store(tmp_path), tmp_path / "ex.json", requested_at=1765000000.25, popen=rec)
    cmd = rec.calls[0][0]
    assert float(cmd[cmd.index("--requested-at") + 1]) == 1765000000.25


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-Rueckfall")
def test_start_build_retries_without_breakaway(tmp_path):
    rec = _Recorder(fail=1)
    gsc.start_build(Store(tmp_path), tmp_path / "ex.json", popen=rec)
    assert len(rec.calls) == 2
    assert not rec.calls[1][1]["creationflags"] & 0x01000000


def test_start_build_raises_oserror(tmp_path):
    with pytest.raises(OSError):
        gsc.start_build(Store(tmp_path), tmp_path / "ex.json", popen=_Recorder(fail=5))


class _Done:
    def __init__(self, stdout, returncode=0):
        self.stdout, self.returncode, self.stderr = stdout, returncode, ""


def test_device_info_parses_last_json_line():
    doc = {"device": "cuda", "problem": None, "detail": None, "torch": "2.5", "cuda_build": "12.6",
           "gpu": {"name": "Testkarte 4 GB", "memory_bytes": 4, "capability": "8.6"}}
    seen = []

    def runner(cmd):
        seen.append(cmd)
        return _Done("Rauschen\n" + json.dumps(doc) + "\n")

    assert gsc.device_info(runner=runner) == doc
    assert seen[0][1:4] == ["-m", "musicautomate.genre_sound", "device"]


def test_device_info_failures():
    assert gsc.device_info(runner=lambda cmd: _Done("kaputt", 1))["device"] is None
    assert gsc.device_info(runner=lambda cmd: _Done("kaputt", 1))["problem"] == "fehler"

    def timeout(cmd):
        raise subprocess.TimeoutExpired(cmd, 1)

    out = gsc.device_info(runner=timeout)
    assert out["device"] is None and out["problem"] == "fehler" and out["detail"]


# --------------------------------------------------------------------------- GenreSoundClient


FAKE = textwrap.dedent(r'''
    import io, json, os, sys, time
    mode = sys.argv[1]
    inp = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", line_buffering=True)
    if mode == "noready":
        time.sleep(60)
    if mode == "junk":
        out.write("Hallo von transformers\n")
    out.write(json.dumps({"ready": True, "device": "cpu", "version": "v-1"}) + "\n")
    for line in inp:
        req = json.loads(line)
        if mode == "crash":
            sys.exit(3)
        if mode == "hang":
            time.sleep(60)
        if mode == "junk":
            out.write("{halb\n")
        if req["path"].endswith("fehler.mp3"):
            out.write(json.dumps({"id": req["id"], "error": "nicht_lesbar", "detail": "0 von 9 Rahmen"}) + "\n")
            continue
        out.write(json.dumps({"id": req["id"], "probs": {"Hardcore": 0.75, req["path"]: 0.25}},
                             ensure_ascii="\udc80" in req["path"]) + "\n")
''')


@pytest.fixture
def fake_popen(tmp_path):
    script = tmp_path / "fake_serve.py"
    script.write_text(FAKE, encoding="utf-8")
    started = []

    def make(mode):
        def popen(cmd, **kw):
            assert cmd[1:4] == ["-m", "musicautomate.genre_sound", "serve"]
            assert kw.get("creationflags", 0) & getattr(subprocess, "CREATE_NO_WINDOW", 0) == getattr(
                subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen([sys.executable, str(script), mode], **kw)
            started.append(proc)
            return proc
        return popen

    yield make, started
    for proc in started:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)


def _client(tmp_path, popen, **kw):
    logs = []
    client = gsc.GenreSoundClient(store=Store(tmp_path / "genre"), log=logs.append, popen=popen, **kw)
    return client, logs


def test_predict_roundtrip_with_umlaut_path(tmp_path, fake_popen):
    make, started = fake_popen
    client, logs = _client(tmp_path, make("ok"))
    path = "N:/Musik/Ärger ø & Söhne, Teil 1 – " + "x" * 150 + ".mp3"
    try:
        probs = client.predict(path)
        assert probs == {"Hardcore": 0.75, path: 0.25}
        assert client.predict("C:/b.mp3") == {"Hardcore": 0.75, "C:/b.mp3": 0.25}
        assert len(started) == 1  # ein Prozess fuer den ganzen Lauf
        assert client.predict("C:/fehler.mp3") is None
        assert client.dead is False
        assert logs == ["Klang-Modell: fehler.mp3 nicht auswertbar (Datei nicht lesbar: 0 von 9 Rahmen)"]
    finally:
        client.close()
    assert started[0].poll() is not None


def test_lone_surrogate_in_path_does_not_kill_the_client(tmp_path, fake_popen):
    make, started = fake_popen
    client, logs = _client(tmp_path, make("ok"))
    path = "C:/m/kaputt\udc80name.mp3"
    try:
        assert client.predict(path) == {"Hardcore": 0.75, path: 0.25}
        assert client.dead is False
    finally:
        client.close()


def test_predict_skips_junk_lines(tmp_path, fake_popen):
    make, _ = fake_popen
    client, logs = _client(tmp_path, make("junk"))
    try:
        assert client.predict("C:/a.mp3") == {"Hardcore": 0.75, "C:/a.mp3": 0.25}
    finally:
        client.close()


def test_crash_marks_dead_and_no_restart(tmp_path, fake_popen):
    make, started = fake_popen
    client, logs = _client(tmp_path, make("crash"))
    try:
        assert client.predict("C:/a.mp3") is None
        assert client.dead is True
        assert client.predict("C:/b.mp3") is None
        assert len(started) == 1
        assert len(logs) == 1
    finally:
        client.close()


def test_hang_hits_time_limit_and_kills(tmp_path, fake_popen):
    make, started = fake_popen
    client, logs = _client(tmp_path, make("hang"), request_timeout_s=1.0)
    t0 = time.monotonic()
    try:
        assert client.predict("C:/a.mp3") is None
    finally:
        client.close()
    assert time.monotonic() - t0 < 20
    assert client.dead is True
    assert started[0].poll() is not None
    assert logs


def test_no_ready_line_hits_start_limit(tmp_path, fake_popen):
    make, started = fake_popen
    client, logs = _client(tmp_path, make("noready"), start_timeout_s=1.0)
    try:
        assert client.predict("C:/a.mp3") is None
    finally:
        client.close()
    assert client.dead is True
    assert started[0].poll() is not None


def test_stop_during_prediction_ends_process(tmp_path, fake_popen):
    make, started = fake_popen
    client, logs = _client(tmp_path, make("hang"))
    deadline = time.monotonic() + 1.0
    t0 = time.monotonic()
    try:
        assert client.predict("C:/a.mp3", cancel_check=lambda: time.monotonic() > deadline) is None
    finally:
        client.close()
    assert time.monotonic() - t0 < 20
    assert started[0].poll() is not None


def test_start_failure_is_dead(tmp_path):
    def popen(cmd, **kw):
        raise OSError("kein python")

    client, logs = _client(tmp_path, popen)
    assert client.predict("C:/a.mp3") is None
    assert client.dead is True
    assert logs
    client.close()


def test_client_module_has_no_heavy_imports():
    root = str(Path(__file__).resolve().parents[1])
    code = ("import sys; import musicautomate.core.genre_sound_client; "
            "bad = [m for m in ('numpy', 'torch', 'transformers', 'soundfile', 'PySide6') if m in sys.modules]; "
            "print(','.join(bad))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=root,
                         env={**os.environ, "PYTHONPATH": root}, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == ""
