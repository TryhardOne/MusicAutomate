"""Exporter Phase 1 -> Exportliste (core/export_history, 21.11.2026).

Jeder erfolgreich in die Library kopierte Track landet direkt nach dem
os.replace in der Exportliste und in stats["exported"]; geskippte und
fehlgeschlagene Kopien nicht. Der Hook bricht den Export nie: wirft die
Exportliste, ist der Export trotzdem komplett (kopiert + Quelle geloescht),
und es gibt genau eine Log-Zeile.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musicautomate.core import export_history as eh
from musicautomate.core import exporter as ex_mod
from musicautomate.core.exporter import Exporter
from musicautomate.core.i18n import t


def _exporter(base, lib, dump, log):
    ex = Exporter.__new__(Exporter)
    ex._log = log
    ex._base_dir = base
    ex._library_dir = lib
    ex._dump_dir = dump
    ex._reduce_dump_cover = False
    ex._dump_cover_max_px = 300
    ex._run_genre_title_name_adder = lambda: None
    ex._record_artist_activity = lambda filename: None   # Instanz-Patch: Tracker bleibt aussen vor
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
        self.hist = Path(root) / "appdata" / "export_history.jsonl"
        patcher = mock.patch.object(eh, "EXPORT_HISTORY_FILE", self.hist)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.logs: list[str] = []
        self.ex = _exporter(self.src, self.lib, self.dump, self.logs.append)

    def tearDown(self):
        self._tmp.cleanup()

    def _action(self, name, genre="Techno", content=b"NEU", existing: bytes | None = None):
        src = os.path.join(self.src, name)
        with open(src, "wb") as f:
            f.write(content)
        target_dir = os.path.join(self.lib, genre)
        dst = os.path.join(target_dir, name)
        if existing is not None:
            os.makedirs(target_dir, exist_ok=True)
            with open(dst, "wb") as f:
                f.write(existing)
        return {
            "filename": name, "src": src, "dst": dst, "genre": genre,
            "target_dir": target_dir, "target_dir_exists": os.path.isdir(target_dir),
            "exists": existing is not None,
        }

    def _history_lines(self) -> list[str]:
        if not self.hist.exists():
            return []
        return self.hist.read_text(encoding="utf-8").splitlines()


class ExporterRecordsHistoryTests(_Dirs):
    def test_copied_and_overwritten_tracks_are_recorded(self):
        new = self._action("Neu - Track.mp3", genre="Techno", content=b"NEU-NEU")
        over = self._action("Alt - Track.mp3", genre="Hardcore", content=b"V2", existing=b"V1")
        stats = self.ex.execute([new, over], copy_to_dump=False)

        self.assertEqual((stats["copied"], stats["overwritten"], stats["deleted"]), (1, 1, 2))
        self.assertEqual(stats["errors"], [])
        self.assertEqual(stats["exported"], [
            {"dst": os.path.abspath(new["dst"]), "overwritten": False},
            {"dst": os.path.abspath(over["dst"]), "overwritten": True},
        ])
        entries = eh.load()
        self.assertEqual([(e.filename, e.genre, e.overwritten, e.source) for e in entries], [
            ("Neu - Track.mp3", "Techno", False, "export"),
            ("Alt - Track.mp3", "Hardcore", True, "export"),
        ])
        self.assertEqual([e.dst for e in entries], [os.path.abspath(new["dst"]), os.path.abspath(over["dst"])])
        # Der Datensatz beschreibt die frische Library-Kopie (Groesse nach dem Kopieren).
        import json
        raw = [json.loads(line) for line in self._history_lines()]
        self.assertEqual([r["size"] for r in raw], [7, 2])
        self.assertEqual([r["src"] for r in raw], [os.path.abspath(new["src"]), os.path.abspath(over["src"])])
        self.assertFalse(any("Exportliste" in m for m in self.logs))

    def test_skipped_and_failed_copies_are_not_recorded(self):
        ok = self._action("Ok.mp3")
        skipped = self._action("Skip.mp3", existing=b"BLEIBT")
        failed = self._action("Fail.mp3")
        # Zielordner laesst sich nicht anlegen (eine Datei steht im Weg).
        blocked = self._action("Blocked.mp3", genre="Blocker")
        with open(os.path.join(self.lib, "Blocker"), "wb") as f:
            f.write(b"x")

        real_copy2 = ex_mod.shutil.copy2

        def copy2(src, dst, **kw):
            if os.path.basename(src) == "Fail.mp3":
                raise OSError("Laufwerk weg")
            return real_copy2(src, dst, **kw)

        with mock.patch.object(ex_mod.shutil, "copy2", new=copy2):
            stats = self.ex.execute(
                [ok, skipped, failed, blocked], copy_to_dump=False, skip_filenames={"Skip.mp3"},
            )

        self.assertEqual((stats["copied"], stats["skipped"]), (1, 1))
        self.assertEqual(len(stats["errors"]), 2)
        self.assertEqual(stats["exported"], [{"dst": os.path.abspath(ok["dst"]), "overwritten": False}])
        self.assertEqual([e.filename for e in eh.load()], ["Ok.mp3"])

    def test_raising_record_export_leaves_the_export_complete(self):
        a = self._action("A.mp3")
        calls = []

        def boom(*args, **kwargs):
            calls.append(args)
            raise RuntimeError("Platte voll")

        with mock.patch.object(eh, "record_export", new=boom):
            stats = self.ex.execute([a], copy_to_dump=False)

        self.assertEqual(len(calls), 1)
        self.assertEqual((stats["copied"], stats["deleted"]), (1, 1))
        self.assertEqual(stats["errors"], [])
        self.assertTrue(os.path.isfile(a["dst"]))
        self.assertFalse(os.path.exists(a["src"]))
        self.assertEqual(stats["exported"], [{"dst": os.path.abspath(a["dst"]), "overwritten": False}])
        failures = [m for m in self.logs if "Exportliste" in m]
        self.assertEqual(failures, [
            t("Exportliste nicht gespeichert: {filename}: {err}").format(filename="A.mp3", err="Platte voll"),
        ])

    def test_unwritable_history_logs_one_line_per_track_and_exports(self):
        a = self._action("A.mp3")
        self.hist.mkdir(parents=True)          # Exportliste ist ein Ordner -> nicht schreibbar
        stats = self.ex.execute([a], copy_to_dump=False)
        self.assertEqual((stats["copied"], stats["deleted"]), (1, 1))
        self.assertEqual(stats["errors"], [])
        failures = [m for m in self.logs if "Exportliste" in m]
        self.assertEqual(len(failures), 1)
        self.assertTrue(failures[0].startswith(
            t("Exportliste nicht gespeichert: {filename}: {err}").format(filename="A.mp3", err="")
        ))

    def test_cancel_after_first_track_keeps_what_was_exported(self):
        a = self._action("A.mp3")
        b = self._action("B.mp3")
        checks = iter([False, True])
        stats = self.ex.execute([a, b], copy_to_dump=False, cancel_check=lambda: next(checks, True))
        self.assertTrue(stats["cancelled"])
        self.assertEqual(stats["exported"], [{"dst": os.path.abspath(a["dst"]), "overwritten": False}])
        self.assertEqual([e.filename for e in eh.load()], ["A.mp3"])

    def test_stats_keep_their_old_keys(self):
        stats = self.ex.execute([], copy_to_dump=False)
        self.assertEqual(set(stats), {
            "copied", "overwritten", "skipped", "dumped", "deleted", "cover_reduced",
            "errors", "cancelled", "exported",
        })
        self.assertEqual(stats["exported"], [])
        self.assertEqual(self._history_lines(), [])


if __name__ == "__main__":
    unittest.main()
