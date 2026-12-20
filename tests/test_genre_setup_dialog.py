"""Assistent "Klang-Modell einrichten" offscreen (15.12.2026).

Anlass (15.12.2026): das Klang-Modell wie das Cue-Modell trainierbar
machen, sodass es jeder nutzen kann (Einrichtungsassistent und GPU-Hinweis).
Absicht: vier Schritte wie "Auto-Cue einrichten" — Voraussetzungen mit dem
Pflichtsatz "Training ohne Grafikkarte wird nicht empfohlen." und Messwerten,
Library pruefen (nur lesend), Modell bauen (losgeloest, Fenster und App duerfen
zu), Ergebnis mit "Modell verwenden". Ohne Grafikkarte startet nie ein Bau
ohne eigenes Haekchen; Installationen laufen unter der Sperre des
AutoCueService.

Kein Test startet pip, nvidia-smi, torch oder einen Kindprozess: Pruefung der
Umgebung, Installer, Library-Pruefung, Ablage und Client sind nachgestellt.
"""

from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
from datetime import datetime
from types import SimpleNamespace

import pytest

from musicautomate.core import autocue_setup as rules
from musicautomate.core import genre_setup as gs
from musicautomate.core import i18n
from musicautomate.gui.widgets import autocue_setup_dialog as ac_dlg
from musicautomate.gui.widgets import genre_setup_dialog as dlg_mod
from tests.test_autocue_service import _german, app, settle, wait_until  # noqa: F401  (Fixtures)
from tests.test_autocue_setup_dialog import Cfg, s  # noqa: F401  (Fixture der Auto-Cue-Seite)
from tests.test_genre_sound_service import Harness

SENTENCE = "Training ohne Grafikkarte wird nicht empfohlen."
CHECKBOX = "Trotzdem ohne Grafikkarte bauen (nicht empfohlen)"
OTHER_WINDOW = "In einem anderen Einrichtungsfenster wird gerade installiert – danach erneut versuchen."
TESTKARTE = rules.GpuCard("NVIDIA Testkarte 4 GB", (8, 6), "585.00", 4096)
CPU_DOC = {"device": "cpu", "problem": "keine_karte", "torch": "2.15.0+cpu", "cuda_build": None, "gpu": None}
FULL_DOC = {"device": "cpu", "problem": "karte_voll", "torch": "2.15.0", "cuda_build": "13.2",
            "gpu": {"name": "NVIDIA Testkarte 4 GB"}}


def env(missing=(), cards=(TESTKARTE,), python=(3, 14, 0)):
    return rules.Environment(python=tuple(python), missing=tuple(missing), ffmpeg=True, cards=tuple(cards),
                             min_python=gs.MIN_PYTHON, start_packages=())


def check(ready=True, per_genre=None, too_few=(), source="serato"):
    per_genre = {"Hardcore": 300, "Hard Techno": 120} if per_genre is None else per_genre
    choice = SimpleNamespace(tracks=[object()] * sum(min(n, 100) for n in per_genre.values()), per_genre=per_genre,
                             too_few=list(too_few), ready=ready)
    return gs.LibraryCheck(library_dir="", source=source, tracks=sum(per_genre.values()) + 10, choice=choice,
                           counts={"artists": {}}, min_per_genre=8, min_genres=2)


