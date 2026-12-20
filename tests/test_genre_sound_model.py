"""genre_sound: Mel, Audio-Fenster, Download, Kopf, Bau von Anfang bis Ende, serve (ohne echtes MAEST)."""

import hashlib
import http.client
import http.server
import io
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
torch = pytest.importorskip("torch")
sf = pytest.importorskip("soundfile")

from musicautomate.genre_sound import ModelFile, audio, build, features, head, maest, mel, serve  # noqa: E402
from musicautomate.genre_sound.store import BuildLock, Store  # noqa: E402

DATA = Path(__file__).parent / "data"
ROOT = str(Path(__file__).resolve().parents[1])


# --------------------------------------------------------------------------- Mel


def test_mel_matches_reference_extractor():
    ref = np.load(DATA / "genre_mel_reference.npz")
    sig = ref["signal"]
    padded = np.zeros(mel.WINDOW_SAMPLES, np.float32)
    padded[: len(sig)] = sig
    got = mel.log_mel(torch.from_numpy(padded)[None]).numpy()[0]
    assert got.shape == (int(ref["total_frames"]), 96)
    expected = ref["mel"]
    assert np.abs(got[: len(expected)] - expected).max() < 1e-3
    assert np.abs(got[len(expected):] - expected[-1]).max() < 1e-6  # Rest ist Polster wie in der Referenz


def test_mel_pads_short_windows():
    out = mel.log_mel(torch.zeros(2, 16000))
    assert out.shape == (2, 1876, 96)


# --------------------------------------------------------------------------- Audio


class _FakeSound:
    """Attrappe fuer soundfile.SoundFile: 'frames' laut Kopf, 'real' wirklich lesbar."""

    def __init__(self, frames, sr, real):
        self.frames, self.samplerate, self.real = frames, sr, real
        self.pos = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def seek(self, pos):
        self.pos = pos

    def read(self, n, dtype="float32", always_2d=True):
        n = max(0, min(n, self.real - self.pos))
        # Sekunde als Wert: so sieht der Test, welche Stelle gelesen wurde.
        values = (self.pos + np.arange(n)) // self.samplerate
        self.pos += n
        return np.repeat(values[:, None], 2, 1).astype(np.float32)


def _opener(frames, sr, real=None):
    return lambda path: _FakeSound(frames, sr, frames if real is None else real)


def test_windows_sit_at_35_50_65_percent():
    wins = audio.load_windows("x.mp3", opener=_opener(16000 * 200, 16000))
    assert [round(float(np.median(w))) for w in wins] == [70, 100, 130]
    assert all(len(w) == mel.WINDOW_SAMPLES for w in wins)


def test_header_length_too_high_uses_the_real_length():
    """Wie 'Fresh New Kicks' am 15.12.2026: Kopf 431 s, lesbar 197 s."""
    wins = audio.load_windows("x.mp3", opener=_opener(16000 * 431, 16000, 16000 * 197))
    same = audio.load_windows("x.mp3", opener=_opener(16000 * 197, 16000))
    assert len(wins) == 3 and all(len(w) == mel.WINDOW_SAMPLES for w in wins)
    for a, b in zip(wins, same):
        assert np.array_equal(a, b)


def test_header_without_any_audio_is_unreadable():
    with pytest.raises(audio.Unreadable):
        audio.load_windows("x.mp3", opener=_opener(16000 * 120, 16000, 0))


def test_zero_frames_is_unreadable():
    with pytest.raises(audio.Unreadable):
        audio.load_windows("x.mp3", opener=_opener(0, 44100))


def test_open_error_is_unreadable():
    def opener(path):
        raise RuntimeError("Error opening: System error")

    with pytest.raises(audio.Unreadable):
        audio.load_windows("fehlt.mp3", opener=opener)


def test_real_file_short_track_and_resample(tmp_path):
    path = tmp_path / "kurz.wav"
    sf.write(path, np.random.default_rng(0).standard_normal((44100 * 5, 2)).astype(np.float32) * 0.1, 44100)
    wins = audio.load_windows(str(path))
    assert len(wins) == 3
    assert all(abs(len(w) - 16000 * 5) <= 2 for w in wins)  # kurzer Track: ganzer Track, Mel polstert


