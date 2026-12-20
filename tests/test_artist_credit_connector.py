"""Artist-Credits mit einem Quell-Artist, der selbst einen Verbinder traegt.

Anlass (Lauf-Log 30.11.2026, Track ['sin:port', 'Gizmo & Mac'] -
"Recalibrate - Original Mix"):

    SC Title: Recalibrate (Original Mix)
    SC Artist: sin:port, Gizmo & Mac
    SC Title score: 100.0
    SoundCloud: Artist passt nicht                      <- der richtige Track

    SC Title: sin:port, Gizmo & Mac - Recalibrate (Original Mix)
    SC title stripped: sin:port, Gizmo & Mac - Recalibrate (Original Mix)
    SC Title score: 53.65853658536586
    SoundCloud: Titel passt nicht                       <- derselbe Track

Ursache: shops/utils.py split_artist_credit zerlegt den
Credit an "," UND " & " in ['sin:port', 'Gizmo', 'Mac']. Spotify fuehrt das
Duo aber als EINEN Artist "Gizmo & Mac" — fuer "Gizmo" und "Mac" allein gibt
es keinen Quell-Artist, also galt der Credit als fremde Collab
(soundcloud._is_collab_credit, hypeddit._is_collab_credit,
utils.artist_credit_matches fuer Bandcamp/Blackreaper/Hardtunes). Dazu
pruefte SoundCloud das Artist-Feld der Seite nie als Collab-Credit
(soundcloud.py _artist_matches: nur als EINEN Namen).

Fix: utils.split_artist_credit_for(credit, src_artists) fuegt
aufeinanderfolgende Teile, die EXAKT die Teile eines mehrteiligen
Quell-Artists sind, wieder zu diesem einen Artist zusammen; SoundCloud
akzeptiert das Artist-Feld als Collab-Credit nur, wenn jeder Teil EXAKT ein
Quell-Artist ist (kein Fuzzy — 'Dimitri V & Enfor' bleibt fremd).

Praezision vor Recall: jede Gegenprobe unten muss abgelehnt bleiben.
"""

import unittest
from unittest import mock

from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops import soundcloud as sc_mod
from musicautomate.shops import utils
from musicautomate.shops.soundcloud import SoundCloudSearch

SRC = ["sin:port", "Gizmo & Mac"]
SC_URL = "https://soundcloud.com/sinport-music/recalibrate-original-mix"
TITLE = "Recalibrate - Original Mix"


def _find(sc_title, sc_artist, all_artists=SRC, artist="sin:port", title=TITLE):
    sc = SoundCloudSearch()
    with mock.patch.object(sc, "_search", return_value=[SC_URL]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, sc_artist)), \
         mock.patch.object(sc, "_check_download", return_value=SC_URL) as check:
        url = sc.find_download(artist, title, all_artists=all_artists)
    return url, check.called


class TestSplitFuerQuellArtists(unittest.TestCase):
    def test_duo_mit_verbinder_bleibt_ein_teil(self):
        self.assertEqual(
            utils.split_artist_credit_for("sin:port, Gizmo & Mac", SRC),
            ["sin:port", "Gizmo & Mac"],
        )

    def test_reihenfolge_im_credit_ist_egal(self):
        self.assertEqual(
            utils.split_artist_credit_for("Gizmo & Mac, sin:port", SRC),
            ["Gizmo & Mac", "sin:port"],
        )

    def test_anderer_verbinder_im_credit_zaehlt_als_dasselbe_duo(self):
        # Dieselben zwei Namen in derselben Reihenfolge: dasselbe Duo.
        self.assertEqual(
            utils.split_artist_credit_for("sin:port x Gizmo, Mac", SRC),
            ["sin:port", "Gizmo & Mac"],
        )

    def test_ohne_mehrteiligen_quell_artist_wie_split_artist_credit(self):
        for credit in ("Benefice & Enfor", "A, B and C", "Solo", "", None):
            with self.subTest(credit=credit):
                self.assertEqual(
                    utils.split_artist_credit_for(credit, ["Benefice", "Enfor"]),
                    utils.split_artist_credit(credit),
                )

    def test_nur_exakte_teile_werden_zusammengefuegt(self):
        # 'Max' ist nicht 'Mac', umgekehrte Reihenfolge ist nicht das Duo,
        # ein einzelner Teil des Duos bleibt allein.
        self.assertEqual(utils.split_artist_credit_for("sin:port, Gizmo & Max", SRC),
                         ["sin:port", "Gizmo", "Max"])
        self.assertEqual(utils.split_artist_credit_for("sin:port, Mac & Gizmo", SRC),
                         ["sin:port", "Mac", "Gizmo"])
        self.assertEqual(utils.split_artist_credit_for("sin:port & Gizmo", SRC),
                         ["sin:port", "Gizmo"])

    def test_ohne_quell_artists_wie_bisher(self):
        self.assertEqual(utils.split_artist_credit_for("A & B", None), ["A", "B"])
        self.assertEqual(utils.split_artist_credit_for("A & B", []), ["A", "B"])

    def test_split_artist_credit_selbst_bleibt_unveraendert(self):
        self.assertEqual(utils.split_artist_credit("sin:port, Gizmo & Mac"), ["sin:port", "Gizmo", "Mac"])


