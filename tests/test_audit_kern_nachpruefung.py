"""Matching-Kern: Nachtraege zum Audit-Fix (Audit 30.11.2026).

Eine Nachmessung (Praezision, Recall/Regression) fand am behobenen Stand
von shops/utils.py noch 16 Fehler.
Jede Testklasse stellt den gemeldeten Ablauf nach; Recall-Waechter halten
fest, dass der echte Treffer (Extended Mix desselben Tracks) bleibt.
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import (
    artist_credit_matches, artist_names_match, artists_corroborate,
    clean_base_title, extract_mix_type, normalize, remix_status_matches,
    same_version,
)

BC_URL = "https://x.bandcamp.com/track/fire"
SHOP_MODES = ("bandcamp", "soundcloud", "hardtunes", "blackreaper")


def _bandcamp(sp_artist, sp_title, page_title, mix, page_artist, src_len=200, length=400):
    b = BandcampSearch()
    b._log = lambda *a, **k: None
    data = {"title": page_title, "artist": page_artist, "page_artist": None,
            "length": length, "mix": mix}
    with mock.patch.object(b, "_search", return_value=[BC_URL]), \
         mock.patch.object(b, "_parse_page", return_value=data):
        return b.find_upgrade(sp_artist, sp_title, src_len)


def _blackreaper(sp_artist, sp_title, h1):
    b = BlackreaperSearch()
    b._log = lambda *a, **k: None
    resp = mock.Mock(status_code=200, text=f"<html><body><h1>{h1}</h1></body></html>")
    resp.raise_for_status = lambda: None
    with mock.patch.object(b, "_search", return_value=["https://blackreaper.nl/products/1"]), \
         mock.patch.object(br_mod.requests, "get", return_value=resp):
        return b.find_upgrade(sp_artist, sp_title, 200, all_artists=[sp_artist])


class _FakeSpotify:
    def __init__(self, items):
        self.items = items

    def search(self, q, type, limit):
        return {"tracks": {"items": self.items}}


def _spotify(src_artist, src_title, cand_artist, cand_title, src_len=200, cand_len=300):
    item = {"id": "CAND", "name": cand_title, "duration_ms": cand_len * 1000,
            "artists": [{"name": cand_artist}],
            "external_urls": {"spotify": "https://open.spotify.com/track/CAND"}}
    s = SpotifySearch(_FakeSpotify([item]))
    s._log = lambda *a, **k: None
    return s.find_upgrade(src_artist, src_title, src_len, exclude_id="SRC", all_artists=[src_artist])


def _beatport():
    bp = BeatportSearch.__new__(BeatportSearch)
    bp._log = lambda *a, **k: None
    return bp


def _sp():
    return SpotifySearch.__new__(SpotifySearch)


class TestUnbekannterRemix(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:880): ein Remix-Qualifier ohne
    erkennbaren Namen am Ende ('Remix by Tom', 'Tom Remix 2024') galt nicht als
    Remix, Bandcamp ersetzte den Nicht-Remix 'Fire' durch den fremden Remix."""

    FORMEN = ("Remix by Tom", "Remixed by Tom", "Tom Remix Edit", "Tom Remix Extended",
              "Tom VIP Edit", "Tom Bootleg Edit", "Tom Remix 2024", "Rework 2024")

    def test_nicht_remix_lehnt_jede_remix_form_ab(self):
        for mix in self.FORMEN:
            for mode in SHOP_MODES:
                with self.subTest(mix=mix, mode=mode):
                    self.assertFalse(remix_status_matches("Fire", f"Fire ({mix})", mode))
            with self.subTest(mix=mix, mode="beatport"):
                self.assertFalse(remix_status_matches("Fire", mix, "beatport"))

    def test_bandcamp_ende_zu_ende(self):
        for mix in self.FORMEN:
            with self.subTest(mix=mix):
                self.assertIsNone(_bandcamp("Angerfist", "Fire", "Fire", mix, "Angerfist"))

    def test_fremder_remixer_mit_unbekannter_form(self):
        self.assertFalse(remix_status_matches("Fire - Mike Remix", "Fire (Remix by Tom)", "bandcamp"))
        self.assertFalse(remix_status_matches("Fire - Tom Remix", "Fire (Tom Remix 2024)", "soundcloud"))

    def test_waechter_extended_bleibt_fund(self):
        self.assertEqual(_bandcamp("Angerfist", "Fire", "Fire", "Extended Mix", "Angerfist"),
                         (BC_URL, 400))
        self.assertTrue(remix_status_matches("Fire - Tom Remix", "Fire (Tom Remix Edit)", "bandcamp"))
        self.assertTrue(remix_status_matches("Fire - Tom Remix 2024", "Fire (Tom Remix 2024)", "soundcloud"))

    def test_waechter_titelwort_im_segment_ist_kein_remix(self):
        # SoundCloud/Hardtunes/Blackreaper geben 'Artist - Titel' weiter: das
        # Segment ist dann der Titel selbst.
        for title in ("VIP Lounge", "Flip The Switch", "Remix Me Baby"):
            for mode in ("soundcloud", "hardtunes", "blackreaper"):
                with self.subTest(title=title, mode=mode):
                    self.assertTrue(remix_status_matches(title, f"Artist - {title} (Extended Mix)", mode))


