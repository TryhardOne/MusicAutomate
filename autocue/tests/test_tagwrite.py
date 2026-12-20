"""Tests of autocue.tagwrite. Every write goes to copies under pytest's tmp_path.

Library tests read the real library only (plan_* never writes) and copy files before writing.
A small ID3 walker below is written independently of tagwrite's, to check its results.
"""

import base64
import ctypes
import errno
import hashlib
import json
import os
import random
import shutil
import stat
import struct
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from mutagen.id3 import COMM, GEOB, ID3, TIT2, TPE1
from mutagen.mp3 import MP3

from autocue import tagwrite
from autocue.grid import Grid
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
    V1Entry,
    V1_CUE_SLOTS,
    V1_LOOP_SLOTS,
    markers2_layout,
    parse_beatgrid,
    parse_markers2,
    parse_markers_v1,
    read_geobs,
    serialize_beatgrid,
    serialize_markers2,
    serialize_markers_v1,
)
from autocue.tagwrite import (
    MARKER_FRAMES,
    AlreadyRestoredError,
    ExistingCuesError,
    RestoreConflictError,
    RollbackError,
    StalePlanError,
    TagWriteError,
    VerificationError,
    apply_write,
    assign_slots,
    plan_cue_entries,
    plan_write,
    restore,
)

GRID_RAW = serialize_beatgrid(BeatGrid((0.05,), (), 150.0, 0))
PINK = RawEntry("COLOR", b"\x00\xff\x99\xff")
LOOP = RawEntry("LOOP", bytes.fromhex("0001000005dc00000bb8ffffffff0027aae1000100") + "Schleife".encode() + b"\x00")
FLIP = RawEntry("FLIP", b"\x00\x01opaque")
UNKNOWN = RawEntry("XTRA", b"\x01\x02\x03")
LONG_NAMES = [
    f"Übergang {i}: Vocal rein ♫ – Kick & Bass ab hier, nicht früher mixen 😀 ({'äöüß' * (i % 3)})"
    for i in range(8)
]


# ----------------------------------------------------------------------------- independent helpers


@dataclass(frozen=True)
class RawTag:
    version: int
    size: int
    frames: list[bytes]

    @property
    def end(self) -> int:
        return 10 + self.size


def raw_tag(data: bytes) -> RawTag:
    """Minimal ID3v2.3/2.4 walker used to check tagwrite's output independently."""
    assert data[:3] == b"ID3"
    size = sum((b & 0x7F) << (7 * (3 - i)) for i, b in enumerate(data[6:10]))
    frames, pos = [], 10
    while pos + 10 <= 10 + size and data[pos]:
        field = data[pos + 4 : pos + 8]
        length = sum(b << (7 * (3 - i)) for i, b in enumerate(field)) if data[3] == 4 else struct.unpack(">I", field)[0]
        frames.append(data[pos : pos + 10 + length])
        pos += 10 + length
    return RawTag(data[3], size, frames)


def geob_desc(frame: bytes) -> str | None:
    if frame[:4] != b"GEOB":
        return None
    return frame[11:].split(b"\x00", 3)[2].decode("latin-1")


def other_frames(data: bytes) -> list[bytes]:
    return [f for f in raw_tag(data).frames if geob_desc(f) not in MARKER_FRAMES]


def marker_frames(data: bytes) -> list[bytes]:
    return [f for f in raw_tag(data).frames if geob_desc(f) in MARKER_FRAMES]


def after_tag_digest(data: bytes) -> str:
    """Hash of everything behind the ID3v2 tag: MPEG stream, APE tag and ID3v1."""
    return hashlib.sha256(data[raw_tag(data).end :]).hexdigest()


def strip_marker_frames(path: Path) -> None:
    """Remove both marker frames from a copy by plain byte surgery (tag size kept)."""
    data = path.read_bytes()
    tag = raw_tag(data)
    body = b"".join(f for f in tag.frames if geob_desc(f) not in MARKER_FRAMES).ljust(tag.size, b"\x00")
    path.write_bytes(data[:10] + body + data[tag.end :])


def cues_in(raw: bytes) -> tuple[CueEntry, ...]:
    return tuple(e for e in parse_markers2(raw) if isinstance(e, CueEntry))


def leftovers(directory: Path) -> list[Path]:
    return sorted(directory.rglob("*.autocue-tmp"))


def records(backup_dir: Path) -> list[Path]:
    return sorted(backup_dir.glob("*.json")) if backup_dir.exists() else []


