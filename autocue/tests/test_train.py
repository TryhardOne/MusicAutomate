"""The training run (autocue.train) on a small synthetic library (contract Einrichtung 4, 5).

The library: tests/lernlauf_audio.py, ten tracks whose cues follow a rule the audio shows (the
first bar of a breakdown, the drop, eight bars after it). The recipe is the real one with fewer
crnn epochs and members (SMALL), so a run takes seconds; two worker processes, two fit threads.
Everything runs in this process: "lernen --neu" gets a spawner that runs the child's command
line through cli.main right away.
"""

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import lernlauf_audio as la
import pytest
from test_grundlage import code_snapshot

from autocue import cli, features, locks, paths, registry, state, train, trainstate
from autocue.commands import lernen
from autocue.ensemble import RECIPE
from autocue.fitcontrol import ComponentStart, EpochDone, TrainingStopped

SMALL = tuple(replace(c, config={**c.config, "epochs": 4, "members": 2}) if c.name == "crnn" else c for c in RECIPE)
WORKERS = 2


@pytest.fixture(scope="session")
def audio_cache(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("lernlauf_audio")


@pytest.fixture
def small(monkeypatch):
    """The small recipe and two workers / fit threads (test machine: at most 4 threads per test)."""
    monkeypatch.setattr(train, "RECIPE", SMALL)
    monkeypatch.setattr(features, "default_workers", lambda: WORKERS)


@pytest.fixture
def lib(tmp_path, monkeypatch, audio_cache, small) -> Path:
    root = tmp_path / "Musik" / "Library"
    la.write_library(root, la.rule_tracks(10), audio_cache)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", root)  # vorschlag's copy (as the next process would see it)
    monkeypatch.setenv(paths.LIBRARY_ENV, str(root))
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    return root


class InProcessChild:
    """lernen.spawn_child replacement: runs the child's command line through cli.main at once."""

    def __init__(self) -> None:
        self.codes: list[int] = []
        self.commands: list[list[str]] = []

    def __call__(self, command, *, cwd, env, log):
        assert command[:4] == [command[0], "-P", "-B", "-m"] and command[4] == "autocue"
        assert env[paths.STATE_ENV] == str(state.state_dir().resolve())
        self.commands.append(command)
        self.codes.append(cli.main(command[5:], serato_check=lambda: []))
        return _Exited(self.codes[-1])


class _Exited:
    pid = 4242

    def __init__(self, code: int) -> None:
        self.code = code

    def poll(self) -> int:
        return self.code


@pytest.fixture
def child(monkeypatch) -> InProcessChild:
    spawner = InProcessChild()
    monkeypatch.setattr(lernen, "spawn_child", spawner)
    return spawner


def call(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"], serato_check=lambda: [])
    return code, json.loads(capsys.readouterr().out)


def last_of(capsys) -> dict:
    capsys.readouterr()  # what the run printed (in the child: lauf.log)
    code, document = call(capsys, "lernstand")
    assert code == 0 and document["learning"]["state"] == "bereit"
    return document["learning"]["last"]


def ledger_events() -> list[str]:
    path = state.ledger_path()
    if not path.exists():
        return []
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [e["event"] for e in events if isinstance(e, dict) and "event" in e]


def tree(folder: Path) -> dict[str, tuple[int, int]]:
    if not folder.exists():
        return {}
    return {p.relative_to(folder).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


# ----------------------------------------------------------------------------- end to end


def test_end_to_end_on_a_computer_that_is_set_up(lib, child, capsys, monkeypatch, tmp_path, audio_cache, state_dir):
    """einrichten --pruefen -> einrichten -> lernen --neu -> lernstand -> modell --verwenden -> vorschlag."""
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    monkeypatch.setenv(paths.DATA_ENV, str(tmp_path / "daten"))
    code_before, data_before = code_snapshot(), tree(paths.DATA_ROOT)
    library_before = tree(lib)

    code, check = call(capsys, "einrichten", "--pruefen", "--library", str(lib))
    assert code == 0 and check["ready"] is True and check["library"]["examples"] == 10
    code, _ = call(capsys, "einrichten", "--library", str(lib))
    assert code == 0 and state.machine_allowed()

    code, started = call(capsys, "lernen", "--neu")
    assert (code, started["reason"], child.codes) == (0, "ok", [0]), started
    assert started["learning"]["state"] == "bereit"

    last = last_of(capsys)
    assert last["result"] == "uebernommen" and last["reason"] is None and last["activated"] is False
    assert last["examples"] == check["library"]["examples"] == 10  # the same choice as einrichten --pruefen
    assert last["skipped_files"] == 0 and last["trained"] + last["held_out"] == 10 and last["held_out"] >= 2
    assert last["device"] == "cpu" and last["device_problem"] == "kein_cuda_build"
    assert last["message"] == f"Neues Modell aus {last['trained']} Tracks gebaut (noch nicht aktiv)."
    assert set(last["phases_s"]) == set(trainstate.PHASES)
    assert abs(sum(last["phases_s"].values()) - last["duration_s"]) < 1.0  # the phases cover the run
    assert last["active_before"] is None
    quality = last["quality"]
    assert quality["n_tracks"] == last["held_out"] and quality["n_cues"] == 3 * last["held_out"]
    assert quality["f1"] is not None and 0.0 <= quality["f1"] <= 1.0 and quality["cues_per_track"] == 3.0
    assert set(quality["baseline"]) == {"precision", "recall", "f1"}
    assert quality["delta_f1"] is None or set(quality["delta_f1"]) == {"value", "ci_low", "ci_high"}
    assert sum(last["named"].values()) == 0  # the rule's cues have no names

    version = last["version"]
    ref = registry.read_version(version)
    assert ref.status == "accepted" and ref.n_train == last["trained"]
    manifest = registry.training_manifest(ref)
    assert len(manifest) == 10 and {row["fold"] for row in manifest} >= {-1}
    assert registry.read_pointer() is None and ledger_events() == []  # built, not switched to

    code, _ = call(capsys, "modell", "--verwenden", version)
    assert code == 0 and registry.active().ref.id == version and ledger_events() == ["model_switched"]

    paths_new = la.write_library(lib, la.new_tracks(), audio_cache)
    code, proposed = call(capsys, "vorschlag", *map(str, paths_new.values()))
    assert code == 0, proposed
    # the small model of this test does not find every cue: at least one new track gets cues, none fails
    statuses = [track["status"] for track in proposed["files"]]
    assert "vorschlag" in statuses and set(statuses) <= {"vorschlag", "kein_vorschlag"}, proposed["files"]
    assert all(track["cues"] for track in proposed["files"] if track["status"] == "vorschlag")

    assert code_snapshot() == code_before and tree(paths.DATA_ROOT) == data_before
    assert {k: v for k, v in tree(lib).items() if "/Neu" not in k} == library_before
    written = {p.relative_to(state_dir).parts[0] for p in state_dir.rglob("*") if p.is_file()}
    assert written <= {"einrichtung.json", "train", "models", "cache", "locks", "ledger", "ledger_mirror"}, written


def test_tracks_autocue_wrote_are_never_learned_from(lib, child, capsys, audio_cache, monkeypatch, tmp_path):
    """Never learn from own cues: after "vorschlag --schreiben" the next run counts those files as tool_only."""
    monkeypatch.setattr(cli, "BACKUPS_DIR", tmp_path / "backups")
    call(capsys, "lernen", "--neu")
    first = last_of(capsys)
    call(capsys, "modell", "--verwenden", first["version"])
    new = la.write_library(lib, la.new_tracks(), audio_cache)
    code, written = call(capsys, "vorschlag", "--schreiben", *map(str, new.values()))
    assert code == 0, written.get("message")
    n_written = [t["status"] for t in written["files"]].count("geschrieben")
    assert n_written >= 1, written["files"]

    _, check = call(capsys, "einrichten", "--pruefen", "--library", str(lib))
    assert check["library"]["tool_only"] == n_written and check["library"]["examples"] == 10
    code, _ = call(capsys, "lernen", "--neu")
    second = last_of(capsys)
    assert code == 0 and second["result"] == "uebernommen" and second["examples"] == 10
    index = trainstate.run_dir(second["run"]) / trainstate.INDEX_FILE
    assert not any("/Neu" in json.loads(line)["rel_path"] for line in index.read_text(encoding="utf-8").splitlines())
    assert second["active_before"]["version"] == first["version"]
    assert second["active_before"]["quality"]["f1"] == first["quality"]["f1"]
    assert second["version"] != first["version"] and registry.active().ref.id == first["version"]


# ----------------------------------------------------------------------------- the rules of a run


def test_too_few_examples_end_the_run_as_a_failure(tmp_path, monkeypatch, audio_cache, small, child, capsys):
    root = tmp_path / "Library"
    la.write_library(root, la.rule_tracks(6), audio_cache)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (1, "fehler") and document["message"].startswith("Zu wenige")
    last = last_of(capsys)
    assert (last["result"], last["reason"], last["examples"]) == ("fehler", "zu_wenig_beispiele", 6)
    assert set(last["phases_s"]) == {"scan"} and not state.models_dir().exists()


def test_a_track_whose_only_cue_lies_beyond_the_decoded_audio_is_skipped(lib, audio_cache, capsys, child):
    """The check counts with the tag duration, the training with the decoded bars (contract 5).

    The file is cut in half after tagging: its Xing header still gives the full duration (the
    cue on bar 30 is reachable for the check), the decoder ends near bar 20.
    """
    spec = la.TrackSpec("Kurz - Abgeschnitten.mp3", (6, 10))
    path = la.write_track(spec, lib / "Techno" / spec.name, audio_cache, cues=[(la.cue_ms(30), "")])
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    _, check = call(capsys, "einrichten", "--pruefen", "--library", str(lib))
    assert check["library"]["examples"] == 11
    code, _ = call(capsys, "lernen", "--neu")
    last = last_of(capsys)
    assert code == 0 and last["examples"] == 11 and last["skipped_files"] == 1
    assert last["trained"] + last["held_out"] == 10


def test_a_stop_file_ends_the_run_between_epochs_and_nothing_is_committed(lib, monkeypatch, capsys):
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    seen = []
    original = train.TrainingRun._fit_event

    def fit_event(self, event):
        seen.append(event)
        if isinstance(event, EpochDone) and event.component == "crnn" and event.epoch == 2:
            trainstate.stop_path(run).touch()
        return original(self, event)

    monkeypatch.setattr(train.TrainingRun, "_fit_event", fit_event)
    assert train.child_main(run) == train.EXIT_NOT_DONE
    last = last_of(capsys)
    assert last["result"] == "abgebrochen" and last["reason"] is None and last["version"] is None
    epochs = [e for e in seen if isinstance(e, EpochDone)]
    assert (epochs[-1].component, epochs[-1].epoch) == ("crnn", 2)  # stopped at the epoch's end
    assert not state.models_dir().exists() or list(state.models_dir().iterdir()) == []
    assert not locks.train_lock(purpose="test").probe()


def test_a_stop_before_the_commit_removes_the_staged_version(lib, monkeypatch, capsys):
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    def stop_then_commit(version, meta):
        raise AssertionError("committed despite the stop file")

    original_update = trainstate.StatusWriter.update

    def update(self, *, force=False, **fields):
        if fields.get("done") == 2 and self.fields.get("phase") == "speichern":
            trainstate.stop_path(run).touch()
        return original_update(self, force=force, **fields)

    monkeypatch.setattr(registry, "commit", stop_then_commit)
    monkeypatch.setattr(trainstate.StatusWriter, "update", update)
    assert train.child_main(run) == train.EXIT_NOT_DONE
    assert last_of(capsys)["result"] == "abgebrochen"
    assert list(state.models_dir().iterdir()) == []


def test_an_unexpected_error_is_intern_with_the_traceback_in_the_log(lib, monkeypatch, capsys):
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)

    def broken(*args, **kwargs):
        raise RuntimeError("kaputt im Test")

    monkeypatch.setattr(features, "run_batch", broken)
    assert train.child_main(run) == train.EXIT_NOT_DONE
    err = capsys.readouterr().err
    assert "Traceback" in err and "RuntimeError: kaputt im Test" in err  # stderr is lauf.log in the child
    last = last_of(capsys)
    assert (last["result"], last["reason"]) == ("fehler", "intern") and set(last["phases_s"]) == {"scan", "merkmale"}


def test_a_failing_status_write_never_stops_the_run(lib, monkeypatch, capsys):
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    calls = []

    def flaky(source, target):
        calls.append(1)
        if len(calls) % 2:
            raise PermissionError("gerade geöffnet")
        os.replace(source, target)

    monkeypatch.setattr(trainstate, "_replace", flaky)
    monkeypatch.setattr(trainstate, "WRITE_PAUSE_S", 0.0)
    assert train.child_main(run) == train.EXIT_DONE
    status = trainstate.read_status()
    assert status["state"] == "beendet" and status["last"]["result"] == "uebernommen"
    assert status["status_write_failures"] >= 1


def test_the_lock_names_the_run_and_a_busy_lock_leaves_the_status_alone(monkeypatch):
    run = "20261204-101500"
    trainstate.run_dir(run).mkdir(parents=True)
    monkeypatch.setattr(train, "LOCK_WAIT_S", 0.2)
    with locks.train_lock(purpose="lernen", run="20261204-090000") as held:
        assert held.holder()["run"] == "20261204-090000"
        assert train.child_main(run) == train.EXIT_LOCK
    assert not trainstate.status_path().exists()


# ----------------------------------------------------------------------------- progress and device


def test_the_epoch_detail_never_runs_backwards_after_the_cpu_fallback(tmp_path):
    run = train.TrainingRun("20261204-101500")
    run.writer = trainstate.StatusWriter({}, path=tmp_path / "status.json")
    details = []
    for event in (ComponentStart(2, 4, "crnn"), EpochDone("crnn", 1, 3, 1, 50), EpochDone("crnn", 1, 3, 2, 50),
                  EpochDone("crnn", 1, 3, 1, 50), EpochDone("crnn", 2, 3, 1, 50),
                  ComponentStart(3, 4, "structnet"), EpochDone("structnet", 1, 4, 7, 40)):
        run._fit_event(event)
        details.append((run.writer.fields["done"], run.writer.fields["detail"]))
    assert details == [
        (1, "crnn"),
        (1, "crnn: Teilmodell 1 von 3, Epoche 1 von 50"),
        (1, "crnn: Teilmodell 1 von 3, Epoche 2 von 50"),
        (1, "crnn: neu ohne Grafikkarte, Teilmodell 1 von 3, Epoche 1 von 50"),
        (1, "crnn: neu ohne Grafikkarte, Teilmodell 2 von 3, Epoche 1 von 50"),
        (2, "structnet"),
        (2, "structnet: Teilmodell 1 von 4, Epoche 7 von höchstens 40"),
    ]


def test_a_stop_file_raises_in_the_callbacks(tmp_path):
    run = train.TrainingRun("20261204-101500")
    run.writer = trainstate.StatusWriter({}, path=tmp_path / "status.json")
    run.stop_file = tmp_path / "stop"
    run.stop_file.touch()
    with pytest.raises(TrainingStopped):
        run._fit_event(EpochDone("crnn", 1, 3, 1, 50))
    with pytest.raises(TrainingStopped):
        run._progress(1, 10)


def test_out_of_memory_on_the_card_keeps_cuda_with_its_own_problem(lib, monkeypatch, capsys):
    """The device decision comes from device.probe; a component's CPU fallback note goes into detail and message."""
    from autocue import device
    from autocue.ensemble import EnsembleModel

    monkeypatch.setattr(device, "probe", lambda: {"device": "cuda", "problem": None, "detail": None})
    note = "crnn: Grafikspeicher reicht nicht (CUDA out of memory); die Komponente wurde einmal auf der CPU gerechnet"
    fit = EnsembleModel.fit

    def fit_with_note(self, tracks, progress=None):
        fit(self, tracks, progress)
        self.notes.append(note)

    monkeypatch.setattr(EnsembleModel, "fit", fit_with_note)
    built = []
    monkeypatch.setattr(train, "_on_cpu", lambda c: built.append(c) or c)
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    assert train.child_main(run) == train.EXIT_DONE
    last = last_of(capsys)
    assert (last["device"], last["device_problem"]) == ("cuda", "speicher_reicht_nicht")
    assert last["message"].endswith(f"{note}.") and built == []  # "cuda": the recipe stays as it is
    assert registry.read_version(last["version"]).path.joinpath("version.json").read_text(encoding="utf-8").count(note)


def test_a_full_card_at_the_start_runs_on_the_cpu_like_any_other_reason(lib, monkeypatch, capsys):
    """Paket A9 F1: the run asks the real device.probe; a card whose memory is full gives "cpu" / "karte_voll"."""
    from test_device import fake_torch

    from autocue import device

    real_probe, card = device.probe, fake_torch(fail_at={"ones": RuntimeError("CUDA error: out of memory")})

    def probe_with_a_full_card():
        """The real probe against a card whose memory another program holds (the training keeps the real torch)."""
        with monkeypatch.context() as patch:
            patch.setitem(sys.modules, "torch", card)
            return real_probe()

    monkeypatch.setattr(device, "probe", probe_with_a_full_card)
    on_cpu, moved = train._on_cpu, []
    monkeypatch.setattr(train, "_on_cpu", lambda c: moved.append(c.name) or on_cpu(c))
    write, written = trainstate.StatusWriter._write, []

    def recording(self, final):
        done = write(self, final)
        if done and self.path == trainstate.status_path():
            written.append(trainstate.read_status())  # what lernstand reads while the run goes on
        return done

    monkeypatch.setattr(trainstate.StatusWriter, "_write", recording)
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    assert train.child_main(run) == train.EXIT_DONE
    assert moved == [c.name for c in SMALL]  # every component built for the CPU, as for any other reason
    log = capsys.readouterr().out
    assert "'problem': 'karte_voll'" in log and "Training auf cpu mit" in log
    known = [(s["device"], s["device_problem"]) for s in written if s.get("device") is not None]  # from the decision on
    assert known and set(known) == {("cpu", "karte_voll")}
    last = last_of(capsys)
    assert last["result"] == "uebernommen" and (last["device"], last["device_problem"]) == ("cpu", "karte_voll")


def test_forcing_the_cpu_builds_every_neural_model_for_the_cpu(monkeypatch):
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)  # a card the probe found unusable
    crnn = next(c for c in SMALL if c.name == "crnn")
    model = train._on_cpu(crnn).build()
    assert model.device.type == "cpu"
    from dataclasses import asdict

    assert asdict(train._on_cpu(crnn)) == asdict(crnn)  # the saved recipe is the same


# ----------------------------------------------------------------------------- hard kills, too few examples, ETA

DIE_IN_SPEICHERN = """
import os, signal, sys
from dataclasses import replace
from autocue import features, registry, train
from autocue.ensemble import RECIPE
train.RECIPE = tuple(replace(c, config={**c.config, "epochs": 4, "members": 2}) if c.name == "crnn" else c
                     for c in RECIPE)
features.default_workers = lambda: 2
registry.commit = lambda version, meta, **kw: os.kill(os.getpid(), signal.SIGKILL)  # dies with the model staged
sys.exit(train.child_main(sys.argv[1]))
"""


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="kill -9 gibt es nur unter POSIX")
def test_a_run_removes_the_staged_model_a_hard_killed_run_left_in_models(lib, capsys):
    """A run killed in "speichern" (power cut, kill -9) cannot clean up; the next run does, under train.lock."""
    dead = trainstate.new_run_id()
    trainstate.run_dir(dead).mkdir(parents=True)
    env = {**os.environ, "PYTHONPATH": str(paths.PROJECT_ROOT)}
    process = subprocess.run([sys.executable, "-P", "-B", "-c", DIE_IN_SPEICHERN, dead], cwd=trainstate.run_dir(dead),
                             env=env, capture_output=True, text=True, timeout=300)
    assert process.returncode == -signal.SIGKILL, process.stdout + process.stderr
    staged = sorted(p.name for p in state.models_dir().iterdir())
    assert len(staged) == 1 and staged[0].endswith(registry.STAGE_SUFFIX)  # a whole model, left behind
    (state.models_dir() / (staged[0] + ".old")).mkdir()  # what a save_production killed midway leaves, too
    assert last_of(capsys)["reason"] == "unterbrochen"

    following = trainstate.new_run_id()
    trainstate.run_dir(following).mkdir(parents=True)
    assert train.child_main(following) == train.EXIT_DONE
    last = last_of(capsys)
    assert sorted(p.name for p in state.models_dir().iterdir()) == [last["version"]]


