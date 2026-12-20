"""core.file_claim: der Core meldet eine Datei unmittelbar vor rename /
replace / delete an — und NUR dann.

Teil des Umbaus vom 21.11.2026 (Vorhoer-Player dateigenau freigeben, siehe
tests/test_preview_player_claims.py). Bis dahin gab die BasePage beim Start
jedes Genre-/Cover-/MP3Gain-Laufs pauschal den Player frei, obwohl diese
Laeufe eine bereits verarbeitete Datei gar nicht anfassen:

  Genre    benennt nur um, wenn der Dateiname mehrfache Leerzeichen vor '(' hat
           (GenreDetector._normalize_filename), und schreibt Tags nur in
           Dateien, denen noch etwas fehlt (Artist/Titel aus dem Dateinamen,
           Titel-Bereinigung, Genre) — in place, aber der Tag-Umbau kann die
           Audio-Bytes der ganzen Datei verschieben.
  Cover    ersetzt nur ID3v2.4-MP3s (.v23tmp + os.replace), loescht die
           WAV/FLAC/AIFF-Quelle nach der Konvertierung und schreibt das Cover
           nur in Dateien, denen eines fehlt (der Tag-Umbau verschiebt dabei
           alle Audio-Bytes).
  MP3Gain  laesst mp3gain nur auf noch nicht analysierte Dateien los.

Diese Tests nageln fest: fuer eine bereits verarbeitete Datei wird NICHTS
angemeldet (der Player spielt weiter), fuer eine Datei, die wirklich
umbenannt/ersetzt/geloescht wird, genau diese — vor der Operation, mit Abmelden
danach, auch im Fehlerfall.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mutagen.id3

from musicautomate.core import cover_fetcher as cf_mod
from musicautomate.core import file_claim
from musicautomate.core.cover_fetcher import CoverArtFetcher
from musicautomate.core.genre_detector import GenreDetector
from musicautomate.core.mp3gain import MP3Gain

_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413
_JPEG = b"\xff\xd8\xff\xe0" + b"cover-bytes" * 8


class _Claim:
    """Zeichnet acquire/release auf (nur Dateinamen) und haelt fest, welche
    der Dateien beim Anmelden auf der Platte lagen."""

    def __init__(self):
        self.events = []
        self.existing_at_acquire = []

    def acquire(self, paths):
        self.events.append(("acquire", [os.path.basename(p) for p in paths]))
        self.existing_at_acquire.append([os.path.basename(p) for p in paths if os.path.exists(p)])

    def release(self, paths):
        self.events.append(("release", [os.path.basename(p) for p in paths]))


def _mp3(path, version=3, cover=None, genre=None, marker=None):
    with open(path, "wb") as fh:
        fh.write(_MPEG_FRAME * 4)
    tags = mutagen.id3.ID3()
    stem = os.path.splitext(os.path.basename(path))[0]
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist])
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[title])
    if genre:
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
    if marker:
        tags.add(mutagen.id3.TXXX(encoding=3, desc="MUSICAUTOMATE_GENRE", text=[marker]))
    if cover is not None:
        tags["APIC"] = mutagen.id3.APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover)
    tags.save(path, v2_version=version)
    return path


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name
        self.claim = _Claim()
        self.logs = []

    def _p(self, name):
        return os.path.join(self.dir, name)


class ExclusiveTests(unittest.TestCase):
    def test_without_claim_it_is_a_plain_block(self):
        ran = []
        with file_claim.exclusive(None, "a.mp3"):
            ran.append(1)
        self.assertEqual(ran, [1])

    def test_acquire_before_and_release_after(self):
        claim = _Claim()
        with file_claim.exclusive(claim, "x/a.mp3", Path("x/b.mp3"), None):
            claim.events.append("work")
        self.assertEqual(claim.events, [
            ("acquire", ["a.mp3", "b.mp3"]), "work", ("release", ["a.mp3", "b.mp3"]),
        ])

    def test_release_also_after_a_failed_operation(self):
        claim = _Claim()
        with self.assertRaises(PermissionError):
            with file_claim.exclusive(claim, "a.mp3"):
                raise PermissionError("WinError 32")
        self.assertEqual(claim.events[-1], ("release", ["a.mp3"]))

    def test_a_failing_claim_never_blocks_the_operation(self):
        # Die Freigabe ist Komfort fuer den Player — die Datei-Operation hat
        # ihre eigenen Fehlerpfade und laeuft in jedem Fall.
        class _Broken:
            def acquire(self, paths):
                raise RuntimeError("GUI weg")

            def release(self, paths):
                raise RuntimeError("GUI weg")

        ran = []
        with file_claim.exclusive(_Broken(), "a.mp3"):
            ran.append(1)
        self.assertEqual(ran, [1])


class GenreRenameTests(_Tmp):
    def _detector(self):
        detector = GenreDetector.bare(self.logs.append)
        detector.file_claim = self.claim
        return detector

    def test_default_is_no_claim(self):
        self.assertIsNone(GenreDetector.bare().file_claim)

    def test_rename_claims_old_and_new_name(self):
        old = _mp3(self._p("Artist - Title  (Extended Mix).mp3"))
        new_path = self._detector()._normalize_filename(Path(old))
        self.assertEqual(new_path.name, "Artist - Title (Extended Mix).mp3")
        self.assertTrue(new_path.exists())
        self.assertEqual(self.claim.events, [
            ("acquire", ["Artist - Title  (Extended Mix).mp3", "Artist - Title (Extended Mix).mp3"]),
            ("release", ["Artist - Title  (Extended Mix).mp3", "Artist - Title (Extended Mix).mp3"]),
        ])
        # Angemeldet VOR dem Umbenennen: da lag noch der alte Name.
        self.assertEqual(self.claim.existing_at_acquire, [["Artist - Title  (Extended Mix).mp3"]])

    def test_clean_name_claims_nothing(self):
        path = _mp3(self._p("Artist - Title (Extended Mix).mp3"))
        self.assertEqual(self._detector()._normalize_filename(Path(path)), Path(path))
        self.assertEqual(self.claim.events, [])

    def test_name_collision_claims_nothing(self):
        old = _mp3(self._p("Artist - Title  (Extended Mix).mp3"))
        _mp3(self._p("Artist - Title (Extended Mix).mp3"))
        self.assertEqual(self._detector()._normalize_filename(Path(old)), Path(old))
        self.assertEqual(self.claim.events, [])

    def test_scan_claims_a_file_right_before_it_writes_its_tags(self):
        # Review 21.11.2026: seit Vorhoeren im Lauf erlaubt ist, kann der Scan
        # auf eine gerade abgespielte, noch unverarbeitete Datei treffen. Ein
        # neuer Tag am Dateianfang schiebt den ganzen Audio-Strom nach hinten
        # — angemeldet wird genau dann, wenn wirklich geschrieben wird.
        path = self._p("Artist - Title (feat. Guest).mp3")
        with open(path, "wb") as fh:
            fh.write(_MPEG_FRAME * 4)               # noch gar kein Tag
        name = os.path.basename(path)
        detector = self._detector()
        self.assertTrue(detector._sync_tags_from_filename(Path(path)))
        self.assertEqual(self.claim.events, [("acquire", [name]), ("release", [name])])
        self.assertEqual(str(mutagen.id3.ID3(path)["TPE1"].text[0]), "Artist")
        self.claim.events.clear()
        # Tags stimmen jetzt: der zweite Durchlauf schreibt und meldet nichts.
        self.assertTrue(detector._sync_tags_from_filename(Path(path)))
        self.assertEqual(self.claim.events, [])

    def test_scan_claims_for_the_genre_write_and_the_title_cleanup(self):
        path = _mp3(self._p("Artist - Title.mp3"))
        name = os.path.basename(path)
        detector = self._detector()
        self.assertTrue(detector._write_genre_tag(Path(path), "Techno", source="lastfm"))
        self.assertEqual(self.claim.events, [("acquire", [name]), ("release", [name])])
        self.claim.events.clear()
        tags = mutagen.id3.ID3(path)
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=["Title  (Extended Mix)"])
        tags.save(path, v2_version=3)
        detector._normalize_title_tag(Path(path))
        self.assertEqual(str(mutagen.id3.ID3(path)["TIT2"].text[0]), "Title (Extended Mix)")
        self.assertEqual(self.claim.events, [("acquire", [name]), ("release", [name])])

    def test_manual_edits_never_claim(self):
        # Wer in der Tabelle (oder im Export-Dialog) ein Genre bestaetigt, hoert
        # den Track dabei gerade: diese Wege nutzen bare() ohne file_claim.
        path = _mp3(self._p("Artist - Title.mp3"))
        self.assertTrue(GenreDetector.bare()._write_genre_tag(Path(path), "Techno", source="manual"))
        self.assertEqual(self.claim.events, [])

    def test_already_processed_track_is_not_claimed_by_a_scan(self):
        # Der Fall des Nutzers: Genre bestaetigt, Tags stimmen, Name sauber —
        # der Scan liest die Datei nur. Der Player darf sie weiter halten.
        path = _mp3(self._p("Artist - Title (Extended Mix).mp3"),
                    genre="Techno", marker="1:manual:Techno")
        before = Path(path).read_bytes()
        result = self._detector().detect(path)
        self.assertEqual(result.genre, "Techno")
        self.assertEqual(self.claim.events, [])
        self.assertEqual(Path(path).read_bytes(), before)


class MP3GainTests(_Tmp):
    def _run(self, analyzed):
        gain = MP3Gain.__new__(MP3Gain)
        gain._log = self.logs.append
        gain.file_claim = self.claim
        path = _mp3(self._p("Artist - Title.mp3"))
        calls = []

        def run_mp3gain(filepath):
            calls.append(("mp3gain", list(self.claim.events)))
            return {"filepath": filepath, "filename": os.path.basename(filepath), "status": "ok",
                    "applied_db": 1.5}

        with mock.patch.object(MP3Gain, "is_available", lambda self: True), \
             mock.patch.object(MP3Gain, "_load_analyzed", lambda self: {}), \
             mock.patch.object(MP3Gain, "_load_results", lambda self: {}), \
             mock.patch.object(MP3Gain, "_save_analyzed", lambda self, index: None), \
             mock.patch.object(MP3Gain, "_save_results", lambda self, store: None), \
             mock.patch.object(MP3Gain, "_is_analyzed", lambda self, fp, index: analyzed), \
             mock.patch.object(MP3Gain, "_has_marker", lambda self, fp: True), \
             mock.patch.object(MP3Gain, "_write_marker", lambda self, fp: None), \
             mock.patch.object(MP3Gain, "_mark_analyzed", lambda self, index, fp: None), \
             mock.patch.object(MP3Gain, "_remember_result", lambda self, store, fp, r: None), \
             mock.patch.object(MP3Gain, "_stored_result", lambda self, store, fp: {}), \
             mock.patch.object(MP3Gain, "_run_mp3gain", lambda self, fp: run_mp3gain(fp)):
            result = gain.process([{"filepath": path, "filename": "Artist - Title.mp3"}])
        return result, calls

    def test_default_is_no_claim(self):
        self.assertIsNone(MP3Gain.file_claim)

    def test_already_analyzed_track_is_not_claimed(self):
        result, calls = self._run(analyzed=True)
        self.assertEqual(result["results"][0]["status"], "already")
        self.assertEqual(calls, [])
        self.assertEqual(self.claim.events, [])

    def test_pending_track_is_claimed_around_mp3gain(self):
        result, calls = self._run(analyzed=False)
        self.assertEqual(result["results"][0]["status"], "ok")
        # mp3gain lief, als die Datei schon angemeldet (und noch nicht wieder
        # abgemeldet) war.
        self.assertEqual(calls, [("mp3gain", [("acquire", ["Artist - Title.mp3"])])])
        self.assertEqual(self.claim.events, [
            ("acquire", ["Artist - Title.mp3"]), ("release", ["Artist - Title.mp3"]),
        ])


class CoverTests(_Tmp):
    def _fetcher(self):
        fetcher = CoverArtFetcher.__new__(CoverArtFetcher)
        fetcher._log = self.logs.append
        fetcher.file_claim = self.claim
        return fetcher

    def test_default_is_no_claim(self):
        self.assertIsNone(CoverArtFetcher.file_claim)

    def test_v24_file_is_claimed_for_the_replace(self):
        path = _mp3(self._p("Artist - Title.mp3"), version=4, cover=_JPEG)
        self._fetcher()._convert_id3_versions([(path, "ok")])
        self.assertEqual(mutagen.id3.ID3(path).version, (2, 3, 0))
        self.assertEqual(self.claim.events, [
            ("acquire", ["Artist - Title.mp3"]), ("release", ["Artist - Title.mp3"]),
        ])

    def test_v23_file_is_not_claimed(self):
        # Bereits verarbeitet: Cover ok, ID3v2.3 — der Lauf liest nur.
        path = _mp3(self._p("Artist - Title.mp3"), version=3, cover=_JPEG)
        before = Path(path).read_bytes()
        self._fetcher()._convert_id3_versions([(path, "ok")])
        self.assertEqual(self.claim.events, [])
        self.assertEqual(Path(path).read_bytes(), before)

    def test_track_with_good_cover_is_not_claimed(self):
        path = _mp3(self._p("Artist - Title.mp3"), cover=_JPEG)
        self.assertEqual(self._fetcher()._process_file(path, "Artist - Title.mp3", None, "[1/1]"), "skipped")
        self.assertEqual(self.claim.events, [])

    def test_embedding_a_cover_claims_the_file(self):
        # Der Tag waechst um das Bild: mutagen verschiebt dabei alle
        # Audio-Bytes — eine laufende Wiedergabe saehe eine andere Datei.
        path = _mp3(self._p("Artist - Title.mp3"))
        fetcher = self._fetcher()
        fetcher._search_spotify = lambda sp, parsed: {
            "name": "Title", "artists": [{"name": "Artist"}],
            "album": {"images": [{"url": "https://example.invalid/c.jpg", "height": 640}]},
        }
        during = {}

        def download(url):
            during["events"] = list(self.claim.events)   # Suche + Download: nur gelesen
            return _JPEG

        fetcher._download_image = download
        self.assertEqual(fetcher._process_file(path, "Artist - Title.mp3", None, "[1/1]"), "found")
        self.assertTrue(mutagen.id3.ID3(path).getall("APIC"))
        self.assertEqual(during["events"], [], "schon vor dem Schreiben angemeldet")
        self.assertEqual(self.claim.events, [
            ("acquire", ["Artist - Title.mp3"]), ("release", ["Artist - Title.mp3"]),
        ])

    def test_repairing_a_corrupt_cover_claims_the_file(self):
        prefix = cf_mod.CORRUPT_PREFIXES[0]
        path = _mp3(self._p("Artist - Title.mp3"), cover=prefix + _JPEG)
        name = os.path.basename(path)
        self.assertTrue(self._fetcher()._repair_corrupt_cover(path))
        self.assertEqual(bytes(mutagen.id3.ID3(path).getall("APIC")[0].data), _JPEG)
        self.assertEqual(self.claim.events, [("acquire", [name]), ("release", [name])])

    def test_track_without_match_is_not_claimed(self):
        # Kein Cover gefunden -> es wird nie geschrieben.
        path = _mp3(self._p("Artist - Title.mp3"))
        fetcher = self._fetcher()
        fetcher._search_spotify = lambda sp, parsed: None
        self.assertEqual(fetcher._process_file(path, "Artist - Title.mp3", None, "[1/1]"), "not_found")
        self.assertEqual(self.claim.events, [])

    def test_conversion_claims_source_and_target_until_the_source_is_gone(self):
        src = self._p("Artist - Title.wav")
        with open(src, "wb") as fh:
            fh.write(b"RIFF" + b"\x00" * 64)
        mp3 = self._p("Artist - Title.mp3")
        during = {}

        def fake_ffmpeg(argv, **_kwargs):
            during["events"] = list(self.claim.events)
            _mp3(argv[-1])
            return subprocess.CompletedProcess(argv, 0, "", "")

        fetcher = self._fetcher()
        fetcher._reapply_source_tags = lambda s, m: None
        with mock.patch.object(cf_mod.subprocess, "run", side_effect=fake_ffmpeg), \
             mock.patch.object(CoverArtFetcher, "_find_ffmpeg", staticmethod(lambda: "ffmpeg")), \
             mock.patch.object(CoverArtFetcher, "_verify_mp3", staticmethod(lambda s, m: True)):
            out = fetcher._convert_to_mp3([src], [src])
        self.assertEqual(out, [mp3])
        self.assertFalse(os.path.exists(src))
        names = ["Artist - Title.wav", "Artist - Title.mp3"]
        self.assertEqual(during["events"], [("acquire", names)], "ffmpeg lief vor dem Anmelden")
        self.assertEqual(self.claim.events, [("acquire", names), ("release", names)])

    def test_source_with_existing_mp3_is_not_claimed(self):
        # Gleichnamige MP3 liegt schon da: die Quelle bleibt unangetastet.
        src = self._p("Artist - Title.wav")
        with open(src, "wb") as fh:
            fh.write(b"RIFF" + b"\x00" * 64)
        _mp3(self._p("Artist - Title.mp3"))
        with mock.patch.object(CoverArtFetcher, "_find_ffmpeg", staticmethod(lambda: "ffmpeg")):
            self._fetcher()._convert_to_mp3([src], [src])
        self.assertTrue(os.path.exists(src))
        self.assertEqual(self.claim.events, [])


class WorkersPassTheClaimTests(unittest.TestCase):
    """Die Lauf-Worker reichen dem Core die Player-Bruecke mit — samt ihrem
    Cancel-Flag (stop_workers darf nie auf einen wartenden Worker warten)."""

    def _check(self, worker, core_module, class_name, method):
        from musicautomate.gui.widgets import preview_player
        created = []

        class _Core:
            file_claim = None
            aborted = False

            def __init__(self, *args, **kwargs):
                created.append(self)

        setattr(_Core, method, lambda self, *a, **k: [] if method == "detect_directory" else {})
        with mock.patch.object(core_module, class_name, _Core):
            worker._do_work()
        self.assertEqual(len(created), 1)
        claim = created[0].file_claim
        self.assertIsInstance(claim, preview_player.FileClaim)
        self.assertEqual(claim._cancel_check, worker._is_cancelled)

    def test_genre_worker(self):
        from musicautomate.core import genre_detector
        from musicautomate.gui.widgets.workers import GenreWorker
        self._check(GenreWorker("x"), genre_detector, "GenreDetector", "detect_directory")

    def test_cover_worker(self):
        from musicautomate.gui.widgets.workers import CoverWorker
        self._check(CoverWorker("x"), cf_mod, "CoverArtFetcher", "process_directory")

    def test_mp3gain_worker(self):
        from musicautomate.core import mp3gain
        from musicautomate.gui.widgets.workers import MP3GainWorker
        self._check(MP3GainWorker([]), mp3gain, "MP3Gain", "process")


if __name__ == "__main__":
    unittest.main()
