"""What this computer offers autocue: the "environment" object of "einrichten --pruefen" (contract 3.2).

    environment.environment()   # {"python", "platform", "supported", "ffmpeg", "cpus", "ram_bytes",
                                #  "free_bytes", "missing"}
    environment.missing()       # the same "missing" list ("lernen --neu": voraussetzung_fehlt)

REQUIRED_PACKAGES is THE list of what the package really imports (searched over every import
of autocue/; tests/test_einrichten.py keeps it equal to the dependencies of pyproject.toml).
librosa is not in it: autocue uses it for one mel filterbank only, and that ships as a resource
(autocue.features); pyproject names it as the optional extra "librosa".

Nothing heavy is imported here: packages are only looked up (importlib.util.find_spec of the
top-level name, which imports nothing), ffmpeg with shutil.which. numpy and mutagen are
needed by the CLI start itself, so their absence cannot be reported by autocue (contract 0.4:
MusicAutomate checks them before calling autocue); they are listed anyway, as the package
needs them. ram_bytes and free_bytes are plain information, no thresholds.
"""

import importlib.util
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from autocue import paths

# (distribution name for pip and "missing", import name for find_spec)
REQUIRED_PACKAGES: tuple[tuple[str, str], ...] = (
    ("numpy", "numpy"),
    ("scipy", "scipy"),
    ("scikit-learn", "sklearn"),
    ("joblib", "joblib"),
    ("threadpoolctl", "threadpoolctl"),
    ("mutagen", "mutagen"),
    ("torch", "torch"),
)
FFMPEG = "ffmpeg"  # decodes the audio (autocue.audio); "missing" names it like a package
SUPPORTED_PLATFORM = "win32"  # setting up and learning: Windows only


def environment() -> dict[str, Any]:
    """The contract's "environment" object (see the module docstring); never raises, imports nothing heavy."""
    name = paths.platform_name()
    ffmpeg = shutil.which(FFMPEG) is not None
    return {
        "python": platform.python_version(),
        "platform": name,
        "supported": name == SUPPORTED_PLATFORM,
        "ffmpeg": ffmpeg,
        "cpus": os.cpu_count(),
        "ram_bytes": _ram_bytes(),
        "free_bytes": _free_bytes(),
        "missing": _missing(ffmpeg),
    }


def missing() -> list[str]:
    """Distribution names of REQUIRED_PACKAGES that cannot be found, then "ffmpeg" when it is not on PATH."""
    return _missing(shutil.which(FFMPEG) is not None)


def _missing(ffmpeg: bool) -> list[str]:
    names = [dist for dist, module in REQUIRED_PACKAGES if _find_spec(module) is None]
    return names if ffmpeg else [*names, FFMPEG]


def _find_spec(module: str) -> object | None:
    try:
        return importlib.util.find_spec(module)
    except (ImportError, ValueError):  # a broken installation counts as missing
        return None


def _ram_bytes() -> int | None:
    """Physical memory of the computer, None when it cannot be found out."""
    try:
        if sys.platform == "win32":
            return _windows_ram_bytes()
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except (OSError, ValueError, AttributeError):
        return None


def _windows_ram_bytes() -> int | None:
    import ctypes
    from ctypes import wintypes

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(MemoryStatusEx)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullTotalPhys)


def _free_bytes() -> int | None:
    """Free space on the drive of the state folder (its nearest existing parent; nothing is created)."""
    try:
        folder = paths.state_dir()
    except paths.StateError:
        return None
    for candidate in (folder, *folder.parents):
        try:
            if Path(candidate).is_dir():
                return int(shutil.disk_usage(candidate).free)
        except OSError:
            return None
    return None
