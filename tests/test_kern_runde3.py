"""Kern (kern3, 02.12.2026): offene Punkte nach dem Nachtrag.

Punkt 1 — beatport.py find_upgrade, Varianten-Treue: Seit
album/video/official aus der Kernliste in _MIX_GENERIC_TOKENS stehen, ist
sp_variant fuer 'Kick Back - Video Edit' / '- Album Version' / '(Official
Video Edit)' leer. Die Sperre 'if sp_variant and bp_variant != sp_variant'
pruefte bp_variant nur bei NICHT leerer Spotify-Variante; ein Zusatz im
Beatport-Mix ohne Klammer ('Extended Mix - Uptempo', 'Extended Mix Uptempo',
'Main Mix - Reboot') ging als Fund durch. In seekfix1 sperrte fuer diese
Quellen noch sp_variant={'video'}; fuer schlichte Quellen neben einem Original
Mix war es dort schon eine Luecke. Jetzt EINE Regel: Was clean_base_title vom
Mix-Namen uebrig laesst (ohne allgemeine Mix-Woerter, Credit, Remixer) ist die
Variante und muss auf beiden Seiten gleich sein — egal ob in Klammern, hinter
einem Trenner oder ohne Trenner. Ausnahme bleibt nur die Regel fuer reine Varianten-Namen:
schlichter Titel, kein Standard-Mix im Release, und der Mix ist ein reiner
Varianten-Name ('Festival Extended Mix').
"""
import unittest

from musicautomate.shops.beatport import BeatportSearch


def _tr(tid, mix, sec, artists=("MBK",), name="Kick Back"):
    return {"track_id": tid, "track_name": name, "mix_name": mix,
            "length_ms": sec * 1000, "artists": [{"artist_name": a} for a in artists]}


def _bp(src_title, release, src_len=200, all_artists=("MBK",)):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: list(release)
    bp._search_releases = lambda q: []
    r = bp.find_upgrade("MBK", src_title, src_len, all_artists=list(all_artists))
    return r and int(r[0].rsplit("/", 1)[1])


ZUSAETZE = ("Extended Mix - Uptempo", "Extended Mix Uptempo", "Extended Mix / Raw", "Extended Mix: Uptempo",
            "Extended Mix | Uptempo", "Extended Mix {Uptempo}", "Extended Mix (Uptempo", "Main Mix - Reboot",
            "Original Mix - Reimagined", "Extended Mix - Preview", "Extended Mix - Kicks Only",
            "Extended Mix (Uptempo)", "Extended Mix [Kicks Only]")

NAMENLOS = ("Kick Back - Video Edit", "Kick Back - Album Version", "Kick Back (Official Video Edit)",
            "Kick Back - Official Version", "Kick Back (Main Mix) - Radio Edit")


