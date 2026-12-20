"""Kern Titel, Audit 04.12.2026 (Fix-Paket k2): verpasste Funde, weil der
Basistitel Woerter behielt, die zur Fassung gehoeren.

Gemeinsame Ursache: clean_base_title strich eine Fassungs-Angabe nur auf
einer Seite ('mix' im benannten Mix, 'spotify' im Spotify Edit, 'edit' vor
'Remaster', 'remastered' statt 'remaster'), und '&' gegen 'and' wurde in der
Zahl (base_title_ratio) bzw. bei Spotify (_title_ok) nicht beidseitig
gleich behandelt. Jeder Fall ist ein echter Track aus Korpus oder
Spotify-Echtlauf des Audits 04.12.2026. Praezision vor Recall: zu jeder
Lockerung stehen die Gegenproben als eigene Tests.
"""
import os
import unittest
from unittest import mock

os.environ.setdefault("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")

from musicautomate.shops.utils import (
    base_title_ratio, clean_base_title, extract_mix_type, same_version,
)
from musicautomate.shops.spotify_search import SpotifySearch


# ----------------------------------------------------------------------
# Attrappen: echte Shop-Wege, nur Netz und Seiten ersetzt
# ----------------------------------------------------------------------

class _FakeSp:
    def __init__(self, items):
        self.items = items
        self.queries = []

    def search(self, q, type, limit):
        self.queries.append(q)
        return {"tracks": {"items": self.items}}


def _sp_item(tid, name, sec, artists):
    return {"id": tid, "name": name, "duration_ms": sec * 1000,
            "artists": [{"name": a} for a in artists]}


def _spotify(title, sec, cands, artists):
    """SpotifySearch.find_upgrade gegen eine feste Kandidatenliste
    [(name, sek[, artists])]; liefert (Ergebnis, Suchabfragen)."""
    items = [_sp_item(f"id{i}", c[0], c[1], c[2] if len(c) > 2 else artists)
             for i, c in enumerate(cands)]
    fake = _FakeSp(items)
    s = SpotifySearch(fake)
    res = s.find_upgrade(artists[0], title, sec, exclude_id="src", all_artists=list(artists))
    return res, fake.queries


def _sc(title, sc_title, artists):
    """SoundCloudSearch.find_download mit genau einer Trefferseite."""
    from musicautomate.shops.soundcloud import SoundCloudSearch
    url = "https://soundcloud.com/u/t"
    sc = SoundCloudSearch(log=lambda _m: None)
    with mock.patch.object(sc, "_search", return_value=[url]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, artists[0])), \
         mock.patch.object(sc, "_check_download", return_value=url):
        return sc.find_download(artists[0], title, all_artists=list(artists))


def _hardtunes(artist, title, h1, length=420, spotify_len=210):
    from musicautomate.shops.hardtunes import HardtunesSearch
    ht = HardtunesSearch()
    slug = "-".join("".join(ch if ch.isalnum() else " " for ch in h1.lower()).split())
    url = "https://www.hardtunes.com/tunes/" + slug + "/1"
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, length)):
        return ht.find_upgrade(artist, title, spotify_len)


def _bc_title_ok(src_title, cand_title):
    from musicautomate.shops.bandcamp import BandcampSearch
    from musicautomate.shops.utils import normalize
    why, _bc, _score = BandcampSearch._title_problem(normalize(clean_base_title(src_title)), cand_title)
    return why is None


def _beatport(title, sec, track_name, mix_name, length, artists):
    from musicautomate.shops.beatport import BeatportSearch
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    tracks = [{"track_id": 1, "track_name": track_name, "mix_name": mix_name,
               "length_ms": length * 1000, "artists": [{"artist_name": a} for a in artists]}]
    queries = []
    bp._search = lambda q: (queries.append(q), list(tracks))[1]
    bp._search_releases = lambda q: []
    return bp.find_upgrade(artists[0], title, sec, all_artists=list(artists)), queries


# ----------------------------------------------------------------------
# KT-01 / QU-01: '<Name> Mix' gegen '<Name> Extended Mix'
# ----------------------------------------------------------------------

FERRY = ["Ferry Corsten", "Marsh"]
WARP = ["Warp Brothers"]
DAMIAN = ["Damian LH", "Al Storm", "Rob IYF", "Dark Shadows"]
YELLOW = ["YellowHeads", "Lautaro Gabioud"]


