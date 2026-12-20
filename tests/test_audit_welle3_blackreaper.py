"""Blackreaper, dritte Welle (Audit 04.12.2026, Paket br3).

Anlass: echte Gegenproben im Shop am 04.12.2026 (Faelle B1-B6). Die Treffer-
listen unten sind die echten Links aus dem Protokoll der Gegenproben, in der
Reihenfolge, in der _search sie damals lieferte.

- BR-01b: der EP-Kandidat steht im Suchtreffer-Link ('variant=<id>'), nicht
  auf Platz 1-2 der Suche.
- Rast: nach einer Sperre ruht Blackreaper fuer den Rest des Finder-Laufs
  (Muster HardtunesSearch._rest).
- _search liefert die Links in der Rang-Reihenfolge des Shops ('_pos').
- EP-Name mit Fassungswort ohne Klammer ('Reworked', 'Edition').
- Beleg: echte Seitentitel der Suchseite fuer _search_page_recognized.

Kein Netz: Suche, Browser und Abrufe sind Attrappen.
"""

import unittest
from unittest import mock
from urllib.parse import urlparse

import requests

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops import utils as shop_utils
from musicautomate.shops.blackreaper import BlackreaperSearch
from tests.test_audit_2026_12_04_blackreaper import (
    BASE, STD_VARIANTS, _fixture, _made_for_war_variants, _page, _resp, _run,
)


# B1: Dimitri K - Push The Limit (192 s), Anfrage "Dimitri K push the limit".
B1_LINKS = [BASE + h for h in (
    "dimitri-k-in-my-mind?_pos=7&_sid=b0d3f4051&_ss=r",
    "dimitri-k-feel-the-ground-shake?_pos=4&_sid=b0d3f4051&_ss=r",
    "deadly-guns-dimitri-k-the-end?_pos=6&_sid=b0d3f4051&_ss=r",
    "dimitri-k-made-for-war?_pos=12&_sid=b0d3f4051&_ss=r&variant=53356054118742",
    "dimitri-k-mc-robs-shockwave?_pos=8&_sid=b0d3f4051&_ss=r",
    "dimitri-k-this-is-the-life?_pos=11&_sid=b0d3f4051&_ss=r",
    "dimitri-k-the-straikerz-not-a-game?_pos=16&_sid=b0d3f4051&_ss=r",
    "dimitri-k-be-my-lover?_pos=13&_sid=b0d3f4051&_ss=r",
    "deadly-guns-dimitri-k-legacy?_pos=9&_sid=b0d3f4051&_ss=r",
    "dimitri-k-lil-texas-freestylers-ep?_pos=2&_sid=b0d3f4051&_ss=r",
    "deadly-guns-dimitri-k-game-over?_pos=10&_sid=b0d3f4051&_ss=r",
    "dimitri-k-new-school-rules-download?_pos=14&_sid=b0d3f4051&_ss=r",
    "dimitri-k-own-the-game-ep?_pos=5&_sid=b0d3f4051&_ss=r",
    "dimitri-k-sickddellz-love-the-way-you-lie?_pos=3&_sid=b0d3f4051&_ss=r",
    "dimitri-k-goodnight?_pos=15&_sid=b0d3f4051&_ss=r",
    "deadly-guns-dimitri-k-drunk-at-the-rave?_pos=1&_sid=b0d3f4051&_ss=r",
)]

# B2: Yoshiko - Rush (209 s), Anfrage "Yoshiko rush".
B2_LINKS = [BASE + h for h in (
    "yoshiko-kenai-toty?_pos=23&_sid=43a0c1d2e&_ss=r",
    "yoshiko-lekkerfaces-sloth?_pos=18&_sid=43a0c1d2e&_ss=r",
    "yoshiko-insolent?_pos=11&_sid=43a0c1d2e&_ss=r",
    "yoshiko-da-mouth-of-madness-greed?_pos=21&_sid=43a0c1d2e&_ss=r",
    "yoshiko-antenora-rip-this?_pos=3&_sid=43a0c1d2e&_ss=r",
    "yoshiko-anderex-no-stopping-lust?_pos=13&_sid=43a0c1d2e&_ss=r",
    "yoshiko-vorteks-so-higher?_pos=6&_sid=43a0c1d2e&_ss=r",
    "yoshiko-lil-texas-wrath?_pos=15&_sid=43a0c1d2e&_ss=r",
    "lekkerfaces-yoshiko-digital-upgrade?_pos=5&_sid=43a0c1d2e&_ss=r",
    "atonement-trackpants-1?_pos=9&_sid=43a0c1d2e&_ss=r",
    "yoshiko-lean-on?_pos=14&_sid=43a0c1d2e&_ss=r",
    "namara-yoshiko-lala-song?_pos=17&_sid=43a0c1d2e&_ss=r",
    "yoshiko-x-jazzy-x-jowi-terror?_pos=10&_sid=43a0c1d2e&_ss=r",
    "yoshiko-disturbia?_pos=2&_sid=43a0c1d2e&_ss=r",
    "yoshiko-the-dark-horror-pride?_pos=20&_sid=43a0c1d2e&_ss=r",
    "atonement-bomber?_pos=16&_sid=43a0c1d2e&_ss=r",
    "insolent-album?_pos=1&_sid=43a0c1d2e&_ss=r",
    "yoshiko-atonement?_pos=8&_sid=43a0c1d2e&_ss=r&variant=55470433665366",
    "yoshiko-exproz-rave-shizz?_pos=22&_sid=43a0c1d2e&_ss=r",
    "yoshiko-hurt?_pos=12&_sid=43a0c1d2e&_ss=r",
    "yoshiko-i-could-be-yoshi?_pos=4&_sid=43a0c1d2e&_ss=r",
    "yoshiko-tatsunoshin-bumble-bee?_pos=19&_sid=43a0c1d2e&_ss=r",
    "yoshiko-fuct?_pos=7&_sid=43a0c1d2e&_ss=r",
    "yoshiko-hurt-toxic-machinery?_pos=24&_sid=43a0c1d2e&_ss=r",
)]

