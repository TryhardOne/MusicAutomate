"""
Download Page - Tracks von Spotify-Playlist herunterladen via Zotify.

Panel "Heruntergeladene Dateien" eingeklappt (19.12.2026: wie das
Upgrades-Panel des Finders nicht sichtbar, sondern nur bei Bedarf
ausklappbar): unter der Playlist steht nur noch die Kopfzeile des Panels
(Pfeil, Titel, Zahl der Zeilen der Tabelle); ein Klick darauf klappt die
Tabelle aus, der naechste wieder ein. Ein Download klappt sie nicht von
selbst aus (gui/widgets/collapsible_panel.py,
tests/test_collapsed_bottom_panels.py).
"""

from pathlib import Path

from PySide6.QtWidgets import (
    QLabel, QVBoxLayout, QTableWidget, QTableWidgetItem,
    QHeaderView, QSplitter, QWidget,
)
from PySide6.QtCore import Qt, QTimer

from musicautomate.gui.pages.spotify_page import SpotifyPlaylistPage
from musicautomate.gui.widgets.beatport_widgets import (
    install_badges, install_pills, COVER_STATUS_BADGES, EXPORT_DIR_BADGES,
    EXPORT_NEW_BADGES, GENRE_SOURCE_BADGES, MP3GAIN_STATUS_BADGES, MATCH_BADGES,
)
from musicautomate.gui.widgets.auto_row_table import (
    AutoRowTable, SortKeyItem, SORT_KEY_ROLE,
)
from musicautomate.gui.widgets.workers import DownloadWorker, LoginWorker
from musicautomate.gui.widgets.playlist_table import PlaylistTable
from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
from musicautomate.gui.widgets.collapsible_panel import CollapsiblePanel
from musicautomate.gui.styles import PLAYLIST_TILES
from musicautomate.core.config import Config
from musicautomate.core.i18n import t


