"""Tests of the state folder (paths.state_dir, autocue.state): location, test isolation, machine gate, frozen hashes.

Nothing here creates anything outside tmp_path: the "real" default location is only
computed, with LOCALAPPDATA pointed into tmp_path.
"""

import hashlib
import json
import os
from pathlib import Path

import pytest

from autocue import paths, state
from autocue.paths import STATE_ENV, StateError, state_dir
from autocue.state import MACHINE_ENV, MachineNotAllowed


def _outside_pytest(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make paths.under_pytest() false for the rest of the test (as in a real CLI run)."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)


# ----------------------------------------------------------------------------- location


def test_every_test_gets_its_own_state_folder(tmp_path, state_dir):
    assert paths.state_dir() == tmp_path / "state" == state_dir
    assert not state_dir.exists()  # computed, never created by the lookup


def test_env_override_wins_and_is_read_on_every_call(monkeypatch, tmp_path):
    monkeypatch.setenv(STATE_ENV, str(tmp_path / "eins"))
    assert state_dir() == tmp_path / "eins"
    monkeypatch.setenv(STATE_ENV, str(tmp_path / "zwei"))
    assert state_dir() == tmp_path / "zwei"


def test_relative_override_is_made_absolute(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(STATE_ENV, "relativ")
    assert state_dir() == tmp_path / "relativ"
    assert state_dir().is_absolute()


@pytest.mark.parametrize("value", [None, "", "   "], ids=["fehlt", "leer", "leerzeichen"])
def test_under_pytest_the_variable_is_mandatory(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(STATE_ENV)
    else:
        monkeypatch.setenv(STATE_ENV, value)
    assert paths.under_pytest()
    with pytest.raises(StateError, match=STATE_ENV):
        state_dir()
    with pytest.raises(StateError):
        state.ledger_path()  # every layout function goes through state_dir()


def test_default_location_outside_pytest(monkeypatch, tmp_path):
    _outside_pytest(monkeypatch)
    monkeypatch.delenv(STATE_ENV)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert state_dir() == tmp_path / "Local" / "autocue"
    assert not (tmp_path / "Local").exists()


def test_state_error_is_shared_by_paths_and_state():
    assert state.StateError is paths.StateError
    assert issubclass(MachineNotAllowed, StateError)


def test_layout_lies_in_the_state_folder_and_creates_nothing(state_dir):
    assert state.ledger_path() == state_dir / "ledger" / "ledger.jsonl"
    assert state.locks_dir() == state_dir / "locks"
    assert state.train_dir() == state_dir / "train"
    assert state.models_dir() == state_dir / "models"
    assert state.folds_added_path() == state_dir / "folds_added.jsonl"
    assert state.digest_cache_path() == state_dir / "cache" / "digests.jsonl"
    assert state.scan_cache_path() == state_dir / "cache" / "scan.jsonl"
    assert state.frozen_path() == state_dir / "frozen.json"
    assert not state_dir.exists()


def test_mirror_goes_to_the_state_folder_under_pytest(state_dir):
    assert state.mirror_path() == state_dir / "ledger_mirror" / "STUDIOPC.jsonl"


def test_mirror_of_the_own_state_folder_goes_to_the_project_outside_pytest(monkeypatch, tmp_path):
    """Only computed: the real state folder is LOCALAPPDATA/autocue with LOCALAPPDATA in tmp_path.

    "The project" is the data root since the code moved (paths.MIRROR_DIR; on STUDIOPC the old folder).
    """
    monkeypatch.delenv(STATE_ENV)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    _outside_pytest(monkeypatch)
    monkeypatch.setenv("COMPUTERNAME", "StudioPC")
    assert paths.uses_default_state_dir()
    assert state.mirror_path() == paths.DATA_ROOT / "data" / "ledger_mirror" / "STUDIOPC.jsonl" == paths.MIRROR_DIR / "STUDIOPC.jsonl"
    monkeypatch.setenv(STATE_ENV, str(tmp_path / "Local" / "autocue"))  # the same folder, named explicitly
    assert state.mirror_path() == paths.DATA_ROOT / "data" / "ledger_mirror" / "STUDIOPC.jsonl"
    assert not (tmp_path / "Local").exists()


def test_mirror_of_another_state_folder_never_goes_to_the_project(monkeypatch, tmp_path):
    """A scratch AUTOCUE_STATE_DIR outside pytest (probe scripts) mirrors next to its own ledger."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv(STATE_ENV, str(tmp_path / "scratch"))
    _outside_pytest(monkeypatch)
    monkeypatch.setenv("COMPUTERNAME", "StudioPC")
    assert not paths.uses_default_state_dir()
    assert state.mirror_path() == tmp_path / "scratch" / "ledger_mirror" / "STUDIOPC.jsonl"
    assert not state.mirror_path().is_relative_to(paths.PROJECT_ROOT)


# ----------------------------------------------------------------------------- machine gate


def test_gate_passes_for_the_allowed_machine(monkeypatch):
    assert state.machine_name() == "STUDIOPC"  # set by conftest for every test
    assert state.machine_allowed()
    state.require_machine()
    monkeypatch.setenv(MACHINE_ENV, "studiopc")  # upper-cased
    assert state.machine_allowed()


def test_gate_refuses_another_machine(monkeypatch):
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    assert state.machine_name() == "LAPTOP"
    assert not state.machine_allowed()
    with pytest.raises(MachineNotAllowed, match=r"LAPTOP.*nicht eingerichtet"):
        state.require_machine()


def test_without_override_the_computer_name_counts(monkeypatch):
    monkeypatch.delenv(MACHINE_ENV)
    monkeypatch.setenv("COMPUTERNAME", "laptop")
    assert state.machine_name() == "LAPTOP" and not state.machine_allowed()
    monkeypatch.setenv("COMPUTERNAME", "StudioPC")
    assert state.machine_allowed()


def test_override_is_ignored_outside_pytest(monkeypatch):
    _outside_pytest(monkeypatch)
    monkeypatch.setenv(MACHINE_ENV, "STUDIOPC")
    monkeypatch.setenv("COMPUTERNAME", "LAPTOP")
    assert state.machine_name() == "LAPTOP"
    with pytest.raises(MachineNotAllowed):
        state.require_machine()


# ----------------------------------------------------------------------------- atomic files


def test_atomic_writer_replaces_only_on_success(tmp_path):
    target = tmp_path / "ordner" / "datei.json"
    with state.atomic_writer(target) as fh:
        fh.write("alt")
    assert target.read_text(encoding="utf-8") == "alt"
    with pytest.raises(ZeroDivisionError):
        with state.atomic_writer(target) as fh:
            fh.write("halb geschrieben")
            1 / 0
    assert target.read_text(encoding="utf-8") == "alt"
    assert sorted(p.name for p in target.parent.iterdir()) == ["datei.json"]  # no temporary file left


# ----------------------------------------------------------------------------- frozen reference files


@pytest.fixture
def frozen_files(tmp_path: Path) -> dict[str, Path]:
    folder = tmp_path / "projekt"
    folder.mkdir()
    files = {"data/folds.json": folder / "folds.json", "data/index.jsonl": folder / "index.jsonl", "gibt/es/nicht": folder / "fehlt"}
    files["data/folds.json"].write_bytes(b'{"folds": 1}')
    files["data/index.jsonl"].write_bytes(b'{"id": "a"}\n')
    return files


def test_frozen_hashes_are_recorded_once_then_compared(frozen_files, state_dir):
    recorded = state.frozen_hashes(files=frozen_files)
    assert recorded == {
        "data/folds.json": hashlib.sha256(b'{"folds": 1}').hexdigest(),
        "data/index.jsonl": hashlib.sha256(b'{"id": "a"}\n').hexdigest(),
        "gibt/es/nicht": state.MISSING,
    }
    record = json.loads((state_dir / "frozen.json").read_text(encoding="utf-8"))
    assert record["format"] == state.FROZEN_FORMAT and record["files"] == recorded and record["host"] == "STUDIOPC"
    assert state.frozen_status(frozen_files) == dict.fromkeys(frozen_files, state.SAME)

    frozen_files["data/index.jsonl"].write_bytes(b'{"id": "b"}\n')
    frozen_files["data/folds.json"].unlink()
    frozen_files["gibt/es/nicht"].write_bytes(b"neu")
    assert state.frozen_hashes(files=frozen_files) == recorded  # never re-recorded
    assert state.frozen_status(frozen_files) == {
        "data/folds.json": state.GONE,
        "data/index.jsonl": state.CHANGED,
        "gibt/es/nicht": state.CHANGED,
    }


def test_frozen_without_record(frozen_files, state_dir):
    assert state.frozen_hashes(record_if_missing=False, files=frozen_files) == {}
    assert state.frozen_status(frozen_files) == dict.fromkeys(frozen_files, state.NOT_RECORDED)
    assert not state_dir.exists()


def test_unreadable_frozen_record_is_a_state_error(state_dir, frozen_files):
    state_dir.mkdir()
    (state_dir / "frozen.json").write_text("{kaputt", encoding="utf-8")
    with pytest.raises(StateError, match="unlesbar"):
        state.frozen_hashes(files=frozen_files)


def test_frozen_defaults_name_the_reference_files_and_only_read_them(state_dir):
    before = {name: (p.stat().st_mtime_ns if p.exists() else None) for name, p in state.FROZEN_FILES.items()}
    recorded = state.frozen_hashes()
    assert set(recorded) == {"data/folds.json", "data/index.jsonl", "models/production/production.json"}
    assert all(len(h) == 64 or h == state.MISSING for h in recorded.values())
    assert (state_dir / "frozen.json").is_file()
    assert {name: (p.stat().st_mtime_ns if p.exists() else None) for name, p in state.FROZEN_FILES.items()} == before


def test_real_state_folder_is_never_the_test_folder():
    real = Path(os.environ.get("LOCALAPPDATA", "")) / "autocue"
    assert state_dir() != real
