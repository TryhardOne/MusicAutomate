"""Bandcamp: Fehler aus dem Audit vom 04.12.2026 (Paket „Bandcamp“).

Anlass: Prüfung mit echten Suchläufen (04.12.2026); Belege: aufgezeichnete
Suchseiten und Rohausgaben der Prüfung (nicht im Repo).

Die Browser-Attrappe verhält sich wie gemessen (01.12.2026): ein frischer
Firefox bekommt auf bandcamp.com/search die Zwischenseite, bis er im SELBEN
Browser eine <name>.bandcamp.com/music geladen hat (Cookie)."""

import threading
import unittest
from unittest import mock
from urllib.parse import quote_plus

from musicautomate.shops import utils as shop_utils
from musicautomate.shops.bandcamp import BandcampSearch
from tests import test_bandcamp_search_blocked as base
from tests.test_audit_bandcamp_seite import _find

SEARCH = "https://bandcamp.com/search?q="


def _q(artist, title):
    return SEARCH + quote_plus(f"{artist} {title}")


def _three(url, heading):
    """Die drei Anker eines Treffers der Suchseite: Bild, Trefferkopf, URL."""
    return [(url, ""), (url, heading), (url, url)]


class _Browser(base.FakeDriver):
    """Ein Firefox wie gemessen: die Suchseite zeigt die Zwischenseite, bis in
    diesem Browser eine Artist-Seite (/music) geladen wurde. Anker als
    (href, sichtbarer Text) oder nur href."""

    def __init__(self, pages):
        super().__init__(pages)
        self.cookie = False

    def get(self, url):
        super().get(url)
        if url.endswith(".bandcamp.com/music"):
            self.cookie = True
        if url.startswith(SEARCH) and not self.cookie:
            self._page = base.CHALLENGE

    def find_elements(self, by, selector):
        out = []
        for item in self._page.get("anchors", []):
            href, text = item if isinstance(item, tuple) else (item, None)
            a = mock.Mock()
            a.get_attribute.return_value = href
            a.text = text
            out.append(a)
        return out


class _Lauf(base._Case):
    """Mehrere Tracks in EINEM Finder-Lauf; jeder Track bekommt (wie im
    Finder) eine neue BandcampSearch, jeder Browser-Start einen neuen
    _Browser über dieselben Seiten."""

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, BandcampSearch, "_search_blocked_pool", None)
        self.addCleanup(setattr, BandcampSearch, "_search_blocked_reason", None)
        BandcampSearch._search_blocked_pool = None
        BandcampSearch._search_blocked_reason = None
        self.browsers = []

    def _browsers(self, pages):
        self._patched(None)

        def make(*_a, **_k):
            d = _Browser(pages)
            self.browsers.append(d)
            return d
        self.factory.side_effect = make

    def _track(self, artist, title, sp_len, pages_by_url=None, all_artists=None):
        """find_upgrade für einen Track; Track-Seiten aus pages_by_url (sonst
        Fehler). Gibt (Ergebnis, errored, geöffnete Seiten, Log)."""
        lines = []
        bc = BandcampSearch(log=lines.append)
        opened = []

        def parse(u):
            opened.append(u)
            return dict((pages_by_url or {})[u], length_unreadable=False)
        with mock.patch.object(bc, "_parse_page", side_effect=parse):
            result = bc.find_upgrade(artist, title, sp_len, all_artists=all_artists or [artist])
        return result, bc.errored, opened, lines

    def _visits(self, prefix):
        return [u for d in self.browsers for u in d.visited if u.startswith(prefix)]


# ---------------------------------------------------------------------------
# BC-02 / BC-08 / übersehen [bandcamp]
# ---------------------------------------------------------------------------

VEENA_SEARCH = _q("VEENA", "hardcore sound")
VEENA_LABEL = "https://interdark.bandcamp.com/track/hardcore-sound-extended-mix"
VEENA_PAGE = {"title": "Hardcore Sound", "artist": None, "track_artist": "VEENA",
              "page_artist": "INTERDARK", "length": 185, "mix": "Extended Mix"}


