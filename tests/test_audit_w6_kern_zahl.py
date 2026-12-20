"""Kern: was die Wortpruefung als denselben Titel wertet, scheitert nicht an der Zahl
(Audit 04.12.2026, sechste Welle, Paket kz).

Anlass: Die Anleitung verspricht, dass Titel Wort fuer Wort verglichen werden
und zusammen/getrennt geschriebene Woerter ('Hard Style' / 'Hardstyle'),
'Pt.' / 'Part', ein Artikel mehr oder weniger, Apostroph-Formen ('Dont' /
"Don't"), Umschrift und Schreibvarianten ('Hypnotized' / 'Hypnotised')
derselbe Titel sind. utils._same_title_words wertet so, base_title_ratio gab
danach aber die rohe token_sort_ratio zurueck, und die Shops vergleichen sie
mit festen Schwellen (SoundCloud 85, Hardtunes und Blackreaper 92, Bandcamp
und Genre-Erkennung 80): "Don't Stop" / 'Dont Stop' 84,2, 'Hard Style
Nation' / 'Hardstyle Nation' 66,7, 'The Prophecy' / 'Prophecy' 80 — der Shop
verwarf denselben Titel.

Ursache: Die Zahl wurde aus den rohen Titeln gerechnet; nur Slang-Paare und
Verbinder hatten schon eine kanonische Form (KT-05, kern4).

Absicht: Besteht die Wortpruefung DIREKT (nicht ueber einen Fassungs-Anhang),
zaehlt zusaetzlich die Form, in der beide Seiten dieselben Woerter in
derselben Schreibung tragen — nie niedriger als bisher. Schutz bleibt: ein
Fassungs-Anhang ('Thru Nite Live' / 'Thru Nite'), ein Slang-Wort zusammen mit
einem Artikel mehr ('Da Hood' / 'The Da Hood'), eine andere Zahl ('Trip Pt. 2'
/ 'Trip Part 3') behalten die bisherige Zahl. Das Urteil der Wortpruefung
selbst aendert sich nicht: was sie ablehnt, bleibt 0.
"""
import os
import unittest
from unittest import mock

os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")

from rapidfuzz import fuzz

from musicautomate.shops.utils import (
    _same_title_words, base_title_ratio, clean_base_title, normalize,
)
from tests.test_kern_titel_1204 import _bc_title_ok, _hardtunes, _sc

ARTISTS = ["Mike Test"]


def base(t):
    return normalize(clean_base_title(t))


def ratio(a, b):
    return base_title_ratio(base(a), base(b))


# Je Gleichsetzung der Wortpruefung Paare, die im Vergleichsstand unter 92
# lagen (Zahl dahinter).
GLEICHSETZUNGEN = {
    "apostroph": (("Don't Stop", "Dont Stop"),             # 84,2
                  ("Can't Stop The Rave", "Cant Stop The Rave")),   # 91,9
    "umschrift": (("Schön", "Schoen"),),                   # 90,9
    "abkuerzung": (("Trip Pt. 2", "Trip Part 2"),          # 85,7
                   ("Good Vs Evil", "Good Versus Evil")),  # 85,7
    "zusammen_getrennt": (("Hard Style Nation", "Hardstyle Nation"),),   # 66,7
    "schreibvariante": (("Hypnotized", "Hypnotised"),      # 90,0
                        ("Colour", "Color")),              # 90,9
    "artikel": (("The Prophecy", "Prophecy"),              # 80,0
                ("The Sound Of Silence", "Sound Of Silence"),   # 88,9
                ("The Rave", "Rave")),                     # 66,7
}


