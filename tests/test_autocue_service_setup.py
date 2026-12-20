"""AutoCueService: Auftraege der Einrichtung.

Anlass: Der Einrichtungs-Dialog ruft autocue fuer Pruefen, Einrichten,
Modell bauen/abbrechen/verwenden auf. Jeder autocue-Aufruf geht UEBER den
vorhandenen Dienst (immer nur ein Auftrag), nie ueber einen zweiten. Ursache
der Sorgen: (1) Auto-Cue ist waehrend der Einrichtung oft noch aus — der Dienst
nahm bisher nur Auftraege, wenn er aktiv war; (2) ein abgelehnter
Einrichtungs-Auftrag (z.B. altes autocue: Exit 2 ohne Dokument) liefe ueber
snapshot_failed und zeigte im ganzen Modul "autocue-Version passt nicht";
(3) ein Lernlauf wurde nur alle 5 min abgefragt. Absicht: eigene Signale an
den Dialog, Zustand des Moduls nur ueber learning/setup, Abfrage alle 5 s bei
offenem Dialog, sonst 30 s, solange ein Lauf verfolgt wird — auch wenn
Auto-Cue aus ist. Und: keine Rechnersperre mehr im Dienst.

Fakes wie in test_autocue_service.py (die Harness wird von dort geliehen).
"""

import json
import os
import threading
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_view as view
from musicautomate.gui.widgets import autocue_service
from musicautomate.gui.widgets.autocue_service import AutoCueService
from musicautomate.gui.widgets.workers import AutoCueWorker
from tests.test_autocue_service import (  # noqa: F401  (Fixtures app, harness, _german)
    FakeBridge, _german, app, as_result, harness, make_doc, settle, status_doc, wait_until,
)

NEW = ["einrichten/1", "lernen-neu/1", "lernstand/1", "setup/1", "raster/1"]


def new_doc(command="status", **fields):
    setup = {"done": True, "machine": "DJ-LAPTOP", "machine_allowed": True, "library_root": None,
             "library_source": "einrichtung", "protected": [], "warning": None}
    setup.update(fields.pop("setup", {}))
    return make_doc(command, features=list(NEW), setup=setup, **fields)


def new_learning(**kw):
    out = {"state": "bereit", "auto": False, "trusted_new": 0, "threshold": None, "due": False,
           "pid": None, "run": None, "stop_requested": False, "phase": None, "phase_n": None,
           "phase_total": 5, "done": None, "total": None, "detail": None, "log": None, "last": None}
    out.update(kw)
    return out


class SetupBridge(FakeBridge):
    """FakeBridge mit den Befehlen der Einrichtung."""

    def __init__(self):
        super().__init__()
        self.setup_results = {}
        self.events = []

    def _answer(self, name, default_doc):
        found = self.setup_results.get(name)
        if isinstance(found, bridge.BridgeResult):
            return found
        return as_result(found if found is not None else default_doc, name)

    def setup_check(self, cfg, library_dir, *, work_dir, on_progress=None, on_event=None, cancel_check=None,
                    **kw):
        self._record("setup_check", library_dir=library_dir, cfg=dict(cfg), cancel=cancel_check is not None)
        if on_event is not None:
            on_event({"event": "phase", "name": "liste"})
        if on_progress is not None:
            on_progress(1, 2)
            on_progress(2, 2)
        return self._answer("setup_check", new_doc("einrichten", action="pruefen", ready=True, problems=[]))

    def setup_apply(self, cfg, library_dir, *, work_dir, **kw):
        self._record("setup_apply", library_dir=library_dir)
        return self._answer("setup_apply", new_doc("einrichten", action="einrichten", changed=True,
                                                   previous_library_root=None))

    def launch_training(self, cfg, *, work_dir, **kw):
        self._record("train", kw=sorted(kw))
        return self._answer("train", new_doc("lernen", action="neu", run="20261204-120000", pid=4242,
                                             learning=new_learning(state="laeuft", run="20261204-120000")))

    def cancel_training(self, cfg, *, work_dir, **kw):
        self._record("train_cancel")
        return self._answer("train_cancel", new_doc("lernen", action="abbrechen", stop_requested=True))

    def use_model(self, cfg, version, *, work_dir, **kw):
        self._record("model_use", version=version)
        return self._answer("model_use", new_doc("modell", action="verwenden"))


