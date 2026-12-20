"""Genre-Modul: Artist-/Titel-Tags aus dem Dateinamen (ID3v2.3).

Der Dateiname 'Artist1, Artist2 - Title (Mix)' ist projektweit die Wahrheit.
Frueher schrieb erst der Exporter beim Kopieren in die Library TPE1/TIT2
daraus — bis dahin zeigte die Artist-Spalte im Genre-Modul '?' (z.B. bei
SoundCloud-WAVs ohne Metadaten, 'HERESYS - DROP THE BASS', 05.09.2026).
Jetzt erledigt das GenreDetector.detect() als ersten Schritt; der Exporter
fasst Tags nicht mehr an.

Regeln:
  * Split am ERSTEN ' - '. Ohne Schema bleiben die Tags unangetastet.
  * Artist-Tag = Artist-Teil wie im Namen (komma-separiert).
  * Titel-Tag = Titel-Teil durch die Titel-Bereinigung des Moduls
    (Feature-Klammer raus, Leerzeichen vor '(' reduziert) — der Dateiname
    behaelt den Feature-Credit, der Tag nicht (wie _normalize_title_tag).
  * Dateiname ist autoritativ: abweichende Tags werden ueberschrieben.
  * Kein Write, wenn die Tags schon stimmen (music_dir kann ein Cloud-Laufwerk sein).
  * MP3/WAV: ID3v2.3 (projektweites Invariant).

Lauf: py -m pytest tests/test_genre_filename_tags.py
"""

import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import mutagen.id3
import mutagen.wave


def _detector():
    """GenreDetector ohne Config-Zugriff (wie in _TagWriteTask)."""
    from musicautomate.core.genre_detector import GenreDetector
    d = GenreDetector.__new__(GenreDetector)
    d._log = lambda msg: None
    d.spotify_fallback = False
    d.request_delay = 0
    return d


def _mp3(dirpath: Path, name: str) -> Path:
    """Leere .mp3 — mutagen fuegt den ID3-Header beim Save selbst ein."""
    p = dirpath / name
    p.write_bytes(b"")
    return p


def _wav(dirpath: Path, name: str) -> Path:
    p = dirpath / name
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8)
    return p


def _write_id3(p: Path, v2_version: int = 4, **frames: str) -> None:
    """Schreibt Text-Frames (TPE1/TIT2/TCON) — Default v2.4, um zu pruefen,
    dass das Modul nach v2.3 zurueckbaut."""
    try:
        tags = mutagen.id3.ID3(str(p))
    except mutagen.id3.ID3NoHeaderError:
        tags = mutagen.id3.ID3()
    for key, value in frames.items():
        cls = getattr(mutagen.id3, key)
        tags[key] = cls(encoding=3, text=[value])
    tags.save(str(p), v2_version=v2_version)


def _id3(p: Path) -> mutagen.id3.ID3:
    return mutagen.id3.ID3(str(p))


def _text(tags, key: str):
    fr = tags.get(key)
    return list(fr.text) if fr else None


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)


