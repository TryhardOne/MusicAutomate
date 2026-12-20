"""Audit 04.12.2026, Nachtrag vom 05.12.2026: Bandcamp, Seite eines Namensvetters mit Laenderkuerzel.

Anlass: Spotify 'DBL - Faith' fand auf Bandcamp einen Track mit dem Credit
'dBL', der auf der Seite des Acts 'dBL (UK)' liegt - genau das echte
Namensvetter-Paar der vierten Welle, beide haben einen Track 'Faith'. Der Fund
haette den Track aus der Playlist genommen.

Ursache: fuer den Artist reicht EIN passender Name unter h2-Artist,
Track-Credit und Seiten-Inhaber (Label-Seiten: dort ist der Inhaber das
Label). Der Credit 'dBL' passt zu 'DBL'; dass der Inhaber derselbe Name MIT
einem Kuerzel ist, las niemand. Die vierte Welle hatte nur die Gegenrichtung
geschlossen (Seite 'DBL', Credit 'dBL (UK)').

Absicht: ist der Seiten-Inhaber - oder ein Name seines Credits - bis auf ein
Laenderkuerzel, das nur ER fuehrt, einer der Spotify-Artists, dann gehoert
die Seite dem Namensvetter und der Track ist kein Fund. Das ist die Regel
der vierten Welle ('ein Kuerzel nur am Shop-Namen = anderer Act'), gelesen am
Inhaber der Seite. Eine Label-Seite mit anderem Namen aendert nichts, und
ein Kuerzel, das Spotify selbst fuehrt, auch nicht.

Nachtrag 05.12.2026: dieselbe Luecke, wenn Spotify selbst ein
Kuerzel fuehrt und die Seite dem Namensvetter mit einem ANDEREN gehoert -
Spotify 'Rein (NL)', Seite 'Rein (DE)', Credit 'Rein' war ein Fund, obwohl
zwei Kuerzel nur gleich denselben Act meinen. Absicht: auch dann gehoert
die Seite dem Namensvetter, ausser ein Credit auf ihr nennt den
Spotify-Artist MIT dessen Kuerzel (dann entscheidet der Credit, wie bisher).

Zweiter Nachtrag 05.12.2026, nur Tests: ein
Credit mit dem Kuerzel der SEITE ist keine Ausnahme ('Rein (DE)' auf der
Seite 'Rein (DE)' nennt nicht Spotifys 'Rein (NL)'), und die Ausnahme
'eigene Seite eines Spotify-Artists' gilt auch fuer einen Namen im Credit
einer Seite mehrerer Acts ('Kai (UK) & Exceed').

Kein Netz: Suche und Seite sind Attrappen.
"""

import unittest

from tests.test_audit_laenderkuerzel_richtung import BC_URL, _bc

FUND = (BC_URL, 400)