# B4: Yoshiko - Hurt (185 s), Anfrage "Yoshiko hurt" - kein Treffer mit variant=.
B4_LINKS = [BASE + h for h in (
    "yoshiko-lil-texas-wrath?_pos=15&_sid=e0f516273&_ss=r",
    "yoshiko-anderex-no-stopping-lust?_pos=22&_sid=e0f516273&_ss=r",
    "yoshiko-antenora-rip-this?_pos=5&_sid=e0f516273&_ss=r",
    "yoshiko-kenai-toty?_pos=21&_sid=e0f516273&_ss=r",
    "lekkerfaces-yoshiko-digital-upgrade?_pos=10&_sid=e0f516273&_ss=r",
    "yoshiko-lean-on?_pos=16&_sid=e0f516273&_ss=r",
    "yoshiko-the-dark-horror-pride?_pos=24&_sid=e0f516273&_ss=r",
    "yoshiko-exproz-rave-shizz?_pos=20&_sid=e0f516273&_ss=r",
    "yoshiko-atonement?_pos=7&_sid=e0f516273&_ss=r",
    "yoshiko-disturbia?_pos=6&_sid=e0f516273&_ss=r",
    "yoshiko-tatsunoshin-bumble-bee?_pos=17&_sid=e0f516273&_ss=r",
    "yoshiko-lekkerfaces-sloth?_pos=18&_sid=e0f516273&_ss=r",
    "yoshiko-insolent?_pos=4&_sid=e0f516273&_ss=r",
    "yoshiko-hurt?_pos=1&_sid=e0f516273&_ss=r",
    "insolent-album?_pos=2&_sid=e0f516273&_ss=r",
    "yoshiko-hurt-toxic-machinery?_pos=3&_sid=e0f516273&_ss=r",
    "namara-yoshiko-lala-song?_pos=19&_sid=e0f516273&_ss=r",
    "atonement-bomber?_pos=13&_sid=e0f516273&_ss=r",
    "atonement-trackpants-1?_pos=8&_sid=e0f516273&_ss=r",
    "yoshiko-vorteks-so-higher?_pos=11&_sid=e0f516273&_ss=r",
    "yoshiko-dr-donk-bubblegum?_pos=23&_sid=e0f516273&_ss=r",
    "yoshiko-fuct?_pos=12&_sid=e0f516273&_ss=r",
    "yoshiko-i-could-be-yoshi?_pos=9&_sid=e0f516273&_ss=r",
    "yoshiko-x-jazzy-x-jowi-terror?_pos=14&_sid=e0f516273&_ss=r",
)]

# B5: Deadly Guns - Left For Dead (152 s), Anfrage "Deadly Guns left for dead".
B5_LINKS = [BASE + h for h in (
    "deadly-guns-x-ezg-x-paul-elstak-breek-de-tent-af?_pos=16&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-shield-cap?_pos=11&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-hardcore-nation-album?_pos=4&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-the-shootout?_pos=21&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-airbrush-hoodie-black?_pos=13&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-necklace?_pos=8&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-blow-the-speakers?_pos=24&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-dimitri-k-legacy?_pos=12&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-shorts-zippers-kopie?_pos=7&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-peygan-made-for-rocking?_pos=20&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-hardcore-nation-album-shirt?_pos=5&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-left-for-dead?_pos=1&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-dimitri-k-drunk-at-the-rave?_pos=10&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-lil-texas-the-unforgiven?_pos=19&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-the-afterparty?_pos=15&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-let-you-go?_pos=3&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-fake-shit?_pos=18&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-shorts-zippers-copy?_pos=17&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-feel-so-good?_pos=9&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-toza-rebels-at-heart?_pos=14&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-adjuzt-save-me?_pos=23&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-lekkerfaces-live-again?_pos=6&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-hardcore-nation-hoodie-black?_pos=2&_sid=44b1d2e3f&_ss=r",
    "deadly-guns-x-major-conspiracy-feels-like-heaven?_pos=22&_sid=44b1d2e3f&_ss=r",
)]

