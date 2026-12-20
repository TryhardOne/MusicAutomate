"""Matching-Kern (kern3 C1/C2): Fassungs-Zusaetze, die same_version
nicht sah.

C1: ein Fassungswort mit direkt angehaengter Zahl ('VIP2024', 'Dub001').
C2: eine Mix-Angabe mit Jahreszahl ('(2024 Version)', '(2024 Edit)').
"""

import contextlib
import io
import unittest

from musicautomate.shops.utils import same_version
from tests.test_audit_hardtunes_blackreaper_titel import _hardtunes
from tests.test_audit_kern_nachpruefung import _bandcamp

A = "Angerfist"


def _quiet(fn):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn()


class TestC1FassungswortMitZahl(unittest.TestCase):
    """kern3 C1: same_version('Halloween', 'Halloween (VIP2024)') war True — ein
    Fassungswort mit angehaengter Zahl ('VIP2024', 'Remix2024', 'Dub001') zaehlte
    nicht als Zusatz, nur SoundCloud fing es ueber eigene Tag-Bereinigung ab."""

    ZUSAETZE = ("VIP2024", "Remix2024", "RMX2024", "Rework2024", "Mashup2024",
                "Live2024", "Dub001", "Part2024", "Edit2024", "Flip001",
                "Bootleg2023", "Remastered2012", "Nightcore2024")

    def test_verschmolzene_fassung_ist_andere_fassung(self):
        for zusatz in self.ZUSAETZE:
            for kand in (f"Halloween ({zusatz})", f"Halloween - {zusatz}", f"Halloween [{zusatz}]"):
                with self.subTest(kand=kand):
                    self.assertFalse(same_version("Halloween", kand))
                    self.assertFalse(same_version(kand, "Halloween"))

    def test_zahl_zaehlt_wie_mit_leerzeichen(self):
        # Verschmolzen und getrennt geschrieben ist dieselbe Fassung.
        for a, b in (("Halloween (VIP2024)", "Halloween (VIP 2024)"),
                     ("Halloween (VIP2024)", "Halloween (VIP2024)"),
                     ("Halloween - Dub001", "Halloween (Dub 001)"),
                     ("Halloween (Part2)", "Halloween (Part 2)")):
            with self.subTest(a=a, b=b):
                self.assertTrue(same_version(a, b))
        # Andere Zahl bzw. ohne Zahl: andere Fassung.
        self.assertFalse(same_version("Halloween (VIP2024)", "Halloween (VIP)"))
        self.assertFalse(same_version("Halloween (Remix2024)", "Halloween (Remix2023)"))

    def test_waechter_titelwort_auf_beiden_seiten(self):
        # Wie 'Live Forever': steht das Wort auf beiden Seiten, ist es Titel.
        for a, b in (("Live2024", "Live2024 (Extended Mix)"),
                     ("VIP2024", "VIP2024 (Extended Mix)"),
                     ("Dub001", "Dub001 - Extended Mix")):
            with self.subTest(a=a, b=b):
                self.assertTrue(same_version(a, b))
        # Eine Zahl an einem gewoehnlichen Wort ist kein Zusatz.
        self.assertTrue(same_version("Halloween", "Halloween (Extended Mix) [HN042]"))
        self.assertTrue(same_version("Fire", "Fire [HARD042]"))

    def test_waechter_shops_ende_zu_ende(self):
        # Waechter: Bandcamp/Hardtunes verwerfen das schon ueber die Zahl im
        # Basistitel (numeric_tokens_match); das bleibt so.
        self.assertIsNone(_quiet(lambda: _bandcamp(A, "Halloween", "Halloween (VIP2024)", None, A)))
        self.assertIsNone(_quiet(lambda: _hardtunes(A, "Halloween", f"{A} - Halloween (Dub001)")[1]))


class TestC2MixAngabeMitJahreszahl(unittest.TestCase):
    """kern3 C2: same_version('Never Let Me Go Tonight', 'Never Let Me Go Tonight
    (2024 Version)') war True — eine Fassung mit Jahreszahl ist eine Neuauflage,
    galt aber als das Original."""

    def test_jahres_fassung_ist_andere_fassung(self):
        for kand in ("Never Let Me Go Tonight (2024 Version)", "Never Let Me Go Tonight (2024 Edit)",
                     "Never Let Me Go Tonight (2024 Mix)", "Never Let Me Go Tonight - 2024 Version",
                     "Never Let Me Go Tonight (Version 2024)", "Never Let Me Go Tonight [2024 Edit]",
                     "Never Let Me Go Tonight (2024 Extended Mix)", "Never Let Me Go Tonight (1999 Rework)",
                     "Never Let Me Go Tonight (2024 Remaster)"):
            with self.subTest(kand=kand):
                self.assertFalse(same_version("Never Let Me Go Tonight", kand))
                self.assertFalse(same_version(kand, "Never Let Me Go Tonight"))
        self.assertFalse(same_version("Fire (Radio Edit)", "Fire (2024 Extended Mix)"))

    def test_gleiche_jahreszahl_auf_beiden_seiten(self):
        self.assertTrue(same_version("Fire (2024 Version)", "Fire (2024 Version)"))
        self.assertTrue(same_version("Fire - 2024 Edit", "Fire (2024 Extended Mix)"))
        self.assertFalse(same_version("Fire (2024 Version)", "Fire (2023 Version)"))
        self.assertFalse(same_version("Fire (2024 Edit)", "Fire (2023 Edit)"))

    def test_waechter_jahreszahl_im_haupttitel(self):
        # Eine Jahreszahl im Haupttitel ist kein Fassungs-Zusatz.
        for a, b in (("1999", "1999 (Extended Mix)"), ("Summer 2012", "Summer 2012 (Extended Mix)"),
                     ("Summer 2012", "Summer 2012 - Radio Edit"), ("2024", "2024 (Original Mix)"),
                     ("Fire - Extended Mix 2024", "Fire 2024 (Extended Mix)")):
            with self.subTest(a=a, b=b):
                self.assertTrue(same_version(a, b))
        # Schlichtes '(Edit)' ohne Jahr bleibt harmlos; Zahl ohne Mix-Wort ist
        # keine Mix-Angabe (die Zahl prueft numeric_tokens_match).
        self.assertTrue(same_version("Halloween", "Halloween (Edit)"))
        self.assertTrue(same_version("Fire", "Fire (2024)"))
        self.assertTrue(same_version("Fire", "Fire (Extended Mix) [HN2024]"))

    def test_waechter_shops_ende_zu_ende(self):
        # Waechter wie bei C1: die Jahreszahl im Basistitel verwerfen die Shops schon.
        self.assertIsNone(_quiet(lambda: _bandcamp(A, "Never Let Me Go Tonight",
                                                   "Never Let Me Go Tonight (2024 Version)", None, A)))
        self.assertIsNone(_quiet(lambda: _hardtunes(A, "Fire", f"{A} - Fire (2024 Edit)")[1]))


if __name__ == "__main__":
    unittest.main()
