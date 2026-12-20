"""Byte-exact codec for the Serato GEOB frames of MP3 ID3 tags.

Frames, keyed by GEOB description:
    "Serato BeatGrid" -> BeatGrid                  parse_beatgrid / serialize_beatgrid
    "Serato Markers2" -> list[CueEntry | RawEntry]  parse_markers2 / serialize_markers2
    "Serato Markers_" -> MarkersV1                  parse_markers_v1 / serialize_markers_v1

parse -> serialize reproduces the original bytes. For Markers2 that needs the
Markers2Layout detected by markers2_layout(raw), because the library holds frames from
several writers; new content should be written with SERATO_LAYOUT.

The only I/O here is read_geobs, which opens files read-only. Malformed frames raise
SeratoTagError (a ValueError).
"""

import base64
import binascii
import os
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from mutagen.id3 import ID3, ID3NoHeaderError

BEATGRID = "Serato BeatGrid"
MARKERS2 = "Serato Markers2"
MARKERS_V1 = "Serato Markers_"

type RGB = tuple[int, int, int]

# Most common colour per hot cue slot 0..7 in the user's library (Serato DJ Pro defaults).
DEFAULT_CUE_COLORS: tuple[RGB, ...] = (
    (0xCC, 0x00, 0x00),
    (0xCC, 0x88, 0x00),
    (0x00, 0x00, 0xCC),
    (0xCC, 0xCC, 0x00),
    (0x00, 0xCC, 0x00),
    (0xCC, 0x00, 0xCC),
    (0x00, 0xCC, 0xCC),
    (0x88, 0x00, 0xCC),
)


class SeratoTagError(ValueError):
    """A Serato frame does not follow the expected layout."""


def read_geobs(path: str | Path) -> dict[str, bytes]:
    """Return all GEOB frames of a file's ID3 tag as {description: data} ({} without a tag)."""
    try:
        tags = ID3(os.fspath(path))
    except ID3NoHeaderError:
        return {}
    return geobs_from_tags(tags)


def geobs_from_tags(tags: ID3 | None) -> dict[str, bytes]:
    """GEOB frames of an already loaded ID3 tag (for example MP3(path).tags)."""
    if tags is None:
        return {}
    return {frame.desc: bytes(frame.data) for frame in tags.getall("GEOB")}


# --------------------------------------------------------------------------- BeatGrid

_BEATGRID_HEADER = b"\x01\x00"


@dataclass(frozen=True)
class BeatGrid:
    """Parsed "Serato BeatGrid" frame.

    positions_s: marker positions in seconds on Serato's timeline (float32 values).
    beats_to_next: beats from each non-terminal marker to the next (one fewer than markers).
    bpm: tempo of the terminal marker, valid from the last marker on; None without markers.
    footer: trailing byte of unknown meaning; None when the writer omitted it.
    """

    positions_s: tuple[float, ...]
    beats_to_next: tuple[int, ...]
    bpm: float | None
    footer: int | None = 0

    def __post_init__(self) -> None:
        if self.positions_s and len(self.beats_to_next) != len(self.positions_s) - 1:
            raise SeratoTagError("beats_to_next needs one value per non-terminal marker")
        if (self.bpm is None) != (not self.positions_s):
            raise SeratoTagError("bpm is required exactly when markers exist")


def parse_beatgrid(raw: bytes) -> BeatGrid:
    """Decode a "Serato BeatGrid" frame."""
    if raw[:2] != _BEATGRID_HEADER or len(raw) < 6:
        raise SeratoTagError("BeatGrid header missing")
    (count,) = struct.unpack_from(">I", raw, 2)
    body_end = 6 + 8 * count
    if not body_end <= len(raw) <= body_end + 1:
        raise SeratoTagError(f"BeatGrid size {len(raw)} does not fit {count} markers")
    positions: list[float] = []
    beats: list[int] = []
    bpm = None
    for i in range(count):
        offset = 6 + 8 * i
        positions.append(struct.unpack_from(">f", raw, offset)[0])
        if i < count - 1:
            beats.append(struct.unpack_from(">I", raw, offset + 4)[0])
        else:
            bpm = struct.unpack_from(">f", raw, offset + 4)[0]
    footer = raw[body_end] if len(raw) > body_end else None
    return BeatGrid(tuple(positions), tuple(beats), bpm, footer)


