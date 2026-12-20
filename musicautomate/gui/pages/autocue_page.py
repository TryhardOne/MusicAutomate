"""Modul Auto-Cue (11/2026): Serato-Hot-Cues per Hand setzen und sehen, was
mit jedem Track ist.

Ersetzt die kleine Auto-Cue-Leiste der Export-Seite (28.11.2026: zu klein,
um damit zu arbeiten) durch ein eigenes Modul im Stil der anderen:

* Hero: Eyebrow/Titel/Untertitel, darunter die Zustands-Chips (Serato,
  Modell, Lernen, Geprueft; 2 x 2), rechts die Statuszeile (der Satz von
  core.autocue_view.strip_view), die Kennzahl "3 / 10" und die 4-px-Leiste
  waehrend eines Laufs, ganz rechts die Knoepfe Cues setzen / Stop / Prüfen
  (wie Lauf / Stop / Neu laden der Watcher-Seite).
* Darunter die Filterzeile: "Anzeigen:" (Filter mit Zahlen), eine
  Zusammenfassung und rechts Zurücknehmen ▾ (Menue der Laeufe) und Jetzt
  lernen (nur, wenn Lernen faellig ist und automatisches Lernen aus). Dann
  die Tabelle: ein Track je Zeile (Exporte der letzten 180 Tage + jeder
  Track, in den autocue Cues geschrieben hat). Gleich hinter dem Track die
  Spalte "Waveform" (30.11.2026): Huellkurve aus Seratos Uebersicht und je
  Hot-Cue ein Strich in seiner Serato-Farbe, gelesen aus den Tags der Datei
  (der Dienst liest im Hintergrund, nur solange die Spalte nicht ueber das
  Kopf-Menue ausgeblendet ist — auch dann, wenn gerade ein anderes Modul
  offen ist; ungeaenderte Dateien kosten nur einen stat). Kein Abspielen per
  Doppelklick und kein Shift+Entf: das sind Library-Dateien (28.11.2026:
  Abspielen aus der Library per Klick ist nicht erwuenscht).
* Abspielen ueber die Waveform (01.12.2026: ein Klick in die Waveform spielt
  ab dieser Stelle): ueber einer gezeichneten
  Waveform ist der Mauszeiger ein heller senkrechter Balken, ein Linksklick
  spielt den Track im eingebauten Player ab dieser Stelle (Anteil der Breite
  = Anteil der Dauer, dieselbe Rechnung wie die Cue-Linien:
  serato_tags.cue_x / x_fraction), ohne die Auswahl anzufassen. Ein
  Beatport-gruener Balken zeigt laufend, wo der geladene Track gerade spielt
  (PreviewPlayer.position_changed; MainWindow haengt den Player mit
  attach_preview_player an). Zeilen mindestens ROW_HEIGHT (56 px) hoch.
* Leere Ansicht statt Tabelle, wenn Auto-Cue hier nicht laeuft (aus, anderer
  Rechner, noch nicht gestartet, nicht verfuegbar — dann bleibt "Prüfen"
  bedienbar).

Warum Zurücknehmen und Jetzt lernen nicht im Hero sitzen (gemessen
29.11.2026, Offscreen mit den App-Schriften): fuenf Hero-Knoepfe plus Chips
machten das Modul 1389 px breit — breiter als jede andere Seite (Watcher mit
Chips 1262, Export 932). Der QStackedWidget nimmt die groesste
Mindestbreite aller geladenen Seiten, das ganze Fenster liesse sich danach
nicht mehr schmaler ziehen. So gebaut: 1114 px. Aus demselben Grund stehen
die vier Chips 2 x 2 statt in einer Reihe.

Die Seite rechnet nichts selbst: Knopf-Zustaende, Chips und Texte kommen aus
core.autocue_view.page_view, die Zeilen, Badges, Filter und Laeufe aus
core.autocue_rows. Die Arbeit macht der sitzungsweite AutoCueService
(MainWindow, attach_autocue); die Seite startet keinen eigenen Worker.
Signale des Dienstes: changed(Snapshot), rows_changed(tuple[Row]),
track_progress(path, status). Aufrufe: retry, write_now(paths|None),
undo_run(run_id), cancel_job, start_learning, request_status("seite").

Live-Ergebnis eines Laufs: jedes track_progress steht sofort in der Spalte
"Zustand" ("Cues gesetzt", "kein Vorschlag", ...) und bleibt dort, bis nach
dem Lauf der naechste Status da ist — dann zeigt die Spalte wieder den
Zustand aus dem Status (auch wenn sich die Zeilen nicht geaendert haben; der
Dienst sendet rows_changed nur bei einem anderen Stand).

Menue-Knopf "Zurücknehmen ▾": genau EIN Pfeil, der im Text (wie der
Finder-Knopf "Listen anzeigen ▾"). Der Knopf hat kein setMenu — das Menue
oeffnet _exec_menu beim Klick —, Qts eigener Menue-Pfeil entsteht also gar
nicht erst (das QSS blendet ihn fuer setMenu-Knoepfe ohnehin aus).
"""

from __future__ import annotations

import os
from collections import OrderedDict

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMenu, QMessageBox, QPushButton,
    QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import autocue_view as view
from musicautomate.core import serato_tags
from musicautomate.core.i18n import t
from musicautomate.gui.pages.base_page import BasePage
from musicautomate.gui.styles import BEATPORT_GREEN
from musicautomate.gui.widgets import autocue_waveforms as waves_mod
from musicautomate.gui.widgets import preview_player
from musicautomate.gui.widgets.auto_row_table import AutoRowTable, ROW_KEY_ROLE, SORT_KEY_ROLE, SortKeyItem
from musicautomate.gui.widgets.beatport_widgets import (
    BADGE_LABEL_ROLE, BADGE_VARIANT_ROLE, BadgeDelegate, BadgeLabel, install_badges, install_pills,
)

# Textfarbe der Statuszeile je Ton (normal/busy: die des statusLabel-QSS).
TONE_COLORS = {
    view.TONE_WARN: "#e8c547",
    view.TONE_ERROR: "#ff5c5c",
}

# Der EINE Pfeil eines Menue-Knopfs (wie finder_page "Listen anzeigen ▾").
MENU_ARROW = "▾"

# Platz der Zustands-Chips: zwei Reihen zu je zwei (eine Reihe aller vier
# machte die Seite breiter als die Watcher-Seite, siehe Modul-Docstring).
CHIP_GRID = {
    view.CHIP_SERATO: (0, 0),
    view.CHIP_MODEL: (0, 1),
    view.CHIP_LEARNING: (1, 0),
    view.CHIP_CHECKED: (1, 1),
}


