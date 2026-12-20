"""Track identity by audio content: strict and tolerant digests of an MP3 file (reads only).

    digests = file_digests(path)          # one streaming read of the file
    digests.strict                         # (size, sha256) of everything after the ID3v2 tag
    digests.tolerant                       # the same without trailing ID3v1 / APEv2 tags
    cache = DigestCache()                  # <state>/cache/digests.jsonl
    digests = cache.digests(path)          # computed only when size or mtime changed
    cache.save()

File layout (as Serato and most taggers leave it):

    ID3v2 tag | MPEG audio | [APEv2 tag] | [Lyrics3v2] | [ID3v1 tag]

strict is the digest autocue.tagwrite keeps in its plans and backup records: size and
SHA-256 of all bytes after the ID3v2 tag. Serato re-saves the ID3v1 tag at the end of a
file now and then (seen on a few library files), which changes strict but not
the song. tolerant therefore covers only the bytes between the end of the ID3v2 tag and the
start of the trailing tags: up to 8 of them are left out, in whatever order they follow
each other - ID3v1 tags ("TAG", 128 bytes), APEv2/APEv1 tags (a valid "APETAGEX" footer:
version 1000/2000, reserved bytes zero, its header where the size says when it announces
one) and Lyrics3v2 blocks ("LYRICSBEGIN" ... size, "LYRICS200"; seen in a few files).
Adding, changing or removing them keeps tolerant; one changed byte of the MPEG stream
changes both digests. Equal strict digests imply equal tolerant digests (tolerant is a
function of the bytes strict covers).

Limits: an ID3v1 tag has no checksum, so audio whose last 128 bytes happen to start with
"TAG" (about 1 file in 16 million) loses those bytes from tolerant. Other trailing
metadata - Lyrics3 v1, "TAG+" (extended ID3v1) and an ID3v2 tag appended at the end -
counts as audio: changing it looks like other audio.

The ID3v2 tag ends after its 10-byte header, the size of its header field and, for
ID3v2.4 with the footer flag, a 10-byte footer; a file without "ID3" at the start has no
tag (tag_size 0). Nothing here writes music files; DigestCache writes only its cache file.
"""

import errno
import hashlib
import json
import os
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from autocue import state
from autocue.surrogates import json_text

type AudioDigest = tuple[int, str]  # (size in bytes, SHA-256 hex)

CACHE_VERSION = 2  # of the lines in the digest cache; other versions are ignored (2: Lyrics3v2, strict APE)

_ID3V2_HEADER = 10
_ID3V2_FOOTER_FLAG = 0x10
_ID3V1_SIZE = 128
_ID3V1_MAGIC = b"TAG"
_APE_FOOTER_SIZE = 32
_APE_PREAMBLE = b"APETAGEX"
_APE_VERSIONS = (1000, 2000)
_APE_HAS_HEADER = 1 << 31
_APE_IS_HEADER = 1 << 29
_LYRICS3_BEGIN = b"LYRICSBEGIN"
_LYRICS3_END = b"LYRICS200"
_LYRICS3_SIZE_DIGITS = 6
_MAX_TRAILING_TAGS = 8  # more trailing tags than this are treated as audio
_CHUNK = 1 << 20
_READ_ATTEMPTS = 3

type _ReadAt = Callable[[int, int], bytes]  # (offset, length) -> bytes


@dataclass(frozen=True)
class FileDigests:
    """Both digests of one file and the file state they belong to.

    path: the resolved path as a string. tag_size: bytes of the ID3v2 tag at the start
    of the file, header (and footer) included, 0 without a tag; tagwrite's record field
    tag_size_before counts without the 10-byte header.
    """

    path: str
    size: int
    mtime_ns: int
    tag_size: int
    strict: AudioDigest
    tolerant: AudioDigest

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "size": self.size,
            "mtime_ns": self.mtime_ns,
            "tag_size": self.tag_size,
            "strict": digest_dict(self.strict),
            "tolerant": digest_dict(self.tolerant),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FileDigests":
        return cls(
            path=str(data["path"]),
            size=int(data["size"]),
            mtime_ns=int(data["mtime_ns"]),
            tag_size=int(data["tag_size"]),
            strict=digest_from_dict(data["strict"]),
            tolerant=digest_from_dict(data["tolerant"]),
        )


def digest_dict(digest: AudioDigest) -> dict:
    """The JSON form of a digest: {"size": ..., "sha256": ...} (as in tagwrite's backup records)."""
    return {"size": digest[0], "sha256": digest[1]}


