"""Ablage des Klang-Modells und Zustand eines Baus (nur Standardbibliothek).

ABLAGE (<root> = %APPDATA%\\MusicAutomate\\genre)
    maest\\             Grundmodell (config.json, model.safetensors), vom Nutzer geladen
    features\\          Merkmale je Track (float16), bleiben fuer den naechsten Bau
    models\\<version>\\  head.npz, meta.json, library_counts.json
    current.json       {"version", "previous"}: das verwendete Modell
    status.json        schreibt nur der Bau (StatusWriter)
    build.lock         gehalten, solange ein Bau lebt; das Betriebssystem gibt ihn beim Tod frei
    stop               bittet den laufenden Bau, nach dem aktuellen Track aufzuhoeren
    build.log          Ausgaben von Bau und Vorhersage-Prozess
    wheels\\            Paket-Downloads der Einrichtung

ZUSTAND (Store.status)
Lebendig ist ein Bau, solange er build.lock haelt (geprueft, ohne etwas zu schreiben). Sagt
status.json noch "laeuft", obwohl die Sperre frei ist, ist der Bau gestorben: "last" meldet ihn
dann als "fehler"/"unterbrochen". "activated" eines fertigen Baus steht nie in der Datei, sondern
wird bei jedem Lesen aus current.json bestimmt.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

STATUS_FILE = "status.json"
POINTER_FILE = "current.json"
LOCK_FILE = "build.lock"
STOP_FILE = "stop"
LOG_FILE = "build.log"
META_FILE = "meta.json"
HEAD_FILE = "head.npz"
COUNTS_FILE = "library_counts.json"

READY, RUNNING, FINISHED = "bereit", "laeuft", "beendet"
PHASES = ("modell", "merkmale", "pruefung", "training", "speichern")
DONE, FAILED, STOPPED = "fertig", "fehler", "abgebrochen"  # last.result
INTERRUPTED = "unterbrochen"
INTERRUPTED_TEXT = "Bau wurde unterbrochen"  # EN in core/i18n.py
REASONS = (INTERRUPTED, "karte_voll", "kein_speicherplatz", "netz", "pruefsumme", "zu_wenig_beispiele", "fehler")
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

PROGRESS_FIELDS = ("run", "phase", "phase_n", "phase_total", "unit", "done", "total", "started_at",
                   "phase_started_at", "eta_s", "device", "device_problem", "pid")
IDLE: dict[str, Any] = {
    "state": READY, "run": None, "phase": None, "phase_n": None, "phase_total": len(PHASES), "unit": None,
    "done": None, "total": None, "started_at": None, "phase_started_at": None, "eta_s": None, "device": None,
    "device_problem": None, "pid": None, "stop_requested": False, "last": None,
}

READ_TRIES, READ_PAUSE_S = 4, 0.05  # Windows: status.json wird gerade ersetzt
WRITE_EVERY_S = 1.0
WRITE_TRIES, WRITE_PAUSE_S = 3, 0.05
FINAL_TRIES, FINAL_PAUSE_S = 40, 0.25


def now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- Sperre


class LockBusy(RuntimeError):
    """Ein anderer Bau haelt build.lock."""


class BuildLock:
    """Exklusive Sperre auf Byte 0 von build.lock (msvcrt bzw. fcntl); das System gibt sie beim Tod frei.

    Nicht wiedereintrittsfaehig: ein zweites acquire derselben Datei, auch im selben Prozess, wirft LockBusy.
    """

    def __init__(self, path: str | os.PathLike) -> None:
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> "BuildLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            _lock(fh)
        except OSError:
            fh.close()
            raise LockBusy(str(self.path)) from None
        self._fh = fh
        return self

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            _unlock(fh)
        except OSError:
            pass
        fh.close()

    def __enter__(self) -> "BuildLock":
        return self.acquire()

    def __exit__(self, *exc: object) -> None:
        self.release()


if os.name == "nt":
    import msvcrt

    def _lock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fh) -> None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def lock_held(path: Path) -> bool:
    """True, wenn ein Bau die Sperre haelt; legt nichts an (fehlt die Datei, lebt kein Bau)."""
    if not path.exists():
        return False
    try:
        fh = open(path, "r+b")
    except OSError:
        return True  # Windows: gesperrte Datei laesst sich teils gar nicht oeffnen
    try:
        try:
            _lock(fh)
        except OSError:
            return True
        try:
            _unlock(fh)
        except OSError:
            pass
        return False
    finally:
        fh.close()


# --------------------------------------------------------------------------- Ablage


class Store:
    def __init__(self, root: str | os.PathLike) -> None:
        self.root = Path(root)
        self.maest_dir = self.root / "maest"
        self.features_dir = self.root / "features"
        self.models_dir = self.root / "models"
        self.wheels_dir = self.root / "wheels"
        self.log_path = self.root / LOG_FILE
        self.status_path = self.root / STATUS_FILE
        self.pointer_path = self.root / POINTER_FILE
        self.lock_path = self.root / LOCK_FILE
        self.stop_path = self.root / STOP_FILE

    # ---------------------------------------------------------------- Zustand

    def building(self) -> bool:
        try:
            return lock_held(self.lock_path)
        except Exception:  # noqa: BLE001 - Zustand darf nie werfen
            return False

    def status(self) -> dict:
        """Zustand des Baus (Felder siehe IDLE); wirft nie."""
        try:
            return self._status()
        except Exception:  # noqa: BLE001
            return dict(IDLE)

    def _status(self) -> dict:
        held = self.building()
        raw = self._read_status()
        out = dict(IDLE)
        out["stop_requested"] = self.stop_path.exists()
        if held:
            out["state"] = RUNNING
            if raw is not None and raw.get("state") == RUNNING:
                out.update({key: raw.get(key, out[key]) for key in PROGRESS_FIELDS})
                last = raw.get("last")
            else:  # Bau lebt, hat aber noch nichts geschrieben: der fruehere Ausgang bleibt "last"
                last = _previous_last(raw)
            if not isinstance(out.get("phase_total"), int):
                out["phase_total"] = len(PHASES)
        else:
            last = _previous_last(raw)
        out["last"] = self._with_activation(last)
        return out

    def _read_status(self) -> dict | None:
        for attempt in range(READ_TRIES):
            try:
                data = json.loads(self.status_path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return None
            except (OSError, ValueError):
                if attempt + 1 < READ_TRIES:
                    time.sleep(READ_PAUSE_S)
                continue
            return data if isinstance(data, dict) else None
        return None

    def previous_last(self) -> dict | None:
        """"last" so, wie ihn ein neuer Bau uebernimmt (toter Bau = unterbrochen)."""
        return _previous_last(self._read_status())

    def _with_activation(self, last: Any) -> dict | None:
        if not isinstance(last, dict):
            return None
        last = dict(last)
        version = last.get("version")
        if last.get("result") == DONE and isinstance(version, str) and version:
            pointer = self._read_pointer() or {}
            last["activated"] = version in (pointer.get("version"), pointer.get("previous"))
        return last

    def request_stop(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.stop_path.write_text(now_text(), encoding="utf-8")

    # ---------------------------------------------------------------- Modelle

    def _read_pointer(self) -> dict | None:
        try:
            data = json.loads(self.pointer_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _complete(self, version: Any) -> bool:
        if not isinstance(version, str) or not VERSION_RE.fullmatch(version) or ".." in version:
            return False
        folder = self.models_dir / version
        return (folder / HEAD_FILE).is_file() and (folder / META_FILE).is_file()

    def active_version(self) -> str | None:
        try:
            version = (self._read_pointer() or {}).get("version")
            return version if self._complete(version) else None
        except Exception:  # noqa: BLE001
            return None

    def versions(self) -> list[str]:
        """Vollstaendige Modelle, aelteste zuerst (Namen enthalten Datum und Uhrzeit)."""
        try:
            names = [p.name for p in self.models_dir.iterdir() if p.is_dir()]
        except OSError:
            return []
        return sorted(n for n in names if self._complete(n))

    def use(self, version: str) -> None:
        if not self._complete(version):
            raise ValueError(f"unbekannte Modellversion: {version!r}")
        previous = self.active_version()
        doc = {"version": version, "previous": previous if previous != version else None, "since": now_text()}
        write_json_atomic(self.pointer_path, doc)

    def meta(self, version: str | None = None) -> dict | None:
        version = self.active_version() if version is None else version
        if not self._complete(version):
            return None
        try:
            data = json.loads((self.models_dir / version / META_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def library_counts(self) -> dict | None:
        """Artist-Zaehlung des verwendeten Modells, sonst des neuesten Baus (Library-Quelle ohne Serato)."""
        candidates = [v for v in [self.active_version()] if v] + list(reversed(self.versions()))
        for version in candidates:
            try:
                data = json.loads((self.models_dir / version / COUNTS_FILE).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                return data
        return None


def _previous_last(raw: Mapping | None) -> dict | None:
    if raw is None:
        return None
    if raw.get("state") == RUNNING:
        return {"run": raw.get("run"), "finished_at": raw.get("updated_at"), "result": FAILED,
                "reason": INTERRUPTED, "message": INTERRUPTED_TEXT, "version": None, "activated": False,
                "device": raw.get("device"), "duration_s": None, "metrics": None}
    last = raw.get("last")
    return dict(last) if isinstance(last, dict) else None


def default_store() -> Store:
    """Store unter APP_DATA_DIR/genre; config erst hier, damit der Import leicht bleibt."""
    from musicautomate.core.config import APP_DATA_DIR

    return Store(Path(APP_DATA_DIR) / "genre")


# --------------------------------------------------------------------------- Schreiben


def write_json_atomic(path: Path, data: Any, *, tries: int = WRITE_TRIES, pause_s: float = WRITE_PAUSE_S) -> None:
    """JSON ueber eine Temp-Datei und os.replace; Windows-Lesern zuliebe mit Wiederholungen."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        # backslashreplace: ein Surrogat (Dateiname, der kein UTF-8 ist) wird zur gueltigen \udXXX-Folge
        with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace", newline="\n") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        for attempt in range(tries):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt + 1 >= tries:
                    raise
                time.sleep(pause_s)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


