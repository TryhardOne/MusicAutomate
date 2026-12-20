"""Tests of the setup step for other users' machines.

The choice of training examples (autocue.trainset: tool cues only via the processing pass,
reachability by the rule of the training, the technical minimum), the command "einrichten"
(--pruefen counts, writing the setup file in the order of contract 3.3), the excluded folders
from one place, the package list and environment (autocue.environment) and the mel filterbank
shipped as a resource (autocue.features without librosa). Every library is a set of tagged
copies of silent MP3s under tmp_path; the state folder is the test's own.
"""

import ast
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

import conftest
import serato_fixtures as sf
from autocue import cli, environment, features, folds, library, locks, paths, predict, settings, state, trainset
from autocue.audio_identity import file_digests
from autocue.commands import einrichten as einrichten_cmd
from autocue.commands import status as status_cmd
from autocue.dataset import Dataset
from autocue.ledger import (
    MARKER_DESCS,
    PLANNED,
    WRITTEN,
    GridInfo,
    Ledger,
    LedgerCue,
    LedgerError,
    ModelRef,
    marker_digests,
    track_data,
)
from autocue.library import cue_class
from autocue.scancache import ScanCache
from autocue.serato_tags import BEATGRID, read_geobs
from test_grundlage import code_snapshot

SECONDS = 20  # 12 bars of the 150 bpm test grid (bars 0..11)
BEAT_MS = 400  # one beat at 150 bpm
MODEL = ModelRef("werk-20261116", "2026-11-16T02:00:00", "C:/autocue/models/production", {"end_rule": "never"})
LOCK_CHILD = """
import sys, time
from autocue import locks
lock = getattr(locks, sys.argv[1])(purpose="lernen").acquire()
print("gesperrt", flush=True)
time.sleep(60)
"""


def cues_at(*bars: int | tuple[int, str]) -> list[tuple[int, str]]:
    """(ms, name) cues on these bar lines (a bar or (bar, name))."""
    return [(sf.bar_ms(b), "") if isinstance(b, int) else (sf.bar_ms(b[0]), b[1]) for b in bars]


class Lib:
    """tmp_path/Musik/Library with tagged copies and the ledger of the test's state folder."""

    def __init__(self, tmp_path: Path, make: Callable[..., Path]) -> None:
        self.tmp_path = tmp_path
        self.root = tmp_path / "Musik" / "Library"
        self.root.mkdir(parents=True)
        self.make = make
        self.ergebnis = tmp_path / "einrichten.ergebnis.json"

    def track(self, rel: str, cues: list[tuple[int, str]] = (), *, seconds: float = SECONDS, **options) -> Path:
        return self.make(f"Musik/Library/{rel}", seconds=seconds, cues=list(cues), **options)

    def tool_write(self, path: Path, *, outcome: str | None = WRITTEN) -> None:
        """The planned (+ written) events autocue's write of the file's cues would have left."""
        geobs = read_geobs(path)
        digests = file_digests(path)
        cues = sf.read_cues(path)
        written = [LedgerCue(c.index, c.position_ms, c.name, bytes(c.color).hex(), cue_class(c.name), score=0.9)
                   for c in cues]
        ledger = Ledger()
        with locks.write_lock(purpose="test"):
            planned = ledger.append(
                PLANNED, origin="cli", run="20261204-120000",
                track=track_data(path, strict=digests.strict, tolerant=digests.tolerant, library_root=self.root),
                grid=GridInfo.from_frame(geobs[BEATGRID]).to_dict(),
                markers_before={desc: None for desc in MARKER_DESCS}, markers_after=marker_digests(geobs),
                cues=[cue.to_dict() for cue in written], model=MODEL.to_dict(),
                proposal={"features_source": "audio", "genre_cluster": "techno"}, backup_record=None,
            )
            if outcome == WRITTEN:
                ledger.append(WRITTEN, origin="cli", run="20261204-120000", ref=planned.id, file=None,
                              verified="read_back")

    def select(self) -> trainset.Selection:
        scans = ScanCache(library_root=self.root)
        scan = trainset.scan_library(self.root, scans=scans)
        return trainset.select(scan, Ledger(), library_root=self.root, scans=scans)

    def einrichten(self, *argv: object, serato: Callable[[], list[str]] = list) -> tuple[int, dict]:
        code = cli.main(["einrichten", *map(str, argv), "--ergebnis", str(self.ergebnis)], serato_check=serato)
        return code, json.loads(self.ergebnis.read_text(encoding="utf-8"))


@pytest.fixture
def lib(tmp_path, serato_mp3) -> Lib:
    return Lib(tmp_path, serato_mp3)


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")


def _hold(lock_name: str):
    """A child process holding locks.<lock_name> (write_lock / train_lock) of this test's state folder."""
    child = subprocess.Popen([sys.executable, "-B", "-c", LOCK_CHILD, lock_name], cwd=paths.PROJECT_ROOT,
                             stdout=subprocess.PIPE, text=True)
    assert child.stdout.readline().strip() == "gesperrt"
    return child


def _release(child) -> None:
    child.kill()
    child.wait(timeout=30)
    child.stdout.close()


# ----------------------------------------------------------------------------- A1.11 trainset


