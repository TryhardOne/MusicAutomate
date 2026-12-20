"""Verlauf (28.11.2026): die Exportliste als Ansicht auf der Export-Seite.

core/export_history liefert dafuer
  * history_rows(): ALLE Exporte (nicht nur den juengsten je Ziel), juengste
    zuerst, mit Rechner und der Auskunft, ob die Datei noch an ihrem Ort liegt;
  * die geteilte Ablage <music_dir>/.musicautomate/export_history/<RECHNER>.jsonl
    (sync_shared): jeder Rechner spiegelt seine eigenen Datensaetze dorthin und
    liest die Dateien aller Rechner mit — PC und Laptop zeigen denselben
    Verlauf (wie der Artist-Tracker seit 08.11.2026). Die Exportliste in
    %APPDATA% bleibt, was sie fuer Auto-Cue ist: die Liste DIESES Rechners;
  * load_history(): Log-Uebernahme + Spiegeln + Lesen in einem Schritt (laeuft
    im Worker der Export-Seite).

Lauf: python -m pytest tests/test_export_history_verlauf.py -q
"""

import json
import ntpath
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from musicautomate.core import export_history as eh
from musicautomate.core import exporter as ex_mod
from musicautomate.core.exporter import Exporter
from musicautomate.core.i18n import t


NOW = datetime(2026, 11, 28, 12, 0, 0)


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.hist = self.root / "appdata" / "export_history.jsonl"
        self.lib = self.root / "Library"
        self.lib.mkdir()
        self.shared = self.root / "newTracks" / ".musicautomate" / "export_history"
        self.host = eh.current_host()

    def tearDown(self):
        self._tmp.cleanup()

    def _track(self, genre: str, name: str, content: bytes = b"AUDIO") -> str:
        folder = self.lib / genre
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / name
        p.write_bytes(content)
        return str(p)

    def _record(self, dst, when=None, overwritten=False, genre="Techno"):
        self.assertTrue(eh.record_export(
            dst, filename=os.path.basename(dst), genre=genre, src=None,
            overwritten=overwritten, path=self.hist, when=when,
        ))

    def _peer(self, host: str, records: list[dict]) -> Path:
        """Datei eines ANDEREN Rechners in der geteilten Ablage."""
        self.shared.mkdir(parents=True, exist_ok=True)
        p = self.shared / f"{host}.jsonl"
        with open(p, "a", encoding="utf-8", newline="\n") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return p

    @staticmethod
    def _raw(dst: str, ts: str, host: str, genre="Techno", overwritten=False, source="export") -> dict:
        return {"v": 1, "ts": ts, "host": host, "filename": os.path.basename(dst.replace("\\", "/")),
                "src": None, "dst": dst, "genre": genre, "ext": ".mp3", "overwritten": overwritten,
                "size": None, "mtime_ns": None, "source": source}

    def _shared_lines(self, host: str | None = None) -> list[dict]:
        p = self.shared / f"{host or self.host}.jsonl"
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _rows(self, **kwargs):
        kwargs.setdefault("path", self.hist)
        kwargs.setdefault("shared_dir", None)
        return eh.history_rows(str(self.lib), **kwargs)


# ----------------------------------------------------------------------
# Wo liegt die geteilte Ablage?
# ----------------------------------------------------------------------

class ResolveSharedDirTests(_Tmp):
    def _env(self, **values):
        env = {k: v for k, v in os.environ.items()
               if k not in (eh.HISTORY_DIR_ENV, "MUSICAUTOMATE_ACTIVITY_DIR")}
        env.update(values)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_suite_default_is_off(self):
        # conftest: die Suite schreibt nie in den echten newTracks-Ordner.
        self.assertEqual(os.environ.get(eh.HISTORY_DIR_ENV), "off")
        self.assertIsNone(eh.resolve_shared_dir())

    def test_off_values_disable(self):
        for value in ("off", "OFF", "0", "none", "", "  "):
            with self._env(**{eh.HISTORY_DIR_ENV: value}):
                self.assertIsNone(eh.resolve_shared_dir(), value)

    def test_path_override(self):
        with self._env(**{eh.HISTORY_DIR_ENV: str(self.shared)}):
            self.assertEqual(eh.resolve_shared_dir(), self.shared)

    def test_default_sits_next_to_the_artist_tracker_in_music_dir(self):
        music = self.root / "newTracks"
        music.mkdir()
        with self._env(), mock.patch.object(eh, "_music_dir", lambda: str(music)):
            self.assertEqual(eh.resolve_shared_dir(), music / ".musicautomate" / "export_history")

    def test_missing_music_dir_means_local_only(self):
        with self._env(), mock.patch.object(eh, "_music_dir", lambda: str(self.root / "gibtsnicht")):
            self.assertIsNone(eh.resolve_shared_dir())
        with self._env(), mock.patch.object(eh, "_music_dir", lambda: ""):
            self.assertIsNone(eh.resolve_shared_dir())

    def test_redirected_tracker_switches_the_shared_history_off(self):
        # Wer den Tracker umbiegt (Tests, Kindprozesse der Suite), bekommt
        # keinen Verlauf im echten music_dir untergeschoben.
        music = self.root / "newTracks"
        music.mkdir()
        for value in ("off", str(self.root / "tracker")):
            with self._env(MUSICAUTOMATE_ACTIVITY_DIR=value), \
                    mock.patch.object(eh, "_music_dir", lambda: str(music)):
                self.assertIsNone(eh.resolve_shared_dir(), value)


