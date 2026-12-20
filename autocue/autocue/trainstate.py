"""The learning state on disk: where a training run keeps its files and what "learning" reports.

Light on purpose (no numpy, no torch): lernstand, status and lernen import it, and the training
run (autocue.train) writes through it. Binding: docs/contract_autocue_ma_einrichtung.md, 4-6.

FILES (below <state>/train/)
    status.json           written only by the run (StatusWriter): its progress while it runs, at
                          the end "state": "beendet" and "last", the outcome. autocue-internal.
    runs/<run>/lauf.log   stdout and stderr of the run (the child process of "lernen --neu").
    runs/<run>/stop       "lernen --abbrechen" asks the run <run> to stop (one file per run, so a
                          stop file left behind never ends the NEXT run).
    runs/<run>/index.jsonl  the examples of the run (library.write_index), for a later look.
    features/             the run's own feature cache, kept between runs.

THE LEARNING OBJECT (learning_object)
"state" is "laeuft" while <state>/locks/train.lock is held (probed without writing anything),
"bereit" otherwise, and "fehler" only when status.json cannot be read. A run whose status.json
still says "laeuft" while the lock is free died (power cut, killed): it is reported as "last"
with result "fehler", reason "unterbrochen" - on every read, nothing is written; the next run
takes that over into its own "last".

"activated" of a built "last" ("uebernommen" with a version) is true as soon as that version was
ever switched on: active now or the pointer's "previous" (models/current.json, read first), or
named by a "model_switched" event of the ledger (read only when the pointer does not decide).
It is computed whenever the object is built - the run writes false into status.json and nothing
else writes that file. An unreadable pointer gives false (no model is active then; the ledger is
not asked), an unreadable ledger false where the pointer does not decide - never an error.
"""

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

from autocue import locks, registry, state
from autocue.surrogates import json_text

STATUS_FILE = "status.json"
STATUS_FORMAT = "autocue-train-status/1"
RUNS_DIR = "runs"
FEATURES_DIR = "features"
LOG_FILE = "lauf.log"
STOP_FILE = "stop"
INDEX_FILE = "index.jsonl"

RUNNING, FINISHED = "laeuft", "beendet"  # status.json "state"
READY, BROKEN = "bereit", "fehler"  # learning "state" besides RUNNING
PHASES = ("scan", "merkmale", "training", "bewertung", "speichern")
UNITS = {"scan": "tracks", "merkmale": "tracks", "training": "komponenten", "bewertung": "tracks",
         "speichern": "schritte"}
ESTIMATED_UNITS = frozenset({"tracks"})  # eta_s only where the steps of a phase are alike
ACCEPTED, FAILED, STOPPED = "uebernommen", "fehler", "abgebrochen"  # last.result
INTERRUPTED = "unterbrochen"
INTERRUPTED_TEXT = "Lernlauf wurde unterbrochen"
RUN_ID = re.compile(r"\d{8}-\d{6}")

READ_TRIES, READ_PAUSE_S = 5, 0.05  # status.json may be swapped right now (Windows: replace while reading)
WRITE_EVERY_S = 1.0  # at most about one progress write per second (contract 6)
WRITE_TRIES, WRITE_PAUSE_S = 3, 0.05
FINAL_TRIES, FINAL_PAUSE_S = 40, 0.25  # the last write of a run tries for about 10 s

# the fields of the learning object while nothing runs (contract 5)
IDLE: dict[str, Any] = {
    "state": READY, "auto": False, "trusted_new": 0, "threshold": None, "due": False,
    "pid": None, "run": None, "stop_requested": False, "device": None, "device_problem": None,
    "phase": None, "phase_n": None, "phase_total": len(PHASES), "unit": None, "done": None, "total": None,
    "detail": None, "started_at": None, "phase_started_at": None, "eta_s": None, "log": None, "last": None,
}
PROGRESS_FIELDS = ("pid", "run", "device", "device_problem", "phase", "phase_n", "phase_total", "unit", "done",
                   "total", "detail", "started_at", "phase_started_at", "eta_s", "log")


# --------------------------------------------------------------------------- places


def train_root() -> Path:
    return state.train_dir()


def status_path() -> Path:
    return train_root() / STATUS_FILE


def features_dir() -> Path:
    return train_root() / FEATURES_DIR


def run_dir(run: str) -> Path:
    return train_root() / RUNS_DIR / run


def log_path(run: str) -> Path:
    return run_dir(run) / LOG_FILE


def stop_path(run: str) -> Path:
    return run_dir(run) / STOP_FILE


def stop_requested(run: str | None) -> bool:
    return run is not None and stop_path(run).exists()