class _AutoCueTable(AutoRowTable):
    """AutoRowTable mit gedeckelter Hinweis-Spalte (der letzten, gestreckten).

    AutoRowTable gibt der Fuell-Spalte (Track) den Rest NACH der natuerlichen
    Breite der letzten Spalte. autocues Hinweise sind lang ("5 Cues von
    autocue – Beatgrid in Serato geändert, …": 576 px) — Track fiel bei
    1400 px auf FILL_COL_MIN (160 px), die Namen waren nach ~20 Zeichen
    abgeschnitten und die Tabelle scrollte seitwaerts (Review 29.11.2026).
    Hier zaehlt der Hinweis hoechstens NOTE_SHARE des Platzes, der nach den
    uebrigen Spalten fuer Track und Hinweis bleibt (mindestens seine
    Kopfzeile); ein laengerer Hinweis endet mit "…", der volle Text steht im
    Tooltip. Bleibt danach noch Platz (breites Fenster), bekommt ihn die
    gestreckte letzte Spalte wie bisher."""

    NOTE_SHARE = 1 / 3

    # Linksklick in eine gezeichnete Waveform: (Zeilen-Schluessel, Anteil 0..1).
    wave_clicked = Signal(object, float)

    _wave_col: int | None = None
    _wave_delegate = None
    _wave_pressed = False        # der laufende Druck gehoert der Waveform (kein Auswaehlen)
    _blank_cursor = False        # Viewport-Zeiger ausgeblendet (der Balken ist der Zeiger)

    def enable_wave_column(self, col: int, delegate) -> None:
        """Spalte col zeigt Waveforms (delegate: _WaveDelegate): Maus darueber
        = Balken statt Zeiger, Linksklick = wave_clicked. Schaltet das
        Verfolgen der Maus ohne gedrueckte Taste ein."""
        self._wave_col = int(col)
        self._wave_delegate = delegate
        self.viewport().setMouseTracking(True)
        self.verticalScrollBar().valueChanged.connect(self._rehover)
        self.horizontalScrollBar().valueChanged.connect(self._rehover)

    def _wave_hit(self, pos):
        """(Zeile, x, Anteil) fuer eine Viewport-Position ueber einer
        gezeichneten Waveform, sonst None. x ist auf die Waveform geklemmt
        (der Rand der Zelle zaehlt als Anfang/Ende). Nur Item-Daten — kein
        Dateizugriff."""
        delegate = self._wave_delegate
        if delegate is None:
            return None
        index = self.indexAt(pos)
        if not index.isValid() or index.column() != self._wave_col:
            return None
        data = index.data(WAVE_ROLE)
        if not wave_playable(data):
            return None
        rect = delegate.wave_rect(self.visualRect(index))
        if not delegate.drawable(rect):
            return None
        x = min(max(pos.x(), rect.left()), rect.right())
        return index.row(), x, wave_fraction(data, x - rect.left(), rect.width())

    def _set_hover(self, hit) -> None:
        delegate = self._wave_delegate
        if delegate is None:
            return
        new = None if hit is None else (hit[0], hit[1])
        old = delegate.hover()
        if new != old:
            delegate.set_hover(new)
            if old is not None:
                self.update_wave_cell(old[0])
            if new is not None and (old is None or old[0] != new[0]):
                self.update_wave_cell(new[0])
        blank = new is not None
        if blank != self._blank_cursor:
            self._blank_cursor = blank
            if blank:
                self.viewport().setCursor(Qt.CursorShape.BlankCursor)
            else:
                self.viewport().unsetCursor()

    def _rehover(self, *_args) -> None:
        """Nach Scrollen/Neu-Befuellen: der Balken gehoert zu der Zelle, die
        JETZT unter der Maus liegt."""
        if self._wave_delegate is None or self._wave_delegate.hover() is None:
            return
        viewport = self.viewport()
        pos = viewport.mapFromGlobal(QCursor.pos())
        self._set_hover(self._wave_hit(pos) if viewport.rect().contains(pos) else None)

    def update_wave_cell(self, row: int) -> None:
        """Nur die Waveform-Zelle dieser Zeile neu zeichnen."""
        if self._wave_col is None or row < 0 or row >= self.rowCount():
            return
        rect = self.visualRect(self.model().index(row, self._wave_col))
        if rect.isValid():
            self.viewport().update(rect)

    def _wave_click(self, event) -> bool:
        """Linksklick auf eine Waveform: abspielen lassen, nichts auswaehlen."""
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        hit = self._wave_hit(event.position().toPoint())
        if hit is None:
            return False
        self._wave_pressed = True
        event.accept()
        key = self.row_key(hit[0])
        if key is not None:
            self.wave_clicked.emit(key, float(hit[2]))
        return True

    def mousePressEvent(self, event) -> None:
        if self._wave_click(event):
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        # Der zweite Klick eines Doppelklicks in die Waveform: noch ein Klick
        # an seine Stelle. Auf den anderen Spalten spielt ein Doppelklick
        # weiterhin nichts (die Seite haengt nichts an doubleClicked).
        if self._wave_click(event):
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event) -> None:
        self._set_hover(self._wave_hit(event.position().toPoint()))
        if self._wave_pressed:
            # Taste noch unten nach einem Waveform-Klick: Qt machte daraus
            # sonst eine Zieh-Auswahl ueber die Zeilen.
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._wave_pressed:
            self._wave_pressed = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.Leave:
            self._set_hover(None)
        return super().viewportEvent(event)

    def _note_col(self) -> int | None:
        """Die gedeckelte Spalte: die letzte, wenn es eine Fuell-Spalte davor gibt."""
        last = self.columnCount() - 1
        fill = getattr(self, "_fill_col", None)
        if last <= 0 or fill is None or fill == last:
            return None
        return last

    def sizeHintForColumn(self, column: int) -> int:
        hint = super().sizeHintForColumn(column)
        if column != self._note_col():
            return hint
        fill = self._fill_col
        others = sum(self.columnWidth(c) for c in range(self.columnCount())
                     if c not in (fill, column) and not self.isColumnHidden(c))
        free = self.viewport().width() - others
        cap = max(self.header_width_hint(column), int(free * self.NOTE_SHARE))
        return min(hint, cap)

    def _fit_fill_col(self) -> None:
        # Qt laesst eine gestreckte letzte Spalte nie schmaler werden als ihre
        # zuletzt GESETZTE Breite (QHeaderView merkt sie sich) — nach dem
        # Verkleinern des Fensters bliebe sie bei der Deckelung des breiten
        # Fensters, und die Tabelle scrollte doch seitwaerts. Deshalb vor
        # jedem Anpassen der Fuell-Spalte die aktuelle Deckelung setzen
        # (alle Aufrufer klammern mit _applying_widths: keine Nutzer-Breite).
        note = self._note_col()
        if note is not None and self._widths_key is not None and not self.isColumnHidden(note):
            want = self.sizeHintForColumn(note)
            if want > 0:
                self.setColumnWidth(note, want)
        super()._fit_fill_col()


class _ProvenanceDelegate(BadgeDelegate):
    """Spalte "Cues von": Badge nur mit Herkunft (du / Auto-Cue). Ohne Cues
    ein schlichtes "—" wie in den Spalten daneben — als Badge sah es aus wie
    ein kleiner Knopf (Review 29.11.2026)."""

    def paint(self, painter, option, index):
        if index.data(BADGE_LABEL_ROLE):
            super().paint(painter, option, index)
        else:
            QStyledItemDelegate.paint(self, painter, option, index)

    def sizeHint(self, option, index):
        if index.data(BADGE_LABEL_ROLE):
            return super().sizeHint(option, index)
        return QStyledItemDelegate.sizeHint(self, option, index)


# Item-Rolle der Spalte "Waveform": autocue_waveforms.WaveData oder None.
WAVE_ROLE = Qt.ItemDataRole.UserRole + 120

_WAVE_COLOR = QColor(179, 179, 179, 215)      # Huellkurve (#b3b3b3 wie die Icons)
_WAVE_BASELINE = QColor(179, 179, 179, 110)   # Grundlinie, solange Serato keine Overview geschrieben hat
_CUE_WIDTH = 2
# Balken ueber der Waveform (01.12.2026): die Maus hell/weiss und 1 px (ein
# Zeiger, kein Cue), die Abspielposition Beatport-Gruen und 2 px — so breit
# wie eine Cue-Linie, aber ueber die ganze Zellenhoehe (Cues enden am Rand).
_HOVER_COLOR = QColor(255, 255, 255)
_HOVER_WIDTH = 1
_PLAYHEAD_COLOR = QColor(BEATPORT_GREEN)
_PLAYHEAD_WIDTH = 2
# Nachgereichte Genres (Gegenpruefung 04.12.2026): ist nach Genre sortiert,
# wird so lange gesammelt und dann EINMAL neu sortiert (nicht je Zeile).
_GENRE_RESORT_MS = 150


def wave_fraction(data, x: int, width: int) -> float:
    """Anteil 0..1 der Dauer fuer die Spalte x einer Waveform der Breite
    width — die Umkehrung der Cue-Linien-Rechnung (serato_tags.cue_x). Liegt
    x auf einer gezeichneten Cue-Linie (_CUE_WIDTH breit, wie render_wave sie
    setzt), genau der Anteil des Cues: der Klick auf die Linie startet am Cue,
    nicht eine halbe Pixelspalte daneben."""
    length_s = getattr(data, "length_s", None)
    if length_s and length_s > 0:
        for cue in getattr(data, "cues", ()):
            cx = serato_tags.cue_x(cue.ms, length_s, width)
            if cx is None:
                continue
            start = min(cx, max(0, width - _CUE_WIDTH))
            if start <= x < start + _CUE_WIDTH:
                return min(1.0, max(0.0, cue.ms / (length_s * 1000.0)))
    return serato_tags.x_fraction(x, width)


def wave_playable(data) -> bool:
    """Ist in der Zelle eine Waveform gezeichnet (Balken, Klick spielt)?
    Nicht bei None (wird gelesen), ohne Overview (nicht analysiert), fehlender,
    gesperrter oder unlesbarer Datei."""
    return bool(data is not None and data.status == waves_mod.STATUS_OK and data.levels)


