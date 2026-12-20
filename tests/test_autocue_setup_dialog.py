"""Einrichtungs-Dialog von Auto-Cue offscreen gegen die Attrappe.

Anlass: Auto-Cue soll auf jedem Rechner einrichtbar sein — Voraussetzungen
pruefen und installieren, Library pruefen, eigenes Modell bauen, Ergebnis
ansehen und einschalten. Ohne den Dialog gab es dafuer nur eine Logzeile ("noch nicht
enthalten"). Regel (04.12.2026): der Satz "Training ohne
Grafikkarte wird nicht empfohlen." steht immer sichtbar in Schritt 1, und ohne
eigenes Haekchen startet nie ein Bau auf dem Prozessor.

Aufbau: der ECHTE AutoCueService (bridge=None -> core.autocue_bridge) ruft
die Attrappe tests/fake_autocue (Steuerung ueber FAKE_AUTOCUE_*). Die
Pruefung der Voraussetzungen (find_spec, nvidia-smi), pip und ffmpeg sind
ersetzt — kein Test startet pip oder nvidia-smi oder laedt etwas.
"""

from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtWidgets import QWidget

from musicautomate.core import autocue_setup as rules
from musicautomate.core import i18n
from musicautomate.gui.widgets import autocue_setup_dialog as dlg_mod
from musicautomate.gui.widgets.autocue_service import AutoCueService
from tests.test_autocue_service import _german, app, settle, wait_until  # noqa: F401  (Fixtures)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
SENTENCE = "Training ohne Grafikkarte wird nicht empfohlen."
RTX_TEST = rules.GpuCard("NVIDIA Testkarte 16 GB", (12, 0), "590.00", 16384)
ALL = rules.package_names()


def env(python=(3, 13, 1), missing=(), ffmpeg=True, cards=(RTX_TEST,)):
    return rules.Environment(python=tuple(python), missing=tuple(missing), ffmpeg=ffmpeg, cards=tuple(cards))


class Cfg(dict):
    """Config-Ersatz: get/set/save wie core.config.Config."""

    saves = 0

    def set(self, key, value):
        self[key] = value

    def save(self):
        self.saves += 1


class Setup:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp = tmp_path
        self.mp = monkeypatch
        for name in list(os.environ):
            if name.startswith("FAKE_AUTOCUE_"):
                monkeypatch.delenv(name)
        monkeypatch.delenv("MUSICAUTOMATE_NO_AUTOCUE", raising=False)
        monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
        monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
        monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "*")
        monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "3")
        self.lib = tmp_path / "Musik"
        self.lib.mkdir()
        self.cfg = Cfg(autocue_enabled=False, autocue_dir=str(FAKE_DIR), library_dir=str(self.lib))
        self.envs = [env()]
        self.installed = []
        self.asked = []
        self.answer = True
        self.picked = None
        self.service = None
        self.dialogs = []

    def tracks(self, n, marker=b"FAKE:CUES"):
        for i in range(n):
            (self.lib / f"Artist - Track {i}.mp3").write_bytes(marker)

    def probe(self, cfg):
        return self.envs[0] if len(self.envs) == 1 else self.envs.pop(0)

    def installer(self, specs, plan, on_line, on_phase, cancel_check):
        self.installed.append((list(specs), plan))
        on_phase(rules.PHASE_DOWNLOAD)
        on_line("Saved numpy")
        on_phase(rules.PHASE_INSTALL)
        on_line("Successfully installed")
        return rules.InstallResult(True, rules.PHASE_INSTALL, 0, ["Successfully installed"])

    def ask(self, parent, title, text):
        self.asked.append(text)
        return self.answer

    def start(self):
        self.service = AutoCueService(config=lambda: self.cfg, work_dir=self.tmp / "work",
                                      serato_probe=lambda: [])
        self.service.LEARN_POLL_DIALOG_MS = 100
        self.service.LEARN_POLL_MS = 100
        self.service.start()
        return self.service

    def open(self, step="", *, installer=None, start=True):
        if self.service is None and start:
            self.start()
        d = dlg_mod.AutoCueSetupDialog(self.service, step, None, config=self.cfg, env_probe=self.probe,
                                       installer=installer or self.installer,
                                       ffmpeg_installer=lambda log: "C:/tools/ffmpeg.exe",
                                       folder_picker=lambda parent, start: self.picked, ask=self.ask,
                                       clock=lambda: datetime(2026, 12, 4, 12, 0, 0))
        self.dialogs.append(d)
        d.show()
        return d

    def dispose(self):
        for d in self.dialogs:
            d.dispose()
            d.hide()
            d.deleteLater()
        if self.service is not None:
            self.service.stop()
            wait_until(lambda: self.service._job is None, 5)
            self.service.deleteLater()
        settle(0.05)


@pytest.fixture
def s(app, tmp_path, monkeypatch):
    found = Setup(tmp_path, monkeypatch)
    yield found
    found.dispose()


def shown(widget):
    return widget.isVisibleTo(widget.window())


def idle(d):
    return d._running is None and not d._queue and not d._env_running


