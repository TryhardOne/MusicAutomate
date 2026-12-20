"""The owner file (paths.read_owner; MusicAutomate reads the same file by the same rules).

The owner's values (ALLOWED_MACHINES, LEGACY_ROOT, DEFAULT_LIBRARY_ROOT, OWNER_EXCLUDED_FOLDERS) are no
part of the code: they lie in <repository>/besitzer.lokal.json, which only the owner's computers have. No
test reads that file: tests/conftest.py names a neutral one (AUTOCUE_OWNER_FILE), and every
subprocess started outside test mode gets AUTOCUE_OWNER_FILE=off.

- the shared cases (owner_file_cases.json, also run by MusicAutomate's tests) through read_owner;
- which file counts (owner_file) and the template besitzer.beispiel.json;
- without an owner: resolve, music_folders, the protected folders of tagwrite and the check
  fremd_beschrieben of einrichten;
- real runs: a broken file ends every command with exit 6 (also in test mode); outside test
  mode a missing file ends every command with exit 6 on a computer holding an old autocue
  folder, and leaves a foreign computer a foreign one (exit 7 for writing);
- a lint: every test that drops PYTEST_* and starts a subprocess sets AUTOCUE_OWNER_FILE.
"""

import ast
import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import conftest
from autocue import paths, tagwrite
from autocue.commands import einrichten
from test_grundlage import _child, _child_env, code_snapshot, write_setup_file

CASES_FILE = Path(__file__).resolve().parent / "owner_file_cases.json"
CASES = json.loads(CASES_FILE.read_text(encoding="utf-8"))
TEMPLATE = paths.PROJECT_ROOT.parent / "besitzer.beispiel.json"


def write_case(case: dict, folder: Path) -> Path:
    """The file of one case of owner_file_cases.json in folder (not created for "fehlt")."""
    path = folder / "besitzer.json"
    base = copy.deepcopy(CASES["base"])
    special = case.get("special")
    if special == "fehlt":
        return path
    if special == "ordner":
        path.mkdir()
        return path
    if special == "gross":
        base["_fuellung"] = "x" * (paths.OWNER_MAX_BYTES + 1)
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


# ----------------------------------------------------------------------------- read_owner


@pytest.mark.parametrize("case", CASES["cases"], ids=[case["name"] for case in CASES["cases"]])
def test_the_shared_cases(case, tmp_path):
    found = paths.read_owner(write_case(case, tmp_path))
    assert found.state == case["state"], found.problem
    if found.state == paths.OWNER_PRESENT:
        assert found.problem is None and isinstance(found.allowed_machines, tuple)
        assert isinstance(found.legacy_root, Path) and isinstance(found.default_library_root, Path)
        assert isinstance(found.excluded_folders, tuple)
    else:  # never a part of the values
        assert (found.allowed_machines, found.legacy_root, found.default_library_root) == ((), None, None)
        assert found.excluded_folders == ()
        assert (found.problem is None) == (found.state == paths.OWNER_MISSING)


def test_the_cases_cover_every_state_and_every_key():
    states = {case["state"] for case in CASES["cases"]}
    assert states == {paths.OWNER_PRESENT, paths.OWNER_MISSING, paths.OWNER_BROKEN}
    dropped = {key for case in CASES["cases"] for key in case.get("drop", ())}
    assert set(paths.OWNER_KEYS) <= dropped
    assert set(CASES["base"]) - {"_hinweis"} == set(paths.OWNER_KEYS)


def test_a_valid_file_gives_the_values_as_written(tmp_path):
    found = paths.read_owner(write_case({"name": "gueltig"}, tmp_path))
    assert found.allowed_machines == ("STUDIOPC",)
    assert found.legacy_root == Path("C:/Users/Studio/Tools/autocue")
    assert found.default_library_root == Path("C:/Users/Studio/Music/Library")
    assert found.excluded_folders == ("Eigenbau",)
    found = paths.read_owner(write_case({"name": "zwei", "set": {"OWNER_EXCLUDED_FOLDERS": ["A b", "c"]}}, tmp_path))
    assert found.excluded_folders == ("A b", "c")  # as written, in that order