class TestRemixerMitMixWort(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:829): Mix-Woerter wurden aus dem
    GANZEN Remixer-Namen gestrichen, 'Radio Killer' galt als 'Killer'."""

    def test_namen_mit_mix_wort_bleiben_ganz(self):
        for sp, other in (("Radio Killer", "Killer"), ("Club Dogo", "Dogo")):
            for mode in SHOP_MODES:
                with self.subTest(sp=sp, mode=mode):
                    self.assertFalse(remix_status_matches(f"Fire - {sp} Remix", f"Fire ({other} Remix)", mode))
                    self.assertFalse(remix_status_matches(f"Fire - {other} Remix", f"Fire ({sp} Remix)", mode))
            with self.subTest(sp=sp, mode="beatport"):
                self.assertFalse(remix_status_matches(f"Fire - {sp} Remix", f"{other} Remix", "beatport"))
            with self.subTest(sp=sp, art="same_version"):
                self.assertFalse(same_version(f"Fire - {sp} Remix", f"Fire - {other} Extended Remix"))

    def test_shops_ende_zu_ende(self):
        self.assertIsNone(_bandcamp("Angerfist", "Fire - Radio Killer Remix", "Fire", "Killer Remix", "Angerfist"))
        self.assertIsNone(_bandcamp("Angerfist", "Fire - Club Dogo Remix", "Fire", "Dogo Remix", "Angerfist"))
        self.assertIsNone(_blackreaper("Angerfist", "Fire - Radio Killer Remix",
                                       "Angerfist - Fire (Killer Remix) (Extended Mix)"))

    def test_waechter_mix_wort_vor_remix_faellt_weg(self):
        self.assertTrue(remix_status_matches("Fire - Mike Remix", "Fire (Mike Extended Remix)", "soundcloud"))
        self.assertTrue(remix_status_matches("Fire - Mike Remix", "Mike Club Remix", "beatport"))
        self.assertTrue(remix_status_matches("Fire - Radio Killer Remix", "Fire (Radio Killer Extended Remix)",
                                             "bandcamp"))
        self.assertTrue(remix_status_matches("Fire - Radio Killer Remix", "Radio Killer Extended Remix", "beatport"))

    def test_remix_art_bleibt_unterschieden(self):
        # Seit Mix-Woerter hinter dem Remix-Wort nicht mehr stoeren, darf
        # 'Ran-D Extended VIP Mix' nicht als 'Ran-D Remix' durchgehen.
        for cand in ("Fire (Ran-D Extended VIP Mix)", "Fire (Ran-D Bootleg)", "Fire (Ran-D Rework)"):
            for mode in SHOP_MODES:
                with self.subTest(cand=cand, mode=mode):
                    self.assertFalse(remix_status_matches("Fire - Ran-D Remix", cand, mode))
        self.assertFalse(_beatport()._mix_ok("Fire - Ran-D Remix", "Ran-D Extended VIP Mix"))
        self.assertTrue(_beatport()._mix_ok("Fire - Ran-D VIP", "Ran-D Extended VIP Mix"))
        self.assertTrue(remix_status_matches("Fire - Ran-D Bootleg", "Fire (Ran-D Extended Bootleg)", "soundcloud"))


class TestTeilweiseNichtLateinisch(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:1183): normalize strich
    nicht-lateinische Schrift, 'Tokyo 夜に駆ける' und 'Tokyo アイドル' wurden
    beide 'tokyo' und galten als derselbe Titel."""

    PAARE = (("YOASOBI", "Tokyo 夜に駆ける", "Tokyo アイドル"),
             ("Shortparis", "Страшно 2", "Яблонный сад 2"),
             ("Kizaru", "Love Дежавю", "Love Наркотики"))

    def test_basistitel_bleiben_verschieden(self):
        for _, a, b in self.PAARE:
            with self.subTest(a=a):
                self.assertNotEqual(normalize(clean_base_title(a)), normalize(clean_base_title(b)))
                self.assertFalse(_sp()._title_ok(a, b))

    def test_shops_ende_zu_ende(self):
        for artist, a, b in self.PAARE:
            with self.subTest(a=a):
                self.assertIsNone(_bandcamp(artist, a, b, None, artist))
                self.assertIsNone(_blackreaper(artist, a, f"{artist} - {b} (Extended Mix)"))
                self.assertIsNone(_spotify(artist, a, artist, b))

    def test_waechter_gleicher_titel_bleibt_fund(self):
        for artist, a, _ in self.PAARE:
            with self.subTest(a=a):
                self.assertEqual(_bandcamp(artist, a, a, "Extended Mix", artist), (BC_URL, 400))
                self.assertTrue(_sp()._title_ok(a, f"{a} - Extended Mix"))
        self.assertEqual(normalize("Röyksopp - Ægir"), "royksopp aegir")


