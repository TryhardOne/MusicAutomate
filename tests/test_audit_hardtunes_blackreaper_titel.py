"""Hardtunes/Blackreaper: Fassung und Titel-Identitaet (Audit 30.11.2026).

blackreaper.py:220: der Extended-Marker wurde per
Wortsuche (extended|full|original|long) im GANZEN Produkt-Titel samt
Artist-Segment gesucht — 'Long Ears - Hardcore (Radio Edit)' galt als
Extended, ebenso jede 'Original Mix'-Seite gegen ein nacktes Spotify-Original.
blackreaper.py:228: dieselbe Wortsuche im Spotify-Titel
machte 'Recalibrate - Original Mix', 'Full Power', 'So Long' zu "bereits
Extended" — nie upgradefaehig, still in die Skip-Liste.
Dazu: ein ANDERER Track desselben Artists
('Black' fuer 'Pitch Black', 'The Crap' fuer 'Cut The Crap', 'Deadly' fuer
'Dead') galt als Fund.
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch

BR_BASE = "https://blackreaper.nl/products/"
HT_BASE = "https://www.hardtunes.com/tunes/"


def _slug(text):
    return "-".join("".join(ch if ch.isalnum() else " " for ch in text.lower()).split())


# Shopify bettet in jede Produktseite die Varianten ein; ein Produkt ohne
# Varianten hat nur den Platzhalter (public_title null). Ohne dieses JSON
# waeren die Varianten nicht lesbar (errored), seit Blackreaper die Fassung
# auch in den Varianten sucht (01.12.2026).
_NO_VARIANTS = '<script>var meta = {"product":{"variants":[{"id":1,"public_title":null}]}};</script>'


def _blackreaper(artist, title, h1, length=210):
    """Echte find_upgrade, gemockt nur _search und requests.get. Der Link
    traegt den Produkt-Titel, damit der Vorfilter nicht entscheidet."""
    br = BlackreaperSearch()
    url = BR_BASE + _slug(h1)
    page = mock.Mock(status_code=200, text=f"<html><body>{_NO_VARIANTS}<h1>{h1}</h1></body></html>")
    page.raise_for_status = mock.Mock()
    with mock.patch.object(br, "_search", return_value=[url]), \
         mock.patch.object(br_mod.requests, "get", return_value=page):
        result = br.find_upgrade(artist, title, length)
    return br, result, url


def _hardtunes(artist, title, h1, length=420, spotify_len=210):
    ht = HardtunesSearch()
    url = HT_BASE + _slug(h1) + "/1"
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, length)):
        result = ht.find_upgrade(artist, title, spotify_len)
    return ht, result, url


class TestBlackreaperExtendedMarker(unittest.TestCase):
    def test_marker_wort_im_artist_namen_ist_kein_extended(self):
        """Audit 30.11.2026, blackreaper.py:220 (b): 'Long Ears'/'Original
        Gangstaz'/'Full Throttle' machten jede Seite desselben Titels zum
        Extended-Fund, sogar den Radio Edit."""
        for artist, title, h1 in (
            ("Long Ears", "Hardcore - Radio Edit", "Long Ears - Hardcore (Radio Edit)"),
            ("Original Gangstaz", "Bounce - Radio Edit", "Original Gangstaz - Bounce (Radio Edit)"),
            ("Original Gangstaz", "Bounce", "Original Gangstaz - Bounce"),
            ("Full Throttle", "Raw", "Full Throttle - Raw"),
        ):
            with self.subTest(h1=h1):
                br, result, _url = _blackreaper(artist, title, h1)
                self.assertIsNone(result)
                self.assertFalse(br.errored)

    def test_original_mix_gegen_nacktes_spotify_original_ist_kein_upgrade(self):
        """Audit 30.11.2026, blackreaper.py:220 (a): ohne Laengenpruefung galt
        'Original Mix' gegen das nackte Spotify-Original als Upgrade — der
        Track flog fuer dieselbe Fassung aus der Playlist."""
        for title, h1 in (
            ("Raise & Revolt", "Angerfist - Raise & Revolt (Original Mix)"),
            ("Raise & Revolt", "Angerfist - Raise & Revolt - Original Mix"),
            ("Schopenhauer", "Angerfist - Schopenhauer (Original Mix)"),
        ):
            with self.subTest(h1=h1):
                _br, result, _url = _blackreaper("Angerfist", title, h1)
                self.assertIsNone(result)

    def test_echte_langfassungen_bleiben_ein_fund(self):
        """Lange Mix-Art des Shops (Extended/Club) oder Radio
        Edit gegen Original Mix bleiben ein Upgrade. ('Full/Long Version'
        besteht den Titelvergleich derzeit gar nicht: clean_base_title laesst
        'full'/'long' stehen, siehe kern_wuensche.)"""
        for title, h1 in (
            ("Fire", "Angerfist - Fire (Extended Mix)"),
            ("Fire - Radio Edit", "Angerfist - Fire (Extended Mix)"),
            ("Fire - Radio Edit", "Angerfist - Fire (Original Mix)"),
            ("Fire", "Angerfist - Fire (Club Mix)"),
            ("Fire", "Angerfist - Fire - Extended Mix"),
        ):
            with self.subTest(title=title, h1=h1):
                _br, result, url = _blackreaper("Angerfist", title, h1)
                self.assertEqual(result, url)


class TestBlackreaperSpotifyIstExtended(unittest.TestCase):
    def test_titelwort_oder_original_mix_ist_nicht_bereits_extended(self):
        """Audit 30.11.2026, blackreaper.py:228: 'original'/'full'/'long'
        irgendwo im Spotify-Titel hiess "bereits Extended" — der Extended Mix
        des Shops wurde nie gefunden (Lauf-Log 'Recalibrate - Original Mix')."""
        for artist, title, h1 in (
            ("sin:port", "Recalibrate - Original Mix", "sin:port - Recalibrate (Extended Mix)"),
            ("Angerfist", "Full Power", "Angerfist - Full Power (Extended Mix)"),
            ("Angerfist", "So Long", "Angerfist - So Long (Extended Mix)"),
            ("Angerfist", "Original Sin", "Angerfist - Original Sin (Extended Mix)"),
        ):
            with self.subTest(title=title):
                _br, result, url = _blackreaper(artist, title, h1)
                self.assertEqual(result, url)

    def test_echte_langfassung_auf_spotify_bleibt_bereits_extended(self):
        for title in ("Fire - Extended Mix", "Fire (Extended Mix)", "Fire (Full Version)"):
            with self.subTest(title=title):
                _br, result, _url = _blackreaper("Angerfist", title, "Angerfist - Fire (Extended Mix)")
                self.assertIsNone(result)


class TestAndererTrackDesselbenArtists(unittest.TestCase):
    def test_verstuemmelter_basistitel_ist_kein_fund(self):
        """Audit 30.11.2026, hardtunes.py:119: clean_base_title strich
        Mix-Woerter mitten im Titel ('Pitch Black' -> 'black') — ein anderer,
        laengerer Song desselben Artists galt in beiden Shops als Fund."""
        for title, other in (
            ("Pitch Black", "Black"), ("Short Circuit", "Circuit"), ("Radio Active", "Active"),
            ("Cut Loose", "Loose"), ("Original Sin", "Sin"), ("Cutthroat", "Throat"),
            ("Cut The Crap", "The Crap"), ("Edit Me", "Me"), ("Extended Family", "Family"),
        ):
            h1 = f"Angerfist - {other} (Extended Mix)"
            with self.subTest(shop="hardtunes", title=title):
                _ht, result, _url = _hardtunes("Angerfist", title, h1)
                self.assertIsNone(result)
            with self.subTest(shop="blackreaper", title=title):
                _br, result, _url = _blackreaper("Angerfist", title, h1)
                self.assertIsNone(result)

    def test_blackreaper_schwelle_laesst_aehnliche_titel_nicht_durch(self):
        """Audit 30.11.2026, Nachtrag blackreaper.py:198: die Titel-Schwelle 80
        liess bei kurzen Titeln einen anderen Song durch ('Dead' ->
        'Deadly (Extended Mix)'); Hardtunes verlangt 92."""
        for title, other in (
            ("Fire", "Fires"), ("Fire", "Fired"), ("Rise", "Riser"), ("Burn", "Burned"),
            ("Dream", "Dreams"), ("Destroy", "Destroyer"), ("Toxic", "Toxica"), ("Dead", "Deadly"),
        ):
            with self.subTest(title=title, other=other):
                _br, result, _url = _blackreaper("Angerfist", title, f"Angerfist - {other} (Extended Mix)")
                self.assertIsNone(result)

    def test_hardtunes_fragment_titel_ist_kein_fund(self):
        """Audit 30.11.2026, Nachtrag 2 (hardtunes.py:70/77): 'Shortage' wurde
        zu 'age', Suche und Vergleich liefen mit dem Fragment — ein Track
        'Age' desselben Artists ging als Fund durch."""
        captured = []
        for title, other in (("Shortage", "Age"), ("Credit", "Cr"), ("Edited", "Ed")):
            ht = HardtunesSearch()
            h1 = f"Angerfist - {other} (Extended Mix)"
            url = HT_BASE + _slug(h1) + "/1"
            with self.subTest(title=title), \
                 mock.patch.object(ht, "_search", side_effect=lambda q, u=url: captured.append(q) or [u]), \
                 mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 420)):
                self.assertIsNone(ht.find_upgrade("Angerfist", title, 210))
        self.assertEqual(captured, ["shortage", "credit", "edited"], "Suche mit dem vollen Titel")


if __name__ == "__main__":
    unittest.main()
