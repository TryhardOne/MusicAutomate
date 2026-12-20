"""
MP3Gain Page - Lautstärke-Normalisierung via mp3gain CLI.
"""

import os

from PySide6.QtWidgets import QLabel, QTableWidget, QTableWidgetItem, QHeaderView
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor

from musicautomate.gui.pages.base_page import BasePage
from musicautomate.gui.widgets.beatport_widgets import (
    install_badges, install_pills, COVER_STATUS_BADGES, EXPORT_DIR_BADGES,
    EXPORT_NEW_BADGES, GENRE_SOURCE_BADGES, MP3GAIN_STATUS_BADGES, MATCH_BADGES,
)
from musicautomate.gui.widgets.auto_row_table import (
    AutoRowTable, SortKeyItem, SORT_KEY_ROLE,
)
from musicautomate.gui.widgets.workers import MP3GainWorker
from musicautomate.core.mp3gain import MP3Gain
from musicautomate.core.config import Config
from musicautomate.core.i18n import t
from musicautomate.gui.styles import BEATPORT_GREEN

# Farbe der Spalte "Anpassung (dB)", wenn mp3gain etwas veraendert hat
# (11.10.2026): Anhebung gruen (App-Akzent), Absenkung bernstein — bewusst
# nicht rot, eine Absenkung ist kein Fehler. 0.0 dB bleibt in Standardfarbe.
GAIN_UP_COLOR = BEATPORT_GREEN
GAIN_DOWN_COLOR = "#ffb020"


def _change_item(text: str, value) -> SortKeyItem:
    """Item fuer "Anpassung (dB)": wie _num_item, zusaetzlich eingefaerbt,
    wenn der Wert ungleich 0 ist (`text` "-" = kein Wert, keine Farbe)."""
    item = _num_item(text, value)
    if text != "-" and isinstance(value, (int, float)) and value != 0:
        item.setForeground(QBrush(QColor(GAIN_UP_COLOR if value > 0 else GAIN_DOWN_COLOR)))
    return item


def _db_text(value, signed: bool = False) -> str:
    """dB-Wert fuer die Tabelle; None/Nicht-Zahl -> '-'."""
    if not isinstance(value, (int, float)):
        return "-"
    return f"{value:+.1f}" if signed else f"{value:.1f}"


def _num_item(text: str, value) -> SortKeyItem:
    """Zellen-Item fuer numerische Spalten (Groesse/dB): zeigt `text`, sortiert
    aber nach dem Zahlenwert. Der "-"-Platzhalter (kein Wert) sortiert vor
    allen Zahlen — als Text wuerde z.B. "10.1" < "2.5" und "-" saehe wie ein
    Vorzeichen aus."""
    item = SortKeyItem(text)
    if text != "-" and isinstance(value, (int, float)):
        item.setData(SORT_KEY_ROLE, float(value))
    else:
        item.setData(SORT_KEY_ROLE, float("-inf"))
    return item


