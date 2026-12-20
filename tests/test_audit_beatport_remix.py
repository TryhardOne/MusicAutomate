"""Beatport Hidden-Remix-Pfad (Audit 30.11.2026).

find_upgrade vermutet bei jeder Collab ohne Remix im Spotify-Titel einen
"stillen" Remix eines Co-Artists und zieht passende Beatport-Remixe vor.
Die Tests stellen den Ablauf mit gestubbter Suche nach (kein Netz).
"""

import unittest

from musicautomate.shops.beatport import BeatportSearch


def _tr(tid, mix, length_s, artists=("Artist X",), name="Song"):
    return {"track_id": tid, "track_name": name, "mix_name": mix,
            "length_ms": length_s * 1000,
            "artists": [{"artist_name": a} for a in artists]}


def _find(sp_title, sp_len, tracks, all_artists, artist="Artist X"):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: list(tracks)
    bp._search_releases = lambda q: []
    return bp.find_upgrade(artist, sp_title, sp_len, all_artists=all_artists)


EXT = "https://www.beatport.com/track/song/1"
OTHER = "https://www.beatport.com/track/song/2"


class TestBefund1CoArtistAlsTeilstring(unittest.TestCase):
    """Audit 30.11.2026, beatport.py:284: der Co-Artist wurde per Teilstring im
    Remix-Namen gesucht; 'Kai' passte zu 'Kaiser Remix' und der fremde Remix
    ersetzte den Track vor dem echten Extended Mix."""

    PAARE = (("Kai", "Kaiser Remix"), ("Ian", "Brian Remix"), ("Ida", "Davida Remix"),
             ("Rio", "Mario Remix"), ("Ron", "Aaron Remix"), ("Kim", "Kimberly Remix"),
             ("Mike", "Mike Williams Remix"), ("Ava", "Ava Max Remix"),
             ("Eli", "Elias Extended Remix"), ("Mi", "Zed Remix"), ("X", "Zed Remix"))

    def test_fremder_remix_verliert_gegen_extended_mix(self):
        for co, mix in self.PAARE:
            with self.subTest(co=co, mix=mix):
                tracks = [_tr(1, "Extended Mix", 400), _tr(2, mix, 410)]
                self.assertEqual(_find("Song", 180, tracks, ["Artist X", co]), (EXT, 400))

    def test_fremder_remix_allein_ist_kein_fund(self):
        for co, mix in self.PAARE:
            with self.subTest(co=co, mix=mix):
                self.assertIsNone(_find("Song", 180, [_tr(2, mix, 410)], ["Artist X", co]))

    def test_waechter_echter_hidden_remix_bleibt_bevorzugt(self):
        # Kommentiert gewollt: Spotify zeigt den Remixer nur als Artist.
        for mix in ("Kai Remix", "Kai Extended Remix", "Kai Remix (Extended)"):
            with self.subTest(mix=mix):
                tracks = [_tr(1, "Extended Mix", 400), _tr(2, mix, 410)]
                self.assertEqual(_find("Song", 180, tracks, ["Artist X", "Kai"]), (OTHER, 410))

    def test_waechter_mehrere_remixer(self):
        tracks = [_tr(1, "Extended Mix", 400), _tr(2, "Kai & Bob Remix", 410)]
        self.assertEqual(_find("Song", 180, tracks, ["Artist X", "Kai", "Bob"]), (OTHER, 410))


class TestNachtrag1MixDescriptorWiderlegtHiddenRemix(unittest.TestCase):
    """Audit 30.11.2026, Nachtrag 1 (beatport.py:194): ein ausdruecklicher
    Mix-Descriptor (Extended/Radio Edit) im Spotify-Titel verhinderte den
    Hidden-Remix-Verdacht nicht; der Remix des Co-Artists ersetzte ihn."""

    def test_extended_mix_wird_nicht_durch_co_artist_remix_ersetzt(self):
        tracks = [_tr(1, "Extended Mix", 360), _tr(2, "Kai Remix", 380)]
        self.assertIsNone(_find("Song - Extended Mix", 360, tracks, ["Artist X", "Kai"]))

    def test_radio_edit_bekommt_den_extended_mix(self):
        tracks = [_tr(2, "Kai Remix", 380), _tr(1, "Extended Mix", 360)]
        self.assertEqual(_find("Song - Radio Edit", 180, tracks, ["Artist X", "Kai"]), (EXT, 360))


class TestNachtrag2VipEinesCoArtists(unittest.TestCase):
    """Audit 30.11.2026, Nachtrag 2 (beatport.py:239/394): 'Kai VIP', 'Kai Flip'
    und 'Kai Rework' wurden bei einer normalen Collab vor den Extended Mix
    sortiert und ohne Mix-Pruefung angenommen."""

    def test_vip_flip_rework_sind_kein_hidden_remix(self):
        for mix in ("Kai VIP", "Kai Flip", "Kai Rework", "Kai Bootleg"):
            with self.subTest(mix=mix):
                tracks = [_tr(1, "Extended Mix", 400), _tr(2, mix, 300)]
                self.assertEqual(_find("Song", 200, tracks, ["Artist X", "Kai"]), (EXT, 400))
                self.assertIsNone(_find("Song", 200, [_tr(2, mix, 400)], ["Artist X", "Kai"]))


if __name__ == "__main__":
    unittest.main()
