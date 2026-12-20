"""Bandcamp: Gegenpruefung 02.12.2026 zum Nachtrag
(Titelvergleich mit ganzer Ueberschrift, Reihung vor der Kappung)."""

import unittest
from unittest import mock

from musicautomate.shops.bandcamp import BandcampSearch
from tests.test_audit_bandcamp_seite import _find


class CreditVorZusatzTests(unittest.TestCase):
    """bandcamp.py:379-381 (find_upgrade, Titelvergleich). Ursache:
    utils.clean_base_title (utils.py:1492) schneidet ab 'feat'/'ft'/'w/'
    ALLES bis zum Ende ab, auch die folgenden Klammern. '(Uptempo)',
    '(Kicks Only)', '(Reimagined)' hinter einem Credit verschwanden aus
    beiden Basistiteln, same_version kennt die Zusaetze nicht -> die andere
    Fassung galt als Upgrade, in beide Richtungen."""

    def test_zusatz_hinter_credit_auf_bandcamp_ist_kein_upgrade(self):
        for h2 in ("Kick Back feat. Someone (Uptempo)", "Kick Back (feat. Someone) (Uptempo)",
                   "Kick Back (feat. Someone) (Kicks Only)", "Kick Back (feat. Someone) [Reimagined]",
                   "Kick Back (feat. Someone) (Reboot)", "Kick Back (feat. Someone) (2024)",
                   "Kick Back (feat. Someone) (Preview)", "Kick Back (feat. Someone) (Official Defqon.1 Anthem)",
                   "Kick Back w/ Someone (Uptempo)", "Kick Back w/ Someone (Kicks Only) (Extended Mix)",
                   "Kick Back [feat. Someone] (Uptempo)", "Amazingblaze - Kick Back feat. Someone (Uptempo)",
                   "Kick Back ft. Someone (Uptempo)"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2, spotify_len=200)
                self.assertIsNone(result, lines)
                self.assertFalse(errored)

    def test_zusatz_hinter_credit_auf_spotify_ist_kein_upgrade(self):
        for sp, h2 in (("Kick Back (feat. Someone) - Kicks Only", "Kick Back (Extended Mix)"),
                       ("Kick Back (feat. Someone) (Hardcore)", "Kick Back (Extended Mix)"),
                       ("Kick Back (feat. Someone) - Reimagined", "Kick Back (Extended Mix)"),
                       ("Kick Back (feat. Someone) - 2024", "Kick Back (Extended Mix)"),
                       ("Kick Back (feat. Someone) - Official Defqon.1 Anthem", "Kick Back"),
                       ("Kick Back (feat. Someone) (Uptempo)", "Kick Back (Extended Mix)"),
                       ("Kick Back feat. Someone - Uptempo", "Kick Back (Extended Mix)")):
            with self.subTest(sp=sp, h2=h2):
                result, _, lines = _find(h2, spotify_title=sp)
                self.assertIsNone(result, lines)

    def test_credit_allein_bleibt_ein_fund(self):
        for sp, h2 in (("Kick Back", "Kick Back (feat. Someone) (Extended Mix)"),
                       ("Kick Back", "Kick Back feat. Someone (Extended Mix)"),
                       ("Kick Back", "Kick Back w/ Someone (Extended Mix)"),
                       ("Kick Back (feat. Someone)", "Kick Back (Extended Mix)"),
                       ("Kick Back (feat. Someone) - Radio Edit", "Kick Back (feat. Someone) (Extended Mix)"),
                       ("Kick Back (feat. Someone) (Uptempo)", "Kick Back (Uptempo) (Extended Mix)"),
                       ("Kick Back (feat. Someone) - Uptempo", "Kick Back feat. Someone (Uptempo)")):
            with self.subTest(sp=sp, h2=h2):
                result, _, lines = _find(h2, spotify_title=sp)
                self.assertIsNotNone(result, lines)


