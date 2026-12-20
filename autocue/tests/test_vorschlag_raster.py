"""vorschlag with the grid check (contract autocue-ma/1, section 9) and next to a running training run.

The tracks are synthetic grooves (tests/gridcheck_audio.py) with a Serato grid that holds
("stable") or that the audio leaves at bar 60 ("jump"), as tagged copies in a temporary
library; the model is tests/fake_cue_model.FakeCueModel; the Serato check is injected.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import threadpoolctl
import torch

import gridcheck_audio as ga
import serato_fixtures
from autocue import cli, features, gridcheck, locks, paths, predict
from autocue.audio import mp3_header
from autocue.features import frame_features, header_lag_s
from fake_cue_model import write_production

RUN = "20261204-101500"
HOLD_CHILD = """
import sys, time
from autocue import locks
lock = locks.train_lock(purpose="lernen", run=sys.argv[1]).acquire()
print("gesperrt", flush=True)
time.sleep(120)
"""
DURATION_S = 180.0  # 105 bars at 140 bpm, as in tests/test_gridcheck.py
JUMP_BAR = 60
GRID_STATES = {"vorschlag", "geschrieben", "nicht_geschrieben", "kein_vorschlag"}  # contract 9: items with a proposal


@pytest.fixture(scope="session")
def grooves(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Tagged MP3s (outside any library) of a stable and a jumping groove; copy before use."""
    folder = tmp_path_factory.mktemp("raster")
    made = {}
    for name, offset in (("stable", ga.no_offset), ("jump", ga.jump_at(bar=JUMP_BAR, by_s=0.04))):
        source = ga.to_mp3(ga.render(ga.GRID, ga.LAG_S, DURATION_S, offset_s=offset), folder / f"{name}.src.mp3")
        lag = header_lag_s(mp3_header(source))
        frame = serato_fixtures.beatgrid_frame(ga.GRID.positions_s[0] - ga.LAG_S + lag, ga.GRID.bpm)
        made[name] = serato_fixtures.write_tagged(source, folder / f"{name}.mp3", beatgrid=frame)
    return made


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "Musik" / "Library"
    root.mkdir(parents=True)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "BACKUPS_DIR", tmp_path / "backups")
    return root


@pytest.fixture
def tracks(grooves: dict[str, Path], library: Path) -> dict[str, Path]:
    """Copies of the grooves in the library's Techno folder."""
    folder = library / "Techno"
    folder.mkdir()
    return {name: Path(shutil.copy2(path, folder / f"{name}.mp3")).resolve() for name, path in grooves.items()}


@pytest.fixture
def production(tmp_path: Path) -> Path:
    return write_production(tmp_path / "prod")


def vorschlag(production: Path, tmp_path: Path, *args: str | Path) -> tuple[int, dict, str]:
    """Run vorschlag in-process with --ergebnis: (exit code, document, stdout)."""
    ergebnis = tmp_path / "vorschlag.ergebnis.json"
    ergebnis.unlink(missing_ok=True)
    argv = ["vorschlag", *map(str, args), "--modell", str(production), "--ergebnis", str(ergebnis)]
    code = cli.main(argv, serato_check=list)
    return code, json.loads(ergebnis.read_text(encoding="utf-8")), ""


def by_name(document: dict) -> dict[str, dict]:
    return {Path(item["path"]).stem: item for item in document["files"]}


# --------------------------------------------------------------------------- the field


def test_every_proposal_carries_the_grid_check_and_the_feature_is_announced(tracks, production, tmp_path):
    code, document, _ = vorschlag(production, tmp_path, tracks["stable"], tracks["jump"])
    items = by_name(document)
    assert code == 0 and "raster/1" in document["features"]
    assert items["stable"]["status"] in GRID_STATES and items["jump"]["status"] in GRID_STATES
    assert items["stable"]["grid_check"] == {"state": "ok", "confidence": None, "from_bar": None}
    jump = items["jump"]["grid_check"]
    assert set(jump) == {"state", "confidence", "from_bar"}
    assert jump["state"] == "abweichung" and jump["confidence"] in ("hoch", "mittel")
    assert isinstance(jump["from_bar"], int) and 0 <= jump["from_bar"] - JUMP_BAR <= 2  # contract 9: never early


