"""Audit 04.12.2026, Paket Hypeddit (HY-03/KA-01, HY-05, Teil von HY-01).

Die Seiten-Attrappen bilden die echten Gate-Seiten aus dem Audit nach
(aufgezeichnete Seiten): dieselbe Zeile
``var jsonGateData  = {...};``, dieselbe ``var step_array = [...]`` und
dasselbe ``<input type="hidden" name="duration" id="duration" value="…">``.
Artist, Titel, UID und Laenge stammen aus den echten Seiten.
"""

import json
import unittest
from unittest import mock

import requests

from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops.hypeddit import HypedditSearch, _gate_match_pass


def _seite(artist, title, uid="8xuwae", duration="168000", step=True,
           genre="Hardcore \\/ Hard Techno"):
    """HTML im Aufbau der echten Gate-Seite benefice/sweat-freedl."""
    gate = json.dumps({"artist_name": artist, "title": title, "uid": uid},
                      ensure_ascii=False)
    gate = gate[:-1] + f', "genre":"{genre}", "eventID":"event.visit.x"}}'
    zeilen = [
        "<html><head><title>" + title + " by " + artist
        + " | Free Download on Hypeddit</title></head><body>",
        f'<input type="hidden" name="duration" id="duration" value="{duration}" />',
        "<script>",
        f"    var jsonGateData  = {gate};",
    ]
    if step:
        zeilen.append('    var step_array = [["Email"],["SoundCloud"],["Instagram"],["Spotify (Optional) "]];')
    zeilen += [
        "        genreLayer = jsonGateData['genre'];",
        "</script></body></html>",
    ]
    return "\n".join(zeilen)


def _resp(status=200, text=""):
    r = requests.Response()
    r.status_code = status
    r._content = text.encode("utf-8")
    r.url = "https://hypeddit.com/x"
    return r