# B6: Deadly Guns, Adjuzt - SAVE ME (180 s), Anfrage "Deadly Guns save me".
B6_LINKS = [BASE + h for h in (
    "deadly-guns-toza-rebels-at-heart?_pos=8&_sid=8c2e3f405&_ss=r",
    "deadly-guns-thunder-in-paradise?_pos=22&_sid=8c2e3f405&_ss=r",
    "deadly-guns-airbrush-hoodie-black?_pos=13&_sid=8c2e3f405&_ss=r",
    "deadly-guns-x-major-conspiracy-feels-like-heaven?_pos=12&_sid=8c2e3f405&_ss=r",
    "deadly-guns-hardcore-nation-hoodie-black?_pos=3&_sid=8c2e3f405&_ss=r",
    "deadly-guns-hardcore-nation-album-shirt?_pos=10&_sid=8c2e3f405&_ss=r",
    "deadly-guns-the-shootout?_pos=20&_sid=8c2e3f405&_ss=r",
    "deadly-guns-lekkerfaces-live-again?_pos=16&_sid=8c2e3f405&_ss=r",
    "paul-elstak-deadly-guns-my-way?_pos=19&_sid=8c2e3f405&_ss=r",
    "deadly-guns-x-ezg-x-paul-elstak-breek-de-tent-af?_pos=14&_sid=8c2e3f405&_ss=r",
    "deadly-guns-feel-so-good?_pos=7&_sid=8c2e3f405&_ss=r",
    "deadly-guns-fake-shit?_pos=24&_sid=8c2e3f405&_ss=r",
    "deadly-guns-adjuzt-save-me?_pos=1&_sid=8c2e3f405&_ss=r",
    "deadly-guns-satrirized-shut-me-down?_pos=4&_sid=8c2e3f405&_ss=r",
    "deadly-guns-peygan-made-for-rocking?_pos=21&_sid=8c2e3f405&_ss=r",
    "deadly-guns-left-for-dead?_pos=11&_sid=8c2e3f405&_ss=r",
    "deadly-guns-dimitri-k-drunk-at-the-rave?_pos=6&_sid=8c2e3f405&_ss=r",
    "deadly-guns-shield-cap?_pos=15&_sid=8c2e3f405&_ss=r",
    "deadly-guns-hardcore-nation-album?_pos=2&_sid=8c2e3f405&_ss=r&variant=55744645136726",
    "deadly-guns-let-you-go?_pos=5&_sid=8c2e3f405&_ss=r",
    "deadly-guns-necklace?_pos=17&_sid=8c2e3f405&_ss=r",
    "deadly-guns-shorts-zippers-kopie?_pos=9&_sid=8c2e3f405&_ss=r",
    "deadly-guns-shorts-zippers-copy?_pos=18&_sid=8c2e3f405&_ss=r",
    "deadly-guns-the-straikerz-the-heist?_pos=23&_sid=8c2e3f405&_ss=r",
)]


def _by_url(links, handle):
    return next(u for u in links if urlparse(u).path == "/products/" + handle)


def _run_pages(artist, title, length, links, pages, all_artists=None):
    """find_upgrade mit fester Trefferliste; pages: Antwort je Produkt-Pfad
    ('/products/<handle>' bzw. '.js'), sonst eine fremde Seite."""
    lines = []
    br = BlackreaperSearch(log=lines.append)

    def get(url, **_kw):
        page = pages.get(urlparse(url).path)
        return page if page is not None else _resp("<html><body><h1>Fremd - Anderes</h1></body></html>")

    with mock.patch.object(br, "_search", return_value=list(links)), \
         mock.patch.object(br_mod.requests, "get", side_effect=get) as getter, \
         mock.patch.object(br_mod.traceback, "print_exc"):
        result = br.find_upgrade(artist, title, length, all_artists=all_artists or [artist])
    return br, result, [urlparse(c.args[0]).path for c in getter.call_args_list], lines


