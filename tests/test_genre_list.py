"""Genre-Liste des Autocomplete: Config-Key "genres" (config.json).

Einmalig aus den Library-Tags befuellt (nur solange die Liste leer ist),
danach nie wieder gescannt — neue Genres, die im Genre-Modul gespeichert
werden, haengt die Page an die Liste an. Die Liste ist in der config.json frei
editierbar.

Lauf: python -m pytest tests/test_genre_list.py -q
"""

import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import mutagen.id3

try:
    from PySide6.QtWidgets import QApplication, QLineEdit
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False

from musicautomate.core import config as config_mod
from musicautomate.core import genre_list as gl
from musicautomate.core.config import Config

_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413


def _mp3(path, genre):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(_MPEG_FRAME * 2)
    tags = mutagen.id3.ID3()
    if genre is not None:
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
    tags.save(path, v2_version=3)
    return path


class _IsolatedConfig(unittest.TestCase):
    """Frische Config in einer Temp-config.json (Muster aus den Settings-Tests)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", self.cfg_file),
                  mock.patch.object(Config, "_instance", None),
                  mock.patch.object(Config, "_data", {})):
            p.start()
            self.addCleanup(p.stop)

    def _stored(self):
        return json.loads(self.cfg_file.read_text(encoding="utf-8")).get("genres")


class GenreConfigTests(_IsolatedConfig):
    def test_default_is_an_empty_list(self):
        self.assertEqual(Config()["genres"], [])
        self.assertEqual(gl.load_genres(), [])

    def test_save_and_load_roundtrip_keeps_order_and_writes_the_config(self):
        gl.save_genres(["Techno Peak", "Hard Techno", "Techno RAW"])
        self.assertEqual(gl.load_genres(), ["Techno Peak", "Hard Techno", "Techno RAW"])
        self.assertEqual(self._stored(), ["Techno Peak", "Hard Techno", "Techno RAW"])

    def test_blank_and_duplicate_entries_are_ignored_when_loading(self):
        Config()["genres"] = ["Techno RAW", "", "  Hard Techno  ", "techno raw", None]
        self.assertEqual(gl.load_genres(), ["Techno RAW", "Hard Techno"])

    def test_garbage_value_counts_as_empty(self):
        Config()["genres"] = "Techno RAW"
        self.assertEqual(gl.load_genres(), [])

    def test_add_genre_appends_only_unknown_genres(self):
        gl.save_genres(["Techno RAW"])
        self.assertTrue(gl.add_genre("Hypertechno"))
        self.assertFalse(gl.add_genre("techno raw"))   # Schreibvariante = bekannt
        self.assertFalse(gl.add_genre("  "))
        self.assertEqual(self._stored(), ["Techno RAW", "Hypertechno"])


class ScanLibraryGenresTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.lib = os.path.join(self._tmp.name, "Library")
        os.makedirs(self.lib)

    def test_most_used_genre_first_spelling_variants_merged(self):
        _mp3(os.path.join(self.lib, "Techno", "A - One.mp3"), "Techno RAW")
        _mp3(os.path.join(self.lib, "Techno", "B - Two.mp3"), "Techno Peak")
        _mp3(os.path.join(self.lib, "Techno", "C - Three.mp3"), "Techno Peak")
        _mp3(os.path.join(self.lib, "Techno", "D - Four.mp3"), "Techno Raw")
        _mp3(os.path.join(self.lib, "Techno", "G - Seven.mp3"), "Techno RAW")
        _mp3(os.path.join(self.lib, "Techno", "H - Eight.mp3"), "Techno Peak")
        _mp3(os.path.join(self.lib, "Techno", "I - Nine.mp3"), "Techno Peak")
        _mp3(os.path.join(self.lib, "Hard Techno", "E - Five.mp3"), "Hard Techno")
        _mp3(os.path.join(self.lib, "Hard Techno", "F - Six.mp3"), None)
        with open(os.path.join(self.lib, "Techno", "notes.txt"), "w") as f:
            f.write("x")
        self.assertEqual(
            gl.scan_library_genres(self.lib), ["Techno Peak", "Techno RAW", "Hard Techno"]
        )

    def test_unreachable_library_or_cancel_gives_none(self):
        _mp3(os.path.join(self.lib, "Techno", "A - One.mp3"), "Techno RAW")
        self.assertIsNone(gl.scan_library_genres(os.path.join(self.lib, "fehlt")))
        self.assertIsNone(gl.scan_library_genres("", None))
        self.assertIsNone(gl.scan_library_genres(self.lib, cancel_check=lambda: True))

    def test_unreadable_track_is_skipped_not_fatal(self):
        _mp3(os.path.join(self.lib, "Techno", "A - One.mp3"), "Techno RAW")
        _mp3(os.path.join(self.lib, "Techno", "B - Two.mp3"), "House")
        real = gl._read_genre

        def flaky(path):
            if path.endswith("A - One.mp3"):
                raise OSError("gesperrt")
            return real(path)

        with mock.patch.object(gl, "_read_genre", flaky):
            self.assertEqual(gl.scan_library_genres(self.lib), ["House"])

    def test_scan_never_writes_to_music_files(self):
        path = _mp3(os.path.join(self.lib, "Techno", "A - One.mp3"), "Techno RAW")
        before = (open(path, "rb").read(), os.stat(path).st_mtime_ns)
        gl.scan_library_genres(self.lib)
        self.assertEqual((open(path, "rb").read(), os.stat(path).st_mtime_ns), before)

    @unittest.skipUnless(os.name == "nt", "NTFS-Junction")
    def test_junctions_are_not_followed(self):
        import subprocess
        _mp3(os.path.join(self.lib, "Techno", "A - One.mp3"), "Techno RAW")
        links = (
            (os.path.join(self.lib, "Techno", "loop"), self.lib),
            (os.path.join(self.lib, "Alias"), os.path.join(self.lib, "Techno")),
        )
        for link, target in links:
            subprocess.run(["cmd", "/c", "mklink", "/J", link, target], check=True,
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.assertEqual(gl.scan_library_genres(self.lib), ["Techno RAW"])
        finally:
            for link, _target in links:
                os.rmdir(link)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenrePageGenreListTests(_IsolatedConfig):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from musicautomate.gui.pages import genre_page
        self.genre_page = genre_page

    def _make_page(self, rows=(("a.mp3", "House", "A", None), ("b.mp3", "?", "B", None))):
        page = self.genre_page.GenrePage()
        page._populate_from_payload(list(rows))
        page._threadpool = type("Pool", (), {"start": lambda self, task: None})()
        patcher = mock.patch.object(page, "_open_file")
        patcher.start()
        self.addCleanup(patcher.stop)
        page.show()
        page.activateWindow()
        self.app.processEvents()
        self.addCleanup(lambda: (page.hide(), page.deleteLater(), self.app.processEvents()))
        return page

    def _open_editor(self, page, row):
        table = page._table
        table.setCurrentCell(row, 2)
        table.editItem(table.item(row, 2))
        self.app.processEvents()
        return [e for e in table.findChildren(QLineEdit) if e.isVisible()][0]

    def _suggestions(self, editor, text):
        popup = editor.completer().popup()
        for ch in text:
            QTest.keyClicks(popup if popup.isVisible() else editor, ch)
        self.app.processEvents()
        if not popup.isVisible():
            return []
        model = popup.model()
        return [model.index(r, 0).data() for r in range(model.rowCount())]

    def test_genres_from_the_config_are_suggested(self):
        gl.save_genres(["Techno RAW", "Hypertechno", "Hard Dance / Hardcore", "unknown"])
        page = self._make_page()
        editor = self._open_editor(page, 1)
        suggestions = self._suggestions(editor, "techno")
        self.assertIn("Techno RAW", suggestions)
        self.assertIn("Hypertechno", suggestions)
        # Dieselben Regeln wie fuer Tabellen-Genres: nichts, was der Export ablehnt.
        self.assertNotIn("Hard Dance / Hardcore", suggestions)
        self.assertNotIn("Unknown", self._suggestions(editor, ""))

    def test_hard_tag_in_a_table_row_is_not_suggested(self):
        # Vorschlagsquelle sind AUCH die Genre-Tags der Tabellenzeilen: eine
        # Datei mit Tag "Hard" darf "Hard" nicht wieder ins Autocomplete bringen
        # (Review 11.10.2026); "Hard Techno" bleibt.
        gl.save_genres(["House"])
        page = self._make_page(rows=(("a.mp3", "Hard", "A", None),
                                     ("b.mp3", "Hard Techno", "B", None),
                                     ("c.mp3", "?", "C", None)))
        counts = page._genre_counts()
        self.assertNotIn("Hard", counts)
        self.assertIn("Hard Techno", counts)
        editor = self._open_editor(page, 2)
        suggestions = self._suggestions(editor, "ha")
        self.assertNotIn("Hard", suggestions)
        self.assertIn("Hard Techno", suggestions)

    def test_saved_new_genre_is_added_to_the_config(self):
        gl.save_genres(["House"])
        page = self._make_page()
        page._on_tag_written(0, True, "Hypertechno", str(page._file_paths[0]), "genre")
        self.assertEqual(self._stored(), ["House", "Hypertechno"])
        # ... und sofort in den Vorschlaegen.
        editor = self._open_editor(page, 1)
        self.assertIn("Hypertechno", self._suggestions(editor, "hyper"))
        # Bekannte Genres / fehlgeschlagene Writes aendern die Liste nicht.
        page._on_tag_written(0, True, "house", str(page._file_paths[0]), "genre")
        page._on_tag_written(0, False, "Trance", str(page._file_paths[0]), "genre")
        self.assertEqual(self._stored(), ["House", "Hypertechno"])

    def test_empty_list_triggers_exactly_one_library_scan(self):
        started = []

        class FakeWorker:
            def __init__(self, scan_fn, parent=None):
                self.scan_fn = scan_fn
                self.slots = []
                self.done = False
                started.append(self)

            def start(self):
                pass

            def isRunning(self):
                return not self.done

            @property
            def finished_result(self):
                return self

            @property
            def error(self):
                return self

            def connect(self, slot):
                self.slots.append(slot)

        page = self._make_page()
        Config()["library_dir"] = "X:\\lib"
        with mock.patch.object(self.genre_page, "DiscoveryWorker", FakeWorker):
            page._dirty = False
            page.refresh()
            page.refresh()   # laeuft schon: kein zweiter Start
            self.assertEqual(len(started), 1)
            started[0].done = True
            for slot in started[0].slots:
                try:
                    slot({"payload": ["Techno Peak", "Techno RAW"]})
                except TypeError:
                    pass  # error-Slot erwartet einen String
            self.assertEqual(self._stored(), ["Techno Peak", "Techno RAW"])
            self.assertEqual(page._genres, ["Techno Peak", "Techno RAW"])
            page.refresh()   # Liste gefuellt: nie wieder scannen
            self.assertEqual(len(started), 1)

    def test_filled_list_means_no_scan_at_all(self):
        gl.save_genres(["House"])
        page = self._make_page()
        with mock.patch.object(self.genre_page, "DiscoveryWorker") as worker_cls:
            page._dirty = False
            page.refresh()
        worker_cls.assert_not_called()
        self.assertEqual(page._genres, ["House"])

    def test_library_scan_runs_in_a_worker_thread_attribute(self):
        # stop_workers() raeumt QThread-Attribute ab — der einmalige Scan muss
        # eines sein, sonst liefe er auf einer geloeschten Page weiter.
        from PySide6.QtCore import QThread
        page = self._make_page()
        with mock.patch.object(self.genre_page, "scan_library_genres", return_value=["Techno RAW"]):
            page._dirty = False
            page.refresh()
            worker = getattr(page, "_genre_scan_worker", None)
            self.assertIsInstance(worker, QThread)
            self.assertTrue(worker.wait(5000))
        self.app.processEvents()
        self.assertEqual(page._genres, ["Techno RAW"])
        self.assertEqual(self._stored(), ["Techno RAW"])

    def test_failed_scan_stores_nothing_so_the_next_time_retries(self):
        page = self._make_page()
        with mock.patch.object(self.genre_page, "scan_library_genres", return_value=None):
            page._dirty = False
            page.refresh()
            self.assertTrue(page._genre_scan_worker.wait(5000))
        self.app.processEvents()
        self.assertEqual(Config()["genres"], [])
        self.assertEqual(page._genres, [])


class ExcludedGenreTests(_IsolatedConfig):
    """"Hard" ist kein Genre (Tag-Fragment, 11.10.2026): es wird weder aus der
    Config vorgeschlagen noch per add_genre aufgenommen noch vom Library-Scan
    geliefert — unabhaengig von der Schreibweise."""

    def test_hard_is_not_a_valid_genre(self):
        self.assertFalse(gl.is_valid_genre("Hard"))
        self.assertFalse(gl.is_valid_genre(" hard "))
        self.assertFalse(gl.is_valid_genre("HARD"))
        self.assertTrue(gl.is_valid_genre("Hard Techno"))
        self.assertTrue(gl.is_valid_genre("Hardcore"))
        self.assertFalse(gl.is_valid_genre(""))

    def test_hard_in_the_config_is_not_suggested(self):
        Config()["genres"] = ["Techno RAW", "Hard", "Hard Techno", "hard"]
        self.assertEqual(gl.load_genres(), ["Techno RAW", "Hard Techno"])

    def test_add_genre_refuses_hard_and_writes_nothing(self):
        gl.save_genres(["Techno RAW"])
        self.assertFalse(gl.add_genre("Hard"))
        self.assertFalse(gl.add_genre("hard"))
        self.assertEqual(self._stored(), ["Techno RAW"])

    def test_save_genres_drops_hard(self):
        gl.save_genres(["Techno RAW", "Hard", "Hardstyle"])
        self.assertEqual(self._stored(), ["Techno RAW", "Hardstyle"])


class ExcludedGenreScanTests(unittest.TestCase):
    def test_library_scan_drops_hard(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        lib = os.path.join(tmp.name, "Library")
        _mp3(os.path.join(lib, "Hard", "A - One.mp3"), "Hard")
        _mp3(os.path.join(lib, "Hard", "B - Two.mp3"), "Hard")
        _mp3(os.path.join(lib, "Hardstyle", "C - Three.mp3"), "Hardstyle")
        self.assertEqual(gl.scan_library_genres(lib), ["Hardstyle"])


if __name__ == "__main__":
    unittest.main()