class TestBenannterMixGegenExtended(unittest.TestCase):
    """KT-01/QU-01: clean_base_title strich 'Extended Mix' als Ganzes, liess
    beim benannten Mix aber 'mix' stehen ('attraction ferry s mix' gegen
    'attraction ferry s'). same_version sagte schon True, die Titelpruefung
    von Spotify, SoundCloud, Bandcamp und Hardtunes scheiterte (Ratio 0).
    Absicht: In einer Mix-Angabe faellt das abschliessende 'mix' immer, wie
    'edit' und 'version' schon."""

    PAARE = (
        ("Float - Dark Shadows Mix", "Float (Dark Shadows Extended Mix)"),
        ("Take Me Deeper - Peak Mode Mix", "Take Me Deeper (Peak Mode Extended Mix)"),
        ("Cosmic Grid - Peak Mode Mix", "Cosmic Grid - Peak Mode Extended Mix"),
        ("Attraction - Ferry's Mix", "Attraction - Ferry's Extended Mix"),
        ("Phatt Bass - Aquagen Short Mix", "Phatt Bass - Aquagen Club Mix"),
        ("Phatt Bass - Luca Secco & Craftkind Power House Mix",
         "Phatt Bass - Luca Secco & Craftkind Power House Extended Mix"),
        ("Fire - Festival Mix", "Fire (Festival Extended Mix)"),
    )

    def test_basistitel_gleich(self):
        for src, cand in self.PAARE:
            with self.subTest(src=src):
                self.assertEqual(clean_base_title(src), clean_base_title(cand))
                self.assertTrue(same_version(src, cand))

    def test_spotify_echtlauf_ferry(self):
        """Echt im Spotify-Echtlauf: Attraction - Ferry's Mix (228 s) und
        Ferry's Extended Mix (420 s), dieselben Artists."""
        res, _q = _spotify("Attraction - Ferry's Mix", 228,
                           [("Attraction - Ferry's Extended Mix", 420)], FERRY)
        self.assertIsNotNone(res)
        self.assertEqual(res[1], 420)

    def test_spotify_echtlauf_aquagen(self):
        """Echter Kandidat: 'Phatt Bass - Aquagen Short Mix' (196 s) gegen
        '- Aquagen Club Mix' (287 s)."""
        res, _q = _spotify("Phatt Bass - Aquagen Short Mix", 196,
                           [("Phatt Bass - Aquagen Club Mix", 287)], WARP)
        self.assertIsNotNone(res)
        self.assertEqual(res[1], 287)

    def test_soundcloud_und_bandcamp(self):
        self.assertIsNotNone(_sc("Float - Dark Shadows Mix",
                                 "Damian LH - Float (Dark Shadows Extended Mix)", DAMIAN))
        self.assertTrue(_bc_title_ok("Take Me Deeper - Peak Mode Mix",
                                     "Take Me Deeper (Peak Mode Extended Mix)"))

    def test_hardtunes(self):
        res = _hardtunes("Warp Brothers", "Phatt Bass - Aquagen Short Mix",
                         "Warp Brothers - Phatt Bass (Aquagen Club Mix)", length=287, spotify_len=196)
        self.assertIsNotNone(res)

    def test_gegenproben_andere_fassung(self):
        """QU-01: fremder Mix-Name, Dub Mix, namenloses Extended
        Mix zum benannten Mix, Festival gegen Techno, Festival Mix gegen
        nacktes '(Festival)' bleiben abgelehnt."""
        src, sec = "Attraction - Ferry's Mix", 228
        for cand in ("Attraction - Marsh's Extended Mix", "Attraction - Extended Mix",
                     "Attraction - Ferry's Dub Mix", "Attraction"):
            with self.subTest(cand=cand):
                res, _q = _spotify(src, sec, [(cand, 420)], FERRY)
                self.assertIsNone(res)
                self.assertIsNone(_sc(src, "Ferry Corsten - " + cand, FERRY))
        for src, cand in (("Fire - Festival Mix", "Fire (Techno Extended Mix)"),
                          ("Fire - Festival Mix", "Fire (Festival)"),
                          ("Fire - Festival Mix", "Fire (Extended Mix)"),
                          ("Fire", "Fire (Festival Extended Mix)")):
            with self.subTest(src=src, cand=cand):
                ok = (SpotifySearch.__new__(SpotifySearch)._title_ok(src, cand)
                      and same_version(src, cand))
                self.assertFalse(ok)

    def test_kuerzere_fassung_bleibt_kein_fund(self):
        res, _q = _spotify("Phatt Bass - Aquagen Club Mix", 287,
                           [("Phatt Bass - Aquagen Short Mix", 300)], WARP)
        self.assertIsNone(res)

    def test_haupttitel_und_mix_cut_unberuehrt(self):
        """Nur Qualifier: 'Mix' im Haupttitel und 'Mix Cut' bleiben."""
        self.assertEqual(clean_base_title("The Mix"), "the mix")
        self.assertEqual(clean_base_title("Fire (Mix Cut)"), "fire")
        self.assertEqual(clean_base_title("Fire (Mix Tape Mix)"), "fire mix tape")


