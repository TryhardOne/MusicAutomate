"""Vault-Schutz in core/config.py (26.09.2026): der Credential Manager wird
nur aus dem echten Roaming-AppData heraus angefasst — und nur zusammen mit
der echten config.json.

Hintergrund: Secrets (SECRET_KEYS) liegen im OS-Credential-Manager, nicht
unter APPDATA. Schutzziel: ein Skript, das nur APPDATA auf ein
Temp-Verzeichnis umbiegt, darf ueber Config() den Credential Manager nicht
erreichen. Darum prueft config._vault_allowed(), ob APP_DATA_DIR im echten Roaming-AppData
liegt (Windows-Shell-API, unabhaengig von %APPDATA%) UND CONFIG_FILE dort
liegt (das Sandbox-Muster der Tests patcht nur CONFIG_FILE) — sonst Klartext-
Fallback in die (umgebogene) config.json. Kill-Switch: MUSICAUTOMATE_NO_VAULT=1.

Die conftest-Fixture ersetzt _vault_allowed fuer jeden Test durch eine
Variante, die nur den Kill-Switch prueft; die ORIGINAL-Funktion wird hier
beim Modul-Import (vor jeder Fixture) festgehalten und direkt getestet.

Lauf: python -m pytest tests/test_config_vault_guard.py -q
"""

import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import keyring

from musicautomate.core import config as config_mod
from musicautomate.core.config import SecretError, keyring_service
from tests import conftest

_ORIG_VAULT_ALLOWED = config_mod._vault_allowed  # vor jeder Fixture festgehalten

KEY = "spotify_client_secret"
HEX = "0123456789abcdef0123456789abcdef"


def _norm(p) -> str:
    return os.path.normcase(os.path.realpath(str(p)))


class _Guarded(unittest.TestCase):
    def setUp(self):
        # Erst pruefen, dann anfassen: ohne die conftest-Isolation (z.B.
        # `python -m unittest`) darf kein Test den echten Vault erreichen.
        if type(keyring.get_keyring()).__name__ != "MemoryKeyring":
            self.fail("Keyring-Isolation aus tests/conftest.py nicht aktiv - nur via pytest ausfuehren")
        self.backend = keyring.get_keyring()
        self.assertIsNot(self.backend, conftest.SESSION_BACKEND)
        self.assertFalse(self.backend.store)

    @staticmethod
    def _with_real(real):
        return mock.patch.object(config_mod, "_real_roaming_appdata", return_value=real)

    @staticmethod
    def _real_config_file():
        # CONFIG_FILE "passend" zu APP_DATA_DIR (wie in Produktion).
        return mock.patch.object(config_mod, "CONFIG_FILE", config_mod.APP_DATA_DIR / "config.json")


class RealRoamingAppdataTests(_Guarded):
    @unittest.skipUnless(os.name == "nt" and conftest.REAL_APPDATA, "Windows-Shell-API")
    def test_shell_pfad_entspricht_dem_echten_appdata(self):
        real = config_mod._shell_roaming_appdata()
        self.assertIsNotNone(real)
        self.assertEqual(_norm(real), _norm(conftest.REAL_APPDATA))
        # Die Suite selbst laeuft mit umgebogenem APPDATA — die Original-
        # Pruefung muss das als "fremd" erkennen.
        with self._real_config_file():
            self.assertFalse(_ORIG_VAULT_ALLOWED())