def test_resample_keeps_tone():
    sr = 44100
    t = np.arange(sr) / sr
    x = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
    y = audio.resample(x, sr, 16000)
    assert len(y) == 16000
    spec = np.abs(np.fft.rfft(y))
    assert abs(int(spec.argmax()) - 1000) <= 1


# --------------------------------------------------------------------------- MAEST-Teile ohne Modell


def test_pool_hidden_layers_7_and_12():
    hidden = [torch.full((2, 5, 768), float(i)) for i in range(13)]
    hidden[7][:, 0] = 100.0
    out = maest.pool_hidden(hidden)
    assert out.shape == (2, 4608)
    assert float(out[0, 0]) == 100.0  # CLS Ebene 7
    assert float(out[0, 768]) == 7.0  # DIST Ebene 7
    assert float(out[0, 2304]) == 12.0  # CLS Ebene 12


class _Handler(http.server.SimpleHTTPRequestHandler):
    hits: list = []

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        type(self).hits.append(self.path)
        super().do_GET()


@pytest.fixture
def file_server(tmp_path):
    served = tmp_path / "served"
    served.mkdir()
    _Handler.hits = []
    handler = lambda *a, **k: _Handler(*a, directory=str(served), **k)  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield served, f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()


def _spec(name, data):
    return ModelFile(name, len(data), hashlib.sha256(data).hexdigest())


def test_download_verifies_and_skips_existing(tmp_path, file_server):
    served, url = file_server
    data = os.urandom(300_000)
    (served / "model.safetensors").write_bytes(data)
    dest = tmp_path / "maest"
    seen = []
    maest.download(dest, base_url=url, files=(_spec("model.safetensors", data),),
                   on_progress=lambda done, total: seen.append((done, total)))
    assert (dest / "model.safetensors").read_bytes() == data
    assert seen[-1] == (len(data), len(data))
    hits = len(_Handler.hits)
    maest.download(dest, base_url=url, files=(_spec("model.safetensors", data),))
    assert len(_Handler.hits) == hits  # vorhandene, gepruefte Datei wird nicht neu geladen
    assert not list(dest.glob("*.part"))


def test_download_with_wrong_checksum_leaves_no_file(tmp_path, file_server):
    served, url = file_server
    (served / "model.safetensors").write_bytes(b"a" * 1000)
    wrong = ModelFile("model.safetensors", 1000, "0" * 64)
    dest = tmp_path / "maest"
    with pytest.raises(maest.DownloadError) as info:
        maest.download(dest, base_url=url, files=(wrong,))
    assert info.value.reason == "pruefsumme"
    assert list(dest.iterdir()) == []


def test_download_network_error(tmp_path):
    with pytest.raises(maest.DownloadError) as info:
        maest.download(tmp_path / "m", base_url="http://127.0.0.1:9/", files=(ModelFile("x", 1, "0" * 64),))
    assert info.value.reason == "netz"
    assert list((tmp_path / "m").iterdir()) == []


