"""Genre-Detector + Artist-Activity: Robustheit (Audit 2026-08-31).

- genre_detector.py:647: Der Spotify-Genre-Fallback uebernahm den ersten
  Suchtreffer ohne jede Verifikation — ein fremder Track lieferte die
  Genres eines fremden Artists.
- genre_detector.py:236: Eine zwischen Scan und detect() verschwundene
  Datei (FileNotFoundError) brach den gesamten Verzeichnis-Scan ab und
  verwarf alle bisherigen Ergebnisse.
- artist_activity.py:216: _save() schrieb per open("w") direkt —
  ein Fehler zwischen Truncate und Dump zerstoerte die komplette
  Aktivitaetshistorie.
"""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

import os
os.environ.setdefault("MUSICAUTOMATE_ACTIVITY_DIR", "off")

from musicautomate.core import artist_activity as aa_mod
from musicautomate.core import genre_detector as gd_mod
from musicautomate.core.artist_activity import ArtistActivityTracker
from musicautomate.core.genre_detector import GenreDetector


def _detector(fake_sp):
    gd = GenreDetector.__new__(GenreDetector)
    gd._spotify_client = fake_sp
    gd._log = lambda *a, **k: None
    return gd


def _sp_result(name, artists):
    return {"tracks": {"items": [{
        "name": name, "id": "t",
        "artists": [{"name": a, "id": f"id-{a}"} for a in artists],
    }]}}