class TestBR01bEpKandidatUeberVarianteImLink(unittest.TestCase):
    """BR-01b (Audit 04.12.2026, dritte Welle, verpasster Fund).

    Anlass: echte Gegenprobe 04.12.2026. B1 'Dimitri K - Push The Limit':
    die EP 'dimitri-k-made-for-war' (Varianten 'Push The Limit WAV (Extended
    Version)' und '... (Radio Edit)') stand auf Suchplatz 12, geprueft wurde
    'dimitri-k-lil-texas-freestylers-ep' (Platz 2) -> 'Artist passt nicht',
    kein Fund. B2 'Yoshiko - Rush': geprueft 'yoshiko-disturbia' (Platz 2)
    statt der EP 'yoshiko-atonement' (Platz 8).
    Ursache: _maybe_ep_link waehlt den EP-Kandidaten nach dem Suchplatz
    (_EP_MAX_POS = 2); der Shop haengt aber genau an den Treffer, dessen
    VARIANTE zur Suche passte, 'variant=<id>' an (B1, B2, B6; in allen sechs
    Suchseiten hoechstens ein solcher Treffer).
    Absicht: EP-Kandidat ist ein vom Titel-Vorfilter verworfener Treffer mit
    'variant=<Ziffern>' im Link (ohne Merch-Wort, keine Kopie), hoechstens
    _EP_MAX_CANDIDATES je Suche; entschieden wird weiter an der SEITE."""

    def test_b1_findet_die_ep_made_for_war(self):
        mfw = _page("Dimitri K - Made For War", _made_for_war_variants(), "dimitri-k-made-for-war")
        br, result, paths, lines = _run_pages("Dimitri K", "Push The Limit", 192, B1_LINKS, {
            "/products/dimitri-k-made-for-war": _resp(mfw)})
        self.assertEqual(result, _by_url(B1_LINKS, "dimitri-k-made-for-war"), lines)
        self.assertEqual(paths, ["/products/dimitri-k-made-for-war"], lines)
        self.assertNotIn("/products/dimitri-k-lil-texas-freestylers-ep", paths)
        self.assertFalse(br.errored)
        self.assertTrue(any("Blackreaper Upgrade (EP, Variante Push The Limit WAV (Extended Version))" in line
                            for line in lines), lines)

    def test_b1_ohne_eingebettete_varianten_holt_die_js(self):
        """Wie im Replay: die nachgestellte Seite traegt keine Varianten, die
        App holt sie ueber /products/<handle>.js (echte Antwort 01.12.)."""
        page = ("<html><head><title>Dimitri K - Made For War Download</title>"
                "<meta property='og:type' content='product'></head><body><h1>Dimitri K - Made For War</h1></body></html>")
        br, result, paths, lines = _run_pages("Dimitri K", "Push The Limit", 192, B1_LINKS, {
            "/products/dimitri-k-made-for-war": _resp(page),
            "/products/dimitri-k-made-for-war.js": _resp(_fixture("produkt_made_for_war.json"))})
        self.assertEqual(result, _by_url(B1_LINKS, "dimitri-k-made-for-war"), lines)
        self.assertEqual(paths, ["/products/dimitri-k-made-for-war", "/products/dimitri-k-made-for-war.js"])
        self.assertFalse(br.errored)

    def test_b2_prueft_atonement_kein_fund_aus_dem_richtigen_grund(self):
        br, result, paths, lines = _run_pages("Yoshiko", "Rush", 209, B2_LINKS, {
            "/products/yoshiko-atonement": _resp(_fixture("produkt_yoshiko_atonement.html"))})
        self.assertIsNone(result, lines)
        self.assertFalse(br.errored)
        self.assertEqual(paths, ["/products/yoshiko-atonement"], lines)
        self.assertTrue(any("EP ohne Kurzfassung des Tracks – Extended-Variante nicht gesichert" in line
                            for line in lines), lines)

    def test_b4_ohne_variant_nur_der_titeltreffer(self):
        br, result, paths, lines = _run_pages("Yoshiko", "Hurt", 185, B4_LINKS, {
            "/products/yoshiko-hurt": _resp(_fixture("produkt_yoshiko_hurt.html"))})
        self.assertEqual(paths, ["/products/yoshiko-hurt"], lines)
        self.assertEqual(result, _by_url(B4_LINKS, "yoshiko-hurt"), lines)

    def test_b6_fund_ueber_die_single_vor_dem_ep_kandidaten(self):
        page = _page("Deadly Guns & Adjuzt - SAVE ME", ["WAV (Full Version)", "WAV (Radio Edit)"])
        br, result, paths, lines = _run_pages("Deadly Guns", "SAVE ME", 180, B6_LINKS, {
            "/products/deadly-guns-adjuzt-save-me": _resp(page)}, all_artists=["Deadly Guns", "Adjuzt"])
        self.assertEqual(result, _by_url(B6_LINKS, "deadly-guns-adjuzt-save-me"), lines)
        self.assertEqual(paths, ["/products/deadly-guns-adjuzt-save-me"])

    def test_platz_allein_reicht_nicht_mehr(self):
        """Die Platz-Regel ist durch keinen echten Fall gedeckt (B1, B2: der
        Artist-Treffer auf Platz 2 war ein fremdes Produkt)."""
        for url in (BASE + "dimitri-k-made-for-war?_pos=1&_sid=y&_ss=r",
                    BASE + "dimitri-k-made-for-war?_pos=2&_sid=y&_ss=r",
                    BASE + "dimitri-k-made-for-war?_pos=12&_sid=y&_ss=r&variant=",
                    BASE + "dimitri-k-made-for-war?_pos=12&_sid=y&_ss=r&variant=abc"):
            with self.subTest(url=url):
                _br, _result, paths, _ = _run_pages("Dimitri K", "Push The Limit", 192, [url], {})
                self.assertEqual(paths, [])

    def test_merch_oder_kopie_mit_variant_wird_nicht_abgerufen(self):
        for handle in ("deadly-guns-hardcore-nation-hoodie-black", "deadly-guns-shield-cap",
                       "deadly-guns-shorts-zippers-kopie",
                       "atonement-bomber"):
            with self.subTest(handle=handle):
                url = BASE + handle + "?_pos=2&_sid=x&_ss=r&variant=55744645136726"
                _br, _result, paths, _ = _run_pages("Deadly Guns", "Left For Dead", 152, [url], {})
                self.assertEqual(paths, [])

    def test_variant_treffer_mit_titel_im_link_wird_normal_beurteilt(self):
        """Laesst der Titel-Vorfilter den Treffer schon durch, ist er ein
        gewoehnliches Produkt: einmal abgerufen, kein EP-Kandidat."""
        url = BASE + "deadly-guns-left-for-dead?_pos=1&_sid=x&_ss=r&variant=1"
        page = _fixture("produkt_let_you_go.html").replace("Let You Go", "Left For Dead")
        br, result, paths, lines = _run_pages("Deadly Guns", "Left For Dead", 152, [url],
                                              {"/products/deadly-guns-left-for-dead": _resp(page)})
        self.assertEqual(result, url, lines)
        self.assertEqual(paths, ["/products/deadly-guns-left-for-dead"])
        self.assertEqual(br._ep_handles, set())
        self.assertFalse(any("mögliche EP" in line for line in lines), lines)

    def test_ohne_artist_im_handle_mit_variant_wird_geprueft(self):
        """Entscheidung: der Handle muss NICHT mit einem Quell-Artist beginnen
        ('insolent-album' ist Yoshikos Album). Die Seite entscheidet: anderer
        Artist in der Ueberschrift -> kein Fund."""
        url = BASE + "insolent-album?_pos=1&_sid=x&_ss=r&variant=7"
        variants = ["Rush WAV (Extended Version)", "Rush WAV (Radio Edit)"]
        br, result, paths, lines = _run_pages("Yoshiko", "Rush", 209, [url],
                                              {"/products/insolent-album": _resp(_page("Yoshiko - Insolent", variants))})
        self.assertEqual(paths, ["/products/insolent-album"])
        self.assertEqual(result, url, lines)
        br, result, paths, lines = _run_pages("Yoshiko", "Rush", 209, [url],
                                              {"/products/insolent-album": _resp(_page("Various - Insolent", variants))})
        self.assertEqual(paths, ["/products/insolent-album"])
        self.assertIsNone(result, lines)
        self.assertFalse(br.errored)

    def test_obergrenze_rest_mit_logzeile_ohne_errored(self):
        n = br_mod._EP_MAX_CANDIDATES
        links = [BASE + f"dimitri-k-ep-{i}?_pos={i}&_sid=x&_ss=r&variant={i}" for i in range(1, n + 3)]
        br, result, paths, lines = _run_pages("Dimitri K", "Push The Limit", 192, links, {})
        self.assertEqual(paths, [f"/products/dimitri-k-ep-{i}" for i in range(1, n + 1)])
        self.assertIsNone(result)
        self.assertFalse(br.errored)
        self.assertIn(f"Blackreaper: 2 mögliche EPs über der Obergrenze ({n}) nicht geprüft", lines)

    def test_reihenfolge_titeltreffer_dann_artist_handles_dann_platz(self):
        """Titeltreffer zuerst, dann EP-Kandidaten: die mit Quell-Artist am
        Anfang des Handles vor den anderen, sonst nach Suchplatz."""
        links = [BASE + "insolent-album?_pos=1&_sid=x&_ss=r&variant=3",
                 BASE + "dimitri-k-made-for-war?_pos=12&_sid=x&_ss=r&variant=1",
                 BASE + "dimitri-k-push-the-limit?_pos=5&_sid=x&_ss=r"]
        _br, _result, paths, _ = _run_pages("Dimitri K", "Push The Limit", 192, links, {})
        self.assertEqual(paths, ["/products/dimitri-k-push-the-limit", "/products/dimitri-k-made-for-war",
                                 "/products/insolent-album"])

    def test_dasselbe_produkt_nur_einmal(self):
        links = [BASE + "dimitri-k-made-for-war?_pos=12&_sid=x&_ss=r&variant=1",
                 BASE + "dimitri-k-made-for-war?_pos=13&_sid=y&_ss=r&variant=2"]
        _br, _result, paths, _ = _run_pages("Dimitri K", "Push The Limit", 192, links, {})
        self.assertEqual(paths, ["/products/dimitri-k-made-for-war"])