class TestSeiteDesNamensvetters(unittest.TestCase):

    def test_credit_ohne_kuerzel_auf_seite_mit_kuerzel(self):
        for page in (
            {"page_artist": "dBL (UK)", "track_artist": "dBL"},
            {"page_artist": "dBL (UK)", "artist": "dBL"},
            {"page_artist": "dBL [UK]", "track_artist": "DBL"},
            {"page_artist": "dBL UK", "track_artist": "dBL"},
            {"page_artist": "dBL (UK)", "artist": "dBL", "track_artist": "dBL"},
        ):
            with self.subTest(page=page):
                self.assertIsNone(_bc("DBL", "Faith", 223, page))

    def test_mehrere_artists(self):
        """Auch im Collab-Credit, als zweiter Spotify-Artist und wenn die
        Seite selbst einen Credit aus mehreren Namen traegt."""
        for page, alle in (
            ({"page_artist": "dBL (UK)", "artist": "dBL & T78"}, ["DBL", "T78"]),
            ({"page_artist": "dBL (UK) & T78", "artist": "dBL & T78"}, ["DBL", "T78"]),
            ({"page_artist": "dBL (UK)", "artist": "T78 & dBL"}, ["T78", "DBL"]),
        ):
            with self.subTest(page=page):
                self.assertIsNone(_bc(alle[0], "Faith", 223, page, all_artists=alle))

    def test_kuerzel_wort_am_namensende(self):
        """Ein Kuerzel-Wort am Ende zaehlt wie ueberall als Kuerzel: die
        Seite 'Nico De' ist nicht Spotifys 'Nico' (stehende Grenze)."""
        self.assertIsNone(_bc("Nico", "Faith", 223, {"page_artist": "Nico De", "track_artist": "Nico"}))

    def test_seite_mit_anderem_kuerzel_als_spotify(self):
        for artist, title, laenge, page, alle in (
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein [DE]", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein DE", "track_artist": "rein"}, None),
            ("Exceed (UK)", "Blinded", 200, {"page_artist": "Exceed (NL)", "track_artist": "Exceed"}, None),
            ("Exceed (UK)", "Blinded", 200, {"page_artist": "Exceed (NL)", "artist": "Exceed"}, None),
            ("J72", "NrG", 200, {"page_artist": "Rein (DE)", "artist": "J72 & Rein"}, ["J72", "Rein (NL)"]),
            ("J72", "NrG", 200, {"page_artist": "Rein (DE) & J72", "artist": "J72 & Rein"}, ["J72", "Rein (NL)"]),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "artist": "Rein", "track_artist": "Rein"}, None),
            # ein Credit mit dem Kuerzel der Seite nennt nicht den Spotify-Artist
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "artist": "Rein", "track_artist": "Rein (DE)"}, None),
            ("Exceed (UK)", "Blinded", 200,
             {"page_artist": "Exceed (NL)", "artist": "Exceed", "track_artist": "Exceed (NL)"}, None),
        ):
            with self.subTest(page=page):
                self.assertIsNone(_bc(artist, title, laenge, page, all_artists=alle))

    def test_namensvetter_regel_direkt(self):
        """Die Regel selbst, ohne Suche: der Credit mit dem Kuerzel der Seite
        ist keine Ausnahme, der mit Spotifys Kuerzel schon; ein Name aus dem
        Credit einer Seite mehrerer Acts, der selbst ein Spotify-Artist des
        Tracks ist, ist nie ein Namensvetter (zweiter Nachtrag
        05.12.2026, NK2-BC-T1 und NK2-BC-T2)."""
        from musicautomate.shops.bandcamp import BandcampSearch
        seite = BandcampSearch._namesake_page
        self.assertTrue(seite("Rein (DE)", ["Rein (NL)"], ("Rein", "Rein (DE)")))
        self.assertTrue(seite("Rein (DE)", ["Rein (NL)"], ("Rein",)))
        self.assertFalse(seite("Rein (DE)", ["Rein (NL)"], ("Rein", "Rein (NL)")))
        self.assertFalse(seite("Kai (UK) & Exceed", ["Kai", "Kai (UK)"], ("Kai",)))
        self.assertTrue(seite("Kai (UK) & Exceed", ["Kai"], ("Kai",)))
        self.assertTrue(seite("Kai (NL) & Exceed", ["Kai", "Kai (UK)"], ("Kai",)))

    def test_anderes_kuerzel_log_und_kein_errored(self):
        from unittest import mock
        from musicautomate.shops.bandcamp import BandcampSearch
        lines = []
        bc = BandcampSearch(log=lines.append)
        data = {"title": "NrG", "artist": None, "track_artist": "Rein", "page_artist": "Rein (DE)",
                "length": 400, "mix": None}
        with mock.patch.object(bc, "_search", return_value=[BC_URL]), \
             mock.patch.object(bc, "_parse_page", return_value=data):
            self.assertIsNone(bc.find_upgrade("Rein (NL)", "NrG", 200, all_artists=["Rein (NL)"]))
        self.assertFalse(bc.errored, lines)
        self.assertTrue(any("Rein (DE)" in line and "Rein (NL)" in line for line in lines), lines)

    def test_log_nennt_den_seiten_inhaber(self):
        from unittest import mock
        from musicautomate.shops.bandcamp import BandcampSearch
        lines = []
        bc = BandcampSearch(log=lines.append)
        data = {"title": "Faith", "artist": None, "track_artist": "dBL", "page_artist": "dBL (UK)",
                "length": 400, "mix": None}
        with mock.patch.object(bc, "_search", return_value=[BC_URL]), \
             mock.patch.object(bc, "_parse_page", return_value=data):
            self.assertIsNone(bc.find_upgrade("DBL", "Faith", 223, all_artists=["DBL"]))
        self.assertFalse(bc.errored, lines)
        self.assertTrue(any("dBL (UK)" in line and "DBL" in line for line in lines), lines)