def serialize_beatgrid(grid: BeatGrid) -> bytes:
    """Encode a BeatGrid as a "Serato BeatGrid" frame."""
    parts = [_BEATGRID_HEADER, struct.pack(">I", len(grid.positions_s))]
    parts += [struct.pack(">fI", pos, beats) for pos, beats in zip(grid.positions_s, grid.beats_to_next)]
    if grid.positions_s:
        parts.append(struct.pack(">ff", grid.positions_s[-1], grid.bpm))
    if grid.footer is not None:
        parts.append(bytes([grid.footer]))
    return b"".join(parts)


# --------------------------------------------------------------------------- Markers2

_MARKERS2_HEADER = b"\x01\x01"
_LINE_LENGTH = 72


@dataclass(frozen=True)
class CueEntry:
    """A hot cue: slot index (0..7), position in milliseconds, RGB colour, name ("" if unnamed)."""

    index: int
    position_ms: int
    color: RGB
    name: str = ""


@dataclass(frozen=True)
class RawEntry:
    """Any non-CUE Markers2 entry (COLOR, BPMLOCK, LOOP, FLIP, ...) kept as opaque payload."""

    type: str
    payload: bytes


type Markers2Entry = CueEntry | RawEntry


@dataclass(frozen=True)
class Markers2Layout:
    """Writer-specific encoding of a Markers2 frame; the defaults are Serato DJ Pro's.

    end_marker: the 00 byte closing the entry list is part of the base64 data.
    padded_b64: standard base64 with "=" padding. Serato instead writes floor(4n/3)
        characters for n bytes, dropping the incomplete last sextet.
    final_newline: a line feed also follows a last line of exactly 72 characters.
    min_size: the frame is padded with 00 bytes up to this many bytes.
    """

    end_marker: bool = True
    padded_b64: bool = False
    final_newline: bool = True
    min_size: int = 470


SERATO_LAYOUT = Markers2Layout()


def parse_markers2(raw: bytes) -> list[Markers2Entry]:
    """Decode a "Serato Markers2" frame into its entries in stored order."""
    flat = _markers2_text(raw).replace(b"\n", b"")
    entries, _ = _parse_entry_list(_b64decode(flat))
    return entries


def markers2_layout(raw: bytes) -> Markers2Layout:
    """Detect the layout of raw, so serialize_markers2(parse_markers2(raw), layout) == raw."""
    text = _markers2_text(raw)
    flat = text.replace(b"\n", b"")
    _, has_end_marker = _parse_entry_list(_b64decode(flat))
    padded = b"=" in flat
    # Serato's truncation leaves two characters for a last group of two bytes, which
    # cannot carry the end marker; a complete entry list ending there still had one.
    end_marker = has_end_marker or (not padded and len(flat) % 4 == 2)
    full_last_line = bool(flat) and len(flat) % _LINE_LENGTH == 0
    final_newline = text.endswith(b"\n") if full_last_line else True
    return Markers2Layout(end_marker, padded, final_newline, len(raw))


