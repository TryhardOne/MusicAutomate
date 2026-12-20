"""Bandcamp: Suchtreffer mit anderem Titel werden am Trefferkopf aussortiert
(02.12.2026).

Gemessen am 02.12.2026 (Echtlauf "Mansy - Na Na Na"): die Suchseite nennt 12
Tracks, EINER traegt den gesuchten Titel — geoeffnet wurden alle 12
Track-Seiten (15 Abrufe, 79 s), elf davon nur fuer "Titel passt nicht". Der
Trefferkopf der Suchseite ist die Ueberschrift der Track-Seite; auf
Label-Seiten stellt die Track-Seite "Artist - " voran, der Trefferkopf nicht
(gemessen 02.12.2026). Wer am Trefferkopf an der Titelpruefung scheitert,
scheitert auch auf der Seite."""

import json
import pathlib
import unittest
from unittest import mock
from urllib.parse import quote_plus

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.utils import clean_base_title, normalize
from tests import test_bandcamp_search_blocked as base
from tests.test_audit_bandcamp_seite import _find

FIXTURE = json.loads(
    (pathlib.Path(__file__).parent / "fixtures" / "bandcamp" / "suche_mansy_na_na_na.json").read_text(encoding="utf-8"))
MANSY_SEARCH = "https://bandcamp.com/search?q=Mansy+na+na+na"
MANSY_TRACK = "https://uaouk.bandcamp.com/track/na-na-na-extended-mix"


class _HeadDriver(base.FakeDriver):
    """Wie FakeDriver, die Anker tragen aber den sichtbaren Text der echten
    Suchseite: anchors = [(href, text), ...]."""

    def find_elements(self, by, selector):
        out = []
        for href, text in self._page.get("anchors", []):
            a = mock.Mock()
            a.get_attribute.return_value = href
            a.text = text
            out.append(a)
        return out


def _three(url, heading):
    """Die drei Anker eines Treffers: Bild, Trefferkopf, URL."""
    return [(url, ""), (url, heading), (url, url)]


