"""An unreadable state folder is ledger_fehler (6), not "not set up" (7) (stage int2, 04.12.2026).

Occasion: with the state folder at mode 000, "lernen --neu" ended
with maschine_nicht_freigegeben 7 on a computer outside ALLOWED_MACHINES: einrichtung.json could
not be read, so the computer counted as not set up. MusicAutomate then offered "Auto-Cue
einrichten", and only there the true reason showed. Contract 2 names ledger_fehler 6 for an
unusable state folder. Rule: when the setup cannot be READ because the state folder cannot be
read, that is ledger_fehler 6 with the text lernstand gives for it; 7 stays for a readable state
folder on a computer really not set up. The check is lernstand's own (the probe of train.lock,
trainstate.state_unreadable). The same for "lernen --auto" and "vorschlag --schreiben"
(contract 8: 7 "before the model"). The order of every other precondition is unchanged.
"""

import json
import os
from pathlib import Path

import pytest

from autocue import cli, paths, registry, state, trainstate

FOREIGN = "DJ-LAPTOP"


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")


@pytest.fixture
def library(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "Musik" / "Library"
    root.mkdir(parents=True)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setenv(paths.LIBRARY_ENV, str(root))
    return root


@pytest.fixture
def foreign(monkeypatch):
    """A computer outside ALLOWED_MACHINES whose factory folder lies in the state folder (as outside of tests)."""
    monkeypatch.setattr(registry, "FACTORY_DIR", state.models_dir() / "production")
    monkeypatch.setenv(state.MACHINE_ENV, FOREIGN)


@pytest.fixture
def locked_out():
    """chmod 000 on the state folder for the test (POSIX, not as root); given back afterwards."""
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    taken = []

    def take() -> None:
        folder = state.state_dir()
        folder.mkdir(parents=True, exist_ok=True)
        taken.append(folder)
        folder.chmod(0)

    yield take
    for folder in taken:
        folder.chmod(0o755)


def call(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"], serato_check=lambda: [])
    return code, json.loads(capsys.readouterr().out)


def _set_up(capsys, library: Path) -> None:
    code, document = call(capsys, "einrichten", "--library", str(library))
    assert code == 0, document["message"]


def _track(library: Path) -> Path:
    path = library / "Techno" / "a.mp3"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def _commands(library: Path) -> list[list[str]]:
    return [["lernen", "--neu"], ["lernen", "--auto"], ["vorschlag", str(_track(library)), "--schreiben"]]


@pytest.mark.parametrize("index", [0, 1, 2], ids=["lernen --neu", "lernen --auto", "vorschlag --schreiben"])
def test_an_unreadable_state_folder_is_a_ledger_error_with_lernstands_text(capsys, windows, library, foreign,
                                                                          locked_out, index):
    _set_up(capsys, library)
    argv = _commands(library)[index]
    locked_out()
    _, lernstand = call(capsys, "lernstand")
    assert (lernstand["reason"], lernstand["exit"]) == ("ledger_fehler", 6)
    code, document = call(capsys, *argv)
    assert (code, document["reason"], document["exit"]) == (6, "ledger_fehler", 6), document["message"]
    assert document["message"] == lernstand["message"]
    assert document["setup"]["machine_allowed"] is False and document["setup"]["warning"]
    if argv[0] == "vorschlag":
        assert [(f["status"], f["message"]) for f in document["files"]] == [
            ("nicht_geschrieben", f"nicht bearbeitet: Ledger-Fehler ({lernstand['message']})")]


@pytest.mark.parametrize("index", [0, 1, 2], ids=["lernen --neu", "lernen --auto", "vorschlag --schreiben"])
def test_a_readable_state_folder_of_a_computer_not_set_up_stays_7(capsys, windows, library, foreign, index):
    code, document = call(capsys, *_commands(library)[index])
    assert (code, document["reason"]) == (7, "maschine_nicht_freigegeben"), document["message"]


def test_the_platform_still_comes_first(capsys, library, foreign, locked_out, monkeypatch):
    """lernen --neu: nicht_unterstuetzt (8) before the machine gate - also with an unreadable state folder."""
    monkeypatch.setenv(paths.PLATFORM_ENV, "linux")
    locked_out()
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (8, "nicht_unterstuetzt")


def test_a_usage_error_still_comes_first(capsys, windows, library, foreign, locked_out):
    locked_out()
    code, document = call(capsys, "lernen", "--neu", "--auto")
    assert (code, document["reason"]) == (2, "aufruffehler")


def test_the_owners_computer_is_unchanged(capsys, windows, library, locked_out):
    """STUDIOPC needs no setup file (ALLOWED_MACHINES): the gate passes, the probe of train.lock ends it (6), as before."""
    locked_out()
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (6, "ledger_fehler")
    assert document["message"].startswith("Zustandsordner nicht nutzbar (Lernsperre prüfen): ")


@pytest.mark.parametrize("mode", [0o000, 0o555], ids=["unlesbar", "schreibgeschuetzt"])
def test_the_owners_computer_refuses_to_write_without_a_write_lock(capsys, windows, library, mode):
    """Stage int2: on STUDIOPC (no setup file needed) "vorschlag --schreiben"
    with a state folder it cannot use ended as "Interner Fehler" (1, a PermissionError from making
    locks/ in the write lock) instead of ledger_fehler 6 (contract 2). Nothing was written either
    way; now it is the contract's refusal, every file "nicht bearbeitet"."""
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    track = _track(library)
    folder = state.state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(mode)
    try:
        code, document = call(capsys, "vorschlag", str(track), "--schreiben")
    finally:
        folder.chmod(0o755)
    assert (code, document["reason"], document["exit"]) == (6, "ledger_fehler", 6), document["message"]
    assert document["message"].startswith("Zustandsordner nicht nutzbar (Schreibsperre anlegen): ")
    assert [(f["status"], f["message"]) for f in document["files"]] == [
        ("nicht_geschrieben", f"nicht bearbeitet: Ledger-Fehler ({document['message']})")]


def test_the_check_reads_nothing_when_the_folder_is_readable(monkeypatch):
    """state_unreadable is lernstand's probe: None for a readable (even missing) state folder."""
    assert trainstate.state_unreadable() is None
