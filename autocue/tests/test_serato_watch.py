"""Tests of autocue.serato_watch: the Toolhelp32 fast path, the tasklist fallback and their failures.

No test assumes that Serato is or is not running on this computer.
"""

import os
import statistics
import subprocess
import sys
import time

import pytest

from autocue import serato_watch

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Toolhelp32 and tasklist are Windows only")

NAMES = ["System", "Serato DJ Pro.exe", "explorer.exe", "serato-helper.exe", "Serato DJ Pro.exe", "notserato.exe"]
TASKLIST = (
    '"System Idle Process","0","Services","0","8 K"\n"Serato DJ Pro.exe","4711","Console","1","900.000 K"\n'
    '"serato-helper.exe","12","Console","1","1 K"\n"python.exe","1","Console","1","1 K"\n'
)


def _fail(message: str):
    def raise_it(*args, **kwargs):
        raise OSError(message)

    return raise_it


def _tasklist(monkeypatch, listing: str = TASKLIST) -> list:
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=listing)

    monkeypatch.setattr(serato_watch.sys, "platform", "win32")
    monkeypatch.setattr(serato_watch.subprocess, "run", fake_run)
    return calls


def test_fast_path_filters_an_injected_process_list(monkeypatch):
    monkeypatch.setattr(serato_watch, "_toolhelp_names", lambda: list(NAMES))
    calls = _tasklist(monkeypatch, "")
    assert serato_watch.serato_processes_fast() == ["Serato DJ Pro.exe", "serato-helper.exe"]
    assert serato_watch.serato_processes() == ["Serato DJ Pro.exe", "serato-helper.exe"]
    assert calls == []  # tasklist is only the fallback


def test_no_serato_is_an_empty_list(monkeypatch):
    monkeypatch.setattr(serato_watch, "_toolhelp_names", lambda: ["System", "explorer.exe"])
    assert serato_watch.serato_processes_fast() == []
    assert serato_watch.serato_processes() == []


def test_a_ctypes_failure_falls_back_to_tasklist(monkeypatch):
    monkeypatch.setattr(serato_watch, "_toolhelp_names", _fail("CreateToolhelp32Snapshot fehlgeschlagen"))
    calls = _tasklist(monkeypatch)
    with pytest.raises(OSError):
        serato_watch.serato_processes_fast()
    assert serato_watch.serato_processes() == ["Serato DJ Pro.exe", "serato-helper.exe"]
    assert calls[0][0] == "tasklist"


@pytest.mark.parametrize(
    "tasklist_error",
    [OSError("tasklist fehlt"), subprocess.CalledProcessError(1, "tasklist"), subprocess.TimeoutExpired("tasklist", 30)],
    ids=["fehlt", "exit-code", "timeout"],
)
def test_both_failing_raises(monkeypatch, tasklist_error):
    def broken_run(cmd, **kwargs):
        raise tasklist_error

    monkeypatch.setattr(serato_watch, "_toolhelp_names", _fail("Toolhelp kaputt"))
    monkeypatch.setattr(serato_watch.sys, "platform", "win32")
    monkeypatch.setattr(serato_watch.subprocess, "run", broken_run)
    with pytest.raises(OSError, match="Toolhelp kaputt.*tasklist"):
        serato_watch.serato_processes()


@windows_only
def test_an_empty_snapshot_counts_as_failure(monkeypatch):
    class EmptyApi:
        @staticmethod
        def CreateToolhelp32Snapshot(flags, pid):
            return 1234

        @staticmethod
        def Process32FirstW(snapshot, entry):
            import ctypes

            ctypes.set_last_error(18)  # ERROR_NO_MORE_FILES: no process at all
            return 0

        @staticmethod
        def CloseHandle(handle):
            return 1

    _, entry_type = serato_watch._toolhelp_api()
    monkeypatch.setattr(serato_watch, "_toolhelp_api", lambda: (EmptyApi, entry_type))
    with pytest.raises(OSError, match="keine Prozesse"):
        serato_watch.serato_processes_fast()


def test_outside_windows_the_fast_check_raises_and_the_fallback_finds_nothing(monkeypatch):
    monkeypatch.setattr(serato_watch.sys, "platform", "linux")
    with pytest.raises(OSError):
        serato_watch._toolhelp_names()
    assert serato_watch.serato_processes() == []


@windows_only
def test_toolhelp_lists_this_process():
    names = serato_watch._toolhelp_names()
    assert os.path.basename(sys.executable) in names
    assert len(names) > 10
    assert serato_watch.serato_processes_fast() == sorted({n for n in names if n.lower().startswith("serato")})


@windows_only
def test_toolhelp_agrees_with_tasklist():
    fast = set(serato_watch._toolhelp_names())
    listed = set(serato_watch._tasklist_names())
    # processes come and go between the two snapshots; the long-lived ones must be in both
    for name in ("System", "explorer.exe", os.path.basename(sys.executable)):
        if name in listed:
            assert name in fast


@windows_only
def test_fast_check_takes_less_than_50_ms():
    serato_watch.serato_processes_fast()  # ctypes setup happens once
    durations = []
    for _ in range(5):
        started = time.perf_counter()
        serato_watch.serato_processes_fast()
        durations.append(time.perf_counter() - started)
    assert statistics.median(durations) < 0.050, durations