class TestFundeBleiben(unittest.TestCase):

    def test_label_seite_und_eigene_seite(self):
        for artist, title, laenge, page, alle in (
            ("DBL", "Faith", 223, {"page_artist": "Some Label", "track_artist": "DBL"}, None),
            ("DBL", "Faith", 223, {"page_artist": "dBL Records", "track_artist": "DBL"}, None),
            ("DBL", "Faith", 223, {"page_artist": "Faith (UK)", "track_artist": "DBL"}, None),
            ("DBL", "Faith", 223, {"page_artist": "Various Artists", "artist": "DBL"}, None),
            ("DBL", "Faith", 223, {"page_artist": "DBL", "track_artist": "DBL"}, None),
            ("Mad Dog", "Faith", 223, {"page_artist": "DJ Mad Dog", "track_artist": "Mad Dog"}, None),
            ("Rocketman", "Faith", 223, {"page_artist": "The Rocketman", "track_artist": "Rocketman"}, None),
            ("J72", "NrG", 200, {"page_artist": "Some Label (UK)", "artist": "J72 & Rein"}, ["J72", "Rein (NL)"]),
        ):
            with self.subTest(page=page):
                self.assertEqual(_bc(artist, title, laenge, page, all_artists=alle), FUND)

    def test_kuerzel_das_spotify_selbst_fuehrt(self):
        for artist, title, laenge, page, alle in (
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (NL)", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein", "artist": "Rein (NL)"}, None),
            ("Nico De", "Faith", 223, {"page_artist": "Nico De", "track_artist": "Nico De"}, None),
            ("J72", "NrG", 200, {"page_artist": "Rein (NL)", "artist": "J72 & Rein"}, ["J72", "Rein (NL)"]),
        ):
            with self.subTest(page=page):
                self.assertEqual(_bc(artist, title, laenge, page, all_artists=alle), FUND)

    def test_seite_mit_anderem_kuerzel_ist_kein_namensvetter_des_credits(self):
        """Wie bisher: die Seite 'Exceed (NL)' fuehrt einen Track, dessen
        Credit genau Spotifys 'Exceed (UK)' nennt - der Credit entscheidet."""
        self.assertEqual(_bc("Exceed (UK)", "Blinded", 200,
                             {"page_artist": "Exceed (NL)", "track_artist": "Exceed (UK)"}), FUND)

    def test_track_zweier_namensgleicher_acts(self):
        """Die Seite eines Spotify-Artists dieses Tracks ist nie die eines
        Namensvetters; auf der Seite eines Dritten entscheidet ein Credit,
        der einen der beiden mit dessen Kuerzel nennt."""
        zwei = ["Kai (UK)", "Kai (NL)"]
        for page, alle, soll in (
            ({"page_artist": "Kai (NL)", "track_artist": "Kai"}, zwei, FUND),
            ({"page_artist": "Kai (NL)", "artist": "Kai & Kai (NL)"}, zwei, FUND),
            ({"page_artist": "Kai (UK)", "track_artist": "Kai"}, zwei, FUND),
            ({"page_artist": "Kai (DE)", "track_artist": "Kai (UK)"}, zwei, FUND),
            ({"page_artist": "Kai (DE)", "artist": "Kai & Kai (NL)"}, zwei, FUND),
            ({"page_artist": "Kai (DE)", "track_artist": "Kai"}, zwei, None),
            ({"page_artist": "Kai (DE)", "artist": "Kai & Kai"}, zwei, None),
            ({"page_artist": "Kai (UK)", "track_artist": "Kai"}, ["Kai", "Kai (UK)"], FUND),
            ({"page_artist": "Kai (NL)", "track_artist": "Kai"}, ["Kai", "Kai (UK)"], None),
            # die Seite mehrerer Acts, einer davon ein Spotify-Artist dieses Tracks
            ({"page_artist": "Kai (UK) & Exceed", "track_artist": "Kai"}, ["Kai", "Kai (UK)"], FUND),
            ({"page_artist": "Exceed & Kai (UK)", "artist": "Kai & Kai"}, ["Kai", "Kai (UK)"], FUND),
            ({"page_artist": "Kai (NL) & Exceed", "track_artist": "Kai"}, ["Kai", "Kai (UK)"], None),
        ):
            with self.subTest(page=page, alle=alle):
                self.assertEqual(_bc(alle[0], "NrG", 200, page, all_artists=alle), soll)

    def test_credit_mit_spotifys_kuerzel_oder_andere_seite_bleibt_fund(self):
        for artist, title, laenge, page, alle in (
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "artist": "Rein (NL)"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "track_artist": "Rein [NL]"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "track_artist": "Rein NL"}, None),
            ("J72", "NrG", 200, {"page_artist": "Rein (DE)", "artist": "J72 & Rein (NL)"}, ["J72", "Rein (NL)"]),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Hard Music DE", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein Records (DE)", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Reinier (DE)", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein (NL)", "track_artist": "Rein"}, None),
            ("Rein (NL)", "NrG", 200, {"page_artist": "Rein [nl]", "track_artist": "Rein"}, None),
        ):
            with self.subTest(page=page):
                self.assertEqual(_bc(artist, title, laenge, page, all_artists=alle), FUND)


