"""Tests of tagwrite.restore_tolerant: strict undo, cue-level undo after a Serato re-save, refusals.

Every write goes to tagged copies under pytest's tmp_path (conftest fixture serato_mp3).
The library test copies library files and their backup records to tmp_path and restores
the copies; the library and data/backups are only read.
"""

import base64
import hashlib
import json
import os
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from mutagen.id3 import ID3

import serato_fixtures as sf
from autocue import tagwrite
from autocue.paths import BACKUPS_DIR, PROJECT_ROOT
from autocue.serato_tags import (
    BEATGRID,
    MARKERS2,
    MARKERS_V1,
    V1_CUE_SLOTS,
    CueEntry,
    Markers2Layout,
    RawEntry,
    V1Entry,
    parse_markers2,
    parse_markers_v1,
    read_geobs,
    serialize_markers2,
    serialize_markers_v1,
)
from autocue.tagwrite import (
    KEPT_ID3V1,
    KEPT_LAYOUT,
    KEPT_LOOPS,
    KEPT_TRACK_COLOR,
    MARKER_FRAMES,
    RESTORE_CUE_LEVEL,
    RESTORE_STRICT,
    AlreadyRestoredError,
    RestoreConflictError,
    RestoreResult,
    TagWriteError,
    VerificationError,
    apply_write,
    plan_write,
    restore,
    restore_tolerant,
)

SECONDS = 20  # 12 bars of the 150 bpm test grid
V2 = "autocue-tagwrite-backup/2"
TOOL_CUES = [(sf.bar_ms(2), ""), (sf.bar_ms(4), ""), (sf.bar_ms(8), "last 32")]
OLD_CUES = [(sf.bar_ms(1), "alt"), (sf.bar_ms(6), "")]
PADDED = Markers2Layout(padded_b64=True)
EMPTY_CUE_SLOT = V1Entry(None, None, (0, 0, 0), 0)
# A loop Serato added (loop 1: 1.5-3.0 s, locked); its name makes the padded base64 of the
# re-saved frames differ from Serato's own encoding (they coincide for some lengths).
LOOP = RawEntry("LOOP", bytes.fromhex("0001000005dc00000bb8ffffffff0027aae10001") + b"Loop\x00")


# ----------------------------------------------------------------------------- helpers


@dataclass
class SpyJournal:
    calls: list[tuple] = field(default_factory=list)

    def planned(self, plan, record_path) -> str:
        raise AssertionError("restore_tolerant must not plan")

    def written(self, planned_id, path) -> None:
        raise AssertionError("restore_tolerant must not report writes")

    def failed(self, planned_id, error, *, file_unchanged) -> None:
        raise AssertionError("restore_tolerant must not report failed writes")

    def restored(self, record_path, mode, kept) -> None:
        self.calls.append((Path(record_path), mode, tuple(kept)))


@dataclass
class Written:
    """A tagged copy, the plan written into it, its backup record and its bytes before the write."""

    path: Path
    plan: tagwrite.WritePlan
    record: Path
    before: bytes

    def old_cues(self) -> tuple[CueEntry, ...]:
        raw = self.plan.old_markers2
        return () if raw is None else tuple(e for e in parse_markers2(raw) if isinstance(e, CueEntry))


@pytest.fixture
def written(serato_mp3, tmp_path):
    """Factory: tagged copy (with ID3v1) + write of TOOL_CUES; fmt "v2" turns the record into a /2 record."""

    def make(name: str = "A.mp3", *, fmt: str = "v3", cues=(), **options) -> Written:
        options.setdefault("id3v1", True)
        path = serato_mp3(f"musik/{name}", seconds=SECONDS, cues=cues, **options)
        before = path.read_bytes()
        plan = plan_write(path, TOOL_CUES, replace_existing=True)
        record = apply_write(plan, tmp_path / "backups")
        if fmt == "v2":
            as_v2(record)
        return Written(path, plan, record, before)

    return make


