"""Matching-Kern (kern2): Wuensche der Shop-Bereiche (Audit
30.11.2026, kern2 B1-B13).

Jede Testklasse stellt den gemeldeten Fall nach; Waechter halten fest, dass
nichts darueber hinaus lockerer wird.
"""

import unittest
from unittest import mock

from musicautomate.shops import utils
from musicautomate.shops.utils import (
    artist_credit_matches, artist_names_match, artists_corroborate,
    base_title_ratio, clean_base_title, normalize, normalize_artist_name,
    remix_status_matches, same_version, split_artist_credit,
)
from tests.test_audit_kern_nachpruefung import _bandcamp, _beatport, _blackreaper, _spotify


class TestB1StopNachSlot(unittest.TestCase):
    """Audit 30.11.2026, kern2 B1: nach cancel_pending_waits() baute
    make_firefox_driver() einen Driver trotzdem fertig."""

    def setUp(self):
        utils._STOP_WAITING.clear()
        self.addCleanup(utils._STOP_WAITING.clear)

    def test_stop_gibt_slot_frei_und_bricht_ab(self):
        sem = utils._DRIVER_SEMAPHORE
        utils.cancel_pending_waits()
        with mock.patch.object(utils, "_firefox_is_installed", return_value=True), \
             mock.patch.object(utils, "_build_firefox_driver") as build:
            with self.assertRaises(utils.DriverStartCancelled):
                utils.make_firefox_driver(log=lambda *_: None)
        self.assertFalse(build.called)
        # Slot wieder frei: alle Slots lassen sich belegen.
        taken = 0
        while sem.acquire(blocking=False):
            taken += 1
        for _ in range(taken):
            sem.release()
        self.assertEqual(taken, utils._DRIVER_MAX_CONCURRENT)

    def test_waechter_ohne_stop_wird_gebaut(self):
        driver = mock.Mock()
        driver.service.process.pid = None
        with mock.patch.object(utils, "_firefox_is_installed", return_value=True), \
             mock.patch.object(utils, "_build_firefox_driver", return_value=driver):
            self.assertIs(utils.make_firefox_driver(log=lambda *_: None), driver)
        utils.safe_quit_driver(driver)


class TestB2VerschachtelteKlammern(unittest.TestCase):
    """Audit 30.11.2026, kern2 B2: verschachtelte Klammern wurden nicht
    gelesen, 'Fire (Ran-D Remix (Extended))' galt nicht als 'Fire - Ran-D
    Remix'."""

    def test_verschachtelt_wie_segment(self):
        self.assertTrue(same_version("Fire - Ran-D Remix", "Fire (Ran-D Remix (Extended))"))
        self.assertEqual(utils.title_pieces("Fire (Ran-D Remix (Extended))"),
                         [("body", "Fire"), ("bracket", "Ran-D Remix"), ("bracket", "Extended")])
        self.assertEqual(clean_base_title("Fire (Ran-D Remix (Extended))"), "fire")

    def test_waechter_fremder_remixer_verschachtelt(self):
        self.assertFalse(same_version("Fire - Ran-D Remix", "Fire (Tom Remix (Extended))"))
        self.assertFalse(same_version("Fire", "Fire (Ran-D Remix (Extended))"))


class TestB3DjTool(unittest.TestCase):
    """Audit 30.11.2026, kern2 B3: 'DJ Tool' war kein Fassungs-Zusatz,
    Beatport nahm fuer 'Song' das DJ Tool statt des Original Mix."""

    def test_dj_tool_ist_eigene_fassung(self):
        self.assertFalse(same_version("Song", "Song (DJ Tool)"))
        self.assertFalse(same_version("Song - Radio Edit", "Song - DJ Tool"))
        self.assertFalse(same_version("Song", "Song (DJ Tools)"))
        bp = _beatport()
        self.assertFalse(bp._mix_ok("Song", "DJ Tool", "Song"))
        self.assertTrue(bp._mix_ok("Song", "Original Mix", "Song"))

    def test_waechter(self):
        self.assertTrue(same_version("Song (DJ Tool)", "Song (DJ Tool)"))
        self.assertTrue(same_version("Song", "Song (Original Mix)"))