class SperreNachHttpFehlerTests(_Lauf):
    """BC-02, bandcamp.py:_search/find_upgrade.
    Anlass: ein einzelnes HTTP 403/429/5xx der Suchseite sperrt sie für den
    ganzen Lauf (getestete Entscheidung, bleibt). Ursache des Fehlers: die
    Folge-Tracks liefen danach über den Ersatzweg und galten ohne Fund als
    VOLLSTÄNDIG gesucht — der Label-Treffer von „VEENA - Hardcore Sound“
    (E01, nur über die Suchseite auf interdark.bandcamp.com) landete still auf
    der Skip-Liste. Absicht (schmale Variante): Sperre
    behalten, Folge-Tracks ohne Fund sind unvollständig (errored), solange die
    Sperre aus einem HTTP-Fehler stammt."""

    def _pages(self, **extra):
        pages = {
            _q("Angerfist", "raise and revolt"): {"status": 500, "title": "Bandcamp"},
            VEENA_SEARCH: {"status": 200, "title": "Search: VEENA hardcore sound | Bandcamp",
                           "anchors": _three(VEENA_LABEL, "Hardcore Sound (Extended Mix)")},
        }
        pages.update(extra)
        return pages

    def test_folgetrack_ohne_fund_ist_unvollstaendig(self):
        self._browsers(self._pages())
        r1, err1, _, _ = self._track("Angerfist", "Raise and Revolt", 200)
        self.assertIsNone(r1)
        self.assertTrue(err1)
        self.assertTrue(BandcampSearch._search_blocked, "Sperre für den Lauf bleibt (README, Audit 30.11.)")
        r2, err2, opened, lines = self._track("VEENA", "Hardcore Sound", 139, {VEENA_LABEL: VEENA_PAGE})
        self.assertIsNone(r2)
        self.assertEqual(self._visits(VEENA_SEARCH), [], "Suchseite bleibt im Lauf gesperrt")
        self.assertTrue(err2, lines)

    def test_folgetrack_mit_fund_im_ersatzweg_bleibt_ein_fund(self):
        """Gegenprobe: findet der Ersatzweg die längere Fassung, gilt sie."""
        own = "https://veena.bandcamp.com/track/hardcore-sound-extended-mix"
        self._browsers(self._pages(**{"https://veena.bandcamp.com/music": {
            "status": 200, "title": "Music | VEENA", "links": [(own, "Hardcore Sound (Extended Mix)", "track")]}}))
        self._track("Angerfist", "Raise and Revolt", 200)
        page = dict(VEENA_PAGE, page_artist="VEENA")
        result, _err, _, _ = self._track("VEENA", "Hardcore Sound", 139, {own: page})
        self.assertEqual(result, (own, 185))

    def test_captcha_sperre_bleibt_bekannte_entscheidung(self):
        """Gegenprobe (bekannte Entscheidung): bleibt die Zwischenseite auch
        nach dem Vorab-Besuch, sperrt sie den Lauf, und der Ersatzweg ohne
        Fund zählt als vollständig."""
        self._browsers({_q("Angerfist", "raise and revolt"): base.CHALLENGE, VEENA_SEARCH: base.CHALLENGE})
        r1, err1, _, _ = self._track("Angerfist", "Raise and Revolt", 200)
        self.assertTrue(BandcampSearch._search_blocked)
        self.assertFalse(err1)
        r2, err2, _, _ = self._track("VEENA", "Hardcore Sound", 139)
        self.assertIsNone(r2)
        self.assertFalse(err2)

    def test_neuer_lauf_hebt_die_http_sperre(self):
        self._browsers(self._pages())
        self._track("Angerfist", "Raise and Revolt", 200)
        with mock.patch.object(shop_utils, "_DRIVER_SEMAPHORE", threading.BoundedSemaphore(2)):
            result, err, opened, _ = self._track("VEENA", "Hardcore Sound", 139, {VEENA_LABEL: VEENA_PAGE})
        self.assertEqual(result, (VEENA_LABEL, 185))
        self.assertFalse(err)

    def test_logtext_nennt_den_http_fehler_nicht_captcha(self):
        """BC-08, bandcamp.py:find_upgrade. Anlass: nach HTTP 500
        meldete das Log „Suchseite gesperrt (Captcha)“. Ursache: fester Text
        ohne die Ursache der Sperre. Absicht: die echte Ursache nennen."""
        self._browsers(self._pages())
        _, _, _, first = self._track("Angerfist", "Raise and Revolt", 200)
        _, _, _, second = self._track("VEENA", "Hardcore Sound", 139, {VEENA_LABEL: VEENA_PAGE})
        for lines in (first, second):
            joined = "\n".join(lines)
            self.assertNotIn("Captcha", joined)
            self.assertIn("HTTP", joined)


