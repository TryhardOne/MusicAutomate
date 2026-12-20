"""Builders for tagged MP3 copies with Serato frames, shared by the tests (`import serato_fixtures`).

Everything here works on files under pytest's tmp_path; nothing reads or writes the music
library. File layout as Serato and most taggers leave it:

    ID3v2 tag | MPEG audio | [APEv2 tag] | [ID3v1 tag]

ID3v1, APEv2 and the file splitting are built byte by byte here, independently of autocue,
so tests can check autocue's readers (tagwrite, audio_identity) against them; every builder
cross-checks its output with mutagen. The Serato frames are encoded with
autocue.serato_tags, whose byte-exactness test_serato_tags pins against the real library.
The ID3v2 tag itself is rendered by mutagen, as in test_tagwrite.

    path = write_tagged(source, tmp_path / "Library/Techno/A - B.mp3",
                        cues=[(bar_ms(4), ""), (bar_ms(20), "last 32")], id3v1=True)
    set_markers(path, cues=[(bar_ms(8), "")])   # the user moved the cues in Serato
    set_id3v1(path, title="neu")                # Serato re-saved only the ID3v1 tag
    flip_audio_byte(path)                       # a different song under the same name

The conftest fixtures serato_mp3 (write_tagged under tmp_path) and silent_mp3_of (silent
sources of any length) wrap these. The test grid: one marker at 0.05 s, 150 bpm, so bar b
starts at 0.05 + 1.6 * b seconds (bar_ms).
"""

import hashlib
import struct
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mutagen.apev2 import APEv2
from mutagen.id3 import COMM, GEOB, ID3, TIT2, TPE1, Frame, ParseID3v1

from autocue.grid import Grid
from autocue.serato_tags import (
    BEATGRID,
    DEFAULT_CUE_COLORS,
    MARKERS2,
    MARKERS_V1,
    V1_CUE_SLOTS,
    V1_LOOP_SLOTS,
    BeatGrid,
    CueEntry,
    Markers2Entry,
    MarkersV1,
    RawEntry,
    V1Entry,
    parse_beatgrid,
    parse_markers2,
    read_geobs,
    serialize_beatgrid,
    serialize_markers2,
    serialize_markers_v1,
)

GRID_FIRST_S = 0.05
GRID_BPM = 150.0
BAR_S = 4 * 60 / GRID_BPM  # 1.6 s per bar

# Markers2 entries as Serato writes them: COLOR first, then the CUEs, LOOPs, BPMLOCK last.
COLOR = RawEntry("COLOR", b"\x00\xff\xff\xff")  # white: Serato's default track colour
PINK = RawEntry("COLOR", b"\x00\xff\x99\xff")
BPMLOCK = RawEntry("BPMLOCK", b"\x00")
BPMLOCK_ON = RawEntry("BPMLOCK", b"\x01")
# LOOP payload: 00, index, start ms, end ms, ff*4, 00, RGB, 00, locked, name, 00 (loop 1: 1.5-3.0 s, locked)
LOOP = RawEntry("LOOP", bytes.fromhex("0001000005dc00000bb8ffffffff0027aae10001") + "Schleife".encode() + b"\x00")

TITLE = "Prüfstück"
ARTIST = "autocue"
GEOB_MIME = "application/octet-stream"

_ID3V1_SIZE = 128
_APE_PREAMBLE = b"APETAGEX"
_APE_VERSION = 2000
_APE_HAS_HEADER = 1 << 31
_APE_IS_HEADER = 1 << 29
_V1_CUE, _V1_LOOP = 1, 3
_EMPTY_CUE_SLOT = V1Entry(None, None, (0, 0, 0), 0)
_EMPTY_LOOP_SLOT = V1Entry(None, None, (0, 0, 0), _V1_LOOP)

type CueSpec = int | tuple[int, str] | CueEntry
type FrameMap = Mapping[str, bytes | None]


# ----------------------------------------------------------------------------- grid and cues


def beatgrid_frame(first_s: float = GRID_FIRST_S, bpm: float = GRID_BPM) -> bytes:
    """A one-marker "Serato BeatGrid" frame: bar 0 starts at first_s, constant tempo bpm."""
    return serialize_beatgrid(BeatGrid((first_s,), (), bpm, 0))


