"""AutoRowTable — QTableWidget, dessen Zeilenhöhe der konfigurierbaren
Tabellen-Schriftgröße (Einstellungen ▸ Schriftgrößen ▸ ``font_table``) folgt,
damit vergrößerte Schrift Zellentext nie oben/unten am Zeilenrand abschneidet.

Warum es das braucht
--------------------
Qt friert die vertikale *default section size* eines QTableView beim Bau ein
(abgeleitet aus der damaligen Widget-Schrift). Eine größere ``font-size`` per
App-Stylesheet zeichnet den Text zwar größer, lässt die Zeilenhöhe aber
unverändert → Unterlängen bzw. ganze Zeilen werden vom Zeilenrand abgeschnitten
(gemeldet im Genre-Modul).

``ResizeToContents`` auf dem vertikalen Header würde es auch lösen, ist aber auf
großen Tabellen (ganze Bibliothek) ~14× langsamer (gemessen: 215 ms vs. 15 ms
bei 4000 Zeilen). Stattdessen halten wir eine *uniforme* Zeilenhöhe (O(1)) und
berechnen sie aus den aktuellen Font-Metriken.

Live: Wird das App-Stylesheet mit neuer ``font_table``-Größe neu gesetzt
(``settings_page._reapply_theme``), liefert Qt jedem betroffenen Widget ein
``FontChange``-Event — das fangen wir ab und ziehen die Zeilenhöhe sofort nach.
Kein Zutun der Settings-Page nötig; jede Tabelle hält sich selbst aktuell.
"""

from PySide6.QtWidgets import (
    QAbstractItemDelegate, QAbstractItemView, QApplication, QHeaderView, QMenu,
    QStyle, QStyledItemDelegate, QStyleOptionHeader, QStyleOptionViewItem,
    QTableWidget, QTableWidgetItem,
)
from PySide6.QtGui import QFontMetrics, QIcon
from PySide6.QtCore import (
    QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QPersistentModelIndex,
    QRect, QSize, Qt, QTimer, Signal,
)

from musicautomate.core.config import Config
from musicautomate.core.i18n import t

# Config-Key fuer gemerkte Spaltenbreiten: {tabellen_key: {spalten_id: px}}.
# Die Spalten-ID gibt die Seite vor (enable_persistent_widths); ohne IDs ist es
# die Spaltennummer — so sah der Eintrag bis zum 30.11.2026 immer aus.
COLUMN_WIDTHS_KEY = "table_column_widths"
# Config-Key fuer vom Nutzer ausgeblendete Spalten (Rechtsklick auf den
# Tabellenkopf, 30.11.2026): {tabellen_key: [spalten_id, ...]}.
HIDDEN_COLUMNS_KEY = "table_hidden_columns"


# Vertikaler Puffer über der reinen Textzeilenhöhe. Das QSS ``::item``-Padding
# ist 5px oben + 5px unten = 10px; +14 lässt etwas Luft, damit auch Descender
# und Akzente nie den Rand berühren.
_ROW_PADDING = 14

# Item-Data-Rollen für die Klick-Sortierung. Bewusst weit weg von UserRole:
# GenrePage nutzt UserRole bereits als Wert-Cache (Artist Spalte 1, Genre
# Spalte 2).
ROW_KEY_ROLE = Qt.ItemDataRole.UserRole + 101   # Zeilen-Identität (Datenindex)
SORT_KEY_ROLE = Qt.ItemDataRole.UserRole + 102  # expliziter Sortier-Schlüssel
_FILL_SLOT_ROLE = Qt.ItemDataRole.UserRole + 103  # nur kurz beim Wiederherstellen der Fuell-Reihenfolge

# Ausrichtung (set_centered_columns, Stand 01.12.2026): Spalten mit kurzem,
# festem Inhalt zentriert, Freitext linksbuendig — Zelle und Kopf gleich.
ALIGN_CENTER = Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
ALIGN_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

# Luft zwischen Kopftext und Sortierpfeil (header_width_hint).
_ARROW_GAP = 4

# Schlüsseltypen, deren hash zu == passt (Python garantiert das für Zahlen
# untereinander: 1 == 1.0 == True haben denselben hash) — nur sie kommen in
# die Zuordnung von row_for_key. Alles andere (eigene Klassen mit eigenem
# __eq__, Listen) geht den linearen Weg, damit ``==`` entscheidet wie bisher.
_INDEXABLE_KEY_TYPES = frozenset((int, float, bool, str, type(None)))


def _indexable_key(key) -> bool:
    kind = type(key)
    if kind is tuple:
        return all(_indexable_key(part) for part in key)
    return kind in _INDEXABLE_KEY_TYPES


class SortKeyItem(QTableWidgetItem):
    """QTableWidgetItem mit explizitem Sortier-Schlüssel (SORT_KEY_ROLE).

    Für Spalten, deren Anzeige-Text nicht lexikographisch sortierbar ist —
    Zahlen als Text ("9" < "100"), dB-Werte mit "-"-Platzhalter, "M:SS"-Längen.
    Ohne gesetzten Schlüssel (auf einer der beiden Seiten) wird der Text
    verglichen, wie es Qt für gewöhnliche Zellen tut.
    """

    def __lt__(self, other):
        a = self.data(SORT_KEY_ROLE)
        b = other.data(SORT_KEY_ROLE) if isinstance(other, QTableWidgetItem) else None
        if a is not None and b is not None:
            try:
                return a < b
            except TypeError:
                return str(a) < str(b)
        # NICHT super().__lt__(other): unter PySide 6.12 landet der Aufruf
        # wieder in dieser Ueberschreibung — endlose Rekursion, im besten Fall
        # "RecursionError" und eine unsortierte Spalte, im schlechtesten ein
        # Absturz des Programms (01.12.2026, Klick auf "Quelle" im Watcher:
        # Badge-Zellen ohne Schluessel).
        other_text = other.text() if isinstance(other, QTableWidgetItem) else ""
        return self.text() < other_text


class _AlignedItemDelegate(QStyledItemDelegate):
    """Standard-Delegate jeder AutoRowTable (Spalten ohne eigenen Delegate).
    Wie QStyledItemDelegate, nur: in einer zentrierten Spalte
    (set_centered_columns) steht ein Icon ohne Text — Cover, Vorschaubild —
    mittig in der Zelle. Qt zeichnet das Icon sonst immer links ins Item-
    Padding, TextAlignmentRole wirkt nur auf Text (01.12.2026: Cover
    der Playlist-Tabelle bei 20 px links 15, rechts 36 px, Kopf mittig)."""

    def _centered_icon(self, option, index):
        view = self.parent()
        if index.column() not in getattr(view, "_centered_cols", ()):
            return None
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        if opt.icon.isNull() or opt.text:
            return None
        return opt

    def icon_rect(self, option, index) -> QRect | None:
        """Wo paint() das Icon einer zentrierten Spalte zeichnet (mittig in
        der Zelle, nie groesser als sie). None = Qt zeichnet selbst."""
        opt = self._centered_icon(option, index)
        if opt is None:
            return None
        cell = option.rect
        size = opt.decorationSize.boundedTo(cell.size())
        return QStyle.alignedRect(opt.direction, Qt.AlignmentFlag.AlignCenter, size, cell)

    def paint(self, painter, option, index):
        opt = self._centered_icon(option, index)
        if opt is None:
            super().paint(painter, option, index)
            return
        rect = self.icon_rect(option, index)
        icon = QIcon(opt.icon)   # Kopie: opt.icon ist ein Verweis auf das Feld
        # Hintergrund/Auswahl/Fokus wie Qt, nur ohne Icon.
        opt.icon = QIcon()
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDecoration
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if not opt.state & QStyle.StateFlag.State_Enabled:
            mode = QIcon.Mode.Disabled
        elif opt.state & QStyle.StateFlag.State_Selected:
            mode = QIcon.Mode.Selected
        else:
            mode = QIcon.Mode.Normal
        state = QIcon.State.On if opt.state & QStyle.StateFlag.State_Open else QIcon.State.Off
        icon.paint(painter, rect, Qt.AlignmentFlag.AlignCenter, mode, state)


