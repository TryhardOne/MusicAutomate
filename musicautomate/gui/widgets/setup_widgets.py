"""Bausteine der Einrichtungs-Dialoge (Auto-Cue, Klang-Modell der
Genre-Erkennung, 15.12.2026): Hintergrund-Auftrag, Textzeilen, Pfadzeile,
umbrechendes Haekchen und die Freigabe der Installationssperre.

Herausgeloest aus gui/widgets/autocue_setup_dialog.py, damit beide Dialoge
gleich aussehen und sich gleich verhalten; das Verhalten ist unveraendert.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QRunnable, Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QSizePolicy, QWidget


class Task(QRunnable):
    """fn() im Pool; Ergebnis (oder die Ausnahme) per done.emit."""

    def __init__(self, fn: Callable[[], Any], done):
        super().__init__()
        self._fn = fn
        self._done = done

    def run(self) -> None:
        try:
            out = self._fn()
        except Exception as exc:  # noqa: BLE001 — der Dialog zeigt es
            out = exc
        try:
            self._done(out)
        except RuntimeError:
            pass  # Dialog schon weg


def label(text: str = "", *, status: bool = False, bold: bool = False) -> QLabel:
    found = QLabel(text)
    found.setWordWrap(True)
    found.setTextInteractionFlags(Qt.TextSelectableByMouse)
    if status:
        found.setObjectName("statusLabel")
    if bold:
        font = found.font()
        font.setBold(True)
        found.setFont(font)
    return found


_BREAK_AFTER = "/\\_"


def breakable(path: str) -> str:
    """Umbruchstellen (Zeichen ohne Breite) nach Trennzeichen: QLabel bricht
    nur an Leerzeichen um — ein langer Pfad ohne Leerzeichen schob den Dialog
    sonst in die Breite."""
    return "".join(ch + "​" if ch in _BREAK_AFTER else ch for ch in path)


class PathLabel(QLabel):
    """Pfad in EINER Zeile, bei Platzmangel in der Mitte gekuerzt; der volle
    Pfad steht im Tooltip (sonst schob ein langer Library-Pfad
    schob "Anderen Ordner waehlen …" aus dem Fenster)."""

    def __init__(self):
        super().__init__()
        self._path = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(40)

    def set_path(self, path: str) -> None:
        self._path = path
        self.setToolTip(path)
        self._elide()

    def path(self) -> str:
        return self._path

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._path, Qt.ElideMiddle, max(self.width(), 1)))


class WrapCheck(QWidget):
    """Haekchen mit umbrechendem Text: QCheckBox bricht nie um — lange
    Pflichtsaetze schoben sonst den Dialog in die Breite (offscreen-Bild
    04.12.2026). box ist das Haekchen, label der Text (Klick schaltet um)."""

    def __init__(self, text: str = ""):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.box = QCheckBox()
        row.addWidget(self.box, 0, Qt.AlignTop)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.mousePressEvent = lambda _event: self.box.toggle() if self.box.isEnabled() else None
        row.addWidget(self.label, 1)
        self.setText(text)

    def setText(self, text: str, display: str | None = None) -> None:  # noqa: N802 (wie QCheckBox)
        """display: angezeigte Fassung (z. B. mit Umbruchstellen), text bleibt."""
        self._text = text
        self.label.setText(text if display is None else display)
        self.box.setAccessibleName(text)

    def text(self) -> str:
        return self._text


def released(release: Callable[[Any], None], token: Any, done: Callable[[Any], None]) -> Callable[[Any], None]:
    """done eines Installer-Auftrags, das ZUERST die Sperre des Dienstes
    freigibt (release ist thread-sicher) und dann den Dialog benachrichtigt:
    ist der Dialog schon geloescht, scheitert nur das zweite (Task faengt
    den RuntimeError) — die Sperre faellt trotzdem."""
    def finish(out: Any) -> None:
        try:
            release(token)
        except RuntimeError:
            pass  # Dienst schon weg (App beendet)
        done(out)
    return finish
