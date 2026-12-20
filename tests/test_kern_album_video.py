"""Kern, 02.12.2026: 'Album Version' / 'Video Edit' bleiben im Basistitel haengen.

same_version haelt 'Album Version', 'Video Edit', 'Main Mix', 'Official
Version', 'Stereo Mix' fuer eine namenlose Mix-Angabe (_EDIT_NAME_NOISE),
clean_base_title liess das Wort aber stehen ('kick back album' gegen 'kick
back', base_title_ratio 0 bzw. 64,3 < 80). Folge: fuer so einen Spotify-Track
fand KEIN Shop je die laengere Fassung (utils.py clean_base_title;
Verlust in allen Shops, kein falscher Fund).

Behoben mit einer gemeinsamen Wortliste (_NAMELESS_SPEC_WORDS), die
clean_base_title und same_version teilen. Gestrichen wird nur in einem
Qualifier, der auf Mix/Edit/Version endet und sonst nur aus solchen Woertern,
Mix-Woertern und Zahlen besteht. Damit dadurch kein neuer falscher Fund
entsteht, gilt in same_version: eine solche Angabe NUR auf der Kandidaten-
Seite ('Fire' -> 'Fire (Album Version)') ist keine Fassung desselben Titels,
ausser der Kandidat ist eine lange Mix-Art (Extended/Club ...).
"""
import unittest

from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import base_title_ratio, clean_base_title, same_version

CAND = "Kick Back (Extended Mix)"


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


class TestNamenloseMixAngabeFaelltAusDemBasistitel(unittest.TestCase):
    def test_namenlose_angabe_wird_gestrichen(self):
        """utils.py clean_base_title: 'Kick Back - Album
        Version' ergab 'kick back album' und Ratio 0 gegen den Extended Mix."""
        for src in ("Kick Back - Album Version", "Kick Back - Album Edit", "Kick Back - Album Mix",
                    "Kick Back (Album Version)", "Kick Back - Video Edit", "Kick Back - Video Version",
                    "Kick Back - Video Mix", "Kick Back (Video Edit)", "Kick Back - Main Mix",
                    "Kick Back (Main Version)", "Kick Back - Official Version", "Kick Back (Official Edit)",
                    "Kick Back - Stereo Mix", "Kick Back (Official Video Edit)",
                    "Kick Back (Extended Album Version)", "Kick Back | Album Version"):
            with self.subTest(src=src):
                self.assertEqual(clean_base_title(src), "kick back")
                self.assertEqual(ratio(src, CAND), 100)
                self.assertTrue(same_version(src, CAND))

    def test_zahl_bleibt_stehen(self):
        """Jahreszahl in der Angabe bleibt Token (numeric_tokens_match)."""
        self.assertEqual(clean_base_title("Kick Back (2012 Album Version)"), "kick back 2012")

    def test_spotify_ende_zu_ende(self):
        """Spotify-Suche findet zum 'Video Edit' den Extended Mix."""
        for src in ("Kick Back - Video Edit", "Kick Back - Album Version", "Kick Back - Main Mix"):
            with self.subTest(src=src):
                self.assertIsNotNone(_spotify(src, "Kick Back - Extended Mix"))


class TestHaupttitelUndEinzelwortBleiben(unittest.TestCase):
    def test_haupttitel_unveraendert(self):
        """Nie im Haupttitel: 'Video Games', 'Album Of The Year', 'Main Stage'."""
        for title, base in (("Video Games", "video games"), ("Album Of The Year", "album of the year"),
                            ("Main Stage", "main stage"), ("Video Games - Video Edit", "video games"),
                            ("Main Stage (Extended Mix)", "main stage"), ("Official", "official")):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), base)

    def test_einzelwort_ohne_mix_wort_bleibt(self):
        """Ohne Mix/Edit/Version bleibt das Wort ('Fire (Video)', 'Fire -
        Album'): ein Album-/Video-Name ist dort nicht auszuschliessen."""
        for title, base in (("Fire (Video)", "fire video"), ("Fire - Album", "fire album"),
                            ("Fire (Main)", "fire main"), ("Fire (Official)", "fire official"),
                            ("Fire (Official Music Video)", "fire official music video")):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), base)

    def test_benannte_fassungen_bleiben(self):
        # Das abschliessende 'mix' faellt seit dem Audit vom 04.12.2026 wie
        # 'edit'/'version' (KT-01), 'remastered' heisst in Qualifiern
        # 'remaster' (KT-03); der Fassungs-Name bleibt.
        for title, base in (("Fire - Vocal Mix", "fire vocal"), ("Fire - Dub Mix", "fire dub"),
                            ("Fire (Kick Edit)", "fire kick"), ("Fire - Pro Mix", "fire pro"),
                            ("Fire - LP Version", "fire lp"), ("Fire - Festival Mix", "fire festival"),
                            ("Fire (Video Game Edit)", "fire video game"),
                            ("Fire (Main Stage Mix)", "fire main stage"),
                            ("Fire (Album Version Remastered)", "fire album remaster")):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), base)

    def test_zensur_und_dj_bleiben(self):
        """Entscheidung 02.12.2026: Clean/Explicit/Dirty (zensierte Fassung)
        und DJ ('DJ Mix' = Compilation) bleiben im Basistitel (fail-closed)."""
        for title, base in (("Fire (Clean Version)", "fire clean"), ("Fire - Explicit Version", "fire explicit"),
                            ("Fire (Dirty Edit)", "fire dirty"), ("Fire - DJ Version", "fire dj"),
                            ("Fire (DJ Mix)", "fire dj")):
            with self.subTest(title=title):
                self.assertEqual(clean_base_title(title), base)