def test_files_without_ledger_entries_are_hand_work_and_are_counted_by_the_training_rule(lib):
    lib.track("Techno/A - gut.mp3", cues_at(2, (6, "last 32"), 9))
    lib.track("Techno/B - daneben.mp3", [(sf.bar_ms(3) + BEAT_MS, ""), (sf.bar_ms(5), "")])  # one on a beat, one on a bar
    lib.track("Techno/C - doppelt.mp3", [(sf.bar_ms(4), "drop"), (sf.bar_ms(4) + 10, "")])  # two cues on bar 4
    lib.track("House/D - hinten.mp3", [(sf.bar_ms(30), "")])  # beyond the audio: no bar there
    lib.track("House/E - ohne cues.mp3")
    lib.track("House/F - ohne grid.mp3", cues_at(3), beatgrid=None)
    lib.track("samples/G - probe.mp3", cues_at(2))
    lib.track("H - wurzel.mp3", cues_at(1))
    (lib.root / "House" / "kaputt.mp3").write_bytes(b"keine MP3-Daten" * 50)
    for name in ("x.flac", "y.FLAC", "z.m4a", "notiz.txt", "w.wav"):
        (lib.root / "House" / name).write_bytes(b"x")

    selection = lib.select()
    summary = selection.summary()
    assert [Path(r.path).name for r in selection.examples] == [
        "H - wurzel.mp3", "A - gut.mp3", "B - daneben.mp3", "C - doppelt.mp3"]
    assert summary == {
        "mp3": 9, "grid": 7, "cued": 6, "examples": 4, "tool_only": 0, "excluded": 1, "unreadable": 1,
        "cues": 9, "cues_reachable": 6, "cues_unreachable": {"off_bar": 1, "outside": 1, "duplicate_bar": 1},
        "cues_per_track": 1.5, "named": {"last 32": 1, "last 24": 0, "last 16": 0},
        "cue_names_top": [["drop", 1], ["last 32", 1]], "folders": {"": 1, "Techno": 3},
    }
    assert selection.other_audio == {"flac": 2, "m4a": 1, "wav": 1}


def test_reachable_cues_are_exactly_the_labels_the_training_sees(lib):
    lib.track("Techno/A - a.mp3", cues_at(2, (6, "last 32"), 9))
    lib.track("Techno/B - b.mp3", [(sf.bar_ms(3) + BEAT_MS, ""), (sf.bar_ms(5), ""), (sf.bar_ms(30), "")])
    lib.track("Techno/C - c.mp3", [(sf.bar_ms(4), "drop"), (sf.bar_ms(4) + 10, ""), (sf.bar_ms(0) + 70, "")])
    selection = lib.select()
    records = [r for r in ScanCache(library_root=lib.root).scan_all() if r.usable]
    dataset = Dataset(records, folds.assign_folds(records))
    reachable, unreachable = 0, Counter()
    for record in records:
        track = dataset.load_track(record.id, final=True, features=False)
        reachable += int(track.y_cue.sum())
        unreachable.update(u.reason for u in track.unreachable)
    summary = selection.summary()
    assert summary["cues_reachable"] == reachable == 5
    assert summary["cues_unreachable"] == {"off_bar": unreachable["off_bar"], "outside": unreachable["outside"],
                                           "duplicate_bar": unreachable["duplicate_bar"]} == {
        "off_bar": 2, "outside": 1, "duplicate_bar": 1}


def test_a_renamed_tool_track_never_becomes_an_example_and_a_corrected_one_does(lib):
    hand = lib.track("Techno/A - hand.mp3", cues_at(2, 6))
    tool = lib.track("Techno/B - tool.mp3", cues_at(3, 7), seconds=21)  # own audio: the pass can follow it
    corrected = lib.track("Techno/C - korrigiert.mp3", cues_at(1, 5), seconds=22)
    lib.tool_write(tool)
    lib.tool_write(corrected)
    renamed = tool.with_name("B - tool (umbenannt von MusicAutomate).mp3")
    tool.rename(renamed)
    sf.set_markers(corrected, cues_at(1, 8))  # the user moved one tool cue by three bars
    selection = lib.select()
    assert [Path(r.path).name for r in selection.examples] == ["A - hand.mp3", "C - korrigiert.mp3"]
    assert selection.summary()["tool_only"] == 1
    assert [Path(p).name for p in selection.tool_only] == [renamed.name]
    assert hand.exists()


def test_an_untouched_tool_track_and_an_open_entry_are_tool_only(lib):
    untouched = lib.track("Techno/A - tool.mp3", cues_at(3, 7), seconds=21)
    pending = lib.track("Techno/B - offen.mp3", cues_at(2, 6), seconds=22)
    lib.tool_write(untouched)
    lib.tool_write(pending, outcome=None)
    sf.set_markers(pending, cues_at(2, 9))  # neither the planned nor the old markers: undecided
    (entry,) = [e for e in Ledger().entries().values() if Path(e.path).name == pending.name]
    assert entry.status == "pending"
    from autocue import corrections
    diffs = {Path(d.path).name: d for d in corrections.run_pass(Ledger(), append=False, library_root=lib.root).diffs}
    assert diffs[pending.name].label is True  # the pass alone would call it a label
    selection = lib.select()
    assert selection.examples == [] and selection.summary()["tool_only"] == 2


def test_a_renamed_tool_track_with_a_duplicate_of_its_audio_stays_out(lib):
    # The pass sees two files with the audio of the gone path and follows neither (ambiguous).
    tool = lib.track("Techno/B - tool.mp3", cues_at(3, 7), seconds=21)
    duplicate = lib.track("House/B - hand duplikat.mp3", cues_at(2, 9), seconds=21)  # same audio, own cues
    lib.tool_write(tool)
    renamed = tool.with_name("B - tool umbenannt.mp3")
    tool.rename(renamed)
    selection = lib.select()
    assert [Path(r.path).name for r in selection.examples] == [duplicate.name]
    assert [Path(p).name for p in selection.tool_only] == [renamed.name]


