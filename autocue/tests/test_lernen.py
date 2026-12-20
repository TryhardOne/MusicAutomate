"""autocue lernen / lernstand and the learning object (contract Einrichtung 4, 5, 8).

The training itself is in tests/test_train.py. Here: the checks before a start, the detached
child (its command, environment, flags, log; a real child process blocked on a FIFO in the
library while it holds train.lock), the stop request, a dead run, and what lernstand and status
report.
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from autocue import cli, environment, locks, paths, state, trainstate
from autocue.commands import lernen

RUN = "20261204-101500"
HOLD_CHILD = """
import sys, time
from autocue import locks
lock = locks.train_lock(purpose="lernen", run=sys.argv[1]).acquire()
print("gesperrt", flush=True)
time.sleep(120)
"""


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")


@pytest.fixture
def library(tmp_path, monkeypatch) -> Path:
    """An (empty) library folder: this process's LIBRARY_ROOT and the children's AUTOCUE_LIBRARY."""
    root = tmp_path / "Musik" / "Library"
    root.mkdir(parents=True)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setenv(paths.LIBRARY_ENV, str(root))
    return root


def call(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"], serato_check=lambda: [])
    return code, json.loads(capsys.readouterr().out)


def _hold(run: str = RUN) -> subprocess.Popen:
    """A child process holding train.lock with run in its .info (as a training run does)."""
    child = subprocess.Popen([sys.executable, "-B", "-c", HOLD_CHILD, run], cwd=paths.PROJECT_ROOT,
                             stdout=subprocess.PIPE, text=True)
    assert child.stdout.readline().strip() == "gesperrt"
    return child


def _release(child: subprocess.Popen) -> None:
    if child.poll() is None:
        child.kill()
    child.wait(timeout=30)
    if child.stdout is not None:
        child.stdout.close()


def _write_status(**fields) -> None:
    path = trainstate.status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fields), encoding="utf-8")


# ----------------------------------------------------------------------------- usage


@pytest.mark.parametrize("argv", [[], ["--neu", "--abbrechen"], ["--auto", "--neu"], ["--abbrechen", "--cpu"]])
def test_none_or_several_actions_are_a_usage_error_with_a_document(capsys, argv):
    code, document = call(capsys, "lernen", *argv)
    assert code == 2 and document["reason"] == "aufruffehler" and document["format"] == "autocue-lernen/1"
    assert document["learning"]["state"] == "bereit" and document["files"] == []
    assert {"host", "state_dir", "model", "serato", "features", "setup", "message"} <= document.keys()
    assert "lernen-neu/1" in document["features"]


# ----------------------------------------------------------------------------- --neu: the checks in order


def test_neu_off_windows_is_not_supported_before_anything_else(capsys, library, monkeypatch):
    monkeypatch.setenv(paths.PLATFORM_ENV, "linux")
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")  # not set up either: the platform comes first
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"], document["action"]) == (8, "nicht_unterstuetzt", "neu")
    assert not trainstate.train_root().exists()


def test_neu_on_a_computer_that_is_not_set_up_is_refused(capsys, windows, library, monkeypatch):
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (7, "maschine_nicht_freigegeben")
    assert not trainstate.train_root().exists()


@pytest.mark.parametrize("how", ["keine", "fehlt"])
def test_neu_without_a_library_is_refused(capsys, windows, tmp_path, monkeypatch, how):
    monkeypatch.setattr(paths, "LIBRARY_ROOT", None if how == "keine" else tmp_path / "weg")
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (8, "library_fehlt")
    assert not trainstate.train_root().exists()


def test_neu_while_a_run_holds_the_lock_names_its_pid_and_run(capsys, windows, library):
    child = _hold()
    try:
        code, document = call(capsys, "lernen", "--neu")
        assert (code, document["reason"]) == (5, "laeuft_schon")
        assert document["pid"] == child.pid and document["run"] == RUN
        assert document["learning"]["state"] == "laeuft" and document["learning"]["run"] == RUN
        assert not trainstate.run_dir(RUN).exists()
    finally:
        _release(child)


def test_neu_with_missing_packages_names_them(capsys, windows, library, monkeypatch):
    monkeypatch.setattr(environment, "missing", lambda: ["torch", "ffmpeg"])
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"], document["missing"]) == (8, "voraussetzung_fehlt", ["torch", "ffmpeg"])
    assert not trainstate.train_root().exists()


# ----------------------------------------------------------------------------- --neu: the start


class FakeChild:
    def __init__(self, pid: int = 4242, code: int | None = None) -> None:
        self.pid, self.code = pid, code

    def poll(self) -> int | None:
        return self.code


def test_neu_starts_the_child_and_reports_ok_once_it_holds_the_lock(capsys, windows, library, monkeypatch, state_dir):
    started = {}

    def spawn(command, *, cwd, env, log):
        started.update(command=command, cwd=cwd, env=env, log=log)
        run = command[command.index("--lauf") + 1]
        _write_status(state="laeuft", run=run, pid=4242, phase=None)  # what the child writes after locking
        return FakeChild()

    monkeypatch.setattr(lernen, "spawn_child", spawn)
    code, document = call(capsys, "lernen", "--neu")
    run = document["run"]
    assert (code, document["reason"], document["action"]) == (0, "ok", "neu")
    assert trainstate.RUN_ID.fullmatch(run) and document["pid"] == 4242
    assert document["log"] == str(state_dir.resolve() / "train" / "runs" / run / "lauf.log")
    assert document["missing"] == [] and document["files"] == []
    assert started["command"] == [sys.executable, "-P", "-B", "-m", "autocue", "lernen", "--lauf", run]
    assert started["cwd"] == trainstate.run_dir(run) and started["cwd"].is_dir()
    assert started["env"][paths.STATE_ENV] == str(state_dir.resolve())
    assert started["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert started["env"]["PYTHONPATH"].split(os.pathsep)[0] == str(paths.PROJECT_ROOT)
    assert document["learning"]["state"] == "bereit"  # the fake child holds no lock


def test_neu_with_cpu_passes_it_to_the_child(capsys, windows, library, monkeypatch):
    commands = []

    def spawn(command, *, cwd, env, log):
        commands.append(command)
        _write_status(state="laeuft", run=command[command.index("--lauf") + 1])
        return FakeChild()

    monkeypatch.setattr(lernen, "spawn_child", spawn)
    code, _ = call(capsys, "lernen", "--neu", "--cpu")
    assert code == 0 and commands[0][-1] == "--cpu"


def test_a_child_that_ends_without_reporting_is_a_failure(capsys, windows, library, monkeypatch):
    monkeypatch.setattr(lernen, "spawn_child", lambda command, **_: FakeChild(code=1))
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (1, "fehler") and "lauf.log" in document["message"]


def test_a_child_that_finished_with_a_failure_already_reports_it(capsys, windows, library, monkeypatch):
    def spawn(command, **_):
        run = command[command.index("--lauf") + 1]
        _write_status(state="beendet", run=run, last={"run": run, "result": "fehler", "reason": "zu_wenig_beispiele",
                                                      "message": "Zu wenige Lernbeispiele: 3 (mindestens 7)."})
        return FakeChild(code=1)

    monkeypatch.setattr(lernen, "spawn_child", spawn)
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (1, "fehler") and document["message"].startswith("Zu wenige")
    assert document["learning"]["last"]["reason"] == "zu_wenig_beispiele"


def test_a_child_that_never_shows_up_gets_its_stop_file(capsys, windows, library, monkeypatch):
    monkeypatch.setattr(lernen, "START_WAIT_S", 0.3)
    monkeypatch.setattr(lernen, "spawn_child", lambda command, **_: FakeChild())
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (1, "fehler")
    assert trainstate.stop_path(document["run"]).exists()


def test_two_starts_in_the_same_second_get_two_run_folders(monkeypatch):
    first = trainstate.new_run_id()
    trainstate.run_dir(first).mkdir(parents=True)
    second = trainstate.new_run_id()
    assert second != first and second > first


def test_the_windows_flags_detach_without_a_console_and_never_use_detached_process():
    flags = lernen.creation_flags(breakaway=True)
    assert flags == 0x08000000 | 0x00000200 | 0x00004000 | 0x01000000
    assert lernen.creation_flags(breakaway=False) == 0x08000000 | 0x00000200 | 0x00004000
    assert not flags & 0x00000008  # DETACHED_PROCESS
    windows = lernen.popen_options(windows=True)
    assert windows == {"stdin": subprocess.DEVNULL, "close_fds": True, "creationflags": flags}
    assert lernen.popen_options(windows=False) == {"stdin": subprocess.DEVNULL, "close_fds": True,
                                                   "start_new_session": True}


def test_a_job_that_forbids_breaking_away_starts_the_child_without_it(tmp_path):
    calls = []

    def popen(command, **options):
        calls.append(options["creationflags"])
        if options["creationflags"] & lernen.CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError("Zugriff verweigert")
        assert options["stdout"].name == str(tmp_path / "lauf.log") and options["stderr"] == subprocess.STDOUT
        return FakeChild()

    child = lernen.spawn_child(["x"], cwd=tmp_path, env={}, log=tmp_path / "lauf.log", popen=popen, windows=True)
    assert child.pid == 4242 and calls == [lernen.creation_flags(breakaway=True), lernen.creation_flags(breakaway=False)]


# ----------------------------------------------------------------------------- --auto, --abbrechen


def test_auto_is_never_due_and_never_starts(capsys, library, monkeypatch):
    monkeypatch.setattr(lernen, "spawn_child", lambda *a, **k: pytest.fail("--auto startet nie"))
    code, document = call(capsys, "lernen", "--auto")
    assert (code, document["reason"], document["action"]) == (0, "nicht_faellig", "auto")
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    code, document = call(capsys, "lernen", "--auto")
    assert (code, document["reason"]) == (7, "maschine_nicht_freigegeben")


def test_auto_while_a_run_holds_the_lock(capsys):
    child = _hold()
    try:
        code, document = call(capsys, "lernen", "--auto")
        assert (code, document["reason"], document["run"]) == (5, "laeuft_schon", RUN)
    finally:
        _release(child)


def test_abbrechen_without_a_run(capsys, monkeypatch):
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")  # no machine gate: it only creates a file
    code, document = call(capsys, "lernen", "--abbrechen")
    assert (code, document["reason"], document["action"]) == (0, "ok", "abbrechen")
    assert document["stop_requested"] is False and document["message"] == "Es läuft kein Lernlauf."


def test_abbrechen_of_a_running_run_creates_its_stop_file(capsys, monkeypatch):
    child = _hold()
    try:
        monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
        code, document = call(capsys, "lernen", "--abbrechen")
        assert (code, document["reason"]) == (0, "ok")
        assert document["stop_requested"] is True and document["run"] == RUN and document["pid"] == child.pid
        assert trainstate.stop_path(RUN).exists()
        code, document = call(capsys, "lernstand")
        assert document["learning"]["state"] == "laeuft" and document["learning"]["stop_requested"] is True
    finally:
        _release(child)


# ----------------------------------------------------------------------------- lernstand and status


def test_lernstand_without_any_run(capsys, state_dir):
    code, document = call(capsys, "lernstand")
    assert (code, document["reason"], document["format"]) == (0, "ok", "autocue-lernstand/1")
    assert document["learning"] == trainstate.IDLE and "lernstand/1" in document["features"]
    assert not state_dir.exists()  # read only


def test_a_dead_run_is_reported_as_interrupted_without_writing(capsys):
    _write_status(state="laeuft", run=RUN, pid=999999, device="cpu", device_problem="kein_cuda_build",
                  updated_at="2026-12-04T10:20:00+01:00", last={"run": "20261201-200000", "result": "uebernommen"})
    before = trainstate.status_path().read_bytes()
    code, document = call(capsys, "lernstand")
    learning = document["learning"]
    assert code == 0 and learning["state"] == "bereit" and learning["run"] is None
    assert learning["last"] == {"run": RUN, "finished_at": "2026-12-04T10:20:00+01:00", "result": "fehler",
                                "reason": "unterbrochen", "activated": False, "version": None,
                                "message": "Lernlauf wurde unterbrochen", "device": "cpu",
                                "device_problem": "kein_cuda_build"}
    assert trainstate.status_path().read_bytes() == before


def test_a_broken_status_file_is_the_only_error_state(capsys):
    trainstate.status_path().parent.mkdir(parents=True)
    trainstate.status_path().write_text("{kaputt", encoding="utf-8")
    code, document = call(capsys, "lernstand")
    assert (code, document["reason"]) == (0, "ok") and document["learning"]["state"] == "fehler"
    code, document = call(capsys, "status")
    assert code == 0 and document["learning"]["state"] == "fehler"


def test_lernstand_of_an_unreadable_state_folder_is_a_ledger_error(capsys, monkeypatch):
    def broken(**_):
        raise PermissionError("Zugriff verweigert")

    monkeypatch.setattr(trainstate, "_probe_train_lock", lambda: broken())
    code, document = call(capsys, "lernstand")
    assert (code, document["reason"]) == (6, "ledger_fehler")


def test_while_the_child_waits_for_its_status_the_holders_run_is_shown(capsys):
    _write_status(state="beendet", run="20261201-200000", last={"run": "20261201-200000", "result": "abgebrochen"})
    child = _hold()
    try:
        code, document = call(capsys, "status")
        learning = document["learning"]
        assert learning["state"] == "laeuft" and learning["run"] == RUN and learning["pid"] == child.pid
        assert learning["last"]["result"] == "abgebrochen"  # still the earlier outcome
    finally:
        _release(child)


def test_status_and_lernstand_give_the_same_learning_object(capsys):
    _write_status(state="beendet", run="20261201-200000", last={"run": "20261201-200000", "result": "uebernommen"})
    _, status = call(capsys, "status")
    _, lernstand = call(capsys, "lernstand")
    assert status["learning"] == lernstand["learning"] and status["learning"]["last"]["result"] == "uebernommen"


# ----------------------------------------------------------------------------- the status writer


def test_the_status_writer_writes_at_most_about_once_a_second_and_never_goes_back(tmp_path):
    now = [100.0]
    writer = trainstate.StatusWriter({"state": "laeuft"}, path=tmp_path / "status.json", clock=lambda: now[0])
    assert writer.update(phase="scan", done=0)
    assert not writer.update(done=5)  # within the second: kept, not written
    now[0] += 1.0
    assert writer.update(done=3)  # never back within a phase
    assert json.loads((tmp_path / "status.json").read_text())["done"] == 5
    assert writer.update(force=True, phase="merkmale", done=0)  # a new phase starts at 0
    assert json.loads((tmp_path / "status.json").read_text())["done"] == 0


def test_a_failing_replace_is_retried_counted_and_never_raised(tmp_path, monkeypatch):
    calls = []

    def flaky(source, target):
        calls.append(target)
        if len(calls) <= 2:
            raise PermissionError("gerade geöffnet")
        os.replace(source, target)

    monkeypatch.setattr(trainstate, "_replace", flaky)
    monkeypatch.setattr(trainstate, "WRITE_PAUSE_S", 0.0)
    writer = trainstate.StatusWriter({"state": "laeuft"}, path=tmp_path / "status.json")
    assert writer.update(force=True, done=1) and writer.failures == 2
    monkeypatch.setattr(trainstate, "_replace", lambda s, t: (_ for _ in ()).throw(PermissionError("nie")))
    assert writer.update(force=True, done=2) is False and writer.failures == 2 + trainstate.WRITE_TRIES
    assert json.loads((tmp_path / "status.json").read_text())["done"] == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["status.json"]  # no temporary file left


# ----------------------------------------------------------------------------- a real child process


def _cli(*argv: str, env: dict) -> subprocess.CompletedProcess:
    """autocue as MusicAutomate starts it: -P -B, the code folder on PYTHONPATH."""
    env = {**env, "PYTHONPATH": str(paths.PROJECT_ROOT)}
    return subprocess.run([sys.executable, "-P", "-B", "-m", "autocue", *argv], cwd=paths.PROJECT_ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie of ours does not count
        with open(f"/proc/{pid}/stat", encoding="ascii") as fh:
            return fh.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True


def _wait(condition, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Bedingung nicht erreicht")
        time.sleep(0.1)


@pytest.fixture
def blocked_library(library):
    """A library whose only MP3 is a FIFO: the child's scan blocks on it (holding train.lock) until it is fed."""
    if not hasattr(os, "mkfifo"):
        pytest.skip("os.mkfifo fehlt")
    fifo = library / "Techno" / "blockiert.mp3"
    fifo.parent.mkdir()
    os.mkfifo(fifo)
    yield fifo
    if fifo.exists():
        _feed(fifo)