def results_of(h):
    found = []
    h.service.setup_result.connect(lambda action, payload: found.append((action, payload)))
    return found


# ---------------------------------------------------------------------------
# Rahmen
# ---------------------------------------------------------------------------

def test_worker_knows_the_setup_actions():
    assert AutoCueWorker.ACTIONS["setup_check"] == ("setup_check", True, True)
    assert AutoCueWorker.ACTIONS["setup_apply"] == ("setup_apply", False, False)
    assert AutoCueWorker.ACTIONS["train"] == ("launch_training", False, False)
    assert AutoCueWorker.ACTIONS["train_cancel"] == ("cancel_training", False, False)
    assert AutoCueWorker.ACTIONS["model_use"] == ("use_model", False, False)


def test_poll_intervals_and_config_keys():
    """Anzeige-Takte (keine Messung) und ffmpeg_path fuer die
    Bruecke (build_env haengt seinen Ordner an PATH)."""
    assert (AutoCueService.LEARN_POLL_MS, AutoCueService.LEARN_POLL_DIALOG_MS) == (30000, 5000)
    assert "ffmpeg_path" in autocue_service.CONFIG_KEYS


def test_no_machine_lock_in_the_service(harness, monkeypatch):
    """Ob ein Rechner schreiben darf, sagt autocue — der Dienst fragt
    is_autocue_host nicht mehr."""
    h = harness(fake=SetupBridge())
    h.fake.host_ok = False
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("status") == 1 and h.snap().has_status)
    assert h.snap().enabled and h.snap().reason == "ok"


def test_unknown_setup_action_is_refused(harness, monkeypatch):
    h = harness(fake=SetupBridge())
    h.start(monkeypatch)
    h.wait_idle()
    assert h.service.run_setup_job("gibtsnicht") is False


# ---------------------------------------------------------------------------
# Auftraege der Einrichtung
# ---------------------------------------------------------------------------

def test_setup_check_runs_while_auto_cue_is_off(harness, monkeypatch, tmp_path):
    h = harness(fake=SetupBridge(), cfg={"autocue_enabled": False})
    results = results_of(h)
    progress, phases = [], []
    h.service.setup_progress.connect(lambda n, total: progress.append((n, total)))
    h.service.setup_phase.connect(phases.append)
    h.start(monkeypatch)
    settle(0.05)
    assert h.service.run_setup_job("setup_check", library_dir=str(tmp_path / "Musik")) is True
    assert wait_until(lambda: results)
    action, payload = results[0]
    assert action == "setup_check" and payload["result"]["reason"] == "ok"
    assert payload["unavailable"] is None
    assert h.fake.last("setup_check")["library_dir"] == str(tmp_path / "Musik")
    assert h.fake.last("setup_check")["cancel"] is True
    assert progress == [(1, 2), (2, 2)] and phases == ["liste"]
    snap = h.snap()
    assert (snap.enabled, snap.reason) == (False, bridge.DEAKTIVIERT)
    assert snap.features == tuple(NEW)
    assert "status" not in h.fake.names()


def test_only_one_setup_job_waits(harness, monkeypatch):
    h = harness(fake=SetupBridge())
    h.start(monkeypatch)
    # der Start-Status laeuft noch: der Auftrag wartet dahinter ...
    assert h.service.run_setup_job("setup_apply", library_dir="/m/Lib") is True
    # ... ein zweiter wird abgelehnt (der Dialog wartet auf das Ergebnis)
    assert h.service.run_setup_job("model_use", version="v-1") is False
    h.wait_idle()
    assert h.fake.count("setup_apply") == 1 and h.fake.count("model_use") == 0


def test_an_old_autocue_does_not_break_the_module(harness, monkeypatch):
    """Exit 2 ohne Dokument bei einrichten: Deutung "altes autocue" im
    Ergebnis — das Modul bleibt, wie es war (kein snapshot_failed)."""
    h = harness(fake=SetupBridge())
    h.fake.status_docs = [make_doc("status")]  # altes autocue: kein features
    h.fake.setup_results["setup_check"] = bridge.BridgeResult(
        False, bridge.NICHT_VERFUEGBAR, 2, None, tail=["autocue: error: invalid choice: 'einrichten'"],
        error="autocue kennt den Befehl einrichten (noch) nicht", command="einrichten", returncode=2)
    results = results_of(h)
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status)
    h.wait_idle()
    before = h.snap()
    h.service.run_setup_job("setup_check", library_dir="/m/Lib")
    assert wait_until(lambda: results)
    unavailable = results[0][1]["unavailable"]
    assert unavailable["kind"] == "altes_autocue"
    assert unavailable["detail"] == "autocue: error: invalid choice: 'einrichten'"
    after = h.snap()
    assert (after.available, after.reason, after.error) == (before.available, before.reason, before.error)
    assert after.features == ()