class TestB4NamenlosesVip(unittest.TestCase):
    """Audit 30.11.2026, kern2 B4: clean_base_title liess ein namenloses VIP
    stehen ('Song (VIP)' -> 'song vip'), ein benanntes nicht ('Song (Artist
    X VIP)' -> 'song'); jetzt fallen beide wie jeder Remix-Qualifier. Die
    Fassung pruefen die Aufrufer ueber same_version/remix_status_matches."""

    def test_einheitlich(self):
        for title in ("Song (VIP)", "Song - VIP", "Song - VIP Mix", "Song (VIP Mix)",
                      "Song (Extended VIP Mix)", "Song (V.I.P.)", "Song (Artist X VIP)"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), "song")

    def test_fassung_bleibt_geschuetzt(self):
        self.assertFalse(same_version("Song", "Song (VIP)"))
        self.assertFalse(remix_status_matches("Song", "Song (VIP)", "bandcamp"))
        self.assertIsNone(_bandcamp("Angerfist", "Song", "Song (VIP)", None, "Angerfist"))
        self.assertIsNone(_blackreaper("Angerfist", "Song", "Angerfist - Song (VIP)"))
        self.assertIsNone(_spotify("Angerfist", "Song", "Angerfist", "Song (VIP)"))

    def test_waechter(self):
        self.assertEqual(clean_base_title("Song VIP"), "song vip")
        self.assertEqual(clean_base_title("VIP Lounge"), "vip lounge")
        self.assertEqual(clean_base_title("Artist - VIP Lounge"), "artist vip lounge")
        self.assertEqual(clean_base_title("Song (Remix)"), "song remix")
        self.assertIsNotNone(_blackreaper("Angerfist", "Song (VIP)", "Angerfist - Song (VIP) (Extended Mix)"))


class TestB5FeatInKlammern(unittest.TestCase):
    """Audit 30.11.2026, kern2 B5: '(feat. X)' in Klammern war kein Gast-Teil
    des Credits, 'Amazingblaze (feat. Jabul)' galt als fremd."""

    def test_feat_in_klammern(self):
        for credit in ("Amazingblaze (feat. Jabul)", "Amazingblaze (ft. Jabul)",
                       "Amazingblaze (with Jabul)", "Amazingblaze [feat. Jabul]"):
            with self.subTest(credit=credit):
                self.assertTrue(artist_credit_matches(credit, ["Amazingblaze", "Jabul"]))
                self.assertEqual(split_artist_credit(credit), ["Amazingblaze", "Jabul"])

    def test_waechter_fremder_gast(self):
        self.assertFalse(artist_credit_matches("Amazingblaze (feat. Tom)", ["Amazingblaze", "Jabul"]))
        self.assertFalse(artist_credit_matches("Amazingblaze (feat. Jabul)", ["Amazingblaze"]))
        self.assertEqual(split_artist_credit("Florence (The Machine)"), ["Florence (The Machine)"])


class TestB6B10FullLongVersion(unittest.TestCase):
    """Audit 30.11.2026, kern2 B6/B10: 'full'/'long' blieben in '(Full
    Version)'/'(Long Version)' stehen, der Titelvergleich scheiterte."""

    def test_full_long_in_mix_angabe(self):
        for title in ("Fire (Full Version)", "Fire (Long Version)", "Fire - Long Version",
                      "Fire - Full Version", "Fire (Long Mix)", "Fire (Full Edit)"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), "fire")

    def test_hardtunes_blackreaper_ende_zu_ende(self):
        self.assertIsNotNone(_blackreaper("Angerfist", "Fire", "Angerfist - Fire (Full Version)"))

    def test_waechter_kein_mix_angabe(self):
        self.assertEqual(clean_base_title("Fire (Long)"), "fire long")
        self.assertEqual(clean_base_title("Long Version"), "long version")
        self.assertEqual(clean_base_title("Full Version Of Me"), "full version of me")
        # Seit 02.12.2026 namenlos wie in same_version (tests/test_kern_album_video.py);
        # 'Clean' (zensierte Fassung) bleibt.
        self.assertEqual(clean_base_title("Fire (Album Version)"), "fire")
        self.assertEqual(clean_base_title("Fire (Clean Version)"), "fire clean")


class TestB7WortVerlaengerung(unittest.TestCase):
    """Audit 30.11.2026, kern2 B7: Singular/Plural und andere echte
    Wort-Verlaengerungen ('Revolution'/'Revolutions', 95,2) uebersprangen die
    Titelschwelle 92 — ein anderer Titel galt als Fund."""

    PAARE = (("revolution", "revolutions"), ("warrior", "warriors"), ("fire", "fired"),
             ("dead", "deadly"), ("rise", "riser"), ("the last warrior", "the last warriors"),
             ("cut the crap", "cut the craps"))

    def test_verlaengerung_ist_anderer_titel(self):
        for a, b in self.PAARE:
            with self.subTest(a=a, b=b):
                self.assertEqual(base_title_ratio(a, b), 0.0)
                self.assertEqual(base_title_ratio(b, a), 0.0)

    def test_shops_ende_zu_ende(self):
        self.assertIsNone(_blackreaper("Angerfist", "Revolution", "Angerfist - Revolutions (Extended Mix)"))
        self.assertIsNone(_bandcamp("Angerfist", "Revolution", "Revolutions", "Extended Mix", "Angerfist"))

    def test_waechter_schreibvarianten_bleiben_unscharf(self):
        for a, b in (("hypnotized", "hypnotised"), ("dont stop", "don t stop"),
                     ("mr. brightside", "mr brightside"), ("feelin good", "feeling good"),
                     ("rockin all over the world", "rocking all over the world"),
                     ("til i collapse", "till i collapse")):
            with self.subTest(a=a, b=b):
                self.assertGreaterEqual(base_title_ratio(a, b), 80)
        self.assertEqual(base_title_ratio("revolution", "revolution"), 100)
        self.assertIsNotNone(_blackreaper("Angerfist", "Revolution", "Angerfist - Revolution (Extended Mix)"))