class Setup(Harness):
    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.lib = tmp_path / "Musik"
        self.lib.mkdir()
        self.cfg = Cfg(library_dir=str(self.lib), genre_sound_enabled=False)
        self.envs = [env()]
        self.checks = [check()]
        self.check_block: threading.Event | None = None
        self.installed = []
        self.asked = []
        self.answer = True
        self.dialogs = []

    def probe(self, cfg):
        return self.envs[0] if len(self.envs) == 1 else self.envs.pop(0)

    def library_probe(self, library_dir, on_progress, cancel_check):
        on_progress(1, 2)
        if self.check_block is not None:
            while not self.check_block.is_set():
                if cancel_check():
                    raise gs.CheckCancelled()
                threading.Event().wait(0.01)
        found = self.checks[0] if len(self.checks) == 1 else self.checks.pop(0)
        return gs.LibraryCheck(library_dir=library_dir, source=found.source, tracks=found.tracks,
                               choice=found.choice, counts=found.counts, min_per_genre=8, min_genres=2)

    def installer(self, specs, plan, on_line, on_phase, cancel_check):
        self.installed.append((list(specs), plan))
        on_phase(rules.PHASE_DOWNLOAD)
        on_line("Saved torch")
        on_phase(rules.PHASE_INSTALL)
        return rules.InstallResult(True, rules.PHASE_INSTALL, 0, ["Successfully installed"])

    def ask(self, parent, title, text):
        self.asked.append(text)
        return self.answer

    def open(self, step="", *, installer=None, start=True):
        if start:
            self.service.start()
        d = dlg_mod.GenreSetupDialog(self.service, self.autocue, step, None, config=self.cfg,
                                     env_probe=self.probe, installer=installer or self.installer,
                                     library_probe=self.library_probe, folder_picker=lambda parent, start: None,
                                     ask=self.ask, clock=lambda: datetime(2026, 12, 15, 12, 0, 0))
        self.dialogs.append(d)
        d.show()
        return d

    def dispose(self):
        if self.check_block is not None:
            self.check_block.set()
        for d in self.dialogs:
            d.dispose()
            d.hide()
            d.deleteLater()
        super().dispose()


@pytest.fixture
def g(app, tmp_path):
    found = Setup(tmp_path)
    yield found
    found.dispose()


def shown(widget):
    return widget.isVisibleTo(widget.window())


def ready_at_step_1(d):
    assert wait_until(lambda: d._env is not None and d._device_checked, 5)


def to_step_3(g, d):
    ready_at_step_1(d)
    d._next_btn.click()
    assert d.step() == dlg_mod.STEP_LIBRARY
    assert wait_until(lambda: d._check is not None, 5), d._verdict_label.text()
    d._next_btn.click()
    assert d.step() == dlg_mod.STEP_BUILD


# ---------------------------------------------------------------------------
# Schritt 1
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("state", [env(), env(missing=("torch", "transformers")), env(cards=())])
def test_the_mandatory_sentence_is_always_visible_with_the_measurements(g, state):
    g.envs = [state]
    d = g.open()
    assert wait_until(lambda: d._env is not None)
    assert d.step() == dlg_mod.STEP_PREREQ
    assert d._gpu_sentence.text() == SENTENCE and shown(d._gpu_sentence) and d._gpu_sentence.font().bold()
    assert "0,15 s" in d._gpu_reason.text() and "5,5 s" in d._gpu_reason.text() and shown(d._gpu_reason)
    assert d.windowTitle() == "Klang-Modell einrichten"
    assert d._step_label.text() == "Schritt 1 von 4: Voraussetzungen"


def test_english(g):
    i18n._current_language = "en"
    d = g.open()
    assert d._gpu_sentence.text() == "Training without a graphics card is not recommended."
    assert d.windowTitle() == "Set up sound model"


def test_everything_present_checks_the_device_and_allows_next(g):
    d = g.open()
    ready_at_step_1(d)
    assert g.client.device_calls == 1
    assert d._packages_value.text() == "alle vorhanden"
    assert d._device_value.text() == "Bau nutzt die Grafikkarte NVIDIA Testkarte 4 GB"
    assert not shown(d._install_btn) and d._next_btn.isEnabled()


def test_missing_packages_install_the_genre_list_under_the_auto_cue_lock(g):
    g.envs = [env(missing=("torch", "transformers")), env()]
    gate = threading.Event()
    seen = []

    def slow(specs, plan, on_line, on_phase, cancel_check):
        seen.append(g.autocue.install_running())
        gate.wait(5)
        return g.installer(specs, plan, on_line, on_phase, cancel_check)

    d = g.open(installer=slow)
    assert wait_until(lambda: d._env is not None)
    assert d._device_value.text() == "noch nicht prüfbar – wird nach der Installation geprüft"
    assert d._install_btn.text() == "Fehlendes installieren (mit Grafikkarten-Unterstützung, lädt rund 2 GB)"
    d._install_btn.click()
    assert g.autocue.install_running()
    gate.set()
    assert wait_until(lambda: g.installed and d._install_phase is None and d._device_checked, 5)
    assert seen == [True]
    assert wait_until(lambda: not g.autocue.install_running())
    specs, plan = g.installed[0]
    assert specs == ["transformers>=5.0", "torch>=2.5"] and plan.variant == rules.VARIANT_NEW
    assert "Kein Neustart der App nötig" in d._install_hint.text()