def _feed(fifo: Path) -> None:
    """Let a reader blocked on the FIFO go on (it reads three bytes and the end)."""
    def writer():
        try:
            fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:  # no reader (any more)
            return
        try:
            os.write(fd, b"xyz")
        finally:
            os.close(fd)

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    thread.join(5)


def test_a_real_start_detaches_the_child_and_a_second_start_is_refused(blocked_library, state_dir):
    env = {**os.environ, paths.PLATFORM_ENV: "win32"}
    started = time.monotonic()
    done = _cli("lernen", "--neu", "--json", env=env)
    parent_s = time.monotonic() - started
    document = json.loads(done.stdout)
    run, pid = document["run"], document["pid"]
    try:
        assert (done.returncode, document["reason"]) == (0, "ok"), done.stderr
        assert _alive(pid)  # the parent has ended, the child goes on
        holder = locks.train_lock(purpose="test").holder()
        assert holder["pid"] == pid and holder["run"] == run and holder["purpose"] == "lernen"
        lernstand = json.loads(_cli("lernstand", "--json", env=env).stdout)["learning"]
        assert lernstand["state"] == "laeuft" and lernstand["run"] == run and lernstand["pid"] == pid
        assert lernstand["phase"] == "scan" and lernstand["log"] == document["log"]

        second = _cli("lernen", "--neu", "--json", env=env)  # a double click
        refused = json.loads(second.stdout)
        assert (second.returncode, refused["reason"], refused["run"], refused["pid"]) == (5, "laeuft_schon", run, pid)
        assert sorted(p.name for p in (state_dir / "train" / "runs").iterdir()) == [run]

        # the run hangs on the FIFO right after reporting it: that held-back report is written all the same
        _wait(lambda: (trainstate.read_status()["done"], trainstate.read_status()["total"]) == (1, 1), 10.0)
        # a second child started past the parent's check waits 10 s for the lock and leaves status.json alone
        status_before = trainstate.status_path().read_bytes()
        other = "20991231-235959"
        trainstate.run_dir(other).mkdir()
        child = _cli("lernen", "--lauf", other, env={**env, paths.STATE_ENV: str(state_dir)})
        assert child.returncode == 5 and trainstate.status_path().read_bytes() == status_before

        stop = json.loads(_cli("lernen", "--abbrechen", "--json", env=env).stdout)
        assert stop["stop_requested"] is True and stop["run"] == run and stop["pid"] == pid
        _feed(blocked_library)
        _wait(lambda: not _alive(pid))
        last = json.loads(_cli("lernstand", "--json", env=env).stdout)["learning"]
        log = Path(document["log"]).read_text(encoding="utf-8")
        assert last["state"] == "bereit" and last["last"]["run"] == run and last["last"]["result"] == "abgebrochen", log
        assert "Stoppdatei" in log
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)
    print(f"Elternprozess lernen --neu: {parent_s:.2f} s")