def test_too_few_examples_left_after_the_feature_step_end_the_run(tmp_path, monkeypatch, audio_cache, small, child,
                                                                  capsys):
    """Two genre groups split well with 6 tracks; the minimum (7) still counts after the feature step."""
    from autocue import trainset

    assert trainset.minimum_examples() == 7
    root = tmp_path / "Library"
    specs = la.rule_tracks(6)
    la.write_library(root, specs[:3], audio_cache, folder="Techno")
    la.write_library(root, specs[3:], audio_cache, folder="House")
    spec = la.TrackSpec("Kurz - Abgeschnitten.mp3", (6, 10))  # its only cue lies beyond the decoded audio
    path = la.write_track(spec, root / "Techno" / spec.name, audio_cache, cues=[(la.cue_ms(30), "")])
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    code, document = call(capsys, "lernen", "--neu")
    assert (code, document["reason"]) == (1, "fehler")
    last = last_of(capsys)
    assert (last["result"], last["reason"], last["examples"], last["skipped_files"]) == (
        "fehler", "zu_wenig_beispiele", 7, 1)
    assert last["message"].startswith("Zu wenige") and "6" in last["message"]
    assert set(last["phases_s"]) == {"scan", "merkmale"} and not state.models_dir().exists()


def _report(rows: list[tuple[int, int, int]]) -> dict:
    """A report of evaluate.evaluate as far as quality_of and compare_reports read it; rows (hits, n_pred, n_true)."""
    hits, n_pred, n_true = (sum(column) for column in zip(*rows))
    precision, recall = hits / n_pred, hits / n_true
    return {
        "n_tracks": len(rows), "n_true": n_true, "n_pred": n_pred,
        "exact": {"precision": precision, "recall": recall, "f1": 2 * precision * recall / (precision + recall or 1)},
        "tracks": [[f"t{i}", None, "techno", p, t, h] for i, (h, p, t) in enumerate(rows)],
        "tracks_columns": ["track_id", "fold", "cluster", "n_pred", "n_true", "hits_exact"],
    }


