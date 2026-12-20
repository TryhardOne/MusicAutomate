"""
AutoCueSetupDialog — Einrichtung von Auto-Cue in einem Fenster mit vier
Schritten: 1 Voraussetzungen, 2 Library pruefen, 3 Modell
bauen, 4 Ergebnis. Einstieg ueber MainWindow.open_autocue_setup (Modul
Auto-Cue und Einstellungen, Signal autocue_setup_requested; M1a).

Was entschieden wird (Texte, Plaene, Deutung), steht Qt-frei in
core/autocue_setup.py; dieser Dialog zeigt es nur und loest aus.

Regeln:
- Jeder autocue-Aufruf geht UEBER den sitzungsweiten AutoCueService
  (run_setup_job: setup_check, setup_apply, train, train_cancel, model_use,
  device_check) — immer nur ein Auftrag, nie ein zweiter Weg.
- Ausnahmen, die NICHT autocue sind und im Pool dieses Dialogs laufen (nie
  im GUI-Thread): die Pruefung der Voraussetzungen (find_spec, ffmpeg,
  nvidia-smi — ausdruecklich ohne autocue), die Paket-Installation
  (pip in zwei Phasen), ffmpeg (tool_installer.ensure_ffmpeg) und der
  Blick, ob der Library-Ordner existiert (Netzlaufwerk/Cloud-Laufwerk).
- Waehrend einer Installation (Pakete in beiden Phasen, ffmpeg) haelt der
  Dienst die Sperre AutoCueService.begin_install: er startet dann keinen
  autocue-Prozess, der torch bzw. das Modell laedt. Gepruefte Belegung
  (_autocue_busy) und Sperre im selben Durchlauf des GUI-Threads, NACH einer
  Rueckfrage (die laesst die Ereignisschleife laufen). Freigegeben wird aus
  dem Installer-Auftrag selbst, wenn er zu Ende ist (_released) — auch wenn
  das Fenster inzwischen zu oder geloescht ist.
- Ein Bau wird nie beendet (nur "lernen --abbrechen"); Phase 2 der
  Installation ist nicht abbrechbar — das Fenster laesst sich dann nicht
  schliessen.
- autocue_enabled wird ERST nach erfolgreichem "Modell verwenden"
  eingeschaltet.

Aussehen und Bausteine wie SkipListDialog und ExportCriteriaDialog:
QVBoxLayout 12/8, Hinweise als "statusLabel" mit Zeilenumbruch, primaerer
Knopf "startBtn", Abbruch "dangerBtn", Knopfzeile mit Stretch und
"Schliessen" rechts, QThreadPool(maxThreadCount 1) mit Signal-QObject als
Kind des Dialogs.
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
from musicautomate.core import genre_setup
from musicautomate.core.i18n import t
from musicautomate.gui.widgets import setup_widgets as _widgets

STEP_PREREQ, STEP_LIBRARY, STEP_BUILD, STEP_RESULT, PAGE_OLD = range(5)
STEPS = 4
_STEP_NAMES = ("Voraussetzungen", "Library prüfen", "Modell bauen", "Ergebnis")
# Einstieg (autocue_view.SETUP_STEP_*) -> Schritt
_ENTRY = {view.SETUP_STEP_LIBRARY: STEP_LIBRARY, view.SETUP_STEP_BUILD: STEP_BUILD,
          view.SETUP_STEP_RESULT: STEP_RESULT}
# So lange wartet ein Auftrag, wenn der Dienst ihn (noch) nicht annimmt
# (Dienst startet erst nach dem ersten Anzeigen des Hauptfensters).
RETRY_MS = 1000
PIP_LOG_LINES = 400
_ATTR = "_autocue_setup_dialog"


class _Signals(QObject):
    env_done = Signal(object)        # rules.Environment | Exception
    folder_done = Signal(object, bool)  # Pfad (object: ein Surrogat bliebe als str nicht erhalten), existiert
    line = Signal(str)               # Zeile der pip-/ffmpeg-Ausgabe
    phase = Signal(str)              # rules.PHASE_*
    install_done = Signal(object)    # rules.InstallResult | Exception
    ffmpeg_done = Signal(object)     # Pfad | None | Exception


# Bausteine teilen sich beide Einrichtungs-Dialoge (gui/widgets/setup_widgets.py);
# die alten Namen bleiben fuer Aufrufer und Tests.
_Task = _widgets.Task
_label = _widgets.label
_breakable = _widgets.breakable
_PathLabel = _widgets.PathLabel
_WrapCheck = _widgets.WrapCheck
_released = _widgets.released


def _same_path(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _default_config():
    from musicautomate.core.config import Config
    return Config()


def _default_installer(specs, plan, on_line, on_phase, cancel_check):
    return rules.install_packages(bridge.child_python(), rules.wheels_dir(bridge.default_work_dir()), specs, plan,
                                  on_line=on_line, on_phase=on_phase, cancel_check=cancel_check)


def _default_ffmpeg(log):
    from musicautomate.core import tool_installer
    return tool_installer.ensure_ffmpeg(log)


def _default_folder_picker(parent, start: str) -> str:
    return QFileDialog.getExistingDirectory(parent, t("Library-Ordner wählen"), start or "")


def _default_ask(parent, title: str, text: str) -> bool:
    answer = QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
    return answer == QMessageBox.Yes


class AutoCueSetupDialog(QDialog):
    """Einrichtung von Auto-Cue (nicht modal; eine Instanz je Hauptfenster)."""

    def __init__(self, service, step: str = "", parent=None, *, config=None, env_probe=None, installer=None,
                 ffmpeg_installer=None, folder_picker=None, ask=None, clock=None):
        super().__init__(parent)
        self._service = service
        self._config = config if config is not None else _default_config()
        self._env_probe = env_probe or (lambda cfg: rules.check_environment(cfg))
        self._installer = installer or _default_installer
        self._ffmpeg_installer = ffmpeg_installer or _default_ffmpeg
        self._folder_picker = folder_picker or _default_folder_picker
        self._ask = ask or _default_ask
        self._clock = clock or datetime.now

        self.setWindowTitle(t("Auto-Cue einrichten"))
        self.resize(760, 640)

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._signals = _Signals(self)
        self._signals.env_done.connect(self._on_env)
        self._signals.folder_done.connect(self._on_folder)
        self._signals.line.connect(self._on_line)
        self._signals.phase.connect(self._on_install_phase)
        self._signals.install_done.connect(self._on_installed)
        self._signals.ffmpeg_done.connect(self._on_ffmpeg)

        # Zustand
        self._env: rules.Environment | None = None
        self._env_running = False
        self._device: rules.DeviceInfo | None = None
        self._device_checked = False   # geraet beantwortet bzw. unmoeglich (dann unbekannt)
        # geraet ist gescheitert, obwohl das autocue es kann: der Start verlangt
        # dann das Haekchen fuer den Bau ohne Grafikkarte
        self._device_error = ""
        self._want_device = False
        self._install_phase: str | None = None
        self._install_cancel = threading.Event()
        self._ffmpeg_running = False
        self._queue: list[tuple[str, dict]] = []
        self._running: str | None = None
        self._refused_once = False
        self._library = str(self._config.get("library_dir") or "")
        self._folder_exists: bool | None = None
        self._auto_check = False
        self._check_doc: dict | None = None
        self._verdict: rules.LibraryVerdict | None = None
        self._was_building = False
        self._navigated = False
        self._entry = step or ""
        self._old = False
        self._await_learning = False
        self._activated_text = ""
        self._use_error = ""
        self._switched_on = False

        self._retry = QTimer(self)
        self._retry.setSingleShot(True)
        self._retry.setInterval(RETRY_MS)
        self._retry.timeout.connect(self._pump_jobs)

        self._build_ui()

        service.setup_result.connect(self._on_setup_result)
        service.setup_progress.connect(self._on_check_progress)
        service.setup_phase.connect(self._on_check_phase)
        service.setup_started.connect(self._refresh)
        service.changed.connect(self._on_snapshot)

        snap = service.snapshot()
        self._was_building = view.building(snap)
        self._old = snap.features == ()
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
        for build in (self._build_prereq, self._build_library, self._build_build, self._build_result,
                      self._build_old):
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

        self._status = _label(status=True)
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
        layout.addWidget(_label(t(
            "Auto-Cue lernt aus DEINEN von Hand gesetzten Serato-Cues und schlägt für neue Tracks Cues vor. Es "
            "braucht MP3s, die Serato analysiert hat. Nur EIN Rechner je Library darf Cues schreiben. Der Bau des "
            "Modells läuft im Hintergrund weiter, auch wenn dieses Fenster zu ist.")))
        # Pflichtsatz zur Grafikkarte, woertlich und immer sichtbar.
        self._gpu_sentence = _label(rules.gpu_sentence(), bold=True)
        self._gpu_sentence.setObjectName("autocueGpuSentence")
        layout.addWidget(self._gpu_sentence)
        layout.addWidget(_label(rules.gpu_reason()))

        group = QGroupBox(t("Voraussetzungen"))
        # QGridLayout statt QFormLayout: QFormLayout gab umbrechenden Werten
        # (Grund des Geraets, Kartenname) nur eine Zeile Hoehe — der Rest war
        # abgeschnitten (offscreen-Bild 04.12.2026).
        form = QGridLayout()
        form.setColumnStretch(1, 1)
        self._python_value = _label()
        self._packages_value = _label()
        self._ffmpeg_value = _label()
        self._cards_value = _label()
        self._device_value = _label()
        for row, (name, value) in enumerate(((t("Python:"), self._python_value),
                                             (t("Pakete:"), self._packages_value),
                                             (t("ffmpeg:"), self._ffmpeg_value),
                                             (t("Grafikkarte:"), self._cards_value),
                                             (t("Gerät:"), self._device_value))):
            form.addWidget(QLabel(name), row, 0, Qt.AlignTop)
            form.addWidget(value, row, 1)
        group.setLayout(form)
        layout.addWidget(group)

        self._plan_hint = _label(status=True)
        layout.addWidget(self._plan_hint)
        self._cpu_install_box = QCheckBox(rules.cpu_consent_text())
        self._cpu_install_box.toggled.connect(self._refresh)
        layout.addWidget(self._cpu_install_box)

        row = QHBoxLayout()
        self._install_btn = QPushButton()
        self._install_btn.setObjectName("startBtn")
        self._install_btn.clicked.connect(self._install)
        row.addWidget(self._install_btn)
        self._ffmpeg_btn = QPushButton(t("ffmpeg installieren"))
        self._ffmpeg_btn.clicked.connect(self._install_ffmpeg)
        row.addWidget(self._ffmpeg_btn)
        self._cancel_install_btn = QPushButton(t("Laden abbrechen"))
        self._cancel_install_btn.setObjectName("dangerBtn")
        self._cancel_install_btn.clicked.connect(self._cancel_install)
        row.addWidget(self._cancel_install_btn)
        row.addStretch(1)
        self._recheck_btn = QPushButton(t("Erneut prüfen"))
        self._recheck_btn.clicked.connect(self._start_env_check)
        row.addWidget(self._recheck_btn)
        layout.addLayout(row)
        self._size_hint = _label(rules.size_note(), status=True)
        layout.addWidget(self._size_hint)

        self._install_hint = _label(status=True)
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
        self._library_value = _PathLabel()
        row.addWidget(self._library_value, 1)
        self._choose_btn = QPushButton(t("Anderen Ordner wählen …"))
        self._choose_btn.clicked.connect(self._choose_folder)
        row.addWidget(self._choose_btn)
        layout.addLayout(row)
        self._folder_note = _label(t("Die Wahl wird auch als Library-Ordner der App gespeichert (Ziel des "
                                     "Exports)."), status=True)
        layout.addWidget(self._folder_note)
        self._folder_hint = _label(status=True)
        layout.addWidget(self._folder_hint)
        self._prereq_missing = _label(t("Erst Schritt 1 abschließen: es fehlen noch Voraussetzungen."), status=True)
        layout.addWidget(self._prereq_missing)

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

        self._library_lines = _label()
        layout.addWidget(self._library_lines)
        self._verdict_label = _label(bold=True)
        layout.addWidget(self._verdict_label)
        layout.addWidget(_label(rules.not_learned_text(), status=True))

    def _build_build(self, layout: QVBoxLayout) -> None:
        self._confirm_box = QWidget()
        box = QVBoxLayout(self._confirm_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self._confirm_text = _label()
        box.addWidget(self._confirm_text)
        self._machine_row = _WrapCheck(t("Auto-Cue schreibt für diese Library nur auf DIESEM Rechner. Auf keinem "
                                         "anderen Rechner setzt Auto-Cue Cues in dieselbe Library."))
        self._machine_box = self._machine_row.box
        machine_help = t("Das Protokoll, welche Cues von Auto-Cue stammen, liegt je Rechner; ein zweiter Rechner "
                         "würde mit fremden Auto-Cues lernen und Tracks doppelt anfassen.")
        self._machine_box.setToolTip(machine_help)
        self._machine_box.toggled.connect(self._refresh)
        box.addWidget(self._machine_row)
        box.addWidget(_label(machine_help, status=True))
        self._library_change_row = _WrapCheck()
        self._library_change_box = self._library_change_row.box
        self._library_change_box.toggled.connect(self._refresh)
        box.addWidget(self._library_change_row)

        # Warnkasten + eigenes Haekchen, wenn der Bau sicher ohne Grafikkarte liefe.
        self._cpu_frame = QGroupBox(rules.gpu_sentence())
        self._cpu_frame.setObjectName("autocueCpuWarning")
        cpu = QVBoxLayout()
        self._cpu_reason = _label()
        cpu.addWidget(self._cpu_reason)
        self._cpu_build_box = QCheckBox(rules.cpu_consent_text())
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
        self._device_unknown = _label(status=True)
        box.addWidget(self._device_unknown)

        box.addWidget(_label(t("Serato muss für den Bau nicht geschlossen sein – der Bau liest nur. Erst „Cues "
                               "setzen“ braucht ein geschlossenes Serato. Der Bau kann je nach Größe der Library "
                               "und Rechner lange dauern (Messwerte stehen in der Anleitung)."), status=True))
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
        self._progress_label = _label()
        progress.addWidget(self._progress_label)
        progress.addWidget(_label(t("Du kannst das Fenster schließen – der Bau läuft weiter."), status=True))
        row = QHBoxLayout()
        row.addStretch(1)
        self._cancel_build_btn = QPushButton(t("Bau abbrechen"))
        self._cancel_build_btn.setObjectName("dangerBtn")
        self._cancel_build_btn.clicked.connect(self._cancel_build)
        row.addWidget(self._cancel_build_btn)
        progress.addLayout(row)
        self._progress_box.setLayout(progress)
        layout.addWidget(self._progress_box)
        self._build_hint = _label(status=True)
        layout.addWidget(self._build_hint)

    def _build_result(self, layout: QVBoxLayout) -> None:
        self._result_lines = _label()
        layout.addWidget(self._result_lines)
        self._advice = _label(bold=True)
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
        self._next_steps = _label(bold=True)
        layout.addWidget(self._next_steps)

    def _build_old(self, layout: QVBoxLayout) -> None:
        self._old_text = _label(rules.old_autocue_text(), bold=True)
        layout.addWidget(self._old_text)
        self._old_detail = _label(status=True)
        layout.addWidget(self._old_detail)

    # ------------------------------------------------------------------ Navigation

    def step(self) -> int:
        return self._stack.currentIndex()

    def go_to_entry(self, step: str) -> None:
        """Schritt fuer einen Einstieg ("" = Anfang, sonst SETUP_STEP_*)."""
        self._entry = step or ""
        self._navigated = False
        # neu bestimmen: folgt der Nutzer dem Rat (Ordnerfeld leeren), kennt der
        # Dienst inzwischen ein neues autocue
        self._old = self._service.snapshot().features == ()
        if self._old:
            self._show(PAGE_OLD)
            return
        target = _ENTRY.get(self._entry, STEP_PREREQ)
        self._await_learning = False
        if target == STEP_BUILD:
            snap = self._service.snapshot()
            state = snap.learning.get("state") if isinstance(snap.learning, dict) else None
            if state not in ("bereit", "laeuft"):
                # Stand des Baus noch unbekannt (lernstand kommt gleich):
                # Schritt 3 zeigen und danach entscheiden.
                self._await_learning = True
            elif not view.building(snap):
                target = STEP_LIBRARY  # "Modell neu bauen" = ab Schritt 2
        self._show(target)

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
        snap = self._service.snapshot()
        if step == STEP_PREREQ:
            return self._env is not None and self._env.start_ready and self._install_phase is None
        if step == STEP_LIBRARY:
            return self._verdict is not None and self._verdict.can_continue and self._running != "setup_check"
        if step == STEP_BUILD:
            return not view.building(snap) and self._last(snap) is not None
        return False

    # ------------------------------------------------------------------ Auftraege an den Dienst

    def _request(self, action: str, **kw) -> None:
        self._queue = [(a, k) for a, k in self._queue if a != action] + [(action, kw)]
        self._pump_jobs()
        self._refresh()  # auch wenn er nur eingereiht ist (Knoepfe sperren)

    def _pump_jobs(self) -> None:
        if self._running is not None or not self._queue:
            return
        action, kw = self._queue[0]
        if self._service.run_setup_job(action, **kw):
            self._queue.pop(0)
            self._running = action
            if self._refused_once:
                # Der Dienst lief beim Oeffnen noch nicht: jetzt den Stand holen.
                self._refused_once = False
                self._service.set_setup_open(self.isVisible())
            self._set_status("")
        else:
            self._refused_once = True
            if action != "device_check":
                self._set_status(t("Wartet auf Auto-Cue …"))
            if self.isVisible() or not self._retry.isActive():
                self._retry.start()
        self._refresh()

    def _on_setup_result(self, action: str, payload: dict) -> None:
        if action != self._running:
            return
        self._running = None
        handler = {
            "device_check": self._on_device,
            "setup_check": self._on_checked,
            "setup_apply": self._on_applied,
            "train": self._on_train,
            "train_cancel": self._on_train_cancel,
            "model_use": self._on_used,
        }.get(action)
        if handler is not None:
            handler(payload)
        self._pump_jobs()
        self._refresh()

    @staticmethod
    def _doc(payload: dict) -> dict | None:
        result = payload.get("result") or {}
        data = result.get("data") if isinstance(result, dict) else None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _reason(payload: dict) -> str:
        result = payload.get("result") or {}
        return str(result.get("reason") or "") if isinstance(result, dict) else ""

    def _failure(self, payload: dict) -> str:
        """Klartext eines gescheiterten Auftrags (Deutung, Fehler, message)."""
        unavailable = payload.get("unavailable")
        if isinstance(unavailable, dict):
            text = str(unavailable.get("text") or "")
            detail = str(unavailable.get("detail") or "")
            return text + (f" ({detail})" if detail else "")
        if payload.get("error"):
            return str(payload["error"])
        doc = self._doc(payload) or {}
        message = doc.get("message")
        result = payload.get("result") or {}
        reason = self._reason(payload)
        text = rules.refusal_text(reason, doc) or t("autocue hat abgelehnt: {reason}").format(reason=reason or "?")
        if isinstance(message, str) and message.strip():
            text += " – " + message.strip()
        elif isinstance(result, dict) and result.get("error"):
            text += " – " + str(result["error"])
        return text

    def _is_old(self, payload: dict) -> bool:
        unavailable = payload.get("unavailable")
        return isinstance(unavailable, dict) and unavailable.get("kind") == rules.KIND_OLD

    def _show_old(self, payload: dict | None = None) -> None:
        self._old = True
        detail = ""
        if payload and isinstance(payload.get("unavailable"), dict):
            detail = str(payload["unavailable"].get("detail") or "")
        self._old_detail.setText(detail)
        self._show(PAGE_OLD)

    # ------------------------------------------------------------------ Schritt 1: Voraussetzungen

    def _start_env_check(self) -> None:
        if self._env_running or self._install_phase is not None:
            return
        self._env_running = True
        cfg = {"ffmpeg_path": self._config.get("ffmpeg_path")}
        probe = self._env_probe
        self._pool.start(_Task(lambda: probe(cfg), self._signals.env_done.emit))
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

    def _device_pending(self) -> bool:
        return self._running == "device_check" or any(a == "device_check" for a, _ in self._queue)

    def _ask_device(self) -> None:
        env = self._env
        if env is None or not env.start_ready or env.torch_missing or self._device_pending():
            return
        features = self._service.snapshot().features
        if features is not None and not rules.can_check_device(features):
            self._device_checked = True  # kein geraet/1: Geraet unbekannt
            return
        self._request("device_check")

    def _on_device(self, payload: dict) -> None:
        """Antwort von geraet. "Unbekannt" (kein Haekchen) NUR fuer ein autocue
        ohne geraet/1. Abgebrochen (Fenster zu): gilt als nicht gefragt
        und wird beim naechsten Zeigen neu gefragt. Gescheitert trotz geraet/1:
        Fehler zeigen, der Start verlangt das Haekchen."""
        doc = self._doc(payload)
        result = payload.get("result") or {}
        self._device = None
        self._device_error = ""
        if doc is not None and self._reason(payload) == bridge.OK:
            self._device_checked = True
            self._device = rules.device_info(doc)
            return
        if isinstance(result, dict) and result.get("cancelled"):
            self._device_checked = False
            return
        self._device_checked = True
        if not self._is_old(payload):
            self._device_error = self._device_failure(payload)

    def _device_failure(self, payload: dict) -> str:
        """Klartext eines gescheiterten geraet: nicht verfuegbar bzw. ein
        Fehler der App wie _failure, sonst rules.device_failure_text (ein
        Absturz ist keine Ablehnung)."""
        if isinstance(payload.get("unavailable"), dict) or payload.get("error"):
            return self._failure(payload)
        result = payload.get("result") or {}
        error = result.get("error") if isinstance(result, dict) else None
        return rules.device_failure_text(self._reason(payload), self._doc(payload),
                                         error if isinstance(error, str) else None)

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
            # geraet laeuft noch: vorerst nur die uebrigen Pakete (ob torch
            # ersetzt werden soll, zeigt erst die Antwort)
            return rules.TorchPlan(rules.PLAN_NOTHING)
        return rules.torch_plan(env.cards, self._device, torch_installed=not env.torch_missing)

    def _autocue_busy(self) -> bool:
        snap = self._service.snapshot()
        return view.building(snap) or self._service.is_writing()

    def _install(self) -> None:
        env, plan = self._env, self._plan()
        if env is None or plan is None or self._install_phase is not None:
            return
        specs = rules.install_specs(env, plan)
        if not specs:
            return
        if plan.needs_cpu_consent and any(rules.requirement_name(s) == rules.TORCH for s in specs) \
                and not self._cpu_install_box.isChecked():
            return
        refusal = self._install_refusal()
        if refusal is not None:
            # schon belegt: gar nicht erst "torch ersetzen?" fragen
            self._install_hint.setText(refusal)
            self._refresh()
            return
        if plan.replaces and not self._ask(self, t("torch ersetzen?"), t(
                "Das vorhandene torch wird durch die Variante mit Grafikkarten-Unterstützung ersetzt (lädt rund "
                "{gb} GB). Fortfahren?").format(gb=round(plan.size_gb or 0))):
            return
        # Erst NACH der Rueckfrage (modal, die Ereignisschleife laeuft):
        # pruefen und sperren im selben Durchlauf, bevor der Auftrag startet.
        token = self._lock_for_install()
        if token is None:
            return
        self._install_cancel.clear()
        self._install_phase = rules.PHASE_DOWNLOAD
        self._pip_log.clear()
        self._pip_log.show()
        self._install_hint.setText(t("Lade Pakete … (abbrechbar, es wird noch nichts installiert; Schließen des "
                                     "Fensters bricht das Laden ab)"))
        installer, signals, cancel = self._installer, self._signals, self._install_cancel
        self._pool.start(_Task(lambda: installer(specs, plan, signals.line.emit, signals.phase.emit,
                                                 cancel.is_set),
                               _released(self._service.release_install, token, signals.install_done.emit)))
        self._refresh()

    def _lock_for_install(self) -> Any:
        """Belegung pruefen und die Sperre des Dienstes setzen (ohne
        Ereignisschleife dazwischen). None: Auto-Cue arbeitet — keine
        Installation, solange ein autocue-Prozess laeuft (ein Bau, Cues
        setzen, oder ein Auftrag, der torch laedt, laeuft gerade); der Hinweis
        nennt den laufenden Auftrag (_install_refusal)."""
        refusal = self._install_refusal()
        token = None if refusal is not None else self._service.begin_install()
        if token is None:
            self._install_hint.setText(refusal or self._busy_text())
            self._refresh()
        return token

    @staticmethod
    def _busy_text() -> str:
        return t("Während Auto-Cue arbeitet (Bau, Cues setzen), wird nichts installiert.")

    def _install_refusal(self) -> str | None:
        """Warum JETZT nicht installiert wird (None: es darf). Ein Bau oder
        Cues setzen: die vorhandene Meldung; die Geraetepruefung bzw. "lernen
        --auto" (laden torch bzw. koennen einen Bau starten, darum gesperrt):
        ein eigener Text, der sie nennt."""
        if self._autocue_busy():
            return self._busy_text()
        blocker = self._service.install_blocker()
        if blocker is None:
            return None
        if blocker == "device_check":
            return t("Während Auto-Cue das Gerät prüft, wird nichts installiert – danach erneut versuchen.")
        if blocker == "lernen":
            return t("Während Auto-Cue prüft, ob neu gelernt wird, wird nichts installiert – danach erneut versuchen.")
        if blocker == "installation":   # AutoCueService.INSTALL_RUNNING
            return t("In einem anderen Einrichtungsfenster wird gerade installiert – danach erneut versuchen.")
        if blocker in (genre_setup.GUARD_BUILD, genre_setup.GUARD_DEVICE, genre_setup.GUARD_RUN):
            # Klang-Prozess der Genre-Erkennung rechnet mit demselben torch (15.12.2026)
            return genre_setup.sound_busy_text()
        return self._busy_text()   # write, train: Cues setzen bzw. ein Bau beginnt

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
            self._install_hint.setText(t("Installiert.") + " " + rules.no_restart_text())
            self._cpu_install_box.setChecked(False)
            self._start_env_check()  # danach geraet (Ergebnis in der Liste)
        else:
            self._install_hint.setText(rules.install_failure_text(result))
        self._refresh()

    def _install_ffmpeg(self) -> None:
        """ffmpeg sperrt wie die Pakete: tool_installer schreibt ffmpeg.exe
        nicht atomar an den Ort, den ffmpeg_path schon nennen kann, und die
        Bruecke haengt dessen Ordner an PATH, sobald die Datei existiert —
        ein autocue, das dann startet, saehe eine halbe Datei."""
        if self._ffmpeg_running or self._install_phase is not None:
            return
        token = self._lock_for_install()
        if token is None:
            return
        self._ffmpeg_running = True
        # eigener Lauftext: ein alter Hinweis (z. B. eine Ablehnung) bliebe
        # sonst waehrend der ganzen Installation stehen
        self._install_hint.setText(t("Installiere ffmpeg …"))
        self._pip_log.show()
        installer, signals = self._ffmpeg_installer, self._signals
        self._pool.start(_Task(lambda: installer(signals.line.emit),
                               _released(self._service.release_install, token, signals.ffmpeg_done.emit)))
        self._refresh()

    def _on_ffmpeg(self, result: Any) -> None:
        self._ffmpeg_running = False
        if isinstance(result, Exception) or not result:
            self._install_hint.setText(t("ffmpeg konnte nicht installiert werden – Details oben."))
        else:
            self._install_hint.setText(t("ffmpeg installiert.") + " " + rules.no_restart_text())
        self._start_env_check()
        self._refresh()

    # ------------------------------------------------------------------ Schritt 2: Library

    def _enter_library(self) -> None:
        self._library_value.set_path(self._library or t("(kein Ordner gewählt)"))
        if self._verdict is None and self._library and self._running != "setup_check":
            self._auto_check = True
            self._look_at_folder()

    def _look_at_folder(self) -> None:
        path, signals = self._library, self._signals
        self._pool.start(_Task(lambda: bool(path) and os.path.isdir(path),
                               lambda found: signals.folder_done.emit(path, found is True)))

    def _on_folder(self, path: str, exists: bool) -> None:
        if path != self._library:
            return
        self._folder_exists = exists
        self._folder_hint.setText("" if exists else t("Diesen Ordner gibt es nicht – anderen Ordner wählen."))
        if exists and self._auto_check and self._env is not None and self._env.start_ready:
            self._auto_check = False
            self._check_library()
        self._refresh()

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
        self._check_doc = None
        self._verdict = None
        self._library_lines.setText("")
        self._verdict_label.setText("")
        self._folder_exists = None
        self._auto_check = True
        self._look_at_folder()
        self._refresh()

    def _check_library(self) -> None:
        if not self._library or self._env is None or not self._env.start_ready:
            return
        # eine noch ausstehende automatische Pruefung (Blick auf den Ordner)
        # startet danach nicht noch einmal — sonst lief sie auch nach
        # "Pruefung abbrechen" erneut los
        self._auto_check = False
        self._check_bar.setRange(0, 0)
        self._check_bar.show()
        self._library_lines.setText("")
        self._verdict_label.setText(t("Library wird geprüft … (Schließen des Fensters bricht die Prüfung ab)"))
        self._verdict = None
        self._request("setup_check", library_dir=self._library)

    def _cancel_check(self) -> None:
        """"Pruefung abbrechen": wartet die Library-Pruefung noch im Dialog
        (hinter der Geraete-Pruefung), faellt sie weg; laeuft bzw. wartet sie im
        Dienst, bricht der Dienst sie ab (Antwort "abgebrochen")."""
        self._auto_check = False
        if any(a == "setup_check" for a, _ in self._queue):
            self._queue = [(a, k) for a, k in self._queue if a != "setup_check"]
            self._check_bar.hide()
            self._verdict_label.setText(t("Prüfung abgebrochen."))
            self._refresh()
        if self._running == "setup_check":
            self._service.cancel_setup_check()

    def _on_check_phase(self, name: str) -> None:
        if self._running == "setup_check" and name == "liste":
            self._check_bar.setRange(0, 0)
            self._check_bar.setFormat(t("Dateien werden gesucht …"))

    def _on_check_progress(self, current: int, total: int) -> None:
        if self._running != "setup_check" or total <= 0:
            return
        self._check_bar.setRange(0, total)
        self._check_bar.setValue(current)
        self._check_bar.setFormat(f"{current}/{total}")

    def _on_checked(self, payload: dict) -> None:
        self._check_bar.hide()
        if self._is_old(payload):
            self._show_old(payload)
            return
        doc = self._doc(payload)
        result = payload.get("result") or {}
        if doc is None or "library" not in doc:
            cancelled = isinstance(result, dict) and result.get("cancelled")
            self._verdict_label.setText(t("Prüfung abgebrochen.") if cancelled else self._failure(payload))
            return
        self._check_doc = doc
        self._verdict = rules.library_verdict(doc)
        self._library_lines.setText("\n".join(rules.library_lines(doc)))
        if self._verdict.ready:
            self._verdict_label.setText(t("Die Library ist bereit: {n} Lernbeispiele.").format(
                n=self._verdict.examples))
        else:
            self._verdict_label.setText("\n".join(self._verdict.lines))

    # ------------------------------------------------------------------ Schritt 3: Bau

    def _library_change(self) -> str | None:
        """Bisherige Library von autocue, wenn sie von der gewaehlten abweicht."""
        setup = self._service.snapshot().setup
        root = setup.get("library_root") if isinstance(setup, dict) else None
        if root and self._library and not _same_path(root, self._library):
            return str(root)
        return None

    def _needs_apply(self) -> bool:
        setup = self._service.snapshot().setup
        if not isinstance(setup, dict):
            return True
        if setup.get("machine_allowed") is not True:
            return True
        root = setup.get("library_root")
        return not root or not _same_path(root, self._library)

    def _may_start(self) -> bool:
        if self._running is not None or self._queue or view.building(self._service.snapshot()):
            return False
        if self._verdict is None or not self._verdict.ready:
            return False
        if not self._machine_box.isChecked():
            return False
        if self._library_change() is not None and not self._library_change_box.isChecked():
            return False
        if self._missing_for_build():
            return False
        if not self._device_checked:
            return False
        if self._needs_cpu_consent() and not self._cpu_build_box.isChecked():
            return False
        return True

    def _needs_cpu_consent(self) -> bool:
        """Zustimmung noetig: der Bau liefe sicher ohne Grafikkarte — oder geraet ist
        gescheitert, obwohl das autocue es kann (dann ist es nicht sicher)."""
        return rules.needs_cpu_consent(self._device) or bool(self._device_error)

    def _missing_for_build(self) -> list[str]:
        """Was laut Schritt 1 fuer den Bau noch fehlt (Pakete, ffmpeg) — ohne
        torch wird geraet nie gefragt."""
        env = self._env
        if env is None:
            return []
        return list(env.missing) + ([] if env.ffmpeg else ["ffmpeg"])

    def _start_build(self) -> None:
        if not self._may_start():
            return
        self._build_hint.setText("")
        if self._needs_apply():
            self._request("setup_apply", library_dir=self._library)
        else:
            self._request("train")

    def _on_applied(self, payload: dict) -> None:
        if self._reason(payload) == bridge.OK and self._doc(payload) is not None:
            self._request("train")
            return
        if self._is_old(payload):
            self._show_old(payload)
            return
        self._build_hint.setText(self._failure(payload))
        if self._reason(payload) == bridge.LAEUFT_SCHON:
            # Ein Bau laeuft schon (ausserhalb des Dialogs gestartet): wie bei
            # train uebernehmen — lernstand holen, Schritt 3 zeigt dann seinen
            # Fortschritt.
            self._service.set_setup_open(self.isVisible())

    def _on_train(self, payload: dict) -> None:
        self._cpu_build_box.setChecked(False)  # gilt nur fuer diesen einen Start
        if self._is_old(payload):
            self._show_old(payload)
            return
        if self._doc(payload) is not None and self._reason(payload) in (bridge.OK, bridge.LAEUFT_SCHON):
            self._was_building = True
            return
        self._build_hint.setText(self._failure(payload))

    def _cancel_build(self) -> None:
        if not view.building(self._service.snapshot()):
            return
        if not self._ask(self, t("Bau abbrechen?"), t(
                "Der Bau hält am nächsten Haltepunkt an; es wird nichts eingeschaltet. Abbrechen?")):
            return
        self._request("train_cancel")

    def _on_train_cancel(self, payload: dict) -> None:
        if self._reason(payload) != bridge.OK:
            self._build_hint.setText(self._failure(payload))

    # ------------------------------------------------------------------ Schritt 4: Ergebnis

    @staticmethod
    def _last(snap) -> dict | None:
        learning = snap.learning if isinstance(snap.learning, dict) else {}
        last = learning.get("last")
        return last if isinstance(last, dict) else None

    def _use_model(self) -> None:
        last = self._last(self._service.snapshot())
        # Laeuft noch ein anderer Auftrag des Dialogs (z. B. device_check beim
        # Oeffnen), wird model_use eingereiht statt verworfen.
        if not last or last.get("result") != "uebernommen" or self._use_pending():
            return
        self._use_error = ""
        version = last.get("version")
        if isinstance(version, str) and version:
            self._request("model_use", version=version)

    def _use_pending(self) -> bool:
        return self._running == "model_use" or any(a == "model_use" for a, _ in self._queue)

    def _on_used(self, payload: dict) -> None:
        if self._reason(payload) != bridge.OK or self._doc(payload) is None:
            self._use_error = self._failure(payload)
            return
        self._switch_on()

    def _switch_on(self) -> None:
        """ERST nach erfolgreichem modell --verwenden (bzw. activated)."""
        self._switched_on = True
        try:
            self._config.set("autocue_enabled", True)
            self._config.save()
        except Exception as exc:  # noqa: BLE001
            self._set_status(t("Einstellung nicht gespeichert: {err}").format(err=exc))
        last = self._last(self._service.snapshot()) or {}
        before = last.get("active_before")
        previous = before.get("version") if isinstance(before, dict) else None
        self._activated_text = rules.next_steps_text(previous if isinstance(previous, str) else None)
        self._service.request_status("einrichtung")

    # ------------------------------------------------------------------ Dienst-Stand

    def _on_snapshot(self, snap) -> None:
        if snap.features == () and not self._old:
            self._show_old()
            return
        if self._old and snap.features:
            # inzwischen ein neues autocue (Rat befolgt): zurueck in die Schritte
            self._old = False
            if self.step() == PAGE_OLD:
                self.go_to_entry(self._entry)
                return
        building = view.building(snap)
        state = snap.learning.get("state") if isinstance(snap.learning, dict) else None
        if self._await_learning and state in ("bereit", "laeuft"):
            self._await_learning = False
            if not building and not self._navigated and self.step() == STEP_BUILD:
                self._was_building = False
                self._show(STEP_LIBRARY)  # kein Bau: "Modell neu bauen" = ab Schritt 2
                return
        if building and not self._was_building and not self._navigated and self.step() in (
                STEP_PREREQ, STEP_LIBRARY) and self._entry in ("", view.SETUP_STEP_BUILD):
            self._show(STEP_BUILD)  # beim Oeffnen lief schon ein Bau
        elif not building and self._was_building:
            self._was_building = False
            last = self._last(snap)
            if last is not None and last.get("result") == "uebernommen" and last.get("activated") is True:
                # autocue hat selbst eingeschaltet (sendet das mitgelieferte heute
                # nicht): wie nach "Modell verwenden" — nur fuer den Bau,
                # den dieser Dialog hat enden sehen.
                self._switch_on()
            if self.step() == STEP_BUILD:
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
        snap = self._service.snapshot()
        if step == PAGE_OLD:
            self._step_label.setText(t("Auto-Cue einrichten"))
        else:
            self._step_label.setText(t("Schritt {n} von {total}: {name}").format(
                n=step + 1, total=STEPS, name=t(_STEP_NAMES[step])))
        self._refresh_prereq()
        self._refresh_library()
        self._refresh_build(snap)
        self._refresh_result(snap)
        on_page = step != PAGE_OLD
        self._back_btn.setVisible(on_page)
        self._back_btn.setEnabled(on_page and step > STEP_PREREQ and self._install_phase is None)
        self._next_btn.setVisible(on_page and step < STEP_RESULT)
        self._next_btn.setEnabled(self._may_continue())
        self._close_btn.setEnabled(self._install_phase != rules.PHASE_INSTALL)

    def _refresh_prereq(self) -> None:
        env = self._env
        if env is None:
            waiting = t("wird geprüft …")
            for label in (self._python_value, self._packages_value, self._ffmpeg_value, self._cards_value):
                label.setText(waiting)
        else:
            self._python_value.setText(rules.python_text(env))
            self._packages_value.setText(rules.packages_text(env))
            self._ffmpeg_value.setText(rules.ffmpeg_text(env))
            self._cards_value.setText(rules.cards_text(env.cards))
        if self._device_error:
            self._device_value.setText(t("konnte nicht geprüft werden: {err}").format(err=self._device_error))
        else:
            self._device_value.setText(rules.device_text(env, self._device, checked=self._device_checked))
        plan = self._plan()
        specs = rules.install_specs(env, plan) if env is not None and plan is not None else []
        torch_in = any(rules.requirement_name(s) == rules.TORCH for s in specs)
        cpu_needed = plan is not None and plan.needs_cpu_consent and torch_in
        busy = self._install_phase is not None or self._ffmpeg_running
        # Die eigene Geraetepruefung laedt torch und sperrt die Installation,
        # solange der Dienst sie AUSFUEHRT (AUTOCUE_INSTALL_BLOCKED; nur
        # eingereiht haelt sie nichts auf): die Knoepfe warten, bis sie fertig
        # ist — sonst fuehrte "oeffnen, sofort installieren" in eine Ablehnung.
        own_check = self._running == "device_check" and self._service.install_blocker() == "device_check"
        wait_tip = t("Während Auto-Cue das Gerät prüft, wird nichts installiert – danach erneut versuchen.") \
            if own_check else ""
        self._install_btn.setToolTip(wait_tip)
        self._ffmpeg_btn.setToolTip(wait_tip)
        hint = rules.plan_text(plan) if plan is not None else ""
        if self._device is not None and self._device.problem in (rules.PROBLEM_NO_CARD,
                                                                  rules.PROBLEM_CARD_UNUSABLE):
            hint = (rules.device_problem_text(self._device.problem, self._device.detail) + " " + hint).strip()
        if cpu_needed:
            hint = (hint + " " + t("Ohne NVIDIA-Grafikkarte installiert Auto-Cue die Variante für den Prozessor – "
                                   "nur mit dem Häkchen.")).strip()
        self._plan_hint.setText(hint)
        self._plan_hint.setVisible(bool(hint))
        self._cpu_install_box.setVisible(cpu_needed)
        self._install_btn.setVisible(bool(specs))
        if specs:
            self._install_btn.setText(rules.install_button_text(plan, specs))
        self._install_btn.setEnabled(bool(specs) and not busy and not own_check
                                     and (not cpu_needed or self._cpu_install_box.isChecked()))
        # nur, wenn der Knopf eine Groesse nennt (Varianten mit Grafikkarte)
        self._size_hint.setVisible(bool(specs) and torch_in and plan is not None
                                   and plan.variant in (rules.VARIANT_NEW, rules.VARIANT_OLD))
        self._ffmpeg_btn.setVisible(env is not None and not env.ffmpeg)
        self._ffmpeg_btn.setEnabled(not busy and not own_check)
        self._cancel_install_btn.setVisible(self._install_phase is not None)
        self._cancel_install_btn.setEnabled(self._install_phase == rules.PHASE_DOWNLOAD)
        self._recheck_btn.setEnabled(not busy and not self._env_running)
        self._install_hint.setVisible(bool(self._install_hint.text()))

    def _refresh_library(self) -> None:
        checking = self._running == "setup_check" or any(a == "setup_check" for a, _ in self._queue)
        ready = self._env is not None and self._env.start_ready
        self._library_value.set_path(self._library or t("(kein Ordner gewählt)"))
        self._check_btn.setEnabled(ready and bool(self._library) and not checking and self._folder_exists is not False)
        self._cancel_check_btn.setVisible(checking)
        self._choose_btn.setEnabled(not checking)
        self._prereq_missing.setVisible(self._env is not None and not ready)
        self._folder_hint.setVisible(bool(self._folder_hint.text()))
        self._verdict_label.setVisible(bool(self._verdict_label.text()))

    def _refresh_build(self, snap) -> None:
        building = view.building(snap)
        learning = snap.learning if isinstance(snap.learning, dict) else {}
        self._confirm_box.setVisible(not building)
        self._progress_box.setVisible(building)
        if self._verdict is not None and self._verdict.ready:
            self._confirm_text.setText(t("Auto-Cue richtet DIESEN Rechner ein und baut das Modell aus {n} "
                                         "Tracks.").format(n=self._verdict.examples))
        else:
            # z. B. nach "Zurueck" aus Schritt 4
            self._confirm_text.setText(t("Zuerst in Schritt 2 die Library prüfen."))
        change = self._library_change()
        self._library_change_row.setVisible(change is not None)
        if change is not None:
            text = t("Auto-Cue schreibt künftig in {path} (bisher {old}).")
            self._library_change_row.setText(text.format(path=self._library, old=change),
                                             display=text.format(path=_breakable(self._library),
                                                                 old=_breakable(change)))
        cpu = self._needs_cpu_consent()
        self._cpu_frame.setVisible(cpu)
        # Gescheiterte Abfrage, oder der Grafikspeicher war gerade belegt
        # ("Schließe es und prüfe erneut", Stufe fein F1): neu fragen.
        card_full = self._device is not None and self._device.problem == rules.PROBLEM_CARD_FULL
        self._device_retry_btn.setVisible(bool(self._device_error) or (cpu and card_full))
        self._device_retry_btn.setEnabled(not self._device_pending())
        if self._device_error:
            self._cpu_reason.setText(t("Das Gerät konnte nicht geprüft werden ({err}) – der Bau könnte ohne "
                                       "Grafikkarte laufen.").format(err=self._device_error))
        elif cpu:
            self._cpu_reason.setText(t("Der Bau würde ohne Grafikkarte laufen: {reason}").format(
                reason=rules.device_problem_text(self._device.problem, self._device.detail)))
        missing = self._missing_for_build()
        unknown = self._device_checked and self._device is None and not self._device_error
        self._device_unknown.setVisible(bool(missing) or unknown or not self._device_checked)
        if missing:
            self._device_unknown.setText(t("Es fehlen noch: {names} – in Schritt 1 installieren.").format(
                names=", ".join(missing)))
        elif not self._device_checked:
            self._device_unknown.setText(t("Gerät wird geprüft …"))
        elif unknown:
            self._device_unknown.setText(rules.gpu_sentence() + " " + t(
                "Ob eine Grafikkarte genutzt wird, zeigt sich erst beim Bau."))
        self._start_btn.setEnabled(self._may_start())
        if building:
            self._progress_label.setText("\n".join(rules.progress_lines(learning, now=self._now(learning))))
            self._cancel_build_btn.setEnabled(learning.get("stop_requested") is not True
                                              and self._running != "train_cancel")
        self._build_hint.setVisible(bool(self._build_hint.text()))

    def _now(self, learning: dict) -> datetime:
        now = self._clock()
        started = rules._parse_time(learning.get("started_at"))
        if started is not None and started.tzinfo is not None and now.tzinfo is None:
            now = now.astimezone(started.tzinfo)
        return now

    def _refresh_result(self, snap) -> None:
        last = self._last(snap)
        if last is None:
            self._result_lines.setText(t("Noch kein Ergebnis – zuerst ein Modell bauen."))
            self._advice.setText("")
            self._use_btn.hide()
            self._later_btn.hide()
        else:
            self._result_lines.setText("\n".join(rules.result_lines(last)))
            built = last.get("result") == "uebernommen" and isinstance(last.get("version"), str)
            active = built and (last.get("activated") is True or snap.model_version == last.get("version"))
            offer = built and not active and not self._switched_on
            self._use_btn.setVisible(offer)
            self._later_btn.setVisible(offer)
            self._use_btn.setEnabled(offer and not self._use_pending())
            advice = self._use_error
            if not advice and offer and not rules.use_advised(last):
                advice = t("Verwenden wird nicht empfohlen – das Modell ist schlechter als die Vergleichsregel.")
            self._advice.setText(advice)
        self._advice.setVisible(bool(self._advice.text()))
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
        self._service.set_setup_open(True)
        self._pump_jobs()
        if not self._device_checked:
            self._ask_device()  # z. B. beim Schliessen abgebrochen

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt)
        if not self._may_close():
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self) -> None:
        """Esc, Schliessen, "Spaeter entscheiden": Laden abbrechen, lesende
        Pruefungen abbrechen; ein Bau laeuft weiter."""
        if not self._may_close():
            return
        if self._install_phase == rules.PHASE_DOWNLOAD:
            self._install_cancel.set()
        self._retry.stop()
        self._queue = [(a, k) for a, k in self._queue if a not in ("setup_check", "device_check")]
        if self._running in ("setup_check", "device_check"):
            self._service.cancel_setup_check()
        self._service.set_setup_open(False)
        super().reject()

    def dispose(self) -> None:
        """Fuer Tests und das Hauptfenster: Hintergrundarbeit abwarten."""
        self._install_cancel.set()
        self._retry.stop()
        self._pool.waitForDone(5000)


def open_setup_dialog(parent, service, step: str = "") -> AutoCueSetupDialog:
    """Einstieg aus MainWindow.open_autocue_setup: EINE Instanz je
    Hauptfenster; ist sie offen, kommt sie nach vorn und springt zum Einstieg."""
    dialog = getattr(parent, _ATTR, None) if parent is not None else None
    if dialog is None:
        dialog = AutoCueSetupDialog(service, step, parent)
        if parent is not None:
            setattr(parent, _ATTR, dialog)
    else:
        dialog.go_to_entry(step)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
