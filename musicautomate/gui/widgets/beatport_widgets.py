"""
beatport_widgets.py — Qt-Bausteine fuer das Beatport-Redesign, die kein
Stylesheet liefern kann. Ohne diese Widgets bleibt vom Prototyp nur die
Farbwelt; die eigentlichen Beatport-Muster stecken hier:

    HeroHeader      Seitenkopf: Eyebrow · Titel · Untertitel | Kennzahl · Status ·
                    4px-Fortschrittsleiste | Aktionen (Play / Stop)
    PlayButton      runder Gruen-Verlauf-Button mit Glyph (play / check / square)
                    + Text rechts — Ersatz fuer startBtn / execBtn / stopBtn
    RunProgressBar  QProgressBar, der setValue/setMaximum als Signal meldet
                    (fuettert Hero-Kennzahl und Player-Leiste)
    BadgeDelegate   Tabellenzelle als Uppercase-Badge (statt "✔ ja" / "✘ nein")
    PillDelegate    Tabellenzelle als Pill-Tag (Genre)
    PlaylistTiles   Cover-Kacheln mit Rangnummer statt Playlist-Zeilen
    PlayerBar       Player-artige Leiste unten: Lauf, Fortschritt, Status, Stop

Farben = Beatport-Theme (styles.py). Schrift kommt ueber das App-Stylesheet
(Aeonik / Fallbacks); hier werden nur Gewicht und Groesse relativ zur
Widget-Schrift veraendert — die Schriftgroessen-Einstellungen greifen weiter.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import (
    QBrush, QColor, QCursor, QFont, QFontMetrics, QLinearGradient, QPainter,
    QPainterPath, QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QLabel, QLayout, QListView,
    QListWidget, QListWidgetItem, QProgressBar, QPushButton, QSizePolicy,
    QStyle, QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget,
)

from musicautomate.core.i18n import t

GREEN = "#01ff95"
TEAL = "#00d4d8"
INK = "#0e0e10"

# Eyebrow (Modulgruppe) ueber dem Seitentitel — Keys = BasePage.MODULE_NAME.
# base_page reicht die Werte durch t(), damit sie uebersetzt werden.
MODULE_EYEBROWS = {
    "Genre": "Verarbeitung",
    "Cover": "Verarbeitung",
    "MP3Gain": "Verarbeitung",
    "Export": "Export",
    "Auto-Cue": "Export",
    "Download": "Spotify",
    "Finder": "Spotify",
    "Watcher": "Spotify",
    "Settings": "System",
}

# Badge-Varianten: (Hintergrund, Schrift, Rahmen). Alpha 0-255.
BADGE_VARIANTS: dict[str, tuple[QColor, QColor, QColor]] = {
    "ok":      (QColor(1, 255, 149, 31),  QColor(GREEN),     QColor(1, 255, 149, 89)),
    "neu":     (QColor(GREEN),             QColor(INK),       QColor(GREEN)),
    "warn":    (QColor(255, 207, 92, 31),  QColor("#ffcf5c"), QColor(255, 207, 92, 89)),
    "bad":     (QColor(255, 92, 92, 31),   QColor("#ff5c5c"), QColor(255, 92, 92, 89)),
    "orange":  (QColor(240, 136, 62, 31),  QColor("#f0883e"), QColor(240, 136, 62, 89)),
    "neutral": (QColor("#1f1f1f"),         QColor("#8c8c8c"), QColor("#333333")),
    # Tuerkis: Genre-Vorschlag — offen wie "warn", aber mit Ergebnis.
    "teal":    (QColor(0, 212, 216, 31),   QColor(TEAL),      QColor(0, 212, 216, 89)),
    "overlay": (QColor(14, 14, 16, 190),   QColor("#ffffff"), QColor(255, 255, 255, 40)),
}

# Zell-Text -> (Badge-Label, Variante). Fallback fuer unbekannte Texte:
# "✔ …" = ok, "✘ …" = bad, sonst neutral mit dem Text selbst.
COVER_STATUS_BADGES = {
    "✔ Cover vorhanden": ("Cover OK", "ok"),
    "✔ OK": ("OK", "ok"),
    "✔ Eingebettet": ("Eingebettet", "neu"),
    "✘ Kein Cover": ("Kein Cover", "neutral"),
    "✘ Nicht gefunden": ("Nicht gefunden", "bad"),
    "✔ Cover present": ("Cover OK", "ok"),
    "✔ Embedded": ("Embedded", "neu"),
    "✘ No cover": ("No cover", "neutral"),
    "✘ Not found": ("Not found", "bad"),
}
EXPORT_DIR_BADGES = {
    "✔ ja": ("Vorhanden", "ok"), "✘ nein": ("Fehlt", "bad"),
    "✔ yes": ("Exists", "ok"), "✘ no": ("Missing", "bad"),
}
EXPORT_NEW_BADGES = {
    "✔ ja": ("Neu", "neu"), "✘ nein (überschreibt)": ("Konflikt", "bad"),
    "✔ yes": ("New", "neu"), "✘ no (overwrites)": ("Conflict", "bad"),
}
# Verlauf der Export-Seite (widgets/export_history_view): was der Export mit
# dem Ziel gemacht hat.
EXPORT_HISTORY_BADGES = {
    "Neu": ("Neu", "ok"), "Überschrieben": ("Überschrieben", "warn"),
    "New": ("New", "ok"), "Overwritten": ("Overwritten", "warn"),
}
GENRE_SOURCE_BADGES = {
    # Zellentexte der Genre-Page (GenrePage.source_cell_text): gruen = von
    # MusicAutomate bestaetigt (Marker), gelb = kam mit der Datei, rot = fehlt,
    # tuerkis = Vorschlaege der Abstimmung (noch offen).
    "vorbelegt": ("Vorbelegt", "warn"), "—": ("fehlt", "bad"),
    "manual": ("Manual", "ok"), "Last.fm": ("Last.fm", "ok"), "Spotify": ("Spotify", "ok"),
    "Abgestimmt": ("Abgestimmt", "ok"), "Vorschlag": ("Vorschlag", "teal"),
    # Sicherheitsnetz: alte Anzeige-Werte und Roh-Quellen aus GenreResult.source,
    # falls eine Stelle sie ungemappt durchreicht.
    "vorhanden": ("Vorbelegt", "warn"), "present": ("Vorbelegt", "warn"),
    "existing": ("Vorbelegt", "warn"), "unverified": ("Vorbelegt", "warn"),
    "lastfm": ("Last.fm", "ok"), "spotify_artist": ("Spotify", "ok"),
    "beatport+library": ("Abgestimmt", "ok"), "beatport+spotify": ("Abgestimmt", "ok"),
    "beatport+library+spotify": ("Abgestimmt", "ok"), "suggest": ("Vorschlag", "teal"),
    "none": ("fehlt", "bad"),
}
MP3GAIN_STATUS_BADGES = {
    "Ausstehend": ("Ausstehend", "neutral"), "Bereits analysiert": ("Analysiert", "warn"),
    "OK": ("OK", "ok"), "Keine Änderung": ("Unverändert", "neutral"),
    "Pending": ("Pending", "neutral"), "Already analyzed": ("Analyzed", "warn"),
    "No change": ("Unchanged", "neutral"),
}
MATCH_BADGES = {"✔": ("Match", "ok"), "✘": ("Kein Match", "bad")}

BADGE_VARIANT_ROLE = Qt.ItemDataRole.UserRole + 141   # explizite Variante pro Item
BADGE_LABEL_ROLE = Qt.ItemDataRole.UserRole + 142     # explizites Label pro Item
PILL_COLOR_ROLE = Qt.ItemDataRole.UserRole + 143      # Schriftfarbe einer Pill pro Item ("#rrggbb")


# ----------------------------------------------------------------------
# Mal-Helfer
# ----------------------------------------------------------------------

def _scaled_font(base: QFont, factor: float, bold: bool = False, spacing: float | None = None) -> QFont:
    """Widget-Schrift skaliert — QSS setzt font-size in px (pixelSize), Qt-Fonts
    ohne QSS in pt; beides abfangen, damit die Groessen-Einstellung greift."""
    f = QFont(base)
    if f.pixelSize() > 0:
        f.setPixelSize(max(9, round(f.pixelSize() * factor)))
    else:
        f.setPointSizeF(max(7.0, f.pointSizeF() * factor))
    f.setBold(bold)
    if spacing is not None:
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, spacing)
    return f


def _css_color(c: QColor) -> str:
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alpha()})"


def _badge_font(base: QFont) -> QFont:
    return _scaled_font(base, 0.8, bold=True, spacing=108)


def _badge_size(font: QFont, label: str) -> QSize:
    fm = QFontMetrics(font)
    return QSize(fm.horizontalAdvance(label.upper()) + 14, fm.height() + 6)


def _fit_badge(font: QFont, label: str, max_w: float) -> tuple[QFont, str, QSize]:
    """Badge fuer eine FESTE Breite (Kachel-Cover): passt das Label nicht,
    erst die Sperrung zuruecknehmen, dann die Schrift schrittweise verkleinern,
    zuletzt kuerzen. Gibt (Schrift, Label, Groesse) zurueck.

    Die Kachel ist TILE_W breit, die Badge-Schrift waechst aber mit der
    Schriftgroesse aus den Einstellungen: bei 17 px war "NICHT VERFÜGBAR"
    151 px breit, Platz sind 134 px — das Badge ragte links aus dem Cover und
    3 px aus dem Item-Rect, sein Rahmen fehlte nach dem naechsten Teil-Repaint
    (14.11.2026). Passende Labels bleiben unveraendert."""
    size = _badge_size(font, label)
    if size.width() <= max_w:
        return font, label, size
    f = QFont(font)
    f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100)
    size = _badge_size(f, label)
    while size.width() > max_w:
        if f.pixelSize() > 0:
            if f.pixelSize() <= 9:
                break
            f.setPixelSize(f.pixelSize() - 1)
        else:
            if f.pointSizeF() <= 6.0:
                break
            f.setPointSizeF(f.pointSizeF() - 0.5)
        size = _badge_size(f, label)
    if size.width() > max_w:
        label = QFontMetrics(f).elidedText(
            label.upper(), Qt.TextElideMode.ElideRight, max(0, int(max_w) - 14))
        size = _badge_size(f, label)
    return f, label, size


def _paint_badge(p: QPainter, rect: QRectF, font: QFont, label: str, variant: str):
    bg, fg, bd = BADGE_VARIANTS.get(variant, BADGE_VARIANTS["neutral"])
    path = QPainterPath()
    path.addRoundedRect(rect, 3, 3)
    p.fillPath(path, bg)
    p.setPen(QPen(bd, 1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)
    p.setFont(font)
    p.setPen(fg)
    p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), label.upper())


def _paint_pill(p: QPainter, x: float, cy: float, font: QFont, text: str,
                max_w: float | None = None, muted: bool = False,
                color: str | None = None) -> float:
    """Pill-Tag (Genre / Remixer). Gibt die gezeichnete Breite zurueck.
    color: Schriftfarbe statt Weiss (PILL_COLOR_ROLE — gedimmte Zeilen)."""
    fm = QFontMetrics(font)
    if max_w is not None:
        text = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(max_w - 20))
    w = fm.horizontalAdvance(text) + 20
    h = fm.height() + 6
    rect = QRectF(x, cy - h / 2, w, h)
    path = QPainterPath()
    path.addRoundedRect(rect, h / 2, h / 2)
    pen = QPen(QColor("#3a3a3a" if muted else "#333333"), 1)
    if muted:
        pen.setStyle(Qt.PenStyle.DashLine)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)
    p.setFont(font)
    p.setPen(QColor(color) if color else QColor("#8c8c8c" if muted else "#ffffff"))
    p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)
    return w


def classify_badge(text: str, mapping: dict | None = None) -> tuple[str, str]:
    """Zell-Text -> (Label, Variante). Leerer Text -> ("", "")."""
    raw = (text or "").strip()
    if not raw:
        return "", ""
    if mapping and raw in mapping:
        label, variant = mapping[raw]
        return t(label), variant   # Badge-Label laeuft durch die Uebersetzung (EN-UI)
    if raw.startswith("\u2714"):
        rest = raw[1:].strip()
        return (rest or "OK"), "ok"
    if raw.startswith("\u2718"):
        rest = raw[1:].strip()
        return (rest or "Fehler"), "bad"
    return raw, "neutral"


# ----------------------------------------------------------------------
# Delegates: Badges + Pills in QTableWidget-Zellen
# ----------------------------------------------------------------------

class BadgeDelegate(QStyledItemDelegate):
    """Malt die Zelle als Uppercase-Badge. Der Item-Text bleibt unangetastet
    (Sortierung, Tests, Logs sehen weiter "✔ ja"); nur die Darstellung
    aendert sich. Variante/Label pro Item optional ueber BADGE_*_ROLE."""

    def __init__(self, parent=None, mapping: dict | None = None):
        super().__init__(parent)
        self._mapping = mapping or {}

    def _resolve(self, index) -> tuple[str, str]:
        label = index.data(BADGE_LABEL_ROLE)
        variant = index.data(BADGE_VARIANT_ROLE)
        if label and variant:
            return str(label), str(variant)
        auto_label, auto_variant = classify_badge(str(index.data(Qt.ItemDataRole.DisplayRole) or ""), self._mapping)
        return str(label or auto_label), str(variant or auto_variant)

    def _badge_layout(self, option: QStyleOptionViewItem, index):
        """(Schrift, Label, Rechteck) des Badges, wie paint() es zeichnet;
        None ohne Label. Mittig in der Zelle (Stand 01.12.2026: Status-Spalten
        zentriert statt fest 10 px vom linken Rand). Ist die Zelle schmaler
        als das Badge (vom Nutzer schmal gezogen), wird es mit _fit_badge
        eingepasst — Sperrung weg, Schrift kleiner, zuletzt mit "…" gekuerzt
        — statt in die Nachbarzelle zu laufen (01.12.2026: bis zu
        24 px Ueberlauf, Textzellen kuerzen sauber)."""
        label, _variant = self._resolve(index)
        if not label:
            return None
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        cell = option.rect
        font, label, size = _fit_badge(_badge_font(opt.font), label, max(0, cell.width() - 4))
        w = min(size.width(), cell.width())
        x = cell.x() + (cell.width() - w) / 2
        return font, label, QRectF(x, cell.center().y() - size.height() / 2 + 0.5, w, size.height())

    def badge_rect(self, option: QStyleOptionViewItem, index) -> QRectF | None:
        """Wo paint() das Badge zeichnet (siehe _badge_layout). None ohne Label."""
        layout = self._badge_layout(option, index)
        return None if layout is None else layout[2]

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        layout = self._badge_layout(option, index)
        if layout is None:
            return
        font, label, rect = layout
        _label, variant = self._resolve(index)
        painter.save()
        # Letzte Sicherung, falls selbst die kleinste Schrift nicht passt:
        # nie ueber die eigene Zelle hinaus malen.
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        _paint_badge(painter, rect, font, label, variant)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        label, _ = self._resolve(index)
        base = super().sizeHint(option, index)
        if not label:
            return base
        size = _badge_size(_badge_font(option.font), label)
        return QSize(size.width() + 24, max(base.height(), size.height() + 10))


class PillDelegate(QStyledItemDelegate):
    """Malt die Zelle als Pill-Tag (Genre). '?' / leer = gestrichelte, gedimmte
    Pill. Editieren (Genre-Page: Klick = umbenennen) bleibt moeglich."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "").strip()
        if not text:
            return
        muted = text in ("?", "—", "-")
        font = _scaled_font(opt.font, 0.92, bold=True)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        color = index.data(PILL_COLOR_ROLE)
        _paint_pill(painter, option.rect.x() + 10, option.rect.center().y() + 0.5, font,
                    text, max_w=option.rect.width() - 16, muted=muted,
                    color=color if isinstance(color, str) and color else None)
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        base = super().sizeHint(option, index)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        fm = QFontMetrics(_scaled_font(option.font, 0.92, bold=True))
        return QSize(fm.horizontalAdvance(text) + 44, max(base.height(), fm.height() + 16))


