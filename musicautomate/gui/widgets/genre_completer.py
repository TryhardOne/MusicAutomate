"""Genre-Autocomplete fuer den Inline-Editor der Genre-Spalte (Genre-Modul).

Beim Tippen klappt unter dem Editor eine Vorschlagsliste auf. Pfeil hoch/runter
waehlt einen Vorschlag, Enter oder Tab uebernimmt ihn direkt. Ohne gewaehlten
Vorschlag: Tab nimmt den OBERSTEN Vorschlag (Vervollstaendigen wie in der
Shell, 11.10.2026); Enter und Shift+Tab lassen den getippten Text stehen (so
bleibt ein neues Genre eingebbar, das nur Praefix eines bekannten ist).

Warum ein eigener QCompleter statt ``QCompleter(liste)``
-------------------------------------------------------
* Reihenfolge: QCompleter filtert nur (Prefix ODER Contains) und zeigt in
  Modell-Reihenfolge. Hier sollen Treffer am Anfang vor Treffern mitten im
  Namen stehen und haeufig vergebene Genres vor seltenen — das Ranking macht
  ``rank_genre_suggestions``; ``splitPath`` schaltet den eingebauten Filter ab,
  damit es genau EINE Wahrheit gibt.
* Enter/Tab: solange das Popup offen ist, gehen alle Tasten ans Popup.
  QCompleter reicht sie per ``widget.event()`` DIREKT an den Editor weiter — an
  den Event-Filtern des Editors vorbei, also auch am Delegate der Tabelle.
  Enter setzte darum nur den Text und liess den Editor offen (zweites Enter
  noetig). ``eventFilter`` uebernimmt den gewaehlten Vorschlag und schickt die
  Taste regulaer an den Editor: sie behaelt ihre Bedeutung aus der Tabelle
  (Enter = speichern + naechste Zeile, Tab = speichern + Zeile behalten,
  Shift+Tab = speichern + Editor der Zelle davor).
* Vorschlagszeilen (Genre-Abstimmung, 15.12.2026): beim Oeffnen zeigt die
  Liste die Alternativen zum angezeigten Vorschlag (show_alternatives). Enter
  ohne Auswahl bestaetigt den angezeigten, Pfeil + Enter nimmt eine
  Alternative; Tab nimmt hier NIE blind die oberste — sie ist eine andere
  Entscheidung als die angezeigte. Sobald getippt wird, gilt die normale
  Vervollstaendigung.
* Esc bricht die Bearbeitung ab — EIN Tastendruck, wie ohne Vorschlagsliste.
  QCompleter schloesse nur das Popup und liesse den getippten Text (oder einen
  per Pfeiltaste markierten Vorschlag, den QLineEdit schon in den Editor
  schreibt) im offenen Editor stehen; der naechste Klick woanders speicherte
  ihn. Esc geht darum wie Enter/Tab regulaer an den Editor (Delegate: verwerfen
  + schliessen).
"""

from PySide6.QtCore import QEvent, QStringListModel, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QCompleter, QLineEdit

# Tippfehler-Fallback (rank_genre_suggestions): erst ab so vielen Zeichen,
# mindestens diese Aehnlichkeit (rapidfuzz.ratio 0-100) zum Genre-Anfang
# bzw. einem Wortanfang, hoechstens so viele Vorschlaege.
FUZZY_MIN_CHARS = 3
FUZZY_THRESHOLD = 65
FUZZY_MAX = 8


def _starts_word(hay: str, needle: str) -> bool:
    """True, wenn needle in hay an einem WORTANFANG vorkommt."""
    pos = hay.find(needle)
    while pos >= 0:
        if pos == 0 or not hay[pos - 1].isalnum():
            return True
        pos = hay.find(needle, pos + 1)
    return False


def rank_genre_suggestions(text: str, counts: dict[str, int]) -> list[str]:
    """Vorschlaege fuer den getippten Text aus ``counts`` (Genre -> Haeufigkeit
    in der Bibliothek), ohne Beachtung der Gross-/Kleinschreibung.

    Reihenfolge: erst Genres, die mit dem Text BEGINNEN, dann solche, in denen
    ein Wort damit beginnt ("ho" -> Tech House), dann der Rest, der den Text
    nur enthaelt. Innerhalb jeder Gruppe das haeufigste Genre zuerst, bei
    Gleichstand alphabetisch.

    Enthaelt KEIN Genre den Text (ab FUZZY_MIN_CHARS Zeichen): Tippfehler-
    Fallback — Genres, deren Anfang oder ein Wortanfang dem Text aehnlich ist
    ("had d" -> Hard Dance). Ohne das lief ein Vertipper ins Leere und
    landete per Enter als neues Genre "Had Dance" in Config und Datei
    (01.11.2026).
    """
    return rank_genre_suggestions_detailed(text, counts)[0]


