"""Einklappbares unteres Panel eines Seiten-Splitters (19.12.2026).

Anforderung (19.12.2026): Das Panel "Gefundene Upgrades" im Finder ist nicht
sichtbar, sondern nur bei Bedarf ausklappbar; dasselbe gilt fuer das Panel
"Heruntergeladene Dateien" im Downloader.

Finder und Downloader zeigen oben die Playlist und darunter ein Panel
(Finder: gefundene Upgrades, Downloader: heruntergeladene Dateien). Bis dahin
stand das Panel immer da — auch leer. CollapsiblePanel haelt es eingeklappt:
sichtbar ist nur seine Kopfzeile (Pfeil, Titel, bei Bedarf ein Vermerk wie
die Zahl der Eintraege); ein Klick darauf klappt das Panel aus, der naechste
wieder ein. Die Seite fuellt den Inhalt wie bisher, auch waehrend er
eingeklappt ist — von selbst klappt nichts aus.

Verwendung:

    panel = CollapsiblePanel(t("Titel"), inhalt, split=(700, 140),
                             show_tip=t("... anzeigen"), hide_tip=t("... ausblenden"))
    splitter.addWidget(panel)        # als UNTERER Bereich, nach dem oberen
    panel.attach(splitter)           # klappt ein und sperrt den Griff
    panel.set_note("3 neu")          # Vermerk hinter dem Titel ("" = keiner)

Tests: tests/test_collapsed_bottom_panels.py, Geometrie bei Mindestfenster-
groesse in tests/test_playlist_splitter_layout.py.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QLayout, QSizePolicy, QSplitter, QVBoxLayout, QWidget


# Dieselbe Ueberschrift wie "Spotify Playlist" ueber den Kacheln (so sah die
# Zeile aus, als das Panel noch immer sichtbar war) — dazu weiss beim
# Ueberfahren und mit Tastaturfokus.
_HEADER_QSS = (
    "QLabel { color: #8c8c8c; font-weight: 700; font-size: 11px; margin-top: 8px;"
    " letter-spacing: 2px; background: transparent; }"
    " QLabel:hover, QLabel:focus { color: #ffffff; }"
)


class PanelHeader(QLabel):
    """Klickbare Kopfzeile eines CollapsiblePanel.

    Ein QLabel und kein QPushButton: die globale Knopf-Regel des Themes
    (padding, min-height) gilt fuer jeden QPushButton, und Qt macht aus
    min-height + padding eine FESTE Mindesthoehe des Widgets — mit einem
    eigenen Polster haette die Zeile eine Mindesthoehe von 10 px gehabt und
    waere eingeklappt auf diese 10 px gequetscht worden (Text abgeschnitten,
    gemessen 19.12.2026). Als Label ist sie genau die Ueberschrift, die dort
    vorher stand, und meldet ihre echte Hoehe.

    clicked kommt beim Loslassen der linken Maustaste ueber der Zeile (wie
    bei einem Knopf) und mit Leertaste/Enter, wenn die Zeile den Fokus hat
    (per Tab erreichbar). Hoehe fest (Fixed): das Panel leitet daraus seine
    Mindest- und Hoechsthoehe ab."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pressed = False
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(_HEADER_QSS)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            event.accept()
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            self.clicked.emit()
            return
        super().keyPressEvent(event)


