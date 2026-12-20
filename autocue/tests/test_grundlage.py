"""Tests of the groundwork for other users' machines.

The setup file (autocue.settings), where data and library come from (paths.resolve, the
rules evaluated once at import), "no library", the protected folders, the registry without a
factory model, the envelope fields "setup" and "features", the platform override for tests,
the new reasons and the bar numbers people read. The owner's machine (STUDIOPC) is checked to
resolve exactly the old layout (everything stays as it was). Subprocess runs use a state folder under
tmp_path and never the real one; the code folder is compared before and after.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

import conftest
from autocue import cli, commands, paths, registry, settings, state, tagwrite
from autocue.commands import _common, register_all
from autocue.decode import DecodeParams
from autocue.evaluate import PredCue
from autocue.state import MACHINE_ENV, MachineNotAllowed
from fake_cue_model import write_production

V1 = "v-20270301-0310"
FACTORY_META = {"created": "2026-11-16T02:00:00", "n_train_tracks": 2500}


def code_snapshot() -> dict[str, tuple[int, int]]:
    """Every file of the code folder with size and mtime (caches of the test run left out)."""
    return {
        p.relative_to(paths.PROJECT_ROOT).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(paths.PROJECT_ROOT.rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts
    }


def write_setup_file(folder: Path, machine: str, library: Path | str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / settings.SETUP_FILE
    path.write_text(json.dumps({"schema": settings.SETUP_SCHEMA, "machine": machine, "library_root": str(library),
                                "created": "2026-12-04T10:00:00+01:00", "updated": "2026-12-04T10:00:00+01:00"}),
                    encoding="utf-8")
    return path


def run_status(tmp_path: Path, *extra: str) -> tuple[int, dict]:
    ergebnis = tmp_path / "status.ergebnis.json"
    code = cli.main(["status", *extra, "--ergebnis", str(ergebnis)], serato_check=list)
    return code, json.loads(ergebnis.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------- A0 takeover


def test_the_einrichtung_contract_lies_in_docs():
    text = (paths.PROJECT_ROOT / "docs" / "contract_autocue_ma_einrichtung.md").read_text(encoding="utf-8")
    assert text.startswith("# autocue-ma/1 – Ergänzung: Einrichtung und Lernen\n")
    assert "## 10. Taktnummern" in text and "\r\n" not in text


def test_the_launcher_runs_python_without_pyc_and_names_exit_8():
    raw = (paths.PROJECT_ROOT / "autocue.cmd").read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n")  # CRLF everywhere
    text = raw.decode("ascii")
    assert "python -P -B -m autocue %*\r\n" in text
    assert re.search(r"\b8 Vorbedingung", text)  # exit 8 listed with the others
    assert not re.search(r"[A-Za-z]:[\\/]+Users[\\/]", text, re.IGNORECASE)  # no user folder of anybody


def test_decode_defaults_come_from_the_resource():
    from autocue import decode

    data = json.loads((paths.PROJECT_ROOT / "autocue" / "resources" / "decode_defaults.json").read_text(encoding="utf-8"))
    assert decode.load_default_params() == DecodeParams(**data["params"])


# ----------------------------------------------------------------------------- A1.1 setup file and gate


def test_read_setup_without_a_file_is_not_set_up(state_dir):
    assert settings.read_setup() == (None, None)
    assert not state_dir.exists()


def test_write_setup_then_read_and_a_second_write_keeps_created(state_dir, tmp_path, monkeypatch):
    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    before = code_snapshot()
    first, previous = settings.write_setup(tmp_path / "Musik" / "Library")
    assert previous is None and first.machine == "DJ-LAPTOP"
    assert first.library_root == (tmp_path / "Musik" / "Library") and first.created == first.updated
    data = json.loads((state_dir / settings.SETUP_FILE).read_text(encoding="utf-8"))
    assert list(data) == ["schema", "machine", "library_root", "created", "updated"]
    assert data["schema"] == "autocue-einrichtung/1"
    read, warning = settings.read_setup()
    assert warning is None and read == first
    second, previous = settings.write_setup(tmp_path / "Andere")
    assert previous == tmp_path / "Musik" / "Library" and second.created == first.created
    assert second.library_root == tmp_path / "Andere"
    assert sorted(p.name for p in state_dir.iterdir()) == [settings.SETUP_FILE]  # no temporary file left
    assert code_snapshot() == before


@pytest.mark.parametrize(
    "content",
    ["{kaputt", "[]", json.dumps({"schema": "autocue-einrichtung/2", "machine": "DJ-LAPTOP", "library_root": "D:/M",
                                  "created": "x", "updated": "x"}),
     json.dumps({"schema": "autocue-einrichtung/1", "machine": "DJ-LAPTOP", "library_root": "",
                 "created": "x", "updated": "x"})],
    ids=["kein-json", "keine-map", "anderes-schema", "leere-library"],
)
def test_an_unusable_setup_file_means_not_set_up_with_a_warning(state_dir, monkeypatch, content):
    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    state_dir.mkdir()
    (state_dir / settings.SETUP_FILE).write_text(content, encoding="utf-8")
    setup, warning = settings.read_setup()
    assert setup is None and "einrichtung.json" in warning and "nicht eingerichtet" in warning
    assert not state.machine_allowed()


@pytest.mark.parametrize("library", ["D:/Musik\u0000Lib", "Musik", "./Musik/Library"], ids=["nul", "relativ", "punkt"])
def test_a_setup_library_that_is_no_absolute_path_means_not_set_up(state_dir, monkeypatch, library, tmp_path):
    """A library with NUL makes Path.resolve raise ValueError; a relative one depends on the caller's cwd."""
    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    write_setup_file(state_dir, "DJ-LAPTOP", library)
    setup, warning = settings.read_setup()
    assert setup is None and "library_root" in warning and "nicht eingerichtet" in warning
    assert not state.machine_allowed()
    found = paths.resolve(_env(tmp_path, AUTOCUE_MACHINE="DJ-LAPTOP", AUTOCUE_STATE_DIR=str(state_dir)), test_mode=True)
    assert (found.library_root, found.library_source) == (None, None)


