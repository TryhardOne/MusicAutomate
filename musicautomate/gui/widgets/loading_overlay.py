"""
LoadingOverlay — Lade-Animation ueber einem Inhalts-Widget (Tabelle, Kacheln).

Bis 25.10.2026 standen Artist-Watcher, Downloader und Extended Finder beim
Oeffnen sekundenlang mit LEERER Tabelle bzw. leeren Kacheln da, waehrend die
Spotify-Requests (gefolgte Artists, Playlist) im Hintergrund liefen — nur die
kleine Statuszeile im Hero sagte "Lade...". Das Overlay legt sich halb-
transparent ueber das Ziel-Widget und zeigt denselben rotierenden Bogen wie
die Start-Karte (startup.StartupSplash) plus den Lade-Text.

Zeitbasierte Animation (Winkel aus der verstrichenen Zeit): blockiert der
GUI-Thread kurz, springt der Bogen danach an die richtige Stelle statt die
verpassten Frames nachzuholen. Das Overlay folgt der Groesse des Ziels per
Event-Filter; Mausklicks auf das Ziel schluckt es, solange es sichtbar ist.

API: start(text) / stop() / is_active(). BasePage verdrahtet das ueber
_start_loading/_stop_loading an die Discovery-Hooks.
"""

import time

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from musicautomate.gui.styles import BEATPORT_GREEN

_SCRIM = QColor(14, 14, 16, 190)   # #0e0e10 mit Alpha — Inhalt bleibt schemenhaft sichtbar
_TRACK = "#232323"
_TEXT = "#b3b3b3"


class LoadingOverlay(QWidget):
    FRAME_MS = 24       # ~40 Frames/s
    TURN_MS = 1100      # Dauer einer Umdrehung
    RADIUS = 18.0

    def __init__(self, target: QWidget):
        super().__init__(target)
        self.setObjectName("loadingOverlay")
        # Kein QSS-Hintergrund, kein Autofill: nur unser halbtransparenter Scrim.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setAutoFillBackground(False)
        self._target = target
        self._text = ""
        self._t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self.update)
        target.installEventFilter(self)
        self.setGeometry(target.rect())
        self.hide()

    # -- API -------------------------------------------------------------
    def start(self, text: str = "") -> None:
        """Overlay einblenden (Text darf leer sein). Mehrfach-Start setzt nur
        den Text neu, die Drehung laeuft weiter."""
        self._text = text or ""
        if not self._timer.isActive():
            self._t0 = time.monotonic()
            self._timer.start()
        self.setGeometry(self._target.rect())
        self.raise_()
        self.show()
        self.update()

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def is_active(self) -> bool:
        return self._timer.isActive()

    def text(self) -> str:
        return self._text

    def angle(self) -> float:
        """Aktueller Bogen-Winkel in Grad (zeitbasiert, 0..360)."""
        elapsed_ms = (time.monotonic() - self._t0) * 1000.0
        return (elapsed_ms / self.TURN_MS * 360.0) % 360.0

    # -- Qt --------------------------------------------------------------
    def eventFilter(self, obj, event):
        if obj is self._target and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.setGeometry(self._target.rect())
        return super().eventFilter(obj, event)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.fillRect(self.rect(), _SCRIM)

        r = self.RADIUS
        has_text = bool(self._text)
        # Bogen + Text als Block vertikal zentrieren (Bogen 36 px, Luecke 14,
        # Textzeile 20).
        block_h = 2 * r + (14 + 20 if has_text else 0)
        cx = self.width() / 2
        top = (self.height() - block_h) / 2
        cy = top + r
        ring = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(_TRACK), 3))
        p.drawEllipse(ring)
        pen = QPen(QColor(BEATPORT_GREEN), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        # Qt zaehlt Winkel gegen den Uhrzeigersinn in 1/16 Grad — 270-Grad-
        # Bogen, der sich im Uhrzeigersinn dreht (wie StartupSplash).
        start = int((90 - self.angle()) * 16)
        p.drawArc(ring, start, -270 * 16)

        if has_text:
            font = QFont(self.font())
            font.setPixelSize(13)
            p.setFont(font)
            p.setPen(QColor(_TEXT))
            fm = p.fontMetrics()
            text_w = max(0, self.width() - 32)
            p.drawText(QRectF(16, cy + r + 14, text_w, 20),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(self._text, Qt.TextElideMode.ElideRight, int(text_w)))
        p.end()