class TestArtistCreditMatches(unittest.TestCase):
    """utils.artist_credit_matches (Bandcamp, Blackreaper, Hardtunes)."""

    def test_credit_mit_duo_passt(self):
        self.assertTrue(utils.artist_credit_matches("sin:port, Gizmo & Mac", SRC))
        self.assertTrue(utils.artist_credit_matches("sin:port & Gizmo & Mac", SRC))
        self.assertTrue(utils.artist_credit_matches("Gizmo & Mac, sin:port", SRC))

    def test_duo_als_erst_artist(self):
        self.assertTrue(utils.artist_credit_matches("Gizmo & Mac, sin:port", ["Gizmo & Mac", "sin:port"]))
        self.assertTrue(utils.artist_credit_matches("Gizmo & Mac", ["Gizmo & Mac", "sin:port"]))

    def test_fremde_teile_bleiben_fremd(self):
        for credit in ("sin:port & Gizmo", "sin:port, Mac", "sin:port, Gizmo & Max",
                       "sin:port, Gizmo & Mac & Angerfist", "Gizmo & Mac, Somebody",
                       "Gizmo & Mac"):
            with self.subTest(credit=credit):
                self.assertFalse(utils.artist_credit_matches(credit, SRC))

    def test_bisherige_faelle_unveraendert(self):
        self.assertTrue(utils.artist_credit_matches("Lil Texas & Gezellige Uptempo", ["Lil Texas", "Gezellige Uptempo"]))
        self.assertTrue(utils.artist_credit_matches("Florence and the Machine", ["Florence and the Machine"]))
        self.assertFalse(utils.artist_credit_matches("Benefice & Somebody Else", ["Benefice", "Enfor"]))
        self.assertFalse(utils.artist_credit_matches("Mbk Heem", ["MBK"]))


class TestSoundCloudTitelPraefix(unittest.TestCase):
    """Symptom B: der Credit vor dem Titel wird gestrichen."""

    def test_credit_mit_duo_wird_gestrichen(self):
        sc = SoundCloudSearch()
        self.assertEqual(
            sc._strip_artist_from_title("sin:port, Gizmo & Mac - Recalibrate (Original Mix)", "sin:port", SRC),
            "Recalibrate (Original Mix)",
        )

    def test_label_upload_mit_credit_im_titel_ist_ein_treffer(self):
        url, checked = _find("sin:port, Gizmo & Mac - Recalibrate (Original Mix)", "sixteenofive")
        self.assertEqual(url, SC_URL)
        self.assertTrue(checked)

    def test_fremder_credit_bleibt_im_titel(self):
        sc = SoundCloudSearch()
        for title in ("sin:port, Gizmo & Max - Recalibrate (Original Mix)",
                      "sin:port & Mac - Recalibrate (Original Mix)",
                      "sin:port, Gizmo & Mac & Fremd - Recalibrate (Original Mix)",
                      "Gizmo & Mac - Recalibrate (Original Mix)"):
            with self.subTest(title=title):
                self.assertEqual(sc._strip_artist_from_title(title, "sin:port", SRC), title)
                url, checked = _find(title, "sixteenofive")
                self.assertIsNone(url)
                self.assertFalse(checked)