def as_v2(record: Path) -> None:
    """Rewrite a /3 record in place as one of the /2 records today's runs left behind."""
    data = json.loads(record.read_text(encoding="utf-8"))
    for key in ("run", "audio_tolerant", "beatgrid_b64"):
        del data[key]
    data["format"] = V2
    record.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def serato_resave(path: Path, *, color: RawEntry | None = sf.PINK, extra: tuple[RawEntry, ...] = (LOOP,),
                  layout: Markers2Layout = PADDED, id3v1_title: str | None = "von Serato") -> None:
    """What Serato does when it saves a loaded track: Markers2 in its own encoding (here with a new
    track colour and a loop), Markers_ derived from it, and a rewritten ID3v1 tag."""
    entries = parse_markers2(read_geobs(path)[MARKERS2])
    if color is not None:
        entries = [color if isinstance(e, RawEntry) and e.type == "COLOR" else e for e in entries]
    at = next(i for i, e in enumerate(entries) if isinstance(e, RawEntry) and e.type == "BPMLOCK")
    entries = [*entries[:at], *extra, *entries[at:]]
    markers2 = serialize_markers2(entries, layout)
    assert markers2 != serialize_markers2(entries), "the re-encoding must really differ from Serato's layout"
    sf.set_geobs(path, {MARKERS_V1: serialize_markers_v1(sf.markers_v1_for(entries)), MARKERS2: markers2})
    if id3v1_title is not None:
        sf.set_id3v1(path, title=id3v1_title)


def replace_in_place(path: Path, desc: str, data: bytes) -> None:
    """Swap one GEOB frame's data of an ID3v2.3 tag at byte level, keeping every other byte, the frame's
    place and the tag size, as well as the file's mtime (independent of tagwrite; must fit the padding)."""
    stat = os.stat(path)
    raw = path.read_bytes()
    assert raw[3] == 3
    size = sum((b & 0x7F) << (7 * (3 - i)) for i, b in enumerate(raw[6:10]))
    frames, pos = [], 10
    while pos + 10 <= 10 + size and raw[pos]:
        length = struct.unpack(">I", raw[pos + 4 : pos + 8])[0]
        frame = raw[pos : pos + 10 + length]
        if frame[:4] == b"GEOB" and frame[11:].split(b"\x00", 3)[2].decode("latin-1") == desc:
            marker = desc.encode("latin-1") + b"\x00"
            body = frame[10 : frame.index(marker, 11) + len(marker)] + data
            frame = b"GEOB" + struct.pack(">I", len(body)) + frame[8:10] + body
        frames.append(frame)
        pos += 10 + length
    body = b"".join(frames)
    assert len(body) <= size
    path.write_bytes(raw[:10] + body.ljust(size, b"\x00") + raw[10 + size :])
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert read_geobs(path)[desc] == data


def cues_of(raw: bytes | None) -> tuple[CueEntry, ...]:
    return () if raw is None else tuple(e for e in parse_markers2(raw) if isinstance(e, CueEntry))


def others_of(raw: bytes) -> list[RawEntry]:
    return [e for e in parse_markers2(raw) if isinstance(e, RawEntry)]


def state(path: Path) -> tuple[bytes, int]:
    return path.read_bytes(), os.stat(path).st_mtime_ns


def check_oracle(path: Path, cues: tuple[CueEntry, ...], *, loops: int, color: bytes) -> None:
    """serato_tools (test oracle only) reads the same cues, the loops and the track colour."""
    v2 = pytest.importorskip("serato_tools.track_cues_v2").TrackCuesV2
    entries = v2(str(path)).entries
    theirs = [(e.index, e.position, e.color, e.name) for e in entries if isinstance(e, v2.CueEntry)]
    assert theirs == [(c.index, c.position_ms, bytes(c.color), c.name) for c in cues]
    assert sum(isinstance(e, v2.LoopEntry) for e in entries) == loops
    assert [e.color for e in entries if isinstance(e, v2.ColorEntry)] == [color]


# ----------------------------------------------------------------------------- strict


OLD_NS = 1_577_836_800 * 10**9  # 2020-01-01: a reset of the modification time would be visible


def test_strict_restore_is_byte_identical_with_mtime_back(serato_mp3, tmp_path):
    path = serato_mp3("musik/A.mp3", seconds=SECONDS, cues=OLD_CUES, id3v1=True)
    os.utime(path, ns=(OLD_NS, OLD_NS))
    before = path.read_bytes()
    record = apply_write(plan_write(path, TOOL_CUES, replace_existing=True), tmp_path / "backups")
    assert os.stat(path).st_mtime_ns != OLD_NS
    journal = SpyJournal()
    result = restore_tolerant(record, journal=journal)
    assert result == RestoreResult(True, RESTORE_STRICT, ())
    assert path.read_bytes() == before and os.stat(path).st_mtime_ns == OLD_NS
    assert journal.calls == [(record, RESTORE_STRICT, ())]


