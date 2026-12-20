"""Genre-Lauf mit Abstimmung und Vorschlaegen (15.12.2026).

Reihenfolge Library -> Beatport -> Spotify -> Einigkeit; nur ohne Einigkeit
das Klang-Modell, dann die Rangfolge. Gesetzt (mit Marker) wird nur bei
Einigkeit; sonst bleibt der Platzhalter im Genre-Tag und die Vorschlaege
stehen in MUSICAUTOMATE_GENRE_SUGGEST. Alles fuer MP3, WAV, AIFF und FLAC.

Lauf: python -X utf8 -m pytest tests/test_genre_lookup_vote.py -q -p no:cacheprovider
"""

from __future__ import annotations

import json
import math
import os
import struct
import tempfile
import threading
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

import mutagen.aiff
import mutagen.flac
import mutagen.id3
import mutagen.wave

from musicautomate.core.genre_detector import GenreDetector, GenreResult
from musicautomate.core.library_genres import ArtistGenres, LibraryTrack

SUGGEST = "MUSICAUTOMATE_GENRE_SUGGEST"
MARKER = "MUSICAUTOMATE_GENRE"
FORMATS = (".mp3", ".wav", ".aiff", ".flac")
OLD_NS = 1_000_000_000_000_000_000


# ---------------------------------------------------------------------------
# Dateien
# ---------------------------------------------------------------------------

def _ext80(x: int) -> bytes:
    e = int(math.floor(math.log2(x)))
    mant = int(x * (1 << (63 - e)))
    return struct.pack(">HQ", 16383 + e, mant)


def _blank(path: Path) -> None:
    ext = path.suffix.lower()
    if ext == ".mp3":
        path.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 413)
    elif ext == ".wav":
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * 8)
    elif ext == ".aiff":
        n, ch, bits, sr = 441, 2, 16, 44100
        comm = struct.pack(">hIh", ch, n, bits) + _ext80(sr)
        ssnd = struct.pack(">II", 0, 0) + b"\x00" * (n * ch * bits // 8)
        body = (b"AIFF" + b"COMM" + struct.pack(">I", len(comm)) + comm
                + b"SSND" + struct.pack(">I", len(ssnd)) + ssnd)
        path.write_bytes(b"FORM" + struct.pack(">I", len(body)) + body)
    else:
        packed = (44100 << 44) | (0 << 41) | (15 << 36) | 0
        info = (struct.pack(">HH", 4096, 4096) + b"\x00" * 6
                + packed.to_bytes(8, "big") + b"\x00" * 16)
        path.write_bytes(b"fLaC" + b"\x80" + (34).to_bytes(3, "big") + info)


def _id3_of(path: Path):
    ext = path.suffix.lower()
    if ext == ".mp3":
        try:
            return None, mutagen.id3.ID3(str(path))
        except mutagen.id3.ID3NoHeaderError:
            return None, mutagen.id3.ID3()
    audio = mutagen.wave.WAVE(str(path)) if ext == ".wav" else mutagen.aiff.AIFF(str(path))
    if audio.tags is None:
        audio.add_tags()
    return audio, audio.tags


def _track(folder: Path, name: str, genre: str | None = None, marker: str | None = None,
           suggest: dict | str | None = None) -> Path:
    """Datei mit Artist/Titel passend zum Namen (der Sync schreibt nichts),
    optional Genre, Marker und Vorschlags-Eintrag; alte mtime."""
    p = folder / name
    _blank(p)
    artist, title = p.stem.split(" - ", 1)
    raw_suggest = json.dumps(suggest) if isinstance(suggest, dict) else suggest
    if p.suffix.lower() == ".flac":
        audio = mutagen.flac.FLAC(str(p))
        audio["artist"] = artist
        audio["title"] = title
        if genre is not None:
            audio["genre"] = genre
        if marker is not None:
            audio[MARKER] = marker
        if raw_suggest is not None:
            audio[SUGGEST] = raw_suggest
        audio.save()
    else:
        audio, tags = _id3_of(p)
        tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=[artist])
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[title])
        if genre is not None:
            tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
        if marker is not None:
            tags.add(mutagen.id3.TXXX(encoding=3, desc=MARKER, text=[marker]))
        if raw_suggest is not None:
            tags.add(mutagen.id3.TXXX(encoding=3, desc=SUGGEST, text=[raw_suggest]))
        tags.update_to_v23()
        if audio is None:
            tags.save(str(p), v2_version=3)
        else:
            audio.save(v2_version=3)
    os.utime(p, ns=(OLD_NS, OLD_NS))
    return p


def _read(p: Path) -> tuple[str | None, str | None, str | None]:
    """(Genre, Marker, Vorschlags-Rohtext) direkt aus der Datei."""
    if p.suffix.lower() == ".flac":
        audio = mutagen.flac.FLAC(str(p))
        g = audio.get("genre")
        m = audio.get(MARKER)
        s = audio.get(SUGGEST)
        return (g[0] if g else None, m[0] if m else None, s[0] if s else None)
    _audio, tags = _id3_of(p)
    tcon = tags.get("TCON")
    m = tags.get("TXXX:" + MARKER)
    s = tags.get("TXXX:" + SUGGEST)
    return (str(tcon.text[0]) if tcon else None, str(m.text[0]) if m else None,
            str(s.text[0]) if s else None)


def _suggest(p: Path) -> dict | None:
    raw = _read(p)[2]
    return json.loads(raw) if raw else None


# ---------------------------------------------------------------------------
# Quellen-Attrappen
# ---------------------------------------------------------------------------

class FakeBeatport:
    """find_genre-Attrappe: Antwort je Titel; 'ERR' = Auth-/Netzfehler."""

    def __init__(self, answers=None, default=None):
        self.answers = dict(answers or {})
        self.default = default
        self.calls: list[tuple[str, str]] = []
        self.errored = False
        self._auth = types.SimpleNamespace(_login_failed=False)

    def find_genre(self, artist, title):
        self.calls.append((artist, title))
        value = self.answers.get(title, self.default)
        self.errored = value == "ERR"
        return None if value == "ERR" else value