def test_delta_f1_needs_enough_held_out_tracks_for_its_95_percent_range():
    """With 2 tracks the paired bootstrap knows 3 samples; equal tracks give a range of width 0 (contract 5: null)."""
    n = train.DELTA_MIN_TRACKS
    tail = train.DELTA_TAIL
    assert (n - 1) ** (2 - n) >= tail > n ** (1 - n)  # the derivation at the constant
    for size, expected in ((2, None), (n - 1, None), (n, "range")):
        quality = train.quality_of(_report([(3, 3, 3)] * size), _report([(1, 3, 3)] * size))
        assert quality["f1"] == 1.0 and quality["n_tracks"] == size
        if expected is None:
            assert quality["delta_f1"] is None, size
        else:
            assert set(quality["delta_f1"]) == {"value", "ci_low", "ci_high"}


def test_version_json_holds_the_duration_and_every_phase(lib, capsys):
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    assert train.child_main(run) == train.EXIT_DONE
    last = last_of(capsys)
    document = json.loads((registry.version_dir(last["version"]) / registry.VERSION_FILE).read_text(encoding="utf-8"))
    assert set(document["phases_s"]) == set(trainstate.PHASES)
    assert 0 < document["duration_s"] <= last["duration_s"]
    assert abs(sum(document["phases_s"].values()) - document["duration_s"]) < 1.0


