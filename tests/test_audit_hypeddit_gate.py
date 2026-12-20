"""Audit 30.11.2026, hypeddit.py:383/384: resolve_gate_url
nahm eine von SoundCloud gelieferte Gate-URL blind als Fund, sobald die Seite
ein step_array hatte. Titel und Artist aus jsonGateData lagen vor, wurden aber
nie mit dem Spotify-Track verglichen — ein fremdes Gate ('Recalibrated' statt
'Recalibrate', altes Gate eines anderen Tracks) wurde als '(hypeddit)' gemeldet
und der Track aus der Playlist entfernt.

Jetzt gilt dieselbe Identitaetspruefung wie in find_track_url (Pass 1/2/2b).
Bei Abweichung: None OHNE errored, der Finder faellt auf die DDG-Suche zurueck.
"""

import unittest
from unittest import mock

from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops.hypeddit import HypedditSearch

GATE = "https://hypeddit.com/kaiserdisco/recalibrated"


def _resolve(gate_artist, gate_title, artist, title, all_artists=None, has_download=True):
    hs = HypedditSearch()
    hs._fetch_track_info = lambda u: {
        "title": gate_title, "artist": gate_artist, "genre": "",
        "uid": "u1", "has_download": has_download,
    }
    return hs, hs.resolve_gate_url(GATE, artist, title, all_artists=all_artists)


class TestGateGehoertZumTrack(unittest.TestCase):
    def test_fremder_titel_desselben_artists_ist_kein_fund(self):
        """Audit 30.11.2026, hypeddit.py:383: 'Recalibrated' wurde fuer
        'Recalibrate' als Fund uebernommen."""
        paare = [("Recalibrate", "Recalibrated"), ("Halloween", "Halloweenie"),
                 ("Moonlight", "Moonlights"), ("Lose Control", "Lost Control"),
                 ("Higher", "Highers")]
        for sp, gate in paare:
            with self.subTest(sp=sp, gate=gate):
                hs, url = _resolve("Kaiserdisco", gate, "Kaiserdisco", sp, ["Kaiserdisco"])
                self.assertIsNone(url)
                self.assertFalse(hs.errored, "Fremdes Gate ist kein Netzfehler")

    def test_altes_gate_eines_fremden_artists_ist_kein_fund(self):
        """Audit 30.11.2026, hypeddit.py:384: purchase_url zeigte auf das Gate
        'Somebody Else - Old Track' und galt als Fund."""
        hs, url = _resolve("Somebody Else", "Old Track", "Kaiserdisco", "Recalibrate", ["Kaiserdisco"])
        self.assertIsNone(url)
        self.assertFalse(hs.errored)

    def test_remix_eines_anderen_ist_kein_fund(self):
        """Audit 30.11.2026, hypeddit.py:383: auch ein Gate fuer eine andere
        Fassung desselben Titels darf nicht als Fund durchgehen."""
        hs, url = _resolve("Kaiserdisco", "Recalibrate (X Remix)", "Kaiserdisco", "Recalibrate")
        self.assertIsNone(url)

    def test_ohne_track_angaben_kein_fund(self):
        """Audit 30.11.2026, hypeddit.py:384: ohne Artist/Titel ist das Gate
        nicht pruefbar -> fail-closed (kein Fund, kein errored)."""
        hs = HypedditSearch()
        hs._fetch_track_info = lambda u: {"title": "Old Track", "artist": "Somebody Else",
                                          "genre": "", "uid": "", "has_download": True}
        self.assertIsNone(hs.resolve_gate_url(GATE))
        self.assertFalse(hs.errored)

    def test_gate_ohne_titel_kein_fund(self):
        """Audit 30.11.2026, hypeddit.py:384: Gate-Daten ohne Titel/Artist sind
        nicht verwertbar -> DDG-Rueckfall, errored bleibt False."""
        hs, url = _resolve("", "", "Kaiserdisco", "Recalibrate")
        self.assertIsNone(url)
        self.assertFalse(hs.errored)


class TestRichtigesGateBleibtFund(unittest.TestCase):
    def test_trypdo_the_cult(self):
        """Der Fall, fuer den resolve_gate_url gebaut wurde, passt weiter."""
        _, url = _resolve("Trypdo", "The Cult", "Trypdø", "The Cult", ["Trypdø"])
        self.assertEqual(url, GATE)

    def test_klammer_und_original_mix_formen(self):
        """Dazu: Bindestrich- gegen Klammerform passt."""
        faelle = [("Recalibrate - Original Mix", "Recalibrate (Original Mix)"),
                  ("Recalibrate - Original Mix", "Recalibrate"),
                  ("Recalibrate - Original Mix", "Recalibrate [FREE DOWNLOAD]"),
                  ("Halloween - Sub Zero Project Remix", "Halloween (Sub Zero Project Remix)")]
        for sp, gate in faelle:
            with self.subTest(sp=sp, gate=gate):
                _, url = _resolve("Kaiserdisco", gate, "Kaiserdisco", sp, ["Kaiserdisco"])
                self.assertEqual(url, GATE)

    def test_remixer_als_artist_pass_2(self):
        _, url = _resolve("Some Remixer", "Kaiserdisco - Recalibrate (Some Remixer Bootleg)",
                          "Kaiserdisco", "Recalibrate (Some Remixer Bootleg)")
        self.assertEqual(url, GATE)

    def test_collab_credit_im_titel_pass_2b(self):
        _, url = _resolve("Uploader", "Benefice & Enfor - Halloween",
                          "Benefice", "Halloween", ["Benefice", "Enfor"])
        self.assertEqual(url, GATE)

    def test_kein_download_bleibt_none(self):
        _, url = _resolve("Kaiserdisco", "Recalibrate", "Kaiserdisco", "Recalibrate", has_download=False)
        self.assertIsNone(url)


class TestLogTexte(unittest.TestCase):
    def test_abweichung_wird_geloggt(self):
        logs = []
        hs = HypedditSearch(log=logs.append)
        hs._fetch_track_info = lambda u: {"title": "Old Track", "artist": "Somebody Else",
                                          "genre": "", "uid": "", "has_download": True}
        with mock.patch.object(hyp_mod, "t", side_effect=lambda s: s):
            hs.resolve_gate_url(GATE, "Kaiserdisco", "Recalibrate")
        self.assertTrue(any("anderen Track" in line for line in logs), logs)


if __name__ == "__main__":
    unittest.main()