class TestKernGleichsetzungen(unittest.TestCase):
    """Je Gleichsetzung von _same_word_lists: beide Richtungen, gleiche Zahl,
    ueber jeder Shop-Schwelle; das Urteil der Wortpruefung bleibt True."""

    def _pruefe(self, art):
        for a, b in GLEICHSETZUNGEN[art]:
            with self.subTest(a=a, b=b):
                self.assertTrue(_same_title_words(base(a), base(b)))
                self.assertTrue(_same_title_words(base(b), base(a)))
                self.assertGreaterEqual(ratio(a, b), 92)
                self.assertEqual(ratio(a, b), ratio(b, a))

    def test_apostroph(self):
        self._pruefe("apostroph")

    def test_umschrift(self):
        """Angepasst in der neunten Welle (Paket w9, Teil 2): die Umschrift
        bleibt dasselbe Wort, behaelt aber die rohe Zahl (90,9), weil ein 'e'
        hinter a/o/u ebenso oft ein anderes Wort macht ('Venues' / 'Venus',
        utils._keeps_raw_ratio); vorher hier >= 92 (angehoben auf 100)."""
        for a, b in GLEICHSETZUNGEN["umschrift"]:
            with self.subTest(a=a, b=b):
                self.assertTrue(_same_title_words(base(a), base(b)))
                self.assertTrue(_same_title_words(base(b), base(a)))
                self.assertEqual(ratio(a, b), fuzz.token_sort_ratio(base(a), base(b)))
                self.assertEqual(ratio(a, b), ratio(b, a))

    def test_abkuerzung(self):
        self._pruefe("abkuerzung")

    def test_zusammen_getrennt(self):
        self._pruefe("zusammen_getrennt")

    def test_schreibvariante(self):
        self._pruefe("schreibvariante")

    def test_artikel(self):
        self._pruefe("artikel")

    def test_mehrere_gleichsetzungen_zugleich(self):
        """Artikel + Apostroph + Abkuerzung in einem Titel."""
        self.assertGreaterEqual(ratio("The Don't Stop Pt. 2", "Dont Stop Part 2"), 92)
        self.assertGreaterEqual(ratio("Dont Stop Part 2", "The Don't Stop Pt. 2"), 92)

    def test_nie_niedriger_als_bisher(self):
        """Gleich geschriebene Titel bleiben 100, Wortfolge bleibt 100."""
        self.assertEqual(ratio("Fire Rages On", "Rages On Fire"), 100)
        self.assertEqual(ratio("Colour Of Night", "Color Of Night"), 100)


class TestShopsUeberIhreVergleichsfunktion(unittest.TestCase):
    """Je Shop ein Paar, das im Vergleichsstand nur an der Zahl scheiterte
    (Schritt 1), ueber den echten Weg mit Attrappen."""

    def test_soundcloud(self):
        # 84,2 < 85: 'SoundCloud: Titel passt nicht'
        self.assertIsNotNone(_sc("Don't Stop", "Mike Test - Dont Stop (Extended Mix)", ARTISTS))
        self.assertIsNotNone(_sc("The Prophecy", "Mike Test - Prophecy (Extended Mix)", ARTISTS))

    def test_hardtunes(self):
        # 84,2 bzw. 85,7 < 92: 'Hardtunes: Titel passt nicht'
        self.assertIsNotNone(_hardtunes("Mike Test", "Don't Stop", "Mike Test - Dont Stop (Extended Mix)"))
        self.assertIsNotNone(_hardtunes("Mike Test", "Trip Pt. 2", "Mike Test - Trip Part 2 (Extended Mix)"))

    def test_blackreaper(self):
        # 80,0 < 92: "Blackreaper: Titel passt nicht ('Prophecy (Extended Mix)')"
        from tests.test_audit_hardtunes_blackreaper_titel import _blackreaper
        _br, res, _url = _blackreaper("Mike Test", "The Prophecy", "Mike Test - Prophecy (Extended Mix)")
        self.assertIsNotNone(res)
        _br, res, _url = _blackreaper("Mike Test", "Can't Stop The Rave",
                                      "Mike Test - Cant Stop The Rave (Extended Mix)")
        self.assertIsNotNone(res)

    def test_bandcamp(self):
        # 66,7 < 80: 'Bandcamp: Titel passt nicht'
        self.assertTrue(_bc_title_ok("The Rave", "Rave (Extended Mix)"))

    def test_genre_erkennung(self):
        # 66,7 < 80: der Spotify-Treffer galt als nicht verifiziert
        from musicautomate.core.genre_detector import GenreDetector
        gd = GenreDetector.__new__(GenreDetector)
        sp = mock.Mock()
        sp.artist.return_value = {"genres": ["hardstyle"]}
        item = {"name": "Hardstyle Nation", "artists": [{"name": "Mike Test", "id": "x"}]}
        self.assertEqual(gd._verified_hit_genres(sp, item, None, "Hard Style Nation"), ["hardstyle"])

    def test_anderes_wort_bleibt_kein_fund(self):
        for a, b in (("Into The Night", "Into The Light"), ("Never Let Me Go", "Never Let Go")):
            with self.subTest(a=a):
                cand = b + " (Extended Mix)"
                self.assertIsNone(_sc(a, "Mike Test - " + cand, ARTISTS))
                self.assertIsNone(_hardtunes("Mike Test", a, "Mike Test - " + cand))
                self.assertFalse(_bc_title_ok(a, cand))