def launch(s):
    """Einen Bau an der Attrappe vorbei am Dialog starten (wie ein Bau vor
    dem Oeffnen bzw. vor einem Neustart der App)."""
    from musicautomate.core import autocue_bridge as bridge
    work = s.tmp / "work"
    assert bridge.setup_apply(s.cfg, str(s.lib), work_dir=work).ok
    assert bridge.launch_training(s.cfg, work_dir=work).ok


def at_step_2_ready(s, d):
    assert wait_until(lambda: d._env is not None and d._device_checked, 10)
    d._next_btn.click()
    assert d.step() == dlg_mod.STEP_LIBRARY
    assert wait_until(lambda: d._verdict is not None, 15), d._verdict_label.text()


# ---------------------------------------------------------------------------
# Schritt 1: Pflichtsatz, Voraussetzungen, Installation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("state", [env(), env(python=(3, 12, 4)), env(missing=ALL), env(cards=())])
def test_the_mandatory_sentence_is_always_visible_in_step_1(s, state):
    s.envs = [state]
    d = s.open()
    assert wait_until(lambda: d._env is not None)
    assert d.step() == dlg_mod.STEP_PREREQ
    assert d._gpu_sentence.text() == SENTENCE and shown(d._gpu_sentence)
    assert d._gpu_sentence.font().bold()
    reason = d._stack.currentWidget().widget().findChildren(type(d._gpu_sentence))
    assert any("NVIDIA-Grafikkarte" in label.text() and "andere Grafikkarten" in label.text() for label in reason)


def test_the_mandatory_sentence_in_english(s):
    i18n._current_language = "en"
    d = s.open()
    assert d._gpu_sentence.text() == "Training without a graphics card is not recommended."
    assert d.windowTitle() == "Set up Auto-Cue"


def test_everything_present_checks_the_device_and_allows_next(s):
    d = s.open()
    assert wait_until(lambda: d._device_checked, 10)
    assert d._python_value.text() == "Python 3.13.1"
    assert d._packages_value.text() == "alle vorhanden"
    assert d._cards_value.text() == "NVIDIA Testkarte 16 GB – 16,0 GB Grafikspeicher, Treiber 590.00"
    assert d._device_value.text() == "Bau nutzt die Grafikkarte NVIDIA Testkarte 12 GB"
    assert not shown(d._install_btn) and d._next_btn.isEnabled()
    assert d._step_label.text() == "Schritt 1 von 4: Voraussetzungen"


def test_too_old_python_explains_instead_of_a_button(s):
    s.envs = [env(python=(3, 12, 4), missing=ALL)]
    d = s.open()
    assert wait_until(lambda: d._env is not None)
    settle(0.3)
    assert "Auto-Cue braucht Python 3.13 oder neuer" in d._python_value.text()
    assert not shown(d._install_btn) and not d._next_btn.isEnabled()
    assert d._device_value.text() == "nicht prüfbar – Auto-Cue braucht Python 3.13 oder neuer"
    assert "device_check" not in [a for a, _ in d._queue] and d._running is None


def test_missing_packages_install_with_graphics_card_support(s):
    s.envs = [env(missing=ALL), env()]
    d = s.open()
    assert wait_until(lambda: d._env is not None)
    assert d._device_value.text() == "noch nicht prüfbar – wird nach der Installation geprüft"
    assert not d._next_btn.isEnabled()  # numpy/mutagen fehlen: Schritt 2 gesperrt (autocue nicht startbar)
    assert shown(d._install_btn) and d._install_btn.isEnabled()
    assert d._install_btn.text() == "Fehlendes installieren (mit Grafikkarten-Unterstützung, lädt rund 2 GB)"
    assert shown(d._size_hint) and "04.12.2026" in d._size_hint.text()
    assert not shown(d._cpu_install_box)
    d._install_btn.click()
    assert wait_until(lambda: s.installed and d._install_phase is None and d._device_checked, 10)
    specs, plan = s.installed[0]
    assert sorted(specs) == sorted(rules.REQUIREMENTS) and specs[-1] == "torch>=2.5"
    assert plan.variant == rules.VARIANT_NEW
    assert "Saved numpy" in d._pip_log.toPlainText()
    assert "Kein Neustart der App nötig" in d._install_hint.text()
    assert d._device_value.text().startswith("Bau nutzt die Grafikkarte")
    assert d._next_btn.isEnabled()


def test_without_a_card_the_cpu_install_needs_the_checkbox(s):
    s.envs = [env(missing=("torch",), cards=())]
    d = s.open()
    assert wait_until(lambda: d._env is not None)
    assert d._cards_value.text() == "keine NVIDIA-Grafikkarte gefunden"
    assert d._install_btn.text() == "Fehlendes installieren (ohne Grafikkarte – nicht empfohlen)"
    assert shown(d._cpu_install_box)
    assert d._cpu_install_box.text() == "Trotzdem ohne Grafikkarte bauen (nicht empfohlen)"
    assert not d._install_btn.isEnabled()
    d._install_btn.click()
    settle(0.1)
    assert s.installed == []
    d._cpu_install_box.setChecked(True)
    assert d._install_btn.isEnabled()
    d._install_btn.click()
    assert wait_until(lambda: s.installed, 5)
    assert s.installed[0][1].variant == rules.VARIANT_CPU