class TestSpotifyGenreFallbackVerifiziert(unittest.TestCase):
    def test_fremder_treffer_liefert_keine_genres(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Voellig Anderer Song", ["Fremder Typ"])
        sp.artist.return_value = {"genres": ["hardstyle"]}
        genres = _detector(sp)._search_spotify_genres("MBK", "Paranoia")
        self.assertEqual(genres, [])

    def test_fremder_artist_bei_gleichem_titel_liefert_keine_genres(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Paranoia", ["Mbk Heem"])
        sp.artist.return_value = {"genres": ["rap"]}
        genres = _detector(sp)._search_spotify_genres("MBK", "Paranoia")
        self.assertEqual(genres, [])

    def test_passender_treffer_liefert_genres(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Paranoia - Extended Mix", ["MBK", "WetNLoud"])
        sp.artist.return_value = {"genres": ["hardstyle"]}
        genres = _detector(sp)._search_spotify_genres("MBK", "Paranoia")
        self.assertEqual(genres, ["hardstyle"])


def _genres_by_id(mapping):
    """sp.artist-Ersatz: Genres je Artist-ID ('id-<Name>')."""
    return lambda artist_id: {"genres": list(mapping.get(artist_id, []))}


class TestSpotifyGenreFallbackMehrereArtists(unittest.TestCase):
    """Der Artist-Tag ist ein Credit aus dem Dateinamen ('A, B'), Spotify
    liefert die Artists einzeln. Der Vergleich 'ganzer Credit gegen jeden
    Einzel-Artist' konnte bei Collabs nie passen -> jeder Mehr-Artist-Track
    ohne Last.fm-Tags blieb 'Unknown' ('Benefice, Enfor - Halloween',
    19.11.2026)."""

    def test_collab_credit_wird_einzeln_geprueft(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Halloween", ["Benefice", "Enfor"])
        sp.artist.side_effect = _genres_by_id({
            "id-Benefice": ["hard techno", "techno"],
            "id-Enfor": ["hardcore techno"],
        })
        genres = _detector(sp)._search_spotify_genres("Benefice, Enfor", "Halloween")
        self.assertEqual(genres, ["hard techno", "techno"])

    def test_genres_kommen_vom_passenden_artist_nicht_vom_ersten(self):
        # Treffer verifiziert ueber 'Enfor' -> dessen Genres, nicht die des
        # zufaellig zuerst gelisteten Co-Artists.
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Halloween", ["Benefice", "Enfor"])
        sp.artist.side_effect = _genres_by_id({
            "id-Benefice": ["minimal techno"],
            "id-Enfor": ["hardcore techno"],
        })
        genres = _detector(sp)._search_spotify_genres("Enfor", "Halloween")
        self.assertEqual(genres, ["hardcore techno"])
        sp.artist.assert_called_once_with("id-Enfor")

    def test_fremder_co_artist_liefert_nie_genres(self):
        # Anderer Track gleichen Titels, nur EIN Tag-Artist ist dabei: es
        # zaehlen ausschliesslich dessen Genres, nie die des Fremden.
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Halloween", ["Fremder Typ", "Enfor"])
        sp.artist.side_effect = _genres_by_id({
            "id-Fremder Typ": ["schlager"],
            "id-Enfor": ["hardcore techno"],
        })
        genres = _detector(sp)._search_spotify_genres("Benefice, Enfor", "Halloween")
        self.assertEqual(genres, ["hardcore techno"])
        sp.artist.assert_called_once_with("id-Enfor")

    def test_kein_tag_artist_im_treffer_liefert_nichts(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Halloween", ["Helloween"])
        sp.artist.side_effect = _genres_by_id({"id-Helloween": ["power metal"]})
        genres = _detector(sp)._search_spotify_genres("Benefice, Enfor", "Halloween")
        self.assertEqual(genres, [])
        sp.artist.assert_not_called()

    def test_erster_artist_ohne_genres_dann_der_naechste(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Halloween", ["Benefice", "Enfor"])
        sp.artist.side_effect = _genres_by_id({
            "id-Benefice": [],
            "id-Enfor": ["hardcore techno"],
        })
        genres = _detector(sp)._search_spotify_genres("Benefice, Enfor", "Halloween")
        self.assertEqual(genres, ["hardcore techno"])

    def test_regel_treffer_schlaegt_fremdes_genre(self):
        # Der erste Artist, dessen Genres auf eine Genre-Regel passen,
        # gewinnt; sonst der erste mit Genres.
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Halloween", ["Benefice", "Enfor"])
        sp.artist.side_effect = _genres_by_id({
            "id-Benefice": ["german hip hop"],
            "id-Enfor": ["hard techno"],
        })
        det = _detector(sp)
        self.assertEqual(
            det._search_spotify_genres("Benefice, Enfor", "Halloween"), ["hard techno"],
        )
        sp.artist.side_effect = _genres_by_id({
            "id-Benefice": ["german hip hop"],
            "id-Enfor": ["schlager"],
        })
        self.assertEqual(
            det._search_spotify_genres("Benefice, Enfor", "Halloween"), ["german hip hop"],
        )

    def test_alle_credit_schreibweisen_werden_getrennt(self):
        # Dateinamen schreiben Collabs nicht nur mit Komma — dieselben
        # Verbinder wie library_index.split_artist_names (ein Splitter im
        # ganzen Projekt), sonst bleibt 'A x B' wieder 'Unknown'.
        for credit in (
            "Benefice x Enfor", "Benefice X Enfor", "Benefice vs Enfor",
            "Benefice vs. Enfor", "Benefice; Enfor", "Benefice & Enfor",
            "Benefice feat. Enfor", "Benefice Feat. Enfor", "Benefice FT Enfor",
            "Benefice featuring Enfor",
        ):
            with self.subTest(credit=credit):
                sp = mock.Mock()
                sp.search.return_value = _sp_result("Halloween", ["Benefice", "Enfor"])
                sp.artist.side_effect = _genres_by_id({"id-Benefice": ["hard techno"]})
                genres = _detector(sp)._search_spotify_genres(credit, "Halloween")
                self.assertEqual(genres, ["hard techno"])

    def test_name_mit_verbinder_bleibt_ein_artist(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Sun & Moon", ["Above & Beyond"])
        sp.artist.side_effect = _genres_by_id({"id-Above & Beyond": ["trance"]})
        genres = _detector(sp)._search_spotify_genres("Above & Beyond", "Sun & Moon")
        self.assertEqual(genres, ["trance"])

    def test_ohne_artist_tag_zaehlt_der_erste_artist_des_treffers(self):
        sp = mock.Mock()
        sp.search.return_value = _sp_result("Halloween", ["Benefice", "Enfor"])
        sp.artist.side_effect = _genres_by_id({
            "id-Benefice": ["hard techno"],
            "id-Enfor": ["hardcore techno"],
        })
        genres = _detector(sp)._search_spotify_genres(None, "Halloween")
        self.assertEqual(genres, ["hard techno"])
        sp.artist.assert_called_once_with("id-Benefice")


def _search_by_query(hits):
    """sp.search-Ersatz: Treffer je exakter Query, sonst leer. Merkt sich
    die gestellten Queries in .asked."""
    asked = []

    def search(q, type="track", limit=1):
        asked.append(q)
        return hits.get(q, {"tracks": {"items": []}})

    search.asked = asked
    return search


class TestSpotifyGenreFallbackSuchvarianten(unittest.TestCase):
    """Spotifys Feldsuche findet nur, was woertlich im Katalog steht: mit der
    Mix-Angabe aus dem Dateinamen ('track:Wangan Spec (Extended Mix)') oder
    einem Credit wie 'artist:Benefice x Enfor' kommen 0 Treffer zurueck,
    obwohl der Track da ist (live geprueft 19.11.2026). Darum wie im
    Last.fm-Pfad: Titel auch ohne Mix-Angabe, Credit auch als Einzel-Artist."""

    def test_mix_angabe_im_titel_zweite_suche_ohne_mix(self):
        sp = mock.Mock()
        sp.search = _search_by_query({
            "artist:Zerosum, CHYL track:Wangan Spec":
                _sp_result("Wangan Spec", ["CHYL", "ZEROSUM"]),
        })
        sp.artist.side_effect = _genres_by_id({"id-ZEROSUM": ["hard techno"]})
        genres = _detector(sp)._search_spotify_genres(
            "Zerosum, CHYL", "Wangan Spec (Extended Mix)")
        self.assertEqual(genres, ["hard techno"])
        self.assertEqual(sp.search.asked, [
            "artist:Zerosum, CHYL track:Wangan Spec (Extended Mix)",
            "artist:Zerosum, CHYL track:Wangan Spec",
        ])

    def test_credit_den_spotify_nicht_kennt_sucht_mit_einzel_artist(self):
        sp = mock.Mock()
        sp.search = _search_by_query({
            "artist:Benefice track:Halloween":
                _sp_result("Halloween", ["Benefice", "Enfor"]),
        })
        sp.artist.side_effect = _genres_by_id({"id-Benefice": ["hard techno"]})
        genres = _detector(sp)._search_spotify_genres("Benefice x Enfor", "Halloween")
        self.assertEqual(genres, ["hard techno"])
        self.assertEqual(sp.search.asked, [
            "artist:Benefice x Enfor track:Halloween",
            "artist:Benefice track:Halloween",
        ])

    def test_treffer_der_ersten_suche_braucht_keine_zweite(self):
        sp = mock.Mock()
        sp.search = _search_by_query({
            "artist:MBK track:Paranoia (Extended Mix)":
                _sp_result("Paranoia - Extended Mix", ["MBK"]),
        })
        sp.artist.side_effect = _genres_by_id({"id-MBK": ["hardstyle"]})
        genres = _detector(sp)._search_spotify_genres("MBK", "Paranoia (Extended Mix)")
        self.assertEqual(genres, ["hardstyle"])
        self.assertEqual(len(sp.search.asked), 1)

    def test_fremder_treffer_dann_naechste_variante(self):
        sp = mock.Mock()
        sp.search = _search_by_query({
            "artist:Benefice, Enfor track:Halloween (Extended Mix)":
                _sp_result("Extended Mix Vol. 3", ["Fremder Typ"]),
            "artist:Benefice, Enfor track:Halloween":
                _sp_result("Halloween", ["Benefice", "Enfor"]),
        })
        sp.artist.side_effect = _genres_by_id({
            "id-Fremder Typ": ["schlager"],
            "id-Benefice": ["hard techno"],
        })
        genres = _detector(sp)._search_spotify_genres(
            "Benefice, Enfor", "Halloween (Extended Mix)")
        self.assertEqual(genres, ["hard techno"])
        self.assertNotIn(mock.call("id-Fremder Typ"), sp.artist.call_args_list)

    def test_verifizierter_treffer_ohne_genres_beendet_die_suche(self):
        # Derselbe Track kaeme bei jeder weiteren Variante wieder — keine
        # nutzlosen Zusatz-Anfragen.
        sp = mock.Mock()
        sp.search = _search_by_query({
            "artist:Benefice, Enfor track:Halloween":
                _sp_result("Halloween", ["Benefice", "Enfor"]),
            "artist:Benefice track:Halloween":
                _sp_result("Halloween", ["Benefice", "Enfor"]),
        })
        sp.artist.side_effect = _genres_by_id({})
        genres = _detector(sp)._search_spotify_genres("Benefice, Enfor", "Halloween")
        self.assertEqual(genres, [])
        self.assertEqual(sp.search.asked, ["artist:Benefice, Enfor track:Halloween"])
        self.assertEqual(sp.artist.call_count, 2)

    def test_nichts_gefunden_fragt_jede_variante_genau_einmal(self):
        sp = mock.Mock()
        sp.search = _search_by_query({})
        genres = _detector(sp)._search_spotify_genres(
            "Zerosum, CHYL", "Wangan Spec (Extended Mix)")
        self.assertEqual(genres, [])
        self.assertEqual(sp.search.asked, [
            "artist:Zerosum, CHYL track:Wangan Spec (Extended Mix)",
            "artist:Zerosum, CHYL track:Wangan Spec",
            "artist:Zerosum track:Wangan Spec (Extended Mix)",
            "artist:Zerosum track:Wangan Spec",
            "artist:CHYL track:Wangan Spec (Extended Mix)",
            "artist:CHYL track:Wangan Spec",
        ])
        sp.artist.assert_not_called()

    def test_ohne_artist_tag_nur_die_titel_varianten(self):
        sp = mock.Mock()
        sp.search = _search_by_query({})
        _detector(sp)._search_spotify_genres(None, "Halloween (Original Mix)")
        self.assertEqual(sp.search.asked, [
            "track:Halloween (Original Mix)", "track:Halloween",
        ])


class TestDetectDirectoryRobust(unittest.TestCase):
    def test_verschwundene_datei_bricht_scan_nicht_ab(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for n in ("a.mp3", "b.mp3"):
            open(pathlib.Path(tmp.name) / n, "w").close()

        gd = GenreDetector.__new__(GenreDetector)
        gd._log = lambda *a, **k: None
        gd.request_delay = 0

        def fake_detect(f):
            if f.name == "a.mp3":
                raise FileNotFoundError(f)
            r = mock.Mock()
            r.filepath = str(f)
            return r

        gd.detect = fake_detect
        gd._read_artist_title_tags = lambda p: ("A", "T")
        results = gd.detect_directory(tmp.name, recursive=False)
        self.assertEqual(len(results), 1)


class TestArtistActivityAtomicSave(unittest.TestCase):
    def test_fehler_beim_dump_zerstoert_datei_nicht(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "artist_activity.json"
        path.write_text('{"alt": "bestand"}', encoding="utf-8")

        # object.__new__: KEIN Singleton-_init (der wuerde den echten
        # Tracker anlegen).
        tracker = object.__new__(ArtistActivityTracker)
        tracker._path = path
        tracker._data = {"neu": "x"}
        with mock.patch.object(aa_mod.json, "dump", side_effect=OSError("boom")):
            tracker._save()  # darf nicht werfen (bestehendes Verhalten)
        self.assertEqual(
            json.loads(path.read_text(encoding="utf-8")), {"alt": "bestand"},
        )

    def test_save_schreibt_neuen_stand(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = pathlib.Path(tmp.name) / "artist_activity.json"
        tracker = object.__new__(ArtistActivityTracker)
        tracker._path = path
        tracker._data = {"neu": "x"}
        tracker._save()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"neu": "x"})


if __name__ == "__main__":
    unittest.main()
