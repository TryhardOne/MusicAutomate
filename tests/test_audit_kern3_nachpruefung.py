"""Matching-Kern (kern3), Nachtrag 01.12.2026: Fehler, die nach den
kern3-Fixes C1 bis C3 noch auftraten.
"""

import contextlib
import io
import unittest

from rapidfuzz import fuzz

from musicautomate.shops.utils import base_title_ratio, clean_base_title, normalize, same_version
from tests.test_audit_soundcloud_fassung import _find as _soundcloud


def _basis(title):
    return normalize(clean_base_title(title))


def _ratio(a, b):
    return base_title_ratio(_basis(a), _basis(b))


def _quiet(fn):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn()


class TestZahlAmFassungswort(unittest.TestCase):
    """same_version('H (Dub)', 'H (Dub001)') wurde mit C1 True — die
    Zahl hinter einem Fassungswort wie Dub/Live/Mashup wurde nicht verglichen,
    SoundCloud fand '(Dub001)' fuer Spotify '(Dub)'."""

    def test_zahl_hinter_fassungswort_muss_gleich_sein(self):
        for a, b in (("H (Dub)", "H (Dub001)"), ("H (Live)", "H (Live2024)"),
                     ("H (Mashup)", "H (Mashup2024)"), ("H (Live2023)", "H (Live2024)"),
                     ("H (Dub001)", "H (Dub002)"), ("H (Live 2023)", "H (Live 2024)"),
                     ("H (Dub 001)", "H (Dub)"), ("H (Refix)", "H (Refix2024)"),
                     ("H (Megamix)", "H - Megamix 2"), ("H (Reprise)", "H (Reprise2)")):
            with self.subTest(a=a, b=b):
                self.assertFalse(same_version(a, b))
                self.assertFalse(same_version(b, a))

    def test_waechter_gleiche_zahl_bleibt_gleich(self):
        for a, b in (("H (VIP2024)", "H (VIP 2024)"), ("H (Dub001)", "H - Dub 001"),
                     ("H (Live2024)", "H [Live 2024]"),
                     ("Live2024", "Live2024 (Extended Mix)"),
                     ("H", "H (Extended Mix) [HN042]"),
                     ("H (Live)", "H (Live)")):
            with self.subTest(a=a, b=b):
                self.assertTrue(same_version(a, b))

    def test_soundcloud_ende_zu_ende(self):
        for title, sc_title in (("Halloween (Dub)", "Benefice - Halloween (Dub001)"),
                                ("Halloween (Live)", "Benefice - Halloween [Live2024]"),
                                ("Halloween (Mashup)", "Benefice - Halloween (Mashup2024)")):
            with self.subTest(sc_title=sc_title):
                url, _c, _e, logs = _quiet(lambda: _soundcloud(sc_title, title=title))
                self.assertIsNone(url, logs[-3:])


