"""Module in der Navigation mit der Maus umsortieren (30.11.2026).

Anforderung (30.11.2026): die Module direkt in der Leiste oben verschieben,
die Reihenfolge bleibt gespeichert — statt ueber die Liste in den
Einstellungen (Einstellungen > Modul-Reihenfolge vom 12.11.2026, entfernt).

NavDrag ist ein Event-Filter auf den Modul-Knoepfen der Navigation (Tabs
oben; mit vertical=True die Seitenleiste):

* Klick bleibt Klick. Erst wenn der Zeiger bei gehaltener linker Maustaste
  QApplication.startDragDistance() ENTLANG der Leiste zurueckgelegt hat,
  beginnt das Ziehen — und solange der Knopf dabei seinen Platz nicht
  gewechselt hat, ist das Loslassen ueber dem Knopf weiter ein Klick
  (Windows meldet als Schwelle nur wenige Pixel: ein Klick mit kleinem
  Verwackeln darf nicht verloren gehen). Auch der zweite Druck eines
  Doppelklicks (MouseButtonDblClick) faengt einen Zug an.
* Beim Ziehen springt der Knopf sofort an den Platz unter dem Zeiger:
  drop_slot() zaehlt die anderen Knoepfe, deren Mitte vor dem Zeiger liegt.
  Jede Aenderung geht an reorder(knoepfe) — der Besitzer (MainWindow) haengt
  die Knoepfe um und zieht das Layout SOFORT nach (layout.activate()), denn
  das naechste Mausereignis misst wieder an den Knopf-Geometrien.
* Loslassen: dropped, wenn die Reihenfolge anders ist als beim Anfassen
  (der Besitzer speichert). Kein Klick — Umsortieren wechselt die Seite
  nicht (der Knopf ist dann nicht mehr "down", QAbstractButton klickt nicht).
* Esc waehrend des Ziehens: zurueck auf die Reihenfolge vom Anfassen, nichts
  wird gemeldet. Weitere Esc (Tastenwiederholung) bleiben beim Knopf, bis die
  Maustaste los ist — im Hauptfenster oeffnete Esc sonst "Programm beenden?".
* Kommt das Loslassen nie an (Alt+Tab mitten im Ziehen: der Knopf verliert
  den Fokus bzw. das Fenster wird inaktiv), gilt das als Loslassen — was man
  sieht, wird gespeichert. Ein neuer Mausdruck schliesst einen so haengen
  gebliebenen Zug ebenfalls ab.

Keine eigene Optik (styles.py bleibt unberuehrt): der Knopf bleibt im Layout,
nur der Zeiger wird zur greifenden Hand.
"""

from __future__ import annotations

from typing import Callable, Sequence

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtWidgets import QApplication

_IDLE, _PRESSED, _DRAGGING, _DONE, _CANCELLED = range(5)
# _DONE: der Zug ist abgeschlossen, weil das Loslassen verloren ging (Fokus
# weg) — kommt es doch noch, nichts mehr ziehen und nicht klicken.
# _CANCELLED: mit Esc abgebrochen, die Maustaste ist noch unten — bis zum
# Loslassen nichts mehr ziehen, nicht klicken und weitere Esc schlucken.

_LOST_RELEASE = (QEvent.Type.FocusOut, QEvent.Type.WindowDeactivate)


def drop_slot(centres: Sequence[int], pointer: int) -> int:
    """Platz des gezogenen Knopfs: so viele der ANDEREN Knoepfe liegen mit
    ihrer Mitte vor dem Zeiger (centres in Anzeige-Reihenfolge, Koordinaten
    entlang der Leiste).

    Kein Hin und Her bei verschieden breiten Knoepfen: hat der Zeiger die
    Mitte eines Nachbarn ueberschritten und ruecken beide um, liegt die neue
    Mitte des Nachbarn um die Breite des gezogenen Knopfs weiter weg — der
    Zeiger muss erst dorthin zurueck. Genau auf der Mitte aendert sich nichts.
    """
    return sum(1 for centre in centres if centre < pointer)