GRID_RAW = beatgrid_frame()


def bar_ms(bar: int, grid: bytes = GRID_RAW) -> int:
    """Position in ms of bar line `bar` of a BeatGrid frame, rounded as autocue.decode rounds."""
    return round(float(Grid.from_beatgrid(parse_beatgrid(grid)).bar_time(bar)) * 1000.0)


def cue_entries(cues: Iterable[CueSpec]) -> tuple[CueEntry, ...]:
    """CUE entries for positions (ms), (ms, name) pairs or CueEntry objects (kept as they are).

    Positions and pairs get slot i (their place in cues) and Serato's default colour of
    that slot; do not mix them with CueEntry objects of other slots.
    """
    entries = []
    for slot, cue in enumerate(cues):
        if isinstance(cue, CueEntry):
            entries.append(cue)
        else:
            position, name = cue if isinstance(cue, tuple) else (cue, "")
            entries.append(CueEntry(slot, int(position), DEFAULT_CUE_COLORS[slot], name))
    return tuple(entries)


def markers2_entries(
    cues: Iterable[CueSpec] = (), *entries: RawEntry, color: RawEntry = COLOR, bpmlock: RawEntry = BPMLOCK
) -> list[Markers2Entry]:
    """The entries of a Markers2 frame in Serato's order: COLOR, CUEs, the extra entries, BPMLOCK."""
    return [color, *cue_entries(cues), *entries, bpmlock]


def markers_v1_for(entries: Sequence[Markers2Entry]) -> MarkersV1:
    """The "Serato Markers_" content Serato derives from Markers2 entries (5 cue slots, 9 loop slots, colour)."""
    cues = {entry.index: entry for entry in entries if isinstance(entry, CueEntry)}
    slots = [
        V1Entry(cue.position_ms, None, cue.color, _V1_CUE) if (cue := cues.get(slot)) else _EMPTY_CUE_SLOT
        for slot in range(V1_CUE_SLOTS)
    ]
    loops = [_EMPTY_LOOP_SLOT] * V1_LOOP_SLOTS
    color = (0xFF, 0xFF, 0xFF)
    for entry in entries:
        if isinstance(entry, RawEntry) and entry.type == "LOOP":
            p = entry.payload
            start, end = int.from_bytes(p[2:6], "big"), int.from_bytes(p[6:10], "big")
            loops[p[1]] = V1Entry(start, end, (p[15], p[16], p[17]), _V1_LOOP, locked=bool(p[19]))
        elif isinstance(entry, RawEntry) and entry.type == "COLOR":
            color = (entry.payload[1], entry.payload[2], entry.payload[3])
    return MarkersV1(tuple(slots + loops), color)


def markers_frames(
    cues: Iterable[CueSpec] = (),
    *entries: RawEntry,
    color: RawEntry = COLOR,
    bpmlock: RawEntry = BPMLOCK,
    v1_only: bool = False,
) -> tuple[bytes, bytes]:
    """(Markers2, Markers_) frame bytes as Serato writes them for these cues and extra entries.

    v1_only: the cues are only in Markers_ (as very old Serato versions kept them).
    """
    all_entries = markers2_entries(cues, *entries, color=color, bpmlock=bpmlock)
    markers2 = serialize_markers2([e for e in all_entries if not (v1_only and isinstance(e, CueEntry))])
    return markers2, serialize_markers_v1(markers_v1_for(all_entries))


# ----------------------------------------------------------------------------- whole files


