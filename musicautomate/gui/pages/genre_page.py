"""
Genre Page - Genre-Erkennung: Abstimmung aus Beatport, Spotify, Library und
Klang-Modell; ohne Einigkeit Vorschlaege (MUSICAUTOMATE_GENRE_SUGGEST), die
die Tabelle anzeigt und per Enter bestaetigen laesst.
"""

import os
from pathlib import Path

from PySide6.QtWidgets import (
    QLabel, QLineEdit, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QStyledItemDelegate, QHBoxLayout, QPushButton, QWidget,
    QAbstractItemDelegate, QApplication,
)
from PySide6.QtCore import (
    Qt, QEvent, QTimer, Signal, QObject, QRunnable, QThreadPool,
)
from PySide6.QtGui import QValidator

from musicautomate.gui.pages.base_page import BasePage
from musicautomate.gui.widgets import preview_player
from musicautomate.gui.widgets.beatport_widgets import (
    install_badges, PillDelegate, GENRE_SOURCE_BADGES, PILL_COLOR_ROLE, TEAL,
)
from musicautomate.gui.widgets.auto_row_table import AutoRowTable
from musicautomate.gui.widgets.genre_completer import GenreCompleter
from musicautomate.gui.widgets.workers import DiscoveryWorker, GenreWorker
from musicautomate.core.config import Config
from musicautomate.core.exporter import Exporter
from musicautomate.core.genre_detector import GenreDetector, SUPPORTED_EXTENSIONS
from musicautomate.core import genre_setup as gs
from musicautomate.core.i18n import t
from musicautomate.core.genre_list import (
    add_genre, is_valid_genre, load_genres, remove_genre, save_genres, scan_library_genres,
)
from musicautomate.core.library_index import bracket_version_tail, split_artist_title


# Sentinel fuer "kein Rescan aufgeschoben" — abgrenzbar von einem leeren Payload
# ([] = Verzeichnis ohne Dateien, das durchaus angewendet werden soll).
_NO_PENDING = object()

# Vorschlaege einer Zeile (Liste, der beste zuerst) auf der Genre-Zelle. Leer
# bzw. None = keine Vorschlagszeile.
SUGGEST_ROLE = Qt.ItemDataRole.UserRole + 1


def read_row_tags(filepath: Path) -> tuple:
    """(Genre, Artist, bestaetigte Quelle, Vorschlaege) in EINEM Parse — der
    Discovery-Scan laeuft ggf. ueber ein Cloud-Laufwerk, eine Oeffnung je Datei. Genre, Artist
    und Quelle wie GenreDetector._read_genre_artist_tags; Vorschlaege wie
    GenreDetector.read_suggestions (() bei bestaetigtem Genre, fehlendem oder
    kaputtem Eintrag oder 'for' != Genre-Tag). Lesefehler -> leere Werte."""
    import mutagen.flac
    import mutagen.id3
    from musicautomate.core.audio_formats import ID3_CHUNK_EXTENSIONS, open_id3_chunk_file

    genre = artist = confirmed = None
    suggestions: tuple = ()
    ext = filepath.suffix.lower()
    try:
        tags = None
        if ext == ".mp3":
            tags = mutagen.id3.ID3(str(filepath))
        elif ext == ".flac":
            tags = mutagen.flac.FLAC(str(filepath))
        elif ext in ID3_CHUNK_EXTENSIONS:
            tags = open_id3_chunk_file(filepath).tags
        if tags is None:
            return genre, artist, confirmed, suggestions
        if ext == ".flac":
            genres, artists = tags.get("genre"), tags.get("artist")
            genre = (genres[0].strip() or None) if genres else None
            artist = artists[0].strip() if artists and artists[0].strip() else None
        else:
            tcon = tags.get("TCON")
            genre = (tcon.text[0].strip() or None) if tcon and tcon.text else None
            tpe1 = tags.get("TPE1")
            if tpe1 and tpe1.text and tpe1.text[0].strip():
                artist = tpe1.text[0].strip()
        confirmed = GenreDetector._confirmed_source(tags, genre)
        entry = GenreDetector._parse_suggest(GenreDetector._tag_text(tags, GenreDetector.SUGGEST_TAG))
        if entry is not None and entry["for"] == genre and not confirmed:
            suggestions = tuple(entry["alt"])
    except Exception:
        pass
    return genre, artist, confirmed, suggestions


def _unpack_row(entry) -> tuple:
    """Payload-Zeile -> (Pfad, Genre, Artist, Quelle, Vorschlaege). Aeltere
    Aufrufer (und Tests) liefern noch 4-Tupel ohne Vorschlaege."""
    path_str, genre, artist, confirmed = entry[:4]
    suggestions = tuple(entry[4]) if len(entry) > 4 and entry[4] else ()
    return path_str, genre, artist, confirmed, suggestions


class _TagWriteSignals(QObject):
    """Signal-Traeger fuer die asynchronen Tag-Writes (QRunnable ist kein
    QObject und kann selbst keine Signals emittieren)."""

    # idx = Datenindex (Row-Key), NICHT die Ansichts-Zeile — die kann sich
    # durch Sortieren verschieben, bis der Write zurueckkommt.
    # kind = "genre" | "artist".
    written = Signal(int, bool, str, str, str)  # idx, ok, value, filepath, kind


class _TagWriteTask(QRunnable):
    """Schreibt EINEN Tag (Genre ODER Artist; Genre samt Marker
    TXXX:MUSICAUTOMATE_GENRE mit Quelle 'manual', leer = Tag und Marker
    entfernen) im Page-eigenen QThreadPool (maxThreadCount=1) statt auf dem
    GUI-Thread.

    Grund: music_dir liegt ggf. auf einem Cloud-Laufwerk; ein synchroner ID3-Write blockiert
    dort variabel lange und verschob das Qt-Event-Timing — u.a. sprang der
    Enter->naechste-Zelle-Fokus im Editor 'aus dem Feld'. Das Ergebnis
    kommt per Signal zurueck auf den GUI-Thread (_on_tag_written). Der EINE
    Pool-Thread serialisiert alle Datei-Ops der Page: Artist-/Genre-Write sind
    volle Read-Modify-Writes des GESAMTEN Tags — parallel verloere der zuletzt
    speichernde Task die Frames des anderen (Lost Update). Beim Page-Abbau
    wartet der Destruktor des Page-Pools auf laufende Tasks."""

    def __init__(self, row: int, filepath: str, value: str, kind: str,
                 signals: "_TagWriteSignals"):
        super().__init__()
        self._row = row
        self._filepath = filepath
        self._value = value
        self._kind = kind
        self._signals = signals

    def run(self):
        detector = GenreDetector.bare()  # Logging macht die Page nach dem Signal
        try:
            if self._kind == "artist":
                ok = detector._write_artist_tag(Path(self._filepath), self._value)
            elif self._kind == "sync":
                # Nach einem Rename: Artist/Titel aus dem NEUEN Dateinamen in
                # die Tags (Dateiname = Wahrheit) — sonst hinge der Tag bis zum
                # naechsten Genre-Scan hinterher und der Export lehnte die
                # Datei ab (Tag-Gate in Exporter.scan).
                ok = detector._sync_tags_from_filename(Path(self._filepath))
            else:
                # Genre aus der Tabelle = vom Nutzer bestaetigt: mit Marker
                # (Quelle 'manual'). Leer = Tag UND Marker entfernen.
                ok = detector._write_genre_tag(
                    Path(self._filepath), self._value,
                    source="manual" if self._value else None,
                )
        except Exception:
            ok = False
        try:
            self._signals.written.emit(self._row, ok, self._value, self._filepath, self._kind)
        except RuntimeError:
            # Signal-Traeger bereits zerstoert (Sprachwechsel/App-Ende waehrend
            # eines langen Cloud-Writes) — der Write selbst ist fertig, nur die
            # UI-Aktualisierung entfaellt.
            pass


class _FileRenameSignals(QObject):
    """Signal-Traeger fuer die asynchronen Datei-Umbenennungen."""

    # idx (Datenindex/Row-Key), status ("ok" | "collision" | "error"),
    # old_path, new_path, error
    renamed = Signal(int, str, str, str, str)


class _FileRenameTask(QRunnable):
    """Benennt EINE Datei im QThreadPool um statt auf dem GUI-Thread.

    Grund wie beim Genre-Write: music_dir liegt ggf. auf einem Cloud-Laufwerk; der
    Kollisions-Check (exists) UND das rename() blockieren dort synchron den
    GUI-Thread. Ergebnis kommt per Signal zurueck (_on_file_renamed)."""

    def __init__(self, row: int, old_path: str, new_path: str, case_only: bool,
                 signals: "_FileRenameSignals"):
        super().__init__()
        self._row = row
        self._old_path = old_path
        self._new_path = new_path
        self._case_only = case_only
        self._signals = signals

    def run(self):
        old, new = Path(self._old_path), Path(self._new_path)
        status, error = "ok", ""
        try:
            if new.exists() and not self._case_only:
                status = "collision"
            else:
                old.rename(new)
        except Exception as e:
            # Breit fangen: geht hier etwas anderes als OSError hoch, kaeme
            # das Signal nie an und die Zeile bliebe fuer immer 'in flight'
            # (weitere Renames/Artist-Edits wuerden dann abgelehnt).
            status, error = "error", str(e)
        try:
            self._signals.renamed.emit(self._row, status, self._old_path, self._new_path, error)
        except RuntimeError:
            # Signal-Traeger bereits zerstoert (Page-Abbau waehrend eines
            # langen Cloud-Renames) — nur die UI-Aktualisierung entfaellt.
            pass


