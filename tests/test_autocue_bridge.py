"""Auto-Cue-Bruecke (core/autocue_bridge, 11/2026) gegen den Vertrag "autocue-ma/1".

Aufbau der Tests:
* Rechner, Interpreter, Vorpruefung, Umgebung, Befehl und Dateiliste — rein
  in Python, kein Prozess.
* run() und die Befehle gegen ein gefaketes Popen (FakePopen): Dokument vor
  Exit-Code, Schema-Pruefung, fehlendes Dokument bei Exit 2 = "nicht
  verfuegbar", Fortschritts-Ereignisse, Abbruch ueber die Stoppdatei mit
  gepatchtem kill_tree, Zeitlimit, Aufraeumen der Arbeitsdateien.
* Integration mit einem ECHTEN Interpreter und dem Fake-autocue
  (tests/fake_autocue): -P, Umgebung, UTF-8, Stoppdatei, Kill nach der
  Gnadenfrist, Ablauf schreiben -> status -> zurueck. Kein Test startet das
  echte autocue, beruehrt den Altordner (LEGACY_AUTOCUE_DIR), %LOCALAPPDATA%,
  die Musik-Library oder Serato: alle Pfade liegen in tmp_path.
* Besitzerdatei: Leser nach der gemeinsamen Fallsammlung, welche Datei gilt,
  spaetes Eintreffen, kein Besitzer-Wert im Code, kein echter Benutzerordner
  in verfolgten Dateien, beide Programme lesen dieselbe Datei.
"""

import ast
import json
import ntpath
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from datetime import datetime
from itertools import count
from pathlib import Path, PureWindowsPath

import pytest

from musicautomate.core import artist_activity
from musicautomate.core import autocue_bridge as bridge
from tests import conftest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
win32_only = pytest.mark.skipif(sys.platform != "win32", reason="taskkill/Prozess-Flags gibt es nur unter Windows")
FORBIDDEN = ("--trotz-serato", "--ersetzen", "--force", "--erneut", "--json")
_PIDS = count(40000)


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

def make_doc(reason="ok", exit_code=0, command="status", **fields):
    doc = {"schema": bridge.SCHEMA, "format": f"autocue-{command}/1", "reason": reason,
           "exit": exit_code, "time": "2026-11-22T10:15:00+00:00", "host": "STUDIOPC",
           "state_dir": "", "model": {"available": True, "version": "werk-20261116",
                                      "created": "2026-11-16T02:00:00", "warning": None},
           "serato": {"running": False, "processes": []}, "files": []}
    doc.update(fields)
    return doc


def _opt(cmd, name):
    return cmd[cmd.index(name) + 1] if name in cmd else None


class _FakeStream:
    def __init__(self, proc):
        self._proc = proc

    def readline(self):
        proc = self._proc
        if proc.lines:
            return proc.lines.pop(0) + "\n"
        if proc.forever or proc.exit_on_stop:
            proc.done.wait()
        proc.eof.set()
        return ""

    def close(self):
        pass


class FakeProc:
    """Ersatz fuer einen autocue-Prozess: spielt Zeilen ab und schreibt beim
    Ende das Dokument in die --ergebnis-Datei (wie autocue).

    forever: endet nie von selbst (nur kill). exit_on_stop: endet mit dem
    stop_document, sobald die Stoppdatei existiert."""

    def __init__(self, cmd, kwargs, *, lines=(), returncode=0, document="default",
                 forever=False, exit_on_stop=False, stop_document=None, leftover_tmp=False):
        self.cmd = list(cmd)
        self.kwargs = kwargs
        self.pid = next(_PIDS)
        self.returncode = None
        self.lines = list(lines)
        self.final_rc = returncode
        self.document = make_doc() if document == "default" else document
        self.forever = forever
        self.exit_on_stop = exit_on_stop
        self.stop_document = stop_document
        self.leftover_tmp = leftover_tmp
        self.done = threading.Event()
        self.eof = threading.Event()
        self.killed = False
        self.ergebnis = Path(_opt(self.cmd, "--ergebnis"))
        stop = _opt(self.cmd, "--stopdatei")
        self.stop = Path(stop) if stop else None
        listing = _opt(self.cmd, "--dateiliste")
        self.dateiliste_text = Path(listing).read_text(encoding="utf-8") if listing else None
        self.stdout = _FakeStream(self)

    def _finish(self, document, rc):
        if document is not None:
            text = document if isinstance(document, str) else json.dumps(document, ensure_ascii=False)
            self.ergebnis.write_text(text, encoding="utf-8")
        if self.leftover_tmp:
            (self.ergebnis.parent / f".{self.ergebnis.name}.k3x9.tmp").write_text("{", encoding="utf-8")
        self.returncode = rc
        self.done.set()

    def poll(self):
        if self.returncode is None:
            if self.exit_on_stop and self.stop is not None and self.stop.exists():
                self._finish(self.stop_document, 1)
            elif not self.forever and not self.exit_on_stop and self.eof.is_set():
                self._finish(self.document, self.final_rc)
        return self.returncode

    def wait(self, timeout=None):
        if not self.done.wait(timeout):
            raise subprocess.TimeoutExpired(self.cmd, timeout)
        return self.returncode

    def kill(self):
        self.killed = True
        if self.returncode is None:
            self.returncode = 1
            self.done.set()


class FakePopen:
    def __init__(self, **behaviour):
        self.behaviour = behaviour
        self.procs = []

    def __call__(self, cmd, **kwargs):
        proc = FakeProc(cmd, kwargs, **self.behaviour)
        self.procs.append(proc)
        return proc

    @property
    def proc(self):
        return self.procs[-1]


def _no_popen(*args, **kwargs):
    raise AssertionError("hier darf kein Prozess starten")


