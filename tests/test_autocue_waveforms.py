"""Waveform-Leser im Hintergrund (gui/widgets/autocue_waveforms, 30.11.2026).

Anlass: Im Modul Auto-Cue soll eine Tabellenzelle
die Waveform des Tracks zeigen, mit Markierungen, wo die Cues gesetzt wurden.

Offscreen, ohne echte Dateien: read und stat sind Fakes, die mitschreiben,
welche Datei in welchem Thread angefasst wurde, und auf Wunsch blockieren
oder Ausnahmen werfen. Ein Test liest zusaetzlich eine in tmp_path gebaute
Probedatei mit dem echten read_serato. Gewartet wird mit einer
processEvents-Schleife bis is_idle() (kein festes sleep).

* Gelesen wird nie im GUI-Thread; ready kommt im GUI-Thread an.
* Reihenfolge = Prioritaet; derselbe key einmal; eine neue Liste ersetzt die
  wartende (die laufende Datei wird fertig).
* Cache nach (mtime_ns, size): ohne Aenderung kein neues Lesen, aber erneute
  Meldung; geaenderte mtime oder Groesse liest neu; Deckel fuer den Cache.
* pause: keine weitere Datei; danach geht es weiter.
* Status: ok, keine_waveform, gesperrt (nicht gecacht), fehlt, unlesbar
  (Thread lebt weiter).
* overview_image: Breite = Spaltenzahl, Hoehe 16, Pixel = Bytes (eigene Kopie).
* stop: endet auch im Pausenzustand und waehrend einer laufenden Datei;
  danach wirkt request nicht mehr.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_autocue_waveforms.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import gc
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QThread
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from musicautomate.core.serato_tags import Cue, SeratoInfo
from musicautomate.gui.widgets import autocue_waveforms as wf
from musicautomate.gui.widgets.autocue_waveforms import WaveData, WaveformLoader, overview_image

MAIN_THREAD = threading.get_ident()


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_until(predicate, timeout_s=5.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.002)
    QCoreApplication.processEvents()
    return bool(predicate())


def wait_idle(loader, timeout_s=5.0):
    assert wait_until(loader.is_idle, timeout_s), "Loader wurde nicht fertig"


def settle(seconds=0.15):
    """Ereignisse eine Weile abarbeiten (fuer "passiert NICHT"-Pruefungen)."""
    wait_until(lambda: False, seconds)


def columns(n=240):
    return tuple(bytes((c * 7 + r * 13) % 256 for r in range(16)) for c in range(n))


CUES = (Cue(0, 0, (204, 0, 0), ""), Cue(1, 30000, (204, 136, 0), "Drop"))


class FakeFS:
    """stat + read zum Austauschen: zaehlt mit, blockiert und wirft auf Wunsch."""

    def __init__(self):
        self.files = {}          # path -> [mtime_ns, size]
        self.infos = {}          # path -> SeratoInfo
        self.read_errors = {}    # path -> Exception
        self.stat_errors = {}    # path -> Exception
        self.blocks = {}         # path -> threading.Event (read wartet darauf)
        self.reads = []          # [(path, thread_ident)]
        self.stats = []          # [(path, thread_ident)]
        self.lock = threading.Lock()

    def add(self, path, mtime_ns=1, size=100, info=None):
        self.files[path] = [mtime_ns, size]
        self.infos[path] = info if info is not None else SeratoInfo(200.0, columns(), CUES, ())

    def stat(self, path):
        with self.lock:
            self.stats.append((path, threading.get_ident()))
        if path in self.stat_errors:
            raise self.stat_errors[path]
        if path not in self.files:
            raise FileNotFoundError(2, "No such file", path)
        mtime_ns, size = self.files[path]
        return SimpleNamespace(st_mtime_ns=mtime_ns, st_size=size)

    def read(self, path):
        with self.lock:
            self.reads.append((path, threading.get_ident()))
        block = self.blocks.get(path)
        if block is not None:
            assert block.wait(10), "Test hat die Datei nie freigegeben"
        if path in self.read_errors:
            raise self.read_errors[path]
        return self.infos[path]

    def read_paths(self):
        with self.lock:
            return [p for p, _ in self.reads]


@pytest.fixture
def fs():
    return FakeFS()


@pytest.fixture
def make_loader(app):
    made = []

    def make(fake):
        loader = WaveformLoader(read=fake.read, stat=fake.stat)
        got = []
        loader.ready.connect(lambda key, data: got.append((key, data, threading.get_ident())))
        made.append(loader)
        return loader, got

    yield make
    for loader in made:
        loader.stop()
    QCoreApplication.processEvents()


def items(*names):
    return [(n.upper(), n) for n in names]


# ---------------------------------------------------------------------------
# Thread, Reihenfolge, Meldungen
# ---------------------------------------------------------------------------

def test_reads_off_the_gui_thread_and_ready_arrives_in_the_gui_thread(fs, make_loader):
    fs.add("a.mp3")
    loader, got = make_loader(fs)
    loader.request(items("a.mp3"))
    wait_idle(loader)

    assert fs.reads and all(tid != MAIN_THREAD for _, tid in fs.reads)
    assert fs.stats and all(tid != MAIN_THREAD for _, tid in fs.stats)
    assert [(k, tid) for k, _, tid in got] == [("A.MP3", MAIN_THREAD)]
    data = got[0][1]
    assert isinstance(data, WaveData)
    assert data.status == "ok" and data.cues == CUES and data.length_s == 200.0
    assert isinstance(data.image, QImage) and (data.image.width(), data.image.height()) == (240, 16)
    assert loader.cached("A.MP3") is data
    assert QThread.currentThread() is QCoreApplication.instance().thread()


def test_order_follows_priority_and_a_key_is_read_once(fs, make_loader):
    for n in ("c.mp3", "a.mp3", "b.mp3"):
        fs.add(n)
    loader, got = make_loader(fs)
    loader.request(items("c.mp3", "a.mp3", "c.mp3", "b.mp3", "a.mp3"))
    wait_idle(loader)
    assert fs.read_paths() == ["c.mp3", "a.mp3", "b.mp3"]
    assert [k for k, _, _ in got] == ["C.MP3", "A.MP3", "B.MP3"]


def test_second_request_without_change_reads_nothing_but_reports_again(fs, make_loader):
    fs.add("a.mp3")
    fs.add("b.mp3")
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3"))
    wait_idle(loader)
    first = {k: d for k, d, _ in got}
    got.clear()

    loader.request(items("b.mp3", "a.mp3"))
    wait_idle(loader)
    assert fs.read_paths() == ["a.mp3", "b.mp3"]          # nicht neu gelesen
    assert [k for k, _, _ in got] == ["B.MP3", "A.MP3"]     # aber erneut gemeldet
    assert all(d is first[k] for k, d, _ in got)
    assert len(fs.stats) == 4                               # stat wird jedes Mal gefragt


@pytest.mark.parametrize("field", [0, 1])  # 0 = mtime_ns, 1 = Groesse
def test_changed_mtime_or_size_reads_again(fs, make_loader, field):
    fs.add("a.mp3", mtime_ns=10, size=500)
    loader, got = make_loader(fs)
    loader.request(items("a.mp3"))
    wait_idle(loader)
    old = loader.cached("A.MP3")

    fs.files["a.mp3"][field] += 1
    fs.infos["a.mp3"] = SeratoInfo(200.0, columns(12), (), ())
    loader.request(items("a.mp3"))
    wait_idle(loader)
    assert fs.read_paths() == ["a.mp3", "a.mp3"]
    new = loader.cached("A.MP3")
    assert new is not old and new.image.width() == 12 and new.cues == ()
    assert got[-1][1] is new


def test_no_overview_is_keine_waveform_with_cues(fs, make_loader):
    fs.add("a.mp3", info=SeratoInfo(180.0, None, CUES, ("no_overview",)))
    fs.add("b.mp3", info=SeratoInfo(None, None, (), ("mp3:HeaderNotFoundError",)))
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3"))
    wait_idle(loader)
    a, b = got[0][1], got[1][1]
    assert (a.status, a.image, a.cues, a.length_s) == ("keine_waveform", None, CUES, 180.0)
    assert (b.status, b.image, b.cues, b.length_s) == ("keine_waveform", None, (), None)
    assert loader.cached("A.MP3") is a       # lesbar -> gecacht


# ---------------------------------------------------------------------------
# Neue Liste, Pause
# ---------------------------------------------------------------------------

def test_new_request_replaces_the_waiting_list_and_the_running_file_finishes(fs, make_loader):
    for n in ("a.mp3", "b.mp3", "c.mp3", "d.mp3", "e.mp3"):
        fs.add(n)
    fs.blocks["a.mp3"] = threading.Event()
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3", "c.mp3"))
    assert wait_until(lambda: fs.read_paths() == ["a.mp3"])

    loader.request(items("d.mp3", "e.mp3"))
    fs.blocks["a.mp3"].set()
    wait_idle(loader)
    assert fs.read_paths() == ["a.mp3", "d.mp3", "e.mp3"]
    assert [k for k, _, _ in got] == ["A.MP3", "D.MP3", "E.MP3"]


def test_pause_before_request_opens_nothing_until_resumed(fs, make_loader):
    fs.add("a.mp3")
    fs.add("b.mp3")
    loader, got = make_loader(fs)
    loader.pause(True)
    loader.request(items("a.mp3", "b.mp3"))
    settle(0.2)
    assert fs.reads == [] and fs.stats == [] and got == []
    assert loader.is_idle() is False                         # es wartet etwas

    loader.pause(False)
    wait_idle(loader)
    assert fs.read_paths() == ["a.mp3", "b.mp3"]
    assert len(got) == 2


def test_pause_while_a_file_runs_lets_it_finish_and_opens_no_further(fs, make_loader):
    for n in ("a.mp3", "b.mp3", "c.mp3"):
        fs.add(n)
    fs.blocks["a.mp3"] = threading.Event()
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3", "c.mp3"))
    assert wait_until(lambda: fs.read_paths() == ["a.mp3"])

    loader.pause(True)
    fs.blocks["a.mp3"].set()
    assert wait_until(lambda: len(got) == 1)
    settle(0.2)
    assert fs.read_paths() == ["a.mp3"]
    assert [p for p, _ in fs.stats] == ["a.mp3"]

    loader.pause(False)
    wait_idle(loader)
    assert fs.read_paths() == ["a.mp3", "b.mp3", "c.mp3"]


# ---------------------------------------------------------------------------
# Fehlerfaelle
# ---------------------------------------------------------------------------

def test_permission_error_is_gesperrt_not_cached_and_read_again(fs, make_loader):
    fs.add("a.mp3")
    fs.read_errors["a.mp3"] = PermissionError(13, "locked")
    loader, got = make_loader(fs)
    loader.request(items("a.mp3"))
    wait_idle(loader)
    data = got[-1][1]
    assert (data.status, data.image, data.cues, data.length_s) == ("gesperrt", None, (), None)
    assert loader.cached("A.MP3") is None

    del fs.read_errors["a.mp3"]
    loader.request(items("a.mp3"))
    wait_idle(loader)
    assert fs.read_paths() == ["a.mp3", "a.mp3"]
    assert got[-1][1].status == "ok"


def test_other_oserror_and_locked_stat_are_gesperrt(fs, make_loader):
    fs.add("a.mp3")
    fs.add("b.mp3")
    fs.read_errors["a.mp3"] = OSError(5, "I/O error")
    fs.stat_errors["b.mp3"] = PermissionError(13, "locked")
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3"))
    wait_idle(loader)
    assert [(k, d.status) for k, d, _ in got] == [("A.MP3", "gesperrt"), ("B.MP3", "gesperrt")]
    assert fs.read_paths() == ["a.mp3"]          # stat gesperrt -> gar nicht geoeffnet
    assert loader.cached("A.MP3") is None and loader.cached("B.MP3") is None


def test_missing_file_is_fehlt_at_stat_and_at_read(fs, make_loader):
    fs.add("b.mp3")
    fs.read_errors["b.mp3"] = FileNotFoundError(2, "gone")
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3"))       # a.mp3 gibt es nicht
    wait_idle(loader)
    assert [(k, d.status) for k, d, _ in got] == [("A.MP3", "fehlt"), ("B.MP3", "fehlt")]
    assert fs.read_paths() == ["b.mp3"]
    assert loader.cached("A.MP3") is None and loader.cached("B.MP3") is None


def test_a_vanished_file_drops_its_cache_entry(fs, make_loader):
    fs.add("a.mp3")
    loader, got = make_loader(fs)
    loader.request(items("a.mp3"))
    wait_idle(loader)
    assert loader.cached("A.MP3") is not None
    del fs.files["a.mp3"]
    loader.request(items("a.mp3"))
    wait_idle(loader)
    assert got[-1][1].status == "fehlt"
    assert loader.cached("A.MP3") is None


def test_any_exception_is_unlesbar_and_the_thread_lives_on(fs, make_loader):
    for n in ("a.mp3", "b.mp3", "c.mp3"):
        fs.add(n)
    fs.read_errors["b.mp3"] = RuntimeError("kaputt")
    fs.infos["c.mp3"] = "kein SeratoInfo"          # WaveData-Bau scheitert ebenfalls
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3", "c.mp3"))
    wait_idle(loader)
    assert [(k, d.status) for k, d, _ in got] == [("A.MP3", "ok"), ("B.MP3", "unlesbar"),
                                                   ("C.MP3", "unlesbar")]
    assert loader.cached("B.MP3") is None and loader.cached("C.MP3") is None

    fs.add("d.mp3")
    loader.request(items("b.mp3", "d.mp3"))
    wait_idle(loader)
    assert fs.read_paths()[-2:] == ["b.mp3", "d.mp3"]   # b erneut versucht, d noch gelesen
    assert got[-1][1].status == "ok"


def test_cache_is_capped_oldest_first(fs, make_loader, monkeypatch):
    monkeypatch.setattr(wf.WaveformLoader, "CACHE_MAX", 3)
    names = [f"{c}.mp3" for c in "abcde"]
    for n in names:
        fs.add(n)
    loader, _ = make_loader(fs)
    loader.request(items(*names))
    wait_idle(loader)
    assert [loader.cached(n.upper()) is not None for n in names] == [False, False, True, True, True]

    loader.request(items("c.mp3", "a.mp3"))   # c frisch genutzt, a neu -> d faellt raus
    wait_idle(loader)
    assert [loader.cached(n.upper()) is not None for n in names] == [True, False, True, False, True]


# ---------------------------------------------------------------------------
# overview_image
# ---------------------------------------------------------------------------

def test_overview_image_size_and_pixels_survive_the_source(app):
    cols = [bytearray((c * 7 + r * 13) % 256 for r in range(16)) for c in range(240)]
    img = overview_image([bytes(c) for c in cols])
    assert isinstance(img, QImage)
    assert (img.width(), img.height()) == (240, 16)
    assert img.format() == QImage.Format.Format_Grayscale8

    for c in cols:                          # Quelle ueberschreiben und wegwerfen
        c[:] = b"\xff" * 16
    del cols
    gc.collect()
    for x in (0, 1, 100, 239):
        for y in (0, 5, 15):
            assert img.pixelColor(x, y).red() == (x * 7 + y * 13) % 256, (x, y)


def test_overview_image_other_column_count(app):
    img = overview_image((bytes(range(16)), bytes(range(16, 32)), bytes(range(32, 48))))
    assert (img.width(), img.height()) == (3, 16)
    assert [img.pixelColor(x, 4).red() for x in range(3)] == [4, 20, 36]


def test_overview_image_rejects_bad_columns(app):
    with pytest.raises(ValueError):
        overview_image(())
    with pytest.raises(ValueError):
        overview_image((b"\x00" * 15,))


# ---------------------------------------------------------------------------
# stop
# ---------------------------------------------------------------------------

def test_stop_ends_the_thread_while_paused_and_request_does_nothing_after(fs, make_loader):
    fs.add("a.mp3")
    loader, got = make_loader(fs)
    loader.request(items("a.mp3"))
    wait_idle(loader)
    thread = loader._thread
    assert thread is not None and thread.is_alive()

    loader.pause(True)
    loader.request(items("a.mp3"))
    t0 = time.monotonic()
    assert loader.stop() is True
    assert time.monotonic() - t0 < 1.0
    assert not thread.is_alive()

    got.clear()
    loader.pause(False)
    loader.request(items("a.mp3"))
    settle(0.2)
    assert got == [] and fs.read_paths() == ["a.mp3"]
    assert loader.is_idle() is True


def test_stop_waits_for_the_running_file_and_drops_its_result(fs, make_loader):
    fs.add("a.mp3")
    fs.add("b.mp3")
    fs.blocks["a.mp3"] = threading.Event()
    loader, got = make_loader(fs)
    loader.request(items("a.mp3", "b.mp3"))
    assert wait_until(lambda: fs.read_paths() == ["a.mp3"])

    threading.Timer(0.1, fs.blocks["a.mp3"].set).start()
    assert loader.stop(wait_ms=3000) is True
    assert not loader._thread.is_alive()
    settle(0.2)
    assert got == [] and fs.read_paths() == ["a.mp3"]


def test_stop_without_any_request_is_fine(app):
    loader = WaveformLoader(read=lambda p: None, stat=lambda p: None)
    assert loader.stop() is True
    assert loader.is_idle() is True


# ---------------------------------------------------------------------------
# Echte Probedatei mit dem echten read_serato
# ---------------------------------------------------------------------------

def test_real_probe_file_with_the_real_reader(app, tmp_path):
    from tests.test_serato_tags import analysed_mp3

    path = analysed_mp3(tmp_path / "voll.mp3")
    loader = WaveformLoader()
    got = []
    loader.ready.connect(lambda key, data: got.append((key, data)))
    try:
        loader.request([("K", path)])
        wait_idle(loader)
    finally:
        loader.stop()
    assert len(got) == 1
    data = got[0][1]
    assert data.status == "ok"
    assert (data.image.width(), data.image.height()) == (240, 16)
    assert data.image.pixelColor(10, 3).red() == (10 * 7 + 3 * 13) % 256
    assert [c.slot for c in data.cues] == [1, 2, 3, 5]
    assert data.length_s is not None and abs(data.length_s - 60) < 1.0
