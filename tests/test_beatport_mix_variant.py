"""Beatport strikte Mix-Varianten-Treue.

Regression fuer den 'Take Me to the Rave (Festival Mix)'-Fall: der Finder
lieferte kein Upgrade, obwohl Beatport die 'Festival Extended Mix' (laenger,
gleiche Variante) im selben Suchlauf zurueckgibt. Die Track-Dicts hier
entsprechen exakt den Feldern der echten api.beatport.com/v4-Antwort
(track_id / track_name / mix_name / length_ms / artists[].artist_name).

Strikte Treue (Entscheidung): eine spezielle Spotify-Variante ("Festival
Mix") darf NUR durch die Extended-Version DERSELBEN Variante ersetzt werden —
nie durch eine fremde (plain Extended, Techno, Original).
"""

import unittest

from musicautomate.shops.beatport import BeatportSearch


def _track(tid, mix, length_ms):
    return {
        "track_id": tid,
        "track_name": "Take Me to the Rave",
        "mix_name": mix,
        "length_ms": length_ms,
        "artists": [
            {"artist_name": "Pulsedriver"},
            {"artist_name": "Rocco"},
            {"artist_name": "Ninkid"},
        ],
    }


# Reihenfolge wie in der echten Suche: plain 'Extended Mix' steht VOR der
# 'Festival Extended Mix' — ein naiver "nimm die erste laengere"-Fix wuerde
# also faelschlich die plain Extended (194s) statt der Festival Extended (197s)
# nehmen. Der strikte Varianten-Check muss die plain Extended verwerfen.
FULL_RELEASE = [
    _track(18574396, "Extended Mix", 194526),
    _track(29393618, "Festival Mix", 138701),
    _track(29393621, "Festival Extended Mix", 197922),
    _track(18574395, "Original Mix", 139997),
    _track(18647767, "Techno Mix", 123000),
    _track(29393623, "Techno Extended Mix", 204000),
]

SP_TITLE = "Take Me to the Rave - Festival Mix"
SP_LEN = 138
ALL_ARTISTS = ["Rocco", "Pulsedriver", "Ninkid"]


def _make_bp(tracks):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: list(tracks)
    return bp


class BeatportMixVariantTests(unittest.TestCase):
    def test_festival_mix_upgrades_to_festival_extended(self):
        bp = _make_bp(FULL_RELEASE)
        result = bp.find_upgrade("Rocco", SP_TITLE, SP_LEN, all_artists=ALL_ARTISTS)
        self.assertIsNotNone(result, "kein Upgrade gefunden, obwohl Festival Extended Mix existiert")
        url, new_len = result
        self.assertIn("29393621", url, f"falsche Variante gewaehlt: {url}")
        self.assertEqual(new_len, 197)

    def test_no_festival_extended_available_means_no_upgrade(self):
        # Nur plain Extended (laenger, falsche Variante) + Festival Mix (gleich lang).
        # Strikt -> kein Ersatz, obwohl eine laengere (fremde) Version existiert.
        tracks = [
            _track(18574396, "Extended Mix", 194526),
            _track(29393618, "Festival Mix", 138701),
        ]
        bp = _make_bp(tracks)
        result = bp.find_upgrade("Rocco", SP_TITLE, SP_LEN, all_artists=ALL_ARTISTS)
        self.assertIsNone(result, "plain Extended Mix darf keine Festival Mix ersetzen")

    def test_plain_spotify_track_unaffected(self):
        # Ohne spezielle Variante (nackter Titel) gilt die alte Logik: die
        # laengere Extended Mix ist ein gueltiges Upgrade.
        tracks = [
            _track(18574395, "Original Mix", 139997),
            _track(18574396, "Extended Mix", 194526),
        ]
        bp = _make_bp(tracks)
        result = bp.find_upgrade("Rocco", "Take Me to the Rave", SP_LEN, all_artists=ALL_ARTISTS)
        self.assertIsNotNone(result, "nackter Titel sollte weiter die Extended Mix bekommen")
        url, new_len = result
        self.assertEqual(new_len, 194)


if __name__ == "__main__":
    unittest.main()