@pytest.fixture(autouse=True)
def _host_is_studiopc(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")


@pytest.fixture
def autocue_dir(tmp_path):
    folder = tmp_path / "autocue_tool"
    (folder / "autocue").mkdir(parents=True)
    (folder / "autocue" / "__main__.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    return folder


@pytest.fixture
def cfg(autocue_dir):
    return {"autocue_enabled": True, "autocue_dir": str(autocue_dir)}


@pytest.fixture
def work_dir(tmp_path):
    return tmp_path / "work"


@pytest.fixture
def kills(monkeypatch):
    """kill_tree ersetzt: merkt sich Zeitpunkt und ob die Stoppdatei schon da war."""
    calls = []

    def fake_kill_tree(proc, timeout_s=bridge.KILL_TIMEOUT_S):
        stop = getattr(proc, "stop", None)
        calls.append({"proc": proc, "at": time.monotonic(),
                      "stop_existed": stop.exists() if stop is not None else None})
        proc.kill()

    monkeypatch.setattr(bridge, "kill_tree", fake_kill_tree)
    return calls


# ---------------------------------------------------------------------------
# Rechner + Interpreter
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["STUDIOPC", "studiopc", "Studio-PC.local", "Büro PC", "x"])
def test_current_host_follows_computername_like_artist_activity(monkeypatch, name):
    monkeypatch.setenv("COMPUTERNAME", name)
    assert bridge.current_host() == artist_activity._host_id()


def test_only_studiopc_is_the_autocue_host(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "studiopc")
    assert bridge.current_host() == "STUDIOPC"
    assert bridge.is_autocue_host()
    monkeypatch.setenv("COMPUTERNAME", "STUDIOLAPTOP")
    assert not bridge.is_autocue_host()
    assert bridge.is_autocue_host("STUDIOPC")
    assert not bridge.is_autocue_host("")


# ---------------------------------------------------------------------------
# Besitzerdatei (20.12.2026): die Werte des Besitzers stehen nicht im Code
# ---------------------------------------------------------------------------

OWNER_NAMES = ("AUTOCUE_HOST", "LEGACY_AUTOCUE_DIR", "ALLOWED_MACHINES", "LEGACY_ROOT", "DEFAULT_LIBRARY_ROOT",
               "OWNER_EXCLUDED_FOLDERS")
OWNER_CASES = json.loads((PROJECT_ROOT / "autocue" / "tests" / "owner_file_cases.json").read_text(encoding="utf-8"))
TEMPLATE = PROJECT_ROOT / "besitzer.beispiel.json"
# Benutzernamen, die in Pfaden C:\Users\<name> im verfolgten Stand vorkommen duerfen (neutral).
NEUTRAL_USERS = {"studio", "owner", "test", "x", "<name>"}
_USER_FOLDER = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+([^\\/\s\"'<>`]+)", re.IGNORECASE)
_TEXT_SUFFIXES = {".py", ".pyw", ".md", ".json", ".txt", ".cmd", ".bat", ".ps1", ".toml", ".ini", ".cfg",
                  ".yml", ".yaml", ".html", ".qss", ".csv"}


def _write_owner_case(case: dict, folder: Path) -> Path:
    """Die Datei eines Falls aus autocue/tests/owner_file_cases.json (wie
    autocue/tests/test_owner_file.write_case)."""
    path = folder / "besitzer.json"
    base = json.loads(json.dumps(OWNER_CASES["base"]))
    special = case.get("special")
    if special == "fehlt":
        return path
    if special == "ordner":
        path.mkdir()
        return path
    if special == "gross":
        base["_fuellung"] = "x" * (bridge.OWNER_MAX_BYTES + 1)
    if "raw" in case:
        path.write_text(case["raw"], encoding="utf-8")
        return path
    for key in case.get("drop", ()):
        del base[key]
    base.update(case.get("set", {}))
    text = json.dumps(base, ensure_ascii=False, indent=1)
    if "duplicate" in case:
        key = case["duplicate"]
        text = text[: text.rindex("}")] + f', {json.dumps(key)}: {json.dumps(base[key])}}}'
    data = text.encode("utf-8")
    if special == "bom":
        data = b"\xef\xbb\xbf" + data
    elif special == "kein_utf8":
        data = data.replace(b"neutrale", b"neutr\xe4le")
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("case", OWNER_CASES["cases"], ids=[c["name"] for c in OWNER_CASES["cases"]])
def test_the_owner_file_reader_follows_the_shared_cases(case, tmp_path):
    """Dieselbe Fallsammlung prueft autocue (autocue/tests/test_owner_file.py):
    beide Leser kommen zum selben Ergebnis."""
    found = bridge.read_owner_values(_write_owner_case(case, tmp_path))
    assert found.state == case["state"], found.problem
    if found.state == bridge.OWNER_DA:
        assert found.problem is None and found.host and found.legacy_dir
    else:  # nie Teilwerte
        assert (found.host, found.legacy_dir) == (None, None)
        assert (found.problem is None) == (found.state == bridge.OWNER_FEHLT)


def test_the_suite_reads_the_neutral_owner_file():
    assert bridge.OWNER_STATE == bridge.OWNER_DA and bridge.OWNER_PROBLEM is None
    assert bridge.AUTOCUE_HOST == conftest.OWNER_HOST
    assert bridge.LEGACY_AUTOCUE_DIR == conftest.TEST_OWNER["LEGACY_AUTOCUE_DIR"]


def test_which_owner_file_counts(tmp_path):
    given = str(tmp_path / "x.json")
    for test in (True, False):
        assert bridge.owner_file_path({bridge.OWNER_FILE_ENV: "off"}, test=test) is None
        assert bridge.owner_file_path({bridge.OWNER_FILE_ENV: " Off "}, test=test) is None
    assert bridge.owner_file_path({}, test=True) is None  # Testmodus ohne Variable: keine, nie die echte
    assert bridge.owner_file_path({bridge.OWNER_FILE_ENV: given}, test=True) == given
    assert bridge.owner_file_path({}, test=False) == bridge.OWNER_FILE
    assert bridge.owner_file_path({bridge.OWNER_FILE_ENV: given}, test=False) == bridge.OWNER_FILE
    assert bridge.OWNER_FILE == os.path.join(os.path.dirname(bridge.BUNDLED_DIR), "besitzer.lokal.json")


def test_without_an_owner_file_no_computer_is_the_autocue_host(owner_missing, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    for host in (None, "HOST", "", "STUDIOPC"):
        assert not bridge.is_autocue_host(host)


def test_a_late_owner_file_counts_without_a_restart(owner_missing, monkeypatch, tmp_path):
    """Fehlte die Datei beim Start (Sync-Ordner noch nicht fertig), gilt sie,
    sobald sie da ist — hoechstens alle OWNER_RETRY_S neu gelesen."""
    path = tmp_path / "besitzer.json"
    monkeypatch.setattr(bridge, "_OWNER_PATH", str(path))
    monkeypatch.setattr(bridge, "_owner_checked_at", -1e9)
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    assert not bridge.is_autocue_host() and bridge.OWNER_STATE == bridge.OWNER_FEHLT
    path.write_text("{kaputt", encoding="utf-8")
    assert bridge.refresh_owner() == bridge.OWNER_FEHLT  # innerhalb von OWNER_RETRY_S nicht neu gelesen
    assert bridge.refresh_owner(force=True) == bridge.OWNER_KAPUTT and bridge.OWNER_PROBLEM
    assert bridge.AUTOCUE_HOST is None
    _write_owner_case({"name": "gueltig"}, tmp_path)
    monkeypatch.setattr(bridge, "_owner_checked_at", -1e9)
    assert bridge.is_autocue_host()
    assert (bridge.OWNER_STATE, bridge.OWNER_PROBLEM) == (bridge.OWNER_DA, None)
    assert bridge.LEGACY_AUTOCUE_DIR == OWNER_CASES["base"]["LEGACY_AUTOCUE_DIR"]
    path.unlink()  # eine einmal gueltige Datei bleibt fuer die Sitzung
    assert bridge.refresh_owner(force=True) == bridge.OWNER_DA and bridge.is_autocue_host()


def _module_assignments(path: Path) -> dict:
    found: dict = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            if isinstance(target, ast.Name) and node.value is not None:
                found.setdefault(target.id, []).append(node)
    return found


def test_no_owner_value_is_written_in_the_code():
    """Ersatz fuer den frueheren Vergleich der echten Werte: keiner der
    Besitzer-Namen bekommt im Code einen Text (Literal oder Path("...")) —
    die Werte kommen nur aus der Besitzerdatei (OWNER_EXCLUDED_FOLDERS setzt
    paths.py, library.py uebernimmt es nur)."""
    files = (PROJECT_ROOT / "musicautomate" / "core" / "autocue_bridge.py",
             PROJECT_ROOT / "autocue" / "autocue" / "paths.py",
             PROJECT_ROOT / "autocue" / "autocue" / "library.py")
    seen = set()
    for path in files:
        for name, nodes in _module_assignments(path).items():
            if name not in OWNER_NAMES:
                continue
            seen.add(name)
            for node in nodes:
                texts = [n for n in ast.walk(node.value) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
                assert not texts, f"{path.name}:{node.lineno} schreibt einen Besitzer-Wert in den Code"
    assert seen == set(OWNER_NAMES)


def _gitignore_rules(root: Path) -> list[tuple[bool, bool, bool, str]]:
    """(negiert, nur Ordner, verankert, Muster) je Zeile der .gitignore."""
    rules = []
    for line in (root / ".gitignore").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        line = line[1:] if negate else line
        only_dir = line.endswith("/")
        line = line.rstrip("/")
        anchored = "/" in line
        rules.append((negate, only_dir, anchored, line.lstrip("/")))
    return rules


def _ignored(rel: str, is_dir: bool, rules) -> bool:
    from fnmatch import fnmatchcase
    ignored = False
    parts = rel.split("/")
    for negate, only_dir, anchored, pattern in rules:
        if only_dir and not is_dir:
            continue
        if anchored:
            pat = pattern.split("/")
            hit = len(pat) == len(parts) and all(fnmatchcase(p, q) for p, q in zip(parts, pat))
        else:
            hit = fnmatchcase(parts[-1], pattern)
        if hit:
            ignored = not negate
    return ignored


def _tracked(root: Path) -> tuple[list[Path], list[str]]:
    """(verfolgte Dateien, verfolgte Besitzerdateien): git ls-files, wenn es
    .git gibt; sonst ein Gang durch den Ordner nach den Regeln der .gitignore
    (ohne .git). Eine Besitzerdatei oder Konfliktkopie (besitzer.lokal*, auch
    in Unterordnern) steht nie in der ersten Liste und wird nie geoeffnet; ist
    sie verfolgt (git) bzw. nicht von der .gitignore erfasst (Gang), steht ihr
    relativer Pfad in der zweiten."""
    if (root / ".git").exists():
        done = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, timeout=60)
        if done.returncode == 0:
            names = [n for n in done.stdout.decode("utf-8", "replace").split("\0") if n]
            owner = sorted(n for n in names if Path(n).name.startswith("besitzer.lokal"))
            return [root / n for n in names if not Path(n).name.startswith("besitzer.lokal")], owner
    rules = _gitignore_rules(root)
    found, owner = [], []
    for folder, dirs, files in os.walk(root):
        rel_folder = Path(folder).relative_to(root).as_posix()
        prefix = "" if rel_folder == "." else rel_folder + "/"
        dirs[:] = [d for d in dirs if d != ".git" and not _ignored(prefix + d, True, rules)]
        for name in files:
            if _ignored(prefix + name, False, rules):
                continue
            if name.startswith("besitzer.lokal"):
                owner.append(prefix + name)
                continue
            found.append(Path(folder) / name)
    return found, sorted(owner)


def tracked_files(root: Path = PROJECT_ROOT) -> list[Path]:
    """Die verfolgten Dateien des Repos (_tracked), ohne Besitzerdateien."""
    return _tracked(root)[0]


def tracked_owner_files(root: Path = PROJECT_ROOT) -> list[str]:
    """Relative Pfade verfolgter Besitzerdateien (besitzer.lokal*, auch in
    Unterordnern und Konfliktkopien) — muss leer sein. Nur Namen, nie Inhalt."""
    return _tracked(root)[1]


def test_the_gitignore_walk_skips_what_git_skips(tmp_path):
    (tmp_path / ".gitignore").write_text("__pycache__/\n*.pyc\n/config.json\n/besitzer.lokal*\ntmp/\n"
                                         "/docs/*/*geheim*\n!wichtig.pyc\n", encoding="utf-8")
    for rel in ("a.py", "config.json", "sub/config.json", "besitzer.lokal.json", "besitzer.lokal-PC.json",
                "x.pyc", "wichtig.pyc", "__pycache__/y.py", "tmp/z.md", "docs/a/ein_geheim.md", "docs/a/b.md"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x", encoding="utf-8")
    found = sorted(p.relative_to(tmp_path).as_posix() for p in tracked_files(tmp_path))
    assert found == [".gitignore", "a.py", "docs/a/b.md", "sub/config.json", "wichtig.pyc"]


def _owner_file_tree(root: Path, gitignore: str) -> None:
    (root / ".gitignore").write_text(gitignore, encoding="utf-8")
    for rel in ("a.py", "besitzer.lokal.json", "besitzer.lokal-PC.json", "sub/besitzer.lokal-PC.json",
                "sub/tief/besitzer.lokal.json"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(b"\xff kein Text")  # wuerde beim Lesen auffallen; gelesen wird nur der Name


def test_an_untracked_owner_file_in_a_subfolder_is_reported_by_name(tmp_path):
    """Gang ohne .git: eine Besitzerdatei, die die .gitignore nicht erfasst,
    wird gemeldet (relativer Pfad) statt still uebersprungen."""
    _owner_file_tree(tmp_path, "__pycache__/\n")
    assert tracked_owner_files(tmp_path) == ["besitzer.lokal-PC.json", "besitzer.lokal.json",
                                             "sub/besitzer.lokal-PC.json", "sub/tief/besitzer.lokal.json"]
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tracked_files(tmp_path)) == [".gitignore", "a.py"]
    _owner_file_tree(tmp_path, "/besitzer.lokal*\n")  # nur der Repo-Ordner: Unterordner bleiben gemeldet
    assert tracked_owner_files(tmp_path) == ["sub/besitzer.lokal-PC.json", "sub/tief/besitzer.lokal.json"]
    _owner_file_tree(tmp_path, "/besitzer.lokal*\nbesitzer.lokal*\n")
    assert tracked_owner_files(tmp_path) == []


def test_a_tracked_owner_file_is_reported_by_name_with_git(tmp_path):
    """Mit .git zaehlt git ls-files: eine (trotz .gitignore, mit -f)
    verfolgte Besitzerdatei in einem Unterordner wird gemeldet."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("git fehlt")
    _owner_file_tree(tmp_path, "/besitzer.lokal*\nbesitzer.lokal*\n")
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    for args in (["init", "-q"], ["add", "a.py", ".gitignore"], ["add", "-f", "sub/besitzer.lokal-PC.json"]):
        done = subprocess.run([git, *args], cwd=tmp_path, env=env, capture_output=True, timeout=60)
        assert done.returncode == 0, done.stderr
    assert tracked_owner_files(tmp_path) == ["sub/besitzer.lokal-PC.json"]
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tracked_files(tmp_path)) == [".gitignore", "a.py"]


def test_no_owner_file_is_tracked():
    """Keine Besitzerdatei (besitzer.lokal*, auch Konfliktkopie, auch im
    Unterordner) ist verfolgt. Die Meldung nennt nur den relativen Pfad."""
    owner_files = tracked_owner_files()
    assert owner_files == [], "verfolgte Besitzerdatei: " + ", ".join(owner_files)


def test_no_user_folder_of_a_real_person_in_the_tracked_files():
    """Kein Pfad C:\\Users\\<name> im verfolgten Stand nennt einen echten
    Benutzer (nur NEUTRAL_USERS). Gelesen werden nur verfolgte Dateien; die
    Meldung nennt nur Datei:Zeile, nie den gefundenen Namen. Eine verfolgte
    Besitzerdatei wird nicht gelesen, aber mit ihrem Namen gemeldet."""
    problems = [f"{name}:0 (Besitzerdatei verfolgt)" for name in tracked_owner_files()]
    for path in tracked_files():
        if path.suffix.lower() not in _TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if any(m.group(1).lower() not in NEUTRAL_USERS for m in _USER_FOLDER.finditer(line)):
                problems.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}:{number}")
    assert problems == [], "Benutzerordner ausserhalb von NEUTRAL_USERS in: " + ", ".join(problems)


def test_both_programs_read_the_same_file_and_agree(tmp_path):
    """Bruecke und mitgeliefertes autocue suchen dieselbe Besitzerdatei (Pfad
    nach resolve() auf beiden Seiten verglichen, die Datei selbst wird nicht
    gelesen), und die Vorlage besitzer.beispiel.json ist fuer beide gueltig
    und ergibt die neutralen Werte der Suite."""
    code = ("import json; from autocue import paths; "
            "o = paths.read_owner(paths.PROJECT_ROOT.parent / 'besitzer.beispiel.json'); "
            "print(json.dumps([str(paths.owner_file({}, test=False)), o.state, list(o.allowed_machines), "
            "str(o.legacy_root), str(o.default_library_root)]))")
    env = dict(os.environ, PYTHONPATH=str(PROJECT_ROOT / "autocue"), PYTHONDONTWRITEBYTECODE="1",
               AUTOCUE_OWNER_FILE="off")
    done = subprocess.run([sys.executable, "-P", "-B", "-c", code], cwd=str(tmp_path), env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    autocue_file, state, machines, legacy_root, library_root = json.loads(done.stdout.strip().splitlines()[-1])
    assert Path(autocue_file).resolve() == Path(bridge.OWNER_FILE).resolve()
    assert state == "da" and machines == conftest.TEST_OWNER["ALLOWED_MACHINES"]
    assert PureWindowsPath(legacy_root) == PureWindowsPath(conftest.TEST_OWNER["LEGACY_ROOT"])
    assert PureWindowsPath(library_root) == PureWindowsPath(conftest.TEST_OWNER["DEFAULT_LIBRARY_ROOT"])
    template = bridge.read_owner_values(TEMPLATE)
    assert template.state == bridge.OWNER_DA, template.problem
    assert (template.host, template.legacy_dir) == (conftest.TEST_OWNER["AUTOCUE_HOST"],
                                                     conftest.TEST_OWNER["LEGACY_AUTOCUE_DIR"])
    assert json.loads(TEMPLATE.read_text(encoding="utf-8")) | {"_hinweis": ""} == conftest.TEST_OWNER | {"_hinweis": ""}
    ignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/besitzer.lokal*" in ignore  # auch Konfliktkopien eines Sync-Dienstes
    assert "besitzer.lokal*" in ignore  # und in jedem Unterordner


_DROPS_PYTEST = re.compile(r"""delenv\(\s*["']PYTEST_|pop\(\s*["']PYTEST_|startswith\([^)]*["']PYTEST_|"""
                           r"""del\s+[\w.]+\[\s*["']PYTEST_""")
_STARTS_CHILD = re.compile(r"\bsubprocess\b|\bPopen\b|\b_child\(")


def test_every_test_that_leaves_test_mode_for_a_subprocess_sets_the_owner_file():
    """Ein Kindprozess ohne PYTEST_CURRENT_TEST ist nicht im Testmodus und
    laese die echte Besitzerdatei: jede Testdatei (beider Suiten) und jede
    Funktion, die PYTEST_* entfernt und einen Prozess startet, nennt
    AUTOCUE_OWNER_FILE."""
    problems = []
    for folder in (PROJECT_ROOT / "tests", PROJECT_ROOT / "autocue" / "tests"):
        for path in sorted(folder.glob("*.py")):
            if path.resolve() == Path(__file__).resolve() or path.name == "test_owner_file.py":
                continue
            text = path.read_text(encoding="utf-8")
            if not (_DROPS_PYTEST.search(text) and _STARTS_CHILD.search(text)):
                continue
            if bridge.OWNER_FILE_ENV not in text:
                problems.append(path.name)
            for node in ast.walk(ast.parse(text)):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    body = ast.get_source_segment(text, node) or ""
                    if (_DROPS_PYTEST.search(body) and _STARTS_CHILD.search(body)
                            and bridge.OWNER_FILE_ENV not in body):
                        problems.append(f"{path.name}:{node.lineno}")
    assert problems == []


def test_empty_computername_falls_back_to_hostname_and_is_not_the_host(monkeypatch):
    import socket
    monkeypatch.setenv("COMPUTERNAME", "")
    monkeypatch.setattr(socket, "gethostname", lambda: "")
    assert bridge.current_host() == artist_activity._host_id() == "HOST"
    assert not bridge.is_autocue_host()


def test_child_python_maps_pythonw_to_python(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert bridge.child_python(str(tmp_path / "pythonw.exe")) == str(tmp_path / "python.exe")
    assert bridge.child_python(str(tmp_path / "python.exe")) == str(tmp_path / "python.exe")


def test_child_python_keeps_pythonw_without_a_console_python(tmp_path):
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert bridge.child_python(str(tmp_path / "pythonw.exe")) == str(tmp_path / "pythonw.exe")


def test_child_python_is_none_when_nothing_exists(tmp_path, monkeypatch):
    assert bridge.child_python(str(tmp_path / "pythonw.exe")) is None
    assert bridge.child_python("") is None
    monkeypatch.setattr(sys, "executable", "")
    assert bridge.child_python() is None


def test_child_python_defaults_to_sys_executable_and_ignores_config_python_path(tmp_path, monkeypatch, cfg):
    stale = tmp_path / "WindowsApps" / "python.EXE"
    stale.parent.mkdir()
    stale.write_bytes(b"")
    exe_dir = tmp_path / "py313"
    exe_dir.mkdir()
    (exe_dir / "python.exe").write_bytes(b"")
    (exe_dir / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(exe_dir / "pythonw.exe"))
    cfg["python_path"] = str(stale)
    assert bridge.child_python() == str(exe_dir / "python.exe")
    assert bridge.preflight(cfg).python == str(exe_dir / "python.exe")


# ---------------------------------------------------------------------------
# Vorpruefung
# ---------------------------------------------------------------------------

def test_preflight_ok(cfg, autocue_dir):
    pre = bridge.preflight(cfg)
    assert pre == bridge.Preflight(True, "ok", str(autocue_dir), bridge.child_python())


def test_preflight_disabled_comes_first(cfg, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "STUDIOLAPTOP")
    cfg["autocue_enabled"] = False
    assert bridge.preflight(cfg).reason == "deaktiviert"
    assert bridge.preflight({}).reason == "deaktiviert"
    assert bridge.preflight(None).reason == "deaktiviert"


def test_preflight_ignores_the_computer(cfg, monkeypatch):
    """Seit 04.12.2026 keine Rechnersperre mehr: ob ein
    Rechner schreiben darf, sagt autocue selbst (setup bzw. Exit 7)."""
    monkeypatch.setenv("COMPUTERNAME", "STUDIOLAPTOP")
    pre = bridge.preflight(cfg)
    assert (pre.ok, pre.reason) == (True, "ok")


def test_preflight_missing_folder_or_main(cfg, tmp_path, autocue_dir, monkeypatch):
    cfg["autocue_dir"] = str(tmp_path / "gibtsnicht")
    assert bridge.preflight(cfg).reason == "ordner_fehlt"
    # "" = das mitgelieferte autocue; hier fehlt es (tmp-Ordner).
    monkeypatch.setattr(bridge, "BUNDLED_DIR", str(tmp_path / "mitgeliefert"))
    cfg["autocue_dir"] = ""
    assert bridge.preflight(cfg).reason == "ordner_fehlt"
    (autocue_dir / "autocue" / "__main__.py").unlink()
    cfg["autocue_dir"] = str(autocue_dir)
    assert bridge.preflight(cfg).reason == "ordner_fehlt"


def test_preflight_without_python(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "executable", str(tmp_path / "weg" / "python.exe"))
    assert bridge.preflight(cfg).reason == "kein_python"


def test_preflight_reads_a_config_like_object(autocue_dir):
    class Cfg:
        def __init__(self, data):
            self._data = data

        def get(self, key, default=None):
            return self._data.get(key, default)

    assert bridge.preflight(Cfg({"autocue_enabled": True, "autocue_dir": str(autocue_dir)})).ok


# ---------------------------------------------------------------------------
# Umgebung + Befehl
# ---------------------------------------------------------------------------

def test_build_env_follows_the_contract(autocue_dir):
    base = {"PYTHONPATH": r"C:\old\lib", "MUSICAUTOMATE_TEST_MARKER": "bleibt",
            "PYTHONIOENCODING": "cp1252", "APPDATA": r"C:\x"}
    env = bridge.build_env({"autocue_dir": str(autocue_dir)}, base)
    assert env["PYTHONPATH"] == str(autocue_dir) + os.pathsep + r"C:\old\lib"
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PYTHONUNBUFFERED"] == "1"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert env["MUSICAUTOMATE_TEST_MARKER"] == "bleibt"
    assert env["APPDATA"] == r"C:\x"
    # Vertrag: MusicAutomate setzt weder die Library noch GPU/Threads — das
    # macht autocue selbst (--cpu).
    for name in ("AUTOCUE_LIBRARY", "CUDA_VISIBLE_DEVICES", "AUTOCUE_THREADS"):
        assert name not in env
    assert base["PYTHONPATH"] == r"C:\old\lib"  # base unveraendert


def test_build_env_without_old_pythonpath_and_from_os_environ(autocue_dir, monkeypatch):
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setenv("MUSICAUTOMATE_TEST_MARKER", "aus-os-environ")
    env = bridge.build_env(str(autocue_dir))
    assert env["PYTHONPATH"] == str(autocue_dir)
    assert env["MUSICAUTOMATE_TEST_MARKER"] == "aus-os-environ"


def test_build_env_keeps_inherited_gpu_settings_but_drops_empty_ones(autocue_dir):
    env = bridge.build_env(str(autocue_dir), {"CUDA_VISIBLE_DEVICES": "0", "AUTOCUE_THREADS": "  "})
    assert env["CUDA_VISIBLE_DEVICES"] == "0"
    assert "AUTOCUE_THREADS" not in env  # leer liesse load_production abstuerzen


@pytest.mark.skipif(os.name != "nt", reason="Gross/Klein der Umgebung zaehlt nur unter Windows nicht")
def test_build_env_replaces_pythonpath_case_insensitively(autocue_dir):
    env = bridge.build_env(str(autocue_dir), {"PythonPath": r"C:\old"})
    assert [k for k in env if k.upper() == "PYTHONPATH"] == ["PYTHONPATH"]
    assert env["PYTHONPATH"].endswith(os.pathsep + r"C:\old")


def test_build_command_shape_and_refusals():
    cmd = bridge.build_command("py.exe", "status", "--durchgang", Path("x.json"))
    assert cmd == ["py.exe", "-P", "-m", "autocue", "status", "--durchgang", "x.json"]
    for bad in ("Status", "status; rm", "", "-x"):
        with pytest.raises(ValueError):
            bridge.build_command("py.exe", bad)
    for option in FORBIDDEN + ("--trotz", "--ersetzen=1"):
        with pytest.raises(ValueError):
            bridge.build_command("py.exe", "vorschlag", option)


# ---------------------------------------------------------------------------
# Dateiliste + Fortschritt
# ---------------------------------------------------------------------------

def _read_listing_like_autocue(path):
    """Leser nach dem Vertrag: Pfad oder JSON-Objekt je Zeile, # und Leerzeilen zaehlen nicht."""
    out = []
    for line in Path(path).read_bytes().decode("utf-8-sig").split("\n"):
        line = line.strip(" \t\r\v\f")
        if not line or line.startswith("#"):
            continue
        out.append(json.loads(line) if line.startswith("{") else {"path": line})
    return out


def test_write_dateiliste_writes_contract_json_lines(tmp_path):
    rel = "relativ.mp3"
    entries = [
        tmp_path / "Ä - Bär! & Co.mp3",
        str(tmp_path / "b.mp3"),
        {"path": tmp_path / "c.mp3", "exported_at": datetime(2026, 11, 21, 11, 17, 14),
         "overwritten": 1, "genre": "Hardstyle"},
        {"path": rel, "exported_at": "2026-11-20T10:00:00", "source": "musicautomate"},
    ]
    target = tmp_path / "liste.txt"
    assert bridge.write_dateiliste(entries, target) == 4
    raw = target.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    rows = _read_listing_like_autocue(target)
    assert [r["path"] for r in rows] == [str(tmp_path / "Ä - Bär! & Co.mp3"), str(tmp_path / "b.mp3"),
                                         str(tmp_path / "c.mp3"), os.path.abspath(rel)]
    assert rows[0] == {"path": str(tmp_path / "Ä - Bär! & Co.mp3"), "exported_at": None,
                       "overwritten": False, "source": "musicautomate"}
    assert rows[2]["exported_at"] == "2026-11-21T11:17:14"
    assert rows[2]["overwritten"] is True
    assert rows[2]["genre"] == "Hardstyle"
    assert all(r["source"] == "musicautomate" for r in rows)
    assert all(os.path.isabs(r["path"]) for r in rows)


def test_write_dateiliste_refuses_entries_without_path(tmp_path):
    for bad in ({"exported_at": None}, {"path": ""}, None, 5):
        with pytest.raises(ValueError):
            bridge.write_dateiliste([bad], tmp_path / "x.txt")


def test_parse_progress_and_events():
    line = '{"event": "progress", "n": 3, "total": 70, "path": "C:/x.mp3"}'
    assert bridge.parse_progress(line) == (3, 70)
    assert bridge.parse_progress('  {"event":"progress","n":0,"total":0}\r') == (0, 0)
    track = '{"event": "track", "path": "C:/x.mp3", "status": "geschrieben"}'
    assert bridge.parse_event(track)["status"] == "geschrieben"
    assert bridge.parse_progress(track) is None
    for other in ("[3/13] C:/x.mp3", "Prüfe 3 Dateien …", '{"event": kaputt', '{"n": 3}',
                  '{"event": "progress", "n": true, "total": 2}',
                  '{"event": "progress", "n": -1, "total": 2}', '{"event": 5}', ""):
        assert bridge.parse_progress(other) is None
    assert bridge.parse_event("[3/13] C:/x.mp3") is None


# ---------------------------------------------------------------------------
# run() gegen FakePopen
# ---------------------------------------------------------------------------

def test_run_ok_with_document(cfg, work_dir):
    doc = make_doc(files=[{"path": "C:/a.mp3", "state": "bereit"}], counts={"bereit": 1})
    popen = FakePopen(lines=["Prüfe 1 Datei …", '{"event":"progress","n":1,"total":1,"path":"C:/a.mp3"}',
                             "Fertig."], document=doc)
    progress = []
    result = bridge.run(cfg, "status", ["--durchgang"], work_dir=work_dir, entries=["C:/a.mp3"],
                        on_progress=lambda n, t: progress.append((n, t)), popen=popen)
    assert (result.ok, result.reason, result.exit_code, result.returncode) == (True, "ok", 0, 0)
    assert result.data == doc
    assert result.files == doc["files"]
    assert result.counts == {"bereit": 1}
    assert result.tail == ["Prüfe 1 Datei …", "Fertig."]  # Ereignisse nicht im Rest
    assert result.error is None
    assert progress == [(1, 1)]
    assert result.command == "status"
    assert list(work_dir.iterdir()) == []  # Arbeitsdateien geloescht


def test_run_popen_arguments(cfg, autocue_dir, work_dir):
    popen = FakePopen()
    bridge.run(cfg, "status", [], work_dir=work_dir, popen=popen)
    kwargs = popen.proc.kwargs
    assert kwargs["cwd"] == str(autocue_dir)
    assert kwargs["env"]["PYTHONPATH"].split(os.pathsep)[0] == str(autocue_dir)
    assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stdout"] is subprocess.PIPE
    assert kwargs["stderr"] is subprocess.STDOUT
    assert (kwargs["text"], kwargs["encoding"], kwargs["errors"]) == (True, "utf-8", "replace")
    if sys.platform == "win32":
        assert kwargs["creationflags"] == subprocess.CREATE_NO_WINDOW
    cmd = popen.proc.cmd
    assert cmd[:5] == [bridge.child_python(), "-P", "-m", "autocue", "status"]
    ergebnis = _opt(cmd, "--ergebnis")
    assert ergebnis.endswith(".json") and Path(ergebnis).parent == work_dir
    assert "--dateiliste" not in cmd and "--stopdatei" not in cmd


def test_document_takes_precedence_over_the_exit_code(cfg, work_dir):
    result = bridge.run(cfg, "status", [], work_dir=work_dir,
                        popen=FakePopen(returncode=1, document=make_doc("ok", 0)))
    assert (result.ok, result.reason, result.exit_code, result.returncode) == (True, "ok", 0, 1)


def test_document_without_reason_takes_it_from_its_exit(cfg, work_dir):
    doc = make_doc(exit_code=5)
    del doc["reason"]
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen(returncode=5, document=doc))
    assert (result.ok, result.reason, result.exit_code) == (False, "sperre_belegt", 5)


@pytest.mark.parametrize("reason, code", [
    ("serato_laeuft", 3), ("kein_modell", 4), ("sperre_belegt", 5), ("ledger_fehler", 6),
    ("maschine_nicht_freigegeben", 7), ("aufruffehler", 2),
])
def test_document_reasons_pass_through(cfg, work_dir, reason, code):
    doc = make_doc(reason, code, command="vorschlag", message="Serato läuft – nichts geschrieben")
    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir,
                        popen=FakePopen(returncode=code, document=doc))
    assert (result.ok, result.reason, result.exit_code) == (False, reason, code)
    assert result.data == doc
    assert result.error == "Serato läuft – nichts geschrieben"


def test_exit_code_table_matches_the_contract():
    assert bridge.EXIT_REASONS == {0: "ok", 1: "fehler", 2: "aufruffehler", 3: "serato_laeuft",
                                   4: "kein_modell", 5: "sperre_belegt", 6: "ledger_fehler",
                                   7: "maschine_nicht_freigegeben", 8: "voraussetzung_fehlt"}


def test_exit_0_without_document_is_an_error_with_tail(cfg, work_dir):
    popen = FakePopen(lines=["Traceback (most recent call last):", "ImportError: numpy"], document=None)
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=popen)
    assert (result.ok, result.reason, result.exit_code, result.data) == (False, "fehler", 0, None)
    assert result.tail == ["Traceback (most recent call last):", "ImportError: numpy"]
    assert "ImportError: numpy" in result.error


def test_exit_2_without_document_means_command_not_available(cfg, work_dir):
    popen = FakePopen(lines=["usage: autocue ...", "autocue: error: invalid choice: 'lernstand'"],
                      returncode=2, document=None)
    result = bridge.run(cfg, "lernstand", [], work_dir=work_dir, popen=popen)
    assert (result.ok, result.reason, result.exit_code, result.data) == (False, "nicht_verfuegbar", 2, None)
    assert bridge.learning_of(result) == {"state": "nicht_verfuegbar"}


@pytest.mark.parametrize("code, reason", [(3, "serato_laeuft"), (7, "maschine_nicht_freigegeben"),
                                          (1, "fehler"), (139, "fehler")])
def test_exit_code_without_document_uses_the_table(cfg, work_dir, code, reason):
    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir,
                        popen=FakePopen(returncode=code, document=None))
    assert (result.ok, result.reason, result.exit_code, result.data) == (False, reason, code, None)


@pytest.mark.parametrize("document", ['{"schema": "autocue-ma/1", kaputt', "[]", '{"reason": "ok"}',
                                      '{"schema": 1, "reason": "ok"}', ""])
def test_invalid_document_is_an_error(cfg, work_dir, document):
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen(document=document))
    assert (result.ok, result.reason, result.data) == (False, "fehler", None)


def test_other_schema_major_is_a_version_error(cfg, work_dir):
    doc = make_doc()
    doc["schema"] = "autocue-ma/2"
    result = bridge.run(cfg, "status", [], work_dir=work_dir,
                        popen=FakePopen(lines=["autocue 2.0"], document=doc))
    assert (result.ok, result.reason, result.data) == (False, "version", None)
    assert result.tail == ["autocue 2.0"]
    assert "autocue-ma/2" in result.error


def test_schema_minor_versions_are_accepted():
    assert bridge.schema_supported("autocue-ma/1")
    assert bridge.schema_supported("autocue-ma/1.2")
    for other in ("autocue-ma/2", "autocue-ma/10", "autocue/1", "", None, 1):
        assert not bridge.schema_supported(other)


@pytest.mark.parametrize("exc", [FileNotFoundError(2, "Das System kann die Datei nicht finden"),
                                 PermissionError(13, "Zugriff verweigert")])
def test_popen_failure_is_kein_python(cfg, work_dir, exc):
    def failing(cmd, **kwargs):
        raise exc

    result = bridge.run(cfg, "status", [], work_dir=work_dir, entries=[], popen=failing)
    assert (result.ok, result.reason, result.exit_code) == (False, "kein_python", None)
    assert list(work_dir.iterdir()) == []


def test_preflight_failure_starts_nothing(cfg, work_dir, monkeypatch):
    cfg["autocue_enabled"] = False
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=_no_popen)
    assert (result.ok, result.reason) == (False, "deaktiviert")
    assert not work_dir.exists()
    assert bridge.launch_learning(cfg, work_dir=work_dir, popen=_no_popen).reason == "deaktiviert"


@pytest.mark.parametrize("args", [["--trotz-serato"], ["--ersetzen"], ["--force"], ["--erneut"], ["--json"],
                                  ["--trotz"], ["--ergebnis", "x.json"], ["--dateiliste=x.txt"],
                                  ["--stopdatei", "s"]])
def test_run_refuses_forbidden_and_managed_options(cfg, work_dir, args):
    result = bridge.run(cfg, "vorschlag", args, work_dir=work_dir, popen=_no_popen)
    assert (result.ok, result.reason) == (False, "aufruffehler")


def test_run_refuses_a_work_dir_inside_the_autocue_folder(cfg, autocue_dir):
    before = sorted(p.name for p in autocue_dir.rglob("*"))
    result = bridge.run(cfg, "status", [], work_dir=autocue_dir / "work", popen=_no_popen)
    assert (result.ok, result.reason) == (False, "aufruffehler")
    assert sorted(p.name for p in autocue_dir.rglob("*")) == before


def test_run_refuses_an_entry_without_path(cfg, work_dir):
    result = bridge.run(cfg, "status", [], work_dir=work_dir, entries=[{"genre": "x"}], popen=_no_popen)
    assert (result.ok, result.reason) == (False, "aufruffehler")


def test_events_reach_the_callbacks_and_broken_callbacks_do_not_stop_the_run(cfg, work_dir):
    lines = ['{"event": "progress", "n": 1, "total": 2, "path": "a"}',
             '{"event": "track", "path": "a", "status": "geschrieben"}',
             '{"event": "progress", "n": 2, "total": 2, "path": "b"}',
             '{"event": "track", "path": "b", "status": "hat_cues"}']
    events, progress = [], []

    def on_progress(n, total):
        progress.append((n, total))
        raise RuntimeError("kaputter Slot")

    def on_event(event):
        events.append(event)
        raise RuntimeError("kaputter Slot")

    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir, popen=FakePopen(lines=lines),
                        on_progress=on_progress, on_event=on_event)
    assert result.ok
    assert progress == [(1, 2), (2, 2)]
    assert [e["event"] for e in events] == ["progress", "track", "progress", "track"]
    assert events[3]["status"] == "hat_cues"


