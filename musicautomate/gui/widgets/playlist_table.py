"""
PlaylistTable - zeigt Spotify-Playlist mit Cover, Titel, Artist, Remixer, Laenge.

Wird sowohl von DownloadPage als auch FinderPage verwendet. Cover Art wird
asynchron im Hintergrund geladen (QThreadPool), damit der Main-Thread nicht
blockiert.
"""

from __future__ import annotations

import re
import threading
import urllib.request

from PySide6.QtCore import QObject, QPoint, QRunnable, QSize, QThreadPool, Qt, Signal
from PySide6.QtGui import QBrush, QCursor, QIcon, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

from musicautomate.gui.widgets.auto_row_table import (
    AutoRowTable, SortKeyItem, SORT_KEY_ROLE,
)
from musicautomate.core.i18n import t
from musicautomate.core.library_index import VERSION_TAIL_PATTERN


# Mix-/Fassungsangabe am Titelende fuer die Remixer-Spalte: dieselbe Wortliste
# wie beim Umbenennen 'Titel - X Version' -> 'Titel (X Version)'
# (library_index.VERSION_TAIL_WORDS, 02.12.2026 — vorher eine eigene,
# "bewusst parallele" Liste). Nur ganze Woerter: 'Song - Alive' ist ein Titel.
_MIX_WORDS = VERSION_TAIL_PATTERN

# "Title - whatever Mix"  ->  ("Title", "whatever Mix")
# "*?" (statt "+?") erlaubt auch leeres Prefix, z.B. "Track - Mix".
_DASH_PAT = re.compile(rf"^(.+?)\s*-\s*([^-]*?{_MIX_WORDS})\s*$", re.IGNORECASE)
# "Title (whatever Mix)"  ->  ("Title", "whatever Mix")
# Leeres Prefix erlaubt -> matched auch "(Refix)" / "(Mix)" / "(Edit)".
_PAREN_PAT = re.compile(rf"^(.+?)\s*\(([^()]*?{_MIX_WORDS})\)\s*$", re.IGNORECASE)


def parse_title_remixer(title: str) -> tuple[str, str]:
    """Splittet einen Spotify-Track-Titel in (Basis-Titel, Remixer/Mix-Variante).

    Beispiele:
      "Out Of The Way - Da Tweekaz Remix"  -> ("Out Of The Way", "Da Tweekaz Remix")
      "Rebirth - Extended Mix"             -> ("Rebirth", "Extended Mix")
      "Survivor (Sub Sonik VIP Mix)"       -> ("Survivor", "Sub Sonik VIP Mix")
      "Bring The Madness"                  -> ("Bring The Madness", "")
    """
    if not title:
        return "", ""
    title = title.strip()
    m = _PAREN_PAT.match(title)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    m = _DASH_PAT.match(title)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return title, ""


def format_duration(ms: int | None) -> str:
    """ms -> 'M:SS'."""
    if not ms:
        return ""
    secs = int(ms) // 1000
    return f"{secs // 60}:{secs % 60:02d}"


# ----------------------------------------------------------------------
# Async Cover Loading
# ----------------------------------------------------------------------

# Thumbnails von i.scdn.co sind klein — 5 s reichen; der Wert begrenzt
# zugleich, wie lange ein Page-Abbau schlimmstenfalls auf einen laufenden
# Download wartet (siehe retire_cover_pool).
COVER_TIMEOUT_S = 5

# Beim Page-Abbau vom Widget geloeste Pools (retire_cover_pool): am Leben
# gehalten, damit ~QThreadPool (waitForDone ohne Timeout) NICHT auf dem
# GUI-Thread laeuft, solange noch Downloads in Arbeit sind. Pages werden
# nur bei Sprachwechsel/Programmende abgebaut — die Liste bleibt winzig.
_RETIRED_POOLS: list[QThreadPool] = []


class _CoverSignals(QObject):
    """Signals fuer Cover-Loader. Eigenes QObject, weil QRunnable kein QObject ist.
    cancelled: gesetzt beim Page-Abbau (retire_cover_pool) — laufende und
    noch nicht gestartete Runnables laden/melden dann nichts mehr."""
    loaded = Signal(str, bytes)   # cover_url, image_bytes

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cancelled = threading.Event()


