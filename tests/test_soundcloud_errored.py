"""SoundCloud _check_download: transiente Fehler muessen errored setzen.

Audit 2026-08-30: Der except-Zweig in _check_download gab
nach dem zweiten Versuch stumm None zurueck, ohne self.errored = True —
ein Selenium-Slot-Timeout oder Driver-Crash wurde damit als "kein
Download vorhanden" gewertet und der Track landete dauerhaft in der
Skip-Liste (wird nie wieder gesucht).
"""

import unittest
from unittest import mock

from musicautomate.shops import soundcloud as sc_mod


class TestCheckDownloadErrored(unittest.TestCase):
    def test_driver_fehler_setzt_errored(self):
        sc = sc_mod.SoundCloudSearch()
        self.assertFalse(sc.errored)
        with mock.patch.object(
            sc_mod, "make_firefox_driver",
            side_effect=TimeoutError("kein freier Selenium-Slot"),
        ):
            result = sc._check_download("https://soundcloud.com/x/y")
        self.assertIsNone(result)
        self.assertTrue(sc.errored)


if __name__ == "__main__":
    unittest.main()