def test_strict_restore_reports_other_tag_changes_like_restore(written):
    w = written(id3v1=False)
    tags = ID3(w.path)
    tags["TIT2"].text = ["anderer Titel"]
    tags.save(w.path, v1=0, v2_version=3)  # the tag has no date frames, so mutagen's v2.4 upgrade changes nothing
    result = restore_tolerant(w.record)
    assert (result.identical, result.mode) == (False, RESTORE_STRICT)
    assert cues_of(read_geobs(w.path)[MARKERS2]) == w.old_cues()


# ----------------------------------------------------------------------------- cue level after a Serato re-save


@pytest.mark.parametrize("fmt", ["v3", "v2"])
@pytest.mark.parametrize("old", [(), OLD_CUES], ids=["ohne-alte-cues", "mit-alten-cues"])
def test_cue_level_restore_after_a_serato_resave(written, fmt, old):
    """Serato re-saved: ID3v1 rewritten, Markers2 re-encoded (padded base64), COLOR changed, a LOOP added.
    The undo removes exactly the tool cues, brings the old ones back and keeps colour, loop and ID3v1."""
    w = written(fmt=fmt, cues=old)
    serato_resave(w.path)
    resaved = w.path.read_bytes()
    journal = SpyJournal()
    result = restore_tolerant(w.record, journal=journal)

    assert (result.identical, result.mode) == (False, RESTORE_CUE_LEVEL)
    assert result.kept == (KEPT_TRACK_COLOR, KEPT_LOOPS, KEPT_LAYOUT, KEPT_ID3V1)
    assert journal.calls == [(w.record, RESTORE_CUE_LEVEL, result.kept)]
    geobs = read_geobs(w.path)
    old_cues = sf.cue_entries(old)
    assert cues_of(geobs[MARKERS2]) == old_cues
    assert others_of(geobs[MARKERS2]) == [sf.PINK, LOOP, sf.BPMLOCK]
    v1 = parse_markers_v1(geobs[MARKERS_V1])
    expected_v1 = sf.markers_v1_for(sf.markers2_entries(old, LOOP, color=sf.PINK))
    assert v1 == expected_v1  # old cue slots, Serato's loop slot and track colour
    assert geobs[BEATGRID] == w.plan.beatgrid
    parts, resaved_parts, original = sf.file_parts(w.path), sf.split_file(resaved), sf.split_file(w.before)
    assert parts.audio == resaved_parts.audio == original.audio
    assert parts.id3v1 == resaved_parts.id3v1 != original.id3v1  # Serato's ID3v1 stays
    assert str(ID3(w.path)["TIT2"]) == sf.TITLE and str(ID3(w.path)["COMM::deu"]) == "Kommentar bleibt"
    check_oracle(w.path, old_cues, loops=1, color=b"\xff\x99\xff")

    with pytest.raises(AlreadyRestoredError):  # a second undo changes nothing
        restore_tolerant(w.record)


def test_cue_level_restore_of_a_reencoded_frame_is_byte_identical(written):
    """Serato only re-encoded Markers2 (same entries) in place: the undo gives the original bytes and mtime."""
    w = written(cues=OLD_CUES)
    mtime_before = json.loads(w.record.read_text(encoding="utf-8"))["mtime_ns_before"]
    replace_in_place(w.path, MARKERS2, serialize_markers2(parse_markers2(w.plan.new_markers2), PADDED))
    assert read_geobs(w.path)[MARKERS2] != w.plan.new_markers2
    with pytest.raises(RestoreConflictError):
        restore(w.record)  # the strict undo refuses the re-encoded frame
    result = restore_tolerant(w.record)
    assert result == RestoreResult(True, RESTORE_CUE_LEVEL, ())
    assert w.path.read_bytes() == w.before and os.stat(w.path).st_mtime_ns == mtime_before


