"""Ausrichtung der Modul-Tabellen und Spaltenkoepfe (Stand 01.12.2026).

Anlass:
1. Status-Spalten wie "Zustand" und "Cues von" standen rechts- oder
   linksbuendig; ihr Inhalt soll zentriert stehen. Braucht der Inhalt mehr
   Platz, passt sich die Spaltenbreite automatisch an.
2. Der Spaltenname "Cues von" war leicht abgeschnitten.

Regel fuer jede Modul-Tabelle: Spalten mit kurzem, festem Inhalt (Badges,
Status, Zahlen, Laenge, Datum/Uhrzeit, Cover/Waveform) stehen zentriert,
Freitext (Datei, Track, Titel, Artist, Remixer, Zielordner, Hinweis, Aktion,
Rechner, Genre-Pills) linksbuendig; der Kopf jeder Spalte steht wie ihr
Inhalt. Bei automatischer Breite ist der Kopftext JEDER Spalte vollstaendig
zu sehen — in der Gestaltung des Beatport-Designs (fett, Grossbuchstaben,
1 px Buchstabenabstand, 12 px Rand links und rechts, Tabellenschrift aus den
Einstellungen) und mit dem Sortierpfeil, wenn er in der Spalte steht.

Gemessen (offscreen, 01.12.2026, vor der Aenderung): Qt rechnet Grossschrift
und Buchstabenabstand in sectionSizeHint ein (Kopfbreite = Textbreite + 28),
den Sortierpfeil aber nur bei kleiner Schrift. Bei 20 px stand "CUES VON"
(106 px Text) in einer 135 px breiten Spalte, der Pfeil (10 px, 15 px vom
rechten Rand) lag 10 px im Text.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_table_alignment.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta
from unittest import mock

import pytest
from PySide6.QtCore import QEvent, QRect, Qt
from PySide6.QtGui import QFont, QFontMetrics, QImage
from PySide6.QtWidgets import (
    QHeaderView,
    QApplication, QStyle, QStyleOptionHeader, QStyleOptionViewItem,
)

from musicautomate.core import i18n
from musicautomate.gui.widgets import auto_row_table as art
from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE, BadgeDelegate

PAD = 12            # QHeaderView::section padding links/rechts im Beatport-Design
FONT_SIZES = (12, 20)
LANGUAGES = ("de", "en")

_H_MASK = (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignRight
           | Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignJustify)


class _Cfg:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        pass


_FONTS_LOADED = False


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication([])
    from musicautomate.gui.styles import load_bundled_fonts, ui_font
    global _FONTS_LOADED
    if not _FONTS_LOADED:
        load_bundled_fonts()
        _FONTS_LOADED = True
    old_font, old_css = app.font(), app.styleSheet()
    app.setFont(ui_font(10))
    yield app
    app.setFont(old_font)
    app.setStyleSheet(old_css)
    _pump(app)


@pytest.fixture(autouse=True)
def _isolated_config(monkeypatch):
    cfg = _Cfg()
    monkeypatch.setattr(art, "Config", lambda: cfg)
    old = i18n._current_language
    yield cfg
    i18n._current_language = old


def _pump(app, rounds=4):
    for _ in range(rounds):
        app.processEvents()


def _theme(app, px):
    from musicautomate.gui.styles import FONT_DEFAULTS, build_theme
    fonts = dict(FONT_DEFAULTS)
    fonts["font_table"] = px
    app.setStyleSheet(build_theme(fonts, theme="beatport"))
    _pump(app)


def _dispose(app, widget, table):
    for name in ("_save_widths_timer", "_autosize_timer", "_fixed_fit_timer"):
        timer = getattr(table, name, None)
        if timer is not None:
            timer.stop()
    stop = getattr(widget, "stop_workers", None)
    if callable(stop):
        stop()
    shutdown = getattr(table, "shutdown_pool", None)
    if callable(shutdown):
        shutdown()
    widget.hide()
    widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _pump(app, 1)


# ---------------------------------------------------------------------------
# Die Modul-Tabellen: echte Seite bzw. echtes Widget, mit Inhalt in jeder Spalte
# ---------------------------------------------------------------------------

def _autocue():
    from tests import test_autocue_page as ac
    from musicautomate.gui.pages.autocue_page import AutoCuePage
    page = AutoCuePage()
    page.attach_autocue(ac.FakeService(ac.snap(), ac.build_rows()))
    return page, page._table


def _genre():
    from musicautomate.gui.pages.genre_page import GenrePage
    page = GenrePage()
    page._populate_from_payload([
        ("C:/music/b.mp3", "Hardstyle", "Artist B", None),
        ("C:/music/a.mp3", "Hardcore", "Artist A", "manual"),
        ("C:/music/c.mp3", "Techno", "Artist C", "lastfm"),
    ])
    return page, page._table


def _cover():
    from musicautomate.gui.pages.cover_page import CoverPage
    page = CoverPage()
    image = QImage(2, 2, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.red)
    page._populate_from_payload([("C:/m/a.mp3", None), ("C:/m/b.mp3", image)])
    return page, page._table


def _mp3gain():
    from musicautomate.gui.pages.mp3gain_page import MP3GainPage
    page = MP3GainPage()
    page._populate_from_payload([
        {"filename": "a.mp3", "filepath": "C:/m/a.mp3", "size_mb": 9.9},
        {"filename": "b.mp3", "filepath": "C:/m/b.mp3", "size_mb": 10.1},
    ])
    page._apply_result_to_table({"filename": "a.mp3", "status": "ok",
                                 "before_db": 101.3, "after_db": 97.0, "applied_db": -1.5})
    return page, page._table


def _export():
    from musicautomate.gui.pages.export_page import ExportPage
    page = ExportPage()
    page._start_discovery = lambda: None
    planned = [
        {"filename": f, "genre": g, "target_dir": "/lib/" + g, "target_dir_exists": e, "exists": x}
        for f, g, e, x in (("b.mp3", "Trance", True, False), ("a.mp3", "Techno", False, True))
    ]
    page._populate_from_payload({"planned": planned, "errors": []}, log_scan=False)
    return page, page._table


def _history():
    from musicautomate.core import export_history as eh
    from musicautomate.gui.widgets.export_history_view import ExportHistoryView
    view = ExportHistoryView()
    now = datetime(2026, 11, 28, 12, 0, 0)
    rows = []
    for name, days, host in (("Zeta.mp3", 0, "STUDIOPC"), ("Alpha.mp3", 1, "LAPTOP")):
        when = now - timedelta(days=days)
        rows.append(eh.HistoryRow(
            ts=when.isoformat(timespec="seconds"), filename=name, genre="Techno",
            dst="/lib/" + name, path="/lib/" + name, host=host, overwritten=bool(days),
            source="export", exists=True,
        ))
    view.set_rows(rows)
    return view, view.table


def _watcher():
    from musicautomate.core.artist_watch_status import ANCHOR_SEEN, ArtistStatus, STATE_OK
    from musicautomate.gui.pages.watcher_page import WatcherPage
    page = WatcherPage()
    now = datetime(2026, 12, 1, 12, 0, 0)

    def status(name, days):
        return ArtistStatus(
            artist_id=f"id-{name}", name=name, followed=True,
            last_seen=now - timedelta(days=days), source="zotify",
            anchor=now - timedelta(days=days), anchor_kind=ANCHOR_SEEN,
            days_silent=days, days_left=180 - days, grace_count=0,
            grace_granted_at=None, grace_left=1, state=STATE_OK)

    page._populate_from_payload({
        "artists": [status("Delta", 30), status("Alpha", 5)], "followed": "ok", "error": None,
        "settings": {"stale_days": 180, "grace_days": 90, "grace_max": 1},
        "tracker_start": now - timedelta(days=400)})
    return page, page._table


def _download():
    from musicautomate.gui.pages.download_page import DownloadPage
    page = DownloadPage()
    page._append_result_row("b.mp3", "✔", "95")
    page._append_result_row("a.mp3", "✘", "20")
    return page, page._table


TRACKS = [
    {"id": "a", "title": "Unsociable Hours", "artist": "Bailey Ibbs", "duration_ms": 323000},
    {"id": "b", "title": "Ethereal (Extended Mix)", "artist": "Aphøtic", "duration_ms": 605000},
]


def _playlist():
    from musicautomate.gui.widgets.playlist_table import PlaylistTable
    table = PlaylistTable(selectable=False)
    table.set_tracks(TRACKS)
    return table, table


def _skip_list():
    import musicautomate.gui.widgets.skip_list_dialog as sld
    with mock.patch.object(sld, "load_skip_ids", return_value=[]):
        dialog = sld.SkipListDialog()
    dialog._on_resolved(dialog._gen, TRACKS)
    return dialog, dialog._table


CRITERIA = ["genre", "cover", "mp3gain"]
VIOLATIONS = [
    {"filename": "Angerfist - Raise Your Fist (Extended Mix).wav", "failed": [
        {"criterion": "genre", "code": "marker", "text": "ungültig: CONFLICT"},
        {"criterion": "cover", "code": "placeholder", "text": "Platzhalter-Cover"},
    ]},
    {"filename": "Bailey Ibbs - Unsociable Hours.mp3", "failed": [
        {"criterion": "mp3gain", "code": "not_run", "text": "nicht ausgeführt"}]},
]


def _criteria():
    from musicautomate.gui.widgets.export_criteria_dialog import ExportCriteriaDialog
    with mock.patch.object(ExportCriteriaDialog, "_available_width", lambda self: 2560):
        dialog = ExportCriteriaDialog(VIOLATIONS, CRITERIA, 5)
    return dialog, dialog._table


# Name -> (Baufunktion, zentrierte Spalten). Alle uebrigen Spalten: linksbuendig.
TABLES = {
    # Track | Waveform | Genre | Exportiert | Zustand | Cues von | Auto-Cue-Status | Cues | Auto-Cue-Lauf | Hinweis
    "autocue": (_autocue, {1, 3, 4, 5, 6, 7, 8}),
    # Datei | Artist | Genre | Quelle
    "genre": (_genre, {3}),
    # Cover | Datei | Status | Aktion
    "cover": (_cover, {0, 2}),
    # Datei | Größe (MB) | Vorher (dB) | Nachher (dB) | Anpassung (dB) | Status
    "mp3gain": (_mp3gain, {1, 2, 3, 4, 5}),
    # Datei | Genre | Zielordner | Ordner Status | Datei Status
    "export": (_export, {3, 4}),
    # Exportiert | Datei | Genre | Rechner | Status
    "export_history": (_history, {0, 4}),
    # Artist | Status | Tage still | Bis Schwelle | Zuletzt | Quelle | Gnade
    "watcher": (_watcher, {1, 2, 3, 4, 5, 6}),
    # Datei | Match | Score
    "download": (_download, {1, 2}),
    # Cover | Titel | Artist | Remixer | Länge
    "playlist": (_playlist, {0, 4}),
    "skip_list": (_skip_list, {0, 4}),
    # Datei | je Kriterium ein Badge
    "export_criteria": (_criteria, {1, 2, 3}),
}


def _build(app, name, lang="de", width=1500):
    i18n._current_language = lang
    build, centered = TABLES[name]
    widget, table = build()
    if widget is table or not widget.isWindow():
        widget.resize(width, 700)
    widget.show()
    _pump(app)
    return widget, table, centered


def _h(alignment) -> int:
    return int(alignment) & int(_H_MASK)


def _header_alignment(table, col) -> int:
    value = table.model().headerData(col, Qt.Orientation.Horizontal, Qt.ItemDataRole.TextAlignmentRole)
    if value is None:
        return _h(table.horizontalHeader().defaultAlignment())
    return _h(value)


def _item_option(table, row, col) -> QStyleOptionViewItem:
    option = QStyleOptionViewItem()
    option.initFrom(table.viewport())
    option.rect = table.visualRect(table.model().index(row, col))
    option.font = table.font()
    option.widget = table
    return option


# ---------------------------------------------------------------------------
# 1. Zentriert / linksbuendig, Kopf wie Inhalt
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(TABLES))
def test_status_columns_are_centered_free_text_stays_left(app, name):
    """Anlass 1: Status-Spalten wie "Zustand" und "Cues von" zeigen ihren
    Inhalt zentriert, nicht rechts- oder linksbuendig — Zellen und Kopf jeder
    Spalte stehen zentriert (kurzer, fester Inhalt) bzw. linksbuendig
    (Freitext), der Kopf wie sein Inhalt."""
    _theme(app, 12)
    widget, table, centered = _build(app, name)
    try:
        center, left = int(Qt.AlignmentFlag.AlignHCenter), int(Qt.AlignmentFlag.AlignLeft)
        for col in range(table.columnCount()):
            label = table.horizontalHeaderItem(col).text()
            want = center if col in centered else left
            assert _header_alignment(table, col) == want, f"{name}: Kopf '{label}'"
            for row in range(table.rowCount()):
                item = table.item(row, col)
                if item is None:
                    continue
                got = _h(item.textAlignment())
                if col in centered:
                    assert got == center, f"{name}: Zelle {row} in '{label}' nicht zentriert"
                else:
                    assert got in (0, left), f"{name}: Zelle {row} in '{label}' nicht linksbuendig"
    finally:
        _dispose(app, widget, table)


@pytest.mark.parametrize("name", sorted(TABLES))
@pytest.mark.parametrize("px", FONT_SIZES)
def test_badges_are_painted_centered_in_their_cell(app, name, px):
    """Badges ("Zustand", "Cues von", "Status", "Quelle", "Match" ...) stehen
    mittig in der Zelle — gleicher Abstand links und rechts — statt fest
    10 px vom linken Rand. Geprueft an der Geometrie, die paint() benutzt."""
    _theme(app, px)
    widget, table, _centered = _build(app, name)
    try:
        for col in range(table.columnCount()):
            delegate = table.itemDelegateForColumn(col)
            if not isinstance(delegate, BadgeDelegate):
                continue
            for row in range(table.rowCount()):
                index = table.model().index(row, col)
                option = _item_option(table, row, col)
                rect = delegate.badge_rect(option, index)
                label, _variant = delegate._resolve(index)
                if not label:
                    assert rect is None
                    continue
                cell = option.rect
                left_gap = rect.left() - cell.left()
                right_gap = (cell.left() + cell.width()) - rect.right()
                assert left_gap >= 0 and right_gap >= 0, f"{name}: Badge '{label}' ragt aus der Zelle"
                assert abs(left_gap - right_gap) <= 1, (
                    f"{name}: Badge '{label}' nicht zentriert (links {left_gap}, rechts {right_gap})")
    finally:
        _dispose(app, widget, table)


def test_badge_paint_uses_the_badge_rect(app):
    """paint() zeichnet das Badge genau dort, wo badge_rect() es angibt."""
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
    _theme(app, 12)
    table = QTableWidget(1, 1)
    table.setItem(0, 0, QTableWidgetItem("\u2714 OK"))
    delegate = BadgeDelegate(table)
    table.resize(400, 120)
    table.setColumnWidth(0, 300)
    index = table.model().index(0, 0)
    option = _item_option(table, 0, 0)
    option.rect = QRect(0, 0, 300, 40)
    image = QImage(300, 40, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    delegate.paint(painter, option, index)
    painter.end()
    xs = [x for x in range(image.width()) for y in range(image.height())
          if QColor.fromRgba(image.pixel(x, y)).alpha() > 0]
    rect = delegate.badge_rect(option, index)
    assert xs, "kein Badge gezeichnet"
    assert abs(min(xs) - rect.left()) <= 1.5 and abs(max(xs) + 1 - rect.right()) <= 1.5
    table.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_cues_column_number_is_centered_not_right_aligned(app):
    """Auto-Cue, Spalte "Cues": die Zahl steht mittig (vorher rechtsbuendig)."""
    _theme(app, 12)
    widget, table, _centered = _build(app, "autocue")
    try:
        col = widget.COL_CUES
        for row in range(table.rowCount()):
            assert _h(table.item(row, col).textAlignment()) == int(Qt.AlignmentFlag.AlignHCenter)
        # ... auch nach dem Sortieren (die Items wandern mit ihrer Zeile).
        table.horizontalHeader().sectionClicked.emit(col)
        _pump(app)
        for row in range(table.rowCount()):
            assert _h(table.item(row, col).textAlignment()) == int(Qt.AlignmentFlag.AlignHCenter)
    finally:
        _dispose(app, widget, table)


# ---------------------------------------------------------------------------
# 2. Kopf nie abgeschnitten
# ---------------------------------------------------------------------------

def _section_font(app, px) -> QFont:
    """Schrift des Spaltenkopfs im Beatport-Design: App-Schrift, font_table px,
    fett (700), Grossbuchstaben, 1 px Buchstabenabstand."""
    font = QFont(app.font())
    font.setPixelSize(px)
    font.setWeight(QFont.Weight.Bold)
    font.setCapitalization(QFont.Capitalization.AllUppercase)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1)
    return font


def _arrow_rect(table, col) -> QRect:
    header = table.horizontalHeader()
    option = QStyleOptionHeader()
    option.initFrom(header)
    option.orientation = Qt.Orientation.Horizontal
    option.state |= QStyle.StateFlag.State_Horizontal
    option.section = col
    option.text = table.horizontalHeaderItem(col).text()
    option.rect = QRect(0, 0, table.columnWidth(col), header.height())
    option.sortIndicator = QStyleOptionHeader.SortIndicator.SortDown
    return header.style().subElementRect(QStyle.SubElement.SE_HeaderArrow, option, header)


def _assert_header_fits(app, table, name, px, centered, where):
    header = table.horizontalHeader()
    fm = QFontMetrics(_section_font(app, px))
    for col in range(table.columnCount()):
        if table.isColumnHidden(col):
            continue
        text = table.horizontalHeaderItem(col).text()
        if not text.strip():
            continue
        width = table.columnWidth(col)
        text_w = fm.horizontalAdvance(text)
        if col in centered:
            left = (width - text_w) / 2
        else:
            left = PAD
        right = left + text_w
        msg = f"{name} {where}: Kopf '{text.upper()}' ({text_w} px Text) in {width} px"
        assert left >= PAD and right <= width - PAD, msg + " — Rand"
        if header.isSortIndicatorShown() and header.sortIndicatorSection() == col:
            arrow = _arrow_rect(table, col)
            assert right <= arrow.left(), msg + f" — Sortierpfeil ab x={arrow.left()}"


@pytest.mark.parametrize("name", sorted(TABLES))
@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("px", FONT_SIZES)
def test_header_text_is_never_cut_with_or_without_sort_arrow(app, name, lang, px):
    """Anlass 2: der Spaltenname "Cues von" war leicht abgeschnitten — bei
    automatischer Breite ist der Kopftext JEDER Spalte
    vollstaendig zu sehen: in der Kopfschrift des Designs (fett, Gross-
    buchstaben, Buchstabenabstand, Tabellenschrift), mit dem Rand links und
    rechts und mit dem Sortierpfeil, wenn die Spalte danach sortiert ist —
    in Deutsch und Englisch, bei Standard-Schrift und 20 px."""
    _theme(app, px)
    widget, table, centered = _build(app, name, lang)
    try:
        _assert_header_fits(app, table, name, px, centered, "unsortiert")
        header = table.horizontalHeader()
        for col in range(table.columnCount()):
            if table.isColumnHidden(col):
                continue
            header.sectionClicked.emit(col)
            _pump(app)
            if not (header.isSortIndicatorShown() and header.sortIndicatorSection() == col):
                continue   # nicht sortierbar (Cover, Waveform)
            label = table.horizontalHeaderItem(col).text()
            _assert_header_fits(app, table, name, px, centered, f"sortiert nach '{label}'")
    finally:
        _dispose(app, widget, table)


def test_cues_von_header_fits_with_its_sort_arrow_at_20px(app):
    """Der gemeldete Fall: "CUES VON" bei 20 px, nach der Spalte sortiert —
    der Pfeil lag vorher 10 px im Text."""
    _theme(app, 20)
    widget, table, centered = _build(app, "autocue")
    try:
        col = widget.COL_PROVENANCE
        table.horizontalHeader().sectionClicked.emit(col)
        _pump(app)
        _assert_header_fits(app, table, "autocue", 20, centered, "sortiert nach 'Cues von'")
    finally:
        _dispose(app, widget, table)


def test_user_cannot_drag_a_column_narrower_than_its_header(app, _isolated_config):
    """Anlass (05.12.2026, "CUES VON" links angeschnitten): eine zu schmal
    gezogene Spalte schnitt ihren Kopf ab, das soll gar nicht moeglich sein —
    eine von Hand gezogene Spalte endet an der Breite
    ihres Kopfs; breiter ziehen bleibt frei. Bis dahin galt "gezogene Breiten
    bleiben, auch schmaler als der Kopf" (01.12.2026)."""
    _theme(app, 20)
    widget, table, centered = _build(app, "autocue")
    try:
        col = widget.COL_PROVENANCE
        header = table.horizontalHeader()
        need = table.header_width_hint(col)
        assert need > 70
        header.resizeSection(col, 70)   # wie ein Maus-Zug
        _pump(app)
        assert table.columnWidth(col) == need
        _assert_header_fits(app, table, "autocue", 20, centered, "schmal gezogen")
        table.flush_widths()
        # gemerkt wird der Wunsch (70) - angezeigt nie weniger als der Kopf
        assert _isolated_config.data["table_column_widths"]["autocue"]["cues_by"] == 70
        header.resizeSection(col, need + 37)
        _pump(app)
        assert table.columnWidth(col) == need + 37
        table.flush_widths()
        assert _isolated_config.data["table_column_widths"]["autocue"]["cues_by"] == need + 37
    finally:
        _dispose(app, widget, table)


