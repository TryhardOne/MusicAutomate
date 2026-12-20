"""Cover-Modul: Tags des Genre-Moduls ueberleben die WAV->MP3-Konvertierung.

ffmpeg mit -map_metadata 0 laesst den RIFF-INFO-Chunk der Quelle (IART/INAM/
IGNR des Uploaders) ueber den ID3-Chunk gewinnen, den der Genre-Scan in die
WAV geschrieben hat. Die MP3 truege dann wieder Fremd-Tags, und das Export-
Gate lehnte eine korrekt gescannte Datei ab (Review 05.09.2026). Darum zieht
_convert_to_mp3 nach erfolgreicher Konvertierung Artist/Titel aus dem
Dateinamen und den Genre-Tag der Quelle in die MP3 nach — VOR dem Loeschen der
Quelle. ffmpeg wird hier gestubbt: der Stub schreibt eine MP3 mit genau den
'falschen' Uploader-Tags, die ffmpeg im Fehlerfall produzieren wuerde.

Lauf: py -m pytest tests/test_cover_convert_tags.py
"""

import os
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import mutagen.id3
import mutagen.mp3
import mutagen.wave

from musicautomate.core import cover_fetcher as cf_mod
from musicautomate.core.cover_fetcher import CoverArtFetcher

_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413

_MARKER_KEY = "MUSICAUTOMATE_GENRE"


def _marker_frame(value: str):
    return mutagen.id3.TXXX(encoding=3, desc=_MARKER_KEY, text=[value])


def _marker_of(tags) -> str | None:
    frame = tags.get("TXXX:" + _MARKER_KEY)
    return str(frame.text[0]) if frame is not None and frame.text else None


def _fetcher(log):
    f = CoverArtFetcher.__new__(CoverArtFetcher)
    f._log = log
    return f


def _make_wav(path: Path, marker=None, **frames):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8)
    audio = mutagen.wave.WAVE(str(path))
    audio.add_tags()
    for key, value in frames.items():
        audio.tags[key] = getattr(mutagen.id3, key)(encoding=3, text=[value])
    if marker is not None:
        audio.tags.add(_marker_frame(marker))
    audio.tags.update_to_v23()
    audio.save(v2_version=3)


def _fake_ffmpeg_writing(mp3_tags: dict, marker=None):
    """subprocess.run-Ersatz: legt die Ziel-MP3 (letztes argv-Element) mit den
    angegebenen Tags an — so, als haette ffmpeg die INFO-Werte uebernommen.
    marker: zusaetzlich ein TXXX-Genre-Marker (-map_metadata 0 kopiert ihn
    bedingungslos aus der Quelle)."""
    def run(argv, **_kwargs):
        mp3_path = argv[-1]
        with open(mp3_path, "wb") as f:
            f.write(_MPEG_FRAME * 4)
        tags = mutagen.id3.ID3()
        for key, value in mp3_tags.items():
            tags[key] = getattr(mutagen.id3, key)(encoding=3, text=[value])
        if marker is not None:
            tags.add(_marker_frame(marker))
        tags.save(mp3_path, v2_version=3)
        return subprocess.CompletedProcess(argv, 0, "", "")
    return run


class ReapplyTagsAfterConversionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.logs = []

    def _convert(self, wav: Path, mp3_tags: dict, marker=None) -> str:
        f = _fetcher(self.logs.append)
        with mock.patch.object(cf_mod.subprocess, "run", side_effect=_fake_ffmpeg_writing(mp3_tags, marker=marker)), \
                mock.patch.object(CoverArtFetcher, "_find_ffmpeg", staticmethod(lambda: "ffmpeg")), \
                mock.patch.object(CoverArtFetcher, "_verify_mp3", staticmethod(lambda s, m: True)):
            out = f._convert_to_mp3([str(wav)], [str(wav)])
        self.assertEqual(len(out), 1)
        return out[0]

    def test_filename_tags_and_source_genre_survive_conversion(self):
        wav = self.dir / "Correct Artist - Correct Title (Extended Mix).wav"
        _make_wav(wav, TPE1="Correct Artist", TIT2="Correct Title (Extended Mix)", TCON="Hard Techno")
        mp3 = self._convert(wav, {"TPE1": "Uploader Original", "TIT2": "track01 master", "TCON": "Electronic"})
        tags = mutagen.mp3.MP3(mp3).tags
        self.assertEqual(list(tags["TPE1"].text), ["Correct Artist"])
        self.assertEqual(list(tags["TIT2"].text), ["Correct Title (Extended Mix)"])
        self.assertEqual(list(tags["TCON"].text), ["Hard Techno"])
        self.assertEqual(tags.version[:2], (2, 3))
        self.assertFalse(wav.exists(), "Quelle wird erst NACH dem Nachziehen geloescht")

    def test_conversion_with_intact_tags_is_left_alone(self):
        wav = self.dir / "Artist - Title.wav"
        _make_wav(wav, TPE1="Artist", TIT2="Title", TCON="Techno")
        mp3 = self._convert(wav, {"TPE1": "Artist", "TIT2": "Title", "TCON": "Techno"})
        tags = mutagen.mp3.MP3(mp3).tags
        self.assertEqual(list(tags["TPE1"].text), ["Artist"])
        self.assertEqual(list(tags["TCON"].text), ["Techno"])

    def test_source_without_genre_does_not_invent_one(self):
        wav = self.dir / "Artist - Title.wav"
        _make_wav(wav, TPE1="Artist", TIT2="Title")
        mp3 = self._convert(wav, {"TPE1": "Uploader", "TIT2": "x", "TCON": "Electronic"})
        tags = mutagen.mp3.MP3(mp3).tags
        self.assertEqual(list(tags["TPE1"].text), ["Artist"])
        # Fremd-Genre bleibt stehen (Quelle hatte keins) — Sache des Genre-Scans.
        self.assertEqual(list(tags["TCON"].text), ["Electronic"])

    def test_reapply_failure_is_logged_not_fatal(self):
        wav = self.dir / "Artist - Title.wav"
        _make_wav(wav, TPE1="Artist", TIT2="Title", TCON="Techno")
        with mock.patch.object(cf_mod.GenreDetector, "bare", side_effect=RuntimeError("kaputt")):
            mp3 = self._convert(wav, {"TPE1": "Uploader", "TIT2": "x"})
        self.assertTrue(os.path.isfile(mp3))
        self.assertTrue(any("nicht nachgezogen" in m for m in self.logs))

    # --- Genre-Marker-Abgleich ------------------------------------------

    def test_confirmed_source_marker_lands_in_mp3(self):
        wav = self.dir / "Artist - Title.wav"
        _make_wav(wav, marker="1:manual:Hard Techno", TPE1="Artist", TIT2="Title", TCON="Hard Techno")
        mp3 = self._convert(wav, {"TPE1": "Artist", "TIT2": "Title", "TCON": "Electronic"})
        tags = mutagen.mp3.MP3(mp3).tags
        self.assertEqual(list(tags["TCON"].text), ["Hard Techno"])
        self.assertEqual(_marker_of(tags), "1:manual:Hard Techno")

    def test_unconfirmed_source_marker_copied_by_ffmpeg_is_deleted(self):
        wav = self.dir / "Artist - Title.wav"
        _make_wav(wav, TPE1="Artist", TIT2="Title", TCON="Techno")
        mp3 = self._convert(wav, {"TPE1": "Artist", "TIT2": "Title", "TCON": "Techno"},
                            marker="1:manual:Techno")
        tags = mutagen.mp3.MP3(mp3).tags
        self.assertIsNone(_marker_of(tags))
        self.assertEqual(list(tags["TCON"].text), ["Techno"])

    def test_source_without_genre_drops_copied_marker(self):
        wav = self.dir / "Artist - Title.wav"
        _make_wav(wav, TPE1="Artist", TIT2="Title")
        mp3 = self._convert(wav, {"TPE1": "Artist", "TIT2": "Title", "TCON": "Electronic"},
                            marker="1:manual:Electronic")
        tags = mutagen.mp3.MP3(mp3).tags
        # Fremd-Genre bleibt (Sache des Genre-Scans), der mitkopierte Marker nicht.
        self.assertEqual(list(tags["TCON"].text), ["Electronic"])
        self.assertIsNone(_marker_of(tags))


if __name__ == "__main__":
    unittest.main()