@pytest.mark.parametrize("fmt", ["v3", "v2"])
def test_resave_case_only_id3v1_rewritten(written, fmt):
    """Markers byte for byte as written, only Serato's ID3v1 rewrite changed the strict digest (same size)."""
    w = written(fmt=fmt, cues=OLD_CUES)
    sf.set_id3v1(w.path, title="Some Title")
    assert sf.file_parts(w.path).id3v1 != sf.split_file(w.before).id3v1
    with pytest.raises(RestoreConflictError, match="Audio"):
        restore(w.record)  # the strict undo refuses this file
    result = restore_tolerant(w.record)
    assert result == RestoreResult(False, RESTORE_CUE_LEVEL, (KEPT_ID3V1,))
    assert {d: read_geobs(w.path).get(d) for d in MARKER_FRAMES} == w.plan.old_frames()  # the old bytes
    assert sf.file_parts(w.path).tag == sf.split_file(w.before).tag


def test_frames_the_write_created_are_removed_again(written):
    w = written(markers=False)  # Serato had only analysed the track: BeatGrid, no marker frames
    assert w.plan.old_frames() == {MARKERS_V1: None, MARKERS2: None}
    serato_resave(w.path, color=None, extra=())  # re-encoded only, ID3v1 rewritten
    result = restore_tolerant(w.record)
    assert result == RestoreResult(False, RESTORE_CUE_LEVEL, (KEPT_ID3V1,))
    geobs = read_geobs(w.path)
    assert MARKERS2 not in geobs and MARKERS_V1 not in geobs and geobs[BEATGRID] == w.plan.beatgrid
    assert sf.file_parts(w.path).audio == sf.split_file(w.before).audio


def test_frames_the_write_created_stay_when_serato_added_a_loop(written):
    w = written(markers=False)
    serato_resave(w.path, color=None)
    result = restore_tolerant(w.record)
    assert result.mode == RESTORE_CUE_LEVEL and result.kept == (KEPT_LOOPS, KEPT_LAYOUT, KEPT_ID3V1)
    geobs = read_geobs(w.path)
    assert cues_of(geobs[MARKERS2]) == () and others_of(geobs[MARKERS2]) == [sf.COLOR, LOOP, sf.BPMLOCK]
    v1 = parse_markers_v1(geobs[MARKERS_V1])
    assert v1.entries[:V1_CUE_SLOTS] == (EMPTY_CUE_SLOT,) * V1_CUE_SLOTS
    assert v1 == sf.markers_v1_for(sf.markers2_entries((), LOOP))
    check_oracle(w.path, (), loops=1, color=b"\xff\xff\xff")


def test_old_cues_only_in_markers_v1_come_back(written):
    """Before the write there was no Markers2 and the cues lived in Markers_ only (very old Serato)."""
    _, markers_v1 = sf.markers_frames(OLD_CUES)
    w = written(markers=False, markers_v1=markers_v1)
    sf.set_id3v1(w.path, title="neu")
    result = restore_tolerant(w.record)
    assert result == RestoreResult(False, RESTORE_CUE_LEVEL, (KEPT_ID3V1,))
    assert read_geobs(w.path).get(MARKERS2) is None and read_geobs(w.path)[MARKERS_V1] == markers_v1


def test_old_cues_only_in_markers_v1_are_not_hidden_behind_a_changed_markers2(written):
    _, markers_v1 = sf.markers_frames(OLD_CUES)
    w = written(markers=False, markers_v1=markers_v1)
    serato_resave(w.path, color=None)  # a loop was added: Markers2 would have to stay
    before = state(w.path)
    with pytest.raises(RestoreConflictError, match="Markers_"):
        restore_tolerant(w.record)
    assert state(w.path) == before


# ----------------------------------------------------------------------------- refusals


def _moved(cues):
    return [(cues[0][0] + 100, cues[0][1]), *cues[1:]]


@pytest.mark.parametrize(
    "edit",
    [
        lambda c: _moved(c),
        lambda c: [CueEntry(0, c[0][0], (0x00, 0xCC, 0x00), c[0][1]), *sf.cue_entries(c)[1:]],
        lambda c: [(c[0][0], "Drop"), *c[1:]],
        lambda c: c[:-1],
        lambda c: [*c, (sf.bar_ms(10), "")],
    ],
    ids=["verschoben", "umgefaerbt", "umbenannt", "einer-geloescht", "einer-dazu"],
)
@pytest.mark.parametrize("fmt", ["v3", "v2"])
def test_user_edits_of_the_cues_are_never_overwritten(written, edit, fmt):
    w = written(fmt=fmt, cues=OLD_CUES)
    sf.set_markers(w.path, cues=edit(TOOL_CUES))  # the user edited the tool's cues in Serato
    before = state(w.path)
    journal = SpyJournal()
    with pytest.raises(RestoreConflictError, match="Cues in Serato geändert – bleiben so") as conflict:
        restore_tolerant(w.record, journal=journal)
    assert not isinstance(conflict.value, AlreadyRestoredError)
    assert state(w.path) == before and journal.calls == []