class TestLaenderkuerzelNurAmEnde(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:588): Laenderkuerzel wie 'no', 'de',
    'at', 'be' galten an jeder Stelle als harmlos, 'Mercy' = 'No Mercy'."""

    def test_kuerzel_am_anfang_ist_namenswort(self):
        for a, b in (("Mercy", "No Mercy"), ("Doubt", "No Doubt"), ("Limits", "No Limits"),
                     ("Fear", "No Fear"), ("Dawn", "At Dawn"), ("Kraken", "De Kraken"),
                     ("Hofnar", "De Hofnar"), ("Svendsen", "Be Svendsen")):
            with self.subTest(a=a, b=b):
                self.assertFalse(artist_names_match(a, b))
                self.assertFalse(artist_names_match(b, a))
        self.assertFalse(artists_corroborate(["Mercy"], ["No Mercy"]))

    def test_shops_ende_zu_ende(self):
        self.assertIsNone(_spotify("Mercy", "Fire In The Hole", "No Mercy", "Fire In The Hole"))
        self.assertIsNone(_bandcamp("Kraken", "Abyss", "Abyss", None, "De Kraken"))

    def test_waechter_suffix_und_artikel(self):
        for a, b in (("Eminem", "Eminem UK"), ("DubVibe", "DubVibe (HU)"),
                     ("The YellowHeads", "YellowHeads"), ("Mercy", "Mercy (NO)")):
            with self.subTest(a=a, b=b):
                self.assertTrue(artist_names_match(a, b))
                self.assertTrue(artist_names_match(b, a))
        self.assertFalse(artist_names_match("DubVibe (HU)", "DubVibe (NL)"))


class TestKlangVarianteNurAmWortende(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:661): der Buchstabentausch s/z,
    c/k, i/y galt an jeder Wortstelle, 'Krisis' = 'Crisis'."""

    def test_tausch_im_wort_ist_anderer_act(self):
        for a, b in (("Krisis", "Crisis"), ("Sintax", "Syntax")):
            with self.subTest(a=a):
                self.assertFalse(artist_names_match(a, b))
        self.assertIsNone(_spotify("Krisis", "Overdrive", "Crisis", "Overdrive"))
        self.assertIsNone(_spotify("Sintax", "Overdrive", "Syntax", "Overdrive"))

    def test_waechter_wortende(self):
        self.assertTrue(artist_names_match("Blastoyz", "Blastoys"))