def rank_genre_suggestions_detailed(text: str, counts: dict[str, int]) -> tuple[list[str], int]:
    """Wie rank_genre_suggestions, zusaetzlich die Anzahl der ECHTEN
    (Teilstring-)Treffer. Gibt es welche, ist die Liste genau diese (kein
    Fuzzy-Anhang: beim Tippen eines echten Praefixes wie "Hards" waere jede
    Beimischung Rauschen); erst ohne Treffer kommt der Tippfehler-Fallback,
    und dann ist die Zahl 0 — Tab darf dann NICHT blind den obersten
    Vorschlag nehmen ("Rawstyle" + Tab wuerde sonst "Hardstyle" speichern).
    Bekannte Grenze: ein einmal GESPEICHERTER Vertipper ("Had Dance") trifft
    exakt und blendet den Fallback aus, bis er aus Genre-Liste/Tags entfernt
    ist."""
    needle = text.strip().casefold()
    if not needle:
        return [], 0
    ranked = []
    for genre, count in counts.items():
        hay = genre.casefold()
        if needle not in hay:
            continue
        if hay.startswith(needle):
            group = 0
        elif _starts_word(hay, needle):
            group = 1
        else:
            group = 2
        ranked.append((group, -count, hay, genre))
    ranked.sort()
    exact = [genre for _group, _count, _hay, genre in ranked]
    if exact or len(needle) < FUZZY_MIN_CHARS:
        return exact, len(exact)
    return _fuzzy_suggestions(needle, counts), 0


def _word_starts(hay: str) -> list[int]:
    starts = [0]
    for pos in range(1, len(hay)):
        if hay[pos].isalnum() and not hay[pos - 1].isalnum():
            starts.append(pos)
    return starts


def _fuzzy_suggestions(needle: str, counts: dict[str, int]) -> list[str]:
    """Genres, deren Praefix (ab Genre- oder Wortanfang; Laenge des getippten
    Texts +-1, damit ein fehlender/zu vieler Buchstabe nicht alles
    verschiebt — 'had d' vs 'hard d' schlaegt 'hard t') dem Text zu
    >= FUZZY_THRESHOLD aehnelt; beste zuerst, dann haeufigste, dann
    alphabetisch."""
    from rapidfuzz import fuzz
    n = len(needle)
    scored = []
    for genre, count in counts.items():
        hay = genre.casefold()
        best = 0.0
        for start in _word_starts(hay):
            for length in (n - 1, n, n + 1):
                window = hay[start:start + length]
                if len(window) < 2:
                    continue
                best = max(best, fuzz.ratio(needle, window))
        if best >= FUZZY_THRESHOLD:
            scored.append((-best, -count, hay, genre))
    scored.sort()
    return [genre for _score, _count, _hay, genre in scored[:FUZZY_MAX]]