def test_a_refused_setup_apply_leaves_the_module_alone(harness, monkeypatch):
    h = harness(fake=SetupBridge())
    h.fake.setup_results["setup_apply"] = new_doc("einrichten", reason="library_fehlt", exit_code=8,
                                                  action="einrichten")
    results = results_of(h)
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status)
    h.wait_idle()
    h.service.run_setup_job("setup_apply", library_dir="/weg")
    assert wait_until(lambda: results)
    assert results[0][1]["result"]["reason"] == "library_fehlt"
    assert (h.snap().reason, h.snap().error, h.snap().available) == ("ok", None, True)


def test_setup_apply_and_model_use_ask_for_a_status(harness, monkeypatch):
    h = harness(fake=SetupBridge())
    results = results_of(h)
    h.start(monkeypatch)
    h.wait_idle()
    h.service.run_setup_job("setup_apply", library_dir="/m/Lib")
    assert wait_until(lambda: h.fake.count("status") == 2)
    h.wait_idle()
    h.service.run_setup_job("model_use", version="v-20261204-120000")
    assert wait_until(lambda: h.fake.count("status") == 3)
    assert h.fake.last("model_use")["version"] == "v-20261204-120000"
    assert [a for a, _p in results] == ["setup_apply", "model_use"]


# ---------------------------------------------------------------------------
# Lernlauf verfolgen
# ---------------------------------------------------------------------------

def test_train_starts_tracking_and_polls_faster_with_the_dialog(harness, monkeypatch):
    h = harness(fake=SetupBridge(), cfg={"autocue_enabled": False})
    results = results_of(h)
    h.start(monkeypatch)
    settle(0.05)
    h.service.run_setup_job("train")
    assert wait_until(lambda: results)
    assert "cancel_check" not in h.fake.last("train")["kw"], "Regel: ein Lernlauf ist nie abbrechbar"
    learning = h.snap().learning
    assert learning["state"] == "laeuft" and learning["run"] == "20261204-120000"
    timer = h.service._learn_timer
    assert timer.isActive() and timer.interval() == AutoCueService.LEARN_POLL_MS
    h.service.set_setup_open(True)
    assert timer.isActive() and timer.interval() == AutoCueService.LEARN_POLL_DIALOG_MS
    h.service.set_setup_open(False)
    assert timer.interval() == AutoCueService.LEARN_POLL_MS


def test_lernstand_is_applied_while_auto_cue_is_off(harness, monkeypatch):
    h = harness(fake=SetupBridge(), cfg={"autocue_enabled": False})
    h.fake.lernstand_result = as_result(new_doc(
        "lernstand", learning=new_learning(state="bereit", last={"result": "uebernommen", "activated": False,
                                                                 "version": "v-20261204-120000",
                                                                 "finished_at": "2026-12-04T12:30:00"})),
        "lernstand")
    h.start(monkeypatch)
    settle(0.05)
    h.service.run_setup_job("train")
    assert wait_until(lambda: h.snap().learning.get("state") == "laeuft")
    h.service._on_learn_poll()
    assert wait_until(lambda: h.snap().learning.get("state") == "bereit")
    assert not h.service._learn_timer.isActive()
    assert h.snap().learning["last"]["version"] == "v-20261204-120000"


def test_dialog_open_polls_a_reported_run(harness, monkeypatch):
    """Ein Status meldet einen laufenden Bau (z.B. nach einem Neustart der
    App): mit offenem Dialog alle 5 s."""
    h = harness(fake=SetupBridge())
    h.fake.status_docs = [new_doc("status", learning=new_learning(state="laeuft", phase="scan", phase_n=1))]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status)
    h.wait_idle()
    assert h.service._learn_timer.interval() == AutoCueService.LEARN_POLL_MS
    h.service.set_setup_open(True)
    assert h.service._learn_timer.interval() == AutoCueService.LEARN_POLL_DIALOG_MS


