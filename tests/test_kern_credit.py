"""Kern, 02.12.2026, Teil 2: die Credit-Regel schnitt alles hinter dem Credit ab.

utils.py clean_base_title (vorher ~1528/1535; falscher Fund in
allen Shops ausser Bandcamp): die Regeln fuer 'w/ X' und 'feat./ft./featuring
X' entfernten ab dem Credit ALLES bis zum Titelende. Ein Zusatz ohne
Fassungsmarker hinter dem Credit ('(Uptempo)', '(Kicks Only)', '- Reimagined',
'(Reboot)', '(2024)', '(Preview)', '(Raw)') verschwand mit, ohne Credit blieb
er im Basistitel und sperrte (Ratio 69,2 bzw. 0 gegen 'kick back') —
same_version erkennt ihn nicht, die andere Fassung galt als Upgrade. Dazu
wurde 'w/o' (without) als 'w/'-Credit gelesen ('Life w/o You' -> 'life').

Jetzt faellt nur der Credit selbst: eine eigene Klammer '(feat. X)' /
'[feat. X]' (Name mit hoechstens EINER eigenen Klammer), sonst 'feat. X' /
'w/ X' bis zur naechsten Klammer, ' - ' oder '|', auch mitten in einer Klammer.
Ein zweibuchstabiges Laenderkuerzel direkt hinter dem Namen ('feat. Miss K8
(UA)') gehoert zum Credit. Bleibt ein Credit stehen (tiefer geschachtelt,
Klammer offen), bleibt der Rest fail-closed im Basistitel.
"""
import unittest

from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import base_title_ratio, clean_base_title, same_version, split_artist_credit


def ratio(a, b):
    return base_title_ratio(clean_base_title(a), clean_base_title(b))


class _FakeSpotify:
    def __init__(self, items):
        self._items = items

    def search(self, q, type="track", limit=50):
        return {"tracks": {"items": self._items}}


def _spotify(src_title, cand_title, src_len=200, cand_len=300):
    item = {"id": "CAND", "name": cand_title, "duration_ms": cand_len * 1000,
            "artists": [{"name": "MBK"}],
            "external_urls": {"spotify": "https://open.spotify.com/track/CAND"}}
    s = SpotifySearch(_FakeSpotify([item]))
    s._log = lambda *a, **k: None
    return s.find_upgrade("MBK", src_title, src_len, exclude_id="SRC", all_artists=["MBK"])


def _beatport(src_title, track_name, mix, src_len=200, bp_len=300):
    from musicautomate.shops.beatport import BeatportSearch
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: [{"track_id": 5, "track_name": track_name, "mix_name": mix,
                             "length_ms": bp_len * 1000, "artists": [{"artist_name": "MBK"}]}]
    bp._search_releases = lambda q: []
    return bp.find_upgrade("MBK", src_title, src_len, all_artists=["MBK"])


