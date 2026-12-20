"""Tests of the command line tool. Every file it writes is a copy under pytest's tmp_path.

The production model is tests/fake_cue_model.FakeCueModel in a production directory in
tmp_path; the Serato process check is injected; cli.BACKUPS_DIR points into tmp_path.
"""

import csv
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pytest
from mutagen.id3 import GEOB, ID3, TIT2

from autocue import cli, features, predict, serato_watch, tagwrite
from autocue.decode import DecodeParams
from autocue.evaluate import PredCue
from autocue.serato_tags import (
    BEATGRID,
    DEFAULT_CUE_COLORS,
    MARKERS2,
    MARKERS_V1,
    BeatGrid,
    CueEntry,
    RawEntry,
    V1_CUE_SLOTS,
    parse_markers2,
    parse_markers_v1,
    read_geobs,
    serialize_beatgrid,
    serialize_markers2,
    serialize_markers_v1,
)
import fake_cue_model
from fake_cue_model import FakeCueModel, write_production

GRID_RAW = serialize_beatgrid(BeatGrid((0.05,), (), 150.0, 0))  # 1.6 s per bar
COLOR = RawEntry("COLOR", b"\x00\xff\x99\xff")
BPMLOCK = RawEntry("BPMLOCK", b"\x01")
# Serato's LOOP layout: 00, index, start, end, ff*4, 00, RGB, 00, locked, name, 00
LOOP = RawEntry("LOOP", bytes.fromhex("0001000005dc00000bb8ffffffff0027aae10001") + "Schleife".encode() + b"\x00")
OLD_CUES = [CueEntry(i, 2_000 + 4_000 * i, DEFAULT_CUE_COLORS[i], f"alt {i}") for i in range(3)]


# ----------------------------------------------------------------------------- fixtures and helpers