class _FakeElement:
    def __init__(self, href):
        self._href = href

    def get_attribute(self, name):
        return self._href if name == "href" else None


class _FakeDriver:
    def __init__(self, status=200, title="Search: 1 results found", hrefs=()):
        self.status = status
        self.title = title
        self.hrefs = list(hrefs)

    def set_page_load_timeout(self, _seconds):
        pass

    def get(self, _url):
        pass

    def execute_script(self, _script):
        return self.status

    def find_elements(self, _by, _tag):
        return [_FakeElement(h) for h in self.hrefs]


HIT = BASE + "artist-paranoia?_pos=1&_sid=x&_ss=r"
OTHER = BASE + "artist-paranoia-vip?_pos=2&_sid=x&_ss=r"
PARANOIA = _page("Artist - Paranoia", STD_VARIANTS)
BOT_PAGE = "<html><head><title>Verifying your connection...</title></head><body><h1>blackreaper.nl</h1></body></html>"


def _track(driver=None, get=None):
    """Ein Track ueber den ganzen Weg (Browser-Attrappe fuer die Suche,
    requests.get fuer die Produkte). Returns (br, result, driver_calls,
    get_calls, lines)."""
    lines = []
    br = BlackreaperSearch(log=lines.append)
    driver = driver or _FakeDriver(hrefs=[HIT, OTHER])
    get = get or (lambda url, **_kw: _resp(PARANOIA))
    with mock.patch.object(br_mod, "make_firefox_driver", return_value=driver) as make, \
         mock.patch.object(br_mod, "safe_quit_driver"), \
         mock.patch.object(br_mod.time, "sleep"), \
         mock.patch.object(br_mod.requests, "get", side_effect=get) as getter, \
         mock.patch.object(br_mod.traceback, "print_exc"):
        result = br.find_upgrade("Artist", "Paranoia", 200)
    return br, result, make.call_count, getter.call_count, lines


REST_LINE = "Blackreaper ruht nach einer Sperre für den Rest des Laufs – Suche unvollständig"