def test_a_cue_changed_only_in_markers_v1_is_a_conflict(written):
    w = written()
    v1 = parse_markers_v1(read_geobs(w.path)[MARKERS_V1])
    moved = V1Entry(v1.entries[0].start_ms + 50, None, v1.entries[0].color, 1)
    changed = tagwrite.MarkersV1((moved, *v1.entries[1:]), v1.track_color)
    sf.set_geobs(w.path, {MARKERS_V1: serialize_markers_v1(changed)})
    before = state(w.path)
    with pytest.raises(RestoreConflictError, match="Cues in Serato"):
        restore_tolerant(w.record)
    assert state(w.path) == before


def test_all_tool_cues_deleted_counts_as_restored_when_there_were_none(written):
    w = written()
    sf.set_markers(w.path, cues=())
    before = state(w.path)
    with pytest.raises(AlreadyRestoredError):
        restore_tolerant(w.record)
    assert state(w.path) == before


def test_all_tool_cues_deleted_is_a_conflict_when_old_cues_existed(written):
    w = written(cues=OLD_CUES)
    sf.set_markers(w.path, cues=())
    with pytest.raises(RestoreConflictError) as conflict:
        restore_tolerant(w.record)
    assert not isinstance(conflict.value, AlreadyRestoredError)


def test_already_restored(written):
    w = written(cues=OLD_CUES)
    assert restore_tolerant(w.record).mode == RESTORE_STRICT
    before = state(w.path)
    journal = SpyJournal()
    with pytest.raises(AlreadyRestoredError):
        restore_tolerant(w.record, journal=journal)
    # the file stays untouched (mtime too); the journal hears "already", so a lost undo event is closed
    assert state(w.path) == before and journal.calls == [(w.record, tagwrite.RESTORE_ALREADY, ())]


@pytest.mark.parametrize("fmt", ["v3", "v2"])
def test_already_restored_after_an_id3v1_rewrite(written, fmt):
    """After the undo Serato rewrote ID3v1: a second undo still reports "already restored" (exit 0 in
    the CLI), for /2 records by the size rule with the old cues in place."""
    w = written(fmt=fmt, cues=OLD_CUES)
    assert restore(w.record) is True
    sf.set_id3v1(w.path, title="später")
    before = state(w.path)
    with pytest.raises(AlreadyRestoredError, match="schon wie vor"):
        restore_tolerant(w.record)
    assert state(w.path) == before


@pytest.mark.parametrize("fmt", ["v3", "v2"])
def test_a_second_cue_level_undo_is_already_restored(written, fmt):
    w = written(fmt=fmt, cues=OLD_CUES)
    serato_resave(w.path)
    assert restore_tolerant(w.record).mode == RESTORE_CUE_LEVEL
    before = state(w.path)
    with pytest.raises(AlreadyRestoredError):
        restore_tolerant(w.record)
    assert state(w.path) == before


@pytest.mark.parametrize("resaved", [False, True], ids=["marker-gleich", "serato-gespeichert"])
def test_other_audio_is_a_conflict(written, resaved):
    w = written()
    if resaved:
        serato_resave(w.path)
    sf.flip_audio_byte(w.path)
    before = state(w.path)
    with pytest.raises(RestoreConflictError, match="Audiodaten geändert") as conflict:
        restore_tolerant(w.record)
    assert not isinstance(conflict.value, AlreadyRestoredError)
    assert state(w.path) == before


def test_other_audio_is_a_conflict_after_the_undo_as_well(written):
    w = written(cues=OLD_CUES)
    assert restore(w.record) is True
    sf.flip_audio_byte(w.path)
    with pytest.raises(RestoreConflictError, match="Audiodaten geändert") as conflict:
        restore_tolerant(w.record)
    assert not isinstance(conflict.value, AlreadyRestoredError)