@pytest.fixture(scope="session")
def tone_mp3(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """40 s of a 110 Hz tone, loud every other 4 bars of the test grid, without tags."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    path = tmp_path_factory.mktemp("audio") / "tone.mp3"
    expression = r"0.8*sin(2*PI*110*t)*if(lt(mod(t\,12.8)\,6.4)\,0.1\,1)"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc=exprs={expression}:s=44100:d=40", "-ac", "2",
         "-codec:a", "libmp3lame", "-b:a", "128k", "-id3v2_version", "0", "-write_xing", "1", str(path)],
        check=True,
    )
    return path


@pytest.fixture
def track(tone_mp3: Path, tmp_path: Path) -> Callable[..., Path]:
    """Factory: copy of the tone MP3 under tmp_path/music with a Serato-like ID3 tag."""

    def make(
        name: str = "track.mp3", *, cues: list[CueEntry] = (), grid: bool = True, version: int = 3, v1_only: bool = False
    ) -> Path:
        """v1_only: the cues are only in Serato Markers_ (as very old Serato versions kept them)."""
        path = tmp_path / "music" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tone_mp3, path)
        tags = ID3()
        tags.add(TIT2(encoding=3, text=f"Prüfstück {name}"))
        entries = [COLOR, *cues, LOOP, BPMLOCK]
        frames = {
            BEATGRID: GRID_RAW if grid else None,
            MARKERS_V1: serialize_markers_v1(tagwrite._v1_from_markers2(entries)),
            MARKERS2: serialize_markers2([e for e in entries if not (v1_only and isinstance(e, CueEntry))]),
        }
        for desc, data in frames.items():
            if data is not None:
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=desc, data=data))
        tags.save(path, v2_version=version, padding=lambda info: 1024)
        return path

    return make


@pytest.fixture
def production(tmp_path: Path) -> Path:
    return write_production(tmp_path / "prod", recipe="fake-rezept", tracks=42)


@pytest.fixture
def default_backups(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """cli.BACKUPS_DIR in tmp_path: no test can write into the real data/backups."""
    folder = tmp_path / "standard_sicherungen"
    monkeypatch.setattr(cli, "BACKUPS_DIR", folder)
    return folder


@pytest.fixture
def run_cli(capsys: pytest.CaptureFixture, production: Path, default_backups: Path) -> Callable[..., tuple[int, str, str]]:
    """Run the tool in-process: (exit code, stdout, stderr); --modell defaults to the fake production.

    A dry run (vorschlag without --schreiben) must never create the default backup folder.
    """

    def run(*args: str | Path, serato: list[str] | Callable[[], list[str]] = (), model: bool = True) -> tuple[int, str, str]:
        argv = [str(a) for a in args]
        if model and argv[0] in ("vorschlag", "info"):
            argv += ["--modell", str(production)]
        check = serato if callable(serato) else lambda: list(serato)
        existed = default_backups.exists()
        code = cli.main(argv, serato_check=check)
        out, err = capsys.readouterr()
        if argv[0] != "vorschlag" or not {"--schreiben", "--write"} & set(argv):
            assert default_backups.exists() == existed, "a run without --schreiben created the backup folder"
        return code, out, err

    return run


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audio_bytes(data: bytes) -> bytes:
    """Everything behind the ID3v2 tag: MPEG stream and any trailing tags."""
    size = sum((b & 0x7F) << (7 * (3 - i)) for i, b in enumerate(data[6:10]))
    return data[10 + size :]


def expected_cues(production: Path, path: Path, replace: bool = False) -> tuple[CueEntry, ...]:
    proposal = predict.propose_file(predict.load_production(production), path, replace_existing=replace)
    assert proposal.status == predict.OK and proposal.proposed, proposal
    return tagwrite.assign_slots((c.pos_ms, c.name) for c in proposal.proposed)


def cues_of(path: Path) -> tuple[CueEntry, ...]:
    return tuple(e for e in parse_markers2(read_geobs(path)[MARKERS2]) if isinstance(e, CueEntry))


def check_oracle(path: Path, cues: tuple[CueEntry, ...]) -> None:
    """serato_tools (test oracle only) reads the same cues in Markers2 and Markers_."""
    track_cues_v2 = pytest.importorskip("serato_tools.track_cues_v2")
    track_cues_v1 = pytest.importorskip("serato_tools.track_cues_v1")
    v2 = track_cues_v2.TrackCuesV2(str(path)).entries
    theirs = [(e.index, e.position, e.color, e.name) for e in v2 if isinstance(e, track_cues_v2.TrackCuesV2.CueEntry)]
    assert theirs == [(c.index, c.position_ms, bytes(c.color), c.name) for c in cues]
    v1 = track_cues_v1.TrackCuesV1(str(path)).entries
    by_slot = {c.index: c for c in cues}
    for slot, entry in enumerate(v1[:V1_CUE_SLOTS]):
        cue = by_slot.get(slot)
        assert entry.start_position == (cue.position_ms if cue else None)


def backup_records(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.json")) if directory.exists() else []


def summary(out: str) -> dict[str, int]:
    """The closing summary of a vorschlag run: {"Dateien": n, "<row label without remark>": n, ...}."""
    lines = out.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("Zusammenfassung: "))
    counts = {"Dateien": int(lines[start].split()[1])}
    for line in lines[start + 1 :]:
        found = re.fullmatch(r"  +(\d+) ([^(]+?)(?: \(.*\))?", line)
        if not found:
            break
        counts[found.group(2)] = int(found.group(1))
    return counts


def summary_rows(out: str) -> dict[str, int]:
    """The rows of the closing summary without the total (zurueck: per result)."""
    return {label: n for label, n in summary(out).items() if label != "Dateien"}


# ----------------------------------------------------------------------------- dry run


def test_dry_run_changes_no_byte(track, run_cli, tmp_path):
    files = [track("neu.mp3"), track("mit_cues.mp3", cues=OLD_CUES), track("ohne_grid.mp3", grid=False)]
    before = {p: (digest(p), p.stat().st_mtime_ns) for p in files}
    code, out, _ = run_cli("vorschlag", tmp_path / "music")
    assert code == 0
    assert {p: (digest(p), p.stat().st_mtime_ns) for p in files} == before
    assert "Probelauf: keine Audiodatei wurde verändert." in out
    assert "würde" in out and "Cue 1  Takt" in out
    assert "ohne_grid.mp3  –  übersprungen: kein Beatgrid – erst in Serato analysieren" in out
    assert "mit_cues.mp3" not in out  # only counted (--alle lists it)
    assert summary(out) == {
        "Dateien": 3, "mit Vorschlag": 1, "ohne Beatgrid": 1, "mit vorhandenen Cues übersprungen": 1, "Fehler": 0
    }
    assert "Nicht einzeln aufgeführt: 1 mit vorhandenen Cues (jeden Track zeigen: --alle)." in out
    assert sorted(p.name for p in (tmp_path / "music").iterdir()) == ["mit_cues.mp3", "neu.mp3", "ohne_grid.mp3"]


def test_proposals_are_printed_in_serato_numbering(track, run_cli, production):
    path = track()
    cues = expected_cues(production, path)
    _, out, _ = run_cli("vorschlag", path)
    for cue in cues:
        minutes, rest = divmod(cue.position_ms, 60_000)
        assert f"Cue {cue.index + 1}  " in out
        assert f"{minutes}:{rest // 1000:02d}.{rest % 1000:03d}" in out


# ----------------------------------------------------------------------------- writing and restoring


@pytest.mark.parametrize("version", [3, 4])
def test_write_puts_exactly_the_proposed_cues_and_restore_undoes_it(track, run_cli, production, tmp_path, version):
    path = track(version=version)
    before = path.read_bytes()
    cues = expected_cues(production, path)
    backups = tmp_path / "backups"
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", backups)
    assert code == 0, out
    assert cues_of(path) == cues
    v1 = parse_markers_v1(read_geobs(path)[MARKERS_V1])
    assert [slot.start_ms for slot in v1.entries[:V1_CUE_SLOTS]] == [
        *(c.position_ms for c in cues[:V1_CUE_SLOTS]), *[None] * (V1_CUE_SLOTS - len(cues[:V1_CUE_SLOTS]))
    ]
    check_oracle(path, cues)
    assert audio_bytes(path.read_bytes()) == audio_bytes(before)
    assert path.read_bytes()[:5] == before[:5]
    assert len(backup_records(backups)) == 1
    assert "geschrieben und geprüft" in out
    assert f"Rückgängig machen: {cli.LAUNCHER} zurueck --lauf backups" in out  # the run id is the folder name

    code, out, _ = run_cli("zurueck", backups)
    assert code == 0, out
    assert path.read_bytes() == before
    assert "byte-identisch" in out


def test_restore_alias_and_single_record(track, run_cli, tmp_path):
    path = track()
    before = path.read_bytes()
    backups = tmp_path / "backups"
    run_cli("vorschlag", path, "--write", "--sicherung", backups)
    (record,) = backup_records(backups)
    code, out, _ = run_cli("restore", record)
    assert code == 0 and path.read_bytes() == before
    code, out, _ = run_cli("zurueck", record)  # a second restore finds the old markers already back
    assert code == 0 and path.read_bytes() == before
    assert "schon wiederhergestellt" in out and "nicht wiederhergestellt: " not in out


def test_tracks_with_cues_are_skipped_without_ersetzen(track, run_cli, tmp_path):
    path = track(cues=OLD_CUES)
    before = path.read_bytes()
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "backups")
    assert code == 0
    assert path.read_bytes() == before
    assert "track.mp3" not in out and summary(out)["mit vorhandenen Cues übersprungen"] == 1
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--alle", "--sicherung", tmp_path / "backups")
    assert code == 0 and path.read_bytes() == before
    assert "übersprungen: hat schon 3 Cues (ersetzen mit --ersetzen)" in out
    assert backup_records(tmp_path / "backups") == []


def test_cues_only_in_markers_v1_count_as_existing(track, run_cli, tmp_path):
    path = track(cues=OLD_CUES, v1_only=True)
    before = path.read_bytes()
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "backups")
    assert code == 0 and path.read_bytes() == before
    assert "track.mp3" not in out and "Vorschlag:" not in out  # its proposal is not shown either
    assert summary(out)["mit vorhandenen Cues übersprungen"] == 1
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--alle", "--sicherung", tmp_path / "backups")
    assert code == 0 and path.read_bytes() == before
    assert "übersprungen: hat schon Cues in Serato Markers_ (ersetzen mit --ersetzen)" in out


def test_ersetzen_replaces_cues_and_keeps_other_markers2_entries(track, run_cli, production, tmp_path):
    path = track(cues=OLD_CUES, version=4)
    before = path.read_bytes()
    old_v1 = parse_markers_v1(read_geobs(path)[MARKERS_V1])
    cues = expected_cues(production, path, replace=True)
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--force", "--sicherung", tmp_path / "backups")
    assert code == 0, out
    entries = parse_markers2(read_geobs(path)[MARKERS2])
    assert tuple(e for e in entries if isinstance(e, CueEntry)) == cues
    assert [e for e in entries if isinstance(e, RawEntry)] == [COLOR, LOOP, BPMLOCK]
    new_v1 = parse_markers_v1(read_geobs(path)[MARKERS_V1])
    assert new_v1.entries[V1_CUE_SLOTS:] == old_v1.entries[V1_CUE_SLOTS:]
    assert new_v1.track_color == old_v1.track_color
    check_oracle(path, cues)
    assert audio_bytes(path.read_bytes()) == audio_bytes(before)
    assert f"geschrieben und geprüft: {len(cues)} Cues, 3 vorhandene ersetzt (Sicherung " in out
    run_cli("zurueck", tmp_path / "backups")
    assert path.read_bytes() == before


def test_ersetzen_dry_run_states_the_replacement(track, run_cli, production):
    path = track(cues=OLD_CUES)
    before = path.read_bytes()
    n_cues = len(expected_cues(production, path, replace=True))
    code, out, _ = run_cli("vorschlag", path, "--ersetzen")
    assert code == 0 and path.read_bytes() == before
    assert f"  würde {n_cues} Cues schreiben und 3 vorhandene ersetzen\n" in out  # no "würde …, ersetzt" any more


def test_track_without_grid_is_skipped(track, run_cli, tmp_path):
    path = track(grid=False)
    before = path.read_bytes()
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "backups")
    assert code == 0 and path.read_bytes() == before
    assert "track.mp3  –  übersprungen: kein Beatgrid – erst in Serato analysieren" in out  # listed: the user can act
    assert summary(out)["ohne Beatgrid"] == 1 and "Nicht einzeln aufgeführt" not in out


def test_track_without_grid_but_with_cues_is_only_counted(track, run_cli, tmp_path):
    track("grid_fehlt_cues_da.mp3", grid=False, cues=OLD_CUES)
    code, out, _ = run_cli("vorschlag", tmp_path / "music")
    assert code == 0 and "grid_fehlt_cues_da.mp3" not in out
    assert summary(out)["ohne Beatgrid"] == 1
    assert "(erst in Serato analysieren; davon 1 mit vorhandenen Cues)" in out
    assert "Nicht einzeln aufgeführt: 1 ohne Beatgrid mit vorhandenen Cues (jeden Track zeigen: --alle)." in out
    _, out, _ = run_cli("vorschlag", tmp_path / "music", "--alle")
    assert "grid_fehlt_cues_da.mp3  –  übersprungen: kein Beatgrid – erst in Serato analysieren (hat schon 3 Cues)" in out
    _, out, _ = run_cli("vorschlag", tmp_path / "music", "--ersetzen")  # --ersetzen would need the grid
    assert "grid_fehlt_cues_da.mp3  –  übersprungen: kein Beatgrid" in out


# ----------------------------------------------------------------------------- safety


def test_writing_is_refused_while_serato_runs(track, run_cli, tmp_path):
    path = track()
    before = path.read_bytes()
    code, _, err = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b", serato=["Serato DJ Pro.exe"])
    assert code == 3 and path.read_bytes() == before
    assert "Serato läuft (Serato DJ Pro.exe)" in err and "--trotz-serato" in err

    code, out, _ = run_cli("vorschlag", path, serato=["Serato DJ Pro.exe"])
    assert code == 0 and path.read_bytes() == before
    assert "Hinweis: Serato läuft" in out

    code, out, _ = run_cli(
        "vorschlag", path, "--schreiben", "--trotz-serato", "--sicherung", tmp_path / "b", serato=["Serato DJ Pro.exe"]
    )
    assert code == 0 and path.read_bytes() != before
    assert "trotzdem geschrieben" in out

    code, _, err = run_cli("zurueck", tmp_path / "b", serato=["Serato DJ Pro.exe"])
    assert code == 3 and "Serato läuft" in err


def test_unknown_serato_state_refuses_writing(track, run_cli, tmp_path):
    path = track()
    before = path.read_bytes()

    def broken() -> list[str]:
        raise OSError("tasklist fehlt")

    code, _, err = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b", serato=broken)
    assert code == 3 and path.read_bytes() == before
    assert "Konnte nicht prüfen, ob Serato läuft" in err


def test_serato_processes_falls_back_to_tasklist(monkeypatch):
    """cli.serato_processes is serato_watch.serato_processes: Toolhelp32, else tasklist (as cli did before)."""
    listing = '"System Idle Process","0","Services","0","8 K"\n"Serato DJ Pro.exe","4711","Console","1","900.000 K"\n' \
              '"serato-helper.exe","12","Console","1","1 K"\n"python.exe","1","Console","1","1 K"\n'
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=listing)

    def no_toolhelp():
        raise OSError("Toolhelp32 kaputt")

    assert cli.serato_processes is serato_watch.serato_processes
    monkeypatch.setattr(serato_watch.sys, "platform", "win32")
    monkeypatch.setattr(serato_watch, "_toolhelp_names", no_toolhelp)
    monkeypatch.setattr(serato_watch.subprocess, "run", fake_run)
    assert cli.serato_processes() == ["Serato DJ Pro.exe", "serato-helper.exe"]
    assert seen["cmd"][0] == "tasklist"


def test_failing_track_does_not_stop_the_batch(track, run_cli, production, tmp_path):
    first, locked, last = track("a.mp3"), track("b.mp3"), track("c.mp3")
    locked_before = locked.read_bytes()
    locked.chmod(stat.S_IREAD)
    try:
        code, out, _ = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "backups")
    finally:
        locked.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert code == 1
    assert locked.read_bytes() == locked_before
    assert cues_of(first) and cues_of(last)
    assert "Fehler: Datei ist schreibgeschützt" in out
    assert summary(out)["Fehler"] == 1 and summary(out)["geschrieben und geprüft"] == 2
    assert len(backup_records(tmp_path / "backups")) == 2


def test_leftover_temporary_files_are_reported_not_deleted(track, run_cli, tmp_path):
    path = track()
    leftover = path.parent / ".track.abc123.autocue-tmp"
    leftover.write_bytes(b"halb")
    code, out, _ = run_cli("vorschlag", path)
    assert code == 0
    assert leftover.read_bytes() == b"halb"
    assert "Rest eines abgebrochenen Schreibvorgangs" in out and str(leftover) in out


def test_ctrl_c_stops_between_tracks(track, run_cli, monkeypatch, tmp_path):
    first, second = track("a.mp3"), track("b.mp3")
    second_before = second.read_bytes()
    original = FakeCueModel.predict_proba

    def interrupted(self, track_input):
        signal.raise_signal(signal.SIGINT)  # Ctrl+C while the first track is being proposed
        monkeypatch.setattr(FakeCueModel, "predict_proba", original)
        return original(self, track_input)

    monkeypatch.setattr(FakeCueModel, "predict_proba", interrupted)
    code, out, err = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "backups")
    assert code == 1
    assert "Abbruch angefordert" in err
    assert "Abgebrochen nach 1 von 2 Dateien: Strg+C." in out
    assert cues_of(first) and second.read_bytes() == second_before
    assert list((tmp_path / "music").glob("*.autocue-tmp")) == []
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_ctrl_c_inside_a_write_lets_the_write_finish(track, run_cli, production, monkeypatch, tmp_path):
    path, other = track("a.mp3"), track("b.mp3")
    cues = expected_cues(production, path)
    other_before = other.read_bytes()
    original = tagwrite._replace_file

    def replace_with_two_interrupts(*args, **kwargs):
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)  # a second Ctrl+C would abort at once outside a write
        return original(*args, **kwargs)

    monkeypatch.setattr(tagwrite, "_replace_file", replace_with_two_interrupts)
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "backups")
    assert code == 1
    assert cues_of(path) == cues
    check_oracle(path, cues)
    assert other.read_bytes() == other_before
    assert "geschrieben und geprüft" in out and "Abgebrochen nach 1 von 2 Dateien: Strg+C." in out
    assert list((tmp_path / "music").glob("*.autocue-tmp")) == []


def test_ctrl_c_right_after_a_write_still_reports_it(track, run_cli, monkeypatch, tmp_path):
    """Regression: a Ctrl+C between apply_write and the bookkeeping lost the written track."""
    path, other = track("a.mp3"), track("b.mp3")
    other_before = other.read_bytes()
    original = tagwrite.apply_write

    def write_then_interrupt(*args, **kwargs):
        record = original(*args, **kwargs)
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)
        return record

    monkeypatch.setattr(tagwrite, "apply_write", write_then_interrupt)
    out_csv = tmp_path / "v.csv"
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b", "--csv", out_csv)
    assert code == 1
    assert cues_of(path) and other.read_bytes() == other_before
    assert summary(out)["geschrieben und geprüft"] == 1 and "zurueck --lauf b\n" in out
    assert any(Path(row.split(";")[0]).name == "a.mp3" for row in out_csv.read_text(encoding="utf-8-sig").splitlines()[1:])


def test_failure_after_ctrl_c_counts_as_interrupted(track, run_cli, monkeypatch, tmp_path):
    """ffmpeg gets the console's Ctrl+C too; the track it was decoding is not a failure."""
    track("a.mp3"), track("b.mp3")

    def killed(self, track_input):
        signal.raise_signal(signal.SIGINT)
        raise RuntimeError("ffmpeg beendet")

    monkeypatch.setattr(FakeCueModel, "predict_proba", killed)
    code, out, _ = run_cli("vorschlag", tmp_path / "music")
    assert code == 1
    assert "durch Strg+C abgebrochen, nichts geschrieben" in out and summary(out)["Fehler"] == 0
    assert "Abgebrochen nach 0 von 2 Dateien: Strg+C." in out and "b.mp3" not in out


# ----------------------------------------------------------------------------- csv, limit, model, info, usage


def test_csv_output(track, run_cli, production, tmp_path):
    new = track("neu.mp3")
    track("alt.mp3", cues=OLD_CUES)
    track("leer.mp3", grid=False)
    cues = expected_cues(production, new)
    out_csv = tmp_path / "out" / "vorschlag.csv"
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--csv", out_csv)
    assert code == 0 and f"CSV geschrieben: {out_csv}" in out
    assert "alt.mp3" not in out and "alle stehen in der CSV" in out  # the CSV holds the tracks the listing leaves out
    with out_csv.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh, delimiter=";"))
    assert rows[0] == list(cli.CSV_HEADER)
    by_status = {}
    for row in rows[1:]:
        by_status.setdefault(row[1], []).append(row)
    assert [Path(r[0]).name for r in by_status["hat_cues"]] == ["alt.mp3"]
    assert [Path(r[0]).name for r in by_status["kein_grid"]] == ["leer.mp3"]
    assert [(int(r[2]), r[5]) for r in by_status["ok"]] == [(c.index + 1, c.name) for c in cues]
    assert all(r[4].count(":") == 1 and "." in r[4] and "," in r[6] for r in by_status["ok"])


