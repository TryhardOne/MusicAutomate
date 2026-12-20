"""
Zentrales Logging für MusicAutomate.
Schreibt in Datei + emittiert Qt-Signals für das GUI Log-Panel.
"""

import logging
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from musicautomate.core.config import LOG_FILE


class LogSignals(QObject):
    """Signals für das GUI Log-Panel."""
    # timestamp, module, message, level, track
    # level == "" -> Default-Farbe; "alert" -> rot; weitere Level frei nutzbar.
    # track == "" -> keine Track-Zuordnung; sonst "Artist - Titel" für den
    # Track-Filter im LogPanel.
    message = Signal(str, str, str, str, str)
    # Komplette Liste von Track-Labels ("Artist - Titel") sobald eine
    # Spotify-Playlist gefetcht wurde — befüllt den Track-Filter im LogPanel
    # vorab, statt dass Tracks erst Stück für Stück während der Verarbeitung
    # auftauchen.
    tracks_announced = Signal(list)


def file_handler(path) -> logging.FileHandler:
    """Handler der Logdatei. errors="backslashreplace": ein Dateiname mit
    einzelnem Surrogat (Windows, z. B. aus einem Auto-Cue-Dokument) laesst
    sich nicht als UTF-8 schreiben — strikt fehlte die Zeile und logging
    schrieb "--- Logging error ---" auf stderr; so steht sie als \\udXXX da
    (Zusammenbau 04.12.2026)."""
    return logging.FileHandler(str(path), encoding="utf-8", errors="backslashreplace")


class AppLogger:
    """
    Zentraler Logger. Schreibt in Datei und emittiert Qt-Signals.
    Module nutzen log(module, message) oder die Convenience-Methoden.
    """

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init_logger()
        return cls._instance

    def _init_logger(self):
        self.signals = LogSignals()
        self._file_logger = logging.getLogger("musicautomate")
        self._file_logger.setLevel(logging.DEBUG)
        self._file_logger.handlers.clear()

        handler = file_handler(LOG_FILE)
        handler.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
        self._file_logger.addHandler(handler)

        # Auch auf stderr loggen (für Debugging ohne GUI). FileHandler ist eine
        # Subklasse von StreamHandler — daher hier explizit ausschliessen, sonst
        # waere der any()-Check immer True (der FileHandler oben zaehlt mit) und
        # der stderr-Handler wuerde nie hinzugefuegt.
        if not any(
            isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
            for h in self._file_logger.handlers
        ):
            stderr_handler = logging.StreamHandler(sys.stderr)
            stderr_handler.setFormatter(logging.Formatter("[%(name)s] %(message)s"))
            stderr_handler.setLevel(logging.WARNING)
            self._file_logger.addHandler(stderr_handler)

    def log(self, module: str, message: str, level: str = "", track: str = ""):
        """Loggt eine Nachricht mit Modul-Prefix.

        level: "" (default), "alert" (rot im LogPanel), oder andere
        zukuenftige Severities.
        track: "" (keine Zuordnung) oder "Artist - Titel" des gerade
        verarbeiteten Playlist-Tracks — speist den Track-Filter im LogPanel.
        """
        ts = datetime.now().strftime("%H:%M:%S")
        # Statuszeilen (log_panel.TRANSIENT_PREFIX, z.B. der Pause-Countdown
        # des Downloaders) leben nur im LogPanel, das sie in-place ersetzt —
        # in der Datei waeren das 60+ Zeilen pro Pause ohne Mehrwert.
        if not message.startswith("\r"):
            self._file_logger.info(f"[{module}] {message}")
        self.signals.message.emit(ts, module, message, level, track)

    def announce_tracks(self, labels: list):
        """Meldet die komplette Playlist ("Artist - Titel"-Labels) ans
        LogPanel, damit der Track-Filter sofort alle Tracks anbietet."""
        self.signals.tracks_announced.emit(list(labels))

    def make_callback(self, module: str):
        """Erstellt einen log-Callback für ein bestimmtes Modul (für Shop-Module etc.)."""
        def _log(msg: str):
            self.log(module, msg)
        return _log