class _EnterAdvanceMixin:
    """Enter-Weiter fuer die Tag-Spalten (Artist/Genre): feuert nach
    Bestaetigen einer Zelle mit Enter/Return ein Signal mit der gerade
    bearbeiteten Zeile. Der Page-Code oeffnet daraufhin direkt den Editor der
    NAECHSTEN Zeile in derselben Spalte, damit man eine Liste zuegig von oben
    nach unten durchtippen kann (Genre-Spalte: der naechsten Zeile, die noch
    eine Entscheidung braucht - GenrePage._next_undecided_row).

    Warum hier (Editor-eventFilter) und nicht in cellChanged: QTableWidget feuert
    cellChanged NICHT, wenn der Text unveraendert mit Enter bestaetigt wird —
    der Sprung in die naechste Zeile soll aber trotzdem passieren. Der vom View auf
    dem Editor installierte Delegate-eventFilter sieht JEDES Enter, unabhaengig
    davon ob sich der Wert geaendert hat.

    Mixin, weil die Genre-Spalte ZUSAETZLICH die Beatport-Pill-Darstellung
    braucht (PillDelegate) — pro Spalte gibt es nur EINEN Delegate, also muss
    ein Delegate beides koennen. Das Signal deklariert die konkrete Klasse
    (Signals wirken nur auf QObject-Subklassen).

    _explicit_commit wird bei Enter/Tab/Shift+Tab gesetzt und vom Genre-
    Delegate in setModelData gelesen + verbraucht (beim Oeffnen eines
    Editors zurueckgesetzt). Er unterscheidet die ausdrueckliche
    Bestaetigung vom stillen Fokusverlust-Commit (Klick woanders,
    Modulwechsel). Kein try/finally um super(): Qt committet Enter VERZOEGERT
    (QueuedConnection auf _q_commitDataAndCloseEditor, damit der Editor die
    Taste erst selbst verarbeiten kann) — Tab dagegen synchron. Ein Reset
    direkt nach super() kaeme fuer Enter zu frueh.
    """

    _CONFIRM_KEYS = (
        Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Backtab,
    )
    _explicit_commit = False

    def eventFilter(self, editor, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in self._CONFIRM_KEYS:
            is_enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            # Zeile JETZT merken — super() committet + schliesst den Editor und
            # verschiebt dabei die aktuelle Zelle.
            row = self._table.currentRow() if is_enter else -1
            self._explicit_commit = True
            result = super().eventFilter(editor, event)
            if is_enter and row >= 0:
                self.enter_committed.emit(row)
            return result
        return super().eventFilter(editor, event)


# Zeichen, die Windows in Dateinamen verbietet. Der Editor der Dateinamen-
# UND der Artist-Spalte (Artist-Edit benennt die Datei mit um) nimmt sie gar
# nicht erst an (QValidator) — vorher wurde der Name erst beim Bestaetigen
# als "Ungültiger Dateiname" abgewiesen und die Zelle zurueckgesetzt, was
# wie ein Uebernahme-Versuch wirkte (Stand 01.11.2026). Die Pruefung in
# _rename_file/_save_artist bleibt als zweite Verteidigungslinie (Paste).
INVALID_FILENAME_CHARS = '<>:"/\\|?*'


class _FilenameValidator(QValidator):
    """Streicht verbotene Zeichen aus der Eingabe statt sie abzulehnen: ein
    Paste mit EINEM Doppelpunkt kommt so (ohne den Doppelpunkt) an, statt
    komplett still verworfen zu werden; ein vorbelegtes '?' (Platzhalter)
    verschwindet ebenfalls, damit Enter/Tab immer committen (Audit
    01.11.2026). Rueckgabe immer Acceptable — die Pruefung in
    _rename_file/_save_artist bleibt das zweite Netz."""

    def validate(self, text, pos):
        cleaned = "".join(c for c in text if c not in INVALID_FILENAME_CHARS)
        if cleaned != text:
            removed_before = sum(1 for c in text[:pos] if c in INVALID_FILENAME_CHARS)
            pos = max(0, min(len(cleaned), pos - removed_before))
        return QValidator.State.Acceptable, cleaned, pos


def install_filename_validator(editor) -> None:
    """QLineEdit-Validator: verbotene Dateinamen-Zeichen werden beim Tippen
    und beim Einfuegen gestrichen (nicht die ganze Eingabe verworfen)."""
    if isinstance(editor, QLineEdit):
        editor.setValidator(_FilenameValidator(editor))


class _FilenameDelegate(QStyledItemDelegate):
    """Dateinamen-Spalte: Standard-Darstellung, Editor ohne verbotene Zeichen."""

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        install_filename_validator(editor)
        return editor


class _EnterAdvanceDelegate(_EnterAdvanceMixin, QStyledItemDelegate):
    """Artist-Spalte: Standard-Darstellung + Enter-Weiter. Folgt der
    Dateiname dem Schema 'Artist - Titel', landet der Artist im Dateinamen
    (_save_artist benennt um) — dann nimmt der Editor keine verbotenen
    Zeichen an. Ohne Schema ist es ein reiner Tag-Write: 'AC/DC' bleibt
    erlaubt (Review 01.11.2026)."""

    enter_committed = Signal(int)  # row, die gerade per Enter bestaetigt wurde

    def __init__(self, table: QTableWidget):
        super().__init__(table)
        self._table = table

    def setEditorData(self, editor, index):
        super().setEditorData(editor, index)
        # Validator ERST nach dem Vorbelegen: sonst striche er Zeichen aus dem
        # bestehenden Tag ('AC/DC') und ein unveraendert bestaetigter Editor
        # benannte die Datei um (Audit 01.11.2026).
        name_item = self._table.item(index.row(), 0)
        stem = Path(name_item.text()).stem if name_item is not None else ""
        artist, title = split_artist_title(stem)
        if artist and title:
            install_filename_validator(editor)

    def setModelData(self, editor, model, index):
        if isinstance(editor, QLineEdit) and not editor.isModified():
            return  # nichts getippt = nichts speichern (kein Rename durch Validator-Reste)
        super().setModelData(editor, model, index)


class _EnterAdvancePillDelegate(_EnterAdvanceMixin, PillDelegate):
    """Genre-Spalte: Beatport-Pill ('?' = gestrichelt) + Enter-Weiter +
    Autocomplete im Editor. Ersetzt install_pills() fuer diese Spalte — ein
    spaeter gesetzter Enter-Delegate haette die Pill sonst wieder
    ueberschrieben."""

    enter_committed = Signal(int)
    # Der Editor-Wert wurde in die Zelle uebernommen (NICHT bei Esc) — bei
    # Enter/Tab/Shift+Tab (und Klick auf einen Vorschlag, der ein Enter
    # schickt) auch dann, wenn er unveraendert ist (cellChanged feuert dann
    # nicht). Der stille Fokusverlust-Commit (Klick woanders, Modulwechsel,
    # Fenster zu) ist Abbrechen und emittiert NIE — sonst ginge das Genre
    # dieser Zeile ungefragt auf alle markierten Tracks (Review 23.10.2026).
    # row = Ansichts-Zeile, value = roher Editor-Text, changed = Text weicht
    # vom Zellentext VOR dem Uebernehmen ab — genau dann hat cellChanged
    # gefeuert (_save_genre hat geschrieben oder revertiert); bei False
    # bestaetigt die Page ein 'vorbelegt'-Genre (_confirm_unchanged).
    # Grundlage der Mehrfachbearbeitung (GenrePage._on_genre_committed).
    value_committed = Signal(int, str, bool)
    # Entf im Vorschlags-Popup: Genre aus der Liste nehmen (GenreCompleter.
    # remove_requested, durchgereicht an die Page).
    genre_remove_requested = Signal(str)

    _start_text = None  # Editor-Text beim Oeffnen (setEditorData)

    def __init__(self, table: QTableWidget, genre_counts):
        super().__init__(table)
        self._table = table
        self._genre_counts = genre_counts  # () -> {Genre: Haeufigkeit}

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if isinstance(editor, QLineEdit):
            # Haengt sich selbst an den Editor (Kind des Editors, stirbt mit ihm).
            completer = GenreCompleter(editor, self._genre_counts)
            completer.remove_requested.connect(self.genre_remove_requested)
            # Vorschlagszeile: die Alternativen klappen beim Oeffnen auf. Erst
            # nach dem Anzeigen (Popup braucht die Lage des Editors), und nur
            # hier, nicht in setEditorData — das laeuft auch beim Spiegeln von
            # dataChanged und oeffnete die Liste sonst mitten im Tippen.
            alternatives = list(index.data(SUGGEST_ROLE) or ())[1:]
            if alternatives:
                QTimer.singleShot(0, completer, lambda c=completer, a=alternatives: c.show_alternatives(a))
        return editor

    def setEditorData(self, editor, index):
        super().setEditorData(editor, index)
        if isinstance(editor, QLineEdit):
            self._start_text = editor.text()
        # Frischer Editor: eine Bestaetigung aus einem frueheren Editor, die
        # nie zu einem Commit fuehrte, gilt nicht fuer diesen.
        self._explicit_commit = False

    def setModelData(self, editor, model, index):
        # Editor-Text VOR dem Uebernehmen sichern: setModelData -> cellChanged
        # -> _save_genre schreibt die Zelle ggf. um (Capitalize, Leer-Revert
        # auf den alten Wert), und QAbstractItemView.dataChanged spiegelt das
        # sofort per setEditorData in den noch offenen Editor zurueck — ein
        # leer bestaetigtes Genre laese sich danach als der ALTE Wert und
        # ginge auf alle markierten Zeilen. Startwert und Explizit-Flag aus
        # demselben Grund vorher lesen.
        text = editor.text() if isinstance(editor, QLineEdit) else None
        explicit = self._explicit_commit
        self._explicit_commit = False  # verbraucht (siehe _EnterAdvanceMixin)
        # Zellentext VOR dem Uebernehmen: weicht der Editor-Text davon ab,
        # feuert super().setModelData cellChanged (-> _save_genre).
        before = index.data(Qt.ItemDataRole.DisplayRole)
        if text is not None and not explicit:
            # Stiller Fokusverlust-Commit (Klick woanders, Modulwechsel,
            # Fenster zu) = ABBRECHEN, auch bei geaendertem Text: gespeichert
            # wird nur per Enter/Tab bzw. gewaehltem Vorschlag (Stand
            # 01.11.2026 — vorher landete ein halb getippter Text als Genre
            # in Datei und Genre-Liste).
            return
        # Erst die Zelle (-> cellChanged -> _save_genre der bearbeiteten
        # Zeile, nur bei geaendertem Text), dann das Signal: Bestaetigung
        # eines unveraenderten Werts und die uebrigen markierten Zeilen.
        super().setModelData(editor, model, index)
        if text is None:
            return
        self.value_committed.emit(index.row(), text, text != before)


class GenrePage(BasePage):
    MODULE_NAME = "Genre"
    WATCHES_MUSIC_DIR = True

    # Einstieg in "Klang-Modell einrichten" (MainWindow.open_genre_setup);
    # str = Schritt (genre_setup.STEP_*, "" = Anfang).
    genre_setup_requested = Signal(str)

    # Zellentext der Quelle-Spalte fuer ein Genre, das nur mit der Datei kam
    # (kein gueltiger MusicAutomate-Marker). Kanonischer Key, die Uebersetzung
    # macht erst classify_badge.
    UNVERIFIED = "vorbelegt"
    # Platzhalter mit Vorschlaegen aus der Abstimmung (MUSICAUTOMATE_GENRE_SUGGEST):
    # zaehlt wie 'vorbelegt' als offen.
    SUGGESTED = "Vorschlag"
    AGREED = "Abgestimmt"

    # Bestaetigte Quelle (Marker) -> Anzeige in der Quelle-Spalte (Keys von
    # beatport_widgets.GENRE_SOURCE_BADGES). Last.fm und Spotify setzt die
    # App nicht mehr selbst; frueher bestaetigte Dateien zeigen sie weiter.
    SOURCE_LABELS = {
        "lastfm": "Last.fm",
        "spotify_artist": "Spotify",
        "manual": "manual",
        "beatport+library": AGREED,
        "beatport+spotify": AGREED,
        "beatport+library+spotify": AGREED,
    }
    # Teile einer Abstimmungs-Quelle -> Name im Tooltip (Eigennamen, kein t()).
    _VOTE_NAMES = {"beatport": "Beatport", "library": "Library", "spotify": "Spotify"}

    # Platzhalter/Marker der Genre-Spalte — keine echten Genres, das
    # Autocomplete schlaegt sie nie vor.
    _NO_GENRE = frozenset({"?", "Unknown", "UNUSUAL", "CONFLICT"})
    _NO_GENRE_FOLDED = frozenset(g.casefold() for g in _NO_GENRE)
    # Platzhalter der Erkennung: stehen als Genre in der Datei, gelten aber nie
    # als bestaetigt.
    _PLACEHOLDERS = frozenset({"UNUSUAL", "CONFLICT"})

    @classmethod
    def source_cell_text(cls, genre: str | None, confirmed_source: str | None,
                         suggestions=()) -> str:
        """Kanonischer Zellentext der Quelle-Spalte (unuebersetzt).

        Bestaetigte Quelle und kein Platzhalter -> Label aus SOURCE_LABELS
        (auch 'Abgestimmt'); sonst mit Vorschlaegen 'Vorschlag'; kein Genre /
        '?' / 'Unknown' -> '—'; sonst 'vorbelegt'.
        """
        has_genre = bool(genre) and genre not in ("?", "Unknown")
        if has_genre and confirmed_source in cls.SOURCE_LABELS and genre not in cls._PLACEHOLDERS:
            return cls.SOURCE_LABELS[confirmed_source]
        if suggestions:
            return cls.SUGGESTED
        if not has_genre:
            return "—"
        return cls.UNVERIFIED

    @classmethod
    def _row_view(cls, genre: str | None, confirmed_source: str | None, suggestions=()) -> tuple:
        """(Genre-Zelle, Quelle-Zelle, aktive Vorschlaege) einer Zeile. Eine
        Vorschlagszeile zeigt den besten Vorschlag statt des Platzhalters —
        der steht weiter in der Datei, bis der Nutzer bestaetigt."""
        source = cls.source_cell_text(genre, confirmed_source, suggestions)
        if source == cls.SUGGESTED:
            return suggestions[0], source, tuple(suggestions)
        return genre or "?", source, ()

    @classmethod
    def _source_tooltip(cls, cell_text: str, genre: str | None,
                        confirmed_source: str | None = None) -> str:
        """Tooltip der Quelle-Zelle — fuer 'vorbelegt', 'Vorschlag' und
        'Abgestimmt' (nennt die einigen Quellen), sonst leer."""
        if cell_text == cls.SUGGESTED:
            tip = t("Die Quellen waren sich nicht einig – Enter im Genre-Feld bestätigt den "
                    "angezeigten Vorschlag, Pfeil + Enter nimmt eine Alternative.")
            # Ein echtes Genre bleibt in der Datei stehen, die Zelle zeigt aber den
            # Vorschlag: nennen, damit niemand es ungesehen ersetzt.
            if genre and genre not in cls._NO_GENRE:
                tip += "\n" + t("In der Datei: {genre}").format(genre=genre)
            return tip
        if cell_text == cls.AGREED:
            parts = (confirmed_source or "").split("+")
            names = [cls._VOTE_NAMES[p] for p in parts if p in cls._VOTE_NAMES]
            return t("Von der App gesetzt: {sources} nennen dasselbe Genre.").format(
                sources=" + ".join(names) or "Beatport")
        if cell_text != cls.UNVERIFIED:
            return ""
        if genre in cls._PLACEHOLDERS:
            return t("Platzhalter der Erkennung — Genre eintippen oder Lauf wiederholen.")
        return t("Genre kam mit der Datei und ist noch nicht geprüft — "
                 "Enter im Genre-Feld bestätigt es, der Lauf lässt es unverändert.")

    @staticmethod
    def _suggestion_roles(suggestions) -> dict:
        """Rollen der Genre-Zelle fuer (k)eine Vorschlagszeile: die Liste,
        der Tooltip mit allen Vorschlaegen und die Pill in der Farbe des
        'Vorschlag'-Badges — das Genre steht noch nicht in der Datei."""
        if not suggestions:
            return {SUGGEST_ROLE: None, Qt.ItemDataRole.ToolTipRole: None, PILL_COLOR_ROLE: None}
        return {
            SUGGEST_ROLE: list(suggestions),
            Qt.ItemDataRole.ToolTipRole: t("Vorschläge: {genres}").format(genres=" · ".join(suggestions)),
            PILL_COLOR_ROLE: TEAL,
        }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self):
        self._make_header(
            t("\U0001f3f7  Genre Detector"),
            t("Genre aus Beatport, Spotify, deiner Library und Klang-Modell")
        )

        # Buttons
        btn_row = self._make_button_row([
            (t("\u25b6  Start"), "startBtn", self._start),
            (t("\u23f9  Stop"), "stopBtn", self._stop),
        ])
        self._layout.addLayout(btn_row)
        self._btn_stopBtn.setEnabled(False)

        # Progress
        self._progress = self._make_progress_bar()

        # Status
        self._status = QLabel(t("Bereit"))
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)  # Statuszeile sitzt im Hero

        # Results table. AutoRowTable: Zeilenhöhe folgt font_table (sonst würde
        # größere Tabellenschrift den Text am Zeilenrand abschneiden).
        # Spalten: 0 Datei | 1 Artist | 2 Genre | 3 Quelle.
        self._table = AutoRowTable()
        self._table.setColumnCount(4)
        self._table.setHorizontalHeaderLabels(
            [t("Datei"), t("Artist"), t("Genre"), t("Quelle")]
        )
        # Genre-Pills kommen ueber _EnterAdvancePillDelegate (unten) — die
        # Quelle-Spalte bekommt Badges (vorhanden / manuell / Last.fm ...).
        install_badges(self._table, {3: GENRE_SOURCE_BADGES})
        # Quelle (Badge) mittig; Datei, Artist und Genre-Pills linksbuendig
        # (Stand 01.12.2026).
        self._table.set_centered_columns({3})
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            self._table.horizontalHeader().setSectionResizeMode(
                col, QHeaderView.ResizeMode.ResizeToContents
            )
        self._table.enable_persistent_widths("genre", ("file", "artist", "genre", "source"))
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # Explorer-Stil: Klick auf eine Zelle einer bereits markierten Zeile
        # oder F2 startet das Bearbeiten. Qts SelectedClicked-Trigger wartet
        # dafuer IMMER die Doppelklick-Zeit ab (400 ms, spuerbar verzoegert,
        # 11.10.2026) — darum uebernimmt AutoRowTable.enable_click_edit den
        # Klick: Artist/Genre (1, 2) oeffnen SOFORT (ihr Doppelklick bedeutet
        # ohnehin "bearbeiten"), der Dateiname (0) weiter verzoegert, damit sein
        # Doppelklick "Datei oeffnen" bleibt (cellDoubleClicked).
        # keep_selection: ein Klick in die Genre-Zelle einer markierten Zeile
        # laesst eine Mehrfachauswahl stehen — das bestaetigte Genre geht dann
        # auf ALLE markierten Tracks (wie Serato DJ Pro, _on_genre_committed).
        # Artist bewusst nicht: der Edit benennt Dateien um.
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self._table.enable_click_edit(columns=(0, 1, 2), instant=(1, 2), keep_selection=(2,))
        # Enter im Artist-/Genre-Editor springt automatisch in die naechste
        # Zeile DERSELBEN Spalte und oeffnet dort sofort den Editor — zuegiges
        # Durchtippen der Liste ohne erneutes Klicken/F2.
        self._filename_delegate = _FilenameDelegate(self._table)
        self._table.setItemDelegateForColumn(0, self._filename_delegate)
        self._artist_delegate = _EnterAdvanceDelegate(self._table)
        self._table.setItemDelegateForColumn(1, self._artist_delegate)
        self._artist_delegate.enter_committed.connect(
            lambda row: self._on_tag_enter(row, 1)
        )
        self._genre_delegate = _EnterAdvancePillDelegate(self._table, self._genre_counts)
        self._table.setItemDelegateForColumn(2, self._genre_delegate)
        self._genre_delegate.genre_remove_requested.connect(self._on_genre_suggestion_removed)
        self._genre_delegate.enter_committed.connect(
            lambda row: self._on_tag_enter(row, 2)
        )
        self._genre_delegate.value_committed.connect(self._on_genre_committed)
        # Schliesst ein Tag-Editor, wird ein evtl. waehrend des Editierens
        # aufgeschobener Verzeichnis-Rescan angewendet (siehe _populate_from_payload).
        self._artist_delegate.closeEditor.connect(self._on_editor_closed)
        self._genre_delegate.closeEditor.connect(self._on_editor_closed)
        # Auch der DEFAULT-Delegate muss unparken: der Dateinamen-Editor
        # (Spalte 0) laeuft NICHT ueber die Tag-Delegates. Ohne diesen Connect
        # blieb ein waehrend des Umbenennens geparkter Rescan fuer unbegrenzte
        # Zeit liegen (Escape/unveraenderter Commit loest keinen Watcher aus).
        self._table.itemDelegate().closeEditor.connect(self._on_editor_closed)
        # Seit 01.11.2026 hat Spalte 0 einen eigenen Delegate (Validator) —
        # der muss genauso unparken.
        self._filename_delegate.closeEditor.connect(self._on_editor_closed)
        # Klick-Sortierung; Default: "Datei" aufsteigend — wie gehabt. Die
        # Zeilen-Identitaet (Index in _file_paths) liegt als Row-Key auf
        # Spalte 0; alle Datenzugriffe gehen ueber row_key/row_for_key.
        self._table.enable_click_sort(default_col=0)

        # Hinweis Klang-Modell: "einrichten" (noch keins), Baufortschritt oder
        # fertiges, noch nicht verwendetes Ergebnis. Den Stand liefert der
        # GenreSoundService des MainWindow (attach_genre_sound); ohne ihn
        # bleibt die Zeile weg.
        self._sound_service = None
        self._sound_hint_step = None
        self._sound_hint = QWidget(self)
        self._sound_hint.setObjectName("genreSoundHint")
        hint_row = QHBoxLayout(self._sound_hint)
        hint_row.setContentsMargins(0, 0, 0, 0)
        hint_row.setSpacing(8)
        self._sound_hint_label = QLabel("", self._sound_hint)
        self._sound_hint_label.setObjectName("statusLabel")
        self._sound_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self._sound_hint_label.setWordWrap(True)
        hint_row.addWidget(self._sound_hint_label, 1)
        self._btn_genreSoundBtn = QPushButton("", self._sound_hint)
        self._btn_genreSoundBtn.setObjectName("genreSoundBtn")
        self._btn_genreSoundBtn.clicked.connect(self._on_sound_hint_clicked)
        hint_row.addWidget(self._btn_genreSoundBtn, 0, Qt.AlignmentFlag.AlignVCenter)
        self._sound_hint.setVisible(False)
        self._layout.addWidget(self._sound_hint)
        self._layout.addWidget(self._table, 1)

        # Speichert volle Pfade pro Zeile (Index = row)
        self._file_paths: list[Path] = []
        # Guard gegen rekursive cellChanged-Aufrufe beim Befuellen
        self._populating = False
        # Genre-Lauf aktiv: Zellen schreibgeschuetzt (_start/_set_table_editable)
        self._table_locked = False
        self._table.cellChanged.connect(self._on_cell_changed)
        self._table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        # Enter auf einem markierten Track (kein Editor offen) oeffnet die
        # Datei wie der Doppelklick auf den Dateinamen. Das Enter IM Editor
        # bleibt Bestaetigen + Sprung in die naechste Zeile.
        self._table.enable_enter_open(self._on_enter_open)
        # Shift+Entf: selektierte Dateien in den Papierkorb. Der
        # Verzeichniswaechter laedt die Tabelle danach automatisch neu.
        self._table.enable_shift_delete(self._on_delete_rows)

        # Aufgeschobener Verzeichniswaechter-Rescan: feuert der Watcher (z.B. durch
        # unseren eigenen async Genre-Write auf music_dir), WAEHREND der Nutzer
        # gerade eine Zelle editiert, wuerde ein sofortiger Tabellen-Rebuild den
        # offenen Editor zerstoeren ('Cursor springt aus der Spalte'). Der Payload
        # wird dann hier geparkt und nach Editier-Ende verzoegert angewendet.
        self._pending_payload = _NO_PENDING
        # Write-Generation beim Start des Scans, der den geparkten Payload
        # lieferte (siehe _tag_write_gen) — wandert mit dem Payload, damit
        # er nach dem Parken gegen SEINEN Startstand geprueft wird, nicht
        # gegen den eines inzwischen gestarteten Scans (Review 24.10.2026).
        self._pending_gen = 0
        self._pending_apply_timer = QTimer(self)
        self._pending_apply_timer.setSingleShot(True)
        # 250 ms ueberbruecken den Enter-Sprung (Editor schliesst + oeffnet die
        # naechste Zeile) sicher — erst danach gilt das Editieren als beendet.
        self._pending_apply_timer.setInterval(250)
        self._pending_apply_timer.timeout.connect(self._apply_pending_payload)

        # Asynchrone Tag-Writes (Genre + Artist) und Renames: I/O liegt auf
        # Cloud-Laufwerk und darf den GUI-Thread nicht blockieren (sonst 'spackt' der
        # Enter-Sprung im Editor). Ergebnis kommt per Signal zurueck auf den
        # GUI-Thread.
        #
        # EIGENER Pool mit genau EINEM Thread statt globalInstance():
        # * Artist-/Genre-Write (und Rename) derselben Datei sind volle
        #   Read-Modify-Writes des gesamten Tags — parallel verliert der
        #   zuletzt speichernde Task die Frames des anderen (Lost Update).
        # * Der Pool-Destruktor wartet beim Page-Abbau auf laufende Tasks.
        #   Er MUSS deshalb VOR den Signal-Traegern angelegt werden: QObject
        #   zerstoert Kinder in Einfuegereihenfolge, nur so leben die Signale
        #   noch, solange der Destruktor wartet (Muster: skip_list_dialog).
        self._threadpool = QThreadPool(self)
        self._threadpool.setMaxThreadCount(1)
        self._write_signals = _TagWriteSignals(self)
        self._write_signals.written.connect(self._on_tag_written)
        self._rename_signals = _FileRenameSignals(self)
        self._rename_signals.renamed.connect(self._on_file_renamed)
        # Laeuft fuer eine Zeile (Datenindex) gerade ein Rename, werden ihre
        # Tag-Writes bis zum Rename-Callback zurueckgestellt — sonst gingen
        # sie mit dem VERALTETEN Pfad auf die Reise und schluegen fehl.
        self._renames_in_flight: set[int] = set()
        self._deferred_tag_writes: dict[tuple[int, str], str] = {}  # (idx, kind) -> value
        # Laufende Tag-Writes (alle Kinds). Solange > 0, parkt
        # _populate_from_payload einen Watcher-Rescan: die Mehrfachbearbeitung
        # schickt pro markierter Zeile einen Write, seriell auf einem Cloud-Laufwerk — ein
        # Rescan mittendrin zeigte halb geschriebene Werte und ein Rebuild
        # wuerfe die Auswahl weg (siehe _on_tag_written).
        self._tag_writes_in_flight = 0
        # Datenindex -> Anzahl Genre-Writes, die fuer diese Zeile unterwegs
        # oder zurueckgestellt sind (_dispatch_tag_write -> _on_tag_written).
        # Zaehler statt Set: bei zwei Writes derselben Zeile beendete der
        # erste Rueckruf sonst den Eintrag, und eine Bestaetigung schriebe
        # doppelt.
        self._genre_writes_pending: dict[int, int] = {}
        # Datenindizes mit laufender Bestaetigung (Enter auf unveraendertem
        # Genre) — _on_tag_written raeumt sie ab.
        self._confirms_in_flight: set[int] = set()
        # Zuletzt von _update_count_status gesetzter Statustext: nur dieser
        # darf nachgefuehrt werden (_refresh_count_status), ein Lauf-Ergebnis
        # bleibt stehen.
        self._count_status_text = None
        # Generation: zaehlt jeden Start UND jeden Rueckruf eines Tag-Writes.
        # _on_discovery_started merkt sich den Stand beim Scan-Start; weicht
        # er beim Eintreffen des Ergebnisses ab, lief der Scan parallel zu
        # Writes und sein Stand kann veraltet sein — auch wenn beim Eintreffen
        # kein Write mehr unterwegs ist (Scan auf einem Cloud-Laufwerk dauert laenger als
        # die Writes; Review 23.10.2026).
        self._tag_write_gen = 0
        self._scan_write_gen = 0
        # Datenindizes, deren laufender Rename aus einem ARTIST-Edit stammt
        # (_save_artist): scheitert er, wird der zurueckgestellte Artist-Write
        # verworfen und die Zelle zurueckgesetzt (_on_file_renamed).
        self._artist_renames: set[int] = set()
        # Genre-Liste (Config-Key "genres", core/genre_list) — Vorschlagsquelle
        # des Autocomplete neben der Tabelle. Ist sie leer, fuellt refresh()
        # sie EINMALIG aus der Library; danach haengt _on_tag_written jedes
        # neu gespeicherte Genre an.
        self._genres: list[str] = load_genres()
        self._genre_scan_worker = None

    # Config-Flag: Genre-Liste wurde einmal aus der Library befuellt (oder
    # vom Nutzer per Entf gepflegt). Ohne das Flag wuerde eine per Entf
    # geleerte Liste beim naechsten refresh() neu aus den Tags befuellt —
    # samt der eben geloeschten Fragmente (Audit 01.11.2026).
    GENRES_SEEDED_KEY = "genres_seeded"

    def refresh(self):
        super().refresh()
        if not self._genres and not Config().get(self.GENRES_SEEDED_KEY, False):
            self._scan_genres_once()

    def _scan_genres_once(self):
        """Einmaliger Library-Scan fuer die Genre-Liste — im Worker (Cloud-Laufwerk),
        nie auf dem GUI-Thread. Laeuft schon einer, reicht der."""
        if self._genre_scan_worker is not None and self._genre_scan_worker.isRunning():
            return
        library_dir = Config()["library_dir"]
        self._genre_scan_worker = DiscoveryWorker(
            lambda cancel: scan_library_genres(library_dir, cancel_check=cancel)
        )
        self._genre_scan_worker.finished_result.connect(self._on_genres_scanned)
        self._genre_scan_worker.error.connect(
            lambda msg: self._log(t("Library-Genres nicht gelesen: {msg}").format(msg=msg))
        )
        self._genre_scan_worker.start()

    def _on_genres_scanned(self, result: dict):
        genres = result.get("payload")
        # None = abgebrochen oder Library nicht erreichbar: nichts speichern,
        # der naechste Aufruf versucht es erneut.
        if isinstance(genres, list) and genres:
            save_genres(genres)
            self._genres = list(genres)
            cfg = Config()
            cfg.set(self.GENRES_SEEDED_KEY, True)
            cfg.save()
            self._log(t("Genre-Liste aus der Library übernommen: {n} Genres (Einstellung \"genres\")").format(
                n=len(genres),
            ))

    # ------------------------------------------------------------------
    # Klang-Modell: Hinweis und Baufortschritt
    # ------------------------------------------------------------------

    def attach_genre_sound(self, service) -> None:
        """MainWindow._ensure_page: den GenreSoundService anhaengen
        (idempotent, auch nach jedem Neubau der Seite). Gebundene Methode als
        Slot, kein Lambda — PySide trennt sie beim Abbau der Seite."""
        if service is self._sound_service:
            return
        old = self._sound_service
        if old is not None:
            try:
                old.changed.disconnect(self._render_sound_hint)
            except (RuntimeError, TypeError):
                pass
        self._sound_service = service
        if service is not None:
            service.changed.connect(self._render_sound_hint)
        self._render_sound_hint()

    def _render_sound_hint(self) -> None:
        """Hinweiszeile aus dem letzten bekannten Stand des Dienstes (nie
        blockierend). Ohne Dienst oder vor dem ersten Lesen: keine Zeile —
        sonst blitzte 'einrichten' auf, obwohl schon ein Modell da ist."""
        service = self._sound_service
        step = text = button = None
        if service is not None and service.status_known():
            status = service.status()
            active = service.active_version()
            if service.building():
                progress = " · ".join(gs.progress_lines(status)[:2])
                text = t("Klang-Modell wird gebaut: {progress}").format(progress=progress)
                button, step = t("Fortschritt ansehen …"), gs.STEP_BUILD
            elif gs.finished_unused(status.get("last"), active):
                text = t("Ein neues Klang-Modell ist fertig gebaut – sieh dir das Ergebnis an und "
                         "entscheide, ob es verwendet wird.")
                button, step = t("Ergebnis ansehen …"), gs.STEP_RESULT
            elif active is None:
                text = t("Vorschläge werden genauer mit einem eigenen Klang-Modell, gelernt aus den "
                         "Genres deiner Library.")
                button, step = t("Klang-Modell einrichten …"), ""
        self._sound_hint_step = step
        if step is None:
            self._sound_hint.setVisible(False)
            return
        self._sound_hint_label.setText(text)
        self._btn_genreSoundBtn.setText(button)
        self._sound_hint.setVisible(True)

    def _on_sound_hint_clicked(self) -> None:
        if self._sound_hint_step is not None:
            self.genre_setup_requested.emit(self._sound_hint_step)

    def _discovery_scan_fn(self):
        music_dir = Config()["music_dir"]

        def scan(cancel):
            out = []
            if music_dir and os.path.isdir(music_dir):
                files = sorted(
                    f for f in Path(music_dir).rglob("*")
                    if f.suffix.lower() in SUPPORTED_EXTENSIONS
                )
                for filepath in files:
                    if cancel():
                        break
                    # EIN mutagen-Parse fuer Genre, Artist, bestaetigte
                    # Quelle (Marker) und Vorschlaege — Cloud-Laufwerk, jeder
                    # vermiedene Datei-Read zaehlt.
                    genre, artist, confirmed, suggestions = read_row_tags(filepath)
                    out.append((str(filepath), genre, artist, confirmed, suggestions))
            return out

        return scan

    def _on_discovery_started(self):
        self._status.setText(t("Lade Dateien..."))
        # Stand der Write-Generation beim Scan-Start (siehe __init__).
        self._scan_write_gen = self._tag_write_gen

    def _populate_from_payload(self, payload, gen_at_start=None):
        """Wendet ein Discovery-/Rescan-Ergebnis an — OHNE einen offenen
        Inline-Editor zu zerstoeren.

        gen_at_start: Write-Generation beim Start des Scans, der den Payload
        lieferte. None = frisches Ergebnis (BasePage._on_discovery_done):
        dann gilt _scan_write_gen, das noch zu genau diesem Scan gehoert —
        der Neustart eines ausstehenden Scans folgt erst nach diesem Aufruf.
        Geparkte Payloads bringen ihren Stand selbst mit (_pending_gen).

        Aufgerufen bei der Erst-Discovery UND bei jedem Verzeichniswaechter-Rescan
        (mark_dirty -> refresh -> _start_discovery -> _on_discovery_done). Der
        Rescan feuert u.a. durch unseren EIGENEN async Genre-Write/Rename auf
        music_dir (Cloud-Laufwerk). Baute er die Tabelle bedingungslos neu auf, flog der
        Nutzer beim Enter-Durchtippen der Genre-Liste immer wieder 'aus der
        Spalte raus' und die Quelle sprang von 'manual' zurueck auf 'vorhanden'.

        Drei Schutzstufen:
        * Editiert der Nutzer gerade (EditingState) -> Payload parken und erst
          nach Editier-Ende anwenden (_on_editor_closed/_apply_pending).
        * Laeuft noch ein Rename oder Tag-Write -> parken; der letzte
          Callback verwirft den (dann veralteten) Schnappschuss und liest
          frisch ein (_on_file_renamed/_on_tag_written).
        * Aendert der Payload nichts an Dateien/Artists/Genres/Quelle -> gar
          nicht neu bauen (haeufigster Fall nach dem eigenen Write; spart
          Flackern und haelt Editor + Auswahl stabil).
        """
        if gen_at_start is None:
            gen_at_start = self._scan_write_gen
        if self._table.state() == QAbstractItemView.State.EditingState:
            self._pending_payload, self._pending_gen = payload, gen_at_start
            # Scan ist fertig, nur das Anwenden wartet: Zaehler statt 'Lade Dateien...'.
            self._finish_loading_status()
            return
        if self._renames_in_flight:
            # Ein Rename ist noch unterwegs: ein Rebuild vergaebe die
            # Datenindizes neu und verwuerfe die zurueckgestellten Tag-Writes
            # (Review 05.09.2026). Parken — _on_file_renamed plant die
            # Anwendung nach dem letzten Rename (wie nach Editor-Ende).
            self._pending_payload, self._pending_gen = payload, gen_at_start
            # Scan ist fertig, nur das Anwenden wartet: Zaehler statt 'Lade Dateien...'.
            self._finish_loading_status()
            return
        if self._tag_writes_in_flight:
            # Tag-Writes laufen noch (Mehrfachbearbeitung: einer pro markierter
            # Zeile, seriell auf einem Cloud-Laufwerk). Der Rescan stammt aus der Mitte der
            # Serie — ein Rebuild zeigte halb geschriebene Werte und wuerfe die
            # Auswahl weg, die bei der Mehrfachbearbeitung stehen bleiben soll.
            # Parken; _on_tag_written entscheidet nach dem letzten Write.
            self._pending_payload, self._pending_gen = payload, gen_at_start
            # Scan ist fertig, nur das Anwenden wartet: Zaehler statt 'Lade Dateien...'.
            self._finish_loading_status()
            return
        # Lief der Scan parallel zu Tag-Writes (Start vor/mitten in der Serie,
        # Ergebnis erst nach dem letzten Rueckruf), kann sein Stand die Writes
        # noch nicht abbilden. Ein Folge-Scan ohne parallele Writes gilt
        # wieder als sauber — keine Schleife.
        overlapped = gen_at_start != self._tag_write_gen
        self._pending_payload = _NO_PENDING
        if self._payload_matches_table(payload):
            self._finish_loading_status()
            return
        if overlapped:
            # Veralteter Stand: ein Rebuild zeigte alte Werte, setzte die
            # Quelle zurueck und wuerfe die Auswahl weg — stattdessen ueber
            # den Watcher-Pfad frisch einlesen lassen (Review 23.10.2026).
            # Hat der Watcher waehrend des Scans schon einen Neustart
            # angefordert (_scan_pending, BasePage startet ihn direkt nach
            # diesem Aufruf), deckt der es ab — kein zweiter voller
            # Cloud-Scan obendrauf (Review 24.10.2026).
            # Scan ist fertig, nur das Anwenden wartet: Zaehler statt 'Lade Dateien...'.
            self._finish_loading_status()
            if not self._scan_pending:
                self.mark_dirty()
            return
        self._rebuild_table(payload)

    def _finish_loading_status(self):
        """'Lade Dateien...' durch die Dateizahl ersetzen, wenn ein Scan-
        Ergebnis OHNE Rebuild erledigt ist: mit leerem music_dir entsprach der
        leere Payload der leeren Tabelle, und der Hero zeigte fuer immer
        'Lade Dateien...' (Review 18.10.2026). Nur den Lade-Text ersetzen —
        ein Lauf-Ergebnis ('Fertig: 9/10 ...') bleibt stehen."""
        if self._status.text() == t("Lade Dateien..."):
            self._update_count_status()

    def _payload_matches_table(self, payload) -> bool:
        """True, wenn der Payload exakt die aktuelle Tabelle abbildet (gleiche
        Dateien in gleicher Reihenfolge mit gleichem Artist, Genre, Quelle
        UND Vorschlaegen). Die Quelle kommt jetzt mit dem Rescan (Marker in der Datei):
        nach unserem eigenen Write liest er 'manual' wie die Zelle; fehlt der
        Marker inzwischen (Fremd-Tool), weicht die Quelle ab und die Tabelle
        wird neu gebaut."""
        payload = payload or []
        if len(payload) != len(self._file_paths):
            return False
        # Datenindex -> Ansichts-Zeile: die Tabelle kann sortiert sein, dann
        # zeigt Zeile i NICHT den Payload-Eintrag i.
        row_of = {
            self._table.row_key(r): r for r in range(self._table.rowCount())
        }
        for i, entry in enumerate(payload):
            path_str, existing, artist, confirmed, suggestions = _unpack_row(entry)
            if str(self._file_paths[i]) != path_str:
                return False
            view_row = row_of.get(i)
            shown, source, active = self._row_view(existing, confirmed, suggestions)
            expected = (
                (1, artist or "?"),
                (2, shown),
                (3, source),
            )
            for col, value in expected:
                item = self._table.item(view_row, col) if view_row is not None else None
                cell = item.text() if item is not None else ""
                if value != cell:
                    return False
            genre_item = self._table.item(view_row, 2) if view_row is not None else None
            if genre_item is None or tuple(genre_item.data(SUGGEST_ROLE) or ()) != active:
                return False
        return True

    def _on_editor_closed(self, *_args):
        """Ein Zellen-Editor wurde geschlossen. Einen waehrend des Editierens
        aufgeschobenen Rescan verzoegert anwenden — verzoegert, weil der
        Enter-Sprung den Editor schliesst und SOFORT den der naechsten Zeile
        oeffnet (dann darf NICHT neu gebaut werden)."""
        if self._pending_payload is _NO_PENDING:
            return
        self._pending_apply_timer.start()

    def _apply_pending_payload(self):
        """Wendet den geparkten Rescan an, sobald wirklich nicht mehr editiert
        wird. Oeffnete inzwischen wieder ein Editor (Enter-Sprung), wird nichts
        getan — der naechste Editor-Close plant erneut."""
        if self._pending_payload is _NO_PENDING:
            return
        if self._table.state() == QAbstractItemView.State.EditingState:
            return
        payload, gen = self._pending_payload, self._pending_gen
        self._pending_payload = _NO_PENDING
        self._populate_from_payload(payload, gen)

    def _rebuild_table(self, payload):
        """Baut die Tabelle aus dem (Pfad, Genre, Artist, bestaetigte Quelle,
        Vorschlaege)-Payload komplett neu auf. Artist- und Genre-Zelle sind sofort
        editierbar — die Erkennung muss dafür nicht gelaufen sein. Die Quelle-
        Zelle zeigt den kanonischen Text (source_cell_text), uebersetzt wird
        erst im Badge."""
        self._populating = True
        self._table.setRowCount(0)
        self._file_paths.clear()
        # Datenindizes werden neu vergeben — geparkte/laufende Zeilen-Zustaende
        # aus der alten Indexwelt sind ab jetzt bedeutungslos.
        self._renames_in_flight.clear()
        self._artist_renames.clear()
        self._deferred_tag_writes.clear()
        self._genre_writes_pending.clear()
        self._confirms_in_flight.clear()
        for entry in (payload or []):
            path_str, existing, artist, confirmed, suggestions = _unpack_row(entry)
            shown, source_text, active = self._row_view(existing, confirmed, suggestions)
            filepath = Path(path_str)
            row = self._table.rowCount()
            self._table.insertRow(row)
            self._file_paths.append(filepath)

            name_item = QTableWidgetItem(filepath.name)
            name_item.setToolTip(t("Zeile wählen, dann Klick = umbenennen · Doppelklick oder Enter = öffnen"))
            self._table.setItem(row, 0, name_item)

            # UserRole = zuletzt bekannter Wert (Cache fuer den Leer-Revert,
            # damit dieser KEINEN Disk-Read auf dem GUI-Thread macht).
            artist_item = QTableWidgetItem(artist or "?")
            artist_item.setData(Qt.ItemDataRole.UserRole, artist or "?")
            self._table.setItem(row, 1, artist_item)

            # Vorschlagszeile: Zelle und Cache zeigen den besten Vorschlag —
            # ein Revert (Fehlschlag, leer) kehrt zu ihm zurueck, nicht zum
            # Platzhalter in der Datei.
            genre_item = QTableWidgetItem(shown)
            genre_item.setData(Qt.ItemDataRole.UserRole, shown)
            if active:
                for role, value in self._suggestion_roles(active).items():
                    genre_item.setData(role, value)
            self._table.setItem(row, 2, genre_item)

            source_item = QTableWidgetItem(source_text)
            source_item.setToolTip(self._source_tooltip(source_text, existing, confirmed))
            source_item.setFlags(source_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._table.setItem(row, 3, source_item)
            self._table.set_row_key(row, len(self._file_paths) - 1)
        self._table.reapply_sort()
        self._populating = False
        if self._table_locked:
            self._set_table_editable(False)
        self._update_count_status()

    def _update_count_status(self):
        """Statuszeile nach einem abgeschlossenen Scan: Anzahl der Dateien
        (plus Anzahl 'vorbelegt'- und Vorschlags-Zeilen, falls vorhanden —
        beides ist noch offen) bzw. 'Keine Dateien im Verzeichnis'. Merkt sich
        den Text fuer _refresh_count_status."""
        count = len(self._file_paths)
        if count:
            text = t("{count} Dateien gefunden").format(count=count)
            n = self._unverified_count()
            if n > 0:
                text += t(" · {n} vorbelegt").format(n=n)
            n = self._unverified_count(self.SUGGESTED)
            if n > 0:
                text += t(" · {n} mit Vorschlag").format(n=n)
        else:
            text = t("Keine Dateien im Verzeichnis")
        self._status.setText(text)
        self._count_status_text = text

    def _unverified_count(self, cell_text: str | None = None) -> int:
        """Anzahl der Zeilen, deren Quelle-Zelle cell_text zeigt (Standard
        'vorbelegt')."""
        wanted = cell_text or self.UNVERIFIED
        count = 0
        for row in range(self._table.rowCount()):
            item = self._table.item(row, 3)
            if item is not None and item.text() == wanted:
                count += 1
        return count

    def _refresh_count_status(self):
        """Zaehler nachfuehren (nach Merge/Write) — aber nur, wenn die
        Statuszeile noch den Zaehlertext zeigt. Ein Lauf-Ergebnis ('Fertig:
        ...') oder 'Lade Dateien...' bleibt stehen."""
        if self._status.text() == self._count_status_text:
            self._update_count_status()

    def _set_table_editable(self, editable: bool):
        """Schaltet die Bearbeitbarkeit der Dateiname-/Artist-/Genre-Zellen
        ALLER Zeilen ueber die Item-Flags. Darueber laufen saemtliche
        Editor-Wege (Klick auf markierte Zeile, F2, Doppelklick, Enter-
        Sprung): fuer ein Item ohne ItemIsEditable oeffnet Qt keinen Editor.
        Datei oeffnen (Doppelklick/Enter) bleibt moeglich, Shift+Entf faengt
        der Busy-Guard. setFlags loest cellChanged aus — darum _populating."""
        prev = self._populating
        self._populating = True
        try:
            for row in range(self._table.rowCount()):
                for col in (0, 1, 2):
                    item = self._table.item(row, col)
                    if item is None:
                        continue
                    flags = item.flags()
                    if editable:
                        flags |= Qt.ItemFlag.ItemIsEditable
                    else:
                        flags &= ~Qt.ItemFlag.ItemIsEditable
                    item.setFlags(flags)
        finally:
            self._populating = prev

    def _close_open_editor(self):
        """Schliesst einen offenen Zellen-Editor OHNE Commit. Der Start-Button
        (PlayButton, TabFocus) nimmt dem Editor beim Klick keinen Fokus — er
        bliebe sonst ueber die Sperre hinweg offen, und sein spaeteres Enter
        bzw. der Fokusverlust schriebe per setModelData in die Zelle, obwohl
        das Editable-Flag fehlt (Review 25.10.2026)."""
        if self._table.state() != QAbstractItemView.State.EditingState:
            return
        editor = self._table.indexWidget(self._table.currentIndex())
        if editor is None:
            editor = QApplication.focusWidget()
            if editor is None or not self._table.isAncestorOf(editor):
                return
        self._table.closeEditor(editor, QAbstractItemDelegate.EndEditHint.RevertModelCache)

    def _revert_locked_cell(self, row: int, col: int, idx: int):
        """Zweites Netz hinter der Editor-Sperre: kommt waehrend des Laufs doch
        ein Zellenwert an (Commit eines noch offenen Editors), wird er
        verworfen und die Zelle auf den letzten bekannten Wert gesetzt."""
        item = self._table.item(row, col)
        if item is None:
            return
        old = self._file_paths[idx].name if col == 0 else (item.data(Qt.ItemDataRole.UserRole) or "?")
        if item.text() != old:
            prev = self._populating
            self._populating = True
            try:
                item.setText(old)
            finally:
                self._populating = prev
        self._log(t("Tabelle ist während des Laufs gesperrt — Änderung verworfen."))

    def _merge_results(self, results):
        """Lauf-Ergebnis in die STEHENDE Tabelle mergen (Pfad -> Zeile) statt
        sie neu zu bauen: bei Stop oder uebersprungenen Dateien (Exception in
        detect) liefert der Worker nur einen Teil — die uebrigen Zeilen
        bleiben sichtbar (Review 25.10.2026). Umbenannte Dateien
        (_normalize_filename) finden ihre Zeile ueber original_path;
        unbekannte Pfade werden angehaengt (Tabelle war z.B. noch leer).
        Datenindizes bleiben stabil, Renames/Deferred-Writes bleiben gueltig."""
        prev = self._populating
        self._populating = True
        try:
            index_of = {str(p): i for i, p in enumerate(self._file_paths)}
            for r in results:
                filepath = Path(r["filepath"])
                idx = index_of.get(str(filepath))
                if idx is None and r.get("original_path"):
                    idx = index_of.pop(str(Path(r["original_path"])), None)
                artist = r.get("artist") or "?"
                # Kanonischer Quelle-Text wie bei der Discovery: nur ein
                # bestaetigtes Ergebnis zeigt seine Quelle, sonst 'Vorschlag',
                # 'vorbelegt' bzw. '—' — so passt der naechste Rescan ohne
                # Rebuild.
                confirmed = r.get("source") if r.get("confirmed") else None
                genre, source, active = self._row_view(
                    r.get("genre"), confirmed, tuple(r.get("suggestions") or ()),
                )
                source_tip = self._source_tooltip(source, r.get("genre"), confirmed)
                if idx is None:
                    row = self._table.rowCount()
                    self._table.insertRow(row)
                    self._file_paths.append(filepath)
                    idx = len(self._file_paths) - 1
                    name_item = QTableWidgetItem(filepath.name)
                    name_item.setToolTip(t("Zeile wählen, dann Klick = umbenennen · Doppelklick oder Enter = öffnen"))
                    self._table.setItem(row, 0, name_item)
                    self._table.setItem(row, 1, QTableWidgetItem(artist))
                    self._table.setItem(row, 2, QTableWidgetItem(genre))
                    source_item = QTableWidgetItem(source)
                    source_item.setFlags(source_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self._table.setItem(row, 3, source_item)
                    self._table.set_row_key(row, idx)
                else:
                    self._file_paths[idx] = filepath
                    row = self._table.row_for_key(idx)
                    if row < 0:
                        continue
                    self._table.item(row, 0).setText(filepath.name)
                    self._table.item(row, 1).setText(artist)
                    self._table.item(row, 2).setText(genre)
                    self._table.item(row, 3).setText(source)
                index_of[str(filepath)] = idx
                self._table.item(row, 3).setToolTip(source_tip)
                # UserRole = Cache fuer den Leer-Revert beim Editieren
                self._table.item(row, 1).setData(Qt.ItemDataRole.UserRole, artist)
                genre_item = self._table.item(row, 2)
                genre_item.setData(Qt.ItemDataRole.UserRole, genre)
                for role, value in self._suggestion_roles(active).items():
                    genre_item.setData(role, value)
            self._table.reapply_sort()
        finally:
            self._populating = prev
        self._refresh_count_status()

    def _start(self):
        if self._renames_in_flight:
            # Ein Scan baut die Tabelle neu und vergibt Datenindizes neu — ein
            # noch laufender Rename wuerde seine zurueckgestellten Writes
            # verlieren oder auf eine fremde Zeile treffen (Review 05.09.2026).
            self._log(t("Scan nicht gestartet — eine Umbenennung läuft noch. Bitte kurz warten."))
            return
        music_dir = Config()["music_dir"]
        self._set_running(True)
        self._progress_reset(self._progress)
        self._pending_payload = _NO_PENDING  # expliziter Neu-Scan verwirft Geparktes
        # Die Tabelle bleibt waehrend des Laufs SICHTBAR (bis 25.10.2026 wurde
        # sie hier geleert) — nur schreibgeschuetzt: der Lauf schreibt die
        # Tags selbst, ein paralleler Edit/Rename ginge verloren oder traefe
        # eine umbenannte Datei. Indexwelt bleibt gueltig; _on_finished
        # baut sie aus dem Ergebnis neu auf.
        self._close_open_editor()
        self._table_locked = True
        self._set_table_editable(False)
        self._status.setText(t("Scanne... (Tags sind während des Laufs gesperrt)"))

        # Mit Dienst meldet der Lauf die Klang-Nutzung an (keine Installation
        # ersetzt torch waehrenddessen) und startet ihn nicht waehrend eines
        # Baus.
        self._worker = GenreWorker(music_dir, sound_service=self._sound_service)
        self._worker.log_message.connect(self._on_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_result.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _stop(self):
        if self._worker:
            self._worker.cancel()
        self._show_stopping()

    def _on_log(self, msg: str):
        self._log(msg)

    def _on_progress(self, current: int, total: int):
        self._progress.setMaximum(total)
        self._progress.setValue(current)
        self._set_progress_text(
            t("Verarbeite {current}/{total}...").format(current=current, total=total)
        )

    def _on_finished(self, result: dict):
        # Nach einem Stop ist der Lauf nicht "fertig": gelb + "Abgebrochen"
        # statt gruener, voller Leiste (die Player-Leiste nennt den Stand).
        aborted = self._run_aborted(result)
        self._set_running(False)
        self._table_locked = False
        self._progress_done(self._progress, success=not aborted)
        total = result.get("total", 0)
        detected = result.get("detected", 0)
        key = (
            "Abgebrochen: {detected}/{total} Genres erkannt" if aborted
            else "Fertig: {detected}/{total} Genres erkannt"
        )
        self._status.setText(t(key).format(detected=detected, total=total))

        # Ergebnis per Pfad in die stehende Tabelle mergen (siehe
        # _merge_results) — Zeilen ohne Ergebnis (Stop, uebersprungene
        # Dateien) bleiben sichtbar; danach alles wieder editierbar.
        self._merge_results(result.get("results", []))
        self._set_table_editable(True)

    def _on_error(self, msg: str):
        self._set_running(False)
        self._table_locked = False
        self._set_table_editable(True)  # Tabelle blieb stehen — wieder freigeben
        self._progress_done(self._progress, success=False)
        self._status.setText(t("Fehler: {msg}").format(msg=msg))
        self._log(t("FEHLER: {msg}").format(msg=msg))

    # ------------------------------------------------------------------
    # Inline-Bearbeitung: Genre-Tag speichern / Datei umbenennen
    # ------------------------------------------------------------------

    def _row_data_index(self, row: int) -> int:
        """Ansichts-Zeile -> Index in _file_paths (Row-Key). -1 wenn die Zeile
        keine (gueltige) Identitaet traegt — die Tabelle kann sortiert sein,
        ein direkter Index-Zugriff traefe dann die falsche Datei."""
        key = self._table.row_key(row)
        if isinstance(key, int) and 0 <= key < len(self._file_paths):
            return key
        return -1

    def _genre_counts(self) -> dict[str, int]:
        """Vorschlagsquelle des Genre-Autocomplete: jedes Genre der Tabelle mit
        seiner Haeufigkeit, dazu die Genre-Liste (Config "genres") und die
        Ziel-Genres der Erkennung (Haeufigkeit 0 — so hat auch eine noch
        ungetaggte Bibliothek Vorschlaege).

        Nur Genres, die der Export annimmt: keine Platzhalter/Marker (in
        beliebiger Schreibweise) und nichts, was als Library-Ordner unbrauchbar
        ist (roher Store-Tag 'Hard Dance / Hardcore'). Schreibvarianten
        ('HARDSTYLE', 'hardstyle') fallen zu EINEM Vorschlag zusammen: die
        Schreibweise der Erkennung, sonst die haeufigste."""
        canonical = {name.casefold(): name for _pattern, name in GenreDetector._GENRE_RULES}
        spellings: dict[str, dict[str, int]] = {}  # casefold -> {Schreibweise: Anzahl}

        def add(genre: str, weight: int) -> None:
            genre = (genre or "").strip()
            fold = genre.casefold()
            # is_valid_genre: gesperrte Nicht-Genres ("Hard") auch dann nicht
            # vorschlagen, wenn eine Datei den Tag noch traegt (Tabellenzeile).
            if (not is_valid_genre(genre) or fold in self._NO_GENRE_FOLDED
                    or Exporter.library_folder(genre)[1] is None):
                return
            # So wird es ohnehin gespeichert (_save_genre).
            genre = GenreDetector._capitalize_genre(genre) or genre
            variants = spellings.setdefault(fold, {})
            variants[genre] = variants.get(genre, 0) + weight

        for row in range(self._table.rowCount()):
            item = self._table.item(row, 2)
            if item is None or item.data(SUGGEST_ROLE):
                # Vorschlagszeile: das Genre ist noch nicht vergeben, es soll
                # die Vervollstaendigung nicht nach vorne ziehen.
                continue
            add(item.text(), 1)
        for genre in self._genres:
            add(genre, 0)
        counts = {name: 0 for name in canonical.values()}
        for fold, variants in spellings.items():
            name = canonical.get(fold) or max(
                variants, key=lambda v: (variants[v], sum(c.islower() for c in v), v)
            )
            counts[name] = sum(variants.values())
        return counts

    def _on_delete_rows(self, keys: list):
        # Shift+Entf -> Papierkorb (BasePage-Helfer); Keys sind _file_paths-Indizes.
        self._delete_rows_to_trash(
            keys,
            lambda k: self._file_paths[k]
            if isinstance(k, int) and 0 <= k < len(self._file_paths) else None,
        )

    def _on_cell_changed(self, row: int, col: int):
        if self._populating:
            return
        idx = self._row_data_index(row)
        if idx < 0:
            return
        if self._table_locked:
            self._revert_locked_cell(row, col, idx)
            return

        if col == 0:
            self._rename_file(row, self._file_paths[idx])
        elif col in (1, 2):
            filepath = self._file_paths[idx]
            item = self._table.item(row, col)
            new_value = item.text().strip()
            if item.text() != new_value:
                # Getrimmten Wert in die Zelle zurueckschreiben — der Rescan
                # vergleicht den ZELLENTEXT gegen den (gestrippt gelesenen)
                # Tag; " X" != "X" erzwaenge sonst einen Rebuild, der u.a. die
                # Quelle-Spalte von "manual" zuruecksetzt.
                self._populating = True
                item.setText(new_value)
                self._populating = False
            if col == 1:
                self._save_artist(row, filepath, new_value)
            else:
                self._save_genre(row, filepath, new_value)

    def _multi_edit_keys(self, row: int) -> list[int]:
        """Datenindizes der ANDEREN markierten Zeilen, wenn die Ansichts-Zeile
        ``row`` Teil einer Mehrfachauswahl ist — sonst leer. Leer auch, wenn
        die bearbeitete Zeile selbst nicht markiert ist: Strg+Klick nimmt eine
        Zeile aus der Auswahl, laesst sie aber 'current', F2 editiert sie
        dann — die uebrigen markierten Zeilen duerfen davon nichts abbekommen."""
        idx = self._row_data_index(row)
        if idx < 0:
            return []
        keys = [
            k for k in self._table.selected_row_keys()
            if isinstance(k, int) and 0 <= k < len(self._file_paths)
        ]
        if idx not in keys:
            return []
        return [k for k in keys if k != idx]

    def _on_genre_suggestion_removed(self, genre: str):
        """Entf im Autocomplete-Popup: Genre aus Config-Liste + eigener Liste
        nehmen. Tags bleiben — traegt noch eine Tabellenzeile das Genre, wird
        es weiterhin (aus der Tabelle) vorgeschlagen; Datei-Tags aendert das
        nicht."""
        removed = remove_genre(genre)
        before = len(self._genres)
        self._genres = [g for g in self._genres if g.casefold() != genre.casefold()]
        if removed or len(self._genres) != before:
            self._log(t("Genre-Vorschlag entfernt: {genre}").format(genre=genre))
            # Liste wird vom Nutzer gepflegt — nie wieder aus den Tags befuellen.
            cfg = Config()
            if not cfg.get(self.GENRES_SEEDED_KEY, False):
                cfg.set(self.GENRES_SEEDED_KEY, True)
                cfg.save()

    def _on_genre_committed(self, row: int, text: str, changed: bool = True):
        """Mehrfachbearbeitung wie in Serato DJ Pro: ist die bearbeitete Zeile
        Teil einer Mehrfachauswahl, bekommt jede andere markierte Zeile
        dasselbe Genre — ueber ihre Zelle, damit pro Zeile der normale
        Speicherpfad greift (cellChanged -> _save_genre -> async Write,
        Rename-Rueckstellung, Fehler-Revert, Quelle 'manual' erst nach Erfolg).
        Zeilen, die den Wert schon zeigen, bekommen keinen Zellen-Edit; ist
        ihr Genre nur 'vorbelegt', wird es bestaetigt (_confirm_unchanged),
        sonst bleiben sie unberuehrt (kein nutzloser Cloud-Write).

        Die bearbeitete Zeile selbst laeuft bei geaendertem Wert (changed)
        ueber cellChanged — kein zweiter Write. Das Signal kommt auch bei
        unveraendertem Wert: dann bestaetigt Enter/Tab ein 'vorbelegt'-Genre
        dieser Zeile, und das Genre EINES Tracks laesst sich auf die anderen
        markierten uebertragen, ohne es neu zu tippen."""
        if not changed:
            self._confirm_unchanged(row, text)
        others = self._multi_edit_keys(row)
        if not others:
            return
        genre = text.strip()
        if not genre:
            # Leer bestaetigt = Genre ENTFERNEN — wie jeder andere Wert auch
            # auf alle markierten Zeilen (Serato-Semantik; Review 01.11.2026:
            # vorher blieb der Rest still stehen). Zeilen ohne Genre ('?')
            # brauchen keinen Write.
            cleared = 0
            for key in others:
                view_row = self._table.row_for_key(key)
                item = self._table.item(view_row, 2) if view_row >= 0 else None
                if item is None or item.text().strip() in ("", "?"):
                    continue
                item.setText("")  # -> cellChanged -> _save_genre(view_row, "") -> Clear-Write
                cleared += 1
            if cleared:
                self._log(t("Genre für {n} markierte Tracks entfernt").format(n=cleared + 1))
            return
        if genre.casefold() in self._NO_GENRE_FOLDED:
            # Zeile ohne Genre zeigt '?' — unveraendert bestaetigt darf der
            # Platzhalter (oder ein Marker der Erkennung) nicht als Tag auf
            # die anderen markierten Tracks gehen (Review 23.10.2026).
            self._log(t("Platzhalter wird nicht auf markierte Tracks übertragen: {genre}").format(genre=genre))
            return
        genre = GenreDetector._capitalize_genre(genre) or genre
        changed_rows = 0
        confirmed = 0
        for key in others:
            view_row = self._table.row_for_key(key)
            item = self._table.item(view_row, 2) if view_row >= 0 else None
            if item is None:
                continue
            if item.text() == genre:
                # Wert steht schon da — nur ein 'vorbelegt'-Genre bestaetigen.
                if self._confirm_unchanged(view_row, genre):
                    confirmed += 1
                continue
            item.setText(genre)  # -> cellChanged -> _save_genre(view_row, ...)
            changed_rows += 1
        if changed_rows or confirmed:
            self._log(t("Genre für {n} markierte Tracks gesetzt: {genre}").format(
                n=len(others) + 1, genre=genre,
            ))

    def _confirm_unchanged(self, view_row: int, text: str) -> bool:
        """Bestaetigt ein unveraendertes 'vorbelegt'-Genre bzw. den angezeigten
        Vorschlag (Enter/Tab/Shift+Tab
        ohne Aenderung, bzw. markierte Zeile, die den Wert schon zeigt): ein
        Genre-Write mit Marker, Quelle 'manual' erst nach Erfolg
        (_on_tag_written). True, wenn ein Write dispatcht wurde.

        Nichts tun bei gesperrter Tabelle, bei einem noch laufenden oder
        zurueckgestellten Genre-Write dieser Zeile (sonst Doppel-Write), bei
        leerem Wert oder Platzhalter ('?' / Marker der Erkennung) und bei
        schon bestaetigtem Genre (Quelle nicht 'vorbelegt')."""
        idx = self._row_data_index(view_row)
        if idx < 0 or self._table_locked or idx in self._genre_writes_pending:
            return False
        genre = text.strip()
        if not genre or genre.casefold() in self._NO_GENRE_FOLDED:
            return False
        genre_item = self._table.item(view_row, 2)
        source_item = self._table.item(view_row, 3)
        if genre_item is None or source_item is None:
            return False
        if source_item.text() not in (self.UNVERIFIED, self.SUGGESTED):
            return False  # schon bestaetigt oder kein Genre
        value = GenreDetector._capitalize_genre(genre) or genre
        if value != genre_item.text():
            # Wie _save_genre: Zelle zeigt den geschriebenen Wert — sonst
            # passte der naechste Rescan nicht zur Tabelle.
            self._populating = True
            genre_item.setText(value)
            self._populating = False
        self._confirms_in_flight.add(idx)
        self._dispatch_tag_write(view_row, self._file_paths[idx], value, "genre")
        return True

    def _on_tag_enter(self, row: int, col: int):
        """Nach Enter in einer Tag-Spalte (Artist/Genre): Editor der naechsten
        Zeile in DERSELBEN Spalte oeffnen. In der Genre-Spalte ist das die
        naechste Zeile, die noch eine Entscheidung braucht
        (_next_undecided_row); die Artist-Spalte nimmt die direkt folgende.

        Greift unabhaengig davon, ob sich der Wert geaendert hat (das
        eigentliche Speichern erledigt _on_cell_changed/_save_* weiterhin).
        Die Zielzeile wird als Row-Key + Pfad festgehalten, NICHT als
        Ansichts-Zeile: baut ein Watcher-Rescan die Tabelle um, bevor der
        singleShot feuert, saesse auf derselben Ansichts-Zeile sonst eine
        fremde Datei — und der naechste getippte Wert ginge auf die falsche
        Platte.

        Bei einer Mehrfachauswahl bleibt der Sprung aus: Enter hat nur
        bestaetigt (und das Genre auf alle markierten Zeilen geschrieben); das
        Oeffnen der naechsten Zeile zoege die Auswahl auf diese zusammen —
        Serato bleibt hier ebenfalls stehen."""
        if self._multi_edit_keys(row):
            return
        next_row = self._next_undecided_row(row) if col == 2 else row + 1
        if not (0 <= next_row < self._table.rowCount()):
            return
        key = self._table.row_key(next_row)
        if not (isinstance(key, int) and 0 <= key < len(self._file_paths)):
            return
        path = str(self._file_paths[key])
        # Verzoegert ausfuehren, damit Qt den gerade geschlossenen Editor
        # sauber abbaut, bevor wir den naechsten oeffnen.
        QTimer.singleShot(0, lambda k=key, p=path, c=col: self._edit_tag_cell(k, p, c))

    def _next_undecided_row(self, row: int) -> int:
        """Naechste Ansichts-Zeile UNTER ``row``, deren Genre noch eine
        Entscheidung braucht: Quelle 'vorbelegt' oder kein Genre ('—'). -1,
        wenn darunter keine mehr kommt (dann oeffnet sich kein Editor).

        Anforderung (12.12.2026): Nach dem Auswaehlen bzw. Bestaetigen eines
        Genres springt der Editor in die Zelle des naechsten Tracks, dessen
        Genre weder schon auf "Manual" steht noch automatisch bezogen wurde -
        also nur zu "vorbelegten" Tracks oder Tracks ohne Genre. Vorher ging
        der Sprung immer in die direkt folgende Zeile - auch wenn deren Genre
        laengst von Hand gesetzt oder vom Lauf bezogen war (SOURCE_LABELS:
        manual, Last.fm, Spotify). Diese Zeilen werden uebersprungen.

        Es zaehlt die Reihenfolge der ANSICHT (Sortierung), und nur nach
        unten: am Ende der Liste ist Schluss, kein Ruecksprung nach oben.

        Vorschlagszeilen ("Vorschlag") sind offen, "Abgestimmt" ist
        entschieden (15.12.2026)."""
        decided = set(self.SOURCE_LABELS.values())
        for candidate in range(row + 1, self._table.rowCount()):
            source_item = self._table.item(candidate, 3)
            if source_item is None or source_item.text() not in decided:
                return candidate
        return -1

    def _edit_tag_cell(self, key: int, path: str, col: int, _attempts: int = 0):
        """Selektiert die Tag-Zelle (Artist/Genre) der per Row-Key adressierten
        Zeile und oeffnet ihren Editor. Zeigt der Key inzwischen eine andere
        Datei (Rebuild dazwischen), passiert bewusst NICHTS.

        Robust gegen die Race nach dem Enter-Commit: Qt kann nach dem Schliessen
        des vorherigen Editors noch kurz im EditingState haengen — der Commit +
        Editor-Abbau laeuft teils ueber die Event-Queue, zusaetzlich verzoegert
        durch den synchronen Tag-Write auf einem Netz-/Cloud-Laufwerk.
        editItem() verpufft dann STILL: Qt's edit() bricht bei
        state()==EditingState wirkungslos ab, der Cursor "faellt aus dem Feld".
        In dem Fall einen Event-Loop-Tick warten und erneut versuchen, bis der
        State frei ist — hart begrenzt, damit kein Endlos-Reschedule entsteht.
        """
        if not (0 <= key < len(self._file_paths)):
            return
        if str(self._file_paths[key]) != path:
            return  # Tabelle wurde umgebaut — Ziel-Key zeigt eine andere Datei
        row = self._table.row_for_key(key)
        if row < 0:
            return
        item = self._table.item(row, col)
        if item is None:
            return
        if (self._table.state() == QAbstractItemView.State.EditingState
                and _attempts < 20):
            QTimer.singleShot(
                0,
                lambda k=key, p=path, c=col, a=_attempts + 1: self._edit_tag_cell(k, p, c, a),
            )
            return
        self._table.setCurrentCell(row, col)
        self._table.editItem(item)

    def _on_cell_double_clicked(self, row: int, col: int):
        idx = self._row_data_index(row)
        if idx < 0:
            return
        if col == 0:
            # Dateiname-Spalte: Doppelklick öffnet die Datei.
            self._open_file(self._file_paths[idx])
        elif col in (1, 2):
            # Artist-/Genre-Spalte: Doppelklick auf eine NICHT markierte Zeile
            # (erster Klick markiert nur) startet das Bearbeiten direkt. Auf
            # einer markierten Zeile hat schon der erste Klick den Editor
            # geoeffnet (enable_click_edit, instant) — dann landet der zweite
            # Klick im Editor und dieser Handler feuert gar nicht.
            item = self._table.item(row, col)
            if item is not None and self._table.state() != QAbstractItemView.State.EditingState:
                self._table.editItem(item)

    def _on_enter_open(self, key):
        # Enter auf dem markierten Track; key ist der _file_paths-Index.
        if isinstance(key, int) and 0 <= key < len(self._file_paths):
            self._open_file(self._file_paths[key])

    def has_pending_file_ops(self) -> bool:
        """Sind noch Tag-Writes oder Umbenennungen dieser Page unterwegs (auch
        zurueckgestellte)? MainWindow.pending_file_ops fragt das ab: solange
        bestaetigt der Export-Dialog keine Genres (Lost Update — beide Seiten
        schreiben den GANZEN Tag)."""
        return bool(self._tag_writes_in_flight or self._renames_in_flight
                    or self._deferred_tag_writes)

    def _preview_queue(self):
        return self._queue_from_table(
            self._table,
            lambda k: self._file_paths[k]
            if isinstance(k, int) and 0 <= k < len(self._file_paths) else None,
        )

    def _rename_file(self, row: int, old_path: Path):
        """Benennt die Datei direkt auf der Platte um — ohne Zwischenspeicher.

        Wird durch cellChanged ausgelöst, sobald die Bearbeitung der
        Dateinamen-Zelle abgeschlossen ist (Enter / Fokuswechsel).
        """
        item = self._table.item(row, 0)
        new_text = item.text().strip()
        original_ext = old_path.suffix  # z.B. ".mp3"

        def _revert():
            self._populating = True
            item.setText(old_path.name)
            self._populating = False

        if not new_text:
            self._log(t("Dateiname darf nicht leer sein."))
            _revert()
            return

        # Endung erhalten: fehlt sie im neuen Namen, wird die alte angehängt.
        if original_ext and not new_text.lower().endswith(original_ext.lower()):
            new_name = new_text + original_ext
        else:
            new_name = new_text

        # Mehrfache Leerzeichen vor "(" auf eines reduzieren und eine
        # Fassungsangabe hinter einem zweiten " - " in Klammern setzen
        # ("Artist - Titel - Techno Version" -> "Artist - Titel (Techno
        # Version)") — dieselben Regeln, die auch der Scan auf alle Tracks
        # anwendet (02.12.2026).
        new_name = GenreDetector.collapse_spaces_before_paren(new_name)

        stem = new_name[: -len(original_ext)] if original_ext else new_name
        typed_ext = new_name[len(stem):]
        bracketed = bracket_version_tail(stem)
        # Die Eingabe nimmt genau die Klammer zurueck, die die Regel
        # gesetzt hat ('Part One (The Final Cut)' -> 'Part One - The
        # Final Cut'): ein echter Titel mit ' - '. Dann gilt die Eingabe —
        # sonst kaeme der alte Name heraus und die Zelle spraenge still
        # zurueck (03.12.2026). Der naechste Scan klammert
        # wieder; das sagt der Hinweis (erst, wenn umbenannt wird).
        kept_typed = bracketed != stem and (bracketed + typed_ext).lower() == old_path.name.lower()
        if not kept_typed:
            stem = bracketed
        new_name = stem + typed_ext
        if not stem.strip():
            self._log(t("Dateiname darf nicht leer sein."))
            _revert()
            return

        # Ungültige / pfadtrennende Zeichen (Windows) abfangen — der Editor
        # laesst sie nicht mehr zu (install_filename_validator), hier bleibt
        # das Netz fuer programmatische Aenderungen.
        if any(c in INVALID_FILENAME_CHARS for c in new_name):
            self._log(t("Ungültiger Dateiname: {name}").format(name=new_name))
            _revert()
            return

        new_path = old_path.parent / new_name

        # Kein echter Namenswechsel — nur die Anzeige normalisieren.
        # str-Vergleich, NICHT Path ==: pathlib vergleicht auf Windows
        # case-insensitiv, und dann waere 'old' -> 'Old' hier still
        # verschluckt worden (Review 05.09.2026) — der case_only-Zweig unten
        # existiert genau fuer diesen Fall.
        if str(new_path) == str(old_path):
            if item.text() != old_path.name:
                self._populating = True
                item.setText(old_path.name)
                self._populating = False
            return

        # Kollision — außer es ist dieselbe Datei mit anderer Groß-/Kleinschreibung.
        case_only = (
            new_path.parent == old_path.parent
            and new_path.name.lower() == old_path.name.lower()
        )
        # I/O off-thread: der Kollisions-Check (exists) UND rename() blockieren
        # sonst den GUI-Thread auf einem Cloud-Laufwerk. Die Zelle zeigt vorerst optimistisch
        # den neuen Namen; _on_file_renamed korrigiert bei Kollision/Fehler und
        # aktualisiert bei Erfolg gespeicherten Pfad + Anzeige. Der Task traegt
        # den DATENINDEX (Row-Key), nicht die Ansichts-Zeile — die kann sich
        # bis zum Callback durch Sortieren verschoben haben.
        idx = self._row_data_index(row)
        if idx < 0:
            return
        if idx in self._renames_in_flight:
            # Der vorige Rename dieser Zeile ist noch unterwegs — old_path
            # waere veraltet, der zweite Rename schluege still fehl und der
            # Callback des ersten wuerde Writes falsch zuordnen. Ablehnen;
            # der Nutzer wiederholt die Eingabe nach dem Callback.
            self._log(t("Umbenennung läuft noch — bitte kurz warten: {name}").format(name=old_path.name))
            _revert()
            return
        # Tag-Writes dieser Zeile bis zum Rename-Callback zurueckstellen —
        # sie wuerden sonst mit dem alten Pfad dispatcht (siehe
        # _dispatch_tag_write/_on_file_renamed).
        self._renames_in_flight.add(idx)
        # Im Vorhoer-Player geladen? Dann ist die Datei gesperrt (WinError 32).
        # Freigeben UND bis zum Rename-Callback sperren — Auto-Weiter/Doppel-
        # klick duerfen sie in der Zwischenzeit nicht neu laden (Audit 01.11.2026).
        preview_player.release_file(str(old_path))
        preview_player.lock_paths([str(old_path), str(new_path)])
        self._threadpool.start(
            _FileRenameTask(idx, str(old_path), str(new_path), case_only, self._rename_signals)
        )
        if kept_typed:
            self._log(t("Schreibweise wie eingegeben: {name} — ein späterer Genre-Scan "
                        "setzt die Angabe wieder in Klammern.").format(name=new_name))

    def _on_file_renamed(self, idx: int, status: str, old_path: str, new_path: str, error: str):
        """Ergebnis einer asynchronen Umbenennung — laeuft wieder auf dem
        GUI-Thread. idx ist der Datenindex (Row-Key); die Ansichts-Zeile wird
        erst hier aufgeloest. Validiert, dass die Zeile noch die (alte) Datei
        zeigt, bevor sie Pfad/Anzeige anfasst (die Tabelle koennte neu
        aufgebaut worden sein)."""
        # Player-Sperre der beiden Pfade aufheben (s. _rename_file).
        preview_player.unlock_paths([old_path, new_path])
        # Zurueckgestellte Tag-Writes IMMER einsammeln (auch wenn das Signal
        # veraltet ist) — sonst blieben sie fuer unbegrenzte Zeit liegen.
        self._renames_in_flight.discard(idx)
        if not self._renames_in_flight and self._pending_payload is not _NO_PENDING:
            # Letzter Rename zurueck. Der waehrenddessen geparkte Rescan ist ein
            # Schnappschuss von VOR dem Rename — ihn anzuwenden rollte die
            # Tabelle auf den verschwundenen Namen zurueck und machte die
            # gerade dispatchten Writes 'stale' (Review 05.09.2026). Also
            # verwerfen und ueber den Watcher-Pfad frisch einlesen lassen.
            self._pending_payload = _NO_PENDING
            self._pending_apply_timer.stop()
            self.mark_dirty()
        deferred = [
            (kind, self._deferred_tag_writes.pop((idx, kind)))
            for kind in ("artist", "genre")
            if (idx, kind) in self._deferred_tag_writes
        ]
        from_artist_edit = idx in self._artist_renames
        self._artist_renames.discard(idx)
        if from_artist_edit and status != "ok":
            # Der Rename kam aus einem Artist-Edit und ist gescheitert: den
            # zurueckgestellten Artist-Write verwerfen — der Tag wuerde sonst
            # vom Dateinamen abweichen und beim naechsten Genre-Scan wieder
            # kassiert. Genre-Writes derselben Zeile bleiben unberuehrt.
            deferred = [(k, v) for k, v in deferred if k != "artist"]
        if not (0 <= idx < len(self._file_paths)):
            return
        if str(self._file_paths[idx]) != old_path:
            return  # Signal veraltet — Zeile zeigt inzwischen eine andere Datei
        view_row = self._table.row_for_key(idx)
        item = self._table.item(view_row, 0) if view_row >= 0 else None
        old_name, new_name = Path(old_path).name, Path(new_path).name
        if status == "ok":
            self._file_paths[idx] = Path(new_path)
            self._populating = True
            if item is not None:
                item.setText(new_name)
            self._populating = False
            self._log(t("Umbenannt: {old} -> {new}").format(old=old_name, new=new_name))
        elif status == "collision":
            # Kollision / Fehler -> alten Namen wiederherstellen.
            self._log(t("Datei existiert bereits: {name}").format(name=new_name))
            self._populating = True
            if item is not None:
                item.setText(old_name)
            self._populating = False
        else:
            self._log(t("Umbenennen fehlgeschlagen: {name} ({err})").format(name=old_name, err=error))
            self._populating = True
            if item is not None:
                item.setText(old_name)
            self._populating = False
        if from_artist_edit and status != "ok" and view_row >= 0:
            # Artist-Zelle auf den letzten bekannten Wert zurueck (Cache, kein
            # Disk-Read) — Datei heisst weiterhin wie vorher.
            artist_item = self._table.item(view_row, 1)
            if artist_item is not None:
                self._revert_cell_from_cache(artist_item)
        if status == "ok":
            # Dateiname = Wahrheit: Artist/Titel-Tags aus dem NEUEN Namen
            # nachziehen (off-thread, derselbe serialisierte Pool). Ohne das
            # hinge der Tag bis zum naechsten Genre-Scan hinterher und das
            # Export-Gate lehnte die Datei ab. Ein zurueckgestellter Artist-
            # Write ist damit abgedeckt (der Sync schreibt genau den Artist-
            # Teil des neuen Namens) — aber nur, wenn der neue Name dem
            # Schema folgt; sonst bleibt der Artist-Write der einzige Weg.
            new_artist, new_title = split_artist_title(self._file_paths[idx].stem)
            if new_artist and new_title:
                deferred = [(k, v) for k, v in deferred if k != "artist"]
                self._start_tag_write(idx, str(self._file_paths[idx]), "", "sync")
        # Waehrend des Renames zurueckgestellte Tag-Writes jetzt mit dem
        # AKTUELLEN Pfad dispatchen (ok -> neuer Pfad, sonst weiterhin der alte).
        for kind, value in deferred:
            self._start_tag_write(idx, str(self._file_paths[idx]), value, kind)

    def _save_genre(self, row: int, filepath: Path, genre: str):
        """Speichert den geaenderten Genre-Tag. Der ID3-Write (auf einem Cloud-Laufwerk, I/O)
        laeuft ASYNCHRON im QThreadPool — der GUI-Thread blockiert nicht.
        Capitalizen ist eine reine String-Op und bleibt synchron; das Ergebnis
        des Writes kommt per Signal in _on_tag_written zurueck."""
        genre_item = self._table.item(row, 2)
        if not genre:
            # Leer bestaetigt = Genre ENTFERNEN (ein leeres Feld heisst: das
            # Genre soll weg). Der Write loescht den Tag;
            # _on_tag_written zeigt danach den Platzhalter '?'. Bis dahin
            # bleibt die Zelle leer; ein Fehlschlag setzt sie zurueck.
            self._dispatch_tag_write(row, filepath, "", "genre")
            return
        if genre.casefold() in self._NO_GENRE_FOLDED:
            # '?' / Unknown / UNUSUAL / CONFLICT sind Platzhalter bzw. Marker
            # der Erkennung, nie Genres — als Tag geschrieben lehnte sie der
            # Export spaeter ohnehin ab (Review 23.10.2026).
            self._log(t("Kein gültiges Genre: {genre}").format(genre=genre))
            self._revert_cell_from_cache(genre_item)
            return

        # Genre capitalizen (keine kleinbuchstaben am Anfang) — reine String-Op.
        capitalized = GenreDetector._capitalize_genre(genre) or genre
        if capitalized != genre:
            self._populating = True
            genre_item.setText(capitalized)
            self._populating = False
            genre = capitalized

        self._dispatch_tag_write(row, filepath, genre, "genre")

    def _save_artist(self, row: int, filepath: Path, artist: str):
        """Speichert den geaenderten Artist — asynchron wie das Genre.
        Bewusst OHNE Auto-Capitalize: Artist-Namen wie 'deadmau5' bleiben
        exakt wie getippt.

        Der Dateiname 'Artists - Title (Mix)' ist die Wahrheit — der Genre-Scan
        schreibt Artist/Titel-Tags daraus (GenreDetector._sync_tags_from_filename).
        Ein reiner Tag-Edit wuerde beim naechsten Scan wieder ueberschrieben.
        Darum benennt der Edit die Datei mit um (Artist-Teil des Namens, Split am
        ERSTEN ' - '); der Tag-Write wird wie bei jedem Rename zurueckgestellt und
        nach Erfolg mit dem neuen Pfad dispatcht (_dispatch_tag_write/
        _on_file_renamed). Scheitert der Rename, verwirft _on_file_renamed den
        Artist-Write und setzt die Zelle zurueck. Ohne Schema im Dateinamen:
        nur Tag-Write wie bisher."""
        if not artist:
            item = self._table.item(row, 1)
            cached = (item.data(Qt.ItemDataRole.UserRole) or "?") if item is not None else "?"
            if cached != "?":
                # Nur melden, wenn wirklich ein Artist geloescht wuerde — ein
                # unveraendert bestaetigter '?'-Platzhalter (der Validator
                # streicht ihn aus dem Editor) ist kein Fehler (Audit 01.11.2026).
                self._log(t("Artist darf nicht leer sein."))
            self._revert_cell_from_cache(item)
            return
        old_artist, title_part = split_artist_title(filepath.stem)
        if old_artist and title_part and old_artist != artist:
            new_name = f"{artist} - {title_part}{filepath.suffix}"
            if any(c in '<>:"/\\|?*' for c in artist):
                self._log(t("Ungültiger Dateiname: {name}").format(name=new_name))
                self._revert_cell_from_cache(self._table.item(row, 1))
                return
            if split_artist_title(f"{artist} - {title_part}") != (artist, title_part):
                # Der Trenner ist im Schema reserviert: 'A - B - Title' laese
                # der naechste Scan als Artist 'A' + Titel 'B - Title' und
                # zerstoerte damit Artist- UND Titel-Tag. Round-Trip-Pruefung
                # statt Substring-Check — faengt auch 'A -' am Ende.
                self._log(t("Ungültiger Artist (enthält ' - '): {artist}").format(artist=artist))
                self._revert_cell_from_cache(self._table.item(row, 1))
                return
            if self._row_data_index(row) in self._renames_in_flight:
                # Rename dieser Zeile laeuft noch — ein zweiter mit veraltetem
                # Pfad schluege still fehl (siehe _rename_file).
                self._log(t("Umbenennung läuft noch — bitte kurz warten: {name}").format(name=filepath.name))
                self._revert_cell_from_cache(self._table.item(row, 1))
                return
            # Dateinamen-Zelle setzen (ohne cellChanged -> kein doppelter
            # Rename) und den normalen Rename-Pfad nutzen. Der Tag-Write unten
            # landet dadurch in _deferred_tag_writes, bis der Rename zurueck ist.
            self._populating = True
            self._table.item(row, 0).setText(new_name)
            self._populating = False
            self._rename_file(row, filepath)
            idx = self._row_data_index(row)
            if idx in self._renames_in_flight:
                self._artist_renames.add(idx)
        self._dispatch_tag_write(row, filepath, artist, "artist")

    def _revert_cell_from_cache(self, item):
        """Alten Wert aus dem UserRole-Cache wiederherstellen — KEIN Disk-Read
        auf dem GUI-Thread.

        Ist auf genau dieser Zelle ein Editor offen (Mehrfachbearbeitung:
        Writes laufen noch, der Nutzer tippt in derselben Zeile schon
        wieder, und ein Write schlaegt fehl), wird die Zelle STILL gesetzt:
        dataChanged -> setEditorData ersetzte sonst den getippten Text durch
        den alten Wert und setzte Startwert/Explizit-Flag zurueck — das
        naechste Enter kopierte den ALTEN Wert auf alle markierten Zeilen
        (Review 24.10.2026). Der Editor behaelt die Eingabe; sein Commit
        schreibt ohnehin neu. indexWidget() liefert den offenen Editor der
        Zelle (Qt: editorForIndex)."""
        value = item.data(Qt.ItemDataRole.UserRole) or "?"
        self._populating = True
        try:
            if self._table.indexWidget(self._table.indexFromItem(item)) is not None:
                model = self._table.model()
                blocked = model.blockSignals(True)
                try:
                    item.setText(value)
                finally:
                    model.blockSignals(blocked)
                self._table.viewport().update()
            else:
                item.setText(value)
        finally:
            self._populating = False

    def _set_roles_silently(self, item, values: dict) -> None:
        """Nicht gezeichnete Rollen (Vorschlaege, Tooltip) setzen OHNE
        dataChanged — aus demselben Grund wie _set_cache_silently: ein offener
        Editor der Zelle wuerde sonst per setEditorData zurueckgesetzt."""
        model = self._table.model()
        blocked = model.blockSignals(True)
        try:
            for role, value in values.items():
                item.setData(role, value)
        finally:
            model.blockSignals(blocked)

    def _set_cache_silently(self, item, value: str):
        """UserRole-Cache setzen OHNE dataChanged: QAbstractItemView spiegelt
        JEDE Datenaenderung der Zelle per setEditorData in einen offenen
        Editor derselben Zelle — nach der Mehrfachbearbeitung laufen die
        Writes noch (Cloud-Laufwerk), die Auswahl steht, und wer den Genre-Editor
        derselben Zeile schon wieder geoeffnet hat, verloere beim Rueckruf
        den getippten Text (Review 24.10.2026). UserRole wird nicht
        gezeichnet, ein Repaint ist nicht noetig."""
        model = self._table.model()
        blocked = model.blockSignals(True)
        try:
            item.setData(Qt.ItemDataRole.UserRole, value)
        finally:
            model.blockSignals(blocked)

    def _dispatch_tag_write(self, row: int, filepath: Path, value: str, kind: str):
        """Startet den asynchronen Tag-Write (kind = "genre" | "artist").

        I/O off-thread: der Write blockiert sonst den GUI-Thread auf einem Cloud-Laufwerk.
        Quelle wird erst nach erfolgreichem Genre-Write (_on_tag_written) auf
        "manual" gesetzt, damit ein Fehlschlag nicht faelschlich "manual"
        zeigt. Der Task traegt den DATENINDEX (Row-Key), nicht die
        Ansichts-Zeile — die kann sich bis zum Callback verschoben haben.
        Auch die Bestaetigung eines unveraenderten Genres (_confirm_unchanged)
        laeuft hier durch; jeder Genre-Write zaehlt in _genre_writes_pending."""
        idx = self._row_data_index(row)
        if idx < 0:
            return
        if kind == "genre" and (idx, kind) not in self._deferred_tag_writes:
            # Fuer diese Zeile ist ein Genre-Write unterwegs oder
            # zurueckgestellt — _on_tag_written zaehlt ab. Ersetzt der Write
            # nur einen schon zurueckgestellten (pro Spalte gewinnt der
            # letzte Wert), kommt dafuer kein eigener Rueckruf — nicht zaehlen.
            self._genre_writes_pending[idx] = self._genre_writes_pending.get(idx, 0) + 1
        if idx in self._renames_in_flight:
            # Die Zeile wird gerade umbenannt — der Write ginge mit dem alten
            # Pfad raus und schluege nach dem Rename fehl. Zurueckstellen;
            # _on_file_renamed dispatcht mit dem dann aktuellen Pfad (pro
            # Spalte gewinnt der zuletzt getippte Wert).
            self._deferred_tag_writes[(idx, kind)] = value
            return
        self._start_tag_write(idx, str(filepath), value, kind)

    def _start_tag_write(self, idx: int, filepath: str, value: str, kind: str):
        """Startet einen _TagWriteTask im Page-Pool und zaehlt ihn als
        'unterwegs' — _populate_from_payload parkt Rescans, solange Writes
        laufen; _on_tag_written zaehlt JEDEN Rueckruf wieder ab (auch
        veraltete), sonst bliebe die Sperre haengen."""
        self._tag_writes_in_flight += 1
        self._tag_write_gen += 1
        self._threadpool.start(
            _TagWriteTask(idx, filepath, value, kind, self._write_signals)
        )

    def _settle_parked_payload(self) -> None:
        """Nach dem letzten Tag-Write (und keinem laufenden Rename): den
        waehrenddessen geparkten Rescan erledigen. Er ist ein Schnappschuss
        von mitten aus der Write-Serie. Bildet er die Tabelle inzwischen
        exakt ab, ist er erledigt; sonst ist er veraltet (oder es kam
        wirklich etwas Neues) — verwerfen und ueber den Watcher-Pfad frisch
        einlesen lassen, statt alte Werte in die Zellen zu schreiben und die
        Auswahl zu verlieren (gleiches Muster wie nach dem letzten Rename)."""
        if (self._tag_writes_in_flight == 0 and not self._renames_in_flight
                and self._pending_payload is not _NO_PENDING):
            payload, self._pending_payload = self._pending_payload, _NO_PENDING
            self._pending_apply_timer.stop()
            if self._payload_matches_table(payload):
                self._finish_loading_status()
            else:
                self.mark_dirty()

    def _on_tag_written(self, idx: int, ok: bool, value: str, filepath: str, kind: str):
        """Ergebnis eines asynchronen Tag-Writes (Genre/Artist) — laeuft wieder
        auf dem GUI-Thread. idx ist der Datenindex (Row-Key); die Ansichts-Zeile
        wird erst hier aufgeloest. Validiert, dass die Zeile noch zur selben
        Datei gehoert (die Tabelle koennte zwischenzeitlich neu
        aufgebaut/umbenannt worden sein), bevor sie Zellen anfasst.

        Ein waehrend der Writes geparkter Rescan wird erst NACH allen
        Zellen-/Cache-/Quelle-Updates verglichen (_settle_parked_payload im
        finally, auf jedem Pfad): sonst passte der Endstand ('manual') nie zur
        Zeile, die beim Vergleich noch 'vorbelegt' zeigte, und jede
        Mehrfachbearbeitung loeste einen zweiten Cloud-Scan aus."""
        self._tag_writes_in_flight = max(0, self._tag_writes_in_flight - 1)
        self._tag_write_gen += 1
        try:
            confirming = False
            if kind == "genre":
                # Vor der Stale-Pruefung: auch ein veralteter Rueckruf
                # beendet den Write dieser Zeile. Fehlender Eintrag = Rueckruf
                # aus der Zeit vor einem Rebuild — ignorieren.
                pending = self._genre_writes_pending.get(idx, 0) - 1
                if pending > 0:
                    self._genre_writes_pending[idx] = pending
                else:
                    self._genre_writes_pending.pop(idx, None)
                # Bestaetigung ohne Aenderung (_confirm_unchanged) -> eigene
                # Logzeile. Nur Genre-Rueckrufe raeumen sie ab (ein Artist-
                # Write derselben Zeile darf das nicht).
                confirming = idx in self._confirms_in_flight
                self._confirms_in_flight.discard(idx)
            fname = Path(filepath).name
            stale = (
                not (0 <= idx < len(self._file_paths))
                or str(self._file_paths[idx]) != filepath
            )
            if kind == "sync":
                # Filename->Tag-Sync nach einem Rename: Artist-Spalte auf den
                # Artist-Teil des (neuen) Dateinamens setzen — das ist jetzt der
                # Tag-Inhalt. Fehlschlag immer loggen (auch stale).
                if not ok:
                    self._log(t("Tags aus Dateiname fehlgeschlagen: {name}").format(name=fname))
                    return
                if stale:
                    return
                self._log(t("Tags aus Dateiname aktualisiert: {name}").format(name=fname))
                new_artist, _new_title = split_artist_title(Path(filepath).stem)
                view_row = self._table.row_for_key(idx)
                item = self._table.item(view_row, 1) if view_row >= 0 else None
                if item is not None and new_artist:
                    self._populating = True
                    item.setText(new_artist)
                    item.setData(Qt.ItemDataRole.UserRole, new_artist)
                    self._populating = False
                return
            if stale:
                # Signal veraltet — Zeile zeigt inzwischen eine andere Datei.
                # Einen Fehlschlag trotzdem loggen, sonst verschwindet er spurlos.
                if not ok:
                    if kind == "artist":
                        self._log(t("Artist speichern fehlgeschlagen: {name}").format(name=fname))
                    else:
                        self._log(t("Genre speichern fehlgeschlagen: {name}").format(name=fname))
                return
            col = 1 if kind == "artist" else 2
            if ok:
                cleared = kind == "genre" and not value
                if kind == "artist":
                    self._log(t("Artist gespeichert: {name} -> {artist}").format(name=fname, artist=value))
                elif cleared:
                    self._log(t("Genre entfernt: {name}").format(name=fname))
                elif confirming:
                    self._log(t("Genre bestätigt: {name} -> {genre}").format(name=fname, genre=value))
                else:
                    self._log(t("Genre gespeichert: {name} -> {genre}").format(name=fname, genre=value))
                self._populating = True
                view_row = self._table.row_for_key(idx)
                item = self._table.item(view_row, col) if view_row >= 0 else None
                if item is not None:
                    if cleared and item.text().strip() not in ("", "?"):
                        # Zeile zeigt inzwischen ein NEUERES Genre (der Nutzer hat
                        # waehrend des Cloud-Clears schon wieder eins bestaetigt,
                        # dessen Write noch laeuft) — nicht mit '?' ueberschreiben
                        # (Audit 01.11.2026). Der Cache kennt aber den Datei-
                        # Stand ('?'): scheitert der neuere Write, revertiert die
                        # Zelle darauf, nicht auf das Genre VOR dem Clear.
                        self._set_cache_silently(item, "?")
                    elif cleared:
                        # Kein Genre mehr -> Platzhalter wie beim Einlesen. Ist auf
                        # der Zelle schon wieder ein Editor offen (Nutzer tippt das
                        # naechste Genre, waehrend der Cloud-Write laeuft), NICHT
                        # ueber dataChanged setzen — setEditorData ersetzte sonst
                        # den getippten Text durch '?' (gleicher Schutz wie in
                        # _revert_cell_from_cache, Review 01.11.2026).
                        self._set_cache_silently(item, "?")
                        if self._table.indexWidget(self._table.indexFromItem(item)) is None:
                            item.setText("?")
                        else:
                            model = self._table.model()
                            blocked = model.blockSignals(True)
                            try:
                                item.setText("?")
                            finally:
                                model.blockSignals(blocked)
                            self._table.viewport().update()
                    else:
                        self._set_cache_silently(item, value)
                if kind == "genre":
                    # Quelle beschreibt die GENRE-Quelle — nur der Genre-Write
                    # setzt sie auf "manual", der Artist-Write laesst sie stehen.
                    source_item = self._table.item(view_row, 3) if view_row >= 0 else None
                    if source_item is not None:
                        source_item.setText("—" if cleared else "manual")
                        source_item.setToolTip("")
                    # Jeder Genre-Write entfernt den Vorschlag aus der Datei
                    # (_write_genre_tag) — die Zeile ist keine Vorschlagszeile mehr.
                    if item is not None and item.data(SUGGEST_ROLE):
                        self._set_roles_silently(item, self._suggestion_roles(()))
                        self._table.viewport().update()  # Pill-Farbe
                    # Neues Genre -> in die Genre-Liste (Config "genres"), damit es
                    # kuenftig vorgeschlagen wird — ohne die Library je neu zu scannen.
                    if not cleared and add_genre(value):
                        self._genres.append(value)
                self._populating = False
                if kind == "genre":
                    self._refresh_count_status()
            else:
                if kind == "artist":
                    self._log(t("Artist speichern fehlgeschlagen: {name}").format(name=fname))
                else:
                    self._log(t("Genre speichern fehlgeschlagen: {name}").format(name=fname))
                # Der NICHT gespeicherte Wert darf nicht in der Zelle stehen
                # bleiben (der Nutzer hielte ihn fuer gespeichert; ein Rescan
                # heilt das nicht, weil die Datei unveraendert ist).
                view_row = self._table.row_for_key(idx)
                item = self._table.item(view_row, col) if view_row >= 0 else None
                if item is not None:
                    self._revert_cell_from_cache(item)
        finally:
            self._settle_parked_payload()