class _CoverFetchRunnable(QRunnable):
    """Laedt eine einzelne Cover-URL im Hintergrund."""

    def __init__(self, url: str, signals: _CoverSignals):
        super().__init__()
        self.url = url
        self.signals = signals
        self.setAutoDelete(True)

    def run(self):
        if self.signals.cancelled.is_set():
            return  # Widget wird abgebaut — gar nicht erst laden
        data = b""
        try:
            req = urllib.request.Request(
                self.url,
                headers={"User-Agent": "MusicAutomate/1.0"},
            )
            with urllib.request.urlopen(req, timeout=COVER_TIMEOUT_S) as resp:
                if resp.status == 200:
                    data = resp.read()
        except Exception:
            # Cover-Loading ist best-effort -- Fehler still ignorieren.
            data = b""
        if self.signals.cancelled.is_set():
            return  # Empfaenger ist weg — kein Signal an ein totes Widget
        # IMMER emittieren — auch bei Fehler/non-200 mit leeren Bytes. Sonst
        # bliebe die URL dauerhaft in _inflight_urls haengen und wuerde nie
        # erneut versucht (ein transienter Fehler entfernte das Cover dann fuer
        # die ganze Session). _on_cover_loaded raeumt bei leeren Bytes
        # _inflight_urls/_url_subscribers sauber auf und setzt kein Cover.
        self.signals.loaded.emit(self.url, data)


def retire_cover_pool(pool: QThreadPool, signals: _CoverSignals) -> None:
    """Cover-Pool eines Widgets beim Page-Abbau stilllegen (PlaylistTable und
    PlaylistTiles): Warteschlange verwerfen, laufende Downloads per
    cancelled-Flag stumm schalten und den Pool vom Widget LOESEN — als
    QObject-Kind wuerde ~QWidget sonst ueber ~QThreadPool.waitForDone() auf
    dem GUI-Thread blockieren, bis jeder laufende urlopen fertig ist (bis
    COVER_TIMEOUT_S pro Download; seit der Playlist-Vorschau reicht dafuer ein
    Tab-Besuch vor dem Sprachwechsel, Review 22.09.2026). Der geloeste Pool
    bleibt in _RETIRED_POOLS am Leben; seine Threads laufen leer und enden."""
    signals.cancelled.set()
    pool.clear()
    pool.setParent(None)
    if pool not in _RETIRED_POOLS:
        _RETIRED_POOLS.append(pool)


# ----------------------------------------------------------------------
# Playlist Table Widget
# ----------------------------------------------------------------------

