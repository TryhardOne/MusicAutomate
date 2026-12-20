"""Pfade mit einzelnen Surrogaten im Modul Auto-Cue (Zusammenbau, Stufe int,
04.12.2026).

Anlass: Windows erlaubt Dateinamen mit einzelnen UTF-16-Surrogaten (z. B.
\\ud800), Linux liefert nicht dekodierbare Bytes als \\udc80..\\udcff
(surrogateescape). Das echte autocue schreibt solche Namen im
Ergebnisdokument als \\udXXX (autocue/surrogates.py EscapingWriter); json.loads
liefert der App wieder den Python-String mit dem Surrogat. Ursache der
Fehler: ein solcher String laesst sich nicht als UTF-8 schreiben — jeder
Schreiber mit ensure_ascii=False + encoding="utf-8" wirft UnicodeEncodeError
(ein ValueError, kein OSError). Absicht: nichts in der App bricht — Zeilen,
Tabelle, Tooltip, ui_state.json, Logdatei und Log-Panel, die Dateiliste an
autocue (ASCII-escaped, festgenagelt), Pfadvergleich (nie normalisieren oder
nach UTF-8 kodieren), learning.last.message und learning.log.
"""

from __future__ import annotations

import json
import logging
import os
import sys

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import autocue_setup as rules
from musicautomate.core import autocue_view as view
from tests.test_autocue_service import (  # noqa: F401  (Fixtures)
    _german, app, harness, status_doc, tool, wait_until,
)

LONE = "\ud800"   # Windows: einzelnes hohes Surrogat im Dateinamen
ESCAPED = "\udcff"  # Linux: Byte 0xff, surrogateescape


def _name(stem: str) -> str:
    return f"A{LONE} - B{ESCAPED} {stem}.mp3"


def test_the_dateiliste_stays_ascii_and_gives_the_same_path_back(tmp_path):
    """--dateiliste: ensure_ascii=True (festgenagelt). Die Datei ist reines
    ASCII und json.loads liefert exakt denselben Pfad (kein Normalisieren)."""
    path = str(tmp_path / _name("x"))
    target = tmp_path / "liste.txt"
    assert bridge.write_dateiliste([path], target) == 1
    raw = target.read_bytes()
    raw.decode("ascii")
    assert b"\\ud800" in raw and b"\\udcff" in raw
    assert json.loads(raw.decode("ascii").splitlines()[1])["path"] == path


class _SurrogateBridge:
    def __init__(self, path):
        self.path = path

    def status(self, cfg, entries, *, work_dir, on_progress=None, on_event=None, cancel_check=None, **kw):
        return bridge.BridgeResult(True, "ok", 0, status_doc([(self.path, "bereit")]), command="status")


def test_the_worker_hands_surrogate_paths_over_unchanged(app, tmp_path):
    """Anlass: Signal(dict)/Signal(str, str) wandeln jeden String in einen
    QString — PySide6 laesst dabei ein einzelnes Surrogat stillschweigend weg
    (gemessen 04.12.2026: "A\\ud800 - B\\udcff" kommt als "A - B" an). Das ganze
    Dokument eines autocue-Laufs ging durch finished_result = Signal(dict):
    die Zeile trug danach den Pfad einer ANDEREN (oder keiner) Datei, ein
    Setz-Lauf haette diesen Pfad an autocue gegeben. Absicht: der Worker
    reicht Python-Objekte unveraendert durch (Signal(object))."""
    from musicautomate.gui.widgets.workers import AutoCueWorker
    path = str(tmp_path / _name("x"))
    worker = AutoCueWorker("status", {"cfg": {}, "entries": [], "work_dir": tmp_path},
                           bridge=_SurrogateBridge(path))
    got = {}
    worker.finished_result.connect(lambda payload: got.setdefault("result", payload))
    worker.track_event.connect(lambda p, status: got.setdefault("event", p))
    worker._on_bridge_event({"event": "track", "path": path, "status": "vorschlag"})
    worker.start()
    assert wait_until(lambda: "result" in got and "event" in got, 5.0)
    worker.wait(2000)
    assert got["event"] == path
    assert got["result"]["result"]["data"]["files"][0]["path"] == path