class FakeSound:
    def __init__(self, probs=None, die=False):
        self.probs = probs or {}
        self.die = die
        self.calls: list[str] = []
        self.closed = 0
        self._dead = False

    @property
    def dead(self):
        return self._dead

    def predict(self, path, cancel_check=None):
        self.calls.append(path)
        if self.die:
            self._dead = True
            return None
        return dict(self.probs)

    def close(self):
        self.closed += 1


def _library(*rows) -> ArtistGenres:
    """rows: (Artist, Titel, Genre)."""
    return ArtistGenres.from_tracks(
        LibraryTrack(path=f"x/{i}.mp3", artist=a, title=t, genre=g) for i, (a, t, g) in enumerate(rows))


ANGERFIST_HARDCORE = [("Angerfist", f"Alt {i}", "Hardcore") for i in range(4)]


def _detector(*, beatport=None, library=None, spotify=None, sound=None, logs=None) -> GenreDetector:
    d = GenreDetector.bare(log=logs.append if logs is not None else None)
    d.request_delay = 0
    if beatport is not None:
        d.beatport_login = True
        d._bp = beatport
    if library is not None:
        d._lib, d._lib_ready = library, True
    if spotify is not None:
        d.spotify_client_id = "0123456789abcdef0123456789abcdef"
        d.spotify_client_secret = "0123456789abcdef0123456789abcdef"
        d.spotify_fallback = True
        d._search_spotify_genres = mock.Mock(side_effect=lambda a, t: list(spotify))
    if sound is not None:
        d.sound_enabled = True
        d._sound_reason, d._sound_reason_ready = None, True
        d._sound_client_factory = lambda: sound
    return d


class _Tmp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def each_format(self):
        for ext in FORMATS:
            with self.subTest(fmt=ext):
                yield ext


# ---------------------------------------------------------------------------
# Einigkeit setzt das Genre selbst
# ---------------------------------------------------------------------------

class EinigkeitTests(_Tmp):
    def test_beatport_und_library_setzen_mit_marker(self):
        for ext in self.each_format():
            p = _track(self.dir, "Angerfist - Raise" + ext)
            d = _detector(beatport=FakeBeatport(default="Hard Dance / Hardcore / Neo Rave"),
                          library=_library(*ANGERFIST_HARDCORE))
            r = d.detect(p)
            self.assertEqual((r.genre, r.source, r.confirmed), ("Hardcore", "beatport+library", True))
            self.assertEqual(r.suggestions, ())
            self.assertEqual(_read(p), ("Hardcore", "1:beatport+library:Hardcore", None))
            self.assertEqual(GenreDetector._read_genre_artist_tags(p), ("Hardcore", "Angerfist", "beatport+library"))

    def test_beatport_und_spotify_ohne_library(self):
        p = _track(self.dir, "Enfor - Halloween.mp3")
        d = _detector(beatport=FakeBeatport(default="Hard Techno"), spotify=["hard techno", "techno"])
        r = d.detect(p)
        self.assertEqual((r.genre, r.source, r.confirmed), ("Hard Techno", "beatport+spotify", True))
        self.assertEqual(_read(p)[1], "1:beatport+spotify:Hard Techno")

    def test_alle_drei_einig(self):
        p = _track(self.dir, "Angerfist - Raise.mp3")
        d = _detector(beatport=FakeBeatport(default="Hardcore"), library=_library(*ANGERFIST_HARDCORE),
                      spotify=["gabber"])
        self.assertEqual(d.detect(p).source, "beatport+library+spotify")

    def test_library_schreibweise_gewinnt(self):
        p = _track(self.dir, "Lexi - Drop.mp3")
        lib = _library(*[("Lexi", f"Alt {i}", "Techno Raw") for i in range(3)])
        d = _detector(beatport=FakeBeatport(default="Techno (Raw / Deep / Hypnotic)"), library=lib)
        r = d.detect(p)
        self.assertEqual((r.genre, r.source), ("Techno Raw", "beatport+library"))
        self.assertEqual(_read(p)[:2], ("Techno Raw", "1:beatport+library:Techno Raw"))

    def test_neue_quellen_sind_bestaetigte_quellen(self):
        for src in ("beatport+library", "beatport+spotify", "beatport+library+spotify"):
            self.assertIn(src, GenreDetector.CONFIRMED_SOURCES)
        for src in ("lastfm", "spotify_artist", "manual"):
            self.assertIn(src, GenreDetector.CONFIRMED_SOURCES)

    def test_klang_wird_bei_einigkeit_nicht_gestartet(self):
        p = _track(self.dir, "Angerfist - Raise.mp3")
        sound = FakeSound({"Hardcore": 0.9})
        made = []
        d = _detector(beatport=FakeBeatport(default="Hardcore"), library=_library(*ANGERFIST_HARDCORE),
                      sound=sound)
        d._sound_client_factory = lambda: made.append(1) or sound
        d.detect(p)
        self.assertEqual(made, [])
        self.assertEqual(sound.calls, [])


# ---------------------------------------------------------------------------
# Ohne Einigkeit: Platzhalter + Vorschlaege
# ---------------------------------------------------------------------------

