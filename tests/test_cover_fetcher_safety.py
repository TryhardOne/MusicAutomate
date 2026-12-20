"""CoverArtFetcher: Loesch-/Match-/Tag-Sicherheit (Audit 2026-08-31).

- cover_fetcher.py:582: Verlustfreies WAV/FLAC wurde geloescht, sobald
  ffmpeg returncode 0 lieferte und die MP3 bloss existierte — ohne
  Groessen-/Lesbarkeits-Pruefung. Ein kaputtes/leeres Ergebnis
  vernichtete das Original endgueltig.
- cover_fetcher.py:681/331: score_candidate hatte keinen Artist-Floor —
  identischer Allerwelts-Titel + voellig fremder Artist kam ueber die
  38er-Schwelle und ein falsches Cover wurde eingebrannt.
- cover_fetcher.py:553: ID3v2.4->v2.3 schrieb fehlerfreie Dateien
  in-place um; ein Abbruch mitten im save zerstoerte die Datei auf dem Netzlaufwerk.
"""

import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core import cover_fetcher as cf_mod
from musicautomate.core.cover_fetcher import CoverArtFetcher, score_candidate


def _fetcher():
    f = CoverArtFetcher.__new__(CoverArtFetcher)
    f._log = lambda *a, **k: None
    return f


def _item(name, artists):
    return {"id": "x", "name": name, "artists": [{"name": a} for a in artists]}


class TestArtistFloor(unittest.TestCase):
    def _parsed(self):
        return {"base_title": "Paranoia", "artists": ["MBK"],
                "is_remix": False, "remix_artist": None}

    def test_fremder_artist_faellt_durch(self):
        score = score_candidate(self._parsed(), _item("Paranoia", ["Totally Different Guy"]))
        self.assertEqual(score, 0.0)

    def test_gleicher_artist_matcht(self):
        score = score_candidate(self._parsed(), _item("Paranoia", ["MBK"]))
        self.assertGreaterEqual(score, 38)


class TestConvertVerify(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.src = os.path.join(self._tmp.name, "track.wav")
        with open(self.src, "wb") as f:
            f.write(b"WAVE" * 5000)
        self.mp3 = os.path.join(self._tmp.name, "track.mp3")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, fake_run):
        f = _fetcher()
        f._find_ffmpeg = lambda: "C:/fake/ffmpeg.exe"
        with mock.patch.object(cf_mod.subprocess, "run", side_effect=fake_run):
            return f._convert_to_mp3([self.src], [self.src])

    def test_leere_mp3_loescht_quelle_nicht(self):
        def fake_run(cmd, **kw):
            open(self.mp3, "wb").close()  # ffmpeg "erfolgreich", aber 0 Bytes
            return mock.Mock(returncode=0, stderr="")

        result = self._run(fake_run)
        self.assertTrue(os.path.exists(self.src))
        self.assertNotIn(self.mp3, result)

    def test_verifizierte_mp3_ersetzt_quelle(self):
        def fake_run(cmd, **kw):
            with open(self.mp3, "wb") as fh:
                fh.write(b"MP3!" * 5000)
            return mock.Mock(returncode=0, stderr="")

        f = _fetcher()
        f._find_ffmpeg = lambda: "C:/fake/ffmpeg.exe"
        with mock.patch.object(cf_mod.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(CoverArtFetcher, "_verify_mp3", return_value=True):
            result = f._convert_to_mp3([self.src], [self.src])
        self.assertFalse(os.path.exists(self.src))
        self.assertIn(self.mp3, result)


class TestId3ConversionSafety(unittest.TestCase):
    def test_abbruch_beim_v23_save_zerstoert_datei_nicht(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fp = os.path.join(tmp.name, "t.mp3")
        with open(fp, "wb") as f:
            f.write(b"ORIGINAL" * 200)

        class _RuinID3:
            version = (2, 4, 0)

            def __init__(self, path):
                self._path = path

            def update_to_v23(self):
                pass

            def save(self, path=None, v2_version=3):
                target = path or self._path
                with open(target, "wb") as fh:
                    fh.write(b"RUINE")
                raise OSError("Abbruch mitten im Schreiben")

        with mock.patch.object(cf_mod, "ID3", _RuinID3):
            _fetcher()._convert_id3_versions([(fp, "ok")])
        with open(fp, "rb") as f:
            self.assertEqual(f.read(), b"ORIGINAL" * 200)


if __name__ == "__main__":
    unittest.main()
