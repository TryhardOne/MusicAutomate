"""Audit 04.12.2026, Nachtrag vom 05.12.2026: der Spotify-Schritt nahm
JEDE Antwort ohne Trefferliste als 'keine Suchergebnisse'.

Der Spotify-Client gibt None zurueck, wenn die Antwort mit HTTP 200 kein JSON ist (Portal-, Pruef- oder
Fehlerseite), und ein Fehler-Objekt hat kein Feld 'tracks'. Beides ergab eine leere Liste ohne errored: der Track
galt im Spotify-Schritt als gesucht und konnte ueber 'nichts gefunden' auf die Skip-Liste kommen. Eine echte
leere Suche traegt dagegen das Feld tracks.items als (leere) Liste.

Absicht: nur das Feld tracks.items als Liste lesbarer Eintraege ist eine gelesene Suche. Alles andere macht die
Suche unvollstaendig (errored) - der Track bleibt von der Skip-Liste fern, die uebrigen Quellen werden trotzdem
gefragt -, und aus einer teils unlesbaren Antwort wird nichts getauscht.

Rest (05.12.2026): ein Eintrag, der zwar ein Objekt ist, dessen Felder aber nicht die
Form haben, die find_upgrade liest (name als Zahl, duration_ms als Text, artists als Objekt oder mit None darin,
external_urls als Text), liess find_upgrade weiter mit einer Ausnahme abbrechen; ein Eintrag ohne id, name,
duration_ms oder artists wurde still uebergangen ('keine laengere Version' ohne errored). Absicht: lesbar ist ein
Eintrag nur mit diesen Feldern in ihrer JSON-Form; external_urls darf fehlen (der Link folgt dann aus der id).

Nachtrag 05.12.2026: eine Laenge, aus der keine Sekundenzahl wird (unendlich, keine Zahl,
400 Stellen), brach find_upgrade weiter mit einer Ausnahme ab; eine negative Laenge und ein Link, der keine
https-Adresse ist, galten als gelesen. Absicht: 0 <= Laenge < 1e15, der Link fehlt, ist leer oder beginnt mit
'https://'.

Zweiter Nachtrag 05.12.2026: als 'kein Link' zaehlte jeder leere Wert, auch 0, False, []
und {} - ein Link in anderer Form, als Spotify ihn schickt, galt als gelesen. Absicht: kein Link ist nur None oder
der leere Text. Dazu zwei Waechter fuer die Adresse selbst (fuehrendes Leerzeichen, Grossschreibung).

Alle Faelle laufen ueber das echte find_upgrade mit einem Fake-Client (kein Netz).
"""

import unittest

from musicautomate.core import i18n
from musicautomate.shops.spotify_search import SpotifySearch

OHNE_LISTE = "Spotify: Antwort ohne lesbare Trefferliste: {data}"
LEER = "Spotify: keine Suchergebnisse"


def _ohne_liste(log):
    """Steht die Zeile 'Antwort ohne lesbare Trefferliste' im Log (mit dem Anfang der Antwort dahinter)?"""
    return any(zeile.startswith(OHNE_LISTE.split("{")[0]) for zeile in log)


def _item(tid, name, dur_s, artists=("A",)):
    return {
        "id": tid,
        "name": name,
        "duration_ms": dur_s * 1000,
        "artists": [{"name": a} for a in artists],
        "external_urls": {"spotify": f"https://open.spotify.com/track/{tid}"},
    }


class _Antwort:
    """Fake-Client, der genau die vorgegebene Antwort liefert."""

    def __init__(self, antwort):
        self._antwort = antwort
        self.anfragen = 0

    def search(self, q, type="track", limit=50):
        self.anfragen += 1
        return self._antwort


def _suche(antwort):
    log = []
    sps = SpotifySearch(_Antwort(antwort), log=log.append)
    ergebnis = sps.find_upgrade("A", "Rush", 180)
    return sps, ergebnis, log


KEINE_TREFFERLISTE = (
    ("None (HTTP 200 ohne JSON)", None),
    ("leeres Objekt", {}),
    ("Fehler-Objekt", {"error": {"status": 503, "message": "Service unavailable"}}),
    ("tracks ist None", {"tracks": None}),
    ("tracks ohne items", {"tracks": {}}),
    ("tracks mit total, ohne items", {"tracks": {"total": 0}}),
    ("items ist None", {"tracks": {"items": None}}),
    ("items ist ein Text", {"tracks": {"items": "kaputt"}}),
    ("items ist ein Objekt", {"tracks": {"items": {"0": _item("x", "Rush - Extended Mix", 300)}}}),
    ("tracks ist eine Liste", {"tracks": []}),
    ("Antwort ist ein Text", "<html><title>Anmeldung erforderlich</title></html>"),
    ("Antwort ist eine Liste", []),
)