class TestDjMixBeiBandcampUndBeatport(unittest.TestCase):
    """Audit 30.11.2026 (bandcamp.py:206): 'DJ Mix'/'Mixed' ist Mix-Typ
    None, Bandcamp und Beatport ersetzten 'Paranoia' bzw. den Radio Edit durch
    die gemixte Compilation-Fassung."""

    def test_remix_status_lehnt_dj_mix_ab(self):
        for sp in ("Paranoia", "Paranoia - Radio Edit", "Paranoia (Original Mix)"):
            for mix in ("DJ Mix", "Mixed", "Continuous Mix", "Mix Cut"):
                for mode in SHOP_MODES:
                    with self.subTest(sp=sp, mix=mix, mode=mode):
                        self.assertFalse(remix_status_matches(sp, f"Paranoia ({mix})", mode))
                with self.subTest(sp=sp, mix=mix, art="beatport"):
                    self.assertFalse(_beatport()._mix_ok(sp, mix))

    def test_bandcamp_ende_zu_ende(self):
        for sp in ("Paranoia", "Paranoia - Radio Edit"):
            for mix in ("DJ Mix", "Mixed"):
                with self.subTest(sp=sp, mix=mix):
                    self.assertIsNone(_bandcamp("MBK", sp, "Paranoia", mix, "MBK", src_len=240))

    def test_waechter_dj_mix_gegen_dj_mix(self):
        self.assertTrue(remix_status_matches("Paranoia - Mixed", "Paranoia (Mixed)", "bandcamp"))
        self.assertTrue(remix_status_matches("Paranoia (DJ Mix)", "Paranoia (DJ Mix)", "soundcloud"))
        self.assertTrue(_beatport()._mix_ok("Paranoia - Mixed", "Mixed"))
        self.assertTrue(_beatport()._mix_ok("Paranoia", "Extended Mix"))
        # 'Mixed' als Titelwort bleibt Titelwort.
        self.assertTrue(remix_status_matches("Mixed Feelings", "Mixed Feelings (Extended Mix)", "soundcloud"))


class TestUnbekannteFassungsZusaetze(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:1246): 'Cover', 'Sped', '(Kick
    Edit)', 'Remode', 'Remake', 'Re-Work', 'Remixed by', 'Piano Version',
    'Stripped' und 'Festival Mix' galten als dieselbe Fassung."""

    BASIS = "Wasted Lonely Nights In Paradise"

    def test_andere_fassungen(self):
        for zusatz in (" - Cover", " - Sped", " (Kick Edit)", " - Brennan Heart Edit", " - Tom Remode",
                       " - Hardstyle Remake", " - Tom Re-Work", " - Tom Re-Mix", " - Remixed by Tom",
                       " - Piano Version", " - Stripped", " - Festival Mix", " - Lo-Fi",
                       " - Anniversary Edit"):
            with self.subTest(zusatz=zusatz):
                self.assertFalse(same_version(self.BASIS, self.BASIS + zusatz))

    def test_spotify_ende_zu_ende(self):
        for zusatz in (" - Cover", " - Sped", " (Kick Edit)"):
            with self.subTest(zusatz=zusatz):
                self.assertIsNone(_spotify("MBK", self.BASIS, "MBK", self.BASIS + zusatz))

    def test_waechter_mix_angaben_ohne_namen(self):
        for src, cand in (("Fire", "Fire (Extended Mix)"), ("Fire - Radio Edit", "Fire (Extended Mix)"),
                          ("Fire", "Fire - Edit"), ("Fire (Album Version)", "Fire (Extended Version)"),
                          ("Fire - Hardstyle Edit", "Fire - Hardstyle Extended Mix"),
                          ("Fire - Festival Mix", "Fire (Festival Extended Mix)"),
                          ("Fire - Brennan Heart Edit", "Fire (Brennan Heart Extended Edit)")):
            with self.subTest(src=src, cand=cand):
                self.assertTrue(same_version(src, cand))
        self.assertEqual(_spotify("MBK", self.BASIS, "MBK", self.BASIS + " - Extended Mix")[1], 300)

    def test_waechter_fassungs_name_als_ganzer_name(self):
        self.assertTrue(same_version("Fire - Dr. Peacock Edit", "Fire (Dr Peacock Extended Mix)"))
        self.assertTrue(same_version("Fire - D-Block & S-te-Fan Edit", "Fire (D-Block and S-te-Fan Extended Edit)"))
        self.assertTrue(same_version("Fire - Noisecontrollers Edit", "Fire (Noise Controllers Edit)"))
        self.assertFalse(same_version("Fire - Dr. Peacock Edit", "Fire (Dr Rude Extended Mix)"))


class TestMarkerWechseltDieSeite(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:1347): Fassungs-Zusaetze wurden im
    ganzen Titel gezaehlt, 'Live Wire' galt als dieselbe Fassung wie 'Wire - Live'."""

    def test_titelwort_ist_kein_zusatz(self):
        self.assertFalse(same_version("Live Wire", "Wire - Live"))
        self.assertFalse(same_version("Dub Siren", "Siren (Dub)"))
        self.assertIsNone(_spotify("MBK", "Live Wire", "MBK", "Wire - Live"))
        self.assertIsNone(_spotify("MBK", "Dub Siren", "MBK", "Siren (Dub)"))

    def test_waechter(self):
        self.assertTrue(same_version("Live Forever", "Live Forever (Extended Mix)"))
        self.assertFalse(same_version("Live Forever", "Live Forever (Live)"))
        self.assertTrue(same_version("Fire - VIP", "Fire (VIP Extended Mix)"))
        self.assertTrue(same_version("Fire VIP", "Fire VIP (Extended Mix)"))
        self.assertTrue(same_version("Forever Live", "Forever Live (Extended Mix)"))