def test_limit_counts_only_tracks_with_a_proposal(track, run_cli, tmp_path):
    track("a.mp3", cues=OLD_CUES)
    for name in ("b.mp3", "c.mp3", "d.mp3"):
        track(name)
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--limit", "2")
    assert code == 0
    assert "[3/4]" in out and "d.mp3" not in out
    assert "--limit 2 erreicht: 3 von 4 Dateien bearbeitet." in out
    assert summary(out) == {"Dateien": 3, "mit Vorschlag": 2, "mit vorhandenen Cues übersprungen": 1, "Fehler": 0}


def test_missing_model_is_exit_code_4(track, run_cli, tmp_path):
    path = track()
    code, _, err = run_cli("vorschlag", path, "--modell", tmp_path / "nichts", model=False)
    assert code == 4 and "noch nicht trainiert" in err


def test_info_shows_model_and_data(run_cli):
    code, out, _ = run_cli("info")
    assert code == 0
    assert "Klasse: fake_cue_model.FakeCueModel, Feature-Version 1" in out
    assert "Rezept: fake-rezept" in out and "trainiert auf: 42 Tracks" in out and "cv.f1: 0,5" in out
    assert re.search(r"erstellt: \d\d\.\d\d\.\d{4}, \d\d:\d\d Uhr", out)
    assert "Daten:" in out and "Feature-Cache:" in out
    assert "  Ausgeschlossene Ordner (nie bearbeitet): samples, Eigenbau\n" in out


def test_usage_errors_are_exit_code_2(track, run_cli, tmp_path):
    assert run_cli("vorschlag", tmp_path / "gibt-es-nicht")[0] == 2
    code, _, err = run_cli("gibtsnicht", model=False)
    assert code == 2 and "Fehler: unbekannter Befehl" in err
    code, _, err = run_cli("vorschlag", tmp_path, "--limit", "0")
    assert code == 2 and "ganze Zahl ab 1" in err
    code, _, err = run_cli("vorschlag", tmp_path, "--genre", "schlager")
    assert code == 2 and "--genre: ungültiger Wert" in err


def test_abbreviated_options_are_refused(track, run_cli):
    """Regression: argparse prefix matching turned "--sch" into --schreiben."""
    path = track()
    before = path.read_bytes()
    for abbreviation in ("--sch", "--w", "--f", "--trotz"):
        code, _, err = run_cli("vorschlag", path, abbreviation)
        assert code == 2 and "unbekannte Angaben" in err, abbreviation
    assert path.read_bytes() == before


def test_folder_without_mp3_is_a_usage_error(run_cli, tmp_path):
    (tmp_path / "flac").mkdir()
    (tmp_path / "flac" / "x.flac").write_bytes(b"fLaC")
    code, _, err = run_cli("vorschlag", tmp_path / "flac")
    assert code == 2 and "Keine MP3-Dateien in" in err


# ----------------------------------------------------------------------------- regressions


@pytest.mark.parametrize("make_target", ["first-track", "existing-text", "no-csv-suffix"])
def test_csv_target_is_checked_before_the_run(track, run_cli, tmp_path, make_target):
    """Regression: "--csv a.mp3 b.mp3" overwrote a.mp3 with CSV text in a dry run."""
    first, second = track("a.mp3"), track("b.mp3")
    notes = tmp_path / "notizen.csv"
    notes.write_text("meine Notizen\n", encoding="utf-8")
    target = {"first-track": first, "existing-text": notes, "no-csv-suffix": tmp_path / "vorschlag.txt"}[make_target]
    before = {p: p.read_bytes() for p in (first, second, notes)}
    code, out, err = run_cli("vorschlag", "--csv", target, second)
    assert code == 2
    assert ("Endung .csv" if make_target != "existing-text" else "keine CSV von autocue") in err
    assert {p: p.read_bytes() for p in before} == before
    assert "Zusammenfassung" not in out and not (tmp_path / "vorschlag.txt").exists()


def test_csv_written_by_autocue_may_be_overwritten(track, run_cli, tmp_path):
    track("a.mp3")
    out_csv = tmp_path / "v.CSV"
    assert run_cli("vorschlag", tmp_path / "music", "--csv", out_csv)[0] == 0
    first = out_csv.read_bytes()
    assert run_cli("vorschlag", tmp_path / "music", "--csv", out_csv)[0] == 0
    assert out_csv.read_bytes() == first


def test_unwritable_backup_folder_stops_before_any_track(track, run_cli, tmp_path):
    path = track()
    before = path.read_bytes()
    blocker = tmp_path / "datei"
    blocker.write_bytes(b"x")
    code, out, err = run_cli("vorschlag", path, "--schreiben", "--sicherung", blocker / "sicherung")
    assert code == 2 and "Sicherungsordner nicht beschreibbar" in err
    assert path.read_bytes() == before and "[1/1]" not in out


def test_no_empty_backup_folder_is_left_when_nothing_was_written(track, run_cli, tmp_path):
    path = track(cues=OLD_CUES)
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b")
    assert code == 0 and not (tmp_path / "b").exists()
    assert "Rückgängig machen" not in out


def test_serato_started_during_the_batch_stops_writing(track, run_cli, monkeypatch, tmp_path):
    first, second = track("a.mp3"), track("b.mp3")
    second_before = second.read_bytes()
    calls = []

    def serato_comes_up() -> list[str]:
        calls.append(1)
        # start; track 1: 30-s watch, right before the replace; track 2: the watch finds Serato
        return [] if len(calls) <= 3 else ["Serato DJ Pro.exe"]

    monkeypatch.setattr(cli, "SERATO_RECHECK_S", 0.0)
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b", serato=serato_comes_up)
    assert code == 3  # Serato running: nothing more was written
    assert cues_of(first) and second.read_bytes() == second_before
    assert "nicht geschrieben: Serato wurde gestartet (Serato DJ Pro.exe)" in out
    assert "Abgebrochen nach 1 von 2 Dateien: Serato wurde gestartet (Serato DJ Pro.exe).\n" in out  # no nested brackets
    assert "zurueck --lauf b\n" in out and len(backup_records(tmp_path / "b")) == 1