class StatusWriter:
    """status.json fuer den Bau: Felder zusammengefuehrt, hoechstens etwa einmal je WRITE_EVERY_S.

    Ein zurueckgehaltenes Update schreibt ein Timer nach, damit ein Bau, der danach an einer
    langsamen Datei haengt, nie einen aelteren Stand zeigt. finish() schreibt den Abschluss
    in einem Schritt; danach wird nichts mehr geschrieben. done geht innerhalb einer Phase
    nie zurueck. Ein Fehlschlag beim Schreiben haelt den Bau nie an.
    """

    def __init__(self, fields: Mapping[str, Any], *, path: Path,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.path = Path(path)
        self.fields: dict[str, Any] = dict(fields)
        self.clock = clock
        self._last_write: float | None = None
        self._lock = threading.RLock()
        self._timer: threading.Timer | None = None
        self._pending = False
        self._closed = False

    def update(self, *, force: bool = False, **fields: Any) -> bool:
        with self._lock:
            if self._closed:
                return False
            if ("done" in fields and fields.get("phase", self.fields.get("phase")) == self.fields.get("phase")
                    and isinstance(fields["done"], int) and isinstance(self.fields.get("done"), int)):
                fields["done"] = max(fields["done"], self.fields["done"])
            self.fields.update(fields)
            now = self.clock()
            if not force and self._last_write is not None and now - self._last_write < WRITE_EVERY_S:
                self._pending = True
                if self._timer is None:
                    delay = min(max(WRITE_EVERY_S - (now - self._last_write), 0.0), WRITE_EVERY_S)
                    self._timer = threading.Timer(delay, self._flush)
                    self._timer.daemon = True
                    self._timer.start()
                return False
            return self._write(final=False)

    def finish(self, fields: Mapping[str, Any]) -> bool:
        with self._lock:
            if self._closed:
                return False
            self.fields.update(fields)
            result = self._write(final=True)
            self._closed = True
            return result

    def _flush(self) -> None:
        with self._lock:
            self._timer = None
            if self._pending and not self._closed:
                self._write(final=False)

    def _write(self, *, final: bool) -> bool:
        if self._timer is not None and self._timer is not threading.current_thread():
            self._timer.cancel()
            self._timer = None
        self.fields["updated_at"] = now_text()
        tries, pause = (FINAL_TRIES, FINAL_PAUSE_S) if final else (WRITE_TRIES, WRITE_PAUSE_S)
        try:
            write_json_atomic(self.path, self.fields, tries=tries, pause_s=pause)
        except OSError:
            return False
        self._last_write = self.clock()
        self._pending = False
        return True
