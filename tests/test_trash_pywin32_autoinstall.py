"""trash.send_to_trash: pywin32 selbst nachinstallieren statt nur zu melden.

Fehlerbild (21.11.2026): "Papierkorb-Fehler bei ...: send2trash
nutzt das Legacy-Backend (pywin32 fehlt) ... Bitte 'pip install pywin32' und
App neu starten." — auf einem Rechner, dessen Interpreter pywin32 nie bekommen
hatte.

Root-Cause (musicautomate/core/trash.py:32-35, bootstrap.py:132ff): der
Bootstrap reagiert NUR auf ImportError. pywin32 ist fuer send2trash aber
optional — send2trash/win/__init__.py faengt den ImportError von pythoncom
selbst ab und nimmt still das Legacy-Backend. Der Bootstrap sah den Fehler
also nie; uebrig blieb der Fail-closed-Guard mit der Bitte um Handarbeit —
auf jedem neuen Rechner/Interpreter wieder.

Fix:
  * trash.py importiert unter Windows ZUERST pythoncom, im selben
    run_with_autoinstall-Aufruf wie send2trash. Fehlt es, installiert der
    Bootstrap pywin32 (pythoncom -> pywin32 in _MODULE_TO_PIP_NAME).
  * bootstrap.py liest nach einem pip-Lauf NEU hinzugekommene .pth-Dateien
    ein: pywin32.pth haengt win32/, win32/lib/ und die DLL-Suche
    (pywin32_bootstrap) erst dadurch in den laufenden Prozess — ohne das
    scheitert der Retry trotz Installation an "No module named 'pywintypes'".
  * Der Legacy-Guard bleibt als letzte Instanz (tests/test_trash_legacy_guard).
"""

import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from musicautomate import bootstrap
from musicautomate.core import trash


def _backend(module_name="send2trash.win.modern"):
    calls = []

    def send2trash(path):
        calls.append(path)

    send2trash.__module__ = module_name
    return types.SimpleNamespace(send2trash=send2trash), calls


def _passthrough(fn, log=None):
    return fn()


class _TrashCase(unittest.TestCase):
    def setUp(self):
        self._saved = (trash._send2trash, trash._resolve_failed)
        trash._send2trash = None
        trash._resolve_failed = False

    def tearDown(self):
        trash._send2trash, trash._resolve_failed = self._saved

    def _platform(self, name):
        patcher = mock.patch.object(trash, "sys", types.SimpleNamespace(platform=name))
        patcher.start()
        self.addCleanup(patcher.stop)


class ImportOrderTests(_TrashCase):
    def _resolve(self, platform):
        self._platform(platform)
        backend, calls = _backend()
        order = []

        def import_module(name):
            order.append(name)
            return backend if name == "send2trash" else types.SimpleNamespace()

        # trash.importlib ersetzen, NICHT importlib.import_module global
        # patchen — mock.patch loest seine Ziele selbst darueber auf.
        fake_importlib = types.SimpleNamespace(import_module=import_module)
        with mock.patch.object(trash, "importlib", fake_importlib), \
             mock.patch.object(bootstrap, "run_with_autoinstall", _passthrough):
            trash.send_to_trash(r"N:\Music\x.mp3")
        return order, calls

    def test_windows_importiert_pythoncom_vor_send2trash(self):
        # send2trash waehlt sein Backend BEIM IMPORT: pythoncom muss vorher da sein.
        order, calls = self._resolve("win32")
        self.assertEqual(order, ["pythoncom", "send2trash"])
        self.assertEqual(calls, [r"N:\Music\x.mp3"])

    def test_andere_plattformen_brauchen_kein_pywin32(self):
        order, calls = self._resolve("linux")
        self.assertEqual(order, ["send2trash"])
        self.assertEqual(calls, [r"N:\Music\x.mp3"])

    def test_ein_einziger_autoinstall_aufruf(self):
        # Der Resolve-Cache-Kontrakt (tests/test_shift_delete_trash.py,
        # TrashResolveCacheTests) zaehlt run_with_autoinstall-Aufrufe: beide
        # Importe laufen in EINEM Aufruf, auch unter Windows.
        self._platform("win32")
        backend, _calls = _backend()
        with mock.patch.object(bootstrap, "run_with_autoinstall", return_value=backend) as rwa:
            trash.send_to_trash("a")
            trash.send_to_trash("b")
        self.assertEqual(rwa.call_count, 1)