def write_tagged(
    source: Path,
    target: Path,
    *,
    cues: Iterable[CueSpec] = (),
    entries: Sequence[RawEntry] = (),
    color: RawEntry = COLOR,
    bpmlock: RawEntry = BPMLOCK,
    markers: bool = True,
    v1_only: bool = False,
    markers2: bytes | None = None,
    markers_v1: bytes | None = None,
    beatgrid: bytes | None = GRID_RAW,
    version: int = 3,
    padding: int = 1024,
    title: str = TITLE,
    artist: str = ARTIST,
    frames: Sequence[Frame] = (),
    ape: Mapping[str, str] | None = None,
    id3v1: bool | Mapping[str, Any] = False,
) -> Path:
    """A copy of source's MPEG audio at target with a Serato-like ID3v2 tag; returns target.

    beatgrid: the "Serato BeatGrid" frame, None for a track Serato has not analysed.
    markers: write Markers2 and Markers_ built from cues, entries (after the cues), color
        and bpmlock (also without cues, as Serato does after analysing); markers2 /
        markers_v1 replace a built frame by raw bytes. markers=False writes only raw frames
        that are given.
    version: ID3v2.3 or 2.4; padding: bytes of padding in the tag.
    frames: further mutagen frames; ape: APEv2 items appended after the audio; id3v1:
        True or the fields of id3v1_tag for an ID3v1 tag at the very end.
    Any tags of source are dropped; only its MPEG audio is used.
    """
    built2, built1 = markers_frames(cues, *entries, color=color, bpmlock=bpmlock, v1_only=v1_only) if markers else (None, None)
    geobs = {
        BEATGRID: beatgrid,
        MARKERS_V1: markers_v1 if markers_v1 is not None else built1,
        MARKERS2: markers2 if markers2 is not None else built2,
    }
    tag = id3v2_tag(geobs, version=version, padding=padding, title=title, artist=artist, frames=frames)
    audio = split_file(Path(source).read_bytes()).audio
    trailing = (ape_tag(ape) if ape is not None else b"") + (id3v1_tag(**_v1_fields(id3v1)) if id3v1 else b"")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(tag + audio + trailing)
    _check_file(target, geobs, ape, id3v1)
    return target


def build_library(source: Path, root: Path, tracks: Mapping[str, Mapping[str, Any]]) -> dict[str, Path]:
    """Tagged copies under root, keyed by relative path ("Techno/A - B.mp3": write_tagged options)."""
    return {rel_path: write_tagged(source, Path(root) / rel_path, **options) for rel_path, options in tracks.items()}


def id3v2_tag(
    geobs: FrameMap,
    *,
    version: int = 3,
    padding: int = 1024,
    title: str = TITLE,
    artist: str = ARTIST,
    frames: Sequence[Frame] = (),
) -> bytes:
    """The bytes of an ID3v2 tag (rendered by mutagen) with title, artist, a comment and the given GEOBs."""
    tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(COMM(encoding=3, lang="deu", desc="", text="Kommentar bleibt"))
    _add_geobs(tags, geobs)
    for frame in frames:
        tags.add(frame)
    return _render(tags, version, padding)


def set_geobs(path: Path, frames: FrameMap, *, padding: int = 1024) -> None:
    """Replace (bytes) or remove (None) GEOB frames of path's ID3v2 tag, keeping its other frames.

    Only the ID3v2 tag is rewritten (same version); the audio and any APE/ID3v1 tags after
    it stay byte for byte.
    """
    path = Path(path)
    data = path.read_bytes()
    parts = split_file(data)
    tags = ID3(path, load_v1=False)
    for desc in frames:
        tags.delall(f"GEOB:{desc}")
    _add_geobs(tags, frames)
    new_tag = _render(tags, tags.version[1], padding)
    path.write_bytes(new_tag + data[len(parts.tag):])
    assert path.read_bytes()[id3v2_end(new_tag):] == data[len(parts.tag):], "bytes after the ID3v2 tag changed"
    geobs = read_geobs(path)
    for desc, frame in frames.items():
        assert geobs.get(desc) == frame, f"{desc} not as requested"


def set_markers(
    path: Path,
    cues: Iterable[CueSpec] = (),
    *entries: RawEntry,
    color: RawEntry = COLOR,
    bpmlock: RawEntry = BPMLOCK,
    v1_only: bool = False,
    padding: int = 1024,
) -> None:
    """Rewrite both marker frames for these cues, as Serato does after the user edited them.

    cues=() leaves frames without cues (the user deleted every cue). Everything after the
    ID3v2 tag stays byte for byte.
    """
    markers2, markers_v1 = markers_frames(cues, *entries, color=color, bpmlock=bpmlock, v1_only=v1_only)
    set_geobs(path, {MARKERS_V1: markers_v1, MARKERS2: markers2}, padding=padding)


