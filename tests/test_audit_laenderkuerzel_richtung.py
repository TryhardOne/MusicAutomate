"""Audit 04.12.2026, vierte Welle, Paket lk: Laenderkuerzel am Artistnamen
in den Shops mit frei geschriebenen Namen (SoundCloud, Hypeddit, Bandcamp,
Hardtunes, Blackreaper).

Anlass: zwei Faelle aus dem Audit.
Hypeddit wertete das Gate 'dBL (UK) - Faith' als "Exakter Match" fuer
Spotify 'DBL - Faith'; Hardtunes nahm 'dBL (UK) - Faith (Extended Mix)' als
Fund. Laut Spotify sind 'DBL' und 'dBL (UK)' zwei verschiedene Acts (SP-01).
Ein Fund entfernt den Track aus der Playlist.

Ursache: artist_names_match (und artist_credit_matches, das es ruft) liess
ein Laenderkuerzel, das nur auf EINER Seite steht, in beide Richtungen
fallen. Nur der Spotify-Schritt (strict_country) und Beatport (Anker-Regel)
waren geschuetzt.

Absicht (Entscheidung, Richtungsregel): Kuerzel NUR am
Shop-Namen = anderer Act, kein Match; Kuerzel NUR am Spotify-Namen =
derselbe Act ('Rein' fuer Spotify 'Rein (NL)', echt auf SoundCloud);
Kuerzel auf beiden Seiten: gleich = Match, verschieden = kein Match. Die
Richtung haengt am Schalter spotify_first von artist_names_match (der
ERSTE Name ist der Spotify-Name); artist_credit_matches(credit, src)
nimmt src immer als Spotify-Seite.
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.hypeddit import HypedditSearch, _gate_match_pass, _strip_proven_guests
from musicautomate.shops.soundcloud import SoundCloudSearch
from musicautomate.shops.utils import (
    artist_credit_matches, artist_names_match, remix_status_matches, same_version,
)


# ---------------------------------------------------------------- Kern

class TestKernRichtung(unittest.TestCase):
    """utils: die Richtung steckt an EINER Stelle (spotify_first)."""

    def test_kuerzel_nur_am_shop_namen_ist_anderer_act(self):
        self.assertFalse(artist_names_match("DBL", "dBL (UK)", spotify_first=True))
        self.assertFalse(artist_names_match("Rein", "Rein (NL)", spotify_first=True))
        self.assertFalse(artist_names_match("Miss K8", "Miss K8 UA", spotify_first=True))

    def test_kuerzel_nur_am_spotify_namen_ist_derselbe_act(self):
        self.assertTrue(artist_names_match("Rein (NL)", "Rein", spotify_first=True))
        self.assertTrue(artist_names_match("DubVibe (HU)", "DubVibe", spotify_first=True))

    def test_kuerzel_beidseitig(self):
        self.assertTrue(artist_names_match("Rein (NL)", "Rein (NL)", spotify_first=True))
        self.assertTrue(artist_names_match("dBL (UK)", "dBL UK", spotify_first=True))
        self.assertFalse(artist_names_match("Rein (UK)", "Rein (US)", spotify_first=True))

    def test_eckige_klammer_ist_dasselbe_kuerzel(self):
        """Echter Fall SoundCloud K10: 'Rein [NL]' neben 'Rein (NL)'."""
        self.assertTrue(artist_names_match("Rein (NL)", "Rein [NL]", spotify_first=True))
        self.assertTrue(artist_credit_matches("Rein [NL]", ["Rein (NL)"]))
        self.assertFalse(artist_credit_matches("Rein [NL]", ["Rein"]))

    def test_ohne_schalter_bleibt_der_standard_ungerichtet(self):
        """Library, Downloader, Genre und Beatport rufen ohne Schalter."""
        self.assertTrue(artist_names_match("DBL", "dBL (UK)"))
        self.assertTrue(artist_names_match("dBL (UK)", "DBL"))

    def test_andere_harmlos_regeln_bleiben(self):
        for sp, shop in (("The Straikerz", "Straikerz"), ("Straikerz", "The Straikerz"),
                         ("Dj Mad Dog", "Mad Dog"), ("Mad Dog", "Dj Mad Dog"),
                         ("Kölsch", "Koelsch"), ("Restricted", "itsrestricted"),
                         ("Blastoyz", "Blastoys")):
            with self.subTest(sp=sp, shop=shop):
                self.assertTrue(artist_names_match(sp, shop, spotify_first=True))

    def test_credit_richtung(self):
        self.assertFalse(artist_credit_matches("dBL (UK)", ["DBL"]))
        self.assertTrue(artist_credit_matches("Rein", ["Rein (NL)"]))
        self.assertTrue(artist_credit_matches("Rein (NL)", ["Rein (NL)"]))
        self.assertFalse(artist_credit_matches("Rein (US)", ["Rein (UK)"]))
        # Mehrere Artists: Kuerzel an einem von zwei Namen.
        self.assertFalse(artist_credit_matches("T78 & dBL (UK)", ["T78", "DBL"]))
        self.assertFalse(artist_credit_matches("dBL (UK) & T78", ["DBL", "T78"]))
        self.assertTrue(artist_credit_matches("J72 & Rein", ["Rein (NL)", "J72"]))
        self.assertTrue(artist_credit_matches("Rein (NL) & J72", ["Rein (NL)", "J72"]))
        # Ein Credit MIT Verbinder, der ungeteilt dem Erst-Artist entspricht.
        self.assertFalse(artist_credit_matches("Above & Beyond (NL)", ["Above & Beyond"]))
        self.assertTrue(artist_credit_matches("Above & Beyond", ["Above & Beyond (NL)"]))


# ---------------------------------------------------------------- Hypeddit

def _hy(artist, title, gates, all_artists=None, spotify_len=223):
    h = HypedditSearch(log=lambda *_: None, spotify_len=spotify_len)
    with mock.patch.object(h, "search", return_value=gates):
        return h.find_track_url(artist, title, all_artists=all_artists or [artist])


def _gate(artist, title, url="https://hypeddit.com/x/faith", duration=306, gtitle=None):
    return {"artist": artist, "title": gtitle or title, "duration": duration, "hypeddit_url": url}


class TestHypeddit(unittest.TestCase):
    def test_a_dbl_faith_gate_fall(self):
        """Fall: Gate {'artist': 'dBL (UK)', 'title': 'Faith', 306 s}."""
        for spl in (223, None):
            with self.subTest(spotify_len=spl):
                self.assertIsNone(_hy("DBL", "Faith", [_gate("dBL (UK)", "Faith")], spotify_len=spl))
        self.assertIsNone(_gate_match_pass("dBL (UK)", "Faith", "DBL", "Faith"))

    def test_b_rein_ohne_kuerzel_im_gate(self):
        url = _hy("Rein (NL)", "NrG", [_gate("Rein", "NrG", url="https://hypeddit.com/rein/nrg")])
        self.assertEqual(url, "https://hypeddit.com/rein/nrg")

    def test_c_beidseitig(self):
        url = _hy("Rein (NL)", "NrG", [_gate("Rein (NL)", "NrG", url="https://hypeddit.com/reinnl/nrg")])
        self.assertEqual(url, "https://hypeddit.com/reinnl/nrg")
        url = _hy("Rein (NL)", "NrG", [_gate("Rein [NL]", "NrG", url="https://hypeddit.com/reinnl/nrg")])
        self.assertEqual(url, "https://hypeddit.com/reinnl/nrg")

    def test_d_verschiedene_kuerzel(self):
        self.assertIsNone(_hy("Rein (UK)", "NrG", [_gate("Rein (US)", "NrG")]))

    def test_e_mehrere_artists(self):
        self.assertIsNone(_hy("T78", "Faith", [_gate("T78 & dBL (UK)", "Faith")], all_artists=["T78", "DBL"]))
        # Collab-Credit im Gate-Titel (Pass 2b).
        self.assertIsNone(_hy("T78", "Faith", [_gate("Some Label", "", gtitle="T78 & dBL (UK) - Faith")],
                              all_artists=["T78", "DBL"]))
        # Gast im Gate-Titel, der nur ueber das Kuerzel passt.
        self.assertIsNone(_hy("T78", "Faith", [_gate("T78", "", gtitle="Faith (feat. dBL UK)")],
                              all_artists=["T78", "DBL"]))
        url = _hy("J72", "NrG", [_gate("J72 & Rein", "NrG", url="https://hypeddit.com/j72/nrg")],
                  all_artists=["J72", "Rein (NL)"])
        self.assertEqual(url, "https://hypeddit.com/j72/nrg")

    def test_e_gast_im_spotify_titel(self):
        """Gast im Spotify-Titel gegen den Gate-Credit (_strip_proven_guests
        mit known_is_spotify=False): das Kuerzel steht nur am Gate."""
        self.assertIsNone(_hy("T78", "Faith (feat. DBL)", [_gate("T78 & dBL (UK)", "Faith")], all_artists=["T78"]))
        url = _hy("J72", "NrG (feat. Rein NL)", [_gate("J72 & Rein", "NrG", url="https://hypeddit.com/j72/nrg")],
                  all_artists=["J72"])
        self.assertEqual(url, "https://hypeddit.com/j72/nrg")

    def test_e_gast_im_gate_titel_bleibt_belegt(self):
        url = _hy("J72", "NrG", [_gate("J72", "", gtitle="NrG (feat. Rein)", url="https://hypeddit.com/j72/nrg")],
                  all_artists=["J72", "Rein (NL)"])
        self.assertEqual(url, "https://hypeddit.com/j72/nrg")


# ---------------------------------------------------------------- Hardtunes

def _ht(artist, title, length, h1, h1_len, all_artists=None):
    ht = HardtunesSearch(log=lambda *_: None)
    slug = "".join(ch if ch.isalnum() else "-" for ch in h1.lower()).strip("-")
    url = f"https://www.hardtunes.com/tunes/{slug}/9000"

    def search(q):
        ht._next_search_url = None
        return [url]

    with mock.patch.object(ht, "_search", side_effect=search), \
         mock.patch.object(ht, "_parse_page", side_effect=lambda u, q="": (h1, h1, h1_len)):
        res = ht.find_upgrade(artist, title, length, all_artists=all_artists or [artist])
    return res[1] if res else None


class TestHardtunes(unittest.TestCase):
    def test_a_dbl_faith_gate_fall(self):
        """Fall: 'dBL (UK) - Faith (Extended Mix)' 302 s fuer DBL 223 s."""
        self.assertIsNone(_ht("DBL", "Faith", 223, "dBL (UK) - Faith (Extended Mix)", 302))

    def test_b_rein_ohne_kuerzel(self):
        """Gegenfall: 'Rein - The Pulse (Extended Mix)' fuer 'Rein (NL)' bleibt Fund."""
        self.assertEqual(_ht("Rein (NL)", "The Pulse", 200, "Rein - The Pulse (Extended Mix)", 300), 300)

    def test_c_beidseitig(self):
        self.assertEqual(_ht("Rein (NL)", "The Pulse", 200, "Rein (NL) - The Pulse (Extended Mix)", 300), 300)

    def test_d_verschiedene_kuerzel(self):
        self.assertIsNone(_ht("Rein (UK)", "The Pulse", 200, "Rein (US) - The Pulse (Extended Mix)", 300))

    def test_e_mehrere_artists(self):
        self.assertIsNone(_ht("T78", "Faith", 223, "T78 & dBL (UK) - Faith (Extended Mix)", 302,
                              all_artists=["T78", "DBL"]))
        self.assertEqual(_ht("J72", "NrG", 200, "J72 & Rein - NrG (Extended Mix)", 300,
                             all_artists=["J72", "Rein (NL)"]), 300)


# ---------------------------------------------------------------- Bandcamp

BC_URL = "https://x.bandcamp.com/track/faith"


def _bc(artist, title, length, page, all_artists=None):
    bc = BandcampSearch(log=lambda *_: None)
    data = {"title": title, "artist": None, "page_artist": None, "length": 400, "mix": None}
    data.update(page)
    with mock.patch.object(bc, "_search", return_value=[BC_URL]), \
         mock.patch.object(bc, "_parse_page", return_value=data):
        return bc.find_upgrade(artist, title, length, all_artists=all_artists or [artist])


class TestBandcamp(unittest.TestCase):
    def test_a_dbl_faith(self):
        self.assertIsNone(_bc("DBL", "Faith", 223, {"artist": "dBL (UK)"}))
        self.assertIsNone(_bc("DBL", "Faith", 223, {"page_artist": "dBL (UK)"}))

    def test_b_rein_ohne_kuerzel(self):
        self.assertEqual(_bc("Rein (NL)", "NrG", 200, {"artist": "Rein"}), (BC_URL, 400))

    def test_c_beidseitig(self):
        self.assertEqual(_bc("Rein (NL)", "NrG", 200, {"page_artist": "Rein (NL)"}), (BC_URL, 400))

    def test_d_verschiedene_kuerzel(self):
        self.assertIsNone(_bc("Rein (UK)", "NrG", 200, {"artist": "Rein (US)"}))

    def test_e_mehrere_artists(self):
        self.assertIsNone(_bc("T78", "Faith", 223, {"artist": "T78 & dBL (UK)"}, all_artists=["T78", "DBL"]))
        self.assertEqual(_bc("J72", "NrG", 200, {"artist": "J72 & Rein"}, all_artists=["J72", "Rein (NL)"]),
                         (BC_URL, 400))


# ---------------------------------------------------------------- Blackreaper

BR_URL = "https://blackreaper.nl/products/123"


def _br(artist, title, h1, all_artists=None):
    br = BlackreaperSearch(log=lambda *_: None)
    fake = mock.Mock(text=f"<html><body><h1>{h1}</h1></body></html>", status_code=200)
    fake.raise_for_status = mock.Mock()
    with mock.patch.object(br, "_search", return_value=[BR_URL]), \
         mock.patch.object(br_mod.requests, "get", return_value=fake):
        return br.find_upgrade(artist, title, 200, all_artists=all_artists or [artist])


class TestBlackreaper(unittest.TestCase):
    def test_a_dbl_faith(self):
        self.assertIsNone(_br("DBL", "Faith", "dBL (UK) - Faith (Extended Mix)"))

    def test_b_rein_ohne_kuerzel(self):
        self.assertEqual(_br("Rein (NL)", "NrG", "Rein - NrG (Extended Mix)"), BR_URL)

    def test_c_beidseitig(self):
        self.assertEqual(_br("Rein (NL)", "NrG", "Rein (NL) - NrG (Extended Mix)"), BR_URL)

    def test_d_verschiedene_kuerzel(self):
        self.assertIsNone(_br("Rein (UK)", "NrG", "Rein (US) - NrG (Extended Mix)"))

    def test_e_mehrere_artists(self):
        self.assertIsNone(_br("T78", "Faith", "T78 & dBL (UK) - Faith (Extended Mix)", all_artists=["T78", "DBL"]))
        self.assertEqual(_br("J72", "NrG", "J72 & Rein - NrG (Extended Mix)", all_artists=["J72", "Rein (NL)"]),
                         BR_URL)


# ---------------------------------------------------------------- SoundCloud

SC_URL = "https://soundcloud.com/someone/faith"


def _sc(artist, title, sc_title, sc_artist, all_artists=None):
    sc = SoundCloudSearch(log=lambda *_: None)
    with mock.patch.object(sc, "_search", return_value=[SC_URL]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, sc_artist)), \
         mock.patch.object(sc, "_check_download", return_value=SC_URL):
        return sc.find_download(artist, title, all_artists=all_artists or [artist])


class TestSoundCloud(unittest.TestCase):
    def test_a_dbl_faith(self):
        # Uploader mit Kuerzel, Titel ohne Artist.
        self.assertIsNone(_sc("DBL", "Faith", "Faith (Extended Mix)", "dBL (UK)"))
        # Artist-Segment im Titel mit Kuerzel, Uploader ein Label.
        self.assertIsNone(_sc("DBL", "Faith", "dBL (UK) - Faith (Extended Mix)", "Some Label"))
        self.assertIsNone(_sc("DBL", "Faith", "Faith - dBL (UK)", "Some Label"))

    def test_b_rein_ohne_kuerzel(self):
        """Echter Fall K10: Upload 'J72 & Rein - NrG' fuer Spotify 'Rein (NL)'."""
        self.assertEqual(_sc("Rein (NL)", "NrG", "Rein - NrG", "Some Label"), SC_URL)
        self.assertEqual(_sc("Rein (NL)", "NrG", "NrG", "Rein"), SC_URL)
        self.assertEqual(_sc("J72", "NrG", "J72 & Rein - NrG", "Some Label", all_artists=["J72", "Rein (NL)"]),
                         SC_URL)

    def test_c_beidseitig(self):
        self.assertEqual(_sc("Rein (NL)", "NrG", "NrG", "Rein (NL)"), SC_URL)
        self.assertEqual(_sc("Rein (NL)", "NrG", "Rein [NL] - NrG", "Some Label"), SC_URL)

    def test_d_verschiedene_kuerzel(self):
        self.assertIsNone(_sc("Rein (UK)", "NrG", "NrG", "Rein (US)"))
        self.assertIsNone(_sc("Rein (UK)", "NrG", "Rein (US) - NrG", "Some Label"))

    def test_e_mehrere_artists(self):
        self.assertIsNone(_sc("T78", "Faith", "T78 & dBL (UK) - Faith", "Some Label", all_artists=["T78", "DBL"]))
        # Uploader ist der Co-Artist mit Kuerzel.
        self.assertIsNone(_sc("T78", "Faith", "Faith", "dBL (UK)", all_artists=["T78", "DBL"]))


# ---------------------------------------------------------------- Nachtraege lk (vierte Welle)

class TestSoundCloudSegment(unittest.TestCase):
    """Anlass: 'Faith - dBL (UK)' mit Uploader 'DBL' war
    ein Fund fuer Spotify 'DBL - Faith' (echtes Format 'Titel - ARTIST (NL)'
    in der Aufzeichnung K10). Ursache: _artist_or_mix_segment entfernte die
    Kuerzel-Klammer, BEVOR es das Segment als Artist pruefte; 'dBL (UK)'
    galt als reines Artist-Segment 'dBL'. Absicht: die Kuerzel-Klammer
    bleibt fuer den Artist-Vergleich stehen, die Richtungsregel greift."""

    def test_kuerzel_im_segment_hinter_dem_titel_ist_fremd(self):
        self.assertIsNone(_sc("DBL", "Faith", "Faith - dBL (UK)", "DBL"))
        self.assertIsNone(_sc("DBL", "Faith", "Faith - dBL [UK]", "DBL"))
        self.assertIsNone(_sc("DBL", "Faith (Extended Mix)", "Faith (Extended Mix) - dBL (UK)", "DBL"))
        self.assertIsNone(_sc("T78", "Faith", "Faith - T78 & dBL (UK)", "T78", all_artists=["T78", "DBL"]))

    def test_kuerzel_am_spotify_namen_bleibt_fund(self):
        self.assertEqual(_sc("Rein (NL)", "NrG", "NrG - Rein (NL)", "Rein (NL)"), SC_URL)
        self.assertEqual(_sc("Rein (NL)", "NrG", "NrG - Rein [NL]", "Rein"), SC_URL)
        self.assertEqual(_sc("Rein (NL)", "NrG", "NrG - Rein", "Rein"), SC_URL)
        self.assertEqual(_sc("J72", "NrG", "NrG - J72 & Rein (NL)", "J72", all_artists=["J72", "Rein (NL)"]),
                         SC_URL)

    def test_aufrufstellen_gerichtet(self):
        """_is_artist_segment und
        _strip_artist_from_title waren durch keinen Test gegen ein
        Zurueckdrehen der Richtung geschuetzt."""
        sc = SoundCloudSearch(log=lambda *_: None)
        self.assertFalse(SoundCloudSearch._is_artist_segment("dBL (UK)", "DBL", ["DBL"]))
        self.assertTrue(SoundCloudSearch._is_artist_segment("Rein", "Rein (NL)", ["Rein (NL)"]))
        self.assertEqual(sc._strip_artist_from_title("dBL (UK) - Faith", "DBL", ["DBL"]), "dBL (UK) - Faith")
        self.assertEqual(sc._strip_artist_from_title("Rein - NrG", "Rein (NL)", ["Rein (NL)"]), "NrG")


class TestHypedditGast(unittest.TestCase):
    """_strip_proven_guests im Zweig
    known_is_spotify=False (Gast im Spotify-Titel gegen den Gate-Credit) war
    nicht geschuetzt. Im Ganzen (find_track_url) faengt die gerichtete
    Collab-Pruefung danach denselben Fall; deshalb hier die Funktion selbst."""

    def test_gast_ohne_kuerzel_gegen_gate_credit_mit_kuerzel(self):
        self.assertIsNone(_strip_proven_guests("Faith (feat. Foo)", ["Foo (UK)"], known_is_spotify=False))
        self.assertIsNone(_hy("T78", "Faith (feat. Foo)", [_gate("T78 & Foo (UK)", "Faith")], all_artists=["T78"]))

    def test_gast_mit_kuerzel_gegen_gate_credit_ohne_kuerzel(self):
        self.assertEqual(_strip_proven_guests("Faith (feat. Foo UK)", ["Foo"], known_is_spotify=False),
                         ("Faith ", ["Foo UK"]))
        # Andere Richtung (Gast im Gate-Titel gegen Spotify-Artists).
        self.assertIsNone(_strip_proven_guests("Faith (feat. Foo UK)", ["Foo"], known_is_spotify=True))


class TestBandcampTrackCredit(unittest.TestCase):
    """Seite 'DBL', Track-Credit 'by dBL (UK)' (h2 leer)
    war ein Fund fuer Spotify 'DBL'. Ursache: bandcamp.py hob die
    Fremd-Sperre auf, weil 'dBL (UK)' und der Seiten-Inhaber 'DBL'
    ungerichtet als gleich galten. Absicht: zwei Shop-Namen sind nur mit
    gleichem Kuerzel derselbe Act; ein Track-Credit mit eigenem Kuerzel
    muss selbst zum Spotify-Artist passen."""

    def test_track_credit_mit_kuerzel_auf_seite_ohne(self):
        self.assertIsNone(_bc("DBL", "Faith", 223, {"page_artist": "DBL", "track_artist": "dBL (UK)"}))
        self.assertIsNone(_bc("DBL", "Faith", 223, {"page_artist": "DBL", "track_artist": "dBL [UK]"}))

    def test_passende_credits_bleiben(self):
        self.assertEqual(_bc("Rein (NL)", "NrG", 200, {"page_artist": "Rein (NL)", "track_artist": "Rein"}),
                         (BC_URL, 400))
        self.assertEqual(_bc("Rein (NL)", "NrG", 200, {"page_artist": "Rein (NL)", "track_artist": "Rein [NL]"}),
                         (BC_URL, 400))
        self.assertEqual(_bc("DBL", "Faith", 223, {"page_artist": "DBL", "track_artist": "DBL"}), (BC_URL, 400))


class TestRemixer(unittest.TestCase):
    """Spotify 'Faith - DBL Remix' gegen den Shop-Titel
    'Faith (dBL UK Remix)' war in Hardtunes, SoundCloud und Bandcamp ein Fund.
    Ursache: _remixers_match verglich die Remixer-Namen ungerichtet. Absicht:
    der Remixer ist ein Artist-Name; ausser bei Beatport (eigene Regel,
    unveraendert) gilt die Richtungsregel mit der Spotify-Seite zuerst."""

    def test_kern(self):
        for mode in ("hardtunes", "soundcloud", "bandcamp", "blackreaper"):
            with self.subTest(mode=mode):
                self.assertFalse(remix_status_matches("Faith - DBL Remix", "X - Faith (dBL UK Remix)", mode))
                self.assertTrue(remix_status_matches("Faith - Rein NL Remix", "X - Faith (Rein Remix)", mode))
                self.assertTrue(remix_status_matches("Faith - Rein NL Remix", "X - Faith (Rein NL Remix)", mode))
                self.assertFalse(remix_status_matches("Faith - Rein NL Remix", "X - Faith (Rein US Remix)", mode))
                self.assertTrue(remix_status_matches("Faith - Rein (NL) Remix", "X - Faith (Rein Remix)", mode))
        # Beatport: eigene Regel, unveraendert ungerichtet.
        self.assertTrue(remix_status_matches("Faith - DBL Remix", "dBL UK Remix", "beatport"))
        self.assertFalse(same_version("Faith - DBL Remix", "Faith (dBL UK Remix)", spotify_first=True))
        self.assertFalse(same_version("Faith (DBL Edit)", "Faith (dBL UK Extended Mix)", spotify_first=True))
        self.assertTrue(same_version("Faith - Rein NL Remix", "Faith (Rein Remix)", spotify_first=True))
        self.assertTrue(same_version("Faith (Rein NL Edit)", "Faith (Rein Extended Mix)", spotify_first=True))
        # Ohne Schalter (Beatport, Spotify-Schritt) wie bisher.
        self.assertTrue(same_version("Faith - DBL Remix", "Faith (dBL UK Remix)"))

    def test_shops(self):
        # 'dBL UK' wie Hardtunes/SoundCloud/Bandcamp es schreiben; die
        # Klammer-Formen ('dBL (UK) Remix') verwerfen alle vier Shops schon
        # ueber das abgeloeste '(UK)' (Fassungs-/Titelpruefung).
        for shop_title in ("Faith (dBL UK Remix)", "Faith (dBL (UK) Remix)", "Faith [dBL (UK) Remix]",
                           "Faith - dBL (UK) Remix"):
            with self.subTest(shop_title=shop_title):
                self.assertIsNone(_ht("X", "Faith - DBL Remix", 223, f"X - {shop_title}", 302))
                self.assertIsNone(_sc("X", "Faith - DBL Remix", f"X - {shop_title}", "X"))
                self.assertIsNone(_bc("X", "Faith - DBL Remix", 223, {"artist": "X", "title": shop_title}))
                self.assertIsNone(_br("X", "Faith - DBL Remix", f"X - {shop_title} (Extended Mix)"))
        # Kuerzel nur am Spotify-Remixer: derselbe Remixer, Fund bleibt.
        self.assertEqual(_ht("X", "Faith - Rein NL Remix", 223, "X - Faith (Rein Remix)", 302), 302)
        self.assertEqual(_sc("X", "Faith - Rein NL Remix", "X - Faith (Rein Remix)", "X"), SC_URL)
        self.assertEqual(_bc("X", "Faith - Rein NL Remix", 223, {"artist": "X", "title": "Faith (Rein Remix)"}),
                         (BC_URL, 400))
        self.assertEqual(_br("X", "Faith - Rein NL Remix", "X - Faith (Rein Remix) (Extended Mix)"), BR_URL)
        # Ungleiche Kuerzel: kein Fund.
        self.assertIsNone(_ht("X", "Faith - Rein NL Remix", 223, "X - Faith (Rein US Remix)", 302))

    def test_shops_fassungsname(self):
        """Fassungs-Name ('DBL Edit' -> 'dBL UK Extended Mix'): kein Remix,
        remix_status_matches greift nicht. Heute verwirft ihn in allen vier
        Shops schon der Basistitel ('faith dbl uk extended'); same_version
        mit spotify_first ist die zweite Sperre (im Kern geprueft)."""
        self.assertIsNone(_ht("X", "Faith (DBL Edit)", 223, "X - Faith (dBL UK Extended Mix)", 302))
        self.assertIsNone(_sc("X", "Faith (DBL Edit)", "X - Faith (dBL UK Extended Mix)", "X"))
        self.assertIsNone(_bc("X", "Faith (DBL Edit)", 223, {"artist": "X", "title": "Faith (dBL UK Extended Mix)"}))
        self.assertIsNone(_br("X", "Faith (DBL Edit)", "X - Faith (dBL UK Extended Mix)"))
        # Gegenprobe ohne Kuerzel: derselbe Weg ist ein Fund.
        self.assertEqual(_ht("X", "Faith (DBL Edit)", 223, "X - Faith (DBL Extended Mix)", 302), 302)
        self.assertEqual(_sc("X", "Faith (DBL Edit)", "X - Faith (DBL Extended Mix)", "X"), SC_URL)
        self.assertEqual(_bc("X", "Faith (DBL Edit)", 223, {"artist": "X", "title": "Faith (DBL Extended Mix)"}),
                         (BC_URL, 400))
        self.assertEqual(_br("X", "Faith (DBL Edit)", "X - Faith (DBL Extended Mix)"), BR_URL)


if __name__ == "__main__":
    unittest.main()