class ArtistOhneSlugTests(_Lauf):
    """Nachtrag (zu BC-02/BC-06), bandcamp.py:_search.
    Anlass: Artist ohne Bandcamp-Slug ('東京', 'Мастер', '+') -> kein Vorab-
    Besuch möglich -> frischer Browser sieht sicher die Zwischenseite ->
    _block_search() sperrte die Suche für den RESTLICHEN Lauf; danach galt
    z. B. 'Dr. Peacock - Trip To Holland' (Label-Treffer) als vollständig ohne
    Fund (Rohausgabe der Gegenprobe). Ursache: die Zwischenseite ohne Vorab-Besuch
    ist kein Beleg für eine Sperre. Absicht: nur dieser Track nimmt den
    Ersatzweg; ohne Fund ist er unvollständig (er konnte nicht richtig
    suchen), der Lauf bleibt ungesperrt."""

    LABEL = "https://somelabel.bandcamp.com/track/trip-to-holland-extended-mix"

    def _pages(self):
        return {_q("Dr. Peacock", "trip to holland"): {
            "status": 200, "title": "Search", "anchors": _three(self.LABEL, "Trip To Holland (Extended Mix)")}}

    def test_artist_ohne_slug_sperrt_den_lauf_nicht(self):
        self._browsers(self._pages())
        page = {"title": "Trip To Holland", "artist": None, "track_artist": "Dr. Peacock",
                "page_artist": "Some Label", "length": 300, "mix": "Extended Mix"}
        r1, err1, _, lines = self._track("東京", "Kick", 180)
        self.assertIsNone(r1)
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertTrue(err1, lines)
        r2, err2, _, _ = self._track("Dr. Peacock", "Trip To Holland", 180, {self.LABEL: page})
        self.assertEqual(r2, (self.LABEL, 300))
        self.assertFalse(err2)


# ---------------------------------------------------------------------------
# BC-06
# ---------------------------------------------------------------------------

class VorabBesuchZuerstTests(_Lauf):
    """BC-06 (Leistung), bandcamp.py:_search. Anlass: in 37 von 37
    echten Läufen war der erste Abruf die Zwischenseite (+5 s, ein Abruf mehr
    auf die gesperrte Seite; K13: SEL search, warpbrothers/music, search).
    Ursache: erst Suche, dann Vorab-Besuch. Absicht: Vorab-Besuch zuerst,
    dann EINE Suche; Erkennung von Sperre und Ersatzweg unverändert."""

    def test_k13_erst_artist_seite_dann_eine_suche(self):
        search = _q("Warp Brothers", "phatt bass")
        hit = "https://warpbrothers.bandcamp.com/track/phatt-bass"
        self._browsers({search: {"status": 200, "title": "Search", "anchors": _three(hit, "Phatt Bass")}})
        bc = BandcampSearch(log=self.lines.append)
        self.assertEqual(bc._search("Warp Brothers", "phatt bass"), [hit])
        self.assertEqual(self.browsers[0].visited, ["https://warpbrothers.bandcamp.com/music", search])
        self.assertEqual(len(self.browsers), 1)
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertFalse(bc.errored)


# ---------------------------------------------------------------------------
# BC-05
# ---------------------------------------------------------------------------