def test_the_service_signals_keep_surrogate_paths(app):
    from PySide6.QtCore import QCoreApplication
    from musicautomate.gui.widgets.autocue_service import AutoCueService
    from musicautomate.gui.widgets.autocue_waveforms import WaveformLoader
    loader = WaveformLoader.__new__(WaveformLoader)
    QObjectBase = WaveformLoader.__mro__[1]
    QObjectBase.__init__(loader)
    for name in ("ready", "genre_ready", "_deliver"):
        seen = []
        getattr(loader, name).connect(lambda key, value, seen=seen: seen.append(key))
        getattr(loader, name).emit(_name("x"), None)
        QCoreApplication.processEvents()
        assert seen == [_name("x")], name
    service = AutoCueService(bridge=None, serato_probe=lambda: [], history=None, clock=lambda: 0.0,
                             config=lambda: {}, work_dir=None)
    got = []
    for name in ("track_progress", "waveform_ready", "genre_ready"):
        getattr(service, name).connect(lambda key, value, name=name: got.append((name, key)))
        getattr(service, name).emit(_name("x"), "x")
    QCoreApplication.processEvents()
    assert got == [(name, _name("x")) for name in ("track_progress", "waveform_ready", "genre_ready")]
    service.deleteLater()


def test_rows_table_and_tooltip_take_surrogate_paths(tmp_path):
    lib = tmp_path / "Library"
    paths = [str(lib / "Techno" / _name(str(i))) for i in range(2)]
    doc = status_doc([(paths[0], "bereit"), (paths[1], "hat_auto_cues", {"tool": tool(), "cues": 5,
                                                                         "message": f"geschrieben {LONE}"})])
    built = rows_mod.build_rows([], doc["files"], str(lib))
    assert {r.key for r in built} == {rows_mod.row_key(p) for p in paths}
    # Pfadvergleich: der Schluessel ist der Pfad selbst (POSIX) — nicht
    # normalisiert, nicht kodiert
    if sys.platform != "win32":
        assert {r.key for r in built} == set(paths)
    for row in built:
        assert isinstance(rows_mod.note_text(row), str)
        assert isinstance(rows_mod.note_tooltip(row), str)
        assert rows_mod.state_badge(row.state)[0]
    hints = rows_mod.proposal_hints({"path": paths[0], "status": "vorschlag", "cues": [],
                                     "message": f"Vorschlag {LONE}"}, model_version="v", model_named={})
    assert isinstance(hints, (list, tuple))


def test_the_table_widget_shows_surrogate_paths(app, tmp_path):
    from PySide6.QtWidgets import QLabel, QPlainTextEdit, QTableWidgetItem
    text = str(tmp_path / _name("x"))
    QTableWidgetItem(text).setToolTip(text)
    QLabel(text)
    QPlainTextEdit().appendPlainText(text)


def test_ui_state_keeps_corrections_and_hints_of_surrogate_paths(harness, monkeypatch, tmp_path):
    """ui_state.json (autocue_service._write_ui_state): bis zum Zusammenbau
    json.dumps(ensure_ascii=False) + write_text(utf-8) — ein Surrogat im
    Schluessel warf UnicodeEncodeError im Slot des Dienstes, ui_state.json
    blieb ungeschrieben und dieselbe Korrektur erschien nach jedem Neustart
    wieder."""
    path = str(tmp_path / "Library" / "Techno" / _name("x"))
    corrections = {"tracks": 1, "by_status": {"korrigiert": 1}, "labels": 0, "new_corrections": [
        {"path": path, "status": "korrigiert", "detected_at": "2026-11-21T10:00:00+00:00",
         "changes": {"moved": 1, "added": 0, "deleted": 0, "renamed": 0, "nudged": 0}}]}
    h = harness()
    h.fake.status_docs = [status_doc([], durchgang=corrections)]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    summary = "1 Track mit Auto-Cues hast du in Serato geändert."
    assert h.texts().count(summary) == 1
    state_file = h.work / "ui_state.json"
    assert state_file.is_file(), "ui_state.json nicht geschrieben"
    state_file.read_bytes().decode("utf-8")
    seen = json.loads(state_file.read_text(encoding="utf-8"))["seen_corrections"]
    assert seen and seen[0].startswith(path + "|"), seen

    again = harness()
    again.fake.status_docs = [status_doc([], durchgang=corrections)]
    again.start(monkeypatch)
    assert wait_until(lambda: again.snap().has_status and again.idle())
    assert summary not in again.texts(), "die gesehene Korrektur erschien nach dem Neustart wieder"


