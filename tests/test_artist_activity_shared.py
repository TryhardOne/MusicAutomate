"""Artist-Watcher-Tracker, Stand 08.11.2026.

1. Treffer auch aus dem EXPORT (jeder Track laeuft dort durch — Kaeufe,
   Laptop-Dateien), Artists aus dem Dateinamen, Namen normalisiert verglichen.
2. Geteilte Ablage <music_dir>/.musicautomate/artist_activity/<RECHNER>.json:
   jeder Rechner schreibt nur seine Datei, gelesen wird die Zusammenfuehrung —
   PC und Laptop sehen dieselbe Uhr.
3. Einmalige Uebernahme der alten %APPDATA%-Datei (ohne deren Gnaden) und
   Nachtrag der Export-Historie aus dem App-Log.
"""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from musicautomate.core import artist_activity as aa
from musicautomate.core.artist_activity import (
    ArtistActivityTracker, artists_from_filename, norm_name,
)


class NormNameTests(unittest.TestCase):
    def test_case_accents_and_punctuation_do_not_matter(self):
        self.assertEqual(norm_name("Balazs_"), norm_name("Balazs."))
        self.assertEqual(norm_name("Kamëleon"), norm_name("KAMELEON"))
        self.assertEqual(norm_name("Rein (NL)"), norm_name("rein nl"))
        self.assertNotEqual(norm_name("Aphøtic"), "")
        self.assertEqual(norm_name("  "), "")

    def test_symbol_only_name_keeps_casefold_form(self):
        self.assertEqual(norm_name("†‡"), "†‡")

    def test_letters_nfkd_cannot_split_are_folded(self):
        self.assertEqual(norm_name("lucavanrøssem"), norm_name("LUCAVANROSSEM"))
        self.assertEqual(norm_name("Mr. Technø"), norm_name("Mr. Techno"))
        self.assertEqual(norm_name("AREA ØNE"), norm_name("Area One"))
        self.assertEqual(norm_name("Łukasz"), norm_name("Lukasz"))

    def test_country_tag_variant(self):
        self.assertEqual(aa.name_variants("Kaspar (DE)"), ["kasparde", "kaspar"])
        self.assertEqual(aa.name_variants("HOF(DE)"), ["hofde", "hof"])
        self.assertEqual(aa.name_variants("Kaspar"), ["kaspar"])


class ArtistsFromFilenameTests(unittest.TestCase):
    def _names(self, f):
        return [a["name"] for a in artists_from_filename(f)]

    def test_comma_segments_stay_whole_and_splits_are_added(self):
        names = self._names("Styles & Breeze, Darren Styles - Tune (Original Mix).mp3")
        self.assertIn("Styles & Breeze", names)
        self.assertIn("Darren Styles", names)
        self.assertIn("Breeze", names)          # zusaetzlich, schadet nicht
        self.assertNotIn("Original", names)

    def test_remixer_and_feat_count(self):
        names = self._names("Green Velvet, Harvard Bass - Lazer Beams (Adam Beyer & Massano Remix).mp3")
        for n in ("Green Velvet", "Harvard Bass", "Adam Beyer", "Massano"):
            self.assertIn(n, names)
        self.assertIn("Bar", self._names("S3RL - Song (feat. Foo & Bar).mp3"))

    def test_remixer_credit_formats(self):
        cases = {
            "Droplex - XTC (David Temessi VIP).mp3": "David Temessi",
            "Kasparov, MC Raw - We Will Dominate (Angerfist Refix).mp3": "Angerfist",
            "Neophyte - Recession (Angerfist Remix Extended).mp3": "Angerfist",
            "Hysta - Gabber Madness (Dr Donk Remix - Extended).mp3": "Dr Donk",
            "ADRIANNA - Power Back (T78 Peak Time Remix).mp3": "T78",
            "Job Nelis - Remember (Zafer Atabey Remix Cut).mp3": "Zafer Atabey",
            "A - B (Somebody Remix (Extended)).mp3": "Somebody",
        }
        for f, remixer in cases.items():
            with self.subTest(f=f):
                self.assertIn(remixer, self._names(f))

    def test_mix_words_and_years_are_not_artists(self):
        for f in ("X - Y (Original Mix).mp3", "X - Y (Extended Mix).mp3", "X - Y (Radio Edit).mp3",
                  "Dione - Muddafuckas (2005 Refix Remaster).mp3"):
            with self.subTest(f=f):
                self.assertEqual(len(self._names(f)), 1, self._names(f))

    def test_country_tag_is_also_recorded_without_it(self):
        self.assertEqual(self._names("Kaspar (DE) - Move.mp3"), ["Kaspar (DE)", "Kaspar"])

    def test_no_schema_no_artists(self):
        self.assertEqual(artists_from_filename("justatitle.mp3"), [])

    def test_no_duplicates_and_no_ids(self):
        arts = artists_from_filename("Adam Beyer, Mark Reeve - Synchronize (Original Mix).mp3")
        self.assertEqual([a["name"] for a in arts], ["Adam Beyer", "Mark Reeve"])
        self.assertTrue(all(a["id"] is None for a in arts))