def test_a_copied_setup_file_of_another_machine_allows_nothing(state_dir, monkeypatch, tmp_path):
    write_setup_file(state_dir, "ANDERER-PC", tmp_path / "Library")
    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    setup, warning = settings.read_setup()
    assert setup is None and "ANDERER-PC" in warning
    assert not state.machine_allowed()
    with pytest.raises(MachineNotAllowed, match="nicht eingerichtet"):
        state.require_machine()


def test_the_own_setup_file_opens_the_gate_at_run_time(state_dir, monkeypatch, tmp_path):
    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    assert not state.machine_allowed()
    write_setup_file(state_dir, "DJ-LAPTOP", tmp_path / "Library")
    assert state.machine_allowed()  # read per call: no restart needed
    state.require_machine()


def test_allowed_machines_never_read_the_setup_file(state_dir, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("einrichtung.json darf auf STUDIOPC nicht gelesen werden")

    state_dir.mkdir()
    (state_dir / settings.SETUP_FILE).write_text("{kaputt", encoding="utf-8")
    monkeypatch.setattr(settings, "read_setup", refuse)
    assert state.machine_allowed()


def test_the_refusal_text_says_not_set_up(monkeypatch):
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    with pytest.raises(MachineNotAllowed) as caught:
        state.require_machine()
    text = str(caught.value)
    assert "LAPTOP" in text and "nicht eingerichtet" in text and "Auto-Cue einrichten" in text
    assert "freigegeben: STUDIOPC" not in text


# ----------------------------------------------------------------------------- A1.2 data root and library


def _env(tmp_path: Path, **values: str) -> dict[str, str]:
    return {"LOCALAPPDATA": str(tmp_path / "Local"), **values}


def test_rule_1_the_data_variable_wins_everywhere(tmp_path):
    for test_mode in (True, False):
        found = paths.resolve(_env(tmp_path, AUTOCUE_DATA_DIR=str(tmp_path / "daten"), AUTOCUE_STATE_DIR=str(tmp_path / "s"),
                                   COMPUTERNAME="STUDIOPC"), test_mode=test_mode)
        assert found.data_root == tmp_path / "daten" and found.problem is None


def test_rule_2_under_test_the_state_variable_and_without_it_an_error(tmp_path):
    found = paths.resolve(_env(tmp_path, AUTOCUE_STATE_DIR=str(tmp_path / "s"), AUTOCUE_MACHINE="STUDIOPC"),
                          test_mode=True, legacy_root=tmp_path / "alt")
    assert found.data_root == tmp_path / "s" and found.problem is None
    (tmp_path / "alt").mkdir()  # an existing old folder changes nothing under test
    assert paths.resolve(_env(tmp_path, AUTOCUE_STATE_DIR=str(tmp_path / "s"), AUTOCUE_MACHINE="STUDIOPC"),
                         test_mode=True, legacy_root=tmp_path / "alt").data_root == tmp_path / "s"
    with pytest.raises(paths.StateError, match="AUTOCUE_STATE_DIR"):
        paths.resolve(_env(tmp_path, AUTOCUE_MACHINE="STUDIOPC"), test_mode=True)


def test_rule_3_the_owner_with_the_default_state_folder_keeps_the_old_folder(tmp_path):
    legacy = tmp_path / "Tools" / "autocue"
    legacy.mkdir(parents=True)
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="StudioPC"), test_mode=False, legacy_root=legacy)
    assert found.data_root == legacy and found.data_source == "altordner" and found.problem is None
    named = paths.resolve(_env(tmp_path, COMPUTERNAME="STUDIOPC", AUTOCUE_STATE_DIR=str(tmp_path / "Local" / "autocue")),
                          test_mode=False, legacy_root=legacy)
    assert named.data_root == legacy  # the default state folder, named explicitly


def test_rule_3_a_missing_old_folder_is_an_error_not_rule_4(tmp_path):
    legacy = tmp_path / "Tools" / "autocue"
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="STUDIOPC"), test_mode=False, legacy_root=legacy)
    assert found.data_root == legacy
    assert found.problem is not None and "Datenordner" in found.problem and "fehlt" in found.problem


