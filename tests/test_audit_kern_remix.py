"""Matching-Kern: Remix-Identitaet (Audit 30.11.2026).

- utils.py:994 / :1005 / :1016 und Nachtrag 3 (remix_status_matches): der
  Remixer wurde in allen Zweigen als TEILSTRING gesucht ('Ian' in 'Brian
  Remix', 'MBK' in 'Mbk Heem Remix', 'Enfor' in 'Enforcer Remix'), im
  SoundCloud-Zweig sogar im ganzen Upload-Titel.
- utils.py:1003: ein Remix mit Extended in zwei Klammern ('(Someone Remix)
  (Extended Mix)') wurde verworfen, weil nur die letzte Klammer zaehlte.
- Nachtrag 1: Mix-Namen ohne Trenner ('Mbk Heem Remix') ergaben keinen Autor.
"""

import unittest
from unittest import mock

from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.soundcloud import SoundCloudSearch
from musicautomate.shops.utils import extract_remix_author, remix_status_matches

FREMDE_REMIXER = (
    ("MBK", "Mbk Heem"), ("Ace", "Grace"), ("Kai", "Kaiser"), ("Rob", "Robin Schulz"),
    ("Sub", "Sub Zero Project"), ("Ran", "Brand"), ("Zany", "Zany Sounds"),
    ("Mark", "Marky"), ("Angerfist", "Angerfist & Miss K8"), ("Re", "Regain"),
    ("Ian", "Brian"), ("Al", "Alok"), ("Mo", "Moby"), ("Mike", "Mike Williams"),
    ("Enfor", "Enforcer"), ("Max", "Maxximize"), ("D", "Dimitri"),
)


class TestRemixerAlsGanzerName(unittest.TestCase):
    """Audit 30.11.2026, utils.py:1016 (auch :994, :1005, Nachtrag 3): der
    Remixer wurde als Teilstring verglichen, ein fremder Remix galt als derselbe."""

    def test_fremder_remixer_in_allen_zweigen(self):
        for sp, other in FREMDE_REMIXER:
            for mode in ("soundcloud", "hardtunes", "blackreaper", "bandcamp"):
                with self.subTest(sp=sp, other=other, mode=mode):
                    self.assertFalse(remix_status_matches(
                        f"Fire - {sp} Remix", f"Fire ({other} Remix)", mode))
            with self.subTest(sp=sp, other=other, mode="beatport"):
                self.assertFalse(remix_status_matches(
                    f"Fire - {sp} Remix", f"{other} Remix", "beatport"))

    def test_gleicher_remixer_in_allen_zweigen(self):
        for mode in ("soundcloud", "hardtunes", "blackreaper", "bandcamp"):
            with self.subTest(mode=mode):
                self.assertTrue(remix_status_matches(
                    "Fire - MBK Remix", "Fire (MBK Remix)", mode))
                self.assertTrue(remix_status_matches(
                    "Fire - MBK Remix", "Fire (Mbk Extended Remix)", mode))
        self.assertTrue(remix_status_matches("Fire - MBK Remix", "MBK Remix", "beatport"))
        self.assertTrue(remix_status_matches("Fire - MBK Remix", "MBK Extended Remix", "beatport"))

    def test_remixer_im_titelwort_zaehlt_nicht(self):
        # SoundCloud-Zweig suchte im ganzen Upload-Titel.
        self.assertFalse(remix_status_matches(
            "Sunrise (Sun Remix)", "Sunrise (Moon Remix)", "soundcloud"))
        self.assertFalse(remix_status_matches(
            "Halloween - Enfor Remix", "Benefice & Enfor - Halloween (Rebelion Remix)",
            "soundcloud"))

    def test_dub_und_live_remix_sind_andere_fassungen(self):
        """Audit 30.11.2026, utils.py:994: 'Mike Dub Remix' galt als laengere
        Version von 'Mike Remix'."""
        self.assertFalse(remix_status_matches("Song - Mike Remix", "Mike Dub Remix", "beatport"))
        self.assertFalse(remix_status_matches("Song - Mike Remix", "Mike Live Remix", "beatport"))
        self.assertFalse(remix_status_matches("Song - Mike Remix", "Song (Mike Dub Remix)",
                                              "soundcloud"))

    def test_remix_hinter_weiteren_klammern_wird_erkannt(self):
        """Audit 30.11.2026, utils.py:1003: '(Someone Remix) (Extended Mix)' wurde
        verworfen; ein fremder Remix mit Zusatz dahinter galt als kein Remix."""
        self.assertTrue(remix_status_matches(
            "Kick Back - Someone Remix", "Kick Back (Someone Remix) (Extended Mix)", "bandcamp"))
        self.assertTrue(remix_status_matches(
            "Kick Back - Someone Remix", "Kick Back (Someone Remix) [Free DL]", "soundcloud"))
        self.assertFalse(remix_status_matches(
            "Kick Back", "Kick Back (Someone Remix) [Free DL]", "soundcloud"))
        self.assertFalse(remix_status_matches(
            "Kick Back", "Kick Back (Someone Remix) (Extended Mix)", "bandcamp"))

    def test_nicht_remix_gegen_nicht_remix(self):
        for mode in ("soundcloud", "hardtunes", "blackreaper", "bandcamp"):
            with self.subTest(mode=mode):
                self.assertTrue(remix_status_matches("Fire", "Fire (Extended Mix)", mode))
                self.assertFalse(remix_status_matches("Fire", "Fire (Mike Remix)", mode))
        self.assertTrue(remix_status_matches("Fire", None, "bandcamp"))


