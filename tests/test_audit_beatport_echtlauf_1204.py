"""Beatport: Faelle aus aufgezeichneten Antworten der Such-API (Pruefliste,
04.12.2026).

Anlass: die Auswertung dieser Antworten ergab 1 falschen Fund (C037), einen
Beinahe-Fehlfund (C245), 5 verpasste Funde (C024, C030, C032, C110, C120),
einen toten Release-Rueckfall und eine verkuemmerte Rueckfall-Anfrage.

Die Faelle laufen mit den aufgezeichneten Antworten (Pruefvorlage mit 18
Faellen in fixtures/beatport/suchantworten_auszug.jsonl, Kurzform der
Such-API) bzw. mit einer aufgezeichneten Release-Antwort
(fixtures/beatport/release_antworten.json). Kein Netz.
"""

import json
import unittest
from pathlib import Path
from unittest import mock

from musicautomate.shops import beatport as bp_mod
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.utils import extract_remix_author

FIX = Path(__file__).parent / "fixtures" / "beatport"
ROWS = {}
for _line in (FIX / "suchantworten_auszug.jsonl").read_text(encoding="utf-8").splitlines():
    _r = json.loads(_line)
    ROWS[_r["id"]] = _r
RELEASE = json.loads((FIX / "release_antworten.json").read_text(encoding="utf-8"))


def _api(e):
    """Kurzform der Vorlage -> Track-Objekt der Such-API."""
    return {"id": e["id"], "name": e["name"], "mix_name": e["mix"],
            "artists": [{"name": a} for a in e["artists"]],
            "remixers": [{"name": a} for a in e["remixers"]],
            "length_ms": e["len"] * 1000 if e["len"] else None}


def _e(tid, name, mix, artists, length, remixers=()):
    return {"id": tid, "name": name, "mix_name": mix,
            "artists": [{"name": a} for a in artists],
            "remixers": [{"name": a} for a in remixers],
            "length_ms": length * 1000}


def _tid(res):
    return int(res[0].rsplit("/", 1)[1]) if res else None


class _Replay:
    """Spielt die aufgezeichneten Antworten eines Falls nach. Eine Anfrage,
    die der Lauf nicht kannte (Anfrage hat sich geaendert), bekommt die
    Antwort der gleich-positionierten Anfrage derselben Art."""

    def __init__(self, row, transform=None):
        self.row = row
        self.transform = transform or (lambda lst: lst)
        self.queries = []

    def search(self):
        logs = []
        s = BeatportSearch(log=logs.append, auth=object())
        by_query, by_pos, cnt = {}, {}, {}
        for c in self.row["calls"]:
            by_query.setdefault((c["art"], c["anfrage"]), []).append(c)
            by_pos.setdefault(c["art"], []).append(c)

        def fake(art):
            def f(arg):
                self.queries.append((art, arg))
                i = cnt.get(art, 0)
                cnt[art] = i + 1
                lst = by_query.get((art, str(arg)))
                if lst:
                    c = lst[0] if len(lst) == 1 else lst.pop(0)
                elif i < len(by_pos.get(art, [])):
                    c = by_pos[art][i]
                else:
                    return []
                if c["eintraege"] is None:
                    return None
                if art == "_search_releases":
                    return []
                return self.transform([_api(e) for e in c["eintraege"]])
            return f
        s._search = fake("_search")
        s._search_releases = fake("_search_releases")
        s._fetch_release_tracks = fake("_fetch_release_tracks")
        return s, logs

    def run(self):
        s, logs = self.search()
        r = self.row
        res = s.find_upgrade(r["artist"], r["title"], r["len"], all_artists=r["all"])
        return res, s, logs


def _fake_search(results, releases=None, release_tracks=None):
    """BeatportSearch mit festen Antworten (ohne Netz)."""
    logs = []
    s = BeatportSearch(log=logs.append, auth=object())
    s._search = lambda q: list(results)
    s._search_releases = lambda q: list(releases or [])
    s._fetch_release_tracks = lambda rid: list((release_tracks or {}).get(rid, []))
    return s, logs


