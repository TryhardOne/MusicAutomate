"""Einstellungen: Secret-Felder (Spotify Client Secret, Last.fm API Key,
Beatport Passwort) — Haertung 26.09.2026.

Vorher: der gespeicherte Wert wurde in das (maskierte) Feld geladen und bei
JEDEM editingFinished (Enter, Tab, Fensterwechsel) zurueckgeschrieben — auch
der Platzhalter, ungestrippt, unvalidiert; ein geleertes Feld loeschte den
Vault-Eintrag sofort und ohne Nachfrage.

Jetzt: Feld bleibt leer (Statushinweis als Platzhaltertext: gespeichert /
nicht gesetzt / Credential Manager nicht lesbar), gespeichert wird nur per
Enter oder "Übernehmen" (erst mit Eingabe aktiv) nach Validierung
(core/config.validate_credential), ein leeres Feld aendert nichts, Loeschen
nur ueber "Entfernen" mit Rueckfrage. Eine getippte, noch nicht uebernommene
Eingabe ueberlebt refresh() und wird beim Seitenwechsel gemeldet. Die
Client-ID (kein Secret, aber gleiche 32-Hex-Regel) wird ebenfalls validiert —
ohne Alarm fuer den unveraenderten Platzhalter.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_settings_secret_fields.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import tempfile
import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox
    _QT_OK = True
except Exception:
    _QT_OK = False

import keyring

from musicautomate.core import config as config_mod
from musicautomate.core import i18n
from musicautomate.core.config import Config, DEFAULTS, keyring_service
from tests import conftest

HEX = "0123456789abcdef0123456789abcdef"
KEY = "spotify_client_secret"


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class SettingsSecretFieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        if type(keyring.get_keyring()).__name__ != "MemoryKeyring" or config_mod._keyring() is not keyring:
            self.fail("Keyring-Isolation aus tests/conftest.py nicht aktiv - nur via pytest ausfuehren")
        self.backend = keyring.get_keyring()
        self.assertIsNot(self.backend, conftest.SESSION_BACKEND)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", cfg_file),
                  mock.patch.object(Config, "_instance", None),
                  mock.patch.object(Config, "_data", {}),
                  mock.patch.object(i18n, "_current_language", "de")):
            p.start()
            self.addCleanup(p.stop)
        from musicautomate.gui.pages.settings_page import SettingsPage
        self.page = SettingsPage()
        self.addCleanup(self._teardown)
        self.logged = []
        self.page.log_signal.connect(lambda mod, msg, level, track: self.logged.append((msg, level)))

    def _teardown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.processEvents()  # ausstehende singleShot(0)-Timer
        self.page.setParent(None)
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _field(self, key) -> QLineEdit:
        return self.page._inputs[key]

    def _stored(self, key=KEY):
        return self.backend.get_password(keyring_service(key), key)

    def _put(self, key=KEY, value=HEX):
        self.backend.set_password(keyring_service(key), key, value)

    def _alerts(self):
        return [msg for msg, lvl in self.logged if lvl == "alert"]

    # ---- Anzeige --------------------------------------------------------

    def test_secret_felder_leer_mit_statushinweis_und_maskiert(self):
        for key in config_mod.SECRET_KEYS:
            field = self._field(key)
            self.assertEqual(field.text(), "", key)
            self.assertIn("nicht gesetzt", field.placeholderText(), key)
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password, key)
            self.assertFalse(self.page._secret_remove_buttons[key].isEnabled(), key)
            self.assertFalse(self.page._secret_apply_buttons[key].isEnabled(), key)

    def test_vorhandenes_secret_wird_nie_ins_feld_geladen(self):
        self._put()
        self.page.refresh()
        field = self._field(KEY)
        self.assertEqual(field.text(), "")
        self.assertIn("gespeichert", field.placeholderText())
        self.assertTrue(self.page._secret_remove_buttons[KEY].isEnabled())

    def test_unlesbarer_vault_zeigt_status_unbekannt(self):
        self.backend.get_password = mock.Mock(side_effect=RuntimeError("no logon session"))
        with self.assertLogs("musicautomate", level="WARNING"):
            self.page.refresh()
        field = self._field(KEY)
        self.assertIn("nicht lesbar", field.placeholderText())
        self.assertTrue(self.page._secret_remove_buttons[KEY].isEnabled(), "Entfernen bleibt moeglich")

    def test_uebernehmen_button_nur_mit_eingabe(self):
        field = self._field(KEY)
        btn = self.page._secret_apply_buttons[KEY]
        field.setText("x")
        self.assertTrue(btn.isEnabled())
        field.setText("   ")
        self.assertFalse(btn.isEnabled())

    # ---- Speichern ------------------------------------------------------

    def test_enter_speichert_gueltigen_wert_und_leert_feld(self):
        field = self._field(KEY)
        field.setText("  " + HEX + " ")
        field.returnPressed.emit()
        self.assertEqual(self._stored(), HEX)
        self.assertEqual(field.text(), "")
        self.assertIn("gespeichert", field.placeholderText())
        self.assertTrue(any("gespeichert" in msg for msg, _lvl in self.logged))

    def test_uebernehmen_button_speichert_beatport_wie_getippt(self):
        self._field("beatport_password").setText(" geheim! ")
        self.page._secret_apply_buttons["beatport_password"].click()
        self.assertEqual(self._stored("beatport_password"), " geheim! ")

    def test_ungueltiger_wert_wird_abgelehnt_und_gemeldet(self):
        field = self._field(KEY)
        field.setText("dummy_secret")
        field.returnPressed.emit()
        self.assertIsNone(self._stored())
        self.assertEqual(field.text(), "dummy_secret", "Eingabe bleibt zum Korrigieren stehen")
        self.assertTrue(self._alerts(), "Ablehnung muss als Alert im Log erscheinen")
        self.assertNotIn("dummy_secret", self._alerts()[0])

    def test_fokuswechsel_speichert_nicht(self):
        field = self._field(KEY)
        field.setText(HEX)
        field.editingFinished.emit()
        self.assertIsNone(self._stored())
        self.assertEqual(field.text(), HEX)

    def test_leeres_feld_loescht_nicht(self):
        self._put()
        self.page.refresh()
        field = self._field(KEY)
        field.setText("   ")
        field.returnPressed.emit()
        self.page._secret_apply_buttons[KEY].click()
        self.assertEqual(self._stored(), HEX)

    def test_save_field_leitet_secrets_um(self):
        # Der generische Auto-Save-Pfad darf ein Secret nie roh schreiben: mit
        # einem Freitext-Key wuerde er '   ' -> '' -> loeschen.
        self._put("beatport_password", "x")
        self._field("beatport_password").setText("   ")
        self.page._save_field("beatport_password")
        self.assertEqual(self._stored("beatport_password"), "x")
        self._field(KEY).setText(HEX)
        self.page._save_field(KEY)
        self.assertEqual(self._stored(), HEX)
        self.assertEqual(self._field(KEY).text(), "", "delegierter Pfad leert das Feld")

    def test_getippte_eingabe_ueberlebt_refresh(self):
        self._put()
        field = self._field(KEY)
        field.setText("tipp")
        self.page.refresh()
        self.assertEqual(field.text(), "tipp")
        self.assertIn("gespeichert", field.placeholderText())
        self.assertIsNone(self._stored("beatport_password"))

    def test_on_leave_meldet_nicht_uebernommene_eingabe(self):
        self.page.on_leave()
        self.assertEqual(self._alerts(), [])
        self._field("beatport_password").setText("tipp")
        self.page.on_leave()
        self.assertEqual(len(self._alerts()), 1)
        self.assertIn("beatport_password", self._alerts()[0])
        self.assertIn("nicht übernommen", self._alerts()[0])
        self.assertNotIn("tipp", self._alerts()[0])

    # ---- Entfernen ------------------------------------------------------

    def test_entfernen_nur_mit_bestaetigung(self):
        self._put()
        self.page.refresh()
        btn = self.page._secret_remove_buttons[KEY]
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            btn.click()
        self.assertEqual(self._stored(), HEX)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as q:
            btn.click()
        self.assertTrue(q.called)
        self.assertIn("Credential Manager", q.call_args.args[2])
        self.assertIsNone(self._stored())
        self.assertIn("nicht gesetzt", self._field(KEY).placeholderText())
        self.assertFalse(btn.isEnabled())

    def test_entfernen_dialog_ohne_vault_nennt_config_json(self):
        from musicautomate.gui.pages import settings_page as sp_mod
        with mock.patch.object(config_mod, "_keyring", return_value=None), \
             mock.patch.object(Config, "_data", {KEY: HEX}):
            self.page.refresh()
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as q:
                self.page._secret_remove_buttons[KEY].click()
        self.assertTrue(q.called)
        self.assertIn("config.json", q.call_args.args[2])
        self.assertNotIn("Credential Manager", q.call_args.args[2])
        self.assertIs(sp_mod.vault_active, config_mod.vault_active)

    # ---- Client-ID ------------------------------------------------------

    def test_client_id_wird_validiert(self):
        field = self._field("spotify_client_id")
        field.setText("abc")
        field.editingFinished.emit()
        self.assertEqual(Config()["spotify_client_id"], DEFAULTS["spotify_client_id"])
        self.assertTrue(self._alerts())
        field.setText(" " + HEX.upper() + " ")
        field.editingFinished.emit()
        self.assertEqual(Config()["spotify_client_id"], HEX)
        self.assertEqual(field.text(), HEX, "normalisierter Wert wird angezeigt")

    def test_client_id_platzhalter_unveraendert_ohne_alarm(self):
        field = self._field("spotify_client_id")
        self.assertEqual(field.text(), DEFAULTS["spotify_client_id"])
        field.editingFinished.emit()  # Fokus rein und raus ohne Aenderung
        self.assertEqual(self._alerts(), [])
        self.assertEqual(Config()["spotify_client_id"], DEFAULTS["spotify_client_id"])

    # ---- Nachtrag 26.09. -----------------------------------------------

    def test_client_id_nur_leerzeichen_wird_leer_gespeichert(self):
        field = self._field("spotify_client_id")
        field.setText("   ")
        field.editingFinished.emit()
        self.assertEqual(Config()["spotify_client_id"], "")
        self.assertEqual(field.text(), "")
        self.assertEqual(self._alerts(), [])

    def test_header_nennt_klartext_ohne_vault(self):
        from PySide6.QtWidgets import QLabel
        from musicautomate.gui.pages.settings_page import SettingsPage
        own = " ".join(lbl.text() for lbl in self.page.findChildren(QLabel))
        self.assertIn("Credential Manager", own)
        self.assertNotIn("Klartext", own)
        with mock.patch.object(config_mod, "_keyring", return_value=None):
            page = SettingsPage()
        try:
            texts = " ".join(lbl.text() for lbl in page.findChildren(QLabel))
            self.assertIn("Klartext", texts)
        finally:
            from PySide6.QtCore import QCoreApplication, QEvent
            page.setParent(None)
            page.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_pending_secret_keys_und_restore(self):
        self.assertEqual(self.page.pending_secret_keys(), [])
        self._field(KEY).setText("tipp")
        self._field("beatport_password").setText("   ")
        self.assertEqual(self.page.pending_secret_keys(), [KEY])
        texts = self.page.pending_secret_texts()
        self.assertEqual(texts, {KEY: "tipp"})
        self._field(KEY).clear()
        self.page.restore_pending_secret_texts(texts)
        self.assertEqual(self._field(KEY).text(), "tipp")
        self.assertTrue(self.page._secret_apply_buttons[KEY].isEnabled())

    def test_save_secret_field_liefert_erfolg(self):
        self.assertFalse(self.page._save_secret_field(KEY), "leer -> nichts gespeichert")
        self._field(KEY).setText("dummy_secret")
        self.assertFalse(self.page._save_secret_field(KEY))
        self._field(KEY).setText(HEX)
        self.assertTrue(self.page._save_secret_field(KEY))


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
