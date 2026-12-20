"""Mehr-Artist-Tracks in Bandcamp/Blackreaper (2026-09-13).

Anlass: "Lil Texas & Gezellige Uptempo - Self Aware" wurde auf Hardtunes
nicht gefunden (siehe test_hardtunes_matching.TestMehrereArtists). Dieselbe
Fehlerklasse steckt in den Schwester-Shops: Bandcamp/Blackreaper pruefen den
Artist-Credit der Seite ("A & B") Subset-sicher gegen NUR den Erst-Artist —
artist_names_match('Lil Texas & Gezellige Uptempo', 'Lil Texas') ist False,
weil 'gezellige uptempo' keine harmlosen Zusatz-Tokens sind. Der Finder
reicht jetzt all_artists durch; der Credit wird in seine Teile zerlegt und
gegen die ganze Quell-Liste korroboriert (utils.artist_credit_matches).

Regel: der Erst-Artist muss im Credit vorkommen UND jeder Credit-Teil muss
einem Quell-Artist entsprechen (kein fremder Artist im Credit) — Audit-
Lehre vom 30.08.2026: lieber kein Treffer als ein falscher.
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.utils import artist_credit_matches, split_artist_credit

DUO = ["Lil Texas", "Gezellige Uptempo"]


class TestSplitArtistCredit(unittest.TestCase):
    def test_trennt_gaengige_verbinder(self):
        self.assertEqual(split_artist_credit("Lil Texas & Gezellige Uptempo"), ["Lil Texas", "Gezellige Uptempo"])
        self.assertEqual(split_artist_credit("A, B and C"), ["A", "B", "C"])
        self.assertEqual(split_artist_credit("A x B"), ["A", "B"])
        self.assertEqual(split_artist_credit("A vs. B"), ["A", "B"])
        self.assertEqual(split_artist_credit("A feat. B"), ["A", "B"])
        self.assertEqual(split_artist_credit("A ft B"), ["A", "B"])

    def test_einzelner_artist_bleibt_ganz(self):
        self.assertEqual(split_artist_credit("Lil Texas"), ["Lil Texas"])
        self.assertEqual(split_artist_credit("  "), [])
        self.assertEqual(split_artist_credit(None), [])

    def test_bindestrich_und_ampersand_im_namen_bleiben_erhalten(self):
        # "Mash&Up" ohne Leerzeichen ist ein Name, kein Verbinder.
        self.assertEqual(split_artist_credit("D-Block & S-te-Fan"), ["D-Block", "S-te-Fan"])
        self.assertEqual(split_artist_credit("Mash&Up"), ["Mash&Up"])


class TestArtistCreditMatches(unittest.TestCase):
    def test_kompletter_collab_credit_passt(self):
        self.assertTrue(artist_credit_matches("Lil Texas & Gezellige Uptempo", DUO))
        self.assertTrue(artist_credit_matches("Gezellige Uptempo & Lil Texas", DUO))

    def test_nur_erst_artist_im_credit_passt(self):
        # Shop nennt nur den Haupt-Artist: wie bisher ein Match.
        self.assertTrue(artist_credit_matches("Lil Texas", DUO))

    def test_fremder_artist_im_credit_verwirft(self):
        self.assertFalse(artist_credit_matches("Lil Texas & Someone Else", DUO))

    def test_erst_artist_fehlt_verwirft(self):
        self.assertFalse(artist_credit_matches("Gezellige Uptempo", DUO))

    def test_ohne_all_artists_bleibt_strikt(self):
        # Legacy: nur Primary bekannt -> "A & B" ist weiterhin KEIN Match.
        self.assertFalse(artist_credit_matches("Lil Texas & Gezellige Uptempo", ["Lil Texas"]))
        self.assertTrue(artist_credit_matches("Lil Texas", ["Lil Texas"]))

    def test_subset_bug_bleibt_geschlossen(self):
        # 'MBK' darf 'Mbk Heem' weiterhin nicht matchen (Audit 2026-08-30).
        self.assertFalse(artist_credit_matches("Mbk Heem", ["MBK"]))

    def test_leere_eingaben(self):
        self.assertFalse(artist_credit_matches("", DUO))
        self.assertFalse(artist_credit_matches("Lil Texas", []))

    def test_verbinder_im_solo_artist_namen_wird_nicht_zerlegt(self):
        # "and"/"x"/"&" koennen Teil EINES Namens sein — der ungeteilte Credit
        # wird zuerst gegen den Erst-Artist geprueft (keine Regression fuer
        # Solo-Tracks solcher Artists).
        self.assertTrue(artist_credit_matches("Florence and the Machine", ["Florence and the Machine"]))
        self.assertTrue(artist_credit_matches("Sound x Vision", ["Sound x Vision", "Gast"]))
        self.assertTrue(artist_credit_matches("Salt & Pepper", ["Salt & Pepper"]))
        # ... aber ein fremder Zusatz-Artist neben so einem Namen bleibt eine
        # andere Collab. (Hinweis: artist_names_match toleriert per
        # token_sort_ratio>=85 einen SEHR kurzen Zusatz an einem langen Namen —
        # das ist die bestehende Fuzzy-Schwelle, nicht Teil dieser Regel.)
        self.assertFalse(artist_credit_matches("Salt & Pepper & Angerfist", ["Salt & Pepper"]))


BC_URL = "https://x.bandcamp.com/track/self-aware"


def _bandcamp(page_data, all_artists=DUO):
    bc = BandcampSearch()
    with mock.patch.object(bc, "_search", return_value=[BC_URL]), \
         mock.patch.object(bc, "_parse_page", return_value=page_data):
        return bc.find_upgrade("Lil Texas", "Self Aware", 117, all_artists=all_artists)


class TestBandcampCollab(unittest.TestCase):
    def test_collab_credit_im_h2_liefert_upgrade(self):
        result = _bandcamp({"title": "Self Aware", "artist": "Lil Texas & Gezellige Uptempo",
                            "page_artist": None, "length": 139, "mix": "Original Mix"})
        self.assertEqual(result, (BC_URL, 139))

    def test_collab_credit_als_seiten_artist_liefert_upgrade(self):
        result = _bandcamp({"title": "Self Aware", "artist": None,
                            "page_artist": "Lil Texas & Gezellige Uptempo", "length": 139, "mix": None})
        self.assertEqual(result, (BC_URL, 139))

    def test_fremder_zweit_artist_wird_verworfen(self):
        result = _bandcamp({"title": "Self Aware", "artist": "Lil Texas & Someone Else",
                            "page_artist": None, "length": 139, "mix": None})
        self.assertIsNone(result)

    def test_legacy_aufruf_ohne_all_artists(self):
        result = _bandcamp({"title": "Self Aware", "artist": "Lil Texas",
                            "page_artist": None, "length": 139, "mix": None}, all_artists=None)
        self.assertEqual(result, (BC_URL, 139))


BR_URL = "https://blackreaper.nl/products/123"


def _blackreaper(h1, all_artists=DUO, title="Self Aware"):
    br = BlackreaperSearch()
    html = f"<html><body><h1>{h1}</h1></body></html>"
    fake = mock.Mock(text=html, status_code=200)
    fake.raise_for_status = mock.Mock()
    with mock.patch.object(br, "_search", return_value=[BR_URL]), \
         mock.patch.object(br_mod.requests, "get", return_value=fake):
        return br.find_upgrade("Lil Texas", title, 117, all_artists=all_artists)


class TestBlackreaperCollab(unittest.TestCase):
    def test_collab_segment_im_produkt_titel_wird_erkannt(self):
        self.assertEqual(_blackreaper("Lil Texas & Gezellige Uptempo - Self Aware (Extended Mix)"), BR_URL)

    def test_fremder_zweit_artist_wird_verworfen(self):
        self.assertIsNone(_blackreaper("Lil Texas & Someone Else - Self Aware (Extended Mix)"))

    def test_legacy_aufruf_ohne_all_artists(self):
        self.assertEqual(_blackreaper("Lil Texas - Self Aware (Extended Mix)", all_artists=None), BR_URL)
        self.assertIsNone(_blackreaper("Lil Texas & Gezellige Uptempo - Self Aware (Extended Mix)", all_artists=None))


class TestFinderReichtAllArtistsAnSoundcloudUndHypedditDurch(unittest.TestCase):
    """Review 2026-11: SoundCloud/Hypeddit bekamen nur den Erst-Artist —
    Collab-Uploads ("Benefice & Enfor - Halloween") wurden verpasst."""

    def test_process_track_uebergibt_all_artists(self):
        from threading import Event, Lock
        from musicautomate.core import extended_finder as ef_mod
        from musicautomate.core.extended_finder import ExtendedFinder

        finder = ExtendedFinder.__new__(ExtendedFinder)
        finder._stop_event = Event()
        finder._log = lambda *a, **k: None
        finder._notify_state = lambda *a, **k: None
        finder._library_dup_ids = {}
        finder._no_replacement_ids = set()
        finder._found_ids = set()
        finder._spotify_active = False
        finder._soundcloud_active = True
        finder._hypeddit_active = True
        finder._beatport_active = False
        finder._bandcamp_active = False
        finder._hardtunes_active = False
        finder._blackreaper_active = False
        # Kein Schreiben in die Skip-Liste (das fruehere Flag
        # _incomplete_sources gibt es seit dem Quellen-Satz der Skip-Liste
        # vom 01.12.2026 nicht mehr).
        finder._no_replacement_lock = Lock()
        finder._save_no_match = False
        seen = {}

        class _SC:
            def __init__(self, *a, **k):
                self.errored = False
                self.gate_url = None

            def find_download(self, artist, title, *, all_artists=None):
                seen["sc"] = (artist, list(all_artists or []))
                return None

        class _HYP:
            def __init__(self, *a, **k):
                self.errored = False

            def resolve_gate_url(self, url, *a, **kw):
                return None

            def find_track_url(self, artist, title, *, all_artists=None):
                seen["hyp"] = (artist, list(all_artists or []))
                return None

        track = {"id": "tid", "name": "Halloween", "duration_ms": 180000,
                 "artists": [{"name": "Benefice"}, {"name": "Enfor"}]}
        with mock.patch.object(ef_mod, "SoundCloudSearch", _SC), \
             mock.patch.object(ef_mod, "HypedditSearch", _HYP):
            finder._process_track(None, "pl", track, 1, 1)
        self.assertEqual(seen, {
            "sc": ("Benefice", ["Benefice", "Enfor"]),
            "hyp": ("Benefice", ["Benefice", "Enfor"]),
        })


if __name__ == "__main__":
    unittest.main()
