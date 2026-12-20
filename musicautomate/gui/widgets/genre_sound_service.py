"""
GenreSoundService — Stand des Klang-Modells der Genre-Erkennung fuer das
MainWindow (15.12.2026): Bau starten und abbrechen, Geraet
pruefen, Modell verwenden, und die Sperren zwischen Klang-Prozess, Auto-Cue
und Installationen.

Der Bau laeuft als losgeloester Kindprozess (python -m musicautomate.genre_sound
build) und ueberlebt Fenster und App; die App sieht ihn nur ueber die Ablage
(genre_sound.store.Store: status.json, Sperrdatei). Darum:
- Der Stand wird im Pool gelesen, nie im GUI-Thread: einmal bei start(),
  danach alle POLL_MS nur, solange ein Bau laeuft oder der Dialog offen ist.
- Ein gerade gestarteter Bau zaehlt sofort als laufend; ein Lesevorgang, der
  VOR dem Start begann, ueberschreibt das nicht (Generation).

Sperren (nie torch ersetzen, waehrend ein anderer Prozess
es benutzt):
- install_guard() fuer AutoCueService.set_install_guard: solange ein
  Klang-Prozess laeuft (Bau, Geraetepruefung, Genre-Lauf), startet keine
  Installation — weder im Auto-Cue- noch im Klang-Dialog.
- Waehrend einer Installation (AutoCueService.install_running) startet kein
  Klang-Prozess: kein Bau, keine Geraetepruefung; sound_blocker() sagt das
  dem Genre-Lauf.
- Baut Auto-Cue gerade, startet kein Klang-Bau (Grafikspeicher).

Leichter Import: nur PySide6.QtCore; Ablage und Client
(core/genre_sound_client) kommen erst im Pool bzw. beim ersten Gebrauch.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal

from musicautomate.core import autocue_view as view
from musicautomate.core import genre_setup as gs
from musicautomate.core.i18n import t
from musicautomate.gui.widgets.setup_widgets import Task

EXAMPLES_FILE = "examples.json"


def _default_store():
    from musicautomate.genre_sound.store import default_store
    return default_store()


def _default_client():
    from musicautomate.core import genre_sound_client
    return genre_sound_client


def _missing_package() -> str:
    return t("Das Klang-Paket (musicautomate.genre_sound) fehlt in dieser Installation.")


class _Signals(QObject):
    status_read = Signal(object, object)   # (Generation, (status, active) | Exception)
    device_read = Signal(object)           # Dokument | Exception
    launched = Signal(object)              # None | Exception
    stop_set = Signal(object)              # Stopp-Datei geschrieben (oder Exception)


class GenreSoundService(QObject):
    """Klang-Modell fuer das MainWindow. changed() nach jeder Aenderung des
    bekannten Stands; device_done(doc | Exception) nach check_device();
    build_failed(text), wenn ein Bau nicht starten konnte."""

    changed = Signal()
    device_done = Signal(object)
    build_failed = Signal(str)

    POLL_MS = 2000
    # Nach dem Start: so lange zaehlt "bereit" mit dem alten Ergebnis noch als
    # laufend (Python-Start des Kindes bis zu seiner Sperrdatei).
    LAUNCH_GRACE_S = 30.0
    STOP_WAIT_MS = 2000

    def __init__(self, parent=None, *, autocue=None, store=None, client=None):
        super().__init__(parent)
        self._autocue = autocue
        # store: Ablage oder Fabrik dafuer (None: genre_sound.store.default_store)
        self._store_arg = store
        self._store_obj = None if callable(store) or store is None else store
        self._store_lock = threading.Lock()
        self._client = client
        self._status: dict = {}
        self._active: str | None = None
        self._known = False
        self._started = False
        self._stopped = False
        self._dialog_open = False
        self._reading = False
        self._read_again = False
        self._generation = 0
        self._launching = False
        self._pending_since: float | None = None   # gestartet, Kind hat noch nicht uebernommen
        self._last_before: Any = None
        self._device_running = False
        self._users = 0

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._signals = _Signals(self)
        self._signals.status_read.connect(self._on_status)
        self._signals.device_read.connect(self._on_device)
        self._signals.launched.connect(self._on_launched)
        self._signals.stop_set.connect(lambda _out: self.refresh())
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)

    # ------------------------------------------------------------------ Ablage

    def store(self):
        """Die Ablage (erzeugt beim ersten Gebrauch; None, wenn das Paket
        musicautomate.genre_sound fehlt). Thread-sicher."""
        with self._store_lock:
            if self._store_obj is None:
                factory = self._store_arg if callable(self._store_arg) else _default_store
                try:
                    self._store_obj = factory()
                except ImportError:
                    return None
            return self._store_obj

    def client(self):
        if self._client is None:
            self._client = _default_client()
        return self._client

    def log_path(self):
        store = self.store()
        return getattr(store, "log_path", None) if store is not None else None

    # ------------------------------------------------------------------ an/aus

    def start(self) -> None:
        if self._started or self._stopped:
            return
        self._started = True
        self.refresh()

    def stop(self) -> None:
        """App endet: kein Takt, keine neuen Auftraege. Ein Bau laeuft weiter."""
        self._stopped = True
        self._timer.stop()
        self._pool.clear()
        self._pool.waitForDone(self.STOP_WAIT_MS)

    def started(self) -> bool:
        return self._started and not self._stopped

    # ------------------------------------------------------------------ Stand

    def status(self) -> dict:
        """Letzter bekannter Stand (nie blockierend; {} vor dem ersten Lesen)."""
        return dict(self._status)

    def status_known(self) -> bool:
        return self._known

    def active_version(self) -> str | None:
        return self._active

    def building(self) -> bool:
        return self._launching or gs.building(self._status)

    def set_dialog_open(self, is_open: bool) -> None:
        self._dialog_open = bool(is_open)
        if self._dialog_open:
            self.refresh()
        self._update_timer()

    def refresh(self) -> None:
        """Stand im Pool lesen (ein Lesevorgang zur Zeit)."""
        if not self._started or self._stopped:
            return
        if self._reading:
            self._read_again = True
            return
        self._reading = True
        generation = self._generation
        signals = self._signals

        def read():
            store = self.store()
            if store is None:
                return {}, None
            return store.status(), store.active_version()

        self._pool.start(Task(read, lambda out: signals.status_read.emit(generation, out)))

    def _on_status(self, generation: int, out: Any) -> None:
        self._reading = False
        if generation == self._generation and not self._launching:
            if isinstance(out, Exception):
                status, active = {}, self._active
            else:
                status, active = out
            status = dict(status) if isinstance(status, dict) else {}
            if self._pending_since is not None:
                if status.get("state") == "laeuft" or status.get("last") != self._last_before \
                        or time.monotonic() - self._pending_since > self.LAUNCH_GRACE_S:
                    self._pending_since = None
                else:
                    status["state"] = "laeuft"   # das Kind startet noch
            changed = status != self._status or active != self._active or not self._known
            self._status, self._active, self._known = status, active, True
            if changed:
                self.changed.emit()
        if self._read_again:
            self._read_again = False
            self.refresh()
        self._update_timer()

    def _update_timer(self) -> None:
        wanted = self._started and not self._stopped and (self.building() or self._dialog_open)
        if wanted and not self._timer.isActive():
            self._timer.start(self.POLL_MS)
        elif not wanted and self._timer.isActive():
            self._timer.stop()

    # ------------------------------------------------------------------ Genre-Lauf

    def worker_started(self) -> None:
        """Ein Genre-Lauf nutzt den Klang-Prozess (bis worker_finished)."""
        self._users += 1

    def worker_finished(self) -> None:
        self._users = max(0, self._users - 1)

    def in_use(self) -> bool:
        return self._users > 0

    def sound_blocker(self) -> str | None:
        """Warum ein Genre-Lauf den Klang-Prozess JETZT nicht starten darf:
        REFUSE_INSTALL (Installation laeuft), BLOCK_BUILD (Bau belegt die
        Karte) oder None."""
        if self._install_running():
            return gs.REFUSE_INSTALL
        if self.building():
            return gs.BLOCK_BUILD
        return None

    # ------------------------------------------------------------------ Sperren

    def install_guard(self) -> str | None:
        """Fuer AutoCueService.set_install_guard: der laufende Klang-Prozess."""
        if self.building():
            return gs.GUARD_BUILD
        if self._device_running:
            return gs.GUARD_DEVICE
        if self.in_use():
            return gs.GUARD_RUN
        return None

    def _install_running(self) -> bool:
        autocue = self._autocue
        return autocue is not None and autocue.install_running()

    def _autocue_building(self) -> bool:
        autocue = self._autocue
        return autocue is not None and view.building(autocue.snapshot())

    def start_refusal(self) -> str | None:
        """Warum JETZT kein Bau startet (None: er darf)."""
        if self._stopped:
            return gs.REFUSE_STOPPED
        if self.building():
            return gs.REFUSE_RUNNING
        if self._install_running():
            return gs.REFUSE_INSTALL
        if self._autocue_building():
            return gs.REFUSE_AUTOCUE
        if self.in_use():
            return gs.REFUSE_IN_USE
        if self._device_running:
            return gs.REFUSE_DEVICE
        return None

    # ------------------------------------------------------------------ Bau

    def start_build(self, library_dir: str, choice: Any, counts: Any, device: str = "auto") -> str | None:
        """Beispiele schreiben und den Bau losgeloest starten (im Pool).
        Gibt den Ablehnungsgrund zurueck oder None (dann laeuft der Start;
        scheitert er, kommt build_failed)."""
        refusal = self.start_refusal()
        if refusal is not None:
            return refusal
        self._launching = True
        requested_at = time.time()  # ab jetzt darf Abbrechen den Bau treffen
        self._last_before = self._status.get("last")
        self._generation += 1
        signals, client = self._signals, self.client()

        def launch():
            store = self.store()
            if store is None:
                raise OSError(_missing_package())
            path = store.root / EXAMPLES_FILE
            client.write_examples(path, library_dir, choice, counts)
            client.start_build(store, path, device=device, requested_at=requested_at)

        self._pool.start(Task(launch, signals.launched.emit))
        self._update_timer()
        self.changed.emit()
        return None

    def _on_launched(self, out: Any) -> None:
        self._launching = False
        if isinstance(out, Exception):
            self.build_failed.emit(str(out) or type(out).__name__)
        else:
            # vorlaeufig "laeuft", bis status.json es bestaetigt (bzw. widerlegt)
            self._status = {"state": "laeuft", "last": self._status.get("last")}
            self._pending_since = time.monotonic()
            self._known = True
        self.changed.emit()
        self.refresh()
        self._update_timer()

    def cancel_build(self) -> bool:
        """Stopp-Datei setzen: der Bau haelt nach dem laufenden Track."""
        if not self.building() or self._stopped:
            return False

        def stop():
            store = self.store()
            if store is not None:
                store.request_stop()

        self._pool.start(Task(stop, self._signals.stop_set.emit))
        return True

    # ------------------------------------------------------------------ Geraet

    def check_device(self) -> bool:
        """Kindprozess "device" im Pool fragen (laedt torch). False: gerade
        nicht erlaubt (Installation) oder laeuft schon; dann kommt kein
        device_done."""
        if self._stopped or self._device_running or self._install_running():
            return False
        self._device_running = True
        client, signals = self.client(), self._signals
        self._pool.start(Task(lambda: client.device_info(), signals.device_read.emit))
        return True

    def device_running(self) -> bool:
        return self._device_running

    def _on_device(self, out: Any) -> None:
        self._device_running = False
        self.device_done.emit(out)

    # ------------------------------------------------------------------ Verwenden

    def use_model(self, version: str) -> None:
        """Modell einschalten (kleiner Schreibvorgang in der lokalen Ablage).
        ValueError bei unbekannter Version, OSError beim Schreiben."""
        store = self.store()
        if store is None:
            raise OSError(_missing_package())
        store.use(version)
        self._active = version
        self.changed.emit()
