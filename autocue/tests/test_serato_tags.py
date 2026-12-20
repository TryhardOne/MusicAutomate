import base64
import random
import struct
from collections import Counter

import pytest

from autocue.serato_tags import (
    BEATGRID,
    DEFAULT_CUE_COLORS,
    MARKERS2,
    MARKERS_V1,
    SERATO_LAYOUT,
    BeatGrid,
    CueEntry,
    Markers2Layout,
    MarkersV1,
    RawEntry,
    SeratoTagError,
    V1Entry,
    V1_CUE_SLOTS,
    V1_LOOP_SLOTS,
    markers2_layout,
    parse_beatgrid,
    parse_markers2,
    parse_markers_v1,
    serialize_beatgrid,
    serialize_markers2,
    serialize_markers_v1,
)

COLOR = RawEntry("COLOR", b"\x00\xff\xff\xff")
BPMLOCK = RawEntry("BPMLOCK", b"\x00")

# Real frame text (Bounce/Clean Bandit - Solo): 105 base64 characters, i.e. len % 4 == 1.
GOLDEN_TEXT = (
    b"AQFDT0xPUgAAAAAEAP///0NVRQAAAAANAAAAAJRcAMwAAAAAAENVRQAAAAAUAAEAAfPsAMyI\n"
    b"AAAAbGFzdCAzMgBCUE1MT0NLAAAAAAEAA"
)
GOLDEN_RAW = (b"\x01\x01" + GOLDEN_TEXT).ljust(470, b"\x00")
GOLDEN_ENTRIES = [
    COLOR,
    CueEntry(0, 37980, (0xCC, 0x00, 0x00), ""),
    CueEntry(1, 127980, (0xCC, 0x88, 0x00), "last 32"),
    BPMLOCK,
]


def flat_text(raw: bytes) -> bytes:
    return raw[2:].partition(b"\x00")[0].replace(b"\n", b"")


def cue_entries(names: list[str]) -> list:
    cues = [CueEntry(i, 1000 * (i + 1), DEFAULT_CUE_COLORS[i], name) for i, name in enumerate(names)]
    return [COLOR, *cues, BPMLOCK]


# ----------------------------------------------------------------------------- BeatGrid


def test_beatgrid_single_marker_round_trip():
    raw = b"\x01\x00" + struct.pack(">I", 1) + struct.pack(">ff", 0.0441, 150.0) + b"\x30"
    grid = parse_beatgrid(raw)
    assert grid.positions_s == (struct.unpack(">f", struct.pack(">f", 0.0441))[0],)
    assert grid.beats_to_next == ()
    assert grid.bpm == 150.0
    assert grid.footer == 0x30
    assert serialize_beatgrid(grid) == raw


def test_beatgrid_without_footer_round_trip():
    raw = b"\x01\x00" + struct.pack(">I", 1) + struct.pack(">ff", 0.25, 128.0)
    grid = parse_beatgrid(raw)
    assert grid.footer is None
    assert serialize_beatgrid(grid) == raw


def test_beatgrid_multi_marker_round_trip():
    raw = (
        b"\x01\x00"
        + struct.pack(">I", 3)
        + struct.pack(">fI", 0.5, 16)
        + struct.pack(">fI", 10.5, 32)
        + struct.pack(">ff", 20.0, 140.0)
        + b"\x00"
    )
    grid = parse_beatgrid(raw)
    assert grid.positions_s == (0.5, 10.5, 20.0)
    assert grid.beats_to_next == (16, 32)
    assert grid.bpm == 140.0
    assert serialize_beatgrid(grid) == raw


def test_beatgrid_without_markers():
    raw = b"\x01\x00\x00\x00\x00\x00\x07"
    grid = parse_beatgrid(raw)
    assert grid == BeatGrid((), (), None, 7)
    assert serialize_beatgrid(grid) == raw


@pytest.mark.parametrize(
    "raw",
    [b"", b"\x02\x00\x00\x00\x00\x00", b"\x01\x00\x00\x00\x00\x02" + b"\x00" * 8, b"\x01\x00\x00\x00\x00\x00\x00\x00"],
)
def test_beatgrid_malformed(raw):
    with pytest.raises(SeratoTagError):
        parse_beatgrid(raw)


def test_beatgrid_validates_marker_fields():
    with pytest.raises(SeratoTagError):
        BeatGrid((1.0, 2.0), (), 120.0)
    with pytest.raises(SeratoTagError):
        BeatGrid((1.0,), (), None)