# ----------------------------------------------------------------------
# KT-04 / BP-01 / BC-03: 'Spotify Edit'
# ----------------------------------------------------------------------

RAVERS = ["Charly Lownoise", "Mental Theo", "Bass Function"]
RAVERS_SRC = "Ravers of the Galaxy - Spotify Edit"


class TestSpotifyEdit(unittest.TestCase):
    """KT-04/BP-01/BC-03: 'Spotify Edit' galt als benannte Fassung 'spotify'
    (Basistitel 'ravers of the galaxy spotify', Mix-Typ None, Suchabfrage mit
    'spotify'). Extended und Original Mix desselben Tracks fielen in allen
    Shops durch. Absicht: die GANZE Angabe 'Spotify Edit' ist eine
    namenlose Kurzfassung wie 'Radio Edit'; das Wort 'spotify' allein
    ('Spotify Singles', 'Live at Spotify') bleibt eine eigene Fassung."""

    def test_kern(self):
        self.assertEqual(clean_base_title(RAVERS_SRC), "ravers of the galaxy")
        self.assertEqual(extract_mix_type(RAVERS_SRC), "radio")
        for cand in ("Ravers of the Galaxy (Extended Mix)", "Ravers of the Galaxy (Original Mix)",
                     "Ravers of the Galaxy - Extended Mix", "Ravers of the Galaxy"):
            with self.subTest(cand=cand):
                self.assertTrue(same_version(RAVERS_SRC, cand))

    def test_spotify_findet_extended_ohne_spotify_in_abfrage(self):
        res, queries = _spotify(RAVERS_SRC, 168, [("Ravers of the Galaxy - Extended Mix", 228)], RAVERS)
        self.assertIsNotNone(res)
        self.assertEqual(res[1], 228)
        self.assertTrue(queries)
        self.assertFalse(any("spotify" in q.lower() for q in queries))

    def test_beatport_findet_extended(self):
        res, queries = _beatport(RAVERS_SRC, 168, "Ravers of the Galaxy", "Extended Mix", 228, RAVERS)
        self.assertIsNotNone(res)
        self.assertFalse(any("spotify" in q.lower() for q in queries))

    def test_bandcamp_und_soundcloud(self):
        self.assertTrue(_bc_title_ok(RAVERS_SRC, "Ravers of the Galaxy (Extended Mix)"))
        self.assertIsNotNone(_sc(RAVERS_SRC, "Charly Lownoise - Ravers of the Galaxy (Extended Mix)", RAVERS))

    def test_gegenproben(self):
        """BC-03: Spotify-Live-Aufnahmen bleiben eigene
        Fassungen; fremder Remix und kuerzere Fassung bleiben abgelehnt."""
        for src in ("Ravers of the Galaxy - Spotify Singles", "Ravers of the Galaxy - Live at Spotify",
                    "Ravers of the Galaxy - Spotify Session"):
            with self.subTest(src=src):
                self.assertNotEqual(clean_base_title(src), "ravers of the galaxy")
                res, _q = _spotify(src, 168, [("Ravers of the Galaxy - Extended Mix", 228)], RAVERS)
                self.assertIsNone(res)
        for cand, sec in (("Ravers of the Galaxy - Mike Remix", 300),
                          ("Ravers of the Galaxy - Extended Mix", 170),
                          ("Ravers of the Galaxy - Kick Edit", 300)):
            with self.subTest(cand=cand):
                res, _q = _spotify(RAVERS_SRC, 168, [(cand, sec)], RAVERS)
                self.assertIsNone(res)


