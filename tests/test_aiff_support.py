"""AIFF-Unterstuetzung (.aiff/.aif) — Anlass 21.11.2026: Ein AIFF in
newTracks wurde bisher weder erkannt noch unterstuetzt noch konvertiert.

AIFF traegt wie WAV einen ID3-Chunk IM Container; mutagen.aiff.AIFF hat
dieselbe Schnittstelle wie mutagen.wave.WAVE (tags None ohne Chunk,
add_tags(), save(v2_version=3)). Darum laeuft AIFF ueberall durch die
WAV-Zweige: erkannt (Dateilisten, Verzeichniswaechter), getaggt (ID3v2.3),
im Cover-Modul nach MP3 konvertiert, exportierbar. Die Endungslisten kommen
aus EINER Quelle (core/audio_formats).

Die Testdateien werden von Hand gebaut (FORM/AIFF + COMM + SSND) — das
stdlib-Modul aifc gibt es seit Python 3.13 nicht mehr.

Lauf: py -m pytest tests/test_aiff_support.py -q
"""

import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import mutagen.aiff
import mutagen.id3
import mutagen.mp3
import mutagen.wave

from musicautomate.core import cover_fetcher as cf_mod
from musicautomate.core.cover_fetcher import CoverArtFetcher

REPO_ROOT = Path(__file__).resolve().parent.parent

_MARKER_KEY = "MUSICAUTOMATE_GENRE"

# Ein gueltiger MPEG-1-Layer-III-Frame (siehe tests/test_exporter_safety.py).
_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413


def _ext80(x: int) -> bytes:
    """IEEE-754 80-bit extended fuer eine positive Ganzzahl (COMM-Samplerate)."""
    e = int(math.floor(math.log2(x)))
    mant = int(x * (1 << (63 - e)))
    return struct.pack(">HQ", 16383 + e, mant)