class NavDrag(QObject):
    """Event-Filter fuer die Modul-Knoepfe; siehe Modul-Docstring.

    buttons(): die umsortierbaren Knoepfe in Anzeige-Reihenfolge (jedes Mal
    frisch). reorder(knoepfe): dieselben Knoepfe in neuer Reihenfolge
    anordnen, Layout sofort nachziehen. dropped: Zug beendet, Reihenfolge
    geaendert."""

    dropped = Signal()

    def __init__(self, buttons: Callable[[], Sequence], reorder: Callable[[list], None],
                 parent=None, *, vertical: bool = False):
        super().__init__(parent)
        self._buttons = buttons
        self._reorder = reorder
        self._vertical = vertical
        self._state = _IDLE
        self._button = None
        self._press = 0
        self._start: list = []
        self._moved = False     # in diesem Zug hat der Knopf den Platz gewechselt

    def install(self, button) -> None:
        button.installEventFilter(self)

    def is_dragging(self) -> bool:
        return self._state == _DRAGGING

    # ------------------------------------------------------------------

    def _axis(self, point: QPoint) -> int:
        return point.y() if self._vertical else point.x()

    def eventFilter(self, obj, event) -> bool:
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if event.button() == Qt.MouseButton.LeftButton:
                # Ein Zug, dessen Loslassen nie ankam, endet spaetestens hier.
                self._finish()
                self._button = obj
                self._press = self._axis(event.globalPosition().toPoint())
                self._state = _PRESSED
            return False
        if obj is not self._button or self._state == _IDLE:
            return False
        if kind == QEvent.Type.MouseMove:
            if self._state in (_DONE, _CANCELLED):
                return True
            if not event.buttons() & Qt.MouseButton.LeftButton:
                return False
            pointer = event.globalPosition().toPoint()
            if self._state == _PRESSED:
                if abs(self._axis(pointer) - self._press) < QApplication.startDragDistance():
                    return False
                if not self._begin(obj):
                    return False
            self._move_to(obj, pointer)
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                state, moved = self._state, self._moved
                self._finish()
                self._state = _IDLE
                self._button = None
                if state == _DRAGGING and not moved:
                    # Nur verwackelt, nie den Platz gewechselt: wie ein Klick.
                    # Wieder "down" — QAbstractButton.mouseReleaseEvent klickt
                    # dann, wenn der Zeiger noch auf dem Knopf steht.
                    obj.setDown(True)
                elif state in (_DRAGGING, _DONE, _CANCELLED):
                    # Nicht mehr "down": QAbstractButton.mouseReleaseEvent
                    # raeumt seinen Druck-Zustand auf, klickt aber nicht.
                    obj.setDown(False)
            return False
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            if self._state == _DRAGGING:
                self._cancel()
                return True
            if self._state == _CANCELLED:
                return True     # Tastenwiederholung, Maustaste noch unten
            return False
        if kind in _LOST_RELEASE:
            if self._state == _DRAGGING:
                self._finish()
            elif self._state == _CANCELLED:
                self._state = _DONE     # Maustaste unbekannt: Esc nicht weiter schlucken
        return False

    # ------------------------------------------------------------------

    def _begin(self, button) -> bool:
        order = list(self._buttons())
        if not any(b is button for b in order):
            # Kein umsortierbarer Knopf (mehr): bleibt ein normaler Knopf.
            self._state = _IDLE
            self._button = None
            return False
        self._start = order
        self._moved = False
        self._state = _DRAGGING
        button.setDown(False)
        button.setCursor(Qt.CursorShape.ClosedHandCursor)
        return True

    def _move_to(self, button, pointer: QPoint) -> None:
        order = list(self._buttons())
        current = next((i for i, b in enumerate(order) if b is button), -1)
        bar = button.parentWidget()
        if current < 0 or bar is None:
            return
        others = [b for b in order if b is not button]
        slot = drop_slot([self._axis(b.geometry().center()) for b in others],
                         self._axis(bar.mapFromGlobal(pointer)))
        if slot != current:
            others.insert(slot, button)
            self._moved = True
            self._reorder(others)

    def _end_drag(self) -> list:
        """Zug beenden (Zeiger zurueck); liefert die Reihenfolge vom Anfassen."""
        start, self._start = self._start, []
        self._state = _DONE
        if self._button is not None:
            self._button.unsetCursor()
            self._button.setDown(False)
        return start

    def _finish(self) -> None:
        """Loslassen (auch ein verlorenes): melden, wenn sich etwas geaendert hat."""
        if self._state != _DRAGGING:
            return
        start = self._end_drag()
        if not _same_order(start, list(self._buttons())):
            self.dropped.emit()

    def _cancel(self) -> None:
        """Esc: zurueck auf die Reihenfolge vom Anfassen, nichts melden."""
        start = self._end_drag()
        self._state = _CANCELLED
        if not _same_order(start, list(self._buttons())):
            self._reorder(start)


def _same_order(a: Sequence, b: Sequence) -> bool:
    return len(a) == len(b) and all(x is y for x, y in zip(a, b))