class TestNurDerCreditFaellt(unittest.TestCase):
    def test_zusatz_hinter_dem_credit_bleibt(self):
        """utils.py clean_base_title ~1535: 'Kick Back (feat.
        Someone) (Uptempo)' ergab 'kick back' — der Zusatz verschwand."""
        for title, base in (("Kick Back (feat. Someone) (Uptempo)", "kick back uptempo"),
                            ("Kick Back w/ Someone (Kicks Only)", "kick back kicks only"),
                            ("Kick Back (feat. Someone) - Reimagined", "kick back reimagined"),
                            ("Kick Back (feat. X) (Reboot)", "kick back reboot"),
                            ("Kick Back (feat. X) (2024)", "kick back 2024"),
                            ("Kick Back (feat. X) (Preview)", "kick back preview"),
                            ("Kick Back (feat. X) (Raw)", "kick back raw"),
                            ("Kick Back (feat. X) (Official Defqon.1 Anthem)",
                             clean_base_title("Kick Back (Official Defqon.1 Anthem)")),
                            ("Kick Back ft. X | Uptempo", "kick back uptempo")):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), base)
                self.assertLess(ratio(title, "Kick Back"), 80)

    def test_w_o_ist_kein_credit(self):
        """utils.py clean_base_title ~1529: 'Life w/o You' ->
        'life' ('w/o' = without wurde als 'w/'-Credit gelesen)."""
        self.assertEqual(clean_base_title("Life w/o You"), "life without you")
        self.assertEqual(clean_base_title("Life W/O You (Extended Mix)"), "life without you")
        self.assertEqual(clean_base_title("Life w/out You"), "life without you")
        self.assertLess(ratio("Life w/o You", "Life"), 80)

    def test_credit_allein_faellt_weiter(self):
        """Gegenprobe: ohne Zusatz bleibt alles wie vorher."""
        for title in ("Kick Back (feat. X)", "Kick Back [feat. X]", "Kick Back feat. X", "Kick Back ft. X",
                      "Kick Back featuring X & Y (Extended Mix)", "Kick Back (ft. X) (Extended Mix)",
                      "Kick Back FT. X (Extended Mix)", "Kick Back (Feat X)", "Kick Back w/ X",
                      "Kick Back w/ X - Extended Mix", "Kick Back feat. X - Extended Mix",
                      "Kick Back (feat. X) (Free Download)", "Kick Back feat. X | Free Download",
                      "Kick Back [feat. X] (Extended Mix)", "Kick Back - feat. X (Extended Mix)",
                      "Kick Back (w/ X) (Extended Mix)"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), "kick back")
        self.assertEqual(clean_base_title("Kiss Me Again w/ Septum"), "kiss me again")

    def test_credit_mitten_in_der_klammer(self):
        """'(Original Mix feat. X)' -> '(Original Mix)': der Credit faellt,
        die Mix-Angabe bleibt."""
        self.assertEqual(clean_base_title("Kick Back (Original Mix feat. X)"), "kick back")
        # 'mix' am Ende faellt seit KT-01 (Audit 04.12.2026), der Name bleibt.
        self.assertEqual(clean_base_title("Kick Back (Uptempo Mix feat. X)"), "kick back uptempo")

    def test_name_mit_eigener_klammer(self):
        """Der Name im Credit darf EINE eigene Klammer tragen."""
        self.assertEqual(clean_base_title("Kick Back (feat. Miss K8 (UA)) (Extended Mix)"), "kick back")
        self.assertEqual(clean_base_title("Kick Back [feat. Miss K8 [UA]] (Uptempo)"), "kick back uptempo")
        # Geschlossene Credit-Klammer mit zwei Namens-Klammern: alles darin ist Credit.
        self.assertEqual(clean_base_title("Kick Back (feat. X (UA) & Y (NL)) (Uptempo)"), "kick back uptempo")

    def test_laenderkuerzel_ohne_klammer(self):
        """'feat. Miss K8 (UA)': das Laenderkuerzel gehoert zum Credit (kein
        Verlust); '(RAW)'/'(VIP)'/'(DUB)' und Kleinschreibung sind keine
        Laenderkuerzel und bleiben."""
        for title in ("Kick Back feat. Miss K8 (UA) (Extended Mix)", "Kick Back feat. X (UK) [Extended Mix]",
                      "Kick Back feat. X (NL)", "Kick Back w/ X (DE) - Extended Mix"):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), "kick back")
        for title, base in (("Kick Back feat. X (RAW)", "kick back raw"),
                            ("Kick Back feat. X (DUB)", "kick back dub"),
                            ("Kick Back feat. X (ua)", "kick back ua"),
                            ("Kick Back feat. X (GER)", "kick back ger")):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), base)


class TestRestCreditFailClosed(unittest.TestCase):
    def test_rest_bleibt_im_basistitel(self):
        """Entscheidung: bleibt nach dem Abtrennen ein Credit stehen (tiefer
        geschachtelt, Klammer offen), faellt NICHTS still weg — der Rest
        bleibt im Basistitel, der Titel passt nicht (fail-closed)."""
        for title in ("Kick Back (feat. X", "Kick Back (feat. A (B (C))) (Extended Mix)",
                      "Kick Back [feat. X (Uptempo)"):
            with self.subTest(title=title):
                self.assertIn("feat", clean_base_title(title))
                self.assertLess(ratio(title, "Kick Back"), 80)


class TestKeinFalscherFundMehr(unittest.TestCase):
    def test_spotify_beide_richtungen(self):
        """Ende-zu-Ende ueber die Spotify-Suche, in beide Richtungen."""
        for src, cand in (("Kick Back (feat. X)", "Kick Back (feat. X) (Uptempo) (Extended Mix)"),
                          ("Kick Back", "Kick Back (feat. X) (Kicks Only)"),
                          ("Kick Back (feat. X) (Uptempo)", "Kick Back (Extended Mix)"),
                          ("Kick Back (feat. X) - Reimagined", "Kick Back (feat. X) (Extended Mix)")):
            with self.subTest(src=src, cand=cand):
                self.assertIsNone(_spotify(src, cand))

    def test_spotify_credit_passt_weiter(self):
        for src, cand in (("Kick Back (feat. X)", "Kick Back (feat. X) (Extended Mix)"),
                          ("Kick Back", "Kick Back feat. X - Extended Mix"),
                          ("Kick Back (feat. X) (Uptempo)", "Kick Back (Uptempo) (Extended Mix)")):
            with self.subTest(src=src, cand=cand):
                self.assertIsNotNone(_spotify(src, cand))

    def test_beatport_trackname_mit_credit(self):
        """beatport.py _filter_by_title: Basistitel aus dem Track-Namen."""
        self.assertIsNone(_beatport("Kick Back", "Kick Back (feat. X) (Uptempo)", "Extended Mix"))
        self.assertIsNotNone(_beatport("Kick Back", "Kick Back (feat. X)", "Extended Mix"))