class AutoinstallTests(_TrashCase):
    def _run(self, pip_ok):
        """Windows ohne pywin32: der erste pythoncom-Import scheitert, nach
        einem (erfolgreichen) pip-Lauf klappt er."""
        self._platform("win32")
        backend, calls = _backend()
        state = {"installed": False}
        pip_calls = []

        def import_module(name):
            if name == "pythoncom" and not state["installed"]:
                raise ModuleNotFoundError("No module named 'pythoncom'", name="pythoncom")
            return backend if name == "send2trash" else types.SimpleNamespace()

        def pip_install(pip_name):
            pip_calls.append(pip_name)
            state["installed"] = pip_ok
            return pip_ok

        patches = [
            mock.patch.object(trash, "importlib", types.SimpleNamespace(import_module=import_module)),
            mock.patch.object(bootstrap, "_pip_install", pip_install),
            mock.patch.object(bootstrap.importlib.util, "find_spec", lambda name: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return calls, pip_calls

    def test_fehlendes_pythoncom_installiert_pywin32(self):
        calls, pip_calls = self._run(pip_ok=True)
        trash.send_to_trash(r"N:\Music\x.mp3")
        self.assertEqual(pip_calls, ["pywin32"])
        self.assertEqual(calls, [r"N:\Music\x.mp3"])

    def test_pip_fehlschlag_loescht_nichts(self):
        # Fail-closed bleibt: ohne pywin32 wird NICHT geloescht, und der Rest
        # des Batches scheitert sofort (kein pip-Retry je Datei).
        calls, pip_calls = self._run(pip_ok=False)
        with self.assertRaises(ImportError):
            trash.send_to_trash("a")
        with self.assertRaises(RuntimeError):
            trash.send_to_trash("b")
        self.assertEqual(pip_calls, ["pywin32"])
        self.assertEqual(calls, [])


class RestartHintTests(_TrashCase):
    def test_installiert_aber_noch_nicht_ladbar_nennt_den_neustart(self):
        # Rueckfall, falls sich pywin32.pth im laufenden Prozess nicht
        # einhaengen laesst: pythoncom.py ist dann da, pywintypes nicht. Die
        # Meldung muss den Neustart nennen — nicht "No module named
        # 'pywintypes'" — und es wird weiterhin nichts geloescht.
        self._platform("win32")
        backend, calls = _backend()

        def import_module(name):
            if name == "pythoncom":
                raise ModuleNotFoundError("No module named 'pywintypes'", name="pywintypes")
            return backend

        from musicautomate.core import i18n
        with mock.patch.object(trash, "importlib", types.SimpleNamespace(import_module=import_module)), \
             mock.patch.object(bootstrap.importlib.util, "find_spec", lambda name: None), \
             mock.patch.object(i18n, "_current_language", "de"), \
             mock.patch.object(bootstrap, "_pip_install") as pip:
            with self.assertRaisesRegex(RuntimeError, "Neustart"):
                trash.send_to_trash("a")
            with self.assertRaises(RuntimeError):
                trash.send_to_trash("b")
        pip.assert_not_called()   # pywintypes steht nicht in der Allowlist
        self.assertEqual(calls, [])

    def test_neustart_hinweis_ist_uebersetzt(self):
        from musicautomate.core.i18n import _EN
        self.assertIn(
            "pywin32 wurde installiert, wirkt aber erst nach einem Neustart der App. "
            "Bitte MusicAutomate neu starten — bis dahin wird nichts gelöscht.", _EN)


class PipNameTests(unittest.TestCase):
    def test_pythoncom_heisst_auf_pypi_pywin32(self):
        self.assertEqual(bootstrap._resolve_pip_name("pythoncom"), "pywin32")
        self.assertIn("pythoncom", bootstrap._ALLOWED_MODULES)


class NewPthFilesTests(unittest.TestCase):
    """Nach pip: neu hinzugekommene .pth-Dateien wirken sofort (ohne
    Neustart). Getestet mit einem echten site-Verzeichnis im Temp-Ordner."""

    def setUp(self):
        self.site_dir = tempfile.mkdtemp(prefix="ma-site-")
        self.addCleanup(shutil.rmtree, self.site_dir, True)
        self.extra = os.path.join(self.site_dir, "win32", "lib")
        os.makedirs(self.extra)
        # Ein zweites site-Verzeichnis, das es beim Start noch NICHT gibt
        # (User-Site auf einem frischen Rechner) — pip legt es erst an.
        self.user_site = os.path.join(self.site_dir, "user-site")
        self._saved_path = list(sys.path)
        self.addCleanup(self._restore_path)
        # Wie im echten Interpreter: das vorhandene site-Verzeichnis steht
        # seit dem Start auf sys.path, seine .pth-Dateien sind verarbeitet.
        sys.path.append(self.site_dir)
        patcher = mock.patch.object(
            bootstrap, "_site_dirs",
            lambda: [d for d in (self.site_dir, self.user_site) if os.path.isdir(d)])
        patcher.start()
        self.addCleanup(patcher.stop)

    def _restore_path(self):
        sys.path[:] = self._saved_path

    def _write_pth(self, name, line):
        with open(os.path.join(self.site_dir, name), "w", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def test_neue_pth_datei_wird_nach_pip_eingelesen(self):
        self._write_pth("alt.pth", "gibt_es_nicht")

        def pip_install(pip_name):
            self._write_pth("pywin32.pth", os.path.join("win32", "lib"))
            return True

        attempts = []

        def fn():
            attempts.append(1)
            if len(attempts) == 1:
                raise ModuleNotFoundError("No module named 'pythoncom'", name="pythoncom")
            return "ok"

        with mock.patch.object(bootstrap, "_pip_install", pip_install), \
             mock.patch.object(bootstrap.importlib.util, "find_spec", lambda name: None):
            self.assertEqual(bootstrap.run_with_autoinstall(fn), "ok")
        self.assertIn(self.extra, sys.path)

    def test_von_pip_neu_angelegtes_site_verzeichnis_wird_eingehaengt(self):
        # Review 21.11.2026: Python fuer alle Benutzer installiert, pip weicht
        # auf --user aus und legt %APPDATA%\Python\...\site-packages erst an.
        # Das Verzeichnis stand beim Start nicht auf sys.path — ohne es faende
        # pywin32_bootstrap sein pywin32_system32 nicht, und der Retry liefe
        # bis zum Schleifenschutz (8 pip-Laeufe).
        user_lib = os.path.join(self.user_site, "win32", "lib")

        def pip_install(pip_name):
            os.makedirs(user_lib)
            with open(os.path.join(self.user_site, "pywin32.pth"), "w", encoding="utf-8") as fh:
                fh.write(os.path.join("win32", "lib") + "\n")
            return True

        attempts = []

        def fn():
            attempts.append(1)
            if len(attempts) == 1:
                raise ModuleNotFoundError("No module named 'pythoncom'", name="pythoncom")
            return "ok"

        with mock.patch.object(bootstrap, "_pip_install", pip_install), \
             mock.patch.object(bootstrap.importlib.util, "find_spec", lambda name: None):
            self.assertEqual(bootstrap.run_with_autoinstall(fn), "ok")
        self.assertIn(self.user_site, sys.path, "neues site-Verzeichnis nicht auf sys.path")
        self.assertIn(user_lib, sys.path)

    def test_vorhandenes_aber_nicht_eingehaengtes_site_verzeichnis_zaehlt_als_frisch(self):
        # Fall: die User-Site entstand, waehrend die App schon lief
        # (anderes pip im Terminal) — sie existierte also VOR unserem pip-Lauf,
        # steht aber nicht auf sys.path. Massgeblich ist sys.path, nicht
        # "gab es das Verzeichnis vorher".
        user_lib = os.path.join(self.user_site, "win32", "lib")
        os.makedirs(user_lib)
        before = bootstrap._pth_files()
        with open(os.path.join(self.user_site, "pywin32.pth"), "w", encoding="utf-8") as fh:
            fh.write(os.path.join("win32", "lib") + "\n")
        bootstrap._activate_new_pth_files(before)
        self.assertIn(self.user_site, sys.path)
        self.assertIn(user_lib, sys.path)

    def test_schon_vorhandene_pth_dateien_bleiben_unberuehrt(self):
        # Nur NEUE .pth-Dateien: bereits beim Start verarbeitete nicht noch
        # einmal ausfuehren (ihre import-Zeilen liefen sonst doppelt).
        self._write_pth("alt.pth", os.path.join("win32", "lib"))
        before = bootstrap._pth_files()
        bootstrap._activate_new_pth_files(before)
        self.assertNotIn(self.extra, sys.path)


if __name__ == "__main__":
    unittest.main()
