"""Sperre des Dienstes waehrend einer Installation im Einrichtungsdialog (Stufe fein2, 05.12.2026).

Anlass: Bisher galt nur EINE Richtung — der Dialog installiert nichts,
solange Auto-Cue arbeitet. Waehrend der Dialog Pakete laedt oder installiert
(pip tauscht dann u. a. torch in genau der Python-Umgebung aus, mit der
autocue rechnet), konnte der Dienst weiter autocue-Prozesse starten: Cues
setzen per Klick oder automatisch, Lernen, die Geraetepruefung. Der Dialog
ist nicht modal; der automatische Weg braucht gar keinen Klick.
Ursache: Dialog und Dienst wussten nichts voneinander; _install setzte nur
den eigenen Zustand (_install_phase).
Absicht: Vom Start der Installation (beide Phasen, auch ffmpeg) bis zu ihrem
wirklichen Ende startet der Dienst keinen autocue-Prozess, der torch bzw. das
Modell laedt oder einen Bau startet (AUTOCUE_INSTALL_BLOCKED: write, lernen,
train, device_check). Ein Klick wird mit EINER Logzeile abgelehnt, ein
automatischer Lauf still zurueckgestellt und danach von selbst nachgeholt,
ein Auftrag der Einrichtung wartet. Lesende Auftraege (status, lernstand,
zurueck, einrichten, modell --verwenden, lernen --abbrechen) laufen weiter.
Die Sperre faellt erst, wenn der Installer-Auftrag zu Ende ist — auch wenn
das Fenster inzwischen geschlossen oder geloescht ist (die Freigabe geht ueber
ein Signal des sitzungsweiten Dienstes, nicht ueber den Dialog). Wer gewinnt:
Laeuft ein gesperrter Auftrag schon, startet die Installation nicht; wartet
er nur in der Warteschlange des Dienstes, gewinnt die Installation.

Kein Test startet pip, nvidia-smi oder laedt etwas (Installer und ffmpeg
sind nachgestellt).
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
from dataclasses import replace
from datetime import datetime

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as rules
from musicautomate.core import i18n
from musicautomate.gui.widgets import autocue_service as service_mod
from musicautomate.gui.widgets import autocue_setup_dialog as dlg_mod
from tests.test_autocue_service import (  # noqa: F401  (Fixtures)
    FakeBridge, _german, _ready_history, app, harness, make_doc, settle, status_doc, wait_until,
)
from tests.test_autocue_setup_dialog import Cfg, env, s, shown  # noqa: F401  (Fixtures)

WRITE_REFUSED = ("Auto-Cue: Während im Fenster „Auto-Cue einrichten“ etwas installiert wird, werden keine "
                 "Cues gesetzt – danach erneut.")
LEARN_REFUSED = ("Auto-Cue: Während im Fenster „Auto-Cue einrichten“ etwas installiert wird, wird nicht "
                 "gelernt – danach erneut.")
WRITE_REFUSED_EN = ("Auto-Cue: no cues are set while something is being installed in the “Set up Auto-Cue” "
                    "window – try again afterwards.")
LEARN_REFUSED_EN = ("Auto-Cue: no learning while something is being installed in the “Set up Auto-Cue” "
                    "window – try again afterwards.")
BUSY = "Während Auto-Cue arbeitet (Bau, Cues setzen), wird nichts installiert."


def _learning(state="bereit", due=True, **extra):
    learning = {"state": state, "trusted_new": 120, "threshold": 100, "due": due, "pid": None, "last": None}
    learning.update(extra)
    return learning


class DeviceBridge(FakeBridge):
    """FakeBridge mit geraet (device_check) fuer die Einrichtungs-Auftraege."""

    def device_check(self, cfg, *, work_dir, cancel_check=None, **kw):
        self._record("device_check")
        return bridge.BridgeResult(True, "ok", 0, make_doc("geraet", device="cuda", problem=None),
                                   command="geraet")


def _ready(harness, monkeypatch, tmp_path, *, cfg=None, n=1, fake=None):
    paths, hist = _ready_history(tmp_path, n)
    h = harness(cfg=cfg or {}, history_entries=hist, fake=fake)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    return h, paths


# ---------------------------------------------------------------------------
# Dienst: was waehrend der Sperre geschieht
# ---------------------------------------------------------------------------

def test_the_list_of_blocked_jobs_is_the_documented_one():
    assert service_mod.AUTOCUE_INSTALL_BLOCKED == frozenset({"write", "lernen", "train", "device_check"})


def test_a_click_on_set_cues_during_an_installation_is_refused_with_one_line_per_click(
        harness, monkeypatch, tmp_path):
    h, _paths = _ready(harness, monkeypatch, tmp_path)
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.snap().ready == 1
    token = h.service.begin_install()
    assert token is not None and h.service.install_running()
    before = len(h.logs)
    h.service.write_now()
    settle(0.1)
    assert h.fake.count("write") == 0
    assert h.logs[before:] == [(WRITE_REFUSED, "")]
    h.service.write_now()
    settle(0.1)
    assert h.logs[before:] == [(WRITE_REFUSED, ""), (WRITE_REFUSED, "")]   # je Klick genau eine
    h.service.release_install(token)
    assert wait_until(lambda: not h.service.install_running())
    settle(0.1)
    assert h.fake.count("write") == 0, "ein abgelehnter Klick kommt nicht von selbst wieder"
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1)


def test_the_refusal_line_in_english(harness, monkeypatch, tmp_path):
    monkeypatch.setattr(i18n, "_current_language", "en")
    h, _paths = _ready(harness, monkeypatch, tmp_path, cfg={"autocue_auto_learn": False})
    h.fake.launch_pid = 4242
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.begin_install()
    h.service.write_now()
    h.service.start_learning()
    settle(0.1)
    assert WRITE_REFUSED_EN in h.texts() and LEARN_REFUSED_EN in h.texts()


def test_a_click_queued_before_the_installation_does_not_start_afterwards(harness, monkeypatch, tmp_path):
    """Klick in der Warteschlange: der Klick wartet hinter einem laufenden Status; die Sperre
    kommt, bevor er dran ist — die Installation gewinnt."""
    h, _paths = _ready(harness, monkeypatch, tmp_path)
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.status_block = threading.Event()
    h.service.retry()
    assert wait_until(lambda: h.service._job_action == "status")
    h.service.write_now()                 # wartet in der Warteschlange
    token = h.service.begin_install()
    assert token is not None, "ein lesender Status haelt die Installation nicht auf"
    h.fake.status_block.set()
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    settle(0.1)
    assert h.fake.count("write") == 0
    assert h.texts().count(WRITE_REFUSED) == 1


def test_a_running_blocked_job_keeps_the_installation_from_starting(harness, monkeypatch, tmp_path):
    h, _paths = _ready(harness, monkeypatch, tmp_path)
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.write_block = threading.Event()
    h.service.write_now()
    assert wait_until(lambda: h.service._job_action == "write")
    assert h.service.begin_install() is None
    assert not h.service.install_running()
    h.fake.write_block.set()
    assert wait_until(lambda: h.idle())
    assert h.service.begin_install() is not None


def test_an_automatic_write_waits_silently_and_runs_after_the_installation(harness, monkeypatch, tmp_path):
    h, paths = _ready(harness, monkeypatch, tmp_path, cfg={"autocue_auto_write": True})
    token = h.service.begin_install()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    settle(0.2)
    assert h.fake.count("write") == 0
    assert WRITE_REFUSED not in h.texts(), "automatisch: still"
    h.service.release_install(token)      # Installation zu Ende
    assert wait_until(lambda: h.fake.count("write") == 1, 5)
    assert h.fake.last("write")["paths"] == [str(p) for p in paths]


def test_automatic_learning_waits_silently_and_runs_after_the_installation(harness, monkeypatch):
    h = harness()
    h.fake.launch_pid = 4242
    h.fake.status_docs = [status_doc([], learning=_learning()),
                          status_doc([], learning=_learning("laeuft", due=False, pid=4242))]
    token = h.service.begin_install()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    settle(0.2)
    assert h.fake.count("lernen") == 0 and LEARN_REFUSED not in h.texts()
    h.service.release_install(token)
    assert wait_until(lambda: h.fake.count("lernen") == 1, 5)


def test_learn_now_during_an_installation_is_refused_with_one_line(harness, monkeypatch):
    h = harness(cfg={"autocue_auto_learn": False})
    h.fake.launch_pid = 4242
    h.fake.status_docs = [status_doc([], learning=_learning())]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.begin_install()
    before = len(h.logs)
    h.service.start_learning()
    settle(0.1)
    assert h.fake.count("lernen") == 0
    assert h.logs[before:] == [(LEARN_REFUSED, "")]


def test_reading_jobs_and_undo_still_run_during_an_installation(harness, monkeypatch, tmp_path):
    h, _paths = _ready(harness, monkeypatch, tmp_path)
    h.fake.status_docs = [status_doc([], runs=[{"run": "20261121-111714", "undoable": 2, "written": 2,
                                                "origin": "musicautomate"}])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.begin_install()
    h.service.retry()
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    h.service.undo_run("20261121-111714")
    assert wait_until(lambda: h.fake.count("undo") == 1 and h.idle())
    h.service.set_setup_open(True)
    assert wait_until(lambda: h.fake.count("lernstand") >= 1 and h.idle())
    assert not any("installiert wird" in text for text in h.texts())


def test_a_device_check_of_the_dialog_waits_and_runs_after_the_installation(harness, monkeypatch):
    h = harness(fake=DeviceBridge())
    answers = []
    h.service.setup_result.connect(lambda action, payload: answers.append(action))
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    token = h.service.begin_install()
    assert h.service.run_setup_job("device_check") is True   # angenommen, aber zurueckgestellt
    settle(0.2)
    assert h.fake.count("device_check") == 0 and answers == []
    h.service.release_install(token)
    assert wait_until(lambda: answers == ["device_check"], 5)
    assert h.fake.count("device_check") == 1


def test_a_second_installation_is_refused_while_one_runs(harness, monkeypatch):
    # beide Einrichtungsfenster installieren in dieselbe Python-Umgebung
    h = harness()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    first = h.service.begin_install()
    assert first is not None
    assert h.service.install_blocker() == "installation"
    assert h.service.begin_install() is None
    h.service.release_install(object())   # fremdes Zeichen: zaehlt nicht
    settle(0.05)
    assert h.service.install_running()
    h.service.release_install(first)
    assert wait_until(lambda: not h.service.install_running())
    assert h.service.install_blocker() is None
    second = h.service.begin_install()
    assert second is not None
    h.service.release_install(second)


def test_quitting_the_app_during_an_installation_starts_nothing_afterwards(harness, monkeypatch, tmp_path):
    h, _paths = _ready(harness, monkeypatch, tmp_path, cfg={"autocue_auto_write": True})
    token = h.service.begin_install()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.stop()
    h.service.release_install(token)      # der Installer endet nach dem Beenden
    settle(0.2)
    assert h.fake.count("write") == 0
    assert not h.service.install_running()


def test_the_release_also_works_from_a_worker_thread(harness, monkeypatch):
    h = harness()
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    token = h.service.begin_install()
    worker = threading.Thread(target=h.service.release_install, args=(token,))
    worker.start()
    worker.join(5)
    assert wait_until(lambda: not h.service.install_running())


def test_a_finished_job_no_longer_blocks_once_its_answer_is_delivered(harness, monkeypatch):
    """Stufe fein2: Anlass — zwei Laeufe der
    ganzen Suite scheiterten in verschiedenen Dialogtests, die direkt nach dem
    Ende der Geraetepruefung installieren. Ursache — der Dienst leert _job erst,
    wenn der Thread des Auftrags endet (_on_job_finished); die Antwort
    (setup_result) kommt vorher. Dazwischen meldete install_blocker() noch
    device_check, obwohl der autocue-Prozess schon beendet war, und der Klick
    wurde abgelehnt. Absicht: sobald die Antwort eines Auftrags ausgewertet
    wird, haelt er keine Installation mehr auf."""
    h = harness(fake=DeviceBridge())
    seen = []

    def on_answer(action, payload):
        blocker = h.service.install_blocker()   # vor der eigenen Sperre fragen
        token = h.service.begin_install()
        seen.append((action, blocker, token is not None))
        if token is not None:
            h.service.release_install(token)

    h.service.setup_result.connect(on_answer)
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.service.run_setup_job("device_check") is True
    assert wait_until(lambda: seen, 5)
    assert h.service._job is not None or h.idle()   # (der Thread darf noch laufen)
    assert seen == [("device_check", None, True)]


# ---------------------------------------------------------------------------
# Dialog: jeder Weg, auf dem die Sperre faellt
# ---------------------------------------------------------------------------

class Gate:
    """Nachgestellter Installer: bleibt in jeder Phase stehen, bis der Test
    ihn weiterlaesst; meldet, wann er wirklich zu Ende ist."""

    def __init__(self, *, result=None, raise_exc=None, linger_after_cancel=True):
        self.go_install = threading.Event()
        self.finish = threading.Event()
        self.in_download = threading.Event()
        self.in_install = threading.Event()
        self.cancel_seen = threading.Event()
        self.ended = threading.Event()
        self.result = result
        self.raise_exc = raise_exc
        self.linger = linger_after_cancel

    def __call__(self, specs, plan, on_line, on_phase, cancel_check):
        try:
            on_phase(rules.PHASE_DOWNLOAD)
            self.in_download.set()
            while not self.go_install.is_set():
                if cancel_check():
                    self.cancel_seen.set()
                    if self.linger:
                        self.finish.wait(10)   # das Laden endet erst etwas spaeter
                    return rules.InstallResult(False, rules.PHASE_DOWNLOAD, None, [], cancelled=True)
                threading.Event().wait(0.01)
            on_phase(rules.PHASE_INSTALL)
            self.in_install.set()
            self.finish.wait(10)
            if self.raise_exc is not None:
                raise self.raise_exc
            return self.result or rules.InstallResult(True, rules.PHASE_INSTALL, 0, ["Successfully installed"])
        finally:
            self.ended.set()


def _open(s, installer, ffmpeg=None):
    s.envs = [env(missing=("scipy",))]
    if s.service is None:
        s.start()
    d = dlg_mod.AutoCueSetupDialog(
        s.service, "", None, config=s.cfg, env_probe=s.probe, installer=installer,
        ffmpeg_installer=ffmpeg or (lambda log: "C:/tools/ffmpeg.exe"),
        folder_picker=lambda parent, start: None, ask=s.ask, clock=lambda: datetime(2026, 12, 4, 12, 0, 0))
    s.dialogs.append(d)
    d.show()
    # Die Knoepfe warten auf die eigene Geraetepruefung des Dialogs (Stufe fein2)
    assert wait_until(lambda: d._env is not None and d._device_checked and d._running is None, 30)
    return d


def _locked(s):
    return s.service.install_running()


def test_the_lock_is_set_in_the_same_pass_and_held_through_both_phases_until_success(s):
    gate = Gate()
    d = _open(s, gate)
    d._install_btn.click()
    assert _locked(s), "gesetzt, bevor der Installer-Auftrag startet"
    assert gate.in_download.wait(5)
    assert wait_until(lambda: d._install_phase == rules.PHASE_DOWNLOAD) and _locked(s)
    gate.go_install.set()
    assert gate.in_install.wait(5)
    assert wait_until(lambda: d._install_phase == rules.PHASE_INSTALL) and _locked(s)
    gate.finish.set()
    assert wait_until(lambda: d._install_phase is None, 5)
    assert wait_until(lambda: not _locked(s), 5)
    assert d._install_hint.text().startswith("Installiert.")


@pytest.mark.parametrize("case", ["fehlschlag", "ausnahme"])
def test_the_lock_falls_after_a_failure_and_after_an_exception_in_the_installer(s, case):
    if case == "fehlschlag":
        gate = Gate(result=rules.InstallResult(False, rules.PHASE_INSTALL, 1, ["ERROR: kaputt"]))
    else:
        gate = Gate(raise_exc=RuntimeError("pip weg"))
    d = _open(s, gate)
    d._install_btn.click()
    gate.go_install.set()
    assert gate.in_install.wait(15)
    assert _locked(s)
    gate.finish.set()
    assert gate.ended.wait(15)
    assert wait_until(lambda: not _locked(s), 15)
    assert wait_until(lambda: d._install_phase is None, 15)


def test_cancelling_the_download_releases_only_when_the_installer_has_ended(s):
    gate = Gate()
    d = _open(s, gate)
    d._install_btn.click()
    assert gate.in_download.wait(5)
    d._cancel_install_btn.click()
    assert gate.cancel_seen.wait(5)
    settle(0.1)
    assert _locked(s), "der Installer laeuft noch"
    gate.finish.set()
    assert wait_until(lambda: not _locked(s), 5)


def test_closing_the_window_during_the_download_releases_when_the_installer_has_ended(s):
    gate = Gate()
    d = _open(s, gate)
    d._install_btn.click()
    assert gate.in_download.wait(5)
    d.reject()                            # schliesst (versteckt) und bricht das Laden ab
    assert not d.isVisible()
    assert gate.cancel_seen.wait(5)
    settle(0.1)
    assert _locked(s), "nicht schon beim Schliessen"
    gate.finish.set()
    assert wait_until(lambda: not _locked(s), 5)


def test_a_deleted_dialog_still_releases_the_lock(s):
    gate = Gate()
    d = _open(s, gate)
    d._install_btn.click()
    assert gate.in_download.wait(5)
    d.reject()
    s.dialogs.remove(d)
    timer = threading.Timer(0.3, gate.finish.set)
    timer.start()
    d.deleteLater()                       # der Pool des Dialogs wartet beim Loeschen auf den Installer
    settle(0.1)
    assert wait_until(lambda: gate.ended.is_set() and not _locked(s), 5)
    timer.join(5)


def test_dispose_releases_the_lock(s):
    gate = Gate(linger_after_cancel=False)
    d = _open(s, gate)
    d._install_btn.click()
    assert gate.in_download.wait(5)
    d.dispose()
    assert gate.ended.is_set()
    assert wait_until(lambda: not _locked(s), 5)


def test_the_ffmpeg_installation_holds_the_lock_until_it_has_ended(s):
    s.envs = [env(ffmpeg=False)]
    release = threading.Event()
    ended = threading.Event()

    def slow_ffmpeg(log):
        release.wait(10)
        ended.set()
        return "C:/tools/ffmpeg.exe"

    s.start()
    d = dlg_mod.AutoCueSetupDialog(
        s.service, "", None, config=s.cfg, env_probe=s.probe, installer=Gate(), ffmpeg_installer=slow_ffmpeg,
        folder_picker=lambda parent, start: None, ask=s.ask, clock=lambda: datetime(2026, 12, 4, 12, 0, 0))
    s.dialogs.append(d)
    d.show()
    assert wait_until(lambda: d._env is not None, 10)
    d._install_ffmpeg()
    assert _locked(s)
    settle(0.1)
    assert _locked(s)
    release.set()
    assert ended.wait(5)
    assert wait_until(lambda: not _locked(s) and not d._ffmpeg_running, 5)


def test_busy_is_checked_after_the_question_and_right_before_the_lock(s, monkeypatch):
    """Rueckfrage vor der Sperre: Die Rueckfrage "torch ersetzen?" ist modal und laesst die
    Ereignisschleife laufen — prueft _install vorher, kann waehrenddessen ein
    Bau beginnen. Absicht: erst fragen, dann im selben Durchlauf pruefen und
    sperren."""
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "kein_cuda_build")
    installed = []
    d = s.open(installer=lambda *a: installed.append(a) or rules.InstallResult(True, rules.PHASE_INSTALL, 0))
    assert wait_until(lambda: d._device_checked, 10)

    def ask_while_a_build_starts(parent, title, text):
        service = s.service
        service._set_snapshot(replace(service.snapshot(), learning={"state": "laeuft", "auto": False}))
        return True

    d._ask = ask_while_a_build_starts
    d._install_btn.click()
    settle(0.1)
    assert installed == [] and not _locked(s)
    assert d._install_hint.text() == BUSY


# ---------------------------------------------------------------------------
# Stufe fein2: Knoepfe und Hinweise waehrend der Sperre
# ---------------------------------------------------------------------------

DEVICE_BUSY = "Während Auto-Cue das Gerät prüft, wird nichts installiert – danach erneut versuchen."
LEARN_BUSY = "Während Auto-Cue prüft, ob neu gelernt wird, wird nichts installiert – danach erneut versuchen."
FFMPEG_RUNNING = "Installiere ffmpeg …"


def test_the_install_buttons_wait_for_the_dialogs_own_device_check(s, monkeypatch):
    """Stufe fein2: Anlass — direkt nach dem Oeffnen laeuft
    die Geraetepruefung des Dialogs (geraet laedt torch, also gesperrt); ein
    Klick auf "Fehlendes installieren" bzw. "ffmpeg installieren" zeigte
    "Während Auto-Cue arbeitet (Bau, Cues setzen) …", obwohl weder ein Bau noch
    Cues setzen lief, und installierte nichts. Ursache — die Knoepfe blieben
    aktiv, obwohl der Dialog selbst den sperrenden Auftrag laufen liess.
    Absicht: solange die eigene Geraetepruefung laeuft, sind beide Knoepfe
    gesperrt (die Zeile "Gerät: wird geprüft …" und der Tooltip sagen warum);
    danach geht die Installation mit einem Klick durch."""
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "geraet:3")
    s.envs = [env(missing=("scipy",), ffmpeg=False)]
    d = s.open()
    assert wait_until(lambda: d._running == "device_check" and s.service._job_action == "device_check", 30)
    assert shown(d._install_btn) and not d._install_btn.isEnabled()
    assert shown(d._ffmpeg_btn) and not d._ffmpeg_btn.isEnabled()
    assert d._install_btn.toolTip() == DEVICE_BUSY and d._ffmpeg_btn.toolTip() == DEVICE_BUSY
    assert d._device_value.text() == "wird geprüft …"
    d._install_btn.click()
    settle(0.1)
    assert s.installed == [] and d._install_hint.text() != BUSY
    assert wait_until(lambda: d._device_checked and d._running is None, 30)
    assert d._install_btn.isEnabled() and d._ffmpeg_btn.isEnabled()
    assert d._install_btn.toolTip() == "" and d._ffmpeg_btn.toolTip() == ""
    d._install_btn.click()
    assert wait_until(lambda: len(s.installed) == 1 and d._install_phase is None, 5)
    assert [rules.requirement_name(x) for x in s.installed[0][0]] == ["scipy"]
    assert d._install_hint.text().startswith("Installiert.")


def test_a_refusal_during_the_device_check_names_the_device_check(s, monkeypatch):
    """Stufe fein2: wird die Installation trotzdem angestossen,
    waehrend die Geraetepruefung laeuft (der Knopf war im selben Augenblick
    noch frei), nennt der Hinweis die Geraetepruefung statt eines Baus."""
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "geraet:3")
    s.envs = [env(missing=("scipy",))]
    d = s.open()
    assert wait_until(lambda: s.service._job_action == "device_check", 30)
    d._install()
    assert s.installed == [] and not _locked(s)
    assert d._install_hint.text() == DEVICE_BUSY


def test_a_refusal_hint_still_holds_after_the_device_check_has_ended(s, monkeypatch):
    """Stufe fein2: Anlass — der Hinweis einer
    abgelehnten Installation bleibt stehen, bis der naechste Klick ihn
    ersetzt; "Auto-Cue prüft gerade das Gerät – danach kann installiert
    werden." stand so auch nach dem Ende der Pruefung noch da. Absicht: der
    Text sagt nur, was auch danach noch stimmt — wie "Während Auto-Cue
    arbeitet (Bau, Cues setzen), wird nichts installiert."."""
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "geraet:3")
    s.envs = [env(missing=("scipy",))]
    d = s.open()
    assert wait_until(lambda: s.service._job_action == "device_check", 30)
    d._install()
    assert s.installed == [] and not _locked(s)
    assert wait_until(lambda: d._device_checked and d._running is None, 30)
    assert d._install_hint.text() == DEVICE_BUSY
    for text in (DEVICE_BUSY, LEARN_BUSY):
        assert "gerade" not in text
        assert text.startswith("Während Auto-Cue ") and text.endswith(
            "wird nichts installiert – danach erneut versuchen.")