class AutoRowTable(QTableWidget):
    """QTableWidget mit schriftgrößen-abhängiger, uniformer Zeilenhöhe.

    ``min_row_height`` ist eine Untergrenze — Tabellen mit Bild-/Cover-Zeilen
    geben hier ihre Bildhöhe an, damit die Zeile nie kleiner als das Bild wird.
    Die Textformel hebt die Zeile nur an, wenn die Schrift höher als das Bild
    wäre.
    """

    # Der Nutzer hat ueber das Kopf-Menue eine Spalte ein- oder ausgeblendet
    # (Seiten, die fuer eine Spalte Daten nachladen, haengen sich hier ein).
    columns_changed = Signal()

    # Klassen-Default, damit changeEvent, das während super().__init__()
    # feuern kann, sicher auf das Attribut zugreift, bevor __init__ es setzt.
    _min_row_height = 30

    # Shift+Entf-Callback (enable_shift_delete). Klassen-Default aus dem
    # gleichen Grund wie _min_row_height.
    _shift_delete_cb = None

    # Enter-Callback (enable_enter_open) — Klassen-Default wie oben.
    _enter_open_cb = None

    # Klick-Bearbeitung (enable_click_edit) — Klassen-Defaults wie oben.
    _click_edit_cols: frozenset = frozenset()
    _instant_edit_cols: frozenset = frozenset()
    _keep_selection_cols: frozenset = frozenset()
    _press_edit_index = None      # Zelle, deren Press eine Klick-Bearbeitung einleiten kann
    _press_pos = None             # Viewport-Position dieses Press (Drag-Schwelle)
    _press_left_cell = False      # Zeiger hat die gedrueckte Zeile verlassen -> Drag, kein Klick
    _pending_edit_index = None    # verzoegerte Bearbeitung (wartet die Doppelklick-Zeit ab)
    _release_keep_index = None    # nur waehrend mouseReleaseEvent: Klick laesst die Auswahl stehen
    # Doppelklick (mouseDoubleClickEvent): laeuft gerade Qts Behandlung, hat Qt
    # ihn dabei zum einfachen Press herabgestuft, und wann/wo war der letzte
    # (Zeitstempel des Ereignisses in ms, Zelle) — fuer den Dreifachklick.
    _in_double_click = False
    _double_click_demoted = False
    _last_double_click_ts = None
    _last_double_click_index = None
    # Letzter echter Press (nicht der herabgestufte aus dem Doppelklick):
    # Zeitstempel in ms und Zelle — trennt "erster Klick kam nie an" von
    # "zwei Klicks auf zwei verschiedene Zellen".
    _last_press_ts = None
    _last_press_index = None

    # Spaltenbreiten (enable_persistent_widths) — Klassen-Defaults wie oben.
    _widths_key: str | None = None
    _applying_widths = False
    # Wunschbreite je vom Nutzer gezogener Spalte (auch schmaler als der
    # Kopf; angezeigt wird nie weniger als der Kopf, _floor_cols). Das
    # Klassen-Dict wird nie befuellt; enable_persistent_widths legt je
    # Instanz ein eigenes an.
    _user_widths: dict = {}
    _floor_timer = None

    # Spalten ein-/ausblenden (Kopf-Menue) — Klassen-Defaults wie oben; die
    # Instanz bekommt ihre eigenen Mengen in enable_persistent_widths.
    _column_ids: tuple = ()
    _legacy_ids: tuple = ()
    _prog_hidden: frozenset = frozenset()   # vom Programm ausgeblendet (set_column_visible)
    _user_hidden: frozenset = frozenset()   # vom Nutzer ausgeblendet (Kopf-Menue)
    _main_col: int | None = None            # Hauptspalte (Datei/Track): nie ausblendbar
    # Spalten, deren natuerliche Breite nicht vom Zellinhalt abhaengt
    # (set_static_width_columns) — Klassen-Default wie oben.
    _static_width_cols: frozenset = frozenset()

    # Fixed-Spalten, deren Breite der Schrift folgt (fit_fixed_column) —
    # Klassen-Defaults wie oben. Das Klassen-Dict wird nie befuellt; jede
    # Instanz bekommt in __init__ ihr eigenes.
    _fixed_fit: dict = {}
    _fixed_fit_timer = None

    # Zentrierte Spalten (set_centered_columns) — Klassen-Default wie oben.
    _centered_cols: frozenset = frozenset()
    _header_align_connected = False

    def __init__(self, parent=None, min_row_height: int = 30):
        super().__init__(parent)
        # Icons zentrierter Spalten mittig (_AlignedItemDelegate); Spalten mit
        # eigenem Delegate (Badges, Pills, Waveform) sind nicht betroffen.
        self.setItemDelegate(_AlignedItemDelegate(self))
        self._min_row_height = int(min_row_height)
        self._fixed_fit = {}   # Spalte -> (Mindestbreite px, am Zellinhalt ausrichten)
        # Klick-Sortierung (enable_click_sort): aktuelle Spalte/Richtung.
        # _sort_col is None == natürliche Reihenfolge (wie befüllt).
        self._sort_col: int | None = None
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._no_sort_cols: set[int] = set()
        # Standardsortierung (enable_click_sort): dorthin fuehrt der dritte
        # Klick auf denselben Spaltenkopf zurueck (Stand 01.12.2026).
        self._default_sort_col: int | None = None
        self._default_sort_order = Qt.SortOrder.AscendingOrder
        # Fuell-Reihenfolge, solange eine Tabelle OHNE Standard-Spalte vom
        # Nutzer sortiert ist: eine QPersistentModelIndex je Zeile (Spalte 0)
        # in der Reihenfolge, in der die Seite die Zeilen gefuellt hat. Qt
        # fuehrt diese Indizes bei sortItems/insertRow/removeRow mit ihrer
        # Zeile mit und macht sie bei entfernten Zeilen ungueltig; sie haengen
        # nicht am Item (Seiten ersetzen Items, auch in Spalte 0).
        # None == die Tabelle steht in Fuell-Reihenfolge.
        self._fill_order: list | None = None
        # Zuordnung Schlüssel -> Zeile (row_for_key) bei jeder Änderung an
        # Zeilen, Spalten, Reihenfolge (sortItems = layoutChanged) und an
        # Spalte 0 verwerfen — vorher und nachher, damit auch ein Aufruf
        # mitten in einer Änderung neu aufbaut.
        model = self.model()
        for signal in (model.rowsAboutToBeInserted, model.rowsInserted,
                       model.rowsAboutToBeRemoved, model.rowsRemoved,
                       model.rowsAboutToBeMoved, model.rowsMoved,
                       model.columnsAboutToBeInserted, model.columnsInserted,
                       model.columnsAboutToBeRemoved, model.columnsRemoved,
                       model.columnsAboutToBeMoved, model.columnsMoved,
                       model.layoutAboutToBeChanged, model.layoutChanged,
                       model.modelAboutToBeReset, model.modelReset):
            signal.connect(self._drop_key_rows)
        model.dataChanged.connect(self._on_key_data_changed)
        self._sync_row_height()
        # Keine ziehbare Spalte schmaler als ihr Kopf (Stand 05.12.2026) — fuer
        # jede Tabelle, auch ohne gemerkte Breiten (PlaylistTable im Finder).
        header = self.horizontalHeader()
        header.sectionResized.connect(self._on_section_resized)
        self._floor_timer = QTimer(self)
        self._floor_timer.setSingleShot(True)
        self._floor_timer.setInterval(0)
        self._floor_timer.timeout.connect(self._floor_cols_guarded)
        header.sortIndicatorChanged.connect(self._queue_floor)

    # ------------------------------------------------------------------
    # Spaltenbreiten: per Maus verstellbar + ueber den Programmschluss
    # hinaus gemerkt (Stand 01.11.2026).
    #
    # Die Pages konfigurieren ihre Spalten als Stretch (eine Hauptspalte,
    # z.B. "Datei") + ResizeToContents (alle anderen). In diesen Modi laesst
    # Qt keinen Maus-Resize zu. enable_persistent_widths() stellt die
    # ResizeToContents-Spalten auf Interactive um; die Stretch-Spalte bleibt
    # (sie nimmt den Rest und passt sich an, wenn der Nutzer die anderen
    # zieht), Fixed-Spalten (Cover) bleiben fest. Damit die Interactive-
    # Spalten ohne gemerkte Breite weiterhin "am Inhalt" sitzen, werden sie
    # nach jedem Befuellen einmal an den Inhalt angepasst (Auto-Spalten) —
    # bis der Nutzer sie anfasst; ab dann gilt seine Breite, auch nach dem
    # Neustart (Config "table_column_widths", pro Tabellen-Key). Rechtsklick
    # auf den Header: jede Spalte zum Ein-/Ausblenden (Stand 30.11.2026,
    # Config "table_hidden_columns") und "Spaltenbreiten zurücksetzen".
    # ------------------------------------------------------------------

    def enable_persistent_widths(self, key: str, column_ids=None, *, legacy_ids=None) -> None:
        """NACH der Spalten-Konfiguration (setSectionResizeMode/Breiten) der
        Page aufrufen. key identifiziert die Tabelle in der Config.

        column_ids: stabile, sprachunabhaengige ID je Spalte ("file",
        "genre", ...). Unter ihr stehen gemerkte Breite und "ausgeblendet" in
        der Config — beides bleibt an seiner Spalte, wenn eine Version eine
        Spalte einfuegt, und ueberlebt den Sprachwechsel. Ohne IDs (oder wenn
        sie nicht zu den Spalten passen) ist die Spaltennummer die ID.
        legacy_ids: die Spaltenfolge aus der Zeit, als Breiten noch unter der
        Spaltennummer standen — nur noetig, wenn seither eine Spalte
        MITTENDRIN dazukam (Standard: die heutige Folge)."""
        header = self.horizontalHeader()
        self._widths_key = key
        self._column_ids = self._valid_column_ids(column_ids)
        self._legacy_ids = tuple(legacy_ids) if legacy_ids else self._column_ids
        self._auto_cols: set[int] = set()
        self._user_cols: set[int] = set()
        self._user_widths = {}
        self._default_widths: dict[int, int] = {}
        # Fuell-Spalte: die (erste) Stretch-Spalte der Page ("Datei"). Sie
        # wird Interactive — der Nutzer kann sie ziehen (01.11.2026: die
        # Breite der Datei-Spalte war nicht einstellbar) — und nimmt,
        # solange er sie nicht angefasst hat, weiter den Restplatz
        # (_fit_fill_col). Damit die Tabelle trotzdem bis zum rechten Rand
        # gefuellt ist, streckt sich die LETZTE Spalte (stretchLastSection);
        # ist die letzte Spalte Fixed (PlaylistTable "Länge"), bleibt alles
        # wie bisher.
        self._fill_col: int | None = None
        last = self.columnCount() - 1
        last_fixed = last >= 0 and header.sectionResizeMode(last) == QHeaderView.ResizeMode.Fixed
        for col in range(self.columnCount()):
            mode = header.sectionResizeMode(col)
            if mode == QHeaderView.ResizeMode.ResizeToContents:
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
                self._auto_cols.add(col)
            elif mode == QHeaderView.ResizeMode.Interactive:
                self._default_widths[col] = self.columnWidth(col)
            elif mode == QHeaderView.ResizeMode.Stretch and not last_fixed:
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
                if self._fill_col is None:
                    self._fill_col = col
                else:
                    self._auto_cols.add(col)  # zweite Stretch-Spalte: am Inhalt
        if not last_fixed:
            header.setStretchLastSection(True)
        # Hauptspalte: die Fuell-Spalte ("Datei"/"Track") bzw. die verbliebene
        # Stretch-Spalte (PlaylistTable "Titel") — sie bleibt immer sichtbar.
        self._main_col = self._fill_col
        if self._main_col is None:
            self._main_col = next(
                (c for c in range(self.columnCount())
                 if header.sectionResizeMode(c) == QHeaderView.ResizeMode.Stretch), None)
        # Vom Nutzer ausgeblendete Spalten VOR den Breiten: gestreckt wird die
        # letzte SICHTBARE Spalte (_stretch_col), und die bekommt keine
        # gemerkte Breite.
        self._prog_hidden = set()
        self._user_hidden = set(self._saved_user_hidden())
        self._applying_widths = True
        try:
            for col in self._user_hidden:
                self.setColumnHidden(col, True)
        finally:
            self._applying_widths = False
        self._apply_saved_widths()

        # sectionResized haengt seit dem 05.12.2026 schon in __init__ an
        # _on_section_resized (Untergrenze auch ohne gemerkte Breiten).
        header.viewport().installEventFilter(self)  # Drag-Ende (s. eventFilter)
        # Sortierpfeil braucht Platz in der Kopfzeile — Auto-Spalten nachziehen.
        header.sortIndicatorChanged.connect(lambda *_: self._autosize_timer.start())
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._on_header_context_menu)

        # Auto-Spalten nach Befuellen/Aenderungen an den Inhalt anpassen —
        # entprellt, weil das Befuellen pro Zelle dataChanged feuert.
        self._autosize_timer = QTimer(self)
        self._autosize_timer.setSingleShot(True)
        self._autosize_timer.setInterval(0)
        self._autosize_timer.timeout.connect(self._autosize_auto_cols)
        model = self.model()
        model.rowsInserted.connect(lambda *_: self._autosize_timer.start())
        model.rowsRemoved.connect(lambda *_: self._autosize_timer.start())
        model.dataChanged.connect(self._on_model_data_changed)
        model.headerDataChanged.connect(lambda *_: self._autosize_timer.start())
        # Sofort einmal an die Kopfzeile anpassen — Interactive-Spalten
        # staenden sonst bis zum ersten Befuellen auf Qts 100-px-Default und
        # schnitten "Anpassung (dB)" ab (Review 01.11.2026).
        self._autosize_auto_cols()

        # Speichern entprellt (Drag feuert sectionResized pro Pixel).
        self._save_widths_timer = QTimer(self)
        self._save_widths_timer.setSingleShot(True)
        self._save_widths_timer.setInterval(400)
        self._save_widths_timer.timeout.connect(self.flush_widths)

    def set_static_width_columns(self, cols) -> None:
        """Spalten, deren natuerliche Breite nicht vom Zellinhalt abhaengt
        (Delegate mit fester sizeHint, z.B. die Waveform-Spalte des Moduls
        Auto-Cue): Aenderungen ihrer Zellen stossen kein Neuanpassen der
        Auto-Spalten an. Die Waveforms werden Zeile fuer Zeile nachgereicht —
        ohne das lief je Ergebnis ein voller Durchlauf ueber alle Spalten und
        Zeilen (Audit 30.11.2026: 400 Zeilen = 400 Durchlaeufe)."""
        self._static_width_cols = frozenset(cols or ())

    def _on_model_data_changed(self, top_left, bottom_right, *_roles) -> None:
        static = self._static_width_cols
        if static and all(col in static
                          for col in range(top_left.column(), bottom_right.column() + 1)):
            return
        self._autosize_timer.start()

    @staticmethod
    def _saved_widths_all() -> dict:
        data = Config().get(COLUMN_WIDTHS_KEY, {})
        return dict(data) if isinstance(data, dict) else {}

    # -- Spalten-IDs ----------------------------------------------------

    def _valid_column_ids(self, ids) -> tuple:
        """Die IDs der Seite, wenn sie zu den Spalten passen (eine je Spalte,
        eindeutig, nicht leer) — sonst die Spaltennummern."""
        count = self.columnCount()
        numbers = tuple(str(c) for c in range(count))
        if not ids:
            return numbers
        ids = tuple(ids)
        if (len(ids) != count or len(set(ids)) != count
                or not all(isinstance(i, str) and i.strip() for i in ids)):
            return numbers
        return ids

    def _col_id(self, col: int) -> str:
        return self._column_ids[col] if 0 <= col < len(self._column_ids) else str(col)

    def _col_for_saved_key(self, key) -> int | None:
        """Spalte zu einem Config-Schluessel: die ID — oder, Altbestand, die
        Spaltennummer in der frueheren Spaltenfolge (legacy_ids)."""
        key = str(key)
        if key in self._column_ids:
            return self._column_ids.index(key)
        if key.isdigit():
            number = int(key)
            if 0 <= number < len(self._legacy_ids) and self._legacy_ids[number] in self._column_ids:
                return self._column_ids.index(self._legacy_ids[number])
        return None

    def _saved_widths(self) -> dict:
        """Gemerkte Breiten dieser Tabelle als {Spalte: px}."""
        saved = self._saved_widths_all().get(self._widths_key)
        out: dict[int, int] = {}
        if not isinstance(saved, dict):
            return out
        # Altbestand (Spaltennummer) zuerst: ein Eintrag unter der ID gewinnt.
        for key in sorted(saved, key=lambda k: str(k) in self._column_ids):
            try:
                width = int(saved[key])
            except (TypeError, ValueError):
                continue
            col = self._col_for_saved_key(key)
            if col is not None and width > 0:
                out[col] = width
        return out

    def _stretch_col(self) -> int | None:
        """Die Spalte, die Qt bis zum rechten Rand streckt: die letzte
        SICHTBARE (stretchLastSection) — nicht die letzte ueberhaupt. Ihre
        Breite setzt Qt, nie der Nutzer. Vor dem 30.11.2026 stand an drei
        Stellen "columnCount() - 1": war die letzte Spalte ausgeblendet, galt
        die gestreckte Breite ihrer Nachbarin als gezogen und landete in der
        Config, und die Fuell-Spalte bekam keinen Restplatz mehr."""
        header = self.horizontalHeader()
        if not header.stretchLastSection():
            return None
        for visual in range(header.count() - 1, -1, -1):
            col = header.logicalIndex(visual)
            if not header.isSectionHidden(col):
                return col
        return None

    def _apply_saved_widths(self) -> None:
        header = self.horizontalHeader()
        stretch = self._stretch_col()
        last = self.columnCount() - 1
        self._applying_widths = True
        try:
            for col, width in self._saved_widths().items():
                if header.sectionResizeMode(col) != QHeaderView.ResizeMode.Interactive:
                    continue
                if col == last and header.stretchLastSection():
                    # Die letzte Spalte ist gestreckt, sobald sie sichtbar
                    # ist: sie hat nie eine Nutzer-Breite (Altlast/Handedit)
                    # — auch nicht, solange sie ausgeblendet ist und deshalb
                    # eine andere die gestreckte ist (Gegenpruefung
                    # 01.12.2026: sonst kam die Alt-Breite beim Einblenden
                    # zurueck und blieb in der Config).
                    continue
                if col == stretch:
                    # Gestreckt nur, weil die Spalten dahinter ausgeblendet
                    # sind: die gemerkte Breite jetzt nicht setzen, aber als
                    # Nutzer-Breite merken — flush_widths laesst sie stehen,
                    # und sie gilt wieder, sobald die Spalte nicht mehr die
                    # gestreckte ist (_apply_hidden).
                    # Qt laesst eine gestreckte Spalte nie schmaler werden
                    # als ihre zuletzt gesetzte Breite: stand sie breit
                    # gezogen (oder nach dem Start auf Qts Vorgabe von
                    # 100 px), war die Tabelle breiter als das Fenster. Also
                    # auf die Breite ihres Kopfs — das ist nur die
                    # Untergrenze, Qt streckt sie auf den Restplatz
                    # (Audit + Gegenpruefung 30.11.2026).
                    self.setColumnWidth(col, self.header_width_hint(col))
                    self._user_cols.add(col)
                    self._user_widths[col] = width
                    continue
                # Die gemerkte Breite ist der Wunsch des Nutzers; angezeigt
                # wird nie weniger als der Kopf (eine frueher zu schmal
                # gezogene Breite schnitt "CUES VON" an, Stand 05.12.2026) -
                # das Anheben macht _floor_cols, das jeder Aufrufer ueber
                # _autosize_auto_cols direkt danach laufen laesst.
                self.setColumnWidth(col, width)
                self._user_cols.add(col)
                self._user_widths[col] = width
        finally:
            self._applying_widths = False

    def _autosize_auto_cols(self) -> None:
        if self._widths_key is None:
            return
        self._applying_widths = True
        try:
            for col in sorted(self._auto_cols - self._user_cols):
                self.resizeColumnToContents(col)
                # Qt nimmt das Breitere von Inhalt und sectionSizeHint — der
                # Sortierpfeil fehlt darin ab ~16 px Schrift (header_width_hint).
                need = self.header_width_hint(col)
                if self.columnWidth(col) < need:
                    self.setColumnWidth(col, need)
            self._floor_cols()
            self._fit_fill_col()
        finally:
            self._applying_widths = False

    def _floor_cols(self) -> None:
        """Ziehbare Spalten nie schmaler als ihr Kopf. Mit gemerkten Breiten:
        jede vom Nutzer gezogene Spalte steht auf seiner Wunschbreite, hoechstens
        angehoben auf den Kopf — braucht der Kopf wieder weniger (kleinere
        Schrift, der Sortierpfeil ist weitergezogen), geht sie auf den Wunsch
        zurueck. Ohne gemerkte Breiten: nur anheben. Der Aufrufer klammert
        mit _applying_widths (Programm-Breiten sind keine Nutzer-Breiten)."""
        header = self.horizontalHeader()
        stretch = self._stretch_col()
        keyed = self._widths_key is not None
        for col in (sorted(self._user_cols) if keyed else range(self.columnCount())):
            if (not 0 <= col < self.columnCount() or self.isColumnHidden(col) or col == stretch
                    or header.sectionResizeMode(col) != QHeaderView.ResizeMode.Interactive):
                continue
            width = self.columnWidth(col)
            want = max(self._user_widths.get(col, width) if keyed else width, self.header_width_hint(col))
            if width != want:
                self.setColumnWidth(col, want)

    def _floor_cols_guarded(self) -> None:
        was_applying = self._applying_widths
        self._applying_widths = True
        try:
            self._floor_cols()
        finally:
            self._applying_widths = was_applying

    def _queue_floor(self, *_args) -> None:
        """Kopf braucht evtl. mehr Platz (Sortierpfeil, Schrift): Tabellen mit
        gemerkten Breiten ziehen ueber _autosize_auto_cols nach, die uebrigen
        hier."""
        if self._widths_key is None and self._floor_timer is not None:
            self._floor_timer.start()

    # Mindestbreite der Fuell-Spalte, wenn der Restplatz kleiner ist.
    FILL_COL_MIN = 160

    def _fit_fill_col(self) -> None:
        """Fuell-Spalte auf den Restplatz (wie frueher Stretch), solange der
        Nutzer sie nicht selbst gesetzt hat."""
        col = self._fill_col
        if col is None or col in self._user_cols:
            return
        header = self.horizontalHeader()
        stretch = self._stretch_col()
        others = 0
        for c in range(self.columnCount()):
            if c == col or self.isColumnHidden(c):
                continue
            if c == stretch:
                # Die gestreckte (letzte sichtbare) Spalte traegt gerade den
                # Restplatz — mit ihrer NATUERLICHEN Breite rechnen, sonst
                # bliebe der Fuell-Spalte nie etwas uebrig.
                others += max(self.header_width_hint(c), self.sizeHintForColumn(c))
            else:
                others += self.columnWidth(c)
        avail = self.viewport().width() - others - 2
        self.setColumnWidth(col, max(self.FILL_COL_MIN, self.header_width_hint(col), avail))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._widths_key is not None and self._fill_col is not None:
            self._applying_widths = True
            try:
                self._fit_fill_col()
            finally:
                self._applying_widths = False

    def _on_section_resized(self, col: int, _old: int, new: int) -> None:
        if self._applying_widths:
            return
        header = self.horizontalHeader()
        if header.sectionResizeMode(col) != QHeaderView.ResizeMode.Interactive or new <= 0:
            return  # Stretch-Spalte folgt dem Fenster, Fixed ist nie Nutzer-Wahl
        if col == self._stretch_col():
            return  # gestreckte (letzte sichtbare) Spalte: Qt setzt sie, nicht der Nutzer
        # Keine Spalte schmaler als ihr Kopf (05.12.2026: eine zu schmal
        # gezogene Spalte schnitt ihren Kopf ab, das soll gar nicht moeglich
        # sein): der Zug endet an der Breite, die der Kopftext
        # braucht (header_width_hint, mit Sortierpfeil). Qt kennt nur EINE
        # Mindestbreite fuer alle Spalten (minimumSectionSize) — deshalb hier,
        # je Spalte, noch im selben Signal (vor dem Neuzeichnen).
        need = self.header_width_hint(col)
        if new < need:
            self._applying_widths = True
            try:
                self.setColumnWidth(col, need)
            finally:
                self._applying_widths = False
        if self._widths_key is None:
            return
        self._user_cols.add(col)
        # Gemerkt wird der Wunsch (auch schmaler als der Kopf): braucht der
        # Kopf spaeter weniger, folgt die Spalte (_floor_cols).
        self._user_widths[col] = int(new)
        self._save_widths_timer.start()
        if col != self._fill_col and self._fill_col is not None:
            # Eine ANDERE Spalte gezogen: den Platz nimmt/gibt die Fuell-
            # Spalte ("Datei"), nicht die gestreckte letzte Spalte (Audit
            # 01.11.2026). Aber erst NACH dem Loslassen — waehrend des Drags
            # saehe es aus, als bewege sich der Trenner links daneben.
            if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
                self._refit_pending = True
            else:
                QTimer.singleShot(0, self._refit_fill_col)

    _refit_pending = False

    def _refit_fill_col(self) -> None:
        self._refit_pending = False
        if self._widths_key is None:
            return
        self._applying_widths = True
        try:
            self._fit_fill_col()
        finally:
            self._applying_widths = False

    def eventFilter(self, obj, event):
        # Header-Maus losgelassen: ausstehenden Refit der Fuell-Spalte nachholen.
        if (event.type() == QEvent.Type.MouseButtonRelease and self._refit_pending
                and obj is self.horizontalHeader().viewport()):
            QTimer.singleShot(0, self._refit_fill_col)
        return super().eventFilter(obj, event)

    def flush_widths(self) -> None:
        """Nutzer-Breiten SOFORT in die Config schreiben (sonst entprellt)."""
        if self._widths_key is None:
            return
        timer = getattr(self, "_save_widths_timer", None)
        if timer is not None:
            timer.stop()
        data = self._saved_widths_all()
        saved = self._saved_widths()
        stretch = self._stretch_col()
        widths = {}
        for col in sorted(self._user_cols):
            if not 0 <= col < self.columnCount():
                continue
            if self.isColumnHidden(col) or col == stretch:
                # Ausgeblendet ist die Breite 0, und die gestreckte Spalte
                # (gestreckt, weil die Spalten dahinter ausgeblendet sind)
                # hat gerade Qts Breite — die gemerkte Nutzer-Breite stehen
                # lassen statt sie zu loeschen oder zu ueberschreiben.
                if saved.get(col):
                    widths[self._col_id(col)] = saved[col]
                continue
            # Der Wunsch des Nutzers, nicht die evtl. auf den Kopf angehobene
            # Breite (sonst bliebe die Spalte nach dem Sortieren breit).
            widths[self._col_id(col)] = int(self._user_widths.get(col, self.columnWidth(col)))
        if widths:
            data[self._widths_key] = widths
        else:
            data.pop(self._widths_key, None)
        cfg = Config()
        cfg.set(COLUMN_WIDTHS_KEY, data)
        try:
            cfg.save()
        except Exception:
            pass  # nicht speicherbar (Netz/Rechte): Breiten gelten bis zum Schliessen

    def set_column_visible(self, col: int, visible: bool) -> None:
        """Spalte VOM PROGRAMM ein- oder ausblenden (z.B. "Rechner" im Verlauf,
        solange nur ein Rechner exportiert hat). Statt setColumnHidden rufen,
        sobald die Tabelle ihre Breiten merkt (enable_persistent_widths): Qt
        meldet das Einblenden als sectionResized — ohne diese Klammer galt
        die zufaellige Breite danach als vom Nutzer gezogen, die Spalte folgte
        nicht mehr ihrem Inhalt, und die Breite landete in der Config
        (Verlauf der Export-Seite, 28.11.2026). Danach sitzen die
        Auto-Spalten wieder am Inhalt.

        Unabhaengig vom Kopf-Menue des Nutzers (set_column_user_visible):
        sichtbar ist eine Spalte nur, wenn Programm UND Nutzer sie zeigen."""
        if self._widths_key is None:
            if self.isColumnHidden(col) != (not visible):
                self.setColumnHidden(col, not visible)
            return
        if visible:
            self._prog_hidden.discard(col)
        else:
            self._prog_hidden.add(col)
        self._apply_hidden(col)

    def set_column_user_visible(self, col: int, visible: bool) -> None:
        """Spalte auf Wunsch des NUTZERS ein- oder ausblenden (Kopf-Menue) und
        die Wahl dauerhaft speichern (Config "table_hidden_columns", unter der
        Spalten-ID). Die Hauptspalte laesst sich nicht ausblenden."""
        if self._widths_key is None or not 0 <= col < self.columnCount():
            return
        if visible == (col not in self._user_hidden):
            return
        if not visible and not self.can_hide_column(col):
            return
        if visible:
            self._user_hidden.discard(col)
        else:
            self._user_hidden.add(col)
        self._save_user_hidden()
        self._apply_hidden(col)
        self.columns_changed.emit()

    def can_hide_column(self, col: int) -> bool:
        """Darf der Nutzer diese Spalte ausblenden? Nie die Hauptspalte, und
        eine Spalte muss sichtbar bleiben."""
        if col == self._main_col:
            return False
        return any(c != col and not self.isColumnHidden(c) for c in range(self.columnCount()))

    def _apply_hidden(self, col: int) -> None:
        """Sichtbarkeit der Spalte setzen: ausgeblendet, wenn Programm ODER
        Nutzer es wollen."""
        hidden = col in self._prog_hidden or col in self._user_hidden
        if self.isColumnHidden(col) == hidden:
            return
        # Eben gezogene Breiten sichern, bevor sich aendert, welche Spalte
        # gestreckt ist (ausgeblendet hat eine Spalte keine Breite mehr).
        timer = getattr(self, "_save_widths_timer", None)
        if timer is not None and timer.isActive():
            self.flush_widths()
        self._applying_widths = True
        try:
            self.setColumnHidden(col, hidden)
        finally:
            self._applying_widths = False
        # Gemerkte Breiten neu anlegen: die Spalte, die jetzt nicht mehr die
        # gestreckte ist, bekommt ihre Nutzer-Breite zurueck; die, die es
        # jetzt ist, wird dort auf ihre Untergrenze gesetzt.
        self._apply_saved_widths()
        self._autosize_auto_cols()

    def _saved_user_hidden(self) -> list:
        """Vom Nutzer ausgeblendete Spalten aus der Config (Spaltennummern);
        Unbekanntes, Kaputtes und die Hauptspalte fallen weg."""
        data = Config().get(HIDDEN_COLUMNS_KEY, {})
        saved = data.get(self._widths_key) if isinstance(data, dict) else None
        cols: list[int] = []
        for col_id in saved if isinstance(saved, (list, tuple)) else ():
            if isinstance(col_id, str) and col_id in self._column_ids:
                col = self._column_ids.index(col_id)
                if col != self._main_col and col not in cols:
                    cols.append(col)
        return cols

    def _save_user_hidden(self) -> None:
        cfg = Config()
        data = cfg.get(HIDDEN_COLUMNS_KEY, {})
        data = dict(data) if isinstance(data, dict) else {}
        ids = [self._col_id(col) for col in sorted(self._user_hidden)]
        if ids:
            data[self._widths_key] = ids
        else:
            data.pop(self._widths_key, None)
        cfg.set(HIDDEN_COLUMNS_KEY, data)
        try:
            cfg.save()
        except Exception:
            pass  # nicht speicherbar (Netz/Rechte): gilt bis zum Schliessen

    def reset_column_widths(self) -> None:
        """Gemerkte Breiten verwerfen: Auto-Spalten wieder am Inhalt, uebrige
        Interactive-Spalten auf ihre Startbreite."""
        if self._widths_key is None:
            return
        self._user_cols.clear()
        self._user_widths.clear()
        self._applying_widths = True
        try:
            for col, width in self._default_widths.items():
                if 0 <= col < self.columnCount():
                    self.setColumnWidth(col, width)
        finally:
            self._applying_widths = False
        self._autosize_auto_cols()
        self.flush_widths()

    def build_header_menu(self, parent) -> QMenu:
        """Das Kopf-Menue (Rechtsklick auf den Tabellenkopf): jede Spalte zum
        Ankreuzen, darunter "Spaltenbreiten zurücksetzen". Der Eintrag traegt
        den Kopftext der Spalte; Spalten ohne Kopftext und Spalten, die das
        Programm gerade ausblendet, stehen nicht drin. Die Hauptspalte ist
        angekreuzt und gesperrt."""
        menu = QMenu(parent)
        for col in range(self.columnCount()):
            if col in self._prog_hidden:
                continue
            item = self.horizontalHeaderItem(col)
            label = item.text().strip() if item is not None else ""
            if not label:
                continue
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(col not in self._user_hidden)
            action.setEnabled(col in self._user_hidden or self.can_hide_column(col))
            # Lambda mit benanntem Parameter: PySide reicht "checked" nur an
            # Aufrufbare weiter, deren Signatur es lesen kann (functools.partial
            # bekam das Argument nicht).
            action.triggered.connect(lambda checked=False, c=col: self.set_column_user_visible(c, bool(checked)))
        menu.addSeparator()
        action = menu.addAction(t("Spaltenbreiten zurücksetzen"))
        action.triggered.connect(self.reset_column_widths)
        return menu

    def _on_header_context_menu(self, pos) -> None:
        header = self.horizontalHeader()
        menu = self.build_header_menu(header)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        menu.exec(header.mapToGlobal(pos))
        menu.deleteLater()

    def hideEvent(self, event) -> None:
        # Seitenwechsel/Schliessen: ausstehende Breiten nicht verlieren.
        timer = getattr(self, "_save_widths_timer", None)
        if timer is not None and timer.isActive():
            self.flush_widths()
        super().hideEvent(event)

    # ------------------------------------------------------------------
    # Ausrichtung (01.12.2026: Status-Spalten wie "Zustand" und "Cues von"
    # zeigen ihren Inhalt zentriert, nicht rechts- oder linksbuendig).
    #
    # Spalten mit kurzem, festem Inhalt (Badges, Status, Zahlen, Laenge,
    # Datum/Uhrzeit, Cover) nennt die Seite in set_centered_columns(): ihre
    # Zellen und ihr Kopf stehen zentriert. Alle anderen (Freitext: Datei,
    # Titel, Artist, Hinweis ...) stehen linksbuendig, auch ihr Kopf — Qts
    # Vorgabe fuer den Kopf ist zentriert. Die Ausrichtung haengt am Item
    # (Qt.TextAlignmentRole): der Kopf bekommt sie ueber sein Header-Item,
    # damit das Stylesheet (Padding, Schrift) unveraendert greift; Zellen
    # bekommen sie in setItem, so dass keine Seite sie je Item setzen muss.
    # Badges zentriert BadgeDelegate selbst.
    # ------------------------------------------------------------------

    def set_centered_columns(self, cols) -> None:
        """Spalten `cols` zentriert (Zellen + Kopf), alle uebrigen
        linksbuendig. NACH setColumnCount/setHorizontalHeaderLabels aufrufen;
        Items, die die Seite danach setzt, richtet setItem aus."""
        self._centered_cols = frozenset(int(c) for c in (cols or ()))
        for col in self._centered_cols:
            if not 0 <= col < self.columnCount():
                continue
            for row in range(self.rowCount()):
                item = self.item(row, col)
                if item is not None:
                    item.setTextAlignment(ALIGN_CENTER)
        if not self._header_align_connected:
            self._header_align_connected = True
            # Neue Kopf-Items (setHorizontalHeaderItem) bekommen die
            # Ausrichtung ebenfalls; setTextAlignment loest selbst
            # headerDataChanged aus — _sync_header_alignment setzt nur, was
            # abweicht, und laeuft so nicht im Kreis.
            self.model().headerDataChanged.connect(self._sync_header_alignment)
        self._sync_header_alignment()

    def _sync_header_alignment(self, *_args) -> None:
        for col in range(self.columnCount()):
            item = self.horizontalHeaderItem(col)
            if item is None:
                continue
            want = ALIGN_CENTER if col in self._centered_cols else ALIGN_LEFT
            if int(item.textAlignment()) != int(want):
                item.setTextAlignment(want)

    def setItem(self, row: int, column: int, item) -> None:
        if item is not None and column in self._centered_cols:
            item.setTextAlignment(ALIGN_CENTER)
        super().setItem(row, column, item)

    # ------------------------------------------------------------------
    # Kopfbreite (01.12.2026: der Spaltenname "Cues von" war leicht
    # abgeschnitten).
    #
    # Gemessen (offscreen, Beatport-Design): Qts sectionSizeHint rechnet die
    # Kopfschrift des Stylesheets mit Grossbuchstaben und Buchstabenabstand
    # richtig ein (Text + 2x12 px Padding + 2x2 px Rand), den Sortierpfeil
    # aber nur, solange die Breite aus Qts eigener Rechnung kommt — ab ~16 px
    # Schrift gewinnt die Stylesheet-Rechnung, und der Pfeil (10 px breit,
    # 15 px vom rechten Rand, im Padding) liegt im Text: "CUES VON" bei
    # 20 px 106 px Text in 135 px Spalte, Pfeil ab x=120, Text bis x=120,5.
    # Auch bei 12 px reichte es fuer "AUTO-CUE-STATUS" (en) nicht.
    # header_width_hint() rechnet den Pfeil dazu, solange er in der Spalte
    # steht; Auto-, Fixed-, Fuell- und gestreckte Spalten nehmen sie als
    # Untergrenze — und seit dem 05.12.2026 auch die vom Nutzer gezogenen
    # (_on_section_resized, _floor_cols): keine Spalte laesst sich schmaler
    # ziehen als ihr Kopf.
    # ------------------------------------------------------------------

    def header_width_hint(self, col: int) -> int:
        """Breite, die der Kopf der Spalte braucht: Qts sectionSizeHint (Text
        in der Kopfschrift des Designs plus Rand) und — steht der
        Sortierpfeil in der Spalte — Platz fuer den Pfeil neben dem Text, je
        nach Ausrichtung des Kopfs (zentrierter Text braucht ihn auf beiden
        Seiten)."""
        header = self.horizontalHeader()
        hint = header.sectionSizeHint(col)
        if not (header.isSortIndicatorShown() and header.sortIndicatorSection() == col):
            return hint
        item = self.horizontalHeaderItem(col)
        text = item.text() if item is not None else ""
        if not text.strip():
            return hint
        style = header.style()
        height = header.height() if header.height() > 0 else header.sizeHint().height()
        probe = QRect(0, 0, max(400, 2 * hint), max(1, height))

        def option(label: str, rect: QRect | None = None) -> QStyleOptionHeader:
            opt = QStyleOptionHeader()
            opt.initFrom(header)
            opt.orientation = Qt.Orientation.Horizontal
            opt.state |= QStyle.StateFlag.State_Horizontal
            opt.section = col
            opt.text = label
            opt.fontMetrics = header.fontMetrics()
            if rect is not None:
                opt.rect = rect
                opt.sortIndicator = QStyleOptionHeader.SortIndicator.SortDown
            return opt

        # Textbreite in der Kopfschrift, wie Qt (bzw. das Stylesheet) sie
        # misst: der Unterschied zwischen "Text" und "TextText" — Rand und
        # Padding stecken in beiden gleich.
        size = QStyle.ContentsType.CT_HeaderSection
        one = style.sizeFromContents(size, option(text), QSize(), header).width()
        two = style.sizeFromContents(size, option(text + text), QSize(), header).width()
        text_w = max(0, two - one)
        arrow = style.subElementRect(QStyle.SubElement.SE_HeaderArrow, option(text, probe), header)
        label = style.subElementRect(QStyle.SubElement.SE_HeaderLabel, option(text, probe), header)
        if arrow.isNull() or label.isNull():
            return hint
        # Vom rechten Rand bis zum Textende frei: Pfeil plus Luft.
        arrow_room = probe.width() - arrow.left() + _ARROW_GAP
        pad_left = label.left() - probe.left()
        pad_right = probe.right() - label.right()
        value = item.textAlignment() if item is not None else 0
        h_align = int(value) & int(Qt.AlignmentFlag.AlignHorizontal_Mask)
        if not h_align:
            h_align = int(header.defaultAlignment()) & int(Qt.AlignmentFlag.AlignHorizontal_Mask)
        if h_align & int(Qt.AlignmentFlag.AlignHCenter):
            need = pad_left - pad_right + text_w + 2 * arrow_room
        else:
            need = pad_left + text_w + arrow_room
        return max(hint, need)

    # ------------------------------------------------------------------
    # Fixed-Spalten, die der Schrift folgen (Stand 14.11.2026: im Skip-/
    # Fund-Listen-Dialog standen die Kopfzeilen als "OVE" und "ÄNG" da, die
    # Laenge als "5:…").
    #
    # "Fixed" heisst fuer die Pages "nicht per Maus verstellbar" (Cover-
    # Bild, Laenge) — gesetzt wurde aber eine feste PIXELbreite (60/64 px).
    # Die Kopfzeile folgt dem Theme (fett, Grossbuchstaben, Padding) und
    # der Tabellen-Schriftgroesse aus den Einstellungen; sie brauchte schon
    # bei der Default-Schrift mehr als die Spalte hatte. Gleiches Muster
    # wie bei der Zeilenhoehe (_sync_row_height): das Pixelmass friert ein,
    # die QSS-Schrift waechst weiter.
    #
    # fit_fixed_column() macht aus der festen Breite eine UNTERGRENZE: die
    # Spalte ist nie schmaler als min_width (das Bild), als ihr
    # Kopfzeilen-Text und — content=True — als ihr breitester Zelltext.
    # Der Modus bleibt Fixed (kein Maus-Resize, nie in der Config
    # gespeichert).
    # ------------------------------------------------------------------

    def fit_fixed_column(self, col: int, min_width: int, content: bool = False) -> None:
        """Fixed-Spalte `col` an Kopfzeile/Schrift koppeln (s.o.). NACH
        setColumnCount/setHorizontalHeaderLabels der Page aufrufen."""
        if self._fixed_fit_timer is None:
            # Entprellt: Befuellen feuert pro Zelle, und ein Schriftwechsel
            # erreicht die Tabelle, BEVOR ihre Kopfzeile neu gestylt ist —
            # gemessen wird deshalb erst im naechsten Durchlauf der
            # Ereignisschleife.
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(0)
            timer.timeout.connect(self._sync_fixed_cols)
            self._fixed_fit_timer = timer
            # Sortierpfeil braucht Platz in der Kopfzeile. Qt rechnet ihn nur
            # bei kleiner Schrift in sectionSizeHint ein; ab ~16 px gewinnt
            # die QSS-Textbreite und der Pfeil beruehrt den letzten
            # Buchstaben (Qt-Verhalten, betrifft die Auto-Spalten genauso).
            self.horizontalHeader().sortIndicatorChanged.connect(self._queue_fixed_fit)
            model = self.model()
            model.headerDataChanged.connect(self._queue_fixed_fit)   # Sprachwechsel
            model.rowsInserted.connect(self._queue_fixed_fit)
            model.rowsRemoved.connect(self._queue_fixed_fit)
            model.modelReset.connect(self._queue_fixed_fit)
            model.dataChanged.connect(self._on_fixed_fit_data_changed)
        self._fixed_fit[int(col)] = (int(min_width), bool(content))
        self._sync_fixed_cols()

    def _queue_fixed_fit(self, *_args) -> None:
        timer = self._fixed_fit_timer
        if timer is not None:
            timer.start()

    def _on_fixed_fit_data_changed(self, top_left, bottom_right, *_roles) -> None:
        # Nur Aenderungen in einer am Inhalt ausgerichteten Spalte zaehlen —
        # ein nachgeladenes Cover (Spalte 0) soll nicht jedes Mal messen.
        first, last = top_left.column(), bottom_right.column()
        for col, (_min_width, content) in self._fixed_fit.items():
            if content and first <= col <= last:
                self._queue_fixed_fit()
                return

    def _sync_fixed_cols(self) -> None:
        if not self._fixed_fit:
            return
        changed = False
        was_applying = self._applying_widths
        self._applying_widths = True   # Programm-Breiten sind keine Nutzer-Breiten
        try:
            for col, (min_width, content) in self._fixed_fit.items():
                if not 0 <= col < self.columnCount() or self.isColumnHidden(col):
                    continue
                need = max(min_width, self.header_width_hint(col))
                if content:
                    need = max(need, self.sizeHintForColumn(col))
                if self.columnWidth(col) != need:
                    self.setColumnWidth(col, need)
                    changed = True
            if changed and self._widths_key is not None:
                # Den Platz gibt/nimmt die Fuell-Spalte ("Datei"), wie nach
                # einem Maus-Resize; eine echte Stretch-Spalte regelt Qt selbst.
                self._fit_fill_col()
        finally:
            self._applying_widths = was_applying

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # Erst jetzt sind Tabelle und Kopfzeile gestylt (die QSS-Schrift
        # greift beim Polish) — vorher misst sectionSizeHint mit der
        # Standardschrift des Systems.
        self._sync_fixed_cols()

    # ------------------------------------------------------------------
    # Klick-Sortierung + Zeilen-Identität
    #
    # Bewusst MANUELL über sectionClicked statt setSortingEnabled(True):
    # Qt-Auto-Sort würde bei JEDER Zellwert-Änderung sofort re-sortieren —
    # mitten in Async-Callbacks (Genre-Write, Rename, Cover-Load), die danach
    # weitere Zellen derselben Zeile schreiben, läge die Zeile plötzlich
    # woanders. Hier wird ausschließlich bei Header-Klick bzw. explizitem
    # reapply_sort() (nach dem Befüllen) sortiert.
    #
    # Zeilen-Identität: Sortieren verschiebt ganze Zeilen — Code, der per
    # Zeilenindex in parallele Datenlisten greift (_file_paths & Co.), muss
    # stattdessen über Row-Keys gehen: set_row_key(row, datenindex) beim
    # Befüllen, row_key(row)/row_for_key(key) beim Zugriff. Der Key liegt als
    # Item-Data auf Spalte 0 und wandert beim Sortieren mit seiner Zeile mit.
    # ------------------------------------------------------------------

    def enable_click_sort(self, default_col: int | None = None,
                          no_sort_cols: set | None = None,
                          default_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:
        """Aktiviert Sortieren per Klick auf den Spalten-Header.

        default_col: Spalte der Default-Sortierung (aufsteigend), angewandt
        bei reapply_sort() nach dem Befüllen — typisch die "Datei"-Spalte.
        None = natürliche Reihenfolge (wie befüllt) bis zum ersten
        Header-Klick. Klicks auf eine Spalte: aufsteigend, absteigend, dann
        wieder diese Standardsortierung (auf default_col selbst nur
        Richtungswechsel).
        no_sort_cols: Spalten ohne Sortierung (z.B. reine Icon-Spalten).
        default_order: Richtung der Default-Sortierung (Verlauf der
        Export-Seite: absteigend, juengste zuerst).
        """
        self._sort_col = default_col
        self._sort_order = default_order
        self._default_sort_col = default_col
        self._default_sort_order = default_order
        self._fill_order = None
        self._no_sort_cols = set(no_sort_cols or ())
        header = self.horizontalHeader()
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._on_sort_section_clicked)
        if not getattr(self, "_fill_order_connected", False):
            self._fill_order_connected = True
            self.model().rowsInserted.connect(self._on_rows_inserted_for_fill_order)
        # Pfeil der Default-Sortierung sofort zeigen, nicht erst mit
        # reapply_sort() nach dem ersten Befuellen: der Tabellenkopf sah sonst
        # beim Start erst ohne, nach dem Scan mit Pfeil aus (18.10.2026). Sortiert
        # wird weiter manuell (sortItems) — setSortingEnabled bleibt aus, der
        # Indikator loest also nichts aus.
        if default_col is not None:
            header.setSortIndicatorShown(True)
            header.setSortIndicator(default_col, self._sort_order)

    def reapply_sort(self) -> None:
        """Wendet die aktuelle Sortierung (User-Wahl bzw. Default) erneut an —
        nach jedem (Neu-)Befüllen aufrufen. No-op ohne aktive Sortierung
        (die Tabelle steht dann schon in Füll-Reihenfolge)."""
        self._apply_sort()

    def sort_column(self) -> int | None:
        """Die Spalte der aktuellen Sortierung (Nutzer-Wahl bzw. Standard);
        None = Fuell-Reihenfolge."""
        return self._sort_col

    def set_row_key(self, row: int, key) -> None:
        """Hinterlegt die Zeilen-Identität (typisch: Index in die parallele
        Datenliste der Page) auf dem Spalte-0-Item der Zeile."""
        item = self.item(row, 0)
        if item is None:
            item = QTableWidgetItem("")
            self.setItem(row, 0, item)
        item.setData(ROW_KEY_ROLE, key)
        # Auch ohne dataChanged (Modell-Signale blockiert) nicht veralten.
        self._drop_key_rows()

    def row_key(self, row: int):
        """Zeilen-Identität der (Ansichts-)Zeile — None wenn nicht gesetzt."""
        item = self.item(row, 0)
        return item.data(ROW_KEY_ROLE) if item is not None else None

    def row_for_key(self, key) -> int:
        """Ansichts-Zeile zu einer Zeilen-Identität — -1 wenn nicht (mehr)
        vorhanden (z.B. Tabelle inzwischen neu befüllt). Bei mehreren Zeilen
        mit gleichem Schlüssel (``==``) die erste.

        Über die Zuordnung _key_rows statt jedes Mal über alle Zeilen: jede
        Ankunft eines Genres, einer Waveform oder eines Covers sucht hier
        ihre Zeile, n Ankünfte kosteten rund n x n / 2 Zeilenzugriffe im GUI-Thread
        (04.12.2026: 2000 Zeilen 2,5-6 s).
        Die Zuordnung ist nur eine Abkürzung zum Ergebnis der linearen
        Suche: ein Treffer wird vor der Rückgabe an der Zeile gegengeprüft,
        ohne Treffer (und für Schlüssel ohne verlässliches hash/==) gilt
        weiter der lineare Weg (_linear_row_for_key).

        Aufgebaut wird sie erst, wenn die Aufrufe seit der letzten Änderung
        linear schon MEHR als rowCount Zeilen gelesen haben (mehr als ein
        Aufbau kostet); bis dahin antworten sie linear. So kosten Abläufe, die abwechselnd Zeilen
        einfügen/entfernen und ein- oder zweimal suchen (remove_track,
        Shift+Entf der Download-Seite, Neuscan der Genre-Seite, Spotify-Swap
        im Finder mit insert_track + remove_track), nicht mehr als die
        lineare Suche, statt nach jeder Änderung alle Zeilen neu einzulesen.

        Bekannte Grenze: Ändert jemand bei blockierten Modell-Signalen
        (model().blockSignals) Reihenfolge, Zeilen oder Spalte 0 und sucht
        erst nach dem Freigeben, kann bei DOPPELTEN Schlüsseln eine spätere
        statt der ersten Zeile mit diesem Schlüssel herauskommen (nie eine
        Zeile mit anderem Schlüssel; set_row_key und eine geänderte
        Zeilenzahl fängt der Code ab). Kein Aufrufer tut das (Stand
        04.12.2026: genre_page blockiert nur für Text/UserRole der Spalten
        1/2), und die Schlüssel der Seiten sind eindeutig."""
        model = self.model()
        if model.signalsBlocked():
            # Änderungen in dieser Zeit melden sich nicht ab.
            self._drop_key_rows()
            return self._linear_row_for_key(key)
        count = self.rowCount()
        index = self._key_rows
        if index is None or self._key_rows_count != count:
            if self._key_rows_read <= count:
                # Seit der Änderung nicht mehr als eine Tabelle gelesen:
                # linear wie bisher, erst danach lohnt der Aufbau.
                self._key_rows = None
                row = self._linear_row_for_key(key)
                self._key_rows_read += count if row < 0 else row + 1
                return row
            index = self._key_rows = self._build_key_rows(count)
            self._key_rows_count = count
            self._key_rows_read = 0
        if index is False or not _indexable_key(key):
            return self._linear_row_for_key(key)
        row = index.get(key)
        if row is None:
            return self._linear_row_for_key(key)
        if row < count and self.row_key(row) == key:
            return row
        # Zuordnung passt nicht zur Tabelle: verwerfen, linear antworten.
        self._drop_key_rows()
        return self._linear_row_for_key(key)

    def _linear_row_for_key(self, key) -> int:
        """Die Suche über alle Zeilen (bis 04.12.2026 der einzige Weg)."""
        for row in range(self.rowCount()):
            if self.row_key(row) == key:
                return row
        return -1

    # Zuordnung Schlüssel -> erste Ansichts-Zeile (row_for_key). None = beim
    # nächsten Aufruf neu aufbauen; False = ein Schlüssel der Tabelle taugt
    # nicht für ein dict (nicht hashbar oder ein Typ, dessen == nicht zu
    # seinem hash passen muss) — dann bis zur nächsten Änderung linear.
    # _key_rows_read: seit der letzten Änderung linear gelesene Zeilen (über
    # rowCount baut der nächste Aufruf auf). Klassen-Default wie
    # _min_row_height.
    _key_rows = None
    _key_rows_count = -1
    _key_rows_read = 0

    def _build_key_rows(self, count: int):
        rows: dict = {}
        for row in range(count):
            key = self.row_key(row)
            if not _indexable_key(key):
                return False
            rows.setdefault(key, row)   # die ERSTE Zeile gewinnt, wie linear
        return rows

    def _drop_key_rows(self, *_args) -> None:
        """Jede Änderung an Zeilen, Spalten oder Reihenfolge: Zuordnung
        verwerfen (lieber einmal zu oft neu aufbauen als eine veraltete Zeile
        liefern — über diese Zeilen werden Tags in Dateien geschrieben)."""
        self._key_rows = None
        self._key_rows_read = 0

    def _on_key_data_changed(self, top_left, bottom_right, roles=()) -> None:
        """dataChanged: nur Änderungen, die Spalte 0 mit unbekannter Rolle
        (setItem/takeItem melden keine) oder mit ROW_KEY_ROLE betreffen,
        verwerfen die Zuordnung. Text, Icon, Tooltip anderer Rollen und alle
        anderen Spalten — die Nachlieferungen selbst — lassen sie stehen."""
        if top_left.isValid() and bottom_right.isValid() and top_left.column() > 0:
            return
        if roles:
            try:
                wanted = int(ROW_KEY_ROLE)
                if all(int(getattr(role, "value", role)) != wanted for role in roles):
                    return
            except (TypeError, ValueError):
                pass   # unlesbare Rolle: sicherheitshalber verwerfen
        self._drop_key_rows()

    def selected_row_keys(self) -> list:
        """Row-Keys aller selektierten Zeilen — sortierungsfest, weil der Key
        mit seiner Zeile mitwandert. Keys ohne Wert (None) werden übergangen."""
        keys = []
        for idx in self.selectionModel().selectedRows():
            key = self.row_key(idx.row())
            if key is not None:
                keys.append(key)
        return keys

    def enable_shift_delete(self, callback) -> None:
        """Aktiviert Shift+Entf auf der Tabelle: callback(row_keys) wird mit
        den Row-Keys der aktuellen Auswahl gerufen (Papierkorb-Löschung der
        Pages). Ohne Auswahl bzw. ohne Callback normales Key-Handling."""
        self._shift_delete_cb = callback

    def enable_enter_open(self, callback) -> None:
        """Aktiviert Enter/Return auf der Tabelle: callback(row_key) wird mit
        dem Row-Key der AKTUELLEN Zeile gerufen (Genre-Page: Datei öffnen wie
        per Doppelklick). Greift nur, wenn genau diese eine Zeile markiert ist
        und kein Editor offen ist; sonst normales Key-Handling."""
        self._enter_open_cb = callback

    def enable_click_edit(self, columns, instant=(), keep_selection=()) -> None:
        """Klick auf eine Zelle einer BEREITS markierten Zeile startet das
        Bearbeiten (Explorer-Stil) — Ersatz fuer Qts SelectedClicked-Trigger.

        Qt verzoegert SelectedClicked IMMER um die Doppelklick-Zeit (400 ms),
        um den Klick von einem Doppelklick zu unterscheiden — im Genre-Modul
        wirkte der Genre-Editor dadurch deutlich verzoegert
        (11.10.2026). Spalten in ``instant`` oeffnen den Editor SOFORT beim
        Loslassen der Maustaste; ihr Doppelklick darf also nichts anderes
        bedeuten (Genre/Artist: Doppelklick = ebenfalls bearbeiten). Die
        uebrigen ``columns`` behalten die Verzoegerung, damit ihr Doppelklick
        frei bleibt (Dateiname: Doppelklick = Datei oeffnen).

        Spalten in ``keep_selection`` lassen beim Klick auf eine markierte
        Zeile die GESAMTE (Mehrfach-)Auswahl stehen — Serato-Stil: mehrere
        Tracks markieren, in die Zelle eines davon klicken, und die Page
        schreibt den bestaetigten Wert auf alle markierten Zeilen (GenrePage,
        Genre-Spalte, 23.10.2026). Qt zoege die Auswahl sonst beim Loslassen
        auf die geklickte Zeile zusammen (ClearAndSelect im Release, siehe
        selectionCommand). Die uebrigen Spalten verhalten sich wie bisher.

        Die Page darf SelectedClicked dann NICHT mehr als Edit-Trigger setzen,
        sonst liefe Qts eigener Timer parallel und oeffnete z.B. nach einem
        schnellen Tab-Commit den Editor erneut."""
        self._click_edit_cols = (
            frozenset(columns) | frozenset(instant) | frozenset(keep_selection)
        )
        self._instant_edit_cols = frozenset(instant)
        self._keep_selection_cols = frozenset(keep_selection)

    def _click_edit_candidate(self, event):
        """Zelle unter dem Mauszeiger, falls dieser Press eine Klick-Bearbeitung
        einleiten kann: linke Taste, Spalte mit Klick-Bearbeitung, Zeile schon
        markiert, kein Editor offen, keine Modifier (Strg/Shift = Auswahl)."""
        if event.button() != Qt.MouseButton.LeftButton or not self._click_edit_cols:
            return None
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                | Qt.KeyboardModifier.ShiftModifier):
            return None
        if self.state() == QAbstractItemView.State.EditingState:
            return None
        index = self.indexAt(event.position().toPoint())
        if not index.isValid() or index.column() not in self._click_edit_cols:
            return None
        if not self.selectionModel().isSelected(index):
            return None
        if self._follows_double_click(index, event):
            return None
        return index

    def _follows_double_click(self, index, event) -> bool:
        """Ist dieser Press der Nachklick eines Doppelklicks auf DIESELBE
        Zelle (Dreifachklick)? Dann gehoert er noch zum Doppelklick und leitet
        kein Bearbeiten ein — sonst ginge nach "Datei oeffnen" der Dateinamen-
        Editor auf (20.12.2026). Gemessen an den Zeitstempeln der Ereignisse,
        wie Qts eigene Doppelklick-Erkennung."""
        last_ts, last_index = self._last_double_click_ts, self._last_double_click_index
        if last_ts is None or last_index is None or not last_index.isValid():
            return False
        if QModelIndex(last_index) != index:
            return False
        return 0 <= event.timestamp() - last_ts < QApplication.doubleClickInterval()

    def mousePressEvent(self, event) -> None:
        if self._in_double_click:
            # Qt hat den Doppelklick zum einfachen Press herabgestuft und ruft
            # uns von dort aus (siehe mouseDoubleClickEvent): nur markieren,
            # nie eine Klick-Bearbeitung einleiten.
            self._double_click_demoted = True
            self._press_edit_index = None
        else:
            self._press_edit_index = self._click_edit_candidate(event)
            pressed = self.indexAt(event.position().toPoint())
            self._last_press_ts = event.timestamp()
            self._last_press_index = QPersistentModelIndex(pressed) if pressed.isValid() else None
        self._press_pos = event.position().toPoint()
        self._press_left_cell = False
        super().mousePressEvent(event)
        pressed = self._press_edit_index
        if pressed is not None and pressed.column() in self._keep_selection_cols:
            # Qt haelt die zuletzt per Strg/Shift gewaehlte Zeile als offenen
            # 'aktuellen Bereich'; ein spaeterer Shift+Klick ERSETZT diesen
            # Bereich, statt ihn zu ergaenzen. Ein normaler Klick schliesst
            # ihn beim Loslassen per ClearAndSelect ab — der keep-Klick nicht
            # (NoUpdate). Darum hier ausdruecklich abschliessen: ein leeres
            # select() ohne Current-Flag ist Qts finalize(), die Auswahl
            # selbst aendert sich dabei nicht (Review 23.10.2026).
            self.selectionModel().select(
                QItemSelection(), QItemSelectionModel.SelectionFlag.Select
            )

    def mouseMoveEvent(self, event) -> None:
        pressed = self._press_edit_index
        if pressed is not None and not self._press_left_cell:
            pos = event.position().toPoint()
            # Nur die Distanz zaehlt (Qts Drag-Schwelle, 10 px), NICHT die
            # Zell-/Zeilengrenze: ein Klick 1 px neben der Kante wackelt
            # leicht in die Nachbarzelle/-zeile und zurueck und ist trotzdem
            # ein Klick. Loslassen auf einer anderen Zelle ist ohnehin kein
            # Klick (mouseReleaseEvent prueft indexAt == pressed), und Qt
            # laesst die Auswahl dann unveraendert (Review 24.10.2026).
            if (pos - self._press_pos).manhattanLength() >= QApplication.startDragDistance():
                # Ab jetzt ist es ein Drag: Qt-Standard-Auswahl (auch wenn
                # der Zeiger spaeter auf die gedrueckte Zelle zurueckkommt),
                # und das Loslassen oeffnet keinen Editor (Review 24.10.2026).
                self._press_left_cell = True
            else:
                # Klick in Arbeit (Wackler unter der Drag-Schwelle): Qts
                # mouseMoveEvent NICHT rufen. Es schaltete ohne Schwelle in
                # die Drag-Auswahl (SelectCurrent zoege eine Mehrfachauswahl
                # auf diese Zeile zusammen) und startete am Viewport-Rand
                # den Autoscroll (150 ms), der die Zeile unter dem Zeiger
                # verschiebt und so den Klick zum Drag macht (Review
                # 24.10.2026).
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        pressed = self._press_edit_index
        self._press_edit_index = None
        if self._press_left_cell:
            pressed = None  # Drag raus und zurueck ist kein Klick
        self._press_left_cell = False
        # Klick auf die markierte Zeile einer keep_selection-Spalte: Qt zoege
        # die Auswahl JETZT (im Release) auf diese Zeile zusammen —
        # selectionCommand() antwortet dafuer mit NoUpdate.
        self._release_keep_index = (
            pressed
            if pressed is not None and pressed.column() in self._keep_selection_cols
            else None
        )
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._release_keep_index = None
        if pressed is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if self.indexAt(event.position().toPoint()) != pressed:
            return  # Maus weggezogen -> kein Klick
        if pressed.column() in self._instant_edit_cols:
            self._start_click_edit(pressed)
            return
        # Verzoegert: erst sicher sein, dass kein Doppelklick folgt.
        self._pending_edit_index = QPersistentModelIndex(pressed)
        QTimer.singleShot(QApplication.doubleClickInterval(), self._fire_pending_click_edit)

    def mouseDoubleClickEvent(self, event) -> None:
        # Der zweite Klick eines Doppelklicks: die verzoegerte Bearbeitung
        # des ersten Klicks verfaellt (Doppelklick hat seine eigene Bedeutung).
        self._pending_edit_index = None
        self._press_edit_index = None
        # Qt meldet doubleClicked nur, wenn sein gemerkter Press auf DIESELBE
        # Zelle zeigt; sonst behandelt es den Doppelklick wie einen einfachen
        # Press (ruft mousePressEvent) und meldet nichts. Das trifft, wenn der
        # erste Klick die Tabelle nie erreicht hat (er hat nur eine offene
        # Vorschlagsliste des Genre-Editors geschlossen) oder die Tabelle
        # zwischen den Klicks neu aufgebaut wurde (Rescan): die Datei spielte
        # nicht, und auf einer markierten Zeile startete der herabgestufte
        # Press den Dateinamen-Editor (20.12.2026). Ein Doppelklick bleibt
        # ein Doppelklick: dann melden wir ihn selbst.
        self._double_click_demoted = False
        self._in_double_click = True
        try:
            super().mouseDoubleClickEvent(event)
        finally:
            self._in_double_click = False
        demoted = self._double_click_demoted
        self._double_click_demoted = False
        self._press_edit_index = None
        index = self.indexAt(event.position().toPoint())
        if not index.isValid() or not (index.flags() & Qt.ItemFlag.ItemIsEnabled):
            self._last_double_click_ts = None
            self._last_double_click_index = None
            return
        self._last_double_click_ts = event.timestamp()
        self._last_double_click_index = QPersistentModelIndex(index)
        if demoted and not self._first_click_hit_other_cell(index, event):
            self.doubleClicked.emit(index)

    def _first_click_hit_other_cell(self, index, event) -> bool:
        """Hat der erste Klick dieses Doppelklicks die Tabelle erreicht und
        dort eine ANDERE, noch bestehende Zelle getroffen? Dann waren es zwei
        Klicks auf zwei Zellen (dicht an ihrer Grenze), und es bleibt wie bei
        Qt beim einfachen Klick. Kam der erste Klick nie an (zu alter Press)
        oder ist seine Zelle durch einen Neuaufbau ungueltig, gilt der
        Doppelklick."""
        last_ts, last_index = self._last_press_ts, self._last_press_index
        if last_ts is None or last_index is None or not last_index.isValid():
            return False
        if not 0 <= event.timestamp() - last_ts < QApplication.doubleClickInterval():
            return False
        return QModelIndex(last_index) != index

    def _fire_pending_click_edit(self) -> None:
        pending = self._pending_edit_index
        self._pending_edit_index = None
        if pending is None or not pending.isValid():
            return
        self._start_click_edit(QModelIndex(pending))

    def selectionCommand(self, index, event=None):
        """Qt fragt hier bei jeder Interaktion, wie die Auswahl zu aendern ist.
        Beim Loslassen auf der Zelle, deren Klick eine Bearbeitung mit
        keep_selection einleitet, bleibt die Auswahl unveraendert — Qts
        Standard waere ClearAndSelect auf die geklickte Zeile (der Press auf
        eine markierte Zeile aendert nichts, erst der Release zieht zusammen).
        Alles andere (Strg/Shift, Drag-Auswahl, Tastatur) laeuft wie gehabt.
        Mausbewegungen waehrend eines Klicks in Arbeit erreichen Qt gar nicht
        erst (mouseMoveEvent) — ein Wackler zieht die Auswahl also nie
        zusammen; ein echter Drag (_press_left_cell) laeuft Qt-Standard."""
        keep = self._release_keep_index
        if (keep is not None and event is not None
                and event.type() == QEvent.Type.MouseButtonRelease
                and index == keep):
            return QItemSelectionModel.SelectionFlag.NoUpdate
        return super().selectionCommand(index, event)

    def closeEditor(self, editor, hint) -> None:
        """Tab/Shift+Tab im Editor einer keep_selection-Spalte bei
        Mehrfachauswahl: nur speichern + schliessen. Fuer EditNextItem/
        EditPreviousItem macht Qt die Nachbarzelle 'current' — mit fest
        verdrahtetem ClearAndSelect (selectionCommand wird NICHT gefragt),
        was die Mehrfachauswahl auf diese Zeile zusammenzoege. Einzelauswahl
        und andere Spalten: Tab wandert wie gehabt."""
        if (hint in (QAbstractItemDelegate.EndEditHint.EditNextItem,
                     QAbstractItemDelegate.EndEditHint.EditPreviousItem)
                and self._keep_selection_cols):
            current = self.currentIndex()
            selection = self.selectionModel()
            if (current.column() in self._keep_selection_cols
                    and selection.isSelected(current)
                    and len(selection.selectedRows()) > 1):
                hint = QAbstractItemDelegate.EndEditHint.NoHint
        super().closeEditor(editor, hint)

    def _start_click_edit(self, index) -> None:
        if self.state() == QAbstractItemView.State.EditingState:
            return
        if index != self.currentIndex():
            if index.column() in self._keep_selection_cols:
                # Nur die aktuelle Zelle setzen — setCurrentIndex() zoege die
                # (Mehrfach-)Auswahl auf diese Zeile zusammen.
                self.selectionModel().setCurrentIndex(
                    index, QItemSelectionModel.SelectionFlag.NoUpdate
                )
            else:
                self.setCurrentIndex(index)
        self.edit(index)

    def _enter_open_key(self, event):
        """Row-Key, den dieses Enter öffnen soll — None, wenn es keines ist.

        * EditingState: das Enter, das einen Editor bestätigt, reicht Qt vom
          Editor an die Tabelle weiter — es darf nichts öffnen.
        * Auto-Repeat: ein gehaltenes Enter würde die Datei sonst im
          Wiederholtakt der Tastatur immer wieder öffnen.
        * Modifier: Strg/Shift/Alt+Enter bleiben frei (der Ziffernblock-Enter
          trägt KeypadModifier und zählt als schlichtes Enter).
        * Mehrfachauswahl: nichts öffnen. Es startete nur die aktuelle von
          vielen Zeilen im Player — und direkt nach dem Enter-Commit der
          Genre-Mehrfachbearbeitung (kein Editor der nächsten Zeile fängt das
          zweite Enter ab) wäre das ein versehentlicher Start (Review
          23.10.2026).
        """
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return None
        if event.isAutoRepeat():
            return None
        if event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return None
        if self.state() == QAbstractItemView.State.EditingState:
            return None
        index = self.currentIndex()
        if not index.isValid() or not self.selectionModel().isSelected(index):
            return None
        if len(self.selectionModel().selectedRows()) > 1:
            return None
        return self.row_key(index.row())

    def keyPressEvent(self, event) -> None:
        cb = self._shift_delete_cb
        if (
            cb is not None
            and event.key() == Qt.Key.Key_Delete
            and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            keys = self.selected_row_keys()
            if keys:
                event.accept()
                cb(keys)
                return
        open_cb = self._enter_open_cb
        if open_cb is not None:
            key = self._enter_open_key(event)
            if key is not None:
                event.accept()
                open_cb(key)
                return
        super().keyPressEvent(event)

    def _on_sort_section_clicked(self, col: int) -> None:
        if col in self._no_sort_cols:
            # QHeaderView hat den Indikator-Pfeil intern schon VOR diesem
            # Signal auf die geklickte Spalte verschoben (flipSortIndicator in
            # mouseReleaseEvent) — den echten Zustand wiederherstellen, sonst
            # zeigt der Pfeil auf eine Spalte, nach der NICHT sortiert ist.
            header = self.horizontalHeader()
            if self._sort_col is not None:
                header.setSortIndicator(self._sort_col, self._sort_order)
            else:
                header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            return
        # Aufsteigend -> absteigend -> Standardsortierung (01.12.2026: der
        # dritte Klick hebt die Sortierung wieder auf und stellt die
        # Standardsortierung her). Auf der Standard-Spalte
        # selbst ist der Standard schon einer der beiden Zustaende: dort
        # wechseln die Klicks nur die Richtung.
        if col != self._sort_col:
            self._sort_col = col
            self._sort_order = Qt.SortOrder.AscendingOrder
        elif col == self._default_sort_col or self._sort_order == Qt.SortOrder.AscendingOrder:
            self._sort_order = (
                Qt.SortOrder.DescendingOrder
                if self._sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self._sort_col = self._default_sort_col
            self._sort_order = self._default_sort_order
        self._apply_sort()

    def _apply_sort(self) -> None:
        header = self.horizontalHeader()
        if self._sort_col is None:
            # Standard ohne Spalte: Fuell-Reihenfolge, kein Pfeil.
            self._restore_fill_order()
            if header.isSortIndicatorShown() and header.sortIndicatorSection() != -1:
                header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
            return
        is_default = (self._sort_col == self._default_sort_col
                      and self._sort_order == self._default_sort_order)
        if is_default:
            # Zurueck zur Standard-Spalte: erst die Fuell-Reihenfolge, dann
            # stabil nach default_col — gleiche Werte (z.B. gleichnamige
            # Dateien aus verschiedenen Ordnern) stehen so wie ohne jeden
            # Klick, nicht in der Reihenfolge der letzten Nutzer-Sortierung.
            self._restore_fill_order()
        elif self._fill_order is None:
            # Erste Nutzer-Sortierung: die aktuelle Reihenfolge merken (die
            # Fuell- bzw. Standard-Reihenfolge; deren stabiles Nachsortieren
            # nach default_col ergibt wieder genau den Standard).
            model = self.model()
            self._fill_order = [
                QPersistentModelIndex(model.index(row, 0)) for row in range(self.rowCount())
            ]
        self.sortItems(self._sort_col, self._sort_order)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_col, self._sort_order)

    def _on_rows_inserted_for_fill_order(self, _parent, first: int, last: int) -> None:
        """Zeilen, die waehrend einer Nutzer-Sortierung dazukommen, in die
        Fuell-Reihenfolge einordnen: vor die Zeile, die jetzt hinter ihnen
        steht (insertRow vor einer Zeile, z.B. PlaylistTable.insert_track),
        sonst ans Ende (Anhaengen, Neu-Fuellen nach setRowCount(0))."""
        order = self._fill_order
        if order is None:
            return
        model = self.model()
        new = [QPersistentModelIndex(model.index(row, 0)) for row in range(first, last + 1)]
        if last + 1 >= self.rowCount():
            # Anhaengen — der haeufige Fall (Neu-Fuellen Zeile fuer Zeile):
            # ohne Durchlauf ueber die Liste. Vorher wurde sie bei JEDER
            # Zeile neu aufgebaut, bei tausenden Zeilen quadratisch
            # (01.12.2026).
            order.extend(new)
        else:
            # Eintraege entfernter Zeilen sind ungueltig (row() == -1) und
            # passen nie.
            pos = next((i for i, idx in enumerate(order) if idx.row() == last + 1), len(order))
            order[pos:pos] = new
        # Tote Eintraege (entfernte Zeilen, setRowCount(0)) nur ausfiltern,
        # wenn sie ueberwiegen — im Mittel konstant je Zeile.
        if len(order) > 2 * self.rowCount() + 64:
            order[:] = [idx for idx in order if idx.isValid()]

    def _restore_fill_order(self) -> None:
        """Stellt die Fuell-Reihenfolge wieder her. Ueber sortItems, damit
        Auswahl, aktuelle Zelle und Zell-Widgets mit ihren Zeilen wandern:
        Spalte 0 bekommt kurz Platzhalter mit dem Rang als Sortierschluessel,
        danach wieder ihre eigenen Items."""
        order, self._fill_order = self._fill_order, None
        if not order:
            return
        rank = {}
        for idx in order:
            if idx.isValid():
                rank.setdefault(idx.row(), len(rank))
        rows = self.rowCount()
        if all(rank.get(row) == row for row in range(rows)):
            return
        blocked = self.blockSignals(True)
        try:
            own = {}
            for row in range(rows):
                item = self.takeItem(row, 0)
                placeholder = SortKeyItem("")
                # Zeilen ohne Rang (sollte nicht vorkommen) bleiben in ihrer
                # Reihenfolge hinten.
                placeholder.setData(SORT_KEY_ROLE, (rank.get(row, len(rank)), row))
                placeholder.setData(_FILL_SLOT_ROLE, row)
                own[row] = item
                self.setItem(row, 0, placeholder)
            self.sortItems(0, Qt.SortOrder.AscendingOrder)
            for row in range(rows):
                slot = self.takeItem(row, 0).data(_FILL_SLOT_ROLE)
                item = own.get(slot)
                if item is not None:
                    self.setItem(row, 0, item)
        finally:
            self.blockSignals(blocked)

    def set_min_row_height(self, px: int) -> None:
        """Untergrenze der Zeilenhöhe ändern (z.B. wenn sich die Bildgröße ändert)."""
        self._min_row_height = int(px)
        self._sync_row_height()

    def _sync_row_height(self) -> None:
        needed = QFontMetrics(self.font()).height() + _ROW_PADDING
        self.verticalHeader().setDefaultSectionSize(max(self._min_row_height, needed))

    def changeEvent(self, event) -> None:
        # FontChange feuert, wenn das App-Stylesheet mit neuer font_table-Größe
        # neu gesetzt wird (live). StyleChange fangen wir zur Sicherheit mit ab.
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._sync_row_height()
            # Auto-Spalten (Interactive seit enable_persistent_widths) folgen
            # der neuen Schriftgroesse — ResizeToContents tat das frueher von
            # selbst (Audit 01.11.2026).
            timer = getattr(self, "_autosize_timer", None)
            if timer is not None:
                timer.start()
            # Fixed-Spalten mit fit_fixed_column ebenso (No-op ohne solche).
            self._queue_fixed_fit()
            # Ziehbare Spalten ohne gemerkte Breiten: nie schmaler als der Kopf.
            self._queue_floor()
        super().changeEvent(event)
