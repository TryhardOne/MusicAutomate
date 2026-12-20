"""Test-Suite darf den echten Credential Manager nie anfassen (26.09.2026).

Schutzziel: ein Skript, das nur APPDATA auf ein Temp-Verzeichnis umbiegt
und dann ``Config()["spotify_client_secret"] = "dummy_secret"`` setzt,
darf den Credential Manager nicht erreichen. Secrets liegen
NICHT unter APPDATA, sondern im OS-Credential-Manager (keyring) — ein
ueberschriebenes Spotify-Client-Secret liesse die Playlist-Vorschau
mit ``invalid_client, Invalid client secret`` scheitern.

tests/conftest.py isoliert deshalb zweistufig: prozessweit ab Import ein
In-Memory-Backend (``keyring.set_keyring(SESSION_BACKEND)``, deckt auch
Collection/setUpClass/Teardown und direkte keyring-Aufrufe ab) plus pro Test
ein frisches Backend und ein freigegebener ``config._keyring()``. Diese Tests
sichern den Schutz ab — und fassen selbst nichts an, bevor sie ihn bestaetigt
haben (setUp). Secret-Werte tauchen nie in Assertion-Meldungen auf.

Lauf: python -m pytest tests/test_keyring_isolation.py -q
"""

import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import keyring
import keyring.core
import keyring.errors

from musicautomate.core import config as config_mod
from musicautomate.core.config import keyring_service
from tests import conftest

KEY = "spotify_client_secret"
SERVICE = keyring_service(KEY)
# Erfuellt die Format-Regel (32 Hex) — existiert nur im Memory-Backend.
SENTINEL = "0123456789abcdef0123456789abcdef"


class KeyringIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Stufe 1 (prozessweit) gilt schon VOR der Funktions-Fixture.
        if type(keyring.get_keyring()).__name__ != "MemoryKeyring":
            raise unittest.SkipTest("Keyring-Isolation aus tests/conftest.py nicht aktiv - nur via pytest ausfuehren")
        assert os.environ.get("MUSICAUTOMATE_NO_VAULT") == "1", "Kill-Switch ausserhalb der Fixture erwartet"

    def setUp(self):
        # Erst pruefen, dann anfassen: ohne conftest (z.B. `python -m
        # unittest`) muss hier Schluss sein, bevor irgendein Vault-Zugriff
        # passiert. Pro Test ein FRISCHES, leeres Backend (Stufe 2).
        backend = keyring.get_keyring()
        if type(backend).__name__ != "MemoryKeyring" or config_mod._keyring() is not keyring:
            self.fail("Keyring-Isolation aus tests/conftest.py nicht aktiv - nur via pytest ausfuehren")
        self.assertIsNot(backend, conftest.SESSION_BACKEND, "Funktions-Fixture liefert kein frisches Backend")
        self.assertFalse(backend.store, "Backend aus vorigem Test nicht leer")
        self.backend = backend

    def test_alle_keyring_einstiege_zeigen_auf_das_memory_backend(self):
        self.assertIs(keyring.core._keyring_backend, self.backend)
        self.assertIs(keyring.get_keyring(), self.backend)
        keyring.set_password("svc", "k", "v")
        self.assertEqual(self.backend.get_password("svc", "k"), "v")
        self.assertEqual(keyring.core.get_password("svc", "k"), "v")
        self.assertEqual(keyring.get_keyring().get_password("svc", "k"), "v")

    def test_appdata_der_suite_liegt_in_temp(self):
        self.assertTrue(str(config_mod.APP_DATA_DIR).startswith(conftest.TEST_APPDATA))
        self.assertTrue(str(config_mod.CONFIG_FILE).startswith(conftest.TEST_APPDATA))
        self.assertTrue(str(config_mod.LOG_FILE).startswith(conftest.TEST_APPDATA))
        self.assertTrue(str(config_mod.SPOTIFY_CACHE_FILE).startswith(conftest.TEST_APPDATA))
        self.assertEqual(os.environ.get("MUSICAUTOMATE_NO_BOOTSTRAP"), "1")

    def test_secret_write_landet_im_backend_und_nicht_in_der_datei(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = pathlib.Path(tmp) / "config.json"
            with mock.patch.object(config_mod, "CONFIG_FILE", cfg_file), \
                 mock.patch.object(config_mod.Config, "_instance", None), \
                 mock.patch.object(config_mod.Config, "_data", {}):
                cfg = config_mod.Config()
                cfg[KEY] = SENTINEL
                cfg.save()
                self.assertEqual(self.backend.get_password(SERVICE, KEY), SENTINEL)
                self.assertEqual(cfg[KEY], SENTINEL)
                on_disk = json.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertNotIn(KEY, on_disk)

    def test_delete_semantik_wie_echtes_keyring(self):
        keyring.set_password("svc", "k", "v")
        keyring.delete_password("svc", "k")
        self.assertTrue(keyring.get_password("svc", "k") is None, "Eintrag nach delete noch da")
        with self.assertRaises(keyring.errors.PasswordDeleteError):
            keyring.delete_password("svc", "k")

    def test_kill_switch_sperrt_config_zugriff(self):
        with mock.patch.dict(os.environ, {"MUSICAUTOMATE_NO_VAULT": "1"}):
            self.assertIsNone(config_mod._keyring())


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