def test_without_a_card_the_cpu_install_needs_the_checkbox(g):
    g.envs = [env(missing=("torch",), cards=())]
    d = g.open()
    assert wait_until(lambda: d._env is not None)
    assert shown(d._cpu_install_box) and d._cpu_install_box.text() == CHECKBOX
    assert not d._install_btn.isEnabled()
    d._install_btn.click()
    settle(0.1)
    assert g.installed == []
    d._cpu_install_box.setChecked(True)
    d._install_btn.click()
    assert wait_until(lambda: g.installed, 5)
    assert g.installed[0][1].variant == rules.VARIANT_CPU


def test_closing_cancels_the_download_but_not_the_installation(g):
    g.envs = [env(missing=("transformers",))]
    phase_two = threading.Event()
    release = threading.Event()
    cancelled = []

    def slow(specs, plan, on_line, on_phase, cancel_check):
        on_phase(rules.PHASE_DOWNLOAD)
        while not release.is_set():
            if cancel_check():
                cancelled.append(True)
                return rules.InstallResult(False, rules.PHASE_DOWNLOAD, None, [], cancelled=True)
            threading.Event().wait(0.01)
        on_phase(rules.PHASE_INSTALL)
        phase_two.wait(5)
        return rules.InstallResult(True, rules.PHASE_INSTALL, 0, [])

    d = g.open(installer=slow)
    ready_at_step_1(d)
    d._install_btn.click()
    assert wait_until(lambda: d._install_phase == rules.PHASE_DOWNLOAD)
    assert "Schließen des Fensters bricht das Laden ab" in d._install_hint.text()
    d.reject()
    assert wait_until(lambda: cancelled, 5) and not d.isVisible()
    assert wait_until(lambda: d._install_phase is None and not g.autocue.install_running(), 5)
    d.show()
    d._install_btn.click()
    release.set()
    assert wait_until(lambda: d._install_phase == rules.PHASE_INSTALL, 5)
    d.reject()
    assert d.isVisible(), "Phase 2 ist nicht abbrechbar"
    assert not d._close_btn.isEnabled()
    phase_two.set()
    assert wait_until(lambda: d._install_phase is None, 5)
    assert d._close_btn.isEnabled()


def test_an_installation_is_refused_while_the_sound_model_builds(g):
    g.envs = [env(missing=("transformers",))]
    g.store.doc = {"state": "laeuft", "phase": "merkmale", "phase_n": 2, "phase_total": 5}
    d = g.open("")
    assert wait_until(lambda: g.service.building() and d._env is not None)
    d._show(dlg_mod.STEP_PREREQ)
    d._install()
    assert g.installed == [] and not g.autocue.install_running()
    assert d._install_hint.text() == gs.sound_busy_text()


def test_an_installation_is_refused_while_auto_cue_builds(g):
    g.envs = [env(missing=("transformers",))]
    d = g.open()
    ready_at_step_1(d)
    g.autocue_building()
    d._install()
    assert g.installed == [] and not g.autocue.install_running()
    assert d._install_hint.text() == "Während Auto-Cue arbeitet (Bau, Cues setzen), wird nichts installiert."


def test_an_installation_is_refused_while_the_auto_cue_window_installs(g):
    # zwei pip-Laeufe in dieselbe Python-Umgebung machen torch kaputt
    g.envs = [env(missing=("transformers",))]
    d = g.open()
    ready_at_step_1(d)
    token = g.autocue.begin_install()
    assert token is not None
    d._install()
    assert g.installed == []
    assert d._install_hint.text() == OTHER_WINDOW
    g.autocue.release_install(token)
    assert wait_until(lambda: not g.autocue.install_running(), 5)
    d._install_btn.click()
    assert wait_until(lambda: g.installed, 5)


