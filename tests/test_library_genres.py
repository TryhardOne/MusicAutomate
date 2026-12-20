"""Library-Zaehlung (core/library_genres): Serato-Datenbank lesen, Genres je
Artist/Remixer zaehlen, Zaehlung speichern und wieder laden."""

import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from musicautomate.core import library_genres as L
from musicautomate.core.library_genres import ArtistGenres, LibraryTrack


def _chunk(tag: str, body: bytes) -> bytes:
    return tag.encode("latin1") + struct.pack(">I", len(body)) + body


def _text(tag: str, value: str) -> bytes:
    return _chunk(tag, value.encode("utf-16-be"))


def _track(pfil: str, artist: str = "", title: str = "", genre: str = "", added: int | None = None) -> bytes:
    body = _text("ttyp", "mp3") + _text("pfil", pfil)
    if title:
        body += _text("tsng", title)
    if artist:
        body += _text("tart", artist)
    body += _text("tgen", genre)
    if added is not None:
        body += _chunk("uadd", struct.pack(">I", added))
    body += _chunk("bmis", b"\x00")
    return _chunk("otrk", body)


def _database(*tracks: bytes) -> bytes:
    return _text("vrsn", "2.0/Serato Scratch LIVE Database") + b"".join(tracks)


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.lib = self.root / "Library"
        (self.lib / "Hardcore").mkdir(parents=True)
        (self.lib / "Hard Techno").mkdir(parents=True)
        for rel in ("Hardcore/A - One.mp3", "Hardcore/A - Two.mp3", "Hard Techno/B - Three.mp3"):
            (self.lib / rel).write_bytes(b"")

    def write_db(self, data: bytes, where: Path | None = None) -> Path:
        folder = (where or self.root) / "_Serato_"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "database V2"
        path.write_bytes(data)
        return path


class ReadSeratoTests(_Tmp):
    def test_liest_tracks_mit_fremdem_laufwerk_und_benutzer(self):
        # Die Datenbank stammt von einem anderen Rechner: Pfade ohne Laufwerk,
        # anderer Benutzer. Zugeordnet wird ueber den Namen des Library-Ordners.
        db = self.write_db(_database(
            _track("Users/someone/Music/Library/Hardcore/A - One.mp3", "A", "One", "Hardcore", 1_700_000_000),
            _track("Users/someone/Music/Library/Hardcore/A - Two.mp3", "A", "Two", "Hardcore"),
            _track("Users/someone/Music/Library/Hard Techno/B - Three.mp3", "B", "Three", "Hard Techno"),
            _track("Users/someone/Music/Other/C - Four.mp3", "C", "Four", "House"),
        ))
        tracks = L.read_serato(db, str(self.lib))
        self.assertEqual(len(tracks), 3)
        first = tracks[0]
        self.assertIsInstance(first, LibraryTrack)
        self.assertEqual((first.artist, first.title, first.genre, first.added), ("A", "One", "Hardcore", 1_700_000_000.0))
        self.assertEqual(Path(first.path), self.lib / "Hardcore" / "A - One.mp3")
        self.assertIsNone(tracks[1].added)

    def test_umlaute_und_sonderzeichen(self):
        name = "Kamäleon & AMØN - Fløw, Pt. 2.mp3"
        (self.lib / "Hardcore" / name).write_bytes(b"")
        db = self.write_db(_database(_track(f"Users/x/Library/Hardcore/{name}", "Kamäleon & AMØN", "Fløw, Pt. 2", "Hardcore")))
        tracks = L.read_serato(db, str(self.lib))
        self.assertEqual([t.title for t in tracks], ["Fløw, Pt. 2"])

    def test_artist_und_titel_aus_dem_dateinamen(self):
        db = self.write_db(_database(_track("Users/x/Library/Hardcore/A - One.mp3", genre="Hardcore")))
        tracks = L.read_serato(db, str(self.lib))
        self.assertEqual((tracks[0].artist, tracks[0].title), ("A", "One"))

    def test_abgeschnittene_datei(self):
        data = _database(
            _track("Users/x/Library/Hardcore/A - One.mp3", "A", "One", "Hardcore"),
            _track("Users/x/Library/Hardcore/A - Two.mp3", "A", "Two", "Hardcore"),
        )
        db = self.write_db(data[:-7])
        tracks = L.read_serato(db, str(self.lib))
        self.assertEqual([t.title for t in tracks], ["One"])

    def test_kaputte_oder_fehlende_datei(self):
        db = self.write_db(b"\x00\x01garbage")
        self.assertEqual(L.read_serato(db, str(self.lib)), [])
        self.assertEqual(L.read_serato(self.root / "fehlt", str(self.lib)), [])

    def test_fremder_library_ordner(self):
        db = self.write_db(_database(
            _track("Users/x/Music/Sammlung/Hardcore/A - One.mp3", "A", "One", "Hardcore"),
            _track("Users/x/Music/Sammlung/Hardcore/A - Two.mp3", "A", "Two", "Hardcore"),
        ))
        self.assertEqual(L.read_serato(db, str(self.lib)), [])

    def test_gleichnamiger_ordner_ohne_eine_vorhandene_datei(self):
        # Ordner heisst auch 'Library', aber keine der Dateien liegt hier.
        db = self.write_db(_database(
            _track("Users/x/Music/Library/Techno/Z - Nope.mp3", "Z", "Nope", "Techno Peak"),
        ))
        self.assertEqual(L.read_serato(db, str(self.lib)), [])

    def test_pfad_relativ_zum_laufwerk_der_datenbank(self):
        # Serato auf einem externen Laufwerk: Datenbank im Stamm, Pfade relativ dazu.
        # Hier steht der Temp-Ordner fuer das Laufwerk.
        rel_lib = os.path.relpath(self.lib, Path(self.lib.anchor)).replace(os.sep, "/")
        db = self.write_db(_database(_track(f"{rel_lib}/Hardcore/A - One.mp3", "A", "One", "Hardcore")))
        tracks = L.read_serato(db, str(self.lib))
        self.assertEqual(len(tracks), 1)

    def test_nur_audio_und_keine_unbrauchbaren_genres_im_ergebnis_der_zaehlung(self):
        (self.lib / "Hardcore" / "A - Clip.m4a").write_bytes(b"")
        db = self.write_db(_database(
            _track("Users/x/Library/Hardcore/A - One.mp3", "A", "One", "Hardcore"),
            _track("Users/x/Library/Hardcore/A - Clip.m4a", "A", "Clip", "Hardcore"),
        ))
        tracks = L.read_serato(db, str(self.lib))
        self.assertEqual([t.title for t in tracks], ["One"])