def test_copies_of_a_tool_track_with_its_cues_stay_out(lib):
    tool = lib.track("Techno/B - tool.mp3", cues_at(3, 7), seconds=21)
    other = lib.track("Techno/C - tool.mp3", cues_at(2, 6), seconds=22)
    lib.tool_write(tool)
    lib.tool_write(other)
    (lib.root / "Kopie").mkdir()
    copy = lib.root / "Kopie" / "B - tool kopie.mp3"
    shutil.copy2(tool, copy)  # the original stays where it is
    copy_then_renamed = lib.root / "Kopie" / "C - kopie.mp3"
    shutil.copy2(other, copy_then_renamed)
    other.rename(other.with_name("C - umbenannt.mp3"))  # copy first, then the original renamed
    selection = lib.select()
    assert selection.examples == []
    assert sorted(Path(p).name for p in selection.tool_only) == [
        "B - tool kopie.mp3", "B - tool.mp3", "C - kopie.mp3", "C - umbenannt.mp3"]
    assert selection.summary()["tool_only"] == 4


def test_a_copy_of_a_corrected_tool_track_and_a_hand_duplicate_stay_examples(lib):
    corrected = lib.track("Techno/C - korrigiert.mp3", cues_at(1, 5), seconds=22)
    tool = lib.track("Techno/B - tool.mp3", cues_at(3, 7), seconds=21)
    duplicate = lib.track("House/B - hand.mp3", cues_at(2, 9), seconds=21)  # same audio as the tool track
    lib.tool_write(corrected)
    lib.tool_write(tool)
    sf.set_markers(corrected, cues_at(1, 8))
    (lib.root / "Kopie").mkdir()
    shutil.copy2(corrected, lib.root / "Kopie" / "C - kopie.mp3")
    selection = lib.select()
    assert sorted(Path(r.path).name for r in selection.examples) == [
        "B - hand.mp3", "C - kopie.mp3", "C - korrigiert.mp3"]
    assert [Path(p).name for p in selection.tool_only] == [tool.name]
    assert duplicate.exists()


def test_a_copy_made_before_the_correction_still_holds_the_tool_cues_and_stays_out(lib):
    # never learn from own cues: only the original was corrected; the earlier copy still holds what autocue wrote.
    tool = lib.track("Techno/B - tool.mp3", cues_at(3, 7), seconds=21)
    replaced = lib.track("Techno/C - ersetzt.mp3", cues_at(2, 6), seconds=22)
    lib.tool_write(tool)
    lib.tool_write(replaced)
    (lib.root / "Kopie").mkdir()
    early = lib.root / "Kopie" / "B - kopie vor korrektur.mp3"
    shutil.copy2(tool, early)
    early_replaced = lib.root / "Kopie" / "C - kopie vor ersetzen.mp3"
    shutil.copy2(replaced, early_replaced)
    sf.set_markers(tool, cues_at(3, 9))  # the user moves one tool cue of the original
    sf.set_markers(replaced, cues_at(1, 9))  # ... and replaces every cue of the other one
    late = lib.root / "Kopie" / "B - kopie nach korrektur.mp3"
    shutil.copy2(tool, late)  # a copy of the corrected track teaches what that track teaches
    changed = lib.root / "Kopie" / "B - kopie weiter geaendert.mp3"
    shutil.copy2(tool, changed)
    sf.set_markers(changed, cues_at(3, 5))  # one tool cue left, neither the tool's nor the original's cues: in doubt, out
    selection = lib.select()
    assert sorted(Path(r.path).name for r in selection.examples) == [
        "B - kopie nach korrektur.mp3", "B - tool.mp3", "C - ersetzt.mp3"]
    assert sorted(Path(p).name for p in selection.tool_only) == [
        "B - kopie vor korrektur.mp3", "B - kopie weiter geaendert.mp3", "C - kopie vor ersetzen.mp3"]
    assert selection.summary()["tool_only"] == 3


def test_looking_for_copies_writes_no_digest_of_an_untracked_file(lib, state_dir):
    tool = lib.track("Techno/B - tool.mp3", cues_at(3, 7), seconds=21)
    lib.tool_write(tool)
    lib.select()  # the pass stores the digest of the tracked file
    cache = state.digest_cache_path()
    before = cache.read_bytes()
    (lib.root / "Kopie").mkdir()
    shutil.copy2(tool, lib.root / "Kopie" / "B - kopie.mp3")
    assert sorted(Path(p).name for p in lib.select().tool_only) == ["B - kopie.mp3", "B - tool.mp3"]
    assert cache.read_bytes() == before


def test_an_untracked_file_that_cannot_be_read_for_the_copy_check_stays_out(lib, monkeypatch):
    tool = lib.track("Techno/B - tool.mp3", cues_at(3, 7), seconds=21)
    lib.tool_write(tool)
    hand = lib.track("Techno/A - hand.mp3", cues_at(2, 6), seconds=20)
    without_ledger = lib.select()
    assert [Path(r.path).name for r in without_ledger.examples] == [hand.name]

    def unreadable(path):
        raise OSError(13, "gesperrt", str(path))

    monkeypatch.setattr(trainset, "audio_bounds", unreadable)
    selection = lib.select()
    assert selection.examples == []
    assert sorted(Path(p).name for p in selection.tool_only) == [hand.name, tool.name]


def test_selection_reads_only_and_appends_nothing(lib, state_dir):
    path = lib.track("Techno/A - tool.mp3", cues_at(3, 7), seconds=21)
    lib.tool_write(path)
    ledger_before = Ledger().path.read_bytes()
    music_before = sf.snapshot(lib.root.rglob("*.mp3"))
    lib.select()
    assert Ledger().path.read_bytes() == ledger_before
    assert sf.snapshot(lib.root.rglob("*.mp3")) == music_before


