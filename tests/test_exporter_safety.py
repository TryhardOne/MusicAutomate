"""Exporter: Kopier-/Tag-/Pfad-Sicherheit (Audit 2026-08-31).

- exporter.py:162: Ueberschreiben kopierte direkt auf den Zielpfad —
  shutil.copyfile truncatet das Ziel sofort; ein Netzabbruch zerstoerte
  die alte Library-Datei. Jetzt: .part-Datei + os.replace.
- (05.09.2026) Der Exporter schreibt KEINE Tags mehr — Artist/Titel aus dem
  Dateinamen setzt das Genre-Modul bereits in newTracks
  (GenreDetector._sync_tags_from_filename, siehe test_genre_filename_tags).
  Die Library-Kopie ist ein 1:1-Abbild der Quelle; das fruehere Tag-Write-
  Gate (Quelle nur nach erfolgreichem Tag-Write loeschen) entfaellt damit.
- exporter.py:63: Genre-Tag wanderte ungeprueft in os.path.join —
  Pfad-Traversal/absolute Pfade moeglich. Jetzt: Sanitizing + Guard.
"""

import itertools
import os
import tempfile
import unittest
import wave
from unittest import mock

import mutagen.id3
import mutagen.wave

from musicautomate.core import exporter as ex_mod
from musicautomate.core.exporter import Exporter


def _exporter(base, lib, dump):
    ex = Exporter.__new__(Exporter)
    ex._log = lambda *a, **k: None
    ex._base_dir = base
    ex._library_dir = lib
    ex._dump_dir = dump
    ex._reduce_dump_cover = False
    ex._dump_cover_max_px = 300
    ex._run_genre_title_name_adder = lambda: None
    return ex


class _Dirs(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = self._tmp.name
        self.src = os.path.join(root, "src")
        self.lib = os.path.join(root, "lib")
        self.dump = os.path.join(root, "dump")
        for d in (self.src, self.lib, self.dump):
            os.makedirs(d)

    def tearDown(self):
        self._tmp.cleanup()

    def _action(self, name, content=b"NEU"):
        src = os.path.join(self.src, name)
        with open(src, "wb") as f:
            f.write(content)
        return {
            "filename": name, "src": src,
            "dst": os.path.join(self.lib, "Techno", name),
            "genre": "Techno",
            "target_dir": os.path.join(self.lib, "Techno"),
            "target_dir_exists": False, "exists": False,
        }


class TestCopyIsByteIdentical(_Dirs):
    def test_library_kopie_ist_1zu1_abbild_ohne_tag_write(self):
        # Kein Tag-Write mehr im Exporter: Die Kopie entspricht der Quelle
        # byte-genau (Tags kommen aus dem Genre-Modul, siehe Docstring).
        action = self._action("Artist - Title.mp3", content=b"ID3-KRAM-DER-QUELLE")
        ex = _exporter(self.src, self.lib, self.dump)
        self.assertFalse(hasattr(ex, "_write_filename_tags"))
        self.assertFalse(hasattr(ex, "_get_genre"), "alter Einzel-Reader ist weg — scan() liest via _read_tags")
        stats = ex.execute([action], copy_to_dump=False)
        with open(action["dst"], "rb") as f:
            self.assertEqual(f.read(), b"ID3-KRAM-DER-QUELLE")
        self.assertEqual(stats["copied"], 1)
        self.assertEqual(stats["errors"], [])


class TestOverwriteAtomic(_Dirs):
    def test_kopierabbruch_zerstoert_alte_library_datei_nicht(self):
        action = self._action("t1.mp3")
        os.makedirs(action["target_dir"])
        with open(action["dst"], "wb") as f:
            f.write(b"ALTE-VERSION")

        def flaky_copy2(src, dst, **kw):
            # Netzabbruch mitten im Schreiben: Ziel anreissen, dann Fehler.
            with open(dst, "wb") as f:
                f.write(b"RUINE")
            raise OSError("Laufwerk weg")

        ex = _exporter(self.src, self.lib, self.dump)
        with mock.patch.object(ex_mod.shutil, "copy2", side_effect=flaky_copy2):
            stats = ex.execute([action], copy_to_dump=False)
        with open(action["dst"], "rb") as f:
            self.assertEqual(f.read(), b"ALTE-VERSION")
        self.assertTrue(os.path.exists(action["src"]))
        self.assertEqual(stats["deleted"], 0)
        # Keine .part-Leiche im Zielordner.
        leftovers = [x for x in os.listdir(action["target_dir"]) if x != "t1.mp3"]
        self.assertEqual(leftovers, [])


# Ein gueltiger MPEG-1-Layer-III-Frame (128 kbit/s, 44,1 kHz, stereo, 417 Byte):
# mutagen.mp3.MP3 verlangt echte Frames — ein reiner ID3-Block ist KEIN MP3.
_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413


def _write_id3(path, **frames):
    tags = mutagen.id3.ID3()
    for key, value in frames.items():
        tags[key] = getattr(mutagen.id3, key)(encoding=3, text=[value])
    tags.save(path, v2_version=3)


def _write_wav_id3(path, **frames):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8)
    audio = mutagen.wave.WAVE(path)
    audio.add_tags()
    for key, value in frames.items():
        audio.tags[key] = getattr(mutagen.id3, key)(encoding=3, text=[value])
    audio.tags.update_to_v23()
    audio.save(v2_version=3)


