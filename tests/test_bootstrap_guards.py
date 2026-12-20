"""Bootstrap-Autoinstall: Guards gegen Fehl-Installationen und Haenger.

Audit 2026-08-31:
- bootstrap.py:178: jeder ungemappte Modulname aus einer
  ImportError-Meldung wanderte 1:1 als PyPI-Paketname in pip install —
  ohne Allowlist (Typo/Supply-Chain-Risiko, unbeaufsichtigt im Startpfad).
- bootstrap.py:87: "cannot import name X from Y" setzt
  err.name auf Y, obwohl Y installiert ist — bis zu 8 wirkungslose
  pip-Laeufe statt den echten Fehler zu melden.
- bootstrap.py:78: pip lief ohne timeout — unter pythonw.exe
  hing die App unsichtbar, wenn der Index nicht erreichbar war.
"""

import subprocess
import unittest
from unittest import mock

from musicautomate import bootstrap as bs_mod


class TestFindSpecGuard(unittest.TestCase):
    def test_installiertes_modul_wird_nicht_neu_installiert(self):
        # 'requests' ist installiert — ein ImportError mit diesem Namen ist
        # API-Drift ("cannot import name ..."), kein fehlendes Paket.
        def fn():
            raise ImportError("cannot import name 'kaputt' from 'requests'", name="requests")

        with mock.patch.object(bs_mod, "_pip_install") as pip:
            with self.assertRaises(ImportError):
                bs_mod.run_with_autoinstall(fn)
        pip.assert_not_called()


class TestAllowlist(unittest.TestCase):
    def test_unbekanntes_paket_wird_nicht_installiert(self):
        def fn():
            raise ImportError("No module named 'evil_paket_xyz'", name="evil_paket_xyz")

        with mock.patch.object(bs_mod, "_pip_install") as pip:
            with self.assertRaises(ImportError):
                bs_mod.run_with_autoinstall(fn)
        pip.assert_not_called()

    def test_bekanntes_paket_darf_installiert_werden(self):
        calls = []

        def fn():
            if not calls:
                raise ImportError("No module named 'spotipy_fake'", name="spotipy")
            return "ok"

        def fake_pip(name):
            calls.append(name)
            return True

        with mock.patch.object(bs_mod, "_pip_install", side_effect=fake_pip), \
             mock.patch.object(bs_mod.importlib.util, "find_spec", return_value=None):
            result = bs_mod.run_with_autoinstall(fn)
        self.assertEqual(result, "ok")
        self.assertEqual(calls, ["spotipy"])


class TestPipTimeout(unittest.TestCase):
    def test_timeout_liefert_false_statt_haenger(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen.update(kw)
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout", 0))

        with mock.patch.object(bs_mod.subprocess, "run", side_effect=fake_run):
            ok = bs_mod._pip_install("spotipy")
        self.assertFalse(ok)
        self.assertIn("timeout", seen)


if __name__ == "__main__":
    unittest.main()
