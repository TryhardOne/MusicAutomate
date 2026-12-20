"""Beatport, vierte Welle (Audit 04.12.2026, Paket bp).

Anlass:
(1) Beatport liest nur die erste
Trefferseite (25 Eintraege); meldet die API mehr (count, next) und das Ziel
steht nicht darunter, gilt die Suche als vollstaendig ohne Fund. Die
Entscheidung ist jetzt mit Belegen getroffen: Seite 1 genuegt.
(2) Kein Test sicherte, dass new_release_date vor
publish_date im Vorbestellungs-Hinweis steht (Mutant mit getauschter
Reihenfolge blieb gruen).
(3) Die Logzeile "BP Artist fuzzy match"
warf TypeError bei einem Nicht-String in den Spotify-Artists; ein
new_release_date, das kein Text ist, verdraengte ein gueltiges publish_date.
"""

import unittest
from unittest import mock

import musicautomate.shops.beatport as bp_mod
from musicautomate.shops.beatport import BeatportSearch


def _e(tid, name, mix, artists, length, **mehr):
    eintrag = {"id": tid, "name": name, "mix_name": mix,
               "artists": [{"name": a} for a in artists], "remixers": [],
               "length_ms": length * 1000}
    eintrag.update(mehr)
    return eintrag


def _suche(results):
    logs = []
    s = BeatportSearch(log=logs.append, auth=object())
    s._search = lambda q: list(results)
    s._search_releases = lambda q: []
    s._fetch_release_tracks = lambda rid: []
    return s, logs


class _Auth:
    def get_access_token(self):
        return "AT"

    def invalidate(self):
        raise AssertionError("kein 401 erwartet")


class _Resp:
    status_code = 200
    text = "{}"

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


# Echte Form der Antwort (aufgezeichnete Seite 2, 'Radical Redemption the wall of
# mercy'): count "10000", page "1/400", per_page "25", next gesetzt.
_FREMDE_TITEL = ["Brutal Sound", "The Wall", "Mercy Me", "Resurrexion", "The Origin",
                 "Reborn", "Neverland", "Get Down", "The Cure", "Bad Habit"]


def _volle_seite(query):
    eintraege = [_e(15117960 + i, f"{_FREMDE_TITEL[i % 10]} {i}", "Extended Mix",
                    ["Radical Redemption"], 300) for i in range(bp_mod.DEFAULT_PER_PAGE)]
    return {"tracks": eintraege, "count": "10000", "page": "1/400",
            "per_page": str(bp_mod.DEFAULT_PER_PAGE),
            "next": "api.beatport.com/v4/catalog/search/?q=" + query.replace(" ", "+") + "&page=2",
            "previous": None}


class TestErsteTrefferseiteGenuegt(unittest.TestCase):
    """Entscheidung 04.12.2026: Beatport liest nur Trefferseite 1.

    Belege: Lauf gegen die echten Shops ueber eine Pruefliste
    (aufgezeichnete Rohantworten): 291 von 292 Suchen lieferten
    eine volle Seite (25 Eintraege), eine 24. Rang der 110 Funde in der
    Antwort, aus der sie kamen (109 aus der Suche, 1 aus der Trackliste des
    Release-Rueckfalls): 82x Rang 1, 15x 2, 8x 3, je 1x 4, 6, 7, 9, 10, keiner
    auf Rang 11 bis 25. Echtabruf der zweiten Seite fuer C185, C196, C207
    (aufgezeichnet): Beatport meldet immer count 10000,
    page '1/400'; Seite 2 bringt 25 neue Eintraege, keiner mit Titel und
    Artist des Ziels. "Mehr gemeldet als geliefert" ist also immer wahr und
    kein Zeichen einer unvollstaendigen Suche: errored darf es nicht setzen
    (sonst kaeme kein Track ohne Fund auf die Skip-Liste), und eine Folgeseite
    kostete je Track ohne Fund einen Abruf ohne belegten Gewinn.
    """

    def _lauf(self, payload_fuer):
        aufrufe = []

        def get(url, params=None, headers=None, timeout=None):
            aufrufe.append((url, dict(params or {})))
            return _Resp(payload_fuer(url, params or {}))

        return aufrufe, get

    def test_search_holt_genau_eine_seite(self):
        aufrufe, get = self._lauf(lambda url, p: _volle_seite(p["q"]))
        s = BeatportSearch(log=lambda _m: None, auth=_Auth())
        with mock.patch.object(bp_mod.requests, "get", side_effect=get):
            res = s._search("Radical Redemption the wall of mercy")
        self.assertEqual(len(res), 25)
        self.assertEqual(len(aufrufe), 1, aufrufe)
        url, params = aufrufe[0]
        self.assertEqual(url, bp_mod.API_SEARCH_URL)
        self.assertNotIn("page", params)
        self.assertEqual(params["per_page"], 25)

    def test_volle_seite_ohne_ziel_ist_vollstaendig_ohne_fund(self):
        def payload(url, p):
            if p.get("type") == "releases":
                return {"releases": [], "count": 0, "next": None}
            return _volle_seite(p["q"])

        aufrufe, get = self._lauf(payload)
        logs = []
        s = BeatportSearch(log=logs.append, auth=_Auth())
        with mock.patch.object(bp_mod.requests, "get", side_effect=get):
            res = s.find_upgrade("Radical Redemption", "The Wall of Mercy", 200,
                                 all_artists=["Radical Redemption"])
        self.assertIsNone(res)
        self.assertFalse(s.errored)
        self.assertIn("Beatport: kein exakter Titel", logs)
        # Keine Folgeseite: kein page-Parameter, kein Abruf der next-URL,
        # und jede Track-Anfrage (Haupt- und Ersatzsuche) genau EINMAL.
        self.assertTrue(all(url == bp_mod.API_SEARCH_URL for url, _p in aufrufe), aufrufe)
        self.assertFalse([p for _u, p in aufrufe if "page" in p], aufrufe)
        track_anfragen = [p["q"] for _u, p in aufrufe if p.get("type") == "tracks"]
        self.assertEqual(track_anfragen, ["Radical Redemption the wall of mercy",
                                          "the wall of mercy Redemption"])
        self.assertEqual(len(aufrufe), 3, aufrufe)  # Haupt-, Ersatz-, Release-Suche