class TestBPE1AndereZusammenarbeit(unittest.TestCase):
    """BP-E1 (C037 'Phatt Bass - Extended Mix', Warp Brothers + Flymeon, 274 s).

    Anlass: Der Lauf tauschte gegen 'Phatt Bass [Extended Mix]' von Warp
    Brothers + DRAKK (317 s), eine ANDERE Zusammenarbeit; die richtige Fassung
    (Warp Brothers + Flymeon, 273 s) stand auf Rang 0 derselben Antwort.
    Ursache: _bp_artists_match ist erfuellt, sobald EIN Artist passt; die
    Artist-Mengen werden nie verglichen.
    Absicht: Steht in derselben Antwort ein Eintrag gleichen Titels mit genau
    der Spotify-Artist-Menge (Anker), ist ein Kandidat mit einem Artist, den
    Spotify nicht kennt, eine andere Zusammenarbeit."""

    def test_c037_kein_fund(self):
        res, _, logs = _Replay(ROWS["C037"]).run()
        self.assertIsNone(res, logs)

    def test_c037_reihenfolge_egal(self):
        res, _, logs = _Replay(ROWS["C037"], transform=lambda lst: list(reversed(lst))).run()
        self.assertIsNone(res, logs)

    def test_c037_drakk_vorne(self):
        def drakk_first(lst):
            drakk = [x for x in lst if x["id"] == 19169073]
            return drakk + [x for x in lst if x["id"] != 19169073]
        res, _, logs = _Replay(ROWS["C037"], transform=drakk_first).run()
        self.assertIsNone(res, logs)

    def test_ohne_anker_bleibt_es_c127_c128(self):
        """Spotify nennt vier Artists, Beatport zwei: kein Eintrag mit genau der
        Spotify-Menge -> keine Sperre, die richtigen Funde bleiben."""
        for cid, want in (("C127", 31401428), ("C128", 31401427)):
            with self.subTest(cid):
                res, _, logs = _Replay(ROWS[cid]).run()
                self.assertEqual(_tid(res), want, logs)

    def test_weniger_artists_als_spotify_bleibt_erlaubt(self):
        """Beatport laesst beim Extended Mix den Gast weg: kein fremder Artist."""
        s, logs = _fake_search([
            _e(1, "Phatt Bass", "Original Mix", ["Warp Brothers", "Flymeon"], 189),
            _e(2, "Phatt Bass", "Extended Mix", ["Warp Brothers"], 320),
        ])
        res = s.find_upgrade("Warp Brothers", "Phatt Bass", 190, all_artists=["Warp Brothers", "Flymeon"])
        self.assertEqual(_tid(res), 2, logs)

    def test_remixer_aus_dem_spotify_titel_ist_nicht_fremd(self):
        """Anlass: ohne Eintrag nur von Warp
        Brothers gab es auch ohne die Remixer-Regel keinen Anker, der Test
        blieb gruen. Mit dem Original von Warp Brothers allein waere das ein
        Anker, wenn der Remixer aus dem Spotify-Titel nicht zur Spotify-Menge
        zaehlte, und der echte Remix fiele als 'andere Zusammenarbeit' weg."""
        s, logs = _fake_search([
            _e(3, "Phatt Bass", "Original Mix", ["Warp Brothers"], 200),
            _e(1, "Phatt Bass", "Luca Agnelli Remix", ["Warp Brothers"], 200, remixers=["Luca Agnelli"]),
            _e(2, "Phatt Bass", "Luca Agnelli Extended Remix", ["Warp Brothers", "Luca Agnelli"], 325),
        ])
        res = s.find_upgrade("Warp Brothers", "Phatt Bass - Luca Agnelli Remix", 200,
                             all_artists=["Warp Brothers"])
        self.assertEqual(_tid(res), 2, logs)

    def test_feature_gast_aus_dem_spotify_titel_ist_nicht_fremd(self):
        """Anlass: Spotify nennt den Gast nur
        im Titel ('feat. Kai'), Beatport als Artist. Mit Anker (Original nur
        vom Haupt-Artist) darf der Gast nicht als fremd gelten, sonst geht der
        echte Extended Mix verloren."""
        s, logs = _fake_search([
            _e(1, "Phatt Bass", "Original Mix", ["Warp Brothers"], 200),
            _e(2, "Phatt Bass", "Extended Mix", ["Warp Brothers", "Kai"], 350),
        ])
        res = s.find_upgrade("Warp Brothers", "Phatt Bass (feat. Kai)", 200,
                             all_artists=["Warp Brothers"])
        self.assertEqual(_tid(res), 2, logs)

    def test_eintrag_mit_weniger_artists_ist_kein_anker(self):
        """Anlass: Rueckrichtung der
        Anker-Pruefung. Ein Eintrag, der nur einen Teil der Spotify-Artists
        nennt, ist KEIN Anker (Anker = genau die Spotify-Menge). Sonst fiele
        ein Kandidat mit einem anders geschriebenen Gast weg, obwohl die Regel
        ohne Anker nichts aendern soll (wie C127/C128)."""
        s, logs = _fake_search([
            _e(1, "Phatt Bass", "Original Mix", ["Warp Brothers"], 189),
            _e(2, "Phatt Bass", "Extended Mix", ["Warp Brothers", "Flymeon & MC Neo"], 320),
        ])
        res = s.find_upgrade("Warp Brothers", "Phatt Bass", 190,
                             all_artists=["Warp Brothers", "Flymeon"])
        self.assertEqual(_tid(res), 2, logs)

    def test_gast_den_der_eintrag_selbst_nennt_ist_nicht_fremd(self):
        """'(with Gast)' / 'feat. Gast' im Beatport-Eintrag: Credit, keine andere
        Zusammenarbeit (siehe test_kern_runde3)."""
        for mix in ("Extended Mix (with Gast)", "Extended Mix (feat. Gast)"):
            with self.subTest(mix):
                s, logs = _fake_search([
                    _e(1, "Phatt Bass", "Original Mix", ["Warp Brothers", "Flymeon"], 189),
                    _e(2, "Phatt Bass", mix, ["Warp Brothers", "Flymeon", "Gast"], 320),
                ])
                res = s.find_upgrade("Warp Brothers", "Phatt Bass", 190,
                                     all_artists=["Warp Brothers", "Flymeon"])
                self.assertEqual(_tid(res), 2, logs)

    def test_fremder_artist_ohne_anker_bleibt_wie_heute(self):
        """Ohne Anker keine Aenderung (bekannte Grenze): ein Eintrag mit
        zusaetzlichem Artist bleibt moeglich."""
        s, logs = _fake_search([
            _e(2, "Phatt Bass", "Extended Mix", ["Warp Brothers", "DRAKK"], 317),
        ])
        res = s.find_upgrade("Warp Brothers", "Phatt Bass - Radio Edit", 200,
                             all_artists=["Warp Brothers", "Flymeon"])
        self.assertEqual(_tid(res), 2, logs)


