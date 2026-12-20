"""Hardtunes: Audit 04.12.2026, Paket Hardtunes (HT-01, HT-03/KA-02, QU-03).

Alle Faelle laufen offline: requests.get bzw. _parse_page sind Attrappen, die
Links und H1-Formen stammen aus den echten Laeufen vom 01., 02. und 04.12.2026
bzw. aus den dort belegten Schreibweisen.
"""

import re
import unittest
from unittest import mock

import requests

from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops import utils as shop_utils
from musicautomate.shops.hardtunes import HardtunesSearch

BASE = "https://www.hardtunes.com"
TUNES = BASE + "/tunes/"


def _resp(status=200, text=""):
    fake = mock.Mock(status_code=status, text=text)
    if status >= 400:
        fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    else:
        fake.raise_for_status = mock.Mock()
    return fake


def _tunes_html(h1, seconds):
    return (f'<html><head><title>{h1} - MP3 and WAV downloads at Hardtunes</title>'
            f'<meta property="music:duration" content="{seconds}"/></head>'
            f'<body><h1>{h1}</h1></body></html>')


def _search_html(links, next_page=None):
    items = "".join(f'<div class="release-list-item"><a href="{u}">x</a></div>' for u in links)
    pag = ""
    if next_page:
        pag = ('<ul class="pagination"><li class="active"><a href="/search/all/page/1/?search=q">1</a></li>'
               f'<li><a href="/search/all/page/2/?search=q">2</a></li></ul>')
    return (f'<html><head><title>MP3 and WAV downloads at Hardtunes</title></head><body>'
            f'<div class="release-list">{items}</div>{pag}</body></html>')


class _Router:
    """Attrappe fuer requests.get: Suchseiten aus einer Liste (der Reihe nach),
    Tunes-Seiten aus einer Tabelle {url: Antwort oder Exception}; unbekannte
    Tunes = fremder Track."""

    def __init__(self, search_pages, tunes=None):
        self.search_pages = list(search_pages)
        self.tunes = tunes or {}
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append(url)
        if "/tunes/" in url:
            answer = self.tunes.get(url, _resp(200, _tunes_html("Fremd - Anderer Track (Extended Mix)", 400)))
            if isinstance(answer, BaseException):
                raise answer
            return answer
        if not self.search_pages:
            raise AssertionError(f"unerwartete Suchseite: {url}")
        answer = self.search_pages.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def tunes_calls(self):
        return [u for u in self.calls if "/tunes/" in u]


def _run(router, artist, title, spotify_len, all_artists=None, log=None):
    ht = HardtunesSearch(log=log)
    with mock.patch.object(ht_mod.requests, "get", side_effect=router), \
         mock.patch.object(ht_mod.traceback, "print_exc"):
        result = ht.find_upgrade(artist, title, spotify_len, all_artists=all_artists)
    return ht, result


def _slug_url(artists, title):
    """Link in Hardtunes-Schreibweise ('A & B' -> 'a-and-b', Punkte bleiben)."""
    text = " and ".join(artists) + " " + title
    return TUNES + "-".join(re.findall(r"[a-z0-9.]+", text.lower())) + "/1"


def _check(h1, artist, title, spotify_len, all_artists, length=300, url=None):
    """Ein Kandidat mit fester H1 durch _check_candidates.
    Returns (Ergebnis, Log-Zeilen, Link)."""
    lines = []
    ht = HardtunesSearch(log=lines.append)
    url = url or _slug_url(all_artists, title)
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht, "_parse_page", return_value=(h1, h1, length)):
        result = ht.find_upgrade(artist, title, spotify_len, all_artists=all_artists)
    return result, lines, url


class _RuheZuruecksetzen(unittest.TestCase):
    def setUp(self):
        HardtunesSearch._rest_pool = None
        self.addCleanup(setattr, HardtunesSearch, "_rest_pool", None)


# ---------------------------------------------------------------------------
# HT-01: Vorfilter am Link auch nach dem Artist
# ---------------------------------------------------------------------------

