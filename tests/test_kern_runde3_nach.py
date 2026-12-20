"""Kern (kern3) — Nachtrag vom 02.12.2026.

Jeder Fall wurde vor der Aenderung mit den Attrappen der Bestandstests
nachgestellt (seekfix1 gegen kern6).
"""
import unittest
from unittest import mock

from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.utils import same_version


def _tr(tid, mix, sec, artists=("MBK",), name="Kick Back"):
    return {"track_id": tid, "track_name": name, "mix_name": mix,
            "length_ms": sec * 1000, "artists": [{"artist_name": a} for a in artists]}


def _bp(src_title, release, src_len=200, all_artists=("MBK",)):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: list(release)
    bp._search_releases = lambda q: []
    r = bp.find_upgrade("MBK", src_title, src_len, all_artists=list(all_artists))
    return r and int(r[0].rsplit("/", 1)[1])


def _sc(sc_title, title="Halloween", all_artists=("Benefice", "Enfor")):
    from musicautomate.shops.soundcloud import SoundCloudSearch
    url = "https://soundcloud.com/u/t"
    sc = SoundCloudSearch(log=lambda _m: None)
    with mock.patch.object(sc, "_search", return_value=[url]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, "Benefice")), \
         mock.patch.object(sc, "_check_download", return_value=url):
        return sc.find_download("Benefice", title, all_artists=list(all_artists))


CREDIT_HINTEN = ("Kick Back - Video Edit (feat. Gast)", "Kick Back - Album Version (feat. Gast)",
                 "Kick Back - Official Video Edit (feat. Gast)", "Kick Back (Video Edit) (feat. Gast)",
                 "Kick Back - Video Edit [feat. Gast]", "Kick Back - Album Version (ft. Gast)")


class TestCreditHinterNamenloserFassung(unittest.TestCase):
    """beatport.py find_upgrade ~248 variant_free (neuer
    Fundweg gegen seekfix1): _SP_MIX_DESCRIPTOR_RE findet wegen des Credits am
    Titelende keinen Descriptor, extract_mix_type('Video Edit') ist None —
    die Quelle galt als nackter Titel und nahm bei einem Release ohne
    Standard-Mix jede fremde Variante (Festival/Hardstyle/'Gast Edit')."""

    def test_keine_fremde_variante(self):
        for src in CREDIT_HINTEN:
            for mix in ("Festival Extended Mix", "Hardstyle", "Gast Edit", "Clean Extended Mix",
                        "Uptempo Extended Mix", "Hardstyle Extended Mix", "2024 Extended Mix"):
                with self.subTest(src=src, mix=mix):
                    self.assertIsNone(_bp(src, [_tr(2, mix, 300, ("MBK", "Gast"))],
                                          all_artists=("MBK", "Gast")))

    def test_waechter_standard_mix_bleibt_fund(self):
        for src in CREDIT_HINTEN:
            with self.subTest(src=src):
                self.assertEqual(_bp(src, [_tr(2, "Extended Mix", 300, ("MBK", "Gast"))],
                                     all_artists=("MBK", "Gast")), 2)


class TestGleicheVarianteNichtAbstreifen(unittest.TestCase):
    """beatport.py _mix_ok ~863-868 (Verlust gegen seekfix1):
    variant_free strich 'uptempo' aus dem Beatport-Mix, obwohl die Quelle
    dieselbe Variante traegt; same_version('Kick Back (Uptempo)', 'Kick Back')
    ist seit der Stil-Namen-Regel False."""

    def test_uptempo_findet_uptempo(self):
        for release in ([_tr(2, "Uptempo", 300)], [_tr(1, "Original Mix", 190), _tr(2, "Uptempo", 300)]):
            with self.subTest(n=len(release)):
                self.assertEqual(_bp("Kick Back (Uptempo)", release), 2)

    def test_uptempo_im_tracknamen(self):
        self.assertEqual(_bp("Kick Back (Uptempo)", [_tr(2, "Extended Mix", 300, name="Kick Back Uptempo")]), 2)


class TestWithCreditOhneKlammer(unittest.TestCase):
    """beatport.py _WITH_CREDIT_RE ~78 (Verlust gegen seekfix1):
    'Extended Mix with Gast' ohne Klammer blieb Variante {'with', 'gast'},
    obwohl Gast Artist des Tracks ist."""

    def test_with_bekannter_artist_ohne_klammer(self):
        for src in ("Kick Back", "Kick Back - Radio Edit", "Kick Back - Extended Mix", "Kick Back - Original Mix",
                    "Kick Back (feat. Gast)"):
            for release in ([_tr(2, "Extended Mix with Gast", 300, ("MBK", "Gast"))],
                            [_tr(1, "Original Mix", 190), _tr(2, "Extended Mix with Gast", 300, ("MBK", "Gast"))]):
                with self.subTest(src=src, n=len(release)):
                    self.assertEqual(_bp(src, release, all_artists=("MBK", "Gast") if "Gast" in src else ("MBK",)), 2)

    def test_with_fremd_ohne_klammer_bleibt_zusatz(self):
        for src in ("Kick Back", "Kick Back - Video Edit"):
            with self.subTest(src=src):
                self.assertIsNone(_bp(src, [_tr(1, "Original Mix", 190), _tr(2, "Extended Mix with Strings", 300)]))