class TestSchreibvariante(unittest.TestCase):
    """_spelling_variant nahm jedes Wortpaar mit ratio >= 85 an —
    'Evolution'/'Revolution', 'Nightmare'/'Lightmare', 'Fighter'/'Lighter'
    galten als derselbe Titel."""

    def test_anderes_wort_ist_keine_schreibvariante(self):
        for a, b in (("Evolution", "Revolution"),
                     ("Nightmare On Hardcore Street", "Lightmare On Hardcore Street"),
                     ("Rise Of The Fighter", "Rise Of The Lighter"),
                     ("I Am The Destroyer", "I Am The Destroyed"),
                     ("Elevation", "Relevation"), ("Salvation", "Salivation"),
                     ("Creation", "Cremation"), ("Twisted", "Twister"),
                     ("Infinity", "Infinite"), ("Brainwasher", "Brainwashed")):
            with self.subTest(a=a, b=b):
                self.assertEqual(_ratio(a, b), 0.0)
                self.assertEqual(_ratio(b, a), 0.0)

    def test_waechter_uebliche_schreibvarianten(self):
        """Angepasst im Audit 04.12.2026, sechste Welle (Paket kz).
        Anlass: 'Hypnotized' / 'Hypnotised' (90) und 'Colour' / 'Color' (90,9)
        sind laut Wortpruefung und Anleitung derselbe Titel, scheiterten mit
        der rohen Zahl aber an Hardtunes und Blackreaper (92). Ursache: dieser
        Waechter hielt die rohe token_sort_ratio fest. Absicht: die Zahl der
        Form mit derselben Schreibung zaehlt — nie niedriger als
        token_sort_ratio, hier 100. Ausnahme 'Warrior' / 'Warior': ein
        Doppelbuchstabe bei einem Wort unter 7 Buchstaben ist oft ein anderes
        Wort ('Later' / 'Latter'), dort bleibt die rohe Zahl
        (utils._keeps_raw_ratio; hier 92,3, ueber jeder Shop-Schwelle)."""
        roh = {("Warrior", "Warior")}
        for a, b in (("Hypnotized", "Hypnotised"), ("Colour Of The Night", "Color Of The Night"),
                     ("Theatre Of Hate", "Theater Of Hate"), ("Realise", "Realize"),
                     ("Organised Chaos", "Organized Chaos"), ("Saviour", "Savior"),
                     ("Paradise", "Paradize"), ("Rebellion", "Rebelion"),
                     ("Warrior", "Warior"), ("Annihilation", "Anihilation")):
            with self.subTest(a=a, b=b):
                sa, sb = _basis(a), _basis(b)
                self.assertGreater(base_title_ratio(sa, sb), 0)
                self.assertGreaterEqual(base_title_ratio(sa, sb), fuzz.token_sort_ratio(sa, sb))
                if (a, b) in roh:
                    self.assertEqual(base_title_ratio(sa, sb), fuzz.token_sort_ratio(sa, sb))
                else:
                    self.assertEqual(base_title_ratio(sa, sb), 100)


class TestUndStattArtikel(unittest.TestCase):
    """'Wake Up And Rave' gegen 'Wake Up A Rave' wurde mit C3 gleich
    (93,3) — 'and' fiel als Verbinder weg und 'a' galt als ein Artikel mehr."""

    def test_and_gegen_artikel_ist_anderes_wort(self):
        for a, b in (("Wake Up And Rave", "Wake Up A Rave"),
                     ("Mind Of A Maniac", "Mind Of And Maniac"),
                     ("Kick And The Bass", "Kick The The Bass")):
            with self.subTest(a=a, b=b):
                self.assertEqual(_ratio(a, b), 0.0)
                self.assertEqual(_ratio(b, a), 0.0)

    def test_waechter_verbinder_und_artikel(self):
        for a, b in (("Raise & Revolt", "Raise And Revolt"), ("Rock 'n' Roll", "Rock And Roll"),
                     ("Kick & Bass", "Kick + Bass"), ("The Prophecy", "Prophecy"),
                     ("Raise & Revolt", "Raise Revolt")):
            with self.subTest(a=a, b=b):
                self.assertGreater(_ratio(a, b), 0)


class TestRandformenJahr(unittest.TestCase):
    """'(2024VIP)' (Zahl vor dem Wort) und '(2024 Extended)' galten
    weiter als Original."""

    def test_randformen_sind_andere_fassung(self):
        for kand in ("Halloween (2024VIP)", "Halloween (2024Remix)", "Halloween (2024 Extended)",
                     "Halloween (Extended 2024)"):
            with self.subTest(kand=kand):
                self.assertFalse(same_version("Halloween", kand))
                self.assertFalse(same_version(kand, "Halloween"))

    def test_waechter(self):
        self.assertTrue(same_version("Halloween (2024VIP)", "Halloween (2024VIP)"))
        self.assertTrue(same_version("Halloween (Extended 2024)", "Halloween 2024 (Extended Mix)"))
        self.assertTrue(same_version("Halloween", "Halloween (Extended)"))