def test_train_cancel_asks_for_lernstand(harness, monkeypatch):
    h = harness(fake=SetupBridge())
    results = results_of(h)
    h.start(monkeypatch)
    h.wait_idle()
    h.service.run_setup_job("train_cancel")
    assert wait_until(lambda: results and h.fake.count("lernstand") >= 1)
    assert results[0][1]["result"]["data"]["stop_requested"] is True


def test_cancel_setup_check(harness, monkeypatch):
    h = harness(fake=SetupBridge())
    h.start(monkeypatch)
    h.service.run_setup_job("setup_check", library_dir="/m/Lib")
    h.service.cancel_setup_check()  # wartet noch hinter dem Start-Status: faellt weg
    h.wait_idle()
    assert h.fake.count("setup_check") == 0


# ---------------------------------------------------------------------------
# Library-Vergleich
# ---------------------------------------------------------------------------

def test_library_mismatch_is_logged_once(harness, monkeypatch, tmp_path):
    h = harness(fake=SetupBridge())
    other = str(tmp_path / "Andere")
    h.fake.status_docs = [new_doc("status", setup={"library_root": other})]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status)
    h.wait_idle()
    assert view.library_mismatch(h.snap()) == other
    h.service.request_status("x")
    assert wait_until(lambda: h.fake.count("status") == 2)
    h.wait_idle()
    lines = [x for x in h.texts() if "anderen Library" in x]
    assert lines == [f"Auto-Cue arbeitet in einer anderen Library ({other}) – unter „Auto-Cue einrichten …“ "
                     "anpassen."]


# ---------------------------------------------------------------------------
# Neustart der App waehrend bzw. nach einem Bau, Auto-Cue aus
# ---------------------------------------------------------------------------

class PreflightBridge(SetupBridge):
    """Wie die echte Bruecke: learning_state prueft autocue_enabled, solange
    require_enabled nicht ausdruecklich False ist (preflight -> deaktiviert,
    kein Prozess)."""

    def learning_state(self, cfg, *, work_dir, cancel_check=None, require_enabled=True, **kw):
        if require_enabled and not cfg.get("autocue_enabled"):
            self._record("lernstand_abgewiesen")
            return bridge.BridgeResult(False, bridge.DEAKTIVIERT, None, None, error=bridge.DEAKTIVIERT,
                                       command="lernstand")
        return super().learning_state(cfg, work_dir=work_dir, cancel_check=cancel_check, **kw)


def test_restart_while_building_with_auto_cue_off(harness, monkeypatch):
    """Nachtrag 04.12.2026. Anlass: ein neuer Nutzer (Auto-Cue
    bleibt aus bis "Modell verwenden") startet die App waehrend eines
    Baus neu und oeffnet den Dialog — der Dienst fragte nie lernstand ab
    (learning "nicht_verfuegbar", set_setup_open fragte nur bei "laeuft").
    Zweite Ursache: lernstand lief mit require_enabled=True, die echte Bruecke
    wies ihn bei Auto-Cue aus ab (deaktiviert). Absicht: Dialog oeffnen ->
    lernstand (ohne Auto-Cue-Pruefung) -> der Lauf wird verfolgt wie nach
    "train", auch nachdem der Dialog wieder zu ist."""
    h = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    h.fake.lernstand_result = as_result(new_doc("lernstand", learning=new_learning(
        state="laeuft", run="20261204-120000", phase="merkmale", phase_n=2, done=3, total=10)), "lernstand")
    h.start(monkeypatch)
    settle(0.1)
    assert h.fake.count("lernstand") == 0, "ohne Dialog und ohne train fragt der Dienst nichts"
    h.service.set_setup_open(True)
    assert wait_until(lambda: h.snap().learning.get("state") == "laeuft")
    assert h.fake.count("lernstand") == 1 and h.fake.count("lernstand_abgewiesen") == 0
    assert h.fake.count("status") == 0, "Auto-Cue aus: kein Status"
    timer = h.service._learn_timer
    assert timer.isActive() and timer.interval() == AutoCueService.LEARN_POLL_DIALOG_MS
    h.service.set_setup_open(False)
    assert timer.isActive() and timer.interval() == AutoCueService.LEARN_POLL_MS
    h.service._on_learn_poll()
    assert wait_until(lambda: h.fake.count("lernstand") == 2)


