"""trash.send_to_trash: Legacy-Backend von send2trash ablehnen.

Audit 2026-08-30: Ohne pywin32 faellt send2trash auf
SHFileOperationW(FOF_ALLOWUNDO) zurueck. Auf Volumes ohne Papierkorb
(z. B. ein Netzlaufwerk) loescht das ENDGUELTIG und ohne Fehler —
das Log meldet trotzdem "In den Papierkorb". Nur die moderne
IFileOperation-Variante (pywin32/pythoncom) erzwingt echtes Recyceln.
Fail-closed: lieber gar nicht loeschen als still endgueltig.
"""

import sys
import types
import unittest

from musicautomate.core import trash


def _fake_backend(module_name):
    mod = types.SimpleNamespace()
    calls = []

    def send2trash(path):
        calls.append(path)

    send2trash.__module__ = module_name
    mod.send2trash = send2trash
    return mod, calls


class TestLegacyGuard(unittest.TestCase):
    def setUp(self):
        self._saved = trash._send2trash
        trash._resolve_failed = False

    def tearDown(self):
        trash._send2trash = self._saved
        trash._resolve_failed = False

    @unittest.skipUnless(sys.platform == "win32", "Windows-spezifisch")
    def test_legacy_backend_wird_abgelehnt(self):
        trash._send2trash, calls = _fake_backend("send2trash.win.legacy")
        with self.assertRaises(RuntimeError):
            trash.send_to_trash(r"N:\Music\x.mp3")
        self.assertEqual(calls, [])

    def test_modernes_backend_loescht(self):
        trash._send2trash, calls = _fake_backend("send2trash.win.modern")
        trash.send_to_trash(r"N:\Music\x.mp3")
        self.assertEqual(calls, [r"N:\Music\x.mp3"])


if __name__ == "__main__":
    unittest.main()