def test_a_lost_ledger_with_a_surviving_mirror_refuses_the_selection(lib, state_dir):
    lib.track("Techno/A - a.mp3", cues_at(2))
    mirror = state.mirror_path()
    mirror.parent.mkdir(parents=True)
    mirror.write_text(json.dumps({"v": 1, "seq": 1, "event": "note", "id": "x"}) + "\n", encoding="utf-8")
    with pytest.raises(LedgerError, match="Spiegel"):
        lib.select()


def test_the_minimum_is_the_smallest_split_with_two_held_out_tracks_and_two_training_folds():
    def split(n: int) -> tuple[int, int]:
        records = [library.TrackRecord(
            id=library.track_id(f"G/Artist{i:03d} - Title{i:03d}.mp3"), path=f"/m/G/Artist{i:03d} - Title{i:03d}.mp3",
            rel_path=f"G/Artist{i:03d} - Title{i:03d}.mp3", genre_folder="G", genre_cluster="other", tcon=None,
            bpm_tag=None, duration_s=300.0, size=1, mtime=0.0, grid=None, has_markers2=True, has_markers_v1=False,
            has_grid=True, usable=True) for i in range(n)]
        assignment = folds.assign_folds(records, test_fraction=trainset.TEST_FRACTION)
        held = sum(f == folds.TEST_FOLD for f in assignment.folds.values())
        return held, len({f for f in assignment.folds.values() if f != folds.TEST_FOLD})

    minimum = trainset.minimum_examples()
    assert trainset.TEST_FRACTION == 0.2
    assert minimum == 7
    held, train_folds = split(minimum)
    assert held >= 2 and train_folds >= 2
    assert split(minimum - 1)[0] < 2
    assert all(split(n)[0] >= 2 for n in range(minimum, 60))
    for source in ("folds.py", "gbm.py", "baselines.py", "nicht gemessen"):
        assert source in trainset.MINIMUM_SOURCE


def test_every_source_named_for_the_minimum_is_a_file_of_the_package_with_these_lines():
    package = Path(trainset.__file__).parent
    with open(trainset.__file__, encoding="utf-8") as fh:
        comment = fh.read().split("MINIMUM_EXAMPLES =")[0]
    for text in (trainset.MINIMUM_SOURCE, comment):
        references = re.findall(r"([\w/]+\.py):(\d+)(?:-(\d+))?((?:/\d+)*)", text)
        assert len(references) >= 3
        for name, first, last, more in references:
            source = package / name
            assert source.is_file(), name
            lines = len(source.read_text(encoding="utf-8").splitlines())
            assert all(int(n) <= lines for n in (first, last or first, *more.split("/")[1:])), name


# ----------------------------------------------------------------------------- A1.7 einrichten --pruefen


def test_pruefen_counts_the_library_and_writes_only_the_scan_cache(lib, windows, state_dir, capsys):
    for i in range(8):
        lib.track(f"Techno/A{i} - t.mp3", cues_at(2, (6 + i % 3, "last 32")))
    (lib.root / "Techno" / "x.flac").write_bytes(b"x")
    before = code_snapshot()
    music_before = sf.snapshot(p for p in lib.root.rglob("*") if p.is_file())
    code, document = lib.einrichten("--pruefen", "--library", lib.root)
    assert code == 0 and document["reason"] == "ok" and document["exit"] == 0
    assert document["format"] == "autocue-einrichten/1" and document["action"] == "pruefen"
    assert "einrichten/1" in document["features"] and document["setup"]["machine"] == "STUDIOPC"
    assert document["host"] == "STUDIOPC" and document["state_dir"] == str(state_dir)
    assert document["serato"]["running"] is False and "available" in document["model"]
    assert document["library"] == {
        "root": str(lib.root), "exists": True,
        "protected": [str(p) for p in paths.music_folders(lib.root, paths.LIBRARY_FROM_SETUP)],
        "suitable": True, "problem": None, "mp3": 8, "grid": 8, "cued": 8, "examples": 8, "tool_only": 0,
        "excluded": 0, "unreadable": 0, "cues": 16, "cues_reachable": 16,
        "cues_unreachable": {"off_bar": 0, "outside": 0, "duplicate_bar": 0}, "cues_per_track": 2.0,
        "named": {"last 32": 8, "last 24": 0, "last 16": 0}, "cue_names_top": [["last 32", 8]],
        "other_audio": {"flac": 1}, "folders": {"Techno": 8},
    }
    assert document["minimum"] == {"examples": 7, "source": trainset.MINIMUM_SOURCE}
    expected_environment = environment.environment()
    assert document["environment"].keys() == expected_environment.keys()
    assert {k: v for k, v in document["environment"].items() if k != "free_bytes"} == {
        k: v for k, v in expected_environment.items() if k != "free_bytes"}
    assert document["environment"]["supported"] is True and document["environment"]["missing"] == []
    assert document["ready"] is True and document["problems"] == [] and document["files"] == []
    events = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    assert events[0] == {"event": "phase", "name": "liste"}
    assert [(e["event"], e["n"], e["total"]) for e in events[1:]] == [("progress", n, 8) for n in range(1, 9)]
    assert sorted(p.relative_to(state_dir).as_posix() for p in state_dir.rglob("*") if p.is_file()) == [
        "cache/scan.jsonl"]
    assert sf.snapshot(p for p in lib.root.rglob("*") if p.is_file()) == music_before and code_snapshot() == before


def test_pruefen_saves_the_scan_cache_every_few_hundred_files_and_at_the_end(lib, windows, monkeypatch):
    assert trainset.SAVE_EVERY == 500  # contract 3.2
    for i in range(5):
        lib.track(f"Techno/A{i}.mp3", cues_at(2))
    monkeypatch.setattr(trainset, "SAVE_EVERY", 2)
    saved = []
    original = ScanCache.save
    monkeypatch.setattr(ScanCache, "save", lambda self: (saved.append(self.scanned), original(self))[1])
    code, _ = lib.einrichten("--pruefen", "--library", lib.root)
    assert code == 0 and saved[:3] == [2, 4, 5]