class TestBPE2Laenderkuerzel(unittest.TestCase):
    """BP-E2 (C245 'Faith', DBL, 223 s).

    Anlass: richtig gefunden, aber nur, weil der DBL-Eintrag auf Rang 0 stand;
    umgedreht nahm die App 'Faith' von dBL (UK) (306 s, anderer Artist).
    Ursache: artist_names_match laesst ein Laenderkuerzel als letztes Wort fallen.
    Absicht: Steht in derselben Antwort ein Eintrag gleichen Titels von einem
    Artist, der dem Spotify-Namen ohne Lockerung entspricht, ist der Namensvetter
    mit Kuerzel ein anderer Artist."""

    def test_c245_umgedreht(self):
        res, _, logs = _Replay(ROWS["C245"], transform=lambda lst: list(reversed(lst))).run()
        self.assertEqual(_tid(res), 31231652, logs)

    def test_c245_wie_im_lauf(self):
        res, _, logs = _Replay(ROWS["C245"]).run()
        self.assertEqual(_tid(res), 31231652, logs)

    def test_c093_kuerzel_am_richtigen_artist_bleibt(self):
        """Beatport haengt das Kuerzel an den RICHTIGEN Artist ('Exceed (UK)');
        ohne Titel-Anker bleibt die Lockerung."""
        res, _, logs = _Replay(ROWS["C093"]).run()
        self.assertEqual(_tid(res), 31299584, logs)

    def test_anker_nur_mit_gleichem_titel(self):
        """Ein exakt gleichnamiger Artist mit einem ANDEREN Titel ist kein Anker."""
        s, logs = _fake_search([
            _e(1, "Blinded", "Extended Mix", ["The Rocketman", "Exceed (UK)"], 310),
            _e(2, "Other Song", "Extended Mix", ["Exceed"], 300),
        ])
        res = s.find_upgrade("The Rocketman", "Blinded", 195, all_artists=["The Rocketman", "Exceed"])
        self.assertEqual(_tid(res), 1, logs)