class VorschlagTests(_Tmp):
    def test_library_widerspricht_vorschlaege_statt_setzen(self):
        for ext in self.each_format():
            p = _track(self.dir, "Angerfist - Raise" + ext)
            d = _detector(beatport=FakeBeatport(default="Hard Techno"), library=_library(*ANGERFIST_HARDCORE),
                          spotify=["hard techno"])
            r = d.detect(p)
            self.assertEqual(r.genre, "CONFLICT")
            self.assertFalse(r.confirmed)
            self.assertEqual(r.source, "suggest")
            self.assertEqual(set(r.suggestions), {"Hard Techno", "Hardcore"})
            genre, marker, _raw = _read(p)
            self.assertEqual((genre, marker), ("CONFLICT", None))
            self.assertEqual(_suggest(p), {"v": 1, "for": "CONFLICT", "alt": list(r.suggestions),
                                           "asked": ["beatport", "library", "spotify"]})
            self.assertEqual(GenreDetector.read_suggestions(p), r.suggestions)
            self.assertEqual(r.to_dict()["suggestions"], r.suggestions)

    def test_nur_spotify_und_library_einig_setzt_nicht(self):
        p = _track(self.dir, "Angerfist - Raise.mp3")
        d = _detector(beatport=FakeBeatport(default=None), library=_library(*ANGERFIST_HARDCORE),
                      spotify=["gabber"])
        r = d.detect(p)
        self.assertEqual((r.genre, r.confirmed), ("CONFLICT", False))
        self.assertEqual(r.suggestions[0], "Hardcore")

    def test_klang_nur_ohne_einigkeit_und_im_vorschlag(self):
        p = _track(self.dir, "Angerfist - Raise.mp3")
        sound = FakeSound({"Hard Dance": 0.95, "Hardcore": 0.05})
        d = _detector(beatport=FakeBeatport(default=None), sound=sound)
        r = d.detect(p)
        self.assertEqual(sound.calls, [str(p)])
        self.assertEqual(r.suggestions[0], "Hard Dance")
        self.assertEqual(_suggest(p)["asked"], ["beatport", "sound"])

    def test_hoechstens_drei_vorschlaege(self):
        p = _track(self.dir, "Angerfist - Raise.mp3")
        sound = FakeSound({"Hard Dance": 0.4, "Hardcore": 0.3, "Hardstyle": 0.2, "Trance": 0.1})
        r = _detector(beatport=FakeBeatport(default=None), sound=sound).detect(p)
        self.assertEqual(len(r.suggestions), 3)

    def test_keine_quelle_hat_etwas_brauchbares_gibt_unusual(self):
        for ext in self.each_format():
            p = _track(self.dir, "Nobody - Song" + ext)
            r = _detector(beatport=FakeBeatport(default=None), spotify=["german hip hop"]).detect(p)
            self.assertEqual((r.genre, r.suggestions, r.confirmed), ("UNUSUAL", (), False))
            self.assertEqual(_read(p)[:2], ("UNUSUAL", None))
            self.assertEqual(_suggest(p), {"v": 1, "for": "UNUSUAL", "alt": [], "asked": ["beatport", "spotify"]})

    def test_ohne_jede_quelle_wird_nichts_geschrieben(self):
        p = _track(self.dir, "Nobody - Song.mp3")
        before = p.read_bytes()
        r = _detector().detect(p)
        self.assertEqual((r.genre, r.source), ("Unknown", "none"))
        self.assertEqual(p.read_bytes(), before)


# ---------------------------------------------------------------------------
# Regel: echtes Genre aus dem Shop bleibt byteweise gleich
# ---------------------------------------------------------------------------

class EchtesGenreTests(_Tmp):
    def test_echtes_unbestaetigtes_genre_bleibt_byteweise(self):
        for ext in self.each_format():
            for genre in ("Hard Techno", "electronic", "Techno Peak"):
                with self.subTest(genre=genre):
                    p = _track(self.dir, f"Shop - Track {genre}{ext}", genre=genre)
                    before = p.read_bytes()
                    bp = FakeBeatport(default="Hardcore")
                    sound = FakeSound({"Hardcore": 1.0})
                    d = _detector(beatport=bp, library=_library(*ANGERFIST_HARDCORE), spotify=["gabber"],
                                  sound=sound)
                    r = d.detect(p)
                    self.assertEqual(p.read_bytes(), before)
                    self.assertEqual(p.stat().st_mtime_ns, OLD_NS)
                    self.assertEqual((r.genre, r.source, r.confirmed), (genre, "existing", False))
                    self.assertEqual(bp.calls, [])
                    self.assertEqual(sound.calls, [])
                    d._search_spotify_genres.assert_not_called()
                    p.unlink()

    def test_untaugliches_genre_bekommt_vorschlaege_tag_bleibt(self):
        for ext in self.each_format():
            p = _track(self.dir, "Angerfist - Raise" + ext, genre="Dance / Pop")
            d = _detector(beatport=FakeBeatport(default="Hardcore"), library=_library(*ANGERFIST_HARDCORE))
            r = d.detect(p)
            # Einigkeit setzt hier nichts: das Genre kam mit der Datei.
            self.assertEqual((r.genre, r.confirmed), ("Dance / Pop", False))
            self.assertEqual(r.suggestions[0], "Hardcore")
            genre, marker, _raw = _read(p)
            self.assertEqual((genre, marker), ("Dance / Pop", None))
            self.assertEqual(_suggest(p)["for"], "Dance / Pop")
            self.assertEqual(GenreDetector.read_suggestions(p), r.suggestions)

    def test_beatport_rohwert_im_tag_bleibt_stehen(self):
        # Frueher machte die Rename-Map daraus 'Techno Peak'; jetzt bleibt das
        # Genre der Datei, die Vorschlaege nennen das Genre der App.
        p = _track(self.dir, "Lexi - Drop.mp3", genre="Techno (Peak Time / Driving)")
        r = _detector(beatport=FakeBeatport(default="Techno (Peak Time / Driving)")).detect(p)
        self.assertEqual(_read(p)[0], "Techno (Peak Time / Driving)")
        self.assertEqual(r.suggestions, ("Techno Peak",))


# ---------------------------------------------------------------------------
# Regel: zweiter Lauf ohne neue Quelle fragt nichts ab
# ---------------------------------------------------------------------------

