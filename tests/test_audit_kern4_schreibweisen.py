"""Nachzug zu kern3 (Audit 30.11.2026, kern3 C3; 01.12.2026).

Der Wort-fuer-Wort-Titelvergleich (base_title_ratio) wertet jedes andere Wort
als anderen Titel. Eine Vergleichstabelle zeigte zwei Posten, die
keine anderen Titel sind, sondern uebliche Schreibweisen DESSELBEN Titels:

* Slang-Schreibungen ('Tha'/'Da' fuer 'The', 'U' fuer 'You', 'Nite' fuer
  'Night' ...) — im Hardcore der groesste Posten (23-25 von 25 Titeln bei
  Hardtunes und SoundCloud, wenn Spotify und Shop verschieden schreiben).
* das Upload-Kuerzel '(HQ)' hinter dem Titel (72 von 75 SoundCloud-Faellen).

Beides galt vor kern3 ueber die Zeichen-Aehnlichkeit als gleich.
"""
import unittest

from musicautomate.shops.utils import base_title_ratio, clean_base_title, same_version


def ratio(a, b):
    return base_title_ratio(clean_base_title(a), clean_base_title(b))


class TestSlangSchreibweisen(unittest.TestCase):
    def test_slang_ist_dasselbe_wort(self):
        """'Fuck Tha Police' und 'Fuck The Police' sind derselbe Titel."""
        for a, b in (
            ("Fuck Tha Police", "Fuck The Police"),
            ("Welcome To Da Hood", "Welcome To The Hood"),
            ("I Need U Tonight", "I Need You Tonight"),
            ("All Nite Long", "All Night Long"),
            ("Tonite Is The Night", "Tonight Is The Night"),
            ("Ur My Sunshine", "Your My Sunshine"),
            ("Luv Is Blind", "Love Is Blind"),
            ("Thru The Fire", "Through The Fire"),
        ):
            with self.subTest(a=a, b=b):
                self.assertGreater(ratio(a, b), 0)
                self.assertEqual(ratio(a, b), ratio(b, a))
        self.assertGreaterEqual(ratio("Fuck Tha Police", "Fuck The Police"), 92)

    def test_slang_wort_ist_kein_artikel(self):
        """Gegenpruefung 01.12.2026 (shops/utils.py:1574). Root-Cause:
        'da'/'tha' wurden zu 'the' UMGESCHRIEBEN und fielen damit unter die
        Artikel-Regel 'einer mehr oder weniger ist egal'. Ein 'Da'/'Tha', dem
        auf der anderen Seite kein 'The' gegenuebersteht, ist ein echtes Wort:
        deutsches und italienisches 'da', die Wiederholungen in 'Da Da Da'."""
        for a, b in (
            ("Ich Bin Wieder Da", "Ich Bin Wieder"),
            ("Lontano Da Te", "Lontano Te"),
            ("Da Da Da Ich Lieb Dich Nicht", "Da Da Ich Lieb Dich Nicht"),
            ("Da Da Da", "Da Da"),
            ("Da Bomb", "Bomb"),
            ("Da Sound Of Hardcore", "Sound Of Hardcore"),
            ("Hardcore Tha Muzik", "Hardcore Muzik"),
            ("Fuck Tha Police", "Fuck Police"),
        ):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 0)
                self.assertEqual(ratio(b, a), 0)
        # Der echte Artikel bleibt egal, die Slang-Form gegen den Artikel gleich.
        self.assertGreater(ratio("The Bomb", "Bomb"), 0)
        self.assertGreater(ratio("Da Bomb", "The Bomb"), 0)

    def test_slang_erreicht_die_schwellen_der_shops(self):
        """Gegenpruefung 01.12.2026 (shops/utils.py:1557). Root-Cause: die
        Slang-Liste wirkte nur in der Wortpruefung, die Zahl kam weiter aus
        den rohen Titeln — 'Welcome To Da Hood' (81,1) blieb unter SoundCloud
        (85), 'All Nite Long' (88,9) unter Hardtunes/Blackreaper (92)."""
        for a, b in (
            ("Welcome To Da Hood", "Welcome To The Hood"),
            ("All Nite Long", "All Night Long"),
            ("Luv Is Blind", "Love Is Blind"),
            ("Thru The Fire", "Through The Fire"),
            ("Luv U", "Love You"),
            ("Tonite", "Tonight"),
            ("Da Sound Of Hardcore", "Tha Sound Of Hardcore"),
        ):
            with self.subTest(a=a, b=b):
                self.assertGreaterEqual(ratio(a, b), 92)
                self.assertEqual(ratio(a, b), ratio(b, a))

    def test_slang_stoert_das_zusammensetzen_nicht(self):
        """Gegenpruefung 01.12.2026 (shops/utils.py:1596). Root-Cause: die
        Umschreibung lief VOR dem Zusammensetzen getrennter Woerter — aus
        'break' + 'through' wurde nie 'breakthru'. Vorher gefundene Paare
        ('Break Thru'/'Breakthru' 95) fielen auf 0."""
        for a, b in (("Break Thru", "Breakthru"), ("Drive-Thru", "Drivethru"), ("U-Turn", "Uturn"),
                     ("Da-Da", "Dada"), ("Ur-Knall", "Urknall")):
            with self.subTest(a=a, b=b):
                self.assertGreater(ratio(a, b), 0)
                self.assertEqual(ratio(a, b), ratio(b, a))
        self.assertGreaterEqual(ratio("Break Thru", "Breakthru"), 92)

    def test_zahl_ohne_slang_paar_bleibt_die_alte(self):
        """Waechter: ohne Slang-PAAR ist die Zahl exakt token_sort_ratio wie
        bisher (kern3 C3). Nachtrag 01.12.2026 (shops/utils.py:1565).
        Root-Cause: die ausgeschriebene Form wurde gebildet, sobald irgendein
        Slang-Wort im Text stand — auch wenn BEIDE Seiten dasselbe Slang-Wort
        tragen und die Wortpruefung nur ueber Artikel oder Fassungs-Anhang
        bestand. Dort war die niedrige Zahl der letzte Schutz ('Da Hood' /
        'The Da Hood' 77,8 -> 80,0; 'Thru Fire' / 'Thru The Fire' 81,8 -> 85,7).

        Angepasst im Audit 04.12.2026, sechste Welle (Paket kz), NUR fuer die
        drei Kontrollen ohne Slang ('The Prophecy' / 'Prophecy', 'Hard Style' /
        'Hardstyle', 'Dont Stop' / "Don't Stop"). Anlass: die Anleitung nennt
        sie derselbe Titel, mit der rohen Zahl (80; 84,2) scheiterten sie an
        den Shop-Schwellen 85/92. Ursache: die Zahl kam aus den rohen Titeln.
        Absicht: besteht die Wortpruefung direkt, zaehlt die Form mit
        denselben Woertern auf beiden Seiten (100). Die Slang- und Anhang-
        Paare bleiben unveraendert bei token_sort_ratio."""
        from rapidfuzz import fuzz
        for a, b in (
            ("Da Hood", "The Da Hood"), ("Thru Fire", "Thru The Fire"), ("Da Da Da Da", "The Da Da Da Da"),
            ("Thru Nite Live", "Thru Nite"), ("Luv", "A Luv"), ("U Got Luv", "U Got Luv Hardstyle"),
        ):
            with self.subTest(a=a, b=b):
                ca, cb = clean_base_title(a), clean_base_title(b)
                self.assertGreater(base_title_ratio(ca, cb), 0)
                self.assertEqual(base_title_ratio(ca, cb), fuzz.token_sort_ratio(ca, cb))
        for a, b in (("The Prophecy", "Prophecy"), ("Hard Style", "Hardstyle"), ("Dont Stop", "Don't Stop")):
            with self.subTest(a=a, b=b):
                ca, cb = clean_base_title(a), clean_base_title(b)
                self.assertGreaterEqual(base_title_ratio(ca, cb), fuzz.token_sort_ratio(ca, cb))
                self.assertEqual(base_title_ratio(ca, cb), 100)

    def test_slang_paarung_haengt_nicht_an_der_wortfolge(self):
        """Nachtrag 01.12.2026 (shops/utils.py:1609). Root-Cause: die
        Paarung nahm gierig das erste passende Wort — stand auf der anderen
        Seite 'the' UND 'tha', entschied die Reihenfolge ueber das Ergebnis
        ('Da Bomb' / 'Tha The Bomb' 80, 'Da Bomb' / 'The Tha Bomb' 0)."""
        self.assertEqual(ratio("Da Bomb", "Tha The Bomb"), ratio("Da Bomb", "The Tha Bomb"))
        self.assertEqual(ratio("Da Bomb", "Tha The Bomb"), 0)

    def test_fremde_buchstaben_stuerzen_nicht_ab(self):
        """Nachtrag 01.12.2026 (shops/utils.py:1597): das tuerkische
        'İ' passte auf die Slang-Regex (IGNORECASE), fand aber keinen
        Schluessel — KeyError bei nicht normalisierter Eingabe."""
        self.assertGreaterEqual(base_title_ratio("Nİte Fever", "Nİte Fever"), 0)
        self.assertGreaterEqual(base_title_ratio("Nİte Fever", "Night Fever"), 0)
        self.assertGreaterEqual(base_title_ratio("Tonıte", "Tonight"), 0)

    def test_abkuerzung_mit_punkten_ist_kein_slang(self):
        """Nachtrag 01.12.2026 (shops/utils.py:1652 mit :1626).
        Root-Cause: _title_words streicht die Punkte einer Abkuerzung ('D.A.'
        -> 'da'), danach galt dieses 'da' als Slang fuer 'the' — 'Hardcore
        Will Never Die The Anthem' gegen '... D.A. Anthem' 0 -> 87 (ueber der
        SoundCloud-Schwelle). Ein Wort aus einem Token mit Punkten im Inneren
        ist eine Abkuerzung und nie ein Slang-Wort."""
        for a, b in (
            ("D.A. Hood", "The Hood"),
            ("Hardcore Will Never Die The Anthem", "Hardcore Will Never Die D.A. Anthem"),
            ("Fuck Tha Police Tonight", "Fuck D.A. Police Tonight"),
            ("Welcome To The Hood", "Welcome To D.A. Hood"),
            ("U.R. Mine", "Your Mine"),
        ):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 0)
                self.assertEqual(ratio(b, a), 0)
        # Waechter: dieselbe Abkuerzung mit und ohne Punkte bleibt dasselbe Wort
        # (wie vor der Slang-Liste), und ein Slang-Wort mit Satzpunkt bleibt Slang.
        self.assertGreater(ratio("D.A. Hood", "Da Hood"), 0)
        self.assertGreaterEqual(ratio("Love U.", "Love You"), 92)

    def test_ausschreiben_laesst_abkuerzungen_in_ruhe(self):
        """Nachtrag 01.12.2026 (shops/utils.py:1600): die Regex
        nahm den Punkt als Wortgrenze — bei gepaartem 'u' wurde 'u.s. u go'
        zu 'you.s. you go' und hob die Zahl ueber eine Schwelle."""
        from musicautomate.shops.utils import _slang_spelled_out
        self.assertEqual(_slang_spelled_out("u.s. u go", {"u"}), "u.s. you go")
        self.assertEqual(_slang_spelled_out("s.u. u", {"u"}), "s.u. you")
        self.assertEqual(_slang_spelled_out("love u.", {"u"}), "love you.")
        self.assertEqual(_slang_spelled_out("Tha Da tha", {"tha"}), "the Da the")

    def test_andere_woerter_bleiben_andere_titel(self):
        """Waechter: die Slang-Tabelle macht keine verschiedenen Titel gleich."""
        for a, b in (
            ("Into The Night", "Into The Light"),
            ("Never Let Me Go", "Never Let Go"),
            ("Tha Bomb", "Tha Bombs"),
            ("I Need U", "I Need Us"),
            ("All Nite Long", "All Nine Long"),
            ("Luv Is Blind", "Live Is Blind"),
        ):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 0)


class TestQualitaetsKuerzel(unittest.TestCase):
    def test_hq_in_klammern_ist_kein_titelwort(self):
        """'Fire (HQ)' ist 'Fire' — das Kuerzel sagt nichts ueber den Titel."""
        for title in ("Fire (HQ)", "Fire [HQ]", "Fire (High Quality)", "Fire (Extended Mix) [HQ]", "Fire [HQ] (Extended Mix)"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), "fire")
        self.assertGreaterEqual(ratio("Never Let Me Go Tonight", "Never Let Me Go Tonight (HQ)"), 92)

    def test_hq_stoert_die_fassungspruefung_nicht(self):
        self.assertTrue(same_version("Fire", "Fire (Extended Mix) [HQ]"))
        self.assertFalse(same_version("Fire", "Fire (VIP) [HQ]"))

    def test_hq_als_titelwort_bleibt(self):
        """Waechter: im Haupttitel ist 'HQ' ein Wort wie jedes andere."""
        self.assertEqual(clean_base_title("HQ"), "hq")
        self.assertEqual(clean_base_title("HQ Anthem"), "hq anthem")
        self.assertEqual(ratio("HQ Anthem", "Anthem"), 0)


if __name__ == "__main__":
    unittest.main()
