"""Module in der Navigation mit der Maus umsortieren (gui/widgets/nav_drag.py).

Anforderung (30.11.2026): Die Module in der Leiste oben lassen sich direkt
dort verschieben, und die Reihenfolge wird dauerhaft gespeichert - statt
ueber die Einstellungen.

Hier der Event-Filter NavDrag an einer kleinen Leiste aus festen Knoepfen
(kein Hauptfenster): Klick bleibt Klick, Ziehen sortiert sofort um, Loslassen
meldet dropped (nur bei geaenderter Reihenfolge) und klickt nicht, Esc nimmt
zurueck, ein verlorenes Loslassen (Fokus weg) gilt als Loslassen. Die
Mausereignisse werden mit globalen Koordinaten gebaut und direkt an den
gedrueckten Knopf geschickt — so wie Qt sie waehrend eines gehaltenen
Mausknopfs zustellt (der gedrueckte Knopf haelt die Maus).

Der Durchstich durchs Hauptfenster (Topbar, Seitenleiste, Speichern) steht
in tests/test_main_window_module_order.py.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_nav_drag.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFocusEvent, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from musicautomate.gui.widgets.nav_drag import NavDrag, drop_slot

LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton
NONE = Qt.MouseButton.NoButton


# ---------------------------------------------------------------------------
# Mausereignisse (auch von tests/test_main_window_module_order.py benutzt)
# ---------------------------------------------------------------------------

def _mouse(widget, kind, where: QPoint, button, buttons) -> None:
    """Ein Mausereignis an der GLOBALEN Stelle where an widget schicken (die
    lokale Stelle wird jetzt berechnet — der Knopf kann gewandert sein)."""
    local = widget.mapFromGlobal(where)
    QApplication.sendEvent(widget, QMouseEvent(
        kind, QPointF(local), QPointF(where), button, buttons, Qt.KeyboardModifier.NoModifier))


def center(widget) -> QPoint:
    return widget.mapToGlobal(widget.rect().center())


def press(widget, where: QPoint | None = None, button=LEFT) -> QPoint:
    where = center(widget) if where is None else where
    _mouse(widget, QEvent.Type.MouseButtonPress, where, button, button)
    return where


def move(widget, where: QPoint, buttons=LEFT) -> None:
    _mouse(widget, QEvent.Type.MouseMove, where, NONE, buttons)


def release(widget, where: QPoint, button=LEFT) -> None:
    _mouse(widget, QEvent.Type.MouseButtonRelease, where, button, NONE)


def drag(widget, to: QPoint, *, steps: int = 6) -> QPoint:
    """Knopf in der Mitte fassen und in steps Schritten nach to ziehen (ohne
    loszulassen). Liefert to."""
    start = press(widget)
    for i in range(1, steps + 1):
        move(widget, QPoint(start.x() + (to.x() - start.x()) * i // steps,
                            start.y() + (to.y() - start.y()) * i // steps))
    return to


def pump() -> None:
    QCoreApplication.processEvents()


# ---------------------------------------------------------------------------
# Kleine Leiste mit festen Knoepfen
# ---------------------------------------------------------------------------

class _Host(QWidget):
    """Das "Fenster" der Leiste: merkt sich Tasten, die bis zu ihm durchkommen
    (im Hauptfenster oeffnet Esc dort "Programm beenden?")."""

    def __init__(self):
        super().__init__()
        self.keys: list = []

    def keyPressEvent(self, event):
        self.keys.append(event.key())


class Bar:
    def __init__(self, sizes=(100, 100, 100, 100), vertical=False):
        self.vertical = vertical
        self.host = _Host()
        self.layout = (QVBoxLayout if vertical else QHBoxLayout)(self.host)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)
        self.buttons = []
        self.clicked: list[str] = []
        for i, size in enumerate(sizes):
            b = QPushButton(f"M{i}")
            b.setFixedSize(*((120, size) if vertical else (size, 40)))
            b.clicked.connect(lambda _checked=False, name=f"M{i}": self.clicked.append(name))
            self.layout.addWidget(b)
            self.buttons.append(b)
        self.layout.addStretch()
        self.order = list(self.buttons)
        self.reorders: list[list[str]] = []
        self.drops = 0
        self.drag = NavDrag(lambda: list(self.order), self._reorder, self.host, vertical=vertical)
        self.drag.dropped.connect(self._on_dropped)
        for b in self.buttons:
            self.drag.install(b)
        self.host.resize(*((200, 900) if vertical else (900, 60)))
        self.host.show()
        pump()

    def _reorder(self, buttons) -> None:
        self.order = list(buttons)
        self.reorders.append(self.names())
        for b in buttons:
            self.layout.removeWidget(b)
        for i, b in enumerate(buttons):
            self.layout.insertWidget(i, b)
        self.layout.activate()

    def _on_dropped(self) -> None:
        self.drops += 1

    def names(self) -> list[str]:
        return [b.text() for b in self.order]

    def at(self, pos: int) -> QPoint:
        """Globale Stelle auf der Achse der Leiste (quer dazu die Mitte)."""
        origin = self.host.mapToGlobal(QPoint(0, 0))
        if self.vertical:
            return QPoint(origin.x() + 60, origin.y() + pos)
        return QPoint(origin.x() + pos, origin.y() + 20)

    def close(self) -> None:
        self.host.close()
        self.host.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def bar(app):
    b = Bar()
    yield b
    b.close()


# ---------------------------------------------------------------------------
# Zielplatz (reine Funktion)
# ---------------------------------------------------------------------------

def test_drop_slot_counts_the_other_buttons_whose_centre_lies_before_the_pointer():
    centres = [50, 150, 250]
    assert drop_slot(centres, -400) == 0
    assert drop_slot(centres, 49) == 0
    assert drop_slot(centres, 51) == 1
    assert drop_slot(centres, 200) == 2
    assert drop_slot(centres, 9999) == 3
    assert drop_slot([], 10) == 0


def test_drop_slot_keeps_the_place_while_the_pointer_is_exactly_on_a_centre():
    # Genau auf der Mitte zaehlt der Nachbar noch nicht: kein Wechsel.
    assert drop_slot([50, 150], 150) == 1
    assert drop_slot([50, 150], 50) == 0


# ---------------------------------------------------------------------------
# Klick bleibt Klick
# ---------------------------------------------------------------------------

def test_a_plain_click_still_clicks_and_moves_nothing(bar):
    b = bar.buttons[1]
    where = press(b)
    release(b, where)
    assert bar.clicked == ["M1"]
    assert bar.reorders == [] and bar.drops == 0
    assert bar.names() == ["M0", "M1", "M2", "M3"]


def test_a_small_wobble_below_the_drag_distance_is_still_a_click(bar):
    b = bar.buttons[1]
    where = press(b)
    wobble = QPoint(where.x() + QApplication.startDragDistance() - 1, where.y())
    move(b, wobble)
    assert b.isDown(), "noch kein Ziehen: der Knopf bleibt gedrueckt"
    release(b, wobble)
    assert bar.clicked == ["M1"]
    assert bar.reorders == [] and bar.drops == 0


def test_moving_across_the_bar_only_counts_along_its_axis(bar):
    """Hoch/runter in einer waagerechten Leiste ist kein Ziehen."""
    b = bar.buttons[1]
    where = press(b)
    move(b, QPoint(where.x(), where.y() + 300))
    move(b, where)
    release(b, where)
    assert bar.reorders == [] and bar.drops == 0
    assert bar.clicked == ["M1"]


def test_the_right_mouse_button_drags_nothing(bar):
    b = bar.buttons[0]
    press(b, button=RIGHT)
    move(b, bar.at(360), buttons=RIGHT)
    release(b, bar.at(360), button=RIGHT)
    assert bar.reorders == [] and bar.drops == 0 and bar.clicked == []


# ---------------------------------------------------------------------------
# Ziehen
# ---------------------------------------------------------------------------

def test_dragging_past_the_neighbours_centre_swaps_immediately(bar):
    b = bar.buttons[0]
    press(b)                       # M0 = 0..100, M1 = 100..200 (Mitte 150)
    move(b, bar.at(140))
    assert bar.names() == ["M0", "M1", "M2", "M3"], "Mitte des Nachbarn noch nicht ueberschritten"
    move(b, bar.at(160))
    assert bar.names() == ["M1", "M0", "M2", "M3"]
    assert bar.reorders == [["M1", "M0", "M2", "M3"]]
    assert bar.buttons[1].geometry().x() == 0 and b.geometry().x() == 100, "Layout sofort nachgezogen"
    assert bar.drops == 0, "gespeichert wird erst beim Loslassen"


def test_dropping_reports_once_and_does_not_click(bar):
    b = bar.buttons[0]
    to = drag(b, bar.at(260))
    assert bar.names() == ["M1", "M2", "M0", "M3"]
    release(b, to)
    assert bar.drops == 1
    assert bar.clicked == [], "Ziehen wechselt die Seite nicht"
    assert not b.isDown()


def test_the_button_follows_the_pointer_in_both_directions(bar):
    b = bar.buttons[3]
    press(b)
    move(b, bar.at(10))
    assert bar.names() == ["M3", "M0", "M1", "M2"]
    move(b, bar.at(390))
    assert bar.names() == ["M0", "M1", "M2", "M3"]
    release(b, bar.at(390))
    assert bar.drops == 0, "wieder am alten Platz: nichts zu speichern"
    assert bar.clicked == []


def test_the_pointer_may_leave_the_bar(bar):
    b = bar.buttons[1]
    press(b)
    move(b, bar.at(-5000))
    assert bar.names() == ["M1", "M0", "M2", "M3"]
    move(b, bar.at(5000))
    assert bar.names() == ["M0", "M2", "M3", "M1"]
    release(b, bar.at(5000))
    assert bar.drops == 1


def test_no_flip_flop_between_buttons_of_different_width(app):
    """Schmaler Knopf an einem breiten vorbei: nach dem Wechsel liegt die
    Mitte des breiten weit links vom Zeiger — kleine Bewegungen tauschen
    nicht zurueck."""
    bar = Bar(sizes=(60, 200, 60))
    try:
        b = bar.buttons[0]
        press(b)                    # M1 = 60..260, Mitte 160
        move(b, bar.at(165))
        assert bar.names() == ["M1", "M0", "M2"]     # M1 jetzt 0..200, Mitte 100
        for x in (160, 150, 130, 105, 165, 170):
            move(b, bar.at(x))
        assert bar.reorders == [["M1", "M0", "M2"]], "kein Hin und Her"
        move(b, bar.at(95))
        assert bar.names() == ["M0", "M1", "M2"]
        release(b, bar.at(95))
        assert bar.drops == 0
    finally:
        bar.close()


def test_while_dragging_the_button_is_not_down_and_shows_a_grabbing_hand(bar):
    b = bar.buttons[0]
    press(b)
    assert b.isDown()
    move(b, bar.at(160))
    assert not b.isDown()
    assert b.cursor().shape() == Qt.CursorShape.ClosedHandCursor
    release(b, bar.at(160))
    assert not b.testAttribute(Qt.WidgetAttribute.WA_SetCursor), "Zeiger wieder wie vorher"


def test_a_vertical_bar_drags_along_y(app):
    bar = Bar(sizes=(50, 50, 50), vertical=True)
    try:
        b = bar.buttons[0]
        where = press(b)
        move(b, QPoint(where.x() + 400, where.y()))          # quer: nichts
        assert bar.reorders == []
        move(b, bar.at(80))                                   # M1 = 50..100, Mitte 75
        assert bar.names() == ["M1", "M0", "M2"]
        move(b, bar.at(140))
        assert bar.names() == ["M1", "M2", "M0"]
        release(b, bar.at(140))
        assert bar.drops == 1 and bar.clicked == []
    finally:
        bar.close()


def test_after_a_drag_the_next_click_works_again(bar):
    b = bar.buttons[0]
    to = drag(b, bar.at(160))
    release(b, to)
    where = press(b)
    release(b, where)
    assert bar.clicked == ["M0"]
    assert bar.drops == 1


# ---------------------------------------------------------------------------
# Abbrechen und verlorenes Loslassen
# ---------------------------------------------------------------------------

def _key(widget, key) -> None:
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))


def test_escape_puts_the_button_back_and_saves_nothing(bar):
    b = bar.buttons[0]
    drag(b, bar.at(260))
    assert bar.names() == ["M1", "M2", "M0", "M3"]
    _key(b, Qt.Key.Key_Escape)
    assert bar.names() == ["M0", "M1", "M2", "M3"]
    assert not b.testAttribute(Qt.WidgetAttribute.WA_SetCursor)
    # Die Maustaste ist noch unten: weiteres Bewegen zieht nicht mehr, und das
    # Loslassen (auch ueber dem Knopf) klickt nicht.
    move(b, bar.at(360))
    assert bar.names() == ["M0", "M1", "M2", "M3"]
    release(b, center(b))
    assert bar.drops == 0 and bar.clicked == []


def test_escape_without_a_drag_is_left_to_qt(bar):
    """Ohne Ziehen schluckt der Filter Esc nicht: es gilt Qts eigenes
    Verhalten (Esc nimmt einen gedrueckten Knopf zurueck, kein Klick)."""
    b = bar.buttons[0]
    press(b)
    assert b.isDown()
    _key(b, Qt.Key.Key_Escape)
    assert not b.isDown(), "QAbstractButton hat Esc bekommen"
    release(b, center(b))
    assert bar.clicked == [] and bar.reorders == [] and bar.drops == 0
    where = press(b)
    release(b, where)
    assert bar.clicked == ["M0"], "der naechste Klick geht wieder"


@pytest.mark.parametrize("lost", ["focus", "window"])
def test_a_lost_release_counts_as_a_drop(bar, lost):
    """Alt+Tab mitten im Ziehen: das Loslassen kommt nie an. Was man sieht,
    gilt — und wird gespeichert."""
    b = bar.buttons[0]
    drag(b, bar.at(160))
    if lost == "focus":
        QApplication.sendEvent(b, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.ActiveWindowFocusReason))
    else:
        QApplication.sendEvent(b, QEvent(QEvent.Type.WindowDeactivate))
    assert bar.drops == 1
    assert not b.testAttribute(Qt.WidgetAttribute.WA_SetCursor)
    # Kommt das Loslassen doch noch: nichts doppelt, kein Klick.
    move(b, bar.at(360))
    release(b, bar.at(360))
    assert bar.names() == ["M1", "M0", "M2", "M3"]
    assert bar.drops == 1 and bar.clicked == []


def test_a_new_press_ends_a_drag_whose_release_never_came(bar):
    b, other = bar.buttons[0], bar.buttons[3]
    drag(b, bar.at(160))               # Loslassen geht verloren
    where = press(other)
    assert bar.drops == 1, "der alte Zug ist abgeschlossen"
    assert not b.testAttribute(Qt.WidgetAttribute.WA_SetCursor)
    release(other, where)
    assert bar.clicked == ["M3"]


def test_focus_loss_without_a_drag_changes_nothing(bar):
    b = bar.buttons[0]
    QApplication.sendEvent(b, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
    QApplication.sendEvent(b, QEvent(QEvent.Type.WindowDeactivate))
    assert bar.drops == 0 and bar.reorders == []


def test_a_button_that_is_not_part_of_the_order_is_never_dragged(bar):
    """Der Filter haengt nur an Modul-Knoepfen; ein Knopf, den buttons() nicht
    (mehr) nennt, bleibt ein normaler Knopf."""
    stray = bar.buttons[3]
    bar.order = bar.buttons[:3]
    press(stray)
    move(stray, bar.at(10))
    release(stray, bar.at(10))
    assert bar.reorders == [] and bar.drops == 0


# ---------------------------------------------------------------------------
# Review 30.11.2026
# ---------------------------------------------------------------------------

def test_a_click_with_a_wobble_beyond_the_drag_distance_still_clicks(bar):
    """nav_drag.py (Stand vor dem Fix: _begin setzte den
    Knopf sofort auf "nicht gedrueckt", das Loslassen klickte nie): Windows
    meldet als Zieh-Schwelle nur wenige Pixel — ein Klick mit kleinem
    Verwackeln wechselte die Seite nicht, obwohl nichts umsortiert wurde.
    Solange der Knopf seinen Platz nicht gewechselt hat, ist das Loslassen
    ueber dem Knopf ein Klick."""
    b = bar.buttons[1]
    where = press(b)
    wobble = QPoint(where.x() + QApplication.startDragDistance() + 3, where.y())
    move(b, wobble)
    release(b, wobble)
    assert bar.clicked == ["M1"]
    assert bar.reorders == [] and bar.drops == 0
    assert not b.testAttribute(Qt.WidgetAttribute.WA_SetCursor)


def test_leaving_the_button_without_reaching_a_neighbour_is_no_click(bar):
    b = bar.buttons[1]                      # M1 = 100..200, Mitte von M2 = 250
    where = press(b)
    off = QPoint(where.x() + 45, where.y() + 200)     # unter der Leiste, kein Platzwechsel
    move(b, off)
    release(b, off)
    assert bar.clicked == [] and bar.reorders == [] and bar.drops == 0
    assert not b.isDown()


def test_a_drag_that_ends_where_it_began_is_still_no_click(bar):
    """Gezogen und zurueckgezogen ist kein Klick (nur das Verwackeln OHNE
    Platzwechsel ist einer)."""
    b = bar.buttons[0]
    press(b)
    move(b, bar.at(160))
    move(b, bar.at(40))
    assert bar.names() == ["M0", "M1", "M2", "M3"]
    release(b, bar.at(40))
    assert bar.clicked == [] and bar.drops == 0


def test_repeated_escape_after_cancelling_does_not_reach_the_window(bar):
    """Nach Esc war der Zug beendet, die Maustaste aber
    noch unten — das zweite Esc (Tastenwiederholung beim Festhalten) lief
    bis zum Fenster durch, im Hauptfenster oeffnete es "Programm beenden?"."""
    b = bar.buttons[0]
    b.setFocus()
    drag(b, bar.at(260))
    _key(b, Qt.Key.Key_Escape)
    assert bar.names() == ["M0", "M1", "M2", "M3"]
    _key(b, Qt.Key.Key_Escape)
    _key(b, Qt.Key.Key_Escape)
    assert bar.host.keys == [], "Esc bleibt beim Knopf, solange die Maustaste unten ist"
    release(b, center(b))
    assert bar.clicked == [] and bar.drops == 0
    _key(b, Qt.Key.Key_Escape)
    assert bar.host.keys == [Qt.Key.Key_Escape], "nach dem Loslassen gehoert Esc wieder dem Fenster"


def test_escape_is_not_swallowed_for_good_after_a_lost_release(bar):
    """Nach Esc und verlorenem Loslassen (Fokus weg) darf Esc nicht dauerhaft
    am Knopf haengen bleiben."""
    b = bar.buttons[0]
    drag(b, bar.at(260))
    _key(b, Qt.Key.Key_Escape)
    QApplication.sendEvent(b, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.ActiveWindowFocusReason))
    _key(b, Qt.Key.Key_Escape)
    assert bar.host.keys == [Qt.Key.Key_Escape]


def test_grabbing_right_after_a_click_drags_too(bar):
    """INFO: der zweite Druck innerhalb der Doppelklick-Zeit kommt als
    MouseButtonDblClick an — das Ziehen direkt nach einem Klick tat nichts."""
    b = bar.buttons[0]
    where = press(b)
    release(b, where)
    _mouse(b, QEvent.Type.MouseButtonDblClick, where, LEFT, LEFT)
    move(b, bar.at(160))
    assert bar.names() == ["M1", "M0", "M2", "M3"]
    release(b, bar.at(160))
    assert bar.drops == 1
    assert bar.clicked == ["M0"], "nur der erste Klick"
