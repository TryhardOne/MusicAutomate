"""SoundCloud: Laengen-Obergrenze wie in den anderen Shops (Audit 04.12.2026, QU-05).

Anlass: QU-05 nannte SoundCloud ausdruecklich ("Beatport, Bandcamp, Hardtunes
und SoundCloud nehmen einen 45-Minuten-'Extended Mix' an"); die zweite Welle
hat utils.exceeds_max_len in Beatport, Bandcamp, Hardtunes und Hypeddit
eingebaut, SoundCloud blieb als einziger Shop mit Laengenvergleich ohne
Obergrenze.

Absicht: Ein Upload mit dem Titel des Tracks, der laenger ist als das
2,5-fache des Spotify-Tracks bzw. Spotify + 10 Minuten (das Groessere), ist
ein Set oder Album-Stream - kein Download dieses Tracks und auch kein Gate
fuer Hypeddit. Kein errored (die Seite wurde gelesen), der naechste Kandidat
wird weiter geprueft. Ohne Spotify-Laenge oder ohne Dauerfeld bleibt alles
wie bisher.

Die Trackseiten sind Hydration-Attrappen (wie tests/test_audit_soundcloud_1204.py),
Titel und Laenge des echten Falls K04 (MORTARIUM x ANDY THE CORE - TAKE
CONTROL, 210 s).
"""

import json
import unittest
from unittest import mock

from selenium.common.exceptions import NoSuchElementException

from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops.soundcloud import SoundCloudSearch

URL = "https://soundcloud.com/hiddenhell/take-control"
URL2 = "https://soundcloud.com/hiddenhell/take-control-free-dl"
TITLE = "MORTARIUM x ANDY THE CORE - TAKE CONTROL"


def _hydration(**sound):
    data = [{"hydratable": "user", "data": {}}, {"hydratable": "sound", "data": sound}]
    return "<html><script>window.__sc_hydration = " + json.dumps(data) + ";</script></html>"


class _El:
    text = ""

    def get_attribute(self, name):
        return None


class _Driver:
    """Liefert je Adresse die hinterlegte Trackseite."""

    def __init__(self, pages):
        self._pages = dict(pages)
        self.page_source = ""
        self.gets = []

    def set_page_load_timeout(self, _s):
        pass

    def get(self, url):
        self.gets.append(url)
        self.page_source = self._pages[url]

    def find_elements(self, by, value):
        return []

    def find_element(self, by, value):
        raise NoSuchElementException(value)


class TestObergrenze(unittest.TestCase):
    def _run(self, pages, spotify_len=210):
        if not isinstance(pages, dict):
            pages = {URL: pages}
        driver = _Driver(pages)
        for p in (mock.patch.object(sc_mod, "make_firefox_driver", return_value=driver),
                  mock.patch.object(sc_mod, "safe_quit_driver", lambda d: None),
                  mock.patch.object(sc_mod.time, "sleep", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        logs = []
        sc = SoundCloudSearch(log=logs.append, spotify_len=spotify_len)
        with mock.patch.object(sc, "_search", return_value=list(pages)), \
             mock.patch.object(sc, "_parse_page", return_value=(TITLE, "Hidden Hell Records")):
            url = sc.find_download("MORTARIUM", "TAKE CONTROL", all_artists=["MORTARIUM", "Andy the Core"])
        return sc, url, logs, driver

    def test_45_minuten_upload_mit_download_ist_kein_fund(self):
        sc, url, logs, _ = self._run(_hydration(duration=2700000, downloadable=True, has_downloads_left=True))
        self.assertIsNone(url, logs)
        self.assertFalse(sc.errored)
        self.assertIsNone(sc.found_len)
        self.assertIn("SoundCloud: Upload zu lang (2700s) -> kein Download dieses Tracks", logs)
        self.assertNotIn("SoundCloud: direkter Free Download bestaetigt", logs)

    def test_45_minuten_upload_ist_auch_kein_gate_fuer_hypeddit(self):
        sc, url, logs, _ = self._run(_hydration(full_duration=2700000, downloadable=False, has_downloads_left=False,
                                                purchase_title="Free Download",
                                                purchase_url="https://hypeddit.com/hiddenhell/takecontrolset"))
        self.assertIsNone(url, logs)
        self.assertIsNone(sc.gate_url)
        self.assertFalse(sc.errored)
        self.assertFalse([z for z in logs if "Gate erkannt" in z], logs)

    def test_genau_an_der_grenze_bleibt_ein_fund(self):
        """210 s: Grenze = max(2,5 * 210, 210 + 600) = 810 s."""
        sc, url, logs, _ = self._run(_hydration(duration=810000, downloadable=True, has_downloads_left=True))
        self.assertEqual(url, URL, logs)
        self.assertEqual(sc.found_len, 810)

    def test_eine_sekunde_ueber_der_grenze_ist_kein_fund(self):
        sc, url, logs, _ = self._run(_hydration(duration=811000, downloadable=True, has_downloads_left=True))
        self.assertIsNone(url, logs)
        self.assertIn("SoundCloud: Upload zu lang (811s) -> kein Download dieses Tracks", logs)

    def test_faktor_gilt_bei_langen_tracks(self):
        """500 s: Grenze = max(1250, 1100) = 1250 s."""
        for dauer, fund in ((1250, True), (1251, False)):
            with self.subTest(dauer=dauer):
                sc, url, logs, _ = self._run(_hydration(duration=dauer * 1000, downloadable=True,
                                                        has_downloads_left=True), spotify_len=500)
                self.assertEqual(url == URL, fund, logs)

    def test_gewoehnliche_langfassung_bleibt_ein_fund(self):
        sc, url, logs, _ = self._run(_hydration(duration=420000, downloadable=True, has_downloads_left=True))
        self.assertEqual(url, URL, logs)
        self.assertEqual(sc.found_len, 420)
        self.assertFalse([z for z in logs if "zu lang" in z], logs)

    def test_ohne_spotify_laenge_wie_bisher(self):
        sc, url, logs, _ = self._run(_hydration(duration=2700000, downloadable=True, has_downloads_left=True),
                                     spotify_len=None)
        self.assertEqual(url, URL, logs)

    def test_ohne_dauerfeld_wie_bisher(self):
        sc, url, logs, _ = self._run(_hydration(downloadable=True, has_downloads_left=True))
        self.assertEqual(url, URL, logs)
        self.assertIsNone(sc.found_len)

    def test_naechster_kandidat_wird_weiter_geprueft(self):
        """Das Set zuerst, der richtige Upload danach: Fund ist der zweite."""
        sc, url, logs, driver = self._run({
            URL: _hydration(duration=2700000, downloadable=True, has_downloads_left=True),
            URL2: _hydration(duration=215000, downloadable=True, has_downloads_left=True),
        })
        self.assertEqual(url, URL2, logs)
        self.assertEqual(sc.found_len, 215)
        self.assertFalse(sc.errored)
        self.assertEqual(driver.gets, [URL, URL2])


if __name__ == "__main__":
    unittest.main()