class TestBPE3ReleaseRueckfall(unittest.TestCase):
    """BP-E3: Release-Rueckfall im echten Betrieb tot.

    Anlass: release_antworten.json (echte Release-Suche): 5 geliefert, 0 erkannt;
    im Lauf 42 Release-Suchen, 0 erkannte Releases, still ohne errored.
    Ursache: _collect_releases verlangt 'release_date'; echte Releases tragen
    'new_release_date'/'publish_date'. Dazu kommt die Trackliste seitenweise
    (per_page 10, 'next')."""

    def _release_response(self):
        return {"releases": RELEASE["releases_roh"], "count": 10000, "next": "x", "previous": None,
                "page": "1/400", "per_page": 25, "order": []}

    def test_echte_releases_werden_erkannt(self):
        out = []
        BeatportSearch._collect_releases(self._release_response(), out)
        self.assertEqual([r["id"] for r in out], [r["id"] for r in RELEASE["releases_roh"]])

    def test_tracks_werden_nicht_als_release_erkannt(self):
        out = []
        BeatportSearch._collect_releases(RELEASE["tracks_antwort"], out)
        self.assertEqual(out, [])

    def _mock_get(self, pages, status=None):
        calls = []

        class R:
            def __init__(self, code, payload):
                self.status_code, self._p, self.text = code, payload, "x"

            def json(self):
                return self._p

        def get(url, params=None, headers=None, timeout=None):
            calls.append((url, dict(params or {})))
            if "catalog/search" in url:
                return R(200, self._release_response())
            page = int((params or {}).get("page", 1))
            if status and page in status:
                return R(status[page], {})
            return R(200, pages[page - 1])
        return get, calls

    def _auth(self):
        a = mock.Mock()
        a.get_access_token.return_value = "tok"
        return a

    def test_search_releases_echt(self):
        get, _ = self._mock_get([])
        s = BeatportSearch(log=lambda *_: None, auth=self._auth())
        with mock.patch.object(bp_mod.requests, "get", side_effect=get):
            rel = s._search_releases("GEMINI band tees")
        self.assertEqual(len(rel), 5)

    def test_eintraege_ohne_erkennbares_release_sind_unlesbar(self):
        s = BeatportSearch(log=lambda *_: None, auth=self._auth())
        resp = {"releases": [{"foo": 1}, {"bar": 2}], "count": 2}

        class R:
            status_code, text = 200, "x"

            def json(self):
                return resp
        with mock.patch.object(bp_mod.requests, "get", return_value=R()):
            self.assertIsNone(s._search_releases("x"))

    def test_leere_release_liste_ist_kein_fehler(self):
        s = BeatportSearch(log=lambda *_: None, auth=self._auth())

        class R:
            status_code, text = 200, "x"

            def json(self):
                return {"releases": [], "count": 0, "next": None}
        with mock.patch.object(bp_mod.requests, "get", return_value=R()):
            self.assertEqual(s._search_releases("x"), [])

    def _pages(self):
        """Echte Trackliste (3 Tracks), aufgeteilt auf zwei Seiten wie bei per_page 2."""
        res = RELEASE["tracks_antwort"]["results"]
        return [{"next": "api.beatport.com/v4/catalog/releases/6556896/tracks/?page=2", "previous": None,
                 "count": 3, "page": "1/2", "per_page": 2, "results": res[:2]},
                {"next": None, "previous": "x", "count": 3, "page": "2/2", "per_page": 2, "results": res[2:]}]

    def test_alle_seiten_der_trackliste(self):
        get, calls = self._mock_get(self._pages())
        s = BeatportSearch(log=lambda *_: None, auth=self._auth())
        with mock.patch.object(bp_mod.requests, "get", side_effect=get):
            tracks = s._fetch_release_tracks(6556896)
        self.assertEqual([t["id"] for t in tracks], [27736018, 27736019, 27736020])
        self.assertEqual(len(calls), 2)

    def test_folgeseite_scheitert_ist_unvollstaendig(self):
        get, _ = self._mock_get(self._pages(), status={2: 503})
        s = BeatportSearch(log=lambda *_: None, auth=self._auth())
        with mock.patch.object(bp_mod.requests, "get", side_effect=get):
            self.assertIsNone(s._fetch_release_tracks(6556896))

    def test_404_auf_folgeseite_ist_unvollstaendig(self):
        """Anlass: 404/410 heisst nur auf
        Seite 1 'Release weg' ([]). Auf einer Folgeseite fehlen die hinteren
        Tracks: unvollstaendig (None), nicht still die erste Seite oder []."""
        for code in (404, 410):
            with self.subTest(code=code):
                get, _ = self._mock_get(self._pages(), status={2: code})
                s = BeatportSearch(log=lambda *_: None, auth=self._auth())
                with mock.patch.object(bp_mod.requests, "get", side_effect=get):
                    self.assertIsNone(s._fetch_release_tracks(6556896))

    def test_404_auf_seite_1_ist_release_weg(self):
        get, _ = self._mock_get(self._pages(), status={1: 404})
        s = BeatportSearch(log=lambda *_: None, auth=self._auth())
        with mock.patch.object(bp_mod.requests, "get", side_effect=get):
            self.assertEqual(s._fetch_release_tracks(6556896), [])

    def test_seitenobergrenze(self):
        """Eine Trackliste, die nie endet, ist nach der Obergrenze unvollstaendig."""
        page = dict(self._pages()[0])
        get, calls = self._mock_get([page] * 100)
        s = BeatportSearch(log=lambda *_: None, auth=self._auth())
        with mock.patch.object(bp_mod.requests, "get", side_effect=get):
            self.assertIsNone(s._fetch_release_tracks(6556896))
        self.assertEqual(len(calls), bp_mod.RELEASE_TRACK_PAGES_MAX)

    def _find_via_release(self, title, length, artist="Gemini Band", releases=None):
        tracks = {r["id"]: [] for r in RELEASE["releases_roh"]}
        tracks[6556896] = RELEASE["tracks_antwort"]["results"]
        s, logs = _fake_search([], releases=releases or RELEASE["releases_roh"], release_tracks=tracks)
        return s.find_upgrade(artist, title, length, all_artists=[artist]), s, logs

    def test_release_rueckfall_findet(self):
        res, s, logs = self._find_via_release("Trộm Tâm - Radio Edit", 200)
        self.assertEqual(_tid(res), 27736018, logs)
        self.assertFalse(s.errored)

    def test_release_rueckfall_gleiche_pruefungen(self):
        """Release-Tracks durchlaufen dieselben Pruefungen wie Suchtreffer:
        gleich lang -> kein Fund; anderer Titel desselben Artists -> kein Fund;
        fremder Remix -> kein Fund."""
        for title, length in (("Trộm Tâm", 285), ("Best Mistake", 120), ("Trộm Tâm - Mike Remix", 200)):
            with self.subTest(title=title, length=length):
                res, _, logs = self._find_via_release(title, length)
                self.assertIsNone(res, logs)

    def test_fremd_release_desselben_artists(self):
        """Nur das fremde Release des Artists (andere Titel) -> nichts."""
        rel = [r for r in RELEASE["releases_roh"] if r["id"] != 6556896]
        res, _, logs = self._find_via_release("Trộm Tâm - Radio Edit", 200, releases=rel)
        self.assertIsNone(res, logs)

    def test_release_track_andere_zusammenarbeit(self):
        """BP-E1 gilt auch fuer Release-Tracks."""
        own = _e(1, "Phatt Bass", "Original Mix", ["Warp Brothers", "Flymeon"], 189)
        other = _e(2, "Phatt Bass", "Extended Mix", ["Warp Brothers", "DRAKK"], 317)
        rel = {"id": 9, "name": "Phatt Bass", "artists": [{"name": "Warp Brothers"}],
               "new_release_date": "2024-06-28", "publish_date": "2024-06-28"}
        s, logs = _fake_search([], releases=[rel], release_tracks={9: [other, own]})
        res = s.find_upgrade("Warp Brothers", "Phatt Bass", 190, all_artists=["Warp Brothers", "Flymeon"])
        self.assertIsNone(res, logs)