def test_replacing_a_cpu_torch_asks_first(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "kein_cuda_build")
    d = s.open()
    assert wait_until(lambda: d._device_checked, 10)
    assert d._device_value.text() == ("Bau würde OHNE Grafikkarte laufen: Das installierte torch ist die Variante "
                                      "ohne Grafikkarten-Unterstützung.")
    assert d._install_btn.text() == ("Grafikkarten-Unterstützung installieren (ersetzt das vorhandene torch, lädt "
                                     "rund 2 GB)")
    s.answer = False
    d._install_btn.click()
    settle(0.1)
    assert len(s.asked) == 1 and "ersetzt" in s.asked[0] and s.installed == []
    s.answer = True
    d._install_btn.click()
    assert wait_until(lambda: s.installed, 5)
    assert s.installed[0][0] == ["torch>=2.5"] and s.installed[0][1].replaces


def test_closing_is_refused_while_installing_and_download_can_be_cancelled(s):
    s.envs = [env(missing=("scipy",))]
    release = threading.Event()
    phase2 = threading.Event()

    def slow(specs, plan, on_line, on_phase, cancel_check):
        on_phase(rules.PHASE_DOWNLOAD)
        while not cancel_check():
            if release.is_set():
                on_phase(rules.PHASE_INSTALL)
                phase2.set()
                release.clear()
                release.wait(5)
                return rules.InstallResult(True, rules.PHASE_INSTALL, 0)
            threading.Event().wait(0.01)
        return rules.InstallResult(False, rules.PHASE_DOWNLOAD, None, [], cancelled=True)

    d = s.open(installer=slow)
    assert wait_until(lambda: d._env is not None)
    d._install_btn.click()
    assert wait_until(lambda: d._install_phase == rules.PHASE_DOWNLOAD)
    assert shown(d._cancel_install_btn) and d._cancel_install_btn.isEnabled()
    d._cancel_install_btn.click()
    assert wait_until(lambda: d._install_phase is None, 5)
    assert d._install_hint.text() == "Laden abgebrochen – es wurde nichts installiert."
    # Phase 2: nicht abbrechbar, Fenster bleibt offen
    d._install_btn.click()
    assert wait_until(lambda: d._install_phase == rules.PHASE_DOWNLOAD)
    release.set()
    assert wait_until(lambda: d._install_phase == rules.PHASE_INSTALL, 5)
    assert not d._cancel_install_btn.isEnabled() and not d._close_btn.isEnabled()
    d.close()
    settle(0.05)
    assert d.isVisible() and "nicht mehr abbrechbar" in d._status.text()
    release.set()
    assert wait_until(lambda: d._install_phase is None, 5)
    d.close()
    assert not d.isVisible()


def test_no_installation_while_a_build_runs(s, monkeypatch):
    s.envs = [env(missing=("scipy",))]
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "50")
    s.start()
    launch(s)
    d = s.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_BUILD, 10)
    d._show(dlg_mod.STEP_PREREQ)
    # Die Knoepfe warten auf die eigene Geraetepruefung (Stufe fein2)
    assert wait_until(lambda: d._env is not None and d._device_checked and d._running is None, 30)
    d._install_btn.click()
    settle(0.1)
    assert s.installed == [] and "wird nichts installiert" in d._install_hint.text()


