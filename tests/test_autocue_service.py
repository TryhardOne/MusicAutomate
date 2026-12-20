"""AutoCueService + AutoCueWorker (gui/widgets/autocue_service.py, 11/2026).

Alles offscreen gegen eine Fake-Bruecke (Methoden wie core.autocue_bridge,
Ergebnisse als echte BridgeResult), eine Fake-Serato-Pruefung (liefert, was
der Test gerade einstellt) und eine Exportliste im tmp_path. Die Auftraege
laufen wirklich in AutoCueWorker-Threads; gewartet wird mit einer
processEvents-Schleife (nicht QTest.qWait — die Worker brauchen den GIL).
Ein Integrationstest am Ende geht durch die ECHTE Bruecke und das Fake-
autocue (tests/fake_autocue) — nie das echte autocue, nie %LOCALAPPDATA%,
nie die Musik-Library, nie Serato.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_autocue_service.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import functools
import json
import subprocess
import sys
import textwrap
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_rows
from musicautomate.core import autocue_view as view
from musicautomate.core import export_history
from musicautomate.core import i18n
from musicautomate.gui.widgets import preview_player
from musicautomate.gui.widgets.autocue_service import AutoCueService
from musicautomate.gui.widgets.workers import AutoCueWorker

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
SERATO = ["Serato DJ Pro.exe"]
RUN_ID = "20261121-111714"


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _german():
    old = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = old


def wait_until(predicate, timeout_s=5.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    QCoreApplication.processEvents()
    return bool(predicate())


def settle(seconds=0.15):
    """Ereignisse eine Weile abarbeiten (fuer "passiert NICHT"-Pruefungen)."""
    wait_until(lambda: False, seconds)


def make_doc(command="status", reason="ok", exit_code=0, **fields):
    doc = {"schema": bridge.SCHEMA, "format": f"autocue-{command}/1", "reason": reason,
           "exit": exit_code, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "host": "STUDIOPC",
           "state_dir": "", "model": {"available": True, "version": "werk-20261116",
                                      "created": "2026-11-16T02:00:00", "warning": None},
           "serato": {"running": False, "processes": []}, "files": [],
           "learning": {"state": "nicht_verfuegbar"}}
    doc.update(fields)
    return doc


def as_result(doc, command="status"):
    if doc is None:
        return bridge.BridgeResult(False, bridge.FEHLER, 1, None, error="kaputt", command=command)
    if isinstance(doc, bridge.BridgeResult):
        return doc
    reason = doc.get("reason", "ok")
    ok = reason == "ok"
    return bridge.BridgeResult(ok, reason, doc.get("exit"), doc,
                               error=None if ok else (doc.get("message") or reason), command=command)


def status_doc(paths_states, **fields):
    """paths_states: (Pfad, Zustand) oder (Pfad, Zustand, Extras) — Extras
    ergaenzen den files-Eintrag (z.B. source, tool, provenance, cues)."""
    files, counts = [], {}
    for path, state, *extra in paths_states:
        item = {"path": str(path), "exists": True, "state": state, "grid": state != "wartet_auf_serato",
                "cues": 0, "provenance": None, "tool": None, "message": state}
        if extra:
            item.update(extra[0])
        files.append(item)
        counts[state] = counts.get(state, 0) + 1
    fields.setdefault("runs", [])
    return make_doc("status", files=files, counts=counts, **fields)


def tool(run=RUN_ID, status="unveraendert", origin="cli"):
    return {"entry": "e1", "run": run, "written_at": "2026-11-21T11:17:14+00:00",
            "model_version": "werk-20261116", "end_rule": "never", "grid_source": "serato",
            "cues_written": 5, "status": status, "label": False, "origin": origin,
            "changes": {"moved": 0, "added": 0, "deleted": 0, "renamed": 0, "nudged": 0}}


class SeratoProbe:
    """Fake fuer serato_watch.serato_processes: liefert den eingestellten Wert."""

    def __init__(self, value=()):
        self.value = list(value) if value is not None else None
        self.calls = 0
        self._lock = threading.Lock()

    def set(self, value):
        with self._lock:
            self.value = list(value) if value is not None else None

    def __call__(self):
        with self._lock:
            self.calls += 1
            return None if self.value is None else list(self.value)


class FakeBridge:
    """Ersatz fuer core.autocue_bridge — zeichnet jeden Aufruf auf."""

    MAX_AUTO_TRACKS = bridge.MAX_AUTO_TRACKS

    def __init__(self):
        self.calls = []
        self._lock = threading.Lock()
        self.status_docs = [status_doc([])]
        self.write_doc = None
        self.undo_doc = None
        self.lernstand_result = None
        self.launch_pid = None           # Kurzform: "lernen --auto" antwortet ok (pid im Dokument)
        self.launch_result = None        # sonst ein eigenes BridgeResult (z.B. gpu_belegt)
        self.raise_on = set()
        self.write_block = None          # threading.Event: write wartet darauf (oder Abbruch)
        self.cancel_doc = None           # Dokument, mit dem write auf einen Abbruch antwortet
        self.status_block = None         # dito fuer status
        self.undo_block = None           # dito fuer undo
        self.undo_cancel_doc = None      # Dokument, mit dem undo auf einen Abbruch antwortet
        self.cancel_seen = threading.Event()
        self.host_ok = True
        self.old_status = False          # True: status kennt --mit-ledger nicht (aelteres autocue)

    # -- Aufzeichnung
    def _record(self, name, **info):
        with self._lock:
            self.calls.append((name, info))

    def names(self):
        with self._lock:
            return [c[0] for c in self.calls]

    def last(self, name):
        with self._lock:
            found = [info for n, info in self.calls if n == name]
        return found[-1] if found else None

    def count(self, name):
        return self.names().count(name)

    # -- API wie core.autocue_bridge
    def is_autocue_host(self, host=None):
        return self.host_ok

    def default_work_dir(self):  # pragma: no cover - die Tests geben work_dir
        raise AssertionError("Tests geben dem Dienst einen work_dir")

    def status(self, cfg, entries, *, work_dir, durchgang=True, with_ledger=False, cancel_check=None, **kw):
        self._record("status", cfg=dict(cfg), entries=[dict(e) for e in entries], durchgang=durchgang,
                     work_dir=str(work_dir), with_ledger=with_ledger)
        if "status" in self.raise_on:
            raise RuntimeError("Fake-Bruecke kaputt")
        if with_ledger and self.old_status:
            # Aelteres autocue: --mit-ledger ist unbekannt (argparse, Exit 2, kein Dokument).
            return bridge.BridgeResult(False, bridge.NICHT_VERFUEGBAR, 2, None, command="status",
                                       returncode=2, error="autocue kennt den Befehl status (noch) nicht")
        if self.status_block is not None:
            while not self.status_block.is_set():
                if cancel_check is not None and cancel_check():
                    self.cancel_seen.set()
                    return bridge.BridgeResult(False, bridge.ABGEBROCHEN, None, None, error="abgebrochen",
                                               command="status", cancelled=True)
                time.sleep(0.01)
        with self._lock:
            doc = self.status_docs.pop(0) if len(self.status_docs) > 1 else self.status_docs[0]
        return as_result(doc, "status")

    def write(self, cfg, paths, *, work_dir, max_tracks=80, on_progress=None, on_event=None,
              cancel_check=None, **kw):
        plist = [p["path"] if isinstance(p, dict) else str(p) for p in paths]
        self._record("write", paths=plist, max_tracks=max_tracks, entries=list(paths))
        statuses = {}
        planned = self.write_doc if isinstance(self.write_doc, dict) else {}
        for item in planned.get("files") or []:
            statuses[item.get("path")] = item.get("status")
        for n, path in enumerate(plist, 1):
            if on_progress is not None:
                on_progress(n, len(plist))
            if on_event is not None:   # wie autocue: ein track-Ereignis je Datei
                on_event({"event": "progress", "n": n, "total": len(plist), "path": path})
                on_event({"event": "track", "path": path, "status": statuses.get(path, "geschrieben")})
        if self.write_block is not None:
            while not self.write_block.is_set():
                if cancel_check is not None and cancel_check():
                    self.cancel_seen.set()
                    if self.cancel_doc is not None:  # autocue hielt an der Stoppdatei an
                        return bridge.BridgeResult(False, bridge.STOPDATEI, 1, self.cancel_doc,
                                                   error="angehalten", command="vorschlag", cancelled=True)
                    return bridge.BridgeResult(False, bridge.ABGEBROCHEN, None, None, error="abgebrochen",
                                               command="vorschlag", cancelled=True)
                time.sleep(0.01)
        doc = self.write_doc
        if doc is None:
            files = [{"path": p, "status": "geschrieben", "message": "Cues gesetzt",
                      "cues": [{"slot": i} for i in range(1, 6)], "ledger": f"e{i}"}
                     for i, p in enumerate(plist)]
            doc = make_doc("vorschlag", files=files, run=RUN_ID, writing=True, origin="musicautomate",
                           undo={"run": RUN_ID, "command": "autocue.cmd zurueck --lauf " + RUN_ID},
                           counts={"geschrieben": len(files)})
        return as_result(doc, "vorschlag")

    def undo(self, cfg, run_id, *, work_dir, on_progress=None, on_event=None, cancel_check=None, **kw):
        self._record("undo", run_id=run_id)
        doc = self.undo_doc or make_doc("zurueck", run=run_id, files=[], counts={})
        files = [f for f in doc.get("files") or [] if isinstance(f, dict)]
        for n, item in enumerate(files, 1):
            if on_progress is not None:
                on_progress(n, len(files))
            if on_event is not None:   # zurueck: result je Datei
                on_event({"event": "track", "path": item.get("path"), "result": item.get("result")})
        if self.undo_block is not None:
            while not self.undo_block.is_set():
                if cancel_check is not None and cancel_check():
                    self.cancel_seen.set()
                    if self.undo_cancel_doc is not None:  # autocue hielt an der Stoppdatei an
                        return bridge.BridgeResult(False, bridge.STOPDATEI, 1, self.undo_cancel_doc,
                                                   error="angehalten", command="zurueck", cancelled=True)
                    return bridge.BridgeResult(False, bridge.ABGEBROCHEN, None, None, error="abgebrochen",
                                               command="zurueck", cancelled=True)
                time.sleep(0.01)
        return as_result(doc, "zurueck")

    def learning_state(self, cfg, *, work_dir, cancel_check=None, **kw):
        self._record("lernstand")
        if self.lernstand_result is not None:
            return self.lernstand_result
        return bridge.BridgeResult(False, bridge.NICHT_VERFUEGBAR, 2, None,
                                   error="autocue kennt den Befehl lernstand (noch) nicht",
                                   command="lernstand", returncode=2)

    def launch_learning(self, cfg, *, work_dir=None, **kw):
        self._record("lernen", work_dir=str(work_dir), kw=sorted(kw))
        if self.launch_result is not None:
            return as_result(self.launch_result, "lernen")
        if self.launch_pid is not None:
            return as_result(make_doc("lernen", pid=self.launch_pid), "lernen")
        return bridge.BridgeResult(False, bridge.NICHT_VERFUEGBAR, 2, None, command="lernen", returncode=2,
                                   error="autocue kennt den Befehl lernen (noch) nicht")


class Harness:
    """Dienst + Fakes + gesammelte Logzeilen und Snapshots."""

    def __init__(self, tmp_path, *, cfg=None, probe=(), fake=None, history_entries=None):
        self.tmp = tmp_path
        self.cfg = {"autocue_enabled": True, "autocue_dir": str(tmp_path / "autocue"),
                    "autocue_auto_write": False, "autocue_auto_learn": True,
                    "autocue_learn_threshold": 100, "library_dir": str(tmp_path / "Library")}
        self.cfg.update(cfg or {})
        self.fake = fake or FakeBridge()
        self.probe = probe if isinstance(probe, SeratoProbe) else SeratoProbe(probe)
        self.history_entries = history_entries
        self.clock_now = [1000.0]
        self.work = tmp_path / "work"
        self.service = AutoCueService(
            bridge=self.fake, serato_probe=self.probe, history=self, clock=self.clock,
            config=lambda: self.cfg, work_dir=self.work,
        )
        self.logs = []
        self.snaps = []
        self.service.log.connect(self._on_log)
        self.service.changed.connect(self.snaps.append)

    # history-API (pending_entries) — standardmaessig leer
    def pending_entries(self, library_dir, **kw):
        if self.history_entries is None:
            return [], []
        return self.history_entries

    def clock(self):
        return self.clock_now[0]

    def _on_log(self, text, level):
        self.logs.append((text, level))

    def texts(self):
        return [text for text, _level in self.logs]

    def snap(self):
        return self.service.snapshot()

    def start(self, monkeypatch):
        monkeypatch.delenv("MUSICAUTOMATE_NO_AUTOCUE", raising=False)
        self.service.start()

    def idle(self):
        return self.service._job is None and self.service._probe_worker is None

    def wait_idle(self, timeout_s=5.0):
        assert wait_until(self.idle, timeout_s), "Dienst kommt nicht zur Ruhe"

    def dispose(self):
        self.service.stop()
        wait_until(self.idle, 2.0)
        self.service.deleteLater()
        QCoreApplication.processEvents()


@pytest.fixture
def harness(app, tmp_path):
    made = []

    def make(**kw):
        h = Harness(tmp_path, **kw)
        made.append(h)
        return h

    yield make
    for h in made:
        h.dispose()


def entry(path, ts="2026-11-21T09:00:00"):
    return export_history.ExportEntry(ts=ts, filename=os.path.basename(path), dst=str(path), genre="Techno",
                                      ext=os.path.splitext(str(path))[1].lower(), overwritten=False,
                                      source="export")


def library(tmp_path, *names):
    lib = tmp_path / "Library" / "Techno"
    lib.mkdir(parents=True, exist_ok=True)
    out = []
    for name in names:
        p = lib / name
        p.write_bytes(b"")
        out.append(p)
    return out


# ---------------------------------------------------------------------------
# AutoCueWorker
# ---------------------------------------------------------------------------

class _WorkerBridge:
    def __init__(self):
        self.cancel_seen = threading.Event()
        self.kwargs = None

    def write(self, cfg, paths, *, work_dir, max_tracks=80, on_progress=None, on_event=None,
              cancel_check=None, **kw):
        self.kwargs = dict(cfg=cfg, paths=paths, work_dir=work_dir, max_tracks=max_tracks)
        self.extra = kw
        self.on_event = on_event
        for n in (1, 2, 3):
            on_progress(n, 3)
        if on_event is not None:
            on_event({"event": "progress", "n": 1, "total": 3, "path": "a.mp3"})  # kein track: faellt weg
            on_event({"event": "track", "path": "a.mp3", "status": "geschrieben"})
            on_event({"event": "track", "path": "b.mp3", "status": "kein_vorschlag"})
            on_event({"event": "track", "path": None, "status": "geschrieben"})    # ohne Pfad: faellt weg
            on_event({"event": "track", "path": "c.mp3", "result": "cues_zurueck"})  # zurueck: result
        return as_result(make_doc("vorschlag", run=RUN_ID), "vorschlag")

    def status(self, cfg, entries, *, work_dir, durchgang=True, cancel_check=None):
        # Ohne **kw: bekaeme status on_progress/on_event, scheiterte der Aufruf.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if cancel_check():
                self.cancel_seen.set()
                return bridge.BridgeResult(False, bridge.ABGEBROCHEN, None, None, cancelled=True)
            time.sleep(0.01)
        return as_result(make_doc())

    def undo(self, cfg, run_id, *, work_dir, on_progress=None, cancel_check=None, **kw):
        raise RuntimeError("Fake: zurueck kaputt")

    def launch_learning(self, cfg, **kw):
        self.learn_kw = kw
        return as_result(make_doc("lernen", pid=4711), "lernen")


def _run_worker(worker):
    got = {"progress": [], "result": None, "error": None}
    worker.progress.connect(lambda c, t_: got["progress"].append((c, t_)))
    worker.finished_result.connect(lambda r: got.__setitem__("result", r))
    worker.error.connect(lambda m: got.__setitem__("error", m))
    worker.start()
    return got


def test_worker_emits_progress_and_the_result_as_plain_data(app):
    fake = _WorkerBridge()
    worker = AutoCueWorker("write", {"cfg": {"x": 1}, "paths": ["a.mp3"], "work_dir": "w", "max_tracks": 5},
                           bridge=fake)
    got = _run_worker(worker)
    assert wait_until(lambda: got["result"] is not None and not worker.isRunning())
    assert got["progress"] == [(1, 3), (2, 3), (3, 3)]
    assert got["result"]["action"] == "write"
    assert got["result"]["result"]["reason"] == "ok"
    assert got["result"]["result"]["data"]["run"] == RUN_ID
    assert isinstance(got["result"]["result"], dict)
    assert fake.kwargs == {"cfg": {"x": 1}, "paths": ["a.mp3"], "work_dir": "w", "max_tracks": 5}
    # Beim Schliessen: Stoppdatei, nach STOP_GRACE_S beendet die Bruecke autocue selbst ...
    assert fake.extra == {"stop_grace_s": AutoCueWorker.STOP_GRACE_S}
    # ... und stop() wartet laenger als dieser ganze Kill-Pfad (nie terminate() davor).
    assert worker.graceful_wait_ms == int(bridge.cancel_bound_s(AutoCueWorker.STOP_GRACE_S) * 1000)
    assert worker.graceful_wait_ms > (AutoCueWorker.STOP_GRACE_S + bridge.KILL_TIMEOUT_S) * 1000
    assert worker.result_payload == got["result"], "stop() liest das Ergebnis auch ohne Signal"
    worker.wait(1000)


def test_worker_relays_track_events_of_write_and_undo_only(app):
    """on_event der Bruecke -> track_event(path, status): nur "track"-Ereignisse
    mit Pfad; status aus "status" (vorschlag) bzw. "result" (zurueck)."""
    fake = _WorkerBridge()
    worker = AutoCueWorker("write", {"cfg": {}, "paths": ["a.mp3"], "work_dir": "w"}, bridge=fake)
    events = []
    worker.track_event.connect(lambda path, status: events.append((path, status)))
    got = _run_worker(worker)
    assert wait_until(lambda: got["result"] is not None and not worker.isRunning() and len(events) >= 3)
    settle(0.05)
    assert events == [("a.mp3", "geschrieben"), ("b.mp3", "kein_vorschlag"), ("c.mp3", "cues_zurueck")]
    assert callable(fake.on_event)
    worker.wait(1000)

    seen = {}

    class LookBridge:
        def learning_state(self, cfg, **kw):
            seen["lernstand"] = sorted(kw)
            return as_result(make_doc("lernstand"), "lernstand")

    worker = AutoCueWorker("lernstand", {"cfg": {}, "work_dir": "w"}, bridge=LookBridge())
    got = _run_worker(worker)
    assert wait_until(lambda: got["result"] is not None and not worker.isRunning())
    assert seen["lernstand"] == ["cancel_check", "work_dir"], "lernstand: kein on_progress/on_event"
    worker.wait(1000)


def test_worker_cancel_reaches_the_bridge_cancel_check(app):
    fake = _WorkerBridge()
    worker = AutoCueWorker("status", {"cfg": {}, "entries": [], "work_dir": "w"}, bridge=fake)
    got = _run_worker(worker)
    assert wait_until(worker.isRunning, 2)
    worker.cancel()
    assert fake.cancel_seen.wait(3)
    assert wait_until(lambda: got["result"] is not None)
    assert got["result"]["result"]["reason"] == bridge.ABGEBROCHEN
    worker.wait(1000)


def test_worker_error_fires_when_the_bridge_raises(app):
    worker = AutoCueWorker("undo", {"cfg": {}, "run_id": RUN_ID, "work_dir": "w"}, bridge=_WorkerBridge())
    got = _run_worker(worker)
    assert wait_until(lambda: got["error"] is not None)
    assert "zurueck kaputt" in got["error"]
    assert got["result"] is None
    worker.wait(1000)


def test_worker_prepare_runs_in_the_thread_and_can_refuse(app):
    fake = _WorkerBridge()
    seen = {}

    def prepare(cancel):
        seen["thread"] = threading.current_thread() is not threading.main_thread()
        return {"refused": "serato", "serato": SERATO}

    worker = AutoCueWorker("write", {"cfg": {}, "paths": [], "work_dir": "w", "prepare": prepare}, bridge=fake)
    got = _run_worker(worker)
    assert wait_until(lambda: got["result"] is not None)
    assert seen["thread"] is True
    assert got["result"] == {"action": "write", "result": None, "refused": "serato", "serato": SERATO}
    assert fake.kwargs is None, "verweigert: die Bruecke wird gar nicht gerufen"
    worker.wait(1000)


def test_worker_learning_launch_returns_the_result_and_is_not_cancellable(app):
    fake = _WorkerBridge()
    worker = AutoCueWorker("lernen", {"cfg": {}, "work_dir": "w"}, bridge=fake)
    got = _run_worker(worker)
    assert wait_until(lambda: got["result"] is not None)
    assert got["result"]["result"]["reason"] == "ok"
    assert got["result"]["result"]["data"]["pid"] == 4711
    # Kein cancel_check: ein kill_tree beim Abspalten des Lernprozesses traefe ihn mit.
    assert fake.learn_kw == {"work_dir": "w"}
    worker.wait(1000)


def test_worker_skips_the_bridge_when_cancelled_during_prepare(app):
    fake = _WorkerBridge()
    holder = {}

    def prepare(cancel):
        holder["worker"].cancel()  # App wird geschlossen, waehrend Serato geprueft wird
        return {"serato": []}

    worker = AutoCueWorker("write", {"cfg": {}, "paths": [], "work_dir": "w", "prepare": prepare}, bridge=fake)
    holder["worker"] = worker
    got = _run_worker(worker)
    assert wait_until(lambda: got["result"] is not None)
    assert got["result"]["refused"] == "abgebrochen" and got["result"]["result"] is None
    assert fake.kwargs is None
    worker.wait(1000)


def test_worker_rejects_unknown_actions():
    with pytest.raises(ValueError):
        AutoCueWorker("loeschen", {})


# ---------------------------------------------------------------------------
# Start, Test-Naht, Einstellungen
# ---------------------------------------------------------------------------

def test_env_seam_start_creates_no_timers_or_workers(harness):
    h = harness()
    assert os.environ.get("MUSICAUTOMATE_NO_AUTOCUE", "") not in ("", "0"), "conftest setzt die Naht"
    h.service.start()
    settle(0.1)
    s = h.service
    assert not s._started
    assert s._job is None and s._probe_worker is None
    assert not any(tm.isActive() for tm in (s._serato_timer, s._grace_timer, s._learn_timer, s._defer_timer))
    assert h.fake.calls == [] and h.probe.calls == 0
    assert view.strip_view(h.snap()).visible is False


def test_disabled_stays_hidden_and_idle(harness, monkeypatch):
    """Nur noch "aus" haelt den Dienst still — die Rechnersperre ist seit
    04.12.2026 weg (Test dazu in test_autocue_service_setup.py)."""
    h = harness(cfg={"autocue_enabled": False})
    h.start(monkeypatch)
    settle(0.1)
    assert h.fake.calls == [] and h.probe.calls == 0
    assert view.strip_view(h.snap()).visible is False
    assert not h.service._serato_timer.isActive()
    assert h.snap().reason == bridge.DEAKTIVIERT


def test_switching_auto_cue_on_later_starts_on_the_next_trigger(harness, monkeypatch):
    h = harness(cfg={"autocue_enabled": False})
    h.start(monkeypatch)
    settle(0.05)
    assert h.fake.calls == []
    h.cfg["autocue_enabled"] = True   # Einstellungen speichern sofort, melden nichts
    h.service.request_status("seite")
    assert wait_until(lambda: h.fake.count("status") == 1 and h.snap().has_status)
    assert view.strip_view(h.snap()).visible is True
    assert h.service._serato_timer.isActive()


def test_start_runs_status_with_the_mp3_entries_only_and_logs_not_mp3_once(harness, monkeypatch, tmp_path):
    a, b, c = library(tmp_path, "A - One.mp3", "B - Two.flac", "C - Three.mp3")
    hist = tmp_path / "export_history.jsonl"
    for p in (a, b, c):
        assert export_history.record_export(str(p), filename=p.name, genre="Techno", src=None,
                                            overwritten=False, path=hist)
    h = harness()
    h.history_entries = None
    h.service._history = type("H", (), {"pending_entries": staticmethod(functools.partial(
        export_history.pending_entries, path=hist, backfill=False))})()
    h.fake.status_docs = [status_doc([(a, "bereit"), (c, "wartet_auf_serato")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status)
    call = h.fake.last("status")
    assert [e["path"] for e in call["entries"]] == [str(a), str(c)]
    assert all(e["source"] == "musicautomate" and e["exported_at"] for e in call["entries"])
    assert call["durchgang"] is True
    snap = h.snap()
    assert (snap.ready, snap.waiting, snap.not_mp3) == (1, 1, 1)
    not_mp3 = "1 exportierter Track ist keine MP3 – Auto-Cue setzt Cues nur in MP3s."
    assert h.texts().count(not_mp3) == 1

    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert h.texts().count(not_mp3) == 1, "derselbe Stand wird nicht erneut gemeldet"


def test_export_page_requests_are_rate_limited(harness, monkeypatch):
    h = harness()
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("status") == 1 and h.idle())
    h.service.request_status("seite")
    settle(0.05)
    assert h.fake.count("status") == 1, "juenger als 60 s: kein neuer Status"
    h.clock_now[0] += h.service.STATUS_MIN_INTERVAL_S + 1
    h.service.request_status("seite")
    assert wait_until(lambda: h.fake.count("status") == 2)
    h.service.request_status("export")       # nach einem Export immer
    assert wait_until(lambda: h.fake.count("status") == 3)


def test_note_export_without_tracks_does_nothing(harness, monkeypatch):
    h = harness()
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("status") == 1 and h.idle())
    h.service.note_export([])
    settle(0.05)
    assert h.fake.count("status") == 1
    h.service.note_export([{"dst": "x.mp3", "overwritten": False}])
    assert wait_until(lambda: h.fake.count("status") == 2)


# ---------------------------------------------------------------------------
# Serato-Waechter
# ---------------------------------------------------------------------------

def _fast(h, grace_ms=20, poll_ms=30):
    h.service.SERATO_GRACE_MS = grace_ms
    h.service.SERATO_POLL_MS = poll_ms


def _ready_history(tmp_path, n=2):
    paths = library(tmp_path, *[f"T{i} - Track.mp3" for i in range(n)])
    return paths, ([entry(p) for p in paths], [])


def test_serato_running_then_closed_grace_status_then_auto_write(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path)
    h = harness(cfg={"autocue_auto_write": True}, probe=SERATO, history_entries=hist)
    _fast(h)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.probe.calls >= 1 and h.idle())
    settle(0.1)
    assert h.fake.count("write") == 0
    assert "Serato ist offen – die Cues kommen, sobald Serato geschlossen ist." in h.texts()
    assert h.snap().serato_running is True

    h.probe.set([])
    assert wait_until(lambda: h.fake.count("write") == 1, 5)
    texts = h.texts()
    assert "Serato geschlossen – Auto-Cue prüft in 1 Sekunden." in texts
    names = h.fake.names()
    assert names.index("write") > 1 and names[:2] == ["status", "status"], names
    assert h.fake.last("write")["paths"] == [str(p) for p in paths]
    assert h.fake.last("write")["max_tracks"] == 80
    assert wait_until(lambda: h.fake.count("status") == 3), "nach dem Setzen kommt ein Status"


def test_a_status_during_the_grace_does_not_write_early(harness, monkeypatch, tmp_path):
    """Stufe fein F5: frueher mit einer echten Frist von 1,5 s und Zaehlern,
    die der Dienst erst NACH dem abgewarteten Zustand setzt — unter Last rot
    ("assert 4 == 3": der Status nach dem Setzen war schon da). Jetzt laeuft
    die Frist sicher weiter (60 s), ihr Ende loest der Test selbst aus (wie
    der Timer: _on_grace_over), und gezaehlt wird die Reihenfolge der Aufrufe
    bis zum Setzen, nicht ein Stand zu einem Zeitpunkt."""
    paths, hist = _ready_history(tmp_path)
    h = harness(cfg={"autocue_auto_write": True}, probe=SERATO, history_entries=hist)
    _fast(h, grace_ms=60_000, poll_ms=30)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.probe.set([])
    assert wait_until(lambda: h.service._grace_timer.isActive())
    h.service.request_status("export")           # z.B. ein Export waehrend der Gnadenfrist
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle(), 10)
    settle(0.1)                                  # der Dienst hat den Status ganz verarbeitet
    assert h.service._grace_timer.isActive()
    assert h.fake.count("write") == 0, "erst nach der Gnadenfrist"
    h.service._grace_timer.stop()
    h.service._on_grace_over()                   # die Gnadenfrist ist vorbei
    assert wait_until(lambda: h.fake.count("write") == 1, 10)
    names = h.fake.names()
    before = names[:names.index("write")]
    assert before.count("status") == 3, ("nach der Gnadenfrist: Status, dann Setzen", names)


def test_serato_seen_by_the_status_document_counts_as_running(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    _fast(h, grace_ms=20, poll_ms=60_000)        # der Waechter prueft nur einmal (beim Start)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths],
                                     serato={"running": True, "processes": ["Serato DJ Pro.exe"]})]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle() and h.probe.calls >= 1)
    settle(0.1)
    assert h.fake.count("write") == 0
    assert h.snap().serato_running is True
    # Die naechste Waechter-Pruefung sieht Serato zu: das ist ein Schliessen (Gnadenfrist, Status, Setzen).
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.service._on_poll_tick()
    assert wait_until(lambda: h.fake.count("write") == 1, 5)
    assert any(x.startswith("Serato geschlossen") for x in h.texts())


def test_serato_close_in_click_mode_checks_but_does_not_write(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path)
    h = harness(probe=SERATO, history_entries=hist)
    _fast(h)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.probe.set([])
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle(), 5)
    settle(0.15)
    assert h.fake.count("write") == 0
    result = view.strip_view(h.snap())
    assert result.primary.action == view.ACTION_WRITE and result.primary.enabled


def test_serato_reappearing_during_the_grace_cancels_the_check(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path)
    h = harness(cfg={"autocue_auto_write": True}, probe=SERATO, history_entries=hist)
    # Stufe fein F5: die Frist laeuft sicher laenger als der Test (frueher 600 ms
    # echt: unter Last konnte sie ablaufen, bevor der Waechter Serato wieder sah,
    # dann kam der Status doch). Dass sie verfaellt, zeigt der gestoppte Timer.
    _fast(h, grace_ms=60_000, poll_ms=30)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.probe.set([])
    assert wait_until(lambda: any(x.startswith("Serato geschlossen") for x in h.texts()))
    assert h.service._grace_timer.isActive()
    h.probe.set(SERATO)
    assert wait_until(lambda: "Serato gestartet." in h.texts())
    assert not h.service._grace_timer.isActive()
    settle(0.3)
    assert h.fake.count("status") == 1
    assert h.fake.count("write") == 0


def test_unknown_serato_state_counts_as_running(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path)
    h = harness(cfg={"autocue_auto_write": True}, probe=None, history_entries=hist)
    _fast(h)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.probe.calls >= 2)
    settle(0.2)
    assert h.fake.count("write") == 0
    assert h.snap().serato_running is None
    assert "Serato gestartet." not in h.texts()
    # Eigener Text fuer "unbekannt" — "Serato ist offen" stimmte nicht (Review 11/2026).
    unknown_auto = "Auto-Cue kann nicht prüfen, ob Serato läuft – Cues werden erst gesetzt, wenn das wieder geht."
    assert h.texts().count(unknown_auto) == 1
    assert "Serato ist offen – die Cues kommen, sobald Serato geschlossen ist." not in h.texts()
    assert view.strip_view(h.snap()).text == unknown_auto
    # Auch per Klick nicht: die frische Pruefung im Worker kennt den Zustand nicht.
    h.service.write_now()
    assert wait_until(lambda: "Auto-Cue kann nicht prüfen, ob Serato läuft – bitte später erneut." in h.texts())
    assert "Serato läuft – zum Setzen der Cues erst Serato schließen." not in h.texts()
    assert h.fake.count("write") == 0


# ---------------------------------------------------------------------------
# Setzen: Export laeuft, Obergrenze, Modell
# ---------------------------------------------------------------------------

def test_export_busy_defers_the_write_until_the_export_is_done(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    h.service.EXPORT_RECHECK_MS = 20
    busy = [True]
    h.service.set_export_busy_probe(lambda: busy[0])
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: "Auto-Cue wartet, bis der Export fertig ist." in h.texts())
    settle(0.1)
    assert h.fake.count("write") == 0
    assert h.service._defer_timer.isActive()
    busy[0] = False
    assert wait_until(lambda: h.fake.count("write") == 1)
    assert not h.service._defer_timer.isActive()


def test_more_than_the_cap_in_auto_mode_writes_nothing_and_logs(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 81)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    settle(0.1)
    assert h.fake.count("write") == 0
    line = "Auto-Cue: 81 Tracks bereit – mehr als 80 auf einmal, bitte per Klick setzen."
    assert h.texts().count(line) == 1
    assert view.strip_view(h.snap()).primary.action == view.ACTION_WRITE
    # Per Klick ohne Obergrenze.
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1)
    assert h.fake.last("write")["max_tracks"] is None
    assert len(h.fake.last("write")["paths"]) == 81


def test_missing_model_disables_writing(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    no_model = {"available": False, "version": None, "created": None, "warning": None}
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths], model=no_model)]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    settle(0.1)
    assert h.fake.count("write") == 0
    result = view.strip_view(h.snap())
    assert result.primary.action == view.ACTION_WRITE and result.primary.enabled is False
    h.service.write_now()
    settle(0.1)
    assert h.fake.count("write") == 0
    assert ("Auto-Cue nicht verfügbar: kein Modell gefunden", "alert") in h.logs


def test_a_track_that_keeps_failing_is_not_auto_written_again(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")])]
    h.fake.write_doc = make_doc("vorschlag", reason="fehler", exit_code=1, run=RUN_ID,
                                message="mindestens ein Track ist fehlgeschlagen",
                                files=[{"path": str(paths[0]), "status": "fehler",
                                        "message": "Schreiben fehlgeschlagen", "cues": []}])
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("write") == 1 and h.fake.count("status") == 2 and h.idle())
    settle(0.2)
    assert h.fake.count("write") == 1, "keine Endlosschleife Status -> Setzen -> Status"
    assert ("  T0 - Track: nicht geschrieben – Schreiben fehlgeschlagen", "alert") in h.logs
    # Der Track bleibt "bereit", automatisch kommt er nicht mehr dran — die
    # Leiste bietet den Klick an statt "die Cues werden gleich gesetzt".
    result = view.strip_view(h.snap())
    assert result.text == "Auto-Cue: 1 Track bereit für Cues."
    assert result.primary.action == view.ACTION_WRITE and result.primary.enabled


BATCH_FAILURES = {
    # vorschlag stuerzt ab (z.B. torch fehlt), status laeuft weiter: kein Dokument
    "absturz": bridge.BridgeResult(False, bridge.FEHLER, 1, None, error="ModuleNotFoundError: torch",
                                   command="vorschlag"),
    "sperre": make_doc("vorschlag", reason="sperre_belegt", exit_code=5, files=[],
                       message="ein anderer autocue-Lauf haelt die Schreibsperre"),
    "modell": make_doc("vorschlag", reason="kein_modell", exit_code=4, files=[],
                       message="Modell nicht ladbar"),
    # Echtes autocue bei einem Bug: Dokument "abgebrochen" (Exit 1) OHNE Abbruch
    # von hier — ein Fehler, kein Abbruch (Review 11/2026: sonst Endlosschleife).
    "intern": make_doc("vorschlag", reason="abgebrochen", exit_code=1, files=[],
                       message="Interner Fehler: ModuleNotFoundError: No module named 'torch'"),
}


@pytest.mark.parametrize("failure", sorted(BATCH_FAILURES))
def test_a_failing_auto_write_batch_is_tried_once_then_offered_by_click(harness, monkeypatch, tmp_path, failure):
    paths, hist = _ready_history(tmp_path, 2)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.fake.write_doc = BATCH_FAILURES[failure]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("write") == 1 and h.fake.count("status") == 2 and h.idle())
    settle(0.3)
    assert h.fake.count("write") == 1, "kein Kreislauf Setzen -> Status -> Setzen"
    assert h.fake.count("status") == 2
    alerts = [text for text, level in h.logs if level == "alert"]
    assert len(alerts) <= 1, alerts
    result = view.strip_view(h.snap())
    assert result.text == "Auto-Cue: 2 Tracks bereit für Cues."
    assert result.primary.action == view.ACTION_WRITE and result.primary.enabled
    # Per Klick geht es jederzeit erneut ...
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 2 and h.idle())
    assert h.fake.last("write")["max_tracks"] is None
    # ... und ein neuer Export desselben Tracks gibt ihn fuer "automatisch" frei.
    h.fake.write_doc = None
    h.service.note_export([{"dst": str(paths[0]), "overwritten": True}])
    assert wait_until(lambda: h.fake.count("write") == 3 and h.idle())
    assert h.fake.last("write")["paths"] == [str(paths[0])]
    assert h.fake.last("write")["max_tracks"] == 80


def test_an_internal_autocue_error_in_a_click_write_is_an_error(harness, monkeypatch, tmp_path):
    """Klick, autocue stuerzt intern ab (Dokument "abgebrochen", Exit 1, nicht
    abgebrochen von hier): rote Logzeile und Fehler-Zustand — vorher geschah
    sichtbar nichts (Review 11/2026)."""
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")])]
    h.fake.write_doc = BATCH_FAILURES["intern"]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.status_block = threading.Event()      # der Status danach haengt: Fehler-Zustand ansehen
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("status") == 2)
    line = ("Auto-Cue-Fehler: Interner Fehler: ModuleNotFoundError: No module named 'torch'", "alert")
    assert line in h.logs
    failed = [s for s in h.snaps if s.error is not None]
    assert failed and failed[-1].reason == "fehler"
    assert view.strip_view(replace(failed[-1], checking=False)).text == "Auto-Cue: Fehler – Details im Log."
    h.fake.status_block.set()
    assert wait_until(h.idle)


def test_a_queued_click_after_a_status_with_nothing_ready_writes_nothing(harness, monkeypatch, tmp_path):
    """Klick hinter einem laufenden Status, der dann 0 bereit meldet: kein
    Setz-Lauf ueber die ganze Exportliste (Review 11/2026)."""
    claims = []
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: claims.append(list(p)))
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    paths, hist = _ready_history(tmp_path, 6)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths[:2]] + [(p, "hat_cues") for p in paths[2:]]),
                          status_doc([(p, "hat_cues") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.snap().ready == 2
    h.fake.status_block = threading.Event()
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 2)
    h.service.write_now()                        # der Knopf war noch aktiv
    h.fake.status_block.set()
    assert wait_until(h.idle)
    settle(0.2)
    assert h.fake.count("write") == 0
    assert claims == []
    assert h.snap().ready == 0


def test_auto_mode_keeps_its_text_while_tracks_are_still_pending(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 2)
    h = harness(cfg={"autocue_auto_write": True}, probe=SERATO, history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.snap().auto_write is True
    assert view.strip_view(h.snap()).text == (
        "Serato läuft – 2 Tracks bekommen ihre Cues, sobald Serato geschlossen ist.")


# ---------------------------------------------------------------------------
# Ergebnis eines Schreiblaufs, Vorhoer-Player
# ---------------------------------------------------------------------------

def test_write_result_fills_last_run_logs_per_track_and_claims_the_files(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 4)
    claims, unlocks = [], []
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: claims.append(list(p)))
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: unlocks.append(list(p)))
    h = harness(history_entries=hist)
    after = status_doc([(paths[0], "hat_cues"), (paths[1], "hat_cues"), (paths[2], "schon_bearbeitet"),
                        (paths[3], "bereit")],
                       runs=[{"run": RUN_ID, "finished_at": "2026-11-21T11:17:14+00:00",
                              "origin": "musicautomate", "written": 2, "undoable": 2}])
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), after]
    cues = [{"slot": i, "bar": 16 * i, "ms": 1000 * i, "name": "", "score": 0.9} for i in range(1, 6)]
    h.fake.write_doc = make_doc(
        "vorschlag", reason="fehler", exit_code=1, run=RUN_ID, writing=True, origin="musicautomate",
        message="mindestens ein Track ist fehlgeschlagen", time="2026-11-21T11:17:14+00:00",
        undo={"run": RUN_ID, "command": "autocue.cmd zurueck --lauf " + RUN_ID},
        files=[
            {"path": str(paths[0]), "status": "geschrieben", "message": "", "cues": cues},
            {"path": str(paths[1]), "status": "geschrieben", "message": "", "cues": cues[:4]},
            {"path": str(paths[2]), "status": "kein_vorschlag", "message": "", "cues": []},
            {"path": str(paths[3]), "status": "fehler", "message": "Tag nicht schreibbar", "cues": []},
        ])
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert view.strip_view(h.snap()).text == "Auto-Cue: 4 Tracks bereit für Cues."
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.fake.count("status") == 2 and h.idle())
    written = [str(p) for p in paths]
    assert claims == [written]
    assert unlocks == [written]
    # Schon das Ergebnis des Schreiblaufs fuellt last_run (vor dem naechsten Status) ...
    first = next(s.last_run for s in h.snaps if s.last_run)
    assert first == {"run": RUN_ID, "finished_at": "2026-11-21T11:17:14+00:00", "origin": "musicautomate",
                     "written": 2, "undoable": 2}
    # ... der Status danach bestaetigt ihn aus autocues Ledger.
    last = h.snap().last_run
    assert (last["run"], last["written"], last["undoable"], last["origin"]) == (RUN_ID, 2, 2, "musicautomate")
    assert view.strip_view(h.snap()).secondary.action == view.ACTION_UNDO
    texts = h.texts()
    assert "2 Tracks haben Cues bekommen." in texts
    assert "  T0 - Track: 5 Cues gesetzt" in texts
    assert "  T1 - Track: 4 Cues gesetzt" in texts
    assert "  T2 - Track: kein Vorschlag" in texts
    assert ("  T3 - Track: nicht geschrieben – Tag nicht schreibbar", "alert") in h.logs
    assert not any(x.startswith("Auto-Cue-Fehler") for x in texts), "der Track-Fehler steht schon da"
    assert any(s.writing == (4, 4) for s in h.snaps), "Fortschritt kommt in der Leiste an"
    assert h.snap().writing is None
    progress = [x for x in texts if x.startswith("\r")]
    assert progress and progress[-1] == "\rAuto-Cue setzt Cues … 4/4"
    assert h.fake.last("write")["entries"][0]["source"] == "musicautomate"


def test_after_a_write_the_strip_does_not_offer_the_written_tracks_again(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 3)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.fake.write_doc = make_doc(
        "vorschlag", run=RUN_ID, writing=True, origin="musicautomate",
        undo={"run": RUN_ID, "command": "autocue.cmd zurueck --lauf " + RUN_ID},
        files=[{"path": str(paths[0]), "status": "geschrieben", "message": "", "cues": [{"slot": 1}]},
               {"path": str(paths[1]), "status": "kein_vorschlag", "message": "", "cues": []},
               {"path": str(paths[2]), "status": "fehler", "message": "Tag gesperrt", "cues": []}])
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.snap().ready == 3
    h.fake.status_block = threading.Event()      # der Status nach dem Setzen haengt
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("status") == 2)
    snap = h.snap()
    assert snap.writing is None
    assert snap.ready == 1, "geschrieben/kein Vorschlag sind nicht mehr bereit, der Fehler-Track schon"
    result = view.strip_view(snap)
    assert result.text.startswith("Auto-Cue: 1 Track bereit für Cues.")
    assert result.secondary.action == view.ACTION_UNDO
    h.fake.status_block.set()
    assert wait_until(h.idle)


def test_after_an_undo_the_strip_drops_the_undo_button_at_once(harness, monkeypatch):
    h = harness()
    h.fake.status_docs = [status_doc([], runs=RUNS)]
    h.fake.undo_doc = make_doc("zurueck", run=RUN_ID, files=[
        {"path": "a.mp3", "result": "cues_zurueck", "message": "", "kept": []},
        {"path": "b.mp3", "result": "von_dir_geaendert", "message": "", "kept": []},
    ], counts={"cues_zurueck": 1, "von_dir_geaendert": 1})
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert view.strip_view(h.snap()).secondary.action == view.ACTION_UNDO
    h.fake.status_block = threading.Event()
    h.service.undo_last()
    assert wait_until(lambda: h.fake.count("status") == 2)
    assert h.snap().undoing is None
    assert view.strip_view(h.snap()).secondary is None, "kein zweites Entfernen desselben Laufs"
    h.fake.status_block.set()
    assert wait_until(h.idle)


def test_a_failed_undo_keeps_the_undo_button(harness, monkeypatch):
    h = harness()
    h.fake.status_docs = [status_doc([], runs=RUNS)]
    h.fake.undo_doc = make_doc("zurueck", reason="fehler", exit_code=1, run=RUN_ID,
                               message="mindestens ein Track ist fehlgeschlagen", files=[
                                   {"path": "a.mp3", "result": "fehler", "message": "gesperrt", "kept": []}],
                               counts={"fehler": 1})
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.status_block = threading.Event()
    h.service.undo_last()
    assert wait_until(lambda: h.fake.count("status") == 2)
    assert h.snap().last_run["undoable"] == 2
    assert ("  a: nicht zurückgenommen – gesperrt", "alert") in h.logs
    h.fake.status_block.set()
    assert wait_until(h.idle)


READ_ONLY = "Datei ist schreibgeschützt oder in einem anderen Programm geöffnet – nichts geändert"


def test_autocues_write_error_is_english_in_the_english_log(harness, monkeypatch, tmp_path):
    """Review 29.11.2026: autocues Schreibfehler (cli.py _describe) stand im
    englischen Log deutsch da ("not written – Datei ist schreibgeschützt ...");
    ein unbekannter Text kommt mit "write failed (...)" davor."""
    monkeypatch.setattr(i18n, "_current_language", "en")
    paths, hist = _ready_history(tmp_path, 2)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit"), (paths[1], "bereit")])]
    h.fake.write_doc = make_doc("vorschlag", reason="fehler", exit_code=1, run=RUN_ID,
                                message="mindestens ein Track ist fehlgeschlagen",
                                files=[{"path": str(paths[0]), "status": "fehler", "message": READ_ONLY, "cues": []},
                                       {"path": str(paths[1]), "status": "fehler", "message": "Tags kaputt",
                                        "cues": []}])
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("write") == 1 and h.fake.count("status") == 2 and h.idle())
    assert ("  T0 - Track: not written – file is read-only or open in another program – nothing changed",
            "alert") in h.logs
    assert ("  T1 - Track: not written – write failed (Tags kaputt)", "alert") in h.logs


def test_autocues_undo_error_is_english_in_the_english_log(harness, monkeypatch):
    monkeypatch.setattr(i18n, "_current_language", "en")
    h = harness()
    h.fake.status_docs = [status_doc([], runs=RUNS)]
    h.fake.undo_doc = make_doc("zurueck", reason="fehler", exit_code=1, run=RUN_ID,
                               message="mindestens ein Track ist fehlgeschlagen", files=[
                                   {"path": "a.mp3", "result": "fehler", "message": "Fehler: " + READ_ONLY,
                                    "kept": []}],
                               counts={"fehler": 1})
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.status_block = threading.Event()
    h.service.undo_last()
    assert wait_until(lambda: h.fake.count("status") == 2)
    assert ("  a: not taken back – file is read-only or open in another program – nothing changed",
            "alert") in h.logs
    h.fake.status_block.set()
    assert wait_until(h.idle)


def test_is_writing_while_a_write_runs(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")])]
    h.fake.write_block = threading.Event()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert not h.service.is_writing() and not h.service.is_busy()
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1)
    assert h.service.is_writing() and h.service.is_busy()
    h.fake.write_block.set()
    assert wait_until(lambda: not h.service.is_writing() and h.idle())


# ---------------------------------------------------------------------------
# Entfernen, Korrekturen
# ---------------------------------------------------------------------------

RUNS = [{"run": RUN_ID, "finished_at": "2026-11-21T11:17:14+00:00", "origin": "musicautomate",
         "written": 2, "undoable": 2},
        {"run": "20261120-090000", "finished_at": "2026-11-20T09:00:00+00:00", "origin": "cli",
         "written": 7, "undoable": 7}]


def test_undo_is_refused_while_serato_runs_and_calls_the_bridge_when_closed(harness, monkeypatch, tmp_path):
    h = harness(probe=SERATO)
    h.fake.status_docs = [status_doc([], runs=RUNS)]
    h.fake.undo_doc = make_doc("zurueck", run=RUN_ID, files=[
        {"path": "a.mp3", "result": "cues_zurueck", "message": "", "kept": []},
        {"path": "b.mp3", "result": "von_dir_geaendert", "message": "", "kept": []},
    ], counts={"cues_zurueck": 1, "von_dir_geaendert": 1})
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.snap().last_run["run"] == RUN_ID
    h.service.undo_last()
    assert wait_until(lambda: "Serato läuft – zum Zurücknehmen der Auto-Cues erst Serato schließen." in h.texts())
    assert wait_until(h.idle)
    assert h.fake.count("undo") == 0
    assert h.snap().undoing is None

    h.probe.set([])
    h.service.undo_last()
    assert wait_until(lambda: h.fake.count("undo") == 1 and h.fake.count("status") == 2 and h.idle())
    assert h.fake.last("undo")["run_id"] == RUN_ID
    assert "1 Track: Auto-Cues zurückgenommen." in h.texts()
    assert "1 Track hast du in Serato schon geändert – bleibt so." in h.texts()


def test_new_corrections_are_logged_once_across_status_passes(harness, monkeypatch, tmp_path):
    corrections = {"tracks": 3, "by_status": {"korrigiert": 1}, "labels": 1, "new_corrections": [
        {"path": str(tmp_path / "Library" / "Techno" / "A - One.mp3"), "status": "korrigiert",
         "detected_at": "2026-11-21T10:00:00+00:00",
         "changes": {"moved": 2, "added": 1, "deleted": 0, "renamed": 0, "nudged": 0}},
        {"path": "b.mp3", "status": "zurueckgenommen", "detected_at": "2026-11-21T10:00:00+00:00",
         "changes": {}},
    ]}
    h = harness()
    h.fake.status_docs = [status_doc([], durchgang=corrections)]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    summary = "1 Track mit Auto-Cues hast du in Serato geändert."
    detail = "  A - One: von dir geändert (2 verschoben, 1 neu, 0 gelöscht)"
    assert h.texts().count(summary) == 1
    assert h.texts().count(detail) == 1
    assert view.strip_view(h.snap()).text.endswith(" · 1 Korrektur von dir gefunden")
    state = json.loads((h.work / "ui_state.json").read_text(encoding="utf-8"))
    assert len(state["seen_corrections"]) == 1

    # Neuer Dienst (App-Neustart): die gesehene Korrektur bleibt gesehen.
    again = harness()
    again.fake.status_docs = [status_doc([], durchgang=corrections)]
    again.start(monkeypatch)
    assert wait_until(lambda: again.snap().has_status and again.idle())
    assert summary not in again.texts()


# ---------------------------------------------------------------------------
# Lernen
# ---------------------------------------------------------------------------

def _learning(state="bereit", due=True, **extra):
    learning = {"state": state, "trusted_new": 120, "threshold": 100, "due": due, "pid": None, "last": None}
    learning.update(extra)
    return learning


def test_due_learning_with_auto_learn_launches_once(harness, monkeypatch):
    h = harness()
    h.fake.launch_pid = 4242
    h.fake.status_docs = [status_doc([], learning=_learning()),
                          status_doc([], learning=_learning("laeuft", due=False, pid=4242))]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("lernen") == 1 and h.idle())
    assert "Lernen gestartet – läuft im Hintergrund (ca. 1 Stunde)." in h.texts()
    assert h.snap().learning["state"] == "laeuft"
    assert h.service._learn_timer.isActive()
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    settle(0.1)
    assert h.fake.count("lernen") == 1, "nicht noch einmal, solange es laeuft"
    assert view.strip_view(h.snap()).text.endswith("Lernt gerade im Hintergrund (ca. 1 Stunde)")


def test_nothing_is_launched_when_learning_is_not_due(harness, monkeypatch):
    h = harness()
    h.fake.launch_pid = 4242
    h.fake.status_docs = [status_doc([], learning=_learning(due=False))]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    settle(0.1)
    assert h.fake.count("lernen") == 0


def test_with_auto_learn_off_the_strip_offers_learn_now(harness, monkeypatch):
    h = harness(cfg={"autocue_auto_learn": False})
    h.fake.launch_pid = 4242
    h.fake.status_docs = [status_doc([], learning=_learning())]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    settle(0.1)
    assert h.fake.count("lernen") == 0
    result = view.strip_view(h.snap())
    assert result.primary.action == view.ACTION_LEARN and result.primary.enabled
    h.service.start_learning()
    assert wait_until(lambda: h.fake.count("lernen") == 1)


def test_learning_not_available_is_silent(harness, monkeypatch):
    h = harness()
    h.fake.status_docs = [status_doc([], learning=_learning("laeuft", due=False))]
    h.service.LEARN_POLL_MS = 20
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("lernstand") >= 1 and h.fake.count("status") >= 2, 5)
    assert not any(level == "alert" for _text, level in h.logs)
    assert h.snap().error is None


def _status_passes(h, n):
    for _ in range(n):
        before = h.fake.count("status")
        h.service.request_status("export")
        assert wait_until(lambda: h.fake.count("status") == before + 1 and h.idle())


def test_a_declined_learning_launch_is_not_learning_and_backs_off(harness, monkeypatch, tmp_path):
    """autocue lehnt "lernen --auto" ab (z.B. GPU belegt): kein "Lernen
    gestartet", kein "lernt gerade", Setzen per Klick geht, und nicht bei
    jedem Status ein neuer Versuch (Review 11/2026: vorher galt jede PID als
    "lernt", nach 3 Status 4 Starts)."""
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    h.fake.launch_result = make_doc("lernen", reason="gpu_belegt", exit_code=0, message="GPU belegt")
    h.fake.status_docs = [status_doc([(paths[0], "bereit")], learning=_learning(trusted_new=130))]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("lernen") == 1 and h.idle())
    assert h.fake.last("lernen")["work_dir"] == str(h.work)
    assert "Lernen gestartet – läuft im Hintergrund (ca. 1 Stunde)." not in h.texts()
    assert h.snap().learning["state"] == "bereit"
    assert not h.service._learn_timer.isActive()
    assert "Lernt gerade" not in view.strip_view(h.snap()).text
    _status_passes(h, 3)
    assert h.fake.count("lernen") == 1, "zurueckhalten statt bei jedem Status neu starten"
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.idle())
    assert "Auto-Cue lernt gerade – Cues werden erst danach gesetzt." not in h.texts()
    assert not any(level == "alert" for _text, level in h.logs)
    # Nach LEARN_RETRY_S versucht der Dienst es wieder.
    h.clock_now[0] += h.service.LEARN_RETRY_S + 1
    _status_passes(h, 1)
    assert wait_until(lambda: h.fake.count("lernen") == 2 and h.idle())


def test_a_started_learning_that_status_still_reports_as_due_is_not_relaunched(harness, monkeypatch):
    h = harness()
    h.fake.launch_pid = 4242
    h.fake.status_docs = [status_doc([], learning=_learning())]   # autocue meldet weiter "bereit, faellig"
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("lernen") == 1 and h.idle())
    assert "Lernen gestartet – läuft im Hintergrund (ca. 1 Stunde)." in h.texts()
    _status_passes(h, 3)
    assert h.fake.count("lernen") == 1


@pytest.mark.parametrize("reason, line", [
    ("nicht_faellig", "Lernen ist noch nicht fällig – zu wenige neue Beispiele."),
    ("gpu_belegt", "Lernen später – die Grafikkarte ist gerade belegt."),
    ("serato_laeuft", "Serato läuft – zum Lernen erst Serato schließen."),
    ("laeuft_schon", "autocue lernt schon im Hintergrund."),
])
def test_learn_now_click_reports_why_autocue_declined(harness, monkeypatch, reason, line):
    h = harness(cfg={"autocue_auto_learn": False})
    h.fake.launch_result = make_doc("lernen", reason=reason, exit_code=0)
    h.fake.status_docs = [status_doc([], learning=_learning())]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.start_learning()
    assert wait_until(lambda: h.fake.count("lernen") == 1 and h.idle())
    assert line in h.texts()
    assert "Lernen gestartet – läuft im Hintergrund (ca. 1 Stunde)." not in h.texts()
    assert (h.snap().learning["state"] == "laeuft") is (reason == "laeuft_schon")
    assert not any(level == "alert" for _text, level in h.logs)


# ---------------------------------------------------------------------------
# Fehler, nicht verfuegbar, Stop
# ---------------------------------------------------------------------------

def test_a_bridge_error_sets_the_snapshot_error_logs_an_alert_and_the_next_trigger_retries(harness, monkeypatch):
    h = harness()
    h.fake.status_docs = [None, status_doc([])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().error is not None and h.idle())
    assert h.snap().error == "kaputt"
    assert ("Auto-Cue-Fehler: kaputt", "alert") in h.logs
    result = view.strip_view(h.snap())
    assert result.text == "Auto-Cue: Fehler – Details im Log."
    assert result.primary.action == view.ACTION_RETRY
    h.service.retry()
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert h.snap().error is None
    assert view.strip_view(h.snap()).text == "Auto-Cue: nichts zu tun."


def test_an_exception_in_the_bridge_is_an_error_too(harness, monkeypatch):
    h = harness()
    h.fake.raise_on.add("status")
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().error is not None and h.idle())
    assert ("Auto-Cue-Fehler: Fake-Bruecke kaputt", "alert") in h.logs


def test_not_available_is_logged_once_per_session(harness, monkeypatch):
    h = harness()
    gone = bridge.BridgeResult(False, bridge.NICHT_VERFUEGBAR, 2, None, command="status", returncode=2,
                               error="autocue kennt den Befehl status (noch) nicht")
    h.fake.status_docs = [gone]
    h.start(monkeypatch)
    # Erst mit --mit-ledger, dann (Rueckfall fuer ein aelteres autocue) ohne —
    # beide Male Exit 2 ohne Dokument: autocue kennt status gar nicht.
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert [info["with_ledger"] for name, info in h.fake.calls if name == "status"] == [True, False]
    line = "Auto-Cue nicht verfügbar: autocue-Version passt nicht – autocue aktualisieren"
    assert h.texts().count(line) == 1
    assert view.strip_view(h.snap()).text == line
    assert not h.service._serato_timer.isActive(), "Waechter aus, solange autocue nicht verfuegbar ist"
    h.service.retry()
    assert wait_until(lambda: h.fake.count("status") == 3 and h.idle())
    assert h.fake.last("status")["with_ledger"] is False, "der Rueckfall gilt fuer die ganze Sitzung"
    assert h.texts().count(line) == 1
    assert not any(level == "alert" for _text, level in h.logs)
    assert not any(x.startswith("autocue ist älter") for x in h.texts()), "nicht verfügbar sagt schon alles"


def test_stop_cancels_a_running_write_within_the_grace(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 2)
    unlocks = []
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: unlocks.append(list(p)))
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.fake.write_block = threading.Event()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.service.is_writing())
    job = h.service._job
    t0 = time.monotonic()
    h.service.stop()
    assert time.monotonic() - t0 < 5, "graceful: die Bruecke haelt per Stoppdatei an"
    assert h.fake.cancel_seen.is_set(), "der Abbruch erreicht die Bruecke (cancel_check)"
    assert not job.isRunning()
    assert unlocks == [[str(p) for p in paths]], "die Vorhoer-Sperren sind wieder frei"
    assert not any(tm.isActive() for tm in (h.service._serato_timer, h.service._grace_timer,
                                            h.service._learn_timer, h.service._defer_timer))
    # Nach stop() startet nichts mehr.
    calls = len(h.fake.calls)
    h.service.request_status("export")
    h.service.write_now()
    h.service.retry()
    settle(0.1)
    assert len(h.fake.calls) == calls


def test_stop_never_kills_the_detached_learning_process(harness, monkeypatch):
    kills = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: kills.append(pid))
    monkeypatch.setattr(bridge, "kill_tree", lambda proc, *a, **k: kills.append(getattr(proc, "pid", proc)))
    h = harness()
    h.fake.launch_pid = 4242
    h.fake.status_docs = [status_doc([], learning=_learning()),
                          status_doc([], learning=_learning("laeuft", due=False, pid=4242))]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("lernen") == 1 and h.idle())
    h.fake.status_block = threading.Event()   # der naechste Status haengt, bis abgebrochen wird
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 2 and h.service._job is not None)
    job = h.service._job
    h.service.stop()
    assert h.fake.cancel_seen.is_set()
    assert not job.isRunning()
    assert kills == [], "der Lernprozess laeuft abgekoppelt weiter"


def test_stop_still_logs_the_result_of_the_interrupted_write(harness, monkeypatch, tmp_path):
    """Fenster zu waehrend eines Setz-Laufs: autocue haelt an der Stoppdatei
    an, sein Dokument nennt die geschriebenen Tracks — die stehen trotzdem im
    Log (das Signal wird nach stop() nicht mehr zugestellt; Review 11/2026)."""
    paths, hist = _ready_history(tmp_path, 4)
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.fake.write_block = threading.Event()
    h.fake.cancel_doc = make_doc(
        "vorschlag", reason="stopdatei", exit_code=1, run=RUN_ID, writing=True, origin="musicautomate",
        message="angehalten (Stoppdatei)", undo={"run": RUN_ID, "command": "autocue.cmd zurueck --lauf " + RUN_ID},
        files=[{"path": str(paths[0]), "status": "geschrieben", "message": "", "cues": [{"slot": 1}, {"slot": 2}]},
               {"path": str(paths[1]), "status": "geschrieben", "message": "", "cues": [{"slot": 1}]},
               {"path": str(paths[2]), "status": "nicht_geschrieben", "message": "angehalten", "cues": []},
               {"path": str(paths[3]), "status": "nicht_geschrieben", "message": "angehalten", "cues": []}])
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.service.is_writing())
    h.service.stop()
    texts = h.texts()
    assert "2 Tracks haben Cues bekommen." in texts
    assert "  T0 - Track: 2 Cues gesetzt" in texts and "  T1 - Track: 1 Cue gesetzt" in texts
    # Aus dem Status gebaut, nicht autocues deutsches "angehalten" (i18n 29.11.2026).
    assert "  T2 - Track: nicht geschrieben – der Lauf endete vorher" in texts
    assert not any("angehalten" in text for text in texts if "T2" in text or "T3" in text)
    assert not any(level == "alert" for _text, level in h.logs), "ein Abbruch ist kein Fehler"
    settle(0.1)                                   # das spaet zugestellte Signal zaehlt nicht doppelt
    assert h.texts().count("2 Tracks haben Cues bekommen.") == 1


# ---- stop(): nie haengen, autocue nie verwaist zuruecklassen (Review 11/2026).
# In einem Kindprozess: ein Fehler hier waere ein Haenger oder Absturz der
# ganzen Suite. Kein echtes autocue — Fake-Bruecke bzw. tests/fake_autocue.

_STOP_PRELUDE = textwrap.dedent("""
    import json, os, sys, threading, time
    sys.path.insert(0, {repo!r})
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ.pop("MUSICAUTOMATE_NO_AUTOCUE", None)
    os.environ["APPDATA"] = {appdata!r}
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication([])
    from musicautomate.core import autocue_bridge as bridge
    from musicautomate.gui.widgets import preview_player, workers
    from musicautomate.gui.widgets.autocue_service import AutoCueService
    preview_player.claim_files = lambda *a, **k: None
    preview_player.unlock_paths = lambda *a, **k: None

    def wait_until(pred, timeout_s=30.0):
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            app.processEvents()
            if pred():
                return True
            time.sleep(0.01)
        return bool(pred())

    def doc(command, **fields):
        out = {{"schema": bridge.SCHEMA, "format": "autocue-%s/1" % command, "reason": "ok", "exit": 0,
               "model": {{"available": True}}, "serato": {{"running": False, "processes": []}},
               "files": [], "learning": {{"state": "nicht_verfuegbar"}}}}
        out.update(fields)
        return out

    class History:
        def __init__(self, paths):
            self.paths = paths
        def pending_entries(self, library_dir, **kw):
            from musicautomate.core.export_history import ExportEntry
            return [ExportEntry(ts="2026-11-21T09:00:00", filename=os.path.basename(p), dst=p, genre="Techno",
                                ext=".mp3", overwritten=False, source="export") for p in self.paths], []