class ZweiterLaufTests(_Tmp):
    def test_zweiter_lauf_ohne_neue_quelle_ist_kostenlos(self):
        for ext in self.each_format():
            p = _track(self.dir, "Angerfist - Raise" + ext)
            _detector(beatport=FakeBeatport(default="Hard Techno"), library=_library(*ANGERFIST_HARDCORE)).detect(p)
            os.utime(p, ns=(OLD_NS, OLD_NS))
            before = p.read_bytes()
            bp = FakeBeatport(default="Hardcore")
            d = _detector(beatport=bp, library=_library(*ANGERFIST_HARDCORE))
            r = d.detect(p)
            self.assertEqual(bp.calls, [])
            self.assertEqual(p.read_bytes(), before)
            self.assertEqual(p.stat().st_mtime_ns, OLD_NS)
            self.assertEqual(r.genre, "CONFLICT")
            self.assertEqual(r.source, "suggest")
            self.assertEqual(set(r.suggestions), {"Hard Techno", "Hardcore"})
            self.assertFalse(d._queried)

    def test_datei_ohne_artist_kostet_beim_zweiten_lauf_nichts(self):
        p = self.dir / "OhneSchema.mp3"
        _blank(p)
        bp = FakeBeatport(default="Hardcore")
        r = _detector(beatport=bp, spotify=["gabber"]).detect(p)
        self.assertEqual(bp.calls, [])
        self.assertEqual(_suggest(p)["asked"], ["beatport", "spotify"])
        self.assertEqual(r.suggestions, ("Hardcore",))
        d = _detector(beatport=bp, spotify=["gabber"])
        d.detect(p)
        d._search_spotify_genres.assert_not_called()

    def test_unusual_ohne_neue_quelle_ebenso(self):
        p = _track(self.dir, "Nobody - Song.mp3")
        _detector(beatport=FakeBeatport(default=None)).detect(p)
        bp = FakeBeatport(default="Hardcore")
        r = _detector(beatport=bp).detect(p)
        self.assertEqual(bp.calls, [])
        self.assertEqual((r.genre, r.suggestions, r.source), ("UNUSUAL", (), "none"))

    def test_neue_quelle_fragt_erneut(self):
        p = _track(self.dir, "Angerfist - Raise.mp3")
        _detector(beatport=FakeBeatport(default="Hard Techno")).detect(p)
        bp = FakeBeatport(default="Hardcore")
        sound = FakeSound({"Hardcore": 0.8})
        r = _detector(beatport=bp, sound=sound).detect(p)
        self.assertEqual(len(bp.calls), 1)
        self.assertEqual(sound.calls, [str(p)])
        self.assertIn("sound", _suggest(p)["asked"])
        self.assertEqual(r.suggestions[0], "Hardcore")

    def test_beatport_faellt_aus_naechster_lauf_fragt_wieder(self):
        p = _track(self.dir, "Angerfist - Raise.mp3")
        d = _detector(beatport=FakeBeatport(default="ERR"), library=_library(*ANGERFIST_HARDCORE))
        r = d.detect(p)
        self.assertEqual(r.failed_sources, ("Beatport",))
        self.assertEqual(_suggest(p)["asked"], ["library"])
        self.assertIn("Abfrage unvollständig: Beatport", str(r))
        bp = FakeBeatport(default="Hardcore")
        r2 = _detector(beatport=bp, library=_library(*ANGERFIST_HARDCORE)).detect(p)
        self.assertEqual(len(bp.calls), 1)
        self.assertEqual((r2.genre, r2.source), ("Hardcore", "beatport+library"))
        self.assertEqual(_read(p), ("Hardcore", "1:beatport+library:Hardcore", None))

    def test_geaenderter_tag_macht_vorschlag_ungueltig(self):
        p = _track(self.dir, "A - B.mp3", genre="Hardstyle",
                   suggest={"v": 1, "for": "CONFLICT", "alt": ["Hardcore"], "asked": ["beatport"]})
        self.assertEqual(GenreDetector.read_suggestions(p), ())
        q = _track(self.dir, "A - C.mp3", genre="CONFLICT",
                   suggest={"v": 1, "for": "CONFLICT", "alt": ["Hardcore"], "asked": ["beatport"]})
        self.assertEqual(GenreDetector.read_suggestions(q), ("Hardcore",))
        for raw in ("kaputt", json.dumps({"v": 2, "for": "CONFLICT", "alt": ["X"], "asked": []}),
                    json.dumps({"v": 1, "for": "CONFLICT", "alt": "X", "asked": []})):
            with self.subTest(raw=raw):
                r = _track(self.dir, "A - D.mp3", genre="CONFLICT", suggest=raw)
                self.assertEqual(GenreDetector.read_suggestions(r), ())
                r.unlink()

    def test_bestaetigen_und_leeren_entfernen_den_vorschlag(self):
        for ext in self.each_format():
            entry = {"v": 1, "for": "CONFLICT", "alt": ["Hardcore"], "asked": ["beatport"]}
            p = _track(self.dir, "A - B" + ext, genre="CONFLICT", suggest=entry)
            self.assertTrue(GenreDetector.bare()._write_genre_tag(p, "Hardcore", source="manual"))
            self.assertEqual(_read(p), ("Hardcore", "1:manual:Hardcore", None))
            q = _track(self.dir, "A - C" + ext, genre="CONFLICT", suggest=entry)
            self.assertTrue(GenreDetector.bare()._write_genre_tag(q, ""))
            self.assertEqual(_read(q), (None, None, None))
            # Nur ein Vorschlag, kein Genre: Leeren raeumt ihn trotzdem weg.
            s = _track(self.dir, "A - D" + ext, suggest=entry)
            self.assertTrue(GenreDetector.bare()._write_genre_tag(s, ""))
            self.assertEqual(_read(s), (None, None, None))

    def test_zwei_pcs_mit_je_eigener_quelle_fragen_nicht_im_wechsel(self):
        # PC A: Beatport ohne Klang, PC B: Klang ohne Beatport (Cloud-Laufwerk).
        p = _track(self.dir, "Angerfist - Raise.mp3")
        bp = FakeBeatport(default="Hard Techno")
        sound = FakeSound({"Hard Dance": 0.9})

        def pc_a():
            return _detector(beatport=bp, library=_library(*ANGERFIST_HARDCORE))

        def pc_b():
            return _detector(library=_library(*ANGERFIST_HARDCORE), sound=sound)

        pc_a().detect(p)
        pc_b().detect(p)
        self.assertEqual(_suggest(p)["asked"], ["beatport", "library", "sound"])
        os.utime(p, ns=(OLD_NS, OLD_NS))
        before = p.read_bytes()
        calls = (len(bp.calls), len(sound.calls))
        for pc in (pc_a, pc_b, pc_a):
            r = pc().detect(p)
            self.assertEqual(r.genre, "CONFLICT")
        self.assertEqual((len(bp.calls), len(sound.calls)), calls)
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual(p.stat().st_mtime_ns, OLD_NS)

    def test_ausgefallene_eigene_quelle_wird_nachgeholt(self):
        # Beatport antwortete frueher, faellt im naechsten Lauf aus: der dritte
        # fragt sie wieder, sonst bliebe die Datei fuer immer ohne Einigung.
        for login_failed in (False, True):
            with self.subTest(login_failed=login_failed):
                p = _track(self.dir, "Angerfist - Raise.mp3")
                _detector(beatport=FakeBeatport(default="Hard Dance / Hardcore / Neo Rave")).detect(p)
                self.assertEqual(_suggest(p)["asked"], ["beatport"])
                broken = FakeBeatport(default="ERR")
                broken._auth._login_failed = login_failed
                _detector(beatport=broken, library=_library(*ANGERFIST_HARDCORE)).detect(p)
                self.assertEqual(_suggest(p)["asked"], ["library"])
                r = _detector(beatport=FakeBeatport(default="Hard Dance / Hardcore / Neo Rave"),
                              library=_library(*ANGERFIST_HARDCORE)).detect(p)
                self.assertEqual((r.genre, r.confirmed), ("Hardcore", True))

    def test_anderer_platzhalter_uebernimmt_alte_quellen_nicht(self):
        # Der alte Eintrag gehoerte zu UNUSUAL; der neue Vorschlag (CONFLICT)
        # nennt nur die Quellen, die ihn ergeben haben.
        p = _track(self.dir, "Angerfist - Raise.mp3", genre="UNUSUAL",
                   suggest={"v": 1, "for": "UNUSUAL", "alt": [], "asked": ["beatport", "spotify"]})
        _detector(library=_library(*ANGERFIST_HARDCORE), sound=FakeSound({"Hardcore": 0.9})).detect(p)
        self.assertEqual(_suggest(p)["for"], "CONFLICT")
        self.assertEqual(_suggest(p)["asked"], ["library", "sound"])