class TestZahlAmFortsetzungswort(unittest.TestCase):
    """'Pt.2', 'Vol.1', 'Part2', 'Mk2' waren mit C3 ein einziges
    Token mit Ziffer und fielen samt Wort weg — 'Children Of The Night Pt. 2'
    gegen '... Pt.2' wurde 0 statt 94,3."""

    def test_gleiche_schreibweise_bleibt_gleich(self):
        """Angepasst im Audit 04.12.2026, sechste Welle (Paket kz).
        Anlass: 'Halloween Pt. 2' / 'Halloween Pt2' (86,96) ist Wort fuer Wort
        derselbe Titel mit derselben Zahl, lag aber unter der Schwelle 92 von
        Hardtunes und Blackreaper. Ursache: dieser Waechter hielt die rohe
        token_sort_ratio fest. Absicht: gleiche Woerter in gleicher
        Schreibung und gleiche Zahlen ergeben 100 — nie niedriger als
        token_sort_ratio. Dass die Zahl weiter zaehlt, pruefen die Tests mit
        verschiedenen Zahlen (kern3_titel, w6_kern_zahl)."""
        for a, b in (("Children Of The Night Pt. 2", "Children Of The Night Pt.2"),
                     ("Halloween Pt. 2", "Halloween Pt2"), ("Halloween Pt 2", "Halloween Pt.2"),
                     ("Raise Your Fist Vol. 1", "Raise Your Fist Vol.1"),
                     ("Raise Your Fist Vol 1", "Raise Your Fist Vol.1"),
                     ("Number No. 1", "Number No.1"), ("Fire Part 2", "Fire Part2"),
                     ("Machine Mk2", "Machine Mk 2"), ("The Saga Chapter 3", "The Saga Chapter.3"),
                     ("Part1 Of Me", "Part 1 Of Me")):
            with self.subTest(a=a, b=b):
                sa, sb = _basis(a), _basis(b)
                self.assertGreater(base_title_ratio(sa, sb), 0)
                self.assertGreaterEqual(base_title_ratio(sa, sb), fuzz.token_sort_ratio(sa, sb))
                self.assertEqual(base_title_ratio(sa, sb), 100)


class TestSymbolStattBuchstabe(unittest.TestCase):
    """'Ca$h Money', 'Sh!t Happens' und 'Love @ First Sight' fielen
    mit C3 auf 0 — normalize machte aus dem Symbol ein Leerzeichen ('ca h')
    bzw. strich das '@', derselbe Titel galt als verschieden."""

    def test_symbol_ist_derselbe_buchstabe(self):
        for a, b in (("Ca$h Money", "Cash Money"), ("Sh!t Happens", "Shit Happens"),
                     ("Love @ First Sight", "Love At First Sight")):
            with self.subTest(a=a, b=b):
                self.assertGreaterEqual(_ratio(a, b), 85)
                self.assertGreaterEqual(_ratio(b, a), 85)

    def test_soundcloud_ende_zu_ende(self):
        url, _c, _e, logs = _quiet(lambda: _soundcloud("Benefice - Cash Money", title="Ca$h Money"))
        self.assertIsNotNone(url, logs[-3:])

    def test_waechter(self):
        # Symbol ohne Buchstaben daneben bleibt weg.
        self.assertEqual(_basis("Money$ $100"), "money 100")
        self.assertEqual(_basis("Wow!"), "wow")


class TestRockNRoll(unittest.TestCase):
    """Fall: "Rock 'n' Roll" gegen 'Rocknroll' wurde 0 — der Verbinder
    'n' fiel weg, bevor 'rock'+'n'+'roll' zusammengesetzt werden konnte."""

    def test_zusammengeschrieben_mit_verbinder(self):
        self.assertGreater(_ratio("Rock 'n' Roll", "Rocknroll"), 0)
        self.assertGreater(_ratio("Rock N Roll Star", "Rocknroll Star"), 0)


if __name__ == "__main__":
    unittest.main()