# Echter Lauf K04 (04.12.2026, MORTARIUM & Andy the Core - TAKE CONTROL): diese
# Links wurden alle abgerufen und alle mit 'Artist passt nicht' verworfen.
K04_FREMD = [
    "hardgroove-madness-take-control-original/90881",
    "axis3340-take-control/92393",
    "diztorted-take-control-radio-edit/101588",
    "roekeloos-take-control-extended-mix/104710",
    "d72-and-clap-codex-take-control/83538",
    "vextro-and-aze-take-control-extended/90975",
    "the-surge-project-x-athenalys-music-take-control/88556",
    "s-kill-take-control-radio-edit/75362",
    "dkr-take-control/88507",
    "dj-syndrome-its-time-for-someone-to-take-control-original/77215",
    "soulblast-take-control-original-mix/79269",
    "dirty-south-project-take-control/104900",
    "wildstylez-and-noisecontrollers-take-control-extended/25867",
]
# Bleibt bewusst durchlaessig: 'andy' (Andy the Core) steht in 'candy-cox' —
# ein Abruf zu viel ist billiger als ein still verpasster Fund.
K04_LOSE = "no.dolls-featuring-daniela-haverbeck-and-candy-cox-take-control-original-mix/65804"

# Jeder 'candidate OK' der echten Laeufe (Kern 04.12., H/HG 01. und 02.12.):
# (Quell-Artists, Spotify-Titel, Link). Keiner darf am Vorfilter haengen bleiben.
ECHTE_TREFFER = [
    (["Skryption", "BLACKWORKS", "Gabros"], "Hyperactive - Skryption Remix",
     "skryption-blackworks-and-gabros-hyperactive-skryption-remix/103711"),
    (["Promo"], "Make it Legendary", "promo-make-it-legendary/104599"),
    (["Dr. Peacock", "Noxiouz", "Satirized"], "Trip to Valhalla - Noxiouz & Satirized Remix",
     "dr.-peacock-noxiouz-and-satirized-trip-to-valhalla-noxiouz-and-satirized-extended-remix/104968"),
    (["Unexist"], "Time To Say Goodbye - Radio Edit", "unexist-time-to-say-goodbye-radio-edit/105331"),
    (["Unexist"], "Time To Say Goodbye - Radio Edit", "unexist-time-to-say-goodbye-extended-mix/105330"),
    (["Reoffenderz"], "Stupid Experts - Radio Mix", "reoffenderz-stupid-experts-extended-mix/105147"),
    (["Reoffenderz"], "Stupid Experts - Radio Mix", "reoffenderz-stupid-experts-radio-mix/105146"),
    (["Interfearence", "Nightrixx"], "Savage - Radio Edit", "interfearence-and-nightrixx-savage-radio-edit/104091"),
    (["Interfearence", "Nightrixx"], "Savage - Radio Edit", "interfearence-and-nightrixx-savage-extended-mix/104093"),
    (["Nightrixx", "Interfearence"], "Savage - Radio Edit", "interfearence-and-nightrixx-savage-extended-mix/104093"),
    (["F. Noize", "INFECTED"], "Never Gonna Stop - Radio Edit", "f.-noize-and-infected-never-gonna-stop-extended-mix/105332"),
    (["F. Noize", "INFECTED"], "Never Gonna Stop - Radio Edit", "f.-noize-and-infected-never-gonna-stop-radio-edit/105333"),
    (["Devin Wild"], "Carnivore", "devin-wild-carnivore-extended-mix/104658"),
    (["Screecher", "DIMMA"], "Crash The Party", "screecher-dimma-crash-the-party-extended-mix/104709"),
    (["Osiris"], "Destroy All Humans", "osiris-destroy-all-humans/16014"),
]


def _passes(artists, title, slug):
    from musicautomate.shops.blackreaper import _title_words
    return ht_mod._slug_may_match(TUNES + slug, _title_words(title), ht_mod._artist_needles(artists))


