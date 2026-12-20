"""Secret-Handling in core/config.py — Haertung 26.09.2026:

- Pro Secret ein eigener Vault-Service ('MusicAutomate/<key>', keyring_service):
  im alten Layout teilten sich alle drei Keys den Plain-Target 'MusicAutomate';
  jeder Write verschob das Secret eines ANDEREN Keys in einen Compound-Eintrag
  und liess stale Kopien zurueck (so konnte ein Secret verloren gehen).
  Alte Eintraege werden beim Laden einmalig migriert (_migrate_vault_layout).
- _set_secret validiert (strip/klein nur bei Hex-Feldern, Format, Platzhalter,
  Steuerzeichen), liest zurueck, verwirft einen Klartext-Fallback ERST nach
  bestaetigtem Write, stellt bei Fehlern den vorherigen Eintrag wieder her,
  raeumt die Windows-Compound-Kopie des alten Werts ab und wirft SecretError.
- _migrate_secrets: Vault gewinnt ueber Klartext aus config.json — ausser der
  Vault-Wert ist Platzhalter/Schrott; Vault nicht lesbar -> Klartext bleibt.
- Lesefehler werden einmal geloggt (nur mit Handler als 'geloggt' gemerkt);
  secret_state()/has_secret() sagen der GUI set/unset/unreadable.

Lauf: python -m pytest tests/test_config_secret_hardening.py -q
"""

import json
import logging
import pathlib
import tempfile
import unittest
from unittest import mock

import keyring
import keyring.backend
import keyring.core
import keyring.errors

from musicautomate.core import config as config_mod
from musicautomate.core.config import (
    Config, DEFAULTS, KEYRING_SERVICE, SecretError, keyring_service, validate_credential,
)
from tests import conftest

HEX = "0123456789abcdef0123456789abcdef"
HEX2 = "fedcba9876543210fedcba9876543210"
KEY = "spotify_client_secret"


class ValidateCredentialTests(unittest.TestCase):
    def test_strip_und_kleinschreibung_bei_hex_feldern(self):
        self.assertEqual(validate_credential(KEY, "  " + HEX.upper() + "\n"), HEX)
        self.assertEqual(validate_credential("spotify_client_id", HEX), HEX)
        self.assertEqual(validate_credential("spotify_client_id", " " + HEX2), HEX2)

    def test_formatfehler_hex_felder(self):
        for bad in ("abc", HEX + "x", HEX[:-1], "YOUR_SPOTIFY_CLIENT_SECRET" + HEX, "dummy_secret"):
            with self.assertRaises(SecretError, msg=bad):
                validate_credential(KEY, bad)
        with self.assertRaises(SecretError):
            validate_credential("spotify_client_id", "YOUR_SPOTIFY_CLIENT_ID")

    def test_platzhalter_wird_mit_eigener_meldung_abgelehnt(self):
        for key in ("spotify_client_secret", "spotify_client_id"):
            with self.assertRaises(SecretError, msg=key) as cm:
                validate_credential(key, DEFAULTS[key])
            self.assertEqual(cm.exception.message, "Platzhalter ist kein gültiger Wert")
            self.assertEqual(cm.exception.detail, "")

    def test_beatport_passwort_bleibt_wie_getippt_aber_ohne_steuerzeichen(self):
        self.assertEqual(validate_credential("beatport_password", "  pa ss wort! "), "  pa ss wort! ")
        for bad in ("pass\nwort", "pass\twort", "pa\x00ss"):
            with self.assertRaises(SecretError, msg=repr(bad)):
                validate_credential("beatport_password", bad)

    def test_leer_und_none_ergeben_leer(self):
        self.assertEqual(validate_credential(KEY, ""), "")
        self.assertEqual(validate_credential(KEY, "   "), "")
        self.assertEqual(validate_credential(KEY, None), "")
        self.assertEqual(validate_credential("beatport_password", None), "")
        self.assertEqual(validate_credential("beatport_password", "   "), "")

    def test_secret_error_traegt_meldung_ohne_wert(self):
        with self.assertRaises(SecretError) as cm:
            validate_credential(KEY, "abc")
        self.assertEqual(cm.exception.message, "32 Hex-Zeichen (0-9, a-f) erwartet")
        self.assertNotIn("abc", str(cm.exception))


