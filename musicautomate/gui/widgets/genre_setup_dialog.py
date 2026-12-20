"""
GenreSetupDialog — "Klang-Modell einrichten" in vier Schritten wie "Auto-Cue
einrichten" (15.12.2026): 1 Voraussetzungen,
2 Library pruefen, 3 Modell bauen, 4 Ergebnis. Einstieg ueber
MainWindow.open_genre_setup (Einstellungen ▸ Genre-Erkennung, Hinweis der
Genre-Seite; Signal genre_setup_requested).

Was entschieden wird (Pakete, torch-Variante, Texte), steht Qt-frei in
core/genre_setup.py (mit den Bausteinen aus core/autocue_setup.py); der Stand
des Baus kommt vom sitzungsweiten GenreSoundService. Der Dialog zeigt nur und
loest aus.

Regeln (wie im Auto-Cue-Dialog):
- Im Pool des Dialogs, nie im GUI-Thread: Pruefung der Voraussetzungen
  (find_spec, nvidia-smi), Installation (pip in zwei Phasen) und das Lesen der
  Library (Serato-Datenbank bzw. Tags, ggf. auf einem Cloud-Laufwerk). Geraetepruefung,
  Bau-Start und Stand laufen im Pool des Dienstes.
- Installationen halten die Sperre des AutoCueService (begin_install /
  release_install): dieselbe Python-Umgebung wie Auto-Cue. Geprueft und
  gesperrt wird im selben Durchlauf des GUI-Threads NACH der Rueckfrage;
  freigegeben aus dem Installer-Auftrag, auch wenn das Fenster zu ist.
- Kein Installieren, solange ein Klang-Prozess rechnet oder Auto-Cue arbeitet;
  kein Bau, solange installiert wird oder Auto-Cue baut (Dienst).
- Ohne Grafikkarte startet nie ein Bau bzw. eine CPU-Installation ohne das
  eigene Haekchen; das Haekchen gilt nur fuer EINEN Start.
- Phase 2 der Installation ist nicht abbrechbar: das Fenster bleibt dann offen.
  Schliessen bricht das Laden und die Library-Pruefung ab, nie den Bau.
- genre_sound_enabled wird ERST nach erfolgreichem "Modell verwenden" gesetzt.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from typing import Any

from PySide6.QtCore import QObject, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as rules
from musicautomate.core import autocue_view as view
from musicautomate.core import genre_setup as gs
from musicautomate.core.i18n import t
from musicautomate.gui.widgets.setup_widgets import PathLabel, Task, label, released

STEP_PREREQ, STEP_LIBRARY, STEP_BUILD, STEP_RESULT = range(4)
STEPS = 4
_STEP_NAMES = ("Voraussetzungen", "Library prüfen", "Modell bauen", "Ergebnis")
_ENTRY = {gs.STEP_LIBRARY: STEP_LIBRARY, gs.STEP_BUILD: STEP_LIBRARY, gs.STEP_RESULT: STEP_RESULT}
# Geraetepruefung waehrend einer Installation: so lange warten, dann erneut.
RETRY_MS = 1000
PIP_LOG_LINES = 400
_ATTR = "_genre_setup_dialog"


class _Signals(QObject):
    env_done = Signal(object)        # rules.Environment | Exception
    line = Signal(str)               # Zeile der pip-Ausgabe
    phase = Signal(str)              # rules.PHASE_*
    install_done = Signal(object)    # rules.InstallResult | Exception
    check_progress = Signal(int, int)
    check_done = Signal(object, object)   # (Library-Ordner, gs.LibraryCheck | Exception)


def _default_config():
    from musicautomate.core.config import Config
    return Config()


def _default_installer(service):
    def install(specs, plan, on_line, on_phase, cancel_check):
        store = service.store()
        if store is None:
            raise OSError(t("Das Klang-Paket (musicautomate.genre_sound) fehlt in dieser Installation."))
        return rules.install_packages(bridge.child_python(), store.wheels_dir, specs, plan, on_line=on_line,
                                      on_phase=on_phase, cancel_check=cancel_check)
    return install


def _default_library_probe(library_dir, on_progress, cancel_check):
    if not os.path.isdir(library_dir):
        raise FileNotFoundError(t("Diesen Ordner gibt es nicht – anderen Ordner wählen."))
    return gs.check_library(library_dir, on_progress=on_progress, cancel_check=cancel_check)


def _default_folder_picker(parent, start: str) -> str:
    return QFileDialog.getExistingDirectory(parent, t("Library-Ordner wählen"), start or "")


def _default_ask(parent, title: str, text: str) -> bool:
    answer = QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    return answer == QMessageBox.Yes


class GenreSetupDialog(QDialog):
    """Klang-Modell einrichten (nicht modal; eine Instanz je Hauptfenster)."""

    def __init__(self, service, autocue=None, step: str = "", parent=None, *, config=None, env_probe=None,
                 installer=None, library_probe=None, folder_picker=None, ask=None, clock=None):
        super().__init__(parent)
        self._service = service
        self._autocue = autocue
        self._config = config if config is not None else _default_config()
        self._env_probe = env_probe or (lambda cfg: gs.check_environment(cfg))
        self._installer = installer or _default_installer(service)
        self._library_probe = library_probe or _default_library_probe
        self._folder_picker = folder_picker or _default_folder_picker
        self._ask = ask or _default_ask
        self._clock = clock or datetime.now

        self.setWindowTitle(t("Klang-Modell einrichten"))
        self.resize(760, 640)

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        # Library-Pruefung eigens: sie dauert auf einem Cloud-Laufwerk Minuten, Installer und
        # Umgebungspruefung sollen nicht dahinter warten.
        self._check_pool = QThreadPool(self)
        self._check_pool.setMaxThreadCount(1)
        self._signals = _Signals(self)
        self._signals.env_done.connect(self._on_env)
        self._signals.line.connect(self._on_line)
        self._signals.phase.connect(self._on_install_phase)
        self._signals.install_done.connect(self._on_installed)
        self._signals.check_progress.connect(self._on_check_progress)
        self._signals.check_done.connect(self._on_checked)

        # Zustand
        self._env: rules.Environment | None = None
        self._env_running = False
        self._device: rules.DeviceInfo | None = None
        self._device_checked = False
        self._device_error = ""
        self._device_asked = False
        self._install_phase: str | None = None
        self._install_cancel = threading.Event()
        self._library = str(self._config.get("library_dir") or "")
        self._check: gs.LibraryCheck | None = None
        self._check_running = False
        self._check_cancel = threading.Event()
        self._launch_error = ""
        self._was_building = False
        self._navigated = False
        self._await_status = False
        self._entry = step or ""
        self._use_error = ""
        self._activated_text = ""
        self._switched_on = False

        self._device_retry = QTimer(self)
        self._device_retry.setSingleShot(True)
        self._device_retry.setInterval(RETRY_MS)
        self._device_retry.timeout.connect(self._ask_device)

        self._build_ui()

        service.changed.connect(self._on_status)
        service.device_done.connect(self._on_device)
        service.build_failed.connect(self._on_build_failed)

        self._was_building = service.building()
        self.go_to_entry(step)
        self._start_env_check()

    # ------------------------------------------------------------------ Aufbau

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._step_label = QLabel()
        self._step_label.setObjectName("subtitle")
        layout.addWidget(self._step_label)

        self._stack = QStackedWidget()
        for build in (self._build_prereq, self._build_library, self._build_build, self._build_result):
            page = QWidget()
            inner = QVBoxLayout(page)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.setSpacing(8)
            build(inner)
            inner.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            self._stack.addWidget(scroll)
        layout.addWidget(self._stack, 1)

        self._status = label(status=True)
        self._status.hide()
        layout.addWidget(self._status)

        row = QHBoxLayout()
        self._back_btn = QPushButton(t("Zurück"))
        self._back_btn.clicked.connect(self._back)
        row.addWidget(self._back_btn)
        row.addStretch(1)
        self._next_btn = QPushButton(t("Weiter"))
        self._next_btn.setObjectName("startBtn")
        self._next_btn.clicked.connect(self._next)
        row.addWidget(self._next_btn)
        self._close_btn = QPushButton(t("Schließen"))
        self._close_btn.clicked.connect(self.close)
        row.addWidget(self._close_btn)
        layout.addLayout(row)

    def _build_prereq(self, layout: QVBoxLayout) -> None:
        layout.addWidget(label(gs.intro_text()))
        # Pflichtsatz, woertlich und immer sichtbar; darunter die Messwerte.
        self._gpu_sentence = label(gs.gpu_sentence(), bold=True)
        self._gpu_sentence.setObjectName("genreGpuSentence")
        layout.addWidget(self._gpu_sentence)
        self._gpu_reason = label(gs.gpu_reason())
        layout.addWidget(self._gpu_reason)

        group = QGroupBox(t("Voraussetzungen"))
        form = QGridLayout()   # QFormLayout schnitt umbrechende Werte ab (wie im Auto-Cue-Dialog)
        form.setColumnStretch(1, 1)
        self._python_value = label()
        self._packages_value = label()
        self._cards_value = label()
        self._device_value = label()
        for row, (name, value) in enumerate(((t("Python:"), self._python_value),
                                             (t("Pakete:"), self._packages_value),
                                             (t("Grafikkarte:"), self._cards_value),
                                             (t("Gerät:"), self._device_value))):
            form.addWidget(QLabel(name), row, 0, Qt.AlignTop)
            form.addWidget(value, row, 1)
        group.setLayout(form)
        layout.addWidget(group)

        self._plan_hint = label(status=True)
        layout.addWidget(self._plan_hint)
        self._cpu_install_box = QCheckBox(gs.cpu_consent_text())
        self._cpu_install_box.toggled.connect(self._refresh)
        layout.addWidget(self._cpu_install_box)

        row = QHBoxLayout()
        self._install_btn = QPushButton()
        self._install_btn.setObjectName("startBtn")
        self._install_btn.clicked.connect(self._install)
        row.addWidget(self._install_btn)
        self._cancel_install_btn = QPushButton(t("Laden abbrechen"))
        self._cancel_install_btn.setObjectName("dangerBtn")
        self._cancel_install_btn.clicked.connect(self._cancel_install)
        row.addWidget(self._cancel_install_btn)
        row.addStretch(1)
        self._recheck_btn = QPushButton(t("Erneut prüfen"))
        self._recheck_btn.clicked.connect(self._start_env_check)
        row.addWidget(self._recheck_btn)
        layout.addLayout(row)
        self._size_hint = label(rules.size_note(), status=True)
        layout.addWidget(self._size_hint)

        self._install_hint = label(status=True)
        layout.addWidget(self._install_hint)
        self._pip_log = QPlainTextEdit()
        self._pip_log.setReadOnly(True)
        self._pip_log.setMaximumBlockCount(PIP_LOG_LINES)
        self._pip_log.setMinimumHeight(120)
        self._pip_log.hide()
        layout.addWidget(self._pip_log)

    def _build_library(self, layout: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.addWidget(QLabel(t("Library-Ordner:")))
        self._library_value = PathLabel()
        row.addWidget(self._library_value, 1)
        self._choose_btn = QPushButton(t("Anderen Ordner wählen …"))
        self._choose_btn.clicked.connect(self._choose_folder)
        row.addWidget(self._choose_btn)
        layout.addLayout(row)
        layout.addWidget(label(t("Die Wahl wird auch als Library-Ordner der App gespeichert (Ziel des "
                                 "Exports)."), status=True))

        row = QHBoxLayout()
        self._check_btn = QPushButton(t("Library prüfen"))
        self._check_btn.setObjectName("startBtn")
        self._check_btn.clicked.connect(self._check_library)
        row.addWidget(self._check_btn)
        self._cancel_check_btn = QPushButton(t("Prüfung abbrechen"))
        self._cancel_check_btn.setObjectName("dangerBtn")
        self._cancel_check_btn.clicked.connect(self._cancel_check)
        row.addWidget(self._cancel_check_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self._check_bar = QProgressBar()
        self._check_bar.setTextVisible(True)
        self._check_bar.hide()
        layout.addWidget(self._check_bar)

        self._library_lines = label()
        layout.addWidget(self._library_lines)
        self._verdict_label = label(bold=True)
        layout.addWidget(self._verdict_label)
        layout.addWidget(label(t("Gelernt wird aus den Genres deiner Library; Platzhalter wie CONFLICT und "
                                 "Genres, die als Export-Ordner nicht taugen, zählen nicht. Die Prüfung liest "
                                 "nur."), status=True))

    def _build_build(self, layout: QVBoxLayout) -> None:
        self._confirm_box = QWidget()
        box = QVBoxLayout(self._confirm_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self._confirm_text = label()
        box.addWidget(self._confirm_text)
        self._download_note = label(gs.download_text(), status=True)
        box.addWidget(self._download_note)
        self._estimate = label(status=True)
        box.addWidget(self._estimate)

        # Warnkasten + eigenes Haekchen, wenn der Bau sicher ohne Grafikkarte liefe.
        self._cpu_frame = QGroupBox(gs.gpu_sentence())
        self._cpu_frame.setObjectName("genreCpuWarning")
        cpu = QVBoxLayout()
        self._cpu_reason = label()
        cpu.addWidget(self._cpu_reason)
        self._cpu_build_box = QCheckBox(gs.cpu_consent_text())
        self._cpu_build_box.toggled.connect(self._refresh)
        cpu.addWidget(self._cpu_build_box)
        retry = QHBoxLayout()
        self._device_retry_btn = QPushButton(t("Gerät erneut prüfen"))
        self._device_retry_btn.clicked.connect(self._recheck_device)
        retry.addWidget(self._device_retry_btn)
        retry.addStretch(1)
        cpu.addLayout(retry)
        self._cpu_frame.setLayout(cpu)
        box.addWidget(self._cpu_frame)
        self._device_unknown = label(status=True)
        box.addWidget(self._device_unknown)

        row = QHBoxLayout()
        self._start_btn = QPushButton(t("Modell bauen"))
        self._start_btn.setObjectName("startBtn")
        self._start_btn.clicked.connect(self._start_build)
        row.addWidget(self._start_btn)
        row.addStretch(1)
        box.addLayout(row)
        layout.addWidget(self._confirm_box)

        self._progress_box = QGroupBox(t("Fortschritt"))
        progress = QVBoxLayout()
        self._progress_label = label()
        progress.addWidget(self._progress_label)
        progress.addWidget(label(t("Du kannst das Fenster und die App schließen – der Bau läuft weiter."),
                                 status=True))
        row = QHBoxLayout()
        row.addStretch(1)
        self._cancel_build_btn = QPushButton(t("Bau abbrechen"))
        self._cancel_build_btn.setObjectName("dangerBtn")
        self._cancel_build_btn.clicked.connect(self._cancel_build)
        row.addWidget(self._cancel_build_btn)
        progress.addLayout(row)
        self._progress_box.setLayout(progress)
        layout.addWidget(self._progress_box)
        self._build_hint = label(status=True)
        layout.addWidget(self._build_hint)

    def _build_result(self, layout: QVBoxLayout) -> None:
        self._result_lines = label()
        layout.addWidget(self._result_lines)
        self._advice = label(bold=True)
        layout.addWidget(self._advice)
        row = QHBoxLayout()
        self._use_btn = QPushButton(t("Modell verwenden"))
        self._use_btn.setObjectName("startBtn")
        self._use_btn.clicked.connect(self._use_model)
        row.addWidget(self._use_btn)
        self._later_btn = QPushButton(t("Später entscheiden"))
        self._later_btn.clicked.connect(self.close)
        row.addWidget(self._later_btn)
        row.addStretch(1)
        layout.addLayout(row)
        self._next_steps = label(bold=True)
        layout.addWidget(self._next_steps)

    # ------------------------------------------------------------------ Navigation

    def step(self) -> int:
        return self._stack.currentIndex()

    def _target(self) -> int:
        """Schritt fuer den Einstieg nach dem bekannten Stand: ein laufender
        Bau zeigt Schritt 3, ein fertiger, nicht verwendeter Schritt 4."""
        status = self._service.status()
        if self._service.building():
            return STEP_BUILD
        if self._entry in ("", gs.STEP_RESULT) and gs.finished_unused(status.get("last"),
                                                                        self._service.active_version()):
            return STEP_RESULT
        return _ENTRY.get(self._entry, STEP_PREREQ)

    def go_to_entry(self, step: str) -> None:
        """Schritt fuer einen Einstieg ("" = Anfang, sonst gs.STEP_*). Ist der
        Stand noch unbekannt (Dienst liest gerade), entscheidet die erste
        Antwort — solange der Nutzer nicht selbst geblaettert hat."""
        self._entry = step or ""
        self._navigated = False
        # Der Ordner kann sich in den Einstellungen geaendert haben, seit das
        # Fenster zuletzt offen war: dann neu pruefen.
        library = str(self._config.get("library_dir") or "")
        if library != self._library:
            self._library = library
            self._drop_check()
        self._await_status = not self._service.status_known()
        self._show(self._target())

    def _show(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        if index == STEP_LIBRARY:
            self._enter_library()
        self._refresh()

    def _back(self) -> None:
        if 0 < self.step() <= STEP_RESULT:
            self._navigated = True
            self._show(self.step() - 1)

    def _next(self) -> None:
        if self.step() < STEP_RESULT and self._may_continue():
            self._navigated = True
            self._show(self.step() + 1)

    def _may_continue(self) -> bool:
        step = self.step()
        if step == STEP_PREREQ:
            return self._env is not None and self._env.python_ok and self._install_phase is None
        if step == STEP_LIBRARY:
            return self._check is not None and self._check.ready and not self._check_running
        if step == STEP_BUILD:
            return not self._service.building() and self._last() is not None
        return False

    # ------------------------------------------------------------------ Schritt 1: Voraussetzungen

    def _start_env_check(self) -> None:
        if self._env_running or self._install_phase is not None:
            return
        self._env_running = True
        probe = self._env_probe
        self._pool.start(Task(lambda: probe({}), self._signals.env_done.emit))
        self._refresh()

    def _on_env(self, env: Any) -> None:
        self._env_running = False
        if isinstance(env, Exception):
            self._env = None
            self._install_hint.setText(t("Prüfung fehlgeschlagen: {err}").format(err=env))
            self._refresh()
            return
        self._env = env
        self._device = None
        self._device_checked = False
        self._device_error = ""
        self._ask_device()
        if self.step() == STEP_LIBRARY:
            self._enter_library()
        self._refresh()

    def _ask_device(self) -> None:
        """Der Klang-Prozess "device" laedt torch: nur mit torch, nie waehrend
        einer Installation (dann spaeter erneut)."""
        env = self._env
        if env is None or not env.python_ok or env.torch_missing or self._device_checked:
            return
        if self._service.device_running():
            return
        if self._install_phase is not None:
            return
        if self._service.check_device():
            self._device_asked = True
        elif self.isVisible():
            self._device_retry.start()
        self._refresh()

    def _on_device(self, out: Any) -> None:
        if not self._device_asked:
            return
        self._device_asked = False
        self._device = None
        self._device_error = ""
        self._device_checked = True
        if isinstance(out, Exception):
            self._device_error = str(out) or type(out).__name__
        else:
            info = rules.device_info(out)
            if info is None:
                self._device_error = t("keine verwertbare Antwort")
            elif info.device is None and info.problem not in (None, rules.PROBLEM_TORCH_MISSING):
                # Zeitlimit, Fehlstart, Antwort ohne Ergebnis: gescheitert, nicht "unbekannt"
                self._device_error = info.detail or info.problem
            else:
                self._device = info
        self._refresh()

    def _recheck_device(self) -> None:
        self._device = None
        self._device_error = ""
        self._device_checked = False
        self._ask_device()
        self._refresh()

    def _plan(self) -> rules.TorchPlan | None:
        env = self._env
        if env is None or not env.python_ok:
            return None
        if not env.torch_missing and not self._device_checked:
            return rules.TorchPlan(rules.PLAN_NOTHING)   # erst die Antwort zeigt, ob torch ersetzt wird
        return rules.torch_plan(env.cards, self._device, torch_installed=not env.torch_missing)

    @staticmethod
    def _busy_text() -> str:
        return t("Während Auto-Cue arbeitet (Bau, Cues setzen), wird nichts installiert.")

    def _install_refusal(self) -> str | None:
        """Warum JETZT nicht installiert wird (None: es darf)."""
        autocue = self._autocue
        if autocue is not None and (view.building(autocue.snapshot()) or autocue.is_writing()):
            return self._busy_text()
        blocker = autocue.install_blocker() if autocue is not None else None
        blocker = blocker or self._service.install_guard()
        if blocker is None:
            return None
        if blocker == "device_check":
            return t("Während Auto-Cue das Gerät prüft, wird nichts installiert – danach erneut versuchen.")
        if blocker == "lernen":
            return t("Während Auto-Cue prüft, ob neu gelernt wird, wird nichts installiert – danach erneut versuchen.")
        if blocker == "installation":   # AutoCueService.INSTALL_RUNNING
            return t("In einem anderen Einrichtungsfenster wird gerade installiert – danach erneut versuchen.")
        if blocker in (gs.GUARD_BUILD, gs.GUARD_DEVICE, gs.GUARD_RUN):
            return gs.sound_busy_text()
        return self._busy_text()

    def _install(self) -> None:
        env, plan = self._env, self._plan()
        if env is None or plan is None or self._install_phase is not None:
            return
        specs = gs.install_specs(env, plan)
        if not specs:
            return
        if plan.needs_cpu_consent and any(rules.requirement_name(s) == rules.TORCH for s in specs) \
                and not self._cpu_install_box.isChecked():
            return
        refusal = self._install_refusal()
        if refusal is not None:
            self._install_hint.setText(refusal)
            self._refresh()
            return
        if plan.replaces and not self._ask(self, t("torch ersetzen?"), t(
                "Das vorhandene torch wird durch die Variante mit Grafikkarten-Unterstützung ersetzt (lädt rund "
                "{gb} GB). Fortfahren?").format(gb=round(plan.size_gb or 0))):
            return
        # NACH der Rueckfrage (modal, Ereignisschleife laeuft): pruefen und
        # sperren im selben Durchlauf.
        refusal = self._install_refusal()
        token = None
        if refusal is None and self._autocue is not None:
            token = self._autocue.begin_install()
            if token is None:
                refusal = self._install_refusal() or self._busy_text()
        if refusal is not None:
            self._install_hint.setText(refusal)
            self._refresh()
            return
        self._device_retry.stop()
        self._install_cancel.clear()
        self._install_phase = rules.PHASE_DOWNLOAD
        self._pip_log.clear()
        self._pip_log.show()
        self._install_hint.setText(t("Lade Pakete … (abbrechbar, es wird noch nichts installiert; Schließen des "
                                     "Fensters bricht das Laden ab)"))
        installer, signals, cancel = self._installer, self._signals, self._install_cancel
        release = self._autocue.release_install if self._autocue is not None else (lambda _token: None)
        self._pool.start(Task(lambda: installer(specs, plan, signals.line.emit, signals.phase.emit, cancel.is_set),
                              released(release, token, signals.install_done.emit)))
        self._refresh()

    def _cancel_install(self) -> None:
        if self._install_phase == rules.PHASE_DOWNLOAD:
            self._install_cancel.set()

    def _on_line(self, line: str) -> None:
        self._pip_log.appendPlainText(line)

    def _on_install_phase(self, phase: str) -> None:
        if self._install_phase is None:
            return
        self._install_phase = phase
        if phase == rules.PHASE_INSTALL:
            self._install_hint.setText(t("Installiere … (nicht abbrechbar – bitte warten, bis es fertig ist)"))
        self._refresh()

    def _on_installed(self, result: Any) -> None:
        self._install_phase = None
        if isinstance(result, Exception):
            self._install_hint.setText(t("Installieren fehlgeschlagen: {err}").format(err=result))
        elif result.ok:
            self._install_hint.setText(t("Installiert.") + " " + gs.no_restart_text())
            self._cpu_install_box.setChecked(False)
            self._start_env_check()   # danach die Geraetepruefung
        else:
            self._install_hint.setText(gs.install_failure_text(result))
        self._refresh()

    # ------------------------------------------------------------------ Schritt 2: Library

    def _enter_library(self) -> None:
        self._library_value.set_path(self._library or t("(kein Ordner gewählt)"))
        if self._check is None and self._library and not self._check_running \
                and not self._verdict_label.text():
            self._check_library()

    def _choose_folder(self) -> None:
        chosen = self._folder_picker(self, self._library)
        if not chosen:
            return
        self._library = os.path.normpath(chosen)
        try:
            self._config.set("library_dir", self._library)
            self._config.save()
        except Exception as exc:  # noqa: BLE001
            self._set_status(t("Einstellung nicht gespeichert: {err}").format(err=exc))
        self._library_value.set_path(self._library)
        self._drop_check()
        self._check_library()

    def _drop_check(self) -> None:
        """Pruefung des bisherigen Ordners verwerfen. Laeuft sie noch, bricht sie
        ab; ihr Ergebnis weist _on_checked ab, weil der Ordner nicht mehr passt."""
        self._check_cancel.set()
        self._check_running = False
        self._check = None
        self._check_bar.hide()
        self._library_lines.setText("")
        self._verdict_label.setText("")

    def _check_library(self) -> None:
        if not self._library or self._check_running:
            return
        self._check_running = True
        self._check = None
        self._check_cancel = threading.Event()
        self._check_bar.setRange(0, 0)
        self._check_bar.setFormat("")
        self._check_bar.show()
        self._library_lines.setText("")
        self._verdict_label.setText(t("Library wird geprüft … (Schließen des Fensters bricht die Prüfung ab)"))
        probe, signals, cancel, folder = self._library_probe, self._signals, self._check_cancel, self._library

        def progress(*args):
            numbers = [a for a in args if isinstance(a, int) and not isinstance(a, bool)]
            if len(numbers) >= 2:
                signals.check_progress.emit(numbers[0], numbers[1])

        self._check_pool.start(Task(lambda: probe(folder, progress, cancel.is_set),
                              lambda out: signals.check_done.emit(folder, out)))
        self._refresh()

    def _cancel_check(self) -> None:
        if self._check_running:
            self._check_cancel.set()

    def _on_check_progress(self, current: int, total: int) -> None:
        if not self._check_running or total <= 0:
            return
        self._check_bar.setRange(0, total)
        self._check_bar.setValue(min(current, total))
        self._check_bar.setFormat(f"{current}/{total}")

    def _on_checked(self, folder: Any, out: Any) -> None:
        if folder != self._library:
            return   # Ergebnis fuer einen inzwischen abgewaehlten Ordner
        cancelled = self._check_cancel.is_set() or isinstance(out, gs.CheckCancelled)
        self._check_running = False
        self._check_bar.hide()
        if cancelled:
            self._check = None
            self._verdict_label.setText(t("Prüfung abgebrochen."))
        elif isinstance(out, Exception):
            self._check = None
            self._verdict_label.setText(t("Prüfung fehlgeschlagen: {err}").format(err=out))
        else:
            self._check = out
            self._library_lines.setText("\n".join(gs.library_lines(out)))
            self._verdict_label.setText(gs.verdict_text(out))
        self._refresh()

    # ------------------------------------------------------------------ Schritt 3: Bau

    def _missing_for_build(self) -> list[str]:
        return list(self._env.missing) if self._env is not None else []

    def _needs_cpu_consent(self) -> bool:
        """Der Bau liefe sicher ohne Grafikkarte — oder die Geraetepruefung ist
        gescheitert (dann ist es nicht sicher)."""
        return rules.needs_cpu_consent(self._device) or bool(self._device_error)

    def _may_start(self) -> bool:
        if self._check is None or not self._check.ready:
            return False
        if self._env is None or self._missing_for_build() or not self._device_checked:
            return False
        if self._needs_cpu_consent() and not self._cpu_build_box.isChecked():
            return False
        return self._service.start_refusal() is None

    def _start_build(self) -> None:
        if not self._may_start():
            return
        self._launch_error = ""
        # Grafikspeicher belegt: "auto" pruefte neu und braeche mit karte_voll ab,
        # das Haekchen verlangt aber ausdruecklich den Prozessor.
        card_full = self._device is not None and self._device.problem == rules.PROBLEM_CARD_FULL
        device = "cpu" if card_full and self._cpu_build_box.isChecked() else "auto"
        refusal = self._service.start_build(self._check.library_dir or self._library, self._check.choice,
                                            self._check.counts, device=device)
        self._cpu_build_box.setChecked(False)   # gilt nur fuer diesen einen Start
        if refusal is not None:
            self._launch_error = gs.refusal_text(refusal)
        self._refresh()

    def _on_build_failed(self, text: str) -> None:
        self._was_building = False
        self._launch_error = t("Der Bau konnte nicht starten: {err}").format(err=text)
        self._refresh()

    def _cancel_build(self) -> None:
        if not self._service.building():
            return
        if not self._ask(self, t("Bau abbrechen?"), t(
                "Der Bau hält nach dem laufenden Track an; es wird nichts eingeschaltet. Abbrechen?")):
            return
        self._service.cancel_build()

    # ------------------------------------------------------------------ Schritt 4: Ergebnis

    def _last(self) -> dict | None:
        last = self._service.status().get("last")
        return last if isinstance(last, dict) else None

    def _use_model(self) -> None:
        last = self._last()
        if not gs.finished_unused(last, self._service.active_version()):
            return
        self._use_error = ""
        try:
            self._service.use_model(last["version"])
        except (ValueError, OSError) as exc:
            self._use_error = t("Modell konnte nicht eingeschaltet werden: {err}").format(err=exc)
            self._refresh()
            return
        self._switched_on = True
        try:
            self._config.set("genre_sound_enabled", True)
            self._config.save()
        except Exception as exc:  # noqa: BLE001
            self._set_status(t("Einstellung nicht gespeichert: {err}").format(err=exc))
        self._activated_text = gs.next_steps_text()
        self._refresh()

    # ------------------------------------------------------------------ Dienst-Stand

    def _on_status(self) -> None:
        building = self._service.building()
        if self._await_status and self._service.status_known():
            self._await_status = False
            if not self._navigated:
                target = self._target()
                self._was_building = building
                if target != self.step():
                    self._show(target)
                    return
        if building and not self._was_building and not self._navigated and self.step() in (
                STEP_PREREQ, STEP_LIBRARY):
            self._was_building = True
            self._show(STEP_BUILD)   # ein Bau begann ausserhalb des Dialogs
            return
        if not building and self._was_building:
            self._was_building = False
            if self.step() == STEP_BUILD and self._last() is not None:
                self._show(STEP_RESULT)
                return
        self._was_building = building
        self._refresh()

    # ------------------------------------------------------------------ Anzeige

    def _set_status(self, text: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))

    def _refresh(self, *_args) -> None:
        step = self.step()
        self._step_label.setText(t("Schritt {n} von {total}: {name}").format(
            n=step + 1, total=STEPS, name=t(_STEP_NAMES[step])))
        self._refresh_prereq()
        self._refresh_library()
        self._refresh_build()
        self._refresh_result()
        self._back_btn.setEnabled(step > STEP_PREREQ and self._install_phase is None)
        self._next_btn.setVisible(step < STEP_RESULT)
        self._next_btn.setEnabled(self._may_continue())
        self._close_btn.setEnabled(self._install_phase != rules.PHASE_INSTALL)

    def _refresh_prereq(self) -> None:
        env = self._env
        if env is None:
            waiting = t("wird geprüft …")
            for value in (self._python_value, self._packages_value, self._cards_value):
                value.setText(waiting)
        else:
            self._python_value.setText(gs.python_text(env))
            self._packages_value.setText(rules.packages_text(env))
            self._cards_value.setText(rules.cards_text(env.cards))
        if self._device_error:
            self._device_value.setText(t("konnte nicht geprüft werden: {err}").format(err=self._device_error))
        else:
            self._device_value.setText(gs.device_text(env, self._device, checked=self._device_checked))
        plan = self._plan()
        specs = gs.install_specs(env, plan) if env is not None and plan is not None else []
        torch_in = any(rules.requirement_name(s) == rules.TORCH for s in specs)
        cpu_needed = plan is not None and plan.needs_cpu_consent and torch_in
        busy = self._install_phase is not None
        # Die eigene Geraetepruefung laedt torch: die Knoepfe warten auf sie.
        own_check = self._service.device_running()
        self._install_btn.setToolTip(gs.sound_busy_text() if own_check else "")
        hint = rules.plan_text(plan) if plan is not None else ""
        if self._device is not None and self._device.problem in (rules.PROBLEM_NO_CARD,
                                                                  rules.PROBLEM_CARD_UNUSABLE):
            hint = (rules.device_problem_text(self._device.problem, self._device.detail) + " " + hint).strip()
        if cpu_needed:
            hint = (hint + " " + t("Ohne NVIDIA-Grafikkarte wird die Variante für den Prozessor installiert – nur "
                                   "mit dem Häkchen.")).strip()
        self._plan_hint.setText(hint)
        self._plan_hint.setVisible(bool(hint))
        self._cpu_install_box.setVisible(cpu_needed)
        self._install_btn.setVisible(bool(specs))
        if specs:
            self._install_btn.setText(rules.install_button_text(plan, specs))
        self._install_btn.setEnabled(bool(specs) and not busy and not own_check
                                     and (not cpu_needed or self._cpu_install_box.isChecked()))
        self._size_hint.setVisible(bool(specs) and torch_in and plan is not None
                                   and plan.variant in (rules.VARIANT_NEW, rules.VARIANT_OLD))
        self._cancel_install_btn.setVisible(busy)
        self._cancel_install_btn.setEnabled(self._install_phase == rules.PHASE_DOWNLOAD)
        self._recheck_btn.setEnabled(not busy and not self._env_running)
        self._install_hint.setVisible(bool(self._install_hint.text()))

    def _refresh_library(self) -> None:
        self._library_value.set_path(self._library or t("(kein Ordner gewählt)"))
        self._check_btn.setEnabled(bool(self._library) and not self._check_running)
        self._cancel_check_btn.setVisible(self._check_running)
        self._choose_btn.setEnabled(not self._check_running)
        self._library_lines.setVisible(bool(self._library_lines.text()))
        self._verdict_label.setVisible(bool(self._verdict_label.text()))

    def _refresh_build(self) -> None:
        building = self._service.building()
        status = self._service.status()
        self._confirm_box.setVisible(not building)
        self._progress_box.setVisible(building)
        if self._check is not None and self._check.ready:
            self._confirm_text.setText(gs.build_text(self._check))
            self._estimate.setText(gs.estimate_text(self._check.examples, self._device))
        else:
            self._confirm_text.setText(t("Zuerst in Schritt 2 die Library prüfen."))
            self._estimate.setText("")
        self._estimate.setVisible(bool(self._estimate.text()))
        cpu = self._needs_cpu_consent()
        self._cpu_frame.setVisible(cpu)
        card_full = self._device is not None and self._device.problem == rules.PROBLEM_CARD_FULL
        self._device_retry_btn.setVisible(bool(self._device_error) or (cpu and card_full))
        self._device_retry_btn.setEnabled(not self._service.device_running())
        if self._device_error:
            self._cpu_reason.setText(t("Das Gerät konnte nicht geprüft werden ({err}) – der Bau könnte ohne "
                                       "Grafikkarte laufen.").format(err=self._device_error))
        elif cpu:
            self._cpu_reason.setText(t("Der Bau würde ohne Grafikkarte laufen: {reason}").format(
                reason=rules.device_problem_text(self._device.problem, self._device.detail)))
        missing = self._missing_for_build()
        if missing:
            self._device_unknown.setText(t("Es fehlen noch: {names} – in Schritt 1 installieren.").format(
                names=", ".join(missing)))
        elif self._env is not None and not self._device_checked:
            self._device_unknown.setText(t("Gerät wird geprüft …"))
        else:
            self._device_unknown.setText("")
        self._device_unknown.setVisible(bool(self._device_unknown.text()))
        self._start_btn.setEnabled(self._may_start())
        if building:
            self._progress_label.setText("\n".join(gs.progress_lines(status, now=self._now(status))))
            self._cancel_build_btn.setEnabled(status.get("stop_requested") is not True)
            hint = ""
        else:
            refusal = self._service.start_refusal()
            hint = self._launch_error or (gs.refusal_text(refusal) if refusal is not None else "")
        self._build_hint.setText(hint)
        self._build_hint.setVisible(bool(hint))

    def _now(self, status: dict) -> datetime:
        now = self._clock()
        started = gs.parse_time(status.get("started_at"))
        if started is not None and started.tzinfo is not None and now.tzinfo is None:
            now = now.astimezone(started.tzinfo)
        return now

    def _refresh_result(self) -> None:
        last = self._last()
        if last is None:
            self._result_lines.setText(t("Noch kein Ergebnis – zuerst ein Modell bauen."))
            offer = False
        else:
            self._result_lines.setText("\n".join(gs.result_lines(last, log_path=self._service.log_path())))
            offer = gs.finished_unused(last, self._service.active_version()) and not self._switched_on
        self._use_btn.setVisible(offer)
        self._later_btn.setVisible(offer)
        advice = self._use_error
        if not advice and offer and not gs.use_advised(last):
            advice = gs.advice_text()
        self._advice.setText(advice)
        self._advice.setVisible(bool(advice))
        self._next_steps.setText(self._activated_text)
        self._next_steps.setVisible(bool(self._activated_text))

    # ------------------------------------------------------------------ Fenster

    def _may_close(self) -> bool:
        if self._install_phase == rules.PHASE_INSTALL:
            self._set_status(t("Die Installation läuft – bitte warten, bis sie fertig ist (jetzt nicht mehr "
                               "abbrechbar)."))
            return False
        return True

    def showEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().showEvent(event)
        self._service.set_dialog_open(True)
        if not self._device_checked:
            self._ask_device()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt)
        if not self._may_close():
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:
        """Esc, Schliessen, "Spaeter entscheiden": Laden und Library-Pruefung
        abbrechen; ein Bau laeuft weiter."""
        if not self._may_close():
            return
        if self._install_phase == rules.PHASE_DOWNLOAD:
            self._install_cancel.set()
        self._check_cancel.set()
        self._device_retry.stop()
        self._service.set_dialog_open(False)
        super().reject()

    def dispose(self) -> None:
        """Fuer Tests und das Hauptfenster: Hintergrundarbeit abwarten."""
        self._install_cancel.set()
        self._check_cancel.set()
        self._device_retry.stop()
        self._pool.waitForDone(5000)
        self._check_pool.waitForDone(5000)


def open_setup_dialog(parent, service, autocue_service=None, step: str = "", **kw) -> GenreSetupDialog:
    """Einstieg aus MainWindow.open_genre_setup: EINE Instanz je Hauptfenster;
    ist sie offen, kommt sie nach vorn und springt zum Einstieg. kw: Nahtstellen
    des Dialogs (Tests)."""
    service.start()
    dialog = getattr(parent, _ATTR, None) if parent is not None else None
    if dialog is None:
        dialog = GenreSetupDialog(service, autocue_service, step, parent, **kw)
        if parent is not None:
            setattr(parent, _ATTR, dialog)
    else:
        dialog.go_to_entry(step)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
