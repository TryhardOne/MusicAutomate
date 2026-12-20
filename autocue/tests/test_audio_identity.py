"""Tests of autocue.audio_identity: strict and tolerant digests, audio bounds and the digest cache.

The files are tagged copies of a silent MP3 under tmp_path (conftest serato_mp3); the
expected audio bytes come from tests/serato_fixtures.split_file, which splits files
independently of autocue.
"""

import hashlib
import os
import shutil
import struct
from pathlib import Path

import pytest

import serato_fixtures as sf
from autocue import audio_identity, tagwrite
from autocue.audio_identity import DigestCache, FileDigests, audio_bounds, file_digests, tolerant_digest_bytes

SECONDS = 5  # long enough for real MPEG frames, short enough to stay fast


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _audio_only(path: Path) -> tuple[int, str]:
    """(size, sha256) of the MPEG audio alone, split by the independent test splitter."""
    audio = sf.file_parts(path).audio
    return len(audio), _sha(audio)


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Count the calls of audio_identity.file_digests (the real function still runs)."""
    calls: list[Path] = []
    real = audio_identity.file_digests

    def counted(path: Path) -> FileDigests:
        calls.append(path)
        return real(path)

    monkeypatch.setattr(audio_identity, "file_digests", counted)
    return calls


@pytest.fixture
def track(serato_mp3) -> Path:
    return serato_mp3("music/track.mp3", seconds=SECONDS, cues=[(sf.bar_ms(1), "")])


# ----------------------------------------------------------------------------- digests


def test_digests_of_a_file_without_trailing_tags(track):
    data = track.read_bytes()
    parts = sf.file_parts(track)
    digests = file_digests(track)
    stat = track.stat()
    assert digests.path == str(track.resolve())
    assert (digests.size, digests.mtime_ns) == (stat.st_size, stat.st_mtime_ns) == (len(data), stat.st_mtime_ns)
    assert digests.tag_size == len(parts.tag) == sf.id3v2_end(data)
    assert digests.strict == (len(data) - len(parts.tag), _sha(data[len(parts.tag):]))
    assert digests.tolerant == digests.strict == _audio_only(track)
    assert audio_bounds(track) == (len(parts.tag), len(data), len(data))


def test_strict_digest_is_the_one_tagwrite_checks(serato_mp3):
    path = serato_mp3("a.mp3", seconds=SECONDS, id3v1=True, ape={"Artist": "A"})
    _, tagwrite_digest = tagwrite._read_tag_and_digest(path.resolve())
    assert file_digests(path).strict == tagwrite_digest


def test_tolerant_digest_leaves_out_ape_and_id3v1(serato_mp3):
    path = serato_mp3("a.mp3", seconds=SECONDS, id3v1=True, ape={"Artist": "A", "Title": "Prüfstück"})
    parts = sf.file_parts(path)
    digests = file_digests(path)
    assert parts.ape and parts.id3v1
    assert digests.tolerant == _audio_only(path)
    assert digests.strict == (len(parts.audio) + len(parts.ape) + len(parts.id3v1),
                              _sha(parts.audio + parts.ape + parts.id3v1))
    assert audio_bounds(path) == (len(parts.tag), len(parts.tag) + len(parts.audio), path.stat().st_size)


@pytest.mark.parametrize(
    ("start", "change"),
    [
        ({}, lambda p: sf.set_id3v1(p, title="Serato")),
        ({"id3v1": True}, lambda p: sf.set_id3v1(p, title="neu gespeichert", comment="Serato")),
        ({"id3v1": True}, sf.strip_id3v1),
        ({}, lambda p: sf.set_ape(p, {"Artist": "A"})),
        ({"ape": {"Artist": "A"}}, lambda p: sf.set_ape(p, {"Artist": "B", "Album": "C"})),
        ({"ape": {"Artist": "A"}}, lambda p: sf.set_ape(p, None)),
        ({"id3v1": True}, lambda p: sf.set_ape(p, {"Artist": "A"}, header=False)),
        ({"ape": {"Artist": "A"}, "id3v1": True}, lambda p: (sf.set_ape(p, None), sf.strip_id3v1(p))),
    ],
    ids=["id3v1-neu", "id3v1-geaendert", "id3v1-entfernt", "ape-neu", "ape-geaendert", "ape-entfernt",
         "ape-ohne-header", "beide-entfernt"],
)
def test_trailing_tag_changes_keep_the_tolerant_digest(serato_mp3, start, change):
    path = serato_mp3("a.mp3", seconds=SECONDS, **start)
    before = file_digests(path)
    change(path)
    after = file_digests(path)
    assert after.strict != before.strict
    assert after.tolerant == before.tolerant == _audio_only(path)


@pytest.mark.parametrize("where", ["first", "middle", "last"])
@pytest.mark.parametrize("trailing", [{}, {"id3v1": True, "ape": {"Artist": "A"}}], ids=["ohne", "mit-tags"])
def test_one_changed_mpeg_byte_changes_both_digests(serato_mp3, where, trailing):
    path = serato_mp3("a.mp3", seconds=SECONDS, **trailing)
    before = file_digests(path)
    n_audio = len(sf.file_parts(path).audio)
    sf.flip_audio_byte(path, {"first": 0, "middle": n_audio // 2, "last": n_audio - 1}[where])
    after = file_digests(path)
    assert after.strict != before.strict and after.tolerant != before.tolerant
    assert (after.strict[0], after.tolerant[0]) == (before.strict[0], before.tolerant[0])


def test_equal_strict_digests_mean_equal_tolerant_digests(serato_mp3, tmp_path):
    """Only the ID3v2 tag differs (other cues, other padding): both digests stay equal."""
    a = serato_mp3("a.mp3", seconds=SECONDS, cues=[(sf.bar_ms(1), "")], id3v1=True)
    b = tmp_path / "b.mp3"
    shutil.copyfile(a, b)
    sf.set_markers(b, cues=[(sf.bar_ms(2), "last 32")], padding=4000)
    da, db = file_digests(a), file_digests(b)
    assert da.tag_size != db.tag_size
    assert da.strict == db.strict and da.tolerant == db.tolerant


@pytest.mark.parametrize("trailing", [{}, {"id3v1": True}, {"ape": {"Artist": "A"}, "id3v1": True}],
                         ids=["ohne", "id3v1", "ape+id3v1"])
def test_tolerant_digest_bytes_agrees_with_the_file_digest(serato_mp3, trailing):
    path = serato_mp3("a.mp3", seconds=SECONDS, **trailing)
    data = path.read_bytes()
    digests = file_digests(path)
    assert tolerant_digest_bytes(data[digests.tag_size:]) == digests.tolerant


def test_tolerant_digest_bytes_on_raw_bytes():
    audio = bytes(range(256)) * 20
    v1 = sf.id3v1_tag(title="x")
    ape = sf.ape_tag({"Artist": "A"})
    expected = (len(audio), _sha(audio))
    assert tolerant_digest_bytes(audio) == expected
    assert tolerant_digest_bytes(audio + v1) == expected
    assert tolerant_digest_bytes(audio + ape) == expected
    assert tolerant_digest_bytes(audio + ape + v1) == expected
    assert tolerant_digest_bytes(audio + v1 + ape) == expected  # unusual order, still trailing tags
    assert tolerant_digest_bytes(b"") == (0, _sha(b""))
    short = b"TAG" + b"x" * 20  # shorter than an ID3v1 tag: audio
    assert tolerant_digest_bytes(short) == (len(short), _sha(short))


def test_tag_text_inside_an_ape_tag_is_not_taken_for_id3v1():
    value_start = 32 + 8 + len("Comment") + 1  # header, item header, key, 00
    length = len(sf.ape_tag({"Comment": "x" * 200}))
    at = length - 128 - value_start
    ape = sf.ape_tag({"Comment": "x" * at + "TAG" + "x" * (200 - at - 3)})
    assert len(ape) == length and ape[-128:-125] == b"TAG"
    audio = b"\xff\xfb\x90\x00" * 100
    assert tolerant_digest_bytes(audio + ape) == (len(audio), _sha(audio))


def test_an_ape_footer_with_an_impossible_size_is_audio():
    footer = sf.ape_tag({"Artist": "A"}, header=False)[-32:]
    bogus = footer[:12] + struct.pack("<I", 10_000_000) + footer[16:]
    data = b"\xff\xfb" * 100 + bogus
    assert tolerant_digest_bytes(data) == (len(data), _sha(data))


def _with_footer_field(tag: bytes, offset: int, value: bytes) -> bytes:
    """tag with the bytes at offset of its 32-byte footer replaced (8-11 version, 12-15 size, 20-23 flags, 24-31 reserved)."""
    footer = bytearray(tag[-32:])
    footer[offset : offset + len(value)] = value
    return tag[:-32] + bytes(footer)


@pytest.mark.parametrize(
    "bogus",
    [
        lambda ape: _with_footer_field(ape, 8, struct.pack("<I", 3000)),  # no APE version
        lambda ape: _with_footer_field(ape, 24, b"\x01"),  # reserved bytes not zero
        lambda ape: _with_footer_field(ape, 20, struct.pack("<I", 1 << 29)),  # flags: "this is the header"
        lambda ape: b"XXXXXXXX" + ape[8:],  # announced header missing
    ],
    ids=["version", "reserviert", "header-flag", "header-fehlt"],
)
def test_a_bogus_ape_footer_is_audio(bogus):
    """Before the fix any APETAGEX footer with a fitting size was stripped: it could hide most of the audio."""
    audio = bytes(range(256)) * 80
    real = sf.ape_tag({"Artist": "A"})
    assert tolerant_digest_bytes(audio + real) == (len(audio), _sha(audio))
    data = audio + bogus(real)
    assert tolerant_digest_bytes(data) == (len(data), _sha(data))


def test_a_footer_claiming_most_of_the_audio_does_not_hide_a_change():
    """The case in point: a footer with size 19000 on 20000 audio bytes, 15000 audio bytes changed."""
    footer = _with_footer_field(sf.ape_tag({"Artist": "A"}, header=False)[-32:], 12, struct.pack("<I", 19_000))
    footer = _with_footer_field(footer, 8, struct.pack("<I", 1999))
    before = bytes(20_000) + footer
    after = bytes(5_000) + b"\x01" * 15_000 + footer
    assert tolerant_digest_bytes(before) != tolerant_digest_bytes(after)


def _lyrics3(text: str) -> bytes:
    """A Lyrics3 v2 block: "LYRICSBEGIN", fields, 6-digit size of everything before it, "LYRICS200"."""
    body = b"LYRICSBEGIN" + b"IND00002" + b"10" + b"LYR" + f"{len(text):05d}".encode() + text.encode("latin-1")
    return body + f"{len(body):06d}".encode() + b"LYRICS200"


@pytest.mark.parametrize("ape", [False, True], ids=["ohne-ape", "mit-ape"])
def test_lyrics3v2_before_id3v1_is_left_out_and_may_change(ape):
    """1 library file (Stereo Love) has ID3v1 + Lyrics3v2: editing its lyrics must not look like other audio."""
    audio = bytes(range(256)) * 40
    expected = (len(audio), _sha(audio))
    apes = sf.ape_tag({"Artist": "A"}) if ape else b""
    v1 = sf.id3v1_tag(title="x")
    assert tolerant_digest_bytes(audio + apes + _lyrics3("Liedtext") + v1) == expected
    assert tolerant_digest_bytes(audio + apes + _lyrics3("anderer, längerer Liedtext") + v1) == expected
    assert tolerant_digest_bytes(audio + apes + v1) == expected
    broken = _lyrics3("Liedtext").replace(b"LYRICSBEGIN", b"LYRICSBEGIX")  # no start marker: audio
    assert tolerant_digest_bytes(audio + broken + v1) == (len(audio + broken), _sha(audio + broken))


def test_a_file_with_lyrics3v2_digests_like_its_bytes(serato_mp3):
    path = serato_mp3("a.mp3", seconds=SECONDS, id3v1=True)
    parts = sf.file_parts(path)
    data = path.read_bytes()
    path.write_bytes(data[: -len(parts.id3v1)] + _lyrics3("la la") + parts.id3v1)
    assert file_digests(path).tolerant == (len(parts.audio), _sha(parts.audio))
    assert audio_bounds(path)[1] == len(parts.tag) + len(parts.audio)


def test_a_file_without_id3v2_tag(silent_mp3_of, tmp_path):
    path = tmp_path / "roh.mp3"
    audio = sf.split_file(silent_mp3_of(SECONDS).read_bytes()).audio
    path.write_bytes(audio + sf.id3v1_tag())
    digests = file_digests(path)
    assert digests.tag_size == 0
    assert digests.strict == (len(audio) + 128, _sha(audio + sf.id3v1_tag()))
    assert digests.tolerant == (len(audio), _sha(audio))


def test_an_id3v24_footer_belongs_to_the_tag(tmp_path):
    body = b"TIT2\x00\x00\x00\x02\x00\x00\x03x"  # one tiny frame; v2.4 sizes are syncsafe
    header = b"ID3\x04\x00\x10" + bytes([0, 0, 0, len(body)])
    footer = b"3DI\x04\x00\x10" + bytes([0, 0, 0, len(body)])
    audio = b"\xff\xfb\x90\x00" * 50
    path = tmp_path / "v24.mp3"
    path.write_bytes(header + body + footer + audio)
    assert audio_bounds(path) == (10 + len(body) + 10, path.stat().st_size, path.stat().st_size)
    assert file_digests(path).tolerant == (len(audio), _sha(audio))


def test_a_missing_file_raises_oserror(tmp_path):
    with pytest.raises(OSError):
        file_digests(tmp_path / "fehlt.mp3")


# ----------------------------------------------------------------------------- cache


def test_cache_lives_in_the_state_folder(state_dir):
    assert DigestCache().path == state_dir / "cache" / "digests.jsonl"


def test_cache_recomputes_only_after_a_size_or_mtime_change(track, monkeypatch, tmp_path):
    calls = _counting(monkeypatch)
    cache = DigestCache(tmp_path / "digests.jsonl")
    assert cache.get(track) is None
    first = cache.digests(track)
    assert len(calls) == 1
    assert cache.digests(track) == first and cache.get(track) == first
    assert len(calls) == 1

    stat = track.stat()
    os.utime(track, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))  # touched, same bytes
    assert cache.get(track) is None
    touched = cache.digests(track)
    assert len(calls) == 2
    assert touched.mtime_ns != first.mtime_ns and touched.strict == first.strict

    mtime = track.stat().st_mtime_ns
    sf.set_ape(track, {"Artist": "A"})  # other size, same mtime
    os.utime(track, ns=(track.stat().st_atime_ns, mtime))
    assert cache.get(track) is None
    grown = cache.digests(track)
    assert len(calls) == 3
    assert grown.size != first.size and grown.tolerant == first.tolerant and grown.strict != first.strict


def test_cache_save_and_reload(track, tmp_path, monkeypatch):
    path = tmp_path / "cache" / "digests.jsonl"
    cache = DigestCache(path)
    digests = cache.digests(track)
    assert not path.exists()  # nothing written before save()
    cache.save()
    calls = _counting(monkeypatch)
    fresh = DigestCache(path)
    assert fresh.get(track) == digests and fresh.digests(track) == digests
    if os.name == "nt":  # the key ignores case like the file system
        assert fresh.get(Path(str(track).upper())) == digests
    assert calls == []
    assert [p.name for p in path.parent.iterdir()] == ["digests.jsonl"]  # no temporary file left


def test_cache_merges_on_save_and_ignores_broken_lines(serato_mp3, tmp_path):
    a = serato_mp3("a.mp3", seconds=SECONDS)
    b = serato_mp3("b.mp3", seconds=SECONDS, id3v1=True)
    path = tmp_path / "digests.jsonl"
    one, two = DigestCache(path), DigestCache(path)
    da = one.digests(a)
    one.save()
    db = two.digests(b)
    two.save()  # keeps a, which the other cache saved meanwhile
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"v": 1, "key": "kaputt"\n{"v": 99, "key": "x"}\n')
    third = DigestCache(path)
    assert third.get(a) == da and third.get(b) == db


def test_cache_save_without_new_entries_writes_nothing(tmp_path):
    cache = DigestCache(tmp_path / "digests.jsonl")
    cache.save()
    assert not cache.path.exists()


def test_cache_get_of_a_missing_file_is_none(tmp_path):
    assert DigestCache(tmp_path / "digests.jsonl").get(tmp_path / "fehlt.mp3") is None
