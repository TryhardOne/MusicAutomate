"""Finder-Weg 01.12.2026, Reste (R1, R2) — Hypeddit.

R1: Ein Gate mit '(feat. X)' im Titel galt als anderer Track, obwohl der Gast
    unter den Spotify-Artists steht (und umgekehrt: Gast im Spotify-Titel,
    Gast im Artist-Feld des Gates).
R2: Nach einer Sperre der Gate-Seite (403/429/Timeout) lief trotzdem die
    DDG-Websuche mit bis zu 30 weiteren Hypeddit-Abrufen.

Alle Quellen ohne Netz: _fetch_track_info und search sind gefaelscht.
"""

import unittest
from unittest import mock

import requests

from musicautomate.core import extended_finder as ef_mod
from musicautomate.shops.hypeddit import HypedditSearch
from tests.test_audit_finder_ablauf import _Base, _Nothing

GATE = "https://hypeddit.com/trypd/thecult"
OFF = ("spotify", "beatport", "bandcamp", "hardtunes", "blackreaper")


def _resolve(gate_artist, gate_title, artist, title, all_artists):
    hs = HypedditSearch()
    hs._fetch_track_info = lambda u: {
        "title": gate_title, "artist": gate_artist, "genre": "",
        "uid": "u1", "has_download": True,
    }
    return hs, hs.resolve_gate_url(GATE, artist, title, all_artists=all_artists)


def _http_error(status):
    r = requests.Response()
    r.status_code = status
    return requests.HTTPError(str(status), response=r)


class _SCGate(_Nothing):
    def find_download(self, *_a, **_k):
        self.gate_url = GATE
        return None


# ---------------------------------------------------------------------------
# R1: feat.-Credit im Titel
# ---------------------------------------------------------------------------

class TestR1FeatImGateTitel(unittest.TestCase):
    def test_gast_im_gate_titel_steht_unter_den_spotify_artists(self):
        """R1: 'Trypdø - The Cult (feat. MC Mike)' galt fuer Spotify 'Trypdø, MC Mike -
        The Cult' als anderer Track, obwohl MC Mike ein Spotify-Artist ist."""
        for gate_title in ("The Cult (feat. MC Mike)", "The Cult (ft. MC Mike)",
                           "The Cult [featuring MC Mike]", "The Cult (with MC Mike)",
                           "The Cult feat. MC Mike", "The Cult ft MC Mike"):
            with self.subTest(gate_title=gate_title):
                hs, url = _resolve("Trypdø", gate_title, "Trypdø", "The Cult", ["Trypdø", "MC Mike"])
                self.assertEqual(url, GATE)
                self.assertFalse(hs.errored)

    def test_mehrere_gaeste_alle_belegt(self):
        """R1: auch mehrere Gaeste werden gestrichen, wenn jeder ein Spotify-Artist ist."""
        _, url = _resolve("Trypdø", "The Cult (feat. MC Mike & Benefice)", "Trypdø", "The Cult",
                          ["Trypdø", "MC Mike", "Benefice"])
        self.assertEqual(url, GATE)

    def test_feat_vor_mix_klammer(self):
        """R1: der Gast darf vor einer Mix-Angabe stehen, die Mix-Angabe bleibt Pflicht."""
        _, url = _resolve("Trypdø", "The Cult (feat. MC Mike) (Extended Mix)", "Trypdø",
                          "The Cult - Extended Mix", ["Trypdø", "MC Mike"])
        self.assertEqual(url, GATE)
        _, url = _resolve("Trypdø", "The Cult (feat. MC Mike) (Extended Mix)", "Trypdø",
                          "The Cult", ["Trypdø", "MC Mike"])
        self.assertIsNone(url)

    def test_unbelegter_gast_bleibt_anderer_track(self):
        """R1 (Praezision): ein Gast, der kein Spotify-Artist ist, bleibt stehen."""
        faelle = [
            ("The Cult (feat. Fremder)", ["Trypdø", "MC Mike"]),
            ("The Cult (feat. MC Mike & Fremder)", ["Trypdø", "MC Mike"]),
            ("The Cult (feat. MC Mike)", ["Trypdø"]),
            ("The Cult feat. Fremder", ["Trypdø"]),
        ]
        for gate_title, artists in faelle:
            with self.subTest(gate_title=gate_title, artists=artists):
                hs, url = _resolve("Trypdø", gate_title, "Trypdø", "The Cult", artists)
                self.assertIsNone(url)
                self.assertFalse(hs.errored)

    def test_with_ohne_klammer_ist_titelwort(self):
        """R1 (Praezision): ein 'with' ohne Klammer ist ein Titelwort ('Stay With Me'),
        kein Gast-Credit — 'Stay with Me' bleibt ein anderer Track als 'Stay'."""
        _, url = _resolve("Trypdø", "Stay with Me", "Trypdø", "Stay", ["Trypdø", "Me"])
        self.assertIsNone(url)


