"""Blackreaper: die Fassung steht in den Varianten, nicht in der Ueberschrift.

Anlass (Echtlauf-Vergleich 01.12.2026, echte Seiten): Blackreaper fand in
BEIDEN Staenden bei echten Tracks nichts. "Deadly Guns - Let You Go (Radio
Edit)" loggte zum richtigen Produkt "Blackreaper: Keine Extended-Version
gefunden".

Ursache (Recall bei null): shops/blackreaper.py find_upgrade (alter
Stand, Zeile 351/359) suchte die Mix-Art nur in der Ueberschrift
(h1). Die lautet bei Blackreaper nur "Deadly Guns - Let You Go"; die Fassung
steht in den Varianten ("WAV (Extended Version)", "WAV (Radio Edit)", "WAV
(Full Version)" ...). Von den 140 Track-Produkten des oeffentlichen
Verzeichnisses (/collections/black-reaper-tracks/products.json, 01.12.2026)
nennt keins die Fassung im Titel; die Varianten heissen 148x Radio Edit, 119x
Full Version, 49x Extended Version, 22x Radio Version, 5x Extended Mix (dazu
EPs, deren Varianten den Track nennen: "Made For War WAV (Extended
Version)", "Change Will Come (Extended version)").

Fixtures (tests/fixtures/blackreaper/, abgerufen 01.12.2026, gekuerzt auf
<title>, og:type, das von Shopify eingebettete `var meta = {...}` mit den
Varianten und die h1): produkt_let_you_go.html, produkt_victory_royale.html,
produkt_yoshiko_hurt.html, produkt_yoshiko_atonement.html;
produkt_let_you_go.js = /products/deadly-guns-let-you-go.js (gekuerzt);
produkt_made_for_war.json = Eintrag aus products.json (gekuerzt). Eine
Laenge nennt keine der Antworten.
"""

import json
import os
import unittest
from unittest import mock

import requests

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "blackreaper")
BASE = "https://blackreaper.nl/products/"


def _fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def _resp(text, status=200):
    fake = mock.Mock(status_code=status, text=text)
    if status >= 400:
        fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    else:
        fake.raise_for_status = mock.Mock()
    fake.json.side_effect = lambda: json.loads(text)
    return fake


def _without_meta(html):
    """Dieselbe Seite ohne das eingebettete Varianten-JSON."""
    start = html.index("<script>")
    end = html.index("</script>") + len("</script>")
    return html[:start] + html[end:]


def _run(artist, title, handle, responses, all_artists=None):
    lines = []
    br = BlackreaperSearch(log=lines.append)
    url = BASE + handle + "?_pos=1&_sid=d1e405162&_ss=r"
    with mock.patch.object(br, "_search", return_value=[url]), \
         mock.patch.object(br_mod.requests, "get", side_effect=list(responses)) as get, \
         mock.patch.object(br_mod.traceback, "print_exc"):
        result = br.find_upgrade(artist, title, 180, all_artists=all_artists)
    return br, result, url, get, lines


class TestVariantenEchteSeiten(unittest.TestCase):
    def test_b1_let_you_go_radio_edit_findet_extended_variante(self):
        """blackreaper.py:359 (Vergleichsstand): Echtlauf-Fall B1. Die
        Varianten stehen in der Seite — kein zweiter Abruf."""
        br, result, url, get, lines = _run(
            "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
            [_resp(_fixture("produkt_let_you_go.html"))], all_artists=["Deadly Guns"])
        self.assertEqual(result, url)
        self.assertFalse(br.errored)
        self.assertEqual(get.call_count, 1)
        self.assertTrue(any("WAV (Extended Version)" in line for line in lines), lines)

    def test_b2_collab_victory_royale(self):
        """blackreaper.py:359 (Vergleichsstand): Echtlauf-Fall B2
        ("Deadly Guns & Yoshiko - Victory Royale")."""
        br, result, url, get, _ = _run(
            "Deadly Guns", "Victory Royale - Radio Edit", "deadly-guns-yoshiko-victory-royale",
            [_resp(_fixture("produkt_victory_royale.html"))], all_artists=["Deadly Guns", "Yoshiko"])
        self.assertEqual(result, url)
        self.assertFalse(br.errored)
        self.assertEqual(get.call_count, 1)

    def test_b6_full_version_gegen_nackten_titel(self):
        """blackreaper.py:359 (Vergleichsstand): Echtlauf-Fall B6 —
        "WAV (Full Version)" ist lang wie bei der Ueberschrift."""
        br, result, url, _, _ = _run(
            "Yoshiko", "Hurt", "yoshiko-hurt",
            [_resp(_fixture("produkt_yoshiko_hurt.html"))], all_artists=["Yoshiko"])
        self.assertEqual(result, url)
        self.assertFalse(br.errored)

    def test_ep_variante_mit_tracknamen_zaehlt_nur_fuer_diesen_track(self):
        """EP-Produkt: die Variante nennt den Track ("Made For War WAV
        (Extended Version)"). Ohne Varianten-JSON auf der Seite kommt es mit
        genau einem Abruf mehr."""
        page = _without_meta(_fixture("produkt_let_you_go.html")).replace(
            "Deadly Guns - Let You Go", "Dimitri K - Made For War")
        br, result, url, get, _ = _run(
            "Dimitri K", "Made For War - Radio Edit", "dimitri-k-made-for-war",
            [_resp(page), _resp(_fixture("produkt_made_for_war.json"))])
        self.assertEqual(result, url)
        self.assertFalse(br.errored)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[1].args[0], BASE + "dimitri-k-made-for-war.js")


