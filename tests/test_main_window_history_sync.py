"""Verlauf: einmal je Programmstart in die geteilte Ablage spiegeln (29.11.2026).

Fehlerbild (28.11.2026, mehrere Rechner): ein Rechner spiegelte seine
Exportliste (%APPDATA%/export_history.jsonl) erst nach seinem naechsten
Export oder beim Oeffnen seines Verlaufs nach
<music_dir>/.musicautomate/export_history/<RECHNER>.jsonl — ein Rechner, der
seit einem Update nichts exportiert hatte, blieb fuer die anderen
unsichtbar. Jetzt plant MainWindow._on_first_show einmal
_start_history_sync (HISTORY_SYNC_DELAY_MS nach dem ersten Anzeigen); das
ruft core/export_history.sync_shared in einem Worker-Thread (Cloud-Laufwerk kann
haengen — nie im GUI-Thread). Ein Fehler wird nur geloggt (Modul Export).

Isolation: Config in tmp_path (wie tests/test_autocue_main_window.py), die
Exportliste und die geteilte Ablage in tmp_path (EXPORT_HISTORY_FILE und
MUSICAUTOMATE_HISTORY_DIR per monkeypatch), COMPUTERNAME fest. Die Suite
selbst laeuft mit MUSICAUTOMATE_HISTORY_DIR=off (tests/conftest.py) — dann
startet gar kein Worker. Ersetzt werden nur Modul-Funktionen und
Instanz-Methoden, nie Methoden einer Qt-Klasse.

Lauf: PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_main_window_history_sync.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import pathlib
import threading
import time
from unittest import mock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

from musicautomate.core import config as config_mod
from musicautomate.core import export_history
from musicautomate.core import i18n

HOST = "TESTPC"
FAILED = "Verlauf nicht mit den anderen Rechnern geteilt: {err}"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _reset_singleton():
    config_mod.Config._instance = None
    config_mod.Config._data = {}


@pytest.fixture
def window(app, tmp_path):
    patches = [
        mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(tmp_path) / "config.json"),
        mock.patch.object(config_mod, "_keyring", return_value=None),
        mock.patch.object(i18n, "_current_language", "de"),
    ]
    for p in patches:
        p.start()
    _reset_singleton()
    cfg = config_mod.Config()
    for key in ("music_dir", "library_dir", "dump_dir"):
        path = pathlib.Path(tmp_path) / key
        path.mkdir(exist_ok=True)
        cfg[key] = str(path)
    from musicautomate.gui.main_window import MainWindow
    w = MainWindow()
    yield w
    try:
        worker = w._history_sync_worker
        if worker is not None:
            worker.wait(5000)
        for page in list(w._pages.values()):
            if hasattr(page, "stop_workers"):
                page.stop_workers()
        try:
            i18n.signals.language_changed.disconnect(w._on_language_changed)
        except (RuntimeError, TypeError):
            pass
    finally:
        QCoreApplication.processEvents()
        w.close()
        w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for p in reversed(patches):
            p.stop()
        _reset_singleton()


@pytest.fixture
def shared(tmp_path, monkeypatch):
    """Eigene Exportliste mit zwei Exporten, leere geteilte Ablage."""
    local = tmp_path / "export_history.jsonl"
    records = [
        {"v": 1, "ts": "2026-11-28T10:00:00", "host": HOST, "filename": "A - One.mp3", "src": None,
         "dst": "L:/Library/Techno/A - One.mp3", "genre": "Techno", "ext": ".mp3",
         "overwritten": False, "size": 1, "mtime_ns": 1, "source": "export"},
        {"v": 1, "ts": "2026-11-28T10:00:05", "host": HOST, "filename": "B - Two.mp3", "src": None,
         "dst": "L:/Library/Hardstyle/B - Two.mp3", "genre": "Hardstyle", "ext": ".mp3",
         "overwritten": True, "size": 2, "mtime_ns": 2, "source": "export"},
    ]
    local.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    shared_dir = tmp_path / "shared"
    monkeypatch.setattr(export_history, "EXPORT_HISTORY_FILE", local)
    monkeypatch.setenv(export_history.HISTORY_DIR_ENV, str(shared_dir))
    monkeypatch.setenv("COMPUTERNAME", HOST)
    return shared_dir


def _pump(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)


def _wait_for_worker(w, timeout=5.0):
    """Bis der Worker fertig ist und sein Ergebnis im GUI-Thread angekommen ist."""
    deadline = time.monotonic() + timeout
    worker = w._history_sync_worker
    assert worker is not None, "kein Worker gestartet"
    while worker.isRunning() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    assert not worker.isRunning(), "Worker wurde nicht fertig"
    _pump(0.05)


def _messages(w):
    got = []
    w._logger.signals.message.connect(lambda ts, module, msg, level, track: got.append((module, msg, level)))
    return got


def _shared_lines(shared_dir):
    target = shared_dir / f"{HOST}.jsonl"
    if not target.exists():
        return []
    return [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# Planung: einmal, nach dem ersten Anzeigen
# ---------------------------------------------------------------------------

def test_the_suite_runs_with_the_shared_history_switched_off():
    assert os.environ.get(export_history.HISTORY_DIR_ENV, "").strip().lower() in ("", "off", "0", "none")


def test_first_show_schedules_the_history_sync_once(window):
    window.HISTORY_SYNC_DELAY_MS = 20          # auf der Instanz
    window.BOOTSTRAP_DELAY_MS = 10_000
    window.AUTOCUE_START_DELAY_MS = 10_000
    calls = []
    window._start_history_sync = lambda: calls.append(True)   # auf der Instanz
    _pump(0.08)
    assert calls == [], "der Konstruktor plant nichts"
    window.show()
    _pump(0.15)
    assert calls == [True]
    window.hide()
    window.show()
    _pump(0.15)
    assert calls == [True], "nur beim ERSTEN Anzeigen"
    window.hide()


def test_the_delay_waits_for_the_start_page_and_auto_cue():
    from musicautomate.gui.main_window import MainWindow
    assert MainWindow.HISTORY_SYNC_DELAY_MS > MainWindow.AUTOCUE_START_DELAY_MS
    assert MainWindow.HISTORY_SYNC_DELAY_MS > MainWindow.BOOTSTRAP_DELAY_MS


def test_with_the_shared_history_off_no_worker_starts(window):
    window._start_history_sync()
    assert window._history_sync_worker is None


# ---------------------------------------------------------------------------
# Spiegeln
# ---------------------------------------------------------------------------

def test_start_sync_mirrors_this_computers_exports_into_the_shared_folder(window, shared):
    got = _messages(window)
    assert _shared_lines(shared) == []
    window._start_history_sync()
    _wait_for_worker(window)
    lines = _shared_lines(shared)
    assert [(r["host"], r["filename"]) for r in lines] == [(HOST, "A - One.mp3"), (HOST, "B - Two.mp3")]
    assert [m for m in got if m[0] == "Export"] == [], "Erfolg loggt nichts"


def test_only_once_per_start(window, shared):
    window._start_history_sync()
    _wait_for_worker(window)
    first = window._history_sync_worker
    (shared / f"{HOST}.jsonl").unlink()
    window._start_history_sync()
    assert window._history_sync_worker is first, "kein zweiter Worker"
    _pump(0.05)
    assert _shared_lines(shared) == []


def test_the_sync_runs_off_the_gui_thread_and_does_not_block_it(window, shared, monkeypatch):
    real = export_history.sync_shared
    release = threading.Event()
    seen = {}

    def slow_sync(*args, **kwargs):
        seen["thread"] = threading.get_ident()
        release.wait(5)                      # Cloud-Laufwerk haengt
        return real(*args, **kwargs)

    monkeypatch.setattr(export_history, "sync_shared", slow_sync)
    t0 = time.monotonic()
    window._start_history_sync()
    assert time.monotonic() - t0 < 0.5, "der GUI-Thread wartet nicht auf das Laufwerk"
    for _ in range(10):                      # die Event-Schleife laeuft weiter
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert window._history_sync_worker.isRunning(), "wartet im Worker, nicht im GUI-Thread"
    release.set()
    _wait_for_worker(window)
    assert seen["thread"] != threading.main_thread().ident
    assert len(_shared_lines(shared)) == 2


def test_a_failure_is_only_logged(window, shared, monkeypatch):
    def failing(path=None, shared_dir=None, *, on_error=None):
        on_error(OSError("Laufwerk nicht erreichbar"))
        return 0

    monkeypatch.setattr(export_history, "sync_shared", failing)
    got = _messages(window)
    window._start_history_sync()
    _wait_for_worker(window)
    assert ("Export", FAILED.format(err="Laufwerk nicht erreichbar"), "") in got
    assert sum(1 for m in got if m[0] == "Export") == 1


def test_an_unexpected_exception_is_logged_too(window, shared, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(export_history, "sync_shared", broken)
    got = _messages(window)
    window._start_history_sync()
    _wait_for_worker(window)
    assert ("Export", FAILED.format(err="kaputt"), "") in got


def test_the_failure_line_is_english_in_english(window, shared, monkeypatch):
    def failing(path=None, shared_dir=None, *, on_error=None):
        on_error(OSError("offline"))
        return 0

    monkeypatch.setattr(export_history, "sync_shared", failing)
    monkeypatch.setattr(i18n, "_current_language", "en")
    got = _messages(window)
    window._start_history_sync()
    _wait_for_worker(window)
    assert ("Export", "History not shared with the other computers: offline", "") in got


def test_close_waits_for_a_running_sync(window, shared, monkeypatch):
    real = export_history.sync_shared

    def slowish(*args, **kwargs):
        time.sleep(0.3)
        return real(*args, **kwargs)

    monkeypatch.setattr(export_history, "sync_shared", slowish)
    window._autocue_service.stop = lambda: None          # auf der Instanz
    window._start_history_sync()
    worker = window._history_sync_worker
    assert worker.isRunning()
    window.closeEvent(QCloseEvent())
    assert not worker.isRunning(), "closeEvent laesst den Thread nicht einfach weiterlaufen"
    assert len(_shared_lines(shared)) == 2, "und bricht ein kurzes Spiegeln nicht ab"
    QCoreApplication.processEvents()


# ---------------------------------------------------------------------------
# Fenster schliesst, bevor der Start-Timer feuert (Review 29.11.2026)
# ---------------------------------------------------------------------------

def test_a_sync_timer_that_fires_after_close_starts_no_worker(window, shared):
    """Der 6-s-Timer haengt nur am Fenster. Blockiert closeEvent laenger
    (stop_workers der Seiten, Auto-Cue-Stop), feuert er NACH closeEvent —
    dessen "2 s warten, dann terminate" fuer diesen Worker ist dann schon
    vorbei, und ein Thread liefe beim Beenden unbewacht weiter."""
    window.HISTORY_SYNC_DELAY_MS = 40          # auf der Instanz
    window.BOOTSTRAP_DELAY_MS = 10_000
    window.AUTOCUE_START_DELAY_MS = 10_000
    window._autocue_service.stop = lambda: None          # auf der Instanz
    window.show()
    QCoreApplication.processEvents()
    window.closeEvent(QCloseEvent())           # geschlossen, bevor der Timer faellig ist
    _pump(0.25)                                # ... er feuert danach
    assert window._history_sync_worker is None
    assert _shared_lines(shared) == []
    window.hide()


class _Signal:
    def connect(self, _slot):
        pass


class _FakeBootstrap:
    """Ersatz fuer workers.ToolBootstrapWorker (kein Thread, kein Download)."""

    made = []

    def __init__(self, *_args):
        self.log_message = _Signal()
        self.error = _Signal()
        self.started = False
        _FakeBootstrap.made.append(self)

    def start(self):
        self.started = True

    def isRunning(self):
        return False


def test_a_bootstrap_timer_that_fires_after_close_starts_no_worker(window, monkeypatch):
    from musicautomate.gui.widgets import workers
    monkeypatch.setattr(workers, "ToolBootstrapWorker", _FakeBootstrap)
    monkeypatch.setattr(_FakeBootstrap, "made", [])
    monkeypatch.delenv("MUSICAUTOMATE_NO_BOOTSTRAP", raising=False)
    window._autocue_service.stop = lambda: None          # auf der Instanz
    window._start_tool_bootstrap()             # Gegenprobe: vor dem Schliessen startet er
    assert [b.started for b in _FakeBootstrap.made] == [True]
    window.closeEvent(QCloseEvent())
    window._start_tool_bootstrap()             # Timer nach closeEvent
    assert len(_FakeBootstrap.made) == 1