def test_unknown_device_without_geraet_1(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_UNKNOWN", "geraet")
    s.tracks(8)
    d = s.open()
    assert wait_until(lambda: d._device_checked, 10)
    assert d._device_value.text() == "unbekannt – ob eine Grafikkarte genutzt wird, zeigt sich erst beim Bau"
    at_step_2_ready(s, d)
    d._next_btn.click()
    assert d.step() == dlg_mod.STEP_BUILD
    assert not shown(d._cpu_frame) and shown(d._device_unknown)
    assert "zeigt sich erst beim Bau" in d._device_unknown.text() and SENTENCE in d._device_unknown.text()
    d._machine_box.setChecked(True)
    assert d._start_btn.isEnabled()  # kein Haekchen verlangt (unbekannt)


# ---------------------------------------------------------------------------
# Schritt 2: Library
# ---------------------------------------------------------------------------

def test_library_check_lists_the_numbers(s):
    s.tracks(8)
    (s.lib / "x.flac").write_bytes(b"")
    d = s.open()
    at_step_2_ready(s, d)
    text = d._library_lines.text()
    for part in ("8 MP3s", "davon 8 von Serato analysiert", "davon 8 mit Hot Cues", "davon 8 Lernbeispiele",
                 "1 Datei in einem anderen Format (flac 1) bleibt außen vor – Auto-Cue kann nur MP3"):
        assert part in text
    assert d._verdict_label.text() == "Die Library ist bereit: 8 Lernbeispiele."
    assert d._next_btn.isEnabled()
    assert d._step_label.text() == "Schritt 2 von 4: Library prüfen"


def test_too_few_examples(s):
    s.tracks(1)
    d = s.open()
    at_step_2_ready(s, d)
    # Mindestzahl wie das echte autocue (Vertrag 3.2: 7; die Attrappe nannte bis zum Zusammenbau 3)
    assert "Zu wenige Lernbeispiele: 1, nötig sind mindestens 7" in d._verdict_label.text()
    assert "nicht gemessen" in d._verdict_label.text()
    assert not d._next_btn.isEnabled()


def test_a_missing_library_offers_another_folder_and_saves_it(s):
    s.tracks(8)
    s.cfg["library_dir"] = str(s.tmp / "gibt-es-nicht")
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    assert d.step() == dlg_mod.STEP_LIBRARY
    assert wait_until(lambda: d._folder_exists is False, 5)
    assert d._folder_hint.text() == "Diesen Ordner gibt es nicht – anderen Ordner wählen."
    assert not d._check_btn.isEnabled()
    s.picked = str(s.lib)
    d._choose_btn.click()
    assert s.cfg["library_dir"] == str(s.lib) and s.cfg.saves == 1
    assert wait_until(lambda: d._verdict is not None, 15)
    assert d._verdict.ready


def test_an_unsuitable_library(s):
    s.cfg["library_dir"] = str(s.tmp)  # enthaelt den Zustandsordner von autocue
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    assert wait_until(lambda: d._verdict is not None, 15)
    assert "anderen Ordner wählen" in d._verdict_label.text()
    assert not d._next_btn.isEnabled()


def test_the_check_can_be_cancelled(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_SLEEP_S", "0.5")
    s.tracks(20)
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    assert wait_until(lambda: d._running == "setup_check", 10)
    assert shown(d._cancel_check_btn)
    d._cancel_check_btn.click()
    assert wait_until(lambda: d._running is None, 10)
    assert d._verdict is None and d._verdict_label.text() == "Prüfung abgebrochen."
    assert not shown(d._cancel_check_btn) and d._check_btn.isEnabled()


def test_an_old_autocue_explains_and_builds_nothing(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    assert wait_until(lambda: d.step() == dlg_mod.PAGE_OLD, 15)
    assert d._old_text.text().startswith("dieses autocue kann kein eigenes Modell bauen")
    assert not shown(d._next_btn) and not shown(d._back_btn)


# ---------------------------------------------------------------------------
# Schritt 3 + 4: Bau und Ergebnis
# ---------------------------------------------------------------------------

def test_build_and_use_the_model(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "6")
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    assert d.step() == dlg_mod.STEP_BUILD
    assert "aus 8 Tracks" in d._confirm_text.text()
    assert not shown(d._cpu_frame)  # mit Grafikkarte kein Haekchen
    assert not d._start_btn.isEnabled()
    d._machine_box.setChecked(True)
    assert d._start_btn.isEnabled()
    d._start_btn.click()
    assert wait_until(lambda: shown(d._progress_box), 15)
    seen = []
    assert wait_until(lambda: seen.append(d._progress_label.text()) or d.step() == dlg_mod.STEP_RESULT, 20)
    assert any("Schritt" in text for text in seen)
    # Die Attrappe baut ohne Angabe auf dem Prozessor (keine_karte): Warnung im Dialog
    assert any("ohne Grafikkarte – nicht empfohlen" in text for text in seen), seen
    result = d._result_lines.text()
    assert "Neues Modell v-" in result or "Neues Modell" in result
    assert "gebaut aus 8 Tracks" in result
    assert shown(d._use_btn) and shown(d._later_btn)
    assert s.cfg["autocue_enabled"] is False
    d._use_btn.click()
    assert wait_until(lambda: s.cfg["autocue_enabled"] is True, 10)
    assert shown(d._next_steps) and "„Cues setzen“" in d._next_steps.text()
    assert wait_until(lambda: not shown(d._use_btn), 10)


def test_use_the_model_then_close_the_dialog_still_switches_on(s, monkeypatch):
    """Zusammenbau 04.12.2026: "Modell verwenden" und
    sofort schliessen (Esc/X, "Spaeter entscheiden" ist dann schon weg). Gewollt:
    der Klick ist eine Entscheidung — modell --verwenden laeuft zu Ende, das
    Modell ist aktiv und Auto-Cue eingeschaltet, auch wenn der Dialog
    inzwischen zu ist (reject bricht nur lesende Pruefungen ab)."""
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "2")
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "modell:0.5")  # verwenden laeuft noch beim Schliessen
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    d._machine_box.setChecked(True)
    d._start_btn.click()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_RESULT and shown(d._use_btn), 30)
    version = d._last(s.service.snapshot())["version"]
    d._use_btn.click()
    assert d._use_pending()
    d.reject()
    assert not d.isVisible()
    assert wait_until(lambda: s.cfg["autocue_enabled"] is True, 15)
    assert wait_until(lambda: not d._use_pending(), 15)
    from musicautomate.core import autocue_bridge as bridge
    status = bridge.status(dict(s.cfg), [], work_dir=s.tmp / "probe", require_enabled=False)
    assert (status.data["model"]["available"], status.data["model"]["version"]) == (True, version)


