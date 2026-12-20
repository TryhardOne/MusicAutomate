"""Beatport Fassungs-Pruefung in _mix_ok und der Kandidatenschleife
(Audit 30.11.2026).

Alle Faelle laufen ueber das echte find_upgrade mit gestubbter Suche (kein Netz).
"""

import unittest

from musicautomate.shops.beatport import BeatportSearch


def _tr(tid, mix, length_s, name="Song", artists=("Artist X",)):
    return {"track_id": tid, "track_name": name, "mix_name": mix,
            "length_ms": length_s * 1000,
            "artists": [{"artist_name": a} for a in artists]}


def _find(sp_title, sp_len, tracks, artist="Artist X"):
    bp = BeatportSearch(log=lambda _m: None, auth=object())
    bp._search = lambda q: list(tracks)
    bp._search_releases = lambda q: []
    return bp.find_upgrade(artist, sp_title, sp_len, all_artists=[artist])


def _url(tid, name="song"):
    return f"https://www.beatport.com/track/{name}/{tid}"


class TestBefund2AndereFassungen(unittest.TestCase):
    """Audit 30.11.2026, beatport.py:657: _mix_ok kannte Dub, Live, Acoustic,
    Remaster, Mashup und Reprise nicht; eine andere Fassung ging als Upgrade
    durch (Dub ersetzte den Vocal-Track)."""

    def test_dub_ersetzt_nicht_den_original_mix(self):
        tracks = [_tr(1, "Original Mix", 360), _tr(2, "Dub Mix", 400)]
        self.assertIsNone(_find("Song", 360, tracks))

    def test_extended_dub_ersetzt_nicht_den_extended_mix(self):
        tracks = [_tr(1, "Extended Mix", 360), _tr(2, "Extended Dub", 395)]
        self.assertIsNone(_find("Song - Extended Mix", 360, tracks))

    def test_vocal_ersetzt_nicht_den_dub(self):
        for mix in ("Extended Mix", "Original Mix"):
            with self.subTest(mix=mix):
                self.assertIsNone(_find("Song - Dub Mix", 200, [_tr(1, mix, 400)]))

    def test_radio_edit_bekommt_keinen_dub(self):
        self.assertIsNone(_find("Song - Radio Edit", 200, [_tr(1, "Dub Mix", 400)]))

    def test_nackter_titel_nimmt_keine_andere_fassung(self):
        for mix in ("Live", "Acoustic Mix", "Remastered", "Mashup", "Reprise",
                    "Mike Rmx", "Extended Live Version"):
            with self.subTest(mix=mix):
                self.assertIsNone(_find("Song", 180, [_tr(1, mix, 400)]))

    def test_waechter_dub_zu_dub_und_extended(self):
        self.assertEqual(_find("Song - Dub Mix", 200, [_tr(2, "Extended Dub Mix", 400)]), (_url(2), 400))
        self.assertEqual(_find("Song", 200, [_tr(1, "Extended Mix", 400)]), (_url(1), 400))
        self.assertEqual(_find("Song - Radio Edit", 200, [_tr(1, "Extended Mix", 400)]), (_url(1), 400))


class TestBefund3FremdeVariante(unittest.TestCase):
    """Audit 30.11.2026, beatport.py:229: ein Spotify-Extended- oder Original-Mix
    bzw. ein nackter Titel mit vorhandener Standard-Version wurde durch eine
    'Techno/Festival Extended Mix' ersetzt."""

    def test_extended_mix_wird_nicht_durch_techno_extended_ersetzt(self):
        tracks = [_tr(1, "Extended Mix", 360), _tr(2, "Techno Extended Mix", 395)]
        self.assertIsNone(_find("Song - Extended Mix", 360, tracks))

    def test_original_mix_wird_nicht_durch_festival_extended_ersetzt(self):
        self.assertIsNone(_find("Song - Original Mix", 200, [_tr(2, "Festival Extended Mix", 395)]))

    def test_nackter_titel_mit_standard_version_nimmt_keine_variante(self):
        tracks = [_tr(1, "Original Mix", 200), _tr(2, "Hardstyle Extended Mix", 395)]
        self.assertIsNone(_find("Song", 200, tracks))

    def test_vorgabe_nackter_titel_ohne_standard_version_bekommt_die_variante(self):
        # Bewusste Entscheidung, bleibt.
        tracks = [_tr(2, "Festival Extended Mix", 395), _tr(3, "Festival Mix", 200)]
        self.assertEqual(_find("Song", 200, tracks), (_url(2), 395))

    def test_waechter_auch_ohne_standard_version_keine_andere_fassung(self):
        for mix in ("Live", "Dub Mix", "Extended Live Version", "Kai Remix"):
            with self.subTest(mix=mix):
                self.assertIsNone(_find("Song", 200, [_tr(2, mix, 395)]))


class TestBefund5Vip(unittest.TestCase):
    """Audit 30.11.2026, beatport.py:642: ein Spotify-VIP ohne fremden Autor galt
    als Nicht-Remix, Beatports VIP als Remix; der Track bekam nie ein Upgrade
    und landete still in der Skip-Liste."""

    def test_vip_findet_extended_vip(self):
        for sp, mix in (("Song - VIP Mix", "Extended VIP Mix"), ("Song (VIP)", "VIP Mix"),
                        ("Song - VIP Edit", "VIP Mix"), ("Song (VIP)", "Extended VIP Mix"),
                        ("Song (Artist X VIP)", "VIP Mix"), ("Song (Artist X VIP)", "Extended VIP Mix"),
                        ("Song - VIP", "Artist X Extended VIP Mix")):
            with self.subTest(sp=sp, mix=mix):
                self.assertEqual(_find(sp, 200, [_tr(1, mix, 400)]), (_url(1), 400))

    def test_waechter_vip_gegen_andere_fassung(self):
        for sp, mix in (("Song - VIP", "Extended Mix"), ("Song", "VIP Mix"),
                        ("Song (Kai VIP)", "VIP Mix"), ("Song (VIP)", "Kai VIP"),
                        ("Song - VIP Mix", "Dub VIP Mix")):
            with self.subTest(sp=sp, mix=mix):
                self.assertIsNone(_find(sp, 200, [_tr(1, mix, 400)]))


class TestBefund6VersionsWortImTitel(unittest.TestCase):
    """Audit 30.11.2026, beatport.py:648: Versions-Flags wurden aus dem GANZEN
    Spotify-Titel gelesen, 'Pitch Black' oder 'Nightcore' fanden nie einen
    Extended Mix."""

    def test_titelwort_ist_kein_versions_zusatz(self):
        for title in ("Pitch Black", "Nightcore", "Tiktok Girl", "Code 8D",
                      "Slowed Down Love", "Reverberation"):
            with self.subTest(title=title):
                slug = title.lower().replace(" ", "-")
                tracks = [_tr(1, "Extended Mix", 400, name=title)]
                self.assertEqual(_find(title, 200, tracks), (_url(1, slug), 400))

    def test_waechter_echter_zusatz_bleibt_eigene_fassung(self):
        for title in ("Fire - Sped Up", "Fire (Nightcore)", "Fire - Slowed"):
            with self.subTest(title=title):
                self.assertIsNone(_find(title, 200, [_tr(1, "Extended Mix", 400, name="Fire")]))


if __name__ == "__main__":
    unittest.main()