class TestVariantenGegenproben(unittest.TestCase):
    def test_nur_radio_variante_ist_kein_upgrade(self):
        """Gegenprobe: nur Radio-Edit-Varianten — kein Fund, kein Fehler."""
        page = _fixture("produkt_let_you_go.html").replace("Extended Version", "Radio Edit")
        br, result, _, get, lines = _run(
            "Deadly Guns", "Let You Go", "deadly-guns-let-you-go", [_resp(page)])
        self.assertIsNone(result)
        self.assertFalse(br.errored)
        self.assertEqual(get.call_count, 1)
        self.assertIn("Blackreaper: Keine Extended-Version gefunden", lines)

    def test_original_mix_variante_ist_kein_upgrade(self):
        """Gegenprobe: nur "Radio Edit"/"Original Mix" als Varianten
        = kein Upgrade, auch gegen einen Spotify-Radio-Edit."""
        page = _fixture("produkt_let_you_go.html").replace("Extended Version", "Original Mix")
        br, result, _, _, _ = _run(
            "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go", [_resp(page)])
        self.assertIsNone(result)
        self.assertFalse(br.errored)

    def test_vip_oder_remix_ueberschrift_mit_extended_variante_bleibt_abgelehnt(self):
        """Gegenprobe Praezision: die Ueberschrift nennt eine andere Fassung —
        die Extended-Variante ist die Extended-Fassung DIESER Fassung."""
        for h1 in ("Deadly Guns - Let You Go (VIP)", "Deadly Guns - Let You Go VIP",
                   "Deadly Guns - Let You Go (Yoshiko Remix)", "Deadly Guns - Let You Go (Live Edit)"):
            with self.subTest(h1=h1):
                page = _fixture("produkt_let_you_go.html").replace(
                    "<h1>Deadly Guns - Let You Go</h1>", f"<h1>{h1}</h1>")
                br, result, _, _, _ = _run(
                    "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go", [_resp(page)])
                self.assertIsNone(result)
                self.assertFalse(br.errored)

    def test_vip_gegen_vip_mit_extended_variante_ist_upgrade(self):
        """Ausnahme: der Spotify-Titel nennt dieselbe Fassung."""
        page = _fixture("produkt_let_you_go.html").replace(
            "<h1>Deadly Guns - Let You Go</h1>", "<h1>Deadly Guns - Let You Go (VIP)</h1>")
        br, result, url, _, _ = _run(
            "Deadly Guns", "Let You Go - VIP", "deadly-guns-let-you-go", [_resp(page)])
        self.assertEqual(result, url)
        self.assertFalse(br.errored)

    def test_bg1_vip_gesucht_normales_produkt_bleibt_abgelehnt(self):
        """Echtlauf-Fall BG1: nur die VIP gesucht, das Produkt ist die normale
        Fassung mit Extended-Variante."""
        page = _fixture("produkt_let_you_go.html").replace("Let You Go", "Left For Dead")
        br, result, _, _, _ = _run(
            "Deadly Guns", "Left For Dead - VIP", "deadly-guns-left-for-dead", [_resp(page)])
        self.assertIsNone(result)
        self.assertFalse(br.errored)

    def test_spotify_schon_extended(self):
        """Gegenprobe: Spotify-Titel ist schon die lange Fassung — kein Fund,
        und fuer die Varianten auch kein zusaetzlicher Abruf. (Gegen die
        Ueberschrift ohne Mix-Angabe lehnt schon remix_status_matches ab —
        eine lange Quelle laesst nur dieselbe lange Mix-Art zu; "Full
        Version" sortiert bereits der Vorfilter am Link aus.)"""
        for title in ("Let You Go - Extended Version", "Let You Go - Extended Mix", "Let You Go (Full Version)"):
            with self.subTest(title=title):
                page = _without_meta(_fixture("produkt_let_you_go.html"))
                br, result, _, get, lines = _run(
                    "Deadly Guns", title, "deadly-guns-let-you-go", [_resp(page)])
                self.assertIsNone(result)
                self.assertFalse(br.errored)
                self.assertLessEqual(get.call_count, 1)
                self.assertFalse(any("Variante" in line for line in lines), lines)

    def test_spotify_schon_extended_gegen_extended_ueberschrift(self):
        """Bestehende Regel bleibt: Ueberschrift und Spotify beide Extended."""
        page = _fixture("produkt_let_you_go.html").replace(
            "<h1>Deadly Guns - Let You Go</h1>", "<h1>Deadly Guns - Let You Go (Extended Version)</h1>")
        br, result, _, get, lines = _run(
            "Deadly Guns", "Let You Go - Extended Version", "deadly-guns-let-you-go", [_resp(page)])
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1)
        self.assertIn("Blackreaper: Spotify ist bereits Extended", lines)

    def test_ep_varianten_anderer_tracks_zaehlen_nicht(self):
        """Gegenprobe: "Yoshiko - Atonement" bietet nur "Change Will Come
        (Extended version)" und "Rush (Extended Version)" — keine Fassung von
        Atonement."""
        br, result, _, _, lines = _run(
            "Yoshiko", "Atonement", "yoshiko-atonement",
            [_resp(_fixture("produkt_yoshiko_atonement.html"))])
        self.assertIsNone(result)
        self.assertFalse(br.errored)
        self.assertIn("Blackreaper: Keine Extended-Version gefunden", lines)

    def test_ep_variante_anderer_track_im_ep(self):
        """Gegenprobe: "Made For War" gesucht, nur "Push The Limit" hat eine
        Extended-Variante."""
        data = json.loads(_fixture("produkt_made_for_war.json"))
        data["variants"] = [v for v in data["variants"] if not v["title"].startswith("Made For War WAV (Extended")]
        page = _without_meta(_fixture("produkt_let_you_go.html")).replace(
            "Deadly Guns - Let You Go", "Dimitri K - Made For War")
        br, result, _, _, _ = _run(
            "Dimitri K", "Made For War - Radio Edit", "dimitri-k-made-for-war",
            [_resp(page), _resp(json.dumps(data))])
        self.assertIsNone(result)
        self.assertFalse(br.errored)

    def test_kein_varianten_abruf_wenn_der_titel_nicht_passt(self):
        """Der zusaetzliche Abruf kommt erst, wenn alle anderen Pruefungen
        bestanden sind."""
        page = _without_meta(_fixture("produkt_let_you_go.html")).replace("Let You Go", "Feel So Good")
        br, result, _, get, _ = _run(
            "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go", [_resp(page)])
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1)