# ---------------------------------------------------------------------------
# Schritt 2
# ---------------------------------------------------------------------------

def test_the_library_check_shows_source_genres_and_is_ready(g):
    d = g.open()
    ready_at_step_1(d)
    d._next_btn.click()
    assert wait_until(lambda: d._check is not None, 5)
    assert "Genres aus der Serato-Datenbank" in d._library_lines.text()
    assert "Hardcore: 300 Tracks" in d._library_lines.text()
    assert d._verdict_label.text() == "Die Library ist bereit: 200 Tracks in 2 Genres."
    assert d._next_btn.isEnabled()


def test_too_few_genres_block_next_with_a_reason(g):
    g.checks = [check(ready=False, per_genre={"Hardcore": 40}, too_few=[("Trance", 4)], source="tags")]
    d = g.open()
    ready_at_step_1(d)
    d._next_btn.click()
    assert wait_until(lambda: d._check is not None, 5)
    assert not d._next_btn.isEnabled()
    assert d._verdict_label.text().startswith("Zu wenige Genres: 1 mit mindestens 8 Tracks")
    assert shown(d._verdict_label)
    assert "Genres aus den Tags der Dateien" in d._library_lines.text()
    assert "Trance 4" in d._library_lines.text()


def test_closing_cancels_the_library_check(g):
    g.check_block = threading.Event()
    d = g.open()
    ready_at_step_1(d)
    d._next_btn.click()
    assert wait_until(lambda: d._check_running, 5)
    d.reject()
    assert wait_until(lambda: not d._check_running, 5)
    assert d._check is None
    assert d._verdict_label.text() == "Prüfung abgebrochen."


def test_install_and_recheck_do_not_wait_behind_a_long_library_check(g):
    # Cloud-Laufwerk ohne Serato: die Pruefung dauert Minuten, die Sperre soll nicht
    # so lange ohne pip-Lauf stehen
    g.envs = [env(missing=("transformers",))]
    g.check_block = threading.Event()
    d = g.open()
    ready_at_step_1(d)
    d._show(dlg_mod.STEP_LIBRARY)
    assert wait_until(lambda: d._check_running, 5)
    d._show(dlg_mod.STEP_PREREQ)
    d._install()
    assert wait_until(lambda: g.installed, 5)
    assert wait_until(lambda: d._install_phase is None and not d._env_running, 5)
    assert d._check_running
    g.check_block.set()
    assert wait_until(lambda: d._check is not None, 5)


def test_a_reopened_dialog_checks_the_library_folder_from_the_settings(g):
    d = g.open()
    ready_at_step_1(d)
    d._show(dlg_mod.STEP_LIBRARY)
    assert wait_until(lambda: d._check is not None, 5)
    d.reject()
    other = g.lib.parent / "Andere"
    other.mkdir()
    g.cfg["library_dir"] = str(other)
    d.go_to_entry("")
    d._show(dlg_mod.STEP_LIBRARY)
    assert wait_until(lambda: d._check is not None and d._check.library_dir == str(other), 5)
    assert d._library == str(other)


def test_a_new_library_folder_replaces_a_running_check(g):
    g.check_block = threading.Event()
    d = g.open()
    ready_at_step_1(d)
    d._show(dlg_mod.STEP_LIBRARY)
    assert wait_until(lambda: d._check_running, 5)
    other = g.lib.parent / "Andere"
    other.mkdir()
    g.cfg["library_dir"] = str(other)
    d.go_to_entry("")
    g.check_block.set()
    d._show(dlg_mod.STEP_LIBRARY)
    assert wait_until(lambda: d._check is not None, 5)
    assert d._library == str(other)
    assert d._check.library_dir == str(other)


