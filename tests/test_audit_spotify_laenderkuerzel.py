"""Audit 04.12.2026, SP-01: Der Spotify-Schritt tauschte einen Track gegen
den gleichnamigen Track eines ANDEREN Spotify-Artists.

Anlass: In einem Lauf gegen die echten Shops (04.12.2026, Pruefliste) war
genau ein Fund falsch: 'DBL - Faith' (0i4ZeTf52JGH11TOcMIKQ9, 223 s) wurde gegen
'Faith' von 'dBL (UK)' (4rTdKMuMfF43FzHeuDSpxT, 306 s, Compilation 'Zeca
Aces, Vol. 2' von 2022) getauscht. Laut Spotify zwei verschiedene Artists
(IDs 1dn6xqJEmfqh8Yla5h5mqI / 04jaWMt8tpBbBuDXRPil3N) mit verschiedenen
ISRCs. Der Finder tauscht im Spotify-Schritt direkt in der Playlist.

Ursache: artist_names_match laesst ein Laenderkuerzel als letztes Token
fallen ('Eminem UK' = 'Eminem'). Das braucht es fuer die Shops (Beatport/
Hardtunes schreiben 'Rein (NL)' fuer den Act, den Spotify 'Rein' nennt).
Im Spotify-Schritt werden aber Spotify-Namen mit Spotify-Namen verglichen;
dort unterscheidet ein Laenderkuerzel zwei Artist-Profile.

Absicht: Im Spotify-Schritt zaehlt ein Laenderkuerzel nur, wenn es auf
BEIDEN Seiten gleich ist. KEIN reiner Artist-ID-Vergleich: der verliert den
richtigen Fund 'For Tomorrow' (Lampe/Lampé sind zwei Profile desselben
Acts, SP-01). Die Lockerung fuer die anderen Shops bleibt.

Pruefvorlage tests/fixtures/spotify/kandidaten_auszug.jsonl: aus den
aufgezeichneten Spotify-Antworten zu der Pruefliste die
App-Kandidaten in App-Reihenfolge, die mit dem Ausgangsstand die Artist-,
Titel- und Fassungs-Pruefung bestanden (41 Titel, 48 Kandidaten). Alle anderen
Kandidaten fielen schon dort durch; die Aenderung verschaerft nur, kann
also keinen von ihnen zum Fund machen.
"""

import json
import pathlib
import unittest

from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import artist_credit_matches, artist_names_match, artists_corroborate

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "spotify" / "kandidaten_auszug.jsonl"

# Die 17 richtigen Funde des Echtlaufs: Quell-ID -> Fund-ID.
RICHTIGE_FUNDE = {
    "20hSfzjwVTsD9UBbPoMTa5": "3fMBhjRUkGa0DjVFieYS5m",  # T78, Caroline Roxy - Tame My Demons
    "7eLaykGvAHGBr0CTiT24iM": "3VWfXCbT0ZQDR1OiqnUAtO",  # Space 92, Amber Broos - Disconnection
    "48DfYfO9AyBNO6TWXxEM0K": "20j4PCz7X5GURdKGdlB1cE",  # Steve Levi - Born to Dream
    "58VIZAfVytKR9Cxdd7f64z": "0CSeauBePOO7IFlIyGknJW",  # Symmetrik - Caroline
    "41wM3ZMa8TtI1aiT8Os2tg": "2N9Jh2AM5HNyLK5Za7Psgc",  # AXMO, Special D., DJane HouseKat - You
    "1WE7kVoWaP9FGLdLiL1REp": "6PvfBX2jt7cp63uNjZ7N1H",  # Simon Patterson - Scope
    "3LtjEwpZQT96iFcVFIGSHn": "3WHQcLlPBbUylSdHO07SzD",  # For Tomorrow (Lampe/Lampé)
    "5lUpFtQ2EQfBTHiTgvL2av": "5wtvYjfu9N5VLjh4DVy8iq",  # Will Sparks - This Time
    "7LQGrmsb9GV0yAcfMbajY5": "1c8l8SLZQSne7DBi0UJChh",  # Karla Blum - Ce Soir
    "4ltyJL8fkYepdCr7hYL4oP": "7aU6tg8zb54PdhiIv6Ejd9",  # Marc Korn, Semitoo - Tutti Tutti
    "374pHoDI0jhYf6o5lnQFhj": "2RI7XZJB6tkAOoTseRWKvy",  # CERES, BEAUZ - Body Splash
    "65xp3P6nV6Gt3gjoVBdxgj": "68s6SeQc1L0rWCQJYqhWjb",  # S3RL, DJ5NIGHT, Sara - Starlight
    "5xWLDZpzjKiTfGQzV6DUVD": "6eUhTtLmmoq6BXCh11BczE",  # BEAUZ, Jimmy Clash - Smalltown Boy
    "3hUHbLJcyz4ZzAowDyNokC": "7C81EDM1KAcL4QdDvllkhR",  # KAAZE, Elle Vee - JUDAS
    "567K0M4EZ6y1kXoVjuKJRE": "7hkXgge6qc7CqpChiRv1dw",  # CERES, Acid Asian - Higher
    "7jmnPflrGFPVUpnX557r9z": "6ol83Z0QTLEuBkXXXkU89m",  # Marc Korn, Semitoo, Michael Roman - Pirate 2k26
    "6M13rru1yByqJG8NqCNha2": "4nq69TWokgbWznkhID9zKx",  # MATTN, BEAUZ - Around The World
}