def test_pruefen_names_what_keeps_the_library_from_being_ready(lib, monkeypatch):
    for i in range(7):
        lib.track(f"Techno/A{i}.mp3", [(sf.bar_ms(2) + BEAT_MS, "")])  # cued, but never on a bar line
    lib.track("Techno/B.mp3", cues_at(3))
    monkeypatch.setattr(environment, "_find_spec", lambda name: None if name == "torch" else object())
    code, document = lib.einrichten("--pruefen", "--library", lib.root)  # Linux: not supported
    assert code == 0 and document["reason"] == "ok" and document["ready"] is False
    assert document["environment"]["supported"] is False and document["environment"]["missing"] == ["torch"]
    assert document["problems"] == ["nicht_unterstuetzt", "voraussetzung_fehlt", "cues_nicht_auf_takt"]
    assert document["library"]["examples"] == 1 and document["library"]["cued"] == 8
    for path in list(lib.root.rglob("A*.mp3"))[:6]:
        path.unlink()
    _, document = lib.einrichten("--pruefen", "--library", lib.root)
    assert document["problems"][-1] == "zu_wenig_beispiele"


def test_pruefen_of_a_missing_folder_without_any_library_gives_a_document(lib, windows, monkeypatch):
    monkeypatch.setattr(paths, "LIBRARY_ROOT", None)
    monkeypatch.setattr(paths, "LIBRARY_SOURCE", None)
    code, document = lib.einrichten("--pruefen", "--library", lib.tmp_path / "gibt es nicht")
    assert code == 0 and document["ready"] is False and document["problems"] == ["library_fehlt"]
    assert document["library"]["exists"] is False and document["library"]["mp3"] == 0
    assert document["setup"]["library_root"] is None


@pytest.mark.parametrize("argv", [["--pruefen"], []], ids=["pruefen", "einrichten"])
def test_a_missing_library_option_is_a_usage_error_with_a_document(lib, windows, argv):
    code, document = lib.einrichten(*argv)
    assert code == 2 and document["reason"] == "aufruffehler" and "--library" in document["message"]
    assert document["action"] == ("pruefen" if argv else "einrichten")
    assert not (lib.tmp_path / "state" / settings.SETUP_FILE).exists()


@pytest.mark.parametrize("argv", [["--pruefen"], []], ids=["pruefen", "einrichten"])
def test_two_library_options_are_a_usage_error_with_a_document(lib, windows, tmp_path, argv):
    other = tmp_path / "andere"
    other.mkdir()
    code, document = lib.einrichten(*argv, "--library", lib.root, "--library", other)
    assert code == 2 and document["reason"] == "aufruffehler" and "--library" in document["message"]
    assert document["action"] == ("pruefen" if argv else "einrichten")
    assert not (lib.tmp_path / "state" / settings.SETUP_FILE).exists()
    assert settings.read_setup()[0] is None


def test_pruefen_reports_an_unsuitable_library_without_scanning_it(lib, windows, monkeypatch):
    calls = []
    monkeypatch.setattr(trainset, "scan_library", lambda *a, **k: calls.append(a))
    code, document = lib.einrichten("--pruefen", "--library", paths.PROJECT_ROOT.parent)
    assert code == 0 and document["library"]["suitable"] is False and "Code-Ordner" in document["library"]["problem"]
    assert document["problems"] == ["library_ungeeignet"] and calls == []


def test_pruefen_with_a_lost_ledger_ends_with_exit_6(lib, windows):
    lib.track("Techno/A.mp3", cues_at(2))
    mirror = state.mirror_path()
    mirror.parent.mkdir(parents=True)
    mirror.write_text(json.dumps({"v": 1, "seq": 1, "event": "note", "id": "x"}) + "\n", encoding="utf-8")
    code, document = lib.einrichten("--pruefen", "--library", lib.root)
    assert code == 6 and document["reason"] == "ledger_fehler" and "Spiegel" in document["message"]


# ----------------------------------------------------------------------------- A1.7 einrichten --library


def test_einrichten_writes_the_setup_file_and_reports_the_setup_of_the_next_process(lib, windows, state_dir,
                                                                                   monkeypatch):
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    before = code_snapshot()
    code, document = lib.einrichten("--library", lib.root)
    assert code == 0 and document["reason"] == "ok" and document["action"] == "einrichten"
    assert document["changed"] is True and document["previous_library_root"] is None
    assert document["setup"] == {
        "done": True, "machine": "DJ-LAPTOP", "machine_allowed": True, "library_root": str(lib.root),
        "library_source": "einrichtung",
        "protected": [str(p) for p in paths.music_folders(lib.root, paths.LIBRARY_FROM_SETUP)], "warning": None,
    }
    setup, warning = settings.read_setup()
    assert warning is None and setup.machine == "DJ-LAPTOP" and setup.library_root == lib.root
    assert paths.LIBRARY_ROOT != lib.root  # this process goes on with the library it started with
    other = lib.tmp_path / "Andere"
    other.mkdir()
    code, document = lib.einrichten("--library", other)
    assert code == 0 and document["changed"] is True and document["previous_library_root"] == str(lib.root)
    code, document = lib.einrichten("--library", other)
    assert code == 0 and document["changed"] is False and document["previous_library_root"] == str(other)
    assert settings.read_setup().setup.created == setup.created
    assert sorted(p.relative_to(state_dir).as_posix() for p in state_dir.rglob("*") if p.is_file()) == [
        "einrichtung.json", "locks/write.lock"]
    assert code_snapshot() == before


