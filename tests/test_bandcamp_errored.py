"""Bandcamp: eine geloeschte Track-Seite (HTTP 404/410) ist "kein Treffer",
kein transienter Fehler (13.10.2026).

Bandcamp-Kandidaten laufen ueber Selenium, das keinen HTTP-Status liefert;
ohne h2.trackTitle warf _parse_page RuntimeError und find_upgrade setzte
errored — der Track galt jeden Lauf als "Unvollständig". Bandcamps 404-Seite
ist lokalisiert ("Sorry, that something isn't here." / "Entschuldigung, das
gibt es hier nicht."), deshalb wird der Status sprachunabhaengig ueber die
Navigation-Timing-API (responseStatus, Firefox >= 109) gelesen. Kein Status
bzw. 200 ohne trackTitle (Render-Fehler, Captcha) bleibt errored.
"""

import unittest
from unittest import mock

from selenium.common.exceptions import NoSuchElementException, WebDriverException

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops.bandcamp import BandcampSearch

URL = "https://x.bandcamp.com/track/paranoia"


def _driver(status=None, status_exc=None):
    drv = mock.Mock()
    drv.find_element.side_effect = NoSuchElementException("h2.trackTitle")
    if status_exc is not None:
        drv.execute_script.side_effect = status_exc
    else:
        drv.execute_script.return_value = status
    return drv


def _find(drv, log=None):
    bc = BandcampSearch(log=log)
    with mock.patch.object(bc, "_search", return_value=[URL]), \
         mock.patch.object(bc_mod, "make_firefox_driver", return_value=drv), \
         mock.patch.object(bc_mod, "safe_quit_driver"), \
         mock.patch.object(bc_mod.time, "sleep"), \
         mock.patch.object(bc_mod.traceback, "print_exc"):
        result = bc.find_upgrade("MBK", "Paranoia", 190)
    return bc, result


class TestTrackSeiteGone(unittest.TestCase):
    def test_404_ist_kein_transienter_fehler(self):
        bc, result = _find(_driver(status=404))
        self.assertIsNone(result)
        self.assertFalse(bc.errored, "404 = Seite weg, Suche vollstaendig")

    def test_410_ist_kein_transienter_fehler(self):
        bc, result = _find(_driver(status=410))
        self.assertIsNone(result)
        self.assertFalse(bc.errored)

    def test_log_nennt_http_status(self):
        lines = []
        _find(_driver(status=404), log=lines.append)
        self.assertTrue(any("existiert nicht mehr (HTTP 404)" in l for l in lines), lines)

    def test_200_ohne_tracktitle_bleibt_transient(self):
        # Render-Fehler / Captcha-Seite: Status 200, aber kein Titel
        bc, result = _find(_driver(status=200))
        self.assertIsNone(result)
        self.assertTrue(bc.errored)

    def test_503_bleibt_transient(self):
        bc, result = _find(_driver(status=503))
        self.assertIsNone(result)
        self.assertTrue(bc.errored)

    def test_status_unbekannt_bleibt_transient(self):
        # Firefox ohne responseStatus (< 109) bzw. keine Navigation-Entry
        for status in (0, None, "404"):
            bc, result = _find(_driver(status=status))
            self.assertIsNone(result)
            self.assertTrue(bc.errored, status)

    def test_status_abfrage_fehlgeschlagen_bleibt_transient(self):
        bc, result = _find(_driver(status_exc=WebDriverException("tot")))
        self.assertIsNone(result)
        self.assertTrue(bc.errored)

    def test_ladefehler_bleibt_transient(self):
        drv = _driver(status=404)
        drv.get.side_effect = WebDriverException("Reached error page: about:neterror")
        bc, result = _find(drv)
        self.assertIsNone(result)
        self.assertTrue(bc.errored)


if __name__ == "__main__":
    unittest.main()