class _LearnBridge(DeviceBridge):
    """geraet meldet das CPU-torch (Rueckfrage "torch ersetzen?"); lernen
    --auto haengt, bis der Test es freigibt."""

    def __init__(self):
        super().__init__()
        self.learn_block = threading.Event()

    def device_check(self, cfg, *, work_dir, cancel_check=None, **kw):
        self._record("device_check")
        return bridge.BridgeResult(True, "ok", 0, make_doc("geraet", device="cpu", problem="kein_cuda_build",
                                                           torch="2.15.0+cpu", cuda_build=None, gpu=None),
                                   command="geraet")

    def launch_learning(self, cfg, **kw):
        self.learn_block.wait(10)
        return super().launch_learning(cfg, **kw)


def test_a_running_learning_check_is_named_and_refused_before_the_torch_question(harness, monkeypatch):
    """Stufe fein2: Anlass — laeuft "lernen --auto" (gesperrt,
    weil es einen Bau starten kann), nannte die Ablehnung "Bau, Cues setzen",
    und bei einem torch-Wechsel kam sie erst, nachdem der Nutzer "torch
    ersetzen?" schon mit Ja beantwortet hatte. Absicht: der Hinweis nennt den
    laufenden Auftrag, und laeuft er schon vor der Rueckfrage, wird gar nicht
    erst gefragt."""
    fake = _LearnBridge()
    h = harness(fake=fake)
    fake.launch_pid = 4242
    geraet = [rules.FEATURE_DEVICE]
    fake.status_docs = [status_doc([], learning=_learning(due=False), features=geraet),
                        status_doc([], learning=_learning(), features=geraet)]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    asked, installed = [], []
    d = dlg_mod.AutoCueSetupDialog(
        h.service, "", None, config=Cfg(h.cfg), env_probe=lambda cfg: env(),
        installer=lambda *a: installed.append(a) or rules.InstallResult(True, rules.PHASE_INSTALL, 0),
        ffmpeg_installer=lambda log: "C:/tools/ffmpeg.exe", folder_picker=lambda parent, start: None,
        ask=lambda parent, title, text: asked.append(text) or True,
        clock=lambda: datetime(2026, 12, 4, 12, 0, 0))
    try:
        d.show()
        assert wait_until(lambda: d._device_checked and d._running is None, 30)
        assert d._install_btn.isEnabled()
        h.service.retry()                     # der naechste Status ist faellig: lernen --auto startet
        assert wait_until(lambda: h.service._job_action == "lernen", 5)
        d._install_btn.click()
        settle(0.1)
        assert asked == [] and installed == [] and not h.service.install_running()
        assert d._install_hint.text() == LEARN_BUSY
        fake.learn_block.set()
        assert wait_until(h.idle, 5)
    finally:
        fake.learn_block.set()
        d.dispose()
        d.hide()
        d.deleteLater()
        settle(0.05)


