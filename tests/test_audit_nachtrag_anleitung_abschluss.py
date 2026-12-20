"""Audit 04.12.2026, Nachtrag vom 05.12.2026: Saetze der Anleitung, die allgemeiner
dastanden, als die Suche arbeitet.

Anlass: die Anleitung wurde Satz fuer Satz gegen die
Suchfunktionen gelesen. Diese Saetze galten nicht so, wie sie dastanden:
1. Artists: 'A shop credit with an additional artist is not a track by
   Benefice alone' gilt fuer SoundCloud, Bandcamp, Hardtunes, Blackreaper und
   Hypeddit. Beatport fuehrt jeden Artist einzeln und verlangt nur einen, den
   auch der Spotify-Track hat (ausser dieselbe Antwort fuehrt den Titel mit
   genau den Spotify-Artists); der Spotify-Schritt erlaubt einen
   zusaetzlichen Artist am Kandidaten.
2. Beatport, erste Seite: 'every find was within the first ten' - im
   gemessenen Lauf lagen 109 von 110 Funden unter den ersten zehn Eintraegen
   ihrer Suche, der 110. kam ueber die Release-Suche.
3. Laengengrenze: '2.5 times the original (or the original plus ten
   minutes)' liess offen, welche der beiden Grenzen gilt - es ist die
   groessere (utils.exceeds_max_len).
4. Titel: 'a doubled letter in a short word' nannte keine Laenge; ab sieben
   Buchstaben ist EIN verdoppelter Buchstabe mehr eine Schreibvariante
   ('Staring' / 'Starring'). Die Liste 'Still the same title' nannte nur
   Hypeddit als Ausnahme, die strengere Bandcamp-Regel stand erst weiter
   unten.
5. Spotify-Suche: der Eintrag mit unlesbaren Feldern (Nachtrag 05.12.2026)
   stand noch nicht in der Anleitung.

Nachtrag 05.12.2026:
- zu 1: Beatport hat eine zweite Ausnahme - der genaue Name eines Artists,
  den der Eintrag nur ueber ein Laenderkuerzel trifft.
- zu 4: gleich lange Woerter mit dem Doppelbuchstaben an anderer Stelle
  ('Feeling' / 'Felling') sind verschiedene Woerter.
- zu 5: nicht nur ein fehlendes Feld, auch eines in anderer Form macht die
  Suche unvollstaendig; ein leerer Titel, eine leere Artist-Liste und die
  Laenge 0 gelten als gelesen.

Zweiter Nachtrag 05.12.2026:
- zu 4: 'whose characters were similar enough for every threshold before as
  well' stimmte nicht, wo zum Doppelbuchstaben eine zweite Variante kommt
  ('Organisation' / 'Organizzation', roh 88,0): dort entscheidet jetzt wieder
  die rohe Zahl. Dazu die Sprache des Satzes.
- zu 4: Bandcamp ist auch bei Schreibvarianten strenger - sein zweiter
  Wortvergleich verlangt fuer das Wortpaar die Aehnlichkeit 90 ('Realize' /
  'Realise' 85,7 ist dort kein Fund); so schon am veroeffentlichten Stand.
- zu 5: 'in another form than Spotify sends' war allgemeiner als die
  Pruefung (ein Link mit fremder https-Adresse, eine Laenge als Kommazahl
  gelten als gelesen). Der Satz nennt jetzt Beispiele, und jedes laeuft hier.

Eigene Nachmessung 05.12.2026 (Library-Abgleich, Titel): '`&`, `and` and no
connector count the same' galt im Library-Abgleich an JEDER Stelle des Titels
- 'And Then' galt mit der Datei 'Then' als vorhanden. Jetzt nur zwischen zwei
Titelwoertern, wie im Shop-Kern; der Satz nennt die Grenze.

Dritter Nachtrag 05.12.2026:
- Library-Titel: 'between two words' gilt je Titelteil (Klammer, Teil hinter
  einem Gedankenstrich, Gast-Credit), und 'a number is no word here' meinte
  jedes Wort mit Ziffer ('U2', '4ever') - der Satz nennt beides.
- Spotify-Suche: 'a link that does not begin with https://' galt nicht fuer
  den leeren Link, der aus der id gebildet wird - der Satz nennt ihn.

Absicht: jeder berichtigte Satz steht woertlich in der Anleitung, und jedes
seiner Beispiele laeuft ueber die echte Suchfunktion der genannten Quelle
(Attrappen statt Netz).
"""