class TestBPE4RueckfallAnfrage(unittest.TestCase):
    """BP-E4: Die Rueckfall-Anfrage nahm das letzte Wort des Artists als
    'Nachnamen' -> 'gemini s' (C021), 'combination D' (C214), 'a l envers D'
    (C246). Absicht: kein Ein-Zeichen-Wort als Suchwort."""

    def _fallback_query(self, cid):
        rep = _Replay(ROWS[cid])
        rep.run()
        return [q for art, q in rep.queries if art == "_search"][1]

    def test_c214(self):
        self.assertEqual(self._fallback_query("C214"), "combination Loic")

    def test_c246(self):
        self.assertEqual(self._fallback_query("C246"), "a l envers Loic")

    def test_c021_ohne_nachnamen(self):
        self.assertEqual(self._fallback_query("C021"), "gemini")

    def test_normaler_nachname_unveraendert(self):
        queries = []
        s, _ = _fake_search([])
        s._search = lambda q: queries.append(q) or []
        s.find_upgrade("Victor Ruiz", "Love Story 2026", 228, all_artists=["Victor Ruiz"])
        self.assertEqual(queries, ["Victor Ruiz love story 2026", "love story 2026 Ruiz"])

    def test_remixer_bleibt_in_der_anfrage(self):
        queries = []
        s, _ = _fake_search([])
        s._search = lambda q: queries.append(q) or []
        s.find_upgrade("Loic D", "Combination - Mike Remix", 228, all_artists=["Loic D"])
        self.assertEqual(queries[1], "combination Loic mike")