def test_a_killed_run_is_interrupted_and_a_left_over_stop_file_does_not_end_the_next(blocked_library, state_dir):
    env = {**os.environ, paths.PLATFORM_ENV: "win32"}
    document = json.loads(_cli("lernen", "--neu", "--json", env=env).stdout)
    first, pid = document["run"], document["pid"]
    trainstate.stop_path(first).touch()  # asked to stop, but killed before it looked
    os.kill(pid, signal.SIGKILL)
    _wait(lambda: not _alive(pid))
    learning = json.loads(_cli("lernstand", "--json", env=env).stdout)["learning"]
    assert learning["state"] == "bereit"
    assert (learning["last"]["run"], learning["last"]["result"], learning["last"]["reason"]) == (
        first, "fehler", "unterbrochen")

    time.sleep(1.1)  # the next run id
    document = json.loads(_cli("lernen", "--neu", "--json", env=env).stdout)
    second, pid = document["run"], document["pid"]
    try:
        assert document["reason"] == "ok" and second != first
        learning = json.loads(_cli("lernstand", "--json", env=env).stdout)["learning"]
        assert learning["state"] == "laeuft" and learning["run"] == second and learning["stop_requested"] is False
        assert learning["last"]["run"] == first and learning["last"]["reason"] == "unterbrochen"  # taken over
    finally:
        os.kill(pid, signal.SIGKILL)
        _wait(lambda: not _alive(pid))