import os
import unittest

from rapidfuzz import fuzz

from musicautomate.shops.utils import (
    _COUNTRY_CODE_TOKENS, artist_credit_matches, artist_names_match, base_title_ratio, exceeds_max_len,
)
from tests.test_audit_nachtrag_spotify_antwort import _mit, _ohne, _ohne_liste, _suche
from tests.test_audit_w6_beatport_titeltor import ART, _e, _fake_search, _tid
from tests.test_audit_w6_kuerzel_am_namen import _bc, _br, _ht, _hy_artist, _sc, _sp


def _readme():
    pfad = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
    with open(pfad, encoding="utf-8") as fh:
        return fh.read()


def _bp(sp_artists, eintraege, titel="Faith"):
    s, logs = _fake_search(eintraege)
    return _tid(s.find_upgrade(sp_artists[0], titel, 200, all_artists=list(sp_artists))), logs


class TestZusaetzlicherArtistJeShop(unittest.TestCase):

    def test_satz(self):
        text = _readme()
        self.assertIn(
            "A shop credit with an additional artist (*Benefice & KS*) is not a track by *Benefice* alone in "
            "SoundCloud, Bandcamp, Hardtunes, Blackreaper and Hypeddit; Beatport lists every artist on its own and "
            "needs only one that the Spotify track has too (an entry by *Kai* and *MC UK* is found for *Kai (UK)*), "
            "unless the same answer lists the title with exactly the Spotify artists, or with the exact name of an "
            "artist that the entry only matches through a country code (see **Beatport** below), and the Spotify "
            "step allows an additional artist on the candidate (see **Spotify step**); a guest in brackets (*Artist "
            "(feat. Guest)*) is read as a guest.", text)
        self.assertNotIn("is not a track by *Benefice* alone; a guest", text)

    def test_fuenf_shops_kein_fund(self):
        self.assertFalse(artist_credit_matches("Benefice & KS", ["Benefice"]))
        for shop, mit, ohne in (
            ("SoundCloud", lambda: _sc("Benefice", "Faith", "Benefice & KS - Faith"),
             lambda: _sc("Benefice", "Faith", "Benefice - Faith")),
            ("Bandcamp", lambda: _bc("Benefice", "Faith", "Faith (Extended Mix)", bc_artist="Benefice & KS"),
             lambda: _bc("Benefice", "Faith", "Faith (Extended Mix)", bc_artist="Benefice")),
            ("Hardtunes", lambda: _ht("Benefice", "Faith", "Benefice & KS - Faith (Extended Mix)"),
             lambda: _ht("Benefice", "Faith", "Benefice - Faith (Extended Mix)")),
            ("Blackreaper", lambda: _br("Benefice", "Faith", "Benefice & KS - Faith (Extended Mix)"),
             lambda: _br("Benefice", "Faith", "Benefice - Faith (Extended Mix)")),
            ("Hypeddit", lambda: _hy_artist("Benefice", "Benefice & KS"), lambda: _hy_artist("Benefice", "Benefice")),
        ):
            with self.subTest(shop=shop):
                self.assertIsNone(mit())
                self.assertIsNotNone(ohne())

    def test_spotify_schritt_erlaubt_einen_zusaetzlichen_artist(self):
        self.assertEqual(_sp("Faith", "Faith (Extended Mix)", src_artists=["Benefice"],
                             cand_artists=["Benefice", "KS"]), "c1")
        self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=["Benefice"], cand_artists=["KS"]))
        self.assertIsNone(_sp("Faith", "Faith (Extended Mix)", src_artists=["Benefice", "KS"],
                              cand_artists=["Benefice"]))

    def test_beatport_ein_gemeinsamer_artist_genuegt(self):
        self.assertEqual(_bp(["Benefice"], [_e(1, "Faith", "Extended Mix", artists=("Benefice", "KS"))])[0], 1)
        self.assertEqual(_bp(["Benefice", "KS"], [_e(1, "Faith", "Extended Mix", artists=("KS",))])[0], 1)
        self.assertIsNone(_bp(["Benefice"], [_e(1, "Faith", "Extended Mix", artists=("KS",))])[0])

    def test_beatport_mit_genauem_eintrag_in_derselben_antwort(self):
        """Fuehrt die Antwort den Titel auch mit genau den Spotify-Artists,
        ist der Eintrag mit dem zusaetzlichen Artist eine andere
        Zusammenarbeit - auch wenn der genaue Eintrag selbst nicht laenger
        ist."""
        mehr = _e(1, "Faith", "Extended Mix", artists=("Benefice", "KS"))
        tid, logs = _bp(["Benefice"], [mehr, _e(2, "Faith", "Extended Mix", artists=("Benefice",), length=320)])
        self.assertEqual(tid, 2, logs)
        tid, logs = _bp(["Benefice"], [mehr, _e(2, "Faith", "Original Mix", artists=("Benefice",), length=205)])
        self.assertIsNone(tid, logs)
        self.assertTrue(any("Benefice, KS" in zeile for zeile in logs), logs)

    def test_beatport_namensvetter_mit_genauem_namen_in_derselben_antwort(self):
        """Die zweite Ausnahme des Satzes (Nachtrag 05.12.2026):
        passt ein Artist des Eintrags nur ueber ein Laenderkuerzel und fuehrt
        dieselbe Antwort den genauen Namen, ist der Eintrag kein Ersatz -
        auch ohne Eintrag mit genau den Spotify-Artists."""
        vetter = _e(1, "Faith", "Extended Mix", artists=("Kai", "dBL (UK)"))
        tid, logs = _bp(["Kai", "DBL"], [vetter, _e(2, "Faith", "Original Mix", artists=("DBL",), length=200)])
        self.assertIsNone(tid, logs)
        self.assertTrue(any("Namensvetter" in zeile for zeile in logs), logs)
        self.assertEqual(_bp(["Kai", "DBL"], [vetter])[0], 1)
        self.assertEqual(_bp(["Kai", "DBL"], [vetter, _e(2, "Faith", "Original Mix", artists=("Kai",), length=200)])[0], 1)

    def test_beispiel_kai_und_mc_uk(self):
        """Als EIN Credit ist 'Kai & MC UK' nirgends 'Kai (UK)'; Beatport
        fuehrt zwei einzelne Artists, und einer davon ist der Spotify-Artist."""
        self.assertEqual(_bp(["Kai (UK)"], [_e(1, "Faith", "Extended Mix", artists=("Kai", "MC UK"))])[0], 1)
        self.assertIsNone(_bp(["Kai (UK)"], [_e(1, "Faith", "Extended Mix", artists=("Kai & MC UK",))])[0])
        for shop, suche in (
            ("SoundCloud", lambda: _sc("Kai (UK)", "Faith", "Kai & MC UK - Faith")),
            ("Bandcamp", lambda: _bc("Kai (UK)", "Faith", "Faith (Extended Mix)", bc_artist="Kai & MC UK")),
            ("Hardtunes", lambda: _ht("Kai (UK)", "Faith", "Kai & MC UK - Faith (Extended Mix)")),
            ("Blackreaper", lambda: _br("Kai (UK)", "Faith", "Kai & MC UK - Faith (Extended Mix)")),
            ("Hypeddit", lambda: _hy_artist("Kai (UK)", "Kai & MC UK")),
            ("Spotify-Schritt", lambda: _sp("Faith", "Faith (Extended Mix)", src_artists=["Kai (UK)"],
                                            cand_artists=["Kai", "MC UK"])),
        ):
            with self.subTest(shop=shop):
                self.assertIsNone(suche())


