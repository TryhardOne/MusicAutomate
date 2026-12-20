"""Laenge nach oben in Bandcamp, Hardtunes, Hypeddit und Blackreaper
(Audit 04.12.2026, QU-05).

Anlass: Nur der Spotify-Schritt kannte eine Obergrenze
(utils.exceeds_max_len). Bandcamp und Hardtunes nahmen jede laengere
Fassung gleichen Titels an, Hypeddit pruefte nur 'kuerzer'. Ein DJ-Mix
oder Album-Stream gleichen Titels war so ein Fund, sobald ihn kein
Mix-Wort verriet; der Track flog aus der Playlist.
Ursache: die Laenge wurde nur nach unten geprueft.
Absicht: dieselbe Regel wie im Kern (utils.exceeds_max_len, keine zweite).

Echter Eintrag: Beatport-Echtlauf 04.12.2026 (aufgezeichnete Antworten,
Fall C201): 'The Road to Redemption' von Radical Redemption, Mix
'Continuous Mix 1', 3577 s — das Album als ein Stueck. Die Spotify-Laenge
des gleichnamigen Titels (180 s) ist angenommen; Spotify fuehrt von dem
Album Stuecke zwischen 52 und 432 s (Korpus C181-C207).
Kein Netz: Suche und Seiten sind Attrappen.
"""

import os
import unittest
from unittest import mock

import requests

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops import hardtunes as ht_mod
from musicautomate.shops import hypeddit as hy_mod
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.hypeddit import HypedditSearch
from tests.test_audit_2026_12_04_blackreaper import BASE, _page, _resp, _run

ARTIST = "Radical Redemption"
TITLE = "The Road to Redemption"
SP_LEN = 180
MIX_LEN = 3577          # echt: Beatport 'Continuous Mix 1'


def _bc(title, mix, length, sp_len=SP_LEN):
    lines = []
    bc = BandcampSearch(log=lines.append)
    url = "https://radicalredemption.bandcamp.com/track/the-road-to-redemption"
    page = {"title": title, "artist": ARTIST, "track_artist": None, "page_artist": ARTIST,
            "length": length, "mix": mix, "length_unreadable": False}
    with mock.patch.object(bc, "_search", return_value=[url]), \
         mock.patch.object(bc, "_parse_page", return_value=page), \
         mock.patch.object(bc_mod.traceback, "print_exc"):
        result = bc.find_upgrade(ARTIST, TITLE, sp_len, all_artists=[ARTIST])
    return bc, result, lines


class TestBandcampObergrenze(unittest.TestCase):
    def test_album_stream_gleichen_titels_ist_kein_fund(self):
        bc, result, lines = _bc(TITLE, None, MIX_LEN)
        self.assertIsNone(result, lines)
        self.assertFalse(bc.errored)
        self.assertTrue(any("zu lang" in line for line in lines), lines)
        self.assertIsNone(bc.not_longer_len)

    def test_continuous_mix_scheitert_schon_am_mix_wort(self):
        """Bestaetigt die Luecke: MIT Mix-Wort verhindert schon die Fassung
        den Fund; die Laenge allein (ohne Mix-Wort) erst seit der Grenze."""
        bc, result, lines = _bc(TITLE, "Continuous Mix 1", MIX_LEN)
        self.assertIsNone(result, lines)

    def test_gegenprobe_extended_innerhalb_der_grenze_bleibt_fund(self):
        for length in (300, 780):          # 780 = 180 + 600 = Grenze
            with self.subTest(length=length):
                bc, result, lines = _bc(TITLE, "Extended Mix", length)
                self.assertIsNotNone(result, lines)
                self.assertEqual(result[1], length)


def _ht_page(h1, length):
    return (f"<html><head><title>{h1} - MP3 and WAV downloads at Hardtunes</title>"
            f'<meta property="music:duration" content="{length}"/></head><body><h1>{h1}</h1></body></html>')


def _ht(h1, length, sp_len=SP_LEN):
    lines = []
    ht = HardtunesSearch(log=lines.append)
    url = "https://www.hardtunes.com/tunes/radical-redemption-the-road-to-redemption/105999"
    resp = mock.Mock(status_code=200, text=_ht_page(h1, length))
    resp.raise_for_status = mock.Mock()
    with mock.patch.object(ht, "_search", return_value=[url]), \
         mock.patch.object(ht_mod.requests, "get", return_value=resp), \
         mock.patch.object(ht_mod.traceback, "print_exc"):
        result = ht.find_upgrade(ARTIST, TITLE, sp_len, all_artists=[ARTIST])
    return ht, result, lines


