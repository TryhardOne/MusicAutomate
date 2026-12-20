"""Matching-Kern: Titel-Bereinigung und Mix-Typen (Audit 30.11.2026).

- utils.py:954 (clean_base_title): Mix-/BAD-Woerter wurden per str.replace
  als TEILSTRING gestrichen ('Meditation' -> 'm ation', 'Radioactive' ->
  'active') und auch als ganze Woerter mitten im Titel ('Pitch Black' ->
  'black', 'Radio Silence' -> 'silence') — verschiedene Titel wurden gleich.
- utils.py:847 / Nachtrag 4: '(DJ Mix)' galt als lange Mix-Art und wurde
  aus dem Basistitel gestrichen; 'Club Mix' und 'Extended Mix' galten
  gegenseitig als Upgrade.
- Nachtrag 2: extract_content_variants per Teilstring ('Instrumentalist').
"""

import unittest
from unittest import mock

from musicautomate.shops import utils
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import (
    clean_base_title, extract_content_variants, extract_mix_type,
    extract_version_flags, mix_types_compatible,
)


def _item(tid, name, dur_s, artists):
    return {
        "id": tid, "name": name, "duration_ms": dur_s * 1000,
        "artists": [{"name": a} for a in artists],
        "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"},
    }


class _FakeSpotify:
    def __init__(self, items):
        self._items = items

    def search(self, q, type="track", limit=50):
        return {"tracks": {"items": self._items}}


def _spotify(src_title, src_len, cand_title, cand_len, artist="Angerfist"):
    sps = SpotifySearch(_FakeSpotify([_item("cand", cand_title, cand_len, [artist])]))
    return sps.find_upgrade(artist, src_title, src_len)


class TestCleanBaseTitleGanzeWoerter(unittest.TestCase):
    """Audit 30.11.2026, utils.py:954: Mix-/BAD-Woerter wurden als Teilstring
    und mitten im Titel gestrichen, verschiedene Titel wurden gleich."""

    def test_keine_verstuemmelung_im_wort(self):
        for title in ("Meditation", "Executioner", "Radioactive", "Diversion",
                      "Subversion", "Haircut", "Cutthroat", "Credit", "Credits",
                      "Editor", "Shortstop", "Edition", "Persecution"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), title.lower())

    def test_ganze_woerter_im_haupttitel_bleiben(self):
        for title in ("Pitch Black", "Radio Silence", "Single Ladies",
                      "Shortcut To Hell", "Short Circuit", "Cut The Cord",
                      "Original Sin", "Version Of Me", "Extended Family",
                      "Reverb Nation", "Edit Me"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), title.lower())

    def test_verschiedene_titel_bleiben_verschieden(self):
        for a, b in (("Radioactive", "Active"), ("Pitch Black", "Black"),
                     ("Radio Silence", "Silence"), ("Diversion", "Di"),
                     ("Haircut", "Hair"), ("Short Circuit", "Circuit"),
                     ("Shortcut", "Radio"), ("Single", "Pitch")):
            with self.subTest(a=a, b=b):
                self.assertNotEqual(clean_base_title(a), clean_base_title(b))

    def test_titel_nur_aus_mix_woertern_wird_nicht_leer(self):
        for title in ("Original", "Radio", "Single", "Pitch", "Shortcut", "Version"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), title.lower())

    def test_mix_qualifier_werden_weiter_gestrichen(self):
        for title in ("Fire (Extended Mix)", "Fire - Radio Edit", "Fire [Original Mix]",
                      "Fire (Extended Mix) [FREE DL]", "Fire - Extended Mix | FREE DOWNLOAD",
                      "Fire (Club Mix)", "Fire - Original", "Fire (Radio Version)",
                      "Fire Extended Mix", "Fire (Sped Up)", "Fire (feat. Someone)",
                      "Fire (Mike Remix)", "Fire - Mike Remix", "Fire (Mike Remix) [FREE DL]",
                      "Fire (Mike Remix) (Extended Mix)"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), "fire")

    def test_mix_titel_ohne_haupttitel_bleibt_leer(self):
        # Beatport/Spotify brechen bei leerem Basistitel ohne Suche ab.
        self.assertEqual(clean_base_title("Extended Mix"), "")

    def test_dj_mix_ist_kein_mix_wort(self):
        """Audit 30.11.2026, utils.py:847: '(DJ Mix)' wurde aus dem Basistitel
        gestrichen, die gemixte Compilation-Fassung galt als derselbe Titel."""
        self.assertNotEqual(clean_base_title("Paranoia (DJ Mix)"),
                            clean_base_title("Paranoia (Original Mix)"))


class TestMixTypGanzeWoerter(unittest.TestCase):
    """Audit 30.11.2026, utils.py:954 (Nebenbefund): extract_mix_type suchte
    per Teilstring ('cut' in 'Haircut' ergab 'short')."""

    def test_teilstring_ist_kein_mix_typ(self):
        self.assertIsNone(extract_mix_type("Haircut"))
        self.assertIsNone(extract_mix_type("Shortstop"))
        self.assertIsNone(extract_mix_type("Radioactive"))
        self.assertEqual(extract_mix_type("Fire (Extended Mix)"), "extended")
        self.assertEqual(extract_mix_type("Extended Mix"), "extended")
        self.assertEqual(extract_mix_type("Fire - Radio Edit"), "radio")

    def test_dj_mix_ist_keine_lange_mix_art(self):
        """Audit 30.11.2026, utils.py:847: 'DJ Mix' galt als lange Mix-Art."""
        self.assertNotEqual(extract_mix_type("Paranoia (DJ Mix)"), "dj")
        self.assertEqual(extract_mix_type("Paranoia (DJ Edit)"), "dj")

    def test_lange_quelle_nur_gleiche_mix_art(self):
        """Audit 30.11.2026, Nachtrag 4: Extended und Club Mix galten
        gegenseitig als Upgrade."""
        self.assertFalse(mix_types_compatible("extended", "club"))
        self.assertFalse(mix_types_compatible("club", "extended"))
        self.assertTrue(mix_types_compatible("extended", "extended"))
        self.assertTrue(mix_types_compatible("radio", "club"))
        self.assertTrue(mix_types_compatible("original", "extended"))
        self.assertTrue(mix_types_compatible(None, "extended"))
        self.assertFalse(mix_types_compatible("extended", "original"))


