"""
Cover Page - Cover Art Fetcher via Spotify.
Zeigt alle Tracks mit Cover-Thumbnail, Status und Aktion.
"""

import os
from pathlib import Path

from PySide6.QtWidgets import QLabel, QTableWidget, QTableWidgetItem, QHeaderView
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QPixmap, QImage, QIcon

from musicautomate.gui.pages.base_page import BasePage
from musicautomate.gui.widgets.beatport_widgets import (
    install_badges, install_pills, COVER_STATUS_BADGES, EXPORT_DIR_BADGES,
    EXPORT_NEW_BADGES, GENRE_SOURCE_BADGES, MP3GAIN_STATUS_BADGES, MATCH_BADGES,
)
from musicautomate.gui.widgets.auto_row_table import AutoRowTable
from musicautomate.gui.widgets.workers import CoverWorker
from musicautomate.core.audio_formats import AUDIO_EXTENSIONS as _AUDIO_EXTENSIONS
from musicautomate.core.config import Config
from musicautomate.core.cover_fetcher import CoverArtFetcher
from musicautomate.core.i18n import t

COVER_SIZE = 100  # px

# Beim Öffnen gelistete Dateien — entspricht dem rekursiven Scan des
# CoverWorkers (CoverArtFetcher._find_audio_files); Quelle: core/audio_formats
# (MP3, FLAC, WAV, AIFF).
AUDIO_EXTENSIONS = set(_AUDIO_EXTENSIONS)


