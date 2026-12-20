"""Kern: ein Titel, der auf ein Stil-Wort endet ('Absolute Hardcore'), findet
seine laengere Fassung auch, wenn der Shop die Mix-Angabe OHNE Klammer
schreibt (02.12.2026).

Gefunden im Echtlauf gegen Bandcamp (Fall "The Surge Project - Absolute
Hardcore"): statt des Extended Mix (252 s) wurde das Original (236 s)
genommen. Root-Cause: shops/utils.py _edit_names, Zweig 'body' (Stil-Name am
Ende des Haupttitels ist ein Fassungs-Name, kern3). Fuer 'Absolute
Hardcore' ergab das ['hardcore'], fuer 'Absolute Hardcore Extended Mix' (die
Mix-Angabe steht ohne Klammer am Ende, so schreibt es z. B. ein Bandcamp-Slug)
aber [] — das letzte Wort ist dort 'mix', das Stil-Wort wurde nicht mehr
gesehen. Beide Seiten galten als verschiedene Fassungen. Folge:
Verlust eines richtigen Funds bei jedem Titel, der auf ein Stil-Wort
endet — in Hard-Dance-Titeln haeufig."""

import unittest

from musicautomate.shops.utils import (
    _edit_names, base_title_ratio, clean_base_title, normalize, numeric_tokens_match, same_version,
)

TITLES = ("Absolute Hardcore", "This Is Hardstyle", "We Love Uptempo", "Raw Hardstyle")


def _fits(sp, cand):
    a, b = normalize(clean_base_title(sp)), normalize(clean_base_title(cand))
    return same_version(sp, cand) and base_title_ratio(a, b) >= 80 and numeric_tokens_match(a, b)