class TestAnleitungNenntDieSeite(unittest.TestCase):

    def test_satz_und_beispiel(self):
        import os
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("A country code that only the shop adds means a different act (*dBL (UK)* is not *DBL*; on "
                      "Bandcamp the owner of the page counts too, for the Spotify artists of a track, not for a "
                      "remixer named only in its title: a track credited to *dBL* on the page of *dBL (UK)* is "
                      "theirs, and one credited to *Rein* on the page of *Rein (DE)* is not by *Rein (NL)* unless "
                      "the credit itself says *Rein (NL)*), and codes on both sides must be equal", text)
        self.assertEqual(_bc("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "track_artist": "Rein (NL)"}), FUND)
        # der Inhaber zaehlt fuer die Spotify-Artists des Tracks, nicht fuer einen Remixer nur im Titel
        remix = {"page_artist": "dBL (UK)", "artist": "Kai", "title": "Faith (DBL Extended Remix)"}
        self.assertEqual(_bc("Kai", "Faith - DBL Remix", 223, remix), FUND)
        self.assertIsNone(_bc("Kai", "Faith - DBL Remix", 223, remix, all_artists=["Kai", "DBL"]))
        self.assertIsNone(_bc("DBL", "Faith", 223, {"page_artist": "dBL (UK)", "track_artist": "dBL"}))
        self.assertEqual(_bc("DBL", "Faith", 223, {"page_artist": "Some Label", "track_artist": "dBL"}), FUND)
        # 'codes on both sides must be equal' gilt auch fuer den Inhaber der Seite
        self.assertIsNone(_bc("Rein (NL)", "NrG", 200, {"page_artist": "Rein (DE)", "track_artist": "Rein"}))
        self.assertEqual(_bc("Rein (NL)", "NrG", 200, {"page_artist": "Rein (NL)", "track_artist": "Rein"}), FUND)


if __name__ == "__main__":
    unittest.main()