class _SharedBase(unittest.TestCase):
    """Geteilte Ablage in einem Temp-Ordner, alte %APPDATA%-Datei und App-Log
    ebenfalls Temp — nichts Echtes wird beruehrt."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.shared = root / "newTracks" / ".musicautomate" / "artist_activity"
        self.legacy = root / "appdata" / "artist_activity.json"
        self.log = root / "appdata" / "musicautomate.log"
        self.legacy.parent.mkdir(parents=True)
        for p in (
            mock.patch.dict(os.environ, {aa.ACTIVITY_DIR_ENV: str(self.shared), "COMPUTERNAME": "STUDIOPC"}),
            mock.patch.object(aa, "ARTIST_ACTIVITY_FILE", self.legacy),
            mock.patch.object(aa, "LOG_FILE", self.log),
            mock.patch.object(ArtistActivityTracker, "_instance", None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _tracker(self):
        ArtistActivityTracker._instance = None
        return ArtistActivityTracker()

    def _write_peer(self, host, data):
        self.shared.mkdir(parents=True, exist_ok=True)
        (self.shared / f"{host}.json").write_text(json.dumps(data), encoding="utf-8")


class SharedStoreTests(_SharedBase):
    def test_own_file_per_computer_in_shared_dir(self):
        tr = self._tracker()
        self.assertTrue(tr.shared)
        self.assertEqual(tr.path, self.shared / "STUDIOPC.json")
        tr.record([{"id": "a1", "name": "Acid Asian"}], source="zotify")
        own = json.loads(tr.path.read_text(encoding="utf-8"))
        self.assertIn("a1", own["artists"])
        self.assertFalse(self.legacy.exists(), "alte Datei wird nicht mehr geschrieben")

    def test_hits_of_the_laptop_count_on_the_pc(self):
        laptop_hit = (datetime.now() - timedelta(days=3)).isoformat(timespec="seconds")
        self._write_peer("LAPTOP", {"artists": {"name:adambeyer": {
            "name": "Adam Beyer", "last_seen": laptop_hit, "source": "export"}}})
        tr = self._tracker()
        self.assertEqual(tr.get_last_seen("idbeyer", "Adam Beyer").isoformat(timespec="seconds"), laptop_hit)
        self.assertEqual(tr.get_source("idbeyer", "Adam Beyer"), "export")
        # eigene Datei bleibt frei von Laptop-Daten
        self.assertNotIn("name:adambeyer", json.loads(tr.path.read_text(encoding="utf-8"))["artists"])

    def test_newest_hit_wins_across_computers_and_keys(self):
        old = (datetime.now() - timedelta(days=200)).isoformat(timespec="seconds")
        new = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        self._write_peer("LAPTOP", {"artists": {"x1": {"name": "X", "last_seen": new, "source": "finder"}}})
        tr = self._tracker()
        tr.record([{"id": "x1", "name": "X"}], source="zotify", when=datetime.fromisoformat(old))
        self.assertEqual(tr.get_last_seen("x1", "X").isoformat(timespec="seconds"), new)
        self.assertEqual(tr.get_source("x1", "X"), "finder")

    def test_peer_changes_are_picked_up_after_reload(self):
        tr = self._tracker()
        self.assertIsNone(tr.get_last_seen("z", "Zed"))
        self._write_peer("LAPTOP", {"artists": {"z": {"name": "Zed", "last_seen": "2026-11-01T10:00:00"}}})
        tr.reload()
        self.assertEqual(tr.get_last_seen("z", "Zed"), datetime(2026, 11, 1, 10, 0, 0))

    def test_unreadable_peer_keeps_its_last_state(self):
        self._write_peer("LAPTOP", {"artists": {"z": {"name": "Zed", "last_seen": "2026-11-01T10:00:00"}}})
        tr = self._tracker()
        self.assertIsNotNone(tr.get_last_seen("z", "Zed"))
        (self.shared / "LAPTOP.json").write_text("{kaputt", encoding="utf-8")   # mitten im Sync
        os.utime(self.shared / "LAPTOP.json", (1, 1))
        tr.reload()
        self.assertIsNotNone(tr.get_last_seen("z", "Zed"))

    def test_name_entry_matches_followed_artist_but_other_id_does_not(self):
        tr = self._tracker()
        tr.record([{"id": None, "name": "Balazs_"}], source="export")
        tr.record([{"id": "other", "name": "Atrax"}], source="zotify")
        self.assertIsNotNone(tr.get_last_seen("spotify-balazs", "Balazs."))
        # zweiter Spotify-Artist gleichen Namens erbt den Treffer NICHT
        self.assertIsNone(tr.get_last_seen("another-atrax", "Atrax"))
        # ohne ID (Tracker-Fallback) zaehlt der Name
        self.assertIsNotNone(tr.get_last_seen(None, "atrax"))

    def test_hit_after_grace_voids_grace_even_from_another_computer(self):
        tr = self._tracker()
        tr.record([{"id": "g1", "name": "Gnadi"}], source="zotify", when=datetime.now() - timedelta(days=200))
        tr.grant_grace("g1", "Gnadi")
        self.assertEqual(tr.get_grace("g1", "Gnadi")[0], 1)
        later = (datetime.now() + timedelta(minutes=5)).isoformat(timespec="seconds")
        self._write_peer("LAPTOP", {"artists": {"name:gnadi": {"name": "Gnadi", "last_seen": later, "source": "export"}}})
        tr.reload()
        self.assertEqual(tr.get_grace("g1", "Gnadi"), (0, None))

    def test_late_older_hit_from_laptop_voids_undeserved_grace(self):
        """Review 08.11.: PC vergibt Gnade auf PC-Daten (Treffer vor 200 T.),
        dann kommt der Laptop-Export von vor 30 T. an — die Gnade war nie
        verdient und darf die eine Gnade nicht verbrauchen."""
        tr = self._tracker()
        tr.record([{"id": "ds", "name": "Darren Styles"}], source="zotify",
                  when=datetime.now() - timedelta(days=200))
        tr.grant_grace("ds", "Darren Styles")
        self.assertEqual(tr.get_grace("ds", "Darren Styles")[0], 1)
        laptop = (datetime.now() - timedelta(days=30)).isoformat(timespec="seconds")
        self._write_peer("LAPTOP", {"artists": {"name:darrenstyles": {
            "name": "Darren Styles", "last_seen": laptop, "source": "export"}}})
        tr.reload()
        self.assertEqual(tr.get_grace("ds", "Darren Styles"), (0, None))

    def test_reload_rereads_peer_even_with_same_mtime_and_size(self):
        self._write_peer("LAPTOP", {"artists": {"z": {"name": "Zed", "last_seen": "2026-11-01T10:00:00"}}})
        peer = self.shared / "LAPTOP.json"
        st = peer.stat()
        tr = self._tracker()
        self.assertEqual(tr.get_last_seen("z", "Zed"), datetime(2026, 11, 1, 10, 0, 0))
        peer.write_text(json.dumps({"artists": {"z": {"name": "Zed", "last_seen": "2026-11-02T10:00:00"}}}),
                        encoding="utf-8")
        os.utime(peer, ns=(st.st_atime_ns, st.st_mtime_ns))   # gleiche Sekunde/ns wie vorher
        tr.reload()
        self.assertEqual(tr.get_last_seen("z", "Zed"), datetime(2026, 11, 2, 10, 0, 0))

    def test_country_tag_export_matches_followed_artist_without_it(self):
        tr = self._tracker()
        tr.record_export("Kaspar (DE) - Move.mp3")
        self.assertIsNotNone(tr.get_last_seen("spotify-kaspar", "Kaspar"))
        tr.record_export("Kaufmann - Song.mp3")
        self.assertIsNotNone(tr.get_last_seen("spotify-kaufmann", "Kaufmann (DE)"))

    def test_corrupt_own_file_is_set_aside_not_overwritten(self):
        self.shared.mkdir(parents=True)
        own = self.shared / "STUDIOPC.json"
        own.write_text("{kaputt", encoding="utf-8")
        with mock.patch.object(aa.time, "sleep"):
            tr = self._tracker()
        backups = list(self.shared.glob("STUDIOPC.json.corrupt-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{kaputt")
        # Seit dem Audit 30.11.2026 schreibt die Sitzung mit unlesbarer Datei
        # nichts (vorher sofort eine neue Datei ohne die eigenen Treffer);
        # erst der naechste Start legt sie neu an.
        self.assertFalse(tr.path.exists())
        self.assertTrue(tr.degraded)
        tr = self._tracker()
        self.assertTrue(tr.path.exists())
        self.assertFalse(tr.degraded)

    def test_hits_of_a_fallback_session_are_merged_on_next_start(self):
        tr = self._tracker()   # Migration erledigt (keine Legacy-Datei)
        self.legacy.write_text(json.dumps({"artists": {"fb": {
            "name": "Fallback", "last_seen": "2026-11-20T10:00:00", "source": "zotify"}}}), encoding="utf-8")
        tr = self._tracker()
        self.assertEqual(tr.get_last_seen("fb", "Fallback"), datetime(2026, 11, 20, 10, 0, 0))

    def test_grace_of_the_laptop_counts_on_the_pc(self):
        granted = (datetime.now() - timedelta(days=10)).isoformat(timespec="seconds")
        self._write_peer("LAPTOP", {"artists": {"g1": {"name": "G", "last_seen": "2026-01-01T00:00:00"}},
                                    "grace": {"g1": {"name": "G", "count": 1, "granted_at": granted}}})
        tr = self._tracker()
        count, at = tr.get_grace("g1", "G")
        self.assertEqual((count, at.isoformat(timespec="seconds")), (1, granted))

    def test_record_export_uses_filename_artists(self):
        tr = self._tracker()
        names = tr.record_export("Adam Beyer, Mark Reeve - Synchronize (Original Mix).mp3")
        self.assertEqual(names, ["Adam Beyer", "Mark Reeve"])
        self.assertEqual(tr.get_source("1btv9", "Adam Beyer"), "export")

    def test_without_music_dir_falls_back_to_single_file(self):
        with mock.patch.dict(os.environ, {aa.ACTIVITY_DIR_ENV: "off"}):
            tr = self._tracker()
        self.assertFalse(tr.shared)
        self.assertEqual(tr.path, self.legacy)


class MigrationTests(_SharedBase):
    def test_legacy_hits_move_over_without_their_graces_and_legacy_stays(self):
        legacy = {
            "tracker_start": "2026-05-01T13:05:44",
            "artists": {"acor": {"name": "ACOR", "last_seen": "2026-11-01T18:38:50", "source": "zotify"}},
            "grace": {"never": {"name": "Never", "count": 1, "granted_at": "2026-11-08T00:42:19"}},
        }
        self.legacy.write_text(json.dumps(legacy), encoding="utf-8")
        before = self.legacy.read_bytes()
        tr = self._tracker()
        self.assertEqual(tr.get_last_seen("acor", "ACOR"), datetime(2026, 11, 1, 18, 38, 50))
        self.assertEqual(tr.get_grace("never", "Never"), (0, None))
        self.assertEqual(tr.tracker_start, datetime(2026, 5, 1, 13, 5, 44))
        self.assertEqual(self.legacy.read_bytes(), before)
        own = json.loads(tr.path.read_text(encoding="utf-8"))
        self.assertTrue(own["migrated_appdata"])

    def test_only_deserved_legacy_graces_survive(self):
        legacy = {
            "artists": {
                "deserved": {"name": "Droplex", "last_seen": "2026-05-11T10:00:00", "source": "zotify"},
                "undeserved": {"name": "Recent", "last_seen": "2026-10-01T10:00:00", "source": "zotify"},
            },
            "grace": {
                "deserved": {"name": "Droplex", "count": 1, "granted_at": "2026-11-08T01:04:01"},
                "undeserved": {"name": "Recent", "count": 1, "granted_at": "2026-11-08T00:42:19"},
                "never": {"name": "Never", "count": 1, "granted_at": "2026-11-08T00:42:19"},
                "viaexport": {"name": "Exported", "count": 1, "granted_at": "2026-11-08T00:42:19"},
            },
        }
        self.legacy.write_text(json.dumps(legacy), encoding="utf-8")
        # Export-Historie: "Exported" lief im Juli durch -> Gnade unverdient
        self.log.write_text(
            "2026-07-20 10:00:00 [musicautomate] [Export] Kopiert: Exported - Song.mp3 -> X/\n", encoding="utf-8")
        with mock.patch("musicautomate.core.config.Config") as cfg:
            cfg.return_value.get.side_effect = lambda k, d=None: 180 if k == "artist_stale_days" else d
            tr = self._tracker()
        self.assertEqual(tr.get_grace("deserved", "Droplex")[0], 1)
        self.assertEqual(tr.get_grace("undeserved", "Recent"), (0, None))
        self.assertEqual(tr.get_grace("never", "Never"), (0, None))
        self.assertEqual(tr.get_grace("viaexport", "Exported"), (0, None))
        own = json.loads(tr.path.read_text(encoding="utf-8"))
        self.assertEqual(set(own["grace"]), {"deserved"})

    def test_grace_migration_runs_only_once(self):
        self.legacy.write_text(json.dumps({
            "artists": {"a": {"name": "A", "last_seen": "2026-01-01T00:00:00"}},
            "grace": {"a": {"name": "A", "count": 1, "granted_at": "2026-11-08T01:04:01"}},
        }), encoding="utf-8")
        tr = self._tracker()
        self.assertEqual(tr.get_grace("a", "A")[0], 1)
        own = json.loads(tr.path.read_text(encoding="utf-8"))
        del own["grace"]["a"]
        tr.path.write_text(json.dumps(own), encoding="utf-8")
        tr = self._tracker()
        self.assertEqual(tr.get_grace("a", "A"), (0, None))   # nicht erneut uebernommen
        self.assertIsNotNone(tr.get_last_seen("a", "A"))      # Treffer werden immer gemergt


class LogBackfillTests(_SharedBase):
    def test_export_lines_de_en_and_cp1252_are_backfilled(self):
        lines = [
            "2026-04-23 17:24:22 [musicautomate] [Export] Kopiert: Green Velvet, Harvard Bass - Lazer Beams (Adam Beyer & Massano Remix).mp3 -> Melodic Techno/",
            "2026-06-02 10:00:00 [musicautomate] [Export] Overwritten: Rein (NL) - Synergy.mp3 -> Techno/",
            "2026-04-07 09:00:00 [musicautomate] [Export] Ueberschrieben: Old Spelling - Track.mp3 -> Techno/",
            "2026-06-03 10:00:00 [musicautomate] [Genre] Kopiert: Fake - Nope.mp3 -> X/",
            "2026-11-08 00:40:58 [musicautomate] [Export] Kopiert: Acid Asian - Acid Reverie (Extended Mix).mp3 -> Hard Dance/",
        ]
        data = ("\n".join(lines) + "\n").encode("utf-8")
        data += "2026-05-09 12:00:00 [musicautomate] [Export] Kopiert: Kamëleon - Song.mp3 -> Techno/\n".encode("cp1252")
        self.log.write_bytes(data)
        tr = self._tracker()
        self.assertEqual(tr.get_last_seen("x", "Adam Beyer"), datetime(2026, 4, 23, 17, 24, 22))
        self.assertEqual(tr.get_last_seen("x", "Massano"), datetime(2026, 4, 23, 17, 24, 22))
        self.assertEqual(tr.get_last_seen("x", "Rein (NL)"), datetime(2026, 6, 2, 10, 0, 0))
        self.assertEqual(tr.get_last_seen("x", "Acid Asian"), datetime(2026, 11, 8, 0, 40, 58))
        self.assertEqual(tr.get_last_seen("x", "Kamëleon"), datetime(2026, 5, 9, 12, 0, 0))
        self.assertIsNone(tr.get_last_seen("x", "Fake"))   # nur [Export]-Zeilen
        self.assertEqual(tr.get_last_seen("x", "Old Spelling"), datetime(2026, 4, 7, 9, 0, 0))

    def test_backfill_never_overrides_newer_hit_and_runs_once(self):
        self.legacy.write_text(json.dumps({"artists": {"name:acidasian": {
            "name": "Acid Asian", "last_seen": "2026-11-09T00:00:00", "source": "finder"}}}), encoding="utf-8")
        self.log.write_text(
            "2026-11-08 00:40:58 [musicautomate] [Export] Kopiert: Acid Asian - Acid Reverie.mp3 -> X/\n",
            encoding="utf-8")
        tr = self._tracker()
        self.assertEqual(tr.get_source("id", "Acid Asian"), "finder")
        with open(self.log, "a", encoding="utf-8") as f:
            f.write("2026-11-10 00:00:00 [musicautomate] [Export] Kopiert: Newbie - T.mp3 -> X/\n")
        tr = self._tracker()
        self.assertIsNone(tr.get_last_seen("id", "Newbie"))   # Nachtrag nur einmal


class ExporterRecordsActivityTests(unittest.TestCase):
    def test_each_copied_track_is_recorded_and_errors_never_break_the_export(self):
        from musicautomate.core.exporter import Exporter
        with tempfile.TemporaryDirectory() as root:
            src, lib, dump = (os.path.join(root, d) for d in ("src", "lib", "dump"))
            for d in (src, lib, dump):
                os.makedirs(d)
            actions = []
            for name in ("Acid Asian - Acid Reverie (Extended Mix).mp3", "Adam Beyer - Synchronize.mp3"):
                open(os.path.join(src, name), "w").close()
                actions.append({"filename": name, "src": os.path.join(src, name),
                                "dst": os.path.join(lib, "Techno", name), "genre": "Techno",
                                "target_dir": os.path.join(lib, "Techno"), "target_dir_exists": False,
                                "exists": False})
            ex = Exporter.__new__(Exporter)
            ex._log = lambda *a, **k: None
            ex._base_dir, ex._library_dir, ex._dump_dir = src, lib, dump
            ex._reduce_dump_cover, ex._dump_cover_max_px = False, 300
            ex._run_genre_title_name_adder = lambda: None
            with mock.patch.object(aa, "ArtistActivityTracker") as T:
                T.return_value.record_export.side_effect = [None, RuntimeError("platte voll")]
                stats = ex.execute(actions, copy_to_dump=False)
            self.assertEqual(stats["copied"], 2)
            self.assertEqual([c.args[0] for c in T.return_value.record_export.call_args_list],
                             [a["filename"] for a in actions])


class WatchPathsSkipHiddenTests(unittest.TestCase):
    def test_tracker_folder_is_not_watched(self):
        from musicautomate.gui.main_window import MainWindow
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, ".musicautomate", "artist_activity"))
            os.makedirs(os.path.join(root, "sub"))
            dirs, _files = MainWindow._resolve_watch_paths(root)
        self.assertIn(os.path.join(root, "sub"), dirs)
        self.assertFalse(any(".musicautomate" in d for d in dirs))


if __name__ == "__main__":
    unittest.main()