@pytest.mark.parametrize("name", sorted(TABLES))
def test_no_column_can_be_dragged_narrower_than_its_header(app, name):
    """Dasselbe an jeder Tabelle und jeder Spalte, die sich ziehen laesst:
    nach dem Zug auf 20 px steht jeder Kopf vollstaendig da."""
    _theme(app, 12)
    widget, table, centered = _build(app, name)
    try:
        header = table.horizontalHeader()
        dragged = 0
        for col in range(table.columnCount()):
            if (table.isColumnHidden(col) or col == table._stretch_col()
                    or header.sectionResizeMode(col) != QHeaderView.ResizeMode.Interactive):
                continue
            header.resizeSection(col, 20)
            _pump(app, 1)
            dragged += 1
            assert table.columnWidth(col) == table.header_width_hint(col), (
                f"{name}: Spalte {col} steht nach dem Zug auf {table.columnWidth(col)} px")
        assert dragged, f"{name}: keine ziehbare Spalte"
        _pump(app)
        _assert_header_fits(app, table, name, 12, centered, "alle Spalten schmal gezogen")
    finally:
        _dispose(app, widget, table)


def test_dragged_column_makes_room_for_the_sort_arrow_and_gives_it_back(app, _isolated_config):
    """Eine schmal gezogene Spalte, nach der sortiert wird: der Pfeil
    bekommt seinen Platz neben dem Text, solange er in der Spalte steht —
    danach gilt wieder die gezogene Breite, und gemerkt wird die gezogene,
    nicht die voruebergehend breitere."""
    _theme(app, 20)
    widget, table, centered = _build(app, "autocue")
    try:
        col = widget.COL_PROVENANCE
        header = table.horizontalHeader()
        need = table.header_width_hint(col)
        header.resizeSection(col, 70)
        _pump(app)
        header.sectionClicked.emit(col)
        _pump(app)
        with_arrow = table.header_width_hint(col)
        assert with_arrow > need
        assert table.columnWidth(col) == with_arrow
        _assert_header_fits(app, table, "autocue", 20, centered, "schmal gezogen, sortiert nach 'Cues von'")
        table.flush_widths()
        assert _isolated_config.data["table_column_widths"]["autocue"]["cues_by"] == 70
        header.sectionClicked.emit(widget.COL_CUES)
        _pump(app)
        assert table.columnWidth(col) == need
    finally:
        _dispose(app, widget, table)


