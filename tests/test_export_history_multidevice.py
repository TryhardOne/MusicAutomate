"""Export history across computers (Windows check 28.11.2026).

1. A sync client uploads nothing below a HIDDEN folder: <music_dir>/.musicautomate
   must never be hidden, and an already hidden one is made visible again (artist tracker and
   export history mirror). Before the fix nothing of such a computer reached the others.
2. An export made on another computer whose file is not in THIS library is not reported as
   "moved, renamed or deleted" (the two libraries are physically different).
"""
import ctypes
import json
import os
import stat
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from musicautomate.core import export_history as eh


NOW = datetime(2026, 11, 28, 12, 0, 0)
FILE_ATTRIBUTE_HIDDEN = 0x02
FILE_ATTRIBUTE_DIRECTORY = 0x10


def _hidden(path) -> bool:
    return bool(os.stat(path).st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.hist = self.root / "appdata" / "export_history.jsonl"
        self.lib = self.root / "Library"
        self.lib.mkdir()
        self.shared_root = self.root / "newTracks" / ".musicautomate"
        self.shared = self.shared_root / "export_history"
        patcher = mock.patch.dict(os.environ, {"COMPUTERNAME": "STUDIOPC"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def _track(self, genre, name):
        p = self.lib / genre / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"AUDIO")
        return str(p)

    def _record(self, dst, when=NOW):
        self.assertTrue(eh.record_export(dst, filename=os.path.basename(dst), genre="Techno",
                                         src=None, overwritten=False, path=self.hist, when=when))

    def _peer(self, host, records):
        self.shared.mkdir(parents=True, exist_ok=True)
        with open(self.shared / f"{host}.jsonl", "a", encoding="utf-8", newline="\n") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    @staticmethod
    def _raw(dst, ts, host, genre="Techno"):
        return {"v": 1, "ts": ts, "host": host, "filename": dst.replace("/", "\\").split("\\")[-1],
                "src": None, "dst": dst, "genre": genre, "ext": ".mp3", "overwritten": False,
                "size": None, "mtime_ns": None, "source": "export"}


# ----------------------------------------------------------------------
# Case 1: a sync client uploads nothing below a HIDDEN folder
# (observed: artist_activity/<COMPUTER>.json of a computer with a sync client never
# reached the cloud, export_history/<COMPUTER>.jsonl neither) -> never hide.
# ----------------------------------------------------------------------

@unittest.skipUnless(os.name == "nt", "Windows file attributes")
class SharedRootStaysVisibleTests(_Tmp):
    def test_mirror_does_not_hide_the_shared_root(self):
        self._record(self._track("Techno", "a.mp3"))
        self.assertEqual(eh.sync_shared(self.hist, self.shared), 1)
        self.assertFalse(_hidden(self.shared_root),
                         ".musicautomate hidden -> the sync client never uploads the mirror")

    def test_mirror_unhides_an_already_hidden_shared_root(self):
        # The observed state: folder hidden by the artist tracker,
        # mirror already complete -> sync_shared has nothing to append.
        self._record(self._track("Techno", "a.mp3"))
        self.assertEqual(eh.sync_shared(self.hist, self.shared), 1)
        ctypes.windll.kernel32.SetFileAttributesW(
            str(self.shared_root), FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_DIRECTORY)
        self.assertTrue(_hidden(self.shared_root))
        self.assertEqual(eh.sync_shared(self.hist, self.shared), 0)
        self.assertFalse(_hidden(self.shared_root))

    def test_artist_tracker_does_not_hide_the_shared_root(self):
        from musicautomate.core import artist_activity as aa
        activity = self.shared_root / "artist_activity"
        with mock.patch.dict(os.environ, {aa.ACTIVITY_DIR_ENV: str(activity)}), \
                mock.patch.object(aa.ArtistActivityTracker, "_instance", None):
            tracker = aa.ArtistActivityTracker()
            self.assertTrue(tracker.shared)
            self.assertFalse(_hidden(self.shared_root))

    def test_artist_tracker_unhides_an_already_hidden_shared_root(self):
        from musicautomate.core import artist_activity as aa
        activity = self.shared_root / "artist_activity"
        activity.mkdir(parents=True)
        ctypes.windll.kernel32.SetFileAttributesW(
            str(self.shared_root), FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_DIRECTORY)
        with mock.patch.dict(os.environ, {aa.ACTIVITY_DIR_ENV: str(activity)}), \
                mock.patch.object(aa.ArtistActivityTracker, "_instance", None):
            aa.ArtistActivityTracker()
            self.assertFalse(_hidden(self.shared_root))


# ----------------------------------------------------------------------
# Case 2: another computer's export that is not in THIS library is shown
# as "liegt nicht mehr dort (verschoben, umbenannt oder geloescht)".
# e.g. a library kept as a one-way cloud backup never receives the exports of
# another computer; on a computer with its own library nearly all exports of
# the other computer were dimmed.
# ----------------------------------------------------------------------

class ForeignRowsCoreTests(_Tmp):
    def test_rows_know_whether_they_come_from_another_computer(self):
        self._record(self._track("Techno", "own.mp3"))
        self._peer("STUDIOLAPTOP", [self._raw("C:\\Users\\Studio\\Music\\Library\\Techno\\laptop.mp3",
                                               "2026-11-28T13:00:00", "STUDIOLAPTOP")])
        rows = {r.filename: r for r in eh.history_rows(str(self.lib), path=self.hist, shared_dir=self.shared)}
        self.assertIs(getattr(rows["own.mp3"], "foreign", None), False)
        self.assertIs(getattr(rows["laptop.mp3"], "foreign", None), True)
        # the check itself stays: not in this library
        self.assertIs(rows["laptop.mp3"].exists, False)


class ForeignRowsViewTests(_Tmp):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _view(self):
        from musicautomate.gui.widgets.export_history_view import ExportHistoryView
        view = ExportHistoryView()
        self.addCleanup(view.deleteLater)
        rows = eh.history_rows(str(self.lib), path=self.hist, shared_dir=self.shared)
        view.set_rows(rows)
        return view, rows

    def test_peer_export_missing_here_is_not_reported_as_moved(self):
        self._record(self._track("Techno", "own.mp3"))
        self._peer("STUDIOLAPTOP", [self._raw("C:\\Users\\Studio\\Music\\Library\\Techno\\laptop.mp3",
                                               "2026-11-28T13:00:00", "STUDIOLAPTOP")])
        view, rows = self._view()
        self.assertEqual(view.info_text(), "2 Exporte")
        table = view.table
        laptop_row = next(r for r in range(table.rowCount()) if table.item(r, view.COL_FILE).text() == "laptop.mp3")
        tip = table.item(laptop_row, view.COL_FILE).toolTip()
        self.assertNotIn("verschoben", tip)
        self.assertIn("STUDIOLAPTOP", tip)

    def test_own_export_missing_is_still_reported(self):
        self._record(str(self.lib / "Techno" / "gone.mp3"))
        (self.lib / "Techno").mkdir(exist_ok=True)
        view, _rows = self._view()
        self.assertEqual(view.info_text(), "1 Export · 1 Datei liegt nicht mehr dort")

