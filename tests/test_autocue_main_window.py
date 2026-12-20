"""MainWindow-Verdrahtung des Auto-Cue-Dienstes (11/2026).

* tests/conftest.py setzt MUSICAUTOMATE_NO_AUTOCUE — kein MainWindow der Suite
  startet den Dienst (Muster wie MUSICAUTOMATE_NO_BOOTSTRAP,
  tests/test_startup_ready.py PostShowTimerTests).
* _on_first_show plant _start_autocue (AUTOCUE_START_DELAY_MS nach dem ersten
  Anzeigen), _ensure_page haengt den Dienst an das Modul Auto-Cue (Anzeige
  und Aktionen) und an die Export-Seite (nur Schreibsperre und note_export,
  keine Leiste mehr), _any_run_active sieht einen Schreiblauf, closeEvent
  stoppt den Dienst und schreibt "MusicAutomate beendet." ins Log, die
  Log-Zeilen des Dienstes landen unter dem Modul "Auto-Cue".

Isolierte Config (Temp, kein Keyring) wie tests/test_startup_ready.py. Der
Dienst wird nirgends wirklich gestartet; Methoden werden nur auf INSTANZEN
ersetzt (nie per MagicMock auf einer Qt-Klasse).

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_autocue_main_window.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import time
from unittest import mock

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

from musicautomate.core import config as config_mod
from musicautomate.core import i18n
from musicautomate.core.autocue_view import Snapshot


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


def _pump(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)


def _export_index():
    from musicautomate.gui.main_window import _PAGE_SPECS
    return next(i for i, spec in enumerate(_PAGE_SPECS) if spec[2] == "ExportPage")


def _autocue_index():
    from musicautomate.gui.main_window import _PAGE_SPECS
    return next(i for i, spec in enumerate(_PAGE_SPECS) if spec[2] == "AutoCuePage")


READY = dict(enabled=True, available=True, ready=2, serato_running=False, checked_at="2026-11-21T10:00:00")


def _messages(w):
    got = []
    w._logger.signals.message.connect(lambda ts, module, msg, level, track: got.append((module, msg, level)))
    return got


def test_the_suite_runs_with_the_autocue_seam_set():
    assert os.environ.get("MUSICAUTOMATE_NO_AUTOCUE", "") not in ("", "0")


def test_service_exists_after_construction_but_does_nothing(window):
    from musicautomate.gui.widgets.autocue_service import AutoCueService
    service = window.autocue_service()
    assert isinstance(service, AutoCueService)
    assert service is window._autocue_service
    assert service.parent() is window
    assert not service._started and service._job is None and service._probe_worker is None
    assert not service._serato_timer.isActive()


def test_first_show_schedules_start_autocue_once(window):
    window.AUTOCUE_START_DELAY_MS = 20
    window.BOOTSTRAP_DELAY_MS = 10_000
    calls = []
    window._start_autocue = lambda: calls.append(True)   # auf der Instanz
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


def test_start_autocue_honours_the_env_seam(window, monkeypatch):
    started = []
    window._autocue_service.start = lambda: started.append(True)   # auf der Instanz
    window._start_autocue()
    assert started == []
    monkeypatch.setenv("MUSICAUTOMATE_NO_AUTOCUE", "0")
    window._start_autocue()
    assert started == [True]
    monkeypatch.delenv("MUSICAUTOMATE_NO_AUTOCUE")
    window._start_autocue()
    assert started == [True, True]


def test_the_real_start_is_a_no_op_under_the_seam(window):
    window._start_autocue()
    service = window._autocue_service
    assert not service._started
    assert service._job is None and service._probe_worker is None


def test_ensure_page_attaches_the_service_to_the_export_page(window):
    """Die Export-Seite haelt den Dienst nur noch fuer Schreibsperre und
    note_export — die Leiste ist weg (Modul Auto-Cue)."""
    page = window._ensure_page(_export_index())
    assert page._autocue is window._autocue_service
    assert not hasattr(page, "_autocue_strip")


def test_ensure_page_attaches_the_service_to_the_auto_cue_module(window):
    page = window._ensure_page(_autocue_index())
    assert type(page).__name__ == "AutoCuePage"
    assert page._service is window._autocue_service
    assert page._hero.eyebrow.text() == "EXPORT", "Eyebrow wie die Export-Seite (MODULE_EYEBROWS)"
    window._autocue_service.changed.emit(Snapshot(**READY))
    assert page._status.text() == "Auto-Cue: 2 Tracks bereit für Cues."


def test_ensure_page_attaches_the_built_in_player_to_the_auto_cue_module(window):
    """Abspielen ueber die Waveform (01.12.2026): das Modul kennt den
    eingebauten Player, damit der Balken die Abspielposition zeigt — auch
    nach dem Neubau beim Sprachwechsel."""
    idx = _autocue_index()
    page = window._ensure_page(idx)
    assert page._player is window._preview_player
    window._switch_page(idx)
    i18n.set_language("en")
    try:
        assert window._pages[idx] is not page
        assert window._pages[idx]._player is window._preview_player
    finally:
        i18n.set_language("de")


def test_language_switch_reattaches_the_rebuilt_auto_cue_module(window):
    idx = _autocue_index()
    window._switch_page(idx)
    old = window._pages[idx]
    i18n.set_language("en")
    try:
        new = window._pages[idx]
        assert new is not old
        assert type(new).__name__ == "AutoCuePage"
        assert new._service is window._autocue_service
        window._autocue_service.changed.emit(Snapshot(**READY))
        assert new._status.text() == "Auto-Cue: 2 tracks ready for cues."
    finally:
        i18n.set_language("de")


def test_the_auto_cue_tab_sits_right_after_export(window):
    from musicautomate.gui.main_window import sidebar_sections
    order = window._module_order
    assert order[order.index(_export_index()) + 1] == _autocue_index()
    sections = dict(sidebar_sections(order))
    assert sections["EXPORT"] == [_export_index(), _autocue_index()]


def test_any_run_active_includes_an_auto_cue_write(window):
    busy = [False]
    window._autocue_service.is_busy = lambda: busy[0]   # auf der Instanz
    assert window._any_run_active() is False
    busy[0] = True
    assert window._any_run_active() is True


def test_export_busy_probe_follows_the_export_page(window):
    service = window._autocue_service
    assert service._export_busy_probe == window._export_page_busy
    assert window._export_page_busy() is False
    page = window._ensure_page(_export_index())
    page._busy = True
    assert window._export_page_busy() is True
    assert service._export_busy() is True
    page._busy = False
    assert window._export_page_busy() is False


def test_service_log_lines_go_to_the_log_under_auto_cue(window):
    got = _messages(window)
    window._autocue_service.log.emit("2 Tracks haben Cues bekommen.", "")
    window._autocue_service.log.emit("Auto-Cue-Fehler: kaputt", "alert")
    assert ("Auto-Cue", "2 Tracks haben Cues bekommen.", "") in got
    assert ("Auto-Cue", "Auto-Cue-Fehler: kaputt", "alert") in got


def test_close_event_stops_the_service_and_logs_the_end(window):
    stops = []
    window._autocue_service.stop = lambda: stops.append(True)   # auf der Instanz
    got = _messages(window)
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()
    assert stops == [True]
    assert ("App", "MusicAutomate beendet.", "") in got
    QCoreApplication.processEvents()


def test_real_stop_on_an_idle_service_is_cheap(window):
    service = window._autocue_service
    t0 = time.monotonic()
    window.closeEvent(QCloseEvent())
    assert time.monotonic() - t0 < 2
    assert service._stopped
    service.start()                      # nach stop() nie mehr
    assert not service._started