class TestAntwortOhneTrefferlisteIstUnvollstaendig(unittest.TestCase):
    """Eine Antwort ohne das Feld tracks.items als Liste ist keine Suche ohne Treffer."""

    def test_keine_trefferliste_setzt_errored(self):
        for name, antwort in KEINE_TREFFERLISTE:
            with self.subTest(name):
                sps, ergebnis, log = _suche(antwort)
                self.assertIsNone(ergebnis)
                self.assertTrue(sps.errored, "errored muss gesetzt sein")
                self.assertTrue(_ohne_liste(log), log)
                self.assertNotIn(LEER, log, "'keine Suchergebnisse' waere hier falsch")

    def test_eintrag_der_kein_objekt_ist_setzt_errored_statt_ausnahme(self):
        """Ein unlesbarer Eintrag in der Trefferliste (None statt Objekt) liess find_upgrade mit einer Ausnahme
        abbrechen - der Finder brach dann den ganzen Track ab, die Shops wurden nicht mehr gesucht."""
        for name, eintraege in (
                ("nur None", [None]),
                ("None vor dem Treffer", [None, _item("x", "Rush - Extended Mix", 300)]),
                ("Text statt Objekt", ["kaputt", _item("x", "Rush - Extended Mix", 300)]),
        ):
            with self.subTest(name):
                sps, ergebnis, log = _suche({"tracks": {"items": eintraege}})
                self.assertIsNone(ergebnis, "aus einer teils unlesbaren Antwort wird nichts getauscht")
                self.assertTrue(sps.errored)
                self.assertTrue(_ohne_liste(log), log)
                self.assertNotIn(LEER, log)

    def test_text_hat_englische_fassung(self):
        self.assertIn(OHNE_LISTE, i18n._EN)
        self.assertTrue(i18n._EN[OHNE_LISTE].startswith("Spotify: "))


def _mit(**felder):
    eintrag = _item("x", "Rush - Extended Mix", 300)
    eintrag.update(felder)
    return eintrag


def _ohne(*felder):
    eintrag = _item("x", "Rush - Extended Mix", 300)
    for feld in felder:
        del eintrag[feld]
    return eintrag


UNLESBARE_EINTRAEGE = (
    ("leeres Objekt", {}),
    ("id fehlt", _ohne("id")), ("id None", _mit(id=None)), ("id leer", _mit(id="")), ("id Zahl", _mit(id=17)),
    ("id Liste", _mit(id=["x"])),
    ("name fehlt", _ohne("name")), ("name None", _mit(name=None)), ("name Zahl", _mit(name=123)),
    ("name Liste", _mit(name=["Rush"])),
    ("duration fehlt", _ohne("duration_ms")), ("duration None", _mit(duration_ms=None)),
    ("duration Text", _mit(duration_ms="300000")), ("duration Liste", _mit(duration_ms=[300000])),
    ("duration Wahrheitswert", _mit(duration_ms=True)),
    # Nachtrag 05.12.2026: eine Zahl, aus der keine Sekundenzahl wird
    ("duration unendlich", _mit(duration_ms=float("inf"))), ("duration minus unendlich", _mit(duration_ms=float("-inf"))),
    ("duration keine Zahl", _mit(duration_ms=float("nan"))), ("duration riesige Ganzzahl", _mit(duration_ms=10 ** 400)),
    ("duration riesige negative Ganzzahl", _mit(duration_ms=-(10 ** 400))),
    ("duration ausserhalb des Bereichs", _mit(duration_ms=1e15)),
    # eine negative Laenge schickt Spotify nicht (vorher: gelesen, im Finder ein Beinahe-Treffer mit -300 s)
    ("duration negativ", _mit(duration_ms=-5)), ("duration minus fuenf Minuten", _mit(duration_ms=-300000)),
    ("duration negative Kommazahl", _mit(duration_ms=-0.5)),
    ("artists fehlt", _ohne("artists")), ("artists None", _mit(artists=None)), ("artists [None]", _mit(artists=[None])),
    ("artists Objekt", _mit(artists={"name": "A"})), ("artists Text", _mit(artists="A")),
    ("artists [Text]", _mit(artists=["A"])), ("artist ohne name", _mit(artists=[{"id": "a"}])),
    ("artist name None", _mit(artists=[{"name": None}])), ("artist name Zahl", _mit(artists=[{"name": 5}])),
    ("zweiter artist unlesbar", _mit(artists=[{"name": "A"}, None])),
    ("urls Text", _mit(external_urls="https://open.spotify.com/track/x")), ("urls Liste", _mit(external_urls=["x"])),
    ("urls spotify Zahl", _mit(external_urls={"spotify": 5})),
    # ein Link, der keine Adresse ist (vorher: Fund mit dieser Zeichenkette als Adresse)
    ("urls spotify Leerzeichen", _mit(external_urls={"spotify": " "})),
    ("urls spotify Wort", _mit(external_urls={"spotify": "x"})),
    ("urls spotify ohne https", _mit(external_urls={"spotify": "http://open.spotify.com/track/x"})),
    ("urls spotify Liste", _mit(external_urls={"spotify": ["https://open.spotify.com/track/x"]})),
    # zweiter Nachtrag 05.12.2026: die Adresse beginnt genau mit 'https://' ...
    ("urls spotify fuehrendes Leerzeichen", _mit(external_urls={"spotify": " https://open.spotify.com/track/x"})),
    ("urls spotify Grossschreibung", _mit(external_urls={"spotify": "HTTPS://open.spotify.com/track/x"})),
    # ... und ein leerer Wert, der kein Text ist, ist kein fehlender Link (NK2-SP-D1; vorher: gelesen)
    ("urls spotify 0", _mit(external_urls={"spotify": 0})), ("urls spotify False", _mit(external_urls={"spotify": False})),
    ("urls spotify leere Liste", _mit(external_urls={"spotify": []})),
    ("urls spotify leeres Objekt", _mit(external_urls={"spotify": {}})),
    # dritter Nachtrag 05.12.2026: 'https:' ohne die beiden Schraegstriche ist kein Anfang einer Adresse
    ("urls spotify https mit einem Schraegstrich", _mit(external_urls={"spotify": "https:/open.spotify.com/track/x"})),
    ("urls spotify https ohne Schraegstriche", _mit(external_urls={"spotify": "https:open.spotify.com/track/x"})),
    ("urls spotify nur das Schema", _mit(external_urls={"spotify": "https:"})),
)