class TestSoundCloudArtistFeld(unittest.TestCase):
    """Symptom A: das Artist-Feld der Seite als Collab-Credit."""

    def test_artist_feld_mit_ganzem_credit_ist_ein_treffer(self):
        url, checked = _find("Recalibrate (Original Mix)", "sin:port, Gizmo & Mac")
        self.assertEqual(url, SC_URL)
        self.assertTrue(checked)

    def test_artist_feld_einfacher_collab(self):
        url, _ = _find("Halloween", "Benefice & Enfor", all_artists=["Benefice", "Enfor"],
                       artist="Benefice", title="Halloween")
        self.assertEqual(url, SC_URL)

    def test_artist_matches_helfer(self):
        sc = SoundCloudSearch()
        self.assertTrue(sc._artist_matches("sin:port, Gizmo & Mac", "sin:port", SRC))
        self.assertFalse(sc._artist_matches("sin:port, Gizmo & Mac", "sin:port"), "ohne all_artists wie bisher")

    def test_fremde_credits_im_artist_feld_bleiben_fremd(self):
        for sc_artist in ("sin:port & Gizmo", "sin:port, Mac", "sin:port, Gizmo & Max",
                          "sin:port, Gizmo & Mac, Angerfist", "Gizmo & Mac, Somebody", "RandomGuy"):
            with self.subTest(sc_artist=sc_artist):
                url, checked = _find("Recalibrate (Original Mix)", sc_artist)
                self.assertIsNone(url)
                self.assertFalse(checked)

    def test_kein_fuzzy_je_teil_im_artist_feld(self):
        """'Dimitri V' und 'Rebellion' sind fremde Acts
        (tests/test_soundcloud_collab.py TestKeinAufweichenFuerSoloUndKurznamen):
        als TEIL eines Artist-Feld-Credits duerfen sie nicht ueber die
        Fuzzy-Schwelle von artist_names_match durchrutschen."""
        url, checked = _find("Halloween", "Dimitri V & Enfor", all_artists=["Dimitri K", "Enfor"],
                             artist="Dimitri K", title="Halloween")
        self.assertIsNone(url)
        self.assertFalse(checked)
        url, checked = _find("Unleashed", "Rebellion & Rebelion", all_artists=["Rebelion"],
                             artist="Rebelion", title="Unleashed")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_credit_ohne_erst_artist_im_artist_feld(self):
        # Zwei Co-Artists ohne den Erst-Artist: kein Beleg (wie im Titel-Pfad).
        url, checked = _find("Track", "Bravo, Charlie", all_artists=["Alpha", "Bravo", "Charlie"],
                             artist="Alpha", title="Track")
        self.assertIsNone(url)
        self.assertFalse(checked)


class TestVorschauUploads(unittest.TestCase):
    """Der PREVIEW-Upload aus dem Log ist ein Schnipsel, kein Download."""

    def test_preview_wird_als_verbotene_version_verworfen(self):
        lines = []
        sc = SoundCloudSearch(log=lines.append)
        with mock.patch.object(sc, "_search", return_value=[SC_URL]), \
             mock.patch.object(sc, "_parse_page", return_value=(
                 "sin:port, Gizmo & Mac - Recalibrate (Original Mix) PREVIEW", "sixteenofive")), \
             mock.patch.object(sc, "_check_download", return_value=SC_URL) as check:
            url = sc.find_download("sin:port", TITLE, all_artists=SRC)
        self.assertIsNone(url)
        self.assertFalse(check.called)
        self.assertIn("BAD WORD: preview", lines)

    def test_preview_bei_langem_titel(self):
        """Vor dem Fix kam ein Preview bei langem Titel schon am Score vorbei
        (Schwelle 85) bis zur Download-Pruefung."""
        url, checked = _find("A Very Long Track Title Indeed (Original Mix) PREVIEW", "sin:port",
                             title="A Very Long Track Title Indeed - Original Mix")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_snippet_wird_verworfen(self):
        url, checked = _find("Recalibrate (Original Mix) [Snippet]", "sin:port")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_woerter_die_preview_nur_enthalten_bleiben(self):
        self.assertIsNone(sc_mod._BAD_SC_RE.search(utils.normalize("Previewer (Original Mix)")))


class TestHypedditCollab(unittest.TestCase):
    def test_credit_mit_duo(self):
        self.assertTrue(hyp_mod._is_collab_credit("sin:port, Gizmo & Mac", SRC))
        self.assertTrue(hyp_mod._is_collab_credit("sin:port & Gizmo & Mac", SRC))

    def test_fremde_teile_bleiben_fremd(self):
        for credit in ("sin:port & Gizmo", "sin:port, Gizmo & Max", "Gizmo & Mac", "sin:port, Gizmo & Mac & JD"):
            with self.subTest(credit=credit):
                self.assertFalse(hyp_mod._is_collab_credit(credit, SRC))


# ---------------------------------------------------------------------------
# Review 30.11.2026
# ---------------------------------------------------------------------------

class TestErstArtistNichtNormalisierbar(unittest.TestCase):
    """soundcloud.py _is_exact_collab_credit (Stand vor dem
    Fix: erst normalisiert, dann leere Namen gefiltert): ein Erst-Artist in
    nicht-lateinischer Schrift oder nur aus Sonderzeichen wird zu "" — er
    fiel still weg, der ZWEITE Artist galt als Erst-Artist, und ein
    Artist-Feld ohne den Erst-Artist ging durch."""

    def test_credit_ohne_den_erst_artist_bleibt_fremd(self):
        for first in ("東京", "Дельфин", "***"):
            with self.subTest(first=first):
                self.assertFalse(sc_mod._is_exact_collab_credit("Enfor & Benefice", [first, "Enfor", "Benefice"]))
                url, checked = _find("Track", "Enfor & Benefice", all_artists=[first, "Enfor", "Benefice"],
                                     artist=first, title="Track")
                self.assertIsNone(url)
                self.assertFalse(checked)

    def test_leere_eintraege_hinter_dem_erst_artist_stoeren_nicht(self):
        self.assertTrue(sc_mod._is_exact_collab_credit("Benefice & Enfor", ["Benefice", "", None, "Enfor"]))


