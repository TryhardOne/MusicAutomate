"""Vorhoer-Player gegen das ECHTE Qt-Multimedia-Backend (01.12.2026).

Anlass (01.12.2026): Beim ersten Klick auf eine Stelle der Waveform spielte
der Track von Anfang an statt ab der gewaehlten Stelle, erst beim zweiten
Klick ab dort.

Root-Cause (am echten QMediaPlayer mit FFmpeg-Backend gemessen, PySide 6.12):
setPosition() wird IGNORIERT, solange der Medienstatus LoadingMedia ist — auch
wenn isSeekable() dann schon True meldet (seekableChanged kommt VOR
LoadedMedia). Der Player wandte den gemerkten Start-Anteil genau in diesem
Moment an und hakte ihn danach als erledigt ab; die Wiedergabe begann bei 0.
Beim zweiten Klick war der Track geladen, der Sprung griff.

Die Attrappe der uebrigen Player-Tests bildet dieses Verhalten nicht ab —
deshalb dieser Test mit dem echten Backend (stille WAV-Datei, kein Ton). Fehlt
Qt Multimedia oder kommt keine Dauer, wird er uebersprungen.
"""

import os
import tempfile
import time
import unittest
import wave

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401
    _QT_OK = True
except Exception:  # pragma: no cover - ohne Qt Multimedia
    _QT_OK = False

SECONDS = 30


def _silent_wav(path: str) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000 * SECONDS)


@unittest.skipUnless(_QT_OK, "Qt Multimedia nicht verfuegbar")
class RealBackendStartPositionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.widgets import preview_player as pp
        self.pp = pp
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wav = os.path.join(tmp.name, "still.wav")
        _silent_wav(self.wav)
        self.player = pp.PreviewPlayer(devices_source=lambda: [])
        self.addCleanup(self._close)

    def _close(self):
        try:
            self.player.release()
        finally:
            self.player.deleteLater()
            self._pump(0.1)

    def _pump(self, seconds: float, until=None) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if until is not None and until():
                return True
            time.sleep(0.01)
        return bool(until and until())

    def _backend_or_skip(self):
        if self.player._player is None:
            self.skipTest("kein Audio-Backend")
        if not self._pump(5.0, lambda: self.player._duration > 0):
            self.skipTest("Backend meldet keine Dauer")

    def test_erster_klick_spielt_ab_der_gewaehlten_stelle(self):
        """gui/widgets/preview_player.py:_apply_pending_start, HOCH — der erste
        Klick in die Waveform (Track noch nicht geladen) muss ab dem Anteil
        spielen, nicht von vorn."""
        if not self.player.play(self.wav, start=0.5):
            self.skipTest("kein Audio-Backend")
        self._backend_or_skip()
        self._pump(1.5)
        position = self.player._player.position()
        half = SECONDS * 1000 // 2
        self.assertGreaterEqual(position, half - 500, f"spielt bei {position} ms statt ab {half} ms")
        self.assertLess(position, half + 5000)
        self.assertAlmostEqual(self.player.position_fraction(), position / (SECONDS * 1000), delta=0.05)

    def test_zweiter_klick_springt_weiter(self):
        """Waechter: ist der Track geladen, springt ein weiterer Klick wie bisher."""
        if not self.player.play(self.wav, start=0.2):
            self.skipTest("kein Audio-Backend")
        self._backend_or_skip()
        self._pump(0.8)
        self.player.play(self.wav, start=0.7)
        self._pump(0.8)
        position = self.player._player.position()
        self.assertGreaterEqual(position, int(SECONDS * 1000 * 0.7) - 500)

    def test_ohne_start_beginnt_der_track_vorn(self):
        """Waechter: der gewoehnliche Doppelklick (ohne Start-Anteil) spielt von vorn."""
        if not self.player.play(self.wav):
            self.skipTest("kein Audio-Backend")
        self._backend_or_skip()
        self._pump(0.8)
        self.assertLess(self.player._player.position(), 3000)


if __name__ == "__main__":
    unittest.main()