class TestRastNachSperre(unittest.TestCase):
    """Teil 2 (Folgearbeit aus Paket fi, Audit 04.12.2026).

    Anlass: nach Bot-Seite, HTTP 403, 429 oder 430 endete nur der eine Track;
    der naechste startete wieder einen Browser und rief die Suchseite ab (rund
    14 s je Track, gemessen 04.12.2026) - bei einer Sperre hunderte Abrufe
    gegen einen Shop, der gerade abweist.
    Ursache: keine Rast ueber den Track hinaus (Hardtunes hat sie:
    HardtunesSearch._rest, gebunden an den Slot-Pool des Laufs).
    Absicht: dasselbe Muster fuer Blackreaper. Zeitueberschreitung, 5xx,
    404/410 und kaputte Seiten loesen KEINE Rast aus."""

    def _assert_rest_follows(self, first):
        br, result, _make, _gets, lines = first
        self.assertIsNone(result)
        self.assertTrue(br.errored, lines)
        br2, result2, make2, gets2, lines2 = _track()
        self.assertIsNone(result2)
        self.assertTrue(br2.errored)
        self.assertEqual((make2, gets2), (0, 0), lines2)
        self.assertEqual(lines2, [REST_LINE])
        return lines

    def test_suchseite_403_429_430(self):
        for status in (403, 429, 430):
            with self.subTest(status=status):
                BlackreaperSearch._rest_pool = None
                lines = self._assert_rest_follows(_track(driver=_FakeDriver(status=status, title="Too Many Requests")))
                self.assertTrue(any("ruht für den Rest des Laufs" in line for line in lines), lines)

    def test_suchseite_bot_abfrage(self):
        self._assert_rest_follows(_track(driver=_FakeDriver(status=200, title="Verifying your connection...")))

    def test_produktseite_403_429_430(self):
        for status in (403, 429, 430):
            with self.subTest(status=status):
                BlackreaperSearch._rest_pool = None
                _br, _r, _m, gets, lines = first = _track(get=lambda url, s=status, **_kw: _resp("", s))
                self.assertEqual(gets, 1)
                self._assert_rest_follows(first)

    def test_produktseite_bot_abfrage(self):
        _br, _r, _m, gets, lines = first = _track(get=lambda url, **_kw: _resp(BOT_PAGE))
        self.assertEqual(gets, 1, lines)
        self._assert_rest_follows(first)

    def test_varianten_js_429(self):
        page = _page("Artist - Paranoia", []).replace("var meta", "var nichtmeta")

        def get(url, **_kw):
            return _resp("", 429) if url.endswith(".js") else _resp(page)

        self._assert_rest_follows(_track(get=get))

    def test_zeitueberschreitung_500_und_404_keine_rast(self):
        def timeout(url, **_kw):
            raise requests.Timeout("Read timed out")

        for name, first in (
            ("timeout", lambda: _track(get=timeout)),
            ("500", lambda: _track(get=lambda url, **_kw: _resp("", 500))),
            ("503-suche", lambda: _track(driver=_FakeDriver(status=503, title="Service Unavailable"))),
            ("404", lambda: _track(get=lambda url, **_kw: _resp("", 404))),
            ("kaputte seite", lambda: _track(get=lambda url, **_kw: _resp("<html><body></body></html>"))),
        ):
            with self.subTest(fall=name):
                BlackreaperSearch._rest_pool = None
                first()
                br2, result2, make2, gets2, lines2 = _track()
                self.assertEqual(make2, 1, lines2)
                self.assertGreater(gets2, 0, lines2)
                self.assertNotIn(REST_LINE, lines2)

    def test_neuer_lauf_sucht_wieder(self):
        _track(driver=_FakeDriver(status=429, title="Too Many Requests"))
        with mock.patch.object(shop_utils, "_DRIVER_SEMAPHORE", object()):
            br2, result2, make2, gets2, lines2 = _track()
        self.assertEqual(make2, 1, lines2)
        self.assertEqual(result2, HIT, lines2)
        self.assertFalse(br2.errored)

    def test_paralleler_track_stoppt_vor_dem_naechsten_abruf(self):
        """Ein anderer Track meldet die Sperre, waehrend dieser schon seine
        Kandidaten prueft: kein weiterer Abruf, errored."""
        calls = []

        def get(url, **_kw):
            calls.append(url)
            BlackreaperSearch._rest()
            return _resp(_page("Artist - Paranoia (VIP)", STD_VARIANTS))

        br, result, _make, gets, lines = _track(get=get)
        self.assertEqual(gets, 1, lines)
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertIn(REST_LINE, lines)


