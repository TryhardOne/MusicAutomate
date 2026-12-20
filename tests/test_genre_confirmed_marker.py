"""Genre-Modul: Marker 'MUSICAUTOMATE_GENRE' fuer selbst geschriebene Genres.

Jedes Genre, das MusicAutomate selbst schreibt, traegt einen Marker in der
Datei: MP3/WAV als ID3-TXXX (desc MUSICAUTOMATE_GENRE), FLAC als Vorbis-
Comment. Wert '1:<quelle>:<genre>' mit Quelle lastfm/spotify_artist/manual.

Bestaetigt ist ein Genre nur, wenn Version '1', Quelle bekannt und das
Marker-Genre EXAKT dem aktuellen Genre entspricht (kein casefold). Wird das
Genre ohne Quelle geschrieben, faellt der Marker weg; Loeschen des Genres
entfernt auch den Marker.

Lauf: python -m pytest tests/test_genre_confirmed_marker.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import mutagen.flac
import mutagen.id3
import mutagen.wave

from musicautomate.core.genre_detector import GenreDetector


def _detector() -> GenreDetector:
    return GenreDetector.bare()


def _mp3(dirpath: Path, name: str) -> Path:
    """Leere .mp3 — mutagen fuegt den ID3-Header beim Save selbst ein."""
    p = dirpath / name
    p.write_bytes(b"")
    return p


def _wav(dirpath: Path, name: str) -> Path:
    p = dirpath / name
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8)
    return p


def _flac(dirpath: Path, name: str) -> Path:
    """Header-only-FLAC: nur STREAMINFO (4096/4096, 44100 Hz, 1 Kanal,
    16 Bit, 0 Samples, MD5 Nullen) — mutagen liest und speichert das."""
    packed = (44100 << 44) | (0 << 41) | (15 << 36) | 0
    streaminfo = (
        struct.pack(">HH", 4096, 4096)
        + b"\x00\x00\x00" + b"\x00\x00\x00"
        + packed.to_bytes(8, "big")
        + b"\x00" * 16
    )
    p = dirpath / name
    p.write_bytes(b"fLaC" + b"\x80" + (34).to_bytes(3, "big") + streaminfo)
    return p


def _tags(p: Path):
    ext = p.suffix.lower()
    if ext == ".mp3":
        return mutagen.id3.ID3(str(p))
    if ext == ".wav":
        return mutagen.wave.WAVE(str(p)).tags
    return mutagen.flac.FLAC(str(p))


def _genre(p: Path):
    tags = _tags(p)
    if tags is None:
        return None
    if p.suffix.lower() == ".flac":
        values = tags.get("genre")
        return values[0] if values else None
    tcon = tags.get("TCON")
    return str(tcon.text[0]) if tcon and tcon.text else None


def _marker(p: Path):
    return GenreDetector._marker_text(_tags(p))


def _set_raw_marker(p: Path, text: str) -> None:
    """Marker-Rohwert direkt per mutagen setzen (an GenreDetector vorbei)."""
    tags = mutagen.id3.ID3(str(p))
    tags.delall("TXXX:" + GenreDetector.GENRE_MARKER_KEY)
    tags.add(mutagen.id3.TXXX(encoding=3, desc=GenreDetector.GENRE_MARKER_KEY, text=[text]))
    tags.save(str(p), v2_version=3)


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)


class MarkerRoundtripTests(_Tmp):
    def test_write_with_source_sets_tag_and_marker_in_all_formats(self):
        for make, ext in ((_mp3, ".mp3"), (_wav, ".wav"), (_flac, ".flac")):
            with self.subTest(ext=ext):
                p = make(self.dir, "A - B" + ext)
                self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="manual"))
                self.assertEqual(_genre(p), "Hardstyle")
                self.assertEqual(_marker(p), "1:manual:Hardstyle")
                if ext in (".mp3", ".wav"):
                    self.assertEqual(tuple(_tags(p).version[:2]), (2, 3))

    def test_confirmed_source_matches_only_exact_genre(self):
        p = _mp3(self.dir, "A - B.mp3")
        self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="lastfm"))
        tags = _tags(p)
        self.assertEqual(GenreDetector._confirmed_source(tags, "Hardstyle"), "lastfm")
        self.assertIsNone(GenreDetector._confirmed_source(tags, "hardstyle"))
        self.assertIsNone(GenreDetector._confirmed_source(tags, "Hardstyle "))

    def test_confirmed_source_without_genre_is_none(self):
        p = _mp3(self.dir, "A - B.mp3")
        self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="lastfm"))
        self.assertIsNone(GenreDetector._confirmed_source(_tags(p), None))
        self.assertIsNone(GenreDetector._confirmed_source(None, "Hardstyle"))

    def test_foreign_version_or_source_is_unconfirmed(self):
        p = _mp3(self.dir, "A - B.mp3")
        self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle"))
        for raw in ("2:lastfm:Hardstyle", "1:beatport:Hardstyle", "kaputt", ""):
            with self.subTest(raw=raw):
                _set_raw_marker(p, raw)
                self.assertIsNone(GenreDetector._confirmed_source(_tags(p), "Hardstyle"))

    def test_genre_with_colon_roundtrips(self):
        p = _mp3(self.dir, "A - B.mp3")
        self.assertTrue(_detector()._write_genre_tag(p, "Drum:Bass", source="manual"))
        self.assertEqual(GenreDetector._confirmed_source(_tags(p), "Drum:Bass"), "manual")

    def test_write_without_source_removes_old_marker(self):
        for make, ext in ((_mp3, ".mp3"), (_wav, ".wav"), (_flac, ".flac")):
            with self.subTest(ext=ext):
                p = make(self.dir, "A - B" + ext)
                self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="lastfm"))
                self.assertTrue(_detector()._write_genre_tag(p, "Techno"))
                self.assertEqual(_genre(p), "Techno")
                self.assertIsNone(_marker(p))

    def test_clear_removes_tag_and_marker_even_without_tcon(self):
        # WAV: Marker ohne TCON (TCON per mutagen direkt entfernt)
        w = _wav(self.dir, "A - B.wav")
        self.assertTrue(_detector()._write_genre_tag(w, "Hardstyle", source="manual"))
        audio = mutagen.wave.WAVE(str(w))
        audio.tags.delall("TCON")
        audio.save(v2_version=3)
        self.assertIsNone(_genre(w))
        self.assertTrue(_detector()._clear_genre_tag(w))
        self.assertIsNone(_marker(w))
        self.assertEqual(tuple(_tags(w).version[:2]), (2, 3))
        # MP3 + FLAC: normaler Clear -> Genre und Marker weg
        for make, ext in ((_mp3, ".mp3"), (_flac, ".flac")):
            with self.subTest(ext=ext):
                p = make(self.dir, "C - D" + ext)
                self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="manual"))
                self.assertTrue(_detector()._clear_genre_tag(p))
                self.assertIsNone(_genre(p))
                self.assertIsNone(_marker(p))
        # Leerer String bei _write_genre_tag = Clear
        p = _mp3(self.dir, "E - F.mp3")
        self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="manual"))
        self.assertTrue(_detector()._write_genre_tag(p, ""))
        self.assertIsNone(_genre(p))
        self.assertIsNone(_marker(p))

    def test_clear_without_tag_and_marker_does_not_save(self):
        for make, ext in ((_mp3, ".mp3"), (_wav, ".wav"), (_flac, ".flac")):
            with self.subTest(ext=ext):
                p = make(self.dir, "A - B" + ext)
                before = os.stat(p).st_mtime_ns, p.read_bytes()
                self.assertTrue(_detector()._clear_genre_tag(p))
                self.assertEqual((os.stat(p).st_mtime_ns, p.read_bytes()), before)

    def test_remove_genre_marker_keeps_genre(self):
        for make, ext in ((_mp3, ".mp3"), (_wav, ".wav"), (_flac, ".flac")):
            with self.subTest(ext=ext):
                p = make(self.dir, "A - B" + ext)
                self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="lastfm"))
                self.assertTrue(_detector()._remove_genre_marker(p))
                self.assertEqual(_genre(p), "Hardstyle")
                self.assertIsNone(_marker(p))
                # ohne Marker: True, Datei unveraendert
                before = os.stat(p).st_mtime_ns, p.read_bytes()
                self.assertTrue(_detector()._remove_genre_marker(p))
                self.assertEqual((os.stat(p).st_mtime_ns, p.read_bytes()), before)

    def test_values_are_stripped_before_write(self):
        for make, ext in ((_mp3, ".mp3"), (_flac, ".flac")):
            with self.subTest(ext=ext):
                p = make(self.dir, "A - B" + ext)
                self.assertTrue(_detector()._write_genre_tag(p, " House ", source="manual"))
                self.assertEqual(_genre(p), "House")
                self.assertEqual(_marker(p), "1:manual:House")
                self.assertEqual(GenreDetector._confirmed_source(_tags(p), "House"), "manual")

    def test_marker_survives_artist_write(self):
        for make, ext in ((_mp3, ".mp3"), (_flac, ".flac")):
            with self.subTest(ext=ext):
                p = make(self.dir, "A - B" + ext)
                self.assertTrue(_detector()._write_genre_tag(p, "Hardstyle", source="manual"))
                self.assertTrue(_detector()._write_artist_tag(p, "X"))
                self.assertEqual(_marker(p), "1:manual:Hardstyle")

    def test_marker_value_helper(self):
        self.assertEqual(GenreDetector._marker_value("manual", " Hardstyle "), "1:manual:Hardstyle")
        self.assertEqual(GenreDetector.GENRE_MARKER_KEY, "MUSICAUTOMATE_GENRE")
        self.assertEqual(GenreDetector.GENRE_MARKER_VERSION, "1")
        self.assertEqual(
            GenreDetector.CONFIRMED_SOURCES,
            # Abstimmung seit 15.12.2026; lastfm/spotify_artist bleiben gueltig.
            frozenset({"lastfm", "spotify_artist", "manual", "beatport+library",
                       "beatport+spotify", "beatport+library+spotify"}),
        )


_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413


class ReaderTests(_Tmp):
    def test_read_genre_artist_tags_returns_confirmed_source(self):
        p = _mp3(self.dir, "Angerfist - B.mp3")
        self.assertTrue(_detector()._write_genre_tag(p, "Hardcore", source="lastfm"))
        self.assertTrue(_detector()._write_artist_tag(p, "Angerfist"))
        self.assertEqual(
            GenreDetector._read_genre_artist_tags(p), ("Hardcore", "Angerfist", "lastfm")
        )
        q = _mp3(self.dir, "Angerfist - C.mp3")
        self.assertTrue(_detector()._write_genre_tag(q, "Hardcore"))
        self.assertTrue(_detector()._write_artist_tag(q, "Angerfist"))
        self.assertEqual(
            GenreDetector._read_genre_artist_tags(q), ("Hardcore", "Angerfist", None)
        )

    def test_read_genre_and_marker_wav_and_flac(self):
        w = _wav(self.dir, "A - B.wav")
        self.assertTrue(_detector()._write_genre_tag(w, "Uptempo", source="manual"))
        self.assertEqual(GenreDetector._read_genre_and_marker(w), ("Uptempo", "manual"))
        f = _flac(self.dir, "A - B.flac")
        self.assertEqual(GenreDetector._read_genre_and_marker(f), (None, None))

    def test_first_tcon_value_counts(self):
        p = _mp3(self.dir, "A - B.mp3")
        tags = mutagen.id3.ID3()
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=["House", "Techno"])
        tags.add(mutagen.id3.TXXX(
            encoding=3, desc=GenreDetector.GENRE_MARKER_KEY, text=["1:manual:House"]
        ))
        # v2.4: in v2.3 verschmilzt mutagen mehrere TCON-Werte zu "House/Techno"
        tags.save(str(p), v2_version=4)
        self.assertEqual(GenreDetector._read_genre_and_marker(p), ("House", "manual"))
        self.assertEqual(GenreDetector._read_genre_tag(p), "House")

    def test_exporter_read_tags_returns_confirmed_source(self):
        from musicautomate.core.exporter import Exporter
        p = self.dir / "A - One.mp3"
        p.write_bytes(_MPEG_FRAME * 4)
        tags = mutagen.id3.ID3()
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=["Techno"])
        tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=["A"])
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=["One"])
        tags.add(mutagen.id3.TXXX(
            encoding=3, desc=GenreDetector.GENRE_MARKER_KEY, text=["1:manual:Techno"]
        ))
        tags.save(str(p), v2_version=3)
        self.assertEqual(Exporter._read_tags(str(p)), ("Techno", "A", "One", "manual"))


def _write_id3(p: Path, v2_version: int = 3, **frames: str) -> None:
    """Text-Frames (TPE1/TIT2/TCON) direkt per mutagen setzen — Default v2.3,
    damit _sync_tags_from_filename die Datei nicht umschreibt."""
    try:
        tags = mutagen.id3.ID3(str(p))
    except mutagen.id3.ID3NoHeaderError:
        tags = mutagen.id3.ID3()
    for key, value in frames.items():
        cls = getattr(mutagen.id3, key)
        tags[key] = cls(encoding=3, text=[value])
    tags.save(str(p), v2_version=v2_version)


class DetectConfirmedTests(_Tmp):
    def _track(self, tcon=None, marker=None) -> Path:
        """'Artist - Title.mp3' mit passendem TPE1/TIT2 (v2.3), optional TCON
        und Marker-Rohwert; mtime auf einen alten Wert gesetzt, damit jeder
        Write sicher auffaellt."""
        p = _mp3(self.dir, "Artist - Title.mp3")
        frames = {"TPE1": "Artist", "TIT2": "Title"}
        if tcon is not None:
            frames["TCON"] = tcon
        _write_id3(p, v2_version=3, **frames)
        if marker is not None:
            _set_raw_marker(p, marker)
        os.utime(p, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        return p

    def _lookup(self, beatport=None, spotify=()):
        """Detector mit gestubbtem Beatport und Spotify, die Aufrufe sammeln
        (seit 15.12.2026 statt Last.fm). Beatport und Spotify einig = Genre
        mit Marker 'beatport+spotify'; sonst Platzhalter mit Vorschlaegen."""
        d = _detector()
        d.beatport_login = True
        d.spotify_fallback = True
        d.spotify_client_id = d.spotify_client_secret = "0123456789abcdef0123456789abcdef"
        calls = []

        class _Bp:
            errored = False

            def find_genre(self, artist, title):
                calls.append((artist, title))
                return beatport

        d._bp = _Bp()

        def fake_spotify(artist, title):
            calls.append(("spotify", title))
            return list(spotify)

        d._search_spotify_genres = fake_spotify
        return d, calls

    def test_confirmed_track_skips_lookup_and_write(self):
        p = self._track(tcon="Hard Techno", marker="1:lastfm:Hard Techno")
        before = p.stat().st_mtime_ns
        d, calls = self._lookup("Trance", ["trance"])
        r = d.detect(p)
        self.assertEqual(calls, [])
        self.assertEqual(r.genre, "Hard Techno")
        self.assertEqual(r.all_genres, ["Hard Techno"])
        self.assertEqual(r.source, "lastfm")
        self.assertIs(r.confirmed, True)
        self.assertEqual(p.stat().st_mtime_ns, before)

    def test_confirmed_track_skips_rename_map(self):
        p = self._track(tcon="Techno (Peak Time / Driving)",
                        marker="1:manual:Techno (Peak Time / Driving)")
        before = p.stat().st_mtime_ns
        d, calls = self._lookup("House", ["house"])
        r = d.detect(p)
        self.assertEqual(r.genre, "Techno (Peak Time / Driving)")
        self.assertEqual(r.source, "manual")
        self.assertIs(r.confirmed, True)
        self.assertEqual(calls, [])
        self.assertEqual(p.stat().st_mtime_ns, before)
        self.assertEqual(_genre(p), "Techno (Peak Time / Driving)")

    def test_unconfirmed_tag_is_kept_without_lookup(self):
        # Regel (07.11.2026): ein vorhandenes Genre darf NIE durch einen Lookup
        # ersetzt werden — kein Netz, kein Write, bleibt 'vorbelegt'.
        p = self._track(tcon="Electronic")
        before = p.stat().st_mtime_ns
        d, calls = self._lookup("Hard Techno", ["hard techno"])
        r = d.detect(p)
        self.assertEqual(calls, [])
        self.assertEqual(_genre(p), "Electronic")
        self.assertIsNone(_marker(p))
        self.assertEqual(r.genre, "Electronic")
        self.assertEqual(r.all_genres, ["Electronic"])
        self.assertEqual(r.source, "existing")
        self.assertIs(r.confirmed, False)
        self.assertEqual(p.stat().st_mtime_ns, before)

    def test_unconfirmed_tag_survives_detect_directory(self):
        p = self._track(tcon="Mainstage")
        d, calls = self._lookup("House", ["house", "trance"])
        results = d.detect_directory(self.dir, recursive=False)
        self.assertEqual(calls, [])
        self.assertEqual([r.genre for r in results], ["Mainstage"])
        self.assertEqual(_genre(p), "Mainstage")
        self.assertIsNone(_marker(p))

    def test_stale_marker_from_foreign_edit_keeps_foreign_genre(self):
        # Fremdprogramm hat das Genre auf 'Techno' geaendert, Marker sagt 'House':
        # das Genre gilt als vorbelegt und bleibt — kein Lookup, kein Ueberschreiben.
        p = self._track(tcon="Techno", marker="1:manual:House")
        before = p.stat().st_mtime_ns
        d, calls = self._lookup("Hard Techno", ["hard techno"])
        r = d.detect(p)
        self.assertEqual(calls, [])
        self.assertEqual(r.genre, "Techno")
        self.assertEqual(r.source, "existing")
        self.assertIs(r.confirmed, False)
        self.assertEqual(_genre(p), "Techno")
        self.assertEqual(p.stat().st_mtime_ns, before)
        self.assertEqual(_marker(p), "1:manual:House")

    def test_beatport_raw_value_in_tag_stays_and_gets_suggestions(self):
        # Bis 15.12.2026 machte die Rename-Map daraus 'Techno Peak'. Ein Genre,
        # das mit der Datei kam, bleibt jetzt stehen; weil es als Export-Ordner
        # nicht taugt ('/'), bekommt es Vorschlaege — ohne Marker.
        p = self._track(tcon="Techno (Peak Time / Driving)")
        d, calls = self._lookup("Techno (Peak Time / Driving)", ["techno"])
        r = d.detect(p)
        self.assertEqual(len(calls), 2)
        self.assertEqual(r.genre, "Techno (Peak Time / Driving)")
        self.assertEqual(r.suggestions, ("Techno Peak",))
        self.assertIs(r.confirmed, False)
        self.assertEqual(_genre(p), "Techno (Peak Time / Driving)")
        self.assertIsNone(_marker(p))

    def test_lowercase_placeholder_is_still_looked_up(self):
        # 'unknown'/'conflict' kleingeschrieben sind Platzhalter, keine Genres:
        # sie duerfen nicht als vorbelegt eingefroren werden.
        for tcon in ("unknown", "conflict", "unusual"):
            with self.subTest(tcon=tcon):
                p = self._track(tcon=tcon)
                d, calls = self._lookup("Hard Techno", ["hard techno"])
                r = d.detect(p)
                self.assertEqual(calls, [("Artist", "Title"), ("spotify", "Title")])
                self.assertEqual(_genre(p), "Hard Techno")
                self.assertIs(r.confirmed, True)
                p.unlink()

    def test_lowercase_tag_stays_as_it_is(self):
        # Bis 15.12.2026 schrieb der Lauf 'Electronic' zurueck. Das Genre kam
        # mit der Datei und bleibt byteweise, wie es ist.
        p = self._track(tcon="electronic")
        before = p.stat().st_mtime_ns
        d, calls = self._lookup(None, [])
        r = d.detect(p)
        self.assertEqual(calls, [])
        self.assertEqual(r.genre, "electronic")
        self.assertEqual(r.source, "existing")
        self.assertIs(r.confirmed, False)
        self.assertEqual(_genre(p), "electronic")
        self.assertEqual(p.stat().st_mtime_ns, before)
        self.assertIsNone(_marker(p))

    def test_placeholders_get_no_marker(self):
        p = self._track()
        d, _ = self._lookup(None, ["seen live"])
        r = d.detect(p)
        self.assertEqual(_genre(p), "UNUSUAL")
        self.assertIsNone(_marker(p))
        self.assertIs(r.confirmed, False)

        p.unlink()
        p = self._track()
        d, _ = self._lookup("House", ["trance"])
        r = d.detect(p)
        self.assertEqual(_genre(p), "CONFLICT")
        self.assertIsNone(_marker(p))
        self.assertEqual(r.source, "suggest")
        self.assertEqual(set(r.suggestions), {"House", "Trance"})
        self.assertIs(r.confirmed, False)

    def test_placeholder_is_resolved_by_lookup(self):
        # CONFLICT/UNUSUAL stammen vom Lauf selbst, nie vom User — die darf ein
        # spaeterer Einigkeits-Treffer ersetzen (sonst bliebe ein Konflikt ewig stehen).
        for tcon in ("CONFLICT", "UNUSUAL"):
            with self.subTest(tcon=tcon):
                p = self._track(tcon=tcon)
                d, calls = self._lookup("Hard Techno", ["hard techno"])
                r = d.detect(p)
                self.assertEqual(calls, [("Artist", "Title"), ("spotify", "Title")])
                self.assertEqual(r.genre, "Hard Techno")
                self.assertIs(r.confirmed, True)
                self.assertEqual(_genre(p), "Hard Techno")
                self.assertEqual(_marker(p), "1:beatport+spotify:Hard Techno")
                p.unlink()

    def test_unusual_with_existing_tag_keeps_tag_as_existing(self):
        p = self._track(tcon="Electronic")
        d, _ = self._lookup(None, ["seen live"])
        r = d.detect(p)
        self.assertEqual(r.genre, "Electronic")
        self.assertEqual(r.source, "existing")
        self.assertIs(r.confirmed, False)
        self.assertEqual(_genre(p), "Electronic")
        self.assertIsNone(_marker(p))

    def test_second_run_does_not_rewrite_unresolved_tracks(self):
        # Regel: ungeloeste Tracks (existing/CONFLICT/UNUSUAL) duerfen
        # pro Lauf keinen Cloud-Write ausloesen. Echtes Genre (Hardstyle): nie
        # ein Lookup. Platzhalter: der erste Lauf legt den Vorschlag ab, der
        # zweite ohne neue Quelle fragt nichts und schreibt nichts.
        cases = [
            ("Hardstyle", (None, ["seen live"]), "existing", 0),
            ("CONFLICT", ("House", ["trance"]), "suggest", 2),
            ("UNUSUAL", (None, ["seen live"]), "none", 2),
        ]
        for tcon, lookup, source, n_calls in cases:
            with self.subTest(tcon=tcon):
                p = self._track(tcon=tcon)
                d, calls = self._lookup(*lookup)
                d.detect(p)
                self.assertEqual(len(calls), n_calls)
                os.utime(p, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
                before = p.stat().st_mtime_ns
                d, calls = self._lookup(*lookup)
                r = d.detect(p)
                self.assertEqual(calls, [])
                self.assertEqual(r.genre, tcon)
                self.assertEqual(r.source, source)
                self.assertIs(r.confirmed, False)
                self.assertEqual(p.stat().st_mtime_ns, before)
                self.assertEqual(_genre(p), tcon)
                self.assertIsNone(_marker(p))
                p.unlink()

    def test_existing_genre_is_never_rewritten(self):
        # Bis 15.12.2026 schrieb der Null-Treffer-Zweig geaenderte Schreibweisen
        # zurueck; ein Genre aus der Datei bleibt jetzt unberuehrt.
        p = self._track(tcon="electronic")
        before = p.stat().st_mtime_ns
        d, _ = self._lookup(None, ["seen live"])
        r = d.detect(p)
        self.assertEqual(r.genre, "electronic")
        self.assertEqual(r.source, "existing")
        self.assertIs(r.confirmed, False)
        self.assertEqual(p.stat().st_mtime_ns, before)
        self.assertEqual(_genre(p), "electronic")
        self.assertIsNone(_marker(p))

    def test_to_dict_contains_confirmed(self):
        from musicautomate.core.genre_detector import GenreResult
        r = GenreResult(filepath=self.dir / "x.mp3", genre="House",
                        all_genres=["House"], source="lastfm")
        self.assertIs(r.to_dict()["confirmed"], False)


class SourceCellTextTests(unittest.TestCase):
    """Quelle-Spalte: kanonischer Zellentext, Badge und Tooltip."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from musicautomate.gui.pages.genre_page import GenrePage
        from musicautomate.gui.widgets.beatport_widgets import (
            classify_badge, GENRE_SOURCE_BADGES)
        cls.GenrePage = GenrePage
        cls.classify_badge = staticmethod(classify_badge)
        cls.BADGES = GENRE_SOURCE_BADGES

    def test_table(self):
        cases = [((None, None), "—"), (("?", None), "—"), (("Unknown", "lastfm"), "—"),
                 (("House", None), "vorbelegt"), (("House", "existing"), "vorbelegt"),
                 (("UNUSUAL", "lastfm"), "vorbelegt"), (("CONFLICT", None), "vorbelegt"),
                 (("House", "manual"), "manual"), (("House", "lastfm"), "Last.fm"),
                 (("House", "spotify_artist"), "Spotify")]
        for (genre, source), expected in cases:
            with self.subTest(genre=genre, source=source):
                self.assertEqual(self.GenrePage.source_cell_text(genre, source), expected)

    def test_badges(self):
        # immer MIT Mapping aufrufen — ohne Mapping kommt (k, "neutral")
        self.assertEqual(self.classify_badge("vorbelegt", self.BADGES), ("Vorbelegt", "warn"))
        self.assertEqual(self.classify_badge("manual", self.BADGES), ("Manual", "ok"))
        for k in ("vorhanden", "present", "existing", "unverified"):
            with self.subTest(key=k):
                self.assertEqual(self.classify_badge(k, self.BADGES), ("Vorbelegt", "warn"))

    def test_english_badge_label(self):
        from musicautomate.core import i18n
        old = i18n.get_language()
        try:
            i18n.set_language("en")
            self.assertEqual(self.classify_badge("vorbelegt", self.BADGES), ("Unverified", "warn"))
        finally:
            i18n.set_language(old)

    def test_tooltips(self):
        from musicautomate.core import i18n
        old = i18n.get_language()
        try:
            i18n.set_language("de")
            self.assertIn("Enter", self.GenrePage._source_tooltip("vorbelegt", "House"))
            self.assertIn("Platzhalter", self.GenrePage._source_tooltip("vorbelegt", "CONFLICT"))
            self.assertEqual(self.GenrePage._source_tooltip("manual", "House"), "")
        finally:
            i18n.set_language(old)


