"""MP3Gain: 'Bereits analysiert' muss mit der Datei reisen, nicht nur im
lokalen Analyse-Gedaechtnis liegen.

Bug 13.10.2026: Die Tracks lagen auf einem geteilten Laufwerk (z. B. ein Cloud-Laufwerk)
und wurden von mehreren Rechnern aus verarbeitet. Das Gedaechtnis
{abspath: size:mtime} lebt aber in %APPDATA% jedes Rechners. Auf dem anderen PC normalisierte Tracks
(die meisten trugen MP3GAIN_UNDO) zeigte dieser PC als "Ausstehend", jagte sie
erneut durch mp3gain und meldete "Keine Änderung" — obwohl sie dort als
"Bereits analysiert" markiert waren.

Fix: MusicAutomate schreibt nach jedem erfolgreichen Lauf einen eigenen
APEv2-Marker NEBEN mp3gains Tags (MUSICAUTOMATE_MP3GAIN = Version + aktueller
MP3GAIN_UNDO-Stand). scan()/process()/gain_applied() erkennen ihn ohne
lokales Gedaechtnis; aendert ein fremder mp3gain-Lauf den Gain, passt der
UNDO-Stand nicht mehr und der Track wird erneut analysiert. mp3gain-Tags
OHNE Marker bleiben bewusst "nicht analysiert" (fremder Lauf auf ein anderes
Ziel, siehe gain_applied).

Lauf: python -m pytest tests/test_mp3gain_analyzed_marker.py -q
"""

import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from mutagen.apev2 import APEv2, APENoHeaderError

from musicautomate.core import mp3gain as mp3gain_mod
from musicautomate.core.mp3gain import MP3Gain


def _ape(path: str) -> dict:
    try:
        return {k: str(v) for k, v in APEv2(path).items()}
    except APENoHeaderError:
        return {}


def _write_ape(path: str, **items):
    try:
        tags = APEv2(path)
    except APENoHeaderError:
        tags = APEv2()
    for k, v in items.items():
        tags[k] = v
    tags.save(path)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = os.path.join(self._tmp.name, "newTracks")
        os.makedirs(self.dir)
        self.index_file = pathlib.Path(self._tmp.name) / "mp3gain_analyzed.json"
        p = mock.patch.object(mp3gain_mod, "MP3GAIN_ANALYZED_FILE", self.index_file)
        p.start()
        self.addCleanup(p.stop)
        # Messwert-Store (01.11.2026) ebenfalls in den Temp-Ordner — sonst
        # schriebe process() in die echte %APPDATA%-Datei.
        p2 = mock.patch.object(mp3gain_mod, "MP3GAIN_RESULTS_FILE",
                               pathlib.Path(self._tmp.name) / "mp3gain_results.json")
        p2.start()
        self.addCleanup(p2.stop)
        self.path = os.path.join(self.dir, "Artist - Track.mp3")
        with open(self.path, "wb") as f:
            f.write(b"\xff\xfb\x90\x00" * 2048)
        self.logged = []
        self.runs = []

    def _gainer(self, status="ok", undo="+001,+001,N", write_tags=True):
        """MP3Gain mit nachgestelltem mp3gain.exe: schreibt dessen APE-Tags
        (MP3GAIN_MINMAX immer, MP3GAIN_UNDO bei Gain) und liefert status.
        write_tags=False: Tags liegen schon (Test patcht APEv2.save)."""
        g = MP3Gain(log=self.logged.append)
        g.is_available = lambda: True

        def fake_run(filepath):
            self.runs.append(filepath)
            items = {"MP3GAIN_MINMAX": "116,191", "REPLAYGAIN_TRACK_GAIN": "-3.0 dB"}
            if status == "ok":
                items["MP3GAIN_UNDO"] = undo
            if write_tags:
                _write_ape(filepath, **items)
            r = {"filepath": filepath, "filename": os.path.basename(filepath), "status": status,
                 "applied_db": -1.5 if status == "ok" else 0.0, "before_db": 100.0, "after_db": 98.5}
            return r

        g._run_mp3gain = fake_run
        return g

    def _entry(self):
        return {"filepath": self.path, "filename": os.path.basename(self.path)}

    def _other_pc(self):
        """Lokales Gedaechtnis weg = anderer Rechner mit derselben Cloud-Datei."""
        if self.index_file.exists():
            self.index_file.unlink()