def now_text() -> str:
    """Local time with offset, seconds (as the contract's examples)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_run_id(now: datetime | None = None) -> str:
    """"JJJJMMTT-HHMMSS" of now whose run folder does not exist yet (counts up a second when it does)."""
    moment = (now or datetime.now()).replace(microsecond=0)
    while True:
        run = f"{moment:%Y%m%d-%H%M%S}"
        if not run_dir(run).exists():
            return run
        moment = datetime.fromtimestamp(moment.timestamp() + 1)


# --------------------------------------------------------------------------- reading


class StatusUnreadable(Exception):
    """status.json exists but is no JSON object (German message)."""


def read_status(path: Path | None = None) -> dict[str, Any] | None:
    """status.json, None when there is none; StatusUnreadable when it stays unreadable over a few tries."""
    path = path or status_path()
    problem = ""
    for attempt in range(READ_TRIES):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:  # PermissionError while it is replaced (Windows), or a torn file
            problem = f"{type(exc).__name__}: {exc}"
        else:
            if isinstance(data, dict):
                return data
            problem = "kein JSON-Objekt"
        if attempt + 1 < READ_TRIES:
            time.sleep(READ_PAUSE_S)
    raise StatusUnreadable(f"Lernzustand {path} ist nicht lesbar ({problem})")


def interrupted_last(status: Mapping[str, Any]) -> dict[str, Any]:
    """The "last" of a run that died while status.json said "laeuft"."""
    return {
        "run": status.get("run"), "finished_at": status.get("updated_at"), "result": FAILED,
        "reason": INTERRUPTED, "activated": False, "version": None, "message": INTERRUPTED_TEXT,
        "device": status.get("device"), "device_problem": status.get("device_problem"),
    }


def previous_last(status: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """What "last" is when the lock is free: the dead run, or the finished run's "last"."""
    if status is None:
        return None
    if status.get("state") == RUNNING:
        return interrupted_last(status)
    last = status.get("last")
    return dict(last) if isinstance(last, dict) else None


def was_switched_on(version: str) -> bool:
    """True when version was ever the active model: the pointer first, then the ledger.

    False when the pointer is broken or unreadable: then no model of this computer is active, and
    "use model" is what repairs the pointer (registry._replace_pointer) - the ledger is not asked.
    """
    try:
        pointer = registry.read_pointer()
    except registry.RegistryError:
        return False
    if pointer is not None and version in (pointer.get("version"), pointer.get("previous")):
        return True
    return _switched_in_ledger(version)


def _switched_in_ledger(version: str) -> bool:
    """A "model_switched" event to version in the ledger; False when it cannot be read.

    Reads the file line by line without the ledger's checks (only reading, nothing is decided
    for a write) and parses only lines that name both the event and the version.
    """
    if not version.isascii():  # version ids are "v-JJJJMMTT-HHMM"
        return False
    needle, event = version.encode("ascii"), registry.SWITCH_EVENT.encode("ascii")
    try:
        with state.ledger_path().open("rb") as fh:
            for line in fh:
                if event not in line or needle not in line:
                    continue
                try:
                    found = json.loads(line)
                except ValueError:  # a torn last line
                    continue
                if (isinstance(found, dict) and found.get("event") == registry.SWITCH_EVENT
                        and found.get("version") == version):
                    return True
    except OSError:
        return False
    return False


def _with_activation(last: Any) -> Any:
    """last with "activated" for a built version (see THE LEARNING OBJECT); anything else unchanged."""
    if not isinstance(last, dict) or last.get("result") != ACCEPTED or last.get("activated") is True:
        return last
    version = last.get("version")
    if not isinstance(version, str) or not version:
        return last
    return {**last, "activated": was_switched_on(version)}


def learning_object(*, probe: Callable[[], tuple[bool, dict | None]] | None = None) -> dict[str, Any]:
    """The contract's learning object (lernstand, status, lernen). Writes nothing.

    OSError (state folder unreadable) propagates; the caller decides what that means.
    """
    held, holder = (probe or _probe_train_lock)()
    learning = dict(IDLE)
    try:
        status = read_status()
    except StatusUnreadable as exc:
        if not held:
            return {**learning, "state": BROKEN, "detail": str(exc)}
        status = None
    if not held:
        learning["last"] = _with_activation(previous_last(status))
        return learning
    holder = holder or {}
    run = holder.get("run")
    learning["state"] = RUNNING
    if status is not None and status.get("state") == RUNNING and (run is None or status.get("run") == run):
        learning.update({key: status.get(key, learning[key]) for key in PROGRESS_FIELDS})
        learning["last"] = status.get("last")
    else:  # the run holds the lock but has not written its status yet: the earlier outcome is still "last"
        learning.update(pid=holder.get("pid"), run=run, log=None if run is None else str(log_path(run)))
        learning["last"] = previous_last(status)
    learning["last"] = _with_activation(learning["last"])
    learning["stop_requested"] = stop_requested(learning["run"])
    return learning


