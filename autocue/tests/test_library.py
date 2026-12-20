import struct

import pytest
from mutagen.id3 import GEOB, ID3, TBPM, TCON

from autocue.grid import Grid
from autocue.library import cue_class, genre_cluster, load_index, scan_library, summarize, track_id
from autocue.serato_tags import (
    BEATGRID,
    MARKERS2,
    BeatGrid,
    CueEntry,
    RawEntry,
    serialize_beatgrid,
    serialize_markers2,
)


@pytest.mark.parametrize(
    ("name", "cls"),
    [
        ("last 32", "last32"),
        ("last  32", "last32"),
        ("lat 32", "last32"),
        ("LAST 32!", "last32"),
        ("last 32 ", "last32"),
        ("last 32 (recom: earlier)", "last32"),
        ("220 bpm / last 32", "last32"),
        ("last 32 OFFGRID", "last32"),
        ("last24", "last24"),
        ("last 24#", "last24"),
        ("last 24..", "last24"),
        ("last  16", "last16"),
        ("LAST 16", "last16"),
        ("", "none"),
        ("24", "none"),
        ("32+24", "none"),
        ("30! LAST 30!", "none"),
        ("16th beat! not 17th!", "none"),
        ("last 320", "none"),
        ("blast 32", "none"),
        ("far start", "none"),
    ],
)
def test_cue_class(name, cls):
    assert cue_class(name) == cls


@pytest.mark.parametrize(
    ("folder", "cluster"),
    [("Hardstyle", "hardcore"), ("Hard Techno", "techno"), ("Bass House", "house"), ("Trance", "dance"),
     ("Psy Trance", "other"), ("samples", "other"), ("", "other")],
)
def test_genre_cluster(folder, cluster):
    assert genre_cluster(folder) == cluster


def test_track_id_is_short_and_stable():
    assert track_id("Hardstyle/A - B.mp3") == track_id("Hardstyle/A - B.mp3")
    assert track_id("Hardstyle/A - B.mp3") != track_id("Hardstyle/A - C.mp3")
    assert len(track_id("x")) == 12
    int(track_id("x"), 16)


def tag_copy(path, *, grid: BeatGrid | None = None, cues: list[CueEntry] | None = None) -> None:
    """Write test tags onto a temporary copy (never a library file)."""
    tags = ID3()
    tags.add(TCON(encoding=3, text=["Hardstyle"]))
    tags.add(TBPM(encoding=3, text=["150"]))
    if grid is not None:
        tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=BEATGRID, data=serialize_beatgrid(grid)))
    if cues is not None:
        entries = [RawEntry("COLOR", b"\x00\xff\xff\xff"), *cues, RawEntry("BPMLOCK", b"\x00")]
        tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=MARKERS2, data=serialize_markers2(entries)))
    tags.save(str(path))


