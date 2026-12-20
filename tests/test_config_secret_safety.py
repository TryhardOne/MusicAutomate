"""Config: Secret-Migration darf nie Werte verlieren, save() muss atomar sein.

Audit 2026-08-30:
- config.py:416: _get_secret loeschte das Klartext-Secret auch
  dann aus der config.json, wenn kr.set_password fehlschlug (Exception
  verschluckt) — auf Rechnern ohne nutzbares Keyring-Backend war das
  Secret nach dem ersten Zugriff unwiederbringlich weg.
- config.py:343: save() schrieb direkt mit open("w") — ein
  Abbruch zwischen Truncate und Flush (z.B. terminate() beim
  Fenster-Schliessen) hinterliess eine leere/halbe config.json.
"""

import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.core.config import Config


class _FailingKeyring:
    def get_password(self, service, key):
        return None

    def set_password(self, service, key, value):
        raise RuntimeError("kein Keyring-Backend")


class _DictKeyring:
    def __init__(self):
        self.store = {}

    def get_password(self, service, key):
        return self.store.get(key)

    def set_password(self, service, key, value):
        self.store[key] = value


def _cfg(tmp, data):
    cfg = object.__new__(Config)
    cfg._data = dict(data)
    return cfg


class TestSecretMigration(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        self._patch = mock.patch.object(config_mod, "CONFIG_FILE", self.cfg_file)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_fehlgeschlagener_vault_write_behaelt_klartext(self):
        cfg = _cfg(self._tmp.name, {"beatport_password": "geheim123"})
        with mock.patch.object(config_mod, "_keyring", return_value=_FailingKeyring()):
            val = cfg._get_secret("beatport_password", None)
        self.assertEqual(val, "geheim123")
        # Klartext MUSS erhalten bleiben — sonst ist das Secret weg.
        self.assertEqual(cfg._data.get("beatport_password"), "geheim123")

    def test_erfolgreicher_vault_write_migriert(self):
        kr = _DictKeyring()
        cfg = _cfg(self._tmp.name, {"beatport_password": "geheim123"})
        with mock.patch.object(config_mod, "_keyring", return_value=kr):
            val = cfg._get_secret("beatport_password", None)
        self.assertEqual(val, "geheim123")
        self.assertEqual(kr.store.get("beatport_password"), "geheim123")
        self.assertNotIn("beatport_password", cfg._data)


class TestAtomicSave(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        self.cfg_file.write_text('{"music_dir": "N:/Music"}', encoding="utf-8")
        self._patch = mock.patch.object(config_mod, "CONFIG_FILE", self.cfg_file)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_abbruch_beim_schreiben_zerstoert_die_datei_nicht(self):
        cfg = _cfg(self._tmp.name, {"music_dir": "N:/Music", "neu": "x"})
        with mock.patch.object(config_mod, "_keyring", return_value=None), \
             mock.patch.object(config_mod.json, "dumps", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                cfg.save()
        # Alte Datei muss unversehrt sein (kein Truncate-Verlust).
        data = json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(data, {"music_dir": "N:/Music"})

    def test_save_schreibt_neuen_inhalt(self):
        cfg = _cfg(self._tmp.name, {"music_dir": "N:/Music", "neu": "x"})
        with mock.patch.object(config_mod, "_keyring", return_value=None):
            cfg.save()
        data = json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(data["neu"], "x")
        # Kein Temp-Muell im Verzeichnis zurueckgelassen.
        leftovers = [f for f in os.listdir(self._tmp.name) if f != "config.json"]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