class TestR1FeatImSpotifyTitel(unittest.TestCase):
    def test_gast_im_spotify_titel_steht_im_gate_artist(self):
        """R1 (Gegenrichtung): Spotify 'The Cult (feat. MC Mike)' traf das Gate
        'Trypdø & MC Mike - The Cult' nicht."""
        for gate_artist in ("Trypdø & MC Mike", "Trypdø feat. MC Mike", "Trypdø, MC Mike"):
            with self.subTest(gate_artist=gate_artist):
                _, url = _resolve(gate_artist, "The Cult", "Trypdø", "The Cult (feat. MC Mike)", ["Trypdø"])
                self.assertEqual(url, GATE)

    def test_gast_nicht_im_gate_artist_bleibt_anderer_track(self):
        """R1 (Praezision): steht der Gast nicht im Gate-Artist, bleibt er Teil des Titels."""
        for gate_artist in ("Trypdø", "Trypdø & Fremder"):
            with self.subTest(gate_artist=gate_artist):
                _, url = _resolve(gate_artist, "The Cult", "Trypdø", "The Cult (feat. MC Mike)", ["Trypdø"])
                self.assertIsNone(url)

    def test_fremder_artist_neben_dem_gast_bleibt_fremd(self):
        """R1 (Praezision): 'Trypdø & MC Mike & Fremder' ist eine andere Collab."""
        _, url = _resolve("Trypdø & MC Mike & Fremder", "The Cult", "Trypdø",
                          "The Cult (feat. MC Mike)", ["Trypdø"])
        self.assertIsNone(url)

    def test_feat_auf_beiden_seiten_bleibt_fund(self):
        """R1: tragen beide Titel denselben Gast, passt es wie bisher."""
        _, url = _resolve("Trypdø", "The Cult (feat. MC Mike)", "Trypdø", "The Cult (feat. MC Mike)",
                          ["Trypdø", "MC Mike"])
        self.assertEqual(url, GATE)


class TestR1Finder(_Base):
    def test_finder_meldet_fund_statt_skip_liste(self):
        """R1: der nachgestellte Ablauf — vorher ging der Fund
        verloren und der Track kam in die Skip-Liste."""

        class _HY(HypedditSearch):
            @staticmethod
            def _fetch_track_info(_url):
                return {"title": "The Cult (feat. MC Mike)", "artist": "Trypdø", "genre": "",
                        "uid": "z", "has_download": True}

            def search(self, *_a, **_k):
                return []

        ef_mod.SoundCloudSearch = _SCGate
        ef_mod.HypedditSearch = _HY
        f = self.finder(off=OFF)
        track = {"id": "T", "name": "The Cult", "duration_ms": 200000,
                 "artists": [{"name": "Trypdø", "id": "0"}, {"name": "MC Mike", "id": "1"}]}
        r = f._process_track(mock.Mock(), "PL", track, 1, 1)
        self.assertEqual(r, "found")
        self.assertEqual(self.skip_calls, [])


# ---------------------------------------------------------------------------
# R2: Sperre der Gate-Seite
# ---------------------------------------------------------------------------

class TestR2GateSperre(_Base):
    def _run(self, exc):
        calls = {"search": 0}

        class _HY(HypedditSearch):
            @staticmethod
            def _fetch_track_info(_url):
                raise exc

            def search(self, *_a, **_k):
                calls["search"] += 1
                return []

        ef_mod.SoundCloudSearch = _SCGate
        ef_mod.HypedditSearch = _HY
        f = self.finder(off=OFF)
        track = {"id": "T", "name": "The Cult", "duration_ms": 200000,
                 "artists": [{"name": "Trypdø", "id": "0"}]}
        r = f._process_track(mock.Mock(), "PL", track, 1, 1)
        return r, calls["search"]

    def test_sperre_ueberspringt_websuche(self):
        """R2: nach 403/429/Timeout der Gate-Seite lief trotzdem die DDG-Suche
        mit weiteren Hypeddit-Abrufen gegen den sperrenden Shop."""
        for exc in (_http_error(429), _http_error(403), requests.Timeout("t")):
            with self.subTest(exc=repr(exc)):
                self.skip_calls.clear()
                r, n = self._run(exc)
                self.assertEqual(n, 0, "keine Websuche nach Sperre")
                self.assertEqual(r, "error")
                self.assertEqual(self.skip_calls, [])

    def test_http_500_und_parserfehler_sperren_nicht(self):
        """R2: ein HTTP 500 oder Parserfehler einer einzelnen Gate-Seite ist keine
        Sperre — die Websuche laeuft, errored bleibt (keine Skip-Liste)."""
        for exc in (_http_error(500), ValueError("kaputtes JSON")):
            with self.subTest(exc=repr(exc)):
                self.skip_calls.clear()
                r, n = self._run(exc)
                self.assertEqual(n, 1, "Websuche muss laufen")
                self.assertEqual(r, "error")
                self.assertEqual(self.skip_calls, [])

    def test_404_ist_keine_sperre(self):
        """R2: Gate geloescht (404) — Websuche regulaer, kein Fehler."""
        r, n = self._run(_http_error(404))
        self.assertEqual(n, 1)
        self.assertEqual(r, "not_found")


class TestR2Attribut(unittest.TestCase):
    def test_blocked_nur_bei_sperre(self):
        """R2: resolve_gate_url merkt sich eine Sperre getrennt von errored."""
        for exc, gesperrt in ((_http_error(429), True), (_http_error(403), True),
                              (requests.Timeout("t"), True), (_http_error(500), False),
                              (ValueError("x"), False)):
            with self.subTest(exc=repr(exc)):
                hs = HypedditSearch()

                def boom(_u, _e=exc):
                    raise _e
                hs._fetch_track_info = boom
                self.assertIsNone(hs.resolve_gate_url(GATE, "Trypdø", "The Cult", all_artists=["Trypdø"]))
                self.assertTrue(hs.errored)
                self.assertEqual(hs.blocked, gesperrt)


if __name__ == "__main__":
    unittest.main()