class TestArtistSplitterUnveraendert(unittest.TestCase):
    def test_split_artist_credit(self):
        self.assertEqual(split_artist_credit("A feat. B"), ["A", "B"])
        self.assertEqual(split_artist_credit("A (feat. B)"), ["A", "B"])
        self.assertEqual(split_artist_credit("A w/ B"), ["A", "B"])


# --- Gegenlese 02.12.2026 ---------------------------------------------------

def _bp_mix(src_title, mix, track_name="Kick Back", src_len=200, bp_len=300):
    """find_upgrade mit genau einem Beatport-Mix; Ergebnis: Fund ja/nein."""
    return _beatport(src_title, track_name, mix, src_len, bp_len) is not None


class TestBeatportKlammerZusatzImMix(unittest.TestCase):
    """beatport.py _mix_ok ~800-811: ein Zusatz in Klammern im
    Beatport-Mix-Namen ('Extended Mix (Uptempo)', 'Original Mix (Kicks Only)',
    'Main Mix (Reboot)') wurde als Fund angenommen. Ursache: _bp_full_title
    macht daraus 'Kick Back - Extended Mix (Uptempo)', same_version liest die
    verschachtelte Klammer nicht, und den Basistitel aus dem Mix-Namen
    vergleicht Beatport nicht. Mit album/video/official in
    _MIX_GENERIC_TOKENS war die Luecke auch fuer Video-/Album-/Official-
    Quellen erreichbar (in seekfix1 sperrte dort noch sp_variant)."""

    QUELLEN = ("Kick Back", "Kick Back - Radio Edit", "Kick Back - Video Edit", "Kick Back - Album Version",
               "Kick Back (Official Video Edit)", "Kick Back - Official Version", "Kick Back (Main Mix) - Radio Edit")

    def test_zusatz_in_klammer_ist_kein_fund(self):
        for src in self.QUELLEN:
            for mix in ("Extended Mix (Uptempo)", "Original Mix (Kicks Only)", "Main Mix (Reboot)",
                        "Extended Mix (2024)", "Extended Mix (Preview)", "Extended Mix (Raw)",
                        "Main Mix (Uptempo)", "Extended Mix [Uptempo]"):
                with self.subTest(src=src, mix=mix):
                    self.assertFalse(_bp_mix(src, mix))

    def test_extended_mix_bleibt_fund(self):
        for src in self.QUELLEN:
            with self.subTest(src=src):
                self.assertTrue(_bp_mix(src, "Extended Mix"))
        # Klammer ohne eigenen Zusatz (nur Mix-Woerter) stoert nicht.
        self.assertTrue(_bp_mix("Kick Back", "Extended Mix (Extended Version)"))


class TestCreditGrenzeFailClosed(unittest.TestCase):
    """utils.py _CREDIT_RE: hinter einem Credit ohne Klammer
    verschwand ein Zusatz, der mit '/', ':', '{..}', '<<..>>' oder einem
    Gedankenstrich ohne Leerzeichen abgetrennt war ('Kick Back feat. X /
    Uptempo' -> 'kick back'); in der Credit-Klammer galt jede innere Klammer
    als Namens-Klammer ('(feat. X (Uptempo))'). Ursache: der Name durfte
    diese Zeichen enthalten bzw. die innere Klammer war nicht auf die
    Laenderkuerzel beschraenkt. Jetzt bleibt der Credit dort fail-closed
    stehen, der Titel passt nicht."""

    def test_zusatz_verschwindet_nicht(self):
        for title in ("Kick Back feat. X / Uptempo", "Kick Back feat. X: Uptempo Edit",
                      "Kick Back feat. X {Uptempo}", "Kick Back feat. X \u00abUptempo\u00bb",
                      "Kick Back feat. X\u2014Uptempo", "Kick Back feat. X\u2013Uptempo",
                      "Kick Back (feat. X (Uptempo))", "Kick Back (feat. X (Reimagined)) (Extended Mix)",
                      "Kick Back [feat. X [Uptempo]]", "Kick Back (feat. X / Uptempo)"):
            with self.subTest(title=title):
                self.assertNotEqual(clean_base_title(title), "kick back")
                self.assertLess(ratio(title, "Kick Back"), 80)

    def test_laenderkuerzel_in_der_credit_klammer_bleibt_credit(self):
        self.assertEqual(clean_base_title("Kick Back (feat. Miss K8 (UA)) (Extended Mix)"), "kick back")
        self.assertEqual(clean_base_title("Kick Back [feat. Miss K8 [UA]] (Uptempo)"), "kick back uptempo")
        self.assertEqual(clean_base_title("Kick Back feat. X - Extended Mix"), "kick back")


