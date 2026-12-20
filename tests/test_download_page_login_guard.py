"""DownloadPage: kein Zweit-Login parallel zum laufenden Download.

Audit 2026-08-30: _maybe_first_login() pruefte nur, ob
bereits ein LOGIN-Worker laeuft — nicht, ob ein DownloadWorker aktiv
ist. Beim Seitenwechsel zurueck auf den Downloader (refresh) startete
mitten im Download ein zweiter headless Zotify-Login (Browser + OAuth-
Port 4381), und _on_login_finished/_on_login_error schalteten danach
Start aktiv / Stop inaktiv — der laufende Download war nicht mehr
stoppbar und doppelt startbar.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


class _RunningWorker:
    def isRunning(self):
        return True


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class DownloadPageLoginGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self):
        from musicautomate.gui.pages.download_page import DownloadPage
        return DownloadPage()

    def test_kein_login_waehrend_download_laeuft(self):
        page = self._make_page()
        page._worker = _RunningWorker()
        with mock.patch(
            "musicautomate.core.zotify_config.zotify_credentials_path"
        ) as cred:
            cred.return_value.exists.return_value = False
            page._maybe_first_login()
        self.assertIsNone(getattr(page, "_login_worker", None))

    def test_login_ende_schaltet_buttons_nicht_um_wenn_download_laeuft(self):
        page = self._make_page()
        page._worker = _RunningWorker()
        page._btn_startBtn.setEnabled(False)
        page._btn_stopBtn.setEnabled(True)
        page._on_login_finished({"logged_in": False})
        self.assertFalse(page._btn_startBtn.isEnabled())
        self.assertTrue(page._btn_stopBtn.isEnabled())
        page._on_login_error("boom")
        self.assertFalse(page._btn_startBtn.isEnabled())
        self.assertTrue(page._btn_stopBtn.isEnabled())


if __name__ == "__main__":
    unittest.main()