class _NoSleep(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(hyp_mod.time, "sleep", lambda *a, **k: None)
        p.start()
        self.addCleanup(p.stop)


def _find(seiten, artist, title, all_artists=None, spotify_len=None, log=None):
    """find_track_url mit fester Kandidatenliste (url -> HTML) ohne Netz."""
    urls = list(seiten)
    abrufe = []

    def fake_get(url, **k):
        abrufe.append(url)
        x = seiten[url]
        if isinstance(x, Exception):
            raise x
        return x if isinstance(x, requests.Response) else _resp(200, x)

    hs = HypedditSearch(log=log, spotify_len=spotify_len) if spotify_len is not None \
        else HypedditSearch(log=log)
    with mock.patch.object(hs, "_ddg_search", return_value=urls), \
         mock.patch.object(hyp_mod.requests, "get", side_effect=fake_get):
        url = hs.find_track_url(artist, title, all_artists=all_artists)
    return hs, url, abrufe


def _resolve(seite, artist, title, all_artists=None, spotify_len=None,
             url="https://hypeddit.com/benefice/sweat-freedl"):
    hs = HypedditSearch(spotify_len=spotify_len) if spotify_len is not None else HypedditSearch()
    antwort = seite if isinstance(seite, requests.Response) else _resp(200, seite)
    with mock.patch.object(hyp_mod.requests, "get", return_value=antwort):
        res = hs.resolve_gate_url(url, artist, title, all_artists=all_artists)
    return hs, res


# ---------------------------------------------------------------------------
# HY-03 / KA-01: Solo-Artist wie im Kern (artist_names_match)
# ---------------------------------------------------------------------------

class TestSoloArtistWieKern(unittest.TestCase):
    """Anlass: Audit 04.12.2026 HY-03/KA-01. Pass 1 verglich einen Solo-Gate-
    Artist nur per _normalize-Gleichheit ('Dr Peacock' != 'Dr. Peacock',
    'Straikerz' != 'The Straikerz'), der Collab-Weg dagegen Teil fuer Teil per
    artist_names_match ('Straikerz & Villain' traf). Ursache: veraltete
    Begruendung 'Fuzzy-Schwelle' — artist_names_match hat seit 30.11. keine
    mehr. Absicht: beide Wege gleich, solo ueber artist_names_match; der Titel
    bleibt exakt."""

    def test_dr_peacock_schreibweisen(self):
        # Echter Track: Dr. Peacock - Trip to Ireland (243 s); Schreibweisen
        # 'Dr Peacock' (hypeddit.com/14zf73) und 'Dr.Peacock' (pk59pb) echt.
        for gate_artist in ("Dr Peacock", "Dr.Peacock"):
            with self.subTest(gate_artist=gate_artist):
                self.assertEqual(_gate_match_pass(gate_artist, "Trip To Ireland",
                                                  "Dr. Peacock", "Trip to Ireland",
                                                  ["Dr. Peacock"]), 1)

    def test_dj_praefix_the_und_laenderkuerzel(self):
        # Echte Korpus-Tracks C148, C054, C137.
        faelle = [
            ("Mad Dog", "Your Soul - Radio Edit", "Dj Mad Dog", "Your Soul - Radio Edit", ["Dj Mad Dog"]),
            ("Straikerz", "Fireman", "The Straikerz", "Fireman", ["The Straikerz", "Villain"]),
            ("Rein", "The Pulse", "Rein (NL)", "The Pulse", ["Rein (NL)"]),
        ]
        for ga, gt, a, ti, alle in faelle:
            with self.subTest(gate=ga):
                self.assertEqual(_gate_match_pass(ga, gt, a, ti, alle), 1)

    def test_solo_und_collab_weg_gleich(self):
        # KA-01: Collab-Weg traf schon, Solo jetzt auch.
        self.assertEqual(_gate_match_pass("Straikerz & Villain", "Fireman",
                                          "The Straikerz", "Fireman",
                                          ["The Straikerz", "Villain"]), 1)
        self.assertEqual(_gate_match_pass("Straikerz", "Fireman",
                                          "The Straikerz", "Fireman",
                                          ["The Straikerz", "Villain"]), 1)

    def test_ohne_all_artists_ebenso(self):
        self.assertEqual(_gate_match_pass("Dr Peacock", "Trip To Ireland",
                                          "Dr. Peacock", "Trip to Ireland"), 1)

    def test_gegenprobe_tippfehler_bleibt_abgelehnt(self):
        self.assertIsNone(_gate_match_pass("Benefise", "Halloween", "Benefice",
                                           "Halloween", ["Benefice", "Enfor"]))
        self.assertIsNone(_gate_match_pass("Benefic", "Sweat", "Benefice", "Sweat", ["Benefice"]))

    def test_gegenprobe_fremder_artist_gleicher_titel(self):
        for ga in ("Somebody Else", "Peacock", "Dr. Peacock & Fortanoiza", "Mercy"):
            with self.subTest(gate_artist=ga):
                self.assertIsNone(_gate_match_pass(ga, "Trip to Ireland", "Dr. Peacock",
                                                   "Trip to Ireland", ["Dr. Peacock"]))
        # 'No Mercy' ist nicht 'Mercy' (Kernregel)
        self.assertIsNone(_gate_match_pass("Mercy", "Where Do You Go", "No Mercy",
                                           "Where Do You Go", ["No Mercy"]))

    def test_gegenprobe_titel_bleibt_exakt(self):
        # Artist jetzt locker gleich, aber andere Fassung -> weiter None.
        self.assertIsNone(_gate_match_pass("Mad Dog", "Your Soul", "Dj Mad Dog",
                                           "Your Soul - Radio Edit", ["Dj Mad Dog"]))
        self.assertIsNone(_gate_match_pass("Dr Peacock", "Trip To Ireland (Vandermou Bootleg)",
                                           "Dr. Peacock", "Trip to Ireland", ["Dr. Peacock"]))
        self.assertIsNone(_gate_match_pass("Straikerz", "Fireman (Extended Mix)",
                                           "The Straikerz", "Fireman", ["The Straikerz", "Villain"]))


# ---------------------------------------------------------------------------
# HY-01 (Teil): ein deutlich KUERZERES Gate ist kein Fund
# ---------------------------------------------------------------------------

class TestKuerzeresGate(_NoSleep):
    """Anlass: Audit 04.12.2026 HY-01 (Teil, 'uebersehen'):
    die echte Seite benefice/sweat-freedl mit duration 60000 statt 168000
    wurde fuer Spotify 'Benefice - Sweat' (168 s) angenommen. Ursache: das
    Feld duration der Gate-Seite wurde nie gelesen, die Spotify-Laenge kam
    nicht an. Absicht: wie SoundCloud (_LEN_TOLERANCE 5 s) ist ein Gate, das
    mehr als 5 s kuerzer ist, kein Fund. Gleich lang bleibt ein Fund
    (bekannte Entscheidung), fehlende Laenge bleibt ungeprueft."""

    def test_fetch_liest_duration(self):
        with mock.patch.object(hyp_mod.requests, "get",
                               return_value=_resp(200, _seite("Benefice", "Sweat [FREE DOWNLOAD]"))):
            info = HypedditSearch._fetch_track_info("https://hypeddit.com/benefice/sweat-freedl")
        self.assertEqual(info["duration"], 168)

    def test_fetch_leere_duration_ist_none(self):
        # Echt: drpeacock/vielleichtvielleicht hat value="".
        with mock.patch.object(hyp_mod.requests, "get",
                               return_value=_resp(200, _seite("Dr. Peacock & Fortanoiza",
                                                              "This is Not Trip to Germany (Vielleicht Vielleicht Bootleg)",
                                                              duration=""))):
            info = HypedditSearch._fetch_track_info("https://hypeddit.com/drpeacock/vielleichtvielleicht")
        self.assertIsNone(info["duration"])

    def test_resolve_kuerzeres_gate_ist_kein_fund(self):
        hs, res = _resolve(_seite("Benefice", "Sweat [FREE DOWNLOAD]", duration="60000"),
                           "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNone(res)
        self.assertFalse(hs.errored)

    def test_find_kuerzeres_gate_ist_kein_fund(self):
        hs, url, _ = _find({"https://hypeddit.com/benefice/sweat-freedl":
                            _seite("Benefice", "Sweat [FREE DOWNLOAD]", duration="60000")},
                           "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNone(url)
        self.assertFalse(hs.errored)

    def test_toleranz_fuenf_sekunden(self):
        for ms, erwartet in (("163000", True), ("162000", False), ("162999", False)):
            with self.subTest(duration=ms):
                _, res = _resolve(_seite("Benefice", "Sweat [FREE DOWNLOAD]", duration=ms),
                                  "Benefice", "Sweat", ["Benefice"], spotify_len=168)
                self.assertEqual(res is not None, erwartet)

    def test_kuerzeres_gate_beendet_suche_nicht(self):
        # Ein kuerzerer Pass-1-Treffer darf den Fruehabbruch nicht ausloesen,
        # das richtige Gate dahinter wird noch abgerufen und gefunden.
        seiten = {
            "https://hypeddit.com/benefice/sweat-teaser": _seite("Benefice", "Sweat", uid="a1", duration="60000"),
            "https://hypeddit.com/benefice/sweat-freedl": _seite("Benefice", "Sweat [FREE DOWNLOAD]", duration="168000"),
        }
        hs, url, abrufe = _find(seiten, "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertEqual(url, "https://hypeddit.com/benefice/sweat-freedl")
        self.assertEqual(len(abrufe), 2)

    def test_gleich_lang_bleibt_fund_echtlauf_e01_bis_e05(self):
        # Echtlauf Audit 04.12.2026 E01-E05: Gate-Laenge = Spotify-Laenge,
        # gewollte Funde (bekannte Entscheidung) — muessen bleiben.
        faelle = [
            ("https://hypeddit.com/benefice/sweat-freedl", "Benefice", "Sweat [FREE DOWNLOAD]", "8xuwae", "168000",
             "Benefice", "Sweat", ["Benefice"], 168),
            ("https://hypeddit.com/benefice-enfor/halloween", "Benefice & Enfor", "Halloween [Free Download]", "u2", "244000",
             "Benefice", "Halloween", ["Benefice", "Enfor"], 244),
            ("https://hypeddit.com/benefice/lets-play-freedl", "Benefice", "Let's play [Free Download]", "u3", "160000",
             "Benefice", "Let's Play", ["Benefice"], 160),
            ("https://hypeddit.com/trypd/thecult", "Trypdø", "The Cult", "u4", "247000",
             "Trypdø", "The Cult", ["Trypdø"], 247),
            ("https://hypeddit.com/hs77ic", "Dr. Peacock & Tanukichi", "Lofi Rumba", "hs77ic", "136000",
             "Dr. Peacock", "Lofi Rumba", ["Dr. Peacock", "Tanukichi"], 136),
        ]
        for url, ga, gt, uid, ms, a, ti, alle, sp in faelle:
            with self.subTest(track=f"{a} - {ti}"):
                _, gefunden, _ = _find({url: _seite(ga, gt, uid=uid, duration=ms)}, a, ti, alle, spotify_len=sp)
                self.assertEqual(gefunden, url)
                _, res = _resolve(_seite(ga, gt, uid=uid, duration=ms), a, ti, alle, spotify_len=sp, url=url)
                self.assertEqual(res, url)

    def test_ohne_laenge_unveraendert(self):
        # Leere duration (echte Seite vielleichtvielleicht) oder keine
        # Spotify-Laenge: ungeprueft wie bisher, kein stiller Verlust.
        _, res = _resolve(_seite("Benefice", "Sweat [FREE DOWNLOAD]", duration=""),
                          "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNotNone(res)
        _, res = _resolve(_seite("Benefice", "Sweat [FREE DOWNLOAD]", duration="60000"),
                          "Benefice", "Sweat", ["Benefice"])
        self.assertIsNotNone(res)
        hs = HypedditSearch()
        hs.search = lambda q: [{"title": "Sweat", "artist": "Benefice", "genre": "", "uid": "u",
                                "hypeddit_url": "https://hypeddit.com/benefice/sweat-freedl"}]
        self.assertIsNotNone(hs.find_track_url("Benefice", "Sweat", all_artists=["Benefice"]))

    def test_laengeres_gate_bleibt_fund(self):
        _, res = _resolve(_seite("Benefice", "Sweat [FREE DOWNLOAD]", duration="300000"),
                          "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNotNone(res)

    def test_kuerzer_wird_geloggt(self):
        zeilen = []
        with mock.patch.object(hyp_mod, "t", side_effect=lambda s: s):
            _find({"https://hypeddit.com/benefice/sweat-freedl":
                   _seite("Benefice", "Sweat [FREE DOWNLOAD]", duration="60000")},
                  "Benefice", "Sweat", ["Benefice"], spotify_len=168, log=zeilen.append)
        self.assertTrue(any("60s < 168s" in z for z in zeilen), zeilen)


# ---------------------------------------------------------------------------
# HY-05 (Teil): 200 ohne Gate-Daten
# ---------------------------------------------------------------------------

class TestSeiteOhneGateDaten(_NoSleep):
    """Anlass: Audit 04.12.2026 HY-05 (Urteil teilweise). Eine Seite mit
    HTTP 200 ohne lesbare Gate-Daten (Cloudflare-Zwischenseite 'Just a
    moment…', leerer Body, geaenderter Seitenaufbau einer Gate-Seite) galt
    als 'keine Track-Seite' und die Suche als vollstaendig — der Track landete
    still auf der Skip-Liste. Ursache: _fetch_track_info gab dafuer None
    zurueck wie fuer eine echte Nicht-Gate-Seite. Absicht: nur bei
    eindeutigen Merkmalen errored; eine echte Nicht-Download-Seite
    (hypeddit.com/benefice/sweat: jsonGateData OHNE step_array) und eine
    gewoehnliche Seite ohne Gate bleiben ohne Fehler."""

    URL = "https://hypeddit.com/benefice/sweat-freedl"
    CHALLENGE = ("<!DOCTYPE html><html><head><title>Just a moment...</title></head>"
                 "<body><div id=\"cf-chl-widget\">Checking your browser</div></body></html>")

    def _beide(self, seite):
        hs_f, url_f, _ = _find({self.URL: _resp(200, seite)}, "Benefice", "Sweat", ["Benefice"])
        hs_r, url_r = _resolve(_resp(200, seite), "Benefice", "Sweat", ["Benefice"])
        return (hs_f, url_f), (hs_r, url_r)

    def test_challenge_seite_ist_unvollstaendig(self):
        for hs, url in self._beide(self.CHALLENGE):
            self.assertIsNone(url)
            self.assertTrue(hs.errored)
            self.assertTrue(hs.blocked, "Zwischenseite = Sperre, keine weiteren Abrufe")

    def test_leere_seite_ist_unvollstaendig(self):
        for seite in ("", "   \n"):
            for hs, url in self._beide(seite):
                self.assertIsNone(url)
                self.assertTrue(hs.errored)

    def test_gate_seite_ohne_lesbare_gate_daten_ist_unvollstaendig(self):
        # Seitenaufbau geaendert: step_array da, jsonGateData umbenannt.
        seite = _seite("Benefice", "Sweat [FREE DOWNLOAD]").replace("jsonGateData", "gateData")
        for hs, url in self._beide(seite):
            self.assertIsNone(url)
            self.assertTrue(hs.errored)
            self.assertFalse(hs.blocked)

    def test_gate_seite_mit_kaputtem_json_ist_unvollstaendig(self):
        seite = _seite("Benefice", "Sweat [FREE DOWNLOAD]").replace('"uid"', ',,"uid"')
        for hs, url in self._beide(seite):
            self.assertIsNone(url)
            self.assertTrue(hs.errored)

    def test_gegenprobe_echte_nicht_download_seite(self):
        # hypeddit.com/benefice/sweat: 200, jsonGateData, KEIN step_array.
        seite = _seite("Benefice", "Sweat [FREE DOWNLOAD]", step=False)
        for hs, url in self._beide(seite):
            self.assertIsNone(url)
            self.assertFalse(hs.errored)
            self.assertFalse(hs.blocked)

    def test_gegenprobe_gewoehnliche_seite_ohne_gate(self):
        seite = "<html><head><title>Benefice | Hypeddit</title></head><body>Profil</body></html>"
        for hs, url in self._beide(seite):
            self.assertIsNone(url)
            self.assertFalse(hs.errored)

    def test_challenge_bricht_weitere_abrufe_ab(self):
        seiten = {f"https://hypeddit.com/a/t{i}": _resp(200, self.CHALLENGE) for i in range(5)}
        hs, url, abrufe = _find(seiten, "Benefice", "Sweat", ["Benefice"])
        self.assertIsNone(url)
        self.assertEqual(len(abrufe), 1)


class TestNachtragHY05(_NoSleep):
    """Anlass: Nachtrag zur Behebung HY-05 (04.12.2026). (1) Das
    Challenge-Merkmal '<title>Just a moment' traf auch echte Gate-Seiten,
    denn Hypeddit setzt den Gate-Titel an den Anfang des <title> (echt:
    '<title>Sweat [FREE DOWNLOAD] by Benefice | Free Download on Hypeddit').
    Ein Track 'Just a Moment' galt als Sperre, die Suche brach ab. (2) Eine
    Gate-Seite mit step_array und lesbarem jsonGateData, aber umbenannten
    Schluesseln title/artist_name, wurde still zum 'anderen Track'.
    Ursache: (1) die Challenge-Pruefung lief vor der Pruefung auf Gate-Daten,
    (2) der JSON-Zweig gab auch ohne Titel und Artist ein info zurueck.
    Absicht: eine Seite mit step_array oder jsonGateData ist nie eine
    Zwischenseite; eine Gate-Seite ohne lesbaren Titel und Artist ist
    unvollstaendig (errored, nicht blocked); ohne step_array bleibt es eine
    Nicht-Download-Seite ohne Fehler."""

    URL = "https://hypeddit.com/benefice/justamoment"
    ZWEITE = "https://hypeddit.com/benefice/sweat-freedl"

    def test_gate_titel_just_a_moment_ist_fund(self):
        seite = _seite("Benefice", "Just a Moment [FREE DOWNLOAD]")
        self.assertIn("<title>Just a Moment", seite)
        hs, url, _ = _find({self.URL: seite}, "Benefice", "Just a Moment",
                           ["Benefice"], spotify_len=168)
        self.assertEqual(url, self.URL)
        self.assertFalse(hs.errored)
        self.assertFalse(hs.blocked)
        hs, url = _resolve(seite, "Benefice", "Just a Moment", ["Benefice"],
                           spotify_len=168, url=self.URL)
        self.assertEqual(url, self.URL)
        self.assertFalse(hs.errored)
        self.assertFalse(hs.blocked)

    def test_fremdes_gate_just_a_moment_sperrt_nicht(self):
        # Kandidat 1 ist ein fremdes Gate namens 'Just a Moment', Kandidat 2
        # das gesuchte: der zweite muss weiter abgerufen werden.
        seiten = {
            "https://hypeddit.com/x/justamoment": _seite("Someone Else", "Just a Moment [FREE DOWNLOAD]", uid="jam001"),
            self.ZWEITE: _seite("Benefice", "Sweat [FREE DOWNLOAD]"),
        }
        hs, url, abrufe = _find(seiten, "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertEqual(url, self.ZWEITE)
        self.assertEqual(len(abrufe), 2)
        self.assertFalse(hs.errored)
        self.assertFalse(hs.blocked)

    def test_nicht_download_seite_just_a_moment_ohne_fehler(self):
        seite = _seite("Benefice", "Just a Moment [FREE DOWNLOAD]", step=False)
        hs, url = _resolve(seite, "Benefice", "Just a Moment", ["Benefice"], url=self.URL)
        self.assertIsNone(url)
        self.assertFalse(hs.errored)
        self.assertFalse(hs.blocked)

    def test_gate_schluessel_umbenannt_ist_unvollstaendig(self):
        seite = _seite("Benefice", "Sweat [FREE DOWNLOAD]") \
            .replace('"artist_name"', '"artistName"').replace('"title"', '"trackTitle"')
        hs, url, _ = _find({self.ZWEITE: seite}, "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNone(url)
        self.assertTrue(hs.errored)
        self.assertFalse(hs.blocked)
        hs, url = _resolve(seite, "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNone(url)
        self.assertTrue(hs.errored)
        self.assertFalse(hs.blocked)

    def test_gegenprobe_schluessel_umbenannt_ohne_step_array(self):
        seite = _seite("Benefice", "Sweat [FREE DOWNLOAD]", step=False) \
            .replace('"artist_name"', '"artistName"').replace('"title"', '"trackTitle"')
        hs, url = _resolve(seite, "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNone(url)
        self.assertFalse(hs.errored)
        self.assertFalse(hs.blocked)

    def test_gegenprobe_nur_artist_lesbar_bleibt_kein_fehler(self):
        # Titel fehlt, Artist da: lesbare Gate-Daten, nur kein passender
        # Track — wie bisher kein Fehler.
        seite = _seite("Benefice", "Sweat [FREE DOWNLOAD]").replace('"title"', '"trackTitle"')
        hs, url = _resolve(seite, "Benefice", "Sweat", ["Benefice"], spotify_len=168)
        self.assertIsNone(url)
        self.assertFalse(hs.errored)


if __name__ == "__main__":
    unittest.main()
