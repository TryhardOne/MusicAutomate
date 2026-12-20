"""ExportCriteriaDialog — "Export nicht möglich": listet die Tracks, die ein
aktiviertes Export-Kriterium nicht erfuellen (core/export_criteria), eine Zeile
pro Track und eine Spalte pro Kriterium.

Eigener Dialog statt QMessageBox: die Liste muss ALLE betroffenen Tracks zeigen
(scrollbar), nicht nur die ersten paar.

Unbestaetigte Genres lassen sich hier abarbeiten (Anforderung vom 21.11.2026):
fehlt einem Track beim Genre NUR die Bestaetigung (Code "unconfirmed"), zeigt
die Zelle das Genre, Doppelklick spielt den Track, und "Genre bestätigen" bzw.
Enter schreibt den Marker — derselbe Vorgang wie Enter im Genre-Modul
(export_criteria.confirm_genre). Geschrieben wird in einem eigenen Pool mit
EINEM Thread: der Quellordner liegt ggf. auf einem Cloud-Laufwerk (nie auf dem GUI-Thread), und
ID3-Writes sind volle Read-Modify-Writes. Die Zeile wird erst gruen, wenn die
Datei das Kriterium nach dem Schreiben wirklich erfuellt. "Erneut prüfen"
schliesst den Dialog; die Export-Page startet dann den Precheck neu.

Seit 02.12.2026 (der Export soll sofort starten, sobald alle noetigen
Tracks in diesem Dialog bestaetigt sind): ist nach einer Bestaetigung
nichts mehr offen und kein Write mehr unterwegs, schliesst sich der Dialog
von selbst wie nach "Erneut prüfen" (all_confirmed). Bleiben nur Verstoesse,
die der Dialog nicht beheben kann, bleibt er offen und sagt, was fehlt.
Und er oeffnet so gross, dass der laengste Dateiname ganz zu lesen ist
(vorher war der Dialog zu klein, alle Titel wurden abgeschnitten).
"""

import os

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from musicautomate.core import export_criteria
from musicautomate.core.export_criteria import LABELS
from musicautomate.core.genre_detector import GenreDetector
from musicautomate.core.i18n import t
from musicautomate.gui.widgets.auto_row_table import AutoRowTable
from musicautomate.gui.widgets.beatport_widgets import install_badges


class _ConfirmSignals(QObject):
    # Zeilen-Key, verbleibender Genre-Befund (None = Kriterium erfuellt),
    # Fehlertext (leer = der Aufruf lief durch).
    done = Signal(int, object, str)


class _ConfirmTask(QRunnable):
    """Bestaetigt das Genre EINER Datei im Dialog-Pool (ein Thread) und meldet
    den danach neu geprueften Befund."""

    def __init__(self, key: int, filepath: str, genre: str, signals: _ConfirmSignals):
        super().__init__()
        self._key = key
        self._filepath = filepath
        self._genre = genre   # das angezeigte Genre: nur DIESES wird bestaetigt
        self._signals = signals

    def run(self):
        failure, error = None, ""
        try:
            # Ueber das Modul-Attribut: Tests ersetzen confirm_genre dort.
            failure = export_criteria.confirm_genre(self._filepath, self._genre)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        try:
            self._signals.done.emit(self._key, failure, error)
        except RuntimeError:
            # Dialog schon abgebaut — der Write selbst ist fertig.
            pass


