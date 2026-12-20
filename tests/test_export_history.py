"""Exportliste (core/export_history, 21.11.2026): MusicAutomates eigene Liste,
welcher Track wann wohin exportiert wurde — vorher stand das nur als Zeile im
App-Log. Append-only JSONL in APP_DATA_DIR, einmalige Uebernahme aus dem Log,
Lesen mit "juengster Datensatz je Ziel gewinnt" und dem 180-Tage-Fenster fuer
Auto-Cue.

Alles in Temp-Verzeichnissen; die Exportliste wird pro Test ueber path= (bzw.
den gepatchten Modul-Konstanten-Pfad) umgeleitet.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from musicautomate.core import export_history as eh
from musicautomate.core.i18n import t


NOW = datetime(2026, 11, 21, 12, 0, 0)


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.hist = self.root / "appdata" / "export_history.jsonl"
        self.lib = self.root / "Library"
        self.lib.mkdir()
        # Gemeldete Fehlende sind prozessweit — pro Test frisch.
        patcher = mock.patch.object(eh, "_REPORTED_MISSING", set())
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def _track(self, genre: str, name: str, content: bytes = b"AUDIO") -> str:
        folder = self.lib / genre
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / name
        p.write_bytes(content)
        return str(p)

    def _record(self, dst, when=None, overwritten=False, genre="Techno", src=None):
        return eh.record_export(
            dst, filename=os.path.basename(dst), genre=genre, src=src,
            overwritten=overwritten, path=self.hist, when=when,
        )

    def _lines(self) -> list[str]:
        return self.hist.read_text(encoding="utf-8").splitlines()


# ----------------------------------------------------------------------
# Schreiben / Lesen
# ----------------------------------------------------------------------

class RecordAndLoadTests(_Tmp):
    def test_round_trip_record_load(self):
        dst = self._track("Techno", "A - B.mp3", b"12345")
        src = str(self.root / "newTracks" / "A - B.mp3")
        self.assertTrue(eh.record_export(
            dst, filename="A - B.mp3", genre="Techno", src=src,
            overwritten=False, path=self.hist,
        ))
        entries = eh.load(self.hist)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e.filename, "A - B.mp3")
        self.assertEqual(e.dst, os.path.abspath(dst))
        self.assertEqual(e.genre, "Techno")
        self.assertEqual(e.ext, ".mp3")
        self.assertFalse(e.overwritten)
        self.assertEqual(e.source, "export")
        self.assertIsNotNone(e.when)
        # Rohdatensatz: alle Felder des Formats, Groesse/mtime vom Ziel.
        raw = json.loads(self._lines()[0])
        self.assertEqual(raw["v"], 1)
        self.assertEqual(raw["host"], eh.current_host())
        self.assertEqual(raw["src"], os.path.abspath(src))
        self.assertEqual(raw["size"], 5)
        self.assertEqual(raw["mtime_ns"], os.stat(dst).st_mtime_ns)
        self.assertEqual(datetime.fromisoformat(raw["ts"]).microsecond, 0)

    def test_overwritten_flag_and_missing_dst_stat(self):
        # Ziel nicht (mehr) da: size/mtime_ns null, Datensatz trotzdem.
        dst = str(self.lib / "Techno" / "weg.flac")
        self.assertTrue(self._record(dst, overwritten=True))
        raw = json.loads(self._lines()[0])
        self.assertIsNone(raw["size"])
        self.assertIsNone(raw["mtime_ns"])
        self.assertIsNone(raw["src"])
        e = eh.load(self.hist)[0]
        self.assertTrue(e.overwritten)
        self.assertEqual(e.ext, ".flac")

    def test_utf8_names_round_trip(self):
        name = "Ängste & Gejagt!.mp3"
        dst = self._track("Hard Techno", name)
        self._record(dst, genre="Hard Techno")
        # Lesbar in der Datei (kein \\u00c4-Escape) und unveraendert zurueck.
        self.assertIn("Ängste & Gejagt!.mp3", self.hist.read_bytes().decode("utf-8"))
        e = eh.load(self.hist)[0]
        self.assertEqual(e.filename, name)
        self.assertEqual(os.path.basename(e.dst), name)
        self.assertEqual(e.genre, "Hard Techno")

    def test_lone_surrogate_name_never_raises_and_round_trips(self):
        name = "Bad \udc81 Name.mp3"
        dst = str(self.lib / "Techno" / name)
        self.assertTrue(self._record(dst))
        self.assertEqual(eh.load(self.hist)[0].filename, name)

    def test_module_constant_is_patchable(self):
        dst = self._track("Techno", "x.mp3")
        with mock.patch.object(eh, "EXPORT_HISTORY_FILE", self.hist):
            eh.record_export(dst, filename="x.mp3", genre="Techno", src=None, overwritten=False)
            self.assertEqual(len(eh.load()), 1)
        self.assertTrue(self.hist.is_file())

    def test_newest_wins_per_normcase_dst(self):
        dst = self._track("Techno", "Track.mp3")
        t0 = NOW - timedelta(days=3)
        self._record(dst, when=t0, overwritten=False)
        self._record(dst, when=t0 + timedelta(hours=1), overwritten=True)
        # Spaeter angehaengt, aber aelter (wie eine Log-Uebernahme): gewinnt nicht.
        self._record(dst, when=t0 - timedelta(days=1), overwritten=False)
        if os.name == "nt":
            # Windows: andere Schreibweise = dieselbe Datei.
            self._record(dst.upper(), when=t0 + timedelta(minutes=30))
        latest = eh.latest_by_dst(eh.load(self.hist))
        self.assertEqual(list(latest), [eh.dst_key(dst)])
        winner = latest[eh.dst_key(dst)]
        self.assertTrue(winner.overwritten)
        self.assertEqual(winner.ts, (t0 + timedelta(hours=1)).isoformat(timespec="seconds"))

    def test_same_timestamp_later_line_wins(self):
        dst = self._track("Techno", "Same.mp3")
        self._record(dst, when=NOW, overwritten=False)
        self._record(dst, when=NOW, overwritten=True)
        self.assertTrue(eh.latest_by_dst(eh.load(self.hist))[eh.dst_key(dst)].overwritten)

    def test_corrupt_lines_are_skipped(self):
        a = self._track("Techno", "a.mp3")
        b = self._track("Techno", "b.mp3")
        self._record(a)
        with open(self.hist, "ab") as f:
            f.write(b"das ist kein json\n")
            f.write(b"[1, 2, 3]\n")
            f.write(b"\xff\xfe kaputt\n")
            f.write(b'{"v": 1, "ts": "2026-11-20T10:00:00"}\n')      # ohne dst
            f.write(b'{"v": 1, "ts": "2026-11-20T10:00:00", "dst": "C:/x/ab')  # abgebrochen
        # Der naechste Datensatz beginnt auf einer eigenen Zeile.
        self._record(b)
        names = [e.filename for e in eh.load(self.hist)]
        self.assertEqual(names, ["a.mp3", "b.mp3"])

    def test_unwritable_file_never_raises(self):
        dst = self._track("Techno", "a.mp3")
        as_dir = self.root / "ist_ein_ordner.jsonl"
        as_dir.mkdir()
        errors = []
        self.assertFalse(eh.record_export(
            dst, filename="a.mp3", genre="Techno", src=None, overwritten=False,
            path=as_dir, on_error=errors.append,
        ))
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], OSError)
        # Ohne on_error: auch nichts.
        self.assertFalse(eh.record_export(
            dst, filename="a.mp3", genre="Techno", src=None, overwritten=False, path=as_dir,
        ))
        # Elternpfad ist eine Datei -> mkdir scheitert, wirft aber nicht.
        blocker = self.root / "blocker"
        blocker.write_text("x")
        self.assertFalse(eh.record_export(
            dst, filename="a.mp3", genre="Techno", src=None, overwritten=False,
            path=blocker / "export_history.jsonl",
        ))
        # Ein on_error, das selbst wirft, bricht auch nichts.
        self.assertFalse(eh.record_export(
            dst, filename="a.mp3", genre="Techno", src=None, overwritten=False,
            path=as_dir, on_error=lambda exc: 1 / 0,
        ))

    def test_load_missing_or_unreadable_file_is_empty(self):
        self.assertEqual(eh.load(self.root / "gibt_es_nicht.jsonl"), [])
        as_dir = self.root / "ordner.jsonl"
        as_dir.mkdir()
        self.assertEqual(eh.load(as_dir), [])

    def test_dateiliste_entry_matches_contract(self):
        dst = self._track("Techno", "c.mp3")
        self._record(dst, when=NOW, overwritten=True)
        entry = eh.load(self.hist)[0].dateiliste_entry()
        self.assertEqual(entry, {
            "path": os.path.abspath(dst),
            "exported_at": "2026-11-21T12:00:00",
            "overwritten": True,
            "source": "musicautomate",
        })

    def test_entry_is_frozen(self):
        dst = self._track("Techno", "d.mp3")
        self._record(dst)
        e = eh.load(self.hist)[0]
        with self.assertRaises(Exception):
            e.dst = "x"   # type: ignore[misc]


# ----------------------------------------------------------------------
# Einmalige Uebernahme aus dem App-Log
# ----------------------------------------------------------------------

def _log_line(ts: str, message: str, module: str = "Export") -> str:
    return f"{ts} [musicautomate] [{module}] {message}"


class BackfillTests(_Tmp):
    def setUp(self):
        super().setUp()
        self.log_file = self.root / "musicautomate.log"

    def _write_log(self, lines, encoding="utf-8"):
        self.log_file.write_bytes(("\n".join(lines) + "\n").encode(encoding))

    def test_backfill_all_verbs_existing_only_and_idempotent(self):
        kopiert = self._track("Techno", "A - Kopiert.mp3")
        ueber = self._track("Hardcore", "B - Ueber.mp3")
        umlaut = self._track("Hard Techno", "C - Überschrieben.mp3")
        copied = self._track("Trance", "D - Copied.flac")
        overwritten = self._track("Dance", "E - Overwritten.wav")
        self._write_log([
            "2026-11-01 09:00:00 [musicautomate] [App] Start",
            _log_line("2026-11-01 10:00:00", "Kopiert: A - Kopiert.mp3 -> Techno/"),
            _log_line("2026-11-01 10:00:01", "Ueberschrieben: B - Ueber.mp3 -> Hardcore/"),
            _log_line("2026-11-01 10:00:02", "Überschrieben: C - Überschrieben.mp3 -> Hard Techno/"),
            _log_line("2026-11-01 10:00:03", "Copied: D - Copied.flac -> Trance/"),
            _log_line("2026-11-01 10:00:04", "Overwritten: E - Overwritten.wav -> Dance/"),
            # Nicht mehr da (verschoben/umbenannt): nicht uebernehmen.
            _log_line("2026-11-01 10:00:05", "Kopiert: F - Weg.mp3 -> Techno/"),
            # Keine Export-Zeilen.
            _log_line("2026-11-01 10:00:06", "Scan: 9 Dateien, 0 Fehler"),
            _log_line("2026-11-01 10:00:07", "  ✔️  MP3-Titel geändert: A - Kopiert.mp3"),
            _log_line("2026-11-01 10:00:08", "Kopiert: A - Kopiert.mp3 -> Techno/", module="Genre"),
            _log_line("2026-11-01 10:00:09", "Export fertig: 2 neu, 3 überschrieben, 0 geskippt"),
            "Kopiert: A - Kopiert.mp3 -> Techno/",
            _log_line("2026-11-01 10:00:10", "Skip: X.mp3 (bleibt in Quelle, Library unverändert)"),
            # Pfad-Tricks: nie ausserhalb einer Genre-Ebene der Library.
            _log_line("2026-11-01 10:00:11", "Kopiert: evil.mp3 -> ../"),
            _log_line("2026-11-01 10:00:12", "Kopiert: ..\\evil.mp3 -> Techno/"),
            "kaputte zeile \x00\x01",
        ])
        logged = []
        n = eh.backfill_from_log(self.log_file, str(self.lib), self.hist, log=logged.append)
        self.assertEqual(n, 5)
        self.assertEqual(logged, [t("Exportliste aus dem Log übernommen: {n} Tracks.").format(n=5)])

        header = json.loads(self._lines()[0])
        self.assertEqual(header["v"], 1)
        self.assertEqual(header["n"], 5)
        self.assertEqual(header["found"], 6)   # 5 vorhandene + 1 fehlende
        self.assertIsNotNone(datetime.fromisoformat(header["backfilled"]))
        self.assertTrue(eh.is_backfilled(self.hist))

        by_dst = {e.dst: e for e in eh.load(self.hist)}
        self.assertEqual(set(by_dst), {os.path.abspath(p) for p in (kopiert, ueber, umlaut, copied, overwritten)})
        self.assertFalse(by_dst[os.path.abspath(kopiert)].overwritten)
        self.assertTrue(by_dst[os.path.abspath(ueber)].overwritten)
        self.assertTrue(by_dst[os.path.abspath(umlaut)].overwritten)
        self.assertFalse(by_dst[os.path.abspath(copied)].overwritten)
        self.assertTrue(by_dst[os.path.abspath(overwritten)].overwritten)
        e = by_dst[os.path.abspath(umlaut)]
        self.assertEqual((e.ts, e.genre, e.ext, e.source), ("2026-11-01T10:00:02", "Hard Techno", ".mp3", "log_backfill"))
        raw = json.loads(self._lines()[1])
        self.assertEqual((raw["src"], raw["size"], raw["mtime_ns"]), (None, None, None))

        # Zweiter Aufruf: nichts mehr, Datei unveraendert, keine Meldung.
        before = self.hist.read_bytes()
        self.assertEqual(eh.backfill_from_log(self.log_file, str(self.lib), self.hist, log=logged.append), 0)
        self.assertEqual(self.hist.read_bytes(), before)
        self.assertEqual(len(logged), 1)

    def test_newest_log_line_per_destination_wins(self):
        dst = self._track("Techno", "Twice.mp3")
        self._write_log([
            _log_line("2026-04-07 10:00:00", "Kopiert: Twice.mp3 -> Techno/"),
            _log_line("2026-04-08 11:00:00", "Ueberschrieben: Twice.mp3 -> Techno/"),
        ])
        self.assertEqual(eh.backfill_from_log(self.log_file, str(self.lib), self.hist), 1)
        (e,) = eh.load(self.hist)
        self.assertEqual(e.dst, os.path.abspath(dst))
        self.assertEqual(e.ts, "2026-04-08T11:00:00")
        self.assertTrue(e.overwritten)

    def test_cp1252_log_line_and_trailing_spaces(self):
        self._track("Techno", "Ölig - Groß.mp3")
        self.log_file.write_bytes(
            _log_line("2026-10-01 08:00:00", "Kopiert: Ölig - Groß.mp3 -> Techno/").encode("cp1252")
            + b"   \r\n"
        )
        self.assertEqual(eh.backfill_from_log(self.log_file, str(self.lib), self.hist), 1)
        self.assertEqual(eh.load(self.hist)[0].filename, "Ölig - Groß.mp3")

    def test_destinations_already_in_history_are_not_duplicated(self):
        dst = self._track("Techno", "Live.mp3")
        self._record(dst, when=NOW)          # Export mit dem neuen Hook, vor der Uebernahme
        self._write_log([_log_line("2026-11-21 12:00:01", "Kopiert: Live.mp3 -> Techno/")])
        self.assertEqual(eh.backfill_from_log(self.log_file, str(self.lib), self.hist), 0)
        entries = eh.load(self.hist)
        self.assertEqual([e.source for e in entries], ["export"])
        self.assertTrue(eh.is_backfilled(self.hist))

    def test_missing_log_counts_as_empty_and_is_done(self):
        logged = []
        self.assertEqual(eh.backfill_from_log(self.root / "kein.log", str(self.lib), self.hist, log=logged.append), 0)
        self.assertTrue(eh.is_backfilled(self.hist))
        self.assertEqual(json.loads(self._lines()[0])["n"], 0)
        self.assertEqual(logged, [t("Exportliste aus dem Log übernommen: {n} Tracks.").format(n=0)])

    def test_missing_library_dir_keeps_backfill_open(self):
        self._write_log([_log_line("2026-11-01 10:00:00", "Kopiert: A.mp3 -> Techno/")])
        self.assertEqual(eh.backfill_from_log(self.log_file, str(self.root / "fehlt"), self.hist), 0)
        self.assertEqual(eh.backfill_from_log(self.log_file, "", self.hist), 0)
        self.assertFalse(self.hist.exists())

    def test_unreadable_history_or_log_never_raises_and_stays_open(self):
        self._track("Techno", "A.mp3")
        self._write_log([_log_line("2026-11-01 10:00:00", "Kopiert: A.mp3 -> Techno/")])
        as_dir = self.root / "hist_ordner.jsonl"
        as_dir.mkdir()
        self.assertEqual(eh.backfill_from_log(self.log_file, str(self.lib), as_dir), 0)
        # Log unlesbar (Ordner statt Datei): keine Kopfzeile, spaeter erneut.
        log_dir = self.root / "log_ordner.log"
        log_dir.mkdir()
        self.assertEqual(eh.backfill_from_log(log_dir, str(self.lib), self.hist), 0)
        self.assertFalse(eh.is_backfilled(self.hist))
        self.assertEqual(eh.backfill_from_log(self.log_file, str(self.lib), self.hist), 1)

    def test_parse_export_log_reconstructs_paths(self):
        raw = "\n".join([
            _log_line("2026-11-01 10:00:00", "Kopiert: A - B (Remix).mp3 -> Hard Techno/"),
            _log_line("2026-11-01 10:00:01", "Copied: C.mp3 -> Techno /"),
        ]).encode("utf-8")
        found = eh.parse_export_log(raw, str(self.lib))
        self.assertEqual(
            sorted(v["dst"] for v in found.values()),
            sorted([
                os.path.abspath(os.path.join(str(self.lib), "Hard Techno", "A - B (Remix).mp3")),
                os.path.abspath(os.path.join(str(self.lib), "Techno", "C.mp3")),
            ]),
        )


# ----------------------------------------------------------------------
# pending_entries: 180-Tage-Fenster, MP3 vs. Rest, fehlende Dateien
# ----------------------------------------------------------------------

class PendingEntriesTests(_Tmp):
    def _pending(self, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("path", self.hist)
        kw.setdefault("backfill", False)
        return eh.pending_entries(str(self.lib), **kw)

    def test_window_of_180_days(self):
        recent = self._track("Techno", "recent.mp3")
        edge = self._track("Techno", "edge.mp3")
        old = self._track("Techno", "old.mp3")
        self._record(recent, when=NOW - timedelta(days=10))
        self._record(edge, when=NOW - timedelta(days=179, hours=23))
        self._record(old, when=NOW - timedelta(days=181))
        mp3, other = self._pending()
        self.assertEqual([e.filename for e in mp3], ["edge.mp3", "recent.mp3"])   # aelteste zuerst
        self.assertEqual(other, [])
        mp3, _ = self._pending(days=200)
        self.assertEqual(len(mp3), 3)

    def test_newest_record_decides_the_window(self):
        a = self._track("Techno", "a.mp3")
        b = self._track("Techno", "b.mp3")
        # a: alt exportiert, kuerzlich ueberschrieben -> drin.
        self._record(a, when=NOW - timedelta(days=300))
        self._record(a, when=NOW - timedelta(days=5), overwritten=True)
        # b: nur alt -> draussen, auch wenn ein noch aelterer Datensatz spaeter steht.
        self._record(b, when=NOW - timedelta(days=200))
        self._record(b, when=NOW - timedelta(days=400))
        mp3, _ = self._pending()
        self.assertEqual([(e.filename, e.overwritten) for e in mp3], [("a.mp3", True)])

    def test_splits_mp3_from_aiff_flac_wav(self):
        names = ["a.mp3", "b.aiff", "c.flac", "d.wav", "e.MP3", "f.aif"]
        for i, name in enumerate(names):
            self._record(self._track("Techno", name), when=NOW - timedelta(days=1, minutes=-i))
        mp3, other = self._pending()
        self.assertEqual([e.filename for e in mp3], ["a.mp3", "e.MP3"])
        self.assertEqual([e.filename for e in other], ["b.aiff", "c.flac", "d.wav", "f.aif"])
        self.assertTrue(all(e.ext == ".mp3" for e in mp3))

    def test_missing_file_is_reported_once_then_ignored(self):
        here = self._track("Techno", "here.mp3")
        gone = self._track("Techno", "gone.mp3")
        self._record(here, when=NOW - timedelta(days=1))
        self._record(gone, when=NOW - timedelta(days=1))
        os.remove(gone)
        reported = []
        mp3, _ = self._pending(on_missing=reported.append)
        self.assertEqual([e.filename for e in mp3], ["here.mp3"])
        self.assertEqual([e.filename for e in reported], ["gone.mp3"])
        mp3, _ = self._pending(on_missing=reported.append)
        self.assertEqual([e.filename for e in mp3], ["here.mp3"])
        self.assertEqual(len(reported), 1)

    def test_runs_the_backfill_once_on_first_use(self):
        self._track("Techno", "from_log.mp3")
        log_file = self.root / "musicautomate.log"
        log_file.write_text(
            _log_line("2026-11-20 10:00:00", "Kopiert: from_log.mp3 -> Techno/") + "\n",
            encoding="utf-8",
        )
        logged = []
        mp3, _ = self._pending(backfill=True, log_file=log_file, log=logged.append)
        self.assertEqual([(e.filename, e.source) for e in mp3], [("from_log.mp3", "log_backfill")])
        self.assertEqual(len(logged), 1)
        mp3, _ = self._pending(backfill=True, log_file=log_file, log=logged.append)
        self.assertEqual(len(mp3), 1)
        self.assertEqual(len(logged), 1)
        self.assertEqual(sum(1 for e in eh.load(self.hist)), 1)

    def test_backfill_false_leaves_the_log_alone(self):
        self._track("Techno", "from_log.mp3")
        log_file = self.root / "musicautomate.log"
        log_file.write_text(
            _log_line("2026-11-20 10:00:00", "Kopiert: from_log.mp3 -> Techno/") + "\n",
            encoding="utf-8",
        )
        mp3, other = self._pending(backfill=False, log_file=log_file)
        self.assertEqual((mp3, other), ([], []))
        self.assertFalse(self.hist.exists())

    def test_empty_history(self):
        self.assertEqual(self._pending(), ([], []))


class ImportLightTests(unittest.TestCase):
    def test_import_pulls_no_qt_and_no_third_party(self):
        # Frischer Interpreter: export_history (ueber core.config) darf weder
        # PySide6 noch ein site-packages-Paket ziehen.
        code = (
            "import sys, sysconfig\n"
            "before = set(sys.modules)\n"
            "import musicautomate.core.export_history\n"
            "site = sysconfig.get_paths()['purelib'].lower()\n"
            "bad = sorted(n for n in set(sys.modules) - before\n"
            "             if (getattr(sys.modules[n], '__file__', None) or '').lower().startswith(site)\n"
            "             or n.split('.')[0] in ('PySide6', 'shiboken6'))\n"
            "print(','.join(bad))\n"
        )
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ)
        with tempfile.TemporaryDirectory() as appdata:
            env["APPDATA"] = appdata
            proc = subprocess.run(
                [sys.executable, "-c", code], cwd=str(root), env=env,
                capture_output=True, text=True, timeout=60,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
