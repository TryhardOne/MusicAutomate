"""Blackreaper: Titel/Artist strukturiert aus dem Produkt-Titel matchen.

Audit 2026-08-30: Titel- und Artist-Check liefen per
token_set_ratio gegen normalize(page_text) — den KOMPLETTEN Seitentext
inkl. Navigation und 'Related products'. Sobald die Tokens irgendwo auf
der Seite vorkamen, war der Score 100: die Produktseite eines ANDEREN
Tracks (der den gesuchten Titel nur in der Related-Spalte listet) galt
als Extended-Fund, und der Finder entfernte das Original aus der
Playlist.
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch

URL = "https://blackreaper.nl/products/123"


def _page(h1, extra=""):
    return f"<html><body><h1>{h1}</h1><div>Related products: {extra}</div></body></html>"


def _find(html, artist="Artist A", title="Paranoia"):
    br = BlackreaperSearch()
    fake = mock.Mock(text=html, status_code=200)
    fake.raise_for_status = mock.Mock()
    with mock.patch.object(br, "_search", return_value=[URL]), \
         mock.patch.object(br_mod.requests, "get", return_value=fake):
        return br.find_upgrade(artist, title, 200)


class TestStrukturiertesMatching(unittest.TestCase):
    def test_fremdes_produkt_mit_titel_in_related_wird_verworfen(self):
        html = _page("Artist A - Nightfall (Extended Mix)", extra="Paranoia")
        self.assertIsNone(_find(html))

    def test_fremder_artist_mit_gleichem_titel_wird_verworfen(self):
        html = _page("Mbk Heem - Paranoia (Extended Mix)")
        self.assertIsNone(_find(html, artist="MBK"))

    def test_passendes_extended_produkt_wird_gefunden(self):
        html = _page("Artist A - Paranoia (Extended Mix)")
        self.assertEqual(_find(html), URL)


if __name__ == "__main__":
    unittest.main()