class TestZusatzOhneKlammer(unittest.TestCase):
    """beatport.py find_upgrade ~263 (neuer Fundweg gegen
    seekfix1): die Varianten-Sperre griff nur bei nicht leerer sp_variant."""

    def test_namenlose_quelle_nimmt_keinen_zusatz(self):
        for src in NAMENLOS:
            for mix in ZUSAETZE:
                for release in ([_tr(2, mix, 300)], [_tr(1, "Original Mix", 190), _tr(2, mix, 300)]):
                    with self.subTest(src=src, mix=mix, n=len(release)):
                        self.assertIsNone(_bp(src, release))

    def test_schlichte_quelle_neben_standard_mix_nimmt_keinen_zusatz(self):
        """Luecke schon in seekfix1: neben dem Original Mix war 'Uptempo
        Extended Mix' gesperrt, 'Extended Mix - Uptempo' nicht."""
        for src in ("Kick Back", "Kick Back - Radio Edit", "Kick Back - Original Mix", "Kick Back - Main Mix"):
            for mix in ZUSAETZE:
                with self.subTest(src=src, mix=mix):
                    self.assertIsNone(_bp(src, [_tr(1, "Original Mix", 190), _tr(2, mix, 300)]))

    def test_ausnahme_nur_fuer_reinen_varianten_namen(self):
        """Die Ausnahme gilt fuer 'Festival Extended Mix' allein; ein
        Zusatz hinter dem Mix ist kein Varianten-Name (wie schon '(Uptempo)')."""
        self.assertEqual(_bp("Kick Back", [_tr(2, "Festival Extended Mix", 300)]), 2)
        self.assertEqual(_bp("Kick Back", [_tr(2, "Uptempo Extended Mix", 300)]), 2)
        self.assertEqual(_bp("Kick Back", [_tr(2, "Hardstyle", 300)]), 2)
        for mix in ZUSAETZE:
            with self.subTest(mix=mix):
                self.assertIsNone(_bp("Kick Back", [_tr(2, mix, 300)]))

    def test_waechter_namenlose_quelle_findet_standard(self):
        for src in NAMENLOS:
            for mix in ("Extended Mix", "Original Mix", "Club Mix", "Extended Video Edit", "Main Extended Mix",
                        "Extended Mix (feat. Gast)", "Extended Mix [FREE DL]"):
                with self.subTest(src=src, mix=mix):
                    self.assertEqual(_bp(src, [_tr(2, mix, 300)]), 2)

    def test_gleicher_zusatz_auf_beiden_seiten(self):
        self.assertEqual(_bp("Kick Back - Extended Mix (Uptempo)", [_tr(2, "Extended Mix (Uptempo)", 300)]), 2)
        self.assertEqual(_bp("Kick Back - Uptempo Edit", [_tr(2, "Uptempo Extended Mix", 300)]), 2)
        self.assertEqual(_bp("Kick Back - Festival Mix", [_tr(2, "Festival Extended Mix", 300)]), 2)
        self.assertEqual(_bp("Kick Back - Gast Remix", [_tr(2, "Gast Extended Remix", 300)]), 2)


class TestVerlusteGegenSeekfix1(unittest.TestCase):
    """beatport.py _mix_ok ~800-811 (Recall): die Klammer-Probe
    der ersten Fassung sperrte jede Klammer im Mix, auch ohne Aussage: '(Main)',
    '(Club)' und den Mitwirkenden '(with X)'. In seekfix1 waren das Funde."""

    QUELLEN = ("Kick Back", "Kick Back - Radio Edit", "Kick Back - Extended Mix", "Kick Back - Original Mix")

    def test_klammer_ohne_aussage(self):
        for src in self.QUELLEN:
            for mix in ("Extended Mix (Main)", "Extended Mix (Club)"):
                for release in ([_tr(2, mix, 300)], [_tr(1, "Original Mix", 190), _tr(2, mix, 300)]):
                    with self.subTest(src=src, mix=mix, n=len(release)):
                        self.assertEqual(_bp(src, release), 2)

    def test_with_credit_eines_beteiligten(self):
        for src in self.QUELLEN:
            for release in ([_tr(2, "Extended Mix (with Gast)", 300, ("MBK", "Gast"))],
                            [_tr(1, "Original Mix", 190), _tr(2, "Extended Mix (with Gast)", 300, ("MBK", "Gast"))]):
                with self.subTest(src=src, n=len(release)):
                    self.assertEqual(_bp(src, release), 2)
        self.assertEqual(_bp("Kick Back", [_tr(1, "Original Mix", 190), _tr(2, "Extended Mix (with Gast)", 300)],
                             all_artists=("MBK", "Gast")), 2)

    def test_with_ohne_beteiligten_bleibt_zusatz(self):
        """Fail-closed: '(with Strings)' ist kein Credit."""
        for mix in ("Extended Mix (with Strings)", "Extended Mix (with Gast)"):
            with self.subTest(mix=mix):
                self.assertIsNone(_bp("Kick Back", [_tr(1, "Original Mix", 190), _tr(2, mix, 300)]))


