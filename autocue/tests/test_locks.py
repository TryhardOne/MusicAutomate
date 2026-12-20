"""Tests of autocue.locks: busy detection in and across processes, OS release on process death, timeouts.

Every lock file lies in the test's own state folder (conftest); child processes inherit it
through AUTOCUE_STATE_DIR.
"""

import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from autocue import locks, state
from autocue.locks import FileLock, LockBusyError
from autocue.paths import PROJECT_ROOT

# A child process that takes the write lock, reports, and keeps it for argv[1] seconds.
# With "--enkel" it first starts a grandchild that inherits every inheritable handle.
CHILD = """
import subprocess, sys, time
from autocue import locks
lock = locks.write_lock(purpose="kindprozess").acquire()
if "--enkel" in sys.argv:
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], close_fds=False)
    print(grandchild.pid, flush=True)
print("gesperrt", flush=True)
time.sleep(float(sys.argv[1]))
"""


@contextmanager
def child_holding_lock(*args: str) -> Iterator[tuple[subprocess.Popen, list[str]]]:
    """Start CHILD; yields the process and the lines it printed up to "gesperrt"."""
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, "60", *args], cwd=PROJECT_ROOT, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
    )
    try:
        lines = []
        while (line := child.stdout.readline()) and line.strip() != "gesperrt":
            lines.append(line.strip())
        assert line.strip() == "gesperrt", lines
        yield child, lines
    finally:
        child.kill()
        child.wait(timeout=30)
        child.stdout.close()


def test_acquire_release_and_holder_info(state_dir):
    lock = locks.write_lock(purpose="vorschlag --schreiben")
    assert not lock.held
    with lock:
        assert lock.held and lock.path == state_dir / "locks" / "write.lock"
        info = json.loads(lock.info_path.read_text(encoding="utf-8"))
        assert info["pid"] == os.getpid() and info["host"] == "STUDIOPC"
        assert info["purpose"] == "vorschlag --schreiben"
        assert set(info) == {"pid", "host", "purpose", "started", "command"}
        assert lock.holder() == info
    assert not lock.held and not lock.info_path.exists()
    assert lock.path.exists()  # the lock file itself stays; only the OS lock is gone
    with lock:  # a released FileLock can be taken again
        assert lock.held


def test_second_acquire_in_the_same_process_is_busy():
    with locks.write_lock(purpose="erster Lauf"):
        with pytest.raises(LockBusyError) as caught:
            locks.write_lock(purpose="zweiter Lauf").acquire()
    assert caught.value.holder["pid"] == os.getpid()
    assert caught.value.holder["purpose"] == "erster Lauf"
    assert "Sperre belegt: erster Lauf" in str(caught.value) and f"PID {os.getpid()}" in str(caught.value)
    with locks.write_lock(purpose="danach"):  # free again
        pass


def test_the_same_filelock_object_cannot_be_acquired_twice():
    lock = locks.train_lock(purpose="lernen").acquire()
    try:
        with pytest.raises(RuntimeError):
            lock.acquire()
    finally:
        lock.release()
    lock.release()  # releasing a free lock does nothing


def test_write_and_train_locks_are_independent(state_dir):
    with locks.write_lock(purpose="schreiben") as write, locks.train_lock(purpose="lernen") as train:
        assert write.held and train.held
        assert train.path == state_dir / "locks" / "train.lock"


def test_this_process_knows_what_it_holds():
    assert not locks.write_lock_held()
    with locks.write_lock(purpose="schreiben") as lock:
        assert locks.write_lock_held() and locks.is_held(lock.path)
        with locks.train_lock(purpose="lernen"):
            pass
        assert locks.write_lock_held()
    assert not locks.write_lock_held()


def test_held_lock_of_another_state_folder_is_not_this_one(monkeypatch, tmp_path):
    with locks.write_lock(purpose="anderer Ordner"):
        monkeypatch.setenv("AUTOCUE_STATE_DIR", str(tmp_path / "anderer_zustand"))
        assert not locks.write_lock_held()
        with locks.write_lock(purpose="hier"):
            assert locks.write_lock_held()


def test_another_process_holding_the_lock_is_busy_with_its_holder_info():
    with child_holding_lock() as (child, _):
        with pytest.raises(LockBusyError) as caught:
            locks.write_lock(purpose="test").acquire()
        assert caught.value.holder["pid"] == child.pid
        assert caught.value.holder["purpose"] == "kindprozess"
        assert f"PID {child.pid}" in str(caught.value)


def test_the_os_releases_the_lock_when_the_holder_is_killed():
    with child_holding_lock() as (child, _):
        with pytest.raises(LockBusyError):
            locks.write_lock(purpose="test").acquire()
        child.kill()
        child.wait(timeout=30)
        # Windows may take a moment to drop the locks of a terminated process
        with locks.write_lock(purpose="nach dem Absturz", timeout_s=10) as lock:
            assert lock.held
            assert lock.holder()["pid"] == os.getpid()  # the dead holder's info was replaced


def test_a_surviving_grandchild_does_not_keep_the_lock():
    """ffmpeg or a worker outliving autocue cannot block the next run.

    Windows ties byte-range locks to the process that took them; with flock the handle
    not being inheritable is what protects (os.open handles are non-inheritable).
    """
    with child_holding_lock("--enkel") as (child, lines):
        grandchild = int(lines[0])
        try:
            child.kill()
            child.wait(timeout=30)
            with locks.write_lock(purpose="test", timeout_s=10) as lock:
                assert lock.held
        finally:
            _kill(grandchild)


def _kill(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    else:
        os.kill(pid, 9)


def test_timeout_waits_until_the_holder_releases():
    holder = locks.write_lock(purpose="erster").acquire()
    timer = threading.Timer(0.5, holder.release)
    started = time.monotonic()
    timer.start()
    try:
        with locks.write_lock(purpose="zweiter", timeout_s=5) as lock:
            assert lock.held and locks.write_lock_held()
            waited = time.monotonic() - started
    finally:
        timer.join()
        holder.release()
    assert 0.4 <= waited < 5


def test_timeout_expires(tmp_path):
    with locks.write_lock(purpose="lange"):
        started = time.monotonic()
        with pytest.raises(LockBusyError):
            FileLock(state.locks_dir() / locks.WRITE_LOCK, purpose="kurz", timeout_s=0.3, poll_s=0.05).acquire()
        assert 0.25 <= time.monotonic() - started < 3


def test_busy_message_without_holder_info(tmp_path):
    path = tmp_path / "x.lock"
    with FileLock(path, purpose="a") as lock:
        lock.info_path.unlink()
        with pytest.raises(LockBusyError, match="Inhaber unbekannt") as caught:
            FileLock(path, purpose="b").acquire()
        assert caught.value.holder is None
        lock.info_path.write_text("{kaputt", encoding="utf-8")
        assert lock.holder() is None