def test_serato_started_during_a_restore_stops_it(track, run_cli, monkeypatch, tmp_path):
    first, second = track("a.mp3"), track("b.mp3")
    before = {p: p.read_bytes() for p in (first, second)}
    run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b")
    calls = []

    def serato_comes_up() -> list[str]:
        calls.append(1)
        # start; record 1: 30-s watch, right before the replace; record 2: the watch finds Serato
        return [] if len(calls) <= 3 else ["Serato DJ Pro.exe"]

    monkeypatch.setattr(cli, "SERATO_RECHECK_S", 0.0)
    code, out, _ = run_cli("zurueck", tmp_path / "b", serato=serato_comes_up)
    assert code == 3
    assert "Abgebrochen nach 1 von 2 Sicherungen: Serato wurde gestartet (Serato DJ Pro.exe).\n" in out
    assert sum(p.read_bytes() == before[p] for p in before) == 1


def test_any_failure_of_the_serato_check_refuses_writing(track, run_cli, tmp_path):
    path = track()
    before = path.read_bytes()

    def broken() -> list[str]:
        raise UnicodeDecodeError("cp850", b"\xff", 0, 1, "kaputt")

    code, _, err = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b", serato=broken)
    assert code == 3 and path.read_bytes() == before and "Konnte nicht prüfen" in err


def test_restore_conflict_names_the_newer_backup(track, run_cli, monkeypatch, tmp_path):
    path = track(cues=OLD_CUES)
    before = path.read_bytes()
    run_cli("vorschlag", path, "--schreiben", "--ersetzen", "--sicherung", tmp_path / "b1")
    monkeypatch.setattr(predict, "MAX_PROPOSED", 2)  # the second write differs from the first
    run_cli("vorschlag", path, "--schreiben", "--ersetzen", "--sicherung", tmp_path / "b2")
    ((old,), (new,)) = backup_records(tmp_path / "b1"), backup_records(tmp_path / "b2")
    written = path.read_bytes()
    code, out, _ = run_cli("zurueck", old)
    assert code == 1 and path.read_bytes() == written
    assert "erst die neueren Sicherungen dieser Datei zurückspielen" in out and str(new) in out
    assert "nichts wiederhergestellt" not in out  # once "nicht wiederhergestellt: … – nichts wiederhergestellt"
    assert run_cli("zurueck", new)[0] == 0 and run_cli("zurueck", old)[0] == 0
    assert path.read_bytes() == before


def test_empty_proposal_is_counted_and_keeps_existing_cues(track, run_cli, monkeypatch, tmp_path):
    path = track(cues=OLD_CUES)
    before = path.read_bytes()
    monkeypatch.setattr(FakeCueModel, "predict_proba", lambda self, t: np.zeros((t.n_bars, 4), np.float32))
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--ersetzen", "--sicherung", tmp_path / "b")
    assert code == 0 and path.read_bytes() == before
    assert "das Modell schlägt hier keine Cues vor, vorhandene Cues bleiben" in out
    assert summary(out)["mit Vorschlag"] == 0 and summary(out)["ohne Vorschlag"] == 1


def test_unreadable_files_do_not_stop_the_batch(track, run_cli, tmp_path):
    good = track("b.mp3")
    (tmp_path / "music" / "a_leer.mp3").write_bytes(b"")
    (tmp_path / "music" / "c_text.mp3").write_text("keine Musik\n" * 100, encoding="utf-8")
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b")
    assert code == 1
    assert cues_of(good)
    assert out.count("Fehler: keine lesbare MP3-Datei") == 2
    assert summary(out)["Fehler"] == 2 and summary(out)["geschrieben und geprüft"] == 1


def test_genre_option_for_files_outside_the_library(track, run_cli):
    path = track()
    _, out, _ = run_cli("vorschlag", path)
    assert "Genre-Gruppe other" in out
    _, out, _ = run_cli("vorschlag", path, "--genre", "techno")
    assert "Genre-Gruppe techno" in out


def test_features_come_from_the_cache_only_while_the_file_matches(track, tmp_path):
    path = track()
    cache = tmp_path / "cache"
    entry = features.process_record(predict.scan_file(path), cache)
    assert entry.ok

    def manifest(**changes) -> None:
        line = json.dumps(asdict(replace(entry, **changes)))
        (cache / features.MANIFEST_NAME).write_text(line + "\n", encoding="utf-8")

    manifest()
    assert predict.prepare_track(path, features_dir=cache).features_source == "cache"
    for changes in ({"mtime": entry.mtime + 1}, {"size": entry.size + 1}, {"path": entry.path.upper()}, {"ok": False}):
        manifest(**changes)
        assert predict.prepare_track(path, features_dir=cache).features_source == "audio", changes


# ----------------------------------------------------------------------------- compact listing, progress, wording


class FakeTerminal(io.StringIO):
    """A text stream that claims to be a terminal."""

    def isatty(self) -> bool:
        return True


def test_alle_lists_every_track(track, run_cli, tmp_path):
    track("a_neu.mp3"), track("b_alt.mp3", cues=OLD_CUES), track("c_ohne_grid.mp3", grid=False)
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--alle")
    assert code == 0
    assert "[1/3] music/a_neu.mp3" in out
    assert "[2/3] music/b_alt.mp3  –  übersprungen: hat schon 3 Cues (ersetzen mit --ersetzen)" in out
    assert "[3/3] music/c_ohne_grid.mp3  –  übersprungen: kein Beatgrid – erst in Serato analysieren" in out
    assert "3 MP3-Dateien – jeder Track wird aufgeführt" in out and "Nicht einzeln aufgeführt" not in out


def test_default_listing_keeps_the_counter_of_all_files(track, run_cli, tmp_path):
    for name in ("a.mp3", "b.mp3", "c.mp3"):
        track(name, cues=OLD_CUES)
    track("d.mp3")
    code, out, _ = run_cli("vorschlag", tmp_path / "music")
    assert code == 0
    assert "4 MP3-Dateien – aufgeführt werden Tracks mit Vorschlag oder Problem (jeden Track zeigen: --alle)" in out
    assert "[4/4] music/d.mp3" in out and "[1/4]" not in out and "a.mp3" not in out
    assert "Nicht einzeln aufgeführt: 3 mit vorhandenen Cues (jeden Track zeigen: --alle)." in out


def test_progress_goes_to_the_terminal_and_never_into_stdout(track, run_cli, monkeypatch, tmp_path):
    track("a.mp3", cues=OLD_CUES), track("b.mp3")
    terminal = FakeTerminal()
    monkeypatch.setattr(cli._Progress, "for_console", classmethod(lambda cls: cls(terminal)))
    code, out, err = run_cli("vorschlag", tmp_path / "music")
    assert code == 0
    shown = terminal.getvalue()
    assert "\rModell wird geladen …" in shown
    assert "\r[1/2] music/a.mp3" in shown and "\r[2/2] music/b.mp3" in shown  # also for a track that is not listed
    assert shown.endswith("\r") and shown.rsplit("\r", 2)[1].strip() == ""  # the status line is wiped at the end
    assert "\r" not in out and "\r" not in err
    assert "[2/2] music/b.mp3" in out and "a.mp3" not in out


def test_no_progress_line_without_a_terminal(track, run_cli, monkeypatch, tmp_path):
    track("a.mp3"), track("b.mp3", cues=OLD_CUES)
    code, out, err = run_cli("vorschlag", tmp_path / "music")  # pytest captures both streams: no terminal
    assert code == 0 and "\r" not in out and "\r" not in err
    assert cli._Progress.for_console().stream is None
    stdout = FakeTerminal()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    assert cli._Progress.for_console().stream is stdout  # stderr redirected, stdout still a terminal


def test_progress_line_fits_the_terminal_and_is_wiped(monkeypatch):
    terminal = FakeTerminal()
    progress = cli._Progress(terminal)
    monkeypatch.setattr(progress, "_columns", lambda: 20)
    progress.show("[1/9] " + "x" * 40)
    progress.show("[2/9] kurz")
    progress.clear()
    progress.clear()  # nothing on screen: writes nothing
    assert terminal.getvalue().split("\r")[1:] == ["[1/9] " + "x" * 12 + "…", "[2/9] kurz" + " " * 9, " " * 10, ""]
    silent = cli._Progress(None)
    silent.show("x")
    silent.clear()


def test_files_outside_the_library_are_shown_below_their_folder_argument(track, run_cli, tmp_path):
    path = track("Ordner äöü/Trück – neu.mp3")
    _, out, _ = run_cli("vorschlag", tmp_path / "music")
    assert "[1/1] music/Ordner äöü/Trück – neu.mp3" in out
    _, out, _ = run_cli("vorschlag", path)
    assert f"[1/1] {path}" in out


def test_a_single_cue_is_singular(track, run_cli, monkeypatch, tmp_path):
    path = track()
    monkeypatch.setattr(predict, "MAX_PROPOSED", 1)
    code, out, _ = run_cli("vorschlag", path)
    assert code == 0 and "Vorschlag: 1 Cue (" in out and "würde 1 Cue schreiben" in out
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b")
    assert code == 0 and "geschrieben und geprüft: 1 Cue (Sicherung" in out
    _, out, _ = run_cli("vorschlag", path, "--alle")  # the file holds that one cue now
    assert "übersprungen: hat schon 1 Cue (ersetzen mit --ersetzen)" in out


def test_cue_lines_stay_aligned_for_long_tracks():
    proposal = predict.Proposal(
        Path("x.mp3"), predict.OK,
        proposed=(PredCue(59_000.0, "", 31, 0.5), PredCue(612_345.0, "last 32", 320, 0.987), PredCue(1_000.0, "", None, None)),
        features_source="audio", genre_cluster="techno",
    )
    lines = cli._cue_lines(proposal)
    assert lines == [
        "  Vorschlag: 3 Cues (Features aus Audio, Genre-Gruppe techno; Takte ab 1 wie in Serato)",
        "    Cue 1  Takt   32   0:59.000  (ohne Name)  Score 0,50",
        "    Cue 2  Takt  321  10:12.345  last 32      Score 0,99",
        "    Cue 3  Takt    –   0:01.000  (ohne Name)",
    ]
    assert cli._csv_rows(proposal, predict.OK, "m")[2][3] == ""