class TrefferkopfTests(base._Case):
    def _run(self, anchors, artist, title, sp_len, page):
        """find_upgrade gegen eine Suchseite mit `anchors`; jede Track-Seite
        liefert `page`. Gibt (Ergebnis, errored, geoeffnete Seiten) zurueck."""
        query = quote_plus(f"{artist} {normalize(clean_base_title(title))}")
        driver = _HeadDriver({f"https://bandcamp.com/search?q={query}": {"status": 200, "title": "Search", "anchors": anchors}})
        self._patched(driver)
        bc = self._search()
        opened = []

        def parse(u):
            opened.append(u)
            return dict(page, length_unreadable=False)
        with mock.patch.object(bc, "_parse_page", side_effect=parse):
            result = bc.find_upgrade(artist, title, sp_len)
        return result, bc.errored, opened

    def test_suche_merkt_sich_den_trefferkopf(self):
        driver = _HeadDriver({MANSY_SEARCH: {"status": 200, "title": "Search", "anchors": FIXTURE["anchors"]}})
        self._patched(driver)
        bc = self._search()
        links = bc._search("Mansy", "na na na")
        self.assertEqual(len(links), 12)
        self.assertEqual(links[0], MANSY_TRACK)
        self.assertEqual(bc._search_headings[MANSY_TRACK], "Na Na Na - Extended Mix")
        self.assertEqual(len(bc._search_headings), 12)

    def test_nur_der_treffer_mit_passendem_titel_wird_geoeffnet(self):
        """bandcamp.py:find_upgrade. Root-Cause: die Suchseite liefert
        jeden Track, der ein Wort der Abfrage traegt; geprueft wurde jeder auf
        seiner eigenen Seite. Echte Suchseite vom 02.12.2026: 12 Treffer, einer
        passt."""
        page = {"title": "Na Na Na - Extended Mix", "artist": None, "track_artist": "Mansy",
                "page_artist": "UAO UK", "length": 341, "mix": None}
        result, errored, opened = self._run(FIXTURE["anchors"], "Mansy", "Na Na Na", 341, page)
        self.assertEqual(opened, [MANSY_TRACK])
        self.assertIsNone(result)
        self.assertFalse(errored)
        self.assertTrue(any("11" in line and "Suchtreffer" in line for line in self.lines), self.lines)

    def test_passender_treffer_bleibt_ein_fund(self):
        page = {"title": "Na Na Na - Extended Mix", "artist": None, "track_artist": "Mansy",
                "page_artist": "UAO UK", "length": 341, "mix": None}
        result, errored, opened = self._run(FIXTURE["anchors"], "Mansy", "Na Na Na", 190, page)
        self.assertEqual(result, (MANSY_TRACK, 341))
        self.assertEqual(opened, [MANSY_TRACK])

    def test_treffer_ohne_trefferkopf_bleibt_kandidat(self):
        """Fehlt der Text (Seite anders aufgebaut, Element nicht sichtbar),
        wird nichts aussortiert — lieber eine Seite zu viel oeffnen."""
        urls = [f"https://f{i}.bandcamp.com/track/irgendwas-{i}" for i in range(3)]
        anchors = [(u, "") for u in urls] + [(u, u) for u in urls]
        page = {"title": "Irgendwas", "artist": None, "track_artist": "Other", "page_artist": "Other",
                "length": 400, "mix": None}
        result, errored, opened = self._run(anchors, "Mansy", "Na Na Na", 190, page)
        self.assertEqual(sorted(opened), sorted(urls))

    def test_trefferkopf_einer_label_seite_mit_artist_davor(self):
        url = "https://somelabel.bandcamp.com/track/mansy-na-na-na-extended-mix"
        page = {"title": "Na Na Na", "artist": "Mansy", "track_artist": "Mansy", "page_artist": "Some Label",
                "length": 341, "mix": "Extended Mix"}
        result, _, opened = self._run(_three(url, "Mansy - Na Na Na (Extended Mix)"), "Mansy", "Na Na Na", 190, page)
        self.assertEqual(result, (url, 341))

    def test_trefferkopf_einer_label_seite_ohne_artist_davor(self):
        """Echte Seiten vom 02.12.2026: der Trefferkopf heisst 'Mass
        control(Extended Mix)', die Track-Seite 'Art of Fighters - Mass
        control(Extended Mix)'. Der Vorfilter prueft deshalb auch den
        ungetrennten Trefferkopf."""
        url = "https://kortarow-gabber.bandcamp.com/track/mass-control-extended-mix"
        page = {"title": "Mass control", "artist": "Art of Fighters", "track_artist": "Art of Fighters",
                "page_artist": "Kortarow Gabber", "length": 216, "mix": "Extended Mix"}
        result, _, opened = self._run(_three(url, "Mass control(Extended Mix)"), "Art of Fighters", "Mass Control", 170, page)
        self.assertEqual(result, (url, 216))

    def test_nicht_lesbarer_ankertext_laesst_die_suche_nicht_scheitern(self):
        """Gegenpruefung 02.12.2026 (bandcamp.py:703). Ursache: wirft das
        Lesen des Ankertexts (veraltetes Element), scheiterte die ganze Suche
        mit errored — fuer ein Merkmal, das nur Abrufe sparen soll. Der Link
        bleibt dann ohne Trefferkopf und wird nicht gefiltert."""
        url = "https://x.bandcamp.com/track/kick-back"

        class Stale(base.FakeDriver):
            def find_elements(self, by, selector):
                a = mock.Mock()
                a.get_attribute.return_value = url
                type(a).text = mock.PropertyMock(side_effect=RuntimeError("stale element reference"))
                return [a]
        driver = Stale({base.SEARCH_URL: {"status": 200, "title": "Search"}})
        self._patched(driver)
        bc = self._search()
        self.assertEqual(bc._search("Amazingblaze", "kick back"), [url])
        self.assertFalse(bc.errored)
        self.assertEqual(bc._search_headings, {})

    def test_zusatz_ohne_aussage_im_trefferkopf_bleibt_unvollstaendig(self):
        """Ein Trefferkopf, der nur ohne Werbe-/Katalog-Klammer passt, wird
        nicht aussortiert: die Seite entscheidet (kein Fund, aber
        unvollstaendig statt still in die Skip-Liste)."""
        url = "https://uaouk.bandcamp.com/track/na-na-na-2"
        page = {"title": "Na Na Na", "artist": None, "track_artist": "Mansy", "page_artist": "UAO UK",
                "length": 341, "mix": "Out Now"}
        result, errored, opened = self._run(_three(url, "Na Na Na (Out Now)"), "Mansy", "Na Na Na", 190, page)
        self.assertEqual(opened, [url])
        self.assertIsNone(result)
        self.assertTrue(errored)

    def test_aussortierte_treffer_machen_die_suche_nicht_unvollstaendig(self):
        anchors = []
        for i in range(20):
            anchors += _three(f"https://f{i}.bandcamp.com/track/na-ponta-{i}", f"Na Ponta Da Agulha {i}")
        result, errored, opened = self._run(anchors, "Mansy", "Na Na Na", 190, {})
        self.assertEqual(opened, [])
        self.assertIsNone(result)
        self.assertFalse(errored)


