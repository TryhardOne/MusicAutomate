"""Serato-Prozess-Pruefung fuer Auto-Cue (core/serato_watch, 11/2026).

Aufbau der Tests:
* Namensregel und Rueckfall-Kette gegen injizierte Quellen (snapshot=/
  tasklist=) — kein echter Prozess, kein Serato.
* Der tasklist-Aufruf gegen ein gefaketes subprocess.run (Argumente:
  CREATE_NO_WINDOW, Timeout, OEM-Codepage), die Fehlerzweige des
  Toolhelp-Walks gegen eine Fake-kernel32.
* Echte Win32-Aufrufe nur rein lesend: ein Toolhelp-Snapshot und ein
  tasklist-Lauf. Sie setzen weder ein laufendes noch ein beendetes Serato
  voraus.
"""

import ast
import ctypes
import json
import os
import pathlib
import subprocess
import sys
import textwrap

import pytest

from musicautomate.core import serato_watch as sw

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
MODULE_PATH = PROJECT_ROOT / "musicautomate" / "core" / "serato_watch.py"
win32_only = pytest.mark.skipif(sys.platform != "win32", reason="Toolhelp32/tasklist gibt es nur unter Windows")

# tasklist /FO CSV /NH, wie es auf einem deutschen Windows aussieht (bereits
# aus der OEM-Codepage dekodiert): Umlaute, Tausenderpunkte, ein Komma und
# verdoppelte Anfuehrungszeichen im Namen.
TASKLIST_CSV = (
    '"System Idle Process","0","Services","0","8 K"\r\n'
    '"explorer.exe","4711","Console","1","210.344 K"\r\n'
    '"Serato DJ Pro.exe","9000","Console","1","1.234.567 K"\r\n'
    '"serato_library_ipc_lock_tool.exe","9001","Console","1","4.100 K"\r\n'
    '"notserato.exe","9002","Console","1","1.000 K"\r\n'
    '"Prüfgerät Größe.exe","9003","Console","1","2.000 K"\r\n'
    '"Serato ""Helper"", Ärger.exe","9004","Console","1","3.000 K"\r\n'
    "\r\n"
)


def _fail(exc):
    def source():
        raise exc
    return source


def _forbidden_tasklist():
    raise AssertionError("tasklist darf nur laufen, wenn der Snapshot scheitert")


# ---------------------------------------------------------------------------
# Namensregel
# ---------------------------------------------------------------------------

def test_prefix_filter_is_case_insensitive_and_anchored_at_the_start():
    names = [
        "System", "explorer.exe", "Serato DJ Pro.exe", "serato_library_ipc_lock_tool.exe",
        "notserato.exe", "SERATO Video.exe", "my-serato.exe", "Serato DJ Pro.exe",
    ]
    result = sw.serato_processes(snapshot=lambda: names, tasklist=_forbidden_tasklist)
    assert result == ["SERATO Video.exe", "Serato DJ Pro.exe", "serato_library_ipc_lock_tool.exe"]
    assert sw.is_running(result) is True


def test_no_serato_process_gives_an_empty_list_and_not_running():
    result = sw.serato_processes(snapshot=lambda: ["System", "explorer.exe", "notserato.exe"],
                                 tasklist=_forbidden_tasklist)
    assert result == []
    assert sw.is_running(result) is False


def test_is_running_treats_unknown_as_running():
    assert sw.is_running(None) is True
    assert sw.is_running([]) is False
    assert sw.is_running(["Serato DJ Pro.exe"]) is True


# ---------------------------------------------------------------------------
# Rueckfall-Kette
# ---------------------------------------------------------------------------

def test_toolhelp_oserror_falls_back_to_the_tasklist_parser():
    calls = []

    def tasklist():
        calls.append("tasklist")
        return TASKLIST_CSV

    result = sw.serato_processes(snapshot=_fail(OSError(5, "Zugriff verweigert")), tasklist=tasklist)
    assert calls == ["tasklist"]
    assert result == ['Serato "Helper", Ärger.exe', "Serato DJ Pro.exe", "serato_library_ipc_lock_tool.exe"]