class TestB8MixWoerterEinheitlich(unittest.TestCase):
    """Audit 30.11.2026, kern2 B8: 'floorfiller'/'club' blieben stehen, wenn
    ein weiteres Mix-Wort folgte oder die Angabe auf Edit endete."""

    def test_mix_woerter_fallen(self):
        for title in ("Fire (Floorfiller Extended Mix)", "Fire - Floorfiller Edit", "Fire - Club Edit",
                      "Fire (Club Edit)", "Fire - Floorfiller Mix", "Fire (Club Extended Mix)"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), "fire")

    def test_blackreaper_ende_zu_ende(self):
        self.assertIsNotNone(_blackreaper("Angerfist", "Fire - Floorfiller Mix",
                                          "Angerfist - Fire (Floorfiller Extended Mix)"))

    def test_waechter_namen_bleiben(self):
        self.assertEqual(clean_base_title("Fire (Hardstyle Edit)"), "fire hardstyle")
        self.assertEqual(clean_base_title("Club Tropicana"), "club tropicana")
        self.assertEqual(clean_base_title("Fire - Club Tropicana"), "fire club tropicana")


class TestB9DotlessI(unittest.TestCase):
    """Audit 30.11.2026, kern2 B9: das tuerkische 'ı' fiel weg, 'Sıla' wurde
    's la' und galt nicht als 'Sila'."""

    def test_dotless_i(self):
        self.assertEqual(normalize("Sıla"), "sila")
        self.assertTrue(artist_names_match("Sıla", "Sila"))

    def test_waechter(self):
        self.assertFalse(artist_names_match("Sıla", "Sula"))


class TestB11ArtistNurSatzzeichen(unittest.TestCase):
    """Audit 30.11.2026, kern2 B11: ein Artist nur aus Satzzeichen wurde leer,
    '!!!' korroborierte nie mit '!!!'."""

    def test_roh_vergleichen(self):
        self.assertEqual(normalize_artist_name("!!!"), "")
        self.assertTrue(artist_names_match("!!!", "!!!"))
        self.assertTrue(artist_names_match(" !!! ", "!!!"))
        self.assertTrue(artists_corroborate(["!!!"], ["!!!"]))

    def test_waechter(self):
        self.assertFalse(artist_names_match("!!!", "!!"))
        self.assertFalse(artist_names_match("!!!", "Mike"))
        self.assertFalse(artist_names_match("", ""))
        self.assertFalse(artists_corroborate(["!!!"], ["?!?"]))


class TestB12TitlePiecesOeffentlich(unittest.TestCase):
    """Audit 30.11.2026, kern2 B12: spotify_search.py importierte die private
    Funktion _title_pieces; jetzt oeffentlich, der alte Name bleibt Alias."""

    def test_oeffentlich_mit_alias(self):
        self.assertIs(utils._title_pieces, utils.title_pieces)
        self.assertEqual(utils.title_pieces("Fire - Radio Edit"), [("body", "Fire"), ("segment", "Radio Edit")])


class TestB13KombinationszeichenNurLatein(unittest.TestCase):
    """Audit 30.11.2026, kern2 B13: normalize entfernte Kombinationszeichen
    auch in anderer Schrift, 'バンド' = 'ハンド' und 'Мой' = 'Мои'."""

    def test_andere_schrift_behaelt_zeichen(self):
        self.assertNotEqual(normalize("バンド"), normalize("ハンド"))
        self.assertEqual(normalize("バンド"), "バンド")
        self.assertNotEqual(normalize_artist_name("Мой"), normalize_artist_name("Мои"))
        self.assertEqual(normalize("Мой"), "мой")
        self.assertFalse(artist_names_match("バンド", "ハンド"))
        self.assertEqual(base_title_ratio(clean_base_title("バンド"), clean_base_title("ハンド")) < 80, True)

    def test_halbbreite_kana(self):
        self.assertEqual(normalize("ﾊﾞﾝﾄﾞ"), "バンド")

    def test_waechter_latein_wird_gefaltet(self):
        self.assertEqual(normalize("Tiësto Café Ångström"), "tiesto cafe angstrom")
        self.assertEqual(normalize("Ummet Özcan"), "ummet ozcan")
        self.assertEqual(normalize("Tokyo 夜に駆ける"), "tokyo 夜に駆ける")


if __name__ == "__main__":
    unittest.main()