K13_SEARCH = _q("Warp Brothers", "phatt bass")
K13_REMIXES = [
    ("https://djchoppa.bandcamp.com/track/warp-brothers-phatt-bass-mr-smith-remix",
     "Warp Brothers - Phatt Bass (Mr Smith Remix)", "Mr Smith Remix", 307),
    ("https://bluetunesrecords.bandcamp.com/track/phatt-bass-sabretooth-remix",
     "Phatt Bass (Sabretooth Remix)", "Sabretooth Remix", 438),
    ("https://bluetunesrecords.bandcamp.com/track/phatt-bass-red-sun-shade-remix",
     "Phatt Bass (Red Sun Shade Remix)", "Red Sun Shade Remix", 363),
    ("https://bluetunesrecords.bandcamp.com/track/phatt-bass-red-sun-shade-remix-2",
     "Warp Brothers - Phatt Bass (Red Sun Shade Remix)", "Red Sun Shade Remix", 363),
]


def _remix_pages():
    return {u: {"title": "Phatt Bass", "artist": "Warp Brothers", "track_artist": "Warp Brothers",
                "page_artist": "Blue Tunes Records", "length": ln, "mix": mix}
            for u, _h, mix, ln in K13_REMIXES}


class RemixAmTrefferkopfTests(_Lauf):
    """BC-05 (Leistung), bandcamp.py:find_upgrade (Vorfilter der
    Suchtreffer). Anlass: K13 'Warp Brothers, Flymeon - Phatt Bass - Extended
    Mix' öffnete vier Remix-Seiten (Mr Smith, Sabretooth, Red Sun Shade ×2),
    jede verworfen mit „Remix-Identität passt nicht“ (39,7 s, 7 Abrufe);
    ebenso E07, E08. Ursache: der Vorfilter prüft nur den Titel. Absicht:
    dieselbe Remix-Prüfung wie auf der Seite schon am ZERLEGTEN Trefferkopf."""

    def _anchors(self, extra=()):
        anchors = []
        for u, heading, _mix, _ln in K13_REMIXES:
            anchors += _three(u, heading)
        for u, heading in extra:
            anchors += _three(u, heading)
        return anchors

    def test_k13_remixe_werden_nicht_geoeffnet(self):
        self._browsers({K13_SEARCH: {"status": 200, "title": "Search", "anchors": self._anchors()}})
        result, err, opened, lines = self._track("Warp Brothers", "Phatt Bass - Extended Mix", 274,
                                                 _remix_pages(), all_artists=["Warp Brothers", "Flymeon"])
        self.assertIsNone(result)
        self.assertFalse(err)
        self.assertEqual(opened, [], lines)

    def test_e07_original_gegen_remixe(self):
        self._browsers({K13_SEARCH: {"status": 200, "title": "Search", "anchors": self._anchors()}})
        result, err, opened, lines = self._track("Warp Brothers", "Phatt Bass", 188,
                                                 _remix_pages(), all_artists=["Warp Brothers", "Flymeon"])
        self.assertIsNone(result)
        self.assertFalse(err)
        self.assertEqual(opened, [], lines)

    def test_e08_flip_und_remix_werden_nicht_geoeffnet(self):
        search = _q("Space Laces", "dominate")
        flip = "https://krimepunishment.bandcamp.com/track/space-laces-dominate-k-p-flip"
        remix = "https://a-parofficial.bandcamp.com/track/space-laces-dominate-a-par-remix"
        anchors = _three(flip, "Space Laces - Dominate (K&P Flip)") + _three(remix, "Space Laces - Dominate (A-Par Remix)")
        self._browsers({search: {"status": 200, "title": "Search", "anchors": anchors}})
        pages = {flip: {"title": "Dominate", "artist": "Space Laces", "track_artist": "Krime & Punishment",
                        "page_artist": "Krime&Punishment", "length": 198, "mix": "K&P Flip"},
                 remix: {"title": "DOMINATE", "artist": "SPACE LACES", "track_artist": "A-Par",
                         "page_artist": "A-Par", "length": 158, "mix": "A-Par Remix"}}
        result, err, opened, lines = self._track("Space Laces", "Dominate", 234, pages)
        self.assertIsNone(result)
        self.assertEqual(opened, [], lines)

    def test_gegenprobe_extended_neben_remixen_wird_gefunden(self):
        ext = "https://warpbrothers.bandcamp.com/track/phatt-bass-extended-mix"
        self._browsers({K13_SEARCH: {"status": 200, "title": "Search",
                                     "anchors": self._anchors([(ext, "Phatt Bass (Extended Mix)")])}})
        pages = _remix_pages()
        pages[ext] = {"title": "Phatt Bass", "artist": None, "track_artist": "Warp Brothers",
                      "page_artist": "Warp Brothers", "length": 360, "mix": "Extended Mix"}
        result, _err, opened, lines = self._track("Warp Brothers", "Phatt Bass", 188, pages,
                                                  all_artists=["Warp Brothers", "Flymeon"])
        self.assertEqual(result, (ext, 360))
        self.assertEqual(opened, [ext], lines)

    def test_gegenprobe_gesuchter_remix_bleibt_kandidat(self):
        """K17-Form: gesucht ist ein Remix — sein Trefferkopf (auch mit
        Extended dahinter) wird geöffnet, ein fremder Remix nicht."""
        search = _q("Dr. Peacock", "trip to valhalla noxiouz & satirized remix")
        own = "https://drpeacock.bandcamp.com/track/trip-to-valhalla-noxiouz-satirized-remix-extended-mix"
        other = "https://drpeacock.bandcamp.com/track/trip-to-valhalla-someone-remix"
        anchors = (_three(own, "Trip To Valhalla (Noxiouz & Satirized Remix) (Extended Mix)")
                   + _three(other, "Trip To Valhalla (Someone Remix)"))
        self._browsers({search: {"status": 200, "title": "Search", "anchors": anchors}})
        pages = {own: {"title": "Trip To Valhalla (Noxiouz & Satirized Remix)", "artist": None,
                       "track_artist": "Dr. Peacock", "page_artist": "Dr. Peacock", "length": 260,
                       "mix": "Extended Mix"},
                 other: {"title": "Trip To Valhalla", "artist": None, "track_artist": "Dr. Peacock",
                         "page_artist": "Dr. Peacock", "length": 300, "mix": "Someone Remix"}}
        result, _err, opened, lines = self._track(
            "Dr. Peacock", "Trip to Valhalla - Noxiouz & Satirized Remix", 167, pages,
            all_artists=["Dr. Peacock", "Noxiouz", "Satirized"])
        self.assertEqual(result, (own, 260))
        self.assertEqual(opened, [own], lines)


