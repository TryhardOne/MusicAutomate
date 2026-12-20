"""An unreadable state folder, the other commands (stage "fein" F6.1).

Since int2 "lernen --neu/--auto" and "vorschlag --schreiben" report ledger_fehler 6 there (see
test_unreadable_state_gate.py). "zurueck" still reported maschine_nicht_freigegeben 7 on a computer
not set up: MusicAutomate then said "dieser Rechner ist für autocue nicht freigegeben" and offered
"Auto-Cue einrichten". "modell --verwenden" said the version does not exist (2) - under Python 3.13
it ended with "Interner Fehler: PermissionError" (Path.exists raised). The same rule, the same
function (trainstate.state_unreadable): ledger_fehler 6 with lernstand's text. "modell --zurueck"
and "status" already report 6 (the pointer, the ledger cannot be read): unchanged.
"""

import pytest
from test_unreadable_state_gate import call, foreign, library, locked_out, windows, _set_up  # noqa: F401 - fixtures

RUN = "20261204-101500"


@pytest.mark.parametrize("argv", [["zurueck", "--lauf", RUN, "--herkunft", "musicautomate"],
                                  ["modell", "--verwenden", "v-20261204-1000"]], ids=["zurueck", "modell --verwenden"])
def test_an_unreadable_state_folder_is_a_ledger_error_here_too(capsys, windows, library, foreign, locked_out, argv):
    _set_up(capsys, library)
    locked_out()
    _, lernstand = call(capsys, "lernstand")
    code, document = call(capsys, *argv)
    assert (code, document["reason"]) == (6, "ledger_fehler"), document["message"]
    assert document["message"] == lernstand["message"]


def test_modell_verwenden_on_the_owners_computer_too(capsys, windows, library, locked_out):
    _set_up(capsys, library)
    locked_out()
    code, document = call(capsys, "modell", "--verwenden", "v-20261204-1000")
    assert (code, document["reason"]) == (6, "ledger_fehler"), document["message"]


@pytest.mark.parametrize("argv", [["zurueck", "--lauf", RUN, "--herkunft", "musicautomate"]], ids=["zurueck"])
def test_a_readable_state_folder_of_a_computer_not_set_up_stays_7(capsys, windows, library, foreign, argv):
    code, document = call(capsys, *argv)
    assert (code, document["reason"]) == (7, "maschine_nicht_freigegeben"), document["message"]


def test_an_unknown_version_in_a_readable_state_folder_stays_a_usage_error(capsys, windows, library):
    _set_up(capsys, library)
    code, document = call(capsys, "modell", "--verwenden", "v-20261204-1000")
    assert (code, document["reason"]) == (2, "aufruffehler"), document["message"]


@pytest.mark.parametrize("mode", [0o000, 0o555], ids=["unlesbar", "schreibgeschuetzt"])
@pytest.mark.parametrize("argv", [["zurueck", "--lauf", RUN, "--herkunft", "musicautomate"],
                                  ["status", "--durchgang"]], ids=["zurueck", "status --durchgang"])
def test_the_owners_computer_reports_an_unusable_state_folder_as_a_ledger_error(capsys, windows, library, argv,
                                                                                mode):
    """Stage "fein" (an older bug): on STUDIOPC (no setup file needed)
    "zurueck" and "status --durchgang" with a state folder they cannot use ended with a traceback
    (PermissionError from making locks/ in the write lock, exit 1 "abgebrochen") - the same family as
    "vorschlag --schreiben" before int2. Intent: zurueck refuses with ledger_fehler 6 and the
    text of vorschlag --schreiben (nothing restored); status --durchgang only looks, as on a computer
    that is not allowed (warning in durchgang), and an unreadable ledger ends it with 6."""
    import os
    from autocue import state
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    folder = state.state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(mode)
    try:
        code, document = call(capsys, *argv)
    finally:
        folder.chmod(0o755)
    if argv[0] == "zurueck":
        assert (code, document["reason"], document["exit"]) == (6, "ledger_fehler", 6), document["message"]
        assert document["message"].startswith("Zustandsordner nicht nutzbar (Schreibsperre anlegen): ")
    elif mode == 0o000:  # status: the pass is only looked at; the unreadable ledger ends it (as when not allowed)
        assert (code, document["reason"], document["exit"]) == (6, "ledger_fehler", 6), document["message"]
        assert document["message"].startswith("Ledger nicht lesbar: ")
    else:  # readable ledger: the pass is shown, not saved, with the reason
        assert (code, document["reason"]) == (0, "ok"), document.get("message")
        assert document["durchgang"]["saved"] is False
        assert document["durchgang"]["warning"].startswith("Zustandsordner nicht nutzbar (Schreibsperre anlegen): ")


def test_the_owners_computer_with_a_file_for_the_state_folder(capsys, windows, library):
    """The same with a FILE where the state folder should be (NotADirectoryError/FileExistsError)."""
    from autocue import state
    folder = state.state_dir()
    folder.parent.mkdir(parents=True, exist_ok=True)
    folder.write_bytes(b"")
    try:
        for argv in (["zurueck", "--lauf", RUN, "--herkunft", "musicautomate"], ["status", "--durchgang"]):
            code, document = call(capsys, *argv)
            assert (code, document["reason"]) == (6, "ledger_fehler"), (argv, document["message"])
    finally:
        folder.unlink()