def test_a_cpu_build_needs_the_second_checkbox(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "keine_karte")
    s.envs = [env(cards=())]
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    assert shown(d._cpu_frame) and d._cpu_frame.title() == SENTENCE
    assert "Keine nutzbare NVIDIA-Grafikkarte gefunden" in d._cpu_reason.text()
    d._machine_box.setChecked(True)
    assert not d._start_btn.isEnabled()
    d._start_btn.click()
    settle(0.2)
    assert d._running is None and not d._queue
    d._cpu_build_box.setChecked(True)
    assert d._start_btn.isEnabled()
    d._start_btn.click()
    assert wait_until(lambda: shown(d._progress_box), 15)
    assert not d._cpu_build_box.isChecked()  # gilt nur fuer diesen einen Start


def test_reopening_while_a_build_runs_shows_step_3(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "50")
    s.start()
    launch(s)
    parent = QWidget()
    try:
        d = dlg_mod.open_setup_dialog(parent, s.service, "")
        s.dialogs.append(d)
        assert wait_until(lambda: d.step() == dlg_mod.STEP_BUILD and shown(d._progress_box), 10)
        assert dlg_mod.open_setup_dialog(parent, s.service, "build") is d
        d.close()
        assert dlg_mod.open_setup_dialog(parent, s.service, "") is d and d.isVisible()
    finally:
        parent.deleteLater()


def test_cancel_a_running_build(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "50")
    s.start()
    launch(s)
    d = s.open(dlg_mod.view.SETUP_STEP_BUILD)
    assert wait_until(lambda: shown(d._progress_box), 10)
    s.answer = False
    d._cancel_build_btn.click()
    settle(0.1)
    assert len(s.asked) == 1 and d._running != "train_cancel" and "train_cancel" not in [a for a, _ in d._queue]
    s.answer = True
    d._cancel_build_btn.click()
    assert wait_until(lambda: "wird beendet …" in d._progress_label.text(), 10)
    assert not d._cancel_build_btn.isEnabled()


@pytest.mark.parametrize("result, text", [
    ("abgebrochen", "Der Bau wurde abgebrochen. Es wurde nichts eingeschaltet."),
    ("fehler:zu_wenig_beispiele", "Es gab zu wenige Tracks mit Cues auf dem Takt"),
])
def test_result_without_a_model(s, monkeypatch, result, text):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_RESULT", result)
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    s.start()
    launch(s)
    d = s.open(dlg_mod.view.SETUP_STEP_RESULT)
    assert d.step() == dlg_mod.STEP_RESULT
    assert wait_until(lambda: text in d._result_lines.text(), 10), d._result_lines.text()
    assert not shown(d._use_btn)
    assert s.cfg["autocue_enabled"] is False


def test_memory_fallback_is_shown_as_a_note(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE", "cuda")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE_PROBLEM", "speicher_reicht_nicht")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "4")
    s.start()
    launch(s)
    d = s.open(dlg_mod.view.SETUP_STEP_BUILD)
    note = "Der Grafikspeicher reichte nicht für alles"
    seen = []
    assert wait_until(lambda: seen.append(d._progress_label.text()) or d.step() == dlg_mod.STEP_RESULT, 20)
    assert any(note in text for text in seen)
    # Ergebnis (Stufe fein F4): eigener Satz in der Vergangenheit, nie die rohe last.message
    past = "Der Grafikspeicher reichte nicht für alles – ein Teil wurde ohne Grafikkarte gerechnet."
    assert past in d._result_lines.text() and "Grafikspeicher reicht nicht (" not in d._result_lines.text()


def test_a_changed_library_must_be_confirmed(s):
    """setup.library_root weicht von der gewaehlten Library ab: eigenes
    Haekchen "Auto-Cue schreibt kuenftig in …", dann setup_apply + Bau."""
    from musicautomate.core import autocue_bridge as bridge
    other = s.tmp / "Alt"
    other.mkdir()
    assert bridge.setup_apply(s.cfg, str(other), work_dir=s.tmp / "work").ok
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    assert shown(d._library_change_row)
    assert d._library_change_row.text() == f"Auto-Cue schreibt künftig in {s.lib} (bisher {other})."
    d._machine_box.setChecked(True)
    assert not d._start_btn.isEnabled()
    d._library_change_box.setChecked(True)
    assert d._start_btn.isEnabled()
    d._start_btn.click()
    assert wait_until(lambda: shown(d._progress_box), 15)
    assert s.service.snapshot().setup["library_root"] == str(s.lib)


def test_entry_build_without_a_build_goes_to_step_2(s):
    d = s.open(dlg_mod.view.SETUP_STEP_BUILD)
    assert wait_until(lambda: d.step() == dlg_mod.STEP_LIBRARY, 10)

# ---------------------------------------------------------------------------
# Nachtraege zum Einrichtungsdialog (04.12.2026)
# ---------------------------------------------------------------------------