def digest_from_dict(data: dict) -> AudioDigest:
    """A digest from its JSON form; ValueError/KeyError/TypeError for anything else."""
    size, sha256 = int(data["size"]), str(data["sha256"])
    if size < 0 or len(sha256) != 64:
        raise ValueError(f"kein Audio-Digest: {data!r}")
    return size, sha256


# --------------------------------------------------------------------------- bounds and digests


def audio_bounds(path: Path) -> tuple[int, int, int]:
    """(tag_end, audio_end, file_size): the audio lies in [tag_end, audio_end) (reads only)."""
    with Path(path).open("rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        return _bounds(fh, size)


def tolerant_digest_bytes(after_tag: bytes) -> AudioDigest:
    """The tolerant digest of the bytes after an ID3v2 tag (what tagwrite digests strictly)."""
    view = memoryview(after_tag)
    end = _trailing_start(lambda offset, length: bytes(view[offset : offset + length]), 0, len(view))
    return end, hashlib.sha256(view[:end]).hexdigest()


def file_digests(path: Path) -> FileDigests:
    """Strict and tolerant digest of path in one streaming read of the file.

    Raises OSError when the file cannot be read or keeps changing while it is read.
    """
    resolved = Path(path).resolve()
    for _ in range(_READ_ATTEMPTS):
        with resolved.open("rb") as fh:
            before = os.fstat(fh.fileno())
            tag_end, audio_end, size = _bounds(fh, before.st_size)
            digest = hashlib.sha256()
            fh.seek(tag_end)
            for chunk in _chunks(fh, audio_end - tag_end):
                digest.update(chunk)
            tolerant = (audio_end - tag_end, digest.copy().hexdigest())
            for chunk in _chunks(fh, size - audio_end):
                digest.update(chunk)
            after = os.fstat(fh.fileno())
        if (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns):
            strict = (size - tag_end, digest.hexdigest())
            return FileDigests(str(resolved), size, before.st_mtime_ns, tag_end, strict, tolerant)
    raise OSError(errno.EBUSY, "Datei ändert sich während des Lesens", str(resolved))


def _bounds(fh: BinaryIO, size: int) -> tuple[int, int, int]:
    def read_at(offset: int, length: int) -> bytes:
        fh.seek(offset)
        return fh.read(length)

    tag_end = min(_id3v2_end(read_at(0, _ID3V2_HEADER)), size)
    return tag_end, _trailing_start(read_at, tag_end, size), size


def _id3v2_end(header: bytes) -> int:
    """Bytes of the ID3v2 tag that starts with header (0 without a tag or with a malformed size field)."""
    if len(header) < _ID3V2_HEADER or header[:3] != b"ID3" or any(byte & 0x80 for byte in header[6:10]):
        return 0
    size = header[6] << 21 | header[7] << 14 | header[8] << 7 | header[9]
    footer = _ID3V2_HEADER if header[3] == 4 and header[5] & _ID3V2_FOOTER_FLAG else 0
    return _ID3V2_HEADER + size + footer


def _trailing_start(read_at: _ReadAt, start: int, end: int) -> int:
    """Where the trailing ID3v1 / APEv2 / Lyrics3v2 tags before end begin (end when there are none)."""
    for _ in range(_MAX_TRAILING_TAGS):
        # APE and Lyrics3 first: their magic, size field and start marker are the stronger signal
        size = _ape_size(read_at, start, end) or _lyrics3_size(read_at, start, end)
        if size:
            end -= size
        elif end - start >= _ID3V1_SIZE and read_at(end - _ID3V1_SIZE, len(_ID3V1_MAGIC)) == _ID3V1_MAGIC:
            end -= _ID3V1_SIZE
        else:
            break
    return end


def _ape_size(read_at: _ReadAt, start: int, end: int) -> int:
    """Bytes of an APEv2 (or APEv1) tag whose footer ends at end, 0 when there is none.

    The footer must be a real one: version 1000 or 2000, the reserved bytes zero, the
    "this is the header" flag clear, a size that fits; with the "has header" flag the
    header must stand where the size says.
    """
    if end - start < _APE_FOOTER_SIZE:
        return 0
    footer = read_at(end - _APE_FOOTER_SIZE, _APE_FOOTER_SIZE)
    if footer[:8] != _APE_PREAMBLE or footer[24:] != bytes(8):
        return 0
    version, size, _count, flags = struct.unpack("<IIII", footer[8:24])
    if version not in _APE_VERSIONS or flags & _APE_IS_HEADER:
        return 0
    has_header = bool(flags & _APE_HAS_HEADER)
    total = size + (_APE_FOOTER_SIZE if has_header else 0)
    if size < _APE_FOOTER_SIZE or total > end - start:
        return 0
    if has_header:
        header = read_at(end - total, _APE_FOOTER_SIZE)
        if header[:8] != _APE_PREAMBLE or header[24:] != bytes(8):
            return 0
        h_version, h_size, _h_count, h_flags = struct.unpack("<IIII", header[8:24])
        if (h_version, h_size) != (version, size) or not h_flags & _APE_IS_HEADER:
            return 0
    return total


def _lyrics3_size(read_at: _ReadAt, start: int, end: int) -> int:
    """Bytes of a Lyrics3 v2 block ("LYRICSBEGIN" ... 6-digit size, "LYRICS200") ending at end, 0 when none."""
    trailer = _LYRICS3_SIZE_DIGITS + len(_LYRICS3_END)
    if end - start < trailer + len(_LYRICS3_BEGIN):
        return 0
    tail = read_at(end - trailer, trailer)
    digits = tail[:_LYRICS3_SIZE_DIGITS]
    if tail[_LYRICS3_SIZE_DIGITS:] != _LYRICS3_END or not (digits.isdigit() and digits.isascii()):
        return 0
    size = int(digits)  # from "LYRICSBEGIN" up to the size field
    total = size + trailer
    if size < len(_LYRICS3_BEGIN) or total > end - start:
        return 0
    return total if read_at(end - total, len(_LYRICS3_BEGIN)) == _LYRICS3_BEGIN else 0


def _chunks(fh: BinaryIO, length: int) -> Iterator[bytes]:
    while length > 0:
        chunk = fh.read(min(_CHUNK, length))
        if not chunk:
            raise OSError(errno.EIO, "Datei endet früher als erwartet", getattr(fh, "name", None))
        length -= len(chunk)
        yield chunk


# --------------------------------------------------------------------------- cache


class DigestCache:
    """File digests remembered by path, size and mtime (JSON lines, default <state>/cache/digests.jsonl).

    get() returns a remembered entry only while the file still has the size and mtime it
    had when it was digested; digests() computes and remembers otherwise. save() merges
    the entries into the cache file (temporary file + os.replace), so two processes lose
    at most each other's newest entries, which are then computed again. Unreadable cache
    lines are ignored.
    """

    def __init__(self, path: Path | None = None, *, retried: state.Retried | None = None) -> None:
        self.path = Path(path) if path is not None else state.digest_cache_path()
        self.retried = retried  # given (the training run): save() replaces the file patiently
        self._entries: dict[str, FileDigests] = _read_cache(self.path)
        self._new: dict[str, FileDigests] = {}

    def get(self, path: str | Path) -> FileDigests | None:
        resolved = Path(path).resolve()
        try:
            stat = os.stat(resolved)
        except OSError:
            return None
        cached = self._entries.get(_cache_key(resolved))
        if cached is not None and (cached.size, cached.mtime_ns) == (stat.st_size, stat.st_mtime_ns):
            return cached
        return None

    def digests(self, path: str | Path) -> FileDigests:
        cached = self.get(path)
        if cached is not None:
            return cached
        computed = file_digests(Path(path))
        key = _cache_key(Path(computed.path))
        self._entries[key] = self._new[key] = computed
        return computed

    def save(self) -> None:
        """Write the cache file when something was computed since the last save."""
        if not self._new:
            return
        merged = {**_read_cache(self.path), **self._new}
        with state.atomic_writer(self.path, patient=self.retried is not None, retried=self.retried) as fh:
            for key, entry in merged.items():
                fh.write(json_text({"v": CACHE_VERSION, "key": key, **entry.to_dict()}) + "\n")  # see surrogates
        self._entries = {**merged, **self._entries}
        self._new = {}


def _cache_key(resolved: Path) -> str:
    return os.path.normcase(str(resolved))


def _read_cache(path: Path) -> dict[str, FileDigests]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # a missing or broken cache only costs recomputation
        return {}
    entries = {}
    for line in text.split("\n"):
        try:
            data = json.loads(line)
            if data.get("v") == CACHE_VERSION:
                entries[str(data["key"])] = FileDigests.from_dict(data)
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return entries