LESBARE_EINTRAEGE = (
    ("wie Spotify ihn schickt", _item("x", "Rush - Extended Mix", 300)),
    ("ohne external_urls", _ohne("external_urls")), ("external_urls None", _mit(external_urls=None)),
    ("external_urls leer", _mit(external_urls={})), ("external_urls ohne Link", _mit(external_urls={"spotify": None})),
    ("external_urls mit leerem Link", _mit(external_urls={"spotify": ""})),
    ("Laenge als Kommazahl", _mit(duration_ms=300000.0)),
    ("mit weiteren Feldern", _mit(album={"name": "Rush"}, popularity=40, is_playable=None, restrictions=None)),
    ("artist mit weiteren Feldern", _mit(artists=[{"name": "A", "id": "a", "href": None}])),
)


class TestEintragMitUnlesbarenFeldern(unittest.TestCase):
    """Rest: ein Objekt in der Trefferliste, dessen Felder find_upgrade nicht lesen kann."""

    def test_unlesbarer_eintrag_setzt_errored_statt_ausnahme(self):
        gut = _item("y", "Rush - Extended Mix", 300)
        for name, eintrag in UNLESBARE_EINTRAEGE:
            for lage, eintraege in (("allein", [eintrag]), ("vor dem Treffer", [eintrag, gut]),
                                    ("hinter dem Treffer", [gut, eintrag])):
                with self.subTest(name, lage=lage):
                    sps, ergebnis, log = _suche({"tracks": {"items": eintraege}})
                    self.assertIsNone(ergebnis, "aus einer teils unlesbaren Antwort wird nichts getauscht")
                    self.assertTrue(sps.errored, "errored muss gesetzt sein")
                    self.assertTrue(_ohne_liste(log), log)
                    self.assertNotIn(LEER, log)

    def test_lesbarer_eintrag_wird_gefunden(self):
        for name, eintrag in LESBARE_EINTRAEGE:
            with self.subTest(name):
                sps, ergebnis, log = _suche({"tracks": {"items": [eintrag]}})
                self.assertEqual(ergebnis, ("https://open.spotify.com/track/x", 300, "x"), log)
                self.assertFalse(sps.errored)
                self.assertFalse(_ohne_liste(log), log)

    def test_link_mit_anderer_adresse_gilt_als_gelesen(self):
        """Geprueft wird der Anfang 'https://', nicht der Host: ein Link mit anderer Adresse ist ein gelesener
        Eintrag und wird so weitergegeben."""
        sps, ergebnis, log = _suche({"tracks": {"items": [_mit(external_urls={"spotify": "https://example.com/x"})]}})
        self.assertEqual(ergebnis, ("https://example.com/x", 300, "x"), log)
        self.assertFalse(sps.errored)

    def test_lesbar_aber_kein_treffer_bleibt_ohne_errored(self):
        """Ein lesbarer Eintrag, der nicht passt (kuerzer, anderer Artist, keine Artists, Laenge 0), ist eine
        gelesene Suche ohne Fund."""
        for name, eintrag in (
                ("nicht laenger", _mit(duration_ms=180000)), ("Laenge 0", _mit(duration_ms=0)),
                ("24 Stunden", _mit(duration_ms=86400000)),
                ("groesste lesbare Laenge", _mit(duration_ms=999999999999999)),
                ("anderer Artist", _mit(artists=[{"name": "B"}])), ("keine Artists", _mit(artists=[])),
                ("anderer Titel", _mit(name="Crush - Extended Mix")), ("leerer Name", _mit(name="")),
        ):
            with self.subTest(name):
                sps, ergebnis, log = _suche({"tracks": {"items": [eintrag]}})
                self.assertIsNone(ergebnis)
                self.assertFalse(sps.errored, log)
                self.assertFalse(_ohne_liste(log), log)