class TestKeinNeuerFalscherFund(unittest.TestCase):
    def test_andere_fassungen_bleiben_verschieden(self):
        for src, cand in (("Kick Back - Video Edit", "Kick Back (Video Game Remix)"),
                          ("Kick Back (Main Mix)", "Kick Back (Dub Mix)"),
                          ("Kick Back - Album Version", "Kick Back (Album Remix)"),
                          ("Kick Back - Album Version", "Kick Back (Live)")):
            with self.subTest(src=src, cand=cand):
                self.assertFalse(same_version(src, cand))

    def test_angabe_nur_beim_kandidaten_ist_kein_fund(self):
        """Vorher schuetzte allein der Basistitel: 'Fire' -> 'Fire (Album
        Version)' oder 'Radio Edit' -> 'Video Edit' (laenger, evtl. mit
        Video-Intro) waren nie ein Fund (tests/test_audit_spotify_suche.py)."""
        for src, cand in (("Kick Back", "Kick Back (Album Version)"),
                          ("Kick Back - Radio Edit", "Kick Back (Video Edit)"),
                          ("Kick Back - Video Edit", "Kick Back (Album Version)"),
                          ("Kick Back (Original Mix)", "Kick Back (Official Video Edit)")):
            with self.subTest(src=src, cand=cand):
                self.assertFalse(same_version(src, cand))
                self.assertIsNone(_spotify(src, cand))

    def test_gleiche_angabe_oder_lange_mix_art_passt(self):
        for src, cand in (("Kick Back - Album Version", "Kick Back (Album Extended Mix)"),
                          ("Kick Back - Video Edit", "Kick Back (Original Mix)"),
                          ("Kick Back - Video Edit", "Kick Back"),
                          ("Kick Back", "Kick Back (Album Extended Mix)"),
                          ("Kick Back - Album Version", "Kick Back (Album Version)")):
            with self.subTest(src=src, cand=cand):
                self.assertTrue(same_version(src, cand))