@pytest.mark.parametrize("snapshot", [
    _fail(OSError("Snapshot gescheitert")),
    _fail(ctypes.ArgumentError("falscher Argumenttyp")),
    _fail(AttributeError("Funktion fehlt in kernel32")),
    lambda: [],       # leere Gesamtliste ist keine Antwort
    lambda: None,     # kaputte Quelle
    lambda: [None],   # kein Name
], ids=["oserror", "ctypes", "attribute", "empty", "none", "no-str"])
def test_any_snapshot_failure_uses_the_fallback(snapshot):
    assert sw.serato_processes(snapshot=snapshot, tasklist=lambda: TASKLIST_CSV) == [
        'Serato "Helper", Ärger.exe', "Serato DJ Pro.exe", "serato_library_ipc_lock_tool.exe"]


def test_a_working_snapshot_never_runs_tasklist():
    assert sw.serato_processes(snapshot=lambda: ["explorer.exe"], tasklist=_forbidden_tasklist) == []


@pytest.mark.parametrize("tasklist", [
    _fail(subprocess.TimeoutExpired(["tasklist"], 30)),
    _fail(subprocess.CalledProcessError(1, ["tasklist"])),
    _fail(FileNotFoundError("tasklist fehlt")),
    _fail(OSError("tasklist nur unter Windows")),
    lambda: "",
    lambda: "INFORMATION: Es werden keine Aufgaben mit den angegebenen Kriterien ausgeführt.\r\n",
], ids=["timeout", "exit-code", "missing", "oserror", "empty", "info-line"])
def test_both_sources_failing_gives_none_which_counts_as_running(tasklist):
    result = sw.serato_processes(snapshot=_fail(OSError("Snapshot gescheitert")), tasklist=tasklist)
    assert result is None
    assert sw.is_running(result) is True


def test_defaults_are_the_module_sources_looked_up_at_call_time(monkeypatch):
    seen = []
    monkeypatch.setattr(sw, "_toolhelp_names", _fail(OSError("kein Snapshot")))

    def fake_run_tasklist():
        seen.append("run")
        return TASKLIST_CSV

    monkeypatch.setattr(sw, "_run_tasklist", fake_run_tasklist)
    assert sw.serato_processes() == [
        'Serato "Helper", Ärger.exe', "Serato DJ Pro.exe", "serato_library_ipc_lock_tool.exe"]
    assert seen == ["run"]

    monkeypatch.setattr(sw, "_toolhelp_names", lambda: ["Serato DJ Pro.exe", "System"])
    assert sw.serato_processes() == ["Serato DJ Pro.exe"]
    assert seen == ["run"]


# ---------------------------------------------------------------------------
# tasklist: Parser und Aufruf
# ---------------------------------------------------------------------------

def test_tasklist_parser_handles_quotes_umlauts_commas_and_blank_lines():
    assert sw._tasklist_names(TASKLIST_CSV) == [
        "System Idle Process", "explorer.exe", "Serato DJ Pro.exe",
        "serato_library_ipc_lock_tool.exe", "notserato.exe", "Prüfgerät Größe.exe",
        'Serato "Helper", Ärger.exe',
    ]


def test_tasklist_parser_skips_info_lines_and_empty_names():
    output = 'INFO: No tasks are running which match the specified criteria.\n"","1","Console","1","1 K"\n'
    assert sw._tasklist_names(output) == []
    assert sw._tasklist_names("") == []