@contextmanager
def exclusive_handle(path: Path) -> Iterator[None]:
    """Open path with share mode 0, like a program that locks the file completely."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
        wintypes.HANDLE,
    )
    generic_read, no_sharing, open_existing, normal = 0x80000000, 0, 3, 0x80
    handle = kernel32.CreateFileW(str(path), generic_read, no_sharing, None, open_existing, normal, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing semantics")


# ----------------------------------------------------------------------------- synthetic files


@pytest.fixture
def tagged_mp3(silent_mp3: Path, tmp_path: Path) -> Callable[..., Path]:
    """Factory: copy of the silent MP3 with a Serato-like ID3 tag, written by mutagen."""

    def make(
        name: str = "track.mp3",
        *,
        version: int = 3,
        markers2: bytes | None = None,
        markers_v1: bytes | None = None,
        beatgrid: bool = True,
        id3v1: bool = False,
        padding: int = 1024,
        extra: tuple = (),
    ) -> Path:
        path = tmp_path / "music" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(silent_mp3, path)
        tags = ID3()
        tags.add(TIT2(encoding=3, text="Prüfstück"))
        tags.add(TPE1(encoding=3, text="autocue"))
        tags.add(COMM(encoding=3, lang="deu", desc="", text="Kommentar bleibt"))
        frames = {BEATGRID: GRID_RAW if beatgrid else None, MARKERS_V1: markers_v1, MARKERS2: markers2}
        for desc, data in frames.items():
            if data is not None:
                tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=desc, data=data))
        for frame in extra:
            tags.add(frame)
        tags.save(path, v1=2 if id3v1 else 0, v2_version=version, padding=lambda info: padding)
        return path

    return make


def serato_frames(cues: list[CueEntry], *extra: RawEntry, color: RawEntry = RawEntry("COLOR", b"\x00\xff\xff\xff")):
    """Markers2 and Markers_ bytes as Serato writes them for cues (extra entries after the cues)."""
    entries = [color, *cues, *extra, RawEntry("BPMLOCK", b"\x00")]
    return serialize_markers2(entries), serialize_markers_v1(tagwrite._v1_from_markers2(entries))


def check_written(path: Path, plan: tagwrite.WritePlan, before: bytes) -> None:
    """Common post-write checks: other frames, audio, version and the cues by codec and oracle."""
    after = path.read_bytes()
    assert after[:5] == before[:5], "ID3 version changed"
    assert other_frames(after) == other_frames(before)
    assert after_tag_digest(after) == after_tag_digest(before)
    assert (after[-128:-125] == b"TAG") == (before[-128:-125] == b"TAG")
    geobs = read_geobs(path)
    assert geobs[MARKERS2] == plan.new_markers2
    assert geobs[MARKERS_V1] == plan.new_markers_v1
    assert cues_in(geobs[MARKERS2]) == plan.cues
    assert parse_markers_v1(geobs[MARKERS_V1]).entries[:V1_CUE_SLOTS] == tagwrite._v1_cue_slots(plan.cues)
    check_oracle(path, plan.cues)


def check_oracle(path: Path, cues: tuple[CueEntry, ...]) -> None:
    """serato_tools (test oracle only) must read the same cues from the file."""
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
        assert entry.color == (bytes(cue.color) if cue else b"\x00\x00\x00")
        assert int(entry.type) == (1 if cue else 0)


# ----------------------------------------------------------------------------- slots and validation


def test_assign_slots_uses_time_order_and_slot_default_colors():
    cues = assign_slots([(1000, ""), (5000, "last 32"), (9000, "last 16")])
    assert cues == (
        CueEntry(0, 1000, DEFAULT_CUE_COLORS[0], ""),
        CueEntry(1, 5000, DEFAULT_CUE_COLORS[1], "last 32"),
        CueEntry(2, 9000, DEFAULT_CUE_COLORS[2], "last 16"),
    )


@pytest.mark.parametrize(
    "cues",
    [[(2000, ""), (1000, "")], [(1000, ""), (1000, "")], [(i * 1000, "") for i in range(9)], [(1000.5, "")]],
    ids=["unsortiert", "doppelt", "neun", "float"],
)
def test_assign_slots_rejects_bad_input(cues):
    with pytest.raises((ValueError, TypeError)):
        assign_slots(cues)


@pytest.mark.parametrize(
    "cues",
    [
        [],
        [CueEntry(0, 1000, (0, 0, 0)), CueEntry(0, 2000, (0, 0, 0))],
        [CueEntry(8, 1000, (0, 0, 0))],
        [CueEntry(0, 1 << 28, (0, 0, 0))],
        [CueEntry(0, 1 << 24, (0, 0, 0))],
        [CueEntry(0, 10_000, (0, 0, 0))],  # the synthetic MP3 is 3 s long
        [CueEntry(0, -1, (0, 0, 0))],
        [CueEntry(0, 1000, (0, 0, 0), "a\x00b")],
        [CueEntry(0, 1000, (0, 256, 0))],
    ],
    ids=["leer", "slot-doppelt", "slot-8", "zu-spaet", "ueber-24-bit", "hinter-dem-ende", "negativ", "nullzeichen", "farbe"],
)
def test_plan_cue_entries_rejects_bad_cues(tagged_mp3, cues):
    with pytest.raises(ValueError):
        plan_cue_entries(tagged_mp3(), cues)


def test_last_millisecond_before_the_end_is_accepted(tagged_mp3):
    path = tagged_mp3()
    end_ms = MP3(path).info.length * 1000
    assert plan_write(path, [(int(end_ms) - 1, "")]).cues[0].position_ms == int(end_ms) - 1


def _markers2_frame(entry_type: bytes, name: bytes) -> bytes:
    """A Markers2 frame with COLOR, one CUE named name and an entry of entry_type, built by hand."""

    def entry(kind: bytes, payload: bytes) -> bytes:
        return kind + b"\x00" + struct.pack(">I", len(payload)) + payload

    cue = b"\x00\x00" + struct.pack(">I", 400) + b"\x00\xcc\x00\x00\x00\x00" + name + b"\x00"
    decoded = b"\x01\x01" + entry(b"COLOR", b"\x00\xff\xff\xff") + entry(b"CUE", cue) + entry(entry_type, b"\x00")
    return (b"\x01\x01" + base64.b64encode(decoded + b"\x00")).ljust(470, b"\x00")


@pytest.mark.parametrize(
    ("entry_type", "name"), [(b"BPMLOCK", b"last 3\xff\xfe"), (b"BPMLOC\xc4", b"last 32")], ids=["name", "typ"]
)
def test_undecodable_markers2_is_a_tag_write_error(tagged_mp3, entry_type, name):
    path = tagged_mp3(markers2=_markers2_frame(entry_type, name))
    with pytest.raises(TagWriteError, match="Serato-Daten"):
        plan_write(path, [(700, "")], replace_existing=True)


# ----------------------------------------------------------------------------- planning


def test_plan_only_reads(tagged_mp3):
    path = tagged_mp3()
    before, mtime = path.read_bytes(), os.stat(path).st_mtime_ns
    plan = plan_write(path, [(500, ""), (1500, "last 32")])
    assert path.read_bytes() == before
    assert os.stat(path).st_mtime_ns == mtime
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]
    assert plan.path == path.resolve()


def test_plan_builds_fresh_frames_in_serato_layout(tagged_mp3):
    plan = plan_write(tagged_mp3(), [(500, ""), (1500, "last 32")])
    assert plan.old_markers2 is None and plan.old_markers_v1 is None
    assert parse_markers2(plan.new_markers2) == [
        RawEntry("COLOR", b"\x00\xff\xff\xff"),
        CueEntry(0, 500, DEFAULT_CUE_COLORS[0], ""),
        CueEntry(1, 1500, DEFAULT_CUE_COLORS[1], "last 32"),
        RawEntry("BPMLOCK", b"\x00"),
    ]
    assert markers2_layout(plan.new_markers2) == SERATO_LAYOUT
    v1 = parse_markers_v1(plan.new_markers_v1)
    assert v1.track_color == (0xFF, 0xFF, 0xFF)
    assert v1.entries[:2] == (V1Entry(500, None, DEFAULT_CUE_COLORS[0], 1), V1Entry(1500, None, DEFAULT_CUE_COLORS[1], 1))
    assert v1.entries[2:V1_CUE_SLOTS] == (V1Entry(None, None, (0, 0, 0), 0),) * 3
    assert v1.entries[V1_CUE_SLOTS:] == (V1Entry(None, None, (0, 0, 0), 3),) * V1_LOOP_SLOTS


def test_plan_changes_only_cue_entries(tagged_mp3):
    old_cues = [CueEntry(0, 100, (1, 2, 3), "alt"), CueEntry(1, 200, (4, 5, 6))]
    entries = [PINK, *old_cues, LOOP, FLIP, UNKNOWN, RawEntry("BPMLOCK", b"\x01")]
    v1_loop = V1Entry(1500, 3000, (0x27, 0xAA, 0xE1), 3, locked=True)
    stored_v1 = MarkersV1(
        tagwrite._v1_cue_slots(old_cues) + (V1Entry(None, None, (0, 0, 0), 3), v1_loop) + (tagwrite._EMPTY_LOOP_SLOT,) * 7,
        (0x12, 0x34, 0x56),  # deliberately not the COLOR entry: Markers_ keeps its own track colour
    )
    path = tagged_mp3(markers2=serialize_markers2(entries), markers_v1=serialize_markers_v1(stored_v1))
    plan = plan_write(path, [(500, "neu"), (1000, ""), (1500, "last 32")], replace_existing=True)
    new_entries = parse_markers2(plan.new_markers2)
    assert [e for e in new_entries if not isinstance(e, CueEntry)] == [PINK, LOOP, FLIP, UNKNOWN, entries[-1]]
    assert [type(e).__name__ for e in new_entries][:5] == ["RawEntry", "CueEntry", "CueEntry", "CueEntry", "RawEntry"]
    new_v1 = parse_markers_v1(plan.new_markers_v1)
    assert new_v1.entries[V1_CUE_SLOTS:] == stored_v1.entries[V1_CUE_SLOTS:]
    assert new_v1.track_color == stored_v1.track_color


def test_cues_go_before_loops_when_none_existed(tagged_mp3):
    markers2, markers_v1 = serato_frames([], LOOP)
    plan = plan_write(tagged_mp3(markers2=markers2, markers_v1=markers_v1), [(500, "")])
    kinds = [e.type if isinstance(e, RawEntry) else "CUE" for e in parse_markers2(plan.new_markers2)]
    assert kinds == ["COLOR", "CUE", "LOOP", "BPMLOCK"]


def test_fresh_markers_v1_derives_loops_and_track_color(tagged_mp3):
    markers2, _ = serato_frames([CueEntry(0, 400, DEFAULT_CUE_COLORS[0])], LOOP, color=PINK)
    plan = plan_write(tagged_mp3(markers2=markers2), [(700, "")], replace_existing=True)
    v1 = parse_markers_v1(plan.new_markers_v1)
    assert v1.track_color == (0xFF, 0x99, 0xFF)
    assert v1.entries[V1_CUE_SLOTS + 1] == V1Entry(1500, 3000, (0x27, 0xAA, 0xE1), 3, locked=True)
    assert v1.entries[0] == V1Entry(700, None, DEFAULT_CUE_COLORS[0], 1)


def test_fresh_markers2_takes_track_color_from_markers_v1(tagged_mp3):
    _, markers_v1 = serato_frames([], color=PINK)
    plan = plan_write(tagged_mp3(markers_v1=markers_v1), [(700, "")])
    assert parse_markers2(plan.new_markers2)[0] == PINK


def test_loops_only_in_markers_v1_are_not_hidden_behind_a_new_markers2(tagged_mp3):
    _, markers_v1 = serato_frames([], LOOP)
    with pytest.raises(TagWriteError, match="Loops"):
        plan_write(tagged_mp3(markers_v1=markers_v1), [(700, "")])


def test_existing_cues_need_replace_existing(tagged_mp3, tmp_path):
    markers2, markers_v1 = serato_frames([CueEntry(0, 400, DEFAULT_CUE_COLORS[0])])
    path = tagged_mp3(markers2=markers2, markers_v1=markers_v1)
    with pytest.raises(ExistingCuesError):
        plan_write(path, [(700, "")])
    assert plan_write(path, [(700, "")], replace_existing=True).old_markers2 == markers2


def test_cues_only_in_markers_v1_count_as_existing(tagged_mp3):
    _, markers_v1 = serato_frames([CueEntry(2, 400, DEFAULT_CUE_COLORS[2])])
    markers2 = serialize_markers2([RawEntry("COLOR", b"\x00\xff\xff\xff"), RawEntry("BPMLOCK", b"\x00")])
    with pytest.raises(ExistingCuesError):
        plan_write(tagged_mp3(markers2=markers2, markers_v1=markers_v1), [(700, "")])


def test_file_without_beatgrid_is_refused(tagged_mp3, mp3_copy):
    with pytest.raises(TagWriteError, match="BeatGrid"):
        plan_write(tagged_mp3(beatgrid=False), [(700, "")])
    with pytest.raises(TagWriteError, match="kein ID3v2-Tag"):
        plan_write(mp3_copy("untagged.mp3"), [(700, "")])


def _set_byte(offset: int, value: int) -> Callable[[bytes], bytes]:
    return lambda data: data[:offset] + bytes([value]) + data[offset + 1 :]


def _duplicate_beatgrid(data: bytes) -> bytes:
    tag = raw_tag(data)
    grid = next(f for f in tag.frames if geob_desc(f) == BEATGRID)
    body = (b"".join(tag.frames) + grid).ljust(tag.size, b"\x00")
    return data[:10] + body + data[tag.end :]


@pytest.mark.parametrize(
    "corrupt",
    [_set_byte(5, 0x80), _set_byte(5, 0x40), _set_byte(3, 2), _set_byte(8, 0x80), _duplicate_beatgrid],
    ids=["unsynchronisation", "extended-header", "id3v2.2", "groesse-nicht-syncsafe", "doppelter-geob"],
)
def test_unsupported_tag_layouts_are_refused(tagged_mp3, corrupt):
    path = tagged_mp3()
    path.write_bytes(corrupt(path.read_bytes()))
    with pytest.raises(TagWriteError):
        plan_write(path, [(700, "")])


def test_geob_frames_that_mutagen_reads_differently_are_refused(tagged_mp3):
    hidden = GEOB(encoding=1, mime="application/octet-stream", desc=MARKERS2, data=b"\x01\x01")
    with pytest.raises(TagWriteError, match="mutagen"):
        plan_write(tagged_mp3(version=4, extra=(hidden,)), [(700, "")])


# ----------------------------------------------------------------------------- writing and restoring


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize("id3v1", [False, True])
def test_write_and_restore_synthetic(tagged_mp3, tmp_path, version, id3v1):
    path = tagged_mp3(version=version, id3v1=id3v1)
    before = path.read_bytes()
    plan = plan_write(path, [(i * 300 + 100, name) for i, name in enumerate(LONG_NAMES)])
    record = apply_write(plan, tmp_path / "backups")
    check_written(path, plan, before)
    frames = [geob_desc(f) for f in raw_tag(path.read_bytes()).frames]
    grid_at = frames.index(BEATGRID)
    assert frames[grid_at + 1 : grid_at + 3] == [MARKERS_V1, MARKERS2]
    assert restore(record) is True
    assert path.read_bytes() == before
    assert leftovers(tmp_path) == []


def test_backup_record_contents(tagged_mp3, tmp_path):
    markers2, markers_v1 = serato_frames([CueEntry(0, 400, DEFAULT_CUE_COLORS[0])])
    path = tagged_mp3(markers2=markers2, markers_v1=markers_v1)
    before, state = path.read_bytes(), os.stat(path)
    plan = plan_write(path, [(700, "last 32")], replace_existing=True)
    record = json.loads(apply_write(plan, tmp_path / "backups").read_text(encoding="utf-8"))
    assert record["path"] == str(path.resolve())
    assert (record["size_before"], record["mtime_ns_before"]) == (state.st_size, state.st_mtime_ns)
    assert record["sha256_before"] == hashlib.sha256(before).hexdigest()
    assert record["tag_size_before"] == raw_tag(before).size
    audio = before[raw_tag(before).end :]
    assert record["audio"] == {"size": len(audio), "sha256": hashlib.sha256(audio).hexdigest()}
    frames = record["frames"]
    assert base64.b64decode(frames[MARKERS2]["old"]) == markers2
    assert base64.b64decode(frames[MARKERS_V1]["old"]) == markers_v1
    assert base64.b64decode(frames[MARKERS2]["new"]) == plan.new_markers2
    assert base64.b64decode(frames[MARKERS_V1]["new"]) == plan.new_markers_v1
    assert record["cues"] == [{"slot": 0, "pos_ms": 700, "name": "last 32", "color": "cc0000"}]
    assert record["created"].endswith("+00:00")


def test_tag_grows_when_padding_is_too_small_and_restore_shrinks_it(tagged_mp3, tmp_path):
    path = tagged_mp3(padding=0)
    before = path.read_bytes()
    plan = plan_write(path, [(i * 300 + 100, name) for i, name in enumerate(LONG_NAMES)])
    record = apply_write(plan, tmp_path / "backups")
    after = path.read_bytes()
    assert raw_tag(after).size > raw_tag(before).size
    check_written(path, plan, before)
    assert restore(record) is True
    assert path.read_bytes() == before


def test_restores_chain_back_to_the_original(tagged_mp3, tmp_path):
    path = tagged_mp3()
    original = path.read_bytes()
    first = apply_write(plan_write(path, [(500, "")]), tmp_path / "backups")
    after_first = path.read_bytes()
    second = apply_write(plan_write(path, [(900, "last 16")], replace_existing=True), tmp_path / "backups")
    with pytest.raises(RestoreConflictError) as conflict:
        restore(first)
    assert not isinstance(conflict.value, AlreadyRestoredError)  # a newer write is in the way, not a done restore
    assert restore(second) is True
    assert path.read_bytes() == after_first
    assert restore(first) is True
    assert path.read_bytes() == original


def test_second_restore_is_told_apart_and_changes_nothing(tagged_mp3, tmp_path):
    """Regression: a second restore of the same record was reported like a conflicting change."""
    path = tagged_mp3()
    before = path.read_bytes()
    record = apply_write(plan_write(path, [(500, "")]), tmp_path / "backups")
    assert restore(record) is True
    state = (path.read_bytes(), os.stat(path).st_mtime_ns)
    with pytest.raises(AlreadyRestoredError, match="schon wie vor dem Schreiben"):
        restore(record)
    assert issubclass(AlreadyRestoredError, RestoreConflictError)  # callers that only know conflicts still refuse
    assert (path.read_bytes(), os.stat(path).st_mtime_ns) == state and state[0] == before
    assert leftovers(tmp_path) == []


def test_old_markers_with_other_audio_are_a_conflict_not_a_done_restore(tagged_mp3, tmp_path):
    path = tagged_mp3()
    record = apply_write(plan_write(path, [(500, "")]), tmp_path / "backups")
    assert restore(record) is True
    end = raw_tag(path.read_bytes()).end
    changed = change_in_place(path, lambda data: data[:end] + bytes(64) + data[end + 64 :])
    with pytest.raises(RestoreConflictError) as conflict:
        restore(record)
    assert not isinstance(conflict.value, AlreadyRestoredError)
    assert path.read_bytes() == changed


def test_restore_reports_other_tag_changes(tagged_mp3, tmp_path):
    path = tagged_mp3()
    record = apply_write(plan_write(path, [(500, "")]), tmp_path / "backups")
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text="anderer Titel"))
    tags.save(path, v1=0, v2_version=3)
    assert restore(record) is False
    assert MARKERS2 not in read_geobs(path) and MARKERS_V1 not in read_geobs(path)
    assert str(ID3(path)["TIT2"]) == "anderer Titel"


# ----------------------------------------------------------------------------- failure paths


@pytest.fixture
def prepared(tagged_mp3, tmp_path) -> tuple[Path, tagwrite.WritePlan, bytes, Path]:
    markers2, markers_v1 = serato_frames([CueEntry(0, 400, DEFAULT_CUE_COLORS[0], "alt")])
    path = tagged_mp3(markers2=markers2, markers_v1=markers_v1)
    plan = plan_write(path, [(700, ""), (1400, "last 32")], replace_existing=True)
    return path, plan, path.read_bytes(), tmp_path / "backups"


def assert_untouched(path: Path, before: bytes, backup_dir: Path) -> None:
    assert path.read_bytes() == before
    assert records(backup_dir) == []
    assert leftovers(path.parent) == []


def test_read_only_file_is_left_unchanged(prepared):
    path, plan, before, backups = prepared
    os.chmod(path, stat.S_IREAD)
    try:
        with pytest.raises(PermissionError):
            apply_write(plan, backups)
    finally:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    assert_untouched(path, before, backups)


@windows_only
def test_exclusively_locked_file_is_left_unchanged(prepared):
    path, plan, before, backups = prepared
    with exclusive_handle(path):
        with pytest.raises(PermissionError):
            apply_write(plan, backups)
    assert_untouched(path, before, backups)


@windows_only
def test_file_open_in_a_player_is_left_unchanged(prepared):
    """A plain open handle (no delete sharing, like Serato or a player) blocks the atomic replace."""
    path, plan, before, backups = prepared
    with path.open("rb"):
        with pytest.raises(PermissionError):
            apply_write(plan, backups)
    assert_untouched(path, before, backups)


def test_corrupted_write_is_detected_and_rolled_back(prepared, monkeypatch):
    path, plan, before, backups = prepared
    real_replace = tagwrite._replace_file
    calls: list[int] = []

    def corrupt_first(target: Path, content: bytes, state: tagwrite.FileState) -> None:
        calls.append(len(content))
        if len(calls) == 1:
            at = content.index(plan.new_markers2[:40]) + 20
            content = content[:at] + bytes([content[at] ^ 0x01]) + content[at + 1 :]
        real_replace(target, content, state)

    monkeypatch.setattr(tagwrite, "_replace_file", corrupt_first)
    with pytest.raises(VerificationError):
        apply_write(plan, backups)
    assert len(calls) == 2
    assert_untouched(path, before, backups)


def test_cue_mismatch_on_read_back_is_rolled_back(prepared, monkeypatch):
    path, plan, before, backups = prepared

    def shifted(raw: bytes) -> list:
        return [CueEntry(e.index, e.position_ms + 1, e.color, e.name) if isinstance(e, CueEntry) else e
                for e in parse_markers2(raw)]

    monkeypatch.setattr(tagwrite, "parse_markers2", shifted)
    with pytest.raises(VerificationError, match="Cues"):
        apply_write(plan, backups)
    assert_untouched(path, before, backups)


def test_failed_rollback_keeps_the_backup_record(prepared, monkeypatch):
    path, plan, before, backups = prepared
    real_replace = tagwrite._replace_file
    calls: list[int] = []

    def corrupt_then_fail(target: Path, content: bytes, state: tagwrite.FileState) -> None:
        calls.append(len(content))
        if len(calls) > 1:
            raise PermissionError("gesperrt")
        real_replace(target, content[:-1] + bytes([content[-1] ^ 0x01]), state)

    monkeypatch.setattr(tagwrite, "_replace_file", corrupt_then_fail)
    with pytest.raises(RollbackError):
        apply_write(plan, backups)
    assert len(records(backups)) == 1
    assert leftovers(path.parent) == []


def test_change_by_another_program_during_the_write_wins(prepared, monkeypatch):
    path, plan, before, backups = prepared
    real_copymode = shutil.copymode

    def meddle(src, dst, **kwargs):
        with open(src, "ab") as fh:
            fh.write(b"!")
        real_copymode(src, dst, **kwargs)

    monkeypatch.setattr(tagwrite.shutil, "copymode", meddle)
    with pytest.raises(StalePlanError):
        apply_write(plan, backups)
    assert_untouched(path, before + b"!", backups)


def test_stale_plan_is_refused(prepared):
    path, plan, _, backups = prepared
    apply_write(plan_write(path, [(900, "")], replace_existing=True), backups)
    between = path.read_bytes()
    with pytest.raises(StalePlanError):
        apply_write(plan, backups)
    assert path.read_bytes() == between
    assert len(records(backups)) == 1


def change_in_place(path: Path, change: Callable[[bytes], bytes]) -> bytes:
    """Rewrite path's bytes keeping its size and modification time, as a careless tool could."""
    state = os.stat(path)
    data = change(path.read_bytes())
    assert len(data) == state.st_size
    path.write_bytes(data)
    os.utime(path, ns=(state.st_atime_ns, state.st_mtime_ns))
    return data


