"""
Export Page - Dateien nach Genre in Library sortieren.

Verlauf (28.11.2026): der Knopf "Verlauf" tauscht die Export-Tabelle gegen
die Verlaufs-Ansicht (widgets/export_history_view) — was wann in die Library
kam, von diesem und den anderen Rechnern. Geladen wird im Worker
(core/export_history.load_history); die Seite selbst liest dafuer nichts.
Der Verlauf ist eine reine Liste: aus ihm wird nichts abgespielt (Stand
28.11.2026: Abspielen aus der Library per Klick ist nicht erwuenscht).

Auto-Cue (29.11.2026): die kleine Auto-Cue-Leiste unter der Tabelle ist weg
(28.11.2026: sie war zu klein, um damit zu arbeiten) — angezeigt und bedient wird
Auto-Cue im eigenen Modul direkt nach Export (gui/pages/autocue_page.py).
Die Seite haelt den sitzungsweiten Dienst nur noch fuer drei Dinge: kein
Export, waehrend Auto-Cue Cues schreibt (Library-Dateien); nach einem Export
note_export (der Dienst prueft die neuen Tracks und meldet sich im Log unter
"Auto-Cue"); nach einem gescheiterten Export ein Status ("export").
"""

import threading
import time

from PySide6.QtWidgets import (
    QLabel, QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox, QStackedWidget,
)
from PySide6.QtCore import Qt, QTimer

from musicautomate.gui.pages.base_page import BasePage
from musicautomate.gui.widgets.beatport_widgets import (
    install_badges, install_pills, COVER_STATUS_BADGES, EXPORT_DIR_BADGES,
    EXPORT_NEW_BADGES, GENRE_SOURCE_BADGES, MP3GAIN_STATUS_BADGES, MATCH_BADGES,
)
from musicautomate.gui.widgets import preview_player
from musicautomate.gui.widgets.auto_row_table import AutoRowTable
from musicautomate.gui.widgets.export_criteria_dialog import ExportCriteriaDialog
from musicautomate.gui.widgets.export_history_view import ExportHistoryView
from musicautomate.gui.widgets.workers import (
    ExportWorker, ExportCriteriaWorker, DuplicateCheckWorker, DiscoveryWorker,
)
from musicautomate.core import export_history
from musicautomate.core.export_criteria import describe, enabled_criteria
from musicautomate.core.exporter import Exporter
from musicautomate.core.config import Config
from musicautomate.core.i18n import t
from musicautomate.gui.styles import BEATPORT_GREEN
from musicautomate.gui.icons import get_icon


# Wie lange der Verlaufs-Worker nach dem Zwischenstand hoechstens wartet, bis
# die Seite die Zeilen gezeigt hat, bevor er Tags liest (Gegenpruefung
# 04.12.2026). Nur eine Sicherung: die Seite meldet sich sofort (auch wenn sie
# den Zwischenstand verwirft), ein Abbruch beendet das Warten ebenfalls.
_HISTORY_SHOWN_WAIT_S = 5.0


def _history_scan_fn(library_dir: str, seq: int):
    """Lade-Funktion des Verlaufs fuer den DiscoveryWorker (partial=True;
    laeuft im Thread, kein Qt): Log-Uebernahme, Spiegeln in die geteilte
    Ablage, Zeilen lesen. Muessen Genre-Tags erst gelesen werden
    (Gegenpruefung 04.12.2026), kommen die Zeilen vorher per publish
    ({"seq", "rows", "partial": True, "shown": threading.Event}) — die
    Tabelle wartet nicht auf die Tags; das Ergebnis traegt sie dann nach.
    Gelesen wird erst, wenn die Seite "shown" gesetzt hat (die Zeilen stehen):
    sonst stritte das Tag-Lesen mit dem Tabellenbau im GUI-Thread um den GIL
    und die Zeilen kaemen spaeter als ohne Genres (Gegenpruefung
    04.12.2026).
    Meldungen und Fehler des Spiegelns reisen im Ergebnis mit — geloggt wird
    im GUI-Thread. Auch die laufende Nummer (seq) und ein Scheitern des
    Ladens ("failed") stehen im Ergebnis: die Seite erkennt ein veraltetes
    Ergebnis dann am Ergebnis selbst, nicht am sendenden Worker (der kann
    schon ersetzt und abgeraeumt sein, waehrend sein Signal noch in der Queue
    liegt). Modul-Funktion statt Methode: der Worker haelt die Seite nicht am
    Leben."""
    def scan(cancel, publish=None):
        notes: list[str] = []
        errors: list[str] = []

        def early(rows):
            if publish is None:
                return
            shown = threading.Event()
            publish({"seq": seq, "rows": rows, "partial": True, "shown": shown})
            deadline = time.monotonic() + _HISTORY_SHOWN_WAIT_S
            while not shown.wait(0.05):
                if cancel() or time.monotonic() >= deadline:
                    break

        try:
            rows = export_history.load_history(
                library_dir,
                cancel=cancel,
                log=notes.append,
                on_error=lambda exc: errors.append(str(exc)),
                on_rows=early,
            )
        except Exception as exc:
            return {"seq": seq, "failed": str(exc) or type(exc).__name__, "notes": notes, "errors": errors}
        return {"seq": seq, "rows": rows, "notes": notes, "errors": errors}

    return scan


# Ausgang des Dialogs "Export nicht möglich", wenn er sich nach der letzten
# Bestaetigung selbst geschlossen hat (_show_criteria_violations).
AUTO_EXPORT = "auto"


def _plan_files(actions) -> frozenset:
    """Die Quelldateien eines Export-Plans — "derselbe Plan" heisst: genau
    diese Dateien."""
    return frozenset(a.get("src") for a in actions)


