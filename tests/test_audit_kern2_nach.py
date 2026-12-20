"""Matching-Kern (kern2): Nachtraege (Audit 30.11.2026,
kern2).

Jede Testklasse stellt den gemeldeten Fall nach; Waechter halten fest, dass
nichts darueber hinaus lockerer oder strenger wird.
"""

import contextlib
import io
import unittest

from musicautomate.shops import utils
from musicautomate.shops.utils import (
    artist_names_match, base_title_ratio, clean_base_title, extract_mix_type,
    mix_types_compatible, normalize, remix_status_matches, same_version,
)
from tests.test_audit_hardtunes_blackreaper_titel import _blackreaper as _br, _hardtunes
from tests.test_audit_kern_nachpruefung import _bandcamp, _beatport, _blackreaper, _spotify
from tests.test_audit_soundcloud_fassung import _find as _soundcloud

A = "Angerfist"


def _quiet(fn):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn()


def _funde(src, cand, src_len=300, cand_len=400):
    """Fund je Shop (Bandcamp, Hardtunes, Spotify, SoundCloud) fuer Quelle
    'src' gegen Angebot 'cand' desselben Artists."""
    return {
        "bc": bool(_quiet(lambda: _bandcamp(A, src, cand, "", A, src_len=src_len, length=cand_len))),
        "ht": bool(_quiet(lambda: _hardtunes(A, src, f"{A} - {cand}", length=cand_len, spotify_len=src_len)[1])),
        "sp": bool(_quiet(lambda: _spotify(A, src, A, cand, src_len=src_len, cand_len=cand_len))),
        "sc": bool(_quiet(lambda: _soundcloud(cand, sc_artist=A, artist=A, title=src)[0])),
    }


class TestLongVersionMixTyp(unittest.TestCase):
    """Audit 30.11.2026, kern2: '(Long Version)'/'(Full Version)'
    hatte keinen Mix-Typ; seit 'long'/'full' aus dem Basistitel fallen,
    tauschten die Shops eine Long Version gegen Club Mix, Floorfiller oder
    einen Radio Edit."""

    def test_mix_typ(self):
        for title in ("Fire (Long Version)", "Fire - Long Version", "Fire (Long Mix)",
                      "Fire (Full Version)", "Fire (Long Edit)"):
            with self.subTest(title=title):
                self.assertEqual(extract_mix_type(title), "long")

    def test_long_version_nicht_gegen_andere_mix_art(self):
        for src, cand in (("Fire (Long Version)", "Fire (Club Mix)"),
                          ("Fire (Long Version)", "Fire (Club Extended Mix)"),
                          ("Fire (Long Version)", "Fire (Floorfiller Extended Mix)"),
                          ("Fire (Long Version)", "Fire (Radio Edit)"),
                          ("Fire (Full Version)", "Fire (Club Mix)")):
            with self.subTest(src=src, cand=cand):
                self.assertFalse(same_version(src, cand))
                self.assertEqual(_funde(src, cand), dict.fromkeys(("bc", "ht", "sp", "sc"), False))

    def test_beatport_long_version_nicht_gegen_club_oder_radio(self):
        bp = _beatport()
        self.assertFalse(bp._mix_ok("Fire (Long Version)", "Club Mix", "Fire"))
        self.assertFalse(bp._mix_ok("Fire (Long Version)", "Radio Edit", "Fire"))

    def test_waechter_gewinn_bleibt(self):
        # B6/B10: die Long/Full Version ist ein Upgrade fuer Original und Radio Edit.
        for src, cand in (("Fire", "Fire (Long Version)"), ("Fire (Radio Edit)", "Fire (Full Version)"),
                          ("Fire (Long Version)", "Fire (Long Version)")):
            with self.subTest(src=src, cand=cand):
                self.assertTrue(same_version(src, cand))
                self.assertEqual(_funde(src, cand, src_len=200), dict.fromkeys(("bc", "ht", "sp", "sc"), True))

    def test_waechter_long_version_gegen_extended_und_original(self):
        """Eine Long Version ist die allgemeine Langfassung: Extended Mix und
        Original Mix desselben Tracks nahmen Spotify und Beatport schon in
        stand1 als Fund — das bleibt so. Umgekehrt (Extended -> Long) nicht."""
        bp = _beatport()
        for cand, mix in (("Fire (Extended Mix)", "Extended Mix"), ("Fire (Original Mix)", "Original Mix")):
            with self.subTest(cand=cand):
                self.assertTrue(same_version("Fire (Long Version)", cand))
                self.assertTrue(_spotify(A, "Fire (Long Version)", A, cand, src_len=300, cand_len=400))
                self.assertTrue(bp._mix_ok("Fire (Long Version)", mix, "Fire"))
        self.assertFalse(mix_types_compatible("extended", "long"))
        self.assertFalse(same_version("Fire (Extended Mix)", "Fire (Long Version)"))