# ----------------------------------------------------------------------------- Markers2


def test_markers2_golden_frame_with_a_padding_quirk():
    assert len(flat_text(GOLDEN_RAW)) % 4 == 1
    with pytest.raises(ValueError):
        base64.b64decode(flat_text(GOLDEN_RAW) + b"===")  # the naive decoder fails here
    assert parse_markers2(GOLDEN_RAW) == GOLDEN_ENTRIES
    assert markers2_layout(GOLDEN_RAW) == SERATO_LAYOUT
    assert serialize_markers2(GOLDEN_ENTRIES) == GOLDEN_RAW


@pytest.mark.parametrize("names", [[""], ["", "last 32"], ["", "", "last 16"], ["a", "bb", "ccc", "dddd"], []])
def test_markers2_serato_encoding_length_rule(names):
    entries = cue_entries(names)
    raw = serialize_markers2(entries)
    data_len = 2 + sum(len(_entry_bytes(e)) for e in entries) + 1
    flat = flat_text(raw)
    assert len(flat) == data_len * 4 // 3
    assert len(flat) % 4 != 3
    assert b"=" not in flat
    assert len(raw) == 470
    assert parse_markers2(raw) == entries
    assert markers2_layout(raw) == SERATO_LAYOUT


def _entry_bytes(entry) -> bytes:
    """Encoded size reference built independently of the codec."""
    if isinstance(entry, CueEntry):
        payload = bytes(13 + len(entry.name.encode()))
        return b"CUE\x00" + struct.pack(">I", len(payload)) + payload
    return entry.type.encode() + b"\x00" + struct.pack(">I", len(entry.payload)) + entry.payload


def test_markers2_line_feed_after_every_72_characters():
    entries = cue_entries(["last 32", "last 24", "last 16", "", "", ""])
    text = serialize_markers2(entries)[2:].partition(b"\x00")[0]
    flat = text.replace(b"\n", b"")
    assert len(flat) % 72 != 0
    assert text == b"\n".join(flat[i : i + 72] for i in range(0, len(flat), 72))


def test_markers2_full_last_line_gets_newline():
    # 2 + 14 (COLOR) + 24 (CUE "xxx") + 13 (BPMLOCK) + 1 = 54 bytes -> exactly 72 characters.
    entries = cue_entries(["xxx"])
    text = serialize_markers2(entries)[2:].partition(b"\x00")[0]
    assert text == flat_text(serialize_markers2(entries)) + b"\n"
    assert len(text) == 73
    no_newline = Markers2Layout(final_newline=False)
    raw = serialize_markers2(entries, no_newline)
    assert len(raw[2:].partition(b"\x00")[0]) == 72
    assert markers2_layout(raw) == no_newline


@pytest.mark.parametrize(
    ("layout", "names"),
    [
        (Markers2Layout(end_marker=False), ["", "last 32", ""]),  # 99 bytes, the 513 library files
        (Markers2Layout(end_marker=False, padded_b64=True), ["", "", ""]),  # 92 bytes, "=" padded
        (Markers2Layout(end_marker=False, padded_b64=True, min_size=216), ["", "", ""]),
        (Markers2Layout(padded_b64=True), ["x"]),  # 52 bytes with end marker, "==" padded
    ],
)
def test_markers2_other_writer_layouts_round_trip(layout, names):
    entries = cue_entries(names)
    raw = serialize_markers2(entries, layout)
    assert len(raw) == layout.min_size
    assert parse_markers2(raw) == entries
    assert markers2_layout(raw) == layout
    assert serialize_markers2(parse_markers2(raw), markers2_layout(raw)) == raw


def test_markers2_refuses_lossy_layout():
    # Without end marker and padding, a list of 3k+2 bytes would lose its last byte.
    entries = cue_entries(["", "", ""])
    assert (2 + sum(len(_entry_bytes(e)) for e in entries)) % 3 == 2
    with pytest.raises(SeratoTagError):
        serialize_markers2(entries, Markers2Layout(end_marker=False))


def test_markers2_cue_fields_round_trip():
    cue = CueEntry(7, 0xFFFFFFFF, (1, 2, 3), "Übergang möglich")
    assert parse_markers2(serialize_markers2([cue])) == [cue]


def _frame_of(data: bytes) -> bytes:
    """A Markers2 frame holding exactly this decoded data (standard base64, zero padded)."""
    return (b"\x01\x01" + base64.b64encode(data)).ljust(470, b"\x00")