class ExportPage(BasePage):
    MODULE_NAME = "Export"
    WATCHES_MUSIC_DIR = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self._planned_actions = []
        self._busy = False
        self._export_counts = (0, 0)  # (current, total) des letzten Exports, in Tracks
        self._export_copy_to_dump = False  # lief der letzte Export mit Handy Lokal Speicher?
        # Auto-Cue (MainWindow.autocue_service, per attach_autocue): None =
        # keine Schreibsperre, kein Status — die Seite verhaelt sich wie bisher.
        self._autocue = None
        # Verlauf: geladen wird bei jedem Blick darauf (Knopf, Rueckkehr auf
        # die Seite, eigener Export, "Neu laden") — im Worker; die Ansicht
        # baut nur neu, wenn sich etwas geaendert hat.
        self._history_seq = 0          # laufende Nummer des aktuellen Ladens
        self._history_pending = False  # Neu-Laden gewuenscht, waehrend eines lief
        self._history_stopped = False  # stop_workers lief: nichts mehr starten
        self._history_worker = None    # QThread — stop_workers haelt ihn an
        # Laufende Nummer des Ladens, dessen Zeilen schon stehen und dessen
        # Genres noch gelesen werden (None = keins): ein neues Laden bricht
        # dieses Lesen ab, statt darauf zu warten (Gegenpruefung 04.12.2026).
        self._history_filling = None
        self._setup_ui()

    def _setup_ui(self):
        self._make_header(
            t("\U0001f4e6  Export to Library"),
            t("Sortiert Dateien nach Genre in die Library, kopiert Backup, löscht Quellen")
        )

        # Buttons
        btn_row = self._make_button_row([
            (t("\u25b6  Ausführen"), "execBtn", self._execute),
            (t("\U0001f504  Neu laden"), "reloadBtn", self._on_reload_clicked),
            (t("\U0001f552  Verlauf"), "historyBtn", self._toggle_history),
        ])
        self._layout.addLayout(btn_row)
        self._btn_execBtn.setEnabled(False)
        # "Verlauf" rastet ein statt den Text zu wechseln: die Kopfzeile
        # verschiebt sich beim Umschalten nicht, und die Seite wird nicht
        # breiter als bisher (ein laengerer Text haette ihre Mindestbreite
        # ueber die der Watcher-Seite gehoben). Eingerastet: wie beim
        # Ueberfahren (weisse Schrift, gruener Rand), Icon gruen.
        self._btn_historyBtn.setCheckable(True)
        self._btn_historyBtn.setToolTip(t("Verlauf: was wann in die Library exportiert wurde"))
        self._btn_historyBtn.setStyleSheet(
            "QPushButton:checked { color: #ffffff; border-color: " + BEATPORT_GREEN + "; }"
        )

        # Progress
        self._progress = self._make_progress_bar()

        # Status
        self._status = QLabel(t("Bereit"))
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)  # Statuszeile sitzt im Hero

        # Preview table. AutoRowTable: Zeilenhöhe folgt font_table.
        self._table = AutoRowTable()
        self._table.setColumnCount(5)
        self._table.setHorizontalHeaderLabels([
            t("Datei"), t("Genre"), t("Zielordner"), t("Ordner Status"), t("Datei Status")
        ])
        install_pills(self._table, [1])
        install_badges(self._table, {3: EXPORT_DIR_BADGES, 4: EXPORT_NEW_BADGES})
        # Ordner-/Datei-Status mittig; Datei, Genre-Pills und Zielordner
        # linksbuendig (Stand 01.12.2026).
        self._table.set_centered_columns({3, 4})
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._table.enable_persistent_widths(
            "export", ("file", "genre", "target", "folder_status", "file_status"))
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        # Klick-Sortierung; Default: "Datei" aufsteigend — wie gehabt.
        self._table.enable_click_sort(default_col=0)
        # Shift+Entf: selektierte Quelldateien in den Papierkorb. Der
        # Verzeichniswaechter plant danach automatisch neu.
        self._table.enable_shift_delete(self._on_delete_rows)

        # Export-Tabelle und Verlauf teilen sich den Platz; der Knopf
        # "Verlauf" schaltet um (_show_history).
        self._history_view = ExportHistoryView()
        self._stack = QStackedWidget()
        self._stack.addWidget(self._table)
        self._stack.addWidget(self._history_view)
        self._layout.addWidget(self._stack, 1)

        # Errors
        self._error_label = QLabel("")
        self._error_label.setObjectName("statusLabel")
        self._error_label.setStyleSheet("color: #ff5c5c;")
        self._error_label.setVisible(False)
        self._layout.addWidget(self._error_label)

    # ------------------------------------------------------------------
    # Verlauf (gui/widgets/export_history_view.py, core/export_history.py)
    # ------------------------------------------------------------------

    def history_visible(self) -> bool:
        return self._stack.currentWidget() is self._history_view

    def _toggle_history(self, _checked: bool = False) -> None:
        self._show_history(not self.history_visible())

    def _show_history(self, show: bool) -> None:
        """Zwischen Export-Tabelle und Verlauf umschalten; der Knopf
        "Verlauf" ist eingerastet, solange der Verlauf zu sehen ist."""
        btn = self._btn_historyBtn
        btn.setChecked(show)
        btn.setIcon(get_icon("history", BEATPORT_GREEN if show else "#b3b3b3", 15))
        if show == self.history_visible():
            return
        self._stack.setCurrentWidget(self._history_view if show else self._table)
        if show:
            # Jeder Blick liest neu: der andere Rechner kann inzwischen
            # exportiert haben, Dateien koennen verschoben worden sein.
            self._load_history()
        else:
            self._stop_history_filling()

    def showEvent(self, event):
        """Zurueck auf der Seite (Modulwechsel) mit offenem Verlauf: neu lesen."""
        super().showEvent(event)
        if self.history_visible():
            self._load_history()

    def hideEvent(self, event):
        """Anderes Modul: das Nachreichen der Genres abbrechen (showEvent liest
        beim Zurueckkommen ohnehin neu)."""
        super().hideEvent(event)
        self._stop_history_filling()

    def _stop_history_filling(self) -> None:
        """Der Verlauf ist nicht mehr zu sehen (zurueck zur Export-Tabelle,
        anderes Modul): stehen die Zeilen schon und werden nur noch Genre-Tags
        gelesen, das Lesen abbrechen — sonst liefe auf einem Netzlaufwerk
        minutenlang Last fuer eine verborgene Ansicht (Gegenpruefung
        04.12.2026). Was bis dahin gelesen ist, bleibt im Merker; der naechste
        Blick liest neu (_load_history) und holt nur den Rest. Das Ergebnis
        des abgebrochenen Ladens traegt die bis dahin gelesenen Genres nach."""
        worker = self._history_worker
        if (worker is not None and worker.isRunning()
                and self._history_filling is not None
                and self._history_filling == self._history_seq):
            worker.cancel()

    def _on_reload_clicked(self) -> None:
        """"Neu laden" gilt dem, was gerade zu sehen ist."""
        if self.history_visible():
            self._load_history()
        else:
            self._start_discovery()

    def _history_changed(self) -> None:
        """Ein Export hat die Exportliste erweitert: den sichtbaren Verlauf
        neu laden (der unsichtbare liest beim naechsten Blick ohnehin neu)."""
        if self.history_visible():
            self._load_history()

    def stop_workers(self):
        """Die Seite wird abgebaut (Sprachwechsel, Schliessen): ab jetzt kein
        Laden des Verlaufs mehr starten. Das Ende des gerade angehaltenen
        Workers (QThread.finished, kommt nach diesem Aufruf an) wuerde sonst
        einen ausstehenden Nachlade-Wunsch bedienen — der neue Thread liefe
        auf dem geloeschten Page-Objekt weiter."""
        self._history_stopped = True
        self._history_pending = False
        super().stop_workers()

    def _load_history(self) -> None:
        """Verlauf im Hintergrund laden (Dateien lesen, Ordner der Library
        listen — Cloud-Laufwerk, nie im GUI-Thread). Laeuft schon ein Laden, startet
        nach dessen Ende ein neues (_on_history_worker_finished); dessen
        Ergebnis waere veraltet."""
        if self._history_stopped:
            return
        worker = self._history_worker
        if worker is not None and worker.isRunning():
            self._history_pending = True
            if self._history_filling == self._history_seq:
                # Die Zeilen stehen, gelesen werden nur noch Genres, deren
                # Ergebnis jetzt veraltet ist: abbrechen, das neue Laden
                # startet, sobald der Thread zu Ende ist.
                worker.cancel()
            return
        self._history_pending = False
        self._history_filling = None
        self._history_seq += 1
        library_dir = str(Config().get("library_dir") or "").strip()
        self._history_view.set_loading()
        # Gebundene Methode als Slot, KEIN Lambda (wie die Discovery der
        # BasePage): PySide trennt sie beim Abbau der Seite.
        worker = DiscoveryWorker(_history_scan_fn(library_dir, self._history_seq), partial=True)
        worker.partial_result.connect(self._on_history_rows)
        worker.finished_result.connect(self._on_history_loaded)
        # Den Nachlade-Wunsch erst bedienen, wenn der Thread WIRKLICH zu Ende
        # ist (QThread.finished) — wie MainWindow._on_watch_worker_finished.
        # Aus dem finished_result-Slot heraus kann isRunning() noch True sein:
        # der Wunsch verpuffte, die Ansicht blieb auf "Lade Verlauf..."
        # (Review 28.11.2026, in 2 von 300 Durchlaeufen nachgestellt).
        worker.finished.connect(self._on_history_worker_finished)
        self._history_worker = worker
        worker.start()

    def _on_history_worker_finished(self) -> None:
        if self._history_pending:
            self._history_pending = False
            self._load_history()

    def _on_history_rows(self, result: dict) -> None:
        """Die Zeilen, bevor die Genre-Tags gelesen sind (Gegenpruefung
        04.12.2026): sofort zeigen; die Genres kommen mit dem Ergebnis."""
        payload = result.get("payload") or {}
        try:
            if payload.get("seq") != self._history_seq or self._history_pending:
                return  # veraltet (siehe _on_history_loaded)
            self._history_view.set_rows(payload.get("rows") or [])
            self._history_filling = self._history_seq
            if not (self.history_visible() and self.isVisible()):
                self._stop_history_filling()   # inzwischen verlassen
        finally:
            # Der Worker liest erst jetzt Tags (_history_scan_fn) — auch bei
            # einem verworfenen Zwischenstand nie warten lassen.
            shown = payload.get("shown")
            if shown is not None:
                shown.set()

    def _on_history_loaded(self, result: dict) -> None:
        payload = result.get("payload") or {}
        if payload.get("seq") != self._history_seq:
            return  # Ergebnis eines inzwischen ersetzten Ladens
        filling = self._history_filling == self._history_seq
        self._history_filling = None
        if self._history_pending:
            # Waehrend des Ladens kam ein Export dazu (oder "Neu laden"):
            # dieses Ergebnis ist schon alt. Nicht zeigen — das neue Laden
            # startet, sobald der Thread zu Ende ist.
            return
        for note in payload.get("notes") or ():
            self._log(note)
        for err in payload.get("errors") or ():
            self._log(t("Verlauf nicht mit den anderen Rechnern geteilt: {err}").format(err=err))
        failed = payload.get("failed")
        if failed:
            self._history_view.set_error(failed)
            return
        if filling:
            # Die Zeilen stehen schon: nur die Genre-Zellen tauschen.
            self._history_view.update_genres(payload.get("rows") or [])
        else:
            self._history_view.set_rows(payload.get("rows") or [])

    # ------------------------------------------------------------------
    # Auto-Cue (gui/widgets/autocue_service.py; Anzeige: Modul Auto-Cue)
    # ------------------------------------------------------------------

    def attach_autocue(self, service) -> None:
        """MainWindow._ensure_page: den Auto-Cue-Dienst anhaengen — nur
        merken, keine Signal-Verbindung (die Seite zeigt nichts von Auto-Cue;
        das macht das Modul Auto-Cue)."""
        if service is None:
            return
        self._autocue = service

    def _autocue_writing(self) -> bool:
        service = self._autocue
        try:
            return bool(service is not None and service.is_writing())
        except RuntimeError:
            return False

    def _is_busy(self) -> bool:
        # _busy deckt die gesamte mehrstufige Export-Kette ab (Export -> Dupe),
        # nicht nur den ExportWorker.
        return self._busy or super()._is_busy()

    def _discovery_scan_fn(self):
        def scan(cancel):
            exporter = Exporter()
            planned, errors = exporter.scan()
            return {"planned": planned, "errors": errors}

        return scan

    def _on_discovery_started(self):
        self._status.setText(t("Lade Dateien..."))

    def _populate_from_payload(self, payload, log_scan: bool = True):
        self._table.setRowCount(0)
        self._error_label.setVisible(False)

        planned = (payload or {}).get("planned", [])
        errors = (payload or {}).get("errors", [])
        self._planned_actions = planned

        from PySide6.QtGui import QBrush, QColor
        green = QBrush(QColor(BEATPORT_GREEN))
        red = QBrush(QColor("#ff5c5c"))

        for action in planned:
            row = self._table.rowCount()
            self._table.insertRow(row)
            self._table.setItem(row, 0, QTableWidgetItem(action["filename"]))
            # Genre der Datei ("Techno Peak"), nicht der Sammelordner — der
            # steht in "Zielordner" (04.12.2026).
            self._table.setItem(row, 1, QTableWidgetItem(action.get("tag_genre") or action["genre"]))
            self._table.setItem(row, 2, QTableWidgetItem(action["target_dir"]))

            # Spalte 3: Zielordner existiert? (grün ja, rot nein)
            if action.get("target_dir_exists"):
                dir_item = QTableWidgetItem(t("\u2714 ja"))
                dir_item.setForeground(green)
            else:
                dir_item = QTableWidgetItem(t("\u2718 nein"))
                dir_item.setForeground(red)
            self._table.setItem(row, 3, dir_item)

            # Spalte 4: Datei neu? (grün ja = noch nicht in Library,
            # rot nein = Konflikt, würde überschreiben)
            if not action["exists"]:
                new_item = QTableWidgetItem(t("\u2714 ja"))
                new_item.setForeground(green)
            else:
                new_item = QTableWidgetItem(t("\u2718 nein (überschreibt)"))
                new_item.setForeground(red)
            self._table.setItem(row, 4, new_item)
            self._table.set_row_key(row, row)
        self._table.reapply_sort()

        if errors:
            self._error_label.setText(t("Fehler: ") + " | ".join(errors))
            self._error_label.setVisible(True)

        count = len(planned)
        self._status.setText(self._ready_text(count))
        self._btn_execBtn.setEnabled(count > 0)
        if log_scan:
            self._log(
                t("Scan: {count} Dateien, {n_errors} Fehler").format(
                    count=count, n_errors=len(errors),
                )
            )

    @staticmethod
    def _ready_text(count: int) -> str:
        return t("{count} Dateien gefunden. Klicke 'Ausführen' zum Kopieren.").format(count=count)

    def _on_discovery_done(self, result: dict):
        # BasePage verwirft ein Scan-Ergebnis, das ankommt, waehrend die Page
        # belegt ist (Kriterien-Check, Export). Als veraltet merken, damit der
        # naechste refresh() neu einliest — sonst bliebe die Tabelle auf dem
        # Stand von vor dem Scan stehen.
        if self._is_busy():
            self._dirty = True
        super()._on_discovery_done(result)

    def _execute(self):
        """Klick auf "Ausführen"."""
        # Der Plan, gegen den der Nutzer den Export will: startet der Export
        # spaeter von selbst (Dialog "Export nicht möglich" hat sich nach der
        # letzten Bestaetigung geschlossen), entfaellt die Rueckfrage "Export
        # bestätigen" nur, wenn der frische Plan genau diese Dateien enthaelt.
        self._run_precheck(_plan_files(self._planned_actions), auto=False)

    def _run_precheck(self, clicked: frozenset, auto: bool):
        """Precheck und danach (_on_criteria_checked) Dialog oder Rueckfragen
        und Export. clicked: die Dateien des Plans beim Klick auf
        "Ausführen"; auto: der Dialog hat sich nach der letzten Bestaetigung
        selbst geschlossen."""
        if not self._planned_actions:
            return
        if self._autocue_writing():
            # Auto-Cue ersetzt gerade Library-Dateien — ein Export (der sie
            # ggf. ueberschreibt) wartet, bis der Lauf durch ist.
            self._status.setText(t("Auto-Cue schreibt gerade Cues – bitte gleich noch einmal 'Ausführen'."))
            return
        if auto:
            # Erst hier: bricht die Pruefung oben wegen Auto-Cue ab, startet
            # nichts — das Log soll dann keinen Start melden.
            self._log(t("Alle Genres bestätigt – Export startet."))

        # Vor jedem Export laeuft im Worker ein Precheck (core/export_criteria):
        #  * FRISCHER Plan. Die Tabelle kann veraltet sein — ein in-place
        #    Tag-Edit (Genre im Genre-Modul korrigiert) loest keinen
        #    Verzeichniswaechter aus. Exportiert wird der frisch gescannte
        #    Plan, nie der der Tabelle (sonst landete der korrigierte Track
        #    im alten Genre-Ordner).
        #  * Export-Kriterien (Einstellungen > Export): erfuellt ein Track
        #    Genre/Cover/MP3Gain nicht, gibt es keinen Export.
        # Beides liest Tags und Cover jeder Datei (Cloud-Laufwerk) — darum im Worker;
        # weiter geht es in _on_criteria_checked.
        # Aus dem Verlauf heraus gestartet: zurueck zur Export-Tabelle — die
        # Rueckfragen und der Lauf beziehen sich auf den Plan dort.
        self._show_history(False)
        cfg = Config()
        # EINMAL lesen: Check und Export muessen dieselbe Dump-Einstellung
        # sehen (sie bestimmt, welche Dateien geprueft werden) — und dieselben
        # Verzeichnisse: EIN Exporter fuer Precheck und Export.
        # Fehlt die Einstellung, ist der Handy Lokal Speicher aus (Vorgabe).
        copy_to_dump = bool(cfg.get("export_copy_to_dump", False))
        criteria = enabled_criteria(cfg)
        exporter = Exporter()
        self._busy = True
        self._btn_execBtn.setEnabled(False)
        self._btn_reloadBtn.setEnabled(False)
        # Lauf-Anzeige (Hero/Player-Leiste): die Pruefung ist sichtbar, statt
        # dass dort noch das "Fertig ..." eines frueheren Exports steht.
        self._progress_reset(self._progress)
        self._status.setText(t("Prüfe Export-Kriterien...") if criteria else t("Lade Dateien..."))
        worker = self._criteria_worker = ExportCriteriaWorker(criteria, copy_to_dump, exporter)
        worker.progress.connect(self._on_progress)
        worker.finished_result.connect(
            lambda result: self._on_criteria_checked(
                worker, exporter, criteria, copy_to_dump, result, clicked, auto)
        )
        worker.error.connect(lambda msg: self._on_criteria_error(worker, msg))
        worker.start()

    def _run_idle(self):
        """Lauf-Anzeige zurueck auf 'kein Lauf' — nach einer Pruefung, auf die
        kein Export folgt (abgelehnt, nichts zu exportieren)."""
        self._set_run_state("idle", 0, 0)
        self._progress.setRange(0, 100)
        self._progress.setValue(0)

    def _on_criteria_checked(self, worker, exporter, criteria: list, copy_to_dump: bool, result: dict,
                             clicked: frozenset = frozenset(), auto: bool = False):
        if worker._is_cancelled():
            # stop_workers (Sprachwechsel/Schliessen) hat den Check abgebrochen,
            # das Ergebnis war schon unterwegs: auf der Page, die gerade
            # abgebaut wird, weder Dialog noch Export.
            return
        self._busy = False
        self._btn_reloadBtn.setEnabled(True)
        # Die Tabelle auf den frisch gescannten Plan bringen (setzt auch
        # Status und Ausfuehren-Button): genau DIESER Plan wird exportiert.
        self._populate_from_payload(
            {"planned": result["planned"], "errors": result["errors"]}, log_scan=False
        )
        # Kopie einfrieren: waehrend der modalen Rueckfragen laeuft eine
        # geschachtelte Event-Loop, in der ein Discovery-Reload
        # _planned_actions austauschen kann — conflicts/skip_filenames und die
        # exportierte Liste muessen aus EINEM Stand stammen.
        actions = list(self._planned_actions)
        violations = result["violations"]
        outcome = None
        if violations:
            checked = result["checked"]
            self._status.setText(
                t("Export nicht möglich: {n} von {total} Tracks erfüllen die Kriterien nicht").format(
                    n=len(violations), total=checked,
                )
            )
            self._progress_done(self._progress, success=False)
            self._log(t("Export nicht möglich — Export-Kriterien nicht erfüllt:"))
            for violation in violations:
                self._log_alert("  " + describe(violation))
            # Quellordner des Prechecks: damit lassen sich im Dialog
            # unbestaetigte Genres bestaetigen und Tracks vorhoeren.
            self._criteria_dir = getattr(exporter, "_base_dir", None)
            outcome = self._show_criteria_violations(violations, criteria, checked)
        elif actions and not self.isVisible():
            # Der Nutzer hat waehrend der Pruefung das Modul gewechselt: die
            # Rueckfrage (Default "Ja") nicht ueber einer anderen Seite
            # oeffnen — ein dort gemeintes Enter startete den Export.
            self._run_idle()
            self._status.setText(t("Export geprüft — zum Starten 'Ausführen' erneut klicken."))
            self._log(self._status.text())
        elif actions:
            # Die Pruefung ist durch; solange die Rueckfragen offen sind, laeuft
            # nichts (der Export setzt die Anzeige beim Start selbst wieder).
            self._run_idle()
            # Gedumpt wird nur, was geprueft wurde; ohne aktive Kriterien
            # bleibt der Dump unbeschraenkt wie bisher.
            dump_filenames = set(result["filenames"]) if criteria else None
            if auto and _plan_files(actions) == clicked:
                # Der Dialog hat sich nach der letzten Bestaetigung selbst
                # geschlossen, und es sind genau die Dateien von "Ausführen":
                # den Export hat der Nutzer schon gewollt — keine allgemeine
                # Rueckfrage mehr (die Konflikt-Rueckfrage bleibt).
                self._confirm_and_export(actions, copy_to_dump, dump_filenames, exporter, ask=False)
            else:
                self._confirm_and_export(actions, copy_to_dump, dump_filenames, exporter)
        else:
            self._run_idle()
        # Aenderungen am Quellordner, die waehrend des Checks aufliefen
        # (refresh() war solange gesperrt), nachholen — erst NACH den Dialogen:
        # ein Rescan dahinter ueberschriebe sofort die Statuszeile. Laeuft
        # inzwischen der Export, ist refresh() ein No-op (_finalize_export
        # liest danach ohnehin neu ein).
        if outcome and self._planned_actions:
            # Im Dialog wurden Genres bestaetigt und "Erneut prüfen" gewaehlt
            # (oder der Dialog hat sich danach selbst geschlossen): derselbe
            # Weg wie ein Klick auf "Ausführen" — frischer Plan, frische
            # Pruefung, erst dann die Rueckfragen zum Export.
            self._run_precheck(clicked, auto=outcome == AUTO_EXPORT)
            return
        self.refresh()

    def _on_criteria_error(self, worker, msg: str):
        if worker._is_cancelled():
            return
        # Ohne Pruefergebnis kein Export (z.B. Quellordner nicht erreichbar).
        self._busy = False
        self._btn_reloadBtn.setEnabled(True)
        self._btn_execBtn.setEnabled(bool(self._planned_actions))
        self._status.setText(t("Fehler: {msg}").format(msg=msg))
        self._progress_done(self._progress, success=False)
        self._log(t("FEHLER: Export-Kriterien nicht prüfbar: {msg}").format(msg=msg))
        self.refresh()

    def _show_criteria_violations(self, violations: list, criteria: list, checked: int) -> bool | str:
        """Dialog "Export nicht möglich". Rueckgabe True: der Nutzer hat dort
        Genres bestaetigt und will erneut pruefen (-> neuer Precheck);
        AUTO_EXPORT: danach war nichts mehr offen, der Dialog hat sich selbst
        geschlossen (-> neuer Precheck, dann Export); False: geschlossen."""
        dialog = ExportCriteriaDialog(
            violations, criteria, checked, self,
            base_dir=getattr(self, "_criteria_dir", None),
            preview=self._open_file,
            write_blocked=self._confirm_blocked,
        )
        dialog.genre_confirmed.connect(self._on_genre_confirmed)
        dialog.confirm_failed.connect(self._on_confirm_failed)
        dialog.exec()
        if not dialog.recheck_requested:
            return False
        return AUTO_EXPORT if getattr(dialog, "all_confirmed", False) else True

    def _confirm_blocked(self) -> bool:
        """Darf der Dialog gerade KEIN Genre bestaetigen? Ja, solange auf
        irgendeiner Seite ein Lauf Dateien veraendert (Genre/Cover/MP3Gain)
        oder das Genre-Modul noch einzelne Tag-Writes/Umbenennungen unterwegs
        hat (MainWindow.pending_file_ops) — der Dialog schreibt den ganzen
        Tag, ein paralleler Write derselben Datei ginge verloren."""
        if preview_player.runs_block_preview():
            return True
        probe = getattr(self.window(), "pending_file_ops", None)
        try:
            return bool(probe()) if callable(probe) else False
        except Exception:
            return False

    def _on_genre_confirmed(self, name: str, genre: str):
        self._log(t("Genre bestätigt: {name} -> {genre}").format(name=name, genre=genre))

    def _on_confirm_failed(self, name: str, reason: str):
        if name:
            self._log_alert(t("Genre konnte nicht bestätigt werden: {name} ({reason})").format(
                name=name, reason=reason))
        else:
            self._log_alert(reason)

    def _confirm_and_export(self, actions: list, copy_to_dump: bool,
                            dump_filenames: set | None = None, exporter=None,
                            ask: bool = True) -> bool:
        """Rueckfragen (Konflikte, Bestaetigung) und Start des Exports fuer den
        eingefrorenen Plan. dump_filenames: die von den Export-Kriterien
        gepruefte Dateimenge (None = keine Kriterien aktiv). exporter: der
        Exporter des Prechecks. ask=False: ohne die allgemeine Rueckfrage
        "Export bestätigen" (der Nutzer hat den Export mit "Ausführen" schon
        gewollt) — die Konflikt-Rueckfrage kommt immer. Rueckgabe: True, wenn
        der Export gestartet wurde."""
        # Konflikte: Dateien die schon in der Library liegen
        conflicts = [a for a in actions if a.get("exists")]
        skip_filenames: set[str] = set()

        if conflicts:
            skip_filenames = self._ask_overwrite(conflicts)
            if skip_filenames is None:
                # Abbruch
                return False

        if ask and not self._ask_export(actions, skip_filenames, copy_to_dump):
            return False
        if self._autocue_writing():
            # Waehrend der Rueckfragen lief kein Export (_busy aus) — in der
            # Zeit kann Auto-Cue mit dem Setzen begonnen haben.
            self._status.setText(t("Auto-Cue schreibt gerade Cues – bitte gleich noch einmal 'Ausführen'."))
            return False

        self._start_export(actions, copy_to_dump, skip_filenames, dump_filenames, exporter)
        return True

    def _ask_export(self, actions: list, skip_filenames: set, copy_to_dump: bool) -> bool:
        """Rueckfrage "Export bestätigen"; True = "Ja"."""
        dump_info = t(" + Kopie in den Handy Lokal Speicher") if copy_to_dump else ""
        n_total = len(actions)
        n_skip = len(skip_filenames)
        n_export = n_total - n_skip
        skip_info = t(" ({n_skip} werden geskippt)").format(n_skip=n_skip) if n_skip else ""

        msg = QMessageBox(self)
        msg.setWindowTitle(t("Export bestätigen"))
        msg.setText(
            t("{n_export} von {n_total} Dateien kopieren{dump_info} und exportierte Quellen löschen?{skip_info}").format(
                n_export=n_export, n_total=n_total, dump_info=dump_info, skip_info=skip_info,
            )
        )
        msg.setIcon(QMessageBox.Icon.NoIcon)
        # Keine StandardButtons: die kommen ohne geladenen qtbase-Translator
        # immer englisch ("Yes"/"No") - daher eigene, via t() uebersetzte Buttons.
        yes_btn = msg.addButton(t("Ja"), QMessageBox.ButtonRole.YesRole)
        no_btn = msg.addButton(t("Nein"), QMessageBox.ButtonRole.NoRole)
        msg.setDefaultButton(yes_btn)
        msg.setEscapeButton(no_btn)
        msg.exec()
        return msg.clickedButton() is yes_btn

    def _start_export(self, actions: list, copy_to_dump: bool, skip_filenames: set,
                      dump_filenames: set | None, exporter) -> None:
        """Startet den ExportWorker fuer den bestaetigten, eingefrorenen Plan."""
        self._busy = True
        self._export_counts = (0, 0)
        self._export_copy_to_dump = bool(copy_to_dump)
        self._btn_execBtn.setEnabled(False)
        self._btn_reloadBtn.setEnabled(False)
        # Vorhoer-Player: genau die Quellen, die der Export gleich loescht
        # (Plan ohne geskippte Konflikte — Exporter.execute Phase 3), sperren
        # und freigeben, falls eine davon gerade laeuft. Eine im Player
        # geladene Quelle liesse sich unter Windows nicht loeschen -> Track
        # laege doppelt in Quelle und Library (Review 01.11.2026). VOR dem
        # Worker-Start und hier im GUI-Thread: der Plan steht fest, also ohne
        # jedes Warten. Alles ausserhalb des Plans spielt weiter; aufgehoben
        # werden die Sperren beim Lauf-Ende (BasePage._set_run_state).
        self._claim_run_files(
            a["src"] for a in actions if a["filename"] not in skip_filenames
        )
        self._progress_reset(self._progress)
        self._status.setText(t("Exportiere..."))

        self._worker = ExportWorker(
            actions,
            copy_to_dump=copy_to_dump,
            skip_filenames=skip_filenames,
            dump_filenames=dump_filenames,
            exporter=exporter,
        )
        self._worker.log_message.connect(lambda msg: self._log(msg))
        self._worker.progress.connect(self._on_export_progress)
        self._worker.phase.connect(self._on_export_phase)
        self._worker.finished_result.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _ask_overwrite(self, conflicts: list) -> set[str] | None:
        """Fragt ob vorhandene Library-Dateien überschrieben werden sollen.

        Rueckgabe:
            set[str]: Dateinamen die geskippt werden sollen (kann leer sein)
            None:     Benutzer hat den ganzen Export abgebrochen
        """
        max_show = 15
        names = [a["filename"] for a in conflicts]
        shown = "\n".join(f"  - {n}" for n in names[:max_show])
        more = (
            t("  ... und {n} weitere").format(n=len(names) - max_show)
            if len(names) > max_show else ""
        )
        # Newline-Trenner vor 'more' nur wenn 'more' nicht leer ist.
        if more:
            more = "\n" + more

        msg = QMessageBox(self)
        msg.setWindowTitle(t("Bereits in Library vorhanden"))
        msg.setIcon(QMessageBox.Icon.Question)
        msg.setText(
            t("{count} Datei(en) liegen bereits in der Library:\n\n{shown}{more}\n\nSollen diese Dateien überschrieben werden?").format(
                count=len(conflicts), shown=shown, more=more,
            )
        )
        msg.setInformativeText(
            t("Ja: Vorhandene Dateien werden überschrieben, Quellen anschließend gelöscht.\nNein: Vorhandene Dateien werden übersprungen und bleiben unverändert in der Quelle.")
        )
        btn_yes = msg.addButton(t("Überschreiben"), QMessageBox.ButtonRole.AcceptRole)
        btn_no = msg.addButton(t("Skippen"), QMessageBox.ButtonRole.RejectRole)
        btn_cancel = msg.addButton(t("Abbrechen"), QMessageBox.ButtonRole.DestructiveRole)
        msg.setDefaultButton(btn_no)
        msg.exec()

        clicked = msg.clickedButton()
        if clicked is btn_cancel:
            return None
        if clicked is btn_yes:
            return set()  # nichts skippen -> alle überschreiben
        # btn_no oder Default -> alle Konflikte skippen
        return {a["filename"] for a in conflicts}

    def _on_progress(self, current: int, total: int):
        self._progress.setMaximum(total)
        self._progress.setValue(current)

    def _on_export_progress(self, current: int, total: int):
        # Zaehler des eigentlichen Exports (Tracks) merken: der Duplikat-Check
        # fuettert danach denselben Balken mit SEINEN Zaehlern (Library-
        # Dateien) — _finalize_export stellt den Export-Stand als Endstand
        # wieder her.
        self._export_counts = (current, total)
        self._on_progress(current, total)

    def _on_export_phase(self, key: str):
        """ExportWorker.phase: Nachphase ohne eigenen Zaehler. Nach dem letzten
        Tick (n/n) bearbeitet genreTitleNameAdder.pyw noch den Dump — die
        Anzeige stand solange auf "17 / 17" mit voller Leiste und dem Status
        "Exportiere...", als haenge ein fertiger Export (10.11.2026). Der
        Endstand bleibt der Export (_export_counts, _finalize_export)."""
        if key == "title_adder":
            self._set_run_phase(t("Dump wird nachbearbeitet (genreTitleNameAdder)..."))

    def _on_dupe_progress(self, current: int, total: int):
        # Echter Fortschritt fuer den Duplikat-Check (loest das anfaengliche
        # indeterminate ab, sobald der Worker die Dateien gezaehlt hat). Der
        # Statustext bleibt der Phasenname OHNE Zaehler ("Checking
        # Duplicates...", gesetzt in _on_finished): mit Zaehler blendete ihn
        # die BasePage als Duplikat der Kennzahl aus — sichtbar blieb eine
        # nackte Zahl (Library-Dateien!), die nach Export-Tracks aussah.
        self._progress.setMaximum(total)
        self._progress.setValue(current)

    def _on_finished(self, result: dict):
        self._export_result = result

        # Duplikat-Check startet. Bis der Worker die Library-Dateien gezaehlt
        # hat und der erste progress-Callback kommt, bleibt die Bar
        # indeterminate (setMaximum(0)); danach schaltet _on_dupe_progress auf
        # echten current/total um. Die sofortige Konsolen-Zeile macht klar,
        # DASS der Check laeuft — vorher zappelte nur die Progressbar ohne
        # erkennbaren Grund.
        self._progress.setMaximum(0)
        self._progress.setStyleSheet("")
        self._status.setText(t("Checking Duplicates..."))
        self._log_as("DuplicateChecker", t("Suche nach Duplikaten in der Library..."))

        self._dupe_worker = DuplicateCheckWorker()
        self._dupe_worker.log_message.connect(lambda msg: self._log_as("DuplicateChecker", msg))
        self._dupe_worker.progress.connect(self._on_dupe_progress)
        self._dupe_worker.finished_result.connect(self._on_dupes_finished)
        self._dupe_worker.error.connect(self._on_dupe_error)
        self._dupe_worker.start()

    def _on_dupes_finished(self, result: dict):
        dupes = result.get("duplicates", [])
        if dupes:
            self._log_as(
                "DuplicateChecker",
                t("{n} Duplikate in Library gefunden!").format(n=len(dupes)),
            )
            for orig, dup in dupes[:10]:
                self._log_as("DuplicateChecker", f"  {orig} <-> {dup}")
        else:
            self._log_as("DuplicateChecker", t("Keine Duplikate in Library gefunden."))

        # Kein Artist-Watcher mehr im Anschluss (bis 08.11.2026): der Lauf
        # gehoert zum Watcher-Modul ("Watcher ausfuehren").
        self._finalize_export()

    def _on_dupe_error(self, msg: str):
        """Der Duplikat-Check ist ein UNKRITISCHER Nachlauf: der eigentliche
        Export (Kopieren/Loeschen) ist hier bereits abgeschlossen. Ein Fehler
        darf den Export daher NICHT als fehlgeschlagen markieren (frueher auf
        _on_error verdrahtet) — das liess den Post-Export-Flow stehen (kein
        _finalize_export, _planned_actions nicht geleert) und ein zweiter Klick
        lief auf bereits geloeschten Quellpfaden. Stattdessen loggen und den
        normalen Anschluss (finalize) wie bei "keine Duplikate"
        fortsetzen."""
        self._log_as("DuplicateChecker", t("Duplikat-Check Fehler: {msg}").format(msg=msg))
        self._on_dupes_finished({"duplicates": []})

    def _finalize_export(self):
        self._busy = False
        # Endstand = exportierte Tracks, nicht der Zaehler des letzten
        # Nachlaufs (sonst meldete die Player-Leiste z.B. "120 / 120").
        current, total = self._export_counts
        if total:
            self._progress.setMaximum(total)
            self._progress.setValue(current)
        self._progress_done(self._progress, success=True)
        self._btn_reloadBtn.setEnabled(True)

        r = self._export_result
        # "gedumpt" nur nennen, wenn der Handy Lokal Speicher bei diesem Export an war.
        done = (t("Fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {dumped} gedumpt, {deleted} gelöscht, {n_errors} Fehler")
                if self._export_copy_to_dump else
                t("Fertig: {copied} neu, {overwritten} überschrieben, {skipped} geskippt, {deleted} gelöscht, {n_errors} Fehler"))
        self._status.setText(
            done.format(
                copied=r.get("copied", 0),
                overwritten=r.get("overwritten", 0),
                skipped=r.get("skipped", 0),
                dumped=r.get("dumped", 0),
                deleted=r.get("deleted", 0),
                n_errors=len(r.get("errors", [])),
            )
        )

        self._planned_actions.clear()
        self._table.setRowCount(0)
        # Auto-Cue: die frisch exportierten Tracks pruefen (Status). Die
        # Exportliste hat der Exporter schon geschrieben.
        service = self._autocue
        if service is not None:
            service.note_export(list(r.get("exported") or []))
        # Verlauf: die frisch exportierten Tracks stehen in der Exportliste.
        self._history_changed()
        # Quellverzeichnis hat sich durch den Export geändert -> neu einlesen.
        # Einen Tick spaeter: _on_discovery_started() setzt den Status sofort
        # auf "Lade Dateien..." und ueberschriebe sonst die Fertig-Meldung, die
        # die Player-Leiste gerade (verzoegert) abholt.
        QTimer.singleShot(0, self._start_discovery)

    def _on_error(self, msg: str):
        self._busy = False
        self._progress_done(self._progress, success=False)
        self._btn_reloadBtn.setEnabled(True)
        self._btn_execBtn.setEnabled(True)
        self._status.setText(t("Fehler: {msg}").format(msg=msg))
        self._log(t("FEHLER: {msg}").format(msg=msg))
        # Auto-Cue: was vor dem Fehler schon kopiert war, steht bereits in der
        # Exportliste (der Exporter schreibt sie je Datei) — ein Status zeigt es.
        service = self._autocue
        if service is not None:
            service.request_status("export")
        self._history_changed()

    def _on_cell_double_clicked(self, row: int, col: int):
        # Row-Key statt Zeilenindex: die Tabelle kann sortiert sein.
        key = self._table.row_key(row)
        if col == 0 and isinstance(key, int) and 0 <= key < len(self._planned_actions):
            self._open_file(self._planned_actions[key]["src"])

    def _preview_queue(self):
        return self._queue_from_table(
            self._table,
            lambda k: self._planned_actions[k]["src"]
            if isinstance(k, int) and 0 <= k < len(self._planned_actions) else None,
        )

    def _on_delete_rows(self, keys: list):
        # Shift+Entf -> Papierkorb (BasePage-Helfer); Keys sind Indizes in
        # _planned_actions, Pfad ist die Quelldatei ("src").
        self._delete_rows_to_trash(
            keys,
            lambda k: self._planned_actions[k]["src"]
            if isinstance(k, int) and 0 <= k < len(self._planned_actions) else None,
        )