def test_rule_3_not_with_a_scratch_state_folder(tmp_path):
    legacy = tmp_path / "Tools" / "autocue"
    legacy.mkdir(parents=True)
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="STUDIOPC", AUTOCUE_STATE_DIR=str(tmp_path / "scratch")),
                          test_mode=False, legacy_root=legacy)
    assert found.data_root == tmp_path / "scratch" and found.problem is None


def test_rule_4_other_machines_keep_their_data_in_the_state_folder(tmp_path):
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="DJ-LAPTOP"), test_mode=False, legacy_root=tmp_path / "alt")
    assert found.data_root == tmp_path / "Local" / "autocue" and found.problem is None
    layout = paths.layout(found.data_root)
    assert layout["DATA_DIR"] == tmp_path / "Local" / "autocue" / "data"
    assert layout["MODELS_DIR"] == tmp_path / "Local" / "autocue" / "models"


def test_a_data_root_in_the_code_folder_is_a_problem(tmp_path):
    inside = paths.PROJECT_ROOT / "data-probe-never-created"
    for env in (_env(tmp_path, AUTOCUE_DATA_DIR=str(inside), COMPUTERNAME="X"),
                _env(tmp_path, AUTOCUE_STATE_DIR=str(inside), COMPUTERNAME="X")):
        found = paths.resolve(env, test_mode=False)
        assert found.problem is not None and "Code-Ordner" in found.problem
    assert not inside.exists()


def test_the_library_comes_from_variable_setup_old_default_or_nothing(tmp_path):
    state_folder = tmp_path / "Local" / "autocue"
    write_setup_file(state_folder, "DJ-LAPTOP", tmp_path / "Musik")
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="DJ-LAPTOP", AUTOCUE_LIBRARY=str(tmp_path / "env")), test_mode=False)
    assert (found.library_root, found.library_source) == (tmp_path / "env", "umgebung")
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="DJ-LAPTOP"), test_mode=False)
    assert (found.library_root, found.library_source) == (tmp_path / "Musik", "einrichtung")
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="OTHER"), test_mode=False)  # the file is DJ-LAPTOP's
    assert (found.library_root, found.library_source) == (None, None)
    legacy = tmp_path / "alt"
    legacy.mkdir()
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="STUDIOPC"), test_mode=False, legacy_root=legacy)
    assert (found.library_root, found.library_source) == (paths.DEFAULT_LIBRARY_ROOT, "altvorgabe")


def test_under_test_the_setup_file_is_read_only_from_the_explicit_state_folder(tmp_path):
    write_setup_file(tmp_path / "Local" / "autocue", "DJ-LAPTOP", tmp_path / "echt")  # the "real" one
    write_setup_file(tmp_path / "s", "DJ-LAPTOP", tmp_path / "test")
    found = paths.resolve(_env(tmp_path, AUTOCUE_MACHINE="DJ-LAPTOP", AUTOCUE_STATE_DIR=str(tmp_path / "s")), test_mode=True)
    assert (found.library_root, found.library_source) == (tmp_path / "test", "einrichtung")


def test_conftest_sets_the_variables_before_autocue_is_imported():
    assert conftest._session_state is not None
    assert paths.DATA_ROOT == conftest._session_state
    assert paths.DATA_DIR == conftest._session_state / "data"
    assert not paths.DATA_ROOT.is_relative_to(paths.PROJECT_ROOT)


def test_no_path_in_the_package_is_built_from_the_code_folder():
    allowed = {("paths.py", "PROJECT_ROOT = Path(__file__).resolve().parents[1]"),
               ("cli.py", 'LAUNCHER = PROJECT_ROOT / "autocue.cmd"'),
               # the training child runs with -P in its run folder: the package folder goes on PYTHONPATH
               ("lernen.py", "root = str(paths.PROJECT_ROOT)")}
    found = []
    for file in sorted((paths.PROJECT_ROOT / "autocue").rglob("*.py")):
        for line in file.read_text(encoding="utf-8").split("\n"):
            if "PROJECT_ROOT" in line and not line.lstrip().startswith(("#", '"', "PROJECT_ROOT:")):
                found.append((file.name, line.strip()))
    rest = [hit for hit in found if not any(hit[0] == name and hit[1].startswith(start) for name, start in allowed)]
    # what may remain: the import of the name in cli, the code-folder checks in paths and einrichten
    # (a library must not hold the code folder; nothing is built from it), the help text
    assert all(name in ("cli.py", "paths.py", "einrichten.py") for name, _ in rest), rest
    assert all("/" not in line or "autocue.cmd" in line for name, line in rest if name == "cli.py"), rest
    assert all("/" not in line for name, line in rest if name == "einrichten.py"), rest