def test_tail_keeps_the_last_40_text_lines(cfg, work_dir):
    lines = [f"Zeile {i}" for i in range(100)]
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen(lines=lines))
    assert result.tail == lines[-40:]


def test_work_files_and_autocue_tmp_rest_are_removed(cfg, work_dir):
    popen = FakePopen(leftover_tmp=True)
    bridge.run(cfg, "vorschlag", [], work_dir=work_dir, entries=["C:/a.mp3"], popen=popen)
    assert popen.proc.dateiliste_text is not None  # existierte waehrend des Laufs
    assert list(work_dir.iterdir()) == []


def test_stale_work_files_are_swept_foreign_files_stay(cfg, work_dir):
    work_dir.mkdir(parents=True)
    old = time.time() - 3 * 24 * 3600
    for name in ("ac-status-alt.ergebnis.json", ".ac-status-alt.ergebnis.json.x.tmp", "ui_state.json"):
        (work_dir / name).write_text("{}", encoding="utf-8")
        os.utime(work_dir / name, (old, old))
    (work_dir / "ac-frisch.dateiliste.txt").write_text("", encoding="utf-8")
    bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen())
    assert sorted(p.name for p in work_dir.iterdir()) == ["ac-frisch.dateiliste.txt", "ui_state.json"]


def test_result_dict_is_plain_data(cfg, work_dir):
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen())
    json.dumps(result.__dict__)
    assert result.to_dict()["reason"] == "ok"


