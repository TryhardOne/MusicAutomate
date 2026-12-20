"""Verzeichniswächter erkennt auch In-place-Tag-Writes (08.11.2026:
MusicAutomate lud Genres nicht neu, wenn sie im Hintergrund geändert wurden).

Auf Windows meldet Qt für einen beobachteten ORDNER nur Hinzufügen/Entfernen/
Umbenennen; ein mutagen-Write in die bestehende Datei ändert den Ordner nicht.
Darum werden zusätzlich die Audio-DATEIEN beobachtet (fileChanged).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_watch_file_changes.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QFileSystemWatcher
from PySide6.QtWidgets import QApplication


def _resolve():
    from musicautomate.gui.main_window import MainWindow
    return MainWindow._resolve_watch_paths


class ResolveWatchPathsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "sub").mkdir()
        for name in ("a.mp3", "b.FLAC", "c.wav", "sub/d.mp3", "e.aiff", "f.AIF", "cover.jpg", "notes.txt"):
            (self.root / name).write_bytes(b"x")

    def test_returns_dirs_and_audio_files(self):
        dirs, files = _resolve()(str(self.root))
        self.assertEqual(sorted(dirs), sorted([str(self.root), str(self.root / "sub")]))
        self.assertEqual(
            sorted(files),
            sorted(str(self.root / n) for n in ("a.mp3", "b.FLAC", "c.wav", "sub/d.mp3", "e.aiff", "f.AIF")),
        )

    def test_missing_dir_is_empty(self):
        dirs, files = _resolve()(str(self.root / "nope"))
        self.assertEqual((dirs, files), ([], []))
        self.assertEqual(_resolve()(""), ([], []))


class ApplyWatchPathsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.f1 = self.root / "a.mp3"
        self.f2 = self.root / "b.mp3"
        self.f1.write_bytes(b"x" * 64)
        self.f2.write_bytes(b"x" * 64)
        self.watcher = QFileSystemWatcher()
        self.addCleanup(self.watcher.deleteLater)
        self.stub = mock.Mock()
        self.stub._watched_music_dir = str(self.root)
        self.stub._fs_watcher = self.watcher

    def _apply(self, result, for_dir=None):
        from musicautomate.gui.main_window import MainWindow
        MainWindow._apply_watch_paths(self.stub, for_dir or str(self.root), result)

    def test_files_are_added_and_stale_removed(self):
        self._apply(([str(self.root)], [str(self.f1), str(self.f2)]))
        self.assertEqual(sorted(self.watcher.files()), sorted([str(self.f1), str(self.f2)]))
        self.assertEqual(self.watcher.directories(), [str(self.root)])
        # b.mp3 verschwindet aus dem Resolve -> aus dem Watch raus, a.mp3 bleibt.
        self._apply(([str(self.root)], [str(self.f1)]))
        self.assertEqual(self.watcher.files(), [str(self.f1)])

    def test_stale_result_for_other_dir_is_ignored(self):
        self._apply(([str(self.root)], [str(self.f1)]), for_dir=str(self.root / "x"))
        self.assertEqual(self.watcher.files(), [])
        self.assertEqual(self.watcher.directories(), [])

    def test_legacy_list_payload_means_dirs_only(self):
        # Alte Worker-Payload (nur Ordnerliste) darf nicht crashen.
        self._apply([str(self.root)])
        self.assertEqual(self.watcher.directories(), [str(self.root)])
        self.assertEqual(self.watcher.files(), [])

    def test_inplace_write_fires_file_changed(self):
        # Der eigentliche Fall: mutagen schreibt in die bestehende Datei.
        self._apply(([str(self.root)], [str(self.f1)]))
        got = []
        self.watcher.fileChanged.connect(lambda p: got.append(p))
        with open(self.f1, "r+b") as fh:
            fh.seek(0)
            fh.write(b"y" * 64)
        os.utime(self.f1, None)
        deadline = time.monotonic() + 3.0
        while not got and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertEqual(got, [str(self.f1)])


class WiringTests(unittest.TestCase):
    def test_file_changed_is_debounced_like_dir_changed(self):
        from musicautomate.gui.main_window import MainWindow
        stub = mock.Mock()
        MainWindow._on_watched_path_changed(stub, "x")
        stub._watch_debounce.start.assert_called_once_with()

    def test_init_connects_file_changed(self):
        import inspect
        from musicautomate.gui.main_window import MainWindow
        src = inspect.getsource(MainWindow.__init__)
        self.assertIn("fileChanged.connect(self._on_watched_path_changed)", src)
        self.assertIn("directoryChanged.connect(self._on_watched_path_changed)", src)


if __name__ == "__main__":
    unittest.main()
