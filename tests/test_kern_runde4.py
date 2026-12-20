"""Kern, Nachtrag 02.12.2026 — Zusatz neben 'Extended' ohne Mix-Wort
und Jahr/Versionsnummer in eigener Klammer neben der Mix-Angabe.

Jeder Fall wurde vor der Aenderung mit der SoundCloud-Attrappe und
same_version direkt nachgestellt (seekfix1, kern6_r3).
"""
import unittest
from unittest import mock

from musicautomate.shops.utils import _edit_names, same_version

KURZ = "Kick Back"
LANG = "Never Let Me Go Tonight"
TITEL = (KURZ, LANG)

SCHLICHT = ("", " - Radio Edit", " - Video Edit", " (Video Edit)", " - Album Version",
            " - Official Version", " (Main Mix)", " (Stereo Mix)", " - Video Edit (feat. Enfor)")

ZUSATZ_EXTENDED = ("(Extended Uptempo)", "(Extended Hardstyle)", "(Extended - Uptempo)",
                   "(Extended: Uptempo)")
ZUSATZ_NUMMER = ("(Extended Mix) (2024)", "(Extended Mix) [2024]", "(Extended) (2024)",
                 "(Extended Mix) (V2)", "(Extended Mix) (Version 2)")

WAECHTER_EXTENDED = ("(Extended Mix)", "(Extended)", "(Extended Version)",
                     "[Extended Mix] (Free Download)", "(Extended Mix) [FREE DL]",
                     "(Extended Mix) (Out Now)")


def _sc(sc_title, title, all_artists=("Benefice", "Enfor")):
    from musicautomate.shops.soundcloud import SoundCloudSearch
    url = "https://soundcloud.com/u/t"
    sc = SoundCloudSearch(log=lambda _m: None)
    with mock.patch.object(sc, "_search", return_value=[url]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, "Benefice")), \
         mock.patch.object(sc, "_check_download", return_value=url):
        return sc.find_download("Benefice", title, all_artists=list(all_artists))


class TestExtendedOhneMixWortMitZusatz(unittest.TestCase):
    """utils.py:2169 _edit_name (alte Luecke + neuer Fundweg
    gegen seekfix1): ein Qualifier ohne Edit/Mix/Version ergab keinen
    Fassungs-Namen — 'Extended Uptempo' galt als schlichtes 'Extended'.
    Der schlichte Titel nahm die Uptempo-Fassung schon in seekfix1, die
    namenlosen Quellen ('Video Edit', 'Main Mix') erbten das in kern6."""

    def test_edit_name_hinter_extended(self):
        for q in ZUSATZ_EXTENDED[:1] + ZUSATZ_EXTENDED[2:]:
            with self.subTest(q=q):
                self.assertEqual(_edit_names(f"{KURZ} {q}"), ["uptempo"])
        self.assertEqual(_edit_names(f"{KURZ} (Extended Hardstyle)"), ["hardstyle"])

    def test_kein_fund_fuer_schlichte_quelle(self):
        for t in TITEL:
            for src in SCHLICHT:
                for q in ZUSATZ_EXTENDED:
                    with self.subTest(src=t + src, q=q):
                        self.assertFalse(same_version(t + src, f"{t} {q}"))
                        self.assertIsNone(_sc(f"Benefice - {t} {q}", t + src))

    def test_gleiche_variante_laenger_ist_fund(self):
        """Verlust aus kern3 (seekfix1: Fund) wird zurueckgeholt."""
        for t in TITEL:
            for src in (" (Uptempo)", " - Uptempo", " Uptempo"):
                for q in ("(Extended Uptempo)", "(Extended - Uptempo)", "(Extended: Uptempo)"):
                    with self.subTest(src=t + src, q=q):
                        self.assertTrue(same_version(t + src, f"{t} {q}"))
            self.assertTrue(same_version(t + " Hardstyle", f"{t} (Extended Hardstyle)"))
        for src in (" (Uptempo)", " - Uptempo", " Uptempo"):
            with self.subTest(src=LANG + src):
                self.assertIsNotNone(_sc(f"Benefice - {LANG} (Extended Uptempo)", LANG + src))

    def test_andere_variante_bleibt_gesperrt(self):
        for t in TITEL:
            with self.subTest(t=t):
                self.assertFalse(same_version(t + " (Uptempo)", f"{t} (Extended Hardstyle)"))