def test_default_work_dir_is_in_app_data():
    from musicautomate.core.config import APP_DATA_DIR
    assert bridge.default_work_dir() == Path(APP_DATA_DIR) / "autocue"


# ---------------------------------------------------------------------------
# Befehle (Argumente nach dem Vertrag)
# ---------------------------------------------------------------------------

def _assert_clean(cmd):
    assert cmd[1:4] == ["-P", "-m", "autocue"]
    for option in FORBIDDEN + ("--schwelle", "--ledger", "--nur-bereit", "--quelle", "--tolerant"):
        assert option not in cmd
    assert cmd.count("--ergebnis") == 1


def test_status_command(cfg, work_dir, tmp_path):
    popen = FakePopen()
    bridge.status(cfg, [tmp_path / "a.mp3"], threshold=100, work_dir=work_dir, popen=popen)
    cmd = popen.proc.cmd
    _assert_clean(cmd)
    assert cmd[4] == "status"
    assert "--durchgang" in cmd and "--dateiliste" in cmd
    assert "--stopdatei" not in cmd and "--cpu" not in cmd  # status laedt kein Modell
    assert json.loads(popen.proc.dateiliste_text.splitlines()[1])["path"] == str(tmp_path / "a.mp3")
    bridge.status(cfg, None, durchgang=False, work_dir=work_dir, popen=popen)
    assert "--durchgang" not in popen.proc.cmd and "--dateiliste" not in popen.proc.cmd