def test_saved_width_below_the_header_is_raised_and_follows_the_font(app, _isolated_config):
    """Eine frueher zu schmal gezogene und gemerkte Breite (z. B. aus einer
    alten Config): beim Start steht die Spalte auf der Breite ihres
    Kopfs, mit kleinerer Schrift wieder schmaler — nie unter der gemerkten
    Breite, nie unter dem Kopf. Die gemerkte Breite selbst bleibt."""
    _isolated_config.data["table_column_widths"] = {"autocue": {"cues_by": 60, "state": 400}}
    _theme(app, 20)
    widget, table, centered = _build(app, "autocue")
    try:
        col = widget.COL_PROVENANCE
        big = table.header_width_hint(col)
        assert big > 60
        assert table.columnWidth(col) == big
        assert table.columnWidth(widget.COL_STATE) == 400
        _assert_header_fits(app, table, "autocue", 20, centered, "gemerkte Breite zu schmal")
        _theme(app, 12)
        small = table.header_width_hint(col)
        assert 60 < small < big
        assert table.columnWidth(col) == small
        table.flush_widths()
        assert _isolated_config.data["table_column_widths"]["autocue"] == {"cues_by": 60, "state": 400}
    finally:
        _dispose(app, widget, table)


def test_sort_arrow_space_goes_away_with_the_arrow(app):
    """Der Platz fuer den Pfeil gilt nur, solange er in der Spalte steht:
    sortiert der Nutzer eine andere Spalte, sitzt "Cues von" wieder am
    Inhalt (keine dauerhaft breiteren Spalten)."""
    _theme(app, 20)
    widget, table, _centered = _build(app, "autocue")
    try:
        col = widget.COL_PROVENANCE
        before = table.columnWidth(col)
        header = table.horizontalHeader()
        header.sectionClicked.emit(col)
        _pump(app)
        assert table.columnWidth(col) > before
        header.sectionClicked.emit(widget.COL_CUES)
        _pump(app)
        assert table.columnWidth(col) == before
    finally:
        _dispose(app, widget, table)