class TestVorfilterArtist(unittest.TestCase):
    """HT-01 (Leistung). Anlass: Lauf gegen die echten Shops, Fall K04 'MORTARIUM, Andy the
    Core - TAKE CONTROL' rief 37 fremde Produktseiten in 15 s ab, alle mit
    'Artist passt nicht' verworfen; Hardtunes drosselte am 02.12. und 04.12.
    Ursache: der Vorfilter am Link prueft nur EIN Titelwort. Absicht: eine
    zweite Nadel — ein Wort oder der zusammengezogene Name eines Quell-Artists
    muss im Link stehen; kann der Filter das nicht beurteilen, laesst er durch."""

    def test_k04_fremde_produktseiten_werden_nicht_abgerufen(self):
        richtig = "mortarium-and-andy-the-core-take-control-extended-mix/1"
        links = [TUNES + s for s in K04_FREMD] + [TUNES + richtig, TUNES + K04_LOSE]
        router = _Router([_resp(200, _search_html(links))], {
            TUNES + richtig: _resp(200, _tunes_html("MORTARIUM & Andy the Core - TAKE CONTROL (Extended Mix)", 280)),
        })
        ht, result = _run(router, "MORTARIUM", "TAKE CONTROL", 210, ["MORTARIUM", "Andy the Core"])
        self.assertEqual(result, (TUNES + richtig, 280))
        self.assertLessEqual(set(router.tunes_calls()), {TUNES + richtig, TUNES + K04_LOSE})

    def test_echte_treffer_bestehen_den_vorfilter(self):
        for artists, title, slug in ECHTE_TREFFER:
            with self.subTest(slug=slug):
                self.assertTrue(_passes(artists, title, slug))

    def test_k04_fremde_links_fallen_am_vorfilter(self):
        for slug in K04_FREMD:
            with self.subTest(slug=slug):
                self.assertFalse(_passes(["MORTARIUM", "Andy the Core"], "TAKE CONTROL", slug))

    def test_artist_ohne_langes_wort_ueber_den_ganzen_namen(self):
        """HT-01 ('uebersehen' [hardtunes]): Quell-Artists ohne
        Wort ab 3 Zeichen wuerden mit der reinen Wort-Nadel verworfen."""
        faelle = [
            (["t e s t p r e s s", "Teletech"], "SMOKE YO ASS", "testpress-smoke-yo-ass-extended-mix/1"),
            (["Thomas Schumacher", "A.D.H.S."], "IKARUS", "a.d.h.s.-ikarus-extended-mix/1"),
            (["dB.R"], "Ruff", "db.r-ruff-extended-mix/1"),
            (["O.B.I."], "Never Look Back", "o-b-i-never-look-back/1"),
        ]
        for artists, title, slug in faelle:
            with self.subTest(slug=slug):
                self.assertTrue(_passes(artists, title, slug))

    def test_gleichgesetzte_schreibweisen_bleiben_durchlaessig(self):
        """Was artist_credit_matches als denselben Act annimmt, darf der
        Vorfilter nicht vorher aussortieren (sonst still in die Skip-Liste)."""
        faelle = [
            (["Dj Mad Dog"], "Fireman", "mad-dog-fireman-extended-mix/1"),
            (["The Straikerz", "Villain"], "Fireman", "straikerz-and-villain-fireman-extended-mix/1"),
            (["Rein (NL)"], "The Pulse", "rein-the-pulse-extended-mix/1"),
            (["Blastoyz"], "Mandala", "blastoys-mandala-extended-mix/1"),
            (["Sub Zero Project"], "The Project", "subzero-project-the-project-extended-mix/1"),
            (["D-Block & S-te-Fan"], "Twilight", "d-block-and-s-te-fan-twilight-extended-mix/1"),
            (["Kamaeleon"], "Hustle", "kamleon-hustle-extended-mix/1"),
            (["A$AP Rocky"], "Praise The Lord", "asap-rocky-praise-the-lord-extended-mix/1"),
        ]
        for artists, title, slug in faelle:
            with self.subTest(slug=slug):
                self.assertTrue(_passes(artists, title, slug))

    def test_nicht_ascii_artist_urteilt_nicht(self):
        """Hardtunes schreibt 'Boessels' als 'bssels' — bei Nicht-ASCII-Artists
        urteilt der Artist-Teil des Filters nicht (wie beim Titel)."""
        self.assertIsNone(ht_mod._artist_needles(["Bössels"]))
        self.assertTrue(_passes(["Bössels"], "Crazy MF", "bssels-crazy-mf-live-edit-original-mix/105000"))

    def test_artist_ohne_buchstaben_urteilt_nicht(self):
        self.assertIsNone(ht_mod._artist_needles(["!!!"]))

    def test_vorfilter_sortiert_fremden_artist_der_top10_leiste_aus(self):
        """kern/K22-K24: der Top-10-Link von Loic D wurde bei jedem Titel mit
        'melody' abgerufen. Die Leiste selbst bleibt gelesen: in
        den gespeicherten Laeufen ist nicht belegt, dass die Treffer H1/H2/H6
        auch im Ergebnisbereich standen."""
        self.assertFalse(_passes(["Brennan Heart"], "Melody Of The World",
                                 "loic-d-melody-of-the-world-revealer-live-edit-original-mix/104922"))


