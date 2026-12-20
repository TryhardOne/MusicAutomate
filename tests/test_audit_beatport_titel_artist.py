"""Beatport Titel- und Artist-Filter (Audit 30.11.2026)."""

import unittest

from musicautomate.shops.beatport import BeatportSearch


def _tr(tid, name, mix, length_s, artists):
    return {"track_id": tid, "track_name": name, "mix_name": mix,
            "length_ms": length_s * 1000,
            "artists": [{"artist_name": a} for a in artists]}


def _find(artist, sp_title, sp_len, tracks, all_artists=None):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: list(tracks)
    bp._search_releases = lambda q: []
    return bp, bp.find_upgrade(artist, sp_title, sp_len, all_artists=all_artists or [artist])


class TestBefund4EinzahlMehrzahl(unittest.TestCase):
    """Audit 30.11.2026, beatport.py:325: Titel-Fuzz > 90 liess Singular/Plural
    ('Warrior'/'Warriors') als denselben Titel durch, ein anderes Lied desselben
    Artists ersetzte den Track."""

    PAARE = (("Warrior", "Warriors"), ("Ghost", "Ghosts"), ("Angel", "Angels"),
             ("Legend", "Legends"), ("Monster", "Monsters"), ("Believe", "Believer"),
             ("Superstar", "Superstars"), ("Warriors", "Warrior"),
             ("Rise Of The Warrior", "Rise Of The Warriors"))

    def test_anderes_lied_ist_kein_fund(self):
        for sp, other in self.PAARE:
            with self.subTest(sp=sp, other=other):
                _bp, res = _find("Artist X", sp, 200, [_tr(1, other, "Extended Mix", 330, ["Artist X"])])
                self.assertIsNone(res)

    def test_radioactive_ist_nicht_active(self):
        # Kern-Phase: clean_base_title verstuemmelt nicht mehr (schon erledigt).
        _bp, res = _find("Artist X", "Radioactive", 200, [_tr(1, "Active", "Extended Mix", 330, ["Artist X"])])
        self.assertIsNone(res)

    def test_waechter_schreibvarianten_bleiben_fund(self):
        for sp, bp_name in (("Warrior", "Warrior"), ("Rock n Roll", "Rock 'n' Roll"),
                            ("Take Me To The Rave", "Take Me to the Rave")):
            with self.subTest(sp=sp, bp_name=bp_name):
                _bp, res = _find("Artist X", sp, 200, [_tr(1, bp_name, "Extended Mix", 330, ["Artist X"])])
                self.assertIsNotNone(res)


class TestBefund9NurCoArtistAufBeatport(unittest.TestCase):
    """Audit 30.11.2026, beatport.py:412: der Artist-Filter pruefte nur den
    Spotify-Erst-Artist; ein Release, das Beatport nur unter dem Co-Artist
    fuehrt, ging ohne Fehler in die Skip-Liste."""

    def test_co_artist_allein_reicht(self):
        tracks = [_tr(1, "Paranoia", "Extended Mix", 330, ["Gizmo & Mac"])]
        bp, res = _find("sin:port", "Paranoia", 200, tracks, ["sin:port", "Gizmo & Mac"])
        self.assertEqual(res, ("https://www.beatport.com/track/paranoia/1", 330))

    def test_duo_auf_beatport_einzeln_gelistet(self):
        for duo, einzeln in (("Dimitri Vegas & Like Mike", ["Dimitri Vegas", "Like Mike"]),
                             ("D-Block & S-te-Fan", ["D-Block", "S-te-Fan"])):
            with self.subTest(duo=duo):
                _bp, res = _find(duo, "Paranoia", 200, [_tr(1, "Paranoia", "Extended Mix", 330, einzeln)])
                self.assertIsNotNone(res)

    def test_release_filter_nimmt_co_artist(self):
        bp = BeatportSearch(log=lambda _m: None, auth=object())
        rel = {"release_id": 1, "name": "Paranoia", "release_date": "2023-10-31",
               "artists": [{"artist_name": "Gizmo & Mac"}]}
        self.assertEqual(bp._filter_releases_by_artist([rel], "sin:port", ["sin:port", "Gizmo & Mac"]), [rel])

    def test_waechter_fremder_artist_bleibt_fremd(self):
        for bp_artists in (["Mbk Heem"], ["Dimitri Vegas"], ["Gizmo"], ["Like Mike", "Someone"]):
            with self.subTest(bp_artists=bp_artists):
                tracks = [_tr(1, "Paranoia", "Extended Mix", 330, bp_artists)]
                _bp, res = _find("Dimitri Vegas & Like Mike", "Paranoia", 200, tracks,
                                 ["Dimitri Vegas & Like Mike", "MBK"])
                self.assertIsNone(res)


if __name__ == "__main__":
    unittest.main()