class SyncFromFilenameMp3Tests(_Tmp):
    def test_writes_artist_and_title_from_filename_as_v23(self):
        p = _mp3(self.dir, "Artist1, Artist2 - Title (Extended Mix).mp3")
        ok = _detector()._sync_tags_from_filename(p)
        self.assertTrue(ok)
        tags = _id3(p)
        self.assertEqual(_text(tags, "TPE1"), ["Artist1, Artist2"])
        self.assertEqual(_text(tags, "TIT2"), ["Title (Extended Mix)"])
        self.assertEqual(tags.version[:2], (2, 3))

    def test_title_tag_drops_feature_bracket_filename_keeps_it(self):
        p = _mp3(self.dir, "Artist - Title (feat. X) (Extended Mix).mp3")
        _detector()._sync_tags_from_filename(p)
        tags = _id3(p)
        self.assertEqual(_text(tags, "TIT2"), ["Title (Extended Mix)"])
        self.assertEqual(_text(tags, "TPE1"), ["Artist"])
        self.assertTrue(p.exists(), "Dateiname darf nicht angefasst werden")

    def test_overwrites_existing_tags_filename_is_truth(self):
        p = _mp3(self.dir, "HERESYS - DROP THE BASS.mp3")
        _write_id3(p, TPE1="Falsch", TIT2="Ganz anders", TCON="Hard Techno")
        _detector()._sync_tags_from_filename(p)
        tags = _id3(p)
        self.assertEqual(_text(tags, "TPE1"), ["HERESYS"])
        self.assertEqual(_text(tags, "TIT2"), ["DROP THE BASS"])
        # Andere Frames bleiben erhalten.
        self.assertEqual(_text(tags, "TCON"), ["Hard Techno"])
        # v2.4-Quelle wird auf das v2.3-Invariant zurueckgebaut.
        self.assertEqual(tags.version[:2], (2, 3))

    def test_without_schema_tags_untouched(self):
        p = _mp3(self.dir, "track.mp3")
        _write_id3(p, TPE1="Keep", TIT2="Keep Title")
        with mock.patch.object(mutagen.id3.ID3, "save") as save:
            ok = _detector()._sync_tags_from_filename(p)
        self.assertTrue(ok, "kein Schema ist ein legitimer No-op")
        save.assert_not_called()
        tags = _id3(p)
        self.assertEqual(_text(tags, "TPE1"), ["Keep"])
        self.assertEqual(_text(tags, "TIT2"), ["Keep Title"])

    def test_empty_artist_or_title_part_is_no_schema(self):
        for name in (" - Title.mp3", "Artist - .mp3"):
            p = _mp3(self.dir, name)
            _write_id3(p, TPE1="Keep")
            with mock.patch.object(mutagen.id3.ID3, "save") as save:
                _detector()._sync_tags_from_filename(p)
            save.assert_not_called()
            self.assertEqual(_text(_id3(p), "TPE1"), ["Keep"], name)

    def test_no_rewrite_when_tags_already_match(self):
        p = _mp3(self.dir, "Artist - Title (Extended Mix).mp3")
        _write_id3(p, v2_version=3, TPE1="Artist", TIT2="Title (Extended Mix)")
        with mock.patch.object(mutagen.id3.ID3, "save") as save:
            ok = _detector()._sync_tags_from_filename(p)
        self.assertTrue(ok)
        save.assert_not_called()

    def test_matching_v24_tags_are_rewritten_as_v23(self):
        # Werte stimmen, aber der Tag ist v2.4 (Alt-Exporter): der Sync muss
        # trotzdem schreiben, sonst bliebe das v2.3-Invariant verletzt.
        p = _mp3(self.dir, "Artist - Title.mp3")
        _write_id3(p, v2_version=4, TPE1="Artist", TIT2="Title")
        self.assertEqual(_id3(p).version[:2], (2, 4))
        ok = _detector()._sync_tags_from_filename(p)
        self.assertTrue(ok)
        tags = _id3(p)
        self.assertEqual(_text(tags, "TPE1"), ["Artist"])
        self.assertEqual(_text(tags, "TIT2"), ["Title"])
        self.assertEqual(tags.version[:2], (2, 3))

    def test_expected_filename_tags_helper(self):
        from musicautomate.core.genre_detector import GenreDetector
        self.assertEqual(
            GenreDetector.expected_filename_tags("A, B - Title (feat. X)  (Extended Mix)"),
            ("A, B", "Title (Extended Mix)"),
        )
        self.assertIsNone(GenreDetector.expected_filename_tags("track"))
        self.assertIsNone(GenreDetector.expected_filename_tags(" - Title"))
        self.assertIsNone(GenreDetector.expected_filename_tags("Artist - "))

    def test_write_error_returns_false(self):
        p = _mp3(self.dir, "Artist - Title.mp3")
        with mock.patch.object(mutagen.id3.ID3, "save", side_effect=OSError("Laufwerk weg")):
            ok = _detector()._sync_tags_from_filename(p)
        self.assertFalse(ok)