class TestBPE5ExtendedVorRemixer(unittest.TestCase):
    """BP-E5 (C110 'Pulchra - EPICX Remix', 184 s): richtig waere 'Pulchra
    [Extended EPICX Remix]' (274 s). Ursache: der Remixer wurde als
    'extended epicx' gelesen. Absicht: 'Extended <Name> Remix' wie
    '<Name> Extended Remix'."""

    def test_remixer(self):
        self.assertEqual(extract_remix_author("Pulchra - Extended EPICX Remix"), "epicx")
        self.assertEqual(extract_remix_author("Pulchra (Extended JOJ (IT) Remix)"), extract_remix_author("Pulchra (JOJ (IT) Remix)"))

    def test_c110_fund(self):
        res, _, logs = _Replay(ROWS["C110"]).run()
        self.assertEqual(_tid(res), 31343250, logs)

    def test_namen_ohne_extended_bleiben(self):
        for text, want in (("X - Radio Killer Remix", "radio killer"), ("X - Club Dogo Remix", "club dogo"),
                           ("X - Extended Remix", None), ("X - Mike Extended Remix", "mike")):
            with self.subTest(text):
                self.assertEqual(extract_remix_author(text), want)


class TestBPE6RemixImTracknamen(unittest.TestCase):
    """BP-E6 (C024 'Face Down (Ass Up) [Restricted & Revoxx Rework]', 228 s):
    richtig waere derselbe Name mit [Extended Mix] (276 s). Ursache: die
    Remix-Eigenschaft wurde nur aus dem Mix-Namen gelesen."""

    def test_c024_fund(self):
        res, _, logs = _Replay(ROWS["C024"]).run()
        self.assertEqual(_tid(res), 31100862, logs)

    def test_abgelehnte_bleiben_abgelehnt(self):
        for cid in ("C025", "C091", "C111", "C112", "C174"):
            with self.subTest(cid):
                res, _, logs = _Replay(ROWS[cid]).run()
                self.assertIsNone(res, logs)

    def test_original_gegen_rework_im_namen(self):
        s, logs = _fake_search([_e(1, "Face Down (Ass Up) [Restricted & Revoxx Rework]", "Extended Mix",
                                   ["Restricted", "RevoXx"], 276)])
        self.assertIsNone(s.find_upgrade("Restricted", "Face Down (Ass Up)", 200,
                                         all_artists=["Restricted"]), logs)

    def test_fremder_rework_im_namen(self):
        s, logs = _fake_search([_e(1, "Face Down (Ass Up) [Mike Rework]", "Extended Mix",
                                   ["Restricted", "Mike"], 276)])
        self.assertIsNone(s.find_upgrade("Restricted", "Face Down (Ass Up) [Restricted & Revoxx Rework]", 200,
                                         all_artists=["Restricted", "Revoxx"]), logs)