class TestLaengeAusGueltigemJson(unittest.TestCase):
    """Nachtrag 05.12.2026: der JSON-Parser macht aus '1e400' unendlich und laesst eine Ganzzahl mit 400
    Stellen stehen; find_upgrade rechnete daraus schon vor der Artist-Pruefung eine Sekundenzahl und brach mit
    OverflowError bzw. ValueError ab - auch bei einem fremden Eintrag hinter dem passenden Treffer."""

    def test_fremder_eintrag_mit_unlesbarer_laenge_hinter_dem_treffer(self):
        import json
        gut = json.dumps(_item("y", "Rush - Extended Mix", 300))
        for laenge in ("1e400", "-1e400", "9" * 400, "NaN", "Infinity"):
            with self.subTest(laenge=laenge):
                fremd = ('{"id": "z", "name": "Other", "duration_ms": %s, "artists": [{"name": "Z"}]}' % laenge)
                antwort = json.loads('{"tracks": {"items": [%s, %s]}}' % (gut, fremd))
                sps, ergebnis, log = _suche(antwort)
                self.assertIsNone(ergebnis)
                self.assertTrue(sps.errored)
                self.assertTrue(_ohne_liste(log), log)


class TestEchteAntwortBleibtWieBisher(unittest.TestCase):
    """Gegenproben: eine echte Antwort - leer oder mit Treffern - wird wie bisher gelesen."""

    def test_leere_trefferliste_ist_keine_suchergebnisse(self):
        for name, antwort in (
                ("nur items", {"tracks": {"items": []}}),
                ("wie Spotify sie schickt", {"tracks": {"href": "https://api.spotify.com/v1/search?q=x", "items": [],
                                                       "limit": 50, "next": None, "offset": 0, "previous": None,
                                                       "total": 0}}),
        ):
            with self.subTest(name):
                sps, ergebnis, log = _suche(antwort)
                self.assertIsNone(ergebnis)
                self.assertFalse(sps.errored)
                self.assertIn(LEER, log)
                self.assertFalse(_ohne_liste(log), log)

    def test_treffer_wird_gefunden(self):
        sps, ergebnis, log = _suche({"tracks": {"items": [_item("x", "Rush - Extended Mix", 300)]}})
        self.assertEqual(ergebnis, ("https://open.spotify.com/track/x", 300, "x"))
        self.assertFalse(sps.errored)
        self.assertFalse(_ohne_liste(log), log)

    def test_naechste_suche_setzt_errored_zurueck(self):
        client = _Antwort(None)
        log = []
        sps = SpotifySearch(client, log=log.append)
        self.assertIsNone(sps.find_upgrade("A", "Rush", 180))
        self.assertTrue(sps.errored)
        client._antwort = {"tracks": {"items": []}}
        self.assertIsNone(sps.find_upgrade("A", "Rush", 180))
        self.assertFalse(sps.errored)

    def test_ausnahme_bleibt_such_exception(self):
        class _Kaputt:
            def search(self, **_kw):
                raise Exception("http 429")

        log = []
        sps = SpotifySearch(_Kaputt(), log=log.append)
        self.assertIsNone(sps.find_upgrade("A", "Rush", 180))
        self.assertTrue(sps.errored)
        self.assertTrue(any("http 429" in zeile for zeile in log))
        self.assertFalse(_ohne_liste(log), log)


if __name__ == "__main__":
    unittest.main()