class ClosingPipe(io.StringIO):
    """stdout whose reader quits after some lines (more, head, Select-Object -First)."""

    def __init__(self, lines: int) -> None:
        super().__init__()
        self.lines = lines

    def write(self, text: str) -> int:
        if self.getvalue().count("\n") >= self.lines:
            raise OSError(22, "Invalid argument")  # what Windows reports for a closed pipe
        return super().write(text)


def run_into_closing_pipe(monkeypatch, lines: int, argv: list, serato: tuple[str, ...] = ()) -> tuple[int, str]:
    """cli.main with a stdout whose reader quits after `lines` lines: (exit code, what the reader saw).

    sys.stdout is the previous stream again afterwards.
    """
    previous, pipe = sys.stdout, ClosingPipe(lines=lines)
    monkeypatch.setattr(sys, "stdout", pipe)
    code = cli.main([str(a) for a in argv], serato_check=lambda: list(serato))
    silenced = sys.stdout
    assert silenced is not pipe  # the rest went to os.devnull
    silenced.close()
    monkeypatch.setattr(sys, "stdout", previous)
    return code, pipe.getvalue()


def test_closed_output_stops_the_run_after_the_current_track(track, production, monkeypatch, capsys, tmp_path):
    """Regression: piping into a pager that quit raised a traceback in the middle of the batch.

    The reader quits during a.mp3's block, after a was written: b is not touched, and stderr
    names the backups (stdout is gone), so the user can still undo the write.
    """
    first, second = track("a.mp3"), track("b.mp3")
    second_before = second.read_bytes()
    n_cues = len(expected_cues(production, first))
    out_csv = tmp_path / "v.csv"
    argv = ["vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b", "--csv", out_csv, "--modell", production]
    code, seen = run_into_closing_pipe(monkeypatch, 3 + 2 + n_cues + 1, argv)  # header, a.mp3 block with its status line
    err = capsys.readouterr().err
    assert code == 1
    assert "geschrieben und geprüft" in seen and "b.mp3" not in seen
    assert cues_of(first) and second.read_bytes() == second_before  # stopped after the track it was on
    assert len(backup_records(tmp_path / "b")) == 1
    rows = out_csv.read_text(encoding="utf-8-sig").splitlines()[1:]
    assert {Path(row.split(";")[0]).name: row.split(";")[1] for row in rows} == {"a.mp3": "ok", "b.mp3": cli.STOPPED}
    assert "Ausgabe wurde geschlossen – 1 von 2 Dateien, Lauf angehalten; 1 Datei geschrieben und geprüft." in err
    assert f"Rückgängig machen: {cli.LAUNCHER} zurueck --lauf b\n" in err


def test_a_proposal_nobody_saw_is_not_written(track, production, monkeypatch, capsys, tmp_path):
    """The reader quits after "[1/2] music/a.mp3": its cues were never shown, so a is not written either."""
    first, second = track("a.mp3"), track("b.mp3")
    before = {p: p.read_bytes() for p in (first, second)}
    argv = ["vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b", "--modell", production]
    code, seen = run_into_closing_pipe(monkeypatch, 4, argv)
    err = capsys.readouterr().err
    assert code == 1 and seen.splitlines()[-1] == "[1/2] music/a.mp3"
    assert {p: p.read_bytes() for p in before} == before
    assert not (tmp_path / "b").exists()  # the probed backup folder is removed again
    assert "Ausgabe wurde geschlossen – 0 von 2 Dateien, Lauf angehalten; nichts geschrieben." in err
    assert "Rückgängig machen" not in err and "Traceback" not in err


def test_output_closed_before_the_first_track_writes_nothing(track, production, monkeypatch, capsys, tmp_path):
    """Even the Serato warning is a line nobody reads any more: the run stops before any track."""
    path = track()
    before = path.read_bytes()
    argv = ["vorschlag", path, "--schreiben", "--trotz-serato", "--sicherung", tmp_path / "b", "--modell", production]
    code, seen = run_into_closing_pipe(monkeypatch, 0, argv, serato=("Serato DJ Pro.exe",))
    assert code == 1 and seen == "" and path.read_bytes() == before and not (tmp_path / "b").exists()
    assert "nichts geschrieben" in capsys.readouterr().err
    code, seen = run_into_closing_pipe(monkeypatch, 3, ["info", "--modell", production])  # `info | more` quit early
    assert code == 0 and seen.count("\n") == 3 and "Traceback" not in capsys.readouterr().err


def test_zurueck_with_closed_output_stops_between_records(track, run_cli, production, monkeypatch, capsys, tmp_path):
    """Regression: zurueck into a pager that quit ended with a traceback and exit code 120."""
    paths = [track("a.mp3"), track("b.mp3")]
    before = {p: p.read_bytes() for p in paths}
    run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b")
    written = {p: p.read_bytes() for p in paths}
    code, seen = run_into_closing_pipe(monkeypatch, 2, ["zurueck", tmp_path / "b"])  # record 1 and its result line
    err = capsys.readouterr().err
    assert code == 1 and "Traceback" not in err
    assert sum(p.read_bytes() == before[p] for p in paths) == 1 and sum(p.read_bytes() == written[p] for p in paths) == 1
    assert "Ausgabe wurde geschlossen – 1 von 2 Sicherungen bearbeitet: 1 wiederhergestellt" in err
    assert f'Fortsetzen: {cli.LAUNCHER} zurueck "{(tmp_path / "b").resolve()}"' in err
    code, out, _ = run_cli("zurueck", tmp_path / "b")  # the rest; the record done before is "schon wiederhergestellt"
    assert code == 0 and all(p.read_bytes() == before[p] for p in paths)
    assert summary_rows(out) == {"wiederhergestellt": 1, "schon wiederhergestellt": 1, "nicht wiederhergestellt": 0}


def test_undo_hint_without_launcher_names_the_project_folder(track, run_cli, monkeypatch, tmp_path):
    path = track()
    monkeypatch.setattr(cli, "LAUNCHER", tmp_path / "fehlt.cmd")
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b")
    assert code == 0
    assert f"Rückgängig machen: (im Ordner {cli.PROJECT_ROOT}) python -m autocue zurueck --lauf b\n" in out


# ----------------------------------------------------------------------------- info with real and incomplete meta


REAL_META = {  # a meta as autocue.predict.save_production writes it into production.json (example values)
    "created": "2026-11-16T02:00:00",
    "feature_version": features.FEATURE_VERSION,
    "trained_on": "alle Tracks mit Cues (CV-Folds 0-4 + gesperrtes Testset)",
    "n_train_tracks": 2500,
    "recipe": [
        {"name": "gbm", "class": "autocue.models.gbm.GbmModel", "config": {}, "seed": 0, "weights": [1.0, 1.0, 1.0, 1.0]},
        {"name": "crnn", "class": "autocue.models.crnn.CrnnModel", "config": {}, "seed": 0, "weights": [1.0, 1.0, 1.0, 1.0]},
        {
            "name": "structnet", "class": "autocue.models.structnet.StructNetModel",
            "config": {"rank_weight": 0.5, "alternate_rank": True, "n_seeds": 4}, "seed": 0, "weights": [1.0, 1.0, 1.0, 1.0],
        },
        {"name": "endcue", "class": "autocue.models.endcue.EndCueModel", "config": {}, "seed": 0, "weights": [0.0, 1.0, 1.0, 1.0]},
    ],
    "cv_exact": {"hits": 9000, "precision": 0.7607151408731743, "recall": 0.8303711447987454, "f1": 0.7940184112967051},
    "locked_test_exact": {"hits": 1056, "precision": 0.7624548736462093, "recall": 0.8295365278868814, "f1": 0.7945823927765236},
    "locked_test_note": "gemessen mit models/cv_only (auf den CV-Folds trainiert), nicht mit diesem Modell",
}


def info_of(run_cli, path: Path) -> tuple[int, str]:
    code, out, err = run_cli("info", "--modell", path, model=False)
    assert err == ""
    return code, out


def test_real_meta_has_the_keys_of_the_meta_in_models_production():
    """REAL_META holds example values; its keys must stay those of the real production model (when there is one)."""
    real = cli.PRODUCTION_DIR / predict.PRODUCTION_FILE
    if not real.is_file():
        pytest.skip(f"no production model at {cli.PRODUCTION_DIR}")
    assert set(json.loads(real.read_text(encoding="utf-8"))["meta"]) == set(REAL_META)


def test_info_with_a_complete_production_meta(run_cli, tmp_path):
    path = tmp_path / "echt"
    predict.save_production(FakeCueModel(), DecodeParams(), REAL_META, path)
    code, out = info_of(run_cli, path)
    assert code == 0
    assert "  erstellt: 16.11.2026, 02:00 Uhr\n" in out
    assert "  trainiert auf: 2500 Tracks mit Cues und Beatgrid – alle Tracks mit Cues (CV-Folds 0-4 + gesperrtes Testset)\n" in out
    assert "    Präzision: Anteil der Vorschläge, die auf der Taktlinie eines von Hand gesetzten Cues liegen;\n" in out
    assert "    (verglichen werden nur die Positionen, nicht die Namen).\n" in out
    assert "  Rezept: Ensemble aus 4 Modellen (Mittelwert der Wahrscheinlichkeiten)\n" in out
    assert "    gbm        autocue.models.gbm.GbmModel\n" in out
    assert "    structnet  autocue.models.structnet.StructNetModel  rank_weight=0,5, alternate_rank=ja, n_seeds=4\n" in out
    assert "    endcue     autocue.models.endcue.EndCueModel        nur für last 32, last 24, last 16\n" in out
    assert "Qualität (Treffer: Cue auf derselben Taktlinie, höchstens 60 ms daneben):" in out
    assert "    Kreuzvalidierung:    Präzision 0,761  Recall 0,830  F1 0,794  (9000 Treffer)\n" in out
    assert "    gesperrtes Testset:  Präzision 0,762  Recall 0,830  F1 0,795  (1056 Treffer)\n" in out
    assert "    Testset gemessen mit models/cv_only (auf den CV-Folds trainiert), nicht mit diesem Modell\n" in out
    assert "cv_exact" not in out and "{'" not in out and "n_train_tracks" not in out
    decoder = next(line for line in out.splitlines() if line.startswith("  Decoder: "))
    assert not re.search(r"\d\.\d", decoder) and "t_cue=" in decoder