# ---------------------------------------------------------------------------
# Befunde (01.12.2026)
# ---------------------------------------------------------------------------

def _red_extent(table, row, col):
    """Linker/rechter/oberer/unterer Abstand des roten Bildes zum Zellrand,
    gemessen an den tatsaechlich gezeichneten Pixeln."""
    from PySide6.QtGui import QColor
    rect = table.visualRect(table.model().index(row, col))
    image = table.viewport().grab(rect).toImage()
    pts = [(x, y) for x in range(image.width()) for y in range(image.height())
           if (lambda c: c.red() > 200 and c.green() < 60 and c.blue() < 60)(QColor(image.pixel(x, y)))]
    assert pts, "kein Bild gezeichnet"
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), image.width() - 1 - max(xs), min(ys), image.height() - 1 - max(ys))


@pytest.mark.parametrize("px", (12, 20, 28))
def test_playlist_cover_image_is_painted_centered(app, px):
    """Ort: gui/widgets/playlist_table.py (COL_COVER, auch Listen-Dialog) und
    der Standard-Delegate von AutoRowTable.
    Ursache: die Cover-Spalte steht laut Zuordnung zentriert, Qt zeichnet das
    Icon aber immer links ins Item-Padding (TextAlignmentRole wirkt nur auf
    Text) — bei 20 px Schrift links 15, rechts 36 px, waehrend der Kopf
    "COVER" mittig steht. Das Bild muss mittig in der Zelle stehen."""
    from PySide6.QtGui import QColor, QPixmap
    _theme(app, px)
    widget, table, _centered = _build(app, "playlist")
    try:
        pixmap = QPixmap(table.COVER_PX, table.COVER_PX)
        pixmap.fill(QColor(255, 0, 0))
        table._apply_cover(0, pixmap)
        _pump(app)
        left, right, top, bottom = _red_extent(table, 0, table.COL_COVER)
        assert abs(left - right) <= 1, f"Cover nicht mittig (links {left}, rechts {right})"
        assert abs(top - bottom) <= 1, f"Cover nicht senkrecht mittig (oben {top}, unten {bottom})"
    finally:
        _dispose(app, widget, table)