class TestVariantenNichtLesbar(unittest.TestCase):
    """Lassen sich die Varianten nicht lesen: errored (unvollstaendig), nicht
    "keine Extended-Version" — sonst kaeme der Track still in die Skip-Liste."""

    def _page(self):
        return _resp(_without_meta(_fixture("produkt_let_you_go.html")))

    def test_produkt_js_als_rueckfall(self):
        br, result, url, get, _ = _run(
            "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
            [self._page(), _resp(_fixture("produkt_let_you_go.js"))])
        self.assertEqual(result, url)
        self.assertEqual(get.call_args_list[1].args[0], BASE + "deadly-guns-let-you-go.js")

    def test_kaputtes_json(self):
        for broken in ('{"variants": [', "<html><title>Just a moment...</title></html>", '{"title": "x"}',
                       '{"variants": "WAV (Extended Version)"}'):
            with self.subTest(broken=broken):
                br, result, _, _, lines = _run(
                    "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
                    [self._page(), _resp(broken)])
                self.assertIsNone(result)
                self.assertTrue(br.errored)
                self.assertIn("Blackreaper: Varianten nicht lesbar", lines)
                self.assertNotIn("Blackreaper: Keine Extended-Version gefunden", lines)

    def test_kaputtes_eingebettetes_json_nimmt_den_rueckfall(self):
        html = _fixture("produkt_let_you_go.html").replace('"remote":false}', '"remote":fal')
        br, result, url, get, _ = _run(
            "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
            [_resp(html), _resp(_fixture("produkt_let_you_go.js"))])
        self.assertEqual(result, url)
        self.assertEqual(get.call_count, 2)

    def test_abruf_scheitert(self):
        for second in (_resp("", 404), _resp("", 503), requests.ConnectionError("weg")):
            with self.subTest(second=second):
                br, result, _, _, _ = _run(
                    "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
                    [self._page(), second])
                self.assertIsNone(result)
                self.assertTrue(br.errored)

    def test_gesperrt_bricht_ab(self):
        """429 beim Varianten-Abruf: wie beim Produkt-Abruf Schluss fuer den
        Track (errored, keine weiteren Kandidaten)."""
        lines = []
        br = BlackreaperSearch(log=lines.append)
        urls = [BASE + "deadly-guns-let-you-go", BASE + "deadly-guns-let-you-go-1"]
        with mock.patch.object(br, "_search", return_value=urls), \
             mock.patch.object(br_mod.requests, "get", side_effect=[self._page(), _resp("", 429)]) as get, \
             mock.patch.object(br_mod.traceback, "print_exc"):
            result = br.find_upgrade("Deadly Guns", "Let You Go - Radio Edit", 180)
        self.assertIsNone(result)
        self.assertTrue(br.errored)
        self.assertEqual(get.call_count, 2)