# ----------------------------------------------------------------------
# KT-05: '&' gegen 'and'
# ----------------------------------------------------------------------

class TestVerbinder(unittest.TestCase):
    """KT-05: _same_title_words wertete 'jazz bass' gegen 'jazz and bass'
    schon als gleich, base_title_ratio gab aber die rohe Zahl 81,8 zurueck
    (SoundCloud-Schwelle 85), und Spotify _title_ok verglich die Woerter
    exakt. Absicht (verbindlich): beidseitig ohne
    Verbinder rechnen bzw. vergleichen, NICHT '&' einseitig zu 'and'
    umschreiben (das brach 'Night & Day' gegen 'Night Day')."""

    def test_ratio_ohne_verbinder(self):
        self.assertGreaterEqual(base_title_ratio("jazz bass", "jazz and bass"), 85)
        self.assertGreaterEqual(base_title_ratio("night day", "night and day"), 85)
        self.assertEqual(base_title_ratio("rock roll", "rock"), 0)

    def test_soundcloud_jazz_and_bass(self):
        """Echter Track: Radical Redemption - Jazz & Bass (135 s)."""
        self.assertIsNotNone(_sc("Jazz & Bass", "Radical Redemption - Jazz and Bass (Extended Mix)",
                                 ["Radical Redemption"]))

    def test_spotify_night_and_day(self):
        """Echter Track: Boris Brejcha - Night & Day (401 s)."""
        res, _q = _spotify("Night & Day", 401, [("Night and Day - Extended Mix", 500)], ["Boris Brejcha"])
        self.assertIsNotNone(res)

    def test_alle_schreibweisen_passen_zueinander(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        forms = ("Night & Day", "Night Day", "Night and Day")
        for a in forms:
            for b in forms:
                with self.subTest(a=a, b=b):
                    self.assertTrue(sps._title_ok(a, b + " (Extended Mix)"))
                    self.assertGreaterEqual(
                        base_title_ratio(clean_base_title(a), clean_base_title(b + " (Extended Mix)")), 85)
                    self.assertIsNotNone(_sc(a, "Boris Brejcha - " + b + " (Extended Mix)", ["Boris Brejcha"]))

    def test_gegenproben(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        for a, b in (("Rock & Roll", "Rock (Extended Mix)"),
                     ("Rock", "Rock & Roll (Extended Mix)"),
                     ("Wake Up And Rave", "Wake Up A Rave (Extended Mix)"),
                     ("Jazz & Bass", "Jazz and Bass and Soul (Extended Mix)")):
            with self.subTest(a=a, b=b):
                self.assertFalse(sps._title_ok(a, b))
                self.assertEqual(base_title_ratio(clean_base_title(a), clean_base_title(b)), 0)
                self.assertIsNone(_sc(a, "Boris Brejcha - " + b, ["Boris Brejcha"]))


class TestVerbinderNurZwischenWoertern(unittest.TestCase):
    """Nachtrag KT-05 (04.12.2026): Der Wortvergleich liess JEDEN
    einseitigen Verbinder weg, auch ein 'and' am Titelrand ('And Then' /
    'Then') und ein einzelnes 'n' ('Vitamin N' / 'Vitamin'). Bisher hielt
    nur die niedrige Zahl bzw. der exakte Spotify-Wortvergleich solche Paare
    auf; mit der Zahl ohne Verbinder nahmen alle vier Wege einen ANDEREN
    Titel desselben Artists an, Spotify tauschte direkt in der Playlist.
    Absicht: Ein Verbinder faellt nur weg, wo er zwei Titelwoerter
    verbindet ('Night and Day' = 'Night Day', 'Hip N Hop' = 'Hip Hop'); am
    Rand zaehlt er als Wort."""

    RAND = (
        ("And Then", "Then"),
        ("Then", "And Then"),
        ("Go And", "Go"),
        ("And Again", "Again"),
        ("Vitamin N", "Vitamin"),
        ("Plan N", "Plan"),
        ("Rock N", "Rock"),
        ("And The Beat Goes On", "The Beat Goes On"),
        ("The Beat Goes On", "And The Beat Goes On"),
    )
    ARTISTS = ["Mike Test"]

    def test_rand_verbinder_ist_ein_wort(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        for a, b in self.RAND:
            cand = b + " (Extended Mix)"
            with self.subTest(a=a, b=b):
                self.assertEqual(base_title_ratio(clean_base_title(a), clean_base_title(cand)), 0)
                self.assertFalse(sps._title_ok(a, cand))
                self.assertIsNone(_sc(a, "Mike Test - " + cand, self.ARTISTS))
                self.assertIsNone(_hardtunes("Mike Test", a, "Mike Test - " + cand))
                self.assertFalse(_bc_title_ok(a, cand))

    def test_spotify_tauscht_nicht(self):
        """Nachstellung: 'And Then' (180 s) gegen
        'Then - Extended Mix' (300 s), gleicher Artist — kein Fund."""
        for a, b in (("And Then", "Then"), ("Go And", "Go"), ("Vitamin N", "Vitamin"),
                     ("And The Beat Goes On", "The Beat Goes On")):
            with self.subTest(a=a):
                res, _q = _spotify(a, 180, [(b + " - Extended Mix", 300)], self.ARTISTS)
                self.assertIsNone(res)

    def test_verbinder_zwischen_woertern_passt_weiter(self):
        sps = SpotifySearch.__new__(SpotifySearch)
        for a, b in (("Hip N Hop", "Hip Hop"), ("Night and Day", "Night Day"),
                     ("Jazz & Bass", "Jazz and Bass"), ("Rock 'n' Roll", "Rock N Roll")):
            cand = b + " (Extended Mix)"
            with self.subTest(a=a, b=b):
                self.assertTrue(sps._title_ok(a, cand))
                self.assertGreaterEqual(base_title_ratio(clean_base_title(a), clean_base_title(cand)), 92)
                self.assertIsNotNone(_sc(a, "Mike Test - " + cand, self.ARTISTS))
                self.assertIsNotNone(_hardtunes("Mike Test", a, "Mike Test - " + cand))
                self.assertTrue(_bc_title_ok(a, cand))


# ----------------------------------------------------------------------
# KT-02 / HT-04 und KT-03: Remaster
# ----------------------------------------------------------------------

DIONE = ["Dione"]


class TestRemaster(unittest.TestCase):
    """KT-02/HT-04: ' - Edit Remaster' behielt 'edit' (das Segment endet
    nicht auf ein Mix-Wort), '(Edit Remaster)' nicht. KT-03: 'Remaster' und
    'Remastered' waren im Basistitel verschiedene Woerter, obwohl
    same_version beide als denselben Marker zaehlt. Absicht: ein Segment mit
    Remaster-Marker wird wie eine Klammer bereinigt, und in Qualifiern heisst
    'remastered'/'re mastered' einheitlich 'remaster'. Nie im Haupttitel."""

    def test_edit_remaster_segment_wie_klammer(self):
        for t in ("Door 2 Dreams", "Oldskool Mayhem"):
            with self.subTest(t=t):
                self.assertEqual(clean_base_title(t + " - Edit Remaster"),
                                 clean_base_title(t + " (Edit Remaster)"))
                self.assertEqual(clean_base_title(t + " - Edit Remaster"),
                                 clean_base_title(t + " - Remaster"))

    def test_edit_remaster_shops(self):
        src = "Door 2 Dreams - Edit Remaster"
        self.assertIsNotNone(_hardtunes("Dione", src, "Dione - Door 2 Dreams (Remaster)",
                                        length=300, spotify_len=237))
        self.assertIsNotNone(_sc(src, "Dione - Door 2 Dreams (Edit Remaster) (Extended Mix)", DIONE))
        self.assertTrue(_bc_title_ok(src, "Door 2 Dreams (Remaster)"))

    def test_remastered_gleich_remaster(self):
        for src, cand in (("Paranoia - Remaster", "Paranoia (Remastered)"),
                          ("N.S.E.W. - Remaster", "N.S.E.W. (Remastered)"),
                          ("Partystarter - Remaster", "Partystarter (Remastered Extended Mix)"),
                          ("Paranoia - Remaster", "Paranoia (Re-Mastered)")):
            with self.subTest(src=src, cand=cand):
                self.assertEqual(clean_base_title(src), clean_base_title(cand))
                res, _q = _spotify(src, 291, [(cand, 400)], DIONE)
                self.assertIsNotNone(res)
                self.assertIsNotNone(_sc(src, "Dione - " + cand, DIONE))
        self.assertIsNotNone(_hardtunes("Dione", "Paranoia - Remaster", "Dione - Paranoia (Remastered)",
                                        length=400, spotify_len=291))

    def test_gegenproben(self):
        """Ohne Remaster bleibt es eine andere Fassung; im Haupttitel wird
        nichts vereinheitlicht ('Remastered Soul', 'Edit Me')."""
        self.assertEqual(clean_base_title("Remastered Soul"), "remastered soul")
        self.assertEqual(clean_base_title("Edit Me - Remaster"), "edit me remaster")
        for src, cand in (("Paranoia - Remaster", "Paranoia (Extended Mix)"),
                          ("Paranoia", "Paranoia (Remastered)"),
                          ("Door 2 Dreams - Edit Remaster", "Door 2 Dreams (Extended Mix)")):
            with self.subTest(src=src, cand=cand):
                res, _q = _spotify(src, 237, [(cand, 400)], DIONE)
                self.assertIsNone(res)
                self.assertIsNone(_sc(src, "Dione - " + cand, DIONE))


# ----------------------------------------------------------------------
# Nachtrag: Re Rub
# ----------------------------------------------------------------------

class TestReRub(unittest.TestCase):
    """Nachtrag: same_version("Lookin' Good
    (Re Rub)", "Lookin' Good (Extended Re Rub)") war False, weil 'Re Rub'
    kein Fassungs-Zusatz war und '(Extended Re Rub)' damit den Namen 're
    rub' trug. Absicht: 'Re Rub' ist ein Fassungs-Zusatz wie 'Re-Edit'
    (gezaehlt, auf beiden Seiten gleich oft)."""

    SRC = "Lookin' Good (Re Rub)"

    def test_extended_re_rub_ist_dieselbe_fassung(self):
        for cand in ("Lookin' Good (Extended Re Rub)", "Lookin' Good (Re Rub Extended Mix)",
                     "Lookin' Good (Re-Rub Extended Mix)", "Lookin' Good - Re Rub (Extended Mix)"):
            with self.subTest(cand=cand):
                self.assertTrue(same_version(self.SRC, cand))
                res, _q = _spotify(self.SRC, 245, [(cand, 400)], ["Lisa Lashes"])
                self.assertIsNotNone(res)

    def test_gegenproben(self):
        for src, cand in ((self.SRC, "Lookin' Good (Extended Mix)"),
                          ("Lookin' Good", "Lookin' Good (Extended Re Rub)"),
                          (self.SRC, "Lookin' Good (Mike Extended Re Rub)"),
                          (self.SRC, "Lookin' Good (Re Rub) (Mike Remix)")):
            with self.subTest(src=src, cand=cand):
                self.assertFalse(same_version(src, cand))
                res, _q = _spotify(src, 245, [(cand, 400)], ["Lisa Lashes"])
                self.assertIsNone(res)


# ----------------------------------------------------------------------
# KT-06: bewusst nicht geaendert (Entscheidung kern3 C2)
# ----------------------------------------------------------------------

class TestJahresEditBleibt(unittest.TestCase):
    """KT-06/BC-03 (Jahres-Teil): Ein '<Jahr> Edit' bleibt
    eine eigene Fassung (kern3 C2); keine Lockerung.
    Waechter: Lisa Lashes 'Unbelievable 2026 - 2026 Edit' (351 s) nimmt den
    namenlosen Extended Mix weiterhin NICHT, die gleichnamige
    '(2026 Extended Mix)' weiterhin schon."""

    SRC = "Unbelievable 2026 - 2026 Edit"

    def test_unveraendert(self):
        self.assertFalse(same_version(self.SRC, "Unbelievable 2026 (Extended Mix)"))
        self.assertTrue(same_version(self.SRC, "Unbelievable 2026 (2026 Extended Mix)"))
        res, _q = _spotify(self.SRC, 351, [("Unbelievable 2026 - Extended Mix", 420)], ["Lisa Lashes"])
        self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