class TestMarkerTravelsWithFile(_Base):
    def test_run_writes_marker_next_to_mp3gain_tags(self):
        result = self._gainer("ok").process([self._entry()])
        self.assertEqual(result["processed"], 1)
        tags = _ape(self.path)
        self.assertIn("MP3GAIN_UNDO", tags, "mp3gain-Tags bleiben")
        self.assertIn(MP3Gain.MARKER_KEY, tags, "eigener Marker fehlt")
        self.assertIn("+001,+001,N", tags[MP3Gain.MARKER_KEY], "Marker nennt den UNDO-Stand")
        # Gedaechtnis-Fingerprint stammt von NACH dem Marker-Schreiben
        index = json.loads(self.index_file.read_text(encoding="utf-8"))
        self.assertEqual(index.get(os.path.abspath(self.path)), MP3Gain._fingerprint(self.path))

    def test_other_pc_sees_already_analyzed_and_skips_mp3gain(self):
        self._gainer("ok").process([self._entry()])
        self._other_pc()
        scanned = MP3Gain(log=self.logged.append).scan(self.dir)
        self.assertEqual([e["analyzed"] for e in scanned], [True], "Marker muss ohne Gedaechtnis reichen")
        self.runs.clear()
        result = self._gainer("ok").process([self._entry()])
        self.assertEqual(result["already"], 1)
        self.assertEqual(result["results"][0]["status"], "already")
        self.assertEqual(self.runs, [], "mp3gain darf nicht erneut laufen")
        # und der lokale Speicher kennt den Track jetzt (schneller Pfad beim naechsten Scan)
        index = json.loads(self.index_file.read_text(encoding="utf-8"))
        self.assertIn(os.path.abspath(self.path), index)

    def test_keine_aenderung_also_writes_marker(self):
        self._gainer("skipped").process([self._entry()])
        self._other_pc()
        self.assertTrue(MP3Gain._is_analyzed(self.path, {}))
        self.assertTrue(MP3Gain.gain_applied(self.path, {}), "Export-Kriterium ohne Gedaechtnis")

    def test_foreign_mp3gain_tags_without_marker_are_pending(self):
        # fremder mp3gain-Lauf (z.B. Download bringt Tags mit) -> weiterhin "Ausstehend"
        _write_ape(self.path, MP3GAIN_MINMAX="116,191", MP3GAIN_UNDO="+002,+002,N")
        self.assertFalse(MP3Gain._is_analyzed(self.path, {}))
        self.assertFalse(MP3Gain.gain_applied(self.path, {}))
        scanned = MP3Gain(log=self.logged.append).scan(self.dir)
        self.assertEqual([e["analyzed"] for e in scanned], [False])

    def test_marker_is_stale_after_foreign_gain_change(self):
        self._gainer("ok", undo="+001,+001,N").process([self._entry()])
        self._other_pc()
        # fremder mp3gain-Lauf aendert den Gain -> UNDO-Stand passt nicht mehr
        _write_ape(self.path, MP3GAIN_UNDO="+003,+003,N")
        self.assertFalse(MP3Gain._is_analyzed(self.path, {}))
        self.assertFalse(MP3Gain.gain_applied(self.path, {}))

    def test_tag_edit_after_run_keeps_marker_valid(self):
        # Genre/Cover-Modul schreibt ID3 -> size/mtime aendern sich, Marker bleibt
        self._gainer("ok").process([self._entry()])
        with open(self.path, "r+b") as f:
            f.seek(0); f.write(b"ID3\x03\x00\x00\x00\x00\x00\x00")
        os.utime(self.path, (1, 1))
        index = MP3Gain._load_analyzed()
        self.assertNotEqual(index.get(os.path.abspath(self.path)), MP3Gain._fingerprint(self.path),
                            "Fingerprint ist nach dem Tag-Edit veraltet")
        self.assertTrue(MP3Gain._is_analyzed(self.path, index), "Marker ueberlebt Tag-Edits (veraltetes Gedaechtnis)")
        self.assertTrue(MP3Gain._is_analyzed(self.path, {}), "Marker ueberlebt Tag-Edits (kein Gedaechtnis)")

    def test_marker_write_failure_still_remembers_locally(self):
        # mp3gain selbst hat geschrieben (Tags liegen), nur der Marker-Save scheitert
        _write_ape(self.path, MP3GAIN_MINMAX="116,191", MP3GAIN_UNDO="+001,+001,N")
        g = self._gainer("ok", write_tags=False)
        with mock.patch.object(APEv2, "save", side_effect=OSError("Laufwerk weg")):
            result = g.process([self._entry()])
        self.assertNotIn(MP3Gain.MARKER_KEY, _ape(self.path), "Marker kam nicht in die Datei")
        self.assertEqual(result["processed"], 1, "Lauf bleibt erfolgreich")
        self.assertEqual(result["errors"], [])
        index = json.loads(self.index_file.read_text(encoding="utf-8"))
        self.assertIn(os.path.abspath(self.path), index, "lokales Gedaechtnis als Rueckfall")
        self.assertTrue(any("Marker" in m for m in self.logged), "Fehlschlag wird geloggt")

    def test_marker_write_keeps_id3v1_trailer(self):
        # mp3gain-Layout "Audio | APEv2 | ID3v1": mutagens APEv2.save() wuerde
        # das ID3v1-Tag kappen — der Marker darf das Layout nicht veraendern.
        _write_ape(self.path, MP3GAIN_MINMAX="116,191")
        id3v1 = b"TAG" + b"Artist - Track".ljust(125, b"\x00")
        with open(self.path, "ab") as f:
            f.write(id3v1)
        before = os.path.getsize(self.path)
        self.assertTrue(MP3Gain(log=self.logged.append)._write_marker(self.path))
        with open(self.path, "rb") as f:
            f.seek(-128, os.SEEK_END)
            self.assertEqual(f.read(128), id3v1, "ID3v1-Tag muss am Dateiende bleiben")
        self.assertTrue(MP3Gain._has_marker(self.path), "APE-Tag vor dem ID3v1 weiterhin lesbar")
        self.assertIn("MP3GAIN_MINMAX", _ape(self.path))
        self.assertGreater(os.path.getsize(self.path), before, "nur der Marker kam dazu, nichts wurde gekappt")

    def test_id3v1_without_ape_tag_is_left_untouched(self):
        # Review 13.10.2026: ohne APE-Tag haengte mutagen das Tag HINTER das
        # ID3v1 ("Audio | ID3v1 | APE") — Layout kaputt. Dann lieber kein Marker.
        with open(self.path, "ab") as f:
            f.write(b"TAG" + b"x" * 125)
        before = open(self.path, "rb").read()
        self.assertFalse(MP3Gain(log=self.logged.append)._write_marker(self.path))
        self.assertEqual(open(self.path, "rb").read(), before, "Datei byteweise unveraendert")
        self.assertTrue(any("nur lokal gemerkt" in m for m in self.logged))
        # process() merkt sich den Track trotzdem lokal
        g = self._gainer("skipped", write_tags=False)
        result = g.process([self._entry()])
        self.assertEqual(result["skipped"], 1)
        self.assertIn(os.path.abspath(self.path), json.loads(self.index_file.read_text(encoding="utf-8")))

    def test_lyrics3_layout_is_left_untouched(self):
        # "Audio | APEv2 | LYRICS200 | ID3v1": mutagen haette Lyrics3 + ID3v1 gekappt.
        _write_ape(self.path, MP3GAIN_MINMAX="116,191")
        lyrics = b"LYRICSBEGIN" + b"L" * 20 + b"000031LYRICS200"
        with open(self.path, "ab") as f:
            f.write(lyrics + b"TAG" + b"y" * 125)
        before = open(self.path, "rb").read()
        self.assertFalse(MP3Gain(log=self.logged.append)._write_marker(self.path))
        self.assertEqual(open(self.path, "rb").read(), before)

    def test_marker_write_touches_only_the_tag_region(self):
        # Audiodaten vor dem Tag bleiben byteweise identisch, Tag wird in-place ersetzt
        _write_ape(self.path, MP3GAIN_MINMAX="116,191", MP3GAIN_UNDO="+001,+001,N")
        before = open(self.path, "rb").read()
        ape_start, trailer = MP3Gain._ape_tail(self.path)
        self.assertEqual(trailer, b"")
        self.assertTrue(MP3Gain(log=self.logged.append)._write_marker(self.path))
        after = open(self.path, "rb").read()
        self.assertEqual(after[:ape_start], before[:ape_start], "Audio unangetastet")
        self.assertEqual(after[-32:-24], b"APETAGEX", "neues Tag endet die Datei")
        self.assertGreater(len(after), len(before))
        self.assertEqual(_ape(self.path)["MP3GAIN_UNDO"], "+001,+001,N", "mp3gain-Tags erhalten")
        self.assertTrue(MP3Gain._has_marker(self.path))

    def test_already_analyzed_locally_gets_marker_backfilled(self):
        # Review 13.10.2026: Tracks, die NUR im lokalen Gedaechtnis stehen (vor dem
        # Marker normalisiert), bekommen den Marker beim naechsten Lauf nachgetragen —
        # sonst blieben sie auf dem anderen PC fuer immer "Ausstehend".
        _write_ape(self.path, MP3GAIN_MINMAX="116,191", MP3GAIN_UNDO="+001,+001,N")
        index = {os.path.abspath(self.path): MP3Gain._fingerprint(self.path)}
        self.index_file.write_text(json.dumps(index), encoding="utf-8")
        self.assertFalse(MP3Gain._has_marker(self.path))
        g = self._gainer("ok", write_tags=False)
        result = g.process([self._entry()])
        self.assertEqual(result["already"], 1)
        self.assertEqual(self.runs, [], "kein mp3gain-Lauf noetig")
        self.assertTrue(MP3Gain._has_marker(self.path), "Marker nachgetragen")
        index = json.loads(self.index_file.read_text(encoding="utf-8"))
        self.assertEqual(index.get(os.path.abspath(self.path)), MP3Gain._fingerprint(self.path),
                         "Fingerprint nach dem Nachtragen aktualisiert")
        self._other_pc()
        self.assertTrue(MP3Gain._is_analyzed(self.path, {}))

    def test_marker_write_keeps_mtime(self):
        # mp3gain laeuft mit /p (Zeitstempel erhalten) — der Marker darf das nicht aushebeln
        _write_ape(self.path, MP3GAIN_MINMAX="116,191")
        os.utime(self.path, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
        before = os.stat(self.path).st_mtime_ns
        self.assertTrue(MP3Gain(log=self.logged.append)._write_marker(self.path))
        self.assertEqual(os.stat(self.path).st_mtime_ns, before, "mtime wie von /p erhalten")
        self.assertTrue(MP3Gain._has_marker(self.path))

    def test_undo_zero_counts_as_no_gain(self):
        # fremdes Apply+Undo hinterlaesst "+000,+000,N" — kein Netto-Gain, Marker bleibt gueltig
        self._gainer("skipped").process([self._entry()])
        _write_ape(self.path, MP3GAIN_UNDO="+000,+000,N")
        self.assertTrue(MP3Gain._is_analyzed(self.path, {}))

    def test_ape_tail_layouts(self):
        import struct
        audio = b"\xff\xfb\x90\x00" * 64

        def footer(size, items, flags, version=2000):
            return b"APETAGEX" + struct.pack("<4I", version, size, items, flags) + b"\x00" * 8

        item = struct.pack("<2I", 7, 0) + b"MP3GAIN_MINMAX\x00" + b"116,191"
        # Footer ohne Header-Flag direkt am Ende -> Start = Ende - size
        body = audio + item + footer(len(item) + 32, 1, 0)
        with open(self.path, "wb") as f:
            f.write(body)
        self.assertEqual(MP3Gain._ape_tail(self.path), (len(audio), b""))
        # ... gefolgt von ID3v1 -> Trailer = die 128 Bytes
        with open(self.path, "ab") as f:
            f.write(b"TAG" + b"z" * 125)
        self.assertEqual(MP3Gain._ape_tail(self.path), (len(audio), b"TAG" + b"z" * 125))
        # IS_HEADER am Ende (Tag am Dateianfang) -> abgelehnt
        with open(self.path, "wb") as f:
            f.write(audio + item + footer(len(item) + 32, 1, (1 << 29) | (1 << 31)))
        self.assertIsNone(MP3Gain._ape_tail(self.path))
        # Header-Flag gesetzt, aber bei ape_start steht kein Header -> abgelehnt
        with open(self.path, "wb") as f:
            f.write(audio + item + footer(len(item) + 32, 1, 1 << 31))
        self.assertIsNone(MP3Gain._ape_tail(self.path))
        # unplausible Version / Groesse -> abgelehnt
        with open(self.path, "wb") as f:
            f.write(audio + item + footer(len(item) + 32, 1, 0, version=7))
        self.assertIsNone(MP3Gain._ape_tail(self.path))
        with open(self.path, "wb") as f:
            f.write(audio + item + footer(8, 1, 0))
        self.assertIsNone(MP3Gain._ape_tail(self.path))
        # 131-Byte-Tag mit Header: "TAG" bei -128 liegt in dessen "APETAGEX" -> Footer am Ende gewinnt
        with open(self.path, "wb") as f:
            f.write(audio)
        _write_ape(self.path, MP3GAIN_MINMAX="116,191", REPLAYGAIN_TRACK_GAIN="-3.0 dB")
        size = os.path.getsize(self.path)
        self.assertEqual(size - len(audio), 131, "Testaufbau: genau 131 Byte APE-Tag")
        self.assertEqual(MP3Gain._ape_tail(self.path), (len(audio), b""))

    def test_errors_write_no_marker(self):
        g = self._gainer("ok")
        g._run_mp3gain = lambda fp: {"filepath": fp, "filename": "x", "status": "error", "error": "kaputt"}
        g.process([self._entry()])
        self.assertNotIn(MP3Gain.MARKER_KEY, _ape(self.path))
        self.assertFalse(MP3Gain._is_analyzed(self.path, {}))


if __name__ == "__main__":
    unittest.main()
