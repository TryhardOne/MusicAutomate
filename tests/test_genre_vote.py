"""Regeln (core/genre_rules) und Abstimmung (core/genre_vote) des Genre-Moduls.

Gesetzt wird ein Genre nur, wenn Beatport und eine zweite Quelle (Spotify
oder die eigene Library) dasselbe sagen und die Library nicht widerspricht
(Messung an einer Stichprobe: etwa ein Viertel der Tracks, davon die
allermeisten richtig)."""

import re
import subprocess
import sys
import unittest

from musicautomate.core import genre_rules as R
from musicautomate.core import genre_vote as V
from musicautomate.core.genre_vote import Evidence


class GenreRulesTests(unittest.TestCase):
    def test_regeln_sind_kompilierte_muster(self):
        self.assertTrue(R.RULES)
        for pattern, name in R.RULES:
            self.assertIsInstance(pattern, re.Pattern)
            self.assertIsInstance(name, str)

    def test_beatport_werte(self):
        cases = {
            "Techno (Raw / Deep / Hypnotic)": "Techno RAW",
            "Techno (Peak Time / Driving)": "Techno Peak",
            "Peak Time": "Techno Peak",
            "Hard Techno": "Hard Techno",
            "Trance (Main Floor)": "Trance",
            "Hard Trance": "Trance",
            "Psy-Trance": "Psy-Trance",
            "Melodic House & Techno": "Melodic Techno",
            "Mainstage": "Mainstage",
            "Big Room": "Big Room",
            "Bass House": "Bass House",
            "Tech House": "Tech House",
            "House": "House",
            "Minimal / Deep Tech": "Minimal Techno",
            "UK / Happy Hardcore": "Happy Hardcore",
            "Hardstyle": "Hardstyle",
            "Dance / Pop": "Dance",
            # Untergenres mit eigenem Ordner in der Library, nicht 'House'.
            "Deep House": "Deep House", "Progressive House": "Progressive House",
            "Future House": "Future House", "Electro House": "Electro House",
            "Jackin House": "Jackin House", "Funky House": "Funky House", "Hard House": "Hard House",
            "Afro House": "House", "Organic House / Downtempo": "House",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(R.rule_genre(raw), want)

    def test_spotify_werte(self):
        cases = {
            "gabber": "Hardcore", "frenchcore": "Hardcore", "uptempo hardcore": "Hardcore",
            "j-core": "Hardcore", "terrorcore": "Hardcore", "happy hardcore": "Happy Hardcore",
            "schranz": "Hard Techno", "industrial techno": "Hard Techno",
            "hardtekk": "Hardtekk", "tekk": "Hardtekk",
            "rawstyle": "Hardstyle", "euphoric hardstyle": "Hardstyle",
            "hard dance": "Hard Dance", "harddance": "Hard Dance",
            "psytrance": "Psy-Trance", "melodic techno": "Melodic Techno",
            "techno": "Techno Peak", "german techno": "Techno Peak",
            "hypnotic techno": "Techno RAW", "bounce": "Bounce",
            "dance pop": "Dance", "dance": "Dance",
            "minimal techno": "Minimal Techno", "hypertechno": "Hypertechno", "acid techno": "Techno Peak",
            "deep house": "Deep House", "slap house": "Slap House", "melodic house": "Melodic House",
            "acid house": "Acid House", "hard trance": "Trance",
        }
        for raw, want in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(R.rule_genre(raw), want)

    def test_kein_genre(self):
        for raw in ("", "electronic", "indie tech", "edm", "dancehall", "drawn", "pop",
                    "melodic rap", "melodic dubstep", "new orleans bounce", "minimal wave"):
            with self.subTest(raw=raw):
                self.assertIsNone(R.rule_genre(raw))
        self.assertIsNone(R.rule_genre(None))

    def test_ordered_genres_reihenfolge_doppelte_oberbegriffe(self):
        self.assertEqual(R.ordered_genres(["hardcore", "gabber", "hard techno"]), ("Hardcore", "Hard Techno"))
        self.assertEqual(R.ordered_genres(["techno", "hard techno"]), ("Hard Techno",))
        self.assertEqual(R.ordered_genres(["dance", "hardstyle", "hard dance"]), ("Hardstyle", "Hard Dance"))
        self.assertEqual(R.ordered_genres(["deep house", "house"]), ("Deep House",))
        self.assertEqual(R.ordered_genres(["electronic", "edm"]), ())
        self.assertEqual(R.ordered_genres([]), ())

    def test_genre_key(self):
        self.assertEqual(R.genre_key("Techno RAW"), R.genre_key("techno raw"))
        self.assertEqual(R.genre_key("Psy-Trance"), R.genre_key("Psy Trance"))
        self.assertEqual(R.genre_key("Hard_Techno"), "hardtechno")
        self.assertNotEqual(R.genre_key("Hardcore"), R.genre_key("Happy Hardcore"))

    def test_detektor_nutzt_dieselben_regeln(self):
        from musicautomate.core.genre_detector import GenreDetector
        self.assertEqual([n for _p, n in GenreDetector._GENRE_RULES], [n for _p, n in R.RULES])
        self.assertEqual(GenreDetector._GENRE_SUBSUMES, dict(R.SUBSUMES))
        # Ohne Wirkung gebliebene Tabellen sind weg (Umbenennen: rule_genre).
        self.assertFalse(hasattr(R, "RENAMES"))
        self.assertFalse(hasattr(GenreDetector, "_GENRE_RENAMES"))
        self.assertFalse(hasattr(GenreDetector, "_normalize_genres"))
        self.assertEqual(R.rule_genre("Techno (Peak Time / Driving)"), "Techno Peak")

    def test_nur_standardbibliothek(self):
        code = ("import sys; import musicautomate.core.genre_rules, musicautomate.core.genre_vote;"
                "bad=[m for m in ('PySide6','requests','mutagen','numpy','torch') if m in sys.modules];"
                "print(','.join(bad))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "")


class BeatportGenreTests(unittest.TestCase):
    def test_sammelwert(self):
        self.assertTrue(V.is_bucket("Hard Dance / Hardcore / Neo Rave"))
        self.assertTrue(V.is_bucket("hard dance / hardcore"))
        self.assertFalse(V.is_bucket("Hardcore"))
        self.assertFalse(V.is_bucket(None))
        self.assertEqual(V.beatport_genre("Hard Dance / Hardcore / Neo Rave"), "Hardcore")

    def test_einzelwerte(self):
        self.assertEqual(V.beatport_genre("Techno (Raw / Deep / Hypnotic)"), "Techno RAW")
        self.assertEqual(V.beatport_genre("Hard Techno"), "Hard Techno")
        self.assertIsNone(V.beatport_genre("Indie Tech"))
        self.assertIsNone(V.beatport_genre(""))
        self.assertIsNone(V.beatport_genre(None))

    def test_sammelwert_genres(self):
        self.assertEqual(V.BEATPORT_BUCKET_GENRES, ("Hardcore", "Hard Dance", "Happy Hardcore", "Hard Techno"))


class LibraryChoiceTests(unittest.TestCase):
    def test_mehrheit_ab_67_prozent(self):
        self.assertEqual(V.library_choice({"Hardcore": 0.7, "Hard Dance": 0.3}), "Hardcore")
        self.assertEqual(V.library_choice({"Hardcore": 1.0}), "Hardcore")
        self.assertIsNone(V.library_choice({"Hardcore": 2 / 3, "Hard Dance": 1 / 3}))
        self.assertIsNone(V.library_choice({}))
        self.assertEqual(V.LIBRARY_MIN_SHARE, 0.67)


class AgreedTests(unittest.TestCase):
    def test_beatport_und_library(self):
        e = Evidence(beatport="Hard Techno", library={"Hard Techno": 1.0})
        self.assertEqual(V.agreed(e), ("Hard Techno", "beatport+library"))

    def test_beatport_und_spotify(self):
        e = Evidence(beatport="Hard Techno", spotify=("Hard Techno", "Techno Peak"))
        self.assertEqual(V.agreed(e), ("Hard Techno", "beatport+spotify"))

    def test_alle_drei(self):
        e = Evidence(beatport="Hard Techno", spotify=("Hard Techno",), library={"Hard Techno": 0.8, "Hardcore": 0.2})
        self.assertEqual(V.agreed(e), ("Hard Techno", "beatport+library+spotify"))

    def test_nur_erstes_spotify_genre_zaehlt(self):
        e = Evidence(beatport="Hard Techno", spotify=("Techno Peak", "Hard Techno"))
        self.assertIsNone(V.agreed(e))

    def test_library_widerspricht(self):
        e = Evidence(beatport="Hard Techno", spotify=("Hard Techno",), library={"Hardcore": 1.0})
        self.assertIsNone(V.agreed(e))

    def test_uneinige_library_widerspricht_nicht(self):
        e = Evidence(beatport="Hard Techno", spotify=("Hard Techno",), library={"Hardcore": 0.5, "Hard Dance": 0.5})
        self.assertEqual(V.agreed(e), ("Hard Techno", "beatport+spotify"))

    def test_sammelwert_mit_library_hardcore(self):
        e = Evidence(beatport="Hard Dance / Hardcore / Neo Rave", library={"Hardcore": 1.0})
        self.assertEqual(V.agreed(e), ("Hardcore", "beatport+library"))

    def test_sammelwert_mit_library_hard_dance(self):
        e = Evidence(beatport="Hard Dance / Hardcore / Neo Rave", library={"Hard Dance": 1.0})
        self.assertIsNone(V.agreed(e))
        e = Evidence(beatport="Hard Dance / Hardcore / Neo Rave", spotify=("Hard Dance",))
        self.assertIsNone(V.agreed(e))

    def test_techno_raw(self):
        e = Evidence(beatport="Techno (Raw / Deep / Hypnotic)", spotify=("Techno RAW",))
        self.assertEqual(V.agreed(e), ("Techno RAW", "beatport+spotify"))

    def test_library_schreibweise_zaehlt_als_gleich(self):
        e = Evidence(beatport="Techno (Raw / Deep / Hypnotic)", library={"Techno Raw": 1.0})
        self.assertEqual(V.agreed(e), ("Techno RAW", "beatport+library"))

    def test_ohne_beatport_nichts(self):
        e = Evidence(spotify=("Hardcore",), library={"Hardcore": 1.0})
        self.assertIsNone(V.agreed(e))
        e = Evidence(beatport="Indie Tech", spotify=("Hardcore",), library={"Hardcore": 1.0})
        self.assertIsNone(V.agreed(e))

    def test_beatport_allein_nichts(self):
        self.assertIsNone(V.agreed(Evidence(beatport="Hard Techno")))

    def test_klang_setzt_nie_selbst(self):
        e = Evidence(beatport="Hard Techno", sound={"Hard Techno": 0.99})
        self.assertIsNone(V.agreed(e))


class RankTests(unittest.TestCase):
    def test_leer(self):
        self.assertEqual(V.rank(Evidence()), ())

    def test_hoechstens_drei_ohne_doppelte(self):
        e = Evidence(
            beatport="Hard Techno",
            spotify=("Techno Peak", "Hard Techno", "Hardcore"),
            library={"Hard Techno": 0.5, "Hardcore": 0.25, "Techno RAW": 0.25},
            sound={"Hard Techno": 0.4, "Techno Raw": 0.3, "Hardcore": 0.2, "Hard Dance": 0.1},
        )
        out = V.rank(e)
        self.assertLessEqual(len(out), 3)
        self.assertEqual(len({R.genre_key(g) for g in out}), len(out))
        self.assertEqual(out[0], "Hard Techno")
        self.assertEqual(len(V.rank(e, limit=10)), 5)
        self.assertEqual(V.rank(e, limit=1), ("Hard Techno",))

    def test_stabil(self):
        e1 = Evidence(library={"B": 0.5, "A": 0.5})
        e2 = Evidence(library={"A": 0.5, "B": 0.5})
        self.assertEqual(V.rank(e1), V.rank(e2))
        self.assertEqual(V.rank(e1), V.rank(e1))

    def test_gewichte(self):
        # Gemessene Reihenfolge der Quellen (15.12.2026): ein klarer Beatport-Wert wiegt so viel
        # wie ein sicheres Klang-Urteil, beide mehr als Spotify; zwei Quellen schlagen eine.
        e = Evidence(beatport="Hard Techno", spotify=("Hardcore",), sound={"Techno Peak": 0.85})
        self.assertEqual(V.rank(e), ("Hard Techno", "Techno Peak", "Hardcore"))
        e = Evidence(beatport="Hard Techno", library={"Hardcore": 1.0}, sound={"Hardcore": 0.4})
        self.assertEqual(V.rank(e)[0], "Hardcore")

    def test_sammelwert_verteilt_kleines_gewicht(self):
        e = Evidence(beatport="Hard Dance / Hardcore / Neo Rave", spotify=("Hard Dance",))
        out = V.rank(e, limit=10)
        self.assertEqual(out[0], "Hard Dance")
        self.assertEqual(set(out), set(V.BEATPORT_BUCKET_GENRES))

    def test_schreibweise_der_library_bleibt(self):
        e = Evidence(beatport="Techno (Raw / Deep / Hypnotic)", library={"Techno Raw": 1.0})
        self.assertEqual(V.rank(e), ("Techno Raw",))

    def test_gewichte_sind_benannt(self):
        for name in ("W_SOUND", "W_BEATPORT", "W_BEATPORT_BUCKET", "W_LIBRARY", "W_SPOTIFY_FIRST", "W_SPOTIFY_MORE"):
            self.assertTrue(hasattr(V, name), name)


if __name__ == "__main__":
    unittest.main()