class RemixVorfilterGleichwertigTests(unittest.TestCase):
    """BC-05, Regel: der Remix-Vorfilter darf nur
    aussortieren, was auch die Seite verworfen hätte (gleiche Zerlegung,
    gleiche Prüfung), und muss den zerlegten Trefferkopf nehmen — ein
    Artist-Name mit Mix-Wort ('Remix Kid', 'Edit Crew') darf nichts kosten."""

    def test_was_der_vorfilter_aussortiert_verwirft_auch_die_seite(self):
        for sp_title, h2 in (("Kick Back", "Kick Back (Someone Remix)"),
                             ("Kick Back", "Amazingblaze - Kick Back (Someone Remix)"),
                             ("Kick Back", "Kick Back (Someone Flip)"),
                             ("Kick Back - Extended Mix", "Kick Back (Someone Remix) (Extended Mix)"),
                             ("Kick Back - Someone Remix", "Kick Back (Other Remix)"),
                             ("Kick Back - Someone Remix", "Kick Back (Extended Mix)")):
            with self.subTest(sp=sp_title, h2=h2):
                self.assertFalse(BandcampSearch._heading_remix_fits(sp_title, h2))
                result, errored, lines = _find(h2, spotify_title=sp_title)
                self.assertIsNone(result, lines)
                self.assertFalse(errored, lines)

    def test_was_die_seite_annimmt_bleibt_kandidat(self):
        for sp_title, h2, artist in (("Kick Back", "Kick Back (Extended Mix)", "Amazingblaze"),
                                     ("Kick Back", "Amazingblaze - Kick Back (Extended Mix)", "Amazingblaze"),
                                     ("Kick Back", "Remix Kid - Kick Back (Extended Mix)", "Remix Kid"),
                                     ("Kick Back", "Edit Crew - Kick Back (Extended Mix)", "Edit Crew"),
                                     ("Kick Back - Someone Remix", "Kick Back (Someone Remix) (Extended Mix)", "Amazingblaze"),
                                     ("Kick Back - Someone Remix", "Kick Back (Someone Extended Remix)", "Amazingblaze"),
                                     ("Kick Back - Radio Edit", "Kick Back (Original Mix)", "Amazingblaze")):
            with self.subTest(sp=sp_title, h2=h2):
                result, errored, lines = _find(h2, spotify_title=sp_title, spotify_len=100, artist=artist)
                self.assertTrue(result is not None or errored, lines)   # Vorbedingung
                self.assertTrue(BandcampSearch._heading_remix_fits(sp_title, h2))