class TestCreditAmTitelanfang(unittest.TestCase):
    """utils.py _CREDIT_RE, 3. Zweig verlangte Leerraum vor dem Credit-Wort
    (Regression gegen seekfix1): ein Segment nur aus einem
    Credit ('feat. Enfor') blieb stehen; SoundCloud nahm es nicht mehr als
    Artist-/Credit-Segment, 'Halloween - feat. Enfor - Benefice' verlor den
    Fund (soundcloud.py _only_artists)."""

    def test_reines_credit_segment_wird_leer(self):
        for seg in ("feat. Enfor", "ft. Enfor", "featuring Enfor", "w/ Enfor"):
            with self.subTest(seg=seg):
                self.assertEqual(clean_base_title(seg), "")

    def test_soundcloud_credit_segment(self):
        from musicautomate.shops.soundcloud import SoundCloudSearch
        sc = SoundCloudSearch.__new__(SoundCloudSearch)
        for rest in ("feat. Enfor", "ft. Enfor | Benefice", "Benefice - feat. Enfor"):
            with self.subTest(rest=rest):
                self.assertTrue(sc._only_artists(rest, "Benefice", ["Benefice", "Enfor"]))


class TestStilwortIstEigeneFassung(unittest.TestCase):
    """utils.py same_version/_edit_name: ein Stil-Name allein
    in einem Qualifier ('(Uptempo)', ' - Hardstyle') auf nur einer Seite
    sperrte nur ueber die Ratio — bei zwei Titelwoertern (69,2), ab drei
    Woertern nicht mehr ('Kick Back Tonight (Uptempo)' 81,0). Ursache:
    _version_tail_cuts schneidet das Stil-Wort am Ende ab, und same_version
    kannte es nicht. Jetzt zaehlt es wie ein Fassungs-Name ('Uptempo Edit')."""

    def test_stilwort_nur_auf_einer_seite(self):
        for src, cand in (("Kick Back Tonight (Uptempo)", "Kick Back Tonight (Extended Mix)"),
                          ("Kick Back Tonight (feat. Someone) (Uptempo)", "Kick Back Tonight (Extended Mix)"),
                          ("Never Gonna Kick Back (feat. Someone) (Uptempo)", "Never Gonna Kick Back (Extended Mix)"),
                          ("Never Gonna Kick Back Tonight Again (Uptempo)",
                           "Never Gonna Kick Back Tonight Again (Extended Mix)"),
                          ("Kick Back (with X) (Uptempo)", "Kick Back (with X) (Main Mix)"),
                          ("Kick Back Tonight", "Kick Back Tonight (Uptempo)"),
                          ("Kick Back Tonight", "Kick Back Tonight - Hardstyle")):
            with self.subTest(src=src, cand=cand):
                self.assertFalse(same_version(src, cand))
                self.assertIsNone(_spotify(src, cand))

    def test_gleicher_stil_passt(self):
        for src, cand in (("Kick Back Tonight (Uptempo)", "Kick Back Tonight (Uptempo Extended Mix)"),
                          ("Kick Back Tonight - Hardstyle Edit", "Kick Back Tonight (Hardstyle Extended Mix)")):
            with self.subTest(src=src, cand=cand):
                self.assertTrue(same_version(src, cand))

    def test_beatport_fremde_variante_bleibt(self):
        """Waechter (Audit 30.11.2026): nackter Titel, Beatport
        fuehrt nur 'Hardstyle Edit' -> weiter ein Fund."""
        self.assertTrue(_bp_mix("Kick Back", "Hardstyle Edit"))


class TestBandcampEineQuelle(unittest.TestCase):
    """Waechter fuer die Zusammenfuehrung mit bandcamp1:
    bandcamp.py hat dort eine eigene, abweichende Credit-Regel (_CREDIT_RE,
    _strip_credit). Fuehrt bandcamp.py eine eigene _strip_credit, muss sie
    sich wie utils.strip_credit verhalten — sonst laufen die Regeln
    auseinander ('feat. X | Free Download', '(UA)', 'w/out')."""

    def test_bandcamp_gleich_utils(self):
        from musicautomate.shops import bandcamp
        from musicautomate.shops.utils import strip_credit
        own = getattr(bandcamp, "_strip_credit", None)
        if own is None:
            self.skipTest("bandcamp.py fuehrt keine eigene Credit-Regel")
        for title in ("Kick Back feat. X | Free Download", "Kick Back feat. Miss K8 (UA) (Extended Mix)",
                      "Life w/out You", "Kick Back feat. X \u2013 Extended Mix", "Kick Back (feat. X) (Uptempo)",
                      "Kick Back feat. X / Uptempo", "feat. Enfor"):
            with self.subTest(title=title):
                self.assertEqual(own(title), strip_credit(title))


if __name__ == "__main__":
    unittest.main()