class CollapsiblePanel(QWidget):
    """Kopfzeile + Inhalt als unterer Bereich eines senkrechten QSplitter.

    Eingeklappt (Startzustand nach attach) ist der Inhalt versteckt. Das
    Panel ist dann genau so hoch wie seine Kopfzeile: Mindest- UND
    Hoechsthoehe kommen aus dem Layout (SetMinAndMaxSize — Qt zieht beide
    bei jeder Layout-Runde nach, auch nach einem Schriftwechsel), der
    Splitter kann der Kopfzeile also keinen leeren Platz geben, und der
    Griff darueber ist gesperrt — es gibt nichts aufzuziehen. Der obere
    Bereich bekommt den Rest.

    Ausgeklappt gilt die Aufteilung `split` (Groessen aller Bereiche des
    Splitters, wie fuer QSplitter.setSizes): die Werte, mit denen die Seite
    den Splitter einstellte, als das Panel noch immer sichtbar war — oder
    die, auf die der Nutzer den Griff zuletzt gezogen hat. Der Splitter
    rechnet sie auf seine jetzige Hoehe um (wie er es beim Vergroessern des
    Fensters schon immer tat) und haelt die Mindesthoehen ein. Damit sieht
    die ausgeklappte Seite aus wie vor dem 19.12.2026 (fuer sechs
    Seitengroessen gegen den alten Stand gemessen: gleiche Groessen).

    toggled(bool) meldet jedes Aus- und Einklappen, nachdem die Groessen
    stehen."""

    ARROW_CLOSED = "▸"   # nach rechts: eingeklappt
    ARROW_OPEN = "▾"     # nach unten: ausgeklappt (derselbe wie in "Listen anzeigen ▾")

    toggled = Signal(bool)

    def __init__(self, title: str, content: QWidget, *, split,
                 show_tip: str = "", hide_tip: str = "", parent=None):
        super().__init__(parent)
        self._title = title
        self._content = content
        self._split = tuple(int(v) for v in split)
        self._show_tip = show_tip
        self._hide_tip = hide_tip
        self._note = ""
        self._open = False
        self._splitter: QSplitter | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinAndMaxSize)

        self.header = PanelHeader()
        self.header.clicked.connect(self.toggle)
        layout.addWidget(self.header)
        layout.addWidget(content)
        content.setVisible(False)
        self._update_header()

    # --- Zustand ---------------------------------------------------------

    def attach(self, splitter: QSplitter) -> None:
        """Nach splitter.addWidget(panel) aufrufen: merkt sich den Splitter,
        hoert auf seinen Griff und stellt den Startzustand her (eingeklappt)."""
        self._splitter = splitter
        splitter.splitterMoved.connect(self._on_splitter_moved)
        self.set_open(False)

    def is_open(self) -> bool:
        return self._open

    def toggle(self) -> None:
        """Klick (oder Leertaste/Enter) auf die Kopfzeile."""
        self.set_open(not self._open)

    def set_open(self, open_: bool) -> None:
        open_ = bool(open_)
        self._open = open_
        self._content.setVisible(open_)
        self._update_header()
        # Mindest-/Hoechsthoehe sofort nachziehen — sonst erst mit der
        # naechsten Layout-Runde, und setSizes unten rechnete noch mit den
        # alten Grenzen.
        self.layout().activate()
        splitter = self._splitter
        if splitter is not None:
            index = splitter.indexOf(self)
            if index > 0:
                splitter.handle(index).setEnabled(open_)
                if open_ and len(self._split) == splitter.count():
                    splitter.setSizes(list(self._split))
                elif not open_:
                    # Alles dem Bereich darueber; das Panel behaelt seine
                    # (feste) Kopfzeile.
                    sizes = splitter.sizes()
                    sizes[index - 1] = max(sizes[index - 1] + sizes[index], 1)
                    sizes[index] = 0
                    splitter.setSizes(sizes)
        self.toggled.emit(open_)

    def set_note(self, note: str) -> None:
        """Vermerk hinter dem Titel, z.B. die Zahl der Eintraege — damit man
        auch eingeklappt sieht, ob sich das Ausklappen lohnt. "" = keiner."""
        note = note or ""
        if note != self._note:
            self._note = note
            self._update_header()

    def note(self) -> str:
        return self._note

    # --- intern ------------------------------------------------------------

    def _on_splitter_moved(self, _pos: int = 0, _index: int = 0) -> None:
        """Der Nutzer hat den Griff ueber dem ausgeklappten Panel gezogen:
        diese Aufteilung gilt ab jetzt auch nach dem naechsten Ausklappen.
        NICHT beim Einklappen aus splitter.sizes() gelesen: dort stehen die
        auf Mindesthoehen gestutzten Werte, und aus [357, 87] (kleines
        Fenster) wurde nach dem Vergroessern ein Panel von 146 statt 124 px
        (gemessen 19.12.2026 gegen den Stand mit immer sichtbarem Panel)."""
        splitter = self._splitter
        if splitter is None or not self._open:
            return
        sizes = splitter.sizes()
        if sizes and min(sizes) > 0:
            self._split = tuple(sizes)

    def _update_header(self) -> None:
        arrow = self.ARROW_OPEN if self._open else self.ARROW_CLOSED
        text = f"{arrow}  {self._title}"
        if self._note:
            text += f"  ·  {self._note}"
        self.header.setText(text)
        self.header.setToolTip(self._hide_tip if self._open else self._show_tip)