def test_the_template_is_valid_and_neutral():
    found = paths.read_owner(TEMPLATE)
    assert found.state == paths.OWNER_PRESENT, found.problem
    assert found.allowed_machines == (conftest.TEST_MACHINE,)
    assert (found.legacy_root, found.default_library_root) == (conftest.TEST_LEGACY_ROOT, conftest.TEST_LIBRARY_ROOT)
    assert found.excluded_folders == conftest.TEST_OWNER_FOLDERS


def test_under_test_the_values_come_from_the_neutral_test_file():
    assert paths.OWNER_STATE == paths.OWNER_PRESENT and paths.OWNER_PROBLEM is None
    assert paths.ALLOWED_MACHINES == (conftest.TEST_MACHINE,)
    assert (paths.LEGACY_ROOT, paths.DEFAULT_LIBRARY_ROOT) == (conftest.TEST_LEGACY_ROOT, conftest.TEST_LIBRARY_ROOT)
    assert paths.OWNER_EXCLUDED_FOLDERS == conftest.TEST_OWNER_FOLDERS


# ----------------------------------------------------------------------------- which file


def test_which_owner_file_counts(tmp_path):
    real = paths.PROJECT_ROOT.parent / paths.OWNER_FILE_NAME
    given = str(tmp_path / "x.json")
    for test in (True, False):
        assert paths.owner_file({paths.OWNER_ENV: "off"}, test=test) is None
        assert paths.owner_file({paths.OWNER_ENV: " OFF "}, test=test) is None
    assert paths.owner_file({}, test=True) is None  # test mode without the variable: none, never the real one
    assert paths.owner_file({paths.OWNER_ENV: given}, test=True) == Path(given)
    assert paths.owner_file({}, test=False) == real
    assert paths.owner_file({paths.OWNER_ENV: given}, test=False) == real  # a path grants nothing outside test mode