# ---------------------------------------------------------------------------
# HT-03 / KA-02: zweite Artist-Pruefung per Teilstring
# ---------------------------------------------------------------------------

class TestTeilstringNachBelegtemCredit(unittest.TestCase):
    """HT-03/KA-02. Anlass: Korpus-Tracks wie 'Dr Donk, DIKKE BAAP -
    GIFTIG', 'The Straikerz - Kick Obsession', 'O.B.I. - Never Look Back'.
    Ursache: hardtunes.py:205 verlangte normalize_artist_name(Erst-Artist) als
    Teilstring der H1, auch wenn artist_credit_matches den Credit links vom
    Trenner schon angenommen hatte. Absicht: die Teilstring-Sperre greift nur
    noch, wenn der Credit NICHT belegt ist (kein Trenner, fremder Credit)."""

    def test_belegter_credit_wird_nicht_erneut_verworfen(self):
        faelle = [
            ("Dr. Donk & DIKKE BAAP - GIFTIG (Official Toxicator 2026 Anthem) (Extended Mix)",
             "Dr Donk", "GIFTIG - Official Toxicator 2026 Anthem", 165, ["Dr Donk", "DIKKE BAAP"]),
            ("Rein - The Pulse (Extended Mix)", "Rein (NL)", "The Pulse", 200, ["Rein (NL)"]),
            ("Straikerz & Villain - Fireman (Extended Mix)", "The Straikerz", "Fireman", 200,
             ["The Straikerz", "Villain"]),
            ("OBI - Never Look Back (Extended Mix)", "O.B.I.", "Never Look Back", 200, ["O.B.I."]),
            ("Dr Peacock - Trip to Valhalla (Extended Mix)", "Dr. Peacock", "Trip to Valhalla", 200,
             ["Dr. Peacock"]),
            ("Kamaeleon - Hustle (Extended Mix)", "Kamäleon", "Hustle", 200, ["Kamäleon"]),
            ("D-Block and S-Te-Fan - Twilight (Extended Mix)", "D-Block & S-te-Fan", "Twilight", 200,
             ["D-Block & S-te-Fan"]),
        ]
        for h1, artist, title, slen, arts in faelle:
            with self.subTest(h1=h1):
                result, lines, url = _check(h1, artist, title, slen, arts)
                self.assertEqual(result, (url, 300), lines)

    def test_h1_ohne_trenner_bleibt_gesperrt(self):
        """KA-02: bei einer H1 ohne Trenner ist die Teilstring-
        Pruefung die EINZIGE Artist-Sperre (gleichnamiger Track eines
        beliebigen Artists)."""
        result, lines, _ = _check("Fireman (Extended Mix)", "The Straikerz", "Fireman", 200,
                                  ["The Straikerz", "Villain"])
        self.assertIsNone(result)
        self.assertIn("Hardtunes: Artist nicht im Titel", lines)

    def test_fremder_credit_bleibt_gesperrt(self):
        result, lines, _ = _check("Sh1nigami - Crazy MF (Extended Mix)", "Bössels", "Crazy MF", 120,
                               ["Bössels", "T.M.O."])
        self.assertIsNone(result)

    def test_aehnlicher_aber_anderer_artist_bleibt_gesperrt(self):
        for h1, artist in (("Rebellion - Fire (Extended Mix)", "Rebelion"),
                           ("Casey - Fire (Extended Mix)", "Kasey"),
                           ("Nols - Fire (Extended Mix)", "Nolz")):
            with self.subTest(h1=h1):
                result, _, _ = _check(h1, artist, "Fire", 200, [artist])
                self.assertIsNone(result)

    def test_artist_im_credit_ohne_trenner_findet_weiter(self):
        result, _, url = _check("Nightbreed Fire (Extended Mix)", "Nightbreed", "Fire", 200, ["Nightbreed"])
        self.assertEqual(result, (url, 300))