class StilWortAmTitelendeTests(unittest.TestCase):
    def test_mix_angabe_ohne_klammer_ist_dieselbe_fassung(self):
        for t in TITLES:
            for sp in (t, f"{t} - Radio Edit"):
                for cand in (f"{t} Extended Mix", f"{t} Original Mix", f"{t} Club Mix",
                             f"{t} (Extended Mix)", f"{t} - Extended Mix", f"{t} [Extended Mix]"):
                    with self.subTest(sp=sp, cand=cand):
                        self.assertEqual(_edit_names(sp), _edit_names(cand))
                        self.assertTrue(_fits(sp, cand))

    def test_slug_text_wie_ihn_bandcamp_reiht(self):
        """bandcamp.py _link_rank vergleicht den Slug als Text ohne Klammern:
        'absolute hardcore extended mix' muss zur Quelle passen, sonst wird
        das Original vor dem Extended Mix geprueft und genommen."""
        self.assertTrue(same_version("Absolute Hardcore", "absolute hardcore extended mix"))
        self.assertTrue(same_version("Absolute Hardcore", "absolute hardcore"))

    def test_jahr_oder_nummer_hinter_dem_stil_wort(self):
        """Steht hinter dem Stil-Wort noch ein Jahr oder eine Nummer ohne
        Klammer ('Absolute Hardcore 2024'), sah die Regel das Stil-Wort nicht
        mehr (letztes Wort '2024') — gegen 'Absolute Hardcore (2024)' bzw.
        '(Extended Mix) (2024)' galt das als andere Fassung (eigenes Raster
        02.12.2026, nur bei Titeln mit Stil-Wort am Ende)."""
        for t in TITLES:
            for sp, cand in ((f"{t} 2024", f"{t} (2024)"), (f"{t} 2024", f"{t} (Extended Mix) (2024)"),
                             (f"{t} 2024", f"{t} [2024]"), (f"{t} (2024)", f"{t} 2024"),
                             (f"{t} 2024", f"{t} - Extended Mix (2024)"), (f"{t} V2", f"{t} (Extended Mix) (V2)")):
                with self.subTest(sp=sp, cand=cand):
                    self.assertEqual(_edit_names(sp), _edit_names(cand))
                    self.assertTrue(same_version(sp, cand))

    def test_jahr_nur_auf_einer_seite_bleibt_eine_andere_fassung(self):
        for sp, cand in (("Absolute Hardcore", "Absolute Hardcore (Extended Mix) (2024)"),
                         ("Absolute Hardcore", "Absolute Hardcore 2024 (Extended Mix)"),
                         ("Kick Back 2024", "Kick Back Uptempo 2024")):
            with self.subTest(sp=sp, cand=cand):
                self.assertFalse(_fits(sp, cand))

    def test_zahl_zwischen_titel_und_stil_mix(self):
        """Gegenpruefung 02.12.2026 (utils.py _edit_names). Ursache: die
        erste Fassung dieser Korrektur uebersprang Zahlen nur am Ende; in
        'Feel The Hardstyle 2024 Hardstyle Extended Mix' galt der Stil-Name
        des MIX als das Stil-Wort des Titels — die Hardstyle-Fassung wurde
        Upgrade von 'Feel The Hardstyle (2024)'."""
        for sp, cand in (("Feel The Hardstyle (2024)", "Feel The Hardstyle 2024 Hardstyle Extended Mix"),
                         ("Feel The Hardstyle 2024", "Feel The Hardstyle 2024 Hardstyle Extended Mix"),
                         ("Feel The Hardstyle (2024)", "Feel The Hardstyle 2024 (Hardstyle Extended Mix)")):
            with self.subTest(sp=sp, cand=cand):
                self.assertFalse(same_version(sp, cand))

    def test_jahr_hinter_mix_angabe_ohne_klammer(self):
        """Gegenpruefung 02.12.2026: 'Absolute Hardcore 2024' gegen
        'Absolute Hardcore Club Mix 2024' — das Jahr hinter der Mix-Angabe
        verhinderte, dass sie abgetrennt wurde; der Fund ging verloren."""
        for sp, cand in (("Absolute Hardcore 2024", "Absolute Hardcore Club Mix 2024"),
                         ("Absolute Hardcore Club Mix (2024)", "Absolute Hardcore Club Mix 2024"),
                         ("This Is Hardstyle 2024", "This Is Hardstyle Original Mix 2024")):
            with self.subTest(sp=sp, cand=cand):
                self.assertEqual(_edit_names(sp), _edit_names(cand))
                self.assertTrue(same_version(sp, cand))

    def test_free_download_vorn(self):
        """Gegenpruefung 02.12.2026: mit 'FREE DOWNLOAD' vorn griff die
        Korrektur nicht (der Basistitel war kein Anfang der Wortfolge mehr)."""
        for sp, cand in (("Absolute Hardcore", "FREE DOWNLOAD: Absolute Hardcore Extended Mix"),
                         ("Absolute Hardcore Radio Edit", "FREE DOWNLOAD: Absolute Hardcore Extended Mix"),
                         ("Absolute Hardcore - Radio Edit", "FREE DOWNLOAD Absolute Hardcore (Extended Mix)")):
            with self.subTest(sp=sp, cand=cand):
                self.assertEqual(_edit_names(sp), _edit_names(cand))
                self.assertTrue(same_version(sp, cand))

    def test_titel_nur_aus_einem_stil_wort(self):
        for sp, cand in (("Hardcore", "Hardcore Extended Mix"), ("Hardcore", "Hardcore (Extended Mix)"),
                         ("Uptempo - Radio Edit", "Uptempo Extended Mix")):
            with self.subTest(sp=sp, cand=cand):
                self.assertEqual(_edit_names(sp), [])
                self.assertEqual(_edit_names(cand), [])
                self.assertTrue(same_version(sp, cand))

    def test_stil_name_nur_auf_einer_seite_bleibt_eine_andere_fassung(self):
        """Die Regel aus kern3 bleibt: 'Kick Back' ist nicht 'Kick
        Back Uptempo' — auch nicht mit Mix-Angabe ohne Klammer dahinter."""
        for sp, cand in (("Kick Back", "Kick Back Uptempo"), ("Kick Back", "Kick Back Uptempo Extended Mix"),
                         ("Kick Back", "Kick Back Uptempo (Extended Mix)"), ("Kick Back Uptempo", "Kick Back Extended Mix"),
                         ("Kick Back - Video Edit", "Kick Back Uptempo Extended Mix"),
                         ("Never Let Me Go Tonight", "Never Let Me Go Tonight Hardstyle Extended Mix")):
            with self.subTest(sp=sp, cand=cand):
                self.assertFalse(same_version(sp, cand))

    def test_gleicher_stil_name_auf_beiden_seiten(self):
        for sp, cand in (("Kick Back (Uptempo)", "Kick Back Uptempo Extended Mix"),
                         ("Kick Back Uptempo", "Kick Back Uptempo Extended Mix"),
                         ("Kick Back - Uptempo Edit", "Kick Back Uptempo Extended Mix")):
            with self.subTest(sp=sp, cand=cand):
                self.assertTrue(same_version(sp, cand))