def test_restart_after_a_finished_build_with_auto_cue_off(harness, monkeypatch):
    """Wie oben, der Bau ist schon fertig: nach dem Oeffnen des Dialogs kennt
    der Snapshot last.version (use_model braucht sie) — und der Dienst pollt
    nicht weiter."""
    h = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    h.fake.lernstand_result = as_result(new_doc("lernstand", learning=new_learning(
        state="bereit", last={"result": "uebernommen", "activated": False, "version": "v-20261204-120000",
                              "finished_at": "2026-12-04T12:30:00"})), "lernstand")
    h.start(monkeypatch)
    settle(0.05)
    h.service.set_setup_open(True)
    assert wait_until(lambda: (h.snap().learning.get("last") or {}).get("version") == "v-20261204-120000")
    h.wait_idle()
    assert view.pending_model(h.snap()) == "v-20261204-120000"
    assert not h.service._learn_timer.isActive()
    assert h.fake.count("lernstand") == 1 and h.fake.count("status") == 0


def test_tracking_after_train_also_reaches_autocue_with_auto_cue_off(harness, monkeypatch):
    """Dieselbe zweite Ursache nach "train": der verfolgte Lauf wurde mit der
    echten Bruecke nie abgefragt (deaktiviert)."""
    h = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    h.fake.lernstand_result = as_result(new_doc("lernstand", learning=new_learning(
        state="laeuft", run="20261204-120000", phase="scan", phase_n=1)), "lernstand")
    h.start(monkeypatch)
    settle(0.05)
    h.service.run_setup_job("train")
    assert wait_until(lambda: h.snap().learning.get("state") == "laeuft")
    h.wait_idle()
    h.service._on_learn_poll()
    assert wait_until(lambda: h.fake.count("lernstand") == 1)
    h.wait_idle()
    assert h.fake.count("lernstand_abgewiesen") == 0
    assert h.snap().learning.get("phase") == "scan"


def _ui_state(h):
    path = h.work / autocue_service.UI_STATE_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def test_a_build_is_remembered_across_a_restart_with_auto_cue_off(harness, monkeypatch):
    """Regel "beim naechsten Start zeigen Statuszeile und Dialog den
    Stand" — auch OHNE den Dialog zu oeffnen. Ursache: bei Auto-Cue aus fragt
    der Dienst beim Start nichts ab, und niemand wusste von dem Bau. Absicht:
    der Dienst merkt sich in ui_state.json, dass ein Bau laeuft bzw. ein
    gebautes Modell noch nicht eingeschaltet ist, und fragt nach dem Neustart
    EINMAL lernstand ab (kein Status, Auto-Cue bleibt aus)."""
    first = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    first.fake.lernstand_result = as_result(new_doc("lernstand", learning=new_learning(
        state="laeuft", run="20261204-120000", phase="scan", phase_n=1)), "lernstand")
    first.start(monkeypatch)
    settle(0.05)
    first.service.run_setup_job("train")
    assert wait_until(lambda: first.snap().learning.get("state") == "laeuft")
    first.wait_idle()
    assert _ui_state(first)["build_watch"] is True
    first.service.stop()

    again = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    again.fake.lernstand_result = as_result(new_doc("lernstand", learning=new_learning(
        state="bereit", last={"result": "uebernommen", "activated": False, "version": "v-20261204-120000",
                              "finished_at": "2026-12-04T12:30:00"})), "lernstand")
    again.start(monkeypatch)
    assert wait_until(lambda: view.pending_model(again.snap()) == "v-20261204-120000")
    again.wait_idle()
    pv = view.page_view(again.snap())
    assert (pv.empty_text, pv.setup.label, pv.setup_step) == (
        "Neues Modell gebaut – noch nicht aktiv", "Modell verwenden …", "result")
    assert again.fake.count("lernstand") == 1 and again.fake.count("status") == 0
    assert _ui_state(again)["build_watch"] is True, "bleibt, bis das Modell eingeschaltet ist"