# ---------------------------------------------------------------------------
# QU-03 / 'uebersehen' [hardtunes]: Schluss nach Sperre, Ruhe fuer den Lauf
# ---------------------------------------------------------------------------

def _kandidaten(n, artist="nightbreed"):
    return [TUNES + f"{artist}-fire-extended-mix-{i}/{i}" for i in range(n)]


class TestSperreBeendetTrackUndLauf(_RuheZuruecksetzen):
    """QU-03 und 'uebersehen' [hardtunes] (Timeout-Kette). Anlass:
    Hardtunes drosselte am 02.12. nach rund 150 Suchen und am 04.12. (K14
    Read timeout, dann T03). Ursache: nach 429/Timeout setzte der Code nur
    errored und rief alle restlichen Kandidaten und weitere Ergebnisseiten ab
    (Attrappe: 21 Abrufe, davon 18 mit 429; mit Timeout bis zu 740 s je Track);
    eine Pause je Lauf gab es nicht. Absicht wie bei Bandcamp: nach einer
    Sperre ist fuer den Track Schluss (errored) und Hardtunes ruht fuer den
    Rest des Finder-Laufs (erkannt am Slot-Pool, den der Finder je Lauf neu
    anlegt)."""

    def _gesperrt(self, sperre):
        links = _kandidaten(3)
        router = _Router([_resp(200, _search_html(links, next_page=True)),
                          _resp(200, _search_html(_kandidaten(3, "other")))],
                         {u: sperre for u in links})
        return router, links

    def test_429_auf_tunes_seite_beendet_track_ohne_folgeseite(self):
        router, links = self._gesperrt(_resp(429))
        lines = []
        ht, result = _run(router, "Nightbreed", "Fire", 200, log=lines.append)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.calls), 2, router.calls)
        self.assertTrue(any("HTTP 429" in l and "Rest des Laufs" in l for l in lines), lines)

    def test_timeout_auf_tunes_seite_beendet_track(self):
        router, links = self._gesperrt(requests.ReadTimeout("Read timed out. (read timeout=20)"))
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.calls), 2, router.calls)

    def test_403_auf_tunes_seite_beendet_track(self):
        router, links = self._gesperrt(_resp(403))
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.calls), 2, router.calls)

    def test_bot_abfrage_auf_tunes_seite_beendet_track(self):
        bot = _resp(200, "<html><head><title>Just a moment...</title></head><body></body></html>")
        router, links = self._gesperrt(bot)
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.calls), 2, router.calls)

    def test_nach_sperre_ruht_hardtunes_fuer_den_rest_des_laufs(self):
        router, _ = self._gesperrt(_resp(429))
        _run(router, "Nightbreed", "Fire", 200)
        naechster = _Router([])
        lines = []
        ht, result = _run(naechster, "Other", "Track", 200, log=lines.append)
        self.assertIsNone(result)
        self.assertTrue(ht.errored, "ruhender Shop = Suche unvollstaendig, nicht in die Skip-Liste")
        self.assertEqual(naechster.calls, [])
        self.assertTrue(any("ruht" in l for l in lines), lines)

    def test_neuer_lauf_sucht_wieder(self):
        router, _ = self._gesperrt(_resp(429))
        _run(router, "Nightbreed", "Fire", 200)
        with mock.patch.object(shop_utils, "_DRIVER_SEMAPHORE", object()):
            link = TUNES + "nightbreed-fire-extended-mix/9"
            neu = _Router([_resp(200, _search_html([link]))],
                          {link: _resp(200, _tunes_html("Nightbreed - Fire (Extended Mix)", 310))})
            ht, result = _run(neu, "Nightbreed", "Fire", 200)
        self.assertEqual(result, (link, 310))
        self.assertFalse(ht.errored)

    def test_429_auf_suchseite_ruht_fuer_den_lauf(self):
        router = _Router([_resp(429)])
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertTrue(ht.errored)
        naechster = _Router([])
        ht2, _ = _run(naechster, "Other", "Track", 200)
        self.assertTrue(ht2.errored)
        self.assertEqual(naechster.calls, [])

    def test_timeout_auf_folgeseite_ruht_fuer_den_lauf(self):
        links = _kandidaten(1)
        router = _Router([_resp(200, _search_html(links, next_page=True)),
                          requests.ReadTimeout("Read timed out.")])
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertTrue(ht.errored)
        self.assertTrue(HardtunesSearch._is_resting())

    def test_sperre_in_parallelem_track_beendet_laufende_suche(self):
        """Der Finder sucht Tracks parallel: ruht Hardtunes schon, wird kein
        weiterer Kandidat abgerufen."""
        links = _kandidaten(3)
        router = _Router([_resp(200, _search_html(links))])
        ht = HardtunesSearch()
        original = ht._parse_page

        def erster_abruf_sperrt_anderswo(url, query=""):
            HardtunesSearch._rest()
            return original(url, query)

        with mock.patch.object(ht_mod.requests, "get", side_effect=router), \
             mock.patch.object(ht, "_parse_page", side_effect=erster_abruf_sperrt_anderswo):
            result = ht.find_upgrade("Nightbreed", "Fire", 200)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.tunes_calls()), 1, router.calls)

    # Gegenproben: keine Sperre

    def test_404_laeuft_ohne_ruhe_weiter(self):
        links = _kandidaten(2)
        router = _Router([_resp(200, _search_html(links))], {
            links[0]: _resp(404),
            links[1]: _resp(200, _tunes_html("Nightbreed - Fire (Extended Mix)", 310)),
        })
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertEqual(result, (links[1], 310))
        self.assertFalse(ht.errored)
        self.assertFalse(HardtunesSearch._is_resting())

    def test_503_ist_fehler_nur_dieses_kandidaten(self):
        links = _kandidaten(2)
        router = _Router([_resp(200, _search_html(links))], {
            links[0]: _resp(503),
            links[1]: _resp(200, _tunes_html("Nightbreed - Fire (Extended Mix)", 190)),
        })
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertIsNone(result)
        self.assertEqual(len(router.tunes_calls()), 2, "der zweite Kandidat wird weiter geprueft")
        self.assertTrue(ht.errored)
        self.assertFalse(HardtunesSearch._is_resting())

    def test_verbindungsfehler_ohne_timeout_ruht_nicht(self):
        links = _kandidaten(2)
        router = _Router([_resp(200, _search_html(links))], {
            links[0]: requests.ConnectionError("Connection reset by peer"),
            links[1]: _resp(200, _tunes_html("Nightbreed - Fire (Extended Mix)", 190)),
        })
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        self.assertIsNone(result)
        self.assertEqual(len(router.tunes_calls()), 2)
        self.assertTrue(ht.errored)
        self.assertFalse(HardtunesSearch._is_resting())