def safe_learning_object() -> dict[str, Any]:
    """learning_object() for documents that must never fail because of it (status, lernen): "fehler" on any error."""
    try:
        return learning_object()
    except Exception as exc:  # noqa: BLE001 - the document must still be written
        return {**IDLE, "state": BROKEN, "detail": f"Lernzustand nicht lesbar: {exc}"}


def state_unreadable() -> str | None:
    """lernstand's check of the state folder (the probe of train.lock): its text when it cannot be read, else None.

    The same message as lernstand's "ledger_fehler". For the gates that would otherwise call an
    unreadable state folder "not set up" (7): the setup file cannot even be read there.
    """
    try:
        _probe_train_lock()
    except OSError as exc:
        return f"Zustandsordner nicht lesbar: {exc}"
    return None


def _probe_train_lock() -> tuple[bool, dict | None]:
    lock = locks.train_lock(purpose="lernstand")
    if lock.probe():
        return True, lock.holder()
    return False, None


# --------------------------------------------------------------------------- writing (only the run)


def _replace(source: str, target: Path) -> None:
    os.replace(source, target)  # its own name: tests make it fail


class StatusWriter:
    """Writes status.json for the run: merged fields, at most about once per WRITE_EVERY_S.

    An update held back by that rule is written by a timer when the interval is over (unless a
    later write took it along): a run that hangs right after it (one file on a slow drive) never
    shows an older state than the one it reported. The final write cancels the timer, and
    nothing is written after it. finish() merges the closing fields and writes them as one
    step, so the timer cannot write a half closed state in between.
    A failed write (Windows: someone reads the file right now) is retried a few times and then
    left for the next one; failures are counted, the run never stops because of them.
    done never goes back within a phase.
    """

    def __init__(self, fields: Mapping[str, Any], *, path: Path | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.path = path or status_path()
        self.fields: dict[str, Any] = {"format": STATUS_FORMAT, **fields}
        self.clock = clock
        self.failures = 0
        self.writes = 0
        self._last_write: float | None = None
        self._lock = threading.RLock()  # the timer thread writes, too
        self._timer: threading.Timer | None = None
        self._pending = False
        self._closed = False

    def update(self, *, force: bool = False, **fields: Any) -> bool:
        """Merge fields and write when due (or force); True when status.json was written now."""
        with self._lock:
            if ("done" in fields and fields.get("phase", self.fields.get("phase")) == self.fields.get("phase")
                    and isinstance(fields["done"], int) and isinstance(self.fields.get("done"), int)):
                fields["done"] = max(fields["done"], self.fields["done"])
            self.fields.update(fields)
            now = self.clock()
            if not force and self._last_write is not None and now - self._last_write < WRITE_EVERY_S:
                self._pending = True
                self._schedule(WRITE_EVERY_S - (now - self._last_write))
                return False
            return self.write(final=False)

    def finish(self, fields: Mapping[str, Any]) -> bool:
        """Merge the closing fields and write the final state, as one step for the timer thread."""
        with self._lock:
            self.fields.update(fields)
            return self.write(final=True)

    def _schedule(self, delay_s: float) -> None:
        if self._timer is not None or self._closed:
            return  # one pending write takes the newest fields along
        self._timer = threading.Timer(min(max(delay_s, 0.0), WRITE_EVERY_S), self._flush)
        self._timer.daemon = True
        self._timer.start()

    def _flush(self) -> None:
        with self._lock:
            if self._timer is threading.current_thread():
                self._timer = None
            if self._pending and not self._closed:
                self.write(final=False)

    def write(self, *, final: bool) -> bool:
        with self._lock:
            if self._timer is not None and self._timer is not threading.current_thread():
                self._timer.cancel()
                self._timer = None
            if final:
                self._closed = True
            return self._write(final)

    def _write(self, final: bool) -> bool:
        tries, pause = (FINAL_TRIES, FINAL_PAUSE_S) if final else (WRITE_TRIES, WRITE_PAUSE_S)
        self.fields["updated_at"] = now_text()
        # json_text: a message or path with a lone surrogate (a file name that is not UTF-8) as \udXXX
        text = json_text(self.fields, indent=1) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
        except OSError:
            self.failures += 1
            return False
        for attempt in range(tries):
            try:
                _replace(tmp, self.path)
            except OSError:
                self.failures += 1
                if attempt + 1 < tries:
                    time.sleep(pause)
                continue
            self._last_write = self.clock()
            self.writes += 1
            self._pending = False
            return True
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