def test_cover_page_thumbnail_is_painted_centered(app):
    """Ort: gui/pages/cover_page.py Spalte "Cover" (Teil
    Cover-Seite). Nachgestellt: die Spalte ist Fixed und
    fit_fixed_column setzt sie bei jeder Datenaenderung (setIcon) wieder auf
    ~131 px — die von Hand gezogenen 299 px sind fuer den Nutzer nicht
    erreichbar, dort steht das Bild mittig (15/15). Regressionsschutz: es
    bleibt mittig, jetzt ueber den gemeinsamen AutoRowTable-Delegate."""
    from PySide6.QtGui import QColor, QIcon, QPixmap
    from musicautomate.gui.pages.cover_page import COVER_SIZE
    _theme(app, 12)
    widget, table, _centered = _build(app, "cover")
    try:
        pixmap = QPixmap(COVER_SIZE, COVER_SIZE)
        pixmap.fill(QColor(255, 0, 0))
        table.item(0, 0).setIcon(QIcon(pixmap))
        _pump(app)
        left, right, _top, _bottom = _red_extent(table, 0, 0)
        assert abs(left - right) <= 1, f"Vorschaubild nicht mittig (links {left}, rechts {right})"
    finally:
        _dispose(app, widget, table)


def test_left_aligned_icon_columns_keep_qt_drawing(app):
    """Gegenprobe: in einer linksbuendigen Spalte zeichnet der Standard-
    Delegate Icon und Text wie bisher (Qt), nichts wird verschoben."""
    from PySide6.QtGui import QColor, QIcon, QPixmap
    from PySide6.QtWidgets import QTableWidgetItem
    _theme(app, 12)
    table = art.AutoRowTable(min_row_height=40)
    table.setColumnCount(2)
    table.setHorizontalHeaderLabels(["A", "B"])
    table.set_centered_columns({1})
    table.setRowCount(1)
    pixmap = QPixmap(20, 20)
    pixmap.fill(QColor(255, 0, 0))
    for col in (0, 1):
        item = QTableWidgetItem("")
        item.setIcon(QIcon(pixmap))
        table.setItem(0, col, item)
        table.setColumnWidth(col, 200)
    table.resize(500, 200)
    table.show()
    _pump(app)
    try:
        left0, right0, _t, _b = _red_extent(table, 0, 0)
        left1, right1, _t, _b = _red_extent(table, 0, 1)
        assert left0 < right0, "linksbuendige Spalte: Icon gehoert nach links"
        assert abs(left1 - right1) <= 1, "zentrierte Spalte: Icon mittig"
    finally:
        _dispose(app, table, table)