@win32_only
def test_run_tasklist_uses_no_window_timeout_and_the_oem_codepage(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout=TASKLIST_CSV, stderr="")

    monkeypatch.setattr(sw.subprocess, "run", fake_run)
    assert sw._run_tasklist() == TASKLIST_CSV
    [(argv, kwargs)] = calls
    assert os.path.basename(argv[0]).lower() in ("tasklist", "tasklist.exe")
    assert argv[1:] == ["/FO", "CSV", "/NH"]
    assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
    assert kwargs["timeout"] == sw.TASKLIST_TIMEOUT_S == 30
    assert kwargs["check"] is True
    assert kwargs["capture_output"] is True
    assert kwargs["encoding"] == "oem"
    assert kwargs["errors"] == "replace"
    assert kwargs["stdin"] is subprocess.DEVNULL


@win32_only
def test_tasklist_comes_from_system32_not_the_search_path(monkeypatch, tmp_path):
    system32 = tmp_path / "System32"
    system32.mkdir()
    (system32 / "tasklist.exe").write_bytes(b"")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    assert sw._tasklist_exe() == str(system32 / "tasklist.exe")

    monkeypatch.setenv("SystemRoot", str(tmp_path / "gibt-es-nicht"))
    monkeypatch.delenv("windir", raising=False)
    assert sw._tasklist_exe() == "tasklist"


# ---------------------------------------------------------------------------
# Toolhelp-Walk: Fehlerzweige gegen eine Fake-kernel32
# ---------------------------------------------------------------------------

class _FakeKernel32:
    """Spielt CreateToolhelp32Snapshot/Process32FirstW/NextW/CloseHandle nach."""

    def __init__(self, handle, names, final_error):
        self.handle = handle
        self.names = list(names)
        self.final_error = final_error
        self.error = 0
        self.closed = []
        self._pos = 0

    def CreateToolhelp32Snapshot(self, flags, pid):
        assert flags == sw._TH32CS_SNAPPROCESS and pid == 0
        self.error = 5 if self.handle in (None, ctypes.c_void_p(-1).value) else 0
        return self.handle

    def _next(self, entry_ref):
        if self._pos >= len(self.names):
            self.error = self.final_error
            return 0
        entry = entry_ref._obj
        assert entry.dwSize == ctypes.sizeof(type(entry))
        entry.szExeFile = self.names[self._pos]
        self._pos += 1
        return 1

    def Process32FirstW(self, handle, entry_ref):
        assert handle == self.handle
        return self._next(entry_ref)

    def Process32NextW(self, handle, entry_ref):
        assert handle == self.handle
        return self._next(entry_ref)

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


@pytest.fixture
def fake_kernel32(monkeypatch):
    def install(handle=0x1234, names=("System", "Serato DJ Pro.exe"), final_error=sw._ERROR_NO_MORE_FILES):
        _, entry_type = sw._toolhelp_api()  # echte Struktur, nur kernel32 ist gefaked
        fake = _FakeKernel32(handle, names, final_error)
        monkeypatch.setattr(sw, "_api", (fake, entry_type))
        monkeypatch.setattr(ctypes, "get_last_error", lambda: fake.error)
        return fake
    return install


@win32_only
def test_toolhelp_walk_returns_every_name_and_closes_the_handle(fake_kernel32):
    fake = fake_kernel32(names=("System", "Serato DJ Pro.exe", "Prüfgerät.exe"))
    assert sw._toolhelp_names() == ["System", "Serato DJ Pro.exe", "Prüfgerät.exe"]
    assert fake.closed == [0x1234]


@win32_only
@pytest.mark.parametrize("handle", [None, ctypes.c_void_p(-1).value], ids=["null", "invalid-handle-value"])
def test_toolhelp_invalid_snapshot_raises_oserror(fake_kernel32, handle):
    fake = fake_kernel32(handle=handle)
    with pytest.raises(OSError):
        sw._toolhelp_names()
    assert fake.closed == []