# ----------------------------------------------------------------------
# Spiegeln in die geteilte Ablage
# ----------------------------------------------------------------------

class SyncSharedTests(_Tmp):
    def _sync(self, **kwargs):
        return eh.sync_shared(self.hist, self.shared, **kwargs)

    def test_mirrors_every_local_record_once(self):
        a = self._track("Techno", "A - One.mp3")
        b = self._track("Trance", "B - Two.mp3")
        self._record(a, when=NOW - timedelta(days=2))
        self._record(b, when=NOW - timedelta(days=1), genre="Trance")
        self.assertEqual(self._sync(), 2)
        lines = self._shared_lines()
        self.assertEqual([r["filename"] for r in lines], ["A - One.mp3", "B - Two.mp3"])
        self.assertEqual({r["host"] for r in lines}, {self.host})
        before = (self.shared / f"{self.host}.jsonl").read_bytes()
        # Zweiter Lauf: nichts zu tun, Datei unveraendert.
        self.assertEqual(self._sync(), 0)
        self.assertEqual((self.shared / f"{self.host}.jsonl").read_bytes(), before)

    def test_only_new_records_are_appended(self):
        a = self._track("Techno", "A - One.mp3")
        self._record(a, when=NOW - timedelta(days=2))
        self._sync()
        b = self._track("Techno", "B - Two.mp3")
        self._record(b, when=NOW)
        self.assertEqual(self._sync(), 1)
        self.assertEqual([r["filename"] for r in self._shared_lines()], ["A - One.mp3", "B - Two.mp3"])

    def test_same_target_exported_twice_is_two_records(self):
        a = self._track("Techno", "A - One.mp3")
        self._record(a, when=NOW - timedelta(days=2))
        self._record(a, when=NOW, overwritten=True)
        self.assertEqual(self._sync(), 2)
        self.assertEqual([r["overwritten"] for r in self._shared_lines()], [False, True])

    def test_backfill_header_is_not_mirrored(self):
        log = self.root / "musicautomate.log"
        dst = self._track("Techno", "A - One.mp3")
        log.write_text(
            "2026-11-01 10:00:00 [musicautomate] [Export] Kopiert: A - One.mp3 -> Techno/\n",
            encoding="utf-8",
        )
        self.assertEqual(eh.backfill_from_log(log, str(self.lib), self.hist), 1)
        self.assertEqual(self._sync(), 1)
        lines = self._shared_lines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["source"], "log_backfill")
        self.assertEqual(os.path.normcase(lines[0]["dst"]), os.path.normcase(os.path.abspath(dst)))

    def test_without_shared_dir_nothing_happens(self):
        self._record(self._track("Techno", "A - One.mp3"))
        self.assertEqual(eh.sync_shared(self.hist, None), 0)
        self.assertFalse((self.root / "newTracks").exists())

    def test_default_shared_dir_comes_from_resolve(self):
        self._record(self._track("Techno", "A - One.mp3"))
        with mock.patch.object(eh, "resolve_shared_dir", lambda: self.shared):
            self.assertEqual(eh.sync_shared(self.hist), 1)
        self.assertEqual(len(self._shared_lines()), 1)

    def test_never_raises_and_reports_the_error(self):
        self._record(self._track("Techno", "A - One.mp3"))
        blocker = self.root / "blocker"
        blocker.write_text("x", encoding="utf-8")     # Datei, wo ein Ordner sein muesste
        errors = []
        self.assertEqual(eh.sync_shared(self.hist, blocker / "export_history", on_error=errors.append), 0)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], OSError)
        # Ohne on_error: still.
        self.assertEqual(eh.sync_shared(self.hist, blocker / "export_history"), 0)

    def test_a_stuck_mirror_never_stops_or_delays_the_next_one(self):
        # Review 28.11.2026: ein Spiegeln haengt auf einem Cloud-Laufwerk (und wird mit
        # seinem Worker abgewuergt, stop_workers -> terminate). Hielte es dabei
        # eine Sperre, hinge jeder weitere Export dahinter — oder, mit einer
        # nicht-wartenden Sperre, bliebe das Spiegeln fuer den Rest der Sitzung
        # still aus. Darum: KEINE Sperre um die geteilte Datei. Jedes Spiegeln
        # arbeitet fuer sich; doppelt Angehaengtes faellt beim Lesen zusammen.
        import threading
        self._record(self._track("Techno", "A - One.mp3"), when=NOW)
        target = str(self.shared / f"{self.host}.jsonl")
        stuck = threading.Event()
        release = threading.Event()
        real = eh._read_objects

        def reading(p):
            if threading.current_thread().name == "haengt" and str(p) == target:
                stuck.set()
                release.wait(10)                       # "Cloud-Laufwerk antwortet nicht"
            return real(p)

        results = {}
        with mock.patch.object(eh, "_read_objects", reading):
            hung = threading.Thread(target=lambda: results.setdefault("hung", self._sync()), name="haengt")
            hung.start()
            try:
                self.assertTrue(stuck.wait(5))
                done = []
                runner = threading.Thread(target=lambda: done.append(self._sync()))
                runner.start()
                runner.join(3)
                self.assertFalse(runner.is_alive(), "sync_shared wartet auf ein anderes Spiegeln")
                self.assertEqual(done, [1])                # gespiegelt, nicht uebersprungen
                self.assertEqual([r["filename"] for r in self._shared_lines()], ["A - One.mp3"])
            finally:
                release.set()
                hung.join(10)
        self.assertEqual(results["hung"], 0)               # der Nachzuegler findet alles vor
        self.assertEqual(len(self._shared_lines()), 1)

    def test_concurrent_mirrors_lose_nothing_and_show_every_export_once(self):
        import threading
        names = [f"T - {i:03d}.mp3" for i in range(60)]
        for i, name in enumerate(names):
            self._record(self._track("Techno", name), when=NOW - timedelta(seconds=i))
        start = threading.Event()

        def run():
            start.wait(5)
            eh.sync_shared(self.hist, self.shared)

        threads = [threading.Thread(target=run) for _ in range(8)]
        for th in threads:
            th.start()
        start.set()
        for th in threads:
            th.join(10)
        self.assertEqual(self._sync(), 0)                  # nichts fehlt mehr
        mirrored = {r["filename"] for r in eh._read_objects(self.shared / f"{self.host}.jsonl")}
        self.assertEqual(mirrored, set(names))
        rows = self._rows(shared_dir=self.shared)
        self.assertEqual(sorted(r.filename for r in rows), names)   # jede Zeile genau einmal

    def test_torn_shared_line_heals_on_the_next_sync(self):
        # Cloud-Laufwerk bricht einen Schreibvorgang ab: die halbe Zeile zaehlt nicht,
        # der Datensatz kommt beim naechsten Mal vollstaendig nach.
        a = self._track("Techno", "A - One.mp3")
        self._record(a, when=NOW)
        self._sync()
        own = self.shared / f"{self.host}.jsonl"
        whole = own.read_bytes()
        own.write_bytes(whole[: len(whole) // 2])     # abgeschnitten, ohne Zeilenende
        self.assertEqual(self._sync(), 1)
        good = [r for r in eh._read_objects(own) if r.get("dst")]
        self.assertEqual([r["filename"] for r in good], ["A - One.mp3"])


# ----------------------------------------------------------------------
# Zeilen fuer die Ansicht
# ----------------------------------------------------------------------

class HistoryRowsTests(_Tmp):
    def test_every_export_newest_first(self):
        a = self._track("Techno", "A - One.mp3")
        b = self._track("Trance", "B - Two.mp3")
        self._record(a, when=NOW - timedelta(days=3))
        self._record(b, when=NOW - timedelta(days=2), genre="Trance")
        self._record(a, when=NOW - timedelta(days=1), overwritten=True)
        rows = self._rows()
        self.assertEqual([(r.filename, r.overwritten) for r in rows],
                         [("A - One.mp3", True), ("B - Two.mp3", False), ("A - One.mp3", False)])
        self.assertEqual([r.genre for r in rows], ["Techno", "Trance", "Techno"])
        self.assertEqual(rows[0].when, NOW - timedelta(days=1))
        self.assertEqual({r.host for r in rows}, {self.host})
        self.assertEqual({r.source for r in rows}, {"export"})

    def test_same_second_keeps_the_export_order_reversed(self):
        # Ein Lauf schreibt mehrere Tracks in derselben Sekunde: der zuletzt
        # exportierte steht oben.
        names = ["A - 1.mp3", "A - 2.mp3", "A - 3.mp3"]
        for name in names:
            self._record(self._track("Techno", name), when=NOW)
        self.assertEqual([r.filename for r in self._rows()], names[::-1])

    def test_unreadable_time_sorts_last(self):
        good = self._track("Techno", "Gut.mp3")
        self._record(good, when=NOW)
        with open(self.hist, "a", encoding="utf-8") as f:
            f.write(json.dumps(self._raw(self._track("Techno", "Ohne Zeit.mp3"), "kaputt", self.host)) + "\n")
        rows = self._rows()
        self.assertEqual([r.filename for r in rows], ["Gut.mp3", "Ohne Zeit.mp3"])
        self.assertIsNone(rows[1].when)

    def test_exists_flag(self):
        there = self._track("Techno", "Da.mp3")
        gone = self._track("Techno", "Weg.mp3")
        self._record(there, when=NOW)
        self._record(gone, when=NOW - timedelta(days=1))
        os.remove(gone)
        rows = self._rows()
        self.assertEqual([(r.filename, r.exists) for r in rows], [("Da.mp3", True), ("Weg.mp3", False)])
        self.assertEqual(rows[0].path, os.path.abspath(there))

    def test_missing_genre_folder_means_missing_file(self):
        gone = self._track("Schranz", "Weg.mp3")
        self._record(gone, when=NOW, genre="Schranz")
        os.remove(gone)
        os.rmdir(self.lib / "Schranz")
        self.assertEqual([r.exists for r in self._rows()], [False])

    def test_exists_is_unknown_without_the_check(self):
        self._record(self._track("Techno", "Da.mp3"), when=NOW)
        self.assertEqual([r.exists for r in self._rows(check_exists=False)], [None])

    def test_one_directory_listing_per_folder(self):
        # Cloud-Laufwerk: nie ein Dateisystem-Aufruf je Zeile.
        for i in range(6):
            self._record(self._track("Techno", f"T - {i}.mp3"), when=NOW - timedelta(minutes=i))
        for i in range(4):
            self._record(self._track("Trance", f"R - {i}.mp3"), when=NOW - timedelta(hours=i + 1), genre="Trance")
        real = os.scandir
        seen = []

        def counting(path):
            seen.append(os.path.basename(str(path)))
            return real(path)

        with mock.patch.object(eh.os, "scandir", counting), \
                mock.patch.object(eh.os.path, "isfile", side_effect=AssertionError("kein isfile je Zeile")), \
                mock.patch.object(eh.os.path, "exists", side_effect=AssertionError("kein exists je Zeile")):
            rows = self._rows()
        self.assertEqual(len(rows), 10)
        self.assertTrue(all(r.exists for r in rows))
        self.assertEqual(sorted(seen), ["Techno", "Trance"])

    def test_unreadable_folder_leaves_exists_unknown(self):
        self._record(self._track("Techno", "Da.mp3"), when=NOW)

        def broken(path):
            raise PermissionError("gesperrt")

        with mock.patch.object(eh.os, "scandir", broken):
            self.assertEqual([r.exists for r in self._rows()], [None])

    def test_cancel_stops_the_file_checks(self):
        self._record(self._track("Techno", "Da.mp3"), when=NOW)
        rows = self._rows(cancel=lambda: True)
        self.assertEqual([r.filename for r in rows], ["Da.mp3"])
        self.assertEqual([r.exists for r in rows], [None])

    def test_other_machines_are_merged(self):
        mine = self._track("Techno", "Meins.mp3")
        theirs = self._track("Trance", "Laptop.mp3")
        self._record(mine, when=NOW - timedelta(days=1))
        self._peer("STUDIOLAPTOP", [self._raw(theirs, "2026-11-28T09:00:00", "STUDIOLAPTOP", genre="Trance")])
        rows = self._rows(shared_dir=self.shared)
        self.assertEqual([(r.filename, r.host) for r in rows],
                         [("Laptop.mp3", "STUDIOLAPTOP"), ("Meins.mp3", self.host)])
        self.assertTrue(all(r.exists for r in rows))

    def test_two_machines_same_second_same_target_are_two_exports(self):
        # Der Rechner gehoert zur Identitaet eines Datensatzes.
        dst = self._track("Techno", "Beide.mp3")
        self._record(dst, when=NOW)
        own = json.loads(self.hist.read_text(encoding="utf-8").splitlines()[0])
        self._peer("STUDIOLAPTOP", [dict(own, host="STUDIOLAPTOP")])
        rows = self._rows(shared_dir=self.shared)
        self.assertEqual(sorted(r.host for r in rows), sorted(["STUDIOLAPTOP", self.host]))

    def test_own_mirror_does_not_duplicate(self):
        self._record(self._track("Techno", "Meins.mp3"), when=NOW)
        eh.sync_shared(self.hist, self.shared)
        self.assertEqual(len(self._rows(shared_dir=self.shared)), 1)

    def test_own_mirror_restores_a_lost_local_list(self):
        # %APPDATA% neu aufgesetzt: der eigene Spiegel traegt den Verlauf weiter.
        self._record(self._track("Techno", "Meins.mp3"), when=NOW)
        eh.sync_shared(self.hist, self.shared)
        self.hist.unlink()
        self.assertEqual([r.filename for r in self._rows(shared_dir=self.shared)], ["Meins.mp3"])

    def test_foreign_library_path_is_mapped_onto_this_library(self):
        # Der Laptop hat die Library unter einem anderen Pfad eingebunden.
        self._track("Hard Techno", "X - Y (Extended Mix).mp3")
        foreign = "Q:\\Musik\\Library\\Hard Techno\\X - Y (Extended Mix).mp3"
        self._peer("STUDIOLAPTOP", [self._raw(foreign, "2026-11-28T09:00:00", "STUDIOLAPTOP", genre="Hard Techno")])
        (row,) = self._rows(shared_dir=self.shared)
        self.assertEqual(row.dst, foreign)
        self.assertEqual(row.path, os.path.join(str(self.lib), "Hard Techno", "X - Y (Extended Mix).mp3"))
        self.assertEqual(row.filename, "X - Y (Extended Mix).mp3")
        self.assertTrue(row.exists)

    def test_without_library_dir_the_recorded_path_is_used(self):
        dst = self._track("Techno", "Da.mp3")
        self._record(dst, when=NOW)
        (row,) = eh.history_rows(None, path=self.hist, shared_dir=None)
        self.assertEqual(row.path, os.path.abspath(dst))
        self.assertTrue(row.exists)

    def test_broken_lines_and_foreign_junk_are_skipped(self):
        self._record(self._track("Techno", "Gut.mp3"), when=NOW)
        with open(self.hist, "a", encoding="utf-8") as f:
            f.write("{kaputt\n")
            f.write(json.dumps({"v": 1, "ts": "2026-11-20T10:00:00"}) + "\n")           # ohne Ziel
            f.write(json.dumps({"v": 1, "backfilled": "2026-11-21T00:00:00", "n": 0, "found": 0}) + "\n")
        self.shared.mkdir(parents=True)
        (self.shared / "KAPUTT.jsonl").write_bytes(b"\xff\xfe\x00kein json\n")
        (self.shared / "notiz.txt").write_text("keine Verlaufsdatei", encoding="utf-8")
        self.assertEqual([r.filename for r in self._rows(shared_dir=self.shared)], ["Gut.mp3"])

    def test_no_files_no_rows(self):
        self.assertEqual(self._rows(), [])
        self.assertEqual(self._rows(shared_dir=self.shared), [])

    def test_unreachable_library_leaves_exists_unknown(self):
        # Cloud-Laufwerk nicht eingebunden: "weiss ich nicht" statt "alles weg".
        dst = self._track("Techno", "Da.mp3")
        self._record(dst, when=NOW)
        gone_lib = self.root / "nicht eingebunden"
        rows = eh.history_rows(str(gone_lib), path=self.hist, shared_dir=None)
        self.assertEqual([(r.filename, r.exists) for r in rows], [("Da.mp3", None)])

    def test_junk_in_a_shared_file_never_breaks_the_history(self):
        # Die Dateien der anderen Rechner sind Fremd-Input (Review 28.11.2026):
        # eine Zeit am Rand des Wertebereichs (astimezone -> OverflowError) und
        # ein NUL-Zeichen im Ziel (scandir -> ValueError) duerfen den Verlauf
        # nicht fuer beide Rechner lahmlegen.
        self._record(self._track("Techno", "Gut.mp3"), when=NOW)
        self._peer("STUDIOLAPTOP", [
            self._raw("Q:\\L\\Techno\\Rand.mp3", "0001-01-01T00:00:00+14:00", "STUDIOLAPTOP"),
            self._raw("Q:\\L\\Tech\x00no\\Nul.mp3", "2026-11-27T10:00:00", "STUDIOLAPTOP"),
        ])
        rows = self._rows(shared_dir=self.shared)
        self.assertEqual([r.filename for r in rows], ["Gut.mp3", "Nul.mp3", "Rand.mp3"])
        by_name = {r.filename: r for r in rows}
        self.assertTrue(by_name["Gut.mp3"].exists)
        self.assertIsNone(by_name["Rand.mp3"].when)
        self.assertIsNone(by_name["Nul.mp3"].exists)       # Ordner nicht lesbar: unbekannt
        # Auch der Weg ueber load_history haelt.
        again = eh.load_history(str(self.lib), path=self.hist, shared_dir=self.shared,
                                log_file=self.root / "kein.log")
        self.assertEqual(len(again), 3)


class LocalPathWindowsTests(unittest.TestCase):
    """local_path mit Windows-Pfadregeln (produktiv laeuft der Code dort)."""

    LIB = "N:\\Sync\\STUDIOPC\\Library"

    def _local(self, dst, lib=None):
        with mock.patch.object(eh.os, "path", ntpath):
            return eh.local_path(dst, self.LIB if lib is None else lib)

    def test_target_in_this_library_stays_as_recorded(self):
        for dst in (
            "N:\\Sync\\STUDIOPC\\Library\\Techno\\A - B.mp3",
            "n:\\sync\\studiopc\\library\\Techno\\A - B.mp3",     # andere Schreibweise
            "N:/Sync/STUDIOPC/Library/Techno/A - B.mp3",                # andere Trenner
        ):
            self.assertEqual(self._local(dst), dst)

    def test_foreign_library_is_mapped_by_genre_folder_and_name(self):
        expected = self.LIB + "\\Hard Techno\\A - B.mp3"
        for dst in (
            "Q:\\Musik\\Lib\\Hard Techno\\A - B.mp3",
            "\\\\nas\\musik\\Hard Techno\\A - B.mp3",                         # UNC
            "N:\\Sync\\STUDIOPC\\Library2\\Hard Techno\\A - B.mp3",  # nur gleicher Anfang
        ):
            self.assertEqual(self._local(dst), expected, dst)

    def test_targets_without_a_genre_folder_are_left_alone(self):
        # Kein Ordnername zum Umsetzen: nie einen laufwerksrelativen Pfad
        # ("N:a.mp3") oder einen Sprung aus der Library bauen.
        for dst in ("Q:\\a.mp3", "a.mp3", "Q:\\Lib\\..\\a.mp3", "Q:\\Lib\\Techno\\.."):
            self.assertEqual(self._local(dst), dst, dst)

    def test_without_library_nothing_is_mapped(self):
        self.assertEqual(self._local("Q:\\Lib\\Techno\\a.mp3", lib=""), "Q:\\Lib\\Techno\\a.mp3")


# ----------------------------------------------------------------------
# load_history: der eine Aufruf des Workers
# ----------------------------------------------------------------------

class LoadHistoryTests(_Tmp):
    def test_backfills_mirrors_and_reads(self):
        old = self._track("Techno", "Alt - Aus dem Log.mp3")
        new = self._track("Trance", "Neu - Frisch.mp3")
        log = self.root / "musicautomate.log"
        log.write_text(
            "2026-10-01 10:00:00 [musicautomate] [Export] Kopiert: Alt - Aus dem Log.mp3 -> Techno/\n",
            encoding="utf-8",
        )
        self._record(new, when=NOW, genre="Trance")
        rows = eh.load_history(str(self.lib), path=self.hist, shared_dir=self.shared, log_file=log)
        self.assertEqual([(r.filename, r.source) for r in rows],
                         [("Neu - Frisch.mp3", "export"), ("Alt - Aus dem Log.mp3", "log_backfill")])
        self.assertEqual(os.path.normcase(rows[1].path), os.path.normcase(os.path.abspath(old)))
        # Beides liegt jetzt auch in der geteilten Ablage.
        self.assertEqual(len(self._shared_lines()), 2)
        # Zweiter Aufruf: gleiche Zeilen, nichts doppelt.
        again = eh.load_history(str(self.lib), path=self.hist, shared_dir=self.shared, log_file=log)
        self.assertEqual([r.filename for r in again], [r.filename for r in rows])
        self.assertEqual(len(self._shared_lines()), 2)

    def test_cancel_skips_the_writing_steps(self):
        # stop_workers (Sprachwechsel/Schliessen): nichts mehr anfangen, was
        # schreibt — nur noch liefern, was schnell lesbar ist.
        self._track("Techno", "Alt - Aus dem Log.mp3")
        log = self.root / "musicautomate.log"
        log.write_text(
            "2026-10-01 10:00:00 [musicautomate] [Export] Kopiert: Alt - Aus dem Log.mp3 -> Techno/\n",
            encoding="utf-8",
        )
        self._record(self._track("Trance", "Neu - Frisch.mp3"), when=NOW, genre="Trance")
        rows = eh.load_history(str(self.lib), path=self.hist, shared_dir=self.shared, log_file=log,
                               cancel=lambda: True)
        self.assertEqual([r.filename for r in rows], ["Neu - Frisch.mp3"])
        self.assertFalse(eh.is_backfilled(self.hist))
        self.assertFalse(self.shared.exists())

    def test_log_takeover_checks_the_files_without_holding_the_list_lock(self):
        # Review 28.11.2026: die Uebernahme fragt je Ziel das Dateisystem
        # (Cloud-Laufwerk). Hielte sie dabei die Sperre der Exportliste, wartete
        # record_export eines laufenden Exports so lange — und ein in dieser
        # Zeit abgewuergter Worker liesse die Sperre fuer immer belegt.
        for name in ("A - 1.mp3", "A - 2.mp3"):
            self._track("Techno", name)
        log = self.root / "musicautomate.log"
        log.write_text(
            "2026-10-01 10:00:00 [musicautomate] [Export] Kopiert: A - 1.mp3 -> Techno/\n"
            "2026-10-02 10:00:00 [musicautomate] [Export] Kopiert: A - 2.mp3 -> Techno/\n",
            encoding="utf-8",
        )
        real = os.path.isfile
        held = []

        def watching(p):
            held.append(eh._LOCK._is_owned())
            return real(p)

        with mock.patch.object(eh.os.path, "isfile", watching):
            self.assertEqual(eh.backfill_from_log(log, str(self.lib), self.hist), 2)
        self.assertEqual(held, [False, False])
        self.assertTrue(eh.is_backfilled(self.hist))

    def test_unusable_shared_dir_still_shows_the_local_history(self):
        self._record(self._track("Techno", "Da.mp3"), when=NOW)
        blocker = self.root / "blocker"
        blocker.write_text("x", encoding="utf-8")
        rows = eh.load_history(str(self.lib), path=self.hist, shared_dir=blocker / "export_history",
                               log_file=self.root / "kein.log")
        self.assertEqual([r.filename for r in rows], ["Da.mp3"])


# ----------------------------------------------------------------------
# Exporter: spiegelt nach der Library-Phase
# ----------------------------------------------------------------------

def _exporter(base, lib, dump, log):
    ex = Exporter.__new__(Exporter)
    ex._log = log
    ex._base_dir = base
    ex._library_dir = lib
    ex._dump_dir = dump
    ex._reduce_dump_cover = False
    ex._dump_cover_max_px = 300
    ex._run_genre_title_name_adder = lambda: None
    ex._record_artist_activity = lambda filename: None
    return ex


class ExporterSyncTests(_Tmp):
    def setUp(self):
        super().setUp()
        self.src = self.root / "src"
        self.dump = self.root / "dump"
        self.src.mkdir()
        self.dump.mkdir()
        for target, value in ((eh, ("EXPORT_HISTORY_FILE", self.hist)),):
            patcher = mock.patch.object(target, *value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(eh, "resolve_shared_dir", lambda: self.shared)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.logs: list[str] = []
        self.ex = _exporter(str(self.src), str(self.lib), str(self.dump), self.logs.append)

    def _action(self, name, genre="Techno"):
        src = self.src / name
        src.write_bytes(b"NEU")
        target_dir = self.lib / genre
        return {"filename": name, "src": str(src), "dst": str(target_dir / name), "genre": genre,
                "target_dir": str(target_dir), "target_dir_exists": target_dir.is_dir(), "exists": False}

    def test_export_lands_in_the_shared_history(self):
        actions = [self._action("A - One.mp3"), self._action("B - Two.mp3", genre="Trance")]
        stats = self.ex.execute(actions, copy_to_dump=False)
        self.assertEqual(stats["copied"], 2)
        self.assertEqual([r["filename"] for r in self._shared_lines()], ["A - One.mp3", "B - Two.mp3"])
        rows = eh.history_rows(str(self.lib), shared_dir=self.shared)
        self.assertEqual(sorted(r.filename for r in rows), ["A - One.mp3", "B - Two.mp3"])
        self.assertTrue(all(r.exists for r in rows))

    def test_cancelled_export_mirrors_what_was_copied(self):
        actions = [self._action("A - One.mp3"), self._action("B - Two.mp3")]
        calls = {"n": 0}

        def cancel():
            calls["n"] += 1
            return calls["n"] > 1          # nach dem ersten Track abbrechen

        stats = self.ex.execute(actions, copy_to_dump=False, cancel_check=cancel)
        self.assertTrue(stats["cancelled"])
        self.assertEqual([r["filename"] for r in self._shared_lines()], ["A - One.mp3"])

    def test_cancel_after_the_library_phase_does_not_mirror_twice(self):
        actions = [self._action("A - One.mp3"), self._action("B - Two.mp3")]
        calls = {"n": 0}
        mirrored = []

        def cancel():
            calls["n"] += 1
            return calls["n"] > 2          # beide kopiert, Abbruch in der Loesch-Phase

        real = eh.sync_shared

        def counting(*args, **kwargs):
            mirrored.append(1)
            return real(*args, **kwargs)

        with mock.patch.object(eh, "sync_shared", counting):
            stats = self.ex.execute(actions, copy_to_dump=False, cancel_check=cancel)
        self.assertTrue(stats["cancelled"])
        self.assertEqual(stats["copied"], 2)
        self.assertEqual(len(mirrored), 1)
        self.assertEqual(len(self._shared_lines()), 2)

    def test_nothing_exported_nothing_mirrored(self):
        actions = [self._action("A - One.mp3")]
        with mock.patch.object(eh, "sync_shared", side_effect=AssertionError("kein Spiegeln ohne Export")):
            stats = self.ex.execute(actions, copy_to_dump=False, skip_filenames={"A - One.mp3"})
        self.assertEqual(stats["skipped"], 1)
        self.assertFalse(self.shared.exists())

    def test_mirror_failure_never_breaks_the_export(self):
        actions = [self._action("A - One.mp3")]

        def boom(*_args, on_error=None, **_kwargs):
            raise RuntimeError("Laufwerk weg")

        with mock.patch.object(eh, "sync_shared", boom):
            stats = self.ex.execute(actions, copy_to_dump=False)
        self.assertEqual((stats["copied"], stats["deleted"], stats["errors"]), (1, 1, []))
        self.assertFalse((self.src / "A - One.mp3").exists())
        hits = [m for m in self.logs if m.startswith(t("Verlauf nicht mit den anderen Rechnern geteilt: {err}").split("{")[0])]
        self.assertEqual(len(hits), 1)

    def test_reported_mirror_error_is_logged_once(self):
        actions = [self._action("A - One.mp3"), self._action("B - Two.mp3")]

        def failing(*_args, on_error=None, **_kwargs):
            on_error(OSError("Platte voll"))
            return 0

        with mock.patch.object(eh, "sync_shared", failing):
            stats = self.ex.execute(actions, copy_to_dump=False)
        self.assertEqual(stats["copied"], 2)
        hits = [m for m in self.logs if "Platte voll" in m]
        self.assertEqual(len(hits), 1)

    def test_exporter_module_still_imports_the_history_lazily(self):
        # Der Hook bleibt ein lazy Import (wie _record_export_history).
        self.assertFalse(hasattr(ex_mod, "export_history"))


if __name__ == "__main__":
    unittest.main()