def _paint_badge_cell(delegate, table, cell_w, label):
    from PySide6.QtGui import QColor, QPainter
    from musicautomate.gui.widgets.beatport_widgets import BADGE_VARIANT_ROLE
    item = table.item(0, 0)
    item.setData(BADGE_LABEL_ROLE, label)
    item.setData(BADGE_VARIANT_ROLE, "ok")
    index = table.model().index(0, 0)
    option = _item_option(table, 0, 0)
    option.rect = QRect(0, 0, cell_w, 40)
    image = QImage(300, 40, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    delegate.paint(painter, option, index)
    painter.end()
    xs = [x for x in range(image.width()) for y in range(image.height())
          if QColor.fromRgba(image.pixel(x, y)).alpha() > 0]
    return xs, delegate.badge_rect(option, index), QRect(option.rect)


@pytest.mark.parametrize("cell_w,label", [(49, "schon bearbeitet"), (49, "von dir korrigiert"),
                                          (31, "zotify"), (39, "✔ ja"), (31, "✘")])
def test_badge_never_paints_outside_a_narrow_cell(app, cell_w, label):
    """Ort: gui/widgets/beatport_widgets.py BadgeDelegate.badge_rect/paint.
    Ursache: ist die Spalte (vom Nutzer
    schmal gezogen) schmaler als das Badge, wurde es weder eingepasst noch
    beschnitten und lief bis zu 24 px in die Nachbarzelle, waehrend Text-
    zellen sauber mit "…" gekuerzt werden. Das Badge bleibt in seiner Zelle."""
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
    _theme(app, 12)
    table = QTableWidget(1, 1)
    table.setItem(0, 0, QTableWidgetItem(label))
    delegate = BadgeDelegate(table)
    try:
        xs, rect, cell = _paint_badge_cell(delegate, table, cell_w, label)
        assert xs, "kein Badge gezeichnet"
        assert max(xs) < cell.width(), f"Badge '{label}' malt bis x={max(xs)} in die Nachbarzelle"
        assert rect.left() >= cell.left() and rect.right() <= cell.left() + cell.width(), (
            f"badge_rect '{label}' ragt aus der Zelle")
    finally:
        table.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_badge_that_fits_is_unchanged(app):
    """Gegenprobe: passt das Badge, bleiben Schrift, Label und Groesse wie
    bisher (badge_rect = _badge_size, mittig)."""
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem
    from musicautomate.gui.widgets.beatport_widgets import _badge_font, _badge_size
    _theme(app, 12)
    table = QTableWidget(1, 1)
    table.setItem(0, 0, QTableWidgetItem("x"))
    delegate = BadgeDelegate(table)
    try:
        _xs, rect, cell = _paint_badge_cell(delegate, table, 250, "von dir korrigiert")
        size = _badge_size(_badge_font(table.font()), "von dir korrigiert")
        assert (round(rect.width()), round(rect.height())) == (size.width(), size.height())
    finally:
        table.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("name", sorted(TABLES))
def test_badges_stay_inside_columns_dragged_narrow(app, name):
    """Wie oben, an den echten Seiten: jede Badge-Spalte so schmal gezogen,
    wie es geht (Zug auf 31 px; die Spalte endet seit dem 05.12.2026 an der
    Breite ihres Kopfs) — das Badge-Rechteck bleibt in der Zelle."""
    _theme(app, 12)
    widget, table, _centered = _build(app, name)
    try:
        for col in range(table.columnCount()):
            delegate = table.itemDelegateForColumn(col)
            if not isinstance(delegate, BadgeDelegate):
                continue
            table.horizontalHeader().resizeSection(col, 31)
            _pump(app, 1)
            for row in range(table.rowCount()):
                index = table.model().index(row, col)
                option = _item_option(table, row, col)
                rect = delegate.badge_rect(option, index)
                if rect is None:
                    continue
                cell = option.rect
                assert rect.left() >= cell.left() and rect.right() <= cell.left() + cell.width(), (
                    f"{name}: Badge in Spalte {col} ragt aus der {cell.width()}-px-Zelle")
    finally:
        _dispose(app, widget, table)