@pytest.mark.parametrize(
    "meta",
    [
        {},
        {"created": "gestern", "trained_on": 5, "n_train_tracks": None, "cv_exact": "nicht gemessen", "locked_test_exact": {"f1": None}},
        {"recipe": [{"name": "x"}, "y", {"class": "a.B", "config": "kaputt", "seed": 3, "weights": "?"}, {"weights": [0.5, 1]}]},
        {"recipe": [], "cv_exact": {}, "created": 12345, "tracks": "viele", "extra": {"a": [1.5, True]}},
    ],
    ids=["leer", "falsche-typen", "rezept-seltsam", "sonstiges"],
)
def test_info_never_fails_on_missing_or_odd_meta(run_cli, tmp_path, meta):
    path = tmp_path / "alt"
    predict.save_production(FakeCueModel(), DecodeParams(), meta, path)
    if "created" not in meta:  # save_production adds it; older models may lack it
        document = json.loads((path / predict.PRODUCTION_FILE).read_text(encoding="utf-8"))
        del document["meta"]["created"]
        (path / predict.PRODUCTION_FILE).write_text(json.dumps(document), encoding="utf-8")
    code, out = info_of(run_cli, path)
    assert code == 0 and f"Modell: {path}" in out and "  Decoder: " in out and "Daten:" in out
    if not meta:
        assert "erstellt" not in out and "trainiert auf" not in out and "Qualität" not in out


def test_info_odd_meta_texts(run_cli, tmp_path):
    meta = {"recipe": [{"name": "x", "class": "a.B", "seed": 3, "weights": [0.5, 1.0, 1.0, 1.0]}], "extra": {"a": [1.5, True]}}
    path = tmp_path / "alt"
    predict.save_production(FakeCueModel(), DecodeParams(), meta, path)
    _, out = info_of(run_cli, path)
    assert "    x  a.B  Seed 3, Gewichte 0,5 / 1 / 1 / 1\n" in out
    assert "  extra.a: [1,5, ja]\n" in out


def test_info_without_model_still_shows_the_data(run_cli, tmp_path):
    code, out = info_of(run_cli, tmp_path / "nichts")
    assert code == 4 and "Modell: Kein Modell in" in out and "Daten:" in out


def test_info_counts_the_index(run_cli, monkeypatch, tmp_path):
    index = tmp_path / "index.jsonl"
    records = [
        {"cues": [{"slot": 0}], "has_grid": True}, {"cues": [{"slot": 0}], "has_grid": False},
        {"cues": [], "has_grid": True}, {"cues": [], "has_grid": False},
    ]
    index.write_text("".join(json.dumps(r) + "\n" for r in records) + "kaputt\n\n", encoding="utf-8")
    monkeypatch.setattr(cli, "INDEX_PATH", index)
    _, out, _ = run_cli("info")
    assert re.search(rf"  Index: {re.escape(str(index))} \(Stand \d\d\.\d\d\.\d{{4}}, \d\d:\d\d Uhr\)\n", out)
    assert (  # tracks with cues split by grid, so the count matches "trainiert auf: … mit Cues und Beatgrid"
        "    5 Tracks: 1 mit Cues und Beatgrid, 1 mit Cues ohne Beatgrid, 1 ohne Cues mit Beatgrid "
        "(Kandidaten für vorschlag), 1 ohne Cues und ohne Beatgrid\n" in out
    )
    monkeypatch.setattr(cli, "INDEX_PATH", tmp_path / "fehlt.jsonl")
    _, out, _ = run_cli("info")
    assert f"  Index: {tmp_path / 'fehlt.jsonl'} (fehlt)" in out


# ----------------------------------------------------------------------------- launcher autocue.cmd


@pytest.mark.skipif(sys.platform != "win32", reason="autocue.cmd is the Windows launcher")
def test_launcher_runs_from_any_folder_with_spaces_and_umlauts(track, production, tmp_path):
    """autocue.cmd from another folder: arguments with spaces and umlauts, UTF-8 output, exit codes 0/1/2."""
    folder = tmp_path / "Prüf Ördner mit Leerzeichen"
    music = folder / "Musik äöü ß"
    music.mkdir(parents=True)
    shutil.copyfile(track("neu.mp3"), music / "Trück – neu.mp3")
    before = (music / "Trück – neu.mp3").read_bytes()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env["PYTHONPATH"] = str(Path(fake_cue_model.__file__).parent)  # the fake model's module; the launcher adds the project

    def launch(*args: str | Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(cli.LAUNCHER), *map(str, args)], cwd=folder, env=env, capture_output=True, timeout=600
        )

    done = launch("vorschlag", "Musik äöü ß", "--modell", production, "--csv", "Ergebnis äö.csv")
    out = done.stdout.decode("utf-8")
    assert done.returncode == 0, (out, done.stderr.decode("utf-8", "replace"))
    assert "[1/1] Musik äöü ß/Trück – neu.mp3" in out and "würde" in out
    assert not re.search(rb"\r(?!\n)", done.stdout + done.stderr)  # no status line in redirected output
    rows = (folder / "Ergebnis äö.csv").read_text(encoding="utf-8-sig").splitlines()
    assert rows[1].startswith(str(music / "Trück – neu.mp3") + ";ok;1;")
    assert (music / "Trück – neu.mp3").read_bytes() == before

    done = launch("info", "--modell", production)
    assert done.returncode == 0 and "Klasse: fake_cue_model.FakeCueModel" in done.stdout.decode("utf-8")

    (music / "kaputt.mp3").write_bytes(b"")
    done = launch("vorschlag", music / "kaputt.mp3", "--modell", production)
    assert done.returncode == 1 and "Fehler: keine lesbare MP3-Datei" in done.stdout.decode("utf-8")

    done = launch("vorschlag", "gibt es nicht ä.mp3", "--modell", production)
    assert done.returncode == 2 and "Nicht gefunden: gibt es nicht ä.mp3" in done.stderr.decode("utf-8")

    # Regression: with delayed expansion on (cmd /V:ON or the registry) cmd dropped the "!" of
    # a file name, and 51 library names contain one.
    bang = music / "Rushin' Around!.mp3"
    shutil.copyfile(music / "Trück – neu.mp3", bang)
    raw = f'cmd /V:ON /S /C ""{cli.LAUNCHER}" vorschlag "{bang}" --modell "{production}""'
    done = subprocess.run(raw, cwd=folder, env=env, capture_output=True, timeout=600)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert "Rushin' Around!.mp3" in done.stdout.decode("utf-8")


# ----------------------------------------------------------------------------- more regressions