class VaultAllowedTests(_Guarded):
    def test_erlaubt_wenn_app_data_dir_und_config_im_echten_roaming_liegen(self):
        with self._with_real(config_mod.APP_DATA_DIR.parent), self._real_config_file():
            self.assertTrue(_ORIG_VAULT_ALLOWED())

    def test_verboten_bei_umgebogenem_appdata(self):
        with tempfile.TemporaryDirectory() as tmp, self._with_real(pathlib.Path(tmp)), self._real_config_file():
            self.assertFalse(_ORIG_VAULT_ALLOWED())

    def test_verboten_wenn_nur_config_file_umgebogen_ist(self):
        # Das Sandbox-Muster der Tests (patch CONFIG_FILE) ausserhalb von
        # pytest kopiert: APP_DATA_DIR echt, config.json in Temp.
        with tempfile.TemporaryDirectory() as tmp, self._with_real(config_mod.APP_DATA_DIR.parent), \
             mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(tmp) / "config.json"):
            self.assertFalse(_ORIG_VAULT_ALLOWED())

    def test_erlaubt_wenn_echter_pfad_nicht_feststellbar(self):
        with self._with_real(None), self._real_config_file():
            self.assertTrue(_ORIG_VAULT_ALLOWED())

    def test_kill_switch_umgebungsvariable(self):
        with self._with_real(config_mod.APP_DATA_DIR.parent), self._real_config_file():
            with mock.patch.dict(os.environ, {"MUSICAUTOMATE_NO_VAULT": "1"}):
                self.assertFalse(_ORIG_VAULT_ALLOWED())
            with mock.patch.dict(os.environ, {"MUSICAUTOMATE_NO_VAULT": "0"}):
                self.assertTrue(_ORIG_VAULT_ALLOWED())


class KeyringAccessorTests(_Guarded):
    def test_ohne_vault_freigabe_kein_keyring(self):
        with mock.patch.object(config_mod, "_vault_allowed", return_value=False):
            self.assertIsNone(config_mod._keyring())

    def test_mit_freigabe_das_keyring_modul(self):
        with mock.patch.object(config_mod, "_vault_allowed", return_value=True):
            self.assertIs(config_mod._keyring(), keyring)

    def test_gesperrter_vault_ohne_kill_switch_wird_einmal_geloggt(self):
        with mock.patch.object(config_mod, "_vault_allowed", return_value=False), \
             mock.patch.object(config_mod, "_VAULT_DISABLED_LOGGED", False):
            with self.assertLogs("musicautomate", level="WARNING") as cm:
                self.assertIsNone(config_mod._keyring())
                self.assertIsNone(config_mod._keyring())
            self.assertEqual(len(cm.output), 1)
            self.assertIn("Klartext", cm.output[0])

    def test_kill_switch_loggt_nicht(self):
        with mock.patch.dict(os.environ, {"MUSICAUTOMATE_NO_VAULT": "1"}), \
             mock.patch.object(config_mod, "_VAULT_DISABLED_LOGGED", False):
            with self.assertNoLogs("musicautomate", level="WARNING"):
                self.assertIsNone(config_mod._keyring())

    def test_nur_appdata_umgebogen_szenario_schreibt_nicht_in_den_vault(self):
        """Ein Skript biegt nur APPDATA um, dann Config()[secret] = ....
        Erwartet: der Platzhalter scheitert schon an der Validierung; ein
        gueltiger Wert landet im Klartext der Sandbox-config.json, NICHTS im Vault."""
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as roaming:
            # Schutzfall: APPDATA VOR dem Import umgebogen, d.h.
            # APP_DATA_DIR und CONFIG_FILE liegen konsistent in Temp — nur der
            # Vergleich mit dem echten Roaming-Ordner kann den Vault sperren.
            app_dir = pathlib.Path(tmp) / "MusicAutomate"
            app_dir.mkdir()
            cfg_file = app_dir / "config.json"
            with mock.patch.object(config_mod, "_vault_allowed", _ORIG_VAULT_ALLOWED), \
                 mock.patch.object(config_mod, "APP_DATA_DIR", app_dir), \
                 mock.patch.object(config_mod, "_real_roaming_appdata", return_value=pathlib.Path(roaming)), \
                 mock.patch.object(config_mod, "CONFIG_FILE", cfg_file), \
                 mock.patch.object(config_mod, "_VAULT_DISABLED_LOGGED", True), \
                 mock.patch.object(config_mod.Config, "_instance", None), \
                 mock.patch.object(config_mod.Config, "_data", {}):
                cfg = config_mod.Config()
                with self.assertRaises(SecretError):
                    cfg[KEY] = "dummy_secret"
                cfg[KEY] = HEX
                cfg.save()
                self.assertEqual(cfg[KEY], HEX)
                on_disk = json.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(on_disk.get(KEY), HEX)
            self.assertTrue(self.backend.get_password(keyring_service(KEY), KEY) is None,
                            "Secret ist trotz umgebogenem APPDATA im (Test-)Vault gelandet")
            self.assertEqual(self.backend.store, {})


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
