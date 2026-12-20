"""Matching-Kern (kern2): Fehler im fertigen
Kern (Audit 30.11.2026, kern2 A1-A8).

Jede Testklasse stellt den gemeldeten Ablauf nach (Kern-Funktion und, wo
der Fall es belegt, Shop Ende-zu-Ende); Waechter halten fest, dass
der echte Treffer bleibt.
"""

import unittest

from musicautomate.shops.utils import (
    artist_credit_matches, artist_names_match, artists_corroborate,
    clean_base_title, compilation_markers, extract_mix_type, mix_name_is_remix,
    normalize, remix_status_matches, same_version,
)
from tests.test_audit_kern_nachpruefung import (
    BC_URL, SHOP_MODES, _bandcamp, _beatport, _blackreaper, _spotify,
)

LANG = "Somebody That I Used To Know"


class TestA1VipMitPunkten(unittest.TestCase):
    """Audit 30.11.2026, kern2 A1: 'V.I.P.' mit Punkten wurde weder als
    Remix-Art noch als Fassungs-Zusatz erkannt — 'Tom V.I.P.' galt als
    derselbe Remix wie 'Tom Remix', eine namenlose V.I.P. als Original."""

    def test_benannte_vip_ist_nicht_der_remix(self):
        for cand in ("Fire (Tom V.I.P.)", "Fire - Tom V.I.P.", "Fire (Tom V.I.P. Mix)"):
            for mode in SHOP_MODES:
                with self.subTest(cand=cand, mode=mode):
                    self.assertFalse(remix_status_matches("Fire (Tom Remix)", cand, mode))
            with self.subTest(cand=cand, art="same_version"):
                self.assertFalse(same_version("Fire - Tom Remix", cand))
        self.assertFalse(remix_status_matches("Fire (Tom Remix)", "Tom V.I.P. Mix", "beatport"))

    def test_namenlose_vip_ist_nicht_das_original(self):
        self.assertFalse(same_version("Fire", "Fire (V.I.P.)"))
        self.assertFalse(same_version("Fire", "Fire - V.I.P."))
        for mode in SHOP_MODES:
            with self.subTest(mode=mode):
                self.assertFalse(remix_status_matches("Fire", "Fire (V.I.P.)", mode))
        self.assertTrue(mix_name_is_remix("V.I.P. Mix"))
        self.assertFalse(remix_status_matches("Fire", "V.I.P. Mix", "beatport"))

    def test_shops_ende_zu_ende(self):
        self.assertIsNone(_bandcamp("Mike", "Fire - Tom Remix", "Fire (Tom V.I.P.)", None, "Mike"))
        self.assertIsNone(_bandcamp("Mike", LANG, LANG + " (V.I.P.)", None, "Mike"))
        bp = _beatport()
        self.assertFalse(bp._mix_ok("Fire - Tom Remix", "Tom V.I.P. Mix"))
        self.assertFalse(bp._mix_ok("Fire", "V.I.P. Mix"))
        self.assertFalse(bp._mix_ok("Fire", "V.I.P."))

    def test_waechter_vip_gleich_vip(self):
        self.assertTrue(same_version("Fire (VIP)", "Fire (V.I.P.)"))
        self.assertTrue(same_version("Fire - Tom VIP", "Fire (Tom V.I.P. Mix)"))
        self.assertTrue(remix_status_matches("Fire - Tom VIP", "Fire (Tom V.I.P.)", "bandcamp"))
        self.assertTrue(remix_status_matches("Fire (Tom V.I.P.)", "Tom VIP Mix", "beatport"))


class TestA2HandleNurEinteilig(unittest.TestCase):
    """Audit 30.11.2026, kern2 A2: die Handle-Regel ('itsrestricted') galt
    auch fuer mehrteilige Namen — 'Real Life' = 'Life', 'Mike Music' =
    'Mike', der Track eines fremden Acts wurde Upgrade."""

    PAARE = (("Real Life", "Life"), ("Love Music", "Love"), ("Its Time", "Time"),
             ("Official Hardcore", "Hardcore"), ("Mike Music", "Mike"), ("Real Hard", "Hard"))

    def test_mehrteilige_namen_sind_fremd(self):
        for a, b in self.PAARE:
            with self.subTest(a=a, b=b):
                self.assertFalse(artist_names_match(a, b))
                self.assertFalse(artist_names_match(b, a))
        self.assertFalse(artists_corroborate(["Life"], ["Real Life"]))
        self.assertFalse(artist_credit_matches("Mike & Real Life", ["Mike", "Life"]))

    def test_shops_ende_zu_ende(self):
        self.assertIsNone(_bandcamp("Life", "Fire", "Fire (Extended Mix)", None, "Real Life"))
        self.assertIsNone(_bandcamp("Mike", "Fire", "Fire (Extended Mix)", None, "Mike Music"))
        self.assertIsNone(_spotify("Life", "Fire", "Real Life", "Fire - Extended Mix"))
        self.assertIsNone(_blackreaper("Life", "Fire", "Real Life - Fire (Extended Mix)"))

    def test_waechter_handle_aus_einem_wort(self):
        self.assertTrue(artist_names_match("itsrestricted", "Restricted"))
        self.assertTrue(artist_names_match("Angerfist", "angerfistofficial"))
        self.assertTrue(artist_names_match("Noise Controllers", "noisecontrollersmusic"))