def _fake_run(tmp_path, now: list[float]) -> train.TrainingRun:
    run = train.TrainingRun("20261204-101500", clock=lambda: now[0])
    run.writer = trainstate.StatusWriter({"unit": "tracks", "phase": "x"}, path=tmp_path / "status.json",
                                         clock=lambda: now[0])
    return run


def test_the_eta_of_the_feature_phase_comes_only_from_the_tracks_computed_now(tmp_path, monkeypatch):
    """3000 of 3050 tracks come from the feature cache: they say nothing about the 50 still to compute."""
    from types import SimpleNamespace

    from autocue.fitcontrol import TrackDone

    now = [0.0]
    run = _fake_run(tmp_path, now)
    records = [SimpleNamespace(id=f"t{i}") for i in range(3050)]
    monkeypatch.setattr(features, "pending_records", lambda recs, cache: list(recs)[-50:])
    seen = []

    def batch(pending, cache, progress):
        seen.append((run.writer.fields["done"], run.writer.fields["eta_s"]))  # nothing computed yet
        now[0] += 20.0
        progress(TrackDone(1, 50, "x.mp3", True))
        seen.append((run.writer.fields["done"], run.writer.fields["eta_s"]))
        raise TrainingStopped("Ende der Probe")

    monkeypatch.setattr(features, "run_batch", batch)
    with pytest.raises(TrainingStopped):
        run._features(records)
    assert seen == [(3000, None), (3001, 980)]