class TestSchutzBleibt(unittest.TestCase):
    """Wo die niedrige Zahl der Schutz ist, bleibt sie, wie sie im
    Vergleichsstand war (Werte dort gemessen)."""

    def test_fassungs_anhang_behaelt_die_rohe_zahl(self):
        """Die Wortpruefung besteht nur, weil ein Fassungs-Anhang abgeschnitten
        wird: die Zahl schuetzt davor, eine andere Fassung als denselben Titel
        zu nehmen — auch mit Artikel oder zwei Anhaengen."""
        for a, b in (
            ("Thru Nite Live", "Thru Nite"), ("U Got Luv", "U Got Luv Hardstyle"),
            ("Prophecy Live", "The Prophecy"), ("The Prophecy Live", "Prophecy"),
            ("Fire Live VIP", "Fire"), ("Hard Style Live", "Hardstyle"), ("Rave", "The Rave Live"),
        ):
            with self.subTest(a=a, b=b):
                ca, cb = base(a), base(b)
                self.assertGreater(base_title_ratio(ca, cb), 0)
                self.assertEqual(base_title_ratio(ca, cb), fuzz.token_sort_ratio(ca, cb))
                self.assertEqual(base_title_ratio(cb, ca), fuzz.token_sort_ratio(cb, ca))

    def test_slang_mit_artikel_behaelt_die_bisherige_zahl(self):
        """Slang-Wort und ein Artikel mehr: bisherige Zahl (Nachtrag
        01.12.2026, 'die niedrige Zahl der letzte Schutz'); auch, wenn das
        Slang-Wort nur auf einer Seite steht und gepaart wurde."""
        for a, b, alt in (
            ("Da Hood", "The Da Hood", 77.78), ("Thru Fire", "Thru The Fire", 81.82),
            ("Da Da Da Da", "The Da Da Da Da", 84.62), ("Luv", "A Luv", 75.0),
            ("The Tha Bomb", "Tha Bomb", 80.0), ("A Da Bomb", "The Bomb", 88.89),
            ("A Luv Song", "Love Song", 90.0), ("Luv", "A Love", 80.0),
        ):
            with self.subTest(a=a, b=b):
                self.assertAlmostEqual(ratio(a, b), alt, places=2)
                self.assertAlmostEqual(ratio(b, a), alt, places=2)

    def test_andere_zahl_behaelt_die_rohe_zahl(self):
        """Tragen beide Seiten verschiedene Zahlen, bleibt die rohe Zahl
        (numeric_tokens_match prueft nicht jeder Weg vor der Zahl)."""
        for a, b in (("Trip Pt. 2", "Trip Part 3"), ("Don't Stop 2", "Dont Stop 3"), ("1999", "2000")):
            with self.subTest(a=a, b=b):
                ca, cb = base(a), base(b)
                self.assertEqual(base_title_ratio(ca, cb), fuzz.token_sort_ratio(ca, cb))
                self.assertLess(base_title_ratio(ca, cb), 80)

    def test_was_die_wortpruefung_ablehnt_bleibt_0(self):
        for a, b in (
            ("Into The Night", "Into The Light"), ("Never Let Me Go", "Never Let Go"),
            ("Revolution", "Revolutions"), ("Rock & Roll", "Rock"), ("And Then", "Then"),
            ("Vitamin N 2", "Vitamin 2"), ("Rhythm", "Rythm"), ("Wake Up And Rave", "Wake Up A Rave"),
            ("The The Prophecy", "Prophecy"), ("Da Hood", "Hood"),
        ):
            with self.subTest(a=a, b=b):
                self.assertFalse(_same_title_words(base(a), base(b)))
                self.assertEqual(ratio(a, b), 0)
                self.assertEqual(ratio(b, a), 0)

    def test_nicht_lateinisch_bleibt_0(self):
        self.assertEqual(ratio("Страшно", "Яблонный сад"), 0)