class _Guarded(unittest.TestCase):
    def setUp(self):
        if type(keyring.get_keyring()).__name__ != "MemoryKeyring" or config_mod._keyring() is not keyring:
            self.fail("Keyring-Isolation aus tests/conftest.py nicht aktiv - nur via pytest ausfuehren")
        self.backend = keyring.get_keyring()
        self.assertIsNot(self.backend, conftest.SESSION_BACKEND)
        self.assertFalse(self.backend.store)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", self.cfg_file),
                  mock.patch.object(Config, "_instance", None),
                  mock.patch.object(Config, "_data", {})):
            p.start()
            self.addCleanup(p.stop)

    def _cfg(self, data=None):
        cfg = object.__new__(Config)
        cfg._data = dict(data or {})
        return cfg

    def _new(self, key=KEY):
        return self.backend.get_password(keyring_service(key), key)

    def _legacy(self, key=KEY):
        return self.backend.get_password(KEYRING_SERVICE, key)


class SetSecretTests(_Guarded):
    def test_schreibt_in_eigenen_service_und_entfernt_legacy_eintrag(self):
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)  # altes Layout
        cfg = self._cfg()
        cfg[KEY] = HEX
        self.assertEqual(self._new(), HEX)
        self.assertIsNone(self._legacy(), "alter Eintrag darf keinen alten Wert zurueckbringen")
        self.assertNotIn(KEY, cfg._data)

    def test_ungueltiger_wert_wirft_und_schreibt_nichts(self):
        cfg = self._cfg()
        with self.assertRaises(SecretError):
            cfg[KEY] = "dummy_secret"
        self.assertEqual(self.backend.store, {})
        self.assertNotIn(KEY, cfg._data)

    def test_platzhalter_wirft(self):
        cfg = self._cfg()
        with self.assertRaises(SecretError) as cm:
            cfg[KEY] = DEFAULTS[KEY]
        self.assertEqual(cm.exception.message, "Platzhalter ist kein gültiger Wert")
        self.assertEqual(self.backend.store, {})

    def test_leer_loescht_beide_layouts_und_den_klartext(self):
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        cfg = self._cfg({KEY: HEX})
        cfg[KEY] = ""
        self.assertIsNone(self._new())
        self.assertIsNone(self._legacy())
        self.assertNotIn(KEY, cfg._data)

    def test_schreibfehler_wirft_secret_error_und_behaelt_klartext(self):
        # Degradierter Vault: Klartext blieb beim Laden absichtlich stehen.
        self.backend.set_password = mock.Mock(side_effect=RuntimeError("vault down"))
        cfg = self._cfg({KEY: HEX2})
        with self.assertRaises(SecretError) as cm:
            cfg[KEY] = HEX
        self.assertEqual(cfg._data.get(KEY), HEX2, "der funktionierende Klartext darf nicht verloren gehen")
        self.assertNotIn(HEX, str(cm.exception))
        self.assertIn("RuntimeError", cm.exception.detail)

    def test_loeschfehler_wirft_und_behaelt_klartext(self):
        self.backend.delete_password = mock.Mock(side_effect=RuntimeError("vault down"))
        cfg = self._cfg({KEY: HEX2})
        with self.assertRaises(SecretError):
            cfg[KEY] = ""
        self.assertEqual(cfg._data.get(KEY), HEX2)

    def test_readback_mismatch_stellt_vorherigen_eintrag_wieder_her(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX2)
        real_get = self.backend.get_password
        # Backend "haengt": liefert nach dem Write weiter den alten Wert.
        self.backend.get_password = lambda service, username: HEX2 if (service, username) == (keyring_service(KEY), KEY) else real_get(service, username)
        cfg = self._cfg({KEY: HEX2})
        with self.assertRaises(SecretError) as cm:
            cfg[KEY] = HEX
        self.assertEqual(cm.exception.message, "Credential Manager hat den Wert nicht übernommen")
        self.assertEqual(self.backend.store[(keyring_service(KEY), KEY)], HEX2, "vorheriger Wert wiederhergestellt")
        self.assertEqual(cfg._data.get(KEY), HEX2)

    def test_readback_none_ohne_vorherigen_eintrag_raeumt_halben_eintrag_ab(self):
        self.backend.get_password = lambda service, username: None
        cfg = self._cfg()
        with self.assertRaises(SecretError):
            cfg[KEY] = HEX
        self.assertEqual(self.backend.store, {}, "halb geschriebener Eintrag darf nicht stehen bleiben")

    def test_ohne_vault_klartext_fallback_bleibt(self):
        cfg = self._cfg()
        with mock.patch.object(config_mod, "_keyring", return_value=None):
            cfg[KEY] = HEX
            self.assertEqual(cfg._data[KEY], HEX)
            cfg[KEY] = ""
            self.assertNotIn(KEY, cfg._data)
        self.assertEqual(self.backend.store, {})

    def test_ungueltig_auch_ohne_vault(self):
        cfg = self._cfg()
        with mock.patch.object(config_mod, "_keyring", return_value=None):
            with self.assertRaises(SecretError):
                cfg[KEY] = "dummy_secret"
        self.assertNotIn(KEY, cfg._data)