def test_the_owner_file_lies_outside_the_code_folder_and_is_ignored_by_git():
    real = paths.PROJECT_ROOT.parent / paths.OWNER_FILE_NAME
    assert not paths.is_inside(real, paths.PROJECT_ROOT)
    ignore = (paths.PROJECT_ROOT.parent / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/besitzer.lokal*" in ignore  # also conflict copies of sync services (besitzer.lokal-<computer>.json)
    assert "besitzer.lokal*" in ignore  # and in every subfolder


# ----------------------------------------------------------------------------- without an owner


@pytest.fixture
def no_owner(monkeypatch):
    """paths as without an owner file (a foreign computer)."""
    monkeypatch.setattr(paths, "ALLOWED_MACHINES", ())
    monkeypatch.setattr(paths, "LEGACY_ROOT", None)
    monkeypatch.setattr(paths, "DEFAULT_LIBRARY_ROOT", None)


def test_resolve_without_an_owner_has_no_allowed_computer_no_old_folder_no_old_default(tmp_path, no_owner):
    legacy = tmp_path / "alt"
    legacy.mkdir()
    for kwargs in ({}, {"legacy_root": legacy}):
        found = paths.resolve({"LOCALAPPDATA": str(tmp_path / "Local"), "COMPUTERNAME": conftest.TEST_MACHINE},
                              test_mode=False, **kwargs)
        assert (found.data_source, found.problem) == (paths.DATA_FROM_STATE, None)
        assert found.data_root == tmp_path / "Local" / "autocue"
        assert (found.library_root, found.library_source) == (None, None)


def test_resolve_reads_the_old_folder_of_the_module_at_call_time(tmp_path, monkeypatch):
    legacy = tmp_path / "Tools" / "autocue"
    legacy.mkdir(parents=True)
    monkeypatch.setattr(paths, "LEGACY_ROOT", legacy)
    found = paths.resolve({"LOCALAPPDATA": str(tmp_path / "Local"), "COMPUTERNAME": conftest.TEST_MACHINE},
                          test_mode=False)
    assert (found.data_root, found.data_source) == (legacy, paths.DATA_FROM_LEGACY)


def test_music_folders_without_an_owner(tmp_path, no_owner):
    assert paths.music_folders(None, None) == []
    library = tmp_path / "Musik" / "Library"
    assert paths.music_folders(library, paths.LIBRARY_FROM_SETUP) == [library.resolve()]


def test_the_protected_folders_of_tagwrite_without_an_owner(tmp_path, no_owner, monkeypatch):
    monkeypatch.setattr(paths, "LIBRARY_ROOT", None)
    assert tagwrite._music_root() is None
    assert tagwrite._protected_roots() == () and tagwrite._real_roots() == ()
    assert not tagwrite._in_library(tmp_path / "a.mp3")
    monkeypatch.setattr(paths, "LIBRARY_ROOT", tmp_path / "lib")
    assert tagwrite._protected_roots() == (tmp_path / "lib",)
    assert tagwrite._in_library(tmp_path / "lib" / "a.mp3")


def test_fremd_beschrieben_needs_an_owner(tmp_path, monkeypatch):
    owner = tmp_path / "owner" / "Library"
    owner.mkdir(parents=True)
    monkeypatch.setenv("AUTOCUE_MACHINE", "DJ-LAPTOP")
    monkeypatch.setattr(paths, "DEFAULT_LIBRARY_ROOT", owner)
    assert einrichten.library_problem(owner, None)[0] == einrichten.FREMD
    monkeypatch.setattr(paths, "DEFAULT_LIBRARY_ROOT", None)
    monkeypatch.setattr(paths, "ALLOWED_MACHINES", ())
    assert einrichten.library_problem(owner, None) is None  # no owner's library known: nothing to keep out


# ----------------------------------------------------------------------------- real runs


def _test_mode_env(tmp_path: Path, owner: str | None) -> dict[str, str]:
    """A subprocess in test mode (PYTEST_CURRENT_TEST kept) with the owner file owner (None: no variable)."""
    env = {k: v for k, v in os.environ.items() if k != paths.OWNER_ENV}
    env |= {"PYTHONPATH": str(paths.PROJECT_ROOT), "PYTHONDONTWRITEBYTECODE": "1",
            paths.STATE_ENV: str(tmp_path / "state")}
    if owner is not None:
        env[paths.OWNER_ENV] = owner
    return env


def test_a_broken_owner_file_ends_every_command_with_exit_6_also_in_test_mode(tmp_path):
    before = code_snapshot()
    broken = tmp_path / "besitzer.json"
    broken.write_text("{kaputt", encoding="utf-8")
    env = _test_mode_env(tmp_path, str(broken))
    for command, *args in (("status",), ("einrichten", "--library", str(tmp_path / "Musik")), ("modell",)):
        ergebnis = tmp_path / f"{command}.ergebnis.json"
        done = _child(tmp_path, env, command, *args, "--ergebnis", str(ergebnis))
        document = json.loads(ergebnis.read_text(encoding="utf-8"))
        assert (done.returncode, document["reason"]) == (6, "ledger_fehler"), done.stderr
        assert str(broken) in document["message"] and "unbrauchbar" in document["message"]
    assert not (tmp_path / "state").exists()  # nothing created
    assert code_snapshot() == before


def test_in_test_mode_without_the_variable_there_is_no_owner(tmp_path):
    probe = subprocess.run([sys.executable, "-P", "-B", "-c",
                            "from autocue import paths; print(repr((paths.test_mode(), paths.OWNER_STATE, "
                            "paths._OWNER.path, paths.DEFAULT_LIBRARY_ROOT)))"],
                           cwd=tmp_path, env=_test_mode_env(tmp_path, None), capture_output=True, text=True,
                           timeout=120)
    assert probe.returncode == 0, probe.stderr
    assert ast.literal_eval(probe.stdout.strip()) == (True, "fehlt", None, None)


def _old_folder_home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "Tools" / "autocue").mkdir(parents=True)
    return home