class TestFilenameTagGate(_Dirs):
    """scan() exportiert nur Dateien, deren Artist-/Titel-Tag zum Dateinamen
    passt (GenreDetector.expected_filename_tags) — der Exporter schreibt keine
    Tags mehr, also muss er abweichende Dateien ablehnen statt sie 1:1 falsch
    getaggt in die Library zu kopieren und die Quelle zu loeschen."""

    def _mp3(self, name, frames_of_audio=4, **frames):
        p = os.path.join(self.src, name)
        with open(p, "wb") as f:
            f.write(_MPEG_FRAME * frames_of_audio)
        _write_id3(p, **frames)
        return p

    def test_stale_title_tag_is_rejected(self):
        # Artist stimmt, Titel hinkt (Datei nach dem Scan umbenannt).
        self._mp3("Artist - Title (Extended Remix).mp3",
                  TCON="Techno", TPE1="Artist", TIT2="Title (Extended Mix)")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("Genre-Scan", errors[0])

    def test_header_only_mp3_is_not_exported(self):
        # Abgeschnittener Download: nur ID3-Block, kein einziger MPEG-Frame.
        # Frueher schuetzte MutagenFile (HeaderNotFoundError) davor, so eine
        # Datei zu exportieren und die Quelle zu loeschen — das muss bleiben.
        self._mp3("Artist - Title.mp3", frames_of_audio=0,
                  TCON="Techno", TPE1="Artist", TIT2="Title")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("Kein Genre", errors[0])

    def test_wav_matching_tags_are_planned(self):
        p = os.path.join(self.src, "Artist - Title.wav")
        _write_wav_id3(p, TCON="Techno", TPE1="Artist", TIT2="Title")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(errors, [])
        self.assertEqual([a["filename"] for a in actions], ["Artist - Title.wav"])

    def test_wav_stale_tags_are_rejected(self):
        p = os.path.join(self.src, "Artist - Title.wav")
        _write_wav_id3(p, TCON="Techno", TPE1="Uploader", TIT2="Title")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(actions, [])
        self.assertIn("Genre-Scan", errors[0])

    def test_matching_tags_are_planned(self):
        self._mp3("Artist - Title (feat. X) (Extended Mix).mp3",
                  TCON="Techno", TPE1="Artist", TIT2="Title (Extended Mix)")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(errors, [])
        self.assertEqual([a["filename"] for a in actions], ["Artist - Title (feat. X) (Extended Mix).mp3"])

    def test_stale_artist_tag_is_rejected_with_scan_hint(self):
        self._mp3("Artist - Title.mp3", TCON="Techno", TPE1="Falsch", TIT2="Title")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("Genre-Scan", errors[0])

    def test_missing_artist_title_tags_are_rejected(self):
        # Der HERESYS-Fall: Genre da (von Hand oder Fremd-Tag), TPE1/TIT2 fehlen.
        self._mp3("HERESYS - DROP THE BASS.mp3", TCON="Hard Techno")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)

    def test_file_without_schema_is_not_gated(self):
        self._mp3("track.mp3", TCON="Techno", TPE1="Wer auch immer")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(errors, [])
        self.assertEqual(len(actions), 1)

    def test_missing_genre_still_reported_first(self):
        self._mp3("Artist - Title.mp3", TPE1="Artist", TIT2="Title")
        actions, errors = _exporter(self.src, self.lib, self.dump).scan()
        self.assertEqual(actions, [])
        self.assertIn("Kein Genre", errors[0])


class TestGenreSanitizing(_Dirs):
    def _scan_with_genre(self, genre):
        src = os.path.join(self.src, "t1.mp3")
        open(src, "wb").close()
        ex = _exporter(self.src, self.lib, self.dump)
        ex._read_tags = lambda p: (genre, None, None, None)
        return ex.scan()

    def test_traversal_genre_wird_abgelehnt(self):
        actions, errors = self._scan_with_genre("..\\..\\Windows")
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)

    def test_absoluter_pfad_wird_abgelehnt(self):
        actions, errors = self._scan_with_genre("C:\\Temp\\boese")
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)

    def test_normales_genre_bleibt(self):
        actions, errors = self._scan_with_genre("Techno")
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["genre"], "Techno")
        self.assertEqual(errors, [])

    def test_platzhalter_wird_nie_exportiert(self):
        # Auch ohne Export-Kriterium 'Genre': sonst entstuende Library\CONFLICT.
        for genre in ("CONFLICT", "UNUSUAL", "Unknown", "conflict"):
            with self.subTest(genre=genre):
                actions, errors = self._scan_with_genre(genre)
                self.assertEqual(actions, [])
                self.assertEqual(errors, ["t1.mp3 -> Genre noch nicht entschieden"])


if __name__ == "__main__":
    unittest.main()