def test_items_without_a_proposal_carry_no_grid_check(tracks, production, tmp_path, serato_mp3, library):
    with_cues = serato_mp3(
        "Musik/Library/Techno/hat_cues.mp3", cues=[(serato_fixtures.bar_ms(4), "")]
    ).resolve()
    no_grid = serato_mp3("Musik/Library/Techno/ohne_raster.mp3", beatgrid=None).resolve()
    outside = serato_mp3("woanders/Techno/draussen.mp3").resolve()
    code, document, _ = vorschlag(production, tmp_path, with_cues, no_grid, outside)
    items = by_name(document)
    assert code == 0
    assert [items[n]["status"] for n in ("hat_cues", "ohne_raster", "draussen")] == ["hat_cues", "wartet_auf_serato", "ausserhalb"]
    assert all("grid_check" not in item for item in items.values())


def test_kein_vorschlag_carries_the_grid_check(tracks, production, tmp_path, monkeypatch):
    monkeypatch.setattr(predict, "propose", lambda *args, **kwargs: [])
    _, document, _ = vorschlag(production, tmp_path, tracks["jump"])
    item = document["files"][0]
    assert item["status"] == "kein_vorschlag" and item["grid_check"]["state"] == "abweichung"


def test_dry_run_and_writing_give_the_same_grid_check_and_the_same_cues(tracks, production, tmp_path):
    _, dry, _ = vorschlag(production, tmp_path, tracks["stable"], tracks["jump"])
    code, written, _ = vorschlag(production, tmp_path, tracks["stable"], tracks["jump"], "--schreiben")
    assert code == 0
    for name in ("stable", "jump"):
        a, b = by_name(dry)[name], by_name(written)[name]
        assert (a["status"], b["status"]) == ("vorschlag", "geschrieben")
        assert a["grid_check"] == b["grid_check"] and a["cues"] == b["cues"]


# --------------------------------------------------------------------------- the proposal stays as it was


def test_the_grid_check_changes_nothing_in_the_proposal(tracks, production):
    loaded = predict.load_production(production)
    for path in tracks.values():
        plain = predict.propose_file(loaded, path)
        checked = predict.propose_file(loaded, path, grid_check=True)
        assert plain.grid_check is None and checked.grid_check is not None
        assert checked.proposed == plain.proposed and checked.status == plain.status == predict.OK
        assert (checked.message, checked.features_source, checked.decode_params) == (
            plain.message, plain.features_source, plain.decode_params)


def test_features_computed_with_given_frames_are_the_same(grooves):
    from autocue.audio import decode

    path = grooves["jump"]
    y, lag = decode(path), header_lag_s(mp3_header(path))
    plain = features.features_from_signal(y, ga.GRID, lag).arrays()
    given = features.features_from_signal(y, ga.GRID, lag, frames=frame_features(y)).arrays()
    assert plain.keys() == given.keys()
    for name in plain:
        assert np.array_equal(plain[name], given[name]) and plain[name].dtype == given[name].dtype, name


def test_a_failing_grid_check_gives_unbekannt_and_the_same_proposal(tracks, production, tmp_path, monkeypatch):
    _, before, _ = vorschlag(production, tmp_path, tracks["jump"])

    def broken(*args, **kwargs):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(gridcheck, "check_grid", broken)
    code, after, _ = vorschlag(production, tmp_path, tracks["jump"])
    a, b = before["files"][0], after["files"][0]
    assert code == 0 and after["reason"] == "ok"
    assert b["grid_check"] == {"state": "unbekannt", "confidence": None, "from_bar": None}
    assert {k: v for k, v in a.items() if k != "grid_check"} == {k: v for k, v in b.items() if k != "grid_check"}


