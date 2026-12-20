"""Unit-Tests fuer core/mp3_integrity (Verify-Stufe des Download-Autofix).

Die Testdateien werden synthetisch gebaut: ID3v2-Tag + Kette gueltiger
MPEG-1-Layer-III-Frames (320 kbit/s, 44,1 kHz, 1044 Bytes, Nutzlast egal —
gezaehlt werden nur Header). Die beiden Schadensbilder vom 2026-09-06 werden
nachgestellt: Nullbytes ab einem Punkt (Datei behaelt volle Groesse) und
Fremddaten (Ogg-Rohstream) mitten in der Frame-Kette.

Lauf: py -m unittest tests.test_mp3_integrity -v
"""

import os
import struct
import tempfile
import unittest
from unittest import mock

from musicautomate.core import mp3_integrity as mi

FRAME = b"\xff\xfb\xe0\x00" + b"\x11" * 1040  # MPEG1 L3 320k 44.1k, kein Padding
FRAME_SECONDS = 1152 / 44100.0


def id3v2(payload_len: int = 100, declared: int | None = None) -> bytes:
    size = payload_len if declared is None else declared
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    return b"ID3\x03\x00\x00" + syncsafe + b"\x00" * payload_len


def ape_tag(with_header: bool = True) -> bytes:
    """APEv2 wie von mp3gain (Header + Footer) oder footer-only."""
    item = struct.pack("<II", 11, 0) + b"REPLAYGAIN_X\x00" + b"+0.00 dB!!!"
    size = len(item) + 32  # Items + Footer
    hdr_flags = (1 << 31 if with_header else 0)
    header = b"APETAGEX" + struct.pack("<III", 2000, size, 1) + struct.pack("<I", hdr_flags | 1 << 29) + b"\x00" * 8
    footer = b"APETAGEX" + struct.pack("<III", 2000, size, 1) + struct.pack("<I", hdr_flags) + b"\x00" * 8
    return (header if with_header else b"") + item + footer


def id3v1() -> bytes:
    return b"TAG" + b"\x00" * 125


def info_frame(frames: int) -> bytes:
    """Erster Frame mit Xing/Info-Header wie vom ffmpeg-MP3-Muxer: MPEG1
    Stereo -> 32 Bytes Side-Info, dann 'Info' + Flags(1=Frames) + Anzahl."""
    body = b"\x00" * 32 + b"Info" + (1).to_bytes(4, "big") + frames.to_bytes(4, "big")
    return FRAME[:4] + body + b"\x00" * (len(FRAME) - 4 - len(body))