class TestSucheInRangfolge(unittest.TestCase):
    """Teil 3 (Audit 04.12.2026).

    Anlass: Mitschnitt B4 ('Yoshiko hurt'): 'yoshiko-hurt' traegt _pos=1,
    stand aber an 14. Stelle der Liste; B5: 'deadly-guns-left-for-dead'
    _pos=1 an 12. Stelle. Welches Produkt zuerst abgerufen wird, war Zufall.
    Ursache: _search sammelt die Links in einer Menge (set) und gibt
    list(links) zurueck.
    Absicht: Rueckgabe nach _pos aufsteigend, Links ohne _pos danach, bei
    Gleichstand nach Adresse."""

    def _search(self, hrefs):
        lines = []
        br = BlackreaperSearch(log=lines.append)
        with mock.patch.object(br_mod, "make_firefox_driver", return_value=_FakeDriver(hrefs=hrefs)), \
             mock.patch.object(br_mod, "safe_quit_driver"), \
             mock.patch.object(br_mod.time, "sleep"):
            return br._search("Yoshiko", "hurt"), lines

    def test_dieselben_links_dieselbe_rueckgabe(self):
        first, _ = self._search(B4_LINKS)
        second, _ = self._search(list(reversed(B4_LINKS)))
        self.assertEqual(first, second)
        self.assertEqual(first, sorted(B4_LINKS, key=br_mod._search_pos))

    def test_ohne_pos_hinten_gleichstand_nach_adresse(self):
        hrefs = [BASE + "b-ohne", BASE + "z?_pos=2", BASE + "a-ohne", BASE + "y?_pos=1", BASE + "x?_pos=1"]
        result, lines = self._search(hrefs)
        self.assertEqual(result, [BASE + "x?_pos=1", BASE + "y?_pos=1", BASE + "z?_pos=2",
                                  BASE + "a-ohne", BASE + "b-ohne"])
        logged = [line.strip() for line in lines if line.startswith("   http")]
        self.assertEqual(logged, result)

    def test_doppelte_links_einmal(self):
        result, _ = self._search([BASE + "x?_pos=1", BASE + "x?_pos=1"])
        self.assertEqual(result, [BASE + "x?_pos=1"])

    def _first_fetch(self, artist, title, length, links):
        driver = _FakeDriver(title="Search: 28 results found", hrefs=links)
        order = []

        def get(url, **_kw):
            order.append(url)
            return _resp("<html><body><h1>Fremd - Anderes</h1></body></html>")

        with mock.patch.object(br_mod, "make_firefox_driver", return_value=driver), \
             mock.patch.object(br_mod, "safe_quit_driver"), \
             mock.patch.object(br_mod.time, "sleep"), \
             mock.patch.object(br_mod.requests, "get", side_effect=get), \
             mock.patch.object(br_mod.traceback, "print_exc"):
            BlackreaperSearch().find_upgrade(artist, title, length)
        return order

    def test_b4_und_b5_pos_1_wird_zuerst_abgerufen(self):
        """Echte Linklisten B4/B5. Am alten Stand haengt das Scheitern vom
        Hash-Seed ab (Seeds 1..8 -> 6x failed, 2x passed); den
        seed-unabhaengigen Nachweis ueber find_upgrade traegt
        test_abrufreihenfolge_folgt_dem_suchplatz."""
        for artist, title, length, links, handle in (
            ("Yoshiko", "Hurt", 185, B4_LINKS, "yoshiko-hurt"),
            ("Deadly Guns", "Left For Dead", 152, B5_LINKS, "deadly-guns-left-for-dead"),
        ):
            with self.subTest(title=title):
                order = self._first_fetch(artist, title, length, links)
                self.assertTrue(order, "kein Abruf")
                self.assertEqual(order[0], _by_url(links, handle), order)

    def test_abrufreihenfolge_folgt_dem_suchplatz(self):
        """Nachtrag: der B4/B5-Test war am alten
        Stand nur fuer einen Teil der Hash-Seeds RED.
        Anlass wie oben; hier zehn Titeltreffer zu 'Yoshiko - Hurt' in
        verwuerfelter Reihenfolge, alle werden abgerufen (fremde Seiten).
        Die Mengen-Reihenfolge trifft die Rangfolge von zehn Links nur mit
        Wahrscheinlichkeit 1/10!, der Test scheitert am alten Stand damit
        praktisch unabhaengig vom Seed.
        Absicht: abgerufen wird in der Reihenfolge der Suchplaetze."""
        positions = (7, 2, 10, 5, 1, 9, 4, 8, 3, 6)
        links = [BASE + f"yoshiko-hurt-take-{pos}?_pos={pos}&_sid=x&_ss=r" for pos in positions]
        for hrefs in (links, list(reversed(links))):
            with self.subTest(umgekehrt=hrefs is not links):
                order = self._first_fetch("Yoshiko", "Hurt", 185, hrefs)
                self.assertEqual(order, [BASE + f"yoshiko-hurt-take-{pos}?_pos={pos}&_sid=x&_ss=r" for pos in range(1, 11)])


# Probe EP-Name mit Fassungswort (alter Stand).
EP_URL = BASE + "yoshiko-insolent?_pos=1&_sid=z&_ss=r&variant=1"
EP_VARIANTS = ["Hurt WAV (Extended Version)", "Hurt WAV (Radio Edit)"]


def _ep(name, title="Hurt", length=185, artist="Yoshiko", variants=EP_VARIANTS, url=EP_URL):
    return _run(artist, title, length, [url], [_resp(_page(f"{artist} - {name}", variants))])