def test_plan_is_stale_after_a_beatgrid_change(prepared):
    path, plan, _, backups = prepared
    moved = serialize_beatgrid(BeatGrid((0.30,), (), 150.0, 0))
    changed = change_in_place(path, lambda data: data.replace(GRID_RAW, moved))
    with pytest.raises(StalePlanError, match="Beatgrid"):
        apply_write(plan, backups)
    assert_untouched(path, changed, backups)


def test_plan_is_stale_when_the_audio_is_another_song(prepared):
    """Same tag, same size and mtime, different audio: the plan belongs to another file."""
    path, plan, before, backups = prepared
    end = raw_tag(before).end
    changed = change_in_place(path, lambda data: data[:end] + bytes(b ^ 0x5A for b in data[end : end + 64]) + data[end + 64 :])
    with pytest.raises(StalePlanError, match="Audio"):
        apply_write(plan, backups)
    assert_untouched(path, changed, backups)


def test_other_tag_changes_after_planning_are_kept(prepared, tmp_path):
    path, plan, before, backups = prepared
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text="neuer Titel"))
    tags.save(path, v1=0, v2_version=3)
    apply_write(plan, backups)
    assert str(ID3(path)["TIT2"]) == "neuer Titel"
    assert cues_in(read_geobs(path)[MARKERS2]) == plan.cues