class _FakePool:
    """Faengt QThreadPool.start(task) ab, statt wirklich zu schreiben."""

    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


class TablePayloadSourceTests(unittest.TestCase):
    """Genre-Tabelle: Quelle kommt mit dem Discovery-Payload (4-Tupel), der
    Rescan-Vergleich prueft sie mit, Merge/Write-Rueckruf setzen kanonische
    Texte, die Statuszeile zaehlt 'vorbelegt'-Zeilen."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _make_page(self, rows):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        page._threadpool = _FakePool()  # kein echter Write
        page._log = lambda msg: None
        page._populate_from_payload(rows)
        self.addCleanup(page.deleteLater)
        return page

    def _sources(self, page):
        return [page._table.item(r, 3).text() for r in range(page._table.rowCount())]

    def test_rebuild_shows_canonical_source_texts(self):
        page = self._make_page([
            ("a.mp3", None, "A", None),
            ("b.mp3", "House", "B", None),
            ("c.mp3", "House", "C", "manual"),
            ("d.mp3", "House", "D", "lastfm"),
            ("e.mp3", "CONFLICT", "E", None),
        ])
        self.assertEqual(self._sources(page),
                         ["—", "vorbelegt", "manual", "Last.fm", "vorbelegt"])
        self.assertNotEqual(page._table.item(1, 3).toolTip(), "")
        self.assertEqual(page._table.item(2, 3).toolTip(), "")

    def test_count_line_survives_parked_rescan_during_confirm(self):
        # Fehlerbild: der eigene Confirm-Write feuert den Watcher ('Lade
        # Dateien...'); der offene Editor parkt den Payload. Der Zaehler muss
        # trotzdem stehen und beim Rueckruf herunterzaehlen.
        from musicautomate.core.i18n import t
        from PySide6.QtWidgets import QAbstractItemView
        rows = [("a.mp3", "House", "A", None), ("b.mp3", "House", "B", None)]
        page = self._make_page(rows)
        fp = str(page._file_paths[0])
        page.show()
        self.app.processEvents()
        page._table.setCurrentCell(0, 2)
        page._table.editItem(page._table.item(0, 2))
        self.app.processEvents()
        self.assertEqual(page._table.state(), QAbstractItemView.State.EditingState)
        page._on_discovery_started()
        self.assertEqual(page._status.text(), t("Lade Dateien..."))
        # Rescan nach dem Confirm-Write von Zeile 0: Platte zeigt schon 'manual'.
        rescan = [("a.mp3", "House", "A", "manual"), ("b.mp3", "House", "B", None)]
        page._populate_from_payload(list(rescan))
        self.assertEqual(page._pending_payload, rescan)  # geparkt
        count_line = (t("{count} Dateien gefunden").format(count=2)
                      + t(" · {n} vorbelegt").format(n=2))
        self.assertEqual(page._status.text(), count_line)
        page._tag_writes_in_flight = 1
        page._on_tag_written(0, True, "House", fp, "genre")
        self.assertEqual(page._status.text(),
                         t("{count} Dateien gefunden").format(count=2)
                         + t(" · {n} vorbelegt").format(n=1))
        page.hide()

    def test_rescan_after_own_write_matches_table(self):
        page = self._make_page([("a.mp3", "House", "A", None)])
        fp = str(page._file_paths[0])
        page._tag_writes_in_flight = 1
        page._on_tag_written(0, True, "House", fp, "genre")
        self.assertEqual(page._table.item(0, 3).text(), "manual")
        self.assertTrue(page._payload_matches_table([("a.mp3", "House", "A", "manual")]))
        self.assertFalse(page._payload_matches_table([("a.mp3", "House", "A", None)]))

    def test_rescan_after_clear_matches_table(self):
        page = self._make_page([("a.mp3", "House", "A", "manual")])
        fp = str(page._file_paths[0])
        # Wie nach _save_genre(""): Zelle leer, bis der Write zurueck ist.
        page._populating = True
        page._table.item(0, 2).setText("")
        page._populating = False
        page._tag_writes_in_flight = 1
        page._on_tag_written(0, True, "", fp, "genre")
        self.assertEqual(page._table.item(0, 2).text(), "?")
        self.assertEqual(page._table.item(0, 3).text(), "—")
        self.assertTrue(page._payload_matches_table([("a.mp3", None, "A", None)]))

    def test_conflict_row_after_run_matches_next_rescan(self):
        page = self._make_page([("a.mp3", "House", "A", None)])
        page._on_finished({"total": 1, "detected": 0, "results": [
            {"filepath": "a.mp3", "genre": "CONFLICT", "source": "lastfm",
             "confirmed": False, "artist": "A"},
        ]})
        self.assertEqual(page._table.item(0, 3).text(), "vorbelegt")
        self.assertTrue(page._payload_matches_table([("a.mp3", "CONFLICT", "A", None)]))

    def test_english_ui_uses_same_canonical_keys(self):
        from musicautomate.core import i18n
        rows = [("a.mp3", "House", "A", None), ("b.mp3", "House", "B", "manual")]
        page = self._make_page(rows)
        old = i18n.get_language()
        try:
            i18n.set_language("en")
            page._rebuild_table(rows)
            self.assertEqual(self._sources(page), ["vorbelegt", "manual"])
        finally:
            i18n.set_language(old)

    def test_tag_write_task_passes_manual_source(self):
        from musicautomate.gui.pages.genre_page import _TagWriteSignals, _TagWriteTask
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = _mp3(Path(tmp), "A - B.mp3")
            signals = _TagWriteSignals()
            try:
                _TagWriteTask(0, str(mp3), "House", "genre", signals).run()
                self.assertEqual(_genre(mp3), "House")
                self.assertEqual(_marker(mp3), "1:manual:House")
                _TagWriteTask(0, str(mp3), "", "genre", signals).run()
                self.assertIsNone(_genre(mp3))
                self.assertIsNone(_marker(mp3))
            finally:
                signals.deleteLater()

    def test_status_counts_unverified_rows(self):
        page = self._make_page([("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", "manual")])
        self.assertEqual(page._status.text(), "2 Dateien gefunden · 1 vorbelegt")
        page._tag_writes_in_flight = 1
        page._on_tag_written(0, True, "House", str(page._file_paths[0]), "genre")
        self.assertEqual(page._status.text(), "2 Dateien gefunden")

    def test_count_status_does_not_replace_run_result(self):
        page = self._make_page([("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None)])
        page._status.setText("Fertig: 1/2 Genres erkannt")
        page._tag_writes_in_flight = 1
        page._on_tag_written(0, True, "House", str(page._file_paths[0]), "genre")
        self.assertEqual(page._table.item(0, 3).text(), "manual")
        self.assertEqual(page._status.text(), "Fertig: 1/2 Genres erkannt")

    def test_discovery_scan_payload_carries_source(self):
        from unittest.mock import patch
        page = self._make_page([])
        with tempfile.TemporaryDirectory() as tmp:
            p1 = _mp3(Path(tmp), "A - One.mp3")
            self.assertTrue(_detector()._write_genre_tag(p1, "House", source="lastfm"))
            self.assertTrue(_detector()._write_artist_tag(p1, "A"))
            p2 = _mp3(Path(tmp), "B - Two.mp3")
            self.assertTrue(_detector()._write_genre_tag(p2, "Techno"))
            self.assertTrue(_detector()._write_artist_tag(p2, "B"))
            with patch("musicautomate.gui.pages.genre_page.Config",
                       return_value={"music_dir": tmp}):
                scan = page._discovery_scan_fn()
            # Seit der Genre-Abstimmung (15.12.2026) als 5. Feld die Vorschlaege
            # aus demselben Parse (hier keine).
            self.assertEqual(scan(lambda: False), [
                (str(Path(tmp) / "A - One.mp3"), "House", "A", "lastfm", ()),
                (str(Path(tmp) / "B - Two.mp3"), "Techno", "B", None, ()),
            ])

    def test_pending_genre_write_is_tracked_per_row(self):
        page = self._make_page([("a.mp3", "House", "A", None), ("b.mp3", "Techno", "B", None)])
        fp = page._file_paths[0]
        page._save_genre(0, fp, "Hardstyle")
        self.assertIn(0, page._genre_writes_pending)
        self.assertNotIn(1, page._genre_writes_pending)
        self.assertEqual(len(page._threadpool.tasks), 1)
        page._on_tag_written(0, True, "Hardstyle", str(fp), "genre")
        self.assertNotIn(0, page._genre_writes_pending)


class ConfirmWithoutChangeTests(unittest.TestCase):
    """Enter/Tab/Shift+Tab auf einem unveraenderten 'vorbelegt'-Genre
    bestaetigt es: genau ein Write mit Marker (Quelle 'manual' nach Erfolg).
    Schon bestaetigte Zeilen, Platzhalter, Fokusverlust, gesperrte Tabelle
    und ein noch laufender Write derselben Zeile schreiben nichts."""

    # (Pfad, Genre, Artist, Quelle) — Datenindex = Position.
    ROWS = [("a.mp3", "House", "A", None), ("b.mp3", "House", "B", None),
            ("c.mp3", "House", "C", "manual"), ("d.mp3", "Techno", "D", None)]
    GENRE_COL = 2
    SOURCE_COL = 3

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()
        self.page._populate_from_payload(list(self.ROWS))
        self.pool = _FakePool()
        self.page._threadpool = self.pool  # kein echter Write
        self.logged = []
        patcher = patch.object(self.page, "_log", side_effect=self.logged.append)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page.show()
        self.page.activateWindow()
        self.app.processEvents()
        self.table = self.page._table

    def tearDown(self):
        self.page.hide()
        self.page.deleteLater()
        self.app.processEvents()

    # -- Helfer (wie tests/test_genre_multi_edit.py) ----------------------

    def _repopulate(self, rows):
        self.page._populate_from_payload(list(rows))
        self.app.processEvents()

    def _click(self, row, col, modifier=None):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        if modifier is None:
            modifier = Qt.KeyboardModifier.NoModifier
        rect = self.table.visualRect(self.table.model().index(row, col))
        QTest.mouseClick(self.table.viewport(), Qt.MouseButton.LeftButton, modifier, rect.center())
        self.app.processEvents()

    def _selected_rows(self):
        return sorted(i.row() for i in self.table.selectionModel().selectedRows())

    def _editing(self) -> bool:
        from PySide6.QtWidgets import QAbstractItemView
        return self.table.state() == QAbstractItemView.State.EditingState

    def _select(self, *rows):
        from PySide6.QtCore import Qt
        self._click(rows[0], 0)
        for row in rows[1:]:
            self._click(row, 0, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self._selected_rows(), sorted(rows))

    def _open_genre_editor_by_click(self, row):
        from PySide6.QtWidgets import QLineEdit
        self._click(row, self.GENRE_COL)
        self.assertTrue(self._editing(), "Genre-Editor nicht geoeffnet")
        editor = self.table.findChild(QLineEdit)
        self.assertIsNotNone(editor)
        return editor

    def _key(self, widget, key):
        from PySide6.QtTest import QTest
        QTest.keyClick(widget, key)
        self.app.processEvents()
        self.app.processEvents()

    def _enter(self, row, text=None):
        """Zeile markieren, Genre-Editor per Klick oeffnen, optional Text
        setzen, Enter."""
        from PySide6.QtCore import Qt
        self._click(row, 0)
        editor = self._open_genre_editor_by_click(row)
        if text is not None:
            editor.setText(text)
        self._key(editor, Qt.Key.Key_Return)

    def _genre(self, row) -> str:
        return self.table.item(row, self.GENRE_COL).text()

    def _source(self, row) -> str:
        return self.table.item(row, self.SOURCE_COL).text()

    def _writes(self):
        """(Dateiname, Wert) aller dispatchten Genre-Writes."""
        return sorted(
            (os.path.basename(t._filepath), t._value)
            for t in self.pool.tasks if t._kind == "genre"
        )

    def _fp(self, idx) -> str:
        return str(self.page._file_paths[idx])

    # -- Tests ------------------------------------------------------------

    def test_enter_on_unverified_row_dispatches_one_confirm_write(self):
        self._enter(0)
        self.assertEqual(self._writes(), [("a.mp3", "House")])
        self.assertEqual(self.page._confirms_in_flight, {0})
        self.page._on_tag_written(0, True, "House", self._fp(0), "genre")
        self.assertEqual(self._source(0), "manual")
        self.assertEqual(self.page._confirms_in_flight, set())
        self.assertIn("Genre bestätigt: a.mp3 -> House", self.logged)

    def test_confirm_log_is_translated(self):
        from musicautomate.core import i18n
        self._enter(0)
        old = i18n.get_language()
        try:
            i18n.set_language("en")
            self.page._on_tag_written(0, True, "House", self._fp(0), "genre")
        finally:
            i18n.set_language(old)
        self.assertIn("Genre confirmed: a.mp3 -> House", self.logged)

    def test_enter_on_confirmed_row_writes_nothing(self):
        self._enter(2)
        self.assertEqual(self._writes(), [])
        self.assertEqual(self.logged, [])

    def test_changed_value_writes_exactly_once(self):
        self._enter(0, "Hardstyle")
        self.assertEqual(self._writes(), [("a.mp3", "Hardstyle")])

    def test_case_or_space_variant_writes_exactly_once(self):
        self.assertEqual((self._genre(0), self._source(0)), ("House", self.page.UNVERIFIED))
        self._enter(0, "house ")
        self.assertEqual(self._writes(), [("a.mp3", "House")])

    def test_second_enter_before_callback_writes_once(self):
        self._enter(0)
        self._enter(0)  # _click(0, 0) + erneut oeffnen, Rueckruf steht aus
        self.assertEqual(len(self._writes()), 1)

    def test_enter_while_previous_edit_in_flight_writes_once(self):
        self._enter(0, "Techno")  # Write 1, Rueckruf steht aus
        self._enter(0)            # unveraendert bestaetigt
        self.assertEqual(self._writes(), [("a.mp3", "Techno")])

    def test_lowercase_tag_is_confirmed_capitalized(self):
        self._repopulate([("x.mp3", "house", "X", None)])
        self._enter(0)
        self.assertEqual(self._writes(), [("x.mp3", "House")])
        self.assertEqual(self._genre(0), "House")

    def test_multi_select_confirms_matching_unverified_rows(self):
        from PySide6.QtCore import Qt
        self._select(0, 1, 2, 3)
        editor = self._open_genre_editor_by_click(0)
        self._key(editor, Qt.Key.Key_Return)
        self.assertEqual(self._writes(),
                         [("a.mp3", "House"), ("b.mp3", "House"), ("d.mp3", "House")])
        self.assertIn("Genre für 4 markierte Tracks gesetzt: House", self.logged)

    def test_locked_table_blocks_confirm(self):
        self.page._table_locked = True
        self.page._on_genre_committed(0, "House", False)
        self.assertEqual(self._writes(), [])

    def test_focus_loss_does_not_confirm(self):
        self._click(0, 0)
        self._open_genre_editor_by_click(0)
        self._click(1, 0)
        self.assertEqual(self._writes(), [])

    def test_placeholder_is_not_confirmed(self):
        self._repopulate([("e.mp3", "CONFLICT", "E", None)])
        self._enter(0)
        self.assertEqual(self._writes(), [])

    def test_pending_counter_survives_first_of_two_writes(self):
        fp = self.page._file_paths[0]
        self.page._save_genre(0, fp, "Techno")
        self.page._save_genre(0, fp, "Trance")
        self.page._on_tag_written(0, True, "Techno", str(fp), "genre")
        self.assertIn(0, self.page._genre_writes_pending)
        self.page._on_tag_written(0, True, "Trance", str(fp), "genre")
        self.assertNotIn(0, self.page._genre_writes_pending)

    def test_replaced_deferred_write_is_counted_once(self):
        # Waehrend eines Renames ersetzt der zweite Genre-Write den ersten
        # zurueckgestellten (ein einziger Rueckruf) — Zaehler bleibt bei 1.
        fp = self.page._file_paths[0]
        self.page._renames_in_flight.add(0)
        self.page._save_genre(0, fp, "Techno")
        self.page._save_genre(0, fp, "Trance")
        self.assertEqual(self.page._genre_writes_pending, {0: 1})


if __name__ == "__main__":
    unittest.main()
