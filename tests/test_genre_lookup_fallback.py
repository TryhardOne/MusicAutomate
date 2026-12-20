"""Genre-Suche: Quellen, sichtbare Fehler, Hard-Dance-Regeln
(19.11.2026, Folge von 'Benefice, Enfor - Halloween: Unknown [none]';
umgebaut 15.12.2026: Last.fm ist raus, Beatport/Spotify/Library stimmen ab).

- Fehler der Quellen (Netz, HTTP, Rate-Limit, Login) wurden verschluckt und
  sahen im Log exakt aus wie 'kein Genre gefunden'.
- 'hard dance' fiel unter die allgemeine 'dance'-Regel; fuer Hardstyle gab es
  keine Regel.
- Spotify-Tags ohne passende Regel stehen im Log.

Lauf: python -X utf8 -m pytest tests/test_genre_lookup_fallback.py -q -p no:cacheprovider
"""

import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import requests

from musicautomate.core.genre_detector import GenreDetector
from musicautomate.core.genre_rules import ordered_genres

SECRET = "0123456789abcdef0123456789abcdef"


class _Beatport:
    """find_genre-Attrappe: Antworten der Reihe nach; 'ERR' = Auth-/Netzfehler."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0
        self.errored = False
        self._auth = types.SimpleNamespace(_login_failed=False)

    def find_genre(self, artist, title):
        value = self.answers[min(self.calls, len(self.answers) - 1)] if self.answers else None
        self.calls += 1
        self.errored = value == "ERR"
        return None if value == "ERR" else value


def _detector(logs=None, beatport=None) -> GenreDetector:
    d = GenreDetector.bare(log=logs.append if logs is not None else None)
    d.spotify_client_id = SECRET
    d.spotify_client_secret = SECRET
    d.spotify_fallback = True
    if beatport is not None:
        d.beatport_login = True
        d._bp = beatport
    return d


def _mp3(testcase: unittest.TestCase, name: str) -> Path:
    """Leere .mp3 in einem eigenen Temp-Ordner — mutagen fuegt den ID3-Header
    beim Save selbst ein."""
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    p = Path(tmp.name) / name
    p.write_bytes(b"")
    return p


# ---------------------------------------------------------------------------
# Hard Dance / Hardstyle
# ---------------------------------------------------------------------------

class TestHardDanceUndHardstyleRegeln(unittest.TestCase):
    def setUp(self):
        self.d = _detector()

    def test_hard_dance_ist_ein_eigenes_genre(self):
        for tag in ("hard dance", "Hard Dance", "hard-dance", "harddance"):
            with self.subTest(tag=tag):
                self.assertEqual(ordered_genres([tag]), ("Hard Dance",))

    def test_hardstyle_ist_ein_eigenes_genre(self):
        for tag in ("hardstyle", "euphoric hardstyle", "raw hardstyle", "rawstyle", "hard style"):
            with self.subTest(tag=tag):
                self.assertEqual(ordered_genres([tag]), ("Hardstyle",))

    def test_spezielles_genre_schlaegt_allgemeines_dance(self):
        # Wie 'Hard Techno' das allgemeine 'Techno Peak' verdraengt.
        self.assertEqual(ordered_genres(["hard dance", "dance", "electronic"]), ("Hard Dance",))
        self.assertEqual(ordered_genres(["dance", "hardstyle"]), ("Hardstyle",))

    def test_hardstyle_und_hard_dance_zusammen_bleiben_zwei_genres(self):
        # Beides sind eigene Genres der Library -> CONFLICT, der Nutzer
        # entscheidet; nichts wird automatisch bestaetigt.
        self.assertEqual(
            ordered_genres(["euphoric hardstyle", "hard dance", "hardstyle"]),
            ("Hardstyle", "Hard Dance"),
        )

    def test_dance_ohne_hard_bleibt_dance(self):
        self.assertEqual(ordered_genres(["dance pop"]), ("Dance",))
        self.assertEqual(ordered_genres(["dance"]), ("Dance",))

    def test_hard_dance_wird_nicht_als_dance_bestaetigt(self):
        path = _mp3(self, "Amazingblaze - Kick Back.mp3")
        d = _detector(beatport=_Beatport("Hard Dance"))
        d._search_spotify_genres = mock.Mock(return_value=["hard dance"])
        r = d.detect(path)
        self.assertEqual((r.genre, r.source, r.confirmed), ("Hard Dance", "beatport+spotify", True))
        self.assertEqual(
            GenreDetector._read_genre_and_marker(r.filepath), ("Hard Dance", "beatport+spotify"),
        )


# ---------------------------------------------------------------------------
# Spotify als Stimme
# ---------------------------------------------------------------------------

class TestSpotifyStimme(unittest.TestCase):
    def setUp(self):
        self.path = _mp3(self, "Benefice, Enfor - Halloween.mp3")
        self.logs: list[str] = []
        self.d = _detector(self.logs, beatport=_Beatport(None))

    def test_spotify_allein_bestaetigt_nie(self):
        self.d._search_spotify_genres = mock.Mock(return_value=["hard techno"])
        r = self.d.detect(self.path)
        self.assertEqual((r.genre, r.source, r.confirmed), ("CONFLICT", "suggest", False))
        self.assertEqual(r.suggestions, ("Hard Techno",))

    def test_reihenfolge_der_spotify_genres_bleibt(self):
        self.d._search_spotify_genres = mock.Mock(return_value=["trance", "hard techno"])
        r = self.d.detect(self.path)
        self.assertEqual(r.suggestions, ("Trance", "Hard Techno"))

    def test_abgeschalteter_schalter_fragt_spotify_nie(self):
        self.d.spotify_fallback = False
        self.d._search_spotify_genres = mock.Mock(return_value=["hard techno"])
        r = self.d.detect(self.path)
        self.assertEqual((r.genre, r.source), ("UNUSUAL", "none"))
        self.d._search_spotify_genres.assert_not_called()

    def test_unverwertbare_tags_stehen_im_log(self):
        self.d._search_spotify_genres = mock.Mock(return_value=["german hip hop"])
        r = self.d.detect(self.path)
        self.assertEqual(r.genre, "UNUSUAL")
        self.assertIn("Spotify: nur Tags ohne passende Genre-Regel (german hip hop)", "\n".join(self.logs))

    def test_verwertbare_tags_erzeugen_keine_solche_logzeile(self):
        self.d._search_spotify_genres = mock.Mock(return_value=["hard techno"])
        self.d.detect(self.path)
        self.assertNotIn("ohne passende Genre-Regel", "\n".join(self.logs))


# ---------------------------------------------------------------------------
# Fehler der Quellen sind nicht mehr stumm
# ---------------------------------------------------------------------------

class _NetzTestCase(unittest.TestCase):
    def setUp(self):
        self.logs: list[str] = []
        self.d = _detector(self.logs)
        # Steuerbare Uhr des Detectors: die Abschaltregel haengt an der DAUER
        # der Fehlerserie, nicht nur an ihrer Laenge.
        self.now = 0.0
        self.d._now = lambda: self.now

    def _fehlerzeilen(self):
        return [line for line in self.logs if "fehlgeschlagen" in line]

    def _abschaltzeilen(self):
        return [line for line in self.logs if "deaktiviert" in line]


class TestBeatportFehlerSindNichtStumm(_NetzTestCase):
    def setUp(self):
        super().setUp()
        self.d.spotify_fallback = False
        self.path = _mp3(self, "Enfor - Halloween.mp3")

    def _beatport(self, *answers):
        self.d.beatport_login = True
        self.d._bp = _Beatport(*answers)
        return self.d._bp

    def test_fehler_steht_einmal_im_log(self):
        self._beatport("ERR")
        self.d.detect(self.path)
        self.d.detect(_mp3(self, "Benefice - Anderes Lied.mp3"))
        self.assertEqual(len(self._fehlerzeilen()), 1)
        self.assertIn("Beatport-Abfrage fehlgeschlagen", self._fehlerzeilen()[0])

    def test_ausnahme_loggt_nie_den_rohtext(self):
        self.d.beatport_login = True
        self.d._bp = mock.Mock()
        self.d._bp.find_genre.side_effect = requests.ConnectionError(f"https://x/?token={SECRET}")
        r = self.d.detect(self.path)
        self.assertEqual(r.failed_sources, ("Beatport",))
        self.assertNotIn(SECRET, "\n".join(self.logs))
        self.assertIn("keine Verbindung", "\n".join(self.logs))

    def test_anhaltender_ausfall_schaltet_beatport_ab(self):
        bp = self._beatport("ERR")
        for i, moment in enumerate((0, 10, 20, 30, 40)):
            self.now = moment
            self.d.detect(_mp3(self, f"Enfor - Lied {i}.mp3"))
        self.assertEqual(bp.calls, 3)
        self.assertEqual(len(self._abschaltzeilen()), 1)
        self.assertIn("Beatport-Genre-Suche deaktiviert", self._abschaltzeilen()[0])

    def test_kurzer_aussetzer_schaltet_nicht_ab(self):
        bp = self._beatport("ERR")
        for i, moment in enumerate((0, 1, 2, 3, 4)):
            self.now = moment
            self.d.detect(_mp3(self, f"Enfor - Lied {i}.mp3"))
        self.assertEqual(bp.calls, 5)
        self.assertEqual(self._abschaltzeilen(), [])


class TestSpotifyFehlerSindNichtStumm(_NetzTestCase):
    def setUp(self):
        super().setUp()
        self.sp = mock.Mock()
        self.d._spotify_client = self.sp

    def test_kein_treffer_ist_kein_fehler(self):
        self.sp.search.return_value = {"tracks": {"items": []}}
        self.assertEqual(self.d._search_spotify_genres("Enfor", "Halloween"), [])
        self.assertEqual(self.logs, [])

    def test_fehler_bei_der_suche_steht_im_log(self):
        self.sp.search.side_effect = requests.ReadTimeout("read timed out")
        self.assertEqual(self.d._search_spotify_genres("Enfor", "Halloween"), [])
        self.assertEqual(len(self.logs), 1)
        self.assertIn("Spotify-Abfrage fehlgeschlagen", self.logs[0])

    def test_fehler_bei_den_artist_genres_steht_im_log(self):
        self.sp.search.return_value = {"tracks": {"items": [{
            "name": "Halloween", "id": "t", "artists": [{"name": "Enfor", "id": "id-Enfor"}],
        }]}}
        self.sp.artist.side_effect = requests.ConnectionError("weg")
        self.assertEqual(self.d._search_spotify_genres("Enfor", "Halloween"), [])
        self.assertEqual(len(self._fehlerzeilen()), 1)
        self.assertIn("Spotify-Abfrage fehlgeschlagen", self._fehlerzeilen()[0])

    def test_anhaltender_ausfall_schaltet_spotify_ab(self):
        self.sp.search.side_effect = requests.ConnectionError("weg")
        for moment in (0, 10, 20, 30, 40):
            self.now = moment
            self.d._search_spotify_genres("Enfor", "Halloween")
        self.assertEqual(self.sp.search.call_count, 3)
        self.assertEqual(len(self._abschaltzeilen()), 1)
        self.assertIn("Spotify-Genre-Suche deaktiviert", self._abschaltzeilen()[0])

    def test_kurzer_aussetzer_schaltet_spotify_nicht_ab(self):
        self.sp.search.side_effect = requests.ConnectionError("weg")
        for moment in (0, 1, 2, 3, 4):
            self.now = moment
            self.d._search_spotify_genres("Enfor", "Halloween")
        self.assertEqual(self.sp.search.call_count, 5)
        self.assertEqual(self._abschaltzeilen(), [])

    def test_erfolg_setzt_die_fehlerserie_zurueck(self):
        leer = {"tracks": {"items": []}}
        self.sp.search.side_effect = [
            requests.Timeout("t"), requests.Timeout("t"), leer,
            requests.Timeout("t"), requests.Timeout("t"), requests.Timeout("t"), leer,
        ]
        for moment in (0, 15, 16, 17, 18, 36, 37):
            self.now = moment
            self.d._search_spotify_genres("Enfor", "Halloween")
        self.assertEqual(self.sp.search.call_count, 7)
        self.assertEqual(self._abschaltzeilen(), [])


# ---------------------------------------------------------------------------
# Das Ergebnis sagt, wenn die Abfrage unvollstaendig war
# ---------------------------------------------------------------------------

class TestErgebnisZeigtUnvollstaendigeAbfrage(_NetzTestCase):
    """'UNUSUAL' darf nur 'keine Quelle kennt ein Genre' heissen — war eine
    Quelle gestoert oder abgeschaltet, steht das an der Ergebniszeile, und
    sie fehlt im 'asked' des Vorschlags (der naechste Lauf fragt erneut)."""

    def setUp(self):
        super().setUp()
        self.path = _mp3(self, "Enfor - Halloween.mp3")
        self.sp = mock.Mock()
        self.sp.search.return_value = {"tracks": {"items": []}}
        self.d._spotify_client = self.sp
        self.d.beatport_login = True
        self.bp = self.d._bp = _Beatport(None)

    def _spotify_trifft(self, genres):
        self.sp.search.return_value = {"tracks": {"items": [{
            "name": "Halloween", "id": "t", "artists": [{"name": "Enfor", "id": "id-Enfor"}],
        }]}}
        self.sp.artist.return_value = {"genres": genres}

    def test_ohne_fehler_keine_markierung(self):
        r = self.d.detect(self.path)
        self.assertEqual((r.genre, r.source), ("UNUSUAL", "none"))
        self.assertEqual(r.failed_sources, ())
        self.assertNotIn("unvollständig", str(r))

    def test_beatport_fehler_markiert_das_ergebnis(self):
        self.bp.answers = ["ERR"]
        r = self.d.detect(self.path)
        self.assertEqual(r.failed_sources, ("Beatport",))
        self.assertIn("Abfrage unvollständig: Beatport", str(r))

    def test_beide_quellen_gestoert(self):
        self.bp.answers = ["ERR"]
        self.sp.search.side_effect = requests.ConnectionError("weg")
        r = self.d.detect(self.path)
        self.assertEqual((r.genre, r.source), ("Unknown", "none"))
        self.assertEqual(r.failed_sources, ("Beatport", "Spotify"))
        self.assertIn("Abfrage unvollständig: Beatport, Spotify", str(r))

    def test_spotify_vorschlag_trotz_beatport_fehler_bleibt_markiert(self):
        self.bp.answers = ["ERR"]
        self._spotify_trifft(["hard techno"])
        r = self.d.detect(self.path)
        self.assertEqual((r.genre, r.suggestions), ("CONFLICT", ("Hard Techno",)))
        self.assertEqual(r.failed_sources, ("Beatport",))

    def test_abgeschaltetes_spotify_markiert_wenn_es_gebraucht_wurde(self):
        self.d._disable_spotify("Zugangsdaten ungültig")
        r = self.d.detect(self.path)
        self.assertEqual((r.genre, r.source), ("UNUSUAL", "none"))
        self.assertEqual(r.failed_sources, ("Spotify",))

    def test_markierung_gilt_nur_fuer_die_betroffene_datei(self):
        self.bp.answers = ["ERR", None]
        first = self.d.detect(self.path)
        second = self.d.detect(_mp3(self, "Benefice - Anderes Lied.mp3"))
        self.assertEqual(first.failed_sources, ("Beatport",))
        self.assertEqual(second.failed_sources, ())

    def test_to_dict_traegt_die_markierung(self):
        self.bp.answers = ["ERR"]
        r = self.d.detect(self.path)
        self.assertEqual(list(r.to_dict()["failed_sources"]), ["Beatport"])


if __name__ == "__main__":
    unittest.main()