def test_the_ffmpeg_installation_replaces_an_old_refusal_with_its_own_text(s, monkeypatch):
    """Stufe fein2: Anlass — nach einer Ablehnung blieb waehrend
    der ganzen ffmpeg-Installation "… wird nichts installiert." stehen.
    Ursache — _install_ffmpeg setzte nach der Sperre keinen eigenen Hinweis
    (anders als _install mit "Lade Pakete …"). Absicht: waehrend ffmpeg
    wirklich installiert wird, steht "Installiere ffmpeg …"."""
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "geraet:3")
    s.envs = [env(ffmpeg=False)]
    release = threading.Event()

    def slow_ffmpeg(log):
        release.wait(10)
        return "C:/tools/ffmpeg.exe"

    s.start()
    d = dlg_mod.AutoCueSetupDialog(
        s.service, "", None, config=s.cfg, env_probe=s.probe, installer=Gate(), ffmpeg_installer=slow_ffmpeg,
        folder_picker=lambda parent, start: None, ask=s.ask, clock=lambda: datetime(2026, 12, 4, 12, 0, 0))
    s.dialogs.append(d)
    d.show()
    try:
        assert wait_until(lambda: s.service._job_action == "device_check", 30)
        d._install_ffmpeg()                   # abgelehnt: die Geraetepruefung laeuft
        assert not d._ffmpeg_running and d._install_hint.text() == DEVICE_BUSY
        assert wait_until(lambda: d._device_checked and d._running is None, 30)
        d._ffmpeg_btn.click()
        assert d._ffmpeg_running and _locked(s)
        assert d._install_hint.text() == FFMPEG_RUNNING
    finally:
        release.set()
    assert wait_until(lambda: not d._ffmpeg_running and not _locked(s), 5)
    assert d._install_hint.text().startswith("ffmpeg installiert.")


def test_the_ffmpeg_running_text_in_english(s, monkeypatch):
    monkeypatch.setattr(i18n, "_current_language", "en")
    assert i18n.t(FFMPEG_RUNNING) == "Installing ffmpeg …"
    assert i18n.t(DEVICE_BUSY) == "Nothing is installed while Auto-Cue is checking the device – try again afterwards."
    assert i18n.t(LEARN_BUSY) == ("Nothing is installed while Auto-Cue is checking whether to learn again – "
                                  "try again afterwards.")
    for text in (DEVICE_BUSY, LEARN_BUSY):
        assert "right now" not in i18n.t(text)