class TestVariantenGanzeWoerter(unittest.TestCase):
    def test_instrumentalist_ist_kein_instrumental(self):
        """Audit 30.11.2026, Nachtrag 2: 'Instrumentalist' ergab {'instrumental'}."""
        self.assertEqual(extract_content_variants("Instrumentalist"), set())
        self.assertEqual(extract_content_variants("Fire (Instrumental)"), {"instrumental"})
        self.assertEqual(extract_content_variants("Fire (A Cappella)"), {"acapella"})
        self.assertFalse(utils.content_variant_matches(
            "Instrumentalist", "Instrumentalist (Instrumental)"))

    def test_versions_flags_nur_als_ganzes_wort(self):
        """Audit 30.11.2026, beatport.py:648 (Ursache im Kern): 'Reverberation'
        ergab {'reverb'}, 'Nightcore Anthem' ist ein Titelwort."""
        self.assertEqual(extract_version_flags("Reverberation"), set())
        self.assertEqual(extract_version_flags("Tiktoker"), set())
        self.assertEqual(extract_version_flags("Fire (Slowed + Reverb)"), {"slowed", "reverb"})


class TestSpotifyTauschtKeineFremdenTitel(unittest.TestCase):
    """Audit 30.11.2026, utils.py:954: Spotify tauschte 'Radioactive' gegen
    'Active' desselben Artists (verstuemmelter Basistitel)."""

    def test_verstuemmelte_titel_werden_nicht_getauscht(self):
        for src, cand in (("Radioactive", "Active"), ("Radio Silence", "Silence"),
                          ("Haircut", "Hair"), ("Diversion", "Di"),
                          ("Shortcut To Hell", "To Hell"), ("Single Ladies", "Ladies")):
            with self.subTest(src=src):
                self.assertIsNone(_spotify(src, 200, cand, 300))

    def test_gleicher_titel_extended_bleibt_upgrade(self):
        self.assertIsNotNone(_spotify("Meditation", 200, "Meditation - Extended Mix", 300))
        self.assertIsNotNone(_spotify("Radio Silence - Radio Edit", 200,
                                      "Radio Silence (Extended Mix)", 300))


class TestSpotifyDjMixUndClubMix(unittest.TestCase):
    def test_dj_mix_ersetzt_kein_original(self):
        """Audit 30.11.2026, utils.py:847: 'Paranoia (DJ Mix)' 400 s ersetzte
        'Paranoia (Original Mix)' 240 s per Swap."""
        for src in ("Paranoia (Original Mix)", "Paranoia", "Paranoia - Radio Edit",
                    "Paranoia (Extended Mix)"):
            with self.subTest(src=src):
                self.assertIsNone(_spotify(src, 240, "Paranoia (DJ Mix)", 400, artist="A"))

    def test_dj_mix_gegen_dj_mix_bleibt_moeglich(self):
        self.assertIsNotNone(_spotify("Paranoia (DJ Mix)", 240, "Paranoia (DJ Mix)", 400, artist="A"))

    def test_extended_und_club_tauschen_sich_nicht(self):
        """Audit 30.11.2026, Nachtrag 4: 'Rush (Extended Mix)' wurde durch
        'Rush (Club Mix)' ersetzt und umgekehrt."""
        self.assertIsNone(_spotify("Rush (Extended Mix)", 300, "Rush (Club Mix)", 360, artist="A"))
        self.assertIsNone(_spotify("Rush - Club Mix", 300, "Rush (Extended Mix)", 360, artist="A"))
        self.assertIsNotNone(_spotify("Rush - Radio Edit", 200, "Rush (Club Mix)", 360, artist="A"))


class TestHardtunesPitchBlack(unittest.TestCase):
    """Audit 30.11.2026, hardtunes.py:119 (Ursache utils.py:954): aus 'Pitch
    Black' wurde 'black', 'Angerfist - Black (Extended Mix)' galt als Fund."""

    def test_anderer_titel_desselben_artists_ist_kein_fund(self):
        url = "https://www.hardtunes.com/tunes/1-angerfist-black-extended-mix"
        ht = HardtunesSearch()
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page",
                               return_value=("Angerfist - Black (Extended Mix)", "", 420)):
            self.assertIsNone(ht.find_upgrade("Angerfist", "Pitch Black", 210))

    def test_derselbe_titel_bleibt_fund(self):
        url = "https://www.hardtunes.com/tunes/1-angerfist-pitch-black-extended-mix"
        ht = HardtunesSearch()
        with mock.patch.object(ht, "_search", return_value=[url]), \
             mock.patch.object(ht, "_parse_page",
                               return_value=("Angerfist - Pitch Black (Extended Mix)", "", 420)):
            self.assertEqual(ht.find_upgrade("Angerfist", "Pitch Black", 210), (url, 420))


if __name__ == "__main__":
    unittest.main()