class GenreCompleter(QCompleter):
    """Vorschlagsliste fuer einen Genre-Editor (QLineEdit).

    ``counts_source`` liefert {Genre: Haeufigkeit}; es wird erst beim ERSTEN
    Tastendruck gerufen — der Enter-Sprung oeffnet pro Zeile einen Editor, und
    wer nur durchblaettert, soll dafuer nicht jedes Mal die Tabelle zaehlen.
    """

    _TAKE_KEYS = (
        Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Backtab,
    )
    # Ohne markierten Vorschlag nimmt diese Taste den obersten Vorschlag.
    # Nur Tab: Shift+Tab (zurueck zum Artist-Editor) laesst den Text stehen.
    _COMPLETE_KEYS = (Qt.Key.Key_Tab,)

    # Entf auf einem markierten Vorschlag: Genre aus der Genre-Liste nehmen
    # (Config "genres"). Die Page haengt dran (remove_genre + eigene Liste);
    # danach baut _refresh die Vorschlaege neu. Grund 01.11.2026: Tipp-
    # Fragmente ("Hardc", "Tec") landeten per Enter dauerhaft in der Liste,
    # und es gab keinen Weg, sie wieder loszuwerden.
    remove_requested = Signal(str)

    # Klassen-Default: eventFilter laeuft schon, WAEHREND popup() die Liste
    # baut (ChildEvent) — also bevor __init__ das Attribut setzen kann.
    _popup = None
    # Anzahl echter Treffer der aktuellen Liste (rank_genre_suggestions_detailed);
    # 0 = nur Tippfehler-Vorschlaege -> Tab vervollstaendigt NICHT blind.
    _n_exact = 0
    # Liste zeigt die Alternativen einer Vorschlagszeile (show_alternatives),
    # nicht die Treffer zum getippten Text.
    _alternatives = False

    def __init__(self, editor: QLineEdit, counts_source):
        super().__init__(editor)
        self._editor = editor
        self._counts_source = counts_source
        self._counts: dict[str, int] | None = None
        self._model = QStringListModel(self)
        self.setModel(self._model)
        # Erst an den Editor haengen, DANN das Popup holen: popup() setzt den
        # Editor als Fokus-Proxy der Liste.
        editor.setCompleter(self)
        self._popup = self.popup()
        self._popup.setObjectName("genreCompleterPopup")  # QSS: styles._WIDGETS_QSS
        self._popup.clicked.connect(self._on_clicked)
        # textEdited feuert VOR dem complete() des QLineEdit — das Popup zeigt
        # also schon die Liste zum neuen Text.
        editor.textEdited.connect(self._refresh)

    def splitPath(self, path: str) -> list[str]:
        # Eingebauten Filter abschalten: das Modell enthaelt bereits genau die
        # passenden Vorschlaege in der richtigen Reihenfolge (_refresh).
        return [""]

    def _refresh(self, text: str) -> None:
        self._typed = text  # zuletzt GETIPPTER Text (nicht der markierte Vorschlag)
        self._alternatives = False
        if self._counts is None:
            self._counts = self._counts_source()
        suggestions, self._n_exact = rank_genre_suggestions_detailed(text, self._counts)
        self._model.setStringList(suggestions)
        self._fit_popup_width()

    def _fit_popup_width(self) -> None:
        # QCompleter macht das Popup so breit wie den Editor — der waechst in
        # der schmalen Genre-Spalte aber nur mit dem getippten Text, laengere
        # Vorschlaege wuerden abgeschnitten ("Happy ..."). Mindestbreite =
        # breitester Vorschlag (+ Rahmen, + Scrollbar bei langer Liste).
        popup = self._popup
        width = popup.sizeHintForColumn(0) + 2 * popup.frameWidth()
        if self._model.rowCount() > self.maxVisibleItems():
            width += popup.verticalScrollBar().sizeHint().width()
        popup.setMinimumWidth(max(0, width))

    def show_alternatives(self, genres) -> None:
        """Alternativen einer Vorschlagszeile aufklappen, ohne Auswahl. Nichts
        tun, wenn der Editor schon weg ist oder der Nutzer schon tippt."""
        editor = self._editor
        if not genres or not editor.isVisible() or editor.isModified():
            return
        self._typed = editor.text()
        self._alternatives = True
        self._model.setStringList(list(genres))
        # Nur echte Treffer nimmt Tab ohne Auswahl — hier keiner (s. Modulkopf).
        self._n_exact = 0
        self._fit_popup_width()
        # Pfeil hoch ueber den Anfang hinaus stellt diesen Text wieder her.
        self.setCompletionPrefix(editor.text())
        self.complete()

    def eventFilter(self, obj, event):
        if obj is self._popup and event.type() == QEvent.Type.KeyPress:
            if event.key() in self._TAKE_KEYS:
                index = self._popup.currentIndex()
                if (not index.isValid() and event.key() in self._COMPLETE_KEYS
                        and self._model.rowCount() > 0 and self._n_exact > 0):
                    # Bester ECHTER Vorschlag. Nur-Tippfehler-Listen nimmt Tab
                    # nicht blind — ein wirklich neues Genre ("Rawstyle")
                    # wuerde sonst still zu "Hardstyle" (Review 01.11.2026);
                    # Pfeiltaste/Klick waehlt sie weiterhin bewusst aus.
                    index = self._model.index(0, 0)
                self._take(index, event.key(), event.modifiers(), event.text())
                return True
            if event.key() == Qt.Key.Key_Delete and not self._alternatives:
                # Bei den Alternativen ist Entf kein "aus der Genre-Liste
                # nehmen": die Liste stammt aus der Abstimmung, nicht aus ihr.
                index = self._popup.currentIndex()
                if index.isValid():
                    name = index.data()
                    self.remove_requested.emit(name)
                    # Qt hat den markierten Vorschlag schon in den Editor
                    # kopiert — zurueck zum getippten Text, sonst legte das
                    # naechste Enter das eben entfernte Genre gleich wieder an.
                    typed = getattr(self, "_typed", None)
                    if typed is not None:
                        self._editor.setText(typed)
                    self._counts = None  # Quelle neu lesen (Page-Liste ist jetzt kleiner)
                    self._refresh(self._editor.text())
                    if self._model.rowCount() == 0:
                        self._popup.hide()
                    return True
                # Nichts markiert: Entf bleibt die normale Editor-Taste
                # (Zeichen rechts vom Cursor loeschen).
            if event.key() == Qt.Key.Key_Escape:
                # Bearbeitung abbrechen: Popup zu, Esc regulaer an den Editor
                # (der Delegate verwirft und schliesst ihn).
                self._popup.hide()
                QApplication.sendEvent(
                    self._editor,
                    QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, event.modifiers()),
                )
                return True
        return super().eventFilter(obj, event)

    def _on_clicked(self, index) -> None:
        # Klick auf einen Vorschlag = uebernehmen wie mit Enter.
        self._take(index, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r")

    def _take(self, index, key, modifiers, text) -> None:
        """Schliesst das Popup, uebernimmt den gewaehlten Vorschlag (falls
        einer gewaehlt ist) und schickt die Taste regulaer an den Editor — der
        Delegate der Tabelle bestaetigt dann wie ohne Popup."""
        self._popup.hide()
        if index.isValid():
            self._editor.setText(index.data())
        QApplication.sendEvent(
            self._editor, QKeyEvent(QEvent.Type.KeyPress, key, modifiers, text)
        )