class TestSegmentMitMixWort(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:1176): ' - Hardstyle Edit' im
    Segment blieb stehen, '(Hardstyle Edit)' in der Klammer nicht; die
    Extended-Fassung desselben Edits fiel durch die Titelschwelle."""

    def test_segment_wie_klammer(self):
        for a, b in (("Fire - Hardstyle Edit", "Fire (Hardstyle Edit)"),
                     ("Fire - Club Edit", "Fire (Club Edit)"),
                     ("Fire - Mainstage Edit", "Fire (Mainstage Edit)"),
                     ("Fire - Mix Cut", "Fire (Mix Cut)"),
                     ("Fire - Ran-D Remix Edit", "Fire (Ran-D Remix) (Extended Mix)")):
            with self.subTest(a=a):
                self.assertEqual(clean_base_title(a), clean_base_title(b))

    def test_spotify_title_ok(self):
        sp = _sp()
        for a, b in (("Fire - Hardstyle Edit", "Fire - Hardstyle Extended Mix"),
                     ("Fire - Mainstage Edit", "Fire - Mainstage Extended Mix"),
                     ("Fire - Ran-D Edit", "Fire - Ran-D Extended Edit"),
                     ("Fire - VIP Edit", "Fire (VIP Extended Mix)"),
                     ("Fire - Ran-D Remix Edit", "Fire (Ran-D Remix) (Extended Mix)")):
            with self.subTest(a=a):
                self.assertTrue(sp._title_ok(a, b))
                self.assertTrue(same_version(a, b))

    def test_hardtunes_slug_vorfilter(self):
        ht = HardtunesSearch()
        ht._log = lambda *a, **k: None
        url = "https://www.hardtunes.com/tunes/1-artist-fire-hardstyle-extended-mix"
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page", return_value=("Artist - Fire (Hardstyle Extended Mix)", "", 400)) as pp:
            ht.find_upgrade("Artist", "Fire - Hardstyle Edit", 200, all_artists=["Artist"])
        pp.assert_called_once()

    def test_waechter_haupttitel_bleibt(self):
        self.assertEqual(clean_base_title("Radio Silence - Radio Edit"), "radio silence")
        # kern2 B8: 'Club' in einer Mix-Angabe faellt wie 'Extended'.
        self.assertEqual(clean_base_title("Radio Silence - Club Edit"), "radio silence")
        self.assertEqual(clean_base_title("Pitch Black - Edit"), "pitch black")
        self.assertEqual(clean_base_title("Fire - Burning Heart"), "fire burning heart")


class TestKombinierteMixArt(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:1083): 'Extended Club Mix' wurde als
    'extended' gelesen, das Upgrade Club Mix -> Extended Club Mix scheiterte."""

    def test_mix_art(self):
        self.assertEqual(extract_mix_type("Extended Club Mix"), "club")
        self.assertEqual(extract_mix_type("Club Extended Mix"), "club")
        self.assertEqual(extract_mix_type("Floorfiller Extended Mix"), "floorfiller")
        self.assertEqual(extract_mix_type("Extended Mix"), "extended")

    def test_upgrade(self):
        bp = _beatport()
        self.assertTrue(bp._mix_ok("Fire - Club Mix", "Extended Club Mix"))
        self.assertTrue(bp._mix_ok("Fire (Club Mix)", "Club Extended Mix"))
        self.assertTrue(bp._mix_ok("Fire - Floorfiller Mix", "Floorfiller Extended Mix"))
        self.assertTrue(same_version("Fire - Club Mix", "Fire - Extended Club Mix"))
        self.assertTrue(remix_status_matches("Fire - Club Mix", "Fire (Extended Club Mix)", "soundcloud"))

    def test_waechter_titelwort_ist_keine_mix_art(self):
        for title in ("Extended Play", "Radio Silence", "Original Sin"):
            with self.subTest(title=title):
                self.assertIsNone(extract_mix_type(title))
                self.assertTrue(same_version(title, f"{title} (Extended Club Mix)"))
                self.assertTrue(same_version(title, f"{title} (Extended Mix)"))
                self.assertTrue(_beatport()._mix_ok(title, "Extended Club Mix"))
        self.assertEqual(extract_mix_type("Fire Extended Mix"), "extended")
        self.assertEqual(extract_mix_type("Fire (Mike Extended Remix)"), "extended")

    def test_waechter_kein_tausch(self):
        self.assertFalse(same_version("Fire (Extended Mix)", "Fire (Club Mix)"))
        self.assertFalse(_beatport()._mix_ok("Fire (Extended Mix)", "Club Mix"))