def test_status_passes_mit_ledger_only_when_asked(cfg, work_dir, tmp_path):
    popen = FakePopen()
    bridge.status(cfg, [tmp_path / "a.mp3"], work_dir=work_dir, popen=popen)
    assert bridge.MIT_LEDGER == "--mit-ledger"
    assert "--mit-ledger" not in popen.proc.cmd
    bridge.status(cfg, [tmp_path / "a.mp3"], work_dir=work_dir, with_ledger=True, popen=popen)
    cmd = popen.proc.cmd
    _assert_clean(cmd)
    assert cmd.count("--mit-ledger") == 1 and "--durchgang" in cmd and "--dateiliste" in cmd
    assert bridge.status.__kwdefaults__["with_ledger"] is False
    bridge.status(cfg, None, durchgang=False, with_ledger=True, work_dir=work_dir, popen=popen)
    assert "--mit-ledger" in popen.proc.cmd and "--durchgang" not in popen.proc.cmd


def test_an_older_autocue_rejecting_mit_ledger_is_not_available(cfg, work_dir):
    """argparse-Fehler (Exit 2, kein Dokument) = Option unbekannt: derselbe
    Grund wie ein unbekannter Befehl; den Rueckfall macht der Dienst."""
    popen = FakePopen(document=None, returncode=2,
                      lines=["autocue status: error: unrecognized arguments: --mit-ledger"])
    result = bridge.status(cfg, [], work_dir=work_dir, with_ledger=True, popen=popen)
    assert (result.ok, result.reason, result.data, result.returncode) == (False, bridge.NICHT_VERFUEGBAR, None, 2)


def test_status_has_a_default_timeout(cfg, work_dir, kills):
    assert bridge.status.__kwdefaults__["timeout_s"] == bridge.STATUS_TIMEOUT_S == 180
    assert bridge.write.__kwdefaults__.get("timeout_s") is None  # Schreiben: kein Zeitlimit
    result = bridge.status(cfg, [], work_dir=work_dir, timeout_s=0.3, popen=FakePopen(forever=True))
    assert (result.reason, result.timed_out) == ("zeitlimit", True)
    assert len(kills) == 1


def test_write_command_caps_at_80(cfg, work_dir, tmp_path):
    popen = FakePopen()
    bridge.write(cfg, [tmp_path / "a.mp3", {"path": tmp_path / "b.mp3", "exported_at": "2026-11-21T01:42:46"}],
                 work_dir=work_dir, popen=popen)
    cmd = popen.proc.cmd
    _assert_clean(cmd)
    assert cmd[4] == "vorschlag"
    for option in ("--dateiliste", "--ergebnis", "--stopdatei", "--schreiben", "--cpu"):
        assert option in cmd
    assert _opt(cmd, "--max") == "80" == str(bridge.MAX_AUTO_TRACKS)
    assert _opt(cmd, "--herkunft") == "musicautomate"
    rows = [json.loads(line) for line in popen.proc.dateiliste_text.splitlines()[1:]]
    assert [r["path"] for r in rows] == [str(tmp_path / "a.mp3"), str(tmp_path / "b.mp3")]
    assert rows[1]["exported_at"] == "2026-11-21T01:42:46"


def test_write_max_tracks_variants(cfg, work_dir):
    popen = FakePopen()
    bridge.write(cfg, ["C:/a.mp3"], work_dir=work_dir, max_tracks=10, popen=popen)
    assert _opt(popen.proc.cmd, "--max") == "10"
    bridge.write(cfg, ["C:/a.mp3"], work_dir=work_dir, max_tracks=None, popen=popen)
    assert "--max" not in popen.proc.cmd
    for bad in (0, -1, True, "80"):
        result = bridge.write(cfg, ["C:/a.mp3"], work_dir=work_dir, max_tracks=bad, popen=_no_popen)
        assert result.reason == "aufruffehler"


def test_undo_command(cfg, work_dir):
    popen = FakePopen(document=make_doc(command="zurueck", run="20261121-111714"))
    result = bridge.undo(cfg, "20261121-111714", work_dir=work_dir, popen=popen)
    assert result.ok
    cmd = popen.proc.cmd
    _assert_clean(cmd)
    assert cmd[4] == "zurueck"
    assert _opt(cmd, "--lauf") == "20261121-111714"
    assert _opt(cmd, "--herkunft") == "musicautomate"
    assert "--stopdatei" in cmd and "--dateiliste" not in cmd and "--cpu" not in cmd
    for bad in ("", "--trotz-serato", "-x", "a b", None, "20261121;del"):
        assert bridge.undo(cfg, bad, work_dir=work_dir, popen=_no_popen).reason == "aufruffehler"


def test_learning_state_command(cfg, work_dir):
    learning = {"state": "bereit", "trusted_new": 12, "threshold": 100, "due": False, "pid": None, "last": None}
    popen = FakePopen(document=make_doc(command="lernstand", learning=learning))
    result = bridge.learning_state(cfg, threshold=100, work_dir=work_dir, popen=popen)
    cmd = popen.proc.cmd
    _assert_clean(cmd)
    assert cmd[4] == "lernstand"
    assert "--stopdatei" not in cmd and "--dateiliste" not in cmd and "--cpu" not in cmd
    assert bridge.learning_of(result) == learning


def test_learning_of_variants():
    assert bridge.learning_of(None) == {"state": "nicht_verfuegbar"}
    assert bridge.learning_of(make_doc()) == {"state": "nicht_verfuegbar"}
    assert bridge.learning_of(make_doc(learning={"state": "nicht_verfuegbar"})) == {"state": "nicht_verfuegbar"}
    flat = make_doc(command="lernstand", state="laeuft", pid=4711)
    assert bridge.learning_of(flat)["state"] == "laeuft"
    assert bridge.learning_of(flat)["pid"] == 4711