class TestMainMixWieOriginalMix(unittest.TestCase):
    """Punkt 3 — utils.py extract_mix_type ~1302: 'Main Mix'
    hatte keinen Mix-Typ. Eine Quelle '(Main Mix) - Radio Edit' galt dadurch als
    schlichter Radio Edit und nahm einen laengeren 'Radio Edit'; '(Original Mix)
    - Radio Edit' (Mix-Typ original) nicht. Entscheidung im Review 02.12.2026:
    'Main Mix' ist die Standardfassung wie 'Original Mix' — derselbe Weg."""

    def test_mix_typ_gleich(self):
        from musicautomate.shops.utils import extract_mix_type
        for main, orig in (("Kick Back (Main Mix)", "Kick Back (Original Mix)"),
                           ("Kick Back - Main Version", "Kick Back - Original Version"),
                           ("Kick Back (Main Mix) - Radio Edit", "Kick Back (Original Mix) - Radio Edit")):
            with self.subTest(main=main):
                self.assertEqual(extract_mix_type(main), extract_mix_type(orig))

    def test_beatport_main_wie_original(self):
        for mix in ("Radio Edit", "Extended Mix", "Original Mix", "Main Mix", "Club Mix"):
            for release in ([_tr(2, mix, 300)], [_tr(1, "Original Mix", 190), _tr(2, mix, 300)]):
                with self.subTest(mix=mix, n=len(release)):
                    self.assertEqual(_bp("Kick Back (Main Mix) - Radio Edit", release),
                                     _bp("Kick Back (Original Mix) - Radio Edit", release))

    def test_spotify_main_wie_original(self):
        from musicautomate.shops.utils import same_version
        for cand in ("Kick Back (Radio Edit)", "Kick Back (Extended Mix)", "Kick Back", "Kick Back (Original Mix)",
                     "Kick Back (Main Mix)", "Kick Back (Club Mix)"):
            with self.subTest(cand=cand):
                self.assertEqual(same_version("Kick Back (Main Mix) - Radio Edit", cand),
                                 same_version("Kick Back (Original Mix) - Radio Edit", cand))


def _sc(sc_title, title="Halloween", all_artists=("Benefice", "Enfor")):
    from unittest import mock
    from musicautomate.shops.soundcloud import SoundCloudSearch
    url = "https://soundcloud.com/u/t"
    sc = SoundCloudSearch(log=lambda _m: None)
    with mock.patch.object(sc, "_search", return_value=[url]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, "Benefice")), \
         mock.patch.object(sc, "_check_download", return_value=url):
        return sc.find_download("Benefice", title, all_artists=list(all_artists))


class TestSoundCloudSegmentMitKlammer(unittest.TestCase):
    """Punkt 2 — soundcloud.py _only_artists ~456-465 (Luecke wie
    in seekfix1): das Segment hinter dem Titel verlor seine Klammer pauschal
    ('feat. Gast (Kicks Only)' -> 'feat. Gast' -> leer -> Credit-Segment); das
    Erst-Segment 'Halloween' bekam Score 100, same_version kennt '(Kicks Only)',
    '(Reimagined)', '(2024)' nicht -> Fund. Jetzt traegt ein Segment Titel,
    sobald clean_base_title von seinem Klammerinhalt etwas uebrig laesst."""

    def test_zusatz_in_der_klammer_des_segments(self):
        for rest in ("feat. Enfor (Kicks Only)", "feat. Gast (Reimagined)", "feat. Enfor (2024)",
                     "Benefice (Kicks Only)", "feat. Enfor (Uptempo) | Benefice", "Benefice - feat. Enfor (Raw)"):
            with self.subTest(rest=rest):
                self.assertIsNone(_sc(f"Halloween - {rest}"))

    def test_waechter_artist_credit_und_mix_segment(self):
        for rest in ("feat. Enfor", "Benefice", "Benefice | Enfor", "feat. Enfor (Extended Mix)",
                     "Benefice (Extended Mix)", "feat. Miss K8 (UA)", "Enfor [FREE DL]", "Extended Mix"):
            with self.subTest(rest=rest):
                self.assertIsNotNone(_sc(f"Halloween - {rest}", all_artists=("Benefice", "Enfor", "Miss K8")))


if __name__ == "__main__":
    unittest.main()