def test_plan_refuses_cues_computed_for_another_grid(tagged_mp3):
    path = tagged_mp3()
    assert plan_write(path, [(700, "")], expected_grid=Grid.from_beatgrid(parse_beatgrid(GRID_RAW))).cues
    with pytest.raises(StalePlanError, match="Beatgrid"):
        plan_write(path, [(700, "")], expected_grid=Grid((0.30,), (), 150.0))


@windows_only
def test_write_keeps_creation_time_and_restore_brings_back_mtime(prepared):
    path, plan, _, backups = prepared
    old_ns = 1_577_836_800 * 10**9  # 2020-01-01, so a reset would be visible
    os.utime(path, ns=(old_ns, old_ns))
    born_ns = os.stat(path).st_birthtime_ns
    record = apply_write(plan, backups)
    written = os.stat(path)
    assert written.st_birthtime_ns == born_ns and written.st_mtime_ns != old_ns
    assert restore(record) is True
    restored = os.stat(path)
    assert (restored.st_birthtime_ns, restored.st_mtime_ns) == (born_ns, old_ns)


def test_unreadable_backup_record_is_a_tag_write_error(prepared):
    path, plan, _, backups = prepared
    record = apply_write(plan, backups)
    text = record.read_text(encoding="utf-8")
    for broken in (text[: len(text) // 2], json.dumps({"format": json.loads(text)["format"]}), "[]"):
        record.write_text(broken, encoding="utf-8")
        with pytest.raises(TagWriteError, match="Sicherung"):
            restore(record)


def test_failed_record_write_leaves_no_record(prepared, monkeypatch):
    path, plan, before, backups = prepared

    def disk_full(fd: int) -> None:
        raise OSError(errno.ENOSPC, "Datenträger voll")

    monkeypatch.setattr(tagwrite.os, "fsync", disk_full)
    with pytest.raises(OSError):
        apply_write(plan, backups)
    assert_untouched(path, before, backups)
    assert list(backups.iterdir()) == []


def test_restore_refuses_when_the_audio_changed(prepared):
    path, plan, _, backups = prepared
    record = apply_write(plan, backups)
    end = raw_tag(path.read_bytes()).end
    changed = change_in_place(path, lambda data: data[:end] + bytes(64) + data[end + 64 :])
    with pytest.raises(RestoreConflictError, match="Audio"):
        restore(record)
    assert path.read_bytes() == changed


# ----------------------------------------------------------------------------- real library (read-only)


@dataclass(frozen=True)
class Survey:
    """Read-only facts about one library MP3 used to pick diverse test files."""

    rel: str
    version: int
    tag_size: int
    padding: int
    id3v1: bool
    frames: dict[str, bytes]

    @property
    def cues(self) -> tuple[CueEntry, ...]:
        return cues_in(self.frames[MARKERS2]) if MARKERS2 in self.frames else ()

    @property
    def loops(self) -> int:
        entries = parse_markers2(self.frames[MARKERS2]) if MARKERS2 in self.frames else []
        return sum(isinstance(e, RawEntry) and e.type == "LOOP" for e in entries)

    @property
    def layout(self) -> Markers2Layout | None:
        return markers2_layout(self.frames[MARKERS2]) if MARKERS2 in self.frames else None

    @property
    def grid_markers(self) -> int:
        return len(parse_beatgrid(self.frames[BEATGRID]).positions_s) if BEATGRID in self.frames else -1


@pytest.fixture(scope="session")
def survey(library_root: Path, library_mp3s: list[Path]) -> dict[str, Survey]:
    result = {}
    for path in library_mp3s:
        with path.open("rb") as fh:
            tag = tagwrite._parse_tag(tagwrite._read_tag_region(fh))
            fh.seek(-128, os.SEEK_END)
            id3v1 = fh.read(3) == b"TAG"
        geobs = tag.geobs()
        rel = path.relative_to(library_root).as_posix()
        result[rel] = Survey(
            rel=rel,
            version=tag.version,
            tag_size=tag.size,
            padding=tag.size - sum(len(f.raw) for f in tag.frames),
            id3v1=id3v1,
            frames={d: geobs[d] for d in (BEATGRID, MARKERS2, MARKERS_V1) if d in geobs},
        )
    return result


@pytest.mark.library
def test_tag_layer_reproduces_every_library_tag(library_mp3s):
    """Parsing and re-rendering every library tag (also with the marker frames swapped for
    themselves) gives the original bytes, and all GEOB frames agree with mutagen."""
    counts = Counter()
    for path in library_mp3s:
        with path.open("rb") as fh:
            region = tagwrite._read_tag_region(fh)
        tag = tagwrite._load_tag(region)
        counts["parsed"] += 1
        counts["render"] += tagwrite._render(tag, [f.raw for f in tag.frames], tag.size) == region
        present = {d: v for d, v in tagwrite._marker_frames(tag).items() if v is not None}
        counts["splice"] += tagwrite._render(tag, tagwrite._splice(tag, present), tag.size) == region
    print(f"\nTag-Schicht: {dict(counts)} von {len(library_mp3s)}")
    assert counts == {"parsed": len(library_mp3s), "render": len(library_mp3s), "splice": len(library_mp3s)}


def _canonical_v1_slots(v1: MarkersV1) -> tuple[V1Entry, ...]:
    """Cue slots as the writer stores them: an empty slot is always the canonical empty slot."""
    return tuple(e if e.start_ms is not None else tagwrite._EMPTY_CUE_SLOT for e in v1.entries[:V1_CUE_SLOTS])


@pytest.mark.library
def test_plan_reproduces_serato_bytes_for_every_cued_file(library_root, survey):
    """plan_cue_entries with a file's own cues must give back Serato's frames.

    Markers2 from Serato's writer: byte-identical. Markers2 from other writers: the writer
    deliberately uses Serato's layout, so the bytes differ; re-encoding the planned entries
    in the old layout gives the old bytes. Markers_: byte-identical, except where Serato left
    a stale, non-canonical empty slot behind, which the writer stores canonically.
    """
    counts = Counter()
    for row in survey.values():
        if not row.cues:
            continue
        if beyond_the_end(library_root / row.rel, row.cues):
            with pytest.raises(ValueError, match="Trackende"):
                plan_cue_entries(library_root / row.rel, row.cues, replace_existing=True)
            counts["abgelehnt: Cue hinter dem Trackende"] += 1
            continue
        plan = plan_cue_entries(library_root / row.rel, row.cues, replace_existing=True)
        old2 = row.frames[MARKERS2]
        if plan.new_markers2 == old2:
            counts["markers2 identisch"] += 1
        else:
            assert markers2_layout(old2) != SERATO_LAYOUT, row.rel
            assert serialize_markers2(parse_markers2(plan.new_markers2), markers2_layout(old2)) == old2, row.rel
            counts["markers2 identisch im alten Fremd-Layout"] += 1
        if MARKERS_V1 not in row.frames:
            counts["markers_ neu (fehlte)"] += 1
            continue
        old_v1, new_v1 = parse_markers_v1(row.frames[MARKERS_V1]), parse_markers_v1(plan.new_markers_v1)
        assert new_v1.entries[V1_CUE_SLOTS:] == old_v1.entries[V1_CUE_SLOTS:], row.rel
        assert new_v1.track_color == old_v1.track_color, row.rel
        assert new_v1.entries[:V1_CUE_SLOTS] == _canonical_v1_slots(old_v1), row.rel
        same = plan.new_markers_v1 == row.frames[MARKERS_V1]
        counts["markers_ identisch" if same else "markers_ mit kanonisiertem Leer-Slot"] += 1
    print(f"\nSelbstkonsistenz (eigene Cues): {dict(counts)}")
    assert counts["markers2 identisch"] > 2000
    assert counts["markers_ mit kanonisiertem Leer-Slot"] <= 1
    assert counts["abgelehnt: Cue hinter dem Trackende"] <= 1


def beyond_the_end(path: Path, cues: tuple[CueEntry, ...]) -> bool:
    """A stored cue at or after the end of the audio (one library file has one)."""
    return max(c.position_ms for c in cues) >= MP3(path).info.length * 1000


@pytest.mark.library
def test_plan_write_slot_assignment_on_library(library_root, survey):
    """plan_write sees only (position, name): it differs from the stored frames exactly where the
    stored cues have non-default colours, non-contiguous slots or two cues on the same position."""
    counts = Counter()
    for row in survey.values():
        cues = row.cues
        if not cues:
            continue
        positions = [c.position_ms for c in cues]
        if len(set(positions)) != len(positions) or beyond_the_end(library_root / row.rel, cues):
            with pytest.raises(ValueError):
                plan_write(library_root / row.rel, [(c.position_ms, c.name) for c in cues], replace_existing=True)
            counts["abgelehnt: doppelte Position oder hinter dem Trackende"] += 1
            continue
        plan = plan_write(library_root / row.rel, [(c.position_ms, c.name) for c in cues], replace_existing=True)
        expected = plan_cue_entries(library_root / row.rel, cues, replace_existing=True)
        if (plan.new_markers2, plan.new_markers_v1) == (expected.new_markers2, expected.new_markers_v1):
            counts["identisch"] += 1
            continue
        planned = cues_in(plan.new_markers2)
        assert [(c.position_ms, c.name) for c in planned] == [(c.position_ms, c.name) for c in cues], row.rel
        contiguous = [c.index for c in cues] == list(range(len(cues)))
        default_colors = all(c.color == DEFAULT_CUE_COLORS[c.index] for c in cues)
        assert not (contiguous and default_colors), row.rel
        counts["abweichend: Slots nicht 0..n-1" if not contiguous else "abweichend: Farbe nicht Slot-Standard"] += 1
    print(f"\nSlot-Zuordnung plan_write: {dict(counts)}")
    assert counts["identisch"] > 2000


@pytest.mark.library
def test_markers_v1_derived_from_markers2_matches_serato(survey):
    """The fresh Markers_ (cues, loops, track colour from Markers2) equals Serato's own frame."""
    counts = Counter()
    for row in survey.values():
        if MARKERS2 in row.frames and MARKERS_V1 in row.frames:
            stored = parse_markers_v1(row.frames[MARKERS_V1])
            derived = tagwrite._v1_from_markers2(parse_markers2(row.frames[MARKERS2]))
            if derived == stored:
                counts["identisch"] += 1
            else:
                assert derived.entries[V1_CUE_SLOTS:] == stored.entries[V1_CUE_SLOTS:], row.rel
                assert derived.track_color == stored.track_color, row.rel
                assert _canonical_v1_slots(stored) != stored.entries[:V1_CUE_SLOTS], row.rel
                assert derived.entries[:V1_CUE_SLOTS] == _canonical_v1_slots(stored), row.rel
                counts["Serato-Leer-Slot nicht kanonisch"] += 1
    print(f"\nMarkers_ aus Markers2 abgeleitet: {dict(counts)}")
    assert counts["Serato-Leer-Slot nicht kanonisch"] <= 1


# ----------------------------------------------------------------------------- writes on copies of real files


@dataclass(frozen=True)
class Category:
    name: str
    count: int
    select: Callable[[Survey], bool]
    names: Callable[[int], list[str]] = lambda n: [""] * (n - 1) + ["last 32"]
    cue_count: int = 5
    strip: bool = False


CATEGORIES = [
    Category("ohne-cues", 4, lambda r: MARKERS2 in r.frames and not r.cues),
    Category("acht-cues", 3, lambda r: len(r.cues) == 8, cue_count=8),
    Category("loops", 4, lambda r: r.loops > 0, cue_count=6),
    Category("mehrfach-marker-grid", 3, lambda r: r.grid_markers > 1),
    Category("id3v2.4", 4, lambda r: r.version == 4 and r.cues != ()),
    Category("id3v2.3-mit-id3v1", 3, lambda r: r.version == 3 and r.id3v1 and r.cues != ()),
    Category("ohne-markers_", 3, lambda r: MARKERS2 in r.frames and MARKERS_V1 not in r.frames),
    Category("ohne-markers2", 1, lambda r: BEATGRID in r.frames and MARKERS2 not in r.frames),
    Category("markers-entfernt", 3, lambda r: r.cues != () and r.grid_markers == 1, strip=True),
    Category("fremdes-markers2-layout", 3, lambda r: MARKERS2 in r.frames and r.layout != SERATO_LAYOUT),
    Category(
        "wenig-padding", 3, lambda r: r.padding < 200 and BEATGRID in r.frames, names=lambda n: LONG_NAMES[:n], cue_count=8
    ),
    Category(
        "lange-utf8-namen", 3, lambda r: r.cues != () and r.padding > 4000, names=lambda n: LONG_NAMES[:n], cue_count=8
    ),
    Category("sonderzeichen-im-pfad", 2, lambda r: not r.rel.isascii() and BEATGRID in r.frames),
    Category("grid-ohne-marker", 1, lambda r: r.grid_markers == 0),
]


def _pick(survey: dict[str, Survey], category: Category) -> list[Survey]:
    candidates = sorted((r for r in survey.values() if category.select(r)), key=lambda r: r.rel)
    if len(candidates) < category.count:  # the library changes: e.g. no un-cued tracks are left after a write run
        pytest.skip(f"library has only {len(candidates)} files of category {category.name}")
    return random.Random(f"tagwrite-{category.name}").sample(candidates, category.count)


def _cue_positions(path: Path, beatgrid: bytes, count: int) -> list[int]:
    """count bar-aligned positions spread over the track (evenly spaced without a usable grid)."""
    duration = MP3(path).info.length
    grid_frame = parse_beatgrid(beatgrid)
    if not grid_frame.positions_s:
        return [round(duration * 1000 * (i + 1) / (count + 2)) for i in range(count)]
    grid = Grid.from_beatgrid(grid_frame)
    first, last = grid.bar_range(duration)
    step = max(1, (last - first - 8) // count)
    return [round(grid.bar_time(first + 4 + i * step) * 1000) for i in range(count)]


@pytest.mark.library
@pytest.mark.parametrize("category", CATEGORIES, ids=[c.name for c in CATEGORIES])
def test_write_and_restore_copies_of_real_files(library_root, survey, tmp_path, category):
    for i, row in enumerate(_pick(survey, category)):
        copy = tmp_path / str(i) / Path(row.rel).name
        copy.parent.mkdir()
        shutil.copyfile(library_root / row.rel, copy)
        if category.strip:
            strip_marker_frames(copy)
        before = copy.read_bytes()
        old_frames = read_geobs(copy)
        info_before = MP3(copy).info
        positions = _cue_positions(copy, row.frames[BEATGRID], category.cue_count)
        cues = list(zip(positions, category.names(category.cue_count)))
        plan = plan_write(copy, cues, replace_existing=MARKERS2 in old_frames and bool(cues_in(old_frames[MARKERS2])))
        record = apply_write(plan, tmp_path / "backups")

        check_written(copy, plan, before)
        after = copy.read_bytes()
        new_entries = parse_markers2(read_geobs(copy)[MARKERS2])
        if MARKERS2 in old_frames:
            old_others = [e for e in parse_markers2(old_frames[MARKERS2]) if isinstance(e, RawEntry)]
            assert [e for e in new_entries if isinstance(e, RawEntry)] == old_others, row.rel
        if MARKERS_V1 in old_frames:
            old_v1, new_v1 = parse_markers_v1(old_frames[MARKERS_V1]), parse_markers_v1(read_geobs(copy)[MARKERS_V1])
            assert new_v1.entries[V1_CUE_SLOTS:] == old_v1.entries[V1_CUE_SLOTS:], row.rel
            assert new_v1.track_color == old_v1.track_color, row.rel
        info_after = MP3(copy).info
        assert (info_after.length, info_after.bitrate, info_after.sample_rate) == (
            info_before.length, info_before.bitrate, info_before.sample_rate
        ), row.rel
        if category.name == "wenig-padding":
            assert raw_tag(after).size > raw_tag(before).size, row.rel

        assert restore(record) is True, row.rel
        assert marker_frames(copy.read_bytes()) == marker_frames(before), row.rel
        assert copy.read_bytes() == before, row.rel
    assert leftovers(tmp_path) == []