@pytest.mark.parametrize("failed", [
    bridge.BridgeResult(False, bridge.FEHLER, 1, None, error="autocue endete ohne Ergebnis", command="lernstand"),
    bridge.BridgeResult(False, bridge.ZEITLIMIT, None, None, error="Zeitlimit", command="lernstand"),
    bridge.BridgeResult(False, bridge.ORDNER_FEHLT, None, None, error="mitgeliefertes autocue fehlt (X)",
                        command="lernstand"),
    bridge.BridgeResult(False, bridge.NICHT_VERFUEGBAR, 2, None, error="kennt lernstand nicht",
                        command="lernstand"),
], ids=["fehler", "zeitlimit", "ordner_fehlt", "nicht_verfuegbar"])
def test_a_failing_lernstand_ends_the_remembered_build_once(harness, monkeypatch, failed):
    """Zusammenbau 04.12.2026: scheiterte das gemerkte
    lernstand beim Start (kein Dokument: autocue kaputt, entfernt, zu alt),
    blieb build_watch stehen — JEDER weitere Start rief lernstand erneut auf
    und scheiterte erneut, ohne dass der Nutzer davon erfuhr. Gewaehlte Regel:
    nach dem Scheitern wird die Marke geloescht und EINE Logzeile sagt, wo
    der Stand zu sehen ist (der Einrichtungsdialog fragt selbst nach)."""
    h = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    h.work.mkdir(parents=True, exist_ok=True)
    (h.work / autocue_service.UI_STATE_FILE).write_text(
        json.dumps({"v": 1, "build_watch": True}), encoding="utf-8")
    h.fake.lernstand_result = failed
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("lernstand") == 1)
    h.wait_idle()
    assert _ui_state(h)["build_watch"] is False
    note = [x for x in h.texts() if "Modellbau" in x]
    assert note == ["Auto-Cue: der Stand des Modellbaus ließ sich nicht abfragen – „Auto-Cue einrichten …“ "
                    "zeigt ihn."], h.texts()
    assert not h.service._learn_timer.isActive()

    again = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    again.fake.lernstand_result = failed
    again.start(monkeypatch)
    settle(0.2)
    assert again.fake.names() == [], "kein zweiter Versuch beim naechsten Start"


@pytest.mark.parametrize("failed", [
    bridge.BridgeResult(False, bridge.ZEITLIMIT, None, None, error="Zeitlimit", command="lernstand"),
    bridge.BridgeResult(False, bridge.FEHLER, 1, None, error="autocue endete ohne Ergebnis", command="lernstand"),
], ids=["zeitlimit", "fehler"])
def test_one_failed_poll_during_a_followed_build_keeps_following_it(harness, monkeypatch, failed):
    """Anlass: Zusammenbau 04.12.2026. Ursache: die
    Regel "gescheitertes lernstand -> Marke weg" griff bei
    JEDEM lernstand ohne Dokument, solange Auto-Cue aus ist — auch mitten in
    einem Bau, den der Dialog gerade verfolgt: EINE gescheiterte Abfrage
    beendete die Verfolgung (Takt aus, build_watch weg), der Dialog blieb bei
    "Modell wird gebaut ..." stehen. Gerade neue Nutzer (Auto-Cue noch aus,
    Bau ohne Grafikkarte dauert lange) waeren betroffen. Absicht: die Regel
    gilt nur fuer das EINE lernstand nach start(); waehrend eines verfolgten
    Baus wird weiter abgefragt."""
    h = harness(fake=SetupBridge(), cfg={"autocue_enabled": False})
    results = results_of(h)
    h.start(monkeypatch)
    settle(0.05)
    h.service.set_setup_open(True)
    h.service.run_setup_job("train")
    assert wait_until(lambda: results)
    h.wait_idle()
    assert h.service._learn_timer.isActive() and _ui_state(h)["build_watch"] is True
    h.fake.lernstand_result = failed
    h.service._on_learn_poll()
    assert wait_until(lambda: h.fake.count("lernstand") >= 1)
    h.wait_idle()
    assert h.service._learn_timer.isActive(), "die Abfrage laeuft weiter"
    assert h.service._train_tracked is True
    assert _ui_state(h)["build_watch"] is True
    assert not [x for x in h.texts() if "Modellbau" in x], h.texts()