# ---------------------------------------------------------------------------
# Artist oder Titel korrigiert: alter Vorschlag gilt nicht mehr
# ---------------------------------------------------------------------------

UNUSUAL_ENTRY = {"v": 1, "for": "UNUSUAL", "alt": [], "asked": ["beatport"]}


class KorrekturTests(_Tmp):
    def test_umbenannt_von_hand_fragt_mit_neuem_artist(self):
        for ext in self.each_format():
            old = _track(self.dir, "Wrng - Track" + ext, genre="UNUSUAL", suggest=UNUSUAL_ENTRY)
            p = old.rename(self.dir / ("Right - Track" + ext))
            bp = FakeBeatport(default="Hardcore")
            r = _detector(beatport=bp).detect(p)
            self.assertEqual(bp.calls, [("Right", "Track")])
            self.assertEqual((r.genre, r.suggestions), ("CONFLICT", ("Hardcore",)))
            # Zweiter Lauf: nichts mehr zu fragen, nichts zu schreiben.
            os.utime(p, ns=(OLD_NS, OLD_NS))
            before = p.read_bytes()
            bp2 = FakeBeatport(default="Hardcore")
            r2 = _detector(beatport=bp2).detect(p)
            self.assertEqual(bp2.calls, [])
            self.assertEqual(p.read_bytes(), before)
            self.assertEqual(p.stat().st_mtime_ns, OLD_NS)
            self.assertEqual(r2.suggestions, ("Hardcore",))
            p.unlink()

    def test_artist_geschrieben_entfernt_vorschlag_platzhalter_bleibt(self):
        for ext in self.each_format():
            p = _track(self.dir, "Wrng - Track" + ext, genre="UNUSUAL", suggest=UNUSUAL_ENTRY)
            self.assertTrue(GenreDetector.bare()._write_artist_tag(p, "Right"))
            self.assertEqual(_read(p), ("UNUSUAL", None, None))
            self.assertEqual(GenreDetector.bare()._read_artist_title_tags(p), ("Right", "Track"))
            p.unlink()

    def test_gleicher_artist_laesst_vorschlag_stehen(self):
        for ext in self.each_format():
            p = _track(self.dir, "Same - Track" + ext, genre="UNUSUAL", suggest=UNUSUAL_ENTRY)
            self.assertTrue(GenreDetector.bare()._write_artist_tag(p, "Same"))
            self.assertEqual(_suggest(p), UNUSUAL_ENTRY)
            p.unlink()

    def test_artist_wie_bei_der_abfrage_laesst_vorschlag_stehen(self):
        # Ohne Titel-Tag fragte der Lauf mit dem Artist aus dem Dateinamen.
        p = self.dir / "Same - Track.mp3"
        _blank(p)
        GenreDetector.bare()._write_genre_tag(p, "UNUSUAL", suggest=UNUSUAL_ENTRY)
        self.assertTrue(GenreDetector.bare()._write_artist_tag(p, "Same"))
        self.assertEqual(_suggest(p), UNUSUAL_ENTRY)
        # Ohne Schema und ohne Artist wurde ohne Artist gefragt.
        q = self.dir / "OhneSchema.mp3"
        _blank(q)
        tags = mutagen.id3.ID3()
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=["OhneSchema"])
        tags.save(str(q), v2_version=3)
        GenreDetector.bare()._write_genre_tag(q, "UNUSUAL", suggest=UNUSUAL_ENTRY)
        self.assertTrue(GenreDetector.bare()._write_artist_tag(q, "Neu"))
        self.assertIsNone(_suggest(q))

    def test_nur_versionswechsel_laesst_vorschlag_stehen(self):
        p = _track(self.dir, "Same - Track.mp3", genre="UNUSUAL", suggest=UNUSUAL_ENTRY)
        tags = mutagen.id3.ID3(str(p))
        tags.save(str(p), v2_version=4)
        self.assertTrue(GenreDetector.bare()._sync_tags_from_filename(p))
        self.assertEqual(mutagen.id3.ID3(str(p)).version[:2], (2, 3))
        self.assertEqual(_suggest(p), UNUSUAL_ENTRY)