def _raw_entry(entry_type: bytes, payload: bytes) -> bytes:
    return entry_type + b"\x00" + struct.pack(">I", len(payload)) + payload


_CUE_HEAD = b"\x00\x00" + struct.pack(">I", 1000) + b"\x00\xcc\x00\x00\x00\x00"


@pytest.mark.parametrize(
    "raw",
    [
        b"\x01\x00AQE",
        b"\x01\x01!!!!",
        b"\x01\x01" + base64.b64encode(b"\x02\x02\x00"),
        _frame_of(b"\x01\x01" + _raw_entry(b"TYP\xc4", b"\x00") + b"\x00"),  # entry type not ASCII
        _frame_of(b"\x01\x01" + _raw_entry(b"CUE", _CUE_HEAD + b"\xff\xfe\x00") + b"\x00"),  # name not UTF-8
        _frame_of(b"\x01\x01" + _raw_entry(b"COLOR", b"\x00\xff\xff\xff") + b"\x00" + _raw_entry(b"LOOP", b"\x00")),
        serialize_markers2(GOLDEN_ENTRIES)[:300] + b"GARBAGE-AFTER-NUL" + bytes(153),
    ],
    ids=["header", "base64", "truncated", "type-not-ascii", "name-not-utf8", "data-after-end", "bytes-after-nul"],
)
def test_markers2_malformed(raw):
    with pytest.raises(SeratoTagError):
        parse_markers2(raw)
    with pytest.raises(SeratoTagError):
        markers2_layout(raw)


# ----------------------------------------------------------------------------- Markers_ (v1)


def make_v1(cues: list[int | None]) -> MarkersV1:
    empty_cue = V1Entry(None, None, (0, 0, 0), 0)
    slots = [
        V1Entry(pos, None, DEFAULT_CUE_COLORS[i], 1) if pos is not None else empty_cue for i, pos in enumerate(cues)
    ]
    loops = [V1Entry(None, None, (0, 0, 0), 3)] * V1_LOOP_SLOTS
    loops[0] = V1Entry(4000, 8000, (0x27, 0xAA, 0xE1), 3, locked=True)
    return MarkersV1(tuple(slots + loops), (0xFF, 0xFF, 0xFF))


def test_markers_v1_round_trip():
    markers = make_v1([123456, None, 0, 2_000_000, None])
    raw = serialize_markers_v1(markers)
    assert len(raw) == 318
    assert raw[:6] == b"\x02\x05\x00\x00\x00\x0e"
    assert raw[6:11] == bytes([0x00, 0, 7, 68, 64])  # 123456 ms in 7-bit packing
    assert parse_markers_v1(raw) == markers
    assert len(markers.entries) == V1_CUE_SLOTS + V1_LOOP_SLOTS


def test_markers_v1_colour_packing():
    raw = serialize_markers_v1(make_v1([1000, None, None, None, None]))
    assert raw[6 + 16 : 6 + 20] == bytes([0x06, 0x30, 0x00, 0x00])  # cc0000
    assert raw[-4:] == bytes([0x07, 0x7F, 0x7F, 0x7F])  # ffffff


@pytest.mark.parametrize("offset", [7, 6 + 16, 318 - 2])
def test_markers_v1_high_bit_rejected(offset):
    raw = bytearray(serialize_markers_v1(make_v1([1000, None, None, None, None])))
    raw[offset] |= 0x80
    with pytest.raises(SeratoTagError):
        parse_markers_v1(bytes(raw))


def test_markers_v1_size_checked():
    with pytest.raises(SeratoTagError):
        parse_markers_v1(serialize_markers_v1(make_v1([1, 2, 3, 4, 5]))[:-1])


# ----------------------------------------------------------------------------- real library


@pytest.mark.library
def test_frame_counts(library_geobs, library_snapshot, library_reference):
    ref = library_reference["library"]
    counts = Counter(name for frames in library_geobs.values() for name in frames)
    assert len(library_geobs) == ref["files"]
    assert counts[BEATGRID] == ref["beatgrid_frames"]
    assert counts[MARKERS2] == ref["markers2"]
    assert counts[MARKERS_V1] == ref["markers_v1"]


CODECS = {
    BEATGRID: lambda raw: serialize_beatgrid(parse_beatgrid(raw)),
    MARKERS2: lambda raw: serialize_markers2(parse_markers2(raw), markers2_layout(raw)),
    MARKERS_V1: lambda raw: serialize_markers_v1(parse_markers_v1(raw)),
}