class SeratoDatabaseTests(_Tmp):
    def test_neben_dem_library_ordner(self):
        db = self.write_db(_database(_track("Users/x/Library/Hardcore/A - One.mp3", "A", "One", "Hardcore")))
        self.assertEqual(L.serato_database(str(self.lib)), db)

    def test_im_music_ordner_des_benutzers(self):
        home = self.root / "home"
        db = self.write_db(_database(_track("Users/x/Library/Hardcore/A - One.mp3", "A", "One", "Hardcore")),
                           where=home / "Music")
        with mock.patch.dict(os.environ, {"USERPROFILE": str(home)}):
            self.assertEqual(L.serato_database(str(self.lib)), db)

    def test_datenbank_eines_anderen_ordners_zaehlt_nicht(self):
        self.write_db(_database(_track("Users/x/Sammlung/Hardcore/A - One.mp3", "A", "One", "Hardcore")))
        with mock.patch.dict(os.environ, {"USERPROFILE": str(self.root / "nirgends")}):
            self.assertIsNone(L.serato_database(str(self.lib)))

    def test_ohne_serato(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": str(self.root / "nirgends")}):
            self.assertIsNone(L.serato_database(str(self.lib)))
            self.assertIsNone(L.serato_database(""))


def _t(artist, title, genre, path=None):
    return LibraryTrack(path=path or f"{artist} - {title}.mp3", artist=artist, title=title, genre=genre)


class ArtistGenresTests(unittest.TestCase):
    def test_anteile_der_artists(self):
        ag = ArtistGenres.from_tracks([
            _t("A", "One", "Hardcore"), _t("A", "Two", "Hardcore"), _t("A", "Three", "Hard Dance"),
            _t("A & B", "Four", "Hardcore"),
        ])
        shares = ag.shares("A", "New")
        self.assertAlmostEqual(shares["Hardcore"], 0.75)
        self.assertAlmostEqual(shares["Hard Dance"], 0.25)
        self.assertAlmostEqual(sum(shares.values()), 1.0)

    def test_der_track_selbst_zaehlt_nicht(self):
        ag = ArtistGenres.from_tracks([_t("A", "One", "Hardcore"), _t("A", "Two", "Hard Techno")])
        self.assertEqual(ag.shares("A", "One"), {"Hard Techno": 1.0})
        self.assertEqual(ag.shares("a", "one"), {"Hard Techno": 1.0})
        ag = ArtistGenres.from_tracks([_t("A", "One", "Hardcore")])
        self.assertEqual(ag.shares("A", "One"), {})

    def test_remixer_zuerst(self):
        ag = ArtistGenres.from_tracks([
            _t("A", "One", "Hardstyle"), _t("A", "Two", "Hardstyle"),
            _t("R", "Three", "Hardcore"),
        ])
        self.assertEqual(ag.shares("A", "Song (R Remix)"), {"Hardcore": 1.0})
        # Ohne Stimmen fuer den Remixer zaehlen die Artists.
        self.assertEqual(ag.shares("A", "Song (Q Remix)"), {"Hardstyle": 1.0})
        # Ein Remix zaehlt fuer seinen Remixer, nicht fuer den Artist.
        ag2 = ArtistGenres.from_tracks([_t("A", "Song (R Remix)", "Hardcore"), _t("A", "Other", "Hardstyle")])
        self.assertEqual(ag2.shares("A", "Neu"), {"Hardstyle": 1.0})
        self.assertEqual(ag2.shares("R", "Neu"), {"Hardcore": 1.0})

    def test_ganzer_name_des_remixers(self):
        cases = {
            "Song (Paul Kalkbrenner Remix)": ["paulkalkbrenner"],
            "Song (Carnage & Headhunterz Remix)": ["carnage", "headhunterz"],
            "Song (Mike Williams Extended Remix)": ["mikewilliams"],
            "Song (The Prophet Remix)": ["theprophet"],
            "Song (Tiësto’s Big Room Remix)": ["tiesto"],
            "Song (D-Block & S-te-Fan Hardstyle Remix)": ["dblock", "stefan"],
            "Song [Rooler 2024 Remix]": ["rooler"],
            "Song (Rob & Chris Remix Edit)": ["rob", "chris"],
            "Song (Live Edit)": [], "Song (2024 Edit)": [], "Song (Hard Techno Edit)": [],
            "Song (Festival Edit)": [], "Song (Remix)": [],
        }
        for title, want in cases.items():
            with self.subTest(title=title):
                self.assertEqual(L._names("X", title)[0], want)

    def test_lange_klammer_ohne_remix_wort_bleibt_schnell(self):
        start = time.perf_counter()
        self.assertEqual(L._names("X", "Song (" + "Hard Techno " * 40 + ")")[0], [])
        self.assertLess(time.perf_counter() - start, 1.0)
        for title in ("Song (Hard Techno Edit)", "Song (Hard-Techno Edit)", "Song (Hardtechno Edit)"):
            self.assertEqual(L._names("X", title)[0], [], title)
        self.assertEqual(L._names("X", "Song (Mike Williams Hard Techno Remix)")[0], ["mikewilliams"])

    def test_namensvetter_des_remixers_stimmen_nicht_mit(self):
        ag = ArtistGenres.from_tracks([_t("Z", f"T{i} (Space 92 Remix)", "Techno Peak") for i in range(4)])
        self.assertEqual(ag.shares("Neu", "Song (Space Frog Remix)"), {})
        self.assertEqual(ag.shares("Neu", "Song (Space 92 Remix)"), {"Techno Peak": 1.0})

    def test_nicht_lateinische_namen(self):
        key = L.name_key
        self.assertEqual(key("длб"), "длб")
        self.assertNotEqual(key("ДЕТИ RAVE"), key("Rave"))
        self.assertNotEqual(key("MC Жека"), key("MC Вова"))
        self.assertEqual(key("AMØN"), "amon")
        self.assertEqual(key("Beyoncé"), "beyonce")

    def test_generische_mix_woerter_sind_keine_remixer(self):
        ag = ArtistGenres.from_tracks([_t("A", "One", "Hardstyle")])
        self.assertEqual(ag.shares("A", "Song (Extended Mix)"), {"Hardstyle": 1.0})
        self.assertEqual(ag.shares("A", "Song (Radio Edit)"), {"Hardstyle": 1.0})

    def test_namen_ohne_klammern_und_sonderzeichen(self):
        ag = ArtistGenres.from_tracks([_t("AMØN", "One", "Hard Techno"), _t("DJ Ruffneck (NL)", "Two", "Hardcore")])
        self.assertEqual(ag.shares("Amon", "X"), {"Hard Techno": 1.0})
        self.assertEqual(ag.shares("dj ruffneck", "X"), {"Hardcore": 1.0})

    def test_schreibweisen_und_platzhalter(self):
        ag = ArtistGenres.from_tracks([
            _t("A", "1", "Techno RAW"), _t("A", "2", "Techno RAW"), _t("A", "3", "techno raw"),
            _t("A", "4", "UNUSUAL"), _t("A", "5", "CONFLICT"), _t("A", "6", ""), _t("A", "7", "Hard"),
            _t("A", "8", "Hard Dance / Hardcore / Neo Rave"),
        ])
        self.assertEqual(ag.shares("A", "Neu"), {"Techno RAW": 1.0})
        self.assertEqual(ag.spell("techno raw"), "Techno RAW")
        self.assertEqual(ag.spell("TECHNO-RAW"), "Techno RAW")
        self.assertEqual(ag.spell("Psy-Trance"), "Psy-Trance")

    def test_unbekannter_artist(self):
        ag = ArtistGenres.from_tracks([_t("A", "One", "Hardcore")])
        self.assertEqual(ag.shares("Z", "X"), {})
        self.assertEqual(ag.shares("", ""), {})

    def test_zaehlung_speichern_und_laden(self):
        ag = ArtistGenres.from_tracks([
            _t("A", "One", "Hardcore"), _t("A", "Two", "Hard Dance"), _t("A", "Song (R Remix)", "Hardcore"),
        ])
        doc = ag.to_counts()
        import json
        doc = json.loads(json.dumps(doc))
        back = ArtistGenres.from_counts(doc)
        for artist, title in (("A", "One"), ("A", "Neu"), ("R", "Neu"), ("A", "X (R Remix)")):
            self.assertEqual(back.shares(artist, title), ag.shares(artist, title))
        self.assertEqual(back.spell("hardcore"), "Hardcore")

    def test_kaputte_zaehlung(self):
        for doc in ({}, {"v": 99}, {"names": "x"}, None, [], {"names": {"a": {"Hardcore": "x"}}}):
            with self.subTest(doc=doc):
                ag = ArtistGenres.from_counts(doc)
                self.assertEqual(ag.shares("a", "b"), {})


class LoadTests(_Tmp):
    def test_serato_zuerst(self):
        self.write_db(_database(
            _track("Users/x/Library/Hardcore/A - One.mp3", "A", "One", "Hardcore"),
            _track("Users/x/Library/Hardcore/A - Two.mp3", "A", "Two", "Hardcore"),
        ))
        saved = ArtistGenres.from_tracks([_t("A", "x", "House")]).to_counts()
        ag, source = L.load(str(self.lib), saved_counts=saved)
        self.assertEqual(source, "serato")
        self.assertEqual(ag.shares("A", "Neu"), {"Hardcore": 1.0})

    def test_ohne_serato_die_gespeicherte_zaehlung(self):
        saved = ArtistGenres.from_tracks([_t("A", "x", "House")]).to_counts()
        with mock.patch.dict(os.environ, {"USERPROFILE": str(self.root / "nirgends")}):
            ag, source = L.load(str(self.lib), saved_counts=saved)
            self.assertEqual(source, "modell")
            self.assertEqual(ag.shares("A", "Neu"), {"House": 1.0})
            self.assertEqual(L.load(str(self.lib)), (None, ""))
            self.assertEqual(L.load(str(self.lib), saved_counts={}), (None, ""))


class ReadTagsTests(unittest.TestCase):
    def test_liest_artist_titel_genre(self):
        import mutagen.id3
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            (lib / "Hardcore").mkdir()
            p = lib / "Hardcore" / "A - One.mp3"
            p.write_bytes(b"")
            tags = mutagen.id3.ID3()
            tags.add(mutagen.id3.TPE1(encoding=3, text="A"))
            tags.add(mutagen.id3.TIT2(encoding=3, text="One"))
            tags.add(mutagen.id3.TCON(encoding=3, text="Hardcore"))
            tags.save(str(p))
            (lib / "Hardcore" / "B - Two.mp3").write_bytes(b"")  # ohne Tags: Dateiname
            (lib / "notes.txt").write_text("x")
            progress = []
            tracks = L.read_tags(str(lib), on_progress=lambda d, t: progress.append((d, t)))
            by_title = {t.title: t for t in tracks}
            self.assertEqual(set(by_title), {"One", "Two"})
            self.assertEqual((by_title["One"].artist, by_title["One"].genre), ("A", "Hardcore"))
            self.assertEqual((by_title["Two"].artist, by_title["Two"].genre), ("B", ""))
            self.assertIsNotNone(by_title["One"].added)
            self.assertEqual(progress[-1], (2, 2))

    def test_abbruch(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(5):
                Path(tmp, f"A - {i}.mp3").write_bytes(b"")
            self.assertEqual(L.read_tags(tmp, cancel_check=lambda: True), [])
            self.assertEqual(L.read_tags(os.path.join(tmp, "fehlt")), [])


class SplitArtistNamesTests(unittest.TestCase):
    def test_gleich_wie_library_index(self):
        from musicautomate.core.library_index import split_artist_names
        for artist in ("A, B & C ft D", "A x B", "A X B", "A vs. B", "A feat. B; C", "Axel", "X & Y", "", "S3RL ft Beanie"):
            with self.subTest(artist=artist):
                self.assertEqual(L.split_artist_names(artist), split_artist_names(artist))


class ImportTests(unittest.TestCase):
    def test_import_ohne_qt_und_mutagen(self):
        code = ("import sys; import musicautomate.core.library_genres;"
                "bad=[m for m in ('PySide6','requests','mutagen','numpy','torch') if m in sys.modules];"
                "print(','.join(bad))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
