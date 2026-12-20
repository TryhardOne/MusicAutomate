"""Export-Kriterien: vor dem Export muss JEDER Track im Quellordner die in den
Einstellungen aktivierten Kriterien erfuellen — Default alle drei:

- Genre valide   : alles, was auch Exporter.scan verlangt (Genre-Tag gesetzt,
                   als Library-Ordner brauchbar, Artist/Titel-Tag passt zum
                   Dateinamen), kein Marker (Unknown/UNUSUAL/CONFLICT) und
                   bestaetigt (TXXX:MUSICAUTOMATE_GENRE fuer genau dieses
                   Genre)
- Cover valide   : Cover-Status "ok" wie im Cover-Modul (vorhanden, kein
                   bekanntes Platzhalter-Cover, nicht korrupt)
- MP3Gain        : das MP3Gain-Modul hat den Track verarbeitet — unveraendert
                   im Analyse-Gedaechtnis, oder (nach einem reinen Tag-Edit)
                   unter demselben Pfad bekannt UND noch mit mp3gains Tags

Geprueft wird genau, was der Export anfasst; der Dump nimmt danach nur noch
gepruefte Dateien. Exportiert wird der Plan, den derselbe Durchgang FRISCH
gescannt hat (precheck) — nicht der evtl. veraltete Plan der Tabelle.

Erfuellt ein Track ein aktives Kriterium nicht, startet der Export NICHT; ein
Dialog listet die betroffenen Tracks mit ihren offenen Kriterien.

Lauf: python -m pytest tests/test_export_criteria.py -q
"""

import hashlib
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

# Muss VOR dem ersten Qt-Import stehen, sonst braucht der Test einen Display.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import mutagen.id3
from mutagen.apev2 import APEv2

try:
    from PySide6.QtWidgets import QApplication, QCheckBox
    _QT_OK = True
except Exception:
    _QT_OK = False

from musicautomate.core import config as config_mod
from musicautomate.core import cover_fetcher, i18n
from musicautomate.core import mp3gain as mp3gain_mod
from musicautomate.core.config import Config, DEFAULTS
from musicautomate.core.mp3gain import MP3Gain

# Ein gueltiger MPEG-1-Layer-III-Frame (siehe tests/test_exporter_safety.py).
_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413
_JPEG = b"\xff\xd8\xff\xe0" + b"cover-bytes" * 8

ALL = ["genre", "cover", "mp3gain"]


def _genre_marker(genre, source):
    """Der Genre-Marker, wie das Genre-Modul ihn schreibt."""
    return mutagen.id3.TXXX(encoding=3, desc="MUSICAUTOMATE_GENRE", text=[f"1:{source}:{genre}"])