class GatedPreflightBridge(PreflightBridge):
    """Das ERSTE lernstand wartet auf gate (es laeuft noch, als der Nutzer
    den Dialog oeffnet); jedes lernstand antwortet mit lernstand_result."""

    def __init__(self):
        super().__init__()
        self.gate = threading.Event()
        self.lernstand_calls = 0

    def learning_state(self, cfg, *, work_dir, cancel_check=None, require_enabled=True, **kw):
        self.lernstand_calls += 1
        if self.lernstand_calls == 1:
            self.gate.wait(5)
        return super().learning_state(cfg, work_dir=work_dir, cancel_check=cancel_check,
                                      require_enabled=require_enabled, **kw)


def _remembered_build_with_gated_start(harness, monkeypatch, failed):
    h = harness(fake=GatedPreflightBridge(), cfg={"autocue_enabled": False})
    h.work.mkdir(parents=True, exist_ok=True)
    (h.work / autocue_service.UI_STATE_FILE).write_text(
        json.dumps({"v": 1, "build_watch": True}), encoding="utf-8")
    h.fake.lernstand_result = failed
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.lernstand_calls == 1)   # laeuft noch (wartet auf gate)
    assert h.fake.count("lernstand") == 0
    return h


@pytest.mark.parametrize("failed", [
    bridge.BridgeResult(False, bridge.ZEITLIMIT, None, None, error="Zeitlimit", command="lernstand"),
    bridge.BridgeResult(False, bridge.FEHLER, 1, None, error="autocue endete ohne Ergebnis", command="lernstand"),
    bridge.BridgeResult(False, bridge.ORDNER_FEHLT, None, None, error="mitgeliefertes autocue fehlt (X)",
                        command="lernstand"),
], ids=["zeitlimit", "exit1", "ordner_fehlt"])
def test_the_dialog_opened_during_the_start_lernstand_keeps_following_the_build(harness, monkeypatch, failed):
    """Anlass: Zusammenbau 04.12.2026 (ein Rest davon).
    Ursache: _forget_failed_build_watch pruefte nicht, ob der
    Einrichtungsdialog offen ist — oeffnete der Nutzer ihn, waehrend das
    Start-lernstand eines gemerkten Baus noch lief (bis zu 60 s), und
    scheiterte dieses, endete die Verfolgung trotz offenem Dialog („timer
    False tracked False build_watch False"). Absicht: solange der Dialog offen
    ist, beendet eine gescheiterte Abfrage nichts — der Takt laeuft, die
    Marke bleibt, hoechstens eine Logzeile. Wird der Dialog geschlossen und
    scheitert die naechste Abfrage, gilt wieder die Regel fuer ein gescheitertes lernstand
    (Marke weg, eine Logzeile, kein weiterer Aufruf)."""
    h = _remembered_build_with_gated_start(harness, monkeypatch, failed)
    h.service.set_setup_open(True)
    h.fake.gate.set()
    assert wait_until(lambda: h.fake.count("lernstand") >= 2)   # das Start-lernstand + das des Dialogs
    h.wait_idle()
    timer = h.service._learn_timer
    assert timer.isActive() and timer.interval() == AutoCueService.LEARN_POLL_DIALOG_MS
    assert h.service._train_tracked is True
    assert _ui_state(h)["build_watch"] is True
    assert len([x for x in h.texts() if "Modellbau" in x]) <= 1, h.texts()

    h.service.set_setup_open(False)
    calls = h.fake.count("lernstand")
    h.service._on_learn_poll()
    assert wait_until(lambda: h.fake.count("lernstand") == calls + 1)
    h.wait_idle()
    assert _ui_state(h)["build_watch"] is False
    assert [x for x in h.texts() if "Modellbau" in x] == [
        "Auto-Cue: der Stand des Modellbaus ließ sich nicht abfragen – „Auto-Cue einrichten …“ zeigt ihn."]
    assert not timer.isActive()
    h.service._on_learn_poll()
    settle(0.2)
    assert h.fake.count("lernstand") == calls + 1, "kein weiterer Aufruf"