def test_launch_learning_runs_lernen_auto_with_a_result_document(cfg, autocue_dir, work_dir):
    """Vertrag: "lernen --auto [--ergebnis]" startet das Lernen selbst und
    kehrt sofort zurueck — MusicAutomate liest den Grund (Review 11/2026:
    vorher abgekoppelt ohne --ergebnis, jede PID galt als "lernt")."""
    doc = make_doc("gpu_belegt", 0, command="lernen", message="die GPU ist belegt")
    popen = FakePopen(document=doc)
    result = bridge.launch_learning(cfg, threshold=100, work_dir=work_dir, popen=popen)
    cmd = popen.proc.cmd
    assert cmd[:6] == [bridge.child_python(), "-P", "-m", "autocue", "lernen", "--auto"]
    assert cmd[6] == "--ergebnis" and len(cmd) == 8
    assert "--stopdatei" not in cmd and "--json" not in cmd
    assert popen.proc.kwargs["cwd"] == str(autocue_dir)
    assert (result.ok, result.reason, result.data) == (False, "gpu_belegt", doc)
    assert list(work_dir.iterdir()) == []


def test_launch_learning_has_a_short_time_limit(cfg, work_dir, monkeypatch):
    seen = {}

    def fake_run(cfg_, sub, args=(), **kw):
        seen.update(sub=sub, args=list(args), **kw)
        return bridge.BridgeResult(True, "ok", 0, {})

    monkeypatch.setattr(bridge, "run", fake_run)
    bridge.launch_learning(cfg, work_dir=work_dir)
    assert (seen["sub"], seen["args"], seen["timeout_s"]) == ("lernen", ["--auto"], bridge.LEARNING_TIMEOUT_S)
    assert "cancel_check" not in seen


def test_launch_learning_start_failure_is_a_result(cfg, work_dir):
    def failing(cmd, **kwargs):
        raise OSError("weg")

    result = bridge.launch_learning(cfg, work_dir=work_dir, popen=failing)
    assert (result.ok, result.reason) == (False, "kein_python")


def test_write_and_undo_have_time_limits(cfg, work_dir, monkeypatch):
    """Ein haengendes autocue blockiert nie die ganze Sitzung (Exporte warten,
    solange Auto-Cue schreibt): Setzen/Entfernen haben ein Zeitlimit."""
    seen = []
    monkeypatch.setattr(bridge, "run", lambda cfg_, sub, args=(), **kw: seen.append((sub, kw)) or
                        bridge.BridgeResult(True, "ok", 0, {}))
    bridge.write(cfg, ["a.mp3", "b.mp3", "c.mp3"], work_dir=work_dir)
    bridge.write(cfg, ["a.mp3"], work_dir=work_dir, timeout_s=5)
    bridge.undo(cfg, "20261121-111714", work_dir=work_dir)
    assert seen[0][1]["timeout_s"] == bridge.WRITE_TIMEOUT_BASE_S + 3 * bridge.WRITE_TIMEOUT_PER_TRACK_S
    assert seen[0][1]["timeout_s"] == bridge.write_timeout_s(3)
    assert seen[1][1]["timeout_s"] == 5
    assert seen[2][1]["timeout_s"] == bridge.UNDO_TIMEOUT_S


# ---------------------------------------------------------------------------
# Abbruch, Zeitlimit, Leser-Thread
# ---------------------------------------------------------------------------

def test_cancel_writes_the_stop_file_and_kills_after_the_grace(cfg, work_dir, kills):
    popen = FakePopen(forever=True)
    started = time.monotonic()
    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir, popen=popen,
                        cancel_check=lambda: True, stop_grace_s=0.4)
    assert len(kills) == 1
    assert kills[0]["stop_existed"] is True
    assert kills[0]["at"] - started >= 0.4
    assert (result.ok, result.reason, result.cancelled, result.data) == (False, "abgebrochen", True, None)
    assert list(work_dir.iterdir()) == []  # auch die Stoppdatei ist weg


def test_cancel_grace_defaults_to_stop_grace_s(cfg, work_dir, kills, monkeypatch):
    monkeypatch.setattr(bridge, "STOP_GRACE_S", 0.3)
    started = time.monotonic()
    bridge.run(cfg, "zurueck", ["--lauf", "x"], work_dir=work_dir, popen=FakePopen(forever=True),
               cancel_check=lambda: True)
    assert len(kills) == 1 and kills[0]["at"] - started >= 0.3


def test_cancel_answered_by_autocue_needs_no_kill(cfg, work_dir, kills):
    stop_doc = make_doc("stopdatei", 1, command="vorschlag",
                        files=[{"path": "a", "status": "geschrieben"}, {"path": "b", "status": "nicht_geschrieben"}])
    popen = FakePopen(exit_on_stop=True, stop_document=stop_doc)
    asked = []

    def cancel_check():
        asked.append(time.monotonic())
        return len(asked) >= 2

    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir, popen=popen, cancel_check=cancel_check,
                        stop_grace_s=30)
    assert kills == []
    assert (result.reason, result.exit_code, result.cancelled) == ("stopdatei", 1, True)
    assert [f["status"] for f in result.files] == ["geschrieben", "nicht_geschrieben"]


def test_cancel_of_a_command_without_stop_file_kills_at_once(cfg, work_dir, kills):
    started = time.monotonic()
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen(forever=True),
                        cancel_check=lambda: True, stop_grace_s=30)
    assert len(kills) == 1 and kills[0]["stop_existed"] is None
    assert time.monotonic() - started < 5
    assert result.reason == "abgebrochen"


def test_timeout_kills_the_process(cfg, work_dir, kills):
    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir, popen=FakePopen(forever=True), timeout_s=0.3)
    assert len(kills) == 1
    assert (result.reason, result.timed_out, result.cancelled) == ("zeitlimit", True, False)


def test_silent_child_never_blocks_the_cancel_check(cfg, work_dir, kills):
    """Der Leser-Thread haengt in readline (Kind schweigt) — die Schleife
    fragt trotzdem alle POLL_S nach dem Abbruch."""
    asked = []

    def cancel_check():
        asked.append(time.monotonic())
        return len(asked) >= 3

    started = time.monotonic()
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen(forever=True),
                        cancel_check=cancel_check)
    assert len(asked) >= 3
    assert len(kills) == 1
    assert time.monotonic() - started < 5
    assert result.reason == "abgebrochen"


def test_a_raising_cancel_check_does_not_cancel(cfg, work_dir, kills):
    def cancel_check():
        raise RuntimeError("Slot weg")

    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=FakePopen(lines=["a"]),
                        cancel_check=cancel_check)
    assert result.ok and kills == []


@pytest.mark.parametrize("reason", ["abgebrochen", "stopdatei"])
def test_cancel_reasons_without_a_cancel_are_internal_errors(cfg, work_dir, reason):
    """Das echte autocue schreibt "abgebrochen" (Exit 1) fuer JEDE unerwartete
    Ausnahme (_common.py _UNMAPPED, "Interner Fehler: ..."). Ohne Abbruch von
    MusicAutomate ist das ein Fehler, kein Abbruch (Review 11/2026)."""
    doc = make_doc(reason, 1, command="vorschlag",
                   message="Interner Fehler: ModuleNotFoundError: No module named 'torch'")
    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir,
                        popen=FakePopen(returncode=1, document=doc))
    assert (result.ok, result.reason, result.exit_code, result.cancelled) == (False, "fehler", 1, False)
    assert result.data == doc
    assert result.error == "Interner Fehler: ModuleNotFoundError: No module named 'torch'"


def test_an_unkillable_process_keeps_the_stop_file(cfg, work_dir, monkeypatch):
    """kill_tree wirkt nicht (Prozess haengt im Kernel): run() gibt nach
    KILL_GIVE_UP_S auf, laesst aber die Stoppdatei liegen — sie haelt autocue
    an, falls es doch weiterlaeuft (Review 11/2026)."""
    monkeypatch.setattr(bridge, "KILL_GIVE_UP_S", 0.3)
    monkeypatch.setattr(bridge, "kill_tree", lambda proc, *a, **k: None)
    popen = FakePopen(forever=True)
    result = bridge.run(cfg, "vorschlag", [], work_dir=work_dir, popen=popen,
                        cancel_check=lambda: True, stop_grace_s=0)
    assert (result.reason, result.cancelled, result.returncode) == ("abgebrochen", True, None)
    assert "reagiert nicht" in result.error and str(popen.proc.pid) in result.error
    assert popen.proc.stop.exists(), "die Stoppdatei bleibt"
    assert [p.name for p in work_dir.iterdir()] == [popen.proc.stop.name]
    popen.proc.kill()


def test_a_timeout_also_lays_the_stop_file_for_an_unkillable_process(cfg, work_dir, monkeypatch):
    monkeypatch.setattr(bridge, "KILL_GIVE_UP_S", 0.3)
    monkeypatch.setattr(bridge, "kill_tree", lambda proc, *a, **k: None)
    popen = FakePopen(forever=True)
    result = bridge.run(cfg, "zurueck", ["--lauf", "x"], work_dir=work_dir, popen=popen, timeout_s=0.2)
    assert (result.reason, result.timed_out, result.returncode) == ("zeitlimit", True, None)
    assert popen.proc.stop.exists()
    popen.proc.kill()


def test_cancel_bound_covers_grace_kill_and_give_up():
    bound = bridge.cancel_bound_s(15)
    kill = bridge.KILL_TIMEOUT_S + 2 * bridge.KILL_WAIT_S
    assert bound >= 15 + kill + bridge.EOF_GRACE_S + bridge.POLL_S
    assert bound >= 15 + bridge.KILL_GIVE_UP_S
    assert bridge.cancel_bound_s(0) < bound


def test_kill_tree_uses_taskkill_with_timeout(monkeypatch):
    calls = []

    class Proc:
        pid = 4242
        killed = False

        def poll(self):
            return None

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("x", timeout)

        def kill(self):
            self.killed = True

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(subprocess, "run", fake_run)
    proc = Proc()
    bridge.kill_tree(proc, timeout_s=7)
    assert proc.killed  # Rueckfall nach haengendem taskkill
    if os.name == "nt":
        cmd, kwargs = calls[0]
        assert os.path.basename(cmd[0]).lower() in ("taskkill.exe", "taskkill")
        assert cmd[1:] == ["/F", "/T", "/PID", "4242"]
        assert kwargs["timeout"] == 7
        assert kwargs["creationflags"] == subprocess.CREATE_NO_WINDOW


def test_kill_tree_leaves_a_finished_process_alone(monkeypatch):
    monkeypatch.setattr(subprocess, "run", _no_popen)

    class Done:
        def poll(self):
            return 0

        def kill(self):
            raise AssertionError("nicht killen")

    bridge.kill_tree(Done())