class TestA3MixAngabeMitAnhang(unittest.TestCase):
    """Audit 30.11.2026, kern2 A3: eine Mix-Angabe mit Anhang im Segment
    ('Extended Mix 2024', 'Extended Mix FREE DL') ergab Mix-Art None, die lange
    Quelle verlor ihren Schutz gegen Downgrade und fremde Mix-Art."""

    def test_mix_art_wird_erkannt(self):
        for title, mix in (("Fire - Extended Mix 2024", "extended"),
                           ("Fire - Extended Mix FREE DL", "extended"),
                           ("Fire Extended Mix FREE DOWNLOAD", "extended"),
                           ("Fire - Extended Mix Remastered", "extended"),
                           ("Fire - Club Mix 2024", "club"),
                           ("Fire - Radio Edit 2024", "radio")):
            with self.subTest(title=title):
                self.assertEqual(extract_mix_type(title), mix)

    def test_lange_quelle_bleibt_geschuetzt(self):
        self.assertFalse(same_version("Fire - Extended Mix 2024", "Fire 2024 (Radio Edit)"))
        self.assertFalse(same_version("Fire - Extended Mix 2024", "Fire 2024 (Club Mix)"))
        for mode in ("bandcamp", "soundcloud"):
            with self.subTest(mode=mode):
                self.assertFalse(remix_status_matches("Fire - Extended Mix 2024", "Fire 2024 (Radio Edit)", mode))
        self.assertIsNone(_bandcamp("Mike", "Fire - Extended Mix 2024", "Fire 2024 (Club Mix)", None, "Mike"))
        self.assertIsNone(_spotify("Mike", "Fire - Extended Mix 2024", "Mike", "Fire 2024 - Club Mix"))

    def test_waechter_titelwoerter_bleiben_ohne_mix_art(self):
        for title in ("Extended Play", "Radio Silence", "Club Tropicana",
                      "Artist - Radio Silence", "Fire - Extended Play 2024"):
            with self.subTest(title=title):
                self.assertIsNone(extract_mix_type(title))
        self.assertTrue(same_version("Fire - Extended Mix 2024", "Fire 2024 (Extended Mix)"))


class TestA4RemixMitWerbeAnhang(unittest.TestCase):
    """Audit 30.11.2026, kern2 A4: 'Tom Remix FREE DOWNLOAD' / 'Out Now' /
    'Premiere' im Segment galt nicht als Remix — der Remix ersetzte das
    Original (Bandcamp-Fund)."""

    def test_remix_mit_anhang_ist_remix(self):
        for tail in ("FREE DOWNLOAD", "Out Now", "Premiere", "FREE DL"):
            cand = f"{LANG} - Tom Remix {tail}"
            for mode in SHOP_MODES:
                with self.subTest(tail=tail, mode=mode):
                    self.assertFalse(remix_status_matches(LANG, cand, mode))
            with self.subTest(tail=tail, art="same_version"):
                self.assertFalse(same_version(LANG, cand))
        self.assertIsNone(_bandcamp("Mike", LANG, LANG + " - Tom Remix FREE DOWNLOAD", None, "Mike"))

    def test_waechter_gleicher_remix_mit_anhang(self):
        self.assertTrue(remix_status_matches("Fire - Tom Remix", "Fire - Tom Remix FREE DOWNLOAD", "soundcloud"))
        self.assertEqual(clean_base_title("Fire - Tom Remix FREE DOWNLOAD"), "fire")