def test_scan_synthetic_library(mp3_copy, tmp_path):
    first_beat = struct.unpack(">f", struct.pack(">f", 0.1))[0]  # float32 as Serato stores it
    cues = [
        CueEntry(0, 1700, (0xCC, 0, 0)),  # bar 1 exactly (0.1 s + 4 beats of 0.4 s)
        CueEntry(1, 2104, (0xCC, 0x88, 0), "skip"),  # beat 5 + 4 ms: on a beat, not a downbeat
        CueEntry(2, 250, (0, 0, 0xCC), "LAST 32!"),  # beat 0.375: off the grid
    ]
    tag_copy(mp3_copy("Hardstyle/Artist - Track.mp3"), grid=BeatGrid((0.1,), (), 150.0, 0), cues=cues)
    mp3_copy("loose.mp3")
    tag_copy(mp3_copy("Techno/No Grid.mp3"), cues=cues[:1])
    out = tmp_path / "out" / "index.jsonl"

    records = scan_library(tmp_path, out)

    assert [r.rel_path for r in records] == ["Hardstyle/Artist - Track.mp3", "loose.mp3", "Techno/No Grid.mp3"]
    track, loose, no_grid = records
    assert track.id == track_id("Hardstyle/Artist - Track.mp3")
    assert (track.genre_folder, track.genre_cluster) == ("Hardstyle", "hardcore")
    assert (track.tcon, track.bpm_tag) == ("Hardstyle", 150.0)
    assert track.duration_s == pytest.approx(3.0, abs=0.1)
    assert (track.has_markers2, track.has_markers_v1, track.has_grid, track.usable) == (True, False, True, True)
    assert track.grid.positions_s == [first_beat] and track.grid.bpm == 150.0
    assert track.beat_grid() == Grid((first_beat,), (), 150.0)
    on_bar, on_beat, off_grid = track.cues
    assert (on_bar.slot, on_bar.pos_ms, on_bar.color, on_bar.cls) == (0, 1700, "cc0000", "none")
    assert (on_bar.beat, on_bar.bar, on_bar.on_bar) == (pytest.approx(4.0, abs=1e-5), 1, True)
    assert on_bar.delta_ms == pytest.approx(0.0, abs=0.01)
    assert (on_beat.bar, on_beat.on_bar, on_beat.name) == (1, False, "skip")
    assert on_beat.delta_ms == pytest.approx(404.0, abs=0.01)
    assert (off_grid.bar, off_grid.on_bar, off_grid.cls) == (0, False, "last32")
    assert off_grid.beat == pytest.approx(0.375, abs=1e-5)

    assert (loose.genre_folder, loose.genre_cluster, loose.tcon) == ("", "other", None)
    assert (loose.has_markers2, loose.has_grid, loose.usable, loose.cues, loose.grid) == (False, False, False, [], None)
    assert loose.error is None

    assert (no_grid.has_grid, no_grid.usable, no_grid.grid) == (False, False, None)
    assert (no_grid.cues[0].beat, no_grid.cues[0].bar, no_grid.cues[0].on_bar) == (None, None, False)
    assert no_grid.beat_grid() is None

    assert load_index(out) == records
    stats = summarize(records)
    assert (stats["files"], stats["files_with_cues"], stats["cues"], stats["usable"]) == (3, 2, 4, 1)
    assert (stats["on_bar"], stats["on_beat_not_downbeat"], stats["off_beat"]) == (1, 1, 1)


def test_scan_records_parse_errors(mp3_copy, tmp_path):
    path = mp3_copy("House/Broken.mp3")
    tags = ID3()
    tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=BEATGRID, data=b"\x01\x00\x00"))
    tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=MARKERS2, data=b"\x01\x01!!!!"))
    tags.save(str(path))
    (record,) = scan_library(tmp_path, out_path=None)
    assert record.error.startswith("grid: ") and "markers2: " in record.error
    assert (record.has_grid, record.usable, record.cues) == (False, False, [])


def _int_keys(counts: dict) -> dict:
    """{"3": 41} of the reference file as {3: 41}, the form summarize() gives."""
    return {int(key): value for key, value in counts.items()}


@pytest.mark.library
def test_reference_numbers(library_records, library_snapshot, library_reference):
    """Independent scan against the reference numbers of the local reference library (file
    besitzer.lokal.referenz.json); skipped once the library has changed (new tracks, new cues)."""
    ref = library_reference["library"]
    stats = summarize(library_records)
    assert stats["files"] == ref["files"]
    assert stats["errors"] == ref["errors"]
    assert stats["markers2"] == ref["markers2"]
    assert stats["markers_v1"] == ref["markers_v1"]
    assert stats["beatgrid_frames"] == ref["beatgrid_frames"]
    assert stats["grid_marker_counts"] == _int_keys(ref["grid_marker_counts"])
    assert stats["files_with_cues"] == ref["files_with_cues"]
    assert stats["cues"] == ref["cues"]
    assert stats["cues_per_file"] == _int_keys(ref["cues_per_file"])
    assert round(100 * stats["single_grid_within_5ms"] / stats["single_grid_cues"], 1) == ref["single_grid_within_5ms_pct"]
    assert round(100 * stats["single_grid_within_15ms"] / stats["single_grid_cues"], 1) == ref["single_grid_within_15ms_pct"]
    names = dict(stats["cue_names_top"])
    assert {name: names[name] for name in ref["cue_names"]} == ref["cue_names"]


@pytest.mark.library
def test_library_records_are_consistent(library_records):
    assert len({r.id for r in library_records}) == len(library_records)
    for record in library_records:
        assert record.usable == (record.has_grid and bool(record.cues))
        slots = [c.slot for c in record.cues]
        assert slots == sorted(slots) and len(set(slots)) == len(slots) and all(0 <= s <= 7 for s in slots)
        for cue in record.cues:
            assert (cue.beat is None) == (not record.has_grid)
            if cue.on_bar:
                assert abs(cue.beat - 4 * cue.bar) <= 0.125