class ZusatzOhneAussageTests(unittest.TestCase):
    """bandcamp.py:379-399 (find_upgrade, Titelvergleich). Ursache:
    clean_base_title streicht Werbe- und Katalog-Zusaetze nicht, die
    same_version (utils.py:2174-2175) als Zusatz ohne Aussage wertet. Seit
    dem Vergleich mit ganzer Ueberschrift hiess '(Official Audio)',
    '(Premiere)', '(Out Now)', '(HN042)' 'Titel passt nicht' ohne errored: der
    Track fiel still in die Skip-Liste (seekfix1 fand ihn). Ein Fund wird
    das nicht (die Liste steht nicht in utils), aber die Suche gilt als
    unvollstaendig."""

    def test_zusatz_ohne_aussage_ist_unvollstaendig_statt_skip_liste(self):
        for h2 in ("Kick Back (Out Now)", "Kick Back (Premiere)", "Kick Back (HN042)", "Kick Back [HN042]",
                   "Kick Back (Official Audio)", "Kick Back (Extended Mix) (HN042)",
                   "Kick Back (Extended Mix) (Out Now)", "Kick Back (Extended Mix) [OUT NOW]"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertIsNone(result, lines)
                self.assertTrue(errored, lines)

    def test_zusatz_ohne_aussage_bei_nicht_laengerer_fassung_bleibt_sauber(self):
        result, errored, lines = _find("Kick Back (Official Audio)", spotify_len=400)
        self.assertIsNone(result)
        self.assertFalse(errored, lines)

    def test_anderer_zusatz_bleibt_sauber_abgelehnt(self):
        for h2 in ("Kick Back (Uptempo)", "Kick Back (V2)", "Kick Back (Uptempo) (Out Now)",
                   "Kick Back (Live) (Premiere)"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertIsNone(result, lines)
                self.assertFalse(errored, lines)


class _Kappung(unittest.TestCase):
    def _run(self, urls, artist, title, sp_len, own=None, own_page=None):
        bc = BandcampSearch()
        calls = []

        def parse(u):
            calls.append(u)
            if u == own:
                return dict(own_page, length_unreadable=False)
            return {"title": "Kick Back", "artist": None, "track_artist": "Other", "page_artist": "Other",
                    "length": 400, "mix": "Extended Mix", "length_unreadable": False}
        with mock.patch.object(bc, "_search", return_value=urls), \
                mock.patch.object(bc, "_parse_page", side_effect=parse):
            result = bc.find_upgrade(artist, title, sp_len)
        return result, bc.errored, calls


FOREIGN = [f"https://f{i}.bandcamp.com/track/kick-back-extended-mix" for i in range(14)]


class SlugFormTests(_Kappung):
    """bandcamp.py:338-350 (slug_fits) mit :357-365 (rank, Kappung).
    Ursache: der Slug '<titel>-extended' (Bandcamp-Titel 'Kick Back
    (Extended)') und Bandcamps Slug fuer Nicht-ASCII ('Schön' -> 'sch-n')
    galten nicht als passend; der richtige Kandidat fiel hinter 14 fremde
    '<titel>-extended-mix' — auf der Seite des Artists jeden Lauf errored,
    auf einer Label-Seite still in die Skip-Liste."""

    def test_eigene_seite_mit_slug_extended(self):
        own = "https://amazingblaze.bandcamp.com/track/kick-back-extended"
        page = {"title": "Kick Back", "artist": None, "track_artist": "Amazingblaze",
                "page_artist": "Amazingblaze", "length": 400, "mix": "Extended"}
        result, errored, calls = self._run(FOREIGN + [own], "Amazingblaze", "Kick Back", 200, own, page)
        self.assertEqual(result, (own, 400))
        self.assertEqual(calls[0], own)

    def test_label_seite_mit_slug_extended_nicht_still_weg(self):
        """Label-Seite: der Link steht gleichauf mit 14 fremden passenden
        Links; faellt er hinter die Grenze, dann nicht still (errored)."""
        lab = "https://somelabel.bandcamp.com/track/kick-back-extended"
        page = {"title": "Kick Back", "artist": "Amazingblaze", "track_artist": "Amazingblaze",
                "page_artist": "Some Label", "length": 400, "mix": "Extended"}
        result, errored, calls = self._run(FOREIGN + [lab], "Amazingblaze", "Kick Back", 200, lab, page)
        self.assertTrue(result == (lab, 400) or (result is None and errored), (result, errored))

    def test_nicht_ascii_titel_im_slug(self):
        for title, slug in (("Schön", "sch-n"), ("Café del Mar", "caf-del-mar")):
            with self.subTest(title=title):
                lab = f"https://somelabel.bandcamp.com/track/{slug}-extended-mix"
                foreign = [f"https://f{i}.bandcamp.com/track/{BandcampSearch._track_slug(title)}-extended-mix"
                           for i in range(14)]
                page = {"title": title, "artist": "Amazingblaze", "track_artist": "Amazingblaze",
                        "page_artist": "Some Label", "length": 400, "mix": "Extended Mix"}
                result, errored, calls = self._run(foreign + [lab], "Amazingblaze", title, 200, lab, page)
                self.assertTrue(result == (lab, 400) or (result is None and errored), (result, errored))

    def test_nicht_ascii_titel_auf_der_seite_des_artists(self):
        own = "https://amazingblaze.bandcamp.com/track/sch-n"
        foreign = [f"https://f{i}.bandcamp.com/track/schon-extended-mix" for i in range(14)]
        page = {"title": "Schön", "artist": None, "track_artist": "Amazingblaze",
                "page_artist": "Amazingblaze", "length": 400, "mix": None}
        result, _, calls = self._run(foreign + [own], "Amazingblaze", "Schön", 200, own, page)
        self.assertEqual(calls[0], own)
        self.assertEqual(result, (own, 400))

    def test_anderer_titel_mit_extended_passt_nicht(self):
        """Gegenprobe: abgeschnitten wird nur '-extended', kein Titelwort."""
        urls = [f"https://o{i}.bandcamp.com/track/kick-back-again-extended" for i in range(20)]
        _, errored, _ = self._run(urls, "Amazingblaze", "Kick Back", 200)
        self.assertFalse(errored)


class ArtistPraefixTests(_Kappung):
    """bandcamp.py:352-359 (is_own, Praefixregel) und :364 (cut_fitting).
    Ursache: 'Artist-Slug vorn im Track-Slug' galt ohne weitere Bedingung
    als eigener Link. Beginnt der Titel mit dem Artist ('Kick' / 'Kick
    Back'), war jeder fremde 'kick-back-extended-mix' eigen, der echte
    Track auf kick.bandcamp.com fiel hinter die Grenze; bei kurzen Namen
    ('X', 'DJ', 'MC', 'The') machten zufaellige Praefixe jede Suche
    unvollstaendig."""

    def test_echte_seite_des_artists_vor_praefix_treffern(self):
        own = "https://kick.bandcamp.com/track/kick-back"
        page = {"title": "Kick Back", "artist": None, "track_artist": "Kick", "page_artist": "Kick",
                "length": 400, "mix": None}
        others = [f"https://other{i}.bandcamp.com/track/kick-back-extended-mix" for i in range(14)]
        result, _, calls = self._run(others + [own], "Kick", "Kick Back", 200, own, page)
        self.assertEqual(calls[0], own)
        self.assertEqual(result, (own, 400))

    def test_zufaellige_praefixe_kurzer_namen_machen_nicht_unvollstaendig(self):
        for artist in ("X", "DJ", "MC", "The"):
            with self.subTest(artist=artist):
                s = BandcampSearch._site_slugs(artist)[-1]
                urls = [f"https://o{i}.bandcamp.com/track/{s}-thing-{i}" for i in range(18)]
                result, errored, _ = self._run(urls, artist, "Kick Back", 200)
                self.assertIsNone(result)
                self.assertFalse(errored)


class EigeneAndereTitelTests(_Kappung):
    """bandcamp.py:361-365 (cut_fitting mit is_own) und :496-498.
    Ursache: jeder abgeschnittene Link der Seite des Artists zaehlte fuer
    errored, auch mit klar anderem Titel-Slug. Bei mehr als 14 solchen
    Links (Artists mit vielen Veroeffentlichungen) war die Suche jeden Lauf
    unvollstaendig, der Track kam nie in die Skip-Liste."""

    def test_viele_eigene_links_mit_anderem_titel_bleiben_sauber(self):
        urls = [f"https://angerfist.bandcamp.com/track/titel-{c}" for c in "abcdefghijklmnopqr"]
        result, errored, _ = self._run(urls, "Angerfist", "Kick Back", 213)
        self.assertIsNone(result)
        self.assertFalse(errored)

    def test_eigener_link_mit_titelwort_im_slug_bleibt_unvollstaendig(self):
        """Umgestellt am 02.12.2026: eigene Links mit Titelwort werden jetzt
        VOR den uebrigen eigenen geprueft (ein einzelner faellt nicht mehr
        hinter die Grenze). Unvollstaendig ist die Suche erst, wenn mehr
        davon da sind, als geprueft werden."""
        urls = [f"https://angerfist.bandcamp.com/track/kick-back-forever-{c}" for c in "abcdefghijklmnop"]
        result, errored, calls = self._run(urls, "Angerfist", "Kick Back", 213)
        self.assertIsNone(result)
        self.assertEqual(len(calls), BandcampSearch.MAX_SEARCH_LINKS)
        self.assertTrue(errored)

    def test_einzelner_eigener_link_mit_titelwort_wird_geprueft(self):
        own = "https://angerfist.bandcamp.com/track/kick-back-forever"
        urls = [f"https://angerfist.bandcamp.com/track/titel-{c}" for c in "abcdefghijklmnopq"] + [own]
        result, errored, calls = self._run(urls, "Angerfist", "Kick Back", 213)
        self.assertEqual(calls[0], own)
        self.assertIsNone(result)
        self.assertFalse(errored)


if __name__ == "__main__":
    unittest.main()


class CreditRestTests(unittest.TestCase):
    """bandcamp.py:223-228 (_CREDIT_RE), Nachtrag vom
    02.12.2026. Ursache: (1) ein Credit mit eigener Klammer im Namen
    ('(feat. Someone (UK))', Laenderkuerzel sind im Hard-Dance ueblich)
    passte nicht auf _CREDIT_RE — utils.clean_base_title schnitt dann wieder
    ab 'feat' alles ab, auch '(Uptempo)' dahinter: falscher Fund. (2) Ein
    Credit mitten in einer Klammer ('(Original Mix feat. X)') ebenso.
    (3) 'w/o' (without) wurde als 'w/'-Credit gelesen: 'Life w/o You' galt
    als 'Life'."""

    def test_credit_mit_klammer_im_namen_versteckt_den_zusatz_nicht(self):
        for h2, sp in (("Kick Back (feat. Someone (UK)) (Uptempo)", "Kick Back"),
                       ("Kick Back (feat. MC Someone (NL)) (Kicks Only)", "Kick Back"),
                       ("Kick Back [feat. Someone [UK]] (Reimagined)", "Kick Back"),
                       ("Kick Back (Original Mix feat. Someone) (Uptempo)", "Kick Back"),
                       ("Kick Back (Extended Mix)", "Kick Back (feat. Someone (UK)) - Kicks Only"),
                       ("Kick Back (Extended Mix)", "Kick Back (feat. Miss K8 (UA)) (Hardcore)")):
            with self.subTest(h2=h2, sp=sp):
                result, _, lines = _find(h2, spotify_title=sp)
                self.assertIsNone(result, lines)

    def test_credit_mit_klammer_im_namen_allein_bleibt_ein_fund(self):
        for h2, sp in (("Kick Back (feat. Someone (UK)) (Extended Mix)", "Kick Back"),
                       ("Kick Back (Extended Mix)", "Kick Back (feat. Miss K8 (UA))"),
                       ("Kick Back (feat. Someone (UK)) (Uptempo) (Extended Mix)", "Kick Back (Uptempo)")):
            with self.subTest(h2=h2, sp=sp):
                result, _, lines = _find(h2, spotify_title=sp)
                self.assertIsNotNone(result, lines)

    def test_nicht_abtrennbarer_credit_ist_kein_fund(self):
        """Laesst sich ein Credit nicht sauber abgrenzen (tiefer geschachtelt,
        Klammer nicht geschlossen), laesst ihn die Credit-Regel des Kerns
        (utils.strip_credit) im Basistitel stehen: der Titel passt nicht,
        statt dass der Zusatz dahinter still verschwindet. Umgestellt am
        02.12.2026 beim Zusammenfuehren mit dem Kern (vorher eine eigene
        Bandcamp-Regel mit 'unvollstaendig')."""
        for h2 in ("Kick Back (feat. A (B (C))) (Uptempo)", "Kick Back (feat. Someone (Uptempo)",
                   "Kick Back (feat. X (Kicks Only))", "Kick Back feat. X / Uptempo"):
            with self.subTest(h2=h2):
                result, _, lines = _find(h2)
                self.assertIsNone(result, lines)

    def test_bandcamp_fuehrt_keine_eigene_credit_regel(self):
        """Eine Quelle der Wahrheit (02.12.2026): die
        Credit-Regel steht in utils.strip_credit; eine zweite in bandcamp.py
        lief schon auseinander ('|' als Grenze, Laenderkuerzel, 'w/out')."""
        import inspect
        import re as _re
        from musicautomate.shops import bandcamp
        self.assertFalse(hasattr(bandcamp, "_strip_credit"))
        self.assertFalse(hasattr(bandcamp, "_CREDIT_RE"))
        own = [m for m in _re.finditer(r're\.compile\((?:.|\n)*?\n\)', inspect.getsource(bandcamp))
               if "featuring|feat|ft" in m.group(0)]
        self.assertEqual(own, [])

    def test_without_ist_kein_credit(self):
        result, _, lines = _find("Life w/o You (Extended Mix)", spotify_title="Life")
        self.assertIsNone(result, lines)
        for sp in ("Life w/o You", "Life Without You"):
            with self.subTest(sp=sp):
                result, _, lines = _find("Life w/o You (Extended Mix)", spotify_title=sp)
                self.assertIsNotNone(result, lines)


class KatalogNummerTests(unittest.TestCase):
    """bandcamp.py:241-244 (_NOISE_BRACKET_RE), Nachtrag vom
    02.12.2026. Ursache: eine Katalognummer mit Buchstaben-Suffix
    ('(HNR042D)') galt nicht als Zusatz ohne Aussage, hiess 'Titel passt
    nicht' und fiel still in die Skip-Liste."""

    def test_katalognummer_mit_suffix_ist_unvollstaendig(self):
        for h2 in ("Kick Back (HNR042D)", "Kick Back [HN-042]"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertIsNone(result, lines)
                self.assertTrue(errored, lines)

    def test_wort_mit_zahl_bleibt_sauber_abgelehnt(self):
        """Gegenpruefung 02.12.2026 (bandcamp.py:256). Ursache: ohne
        Ruecksicht auf Gross-/Kleinschreibung galt jedes Wort mit Zahl
        ('(Area51)', '(Ep12)') als Katalognummer — statt sauber abgelehnt zu
        werden, blieb der Track bei jedem Lauf unvollstaendig."""
        for h2 in ("Kick Back (Area51)", "Kick Back (Ep12)", "Kick Back (Rave-99)", "Kick Back (hn042)"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertIsNone(result, lines)
                self.assertFalse(errored, lines)


class LabelPraefixKappungTests(_Kappung):
    """bandcamp.py:404-411 (prefix_own) mit :424-427 (cut_fitting), Nachtrag
    vom 02.12.2026. Ursache: ein Label-Link mit vorangestelltem
    Artist zaehlte nur noch mit passendem Rest-Slug als eigener Link; passte
    der Rest nicht ('...-kick-back-w-someone-extended-mix',
    '...-extended-mix-hn042'), fiel er hinter 14 fremden still weg
    (errored=False) — in die Skip-Liste."""

    def test_abgeschnittener_label_link_mit_artist_vorn_ist_unvollstaendig(self):
        for slug in ("amazingblaze-kick-back-w-someone-extended-mix", "amazingblaze-kick-back-extended-mix-hn042"):
            with self.subTest(slug=slug):
                urls = FOREIGN + [f"https://somelabel.bandcamp.com/track/{slug}"]
                result, errored, calls = self._run(urls, "Amazingblaze", "Kick Back", 200)
                self.assertTrue(result is not None or errored, calls)

    def test_kurzer_artist_name_vorn_zaehlt_nicht(self):
        """Kurze Namen ('Kick', 'X', 'DJ') treffen als Praefix zufaellig: sie
        machen die Suche nicht unvollstaendig (Gegenpruefung 02.12.2026)."""
        urls = [f"https://f{i}.bandcamp.com/track/kick-drum-{i}" for i in range(20)]
        result, errored, _ = self._run(urls, "Kick", "Back", 200)
        self.assertIsNone(result)
        self.assertFalse(errored)


class GrosserKatalogTests(_Kappung):
    """bandcamp.py:435-448 (artist_link, rank, cut_fitting),
    Gegenpruefung 02.12.2026. Ursache: als Titelwort zaehlte jedes Wort
    ausser the/a/an/and/n — 'to', 'me', 'you' traegt in einem grossen
    Katalog fast jeder Track; mehr als 14 eigene Links machten die Suche bei
    jedem Lauf unvollstaendig. Dazu pruefte die Reihung eigene Links OHNE
    Titelwort vor denen MIT."""

    OTHER = ["in-my-mind", "all-of-me", "into-the-void", "on-my-own", "out-of-time", "rise-up", "the-end",
             "one-more-night", "fire-inside", "lost-in-space", "no-return", "wake-up", "hold-on", "let-go"]

    def _own(self, slugs):
        return [f"https://hardvision.bandcamp.com/track/{s}" for s in slugs]

    def _parse_other(self):
        return {"title": "Something Else", "artist": None, "track_artist": "Hardvision",
                "page_artist": "Hardvision", "length": 400, "mix": None}

    def test_kurzwoerter_machen_die_suche_nicht_unvollstaendig(self):
        urls = self._own(self.OTHER + ["close-to-me", "love-to-hate", "burn-for-you", "dance-with-me"])
        bc = BandcampSearch()
        with mock.patch.object(bc, "_search", return_value=urls), \
                mock.patch.object(bc, "_parse_page", return_value=dict(self._parse_other(), length_unreadable=False)):
            result = bc.find_upgrade("Hardvision", "Back To You", 200)
        self.assertIsNone(result)
        self.assertFalse(bc.errored)

    def test_eigene_links_mit_titelwort_werden_vor_den_uebrigen_geprueft(self):
        late = ["way-back-home", "back-again"]
        urls = self._own(self.OTHER + late)
        calls = []
        bc = BandcampSearch()

        def parse(u):
            calls.append(u)
            return dict(self._parse_other(), length_unreadable=False)
        with mock.patch.object(bc, "_search", return_value=urls), \
                mock.patch.object(bc, "_parse_page", side_effect=parse):
            result = bc.find_upgrade("Hardvision", "Back To You", 200)
        self.assertIsNone(result)
        self.assertEqual(calls[:2], self._own(late))
        self.assertFalse(bc.errored)