def test_the_log_file_keeps_a_line_with_a_surrogate(tmp_path, monkeypatch):
    """Logdatei (core/logger.py, FileHandler utf-8): bis zum Zusammenbau
    strikt — die Zeile fehlte in der Datei und logging schrieb "--- Logging
    error ---" mit Traceback auf stderr. Jetzt: das Surrogat als \\udXXX."""
    from musicautomate.core import logger as logger_mod
    errors = []
    monkeypatch.setattr(logging.Handler, "handleError", lambda self, record: errors.append(record))
    handler = logger_mod.file_handler(tmp_path / "ma.log")
    record = logging.LogRecord("musicautomate", logging.INFO, __file__, 1, f"[Auto-Cue] {_name('x')}", None, None)
    handler.emit(record)
    handler.close()
    assert errors == []
    text = (tmp_path / "ma.log").read_text(encoding="utf-8")
    assert "\\ud800" in text and "\\udcff" in text


def test_the_app_logger_uses_the_tolerant_file_handler():
    from musicautomate.core.logger import AppLogger
    handlers = [h for h in AppLogger()._file_logger.handlers if isinstance(h, logging.FileHandler)]
    assert handlers and all(h.errors == "backslashreplace" for h in handlers)


def test_the_log_panel_takes_a_surrogate_line(app):
    from musicautomate.gui.widgets.log_panel import LogPanel
    panel = LogPanel()
    panel.append_log("12:00:00", "Auto-Cue", f"Auto-Cue-Fehler: {_name('x')}", "alert", "")


def test_learning_message_and_log_with_surrogates():
    last = {"result": "fehler", "reason": "fehler", "message": f"nicht lesbar: {_name('x')}",
            "device": "cpu", "device_problem": "kein_cuda_build"}
    lines = rules.result_lines(last)
    assert any(LONE in line for line in lines)
    learning = {"state": "bereit", "log": f"C:/state/{_name('log')}", "last": last}
    snap = view.snapshot_with_learning(view.Snapshot(), bridge.BridgeResult(
        True, "ok", 0, {"learning": learning, "format": "autocue-lernstand/1"}))
    assert isinstance(view.strip_view(snap, None).text, str)
    running = {"state": "laeuft", "phase": "scan", "phase_n": 1, "phase_total": 5, "done": 1, "total": 2,
               "detail": f"liest {_name('x')}", "log": f"C:/state/{_name('log')}"}
    assert any(LONE in line for line in rules.progress_lines(running))


def test_a_surrogate_path_through_the_fake_and_the_real_bridge(app, tmp_path, monkeypatch):
    """Ende zu Ende mit der Attrappe (Marker FAKE:SURROGATE): eine Datei, deren
    Name auf diesem System ein Surrogat traegt (Linux: Byte 0xff -> \\udcff),
    geht per --dateiliste hinein; das Dokument kommt mit Pfad und Meldung
    (\\ud800, \\udcff) unveraendert durch Bruecke und Worker zurueck, und die
    Zeile der Tabelle traegt genau diesen Pfad."""
    from musicautomate.gui.widgets.workers import AutoCueWorker
    from tests.test_autocue_contract import FAKE_DIR
    if sys.platform == "win32":
        pytest.skip("der Linux-Weg (surrogateescape) — unter Windows traegt der Name das Surrogat selbst")
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    lib = tmp_path / "Library"
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(lib))
    raw = os.fsencode(str(lib / "Techno")) + b"/A\xff - B.mp3"
    os.makedirs(os.path.dirname(raw))
    with open(raw, "wb") as fh:
        fh.write(b"FAKE:SURROGATE")
    path = os.fsdecode(raw)
    assert ESCAPED in path
    cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR), "library_dir": str(lib)}
    worker = AutoCueWorker("status", {"cfg": cfg, "entries": [{"path": path}], "work_dir": tmp_path / "work"})
    got = {}
    worker.finished_result.connect(lambda payload: got.setdefault("payload", payload))
    worker.start()
    assert wait_until(lambda: "payload" in got, 60.0)
    worker.wait(5000)
    result = got["payload"]["result"]
    assert result["reason"] == "ok", result
    item = result["data"]["files"][0]
    assert (item["path"], item["state"]) == (path, "bereit")
    assert LONE in item["message"] and ESCAPED in item["message"]
    built = rows_mod.build_rows([], result["data"]["files"], str(lib))
    assert [r.key for r in built] == [path]
    assert isinstance(rows_mod.note_tooltip(built[0]), str)
