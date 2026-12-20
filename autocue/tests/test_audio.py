import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from mutagen.id3 import APIC, ID3, TIT2

from autocue.audio import MP3_DECODER_DELAY, SR, AudioError, Mp3Header, decode, mp3_header

SOURCE_SR = 44100
CLICK_AT_S = 1.0


@pytest.fixture(scope="module")
def click_wav(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """3 s of stereo silence at 44.1 kHz with one click at CLICK_AT_S."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    y = np.zeros((3 * SOURCE_SR, 2), np.float32)
    y[int(CLICK_AT_S * SOURCE_SR)] = 0.9
    path = tmp_path_factory.mktemp("click") / "click.wav"
    sf.write(path, y, SOURCE_SR, subtype="FLOAT")
    return path


def encode(wav: Path, out: Path, *options: str) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-codec:a", "libmp3lame", "-b:a", "192k", *options, str(out)],
        check=True,
    )
    return out


@pytest.fixture(scope="module")
def lame_mp3(click_wav: Path) -> Path:
    return encode(click_wav, click_wav.with_name("lame.mp3"), "-write_xing", "1")


@pytest.fixture(scope="module")
def plain_mp3(click_wav: Path) -> Path:
    return encode(click_wav, click_wav.with_name("plain.mp3"), "-write_xing", "0")


def click_time(y: np.ndarray) -> float:
    return int(np.argmax(np.abs(y))) / SR


def test_decode_is_mono_float32_at_22050(lame_mp3):
    y = decode(lame_mp3)
    assert y.dtype == np.float32 and y.ndim == 1
    assert len(y) == 3 * SR  # gapless: exactly the source length


def test_lame_tag_file_decodes_on_the_source_timeline(lame_mp3):
    header = mp3_header(lame_mp3)
    assert (header.group, header.info_tag, header.enc_delay) == ("lame", "Info", 576)
    assert header.encoder.startswith("Lavc")
    assert header.ffmpeg_dropped_samples == 1152 + 576 + MP3_DECODER_DELAY
    assert click_time(decode(lame_mp3)) == pytest.approx(CLICK_AT_S, abs=1 / SR)


def test_file_without_info_frame_keeps_the_codec_delay(plain_mp3):
    header = mp3_header(plain_mp3)
    assert header == Mp3Header(SOURCE_SR, 1152, None, None, None, None)
    assert (header.group, header.ffmpeg_dropped_samples) == ("plain", 0)
    delay = (576 + MP3_DECODER_DELAY) / SOURCE_SR
    assert click_time(decode(plain_mp3)) == pytest.approx(CLICK_AT_S + delay, abs=1 / SR)


def _first_frame_offset(data: bytes) -> int:
    return data.index(b"\xff\xfb")


def test_lame_tags_that_ffmpeg_ignores(lame_mp3, tmp_path):
    data = bytearray(lame_mp3.read_bytes())
    start = _first_frame_offset(data)
    lame_at = data.index(b"Lavc", start)
    data[lame_at:lame_at + 4] = b"Lame"  # ffmpeg only trusts LAME / Lavf / Lavc
    path = tmp_path / "lame_lowercase.mp3"
    path.write_bytes(data)
    header = mp3_header(path)
    assert (header.group, header.encoder[:4], header.ffmpeg_dropped_samples) == ("lame", "Lame", 1152)
    data[lame_at:lame_at + 36] = bytes(36)  # Info tag without LAME extension
    path.write_bytes(data)
    header = mp3_header(path)
    assert (header.group, header.enc_delay, header.ffmpeg_dropped_samples) == ("xing", None, 1152)


def test_vbri_tag(lame_mp3, tmp_path):
    data = bytearray(lame_mp3.read_bytes())
    start = _first_frame_offset(data)
    data[start + 36:start + 40] = b"VBRI"  # MPEG-1 stereo: Info tag sits at the same offset
    path = tmp_path / "vbri.mp3"
    path.write_bytes(data)
    header = mp3_header(path)
    assert (header.group, header.info_tag, header.ffmpeg_dropped_samples) == ("vbri", "VBRI", 1152)


def test_header_found_behind_large_id3_tag(lame_mp3, tmp_path):
    path = tmp_path / "tagged.mp3"
    shutil.copyfile(lame_mp3, path)
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Test"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=b"\xff\xfb\x90" * 200_000))
    tags.save(path)
    assert path.stat().st_size > 600_000
    assert mp3_header(path) == mp3_header(lame_mp3)


def test_non_audio_is_rejected(tmp_path):
    path = tmp_path / "noise.mp3"
    path.write_bytes(os.urandom(1000))
    with pytest.raises(AudioError):
        mp3_header(path)
    with pytest.raises(AudioError):
        decode(path)


@pytest.mark.library
def test_library_headers_parse(library_mp3s):
    before = {p: p.stat().st_mtime_ns for p in library_mp3s[:50]}
    headers = [mp3_header(p) for p in library_mp3s]
    assert {h.group for h in headers} <= {"lame", "xing", "vbri", "plain"}
    assert {h.sample_rate for h in headers} <= {44100, 48000}
    assert all(h.samples_per_frame == 1152 for h in headers)
    assert sum(h.group == "lame" for h in headers) > 0.8 * len(headers)
    assert {p: p.stat().st_mtime_ns for p in before} == before