def test_v2_records_see_other_audio_only_by_its_size(written):
    """The known limit of the /2 rule (no tolerant digest): an audio change of the same size with the
    tool cues still in place is restored at cue level; a size change is a conflict."""
    w = written(fmt="v2")
    sf.flip_audio_byte(w.path)
    assert restore_tolerant(w.record) == RestoreResult(False, RESTORE_CUE_LEVEL, (KEPT_ID3V1,))
    w = written("B.mp3", fmt="v2")
    with open(w.path, "r+b") as fh:  # one byte more audio before the ID3v1 tag
        data = fh.read()
        fh.seek(0)
        fh.write(data[:-128] + b"\x00" + data[-128:])
    before = state(w.path)
    with pytest.raises(RestoreConflictError, match="Audiodaten geändert"):
        restore_tolerant(w.record)
    assert state(w.path) == before


def test_an_added_ape_tag_is_tolerated_with_v3_only(written, tmp_path):
    w = written(cues=OLD_CUES)
    v2_copy = tmp_path / "v2.json"
    shutil.copyfile(w.record, v2_copy)
    as_v2(v2_copy)
    sf.set_ape(w.path, {"Artist": "Jemand"})  # changes the size after the ID3v2 tag
    before = state(w.path)
    with pytest.raises(RestoreConflictError, match="Audiodaten"):
        restore_tolerant(v2_copy)
    assert state(w.path) == before
    result = restore_tolerant(w.record)
    assert result == RestoreResult(False, RESTORE_CUE_LEVEL, (KEPT_ID3V1,))
    assert sf.file_parts(w.path).ape and cues_of(read_geobs(w.path)[MARKERS2]) == w.old_cues()


def test_unreadable_markers_are_refused(written):
    w = written()
    sf.set_geobs(w.path, {MARKERS2: b"\x01\x01!!!"})
    before = state(w.path)
    with pytest.raises(TagWriteError, match="nicht lesbar"):
        restore_tolerant(w.record)
    assert state(w.path) == before


def test_a_failed_verification_of_a_cue_level_restore_is_rolled_back(written, monkeypatch):
    w = written(cues=OLD_CUES)
    serato_resave(w.path)
    resaved = w.path.read_bytes()
    real_replace = tagwrite._replace_file
    calls: list[int] = []

    def corrupt_first(target, content, file_state):
        calls.append(len(content))
        if len(calls) == 1:
            content = content[:-200] + bytes([content[-200] ^ 0x01]) + content[-199:]
        real_replace(target, content, file_state)

    monkeypatch.setattr(tagwrite, "_replace_file", corrupt_first)
    journal = SpyJournal()
    with pytest.raises(VerificationError):
        restore_tolerant(w.record, journal=journal)
    assert len(calls) == 2 and w.path.read_bytes() == resaved and journal.calls == []


def test_the_restore_target_check_catches_a_wrong_result(written):
    """The pre-write self-check: a file holding the tool cues does not pass as restored."""
    w = written(cues=OLD_CUES)
    serato_resave(w.path)
    tag = tagwrite._load_tag(w.path.read_bytes())
    record = tagwrite._BackupRecord.load(w.record)
    target = tagwrite._cue_level_target(record, tag, w.path.read_bytes()[tag.end :])
    assert target.problem(w.path.read_bytes()) is not None
    assert target.frames[MARKERS2] is not None and cues_of(target.frames[MARKERS2]) == w.old_cues()


# ----------------------------------------------------------------------------- real backup records (copies only)


def _record_cue(cue: dict) -> CueEntry:
    color = bytes.fromhex(cue["color"])
    return CueEntry(cue["slot"], cue["pos_ms"], (color[0], color[1], color[2]), cue["name"])


def _v1_slots(raw: bytes | None) -> tuple[V1Entry, ...]:
    if raw is None:
        return (EMPTY_CUE_SLOT,) * V1_CUE_SLOTS
    return tuple(e if e.start_ms is not None else EMPTY_CUE_SLOT for e in parse_markers_v1(raw).entries[:V1_CUE_SLOTS])