def test_a_failed_check_is_shown(g):
    d = g.open()
    d._library_probe = lambda library_dir, on_progress, cancel_check: (_ for _ in ()).throw(
        ModuleNotFoundError("library_genres"))
    ready_at_step_1(d)
    d._next_btn.click()
    assert wait_until(lambda: not d._check_running and d._verdict_label.text(), 5)
    assert d._verdict_label.text().startswith("Prüfung fehlgeschlagen:")
    assert not d._next_btn.isEnabled()


# ---------------------------------------------------------------------------
# Schritt 3
# ---------------------------------------------------------------------------

def test_with_a_card_the_build_starts_with_download_note_and_estimate(g):
    d = g.open()
    to_step_3(g, d)
    assert "347 MB" in d._download_note.text() and shown(d._download_note)
    assert d._estimate.text().startswith("Rechenzeit für 200 Tracks: unter einer Minute mit Grafikkarte")
    assert not shown(d._cpu_frame)
    assert d._start_btn.isEnabled()
    d._start_btn.click()
    assert wait_until(lambda: g.client.launched, 5)
    assert g.client.written[0][1] == str(g.lib)
    assert wait_until(lambda: shown(d._progress_box), 5)
    assert not shown(d._confirm_box)
    assert wait_until(lambda: "Schritt 1 von 5" in d._progress_label.text(), 5)


def test_without_a_card_no_build_without_the_checkbox(g):
    g.client.device_doc = dict(CPU_DOC)
    g.envs = [env(cards=())]
    d = g.open()
    to_step_3(g, d)
    assert shown(d._cpu_frame) and d._cpu_frame.title() == SENTENCE
    assert d._cpu_build_box.text() == CHECKBOX
    assert "Keine nutzbare NVIDIA-Grafikkarte" in d._cpu_reason.text()
    assert "ohne Grafikkarte" in d._estimate.text() and "5,5 s je Track" in d._estimate.text()
    assert not d._start_btn.isEnabled()
    d._start_build()
    settle(0.1)
    assert g.client.launched == []
    d._cpu_build_box.setChecked(True)
    assert d._start_btn.isEnabled()
    d._start_btn.click()
    assert wait_until(lambda: g.client.launched, 5)
    assert not d._cpu_build_box.isChecked(), "das Haekchen gilt nur fuer diesen einen Start"


def test_a_full_graphics_memory_has_its_own_text_and_a_retry(g):
    g.client.device_doc = dict(FULL_DOC)
    d = g.open()
    to_step_3(g, d)
    assert shown(d._cpu_frame)
    assert "Der Grafikspeicher ist gerade belegt" in d._cpu_reason.text()
    assert shown(d._device_retry_btn)
    g.client.device_doc = {"device": "cuda", "problem": None, "gpu": {"name": "Testkarte 4 GB"}}
    d._device_retry_btn.click()
    assert wait_until(lambda: d._device is not None and d._device.device == "cuda", 5)
    assert not shown(d._cpu_frame) and d._start_btn.isEnabled()


def test_with_full_graphics_memory_the_checkbox_builds_on_the_processor(g):
    # mit "auto" prueft der Bau neu und endet sofort mit karte_voll
    g.client.device_doc = dict(FULL_DOC)
    d = g.open()
    to_step_3(g, d)
    d._cpu_build_box.setChecked(True)
    d._start_btn.click()
    assert wait_until(lambda: g.client.launched, 5)
    assert g.client.launched[0][2] == "cpu"


def test_without_a_card_the_build_keeps_its_own_device_check(g):
    # ohne Karte findet "auto" selbst den Prozessor und nennt den Grund
    g.client.device_doc = dict(CPU_DOC)
    g.envs = [env(cards=())]
    d = g.open()
    to_step_3(g, d)
    d._cpu_build_box.setChecked(True)
    d._start_btn.click()
    assert wait_until(lambda: g.client.launched, 5)
    assert g.client.launched[0][2] == "auto"


def test_a_failed_device_check_requires_the_checkbox(g):
    def broken(*, runner=None):
        raise RuntimeError("Kindprozess ohne Antwort")
    g.client.device_info = broken
    d = g.open()
    to_step_3(g, d)
    assert shown(d._cpu_frame) and "Kindprozess ohne Antwort" in d._cpu_reason.text()
    assert not d._start_btn.isEnabled()