# ---------------------------------------------------------------------------
# Vorschlag schreiben laesst den Genre-Tag und die ID3-Version
# ---------------------------------------------------------------------------

class VorschlagSchreibenTests(_Tmp):
    def _v24(self, name: str) -> Path:
        p = self.dir / name
        _blank(p)
        audio, tags = _id3_of(p)
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=["Dance / Pop", "House"])
        if audio is None:
            tags.save(str(p), v2_version=4)
        else:
            audio.save(v2_version=4)
        os.utime(p, ns=(OLD_NS, OLD_NS))
        return p

    def test_v24_mehrwertiges_genre_bleibt(self):
        for ext in (".mp3", ".wav", ".aiff"):
            with self.subTest(fmt=ext):
                p = self._v24("OhneSchema" + ext)
                r = _detector(spotify=["gabber"]).detect(p)
                self.assertEqual(r.suggestions, ("Hardcore",))
                _audio, tags = _id3_of(p)
                self.assertEqual(list(tags["TCON"].text), ["Dance / Pop", "House"])
                self.assertEqual(tags.version[:2], (2, 4))
                self.assertEqual(_suggest(p)["for"], "Dance / Pop")
                os.utime(p, ns=(OLD_NS, OLD_NS))
                before = p.read_bytes()
                d = _detector(spotify=["gabber"])
                d.detect(p)
                d._search_spotify_genres.assert_not_called()
                self.assertEqual(p.read_bytes(), before)
                p.unlink()

    def test_v23_bleibt_v23(self):
        for ext in (".mp3", ".wav", ".aiff"):
            with self.subTest(fmt=ext):
                p = _track(self.dir, "Angerfist - Raise" + ext, genre="Dance / Pop")
                _detector(spotify=["gabber"]).detect(p)
                self.assertEqual(_suggest(p)["alt"], ["Hardcore"])
                self.assertEqual(_id3_of(p)[1].version[:2], (2, 3))
                p.unlink()

    def test_ohne_id3_wird_v23_angelegt(self):
        p = self.dir / "OhneSchema.mp3"
        _blank(p)
        GenreDetector.bare()._write_suggest_tag(p, {"v": 1, "for": None, "alt": ["Hardcore"], "asked": []})
        self.assertEqual(mutagen.id3.ID3(str(p)).version[:2], (2, 3))

    def test_genre_nicht_schreibbar_zeigt_vorschlag(self):
        p = _track(self.dir, "Angerfist - Raise.mp3", genre="CONFLICT")
        d = _detector(beatport=FakeBeatport(default="Hardcore"), library=_library(*ANGERFIST_HARDCORE))
        with mock.patch.object(d, "_write_genre_tag", return_value=False):
            r = d.detect(p)
        self.assertEqual((r.genre, r.source, r.confirmed), ("CONFLICT", "suggest", False))
        self.assertEqual(r.suggestions, ("Hardcore",))


# ---------------------------------------------------------------------------
# Randfaelle der Quellen
# ---------------------------------------------------------------------------