class TestVorbestellungsDatumVorrang(unittest.TestCase):
    def test_new_release_date_vor_publish_date(self):
        """Beide Felder gesetzt und verschieden -> new_release_date steht im Hinweis."""
        s, logs = _suche([_e(31000011, "Dunkelheit", "Extended Mix", ["POLTERGST"], 274,
                             pre_order=True, new_release_date="2026-12-11", publish_date="2026-12-04")])
        self.assertIsNotNone(s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"]))
        hinweis = [z for z in logs if "Vorbestellung" in z]
        self.assertEqual(hinweis, ["BP: Vorbestellung – erscheint am 2026-12-11"], logs)

    def test_new_release_date_kein_text_faellt_auf_publish_date(self):
        """new_release_date gesetzt, aber kein Text -> publish_date nennen."""
        for falsch in (20261211, ["2026-12-11"], {"d": 1}, "   "):
            with self.subTest(new_release_date=falsch):
                s, logs = _suche([_e(31000012, "Dunkelheit", "Extended Mix", ["POLTERGST"], 274,
                                     pre_order=True, new_release_date=falsch, publish_date="2026-12-18")])
                self.assertIsNotNone(s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"]))
                hinweis = [z for z in logs if "Vorbestellung" in z]
                self.assertEqual(hinweis, ["BP: Vorbestellung – erscheint am 2026-12-18"], logs)

    def test_beide_kein_text_ohne_datum(self):
        s, logs = _suche([_e(31000013, "Dunkelheit", "Extended Mix", ["POLTERGST"], 274,
                             pre_order=True, new_release_date=20261211, publish_date=None)])
        self.assertIsNotNone(s.find_upgrade("POLTERGST", "Dunkelheit", 180, all_artists=["POLTERGST"]))
        hinweis = [z for z in logs if "Vorbestellung" in z]
        self.assertEqual(hinweis, ["BP: Vorbestellung – noch nicht erschienen"], logs)


class TestFuzzyLogzeileBrichtNichtAb(unittest.TestCase):
    def test_nicht_string_in_spotify_artists(self):
        """['Exceed', 5] warf TypeError im join der Logzeile; die Zeile darf die Suche nie abbrechen."""
        s, logs = _suche([])
        treffer = s._filter_by_artist([_e(1, "Song", "Extended Mix", ["Exceed (UK)"], 300)],
                                      "Exceed", ["Exceed", 5])
        self.assertEqual(len(treffer), 1)
        zeile = [z for z in logs if "fuzzy match" in z]
        self.assertEqual(zeile, ["BP Artist fuzzy match: 'Exceed (UK)' ~ [Exceed, 5]"], logs)


if __name__ == "__main__":
    unittest.main()