def test_a_failure_document_from_the_device_check_requires_the_checkbox(g):
    """genre_sound_client.device_info meldet Zeitlimit, Fehlstart oder eine
    Antwort ohne Ergebnis als Dokument mit device None und problem "fehler"
    (statt einer Ausnahme): das ist kein "unbekannt", sondern eine gescheiterte
    Pruefung — der Bau verlangt das Haekchen und nennt den Grund."""
    g.client.device_doc = {"device": None, "problem": "fehler", "detail": "Geräteprüfung ohne Antwort (Zeitlimit)",
                           "torch": None, "cuda_build": None, "gpu": None}
    d = g.open()
    to_step_3(g, d)
    assert d._device_error == "Geräteprüfung ohne Antwort (Zeitlimit)"
    assert d._device_value.text() == "konnte nicht geprüft werden: Geräteprüfung ohne Antwort (Zeitlimit)"
    assert shown(d._cpu_frame) and not d._start_btn.isEnabled() and shown(d._device_retry_btn)


def test_auto_cue_building_refuses_the_start(g):
    d = g.open()
    to_step_3(g, d)
    g.autocue_building()
    d._refresh()
    assert not d._start_btn.isEnabled()
    assert d._build_hint.text() == "Auto-Cue baut gerade ein Modell – der Klang-Bau startet erst danach."
    assert shown(d._build_hint)
    d._start_build()
    settle(0.1)
    assert g.client.launched == []


def test_missing_packages_block_the_build(g):
    g.envs = [env(missing=("transformers",))]
    d = g.open()
    to_step_3(g, d)
    assert not d._start_btn.isEnabled()
    assert d._device_unknown.text() == "Es fehlen noch: transformers – in Schritt 1 installieren."


def test_a_failed_launch_is_shown(g):
    g.client.fail = OSError("python.exe fehlt")
    d = g.open()
    to_step_3(g, d)
    d._start_btn.click()
    assert wait_until(lambda: "python.exe fehlt" in d._build_hint.text(), 5)
    assert shown(d._confirm_box)


def test_a_running_build_on_open_shows_step_3(g):
    g.store.doc = {"state": "laeuft", "phase": "merkmale", "phase_n": 2, "phase_total": 5, "done": 10,
                   "total": 420, "started_at": "2026-12-15T11:30:00", "device": "cuda"}
    d = g.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_BUILD, 5)
    assert "Schritt 2 von 5: Merkmale berechnen (10/420)" in d._progress_label.text()
    assert "läuft seit 30 min" in d._progress_label.text()
    assert shown(d._progress_box) and not shown(d._confirm_box)


def test_a_running_build_known_before_opening_shows_step_3_at_once(g):
    g.store.doc = {"state": "laeuft"}
    g.service.start()
    assert wait_until(g.service.building)
    d = g.open(start=False)
    assert d.step() == dlg_mod.STEP_BUILD


def test_cancel_asks_and_requests_the_stop(g):
    g.store.doc = {"state": "laeuft"}
    d = g.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_BUILD, 5)
    g.answer = False
    d._cancel_build_btn.click()
    settle(0.1)
    assert g.store.stops == 0 and len(g.asked) == 1
    g.answer = True
    d._cancel_build_btn.click()
    assert wait_until(lambda: g.store.stops == 1, 5)
    assert wait_until(lambda: "wird nach dem laufenden Track beendet" in d._progress_label.text(), 5)


def test_the_end_of_a_watched_build_shows_step_4(g):
    g.store.doc = {"state": "laeuft"}
    g.service.POLL_MS = 30
    d = g.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_BUILD, 5)
    g.store.versions = {"v1"}
    g.store.doc = {"state": "bereit", "last": {"result": "fertig", "version": "v1", "metrics": {
        "tracks": 420, "top1": 0.6, "top3": 0.85, "baseline_top1": 0.4, "baseline_genre": "Hardcore"}}}
    assert wait_until(lambda: d.step() == dlg_mod.STEP_RESULT, 5)
    assert "Neues Modell v1" in d._result_lines.text()


