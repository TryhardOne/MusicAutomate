"""Hardtunes/Blackreaper: Nachtraege zum Audit-Stand
(Audit 30.11.2026, Gegenpruefung 01.12.2026).

- Bot-Marker im <title> der Suchseite griffen auch, wenn nur die
Suchanfrage das Marker-Wort trug ('Access Denied').
- ein nackter Spotify-Titel, der auf radio/cut/single endet, galt
als Radio Edit — der Original Mix derselben Fassung war ein "Upgrade".
- Bot-Seiten mit <h1> bzw. als Tunes-Seite liefen als "passt
nicht" ohne errored.
- Sped-Up-/Nightcore-/Slowed-Fassungen galten als Upgrade.
- ein Player-'0:00' vor der Dauer ergab "nicht laenger".
- Spotify 'Club Mix' gegen 'Extended Club Mix' galt als "bereits
Extended".
- Hardtunes-Vorfilter verwarf 'The One (feat. MC Nolz)'.
- '&' gegen 'and' scheiterte an der Titelschwelle 92.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch

BR_BASE = "https://blackreaper.nl/products/"
HT_BASE = "https://www.hardtunes.com/tunes/"


def _slug(text):
    return "-".join("".join(ch if ch.isalnum() else " " for ch in text.lower()).split())


def _response(text, status=200):
    fake = mock.Mock(status_code=status, text=text)
    if status >= 400:
        fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    else:
        fake.raise_for_status = mock.Mock()
    return fake


# Shopify bettet in jede Produktseite die Varianten ein; ein Produkt ohne
# Varianten hat nur den Platzhalter (public_title null). Ohne dieses JSON
# waeren die Varianten nicht lesbar (errored), seit Blackreaper die Fassung
# auch in den Varianten sucht (01.12.2026).
_NO_VARIANTS = '<script>var meta = {"product":{"variants":[{"id":1,"public_title":null}]}};</script>'


def _blackreaper(artist, title, h1):
    br = BlackreaperSearch()
    url = BR_BASE + _slug(h1)
    with mock.patch.object(br, "_search", return_value=[url]), \
         mock.patch.object(br_mod.requests, "get", return_value=_response(f"<html><body>{_NO_VARIANTS}<h1>{h1}</h1></body></html>")):
        result = br.find_upgrade(artist, title, 210)
    return br, result, url


def _br_page(html, title="Paranoia", log=None):
    br = BlackreaperSearch(log=log)
    url = BR_BASE + "artist-a-paranoia-extended-mix"
    with mock.patch.object(br, "_search", return_value=[url]), \
         mock.patch.object(br_mod.requests, "get", return_value=_response(html)):
        result = br.find_upgrade("Artist A", title, 200)
    return br, result


def _hardtunes(artist, title, h1, length=420, spotify_len=210, url=None):
    ht = HardtunesSearch()
    url = url or HT_BASE + _slug(h1) + "/1"
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, length)):
        result = ht.find_upgrade(artist, title, spotify_len)
    return ht, result, url


def _ht_page(html, title="Fire"):
    ht = HardtunesSearch()
    url = HT_BASE + _slug(f"Angerfist {title} Extended Mix") + "/1"
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht_mod.requests, "get", return_value=_response(html)), \
         mock.patch.object(ht_mod.traceback, "print_exc"):
        result = ht.find_upgrade("Angerfist", title, 200)
    return ht, result


class _FakeDriver:
    def __init__(self, title, status=200):
        self.title = title
        self.status = status

    def set_page_load_timeout(self, _seconds):
        pass

    def get(self, _url):
        pass

    def execute_script(self, _script):
        return self.status

    def find_elements(self, _by, _tag):
        return []


def _br_search(artist, title, page_title):
    br = BlackreaperSearch()
    with mock.patch.object(br_mod, "make_firefox_driver", return_value=_FakeDriver(page_title)), \
         mock.patch.object(br_mod, "safe_quit_driver"), \
         mock.patch.object(br_mod.time, "sleep"):
        result = br.find_upgrade(artist, title, 200)
    return br, result


MARKER_TITEL = (
    ("Partyraiser", "Access Denied"),
    ("Angerfist", "Just A Moment"),
    ("Miss K8", "Captcha"),
    ("Mad Dog", "Too Many Requests"),
    ("Dr. Peacock", "Are You A Robot"),
)


class TestBotMarkerInDerSuchanfrage(unittest.TestCase):
    def test_blackreaper_null_treffer_mit_marker_im_suchtitel(self):
        """Audit 30.11.2026 (blackreaper.py:158): stand das
        Marker-Wort nur in der Suchanfrage im Seitentitel, galten echte
        Null-Treffer als Bot-Abfrage (errored) und der Track kam nie in die
        Skip-Liste."""
        for artist, title in MARKER_TITEL:
            with self.subTest(title=title):
                page_title = f'Search: 0 results found for "{artist} {title}" – Blackreaper'
                br, result = _br_search(artist, title, page_title)
                self.assertIsNone(result)
                self.assertFalse(br.errored)

    def test_blackreaper_echte_bot_seite_bleibt_ein_fehler(self):
        for artist, title, page_title in (
            ("Angerfist", "Just A Moment", "Just a moment..."),
            ("Partyraiser", "Access Denied", "Access denied | blackreaper.nl used Cloudflare to restrict access"),
            ("Angerfist", "Fire", "Your connection needs to be verified"),
        ):
            with self.subTest(page_title=page_title):
                br, result = _br_search(artist, title, page_title)
                self.assertIsNone(result)
                self.assertTrue(br.errored)

    def test_hardtunes_null_treffer_mit_marker_im_suchtitel(self):
        """Audit 30.11.2026 (hardtunes.py:230): dasselbe bei
        der Hardtunes-Suche, wenn ihr <title> den Suchbegriff traegt."""
        for artist, title in MARKER_TITEL:
            with self.subTest(title=title):
                ht = HardtunesSearch()
                # Mit dem Trefferfeld einer echten Suchseite (seit
                # 04.12.2026 belegt nur ein Seitenrahmen '0 Treffer').
                html = (f'<html><head><title>Search results for "{title.lower()}" - Hardtunes</title></head>'
                        '<body><div class="panel panel-default panel-artists"><h1>Search results</h1></div>'
                        "No results</body></html>")
                with mock.patch.object(ht_mod.requests, "get", return_value=_response(html)), \
                     mock.patch.object(ht_mod.traceback, "print_exc"):
                    self.assertIsNone(ht.find_upgrade(artist, title, 200))
                self.assertFalse(ht.errored)


class TestBlackreaperKurzesTitelwort(unittest.TestCase):
    def test_radio_im_haupttitel_ist_kein_radio_edit(self):
        """Audit 30.11.2026 (blackreaper.py:319): 'Pirate Radio'
        galt als Radio Edit — der Original Mix derselben Fassung wurde als
        Upgrade gemeldet und der Track entfernt."""
        for title in ("Pirate Radio", "Kill The Radio", "Radio", "The Final Cut", "Short Cut",
                      "Paper Cut", "Life Is Short", "Stay Single", "Single"):
            for suffix in (" (Original Mix)", " - Original Mix"):
                h1 = f"Angerfist - {title}{suffix}"
                with self.subTest(h1=h1):
                    br, result, _url = _blackreaper("Angerfist", title, h1)
                    self.assertIsNone(result)
                    self.assertFalse(br.errored)

    def test_echter_radio_edit_bleibt_ein_upgrade(self):
        for title, h1 in (
            ("Pirate Radio - Radio Edit", "Angerfist - Pirate Radio (Original Mix)"),
            ("Fire - Radio Edit", "Angerfist - Fire (Original Mix)"),
            ("Fire (Radio Edit)", "Angerfist - Fire - Original Mix"),
            ("Single - Short Edit", "Angerfist - Single (Original Mix)"),
        ):
            with self.subTest(title=title):
                _br, result, url = _blackreaper("Angerfist", title, h1)
                self.assertEqual(result, url)


class TestBotSeiteAlsProduktseite(unittest.TestCase):
    def test_blackreaper_bot_seite_mit_h1_ist_ein_fehler(self):
        """Audit 30.11.2026 (blackreaper.py:257): eine 200-Bot-
        Seite MIT h1 lief als "Artist passt nicht" ohne errored."""
        for html in (
            "<html><head><title>Just a moment...</title></head><body><h1>blackreaper.nl</h1></body></html>",
            "<html><head><title>Your connection needs to be verified</title></head>"
            "<body><h1>Your connection needs to be verified</h1></body></html>",
            "<html><head><title>Attention Required! | Cloudflare</title></head>"
            "<body><h1>Sorry, you have been blocked</h1></body></html>",
        ):
            with self.subTest(html=html):
                br, result = _br_page(html)
                self.assertIsNone(result)
                self.assertTrue(br.errored)

    def test_blackreaper_produkt_mit_marker_titel_bleibt_lesbar(self):
        html = ("<html><head><title>Partyraiser - Access Denied (Extended Mix) – Blackreaper</title></head>"
                "<body><h1>Partyraiser - Access Denied (Extended Mix)</h1></body></html>")
        br = BlackreaperSearch()
        url = BR_BASE + "partyraiser-access-denied-extended-mix"
        with mock.patch.object(br, "_search", return_value=[url]), \
             mock.patch.object(br_mod.requests, "get", return_value=_response(html)):
            self.assertEqual(br.find_upgrade("Partyraiser", "Access Denied", 200), url)
        self.assertFalse(br.errored)

    def test_hardtunes_tunes_seite_als_bot_seite_ist_ein_fehler(self):
        """Audit 30.11.2026 (hardtunes.py:238): eine 200-Bot-Seite
        statt der Tunes-Seite lief als "Titel passt nicht" ohne errored."""
        for html in (
            "<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>",
            "<html><head><title>Just a moment...</title></head><body><h1>www.hardtunes.com</h1></body></html>",
        ):
            with self.subTest(html=html):
                ht, result = _ht_page(html)
                self.assertIsNone(result)
                self.assertTrue(ht.errored)

    def test_hardtunes_tunes_seite_mit_marker_titel_bleibt_lesbar(self):
        html = ("<html><head><title>Angerfist - Captcha (Extended Mix) - MP3 and WAV downloads at Hardtunes"
                "</title></head><body><h1>Angerfist - Captcha (Extended Mix)</h1><p>5:12</p></body></html>")
        ht, result = _ht_page(html, title="Captcha")
        self.assertIsNotNone(result)
        self.assertFalse(ht.errored)


SPEED_FASSUNGEN = (
    "Angerfist - Fire (Sped Up Extended Mix)",
    "Angerfist - Fire (Speed Up Extended Mix)",
    "Angerfist - Fire (Nightcore Extended Mix)",
    "Angerfist - Fire (Slowed Extended Mix)",
    "Angerfist - Fire (Slowed + Reverb Extended Mix)",
    "Angerfist - Fire (Reverb Extended Mix)",
    "Angerfist - Fire (Bass Boosted Extended Mix)",
    "Angerfist - Fire (Pitched Extended Mix)",
    "Angerfist - Fire (8D Extended Mix)",
    "Angerfist - Fire (TikTok Extended Mix)",
    "Angerfist - Fire (Extended Mix) [Sped Up]",
)


class TestAndereFassung(unittest.TestCase):
    def test_speed_und_pitch_fassungen_sind_kein_upgrade(self):
        """Audit 30.11.2026 (blackreaper.py:297, hardtunes.py:146):
        clean_base_title streicht Sped Up/Nightcore/Slowed, remix_status_matches
        prueft sie nicht — eine andere Fassung ersetzte den Playlist-Eintrag."""
        for h1 in SPEED_FASSUNGEN:
            with self.subTest(h1=h1):
                br, br_result, _ = _blackreaper("Angerfist", "Fire", h1)
                self.assertIsNone(br_result)
                ht, ht_result, _ = _hardtunes("Angerfist", "Fire", h1)
                self.assertIsNone(ht_result)
                self.assertFalse(br.errored)
                self.assertFalse(ht.errored)

    def test_gewollte_upgrades_bleiben(self):
        for title, h1 in (
            ("Fire", "Angerfist - Fire (Extended Mix)"),
            ("Fire - Radio Edit", "Angerfist - Fire (Extended Mix)"),
            ("Fire - Ran-D Remix", "Angerfist - Fire (Ran-D Remix) (Extended Mix)"),
            ("Fire", "Angerfist - Fire (Club Mix)"),
        ):
            with self.subTest(title=title, h1=h1):
                _br, br_result, br_url = _blackreaper("Angerfist", title, h1)
                self.assertEqual(br_result, br_url)
                _ht, ht_result, ht_url = _hardtunes("Angerfist", title, h1)
                self.assertEqual(ht_result, (ht_url, 420))


class TestHardtunesLaengeNull(unittest.TestCase):
    def test_player_null_vor_der_dauer_ist_ein_fehler(self):
        """Audit 30.11.2026 (hardtunes.py:152): '0:00' des Players
        vor der Dauer ergab length=0 und "nicht laenger" ohne errored."""
        html = "<html><body><h1>Angerfist - Fire (Extended Mix)</h1><div>0:00</div><p>5:12</p></body></html>"
        ht, result = _ht_page(html)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)
        self.assertIsNone(ht.not_longer_len)


class TestBlackreaperClubMix(unittest.TestCase):
    def test_club_mix_gegen_extended_club_mix_ist_ein_upgrade(self):
        """Audit 30.11.2026 (blackreaper.py:320): ein Spotify-Club-
        Mix galt pauschal als "bereits Extended" — der Extended Club Mix
        derselben Fassung wurde nicht mehr gefunden."""
        for title, h1 in (
            ("Fire - Club Mix", "Angerfist - Fire (Extended Club Mix)"),
            ("Recalibrate - Club Mix", "Angerfist - Recalibrate (Extended Club Mix)"),
            ("Fire (Club Mix)", "Angerfist - Fire (Extended Club Mix)"),
        ):
            with self.subTest(title=title):
                _br, result, url = _blackreaper("Angerfist", title, h1)
                self.assertEqual(result, url)

    def test_spotify_langfassung_bleibt_bereits_extended(self):
        for title, h1 in (
            ("Fire - Club Mix", "Angerfist - Fire (Extended Mix)"),
            ("Fire - Extended Club Mix", "Angerfist - Fire (Extended Club Mix)"),
            ("Fire - Extended Mix", "Angerfist - Fire (Extended Club Mix)"),
            ("Extended Play - Club Mix", "Angerfist - Extended Play (Club Mix)"),
        ):
            with self.subTest(title=title, h1=h1):
                _br, result, _url = _blackreaper("Angerfist", title, h1)
                self.assertIsNone(result)


class TestHardtunesVorfilterFuellwoerter(unittest.TestCase):
    def test_titel_nur_aus_fuellwoertern_mit_feat_wird_nicht_vorgefiltert(self):
        """Audit 30.11.2026 (hardtunes.py:88): bei 'The One (feat.
        MC Nolz)' blieb nur 'nolz' als Nadel; der Slug traegt den Feat nicht
        und der richtige Treffer wurde ohne errored verworfen."""
        for title in ("The One", "Get Up", "Let It Go", "Who Are You", "This Is The Way", "Day One"):
            spotify = f"{title} (feat. MC Nolz)"
            url = HT_BASE + _slug(f"Angerfist {title} Extended Mix") + "/1"
            with self.subTest(title=spotify):
                _ht, result, _ = _hardtunes("Angerfist", spotify, f"Angerfist - {title} (Extended Mix)", url=url)
                self.assertEqual(result, (url, 420))

    def test_fremder_link_bleibt_draussen(self):
        ht = HardtunesSearch()
        url = HT_BASE + "angerfist-raise-and-revolt-extended-mix/1"
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page") as parse:
            self.assertIsNone(ht.find_upgrade("Angerfist", "Paranoia (feat. MC Nolz)", 200))
        parse.assert_not_called()


class TestUndZeichen(unittest.TestCase):
    def test_kaufmanns_und_gegen_and_ist_derselbe_titel(self):
        """Audit 30.11.2026 (blackreaper.py:292): 'Raise & Revolt'
        gegen 'Raise And Revolt' (Ratio 85,7) scheiterte an der Schwelle 92,
        der richtige Extended Mix ging still verloren."""
        for title, h1 in (
            ("Raise & Revolt", "Angerfist - Raise And Revolt (Extended Mix)"),
            ("Raise & Revolt - Radio Edit", "Angerfist - Raise And Revolt (Extended Mix)"),
            ("Rise and Fall", "Angerfist - Rise & Fall (Extended Mix)"),
            ("You & Me", "Angerfist - You And Me (Extended Mix)"),
        ):
            with self.subTest(title=title):
                _br, br_result, br_url = _blackreaper("Angerfist", title, h1)
                self.assertEqual(br_result, br_url)
                _ht, ht_result, ht_url = _hardtunes("Angerfist", title, h1)
                self.assertEqual(ht_result, (ht_url, 420))

    def test_collab_credit_mit_und_zeichen_bleibt_ein_fund(self):
        h1 = "Angerfist & Miss K8 - Rise And Fall (Extended Mix)"
        ht = HardtunesSearch()
        url = HT_BASE + _slug(h1) + "/1"
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page", return_value=(h1, h1, 420)):
            result = ht.find_upgrade("Angerfist", "Rise & Fall", 210, all_artists=["Angerfist", "Miss K8"])
        self.assertEqual(result, (url, 420))

    def test_anderer_titel_bleibt_kein_fund(self):
        for title, h1 in (
            ("Rise & Fall", "Angerfist - Rise (Extended Mix)"),
            ("Fire & Ice", "Angerfist - Fire (Extended Mix)"),
        ):
            with self.subTest(title=title):
                _br, br_result, _ = _blackreaper("Angerfist", title, h1)
                self.assertIsNone(br_result)
                _ht, ht_result, _ = _hardtunes("Angerfist", title, h1)
                self.assertIsNone(ht_result)


if __name__ == "__main__":
    unittest.main()