class TestHardtunesObergrenze(unittest.TestCase):
    def setUp(self):
        HardtunesSearch._rest_pool = None

    def test_album_stream_gleichen_titels_ist_kein_fund(self):
        ht, result, lines = _ht(f"{ARTIST} - {TITLE}", MIX_LEN)
        self.assertIsNone(result, lines)
        self.assertFalse(ht.errored)
        self.assertTrue(any("zu lang" in line for line in lines), lines)
        self.assertIsNone(ht.not_longer_len)

    def test_continuous_mix_mit_mix_wort(self):
        ht, result, lines = _ht(f"{ARTIST} - {TITLE} (Continuous Mix 1)", MIX_LEN)
        self.assertIsNone(result, lines)

    def test_gegenprobe_extended_innerhalb_der_grenze_bleibt_fund(self):
        for length in (300, 780):
            with self.subTest(length=length):
                ht, result, lines = _ht(f"{ARTIST} - {TITLE} (Extended Mix)", length)
                self.assertIsNotNone(result, lines)


SWEAT = os.path.join(os.path.dirname(__file__), "fixtures", "hypeddit", "benefice_sweat_freedl.html")


def _hy(duration_ms, spotify_len=168):
    with open(SWEAT, encoding="utf-8") as fh:
        html = fh.read()
    html = html.replace('value="168000"', f'value="{duration_ms}"')
    lines = []
    hy = HypedditSearch(log=lines.append, spotify_len=spotify_len)
    resp = requests.Response()
    resp.status_code = 200
    resp._content = html.encode("utf-8")
    with mock.patch.object(hy, "_ddg_search", return_value=["https://hypeddit.com/benefice/sweat-freedl"]), \
         mock.patch.object(hy_mod.requests, "get", return_value=resp), \
         mock.patch.object(hy_mod.time, "sleep"):
        found = hy.find_track_url("Benefice", "Sweat", all_artists=["Benefice"])
        resolved = HypedditSearch(log=lines.append, spotify_len=spotify_len)
        gate = resolved.resolve_gate_url("https://hypeddit.com/benefice/sweat-freedl", "Benefice", "Sweat",
                                         all_artists=["Benefice"])
    return hy, found, gate, lines


@unittest.skipUnless(os.path.exists(SWEAT), "Fixture der echten Gate-Seite fehlt")
class TestHypedditObergrenze(unittest.TestCase):
    def test_gate_als_dj_mix_ist_kein_fund(self):
        hy, found, gate, lines = _hy(MIX_LEN * 1000)
        self.assertIsNone(found, lines)
        self.assertIsNone(gate, lines)
        self.assertFalse(hy.errored)
        self.assertTrue(any("zu lang" in line for line in lines), lines)

    def test_gegenprobe_echte_gate_laenge_bleibt_fund(self):
        for ms in (168000, 168000 + 600000):
            with self.subTest(ms=ms):
                hy, found, gate, lines = _hy(ms)
                self.assertIsNotNone(found, lines)
                self.assertIsNotNone(gate, lines)

    def test_logzeile_nennt_nicht_den_erlaubten_wert(self):
        """Vierte Welle (04.12.2026): 768,5 s liegen ueber der Grenze (168 s +
        600 s = 768 s). Abgeschnitten stand 'Gate zu lang (768s)' im Log -
        genau der erlaubte Wert; wie bei SoundCloud wird aufgerundet."""
        hy, found, gate, lines = _hy(768500)
        self.assertIsNone(found, lines)
        self.assertIsNone(gate, lines)
        self.assertFalse(hy.errored)
        self.assertTrue(any("Gate zu lang (769s)" in line for line in lines), lines)
        self.assertFalse(any("(768s)" in line for line in lines), lines)


class TestBlackreaperOhneLaenge(unittest.TestCase):
    """Blackreaper nennt keine Laengen: exceeds_max_len hat dort nichts zu
    pruefen. Ein DJ-/Continuous-Mix scheitert am Mix-Wort (kein langer
    Mix-Typ, utils._LONG_MIX_TYPES) — als Variante wie als Ueberschrift."""

    URL = BASE + "radical-redemption-the-road-to-redemption?_pos=1&_sid=z&_ss=r"

    def test_continuous_und_dj_mix_sind_kein_fund(self):
        for h1, variants in (
            (f"{ARTIST} - {TITLE}", ["WAV (Continuous Mix 1)", "WAV (Radio Edit)"]),
            (f"{ARTIST} - {TITLE}", ["WAV (DJ Mix)", "WAV (Radio Edit)"]),
            (f"{ARTIST} - {TITLE} (Continuous Mix 1)", ["WAV (Extended Version)", "WAV (Radio Edit)"]),
            (f"{ARTIST} - {TITLE} (DJ Mix)", ["WAV (Extended Version)", "WAV (Radio Edit)"]),
        ):
            with self.subTest(h1=h1, variant=variants[0]):
                br, result, _, lines = _run(ARTIST, TITLE, SP_LEN, [self.URL], [_resp(_page(h1, variants))])
                self.assertIsNone(result, lines)


if __name__ == "__main__":
    unittest.main()
