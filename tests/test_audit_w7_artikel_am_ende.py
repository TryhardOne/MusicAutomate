"""Kern: ein einseitiges 'a'/'an' am Titelende ist ein Wort, mitten im Titel
hebt es die Zahl nicht an (Audit 04.12.2026, siebte Welle, Paket w7kz).

Anlass Teil 1 (Messung am Stand nach der fuenften Welle,
04.12.2026): utils._same_word_lists liess einen Artikel ('the', 'a', 'an'),
der nur auf einer Seite steht, an JEDER Stelle wegfallen. Am Titelende ist
'a'/'an' aber ein Wort (Buchstabe, deutsche Partikel): 'Vitamin A' /
'Vitamin' 87,5 war ein Fund bei SoundCloud (85), Bandcamp und der
Genre-Erkennung (80); 'Plan A' / 'Plan', 'Side A' / 'Side' (80,0) bei
Bandcamp. Ein Fund entfernt den Track aus der Playlist - 'Plan' ist ein
anderes Lied als 'Plan A'. Zum Vergleich: 'Vitamin N' / 'Vitamin' ist seit
KT-05 kein derselbe Titel (Zahl 0).

Anlass Teil 2 (nach der sechsten Welle): die
Anhebung der sechsten Welle hob ein einseitiges 'a'/'an' MITTEN im Titel auf
100 ('Komm An Mich' / 'Komm Mich' 85,7 -> 100: neu Fund bei Hardtunes,
Blackreaper und Beatport). Mitten im Titel ist 'a'/'an' nicht sicher ein
Artikel (deutsches 'an', der Buchstabe A, spanisches 'a').

Ursache: _same_word_lists zaehlt 'a'/'an' ohne Ansehen der Stelle zu den
Artikeln; _keeps_raw_ratio schuetzte nur das LETZTE Wort vor der Anhebung.

Absicht: Ein 'a'/'an', das nur auf einer Seite steht und dort das letzte Wort
der verglichenen Wortliste ist (nach clean_base_title, ohne Fassungs-Anhang,
nach dem Zusammensetzen getrennter Woerter), laesst die Wortpruefung
scheitern (Zahl 0, wie 'Vitamin N'). Nur als ERSTES Wort hebt ein
einseitiges 'a'/'an' die Zahl an ('A Plan' / 'Plan' 100); an jeder anderen
Stelle bleibt die rohe Zahl des Stands vor der sechsten Welle (dort
gemessen), und die Schwelle des Shops entscheidet wie damals. 'the'
bleibt, wie es ist.
"""
import os
import unittest
from unittest import mock

os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")

from rapidfuzz import fuzz

from musicautomate.shops.utils import _same_title_words, base_title_ratio, clean_base_title, normalize
from tests.test_audit_w6_beatport_titeltor import KEIN_TITEL, _run, _tid
from tests.test_audit_w6_kern_zahl import _br_findet, _gd_findet, _ht_findet, _sc_findet
from tests.test_kern_titel_1204 import _bc_title_ok

ART = "Mike Test"


def base(t):
    return normalize(clean_base_title(t))


def ratio(a, b):
    return base_title_ratio(base(a), base(b))


def _bc_findet(sp_title, cand):
    """BandcampSearch.find_upgrade mit fester Trefferseite (Titel ohne
    Fassung, Mix 'Extended Mix'), gleicher Artist, 420 s gegen 210 s."""
    from musicautomate.shops.bandcamp import BandcampSearch
    bc = BandcampSearch(log=lambda _m: None)
    data = {"title": cand, "artist": ART, "track_artist": None, "page_artist": ART, "length": 420,
            "mix": "Extended Mix"}
    with mock.patch.object(bc, "_search", return_value=["https://x.bandcamp.com/track/o"]), \
         mock.patch.object(bc, "_parse_page", return_value=data):
        return bc.find_upgrade(ART, sp_title, 210, all_artists=[ART]) is not None


def _bp_findet(sp_title, cand):
    res, _logs = _run(sp_title, cand, "Extended Mix")
    return _tid(res) == 1