def test_closing_while_a_check_waits_behind_lernstand_keeps_the_dialog_usable(s, monkeypatch):
    """Anlass — Oeffnen und gleich wieder
    Schliessen legte den Dialog bis zum Neustart der App lahm. Ursache — beim
    Oeffnen fragt der Dienst lernstand ab, device_check wartet dahinter;
    cancel_setup_check verwarf den wartenden Wunsch still, ohne setup_result.
    Der Dialog behielt _running = "device_check", und _pump_jobs startete nie
    wieder etwas. Absicht: auch ein verworfener Wunsch bekommt eine Antwort
    (abgebrochen); danach prueft und baut der Dialog wieder."""
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "lernstand:1.5")
    s.tracks(8)
    d = s.open()
    assert wait_until(lambda: d._running == "device_check" and s.service._want_setup is not None
                      and s.service._job_action == "lernstand", 10)
    d.reject()
    assert wait_until(lambda: d._running is None, 3), d._running
    monkeypatch.delenv("FAKE_AUTOCUE_DELAY_S")
    d.go_to_entry("")
    d.show()
    at_step_2_ready(s, d)
    assert d._verdict.ready
    d._next_btn.click()
    d._machine_box.setChecked(True)
    assert d._start_btn.isEnabled()


def test_a_discarded_waiting_check_is_answered_as_cancelled(s, monkeypatch):
    """Dienst-Seite des Falls oben: ein wartender setup_check bzw. device_check,
    den cancel_setup_check verwirft, meldet setup_result mit cancelled."""
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "lernstand:1.5")
    service = s.start()
    results = []
    service.setup_result.connect(lambda action, payload: results.append((action, payload)))
    service.set_setup_open(True)
    assert wait_until(lambda: service._job_action == "lernstand", 5)
    assert service.run_setup_job("setup_check", library_dir=str(s.lib))
    assert service._want_setup is not None
    service.cancel_setup_check()
    assert [a for a, _ in results] == ["setup_check"]
    result = results[0][1]["result"]
    assert result["cancelled"] is True and result["reason"] == "abgebrochen" and result["data"] is None
    assert service._want_setup is None


def test_cancel_check_while_the_library_check_still_waits(s, monkeypatch):
    """"Pruefung abbrechen", solange die Library-Pruefung noch wartet (der
    Dialog fragt erst das Geraet): bricht die Library-Pruefung ab — nicht die
    Geraete-Pruefung — und der Knopf "Library pruefen" ist wieder frei."""
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "lernstand:1.5")
    s.tracks(8)
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    assert wait_until(lambda: any(a == "setup_check" for a, _ in d._queue), 10)
    assert shown(d._cancel_check_btn)
    d._cancel_check_btn.click()
    assert not any(a == "setup_check" for a, _ in d._queue) and d._running != "setup_check"
    assert d._verdict_label.text() == "Prüfung abgebrochen."
    assert wait_until(lambda: d._device_checked, 10)
    assert d._check_btn.isEnabled() and not shown(d._cancel_check_btn)


def test_a_cancelled_device_check_is_asked_again_and_keeps_the_cpu_checkbox(s, monkeypatch):
    """Anlass — Schliessen, waehrend geraet
    lief, machte das Geraet dauerhaft "unbekannt"; auf einem Rechner ohne
    Grafikkarte startete der Bau dann ohne das zweite Haekchen (Verstoss gegen
    die Regel). Ursache — _on_device setzte bei JEDEM Ende _device_checked = True.
    Absicht: ein abgebrochenes geraet gilt als nicht gefragt und wird beim
    naechsten Zeigen neu gefragt."""
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "keine_karte")
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "geraet:20")
    s.envs = [env(cards=())]
    s.tracks(8)
    d = s.open()
    assert wait_until(lambda: s.service._job_action == "device_check", 10)
    d.reject()
    assert wait_until(lambda: d._running is None, 10)
    assert not d._device_checked and d._device is None
    monkeypatch.delenv("FAKE_AUTOCUE_DELAY_S")
    d.go_to_entry("")
    d.show()
    at_step_2_ready(s, d)
    d._next_btn.click()
    assert shown(d._cpu_frame)
    d._machine_box.setChecked(True)
    assert not d._start_btn.isEnabled()


def test_a_failing_device_check_requires_the_cpu_checkbox(s, monkeypatch):
    """Anlass — scheiterte geraet (Absturz,
    Zeitlimit), obwohl das autocue geraet/1 kann, galt das Geraet als
    "unbekannt": kein Warnkasten, Start frei, der Bau lief auf dem Prozessor.
    "Unbekannt" ist nur fuer ein autocue OHNE geraet/1 vorgesehen.
    Absicht: der Fehler steht da, "Geraet erneut pruefen" ist angeboten, und
    der Start verlangt das zweite Haekchen, bis geraet geantwortet hat."""
    monkeypatch.setenv("FAKE_AUTOCUE_CRASH", "geraet")
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    assert d._device_value.text().startswith("konnte nicht geprüft werden:")
    # Zusammenbau 04.12.2026: ein Absturz ist keine Ablehnung —
    # eigener Text statt "autocue hat abgelehnt: abgebrochen – Interner Fehler: …"
    assert d._device_value.text() == ("konnte nicht geprüft werden: die Geräteprüfung von Auto-Cue ist "
                                      "abgestürzt (ModuleNotFoundError: No module named 'torch')")
    assert "abgelehnt" not in d._device_value.text()
    d._next_btn.click()
    assert shown(d._cpu_frame) and "konnte nicht geprüft werden" in d._cpu_reason.text()
    assert shown(d._device_retry_btn) and not shown(d._device_unknown)
    d._machine_box.setChecked(True)
    assert not d._start_btn.isEnabled()
    d._cpu_build_box.setChecked(True)
    assert d._start_btn.isEnabled()
    monkeypatch.delenv("FAKE_AUTOCUE_CRASH")
    d._device_retry_btn.click()
    assert wait_until(lambda: d._device is not None, 10)
    assert not shown(d._cpu_frame) and d._start_btn.isEnabled()