def _child_env(tmp_path: Path, **values: str) -> dict[str, str]:
    """A real run outside pytest: no PYTEST_CURRENT_TEST, no AUTOCUE_* of this test.

    AUTOCUE_OWNER_FILE=off: outside test mode the child would otherwise read the real owner file of
    the repository (on the owner's computer); HOME and USERPROFILE: a user folder without an old
    autocue folder (paths.owner_guard_folders).
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AUTOCUE_", "PYTEST_"))}
    return env | {"PYTHONPATH": str(paths.PROJECT_ROOT), "PYTHONDONTWRITEBYTECODE": "1",
                  "LOCALAPPDATA": str(tmp_path / "Local"), "HOME": str(tmp_path / "home"),
                  "USERPROFILE": str(tmp_path / "home"), "AUTOCUE_OWNER_FILE": "off", **values}


def _child(tmp_path: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-P", "-B", "-m", "autocue", *args], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=120)


def test_a_data_root_in_the_code_folder_ends_every_command_with_exit_6(tmp_path):
    before = code_snapshot()
    inside = paths.PROJECT_ROOT / "data-probe-never-created"
    env = _child_env(tmp_path, COMPUTERNAME="DJ-LAPTOP", AUTOCUE_DATA_DIR=str(inside))
    for command, *args in (("status",), ("modell",), ("zurueck", "--lauf", "x"), ("restore", "--lauf", "x")):
        ergebnis = tmp_path / f"{command}.ergebnis.json"
        done = _child(tmp_path, env, command, *args, "--ergebnis", str(ergebnis))
        document = json.loads(ergebnis.read_text(encoding="utf-8"))
        assert done.returncode == 6 and document["reason"] == "ledger_fehler" and "Code-Ordner" in document["message"]
        canonical = "zurueck" if command == "restore" else command  # an alias has no format of its own
        assert document["format"] == f"autocue-{canonical}/1" and "setup" in document
    assert not inside.exists() and code_snapshot() == before


def test_a_missing_old_folder_ends_a_command_with_exit_6(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA_ROOT_PROBLEM", f"Datenordner {paths.LEGACY_ROOT} fehlt")
    code, document = run_status(tmp_path)
    assert code == 6 and document["reason"] == "ledger_fehler" and "fehlt" in document["message"]


# ----------------------------------------------------------------------------- A1.9 a foreign machine, really run


def test_a_foreign_machine_without_setup_reads_but_never_writes(tmp_path):
    before = code_snapshot()
    env = _child_env(tmp_path, COMPUTERNAME="DJ-LAPTOP")
    track = tmp_path / "musik" / "a.mp3"
    track.parent.mkdir()
    track.write_bytes(b"")
    status_file = tmp_path / "status.ergebnis.json"
    done = _child(tmp_path, env, "status", str(track), "--ergebnis", str(status_file))
    document = json.loads(status_file.read_text(encoding="utf-8"))
    assert done.returncode == 0 and document["reason"] == "ok", done.stderr
    assert document["setup"] == {"done": False, "machine": "DJ-LAPTOP", "machine_allowed": False, "library_root": None,
                                 "library_source": None, "protected": document["setup"]["protected"], "warning": None}
    assert document["model"] == {"available": False, "version": None, "created": None,
                                 "warning": document["model"]["warning"]} and document["model"]["warning"]
    assert document["files"][0]["state"] == "ausserhalb" and "setup/1" in document["features"]
    write_file = tmp_path / "vorschlag.ergebnis.json"
    done = _child(tmp_path, env, "vorschlag", str(track), "--schreiben", "--ergebnis", str(write_file))
    assert done.returncode == 7 and json.loads(write_file.read_text(encoding="utf-8"))["reason"] == "maschine_nicht_freigegeben"
    model_file = tmp_path / "modell.ergebnis.json"
    done = _child(tmp_path, env, "modell", "--liste", "--ergebnis", str(model_file))
    document = json.loads(model_file.read_text(encoding="utf-8"))
    assert done.returncode == 0 and document["versions"] == [] and document["current"] is None, done.stderr
    assert document["model"]["available"] is False and document["model"]["version"] is None
    assert not (tmp_path / "Local" / "autocue" / "ledger").exists()  # nothing appended anywhere
    assert code_snapshot() == before


def test_under_test_the_owners_computer_is_the_neutral_test_machine():
    """tests/conftest.py names the owner's computer neutrally (AUTOCUE_ALLOWED_MACHINES, test mode only):
    paths and every copy of ALLOWED_MACHINES (autocue.state, autocue.library) know only that name."""
    from autocue import library
    assert paths.ALLOWED_MACHINES == state.ALLOWED_MACHINES == library.ALLOWED_MACHINES == (conftest.TEST_MACHINE,)
    assert paths.OWNER_EXCLUDED_FOLDERS == library.OWNER_EXCLUDED_FOLDERS == conftest.TEST_OWNER_FOLDERS


def test_outside_test_mode_the_allowed_machines_switch_changes_nothing(tmp_path):
    """AUTOCUE_ALLOWED_MACHINES and a path in AUTOCUE_OWNER_FILE are honoured only in test mode: a real run
    (no pytest, no PYTEST_CURRENT_TEST) without an owner file has no allowed computer, no old folder, no
    old default library and no owner folders, and the test machine name stays a foreign computer. No owner value is written in
    autocue/paths.py (they come from the owner file)."""
    import ast
    source = ast.parse((paths.PROJECT_ROOT / "autocue" / "paths.py").read_text(encoding="utf-8"))
    owner_names = {"ALLOWED_MACHINES", "LEGACY_ROOT", "DEFAULT_LIBRARY_ROOT", "OWNER_EXCLUDED_FOLDERS"}
    for node in source.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(target, ast.Name) and target.id in owner_names for target in targets) and node.value is not None:
            literal = [n for n in ast.walk(node.value) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
            assert not literal, f"paths.py:{node.lineno} writes an owner value into the code"
    before = code_snapshot()
    probe_code = ("from autocue import paths, state; print(repr((paths.test_mode(), paths.OWNER_STATE, "
                  "paths.ALLOWED_MACHINES, state.ALLOWED_MACHINES, paths.LEGACY_ROOT, paths.DEFAULT_LIBRARY_ROOT, "
                  "paths.OWNER_EXCLUDED_FOLDERS)))")
    env = _child_env(tmp_path, COMPUTERNAME=conftest.TEST_MACHINE) | {paths.ALLOWED_ENV: conftest.TEST_MACHINE}
    probe = subprocess.run([sys.executable, "-P", "-B", "-c", probe_code], cwd=tmp_path, env=env,
                           capture_output=True, text=True, timeout=120)
    assert probe.returncode == 0, probe.stderr
    assert ast.literal_eval(probe.stdout.strip()) == (False, "fehlt", (), (), None, None, ())
    # a path in the variable grants nothing outside test mode: the file of the repository counts (not read here)
    chosen = paths.owner_file({paths.OWNER_ENV: str(conftest.TEST_OWNER_FILE)}, test=False)
    assert chosen == paths.PROJECT_ROOT.parent / paths.OWNER_FILE_NAME
    status_file = tmp_path / "status.ergebnis.json"
    done = _child(tmp_path, env, "status", "--ergebnis", str(status_file))
    setup = json.loads(status_file.read_text(encoding="utf-8"))["setup"]
    assert done.returncode == 0 and setup["machine"] == conftest.TEST_MACHINE, done.stderr
    assert setup["machine_allowed"] is False and setup["done"] is False and setup["library_source"] is None
    assert not (tmp_path / "Local" / "autocue" / "ledger").exists()
    assert code_snapshot() == before


@pytest.mark.parametrize("library", ["D:/Musik\u0000Lib", "Musik"], ids=["nul", "relativ"])
def test_an_unusable_setup_library_never_fails_the_argument_check(tmp_path, library):
    """Contract 0.2: an unusable einrichtung.json never turns --ergebnis into exit 2 without a document."""
    before = code_snapshot()
    env = _child_env(tmp_path, COMPUTERNAME="DJ-LAPTOP")
    write_setup_file(tmp_path / "Local" / "autocue", "DJ-LAPTOP", library)
    for command in ("status", "modell"):
        ergebnis = tmp_path / f"{command}.ergebnis.json"
        done = _child(tmp_path, env, command, "--ergebnis", str(ergebnis))
        assert done.returncode == 0 and ergebnis.is_file(), done.stderr
        setup = json.loads(ergebnis.read_text(encoding="utf-8"))["setup"]
        assert setup["done"] is False and setup["machine_allowed"] is False and setup["library_root"] is None
        assert "library_root" in setup["warning"]
    assert code_snapshot() == before


# ----------------------------------------------------------------------------- A1.3 no library


@pytest.fixture
def no_library(monkeypatch):
    monkeypatch.setattr(paths, "LIBRARY_ROOT", None)
    monkeypatch.setattr(paths, "LIBRARY_SOURCE", None)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", None)


def test_nothing_lies_in_no_library(no_library, tmp_path):
    assert not paths.is_inside(tmp_path / "a.mp3", None) and paths.relative_inside(tmp_path, None) is None
    assert not cli._in_library(tmp_path / "a.mp3")
    from autocue.scancache import ScanCache

    cache = ScanCache()
    assert cache.library_root is None and cache.scan_all() == []
    assert cache.root_for(tmp_path / "x" / "y.mp3") == tmp_path


def test_status_without_a_library_gives_a_document(no_library, tmp_path, serato_mp3, monkeypatch):
    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    track = serato_mp3("irgendwo/Techno/a.mp3")
    code, document = run_status(tmp_path, str(track), "--durchgang")
    assert code == 0 and document["reason"] == "ok"
    assert document["files"][0]["state"] == "ausserhalb"
    message = document["files"][0]["message"]  # not "never": after the setup it may well be written
    assert "keine Bibliothek eingerichtet" in message and "Auto-Cue einrichten" in message and "nie" not in message
    assert document["setup"]["done"] is False and document["setup"]["library_root"] is None


def test_vorschlag_without_a_library_says_so_and_points_to_the_setup(no_library, tmp_path, serato_mp3, monkeypatch, capsys):
    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    track = serato_mp3("irgendwo/Techno/a.mp3")
    ergebnis = tmp_path / "vorschlag.ergebnis.json"
    production = write_production(tmp_path / "prod")
    cli.main(["vorschlag", str(track), "--modell", str(production), "--ergebnis", str(ergebnis)], serato_check=list)
    item = json.loads(ergebnis.read_text(encoding="utf-8"))["files"][0]
    out = capsys.readouterr().out
    assert item["status"] == "ausserhalb"
    for text in (item["message"], out):
        assert "keine Bibliothek eingerichtet" in text and "Auto-Cue einrichten" in text, text
        assert "nicht eingerichtet)" not in text and "nie geschrieben" not in text, text


def test_the_pass_and_the_ledger_queries_survive_no_library(no_library):
    from autocue import corrections
    from autocue.ledger import Ledger, track_data

    ledger = Ledger()
    assert corrections.run_pass(ledger, append=False).diffs == []
    assert ledger.entries_by_tolerant((1, "x")) == [] and not ledger.no_proposal_for((1, "x"), "v")
    assert track_data("C:/x/Techno/a.mp3", strict=None, tolerant=None)["rel_path"] is None


# ----------------------------------------------------------------------------- A1.4 protected folders


def test_music_folders_per_library_source(monkeypatch, tmp_path):
    default = Path(paths.DEFAULT_LIBRARY_ROOT).resolve()
    library = tmp_path / "Users" / "x" / "Music"
    monkeypatch.setattr(paths, "LIBRARY_ROOT", library)
    monkeypatch.setattr(paths, "LIBRARY_SOURCE", "einrichtung")
    assert paths.music_folders() == [library.resolve(), default.parent]
    monkeypatch.setattr(paths, "LIBRARY_SOURCE", "umgebung")
    assert paths.music_folders() == [library.resolve().parent, default.parent]
    monkeypatch.setattr(paths, "LIBRARY_ROOT", None)
    monkeypatch.setattr(paths, "LIBRARY_SOURCE", None)
    assert paths.music_folders() == [default.parent]
    monkeypatch.setattr(paths, "LIBRARY_ROOT", paths.DEFAULT_LIBRARY_ROOT)
    monkeypatch.setattr(paths, "LIBRARY_SOURCE", "altvorgabe")
    assert paths.music_folders() == [default.parent]  # as before, once
    monkeypatch.setattr(cli, "LIBRARY_ROOT", paths.DEFAULT_LIBRARY_ROOT)
    assert cli._music_folders() == paths.music_folders()  # the copy goes through paths.music_folders


def test_ergebnis_under_appdata_is_taken_for_a_set_up_music_library(monkeypatch, tmp_path):
    home = tmp_path / "Users" / "x"
    monkeypatch.setattr(paths, "LIBRARY_ROOT", home / "Music")
    monkeypatch.setattr(paths, "LIBRARY_SOURCE", "einrichtung")
    target = home / "AppData" / "Roaming" / "MusicAutomate" / "autocue" / "ac-status.ergebnis.json"
    assert _common._ergebnis_path(str(target)) == target.resolve()
    with pytest.raises(Exception, match="liegt im Musikordner"):
        _common._ergebnis_path(str(home / "Music" / "x.json"))


def test_tagwrite_protects_the_library_itself_and_the_old_music_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "LIBRARY_ROOT", None)
    default = Path(paths.DEFAULT_LIBRARY_ROOT)
    assert tagwrite._protected_roots() == (default.parent,)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", tmp_path / "Library")
    assert tagwrite._protected_roots() == (tmp_path / "Library", default.parent)


def test_the_set_up_library_of_the_real_state_folder_needs_the_real_state_folder(monkeypatch, tmp_path, serato_mp3):
    """Outside tests a scratch AUTOCUE_STATE_DIR never writes tool cues into the library set up for this machine."""
    from autocue.tagwrite import TagWriteError, apply_write, plan_write
    import serato_fixtures as sf

    real_library = tmp_path / "echt" / "Library"
    write_setup_file(tmp_path / "Local" / "autocue", "STUDIOPC", real_library)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setattr(paths, "LIBRARY_ROOT", tmp_path / "anderswo")  # the effective library is elsewhere
    track = serato_mp3("echt/Library/Techno/a.mp3")
    before = track.read_bytes()
    assert paths.real_setup_library() is None  # under test the real setup file is never read
    monkeypatch.setattr(paths, "test_mode", lambda: False)
    assert paths.real_setup_library() == real_library
    assert tagwrite._in_library(track)
    with pytest.raises(TagWriteError, match="nur mit Ledger"):
        apply_write(plan_write(track, [(sf.bar_ms(2), "")]), tmp_path / "backups")
    with pytest.raises(TagWriteError, match="echten Zustandsordner"):
        tagwrite._require_library_write(track)
    assert track.read_bytes() == before and not (tmp_path / "backups").exists()


# ----------------------------------------------------------------------------- A1.5 registry without a factory


@pytest.fixture
def no_factory(monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "FACTORY_DIR", tmp_path / "kein werk")


def _stage_and_commit(version_id: str, **meta) -> Path:
    write_production(registry.stage_dir(version_id))
    registry.commit(version_id, {"status": registry.ACCEPTED, "n_train": 10, **meta})
    return registry.version_dir(version_id)


def test_without_a_factory_there_is_no_model_and_nothing_to_list(no_factory, state_dir):
    assert not registry.factory_available()
    assert registry.list_versions() == []
    resolved = registry.active()
    assert resolved.ref is None and resolved.warning is None and registry.current() is None
    assert registry.resolve_production_dir() == (None, None, None)
    for refused in (registry.usable_version, registry.read_version):
        with pytest.raises(registry.VersionError, match="kein Werksmodell"):
            refused(registry.FACTORY_VERSION)
    from autocue import predict

    with pytest.raises(predict.ProductionError, match="Kein Modell"):
        predict.load_production()


def test_without_a_factory_the_first_own_version_has_no_previous(no_factory, state_dir):
    _stage_and_commit(V1)
    registry.switch(V1, reason="test", ledger=None)
    pointer = registry.read_pointer()
    assert pointer["version"] == V1 and pointer["previous"] is None
    with pytest.raises(registry.VersionError):
        registry.rollback_target()


def test_without_a_factory_a_broken_pointer_means_no_model(no_factory, state_dir):
    state_dir.joinpath("models").mkdir(parents=True)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    resolved = registry.active()
    assert resolved.ref is None and "kein Modell" in resolved.warning and registry.FACTORY_VERSION not in resolved.warning


def test_a_version_that_does_not_load_has_no_factory_to_fall_back_to(no_factory, state_dir):
    from autocue import predict

    folder = _stage_and_commit(V1)
    registry.switch(V1, reason="test", ledger=None)
    (folder / "production.json").write_text("{kaputt", encoding="utf-8")
    with pytest.raises(predict.ProductionError):
        predict.load_production()


def test_status_and_modell_without_a_model_exit_0(no_factory, tmp_path):
    code, document = run_status(tmp_path)
    assert code == 0 and document["model"]["available"] is False and document["model"]["version"] is None
    assert document["model"]["created"] is None and document["model"]["warning"]
    ergebnis = tmp_path / "modell.ergebnis.json"
    assert cli.main(["modell", "--ergebnis", str(ergebnis)]) == 0
    document = json.loads(ergebnis.read_text(encoding="utf-8"))
    assert document["current"] is None and document["versions"] == [] and document["model"]["version"] is None
    assert cli._model_doc(None) == {"available": False, "version": None, "created": None,
                                    "warning": cli._model_doc(None)["warning"]}


def test_modell_help_promises_the_factory_only_when_there_is_one(no_factory, capsys):
    assert cli.main(["modell", "--hilfe"]) == 0
    assert "bleibt immer erhalten" not in capsys.readouterr().out


def test_info_without_a_factory_names_no_factory_and_no_reference_files(no_factory, capsys):
    assert cli.main(["info"]) == 4  # no model at all
    out = capsys.readouterr().out
    assert "Kein Modell" in out and "Daten:" in out
    assert "Produktionsmodell (Standard)" not in out and "Werksmodell" not in out, out


def test_the_model_field_names_the_classes_of_an_own_version(no_factory, tmp_path):
    _stage_and_commit(V1, named={"last 32": 40, "last 24": 0})
    registry.switch(V1, reason="test", ledger=None)
    code, document = run_status(tmp_path)
    assert document["model"]["version"] == V1 and document["model"]["named"] == {"last 32": 40, "last 24": 0}
    assert cli._model_doc(None)["named"] == {"last 32": 40, "last 24": 0}


def test_the_factory_model_field_has_no_named(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "FACTORY_DIR", write_production(tmp_path / "werk", **FACTORY_META))
    code, document = run_status(tmp_path)
    assert document["model"]["version"] == registry.FACTORY_VERSION and "named" not in document["model"]


def test_two_versions_in_the_same_minute_get_different_ids(state_dir):
    from datetime import datetime

    now = datetime(2027, 3, 1, 3, 10, 59)
    first = registry.new_version_id(now)
    registry.stage_dir(first).mkdir(parents=True)
    second = registry.new_version_id(now)
    assert first == V1 and second == "v-20270301-0311" and registry.is_version_id(second) and second > first
    _stage_and_commit(second)
    assert registry.new_version_id(now) == "v-20270301-0312"


# ----------------------------------------------------------------------------- A1.6 envelope


def test_every_document_carries_setup_and_features(tmp_path):
    code, document = run_status(tmp_path)
    assert code == 0 and isinstance(document["features"], list) and "setup/1" in document["features"]
    setup = document["setup"]
    assert list(setup) == ["done", "machine", "machine_allowed", "library_root", "library_source", "protected", "warning"]
    assert setup["machine"] == "STUDIOPC" and setup["machine_allowed"] is True and setup["done"] is False
    assert setup["library_source"] == paths.LIBRARY_SOURCE and setup["protected"] == [str(p) for p in paths.music_folders()]
    result = _common.Result("autocue-test/1", None)
    result.finish("ok", 0)
    assert {"setup", "features"} <= result.document().keys()


def test_a_broken_setup_file_is_a_warning_in_the_envelope(state_dir, tmp_path):
    state_dir.mkdir()
    (state_dir / settings.SETUP_FILE).write_text("{kaputt", encoding="utf-8")
    code, document = run_status(tmp_path)
    assert code == 0 and document["setup"]["done"] is False and "einrichtung.json" in document["setup"]["warning"]


def _package(tmp_path: Path, name: str, modules: dict[str, str]):
    import importlib
    import textwrap

    folder = tmp_path / name
    folder.mkdir()
    (folder / "__init__.py").write_text("", encoding="utf-8")
    for module, source in modules.items():
        (folder / f"{module}.py").write_text(textwrap.dedent(source), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(tmp_path))


def test_a_command_module_announces_its_feature_only_when_it_registers(tmp_path, monkeypatch):
    import argparse

    package = _package(tmp_path, "featurepkg", {
        "gut": """
            FEATURES = ("gut/1",)
            def register(subparsers):
                subparsers.add_parser("gut").set_defaults(handler=lambda args, check: 0)
        """,
        "kaputt": """
            FEATURES = ("kaputt/1",)
            def register(subparsers):
                raise RuntimeError("geht nicht")
        """,
    })
    monkeypatch.setattr(commands, "_features", [])
    register_all(argparse.ArgumentParser().add_subparsers(), package)
    features = commands.features()
    assert "gut/1" in features and "kaputt/1" not in features and "setup/1" in features


# ----------------------------------------------------------------------------- A1.8 platform and reasons


def test_the_platform_override_works_only_under_test(monkeypatch):
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    assert paths.platform_name() == "win32"
    monkeypatch.setattr(paths, "test_mode", lambda: False)
    assert paths.platform_name() == sys.platform


def test_the_new_reasons_and_exit_8():
    assert _common.EXIT_PRECONDITION == 8
    assert {"nicht_faellig", "gpu_belegt", "laeuft_schon", "voraussetzung_fehlt", "nicht_unterstuetzt", "library_fehlt",
            "library_ungeeignet", "fremd_beschrieben"} <= set(_common.REASONS)
    assert " 8 " in _common.EXIT_CODES_TEXT


# ----------------------------------------------------------------------------- the owner's machine (stays as it was)


def test_the_owner_resolves_exactly_the_old_layout(tmp_path):
    """STUDIOPC with the default state folder and its old folder: every data path as before the move."""
    legacy = tmp_path / "Tools" / "autocue"
    legacy.mkdir(parents=True)
    found = paths.resolve(_env(tmp_path, COMPUTERNAME="STUDIOPC"), test_mode=False, legacy_root=legacy)
    layout = paths.layout(found.data_root)
    old = {  # paths.py before the move, with PROJECT_ROOT = the old folder
        "DATA_DIR": legacy / "data", "INDEX_PATH": legacy / "data" / "index.jsonl",
        "FOLDS_PATH": legacy / "data" / "folds.json", "CACHE_DIR": legacy / "data" / "cache",
        "FEATURES_DIR": legacy / "data" / "cache" / "features", "LOGS_DIR": legacy / "data" / "logs",
        "TMP_DIR": legacy / "data" / "tmp", "REPORTS_DIR": legacy / "data" / "reports",
        "BACKUPS_DIR": legacy / "data" / "backups", "EXPERIMENTS_DIR": legacy / "experiments",
        "MODELS_DIR": legacy / "models", "PRODUCTION_DIR": legacy / "models" / "production",
        "MIRROR_DIR": legacy / "data" / "ledger_mirror",
    }
    assert layout == old
    assert (found.library_root, found.library_source) == (paths.DEFAULT_LIBRARY_ROOT, "altvorgabe")


def test_the_owner_keeps_factory_first_fallback_previous_frozen_and_mirror(tmp_path, monkeypatch, state_dir):
    legacy = tmp_path / "Tools" / "autocue"
    layout = paths.layout(legacy)
    write_production(layout["PRODUCTION_DIR"], **FACTORY_META)
    monkeypatch.setattr(registry, "FACTORY_DIR", layout["PRODUCTION_DIR"])
    frozen = state.frozen_files(layout)
    assert list(frozen) == ["data/folds.json", "data/index.jsonl", "models/production/production.json"]
    assert frozen["models/production/production.json"] == legacy / "models" / "production" / "production.json"
    assert list(state.FROZEN_FILES) == list(frozen)
    assert [ref.id for ref in registry.list_versions()] == [registry.FACTORY_VERSION]
    _stage_and_commit(V1)
    assert [ref.id for ref in registry.list_versions()] == [registry.FACTORY_VERSION, V1]  # factory first
    registry.switch(V1, reason="test", ledger=None)
    assert registry.read_pointer()["previous"] == registry.FACTORY_VERSION
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    resolved = registry.active()
    assert resolved.ref.id == registry.FACTORY_VERSION and registry.FACTORY_VERSION in resolved.warning
    # the mirror of the real ledger goes to the old folder, as before
    monkeypatch.setattr(state, "MIRROR_DIR", layout["MIRROR_DIR"])
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.delenv("AUTOCUE_STATE_DIR")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    assert state.mirror_path() == legacy / "data" / "ledger_mirror" / "STUDIOPC.jsonl"


def test_the_owner_without_setup_is_allowed_and_not_done(tmp_path):
    code, document = run_status(tmp_path)
    assert document["setup"]["machine_allowed"] is True and document["setup"]["done"] is False
    assert document["setup"]["library_source"] == "altvorgabe" and document["setup"]["warning"] is None


# ----------------------------------------------------------------------------- A1.10 bar numbers


def test_people_read_bars_from_1_programs_from_0():
    from autocue import predict

    proposal = predict.Proposal(Path("x.mp3"), predict.OK, proposed=(PredCue(59_000.0, "", 31, 0.5),),
                                features_source="audio", genre_cluster="techno")
    lines = cli._cue_lines(proposal)
    assert "Takte ab 1" in lines[0]
    assert re.search(r"Cue 1  Takt +32 ", lines[1])
    assert cli._cue_items(proposal.proposed)[0]["bar"] == 31
    assert cli._csv_rows(proposal, predict.OK, "m")[0][3] == "31"  # the CSV is read back by backfill