def test_a_failing_decode_for_the_check_gives_unbekannt(tracks, production, tmp_path, monkeypatch):
    """Features from the cache: the check decodes itself, and a failure there stops nothing."""
    loaded = predict.load_production(production)
    plain = predict.propose_file(loaded, tracks["jump"])

    def broken(*args, **kwargs):
        raise OSError("ffmpeg weg")

    monkeypatch.setattr(predict, "_decoded", broken)
    checked = predict._grid_check(tracks["jump"], plain.grid, None)
    assert checked.state == "unbekannt" and checked.as_dict() == {"state": "unbekannt", "confidence": None, "from_bar": None}


def test_audio_decoded_for_the_features_is_used_for_the_check(tracks, production, monkeypatch):
    calls = {"decode": 0, "frames": 0}
    decode, frames = predict.decode, predict.frame_features

    def counting_decode(*args, **kwargs):
        calls["decode"] += 1
        return decode(*args, **kwargs)

    def counting_frames(*args, **kwargs):
        calls["frames"] += 1
        return frames(*args, **kwargs)

    monkeypatch.setattr(predict, "decode", counting_decode)
    monkeypatch.setattr(predict, "frame_features", counting_frames)
    monkeypatch.setattr(features, "frame_features", counting_frames)
    proposal = predict.propose_file(predict.load_production(production), tracks["jump"], grid_check=True)
    assert proposal.features_source == "audio" and proposal.grid_check.state == "abweichung"
    assert calls == {"decode": 1, "frames": 1}


def test_features_from_the_cache_still_get_the_check(tracks, production, monkeypatch):
    loaded = predict.load_production(production)
    computed = predict._prepare_input  # the audio path, then pretend its features came from the cache

    def from_cache(record, features_dir):
        track_input, _, _ = computed(record, features_dir)
        return track_input, "cache", None

    monkeypatch.setattr(predict, "_prepare_input", from_cache)
    proposal = predict.propose_file(loaded, tracks["jump"], grid_check=True)
    assert proposal.features_source == "cache" and proposal.grid_check.state == "abweichung"


# --------------------------------------------------------------------------- console


def test_one_console_line_per_file_with_a_deviation_bars_from_1(tracks, production, tmp_path, capsys):
    _, document, _ = vorschlag(production, tmp_path, tracks["stable"], tracks["jump"])
    out = capsys.readouterr().out
    check = by_name(document)["jump"]["grid_check"]
    line = (f"Raster passt etwa ab Takt {check['from_bar'] + 1} nicht zum Audio (Sicherheit {check['confidence']})"
            " – in Serato prüfen")
    assert [text.strip() for text in out.splitlines() if "Raster" in text] == [line]
    lines = out.splitlines()
    header = next(i for i, text in enumerate(lines) if text.startswith("[") and text.rstrip().endswith("jump.mp3"))
    assert any(text.strip() == line for text in lines[header + 1:])  # below the file's own header


def test_the_csv_stays_as_it_was(tracks, production, tmp_path):
    csv_file = tmp_path / "aus.csv"
    cli.main(["vorschlag", str(tracks["jump"]), "--modell", str(production), "--csv", str(csv_file)], serato_check=list)
    rows = csv_file.read_text(encoding="utf-8-sig").splitlines()
    assert rows[0] == ";".join(cli.CSV_HEADER) and not any("Raster" in row for row in rows)


# --------------------------------------------------------------------------- next to a training run


def _hold() -> subprocess.Popen:
    """A child process holding train.lock with RUN in its .info (as tests/test_lernen.py does)."""
    child = subprocess.Popen([sys.executable, "-B", "-c", HOLD_CHILD, RUN], cwd=paths.PROJECT_ROOT,
                             stdout=subprocess.PIPE, text=True)
    assert child.stdout.readline().strip() == "gesperrt"
    return child


def _release(child: subprocess.Popen) -> None:
    if child.poll() is None:
        child.kill()
    child.wait(timeout=30)
    child.stdout.close()


def _thread_env() -> dict[str, str | None]:
    return {name: os.environ.get(name) for name in cli.SHARE_ENV}


@pytest.fixture
def restore_threads(monkeypatch: pytest.MonkeyPatch):
    """Undo what vorschlag sets for a training run: environment, torch and the native pools."""
    for name in cli.SHARE_ENV:
        if name in os.environ:
            monkeypatch.setenv(name, os.environ[name])
        else:
            monkeypatch.delenv(name, raising=False)
    torch_threads, pools = torch.get_num_threads(), threadpoolctl.threadpool_info()
    yield
    torch.set_num_threads(torch_threads)
    threadpoolctl.threadpool_limits(limits=pools)