def test_an_autocue_without_lernstand_is_not_asked_again_and_again_while_the_dialog_is_open(harness, monkeypatch):
    """Anlass (Stufe int2). Ursache:
    zwischenzeitlich startete _forget_failed_build_watch bei offenem Dialog selbst den
    Takt - auch wenn lernstand dauerhaft nicht geht, weil das autocue den
    Befehl nicht kennt (nicht_verfuegbar: Exit 2 ohne Dokument). Dann rief der
    Dienst alle 5 s einen Prozess auf, solange der Dialog offen war, ohne
    Logzeile und ohne Ende. Absicht: bei nicht_verfuegbar haelt der offene
    Dialog nur die Marke (keine Logzeile), startet aber keinen Takt; beim
    naechsten Start der App gilt die Regel fuer ein gescheitertes lernstand (Marke weg, eine Logzeile).
    (Zeitlimit, Exit 1 und fehlender Ordner fragen weiter, wie bisher.)"""
    monkeypatch.setattr(AutoCueService, "LEARN_POLL_DIALOG_MS", 50)
    failed = bridge.BridgeResult(False, bridge.NICHT_VERFUEGBAR, 2, None, error="kennt lernstand nicht",
                                 command="lernstand")
    h = _remembered_build_with_gated_start(harness, monkeypatch, failed)
    h.service.set_setup_open(True)
    h.fake.gate.set()
    assert wait_until(lambda: h.fake.count("lernstand") >= 2)   # das Start-lernstand + das des Dialogs
    h.wait_idle()
    settle(0.5)
    assert h.fake.count("lernstand") == 2, h.fake.names()
    assert not h.service._learn_timer.isActive()
    assert _ui_state(h)["build_watch"] is True
    assert not [x for x in h.texts() if "Modellbau" in x], h.texts()
    h.service.set_setup_open(False)
    settle(0.3)
    assert h.fake.count("lernstand") == 2, "nach dem Schliessen kein weiterer Aufruf"


def test_a_build_started_in_this_session_is_not_forgotten_after_a_failed_poll(harness, monkeypatch):
    """Dieselbe Regel fuer einen in DIESER Sitzung gestarteten Bau: das
    Start-lernstand scheitert bei offenem Dialog, der Nutzer startet den Bau,
    schliesst den Dialog — eine danach gescheiterte Abfrage beendet die
    Verfolgung nicht (der Takt fragt weiter)."""
    failed = bridge.BridgeResult(False, bridge.ZEITLIMIT, None, None, error="Zeitlimit", command="lernstand")
    h = _remembered_build_with_gated_start(harness, monkeypatch, failed)
    results = results_of(h)
    h.service.set_setup_open(True)
    h.fake.gate.set()
    assert wait_until(lambda: h.fake.count("lernstand") >= 2)
    h.wait_idle()
    h.service.run_setup_job("train")
    assert wait_until(lambda: results)
    h.wait_idle()
    h.service.set_setup_open(False)
    h.service._on_learn_poll()
    assert wait_until(lambda: h.fake.count("lernstand") >= 3)
    h.wait_idle()
    assert h.service._learn_timer.isActive() and h.service._train_tracked is True
    assert _ui_state(h)["build_watch"] is True
    assert not [x for x in h.texts() if "Modellbau" in x], h.texts()


def test_no_autocue_call_at_start_without_a_remembered_build(harness, monkeypatch):
    """Wer nie gebaut hat (und STUDIOPC mit dem alten autocue): beim Start mit
    Auto-Cue aus kein Aufruf, keine neue Datei."""
    h = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    h.start(monkeypatch)
    settle(0.2)
    assert h.fake.names() == []
    assert _ui_state(h) is None


def test_the_remembered_build_is_forgotten_and_other_keys_stay(harness, monkeypatch):
    """Meldet lernstand weder Bau noch ungenutztes Modell, faellt die Marke
    weg; seen_corrections (derselbe Speicher) bleibt."""
    h = harness(fake=PreflightBridge(), cfg={"autocue_enabled": False})
    h.work.mkdir(parents=True, exist_ok=True)
    (h.work / autocue_service.UI_STATE_FILE).write_text(
        json.dumps({"v": 1, "seen_corrections": ["k1"], "build_watch": True}), encoding="utf-8")
    h.fake.lernstand_result = as_result(new_doc("lernstand", learning=new_learning(state="bereit")), "lernstand")
    h.start(monkeypatch)
    assert wait_until(lambda: h.fake.count("lernstand") == 1)
    h.wait_idle()
    assert _ui_state(h) == {"v": 1, "seen_corrections": ["k1"], "build_watch": False}
    assert not h.service._learn_timer.isActive()