# ----------------------------------------------------------------------------- unreadable state folder, progress


@pytest.fixture
def unreadable():
    """chmod 000 on a folder of the state folder for the test (POSIX, not as root); given back afterwards."""
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    taken = []

    def take(folder: Path, mode: int = 0) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        taken.append(folder)
        folder.chmod(mode)

    yield take
    for folder in taken:
        folder.chmod(0o755)


@pytest.mark.parametrize("action", ["--neu", "--auto", "--abbrechen"])
def test_an_unreadable_locks_folder_is_a_ledger_error_for_every_action(capsys, windows, library, unreadable, action):
    """Contract 2: ledger_fehler 6 for lernen; --abbrechen never reports "abgebrochen" (the bridge reads it as a fault)."""
    unreadable(state.locks_dir())
    code, document = call(capsys, "lernen", action)
    assert (code, document["reason"], document["exit"]) == (6, "ledger_fehler", 6), document["message"]
    assert "Zustandsordner" in document["message"] and "learning" in document


@pytest.mark.parametrize("argv", [["lernstand"], ["lernen", "--abbrechen"], ["einrichten", "--library", "<lib>"],
                                  ["status"]])
def test_an_unreadable_state_folder_is_a_ledger_error_not_an_internal_one(capsys, windows, library, unreadable, argv,
                                                                         monkeypatch):
    """Contract 5 and 3.3: the whole state folder unreadable (chmod 000) is ledger_fehler 6, under 3.13 too.

    Python 3.13's Path.exists() raises PermissionError inside an unreadable folder (3.14 says
    False); the model lookup ran before the handler's own error handling and ended the command
    with "Interner Fehler" (exit 1), which MusicAutomate shows as a plain fault. The factory
    folder lies in the state folder as outside of tests (paths.PRODUCTION_DIR = <state>/models/production).
    """
    from autocue import registry

    monkeypatch.setattr(registry, "FACTORY_DIR", state.models_dir() / "production")
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    code, _ = call(capsys, "einrichten", "--library", str(library))
    assert code == 0
    unreadable(state.state_dir())
    code, document = call(capsys, *[str(library) if part == "<lib>" else part for part in argv])
    assert (code, document["reason"], document["exit"]) == (6, "ledger_fehler", 6), document["message"]


