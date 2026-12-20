"""File locks shared by every autocue process; the operating system releases them when a process dies.

    with write_lock(purpose="vorschlag --schreiben"):   # ledger appends and library writes
        ...
    with train_lock(purpose="lernen", timeout_s=5):      # training runs
        ...

A FileLock holds a lock on byte 0 of an open handle of its lock file (msvcrt.locking on
Windows, fcntl.flock elsewhere). Nothing has to be cleaned up after a crash: when the
process ends, however it ends, the OS drops the lock. The handle is not inherited by child
processes (ffmpeg, workers), so a surviving child cannot keep the lock alive either.

Who holds a lock (pid, host, purpose, started, command) is written to a sidecar
"<lock>.info" after acquiring and removed before releasing; it is information for the
"busy" message only (Windows does not let other processes read a locked byte, so it cannot
live in the lock file itself). Locks are not reentrant: a second acquire of the same lock
file, even in the same process, raises LockBusyError. write_lock_held() tells whether this
process holds the write lock (the ledger asserts it before appending). FileLock.probe() tells
whether a lock is held without keeping it and without writing a sidecar ("einrichten", and
the readers of the training lock).
"""

import errno
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from autocue import state
from autocue.surrogates import json_text

WRITE_LOCK = "write.lock"
TRAIN_LOCK = "train.lock"
_BUSY_ERRNOS = {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, getattr(errno, "EDEADLOCK", errno.EDEADLK)}

_held: set[str] = set()  # lock files this process holds (normalised paths)


class LockBusyError(RuntimeError):
    """Another holder (another process or another FileLock of this one) has the lock (exit code 5)."""

    def __init__(self, path: Path, holder: dict | None) -> None:
        self.path = Path(path)
        self.holder = holder
        super().__init__(_busy_text(self.path, holder))


class FileLock:
    """An exclusive, OS-released lock on path (see module docstring); a context manager.

    timeout_s: how long acquire() keeps trying (every poll_s seconds) before it raises
    LockBusyError; 0 tries once.
    """

    def __init__(
        self, path: Path, *, purpose: str, timeout_s: float = 0.0, poll_s: float = 0.25, extra: dict | None = None
    ) -> None:
        self.path = Path(path)
        self.purpose = purpose
        self.extra = dict(extra or {})  # more fields for the .info sidecar, e.g. {"run": ...} of a training run
        self.timeout_s = timeout_s
        self.poll_s = poll_s
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    @property
    def info_path(self) -> Path:
        return self.path.with_name(self.path.name + ".info")

    def acquire(self) -> Self:
        if self.held:
            raise RuntimeError(f"{self.path} ist von diesem FileLock schon gesperrt")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + max(self.timeout_s, 0.0)
        while True:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
            try:
                locked = _try_lock(fd)
            except BaseException:
                os.close(fd)
                raise
            if locked:
                break
            os.close(fd)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LockBusyError(self.path, self.holder())
            time.sleep(min(self.poll_s, remaining))
        self._fd = fd
        _held.add(_key(self.path))
        self._write_info()
        return self

    def release(self) -> None:
        """Give the lock back (nothing happens when it is not held)."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        _held.discard(_key(self.path))  # before unlocking: another thread may acquire right after
        try:
            self.info_path.unlink(missing_ok=True)  # before unlocking: the next holder writes its own
        except OSError:
            pass  # a reader has it open right now; it is information only
        try:
            _unlock(fd)
        finally:
            os.close(fd)

    def probe(self) -> bool:
        """True when the lock is held now (by another process, or by this one); nothing is kept or written.

        Takes the lock for an instant and gives it back at once, without writing the .info
        sidecar (a reader must never take the prober for the holder) and without creating
        the lock file: a missing lock file was never locked. OSError when the state folder
        cannot be read.
        """
        if is_held(self.path):
            return True
        try:
            fd = os.open(self.path, os.O_RDWR | getattr(os, "O_BINARY", 0))
        except FileNotFoundError:
            return False
        try:
            if not _try_lock(fd):
                return True
            _unlock(fd)
            return False
        finally:
            os.close(fd)

    def holder(self) -> dict | None:
        """The holder information of the sidecar file, None when there is none or it is unreadable."""
        try:
            info = json.loads(self.info_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return info if isinstance(info, dict) else None

    def __enter__(self) -> Self:
        return self.acquire()

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.release()

    def _write_info(self) -> None:
        info = {
            "pid": os.getpid(),
            "host": state.machine_name(),
            "purpose": self.purpose,
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
            "command": subprocess.list2cmdline(sys.argv),
            **self.extra,
        }
        try:
            self.info_path.write_text(json_text(info), encoding="utf-8")  # argv may hold a lone surrogate
        except OSError:
            pass  # the lock itself is held; the sidecar only makes the busy message nicer


def write_lock(*, purpose: str, timeout_s: float = 0.0) -> FileLock:
    """The lock for ledger appends and library writes: <state>/locks/write.lock."""
    return FileLock(state.locks_dir() / WRITE_LOCK, purpose=purpose, timeout_s=timeout_s)


def train_lock(*, purpose: str, timeout_s: float = 0.0, run: str | None = None) -> FileLock:
    """The lock for training runs: <state>/locks/train.lock; run (the training run's id) goes into its .info."""
    extra = None if run is None else {"run": run}
    return FileLock(state.locks_dir() / TRAIN_LOCK, purpose=purpose, timeout_s=timeout_s, extra=extra)


def is_held(path: Path) -> bool:
    """True when this process holds the lock on path (through any FileLock)."""
    return _key(Path(path)) in _held


def write_lock_held() -> bool:
    """True when this process holds the write lock of the current state folder."""
    return is_held(state.locks_dir() / WRITE_LOCK)


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _busy_text(path: Path, holder: dict | None) -> str:
    if not holder:
        return f"Sperre belegt: {path} (ein anderer autocue-Vorgang läuft gerade; Inhaber unbekannt)"
    started = holder.get("started")
    try:
        since = f", seit {datetime.fromisoformat(str(started)).astimezone():%d.%m.%Y %H:%M:%S}"
    except ValueError:
        since = f", seit {started}" if started else ""
    host = f" auf {holder['host']}" if holder.get("host") else ""
    return f"Sperre belegt: {holder.get('purpose') or 'autocue'} (PID {holder.get('pid', '?')}{host}{since}) – bitte warten, bis er fertig ist"


if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in _BUSY_ERRNOS:
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in _BUSY_ERRNOS:
                return False
            raise
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