class TestBefundeDerGegenlese(unittest.TestCase):
    """Gegenlese 02.12.2026 zu dieser Aenderung."""

    def test_long_album_version_bleibt_lange_fassung(self):
        """utils.py _nameless_spec_words / clean_base_title:
        'Long Album Version' hat keinen Mix-Typ (extract_mix_type sucht 'long
        version' zusammenhaengend), gesperrt hat nur der Basistitel 'kick back
        album'. Nach dem Streichen von 'album' wurde die Long Album Version
        gegen Club Mix, Floorfiller, DJ Edit oder Radio Edit getauscht —
        genau der Tausch, den kern2 fuer '(Long Version)' verbietet.
        Ursache: das namenlose Wort trennte 'long'/'full' von 'version'/'mix';
        gestrichen werden darf es nur, wenn sich der Mix-Typ dadurch nicht
        aendert."""
        for src in ("Kick Back (Long Album Version)", "Kick Back - Full Album Version",
                    "Kick Back - Long Album Mix", "Kick Back (Club Video Mix)"):
            for cand in ("Kick Back (Club Mix)", "Kick Back (Floorfiller Mix)", "Kick Back (DJ Edit)",
                         "Kick Back (Radio Edit)"):
                if src == "Kick Back (Club Video Mix)" and cand == "Kick Back (Club Mix)":
                    continue
                with self.subTest(src=src, cand=cand):
                    self.assertIsNone(_spotify(src, cand, 360, 420))

    def test_mix_typ_unveraendert_wird_weiter_gestrichen(self):
        """Gegenprobe: aendert das namenlose Wort den Mix-Typ nicht, faellt es
        weiter ('Album Long Version' ist eine Long Version, 'Radio Video Edit'
        ein Radio Edit)."""
        self.assertEqual(clean_base_title("Kick Back (Album Long Version)"), "kick back")
        self.assertEqual(clean_base_title("Kick Back (Extended Album Version)"), "kick back")

    def test_album_extended_ohne_mix_wort(self):
        """utils.py _nameless_spec_words (Recall): ein Qualifier
        mit 'Extended' statt Mix/Edit/Version am Ende ('(Album Extended)',
        '(Video Edit Extended)') wurde nicht gestrichen, die Spotify-Seite
        'Album Version' schon — vorher passten beide (beide 'kick back album'),
        danach Ratio 0. Ursache: nur _MIX_GENERIC_TAIL_RE galt als Mix-Angabe."""
        for src, cand in (("Kick Back (Album Version)", "Kick Back (Album Extended)"),
                          ("Kick Back (Video Edit)", "Kick Back (Video Extended)"),
                          ("Kick Back (Video Edit)", "Kick Back (Extended Video)"),
                          ("Kick Back - Video Edit", "Kick Back (Video Edit Extended)"),
                          ("Kick Back - Album Version", "Kick Back - Album Extended")):
            with self.subTest(src=src, cand=cand):
                self.assertEqual(ratio(src, cand), 100)
                self.assertTrue(same_version(src, cand))
                self.assertIsNotNone(_spotify(src, cand))

    def test_namenlose_quelle_nimmt_keine_kurze_fassung(self):
        """utils.py same_version: eine Quelle 'Album Version'/
        'Main Mix'/'Stereo Mix' galt nach dem Streichen wie ein schlichter
        Titel (Mix-Typ None) und nahm jeden laengeren Radio Edit, Single
        Version, Short Edit als Fund; vorher sperrte der Basistitel. Ursache:
        mix_types_compatible(None, 'radio') ist True. Fail-closed: zu einer
        ausdruecklich benannten (namenlosen) Fassung ist eine kurze Mix-Art
        kein Upgrade."""
        for src in ("Kick Back - Album Version", "Kick Back (Album Version)", "Kick Back (Main Mix)",
                    "Kick Back - Stereo Mix", "Kick Back - Video Edit"):
            for cand in ("Kick Back (Radio Edit)", "Kick Back (Single Version)", "Kick Back (Short Edit)"):
                with self.subTest(src=src, cand=cand):
                    self.assertFalse(same_version(src, cand))
                    self.assertIsNone(_spotify(src, cand, 360, 420))

    def test_namenlose_quelle_nimmt_lange_und_original(self):
        """Gegenprobe: Extended/DJ Edit/Original Mix bleiben ein Upgrade."""
        for cand in ("Kick Back (Extended Mix)", "Kick Back (DJ Edit)", "Kick Back (Original Mix)"):
            with self.subTest(cand=cand):
                self.assertTrue(same_version("Kick Back - Album Version", cand))

    def test_beatport_schlichter_titel_main_mix_entscheidung(self):
        """Entscheidung 02.12.2026 (beatport.py:805):
        Beatport bildete den Basistitel nie aus dem Mix, dort sperrte die
        Basistitel-Pruefung 'Kick Back' -> 'Kick Back (Album Version)' nie.
        Die neue Kandidaten-Sperre in same_version gilt bewusst auch dort:
        'Album Version' kann eine andere Abmischung als die Single sein
        (fail-closed). Nachtrag Teil 1: 'Main Mix' ist davon ausgenommen
        (Standardfassung), und variant_free wertet die Angabe nicht mehr je
        nach Release (TestNachtragMainMix)."""
        from musicautomate.shops.beatport import BeatportSearch

        def tr(tid, mix, sec):
            return {"track_id": tid, "track_name": "Kick Back", "mix_name": mix,
                    "length_ms": sec * 1000, "artists": [{"artist_name": "MBK"}]}

        bp = BeatportSearch(log=lambda _m: None, auth=object())
        bp._search = lambda q: [tr(1, "Album Version", 300), tr(2, "Original Mix", 190)]
        self.assertIsNone(bp.find_upgrade("MBK", "Kick Back", 200, all_artists=["MBK"]))


def _bp_track(tid, mix, sec, name="Kick Back"):
    return {"track_id": tid, "track_name": name, "mix_name": mix,
            "length_ms": sec * 1000, "artists": [{"artist_name": "MBK"}]}


def _beatport(src_title, release, src_len=200):
    from musicautomate.shops.beatport import BeatportSearch
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: list(release)
    bp._search_releases = lambda q: []
    r = bp.find_upgrade("MBK", src_title, src_len, all_artists=["MBK"])
    return r and int(r[0].rsplit("/", 1)[1])