class TestRemixAutor(unittest.TestCase):
    def test_autor_aus_jeder_klammer(self):
        """Audit 30.11.2026, Nachtrag 1 / utils.py:1003: nur ein Remix ganz am
        Ende des Titels ergab einen Autor."""
        self.assertEqual(extract_remix_author("Fire (Mbk Heem Remix) [FREE DL]"), "mbk heem")
        self.assertEqual(extract_remix_author("Fire (Mike Remix) (Extended Mix)"), "mike")
        self.assertEqual(extract_remix_author("Fire - Mike Remix"), "mike")
        self.assertIsNone(extract_remix_author("Fire"))
        self.assertIsNone(extract_remix_author("Fire (Remix)"))
        self.assertIsNone(extract_remix_author("Fire Remix"))


def _soundcloud(sc_title, sp_title, artist="Benefice"):
    sc = SoundCloudSearch()
    url = "https://soundcloud.com/a/x"
    with mock.patch.object(sc, "_search", return_value=[url]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, artist)), \
         mock.patch.object(sc, "_check_download", return_value=url):
        return sc.find_download(artist, sp_title, all_artists=[artist])


class TestShopsEndeZuEnde(unittest.TestCase):
    def test_soundcloud_fremder_remixer_ist_kein_fund(self):
        """Audit 30.11.2026, Nachtrag 3: 'Benefice - Halloween (Enforcer Remix)'
        galt als Fund fuer 'Halloween - Enfor Remix'."""
        self.assertIsNone(_soundcloud("Benefice - Halloween (Enforcer Remix)",
                                      "Halloween - Enfor Remix"))
        self.assertIsNone(_soundcloud("Benefice - Halloween (Maxximize Remix)",
                                      "Halloween - Max Remix"))
        self.assertIsNotNone(_soundcloud("Benefice - Halloween (Enfor Remix)",
                                         "Halloween - Enfor Remix"))

    def test_bandcamp_remix_extended_in_zwei_klammern(self):
        """Audit 30.11.2026, utils.py:1003: Bandcamp verwarf 'Kick Back
        (Someone Remix) (Extended Mix)', die gesuchte Langfassung."""
        bc = BandcampSearch()
        data = {"title": "Kick Back (Someone Remix)", "artist": "A", "track_artist": None,
                "page_artist": None, "length": 400, "mix": "Extended Mix"}
        url = "https://a.bandcamp.com/track/kick-back"
        with mock.patch.object(bc, "_search", return_value=[url]), \
             mock.patch.object(bc, "_parse_page", return_value=data):
            self.assertEqual(bc.find_upgrade("A", "Kick Back - Someone Remix", 200), (url, 400))
        bc = BandcampSearch()
        with mock.patch.object(bc, "_search", return_value=[url]), \
             mock.patch.object(bc, "_parse_page", return_value=data):
            self.assertIsNone(bc.find_upgrade("A", "Kick Back", 200))


if __name__ == "__main__":
    unittest.main()