@pytest.mark.parametrize("argv", [["modell"], ["modell", "--liste"]])
def test_modell_of_an_unreadable_state_folder_shows_no_model_instead_of_failing(capsys, windows, unreadable, argv,
                                                                               monkeypatch):
    """Contract 8 (modell anzeigen/liste: ok/0): an unreadable state folder is "no model" with a warning, under 3.13 too.

    3.13's Path.is_dir() raised PermissionError in the version listing ("Interner Fehler", exit 1);
    3.14 says False and the command showed the warning about the unreadable pointer.
    """
    from autocue import registry

    monkeypatch.setattr(registry, "FACTORY_DIR", state.models_dir() / "production")
    state.models_dir().mkdir(parents=True)
    unreadable(state.state_dir())
    code, document = call(capsys, *argv)
    assert (code, document["reason"]) == (0, "ok"), document["message"]
    assert document["versions"] == [] and document["model"]["available"] is False


def test_neu_whose_run_folder_cannot_be_created_is_a_ledger_error(capsys, windows, library, unreadable, monkeypatch):
    monkeypatch.setattr(lernen, "spawn_child", lambda *a, **k: pytest.fail("ohne Laufordner startet nichts"))
    unreadable(trainstate.train_root() / trainstate.RUNS_DIR, 0o500)
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (6, "ledger_fehler"), document["message"]