def test_the_eta_of_the_scan_is_null_once_files_came_from_the_scan_cache(tmp_path, monkeypatch):
    from autocue import trainset

    root = tmp_path / "Library"
    root.mkdir()
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    now = [0.0]
    run = _fake_run(tmp_path, now)
    seen = []

    def scan(_root, *, scans, progress):
        progress(1, 10, root / "a.mp3")  # before the first file: nothing measured
        seen.append(run.writer.fields["eta_s"])
        now[0] += 5.0
        scans.scanned = 1
        progress(2, 10, root / "b.mp3")  # one file read in 5 s, nine to go
        seen.append(run.writer.fields["eta_s"])
        scans.hits = 1
        progress(3, 10, root / "c.mp3")  # one came from the cache: the rest may or may not
        seen.append(run.writer.fields["eta_s"])
        raise TrainingStopped("Ende der Probe")

    monkeypatch.setattr(trainset, "scan_library", scan)
    with pytest.raises(TrainingStopped):
        run._scan()
    assert seen == [None, 45, None]


SLOW_WORKER_SITE = """
import os

if os.environ.get("AUTOCUE_TEST_SLOW_WORKER"):
    import time

    from autocue import features

    _original = features.process_record

    def slow_process_record(record, cache_dir):
        with open(os.path.join(os.environ["AUTOCUE_TEST_BUSY_DIR"], str(os.getpid())), "w"):
            pass  # this worker computes now
        time.sleep(float(os.environ["AUTOCUE_TEST_SLOW_WORKER"]))
        return _original(record, cache_dir)

    features.process_record = slow_process_record
"""
FEATURE_RUN = """
import sys
from autocue import features
from autocue.library import TrackRecord

records = [TrackRecord(id=f"t{i}", path=f"/fehlt/{i}.mp3", rel_path=f"x/{i}.mp3", genre_folder="x",
                       genre_cluster="other", tcon=None, bpm_tag=None, duration_s=None, size=0, mtime=0.0, grid=None,
                       has_markers2=False, has_markers_v1=False, has_grid=True, usable=True) for i in range(8)]
if __name__ == "__main__":
    print("start", flush=True)
    features.run_batch(records, sys.argv[1], workers=2)
"""


