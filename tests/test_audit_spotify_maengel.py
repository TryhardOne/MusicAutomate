"""Audit 30.11.2026, Bereich spotify: Nachtraege nach dem
ersten Fix (SpotifySearch._title_ok und die Auswahl unter den Kandidaten).

Alle Faelle laufen ueber das echte find_upgrade mit einem Fake-Client (kein
Netz), gleicher Artist, Quelle 180 s.
"""

import unittest

from musicautomate.shops.spotify_search import SpotifySearch


def _item(tid, name, dur_s, artists=("A",)):
    return {
        "id": tid,
        "name": name,
        "duration_ms": dur_s * 1000,
        "artists": [{"name": a} for a in artists],
        "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"},
    }


class _FakeSpotify:
    def __init__(self, items):
        self._items = items

    def search(self, q, type="track", limit=50):
        return {"tracks": {"items": self._items}}


def _find(src_title, items, src_len=180):
    sps = SpotifySearch(_FakeSpotify(items))
    return sps.find_upgrade("A", src_title, src_len)


class TestSatzzeichenTitel(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:187: ein Basistitel nur
    aus Satzzeichen ('...') ergab keine Woerter, _title_ok war immer False und
    der eigene Extended Mix ging still in die Skip-Liste."""

    def test_eigener_extended_wird_gefunden(self):
        self.assertEqual(_find("...", [_item("c", "... (Extended Mix)", 400)]),
                         ("https://open.spotify.com/track/c", 400, "c"))

    def test_waechter_anderer_satzzeichen_titel(self):
        self.assertIsNone(_find("...", [_item("c", "!!! (Extended Mix)", 400)]))
        self.assertIsNone(_find("...", [_item("c", ".... (Extended Mix)", 400)]))


class TestLongVersion(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:188: clean_base_title
    laesst 'long' in '(Long Version)' stehen, die Wortgleichheit verwarf
    darum die laengere Fassung desselben Mixes, die same_version als harmlos
    fuehrt. 'Album Version' bleibt verworfen (ausdruecklich so gewollt)."""

    TITEL = ("Fire", "Feel The Rhythm Of The Night", "Sound Of The Underground",
             "We Are The People (Of Tomorrow)", "Bang Bang (My Baby Shot Me Down)")

    def test_long_version_wird_gefunden(self):
        for titel in self.TITEL:
            for quelle in ("", " - Radio Edit", " (Radio Edit)"):
                for zusatz in (" (Long Version)", " - Long Version", " [Long Version]",
                               " (Long Mix)", " (Long Extended Version)"):
                    with self.subTest(quelle=titel + quelle, kandidat=titel + zusatz):
                        self.assertEqual(_find(titel + quelle, [_item("c", titel + zusatz, 400)]),
                                         ("https://open.spotify.com/track/c", 400, "c"))

    def test_waechter_benannte_fassung_bleibt_verworfen(self):
        # Ein Name vor Version/Edit/Mix ist eine andere Fassung (same_version),
        # ein Zusatzwort ohne Mix-Endung ein anderer Track.
        for zusatz in (" (Bonus Version)", " (Reloaded Version)", " (Love Version)",
                       " (Live Version)", " (Karaoke Version)", " (Mixed Version)",
                       " (VIP Mix)", " (Kick Edit)", " (Reloaded)", " (Long)",
                       " Long Version", " - 2026 Version",
                       " (Album Version)", " - Album Version", " (Long Album Version)",
                       " (Long Bonus Version)", " (Long Live Version)", " (Long VIP Mix)"):
            with self.subTest(kandidat="Fire" + zusatz):
                self.assertIsNone(_find("Fire - Radio Edit", [_item("c", "Fire" + zusatz, 400)]))
        # Ein anderes Titelwort im Haupttitel bleibt ein anderer Track.
        self.assertIsNone(_find("Road", [_item("c", "Long Road (Long Version)", 400)]))
        self.assertIsNone(_find("Fire", [_item("c", "Fire Away (Album Version)", 400)]))


class TestAuswahlUnterBezeichneten(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:144: der Rang stufte
    'Original Mix'/'Club Mix' unter jede Extended-Bezeichnung, eine kuerzere
    'Extended Radio Edit' verdraengte den laengeren Original Mix."""

    def test_laengster_unter_bezeichneten_gewinnt(self):
        faelle = (
            ("X", [("er", "X - Extended Radio Edit", 215), ("om", "X (Original Mix)", 330)], "om"),
            ("X - Radio Edit", [("ee", "X (Extended Edit)", 220), ("om", "X (Original Mix)", 330)], "om"),
            ("X - Radio Edit", [("ee", "X (Extended Edit)", 220), ("cm", "X (Club Mix)", 400)], "cm"),
        )
        for src, kand, erwartet in faelle:
            for reihe in (kand, list(reversed(kand))):
                with self.subTest(src=src, kandidaten=reihe):
                    self.assertEqual(_find(src, [_item(*k) for k in reihe])[2], erwartet)

    def test_waechter_bezeichnet_schlaegt_unbezeichneten(self):
        items = [_item("e", "X (Extended Mix)", 300), _item("p", "X", 420)]
        self.assertEqual(_find("X - Radio Edit", items)[2], "e")
        self.assertEqual(_find("X - Radio Edit", list(reversed(items)))[2], "e")


if __name__ == "__main__":
    unittest.main()