# ---------------------------------------------------------------------------
# BC-01
# ---------------------------------------------------------------------------

class EigeneDomainTests(_Lauf):
    """BC-01, bandcamp.py:_search. Anlass: die Suchseite nennt auch
    Track-Seiten auf eigenen Domains von Artists/Labels (echt:
    'https://getmusic.teamsmileandnod.com/track/still-alive-in-me' bei
    'Tham still alive', aufgezeichnete Suchseite); _search nahm nur
    '.bandcamp.com/track/' — so ein Treffer fiel still weg, die Suche galt als
    vollständig. Absicht: Track-Links auf
    eigenen Domains nur MIT Trefferkopf annehmen, damit der Vorfilter sie
    beurteilt; jede Seite durchläuft danach die volle Prüfung."""

    def test_treffer_auf_eigener_domain_wird_gefunden(self):
        url = "https://music.somelabel.com/track/imaginary-extended-mix"
        self._browsers({_q("Brennan Heart", "imaginary"): {
            "status": 200, "title": "Search", "anchors": _three(url + "?from=search", "Imaginary (Extended Mix)")}})
        page = {"title": "Imaginary", "artist": None, "track_artist": "Brennan Heart",
                "page_artist": "Some Label", "length": 300, "mix": "Extended Mix"}
        result, err, opened, lines = self._track("Brennan Heart", "Imaginary", 200, {url: page})
        self.assertEqual(result, (url, 300), lines)
        self.assertFalse(err)

    def test_tham_fremder_titel_auf_eigener_domain_wird_nicht_geoeffnet(self):
        """Gegenprobe: der echte Treffer 'Still Alive in Me'
        auf eigener Domain ist ein anderer Titel -> nicht geöffnet und die
        Suche NICHT dauerhaft unvollständig."""
        custom = "https://getmusic.teamsmileandnod.com/track/still-alive-in-me"
        anchors = _three(custom, "Still Alive in Me")
        for u, h in (("https://aidancuffeartist.bandcamp.com/track/hi-team", "\"Hi Team\""),
                     ("https://lolgetpranked.bandcamp.com/track/big-yikes-for-the-whole-team",
                      "Big Yikes for the whole team"),
                     ("https://lamposts.bandcamp.com/track/dead-to-the-world-but-still-alive",
                      "Dead to the world, but still alive")):
            anchors += _three(u, h)
        self._browsers({_q("Tham", "still alive"): {"status": 200, "title": "Search", "anchors": anchors}})
        result, err, opened, lines = self._track("Tham", "Still Alive", 200, {})
        self.assertIsNone(result)
        self.assertFalse(err, lines)
        self.assertEqual(opened, [], lines)

    def test_fremder_artist_auf_eigener_domain_ist_kein_fund(self):
        url = "https://music.otherartist.com/track/imaginary-extended-mix"
        self._browsers({_q("Brennan Heart", "imaginary"): {
            "status": 200, "title": "Search", "anchors": _three(url, "Imaginary (Extended Mix)")}})
        page = {"title": "Imaginary", "artist": None, "track_artist": "Other Artist",
                "page_artist": "Other Artist", "length": 300, "mix": "Extended Mix"}
        result, _err, opened, _ = self._track("Brennan Heart", "Imaginary", 200, {url: page})
        self.assertIsNone(result)
        self.assertEqual(opened, [url])

    def test_eigene_domain_ohne_trefferkopf_und_andere_pfade_bleiben_draussen(self):
        bare = "https://music.somelabel.com/track/imaginary-extended-mix"
        album = "https://music.somelabel.com/album/imaginary"
        nav = "https://bandcamp.com/track/imaginary"
        anchors = [(bare, ""), (bare, bare), (album, "Imaginary"), (nav, "Imaginary"),
                   ("https://music.somelabel.com/track/imaginary/extra", "Imaginary")]
        self._browsers({_q("Brennan Heart", "imaginary"): {"status": 200, "title": "Search", "anchors": anchors}})
        bc = BandcampSearch(log=self.lines.append)
        self.assertEqual(bc._search("Brennan Heart", "imaginary"), [])