# Teil 1: 'a'/'an' als letztes Wort nur einer Seite (Zahl am Vergleichsstand).
AM_ENDE = (
    ("Vitamin A", "Vitamin"),            # 87,5: SC, BC, GD fanden
    ("Zieh Dich An", "Zieh Dich"),       # 85,7: SC, BC, GD fanden
    ("Light It An", "Light It"),         # 84,2: BC, GD fanden
    ("Level A", "Level"),                # 83,3
    ("Grade A", "Grade"),                # 83,3
    ("Plan A", "Plan"),                  # 80,0
    ("Side A", "Side"),                  # 80,0
    ("Type A", "Type"),                  # 80,0
    ("Team A", "Team"),                  # 80,0
    ("Fang An", "Fang"),                 # 72,7
    ("Mach An", "Mach"),                 # 72,7
    ("Komm An", "Komm"),                 # 72,7
)

# Teil 2: 'a'/'an' mitten im Titel nur einer Seite; Zahl am Stand vor der sechsten Welle.
MITTEN = (
    ("Komm An Mich", "Komm Mich", 85.71),
    ("Mach An Jetzt", "Mach Jetzt", 86.96),
    ("Plan A Song", "Plan Song", 90.0),
    ("The A Team", "The Team", 88.89),
    ("What A Night", "What Night", 90.91),
    ("Like A Prayer", "Like Prayer", 91.67),
    ("Just A Dream", "Just Dream", 90.91),
    ("Give Me A Reason", "Give Me Reason", 93.33),
    ("Once Upon A Time", "Once Upon Time", 93.33),
    ("Vamos A La Playa", "Vamos La Playa", 93.33),
)


class TestTeil1KernAmEndeIstEinWort(unittest.TestCase):
    """Am Kern: base_title_ratio in beiden Richtungen und _same_title_words."""

    def test_a_oder_an_am_ende_nur_einer_seite_ist_ein_anderer_titel(self):
        for a, b in AM_ENDE:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertFalse(_same_title_words(base(x), base(y)))
                    self.assertEqual(ratio(x, y), 0)

    def test_wie_vitamin_n(self):
        self.assertEqual(ratio("Vitamin N", "Vitamin"), 0)
        self.assertEqual(ratio("Vitamin A", "Vitamin"), ratio("Vitamin N", "Vitamin"))

    def test_fassungszusatz_gehoert_nicht_zum_basistitel(self):
        """'Vitamin A (Extended Mix)': die Klammer faellt in clean_base_title,
        ein Fassungs-Anhang ('Live') in _version_tail_cuts - das 'a' bleibt
        das letzte Wort des verglichenen Basistitels."""
        for a, b in (("Vitamin A", "Vitamin (Extended Mix)"), ("Vitamin A (Extended Mix)", "Vitamin"),
                     ("Vitamin A - Extended Mix", "Vitamin"), ("Vitamin A Live", "Vitamin"),
                     ("Plan A (Radio Edit)", "Plan (Extended Mix)")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertFalse(_same_title_words(base(x), base(y)))
                    self.assertEqual(ratio(x, y), 0)

    def test_waechter_artikel_vorn_bleibt_100(self):
        for a, b in (("A Plan", "Plan"), ("The Rave", "Rave"), ("An Angel", "Angel"), ("An Ode", "Ode")):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 100)
                self.assertEqual(ratio(b, a), 100)

    def test_waechter_mitten_im_titel_bleibt_derselbe_titel(self):
        """'Give Me A Reason' / 'Give Me Reason': das Urteil bleibt
        'dieselben Woerter' (die Zahl regelt Teil 2)."""
        for a, b in (("Give Me A Reason", "Give Me Reason"), ("Komm An Mich", "Komm Mich")):
            with self.subTest(a=a):
                self.assertTrue(_same_title_words(base(a), base(b)))
                self.assertTrue(_same_title_words(base(b), base(a)))
                self.assertGreater(ratio(a, b), 0)

    def test_waechter_a_am_ende_auf_beiden_seiten_bleibt_100(self):
        for a, b in (("Plan A", "Plan A"), ("Komm An", "Komm an"), ("Plan A", "plan a"),
                     ("Plan A", "A Plan")):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 100)
                self.assertEqual(ratio(b, a), 100)

    def test_endet_die_andere_seite_gleich_steht_das_einseitige_vorn(self):
        """'A Plan A' / 'Plan A': das einseitige 'a' ist das vordere - wie
        am Vergleichsstand dieselben Woerter mit roher Zahl (85,7);
        'A Plan A' / 'A Plan' dagegen traegt das 'a' am Ende allein."""
        for x, y in (("A Plan A", "Plan A"), ("Plan A", "A Plan A")):
            with self.subTest(a=x):
                self.assertTrue(_same_title_words(base(x), base(y)))
                self.assertAlmostEqual(ratio(x, y), 85.71, places=2)
        self.assertEqual(ratio("A Plan A", "A Plan"), 0)
        self.assertEqual(ratio("A Plan", "A Plan A"), 0)

    def test_the_am_ende_bleibt_wie_es_ist(self):
        """'the' ist nicht Teil dieser Regel: als letztes Wort dieselben
        Woerter mit roher Zahl (66,7), wie am Vergleichsstand."""
        self.assertTrue(_same_title_words(base("Rave The"), base("Rave")))
        self.assertAlmostEqual(ratio("Rave The", "Rave"), fuzz.token_sort_ratio("rave the", "rave"))