@contextmanager
def windows_lock(path: Path, share: int) -> Iterator[None]:
    """Hold path open for reading and writing with the given share mode (0: exclusive, 1: others may read)."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    handle = kernel32.CreateFileW(str(path), 0xC0000000, share, None, 3, 0, None)  # GENERIC_READ|WRITE, OPEN_EXISTING
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows share modes")


def test_relative_backup_folder_is_shown_absolute(track, run_cli, monkeypatch, tmp_path):
    """Regression: the undo hint repeated a relative --sicherung, which only worked from the same folder."""
    path = track()
    before = path.read_bytes()
    monkeypatch.chdir(tmp_path / "music")
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", "sich")
    absolute = (tmp_path / "music" / "sich").resolve()
    assert code == 0
    assert f"Cues werden geschrieben, Sicherungen nach {absolute}\n" in out
    assert out.splitlines()[-1] == f"Rückgängig machen: {cli.LAUNCHER} zurueck --lauf sich"
    monkeypatch.chdir(tmp_path)  # the hint works from anywhere: the run is found in the ledger
    assert run_cli("zurueck", "--lauf", "sich")[0] == 0 and path.read_bytes() == before


def test_write_without_sicherung_uses_the_default_folder(track, run_cli, default_backups):
    path = track()
    code, out, _ = run_cli("vorschlag", path, "--schreiben")
    (folder,) = default_backups.iterdir()
    assert code == 0 and len(backup_records(folder)) == 1
    assert re.fullmatch(r"\d{8}-\d{6}", folder.name)
    assert out.splitlines()[-1] == f"Rückgängig machen: {cli.LAUNCHER} zurueck --lauf {folder.name}"


def test_second_zurueck_reports_already_restored(track, run_cli, tmp_path):
    """Regression: a second zurueck changed nothing but ended with exit 1 and "nicht … – nichts wiederhergestellt"."""
    paths = [track("a.mp3"), track("b.mp3")]
    before = {p: p.read_bytes() for p in paths}
    run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b")
    assert run_cli("zurueck", tmp_path / "b")[0] == 0
    state = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths}
    code, out, _ = run_cli("zurueck", tmp_path / "b")
    assert code == 0 and {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths} == state
    assert all(p.read_bytes() == before[p] for p in paths)
    assert out.count("  schon wiederhergestellt: die Serato-Marker sind wie vor dem Schreiben – nichts geändert") == 2
    assert summary_rows(out) == {"wiederhergestellt": 0, "schon wiederhergestellt": 2, "nicht wiederhergestellt": 0}


def test_restore_conflict_without_newer_backup_says_what_happened(track, run_cli, tmp_path):
    """Cues the user changed after the write stay as they are; that is no failure (tolerant undo)."""
    path = track()
    run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b")
    tags = ID3(path)  # as if Serato had changed the cues since
    tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=MARKERS2, data=serialize_markers2([COLOR, *OLD_CUES])))
    tags.save(path, v2_version=3)
    changed = path.read_bytes()
    code, out, _ = run_cli("zurueck", tmp_path / "b")
    assert code == 0 and path.read_bytes() == changed
    assert "  von dir geändert – bleibt so (die Cues sind nicht mehr die von autocue)\n" in out
    assert summary_rows(out) == {"wiederhergestellt": 0, "von dir geändert – bleiben so": 1, "nicht wiederhergestellt": 0}


@pytest.mark.parametrize("mode", [[], ["--alle"], ["--ersetzen"]])
def test_no_grid_with_cues_is_counted_the_same_in_every_mode(track, run_cli, tmp_path, mode):
    """Regression: "davon N mit vorhandenen Cues" was missing with --alle and --ersetzen."""
    track("a.mp3", grid=False, cues=OLD_CUES), track("b.mp3", grid=False)
    _, out, _ = run_cli("vorschlag", tmp_path / "music", *mode)
    assert "  2 ohne Beatgrid (erst in Serato analysieren; davon 1 mit vorhandenen Cues)\n" in out


def test_csv_and_backup_folder_are_refused_in_the_music_folder(track, run_cli, monkeypatch, tmp_path):
    """Regression: --csv wrote into the library in a dry run (also a relative --csv typed in the library)."""
    music = tmp_path / "Musik"
    monkeypatch.setattr(cli, "LIBRARY_ROOT", music / "Library")
    (music / "Library").mkdir(parents=True)
    path = track()
    before = path.read_bytes()
    for target in (music / "v.csv", music / "Library" / "neu" / "v.csv"):
        code, out, err = run_cli("vorschlag", path, "--csv", target)
        assert code == 2 and f"liegt im Musikordner {music.resolve()}" in err and "[1/1]" not in out
    monkeypatch.chdir(music / "Library")
    code, _, err = run_cli("vorschlag", path, "--csv", "vorschlaege.csv")
    assert code == 2 and "--csv vorschlaege.csv liegt im Musikordner" in err
    code, _, err = run_cli("vorschlag", path, "--schreiben", "--sicherung", music / "sich")
    assert code == 2 and "--sicherung" in err and "liegt im Musikordner" in err
    assert sorted(p.relative_to(music).as_posix() for p in music.rglob("*")) == ["Library"]
    assert path.read_bytes() == before
    assert cli._music_folder_problem("--csv", cli.DEFAULT_LIBRARY_ROOT.parent / "x.csv")  # the real one, checked only


def test_read_only_csv_is_refused_before_the_run(track, run_cli, tmp_path):
    """Regression: a CSV another program held open was found only after the whole run."""
    path = track()
    out_csv = tmp_path / "v.csv"
    assert run_cli("vorschlag", path, "--csv", out_csv)[0] == 0
    first = out_csv.read_bytes()
    out_csv.chmod(stat.S_IREAD)
    try:
        code, out, err = run_cli("vorschlag", path, "--csv", out_csv)
    finally:
        out_csv.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert code == 2 and "[1/1]" not in out and out_csv.read_bytes() == first
    assert "ist schreibgeschützt oder in einem anderen Programm geöffnet (z. B. Excel)" in err
    assert "nichts geändert" not in err


@windows_only
def test_csv_held_open_like_excel_is_refused_before_the_run(track, run_cli, tmp_path):
    path = track()
    out_csv = tmp_path / "Ergebnis ä.csv"
    assert run_cli("vorschlag", path, "--csv", out_csv)[0] == 0
    with windows_lock(out_csv, share=1):  # Excel: others may read, nobody may write
        code, out, err = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b", "--csv", out_csv)
    assert code == 2 and "[1/1]" not in out and not (tmp_path / "b").exists()
    assert "in einem anderen Programm geöffnet (z. B. Excel)" in err


def test_csv_failing_at_the_end_is_reported_without_false_claims(track, run_cli, monkeypatch, tmp_path):
    track("a.mp3"), track("b.mp3", cues=OLD_CUES)

    def locked(path, rows):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(cli, "_write_csv", locked)
    out_csv = tmp_path / "v.csv"
    code, out, err = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b", "--csv", out_csv)
    assert code == 1
    assert f"CSV nicht geschrieben: {out_csv} ist schreibgeschützt oder in einem anderen Programm geöffnet" in err
    assert "nichts geändert" not in err  # the audio file was written
    assert "alle stehen in der CSV" not in out and "CSV geschrieben" not in out
    assert out.splitlines()[-1].startswith("Rückgängig machen: ")


def test_undo_command_is_the_last_line_also_with_csv(track, run_cli, tmp_path):
    """Regression: with --csv the "CSV geschrieben" line came after the undo command."""
    path = track()
    out_csv = tmp_path / "v.csv"
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "b", "--csv", out_csv)
    lines = out.splitlines()
    assert code == 0 and lines[-2] == f"CSV geschrieben: {out_csv.resolve()}"
    assert lines[-1] == f"Rückgängig machen: {cli.LAUNCHER} zurueck --lauf b"


def test_a_file_argument_that_is_no_mp3_is_not_counted_as_mp3(run_cli, tmp_path):
    note = tmp_path / "notiz.txt"
    note.write_text("x", encoding="utf-8")
    code, out, _ = run_cli("vorschlag", note)
    assert code == 1 and "\n1 Datei – aufgeführt werden" in out and "MP3-Datei –" not in out


def test_info_never_prints_python_none(run_cli, tmp_path):
    path = tmp_path / "alt"
    meta = {"n_train_tracks": None, "cv_exact": {"precision": 0.7, "hits": None}, "locked_test_exact": None, "extra": None}
    predict.save_production(FakeCueModel(), DecodeParams(), meta, path)
    code, out = info_of(run_cli, path)
    assert code == 0 and "None" not in out
    assert "    Kreuzvalidierung:    Präzision 0,700  Recall –  F1 –\n" in out
    assert "    gesperrtes Testset:  –\n" in out and "  extra: –\n" in out


def test_access_denied_reads_as_locked_not_as_broken_mp3(track):
    proposal = predict.Proposal(Path("x.mp3"), predict.FAILED, "keine lesbare MP3-Datei ([Errno 13] Permission denied: 'x.mp3')")
    assert cli._message(proposal) == cli.LOCKED_TEXT
    other = predict.Proposal(Path("x.mp3"), predict.FAILED, "keine lesbare MP3-Datei (can't sync to MPEG frame)")
    assert cli._message(other) == other.message


@windows_only
def test_mp3_held_open_by_another_program_is_named_as_such(track, run_cli, tmp_path):
    """Regression: a locked file was reported as "keine lesbare MP3-Datei ([Errno 13] Permission denied: …)"."""
    locked, free = track("a.mp3"), track("b.mp3")
    with windows_lock(locked, share=0):
        code, out, _ = run_cli("vorschlag", tmp_path / "music", "--schreiben", "--sicherung", tmp_path / "b")
    assert code == 1
    assert f"music/a.mp3  –  Fehler: {cli.LOCKED_TEXT}" in out and "Errno" not in out
    assert cues_of(free) and summary(out)["geschrieben und geprüft"] == 1


def test_quoted_folder_with_trailing_backslash_gets_a_hint(run_cli, tmp_path):
    # what Python receives for: autocue.cmd vorschlag "C:\…\Ordner\" --alle
    code, _, err = run_cli("vorschlag", f'{tmp_path / "Ordner"}" --alle')
    assert code == 2 and "Nicht gefunden:" in err
    assert 'ohne abschließenden \\ angeben ("C:\\Musik" statt "C:\\Musik\\")' in err
    code, _, err = run_cli("vorschlag", tmp_path / "fehlt.mp3")
    assert code == 2 and "Hinweis" not in err


def test_no_status_line_when_stdout_is_a_pipe(monkeypatch):
    """`| more`: the pager pages in the same console, so the status line on stderr would mess it up."""
    read_end, write_end = os.pipe()
    try:
        with os.fdopen(write_end, "w", closefd=False) as pipe:
            monkeypatch.setattr(sys, "stdout", pipe)
            monkeypatch.setattr(sys, "stderr", FakeTerminal())
            assert cli._Progress.for_console().stream is None
        monkeypatch.setattr(sys, "stdout", io.StringIO())  # a file or capture: the status line stays on stderr
        assert cli._Progress.for_console().stream is sys.stderr
    finally:
        os.close(read_end)
        os.close(write_end)


def test_status_line_measures_wide_characters(monkeypatch):
    terminal = FakeTerminal()
    progress = cli._Progress(terminal)
    monkeypatch.setattr(progress, "_columns", lambda: 20)
    progress.show("[1/9] Doki Doki ドキドキ")  # 16 characters, 20 columns
    shown = terminal.getvalue().split("\r")[-1]
    assert cli._width(shown) <= 19 and shown.endswith("…") and shown.startswith("[1/9] Doki Doki ド")
    assert cli._width("e\u0301") == 1 and cli._fit("abc", 3) == "abc"
    progress.clear()
    assert terminal.getvalue().endswith("\r" + " " * cli._width(shown) + "\r")


def test_library_files_are_shown_relative_to_the_library(track, run_cli, monkeypatch, tmp_path):
    path = track("Techno/Bahn – neu.mp3")
    monkeypatch.setattr(cli, "LIBRARY_ROOT", tmp_path / "music")
    _, out, _ = run_cli("vorschlag", path)
    assert "[1/1] Techno/Bahn – neu.mp3\n" in out and str(tmp_path) not in out.split("[1/1]")[1].splitlines()[0]


# ----------------------------------------------------------------------------- excluded folders (samples)

EXCLUDED_TEXT = "ausgeschlossen: Ordner „samples“ wird nicht bearbeitet"


@pytest.fixture
def samples(track, tmp_path) -> list[Path]:
    """Three files in music/samples: grid only, grid and cues, neither; a text file posing as MP3."""
    files = [
        track("samples/a_grid.mp3"),
        track("samples/b_cues.mp3", cues=OLD_CUES),
        track("samples/c_ohne_grid.mp3", grid=False),
        tmp_path / "music" / "samples" / "d_text.mp3",
    ]
    files[-1].write_text("keine Musik\n" * 100, encoding="utf-8")
    return files


def state(paths: list[Path]) -> dict[Path, tuple[str, int]]:
    return {p: (digest(p), p.stat().st_mtime_ns) for p in paths}


def test_samples_are_only_counted_and_listed_with_alle(samples, track, run_cli, tmp_path):
    track("neu.mp3")
    before = state(samples)
    code, out, _ = run_cli("vorschlag", tmp_path / "music")
    assert code == 0 and state(samples) == before
    assert "samples/" not in out and "erst in Serato analysieren" not in out
    assert summary(out) == {"Dateien": 5, "mit Vorschlag": 1, "ausgeschlossen": 4, "Fehler": 0}
    assert sum(summary_rows(out).values()) == summary(out)["Dateien"]
    assert "  4 ausgeschlossen (nie bearbeitete Ordner: samples, Eigenbau)\n" in out
    assert "Nicht einzeln aufgeführt: 4 aus den ausgeschlossenen Ordnern samples, Eigenbau (jeden Track zeigen: --alle).\n" in out

    # --ersetzen lists tracks with cues and without grid it would otherwise hide, never the samples
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--ersetzen")
    assert code == 0 and state(samples) == before
    assert "samples/" not in out and "erst in Serato analysieren" not in out
    assert summary(out) == {"Dateien": 5, "mit Vorschlag": 1, "ausgeschlossen": 4, "Fehler": 0}
    assert "Nicht einzeln aufgeführt: 4 aus den ausgeschlossenen Ordnern samples, Eigenbau (jeden Track zeigen: --alle).\n" in out

    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--alle")
    assert code == 0 and state(samples) == before
    for number, path in enumerate(samples, 2):  # music/neu.mp3 comes first
        assert f"[{number}/5] music/samples/{path.name}  –  {EXCLUDED_TEXT}\n" in out
    assert "Nicht einzeln aufgeführt" not in out
    assert summary(out) == {"Dateien": 5, "mit Vorschlag": 1, "ausgeschlossen": 4, "Fehler": 0}


def test_on_another_computer_the_owner_folder_is_proposed_and_never_named(samples, track, run_cli, tmp_path, monkeypatch):
    """Paket A9 F2: "Eigenbau" is excluded only on the owner's computer; elsewhere no text names it."""
    from autocue.paths import MACHINE_ENV

    monkeypatch.setenv(MACHINE_ENV, "DJ-LAPTOP")
    track("neu.mp3")
    track("Eigenbau/lied.mp3")
    code, out, _ = run_cli("vorschlag", tmp_path / "music")
    assert code == 0
    assert summary(out) == {"Dateien": 6, "mit Vorschlag": 2, "ausgeschlossen": 4, "Fehler": 0}
    assert "  4 ausgeschlossen (nie bearbeitete Ordner: samples)\n" in out
    assert "Nicht einzeln aufgeführt: 4 aus dem ausgeschlossenen Ordner samples (jeden Track zeigen: --alle).\n" in out
    assert "] music/Eigenbau/lied.mp3\n" in out  # listed with its proposal
    assert all("Eigenbau/lied.mp3" in line for line in out.splitlines() if "Eigenbau" in line)

    code, out, _ = run_cli("vorschlag", "--hilfe", model=False)
    assert code == 0 and "Eigenbau" not in out
    assert "Dateien im ausgeschlossenen Ordner (samples) werden nie bearbeitet.\n" in out