class TestA5CompilationInMixAngabe(unittest.TestCase):
    """Audit 30.11.2026, kern2 A5: ein Compilation-Zusatz in einem Segment,
    das eine Mix-Angabe ist ('- Mixed Version', '- DJ Mix Edit', '- Mixed by
    Tom'), wurde nicht gezaehlt; die Compilation-Fassung ersetzte das Original."""

    FORMEN = ("Mixed Version", "Mixed Edit", "DJ Mix Edit", "Continuous Mix Version", "Mixed by Tom")

    def test_segmentform_zaehlt(self):
        for form in self.FORMEN:
            with self.subTest(form=form):
                self.assertTrue(compilation_markers(f"Fire - {form}"))
                for mode in SHOP_MODES:
                    self.assertFalse(remix_status_matches(LANG, f"{LANG} - {form}", mode))
        self.assertIsNone(_bandcamp("Mike", LANG, LANG + " - Mixed Version", None, "Mike"))

    def test_waechter_titelwort(self):
        self.assertFalse(compilation_markers("Artist - Mixed Feelings"))
        self.assertFalse(compilation_markers("Mixed Feelings"))
        self.assertTrue(remix_status_matches("Mixed Feelings", "Artist - Mixed Feelings (Extended Mix)", "soundcloud"))


class TestA6ReMastered(unittest.TestCase):
    """Audit 30.11.2026, kern2 A6: 'Re-Mastered' wurde nicht als Remaster
    erkannt, same_version('Fire', 'Fire (Re-Mastered)') war True."""

    def test_re_mastered_ist_remaster(self):
        self.assertFalse(same_version("Fire", "Fire (Re-Mastered)"))
        self.assertFalse(same_version("Fire", "Fire - Re-Mastered 2011"))
        self.assertFalse(same_version("Fire", "Fire (Re Mastered)"))

    def test_waechter_gleich(self):
        self.assertTrue(same_version("Fire (Remastered)", "Fire (Re-Mastered)"))


class TestA7GrossbuchstabenAusNfkd(unittest.TestCase):
    """Audit 30.11.2026, kern2 A7: im Nicht-ASCII-Zweig von normalize blieben
    Grossbuchstaben aus NFKD stehen ('Fire™ 🔥' -> 'fireTM'), derselbe Titel
    neben einem Emoji ging verloren."""

    def test_normalize_wie_ascii_zweig(self):
        self.assertEqual(normalize("Fire™ 🔥"), "fire")
        self.assertEqual(normalize("Fire™"), "fire")
        # Neben einem Emoji wie ohne (das Ergebnis selbst ist wie im Basisstand).
        self.assertEqual(normalize("𝐅𝐢𝐫𝐞 🔥"), normalize("𝐅𝐢𝐫𝐞"))
        self.assertEqual(normalize("Hardcore №1 🔥"), normalize("Hardcore №1"))
        self.assertEqual(clean_base_title("Fire™ [FREE DL] 🔥"), "fire")

    def test_spotify_ende_zu_ende(self):
        self.assertIsNotNone(_spotify("Mike", "Fire", "Mike", "Fire™ 🔥 - Extended Mix"))

    def test_waechter_fremde_schrift_bleibt(self):
        self.assertEqual(normalize("Страшно"), "страшно")
        self.assertEqual(normalize("Tokyo 夜に駆ける"), "tokyo 夜に駆ける")


class TestA8LaenderkuerzelUa(unittest.TestCase):
    """Audit 30.11.2026, kern2 A8: 'ua' fehlte in der Laenderkuerzel-Liste,
    'Miss K8 (UA)' galt nicht mehr als 'Miss K8'."""

    def test_ua_ist_laenderkuerzel(self):
        self.assertTrue(artist_names_match("Miss K8", "Miss K8 (UA)"))
        self.assertTrue(artist_names_match("Miss K8 (UA)", "Miss K8"))
        # Spotify-Schritt: Spotify-Name gegen Spotify-Name, ein Kuerzel nur
        # auf einer Seite ist ein anderes Profil (Audit 04.12.2026, SP-01).
        self.assertIsNotNone(_spotify("Miss K8 (UA)", "Fire", "Miss K8 (UA)", "Fire - Extended Mix"))
        self.assertIsNone(_spotify("Miss K8", "Fire", "Miss K8 (UA)", "Fire - Extended Mix"))

    def test_waechter_nur_am_ende(self):
        self.assertFalse(artist_names_match("Ua Mike", "Mike"))
        self.assertFalse(artist_names_match("Miss K8 (UA)", "Miss K8 (NL)"))


if __name__ == "__main__":
    unittest.main()