def serialize_markers2(entries: Iterable[Markers2Entry], layout: Markers2Layout = SERATO_LAYOUT) -> bytes:
    """Encode entries as a "Serato Markers2" frame.

    Raises SeratoTagError when the layout cannot represent the entries losslessly (only
    possible for layouts without end marker and without padding).
    """
    entries = list(entries)
    data = _MARKERS2_HEADER + b"".join(map(_encode_entry, entries))
    if layout.end_marker:
        data += b"\x00"
    text = base64.b64encode(data)
    if not layout.padded_b64:
        text = text[: len(data) * 4 // 3]
    frame = (_MARKERS2_HEADER + _wrap_lines(text, layout.final_newline)).ljust(layout.min_size, b"\x00")
    try:
        lossless = parse_markers2(frame) == entries
    except SeratoTagError:
        lossless = False
    if not lossless:
        raise SeratoTagError("layout cannot encode these entries losslessly")
    return frame


def _markers2_text(raw: bytes) -> bytes:
    if raw[:2] != _MARKERS2_HEADER:
        raise SeratoTagError("Markers2 header missing")
    text, _, padding = raw[2:].partition(b"\x00")
    if any(padding):
        raise SeratoTagError("Markers2 holds data after the base64 text")
    return text


def _b64decode(flat: bytes) -> bytes:
    # One character in the last group only carries the 00 end marker; "A==" completes it.
    padding = b"A==" if len(flat) % 4 == 1 else b"=" * (-len(flat) % 4)
    try:
        return base64.b64decode(flat + padding, validate=True)
    except binascii.Error as exc:
        raise SeratoTagError(f"Markers2 base64 invalid: {exc}") from exc


def _wrap_lines(text: bytes, final_newline: bool) -> bytes:
    wrapped = b"\n".join(text[i : i + _LINE_LENGTH] for i in range(0, len(text), _LINE_LENGTH))
    if final_newline and text and len(text) % _LINE_LENGTH == 0:
        wrapped += b"\n"
    return wrapped


def _parse_entry_list(data: bytes) -> tuple[list[Markers2Entry], bool]:
    """Entries of the decoded data and whether the 00 end marker was present."""
    if data[:2] != _MARKERS2_HEADER:
        raise SeratoTagError("Markers2 payload header missing")
    entries: list[Markers2Entry] = []
    pos = 2
    while pos < len(data):
        name_end = data.find(b"\x00", pos)
        if name_end == pos:
            if pos + 1 != len(data):
                raise SeratoTagError("Markers2 data continues after the end marker")
            return entries, True
        if name_end < 0 or name_end + 5 > len(data):
            raise SeratoTagError("Markers2 entry header truncated")
        (length,) = struct.unpack_from(">I", data, name_end + 1)
        start = name_end + 5
        payload = data[start : start + length]
        if len(payload) != length:
            raise SeratoTagError("Markers2 entry payload truncated")
        entries.append(_decode_entry(_decode_text(data[pos:name_end], "ascii"), payload))
        pos = start + length
    return entries, False


def _decode_entry(entry_type: str, payload: bytes) -> Markers2Entry:
    if entry_type != "CUE":
        return RawEntry(entry_type, payload)
    name = payload[12:-1]
    if len(payload) < 13 or payload[0] or payload[6] or payload[10:12] != b"\0\0" or payload[-1] or 0 in name:
        raise SeratoTagError("CUE payload layout unexpected")
    color = (payload[7], payload[8], payload[9])
    return CueEntry(payload[1], int.from_bytes(payload[2:6], "big"), color, _decode_text(name, "utf-8"))


def _decode_text(raw: bytes, encoding: str) -> str:
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError as exc:
        raise SeratoTagError(f"Markers2 text is not {encoding}: {raw!r}") from exc


def _encode_entry(entry: Markers2Entry) -> bytes:
    if isinstance(entry, CueEntry):
        entry_type = "CUE"
        payload = struct.pack(">xBIx3B2x", entry.index, entry.position_ms, *entry.color)
        payload += entry.name.encode("utf-8") + b"\x00"
    else:
        entry_type, payload = entry.type, entry.payload
    return entry_type.encode("ascii") + b"\x00" + struct.pack(">I", len(payload)) + payload


# --------------------------------------------------------------------------- Markers_ (v1)

_V1_HEADER = b"\x02\x05"
_V1_ENTRY_SIZE = 22
_V1_SET = 0x00
_V1_UNSET = 0x7F
_V1_UNSET_POSITION = b"\x7f\x7f\x7f\x7f"
V1_CUE_SLOTS = 5
V1_LOOP_SLOTS = 9


@dataclass(frozen=True)
class V1Entry:
    """One slot of "Serato Markers_"; the first V1_CUE_SLOTS are hot cues, the rest loops.

    start_ms / end_ms: positions in milliseconds, None when unset (cues only use start);
        unset positions are always written as the 7f 7f 7f 7f filler.
    type: 0 empty cue slot, 1 hot cue, 3 loop slot (Serato also marks empty loop slots 3).
    reserved: 6 bytes of unknown meaning (always 00 7f 7f 7f 7f 7f in the files seen so far).
    """

    start_ms: int | None
    end_ms: int | None
    color: RGB
    type: int
    locked: bool = False
    reserved: bytes = b"\x00\x7f\x7f\x7f\x7f\x7f"


@dataclass(frozen=True)
class MarkersV1:
    """Parsed "Serato Markers_" frame: the slot entries and the track colour."""

    entries: tuple[V1Entry, ...]
    track_color: RGB


def parse_markers_v1(raw: bytes) -> MarkersV1:
    """Decode a "Serato Markers_" frame."""
    if raw[:2] != _V1_HEADER or len(raw) < 6:
        raise SeratoTagError("Markers_ header missing")
    (count,) = struct.unpack_from(">I", raw, 2)
    color_at = 6 + count * _V1_ENTRY_SIZE
    if len(raw) != color_at + 4:
        raise SeratoTagError(f"Markers_ size {len(raw)} does not fit {count} entries")
    entries = tuple(
        _decode_v1_entry(raw[6 + i * _V1_ENTRY_SIZE : 6 + (i + 1) * _V1_ENTRY_SIZE]) for i in range(count)
    )
    return MarkersV1(entries, _rgb(_unpack7(raw[color_at:])))


def serialize_markers_v1(markers: MarkersV1) -> bytes:
    """Encode a MarkersV1 as a "Serato Markers_" frame."""
    body = b"".join(map(_encode_v1_entry, markers.entries))
    return _V1_HEADER + struct.pack(">I", len(markers.entries)) + body + _pack7(_rgb_value(markers.track_color))


def _decode_v1_entry(raw: bytes) -> V1Entry:
    if raw[21] not in (0, 1):
        raise SeratoTagError("Markers_ lock flag unexpected")
    return V1Entry(
        start_ms=_decode_v1_position(raw[0], raw[1:5]),
        end_ms=_decode_v1_position(raw[5], raw[6:10]),
        color=_rgb(_unpack7(raw[16:20])),
        type=raw[20],
        locked=bool(raw[21]),
        reserved=bytes(raw[10:16]),
    )


def _encode_v1_entry(entry: V1Entry) -> bytes:
    return (
        _encode_v1_position(entry.start_ms)
        + _encode_v1_position(entry.end_ms)
        + entry.reserved
        + _pack7(_rgb_value(entry.color))
        + bytes([entry.type, int(entry.locked)])
    )


def _decode_v1_position(flag: int, packed: bytes) -> int | None:
    # Unset positions are normally filled with 7f 7f 7f 7f; one library file has other
    # bytes there, which are ignored like Serato ignores them (re-encoded as the filler).
    if flag == _V1_UNSET:
        return None
    if flag != _V1_SET:
        raise SeratoTagError("Markers_ position flag unexpected")
    return _unpack7(packed)


def _encode_v1_position(position_ms: int | None) -> bytes:
    if position_ms is None:
        return bytes([_V1_UNSET]) + _V1_UNSET_POSITION
    return bytes([_V1_SET]) + _pack7(position_ms)


def _unpack7(packed: bytes) -> int:
    """Serato's 7-bit packing: four bytes, seven payload bits each, most significant first."""
    if len(packed) != 4 or any(b & 0x80 for b in packed):
        raise SeratoTagError("7-bit packed value malformed")
    return packed[0] << 21 | packed[1] << 14 | packed[2] << 7 | packed[3]


def _pack7(value: int) -> bytes:
    if not 0 <= value < 1 << 28:
        raise SeratoTagError(f"value {value} does not fit 28 bits")
    return bytes([(value >> 21) & 0x7F, (value >> 14) & 0x7F, (value >> 7) & 0x7F, value & 0x7F])


def _rgb(value: int) -> RGB:
    if value >= 1 << 24:
        raise SeratoTagError("colour exceeds 24 bits")
    return (value >> 16, (value >> 8) & 0xFF, value & 0xFF)


def _rgb_value(color: RGB) -> int:
    r, g, b = color
    return r << 16 | g << 8 | b
