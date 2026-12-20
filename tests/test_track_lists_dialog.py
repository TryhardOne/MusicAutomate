"""Fund-Liste einsehbar + pflegbar, Listen-Auswahl statt Skip-Button (11.10.2026).

Anlass: Ein Track wurde vom Finder falsch als Upgrade erkannt. Zum
Reproduzieren musste er erneut durchlaufen — wurde aber mit "Übersprungen
(bereits als Fund gemeldet)" ausgelassen. Die Fund-Liste (found_track_ids.txt)
war nirgends in der GUI sichtbar; nur die Skip-Liste (no_replacement_track_ids.txt)
hatte einen Dialog. Jetzt:

- core/skip_list.py kennt beide Listen generisch (load_list_ids / rewrite_list_ids
  mit demselben Lock + atomarem Rewrite), plus load_found_ids / rewrite_found_ids.
- SkipListDialog(list_key=...) zeigt wahlweise Skip- oder Fund-Liste; "Entfernen"
  schreibt in die jeweils richtige Datei.
- FinderPage: statt "Skip-Liste anzeigen" ein Menue-Button, der beide Listen
  zur Auswahl anbietet; der Zaehler zeigt beide Groessen.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_track_lists_dialog.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import skip_list as sl_mod

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


class TestFoundListCentral(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.found = pathlib.Path(tmp.name) / "found_track_ids.txt"
        self.skip = pathlib.Path(tmp.name) / "no_replacement_track_ids.txt"
        p1 = mock.patch.object(sl_mod, "FOUND_IDS_FILE", self.found)
        p2 = mock.patch.object(sl_mod, "NO_REPLACEMENT_FILE", self.skip)
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def test_list_keys_enthalten_skip_und_found(self):
        self.assertEqual(tuple(sl_mod.LIST_KEYS), ("skip", "found"))

    def test_load_found_ids_ordnung_und_dedupe(self):
        self.found.write_text("B\nA\n\nB\nC\n", encoding="utf-8")
        self.assertEqual(sl_mod.load_found_ids(), ["B", "A", "C"])
        self.assertEqual(sl_mod.load_list_ids("found"), ["B", "A", "C"])
        self.assertEqual(sl_mod.load_found_id_set(), {"A", "B", "C"})

    def test_load_found_ids_ohne_datei(self):
        self.assertEqual(sl_mod.load_found_ids(), [])

    def test_rewrite_found_ids_schreibt_nur_fund_liste(self):
        self.skip.write_text("S1\n", encoding="utf-8")
        self.found.write_text("F1\nF2\n", encoding="utf-8")
        sl_mod.rewrite_found_ids(["F2"])
        self.assertEqual(self.found.read_text(encoding="utf-8"), "F2\n")
        self.assertEqual(self.skip.read_text(encoding="utf-8"), "S1\n")

    def test_rewrite_list_ids_skip_und_found_getrennt(self):
        sl_mod.rewrite_list_ids("skip", ["S"])
        sl_mod.rewrite_list_ids("found", ["F"])
        self.assertEqual(sl_mod.load_skip_ids(), ["S"])
        self.assertEqual(sl_mod.load_found_ids(), ["F"])

    def test_unbekannter_key_wirft(self):
        with self.assertRaises(KeyError):
            sl_mod.load_list_ids("nope")

    def test_rewrite_found_ist_atomar(self):
        self.found.write_text("ALT\n", encoding="utf-8")
        with mock.patch.object(sl_mod.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                sl_mod.rewrite_found_ids(["NEU"])
        self.assertEqual(self.found.read_text(encoding="utf-8"), "ALT\n")
        self.assertFalse(self.found.with_name(self.found.name + ".tmp").exists())

    def test_found_zugriffe_nutzen_dasselbe_lock(self):
        acquired = []
        real = sl_mod._LOCK

        class _Spy:
            def __enter__(self):
                acquired.append(True)
                return real.__enter__()

            def __exit__(self, *a):
                return real.__exit__(*a)

        with mock.patch.object(sl_mod, "_LOCK", _Spy()):
            sl_mod.append_found_id("A" * 22)
            sl_mod.rewrite_found_ids(["B" * 22])
            sl_mod.load_found_ids()
        self.assertEqual(len(acquired), 3)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TestDialogListKey(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self, sld, key, ids):
        loader = {"skip": "load_skip_ids", "found": "load_found_ids"}[key]
        with mock.patch.object(sld, loader, return_value=ids):
            return sld.SkipListDialog(list_key=key)

    def test_default_ist_skip_liste(self):
        import musicautomate.gui.widgets.skip_list_dialog as sld
        with mock.patch.object(sld, "load_skip_ids", return_value=[]) as load:
            dlg = sld.SkipListDialog()
        load.assert_called_once()
        self.assertEqual(dlg.list_key, "skip")
        dlg.deleteLater(); self.app.processEvents()

    def test_found_dialog_laedt_fund_liste_und_hat_eigenen_titel(self):
        import musicautomate.gui.widgets.skip_list_dialog as sld
        with mock.patch.object(sld, "load_skip_ids") as load_skip, \
             mock.patch.object(sld, "load_found_ids", return_value=[]) as load_found:
            dlg = sld.SkipListDialog(list_key="found")
        load_found.assert_called_once()
        load_skip.assert_not_called()
        self.assertEqual(dlg.list_key, "found")
        self.assertNotEqual(dlg.windowTitle(), sld.list_title("skip"))
        self.assertEqual(dlg.windowTitle(), sld.list_title("found"))
        dlg.deleteLater(); self.app.processEvents()

    def test_found_dialog_entfernt_aus_fund_liste(self):
        import musicautomate.gui.widgets.skip_list_dialog as sld
        dlg = self._dialog(sld, "found", [])
        dlg._on_resolved(dlg._gen, [
            {"id": "F1", "title": "Eins", "artist": "A"},
            {"id": "F2", "title": "Zwei", "artist": "B"},
        ])
        dlg._table.selectRow(1)
        written_found, written_skip = [], []
        with mock.patch.object(sld, "load_found_ids", return_value=["F1", "F2"]), \
             mock.patch.object(sld, "rewrite_found_ids", side_effect=written_found.append), \
             mock.patch.object(sld, "rewrite_skip_ids", side_effect=written_skip.append), \
             mock.patch.object(sld, "_ResolveRunnable"), \
             mock.patch.object(type(dlg._pool), "start", lambda *_a, **_kw: None):
            dlg._remove_selected()
        self.assertEqual(written_found, [["F1"]])
        self.assertEqual(written_skip, [])
        self.assertTrue(dlg.was_modified())
        dlg.deleteLater(); self.app.processEvents()

    def test_unbekannter_key_wird_abgelehnt(self):
        import musicautomate.gui.widgets.skip_list_dialog as sld
        with self.assertRaises(KeyError):
            sld.SkipListDialog(list_key="nope")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TestFinderPageListMenu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.finder_page import FinderPage
        self.page = FinderPage()

    def tearDown(self):
        self.page.deleteLater()
        self.app.processEvents()

    def test_menue_bietet_beide_listen_an(self):
        actions = self.page._list_menu.actions()
        keys = [a.data() for a in actions]
        self.assertEqual(keys, ["skip", "found"])

    def test_kein_alter_skip_button_mehr(self):
        from PySide6.QtWidgets import QPushButton
        from musicautomate.core.i18n import t
        texts = [b.text() for b in self.page.findChildren(QPushButton)]
        self.assertNotIn(t("Skip-Liste anzeigen"), texts)
        self.assertIn(self.page._list_btn, self.page.findChildren(QPushButton))
        self.assertIs(self.page._list_btn.menu(), self.page._list_menu)

    def test_menue_aktion_oeffnet_dialog_der_passenden_liste(self):
        import musicautomate.gui.pages.finder_page as fp
        opened = []

        class _FakeDialog:
            def __init__(self, parent=None, list_key="skip"):
                opened.append(list_key)

            def exec(self):
                return 0

        with mock.patch.object(fp, "SkipListDialog", _FakeDialog), \
             mock.patch.object(self.page, "_update_skip_count") as upd:
            for action in self.page._list_menu.actions():
                action.trigger()
        self.assertEqual(opened, ["skip", "found"])
        self.assertEqual(upd.call_count, 2)

    def test_zaehler_zeigt_beide_listen(self):
        import musicautomate.gui.pages.finder_page as fp
        with mock.patch.object(fp.skip_list, "load_skip_ids", return_value=["a", "b", "c"]), \
             mock.patch.object(fp.skip_list, "load_found_ids", return_value=["x"]):
            self.page._update_skip_count()
        text = self.page._skip_label.text()
        self.assertIn("3", text)
        self.assertIn("1", text)


if __name__ == "__main__":
    unittest.main()