if __name__ == "__main__":
    unittest.main()


def _page_with_variants(name):
    """produkt_let_you_go.html, alle vier Varianten heissen `name`."""
    import re
    return re.sub(r'"public_title":"[^"]*"', lambda _m: '"public_title":' + json.dumps(name),
                  _fixture("produkt_let_you_go.html"))


class TestVarianteTracknameHinterDerKlammer(unittest.TestCase):
    """shops/blackreaper.py _split_variant (ca. Z. 192-206) + _long_variant
    (ca. Z. 228; falscher Fund, 01.12.2026).

    Ursache: Der Split-Regex `\\s*(?=[(\\[])` greift bei 'WAV (Extended
    Version) - Rush' (Format entfernt: '(Extended Version) - Rush') schon an
    Position 0, der Titelteil ist leer, und _long_variant prueft den Track nur
    `if head:`. Ein Trackname HINTER der Mix-Klammer fiel so durch: die
    Extended-Variante des EP-Tracks 'Rush' galt als Upgrade fuer 'Let You Go'.
    Fail-closed: Text ausserhalb der Klammern, der nicht nur aus Mix-Woertern
    besteht, ist ein Titelteil und muss die Pruefung (Schwelle 92) bestehen."""

    FREMD = ("WAV (Extended Version) - Rush", "(Extended Version) Rush WAV",
             "WAV [Extended Version] Rush", "WAV (Extended Version) | Rush",
             "(Extended Version) Rush (WAV)", "WAV (Extended Version - Rush",
             "Let You Go WAV (Extended Version) - Rush")

    def test_fremder_trackname_hinter_der_klammer_ist_kein_upgrade(self):
        for name in self.FREMD:
            with self.subTest(variante=name):
                br, result, _, _, lines = _run(
                    "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
                    [_resp(_page_with_variants(name))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_eigener_trackname_hinter_der_klammer_bleibt_upgrade(self):
        """Gegenprobe: derselbe Aufbau mit dem gesuchten Track findet weiter."""
        for name in ("WAV (Extended Version) - Let You Go", "(Extended Version) Let You Go WAV"):
            with self.subTest(variante=name):
                br, result, url, _, lines = _run(
                    "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
                    [_resp(_page_with_variants(name))])
                self.assertEqual(result, url, lines)
                self.assertFalse(br.errored)

    def test_nur_mix_woerter_ausserhalb_bleibt_upgrade(self):
        """Gegenprobe: ohne Trackname ausserhalb der Klammer aendert sich nichts
        ('WAV (Full Version)', 'WAV (Extended Mix)', unvollstaendige Klammer)."""
        for name in ("WAV (Full Version)", "WAV (Extended Mix)", "Extended Version WAV",
                     "WAV (Extended Version"):
            with self.subTest(variante=name):
                br, result, url, _, lines = _run(
                    "Deadly Guns", "Let You Go - Radio Edit", "deadly-guns-let-you-go",
                    [_resp(_page_with_variants(name))])
                self.assertEqual(result, url, lines)