class SyncFromFilenameWavTests(_Tmp):
    def test_wav_gets_artist_title_as_v23(self):
        p = _wav(self.dir, "Miss K8 - Raiders Of Rampage.wav")
        ok = _detector()._sync_tags_from_filename(p)
        self.assertTrue(ok)
        audio = mutagen.wave.WAVE(str(p))
        self.assertEqual(_text(audio.tags, "TPE1"), ["Miss K8"])
        self.assertEqual(_text(audio.tags, "TIT2"), ["Raiders Of Rampage"])
        self.assertEqual(audio.tags.version[:2], (2, 3))

    def test_wav_overwrites_existing_v24_tags(self):
        p = _wav(self.dir, "Partyraiser - Hardcore.wav")
        audio = mutagen.wave.WAVE(str(p))
        audio.add_tags()
        audio.tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=["Falsch"])
        audio.save()  # mutagen-Default: v2.4
        _detector()._sync_tags_from_filename(p)
        audio = mutagen.wave.WAVE(str(p))
        self.assertEqual(_text(audio.tags, "TPE1"), ["Partyraiser"])
        self.assertEqual(_text(audio.tags, "TIT2"), ["Hardcore"])
        self.assertEqual(audio.tags.version[:2], (2, 3))


class DetectIntegrationTests(_Tmp):
    def test_detect_with_existing_genre_still_syncs_tags(self):
        # Der Early-Return bei vorhandenem Genre darf den Sync nicht ueberspringen —
        # genau der HERESYS-Fall: TCON da, TPE1/TIT2 fehlen.
        p = _mp3(self.dir, "HERESYS - DROP THE BASS.mp3")
        _write_id3(p, v2_version=3, TCON="Hard Techno")
        r = _detector().detect(p)
        self.assertEqual(r.source, "existing")
        tags = _id3(p)
        self.assertEqual(_text(tags, "TPE1"), ["HERESYS"])
        self.assertEqual(_text(tags, "TIT2"), ["DROP THE BASS"])
        self.assertEqual(tags.version[:2], (2, 3))

    def test_detect_directory_reports_artist_from_filename(self):
        p = _mp3(self.dir, "HERESYS - DROP THE BASS.mp3")
        _write_id3(p, v2_version=3, TCON="Hard Techno")
        results = _detector().detect_directory(self.dir, recursive=False)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].artist, "HERESYS")

    def test_genre_lookup_sees_filename_not_stale_tags(self):
        p = _mp3(self.dir, "HERESYS - DROP THE BASS.mp3")
        _write_id3(p, TPE1="Falsch", TIT2="Ganz anders")
        d = _detector()
        seen = []

        class _Beatport:
            errored = False

            def find_genre(self, artist, title):
                seen.append((artist, title))
                return "Hard Techno"

        def fake_spotify(artist, title):
            seen.append((artist, title))
            return ["hard techno"]

        d.beatport_login = True
        d._bp = _Beatport()
        d.spotify_fallback = True
        d.spotify_client_id = d.spotify_client_secret = "0123456789abcdef0123456789abcdef"
        d._search_spotify_genres = fake_spotify
        r = d.detect(p)
        self.assertEqual(seen, [("HERESYS", "DROP THE BASS")] * 2)
        self.assertEqual(r.genre, "Hard Techno")
        tags = _id3(p)
        self.assertEqual(_text(tags, "TCON"), ["Hard Techno"])
        self.assertEqual(tags.version[:2], (2, 3))

    def test_sync_runs_on_normalized_filename(self):
        # Erst Dateinamen-Normalisierung ('Track  (Mix)' -> 'Track (Mix)'),
        # dann Sync vom NEUEN Namen.
        p = _mp3(self.dir, "Artist - Track  (Extended Mix).mp3")
        _write_id3(p, v2_version=3, TCON="Techno")
        r = _detector().detect(p)
        self.assertEqual(r.filepath.name, "Artist - Track (Extended Mix).mp3")
        self.assertEqual(_text(_id3(r.filepath), "TIT2"), ["Track (Extended Mix)"])


class NormalizeTitleTagWavV23Tests(_Tmp):
    def test_wav_title_normalize_keeps_v23(self):
        p = _wav(self.dir, "track.wav")  # kein Schema -> nur _normalize_title_tag greift
        audio = mutagen.wave.WAVE(str(p))
        audio.add_tags()
        audio.tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=["Track  (Extended Mix)"])
        audio.save()  # v2.4
        _detector()._normalize_title_tag(p)
        audio = mutagen.wave.WAVE(str(p))
        self.assertEqual(_text(audio.tags, "TIT2"), ["Track (Extended Mix)"])
        self.assertEqual(audio.tags.version[:2], (2, 3))


if __name__ == "__main__":
    unittest.main()