def test_the_next_process_sees_the_library_that_einrichten_set_up(lib, windows, tmp_path, monkeypatch):
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    assert lib.einrichten("--library", lib.root)[0] == 0
    ergebnis = tmp_path / "status.ergebnis.json"
    env = {**os.environ, "PYTHONPATH": str(paths.PROJECT_ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-P", "-B", "-m", "autocue", "status", "--ergebnis", str(ergebnis)],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    setup = json.loads(ergebnis.read_text(encoding="utf-8"))["setup"]
    assert done.returncode == 0, done.stderr
    assert setup["library_root"] == str(lib.root) and setup["library_source"] == "einrichtung"
    assert setup["done"] is True and setup["machine_allowed"] is True


def test_einrichten_checks_the_platform_before_the_folder(lib, monkeypatch):
    code, document = lib.einrichten("--library", lib.tmp_path / "fehlt")
    assert code == 8 and document["reason"] == "nicht_unterstuetzt" and "Windows" in document["message"]
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    code, document = lib.einrichten("--library", lib.tmp_path / "fehlt")
    assert code == 8 and document["reason"] == "library_fehlt"
    assert not (lib.tmp_path / "state" / settings.SETUP_FILE).exists()


@pytest.mark.parametrize("what", ["zustand", "code", "ergebnis"])
def test_a_library_holding_the_state_folder_the_code_or_the_result_is_unsuitable(lib, windows, what, monkeypatch):
    if what == "zustand":
        library, ergebnis = lib.tmp_path / "x", lib.tmp_path / "e" / "x.json"
        monkeypatch.setenv(paths.STATE_ENV, str(library / "AppData" / "autocue"))
    elif what == "code":
        library, ergebnis = paths.PROJECT_ROOT.parent, lib.ergebnis
    else:
        library, ergebnis = lib.root, lib.root / "Ergebnisse" / "x.json"
    library.mkdir(parents=True, exist_ok=True)
    ergebnis.parent.mkdir(parents=True, exist_ok=True)
    code = cli.main(["einrichten", "--library", str(library), "--ergebnis", str(ergebnis)], serato_check=list)
    document = json.loads(ergebnis.read_text(encoding="utf-8"))
    assert code == 8 and document["reason"] == "library_ungeeignet"
    assert {"zustand": "Zustandsordner", "code": "Code-Ordner", "ergebnis": "Ergebnisdatei"}[what] in document["message"]
    assert not settings.setup_path().exists()


def test_the_owners_library_belongs_to_the_owner(lib, windows, monkeypatch):
    owner = lib.tmp_path / "owner" / "Music" / "Library"
    (owner / "Techno").mkdir(parents=True)
    monkeypatch.setattr(paths, "DEFAULT_LIBRARY_ROOT", owner)
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    for library in (owner, owner / "Techno"):
        code, document = lib.einrichten("--library", library)
        assert code == 8 and document["reason"] == "fremd_beschrieben" and str(owner) in document["message"]
        code, document = lib.einrichten("--pruefen", "--library", library)
        assert code == 0 and document["library"]["suitable"] is False and "fremd_beschrieben" in document["problems"]
    assert not settings.setup_path().exists()
    monkeypatch.setenv(state.MACHINE_ENV, "STUDIOPC")  # the owner himself may set it up
    assert lib.einrichten("--library", owner)[0] == 0


def test_einrichten_while_a_training_run_holds_its_lock_is_refused(lib, windows):
    child = _hold("train_lock")
    try:
        code, document = lib.einrichten("--library", lib.root)
    finally:
        _release(child)
    assert code == 5 and document["reason"] == "laeuft_schon"
    assert document["pid"] == child.pid and "run" in document
    assert not settings.setup_path().exists()
    assert lib.einrichten("--library", lib.root)[0] == 0


def test_a_probe_of_the_training_lock_writes_no_info_and_keeps_nothing(state_dir):
    lock = locks.train_lock(purpose="probe")
    assert lock.probe() is False and not lock.path.exists() and not lock.info_path.exists()
    child = _hold("train_lock")
    try:
        info = lock.info_path.read_bytes()
        assert lock.probe() is True and lock.info_path.read_bytes() == info
    finally:
        _release(child)
    assert lock.probe() is False


def test_einrichten_waits_for_the_write_lock_then_gives_up(lib, windows, monkeypatch):
    monkeypatch.setattr(einrichten_cmd, "LOCK_WAIT_S", 0.3)
    child = _hold("write_lock")
    try:
        code, document = lib.einrichten("--library", lib.root)
    finally:
        _release(child)
    assert code == 5 and document["reason"] == "sperre_belegt" and not settings.setup_path().exists()


def test_the_lock_wait_is_the_contracts_ten_seconds():
    assert einrichten_cmd.LOCK_WAIT_S == 10.0


def test_an_unwritable_state_folder_ends_with_exit_6(lib, windows, monkeypatch, tmp_path):
    blocker = tmp_path / "kein-ordner"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv(paths.STATE_ENV, str(blocker))
    code, document = lib.einrichten("--library", lib.root)
    assert code == 6 and document["reason"] == "ledger_fehler"
    code, document = lib.einrichten("--pruefen", "--library", lib.root)
    assert code == 6 and document["reason"] == "ledger_fehler"


def test_einrichten_without_pruefen_imports_nothing_heavy(lib, windows, tmp_path):
    script = (
        "import sys\n"
        "from autocue import cli\n"
        f"code = cli.main(['einrichten', '--library', {str(lib.root)!r}, '--json'], serato_check=list)\n"
        "heavy = sorted(m for m in ('torch', 'sklearn', 'librosa') if m in sys.modules)\n"
        "print('HEAVY', code, heavy, file=sys.stderr)\n"
    )
    env = {**os.environ, "PYTHONPATH": str(paths.PROJECT_ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-P", "-B", "-c", script], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert "HEAVY 0 []" in done.stderr, done.stderr


# ----------------------------------------------------------------------------- A1.7 excluded folders from one place


def test_the_excluded_folders_have_one_source():
    assert predict.EXCLUDED_FOLDERS is library.EXCLUDED_FOLDERS
    assert status_cmd.EXCLUDED_FOLDERS is library.EXCLUDED_FOLDERS and cli.EXCLUDED_FOLDERS is library.EXCLUDED_FOLDERS
    assert library.excluded_folders() == ("samples", "Eigenbau")  # on STUDIOPC (conftest), as before paket A9
    assert predict.excluded_folders is library.excluded_folders and status_cmd.excluded_folders is library.excluded_folders
    assert cli.excluded_folders is library.excluded_folders
    assert predict.is_excluded_folder is library.is_excluded_folder
    assert status_cmd.is_excluded_folder is library.is_excluded_folder
    assert library.is_excluded_folder("Eigen-Bau") and not library.is_excluded_folder("Techno")
    for module in ("predict.py", "commands/status.py"):
        text = (paths.PROJECT_ROOT / "autocue" / module).read_text(encoding="utf-8")
        assert '"samples", "Eigenbau"' not in text


# ----------------------------------------------------------------------------- paket A9 F2: the owner file's folders are the owner's rule


SPELLINGS = ("Eigenbau", "eigen bau", "EIGEN-BAU", "Eigen_Bau")


def test_the_general_and_the_owners_folders(monkeypatch):
    """The owner's folders come from the owner file (under test the neutral one of conftest), never from the code."""
    assert library.EXCLUDED_FOLDERS == ("samples",)
    assert library.OWNER_EXCLUDED_FOLDERS == paths.OWNER_EXCLUDED_FOLDERS == conftest.TEST_OWNER_FOLDERS == ("Eigenbau",)
    assert library.excluded_folders() == ("samples", "Eigenbau")
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")  # read at the call, not at the import
    assert library.excluded_folders() == ("samples",)
    assert not any(library.is_excluded_folder(name) for name in SPELLINGS)
    assert all(library.is_excluded_folder(name) for name in ("samples", "Samples", "sam ples", "SAM_PLES", "sam-ples"))
    assert not library.is_excluded_folder("Eigenbauer") and not library.is_excluded_folder("sample")
    monkeypatch.setenv(state.MACHINE_ENV, "studiopc")  # the computer name counts upper-cased (paths.machine_name)
    assert library.excluded_folders() == ("samples", "Eigenbau")
    assert all(library.is_excluded_folder(name) for name in SPELLINGS)


def test_without_owner_folders_only_samples_is_excluded_also_on_the_owners_computer(monkeypatch):
    """An owner file without folders (or none at all: paths.OWNER_EXCLUDED_FOLDERS is () then) adds nothing."""
    monkeypatch.setattr(library, "OWNER_EXCLUDED_FOLDERS", ())
    assert library.excluded_folders() == ("samples",)
    assert not any(library.is_excluded_folder(name) for name in SPELLINGS)
    assert paths.read_owner(None).excluded_folders == ()


def test_library_writes_no_owner_folder_into_the_code():
    """library.py copies OWNER_EXCLUDED_FOLDERS from autocue.paths (owner file); it assigns no text of its own."""
    tree = ast.parse((paths.PROJECT_ROOT / "autocue" / "library.py").read_text(encoding="utf-8"))
    assigned = [node for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
                and any(isinstance(t, ast.Name) and t.id == "OWNER_EXCLUDED_FOLDERS"
                        for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))]
    assert assigned == []
    assert library.OWNER_EXCLUDED_FOLDERS is paths.OWNER_EXCLUDED_FOLDERS


def _owner_folder_library(lib: Lib) -> None:
    lib.track("Techno/A - a.mp3", cues_at(2, 6))
    lib.track("Eigenbau/B - b.mp3", cues_at(3))
    lib.track("eigen bau/C - c.mp3", cues_at(4))
    lib.track("samples/D - d.mp3", cues_at(5))


@pytest.mark.parametrize(("machine", "examples", "excluded"), [
    ("STUDIOPC", ["A - a.mp3"], 3),  # as before paket A9
    ("DJ-LAPTOP", ["A - a.mp3", "B - b.mp3", "C - c.mp3"], 1),  # only samples
])
def test_the_choice_of_training_examples_follows_the_computer(lib, monkeypatch, machine, examples, excluded):
    monkeypatch.setenv(state.MACHINE_ENV, machine)
    _owner_folder_library(lib)
    selection = lib.select()
    assert sorted(Path(r.path).name for r in selection.examples) == examples
    assert selection.summary()["excluded"] == excluded and selection.summary()["examples"] == len(examples)


@pytest.mark.parametrize(("machine", "examples", "excluded"), [("STUDIOPC", 1, 3), ("DJ-LAPTOP", 3, 1)])
def test_einrichten_pruefen_counts_by_the_rule_of_this_computer(lib, monkeypatch, machine, examples, excluded):
    monkeypatch.setenv(state.MACHINE_ENV, machine)
    _owner_folder_library(lib)
    code, document = lib.einrichten("--pruefen", "--library", lib.root)
    assert code == 0 and document["host"] == machine
    assert (document["library"]["examples"], document["library"]["excluded"]) == (examples, excluded)
    assert ("Eigenbau" in document["library"]["folders"]) == (machine == "DJ-LAPTOP")


# ----------------------------------------------------------------------------- A1.12 dependencies and environment


def _third_party_imports() -> set[str]:
    found = set()
    for path in (paths.PROJECT_ROOT / "autocue").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else [])
            found |= {name.split(".")[0] for name in names}
    return {name for name in found if name not in sys.stdlib_module_names and name != "autocue"}


def test_the_package_list_is_what_the_package_imports_and_matches_pyproject():
    project = tomllib.loads((paths.PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = {re.split(r"[<>=!~ \[;]", item, maxsplit=1)[0] for item in project["dependencies"]}
    assert declared == {dist for dist, _ in environment.REQUIRED_PACKAGES}
    assert [re.split(r"[<>=!~ ]", item, maxsplit=1)[0] for item in project["optional-dependencies"]["librosa"]] == [
        "librosa"]
    modules = {module for _, module in environment.REQUIRED_PACKAGES}
    assert _third_party_imports() == modules | {"librosa"}
    assert not {"soundfile", "numba", "tqdm"} & declared


def test_environment_without_heavy_imports(tmp_path):
    script = (
        "import json, sys\n"
        "from autocue import environment\n"
        "doc = environment.environment()\n"
        "print(json.dumps({'doc': doc, 'heavy': sorted(m for m in ('torch', 'sklearn', 'librosa') "
        "if m in sys.modules)}))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(paths.PROJECT_ROOT), "PYTHONDONTWRITEBYTECODE": "1",
           paths.STATE_ENV: str(tmp_path / "nie" / "angelegt")}
    done = subprocess.run([sys.executable, "-P", "-B", "-c", script], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    result = json.loads(done.stdout)
    assert result["heavy"] == [], done.stderr
    doc = result["doc"]
    assert list(doc) == ["python", "platform", "supported", "ffmpeg", "cpus", "ram_bytes", "free_bytes", "missing"]
    assert doc["python"] == platform.python_version() and doc["platform"] == sys.platform
    assert doc["supported"] is (sys.platform == "win32") and doc["ffmpeg"] is True and doc["missing"] == []
    assert doc["cpus"] == os.cpu_count() and isinstance(doc["ram_bytes"], int) and doc["ram_bytes"] > 0
    assert isinstance(doc["free_bytes"], int) and doc["free_bytes"] > 0
    assert not (tmp_path / "nie").exists()


def test_environment_names_missing_packages_and_ffmpeg(monkeypatch):
    monkeypatch.setattr(environment, "_find_spec", lambda name: None if name in ("sklearn", "torch") else object())
    monkeypatch.setattr(environment.shutil, "which", lambda name: None)
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    doc = environment.environment()
    assert doc["missing"] == ["scikit-learn", "torch", "ffmpeg"] and doc["ffmpeg"] is False
    assert doc["supported"] is True and doc["platform"] == "win32"
    assert environment.missing() == doc["missing"]


# ----------------------------------------------------------------------------- A1.12 the mel filterbank as a resource


def _librosa_bank() -> np.ndarray:
    librosa = pytest.importorskip("librosa")
    return librosa.filters.mel(sr=22050, n_fft=features.N_FFT, n_mels=features.N_MELS, fmin=features.FMIN_HZ,
                               fmax=features.FMAX_HZ).astype(np.float32)


def test_the_shipped_filterbank_is_exactly_librosas():
    shipped = features.shipped_mel_filterbank(22050)
    expected = _librosa_bank()
    # measured on a test machine (librosa of the test environment): bit for bit the same
    assert shipped.dtype == np.float32 and shipped.shape == (32, 513)
    assert np.array_equal(shipped, expected)
    meta = json.loads((paths.PROJECT_ROOT / "autocue" / "resources" / "mel_filterbank.json").read_text(encoding="utf-8"))
    assert meta["shape"] == [32, 513] and meta["dtype"] == "float32" and meta["sr"] == 22050
    assert {"n_fft": 1024, "n_mels": 32, "fmin": 30.0, "fmax": 11000.0}.items() <= meta.items() and meta["librosa"]


def test_with_librosa_the_filterbank_comes_from_librosa(monkeypatch):
    _librosa_bank()
    features._mel_filterbank.cache_clear()
    monkeypatch.setattr(features, "shipped_mel_filterbank", lambda sr: pytest.fail("resource used although librosa is there"))
    try:
        assert np.array_equal(features._mel_filterbank(22050), _librosa_bank())
    finally:
        features._mel_filterbank.cache_clear()


def test_features_without_librosa_are_the_same(monkeypatch):
    rng = np.random.default_rng(7)
    y = (rng.standard_normal(22050 * 3) * 0.1).astype(np.float32)
    _librosa_bank()
    features._mel_filterbank.cache_clear()
    with_librosa = features.frame_features(y)
    monkeypatch.setattr(features, "librosa", None)
    features._mel_filterbank.cache_clear()
    try:
        without = features.frame_features(y)
        with pytest.raises(ValueError, match="22050"):
            features._mel_filterbank(44100)
    finally:
        features._mel_filterbank.cache_clear()
    assert np.array_equal(without.mel_power, with_librosa.mel_power) and np.array_equal(without.flux, with_librosa.flux)


def test_autocue_features_imports_and_computes_without_librosa(tmp_path):
    script = (
        "import sys\n"
        "sys.modules['librosa'] = None  # import librosa now raises ImportError\n"
        "import numpy as np\n"
        "from autocue import features\n"
        "frames = features.frame_features(np.zeros(22050, np.float32))\n"
        "print('OK', features.librosa is None, frames.mel_power.shape[1])\n"
    )
    env = {**os.environ, "PYTHONPATH": str(paths.PROJECT_ROOT), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-P", "-B", "-c", script], cwd=tmp_path, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.stdout.strip() == "OK True 32", done.stderr
