"""
Gemeinsames Log-Panel Widget mit Modul-Filter, Track-Filter und Suche.
"""

import bisect

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit,
    QComboBox, QLineEdit, QPushButton, QLabel,
)
from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QTextCharFormat, QColor, QTextCursor

from musicautomate.core.i18n import t
from musicautomate.gui.styles import BEATPORT_GREEN


MODULE_COLORS = {
    "App":              "#e0e0e0",  # weiss — App-Lifecycle (Start/Stop)
    "Bootstrap":        "#c89b6b",  # bronze — Tool-Installer (ffmpeg/zotify/...)
    "Genre":            "#fde74c",  # gelb — Genre-Detection
    "Cover":            BEATPORT_GREEN,  # Beatport-gruen — Cover-Art-Fetcher
    "MP3Gain":          "#4ec9b0",  # teal — Lautheits-Normalisierung
    "Export":           "#c3a6ff",  # violett — Library-Export
    "Auto-Cue":         "#ffd166",  # warmgelb — Serato-Cues fuer exportierte Tracks (autocue)
    "DuplicateChecker": "#ff8c42",  # orange — Duplikat-Check (nach Export)
    "Watcher":          "#5bc0eb",  # blau — Artist-Activity-Watcher
    "Download":         "#5bc0eb",  # blau — Zotify Spotify-Download
    "Finder":           "#e94560",  # rot — Extended Finder
    "Settings":         "#7a7a8a",  # grau — Config-Aenderungen
}

# Farben fuer einzelne Log-Zeilen die ueber level= markiert sind.
LEVEL_COLORS = {
    "alert": "#ff4757",
}
DEFAULT_MSG_COLOR = "#b3b3b3"

# Konsolen-Konvention (wie \r im Terminal): eine Nachricht, die mit diesem
# Prefix beginnt, ist eine Statuszeile (z.B. der Countdown einer Pause).
# Sie ERSETZT die vorherige Statuszeile desselben Moduls, wenn diese die
# letzte Zeile im Log ist — statt pro Sekunde eine neue Zeile anzuhaengen.
# Die erste Statuszeile nach einer normalen Zeile wird normal angehaengt.
# AppLogger schreibt solche Zeilen nicht in die Log-Datei (nur live).
TRANSIENT_PREFIX = "\r"


class LogPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("logPanel")
        # (ts, module, msg, level, track, transient)
        self._all_entries: list[tuple[str, str, str, str, str, bool]] = []
        self._current_filter = "All"
        self._current_track = "All"
        self._known_tracks: set[str] = set()
        # casefold-Schluessel der Track-Eintraege des Dropdowns, sortiert und
        # deckungsgleich mit dessen Zeilen 1..n (Zeile 0 = "All") — siehe
        # _register_track.
        self._track_keys: list[str] = []
        self._search_text = ""
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)

        # Toolbar
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        icon_label = QLabel("\U0001f4cb")
        icon_label.setStyleSheet("font-size: 14px;")
        icon_label.setVisible(False)  # Beatport: kein Emoji in der Toolbar
        toolbar.addWidget(icon_label)

        self._title_label = QLabel(t("Log"))
        self._title_label.setStyleSheet("font-weight: 700; font-size: 11px; color: #ffffff; letter-spacing: 2px; background: transparent;")
        toolbar.addWidget(self._title_label)

        # Modulnamen bleiben als Identifier \u2014 "All" wird zur Anzeige
        # uebersetzt, der gespeicherte Filter-State haelt aber den
        # internen "All"-Identifier.
        self._filter_combo = QComboBox()
        self._filter_combo.addItems([
            "All",
            "App", "Bootstrap",
            "Genre", "Cover", "MP3Gain",
            "Export", "Auto-Cue", "DuplicateChecker", "Watcher",
            "Download", "Finder",
            "Settings",
        ])
        # Min/Max statt setFixedWidth: unterhalb ~1275px Fensterbreite muessen
        # die Filter-Widgets schrumpfen koennen — QHBoxLayout kann Fixed-Width-
        # Widgets nicht komprimieren, sie wuerden sich sonst ueberlappen
        # (MainWindow-Minimum ist 1100px, Sidebar fix 260px).
        self._filter_combo.setMinimumWidth(90)
        # KEINE Obergrenze fuer den Modul-Filter: die Eintraege sind eine feste
        # Liste, sein sizeHint ist also begrenzt. Die fruehere Kappung auf
        # 150 px folgte der Schrift nicht und schnitt ab font_status 13 den
        # laengsten Eintrag ab ("DuplicateChecke", 14.11.2026). Der Stretch am
        # Zeilenende haelt die Combo auf ihrem sizeHint.
        self._filter_combo.setToolTip(t("Nach Modul filtern"))
        self._filter_combo.currentTextChanged.connect(self._on_filter_changed)
        toolbar.addWidget(self._filter_combo)

        # Track-Filter: wird zur Laufzeit befuellt — jeder Track, der aus der
        # Spotify-Playlist verarbeitet wird und Logzeilen erzeugt, erscheint
        # hier als "Artist - Titel". "All" ist wie beim Modul-Filter der
        # interne Identifier.
        self._track_combo = QComboBox()
        self._track_combo.addItem("All")
        self._track_combo.setMinimumWidth(120)
        self._track_combo.setMaximumWidth(220)
        # Lange "Artist - Titel"-Labels: Popup-Liste breiter als die
        # (ggf. geschrumpfte) Combo selbst, damit die Namen lesbar bleiben.
        self._track_combo.view().setMinimumWidth(280)
        self._track_combo.setToolTip(t("Nach Track filtern"))
        self._track_combo.currentTextChanged.connect(self._on_track_changed)
        toolbar.addWidget(self._track_combo)

        self._search_input = QLineEdit()
        self._search_input.setPlaceholderText(t("Filter..."))
        self._search_input.setMinimumWidth(100)
        self._search_input.setMaximumWidth(200)
        self._search_input.textChanged.connect(self._on_search_changed)
        toolbar.addWidget(self._search_input)

        toolbar.addStretch()

        self._bottom_btn = QPushButton(t("\u2193 Ende"))
        self._bottom_btn.setToolTip(t("Zum Ende der Konsole scrollen"))
        self._bottom_btn.clicked.connect(self.scroll_to_bottom)
        toolbar.addWidget(self._bottom_btn)

        self._clear_btn = QPushButton(t("Clear"))
        self._clear_btn.clicked.connect(self.clear)
        toolbar.addWidget(self._clear_btn)

        self._export_btn = QPushButton(t("Export"))
        self._export_btn.clicked.connect(self._export_log)
        toolbar.addWidget(self._export_btn)

        layout.addLayout(toolbar)

        # Log Text
        self._text = QTextEdit()
        self._text.setReadOnly(True)
        self._text.setObjectName("logText")
        layout.addWidget(self._text)

    @Slot(str, str, str, str, str)
    def append_log(self, timestamp: str, module: str, message: str, level: str = "", track: str = ""):
        """Fuegt einen Log-Eintrag hinzu.

        level: "" (default Farbe) oder Key aus LEVEL_COLORS (z.B. "alert" -> rot).
        track: "" (keine Zuordnung) oder "Artist - Titel" — neue Tracks werden
        automatisch ins Track-Dropdown einsortiert.
        Beginnt message mit TRANSIENT_PREFIX, ist sie eine Statuszeile und
        ersetzt die vorige Statuszeile desselben Moduls (_replace_transient).
        """
        transient = message.startswith(TRANSIENT_PREFIX)
        if transient:
            message = message[len(TRANSIENT_PREFIX):]
            if self._replace_transient(timestamp, module, message, level, track):
                return
        self._all_entries.append((timestamp, module, message, level, track, transient))
        self._register_track(track)
        if self._matches_filter(module, message, track):
            self._append_formatted(timestamp, module, message, level)

    def _replace_transient(self, timestamp, module, message, level, track) -> bool:
        """Ersetzt die letzte Statuszeile DESSELBEN Moduls durch die neue (ein
        Countdown tickt so in-place weiter) — auch wenn inzwischen Zeilen
        anderer Module dazwischenliegen (paralleler Lauf, Review 25.10.2026):
        die Statuszeile wandert dann ans Ende, wie im Terminal die unterste
        Zeile. Die erste NORMALE Zeile desselben Moduls beendet die Suche —
        dann war die Pause vorbei. False = nichts zu ersetzen, der Aufrufer
        haengt normal an."""
        for i in range(len(self._all_entries) - 1, -1, -1):
            _ts, mod, old_msg, _lvl, old_track, old_transient = self._all_entries[i]
            if mod != module:
                continue
            if not old_transient:
                return False
            old_visible = self._matches_filter(mod, old_msg, old_track)
            later_visible = any(
                self._matches_filter(m, msg, trk)
                for _t, m, msg, _l, trk, _tr in self._all_entries[i + 1:]
            )
            del self._all_entries[i]
            self._all_entries.append((timestamp, module, message, level, track, True))
            self._register_track(track)
            if old_visible and later_visible:
                # Die alte Zeile sitzt mitten im Text — komplett neu rendern.
                self._rebuild()
                return True
            if old_visible:
                self._remove_last_line()
            if self._matches_filter(module, message, track):
                self._append_formatted(timestamp, module, message, level)
            return True
        return False

    def _remove_last_line(self):
        """Entfernt die zuletzt gerenderte Zeile (samt Zeilenumbruch) aus dem
        Textfeld. Jede Zeile endet mit '\\n' — der Cursor steht am Ende in
        einem leeren Block, der Block davor ist die letzte Zeile."""
        cursor = self._text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock,
                            QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()

    def clear(self):
        self._all_entries.clear()
        self._text.clear()
        # Track-Dropdown zuruecksetzen — die Tracks des letzten Runs sind
        # ohne Log-Eintraege wertlos. blockSignals verhindert einen
        # _rebuild-Trigger durch den programmatischen Reset.
        self._known_tracks.clear()
        self._track_keys.clear()
        self._track_combo.blockSignals(True)
        self._track_combo.clear()
        self._track_combo.addItem("All")
        self._track_combo.setCurrentIndex(0)
        self._track_combo.blockSignals(False)
        self._current_track = "All"

    @Slot(list)
    def register_tracks(self, tracks: list):
        """Registriert Playlist-Tracks vorab im Dropdown. Die Playlist wird
        beim Run-Start komplett gefetcht — der Filter soll sofort alle Tracks
        anbieten, nicht erst wenn ein Track Logzeilen erzeugt."""
        for track in tracks:
            self._register_track(track)

    def _register_track(self, track: str):
        """Nimmt einen neuen Track alphabetisch ins Dropdown auf. Bei
        parallelen Finder-Threads ist die Ankunftsreihenfolge durcheinander —
        alphabetisch findet man einen Track in langen Playlists wieder."""
        if not track or track in self._known_tracks:
            return
        self._known_tracks.add(track)
        # Position per Bisektion auf der mitgefuehrten Schluesselliste — NICHT
        # per itemText()-Schleife ueber das Dropdown: die war quadratisch und
        # liess die GUI beim Eintreffen einer grossen Playlist ruckeln (~30 ms
        # bei 300, ~250 ms bei 1000 Tracks; 12.11.2026). bisect_right haelt
        # die bisherige Regel: hinter alle Eintraege mit gleichem oder
        # kleinerem Schluessel.
        key = track.casefold()
        pos = bisect.bisect_right(self._track_keys, key)
        self._track_keys.insert(pos, key)
        self._track_combo.insertItem(pos + 1, track)  # Index 0 = "All"

    def scroll_to_bottom(self):
        """Springt ans Ende der Konsole."""
        scrollbar = self._text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        cursor = self._text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._text.setTextCursor(cursor)
        self._text.ensureCursorVisible()

    def _matches_filter(self, module: str, message: str, track: str) -> bool:
        if self._current_filter != "All" and module != self._current_filter:
            return False
        if self._current_track != "All" and track != self._current_track:
            return False
        if self._search_text and self._search_text.lower() not in message.lower():
            return False
        return True

    def _on_filter_changed(self, text: str):
        self._current_filter = text
        self._rebuild()

    def _on_track_changed(self, text: str):
        self._current_track = text
        self._rebuild()

    def _on_search_changed(self, text: str):
        self._search_text = text
        self._rebuild()

    def _rebuild(self):
        self._text.clear()
        for ts, mod, msg, lvl, trk, _transient in self._all_entries:
            if self._matches_filter(mod, msg, trk):
                self._append_formatted(ts, mod, msg, lvl)

    def _append_formatted(self, timestamp: str, module: str, message: str, level: str = ""):
        # Auto-scroll check BEFORE insert — after insert the maximum has
        # already grown, so value < maximum even though the user was at the
        # bottom.
        scrollbar = self._text.verticalScrollBar()
        at_bottom = scrollbar.value() >= scrollbar.maximum() - 20

        cursor = self._text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)

        # Timestamp
        ts_fmt = QTextCharFormat()
        ts_fmt.setForeground(QColor("#5e5e5e"))
        cursor.insertText(f"{timestamp} ", ts_fmt)

        # Module tag
        color = MODULE_COLORS.get(module, "#7a7a8a")
        mod_fmt = QTextCharFormat()
        mod_fmt.setForeground(QColor(color))
        mod_fmt.setFontWeight(700)
        cursor.insertText(f"[{module}] ", mod_fmt)

        # Message — Farbe abhaengig vom Level. Bei "alert" zusaetzlich bold,
        # damit die Zeile in einer wall of text wirklich heraussticht.
        msg_fmt = QTextCharFormat()
        msg_color = LEVEL_COLORS.get(level, DEFAULT_MSG_COLOR)
        msg_fmt.setForeground(QColor(msg_color))
        if level == "alert":
            msg_fmt.setFontWeight(700)
        cursor.insertText(f"{message}\n", msg_fmt)

        if at_bottom:
            scrollbar.setValue(scrollbar.maximum())

    def _export_log(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, t("Log exportieren"), "musicautomate_log.txt", "Text (*.txt)"
        )
        if path:
            with open(path, "w", encoding="utf-8") as f:
                for ts, mod, msg, lvl, trk, _transient in self._all_entries:
                    tag = f" !{lvl}" if lvl else ""
                    track_tag = f" <{trk}>" if trk else ""
                    f.write(f"{ts} [{mod}{tag}]{track_tag} {msg}\n")

    def retranslate(self):
        """Wird vom MainWindow nach einem Sprachwechsel aufgerufen."""
        self._title_label.setText(t("Log"))
        self._filter_combo.setToolTip(t("Nach Modul filtern"))
        self._track_combo.setToolTip(t("Nach Track filtern"))
        self._search_input.setPlaceholderText(t("Filter..."))
        self._bottom_btn.setText(t("↓ Ende"))
        self._bottom_btn.setToolTip(t("Zum Ende der Konsole scrollen"))
        self._clear_btn.setText(t("Clear"))
        self._export_btn.setText(t("Export"))