class TestTeil1Shops(unittest.TestCase):
    """Ueber die echten Suchfunktionen (Attrappen fuer Netz/Browser): kein
    Fund mehr fuer ein 'a'/'an' am Titelende, das nur eine Seite traegt."""

    def test_soundcloud_bandcamp_hardtunes_blackreaper_genre(self):
        for a, b in AM_ENDE + (("Vitamin A", "Vitamin"),):
            for sp, cand in ((a, b), (b, a)):
                with self.subTest(sp=sp, cand=cand):
                    self.assertFalse(_sc_findet(sp, cand))
                    self.assertFalse(_bc_findet(sp, cand))
                    self.assertFalse(_bc_title_ok(sp, cand + " (Extended Mix)"))
                    self.assertFalse(_ht_findet(sp, cand))
                    self.assertFalse(_br_findet(sp, cand))
                    self.assertFalse(_gd_findet(sp, cand))

    def test_fassungszusatz_auf_der_shop_seite(self):
        """'Vitamin A' gegen 'Vitamin (Extended Mix)': die Helfer haengen
        die Fassung an den Shop-Titel; Spotify mit eigener Fassung ebenso."""
        for sp, cand in (("Vitamin A", "Vitamin"), ("Vitamin A (Radio Edit)", "Vitamin")):
            with self.subTest(sp=sp):
                self.assertFalse(_sc_findet(sp, cand))
                self.assertFalse(_bc_findet(sp, cand))
                self.assertFalse(_gd_findet(sp, cand + " (Extended Mix)"))
                self.assertFalse(_bp_findet(sp, cand))

    def test_waechter_gleiche_titel_bleiben_fund(self):
        for sp, cand in (("Plan A", "Plan A"), ("Komm An", "Komm an"), ("A Plan", "Plan"),
                         ("Give Me A Reason", "Give Me Reason")):
            with self.subTest(sp=sp, cand=cand):
                self.assertTrue(_sc_findet(sp, cand))
                self.assertTrue(_bc_findet(sp, cand))
                self.assertTrue(_ht_findet(sp, cand))
                self.assertTrue(_br_findet(sp, cand))
                self.assertTrue(_gd_findet(sp, cand))
                self.assertTrue(_bp_findet(sp, cand))