# ---------------------------------------------------------------------------
# Nachtrag 04.12.2026: echte Produktseite mit
# Marker-Wort im Titel ist keine Sperre
# ---------------------------------------------------------------------------

class TestProduktseiteMitMarkerWortIstKeineSperre(_RuheZuruecksetzen):
    """Anlass: Spotify 'Radical Redemption -
    Denied', Kandidaten '...-access-denied-extended-mix' und '...-denied-
    extended-mix'. Ursache: _parse_page wertete jede Tunes-Seite, deren Titel
    ein Bot-Marker-Wort enthaelt ('Access Denied', 'Captcha', 'Just A Moment',
    'Too Many Requests'), als Bot-Abfrage, sobald der Spotify-Titel das Wort
    nicht enthaelt; seit QU-03 legte das Hardtunes fuer den ganzen Lauf still
    und der richtige Kandidat desselben Tracks ging verloren (vorher ein
    errored-Kandidat). Absicht: eine Seite mit H1 und Hardtunes-Titel ist eine
    Produktseite und wird normal geprueft; Sperre bleibt, was mit dem Marker
    BEGINNT oder weder H1 noch Hardtunes-Titel hat."""

    def _zwei_kandidaten(self, fremd_h1):
        fremd = TUNES + "radical-redemption-" + re.sub(r"[^a-z0-9]+", "-", fremd_h1.lower()) + "-x/1"
        richtig = TUNES + "radical-redemption-denied-extended-mix/2"
        router = _Router([], {
            fremd: _resp(200, _tunes_html(f"Radical Redemption - {fremd_h1} (Extended Mix)", 300)),
            richtig: _resp(200, _tunes_html("Radical Redemption - Denied (Extended Mix)", 320)),
        })
        return router, [fremd, richtig], richtig

    def _gesucht(self, router, links, log=None):
        """Feste Reihenfolge wie im Beleg: die Seite mit dem Marker-Wort zuerst
        (die Suchseite liefert eine Menge)."""
        with mock.patch.object(HardtunesSearch, "_search", return_value=links):
            return _run(router, "Radical Redemption", "Denied", 200,
                        all_artists=["Radical Redemption"], log=log)

    def test_produktseite_mit_marker_wort_legt_hardtunes_nicht_still(self):
        # Jeder fremde Titel traegt das Titelwort 'Denied', sonst fiele der
        # Link schon am Vorfilter (HT-01) weg und wuerde nie abgerufen.
        for fremd_h1 in ("Access Denied", "Captcha Denied", "Denied Just A Moment",
                         "Too Many Requests Denied"):
            with self.subTest(h1=fremd_h1):
                HardtunesSearch._rest_pool = None
                router, links, richtig = self._zwei_kandidaten(fremd_h1)
                lines = []
                ht, result = self._gesucht(router, links, log=lines.append)
                self.assertEqual(result, (richtig, 320), lines)
                self.assertFalse(ht.errored, lines)
                self.assertFalse(HardtunesSearch._is_resting())
                self.assertFalse(any("Sperre" in l for l in lines), lines)

    def test_folgetrack_im_selben_lauf_wird_gesucht(self):
        router, links, _ = self._zwei_kandidaten("Access Denied")
        self._gesucht(router, links)
        link = TUNES + "nightbreed-fire-extended-mix/9"
        naechster = _Router([_resp(200, _search_html([link]))],
                            {link: _resp(200, _tunes_html("Nightbreed - Fire (Extended Mix)", 310))})
        ht, result = _run(naechster, "Nightbreed", "Fire", 200)
        self.assertEqual(result, (link, 310))
        self.assertFalse(ht.errored)

    # Gegenproben: echte Sperrseiten bleiben Sperren

    def _sperrseite(self, html):
        links = _kandidaten(3)
        router = _Router([_resp(200, _search_html(links))], {u: _resp(200, html) for u in links})
        ht, result = _run(router, "Nightbreed", "Fire", 200)
        return router, ht, result

    def test_cloudflare_sperre_mit_h1_bleibt_sperre(self):
        html = ("<html><head><title>Attention Required! | Cloudflare</title></head>"
                "<body><h1>Sorry, you have been blocked</h1></body></html>")
        router, ht, result = self._sperrseite(html)
        self.assertIsNone(result)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.tunes_calls()), 1, router.calls)
        self.assertTrue(HardtunesSearch._is_resting())

    def test_marker_am_titelanfang_bleibt_sperre_auch_im_hardtunes_rahmen(self):
        html = ("<html><head><title>Too Many Requests - MP3 and WAV downloads at Hardtunes</title></head>"
                "<body><h1>Too Many Requests</h1></body></html>")
        router, ht, result = self._sperrseite(html)
        self.assertTrue(ht.errored)
        self.assertEqual(len(router.tunes_calls()), 1, router.calls)
        self.assertTrue(HardtunesSearch._is_resting())

    def test_seite_ohne_h1_mit_marker_bleibt_sperre(self):
        html = ("<html><head><title>Radical Redemption - Access Denied - MP3 and WAV downloads at Hardtunes"
                "</title></head><body></body></html>")
        router, ht, result = self._sperrseite(html)
        self.assertTrue(ht.errored)
        self.assertTrue(HardtunesSearch._is_resting())


