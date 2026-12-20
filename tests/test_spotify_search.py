"""SpotifySearch Artist-Korroboration.

Regression fuer den 'MBK - Paranoia'-Fall (2026-08-30): Der Spotify-Schritt
akzeptierte 'Mbk Heem - Paranoia' (185s, komplett anderer Song/Artist) als
"laengere Version" von 'MBK, WetNLoud - Paranoia' (157s), weil
fuzz.token_set_ratio bei Token-Teilmengen ('mbk' in 'mbk heem') immer 100
liefert. Der falsche Track landete via Playlist-Swap im Zotify-Download.

Erwartung: Ein fremder Artist, der den Quell-Artist nur als Namens-Praefix
enthaelt, wird verworfen. Der Artikel 'The' bleibt harmlos; ein
Country-Suffix ('HU') nur, wenn es auf beiden Seiten steht (SP-01). Zusaetzlich muessen ALLE Quell-Artists im
Kandidaten wiederzufinden sein (Korroboration wie beim Beatport-Schritt).
"""

import unittest

from musicautomate.shops.spotify_search import SpotifySearch


def _item(tid, name, dur_s, artists):
    return {
        "id": tid,
        "name": name,
        "duration_ms": dur_s * 1000,
        "artists": [{"name": a} for a in artists],
        "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"},
    }


class _FakeSpotify:
    """Minimaler spotipy-Ersatz: liefert vorgegebene Search-Items."""

    def __init__(self, items):
        self._items = items

    def search(self, q, type="track", limit=50):
        return {"tracks": {"items": self._items}}


class TestArtistKorroboration(unittest.TestCase):
    def test_fremder_artist_mit_namens_praefix_wird_verworfen(self):
        # Der Original-Bug: 'Mbk Heem' ist NICHT 'MBK'.
        sp = _FakeSpotify([
            _item("6RadKwN3cZNePpNgJYtXnA", "Paranoia", 185, ["Mbk Heem"]),
        ])
        sps = SpotifySearch(sp)
        self.assertIsNone(sps.find_upgrade("MBK", "Paranoia", 157))

    def test_fehlender_feature_artist_wird_verworfen(self):
        # Quelle hat zwei Artists, Kandidat nennt nur einen -> keine
        # Korroboration, verwerfen (Praezision vor Recall).
        sp = _FakeSpotify([
            _item("cand1", "Paranoia - Extended Mix", 200, ["MBK"]),
        ])
        sps = SpotifySearch(sp)
        self.assertIsNone(sps.find_upgrade(
            "MBK", "Paranoia", 157, all_artists=["MBK", "WetNLoud"],
        ))

    def test_echtes_upgrade_mit_gleicher_besetzung_passiert(self):
        sp = _FakeSpotify([
            _item("cand1", "Paranoia - Extended Mix", 200, ["MBK", "WetNLoud"]),
        ])
        sps = SpotifySearch(sp)
        result = sps.find_upgrade(
            "MBK", "Paranoia", 157, all_artists=["MBK", "WetNLoud"],
        )
        self.assertIsNotNone(result)
        self.assertEqual(result[2], "cand1")

    def test_country_suffix_nur_wenn_beidseits_gleich(self):
        # Spotify-Name gegen Spotify-Name: 'DubVibe (HU)' und 'DubVibe' sind
        # zwei Profile (Audit 04.12.2026, SP-01: 'DBL' vs 'dBL (UK)'). Das
        # gleiche Kuerzel auf beiden Seiten passt weiter.
        sp = _FakeSpotify([
            _item("cand1", "Fever - Extended Mix", 300, ["DubVibe"]),
        ])
        self.assertIsNone(SpotifySearch(sp).find_upgrade("DubVibe (HU)", "Fever", 200))
        sp = _FakeSpotify([
            _item("cand1", "Fever - Extended Mix", 300, ["DubVibe (HU)"]),
        ])
        self.assertIsNotNone(SpotifySearch(sp).find_upgrade("DubVibe (HU)", "Fever", 200))

    def test_the_praefix_matcht_weiterhin(self):
        sp = _FakeSpotify([
            _item("cand1", "Reboot.exe - Extended Mix", 300, ["The YellowHeads"]),
        ])
        sps = SpotifySearch(sp)
        result = sps.find_upgrade("YellowHeads", "Reboot.exe", 200)
        self.assertIsNotNone(result)


if __name__ == "__main__":
    unittest.main()