def test_use_model_right_after_opening_waits_for_the_device_check(s, monkeypatch):
    """Anlass — "Modell verwenden" direkt
    nach dem Oeffnen (Einstieg Ergebnis) tat nichts. Ursache — _use_model
    verwarf den Klick, solange device_check lief. Absicht: model_use wird
    eingereiht und laeuft danach."""
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    s.start()
    launch(s)
    monkeypatch.setenv("FAKE_AUTOCUE_DELAY_S", "geraet:2")
    d = s.open(dlg_mod.view.SETUP_STEP_RESULT)
    assert wait_until(lambda: shown(d._use_btn) and d._running == "device_check", 10)
    d._use_btn.click()
    assert not d._use_btn.isEnabled()
    assert wait_until(lambda: s.cfg["autocue_enabled"] is True, 15)


def test_a_build_started_elsewhere_is_taken_over(s, monkeypatch):
    """Anlass — lief schon ein Bau (ausserhalb
    des Dialogs gestartet), meldete einrichten laeuft_schon, und der Dialog
    zeigte nur "autocue hat abgelehnt: laeuft_schon". Absicht: wie bei train
    den laufenden Bau uebernehmen und seinen Fortschritt zeigen."""
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "50")
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    launch(s)
    d._machine_box.setChecked(True)
    d._start_btn.click()
    assert wait_until(lambda: shown(d._progress_box), 15), d._build_hint.text()
    assert "autocue hat abgelehnt" not in d._build_hint.text()


def test_a_refused_setup_is_explained_in_plain_words(s, monkeypatch):
    """sperre_belegt von einrichten stand als
    Grundname da. Absicht: Klartext mit Rat (refusal_text)."""
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    monkeypatch.setenv("FAKE_AUTOCUE_REASON", "sperre_belegt")
    monkeypatch.setenv("FAKE_AUTOCUE_EXIT", "5")
    d._machine_box.setChecked(True)
    d._start_btn.click()
    assert wait_until(lambda: bool(d._build_hint.text()), 15)
    assert d._build_hint.text().startswith("Auto-Cue setzt gerade Cues (die Schreibsperre ist belegt) – später "
                                           "erneut versuchen.")
    assert "autocue hat abgelehnt" not in d._build_hint.text()


def test_missing_torch_is_named_in_step_3(s):
    """Anlass — fehlte nur torch, stand in
    Schritt 3 dauerhaft "Geraet wird geprueft …" und "Modell bauen" blieb ohne
    Erklaerung gesperrt. Ursache — geraet wird ohne torch nie gefragt.
    Absicht: Schritt 3 sagt, was fehlt und wo es zu installieren ist."""
    s.envs = [env(missing=("torch",))]
    s.tracks(8)
    d = s.open()
    assert wait_until(lambda: d._env is not None, 10)
    d._next_btn.click()
    assert wait_until(lambda: d._verdict is not None, 15)
    d._next_btn.click()
    assert d.step() == dlg_mod.STEP_BUILD
    d._machine_box.setChecked(True)
    assert shown(d._device_unknown)
    assert d._device_unknown.text() == "Es fehlen noch: torch – in Schritt 1 installieren."
    assert not d._start_btn.isEnabled()


def test_the_old_autocue_page_goes_away_once_autocue_is_new(s, monkeypatch):
    """Anlass — die Seite "altes autocue"
    blieb bis zum Neustart der App, obwohl der Nutzer dem Rat folgte und der
    Dienst schon das neue autocue kannte. Ursache — _old wurde nie
    zurueckgenommen. Absicht: Wiederoeffnen bzw. ein neuer Stand mit features
    fuehren wieder in die Schritte."""
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    assert wait_until(lambda: d.step() == dlg_mod.PAGE_OLD, 15)
    d.reject()
    monkeypatch.delenv("FAKE_AUTOCUE_OLD")
    s.service.set_setup_open(True)
    assert wait_until(lambda: s.service.snapshot().features not in (None, ()), 15)
    s.service.set_setup_open(False)
    d.go_to_entry("")
    d.show()
    assert d.step() == dlg_mod.STEP_PREREQ