class TestBeatportErsteSeite(unittest.TestCase):

    def test_satz(self):
        text = _readme()
        self.assertIn("in a measured run every find from the search results was within the first ten (one more came "
                      "from the release fallback), so a missing title on page one counts as not on Beatport, not as "
                      "an incomplete search.", text)
        self.assertNotIn("every find was within the first ten", text)


class TestLaengengrenze(unittest.TestCase):

    def test_saetze(self):
        text = _readme()
        self.assertIn("candidates longer than 2.5 times the original or the original plus ten minutes, whichever is "
                      "larger, are ignored", text)
        self.assertIn("that is longer than 2.5 times the original or the original plus ten minutes, whichever is "
                      "larger, is a DJ mix or a whole album", text)
        self.assertNotIn("(or the original plus ten minutes)", text)

    def test_die_groessere_grenze_gilt(self):
        """Kurzes Original: der Zuschlag von zehn Minuten ist die groessere
        Grenze; langes Original: das 2,5-Fache."""
        for original, kandidat, zu_lang in ((200, 800, False), (200, 801, True), (200, 501, False),
                                            (100, 700, False), (100, 701, True),
                                            (400, 1000, False), (400, 1001, True),
                                            (600, 1201, False), (600, 1500, False), (600, 1501, True)):
            with self.subTest(original=original, kandidat=kandidat):
                self.assertEqual(exceeds_max_len(original, kandidat), zu_lang)