class FrameChainTests(unittest.TestCase):
    def test_clean_file_is_ok(self):
        b = id3v2() + FRAME * 300
        r = mi.check_frames(b)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.frames, 300)
        self.assertAlmostEqual(r.audio_seconds, 300 * FRAME_SECONDS, places=3)
        self.assertEqual(r.chain_end, len(b))
        self.assertEqual(r.audio_end, len(b))

    def test_trailing_ape_and_id3v1_are_accepted(self):
        b = id3v2() + FRAME * 50 + ape_tag() + id3v1()
        r = mi.check_frames(b)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.frames, 50)
        self.assertEqual(r.audio_end, len(id3v2()) + 50 * len(FRAME))

    def test_footer_only_ape_tag_is_accepted(self):
        b = id3v2() + FRAME * 50 + ape_tag(with_header=False)
        r = mi.check_frames(b)
        self.assertTrue(r.ok, r.reason)

    def test_id3v1_then_ape_order_is_accepted(self):
        b = id3v2() + FRAME * 50 + id3v1() + ape_tag()
        self.assertTrue(mi.check_frames(b).ok)

    def test_lyrics3_trailer_is_accepted(self):
        body = b"LYRICSBEGIN" + b"x" * 40
        lyrics = body + b"%06d" % len(body) + b"LYRICS200"
        b = id3v2() + FRAME * 50 + lyrics + id3v1()
        self.assertTrue(mi.check_frames(b).ok)

    def test_zero_tail_with_full_size_is_corrupt(self):
        # Fall Jeypieh: 19 s Audio, danach Nullbytes bis zur vollen Groesse.
        good = FRAME * 100
        b = id3v2() + good + b"\x00" * (len(FRAME) * 900)
        r = mi.check_frames(b)
        self.assertFalse(r.ok)
        self.assertEqual(r.frames, 100)
        self.assertIn("Nullbytes", r.reason)
        self.assertIsNotNone(r.zero_run_at)
        self.assertLess(r.chain_ratio, 0.2)

    def test_foreign_data_in_the_middle_is_corrupt(self):
        # Fall Dion: Ogg-Rohdaten mitten in der Kette, danach wieder Frames.
        ogg = (b"OggS" + bytes(range(256)) * 16)[:4096] * 200
        b = id3v2() + FRAME * 14 + ogg + FRAME * 500
        r = mi.check_frames(b)
        self.assertFalse(r.ok)
        self.assertEqual(r.frames, 14)
        self.assertIn("Fremddaten", r.reason)

    def test_zero_block_in_the_middle_is_corrupt(self):
        b = id3v2() + FRAME * 100 + b"\x00" * 65536 + FRAME * 100
        r = mi.check_frames(b)
        self.assertFalse(r.ok)
        self.assertIn("Nullbytes", r.reason)

    def test_garbage_that_looks_like_a_tag_is_not_swallowed(self):
        # Kette reisst ab, dahinter Fremddaten, die mit 'ID3' bzw. 'APETAGEX'
        # + riesiger Groesse beginnen -> darf nicht bis EOF 'uebersprungen' werden.
        fake_id3 = b"ID3\x04\x00\x00\x7f\x7f\x7f\x7f" + b"\x55" * 200_000
        r = mi.check_frames(id3v2() + FRAME * 20 + fake_id3)
        self.assertFalse(r.ok)
        fake_ape = b"APETAGEX" + struct.pack("<III", 2000, 50_000_000, 1) + b"\x00" * 12 + b"\x66" * 100_000
        r = mi.check_frames(id3v2() + FRAME * 20 + fake_ape)
        self.assertFalse(r.ok)

    def test_partial_last_frame_is_tolerated(self):
        # Vereinzelt endet eine Library-Datei mit angeschnittenem
        # Frame und spielt normal — kein Loeschgrund. Echte Abschnitte faengt
        # die Laufzeitpruefung (siehe FullCheckTests).
        b = id3v2() + FRAME * 20 + FRAME[:500]
        r = mi.check_frames(b)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.frames, 20)
        # chain_end = Ende des letzten VOLLEN Frames (ffmpeg bekommt nur den)
        self.assertEqual(r.chain_end, len(id3v2()) + 20 * len(FRAME))
        self.assertIn("angeschnitten", r.check_skipped)

    def test_partial_last_frame_plus_garbage_is_corrupt(self):
        b = id3v2() + FRAME * 20 + FRAME[:500] + b"\x00" * 4096
        r = mi.check_frames(b)
        self.assertFalse(r.ok)

    def test_no_frames_is_corrupt(self):
        r = mi.check_frames(id3v2() + b"\x00" * 5000)
        self.assertFalse(r.ok)
        self.assertEqual(r.frames, 0)

    def test_tiny_slack_after_chain_is_tolerated(self):
        b = id3v2() + FRAME * 10 + b"\x00" * 8
        self.assertTrue(mi.check_frames(b).ok)

    def test_samplerate_switch_breaks_chain(self):
        # Gleicher Sync, aber 48 kHz mitten in einer 44,1-kHz-Datei -> Fremddaten.
        other = b"\xff\xfb\xe4\x00" + b"\x22" * 1040
        b = id3v2() + FRAME * 10 + other * 10
        r = mi.check_frames(b)
        self.assertFalse(r.ok)
        self.assertEqual(r.frames, 10)

    def test_wrong_id3_size_is_resynced(self):
        # Tagger-Bug: ID3v2-Groesse 7 Bytes zu klein -> Audio-Start liegt
        # mitten im Tag-Padding; der Resync findet die Kette trotzdem.
        b = id3v2(payload_len=100, declared=93) + FRAME * 40
        r = mi.check_frames(b)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.frames, 40)
        self.assertEqual(r.audio_start, len(id3v2()))
        self.assertIn("versetzt", r.check_skipped)

    def test_resync_needs_consistent_frames(self):
        # Ein einzelner falscher Sync im Muell reicht nicht fuer einen Resync.
        junk = b"\xff\xfb\xe0\x00" + b"\x00" * 3000
        r = mi.check_frames(id3v2(payload_len=100, declared=93) + junk)
        self.assertFalse(r.ok)

    def test_mpeg2_layer1_frame_length(self):
        # MPEG-2 Layer I, 22050 Hz, Bitrate-Index 4 = 64 kbit/s ->
        # (12*64000//22050 + 0)*4 = 136 Bytes.
        hdr = b"\xff\xf7\x40\x00"
        frame = hdr + b"\x33" * 132
        r = mi.check_frames(id3v2() + frame * 30)
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.frames, 30)


class FullCheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "t.mp3")

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, b: bytes):
        with open(self.path, "wb") as f:
            f.write(b)

    def test_duration_mismatch_is_corrupt(self):
        self._write(id3v2() + FRAME * 300)  # ~7,8 s
        r = mi.check_mp3_integrity(self.path, expected_ms=60_000, ffmpeg_exe=None)
        self.assertFalse(r.ok)
        self.assertIn("Laufzeit", r.reason)

    def test_truncated_download_is_caught_by_duration(self):
        # ffmpeg mitten im Transcode gekillt: Kette ok, aber viel zu kurz.
        self._write(id3v2() + FRAME * 300 + FRAME[:300])
        r = mi.check_mp3_integrity(self.path, expected_ms=200_000, ffmpeg_exe=None)
        self.assertFalse(r.ok)
        self.assertIn("Laufzeit", r.reason)

    def test_duration_within_tolerance_is_ok(self):
        self._write(id3v2() + FRAME * 300)
        secs = 300 * FRAME_SECONDS
        r = mi.check_mp3_integrity(self.path, expected_ms=int((secs + 1.5) * 1000), ffmpeg_exe=None)
        self.assertTrue(r.ok, r.reason)
        self.assertIsNone(r.ffmpeg_errors)
        self.assertEqual(r.check_skipped, "")

    def test_missing_reference_duration_is_hinted(self):
        self._write(id3v2() + FRAME * 300)
        r = mi.check_mp3_integrity(self.path, expected_ms=None, ffmpeg_exe=None)
        self.assertTrue(r.ok)
        self.assertIn("Referenz-Laufzeit", r.check_skipped)

    def test_info_header_frame_count_is_used_without_reference(self):
        # ffmpeg-Muxer: Info-Frame (Xing-Layout) nennt die Frame-Anzahl OHNE
        # den Info-Frame selbst (Library: Delta konstant -1).
        ok_file = id3v2() + info_frame(300) + FRAME * 300
        self._write(ok_file)
        r = mi.check_mp3_integrity(self.path, expected_ms=None, ffmpeg_exe=None)
        self.assertTrue(r.ok, r.reason)
        self.assertNotIn("Referenz-Laufzeit", r.check_skipped)
        # Nachtraeglich gekuerzt / Encoder gekillt: Header verspricht mehr.
        self._write(id3v2() + info_frame(300) + FRAME * 200)
        r = mi.check_mp3_integrity(self.path, expected_ms=None, ffmpeg_exe=None)
        self.assertFalse(r.ok)
        self.assertIn("Info-Header", r.reason)

    def test_spotify_reference_takes_precedence_over_info_header(self):
        self._write(id3v2() + info_frame(300) + FRAME * 200)
        secs = 201 * FRAME_SECONDS
        r = mi.check_mp3_integrity(self.path, expected_ms=int(secs * 1000), ffmpeg_exe=None)
        self.assertTrue(r.ok, r.reason)

    def test_xing_frame_count_parser(self):
        b = id3v2() + info_frame(4321) + FRAME * 5
        self.assertEqual(mi.xing_frame_count(b, len(id3v2())), 4321)
        self.assertIsNone(mi.xing_frame_count(id3v2() + FRAME * 5, len(id3v2())))
        # VBRI (Fraunhofer): Tag bei Offset 36, Frames bei +14
        vbri = FRAME[:36] + b"VBRI" + b"\x00" * 10 + (777).to_bytes(4, "big") + FRAME[54:]
        self.assertEqual(mi.xing_frame_count(id3v2() + vbri + FRAME * 5, len(id3v2())), 777)

    def test_ffmpeg_gets_only_the_frame_region_via_pipe(self):
        tag = id3v2()
        frames = FRAME * 300
        self._write(tag + frames + ape_tag())
        fake = mock.Mock(stderr=b"", returncode=0)
        with mock.patch.object(mi.os.path, "isfile", return_value=True), \
             mock.patch.object(mi.subprocess, "run", return_value=fake) as run:
            r = mi.check_mp3_integrity(self.path, ffmpeg_exe="C:/fake/ffmpeg.exe")
        self.assertTrue(r.ok, r.reason)
        self.assertEqual(r.ffmpeg_errors, 0)
        args = run.call_args[0][0]
        self.assertEqual(args[0], "C:/fake/ffmpeg.exe")
        self.assertIn("pipe:0", args)
        self.assertNotIn(self.path, args)
        # Weder ID3-Tag noch APE-Trailer erreichen ffmpeg -> keine Tag-Parser-
        # Meldungen, die als Dekodierfehler zaehlen koennten.
        self.assertEqual(run.call_args.kwargs["input"], frames)

    def test_ffmpeg_errors_mark_corrupt(self):
        self._write(id3v2() + FRAME * 300)
        fake = mock.Mock(stderr=b"[mp3float @ 0x1] Header missing\n[dec] Error submitting packet\n", returncode=0)
        with mock.patch.object(mi.os.path, "isfile", return_value=True), \
             mock.patch.object(mi.subprocess, "run", return_value=fake):
            r = mi.check_mp3_integrity(self.path, ffmpeg_exe="C:/fake/ffmpeg.exe")
        self.assertFalse(r.ok)
        self.assertEqual(r.ffmpeg_errors, 2)
        self.assertIn("Dekodierfehler", r.reason)

    def test_ffmpeg_failure_to_run_is_not_a_finding(self):
        # Timeout/OSError beim ffmpeg-Aufruf -> Stufe uebersprungen, Datei OK.
        self._write(id3v2() + FRAME * 300)
        with mock.patch.object(mi.os.path, "isfile", return_value=True), \
             mock.patch.object(mi.subprocess, "run", side_effect=OSError("boom")):
            r = mi.check_mp3_integrity(self.path, ffmpeg_exe="C:/fake/ffmpeg.exe")
        self.assertTrue(r.ok, r.reason)
        self.assertIsNone(r.ffmpeg_errors)
        self.assertIn("ffmpeg", r.check_skipped)

    def test_structural_failure_skips_ffmpeg(self):
        self._write(id3v2() + FRAME * 10 + b"\x00" * 50_000)
        with mock.patch.object(mi.subprocess, "run") as run:
            r = mi.check_mp3_integrity(self.path, ffmpeg_exe="C:/fake/ffmpeg.exe")
        self.assertFalse(r.ok)
        run.assert_not_called()

    def test_missing_file_raises(self):
        with self.assertRaises(OSError):
            mi.check_mp3_integrity(os.path.join(self._tmp.name, "nope.mp3"))


if __name__ == "__main__":
    unittest.main()
