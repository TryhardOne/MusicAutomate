"""Is Serato running? A fast process check for the moment right before a file is replaced.

    serato_processes_fast()  Toolhelp32 snapshot via ctypes (about 5-15 ms); raises OSError
    serato_processes()       the fast check, else tasklist; raises OSError when both fail

Both return the sorted names of running processes whose name starts with "Serato" (any
case), [] when there is none. A caller that is about to write must treat an exception as
"unknown" and refuse to write. Outside Windows there is no Serato: the fast check raises
and the tasklist fallback returns [], as cli.serato_processes always did.
"""

import csv
import subprocess
import sys

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TH32CS_SNAPPROCESS = 0x00000002
_ERROR_NO_MORE_FILES = 18
_PREFIX = "serato"
_api = None  # (kernel32, PROCESSENTRY32W) for Toolhelp32, created on first use


def serato_processes_fast() -> list[str]:
    """Running Serato processes from a Toolhelp32 snapshot; OSError when the snapshot fails."""
    return _serato_names(_toolhelp_names())


def serato_processes() -> list[str]:
    """Running Serato processes: the fast check, else tasklist; OSError when both fail."""
    try:
        return serato_processes_fast()
    except OSError as fast_error:
        try:
            return _serato_names(_tasklist_names())
        except (OSError, subprocess.SubprocessError) as exc:
            raise OSError(f"Toolhelp32: {fast_error}; tasklist: {exc}") from exc


def _serato_names(names: list[str]) -> list[str]:
    return sorted({name for name in names if name.lower().startswith(_PREFIX)})


def _toolhelp_names() -> list[str]:
    """The executable names of all processes (CreateToolhelp32Snapshot, Process32FirstW/NextW)."""
    if sys.platform != "win32":
        raise OSError("Toolhelp32 gibt es nur unter Windows")
    import ctypes

    kernel32, entry_type = _toolhelp_api()
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot is None or snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    names = []
    try:
        entry = entry_type()
        entry.dwSize = ctypes.sizeof(entry_type)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            names.append(entry.szExeFile)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        if (error := ctypes.get_last_error()) != _ERROR_NO_MORE_FILES:
            raise ctypes.WinError(error)
    finally:
        kernel32.CloseHandle(snapshot)
    if not names:  # at least this process must be listed: an empty snapshot is no answer
        raise OSError("Toolhelp32 lieferte keine Prozesse")
    return names


def _toolhelp_api():
    """kernel32 with typed Toolhelp32 functions and the PROCESSENTRY32W structure, created once.

    A private WinDLL, so other users of ctypes.windll are not affected by the argtypes.
    """
    global _api
    if _api is not None:
        return _api
    import ctypes
    from ctypes import wintypes

    class ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),  # ULONG_PTR
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),  # MAX_PATH
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    for name in ("Process32FirstW", "Process32NextW"):
        function = getattr(kernel32, name)
        function.restype = wintypes.BOOL
        function.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _api = (kernel32, ProcessEntry32W)
    return _api


def _tasklist_names() -> list[str]:
    """The image names tasklist lists ([] outside Windows)."""
    if sys.platform != "win32":
        return []
    listing = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"], capture_output=True, check=True, timeout=30,
        encoding="oem", errors="replace", creationflags=_NO_WINDOW,
    ).stdout
    return [row[0] for row in csv.reader(listing.splitlines()) if row]