if __name__ == "__main__":
    unittest.main()


class CreditGrenzenTests(unittest.TestCase):
    """shops/utils.py strip_credit / _edit_names — was nach der Gegenpruefung
    vom 02.12.2026 gilt.

    Bekannte Grenze (bewusst NICHT geaendert): ein Credit OHNE Klammer reicht
    bis zum Titelende und nimmt eine Mix-Angabe ohne Klammer mit ('Kick Back
    feat. X Uptempo Extended Mix' -> 'kick back'). Ein Versuch, den Credit
    vor der Mix-Angabe enden zu lassen, wurde wieder zurueckgenommen: ob
    'Uptempo' in 'feat. MC Uptempo Extended Mix' zum Namen oder zur Fassung
    gehoert, laesst sich ohne Klammer nicht sagen (neue falsche Funde), und
    die Pruefung rief sich bei mehreren Credits selbst auf (10 Credits: 6 s
    je Titel). Mit Klammer, ' - ' oder '|' greift die Regel aus kern2."""

    def test_gast_mit_stil_wort_im_namen_ist_kein_fassungs_name(self):
        """Der Credit in Klammern ist bei Spotify die Standardform: 'DJ
        Hardcore' als Gast macht den Titel nicht zur Hardcore-Fassung."""
        for sp, cand in (("Kick Back (feat. DJ Hardcore)", "Kick Back (Extended Mix)"),
                         ("Never Let Me Go Tonight [feat. MC Uptempo]", "Never Let Me Go Tonight (Extended Mix)"),
                         ("Kick Back (feat. DJ Hardcore) - Radio Edit", "Kick Back (feat. DJ Hardcore) (Extended Mix)")):
            with self.subTest(sp=sp, cand=cand):
                self.assertEqual(_edit_names(sp), [])
                self.assertTrue(_fits(sp, cand))

    def test_zwei_credits_ohne_klammer_fallen_beide_weg(self):
        for cand in ("Never Let Me Go Tonight feat. A feat. B Extended Mix", "Never Let Me Go Tonight ft. A ft. B Extended Mix"):
            with self.subTest(cand=cand):
                self.assertEqual(normalize(clean_base_title(cand)), "never let me go tonight")

    def test_viele_credits_und_sehr_lange_titel_bleiben_schnell(self):
        """Gegenpruefung 02.12.2026: die Schleife in _edit_names rief
        clean_base_title je Schritt (9000 Zeichen: 0,56 s statt 0,001 s) —
        jetzt hoechstens 32 Schritte. Shop-Titel sind frei waehlbar; kein
        Titel darf den Finder aufhalten.

        Gemessen wird die Rechenzeit dieses Prozesses (process_time), der
        beste von drei Durchgaengen: die Wanduhr riss die Grenze unter
        fremder Last gelegentlich, ohne dass der Code langsamer war
        (04.12.2026, Last 38: 1 von 3 Einzellaeufen rot)."""
        import time
        for title in ("X " + "Club Mix Hardcore 2024 " * 400,
                      "Kick Back " + " ".join(f"feat. A{i}" for i in range(12)) + " Extended Mix"):
            with self.subTest(title=title[:40]):
                best = None
                for _ in range(3):
                    t0 = time.process_time()
                    _edit_names(title)
                    same_version("Kick Back", title)
                    clean_base_title(title)
                    used = time.process_time() - t0
                    best = used if best is None else min(best, used)
                self.assertLess(best, 0.3)


if __name__ == "__main__":
    unittest.main()