class TestDoppelbuchstabeAbSiebenBuchstaben(unittest.TestCase):

    def test_satz(self):
        text = _readme()
        self.assertIn("A short word here has fewer than seven letters; from seven letters on, a word with one doubled "
                      "letter more is a spelling variant like those above (*Staring* / *Starring*, *Planing* / "
                      "*Planning*), whose characters were similar enough for every threshold before as well; if the "
                      "two words also differ in *z* / *s*, *our* / *or* or *re* / *er* (*Organisation* / "
                      "*Organizzation*), the similarity of the characters decides as before, whatever their length. "
                      "Two words of the same length whose doubled letter sits elsewhere (*Feeling* / *Felling*, "
                      "*Wedding* / *Weeding*) are different words.", text)
        self.assertNotIn("from seven letters on one doubled letter more", text)

    def test_doppelbuchstabe_mit_zweiter_variante(self):
        """Zweiter Nachtrag 05.12.2026: 'the similarity of the
        characters decides as before' - die Zahl ist die rohe (88,0), also
        ein Fund bei SoundCloud (85) und keiner bei Blackreaper (92) und
        Beatport (ueber 90). Mit 're' / 'er' gibt es so ein Paar erst ab
        zehn Buchstaben ('Centimetre' / 'Centtimeter', 85,7)."""
        for a, b in (("Organisation", "Organizzation"), ("Favourite", "Favvorite"), ("Centimetre", "Centtimeter")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    roh = fuzz.token_sort_ratio(x.lower(), y.lower())
                    self.assertEqual(base_title_ratio(x.lower(), y.lower()), roh)
                    self.assertLess(roh, 90)
                    self.assertGreaterEqual(roh, 85)
        self.assertIsNotNone(_sc("X", "Organisation", "X - Organizzation"))
        self.assertIsNone(_br("X", "Organisation", "X - Organizzation (Extended Mix)"))
        s, logs = _fake_search([_e(1, "Organizzation", "Extended Mix")])
        self.assertIsNone(_tid(s.find_upgrade(ART, "Organisation", 200, all_artists=[ART])), logs)

    def test_zahl(self):
        for a, b in (("Staring", "Starring"), ("Planing", "Planning"), ("Hapiness", "Happiness")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(base_title_ratio(x.lower(), y.lower()), 100)
                    # 'vorher aehnlich genug': die rohe Zahl liegt ueber jeder Schwelle
                    # (hoechste: Hardtunes und Blackreaper 92).
                    self.assertGreater(fuzz.token_sort_ratio(x.lower(), y.lower()), 92)
        # Unter sieben Buchstaben bleibt die rohe Zahl.
        for a, b in (("Later", "Latter"), ("Diner", "Dinner"), ("Desert", "Dessert"), ("Scared", "Scarred")):
            for x, y in ((a, b), (b, a)):
                with self.subTest(a=x, b=y):
                    self.assertEqual(base_title_ratio(x.lower(), y.lower()),
                                     fuzz.token_sort_ratio(x.lower(), y.lower()))
                    self.assertLess(base_title_ratio(x.lower(), y.lower()), 93)

    def test_shops(self):
        self.assertIsNotNone(_sc("X", "Staring", "X - Starring"))
        self.assertIsNotNone(_bc("X", "Staring", "Starring (Extended Mix)"))
        self.assertIsNotNone(_br("X", "Staring", "X - Starring (Extended Mix)"))
        s, logs = _fake_search([_e(1, "Starring", "Extended Mix")])
        self.assertEqual(_tid(s.find_upgrade(ART, "Staring", 200, all_artists=[ART])), 1, logs)
        # Hardtunes: der Linkfilter laesst den Ein-Wort-Titel in anderer
        # Schreibung nicht durch, einen laengeren Titel schon.
        self.assertIsNone(_ht("X", "Staring", "X - Starring (Extended Mix)"))
        self.assertIsNotNone(_ht("X", "Staring At The Sun", "X - Starring At The Sun (Extended Mix)"))


class TestBandcampStrengerAlsDieListe(unittest.TestCase):
    """Der Satz steht in tests/test_audit_w9_anleitung.py; hier die vier
    Punkte, in denen Bandcamp strenger ist als die Liste 'Still the same
    title', gegen einen Shop, der der Liste folgt. Der vierte kam mit dem
    zweiten Nachtrag (05.12.2026): eine Schreibvariante zaehlt bei
    Bandcamp nur, wenn sich die beiden Woerter zu mindestens 90 aehneln."""

    PAARE = (("Night Day", "Day Night"), ("Hard Style", "Hardstyle"), ("The Night", "Tha Night"),
             ("Realize", "Realise"), ("Theatre", "Theater"))

    def test_schreibvariante_ab_90_ist_auch_bei_bandcamp_ein_fund(self):
        for sp, shop in (("Hypnotized", "Hypnotised"), ("Colour", "Color")):
            with self.subTest(sp=sp, shop=shop):
                self.assertGreaterEqual(fuzz.ratio(sp.lower(), shop.lower()), 90)
                self.assertIsNotNone(_bc("X", sp, f"{shop} (Extended Mix)"))
        for sp, shop in (("Realize", "Realise"), ("Theatre", "Theater")):
            with self.subTest(sp=sp, shop=shop):
                self.assertLess(fuzz.ratio(sp.lower(), shop.lower()), 90)

    def test_bandcamp_kein_fund(self):
        for sp, shop in self.PAARE:
            with self.subTest(sp=sp, shop=shop):
                self.assertIsNone(_bc("X", sp, f"{shop} (Extended Mix)"))
                self.assertIsNotNone(_bc("X", sp, f"{sp} (Extended Mix)"))

    def test_blackreaper_folgt_der_liste(self):
        for sp, shop in self.PAARE:
            with self.subTest(sp=sp, shop=shop):
                self.assertIsNotNone(_br("X", sp, f"X - {shop} (Extended Mix)"))


class TestSpotifyEintragOhnePflichtfeld(unittest.TestCase):

    def test_satz(self):
        text = _readme()
        self.assertIn("An answer of the Spotify search without a readable result list, or with an entry in it that "
                      "lacks its id, title, length or artists, or carries one of them or its link in a form the app "
                      "cannot read (a title that is not text, a negative length, a link that is neither empty nor "
                      "begins with `https://`), counts as incomplete too (an empty title, an empty artist list or a "
                      "length of 0 is read as given, and an empty link is built from the id).", text)
        self.assertNotIn("in another form than Spotify sends", text)
        self.assertNotIn("a link that does not begin with", text)

    def test_leerer_link_wird_aus_der_id_gebildet(self):
        """Dritter Nachtrag 05.12.2026: 'an empty link is built
        from the id' - ein Fund ohne errored, mit der Adresse aus der id."""
        for name, eintrag in (("leerer Link", _mit(external_urls={"spotify": ""})),
                              ("kein Link", _mit(external_urls={"spotify": None}))):
            with self.subTest(name):
                sps, ergebnis, log = _suche({"tracks": {"items": [eintrag]}})
                self.assertEqual(ergebnis, ("https://open.spotify.com/track/x", 300, "x"), log)
                self.assertFalse(sps.errored, log)

    def test_die_drei_genannten_formen(self):
        """Zweiter Nachtrag 05.12.2026: die Beispiele des Satzes,
        jedes ueber das echte find_upgrade - 'a title that is not text', 'a
        negative length', 'a link that is neither empty nor begins with
        https://' (auch nicht mit Leerzeichen davor oder in Grossbuchstaben)."""
        for name, eintrag in (("Titel als Zahl", _mit(name=5)), ("Titel als Liste", _mit(name=["Rush"])),
                              ("negative Laenge", _mit(duration_ms=-1)), ("negative Kommazahl", _mit(duration_ms=-0.5)),
                              ("Link ohne https", _mit(external_urls={"spotify": "http://open.spotify.com/track/x"})),
                              ("Link als Wort", _mit(external_urls={"spotify": "x"})),
                              ("Link als Zahl", _mit(external_urls={"spotify": 0})),
                              ("Link mit Leerzeichen davor", _mit(external_urls={"spotify": " https://open.spotify.com/x"})),
                              ("Link in Grossbuchstaben", _mit(external_urls={"spotify": "HTTPS://open.spotify.com/x"}))):
            with self.subTest(name):
                sps, ergebnis, log = _suche({"tracks": {"items": [eintrag]}})
                self.assertIsNone(ergebnis)
                self.assertTrue(sps.errored, log)
                self.assertTrue(_ohne_liste(log), log)

    def test_andere_form_ist_unvollstaendig(self):
        """Nachtrag 05.12.2026: nicht nur ein fehlendes Feld,
        auch eines in einer Form, die find_upgrade nicht lesen kann."""
        for name, eintrag in (("id als Zahl", _mit(id=123)), ("Titel als Zahl", _mit(name=5)),
                              ("Laenge als Text", _mit(duration_ms="300000")), ("negative Laenge", _mit(duration_ms=-1)),
                              ("Artists als Text", _mit(artists="A")), ("Link-Feld als Text", _mit(external_urls="x")),
                              ("Link ohne Adresse", _mit(external_urls={"spotify": "x"}))):
            with self.subTest(name):
                sps, ergebnis, log = _suche({"tracks": {"items": [eintrag]}})
                self.assertIsNone(ergebnis)
                self.assertTrue(sps.errored, log)
                self.assertTrue(_ohne_liste(log), log)

    def test_leere_werte_gelten_als_gelesen(self):
        """Der Klammerzusatz des Satzes: 'an empty title, an empty artist
        list or a length of 0 is read as given' - eine gelesene Suche ohne
        Fund, kein errored."""
        for name, eintrag in (("leerer Titel", _mit(name="")), ("keine Artists", _mit(artists=[])),
                              ("Laenge 0", _mit(duration_ms=0))):
            with self.subTest(name):
                sps, ergebnis, log = _suche({"tracks": {"items": [eintrag]}})
                self.assertIsNone(ergebnis)
                self.assertFalse(sps.errored, log)
                self.assertFalse(_ohne_liste(log), log)

    def test_jedes_genannte_feld(self):
        for feld in ("id", "name", "duration_ms", "artists"):
            with self.subTest(feld=feld):
                sps, ergebnis, log = _suche({"tracks": {"items": [_ohne(feld)]}})
                self.assertIsNone(ergebnis)
                self.assertTrue(sps.errored, log)
                self.assertTrue(_ohne_liste(log), log)


class TestZusatzAusserhalbDerKuerzelListe(unittest.TestCase):
    """Nachtrag 05.12.2026 (Blickwinkel Bandcamp): '(GB)'
    steht nicht in der Kuerzel-Liste des Namensvergleichs.

    Anlass: die Anleitung sprach am Artist-Namen allgemein von 'a country
    code'. Der Namensvergleich kennt aber eine feste Liste; ein Zusatz
    ausserhalb davon ('(GB)', '(AUS)') ist Teil des Namens - 'Aria' ist kein
    Fund fuer 'Aria (GB)'. Gemessen am veroeffentlichten Stand und am Stand
    dieses Nachtrags: gleich, in jeder Quelle.
    Entscheidung: die Liste bleibt, wie sie ist (ein nacktes letztes Wort wie
    'In' oder 'Oz' wuerde sonst zum Kuerzel); die Anleitung sagt es jetzt.
    Absicht: der Satz steht woertlich da, die genannten Kuerzel stehen in der
    Liste, und das Beispiel laeuft ueber die echte Suche jeder Quelle."""

    SATZ = ("a country code here is one of a fixed list of common codes (*UK*, *US*, *NL*, *DE*, *FR*, *IT*, *ES*, *BE*, "
            "*AU* and others); any other addition, such as *(GB)* or *(AUS)*, is part of the name, so *Aria* is no find "
            "for *Aria (GB)*")

    def test_satz(self):
        self.assertIn(self.SATZ, _readme())

    def test_genannte_kuerzel_stehen_in_der_liste(self):
        for code in ("uk", "us", "nl", "de", "fr", "it", "es", "be", "au"):
            with self.subTest(code=code):
                self.assertIn(code, _COUNTRY_CODE_TOKENS)
        for zusatz in ("gb", "aus"):
            with self.subTest(zusatz=zusatz):
                self.assertNotIn(zusatz, _COUNTRY_CODE_TOKENS)

    def test_zusatz_ist_teil_des_namens(self):
        for spotify, shop in (("Aria (GB)", "Aria"), ("Aria", "Aria (GB)"), ("Elroy (AUS)", "Elroy"),
                              ("Elroy", "Elroy (AUS)"), ("Aria (GB)", "Aria (UK)")):
            for schalter in ({}, {"spotify_first": True}, {"strict_country": True}):
                with self.subTest(spotify=spotify, shop=shop, schalter=schalter):
                    self.assertFalse(artist_names_match(spotify, shop, **schalter))
        # dieselbe Schreibung des Zusatzes bleibt derselbe Name
        self.assertTrue(artist_names_match("Aria (GB)", "Aria [GB]", strict_country=True))
        # Gegenprobe: ein Kuerzel der Liste, das nur der Spotify-Name traegt
        self.assertTrue(artist_names_match("Aria (UK)", "Aria", spotify_first=True))

    def test_kein_fund_in_den_quellen(self):
        for shop, suche in (
            ("SoundCloud", lambda: _sc("Aria (GB)", "Faith", "Aria - Faith")),
            ("Bandcamp", lambda: _bc("Aria (GB)", "Faith", "Faith (Extended Mix)", bc_artist="Aria")),
            ("Hardtunes", lambda: _ht("Aria (GB)", "Faith", "Aria - Faith (Extended Mix)")),
            ("Blackreaper", lambda: _br("Aria (GB)", "Faith", "Aria - Faith (Extended Mix)")),
            ("Hypeddit", lambda: _hy_artist("Aria (GB)", "Aria")),
            ("Beatport", lambda: _bp(["Aria (GB)"], [_e(1, "Faith", "Extended Mix", artists=("Aria",))])[0]),
            ("Spotify-Schritt", lambda: _sp("Faith", "Faith (Extended Mix)", src_artists=["Aria (GB)"],
                                            cand_artists=["Aria"])),
        ):
            with self.subTest(shop=shop):
                self.assertIsNone(suche())

    def test_gegenprobe_kuerzel_der_liste(self):
        """Mit einem Kuerzel der Liste am Spotify-Namen findet jede dieser
        Quellen den Track unter dem Namen ohne Kuerzel (der Spotify-Schritt
        verlangt beidseitig dasselbe Kuerzel und fehlt hier)."""
        for shop, suche in (
            ("SoundCloud", lambda: _sc("Aria (UK)", "Faith", "Aria - Faith")),
            ("Bandcamp", lambda: _bc("Aria (UK)", "Faith", "Faith (Extended Mix)", bc_artist="Aria")),
            ("Hardtunes", lambda: _ht("Aria (UK)", "Faith", "Aria - Faith (Extended Mix)")),
            ("Blackreaper", lambda: _br("Aria (UK)", "Faith", "Aria - Faith (Extended Mix)")),
            ("Hypeddit", lambda: _hy_artist("Aria (UK)", "Aria")),
            ("Beatport", lambda: _bp(["Aria (UK)"], [_e(1, "Faith", "Extended Mix", artists=("Aria",))])[0]),
        ):
            with self.subTest(shop=shop):
                self.assertIsNotNone(suche())


class TestLibraryAndAmTitelrand(unittest.TestCase):
    """Eigene Nachmessung 05.12.2026: der Satz zum Titelvergleich des
    Library-Abgleichs und seine Beispiele ueber den echten Abgleich."""

    SATZ = ("(case, accents and apostrophes ignored; `&`, `and` and no connector count the same between two words of "
            "the same part of the title \u2014 a bracket, what follows a dash between spaces and a guest credit are parts "
            "of their own, and a word with a digit (*2*, *U2*, *4ever*) is no word here; at the start or end of such a "
            "part an *and* or `&` is a word of its own: *And Then* is not *Then*, *Vitamin & 2* not *Vitamin 2*, *Then "
            "And (Reprise)* not *Then (Reprise)*; the shop search further down has its own rule for a lone `&`)")

    def test_satz(self):
        text = " ".join(_readme().split())
        self.assertIn(self.SATZ, text)
        self.assertNotIn("`&`, `and` and no connector count the same)", text)
        self.assertNotIn("a number is no word here", text)
        self.assertNotIn("a number does not count as a word here", text)
        # derselbe Zusatz im Absatz der Shop-Titel (dritter Nachtrag, NK3-A2)
        self.assertIn("a word with a digit (*2*, *U2*, *4ever*) does not count as a word here, so *Vitamin N 2* is "
                      "not *Vitamin 2*", text)

    def test_beispiele(self):
        import tempfile

        from musicautomate.core.library_index import LibraryIndex

        def vorhanden(titel, datei):
            with tempfile.TemporaryDirectory() as tmp:
                open(os.path.join(tmp, f"Artist - {datei}.mp3"), "wb").close()
                idx = LibraryIndex(library_dir=tmp)
                idx.scan()
                return idx.match_tracks([{"id": "x", "artist": "Artist", "title": titel}], threshold=85,
                                        accept_longer_version=True).get("x")

        self.assertIsNone(vorhanden("And Then", "Then"))
        self.assertIsNone(vorhanden("Vitamin & 2", "Vitamin 2"))
        self.assertIsNone(vorhanden("Then And (Reprise)", "Then (Reprise)"))
        self.assertIsNone(vorhanden("Then And - Live At Home", "Then - Live At Home"))
        self.assertIsNone(vorhanden("Then And feat. Kirov", "Then feat. Kirov"))
        self.assertIsNone(vorhanden("Me & U2", "Me U2"))
        self.assertIsNone(vorhanden("Love & 4ever", "Love 4ever"))
        self.assertIsNotNone(vorhanden("Rock & Roll", "Rock Roll"))
        self.assertIsNotNone(vorhanden("Rock and Roll", "Rock & Roll"))
        self.assertIsNotNone(vorhanden("Rock & Roll (Reprise)", "Rock Roll (Reprise)"))

    def test_wort_mit_ziffer_im_shop_kern(self):
        """Der Satz der Shop-Titel: ein Wort mit Ziffer verankert keinen
        Verbinder ('N', 'and'); zwischen zwei Titelwoertern faellt er weg."""
        from musicautomate.shops.utils import _drop_inner_connectors
        for woerter in (["Vitamin", "N", "2"], ["Love", "and", "4ever"], ["Me", "N", "U2"]):
            with self.subTest(woerter=woerter):
                self.assertEqual(_drop_inner_connectors(woerter), woerter)
        self.assertEqual(_drop_inner_connectors(["Me", "and", "2k", "Friends"]), ["Me", "2k", "Friends"])
        self.assertEqual(_drop_inner_connectors(["Love", "N", "Hate"]), ["Love", "Hate"])


if __name__ == "__main__":
    unittest.main()