@pytest.mark.parametrize(("machine", "folders", "candidates"), [
    ("STUDIOPC", "samples, Eigenbau", "1 Kandidat für vorschlag, 2 aus den ausgeschlossenen Ordnern samples, Eigenbau"),
    ("DJ-LAPTOP", "samples", "2 Kandidaten für vorschlag, 1 aus dem ausgeschlossenen Ordner samples"),
])
def test_info_names_and_counts_the_folders_of_this_computer(run_cli, monkeypatch, tmp_path, machine, folders,
                                                            candidates):
    from autocue.paths import MACHINE_ENV

    monkeypatch.setenv(MACHINE_ENV, machine)
    index = tmp_path / "index.jsonl"
    records = [{"genre_folder": name, "cues": [], "has_grid": True} for name in ("Techno", "samples", "Eigen Bau")]
    index.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    monkeypatch.setattr(cli, "INDEX_PATH", index)
    _, out, _ = run_cli("info")
    assert f"  Ausgeschlossene Ordner (nie bearbeitet): {folders}\n" in out
    assert f"3 ohne Cues mit Beatgrid ({candidates})" in out
    assert ("Eigenbau" in out) == (machine == "STUDIOPC")


def test_samples_in_the_csv(samples, run_cli, tmp_path):
    out_csv = tmp_path / "v.csv"
    code, out, _ = run_cli("vorschlag", tmp_path / "music" / "samples", "--csv", out_csv)
    assert code == 0 and "alle stehen in der CSV" in out
    with out_csv.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh, delimiter=";"))[1:]
    assert rows == [
        [str(p.resolve()), "ausgeschlossen", "", "", "", "", "", "Ordner „samples“ wird nicht bearbeitet"] for p in samples
    ]


@pytest.mark.parametrize("mode", [["--schreiben"], ["--schreiben", "--ersetzen"], ["--schreiben", "--ersetzen", "--alle"]])
def test_samples_are_never_written(samples, track, run_cli, tmp_path, mode):
    music = track("neu.mp3")
    before = state(samples)
    code, out, _ = run_cli("vorschlag", tmp_path / "music", *mode, "--sicherung", tmp_path / "b")
    assert code == 0, out
    assert state(samples) == before
    assert cues_of(music)  # the music file in the same run is written
    (record,) = backup_records(tmp_path / "b")
    assert Path(json.loads(record.read_text(encoding="utf-8"))["path"]) == music.resolve()
    assert summary(out)["ausgeschlossen"] == 4 and summary(out)["geschrieben und geprüft"] == 1

    code, out, _ = run_cli("vorschlag", tmp_path / "music" / "samples", *mode, "--sicherung", tmp_path / "nur_samples")
    assert code == 0 and state(samples) == before
    assert not (tmp_path / "nur_samples").exists() and "Rückgängig machen" not in out
    assert summary(out) == {"Dateien": 4, "mit Vorschlag": 0, "ausgeschlossen": 4, "Fehler": 0, "geschrieben und geprüft": 0}


def test_samples_do_not_use_up_the_limit(samples, track, run_cli, tmp_path):
    track("t1.mp3"), track("t2.mp3")  # sorted after music/samples/
    code, out, _ = run_cli("vorschlag", tmp_path / "music", "--limit", "1")
    assert code == 0
    assert "[5/6] music/t1.mp3" in out and "t2.mp3" not in out
    assert "--limit 1 erreicht: 5 von 6 Dateien bearbeitet." in out
    assert summary(out) == {"Dateien": 5, "mit Vorschlag": 1, "ausgeschlossen": 4, "Fehler": 0}


@windows_only
def test_locked_file_in_samples_is_excluded_not_an_error(samples, run_cli, tmp_path):
    """A samples file another program holds open gets the same status as the other samples (exit 0)."""
    locked = samples[0]
    before = state(samples)
    with windows_lock(locked, share=0):
        code, out, _ = run_cli("vorschlag", tmp_path / "music" / "samples", "--alle")
    assert code == 0 and state(samples) == before
    assert f"[1/4] samples/{locked.name}  –  {EXCLUDED_TEXT}\n" in out and cli.LOCKED_TEXT not in out
    assert summary(out) == {"Dateien": 4, "mit Vorschlag": 0, "ausgeschlossen": 4, "Fehler": 0}


def test_info_does_not_count_samples_as_candidates(run_cli, monkeypatch, tmp_path):
    """Regression: info counted tracks with grid and without cues in samples as candidates for vorschlag."""
    index = tmp_path / "index.jsonl"
    records = [
        {"genre_folder": "Techno", "cues": [], "has_grid": True},
        {"genre_folder": "samples", "cues": [], "has_grid": True},
        {"genre_folder": "samples", "cues": [], "has_grid": True},
        {"genre_folder": "samples", "cues": [{"slot": 0}], "has_grid": False},
        {"genre_folder": None, "cues": [], "has_grid": True},
    ]
    index.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    monkeypatch.setattr(cli, "INDEX_PATH", index)
    _, out, _ = run_cli("info")
    assert (
        "    5 Tracks: 0 mit Cues und Beatgrid, 1 mit Cues ohne Beatgrid, 4 ohne Cues mit Beatgrid "
        "(2 Kandidaten für vorschlag, 2 aus den ausgeschlossenen Ordnern samples, Eigenbau), 0 ohne Cues und ohne Beatgrid\n" in out
    )
    index.write_text("".join(json.dumps(r) + "\n" for r in records[:2]), encoding="utf-8")
    _, out, _ = run_cli("info")
    assert "2 ohne Cues mit Beatgrid (1 Kandidat für vorschlag, 1 aus den ausgeschlossenen Ordnern samples, Eigenbau)" in out


def test_vorschlag_help_names_the_excluded_files(run_cli):
    code, out, _ = run_cli("vorschlag", "--hilfe", model=False)
    assert code == 0
    assert "Dateien in den ausgeschlossenen Ordnern (samples, Eigenbau) werden nie bearbeitet.\n" in out
    assert "Tracks mit Cues und ausgeschlossene\nDateien stehen nur in der Zusammenfassung (jeden Track zeigen: --alle)." in out