class TestNachtragMainMix(unittest.TestCase):
    """Nachtrag 02.12.2026, Teil 1."""

    def test_main_mix_ist_standardfassung(self):
        """utils.py same_version, Kandidaten-Sperre (Recall):
        'Main Mix'/'Main Version' nur beim Kandidaten galt als namenlose
        Sonderfassung und war kein Upgrade — Beatport fand zu 'Kick Back'
        bzw. 'Kick Back - Radio Edit' (200 s) den einzigen Mix 'Main Mix'
        (300 s) nicht mehr, in seekfix1 schon. Ursache: 'main' stand in
        _NAMELESS_SPEC_WORDS ohne Ausnahme fuer die Standardfassung.
        Entscheidung: 'Main Mix' = 'Original Mix', in allen Shops."""
        for src in ("Kick Back", "Kick Back - Radio Edit"):
            for cand in ("Kick Back (Main Mix)", "Kick Back - Main Mix", "Kick Back (Main Version)"):
                with self.subTest(src=src, cand=cand):
                    self.assertTrue(same_version(src, cand))
                    self.assertIsNotNone(_spotify(src, cand))

    def test_main_mix_beatport_wie_seekfix1(self):
        """beatport.py find_upgrade: dieselben Funde wie in seekfix1."""
        for src in ("Kick Back", "Kick Back - Radio Edit"):
            for release in ([_bp_track(1, "Main Mix", 300)],
                            [_bp_track(1, "Main Mix", 300), _bp_track(2, "Radio Edit", 190)],
                            [_bp_track(1, "Main Version", 300)]):
                with self.subTest(src=src, release=[r["mix_name"] for r in release]):
                    self.assertEqual(_beatport(src, release), 1)

    def test_main_mix_bleibt_gegen_original_und_kurz(self):
        """Gegenprobe: keine kurze Fassung zur Quelle 'Main Mix'; mit
        Sonderwort bleibt es gesperrt ('Main Video Edit').

        kern3 (02.12.2026): 'Main Mix' hat jetzt den Mix-Typ original
        wie 'Original Mix'; 'Original Mix' -> 'Main Mix' ist damit dasselbe wie
        'Original Mix' -> 'Original Mix' (True) und steht nicht mehr hier
        (tests/test_kern_runde3.py, TestMainMixWieOriginalMix)."""
        self.assertEqual(same_version("Kick Back (Original Mix)", "Kick Back (Main Mix)"),
                         same_version("Kick Back (Original Mix)", "Kick Back (Original Mix)"))
        for src, cand in (("Kick Back (Main Mix)", "Kick Back (Radio Edit)"),
                          ("Kick Back", "Kick Back (Main Video Edit)"),
                          ("Kick Back (Main Mix)", "Kick Back (Dub Mix)")):
            with self.subTest(src=src, cand=cand):
                self.assertFalse(same_version(src, cand))

    def test_sonderangabe_beatport_unabhaengig_vom_release(self):
        """beatport.py variant_free (Praezision): 'Official
        Version'/'Stereo Mix'/'Album Version'/'Video Edit' allein im Release
        wurden zum schlichten Titel angenommen (fremde Variante, weil
        _MIX_GENERIC_TOKENS die Woerter nicht kannte), neben einem Original
        Mix nicht. Entscheidung: immer gesperrt wie in der Spotify-Suche
        (tests/test_audit_spotify_suche.py)."""
        for mix in ("Official Version", "Stereo Mix", "Album Version", "Video Edit"):
            for release in ([_bp_track(1, mix, 300)],
                            [_bp_track(1, mix, 300), _bp_track(2, "Original Mix", 190)]):
                with self.subTest(release=[r["mix_name"] for r in release]):
                    self.assertIsNone(_beatport("Kick Back", release))

    def test_beatport_liste_aus_kernliste(self):
        """beatport.py _MIX_GENERIC_TOKENS (Recall): kannte
        album/video/official/stereo nicht; sp_variant fuer 'Kick Back - Video
        Edit' wurde {'video'} und der Extended Mix fiel als 'Variante passt
        nicht' weg. Die Liste wird aus der Kernliste abgeleitet."""
        from musicautomate.shops import beatport, utils
        self.assertTrue(utils._NAMELESS_SPEC_WORDS <= beatport._MIX_GENERIC_TOKENS)
        for src in ("Kick Back - Video Edit", "Kick Back - Album Version", "Kick Back (Official Video Edit)"):
            with self.subTest(src=src):
                self.assertEqual(_beatport(src, [_bp_track(7, "Extended Mix", 300)]), 7)


if __name__ == "__main__":
    unittest.main()