# ---------------------------------------------------------------------------
# Nachtraege (04.12.2026)
# ---------------------------------------------------------------------------

PEACOCK_LABEL = "https://somelabel.bandcamp.com/track/trip-to-holland-extended-mix"
PEACOCK_PAGE = {"title": "Trip To Holland", "artist": None, "track_artist": "Dr. Peacock",
                "page_artist": "Some Label", "length": 300, "mix": "Extended Mix"}


class _ErsterAbrufTimeout(dict):
    """Seiten, bei denen der erste Abruf von drpeacock.bandcamp.com/music
    per Timeout scheitert (Vorab-Besuch im ersten Browser)."""

    URL = "https://drpeacock.bandcamp.com/music"

    def __init__(self, *a):
        super().__init__(*a)
        self.n = 0

    def get(self, url, default=None):
        if url == self.URL:
            self.n += 1
            if self.n == 1:
                return TimeoutError("timeout")
        return super().get(url, default)


class LogtextOhneLaufsperreTests(_Lauf):
    """BC-08, Nachtrag, bandcamp.py:find_upgrade. Anlass
    (Fall '東京 - Kick'): nach „Artist ohne Bandcamp-Adresse … nur für
    diesen Track“ folgte „Suchseite gesperrt (Captcha)“, obwohl die Suche
    NICHT gesperrt war; ebenso beim zweiten Browser ohne Cookie. Ursache: der
    Logtext unterschied nur „HTTP-Sperre“ und „alles andere“. Absicht: ohne
    Laufsperre keine Zeile „gesperrt“; die Zeile aus _search nennt den Grund."""

    def test_artist_ohne_slug_meldet_keine_sperre(self):
        self._browsers({})
        _, _, _, lines = self._track("東京", "Kick", 180)
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertFalse(any("gesperrt" in l for l in lines), lines)
        self.assertTrue(any("Artist ohne Bandcamp-Adresse" in l for l in lines), lines)

    def test_zweiter_browser_meldet_keine_sperre(self):
        self._browsers(_ErsterAbrufTimeout({_q("Dr. Peacock", "trip to holland"): {
            "status": 200, "title": "S", "anchors": _three(PEACOCK_LABEL, "Trip To Holland (Extended Mix)")}}))
        _, _, _, lines = self._track("Dr. Peacock", "Trip To Holland", 180, {})
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertFalse(any("gesperrt" in l for l in lines), lines)
        self.assertTrue(any("im neuen Browser Captcha" in l for l in lines), lines)

    def test_gegenprobe_echte_captcha_sperre_meldet_sie(self):
        self._browsers({_q("Angerfist", "raise and revolt"): base.CHALLENGE})
        _, _, _, lines = self._track("Angerfist", "Raise and Revolt", 200)
        self.assertTrue(BandcampSearch._search_blocked)
        self.assertIn("Bandcamp: Suchseite gesperrt (Captcha) -> suche über Artist-Seite und DuckDuckGo", lines)