class _TrackDir(unittest.TestCase):
    """Temp-Quellordner + eigenes MP3Gain-Analyse-Gedaechtnis pro Test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.src = os.path.join(self._tmp.name, "src")
        os.makedirs(self.src)
        self.index_file = pathlib.Path(self._tmp.name) / "mp3gain_analyzed.json"
        p = mock.patch.object(mp3gain_mod, "MP3GAIN_ANALYZED_FILE", self.index_file)
        p.start()
        self.addCleanup(p.stop)
        p2 = mock.patch.object(mp3gain_mod, "MP3GAIN_RESULTS_FILE",
                               pathlib.Path(self._tmp.name) / "mp3gain_results.json")
        p2.start()
        self.addCleanup(p2.stop)

    def _track(self, name, genre="Techno", cover=_JPEG, gained="index", ape=None,
               artist_title="filename", confirmed="manual"):
        """Legt eine MP3 an. gained: "index" (im Analyse-Gedaechtnis), None
        (nie durch MP3Gain gelaufen). ape: APEv2-Tags der Datei.
        artist_title: "filename" = Tags wie im Dateinamen 'Artist - Titel',
        sonst ein (Artist, Titel)-Paar oder None (keine Tags).
        confirmed: Quelle des Genre-Markers (TXXX:MUSICAUTOMATE_GENRE), den das
        Genre-Modul mitschreibt; None = kein Marker (Genre unbestaetigt)."""
        path = os.path.join(self.src, name)
        with open(path, "wb") as f:
            f.write(_MPEG_FRAME * 4)
        tags = mutagen.id3.ID3()
        if artist_title == "filename":
            stem = os.path.splitext(name)[0]
            artist_title = tuple(stem.split(" - ", 1)) if " - " in stem else None
        if artist_title is not None:
            tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist_title[0]])
            tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[artist_title[1]])
        if genre is not None:
            tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
            if confirmed is not None:
                tags.add(_genre_marker(genre, confirmed))
        if cover is not None:
            tags["APIC"] = mutagen.id3.APIC(
                encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover,
            )
        tags.save(path, v2_version=3)
        if ape:
            ape_tags = APEv2()
            for key, value in ape.items():
                ape_tags[key] = value
            ape_tags.save(path)
        if gained == "index":
            self._mark_analyzed(path)
        return path

    def _exporter(self):
        from musicautomate.core.exporter import Exporter
        ex = Exporter.__new__(Exporter)
        self.logged = []
        ex._log = self.logged.append
        ex._base_dir = self.src
        ex._library_dir = os.path.join(self._tmp.name, "lib")
        ex._dump_dir = os.path.join(self._tmp.name, "dump")
        ex._reduce_dump_cover = False
        ex._dump_cover_max_px = 300
        ex._run_genre_title_name_adder = lambda: None
        return ex

    def _mark_analyzed(self, path):
        index = {}
        if self.index_file.exists():
            index = json.loads(self.index_file.read_text(encoding="utf-8"))
        index[os.path.abspath(path)] = MP3Gain._fingerprint(path)
        self.index_file.write_text(json.dumps(index), encoding="utf-8")

    def _check(self, criteria=None, filenames=None):
        from musicautomate.core.export_criteria import check_directory
        return check_directory(self.src, ALL if criteria is None else criteria, filenames)

    def _retag_genre(self, path, genre, confirmed="manual"):
        """Genre-Tag aendern wie das Genre-Modul (Marker zieht mit) —
        Groesse/mtime aendern sich."""
        tags = mutagen.id3.ID3(path)
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
        tags.delall("TXXX:MUSICAUTOMATE_GENRE")
        if confirmed is not None:
            tags.add(_genre_marker(genre, confirmed))
        tags.save(path, v2_version=3)
        index = json.loads(self.index_file.read_text(encoding="utf-8"))
        self.assertNotEqual(index.get(os.path.abspath(path)), MP3Gain._fingerprint(path))

    def _failed(self, result):
        """{Dateiname: [(Kriterium, Code), ...]}"""
        return {
            v["filename"]: [(f["criterion"], f["code"]) for f in v["failed"]]
            for v in result["violations"]
        }


class CheckDirectoryTests(_TrackDir):
    def test_track_meeting_all_criteria_passes(self):
        self._track("A - One.mp3")
        result = self._check()
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["checked"], 1)

    def test_missing_genre_fails_genre(self):
        self._track("A - One.mp3", genre=None)
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("genre", "missing")]})

    def test_genre_unusable_as_library_folder_fails_genre(self):
        # Exporter.scan lehnt diese Tracks ab (roter Hinweis) — der Dump
        # naehme sie trotzdem mit. Also zaehlen sie als "Genre nicht valide".
        for genre in ("House/Techno", "?", "..", "AC:DC", "Tech\tno", "NUL", "con.x"):
            with self.subTest(genre=genre):
                path = self._track("A - One.mp3", genre=genre)
                self.assertEqual(
                    self._failed(self._check()), {"A - One.mp3": [("genre", "invalid_path")]}
                )
                os.remove(path)

    def test_artist_title_tags_not_matching_the_filename_fail_genre(self):
        # Datei nach dem Genre-Scan umbenannt / Fremd-Tags: scan exportiert sie
        # nicht, bis der Genre-Scan die Tags nachgezogen hat.
        self._track("A - One.mp3", artist_title=("Uploader", "One"))
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("genre", "tags_mismatch")]})

    def test_filename_without_artist_title_schema_needs_no_matching_tags(self):
        self._track("Sample Pack Loop.mp3", artist_title=None)
        self.assertEqual(self._check()["violations"], [])

    def test_gate_flags_every_track_the_export_scan_rejects(self):
        from musicautomate.core.exporter import Exporter
        self._track("A - Good.mp3")
        self._track("B - Slash.mp3", genre="House/Techno")
        self._track("C - Mismatch.mp3", artist_title=("X", "Y"))
        self._track("D - NoGenre.mp3", genre=None)
        ex = Exporter.__new__(Exporter)
        ex._log = lambda *a, **k: None
        ex._base_dir = self.src
        ex._library_dir = os.path.join(self._tmp.name, "lib")
        planned, errors = ex.scan()
        self.assertEqual([a["filename"] for a in planned], ["A - Good.mp3"])
        self.assertEqual(len(errors), 3)
        self.assertEqual(
            set(self._failed(self._check(["genre"]))),
            {"B - Slash.mp3", "C - Mismatch.mp3", "D - NoGenre.mp3"},
        )

    def test_scan_survives_a_genre_that_is_a_reserved_device_name(self):
        # 'NUL' als Ordner: commonpath warf ValueError — der Scan (und damit
        # jeder Export-Anlauf) brach mit einer kryptischen Meldung ab.
        self._track("A - One.mp3", genre="NUL")
        self._track("B - Two.mp3")
        planned, errors = self._exporter().scan()
        self.assertEqual([a["filename"] for a in planned], ["B - Two.mp3"])
        self.assertEqual(len(errors), 1)
        self.assertIn("A - One.mp3", errors[0])

    def test_marker_genres_fail_genre(self):
        for marker in ("Unknown", "UNUSUAL", "CONFLICT", "conflict"):
            with self.subTest(marker=marker):
                path = self._track("A - One.mp3", genre=marker)
                self.assertEqual(
                    self._failed(self._check()), {"A - One.mp3": [("genre", "marker")]}
                )
                os.remove(path)

    def test_unconfirmed_genre_fails_genre(self):
        # Genre ohne Marker (fremd getaggt, nie vom Genre-Modul bestaetigt).
        self._track("A - One.mp3", confirmed=None)
        result = self._check()
        self.assertEqual(self._failed(result), {"A - One.mp3": [("genre", "unconfirmed")]})
        with mock.patch.object(i18n, "_current_language", "de"):
            failed = self._check()["violations"][0]["failed"]
        self.assertEqual([f["text"] for f in failed], ["nicht bestätigt"])
        previous = i18n.get_language()
        try:
            i18n.set_language("en")
            failed = self._check()["violations"][0]["failed"]
        finally:
            i18n.set_language(previous)
        self.assertEqual([f["text"] for f in failed], ["not confirmed"])

    def test_marker_for_other_genre_is_unconfirmed(self):
        # Genre nach der Bestaetigung von Hand umgetaggt: der Marker bestaetigt
        # ein anderes Genre als das im TCON.
        path = self._track("A - One.mp3", genre="House", confirmed=None)
        tags = mutagen.id3.ID3(path)
        tags.add(_genre_marker("Techno", "manual"))
        tags.save(path, v2_version=3)
        self._mark_analyzed(path)
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("genre", "unconfirmed")]})

    def test_confirmed_by_each_source_passes(self):
        for source in ("lastfm", "spotify_artist", "manual"):
            with self.subTest(source=source):
                path = self._track("A - One.mp3", confirmed=source)
                self.assertEqual(self._check()["violations"], [])
                os.remove(path)

    def test_unconfirmed_is_reported_after_other_genre_failures(self):
        # Ein Grund pro Kriterium: der Marker wird zuletzt geprueft.
        self._track("A - One.mp3", genre="House/Techno", confirmed=None)
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("genre", "invalid_path")]})

    def test_missing_cover_fails_cover(self):
        self._track("A - One.mp3", cover=None)
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("cover", "missing")]})

    def test_known_placeholder_cover_fails_cover(self):
        bad = {hashlib.md5(_JPEG).hexdigest()}
        self._track("A - One.mp3")
        with mock.patch.object(cover_fetcher, "BAD_COVER_HASHES", bad):
            self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("cover", "bad")]})

    def test_corrupt_cover_fails_cover(self):
        self._track("A - One.mp3", cover=b"Cover\x00" + _JPEG)
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("cover", "corrupt")]})

    def test_marker_from_other_pc_counts_as_gained(self):
        # 13.10.2026: auf dem anderen PC normalisiert (Marker in der Datei),
        # hier kein Analyse-Gedaechtnis -> Export-Kriterium trotzdem erfuellt.
        self._track("A - One.mp3", gained=None,
                    ape={"MP3GAIN_MINMAX": "000,209", MP3Gain.MARKER_KEY: "1:"})
        self.assertEqual(self._check()["violations"], [])

    def test_track_never_gained_fails_mp3gain(self):
        self._track("A - One.mp3", gained=None)
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("mp3gain", "pending")]})

    def test_tag_edit_after_mp3gain_still_counts_as_gained(self):
        # MP3Gain lief ("Keine Änderung": nur MP3GAIN_MINMAX, kein UNDO),
        # danach wurde der Genre-Tag korrigiert: Groesse/mtime passen nicht
        # mehr zum Analyse-Gedaechtnis — der Pfad ist dort aber bekannt und
        # die Datei traegt mp3gains Tags noch.
        path = self._track("A - One.mp3", ape={"MP3GAIN_MINMAX": "000,209"})
        self._retag_genre(path, "Hard Techno Peak Time")
        self.assertEqual(self._check()["violations"], [])

    def test_foreign_mp3gain_tags_do_not_count_as_gained(self):
        # Download, den schon jemand anderes durch mp3gain geschickt hat (auf
        # ein anderes Ziel): das MP3Gain-Modul hat ihn nie gesehen.
        self._track(
            "A - One.mp3", gained=None,
            ape={"MP3GAIN_UNDO": "+003,+003,N", "MP3GAIN_MINMAX": "000,209"},
        )
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("mp3gain", "pending")]})

    def test_replaced_file_at_a_known_path_does_not_count_as_gained(self):
        # Neu heruntergeladen unter demselben Namen: Pfad im Gedaechtnis, aber
        # die neue Datei traegt keine mp3gain-Tags.
        path = self._track("A - One.mp3", ape={"MP3GAIN_MINMAX": "000,209"})
        os.remove(path)
        self._track("A - One.mp3", gained=None, genre="House")
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("mp3gain", "pending")]})

    def test_unreadable_analysis_memory_counts_as_empty(self):
        # Beschaedigte Index-Datei (kein gueltiges UTF-8): kein Absturz der
        # Pruefung, die Tracks gelten als noch nicht verarbeitet.
        self._track("A - One.mp3")
        self.index_file.write_bytes(b"\xff\xfe\x00garbage")
        self.assertEqual(self._failed(self._check()), {"A - One.mp3": [("mp3gain", "pending")]})

    def test_all_open_criteria_are_listed_per_track_in_fixed_order(self):
        self._track("A - One.mp3", genre=None, cover=None, gained=None)
        self._track("B - Two.mp3")
        self._track("C - Three.mp3", cover=None)
        result = self._check()
        self.assertEqual(result["checked"], 3)
        self.assertEqual(self._failed(result), {
            "A - One.mp3": [("genre", "missing"), ("cover", "missing"), ("mp3gain", "pending")],
            "C - Three.mp3": [("cover", "missing")],
        })
        self.assertEqual(
            [v["filename"] for v in result["violations"]], ["A - One.mp3", "C - Three.mp3"]
        )

    def test_only_enabled_criteria_are_checked(self):
        self._track("A - One.mp3", cover=None, gained=None)
        self.assertEqual(self._check(["genre"])["violations"], [])
        self.assertEqual(
            self._failed(self._check(["genre", "mp3gain"])),
            {"A - One.mp3": [("mp3gain", "pending")]},
        )

    def test_non_mp3_audio_cannot_meet_mp3gain(self):
        # WAV/FLAC konvertiert erst das Cover-Modul zu MP3 — MP3Gain kann auf
        # ihnen nicht gelaufen sein.
        path = os.path.join(self.src, "A - One.wav")
        with open(path, "wb") as f:
            f.write(b"RIFF\x24\x00\x00\x00WAVEfmt ")
        with mock.patch.object(i18n, "_current_language", "de"):
            result = self._check(["mp3gain"])
        self.assertEqual(self._failed(result), {"A - One.wav": [("mp3gain", "not_mp3")]})
        # Das MP3Gain-Modul listet die Datei gar nicht — der Hinweis muss
        # dorthin zeigen, wo sie zu MP3 wird.
        self.assertIn("Cover-Modul", result["violations"][0]["failed"][0]["text"])

    def test_only_audio_files_directly_in_the_source_dir_are_checked(self):
        self._track("A - One.mp3")
        with open(os.path.join(self.src, "notes.txt"), "w") as f:
            f.write("x")
        os.makedirs(os.path.join(self.src, "sub"))
        with open(os.path.join(self.src, "sub", "B - Two.mp3"), "wb") as f:
            f.write(b"kaputt")
        result = self._check()
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["violations"], [])

    def test_result_names_the_checked_files(self):
        self._track("B - Two.mp3")
        self._track("A - One.mp3")
        self.assertEqual(self._check()["filenames"], ["A - One.mp3", "B - Two.mp3"])

    def test_given_filenames_limit_the_check(self):
        # Ohne Dump fasst der Export nur den Plan an — ein fremder Track im
        # Quellordner darf ihn dann nicht blockieren.
        self._track("A - One.mp3")
        self._track("B - Two.mp3", cover=None)
        result = self._check(filenames=["A - One.mp3", "Z - Gone.mp3"])
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["filenames"], ["A - One.mp3"])
        self.assertEqual(result["checked"], 1)

    def test_cancelled_check_returns_nothing(self):
        from musicautomate.core.export_criteria import check_directory
        self._track("A - One.mp3")
        self.assertIsNone(check_directory(self.src, ALL, cancel_check=lambda: True))

    def test_cancel_during_the_last_track_returns_nothing(self):
        # Abbruch (Sprachwechsel/Schliessen), waehrend die LETZTE Datei
        # geprueft wird: auch dann kein Ergebnis — sonst poppte die
        # Export-Rueckfrage auf einer Page auf, die gerade abgebaut wird.
        from musicautomate.core.export_criteria import check_directory
        self._track("A - One.mp3")
        cancelled = []
        result = check_directory(
            self.src, ALL,
            progress_cb=lambda cur, total: cancelled.append(True),
            cancel_check=lambda: bool(cancelled),
        )
        self.assertIsNone(result)

    def test_progress_reports_every_checked_track(self):
        from musicautomate.core.export_criteria import check_directory
        self._track("A - One.mp3")
        self._track("B - Two.mp3")
        calls = []
        check_directory(self.src, ALL, progress_cb=lambda c, n: calls.append((c, n)))
        self.assertEqual(calls, [(1, 2), (2, 2)])

    def test_every_failure_carries_a_readable_reason(self):
        self._track("A - One.mp3", genre="CONFLICT", cover=None, gained=None)
        with mock.patch.object(i18n, "_current_language", "de"):
            failed = self._check()["violations"][0]["failed"]
        self.assertEqual(
            [f["text"] for f in failed],
            ["ungültig: CONFLICT", "fehlt", "nicht ausgeführt"],
        )

    def test_log_line_names_track_and_open_criteria(self):
        from musicautomate.core.export_criteria import describe
        self._track("A - One.mp3", genre=None, gained=None)
        with mock.patch.object(i18n, "_current_language", "de"):
            line = describe(self._check()["violations"][0])
        self.assertEqual(line, "A - One.mp3: Genre: fehlt · MP3Gain: nicht ausgeführt")


class DumpOnlyCheckedFilesTests(_TrackDir):
    """Zwischen Kriterien-Check und Export-Start stehen Rueckfragen offen —
    was in der Zeit im Quellordner landet, ist ungeprueft und wird nicht
    gedumpt."""

    def _plan(self, name):
        lib = os.path.join(self._tmp.name, "lib", "Techno")
        return {
            "filename": name, "src": os.path.join(self.src, name),
            "dst": os.path.join(lib, name), "genre": "Techno", "target_dir": lib,
            "target_dir_exists": False, "exists": False,
        }

    def test_file_that_arrived_after_the_check_is_not_dumped(self):
        self._track("A - One.mp3")
        self._track("B - Late.mp3", genre=None, cover=None, gained=None)
        calls = []
        stats = self._exporter().execute(
            [self._plan("A - One.mp3")], copy_to_dump=True,
            dump_filenames={"A - One.mp3"},
            progress_cb=lambda cur, total: calls.append((cur, total)),
        )
        self.assertEqual(os.listdir(os.path.join(self._tmp.name, "dump")), ["A - One.mp3"])
        self.assertEqual(stats["dumped"], 1)
        self.assertTrue(os.path.exists(os.path.join(self.src, "B - Late.mp3")))
        self.assertTrue(any("B - Late.mp3" in line for line in self.logged), self.logged)
        self.assertEqual(calls[-1], (1, 1))

    def test_checked_name_matches_regardless_of_case(self):
        # Windows-Dateinamen sind case-insensitiv: nach einer reinen
        # Gross-/Klein-Umbenennung ist es dieselbe, gepruefte Datei — sie darf
        # nicht exportiert und geloescht werden, im Backup aber fehlen.
        self._track("A - One.mp3")
        stats = self._exporter().execute(
            [self._plan("A - One.mp3")], copy_to_dump=True, dump_filenames={"a - ONE.mp3"},
        )
        self.assertEqual(stats["dumped"], 1)
        self.assertEqual(os.listdir(os.path.join(self._tmp.name, "dump")), ["A - One.mp3"])

    def test_without_a_checked_list_every_audio_file_is_dumped(self):
        self._track("A - One.mp3")
        self._track("B - Other.mp3")
        stats = self._exporter().execute([self._plan("A - One.mp3")], copy_to_dump=True)
        self.assertEqual(
            sorted(os.listdir(os.path.join(self._tmp.name, "dump"))),
            ["A - One.mp3", "B - Other.mp3"],
        )
        self.assertEqual(stats["dumped"], 2)


class PrecheckTests(_TrackDir):
    """precheck = frischer Export-Plan + Kriterien-Check in EINEM Durchgang."""

    def _precheck(self, criteria=None, copy_to_dump=True, **kwargs):
        from musicautomate.core.export_criteria import precheck
        return precheck(
            self._exporter(), ALL if criteria is None else criteria, copy_to_dump, **kwargs
        )

    def _plan_of(self, result):
        return [(a["filename"], a["genre"], os.path.basename(a["target_dir"])) for a in result["planned"]]

    def test_plan_follows_a_genre_fixed_in_place(self):
        # Der Fix-Weg nach "Genre ungültig: CONFLICT": Genre im Genre-Modul
        # korrigieren (in-place Tag-Write, kein Verzeichnis-Event -> die
        # Tabelle der Export-Page bleibt veraltet). Der naechste Anlauf muss
        # nach Techno exportieren, nicht in den alten Ordner CONFLICT.
        path = self._track("A - One.mp3", genre="CONFLICT", ape={"MP3GAIN_MINMAX": "000,209"})
        first = self._precheck()
        self.assertEqual(self._failed(first), {"A - One.mp3": [("genre", "marker")]})
        self._retag_genre(path, "Techno")
        second = self._precheck()
        self.assertEqual(second["violations"], [])
        self.assertEqual(self._plan_of(second), [("A - One.mp3", "Techno", "Techno")])

    def test_result_carries_the_scan_errors(self):
        self._track("A - One.mp3")
        self._track("B - Two.mp3", genre=None)
        result = self._precheck(["cover"])
        self.assertEqual(self._plan_of(result), [("A - One.mp3", "Techno", "Techno")])
        self.assertEqual(len(result["errors"]), 1)
        self.assertIn("B - Two.mp3", result["errors"][0])

    def test_with_dump_every_audio_file_is_checked(self):
        self._track("A - One.mp3")
        self._track("B - Two.mp3", genre=None, cover=None)   # ohne Genre: nicht im Plan
        result = self._precheck(["cover"], copy_to_dump=True)
        self.assertEqual(self._failed(result), {"B - Two.mp3": [("cover", "missing")]})

    def test_without_dump_only_the_planned_files_are_checked(self):
        # Ohne Dump fasst der Export nur den Plan an — der ungeplante Track
        # darf ihn dann nicht blockieren.
        self._track("A - One.mp3")
        self._track("B - Two.mp3", genre=None, cover=None)
        result = self._precheck(["cover"], copy_to_dump=False)
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["filenames"], ["A - One.mp3"])

    def test_planned_file_that_was_not_checked_is_not_exported(self):
        # Zwischen Scan und Check verschwunden (Cloud-Laufwerk): nie ungeprueft exportieren.
        self._track("A - One.mp3")
        exporter = self._exporter()
        real_scan = exporter.scan

        def scan_then_lose_a_file():
            planned, errors = real_scan()
            ghost = dict(planned[0], filename="Z - Gone.mp3", src=os.path.join(self.src, "Z - Gone.mp3"))
            return planned + [ghost], errors

        exporter.scan = scan_then_lose_a_file
        from musicautomate.core.export_criteria import precheck
        result = precheck(exporter, ALL, True)
        self.assertEqual([a["filename"] for a in result["planned"]], ["A - One.mp3"])

    def test_without_criteria_the_fresh_plan_is_still_delivered(self):
        self._track("A - One.mp3", cover=None, gained=None)
        result = self._precheck([])
        self.assertEqual(result["violations"], [])
        self.assertEqual(self._plan_of(result), [("A - One.mp3", "Techno", "Techno")])

    def test_cancelled_precheck_returns_nothing(self):
        self._track("A - One.mp3")
        self.assertIsNone(self._precheck(cancel_check=lambda: True))


class EnabledCriteriaTests(unittest.TestCase):
    def test_all_three_criteria_are_on_by_default(self):
        from musicautomate.core.export_criteria import enabled_criteria
        self.assertEqual(enabled_criteria(DEFAULTS), ["genre", "cover", "mp3gain"])

    def test_missing_setting_counts_as_enabled(self):
        from musicautomate.core.export_criteria import enabled_criteria
        self.assertEqual(enabled_criteria({}), ["genre", "cover", "mp3gain"])

    def test_disabled_criteria_are_dropped(self):
        from musicautomate.core.export_criteria import enabled_criteria
        cfg = {"export_require_genre": True, "export_require_cover": False,
               "export_require_mp3gain": False}
        self.assertEqual(enabled_criteria(cfg), ["genre"])


def _action(name, genre="Techno"):
    return {
        "filename": name, "src": os.path.join("src", name),
        "dst": os.path.join("lib", genre, name), "genre": genre,
        "target_dir": os.path.join("lib", genre),
        "target_dir_exists": True, "exists": False,
    }


def _violation(name, *failed):
    return {
        "filename": name,
        "failed": [{"criterion": c, "code": code, "text": text} for c, code, text in failed],
    }


def _result(planned, violations=(), errors=()):
    """Ergebnis eines Prechecks, wie ExportCriteriaWorker es liefert."""
    names = [a["filename"] for a in planned]
    return {
        "checked": len(names), "filenames": names, "violations": list(violations),
        "planned": list(planned), "errors": list(errors),
    }


class _FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class _FakeCriteriaWorker:
    """Steht fuer ExportCriteriaWorker: merkt sich die Argumente, laeuft nie
    wirklich — der Test liefert das Ergebnis ueber die Signale."""

    instances = []

    def __init__(self, criteria, copy_to_dump, exporter, parent=None):
        self.criteria = list(criteria)
        self.copy_to_dump = copy_to_dump
        self.exporter = exporter
        self.started = False
        self.cancelled = False
        self.progress = _FakeSignal()
        self.finished_result = _FakeSignal()
        self.error = _FakeSignal()
        _FakeCriteriaWorker.instances.append(self)

    def start(self):
        self.started = True

    def isRunning(self):
        return False

    def _is_cancelled(self):
        return self.cancelled


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportPageCriteriaGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages import export_page
        self.cfg = {
            "music_dir": r"X:\newTracks", "export_copy_to_dump": True,
            "export_require_genre": True, "export_require_cover": True,
            "export_require_mp3gain": True,
        }
        _FakeCriteriaWorker.instances = []
        for p in (
            mock.patch.object(export_page, "Config", return_value=self.cfg),
            mock.patch.object(export_page, "ExportCriteriaWorker", _FakeCriteriaWorker),
            mock.patch.object(export_page, "ExportWorker"),
            mock.patch.object(i18n, "_current_language", "de"),
        ):
            started = p.start()
            self.addCleanup(p.stop)
            if p.attribute == "ExportWorker":
                self.export_worker_cls = started
        self.page = export_page.ExportPage()
        self.discoveries = []
        self.page._start_discovery = lambda: self.discoveries.append(1)  # kein echter Scan
        self.page._dirty = False
        self.plan = [_action("A - One.mp3"), _action("B - Two.mp3")]
        self.page._populate_from_payload({"planned": list(self.plan), "errors": []})
        self.shown = []
        self.page._show_criteria_violations = (
            lambda violations, criteria, checked: self.shown.append((violations, criteria, checked))
        )
        self.confirmed = []
        self.exporters = []

        self.run_state_at_confirm = []

        def fake_confirm(actions, copy_to_dump, dump_filenames=None, exporter=None):
            self.confirmed.append((list(actions), copy_to_dump, dump_filenames))
            self.exporters.append(exporter)
            self.run_state_at_confirm.append(self.page._run_state)
            return False  # wie "Nein": kein Export gestartet

        self.page._confirm_and_export = fake_confirm
        self.runs = []
        self.page.run_changed.connect(
            lambda module, status, current, total, state: self.runs.append((state, status))
        )
        # Sichtbar wie im echten Ablauf: Rueckfragen gibt es nur auf der
        # sichtbaren Export-Page.
        self.page.show()
        self.app.processEvents()
        self.logged = []
        self.page.log_signal.connect(lambda mod, msg, level, track: self.logged.append((msg, level)))
        self.addCleanup(self._teardown)

    def _teardown(self):
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    def _last_run(self):
        self.app.processEvents()  # run_changed kommt einen Tick spaeter
        return self.runs[-1] if self.runs else None

    def _worker(self):
        self.assertEqual(len(_FakeCriteriaWorker.instances), 1, "Export-Pruefung nicht gestartet")
        return _FakeCriteriaWorker.instances[0]

    def _table_rows(self):
        table = self.page._table
        return [(table.item(r, 0).text(), table.item(r, 1).text()) for r in range(table.rowCount())]

    def test_execute_checks_before_anything_else(self):
        self.cfg["export_require_cover"] = False
        self.cfg["export_copy_to_dump"] = False
        self.page._execute()
        worker = self._worker()
        self.assertTrue(worker.started)
        self.assertEqual(worker.criteria, ["genre", "mp3gain"])
        self.assertIs(worker.copy_to_dump, False)
        # Noch keine Rueckfrage, kein Export — und die Seite gilt als belegt
        # (kein Verzeichnis-Reload, kein Shift+Entf, kein zweiter Klick).
        self.assertEqual(self.confirmed, [])
        self.export_worker_cls.assert_not_called()
        self.assertTrue(self.page._is_busy())
        self.assertFalse(self.page._btn_execBtn.isEnabled())
        self.assertFalse(self.page._btn_reloadBtn.isEnabled())
        # Hero/Player-Leiste zeigen die laufende Pruefung (nicht mehr das
        # "Fertig ..." eines frueheren Exports).
        state, status = self._last_run()
        self.assertEqual(state, "running")
        self.assertIn("Prüfe", status)

    def test_export_runs_in_the_directories_that_were_checked(self):
        # Precheck und Export teilen sich EINEN Exporter: wer waehrend der
        # Pruefung music_dir/dump_dir in den Einstellungen aendert, bekommt
        # sonst einen Dump aus einem anderen (ungeprueften) Ordner.
        self.page._execute()
        worker = self._worker()
        self.assertIsNotNone(worker.exporter)
        worker.finished_result.emit(_result(self.plan))
        self.assertEqual(len(self.exporters), 1)
        self.assertIs(self.exporters[0], worker.exporter)

    def test_nothing_shows_as_running_while_the_confirm_question_is_open(self):
        # Die Pruefung ist durch, es laeuft nichts: waehrend die Rueckfrage
        # offen ist, duerfen Hero und Player-Leiste keinen laufenden Zaehler
        # der Pruefung mehr zeigen.
        self.page._execute()
        self._worker().progress.emit(2, 2)
        self._worker().finished_result.emit(_result(self.plan))
        self.assertEqual(self.run_state_at_confirm, ["idle"])

    def test_precheck_does_not_log_a_second_scan_line(self):
        # Die Tabelle wird auf den frischen Plan gebracht — ohne dass jeder
        # Klick eine weitere "Scan: N Dateien"-Zeile ins Log schreibt.
        self.page._execute()
        self._worker().finished_result.emit(_result(self.plan))
        self.assertEqual([msg for msg, _level in self.logged if msg.startswith("Scan:")], [])

    def test_no_confirm_dialog_on_a_page_the_user_has_left(self):
        # Die Pruefung laeuft im Hintergrund; wechselt der Nutzer solange das
        # Modul, darf die Rueckfrage (Default "Ja") nicht ueber der anderen
        # Seite aufgehen — ein dort gemeintes Enter startete den Export.
        self.page._execute()
        self.page.hide()
        self._worker().finished_result.emit(_result(self.plan))
        self.assertEqual(self.confirmed, [])
        self.assertFalse(self.page._is_busy())
        self.assertTrue(self.page._btn_execBtn.isEnabled())
        self.assertIn("erneut", self.page._status.text())
        self.assertEqual(self._last_run()[0], "idle")

    def test_violations_block_the_export_and_are_shown_per_track(self):
        self.page._execute()
        violations = [
            _violation("A - One.mp3", ("genre", "missing", "fehlt"), ("mp3gain", "pending", "nicht ausgeführt")),
        ]
        self._worker().finished_result.emit(_result(self.plan[1:], violations))
        self.assertEqual(self.shown, [(violations, ["genre", "cover", "mp3gain"], 1)])
        self.assertEqual(self.confirmed, [], "Export darf nicht angeboten werden")
        self.export_worker_cls.assert_not_called()
        # Seite wieder bedienbar.
        self.assertFalse(self.page._is_busy())
        self.assertTrue(self.page._btn_execBtn.isEnabled())
        self.assertTrue(self.page._btn_reloadBtn.isEnabled())
        self.assertIn("nicht möglich", self.page._status.text())
        alerts = [msg for msg, level in self.logged if level == "alert"]
        self.assertEqual(len(alerts), 1)
        self.assertIn("A - One.mp3", alerts[0])
        self.assertIn("Genre", alerts[0])
        self.assertIn("MP3Gain", alerts[0])
        # Auch die Player-Leiste sagt, dass der Export nicht lief.
        state, status = self._last_run()
        self.assertEqual(state, "stopped")
        self.assertIn("nicht möglich", status)

    def test_export_uses_the_freshly_scanned_plan_not_the_table(self):
        # Die Tabelle zeigt noch den alten Stand (A -> Ordner CONFLICT). Der
        # Nutzer hat das Genre inzwischen korrigiert; der Precheck liefert den
        # Plan aus den AKTUELLEN Tags. Exportiert wird dieser — und die
        # Tabelle zeigt ihn, bevor die Rueckfrage kommt.
        self.page._populate_from_payload({"planned": [_action("A - One.mp3", "CONFLICT")], "errors": []})
        self.page._execute()
        fresh = [_action("A - One.mp3", "Techno")]
        self._worker().finished_result.emit(_result(fresh))
        self.assertEqual(self.shown, [])
        self.assertEqual(self.confirmed, [(fresh, True, {"A - One.mp3"})])
        self.assertEqual(self._table_rows(), [("A - One.mp3", "Techno")])
        self.assertFalse(self.page._is_busy())

    def test_table_shows_the_fresh_plan_after_a_blocked_export(self):
        self.page._execute()
        fresh = [_action("C - Three.mp3")]
        self._worker().finished_result.emit(
            _result(fresh, [_violation("C - Three.mp3", ("cover", "missing", "fehlt"))])
        )
        self.assertEqual(self._table_rows(), [("C - Three.mp3", "Techno")])

    def test_nothing_left_to_export_offers_no_export(self):
        self.page._execute()
        self._worker().finished_result.emit(_result([]))
        self.assertEqual(self.confirmed, [])
        self.assertFalse(self.page._is_busy())
        self.assertFalse(self.page._btn_execBtn.isEnabled())

    def test_declined_export_leaves_a_ready_status(self):
        # _confirm_and_export (hier der Fake) startet nichts — wie bei "Nein".
        self.page._execute()
        self._worker().progress.emit(2, 2)
        self._worker().finished_result.emit(_result(self.plan))
        self.assertEqual(
            self.page._status.text(), "2 Dateien gefunden. Klicke 'Ausführen' zum Kopieren."
        )
        # ... und keine haengende Lauf-Anzeige.
        self.assertEqual(self._last_run()[0], "idle")

    def _finish_check(self, outcome):
        worker = self._worker()
        if outcome == "violations":
            worker.finished_result.emit(
                _result(self.plan, [_violation("A - One.mp3", ("cover", "missing", "fehlt"))])
            )
        elif outcome == "passed":
            worker.finished_result.emit(_result(self.plan))
        else:
            worker.error.emit("Laufwerk weg")

    def test_folder_change_during_the_check_is_reloaded_afterwards(self):
        for outcome in ("violations", "passed", "error"):
            with self.subTest(outcome=outcome):
                _FakeCriteriaWorker.instances = []
                self.discoveries.clear()
                self.page._execute()
                self.page.mark_dirty()   # Verzeichniswaechter waehrend des Checks
                self.assertEqual(self.discoveries, [], "kein Reload waehrend des Checks")
                self._finish_check(outcome)
                self.assertEqual(self.discoveries, [1])
                self.page._dirty = False

    def test_reload_waits_until_the_violation_dialog_is_closed(self):
        # Ein Rescan hinter dem offenen Dialog wuerde die Statuszeile
        # "Export nicht möglich" sofort wieder ueberschreiben.
        self.page._show_criteria_violations = (
            lambda violations, criteria, checked: self.shown.append(list(self.discoveries))
        )
        self.page._execute()
        self.page.mark_dirty()
        self._finish_check("violations")
        self.assertEqual(self.shown, [[]], "Reload lief schon, waehrend der Dialog offen war")
        self.assertEqual(self.discoveries, [1])

    def test_scan_result_arriving_during_the_check_is_not_lost(self):
        # Ein schon laufender Verzeichnis-Scan wird fertig, waehrend geprueft
        # wird: BasePage verwirft sein Ergebnis (Seite belegt) — danach muss
        # neu eingelesen werden, sonst bliebe die Tabelle veraltet.
        self.page._execute()
        self.page._on_discovery_done({"payload": {"planned": [_action("C - Three.mp3")], "errors": []}})
        self.assertEqual(len(self.page._planned_actions), 2, "Ergebnis waehrend des Checks nicht anwenden")
        self._finish_check("error")
        self.assertEqual(self.discoveries, [1])

    def test_failed_check_blocks_the_export(self):
        self.page._execute()
        self._worker().error.emit("Laufwerk weg")
        self.assertEqual(self.confirmed, [])
        self.export_worker_cls.assert_not_called()
        self.assertFalse(self.page._is_busy())
        self.assertTrue(self.page._btn_execBtn.isEnabled())
        self.assertTrue(self.page._btn_reloadBtn.isEnabled())
        self.assertIn("Laufwerk weg", self.page._status.text())
        self.assertEqual(self._last_run()[0], "stopped")

    def test_result_of_a_cancelled_check_is_ignored(self):
        # stop_workers (Sprachwechsel/Schliessen) bricht den Check ab; ein
        # trotzdem noch zugestelltes Ergebnis darf auf der Page, die gerade
        # abgebaut wird, keinen Dialog und keinen Export mehr ausloesen.
        for outcome in ("violations", "passed", "error"):
            with self.subTest(outcome=outcome):
                _FakeCriteriaWorker.instances = []
                self.page._busy = False
                self.page._execute()
                self._worker().cancelled = True
                self._finish_check(outcome)
                self.assertEqual(self.shown, [])
                self.assertEqual(self.confirmed, [])
                self.assertEqual(self.discoveries, [])

    def test_without_enabled_criteria_the_plan_is_still_rescanned(self):
        # Auch ohne Kriterien: exportiert wird der frisch gescannte Plan. Der
        # Dump bleibt dann unbeschraenkt (nichts wurde geprueft).
        for key in ("export_require_genre", "export_require_cover", "export_require_mp3gain"):
            self.cfg[key] = False
        self.page._execute()
        self.assertEqual(self._worker().criteria, [])
        fresh = [_action("A - One.mp3", "House")]
        self._worker().finished_result.emit(_result(fresh))
        self.assertEqual(self.confirmed, [(fresh, True, None)])

    def test_empty_plan_does_nothing(self):
        self.page._populate_from_payload({"planned": [], "errors": []})
        self.page._execute()
        self.assertEqual(_FakeCriteriaWorker.instances, [])
        self.assertEqual(self.confirmed, [])


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportCriteriaDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self, violations, criteria, checked):
        from musicautomate.gui.widgets.export_criteria_dialog import ExportCriteriaDialog
        with mock.patch.object(i18n, "_current_language", "de"):
            dialog = ExportCriteriaDialog(violations, criteria, checked)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def _rows(self, dialog):
        table = dialog._table
        return [
            [table.item(r, c).text() for c in range(table.columnCount())]
            for r in range(table.rowCount())
        ]

    def _headers(self, dialog):
        table = dialog._table
        return [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]

    def test_one_row_per_track_with_a_column_per_enabled_criterion(self):
        dialog = self._dialog(
            [
                _violation("A - One.mp3", ("genre", "missing", "fehlt"),
                           ("mp3gain", "pending", "nicht ausgeführt")),
                _violation("C - Three.mp3", ("cover", "missing", "fehlt")),
            ],
            ["genre", "cover", "mp3gain"], 5,
        )
        self.assertEqual(self._headers(dialog), ["Datei", "Genre", "Cover", "MP3Gain"])
        self.assertEqual(self._rows(dialog), [
            ["A - One.mp3", "\u2718 fehlt", "\u2714 OK", "\u2718 nicht ausgeführt"],
            ["C - Three.mp3", "\u2714 OK", "\u2718 fehlt", "\u2714 OK"],
        ])

    def test_full_filename_and_reason_are_available_as_tooltips(self):
        # Lange Gruende machen die Datei-Spalte schmal — der volle Name muss
        # trotzdem erreichbar sein.
        name = "Sub Zero Project, Phuture Noize - We Are The Fallen (Extended Mix).mp3"
        dialog = self._dialog(
            [_violation(name, ("cover", "missing", "fehlt"))], ["genre", "cover"], 1,
        )
        table = dialog._table
        self.assertEqual(table.item(0, 0).toolTip(), name)
        self.assertEqual(table.item(0, 2).toolTip(), "Cover: fehlt")

    def test_disabled_criteria_get_no_column(self):
        dialog = self._dialog(
            [_violation("A - One.mp3", ("genre", "marker", "ungültig: CONFLICT"))],
            ["genre", "mp3gain"], 1,
        )
        self.assertEqual(self._headers(dialog), ["Datei", "Genre", "MP3Gain"])
        self.assertEqual(
            self._rows(dialog), [["A - One.mp3", "\u2718 ungültig: CONFLICT", "\u2714 OK"]]
        )

    def test_summary_names_how_many_tracks_block_the_export(self):
        dialog = self._dialog(
            [_violation("A - One.mp3", ("cover", "missing", "fehlt"))],
            ["genre", "cover", "mp3gain"], 17,
        )
        self.assertIn("1 von 17", dialog._summary.text())


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class ExportCriteriaWorkerTests(_TrackDir):
    """Der echte Worker liefert das Ergebnis von check_directory als Signal."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_worker_delivers_fresh_plan_and_violations(self):
        from musicautomate.gui.widgets.workers import ExportCriteriaWorker
        self._track("A - One.mp3", cover=None)
        self._track("B - Two.mp3")
        results = []
        worker = ExportCriteriaWorker(ALL, True, self._exporter())
        worker.finished_result.connect(results.append)
        worker.start()
        self.assertTrue(worker.wait(10000), "Worker haengt")
        self.app.processEvents()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["checked"], 2)
        self.assertEqual(self._failed(results[0]), {"A - One.mp3": [("cover", "missing")]})
        self.assertEqual(
            [a["filename"] for a in results[0]["planned"]], ["A - One.mp3", "B - Two.mp3"]
        )


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class SettingsExportCriteriaTests(unittest.TestCase):
    KEYS = ("export_require_genre", "export_require_cover", "export_require_mp3gain")

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", cfg_file),
                  mock.patch.object(Config, "_instance", None),
                  mock.patch.object(Config, "_data", {})):
            p.start()
            self.addCleanup(p.stop)
        from musicautomate.gui.pages.settings_page import SettingsPage
        self.page = SettingsPage()
        self.addCleanup(self._teardown)

    def _teardown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.processEvents()
        self.page.setParent(None)
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_each_criterion_has_a_checkbox_that_is_on_by_default(self):
        for key in self.KEYS:
            box = self.page._inputs.get(key)
            self.assertIsInstance(box, QCheckBox, key)
            self.assertTrue(box.isChecked(), key)

    def test_unchecking_a_criterion_disables_it_for_the_export(self):
        from musicautomate.core.export_criteria import enabled_criteria
        self.page._inputs["export_require_mp3gain"].setChecked(False)
        self.assertEqual(enabled_criteria(Config()), ["genre", "cover"])

    def test_watcher_settings_live_in_their_own_group_not_export(self):
        # Seit 08.11.2026 laeuft der Watcher nicht mehr nach dem Export:
        # kein Export-Schalter mehr, die Schwelle steht im Block "Artist Watcher".
        for gone in ("artist_watcher_active", "artist_grace_enabled", "artist_min_release_tracks"):
            self.assertNotIn(gone, self.page._inputs)
        group, _label, _field = self.page._row_context(self.page._inputs["artist_stale_days"])
        self.assertEqual(group.property("group_source"), "Artist Watcher")


if __name__ == "__main__":
    unittest.main()