class _Response:
    """Antwort, die nach der Haelfte endet: leer (Content-Length) oder mit IncompleteRead (chunked)."""

    def __init__(self, data, raise_at_end=False):
        self.data, self.raise_at_end, self.pos = data, raise_at_end, 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n):
        if self.pos >= len(self.data) // 2:
            if self.raise_at_end:
                raise http.client.IncompleteRead(self.data[:self.pos])
            return b""
        block = self.data[self.pos:min(self.pos + n, len(self.data) // 2)]
        self.pos += len(block)
        return block


@pytest.mark.parametrize("chunked", [False, True])
def test_download_cut_off_is_a_network_error(tmp_path, chunked):
    data = os.urandom(3 * maest.CHUNK)
    with pytest.raises(maest.DownloadError) as info:
        maest.download(tmp_path / "m", base_url="http://x/", files=(_spec("big", data),),
                       urlopen=lambda request, timeout: _Response(data, raise_at_end=chunked))
    assert info.value.reason == "netz"
    assert list((tmp_path / "m").iterdir()) == []


def test_download_stops(tmp_path, file_server):
    served, url = file_server
    data = os.urandom(3_000_000)
    (served / "big").write_bytes(data)
    with pytest.raises(maest.DownloadStopped):
        maest.download(tmp_path / "m", base_url=url, files=(_spec("big", data),), should_stop=lambda: True)
    assert list((tmp_path / "m").iterdir()) == []


def test_real_model_files_constant():
    names = {f.name: f for f in maest.MODEL_FILES}
    assert names["model.safetensors"].size == 347461216
    assert names["model.safetensors"].sha256 == "5a0ee4d0a990b5f01ff2fce35da92693436e9085d2ce1da2ccac843d308675b2"
    assert names["config.json"].sha256 == "d2ef79304345f799fc1ed4bfdf478549583d22a275f6ee1520e3802c85d37a59"
    assert "538a6779fb4584fa9d5cdaf1f3092511b4c9506f" in maest.BASE_URL


# --------------------------------------------------------------------------- Kopf


def _blobs(n_per=20, d=16, seed=0):
    rng = np.random.default_rng(seed)
    xs, ys = [], []
    for c in range(3):
        center = np.zeros(d)
        center[c] = 4.0
        xs.append(center + rng.standard_normal((n_per, 3, d)))
        ys += [c] * n_per
    return np.concatenate(xs).astype(np.float16), np.array(ys)


def test_head_fit_predict():
    X, y = _blobs()
    model = head.fit(X, y, 3, device="cpu")
    p = model.predict(X)
    assert p.shape == (60, 3)
    assert np.allclose(p.sum(1), 1.0, atol=1e-5)
    assert (p.argmax(1) == y).mean() > 0.95


def test_head_save_load(tmp_path):
    X, y = _blobs()
    model = head.fit(X, y, 3, device="cpu")
    model.save(tmp_path / "head.npz")
    again = head.Head.load(tmp_path / "head.npz")
    assert np.allclose(again.predict(X), model.predict(X))


def test_head_falls_back_to_cpu_when_card_is_full(monkeypatch, caplog):
    X, y = _blobs()
    real = head.fit
    devices = []

    def fit(X_, y_, n, *, device, **kw):
        devices.append(device)
        if device != "cpu":
            raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
        return real(X_, y_, n, device=device, **kw)

    monkeypatch.setattr(head, "fit", fit)
    with caplog.at_level("WARNING", logger="musicautomate.genre_sound"):
        model, used = head.fit_with_fallback(X, y, 3, device="cuda")
    assert devices == ["cuda", "cpu"]
    assert used == "cpu"
    assert model.predict(X).shape == (60, 3)
    assert "CPU" in caplog.text


def test_group_folds_keep_versions_together():
    tracks = [("A", "Song (Extended Mix)", 0), ("a", "Song (Radio Edit)", 0), ("A", "Song", 0),
              ("B", "Other", 1), ("C", "Third", 0), ("D", "Four", 1), ("E", "Five", 0), ("F", "Six", 1)]
    groups = [head.group_key(a, t) for a, t, _ in tracks]
    assert groups[0] == groups[1] == groups[2]
    folds = head.group_folds(groups, np.array([g for *_, g in tracks]), k=5)
    assert folds[0] == folds[1] == folds[2]
    assert set(folds.tolist()) <= set(range(5))


def test_cross_validation_metrics():
    X, y = _blobs(n_per=15)
    groups = [f"g{i}" for i in range(len(y))]
    natural = np.array([60.0, 15.0, 15.0])
    m = head.cross_validate(X, y, groups, 3, natural=natural, device="cpu")
    assert m["top1"] > 0.9 and m["top3"] == 1.0
    assert m["baseline_class"] == 0
    assert abs(m["baseline_top1"] - 60 / 90) < 1e-6
    assert len(m["per_class"]) == 3


# --------------------------------------------------------------------------- Bau von Anfang bis Ende


class FakeEmbedder:
    """Winziges Ersatzmodell: Mittel der Mel-Baender, auf 4608 Werte gekachelt."""

    def __init__(self, on_embed=None):
        self.device = "cpu"
        self.calls = 0
        self.on_embed = on_embed

    def embed(self, mel_batch):
        self.calls += 1
        if self.on_embed:
            self.on_embed(self.calls)
        return mel_batch.float().mean(1).repeat(1, 48).numpy()


def _library(tmp_path, per_genre=16, genres=("Tief", "Hoch")):
    lib = tmp_path / "Library ø & Ä"
    lib.mkdir()
    tracks = []
    rng = np.random.default_rng(1)
    for gi, genre in enumerate(genres):
        for i in range(per_genre):
            sr = 44100 if i % 4 == 0 else 16000
            t = np.arange(int(sr * 3)) / sr
            freq = (150 + 10 * i) if gi == 0 else (4000 + 50 * i)
            x = 0.4 * np.sin(2 * np.pi * freq * t) + 0.01 * rng.standard_normal(len(t))
            path = lib / f"{genre} {i:02d}, Ä.wav"
            sf.write(path, x.astype(np.float32), sr)
            tracks.append({"path": str(path), "artist": f"Artist {i % 6}", "title": f"{genre} Track {i}",
                           "genre": genre, "added": 1000.0 + i})
    bad = lib / "kaputt.mp3"
    bad.write_bytes(b"kein audio")
    tracks.append({"path": str(bad), "artist": "X", "title": "Kaputt", "genre": genres[0], "added": 1.0})
    return lib, tracks


def _examples(tmp_path, lib, tracks, per_genre=None):
    doc = {"format": "musicautomate-genre-examples/1", "library_dir": str(lib), "min_per_genre": 15,
           "per_genre": per_genre or {}, "too_few": [["Selten", 3]], "tracks": tracks,
           "library_counts": {"format": 1, "artists": {"artist 1": {"Tief": 2}}}}
    if not per_genre:
        for t in tracks:
            doc["per_genre"][t["genre"]] = doc["per_genre"].get(t["genre"], 0) + 1
    path = tmp_path / "examples.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def _run(store, examples, embedder, **kw):
    return build.run(store, examples, device="cpu", readers=3, embedder_factory=lambda device: embedder,
                     ensure_model=lambda *a, **k: None, **kw)


def test_build_end_to_end_and_serve(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    code = _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder())
    assert code == build.EXIT_OK
    st = store.status()
    assert st["state"] == "bereit"
    last = st["last"]
    assert last["result"] == "fertig", last
    assert last["activated"] is False
    assert last["device"] == "cpu"
    m = last["metrics"]
    assert m["tracks"] == 32 and m["unreadable"] == 1
    assert m["top1"] > 0.9 and m["top3"] == 1.0
    assert m["baseline_genre"] in ("Tief", "Hoch") and 0.4 < m["baseline_top1"] < 0.6
    assert {g["genre"] for g in m["genres"]} == {"Tief", "Hoch"}
    assert m["too_few"] == [["Selten", 3]]
    version = last["version"]
    assert store.active_version() is None
    assert store.meta(version)["classes"] == ["Hoch", "Tief"]
    assert store.meta(version)["maest_revision"] == "538a6779fb4584fa9d5cdaf1f3092511b4c9506f"
    assert (store.models_dir / version / "library_counts.json").exists()
    assert len(list(store.features_dir.rglob("*.npy"))) == 32
    store.use(version)
    assert store.status()["last"]["activated"] is True
    assert store.library_counts()["artists"]["artist 1"] == {"Tief": 2}

    requests = [json.dumps({"id": 1, "path": tracks[0]["path"]}, ensure_ascii=False), "kein json",
                json.dumps({"id": 2, "path": tracks[20]["path"]}), json.dumps({"id": 3, "path": str(lib / "fehlt.mp3")})]
    out = io.StringIO()
    assert serve.run(store, stdin=io.StringIO("\n".join(requests) + "\n"), stdout=out,
                     embedder_factory=lambda device: FakeEmbedder(), probe=lambda: {"device": "cpu"}) == 0
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    assert lines[0] == {"ready": True, "device": "cpu", "version": version}
    assert lines[1]["id"] == 1 and max(lines[1]["probs"], key=lines[1]["probs"].get) == "Tief"
    assert lines[2]["id"] is None and lines[2]["error"] == "anfrage"
    assert lines[3]["id"] == 2 and max(lines[3]["probs"], key=lines[3]["probs"].get) == "Hoch"
    assert lines[4]["id"] == 3 and lines[4]["error"] == "nicht_lesbar" and lines[4]["detail"]


def test_build_stop_keeps_features_and_resume_only_computes_new(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    examples = _examples(tmp_path, lib, tracks)

    def stop_after(n):
        if n == 5:
            store.request_stop()

    first = FakeEmbedder(on_embed=stop_after)
    assert _run(store, examples, first) == build.EXIT_STOPPED
    last = store.status()["last"]
    assert last["result"] == "abgebrochen"
    kept = len(list(store.features_dir.rglob("*.npy")))
    assert kept >= 5
    assert not store.stop_path.exists()
    second = FakeEmbedder()
    assert _run(store, examples, second) == build.EXIT_OK
    assert second.calls == 32 - kept
    assert store.status()["last"]["result"] == "fertig"


def test_stale_stop_file_does_not_end_next_build(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    store.request_stop()
    old = store.stop_path.stat().st_mtime - 3600
    os.utime(store.stop_path, (old, old))
    assert _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder()) == build.EXIT_OK


def test_stop_between_click_and_child_start_ends_the_build(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    examples = _examples(tmp_path, lib, tracks)
    clicked = time.time()
    store.request_stop()
    # Platten mit grober Zeit (FAT: 2 s) stempeln die Datei auch etwas vor dem Klick
    os.utime(store.stop_path, (clicked - 1.5, clicked - 1.5))
    time.sleep(0.05)
    assert _run(store, examples, FakeEmbedder(), requested_at=clicked) == build.EXIT_STOPPED
    assert store.status()["last"]["result"] == "abgebrochen"
    assert not store.stop_path.exists()


def test_stale_stop_file_is_ignored_with_click_time(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    store.request_stop()
    old = time.time() - 3600
    os.utime(store.stop_path, (old, old))
    assert _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder(), requested_at=time.time()) == build.EXIT_OK


def test_entry_passes_the_click_time_to_the_build(tmp_path, monkeypatch):
    from musicautomate.genre_sound import __main__ as entry

    seen = {}
    monkeypatch.setattr(build, "run", lambda store, examples, **kw: seen.update(kw) or 0)
    monkeypatch.setattr(entry, "_configure_logging", lambda: None)
    assert entry.main(["build", "--store", str(tmp_path), "--examples", "x.json", "--requested-at", "12.5"]) == 0
    assert seen["requested_at"] == 12.5


def _hanging_load(gate):
    def load(path):
        gate.wait()
        raise audio.Unreadable("Test zu Ende")

    return load


def _hanging_reader(monkeypatch, gate):
    real = features.read_ahead

    def read_ahead(paths, **kw):
        return real(paths, load=_hanging_load(gate), **kw)

    monkeypatch.setattr(features, "read_ahead", read_ahead)


def _in_thread(fn):
    """fn in einem Daemon-Thread; so haengt ein fehlerhafter Stopp den Test nicht auf."""
    result = []
    thread = threading.Thread(target=lambda: result.append(fn()), daemon=True)
    thread.start()
    return thread, result


def test_read_ahead_ends_on_stop_while_a_read_hangs():
    gate = threading.Event()
    stop = threading.Event()
    reader = features.read_ahead([(0, "a"), (1, "b")], readers=2, should_stop=stop.is_set,
                                 load=_hanging_load(gate))
    try:
        thread, result = _in_thread(lambda: list(reader))
        time.sleep(0.3)
        stop.set()
        thread.join(1.0)
        assert result == [[]], "nach dem Stopp endet der Generator binnen einer Sekunde"
    finally:
        gate.set()


def test_build_ends_on_stop_while_a_read_hangs(tmp_path, monkeypatch):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    examples = _examples(tmp_path, lib, tracks)
    gate = threading.Event()
    _hanging_reader(monkeypatch, gate)
    try:
        thread, result = _in_thread(lambda: _run(store, examples, FakeEmbedder()))
        deadline = time.monotonic() + 30
        while store.status().get("phase") != "merkmale" and time.monotonic() < deadline:
            time.sleep(0.05)
        store.request_stop()
        thread.join(1.5)
        assert result == [build.EXIT_STOPPED]
        assert store.status()["last"]["result"] == "abgebrochen"
        with BuildLock(store.lock_path):  # build.lock ist frei
            pass
    finally:
        gate.set()


def test_build_process_exits_on_stop_while_a_read_hangs(tmp_path):
    """Echter Prozess: haengt ein Lesezugriff fuer immer, endet der Bau trotzdem kurz nach dem Stopp."""
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    examples = _examples(tmp_path, lib, tracks)
    code = textwrap.dedent("""
        import sys, threading
        sys.path.insert(0, sys.argv[1])
        from musicautomate.genre_sound import build, features, __main__ as entry
        class Fake:
            device = "cpu"
            def embed(self, mel_batch):
                return mel_batch.float().mean(1).repeat(1, 48).numpy()
        hang = threading.Event()
        real_read, real_run = features.read_ahead, build.run
        features.read_ahead = lambda paths, **kw: real_read(paths, load=lambda p: hang.wait() and [], **kw)
        build.run = lambda store, ex, **kw: real_run(store, ex, embedder_factory=lambda d: Fake(),
                                                     ensure_model=lambda *a, **k: None, **kw)
        sys.exit(entry.main(["build", "--store", sys.argv[2], "--examples", sys.argv[3], "--device", "cpu"]))
    """)
    proc = subprocess.Popen([sys.executable, "-c", code, ROOT, str(store.root), str(examples)], cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(
                                [ROOT, *[p for p in sys.path if "site-packages" in p]])})
    try:
        deadline = time.monotonic() + 120
        while (store.status().get("phase") != "merkmale" and proc.poll() is None
               and time.monotonic() < deadline):
            time.sleep(0.1)
        assert store.status().get("phase") == "merkmale"
        store.request_stop()
        t0 = time.monotonic()
        assert proc.wait(timeout=10) == build.EXIT_STOPPED
        assert time.monotonic() - t0 < 3
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_second_build_ends_at_once(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    with BuildLock(store.lock_path):
        assert _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder()) == build.EXIT_BUSY
    assert not store.status_path.exists()


def test_build_card_full_during_features(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")

    def boom(n):
        if n == 3:
            raise RuntimeError("CUDA error: out of memory")

    assert _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder(on_embed=boom)) == build.EXIT_FAILED
    last = store.status()["last"]
    assert (last["result"], last["reason"]) == ("fehler", "karte_voll")
    assert len(list(store.features_dir.rglob("*.npy"))) == 2


def test_build_too_few_examples(tmp_path):
    lib, tracks = _library(tmp_path, per_genre=16, genres=("Tief",))
    store = Store(tmp_path / "genre")
    assert _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder()) == build.EXIT_FAILED
    last = store.status()["last"]
    assert (last["result"], last["reason"]) == ("fehler", "zu_wenig_beispiele")


def test_build_status_while_running(tmp_path):
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    seen = []

    def look(n):
        if n == 4:
            seen.append(store.status())

    assert _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder(on_embed=look)) == build.EXIT_OK
    st = seen[0]
    assert st["state"] == "laeuft"
    assert st["phase"] == "merkmale" and st["unit"] == "tracks"
    assert st["phase_total"] == 5 and st["total"] == 33
    assert st["device"] == "cpu" and st["pid"] == os.getpid()


def test_build_download_failure_reason(tmp_path):
    lib, tracks = _library(tmp_path, per_genre=15)
    store = Store(tmp_path / "genre")

    def fail(*a, **k):
        raise maest.DownloadError("netz", "keine Verbindung")

    code = build.run(store, _examples(tmp_path, lib, tracks), device="cpu", readers=2,
                     embedder_factory=lambda d: FakeEmbedder(), ensure_model=fail)
    assert code == build.EXIT_FAILED
    assert store.status()["last"]["reason"] == "netz"


def test_feature_key_changes_with_file(tmp_path):
    p = tmp_path / "a.wav"
    p.write_bytes(b"1")
    k1 = features.feature_key(str(p))
    p.write_bytes(b"12")
    assert features.feature_key(str(p)) != k1
    assert features.feature_key(str(tmp_path / "fehlt.wav")) is None


def test_broken_cache_file_is_a_miss_and_goes_away(tmp_path):
    cache = features.FeatureCache(tmp_path)
    for key, content in (("aa" + "0" * 38, b""), ("bb" + "0" * 38, None)):
        target = cache._file(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        if content is None:  # falsche Form
            np.save(target, np.zeros((2, 3), np.float16))
        else:  # 0 Byte nach Stromausfall
            target.write_bytes(content)
        assert cache.get(key) is None
        assert not target.exists()


def test_cache_file_with_a_destroyed_header_is_a_miss(tmp_path):
    cache = features.FeatureCache(tmp_path)
    key = "dd" + "0" * 38
    cache.put(key, np.ones((len(features.CENTERS), features.FEATURE_DIM), np.float32))
    target = cache._file(key)
    raw = bytearray(target.read_bytes())
    raw[20:22] = b"\x16'"  # numpy wirft hier tokenize.TokenError
    target.write_bytes(raw)
    assert cache.get(key) is None
    assert not target.exists()


def test_cache_put_syncs_before_replace(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(fd) or real(fd))
    cache = features.FeatureCache(tmp_path)
    key = "cc" + "0" * 38
    cache.put(key, np.ones((len(features.CENTERS), features.FEATURE_DIM), np.float32))
    assert synced
    assert cache.get(key) is not None


# --------------------------------------------------------------------------- serve als echter Kindprozess


def test_serve_process_utf8_and_clean_stdout(tmp_path):
    """Echter Prozess ueber __main__: Umlaut-Pfad hin und zurueck, fremde Ausgaben landen nicht auf stdout."""
    lib, tracks = _library(tmp_path)
    store = Store(tmp_path / "genre")
    assert _run(store, _examples(tmp_path, lib, tracks), FakeEmbedder()) == build.EXIT_OK
    store.use(store.status()["last"]["version"])
    weird = lib / ("Ärger ø & Söhne, Teil 1 – " + "x" * 120 + ".wav")
    os.replace(tracks[0]["path"], weird)
    code = textwrap.dedent("""
        import sys
        sys.path.insert(0, sys.argv[1])
        from musicautomate.genre_sound import serve, __main__ as entry
        class Fake:
            device = "cpu"
            def embed(self, mel_batch):
                return mel_batch.float().mean(1).repeat(1, 48).numpy()
        real = serve.run
        def noisy(store, **kw):
            print("Laerm von einer Bibliothek")
            return real(store, embedder_factory=lambda d: Fake(), probe=lambda: {"device": "cpu"}, **kw)
        serve.run = noisy
        sys.exit(entry.main(["serve", "--store", sys.argv[2]]))
    """)
    proc = subprocess.run([sys.executable, "-c", code, ROOT, str(store.root)],
                          input=(json.dumps({"id": 7, "path": str(weird)}, ensure_ascii=False) + "\n").encode("utf-8"),
                          capture_output=True, timeout=120, cwd=ROOT,
                          env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0",
                               # conftest biegt APPDATA um: die Nutzer-Pakete (numpy, torch) ausdruecklich mitgeben
                               "PYTHONPATH": os.pathsep.join([ROOT, *[p for p in sys.path if "site-packages" in p]])})
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    lines = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines()]
    assert lines[0]["ready"] is True
    assert lines[1]["id"] == 7 and "probs" in lines[1], lines[1]
    assert b"Laerm" in proc.stderr
