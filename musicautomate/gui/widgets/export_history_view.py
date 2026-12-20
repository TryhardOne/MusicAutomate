"""Verlaufs-Ansicht der Export-Seite (28.11.2026).

Kein eigenes Modul: alles kommt ueber den Export in die Library, also zeigt
die Export-Seite auch, WAS wann dorthin kam. Der Knopf "Verlauf" tauscht die
Export-Tabelle gegen diese Ansicht (ExportPage._show_history).

Inhalt: jeder Export eine Zeile — Zeitpunkt, Datei, Genre(-Ordner), Rechner,
neu/ueberschrieben —, juengste zuerst, per Klick auf den Kopf umsortierbar.
Das Suchfeld blendet Zeilen aus, die nicht JEDES eingegebene Wort enthalten
(Datei, Genre, Rechner, Datum). Eine Datei, die nicht mehr an ihrem Ort liegt
(verschoben, umbenannt, geloescht), steht gedimmt da.

Die Ansicht rechnet und liest nichts selbst: die Zeilen (HistoryRow) kommen
fertig aus core/export_history.load_history, geladen im Worker der Seite.
Sie ist eine reine Liste: sie loescht und aendert nie etwas (kein Shift+Entf,
keine Bearbeitung) und spielt nichts ab — Doppelklick und Enter tun nichts
(seit 28.11.2026: Abspielen aus der Library per Klick ist nicht erwuenscht).

Rechtsklick auf eine Zeile (Kontextmenue-Taste bzw. Shift+F10: die aktuelle
Zeile) -> "Im Ordner anzeigen": der Explorer oeffnet den Ordner der Datei,
die Datei ausgewaehlt (reveal_in_folder, 02.12.2026). Liegt sie nicht
mehr dort bzw. ist sie ein Export eines anderen Rechners, der hier fehlt, ist
der Eintrag grau, der Grund steht dabei.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from dataclasses import replace

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QContextMenuEvent, QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from musicautomate.core.i18n import get_language, t
from musicautomate.gui.widgets.auto_row_table import AutoRowTable, SORT_KEY_ROLE, SortKeyItem
from musicautomate.gui.widgets.beatport_widgets import (
    BADGE_VARIANT_ROLE, EXPORT_HISTORY_BADGES, PILL_COLOR_ROLE, install_badges, install_pills,
)

# Schrift einer Zeile, deren Datei nicht mehr an ihrem Ort liegt.
MISSING_COLOR = "#6b6b6b"

_LOADING, _ERROR, _ROWS = "loading", "error", "rows"

log = logging.getLogger(__name__)

# Explorer per Shell-API nur unter Windows; sonst (Entwicklung) den Ordner.
_WINDOWS = sys.platform == "win32"


def reveal_in_folder(path: str) -> None:
    """Oeffnet den Ordner von path im Datei-Explorer, die Datei ausgewaehlt.

    Kehrt sofort zurueck: das Nachsehen auf der Library (Cloud-Laufwerk) und der
    Explorer-Aufruf laufen in einem Hintergrund-Thread — der GUI-Thread fasst
    den Pfad nicht an und wartet auf nichts.

    "Zentriert" (Anforderung vom 02.12.2026) bietet Windows nicht an:
    SHOpenFolderAndSelectItems wie explorer /select waehlen die Datei aus und
    scrollen sie in den sichtbaren Bereich (IShellView::SelectItem kennt nur
    SVSI_ENSUREVISIBLE, keine Mitte).

    Ausserhalb von Windows (Entwicklung): nur der Ordner, per QDesktopServices
    (startet den Dateimanager, wartet nicht, liest nichts)."""
    if _WINDOWS:
        threading.Thread(target=_reveal_windows, args=(path,), name="reveal-in-folder", daemon=True).start()
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


def _reveal_windows(path: str) -> None:
    """Hintergrund-Thread (reveal_in_folder). Liegt die Datei da: per
    Shell-API auswaehlen, faellt die aus, per explorer /select. Liegt sie nicht
    (mehr) da — die Liste konnte es nicht pruefen —, KEIN /select (der Explorer
    oeffnete dann "Dokumente"), sondern nur der Ordner, wenn es ihn gibt. Wirft
    nie: Fehler gehen ins Datei-Log."""
    path = os.path.normpath(path)
    try:
        if not os.path.isfile(path):
            folder = os.path.dirname(path)
            if os.path.isdir(folder):
                os.startfile(folder)
            else:
                log.warning("show in folder: neither file nor folder reachable: %s", path)
            return
        try:
            if _shell_select(path):
                return
        except Exception:
            log.debug("show in folder: SHOpenFolderAndSelectItems failed: %s", path, exc_info=True)
        _explorer_select(path)
    except Exception:
        log.warning("show in folder failed: %s", path, exc_info=True)


def _shell_select(path: str) -> bool:
    """SHOpenFolderAndSelectItems (shell32): oeffnet den Ordner — ein schon
    offenes Explorer-Fenster wird wiederverwendet — und waehlt die Datei aus.
    Der Pfad geht als Unicode-String an die API, nicht durch eine
    Befehlszeile (Kommas, Leerzeichen, Umlaute sind kein Thema). True, wenn
    die Shell den Aufruf angenommen hat. Nur unter Windows."""
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32")
    ole32 = ctypes.WinDLL("ole32")
    shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
    shell32.ILCreateFromPathW.restype = ctypes.c_void_p
    shell32.ILFree.argtypes = [ctypes.c_void_p]
    shell32.ILFree.restype = None
    shell32.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, wintypes.DWORD]
    shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    # COINIT_APARTMENTTHREADED; S_FALSE (schon initialisiert) zaehlt mit.
    initialized = ole32.CoInitializeEx(None, 0x2) >= 0
    try:
        pidl = shell32.ILCreateFromPathW(path)
        if not pidl:
            return False
        try:
            # cidl 0: pidl ist die Datei selbst -> ihr Ordner, sie ausgewaehlt.
            return shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0) >= 0
        finally:
            shell32.ILFree(pidl)
    finally:
        if initialized:
            ole32.CoUninitialize()


def _explorer_select(path: str) -> None:
    """Rueckfall: explorer /select,"<pfad>" als EINE fertige Befehlszeile —
    eine Argumentliste quotete subprocess anders, als explorer.exe sie liest
    (Kommas im Dateinamen). Wartet nicht auf den Explorer."""
    subprocess.Popen('explorer /select,"' + path + '"')


def _shown_genre(row) -> str:
    """Genre der Zeile fuer Spalte, Sortierung und Suche: das Genre der Datei
    (HistoryRow.shown_genre, "Techno Peak"), sonst der Ordner (04.12.2026)."""
    return getattr(row, "shown_genre", None) or row.genre


class ExportHistoryView(QWidget):
    """set_loading() / set_rows(rows) / set_error(msg) zeichnen."""

    # "Rechner" (vom Programm ein-/ausgeblendet) steht vor "Status". Gestreckt
    # wird die letzte SICHTBARE Spalte (AutoRowTable._stretch_col) — seit dem
    # Kopf-Menue (30.11.2026) kann der Nutzer jede Spalte ausser "Datei"
    # ausblenden, auch "Status".
    COL_WHEN, COL_FILE, COL_GENRE, COL_HOST, COL_STATUS = range(5)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list = []            # HistoryRow, Index = Row-Key
        self._haystacks: list[str] = []  # Suchtext je Zeile (casefold), gleicher Index
        self._state = _ROWS
        self._error = ""
        self._shown = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(12)
        self._search = QLineEdit(self)
        self._search.setObjectName("historySearch")
        self._search.setPlaceholderText(t("Suchen (Artist, Titel, Genre) ..."))
        self._search.setClearButtonEnabled(True)
        self._search.setMaximumWidth(420)
        self._search.textChanged.connect(self._apply_filter)
        bar.addWidget(self._search, 1)
        self._info = QLabel("", self)
        self._info.setObjectName("statusLabel")
        self._info.setTextFormat(Qt.TextFormat.PlainText)
        bar.addWidget(self._info, 0, Qt.AlignmentFlag.AlignVCenter)
        bar.addStretch(1)
        layout.addLayout(bar)

        table = self._table = AutoRowTable(self)
        table.setColumnCount(5)
        table.setHorizontalHeaderLabels([
            t("Exportiert"), t("Datei"), t("Genre"), t("Rechner"), t("Status"),
        ])
        install_pills(table, [self.COL_GENRE])
        install_badges(table, {self.COL_STATUS: EXPORT_HISTORY_BADGES})
        # Zeit und Status mittig; Datei, Genre-Pills und Rechner (ein Name)
        # linksbuendig (Stand 01.12.2026).
        table.set_centered_columns({self.COL_WHEN, self.COL_STATUS})
        header = table.horizontalHeader()
        header.setSectionResizeMode(self.COL_WHEN, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_FILE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_GENRE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_HOST, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
        table.enable_persistent_widths("export_history", ("when", "file", "genre", "host", "status"))
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # Juengste zuerst. Der Sortierschluessel der Zeit-Spalte ist der Rang
        # aus dem Core (dort entscheidet bei gleicher Sekunde die
        # Schreibreihenfolge) — nicht der angezeigte Text.
        # Das Ausblenden des Suchfelds ueberlebt das Umsortieren von selbst:
        # Qt merkt sich ausgeblendete Zeilen ueber den Layout-Wechsel hinweg
        # (tests/test_export_history_view: test_filter_survives_sorting_...).
        table.enable_click_sort(default_col=self.COL_WHEN,
                                default_order=Qt.SortOrder.DescendingOrder)
        # Nur ein Rechner (der Normalfall, und vor dem ersten Laden): keine
        # Spalte, in der ueberall dasselbe steht.
        table.set_column_visible(self.COL_HOST, False)
        # Rechtsklick -> "Im Ordner anzeigen" (02.12.2026). Abgefangen
        # wird das Kontextmenue-Ereignis selbst, nicht customContextMenuRequested:
        # nur das Ereignis sagt, ob es von der Maus kam (gilt die Zeile unter
        # der Maus, Position im Viewport) oder von der Tastatur
        # (Kontextmenue-Taste, Shift+F10 — an die Tabelle, mit einer Position
        # in TABELLEN-Koordinaten; gilt die aktuelle Zeile).
        self._viewport = table.viewport()
        table.installEventFilter(self)
        self._viewport.installEventFilter(self)
        layout.addWidget(table, 1)

        self._update_info()

    # ------------------------------------------------------------------
    # Zugriff
    # ------------------------------------------------------------------

    @property
    def table(self) -> AutoRowTable:
        return self._table

    @property
    def search_field(self) -> QLineEdit:
        return self._search

    def info_text(self) -> str:
        return self._info.text()

    def set_filter(self, text: str) -> None:
        self._search.setText(text)

    # ------------------------------------------------------------------
    # Kontextmenue: "Im Ordner anzeigen"
    # ------------------------------------------------------------------

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.ContextMenu:
            table = self._table
            keyboard = event.reason() == QContextMenuEvent.Reason.Keyboard
            if obj is self._viewport and not keyboard:
                self._show_row_menu(table.rowAt(event.pos().y()), event.globalPos())
                return True
            if obj is table and keyboard:
                row = table.currentRow()
                if row >= 0 and not table.isRowHidden(row):
                    index = table.model().index(row, self.COL_FILE)
                    table.scrollTo(index)
                    center = table.visualRect(index).center()
                    self._show_row_menu(row, self._viewport.mapToGlobal(center))
                return True
        return super().eventFilter(obj, event)

    def build_row_menu(self, view_row: int):
        """Das Menue fuer eine Ansichts-Zeile; None ohne Zeile. Eine Datei,
        die nicht mehr dort liegt (bzw. ein fremder Export, der hier fehlt),
        bekommt den Eintrag grau, mit dem Grund im Text und im Tooltip.
        exists None (nicht pruefbar): versuchen."""
        key = self._table.row_key(view_row) if view_row >= 0 else None
        if not isinstance(key, int) or not 0 <= key < len(self._rows):
            return None
        row = self._rows[key]
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        if row.exists is False and getattr(row, "foreign", False):
            action = menu.addAction(t("Im Ordner anzeigen – nicht in der Library dieses Rechners"))
            action.setToolTip(t("Auf {host} exportiert – liegt nicht in der Library dieses Rechners.").format(
                host=row.host))
            action.setEnabled(False)
        elif row.exists is False or not row.path:
            action = menu.addAction(t("Im Ordner anzeigen – Datei liegt nicht mehr dort"))
            action.setToolTip(t("Die Datei liegt nicht mehr an diesem Ort (verschoben, umbenannt oder gelöscht)."))
            action.setEnabled(False)
        else:
            action = menu.addAction(t("Im Ordner anzeigen"))
            action.triggered.connect(lambda _checked=False, path=row.path: reveal_in_folder(path))
        return menu

    def _show_row_menu(self, view_row: int, global_pos) -> None:
        menu = self.build_row_menu(view_row)
        if menu is None:
            return
        self._exec_menu(menu, global_pos)
        menu.deleteLater()

    def _exec_menu(self, menu, global_pos) -> None:
        menu.exec(global_pos)

    # ------------------------------------------------------------------
    # Zeichnen
    # ------------------------------------------------------------------

    def set_loading(self) -> None:
        """Ein Laden laeuft. Die bisherigen Zeilen bleiben stehen (kein
        Flackern beim Neu-Laden), nur die Infozeile sagt es."""
        self._state = _LOADING
        self._update_info()

    def set_error(self, msg: str) -> None:
        self._rows = []
        self._haystacks = []
        self._table.setRowCount(0)
        self._state = _ERROR
        self._error = str(msg)
        self._update_info()

    def set_rows(self, rows) -> bool:
        """rows: HistoryRow-Liste in Core-Reihenfolge (juengste zuerst).
        Rueckgabe False: derselbe Stand wie schon angezeigt — die Tabelle
        bleibt stehen (Auswahl, Scroll-Position, kein Neuaufbau im GUI-Thread;
        die Seite laedt bei jedem Blick auf den Verlauf neu)."""
        rows = list(rows)
        if self._state != _ERROR and rows == self._rows and self._table.rowCount() == len(rows):
            self._state = _ROWS
            self._update_info()
            return False
        self._rows = rows
        self._state = _ROWS
        table = self._table
        total = len(self._rows)
        dim = QBrush(QColor(MISSING_COLOR))
        gone_tip = t("Die Datei liegt nicht mehr an diesem Ort (verschoben, umbenannt oder gelöscht).")
        hosts: set[str] = set()
        haystacks: list[str] = []
        table.setRowCount(0)
        table.setRowCount(total)
        for index, row in enumerate(self._rows):
            when_text = self._format_when(row.when)
            when_item = SortKeyItem(when_text)
            when_item.setData(SORT_KEY_ROLE, total - index)
            status_item = QTableWidgetItem(t("Überschrieben") if row.overwritten else t("Neu"))
            items = {
                self.COL_WHEN: when_item,
                self.COL_FILE: QTableWidgetItem(row.filename),
                # Genre der Datei, nicht der Sammelordner (04.12.2026).
                self.COL_GENRE: QTableWidgetItem(_shown_genre(row)),
                self.COL_HOST: QTableWidgetItem(row.host),
                self.COL_STATUS: status_item,
            }
            if row.exists is False and getattr(row, "foreign", False):
                # Export eines anderen Rechners, der hier nicht liegt: dessen
                # Library ist nicht diese — kein "verschoben", nicht gedimmt.
                foreign_tip = t("Auf {host} exportiert – liegt nicht in der Library dieses Rechners.").format(
                    host=row.host)
                for item in items.values():
                    item.setToolTip(foreign_tip)
            elif row.exists is False:
                for item in items.values():
                    item.setForeground(dim)
                    item.setToolTip(gone_tip)
                status_item.setData(BADGE_VARIANT_ROLE, "neutral")
                items[self.COL_GENRE].setData(PILL_COLOR_ROLE, MISSING_COLOR)
            elif getattr(row, "renamed_from", ""):
                # Im selben Ordner umbenannt wiedergefunden (core, 02.12.2026).
                renamed_tip = row.renamed_note
                for item in items.values():
                    item.setToolTip(renamed_tip)
            for col, item in items.items():
                table.setItem(index, col, item)
            table.set_row_key(index, index)
            hosts.add(row.host)
            haystacks.append(" ".join((row.filename, _shown_genre(row), row.host, when_text)).casefold())
        self._haystacks = haystacks
        table.set_column_visible(self.COL_HOST, len(hosts) > 1)
        table.reapply_sort()
        self._apply_filter()
        return True

    def update_genres(self, rows) -> bool:
        """Die gelesenen Genres nachreichen (Gegenpruefung 04.12.2026): rows
        sind dieselben Zeilen wie die gezeigten, nur mit genre_tag. Getauscht
        werden nur die Genre-Zellen und der Suchtext — kein Neuaufbau:
        Auswahl, Scroll-Position und Sortierung bleiben; ist nach Genre
        sortiert, wird neu sortiert, die Suche neu angewandt. Sind es andere
        Zeilen, baut set_rows neu. Rueckgabe: ob sich etwas geaendert hat."""
        rows = list(rows)
        try:
            same = (self._state != _ERROR and len(rows) == len(self._rows) == self._table.rowCount()
                    and all(replace(new, genre_tag=old.genre_tag) == old for new, old in zip(rows, self._rows)))
        except TypeError:
            same = False   # keine HistoryRow (dataclass): neu aufbauen
        if not same:
            return self.set_rows(rows)
        table = self._table
        view_rows = {table.row_key(r): r for r in range(table.rowCount())}
        changed = False
        for index, (new, old) in enumerate(zip(rows, self._rows)):
            if new.genre_tag == old.genre_tag:
                continue
            changed = True
            r = view_rows.get(index)
            item = table.item(r, self.COL_GENRE) if r is not None else None
            if item is not None:
                item.setText(_shown_genre(new))
            self._haystacks[index] = " ".join(
                (new.filename, _shown_genre(new), new.host, self._format_when(new.when))).casefold()
        self._rows = rows
        self._state = _ROWS
        if changed:
            if table.sort_column() == self.COL_GENRE:
                table.reapply_sort()
            self._apply_filter()
        else:
            self._update_info()
        return changed

    @staticmethod
    def _format_when(when) -> str:
        """28.11.2026 11:59 (deutsch) bzw. 2026-11-28 11:59 (englisch);
        "—" ohne lesbare Zeit."""
        if when is None:
            return "—"
        return when.strftime("%Y-%m-%d %H:%M" if get_language() == "en" else "%d.%m.%Y %H:%M")

    def _apply_filter(self, *_args) -> None:
        tokens = self._search.text().casefold().split()
        table = self._table
        shown = 0
        for view_row in range(table.rowCount()):
            key = table.row_key(view_row)
            hay = self._haystacks[key] if isinstance(key, int) and 0 <= key < len(self._haystacks) else ""
            visible = all(token in hay for token in tokens)
            table.setRowHidden(view_row, not visible)
            shown += 1 if visible else 0
        self._shown = shown
        self._update_info()

    def _update_info(self) -> None:
        if self._state == _LOADING:
            text = t("Lade Verlauf...")
        elif self._state == _ERROR:
            text = t("Verlauf nicht lesbar: {msg}").format(msg=self._error)
        else:
            total = len(self._rows)
            if total == 0:
                text = t("Noch keine Exporte aufgezeichnet.")
            elif self._search.text().split():
                text = t("{shown} von {n} Exporten").format(shown=self._shown, n=total)
            else:
                text = t("1 Export") if total == 1 else t("{n} Exporte").format(n=total)
                missing = sum(1 for row in self._rows
                              if row.exists is False and not getattr(row, "foreign", False))
                if all(row.exists is None for row in self._rows):
                    # Kein einziger Ordner liess sich pruefen: die Library ist
                    # nicht erreichbar (Cloud-Laufwerk nicht eingebunden).
                    text += " \u00b7 " + t("Library nicht erreichbar – Dateien nicht geprüft")
                elif missing == 1:
                    text += " · " + t("1 Datei liegt nicht mehr dort")
                elif missing:
                    text += " · " + t("{n} Dateien liegen nicht mehr dort").format(n=missing)
        self._info.setText(text)