def _make_aiff(path, secs=0.1, sr=44100, ch=2, bits=16) -> Path:
    """Minimale gueltige AIFF-Datei (Stille) ohne ID3-Chunk."""
    n = int(sr * secs)
    data = b"\x00" * (n * ch * bits // 8)
    comm = struct.pack(">hIh", ch, n, bits) + _ext80(sr)
    ssnd = struct.pack(">II", 0, 0) + data
    body = (b"AIFF" + b"COMM" + struct.pack(">I", len(comm)) + comm
            + b"SSND" + struct.pack(">I", len(ssnd)) + ssnd)
    with open(path, "wb") as f:
        f.write(b"FORM" + struct.pack(">I", len(body)) + body)
    return Path(path)


def _tag_aiff(path, marker=None, v24=False, **frames):
    """ID3-Chunk in die AIFF schreiben (Standard v2.3; v24=True wie Fremd-Tagger)."""
    audio = mutagen.aiff.AIFF(str(path))
    if audio.tags is None:
        audio.add_tags()
    for key, value in frames.items():
        audio.tags[key] = getattr(mutagen.id3, key)(encoding=3, text=[value])
    if marker is not None:
        audio.tags.add(mutagen.id3.TXXX(encoding=3, desc=_MARKER_KEY, text=[marker]))
    if v24:
        audio.save()  # mutagen-Default = v2.4
    else:
        audio.tags.update_to_v23()
        audio.save(v2_version=3)


def _aiff_tags(path):
    return mutagen.aiff.AIFF(str(path)).tags


def _marker_of(tags):
    frame = tags.get("TXXX:" + _MARKER_KEY)
    return str(frame.text[0]) if frame is not None and frame.text else None


def _detector(logs=None):
    from musicautomate.core.genre_detector import GenreDetector
    return GenreDetector.bare(logs.append if logs is not None else None)


class _TmpDir(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def assertReadableAiff(self, path):
        self.assertGreater(mutagen.aiff.AIFF(str(path)).info.length, 0)


# ---------------------------------------------------------------------------
# core/audio_formats
# ---------------------------------------------------------------------------

class AudioFormatsTests(_TmpDir):
    def test_constants_contain_aiff(self):
        from musicautomate.core import audio_formats as af
        for ext in (".mp3", ".flac", ".wav", ".aiff", ".aif"):
            self.assertIn(ext, af.AUDIO_EXTENSIONS)
        self.assertEqual(set(af.CONVERT_TO_MP3_EXTENSIONS), {".flac", ".wav", ".aiff", ".aif"})
        self.assertEqual(set(af.ID3_CHUNK_EXTENSIONS), {".wav", ".aiff", ".aif"})
        # Tupel: direkt fuer str.endswith nutzbar.
        self.assertIsInstance(af.AUDIO_EXTENSIONS, tuple)
        self.assertTrue("x.aif".endswith(af.AUDIO_EXTENSIONS))

    def test_open_id3_chunk_file_picks_container_class(self):
        from musicautomate.core.audio_formats import open_id3_chunk_file
        aiff = _make_aiff(self.dir / "a.aiff")
        aif = _make_aiff(self.dir / "b.AIF")
        wav = self.dir / "c.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * 8)
        self.assertIsInstance(open_id3_chunk_file(aiff), mutagen.aiff.AIFF)
        self.assertIsInstance(open_id3_chunk_file(str(aif)), mutagen.aiff.AIFF)
        self.assertIsInstance(open_id3_chunk_file(wav), mutagen.wave.WAVE)
        with self.assertRaises(ValueError):
            open_id3_chunk_file(self.dir / "d.mp3")

    def test_module_does_not_import_mutagen_on_load(self):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        code = ('import musicautomate.core.audio_formats, sys; '
                'assert "mutagen" not in sys.modules, sorted(m for m in sys.modules if "mutagen" in m)')
        proc = subprocess.run([sys.executable, "-c", code], cwd=str(REPO_ROOT), env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)


# ---------------------------------------------------------------------------
# Die sechs Endungslisten
# ---------------------------------------------------------------------------

class ExtensionListsTests(_TmpDir):
    def test_all_lists_contain_aiff(self):
        from musicautomate.core import genre_detector, library_index
        from musicautomate.core.exporter import Exporter
        from musicautomate.gui.main_window import MainWindow
        from musicautomate.gui.pages import cover_page
        lists = {
            "genre_detector.SUPPORTED_EXTENSIONS": genre_detector.SUPPORTED_EXTENSIONS,
            "Exporter.SUPPORTED_EXTS": Exporter.SUPPORTED_EXTS,
            "library_index.SUPPORTED_EXTS": library_index.SUPPORTED_EXTS,
            "cover_page.AUDIO_EXTENSIONS": cover_page.AUDIO_EXTENSIONS,
            "MainWindow._WATCH_AUDIO_EXTENSIONS": MainWindow._WATCH_AUDIO_EXTENSIONS,
        }
        for name, exts in lists.items():
            for ext in (".mp3", ".flac", ".wav", ".aiff", ".aif"):
                self.assertIn(ext, exts, name)
        # Typen bleiben erhalten (Aufrufer nutzen 'in' bzw. str.endswith).
        self.assertIsInstance(genre_detector.SUPPORTED_EXTENSIONS, set)
        self.assertIsInstance(Exporter.SUPPORTED_EXTS, tuple)
        self.assertIsInstance(library_index.SUPPORTED_EXTS, tuple)
        self.assertIsInstance(cover_page.AUDIO_EXTENSIONS, set)
        self.assertIsInstance(MainWindow._WATCH_AUDIO_EXTENSIONS, frozenset)

    def test_cover_fetcher_finds_aiff_regardless_of_case(self):
        sub = self.dir / "sub"
        sub.mkdir()
        for name in ("a.mp3", "b.aiff", "c.AIF", "sub/d.Aiff", "e.txt"):
            (self.dir / name).write_bytes(b"x")
        f = CoverArtFetcher.__new__(CoverArtFetcher)
        found = f._find_audio_files(str(self.dir))
        self.assertEqual(
            sorted(found),
            sorted(str(self.dir / n) for n in ("a.mp3", "b.aiff", "c.AIF", "sub/d.Aiff")),
        )

    def test_genre_list_audio_suffixes_cover_aiff(self):
        from musicautomate.core import genre_list as gl
        self.assertTrue("X.AIF".lower().endswith(gl._AUDIO_SUFFIXES))
        self.assertTrue("y.aiff".endswith(gl._AUDIO_SUFFIXES))


# ---------------------------------------------------------------------------
# GenreDetector
# ---------------------------------------------------------------------------

class GenreDetectorAiffTests(_TmpDir):
    def test_detect_directory_finds_aiff_and_aif(self):
        a = _make_aiff(self.dir / "Artist A - Title A.aiff")
        b = _make_aiff(self.dir / "Artist B - Title B.AIF")
        for p in (a, b):
            _tag_aiff(p, marker="1:manual:Techno", TCON="Techno")
        results = _detector().detect_directory(self.dir)
        self.assertEqual(sorted(r.filepath.name for r in results),
                         ["Artist A - Title A.aiff", "Artist B - Title B.AIF"])
        for r in results:
            self.assertEqual((r.genre, r.source, r.confirmed), ("Techno", "manual", True))
        self.assertEqual(sorted(r.artist for r in results), ["Artist A", "Artist B"])

    def test_sync_tags_from_filename_writes_v23_chunk(self):
        p = _make_aiff(self.dir / "Artist1, Artist2 - Title (feat. X) (Extended Mix).aiff")
        self.assertTrue(_detector()._sync_tags_from_filename(p))
        tags = _aiff_tags(p)
        self.assertIsNotNone(tags)
        self.assertEqual(list(tags["TPE1"].text), ["Artist1, Artist2"])
        self.assertEqual(list(tags["TIT2"].text), ["Title (Extended Mix)"])
        self.assertEqual(tags.version, (2, 3, 0))
        self.assertReadableAiff(p)

    def test_sync_tags_overwrites_existing_v24_tags(self):
        p = _make_aiff(self.dir / "Artist - Title.aif")
        _tag_aiff(p, v24=True, TPE1="Uploader", TIT2="track01")
        self.assertEqual(_aiff_tags(p).version[:2], (2, 4))
        self.assertTrue(_detector()._sync_tags_from_filename(p))
        tags = _aiff_tags(p)
        self.assertEqual(list(tags["TPE1"].text), ["Artist"])
        self.assertEqual(list(tags["TIT2"].text), ["Title"])
        self.assertEqual(tags.version, (2, 3, 0))
        self.assertReadableAiff(p)

    def test_write_genre_tag_manual_writes_tcon_and_marker_v23(self):
        p = _make_aiff(self.dir / "Artist - Title.aiff")
        self.assertTrue(_detector()._write_genre_tag(p, " Hard Techno ", source="manual"))
        tags = _aiff_tags(p)
        self.assertEqual(list(tags["TCON"].text), ["Hard Techno"])
        self.assertEqual(_marker_of(tags), "1:manual:Hard Techno")
        self.assertEqual(tags.version, (2, 3, 0))
        from musicautomate.core.genre_detector import GenreDetector
        self.assertEqual(GenreDetector._read_genre_and_marker(p), ("Hard Techno", "manual"))
        self.assertEqual(GenreDetector._read_genre_tag(p), "Hard Techno")
        self.assertReadableAiff(p)

    def test_read_genre_artist_and_artist_title_tags(self):
        from musicautomate.core.genre_detector import GenreDetector
        p = _make_aiff(self.dir / "Artist - Title.aif")
        _tag_aiff(p, marker="1:lastfm:Techno", TCON="Techno", TPE1="Artist", TIT2="Title")
        self.assertEqual(GenreDetector._read_genre_artist_tags(p), ("Techno", "Artist", "lastfm"))
        self.assertEqual(_detector()._read_artist_title_tags(p), ("Artist", "Title"))

    def test_clear_genre_tag_and_remove_marker(self):
        d = _detector()
        p = _make_aiff(self.dir / "Artist - Title.aiff")
        _tag_aiff(p, marker="1:manual:Techno", TCON="Techno", TPE1="Artist")
        self.assertTrue(d._remove_genre_marker(p))
        tags = _aiff_tags(p)
        self.assertIsNone(_marker_of(tags))
        self.assertEqual(list(tags["TCON"].text), ["Techno"])
        self.assertEqual(tags.version, (2, 3, 0))

        _tag_aiff(p, marker="1:manual:Techno")
        self.assertTrue(d._clear_genre_tag(p))
        tags = _aiff_tags(p)
        self.assertNotIn("TCON", tags)
        self.assertIsNone(_marker_of(tags))
        self.assertEqual(list(tags["TPE1"].text), ["Artist"])
        self.assertEqual(tags.version, (2, 3, 0))
        # Leerer Genre-Wert = loeschen (Genre-Modul) — auch ohne Tags ein No-op.
        self.assertTrue(d._write_genre_tag(_make_aiff(self.dir / "B - C.aiff"), ""))
        self.assertReadableAiff(p)

    def test_write_artist_tag(self):
        p = _make_aiff(self.dir / "Artist - Title.AIFF")
        self.assertTrue(_detector()._write_artist_tag(p, "New Artist"))
        tags = _aiff_tags(p)
        self.assertEqual(list(tags["TPE1"].text), ["New Artist"])
        self.assertEqual(tags.version, (2, 3, 0))
        self.assertReadableAiff(p)

    def test_normalize_title_tag(self):
        p = _make_aiff(self.dir / "NoSchema.aiff")
        _tag_aiff(p, v24=True, TIT2="Title (feat. X)  (Extended Mix)")
        _detector()._normalize_title_tag(p)
        tags = _aiff_tags(p)
        self.assertEqual(list(tags["TIT2"].text), ["Title (Extended Mix)"])
        self.assertEqual(tags.version, (2, 3, 0))
        self.assertReadableAiff(p)

    def test_no_unsupported_format_warning(self):
        logs = []
        p = _make_aiff(self.dir / "Artist - Title.aiff")
        self.assertTrue(_detector(logs)._write_genre_tag(p, "Techno"))
        self.assertFalse([m for m in logs if "nicht unterstuetzt" in m], logs)


# ---------------------------------------------------------------------------
# Exporter
# ---------------------------------------------------------------------------

class ExporterAiffTests(_TmpDir):
    def setUp(self):
        super().setUp()
        self.src = os.path.join(self._tmp.name, "src")
        self.lib = os.path.join(self._tmp.name, "lib")
        self.dump = os.path.join(self._tmp.name, "dump")
        for d in (self.src, self.lib, self.dump):
            os.makedirs(d)

    def _exporter(self):
        from musicautomate.core.exporter import Exporter
        ex = Exporter.__new__(Exporter)
        ex._log = lambda *a, **k: None
        ex._base_dir = self.src
        ex._library_dir = self.lib
        ex._dump_dir = self.dump
        ex._reduce_dump_cover = False
        ex._dump_cover_max_px = 300
        ex._run_genre_title_name_adder = lambda: None
        return ex

    def test_read_tags_of_aiff(self):
        from musicautomate.core.exporter import Exporter
        p = _make_aiff(os.path.join(self.src, "Artist - Title.aif"))
        _tag_aiff(p, marker="1:manual:Techno", TCON="Techno", TPE1="Artist", TIT2="Title")
        self.assertEqual(Exporter._read_tags(str(p)), ("Techno", "Artist", "Title", "manual"))

    def test_scan_plans_matching_aiff(self):
        p = _make_aiff(os.path.join(self.src, "Artist - Title.aiff"))
        _tag_aiff(p, TCON="Techno", TPE1="Artist", TIT2="Title")
        actions, errors = self._exporter().scan()
        self.assertEqual(errors, [])
        self.assertEqual([a["filename"] for a in actions], ["Artist - Title.aiff"])

    def test_scan_rejects_aiff_with_stale_tags(self):
        p = _make_aiff(os.path.join(self.src, "Artist - Title.aiff"))
        _tag_aiff(p, TCON="Techno", TPE1="Uploader", TIT2="Title")
        actions, errors = self._exporter().scan()
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("Genre-Scan", errors[0])


# ---------------------------------------------------------------------------
# genre_list
# ---------------------------------------------------------------------------

class GenreListAiffTests(_TmpDir):
    def test_reads_genre_of_aiff(self):
        from musicautomate.core import genre_list as gl
        lib = self.dir / "Library" / "Techno"
        lib.mkdir(parents=True)
        a = _make_aiff(lib / "A - One.aiff")
        _tag_aiff(a, TCON="Techno RAW")
        b = _make_aiff(lib / "B - Two.AIF")
        _tag_aiff(b, TCON="Techno RAW")
        _make_aiff(lib / "C - Three.aif")  # ohne ID3-Chunk -> kein Genre
        self.assertEqual(gl._read_genre(str(a)), "Techno RAW")
        self.assertEqual(gl._read_genre(str(lib / "C - Three.aif")), "")
        self.assertEqual(gl.scan_library_genres(str(self.dir / "Library")), ["Techno RAW"])


# ---------------------------------------------------------------------------
# Cover-Modul: AIFF -> MP3
# ---------------------------------------------------------------------------

def _fake_ffmpeg_writing(mp3_tags: dict, frames_of_audio=4):
    """subprocess.run-Ersatz: legt die Ziel-MP3 (letztes argv-Element) mit
    den angegebenen (Fremd-)Tags an — wie ffmpeg mit -map_metadata 0."""
    def run(argv, **_kwargs):
        mp3_path = argv[-1]
        with open(mp3_path, "wb") as f:
            f.write(_MPEG_FRAME * frames_of_audio)
        if frames_of_audio:
            tags = mutagen.id3.ID3()
            for key, value in mp3_tags.items():
                tags[key] = getattr(mutagen.id3, key)(encoding=3, text=[value])
            tags.save(mp3_path, v2_version=3)
        return subprocess.CompletedProcess(argv, 0, "", "")
    return run


class CoverConvertAiffTests(_TmpDir):
    def _convert(self, src: Path, fake_run, all_files=None):
        f = CoverArtFetcher.__new__(CoverArtFetcher)
        self.logs = []
        f._log = self.logs.append
        files = all_files if all_files is not None else [str(src)]
        with mock.patch.object(cf_mod.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(CoverArtFetcher, "_find_ffmpeg", staticmethod(lambda: "ffmpeg")):
            return f._convert_to_mp3(files, [str(src)])

    def test_aiff_is_in_conversion_list(self):
        from musicautomate.core.audio_formats import CONVERT_TO_MP3_EXTENSIONS
        self.assertTrue("x.AIF".lower().endswith(CONVERT_TO_MP3_EXTENSIONS))
        self.assertTrue("x.aiff".endswith(CONVERT_TO_MP3_EXTENSIONS))

    def test_genre_and_confirmed_marker_survive_conversion(self):
        src = _make_aiff(self.dir / "Correct Artist - Correct Title.aiff")
        _tag_aiff(src, marker="1:manual:Hard Techno", TCON="Hard Techno",
                  TPE1="Correct Artist", TIT2="Correct Title")
        out = self._convert(src, _fake_ffmpeg_writing(
            {"TPE1": "Uploader", "TIT2": "track01", "TCON": "Electronic"}))
        mp3 = str(self.dir / "Correct Artist - Correct Title.mp3")
        self.assertEqual(out, [mp3])
        tags = mutagen.mp3.MP3(mp3).tags
        self.assertEqual(list(tags["TPE1"].text), ["Correct Artist"])
        self.assertEqual(list(tags["TIT2"].text), ["Correct Title"])
        self.assertEqual(list(tags["TCON"].text), ["Hard Techno"])
        self.assertEqual(_marker_of(tags), "1:manual:Hard Techno")
        self.assertEqual(tags.version[:2], (2, 3))
        self.assertFalse(src.exists(), "AIFF erst nach verifizierter MP3 geloescht")

    def test_failed_conversion_keeps_aiff(self):
        src = _make_aiff(self.dir / "Artist - Title.aif")
        out = self._convert(src, _fake_ffmpeg_writing({}, frames_of_audio=0))
        self.assertEqual(out, [])
        self.assertTrue(src.exists(), "leere MP3 darf die Quelle nicht vernichten")
        self.assertFalse((self.dir / "Artist - Title.mp3").exists())

    def test_without_ffmpeg_aiff_is_skipped(self):
        src = _make_aiff(self.dir / "Artist - Title.aiff")
        f = CoverArtFetcher.__new__(CoverArtFetcher)
        f._log = lambda m: None
        with mock.patch.object(CoverArtFetcher, "_find_ffmpeg", staticmethod(lambda: None)):
            out = f._convert_to_mp3([str(src), "/x/a.mp3"], [str(src)])
        self.assertEqual(out, ["/x/a.mp3"])
        self.assertTrue(src.exists())


# ---------------------------------------------------------------------------
# Export-Kriterien (nur lesend benutzt)
# ---------------------------------------------------------------------------

class ExportCriteriaAiffTests(_TmpDir):
    def test_aiff_cannot_meet_mp3gain(self):
        from musicautomate.core import i18n
        from musicautomate.core import mp3gain as mp3gain_mod
        from musicautomate.core.export_criteria import check_directory
        src = self.dir / "src"
        src.mkdir()
        _make_aiff(src / "A - One.aiff")
        _make_aiff(src / "B - Two.AIF")
        with mock.patch.object(mp3gain_mod, "MP3GAIN_ANALYZED_FILE", self.dir / "analyzed.json"), \
                mock.patch.object(mp3gain_mod, "MP3GAIN_RESULTS_FILE", self.dir / "results.json"), \
                mock.patch.object(i18n, "_current_language", "de"):
            result = check_directory(str(src), ["mp3gain"])
        failed = {v["filename"]: [(f["criterion"], f["code"]) for f in v["failed"]]
                  for v in result["violations"]}
        self.assertEqual(failed, {
            "A - One.aiff": [("mp3gain", "not_mp3")],
            "B - Two.AIF": [("mp3gain", "not_mp3")],
        })


# ---------------------------------------------------------------------------
# convert_to_mp3.py (eigenstaendiges Skript neben der App)
# ---------------------------------------------------------------------------

class StandaloneConverterAiffTests(_TmpDir):
    def test_collects_aiff_and_reads_serato_tags_from_the_id3_chunk(self):
        # Gingen die Serato-Cues einer AIFF beim Konvertieren still verloren,
        # waere die Quelle mit --delete-source danach weg.
        import convert_to_mp3
        a = _make_aiff(self.dir / "A - One.aiff")
        b = _make_aiff(self.dir / "B - Two.aif")
        (self.dir / "notes.txt").write_text("x", encoding="utf-8")
        self.assertEqual([p.name for p in convert_to_mp3._collect_files(self.dir)],
                         ["A - One.aiff", "B - Two.aif"])
        audio = mutagen.aiff.AIFF(str(a))
        audio.add_tags()
        audio.tags.add(mutagen.id3.GEOB(
            encoding=0, mime="application/octet-stream", desc="Serato Markers2", data=b"cues"))
        audio.tags.update_to_v23()
        audio.save(v2_version=3)
        frames = convert_to_mp3._extract_serato_tags(a)
        self.assertEqual([(f.desc, bytes(f.data)) for f in frames], [("Serato Markers2", b"cues")])
        self.assertEqual(convert_to_mp3._extract_serato_tags(b), [])   # AIFF ohne ID3-Chunk


if __name__ == "__main__":
    unittest.main()