def set_beatgrid(path: Path, frame: bytes | None, *, padding: int = 1024) -> None:
    """Replace (or with None remove) the BeatGrid frame, as a re-analysis in Serato would."""
    set_geobs(path, {BEATGRID: frame}, padding=padding)


def read_cues(path: Path) -> tuple[CueEntry, ...]:
    """The CUE entries of path's Markers2 frame (() without the frame)."""
    raw = read_geobs(path).get(MARKERS2)
    return () if raw is None else tuple(e for e in parse_markers2(raw) if isinstance(e, CueEntry))


@dataclass(frozen=True)
class FileParts:
    """An MP3 file split into its ID3v2 tag, MPEG audio, APEv2 tag and ID3v1 tag (b"" when absent)."""

    tag: bytes
    audio: bytes
    ape: bytes
    id3v1: bytes

    def audio_sha256(self) -> str:
        return hashlib.sha256(self.audio).hexdigest()


def id3v2_end(data: bytes) -> int:
    """Offset of the first byte after the ID3v2 tag at the start of data (0 without a tag)."""
    if data[:3] != b"ID3" or len(data) < 10:
        return 0
    size = sum((b & 0x7F) << (7 * (3 - i)) for i, b in enumerate(data[6:10]))
    footer = 10 if data[3] == 4 and data[5] & 0x10 else 0
    return 10 + size + footer


def split_file(data: bytes) -> FileParts:
    """Split file bytes into ID3v2 tag | audio | APEv2 | ID3v1 (independent of autocue)."""
    start = id3v2_end(data)
    end = len(data)
    id3v1 = b""
    if end - start >= _ID3V1_SIZE and data[end - _ID3V1_SIZE : end - _ID3V1_SIZE + 3] == b"TAG":
        id3v1, end = data[end - _ID3V1_SIZE : end], end - _ID3V1_SIZE
    ape = b""
    if end - start >= 32 and data[end - 32 : end - 24] == _APE_PREAMBLE:
        _, size, _, flags = struct.unpack("<IIII", data[end - 24 : end - 8])
        total = size + (32 if flags & _APE_HAS_HEADER else 0)
        if end - start >= total:
            ape, end = data[end - total : end], end - total
    return FileParts(data[:start], data[start:end], ape, id3v1)


def file_parts(path: Path) -> FileParts:
    return split_file(Path(path).read_bytes())


# ----------------------------------------------------------------------------- ID3v1 and APEv2


def id3v1_tag(
    *, title: str = TITLE, artist: str = ARTIST, album: str = "", year: str = "", comment: str = "", track: int = 0,
    genre: int = 255,
) -> bytes:
    """A 128-byte ID3v1 (v1.1 when track is set) tag; text in Latin-1, cut to the field sizes."""

    def text(value: str, size: int) -> bytes:
        return value.encode("latin-1", "replace")[:size].ljust(size, b"\x00")

    body = b"TAG" + text(title, 30) + text(artist, 30) + text(album, 30) + text(year, 4)
    body += text(comment, 28) + b"\x00" + bytes([track]) if track else text(comment, 30)
    return body + bytes([genre])


def ape_tag(items: Mapping[str, str], *, header: bool = True) -> bytes:
    """An APEv2 tag with UTF-8 text items: [header] items footer (32-byte header/footer).

    Keys are 2 to 255 printable ASCII characters (ValueError otherwise), as the format requires.
    """
    body = b""
    for key, value in items.items():
        if not (2 <= len(key) <= 255 and all(" " <= c <= "~" for c in key)):
            raise ValueError(f"ungültiger APEv2-Schlüssel: {key!r}")
        data = value.encode("utf-8")
        body += struct.pack("<II", len(data), 0) + key.encode("ascii") + b"\x00" + data
    size = len(body) + 32
    flags = _APE_HAS_HEADER if header else 0

    def frame(extra_flags: int) -> bytes:
        return _APE_PREAMBLE + struct.pack("<IIII", _APE_VERSION, size, len(items), flags | extra_flags) + b"\x00" * 8

    return (frame(_APE_IS_HEADER) if header else b"") + body + frame(0)