def _gd_findet(sp_title, cand):
    """GenreDetector._verified_hit_genres mit Attrappe fuer Spotify."""
    from musicautomate.core.genre_detector import GenreDetector
    gd = GenreDetector.__new__(GenreDetector)
    sp = mock.Mock()
    sp.artist.return_value = {"genres": ["hardstyle"]}
    item = {"name": cand, "artists": [{"name": "Mike Test", "id": "x"}]}
    return gd._verified_hit_genres(sp, item, None, sp_title) is not None


def _br_findet(sp_title, cand):
    from tests.test_audit_hardtunes_blackreaper_titel import _blackreaper
    return _blackreaper("Mike Test", sp_title, f"Mike Test - {cand} (Extended Mix)")[1] is not None


def _sc_findet(sp_title, cand):
    return _sc(sp_title, f"Mike Test - {cand} (Extended Mix)", ARTISTS) is not None


def _ht_findet(sp_title, cand):
    return _hardtunes("Mike Test", sp_title, f"Mike Test - {cand} (Extended Mix)") is not None


class TestKeineAnhebung(unittest.TestCase):
    """Paket kz (04.12.2026): Wo die Wortpruefung zwei
    VERSCHIEDENE Woerter gleichsetzt, bleibt die bisherige Zahl der Schutz.

    Anlass: Die Anhebung auf die kanonische Form machte aus Paaren, die die
    rohe Zahl in jedem oder fast jedem Shop ablehnte, neue Funde bei
    SoundCloud, Hardtunes, Blackreaper und der Genre-Erkennung: 'Plan A' /
    'Plan' (80 -> 100), 'Komm An' / 'Komm' (72,7 -> 100), 'The Rapist' /
    'Therapist' (63,2 -> 100), "She'll" / 'Shell' (54,5 -> 100), 'Later' /
    'Latter' (90,9 -> 100), 'Queer' / 'Quer' (88,9 -> 100). Ein Fund entfernt
    den Track aus der Playlist.

    Ursache: _same_word_lists wertet jedes 'a'/'an' als Artikel, auch am
    Titelende, wo es ein Buchstabe oder eine deutsche Partikel ist; es setzt
    Woerter zusammen, deren Teil ein kurzes eigenes Wort ist ('the' +
    'rapist', 'she' + 'll', 'to' + 'night'); es nimmt bei kurzen Woertern
    einen Doppelbuchstaben als Schreibvariante ('later'/'latter') und ein 'e'
    nach 'qu' als Umschrift ('queer'/'quer'). Das Urteil bleibt (nicht
    Gegenstand dieses Pakets), aber die kanonische Form daraus ergab immer 100.

    Absicht: In diesen Faellen keine Anhebung — die Zahl bleibt die des
    Vergleichsstands. Die echten Gleichsetzungen ('The Prophecy', "Don't
    Stop", 'Hard Style Nation', 'Hypnotized', 'Rebellion', 'Schoen') bleiben
    bei 100."""

    def _roh(self, a, b):
        for x, y in ((a, b), (b, a)):
            with self.subTest(a=x, b=y):
                cx, cy = base(x), base(y)
                self.assertTrue(_same_title_words(cx, cy))
                self.assertEqual(base_title_ratio(cx, cy), fuzz.token_sort_ratio(cx, cy))

    def test_a_oder_an_am_titelende_ist_kein_artikel(self):
        """Seit der siebten Welle (Paket w7kz, 04.12.2026) strenger: ein
        'a'/'an' als letztes Wort nur einer Seite laesst schon die
        Wortpruefung scheitern (Zahl 0 statt der rohen Zahl). Anlass: mit der
        rohen Zahl blieben 'Vitamin A' / 'Vitamin' (87,5) bei SoundCloud,
        Bandcamp und der Genre-Erkennung und 'Plan A' / 'Plan' (80) bei
        Bandcamp ein Fund. Ursache: _same_word_lists zaehlte das 'a' am Ende
        als Artikel. Absicht: wie 'Vitamin N' / 'Vitamin' ein anderer Titel;
        nie hoeher als die rohe Zahl (Absicht dieses Tests) bleibt erfuellt."""
        for a, b in (("Plan A", "Plan"), ("Type A", "Type"), ("Side A", "Side"), ("Vitamin A", "Vitamin"),
                     ("Fire A", "Fire"), ("Komm An", "Komm"), ("Fang An", "Fang"), ("Party An", "Party"),
                     ("Zieh Dich An", "Zieh Dich"), ("Ill A", "I'll")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    cx, cy = base(x), base(y)
                    self.assertFalse(_same_title_words(cx, cy))
                    self.assertEqual(base_title_ratio(cx, cy), 0)
                    self.assertLessEqual(base_title_ratio(cx, cy), fuzz.token_sort_ratio(cx, cy))

    def test_a_oder_an_am_titelende_ueber_alle_fuenf_wege(self):
        # Vergleichsstand: 'Plan A' / 'Plan' lehnten SC/HT/BR ab, 'Komm An' /
        # 'Komm' alle fuenf. Bandcamp und Genre-Erkennung nahmen 'Plan A' mit
        # 80 vorher an; seit der siebten Welle ist es dort kein Fund mehr
        # (tests/test_audit_w7_artikel_am_ende.py).
        for sp, cand in (("Plan A", "Plan"), ("Plan", "Plan A")):
            with self.subTest(sp=sp, cand=cand):
                self.assertFalse(_sc_findet(sp, cand))
                self.assertFalse(_ht_findet(sp, cand))
                self.assertFalse(_br_findet(sp, cand))
        for sp, cand in (("Komm An", "Komm"), ("Komm", "Komm An")):
            with self.subTest(sp=sp, cand=cand):
                self.assertFalse(_sc_findet(sp, cand))
                self.assertFalse(_ht_findet(sp, cand))
                self.assertFalse(_br_findet(sp, cand))
                self.assertFalse(_bc_title_ok(sp, cand + " (Extended Mix)"))
                self.assertFalse(_gd_findet(sp, cand))

    def test_zusammengesetzt_aus_kurzem_wort(self):
        for a, b in (("The Rapist", "Therapist"), ("The Me", "Theme"), ("To Night", "Tonight"),
                     ("Now Here", "Nowhere"), ("She'll", "Shell"), ("Hell", "He'll"), ("The Sis", "Thesis")):
            self._roh(a, b)

    def test_zusammengesetzt_aus_kurzem_wort_in_den_shops(self):
        for sp, cand in (("The Rapist", "Therapist"), ("Therapist", "The Rapist"), ("She'll", "Shell"),
                         ("Now Here", "Nowhere")):
            with self.subTest(sp=sp, cand=cand):
                self.assertFalse(_sc_findet(sp, cand))
                self.assertFalse(_ht_findet(sp, cand))
                self.assertFalse(_br_findet(sp, cand))
                self.assertFalse(_gd_findet(sp, cand))

    def test_kurze_doppelbuchstaben_und_qu(self):
        for a, b in (("Later", "Latter"), ("Super", "Supper"), ("Biter", "Bitter"), ("Diner", "Dinner"),
                     ("Scared", "Scarred"), ("Queer", "Quer")):
            self._roh(a, b)
        for sp, cand in (("Later", "Latter"), ("Diner", "Dinner"), ("Queer", "Quer")):
            with self.subTest(sp=sp, cand=cand):
                self.assertFalse(_br_findet(sp, cand))

    def test_echte_gleichsetzungen_bleiben_100(self):
        for a, b in (("The Prophecy", "Prophecy"), ("A Night To Remember", "Night To Remember"),
                     ("Sound Of The Underground", "Sound Of Underground"), ("Don't Stop", "Dont Stop"),
                     ("Can't Stop The Rave", "Cant Stop The Rave"), ("Hard Style Nation", "Hardstyle Nation"),
                     ("Bass Drum Fuckers", "Bassdrum Fuckers"), ("Hypnotized", "Hypnotised"),
                     ("Rebellion", "Rebelion"), ("Annihilation", "Anihilation")):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 100)
                self.assertEqual(ratio(b, a), 100)

    def test_umschrift_behaelt_rohe_zahl(self):
        """Neunte Welle (Paket w9, Teil 2): die drei Umschrift-Paare standen
        oben bei den Paaren mit 100; ein 'e' hinter a/o/u behaelt seither die
        rohe Zahl ('Venues' / 'Venus' ist sonst derselbe Fall)."""
        for a, b in (("Schön", "Schoen"), ("Über Alles", "Ueber Alles"), ("Mädchen", "Maedchen")):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), fuzz.token_sort_ratio(base(a), base(b)))
                self.assertEqual(ratio(b, a), ratio(a, b))