class TestEpNameMitFassungswortOhneKlammer(unittest.TestCase):
    """Teil 4 (Rest aus Paket sh, zweite Welle; nachgestellt am
    alten Stand).

    Anlass: Spotify 'Yoshiko - Hurt' (185 s) gegen das Produkt 'Yoshiko -
    Insolent Reworked' mit den Varianten 'Hurt WAV (Extended Version)' /
    '(Radio Edit)': FUND - die Extended-Variante eines Rework-EPs ersetzt
    das Original. Ebenso 'Refixed', 'Flipped', 'Edited', 'Bootlegged',
    'Covered', 'Rewired', 'Reimagined', 'Revisited', '... Edition'.
    Ursache: _EP_PLURAL_RE fuehrt nur die MEHRZAHL der Fassungswoerter auf die
    Grundform zurueck; das Partizip bleibt bloßer Namensteil. 'Rewired',
    'Reimagined', 'Revisited', 'Edition' kennt utils nicht als Mix-Woerter.
    Absicht: Partizipien derselben Woerter wie die Mehrzahl zurueckfuehren;
    fuer die vier anderen eine kleine eigene Sperre des EP-Zweigs."""

    BLOCKED_NEW = ("Insolent Reworked", "Insolent Refixed", "Insolent Flipped", "Insolent Edited",
                   "Insolent Bootlegged", "Insolent Covered", "Insolent Rewired", "Insolent Reimagined",
                   "Insolent Revisited", "Insolent Toxic Machinery Edition", "Insolent Uptempo Edition",
                   "Insolent Deluxe Edition", "Insolent Dubbed")

    def test_fassungswoerter_sperren(self):
        for name in self.BLOCKED_NEW:
            with self.subTest(name=name):
                br, result, getter, lines = _ep(name)
                self.assertEqual(getter.call_count, 1, lines)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenproben_bleiben_fund(self):
        for name in ("Insolent", "Insolent Reloaded", "Insolent Reborn", "Insolent Wasted", "Insolent Twisted"):
            with self.subTest(name=name):
                br, result, _, lines = _ep(name)
                self.assertEqual(result, EP_URL, lines)
                self.assertFalse(br.errored)
        url = BASE + "dimitri-k-made-for-war?_pos=12&_sid=y&_ss=r&variant=53356054118742"
        br, result, _, lines = _run("Dimitri K", "Push The Limit", 192, [url],
                                    [_resp(_page("Dimitri K - Made For War", _made_for_war_variants()))])
        self.assertEqual(result, url, lines)

    def test_schon_gesperrte_bleiben_gesperrt(self):
        """Tabelle der Gegenproben."""
        for name in ("Insolent Remixes", "Insolent Remixed", "Insolent Remix", "The Remixes", "Insolent Rework",
                     "Insolent Reworks", "Insolent Flips", "Insolent Edits", "Insolent VIP", "Insolent VIPs",
                     "Insolent Bootlegs", "Insolent Remix Edition", "Insolent Remastered", "Insolent Remaster",
                     "Insolent 2.0", "Insolent Part 2", "Insolent Versions", "Insolent Covers", "Insolent Mashups",
                     "Insolent Dubs", "Insolent Mixes", "Insolent Mixed", "Insolent Live", "Insolent Instrumentals",
                     "Insolent Acapellas", "Insolent Sped Up", "Insolent Hardstyle Edits", "Insolent Extended",
                     "Insolent Extended Mixes"):
            with self.subTest(name=name):
                br, result, _, lines = _ep(name)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_bindestrich_und_mehrzahl_sperren(self):
        """Nachtrag 04.12.2026.

        Anlass: Probe ('Dimitri K - Push The Limit' 192 s gegen 'Dimitri
        K - Made For War <Zusatz>' mit den echten Varianten): FUND bei
        'Editions', 'Re-Wired', 'Re-Imagined', 'Re-Visited', 'Re-Works',
        'Re-Worked', 'Re-Fix', 'Re-Fixed', 'Re-Fixes'.
        Ursache: _EP_OTHER_VERSION_RE kennt nur die Einwort-Einzahl,
        _EP_PLURAL_RE nur 'rework'/'refix' ohne Bindestrich.
        Absicht: dieselben Woerter mit optionalem Bindestrich bzw. 'Editions'
        sperren, keine breitere Regel."""
        url = BASE + "dimitri-k-made-for-war?_pos=12&_sid=y&_ss=r&variant=53356054118742"
        for extra in ("Editions", "Re-Wired", "Re-Imagined", "Re-Visited", "Re-Works", "Re-Worked",
                      "Re-Fix", "Re-Fixed", "Re-Fixes", "Re-Work", "Re-Edits", "Re-Mixed"):
            with self.subTest(extra=extra):
                br, result, getter, lines = _run("Dimitri K", "Push The Limit", 192, [url],
                                                 [_resp(_page(f"Dimitri K - Made For War {extra}",
                                                              _made_for_war_variants()))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
        for name in ("Insolent Re-Wired", "Insolent Re-Imagined", "Insolent Re-Visited", "Insolent Editions",
                     "Insolent Re-Works", "Insolent Re-Worked", "Insolent Re-Fix", "Insolent Re-Fixed"):
            with self.subTest(name=name):
                br, result, _, lines = _ep(name)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_bindestrich_gegenproben_bleiben_fund(self):
        """Gegenproben zum Nachtrag: Namen mit 'Re-' oder '-ed', die kein
        Fassungswort sind, bleiben Fund."""
        for name in ("Insolent Re-Loaded", "Insolent Re-Born", "Insolent Reloaded", "Insolent Reborn",
                     "Insolent Wired", "Insolent Imagined", "Insolent Visited"):
            with self.subTest(name=name):
                br, result, _, lines = _ep(name)
                self.assertEqual(result, EP_URL, lines)
                self.assertFalse(br.errored)

    def test_eigene_sperre_loggt_titel_passt_nicht(self):
        for name in ("Insolent Rewired", "Insolent Reimagined", "Insolent Revisited", "Insolent Deluxe Edition"):
            with self.subTest(name=name):
                _br, _result, _, lines = _ep(name)
                self.assertIn(f"Blackreaper: Titel passt nicht ({name!r})", lines)


class TestSuchseiteOhneTrefferEchteTitel(unittest.TestCase):
    """Beleg (04.12.2026): die sieben echten Seitentitel der Suchseite.

    Anlass: _search_page_recognized war nach der vermuteten Shopify-Form
    gebaut (Paket sh, zweite Welle). Gemessen 04.12.2026: eine Suche ohne
    Treffer und sechs mit Treffern (die Gegenproben oben). Absicht: die echten Titel als Tabelle festhalten; an der
    Erkennung aendert sich nichts. Mit Treffern heisst 'nicht leer' - liest
    die App dort keine Links, ist die Suche unvollstaendig."""

    TITLES = (
        ('Search: 0 results found for "Radical Redemption resurrexion" – Black Reaper',
         "Radical Redemption resurrexion", True),
        ('Search: 16 results found for "Dimitri K push the limit" – Black Reaper', "Dimitri K push the limit", False),
        ('Search: 28 results found for "Yoshiko rush" – Black Reaper', "Yoshiko rush", False),
        ('Search: 25 results found for "Yoshiko hurt toxic machinery remix" – Black Reaper',
         "Yoshiko hurt toxic machinery remix", False),
        ('Search: 28 results found for "Yoshiko hurt" – Black Reaper', "Yoshiko hurt", False),
        ('Search: 66 results found for "Deadly Guns left for dead" – Black Reaper', "Deadly Guns left for dead", False),
        ('Search: 66 results found for "Deadly Guns save me" – Black Reaper', "Deadly Guns save me", False),
    )

    def test_echte_titel(self):
        for title, query, expected in self.TITLES:
            with self.subTest(title=title):
                self.assertIs(br_mod._search_page_recognized(title, query), expected)


if __name__ == "__main__":
    unittest.main()