class QuellenRandfallTests(_Tmp):
    def test_kein_beatport_login_eine_logzeile_keine_selbstsetzung(self):
        logs: list[str] = []
        d = _detector(library=_library(*ANGERFIST_HARDCORE), spotify=["gabber"], logs=logs)
        d.beatport_login = False
        for name in ("Angerfist - Raise.mp3", "Angerfist - Zwei.mp3"):
            r = d.detect(_track(self.dir, name))
            self.assertEqual((r.genre, r.confirmed), ("CONFLICT", False))
            self.assertEqual(r.suggestions[0], "Hardcore")
            self.assertEqual(r.failed_sources, ())
        self.assertEqual(len([line for line in logs if "Beatport" in line]), 1)

    def test_spotify_mit_platzhaltern_gilt_nicht_als_gestoert(self):
        from musicautomate.core.config import DEFAULTS
        logs: list[str] = []
        d = _detector(beatport=FakeBeatport(default=None), logs=logs)
        d.spotify_fallback = True
        d.spotify_client_id = DEFAULTS["spotify_client_id"]
        d.spotify_client_secret = DEFAULTS["spotify_client_secret"]
        for name in ("Nobody - Eins.mp3", "Nobody - Zwei.mp3"):
            r = d.detect(_track(self.dir, name))
            self.assertEqual(r.failed_sources, ())
            self.assertNotIn("Spotify", str(r))
        self.assertEqual([line for line in logs if "Spotify" in line], [])

    def test_login_gescheitert_schaltet_beatport_ab(self):
        logs: list[str] = []
        bp = FakeBeatport(default="ERR")
        bp._auth._login_failed = True
        d = _detector(beatport=bp, logs=logs)
        d.detect(_track(self.dir, "A - Eins.mp3"))
        d.detect(_track(self.dir, "A - Zwei.mp3"))
        self.assertEqual(len(bp.calls), 1)
        self.assertEqual(len([line for line in logs if "deaktiviert" in line]), 1)

    def test_klang_stirbt_rest_ohne_klang_eine_logzeile(self):
        logs: list[str] = []
        sound = FakeSound(die=True)
        d = _detector(beatport=FakeBeatport(default="Hardcore"), sound=sound, logs=logs)
        r1 = d.detect(_track(self.dir, "A - Eins.mp3"))
        r2 = d.detect(_track(self.dir, "A - Zwei.mp3"))
        self.assertEqual(len(sound.calls), 1)
        self.assertEqual(r1.failed_sources, ("Klang-Modell",))
        self.assertEqual(r2.failed_sources, ("Klang-Modell",))
        self.assertEqual(r1.suggestions, ("Hardcore",))
        self.assertNotIn("sound", _suggest(r1.filepath)["asked"])

    def test_klang_client_startet_erst_bei_bedarf_und_schliesst(self):
        sound = FakeSound({"Hardcore": 0.7})
        made = []
        d = _detector(beatport=FakeBeatport(default=None), sound=sound)
        d._sound_client_factory = lambda: made.append(1) or sound
        self.assertEqual(made, [])
        d.detect(_track(self.dir, "A - Eins.mp3"))
        d.detect(_track(self.dir, "A - Zwei.mp3"))
        self.assertEqual(made, [1])
        d.close()
        d.close()
        self.assertEqual(sound.closed, 1)

    def test_sperre_meldet_beginn_und_ende(self):
        events: list[str] = []
        sound = FakeSound({"Hardcore": 0.7})
        d = _detector(beatport=FakeBeatport(default=None), sound=sound)
        d.sound_gate = lambda: events.append("gate") or None
        d.sound_release = lambda: events.append("release")
        d.detect(_track(self.dir, "A - Eins.mp3"))
        d.detect(_track(self.dir, "A - Zwei.mp3"))
        self.assertEqual(events, ["gate"])
        d.close()
        self.assertEqual(events, ["gate", "release"])

    def test_sperre_lehnt_ab_kein_klangprozess(self):
        logs: list[str] = []
        made = []
        events: list[str] = []
        d = _detector(beatport=FakeBeatport(default=None), sound=FakeSound({"Hardcore": 1.0}), logs=logs)
        d._sound_client_factory = lambda: made.append(1)
        d.sound_gate = lambda: "installation"
        d.sound_release = lambda: events.append("release")
        r = d.detect(_track(self.dir, "A - Eins.mp3"))
        d.detect(_track(self.dir, "A - Zwei.mp3"))
        d.close()
        self.assertEqual(made, [])
        self.assertEqual(events, [])
        self.assertNotIn("sound", _suggest(r.filepath)["asked"])
        self.assertEqual(len([line for line in logs if "Klang-Modell" in line]), 1)

    def test_klang_nicht_verfuegbar_ohne_modell(self):
        d = _detector(beatport=FakeBeatport(default=None))
        d.sound_enabled = True
        d._sound_store = mock.Mock()
        with mock.patch("musicautomate.core.genre_sound_client.unavailable_reason", return_value="kein_modell") as ur:
            r = d.detect(_track(self.dir, "A - Eins.mp3"))
            d.detect(_track(self.dir, "A - Zwei.mp3"))
        self.assertEqual(ur.call_count, 1)
        self.assertEqual(r.failed_sources, ())

    def test_bestaetigter_track_bleibt_ohne_abfrage(self):
        p = _track(self.dir, "A - B.mp3", genre="Hardcore", marker="1:beatport+spotify:Hardcore")
        bp = FakeBeatport(default="Trance")
        r = _detector(beatport=bp).detect(p)
        self.assertEqual((r.genre, r.source, r.confirmed), ("Hardcore", "beatport+spotify", True))
        self.assertEqual(bp.calls, [])

    def test_ergebnis_text_nennt_vorschlaege(self):
        r = GenreResult(filepath=Path("x.mp3"), genre="CONFLICT", all_genres=["A", "B"], source="suggest",
                        suggestions=("A", "B"))
        self.assertIn("A, B", str(r))


class DetectDirectoryTests(_Tmp):
    def test_keine_pause_ohne_abfrage(self):
        for i in range(3):
            _track(self.dir, f"Angerfist - T{i}.mp3", genre="Hardcore")
        d = _detector()
        d.request_delay = 5
        with mock.patch("musicautomate.core.genre_detector.time.sleep") as sleep:
            d.detect_directory(self.dir, recursive=False)
        sleep.assert_not_called()

    def test_pause_nach_abfrage(self):
        _track(self.dir, "Angerfist - T.mp3")
        d = _detector(beatport=FakeBeatport(default=None))
        d.request_delay = 0.25
        with mock.patch("musicautomate.core.genre_detector.time.sleep") as sleep:
            d.detect_directory(self.dir, recursive=False)
        sleep.assert_called_once_with(0.25)


# ---------------------------------------------------------------------------
# GenreWorker: Klang-Nutzung per Signal an den Dienst, Ende immer mit close
# ---------------------------------------------------------------------------

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QApplication
    _QT = True
except Exception:  # pragma: no cover
    _QT = False