class ExportCriteriaDialog(QDialog):
    """violations: [{"filename", "failed": [{"criterion", "code", "text"}]}],
    criteria: die aktivierten Kriterien (= Spalten), checked: Anzahl geprüfter
    Tracks.

    base_dir: der Quellordner der Tracks — erst damit lassen sich Genres
    bestaetigen (ohne: reine Anzeige). preview(pfad): Track vorhoeren
    (Doppelklick). write_blocked(): True, solange ein Lauf Dateien veraendert —
    dann wird nicht bestaetigt (zwei Read-Modify-Writes desselben Tags verloeren
    einen der beiden).

    Nach exec(): recheck_requested = der Nutzer will erneut pruefen/exportieren;
    all_confirmed = der Dialog hat sich selbst geschlossen, weil nach den
    Bestaetigungen kein Track mehr offen war."""

    genre_confirmed = Signal(str, str)   # Dateiname, bestaetigtes Genre
    confirm_failed = Signal(str, str)    # Dateiname ("" = alle), Grund

    def __init__(self, violations: list, criteria: list, checked: int, parent=None,
                 base_dir: str | None = None, preview=None, write_blocked=None):
        super().__init__(parent)
        self.setWindowTitle(t("Export nicht möglich"))
        self.resize(820, 460)

        self._criteria = list(criteria)
        self._checked = checked
        self._base_dir = base_dir
        self._preview = preview
        self._write_blocked = write_blocked
        self.recheck_requested = False
        self.all_confirmed = False
        self._closing = False   # done() laeuft: nichts schliesst mehr von selbst
        self._confirmed_count = 0
        # Arbeitskopie: die Befunde je Zeile aendern sich beim Bestaetigen.
        self._rows = [
            {
                "filename": violation["filename"],
                "failed": {f["criterion"]: f for f in violation["failed"]},
                "pending": False,
            }
            for violation in violations
        ]
        # Pool VOR dem Signal-Traeger anlegen (beides Kinder des Dialogs): der
        # Pool-Destruktor wartet auf laufende Tasks, die noch signalisieren.
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._signals = _ConfirmSignals(self)
        self._signals.done.connect(self._on_confirm_done)
        confirm_mode = any(self._confirmable(row) for row in self._rows)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._summary = QLabel()
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)
        self._update_summary()

        # Spalten: Datei | je aktiviertem Kriterium ein Badge (✔ OK / ✘ Grund).
        self._table = AutoRowTable()
        self._table.setColumnCount(1 + len(criteria))
        self._table.setHorizontalHeaderLabels(
            [t("Datei")] + [t(LABELS[c]) for c in criteria]
        )
        install_badges(self._table, {col: None for col in range(1, 1 + len(criteria))})
        # Kriterien-Badges mittig, Datei linksbuendig (Stand 01.12.2026).
        self._table.set_centered_columns(range(1, 1 + len(criteria)))
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 1 + len(criteria)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        # Spaltenzahl haengt von den aktiven Kriterien ab -> Key pro Satz.
        self._table.enable_persistent_widths("export_criteria_" + "_".join(sorted(criteria)))
        # Beim Oeffnen gilt fuer "Datei" die passende Breite (_fit_size_to_table),
        # keine frueher gezogene: die Spalte nimmt wieder den Restplatz. Zieht
        # der Nutzer sie hier, gilt seine Breite bis zum Schliessen.
        self._table._user_cols.discard(0)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setRowCount(len(self._rows))
        for row, data in enumerate(self._rows):
            # Tooltips: lange Gruende machen die Datei-Spalte schmal, und die
            # Badges kuerzen ab — voller Name/Grund bleibt so erreichbar.
            name_item = QTableWidgetItem(data["filename"])
            name_item.setToolTip(data["filename"])
            self._table.setItem(row, 0, name_item)
            for col in range(1, 1 + len(criteria)):
                self._table.setItem(row, col, QTableWidgetItem())
            # Row-Key = Index in self._rows (Projektregel: nie der Zeilenindex).
            self._table.set_row_key(row, row)
            self._refresh_row(row)
        self._table.cellDoubleClicked.connect(self._on_double_click)
        self._table.itemSelectionChanged.connect(self._update_buttons)
        self._table.installEventFilter(self)
        layout.addWidget(self._table, 1)

        hint = QLabel(
            t("Offene Schritte in den jeweiligen Modulen nachholen. Welche "
              "Kriterien gelten, lässt sich in den Einstellungen unter „Export“ festlegen.")
        )
        hint.setObjectName("statusLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self._confirm_hint = QLabel(
            t("Nicht bestätigte Genres lassen sich hier bestätigen: Zeilen markieren "
              "und Enter drücken. Doppelklick spielt den Track.")
        )
        self._confirm_hint.setObjectName("statusLabel")
        self._confirm_hint.setWordWrap(True)
        self._confirm_hint.setVisible(confirm_mode)
        layout.addWidget(self._confirm_hint)

        btn_row = QHBoxLayout()
        self._confirm_btn = QPushButton(t("Genre bestätigen"))
        self._confirm_btn.clicked.connect(self.confirm_selected)
        self._confirm_btn.setVisible(confirm_mode)
        btn_row.addWidget(self._confirm_btn)
        btn_row.addStretch(1)
        self._recheck_btn = QPushButton(t("Erneut prüfen"))
        self._recheck_btn.clicked.connect(self._request_recheck)
        self._recheck_btn.setVisible(confirm_mode)
        btn_row.addWidget(self._recheck_btn)
        close_btn = QPushButton(t("Schließen"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)
        if confirm_mode:
            # Enter gehoert hier der Tabelle (bestaetigen + weiter): kein
            # Default-Button, sonst schloesse ein Enter neben der Tabelle den
            # Dialog mitten in der Arbeit.
            for button in (self._confirm_btn, self._recheck_btn, close_btn):
                button.setAutoDefault(False)
            self._table.setFocus()
            self._select_row(self._next_confirmable(-1))
        else:
            close_btn.setDefault(True)
        self._update_buttons()

        self._size_fitted = False

    # -- Genre bestaetigen -------------------------------------------------
    def _confirmable(self, row: dict) -> bool:
        """Fehlt dieser Zeile beim Genre NUR die Bestaetigung (und laeuft
        dafuer nicht schon ein Write)? Ohne Quellordner nie."""
        failure = row["failed"].get("genre")
        return (
            self._base_dir is not None
            and failure is not None
            and failure.get("code") == "unconfirmed"
            and bool(failure.get("genre"))
            and not row["pending"]
        )

    def _cell(self, row: dict, criterion: str) -> tuple[str, str]:
        """(Zellentext, Tooltip) eines Kriteriums."""
        failure = row["failed"].get(criterion)
        if failure is None:
            return "✔ " + t("OK"), f"{t(LABELS[criterion])}: {t('OK')}"
        reason = failure["text"]
        if failure.get("genre"):
            # Unbestaetigt: zeigen, UM WELCHES Genre es geht.
            reason = f"{reason}: {failure['genre']}"
        return "✘ " + reason, f"{t(LABELS[criterion])}: {reason}"

    def _view_row(self, key: int) -> int:
        for view_row in range(self._table.rowCount()):
            if self._table.row_key(view_row) == key:
                return view_row
        return -1

    def _refresh_row(self, key: int) -> None:
        view_row = self._view_row(key)
        if view_row < 0:
            return
        for col, criterion in enumerate(self._criteria, 1):
            text, tip = self._cell(self._rows[key], criterion)
            item = self._table.item(view_row, col)
            item.setText(text)
            item.setToolTip(tip)

    def _open_rows(self) -> int:
        return sum(1 for row in self._rows if row["failed"])

    def _update_summary(self) -> None:
        open_rows = self._open_rows()
        if open_rows and self._confirmed_count and not any(
                self._confirmable(row) or row["pending"] for row in self._rows):
            # Alles hier Bestaetigbare ist bestaetigt; was bleibt (Cover,
            # MP3Gain, anderes Genre-Problem), kann der Dialog nicht beheben —
            # der Export startet nicht (alles oder nichts), also sagen, was fehlt.
            missing = ", ".join(
                t(LABELS[c]) for c in self._criteria
                if any(c in row["failed"] for row in self._rows))
            text = t("Hier ist alles bestätigt. Noch offen: {n} von {total} Tracks ({criteria}) – "
                     "im jeweiligen Modul nachholen, dann „Ausführen“.").format(
                n=open_rows, total=self._checked, criteria=missing)
        elif open_rows:
            text = t("{n} von {total} Tracks erfüllen die Export-Kriterien nicht. "
                     "Es wurde nichts exportiert.").format(n=open_rows, total=self._checked)
        else:
            text = t("Alle Tracks erfüllen jetzt die Export-Kriterien. "
                     "„Erneut prüfen“ startet den Export.")
        self._summary.setText(text)

    def _selected_keys(self) -> list[int]:
        """Row-Keys der markierten Zeilen in Ansichts-Reihenfolge; ohne
        Markierung die aktuelle Zeile."""
        model = self._table.selectionModel()
        view_rows = sorted(index.row() for index in model.selectedRows()) if model else []
        if not view_rows and self._table.currentRow() >= 0:
            view_rows = [self._table.currentRow()]
        keys = []
        for view_row in view_rows:
            key = self._table.row_key(view_row)
            if isinstance(key, int) and 0 <= key < len(self._rows):
                keys.append(key)
        return keys

    def _update_buttons(self) -> None:
        self._confirm_btn.setEnabled(
            any(self._confirmable(self._rows[key]) for key in self._selected_keys())
        )
        # Erst wenn kein Write mehr unterwegs ist: done() verwirft eingereihte
        # Writes — ein frueher Klick liesse sonst den Grossteil einer grossen
        # Markierung still unbestaetigt.
        self._recheck_btn.setEnabled(
            self._confirmed_count > 0 and not any(row["pending"] for row in self._rows)
        )

    def _next_confirmable(self, after_view_row: int) -> int:
        """Naechste bestaetigbare Ansichts-Zeile hinter after_view_row, sonst
        die erste davor; -1, wenn keine mehr offen ist."""
        count = self._table.rowCount()
        order = list(range(after_view_row + 1, count)) + list(range(0, max(0, after_view_row + 1)))
        for view_row in order:
            key = self._table.row_key(view_row)
            if isinstance(key, int) and 0 <= key < len(self._rows) and self._confirmable(self._rows[key]):
                return view_row
        return -1

    def _select_row(self, view_row: int) -> None:
        if view_row < 0:
            return
        self._table.clearSelection()
        self._table.setCurrentCell(view_row, 0)
        self._table.selectRow(view_row)

    def confirm_selected(self) -> None:
        """Genre der markierten Zeilen bestaetigen (nur die, denen NUR die
        Bestaetigung fehlt) und zur naechsten offenen Zeile springen."""
        keys = [key for key in self._selected_keys() if self._confirmable(self._rows[key])]
        if not keys:
            return
        if self._write_blocked is not None and self._write_blocked():
            self.confirm_failed.emit("", t(
                "Bestätigen gerade nicht möglich: ein Lauf oder ein Speichervorgang "
                "im Genre-Modul ändert noch Dateien. Bitte gleich noch einmal versuchen."))
            return
        for key in keys:
            row = self._rows[key]
            row["pending"] = True
            self._pool.start(_ConfirmTask(
                key, os.path.join(self._base_dir, row["filename"]),
                row["failed"]["genre"]["genre"], self._signals))
        last_view_row = max(self._view_row(key) for key in keys)
        self._select_row(self._next_confirmable(last_view_row))
        self._update_buttons()

    def _on_confirm_done(self, key: int, failure, error: str) -> None:
        if not (0 <= key < len(self._rows)):
            return
        row = self._rows[key]
        row["pending"] = False
        before = row["failed"].get("genre") or {}
        if error:
            # Aufruf abgebrochen: Stand der Datei unbekannt — Zeile bleibt offen.
            self.confirm_failed.emit(row["filename"], error)
        elif failure is None:
            row["failed"].pop("genre", None)
            self._confirmed_count += 1
            genre = before.get("genre", "")
            self.genre_confirmed.emit(
                row["filename"], GenreDetector._capitalize_genre(genre) or genre)
        else:
            # Der Write kam nicht an (Datei gesperrt, Cloud-Laufwerk weg) oder die
            # Datei hat sich inzwischen geaendert: der neue Befund gilt.
            row["failed"]["genre"] = failure
            changed = failure.get("genre")
            if changed and changed != before.get("genre"):
                # Inzwischen steht ein ANDERES Genre in der Datei: nichts
                # geschrieben — die Zeile zeigt jetzt das neue und laesst sich
                # (nach einem Blick darauf) erneut bestaetigen.
                reason = t("Genre inzwischen geändert: {genre}").format(genre=changed)
            else:
                reason = failure.get("text", "")
            self.confirm_failed.emit(row["filename"], reason)
        self._refresh_row(key)
        self._update_summary()
        self._update_buttons()
        if (not self._closing and self._confirmed_count and not self._open_rows()
                and not any(r["pending"] for r in self._rows)):
            # Nichts mehr offen, kein Write mehr unterwegs: weiter wie nach
            # "Erneut prüfen", ohne Klick (Stand 02.12.2026). Nicht aus done()
            # heraus — wer Schliessen/Escape drueckt, will keinen Export, auch
            # wenn der letzte Write dabei noch durchkommt.
            self.all_confirmed = True
            self._request_recheck()

    def _request_recheck(self) -> None:
        self.recheck_requested = True
        self.accept()

    def _on_double_click(self, view_row: int, _col: int) -> None:
        key = self._table.row_key(view_row)
        if (self._preview is None or self._base_dir is None
                or not isinstance(key, int) or not (0 <= key < len(self._rows))):
            return
        self._preview(os.path.join(self._base_dir, self._rows[key]["filename"]))

    def eventFilter(self, obj, event):
        # Enter in der Tabelle = markierte Zeilen bestaetigen (wie im
        # Genre-Modul), nicht den Dialog schliessen.
        if (obj is self._table and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and self._confirm_btn.isVisibleTo(self)):
            self.confirm_selected()
            return True
        return super().eventFilter(obj, event)

    def done(self, result) -> None:
        self._closing = True
        # Noch nicht gestartete Writes verwerfen: nach z. B. 150 markierten
        # Zeilen froere Schliessen/Escape die App sonst ein, bis ALLE Dateien
        # auf einem Cloud-Laufwerk geschrieben sind. Fail-closed: verworfene Zeilen haben
        # nie Erfolg gemeldet, ihre Dateien bleiben unbestaetigt.
        self._pool.clear()
        # Den EINEN laufenden Write abwarten und sein Ergebnis noch zustellen:
        # die Export-Page prueft direkt danach neu bzw. loggt die
        # Bestaetigungen. Bewusst ohne Frist — liefe er weiter, schriebe er
        # parallel zum Precheck/Export, der gleich startet.
        self._pool.waitForDone()
        QCoreApplication.sendPostedEvents(self, QEvent.Type.MetaCall)
        # Was jetzt noch "unterwegs" ist, wurde oben verworfen — sagen, dass
        # diese Zeilen NICHT bestaetigt sind (Schliessen/Escape mitten in
        # einer grossen Markierung).
        dropped = [row for row in self._rows if row["pending"]]
        if dropped:
            for row in dropped:
                row["pending"] = False
            self.confirm_failed.emit("", t(
                "{n} Bestätigungen abgebrochen – diese Genres sind nicht bestätigt."
            ).format(n=len(dropped)))
        super().done(result)
        self._closing = False

    # Abstand zum Bildschirmrand (Fensterrahmen, Titelleiste), in px.
    SCREEN_MARGIN = 48

    def showEvent(self, event) -> None:
        if not self._size_fitted:
            # Erst jetzt ist die Tabelle gestylt (die Kinder sind gezeigt, die
            # QSS-Schrift greift beim Polish) — im Konstruktor messen Namen
            # und Badges noch mit der Systemschrift. Und VOR
            # QDialog.showEvent: das zentriert den Dialog mit seiner
            # aktuellen Groesse und haelt ihn auf dem Bildschirm; danach
            # vergroessert, wuechse er rechts/unten aus dem Bildschirm heraus.
            self._size_fitted = True
            self._fit_size_to_table()
        super().showEvent(event)

    def _available_width(self) -> int | None:
        """Nutzbare Bildschirmbreite (None = unbekannt)."""
        screen = self.screen()
        return screen.availableGeometry().width() if screen is not None else None

    def _available_height(self) -> int | None:
        """Nutzbare Bildschirmhoehe (None = unbekannt)."""
        screen = self.screen()
        return screen.availableGeometry().height() if screen is not None else None

    def _fit_size_to_table(self) -> None:
        """Dialog so gross machen, dass der laengste Dateiname ganz zu lesen
        ist, alle Kriterien-Spalten passen und alle Zeilen ohne Scrollen
        sichtbar sind — hoechstens so gross wie der Bildschirm, nie kleiner
        als 820 x 460.

        Bis 02.12.2026 wuchs der Dialog nur, wenn die Badges nicht passten,
        und gab "Datei" dann hoechstens 320 px; bei font_table=17 blieben
        neben "NICHT BESTÄTIGT: TECHNO PEAK" ~200 px, jeder Name war
        abgeschnitten (der Dialog war zu klein fuer die Titel). Reicht der Bildschirm nicht, bekommt "Datei" den
        Rest (der Tooltip zeigt den vollen Namen), die Hoehe scrollt."""
        table = self._table
        # Kriterien-Spalten mit der Breite, die sie gleich haben: ihr Inhalt,
        # oder eine breiter gezogene (gemerkte) Nutzer-Breite. Die letzte
        # streckt Qt bis zum Rand — sie zaehlt mit ihrem Inhalt, wie in
        # AutoRowTable._fit_fill_col.
        cols = [c for c in range(1, table.columnCount()) if not table.isColumnHidden(c)]
        badges = 0
        for col in cols:
            natural = max(table.header_width_hint(col), table.sizeHintForColumn(col))
            badges += natural if col == cols[-1] else max(natural, table.columnWidth(col))
        file_col = max(table.sizeHintForColumn(0), table.header_width_hint(0),
                       AutoRowTable.FILL_COL_MIN)
        # Alles ausser den Spalten: Raender, Rahmen, Zeilennummern — und der
        # senkrechte Scrollbalken, wenn die Zeilen jetzt nicht in die Hoehe
        # passen. Verschwindet er unten mit der neuen Hoehe, bekommt "Datei"
        # die paar px dazu; bleibt er, schneidet er den Namen nicht an.
        chrome = self.width() - table.viewport().width()
        width = self._fit(badges + file_col + chrome + 2, self.width(), self._available_width())
        if width != self.width():
            self.resize(width, self.height())
        # Hoehe erst jetzt: breiter umbrechen die Texte ueber der Tabelle in
        # weniger Zeilen.
        chrome = self.height() - table.viewport().height()
        height = self._fit(table.verticalHeader().length() + chrome + 2, self.height(),
                           self._available_height())
        if height != self.height():
            self.resize(self.width(), height)

    def _fit(self, needed: int, current: int, available: int | None) -> int:
        """needed, gedeckelt auf den Bildschirm (abzueglich Rand), nie unter current."""
        if available is not None:
            needed = min(needed, available - self.SCREEN_MARGIN)
        return max(current, needed)