""")


def _run_stop_scenario(tmp_path, body, timeout_s=120):
    script = _STOP_PRELUDE.format(repo=str(PROJECT_ROOT), appdata=str(tmp_path / "appdata")) \
        + textwrap.dedent(body)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout_s, cwd=str(tmp_path), env=env,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        pytest.fail(f"stop() haengt (Kindprozess nach {timeout_s} s abgebrochen)")
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, f"kein Ergebnis (Exit {proc.returncode}):\n{proc.stderr[-3000:]}"
    return json.loads(lines[-1]), proc


def test_stop_does_not_hang_when_a_serato_probe_outlasts_its_wait(tmp_path):
    """Die Pruefung braucht laenger als PROBE_STOP_WAIT_MS (tasklist-Rueckfall):
    terminate() sendet finished synchron — der Slot darf dann nicht wait()en,
    sonst haengt stop() fuer immer."""
    result, proc = _run_stop_scenario(tmp_path, """
        class Bridge:
            MAX_AUTO_TRACKS = 80
            def is_autocue_host(self, host=None): return True
            def status(self, cfg, entries, **kw):
                return bridge.BridgeResult(True, "ok", 0, doc("status"))
        def slow_probe():
            time.sleep(5)
            return []
        cfg = {"autocue_enabled": True, "autocue_dir": "x", "library_dir": "y"}
        svc = AutoCueService(bridge=Bridge(), serato_probe=slow_probe, config=lambda: cfg,
                             history=History([]), work_dir=os.path.join(os.getcwd(), "work"))
        svc.PROBE_STOP_WAIT_MS = 100
        svc.start()
        assert wait_until(lambda: svc._job is None and svc._probe_worker is not None
                          and svc._probe_worker.isRunning() and svc.snapshot().has_status)
        t0 = time.monotonic()
        svc.stop()
        print(json.dumps({"elapsed": time.monotonic() - t0}), flush=True)
    """, timeout_s=60)
    assert result["elapsed"] < 5


def test_stop_does_not_hang_when_the_job_must_be_terminated(tmp_path):
    """Letztes Mittel: der Auftrag endet auch nach graceful_wait_ms nicht —
    terminate() darf stop() nicht festhalten (finished synchron, Slot ohne
    wait())."""
    result, proc = _run_stop_scenario(tmp_path, """
        for name in ("KILL_TIMEOUT_S", "KILL_WAIT_S", "EOF_GRACE_S", "KILL_GIVE_UP_S"):
            setattr(bridge, name, 0)
        workers.AutoCueWorker.STOP_GRACE_S = 0
        workers.AutoCueWorker.graceful_wait_ms = 300
        track = os.path.join(os.getcwd(), "A.mp3")
        class Bridge:
            MAX_AUTO_TRACKS = 80
            def is_autocue_host(self, host=None): return True
            def status(self, cfg, entries, **kw):
                return bridge.BridgeResult(True, "ok", 0, doc("status", files=[
                    {"path": track, "state": "bereit"}], counts={"bereit": 1}))
            def write(self, cfg, paths, **kw):
                time.sleep(30)  # haengt und ignoriert den Abbruch
                return bridge.BridgeResult(True, "ok", 0, doc("vorschlag"))
        cfg = {"autocue_enabled": True, "autocue_dir": "x", "library_dir": "y"}
        svc = AutoCueService(bridge=Bridge(), serato_probe=lambda: [], config=lambda: cfg,
                             history=History([track]), work_dir=os.path.join(os.getcwd(), "work"))
        svc.start()
        assert wait_until(lambda: svc.snapshot().has_status and svc._job is None and svc._probe_worker is None)
        svc.write_now()
        assert wait_until(lambda: svc.is_writing())
        time.sleep(0.3)
        t0 = time.monotonic()
        svc.stop()
        print(json.dumps({"elapsed": time.monotonic() - t0}), flush=True)
    """, timeout_s=60)
    assert result["elapsed"] < 10


@pytest.mark.skipif(sys.platform != "win32", reason="Prozess-Flags der Bruecke nur unter Windows getestet")
def test_stop_lets_the_bridge_kill_a_stuck_autocue_before_any_terminate(tmp_path):
    """Echte Bruecke + Fake-autocue, das die Stoppdatei ignoriert: stop()
    wartet, bis die Bruecke den Prozessbaum selbst beendet hat — kein
    terminate(), kein verwaister autocue-Prozess, keine liegengebliebenen
    Arbeitsdateien (Review 11/2026: vorher kam terminate() dem kill_tree
    zuvor; der Leser-Thread stuerzte danach in queue.put ab)."""
    lib = tmp_path / "Library" / "Techno"
    lib.mkdir(parents=True)
    tracks = [str(lib / f"T{i}.mp3") for i in range(3)]
    for p in tracks:
        Path(p).write_bytes(b"")
    result, proc = _run_stop_scenario(tmp_path, f"""
        import subprocess
        os.environ["COMPUTERNAME"] = "STUDIOPC"
        for name in list(os.environ):
            if name.startswith("FAKE_AUTOCUE_"):
                del os.environ[name]
        os.environ["FAKE_AUTOCUE_OLD"] = "1"          # STUDIOPC startet das alte autocue (wie bisher)
        os.environ["FAKE_AUTOCUE_IGNORE_STOP"] = "1"
        os.environ["FAKE_AUTOCUE_SLEEP_S"] = "0"      # der Status vorher: sofort
        os.environ["FAKE_AUTOCUE_STATE_DIR"] = os.path.join(os.getcwd(), "fake_state")
        os.environ["FAKE_AUTOCUE_LIBRARY"] = {str(tmp_path / "Library")!r}
        workers.AutoCueWorker.STOP_GRACE_S = 1
        procs = []
        _Real = subprocess.Popen
        class Recording(_Real):
            def __init__(self, args, *a, **k):
                super().__init__(args, *a, **k)
                if "autocue" in list(args):
                    procs.append(self)
        subprocess.Popen = Recording
        tracks = {tracks!r}
        work = os.path.join(os.getcwd(), "work")
        cfg = {{"autocue_enabled": True, "autocue_dir": {str(FAKE_DIR)!r}, "library_dir": {str(tmp_path / "Library")!r},
               "autocue_auto_write": False}}
        svc = AutoCueService(serato_probe=lambda: [], config=lambda: cfg, history=History(tracks), work_dir=work)
        svc.start()
        assert wait_until(lambda: svc.snapshot().has_status and svc._job is None), svc.snapshot()
        os.environ["FAKE_AUTOCUE_SLEEP_S"] = "60"     # der Setz-Lauf: haengt im ersten Track
        svc.write_now()
        assert wait_until(lambda: (svc.snapshot().writing or (0, 0))[0] >= 1), "kein Fortschritt"
        job = svc._job
        terminated = []
        job.terminate = lambda: terminated.append(True)
        t0 = time.monotonic()
        svc.stop()
        elapsed = time.monotonic() - t0
        print(json.dumps({{
            "elapsed": elapsed, "terminated": terminated, "running": job.isRunning(),
            "alive": [p.poll() is None for p in procs], "n": len(procs),
            "work": sorted(n for n in os.listdir(work) if n.startswith("ac-")),
        }}), flush=True)
    """, timeout_s=180)
    assert result["terminated"] == [], "terminate() kam dem kill_tree der Bruecke zuvor"
    assert result["running"] is False
    assert result["n"] >= 2 and not any(result["alive"]), "kein verwaister autocue-Prozess"
    assert result["work"] == []
    # Erst die Gnadenfrist (STOP_GRACE_S = 1 s), dann kill_tree der Bruecke.
    assert 0.9 <= result["elapsed"] < 30


def test_history_backfill_line_from_the_worker_reaches_the_log(harness, monkeypatch):
    class History:
        def __init__(self):
            self.threads = []

        def pending_entries(self, library_dir, *, log=None, **kw):
            self.threads.append(threading.current_thread() is threading.main_thread())
            log(i18n.t("Exportliste aus dem Log übernommen: {n} Tracks.").format(n=3))
            return [], []

    h = harness()
    history = History()
    h.service._history = history
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert "Exportliste aus dem Log übernommen: 3 Tracks." in h.texts()
    assert history.threads == [False], "die Exportliste wird im Worker gelesen, nicht im GUI-Thread"


def test_switching_off_while_a_status_runs_hides_and_drops_the_result(harness, monkeypatch):
    h = harness()
    h.fake.status_block = threading.Event()
    h.fake.status_docs = [status_doc([("a.mp3", "bereit"), ("b.mp3", "bereit")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("status") == 1)
    h.cfg["autocue_enabled"] = False
    h.service.request_status("seite")            # der naechste Trigger liest die Einstellung
    assert view.strip_view(h.snap()).visible is False
    h.fake.status_block.set()
    assert wait_until(h.idle)
    settle(0.05)
    assert view.strip_view(h.snap()).visible is False
    assert not h.service._serato_timer.isActive()


def test_a_crashing_write_releases_the_player_claims(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 1)
    unlocks = []
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: unlocks.append(list(p)))
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")])]

    def boom(*a, **k):
        raise RuntimeError("Fake: vorschlag kaputt")

    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.write = boom
    h.service.write_now()
    assert wait_until(lambda: h.snap().error is not None and h.idle())
    assert unlocks == [[str(paths[0])]]
    assert h.snap().writing is None
    assert ("Auto-Cue-Fehler: Fake: vorschlag kaputt", "alert") in h.logs


# ---------------------------------------------------------------------------
# Modul Auto-Cue: Zeilen, Rueckfall, Auswahl, Laeufe, Stop, Hinweiszeile
# ---------------------------------------------------------------------------

OLD_AUTOCUE = ("autocue ist älter als MusicAutomate – das Modul Auto-Cue zeigt nur die exportierten Tracks "
               "(autocue aktualisieren).")
NOT_READY_SELECTION = "Keiner der ausgewählten Tracks ist bereit für Cues."
NOTHING_TO_UNDO = "Dieser Lauf hat nichts mehr zum Zurücknehmen."
STOPPING = "Auto-Cue hält nach dem aktuellen Track an …"
STOPPED = "Auto-Cue angehalten."


def _rows_log(h):
    got = []
    h.service.rows_changed.connect(got.append)
    return got


def test_status_runs_with_the_ledger_and_rows_merge_exports_and_ledger(harness, monkeypatch, tmp_path):
    a, b, ledger_only = library(tmp_path, "A - One.mp3", "B - Two.mp3", "L - Ledger.mp3")
    flac = library(tmp_path, "F - Three.flac")[0]
    h = harness(history_entries=([entry(a), entry(b)], [entry(flac)]))
    emitted = _rows_log(h)
    h.fake.status_docs = [status_doc([
        (a, "bereit", {"source": "liste"}),
        (b, "wartet_auf_serato", {"source": "liste"}),
        (ledger_only, "hat_cues", {"source": "ledger", "cues": 5, "provenance": "tool", "tool": tool()}),
    ])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    call = h.fake.last("status")
    assert call["with_ledger"] is True and call["durchgang"] is True
    assert [e["path"] for e in call["entries"]] == [str(a), str(b)], "autocue bekommt nur die MP3s"
    assert len(emitted) == 1 and emitted[0] == h.service.rows()
    rows = {row.path: row for row in h.service.rows()}
    assert set(rows) == {str(a), str(b), str(ledger_only), str(flac)}
    assert rows[str(a)].state == "bereit" and rows[str(a)].source == autocue_rows.SOURCE_EXPORT
    assert rows[str(a)].genre == "Techno" and rows[str(a)].exported_at == "2026-11-21T09:00:00"
    assert rows[str(ledger_only)].source == autocue_rows.SOURCE_LEDGER
    assert (rows[str(ledger_only)].provenance, rows[str(ledger_only)].tool_run) == ("tool", RUN_ID)
    assert rows[str(flac)].state == "kein_mp3"
    assert list(h.service.rows()) == sorted(h.service.rows(), key=autocue_rows.natural_key), \
        "der Dienst liefert die Zeilen in der natuerlichen Reihenfolge"
    # Dasselbe Dokument noch einmal: keine neue Meldung.
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    settle(0.05)
    assert len(emitted) == 1
    # Ein anderes Dokument: neue Zeilen.
    h.fake.status_docs = [status_doc([(a, "hat_cues", {"source": "liste", "cues": 5, "provenance": "tool"}),
                                      (b, "bereit", {"source": "liste"})])]
    h.service.request_status("export")
    assert wait_until(lambda: len(emitted) == 2 and h.idle())
    assert {row.path: row.state for row in emitted[-1]}[str(b)] == "bereit"


def test_an_older_autocue_falls_back_once_without_the_ledger_option(harness, monkeypatch, tmp_path):
    a, b = library(tmp_path, "A - One.mp3", "B - Two.mp3")
    h = harness(history_entries=([entry(a), entry(b)], []))
    h.fake.old_status = True
    h.fake.status_docs = [status_doc([(a, "bereit"), (b, "wartet_auf_serato")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert [info["with_ledger"] for name, info in h.fake.calls if name == "status"] == [True, False]
    assert h.texts().count(OLD_AUTOCUE) == 1
    snap = h.snap()
    assert (snap.available, snap.error, snap.ready, snap.waiting) == (True, None, 1, 1)
    assert "nicht verfügbar" not in view.strip_view(snap).text
    assert [row.source for row in h.service.rows()] == [autocue_rows.SOURCE_EXPORT] * 2
    assert h.service._ledger_supported is False
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 3 and h.idle())
    assert h.fake.last("status")["with_ledger"] is False
    assert h.texts().count(OLD_AUTOCUE) == 1, "einmal pro Sitzung"
    assert not any(level == "alert" for _text, level in h.logs)


def test_write_now_with_a_selection_writes_only_the_selected_ready_tracks(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 3)
    waiting = library(tmp_path, "W - Wartet.mp3")[0]
    h = harness(history_entries=(hist[0] + [entry(waiting)], []))
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths] + [(waiting, "wartet_auf_serato")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    # Die Auswahl darf anders geschrieben sein (Schraegstriche) und Nicht-Bereite enthalten.
    h.service.write_now([str(paths[1]).replace("\\", "/"), str(waiting)])
    assert wait_until(lambda: h.fake.count("write") == 1 and h.idle())
    assert h.fake.last("write")["paths"] == [str(paths[1])]
    assert h.fake.last("write")["max_tracks"] is None
    # Keiner der ausgewaehlten bereit: eine Logzeile, kein Lauf.
    h.service.write_now([str(waiting)])
    assert wait_until(lambda: NOT_READY_SELECTION in h.texts() and h.idle())
    settle(0.05)
    assert h.fake.count("write") == 1
    # Ohne Auswahl wie bisher: alles Bereite.
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 2 and h.idle())
    assert h.fake.last("write")["paths"] == [str(p) for p in paths]


def test_a_click_also_writes_ready_tracks_that_are_only_in_the_ledger(harness, monkeypatch, tmp_path):
    exported, = library(tmp_path, "A - One.mp3")
    ledger_only, = library(tmp_path, "L - Ledger.mp3")
    h = harness(history_entries=([entry(exported)], []))
    h.fake.status_docs = [status_doc([(exported, "bereit", {"source": "liste"}),
                                      (ledger_only, "bereit", {"source": "ledger"})])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.idle())
    assert h.fake.last("write")["paths"] == [str(exported), str(ledger_only)]


def test_auto_mode_ignores_ready_tracks_that_are_only_in_the_ledger(harness, monkeypatch, tmp_path):
    exported, = library(tmp_path, "A - One.mp3")
    ledger_only, = library(tmp_path, "L - Ledger.mp3")
    h = harness(cfg={"autocue_auto_write": True}, history_entries=([entry(exported)], []))
    h.fake.status_docs = [
        status_doc([(exported, "bereit", {"source": "liste"}), (ledger_only, "bereit", {"source": "ledger"})]),
        status_doc([(exported, "hat_cues", {"source": "liste", "cues": 5, "provenance": "tool"}),
                    (ledger_only, "bereit", {"source": "ledger"})]),
    ]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("write") == 1 and h.fake.count("status") == 2 and h.idle())
    assert h.fake.last("write")["paths"] == [str(exported)], "automatisch nur exportierte Tracks"
    assert h.fake.last("write")["max_tracks"] == 80
    settle(0.2)
    assert h.fake.count("write") == 1
    # Uebrig ist nur der Ledger-Track: das Modul bietet den Klick an.
    result = view.strip_view(h.snap())
    assert result.text == "Auto-Cue: 1 Track bereit für Cues."
    assert result.primary.action == view.ACTION_WRITE and result.primary.enabled
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 2 and h.idle())
    assert h.fake.last("write")["paths"] == [str(ledger_only)]


OLD_RUN = "20261120-090000"


def test_undo_run_takes_back_an_older_run_and_claims_its_tool_tracks(harness, monkeypatch, tmp_path):
    claims = []
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: claims.append(list(p)))
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    old_a, old_b, new = library(tmp_path, "O1.mp3", "O2.mp3", "N.mp3")
    runs = RUNS + [{"run": "20261119-080000", "finished_at": "2026-11-19T08:00:00+00:00", "origin": "backfill",
                    "written": 3, "undoable": 0}]
    h = harness()
    h.fake.status_docs = [status_doc([
        (new, "hat_cues", {"source": "ledger", "provenance": "tool", "tool": tool(RUN_ID, origin="musicautomate")}),
        (old_a, "hat_cues", {"source": "ledger", "provenance": "tool", "tool": tool(OLD_RUN)}),
        (old_b, "hat_cues", {"source": "ledger", "provenance": "tool", "tool": tool(OLD_RUN)}),
    ], runs=runs)]
    h.fake.undo_doc = make_doc("zurueck", run=OLD_RUN, files=[
        {"path": str(old_a), "result": "cues_zurueck", "message": "", "kept": []},
        {"path": str(old_b), "result": "cues_zurueck", "message": "", "kept": []},
    ], counts={"cues_zurueck": 2})
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert [r["run"] for r in h.snap().runs] == [RUN_ID, OLD_RUN, "20261119-080000"]
    # Unbekannt bzw. nichts mehr zurueckzunehmen: abgelehnt, mit einer Logzeile.
    h.service.undo_run("20991231-000000")
    h.service.undo_run("20261119-080000")
    settle(0.05)
    assert h.fake.count("undo") == 0
    assert h.texts().count(NOTHING_TO_UNDO) == 2
    h.fake.status_block = threading.Event()      # der Status danach haengt: Zwischenstand ansehen
    h.service.undo_run(OLD_RUN)
    assert wait_until(lambda: h.fake.count("undo") == 1 and h.fake.count("status") == 2)
    assert h.fake.last("undo")["run_id"] == OLD_RUN
    assert claims == [[str(old_a), str(old_b)]], "nur die Tracks dieses Laufs (aus dem Ledger)"
    assert "2 Tracks: Auto-Cues zurückgenommen." in h.texts()
    runs_now = {r["run"]: r["undoable"] for r in h.snap().runs}
    assert runs_now == {RUN_ID: 2, OLD_RUN: 0, "20261119-080000": 0}
    assert h.snap().last_run["undoable"] == 2, "der MusicAutomate-Lauf bleibt zuruecknehmbar"
    h.service.undo_run(OLD_RUN)                  # bis der Status kommt: kein zweites Mal
    assert h.texts().count(NOTHING_TO_UNDO) == 3
    h.fake.status_block.set()
    assert wait_until(h.idle)
    assert h.fake.count("undo") == 1


def _undone(h):
    with h.fake._lock:
        return [info["run_id"] for name, info in h.fake.calls if name == "undo"]


def test_two_take_backs_chosen_behind_a_running_status_both_run_in_click_order(harness, monkeypatch, tmp_path):
    """Review 29.11.2026: undo_run hielt nur EINEN Wunsch — eine zweite, in
    der Rueckfrage ebenfalls bestaetigte Wahl hinter einem laufenden Status
    ersetzte die erste still. Jetzt: beide, in Klick-Reihenfolge; derselbe
    Lauf zweimal zaehlt einmal."""
    h = harness()
    h.fake.status_docs = [status_doc([], runs=RUNS)]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.status_block = threading.Event()
    h.service.retry()
    assert wait_until(lambda: h.fake.count("status") == 2)
    h.service.undo_run(OLD_RUN)
    h.service.undo_run(RUN_ID)
    h.service.undo_run(OLD_RUN)
    settle(0.05)
    assert h.fake.count("undo") == 0
    h.fake.status_block.set()
    assert wait_until(lambda: h.fake.count("undo") == 2 and h.idle())
    assert _undone(h) == [OLD_RUN, RUN_ID]
    assert NOTHING_TO_UNDO not in h.texts()


def test_two_take_backs_chosen_during_an_export_both_run_after_it(harness, monkeypatch, tmp_path):
    """Wie oben, die erste Wahl wartet auf einen Export ("Auto-Cue wartet,
    bis der Export fertig ist." ist das einzige Echo) — wer daraufhin einen
    zweiten Lauf waehlt, verliert den ersten nicht."""
    h = harness()
    h.service.EXPORT_RECHECK_MS = 20
    busy = [False]
    h.service.set_export_busy_probe(lambda: busy[0])
    h.fake.status_docs = [status_doc([], runs=RUNS)]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    busy[0] = True
    h.service.undo_run(RUN_ID)
    assert wait_until(lambda: "Auto-Cue wartet, bis der Export fertig ist." in h.texts())
    h.service.undo_run(OLD_RUN)
    settle(0.1)
    assert h.fake.count("undo") == 0
    busy[0] = False
    assert wait_until(lambda: h.fake.count("undo") == 2 and h.idle())
    assert _undone(h) == [RUN_ID, OLD_RUN]


def test_cancel_job_drops_queued_take_backs(harness, monkeypatch, tmp_path):
    h = harness()
    h.fake.status_docs = [status_doc([], runs=RUNS)]
    h.fake.undo_block = threading.Event()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.undo_run(RUN_ID)
    assert wait_until(lambda: h.fake.count("undo") == 1 and h.snap().undoing is not None)
    h.service.undo_run(OLD_RUN)          # wartet hinter dem laufenden Zuruecknehmen
    h.service.cancel_job()               # Stop: auch die wartende Wahl verfaellt
    assert wait_until(lambda: h.fake.cancel_seen.is_set())
    assert wait_until(h.idle)
    settle(0.1)
    assert _undone(h) == [RUN_ID]


def test_a_write_puts_its_run_first_until_the_next_status(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")], runs=[RUNS[1]])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.status_block = threading.Event()
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("status") == 2)
    runs = h.snap().runs
    assert [r["run"] for r in runs] == [RUN_ID, OLD_RUN]
    assert (runs[0]["origin"], runs[0]["written"], runs[0]["undoable"]) == ("musicautomate", 1, 1)
    assert autocue_rows.default_run(runs) == RUN_ID
    h.fake.status_block.set()
    assert wait_until(h.idle)


def test_cancel_job_stops_a_running_auto_write_and_it_does_not_restart(harness, monkeypatch, tmp_path):
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    paths, hist = _ready_history(tmp_path, 3)
    h = harness(cfg={"autocue_auto_write": True}, history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.fake.write_block = threading.Event()
    h.fake.cancel_doc = make_doc(
        "vorschlag", reason="stopdatei", exit_code=1, run=RUN_ID, writing=True, origin="musicautomate",
        message="angehalten (Stoppdatei)", undo={"run": RUN_ID, "command": "autocue.cmd zurueck --lauf " + RUN_ID},
        files=[{"path": str(paths[0]), "status": "geschrieben", "message": "", "cues": [{"slot": 1}]},
               {"path": str(paths[1]), "status": "nicht_geschrieben", "message": "angehalten", "cues": []},
               {"path": str(paths[2]), "status": "nicht_geschrieben", "message": "angehalten", "cues": []}])
    h.service.cancel_job()                       # nichts laeuft: nichts geschieht
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("write") == 1 and h.service.is_writing())
    assert STOPPING not in h.texts()
    h.service.cancel_job()
    h.service.cancel_job()                       # doppelt gedrueckt: eine Zeile
    assert h.fake.cancel_seen.wait(3), "der Abbruch erreicht die Bruecke (cancel_check)"
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    texts = h.texts()
    assert texts.count(STOPPING) == 1 and texts.count(STOPPED) == 1
    assert texts.index(STOPPING) < texts.index("1 Track hat Cues bekommen.") < texts.index(STOPPED)
    assert not any(level == "alert" for _text, level in h.logs), "angehalten ist kein Fehler"
    assert h.snap().writing is None and h.snap().error is None
    settle(0.3)
    assert h.fake.count("write") == 1, "ein angehaltener Auto-Lauf startet nicht gleich wieder"
    # Per Klick geht es weiter.
    h.fake.write_block = None
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 2 and h.idle())


def test_cancel_job_during_the_serato_check_before_autocue_starts(harness, monkeypatch, tmp_path):
    """Stop, waehrend der Worker Serato prueft: autocue startet gar nicht —
    keine Serato-Meldung, nur "angehalten"."""
    paths, hist = _ready_history(tmp_path, 1)
    gate = threading.Event()
    probe = SeratoProbe([])
    h = harness(history_entries=hist, probe=probe)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())

    def slow_probe():
        gate.wait(3)
        return []

    h.service._probe_fn = slow_probe
    h.service.write_now()
    assert wait_until(h.service.is_writing)
    h.service.cancel_job()
    gate.set()
    assert wait_until(lambda: STOPPED in h.texts() and h.idle())
    assert h.fake.count("write") == 0
    assert not any("Serato" in text for text in h.texts())
    assert h.snap().writing is None and h.snap().serato_running is False


def test_track_progress_is_relayed_during_a_write_and_an_undo(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 2)
    h = harness(history_entries=hist)
    progress = []
    h.service.track_progress.connect(lambda path, status: progress.append((path, status)))
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths], runs=RUNS)]
    h.fake.undo_doc = make_doc("zurueck", run=RUN_ID, files=[
        {"path": str(paths[0]), "result": "cues_zurueck", "message": "", "kept": []},
        {"path": str(paths[1]), "result": "von_dir_geaendert", "message": "", "kept": []}])
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert progress == [], "status meldet keine Track-Ereignisse"
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.idle())
    assert progress == [(str(paths[0]), "geschrieben"), (str(paths[1]), "geschrieben")]
    del progress[:]
    h.service.undo_run(RUN_ID)
    assert wait_until(lambda: h.fake.count("undo") == 1 and h.idle())
    assert progress == [(str(paths[0]), "cues_zurueck"), (str(paths[1]), "von_dir_geaendert")]


def test_note_export_logs_one_pointer_line_after_the_next_status(harness, monkeypatch, tmp_path):
    a, b, c = library(tmp_path, "A - One.mp3", "B - Two.mp3", "C - Three.mp3")
    h = harness(history_entries=([entry(a), entry(b), entry(c)], []))
    h.fake.status_block = threading.Event()      # der Start-Status laeuft noch, als der Export fertig wird
    h.fake.status_docs = [
        status_doc([(a, "hat_cues"), (b, "hat_cues"), (c, "hat_cues")]),       # Start (vor dem Export)
        status_doc([(a, "bereit"), (b, "bereit"), (c, "hat_cues")]),          # nach Export 1
        status_doc([(a, "bereit"), (b, "bereit"), (c, "hat_cues")]),          # irgendein spaeterer Status
        status_doc([(a, "hat_cues"), (b, "hat_cues"), (c, "wartet_auf_serato")]),  # nach Export 2
    ]
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("status") == 1)
    h.service.note_export([{"dst": str(a)}, {"dst": str(b)}])
    h.fake.status_block.set()
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    ready_line = "Auto-Cue: 2 exportierte Tracks sind bereit für Cues – jetzt im Modul Auto-Cue Cues setzen."
    assert h.texts().count(ready_line) == 1, "nach dem Status, der NACH dem Export startete"
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 3 and h.idle())
    assert h.texts().count(ready_line) == 1, "nur einmal"
    h.service.note_export([{"dst": str(c)}])
    assert wait_until(lambda: h.fake.count("status") == 4 and h.idle())
    assert ("Auto-Cue: 1 exportierter Track wartet auf die Serato-Analyse – danach im Modul Auto-Cue "
            "Cues setzen.") in h.texts()


def test_pointer_line_wording_singular_plural_and_auto_mode(harness, monkeypatch, tmp_path):
    a, b, c = library(tmp_path, "A - One.mp3", "B - Two.mp3", "C - Three.mp3")
    h = harness(history_entries=([entry(a), entry(b), entry(c)], []), probe=SERATO)
    h.fake.status_docs = [status_doc([(a, "bereit"), (b, "wartet_auf_serato"), (c, "wartet_auf_serato")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.note_export([{"dst": str(a)}, {"dst": str(b)}])
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert ("Auto-Cue: 1 exportierter Track ist bereit für Cues – jetzt im Modul Auto-Cue Cues setzen."
            in h.texts()), "bereit vor wartet"
    h.service.note_export([{"dst": str(b)}, {"dst": str(c)}])
    assert wait_until(lambda: h.fake.count("status") == 3 and h.idle())
    assert ("Auto-Cue: 2 exportierte Tracks warten auf die Serato-Analyse – danach im Modul Auto-Cue "
            "Cues setzen.") in h.texts()
    # Automatisch: die bereiten setzt Auto-Cue ohnehin, die wartenden bekommen ihre Cues danach selbst.
    h.cfg["autocue_auto_write"] = True
    before = len(h.texts())
    h.service.note_export([{"dst": str(a)}, {"dst": str(b)}])
    assert wait_until(lambda: h.fake.count("status") == 4 and h.idle())
    new = h.texts()[before:]
    assert "Auto-Cue: 1 exportierter Track wartet auf die Serato-Analyse – danach setzt Auto-Cue die Cues." in new
    assert not any("ist bereit für Cues" in x for x in new)


def test_cancel_job_stops_a_click_write_and_the_rest_stays_ready(harness, monkeypatch, tmp_path):
    """Stop bei einem Klick-Lauf: angehalten (kein Fehler), der Status danach
    folgt, die nicht mehr drangekommenen Tracks bleiben bereit und ein neuer
    Klick setzt genau sie."""
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    paths, hist = _ready_history(tmp_path, 3)
    h = harness(history_entries=hist)
    h.fake.status_docs = [
        status_doc([(p, "bereit") for p in paths]),
        status_doc([(paths[0], "hat_cues", {"cues": 5, "provenance": "tool", "tool": tool()}),
                    (paths[1], "bereit"), (paths[2], "bereit")]),
    ]
    h.fake.write_block = threading.Event()
    h.fake.cancel_doc = make_doc(
        "vorschlag", reason="stopdatei", exit_code=1, run=RUN_ID, writing=True, origin="musicautomate",
        message="angehalten (Stoppdatei)", undo={"run": RUN_ID, "command": "autocue.cmd zurueck --lauf " + RUN_ID},
        files=[{"path": str(paths[0]), "status": "geschrieben", "message": "", "cues": [{"slot": 1}]},
               {"path": str(paths[1]), "status": "nicht_geschrieben", "message": "angehalten", "cues": []},
               {"path": str(paths[2]), "status": "nicht_geschrieben", "message": "angehalten", "cues": []}])
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.service.is_writing())
    h.service.cancel_job()
    assert h.fake.cancel_seen.wait(3)
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    texts = h.texts()
    assert texts.count(STOPPING) == 1 and texts.count(STOPPED) == 1
    assert not any(level == "alert" for _text, level in h.logs), "angehalten ist kein Fehler"
    snap = h.snap()
    assert (snap.writing, snap.error, snap.ready) == (None, None, 2)
    assert {row.path: row.state for row in h.service.rows()}[str(paths[0])] == "hat_cues"
    assert h.service._user_cancel is False, "der naechste Lauf ist kein angehaltener"
    h.fake.write_block = None
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 2 and h.idle())
    assert h.fake.last("write")["paths"] == [str(paths[1]), str(paths[2])]
    assert h.texts().count(STOPPED) == 1


def test_cancel_job_stops_a_running_undo(harness, monkeypatch, tmp_path):
    """Stop beim Zuruecknehmen: angehalten, der Lauf bleibt (teilweise)
    zuruecknehmbar, bis der Status danach den echten Stand bringt."""
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    h = harness()
    h.fake.status_docs = [status_doc([], runs=RUNS),
                          status_doc([], runs=[dict(RUNS[0], undoable=1), RUNS[1]])]
    h.fake.undo_block = threading.Event()
    h.fake.undo_cancel_doc = make_doc("zurueck", reason="stopdatei", exit_code=1, run=RUN_ID,
                                      message="angehalten (Stoppdatei)", files=[
                                          {"path": "a.mp3", "result": "cues_zurueck", "message": "", "kept": []}],
                                      counts={"cues_zurueck": 1})
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.undo_run(RUN_ID)
    assert wait_until(lambda: h.fake.count("undo") == 1 and h.service.is_writing())
    h.fake.status_block = threading.Event()      # der Status danach haengt: Zwischenstand ansehen
    h.service.cancel_job()
    assert h.fake.cancel_seen.wait(3)
    assert wait_until(lambda: h.fake.count("status") == 2 and not h.service.is_writing())
    texts = h.texts()
    assert texts.count(STOPPING) == 1 and texts.count(STOPPED) == 1
    assert texts.index("1 Track: Auto-Cues zurückgenommen.") < texts.index(STOPPED)
    assert not any(level == "alert" for _text, level in h.logs)
    assert h.snap().undoing is None and h.snap().error is None
    assert {r["run"]: r["undoable"] for r in h.snap().runs}[RUN_ID] == 2, \
        "ein angehaltenes Zuruecknehmen nullt den Lauf nicht"
    h.fake.status_block.set()
    assert wait_until(lambda: h.idle() and not h.snap().checking)
    assert {r["run"]: r["undoable"] for r in h.snap().runs}[RUN_ID] == 1


def test_cancel_job_does_nothing_while_only_a_status_runs(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")])]
    h.fake.status_block = threading.Event()
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("status") == 1)
    h.service.cancel_job()
    settle(0.1)
    assert not h.fake.cancel_seen.is_set() and STOPPING not in h.texts()
    h.fake.status_block.set()
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert (h.snap().ready, h.snap().error) == (1, None)
    assert STOPPED not in h.texts()


def test_a_selection_queued_behind_a_running_status_uses_the_new_status(harness, monkeypatch, tmp_path):
    """Klick mit Auswahl, waehrend ein Status laeuft: erst der Status, dann
    gilt die Auswahl gegen SEINE bereiten Tracks."""
    a, b = library(tmp_path, "A - One.mp3", "B - Two.mp3")
    h = harness(history_entries=([entry(a), entry(b)], []))
    h.fake.status_docs = [status_doc([(a, "wartet_auf_serato"), (b, "wartet_auf_serato")]),
                          status_doc([(a, "bereit"), (b, "bereit")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.status_block = threading.Event()
    h.service.retry()
    assert wait_until(lambda: h.fake.count("status") == 2)
    h.service.write_now([str(b)])
    settle(0.05)
    assert h.fake.count("write") == 0
    h.fake.status_block.set()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.idle())
    assert h.fake.last("write")["paths"] == [str(b)]
    assert NOT_READY_SELECTION not in h.texts()


def test_a_failed_status_keeps_the_rows(harness, monkeypatch, tmp_path):
    a, = library(tmp_path, "A - One.mp3")
    h = harness(history_entries=([entry(a)], []))
    emitted = _rows_log(h)
    h.fake.status_docs = [status_doc([(a, "bereit", {"source": "liste"})]), None]  # None: Fehler ohne Dokument
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    rows = h.service.rows()
    assert [row.state for row in rows] == ["bereit"] and len(emitted) == 1
    h.service.request_status("export")
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert h.snap().error is not None
    assert h.service.rows() == rows and len(emitted) == 1, "ein Fehler ohne Dokument laesst die Zeilen stehen"
    assert h.fake.last("status")["with_ledger"] is True, "ein Fehler ist kein aelteres autocue"
    assert OLD_AUTOCUE not in h.texts()


def test_undo_last_refuses_a_run_with_nothing_left_to_take_back(harness, monkeypatch):
    h = harness()
    h.fake.status_docs = [status_doc([], runs=[dict(RUNS[0], undoable=0), RUNS[1]])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.snap().last_run["run"] == RUN_ID
    h.service.undo_last()
    settle(0.05)
    assert h.fake.count("undo") == 0 and NOTHING_TO_UNDO in h.texts()


# ---------------------------------------------------------------------------
# Integration: echte Bruecke + Fake-autocue (Kindprozess), kein echtes autocue
# ---------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="Prozess-Flags der Bruecke nur unter Windows getestet")
@pytest.mark.parametrize("old_autocue", [True, False], ids=["altes_autocue", "neues_autocue"])
def test_full_flow_through_the_real_bridge_and_the_fake_autocue(app, tmp_path, monkeypatch, old_autocue):
    """STUDIOPC durchgehend: Status -> Setzen -> Ledger. Nachtrag
    04.12.2026: seit die Attrappe standardmaessig das NEUE autocue spielt,
    lief dieser Test still gegen das neue — der Fall STUDIOPC + altes
    autocue (dort bleibt alles wie es war) fehlte. Absicht: beide Gestalten."""
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    if old_autocue:
        monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "fake_state"))
    # Wie das echte autocue (feste Library-Wurzel): alles ausserhalb = "ausserhalb".
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(tmp_path / "Library"))
    monkeypatch.delenv("MUSICAUTOMATE_NO_AUTOCUE", raising=False)
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    ready, nogrid = library(tmp_path, "A - One.mp3", "B - Two.mp3")
    nogrid.write_bytes(b"FAKE:NOGRID")
    cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR), "autocue_auto_write": False,
           "autocue_auto_learn": True, "autocue_learn_threshold": 100,
           "library_dir": str(tmp_path / "Library")}
    exported = [entry(ready), entry(nogrid)]
    history = type("H", (), {"pending_entries": staticmethod(lambda lib, **kw: (list(exported), []))})()
    logs = []
    progress = []
    service = AutoCueService(serato_probe=lambda: [], history=history, config=lambda: cfg,
                             work_dir=tmp_path / "work")
    service.log.connect(lambda text, level: logs.append((text, level)))
    service.track_progress.connect(lambda path, status: progress.append((path, status)))
    try:
        service.start()
        assert wait_until(lambda: service.snapshot().has_status and service._job is None, 30)
        snap = service.snapshot()
        assert (snap.ready, snap.waiting, snap.error) == (1, 1, None), (snap, logs)
        assert view.strip_view(snap).primary.action == view.ACTION_WRITE
        assert service._ledger_supported is True, "das Fake-autocue kennt --mit-ledger"
        service.write_now()
        assert wait_until(lambda: service.snapshot().last_run is not None
                          and service.snapshot().ready == 0 and service._job is None, 30)
        snap = service.snapshot()
        assert snap.last_run["origin"] == "musicautomate" and snap.last_run["undoable"] == 1
        assert "1 Track hat Cues bekommen." in [text for text, _ in logs]
        assert view.strip_view(snap).secondary.action == view.ACTION_UNDO
        assert snap.runs and snap.runs[0]["run"] == snap.last_run["run"]
        assert (str(ready), "geschrieben") in progress
        rows = {row.path: row for row in service.rows()}
        assert (rows[str(ready)].provenance, rows[str(ready)].source) == ("tool", autocue_rows.SOURCE_EXPORT)
        assert rows[str(ready)].tool_run == snap.last_run["run"]
        assert rows[str(nogrid)].state == "wartet_auf_serato"
        # Faellt der Track aus dem Export-Zeitfenster, bleibt er als Zeile aus dem Ledger.
        exported.remove(exported[0])
        service.retry()
        assert wait_until(lambda: service._job is None and not service.snapshot().checking
                          and service.rows() and len(service.rows()) == 2
                          and {r.path: r.source for r in service.rows()}.get(str(ready)) == "ledger", 30)
        rows = {row.path: row for row in service.rows()}
        assert (rows[str(ready)].provenance, rows[str(ready)].source) == ("tool", autocue_rows.SOURCE_LEDGER)
        assert rows[str(nogrid)].source == autocue_rows.SOURCE_EXPORT
        assert not any(level == "alert" for _text, level in logs), logs
        # Der Fake hat nie in die Musikdateien geschrieben; Arbeitsdateien sind weg.
        assert ready.read_bytes() == b"" and nogrid.read_bytes() == b"FAKE:NOGRID"
        assert not [p for p in (tmp_path / "work").glob("ac-*")]
    finally:
        service.stop()
        wait_until(lambda: service._job is None and service._probe_worker is None, 5)
        service.deleteLater()
        QCoreApplication.processEvents()