DBL_FAITH = "0i4ZeTf52JGH11TOcMIKQ9"


def _item(tid, name, dur_s, artists):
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


def _find(src_artists, src_title, src_len, cands, src_id="src"):
    sps = SpotifySearch(_FakeSpotify(cands))
    return sps.find_upgrade(src_artists[0], src_title, src_len,
                            exclude_id=src_id, all_artists=src_artists)


class TestDblFaith(unittest.TestCase):
    def test_dbl_faith_ist_kein_fund(self):
        """Der echte falsche Fund: beide 'Faith'-Ausgaben von 'dBL (UK)'."""
        cands = [
            _item("4rTdKMuMfF43FzHeuDSpxT", "Faith", 306, ["dBL (UK)"]),
            _item("7h7lxsLtUabhkCCGEYIBGj", "Faith", 306, ["dBL (UK)"]),
        ]
        self.assertIsNone(_find(["DBL"], "Faith", 223, cands, src_id=DBL_FAITH))

    def test_rein_nl_gegen_rein(self):
        """Dieselbe Regel griff im Lauf bei 'Rein (NL)' gegen 'Rein':
        in beide Richtungen kein Fund."""
        self.assertIsNone(_find(["Rein"], "Kiss You Goodbye", 200,
                                [_item("c1", "Kiss You Goodbye - Extended Mix", 300, ["Rein (NL)"])]))
        self.assertIsNone(_find(["Rein (NL)"], "Kiss You Goodbye", 200,
                                [_item("c1", "Kiss You Goodbye - Extended Mix", 300, ["Rein"])]))

    def test_kuerzel_nur_auf_einer_seite_auch_in_klammern_oder_mitten_in_der_besetzung(self):
        for src, cand in (
            (["Miss K8"], ["Miss K8 (UA)"]),
            (["DubVibe (HU)"], ["DubVibe"]),
            (["Eminem UK"], ["Eminem"]),
            (["T78", "DBL"], ["T78", "dBL (UK)"]),
        ):
            with self.subTest(src=src, cand=cand):
                self.assertIsNone(_find(src, "Fire", 200,
                                        [_item("c1", "Fire - Extended Mix", 300, cand)]))


class TestGegenprobenSpotify(unittest.TestCase):
    """Was im Spotify-Schritt weiter ein Fund bleibt."""

    def test_gleiches_kuerzel_auf_beiden_seiten(self):
        for name in ("dBL (UK)", "Rein (NL)", "Miss K8 (UA)"):
            with self.subTest(name=name):
                res = _find([name], "Faith", 223, [_item("c1", "Faith - Extended Mix", 306, [name])])
                self.assertEqual(res[2], "c1")

    def test_kuerzel_anders_geschrieben_aber_gleich(self):
        res = _find(["dBL (UK)"], "Faith", 223, [_item("c1", "Faith - Extended Mix", 306, ["dBL UK"])])
        self.assertEqual(res[2], "c1")

    def test_verschiedene_kuerzel_bleiben_verschieden(self):
        self.assertIsNone(_find(["DubVibe (HU)"], "Fever", 200,
                                [_item("c1", "Fever - Extended Mix", 300, ["DubVibe (NL)"])]))

    def test_the_und_akzent_bleiben_harmlos(self):
        """'The YellowHeads' und Lampe/Lampé (zwei Profile desselben Acts,
        echter richtiger Fund 'For Tomorrow') bleiben Funde."""
        res = _find(["YellowHeads"], "Reboot.exe", 200,
                    [_item("c1", "Reboot.exe - Extended Mix", 300, ["The YellowHeads"])])
        self.assertEqual(res[2], "c1")
        res = _find(["Roger Shah", "Ambedo", "HIDDEN GEM", "Lampe"],
                    "For Tomorrow - HIDDEN GEM & Lampe Remix", 223,
                    [_item("3WHQcLlPBbUylSdHO07SzD", "For Tomorrow - HIDDEN GEM & LAMPÉ Extended Remix", 293,
                           ["Roger Shah", "Ambedo", "HIDDEN GEM", "Lampé"])],
                    src_id="3LtjEwpZQT96iFcVFIGSHn")
        self.assertEqual(res[2], "3WHQcLlPBbUylSdHO07SzD")

    def test_quell_artist_zusaetzlich_ohne_kuerzel_im_kandidaten(self):
        """Steht der Quell-Artist selbst im Kandidaten, stoert ein weiterer
        Artist mit Kuerzel nicht."""
        res = _find(["DBL"], "Faith", 223,
                    [_item("c1", "Faith - Extended Mix", 306, ["DBL", "dBL (UK)"])])
        self.assertEqual(res[2], "c1")