@unittest.skipUnless(_QT, "PySide6 fehlt")
class GenreWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # QApplication statt QCoreApplication: spaetere Widget-Tests derselben
        # Sitzung braeuchten sonst eine, die es dann nicht mehr geben kann.
        cls.app = QApplication.instance() or QApplication([])

    def _service(self, blocker=None):
        main = threading.get_ident()

        class Service(QObject):
            def __init__(self):
                super().__init__()
                self.events: list[str] = []
                self.threads: set[int] = set()

            def worker_started(self):
                self.threads.add(threading.get_ident())
                self.events.append("start")

            def worker_finished(self):
                self.threads.add(threading.get_ident())
                self.events.append("end")

            def sound_blocker(self):
                self.threads.add(threading.get_ident())
                return blocker

        svc = Service()
        svc.main = main
        return svc

    def _run(self, worker):
        worker.start()
        for _ in range(500):
            self.app.processEvents()
            if worker.wait(10):
                break
        for _ in range(20):
            self.app.processEvents()

    def _fake_detector(self, behaviour):
        made = []

        class Det:
            aborted = False

            def __init__(self, log=None):
                self.sound_gate = None
                self.sound_release = None
                self.closed = 0
                made.append(self)

            def detect_directory(self, directory, progress_cb=None, cancel_check=None):
                return behaviour(self)

            def close(self):
                self.closed += 1
                if self.sound_release is not None:
                    self.sound_release()

        return Det, made

    def test_klangnutzung_wird_im_gui_thread_gemeldet(self):
        from musicautomate.gui.widgets import workers
        svc = self._service()
        granted = []

        def behaviour(det):
            granted.append(det.sound_gate())
            return []

        Det, made = self._fake_detector(behaviour)
        with mock.patch("musicautomate.core.genre_detector.GenreDetector", Det):
            w = workers.GenreWorker("dir", sound_service=svc)
            self._run(w)
        self.assertEqual(granted, [None])
        self.assertEqual(svc.events, ["start", "end"])
        self.assertEqual(svc.threads, {svc.main})
        self.assertEqual(made[0].closed, 1)

    def test_blockade_meldet_ende_sofort(self):
        from musicautomate.gui.widgets import workers
        svc = self._service(blocker="installation")
        granted = []

        def behaviour(det):
            granted.append(det.sound_gate())
            return []

        Det, made = self._fake_detector(behaviour)
        with mock.patch("musicautomate.core.genre_detector.GenreDetector", Det):
            self._run(workers.GenreWorker("dir", sound_service=svc))
        self.assertEqual(granted, ["installation"])
        self.assertEqual(svc.events, ["start", "end"])

    def test_ausnahme_schliesst_trotzdem(self):
        from musicautomate.gui.widgets import workers
        svc = self._service()

        def behaviour(det):
            det.sound_gate()
            raise RuntimeError("kaputt")

        Det, made = self._fake_detector(behaviour)
        errors = []
        with mock.patch("musicautomate.core.genre_detector.GenreDetector", Det):
            w = workers.GenreWorker("dir", sound_service=svc)
            w.error.connect(errors.append)
            self._run(w)
        self.assertEqual(made[0].closed, 1)
        self.assertEqual(svc.events, ["start", "end"])
        self.assertTrue(errors)

    def test_ohne_dienst_keine_sperre(self):
        from musicautomate.gui.widgets import workers
        seen = []

        def behaviour(det):
            seen.append(det.sound_gate)
            return []

        Det, made = self._fake_detector(behaviour)
        with mock.patch("musicautomate.core.genre_detector.GenreDetector", Det):
            result = workers.GenreWorker("dir")._do_work()
        self.assertEqual(seen, [None])
        self.assertEqual(result["total"], 0)
        self.assertEqual(made[0].closed, 1)



@unittest.skipUnless(_QT, "PySide6 fehlt")
class GenreSettingsTests(unittest.TestCase):
    """Einstellungen > Genre-Erkennung: Last.fm weg, "Spotify abfragen",
    Klang-Modell-Haekchen und der Knopf zum Assistenten."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import pathlib
        from musicautomate.core import config as config_mod
        from musicautomate.core import i18n
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(tmp.name) / "config.json"),
                  mock.patch.object(config_mod.Config, "_instance", None),
                  mock.patch.object(config_mod.Config, "_data", {}),
                  mock.patch.object(i18n, "_current_language", "de")):
            p.start()
            self.addCleanup(p.stop)
        from musicautomate.gui.pages.settings_page import SettingsPage
        self.page = SettingsPage()
        self.addCleanup(self._dispose)

    def _dispose(self):
        self.page._search.close_popup()
        self.page.stop_workers()
        self.page.deleteLater()
        QApplication.processEvents()

    def test_lastfm_ist_weg(self):
        from PySide6.QtWidgets import QGroupBox
        titles = [g.property("group_source") for g in self.page.findChildren(QGroupBox)]
        self.assertNotIn("Last.fm API", titles)
        self.assertIn("Genre-Erkennung", titles)
        self.assertNotIn("lastfm_api_key", self.page._inputs)
        self.assertNotIn("genre_lastfm_min_tags", self.page._inputs)

    def test_spotify_abfragen_und_klang_haekchen_speichern(self):
        from musicautomate.core.config import Config
        self.assertEqual(self.page._inputs["genre_spotify_fallback"].text(), "Spotify abfragen")
        box = self.page._inputs["genre_sound_enabled"]
        self.assertEqual(box.text(), "Klang-Modell für Vorschläge nutzen")
        self.assertFalse(box.isChecked())
        box.setChecked(True)
        self.assertIs(Config().get("genre_sound_enabled"), True)

    def test_knopf_fordert_den_assistenten_an(self):
        from PySide6.QtWidgets import QPushButton
        got = []
        self.page.genre_setup_requested.connect(got.append)
        btn = self.page.findChild(QPushButton, "genreSetupBtn")
        self.assertEqual(btn.text(), "Klang-Modell einrichten …")
        btn.click()
        self.assertEqual(got, [""])
        keys = [h.key for h in __import__("musicautomate.core.settings_search", fromlist=["search"]).search(
            "klang modell einrichten", self.page._search.entries())]
        self.assertEqual(keys[0], "genre_setup")


if __name__ == "__main__":
    unittest.main()