def _marked(mark: str, but: int) -> list[int]:
    """Live processes (not zombies) whose environment carries mark, except but."""
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) == but:
            continue
        try:
            with open(f"/proc/{name}/environ", "rb") as fh:
                if mark.encode() not in fh.read():
                    continue
            with open(f"/proc/{name}/stat", encoding="ascii") as fh:
                if fh.read().split(")")[-1].split()[0] != "Z":
                    found.append(int(name))
        except OSError:
            continue
    return sorted(found)


@pytest.mark.skipif(not os.path.isdir("/proc") or not hasattr(signal, "SIGKILL"), reason="braucht /proc und kill -9")
def test_feature_workers_end_when_the_run_dies_hard(tmp_path):
    """kill -9 on the run while workers compute: no worker computes on (and keeps lauf.log open) as an orphan."""
    import uuid

    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "sitecustomize.py").write_text(SLOW_WORKER_SITE, encoding="utf-8")
    script = tmp_path / "merkmale.py"
    script.write_text(FEATURE_RUN, encoding="utf-8")
    busy = tmp_path / "busy"
    busy.mkdir()
    mark = f"AUTOCUE_TEST_MARK={uuid.uuid4().hex}"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path / "site"), str(paths.PROJECT_ROOT)]),
           "AUTOCUE_TEST_SLOW_WORKER": "60", "AUTOCUE_TEST_BUSY_DIR": str(busy),
           "AUTOCUE_TEST_MARK": mark.split("=")[1], "OMP_NUM_THREADS": "1"}
    run = subprocess.Popen([sys.executable, "-P", "-B", str(script), str(tmp_path / "features")], cwd=tmp_path,
                           env=env, stdout=subprocess.PIPE, text=True)
    try:
        assert run.stdout.readline().strip() == "start"
        deadline = time.monotonic() + 30
        while len(list(busy.iterdir())) < 2:  # both workers compute (sleep in their first track)
            assert time.monotonic() < deadline, "Arbeiter nicht gestartet"
            time.sleep(0.2)
        workers = sorted(int(p.name) for p in busy.iterdir())
        assert set(workers) <= set(_marked(mark, run.pid))
        os.kill(run.pid, signal.SIGKILL)
        run.wait(timeout=30)
        deadline = time.monotonic() + 20  # far below the 60 s of a track: only the watch ends them
        while _marked(mark, run.pid):
            if time.monotonic() > deadline:
                raise AssertionError(f"Waisen nach kill -9: {_marked(mark, run.pid)}")
            time.sleep(0.2)
    finally:
        if run.poll() is None:
            run.kill()
        run.stdout.close()
        for pid in _marked(mark, run.pid):
            os.kill(pid, signal.SIGKILL)