class ZweiterBrowserOhneFundTests(_Lauf):
    """Gegenprobe zur README (04.12.2026, README.md:80): beim
    zweiten Browser ohne Cookie nimmt nur dieser Track den Ersatzweg; ohne
    Fund bleibt er vollständig (Entscheidung vom 01.12.2026),
    unvollständig ist nur der Artist ohne Bandcamp-Adresse."""

    def test_zweiter_browser_ohne_fund_bleibt_vollstaendig(self):
        self._browsers(_ErsterAbrufTimeout({_q("Dr. Peacock", "trip to holland"): {
            "status": 200, "title": "S", "anchors": _three(PEACOCK_LABEL, "Trip To Holland (Extended Mix)")}}))
        result, err, _, lines = self._track("Dr. Peacock", "Trip To Holland", 180, {})
        self.assertIsNone(result)
        self.assertFalse(err, lines)
        self.assertFalse(BandcampSearch._search_blocked)


class CollabVorabBesuchTests(_Lauf):
    """Nachtrag, bandcamp.py:_search. Anlass:
    '東京' & 'Dr. Peacock' - 'Trip To Holland' —
    der Vorab-Besuch kam nur aus dem Erst-Artist; ohne dessen Slug nahm der
    Track den Ersatzweg, obwohl drpeacock.bandcamp.com/music (die der
    Ersatzweg ohnehin lädt) das Cookie gesetzt hätte. Den Label-Treffer, den
    nur die Suchseite liefert, fand er nie, und der Track war in jedem Lauf
    errored. Ursache: warmup_url nur aus spotify_artist. Absicht: der erste
    Quell-Artist mit Slug liefert den Vorab-Besuch; nur wenn keiner einen
    hat, greift „nur dieser Track, unvollständig“."""

    def test_collab_nutzt_den_slug_des_zweiten_artists(self):
        search = _q("東京", "trip to holland")
        self._browsers({search: {"status": 200, "title": "S",
                                 "anchors": _three(PEACOCK_LABEL, "Trip To Holland (Extended Mix)")}})
        # Bandcamp schreibt den Collab als EINEN Credit (artist_credit_matches).
        page = dict(PEACOCK_PAGE, track_artist="東京 & Dr. Peacock")
        result, err, opened, lines = self._track("東京", "Trip To Holland", 180, {PEACOCK_LABEL: page},
                                                 all_artists=["東京", "Dr. Peacock"])
        self.assertEqual(result, (PEACOCK_LABEL, 300), lines)
        self.assertFalse(err, lines)
        self.assertFalse(BandcampSearch._search_blocked)
        self.assertEqual(self.browsers[0].visited[:2], ["https://drpeacock.bandcamp.com/music", search])

    def test_gegenprobe_kein_artist_mit_slug_bleibt_unvollstaendig(self):
        self._browsers({})
        result, err, _, lines = self._track("東京", "Kick", 180, all_artists=["東京", "+"])
        self.assertIsNone(result)
        self.assertTrue(err, lines)
        self.assertFalse(BandcampSearch._search_blocked)

    def test_gegenprobe_fremder_artist_auf_dem_label_ist_kein_fund(self):
        """Der Vorab-Besuch ändert nur die Erreichbarkeit der Suchseite, nicht
        die Prüfung: ein Treffer eines Artists außerhalb der Quell-Liste
        bleibt kein Fund."""
        search = _q("東京", "trip to holland")
        self._browsers({search: {"status": 200, "title": "S",
                                 "anchors": _three(PEACOCK_LABEL, "Trip To Holland (Extended Mix)")}})
        page = dict(PEACOCK_PAGE, track_artist="Other Artist & 東京")
        result, _err, _, _ = self._track("東京", "Trip To Holland", 180, {PEACOCK_LABEL: page},
                                         all_artists=["東京", "Dr. Peacock"])
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
