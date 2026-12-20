"""BeatportSearch.find_genre: Genre eines Tracks aus derselben Suche wie der
Finder, aber ohne Laengenbedingung. Artist, Titel und Remixer muessen passen;
Extended, Original und Radio Edit sind gleichwertig."""

import unittest
from unittest import mock

import requests

from musicautomate.shops import beatport as bp_mod
from musicautomate.shops.beatport import BeatportSearch


class _Auth:
    def get_access_token(self):
        return "tok"

    def invalidate(self):
        pass

    def pause(self, status):
        pass


def _bp(artist, name, mix="Original Mix", genre="Hard Techno", sub=None, tid=1, length_ms=300000):
    return {
        "track_id": tid, "name": name, "mix_name": mix, "length_ms": length_ms,
        "artists": [{"artist_name": a} for a in (artist if isinstance(artist, list) else [artist])],
        "genre": {"name": genre} if genre else None,
        "sub_genre": {"name": sub} if sub else None,
    }


def _resp(status, payload=None):
    fake = mock.Mock(status_code=status, text="")
    fake.json.return_value = payload if payload is not None else {}
    return fake


class FindGenreTests(unittest.TestCase):
    def _find(self, artist, title, *answers):
        bp = BeatportSearch(log=lambda _m: None, auth=_Auth())
        calls = []

        def search(query):
            calls.append(query)
            return answers[len(calls) - 1] if len(calls) <= len(answers) else []

        with mock.patch.object(bp, "_search", side_effect=search), \
             mock.patch.object(bp, "_search_releases", side_effect=AssertionError("kein Release-Rueckfall")):
            result = bp.find_genre(artist, title)
        return bp, result, calls

    def test_treffer(self):
        bp, genre, calls = self._find("Sara Landry", "Legion (Extended Mix)",
                                      [_bp("Sara Landry", "Legion", "Extended Mix", "Hard Techno")])
        self.assertEqual(genre, "Hard Techno")
        self.assertFalse(bp.errored)
        self.assertEqual(len(calls), 1)

    def test_sub_genre_vor_genre(self):
        _bp_, genre, _c = self._find("A", "Song", [_bp("A", "Song", genre="Techno (Peak Time / Driving)", sub="Peak Time")])
        self.assertEqual(genre, "Peak Time")

    def test_sub_genre_ohne_regel_nimmt_das_genre(self):
        _bp_, genre, _c = self._find("A", "Song", [_bp("A", "Song", genre="Hard Dance / Hardcore / Neo Rave", sub="Neo Rave")])
        self.assertEqual(genre, "Hard Dance / Hardcore / Neo Rave")

    def test_sammelwert_bleibt_auch_mit_sub_genre(self):
        # Messung 15.12.2026: Sub-Genre 'Hardstyle' unter dem Sammelwert war
        # beim gemessenen Track Hardcore; die Abstimmung behandelt den Sammelwert eigens.
        _bp_, genre, _c = self._find("A", "Song", [_bp("A", "Song", genre="Hard Dance / Hardcore / Neo Rave", sub="Hardstyle")])
        self.assertEqual(genre, "Hard Dance / Hardcore / Neo Rave")

    def test_extended_statt_original(self):
        _bp_, genre, _c = self._find("A", "Song (Original Mix)", [_bp("A", "Song", "Extended Mix", "Hardstyle")])
        self.assertEqual(genre, "Hardstyle")

    def test_original_statt_extended(self):
        # Kein Laengen-Upgrade gesucht: auch die kuerzere Fassung nennt das Genre.
        _bp_, genre, _c = self._find("A", "Song (Extended Mix)", [_bp("A", "Song", "Original Mix", "Hardstyle")])
        self.assertEqual(genre, "Hardstyle")
        _bp_, genre, _c = self._find("A", "Song (Extended Mix)", [_bp("A", "Song", "Radio Edit", "Hardstyle")])
        self.assertEqual(genre, "Hardstyle")

    def test_kuerzere_fassung_ohne_laenge(self):
        _bp_, genre, _c = self._find("A", "Song", [_bp("A", "Song", "Original Mix", "Hardstyle", length_ms=None)])
        self.assertEqual(genre, "Hardstyle")

    def test_anderer_remixer(self):
        bp, genre, calls = self._find("A", "Song (B Remix)", [_bp("A", "Song", "C Remix", "Hardcore")])
        self.assertIsNone(genre)
        self.assertFalse(bp.errored)

    def test_remix_gegen_original(self):
        _bp_, genre, _c = self._find("A", "Song (B Remix)", [_bp("A", "Song", "Extended Mix", "Hardcore")])
        self.assertIsNone(genre)
        _bp_, genre, _c = self._find("A", "Song", [_bp("A", "Song", "B Remix", "Hardcore")])
        self.assertIsNone(genre)

    def test_richtiger_remixer(self):
        _bp_, genre, _c = self._find("A", "Song (B Remix)", [
            _bp("A", "Song", "C Remix", "Hardcore", tid=1),
            _bp("A", "Song", "B Extended Remix", "Hard Techno", tid=2),
        ])
        self.assertEqual(genre, "Hard Techno")

    def test_extended_im_namen_des_remixes(self):
        for title, mix in (("Song (B Extended Remix)", "B Remix"), ("Song (B Remix)", "B Extended Remix"),
                           ("Song (Da Tweekaz Extended Remix)", "Da Tweekaz Remix"),
                           ("Song (B Remix - Extended)", "B Remix")):
            with self.subTest(title=title, mix=mix):
                _bp_, genre, _c = self._find("A", title, [_bp("A", "Song", mix, "Hard Techno")])
                self.assertEqual(genre, "Hard Techno")
        _bp_, genre, _c = self._find("A", "Song (B Extended Remix)", [_bp("A", "Song", "C Remix", "Hardcore")])
        self.assertIsNone(genre)
        _bp_, genre, _c = self._find("A", "Song (B Extended Remix)", [_bp("A", "Song", "Extended Mix", "Hardcore")])
        self.assertIsNone(genre)

    def test_gleichnamiger_titel_eines_anderen_artists(self):
        bp, genre, calls = self._find("A", "Song", [_bp("Somebody Else", "Song", genre="House")],
                                      [_bp("Somebody Else", "Song", genre="House")])
        self.assertIsNone(genre)
        self.assertFalse(bp.errored)
        self.assertEqual(len(calls), 2, "hoechstens zwei Suchanfragen, kein Release-Rueckfall")

    def test_verworfene_treffer_fuellen_das_log_nicht(self):
        """15.12.2026: 16 Tracks ergaben 425 Zeilen 'BP Artist mismatch' u. ae."""
        lines = []
        bp = BeatportSearch(log=lines.append, auth=_Auth())
        found = [_bp(f"Somebody {i}", "Song", tid=i) for i in range(20)] + [_bp("A", f"Other {i}", tid=50 + i)
                                                                            for i in range(20)]
        with mock.patch.object(bp, "_search", return_value=found + [_bp("A", "Song", genre="Hardcore", tid=99)]):
            self.assertEqual(bp.find_genre("A", "Song"), "Hardcore")
            self.assertLessEqual(len(lines), 2, lines)
            lines.clear()
            # Der Finder loggt danach wieder jeden Kandidaten.
            bp._filter_by_artist(found, "A", None)
            self.assertGreaterEqual(len(lines), 20)

    def test_mehrere_artists_im_tag(self):
        bp, genre, calls = self._find("A, B & C", "Song", [_bp(["B"], "Song", genre="Hardcore")])
        self.assertEqual(genre, "Hardcore")
        self.assertTrue(calls[0].startswith("A "), calls)

    def test_umlaute_im_artist(self):
        _bp_, genre, _c = self._find("AMØN", "Fløw", [_bp("AMØN", "Fløw", genre="Hard Techno")])
        self.assertEqual(genre, "Hard Techno")

    def test_anderer_titel(self):
        _bp_, genre, _c = self._find("A", "Song", [_bp("A", "Other Song")])
        self.assertIsNone(genre)

    def test_zweite_suche_findet(self):
        _bp_, genre, calls = self._find("A", "Song", [], [_bp("A", "Song", genre="Bass House")])
        self.assertEqual(genre, "Bass House")
        self.assertEqual(len(calls), 2)

    def test_ohne_genre_feld(self):
        bp, genre, _c = self._find("A", "Song", [_bp("A", "Song", genre=None)])
        self.assertIsNone(genre)
        self.assertFalse(bp.errored)

    def test_leerer_titel(self):
        bp, genre, calls = self._find("A", "Extended Mix")
        self.assertIsNone(genre)
        self.assertEqual(calls, [])

    def test_suchfehler_ist_errored(self):
        bp, genre, _c = self._find("A", "Song", None)
        self.assertIsNone(genre)
        self.assertTrue(bp.errored)
        bp, genre, _c = self._find("A", "Song", [], None)
        self.assertIsNone(genre)
        self.assertTrue(bp.errored)

    def test_errored_wird_je_aufruf_zurueckgesetzt(self):
        bp = BeatportSearch(log=lambda _m: None, auth=_Auth())
        with mock.patch.object(bp, "_search", return_value=None):
            bp.find_genre("A", "Song")
        self.assertTrue(bp.errored)
        with mock.patch.object(bp, "_search", return_value=[_bp("A", "Song")]):
            self.assertEqual(bp.find_genre("A", "Song"), "Hard Techno")
        self.assertFalse(bp.errored)


class FindGenreHttpTests(unittest.TestCase):
    def _find(self, **get_mock):
        bp = BeatportSearch(log=lambda _m: None, auth=_Auth())
        with mock.patch.object(bp_mod.requests, "get", **get_mock) as get:
            result = bp.find_genre("A", "Song")
        return bp, result, get

    def test_401_ist_errored(self):
        bp, result, _get = self._find(return_value=_resp(401))
        self.assertIsNone(result)
        self.assertTrue(bp.errored)

    def test_429_ist_errored(self):
        bp, result, _get = self._find(return_value=_resp(429))
        self.assertIsNone(result)
        self.assertTrue(bp.errored)

    def test_netzfehler_ist_errored(self):
        bp, result, _get = self._find(side_effect=requests.ConnectionError("weg"))
        self.assertIsNone(result)
        self.assertTrue(bp.errored)

    def test_echte_antwort(self):
        payload = {"tracks": [_bp("A", "Song", "Extended Mix", "Techno (Raw / Deep / Hypnotic)", sub="Deep")]}
        bp, result, get = self._find(return_value=_resp(200, payload))
        self.assertEqual(result, "Techno (Raw / Deep / Hypnotic)")
        self.assertFalse(bp.errored)
        self.assertEqual(get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