# ----------------------------------------------------------------------------- patient renames (paket A6)


class _Renames:
    """state._rename stand-in: for every target the pattern matches, the first `fail` attempts raise PermissionError."""

    def __init__(self, pattern: str, fail: int | None) -> None:
        import re

        self.pattern, self.fail = re.compile(pattern), fail
        self.seen: dict[str, int] = {}

    def __call__(self, source, target) -> None:
        name = Path(target).name
        if self.pattern.fullmatch(name):
            n = self.seen[name] = self.seen.get(name, 0) + 1
            if self.fail is None or n <= self.fail:
                raise PermissionError(f"Versuch {n}: Zugriff verweigert")
        os.replace(source, target)


_VERSION = r"v-\d{8}-\d{4}"


def _no_waiting(monkeypatch) -> None:
    """state._sleep without waiting; a helper without an upper bound ends the run instead of looping."""
    pauses = []

    def pause(seconds: float) -> None:
        pauses.append(seconds)
        if len(pauses) > 3 * state.RENAME_TRIES:
            raise AssertionError("replace_patiently has no upper bound")

    monkeypatch.setattr(state, "_sleep", pause)


def _tool_track(root: Path, cache: Path) -> Path:
    """An 11th track whose cues autocue wrote: the run's pass digests it, so the run saves digests.jsonl."""
    from autocue.audio_identity import file_digests
    from autocue.ledger import MARKER_DESCS, PLANNED, WRITTEN, GridInfo, Ledger, LedgerCue, track_data
    from autocue.serato_tags import BEATGRID, read_geobs

    spec = la.new_tracks()[0]  # other audio than the rule tracks: no copy of an example
    path = la.write_track(spec, root / "Techno" / spec.name, cache, cues=[(la.cue_ms(b), "") for b in spec.cue_bars])
    geobs, digests = read_geobs(path), file_digests(path)
    cues = [LedgerCue(slot, la.cue_ms(bar), "", "cc0000", "", score=0.9).to_dict()
            for slot, bar in enumerate(spec.cue_bars)]
    ledger = Ledger()
    with locks.write_lock(purpose="test"):
        planned = ledger.append(
            PLANNED, origin="cli", run="20261204-120000",
            track=track_data(path, strict=digests.strict, tolerant=digests.tolerant, library_root=root),
            grid=GridInfo.from_frame(geobs[BEATGRID]).to_dict(), markers_before=dict.fromkeys(MARKER_DESCS),
            markers_after={desc: None for desc in MARKER_DESCS}, cues=cues,
            model={"version": "werk-20261116", "created": None, "path": None, "decode": None},
            proposal={"features_source": "audio", "genre_cluster": "techno"}, backup_record=None,
        )
        ledger.append(WRITTEN, origin="cli", run="20261204-120000", ref=planned.id, file=None, verified="read_back")
    return path