class PlaylistTable(AutoRowTable):
    """Zeigt eine Spotify-Playlist als Tabelle (Cover, Titel, Artist, Remixer, Laenge).

    Verwendung:
        table = PlaylistTable()
        layout.addWidget(table)
        # ... wenn Playlist-Daten verfuegbar sind:
        table.set_tracks([
            {"id": "...", "title": "...", "artist": "...", "duration_ms": 123456, "cover_url": "..."},
            ...
        ])

    Track-Dicts brauchen mindestens 'id', 'title', 'artist'. Optional:
    'duration_ms', 'cover_url'. 'remixer' wird automatisch aus 'title' geparst,
    kann aber explizit gesetzt werden.

    selectable=False (Downloader/Finder): Zeilen sind nicht anklickbar — der
    LAUF hebt sie per set_track_state() hervor (Zeilenfarbe nach Zustand,
    "active" scrollt die Zeile in den sichtbaren Bereich). Der
    SkipListDialog braucht die Auswahl weiterhin (Default True).

    track_clicks=True (nur Extended Finder, 01.12.2026): Links-/Rechtsklick
    auf eine Zeile mit Spotify-ID sendet track_clicked(ID, globale Maus-
    position), ohne Auswahl/Fokus zu veraendern; set_track_marks() setzt eine
    Listen-Markierung (Tooltip-Zeile auf allen Zellen, Hand-Zeiger) —
    Gegenstueck zu PlaylistTiles. Default False: alles wie bisher.
    """

    # Klick auf eine Zeile (nur mit track_clicks=True): Track-ID, globale
    # Mausposition (fuer ein Menue an der Maus).
    track_clicked = Signal(str, QPoint)

    COL_COVER = 0
    COL_TITLE = 1
    COL_ARTIST = 2
    COL_REMIXER = 3
    COL_LENGTH = 4

    COVER_PX = 48
    ROW_HEIGHT = 56
    LENGTH_MIN_PX = 64   # Untergrenze der "Länge"-Spalte (siehe _setup)

    def __init__(self, parent=None, selectable: bool = True, widths_key: str | None = None,
                 track_clicks: bool = False):
        # ROW_HEIGHT als Untergrenze (Cover ist 48px); größere font_table hebt
        # die Zeile bei Bedarf über 56px, sonst bleibt sie bei 56.
        super().__init__(parent, min_row_height=self.ROW_HEIGHT)
        # widths_key: Spaltenbreiten merken (AutoRowTable.enable_persistent_widths);
        # None = wie bisher (Tests, Kachel-Fallback ohne Persistenz).
        self._widths_key_arg = widths_key
        self._row_by_id: dict[str, int] = {}
        # Row-Key -> Lauf-Zustand (set_track_state), fuer track_state().
        self._state_by_key: dict[int, str] = {}
        # Row-Key -> Lauf-Label (Tooltip der Titel-Zelle, s. _apply_row_state).
        self._label_by_key: dict[int, str] = {}
        # Track-ID -> (Badge, Tooltip) der Listen-Markierung (set_track_marks).
        self._marks: dict[str, tuple[str, str]] = {}
        self.track_clicks = bool(track_clicks)
        # Row-Key (= Track-Index beim Befuellen) -> Track-ID. Gegenrichtung zu
        # _row_by_id, aber vollstaendig: eine Playlist darf denselben Track
        # mehrfach enthalten — remove_track() muss ALLE Zeilen treffen
        # (Spotify entfernt per playlist_remove_all_occurrences_of_items
        # ebenfalls alle Vorkommen).
        self._id_by_key: dict[int, str] = {}
        # Naechster freier Row-Key. Monoton — ein Key wird NIE wiederverwendet,
        # auch nicht nach remove_track: _url_subscribers kann den Key einer
        # entfernten Zeile noch halten (Cover in-flight), und ein recycelter
        # Key liesse deren spaetes Cover auf der neuen Zeile landen.
        self._next_key: int = 0
        self._cover_cache: dict[str, QPixmap] = {}      # url -> scaled QPixmap
        self._inflight_urls: set[str] = set()           # urls currently downloading
        self._url_subscribers: dict[str, list[int]] = {}  # url -> rows waiting

        # Eigener Pool, damit Cover-Loads nicht mit anderen QRunnables konkurrieren.
        # Begrenzt auf 6 parallele Connections pro Spotify-CDN (i.scdn.co).
        # ACHTUNG: ~QThreadPool ruft waitForDone() und wartet auf ALLE noch
        # laufenden/gequeueten Downloads — beim Page-Abbau muss shutdown_pool()
        # den Pool vorher stilllegen und vom Widget loesen (retire_cover_pool;
        # BasePage.stop_workers ruft es auf, Audit 2026-08-31 / Review 22.09.2026).
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(6)

        self._signals = _CoverSignals()
        self._signals.loaded.connect(self._on_cover_loaded)

        self._setup()
        if not selectable:
            # Nicht anklickbar: keine Maus-/Tastatur-Auswahl, kein Fokus —
            # den "angewaehlten" Zustand setzt ausschliesslich der Lauf.
            self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if self.track_clicks:
            # Hand-Zeiger ueber markierten Zeilen (_update_hover_cursor).
            self.viewport().setMouseTracking(True)

    def _setup(self):
        self.setColumnCount(5)
        self.setHorizontalHeaderLabels(
            [t("Cover"), t("Titel"), t("Artist"), t("Remixer"), t("Länge")]
        )
        # Cover und Laenge mittig; Titel, Artist, Remixer linksbuendig
        # (Stand 01.12.2026).
        self.set_centered_columns({self.COL_COVER, self.COL_LENGTH})

        h = self.horizontalHeader()
        h.setSectionResizeMode(self.COL_COVER, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(self.COL_COVER, self.COVER_PX + 12)
        h.setSectionResizeMode(self.COL_TITLE, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(self.COL_ARTIST, QHeaderView.ResizeMode.Interactive)
        self.setColumnWidth(self.COL_ARTIST, 160)
        h.setSectionResizeMode(self.COL_REMIXER, QHeaderView.ResizeMode.Interactive)
        self.setColumnWidth(self.COL_REMIXER, 180)
        h.setSectionResizeMode(self.COL_LENGTH, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(self.COL_LENGTH, self.LENGTH_MIN_PX)
        # Die beiden Fixed-Spalten sind nicht per Maus verstellbar, ihre
        # Breite folgt aber Kopfzeilen-Text und Tabellen-Schrift — mit den
        # festen 60/64 px standen "OVE" und "ÄNG" im Kopf und "5:…" in der
        # Zelle (Stand 14.11.2026). Die Pixelwerte sind nur noch Untergrenzen.
        self.fit_fixed_column(self.COL_COVER, self.COVER_PX + 12)
        self.fit_fixed_column(self.COL_LENGTH, self.LENGTH_MIN_PX, content=True)
        if self._widths_key_arg:
            self.enable_persistent_widths(
                self._widths_key_arg, ("cover", "title", "artist", "remixer", "length"))

        self.verticalHeader().setVisible(False)
        # Zeilenhöhe verwaltet AutoRowTable (min = ROW_HEIGHT).

        self.setIconSize(QSize(self.COVER_PX, self.COVER_PX))
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setAlternatingRowColors(False)

        # Klick-Sortierung: Default bleibt die Playlist-Reihenfolge (kein
        # default_col). Die Cover-Spalte ist reines Icon — nicht sortierbar.
        self.enable_click_sort(no_sort_cols={self.COL_COVER})

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def clear_tracks(self):
        """Leert die Tabelle und vergisst Pending-Cover-Subscriber.

        In-flight Cover-Loads laufen weiter und landen im Cache, aber
        keine Row wird mehr geupdated. Saubere Trennung zwischen Runs.
        """
        self.setRowCount(0)
        self._row_by_id.clear()
        self._id_by_key.clear()
        self._state_by_key.clear()
        self._label_by_key.clear()
        self._marks = {}
        self._url_subscribers.clear()
        self._next_key = 0

    def remove_track(self, track_id: str) -> int:
        """Entfernt alle Zeilen des Tracks (Spotify-ID) aus der Ansicht —
        Gegenstueck zum Playlist-Remove des Downloaders, der jeden Track
        sofort nach dem Download aus der Spotify-Playlist nimmt.

        Sortierungsfest ueber Row-Keys (die Tabelle kann waehrend des Laufs
        sortiert worden sein). Noch ausstehende Cover-Callbacks fuer
        entfernte Zeilen laufen ins Leere (row_for_key -> -1). Die Keys der
        uebrigen Zeilen bleiben gueltig — nichts wird neu nummeriert.

        Returns: Anzahl entfernter Zeilen (0 = Track nicht in der Ansicht).
        """
        track_id = str(track_id or "")
        if not track_id:
            # Leere ID ist keine Adresse — sonst fielen alle ID-losen Zeilen
            # (lokale Dateien im Finder) auf einmal raus.
            return 0
        keys = [key for key, tid in self._id_by_key.items() if tid == track_id]
        removed = 0
        for key in keys:
            row = self.row_for_key(key)
            if row >= 0:
                self.removeRow(row)
                removed += 1
            self._id_by_key.pop(key, None)
            self._state_by_key.pop(key, None)
            self._label_by_key.pop(key, None)
        self._row_by_id.pop(track_id, None)
        return removed

    def set_track_state(self, track_id: str, state: str, label: str = "",
                        *, override: bool = True) -> int:
        """Lauf-Zustand aller Zeilen des Tracks setzen — Gegenstueck zu
        PlaylistTiles.set_track_state (gleiche Zustaende/Farben aus
        beatport_widgets.TRACK_STATES): die Zeile wird in der Zustandsfarbe
        hinterlegt, label landet als Tooltip auf der Titel-Zelle, "active"
        scrollt die (erste) Zeile in den sichtbaren Bereich. Leerer/
        unbekannter Zustand setzt die Zeile zurueck. override=False laesst
        abgeschlossene Zustaende (TERMINAL_STATES) stehen.

        Sortierungsfest ueber Row-Keys. Returns: Anzahl betroffener Zeilen.
        """
        from musicautomate.gui.widgets.beatport_widgets import TERMINAL_STATES
        track_id = str(track_id or "")
        if not track_id:
            return 0
        state = self._normalize_state(state)
        changed = 0
        scrolled = False
        for key, tid in self._id_by_key.items():
            if tid != track_id:
                continue
            if not override and self._state_by_key.get(key, "") in TERMINAL_STATES:
                continue
            if not self._apply_row_state(key, state, label):
                continue
            changed += 1
            if state == "active" and not scrolled:
                row = self.row_for_key(key)
                self.scrollToItem(self.item(row, self.COL_TITLE), QAbstractItemView.ScrollHint.EnsureVisible)
                scrolled = True
        return changed

    def finish_active(self, state: str = "warn", label: str = "") -> int:
        """Lauf-Ende: alle noch "active" markierten Zeilen auf `state` setzen
        (Gegenstueck zu PlaylistTiles.finish_active). Returns: Anzahl."""
        state = self._normalize_state(state)
        changed = 0
        for key in [k for k, s in self._state_by_key.items() if s == "active"]:
            if self._apply_row_state(key, state, label):
                changed += 1
        return changed

    @staticmethod
    def _normalize_state(state) -> str:
        from musicautomate.gui.widgets.beatport_widgets import TRACK_STATES
        state = str(state or "")
        return state if state in TRACK_STATES else ""

    def _apply_row_state(self, key: int, state: str, label: str) -> bool:
        """Zeile des Row-Keys faerben + Tooltip setzen. False, wenn die Zeile
        nicht (mehr) existiert."""
        from musicautomate.gui.widgets.beatport_widgets import TRACK_STATES
        row = self.row_for_key(key)
        if row < 0:
            return False
        style = TRACK_STATES.get(state)
        if style is not None:
            fill = style[0]
            # Zeilen haben kein Cover als Flaeche — etwas kraeftiger als der
            # Kachel-Halo, sonst geht die Farbe auf dem dunklen Grund unter.
            fill = type(fill)(fill.red(), fill.green(), fill.blue(), min(255, fill.alpha() + 30))
            brush = QBrush(fill)
        else:
            brush = QBrush()
        self._state_by_key[key] = state
        self._label_by_key[key] = label if state else ""
        for col in range(self.columnCount()):
            item = self.item(row, col)
            if item is not None:
                item.setBackground(brush)
        self._apply_row_tooltips(row, key)
        return True

    # ------------------------------------------------------------------
    # Listen-Markierung + Klick (nur track_clicks=True nutzt sie)
    # ------------------------------------------------------------------

    def set_track_marks(self, marks: dict) -> None:
        """Markierung aller Zeilen neu setzen: marks = {Track-ID: (Badge,
        Tooltip)}; IDs ohne Eintrag verlieren ihre Markierung. Die Tabelle
        zeigt den Tooltip-Text (der Badge-Text dient den Kacheln); Lauf-
        Zustand und Lauf-Label bleiben unberuehrt."""
        self._marks = {
            str(tid): (str(badge or ""), str(tip or ""))
            for tid, (badge, tip) in (marks or {}).items() if tid
        }
        for key in list(self._id_by_key):
            row = self.row_for_key(key)
            if row >= 0:
                self._apply_row_tooltips(row, key)
        if self.track_clicks:
            # Der Zeiger folgt der Markierung auch ohne Mausbewegung (nach
            # dem Entfernen blieb sonst die Hand stehen).
            self._update_hover_cursor(self._hover_pos())

    def _hover_pos(self):
        """Mausposition in Viewport-Koordinaten (auch ausserhalb der Ansicht)."""
        return self.viewport().mapFromGlobal(QCursor.pos())

    def track_mark(self, track_id: str):
        """(Badge, Tooltip) der Markierung des Tracks oder None."""
        tid = str(track_id or "")
        if not tid or tid not in self._id_by_key.values():
            return None
        return self._marks.get(tid)

    def _apply_row_tooltips(self, row: int, key: int) -> None:
        """Titel-Zelle: Lauf-Label + Markierungs-Zeile; uebrige Zellen: nur
        die Markierung (sie haben sonst keinen Tooltip)."""
        mark = self._marks.get(self._id_by_key.get(key, ""))
        tip = mark[1] if mark else ""
        label = self._label_by_key.get(key, "")
        for col in range(self.columnCount()):
            item = self.item(row, col)
            if item is None:
                continue
            if col == self.COL_TITLE:
                item.setToolTip(f"{label}\n{tip}" if label and tip else (label or tip))
            else:
                item.setToolTip(tip)

    def _track_id_at(self, pos) -> str:
        index = self.indexAt(pos)
        if not index.isValid():
            return ""
        return self._id_by_key.get(self.row_key(index.row()), "")

    def _update_hover_cursor(self, pos) -> None:
        """Hand-Zeiger ueber markierten Zeilen (nur track_clicks=True)."""
        tid = self._track_id_at(pos) if self.track_clicks else ""
        if tid and tid in self._marks:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()

    def mousePressEvent(self, event) -> None:
        if self.track_clicks and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            tid = self._track_id_at(event.position().toPoint())
            if tid:
                # Qt/AutoRowTable NICHT weiterreichen: keine Current-/Auswahl-
                # Aenderung, keine Klick-Bearbeitung; deren Press-Zustand fuer
                # das folgende Release zuruecksetzen.
                self._press_edit_index = None
                self._press_left_cell = False
                event.accept()
                self.track_clicked.emit(tid, event.globalPosition().toPoint())
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.track_clicks:
            self._update_hover_cursor(event.position().toPoint())
        super().mouseMoveEvent(event)

    def track_state(self, track_id: str) -> str:
        """Lauf-Zustand der ersten Zeile des Tracks ("" = unberuehrt/unbekannt)."""
        track_id = str(track_id or "")
        for key, tid in self._id_by_key.items():
            if tid == track_id:
                return self._state_by_key.get(key, "")
        return ""

    def set_tracks(self, tracks: list[dict]):
        """Befuellt die Tabelle mit den uebergebenen Tracks.

        Erwartet eine Liste von Dicts mit den Feldern:
          - id: str           (Spotify Track ID, fuer Row-Lookup)
          - title: str        (Track-Titel; wird in Titel + Remixer geparst,
                               sofern 'remixer' nicht gesetzt ist)
          - artist: str       (Artist-Namen, durch ", " getrennt)
          - duration_ms: int  (optional, Laenge in Millisekunden)
          - cover_url: str    (optional, URL zum Cover-Bild)
          - remixer: str      (optional, ueberschreibt automatisches Parsing)
        """
        self.clear_tracks()
        self.setRowCount(len(tracks))

        for row, track in enumerate(tracks):
            # Zeilen-Identität = Track-Index — Cover-Callbacks und Aufrufer
            # (SkipListDialog._displayed) finden ihre Zeile nach dem Sortieren
            # darüber wieder.
            self._fill_row(row, row, track)
        self._next_key = len(tracks)

        # Läuft eine User-Sortierung (Header-Klick), gilt sie auch für die
        # frisch geladene Liste; ohne bleibt die Playlist-Reihenfolge.
        self.reapply_sort()

    def insert_track(self, before_id: str, track: dict) -> int:
        """Fuegt einen Track VOR der ersten Zeile des Tracks before_id ein —
        Gegenstueck zum In-Place-Swap des Finders, der die laengere Spotify-
        Version per playlist_add_items an die Position des alten Tracks setzt
        (der alte faellt danach ueber remove_track). Unbekannter oder leerer
        Anker -> ans Ende, genau wie der Finder anhaengt, wenn er die alte
        Position nicht mehr findet.

        Sortierungsfest: der Anker wird ueber seinen Row-Key aufgeloest, die
        neue Zeile bekommt einen frischen, eindeutigen Key; eine aktive User-
        Sortierung wird danach erneut angewandt.

        Returns: aktuelle Ansichts-Zeile der neuen Zeile.
        """
        before_id = str(before_id or "")
        row = self.rowCount()
        if before_id:
            anchor_rows = [
                r for r in (
                    self.row_for_key(key)
                    for key, tid in self._id_by_key.items() if tid == before_id
                ) if r >= 0
            ]
            if anchor_rows:
                row = min(anchor_rows)
        key = self._next_key
        self._next_key += 1
        self.insertRow(row)
        self._fill_row(row, key, track)
        self.reapply_sort()
        return self.row_for_key(key)

    def _fill_row(self, row: int, key: int, track: dict) -> None:
        """Befuellt eine bereits existierende Ansichts-Zeile mit einem
        Track-Dict und registriert Row-Key + Track-ID — gemeinsamer Kern von
        set_tracks und insert_track."""
        track_id = track.get("id", "")
        title = track.get("title", "")
        artist = track.get("artist", "")
        duration_ms = track.get("duration_ms", 0)
        cover_url = track.get("cover_url")

        if "remixer" in track:
            title_base = title
            remixer = track["remixer"]
        else:
            title_base, remixer = parse_title_remixer(title)

        self._row_by_id[track_id] = row
        self._id_by_key[key] = str(track_id or "")

        # Cover (Placeholder, async befuellt)
        cover_item = QTableWidgetItem("")
        cover_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        cover_item.setFlags(cover_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.setItem(row, self.COL_COVER, cover_item)

        self.setItem(row, self.COL_TITLE, QTableWidgetItem(title_base))
        self.setItem(row, self.COL_ARTIST, QTableWidgetItem(artist))
        self.setItem(row, self.COL_REMIXER, QTableWidgetItem(remixer))

        # Länge sortiert numerisch nach Millisekunden — als Text wäre
        # "10:05" < "9:30".
        length_item = SortKeyItem(format_duration(duration_ms))
        length_item.setData(SORT_KEY_ROLE, int(duration_ms or 0))
        length_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setItem(row, self.COL_LENGTH, length_item)

        self.set_row_key(row, key)
        if self._marks:
            self._apply_row_tooltips(row, key)

        if cover_url:
            # row mitgeben: beim Befuellen ist die Zeile bekannt — der
            # Cache-Hit-Zweig muss den Key dann nicht linear aufloesen
            # (sonst O(n^2) bei warmem Cache, Review 13.09.).
            self._request_cover(key, cover_url, row=row)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _request_cover(self, key: int, url: str, row: int | None = None):
        # key = Zeilen-Identität (set_row_key beim Befüllen); bis das Cover
        # async ankommt, kann die Tabelle sortiert worden sein —
        # _on_cover_loaded löst den Key daher erst bei Ankunft in die
        # aktuelle Zeile auf. row = aktuelle Ansichts-Zeile, falls der
        # Aufrufer sie kennt (Befuellen) — spart die lineare Key-Suche.
        cached = self._cover_cache.get(url)
        if cached is not None:
            # Sofort auf die AKTUELLE Zeile malen — bei insert_track ist der
            # Key nie die Einfuegezeile, daher nie blind row := key.
            if row is None:
                row = self.row_for_key(key)
            if row >= 0:
                self._apply_cover(row, cached)
            return

        self._url_subscribers.setdefault(url, []).append(key)
        if url in self._inflight_urls:
            return  # Download laeuft bereits, neuer Key wartet einfach mit
        self._inflight_urls.add(url)
        self._pool.start(_CoverFetchRunnable(url, self._signals))

    def _apply_cover(self, row: int, pixmap: QPixmap):
        item = self.item(row, self.COL_COVER)
        if item is not None:
            item.setIcon(QIcon(pixmap))

    def shutdown_pool(self):
        """Cover-Downloads stilllegen und den Pool vom Widget loesen. Vor dem
        Page-Abbau aufrufen — sonst wartet ~QThreadPool auf dem GUI-Thread
        auf jeden laufenden Download (Audit 2026-08-31, Review 22.09.2026)."""
        retire_cover_pool(self._pool, self._signals)

    def _on_cover_loaded(self, url: str, data: bytes):
        self._inflight_urls.discard(url)

        pix = QPixmap()
        if not pix.loadFromData(data):
            self._url_subscribers.pop(url, None)
            return

        scaled = pix.scaled(
            self.COVER_PX,
            self.COVER_PX,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._cover_cache[url] = scaled

        for key in self._url_subscribers.pop(url, []):
            # Key -> aktuelle Ansichts-Zeile: die Tabelle kann seit dem Request
            # sortiert worden sein; row_for_key liefert -1, wenn die Zeile
            # nicht mehr existiert (Tabelle neu befüllt).
            row = self.row_for_key(key)
            if row >= 0:
                self._apply_cover(row, scaled)