PARSERS = {BEATGRID: parse_beatgrid, MARKERS2: parse_markers2, MARKERS_V1: parse_markers_v1}
# Allowed per frame type in the reference library: every BeatGrid and Markers2 frame byte-identical;
# one Markers_ frame holds garbage bytes under an "unset" start flag (it re-parses identically).
MAX_NOT_IDENTICAL = {BEATGRID: 0, MARKERS2: 0, MARKERS_V1: 1}


@pytest.mark.library
@pytest.mark.parametrize("frame", list(CODECS))
def test_parse_serialize_is_byte_identical_for_whole_library(library_geobs, frame):
    frames = {rel: geobs[frame] for rel, geobs in library_geobs.items() if frame in geobs}
    different = {rel: raw for rel, raw in frames.items() if CODECS[frame](raw) != raw}
    assert frames
    assert len(different) <= MAX_NOT_IDENTICAL[frame], f"{len(different)}/{len(frames)}: {list(different)[:5]}"
    parse = PARSERS[frame]
    for rel, raw in different.items():
        assert parse(CODECS[frame](raw)) == parse(raw), rel


@pytest.mark.library
def test_serato_layout_reencode_is_lossless_for_whole_library(library_geobs):
    """Re-encoding library content with Serato's own layout (what a writer does) keeps every entry."""
    for rel, geobs in library_geobs.items():
        if MARKERS2 in geobs:
            entries = parse_markers2(geobs[MARKERS2])
            assert parse_markers2(serialize_markers2(entries)) == entries, rel


@pytest.mark.library
def test_markers2_entry_types(library_geobs, library_snapshot, library_reference):
    types = Counter()
    for geobs in library_geobs.values():
        if MARKERS2 in geobs:
            types.update("CUE" if isinstance(e, CueEntry) else e.type for e in parse_markers2(geobs[MARKERS2]))
    assert types == library_reference["library"]["markers2_entry_types"]


@pytest.mark.library
def test_default_cue_colors_match_library(library_geobs):
    per_slot: dict[int, Counter] = {}
    for geobs in library_geobs.values():
        for e in parse_markers2(geobs[MARKERS2]) if MARKERS2 in geobs else []:
            if isinstance(e, CueEntry):
                per_slot.setdefault(e.index, Counter())[e.color] += 1
    assert tuple(per_slot[slot].most_common(1)[0][0] for slot in range(8)) == DEFAULT_CUE_COLORS


@pytest.mark.library
def test_cross_check_against_serato_tools(library_root, library_geobs):
    """serato_tools is a test oracle only: cues and grids must agree on >= 200 files."""
    track_cues_v2 = pytest.importorskip("serato_tools.track_cues_v2")
    track_beatgrid = pytest.importorskip("serato_tools.track_beatgrid")
    multi_marker = [
        rel for rel, g in library_geobs.items() if BEATGRID in g and len(parse_beatgrid(g[BEATGRID]).positions_s) > 1
    ]
    odd_layout = [
        rel for rel, g in library_geobs.items() if MARKERS2 in g and markers2_layout(g[MARKERS2]) != SERATO_LAYOUT
    ]
    sample = sorted(set(random.Random(20261115).sample(sorted(library_geobs), 300) + multi_marker + odd_layout[::10]))
    assert len(sample) >= 200
    for rel in sample:
        path = str(library_root / rel)
        geobs = library_geobs[rel]
        ours_cues = [e for e in parse_markers2(geobs[MARKERS2]) if isinstance(e, CueEntry)] if MARKERS2 in geobs else []
        theirs = track_cues_v2.TrackCuesV2(path).entries
        theirs_cues = [e for e in theirs if isinstance(e, track_cues_v2.TrackCuesV2.CueEntry)]
        assert [(c.index, c.position_ms, bytes(c.color), c.name) for c in ours_cues] == [
            (c.index, c.position, c.color, c.name) for c in theirs_cues
        ], rel
        if BEATGRID not in geobs:
            continue
        ours_grid = parse_beatgrid(geobs[BEATGRID])
        their_entries = track_beatgrid.TrackBeatgrid(path).entries
        if their_entries is None:
            assert ours_grid.positions_s == (), rel
            continue
        *markers, footer = their_entries
        assert ours_grid.positions_s == tuple(m.position_s for m in markers), rel
        assert ours_grid.beats_to_next == tuple(m.beats_till_next_marker for m in markers[:-1]), rel
        assert ours_grid.bpm == markers[-1].bpm, rel
        assert (ours_grid.footer or 0) == footer.unknown, rel