def _process_ends_within(pid, wait_ms):
    """True, wenn der Prozess pid innerhalb von wait_ms beendet ist (oder
    nicht mehr existiert). Rein lesend: OpenProcess(SYNCHRONIZE)."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return True
    try:
        return kernel32.WaitForSingleObject(handle, wait_ms) == 0  # WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


@win32_only
def test_kill_tree_ends_a_real_process_and_its_children():
    code = textwrap.dedent("""
        import subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        print(child.pid, flush=True)
        time.sleep(60)
    """)
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    grandchild = None
    try:
        grandchild = int(proc.stdout.readline())
        assert not _process_ends_within(grandchild, 0)
        bridge.kill_tree(proc)
        assert proc.poll() is not None
        assert _process_ends_within(grandchild, 5000)
    finally:
        if proc.poll() is None:
            proc.kill()
        if grandchild is not None and not _process_ends_within(grandchild, 0):
            subprocess.run(["taskkill", "/F", "/PID", str(grandchild)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        proc.stdout.close()
        proc.wait(timeout=10)


# ---------------------------------------------------------------------------
# Leichter Import
# ---------------------------------------------------------------------------

def test_import_is_light_and_does_not_load_config():
    code = textwrap.dedent(f"""
        import json, sys
        sys.path.insert(0, {str(PROJECT_ROOT)!r})
        before = set(sys.modules)
        import musicautomate.core.autocue_bridge
        new = sorted(set(sys.modules) - before)
        third = sorted(n for n in new if "site-packages" in
                       (getattr(sys.modules[n], "__file__", None) or "").replace("\\\\", "/").lower())
        print(json.dumps({{"new": new, "third": third}}))
    """)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert out.returncode == 0, out.stderr
    loaded = json.loads(out.stdout)
    assert loaded["third"] == []
    heavy = ("asyncio", "concurrent.futures", "http.server", "socketserver", "multiprocessing",
             "sqlite3", "unittest", "musicautomate.core.config", "musicautomate.core.i18n")
    assert [n for n in loaded["new"] if any(n == h or n.startswith(h + ".") for h in heavy)] == []


# ---------------------------------------------------------------------------
# Integration: echter Interpreter + Fake-autocue
# ---------------------------------------------------------------------------

def _tree(folder):
    return sorted((str(p.relative_to(folder)), p.stat().st_size, p.stat().st_mtime_ns)
                  for p in folder.rglob("*"))


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """cfg auf tests/fake_autocue, Library und Fake-Ledger in tmp_path."""
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    for name in ("CUDA_VISIBLE_DEVICES", "AUTOCUE_THREADS", "AUTOCUE_LIBRARY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MUSICAUTOMATE_TEST_MARKER", "bleibt")
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    # Diese Tests spielen das ALTE autocue (ohne einrichten/lernen --neu,
    # features, setup); das neue: tests/test_fake_autocue_setup.py.
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    lib = tmp_path / "Library"
    (lib / "Techno").mkdir(parents=True)
    # Wie das echte autocue (feste Library-Wurzel): alles ausserhalb = "ausserhalb".
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(lib))

    class Fake:
        cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR)}
        work = tmp_path / "work"
        library = lib

        @staticmethod
        def track(name, content=b""):
            path = lib / "Techno" / name
            path.write_bytes(content)
            return path

    return Fake


def test_integration_status_isolation_and_utf8(fake):
    tracks = [fake.track("Ä - Bär!.mp3"), fake.track("Rock & Roll - Ölig.mp3", b"FAKE:NOGRID"),
              fake.track("Hand - Cues.mp3", b"FAKE:CUES")]
    fake_before = _tree(FAKE_DIR)
    lib_before = _tree(fake.library)
    progress = []
    entries = [{"path": t, "exported_at": "2026-11-21T01:42:46", "overwritten": False} for t in tracks]
    result = bridge.status(fake.cfg, entries, work_dir=fake.work,
                           on_progress=lambda n, t: progress.append((n, t)))
    assert (result.ok, result.reason, result.exit_code) == (True, "ok", 0), result.error
    assert [f["path"] for f in result.files] == [str(t) for t in tracks]  # UTF-8 hin und zurueck
    assert [f["state"] for f in result.files] == ["bereit", "wartet_auf_serato", "hat_cues"]
    assert result.counts == {"bereit": 1, "wartet_auf_serato": 1, "hat_cues": 1}
    assert progress == [(1, 3), (2, 3), (3, 3)]
    assert "Prüfe 3 Dateien …" in result.tail  # Klartext der Pipe als UTF-8
    assert result.data["learning"] == {"state": "nicht_verfuegbar"}
    assert result.data["durchgang"]["new_corrections"] == []
    echo = result.data["fake"]
    assert echo["safe_path"] is True  # -P
    assert "" not in echo["sys_path"]
    assert os.path.normcase(echo["cwd"]) == os.path.normcase(str(FAKE_DIR))
    assert echo["env"]["PYTHONPATH"].split(os.pathsep)[0] == str(FAKE_DIR)
    assert echo["env"]["PYTHONIOENCODING"] == "utf-8"
    assert echo["env"]["PYTHONUNBUFFERED"] == "1"
    assert echo["dont_write_bytecode"] is True
    assert echo["env"]["MUSICAUTOMATE_TEST_MARKER"] == "bleibt"
    assert echo["env"]["AUTOCUE_LIBRARY"] is None
    assert echo["effective_env"]["CUDA_VISIBLE_DEVICES"] is None  # status: kein --cpu
    assert echo["argv"][0] == "status" and "--durchgang" in echo["argv"]
    assert [e["source"] for e in echo["entries"]] == ["musicautomate"] * 3
    assert echo["entries"][0]["exported_at"] == "2026-11-21T01:42:46"
    # Nichts ausserhalb des work_dir geschrieben (der Fake-Ledger spielt
    # %LOCALAPPDATA%/autocue und liegt in tmp_path/state).
    assert list(fake.work.iterdir()) == []
    assert _tree(FAKE_DIR) == fake_before
    assert _tree(fake.library) == lib_before


def test_integration_write_status_undo_flow(fake):
    ready = fake.track("A - Bereit.mp3")
    moved = fake.track("B - Wird korrigiert.mp3")
    waiting = fake.track("C - Wartet.mp3", b"FAKE:NOGRID")
    hand = fake.track("D - Hand.mp3", b"FAKE:CUES")
    paths = [ready, moved, waiting, hand]
    events = []
    result = bridge.write(fake.cfg, paths, work_dir=fake.work, on_event=events.append)
    assert (result.ok, result.reason) == (True, "ok"), result.error
    assert [f["status"] for f in result.files] == ["geschrieben", "geschrieben", "wartet_auf_serato", "hat_cues"]
    assert result.data["writing"] is True and result.data["origin"] == "musicautomate"
    run_id = result.data["run"]
    assert result.data["undo"]["run"] == run_id
    assert [e["status"] for e in events if e["event"] == "track"] == [f["status"] for f in result.files]
    echo = result.data["fake"]
    assert echo["env"]["CUDA_VISIBLE_DEVICES"] is None  # MusicAutomate setzt es nicht ...
    assert echo["effective_env"]["CUDA_VISIBLE_DEVICES"] == "-1"  # ... autocue mit --cpu
    assert echo["effective_env"]["AUTOCUE_THREADS"] == "4"

    result = bridge.status(fake.cfg, paths, work_dir=fake.work)
    assert [(f["state"], f["provenance"]) for f in result.files] == [
        ("hat_cues", "tool"), ("hat_cues", "tool"), ("wartet_auf_serato", None), ("hat_cues", "hand")]
    assert result.files[0]["tool"]["run"] == run_id
    assert result.data["runs"][0]["run"] == run_id and result.data["runs"][0]["undoable"] == 2

    moved.write_bytes(b"FAKE:CHANGED")  # in Serato einen Cue verschoben
    result = bridge.status(fake.cfg, paths, work_dir=fake.work)
    corrections = result.data["durchgang"]["new_corrections"]
    assert [(c["path"], c["status"]) for c in corrections] == [(str(moved), "korrigiert")]
    assert result.data["durchgang"]["labels"] == 1
    # Ein korrigierter Track ist nicht zuruecknehmbar (zurueck: von_dir_geaendert) —
    # wie das echte autocue (E2E 22.11.2026); sonst bliebe "Auto-Cues vom ... entfernen" ewig.
    assert result.data["runs"][0]["undoable"] == 1
    again = bridge.status(fake.cfg, paths, work_dir=fake.work)
    assert again.data["durchgang"]["new_corrections"] == []  # nur einmal neu

    result = bridge.undo(fake.cfg, run_id, work_dir=fake.work)
    assert result.ok, result.error
    assert {f["path"]: f["result"] for f in result.files} == {
        str(ready): "cues_zurueck", str(moved): "von_dir_geaendert"}

    result = bridge.status(fake.cfg, paths, work_dir=fake.work)
    assert result.files[0]["state"] == "schon_bearbeitet"
    assert result.data["runs"][0]["undoable"] == 0  # nichts mehr zurueckzunehmen: kein Knopf
    assert list(fake.work.iterdir()) == []


def test_integration_max_tracks_caps_written_files(fake):
    paths = [fake.track(f"T{i}.mp3") for i in range(3)]
    result = bridge.write(fake.cfg, paths, work_dir=fake.work, max_tracks=1)
    assert result.ok, result.error
    assert [f["status"] for f in result.files] == ["geschrieben", "nicht_geschrieben", "nicht_geschrieben"]


def test_integration_cancel_via_stop_file(fake, monkeypatch, kills):
    monkeypatch.setenv("FAKE_AUTOCUE_SLEEP_S", "0.25")
    paths = [fake.track(f"T{i}.mp3") for i in range(8)]
    progress = []
    result = bridge.write(fake.cfg, paths, work_dir=fake.work, on_progress=lambda n, t: progress.append(n),
                          cancel_check=lambda: len(progress) >= 2, stop_grace_s=30)
    assert kills == []  # autocue hat selbst angehalten
    assert (result.reason, result.exit_code, result.cancelled) == ("stopdatei", 1, True)
    statuses = [f["status"] for f in result.files]
    assert statuses[0] == "geschrieben" and statuses[-1] == "nicht_geschrieben"
    assert list(fake.work.iterdir()) == []


def test_integration_cancel_kills_after_the_grace(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_IGNORE_STOP", "1")
    monkeypatch.setenv("FAKE_AUTOCUE_SLEEP_S", "20")
    paths = [fake.track(f"T{i}.mp3") for i in range(3)]
    started = time.monotonic()
    result = bridge.write(fake.cfg, paths, work_dir=fake.work, cancel_check=lambda: True, stop_grace_s=0.5)
    assert time.monotonic() - started < 15
    assert (result.reason, result.cancelled, result.data) == ("abgebrochen", True, None)
    assert result.returncode is not None  # der Prozess ist wirklich beendet
    assert list(fake.work.iterdir()) == []


def test_integration_status_timeout(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_SLEEP_S", "20")
    result = bridge.status(fake.cfg, [fake.track("T.mp3")], work_dir=fake.work, timeout_s=0.5)
    assert (result.reason, result.timed_out) == ("zeitlimit", True)
    assert result.returncode is not None


def test_integration_missing_learning_commands_are_not_available(fake, monkeypatch):
    result = bridge.learning_state(fake.cfg, work_dir=fake.work)
    assert (result.ok, result.reason, result.exit_code, result.data) == (False, "nicht_verfuegbar", 2, None)
    assert bridge.learning_of(result) == {"state": "nicht_verfuegbar"}
    monkeypatch.setenv("FAKE_AUTOCUE_UNKNOWN", "status")
    assert bridge.status(fake.cfg, [], work_dir=fake.work).reason == "nicht_verfuegbar"
    assert list(fake.work.iterdir()) == []


def test_integration_learning_commands_when_autocue_has_them(fake, monkeypatch):
    learning = {"state": "bereit", "trusted_new": 37, "threshold": 100, "due": False, "pid": None, "last": None}
    monkeypatch.setenv("FAKE_AUTOCUE_COMMANDS", "status,vorschlag,zurueck,lernstand,lernen")
    monkeypatch.setenv("FAKE_AUTOCUE_LEARNING", json.dumps(learning))
    result = bridge.learning_state(fake.cfg, work_dir=fake.work)
    assert result.ok, result.error
    assert bridge.learning_of(result) == learning
    status = bridge.status(fake.cfg, [], work_dir=fake.work)
    assert bridge.learning_of(status) == learning
    started = bridge.launch_learning(fake.cfg, work_dir=fake.work)
    assert (started.ok, started.reason) == (True, "ok"), started.error
    monkeypatch.setenv("FAKE_AUTOCUE_LERNEN_REASON", "gpu_belegt")
    declined = bridge.launch_learning(fake.cfg, work_dir=fake.work)
    assert (declined.ok, declined.reason) == (False, "gpu_belegt")
    assert list(fake.work.iterdir()) == []


def test_integration_learning_launch_is_not_available_yet(fake):
    result = bridge.launch_learning(fake.cfg, work_dir=fake.work)
    assert (result.ok, result.reason, result.data) == (False, "nicht_verfuegbar", None)


def test_integration_an_internal_autocue_error_is_an_error_not_a_cancel(fake, monkeypatch):
    """Echtes autocue bei einem Bug (z.B. torch fehlt): Dokument "abgebrochen",
    Exit 1, "Interner Fehler: ..." — ohne Abbruch von hier = Grund fehler."""
    monkeypatch.setenv("FAKE_AUTOCUE_CRASH", "vorschlag")
    result = bridge.write(fake.cfg, [fake.track("T.mp3")], work_dir=fake.work)
    assert (result.ok, result.reason, result.exit_code, result.cancelled) == (False, "fehler", 1, False)
    assert result.data is not None and result.data["reason"] == "abgebrochen"
    assert result.error.startswith("Interner Fehler: ModuleNotFoundError")
    assert bridge.status(fake.cfg, [], work_dir=fake.work).ok, "status laeuft weiter"
    assert list(fake.work.iterdir()) == []


def test_integration_tracks_outside_the_library_root_are_never_ready(fake, tmp_path):
    inside = fake.track("A - Innen.mp3")
    outside = tmp_path / "Elsewhere" / "B - Aussen.mp3"
    outside.parent.mkdir()
    outside.write_bytes(b"")
    result = bridge.status(fake.cfg, [inside, outside], work_dir=fake.work)
    assert [f["state"] for f in result.files] == ["bereit", "ausserhalb"]
    written = bridge.write(fake.cfg, [inside, outside], work_dir=fake.work)
    assert [f["status"] for f in written.files] == ["geschrieben", "ausserhalb"]


def test_integration_serato_starting_during_an_undo(fake, monkeypatch):
    """Wie beim Setzen prueft autocue Serato vor jedem Ersetzen auch beim
    Entfernen: was schon zurueckgenommen ist, bleibt es; der Rest nicht."""
    paths = [fake.track(f"T{i}.mp3") for i in range(3)]
    written = bridge.write(fake.cfg, paths, work_dir=fake.work)
    assert written.ok, written.error
    monkeypatch.setenv("FAKE_AUTOCUE_SERATO_AFTER", "1")
    result = bridge.undo(fake.cfg, written.data["run"], work_dir=fake.work)
    assert (result.reason, result.exit_code) == ("serato_laeuft", 3)
    assert [f["result"] for f in result.files] == ["cues_zurueck"]
    monkeypatch.delenv("FAKE_AUTOCUE_SERATO_AFTER")
    states = [f["state"] for f in bridge.status(fake.cfg, paths, work_dir=fake.work).files]
    assert states == ["schon_bearbeitet", "hat_cues", "hat_cues"]


def test_integration_a_second_concurrent_write_finds_the_lock_busy(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_SLEEP_S", "1.5")
    first_paths = [fake.track("A.mp3")]
    results = {}
    holding = threading.Event()  # erster Fortschritt = Sperre gehalten, schlaeft im Track
    worker = threading.Thread(target=lambda: results.setdefault(
        "first", bridge.write(fake.cfg, first_paths, work_dir=fake.work,
                              on_progress=lambda n, t: holding.set())))
    worker.start()
    assert holding.wait(20)
    second = bridge.write(fake.cfg, [fake.track("B.mp3")], work_dir=fake.work)
    worker.join(30)
    assert results["first"].ok, results["first"].error
    assert (second.ok, second.reason, second.exit_code) == (False, "sperre_belegt", 5)


@pytest.mark.parametrize("env, reason, code", [
    ({"FAKE_AUTOCUE_SERATO": "1"}, "serato_laeuft", 3),
    ({"FAKE_AUTOCUE_NO_MODEL": "1"}, "kein_modell", 4),
    ({"FAKE_AUTOCUE_REASON": "sperre_belegt"}, "sperre_belegt", 5),
    ({"FAKE_AUTOCUE_EXIT": "6"}, "ledger_fehler", 6),
    ({"FAKE_AUTOCUE_EXIT": "7"}, "maschine_nicht_freigegeben", 7),
    ({"FAKE_AUTOCUE_DOCUMENT": "schema2"}, "version", 0),
    ({"FAKE_AUTOCUE_DOCUMENT": "invalid"}, "fehler", 0),
    ({"FAKE_AUTOCUE_DOCUMENT": "none", "FAKE_AUTOCUE_EXIT": "1"}, "fehler", 1),
    ({"FAKE_AUTOCUE_DOCUMENT": "none", "FAKE_AUTOCUE_EXIT": "2"}, "nicht_verfuegbar", 2),
])
def test_integration_early_exits_and_broken_documents(fake, monkeypatch, env, reason, code):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    result = bridge.write(fake.cfg, [fake.track("T.mp3")], work_dir=fake.work)
    assert (result.ok, result.reason, result.exit_code) == (False, reason, code)
    assert result.error
    assert list(fake.work.iterdir()) == []


def test_integration_serato_starting_mid_batch(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_SERATO_AFTER", "1")
    paths = [fake.track(f"T{i}.mp3") for i in range(3)]
    result = bridge.write(fake.cfg, paths, work_dir=fake.work)
    assert (result.reason, result.exit_code) == ("serato_laeuft", 3)
    assert [f["status"] for f in result.files] == ["geschrieben", "nicht_geschrieben", "nicht_geschrieben"]
    assert result.data["serato"]["running"] is True
    assert result.data["undo"]["run"] == result.data["run"]  # das Geschriebene bleibt zuruecknehmbar


# ---- status --mit-ledger (Modul Auto-Cue, Vertrag "status")


def test_integration_mit_ledger_appends_every_tool_track_after_the_listed_files(fake):
    listed = fake.track("A - Gelistet.mp3")
    ledger_only = fake.track("B - Nur Ledger.mp3")
    gone = fake.track("C - Geloescht.mp3")
    new = fake.track("D - Neu.mp3")
    written = bridge.write(fake.cfg, [listed, ledger_only, gone], work_dir=fake.work)
    assert written.ok, written.error
    gone.unlink()
    progress = []
    result = bridge.status(fake.cfg, [new, listed], work_dir=fake.work, with_ledger=True,
                           on_progress=lambda n, t: progress.append((n, t)))
    assert result.ok, result.error
    # Erst die Liste (ein gelisteter Tool-Track bleibt "liste" und kommt nicht doppelt), dann der Ledger.
    assert [(f["path"], f["source"]) for f in result.files] == [
        (str(new), "liste"), (str(listed), "liste"), (str(ledger_only), "ledger"), (str(gone), "ledger")]
    by_path = {f["path"]: f for f in result.files}
    assert (by_path[str(ledger_only)]["state"], by_path[str(ledger_only)]["provenance"]) == ("hat_cues", "tool")
    assert by_path[str(ledger_only)]["tool"]["run"] == written.data["run"]
    assert by_path[str(gone)]["state"] == "fehlt" and by_path[str(gone)]["exists"] is False
    assert by_path[str(gone)]["tool"]["status"] == "fehlt"
    assert result.counts == {"bereit": 1, "hat_cues": 2, "fehlt": 1}  # counts zaehlen alle Eintraege
    assert progress[-1] == (4, 4)
    assert "--mit-ledger" in result.data["fake"]["argv"]

    plain = bridge.status(fake.cfg, [new, listed], work_dir=fake.work)
    assert [f["path"] for f in plain.files] == [str(new), str(listed)]
    assert not any("source" in f for f in plain.files), "ohne die Option bleibt das Dokument wie es war"
    if os.name == "nt":  # Gross/Klein: derselbe Track, nur anders geschrieben, kommt nicht doppelt
        again = bridge.status(fake.cfg, [str(listed).upper()], work_dir=fake.work, with_ledger=True)
        assert [f["source"] for f in again.files] == ["liste", "ledger", "ledger"]


def test_integration_mit_ledger_lists_every_run_and_works_without_a_list(fake):
    track = fake.track("A.mp3")
    written = bridge.write(fake.cfg, [track], work_dir=fake.work)
    assert written.ok, written.error
    ledger_file = fake.library.parent / "state" / "fake_ledger.json"
    data = json.loads(ledger_file.read_text(encoding="utf-8"))
    for i in range(6):  # sechs aeltere Laeufe davor
        data["runs"].insert(0, {"run": f"20261101-00000{i}", "finished_at": f"2026-11-01T00:00:0{i}+00:00",
                                "origin": "backfill", "paths": []})
    ledger_file.write_text(json.dumps(data), encoding="utf-8")
    full = bridge.status(fake.cfg, [], work_dir=fake.work, with_ledger=True)
    assert full.ok, full.error
    assert len(full.data["runs"]) == 7
    assert full.data["runs"][0]["run"] == written.data["run"]  # juengster zuerst
    assert [(f["path"], f["source"]) for f in full.files] == [(str(track), "ledger")]
    capped = bridge.status(fake.cfg, [], work_dir=fake.work)
    assert len(capped.data["runs"]) == 5 and capped.files == []


def test_integration_an_older_autocue_without_mit_ledger_answers_not_available(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_OLD_STATUS", "1")
    track = fake.track("A.mp3")
    result = bridge.status(fake.cfg, [track], work_dir=fake.work, with_ledger=True)
    assert (result.ok, result.reason, result.data, result.returncode) == (False, "nicht_verfuegbar", None, 2)
    plain = bridge.status(fake.cfg, [track], work_dir=fake.work)
    assert plain.ok, plain.error
    assert [f["state"] for f in plain.files] == ["bereit"]
    assert list(fake.work.iterdir()) == []