# ---------------------------------------------------------------------------
# Schritt 4
# ---------------------------------------------------------------------------

def _finished(top1=0.6):
    return {"state": "bereit", "last": {"result": "fertig", "version": "v1", "activated": False, "metrics": {
        "tracks": 420, "unreadable": 0, "top1": top1, "top3": 0.85, "baseline_top1": 0.4,
        "baseline_genre": "Hardcore", "genres": [], "too_few": []}}}


def test_a_finished_unused_build_opens_step_4_and_use_switches_it_on(g):
    g.store.doc = _finished()
    g.store.versions = {"v1"}
    d = g.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_RESULT, 5)
    assert shown(d._use_btn) and shown(d._later_btn)
    assert not shown(d._advice)
    d._use_btn.click()
    assert g.store.active == "v1"
    assert g.cfg["genre_sound_enabled"] is True and g.cfg.saves == 1
    assert not shown(d._use_btn)
    assert d._next_steps.text() == gs.next_steps_text() and shown(d._next_steps)


def test_a_model_not_better_than_the_rule_is_advised_against(g):
    g.store.doc = _finished(top1=0.35)
    g.store.versions = {"v1"}
    d = g.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_RESULT, 5)
    assert d._advice.text() == gs.advice_text() and shown(d._advice)
    assert shown(d._use_btn), "abraten, nicht verbieten"


def test_an_active_model_is_not_offered_again(g):
    g.store.doc = _finished()
    g.store.active = "v1"
    d = g.open()
    settle(0.3)
    assert d.step() == dlg_mod.STEP_PREREQ
    d._show(dlg_mod.STEP_RESULT)
    assert not shown(d._use_btn)


def test_use_fails_cleanly(g):
    g.store.doc = _finished()
    d = g.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_RESULT, 5)
    d._use_btn.click()                  # die Ablage kennt v1 nicht
    assert g.cfg.get("genre_sound_enabled") is False
    assert d._advice.text().startswith("Modell konnte nicht eingeschaltet werden")


def test_later_closes(g):
    g.store.doc = _finished()
    d = g.open()
    assert wait_until(lambda: d.step() == dlg_mod.STEP_RESULT, 5)
    d._later_btn.click()
    assert not d.isVisible()
    assert g.cfg.get("genre_sound_enabled") is False


def test_open_setup_dialog_keeps_one_instance_and_starts_the_service(g, app):
    from PySide6.QtWidgets import QWidget
    parent = QWidget()
    kw = dict(config=g.cfg, env_probe=g.probe, installer=g.installer, library_probe=g.library_probe,
              folder_picker=lambda parent, start: None, ask=g.ask)
    first = dlg_mod.open_setup_dialog(parent, g.service, g.autocue, **kw)
    g.dialogs.append(first)
    g.parent = parent
    assert g.service.started() and first.isVisible()
    first._next_btn.setFocus()
    second = dlg_mod.open_setup_dialog(parent, g.service, g.autocue, gs.STEP_RESULT, **kw)
    assert first is second and second.step() == dlg_mod.STEP_RESULT


# ---------------------------------------------------------------------------
# Auto-Cue: Installation abgelehnt, solange ein Klang-Prozess laeuft
# ---------------------------------------------------------------------------

def test_auto_cue_refuses_its_installation_while_the_sound_model_runs(s):
    s.envs = [rules.Environment(python=(3, 13, 1), missing=("scipy",), ffmpeg=True, cards=())]
    d = s.open()
    assert wait_until(lambda: d._env is not None and d._device_checked and d._running is None, 30)
    s.service.set_install_guard(lambda: gs.GUARD_BUILD)
    d._install()
    assert s.installed == [] and not s.service.install_running()
    assert d._install_hint.text() == gs.sound_busy_text()
    d._install_ffmpeg()
    assert not d._ffmpeg_running
    s.service.set_install_guard(lambda: None)
    d._install_btn.click()
    assert wait_until(lambda: s.installed, 5)
    assert ac_dlg  # Modul geladen