class CoverPage(BasePage):
    MODULE_NAME = "Cover"
    WATCHES_MUSIC_DIR = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self._file_paths: list[Path] = []
        self._setup_ui()

    def _setup_ui(self):
        self._make_header(
            t("\U0001f3a8  Cover Art Fetcher"),
            t("Sucht und repariert Cover Art via Spotify")
        )

        # Buttons
        btn_row = self._make_button_row([
            (t("\u25b6  Start"), "startBtn", self._start),
            (t("\u23f9  Stop"), "stopBtn", self._stop),
        ])
        self._layout.addLayout(btn_row)
        self._btn_stopBtn.setEnabled(False)

        # Progress
        self._progress = self._make_progress_bar()

        # Status
        self._status = QLabel(t("Bereit"))
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)  # Statuszeile sitzt im Hero

        # Results table: Cover | Datei | Status | Aktion. AutoRowTable mit
        # Cover-Höhe als Untergrenze — Text wächst nur, falls die Schrift das
        # Cover übersteigt.
        self._table = AutoRowTable(min_row_height=COVER_SIZE + 6)
        self._table.setColumnCount(4)
        self._table.setHorizontalHeaderLabels([t("Cover"), t("Datei"), t("Status"), t("Aktion")])
        install_badges(self._table, {2: COVER_STATUS_BADGES})
        # Cover und Status mittig, Datei und Aktion linksbuendig (Stand 01.12.2026).
        self._table.set_centered_columns({0, 2})
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._table.setColumnWidth(0, COVER_SIZE + 12)
        self._table.enable_persistent_widths("cover", ("cover", "file", "status", "action"))
        # Cover-Spalte: nicht per Maus verstellbar, aber nie schmaler als ihr
        # Inhalt. COVER_SIZE + 12 reichte nicht — das Zell-Padding des Themes
        # (12 px links) schob das 100-px-Bild 4 px ueber den rechten
        # Spaltenrand; die Kopfzeile waechst ausserdem mit der Tabellen-Schrift.
        self._table.fit_fixed_column(0, COVER_SIZE + 12, content=True)
        self._table.setIconSize(QSize(COVER_SIZE, COVER_SIZE))
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        # Klick-Sortierung; Default: "Datei" aufsteigend — wie gehabt. Die
        # Cover-Spalte ist reines Icon, nicht sortierbar.
        self._table.enable_click_sort(default_col=1, no_sort_cols={0})
        # Shift+Entf: selektierte Dateien in den Papierkorb. Der
        # Verzeichniswaechter laedt die Tabelle danach automatisch neu.
        self._table.enable_shift_delete(self._on_delete_rows)
        self._layout.addWidget(self._table, 1)

    def _discovery_scan_fn(self):
        music_dir = Config()["music_dir"]

        def scan(cancel):
            # Cover-Bytes im Thread dekodieren + skalieren (QImage ist
            # thread-safe, QPixmap NICHT). Der Main-Thread macht nur noch das
            # billige QPixmap.fromImage — so hängt die GUI nicht.
            out = []
            if music_dir and os.path.isdir(music_dir):
                files = sorted(
                    f for f in Path(music_dir).rglob("*")
                    if f.suffix.lower() in AUDIO_EXTENSIONS
                )
                for filepath in files:
                    if cancel():
                        break
                    data = CoverArtFetcher.extract_cover(str(filepath))
                    image = None
                    if data:
                        qi = QImage()
                        if qi.loadFromData(data):
                            image = qi.scaled(
                                COVER_SIZE, COVER_SIZE,
                                Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation,
                            )
                    out.append((str(filepath), image))
            return out

        return scan

    def _on_discovery_started(self):
        self._status.setText(t("Lade Dateien..."))

    def _populate_from_payload(self, payload):
        """Baut die Tabelle aus dem im Thread gesammelten (Pfad, QImage)-Payload."""
        self._table.setRowCount(0)
        self._file_paths.clear()
        for path_str, image in (payload or []):
            filepath = Path(path_str)
            row = self._table.rowCount()
            self._table.insertRow(row)
            self._file_paths.append(filepath)

            cover_item = QTableWidgetItem()
            has_cover = image is not None and not image.isNull()
            if has_cover:
                cover_item.setIcon(QIcon(QPixmap.fromImage(image)))
            self._table.setItem(row, 0, cover_item)
            self._table.setItem(row, 1, QTableWidgetItem(filepath.name))
            if has_cover:
                self._table.setItem(row, 2, QTableWidgetItem(t("✔ Cover vorhanden")))
                self._table.setItem(row, 3, QTableWidgetItem(""))
            else:
                self._table.setItem(row, 2, QTableWidgetItem(t("✘ Kein Cover")))
                self._table.setItem(row, 3, QTableWidgetItem(t("'Start' sucht auf Spotify")))
            self._table.set_row_key(row, len(self._file_paths) - 1)
        self._table.reapply_sort()

        count = len(self._file_paths)
        if count:
            self._status.setText(t("{count} Dateien gefunden").format(count=count))
        else:
            self._status.setText(t("Keine Dateien im Verzeichnis"))

    def _start(self):
        music_dir = Config()["music_dir"]
        self._set_running(True)
        self._progress_reset(self._progress)
        self._table.setRowCount(0)
        self._file_paths.clear()
        self._status.setText(t("Scanne..."))

        self._worker = CoverWorker(music_dir)
        self._worker.log_message.connect(self._on_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.phase.connect(self._on_phase)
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

    def _on_phase(self, key: str):
        """CoverWorker.phase: Nachphase ohne eigenen Zaehler. Nach der letzten
        Spotify-Suche (M/M) dekodiert der Worker noch die Vorschaubilder ALLER
        Dateien — die Anzeige stand solange auf "M / M" mit voller Leiste,
        als waere der Lauf fertig (10.11.2026)."""
        if key == "thumbnails":
            self._set_run_phase(t("Lade Vorschaubilder..."))

    def _on_finished(self, result: dict):
        # Nach einem Stop ist der Lauf nicht "fertig": gelb + "Abgebrochen".
        aborted = self._run_aborted(result)
        self._set_running(False)
        self._progress_done(self._progress, success=not aborted)
        found = result.get("found", 0)
        not_found = result.get("not_found", 0)
        errors = result.get("error", 0)
        skipped = result.get("skipped", 0)
        key = (
            "Abgebrochen: {found} eingebettet, {not_found} nicht gefunden, {skipped} bereits OK, {errors} Fehler"
            if aborted else
            "Fertig: {found} eingebettet, {not_found} nicht gefunden, {skipped} bereits OK, {errors} Fehler"
        )
        self._status.setText(
            t(key).format(found=found, not_found=not_found, skipped=skipped, errors=errors)
        )

        # Populate table from structured file results. Das Cover-Thumbnail wurde
        # bereits im Worker-Thread dekodiert (entry["thumb"], QImage) — hier nur
        # noch billig per QPixmap.fromImage anzeigen, kein Disk-Read/Decode auf
        # dem GUI-Thread mehr.
        file_results = result.get("files", [])
        for entry in file_results:
            filepath = Path(entry["filepath"])
            status = entry["status"]
            self._add_row(filepath, status, entry.get("thumb"))
        self._table.reapply_sort()

    def _make_cover_item(self, thumb) -> QTableWidgetItem:
        """Baut ein Tabellen-Item mit dem im Worker vordekodierten Cover-Thumbnail
        (QImage) als Icon (leeres Icon, wenn None/leer)."""
        cover_item = QTableWidgetItem()
        if thumb is not None and not thumb.isNull():
            cover_item.setIcon(QIcon(QPixmap.fromImage(thumb)))
        return cover_item

    def _add_row(self, filepath: Path, status: str, thumb=None):
        row = self._table.rowCount()
        self._table.insertRow(row)
        self._file_paths.append(filepath)

        # Col 0: Cover thumbnail (im Worker-Thread vordekodiert)
        self._table.setItem(row, 0, self._make_cover_item(thumb))

        # Col 1: Dateiname
        self._table.setItem(row, 1, QTableWidgetItem(filepath.name))

        # Col 2: Status
        status_map = {
            "ok": t("\u2714 OK"),
            "found": t("\u2714 Eingebettet"),
            "not_found": t("\u2718 Nicht gefunden"),
            "error": t("\u26a0 Fehler"),
        }
        self._table.setItem(row, 2, QTableWidgetItem(status_map.get(status, status)))

        # Col 3: Aktion
        action_map = {
            "ok": t("Bereits vorhanden"),
            "found": t("Cover von Spotify geholt"),
            "not_found": t("Kein Spotify-Match"),
            "error": t("Verarbeitung fehlgeschlagen"),
        }
        self._table.setItem(row, 3, QTableWidgetItem(action_map.get(status, "")))
        self._table.set_row_key(row, len(self._file_paths) - 1)

    def _on_cell_double_clicked(self, row: int, col: int):
        # Row-Key statt Zeilenindex: die Tabelle kann sortiert sein.
        key = self._table.row_key(row)
        if col == 1 and isinstance(key, int) and 0 <= key < len(self._file_paths):
            self._open_file(self._file_paths[key])

    def _preview_queue(self):
        return self._queue_from_table(
            self._table,
            lambda k: self._file_paths[k]
            if isinstance(k, int) and 0 <= k < len(self._file_paths) else None,
        )

    def _on_delete_rows(self, keys: list):
        # Shift+Entf -> Papierkorb (BasePage-Helfer); Keys sind _file_paths-Indizes.
        self._delete_rows_to_trash(
            keys,
            lambda k: self._file_paths[k]
            if isinstance(k, int) and 0 <= k < len(self._file_paths) else None,
        )

    def _on_error(self, msg: str):
        self._set_running(False)
        self._progress_done(self._progress, success=False)
        self._status.setText(t("Fehler: {msg}").format(msg=msg))
        self._log(t("FEHLER: {msg}").format(msg=msg))