def render_wave(data, width: int, height: int, scale: float = 1.0) -> QImage:
    """Die Waveform-Zelle als Bild (transparenter Grund).

    Die Huellkurve kommt aus Seratos Uebersicht in den Tags der Datei
    (WaveData.levels: ein Pegel je Overview-Spalte): gespiegelt um die Mitte
    und auf die lauteste Stelle normiert — auch ein leiser Track zeigt seine
    Form. Darueber je Hot-Cue ein senkrechter Strich in seiner Serato-Farbe
    an seiner Position (ms / Tracklaenge). Ohne Overview (Serato hat den
    Track noch nicht analysiert) eine Grundlinie, die Cue-Striche trotzdem.
    Nichts bei None, gesperrter, fehlender oder unlesbarer Datei.

    Nach der oeffentlichen Formatbeschreibung gebaut; an echten, von Serato
    analysierten Dateien noch nicht gegengeprueft (30.11.2026)."""
    width, height = max(1, int(width)), max(1, int(height))
    img = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    if data is None or data.status not in (waves_mod.STATUS_OK, waves_mod.STATUS_NO_WAVEFORM):
        return img
    painter = QPainter(img)
    try:
        levels = data.levels if data.status == waves_mod.STATUS_OK else ()
        if levels:
            peak = max(levels) or 1
            n = len(levels)
            mid = height / 2.0
            for x in range(width):
                a = x * n // width
                b = max(a + 1, (x + 1) * n // width)
                half = max(0.5, max(levels[a:b]) / peak * mid)
                top = int(round(mid - half))
                bottom = max(top + 1, int(round(mid + half)))
                painter.fillRect(x, top, 1, bottom - top, _WAVE_COLOR)
        else:
            painter.fillRect(0, height // 2, width, 1, _WAVE_BASELINE)
        line = max(_CUE_WIDTH, int(round(_CUE_WIDTH * scale)))
        for cue in data.cues:
            x = serato_tags.cue_x(cue.ms, data.length_s, width)
            if x is None:
                continue
            # Schwarz (0,0,0) waere auf dem dunklen Grund unsichtbar.
            rgb = tuple(cue.rgb) if any(cue.rgb) else (255, 255, 255)
            painter.fillRect(min(x, max(0, width - line)), 0, line, height, QColor(*rgb))
    finally:
        painter.end()
    return img


def _clock(ms: int) -> str:
    seconds = max(0, int(ms)) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


def wave_tooltip(data, readable: bool) -> str:
    """Tooltip der Waveform-Zelle: die Cues mit Zeit und Name bzw. warum
    (noch) nichts zu sehen ist. readable: die Zeile ist eine vorhandene MP3."""
    if not readable:
        return ""
    if data is None:
        return t("Waveform wird gelesen …")
    if data.status == waves_mod.STATUS_LOCKED:
        return t("Datei gesperrt – wird später erneut gelesen")
    if data.status == waves_mod.STATUS_UNREADABLE:
        return t("Waveform nicht lesbar")
    if data.status == waves_mod.STATUS_MISSING:
        return ""
    lines = []
    if data.status == waves_mod.STATUS_NO_WAVEFORM:
        lines.append(t("Noch keine Waveform – erst in Serato analysieren"))
    for cue in data.cues:
        if cue.name:
            lines.append(t("Cue {slot}: {time} · {name}").format(
                slot=cue.slot, time=_clock(cue.ms), name=cue.name))
        else:
            lines.append(t("Cue {slot}: {time}").format(slot=cue.slot, time=_clock(cue.ms)))
    if not data.cues and data.status == waves_mod.STATUS_OK:
        lines.append(t("Keine Cues gesetzt"))
    return "\n".join(lines)


class _WaveDelegate(QStyledItemDelegate):
    """Spalte "Waveform": malt render_wave in die Zelle. Das Bild je
    (Daten, Zellgroesse) wird gemerkt — beim Scrollen wird nur kopiert.
    Darueber (01.12.2026) der Balken der Maus (set_hover: Zeile, x) und der
    Balken der Abspielposition (set_playhead: Zeilen-Schluessel, Anteil) —
    beide ueber die ganze Zellenhoehe, ohne das gemerkte Bild anzufassen."""

    WIDTH = 170                 # natuerliche Spaltenbreite; breiter ziehen streckt die Waveform
    PAD_X, PAD_Y = 6, 4
    CACHE_MAX = 600

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmaps: OrderedDict = OrderedDict()
        self._hover: tuple[int, int] | None = None          # (Ansichts-Zeile, x im Viewport)
        self._playhead: tuple[str, float] | None = None     # (Zeilen-Schluessel, Anteil)

    def wave_rect(self, cell: QRect) -> QRect:
        """Rechteck der Waveform in einer Zelle (Rand PAD_X/PAD_Y)."""
        return cell.adjusted(self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)

    @staticmethod
    def drawable(rect: QRect) -> bool:
        return rect.width() >= 8 and rect.height() >= 4

    @staticmethod
    def x_for(rect: QRect, fraction: float) -> int:
        """Viewport-x des Anteils — dieselbe Rechnung wie serato_tags.cue_x."""
        fraction = min(1.0, max(0.0, float(fraction)))
        return rect.left() + int(round(fraction * (rect.width() - 1)))

    def hover(self):
        return self._hover

    def set_hover(self, hover) -> None:
        self._hover = hover

    def playhead(self):
        return self._playhead

    def set_playhead(self, playhead) -> None:
        self._playhead = playhead

    def sizeHint(self, option, index):
        hint = QStyledItemDelegate.sizeHint(self, option, index)
        return QSize(self.WIDTH, hint.height())

    def paint(self, painter, option, index):
        QStyledItemDelegate.paint(self, painter, option, index)   # Grund, Auswahl
        data = index.data(WAVE_ROLE)
        if data is None:
            return
        rect = option.rect.adjusted(self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)
        if rect.width() < 8 or rect.height() < 4:
            return
        device = painter.device()
        scale = max(1.0, float(device.devicePixelRatioF())) if device is not None else 1.0
        painter.drawPixmap(rect.topLeft(), self._pixmap(data, rect.width(), rect.height(), scale))
        cell = option.rect
        playhead = self._playhead
        if (playhead is not None and data.status in (waves_mod.STATUS_OK, waves_mod.STATUS_NO_WAVEFORM)
                and index.siblingAtColumn(0).data(ROW_KEY_ROLE) == playhead[0]):
            x = min(self.x_for(rect, playhead[1]), rect.right() - _PLAYHEAD_WIDTH + 1)
            painter.fillRect(x, cell.top(), _PLAYHEAD_WIDTH, cell.height(), _PLAYHEAD_COLOR)
        hover = self._hover
        if hover is not None and hover[0] == index.row() and wave_playable(data):
            x = min(max(hover[1], rect.left()), rect.right())
            painter.fillRect(x, cell.top(), _HOVER_WIDTH, cell.height(), _HOVER_COLOR)

    def _pixmap(self, data, width: int, height: int, scale: float) -> QPixmap:
        key = (id(data), width, height, scale)
        hit = self._pixmaps.get(key)
        if hit is not None and hit[0] is data:
            self._pixmaps.move_to_end(key)
            return hit[1]
        pixmap = QPixmap.fromImage(
            render_wave(data, int(round(width * scale)), int(round(height * scale)), scale))
        pixmap.setDevicePixelRatio(scale)
        # data mit ablegen: solange der Eintrag lebt, ist id(data) eindeutig.
        self._pixmaps[key] = (data, pixmap)
        while len(self._pixmaps) > self.CACHE_MAX:
            self._pixmaps.popitem(last=False)
        return pixmap


def _sort_item(text: str, sort_key) -> SortKeyItem:
    item = SortKeyItem(text)
    item.setData(SORT_KEY_ROLE, sort_key)
    return item


def _badge_item(label: str, variant: str, sort_key) -> SortKeyItem:
    """Zelle mit explizitem Badge (Label/Variante als Item-Rollen — kein
    Text-Mapping, wie die Watcher-Seite). Leeres Label bzw. "—": keine Badge
    (das "—" zeichnet _ProvenanceDelegate als schlichten Text)."""
    item = _sort_item(label, sort_key)
    if label and label != rows_mod.DASH:
        item.setData(BADGE_LABEL_ROLE, label)
        item.setData(BADGE_VARIANT_ROLE, variant)
    return item


def _run_tooltip(row: rows_mod.Row) -> str:
    """"Lauf 20261121-111714 · Modell werk-20261116 · 5 Cues geschrieben"."""
    parts = []
    if row.tool_run:
        parts.append(t("Lauf {run}").format(run=row.tool_run))
    if row.tool_model:
        parts.append(t("Modell {version}").format(version=row.tool_model))
    if row.tool_run or row.tool_cues_written:
        n = row.tool_cues_written
        parts.append(t("1 Cue geschrieben") if n == 1 else t("{n} Cues geschrieben").format(n=n))
    return view.SEPARATOR.join(parts)


class AutoCuePage(BasePage):
    MODULE_NAME = "Auto-Cue"
    WATCHES_MUSIC_DIR = False
    # Ein Setz-/Zuruecknehmen-Lauf ersetzt Library-Dateien.
    PREVIEW_DURING_RUN = False
    # Standard-Zeilenhoehe (Untergrenze) wie die Tabellen mit Cover
    # (PlaylistTable.ROW_HEIGHT), damit die Waveform gut zu sehen ist
    # (01.12.2026); eine groessere Tabellenschrift hebt die Zeile weiter an.
    ROW_HEIGHT = 56

    (COL_TRACK, COL_WAVE, COL_GENRE, COL_EXPORTED, COL_STATE, COL_PROVENANCE,
     COL_TOOL, COL_CUES, COL_RUN, COL_MESSAGE) = range(10)
    # Stabile Spalten-IDs (AutoRowTable.enable_persistent_widths): unter ihnen
    # stehen gemerkte Breiten und vom Nutzer ausgeblendete Spalten in der Config.
    COLUMN_IDS = ("track", "wave", "genre", "exported", "state", "cues_by",
                  "tool_status", "cues", "run", "note")
    # Die Spaltenfolge vor der Waveform-Spalte (bis 30.11.2026 standen Breiten
    # unter der Spaltennummer): so bleiben sie an ihren Spalten.
    LEGACY_COLUMN_IDS = ("track", "genre", "exported", "state", "cues_by",
                         "tool_status", "cues", "run", "note")

    # Einstieg in die Einrichtung (04.12.2026): Schritt ("" =
    # Anfang, sonst autocue_view.SETUP_STEP_*). MainWindow verbindet es mit
    # open_autocue_setup — derselbe Weg wie SettingsPage.autocue_setup_requested.
    autocue_setup_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._service = None
        self._snap: view.Snapshot = view.Snapshot()
        self._view: view.PageView | None = None
        self._rows: tuple[rows_mod.Row, ...] = ()
        self._by_key: dict[str, rows_mod.Row] = {}
        self._live: dict[str, str] = {}     # Schluessel -> Ergebnis im (letzten) Lauf
        self._waves: dict = {}              # Schluessel -> autocue_waveforms.WaveData (Spalte "Waveform")
        # Schluessel -> Genre-Tag, nur gelesen (ohne Waveform-Spalte,
        # Gegenpruefung 04.12.2026); None = keiner.
        self._file_genres: dict = {}
        self._genre_resort = QTimer(self)
        self._genre_resort.setSingleShot(True)
        self._genre_resort.setInterval(_GENRE_RESORT_MS)
        self._genre_resort.timeout.connect(self._resort_by_genre)
        self._live_checked_at: str | None = None  # Status-Zeit beim Laufstart
        self._write_width_key = None         # (Schrift, Text), fuer den Platz von "Cues setzen" reserviert ist
        self._filling = False                # Tabelle wird gerade (neu) befuellt
        self._was_busy = False               # letzter gezeichneter Zustand: Lauf aktiv
        self._stop_requested = False         # Stop in diesem Lauf geklickt
        self._player = None                  # eingebauter Player (attach_preview_player)
        self._setup_ui()

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------

    def _setup_ui(self):
        self._make_header(
            "\U0001f3af  " + t("Auto-Cue"),
            t("Setzt Serato-Hot-Cues in deine Tracks – erst nach Seratos Analyse und nur, wenn Serato geschlossen ist."),
        )
        # Hero-Knoepfe wie bei der Watcher-Seite (Lauf, Stop, Neu pruefen).
        # Beschriftungen setzt _render aus page_view; hier zaehlen nur Glyph
        # (Icon/PlayButton) und objectName.
        btn_row = self._make_button_row([
            ("▶  " + t("Cues setzen"), "execBtn", self._write),
            ("⏹  " + view.STOP_LABEL, "stopBtn", self._stop),
            ("\U0001f504  " + t("Prüfen"), "checkBtn", self._check),
        ])
        self._layout.addLayout(btn_row)
        self._progress = self._make_progress_bar()

        self._status = QLabel("", self)
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)

        # Zustands-Chips unter dem Untertitel: direkt im Hero (Eltern sofort —
        # kein Aufblitzen als Fenster). KEIN Zwischen-QWidget: das malte den
        # Fenster-Hintergrund des QSS als dunklen Kasten auf den Hero-Verlauf.
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._chips: dict[str, BadgeLabel] = {}
        for key in view.CHIP_ORDER:
            chip = BadgeLabel("", self._hero)
            chip.setObjectName(f"autocueChip_{key}")
            chip.setVisible(False)
            r, c = CHIP_GRID[key]
            grid.addWidget(chip, r, c, Qt.AlignmentFlag.AlignLeft)
            self._chips[key] = chip
        chips = QHBoxLayout()
        chips.setContentsMargins(0, 6, 0, 0)
        chips.setSpacing(0)
        chips.addLayout(grid)
        chips.addStretch(1)
        self._hero.add_left(chips)

        # Inhalt: Filterzeile + Tabelle (in der leeren Ansicht ausgeblendet).
        self._content = QWidget(self)
        content = QVBoxLayout(self._content)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(8)

        # Filterzeile: "Anzeigen:" [Filter (Zahl)] Zusammenfassung ...
        # rechts Zurücknehmen ▾ und Jetzt lernen (wie Finders Menue-Knopf
        # "Listen anzeigen ▾" unter seinem Hero; warum nicht im Hero: siehe
        # Modul-Docstring).
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        self._filter_label = QLabel(t("Anzeigen:"), self._content)
        bar.addWidget(self._filter_label)
        self._filter = QComboBox(self._content)
        self._filter.setObjectName("autocueFilter")
        self._filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for key, _label in rows_mod.FILTERS:
            self._filter.addItem(self._filter_text(key, 0), key)
        self._filter.currentIndexChanged.connect(self._on_filter_changed)
        bar.addWidget(self._filter)
        bar.addSpacing(8)
        self._summary = QLabel("", self._content)
        self._summary.setObjectName("statusLabel")
        self._summary.setTextFormat(Qt.TextFormat.PlainText)
        bar.addWidget(self._summary, 0, Qt.AlignmentFlag.AlignVCenter)
        bar.addStretch(1)
        self._btn_undoBtn = self._make_bar_button("undoBtn", self._open_run_menu)
        bar.addWidget(self._btn_undoBtn)
        self._btn_learnBtn = self._make_bar_button("learnBtn", self._learn)
        self._btn_learnBtn.setVisible(False)
        bar.addWidget(self._btn_learnBtn)
        # "Modell verwenden …" / "Modell bauen …" / "Auto-Cue einrichten …"
        # (Library passt nicht) — page_view.setup bei sichtbarer Tabelle.
        self._btn_setupBtn = self._make_bar_button("setupBtn", self._request_setup)
        self._btn_setupBtn.setVisible(False)
        bar.addWidget(self._btn_setupBtn)
        content.addLayout(bar)

        table = self._table = _AutoCueTable(self._content, min_row_height=self.ROW_HEIGHT)
        table.setColumnCount(10)
        table.setHorizontalHeaderLabels([
            t("Track"), t("Waveform"), t("Genre"), t("Exportiert"), t("Zustand"), t("Cues von"),
            t("Auto-Cue-Status"), t("Cues"), t("Auto-Cue-Lauf"), t("Hinweis"),
        ])
        install_pills(table, [self.COL_GENRE])
        install_badges(table, {self.COL_STATE: None, self.COL_TOOL: None})
        table.setItemDelegateForColumn(self.COL_PROVENANCE, _ProvenanceDelegate(table))
        # Kurzer, fester Inhalt mittig (Waveform, Zeiten, Badges, Zahl), Freitext
        # (Track, Genre-Pills, Hinweis) linksbuendig (Stand 01.12.2026).
        table.set_centered_columns({
            self.COL_WAVE, self.COL_EXPORTED, self.COL_STATE, self.COL_PROVENANCE,
            self.COL_TOOL, self.COL_CUES, self.COL_RUN,
        })
        self._wave_delegate = _WaveDelegate(table)
        table.setItemDelegateForColumn(self.COL_WAVE, self._wave_delegate)
        # Abspielen ueber die Waveform (01.12.2026): Balken statt Zeiger,
        # Klick spielt ab der Stelle.
        table.enable_wave_column(self.COL_WAVE, self._wave_delegate)
        table.wave_clicked.connect(self._play_wave)
        # Die Waveforms kommen Zeile fuer Zeile nach; die Spalte hat eine
        # feste natuerliche Breite (_WaveDelegate.WIDTH) — kein Neuanpassen
        # aller Spalten je Ergebnis.
        table.set_static_width_columns({self.COL_WAVE})
        header = table.horizontalHeader()
        header.setSectionResizeMode(self.COL_TRACK, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 10):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        # Track fuellt den Restplatz, die letzte Spalte (Hinweis) wird
        # gestreckt (AutoRowTable.enable_persistent_widths) — mit gedeckelter
        # natuerlicher Breite (_AutoCueTable), damit Track zuerst Platz hat.
        table.enable_persistent_widths("autocue", self.COLUMN_IDS, legacy_ids=self.LEGACY_COLUMN_IDS)
        # Waveform-Spalte ein-/ausgeblendet (Kopf-Menue): Lesen starten/beenden.
        table.columns_changed.connect(self._request_waveforms)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # Natuerliche Reihenfolge (der juengste Export zuerst, wie der Verlauf
        # der Export-Seite; core/autocue_rows.natural_key) bis zum ersten Klick
        # auf einen Spaltenkopf — der dritte Klick stellt sie wieder her.
        table.enable_click_sort(default_col=None, no_sort_cols={self.COL_WAVE})
        header.sectionClicked.connect(self._on_sorted)
        table.itemSelectionChanged.connect(self._on_selection_changed)
        content.addWidget(table, 1)
        self._layout.addWidget(self._content, 1)

        # Leere Ansicht (Auto-Cue aus bzw. nicht eingerichtet, startet, nicht
        # verfuegbar): Text mittig, darunter "Auto-Cue einrichten …".
        self._emptyBox = QWidget(self)
        empty = QVBoxLayout(self._emptyBox)
        empty.setContentsMargins(0, 0, 0, 0)
        empty.setSpacing(12)
        empty.addStretch(1)
        self._empty = QLabel("", self._emptyBox)
        self._empty.setObjectName("statusLabel")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        self._empty.setTextFormat(Qt.TextFormat.PlainText)
        self._empty.setVisible(False)
        empty.addWidget(self._empty)
        self._btn_setupEmptyBtn = QPushButton("", self._emptyBox)
        self._btn_setupEmptyBtn.setObjectName("setupEmptyBtn")
        self._btn_setupEmptyBtn.clicked.connect(self._request_setup)
        self._btn_setupEmptyBtn.setVisible(False)
        empty.addWidget(self._btn_setupEmptyBtn, 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch(1)
        self._emptyBox.setVisible(False)
        self._layout.addWidget(self._emptyBox, 1)

        self._update_counts()
        self._render()

    def _make_bar_button(self, obj_name: str, callback) -> QPushButton:
        """Normaler Knopf der Filterzeile (wie Finders "Listen anzeigen ▾",
        ohne Icon). Beschriftung setzt _render."""
        button = QPushButton("", self._content)
        button.setObjectName(obj_name)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _filter_text(key: str, count: int) -> str:
        return f"{rows_mod.filter_label(key)} ({count})"

    # ------------------------------------------------------------------
    # Dienst
    # ------------------------------------------------------------------

    def attach_autocue(self, service) -> None:
        """MainWindow._ensure_page: den sitzungsweiten Dienst anhaengen
        (idempotent). Gebundene Methoden als Slots, KEINE Lambdas — PySide
        trennt sie, wenn die Seite abgebaut wird (Sprachwechsel); ein Lambda
        hielte die Seite am Leben."""
        if service is None or service is self._service:
            return
        old = self._service
        if old is not None:
            self._disconnect(old)
        self._service = service
        service.changed.connect(self._on_changed)
        rows_changed = getattr(service, "rows_changed", None)
        if rows_changed is not None:
            rows_changed.connect(self._on_rows)
        track_progress = getattr(service, "track_progress", None)
        if track_progress is not None:
            track_progress.connect(self._on_track_progress)
        waveform_ready = getattr(service, "waveform_ready", None)
        if waveform_ready is not None:
            waveform_ready.connect(self._on_waveform)
        genre_ready = getattr(service, "genre_ready", None)
        if genre_ready is not None:
            genre_ready.connect(self._on_genre)
        rows = getattr(service, "rows", None)
        if callable(rows):
            self._on_rows(rows())
        self._on_changed(service.snapshot())

    def _disconnect(self, service) -> None:
        for name, slot in (("changed", self._on_changed), ("rows_changed", self._on_rows),
                           ("track_progress", self._on_track_progress),
                           ("waveform_ready", self._on_waveform), ("genre_ready", self._on_genre)):
            signal = getattr(service, name, None)
            if signal is None:
                continue
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def refresh(self):
        """Seite gezeigt: frischen Status anfordern (der Dienst drosselt auf
        hoechstens einen pro Minute) und neu zeichnen."""
        service = self._service
        if service is not None:
            try:
                service.request_status("seite")
            except RuntimeError:
                pass
        self._request_waveforms()
        self._render()

    def _is_busy(self) -> bool:
        """Auto-Cue setzt oder nimmt gerade Cues zurueck (Library-Dateien)."""
        service = self._service
        try:
            return bool(service is not None and service.is_writing())
        except RuntimeError:
            return False

    def _loading_target(self):
        return self._table

    # ------------------------------------------------------------------
    # Zeichnen
    # ------------------------------------------------------------------

    def _on_changed(self, snapshot) -> None:
        if isinstance(snapshot, view.Snapshot):
            self._snap = snapshot
            if self._live and not snapshot.busy and snapshot.checked_at != self._live_checked_at:
                # Der erste Status nach dem Lauf ist da: wieder der Zustand.
                self._drop_live_results()
        self._render()

    def _selected_keys(self) -> list[str]:
        """Schluessel der ausgewaehlten SICHTBAREN Zeilen. Strg+A waehlt auch
        die vom Filter ausgeblendeten (Qt selectAll) — die zaehlen nicht:
        "Auswahl: Cues setzen" meint nur, was man sieht."""
        table = self._table
        keys: list[str] = []
        for index in table.selectionModel().selectedRows():
            r = index.row()
            if table.isRowHidden(r):
                continue
            key = table.row_key(r)
            if isinstance(key, str):
                keys.append(key)
        return keys

    def _selected_ready_paths(self) -> list[str]:
        keys = self._selected_keys()
        return rows_mod.ready_paths(self._rows, keys) if keys else []

    def _render(self) -> None:
        """Alles aus page_view: leere Ansicht oder Tabelle, Statuszeile mit
        Ton, Chips, Knoepfe, Lern-Knopf, Lauf-Zustand, Lade-Overlay."""
        snap = self._snap
        keys = self._selected_keys()
        selected = rows_mod.ready_count(self._rows, keys) if keys else 0
        pv = view.page_view(snap, selected_ready=selected)
        self._view = pv

        self._content.setVisible(pv.show_table)
        self._emptyBox.setVisible(not pv.show_table)
        self._empty.setVisible(not pv.show_table)
        self._empty.setText(pv.empty_text)
        for button, wanted in ((self._btn_setupEmptyBtn, not pv.show_table),
                               (self._btn_setupBtn, pv.show_table)):
            if pv.setup is not None and wanted:
                self._apply_button(button, pv.setup)
                button.setVisible(True)
            else:
                button.setVisible(False)

        busy = bool(pv.busy_kind)
        self._apply_run_state(pv, busy)

        # Statuszeile: in der leeren Ansicht sagt es die Mitte (kein doppelter
        # Satz); nach Stop bleibt "Wird gestoppt..." bis zum Laufende.
        if not (busy and getattr(self, "_stop_shown", False)):
            self._status.setText(pv.status_text if pv.show_table else "")
        color = TONE_COLORS.get(pv.tone) if pv.show_table else None
        css = f"color: {color};" if color else ""
        if self._status.styleSheet() != css:
            self._status.setStyleSheet(css)
        self._status.setProperty("autocueTone", pv.tone)

        chips = {chip.key or view.CHIP_ORDER[i]: chip for i, chip in enumerate(pv.chips)
                 if i < len(view.CHIP_ORDER)}
        for key, label in self._chips.items():
            chip = chips.get(key)
            if chip is None:
                label.setVisible(False)
                continue
            self._set_chip(label, chip)
            label.setVisible(True)

        self._apply_button(self._btn_checkBtn, pv.check)
        self._apply_button(self._btn_execBtn, pv.write)
        self._reserve_write_width()
        self._apply_button(self._btn_undoBtn, pv.undo, label=f"{pv.undo.label} {MENU_ARROW}")
        self._apply_button(self._btn_stopBtn, pv.stop,
                           enabled=pv.stop.enabled and not self._stop_requested)
        learn = self._btn_learnBtn
        if pv.learn is None:
            learn.setVisible(False)
        else:
            self._apply_button(learn, pv.learn)
            learn.setVisible(True)

        want_overlay = pv.show_table and not snap.has_status and not self._rows
        if want_overlay and not self._is_loading():
            self._start_loading(t("Auto-Cue prüft …"))
        elif not want_overlay and self._is_loading():
            self._stop_loading()

    def _reserve_write_width(self) -> None:
        """"Cues setzen" ist immer so breit wie sein laengster Text
        ("Auswahl: Cues setzen (n)", n = alle bereiten: mehr kann keine
        Auswahl haben). Sonst wurde der Knopf beim Anklicken einer bereiten
        Zeile breiter, der Untertitel brach bei ~1400 px um, und Filterzeile
        + Tabelle rutschten 14 px — der zweite Klick eines Doppelklicks traf
        dann eine andere Zeile, nichts spielte (Review 29.11.2026). Gemessen
        nur, wenn sich Schrift, Sprache oder die Stellenzahl von n aendern
        (also nach einem Status, nie durch einen Klick in die Tabelle)."""
        button = self._btn_execBtn
        button.ensurePolished()
        ready = self._snap.ready
        n = max(9, ready if isinstance(ready, int) else 0)
        n = int("9" * len(str(n)))   # nur die Stellenzahl zaehlt
        longest = t("Auswahl: Cues setzen ({n})").format(n=n)
        key = (button.font().toString(), longest)
        if key == self._write_width_key:
            return
        self._write_width_key = key
        current = button.text()
        button.setText(longest)
        need = button.sizeHint().width()
        button.setText(current)
        if button.minimumWidth() != need:
            button.setMinimumWidth(need)

    def showEvent(self, event):
        # Schrift aus den Einstellungen geaendert, waehrend eine andere Seite
        # offen war: den Platz fuer "Cues setzen" neu messen.
        super().showEvent(event)
        self._reserve_write_width()

    @staticmethod
    def _set_chip(label: BadgeLabel, chip: view.Chip) -> None:
        """Chip nur neu stylen, wenn sich Text oder Variante aendern —
        _render laeuft bei jedem Fortschritts-Tick und jeder Auswahl."""
        if label.property("chipText") != chip.text or label.property("chipVariant") != chip.variant:
            label.set_badge(chip.text, chip.variant)
            label.setProperty("chipText", chip.text)
            label.setProperty("chipVariant", chip.variant)
        label.setToolTip(chip.tooltip)

    @staticmethod
    def _apply_button(button, spec: view.Button, *, label: str | None = None,
                      enabled: bool | None = None) -> None:
        text = spec.label if label is None else label
        if button.text() != text:
            button.setText(text)
        button.setEnabled(bool(spec.enabled if enabled is None else enabled))
        button.setToolTip(spec.tooltip or "")

    def _apply_run_state(self, pv: view.PageView, busy: bool) -> None:
        """Lauf-Uebergaenge wie in den anderen Modulen: Start -> Leiste
        unbestimmt + Kennzahl, Ticks -> Stand, Ende -> gruen (bzw. gelb nach
        Fehler oder Stop)."""
        bar = self._progress
        if busy and not self._was_busy:
            self._was_busy = True
            self._stop_requested = False
            if self._live:
                self._drop_live_results()
            self._live_checked_at = self._snap.checked_at
            self._progress_reset(bar)
        if busy and pv.progress is not None:
            current, total = pv.progress
            if total > 0:
                if bar.maximum() != total:
                    bar.setMaximum(total)
                if bar.value() != current:
                    bar.setValue(current)
        if not busy and self._was_busy:
            self._was_busy = False
            success = self._snap.error is None and not self._stop_requested
            self._stop_requested = False
            self._progress_done(bar, success=success)

    # ------------------------------------------------------------------
    # Tabelle
    # ------------------------------------------------------------------

    def _on_rows(self, rows) -> None:
        """Neue Zeilen vom Dienst: neu befuellen, Sortierung, Filter, Auswahl
        und Scroll-Position bleiben."""
        rows = tuple(r for r in (rows or ()) if isinstance(r, rows_mod.Row))
        if rows == self._rows and self._table.rowCount() == len(rows):
            self._request_waveforms()
            self._render()
            return
        table = self._table
        selected = set(self._selected_keys())
        scroll = table.verticalScrollBar().value()
        self._rows = rows
        self._by_key = {row.key: row for row in rows}
        # Waveforms von Zeilen, die es nicht mehr gibt, nicht ewig behalten.
        self._waves = {k: v for k, v in self._waves.items() if k in self._by_key}
        self._file_genres = {k: v for k, v in self._file_genres.items() if k in self._by_key}
        self._filling = True
        table.setUpdatesEnabled(False)
        try:
            table.setRowCount(0)
            table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                self._fill_row(index, row)
            table.reapply_sort()
            self._apply_filter()
            self._restore_selection(selected)
        finally:
            table.setUpdatesEnabled(True)
            self._filling = False
        table.verticalScrollBar().setValue(scroll)
        table._rehover()
        self._update_counts()
        self._stop_loading()
        self._request_waveforms()
        self._render()

    def _fill_row(self, index: int, row: rows_mod.Row) -> None:
        table = self._table
        track = _sort_item(row.name, (row.name.casefold(), row.key))
        track.setToolTip(row.path)
        table.setItem(index, self.COL_TRACK, track)
        table.set_row_key(index, row.key)

        table.setItem(index, self.COL_WAVE, self._wave_item(row))

        table.setItem(index, self.COL_GENRE, self._genre_item(row))

        exported = _sort_item(rows_mod.display_time(row.exported_at), rows_mod.sort_time(row.exported_at))
        if row.overwritten:
            exported.setToolTip(t("Überschrieben"))
        table.setItem(index, self.COL_EXPORTED, exported)

        table.setItem(index, self.COL_STATE, self._state_item(row))

        label, variant = rows_mod.provenance_badge(row.provenance)
        table.setItem(index, self.COL_PROVENANCE, _badge_item(label, variant, label.casefold()))

        label, variant = rows_mod.tool_badge(row.tool_status)
        table.setItem(index, self.COL_TOOL, _badge_item(label, variant, label.casefold()))

        cues = _sort_item(str(row.cues), float(row.cues))
        table.setItem(index, self.COL_CUES, cues)

        run = _sort_item(rows_mod.display_time(row.tool_written_at), rows_mod.sort_time(row.tool_written_at))
        run.setToolTip(_run_tooltip(row))
        table.setItem(index, self.COL_RUN, run)

        # Hinweis: aus den Feldern des Status gebaut, in der Sprache der
        # Oberflaeche (rows_mod.note_text, t() beim Zeichnen) — autocues
        # deutscher Text nur, wo die Felder nichts sagen; leer, wenn er nur
        # den Zustand wiederholen wuerde. Hinweise "last 32"/Raster des
        # Setz-Laufs stehen davor; der Tooltip sagt beim Raster, dass es nur
        # ein Hinweis aus dem Audio ist.
        text = rows_mod.note_text(row)
        message = QTableWidgetItem(text)
        message.setToolTip(rows_mod.note_tooltip(row))
        table.setItem(index, self.COL_MESSAGE, message)

    def _state_item(self, row: rows_mod.Row) -> SortKeyItem:
        """Zustand — im (gerade gelaufenen) Lauf das Ergebnis des Tracks."""
        live = self._live.get(row.key)
        if live is not None:
            label, variant = rows_mod.live_badge(live)
        else:
            label, variant = rows_mod.state_badge(row.state)
        return _badge_item(label, variant, rows_mod.state_rank(row.state))

    def _drop_live_results(self) -> None:
        """Live-Ergebnisse vergessen und die Spalte "Zustand" wieder aus den
        Zeilen zeichnen (Sortierung bleibt: der Sortierschluessel ist der
        Zustand, nicht das Live-Ergebnis)."""
        self._live.clear()
        table = self._table
        for r in range(table.rowCount()):
            row = self._row_at(r)
            if row is not None:
                table.setItem(r, self.COL_STATE, self._state_item(row))

    def _restore_selection(self, keys: set[str]) -> None:
        table = self._table
        if not keys:
            table.clearSelection()
            return
        model = table.model()
        last = table.columnCount() - 1
        selection = QItemSelection()
        for r in range(table.rowCount()):
            if table.row_key(r) in keys and not table.isRowHidden(r):
                selection.select(model.index(r, 0), model.index(r, last))
        table.selectionModel().select(
            selection,
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
        )

    def _current_filter(self) -> str:
        key = self._filter.currentData()
        return key if isinstance(key, str) else rows_mod.FILTER_ALL

    def _apply_filter(self) -> None:
        table = self._table
        key = self._current_filter()
        for r in range(table.rowCount()):
            row = self._by_key.get(table.row_key(r))
            table.setRowHidden(r, row is not None and not rows_mod.matches(row, key))

    def _update_counts(self) -> None:
        counts = rows_mod.filter_counts(self._rows)
        for i in range(self._filter.count()):
            key = self._filter.itemData(i)
            self._filter.setItemText(i, self._filter_text(key, counts.get(key, 0)))
        self._summary.setText(rows_mod.summary_text(self._rows))

    def _on_filter_changed(self, _index: int) -> None:
        self._apply_filter()
        self._table.clearSelection()
        self._render()

    def _on_sorted(self, _col: int) -> None:
        # Nach dem Umsortieren (AutoRowTable, vor diesem Slot verbunden) gilt
        # der Filter weiter fuer dieselben Tracks: setRowHidden haengt an der
        # Zeilennummer, sortItems verschiebt nur die Zellen.
        self._apply_filter()

    def _on_selection_changed(self) -> None:
        if not self._filling:
            self._render()

    # ------------------------------------------------------------------
    # Waveform-Spalte (30.11.2026)
    # ------------------------------------------------------------------

    @staticmethod
    def _wave_readable(row: rows_mod.Row) -> bool:
        """Hat die Zeile eine Datei, deren Serato-Tags gelesen werden (MP3)?"""
        return bool(row.exists and row.path.lower().endswith(".mp3"))

    def _wave_item(self, row: rows_mod.Row) -> QTableWidgetItem:
        data = self._waves.get(row.key)
        if data is None:
            cached = getattr(self._service, "waveform", None)
            if callable(cached):
                try:
                    data = cached(row.key)
                except RuntimeError:
                    data = None
                if data is not None:
                    self._waves[row.key] = data
        item = QTableWidgetItem()
        item.setData(WAVE_ROLE, data)
        item.setToolTip(wave_tooltip(data, self._wave_readable(row)))
        return item

    def _genre_item(self, row: rows_mod.Row) -> SortKeyItem:
        """Spalte "Genre": das Genre der Datei ("Techno Peak"), bei Zeilen
        ohne aufgezeichneten Tag aus dem Lesen fuer die Waveform bzw. — ohne
        sichtbare Waveform-Spalte — aus dem Lesen nur des Tags
        (rows_mod.display_genre, 04.12.2026)."""
        data = self._waves.get(row.key)
        tag = getattr(data, "genre", None) or self._file_genres.get(row.key)
        text = rows_mod.display_genre(row, tag)
        return _sort_item(text, text.casefold())

    def _refresh_genre(self, r: int, row: rows_mod.Row) -> None:
        """Die Genre-Zelle der Ansichts-Zeile r nur ersetzen, wenn sich ihr
        Text aendert (Spaltenbreite folgt dem Inhalt). Ist nach Genre
        sortiert, wird gebuendelt neu sortiert (_resort_by_genre) — sonst
        stuende die Zeile an der alten Stelle (AutoRowTable sortiert nur
        auf Wunsch)."""
        genre = self._genre_item(row)
        old_genre = self._table.item(r, self.COL_GENRE)
        if old_genre is not None and old_genre.text() == genre.text():
            return
        self._table.setItem(r, self.COL_GENRE, genre)
        if self._table.sort_column() == self.COL_GENRE and not self._genre_resort.isActive():
            self._genre_resort.start()

    def _resort_by_genre(self) -> None:
        """Einmal neu sortieren, nachdem Genres nachgekommen sind. Die Auswahl
        wandert mit ihren Zeilen (sortItems), der Filter haengt an der
        Zeilennummer und wird neu angewandt."""
        table = self._table
        if table.sort_column() != self.COL_GENRE:
            return
        table.reapply_sort()
        self._apply_filter()
        table._rehover()

    def _on_genre(self, key: str, genre) -> None:
        """Der Dienst hat nur den Genre-Tag einer Zeile gelesen (Waveform-
        Spalte ausgeblendet, Gegenpruefung 04.12.2026). Der Dienst
        meldet nach jedem Status alle Sammelordner-Zeilen erneut: ein
        unveraendertes Genre endet hier, VOR der linearen Suche nach der
        Zeile (row_for_key) — sonst O(n^2) im GUI-Thread (Gegenpruefung
        04.12.2026: 1,5 s fuer 2000 Zeilen)."""
        genre = genre if isinstance(genre, str) and genre else None
        if self._file_genres.get(key) == genre:
            return   # unveraendert (auch: weiter kein Tag)
        self._file_genres[key] = genre
        r = self._table.row_for_key(key)
        row = self._by_key.get(key)
        if r < 0 or row is None:
            return
        self._refresh_genre(r, row)

    def _on_waveform(self, key: str, data) -> None:
        """Der Dienst hat die Waveform einer Zeile gelesen."""
        old = self._waves.get(key)
        if (data is not None and data.status == waves_mod.STATUS_LOCKED and old is not None
                and old.status in (waves_mod.STATUS_OK, waves_mod.STATUS_NO_WAVEFORM)):
            return   # gerade gesperrt: das schon Gezeigte bleibt stehen
        self._waves[key] = data
        r = self._table.row_for_key(key)
        row = self._by_key.get(key)
        if r < 0 or row is None:
            return
        item = self._table.item(r, self.COL_WAVE)
        if item is None:
            return
        item.setData(WAVE_ROLE, data)
        item.setToolTip(wave_tooltip(data, self._wave_readable(row)))
        # Genre-Tag aus demselben Lesen.
        self._refresh_genre(r, row)
        # Steht die Maus gerade auf dieser Zelle: Balken/Zeiger nach den neuen
        # Daten (z.B. Waveform jetzt da oder Datei inzwischen weg).
        self._table._rehover()

    def _request_waveforms(self) -> None:
        """Waveforms beim Dienst anfordern — nur solange die Spalte sichtbar
        ist: die gezeigten Zeilen in Ansichts-Reihenfolge zuerst. Ist sie
        ausgeblendet, keine Waveform, nur die Genre-Tags (request_genres)."""
        service = self._service
        request = getattr(service, "request_waveforms", None)
        if not callable(request):
            return
        table = self._table
        try:
            shown = [table.row_key(r) for r in range(table.rowCount()) if not table.isRowHidden(r)]
            if table.isColumnHidden(self.COL_WAVE):
                stop = getattr(service, "stop_waveforms", None)
                if callable(stop):
                    stop()
                # Ohne Waveform: nur den Genre-Tag der Zeilen in Sammelordnern
                # (Gegenpruefung 04.12.2026; der Dienst waehlt aus).
                genres = getattr(service, "request_genres", None)
                if callable(genres):
                    genres(shown)
                return
            request(shown)
        except RuntimeError:
            pass

    def _on_track_progress(self, path: str, status: str) -> None:
        """Ein Track des laufenden Laufs ist fertig: sein Ergebnis in die
        Spalte "Zustand" (bis nach dem Lauf der naechste Status da ist)."""
        key = rows_mod.row_key(path)
        self._live[key] = str(status)
        r = self._table.row_for_key(key)
        row = self._by_key.get(key)
        if r < 0 or row is None:
            return
        self._table.setItem(r, self.COL_STATE, self._state_item(row))

    def _row_at(self, view_row: int) -> rows_mod.Row | None:
        return self._by_key.get(self._table.row_key(view_row))

    # ------------------------------------------------------------------
    # Abspielen ueber die Waveform (01.12.2026)
    # ------------------------------------------------------------------

    def attach_preview_player(self, player) -> None:
        """MainWindow._ensure_page: den eingebauten Player anhaengen, damit
        der Positionsbalken weiss, was wo spielt (idempotent; gebundene
        Methode als Slot wie bei attach_autocue). Abgespielt wird ueber die
        Modul-API preview_player.preview_file."""
        if player is None or player is self._player:
            return
        old = self._player
        if old is not None:
            try:
                old.position_changed.disconnect(self._on_play_position)
            except (RuntimeError, TypeError):
                pass
        self._player = player
        player.position_changed.connect(self._on_play_position)
        try:
            self._on_play_position(player.current_path(), player.position_fraction())
        except RuntimeError:
            pass

    def _on_play_position(self, path: str, fraction: float) -> None:
        """Position des Players: den gruenen Balken setzen. Neu gezeichnet
        werden nur die betroffenen Zellen, und nur, wenn sich die Pixelspalte
        aendert (kein Zugriff auf Dateien, kein Anpassen der Spalten)."""
        key = rows_mod.row_key(path) if path and fraction >= 0 else None
        new = (key, float(fraction)) if key is not None else None
        delegate = self._wave_delegate
        old = delegate.playhead()
        if new == old:
            return
        table = self._table
        delegate.set_playhead(new)
        old_row = table.row_for_key(old[0]) if old is not None else -1
        new_row = old_row if (new is not None and old is not None and new[0] == old[0]) else (
            table.row_for_key(new[0]) if new is not None else -1)
        if old_row >= 0 and old_row == new_row:
            cell = table.visualRect(table.model().index(new_row, self.COL_WAVE))
            rect = delegate.wave_rect(cell)
            if delegate.x_for(rect, old[1]) == delegate.x_for(rect, new[1]):
                return   # dieselbe Pixelspalte: nichts neu zu zeichnen
        table.update_wave_cell(old_row)
        if new_row != old_row:
            table.update_wave_cell(new_row)

    def _preview_queue(self):
        """Weiter/Zurueck im Player: die sichtbaren Zeilen mit Datei in
        Ansichts-Reihenfolge (der Player fragt bei Weiter/Zurueck neu)."""
        table = self._table
        queue: list[str] = []
        for r in range(table.rowCount()):
            if table.isRowHidden(r):
                continue
            row = self._by_key.get(table.row_key(r))
            if row is not None and row.exists:
                queue.append(row.path)
        return queue

    def _play_wave(self, key, fraction: float) -> None:
        """Klick in die Waveform: im eingebauten Player ab dem Anteil
        abspielen (laeuft der Track schon, springt der Player nur). Waehrend
        eines Setz-/Zuruecknehm-Laufs nicht (PREVIEW_DURING_RUN): die Datei
        waere sonst gesperrt. Ohne Player nur eine Logzeile — die Library-Datei
        wird nie im Systemprogramm geoeffnet."""
        row = self._by_key.get(key)
        if row is None:
            return
        path = row.path
        name = os.path.basename(path)
        busy = not self.PREVIEW_DURING_RUN and self._is_busy()
        if busy or preview_player.is_locked(path):
            if busy or preview_player.runs_block_preview():
                self._log_alert(t("Vorhören erst nach dem Lauf möglich — die Datei wäre sonst gesperrt: {name}").format(
                    name=name))
            return
        if not os.path.isfile(path):
            self._log_alert(t("Datei nicht gefunden: {path}").format(path=path))
            return
        # Am Track-Ende gibt der Player die Library-Datei frei (ein autocue-
        # Lauf von der Befehlszeile holt sie sich nicht ueber claim_files).
        if preview_player.preview_file(path, self._preview_queue, start=fraction, release_at_end=True):
            return
        self._log_alert(t("Abspielen nicht möglich – der eingebaute Player ist nicht verfügbar: {name}").format(
            name=name))

    # ------------------------------------------------------------------
    # Knoepfe
    # ------------------------------------------------------------------

    def _check(self) -> None:
        if self._service is not None:
            self._service.retry()

    def _write(self) -> None:
        """Cues setzen: nur die ausgewaehlten bereiten Tracks — ohne solche
        Auswahl alle bereiten."""
        if self._service is None:
            return
        paths = self._selected_ready_paths()
        self._service.write_now(paths or None)

    def _stop(self) -> None:
        """Stop (auch ueber die Player-Leiste: MainWindow klickt diesen
        Knopf): autocue haelt nach dem aktuellen Track an."""
        service = self._service
        if service is None or not self._snap.busy:
            return
        service.cancel_job()
        self._stop_requested = True
        self._show_stopping()
        self._render()

    def _learn(self) -> None:
        if self._service is not None:
            self._service.start_learning()

    def _request_setup(self) -> None:
        """Klick auf den Einstieg: die Einrichtung im Schritt aus page_view."""
        pv = self._view
        if pv is None or pv.setup is None:
            return
        self.autocue_setup_requested.emit(pv.setup_step)

    def _open_run_menu(self) -> None:
        """Klick auf "Zurücknehmen ▾": Menue der Laeufe unter dem Knopf."""
        if self._service is None:
            return
        menu = self._build_run_menu()
        button = self._btn_undoBtn
        pos = button.mapToGlobal(QPoint(0, button.height()))
        try:
            action = self._exec_menu(menu, pos)
            run_id = action.data() if action is not None else None
        finally:
            menu.deleteLater()
        if isinstance(run_id, str) and run_id:
            self._on_undo_chosen(run_id)

    def _build_run_menu(self) -> QMenu:
        """Laeufe, juengster zuerst; der juengste mit zuruecknehmbaren Tracks
        fett als Vorauswahl, Laeufe ohne solche grau."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        choices = rows_mod.run_choices(self._snap.runs)
        if not choices:
            empty = menu.addAction(t("Keine Läufe zum Zurücknehmen"))
            empty.setEnabled(False)
            return menu
        for choice in choices:
            action = menu.addAction(choice.label)
            action.setData(choice.run_id)
            action.setEnabled(choice.enabled)
            action.setToolTip(choice.tooltip)
            if choice.is_default:
                font = action.font()
                font.setBold(True)
                action.setFont(font)
                menu.setDefaultAction(action)
        return menu

    def _exec_menu(self, menu: QMenu, pos: QPoint):
        """Test-Naht (auf der Instanz ersetzbar): Menue zeigen, gewaehlte Aktion."""
        return menu.exec(pos)

    def _on_undo_chosen(self, run_id: str) -> None:
        """Lauf gewaehlt: gegen den AKTUELLEN Stand pruefen (das Menue kann
        laenger offen gewesen sein), nachfragen, dann zuruecknehmen."""
        service = self._service
        if service is None:
            return
        choice = next((c for c in rows_mod.run_choices(self._snap.runs) if c.run_id == run_id), None)
        if choice is None or not choice.enabled:
            return
        if self._confirm_undo(choice):
            service.undo_run(run_id)

    def _confirm_undo(self, choice: rows_mod.RunChoice) -> bool:
        """Rueckfrage vor dem Zuruecknehmen. Eigene, uebersetzte Knoepfe;
        Standard und Escape = Abbrechen. Sagt dazu, dass die Tracks danach
        NIE wieder Auto-Cues bekommen (autocue: schon_bearbeitet, MusicAutomate
        gibt nie --erneut) — wer zuruecknimmt, um neu zu setzen, verloere die
        Auto-Cues sonst ohne Warnung (Review 29.11.2026)."""
        when = choice.when
        never_again = t("Diese Tracks bekommen danach keine Auto-Cues mehr.")
        if when is None:
            text = t("Die Auto-Cues aus dem Lauf {run} zurücknehmen? Tracks, die du in Serato schon geändert hast, bleiben so.").format(
                run=choice.run_id)
        elif choice.undoable == 1:
            text = t("Die Auto-Cues von 1 Track aus dem Lauf vom {date} um {time} zurücknehmen? Hast du ihn in Serato schon geändert, bleibt er so.").format(
                date=view.format_date(when), time=view.format_time(when))
            never_again = t("Der Track bekommt danach keine Auto-Cues mehr.")
        else:
            text = t("Die Auto-Cues von {n} Tracks aus dem Lauf vom {date} um {time} zurücknehmen? Tracks, die du in Serato schon geändert hast, bleiben so.").format(
                n=choice.undoable, date=view.format_date(when), time=view.format_time(when))
        text = f"{text} {never_again}"
        msg = QMessageBox(self)
        msg.setWindowTitle(t("Auto-Cues zurücknehmen"))
        msg.setText(text)
        msg.setIcon(QMessageBox.Icon.Question)
        undo_btn = msg.addButton(t("Zurücknehmen"), QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = msg.addButton(t("Abbrechen"), QMessageBox.ButtonRole.RejectRole)
        msg.setDefaultButton(cancel_btn)
        msg.setEscapeButton(cancel_btn)
        msg.exec()
        return msg.clickedButton() is undo_btn