class TestPreviewImSpotifyTitel(unittest.TestCase):
    """"preview"/"snippet" als Ausschluss-Wort machten
    einen Spotify-Track, der selbst so heisst ("Sneak Preview"), auf
    SoundCloud unauffindbar — ohne Fehler, also dauerhaft in der Skip-Liste.
    Steht das Wort auch im Spotify-Titel, ist es kein Hinweis auf einen
    Schnipsel."""

    def test_wort_im_spotify_titel_ist_kein_ausschluss(self):
        url, checked = _find("Sneak Preview (Original Mix)", "sin:port", title="Sneak Preview - Original Mix")
        self.assertEqual(url, SC_URL)
        self.assertTrue(checked)
        url, _ = _find("Snippet", "sin:port", title="Snippet")
        self.assertEqual(url, SC_URL)

    def test_im_gestrippten_titel_ebenfalls_erlaubt(self):
        url, _ = _find("sin:port, Gizmo & Mac - Sneak Preview (Original Mix)", "sixteenofive",
                       title="Sneak Preview - Original Mix")
        self.assertEqual(url, SC_URL)

    def test_andere_ausschluss_woerter_gelten_weiter(self):
        # "radio show" steht nicht im Spotify-Titel: weiter ein Ausschluss.
        url, checked = _find("Sneak Preview (Original Mix) [Radio Show]", "sin:port",
                             title="Sneak Preview - Original Mix")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_bisherige_woerter_unveraendert_streng(self):
        """Umgestellt (Audit 30.11.2026, soundcloud.py:184): die
        Zaehlregel gilt jetzt fuer ALLE Woerter — "Live It Up"
        traegt "live" selbst und ist ein Fund; ein zusaetzliches "live" im
        Upload bleibt ein Ausschluss."""
        url, checked = _find("Live It Up", "sin:port", title="Live It Up")
        self.assertEqual(url, SC_URL)
        self.assertTrue(checked)
        url, checked = _find("Live It Up (Live)", "sin:port", title="Live It Up")
        self.assertIsNone(url)
        self.assertFalse(checked)


class TestBeideZerlegungen(unittest.TestCase):
    """Sind das Duo UND seine Mitglieder einzeln
    Quell-Artists, fasste das Zusammenfuegen 'Gizmo, Mac' immer zum Duo — ein
    Credit, der vorher (Teil fuer Teil) passte, fiel danach durch. Geprueft
    wird jetzt gegen beide Zerlegungen; die schlichte ist genau die von vor
    dem 30.11.2026, lockert also nichts."""

    SRC = ["Mac", "Gizmo", "Gizmo & Mac"]

    def test_vorher_passende_credits_passen_weiter(self):
        self.assertTrue(utils.artist_credit_matches("Gizmo, Mac & Gizmo", self.SRC))
        self.assertTrue(utils.artist_credit_matches("Gizmo & Mac", self.SRC))
        self.assertTrue(sc_mod._is_collab_credit("Gizmo & Mac", self.SRC))
        self.assertTrue(hyp_mod._is_collab_credit("Gizmo & Mac", self.SRC))
        self.assertTrue(sc_mod._is_exact_collab_credit("Gizmo & Mac", self.SRC))

    def test_varianten(self):
        self.assertEqual(utils.artist_credit_variants("sin:port, Gizmo & Mac", SRC),
                         [["sin:port", "Gizmo & Mac"], ["sin:port", "Gizmo", "Mac"]])
        self.assertEqual(utils.artist_credit_variants("Benefice & Enfor", ["Benefice", "Enfor"]),
                         [["Benefice", "Enfor"]])
        self.assertEqual(utils.artist_credit_variants("", SRC), [[]])

    def test_fremde_bleiben_fremd(self):
        for credit in ("Gizmo & Max", "Mac & Fremd", "Fremd, Gizmo & Mac"):
            with self.subTest(credit=credit):
                self.assertFalse(utils.artist_credit_matches(credit, self.SRC))
                self.assertFalse(sc_mod._is_exact_collab_credit(credit, self.SRC))


if __name__ == "__main__":
    unittest.main()