class TestAndereShopsUnveraendert(unittest.TestCase):
    """Umgestellt am 04.12.2026 (vierte Welle, Paket lk): die Begruendung
    "dort bleibt das Laenderkuerzel harmlos" war widerlegt (Hardtunes nahm
    'dBL (UK) - Faith (Extended Mix)' fuer 'DBL - Faith', Hypeddit das Gate
    'dBL (UK)' als Exakten Match). SoundCloud, Hypeddit, Bandcamp, Hardtunes
    und Blackreaper vergleichen jetzt mit Richtung (spotify_first bzw.
    artist_credit_matches): Kuerzel nur am Shop-Namen = anderer Act, nur am
    Spotify-Namen = derselbe Act. Ungerichtet (ohne Schalter) bleiben nur
    Beatport (eigene Anker-Regel), Library und Downloader; die Shop-Faelle
    stehen in tests/test_audit_laenderkuerzel_richtung.py."""

    def test_standard_bleibt_locker(self):
        self.assertTrue(artist_names_match("DBL", "dBL (UK)"))
        self.assertTrue(artist_names_match("Rein (NL)", "Rein"))
        self.assertTrue(artists_corroborate(["Rein"], ["Rein (NL)"]))
        self.assertFalse(artist_names_match("DubVibe (HU)", "DubVibe (NL)"))

    def test_shops_mit_freien_namen_gerichtet(self):
        self.assertFalse(artist_names_match("DBL", "dBL (UK)", spotify_first=True))
        self.assertTrue(artist_names_match("Rein (NL)", "Rein", spotify_first=True))
        self.assertFalse(artist_credit_matches("dBL (UK)", ["DBL"]))
        self.assertTrue(artist_credit_matches("Rein", ["Rein (NL)"]))

    def test_streng_nur_mit_schalter(self):
        self.assertFalse(artist_names_match("DBL", "dBL (UK)", strict_country=True))
        self.assertFalse(artists_corroborate(["Rein"], ["Rein (NL)"], strict_country=True))
        self.assertTrue(artist_names_match("Rein (NL)", "rein nl", strict_country=True))
        self.assertTrue(artist_names_match("The YellowHeads", "YellowHeads", strict_country=True))
        self.assertTrue(artist_names_match("Kölsch", "Koelsch", strict_country=True))
        self.assertTrue(artist_names_match("Blastoyz", "Blastoys", strict_country=True))


class TestEchtlaufNachgestellt(unittest.TestCase):
    """Pflicht-Nachweis SP-01: der Echtlauf vom 04.12.2026 offline durch
    SpotifySearch.find_upgrade. Vorher 18 Funde (17 richtig + DBL - Faith),
    nachher genau die 17 richtigen mit denselben IDs."""

    def test_genau_die_17_richtigen_funde(self):
        rows = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(rows), 41)
        funde = {}
        for r in rows:
            cands = [_item(c["id"], c["name"], c["len"], c["artists"]) for c in r["cands"]]
            res = _find(r["artists"], r["name"], r["len"], cands, src_id=r["id"])
            if res:
                funde[r["id"]] = res[2]
        self.assertNotIn(DBL_FAITH, funde)
        self.assertEqual(funde, RICHTIGE_FUNDE)


if __name__ == "__main__":
    unittest.main()