class TestTeil2MittenImTitelBleibtDieRoheZahl(unittest.TestCase):
    """Am Kern: Zahl = die vor der sechsten Welle (dort gemessen), beide Richtungen,
    Urteil 'dieselben Woerter' unveraendert."""

    def test_zahl_wie_vor_der_sechsten_welle(self):
        for a, b, alt in MITTEN:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertTrue(_same_title_words(base(x), base(y)))
                    self.assertAlmostEqual(ratio(x, y), alt, places=2)
                    self.assertEqual(ratio(x, y), fuzz.token_sort_ratio(base(x), base(y)))

    def test_kurze_titel_unter_jeder_schwelle(self):
        """Mutanten-Pruefung: 'Ab An Zu' / 'Ab Zu' 76,9 lag am Vergleichsstand
        auf 100 - eine Regel nur fuer das letzte Wort laesst es dort."""
        for x, y in (("Ab An Zu", "Ab Zu"), ("Ab Zu", "Ab An Zu")):
            with self.subTest(a=x):
                self.assertAlmostEqual(ratio(x, y), 76.92, places=2)

    def test_waechter_artikel_als_erstes_wort_hebt_an(self):
        for a, b in (("A Plan", "Plan"), ("An Ode", "Ode"), ("An Angel", "Angel"), ("The Rave", "Rave"),
                     ("Conflict Of Mind", "Conflict Of The Mind"), ("The Prophecy", "Prophecy"),
                     ("A Plan A Song", "Plan A Song")):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 100)
                self.assertEqual(ratio(b, a), 100)

    def test_zweites_a_mitten_im_titel_bleibt_roh(self):
        """Beide Seiten beginnen mit 'A': das einseitige 'a' steht mitten im
        Titel ('A Night A Day' / 'A Night Day' 91,7 wie am Vergleichsstand)."""
        self.assertAlmostEqual(ratio("A Night A Day", "A Night Day"), 91.67, places=2)
        self.assertAlmostEqual(ratio("A Night Day", "A Night A Day"), 91.67, places=2)


class TestTeil2Shops(unittest.TestCase):
    """Ueber die echten Suchfunktionen: die Schwelle des Shops entscheidet
    wieder wie vor der sechsten Welle."""

    def test_komm_an_mich_ist_bei_hardtunes_blackreaper_beatport_kein_fund(self):
        for sp, cand in (("Komm An Mich", "Komm Mich"), ("Komm Mich", "Komm An Mich")):
            with self.subTest(sp=sp):
                self.assertFalse(_ht_findet(sp, cand))
                self.assertFalse(_br_findet(sp, cand))
                res, logs = _run(sp, cand, "Extended Mix")
                self.assertIsNone(res, logs)
                self.assertIn(KEIN_TITEL, logs)

    def test_give_me_a_reason_bleibt_in_jedem_shop_ein_fund(self):
        for sp, cand in (("Give Me A Reason", "Give Me Reason"), ("Give Me Reason", "Give Me A Reason")):
            with self.subTest(sp=sp):
                self.assertTrue(_sc_findet(sp, cand))
                self.assertTrue(_bc_findet(sp, cand))
                self.assertTrue(_ht_findet(sp, cand))
                self.assertTrue(_br_findet(sp, cand))
                self.assertTrue(_gd_findet(sp, cand))
                self.assertTrue(_bp_findet(sp, cand))

    def test_beatport_artikel_vorn_bleibt_fund(self):
        res, logs = _run("A Plan", "Plan", "Extended Mix")
        self.assertEqual(_tid(res), 1, logs)

    def test_kurzer_titel_soundcloud_und_bandcamp(self):
        """'Ab An Zu' / 'Ab Zu' 76,9: unter 85 (SoundCloud) und 80 (Bandcamp,
        Genre-Erkennung) - wie vor der sechsten Welle kein Fund."""
        for sp, cand in (("Ab An Zu", "Ab Zu"), ("Ab Zu", "Ab An Zu")):
            with self.subTest(sp=sp):
                self.assertFalse(_sc_findet(sp, cand))
                self.assertFalse(_bc_findet(sp, cand))
                self.assertFalse(_gd_findet(sp, cand))


# Paket w7kz: beide Seiten tragen DENSELBEN Fassungs-Anhang ohne
# Klammer oder Bindestrich; davor steht das einseitige 'a'/'an'. Zahl am
# Stand vor der Behebung (rohe Zahl, ueber jeder Schwelle).
VOR_GEMEINSAMEM_ANHANG = (
    ("Plan A Hardstyle", "Plan Hardstyle"),            # 93,3: Fund in allen sechs Wegen
    ("Vitamin A Hardstyle", "Vitamin Hardstyle"),      # 94,4
    ("Side A Extended", "Side Extended"),              # 92,9
    ("Plan A Hardstyle Edit", "Plan Hardstyle Edit"),  # 95,0
    ("Plan A Pro Mix", "Plan Pro Mix"),                # 92,3
    ("Plan A Extended", "Plan Extended"),              # 92,9
    ("Plan A Live", "Plan Live"),                      # 90,0: SC, BC, GD fanden
    ("Zieh Dich An Live", "Zieh Dich Live"),           # 90,3: SC, BC, GD, BP fanden
)