class TestNummerInEigenerKlammer(unittest.TestCase):
    """utils.py:2106 _version_years (alte Luecke + neuer
    Fundweg gegen seekfix1): eine eigene Klammer '(2024)'/'(V2)' neben der
    Mix-Angabe hat kein Fassungswort und zaehlte nicht als Jahres-Fassung;
    SoundCloud._numbers_ok prueft die Zahlen auch ohne Klammerinhalte (fuer
    '[FREE DL 2024]') und liess sie durch."""

    def test_kein_fund_fuer_schlichte_quelle(self):
        for t in TITEL:
            for src in SCHLICHT:
                for q in ZUSATZ_NUMMER:
                    with self.subTest(src=t + src, q=q):
                        self.assertFalse(same_version(t + src, f"{t} {q}"))
                        self.assertIsNone(_sc(f"Benefice - {t} {q}", t + src))

    def test_jahr_auf_beiden_seiten_bleibt_fund(self):
        for src in (" (2024)", " 2024"):
            for q in ("(Extended Mix) (2024)", "(Extended Mix) [2024]", "(Extended) (2024)"):
                with self.subTest(src=LANG + src, q=q):
                    self.assertTrue(same_version(LANG + src, f"{LANG} {q}"))
                    self.assertIsNotNone(_sc(f"Benefice - {LANG} {q}", LANG + src))

    def test_jahr_ohne_mix_angabe_unveraendert(self):
        """Ohne Mix-Angabe ist '(2024)' kein Fassungs-Zusatz dieser Regel."""
        self.assertTrue(same_version(LANG + " (2024)", LANG + " (2024)"))
        self.assertTrue(same_version(LANG + " - Extended Mix (V2)", LANG + " (Extended Mix) (V2)"))


class TestKurzjahrUndNackteNummer(unittest.TestCase):
    """utils.py:2106 _NUMBER_ONLY_PIECE_RE (neuer Fundweg seit kern6_r3,
    alte Luecke fuer den schlichten Titel):
    die erste Fassung der Regel kannte nur '2024', 'V2', 'Version 2'. Ein Jahr in
    Kurzform '(2k24)' und eine nackte Nummer '(2)'/'(1)' neben der
    Mix-Angabe zaehlten nicht; namenlose Quellen ('Video Edit', 'Main Mix',
    'Album Version') nahmen sie bei langen Titeln an (seekfix1: kein Fund),
    der schlichte Titel und der Radio Edit schon in seekfix1."""

    ZUSATZ = ("(Extended Mix) (2k24)", "(Extended Mix) [2K24]", "(Extended) (2k24)",
              "(Extended Mix) (2)", "(Extended Mix) (1)")

    def test_kein_fund_fuer_schlichte_quelle(self):
        for t in TITEL:
            for src in SCHLICHT:
                for q in self.ZUSATZ:
                    with self.subTest(src=t + src, q=q):
                        self.assertFalse(same_version(t + src, f"{t} {q}"))
                        self.assertIsNone(_sc(f"Benefice - {t} {q}", t + src))

    def test_gleicher_zusatz_bleibt_fund(self):
        for z in ("(2k24)", "(2)"):
            with self.subTest(z=z):
                self.assertTrue(same_version(f"{LANG} - Extended Mix {z}", f"{LANG} (Extended Mix) {z}"))


class TestQualitaetswortHinterExtended(unittest.TestCase):
    """Festschreibung, kein Fehler (bewusst so):
    'HQ'/'WAV'/'DL' neben einem Fassungswort bleibt eine eigene Fassung
    (Regel bei BAD_PARTS 'hq', fail-closed). '(Extended HQ)' verhaelt sich
    damit wie '(Extended Mix HQ)' seit kern6_r3 — Verlust gegen seekfix1,
    kein falscher Fund."""

    def test_gesperrt_wie_mit_mix_wort(self):
        for w in ("HQ", "WAV", "DL"):
            with self.subTest(w=w):
                self.assertFalse(same_version(LANG, f"{LANG} (Extended {w})"))
                self.assertFalse(same_version(LANG, f"{LANG} (Extended Mix {w})"))


class TestWaechterExtended(unittest.TestCase):
    """Die schlichte Langfassung bleibt ein Fund wie vorher."""

    def test_weiter_fund(self):
        for t in TITEL:
            for q in WAECHTER_EXTENDED:
                with self.subTest(t=t, q=q):
                    self.assertTrue(same_version(t, f"{t} {q}"))
                    self.assertIsNotNone(_sc(f"Benefice - {t} {q}", t))


if __name__ == "__main__":
    unittest.main()
