"""Laeuft Serato? Rein lesende Prozess-Pruefung fuer Auto-Cue (11/2026).

Auto-Cue (autocue) schreibt Cue-Punkte in MP3s der Library. Serato schreibt
die Tags geladener Tracks beim Beenden zurueck und wuerde neue Cues dabei
ueberschreiben. MusicAutomate startet deshalb keinen Schreiblauf, solange ein
Serato-Prozess laeuft — die Pruefung hier vermeidet nur sinnlose Laeufe. Sie
ist eine Momentaufnahme: Serato kann zwischen Pruefung und Schreiben starten.
Die eigentliche Sperre ist autocues eigene Pruefung direkt vor jedem
Datei-Ersetzen.

Quellen, in dieser Reihenfolge:
  1. Toolhelp32-Snapshot per ctypes (CreateToolhelp32Snapshot,
     Process32FirstW/NextW): ~8 ms bei ~370 Prozessen (gemessen 11/2026).
  2. Rueckfall: tasklist /FO CSV /NH aus System32, ohne Konsolenfenster
     (CREATE_NO_WINDOW), Timeout TASKLIST_TIMEOUT_S (~0,4 s).
Eine leere Gesamtliste zaehlt als Fehlschlag (mindestens dieser Prozess muss
darin stehen). Scheitern beide Quellen, ist die Antwort None = unbekannt, und
is_running(None) ist True: lieber einen Lauf auslassen als in Dateien
schreiben, die Serato gerade offen hat. Ausserhalb von Windows gibt es keine
der beiden Quellen -> ebenfalls None.

Namensregel wie autocue (cli.serato_processes / autocue.serato_watch): ein
Prozess zaehlt, wenn sein Name ohne Ruecksicht auf Gross/Klein mit "serato"
BEGINNT ("Serato DJ Pro.exe", "serato_library_ipc_lock_tool.exe"; nicht
"notserato.exe").

Aufruf nur aus Worker-Threads (DiscoveryWorker), nie auf dem GUI-Thread: der
Rueckfall dauert. Qt-frei, nur Standardbibliothek + ctypes. Rein lesend: das
Modul startet kein Programm ausser tasklist selbst und beendet nie einen
Prozess. Beide Quellen lassen sich fuer Tests injizieren (serato_processes(snapshot=,
tasklist=)).
"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from typing import Callable

PREFIX = "serato"
TASKLIST_TIMEOUT_S = 30

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TH32CS_SNAPPROCESS = 0x00000002
_ERROR_NO_MORE_FILES = 18
_api = None  # (kernel32, PROCESSENTRY32W) fuer Toolhelp32, beim ersten Aufruf gebaut


def serato_processes(
    *,
    snapshot: Callable[[], list[str]] | None = None,
    tasklist: Callable[[], str] | None = None,
) -> list[str] | None:
    """Sortierte, eindeutige Namen der laufenden serato*-Prozesse.

    [] = Serato laeuft nicht; None = unbekannt (beide Quellen gescheitert).

    snapshot liefert die Namen ALLER Prozesse (Standard: _toolhelp_names),
    tasklist die rohe CSV-Ausgabe von tasklist (Standard: _run_tasklist);
    sie wird mit _tasklist_names zerlegt. Der Rueckfall laeuft nur, wenn der
    Snapshot scheitert.
    """
    primary = snapshot if snapshot is not None else _toolhelp_names
    try:
        return _serato_names(primary())
    except Exception:  # jeder Fehler der Quelle = keine Antwort -> Rueckfall
        pass
    fallback = tasklist if tasklist is not None else _run_tasklist
    try:
        return _serato_names(_tasklist_names(fallback()))
    except Exception:  # beide gescheitert = unbekannt; der Aufrufer wertet das als "laeuft"
        return None


def is_running(names: list[str] | None) -> bool:
    """True, wenn Serato laeuft ODER der Zustand unbekannt ist (None)."""
    return names is None or bool(names)


def _serato_names(all_names: list[str]) -> list[str]:
    """Die serato*-Namen aus der Liste aller Prozesse; OSError bei leerer Liste."""
    names = list(all_names)
    if not names:
        raise OSError("leere Prozessliste ist keine Antwort")
    return sorted({name for name in names if name.lower().startswith(PREFIX)})


def _toolhelp_names() -> list[str]:
    """Die Exe-Namen aller Prozesse aus einem Toolhelp32-Snapshot.

    Wirft OSError, wenn der Snapshot scheitert, und ausserhalb von Windows.
    """
    if sys.platform != "win32":
        raise OSError("Toolhelp32 gibt es nur unter Windows")
    import ctypes

    kernel32, entry_type = _toolhelp_api()
    handle = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if handle is None or handle == ctypes.c_void_p(-1).value:  # INVALID_HANDLE_VALUE
        raise ctypes.WinError(ctypes.get_last_error())
    names: list[str] = []
    try:
        entry = entry_type()
        entry.dwSize = ctypes.sizeof(entry_type)
        more = kernel32.Process32FirstW(handle, ctypes.byref(entry))
        while more:
            names.append(entry.szExeFile)
            more = kernel32.Process32NextW(handle, ctypes.byref(entry))
        error = ctypes.get_last_error()
        if error != _ERROR_NO_MORE_FILES:  # Abbruch mitten in der Liste
            raise ctypes.WinError(error)
    finally:
        kernel32.CloseHandle(handle)
    return names


def _toolhelp_api():
    """kernel32 mit typisierten Toolhelp32-Funktionen + PROCESSENTRY32W, einmal gebaut.

    Eigene WinDLL-Instanz: die argtypes hier beruehren andere Nutzer von
    ctypes.windll.kernel32 nicht. Ein doppelter Aufbau bei gleichzeitigem
    Erstaufruf aus zwei Threads ist harmlos (beide Ergebnisse sind gueltig).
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


def _tasklist_exe() -> str:
    """tasklist.exe aus System32 — nicht per Suchpfad (dort zuerst das
    Arbeitsverzeichnis), solange SystemRoot bekannt ist."""
    root = os.environ.get("SystemRoot") or os.environ.get("windir")
    if root:
        exe = os.path.join(root, "System32", "tasklist.exe")
        if os.path.isfile(exe):
            return exe
    return "tasklist"


def _run_tasklist() -> str:
    """Rohe Ausgabe von tasklist /FO CSV /NH (OEM-Codepage, ohne Fenster).

    Wirft OSError ausserhalb von Windows bzw. wenn tasklist fehlt, und
    subprocess.SubprocessError bei Timeout oder Exit-Code != 0.
    """
    if sys.platform != "win32":
        raise OSError("tasklist gibt es nur unter Windows")
    return subprocess.run(
        [_tasklist_exe(), "/FO", "CSV", "/NH"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=TASKLIST_TIMEOUT_S,
        encoding="oem",
        errors="replace",
        creationflags=_NO_WINDOW,
    ).stdout


def _tasklist_names(output: str) -> list[str]:
    """Die Abbildnamen (erste Spalte) aus der CSV-Ausgabe von tasklist /FO CSV /NH.

    Anfuehrungszeichen, verdoppelte "" und Kommas im Namen loest csv auf.
    Zeilen mit weniger als zwei Feldern (Leerzeilen, eine "INFO:"-Meldung)
    sind keine Prozesse und fallen weg.
    """
    return [row[0] for row in csv.reader(output.splitlines()) if len(row) >= 2 and row[0]]