def install_badges(table, columns: dict[int, dict | None]):
    """table.setItemDelegateForColumn fuer jede Spalte: {spalte: mapping}."""
    for col, mapping in columns.items():
        table.setItemDelegateForColumn(col, BadgeDelegate(table, mapping))


def install_pills(table, columns):
    for col in columns:
        table.setItemDelegateForColumn(col, PillDelegate(table))


# ----------------------------------------------------------------------
# PlayButton — runder Beatport-Play-Button
# ----------------------------------------------------------------------

class PlayButton(QPushButton):
    """Kreis (Gruen-Verlauf, dunkles Glyph) + Text rechts. variant="ghost" =
    Kreis nur als Haarlinie (Stop). Voll selbst gezeichnet, damit kein QSS
    dazwischenfunkt; clicked/setEnabled/setText wie bei jedem QPushButton."""

    DIAM = 44
    GAP = 12

    def __init__(self, text: str = "", glyph: str = "play", variant: str = "primary", parent=None):
        super().__init__(text, parent)
        self._glyph = glyph
        self._variant = variant
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        # Globale QPushButton-/#startBtn-Regeln (Rahmen, Padding, Verlauf) aushebeln.
        self.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0px; min-height: 0px; }")

    def setText(self, text: str):
        super().setText(text)
        self.updateGeometry()

    def _text_font(self) -> QFont:
        return _scaled_font(self.font(), 1.0, bold=True)

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self._text_font())
        w = self.DIAM + (self.GAP + fm.horizontalAdvance(self.text()) + 4 if self.text() else 0)
        return QSize(w, self.DIAM)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        enabled = self.isEnabled()
        hover = self._hover and enabled
        p.setOpacity(1.0 if enabled else 0.35)
        d = self.DIAM
        circle = QRectF(0.5, (self.height() - d) / 2 + 0.5, d - 1, d - 1)
        if self._variant == "primary":
            grad = QLinearGradient(circle.topLeft(), circle.bottomRight())
            grad.setColorAt(0.0, QColor("#33ffaa" if hover else GREEN))
            grad.setColorAt(1.0, QColor("#2fe3e6" if hover else TEAL))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(grad))
            p.drawEllipse(circle)
            glyph_color = QColor(INK)
            text_color = QColor("#ffffff")
        else:
            p.setPen(QPen(QColor("#ffffff" if hover else "#333333"), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(circle)
            glyph_color = QColor("#ffffff" if hover else "#b3b3b3")
            text_color = glyph_color
        cx, cy = circle.center().x(), circle.center().y()
        if self._glyph == "check":
            pen = QPen(glyph_color, 3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(cx - 8, cy + 0.5), QPointF(cx - 2.5, cy + 6), QPointF(cx + 9, cy - 6)]))
        elif self._glyph == "square":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glyph_color)
            p.drawRoundedRect(QRectF(cx - 7, cy - 7, 14, 14), 2, 2)
        else:  # play
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glyph_color)
            p.drawPolygon(QPolygonF([QPointF(cx - 6, cy - 9), QPointF(cx + 10, cy), QPointF(cx - 6, cy + 9)]))
        if self.text():
            p.setFont(self._text_font())
            p.setPen(text_color)
            p.drawText(QRectF(d + self.GAP, 0, self.width() - d - self.GAP, self.height()),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text())
        p.end()