class TestZusatzHinterDemMixWort(unittest.TestCase):
    """utils.py same_version/_edit_name ~2150 (neuer Fundweg
    ausserhalb Beatport, wirkt in soundcloud/hardtunes/blackreaper/
    spotify_search): _edit_name las einen Fassungs-Namen nur, wenn die
    Mix-Angabe auf Mix/Edit/Version ENDET; '(Extended Mix - Uptempo)' ergab
    keinen Namen. Seit 'video'/'album'/... aus dem Basistitel fallen, nahm
    eine namenlose Quelle diesen Upload ab ~5 Titelwoertern an."""

    def test_same_version_liest_zusatz_hinter_mix_wort(self):
        for sp in ("Kick Back", "Kick Back - Video Edit", "Kick Back - Album Version", "Kick Back (Main Mix)"):
            for cand in ("Kick Back (Extended Mix - Uptempo)", "Kick Back (Extended Mix Uptempo)",
                         "Kick Back (Extended Mix: Uptempo)", "Kick Back (Main Mix - Reboot)",
                         "Kick Back (Extended Mix - Kicks Only)"):
                with self.subTest(sp=sp, cand=cand):
                    self.assertFalse(same_version(sp, cand))

    def test_gleiche_variante_hinter_mix_wort(self):
        """Verlust gegen seekfix1: dieselbe Variante, laengere Fassung."""
        for sp in ("Kick Back (Uptempo)", "Kick Back - Uptempo", "Kick Back (Uptempo Edit)"):
            with self.subTest(sp=sp):
                self.assertTrue(same_version(sp, "Kick Back (Extended Mix - Uptempo)"))
        self.assertTrue(same_version("Kick Back (Hardstyle)", "Kick Back (Extended Mix - Hardstyle)"))

    def test_waechter_credit_und_tag_hinter_mix_wort(self):
        for cand in ("Kick Back (Extended Mix feat. Gast)", "Kick Back (Extended Mix FREE DOWNLOAD)",
                     "Kick Back (Extended Mix)"):
            with self.subTest(cand=cand):
                self.assertTrue(same_version("Kick Back", cand))

    def test_soundcloud_namenlose_quelle(self):
        t = "Never Let Me Go Tonight"
        for sp in (" - Video Edit", " (Video Edit)", " - Album Version", " - Official Version", " (Main Mix)",
                   " (Stereo Mix)", " (Official Video Edit)", ""):
            for up in ("(Extended Mix - Uptempo)", "(Extended Mix Uptempo)", "(Extended Mix: Uptempo)"):
                with self.subTest(sp=sp, up=up):
                    self.assertIsNone(_sc(f"Benefice - {t} {up}", title=t + sp, all_artists=("Benefice",)))

    def test_soundcloud_gleiche_variante(self):
        self.assertIsNotNone(_sc("Benefice - Kick Back (Extended Mix - Uptempo)", title="Kick Back (Uptempo)",
                                 all_artists=("Benefice",)))


class TestSoundCloudSegmentKlammerOhneAussage(unittest.TestCase):
    """soundcloud.py _artist_or_mix_segment ~468-477 (Verlust
    gegen seekfix1): die neue Klammer-Regel sperrte auch Klammern ohne
    Aussage ueber die Fassung — Credit eines Beteiligten ('(with Enfor)',
    '(prod. Enfor)'), Upload-Hinweis ('(Official Audio)') und Genre-Tag
    ('(Hard Techno)')."""

    def test_klammer_ohne_aussage(self):
        for rest in ("Benefice (with Enfor)", "Benefice (prod. Enfor)", "Benefice (Official Audio)",
                     "Benefice [Official Audio]", "Benefice (Hard Techno)", "Benefice (Extended Mix) (with Enfor)",
                     "Benefice (Official Video)", "Benefice (Visualizer)", "Benefice (Lyric Video)"):
            with self.subTest(rest=rest):
                self.assertIsNotNone(_sc(f"Halloween - {rest}"))

    def test_segment_nur_aus_credit_klammer(self):
        """Verlust gegen seekfix1 (gleiche Stelle): ein Segment nur aus
        '(feat. X)' war nach Abzug der Klammer leer und galt nicht als Credit
        ('Halloween - (feat. Enfor) - Benefice'); seekfix1 fand es. Andere
        Klammern allein bleiben gesperrt (in seekfix1 kein Fund)."""
        for title in ("Halloween - (feat. Enfor) - Benefice", "Halloween - [feat. Gast] - Benefice",
                      "Halloween - (feat. Enfor)"):
            with self.subTest(title=title):
                self.assertIsNotNone(_sc(title))
        for title in ("Halloween - (Kicks Only) - Benefice", "Halloween - (Reimagined)",
                      "Halloween - (UA) - Benefice", "Halloween - (Extended Mix) - Benefice"):
            with self.subTest(title=title):
                self.assertIsNone(_sc(title))

    def test_waechter_zusatz_und_fremder_gast(self):
        for rest in ("Benefice (with Gast)", "Benefice (prod. Gast)", "Benefice (Kicks Only)",
                     "feat. Enfor (Reimagined)", "Benefice (Official Remix)"):
            with self.subTest(rest=rest):
                self.assertIsNone(_sc(f"Halloween - {rest}"))


if __name__ == "__main__":
    unittest.main()