def expected_outcome(data: dict, raw: bytes, geobs: dict[str, bytes]) -> str:
    """The outcome the rules give for a record and the current file bytes (independent of tagwrite)."""
    after = raw[sf.id3v2_end(raw) :]
    strict = (len(after), hashlib.sha256(after).hexdigest()) == (data["audio"]["size"], data["audio"]["sha256"])
    frames = {desc: {k: None if v is None else base64.b64decode(v) for k, v in data["frames"][desc].items()}
              for desc in MARKER_FRAMES}
    now = {desc: geobs.get(desc) for desc in MARKER_FRAMES}
    if now == {desc: frames[desc]["new"] for desc in MARKER_FRAMES} and strict:
        return "strict"
    cues = tuple(_record_cue(c) for c in data["cues"])
    tool = (now[MARKERS2] is not None and now[MARKERS_V1] is not None and cues_of(now[MARKERS2]) == cues
            and _v1_slots(now[MARKERS_V1]) == sf.markers_v1_for(list(cues)).entries[:V1_CUE_SLOTS])
    old = {desc: frames[desc]["old"] for desc in MARKER_FRAMES}
    old_there = (not tool and cues_of(now[MARKERS2]) == cues_of(old[MARKERS2])
                 and _v1_slots(now[MARKERS_V1]) == _v1_slots(old[MARKERS_V1]))
    if "audio_tolerant" in data:
        parts = sf.split_file(raw)
        same_audio = strict or {"size": len(parts.audio), "sha256": parts.audio_sha256()} == data["audio_tolerant"]
    else:
        same_audio = strict or (len(after) == data["audio"]["size"] and (tool or old_there))
    if not same_audio:
        return "conflict"
    return "cue_level" if tool else "already" if old_there else "conflict"


REAL_RECORDS = {
    "bibliothek": BACKUPS_DIR,
    "demo": PROJECT_ROOT / "demo" / "_sicherung",
}


@pytest.mark.library
@pytest.mark.parametrize("source", list(REAL_RECORDS))
def test_every_real_backup_record_restores_on_a_copy(library_root, tmp_path, source):
    """Each record of the real write runs against a copy of its file: strict, cue level (Serato rewrote
    ID3v1) or already restored, exactly as the specification's rules say; the originals stay unchanged."""
    record_files = sorted(REAL_RECORDS[source].glob("*/*.json"))
    if not record_files:
        pytest.skip(f"no backup records in {REAL_RECORDS[source]}")
    originals = {}
    counts: dict[str, int] = {}
    mismatches = []
    for i, record_file in enumerate(record_files):
        data = json.loads(record_file.read_text(encoding="utf-8"))
        original = Path(data["path"])
        if not original.exists():
            counts["fehlt"] = counts.get("fehlt", 0) + 1
            continue
        originals[original] = (os.stat(original).st_size, os.stat(original).st_mtime_ns)
        copy = tmp_path / "copies" / f"{i:03d}.mp3"
        copy.parent.mkdir(exist_ok=True)
        shutil.copyfile(original, copy)
        copy_record = tmp_path / "records" / record_file.name
        copy_record.parent.mkdir(exist_ok=True)
        copy_record.write_text(json.dumps({**data, "path": str(copy.resolve())}), encoding="utf-8")
        raw = copy.read_bytes()
        expected = expected_outcome(data, raw, read_geobs(copy))
        audio = sf.split_file(raw).audio_sha256()
        journal = SpyJournal()
        try:
            result = restore_tolerant(copy_record, journal=journal)
            outcome = result.mode
        except AlreadyRestoredError:
            outcome = "already"
        except RestoreConflictError:
            outcome = "conflict"
        counts[outcome] = counts.get(outcome, 0) + 1
        if outcome != expected:
            mismatches.append((original.name, expected, outcome))
        if outcome in (RESTORE_STRICT, RESTORE_CUE_LEVEL):
            old2 = data["frames"][MARKERS2]["old"]
            assert sf.read_cues(copy) == cues_of(None if old2 is None else base64.b64decode(old2)), original
            restored = copy.read_bytes()
            assert result.identical == (hashlib.sha256(restored).hexdigest() == data["sha256_before"]), original
            assert sf.split_file(restored).audio_sha256() == audio, original
            assert journal.calls == [(copy_record, outcome, result.kept)]
            if outcome == RESTORE_STRICT:
                assert result.kept == ()
        elif outcome == "already":  # recorded too, so an undo whose own event was lost is closed
            assert journal.calls == [(copy_record, tagwrite.RESTORE_ALREADY, ())]
        else:
            assert journal.calls == []
        copy.unlink()
    print(f"\n{source}: {len(record_files)} Sicherungen: {dict(sorted(counts.items()))}")
    assert mismatches == []
    assert {p: (os.stat(p).st_size, os.stat(p).st_mtime_ns) for p in originals} == originals
    assert counts.get(RESTORE_STRICT, 0) + counts.get(RESTORE_CUE_LEVEL, 0) > 0