class TestRmxBeiBeatport(unittest.TestCase):
    """Audit 30.11.2026 (beatport.py:638): Spotify 'X Rmx' galt als
    Remix, Beatports 'X Rmx' nicht; der Beatport-Mix wurde verworfen."""

    def test_rmx(self):
        bp = _beatport()
        self.assertTrue(bp._mix_ok("Fire - Ran-D Rmx", "Ran-D Rmx"))
        self.assertTrue(bp._mix_ok("Fire - Ran-D Rmx", "Ran-D Extended Rmx"))
        self.assertTrue(bp._mix_ok("Fire - Ran-D Remix", "Ran-D Rmx"))
        self.assertFalse(bp._mix_ok("Fire", "Ran-D Rmx"))
        self.assertFalse(bp._mix_ok("Fire - Ran-D Rmx", "Ran-D Dub Rmx"))


class TestMixZusatzInDerRemixKlammer(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:824): 'X Remix - Extended Mix' oder
    'X Remix Extended' in derselben Klammer wurde nicht als Remix erkannt."""

    def test_remix_mit_mix_zusatz(self):
        for src, cand in (("Fire - Ran-D Remix - Radio Edit", "Fire (Ran-D Remix - Extended Mix)"),
                          ("Fire - Ran-D Remix", "Fire (Ran-D Remix Extended)"),
                          ("Fire - Ran-D Remix", "Fire (Ran-D Remix Extended Mix)")):
            for mode in ("soundcloud", "hardtunes"):
                with self.subTest(cand=cand, mode=mode):
                    self.assertTrue(remix_status_matches(src, cand, mode))
            with self.subTest(cand=cand, art="spotify"):
                self.assertTrue(same_version(src, cand))
                self.assertTrue(_sp()._title_ok(src, cand))

    def test_beatport(self):
        bp = _beatport()
        self.assertTrue(bp._mix_ok("Fire - Ran-D Remix", "Ran-D Remix Extended"))
        self.assertTrue(bp._mix_ok("Fire - Ran-D Remix", "Ran-D Remix (Extended)"))

    def test_waechter_nicht_remix(self):
        self.assertFalse(remix_status_matches("Fire", "Fire (Ran-D Remix - Extended Mix)", "soundcloud"))
        self.assertFalse(_beatport()._mix_ok("Fire", "Ran-D Remix (Extended)"))


class TestFreeDownloadImHaupttitel(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:1136): 'FREE DOWNLOAD:' vorn und
    hinter einer nackten Mix-Angabe blieb im Basistitel stehen."""

    def test_free_download(self):
        self.assertEqual(clean_base_title("FREE DOWNLOAD: Fire (Extended Mix)"), "fire")
        self.assertEqual(clean_base_title("FREE DL: Fire (Extended Mix)"), "fire")
        self.assertEqual(clean_base_title("Fire Extended Mix FREE DOWNLOAD"), "fire")

    def test_waechter(self):
        self.assertEqual(clean_base_title("Free"), "free")
        self.assertEqual(clean_base_title("Free Downloader"), "free downloader")