class DownloadPage(SpotifyPlaylistPage):
    MODULE_NAME = "Download"
    # Aufteilung Playlist : AUSGEKLAPPTES Panel "Heruntergeladene Dateien",
    # solange der Nutzer den Griff dazwischen nicht gezogen hat — dieselbe
    # wie zu der Zeit, als das Panel immer sichtbar war (bis 19.12.2026).
    RESULTS_SPLIT = (400, 260)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._file_paths: list[Path] = []
        # Erstlogin, der noch auf das Anzeigen des Fensters wartet (siehe refresh).
        self._first_login_on_show = False
        self._setup_ui()

    def refresh(self):
        # Basis: URL aus der Config + Playlist-Vorschau im Hintergrund laden.
        super().refresh()
        # Als STARTSEITE (erstes Modul der Reihenfolge) laeuft refresh() schon
        # in MainWindow.prepare_for_show() — waehrend des Splash, bevor das
        # Fenster steht. Der Erstlogin oeffnet einen Browser; der soll nicht
        # vor dem Programmfenster erscheinen. Dann erst mit dem Anzeigen
        # starten (showEvent). Im sichtbaren Fenster (Tab-Klick) und ohne
        # Hauptfenster (eigenstaendige Seite) wie gehabt sofort.
        window = self.window()
        if window is not self and not window.isVisible():
            self._first_login_on_show = True
            return
        self._maybe_first_login()

    def showEvent(self, event):
        super().showEvent(event)
        if self._first_login_on_show:
            self._first_login_on_show = False
            # Nach dem ersten Frame, nicht mitten im Show-Event.
            QTimer.singleShot(0, self, self._first_login_after_show)

    def _first_login_after_show(self):
        # Nur, wenn die Seite inzwischen wirklich zu sehen ist — hat der
        # Nutzer schon weitergeklickt, startet der naechste Besuch (refresh)
        # den Login.
        if self.isVisible():
            self._maybe_first_login()

    def on_leave(self):
        """Beim Verlassen der Downloader-Page einen noch laufenden Zotify-
        Erstlogin abbrechen. Sonst liefe der headless Login-Subprozess im
        Hintergrund weiter — inkl. des OAuth-Browsers, der sich oeffnet sobald
        zotify die Login-URL ausgibt — und dessen Browser-Start kollidiert mit
        dem Selenium-Firefox des Extended Finders ("Process unexpectedly closed
        with status 0"). Der Login ist bewusst an die Anwesenheit auf dieser
        Seite gebunden: kommt der User zurueck und es fehlen weiterhin
        Credentials, startet refresh() -> _maybe_first_login() ihn neu."""
        login = getattr(self, "_login_worker", None)
        if login and login.isRunning():
            login.cancel()

    def _download_running(self) -> bool:
        worker = getattr(self, "_worker", None)
        return worker is not None and worker.isRunning()

    def _preview_may_set_status(self) -> bool:
        # Solange der Zotify-Erstlogin laeuft, gehoert die Statuszeile ihm:
        # "Browser oeffnet sich..." erklaert das Browserfenster und den
        # ausgegrauten Start-Button — die Vorschau fuellt nur die Ansicht.
        login = getattr(self, "_login_worker", None)
        return not (login is not None and login.isRunning())

    def _maybe_first_login(self):
        """Beim Oeffnen der Page: wenn noch keine Zotify-Credentials da sind,
        den headless Erstlogin (Browser-OAuth) starten — damit der Login
        passiert sobald das Modul offen ist, nicht erst beim Download-Start.
        Laedt nichts herunter. Laeuft schon einer, NICHT doppelt starten
        (sonst kollidiert der OAuth-Callback-Server auf Port 4381)."""
        from musicautomate.core.zotify_config import zotify_credentials_path
        if zotify_credentials_path().exists():
            return
        # Laeuft bereits ein DOWNLOAD, keinen Zweit-Login starten: der
        # wuerde parallel zum laufenden Zotify einen zweiten OAuth-Prozess
        # anwerfen und danach die Buttons umschalten — der Download waere
        # nicht mehr stoppbar und doppelt startbar (Audit 2026-08-30).
        if self._download_running():
            return
        login = getattr(self, "_login_worker", None)
        if login and login.isRunning():
            return
        self._status.setText(t("Spotify-Erstlogin nötig — Browser öffnet sich..."))
        self._btn_startBtn.setEnabled(False)
        self._btn_stopBtn.setEnabled(True)  # erlaubt Abbruch des Logins
        self._login_worker = LoginWorker()
        self._login_worker.log_message.connect(self._on_log)
        self._login_worker.finished_result.connect(self._on_login_finished)
        self._login_worker.error.connect(self._on_login_error)
        self._login_worker.start()

    def _on_login_finished(self, result: dict):
        # Buttons NICHT umschalten, solange ein Download laeuft — sonst
        # deaktiviert das Login-Ende den Stop-Button des Downloads.
        if not self._download_running():
            self._btn_startBtn.setEnabled(True)
            self._btn_stopBtn.setEnabled(False)
        if result.get("logged_in"):
            self._status.setText(t("Spotify-Login erfolgreich — bereit zum Download."))
        else:
            self._status.setText(t("Login nicht abgeschlossen — beim Download erneut versuchen."))

    def _on_login_error(self, msg: str):
        if not self._download_running():
            self._btn_startBtn.setEnabled(True)
            self._btn_stopBtn.setEnabled(False)
        self._status.setText(t("Login-Fehler: {msg}").format(msg=msg))
        self._log(t("FEHLER beim Erstlogin: {msg}").format(msg=msg))

    def _setup_ui(self):
        self._make_header(
            t("⬇  Downloader"),
            t("Tracks von Spotify-Playlist via Zotify herunterladen")
        )

        # Playlist URL (gemeinsame Zeile der Spotify-Seiten)
        self._layout.addLayout(self._make_url_row())

        # Buttons
        btn_row = self._make_button_row([
            (t("▶  Start"), "startBtn", self._start),
            (t("⏹  Stop"), "stopBtn", self._stop),
        ])
        self._layout.addLayout(btn_row)
        self._btn_stopBtn.setEnabled(False)

        # Progress
        self._progress = self._make_progress_bar()

        # Status
        self._status = QLabel(t("Bereit"))
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)  # Statuszeile sitzt im Hero

        # Auto-Beenden-Kaestchen unter dem Hero (Status + Progress), ueber der
        # Playlist — dieselbe Stelle wie die Status-/Skip-Zeile des Finders.
        self._layout.addLayout(self._make_auto_quit_row())

        # Splitter mit Playlist-Tabelle (oben) + Match-Ergebnissen (unten).
        # Playlist zeigt die geladene Spotify-Playlist (Cover/Title/Artist/Remixer/Laenge).
        # Match-Tabelle zeigt heruntergeladene Dateien + Match-Ergebnis. Sie
        # ist eingeklappt: sichtbar ist nur ihre Kopfzeile (CollapsiblePanel,
        # 19.12.2026).
        splitter = QSplitter(Qt.Orientation.Vertical)
        # Kein Kollabieren: sonst springt der Splitter jenseits der Mindest-
        # hoehen zwischen "Bereich weg" und "Bereich fuellt alles" (siehe
        # Content-Splitter im MainWindow; Finder-Bug 22.09.2026).
        splitter.setChildrenCollapsible(False)

        playlist_label = QLabel(t("Spotify Playlist"))
        playlist_label.setStyleSheet("color: #8c8c8c; font-weight: 700; font-size: 11px; margin-top: 8px; letter-spacing: 2px; background: transparent;")

        playlist_container = QWidget()
        playlist_layout = QVBoxLayout(playlist_container)
        playlist_layout.setContentsMargins(0, 0, 0, 0)
        playlist_layout.setSpacing(4)
        playlist_layout.addWidget(playlist_label)
        # Beatport: Cover-Kacheln mit Rangnummer (Schalter PLAYLIST_TILES in styles.py).
        # Nicht anklickbar — der Lauf hebt den aktuellen Track hervor (track_state).
        self._playlist_table = PlaylistTiles() if PLAYLIST_TILES else PlaylistTable(selectable=False)
        playlist_layout.addWidget(self._playlist_table)
        splitter.addWidget(playlist_container)

        # AutoRowTable: Zeilenhöhe folgt font_table (kein Abschneiden bei größerer Schrift).
        self._table = AutoRowTable()
        self._table.setColumnCount(3)
        self._table.setHorizontalHeaderLabels([t("Datei"), t("Match"), t("Score")])
        install_badges(self._table, {1: MATCH_BADGES})
        # Match und Score mittig, Datei linksbuendig (Stand 01.12.2026).
        self._table.set_centered_columns({1, 2})
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._table.enable_persistent_widths("download", ("file", "match", "score"))
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        # Shift+Entf: selektierte Dateien in den Papierkorb. Diese Page hat
        # keinen Verzeichniswaechter (WATCHES_MUSIC_DIR=False) — geloeschte
        # Zeilen werden in _on_delete_rows manuell entfernt.
        self._table.enable_shift_delete(self._on_delete_rows)
        # Klick-Sortierung; kein default_col: die natuerliche Reihenfolge
        # (Ankunft waehrend des Downloads) bleibt der Default — wie gehabt.
        self._table.enable_click_sort()

        # Kopfzeile + Tabelle als einklappbares Panel; die Kopfzeile ist die
        # Ueberschrift, die hier schon immer stand, jetzt klickbar. Sie zeigt
        # die Zahl der Zeilen — die Tabelle meldet jede Aenderung selbst
        # (neue Datei, Shift+Entf, Leeren beim Start), kein Aufrufer muss
        # daran denken.
        self._results_panel = CollapsiblePanel(
            t("Heruntergeladene Dateien"), self._table,
            split=self.RESULTS_SPLIT,
            show_tip=t("Heruntergeladene Dateien anzeigen"),
            hide_tip=t("Heruntergeladene Dateien ausblenden"),
        )
        self._results_toggle = self._results_panel.header
        model = self._table.model()
        model.rowsInserted.connect(self._sync_results_note)
        model.rowsRemoved.connect(self._sync_results_note)
        model.modelReset.connect(self._sync_results_note)
        splitter.addWidget(self._results_panel)

        # Playlist-Tabelle bekommt mehr Platz (60/40), wenn das Panel
        # ausgeklappt ist (die Groessen dazu setzt das Panel: RESULTS_SPLIT).
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        self._layout.addWidget(splitter, 1)
        # Startzustand: eingeklappt, die Playlist hat die ganze Hoehe.
        self._results_panel.attach(splitter)

    def _sync_results_note(self, *_args):
        """Kopfzeile des Panels: Zahl der Zeilen der Tabelle (ohne Zeilen
        keine Zahl) — so sieht man auch eingeklappt, dass Dateien ankamen."""
        rows = self._table.rowCount()
        self._results_panel.set_note(str(rows) if rows else "")

    def _start(self):
        # Save URL to config
        cfg = Config()
        cfg["playlist_url"] = self._url_input.text().strip()
        cfg.save()

        # Laufende Playlist-Vorschau abbrechen (der Lauf laedt selbst) und
        # ein noch geplantes Auto-Beenden des vorigen Laufs verwerfen.
        self._prepare_run()

        self._set_running(True)
        self._status.setText(t("Downloading..."))
        self._progress_reset(self._progress)
        self._table.setRowCount(0)
        self._file_paths.clear()
        self._playlist_table.clear_tracks()

        self._worker = DownloadWorker()
        self._worker.log_message.connect(self._on_log)
        self._worker.track_log_message.connect(self._on_track_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.dedup_progress.connect(self._on_dedup_progress)
        self._worker.finished_result.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.playlist_loaded.connect(self._on_playlist_loaded)
        self._worker.track_state.connect(self._on_track_state)
        self._worker.track_removed.connect(self._on_track_removed)
        self._worker.start()

    def _stop(self):
        login = getattr(self, "_login_worker", None)
        if login and login.isRunning():
            login.cancel()
            self._status.setText(t("Login wird abgebrochen..."))
            return
        if self._worker:
            self._worker.cancel()
        self._show_stopping()

    def _on_log(self, msg: str):
        self._on_track_log(msg, "")

    def _on_track_log(self, msg: str, track: str):
        self._log(msg, track=track)

        # Match-/Kein-Match-Zeilen fuer die Tabelle parsen. Die Prefixe werden
        # aus t() abgeleitet (NICHT hart als deutsches Literal), sonst fielen im
        # englischen UI die "[No match …]"-Zeilen durch und die Tracks
        # verschwaenden aus Tabelle und self._file_paths.
        match_prefix = t("  [Match {score}] {fname} -> {artist} - {title}").split("{score}")[0]
        no_match_prefix = t("  [Kein Match {score}] {fname}").split("{score}")[0]

        if msg.startswith(match_prefix):
            parts = msg.split("]", 1)
            if len(parts) == 2:
                score = parts[0].replace(match_prefix, "").strip()
                rest = parts[1].strip()
                file_part = rest.split(" -> ")[0].strip() if " -> " in rest else rest
                self._append_result_row(file_part, "✔", score)
        elif msg.startswith(no_match_prefix):
            parts = msg.split("]", 1)
            if len(parts) == 2:
                score = parts[0].replace(no_match_prefix, "").strip()
                rest = parts[1].strip()
                self._append_result_row(rest, "✘", score)

    def _append_result_row(self, file_part: str, match_glyph: str, score: str):
        row = self._table.rowCount()
        self._table.insertRow(row)
        self._table.setItem(row, 0, QTableWidgetItem(file_part))
        self._table.setItem(row, 1, QTableWidgetItem(match_glyph))
        # Score sortiert numerisch — als Text waere "100" < "9".
        score_item = SortKeyItem(score)
        try:
            score_item.setData(SORT_KEY_ROLE, float(score))
        except ValueError:
            pass
        self._table.setItem(row, 2, score_item)
        self._file_paths.append(Path(Config()["music_dir"]) / file_part)
        self._table.set_row_key(row, len(self._file_paths) - 1)
        # Hat der User waehrend des Laufs sortiert, ordnet sich die neue
        # Zeile direkt ein; ohne Sortierung (Default) ist das ein No-op.
        self._table.reapply_sort()

    def _on_progress(self, current: int, total: int):
        self._progress.setMaximum(total)
        self._progress.setValue(current)
        self._set_progress_text(
            t("Verarbeite {current}/{total}...").format(current=current, total=total)
        )

    def _on_dedup_progress(self, current: int, total: int):
        """Zentraler Library-Abgleich (laeuft VOR dem Zotify-Download) — eine
        eigene Phase mit Namen, aber OHNE den Download-Zaehler: der Abgleich
        lief sonst in Millisekunden auf N/N und blieb dort stehen, waehrend
        die Duplikate aus der Playlist genommen wurden; danach sprang die Zahl
        zurueck (Bug 10.11.2026, wie im Finder). Der Zaehler beginnt mit dem
        ersten _on_progress des Cores (entfernte Duplikate zaehlen als
        erledigt)."""
        self._set_run_phase(t("Gleiche Playlist mit Library ab..."))

    def _on_finished(self, result: dict):
        # Zuerst, solange self._worker noch den Cancel-Zustand kennt.
        self._finish_active_tracks(result)
        # Stop, ungueltige URL oder Abbruch im Library-Abgleich: kein
        # regulaeres Ende — gelb "Abgebrochen" statt gruen "Fertig".
        aborted = self._run_aborted(result)
        self._set_running(False)
        self._progress_done(self._progress, success=not aborted)
        downloaded = result.get("downloaded", 0)
        matched = result.get("matched", 0)
        removed = result.get("removed", 0)
        library_dups = result.get("library_dups", 0)
        if library_dups:
            key = (
                "Abgebrochen: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt, {dups} bereits in Library"
                if aborted else
                "Fertig: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt, {dups} bereits in Library"
            )
            status = t(key).format(
                downloaded=downloaded, matched=matched, removed=removed, dups=library_dups,
            )
        else:
            key = (
                "Abgebrochen: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt"
                if aborted else
                "Fertig: {downloaded} heruntergeladen, {matched} gematcht, {removed} aus Playlist entfernt"
            )
            status = t(key).format(
                downloaded=downloaded, matched=matched, removed=removed,
            )
        # Autofix-Bilanz (core/mp3_integrity): reparierte und endgueltig
        # beschaedigte Downloads nur anzeigen, wenn es welche gab.
        redownloaded = result.get("redownloaded", 0)
        corrupt = result.get("corrupt", 0)
        if redownloaded:
            status += t(" — {n} nach Re-Download ok").format(n=redownloaded)
        if corrupt:
            status += t(" — {n} beschädigt (gelöscht, bleiben in Playlist)").format(n=corrupt)
        self._status.setText(status)
        # Kaestchen "Programm nach Abschluss beenden" — nur bei regulaerem Ende.
        self._maybe_auto_quit(result)

    def _on_error(self, msg: str):
        self._finish_active_tracks(error=True)
        self._set_running(False)
        self._progress_done(self._progress, success=False)
        self._status.setText(t("Fehler: {msg}").format(msg=msg))
        self._log(t("FEHLER: {msg}").format(msg=msg))

    def _on_cell_double_clicked(self, row: int, col: int):
        # Row-Key statt Zeilenindex: die Tabelle kann sortiert sein.
        key = self._table.row_key(row)
        if col == 0 and isinstance(key, int) and 0 <= key < len(self._file_paths):
            self._open_file(self._file_paths[key])

    def _preview_queue(self):
        return self._queue_from_table(
            self._table,
            lambda k: self._file_paths[k]
            if isinstance(k, int) and 0 <= k < len(self._file_paths) else None,
        )

    def _on_delete_rows(self, keys: list):
        # Shift+Entf -> Papierkorb. Kein Verzeichniswaechter auf dieser Page,
        # daher geloeschte Zeilen manuell entfernen. _file_paths wird bewusst
        # NICHT kompaktiert — die Row-Keys der restlichen Zeilen bleiben
        # gueltige Indizes.
        deleted = self._delete_rows_to_trash(
            keys,
            lambda k: self._file_paths[k]
            if isinstance(k, int) and 0 <= k < len(self._file_paths) else None,
        )
        for key in deleted:
            row = self._table.row_for_key(key)
            if row >= 0:
                self._table.removeRow(row)