@win32_only
def test_toolhelp_walk_aborted_mid_list_raises_and_still_closes(fake_kernel32):
    fake = fake_kernel32(final_error=31)  # ERROR_GEN_FAILURE statt ERROR_NO_MORE_FILES
    with pytest.raises(OSError):
        sw._toolhelp_names()
    assert fake.closed == [0x1234]


@win32_only
def test_toolhelp_failure_through_the_default_path_falls_back(fake_kernel32):
    fake_kernel32(handle=None)
    assert sw.serato_processes(tasklist=lambda: TASKLIST_CSV) == [
        'Serato "Helper", Ärger.exe', "Serato DJ Pro.exe", "serato_library_ipc_lock_tool.exe"]


@pytest.mark.skipif(sys.platform == "win32", reason="nur ausserhalb von Windows")
def test_outside_windows_both_sources_are_unavailable():
    with pytest.raises(OSError):
        sw._toolhelp_names()
    with pytest.raises(OSError):
        sw._run_tasklist()
    assert sw.serato_processes() is None


# ---------------------------------------------------------------------------
# Echte, rein lesende Win32-Aufrufe (Serato darf laufen oder nicht)
# ---------------------------------------------------------------------------

@win32_only
def test_real_toolhelp_snapshot_lists_processes_including_this_one():
    names = sw._toolhelp_names()
    assert names and all(isinstance(name, str) and name for name in names)
    assert os.path.basename(sys.executable).lower() in {name.lower() for name in names}


@win32_only
def test_real_tasklist_listing_parses_to_a_non_empty_list():
    names = sw._tasklist_names(sw._run_tasklist())
    assert names and all(isinstance(name, str) and name for name in names)


@win32_only
def test_real_check_gives_a_list_of_serato_names():
    result = sw.serato_processes()
    assert isinstance(result, list)
    assert all(name.lower().startswith("serato") for name in result)


# ---------------------------------------------------------------------------
# Leichtgewicht und rein lesend
# ---------------------------------------------------------------------------

def test_module_never_starts_or_stops_anything_but_tasklist():
    source = MODULE_PATH.read_text(encoding="utf-8")
    for forbidden in ("taskkill", "TerminateProcess", "OpenProcess", "Popen", "startfile",
                      "os.kill", "os.system", "ShellExecute", "check_output", "check_call"):
        assert forbidden not in source, forbidden
    tree = ast.parse(source)
    runs = [node for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("run", "call")]
    assert len(runs) == 1
    first_argument = runs[0].args[0]
    assert isinstance(first_argument, ast.List)
    assert [ast.literal_eval(element) for element in first_argument.elts[1:]] == ["/FO", "CSV", "/NH"]


def test_import_pulls_no_qt_and_no_third_party_package():
    """Frischer Interpreter mit -I (ohne User-Site/PYTHONPATH): nur die
    Standardbibliothek ist erreichbar, und der Import zieht weder Qt noch
    schwere Stdlib-Pakete nach."""
    script = textwrap.dedent(f"""
        import json, sys
        sys.path.insert(0, {str(PROJECT_ROOT)!r})
        before = set(sys.modules)
        import musicautomate.core.serato_watch
        new = sorted(set(sys.modules) - before)
        foreign = sorted({{n.split(".")[0] for n in new}}
                         - set(sys.stdlib_module_names) - {{"musicautomate"}})
        heavy = sorted(n for n in new if n.split(".")[0] in
                       ("asyncio", "concurrent", "http", "socketserver", "multiprocessing",
                        "sqlite3", "unittest"))
        print(json.dumps({{"foreign": foreign, "heavy": heavy,
                          "ma": sorted(n for n in new if n.startswith("musicautomate"))}}))
    """)
    proc = subprocess.run([sys.executable, "-I", "-c", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60, cwd=str(PROJECT_ROOT))
    assert proc.returncode == 0, proc.stderr[-3000:]
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["foreign"] == []
    assert result["heavy"] == []
    assert result["ma"] == ["musicautomate", "musicautomate.core", "musicautomate.core.serato_watch"]