# ----------------------------------------------------------------------
# RunProgressBar + HeroHeader
# ----------------------------------------------------------------------

class RunProgressBar(QProgressBar):
    """QProgressBar, der jede Wertaenderung meldet — Pages rufen weiterhin
    self._progress.setMaximum()/setValue(); Hero-Kennzahl und Player-Leiste
    haengen am Signal."""
    changed = Signal(int, int)   # current, maximum (0 = indeterminate)

    def setValue(self, value: int):
        super().setValue(value)
        self.changed.emit(self.value(), self.maximum())

    def setMaximum(self, maximum: int):
        super().setMaximum(maximum)
        self.changed.emit(self.value(), self.maximum())


class HeroHeader(QWidget):
    """Seitenkopf im Beatport-Look (#pageHero, Verlauf aus dem QSS).

    Links: Eyebrow (Modulgruppe) · Titel · Untertitel · optional weitere Zeilen
    (add_left, z.B. Playlist-URL). Rechts: Kennzahl (stat) · Statuszeile
    (statusLabel, adoptierbar) · 4px-Fortschrittsleiste. Ganz rechts: Aktionen
    (PlayButtons). Pages muessen nichts wissen — BasePage verdrahtet alles."""

    def __init__(self, title: str = "", subtitle: str = "", eyebrow: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("pageHero")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 18)
        outer.setSpacing(24)

        # Alle Kinder bekommen self SOFORT als Parent: ein elternloses QWidget
        # wird durch setVisible(True) zum echten Top-Level-Fenster, bis
        # addWidget() es umhaengt — das Eyebrow-Label blitzte so beim ersten
        # Oeffnen jeder Page als Mini-Fenster auf (Bug 19.09.2026). addWidget
        # parentet zudem erst, wenn das Layout selbst an einem Widget haengt.
        self._left = QVBoxLayout()
        self._left.setSpacing(6)
        self.eyebrow = QLabel(eyebrow.upper(), self)
        self.eyebrow.setObjectName("heroEyebrow")
        self.eyebrow.setVisible(bool(eyebrow))
        self.title = QLabel(title, self)
        self.title.setObjectName("pageTitle")
        self.subtitle = QLabel(subtitle, self)
        self.subtitle.setObjectName("subtitle")
        self.subtitle.setWordWrap(True)
        self.subtitle.setVisible(bool(subtitle))
        for w in (self.eyebrow, self.title, self.subtitle):
            self._left.addWidget(w)
        outer.addLayout(self._left, 1)

        self._right = QVBoxLayout()
        self._right.setSpacing(4)
        self.stat = QLabel("", self)
        self.stat.setObjectName("heroStat")
        self.stat.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        # Erst waehrend eines Laufs sichtbar — ein leeres, sichtbares Label nahm
        # sonst 24px ein und schob die Statuszeile unter die Button-Mitte.
        self.stat.setVisible(False)
        self.status = QLabel("", self)
        self.status.setObjectName("statusLabel")
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.progress = RunProgressBar(self)
        self.progress.setObjectName("heroProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.setMinimumWidth(180)
        self.progress.setVisible(False)
        self._right.addStretch()
        self._right.addWidget(self.stat, 0, Qt.AlignmentFlag.AlignRight)
        self._right.addWidget(self.status, 0, Qt.AlignmentFlag.AlignRight)
        self._right.addWidget(self.progress)
        self._right.addStretch()
        outer.addLayout(self._right)

        self.actions = QHBoxLayout()
        self.actions.setSpacing(18)
        outer.addLayout(self.actions)

    # -- API fuer BasePage ------------------------------------------------
    def set_title(self, title: str, subtitle: str = "", eyebrow: str | None = None):
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.subtitle.setVisible(bool(subtitle))
        if eyebrow is not None:
            self.eyebrow.setText(eyebrow.upper())
            self.eyebrow.setVisible(bool(eyebrow))

    def add_left(self, item):
        """Zusaetzliche Zeile unter dem Untertitel (Widget oder Layout)."""
        if isinstance(item, QLayout):
            self._left.addLayout(item)
        else:
            self._left.addWidget(item)

    def add_action(self, widget: QWidget):
        self.actions.addWidget(widget)

    def set_status_label(self, label: QLabel):
        """Die Page-eigene Statuszeile (self._status) in den Hero uebernehmen.

        Umbruch auf feste Spaltenbreite (280-480px) und Platz fuer ZWEI Zeilen:
        Ein umbrechendes QLabel in verschachtelten Layouts bekommt sonst nur
        die Hoehe EINER Zeile (heightForWidth wird nicht durchgereicht) und
        die zweite Zeile ist abgeschnitten — 'Fertig: 9/10' ohne 'Genres
        erkannt' (Review 06.09.2026). Ohne Layout-Alignment-Flag, damit das
        Label die Spaltenbreite bekommt statt auf 88px zu schrumpfen."""
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        label.setWordWrap(True)
        label.setMinimumWidth(280)
        label.setMaximumWidth(480)
        label.setMinimumHeight(label.fontMetrics().lineSpacing() * 2 + 2)
        label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        idx = self._right.indexOf(self.status)
        self.status.setVisible(False)
        self._right.removeWidget(self.status)
        self._right.insertWidget(idx, label)
        self.status = label

    def set_state(self, state: str, current: int = 0, total: int = 0, text: str | None = None):
        """state: idle | running | done | stopped. Waehrend eines Laufs zeigt der
        Hero die grosse Kennzahl ('3 / 10'); danach traegt allein die Statuszeile
        der Page das Ergebnis ('Fertig: 9/10 ...') \u2014 Kennzahl UND Statuszeile
        zugleich waren ein doppelter Zaehler (Review 06.09.2026). text
        ueberschreibt die Kennzahl explizit."""
        if text is None:
            if state == "running":
                text = f"{current} / {total}" if total > 0 else "\u2026"
            else:
                text = ""
        self.stat.setText(text)
        self.stat.setVisible(bool(text))
        self.progress.setVisible(state != "idle")

    def set_status_visible(self, visible: bool):
        """Statuszeile (Page-Label) ein-/ausblenden \u2014 BasePage blendet sie
        waehrend eines Laufs aus, wenn sie nur den Zaehler wiederholt."""
        self.status.setVisible(visible)


# ----------------------------------------------------------------------
# PlayerBar — Leiste unten
# ----------------------------------------------------------------------

class BadgeLabel(QLabel):
    """QLabel als Badge (fuer Widgets ausserhalb von Tabellen)."""

    def set_badge(self, text: str, variant: str = "neutral"):
        bg, fg, bd = BADGE_VARIANTS.get(variant, BADGE_VARIANTS["neutral"])
        self.setText(text.upper())
        self.setStyleSheet(
            f"QLabel {{ background: {_css_color(bg)}; color: {_css_color(fg)}; "
            f"border: 1px solid {_css_color(bd)}; border-radius: 3px; padding: 2px 7px; "
            f"font-size: 10px; font-weight: 700; letter-spacing: 1px; }}"
        )


class PlayerBar(QWidget):
    """Player-artige Leiste unter dem Log: Titel (Status der laufenden Page) ·
    Modul · Fortschritt cur/total · Zustands-Badge · Stop.

    MainWindow verbindet page.run_changed -> on_run (mit stoppable-Flag der
    meldenden Page) und stop_requested -> Stop-Button der LAUFENDEN Page."""
    stop_requested = Signal()
    # Ein Lauf hat begonnen (True) bzw. es laeuft keiner mehr (False) —
    # MainWindow verteilt danach den Platz unten neu (der Vorhoer-Player
    # nimmt den Platz dieser Leiste mit, solange kein Lauf aktiv ist).
    running_changed = Signal(bool)

    STATE_BADGES = {
        "running": ("Läuft", "ok"), "done": ("Fertig", "neu"),
        "stopped": ("Gestoppt", "warn"), "idle": ("Bereit", "neutral"),
    }

    def _state_badge(self, state: str) -> tuple[str, str]:
        """(uebersetztes Label, Variante) fuer einen Lauf-Zustand."""
        label, variant = self.STATE_BADGES.get(state, self.STATE_BADGES["idle"])
        return t(label), variant

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("playerBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(64)
        self._state = "idle"
        self._running = False
        self._module = ""
        self._title_full = ""
        row = QHBoxLayout(self)
        row.setContentsMargins(20, 0, 20, 0)
        row.setSpacing(16)

        # Textblock (Titel + Modul): flexibel statt fix 320px — lange Statustexte
        # werden elidiert (Tooltip traegt den vollen Text) statt hart abgeschnitten.
        text = QVBoxLayout()
        text.setSpacing(2)
        text.setContentsMargins(0, 0, 0, 0)
        self._title = QLabel("")
        self._title.setObjectName("playerTitle")
        self._sub = QLabel("MusicAutomate")
        self._sub.setObjectName("playerSub")
        text.addWidget(self._title)
        text.addWidget(self._sub)
        holder = QWidget()
        holder.setObjectName("playerText")  # QSS: transparent — sonst dunkles Rechteck
        holder.setLayout(text)
        holder.setMinimumWidth(220)
        holder.setMaximumWidth(560)
        holder.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(holder, 2)

        self._left = QLabel("0")
        self._left.setObjectName("playerTime")
        self._left.setMinimumWidth(36)
        self._left.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._bar = QProgressBar()
        self._bar.setObjectName("playerProgress")
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(4)
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._right = QLabel("—")
        self._right.setObjectName("playerTime")
        self._right.setMinimumWidth(36)
        row.addWidget(self._left, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._bar, 3)
        row.addWidget(self._right, 0, Qt.AlignmentFlag.AlignVCenter)

        # Badge zentriert und in Eigenhoehe — ohne Alignment streckte das Layout
        # das Label auf die volle Leistenhoehe (64px gruener Block).
        self._badge = BadgeLabel()
        self._badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        row.addWidget(self._badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self._stop = QPushButton()
        self._stop.setObjectName("playerStop")
        self._stop.setFixedSize(34, 34)
        self._stop.setEnabled(False)
        self._stop.clicked.connect(self.stop_requested.emit)
        try:
            from musicautomate.gui.icons import get_icon
            self._stop.setIcon(get_icon("square", "#b3b3b3", 14))
            self._stop.setIconSize(QSize(14, 14))
        except Exception:
            self._stop.setText("■")
        row.addWidget(self._stop, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_idle()

    # -- Darstellung -------------------------------------------------------
    def _set_title(self, text: str):
        self._title_full = text or ""
        self._title.setToolTip(self._title_full if len(self._title_full) > 40 else "")
        self._elide_title()

    def _elide_title(self):
        width = max(60, self._title.width() - 4)
        fm = self._title.fontMetrics()
        self._title.setText(fm.elidedText(self._title_full, Qt.TextElideMode.ElideRight, width))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide_title()

    def retranslate(self):
        """Nach Sprachwechsel: Badge/Tooltip/Idle-Titel neu uebersetzen (die
        Pages werden neu gebaut und melden sich dann in der neuen Sprache)."""
        self._stop.setToolTip(t("Lauf stoppen"))
        self._badge.set_badge(*self._state_badge(self._state))
        if self._state == "idle":
            self._set_title(t("Kein Lauf aktiv"))

    def is_running(self) -> bool:
        """Zeigt die Leiste gerade einen laufenden Lauf?"""
        return self._running

    def _note_running(self) -> None:
        running = self._state == "running"
        if running != self._running:
            self._running = running
            self.running_changed.emit(running)

    def set_idle(self, text: str | None = None, sub: str = "MusicAutomate"):
        self._state = "idle"
        self._module = ""
        self._set_title(t("Kein Lauf aktiv") if text is None else text)
        self._sub.setText(sub)
        self._sub.setStyleSheet("")
        self._left.setText("0")
        self._right.setText("—")
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._badge.set_badge(*self._state_badge("idle"))
        self._stop.setEnabled(False)
        self._stop.setToolTip(t("Lauf stoppen"))
        self._note_running()

    def on_run(self, module: str, status: str, current: int, total: int, state: str,
               stoppable: bool = True):
        """Slot fuer BasePage.run_changed(module, status_text, current, total, state).
        stoppable: hat die meldende Page einen Stop-Button? (Export z.B. nicht —
        dann bleibt Stop hier aus statt ins Leere zu klicken.)"""
        self._state = state
        self._module = module
        self._set_title(status or module)
        try:
            from musicautomate.gui.widgets.log_panel import MODULE_COLORS
            color = MODULE_COLORS.get(module, "#8c8c8c")
        except Exception:
            color = "#8c8c8c"
        self._sub.setText(module)
        self._sub.setStyleSheet(f"color: {color}; font-weight: 700;")
        if total > 0:
            self._bar.setRange(0, total)
            self._bar.setValue(max(0, min(current, total)))
            self._left.setText(str(max(0, min(current, total))))
            self._right.setText(str(total))
        elif state == "running":
            self._bar.setRange(0, 0)          # indeterminate
            self._left.setText("…")
            self._right.setText("—")
        else:
            self._bar.setRange(0, 100)
            self._bar.setValue(100 if state == "done" else 0)
            # Kein Lauf mehr und kein Zaehler (idle, z.B. Export-Pruefung ohne
            # anschliessenden Export — oder done/stopped eines Laufs, der vor
            # dem ersten Tick endete): weder den Zaehler des vorigen Laufs
            # noch das "…" des laufenden Zustands neben dem Badge stehen lassen.
            self._left.setText("0")
            self._right.setText("—")
        self._badge.set_badge(*self._state_badge(state))
        self._stop.setEnabled(state == "running" and stoppable)
        self._note_running()


# ----------------------------------------------------------------------
# PlaylistTiles — Cover-Kacheln mit Rangnummer
# ----------------------------------------------------------------------

TILE_W = 150
# Innenrand fuer den Hover-/Auswahl-Halo. Der Halo muss INNERHALB von option.rect
# liegen: Qt repaintet bei Auswahl/Hover nur das Item-Rect (am Viewport-Rand ist
# ohnehin kein Platz) -- alles ausserhalb wird abgeschnitten (Bug 09.10.2026).
# Gitter = Item-Box + 4 px => 2*TILE_PAD + 4 = 16 (Tests erwarten TILE_W + 16).
TILE_PAD = 6

TITLE_ROLE = Qt.ItemDataRole.UserRole + 151
ARTIST_ROLE = Qt.ItemDataRole.UserRole + 152
REMIXER_ROLE = Qt.ItemDataRole.UserRole + 153
LENGTH_ROLE = Qt.ItemDataRole.UserRole + 154
RANK_ROLE = Qt.ItemDataRole.UserRole + 155
COVER_ROLE = Qt.ItemDataRole.UserRole + 156
TRACK_ID_ROLE = Qt.ItemDataRole.UserRole + 157
# Lauf-Zustand der Kachel (set_track_state): "" = unberuehrt, sonst einer der
# Schluessel in TRACK_STATES. Ersetzt die Maus-Auswahl: die Kacheln sind
# nicht anklickbar, der Lauf "waehlt" sie selbst an (09.10.2026).
STATE_ROLE = Qt.ItemDataRole.UserRole + 158
# Listen-Markierung (set_track_marks, nur der Extended Finder, 01.12.2026):
# Badge-Text, solange die Kachel kein Lauf-Badge traegt, und der Tooltip-Text
# der Markierung. BASE_TOOLTIP_ROLE haelt den urspruenglichen Tooltip
# ("Artist - Titel"), an den der Markierungs-Text als eigene Zeile kommt.
MARK_BADGE_ROLE = Qt.ItemDataRole.UserRole + 159
MARK_TOOLTIP_ROLE = Qt.ItemDataRole.UserRole + 160
BASE_TOOLTIP_ROLE = Qt.ItemDataRole.UserRole + 161

# Zustand -> (Fuellung, Rand, Randbreite, Cover gedimmt). Die Fuellung legt
# sich als Halo hinter die ganze Kachel ("farblich hinterlegt"), der Rand
# macht den Zustand auch auf dunklen Covern lesbar.
#   active: wird gerade verarbeitet (weisser Rand = "angewaehlt")
#   done:   fertig (Beatport-Gruen)
#   warn:   unvollstaendig / beschaedigt / abgebrochen (gelb)
#   bad:    kein Ersatz / nicht verfuegbar (rot)
#   skip:   uebersprungen, z.B. schon in der Library (grau, Cover gedimmt)
TRACK_STATES: dict[str, tuple[QColor, QColor, float, bool]] = {
    "active": (QColor(255, 255, 255, 26), QColor(255, 255, 255, 230), 2.0, False),
    "done":   (QColor(1, 255, 149, 46),   QColor(1, 255, 149, 220),   1.5, False),
    "warn":   (QColor(255, 207, 92, 40),  QColor(255, 207, 92, 210),  1.5, False),
    "bad":    (QColor(255, 92, 92, 40),   QColor(255, 92, 92, 210),   1.5, False),
    "skip":   (QColor(140, 140, 140, 22), QColor(140, 140, 140, 120), 1.0, True),
}
# Zustand -> Badge-Variante (fuer das Label unten rechts auf dem Cover).
STATE_BADGE_VARIANTS = {
    "active": "overlay", "done": "neu", "warn": "warn", "bad": "bad", "skip": "neutral",
}
# Zustaende, die die Verarbeitung abgeschlossen haben. set_track_state(...,
# override=False) laesst sie stehen (Sicherheitsnetz "Entfernt" der Seiten).
TERMINAL_STATES = frozenset({"done", "warn", "bad", "skip"})
# Badge-Variante der Listen-Markierung (Skip-/Fund-Liste im Extended Finder).
MARK_BADGE_VARIANT = "overlay"


def tile_badge(index) -> tuple[str, str]:
    """(Label, Variante) des Badges unten rechts auf der Kachel: das Lauf-
    Badge (BADGE_LABEL_ROLE) hat Vorrang, sonst die Listen-Markierung
    (MARK_BADGE_ROLE), sonst ("", "")."""
    badge = str(index.data(BADGE_LABEL_ROLE) or "")
    if badge:
        return badge, str(index.data(BADGE_VARIANT_ROLE) or "overlay")
    mark = str(index.data(MARK_BADGE_ROLE) or "")
    if mark:
        return mark, MARK_BADGE_VARIANT
    return "", ""


def tile_text_height(font: QFont) -> int:
    """Hoehe des Textblocks unter dem Cover (Titel · Artist · Pill/Laenge) —
    DIESELBE Formel wie _TileDelegate.paint, damit Kachel und Gitter mit der
    Schriftgroesse wachsen (Einstellungen > Schriftgroessen) statt ab ~17px in
    die naechste Kachelreihe zu laufen."""
    fm_t = QFontMetrics(_scaled_font(font, 1.0, bold=True))
    fm_a = QFontMetrics(_scaled_font(font, 0.92))
    fm_p = QFontMetrics(_scaled_font(font, 0.85, bold=True))
    return 8 + fm_t.height() + 1 + fm_a.height() + 5 + (fm_p.height() + 6) + 4


class _TileDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        return QSize(TILE_W + 2 * TILE_PAD, TILE_W + tile_text_height(option.font) + 2 * TILE_PAD)

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index):
        r = option.rect
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # Kein Auswahl-/Hover-Halo mehr: die Kacheln sind nicht anklickbar
        # (NoSelection). Stattdessen zeichnet der LAUF-Zustand den Halo —
        # weiss waehrend der Verarbeitung, gruen/gelb/rot/grau danach.
        state = str(index.data(STATE_ROLE) or "")
        style = TRACK_STATES.get(state)
        dim = False
        if style is not None:
            fill, border, width, dim = style
            # Halo = Item-Box in sizeHint-Groesse, halbe Randbreite eingerueckt,
            # damit der Rand auf Pixelmitte liegt und nicht halb wegfaellt. Das
            # ist genau das Item-Rect (visualRect), das Qt bei update(index)
            # repaintet — also nie darueber hinaus, solange _sync_grid das
            # Gitter >= sizeHint haelt. BEWUSST NICHT an option.rect klammern:
            # QListView::paintEvent kuerzt option.rect bei LeftToRight-Flow auf
            # max(Viewport, Inhalt) - 2*spacing — bei EINER Kachelreihe und
            # einem Viewport niedriger als Reihe + 2*spacing (gescrollt oder
            # nicht) fehlten so bis zu 20 px, und der Rand lief mitten durch
            # die Pill-/Laengenzeile (Bug 13.10.2026, tests/test_beatport_widgets.py).
            hint = self.sizeHint(option, index)
            box = QRectF(r.x(), r.y(), hint.width(), hint.height())
            halo = QPainterPath()
            inset = width / 2
            halo.addRoundedRect(box.adjusted(inset, inset, -inset, -inset), 10, 10)
            p.fillPath(halo, fill)
            p.setPen(QPen(border, width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(halo)

        x0 = r.x() + TILE_PAD
        cover = QRectF(x0, r.y() + TILE_PAD, TILE_W, TILE_W)
        clip = QPainterPath()
        clip.addRoundedRect(cover, 6, 6)
        pix = index.data(COVER_ROLE)
        p.save()
        if dim:
            p.setOpacity(0.45)  # uebersprungen: Cover zuruecknehmen
        p.setClipPath(clip)
        if isinstance(pix, QPixmap) and not pix.isNull():
            # pix ist quadratisch zugeschnitten und dpr-skaliert (_on_cover_loaded)
            # — so wird nichts gequetscht und HiDPI bleibt scharf.
            p.drawPixmap(cover.toRect(), pix)
        else:
            p.fillRect(cover, QColor("#1a1a1a"))
        p.restore()
        p.setPen(QPen(QColor("#2b2b2b"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(clip)

        rank = str(index.data(RANK_ROLE) or "")
        if rank:
            rf = _scaled_font(option.font, 1.85, bold=True, spacing=96)
            p.setFont(rf)
            rr = QRectF(cover.x() + 9, cover.y() + 5, 80, 34)
            p.setPen(QColor(0, 0, 0, 180))
            p.drawText(rr.translated(0, 1.5), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop), rank)
            p.setPen(QColor("#ffffff"))
            p.drawText(rr, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop), rank)

        badge, variant = tile_badge(index)
        if badge:
            # Auf die Cover-Breite (minus 8 px Rand je Seite) einpassen.
            bf, badge, bs = _fit_badge(_badge_font(option.font), badge, cover.width() - 16)
            br = QRectF(cover.right() - 8 - bs.width(), cover.bottom() - 8 - bs.height(), bs.width(), bs.height())
            _paint_badge(p, br, bf, badge, variant)

        y = cover.bottom() + 8
        tf = _scaled_font(option.font, 1.0, bold=True)
        fm = QFontMetrics(tf)
        p.setFont(tf)
        p.setPen(QColor("#ffffff"))
        title = str(index.data(TITLE_ROLE) or "")
        p.drawText(QRectF(x0, y, TILE_W, fm.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   fm.elidedText(title, Qt.TextElideMode.ElideRight, TILE_W))
        y += fm.height() + 1
        af = _scaled_font(option.font, 0.92)
        afm = QFontMetrics(af)
        p.setFont(af)
        p.setPen(QColor("#b3b3b3"))
        artist = str(index.data(ARTIST_ROLE) or "")
        p.drawText(QRectF(x0, y, TILE_W, afm.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   afm.elidedText(artist, Qt.TextElideMode.ElideRight, TILE_W))
        y += afm.height() + 5
        pf = _scaled_font(option.font, 0.85, bold=True)
        length = str(index.data(LENGTH_ROLE) or "")
        lfm = QFontMetrics(pf)
        len_w = lfm.horizontalAdvance(length) + 6 if length else 0
        remixer = str(index.data(REMIXER_ROLE) or "")
        cy = y + (lfm.height() + 6) / 2
        _paint_pill(p, x0, cy, pf, remixer or "Original Mix", max_w=TILE_W - len_w, muted=not remixer)
        if length:
            p.setFont(pf)
            p.setPen(QColor("#8c8c8c"))
            p.drawText(QRectF(x0, y, TILE_W, lfm.height() + 6),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), length)
        p.restore()


class PlaylistTiles(QListWidget):
    """Cover-Kacheln statt Playlist-Zeilen. Gleiche Fuell-API wie PlaylistTable
    (set_tracks / clear_tracks / shutdown_pool); zusaetzlich set_track_badge()
    fuer Lauf-Ergebnisse (Geladen / Kein Match / Länger / In Library …) und
    set_track_state() fuer den Lauf-Zustand (Halo + Badge, s. TRACK_STATES).

    Nicht anklickbar (NoSelection, kein Fokus): die Kacheln werden vom LAUF
    "angewaehlt" — set_track_state("active") hebt die gerade verarbeitete
    Kachel hervor und scrollt sie in den sichtbaren Bereich; danach bleibt
    sie farblich hinterlegt (gruen = fertig usw.), statt zu verschwinden.

    track_clicks=True (nur Extended Finder, 01.12.2026): Links-/Rechtsklick
    auf eine Kachel mit Spotify-ID sendet track_clicked(ID, globale Maus-
    position) — weiterhin ohne Auswahl und Fokus; was der Klick bewirkt,
    entscheidet die Seite. set_track_marks() markiert Kacheln (Badge, solange
    kein Lauf-Badge da ist, Tooltip-Zeile, Hand-Zeiger). Ohne track_clicks
    (Downloader) bleibt alles wie zuvor.

    Cover und Badges werden ueber den LISTENINDEX zugeordnet, nicht ueber die
    Track-ID: Spotify-Playlists duerfen denselben Track mehrfach enthalten und
    lokale Dateien haben gar keine ID — ueber die ID landeten dann alle
    Dubletten auf der letzten Kachel (Review 06.09.2026)."""

    # Klick auf eine Kachel (nur mit track_clicks=True): Track-ID, globale
    # Mausposition (fuer ein Menue an der Maus).
    track_clicked = Signal(str, QPoint)

    def __init__(self, parent=None, track_clicks: bool = False):
        super().__init__(parent)
        from musicautomate.gui.widgets.playlist_table import (
            _CoverFetchRunnable, _CoverSignals, retire_cover_pool,
        )
        self.track_clicks = bool(track_clicks)
        # Track-ID -> (Badge, Tooltip) der Listen-Markierung (set_track_marks).
        self._marks: dict[str, tuple[str, str]] = {}
        self._runnable_cls = _CoverFetchRunnable
        self._retire_pool = retire_cover_pool
        self.setObjectName("playlistTiles")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setMovement(QListView.Movement.Static)
        self.setWrapping(True)
        # Spacing wirkt mit Gitter (setGridSize) NICHT auf die Kachel-
        # Geometrie (die kommt aus Gitter +4 px und TILE_PAD), wohl aber auf
        # scrollToItem/EnsureVisible (12 px Rand um die aktive Kachel) und den
        # Scrollbar-Einzelschritt. ACHTUNG: QListView::paintEvent zieht es bei
        # einer Reihe im niedrigen Panel von option.rect ab (bis 20 px zu
        # kurz, Bug 13.10.2026) — der Delegate darf sich deshalb nie an der
        # option.rect-Hoehe orientieren (_TileDelegate.paint, sizeHint-Box).
        self.setSpacing(12)
        self.setUniformItemSizes(True)
        # Nicht anklickbar: keine Maus-/Tastatur-Auswahl, kein Fokusrahmen.
        # Den "angewaehlten" Zustand setzt ausschliesslich der Lauf
        # (set_track_state) — Hover-Halo entfaellt damit ebenfalls.
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_TileDelegate(self))
        if self.track_clicks:
            # Hand-Zeiger ueber markierten Kacheln braucht Move-Events ohne
            # gedrueckte Taste (_update_hover_cursor).
            self.viewport().setMouseTracking(True)

        self._items: list[QListWidgetItem] = []
        self._indices_by_id: dict[str, list[int]] = {}
        self._cover_cache: dict[str, QPixmap] = {}
        self._inflight: set[str] = set()
        self._subscribers: dict[str, list[int]] = {}
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(6)
        self._signals = _CoverSignals()
        self._signals.loaded.connect(self._on_cover_loaded)
        self._sync_grid()

    # -- Groesse folgt der Schrift ------------------------------------------
    def _sync_grid(self):
        """Gitter (aus der aktuellen Schrift) + Mindesthoehe (halbe Kachel,
        Rest scrollt) ableiten — Gegenstueck zu AutoRowTable._sync_row_height."""
        tile_h = TILE_W + tile_text_height(self.font())
        self.setGridSize(QSize(TILE_W + 2 * TILE_PAD + 4, tile_h + 2 * TILE_PAD + 4))
        # Untergrenze = eine HALBE Kachel, nicht eine ganze Reihe: die Reihe
        # (~247 px) passte in kleinen Fenstern nicht mehr neben das untere
        # Panel des Finders — der Splitter konnte das Minimum nicht halten,
        # die Kacheln ragten unten aus ihrem Container (abgeschnitten,
        # Scrollbar-Ende unsichtbar, letzte Reihe nie erreichbar). Halbe
        # Kachel: die Cover-Oberkante bleibt erkennbar, der Rest scrollt.
        # Fontunabhaengig und OHNE Spacing-Zuschlag: bei der Mindestfenster-
        # groesse (1100x750) bleiben dem Finder-Splitter nur ~200 px
        # (Bug + Review 22.09.2026, tests/test_playlist_splitter_layout.py).
        self.setMinimumHeight(TILE_W // 2)
        self.doItemsLayout()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._sync_grid()

    # -- API (kompatibel zu PlaylistTable) --------------------------------
    def clear_tracks(self):
        self.clear()
        self._items.clear()
        self._indices_by_id.clear()
        self._subscribers.clear()
        self._marks = {}

    def set_tracks(self, tracks: list[dict]):
        self.clear_tracks()
        needed_urls: set[str] = set()
        for i, track in enumerate(tracks):
            item = self._make_item(track, i)
            self.addItem(item)
            self._items.append(item)
            track_id = str(item.data(TRACK_ID_ROLE) or "")
            if track_id:
                self._indices_by_id.setdefault(track_id, []).append(i)
            url = track.get("cover_url")
            if url:
                needed_urls.add(url)
                self._request_cover(i, url)
        # Cache auf die aktuelle Liste begrenzen — sonst wuchs er ueber alle je
        # geladenen Playlists (150px-ARGB ~ 90 KB je Cover).
        self._cover_cache = {u: pm for u, pm in self._cover_cache.items() if u in needed_urls}

    @staticmethod
    def _make_item(track: dict, index: int) -> QListWidgetItem:
        """Kachel-Item aus einem Track-Dict (Felder wie PlaylistTable.set_tracks);
        index = Listenposition fuer die Rangnummer."""
        from musicautomate.gui.widgets.playlist_table import format_duration, parse_title_remixer
        title = track.get("title", "")
        if "remixer" in track:
            base, remixer = title, track["remixer"]
        else:
            base, remixer = parse_title_remixer(title)
        item = QListWidgetItem()
        item.setData(TRACK_ID_ROLE, str(track.get("id") or ""))
        item.setData(TITLE_ROLE, base)
        item.setData(ARTIST_ROLE, track.get("artist", ""))
        item.setData(REMIXER_ROLE, remixer)
        item.setData(LENGTH_ROLE, format_duration(track.get("duration_ms", 0)))
        item.setData(RANK_ROLE, f"{index + 1:02d}")
        tooltip = f"{track.get('artist', '')} - {title}"
        item.setData(BASE_TOOLTIP_ROLE, tooltip)
        item.setToolTip(tooltip)
        return item

    def insert_track(self, before_id: str, track: dict) -> int:
        """Fuegt eine Kachel VOR der ersten Kachel des Tracks before_id ein —
        Gegenstueck zum In-Place-Swap des Finders (playlist_add_items an der
        Position des alten Tracks; der alte faellt danach ueber remove_track).
        Unbekannter oder leerer Anker -> ans Ende, wie der Finder anhaengt,
        wenn er die alte Position nicht mehr findet.

        Kacheln, Cover-Subscriber und Badges haengen am LISTENINDEX (siehe
        Klassen-Docstring): alle Indizes ab der Einfuegestelle ruecken um
        eins nach hinten — ID-Map und Rangnummern werden neu aufgebaut,
        offene Cover-Subscriber umgeschrieben.

        Returns: Listenindex der neuen Kachel.
        """
        idxs = self._indices_by_id.get(str(before_id or ""), [])
        index = min(idxs) if idxs else len(self._items)
        item = self._make_item(track, index)
        self._apply_mark(item)
        self.insertItem(index, item)
        self._items.insert(index, item)
        self._indices_by_id = {}
        for i, it in enumerate(self._items):
            tid = str(it.data(TRACK_ID_ROLE) or "")
            if tid:
                self._indices_by_id.setdefault(tid, []).append(i)
            it.setData(RANK_ROLE, f"{i + 1:02d}")
        self._subscribers = {
            url: [i + 1 if i >= index else i for i in waiting]
            for url, waiting in self._subscribers.items()
        }
        url = track.get("cover_url")
        if url:
            self._request_cover(index, url)
        return index

    def set_track_badge(self, track_id: str, text: str, variant: str = "ok"):
        for i in self._indices_by_id.get(str(track_id or ""), []):
            item = self._items[i]
            item.setData(BADGE_LABEL_ROLE, text)
            item.setData(BADGE_VARIANT_ROLE, variant)

    def set_track_state(self, track_id: str, state: str, label: str = "",
                        *, override: bool = True) -> int:
        """Lauf-Zustand aller Kacheln des Tracks setzen (Halo-Farbe, s.
        TRACK_STATES) und — wenn label gesetzt — das Badge unten rechts auf
        dem Cover mit der passenden Variante beschriften. "active" scrollt
        die (erste) Kachel in den sichtbaren Bereich: der Lauf "waehlt" sie
        sichtbar an. Leerer/unbekannter Zustand setzt die Kachel zurueck.

        override=False laesst einen bereits abgeschlossenen Zustand
        (TERMINAL_STATES) stehen — fuer das Sicherheitsnetz der Seiten, das
        auf track_removed hin "Entfernt" setzt, ohne ein praeziseres
        Ergebnis des Cores ("Upgrade", "In Library", …) zu ueberschreiben.

        Returns: Anzahl betroffener Kacheln (0 = Track nicht in der Ansicht).
        """
        state = self._normalize_state(state)
        changed = 0
        scrolled = False
        for i in self._indices_by_id.get(str(track_id or ""), []):
            item = self._items[i]
            if not override and str(item.data(STATE_ROLE) or "") in TERMINAL_STATES:
                continue
            self._apply_state(item, state, label)
            changed += 1
            if state == "active" and not scrolled:
                self.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)
                scrolled = True
        return changed

    def finish_active(self, state: str = "warn", label: str = "") -> int:
        """Lauf-Ende (fertig, Stop, Fehler): alle noch als "active" markierten
        Kacheln auf `state` setzen — sonst bliebe ein beim Stop/Crash
        unterbrochener Track fuer immer weiss "angewaehlt" (Review
        09.10.2026). Returns: Anzahl umgestellter Kacheln."""
        state = self._normalize_state(state)
        changed = 0
        for item in self._items:
            if str(item.data(STATE_ROLE) or "") == "active":
                self._apply_state(item, state, label)
                changed += 1
        return changed

    @staticmethod
    def _normalize_state(state) -> str:
        state = str(state or "")
        return state if state in TRACK_STATES else ""

    @staticmethod
    def _apply_state(item: QListWidgetItem, state: str, label: str) -> None:
        item.setData(STATE_ROLE, state)
        if label:
            item.setData(BADGE_LABEL_ROLE, label)
            item.setData(BADGE_VARIANT_ROLE, STATE_BADGE_VARIANTS.get(state, "overlay"))
        elif not state:
            item.setData(BADGE_LABEL_ROLE, None)
            item.setData(BADGE_VARIANT_ROLE, None)

    def track_state(self, track_id: str) -> str:
        """Lauf-Zustand der ersten Kachel des Tracks ("" = unberuehrt/unbekannt)."""
        idxs = self._indices_by_id.get(str(track_id or ""), [])
        if not idxs:
            return ""
        return str(self._items[idxs[0]].data(STATE_ROLE) or "")

    def remove_track(self, track_id: str) -> int:
        """Entfernt alle Kacheln des Tracks (Spotify-ID) — Gegenstueck zum
        Playlist-Remove des Downloaders, der jeden Track sofort nach dem
        Download aus der Spotify-Playlist nimmt (alle Vorkommen).

        Kacheln, Cover-Subscriber und Badges haengen am LISTENINDEX (siehe
        Klassen-Docstring) — nach dem Entfernen werden _items/_indices_by_id
        neu aufgebaut, offene Cover-Subscriber auf die neuen Indizes
        umgeschrieben (entfernte fallen weg) und die Rangnummern nachgezogen,
        so wie die Positionen in der Spotify-Playlist selbst nachruecken.

        Returns: Anzahl entfernter Kacheln (0 = Track nicht in der Ansicht).
        """
        doomed = set(self._indices_by_id.get(str(track_id or ""), []))
        if not doomed:
            return 0
        old_to_new: dict[int, int] = {}
        survivors: list[QListWidgetItem] = []
        for i, item in enumerate(self._items):
            if i in doomed:
                continue
            old_to_new[i] = len(survivors)
            survivors.append(item)
        # Von hinten entfernen, damit die Widget-Zeilen der noch zu
        # entfernenden Kacheln nicht verrutschen.
        for i in sorted(doomed, reverse=True):
            row = self.row(self._items[i])
            if row >= 0:
                self.takeItem(row)
        self._items = survivors
        self._indices_by_id = {}
        for i, item in enumerate(survivors):
            tid = str(item.data(TRACK_ID_ROLE) or "")
            if tid:
                self._indices_by_id.setdefault(tid, []).append(i)
            item.setData(RANK_ROLE, f"{i + 1:02d}")
        self._subscribers = {
            url: [old_to_new[i] for i in idxs if i in old_to_new]
            for url, idxs in self._subscribers.items()
        }
        return len(doomed)

    # -- Listen-Markierung + Klick (nur track_clicks=True nutzt sie) --------
    def set_track_marks(self, marks: dict) -> None:
        """Markierung aller Kacheln neu setzen: marks = {Track-ID: (Badge,
        Tooltip)}; IDs ohne Eintrag verlieren ihre Markierung. Lauf-Zustand
        und Lauf-Badge bleiben unberuehrt (das Badge der Markierung zeigt die
        Kachel nur, solange kein Lauf-Badge da ist, s. tile_badge)."""
        self._marks = {
            str(tid): (str(badge or ""), str(tip or ""))
            for tid, (badge, tip) in (marks or {}).items() if tid
        }
        for item in self._items:
            self._apply_mark(item)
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
        if tid not in self._indices_by_id:
            return None
        return self._marks.get(tid)

    def _apply_mark(self, item: QListWidgetItem) -> None:
        mark = self._marks.get(str(item.data(TRACK_ID_ROLE) or ""))
        badge, tip = mark if mark else ("", "")
        item.setData(MARK_BADGE_ROLE, badge or None)
        item.setData(MARK_TOOLTIP_ROLE, tip or None)
        base = str(item.data(BASE_TOOLTIP_ROLE) or "")
        item.setToolTip(f"{base}\n{tip}" if base and tip else (tip or base))

    def _track_id_at(self, pos) -> str:
        item = self.itemAt(pos)
        return str(item.data(TRACK_ID_ROLE) or "") if item is not None else ""

    def _update_hover_cursor(self, pos) -> None:
        """Hand-Zeiger ueber markierten Kacheln (nur track_clicks=True)."""
        tid = self._track_id_at(pos) if self.track_clicks else ""
        if tid and tid in self._marks:
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()

    def mousePressEvent(self, event):
        if self.track_clicks and event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            tid = self._track_id_at(event.position().toPoint())
            if tid:
                # Qt NICHT weiterreichen: keine Current-/Auswahl-Aenderung.
                event.accept()
                self.track_clicked.emit(tid, event.globalPosition().toPoint())
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.track_clicks:
            self._update_hover_cursor(event.position().toPoint())
        super().mouseMoveEvent(event)

    def selected_track_ids(self) -> list[str]:
        """Immer leer seit NoSelection (09.10.2026) — die Kacheln sind nicht
        anklickbar. Bleibt als API fuer Aufrufer/Tests erhalten."""
        return [str(it.data(TRACK_ID_ROLE)) for it in self.selectedItems()]

    def shutdown_pool(self):
        # Wie PlaylistTable: stilllegen + vom Widget loesen, damit ~QWidget
        # nicht auf laufende Cover-Downloads wartet (Review 22.09.2026).
        self._retire_pool(self._pool, self._signals)

    # -- Cover ------------------------------------------------------------
    def _request_cover(self, index: int, url: str):
        cached = self._cover_cache.get(url)
        if cached is not None:
            self._apply_cover(index, cached)
            return
        self._subscribers.setdefault(url, []).append(index)
        if url in self._inflight:
            return
        self._inflight.add(url)
        self._pool.start(self._runnable_cls(url, self._signals))

    def _apply_cover(self, index: int, pix: QPixmap):
        if 0 <= index < len(self._items):
            self._items[index].setData(COVER_ROLE, pix)

    def _on_cover_loaded(self, url: str, data: bytes):
        self._inflight.discard(url)
        pix = QPixmap()
        if not pix.loadFromData(data):
            self._subscribers.pop(url, None)
            return
        # HiDPI-scharf skalieren und zentriert quadratisch beschneiden — die
        # Kachel malt das Pixmap 1:1 in ihr Quadrat, ohne zu quetschen.
        dpr = self.devicePixelRatioF() or 1.0
        side = max(1, int(round(TILE_W * dpr)))
        scaled = pix.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation)
        if scaled.width() != side or scaled.height() != side:
            x = max(0, (scaled.width() - side) // 2)
            y = max(0, (scaled.height() - side) // 2)
            scaled = scaled.copy(x, y, side, side)
        scaled.setDevicePixelRatio(dpr)
        self._cover_cache[url] = scaled
        for index in self._subscribers.pop(url, []):
            self._apply_cover(index, scaled)