def test_a_long_library_path_keeps_step_2_inside_the_window(s):
    """Anlass — ein langer Pfad ohne
    Leerzeichen schob "Anderen Ordner waehlen …" aus dem Fenster und schnitt
    Texte ab (QLabel bricht nur an Leerzeichen um, Querscrollbalken aus).
    Absicht: der Pfad wird in der Mitte gekuerzt (voller Pfad als Tooltip),
    die Seite passt in die Fensterbreite."""
    long_name = "Sehr_langer_Ordnername_ohne_Leerzeichen_Netzlaufwerk_Archiv_Musik_Library_2026_Sammlung_Techno_House"
    s.cfg["library_dir"] = str(s.tmp / long_name / long_name / "Musik")
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    d.resize(760, 640)
    settle(0.2)
    scroll = d._stack.currentWidget()
    assert scroll.widget().minimumSizeHint().width() <= scroll.viewport().width()
    assert d._library_value.toolTip() == s.cfg["library_dir"]
    right = d._choose_btn.mapTo(d, d._choose_btn.rect().topRight()).x()
    assert right <= d.width()
    # dieselbe Ursache in Schritt 3 (Zeile "Auto-Cue schreibt kuenftig in …"):
    # Umbruchstellen nach Trennzeichen, der Text selbst bleibt unveraendert
    assert dlg_mod._breakable("C:\\Musik/Lib_2026") == "C:\\\u200bMusik/\u200bLib_\u200b2026"


def test_closing_cancels_download_and_check_and_says_so(s, monkeypatch):
    """Schliessen bricht das Laden und eine
    laufende Library-Pruefung ab — anders als den Bau. Absicht: das steht
    beim Laden bzw. bei der Pruefung dabei."""
    s.envs = [env(missing=("scipy",))]
    release = threading.Event()

    def slow(specs, plan, on_line, on_phase, cancel_check):
        on_phase(rules.PHASE_DOWNLOAD)
        while not cancel_check() and not release.is_set():
            threading.Event().wait(0.01)
        return rules.InstallResult(False, rules.PHASE_DOWNLOAD, None, [], cancelled=True)

    d = s.open(installer=slow)
    assert wait_until(lambda: d._env is not None)
    d._install_btn.click()
    assert wait_until(lambda: d._install_phase == rules.PHASE_DOWNLOAD)
    assert "Schließen des Fensters bricht das Laden ab" in d._install_hint.text()
    release.set()
    assert wait_until(lambda: d._install_phase is None, 5)
    monkeypatch.setenv("FAKE_AUTOCUE_SLEEP_S", "0.5")
    s.tracks(8)
    d._show(dlg_mod.STEP_LIBRARY)
    d._check_library()
    assert "Schließen des Fensters bricht die Prüfung ab" in d._verdict_label.text()


def test_back_from_the_result_asks_for_the_library_check(s, monkeypatch):
    """Nach "Zurueck" aus Schritt 4 stand in
    Schritt 3 "baut das Modell aus 0 Tracks" und der Start war ohne Grund
    gesperrt. Absicht: ohne Pruefergebnis sagt Schritt 3, dass erst die
    Library zu pruefen ist."""
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    s.start()
    launch(s)
    d = s.open(dlg_mod.view.SETUP_STEP_RESULT)
    assert wait_until(lambda: "Neues Modell" in d._result_lines.text(), 10)
    d._back_btn.click()
    assert d.step() == dlg_mod.STEP_BUILD
    assert d._confirm_text.text() == "Zuerst in Schritt 2 die Library prüfen."
    assert "0 Tracks" not in d._confirm_text.text()


def test_without_a_card_no_lonely_size_line(s):
    """Im CPU-Fall stand "Groessen: Stand
    04.12.2026" ohne jede Groesse da. Absicht: die Zeile nur, wenn der Knopf
    eine Groesse nennt (Varianten mit Grafikkarten-Unterstuetzung)."""
    s.envs = [env(missing=("torch",), cards=())]
    d = s.open()
    assert wait_until(lambda: d._env is not None)
    d._cpu_install_box.setChecked(True)
    assert shown(d._install_btn) and not shown(d._size_hint)


def test_step_2_says_that_the_folder_is_saved_for_the_app(s):
    """Die Ordnerwahl in Schritt 2 aendert
    die app-weite Library (Ziel des Exports) — das sagt der Dialog jetzt."""
    d = s.open(dlg_mod.view.SETUP_STEP_LIBRARY)
    assert shown(d._folder_note)
    assert "auch als Library-Ordner der App gespeichert" in d._folder_note.text()

def test_a_late_folder_answer_does_not_restart_a_cancelled_check(s, monkeypatch):
    """Nachtrag zum Schliessen direkt nach dem Oeffnen (wiederholt nach der
    Behebung): nach "Zurueck" in Schritt 2 schaut der Dialog im Hintergrund,
    ob der Ordner existiert, und prueft danach automatisch. Klickt der Nutzer
    vorher selbst "Library pruefen" und dann "Pruefung abbrechen", startete die
    spaete Antwort die Pruefung erneut. Absicht: eine von Hand gestartete bzw.
    abgebrochene Pruefung ersetzt die automatische."""
    s.tracks(8)
    d = s.open()
    assert wait_until(lambda: d._env is not None and d._device_checked and idle(d), 10)
    started = []
    original = s.service.run_setup_job

    def spy(action, **kw):
        ok = original(action, **kw)
        if ok:
            started.append(action)
        return ok

    s.service.run_setup_job = spy
    d._auto_check = True  # Blick auf den Ordner steht noch aus
    d._check_library()
    d._cancel_check()
    assert wait_until(lambda: idle(d), 10)
    d._on_folder(d._library, True)  # die spaete Antwort
    settle(0.3)
    assert idle(d) and started == ["setup_check"]
