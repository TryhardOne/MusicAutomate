"""Hardtunes: Titel-Treue + HTTP-Status.

Audit 2026-08-30:
- hardtunes.py:79: token_set_ratio gegen die volle H1 ("Artist -
  Titel (Extended Mix)") ist bei Token-Teilmengen immer 100 — ein
  laengerer ANDERER Song desselben Artists ("Fire Rages On" bei Suche
  nach "Fire") bestand den Titel-Check und ersetzte das Original.
- hardtunes.py:118: _search/_parse_page pruefen den
  HTTP-Status nicht — 429/503 wurde als "keine Treffer" gewertet und
  der Track landete dauerhaft in der Skip-Liste (errored blieb False).
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops.hardtunes import HardtunesSearch

URL = "https://www.hardtunes.com/tunes/12345-nightbreed-fire-rages-on"


def _find(h1, length, title="Fire (Radio Edit)"):
    ht = HardtunesSearch()
    with mock.patch.object(ht, "_search", return_value=[URL]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, length)):
        return ht.find_upgrade("Nightbreed", title, 200)


class TestTitelTreue(unittest.TestCase):
    def test_anderer_song_desselben_artists_wird_verworfen(self):
        result = _find("Nightbreed - Fire Rages On (Extended Mix)", 310)
        self.assertIsNone(result)

    def test_echte_extended_version_passiert(self):
        result = _find("Nightbreed - Fire (Extended Mix)", 310)
        self.assertEqual(result, (URL, 310))


class TestHttpStatus(unittest.TestCase):
    def test_503_setzt_errored_statt_leerer_trefferliste(self):
        ht = HardtunesSearch()
        fake = mock.Mock(status_code=503, text="<html></html>")
        fake.raise_for_status.side_effect = requests.HTTPError("503")
        with mock.patch.object(ht_mod.requests, "get", return_value=fake):
            result = ht.find_upgrade("Nightbreed", "Fire", 200)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# Mehr-Artist-Tracks (2026-09-13): "Lil Texas & Gezellige Uptempo - Self Aware"
#
# Die H1 auf Hardtunes traegt ALLE Artists ("A & B - Titel (Original Mix)").
# Der Titel-Treue-Check entfernte aber nur die Tokens des Erst-Artists aus
# dem Kandidaten — "gezellige uptempo self aware" vs "self aware" lag bei
# token_sort_ratio 53 und der echte Original Mix (2:19 vs 1:57 auf Spotify)
# wurde als "Titel passt nicht" verworfen. Der Finder reicht jetzt
# all_artists durch; Hardtunes streicht die Tokens JEDES Quell-Artists.
# ---------------------------------------------------------------------------

DUO_URL = "https://www.hardtunes.com/tunes/lil-texas-and-gezellige-uptempo-self-aware-original-mix/103765"
DUO_H1 = "Lil Texas & Gezellige Uptempo - Self Aware (Original Mix)"
DUO_ARTISTS = ["Lil Texas", "Gezellige Uptempo"]


def _find_duo(h1=DUO_H1, length=139, title="Self Aware", all_artists=DUO_ARTISTS, url=DUO_URL):
    ht = HardtunesSearch()
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, length)):
        return ht.find_upgrade("Lil Texas", title, 117, all_artists=all_artists)


class TestMehrereArtists(unittest.TestCase):
    def test_zweiter_artist_in_der_h1_verhindert_den_fund_nicht_mehr(self):
        self.assertEqual(_find_duo(), (DUO_URL, 139))

    def test_spotify_ohne_mix_angabe_gilt_als_original_mix(self):
        # Kein Mix-Suffix auf Spotify == Original Mix: der laengere
        # "Original Mix" des Shops ist ein gueltiges Upgrade.
        self.assertEqual(_find_duo(title="Self Aware"), (DUO_URL, 139))
        # ... aber nicht, wenn Spotify schon die Extended ist (Downgrade).
        self.assertIsNone(_find_duo(title="Self Aware - Extended Mix"))

    def test_anderer_song_desselben_duos_bleibt_verworfen(self):
        other = "https://www.hardtunes.com/tunes/lil-texas-and-gezellige-uptempo-self-aware-forever-original-mix/1"
        result = _find_duo(
            h1="Lil Texas & Gezellige Uptempo - Self Aware Forever (Original Mix)",
            url=other,
        )
        self.assertIsNone(result)

    def test_artist_der_nicht_im_quell_track_steht_wird_nicht_gestrichen(self):
        # Fremder Zweit-Artist auf der Shop-Seite: seine Tokens bleiben im
        # Kandidaten-Titel und druecken die Titel-Treue unter die Schwelle.
        result = _find_duo(h1="Lil Texas & Someone Else - Self Aware (Original Mix)")
        self.assertIsNone(result)

    def test_ohne_all_artists_bleibt_altes_verhalten(self):
        # Legacy-Aufruf nur mit Primary: keine Regression fuer Solo-Tracks.
        ht = HardtunesSearch()
        h1 = "Nightbreed - Fire (Extended Mix)"
        with mock.patch.object(ht, "_search", return_value=[URL]), \
             mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 310)):
            self.assertEqual(ht.find_upgrade("Nightbreed", "Fire", 200), (URL, 310))

    def test_finder_reicht_all_artists_an_hardtunes_durch(self):
        from musicautomate.core import extended_finder as ef_mod
        from musicautomate.core.extended_finder import ExtendedFinder
        from threading import Event
        finder = ExtendedFinder.__new__(ExtendedFinder)
        # Shop-Einzelschalter (25.10.2026) — bare Finder ohne __init__
        finder._bandcamp_active = True
        finder._hardtunes_active = True
        finder._blackreaper_active = True
        finder._log = lambda *a, **k: None
        finder._stop_event = Event()
        finder._save_result = lambda *a, **k: None
        seen = {}

        class _Stub:
            def __init__(self, *a, **k):
                self.not_longer_len = None
                self.errored = False

            def find_upgrade(self, artist, title, length, *, all_artists=None):
                seen[type(self).__name__] = list(all_artists or [])
                return None

        # Eigene Klasse je Shop — sonst ueberschreibt der letzte Aufruf
        # (Blackreaper) die Eintraege von Bandcamp/Hardtunes (Review 13.09.).
        class _BC(_Stub):
            pass

        class _HT(_Stub):
            pass

        class _BR(_Stub):
            pass

        with mock.patch.object(ef_mod, "BandcampSearch", _BC), \
             mock.patch.object(ef_mod, "HardtunesSearch", _HT), \
             mock.patch.object(ef_mod, "BlackreaperSearch", _BR):
            found, errored = finder._shop_search(
                "Self Aware", "Lil Texas", 117, "[1/1]", [], "x",
                all_artists=DUO_ARTISTS,
            )
        self.assertFalse(found)
        self.assertEqual(seen, {"_BC": DUO_ARTISTS, "_HT": DUO_ARTISTS, "_BR": DUO_ARTISTS})


class TestStrukturierteH1(unittest.TestCase):
    """Review 13.09.2026: Token-Strip ueber ALLE Artists frass Titel-Woerter,
    die zufaellig ein Artist-Token sind ("Uptempo Hooligan" bei Artist
    "Gezellige Uptempo") — ein ANDERER Track waere als Upgrade durchgegangen
    (Audit-Klasse 30.08.). Jetzt wird die H1 strukturiert am ersten " - "
    zerlegt: links Artist-Credit (artist_credit_matches), rechts NUR der
    Kandidaten-Titel."""

    def test_titelwort_das_ein_zweit_artist_token_ist_wird_nicht_gestrichen(self):
        url = "https://www.hardtunes.com/tunes/lil-texas-and-gezellige-uptempo-uptempo-hooligan-original-mix/1"
        ht = HardtunesSearch()
        h1 = "Lil Texas & Gezellige Uptempo - Uptempo Hooligan (Original Mix)"
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 300)):
            self.assertIsNone(ht.find_upgrade("Lil Texas", "Hooligan", 180, all_artists=DUO_ARTISTS))

    def test_wild_heart_ist_nicht_heart(self):
        url = "https://www.hardtunes.com/tunes/angerfist-and-devin-wild-wild-heart-original-mix/1"
        ht = HardtunesSearch()
        h1 = "Angerfist & Devin Wild - Wild Heart (Original Mix)"
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 300)):
            self.assertIsNone(ht.find_upgrade("Angerfist", "Heart", 180, all_artists=["Angerfist", "Devin Wild"]))

    def test_feat_credit_in_der_h1_wird_gefunden(self):
        # "ft."-Credit: clean_base_title kappte frueher die ganze H1 am "ft."
        # — mit der Zerlegung trifft das nur noch den Credit, nicht den Titel.
        h1 = "Lil Texas ft. Gezellige Uptempo - Self Aware (Original Mix)"
        self.assertEqual(_find_duo(h1=h1), (DUO_URL, 139))

    def test_gedankenstrich_als_trenner(self):
        h1 = "Lil Texas & Gezellige Uptempo \u2013 Self Aware (Original Mix)"
        self.assertEqual(_find_duo(h1=h1), (DUO_URL, 139))

    def test_h1_ohne_trenner_faellt_auf_primary_strip_zurueck(self):
        ht = HardtunesSearch()
        h1 = "Nightbreed Fire (Extended Mix)"
        with mock.patch.object(ht, "_search", return_value=[URL]), \
             mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 310)):
            self.assertEqual(ht.find_upgrade("Nightbreed", "Fire", 200, all_artists=["Nightbreed"]), (URL, 310))

    def test_fremder_credit_links_wird_verworfen(self):
        h1 = "Someone Else - Self Aware (Original Mix)"
        self.assertIsNone(_find_duo(h1=h1))

    def test_artist_gleich_titel(self):
        ht = HardtunesSearch()
        url = "https://www.hardtunes.com/tunes/fire-fire-extended-mix/1"
        h1 = "Fire - Fire (Extended Mix)"
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 310)):
            self.assertEqual(ht.find_upgrade("Fire", "Fire", 200, all_artists=["Fire"]), (url, 310))