def test_renames_that_fail_twice_end_in_a_committed_version_and_the_log_says_so(lib, monkeypatch, capsys, audio_cache):
    """Every rename of the save path and every file the run replaces patiently fails twice, then works."""
    _tool_track(lib, audio_cache)
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    renames = _Renames(r".*", fail=2)
    monkeypatch.setattr(state, "_rename", renames)
    _no_waiting(monkeypatch)
    assert train.child_main(run) == train.EXIT_DONE
    log = capsys.readouterr().out  # stdout of the child: lauf.log
    last = last_of(capsys)
    assert last["result"] == "uebernommen" and last["reason"] is None
    version = last["version"]
    folder = registry.version_dir(version)
    assert {p.name for p in folder.iterdir()} >= {registry.VERSION_FILE, registry.PRODUCTION_FILE,
                                                  registry.MODEL_SUBPATH, registry.MANIFEST_FILE}
    assert [p.name for p in state.models_dir().iterdir()] == [version]  # no stage rest
    stage = version + registry.STAGE_SUFFIX
    expected = {version, stage, registry.VERSION_FILE, registry.MANIFEST_FILE, "scan.jsonl", "digests.jsonl",
                trainstate.INDEX_FILE}
    assert expected <= set(renames.seen) and all(n == 3 for n in renames.seen.values()), renames.seen
    for name in expected:
        assert any(name in line and "erst im 3. Versuch" in line for line in log.splitlines()), (name, log)


@pytest.mark.parametrize("target", [_VERSION, _VERSION + r"\.new"], ids=["commit", "save_production"])
def test_a_rename_that_keeps_failing_ends_the_run_as_intern_and_leaves_no_model(lib, monkeypatch, capsys, target):
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)
    renames = _Renames(target, fail=None)
    monkeypatch.setattr(state, "_rename", renames)
    _no_waiting(monkeypatch)
    assert train.child_main(run) == train.EXIT_NOT_DONE
    assert list(renames.seen.values()) == [state.RENAME_TRIES]
    assert "PermissionError" in capsys.readouterr().err
    last = last_of(capsys)
    assert (last["result"], last["reason"], last["version"]) == ("fehler", "intern", None)
    assert list(state.models_dir().iterdir()) == []  # no version, no stage, no <stage>.new