class TestAnleitungZeile74(unittest.TestCase):
    """Die Anleitung nennt nach der Aenderung, wo ein Shop strenger bleibt —
    nicht wegen der Zahl, sondern wegen eigener Pruefungen: Bandcamp
    vergleicht die Woerter ein zweites Mal (bandcamp._title_words_match:
    Reihenfolge, zusammen/getrennt, Slang), Hardtunes oeffnet nur Treffer mit
    einem Titelwort im Link (hardtunes._slug_may_match)."""

    def test_bandcamp_strenger(self):
        for a, b in (("Hard Style", "Hardstyle"), ("Fuck Tha Police", "Fuck The Police"),
                     ("Fire Rages On", "Rages On Fire"),
                     # eine Schreibvariante, deren Woerter sich unter 90 aehneln (zweiter Nachtrag 05.12.2026)
                     ("Realize", "Realise"), ("Theatre", "Theater"), ("Organise", "Organize")):
            with self.subTest(a=a):
                self.assertGreaterEqual(ratio(a, b), 80)
                self.assertFalse(_bc_title_ok(a, b + " (Extended Mix)"))
        for a, b in (("Don't Stop", "Dont Stop"), ("Trip Pt. 2", "Trip Part 2"),
                     ("The Prophecy", "Prophecy"), ("Hypnotized", "Hypnotised"), ("Colour", "Color"),
                     ("Organisation", "Organization")):
            with self.subTest(a=a):
                self.assertTrue(_bc_title_ok(a, b + " (Extended Mix)"))

    def test_hardtunes_ein_wort_andere_schreibung(self):
        self.assertIsNone(_hardtunes("Mike Test", "Hypnotized", "Mike Test - Hypnotised (Extended Mix)"))
        self.assertIsNotNone(_hardtunes("Mike Test", "Hypnotized Mind", "Mike Test - Hypnotised Mind (Extended Mix)"))

    def test_readme_nennt_es(self):
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("Bandcamp compares the words a second time and is stricter: they must stand in the same "
                      "order and be joined or split the same way, a slang spelling is another word there "
                      "(*Hard Style* is not *Hardstyle*, *Tha* not *The*), and a spelling variant counts only if the "
                      "two words are at least 90 % alike (*Hypnotized* / *Hypnotised* and *Colour* / *Color* are, "
                      "*Realize* / *Realise* and *Theatre* / *Theater* are not).", text)
        # Der Halbsatz zur Schreibvariante kam mit dem zweiten Nachtrag
        # (05.12.2026): Bandcamps zweiter Wortvergleich verlangt fuer ein
        # Wortpaar die Aehnlichkeit 90 - so schon am veroeffentlichten Stand,
        # die Anleitung nannte es nicht.
        # Seit dem Nachtrag vom 05.12.2026 nennt der
        # Satz auch die Apostroph-Form, die der Test darunter prueft.
        self.assertIn("so a one-word title in another spelling (*Hypnotized* / *Hypnotised*; *Rolling* does not "
                      "find *Rollin'*, while *Rollin'* finds *Rolling*) is often not found there", text)

    def test_hardtunes_findet_es_je_nach_richtung(self):
        """Ob Hardtunes einen Ein-Wort-Titel in anderer
        Schreibung findet, haengt daran, ob das Spotify-Wort im Link steht
        ("Rollin'" findet 'Rolling', umgekehrt nicht) — darum 'often'."""
        self.assertIsNotNone(_hardtunes("Mike Test", "Rollin'", "Mike Test - Rolling (Extended Mix)"))
        self.assertIsNone(_hardtunes("Mike Test", "Rolling", "Mike Test - Rollin' (Extended Mix)"))

    def test_readme_nennt_die_grenzen_der_anhebung(self):
        """Seit der siebten Welle (Paket w7kz) nennt die Anleitung statt 'a
        single A or An at the end' ein A/An MITTEN im Titel (Komm An Mich) und
        ein The als letztes Wort; 'Plan A' / 'Plan' ist dort ein anderer
        Titel (Zahl 0, geprueft in test_audit_w7_artikel_am_ende.py)."""
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("a word joined from a short word (*The Rapist* / *Therapist*, *She'll* / *Shell*, "
                      "*It's* / *Its*; *Don't* / *Dont* still counts), an *A* or *An* inside a title (*Komm An "
                      "Mich* / *Komm Mich*), a *The* as the last word, a doubled letter in a short word, a *g* "
                      "left out after *-in* (*Thin* / *Thing*) and an *e* after *a*, *o* or *u*", text)
        # Neunte Welle (Paket w9, Teil 5.7): vorher endete die Liste mit "a
        # *The* as the last word and a doubled letter in a short word. So
        # *Later* / *Latter*"; seit Teil 2 behalten auch '-in'/'-ing' und das
        # Umschrift-'e' die rohe Zahl.
        # Die Beispiele stimmen: diese Paare bleiben bei der rohen Zahl.
        for a, b in (("The Rapist", "Therapist"), ("She'll", "Shell"), ("It's", "Its"), ("Komm An Mich", "Komm Mich"),
                     ("Rave The", "Rave"), ("Later", "Latter")):
            with self.subTest(a=a):
                self.assertEqual(ratio(a, b), fuzz.token_sort_ratio(base(a), base(b)))
        self.assertEqual(ratio("Don't", "Dont"), 100)


if __name__ == "__main__":
    unittest.main()
