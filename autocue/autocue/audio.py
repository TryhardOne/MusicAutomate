"""Audio decoding and MP3 header inspection (files are only read).

    y = decode(path)          # mono float32 at SR Hz via an ffmpeg pipe
    header = mp3_header(path)  # first MPEG frame: Xing/Info/VBRI tag, LAME encoder delay

ffmpeg decodes gaplessly: it drops the Xing/Info/VBRI frame and, for a LAME tag whose
encoder string starts with LAME, Lavf or Lavc, also the encoder delay plus the decoder
delay. Serato keeps those samples, so its timeline runs ahead of the decoded audio by an
amount that depends on the header (Mp3Header.ffmpeg_dropped_samples; autocue.features
holds the measured lag).
"""

import os
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

SR = 22050

FFMPEG_DELAY_ENCODERS = ("LAME", "Lavf", "Lavc")  # LAME tags whose delay ffmpeg applies
MP3_DECODER_DELAY = 529  # samples; ffmpeg skips enc_delay + 528 + 1

_FFMPEG_TIMEOUT_S = 300
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class AudioError(RuntimeError):
    """A file could not be decoded or holds no MPEG audio frame."""


def decode(path: str | Path, sr: int = SR) -> NDArray[np.float32]:
    """Decode the first audio stream of a file to mono float32 at sr Hz."""
    cmd = [
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-i", os.fspath(path),
        "-map", "0:a:0", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=_FFMPEG_TIMEOUT_S, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise AudioError(f"ffmpeg nach {_FFMPEG_TIMEOUT_S} s abgebrochen") from exc
    if proc.returncode != 0:
        raise AudioError(f"ffmpeg-Fehler (Exit-Code {proc.returncode}): {_tail(proc.stderr)}")
    samples = np.frombuffer(proc.stdout, dtype="<f4")
    if samples.size == 0:
        raise AudioError(f"ffmpeg lieferte keine Samples: {_tail(proc.stderr)}")
    return samples.astype(np.float32, copy=False)


@dataclass(frozen=True)
class Mp3Header:
    """What the first MPEG audio frame of a file says about its timeline.

    info_tag is "Xing", "Info", "VBRI" or None; encoder, enc_delay and enc_padding come
    from a LAME-style extension of a Xing/Info tag (None without one).
    """

    sample_rate: int
    samples_per_frame: int
    info_tag: str | None
    encoder: str | None
    enc_delay: int | None
    enc_padding: int | None

    @property
    def group(self) -> str:
        """Header type: "lame" (Xing/Info with LAME extension), "xing", "vbri" or "plain"."""
        if self.info_tag in ("Xing", "Info"):
            return "lame" if self.enc_delay is not None else "xing"
        return "vbri" if self.info_tag == "VBRI" else "plain"

    @property
    def ffmpeg_dropped_samples(self) -> int:
        """Samples at the start of the file that decode() drops but Serato's timeline keeps."""
        info_frame = self.samples_per_frame if self.info_tag else 0
        trims_delay = self.enc_delay is not None and (self.encoder or "")[:4] in FFMPEG_DELAY_ENCODERS
        return info_frame + (self.enc_delay + MP3_DECODER_DELAY if trims_delay else 0)


_MPEG1, _MPEG2, _MPEG25 = 3, 2, 0
_BITRATES_KBPS = {
    _MPEG1: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    _MPEG2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
_SAMPLE_RATES = {_MPEG1: (44100, 48000, 32000), _MPEG2: (22050, 24000, 16000), _MPEG25: (11025, 12000, 8000)}
_SCAN_BYTES = 1 << 18


@dataclass(frozen=True)
class _FrameHeader:
    version: int
    sample_rate: int
    length: int
    mono: bool

    @property
    def samples_per_frame(self) -> int:
        return 1152 if self.version == _MPEG1 else 576

    @property
    def side_info_size(self) -> int:
        if self.version == _MPEG1:
            return 17 if self.mono else 32
        return 9 if self.mono else 17


def mp3_header(path: str | Path) -> Mp3Header:
    """Parse the first Layer III frame after the ID3v2 tag(s) of an MP3 file."""
    with open(path, "rb") as fh:
        offset = _skip_id3v2(fh)
        fh.seek(offset)
        data = fh.read(_SCAN_BYTES)
    pos, frame = _first_frame(data)
    body = data[pos:pos + frame.length]
    info_tag, encoder, delay, padding = _parse_info_tag(body, frame)
    return Mp3Header(frame.sample_rate, frame.samples_per_frame, info_tag, encoder, delay, padding)


def _skip_id3v2(fh) -> int:
    offset = 0
    while True:
        fh.seek(offset)
        head = fh.read(10)
        if len(head) < 10 or head[:3] != b"ID3":
            return offset
        size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
        offset += 10 + size + (10 if head[5] & 0x10 else 0)


def _frame_header(data: bytes, pos: int) -> _FrameHeader | None:
    if pos + 4 > len(data) or data[pos] != 0xFF or data[pos + 1] & 0xE0 != 0xE0:
        return None
    version = (data[pos + 1] >> 3) & 0x03
    layer = (data[pos + 1] >> 1) & 0x03
    bitrate_index = data[pos + 2] >> 4
    sr_index = (data[pos + 2] >> 2) & 0x03
    if version == 1 or layer != 1 or bitrate_index in (0, 15) or sr_index == 3:
        return None
    sample_rate = _SAMPLE_RATES[version][sr_index]
    bitrate = _BITRATES_KBPS[_MPEG1 if version == _MPEG1 else _MPEG2][bitrate_index] * 1000
    padding = (data[pos + 2] >> 1) & 0x01
    coefficient = 144 if version == _MPEG1 else 72
    return _FrameHeader(version, sample_rate, coefficient * bitrate // sample_rate + padding, data[pos + 3] >> 6 == 3)


def _first_frame(data: bytes) -> tuple[int, _FrameHeader]:
    """First frame header that is followed by a matching second one (rejects false syncs)."""
    pos = data.find(b"\xff")
    while pos != -1:
        frame = _frame_header(data, pos)
        if frame is not None:
            following = _frame_header(data, pos + frame.length)
            if following is not None and (following.version, following.sample_rate) == (frame.version, frame.sample_rate):
                return pos, frame
        pos = data.find(b"\xff", pos + 1)
    raise AudioError("kein MPEG-Layer-III-Frame gefunden")


def _parse_info_tag(body: bytes, frame: _FrameHeader) -> tuple[str | None, str | None, int | None, int | None]:
    xing_at = 4 + frame.side_info_size
    tag = body[xing_at:xing_at + 4]
    if tag in (b"Xing", b"Info"):
        flags = struct.unpack(">I", body[xing_at + 4:xing_at + 8])[0]
        # Optional fields: frame count, byte count, 100-byte TOC, quality.
        lame_at = xing_at + 8 + 4 * bool(flags & 1) + 4 * bool(flags & 2) + 100 * bool(flags & 4) + 4 * bool(flags & 8)
        encoder, delay, padding = _parse_lame_extension(body[lame_at:lame_at + 36])
        return tag.decode("ascii"), encoder, delay, padding
    if body[36:40] == b"VBRI":
        return "VBRI", None, None, None
    return None, None, None, None


def _parse_lame_extension(ext: bytes) -> tuple[str | None, int | None, int | None]:
    if len(ext) < 24 or not ext[:4].isalpha():
        return None, None, None
    encoder = ext[:9].split(b"\x00")[0].decode("ascii", "replace").strip()
    packed = int.from_bytes(ext[21:24], "big")
    return encoder, packed >> 12, packed & 0xFFF


def _tail(stderr: bytes, limit: int = 300) -> str:
    return stderr.decode("utf-8", "replace").strip()[-limit:] or "(keine Meldung)"