# ---------------------------------------------------------------------------
# Nachtrag 04.12.2026: Feature-/MC-Credit nicht ueber den Legacy-Weg
# ---------------------------------------------------------------------------

class TestFremderCreditMitTrennerKeinLegacyFund(unittest.TestCase):
    """Anlass: auch zu HT-02: die H1
    'Radical Redemption featuring ATILAX - Man Of The Hour (Extended Mix)'
    (echte Seite, Suche T02) galt als Extended von Spotify 'Radical
    Redemption - Man Of The Hour'. Ursache: der Credit scheitert an
    artist_credit_matches, der Legacy-Weg streicht nur die Tokens des
    Erst-Artists, clean_base_title entfernt 'featuring ATILAX', die
    Teilstring-Sperre besteht. Feature-/MC-Fassungen sind im Hard Dance eigene
    Fassungen (HT-02, bekannte Entscheidung: jeder Credit-Teil muss ein
    Quell-Artist sein). Absicht: eine H1 MIT Trenner und fremdem Credit ist
    'Artist passt nicht' - der Legacy-Weg bleibt der H1 ohne Trenner."""

    def test_feature_oder_mc_credit_ist_kein_upgrade(self):
        faelle = [
            ("Radical Redemption featuring ATILAX - Man Of The Hour (Extended Mix)",
             "Radical Redemption", "Man Of The Hour", ["Radical Redemption"]),
            ("Revellers featuring MC Livid - Fire (Extended Mix)", "Revellers", "Fire", ["Revellers"]),
            ("Tensor & Re-Direction feat. Gee MC - Fire (Extended Mix)", "Tensor", "Fire",
             ["Tensor", "Re-Direction"]),
            ("Nightbreed & Villain - The Most Beautiful Long Title Of All Time (Extended Mix)",
             "Nightbreed", "The Most Beautiful Long Title Of All Time", ["Nightbreed"]),
        ]
        for h1, artist, title, arts in faelle:
            with self.subTest(h1=h1):
                result, lines, _ = _check(h1, artist, title, 200, arts)
                self.assertIsNone(result, lines)
                self.assertTrue(any(l.startswith("Hardtunes: Artist passt nicht (") for l in lines), lines)

    # Gegenproben: Feature-Artist ist Quell-Artist bzw. H1 ohne Trenner

    def test_feature_artist_als_quell_artist_findet(self):
        result, lines, url = _check("Radical Redemption featuring ATILAX - Man Of The Hour (Extended Mix)",
                                    "Radical Redemption", "Man Of The Hour", 200,
                                    ["Radical Redemption", "ATILAX"])
        self.assertEqual(result, (url, 300), lines)

    def test_legacy_ohne_trenner_bleibt(self):
        result, _, url = _check("Nightbreed Fire (Extended Mix)", "Nightbreed", "Fire", 200, ["Nightbreed"])
        self.assertEqual(result, (url, 300))


if __name__ == "__main__":
    unittest.main()