class GleichwertigkeitTests(unittest.TestCase):
    """Der Vorfilter darf nichts aussortieren, was die Track-Seite angenommen
    oder als unvollstaendig gewertet haette: dieselbe Zerlegung
    (_split_heading) und dieselbe Titelpruefung wie in find_upgrade."""

    SP = normalize(clean_base_title("Kick Back"))

    def test_was_die_seite_annimmt_oder_offen_laesst_bleibt_kandidat(self):
        for h2 in ("Kick Back", "Kick Back (Extended Mix)", "Kick Back - Extended Mix", "Kick Back (Original Mix)",
                   "Kick Back (Free Download)", "Kick Back (feat. Someone (UK)) (Extended Mix)",
                   "Amazingblaze - Kick Back (Extended Mix)", "Amazingblaze - Kick Back", "Kick Back (Extended)",
                   "Kick Back (HNR042D)", "Kick Back (Official Audio)", "Kick Back (Extended Mix) (Out Now)",
                   "Kick Back w/ Someone (Extended Mix)",
                   "Kick Back – Extended Mix", "Kick Back [FREE DL]"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertTrue(result is not None or errored, lines)    # Vorbedingung des Tests
                self.assertTrue(BandcampSearch._heading_may_fit(self.SP, h2))

    def test_anderer_titel_wird_aussortiert_und_haette_auch_die_seite_nicht_bestanden(self):
        for h2 in ("Kick Back (Uptempo)", "Kick Back Forever", "Kick It Back", "Other Song", "Kick Back (Kicks Only)",
                   "Someone - Other Song (Extended Mix)", "Kick Back 2", "Kick Back (feat. Someone) (Uptempo)",
                   "E-Class (feat. Peter McNa$ty, Yaw Amp)", "NA PONTA DA AGULHA #046 - Parte 4",
                   "Kick Back (feat. A (B (C))) (Uptempo)"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertIsNone(result, lines)
                self.assertFalse(errored, lines)
                self.assertFalse(BandcampSearch._heading_may_fit(self.SP, h2))

    def test_seite_und_vorfilter_zerlegen_die_ueberschrift_gleich(self):
        for h2, want in (("Kick Back (Extended Mix)", (None, "Kick Back", "Extended Mix")),
                         ("Amazingblaze - Kick Back (Extended Mix)", ("Amazingblaze", "Kick Back", "Extended Mix")),
                         ("Kick Back - Extended Mix", (None, "Kick Back - Extended Mix", None)),
                         ("Kick Back", (None, "Kick Back", None))):
            with self.subTest(h2=h2):
                self.assertEqual(BandcampSearch._split_heading(h2), want)
