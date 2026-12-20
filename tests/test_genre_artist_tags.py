"""Detector-Tests: Artist-Tag lesen/schreiben (format-agnostisch).

Die Genre-Modul-Tabelle bekommt eine editierbare Artist-Spalte. Das Schreiben
laeuft ueber GenreDetector._write_artist_tag (MP3 TPE1 / FLAC artist / WAV
TPE1, ID3v2.3-Invariant wie beim Genre-Write). Der Discovery-Scan liest Genre
und Artist in EINEM mutagen-Parse (_read_genre_artist_tags) — music_dir kann
auf einem Cloud-Laufwerk liegen, jeder vermiedene Datei-Read zaehlt.

Lauf: py -m pytest tests/test_genre_artist_tags.py
"""

import tempfile
import unittest
import wave
from pathlib import Path

import mutagen.id3
import mutagen.wave


def _detector():
    """GenreDetector ohne Config-Zugriff (wie in _TagWriteTask)."""
    from musicautomate.core.genre_detector import GenreDetector
    d = GenreDetector.__new__(GenreDetector)
    d._log = lambda msg: None
    return d


def _make_mp3(dirpath: Path) -> Path:
    """Leere .mp3 — mutagen fuegt den ID3-Header beim Save selbst ein."""
    p = dirpath / "track.mp3"
    p.write_bytes(b"")
    return p


def _make_wav(dirpath: Path) -> Path:
    """Minimale gueltige WAV-Datei via stdlib."""
    p = dirpath / "track.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8)
    return p


class ArtistTagWriteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_write_artist_mp3_sets_tpe1_as_id3v23(self):
        p = _make_mp3(self.dir)
        ok = _detector()._write_artist_tag(p, "Angerfist")
        self.assertTrue(ok)
        tags = mutagen.id3.ID3(str(p))
        self.assertEqual(str(tags.get("TPE1")), "Angerfist")
        # Projektweites Invariant: ID3v2.3 (siehe cover_fetcher/_write_genre_tag).
        self.assertEqual(tags.version[:2], (2, 3))

    def test_write_artist_wav_sets_tpe1_as_id3v23(self):
        p = _make_wav(self.dir)
        ok = _detector()._write_artist_tag(p, "Miss K8")
        self.assertTrue(ok)
        audio = mutagen.wave.WAVE(str(p))
        self.assertEqual(str(audio.tags.get("TPE1")), "Miss K8")
        # Auch im WAV-Container gilt das v2.3-Invariant (mutagens
        # _WaveID3.save-Default ist v2.4!).
        self.assertEqual(audio.tags.version[:2], (2, 3))

    def test_write_genre_wav_is_id3v23(self):
        p = _make_wav(self.dir)
        ok = _detector()._write_genre_tag(p, "Uptempo")
        self.assertTrue(ok)
        audio = mutagen.wave.WAVE(str(p))
        self.assertEqual(str(audio.tags.get("TCON")), "Uptempo")
        self.assertEqual(audio.tags.version[:2], (2, 3))

    def test_write_artist_unsupported_extension_returns_false(self):
        p = self.dir / "track.ogg"
        p.write_bytes(b"")
        self.assertFalse(_detector()._write_artist_tag(p, "X"))


class CombinedGenreArtistReadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_reads_genre_and_artist_mp3(self):
        from musicautomate.core.genre_detector import GenreDetector
        p = _make_mp3(self.dir)
        tags = mutagen.id3.ID3()
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=["Hardcore"])
        tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=["Angerfist"])
        tags.save(str(p), v2_version=3)
        self.assertEqual(
            GenreDetector._read_genre_artist_tags(p), ("Hardcore", "Angerfist", None)
        )

    def test_reads_genre_and_artist_wav(self):
        from musicautomate.core.genre_detector import GenreDetector
        p = _make_wav(self.dir)
        audio = mutagen.wave.WAVE(str(p))
        audio.add_tags()
        audio.tags["TCON"] = mutagen.id3.TCON(encoding=3, text=["Uptempo"])
        audio.tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=["Partyraiser"])
        audio.save()
        self.assertEqual(
            GenreDetector._read_genre_artist_tags(p), ("Uptempo", "Partyraiser", None)
        )

    def test_missing_tags_give_none(self):
        from musicautomate.core.genre_detector import GenreDetector
        p = _make_mp3(self.dir)
        self.assertEqual(GenreDetector._read_genre_artist_tags(p), (None, None, None))


class DetectDirectoryArtistTests(unittest.TestCase):
    def test_detect_directory_populates_artist_field(self):
        from musicautomate.core.genre_detector import GenreResult
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            f = d / "a.mp3"
            f.write_bytes(b"")

            detector = _detector()
            detector.request_delay = 0
            detector.detect = lambda fp: GenreResult(
                filepath=Path(fp), genre="Hardcore", all_genres=["Hardcore"],
                source="existing",
            )
            detector._read_artist_title_tags = lambda p: ("Angerfist", "Titel")

            results = detector.detect_directory(d, recursive=False)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].artist, "Angerfist")
        # to_dict traegt den Artist mit — die GUI liest ihn aus dem Result-Dict.
        self.assertEqual(results[0].to_dict()["artist"], "Angerfist")


if __name__ == "__main__":
    unittest.main()