class TestGemeinsamerFassungsAnhang(unittest.TestCase):
    """Anlass (04.12.2026): Teil 1 griff nicht, wenn
    beide Seiten denselben Fassungs-Anhang ohne Klammer oder Bindestrich
    tragen ('Plan A Hardstyle' / 'Plan Hardstyle' 93,3 war in SC, HT, BR,
    BC, GD und Beatport ein Fund).

    Ursache: _same_word_lists sah nur auf das letzte Wort der Liste; der
    gemeinsame Anhang ('hardstyle', 'live', 'pro mix') steht dort hinter dem
    'a', und _version_tail_cuts schneidet nur einen Anhang ab, der auf EINER
    Seite steht.

    Absicht: Tragen beide Seiten denselben Fassungs-Anhang, zaehlt das Wort
    davor als letztes Wort des Titels: das einseitige 'a'/'an' laesst die
    Wortpruefung scheitern (Zahl 0), in jedem Weg kein Fund. Ein 'a'/'an'
    vorn oder mitten im Titel vor dem Anhang bleibt, wie es ist."""

    def test_kern_ist_ein_anderer_titel(self):
        for a, b in VOR_GEMEINSAMEM_ANHANG:
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertFalse(_same_title_words(base(x), base(y)))
                    self.assertEqual(ratio(x, y), 0)

    def test_in_keinem_weg_ein_fund(self):
        for a, b in VOR_GEMEINSAMEM_ANHANG:
            for sp, cand in ((a, b), (b, a)):
                with self.subTest(sp=sp, cand=cand):
                    self.assertFalse(_sc_findet(sp, cand))
                    self.assertFalse(_ht_findet(sp, cand))
                    self.assertFalse(_br_findet(sp, cand))
                    self.assertFalse(_bc_findet(sp, cand))
                    self.assertFalse(_gd_findet(sp, cand))
                    self.assertFalse(_bp_findet(sp, cand))

    def test_waechter_artikel_vorn_und_mitten_vor_dem_anhang(self):
        """'A Plan Hardstyle' / 'Plan Hardstyle' bleibt 100 (Artikel vorn);
        'Komm An Mich Live' / 'Komm Mich Live' und 'Give Me A Reason Live' /
        'Give Me Reason Live' bleiben dieselben Woerter mit roher Zahl;
        gleiche Titel bleiben 100."""
        for a, b in (("A Plan Hardstyle", "Plan Hardstyle"), ("Plan A Hardstyle", "Plan A Hardstyle"),
                     ("Plan A Live", "plan a live")):
            with self.subTest(a=a, b=b):
                self.assertEqual(ratio(a, b), 100)
                self.assertEqual(ratio(b, a), 100)
        for a, b in (("Komm An Mich Live", "Komm Mich Live"), ("Give Me A Reason Live", "Give Me Reason Live")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertTrue(_same_title_words(base(x), base(y)))
                    self.assertEqual(ratio(x, y), fuzz.token_sort_ratio(base(x), base(y)))
        for sp, cand in (("A Plan Hardstyle", "Plan Hardstyle"), ("Give Me A Reason Live", "Give Me Reason Live")):
            with self.subTest(sp=sp):
                self.assertTrue(_sc_findet(sp, cand))
                self.assertTrue(_bp_findet(sp, cand))


class TestSameWordsRatioDocstring(unittest.TestCase):
    """Anlass: der Docstring von _same_words_ratio
    nannte 'Plan A' / 'Plan' als Paar, das die rohe Zahl behaelt; seit Teil 1
    scheitert dort schon die Wortpruefung (Zahl 0). Absicht: die Beispiele
    des Docstrings behalten wirklich die rohe Zahl."""

    def test_beispiele_behalten_die_rohe_zahl(self):
        from musicautomate.shops.utils import _same_words_ratio
        doc = _same_words_ratio.__doc__
        self.assertNotIn("'Plan A'", doc)
        self.assertIn("'Komm An Mich'", doc)
        for a, b in (("Komm An Mich", "Komm Mich"), ("The Rapist", "Therapist"), ("Later", "Latter")):
            with self.subTest(a=a):
                self.assertTrue(_same_title_words(base(a), base(b)))
                self.assertEqual(ratio(a, b), fuzz.token_sort_ratio(base(a), base(b)))


def _readme():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class TestAnleitungZeile74(unittest.TestCase):
    """README Zeile 74 sagt Wort fuer Wort, was der Code tut (Teil 1 und 3)."""

    def test_artikel_regel(self):
        text = _readme()
        self.assertIn("one *The* more or less, one *A* or *An* more or less at the start of a title "
                      "(*A Plan* = *Plan*)", text)
        # Achte Welle (Paket w8, Teil 3): der Halbsatz zum Fassungs-Anhang sagt,
        # welche Art Anhang zaehlt, mit Gegenbeispiel (vorher: "also in front
        # of a version tag both titles carry (*Plan A Hardstyle* not *Plan
        # Hardstyle*);" – versprach mehr als _common_version_tail).
        self.assertIn("an *and* or *N* at the start or end of a title is a word of its own, and so is an *A* "
                      "or *An* at the end: *And Then* is not *Then*, *Vitamin N* not *Vitamin*, *Plan A* not "
                      "*Plan*, *Vitamin A* not *Vitamin*, also in front of a tail both titles carry that is made "
                      "of version words (*Live*, *VIP*) or hard dance style names (*Hardstyle*, *Hardcore*, "
                      "*Uptempo*, *Frenchcore*, *Rawstyle*, *Gabber*, *Terrorcore*, *Speedcore*, *Hardtechno*; "
                      "other style names are title words, so *Zone A Jumpstyle* / *Zone Jumpstyle* is still the "
                      "same title), plain mix words (*Extended Mix*, "
                      "*Edit*) or one name and *Mix* (*Plan A Hardstyle* not *Plan Hardstyle*, *Plan A Pro Mix* "
                      "not *Plan Pro Mix*), but not in front of a name with *Edit* or *Version* or in front of "
                      "*Sped Up* (*Plan A Festival Edit* / *Plan Festival Edit* is still the same title in SoundCloud, "
                      "Bandcamp, Hardtunes, Blackreaper, Beatport and the genre detection, not in the Spotify search, "
                      "which needs the same words);", text)
        self.assertNotIn("*Plan Festival Edit* is still the same title);", text)
        self.assertNotIn("one article more or less", text)
        self.assertNotIn("also in front of a version tag both titles carry", text)
        # Neunte Welle (Paket w9, Teil 5.8): vorher "made of version or style
        # words (*Live*, *VIP*, *Hardstyle*)" - klang allgemein, der Code kennt
        # nur die feste Liste utils._TITLE_STYLE_WORDS.
        self.assertNotIn("made of version or style words", text)
        from musicautomate.shops.utils import _TITLE_STYLE_WORDS
        genannt = ("Hardstyle", "Hardcore", "Uptempo", "Frenchcore", "Rawstyle", "Gabber", "Terrorcore",
                   "Speedcore", "Hardtechno")
        self.assertEqual({w.lower() for w in genannt}, set(_TITLE_STYLE_WORDS))
        for wort in genannt:
            with self.subTest(stil=wort):
                self.assertEqual(ratio(f"Plan A {wort}", f"Plan {wort}"), 0)
        # Stilname ausserhalb der Liste: derselbe Titel (rohe Zahl).
        for a, b in (("Zone A Jumpstyle", "Zone Jumpstyle"), ("Plan A Techno", "Plan Techno")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertTrue(_same_title_words(base(x), base(y)))
                    self.assertEqual(ratio(x, y), fuzz.token_sort_ratio(base(x), base(y)))
        self.assertGreaterEqual(ratio("Zone A Jumpstyle", "Zone Jumpstyle"), 92)
        for a, b in (("And Then", "Then"), ("Vitamin N", "Vitamin"), ("Plan A", "Plan"), ("Vitamin A", "Vitamin"),
                     ("Plan A Hardstyle", "Plan Hardstyle"), ("Plan A Live", "Plan Live"), ("Plan A VIP", "Plan VIP"),
                     ("Plan A Extended Mix", "Plan Extended Mix"), ("Plan A Edit", "Plan Edit"),
                     ("Plan A Pro Mix", "Plan Pro Mix")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(ratio(x, y), 0)
        self.assertEqual(ratio("A Plan", "Plan"), 100)
        # Gegenbeispiele: derselbe Titel, die rohe Zahl entscheidet (ueber jeder Schwelle).
        for a, b in (("Plan A Festival Edit", "Plan Festival Edit"), ("Plan A Bass Version", "Plan Bass Version"),
                     ("Plan A Sped Up", "Plan Sped Up")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertTrue(_same_title_words(base(x), base(y)))
                    self.assertGreater(ratio(x, y), 92)
                    self.assertEqual(ratio(x, y), fuzz.token_sort_ratio(base(x), base(y)))

    def test_aehnlichkeit_der_zeichen_je_nach_shop(self):
        text = _readme()
        self.assertIn("Where such a match just as often joins two different words, the similarity of the "
                      "characters decides as before, against each shop's own threshold: a word joined from a "
                      "short word (*The Rapist* / *Therapist*, *She'll* / *Shell*, *It's* / *Its*; *Don't* / "
                      "*Dont* still counts), an *A* or *An* inside a title (*Komm An Mich* / *Komm Mich*), a "
                      "*The* as the last word, a doubled letter in a short word, a *g* left out after *-in* "
                      "(*Thin* / *Thing*) and an *e* after *a*, *o* or *u* (the German transcription *Ueber* / "
                      "*Uber*, but also *Venues* / *Venus*). So *Later* / *Latter*, *Lovin'* / *Loving* and "
                      "*Venues* / *Venus* are rejected only by the stricter Hardtunes and Blackreaper, while "
                      "SoundCloud, Bandcamp, Beatport and the genre detection still accept them; *Rollin'* / "
                      "*Rolling* and a longer title such as *Desert Rose* / *Dessert Rose* pass in every one of "
                      "these shops, and *Ueber Alles* / *Uber Alles* in every one but Bandcamp.", text)
        # Neunte Welle (Paket w9, Teil 5.7): vorher "... a *The* as the last
        # word and a doubled letter in a short word. So *Later* / *Latter* is
        # rejected only by ... still accept it, and a longer title such as
        # *Desert Rose* / *Dessert Rose* passes in every one of these shops."
        # Die neuen Beispiele prueft tests/test_audit_w9_anleitung.py.
        self.assertNotIn("the shops keep their stricter similarity check", text)

    def test_beispiele_stimmen(self):
        # Diese Paare behalten die Zahl aus den Zeichen.
        for a, b in (("The Rapist", "Therapist"), ("She'll", "Shell"), ("It's", "Its"), ("Komm An Mich", "Komm Mich"),
                     ("Rave The", "Rave"), ("Later", "Latter"), ("Desert Rose", "Dessert Rose")):
            with self.subTest(a=a):
                self.assertTrue(_same_title_words(base(a), base(b)))
                self.assertEqual(ratio(a, b), fuzz.token_sort_ratio(base(a), base(b)))
        self.assertEqual(ratio("Don't", "Dont"), 100)
        # Later / Latter (90,9): nur Hardtunes und Blackreaper (92) lehnen ab.
        self.assertFalse(_ht_findet("Later", "Latter"))
        self.assertFalse(_br_findet("Later", "Latter"))
        for findet in (_sc_findet, _bc_findet, _gd_findet, _bp_findet):
            with self.subTest(shop=findet.__name__):
                self.assertTrue(findet("Later", "Latter"))
        # Desert Rose / Dessert Rose (95,7): jeder dieser Shops nimmt es an.
        for findet in (_sc_findet, _bc_findet, _ht_findet, _br_findet, _gd_findet, _bp_findet):
            with self.subTest(shop=findet.__name__):
                self.assertTrue(findet("Desert Rose", "Dessert Rose"))


if __name__ == "__main__":
    unittest.main()