def test_without_an_owner_file_an_old_autocue_folder_stops_every_command(tmp_path):
    """Outside test mode, the owner's computer before his file arrived (an old autocue folder in the user
    folder): every command ends with exit 6, also einrichten, and a setup file of this computer is not used."""
    before = code_snapshot()
    _old_folder_home(tmp_path)
    write_setup_file(tmp_path / "Local" / "autocue", "DJ-LAPTOP", tmp_path / "Musik")
    (tmp_path / "Musik").mkdir()
    track = tmp_path / "Musik" / "a.mp3"
    track.write_bytes(b"")
    env = _child_env(tmp_path, COMPUTERNAME="DJ-LAPTOP")
    assert env[paths.OWNER_ENV] == "off" and env["HOME"] == env["USERPROFILE"] == str(tmp_path / "home")
    for command, *args in (("status", str(track)), ("vorschlag", str(track), "--schreiben"),
                           ("einrichten", "--library", str(tmp_path / "Musik"))):
        ergebnis = tmp_path / f"{command}.ergebnis.json"
        done = _child(tmp_path, env, command, *args, "--ergebnis", str(ergebnis))
        document = json.loads(ergebnis.read_text(encoding="utf-8"))
        assert (done.returncode, document["reason"]) == (6, "ledger_fehler"), done.stderr
        assert "Besitzerdatei" in document["message"] and "alte autocue-Ordner" in document["message"]
    assert not (tmp_path / "Local" / "autocue" / "ledger").exists()
    assert code_snapshot() == before


def test_without_an_owner_file_and_old_folder_a_computer_stays_a_foreign_one(tmp_path):
    env = _child_env(tmp_path, COMPUTERNAME="DJ-LAPTOP")
    track = tmp_path / "musik" / "a.mp3"
    track.parent.mkdir()
    track.write_bytes(b"")
    status_file = tmp_path / "status.ergebnis.json"
    done = _child(tmp_path, env, "status", str(track), "--ergebnis", str(status_file))
    assert done.returncode == 0 and json.loads(status_file.read_text(encoding="utf-8"))["reason"] == "ok", done.stderr
    write_file = tmp_path / "vorschlag.ergebnis.json"
    done = _child(tmp_path, env, "vorschlag", str(track), "--schreiben", "--ergebnis", str(write_file))
    assert done.returncode == 7
    assert json.loads(write_file.read_text(encoding="utf-8"))["reason"] == "maschine_nicht_freigegeben"


def test_owner_guard_folders_name_the_user_folders(tmp_path):
    found = paths.owner_guard_folders({"USERPROFILE": str(tmp_path / "a"), "HOME": str(tmp_path / "b")})
    assert found[:2] == [tmp_path / "a" / "Tools" / "autocue", tmp_path / "b" / "Tools" / "autocue"]
    owner = paths.Owner(paths.OWNER_MISSING, None)
    assert paths.owner_problem(owner, {"USERPROFILE": str(tmp_path / "a"), "HOME": str(tmp_path / "a")}, test=True) is None
    (tmp_path / "a" / "Tools" / "autocue").mkdir(parents=True)
    assert paths.owner_problem(owner, {"USERPROFILE": str(tmp_path / "a")}, test=True) is None  # never in test mode
    assert "alte autocue-Ordner" in paths.owner_problem(owner, {"USERPROFILE": str(tmp_path / "a")}, test=False)
    present = paths.read_owner(TEMPLATE)
    assert paths.owner_problem(present, {"USERPROFILE": str(tmp_path / "a")}, test=False) is None


# ----------------------------------------------------------------------------- lint

_DROPS_PYTEST = re.compile(r"""delenv\(\s*["']PYTEST_|pop\(\s*["']PYTEST_|startswith\([^)]*["']PYTEST_|"""
                           r"""del\s+[\w.]+\[\s*["']PYTEST_""")
_SUBPROCESS = re.compile(r"\bsubprocess\b|\bPopen\b|\b_child\(")


def test_every_test_that_leaves_test_mode_for_a_subprocess_sets_the_owner_file():
    """A subprocess without PYTEST_CURRENT_TEST is outside test mode and would read the real owner file:
    every test module (and every function) that drops PYTEST_* and starts a subprocess names AUTOCUE_OWNER_FILE."""
    folder = Path(__file__).resolve().parent
    problems = []
    for path in sorted(folder.glob("*.py")):
        if path.name == Path(__file__).name:
            continue
        text = path.read_text(encoding="utf-8")
        if not (_DROPS_PYTEST.search(text) and _SUBPROCESS.search(text)):
            continue
        if paths.OWNER_ENV not in text:
            problems.append(path.name)
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = ast.get_source_segment(text, node) or ""
                if _DROPS_PYTEST.search(body) and _SUBPROCESS.search(body) and paths.OWNER_ENV not in body:
                    problems.append(f"{path.name}:{node.lineno}")
    assert problems == []