class TestMatheSchrift(unittest.TestCase):
    """Audit 30.11.2026, kern2: Mathe-Schrift verlor ihre
    Grossbuchstaben ('𝐅𝐢𝐫𝐞' -> 'ire'), neben einem Emoji galten '𝐅𝐢𝐫𝐞 🔥'
    und '𝐇𝐢𝐫𝐞 🔥' als derselbe Titel."""

    def test_mathe_schrift_wird_gefaltet(self):
        self.assertEqual(normalize("𝐅𝐢𝐫𝐞 🔥"), "fire")
        self.assertEqual(normalize("𝐅𝐢𝐫𝐞"), "fire")
        self.assertEqual(normalize("𝐇𝐢𝐫𝐞 🔥"), "hire")
        self.assertEqual(normalize("𝐅𝐈𝐑𝐄 🔥"), "fire")

    def test_verschiedene_titel_bleiben_verschieden(self):
        for src, cand in (("𝐅𝐢𝐫𝐞 🔥", "𝐇𝐢𝐫𝐞 🔥 (Extended Mix)"), ("𝐌𝐨𝐨𝐧 ★", "𝐍𝐨𝐨𝐧 ★ (Extended Mix)"),
                          ("𝐃𝐞𝐚𝐝 🔥", "𝐑𝐞𝐚𝐝 🔥 (Extended Mix)")):
            with self.subTest(src=src, cand=cand):
                self.assertFalse(_spotify(A, src, A, cand))
                self.assertFalse(_quiet(lambda: _bandcamp(A, src, cand, "", A)))
                self.assertFalse(_quiet(lambda: _soundcloud(cand, sc_artist=A, artist=A, title=src)[0]))

    def test_waechter(self):
        self.assertTrue(_spotify(A, "𝐅𝐢𝐫𝐞 🔥", A, "𝐅𝐢𝐫𝐞 🔥 (Extended Mix)"))
        self.assertEqual(normalize("Fire™ 🔥"), "fire")
        self.assertEqual(normalize("ﾊﾞﾝﾄﾞ"), "バンド")
        self.assertEqual(normalize("Мой"), "мой")
        self.assertEqual(normalize("ﬁre"), "fire")


class TestNamenloserRemixMitWerbung(unittest.TestCase):
    """Audit 30.11.2026, kern2: ein namenloser Remix/VIP mit
    Werbe-Anhang ('- Remix FREE DL') galt in remix_status_matches als
    Original."""

    def test_namenlos_mit_anhang_ist_remix(self):
        for cand in ("Fire - Remix FREE DL", "Fire - VIP FREE DOWNLOAD", "Fire - Remix Premiere",
                     "Fire - Bootleg Out Now", "Fire - Tom Remix Out Now Extended Mix"):
            with self.subTest(cand=cand):
                self.assertFalse(remix_status_matches("Fire", cand, "bandcamp"))

    def test_waechter(self):
        self.assertTrue(remix_status_matches("Fire", "Fire - Extended Mix FREE DL", "bandcamp"))
        self.assertTrue(remix_status_matches("Fire", "Fire - Out Now", "bandcamp"))
        self.assertTrue(remix_status_matches("Fire - Remix", "Fire - Remix FREE DL", "bandcamp"))
        self.assertTrue(remix_status_matches("Fire - Tom Remix", "Fire - Tom Remix Out Now Extended Mix", "bandcamp"))
        self.assertFalse(remix_status_matches("Fire - Tom Remix", "Fire - Jerry Remix Out Now Extended Mix", "bandcamp"))


class TestApostrophVierZeichen(unittest.TestCase):
    """Audit 30.11.2026, kern2: das B7-Gate wertete "Goin'"/'Going',
    "Doin'"/'Doing', "Bein'"/'Being' als Wort-Verlaengerung (Ausnahme erst ab
    5 Zeichen); Blackreaper verlor 'Going Down' fuer "Goin' Down"."""

    def test_vier_zeichen_apostroph(self):
        for a, b in (("goin down", "going down"), ("doin it right", "doing it right"),
                     ("bein free", "being free")):
            with self.subTest(a=a, b=b):
                self.assertGreater(base_title_ratio(a, b), 92)

    def test_blackreaper_ende_zu_ende(self):
        self.assertIsNotNone(_blackreaper(A, "Goin' Down", "Angerfist - Going Down (Extended Mix)"))

    def test_waechter(self):
        for a, b in (("kin", "king"), ("revolution", "revolutions"), ("dead", "deadly")):
            with self.subTest(a=a, b=b):
                self.assertEqual(base_title_ratio(a, b), 0.0)


class TestKyrillischGriechisch(unittest.TestCase):
    """Audit 30.11.2026, kern2: seit B13 trennten 'Ёлка'/'Елка' und
    'Ελληνικά'/'ΕΛΛΗΝΙΚΑ' (Grossschrift ohne Tonos) — Artist und Titel gingen
    in allen Shops verloren."""

    def test_gleich(self):
        for a, b in (("Ёлка", "Елка"), ("ЁЛКА", "Елка"), ("Ελληνικά", "ΕΛΛΗΝΙΚΑ"),
                     ("Жёсткий Рейв", "Жесткий Рейв")):
            with self.subTest(a=a, b=b):
                self.assertTrue(artist_names_match(a, b))
                self.assertEqual(base_title_ratio(clean_base_title(a), clean_base_title(b)), 100)

    def test_shops_ende_zu_ende(self):
        self.assertTrue(_spotify("Ёлка", "Fire", "Елка", "Fire (Extended Mix)"))
        self.assertIsNotNone(_blackreaper(A, "Ελληνικά", "Angerfist - ΕΛΛΗΝΙΚΑ (Extended Mix)"))

    def test_waechter(self):
        self.assertFalse(artist_names_match("Мой", "Мои"))
        self.assertFalse(artist_names_match("バンド", "ハンド"))
        self.assertFalse(artist_names_match("Їжак", "Іжак"))
        self.assertEqual(normalize("Мой"), "мой")


class TestExtractMixTypeDocstring(unittest.TestCase):
    """Audit 30.11.2026, kern2: der Docstring von extract_mix_type
    nannte die A3-Regel (Treffer, der selbst auf Mix/Edit/Version endet,
    auch mit Anhang) nicht."""

    def test_docstring_nennt_a3(self):
        self.assertIn("auch mit Anhang", " ".join(utils.extract_mix_type.__doc__.split()))


if __name__ == "__main__":
    unittest.main()