class TestBPE7ReRubSchreibweise(unittest.TestCase):
    """BP-E7 (C120 "Lookin' Good (Re Rub)", 245 s): richtig waere
    "Lookin' Good (Re-Rub)" [Re-Rub] (364 s). Ursache: nur ein wortgleicher
    Mix-Name wurde vom Spotify-Titel abgeschnitten ('Re-Rub' != 'Re Rub')."""

    def test_c120_fund(self):
        res, _, logs = _Replay(ROWS["C120"]).run()
        self.assertEqual(_tid(res), 31323217, logs)

    def test_extended_mix_bleibt_keine_re_rub(self):
        s, logs = _fake_search([_e(1, "Lookin' Good", "Extended Mix", ["Lisa Lashes"], 407)])
        self.assertIsNone(s.find_upgrade("Lisa Lashes", "Lookin' Good (Re Rub)", 245,
                                         all_artists=["Lisa Lashes"]), logs)


class TestBPE8JahrImMixNamen(unittest.TestCase):
    """BP-E8 (C030 'Love Story 2026', C032 'Eclipse 2026'): Beatport fuehrt
    'Love Story [2026 Mix]' / 'Eclipse [2026 Mix]'. Ursache: die Jahreszahl
    steht bei Spotify im Titel, bei Beatport im Mix-Namen. Nur GENAU dieselbe
    Jahreszahl."""

    def test_c030_c032(self):
        for cid, want in (("C030", 31162263), ("C032", 31162269)):
            with self.subTest(cid):
                res, _, logs = _Replay(ROWS[cid]).run()
                self.assertEqual(_tid(res), want, logs)

    def test_andere_jahreszahl_oder_original(self):
        for mix in ("2019 Mix", "Original Mix", "Extended Mix", "2026 Remix"):
            with self.subTest(mix):
                s, logs = _fake_search([_e(1, "Love Story", mix, ["Victor Ruiz"], 400)])
                self.assertIsNone(s.find_upgrade("Victor Ruiz", "Love Story 2026", 228,
                                                 all_artists=["Victor Ruiz"]), logs)

    def test_nur_jahreszahl_als_titel(self):
        s, logs = _fake_search([_e(1, "1999", "2026 Mix", ["Victor Ruiz"], 400)])
        self.assertIsNone(s.find_upgrade("Victor Ruiz", "2026", 228, all_artists=["Victor Ruiz"]), logs)

    def test_jahreszahl_im_beatport_namen_wie_bisher(self):
        s, logs = _fake_search([_e(1, "Love Story 2026", "Extended Mix", ["Victor Ruiz"], 400)])
        self.assertEqual(_tid(s.find_upgrade("Victor Ruiz", "Love Story 2026", 228,
                                             all_artists=["Victor Ruiz"])), 1, logs)


class TestQU05Obergrenze(unittest.TestCase):
    """QU-05: dieselbe Laengen-Obergrenze wie im Spotify-Schritt
    (utils.exceeds_max_len). Ein 45-Minuten-'Extended Mix' ist keine Fassung."""

    def test_zu_lang(self):
        s, logs = _fake_search([_e(1, "Recalibrate", "Extended Mix", ["sin:port"], 2700)])
        self.assertIsNone(s.find_upgrade("sin:port", "Recalibrate - Original Mix", 335,
                                         all_artists=["sin:port"]), logs)
        self.assertFalse(s.errored)

    def test_an_der_grenze_noch_fund(self):
        s, logs = _fake_search([_e(1, "Recalibrate", "Extended Mix", ["sin:port"], 935)])
        self.assertEqual(_tid(s.find_upgrade("sin:port", "Recalibrate - Original Mix", 335,
                                             all_artists=["sin:port"])), 1, logs)


if __name__ == "__main__":
    unittest.main()