class TestSchreibvarianten(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:600): Umlaut-Umschrift, '$' und
    der Possessiv beim Remixer galten nicht mehr als gleich."""

    def test_umschrift(self):
        for a, b in (("Ummet Özcan", "Ummet Oezcan"), ("Ummet Özcan", "Ummet Ozcan"),
                     ("Kölsch", "Koelsch"), ("Röyksopp", "Roeyksopp"), ("A$AP Rocky", "ASAP Rocky")):
            with self.subTest(a=a):
                self.assertTrue(artist_names_match(a, b))
                self.assertTrue(artist_names_match(b, a))
        self.assertTrue(artists_corroborate(["Kölsch"], ["Koelsch"]))

    def test_possessiv(self):
        for src, cand in (("Fire - Ran-D Remix", "Fire (Ran-D's Remix)"),
                          ("Fire - Tiësto Remix", "Fire (Tiësto's Remix)"),
                          ("Fire - Ummet Özcan Remix", "Fire (Ummet Oezcan Remix)")):
            with self.subTest(cand=cand):
                self.assertTrue(remix_status_matches(src, cand, "soundcloud"))
                self.assertTrue(same_version(src, cand))

    def test_waechter(self):
        self.assertFalse(artist_names_match("Joel", "Jol"))
        self.assertFalse(artist_names_match("Oezcan", "Ozcan"))


class TestDuoMitKuerzel(unittest.TestCase):
    """Audit 30.11.2026 (utils.py:788): ein Duo-Credit mit
    Laenderkuerzel oder 'The' passte nicht mehr zum Duo-Artist."""

    def test_duo(self):
        # Seit der vierten Welle (Paket lk) gilt die Richtungsregel: das
        # Kuerzel darf am Spotify-Namen fehlen bzw. auf beiden Seiten gleich
        # stehen, nicht aber allein am Shop-Credit (test_kuerzel_nur_am_credit).
        self.assertTrue(artist_credit_matches("D-Block & S-te-Fan (NL)", ["D-Block & S-te-Fan (NL)"]))
        self.assertTrue(artist_credit_matches("D-Block & S-te-Fan", ["D-Block & S-te-Fan (NL)"]))
        self.assertTrue(artist_credit_matches("Above & Beyond", ["Above & Beyond (NL)"]))
        self.assertTrue(artist_credit_matches("The Chase & Status", ["Chase & Status"]))

    def test_kuerzel_nur_am_credit(self):
        self.assertFalse(artist_credit_matches("D-Block & S-te-Fan (NL)", ["D-Block & S-te-Fan"]))
        self.assertFalse(artist_credit_matches("Above & Beyond (NL)", ["Above & Beyond"]))

    def test_waechter(self):
        self.assertFalse(artist_credit_matches("Benefice & KS", ["Benefice"]))
        self.assertFalse(artist_credit_matches("Gizmo & Max", ["Gizmo & Mac"]))
        self.assertFalse(artist_credit_matches("De Gizmo & Mac", ["Gizmo & Mac"]))


if __name__ == "__main__":
    unittest.main()