class WinVaultLikeKeyring(keyring.backend.KeyringBackend):
    """Nachbildung der keyring-Windows-Semantik (25.x): set_password legt den
    bisherigen Plain-Eintrag als Compound '<user>@<service>' ab, get_password
    faellt auf den Compound zurueck, delete_password loescht beide."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.targets: dict[str, tuple[str, str]] = {}

    @staticmethod
    def _compound_name(username, service):
        return f"{username}@{service}"

    def get_password(self, service, username):
        res = self.targets.get(service)
        if not res or (username and res[0] != username):
            res = self.targets.get(self._compound_name(username, service))
        return res[1] if res else None

    def set_password(self, service, username, password):
        existing = self.targets.get(service)
        if existing:
            self.targets[self._compound_name(existing[0], service)] = existing
        self.targets[service] = (username, str(password))

    def delete_password(self, service, username):
        deleted = False
        for target in (service, self._compound_name(username, service)):
            res = self.targets.get(target)
            if res and res[0] == username:
                del self.targets[target]
                deleted = True
        if not deleted:
            raise keyring.errors.PasswordDeleteError(service)

    def _delete_password(self, target):
        self.targets.pop(target, None)


class WinVaultSemanticsTests(_Guarded):
    def setUp(self):
        super().setUp()
        self.vault = WinVaultLikeKeyring()
        p = mock.patch.object(keyring.core, "_keyring_backend", self.vault)
        p.start()
        self.addCleanup(p.stop)

    def test_update_hinterlaesst_keine_compound_kopie_des_alten_werts(self):
        cfg = self._cfg()
        service = keyring_service(KEY)
        cfg[KEY] = HEX
        cfg[KEY] = HEX2
        self.assertEqual(self.vault.get_password(service, KEY), HEX2)
        self.assertNotIn(f"{KEY}@{service}", self.vault.targets, "alter Wert als Compound-Kopie zurueckgeblieben")
        # Manuelles Loeschen des sichtbaren Eintrags (Credential-Manager-UI)
        # darf keinen alten Wert zurueckbringen.
        self.vault._delete_password(service)
        self.assertFalse(cfg.has_secret(KEY))

    def test_layout_migration_raeumt_verdeckten_legacy_eintrag_ab(self):
        self.vault.set_password(keyring_service(KEY), KEY, HEX)
        self.vault.set_password(KEYRING_SERVICE, KEY, HEX2)  # verdeckt
        self._cfg()._migrate_vault_layout()
        self.assertEqual(self.vault.get_password(keyring_service(KEY), KEY), HEX)
        self.assertIsNone(self.vault.get_password(KEYRING_SERVICE, KEY))


class GetSecretTests(_Guarded):
    def test_neues_layout_zuerst_dann_legacy(self):
        cfg = self._cfg()
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        self.assertEqual(cfg[KEY], HEX2, "Legacy-Eintrag muss weiter lesbar sein")
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        self.assertEqual(cfg[KEY], HEX)

    def test_lesefehler_loggt_einmal_und_liefert_default(self):
        self.backend.get_password = mock.Mock(side_effect=RuntimeError("no logon session"))
        cfg = self._cfg()
        with self.assertLogs("musicautomate", level="WARNING") as cm:
            self.assertEqual(cfg._get_secret(KEY, "dflt"), "dflt")
            self.assertEqual(cfg._get_secret(KEY, "dflt"), "dflt")
        self.assertEqual(len(cm.output), 1, "pro Key nur eine Warnung")
        self.assertIn("RuntimeError", cm.output[0])
        self.assertNotIn("dflt", cm.output[0])

    def test_lesefehler_liefert_klartext_statt_default(self):
        self.backend.get_password = mock.Mock(side_effect=RuntimeError("no logon session"))
        cfg = self._cfg({KEY: HEX2})
        with self.assertLogs("musicautomate", level="WARNING"):
            self.assertEqual(cfg[KEY], HEX2)
        self.assertEqual(cfg._data.get(KEY), HEX2, "kein Migrations-Write bei unlesbarem Vault")

    def test_lazy_migration_des_klartexts(self):
        cfg = self._cfg({KEY: HEX})
        self.assertEqual(cfg[KEY], HEX)
        self.assertEqual(self._new(), HEX)
        self.assertNotIn(KEY, cfg._data)

    def test_secret_state_und_has_secret(self):
        cfg = self._cfg()
        self.assertEqual(cfg.secret_state(KEY), "unset")
        self.assertFalse(cfg.has_secret(KEY))
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        self.assertEqual(cfg.secret_state(KEY), "set")
        self.assertTrue(cfg.has_secret(KEY))
        self.backend.get_password = mock.Mock(side_effect=RuntimeError("no logon session"))
        with self.assertLogs("musicautomate", level="WARNING"):
            self.assertEqual(cfg.secret_state(KEY), "unreadable")
            self.assertFalse(cfg.has_secret(KEY))
        with mock.patch.object(config_mod, "_keyring", return_value=None):
            self.assertEqual(self._cfg({KEY: DEFAULTS[KEY]}).secret_state(KEY), "unset")
            self.assertEqual(self._cfg({KEY: HEX}).secret_state(KEY), "set")

    def test_all_liefert_keine_secrets(self):
        with mock.patch.object(config_mod, "_keyring", return_value=None):
            cfg = self._cfg({KEY: HEX, "music_dir": "x"})
            self.assertEqual(cfg.all(), {"music_dir": "x"})


class VaultErrorLoggingTests(unittest.TestCase):
    def test_merker_nur_mit_handler(self):
        # Ohne Handler (Config() vor dem AppLogger) ginge die Warnung ins
        # Leere — dann NICHT als geloggt merken.
        with mock.patch.object(config_mod, "_VAULT_ERRORS_LOGGED", set()) as logged, \
             mock.patch.object(config_mod._VAULT_LOGGER, "hasHandlers", return_value=False):
            config_mod._log_vault_error("Lesen", KEY, RuntimeError("x"))
            self.assertEqual(logged, set())
        with mock.patch.object(config_mod, "_VAULT_ERRORS_LOGGED", set()) as logged:
            with self.assertLogs("musicautomate", level="WARNING"):
                config_mod._log_vault_error("Lesen", KEY, RuntimeError("x"))
            self.assertEqual(logged, {("Lesen", KEY)})

    def test_detail_mit_win32_code(self):
        class _WinErr(Exception):
            winerror = 1312
            funcname = "CredRead"
        self.assertEqual(config_mod._exc_detail(_WinErr("x")), "_WinErr 1312 CredRead")
        self.assertEqual(config_mod._exc_detail(RuntimeError("x")), "RuntimeError")


class VaultLayoutMigrationTests(_Guarded):
    def test_legacy_eintraege_wandern_in_eigene_services(self):
        for i, key in enumerate(config_mod.SECRET_KEYS):
            self.backend.set_password(KEYRING_SERVICE, key, f"wert{i}")
        self._cfg()._migrate_vault_layout()
        for i, key in enumerate(config_mod.SECRET_KEYS):
            self.assertEqual(self._new(key), f"wert{i}")
            self.assertIsNone(self._legacy(key))

    def test_neuer_eintrag_hat_vorrang_und_legacy_wird_abgeraeumt(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        self._cfg()._migrate_vault_layout()
        self.assertEqual(self._new(), HEX)
        self.assertIsNone(self._legacy())

    def test_verify_fehlschlag_laesst_legacy_stehen(self):
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        real_set = self.backend.set_password
        self.backend.set_password = lambda service, username, password: None  # schreibt nichts
        self._cfg()._migrate_vault_layout()
        self.backend.set_password = real_set
        self.assertEqual(self._legacy(), HEX2, "ohne bestaetigten Write darf der alte Eintrag nicht weg")
        self.assertIsNone(self._new())

    def test_verify_mismatch_raeumt_halben_eintrag_ab(self):
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        real_set = self.backend.set_password
        self.backend.set_password = lambda service, username, password: real_set(service, username, "kaputt")
        self._cfg()._migrate_vault_layout()
        self.backend.set_password = real_set
        self.assertEqual(self._legacy(), HEX2)
        self.assertIsNone(self._new(), "falscher neuer Eintrag darf den Legacy-Wert nicht verdecken")

    def test_config_load_migriert(self):
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        cfg = Config()
        self.assertEqual(self._new(), HEX2)
        self.assertIsNone(self._legacy())
        self.assertEqual(cfg[KEY], HEX2)


class MigrateSecretsTests(_Guarded):
    def test_klartext_wandert_wenn_vault_leer(self):
        cfg = self._cfg({KEY: HEX, "music_dir": "x"})
        cfg._migrate_secrets()
        self.assertEqual(self._new(KEY), HEX)
        self.assertNotIn(KEY, cfg._data)
        self.assertNotIn(KEY, json.loads(self.cfg_file.read_text(encoding="utf-8")))

    def test_vault_wert_gewinnt_klartext_wird_verworfen_und_geloggt(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        cfg = self._cfg({KEY: HEX2})
        with self.assertLogs("musicautomate", level="WARNING") as cm:
            cfg._migrate_secrets()
        self.assertEqual(self._new(KEY), HEX, "Vault-Wert darf nicht ueberschrieben werden")
        self.assertNotIn(KEY, cfg._data)
        self.assertNotIn(HEX2, cm.output[0])
        self.assertNotIn(HEX, cm.output[0])

    def test_gleicher_wert_ohne_warnung_auch_bei_grossschreibung(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        cfg = self._cfg({KEY: " " + HEX.upper()})
        with self.assertNoLogs("musicautomate", level="WARNING"):
            cfg._migrate_secrets()
        self.assertNotIn(KEY, cfg._data)

    def test_platzhalter_im_vault_wird_von_gueltigem_klartext_ersetzt(self):
        # Altlast: 'dummy_secret' im Vault, gueltiges Secret
        # in einer restaurierten config.json.
        self.backend.set_password(keyring_service(KEY), KEY, "dummy_secret")
        cfg = self._cfg({KEY: HEX})
        with self.assertNoLogs("musicautomate", level="WARNING"):
            cfg._migrate_secrets()
        self.assertEqual(self._new(), HEX)
        self.assertNotIn(KEY, cfg._data)

    def test_schrott_klartext_ueberschreibt_gueltigen_vault_wert_nicht(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        cfg = self._cfg({KEY: "dummy_secret"})
        with self.assertLogs("musicautomate", level="WARNING"):
            cfg._migrate_secrets()
        self.assertEqual(self._new(), HEX)
        self.assertNotIn(KEY, cfg._data)

    def test_lesefehler_behaelt_klartext_und_schreibt_nicht(self):
        self.backend.get_password = mock.Mock(side_effect=RuntimeError("vault down"))
        cfg = self._cfg({KEY: HEX})
        with self.assertLogs("musicautomate", level="WARNING"):
            cfg._migrate_secrets()
        self.assertEqual(cfg._data.get(KEY), HEX)
        self.assertEqual(self.backend.store, {})

    def test_platzhalter_wird_nur_entfernt(self):
        cfg = self._cfg({KEY: DEFAULTS[KEY]})
        cfg._migrate_secrets()
        self.assertNotIn(KEY, cfg._data)
        self.assertEqual(self.backend.store, {})


class RollbackUndBackendTests(_Guarded):
    """Review 26.09.: Rollback-Sicherheit, Schrott-im-Vault, Loeschreihenfolge, Backends."""

    def test_unlesbarer_vorheriger_wert_verhindert_den_write(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX2)
        real_get = self.backend.get_password
        self.backend.get_password = mock.Mock(side_effect=RuntimeError("1312 no logon session"))
        cfg = self._cfg({KEY: HEX2})
        with self.assertLogs("musicautomate", level="WARNING"):
            with self.assertRaises(SecretError) as cm:
                cfg[KEY] = HEX
        self.backend.get_password = real_get
        self.assertEqual(cm.exception.message, "Credential Manager nicht lesbar")
        self.assertEqual(self.backend.store[(keyring_service(KEY), KEY)], HEX2, "nichts geschrieben, nichts geloescht")
        self.assertEqual(cfg._data.get(KEY), HEX2)

    def test_schrott_im_vault_verliert_gegen_gueltigen_klartext_auch_ohne_write(self):
        # Vault haelt 'dummy_secret', config.json den echten Wert, der Vault-
        # Write schlaegt fehl: Klartext muss gelten UND in der Datei bleiben.
        self.backend.set_password(keyring_service(KEY), KEY, "dummy_secret")
        self.backend.set_password = mock.Mock(side_effect=RuntimeError("vault down"))
        cfg = self._cfg({KEY: HEX, "music_dir": "x"})
        with self.assertLogs("musicautomate", level="WARNING"):
            cfg._migrate_secrets()
            self.assertEqual(cfg[KEY], HEX)
            self.assertEqual(cfg.secret_state(KEY), "set")
            cfg.save()
        on_disk = json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(on_disk.get(KEY), HEX, "gueltiger Klartext darf nicht aus der Datei fallen")

    def test_loeschen_entfernt_legacy_vor_per_key(self):
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        real_delete = self.backend.delete_password

        def failing_delete(service, username):
            if service == KEYRING_SERVICE:
                raise RuntimeError("vault down")
            return real_delete(service, username)
        self.backend.delete_password = failing_delete
        cfg = self._cfg()
        with self.assertLogs("musicautomate", level="WARNING"):
            with self.assertRaises(SecretError):
                cfg[KEY] = ""
        self.assertEqual(self._new(), HEX, "aktueller Wert bleibt, wenn das Loeschen scheitert")

    def test_layout_migration_meldet_abweichenden_legacy_wert(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX2)
        with self.assertLogs("musicautomate", level="WARNING") as cm:
            self._cfg()._migrate_vault_layout()
        self.assertNotIn(HEX2, cm.output[0])
        self.assertIsNone(self._legacy())
        self.assertEqual(self._new(), HEX)

    def test_layout_migration_gleicher_wert_ohne_warnung(self):
        self.backend.set_password(keyring_service(KEY), KEY, HEX)
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX.upper())
        with self.assertNoLogs("musicautomate", level="WARNING"):
            self._cfg()._migrate_vault_layout()
        self.assertIsNone(self._legacy())

    def test_layout_migration_ersetzt_schrott_per_key_durch_gueltigen_legacy(self):
        self.backend.set_password(keyring_service(KEY), KEY, "dummy_secret")
        self.backend.set_password(KEYRING_SERVICE, KEY, HEX)
        self._cfg()._migrate_vault_layout()
        self.assertEqual(self._new(), HEX)
        self.assertIsNone(self._legacy())

    def test_fail_oder_null_backend_zaehlt_nicht_als_vault(self):
        import keyring.backends.null
        with mock.patch.object(keyring.core, "_keyring_backend", keyring.backends.null.Keyring()):
            self.assertIsNone(config_mod._keyring())
            self.assertFalse(config_mod.vault_active())


class WinVaultRollbackTests(WinVaultSemanticsTests):
    def test_rollback_hinterlaesst_keine_compound_kopie(self):
        cfg = self._cfg()
        service = keyring_service(KEY)
        cfg[KEY] = HEX2
        real_get = self.vault.get_password
        # Read-back liefert "haengend" den alten Wert -> Rollback auf HEX2.
        self.vault.get_password = lambda s, u: HEX2 if (s, u) == (service, KEY) else real_get(s, u)
        with self.assertRaises(SecretError):
            cfg[KEY] = HEX
        self.vault.get_password = real_get
        self.assertEqual(self.vault.get_password(service, KEY), HEX2)
        self.assertNotIn(f"{KEY}@{service}", self.vault.targets, "Rollback darf keine Compound-Kopie zuruecklassen")

    def test_schrott_ueberschreiben_normalisiert_und_ohne_compound(self):
        service = keyring_service(KEY)
        self.vault.set_password(service, KEY, "dummy_secret")
        cfg = self._cfg({KEY: " " + HEX.upper()})
        cfg._migrate_secrets()
        self.assertEqual(self.vault.get_password(service, KEY), HEX, "normalisiert geschrieben")
        self.assertNotIn(f"{KEY}@{service}", self.vault.targets)


class LastfmObsoleteTests(_Guarded):
    """Last.fm ist seit 15.12.2026 raus: die Keys sind _OBSOLETE_KEYS, der
    Eintrag im Tresor bleibt unangetastet (kein Lesen, Migrieren, Loeschen)."""

    def test_keys_verschwinden_aus_der_datei_tresor_bleibt(self):
        lf = "lastfm_api_key"
        self.backend.set_password(keyring_service(lf), lf, HEX)
        self.backend.set_password(KEYRING_SERVICE, lf, HEX2)  # altes Layout
        self.cfg_file.write_text(json.dumps({lf: HEX2, "genre_lastfm_min_tags": 10, "music_dir": "x"}),
                                 encoding="utf-8")
        cfg = Config()
        on_disk = json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertNotIn(lf, on_disk)
        self.assertNotIn("genre_lastfm_min_tags", on_disk)
        self.assertNotIn(lf, cfg._data)
        self.assertEqual(self._new(lf), HEX)
        self.assertEqual(self._legacy(lf), HEX2)
        self.assertNotIn(lf, config_mod.SECRET_KEYS)
        self.assertNotIn(lf, config_mod.DEFAULTS)
        self.assertIs(cfg.get("genre_sound_enabled"), False)


if __name__ == "__main__":
    import sys
    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