def test_auto_cue_refuses_its_installation_while_the_sound_window_installs(s):
    s.envs = [rules.Environment(python=(3, 13, 1), missing=("scipy",), ffmpeg=True, cards=())]
    d = s.open()
    assert wait_until(lambda: d._env is not None and d._device_checked and d._running is None, 30)
    token = s.service.begin_install()   # so haelt der Klang-Dialog die Sperre
    assert token is not None
    assert s.service.begin_install() is None
    d._install()
    assert s.installed == []
    assert d._install_hint.text() == OTHER_WINDOW
    s.service.release_install(token)
    assert wait_until(lambda: not s.service.install_running(), 5)
    d._install_btn.click()
    assert wait_until(lambda: s.installed, 5)


# ---------------------------------------------------------------------------
# MainWindow: Dienst, Sperre, Einstieg
# ---------------------------------------------------------------------------

from tests.test_autocue_main_window import window  # noqa: E402,F401  (Fixture)


def test_the_window_holds_one_service_and_wires_the_guard(window):
    from musicautomate.gui.widgets.genre_sound_service import GenreSoundService
    service = window.genre_sound_service()
    assert isinstance(service, GenreSoundService)
    service.worker_started()
    try:
        assert window.autocue_service().install_blocker() == gs.GUARD_RUN
        assert window.autocue_service().begin_install() is None
    finally:
        service.worker_finished()
    assert window.autocue_service().install_blocker() is None


def test_use_model_ticks_the_box_on_the_open_settings_page(window, app):
    from musicautomate.core.config import Config
    from musicautomate.gui import main_window as mw
    index = next(i for i, spec in enumerate(mw._PAGE_SPECS) if spec[2] == "SettingsPage")
    page = window._ensure_page(index)
    box = page._inputs["genre_sound_enabled"]
    assert not box.isChecked()
    focused = []
    page._search.focus = lambda: focused.append(True)
    # Reihenfolge wie _use_model: der Dienst meldet sich, DANACH steht der Wert
    window.genre_sound_service().changed.emit()
    Config().set("genre_sound_enabled", True)
    settle(0.05)
    assert box.isChecked()
    assert focused == [], "nur das Haekchen, kein refresh() mit Fokus in die Suche"


def test_open_genre_setup_calls_the_dialog_module(window, monkeypatch):
    import sys
    import types
    calls = []
    module = types.ModuleType("musicautomate.gui.widgets.genre_setup_dialog")
    module.open_setup_dialog = lambda parent, service, autocue, step: calls.append((parent, service, autocue, step))
    monkeypatch.setitem(sys.modules, "musicautomate.gui.widgets.genre_setup_dialog", module)
    window.open_genre_setup("build")
    assert calls == [(window, window.genre_sound_service(), window.autocue_service(), "build")]


def test_every_page_with_the_signal_opens_the_setup(window, monkeypatch):
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QWidget
    from musicautomate.gui import main_window as mw

    class FakePage(QWidget):
        genre_setup_requested = Signal(str)
        log_signal = Signal(str, str)

        def __init__(self):
            super().__init__()
            self.attached = None

        def attach_genre_sound(self, service):
            self.attached = service

    import sys
    import types
    fake = types.ModuleType("tests_fake_genre_page")
    fake.FakePage = FakePage
    monkeypatch.setitem(sys.modules, "tests_fake_genre_page", fake)
    # eine noch nicht geladene Seite durch die Attrappe ersetzen
    index = next(i for i in range(len(mw._PAGE_SPECS)) if i not in window._pages)
    specs = list(mw._PAGE_SPECS)
    specs[index] = (specs[index][0], "tests_fake_genre_page", "FakePage")
    monkeypatch.setattr(mw, "_PAGE_SPECS", specs)
    seen = []
    monkeypatch.setattr(window, "open_genre_setup", seen.append)
    page = window._ensure_page(index)
    assert isinstance(page, FakePage) and page.attached is window.genre_sound_service()
    page.genre_setup_requested.emit("build")
    assert seen == ["build"]