def set_id3v1(path: Path, **fields: Any) -> None:
    """Add or replace the ID3v1 tag at the end of path (fields of id3v1_tag)."""
    _rebuild(path, id3v1=id3v1_tag(**fields))


def strip_id3v1(path: Path) -> bool:
    """Remove the ID3v1 tag; False when there was none."""
    had = bool(file_parts(path).id3v1)
    _rebuild(path, id3v1=b"")
    return had


def set_ape(path: Path, items: Mapping[str, str] | None, *, header: bool = True) -> None:
    """Add or replace (with None remove) the APEv2 tag between the audio and an ID3v1 tag."""
    _rebuild(path, ape=b"" if items is None else ape_tag(items, header=header))


def flip_audio_byte(path: Path, offset: int | None = None) -> int:
    """Invert one byte of the MPEG audio (default: its middle byte); returns its offset in the file."""
    path = Path(path)
    data = bytearray(path.read_bytes())
    parts = split_file(bytes(data))
    inside = len(parts.audio) // 2 if offset is None else offset
    if not 0 <= inside < len(parts.audio):
        raise ValueError(f"offset {inside} outside the audio ({len(parts.audio)} bytes)")
    at = len(parts.tag) + inside
    data[at] ^= 0xFF
    path.write_bytes(bytes(data))
    return at


# ----------------------------------------------------------------------------- checks and snapshots


def snapshot(paths: Iterable[Path]) -> dict[Path, tuple[int, int, str]]:
    """(size, mtime_ns, sha256) per file, to assert that nothing was written."""
    result = {}
    for path in paths:
        path = Path(path)
        stat = path.stat()
        result[path] = (stat.st_size, stat.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def _add_geobs(tags: ID3, geobs: FrameMap) -> None:
    for desc, data in geobs.items():
        if data is not None:
            tags.add(GEOB(encoding=0, mime=GEOB_MIME, desc=desc, data=data))


def _render(tags: ID3, version: int, padding: int) -> bytes:
    """The ID3v2 tag bytes mutagen writes for tags (saved into an empty scratch file)."""
    with tempfile.TemporaryDirectory(prefix="autocue-tag-") as folder:
        scratch = Path(folder) / "tag.bin"
        scratch.write_bytes(b"")
        tags.save(scratch, v1=0, v2_version=version, padding=lambda info: padding)
        rendered = scratch.read_bytes()
    assert id3v2_end(rendered) == len(rendered), "mutagen wrote more than the tag"
    return rendered


def _rebuild(path: Path, *, ape: bytes | None = None, id3v1: bytes | None = None) -> None:
    path = Path(path)
    parts = file_parts(path)
    new_ape = parts.ape if ape is None else ape
    new_v1 = parts.id3v1 if id3v1 is None else id3v1
    path.write_bytes(parts.tag + parts.audio + new_ape + new_v1)
    after = file_parts(path)
    assert (after.tag, after.audio, after.ape, after.id3v1) == (parts.tag, parts.audio, new_ape, new_v1)


def _v1_fields(id3v1: bool | Mapping[str, Any]) -> dict[str, Any]:
    return dict(id3v1) if isinstance(id3v1, Mapping) else {}


def _check_file(path: Path, geobs: FrameMap, ape: Mapping[str, str] | None, id3v1: bool | Mapping[str, Any]) -> None:
    """Cross-check a built file with mutagen and the independent splitter."""
    found = read_geobs(path)
    for desc, data in geobs.items():
        assert found.get(desc) == data, f"{desc} not as requested"
    parts = file_parts(path)
    if ape is not None:
        read = {key.lower(): str(value) for key, value in APEv2(path).items()}
        assert read == {key.lower(): value for key, value in ape.items()}, "mutagen reads other APE items"
    else:
        assert not parts.ape
    if id3v1:
        frames = ParseID3v1(parts.id3v1)
        title = _v1_fields(id3v1).get("title", TITLE).encode("latin-1", "replace")[:30].decode("latin-1")
        assert frames is not None, "mutagen reads no ID3v1 tag"
        assert str(frames.get("TIT2", "")).strip("\x00 ") == title.strip("\x00 "), "mutagen reads another ID3v1 title"
    else:
        assert not parts.id3v1
