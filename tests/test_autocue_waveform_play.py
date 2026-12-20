"""Modul Auto-Cue: ueber die Waveform abspielen (01.12.2026).

Anforderung (01.12.2026): Im Modul Auto-Cue lassen sich Tracks ueber die
Waveform abspielen: ein Klick auf eine Stelle der Waveform spielt ab dort.
Die Standard-Zeilenhoehe wird erhoeht, damit die Waveforms gut zu sehen sind.
Ueber der Waveform wird der Mauszeiger zu einem Balken; derselbe Balken zeigt
in Echtzeit, wo der Track gerade spielt. Abgespielt wird ueber den
eingebauten Player.

Festgelegt:
1. Ueber einer gezeichneten Waveform ist der Zeiger ein senkrechter Balken
   (normaler Mauszeiger ausgeblendet); ohne Waveform kein Balken.
2. Linksklick spielt im eingebauten Player ab der Stelle (Anteil der Breite =
   Anteil der Dauer, dieselbe Rechnung wie die Cue-Linien); derselbe Track
   springt nur. Warteschlange: die sichtbaren Zeilen in Ansichts-Reihenfolge.
3. Der Klick aendert die Auswahl nicht; Doppelklick spielt weiter nichts.
4. Ein gruener Balken zeigt laufend die Abspielposition des geladenen Tracks
   (auch von anderswo gestartet), neu gezeichnet wird nur die Zelle.
5. Zeilenhoehe mindestens 56 px (AutoCuePage.ROW_HEIGHT).
6. Waehrend eines Setz-/Zuruecknehm-Laufs: nicht abspielen, Logzeile.
7. Ohne Player: nichts extern oeffnen, nur eine Logzeile.

Player: echter PreviewPlayer mit dem Fake-Backend aus tests/test_preview_player.py
(keine Audio-Ausgabe), Config des Players gefakt.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_autocue_waveform_play.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import QApplication

from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import i18n
from musicautomate.core import serato_tags
from musicautomate.core.config import Config
from musicautomate.core.serato_tags import Cue
from musicautomate.gui.pages import base_page
from musicautomate.gui.pages.autocue_page import AutoCuePage
from musicautomate.gui.styles import BEATPORT_GREEN
from musicautomate.gui.widgets import autocue_waveforms as wf
from musicautomate.gui.widgets import preview_player as pp
from musicautomate.gui.widgets.auto_row_table import COLUMN_WIDTHS_KEY, HIDDEN_COLUMNS_KEY
from musicautomate.gui.widgets.playlist_table import PlaylistTable
from tests.test_autocue_page import _dispose, snap
from tests.test_autocue_waveform_column import WaveService, wave
from tests.test_preview_player import DEVICES, _Cfg, _FakeAudio, _FakePlayer


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _german():
    old = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = old


@pytest.fixture(autouse=True)
def _clean_table_config():
    yield
    cfg = Config()
    cfg.set(COLUMN_WIDTHS_KEY, {})
    cfg.set(HIDDEN_COLUMNS_KEY, {})
    cfg.save()


@pytest.fixture(autouse=True)
def _no_external(monkeypatch):
    """Nie das Systemprogramm oeffnen — jeder Versuch wird notiert."""
    opened = []
    monkeypatch.setattr(base_page.BasePage, "_open_file_external", staticmethod(opened.append))
    yield opened
    pp.set_active_player(None)
    pp.set_run_guard(None)


# ---------------------------------------------------------------------------
# Testdaten: echte (leere) Dateien, damit der Player sie laden darf
# ---------------------------------------------------------------------------

NAMES = ("Artist A - One.mp3", "Artist B - Two.mp3", "Artist C - Three.mp3")
CUES = (Cue(0, 0, (204, 0, 0), ""), Cue(1, 30000, (204, 136, 0), "Drop"),
        Cue(4, 150000, (0, 0, 204), "Outro"))


@pytest.fixture
def files(tmp_path):
    lib = tmp_path / "Library"
    (lib / "Hardstyle").mkdir(parents=True)
    paths = []
    for name in NAMES:
        p = lib / "Hardstyle" / name
        p.write_bytes(b"")
        paths.append(str(p))
    return str(lib), paths


def build(lib, paths):
    exports = [{"path": p, "exported_at": f"2026-11-2{9 - i}T10:00:00", "genre": "Hardstyle", "ext": ".mp3"}
               for i, p in enumerate(paths)]
    states = [{"path": p, "state": "bereit", "grid": True, "cues": 0, "provenance": None,
               "message": "bereit für Cues", "source": "liste"} for p in paths]
    return rows_mod.build_rows(exports, states, lib)


@pytest.fixture
def player(app, monkeypatch):
    monkeypatch.setattr(pp, "Config", _Cfg)
    fakes = []

    def factory(parent):
        fakes.append(_FakePlayer(parent))
        return fakes[-1], _FakeAudio()

    p = pp.PreviewPlayer(backend_factory=factory, devices_source=lambda: list(DEVICES))
    p.fakes = fakes
    pp.set_active_player(p)
    yield p
    p._volume_save_timer.stop()
    pp.set_active_player(None)
    p.deleteLater()


@pytest.fixture
def ui(app, files, player):
    """Seite mit Dienst, drei Zeilen (alle mit Waveform ausser C) und Player."""
    lib, paths = files
    page = AutoCuePage()
    service = WaveService(snap(), build(lib, paths))
    page.attach_autocue(service)
    page.attach_preview_player(player)
    logs = []
    page.log_signal.connect(lambda module, msg, level, track: logs.append(msg))
    dark(page)
    page.resize(1500, 700)
    page.show()
    QCoreApplication.processEvents()
    page._table.setColumnWidth(page.COL_WAVE, 240)
    for p in paths[:2]:
        service.waveform_ready.emit(rows_mod.row_key(p), wave(cues=CUES))
    QCoreApplication.processEvents()
    yield page, service, player, paths, logs
    _dispose(page)


def dark(page):
    """Dunkler Tabellengrund wie in der App (offscreen ist er sonst weiss —
    der helle Maus-Balken waere nicht zu unterscheiden)."""
    page._table.setStyleSheet("QTableWidget { background-color: #121212; color: #dddddd; }")


def wave_rect(page, path):
    """Rechteck der Waveform in der Zelle (Viewport-Koordinaten)."""
    table = page._table
    r = table.row_for_key(rows_mod.row_key(path))
    cell = table.visualRect(table.model().index(r, page.COL_WAVE))
    return cell, page._wave_delegate.wave_rect(cell)


def at(page, path, fraction):
    _cell, rect = wave_rect(page, path)
    return QPoint(rect.left() + int(round(fraction * (rect.width() - 1))), rect.center().y())


def send(page, kind, pos, button=Qt.MouseButton.LeftButton, buttons=None, modifiers=Qt.KeyboardModifier.NoModifier):
    viewport = page._table.viewport()
    if buttons is None:
        buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else button
    if kind == QEvent.Type.MouseMove:
        button = Qt.MouseButton.NoButton
    local = QPointF(pos)
    event = QMouseEvent(kind, local, QPointF(viewport.mapToGlobal(pos)), button, buttons, modifiers)
    QApplication.sendEvent(viewport, event)
    QCoreApplication.processEvents()


def move(page, pos, buttons=Qt.MouseButton.NoButton):
    send(page, QEvent.Type.MouseMove, pos, buttons=buttons)


def click(page, pos):
    send(page, QEvent.Type.MouseButtonPress, pos)
    send(page, QEvent.Type.MouseButtonRelease, pos, buttons=Qt.MouseButton.NoButton)


def leave(page):
    QApplication.sendEvent(page._table.viewport(), QEvent(QEvent.Type.Leave))
    QCoreApplication.processEvents()


def seeks(player):
    return [int(c.split(":")[1]) for c in player.fakes[-1].calls if c.startswith("seek:")]


def shot(page, path):
    cell, _rect = wave_rect(page, path)
    return cell, page._table.viewport().grab(cell).toImage()


def columns_with(img, rgb, tol=40):
    out = set()
    for x in range(img.width()):
        for y in range(img.height()):
            c = QColor.fromRgba(img.pixel(x, y))
            if all(abs(a - b) <= tol for a, b in zip((c.red(), c.green(), c.blue()), rgb)):
                out.add(x)
                break
    return sorted(out)


def full_height(img, x, rgb, tol=40):
    def hit(y):
        c = QColor.fromRgba(img.pixel(x, y))
        return all(abs(a - b) <= tol for a, b in zip((c.red(), c.green(), c.blue()), rgb))
    return hit(0) and hit(img.height() - 1)


WHITE = (255, 255, 255)
GREEN = QColor(BEATPORT_GREEN).getRgb()[:3]


# ---------------------------------------------------------------------------
# Zeilenhoehe
# ---------------------------------------------------------------------------

def test_rows_are_at_least_as_high_as_the_cover_tables(ui):
    """Standard-Zeilenhoehe mindestens 56 px (wie PlaylistTable mit Cover),
    die Waveform nutzt die Hoehe bis auf den Rand."""
    page, *_ = ui
    assert AutoCuePage.ROW_HEIGHT == PlaylistTable.ROW_HEIGHT == 56
    assert page._table.verticalHeader().defaultSectionSize() >= 56
    table = page._table
    r = table.row_for_key(rows_mod.row_key(ui[3][0]))
    assert table.rowHeight(r) >= 56
    cell, rect = wave_rect(page, ui[3][0])
    assert rect.height() >= table.rowHeight(r) - 1 - 2 * 4, "nur der Rand der Zelle bleibt frei"


def test_a_bigger_table_font_still_raises_the_row(app):
    page = AutoCuePage()
    try:
        font = page._table.font()
        font.setPixelSize(60)
        page._table.setFont(font)
        QCoreApplication.processEvents()
        assert page._table.verticalHeader().defaultSectionSize() > 56
    finally:
        _dispose(page)


# ---------------------------------------------------------------------------
# Zeiger als Balken
# ---------------------------------------------------------------------------

def test_the_viewport_tracks_the_mouse(ui):
    assert ui[0]._table.viewport().hasMouseTracking()


def test_over_a_waveform_the_pointer_is_a_bar(ui):
    page, _s, _p, paths, _l = ui
    pos = at(page, paths[0], 0.3)
    move(page, pos)
    viewport = page._table.viewport()
    assert viewport.cursor().shape() == Qt.CursorShape.BlankCursor
    cell, img = shot(page, paths[0])
    xs = columns_with(img, WHITE)
    assert xs and max(xs) - min(xs) <= 2, xs
    assert abs(xs[0] - (pos.x() - cell.left())) <= 1, "der Balken steht an der Maus"
    assert full_height(img, xs[0], WHITE), "ueber die ganze Zellenhoehe"
    # Die Maus faehrt weiter: der Balken folgt.
    pos2 = at(page, paths[0], 0.7)
    move(page, pos2)
    _cell, img = shot(page, paths[0])
    xs = columns_with(img, WHITE)
    assert xs and abs(xs[0] - (pos2.x() - cell.left())) <= 1


def test_leaving_the_waveform_removes_the_bar_and_restores_the_pointer(ui):
    page, _s, _p, paths, _l = ui
    move(page, at(page, paths[0], 0.5))
    table = page._table
    r = table.row_for_key(rows_mod.row_key(paths[0]))
    track = table.visualRect(table.model().index(r, page.COL_TRACK)).center()
    move(page, track)
    assert table.viewport().cursor().shape() != Qt.CursorShape.BlankCursor
    assert not columns_with(shot(page, paths[0])[1], WHITE)
    move(page, at(page, paths[0], 0.5))
    leave(page)
    assert table.viewport().cursor().shape() != Qt.CursorShape.BlankCursor
    assert not columns_with(shot(page, paths[0])[1], WHITE)


@pytest.mark.parametrize("data", [
    None,                                   # wird noch gelesen
    wave(status=wf.STATUS_NO_WAVEFORM),     # Serato hat noch nicht analysiert
    wave(status=wf.STATUS_MISSING, cues=()),
    wave(status=wf.STATUS_UNREADABLE, cues=()),
])
def test_cells_without_a_waveform_show_no_bar_and_a_click_does_nothing(ui, data):
    page, service, player, paths, logs = ui
    service.waveform_ready.emit(rows_mod.row_key(paths[2]), data)
    QCoreApplication.processEvents()
    pos = at(page, paths[2], 0.5)
    move(page, pos)
    assert page._table.viewport().cursor().shape() != Qt.CursorShape.BlankCursor
    assert not columns_with(shot(page, paths[2])[1], WHITE)
    click(page, pos)
    assert player.current_path() == ""
    assert logs == []


# ---------------------------------------------------------------------------
# Klick spielt ab der Stelle
# ---------------------------------------------------------------------------

def test_a_click_plays_the_track_from_that_point(ui):
    page, _s, player, paths, _l = ui
    click(page, at(page, paths[1], 0.25))
    assert player.current_path() == paths[1]
    assert player.is_playing()
    player.fakes[-1].durationChanged.emit(200_000)
    got = seeks(player)
    assert got and abs(got[-1] - 50_000) <= 200_000 / 200, got


def test_a_click_on_a_cue_line_lands_on_the_cue(ui):
    """Die Cue-Linien stehen nach derselben Rechnung: ein Klick auf die Linie
    des Cues bei 0:30 (200-s-Track) startet bei 0:30."""
    page, _s, player, paths, _l = ui
    _cell, rect = wave_rect(page, paths[0])
    x = rect.left() + serato_tags.cue_x(30_000, 200.0, rect.width())
    click(page, QPoint(x, rect.center().y()))
    player.fakes[-1].durationChanged.emit(200_000)
    assert abs(seeks(player)[-1] - 30_000) <= 1, seeks(player)


def test_x_fraction_is_the_inverse_of_cue_x():
    for width in (50, 170, 239, 600):
        for ms in (0, 30_000, 123_456, 200_000):
            x = serato_tags.cue_x(ms, 200.0, width)
            assert abs(serato_tags.x_fraction(x, width) * 200_000 - ms) <= 200_000 / (width - 1) / 2 + 1
    assert serato_tags.x_fraction(-5, 100) == 0.0
    assert serato_tags.x_fraction(500, 100) == 1.0
    assert serato_tags.x_fraction(0, 1) == 0.0


def test_the_same_track_only_jumps(ui):
    page, _s, player, paths, _l = ui
    click(page, at(page, paths[0], 0.1))
    fake = player.fakes[-1]
    fake.durationChanged.emit(100_000)
    fake.calls.clear()
    click(page, at(page, paths[0], 0.6))
    assert not [c for c in fake.calls if c.startswith("setSource")], fake.calls
    assert abs(seeks(player)[-1] - 60_000) <= 100_000 / 200


def test_the_queue_is_the_visible_rows_in_view_order(ui):
    page, _s, player, paths, _l = ui
    table = page._table
    table.setRowHidden(table.row_for_key(rows_mod.row_key(paths[2])), True)
    click(page, at(page, paths[0], 0.5))
    order = [table.row_key(r) for r in range(table.rowCount()) if not table.isRowHidden(r)]
    assert [rows_mod.row_key(p) for p in player.queue()] == order
    assert rows_mod.row_key(paths[2]) not in [rows_mod.row_key(p) for p in player.queue()]


def test_the_click_leaves_the_selection_and_the_current_cell_alone(ui):
    page, _s, player, paths, _l = ui
    table = page._table
    from tests.test_autocue_page import select
    select(page, paths[1], paths[2])
    current = table.model().index(table.row_for_key(rows_mod.row_key(paths[2])), page.COL_GENRE)
    table.selectionModel().setCurrentIndex(current, table.selectionModel().SelectionFlag.NoUpdate)
    before = sorted(page._selected_keys())
    pos = at(page, paths[0], 0.4)
    send(page, QEvent.Type.MouseButtonPress, pos)
    move(page, at(page, paths[0], 0.6), buttons=Qt.MouseButton.LeftButton)   # Wackler beim Klicken
    send(page, QEvent.Type.MouseButtonRelease, at(page, paths[0], 0.6), buttons=Qt.MouseButton.NoButton)
    assert player.current_path() == paths[0]
    assert sorted(page._selected_keys()) == before
    assert table.currentIndex() == current
    # Auch auf einer ausgewaehlten Zeile zieht der Klick die Auswahl nicht zusammen.
    click(page, at(page, paths[1], 0.4))
    assert sorted(page._selected_keys()) == before
    assert table.currentIndex() == current


def test_double_click_on_rows_still_plays_nothing(ui):
    page, _s, player, paths, _l = ui
    table = page._table
    r = table.row_for_key(rows_mod.row_key(paths[0]))
    pos = table.visualRect(table.model().index(r, page.COL_TRACK)).center()
    send(page, QEvent.Type.MouseButtonPress, pos)
    send(page, QEvent.Type.MouseButtonRelease, pos, buttons=Qt.MouseButton.NoButton)
    send(page, QEvent.Type.MouseButtonDblClick, pos)
    send(page, QEvent.Type.MouseButtonRelease, pos, buttons=Qt.MouseButton.NoButton)
    assert player.current_path() == ""


def test_a_double_click_in_the_waveform_just_plays_from_there(ui):
    """Der zweite Klick eines schnellen Doppelklicks in die Waveform ist ein
    weiterer Klick an seine Stelle — kein Auswaehlen, nichts anderes."""
    page, _s, player, paths, _l = ui
    before = sorted(page._selected_keys())
    pos = at(page, paths[0], 0.5)
    click(page, pos)
    send(page, QEvent.Type.MouseButtonDblClick, pos)
    send(page, QEvent.Type.MouseButtonRelease, pos, buttons=Qt.MouseButton.NoButton)
    assert player.current_path() == paths[0]
    assert sorted(page._selected_keys()) == before


def test_a_click_with_ctrl_is_still_a_click_on_the_waveform(ui):
    """Strg/Umschalt+Klick in der Waveform spielt ebenso (die Auswahl macht
    man in den anderen Spalten)."""
    page, _s, player, paths, _l = ui
    before = sorted(page._selected_keys())
    pos = at(page, paths[0], 0.5)
    send(page, QEvent.Type.MouseButtonPress, pos, modifiers=Qt.KeyboardModifier.ControlModifier)
    send(page, QEvent.Type.MouseButtonRelease, pos, buttons=Qt.MouseButton.NoButton,
         modifiers=Qt.KeyboardModifier.ControlModifier)
    assert player.current_path() == paths[0]
    assert sorted(page._selected_keys()) == before


# ---------------------------------------------------------------------------
# Abspielposition in Echtzeit
# ---------------------------------------------------------------------------

def test_the_position_bar_follows_the_player(ui):
    page, _s, player, paths, _l = ui
    leave(page)
    click(page, at(page, paths[0], 0.0))
    leave(page)
    fake = player.fakes[-1]
    fake.durationChanged.emit(200_000)
    fake.positionChanged.emit(50_000)
    QCoreApplication.processEvents()
    cell, rect = wave_rect(page, paths[0])
    _c, img = shot(page, paths[0])
    xs = columns_with(img, GREEN, tol=30)
    want = rect.left() - cell.left() + int(round(0.25 * (rect.width() - 1)))
    assert xs and abs(xs[0] - want) <= 1 and max(xs) - min(xs) <= 2, (xs, want)
    assert full_height(img, xs[0], GREEN, tol=30)
    fake.positionChanged.emit(150_000)
    QCoreApplication.processEvents()
    xs = columns_with(shot(page, paths[0])[1], GREEN, tol=30)
    want = rect.left() - cell.left() + int(round(0.75 * (rect.width() - 1)))
    assert xs and abs(xs[0] - want) <= 1
    # Andere Zeilen zeigen keinen Positionsbalken.
    assert not columns_with(shot(page, paths[1])[1], GREEN, tol=30)


def test_mouse_bar_and_position_bar_can_be_seen_together(ui):
    page, _s, player, paths, _l = ui
    click(page, at(page, paths[0], 0.2))
    fake = player.fakes[-1]
    fake.durationChanged.emit(100_000)
    fake.positionChanged.emit(20_000)
    move(page, at(page, paths[0], 0.8))
    img = shot(page, paths[0])[1]
    assert columns_with(img, WHITE) and columns_with(img, GREEN, tol=30)


def test_playback_started_elsewhere_moves_the_bar_to_its_row(ui):
    page, _s, player, paths, _l = ui
    player.play(paths[1])                      # z.B. ueber Weiter im Player
    fake = player.fakes[-1]
    fake.durationChanged.emit(100_000)
    fake.positionChanged.emit(50_000)
    QCoreApplication.processEvents()
    assert columns_with(shot(page, paths[1])[1], GREEN, tol=30)
    player.play(paths[0])
    fake.durationChanged.emit(100_000)
    fake.positionChanged.emit(10_000)
    QCoreApplication.processEvents()
    assert not columns_with(shot(page, paths[1])[1], GREEN, tol=30)
    assert columns_with(shot(page, paths[0])[1], GREEN, tol=30)


def test_pause_keeps_the_bar_and_unloading_removes_it(ui):
    page, _s, player, paths, _l = ui
    player.play(paths[0])
    fake = player.fakes[-1]
    fake.durationChanged.emit(100_000)
    fake.positionChanged.emit(40_000)
    player.toggle()                            # Pause
    QCoreApplication.processEvents()
    assert not player.is_playing()
    assert columns_with(shot(page, paths[0])[1], GREEN, tol=30)
    player.release()
    QCoreApplication.processEvents()
    assert not columns_with(shot(page, paths[0])[1], GREEN, tol=30)


def test_a_page_attached_later_shows_the_running_track(app, files, player):
    """Seite neu gebaut (Sprachwechsel) waehrend ein Track spielt: der Balken
    steht sofort, nicht erst beim naechsten Positions-Tick."""
    lib, paths = files
    player.play(paths[0])
    fake = player.fakes[-1]
    fake.durationChanged.emit(100_000)
    fake.positionChanged.emit(50_000)
    page = AutoCuePage()
    try:
        page.attach_autocue(WaveService(snap(), build(lib, paths)))
        page.attach_preview_player(player)
        assert page._wave_delegate.playhead() == (rows_mod.row_key(paths[0]), 0.5)
    finally:
        _dispose(page)


def test_only_the_affected_cell_is_repainted_and_no_column_is_refitted(ui, monkeypatch):
    page, _s, player, paths, _l = ui
    leave(page)
    player.play(paths[0])
    fake = player.fakes[-1]
    fake.durationChanged.emit(200_000)
    table = page._table
    widths = [table.columnWidth(c) for c in range(table.columnCount())]
    updates = []
    viewport = table.viewport()
    monkeypatch.setattr(viewport, "update", lambda *a: updates.append(a))
    refits = []
    monkeypatch.setattr(table, "resizeColumnsToContents", lambda: refits.append(1))
    monkeypatch.setattr(table, "_autosize_auto_cols", lambda: refits.append(2))
    fake.positionChanged.emit(100_000)
    QCoreApplication.processEvents()
    cell, _rect = wave_rect(page, paths[0])
    assert updates, "die Zelle wird neu gezeichnet"
    assert all(len(a) == 1 and a[0] == cell for a in updates), updates
    assert refits == []
    assert [table.columnWidth(c) for c in range(table.columnCount())] == widths
    # Dieselbe Pixelspalte: gar nichts neu zeichnen.
    updates.clear()
    fake.positionChanged.emit(100_100)
    QCoreApplication.processEvents()
    assert updates == []


def test_mouse_moves_do_not_touch_files(ui, monkeypatch):
    page, service, _p, paths, _l = ui
    touched = []
    monkeypatch.setattr(os.path, "isfile", lambda p: touched.append(p) or True)
    monkeypatch.setattr(wf, "read_wave", lambda *a, **k: touched.append(a), raising=False)
    calls = len(service.calls)
    for f in (0.1, 0.3, 0.5, 0.7):
        move(page, at(page, paths[0], f))
    leave(page)
    assert touched == []
    assert len(service.calls) == calls, "kein Nachfordern beim Dienst"


# ---------------------------------------------------------------------------
# Sperren und fehlender Player
# ---------------------------------------------------------------------------

def test_during_a_run_nothing_plays_and_the_log_says_why(ui):
    page, service, player, paths, logs = ui
    service.push(snap(writing=(1, 3)))
    QCoreApplication.processEvents()
    pos = at(page, paths[0], 0.5)
    move(page, pos)
    assert page._table.viewport().cursor().shape() == Qt.CursorShape.BlankCursor, "der Balken folgt trotzdem"
    click(page, pos)
    assert player.current_path() == ""
    assert logs and "nach dem Lauf" in logs[-1] and NAMES[0] in logs[-1]


def test_a_file_the_run_has_claimed_is_not_played(ui):
    page, _s, player, paths, logs = ui
    pp.lock_paths([paths[0]])
    try:
        click(page, at(page, paths[0], 0.5))
    finally:
        pp.unlock_paths([paths[0]])
    assert player.current_path() == ""


def test_without_a_player_nothing_is_opened_externally(ui, _no_external):
    page, _s, _player, paths, logs = ui
    pp.set_active_player(None)
    click(page, at(page, paths[0], 0.5))
    assert _no_external == []
    assert logs and NAMES[0] in logs[-1]
    assert logs[-1] == i18n.t("Abspielen nicht möglich – der eingebaute Player ist nicht verfügbar: {name}").format(
        name=NAMES[0])


def test_without_audio_nothing_is_opened_externally(app, files, monkeypatch, _no_external):
    monkeypatch.setattr(pp, "Config", _Cfg)

    def broken(parent):
        raise RuntimeError("kein QtMultimedia")

    player = pp.PreviewPlayer(backend_factory=broken, devices_source=lambda: [])
    pp.set_active_player(player)
    lib, paths = files
    page = AutoCuePage()
    logs = []
    page.log_signal.connect(lambda module, msg, level, track: logs.append(msg))
    try:
        service = WaveService(snap(), build(lib, paths))
        page.attach_autocue(service)
        page.resize(1500, 700)
        page.show()
        QCoreApplication.processEvents()
        service.waveform_ready.emit(rows_mod.row_key(paths[0]), wave(cues=CUES))
        QCoreApplication.processEvents()
        click(page, at(page, paths[0], 0.5))
        assert _no_external == []
        assert logs and NAMES[0] in logs[-1]
    finally:
        _dispose(page)
        player._volume_save_timer.stop()
        player.deleteLater()


def test_new_texts_have_english_mappings():
    assert "Abspielen nicht möglich – der eingebaute Player ist nicht verfügbar: {name}" in i18n._EN


# ---------------------------------------------------------------------------
# Nachtrag 01.12.2026: Library-Datei am Track-Ende freigeben
# ---------------------------------------------------------------------------

def _end_of_media(player):
    from PySide6.QtMultimedia import QMediaPlayer
    fake = player.fakes[-1]
    fake.durationChanged.emit(200_000)
    fake.positionChanged.emit(199_000)
    fake.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)
    QCoreApplication.processEvents()


def test_a_waveform_track_lets_go_of_the_library_file_at_its_end(ui):
    """Ort: gui/widgets/preview_player.py _on_media_status (+ autocue_page
    _play_wave). Ursache: am Track-Ende spulte der Player nur
    zurueck und hielt die ueber die Waveform geladene LIBRARY-Datei weiter
    offen (bis ein anderer Track kam oder die App endete). Ein autocue-Lauf
    von der Befehlszeile (Quelle "cli") holt sie nicht ueber claim_files
    frei — unter Windows scheitert das Ersetzen der Datei. Jetzt: ist ein
    ueber die Waveform gestarteter Track zu Ende, laesst der Player die Datei
    los (Quelle leer, Leiste weg, gruener Balken weg)."""
    page, _s, player, paths, _l = ui
    click(page, at(page, paths[1], 0.5))
    assert player.current_path() == paths[1]
    _end_of_media(player)
    assert player.current_path() == ""
    assert player._held_paths() == []
    assert player.fakes[-1].calls[-1] == "setSource:"
    assert not player.isVisible()
    assert page._wave_delegate.playhead() is None


def test_next_from_the_waveform_queue_also_lets_go_at_the_end(ui):
    """Weiter im Player aus der Auto-Cue-Warteschlange laedt wieder eine
    Library-Datei: auch die wird am Track-Ende freigegeben (gleiche Ursache
    wie oben)."""
    page, _s, player, paths, _l = ui
    click(page, at(page, paths[0], 0.5))
    assert player.next_track()
    assert player.current_path() == paths[1]
    _end_of_media(player)
    assert player.current_path() == ""