def _state_files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()} if root.exists() else {}


def test_rule_is_the_cpus_the_training_run_leaves(monkeypatch):
    # the rule itself: a limit of the caller (AUTOCUE_THREADS in the environment of the test run) is the next test
    monkeypatch.delenv("AUTOCUE_THREADS", raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    assert features.default_workers() == 12 and cli._training_threads() == 4
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    assert features.default_workers() == 2 and cli._training_threads() == 2
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
    assert features.default_workers() == 1 and cli._training_threads() == 1


@pytest.mark.parametrize(("value", "workers"), [("4", 4), (" 4 ", 4), ("64", 12), ("", 12), ("0", 12), ("-3", 12),
                                                ("vier", 12)])
def test_autocue_threads_caps_the_workers_and_threads_of_a_run(monkeypatch, value, workers):
    """A limit set by the caller (AUTOCUE_THREADS, passed on by MusicAutomate's bridge) caps
    the feature workers and the fit threads (fitcontrol.set_fit_threads); it never raises them.

    Found 04.12.2026: a run on a test machine with AUTOCUE_THREADS=4 and OMP/BLAS at 4 still
    trained "mit 12 Threads". The rule for the CPUs a run leaves to vorschlag stays the rule:
    vorschlag --cpu sets AUTOCUE_THREADS=4 in its own process, which says nothing about the run.
    """
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    monkeypatch.setenv("AUTOCUE_THREADS", value)
    assert features.default_workers() == workers and cli._training_threads() == 4


def test_a_running_training_run_moves_vorschlag_to_the_cpus_it_leaves(tracks, production, tmp_path, restore_threads):
    # cpu_rule(), not default_workers(): AUTOCUE_THREADS of the caller says nothing about the running training run
    threads = max(1, (os.cpu_count() or 4) - features.cpu_rule())
    child = _hold()  # another process holds train.lock, as a training run does
    try:
        before = _state_files(paths.state_dir())
        code, document, _ = vorschlag(production, tmp_path, tracks["jump"])
        assert _state_files(paths.state_dir()) == before  # the probe writes nothing (no .info of its own)
        assert child.poll() is None and locks.train_lock(purpose="test").holder()["run"] == RUN
    finally:
        _release(child)
    assert code == 0 and document["files"][0]["status"] == "vorschlag"
    assert _thread_env() == {"CUDA_VISIBLE_DEVICES": "-1", **{name: str(threads) for name in cli.SHARE_ENV if name != "CUDA_VISIBLE_DEVICES"}}
    assert torch.get_num_threads() == threads
    assert all(pool["num_threads"] == threads for pool in threadpoolctl.threadpool_info())


def test_without_a_training_run_nothing_is_set(tracks, production, tmp_path, restore_threads):
    env, torch_threads = _thread_env(), torch.get_num_threads()
    code, _, _ = vorschlag(production, tmp_path, tracks["jump"])
    assert code == 0 and _thread_env() == env and torch.get_num_threads() == torch_threads
    assert not (paths.state_dir() / "locks" / "train.lock").exists()  # the probe creates no lock file


def test_the_probe_holds_no_lock_afterwards(restore_threads):
    locks.train_lock(purpose="lernen").acquire().release()  # the lock file exists, nobody holds it
    assert cli._share_cpus_with_training() is None
    with locks.train_lock(purpose="lernen", run=RUN, timeout_s=0.0):  # free at once: the probe kept nothing
        pass


def test_a_failing_detection_changes_nothing(tracks, production, tmp_path, monkeypatch, restore_threads):
    def broken(**kwargs):
        raise OSError("Zustandsordner weg")

    monkeypatch.setattr(locks, "train_lock", broken)
    env = _thread_env()
    code, document, _ = vorschlag(production, tmp_path, tracks["jump"])
    assert code == 0 and document["files"][0]["status"] == "vorschlag" and _thread_env() == env