def test_abbrechen_whose_stop_file_cannot_be_created_is_a_ledger_error(capsys, unreadable):
    child = _hold()
    try:
        unreadable(trainstate.run_dir(RUN), 0o500)
        code, document = call(capsys, "lernen", "--abbrechen")
        assert (code, document["reason"]) == (6, "ledger_fehler"), document["message"]
        assert document["stop_requested"] is False and not trainstate.stop_path(RUN).exists()
    finally:
        _release(child)


def test_a_progress_held_back_by_the_one_second_rule_is_written_soon_after(tmp_path, monkeypatch):
    """The run may hang right after a held-back update (a file on a slow drive): it must not look frozen."""
    monkeypatch.setattr(trainstate, "WRITE_EVERY_S", 0.3)
    path = tmp_path / "status.json"
    writer = trainstate.StatusWriter({"state": "laeuft"}, path=path)
    assert writer.update(force=True, phase="scan", done=0, total=None)
    assert not writer.update(done=17, total=17)  # within the interval: not now
    # the timer thread replaces the file first and counts the write a few lines later (StatusWriter._write):
    # wait for both, or a read in between sees the new file with the old count
    _wait(lambda: json.loads(path.read_text())["done"] == 17 and writer.writes >= 2, timeout_s=5.0)
    assert json.loads(path.read_text())["total"] == 17 and writer.writes == 2
    writer.fields.update(state="beendet")
    assert writer.write(final=True)
    time.sleep(0.5)
    assert json.loads(path.read_text())["state"] == "beendet" and writer.writes == 3  # nothing after the last write