class MP3GainPage(BasePage):
    MODULE_NAME = "MP3Gain"
    WATCHES_MUSIC_DIR = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scanned_files = []
        self._mp3gain_available = True
        # Messergebnisse je Dateiname (Vorher/Nachher/Anpassung/Status). mp3gain
        # veraendert die Dateien -> der Verzeichniswaechter feuert -> Auto-
        # Discovery liest neu ein. Ohne diese Persistenz wuerde der Re-Scan die
        # frisch gemessenen Spalten wieder auf "-" zuruecksetzen.
        self._results_by_filename: dict[str, dict] = {}
        self._last_summary = ""
        self._setup_ui()

    def _setup_ui(self):
        self._make_header(
            t("\U0001f50a  MP3Gain"),
            t("Hebt jede MP3-Datei auf maximale Lautstärke ohne Clipping an")
        )

        # Buttons
        btn_row = self._make_button_row([
            (t("\u25b6  Ausführen"), "execBtn", self._execute),
            (t("\u23f9  Stop"), "stopBtn", self._stop),
        ])
        self._layout.addLayout(btn_row)
        self._btn_execBtn.setEnabled(False)
        self._btn_stopBtn.setEnabled(False)

        # Progress
        self._progress = self._make_progress_bar()

        # Status
        self._status = QLabel(t("Bereit"))
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)  # Statuszeile sitzt im Hero

        # Results table. AutoRowTable: Zeilenhöhe folgt font_table.
        self._table = AutoRowTable()
        self._table.setColumnCount(6)
        self._table.setHorizontalHeaderLabels([
            t("Datei"), t("Größe (MB)"), t("Vorher (dB)"), t("Nachher (dB)"), t("Anpassung (dB)"), t("Status"),
        ])
        install_badges(self._table, {5: MP3GAIN_STATUS_BADGES})
        # Groesse, dB-Werte und Status mittig, Datei linksbuendig (Stand 01.12.2026).
        self._table.set_centered_columns({1, 2, 3, 4, 5})
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 6):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self._table.enable_persistent_widths(
            "mp3gain", ("file", "size", "before", "after", "change", "status"))
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        # Klick-Sortierung; Default: "Datei" aufsteigend — wie gehabt.
        self._table.enable_click_sort(default_col=0)
        # Shift+Entf: selektierte Dateien in den Papierkorb. Der
        # Verzeichniswaechter laedt die Tabelle danach automatisch neu.
        self._table.enable_shift_delete(self._on_delete_rows)
        self._layout.addWidget(self._table, 1)

        # Availability check
        mp3gain = MP3Gain()
        if not mp3gain.is_available():
            self._mp3gain_available = False
            self._status.setText(t("mp3gain.exe nicht gefunden - bitte Pfad in Einstellungen prüfen"))
            self._status.setStyleSheet("color: #ff5c5c;")

    def _discovery_scan_fn(self):
        music_dir = Config()["music_dir"]

        def scan(cancel):
            if not music_dir or not os.path.isdir(music_dir):
                return None
            return MP3Gain().scan(music_dir)

        return scan

    def _on_discovery_started(self):
        self._status.setText(t("Lade Dateien..."))

    def _populate_from_payload(self, payload):
        self._table.setRowCount(0)
        self._scanned_files = payload or []
        if payload is None:
            self._status.setText(t("Neue Tracks Verzeichnis nicht konfiguriert oder nicht vorhanden"))
            self._btn_execBtn.setEnabled(False)
            return

        for entry in self._scanned_files:
            row = self._table.rowCount()
            self._table.insertRow(row)
            self._table.setItem(row, 0, QTableWidgetItem(entry["filename"]))
            self._table.setItem(row, 1, _num_item(str(entry["size_mb"]), entry.get("size_mb")))
            # Messwerte des letzten Laufs (core/mp3gain MP3GAIN_RESULTS_FILE):
            # Vorher/Nachher/Anpassung stehen so auch nach dem Neustart in der
            # Tabelle, nicht nur "Bereits analysiert" (Stand 01.11.2026).
            last = entry.get("last_result") or {}
            before, after, applied = last.get("before_db"), last.get("after_db"), last.get("applied_db")
            self._table.setItem(row, 2, _num_item(_db_text(before), before))
            self._table.setItem(row, 3, _num_item(_db_text(after), after))
            self._table.setItem(row, 4, _change_item(_db_text(applied, signed=True), applied))
            status_text = t("Bereits analysiert") if entry.get("analyzed") else t("Ausstehend")
            self._table.setItem(row, 5, QTableWidgetItem(status_text))
            self._table.set_row_key(row, row)

        # In dieser Session bereits gemessene Dateien wiederherstellen, damit
        # eine Auto-Discovery die Vorher/Nachher/Anpassung-Spalten nicht platt
        # macht. list(...) wegen Mutation in _apply_result_to_table.
        any_restored = False
        for r in list(self._results_by_filename.values()):
            if self._apply_result_to_table(r):
                any_restored = True
        self._table.reapply_sort()

        count = len(self._scanned_files)
        if not self._mp3gain_available:
            self._status.setText(t("mp3gain.exe nicht gefunden - bitte Pfad in Einstellungen prüfen"))
            self._btn_execBtn.setEnabled(False)
        elif any_restored and self._last_summary:
            # Nach einem Lauf: Zusammenfassung behalten statt zum
            # 'Klicke Ausführen'-Prompt zurueckzuspringen (die Spalten sind ja
            # noch gefuellt).
            self._status.setText(self._last_summary)
            self._btn_execBtn.setEnabled(count > 0)
        else:
            self._status.setText(
                t("{count} MP3-Dateien gefunden. Klicke 'Ausführen' zum Normalisieren.").format(count=count)
            )
            self._btn_execBtn.setEnabled(count > 0)

    def _execute(self):
        if not self._scanned_files:
            return

        # Frischer Lauf -> alte Messergebnisse verwerfen; sie werden track-fuer-
        # track via _apply_result_to_table neu aufgebaut.
        self._results_by_filename.clear()
        self._last_summary = ""

        self._btn_execBtn.setEnabled(False)
        self._btn_stopBtn.setEnabled(True)
        self._progress_reset(self._progress)
        self._status.setText(t("Normalisiere..."))

        self._worker = MP3GainWorker(self._scanned_files)
        self._worker.log_message.connect(self._on_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.track_result.connect(self._on_track_result)
        self._worker.finished_result.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _stop(self):
        if self._worker:
            self._worker.cancel()
        self._show_stopping()

    def _on_log(self, msg: str):
        self._log(msg)

    def _on_progress(self, current: int, total: int):
        self._progress.setMaximum(total)
        self._progress.setValue(current)
        self._set_progress_text(
            t("Verarbeite {current}/{total}...").format(current=current, total=total)
        )

    def _on_track_result(self, r: dict):
        """Live-Update der Tabellenzeile sobald ein Track fertig verarbeitet
        ist — vorher/nachher/anpassung erscheinen direkt, nicht erst am Ende."""
        self._apply_result_to_table(r)

    def _apply_result_to_table(self, r: dict) -> bool:
        """Schreibt ein Track-Result in die passende Tabellenzeile und merkt es
        in _results_by_filename. Gibt True zurueck, wenn eine Zeile getroffen
        wurde (fuer die Status-Logik in _populate_from_payload)."""
        filename = r.get("filename")
        if not filename:
            return False
        self._results_by_filename[filename] = r
        for row in range(self._table.rowCount()):
            cell = self._table.item(row, 0)
            if cell is None or cell.text() != filename:
                continue

            status = r.get("status")
            before = r.get("before_db")
            after = r.get("after_db")
            applied = r.get("applied_db")

            before_text = f"{before:.1f}" if isinstance(before, (int, float)) else "-"
            after_text = f"{after:.1f}" if isinstance(after, (int, float)) else "-"
            applied_text = (
                f"{applied:+.1f}" if isinstance(applied, (int, float)) else "-"
            )

            if status == "ok":
                status_text = t("OK")
            elif status == "skipped":
                status_text = t("Keine Änderung")
            elif status == "already":
                # Gemerkte Messwerte (falls vorhanden) bleiben stehen — der
                # Lauf hat den Track nur uebersprungen, nicht neu gemessen.
                status_text = t("Bereits analysiert")
            else:
                status_text = t("Fehler: {err}").format(err=r.get("error", "?"))
                before_text = after_text = applied_text = "-"

            self._table.setItem(row, 2, _num_item(before_text, before))
            self._table.setItem(row, 3, _num_item(after_text, after))
            self._table.setItem(row, 4, _change_item(applied_text, applied))
            self._table.setItem(row, 5, QTableWidgetItem(status_text))
            return True
        return False

    def _on_finished(self, result: dict):
        # Nach einem Stop ist der Lauf nicht "fertig": gelb + "Abgebrochen"
        # (der Core meldet aborted, wenn die Schleife per Stop endete).
        aborted = self._run_aborted(result)
        self._btn_stopBtn.setEnabled(False)
        self._btn_execBtn.setEnabled(True)
        self._progress_done(self._progress, success=not aborted)

        processed = result.get("processed", 0)
        skipped = result.get("skipped", 0)
        already = result.get("already", 0)
        errors = result.get("errors", [])
        total = result.get("total", 0)

        self._last_summary = t(
            "Abgebrochen: {processed} angepasst, {skipped} unverändert, {already} bereits, {n_errors} Fehler (von {total} Dateien)"
            if aborted else
            "Fertig: {processed} angepasst, {skipped} unverändert, {already} bereits, {n_errors} Fehler (von {total} Dateien)"
        ).format(
            processed=processed, skipped=skipped, already=already, n_errors=len(errors), total=total,
        )
        self._status.setText(self._last_summary)

        # Sicherheitsnetz: falls track_result-Signale (z.B. wegen Worker-
        # Abbruch) nicht alle Zeilen erreicht haben, am Ende noch mal
        # ueber alle Results buegeln.
        for r in result.get("results", []):
            self._apply_result_to_table(r)

    def _on_error(self, msg: str):
        self._btn_stopBtn.setEnabled(False)
        self._btn_execBtn.setEnabled(True)
        self._progress_done(self._progress, success=False)
        self._status.setText(t("Fehler: {msg}").format(msg=msg))
        self._log(t("FEHLER: {msg}").format(msg=msg))

    def _on_cell_double_clicked(self, row: int, col: int):
        # Row-Key statt Zeilenindex: die Tabelle kann sortiert sein.
        key = self._table.row_key(row)
        if col == 0 and isinstance(key, int) and 0 <= key < len(self._scanned_files):
            self._open_file(self._scanned_files[key]["filepath"])

    def _preview_queue(self):
        return self._queue_from_table(
            self._table,
            lambda k: self._scanned_files[k]["filepath"]
            if isinstance(k, int) and 0 <= k < len(self._scanned_files) else None,
        )

    def _on_delete_rows(self, keys: list):
        # Shift+Entf -> Papierkorb (BasePage-Helfer); Keys sind Indizes in
        # _scanned_files.
        self._delete_rows_to_trash(
            keys,
            lambda k: self._scanned_files[k]["filepath"]
            if isinstance(k, int) and 0 <= k < len(self._scanned_files) else None,
        )
