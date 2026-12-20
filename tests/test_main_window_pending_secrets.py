"""MainWindow: getippte, nicht uebernommene Secrets in den Einstellungen
(Review 26.09.2026).

Vorher: closeEvent und der Sprachwechsel riefen on_leave() (Hinweis "Enter
oder Übernehmen") und zerstoerten die Seite direkt danach — die Eingabe war
weg, der Hinweis zeigte auf ein Feld, das nicht mehr existierte.

Jetzt: closeEvent fragt (Speichern / Verwerfen / Abbrechen), der Sprachwechsel
nimmt die Eingabe in die neu gebaute Seite mit.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_main_window_pending_secrets.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
    _QT_OK = True
except Exception:
    _QT_OK = False

import keyring

from musicautomate.core import config as config_mod
from musicautomate.core import i18n
from musicautomate.core.config import Config, keyring_service
from tests import conftest

HEX = "0123456789abcdef0123456789abcdef"
KEY = "spotify_client_secret"
SETTINGS_INDEX = 8  # _PAGE_SPECS: Einstellungen (seit dem Auto-Cue-Modul; davor 7)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class PendingSecretsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        if type(keyring.get_keyring()).__name__ != "MemoryKeyring" or config_mod._keyring() is not keyring:
            self.fail("Keyring-Isolation aus tests/conftest.py nicht aktiv - nur via pytest ausfuehren")
        self.backend = keyring.get_keyring()
        self.assertIsNot(self.backend, conftest.SESSION_BACKEND)
        self.assertTrue(str(config_mod.APP_DATA_DIR).startswith(conftest.TEST_APPDATA))
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", cfg_file),
                  mock.patch.object(Config, "_instance", None),
                  mock.patch.object(Config, "_data", {}),
                  mock.patch.object(i18n, "_current_language", "de")):
            p.start()
            self.addCleanup(p.stop)
        cfg = Config()
        for key in ("music_dir", "library_dir", "dump_dir"):
            path = pathlib.Path(self._tmp.name) / key
            path.mkdir(exist_ok=True)
            cfg[key] = str(path)
        cfg.save()
        self.addCleanup(self.app.setStyleSheet, "")
        from musicautomate.gui.main_window import MainWindow
        self.w = MainWindow()
        self.addCleanup(self._dispose)
        self.w._switch_page(SETTINGS_INDEX)
        self.page = self.w._pages[SETTINGS_INDEX]

    def _dispose(self):
        w = self.w
        try:
            for page in list(w._pages.values()):
                if hasattr(page, "stop_workers"):
                    page.stop_workers()
            try:
                i18n.signals.language_changed.disconnect(w._on_language_changed)
            except (RuntimeError, TypeError):
                pass
        finally:
            QCoreApplication.processEvents()  # ausstehende singleShot(0)-Timer
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
                w.close()
            w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _stored(self):
        return self.backend.get_password(keyring_service(KEY), KEY)

    def test_close_ohne_offene_eingabe_fragt_nicht(self):
        with mock.patch.object(QMessageBox, "question") as q:
            event = QCloseEvent()
            self.w.closeEvent(event)
        self.assertFalse(q.called)
        self.assertTrue(event.isAccepted())

    def test_close_abbrechen_haelt_fenster_offen(self):
        self.page._inputs[KEY].setText(HEX)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as q:
            event = QCloseEvent()
            self.w.closeEvent(event)
        self.assertTrue(q.called)
        self.assertFalse(event.isAccepted())
        self.assertIsNone(self._stored())
        self.assertEqual(self.page._inputs[KEY].text(), HEX)

    def test_close_speichern_uebernimmt(self):
        self.page._inputs[KEY].setText(HEX)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
            event = QCloseEvent()
            self.w.closeEvent(event)
        self.assertEqual(self._stored(), HEX)
        self.assertTrue(event.isAccepted())

    def test_close_speichern_scheitert_haelt_fenster_offen(self):
        self.page._inputs[KEY].setText("dummy_secret")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Save):
            event = QCloseEvent()
            self.w.closeEvent(event)
        self.assertIsNone(self._stored())
        self.assertFalse(event.isAccepted(), "ungueltige Eingabe: offen lassen, Meldung steht im Log")

    def test_close_verwerfen(self):
        self.page._inputs[KEY].setText(HEX)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Discard):
            event = QCloseEvent()
            self.w.closeEvent(event)
        self.assertIsNone(self._stored())
        self.assertTrue(event.isAccepted())

    # -- Einzelinstanz (15.11.2026): ein schliessendes Fenster meldet sich ab,
    # damit ein zweiter Start es nicht mehr nach vorn holt, sondern wartet und
    # dann selbst startet. Bleibt das Fenster offen, bleibt es auffindbar.
    def test_close_meldet_fenster_bei_einzelinstanz_ab(self):
        """Abmelden kommt VOR dem Stoppen der Worker: das dauert bei sichtbarem
        Fenster Sekunden, und ein in dieser Zeit noch auffindbares Fenster
        wuerde einen zweiten Start schlucken (er holte es nach vorn und
        beendete sich — gleich darauf ist das Fenster weg)."""
        from musicautomate import single_instance
        from musicautomate.gui import main_window as main_window_mod
        order = []
        with mock.patch.object(single_instance, "unmark_main_window",
                               side_effect=lambda: order.append("abmelden")) as unmark, \
                mock.patch.object(main_window_mod, "set_active_player",
                                  side_effect=lambda *a: order.append("abbau")):
            event = QCloseEvent()
            self.w.closeEvent(event)
        self.assertTrue(event.isAccepted())
        unmark.assert_called_once_with()
        self.assertEqual(order[:2], ["abmelden", "abbau"])

    def test_close_abbrechen_laesst_fenster_auffindbar(self):
        from musicautomate import single_instance
        self.page._inputs[KEY].setText(HEX)
        with mock.patch.object(single_instance, "unmark_main_window") as unmark, \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            event = QCloseEvent()
            self.w.closeEvent(event)
        self.assertFalse(event.isAccepted())
        unmark.assert_not_called()

    def test_sprachwechsel_nimmt_eingabe_mit(self):
        self.page._inputs[KEY].setText("tipp")
        i18n.set_language("en")
        try:
            QTest.qWait(50)
            new_page = self.w._pages[SETTINGS_INDEX]
            self.assertIsNot(new_page, self.page)
            self.assertEqual(new_page._inputs[KEY].text(), "tipp")
            self.assertTrue(new_page._secret_apply_buttons[KEY].isEnabled())
        finally:
            i18n.set_language("de")
            QTest.qWait(50)


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
