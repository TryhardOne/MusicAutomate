"""
Hauptfenster mit Sidebar-Navigation und Log-Panel.
"""

import importlib
import os
import subprocess
import sys
import traceback

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QPushButton, QLabel, QStackedWidget, QSplitter, QButtonGroup,
    QApplication, QMessageBox, QComboBox,
)
from PySide6.QtCore import Qt, QTimer, QFileSystemWatcher, QSize
from PySide6.QtGui import QGuiApplication, QIcon, QKeyEvent

from musicautomate.gui.icons import get_icon, strip_label, PAGE_ICONS
from musicautomate.gui.styles import LAYOUT, PLAYER_BAR
from musicautomate.gui.widgets.beatport_widgets import PlayerBar
from musicautomate.gui.widgets.preview_player import (
    PreviewPlayer, set_active_player, set_run_guard,
)

from musicautomate.gui.widgets.log_panel import LogPanel
from musicautomate.gui.widgets.nav_drag import NavDrag
from musicautomate.gui.widgets.genre_sound_service import GenreSoundService
from musicautomate.gui.widgets.autocue_service import (
    AutoCueService, MODULE as AUTOCUE_MODULE, autocue_disabled_by_env,
)
from musicautomate.core.logger import AppLogger
from musicautomate.core.audio_formats import AUDIO_EXTENSIONS
from musicautomate.core.config import Config, APP_DATA_DIR
from musicautomate.core import i18n
from musicautomate.core.i18n import t
from musicautomate import __version__, single_instance
from musicautomate.core.module_order import (
    MODULE_KEYS, configured_module_order, normalize_module_order, save_module_order,
)


# Page-Spezifikationen: (Button-Text, Modul, Klassenname).
# Pages werden erst beim ersten Klick geladen — spart ~2 Sekunden beim Start,
# weil spotipy/rapidfuzz/mutagen/requests erst on-demand importiert werden.
# Die Position hier ist die IDENTITAET einer Seite (Index in _pages/_stack,
# PAGE_ICONS, Tests) — nicht die Anzeige-Reihenfolge. Die steht in der Config
# (module_order, siehe core/module_order.py) und wird direkt in der Navigation
# per Ziehen geaendert; neue Module deshalb vor den Einstellungen anfuegen und ihren Key
# in core/module_order.MODULE_KEYS ergaenzen (und, damit vorhandene Configs
# das Modul nicht ganz hinten zeigen, einen Anker in NEW_MODULE_ANCHORS).
_PAGE_SPECS = [
    ("\U0001f3f7  Genre",    "musicautomate.gui.pages.genre_page",    "GenrePage"),
    ("\U0001f3a8  Cover",    "musicautomate.gui.pages.cover_page",    "CoverPage"),
    ("\U0001f4e6  Export to Library", "musicautomate.gui.pages.export_page",   "ExportPage"),
    ("\U0001f50a  MP3Gain",  "musicautomate.gui.pages.mp3gain_page",  "MP3GainPage"),
    ("\u2b07  Downloader",   "musicautomate.gui.pages.download_page", "DownloadPage"),
    ("\U0001f50d  Extended Finder", "musicautomate.gui.pages.finder_page",   "FinderPage"),
    ("\U0001f441  Artist Watcher", "musicautomate.gui.pages.watcher_page",  "WatcherPage"),
    ("\U0001f3af  Auto-Cue", "musicautomate.gui.pages.autocue_page",  "AutoCuePage"),
    ("\u2699  Einstellungen", "musicautomate.gui.pages.settings_page", "SettingsPage"),
]

# Stabile Keys der Seiten, Index = Position in _PAGE_SPECS: zuerst die
# umsortierbaren Module, zuletzt die Einstellungen (Zahnrad, fester Platz).
_PAGE_KEYS: tuple[str, ...] = MODULE_KEYS + ("settings",)
_SETTINGS_INDEX = len(_PAGE_SPECS) - 1
assert len(_PAGE_KEYS) == len(_PAGE_SPECS), "MODULE_KEYS und _PAGE_SPECS laufen auseinander"

# Sidebar-Layout: Abschnitts-Ueberschrift je Modul. Aufeinanderfolgende Module
# desselben Abschnitts teilen sich eine Ueberschrift (sidebar_sections) — mit
# der Standard-Reihenfolge ergibt das SPOTIFY / VERARBEITUNG / EXPORT.
_MODULE_SECTION: dict[str, str] = {
    "genre": "VERARBEITUNG", "cover": "VERARBEITUNG", "mp3gain": "VERARBEITUNG",
    "export": "EXPORT", "autocue": "EXPORT",
    "download": "SPOTIFY", "finder": "SPOTIFY", "watcher": "SPOTIFY",
}


def version_text() -> str:
    """Versionszeile der Navigation — in beiden Sprachen gleich. Die Nummer
    fuehrt musicautomate/__init__.py (__version__), nur dort wird sie erhoeht."""
    return "Version " + __version__


def module_indices(order=None) -> list[int]:
    """_PAGE_SPECS-Indizes der Module in Anzeige-Reihenfolge. order=None liest
    die Config (module_order); eine uebergebene Liste von Keys wird wie die
    gespeicherte bereinigt (core/module_order)."""
    keys = configured_module_order() if order is None else normalize_module_order(order)
    return [_PAGE_KEYS.index(key) for key in keys]


def sidebar_sections(indices) -> list[tuple[str | None, list[int]]]:
    """Sidebar-Layout zur Modul-Reihenfolge: [(Header oder None, [Page-
    Indices])]. Reihenfolge bestimmt Render-Reihenfolge; Header=None -> kein
    Section-Header, nur Separator davor (die Einstellungen, immer zuletzt)."""
    sections: list[tuple[str | None, list[int]]] = []
    for idx in indices:
        header = _MODULE_SECTION[_PAGE_KEYS[idx]]
        if sections and sections[-1][0] == header:
            sections[-1][1].append(idx)
        else:
            sections.append((header, [idx]))
    sections.append((None, [_SETTINGS_INDEX]))
    return sections


def _share_export_history(_cancelled) -> dict:
    """Lade-Funktion des Start-Spiegelns (DiscoveryWorker, laeuft im Thread):
    die Exportliste dieses Rechners in die geteilte Ablage spiegeln
    (core/export_history.sync_shared — prueft music_dir/Cloud-Laufwerk, darum nie im
    GUI-Thread). Wirft nie; Fehler reisen im Ergebnis mit, geloggt wird im
    GUI-Thread. Modul-Funktion statt Methode: der Worker haelt das Fenster
    nicht am Leben."""
    errors: list[str] = []

    def on_error(exc) -> None:
        errors.append(str(exc) or type(exc).__name__)

    try:
        from musicautomate.core import export_history
        added = export_history.sync_shared(on_error=on_error)
    except Exception as exc:  # Import o.ae. — sync_shared selbst wirft nie
        added = 0
        on_error(exc)
    return {"added": added, "errors": errors}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MusicAutomate")
        self.setMinimumSize(1100, 750)
        self.resize(1300, 900)

        # Window-Icon zusätzlich zum App-Icon (aus start.pyw) setzen.
        # Redundant aber unschädlich -- stellt sicher, dass das Icon auch
        # gesetzt ist, falls MainWindow ohne start.pyw direkt verwendet wird.
        self._icon_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "resources", "app_icon.ico",
        )
        if os.path.isfile(self._icon_path):
            self.setWindowIcon(QIcon(self._icon_path))

        self._pages: dict[int, QWidget] = {}   # lazy-loaded pages by index
        # Player-Leiste: Page des zuletzt gemeldeten LAUFENDEN Moduls — nur deren
        # Stop-Button wird von der Leiste ausgeloest, und nur ihre done/stopped-
        # Meldung darf die Leiste zuruecksetzen (Laeufe koennen parallel laufen).
        self._running_page = None
        # Auto-Beenden (Kaestchen in Downloader/Finder): das Schliessen wartet,
        # bis Laeufe ANDERER Module fertig sind — closeEvent stoppt/terminiert
        # sonst alle Worker mitten im Schreiben (quit_when_runs_finished).
        self._quit_poll: QTimer | None = None
        self._quit_requester = None
        self._topbar = None
        self._topbar_compact = False          # nur Symbole (_fit_topbar)
        self._topbar_level = "full"           # "full" | "short" | "icons"
        self._tab_icon_px = self.TOPBAR_ICON_PX
        self._placeholders: dict[int, QWidget] = {}  # empty stack placeholders
        # Navigation: Anzeige-Reihenfolge der Module (Page-Indices, aus der
        # Config) und die Nav-Buttons je Page-Index. Das erste Modul ist die
        # Startseite. apply_module_order() sortiert live um.
        self._module_order: list[int] = module_indices()
        self._page_buttons: dict[int, QPushButton] = {}
        self._sidebar_nav: QVBoxLayout | None = None
        self._nav_drag: NavDrag | None = None

        # Persistierte Sprache aus Config laden, BEVOR irgendein Widget mit
        # t(...) gebaut wird — sonst rendert das erste UI in Deutsch und
        # waere erst nach dem ersten Sprachwechsel korrekt.
        i18n.set_language(Config().get("language", "de") or "de")
        i18n.signals.language_changed.connect(self._on_language_changed)

        self._logger = AppLogger()
        self._setup_ui()
        self._connect_logging()
        self._logger.log("App", t("MusicAutomate gestartet."))

        # Auto-Cue (autocue setzt Serato-Cues in exportierte Tracks): EIN Dienst
        # fuer die ganze Sitzung — ueberlebt Seiten-Neubau und Sprachwechsel.
        # Angezeigt und bedient im Modul Auto-Cue (gui/pages/autocue_page.py).
        # Hier arbeitslos; start() erst AUTOCUE_START_DELAY_MS nach dem ersten
        # Anzeigen (_on_first_show), stop() in closeEvent.
        self._autocue_service = AutoCueService(self)
        self._autocue_service.log.connect(self._on_autocue_log)
        self._autocue_service.set_export_busy_probe(self._export_page_busy)
        # Klang-Modell der Genre-Erkennung (15.12.2026): Stand des losgeloesten
        # Baus, Geraetepruefung, Sperren. Rechnet es (Bau, Geraet, Genre-Lauf),
        # lehnt die Installationssperre des Auto-Cue-Dienstes jede Installation
        # ab — beide Einrichtungsdialoge tauschen torch in derselben Umgebung.
        self._genre_sound_service = GenreSoundService(self, autocue=self._autocue_service)
        self._autocue_service.set_install_guard(self._genre_sound_service.install_guard)
        # "Modell verwenden" schaltet genre_sound_enabled ein: das Haekchen der
        # offenen Einstellungsseite nachziehen. Verzoegert, weil der Dialog den
        # Wert erst nach dem Signal speichert.
        self._genre_sound_service.changed.connect(self._reload_genre_sound_setting,
                                                  Qt.ConnectionType.QueuedConnection)

        # Verzeichniswächter: überwacht das Tracks-Verzeichnis im Hintergrund und
        # markiert die Discovery-Pages als veraltet, statt bei jedem Öffnen neu
        # zu scannen. Debounce, damit ein Batch-Kopieren nicht N Reloads auslöst.
        # Das Aufloesen der Watch-Pfade (os.walk über music_dir) läuft in einem
        # Hintergrund-Thread — music_dir kann auf einem Cloud-Laufwerk
        # liegen, das nach dem Boot sekundenlang blockieren kann; das darf
        # weder den Start noch die GUI einfrieren.
        self._watched_music_dir = None
        self._watch_worker = None
        self._watch_resolve_pending = False
        # Verlauf: einmal je Programmstart in die geteilte Ablage spiegeln
        # (_start_history_sync, nach dem ersten Anzeigen).
        self._history_sync_worker = None
        self._history_sync_started = False
        # closeEvent hat begonnen (das Fenster schliesst sicher): ein noch
        # ausstehender Start-Timer (Tool-Bootstrap, Verlauf spiegeln) startet
        # keinen Worker mehr — closeEvent hat dessen Warten/Abbrechen schon
        # hinter sich, nichts haelt den Thread beim Beenden auf.
        self._closing = False
        self._fs_watcher = QFileSystemWatcher(self)
        self._fs_watcher.directoryChanged.connect(self._on_watched_path_changed)
        # Auch die Audio-DATEIEN beobachten: Qt meldet fuer einen Ordner auf
        # Windows nur Hinzufuegen/Entfernen/Umbenennen — ein In-place-Tag-Write
        # (mutagen, Serato, Mp3tag, Cloud-Sync) aendert den Ordner nicht und
        # kam bis 08.11.2026 nie an; die Tabelle zeigte dann alte Genres.
        self._fs_watcher.fileChanged.connect(self._on_watched_path_changed)
        self._watch_debounce = QTimer(self)
        self._watch_debounce.setSingleShot(True)
        self._watch_debounce.setInterval(400)
        self._watch_debounce.timeout.connect(self._apply_watch_change)

        # Die Startseite (das erste Modul der Reihenfolge) kommt NICHT hier,
        # sondern synchron in
        # prepare_for_show() (run_app ruft es vor showMaximized) bzw. im
        # showEvent als Absicherung. Bis 18.10.2026 lud ein
        # QTimer.singleShot(50) sie NACH dem ersten Paint: Topbar, Log und
        # Player-Leiste standen, der Inhaltsbereich blieb ~0,4 s (Kaltstart:
        # Sekunden) ein leerer Platzhalter, dann sprang der Hero-Header hinein
        # ("Modul-Header laden halb"). Das Fenster soll erst erscheinen, wenn
        # es fertig ist. Der Konstruktor bleibt dadurch billig (Tests bauen das
        # Fenster oft). Verzeichnis-I/O (music_dir auf einem Cloud-Laufwerk) bleibt weiter in
        # den Worker-Threads — gewartet wird auf den Aufbau, nie auf den Scan.
        #
        # Taskleisten-Icon-Reapply und Tool-Bootstrap starten in _on_first_show:
        # ihre Fristen zaehlen ab dem ersten Anzeigen, nicht ab der Konstruktion
        # (sonst feuerte der Bootstrap-Timer bei langem Vorlauf schon im ersten
        # Event-Loop-Tick nach dem Anzeigen).
        self._taskbar_icon_reapplied = False
        self._first_show_done = False

    # ------------------------------------------------------------------
    # Startbereitschaft: erst anzeigen, wenn alles steht
    # ------------------------------------------------------------------

    # Fristen ab dem ERSTEN Anzeigen (Instanz-Override in Tests).
    BOOTSTRAP_DELAY_MS = 1500      # Tool-Bootstrap: Fenster steht sicher, bevor Logs fliessen
    TASKBAR_ICON_RETRY_MS = 500    # zweiter Icon-Reapply (Shell-Race nach Prozessstart)
    SHELL_ICON_REFRESH_MS = 1000   # Icon-Cache der Shell nach einem neuen Logo (nach dem Reapply)
    AUTOCUE_START_DELAY_MS = AutoCueService.START_DELAY_MS  # erster Auto-Cue-Status
    GENRE_SOUND_START_DELAY_MS = 2000   # erster Blick auf den Bau des Klang-Modells
    HISTORY_SYNC_DELAY_MS = 6000   # Verlauf spiegeln: nach Startseiten-Scan und Auto-Cue

    def prepare_for_show(self) -> None:
        """Alles synchron bauen, was im ERSTEN Frame sichtbar sein muss: die
        Startseite (das erste Modul der Reihenfolge, Standard: Extended
        Finder) samt Hero-Header anstelle des leeren Platzhalters
        im Stack. run_app ruft das vor showMaximized(); showEvent ruft es zur
        Sicherheit ebenfalls, damit auch ein show() ohne Vorbereitung (Tests,
        Skripte) nie einen leeren Inhaltsbereich malt. Idempotent.

        Manche Page-Module ziehen schwere Pakete nach (Genre: mutagen,
        Cover/Export: spotipy) — warm bis ~0,4 s, kalt (Cloud-Sync/Defender)
        mehrere Sekunden; die vergehen VOR dem Fenster statt mit leerem
        Fenster, und gui/startup.py laedt sie waehrenddessen im Thread vor
        (PAGE_PRELOAD). Der Extended Finder (Standard-Startseite) braucht
        beim Import nichts Schweres. music_dir wird dabei nicht angefasst
        (Scan + Watch-Aufloesung laufen in Worker-Threads)."""
        self._ensure_initial_page()

    def start_page_index(self) -> int:
        """Page-Index der Startseite: das erste Modul der Reihenfolge."""
        return self._module_order[0]

    def _ensure_initial_page(self) -> None:
        current = self._stack.currentWidget()
        if current is None or any(current is ph for ph in self._placeholders.values()):
            self._switch_page(self.start_page_index())

    def _on_first_show(self) -> None:
        """Einmalig nach dem ersten Anzeigen: Nacharbeiten, die das sichtbare
        Fenster brauchen, aber nicht in den ersten Frame gehoeren. Timer mit
        Kontext self — sterben mit dem Fenster (Tests)."""
        # Taskbar-Icon-Resilienz: Manche Faelle (Cloud-Sync-Lag der ICO-
        # Datei, Race mit der Windows Shell direkt nach Prozessstart) lassen
        # das Taskleisten-Icon weg, obwohl QApplication.setWindowIcon korrekt
        # gesetzt war. Wir re-apply'en das Icon nach dem ersten Event-Loop-
        # Tick und nochmal nach 500ms, und schicken zusaetzlich WM_SETICON
        # direkt ans Window-Handle — das bypasst Qt-interne Caches und
        # erzwingt das Update bei der Shell.
        QTimer.singleShot(0, self, self._reapply_taskbar_icon)
        QTimer.singleShot(self.TASKBAR_ICON_RETRY_MS, self, self._reapply_taskbar_icon)
        # Neues Logo unter demselben Dateinamen: die Shell merkt sich Icons je
        # Pfad und zeigte in der Taskleiste weiter das alte (06.12.2026).
        QTimer.singleShot(self.SHELL_ICON_REFRESH_MS, self, self._refresh_shell_icon)

        # Tool-Bootstrap: ffmpeg/mp3gain/zotify/geckodriver pruefen und ggf.
        # nachinstallieren. Laeuft im QThread — blockiert die GUI nicht.
        # Verzoegerter Start, damit das Fenster sicher gerendert ist, bevor
        # pip/Download-Logs ins Panel fliessen.
        QTimer.singleShot(self.BOOTSTRAP_DELAY_MS, self, self._start_tool_bootstrap)

        # Auto-Cue: erster Status (und Serato-Waechter) erst, wenn das Fenster
        # steht — autocue laeuft als Kindprozess im Worker-Thread.
        QTimer.singleShot(self.AUTOCUE_START_DELAY_MS, self, self._start_autocue)

        # Klang-Modell: einmal den Stand lesen (im Pool) — ein Bau, der beim
        # letzten Beenden lief, erscheint so wieder in Dialog und Genre-Seite.
        QTimer.singleShot(self.GENRE_SOUND_START_DELAY_MS, self, self._start_genre_sound)

        # Verlauf (Export-Seite): ohne das spiegelte ein Rechner seine
        # Exportliste erst beim naechsten Export oder beim Oeffnen seines
        # Verlaufs in die geteilte Ablage — ein Rechner, der seit einem Update
        # nichts exportiert hatte, blieb fuer die anderen unsichtbar
        # (Mehr-Rechner-Pruefung 28.11.2026).
        QTimer.singleShot(self.HISTORY_SYNC_DELAY_MS, self, self._start_history_sync)

    # ------------------------------------------------------------------
    # Verlauf: einmal je Start in die geteilte Ablage spiegeln
    # ------------------------------------------------------------------

    def _start_history_sync(self) -> None:
        """Einmal je Programmstart die Exportliste dieses Rechners in die
        geteilte Ablage spiegeln (core/export_history.sync_shared) — im
        Worker-Thread: die Ablage liegt ggf. auf einem Cloud-Laufwerk und kann Sekunden haengen.
        Ein Fehler wird nur geloggt (Modul Export). Ist die geteilte Ablage
        per MUSICAUTOMATE_HISTORY_DIR abgeschaltet (Test-Suite:
        tests/conftest.py), startet gar kein Worker — ebenso, wenn das
        Fenster schon schliesst (der 6-s-Timer kann NACH einem langen
        closeEvent noch feuern; Review 29.11.2026)."""
        if self._history_sync_started or getattr(self, "_closing", False):
            return
        self._history_sync_started = True
        from musicautomate.core import export_history
        override = os.environ.get(export_history.HISTORY_DIR_ENV)
        # Dieselben Aus-Werte wie export_history.resolve_shared_dir.
        if override is not None and override.strip().lower() in ("", "off", "0", "none"):
            return
        from musicautomate.gui.widgets.workers import DiscoveryWorker
        worker = DiscoveryWorker(_share_export_history)
        worker.finished_result.connect(self._on_history_synced)
        worker.error.connect(self._on_history_sync_failed)
        self._history_sync_worker = worker
        worker.start()

    def _on_history_synced(self, result: dict) -> None:
        payload = result.get("payload") if isinstance(result, dict) else None
        errors = payload.get("errors") if isinstance(payload, dict) else None
        if errors:
            self._on_history_sync_failed(errors[0])

    def _on_history_sync_failed(self, err: str) -> None:
        self._logger.log("Export", t("Verlauf nicht mit den anderen Rechnern geteilt: {err}").format(err=err))

    # ------------------------------------------------------------------
    # Auto-Cue
    # ------------------------------------------------------------------

    def autocue_service(self) -> AutoCueService:
        return self._autocue_service

    def _start_autocue(self) -> None:
        """Startet den Auto-Cue-Dienst. Test-/Skript-Naht wie beim Tool-
        Bootstrap: tests/conftest.py setzt MUSICAUTOMATE_NO_AUTOCUE, kein
        MainWindow der Suite startet je autocue."""
        if autocue_disabled_by_env():
            return
        self._autocue_service.start()

    def _on_autocue_log(self, message: str, level: str) -> None:
        self._logger.log(AUTOCUE_MODULE, message, level)

    # Einrichtungs-Dialog: Modul mit open_setup_dialog(parent,
    # service, step). Fehlt das Modul, sagt eine Logzeile das.
    AUTOCUE_SETUP_DIALOG = "musicautomate.gui.widgets.autocue_setup_dialog"

    def open_autocue_setup(self, step: str = "") -> None:
        """Einstieg in die Einrichtung von Auto-Cue (Modul Auto-Cue und
        Einstellungen, Signal autocue_setup_requested). step: "" = Anfang,
        sonst autocue_view.SETUP_STEP_* (library, build, result). Der Dialog
        arbeitet ueber den sitzungsweiten AutoCueService (ein Auftrag zur Zeit)."""
        try:
            module = importlib.import_module(self.AUTOCUE_SETUP_DIALOG)
        except ModuleNotFoundError as exc:
            if exc.name != self.AUTOCUE_SETUP_DIALOG:
                raise
            self._logger.log(AUTOCUE_MODULE,
                             t("Der Einrichtungs-Dialog für Auto-Cue ist in dieser Version noch nicht enthalten."))
            return
        module.open_setup_dialog(self, self._autocue_service, step or "")

    # ------------------------------------------------------------------
    # Klang-Modell der Genre-Erkennung
    # ------------------------------------------------------------------

    def genre_sound_service(self) -> GenreSoundService:
        return self._genre_sound_service

    def _reload_genre_sound_setting(self) -> None:
        page = self._loaded_settings_page()
        if page is not None and hasattr(page, "reload_field"):
            page.reload_field("genre_sound_enabled")

    def _start_genre_sound(self) -> None:
        if not getattr(self, "_closing", False):
            self._genre_sound_service.start()

    GENRE_SETUP_DIALOG = "musicautomate.gui.widgets.genre_setup_dialog"

    def open_genre_setup(self, step: str = "") -> None:
        """Einstieg in "Klang-Modell einrichten" (Einstellungen, Genre-Seite;
        Signal genre_setup_requested). step: "" = Anfang, sonst
        genre_setup.STEP_* (library, build, result)."""
        module = importlib.import_module(self.GENRE_SETUP_DIALOG)
        module.open_setup_dialog(self, self._genre_sound_service, self._autocue_service, step or "")

    def _export_page_busy(self) -> bool:
        """Laeuft auf der Export-Seite gerade ein Export (inkl. Kriterien-
        Pruefung)? Dann schreibt Auto-Cue nicht in die Library."""
        for idx, page in list(self._pages.items()):
            if _PAGE_SPECS[idx][2] != "ExportPage":
                continue
            busy = getattr(page, "_is_busy", None)
            try:
                return bool(busy()) if callable(busy) else False
            except RuntimeError:  # Seite gerade abgebaut
                return False
        return False

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        if LAYOUT == "topbar":
            # Beatport-Layout: Module als Tabs oben (_build_topbar); Sidebar und
            # Toolbar entstehen dann gar nicht. LAYOUT steht in gui/styles.py.
            right_side = QVBoxLayout()
            right_side.setContentsMargins(0, 0, 0, 0)
            right_side.setSpacing(0)
            right_side.addWidget(self._build_topbar())
            self._install_nav_drag()
        else:
            # ---- Sidebar ----
            sidebar = QWidget()
            sidebar.setObjectName("sidebar")
            sidebar_layout = QVBoxLayout(sidebar)
            sidebar_layout.setContentsMargins(8, 16, 8, 16)
            sidebar_layout.setSpacing(2)

            # App title — "MusicAutomate" ist ein Markenname, in beiden Sprachen identisch.
            app_title = QLabel("MusicAutomate")
            app_title.setStyleSheet("color: #ffffff; font-size: 20px; font-weight: 800; letter-spacing: -1px; padding: 6px 10px 18px 10px; background: transparent;")
            sidebar_layout.addWidget(app_title)

            # Section-Header pro Sidebar-Section in Liste merken, damit
            # _retranslate_chrome() sie nach einem Sprachwechsel aktualisieren kann
            # ohne die ganze Sidebar neu zu bauen.
            self._section_headers: list[tuple[QLabel, str]] = []

            # Sidebar-Sections aus der Modul-Reihenfolge aufbauen
            # (sidebar_sections) — in einem eigenen Layout, damit
            # apply_module_order() Abschnitte und Trenner neu setzen kann,
            # ohne den Rest der Sidebar anzufassen.
            self._button_group = QButtonGroup(self)
            self._button_group.setExclusive(True)

            self._nav_buttons: list[QPushButton] = []
            for idx in range(len(_PAGE_SPECS)):
                self._make_nav_button(_PAGE_SPECS[idx][0], idx)
            self._sidebar_nav = QVBoxLayout()
            self._sidebar_nav.setContentsMargins(0, 0, 0, 0)
            self._sidebar_nav.setSpacing(sidebar_layout.spacing())
            sidebar_layout.addLayout(self._sidebar_nav)
            self._populate_sidebar_nav()
            self._install_nav_drag()

            sidebar_layout.addStretch()

            # Language Selector — unmittelbar ueber dem Version-Label. Combobox
            # weil sich der Punkt damit visuell aus den Nav-Buttons abhebt und
            # spaeter mit zusaetzlichen Sprachen erweiterbar bleibt.
            lang_row = QHBoxLayout()
            lang_row.setContentsMargins(6, 4, 6, 4)
            lang_row.setSpacing(6)
            self._lang_label = QLabel(t("Sprache"))
            # background: transparent — sonst erbt das QLabel die globale
            # QWidget-Hintergrundfarbe (#1a1a2e) und malt eine dunkle, exakt
            # textgrosse Box auf den helleren Sidebar-Grund (#16213e); die sieht
            # aus wie ein zu kleiner/abgeschnittener Text-Hintergrund. padding gibt
            # zusaetzlich etwas Luft.
            self._lang_label.setStyleSheet(
                "color: #8c8c8c; font-size: 11px; font-weight: 700; letter-spacing: 2px; "
                "background: transparent; padding: 2px 0;"
            )
            lang_row.addWidget(self._lang_label)
            self._lang_combo = QComboBox()
            self._lang_combo.addItem("Deutsch", "de")
            self._lang_combo.addItem("English", "en")
            self._lang_combo.setCurrentIndex(0 if i18n.get_language() == "de" else 1)
            self._lang_combo.currentIndexChanged.connect(self._on_lang_selected)
            lang_row.addWidget(self._lang_combo, 1)
            sidebar_layout.addLayout(lang_row)

            # Version — in beiden Sprachen identisch, Nummer aus dem Paket.
            self._version_label = QLabel(version_text())
            self._version_label.setStyleSheet("color: #5e5e5e; font-size: 11px; font-weight: 600; padding: 6px 6px 8px 6px; background: transparent;")
            sidebar_layout.addWidget(self._version_label)

            main_layout.addWidget(sidebar)

            # ---- Right side: toolbar + content + log ----
            right_side = QVBoxLayout()
            right_side.setContentsMargins(0, 0, 0, 0)
            right_side.setSpacing(0)

            # Global toolbar
            toolbar = QHBoxLayout()
            toolbar.setContentsMargins(12, 8, 12, 8)
            toolbar.setSpacing(8)
            toolbar.addStretch()

            # Toolbar-Buttons in Liste merken (Widget, Text-Key, Tooltip-Key) damit
            # _retranslate_chrome() die Beschriftungen + Tooltips live updaten kann.
            self._toolbar_buttons: list[tuple[QPushButton, str, str]] = []

            btn_tracks = QPushButton(strip_label(t("\U0001f4c2  Tracks")))
            btn_tracks.setIcon(get_icon("folder", "#b3b3b3", 16))
            btn_tracks.setIconSize(QSize(16, 16))
            btn_tracks.setToolTip(t("Track-Verzeichnis im Explorer öffnen"))
            btn_tracks.clicked.connect(self._open_tracks_dir)
            toolbar.addWidget(btn_tracks)
            self._toolbar_buttons.append(
                (btn_tracks, "\U0001f4c2  Tracks", "Track-Verzeichnis im Explorer öffnen")
            )

            btn_library = QPushButton(strip_label(t("\U0001f4da  Library")))
            btn_library.setIcon(get_icon("library", "#b3b3b3", 16))
            btn_library.setIconSize(QSize(16, 16))
            btn_library.setToolTip(t("Library-Verzeichnis im Explorer öffnen"))
            btn_library.clicked.connect(self._open_library_dir)
            toolbar.addWidget(btn_library)
            self._toolbar_buttons.append(
                (btn_library, "\U0001f4da  Library", "Library-Verzeichnis im Explorer öffnen")
            )

            btn_config = QPushButton(strip_label(t("\u2699  Config-Ordner")))
            btn_config.setIcon(get_icon("settings-2", "#b3b3b3", 16))
            btn_config.setIconSize(QSize(16, 16))
            btn_config.setToolTip(t("Config-Ordner in Roaming öffnen"))
            btn_config.clicked.connect(self._open_config_dir)
            toolbar.addWidget(btn_config)
            self._toolbar_buttons.append(
                (btn_config, "⚙  Config-Ordner", "Config-Ordner in Roaming öffnen")
            )

            toolbar_widget = QWidget()
            toolbar_widget.setLayout(toolbar)
            toolbar_widget.setStyleSheet("background-color: #0e0e10; border-bottom: 1px solid #1a1a1a;")
            right_side.addWidget(toolbar_widget)

        # ---- Content + Log splitter ----
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setObjectName("contentArea")
        # Kein vollstaendiges Kollabieren: ohne diese Einstellung springt der
        # Splitter beim Ziehen zwischen "Log komplett weg" und "Log fuellt
        # alles" — weil weder Content noch Log eine sinnvolle minimumSizeHint
        # liefern. Mit Collapsible=False respektiert er stattdessen die unten
        # gesetzten setMinimumHeight()-Werte als harte Untergrenze.
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(6)  # Default = 4px ist auf High-DPI zu schmal zum Greifen

        # Stacked pages — leere Placeholder fuer jede Page-Position
        self._stack = QStackedWidget()
        self._stack.setMinimumHeight(200)
        for idx in range(len(_PAGE_SPECS)):
            placeholder = QWidget()
            self._placeholders[idx] = placeholder
            self._stack.addWidget(placeholder)

        splitter.addWidget(self._stack)

        # Log panel
        self._log_panel = LogPanel()
        self._log_panel.setMinimumHeight(120)
        splitter.addWidget(self._log_panel)

        # Splitter proportions: Content ~80%, Log ~20%. Vorher 3:1 — auf
        # kleinen Laptop-Fenstern (effektive Hoehe < 800px) hat das Log-Panel
        # zu viel Platz beansprucht, sodass die Page (z.B. Finder-Playlist)
        # nach unten gequetscht wurde.
        splitter.setSizes([720, 180])
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)

        right_side.addWidget(splitter, 1)

        # Vorhoer-Player (integriert statt Standard-App): Leiste ueber der
        # Lauf-Leiste, erscheint beim ersten Abspielen. Pages erreichen ihn
        # ueber die Modul-API von preview_player (set_active_player).
        self._preview_player = PreviewPlayer()
        self._preview_player.error.connect(lambda msg: self._logger.log("App", msg))
        set_active_player(self._preview_player)
        # "Laeuft auf IRGENDEINER Page ein dateiveraendernder Lauf (Export,
        # Genre-Scan, MP3Gain, Cover)?" — damit erklaert BasePage._open_file
        # eine gesperrte Datei, egal von welcher Page aus geklickt wird.
        # Gesperrt wird seit 21.11.2026 nicht mehr pauschal, sondern
        # dateigenau (preview_player.claim_files).
        set_run_guard(self._file_changing_run_active)
        right_side.addWidget(self._preview_player)

        # Beatport: Player-artige Leiste unter dem Log (Lauf, Fortschritt, Stop).
        self._player_bar = None
        if PLAYER_BAR:
            self._player_bar = PlayerBar()
            self._player_bar.stop_requested.connect(self._stop_running_page)
            right_side.addWidget(self._player_bar)
            # Kein Lauf aktiv: der Vorhoer-Player nimmt den Platz der
            # Lauf-Leiste mit (20.12.2026).
            self._player_bar.running_changed.connect(self._sync_bottom_bars)
            self._preview_player.shown_changed.connect(self._sync_bottom_bars)

        right_widget = QWidget()
        right_widget.setLayout(right_side)
        main_layout.addWidget(right_widget, 1)

        # Nav-Button der Startseite als aktiv markieren — die Page selbst baut
        # prepare_for_show() bzw. showEvent (_ensure_initial_page).
        self._page_buttons[self.start_page_index()].setChecked(True)

    def _sync_bottom_bars(self, *_args) -> None:
        """Platz unten verteilen: Ist der Vorhoer-Player offen und laeuft
        kein Lauf, verschwindet die Lauf-Leiste ("Kein Lauf aktiv") und der
        Player nimmt ihren Platz mit (grosse Ansicht). Sobald ein Lauf
        laeuft, steht die Lauf-Leiste wieder unter dem Player in seiner
        gewohnten Groesse. Ohne Player bleibt die Lauf-Leiste wie bisher.
        Die Hoehe des Bereichs unten ist in beiden Faellen dieselbe — die
        Seite darueber springt nicht."""
        bar = self._player_bar
        player = getattr(self, "_preview_player", None)
        if bar is None or player is None:
            return
        take = (not player.isHidden()) and not bar.is_running()
        if take == player.is_expanded() and bar.isHidden() == take:
            return
        self.setUpdatesEnabled(False)
        try:
            if take:
                bar.hide()
                player.set_expanded(True)
            else:
                player.set_expanded(False)
                bar.show()
        finally:
            self.setUpdatesEnabled(True)

    def _on_page_run(self, page, module: str, status: str, current: int, total: int, state: str):
        """BasePage.run_changed einer Page -> Player-Leiste. Die Leiste zeigt das
        zuletzt LAUFENDE Modul; eine done/stopped-Meldung einer anderen Page
        (Laeufe koennen parallel laufen) darf den laufenden Zustand nicht
        ueberschreiben. stoppable = die Page hat einen Stop-Button (Export nicht)."""
        bar = self._player_bar
        if bar is None:
            return
        if state == "running":
            self._running_page = page
        elif self._running_page is not None and page is not self._running_page:
            # Fremde Page ist fertig, waehrend eine andere noch laeuft: ignorieren.
            other_state = getattr(self._running_page, "_run_state", "idle")
            if other_state == "running":
                return
        if state in ("done", "stopped", "idle") and page is self._running_page:
            self._running_page = None
            # Das angezeigte Modul ist fertig — laeuft noch ein anderes, gehoert
            # die Leiste wieder ihm. Sonst stand dort "Fertig" (Stop aus), bis
            # das andere Modul von selbst den naechsten Tick meldete; im Finder
            # kann das Minuten dauern. _set_run_state("running") meldet dessen
            # aktuellen Stand erneut (run_changed -> hier, state "running").
            other = next(
                (p for p in self._pages.values()
                 if p is not page and getattr(p, "_run_state", "idle") == "running"),
                None,
            )
            if other is not None:
                self._running_page = other
                other._set_run_state("running")
                return
        stoppable = getattr(page, "_btn_stopBtn", None) is not None
        bar.on_run(module, status, current, total, state, stoppable=stoppable)

    def _file_changing_run_active(self) -> bool:
        """True, wenn eine Page laeuft, die Dateien anfasst (BasePage.
        PREVIEW_DURING_RUN False). Sperrt das Vorhoeren nicht mehr pauschal
        (seit 21.11.2026 dateigenau, preview_player.claim_files); die Pages
        erklaeren damit eine gesperrte Datei, und der Export-Dialog bestaetigt
        solange keine Genres."""
        for page in self._pages.values():
            if (getattr(page, "_run_state", "idle") == "running"
                    and not getattr(page, "PREVIEW_DURING_RUN", True)):
                return True
        return False

    def pending_file_ops(self) -> bool:
        """True, solange irgendeine Page noch einzelne Datei-Schreibvorgaenge
        unterwegs hat, die KEIN Lauf sind (Genre-Modul: Tag-Writes,
        Umbenennungen). Der Export-Dialog bestaetigt solange keine Genres —
        zwei Read-Modify-Writes desselben Tags verloeren einen der beiden."""
        for page in self._pages.values():
            probe = getattr(page, "has_pending_file_ops", None)
            try:
                if callable(probe) and probe():
                    return True
            except Exception:
                pass
        return False

    def _release_preview_before_stopping_runs(self) -> None:
        """Vor dem Abbrechen laufender Worker (Sprachwechsel): den
        Vorhoer-Player freigeben, wenn ein dateiveraendernder Lauf aktiv ist.
        stop_workers wartet seitenweise im GUI-Thread — in dieser Zeit kann
        kein Worker mehr eine Freigabe bekommen (preview_player.claim_files
        gibt nach Abbruch/Frist auf), seine Datei-Operation liefe gegen die
        noch geladene Datei. Ohne solchen Lauf bleibt die Wiedergabe."""
        preview = getattr(self, "_preview_player", None)
        if preview is not None and self._file_changing_run_active():
            preview.release()

    def _stop_running_page(self):
        """Player-Leiste: Stop an GENAU die Page weiterreichen, deren Lauf die
        Leiste gerade zeigt — nicht an die erste Page mit aktivem Stop-Button
        (der Downloader aktiviert seinen auch fuer den Zotify-Erstlogin)."""
        page = self._running_page
        btn = getattr(page, "_btn_stopBtn", None) if page is not None else None
        if btn is not None and btn.isEnabled():
            btn.click()

    # ------------------------------------------------------------------
    # Auto-Beenden nach dem Lauf (SpotifyPlaylistPage._auto_quit)
    # ------------------------------------------------------------------

    def quit_when_runs_finished(self, page=None):
        """Eine Seite (Downloader/Finder mit gesetztem Kaestchen) hat ihren
        Lauf regulaer beendet und moechte das Programm schliessen. Laeuft in
        KEINEM Modul mehr ein Haupt-Worker, sofort schliessen (closeEvent
        beendet die App). Sonst alle 2 s nachsehen und erst dann schliessen —
        closeEvent wuerde einen parallel laufenden Genre-/Export-/MP3Gain-
        Lauf abbrechen bzw. terminieren. Wird das Kaestchen inzwischen
        abgewaehlt, ist das Beenden abgesagt."""
        self._quit_requester = page
        if self._quit_poll is None:
            self._quit_poll = QTimer(self)
            self._quit_poll.setInterval(2000)
            self._quit_poll.timeout.connect(self._try_pending_quit)
        if self._any_run_active():
            if not self._quit_poll.isActive():
                self._logger.log("App", t("Auto-Beenden wartet, bis die anderen Läufe fertig sind."))
                self._quit_poll.start()
            return
        self._quit_poll.stop()
        self.close()

    def _any_run_active(self) -> bool:
        """True, solange irgendeine geladene Page einen Haupt-Worker laufen hat
        — oder Auto-Cue gerade Cues setzt/entfernt (Library-Dateien)."""
        for other in self._pages.values():
            busy = getattr(other, "_is_busy", None)
            if callable(busy) and busy():
                return True
        service = getattr(self, "_autocue_service", None)
        if service is not None and service.is_busy():
            return True
        return False

    def _try_pending_quit(self):
        page = self._quit_requester
        if page is None:
            # Kein offener Wunsch (abgesagt) — ein verirrter Tick darf nicht schliessen.
            self._quit_poll.stop()
            return
        check = getattr(page, "_auto_quit_check", None)
        if check is not None and not check.isChecked():
            self._quit_poll.stop()
            self._quit_requester = None
            self._logger.log("App", t("Auto-Beenden abgebrochen — Kästchen wurde abgewählt."))
            return
        if self._any_run_active():
            return
        self._quit_poll.stop()
        self.close()

    def _ensure_page(self, index: int) -> QWidget:
        """Lädt eine Page on-demand und ersetzt den Placeholder im Stack.

        Schlägt das Importieren oder Konstruieren fehl, wird der Placeholder
        durch ein Error-Widget ersetzt und der volle Traceback ins Log-Panel
        geschrieben — sonst würde der Page-Switch lautlos scheitern und der
        Klick wirkte ignoriert.
        """
        if index in self._pages:
            return self._pages[index]

        label, module_name, class_name = _PAGE_SPECS[index]
        try:
            module = importlib.import_module(module_name)
            page_cls = getattr(module, class_name)
            page = page_cls()
            page.log_signal.connect(self._logger.log)
            # Auto-Cue: den sitzungsweiten Dienst anhaengen (auch nach jedem
            # Neubau der Seite, z.B. Sprachwechsel). Die Export-Seite braucht
            # ihn fuer die Schreibsperre und note_export, das Modul Auto-Cue
            # zeigt damit alles an und loest die Aktionen aus.
            attach = getattr(page, "attach_autocue", None)
            service = getattr(self, "_autocue_service", None)
            if callable(attach) and service is not None:
                attach(service)
            # Einstieg in die Einrichtung (Modul Auto-Cue, Einstellungen).
            setup_requested = getattr(page, "autocue_setup_requested", None)
            if setup_requested is not None:
                setup_requested.connect(self.open_autocue_setup)
            # Klang-Modell: Einstieg in den Assistenten und der Stand des Baus
            # fuer die Genre-Seite (Hinweis bzw. Fortschritt).
            genre_setup_requested = getattr(page, "genre_setup_requested", None)
            if genre_setup_requested is not None:
                genre_setup_requested.connect(self.open_genre_setup)
            attach_genre = getattr(page, "attach_genre_sound", None)
            genre_service = getattr(self, "_genre_sound_service", None)
            if callable(attach_genre) and genre_service is not None:
                attach_genre(genre_service)
            # Auto-Cue: den eingebauten Player anhaengen — der Balken in der
            # Waveform zeigt, wo der geladene Track gerade spielt (01.12.2026).
            attach_player = getattr(page, "attach_preview_player", None)
            preview = getattr(self, "_preview_player", None)
            if callable(attach_player) and preview is not None:
                attach_player(preview)
            if getattr(self, "_player_bar", None) is not None and hasattr(page, "run_changed"):
                page.run_changed.connect(
                    lambda module, status, cur, total, state, p=page:
                    self._on_page_run(p, module, status, cur, total, state)
                )
        except Exception:
            tb = traceback.format_exc()
            self._logger.log(
                "App",
                t("Page '{label}' konnte nicht geladen werden:\n{tb}").format(
                    label=label.strip(), tb=tb,
                ),
            )
            page = self._make_error_page(label.strip(), tb)

        placeholder = self._placeholders.pop(index)
        ph_index = self._stack.indexOf(placeholder)
        self._stack.removeWidget(placeholder)
        self._stack.insertWidget(ph_index, page)
        placeholder.deleteLater()

        self._pages[index] = page
        # Sprachwechsel: getippte, nicht uebernommene Secrets in die neu
        # gebaute Einstellungsseite zurueckholen.
        pending = getattr(self, "_pending_secret_texts", None)
        if pending and class_name == "SettingsPage" and hasattr(page, "restore_pending_secret_texts"):
            page.restore_pending_secret_texts(pending)
            self._pending_secret_texts = {}
        return page

    def _loaded_settings_page(self):
        for idx, page in self._pages.items():
            if _PAGE_SPECS[idx][2] == "SettingsPage" and hasattr(page, "pending_secret_keys"):
                return page
        return None

    def _confirm_pending_secrets(self) -> bool:
        """Getippte, nicht uebernommene Secrets in den Einstellungen: vor dem
        Schliessen nachfragen (Speichern / Verwerfen / Abbrechen). False =
        Schliessen abbrechen. (Review 26.09.2026: die Eingabe ging sonst
        kommentarlos verloren, waehrend der Hinweis noch auf 'Enter' verwies.)"""
        page = self._loaded_settings_page()
        pending = page.pending_secret_keys() if page is not None else []
        if not pending:
            return True
        answer = QMessageBox.question(
            self, t("Zugangsdaten nicht übernommen"),
            t("Eingaben in {fields} wurden noch nicht übernommen. Jetzt speichern?").format(
                fields=", ".join(pending)),
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Save:
            for key in pending:
                page._save_secret_field(key)
            return not page.pending_secret_keys()  # Fehlschlag: Meldung im Log, offen lassen
        return True

    @staticmethod
    def _make_error_page(page_label: str, tb: str) -> QWidget:
        """Sichtbarer Fallback wenn eine Page nicht konstruiert werden konnte.
        Hat ein No-op refresh(), damit _switch_page sauber durchläuft."""
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel(
            t("Page '{label}' konnte nicht geladen werden").format(label=page_label)
        )
        title.setStyleSheet("color: #ff5c5c; font-size: 20px; font-weight: 800; letter-spacing: -1px;")
        layout.addWidget(title)

        hint = QLabel(t("Siehe Log-Panel unten für den vollen Traceback."))
        hint.setStyleSheet("color: #b3b3b3; font-size: 13px;")
        layout.addWidget(hint)

        details = QLabel(tb)
        details.setStyleSheet(
            "background-color: #141414; color: #ffcf5c; "
            "font-family: 'Geist Mono', 'Cascadia Code', 'Consolas', monospace; "
            "font-size: 12px; padding: 12px; border: 1px solid #2b2b2b; "
            "border-radius: 8px;"
        )
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        details.setWordWrap(True)
        details.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(details, 1)

        widget.refresh = lambda: None  # type: ignore[attr-defined]
        return widget

    def _open_tracks_dir(self):
        path = Config()["music_dir"]
        self._open_folder(path)

    def _open_library_dir(self):
        path = Config()["library_dir"]
        self._open_folder(path)

    def _open_config_dir(self):
        self._open_folder(str(APP_DATA_DIR))

    @staticmethod
    def _open_folder(path: str):
        # KEIN makedirs mehr: bei nicht gemountetem Cloud-Laufwerk legte das
        # ein falsches lokales Verzeichnis an bzw. blockierte den GUI-Thread
        # auf einem Netzlaufwerk; OSError aus startfile (kein Handler,
        # Laufwerk weg) crashte den Click-Handler (Audit 2026-08-31).
        try:
            path = os.path.normpath(path)
            if not os.path.isdir(path):
                print(f"Ordner nicht erreichbar: {path}", file=sys.stderr)
                return
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except OSError as e:
            print(f"Ordner-Oeffnen fehlgeschlagen ({path}): {e}", file=sys.stderr)

    def _build_topbar(self) -> QWidget:
        """Beatport-Layout: Module als Tabs in einer 60px-Leiste oben statt
        Sidebar. Baut dieselben Attribute wie der Sidebar-Zweig (_nav_buttons,
        _button_group, _toolbar_buttons, _lang_combo, _version_label), damit
        _retranslate_chrome() und _switch_page() unveraendert funktionieren."""
        topbar = QWidget()
        topbar.setObjectName("topbar")
        self._topbar = topbar  # fuer _fit_topbar (Beschriftungen bei schmalem Fenster)
        topbar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        topbar.setFixedHeight(60)
        top = QHBoxLayout(topbar)
        top.setContentsMargins(16, 0, 16, 0)
        top.setSpacing(self.TOPBAR_SPACING)

        app_title = QLabel("MusicAutomate")
        app_title.setObjectName("topbarTitle")
        top.addWidget(app_title)
        top.addSpacing(10)

        self._section_headers = []          # Topbar hat keine Section-Header
        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)
        self._nav_buttons = []
        # Module in der gespeicherten Reihenfolge; beim Ziehen eines Tabs
        # haengt apply_module_order() sie live um (_install_nav_drag).
        for idx in self._module_order:
            btn = self._make_nav_button(_PAGE_SPECS[idx][0], idx)
            btn.setMinimumHeight(60)        # Tab fuellt die Leiste; Unterstreichung sitzt unten
            sp = btn.sizePolicy()
            sp.setVerticalPolicy(sp.Policy.Expanding)
            btn.setSizePolicy(sp)
            top.addWidget(btn)
        top.addStretch()

        # Ordner-Buttons als Icon-Quadrate (Text steckt im Tooltip) — so passt
        # die Leiste auch bei 1100px Fensterbreite.
        self._toolbar_buttons = []
        for icon_name, tip_key, slot in (
            ("folder", "Track-Verzeichnis im Explorer öffnen", self._open_tracks_dir),
            ("library", "Library-Verzeichnis im Explorer öffnen", self._open_library_dir),
            ("settings-2", "Config-Ordner in Roaming öffnen", self._open_config_dir),
        ):
            b = QPushButton()
            b.setObjectName("topbarTool")
            b.setIcon(get_icon(icon_name, "#b3b3b3", 16))
            b.setIconSize(QSize(16, 16))
            b.setFixedSize(36, 36)
            b.setToolTip(t(tip_key))
            b.clicked.connect(slot)
            top.addWidget(b)
            self._toolbar_buttons.append((b, None, tip_key))  # kein Text-Key: Icon-only

        self._lang_label = QLabel(t("Sprache"))
        self._lang_label.setVisible(False)  # in der Topbar reicht die Combo
        self._lang_combo = QComboBox()
        self._lang_combo.addItem("Deutsch", "de")
        self._lang_combo.addItem("English", "en")
        self._lang_combo.setCurrentIndex(0 if i18n.get_language() == "de" else 1)
        self._lang_combo.currentIndexChanged.connect(self._on_lang_selected)
        top.addWidget(self._lang_combo)

        gear = self._make_nav_button(_PAGE_SPECS[_SETTINGS_INDEX][0], _SETTINGS_INDEX)
        gear.setProperty("i18n_key", None)  # nie retranslaten -> bleibt Icon-only
        gear.setText("")
        gear.setObjectName("topbarGear")
        gear.setToolTip(t("Einstellungen"))
        gear.setMinimumHeight(0)
        gear.setFixedSize(36, 36)
        top.addWidget(gear)
        # Tooltip beim Sprachwechsel mitnehmen (kein i18n_key -> die Nav-Schleife
        # in _retranslate_chrome uebergeht das Zahnrad; Review 29.11.2026: nach
        # DE->EN stand weiter "Einstellungen").
        self._toolbar_buttons.append((gear, None, "Einstellungen"))

        self._version_label = QLabel(version_text())
        self._version_label.setObjectName("topbarVersion")
        top.addWidget(self._version_label)
        return topbar

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_topbar()

    def showEvent(self, event):
        # Kein Frame ohne Startseite: showEvent liegt vor dem ersten Paint —
        # ohne prepare_for_show() wird sie hier nachgeholt (sonst no-op).
        self._ensure_initial_page()
        super().showEvent(event)
        # Beschriftungen gegen die ZIEL-Breite entscheiden: beim Maximieren
        # traegt self.width() hier noch die Groesse VOR dem Maximieren
        # (1300 px), die echte kommt erst mit dem Resize. resizeEvent bleibt
        # die Wahrheit, falls die Schaetzung abweicht.
        self._fit_topbar(self._target_fit_width())
        if not self._first_show_done:
            self._first_show_done = True
            self._on_first_show()

    def _target_fit_width(self) -> int:
        """Fensterbreite, gegen die die Topbar-Beschriftungen entschieden
        werden: steht das Maximieren an (showMaximized setzt den Window-State
        VOR dem Anzeigen), die nutzbare Breite des Bildschirms — sonst die
        aktuelle Breite."""
        if self.windowState() & Qt.WindowState.WindowMaximized:
            screen = self.screen() or QGuiApplication.primaryScreen()
            if screen is not None:
                return screen.availableGeometry().width()
        return self.width()

    # Topbar in Stufen (06.12.2026; bei schmalem Fenster standen nur kleine
    # Symbole ohne Namen): bis dahin verschwanden ALLE Namen, sobald die vollen nicht passten
    # — bei ~1440 px blieb ein Drittel der Leiste leer. Jetzt wird die reichste
    # Stufe genommen, die in die Breite passt (_fit_topbar).
    TOPBAR_SHORT_CAPTIONS = {
        "Extended Finder": "Finder", "Downloader": "Download",
        "Artist Watcher": "Watcher", "Export to Library": "Export",
        "Auto-Cue": "Cue",
    }
    TOPBAR_SPACING = 10         # Abstand zwischen den Teilen der Leiste
    TOPBAR_SPACING_TIGHT = 4    # enger, bevor Namen gekuerzt oder gestrichen werden
    TOPBAR_ICON_PX = 18         # Symbol neben einem Namen
    TOPBAR_ICON_ONLY_PX = 22    # Symbol ohne Namen: groesser

    def _topbar_required_width(self) -> int:
        """Breite, die die Topbar mit den AKTUELLEN Button-Texten braucht, ohne
        dass etwas gequetscht wird: Breite aller sichtbaren Widgets + feste
        Abstandshalter + Abstaende + Raender.
        (QLayout.minimumSize() liefert unter dem QSS mit Beschriftungen einen
        unbrauchbaren Wert von ~2000px.)

        Bis 06.12.2026 zaehlte nur der sizeHint: die vier festen 36-px-Quadrate
        (Ordner, Zahnrad) melden ~22 px, und der feste Abstand hinter dem Titel
        fehlte ganz — 64 px zu wenig, in diesem Bereich wurden Namen
        angeschnitten."""
        topbar = self._topbar
        if topbar is None:
            return 0
        layout = topbar.layout()
        margins = layout.contentsMargins()
        need = margins.left() + margins.right()
        visible = 0
        for i in range(layout.count()):
            item = layout.itemAt(i)
            w = item.widget()
            if w is None:
                spacer = item.spacerItem()
                if spacer is not None:
                    need += spacer.sizeHint().width()   # der Stretch meldet 0
                continue
            if not w.isVisibleTo(topbar):
                continue
            need += max(w.sizeHint().width(), w.minimumWidth())
            visible += 1
        return need + layout.spacing() * max(0, visible - 1)

    def _set_tab_icon_px(self, px: int) -> None:
        """Symbolgroesse der Modul-Tabs (das Zahnrad bleibt, wie es ist)."""
        if self._tab_icon_px == px:
            return
        self._tab_icon_px = px
        for btn in self._nav_buttons:
            if not btn.property("i18n_key"):
                continue
            icon_name = PAGE_ICONS.get(self._button_group.id(btn))
            if icon_name:
                btn.setIcon(get_icon(icon_name, "#b3b3b3", px))
                btn.setIconSize(QSize(px, px))

    def _fit_topbar(self, width: int | None = None):
        """Topbar: zeigt die Modulnamen so reich, wie die Fensterbreite es
        zulaesst, und nie angeschnitten (QPushButton schneidet Text sonst hart
        ab: 'MusicAuton | Genre | MP3Gai | xport to Lil', Review 06.09.2026).
        Stufen, jeweils am echten Bedarf gemessen:
          volle Namen -> volle Namen mit engem Abstand -> kurze Namen
          (TOPBAR_SHORT_CAPTIONS, voller Name im Tooltip) -> kurze Namen mit
          engem Abstand -> nur Symbole (groesser, Name im Tooltip).
        width: Ziel-Breite statt self.width() (showEvent beim Maximieren,
        siehe _target_fit_width)."""
        topbar = self._topbar
        if topbar is None or not self._nav_buttons:
            return
        if width is None:
            width = self.width()
        layout = topbar.layout()
        tabs = []
        for btn in self._nav_buttons:
            key = btn.property("i18n_key")
            if key:
                tabs.append((btn, strip_label(t(key))))
        full = [cap for _, cap in tabs]
        short = [self.TOPBAR_SHORT_CAPTIONS.get(cap, cap) for cap in full]
        candidates = [("full", full, self.TOPBAR_SPACING),
                      ("full", full, self.TOPBAR_SPACING_TIGHT)]
        if short != full:
            candidates += [("short", short, self.TOPBAR_SPACING),
                           ("short", short, self.TOPBAR_SPACING_TIGHT)]
        self._set_tab_icon_px(self.TOPBAR_ICON_PX)
        level = "icons"
        for name, texts, spacing in candidates:
            layout.setSpacing(spacing)
            for (btn, cap), text in zip(tabs, texts):
                btn.setText(text)
                btn.setToolTip("" if text == cap else cap)
            if self._topbar_required_width() <= width:
                level = name
                break
        if level == "icons":
            layout.setSpacing(self.TOPBAR_SPACING)
            self._set_tab_icon_px(self.TOPBAR_ICON_ONLY_PX)
            for btn, cap in tabs:
                btn.setText("")
                btn.setToolTip(cap)
        self._topbar_level = level
        self._topbar_compact = level == "icons"

    def _make_nav_button(self, text: str, index: int) -> QPushButton:
        # Label-Key bleibt im Button als objectName-Sidekick erhalten, damit
        # _retranslate_chrome() den Button nach Sprachwechsel neu beschriften
        # kann, ohne die _PAGE_SPECS-Indexliste durchsuchen zu muessen.
        btn = QPushButton(strip_label(t(text)))
        btn.setProperty("i18n_key", text)
        icon_name = PAGE_ICONS.get(index)
        if icon_name:
            btn.setIcon(get_icon(icon_name, "#b3b3b3", 18))
            btn.setIconSize(QSize(18, 18))
        btn.setCheckable(True)
        # Mindesthöhe statt fixer Höhe: bei größerer font_menu wächst der Button
        # mit, sonst würde das Label oben/unten abgeschnitten.
        btn.setMinimumHeight(48)
        btn.clicked.connect(lambda checked, i=index: self._switch_page(i))
        self._button_group.addButton(btn, index)
        self._nav_buttons.append(btn)
        self._page_buttons[index] = btn
        return btn

    # ------------------------------------------------------------------
    # Modul-Reihenfolge: Module direkt in der Navigation ziehen (30.11.2026,
    # gui/widgets/nav_drag.py) — bis dahin Einstellungen > Modul-Reihenfolge
    # ------------------------------------------------------------------

    def _install_nav_drag(self) -> None:
        """Die Modul-Knoepfe der Navigation mit der Maus umsortierbar machen
        (Tabs oben waagerecht, Seitenleiste senkrecht). Zahnrad und
        Ordner-Knoepfe haengen nicht am Filter: sie behalten ihren Platz."""
        self._nav_drag = NavDrag(
            self._module_buttons, self._on_nav_dragged, self,
            vertical=self._sidebar_nav is not None,
        )
        self._nav_drag.dropped.connect(self._save_dragged_module_order)
        for btn in self._module_buttons():
            self._nav_drag.install(btn)

    def _module_buttons(self) -> list[QPushButton]:
        """Die Modul-Knoepfe in Anzeige-Reihenfolge (ohne das Zahnrad)."""
        return [self._page_buttons[idx] for idx in self._module_order]

    def _on_nav_dragged(self, buttons) -> None:
        """Waehrend des Ziehens: Navigation sofort in die gezogene Reihenfolge
        bringen — gespeichert wird erst beim Loslassen."""
        self.apply_module_order([_PAGE_KEYS[self._button_group.id(btn)] for btn in buttons])
        # Geometrie jetzt nachziehen: NavDrag misst beim naechsten Mausereignis
        # an den Knopf-Positionen — mit dem Layout von vorher spraenge der
        # Knopf hin und her.
        nav = self._topbar if self._topbar is not None else self._sidebar_nav.parentWidget()
        if nav is not None and nav.layout() is not None:
            nav.layout().activate()

    def _save_dragged_module_order(self) -> None:
        """Ein Modul wurde gezogen und losgelassen: die Reihenfolge dauerhaft
        speichern (Config-Key module_order). Das erste Modul ist ab dem
        naechsten Programmstart die Startseite."""
        names = []
        for btn in self._module_buttons():
            key = btn.property("i18n_key")
            names.append(strip_label(t(key)))
        try:
            save_module_order([_PAGE_KEYS[idx] for idx in self._module_order])
        except OSError as exc:
            # Die Leiste zeigt die neue Reihenfolge, auf der Platte steht noch
            # die alte — sagen, statt es erst beim naechsten Start zu merken.
            self._logger.log(
                "App", t("Modul-Reihenfolge konnte nicht gespeichert werden: {err}").format(err=exc), "alert")
            return
        self._logger.log("App", t("Modul-Reihenfolge gespeichert: {order}").format(order=" · ".join(names)))

    def apply_module_order(self, order=None) -> None:
        """Navigation live in eine Modul-Reihenfolge bringen (order=None: aus
        der Config; beim Ziehen eines Moduls die gerade gezogene, siehe
        _on_nav_dragged). Umgehaengt werden nur die Nav-Buttons — Seiten,
        Stack, laufende Worker und die aktive Seite bleiben unberuehrt. Die
        Startseite (erstes Modul) gilt ab dem naechsten Programmstart."""
        indices = module_indices(order)
        if indices == self._module_order:
            return
        self._module_order = indices
        if self._sidebar_nav is not None:
            self._populate_sidebar_nav()
        elif self._topbar is not None:
            layout = self._topbar.layout()
            buttons = [self._page_buttons[idx] for idx in indices]
            # Die Modul-Tabs stehen zusammenhaengend in der Leiste: alle
            # aushaengen und ab der bisherigen ersten Position neu einsetzen.
            first = min(layout.indexOf(btn) for btn in buttons)
            for btn in buttons:
                layout.removeWidget(btn)
            for offset, btn in enumerate(buttons):
                layout.insertWidget(first + offset, btn)
            self._nav_buttons = buttons + [self._page_buttons[_SETTINGS_INDEX]]
        self._sync_nav_tab_order()
        self._fit_topbar()

    def _populate_sidebar_nav(self) -> None:
        """Sidebar-Layout: Abschnitts-Ueberschriften, Trenner und Nav-Buttons
        in der aktuellen Modul-Reihenfolge (neu) setzen. Die Buttons bleiben
        dieselben Objekte (QButtonGroup, aktiver Zustand); Ueberschriften und
        Trenner werden neu erzeugt."""
        layout = self._sidebar_nav
        buttons = list(self._page_buttons.values())
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None and not any(widget is btn for btn in buttons):
                # Sofort ausblenden: deleteLater() greift erst im Event-Loop,
                # bis dahin stuende die alte Ueberschrift (ohne Layout, an
                # ihrer alten Stelle) ueber den neu gesetzten Eintraegen.
                widget.hide()
                widget.deleteLater()
        self._section_headers = []
        for section_idx, (header, indices) in enumerate(sidebar_sections(self._module_order)):
            if section_idx > 0:
                self._add_separator(layout)
            if header:
                self._add_section_header(layout, header)
            for idx in indices:
                layout.addWidget(self._page_buttons[idx])
        self._nav_buttons = (
            [self._page_buttons[idx] for idx in self._module_order]
            + [self._page_buttons[_SETTINGS_INDEX]]
        )
        self._sync_nav_tab_order()

    def _sync_nav_tab_order(self) -> None:
        """Tab-Taste laeuft die Module in der Anzeige-Reihenfolge ab (Qt
        nimmt sonst die Erzeugungs-Reihenfolge der Buttons)."""
        modules = [self._page_buttons[idx] for idx in self._module_order]
        for first, second in zip(modules, modules[1:]):
            QWidget.setTabOrder(first, second)

    def _switch_page(self, index: int):
        # Billiger String-Vergleich; re-resolved Watch-Pfade nur, wenn sich
        # music_dir (z.B. via Settings) geändert hat.
        self._ensure_watch_current()
        # Aktuell sichtbare Page VOR dem Wechsel ermitteln, damit sie ihre
        # seiten-gebundene Hintergrund-Aktivitaet abraeumen kann (z.B. soll der
        # Zotify-Erstlogin der DownloadPage nicht im Hintergrund weiterlaufen
        # und den Extended Finder stoeren). Nur beim echten Verlassen, nicht
        # beim Re-Klick auf den schon aktiven Tab.
        outgoing = self._stack.currentWidget()
        page = self._ensure_page(index)
        if outgoing is not page and hasattr(outgoing, "on_leave"):
            outgoing.on_leave()
        self._stack.setCurrentIndex(self._stack.indexOf(page))
        page.refresh()

    def _ensure_watch_current(self):
        """Hält den Verzeichniswächter auf dem aktuellen music_dir."""
        music_dir = Config()["music_dir"]
        if music_dir == self._watched_music_dir:
            return
        self._watched_music_dir = music_dir
        self._mark_pages_dirty()
        self._start_watch_resolve()

    def _start_watch_resolve(self):
        """Löst die Watch-Pfade im Hintergrund-Thread auf. isdir/os.walk auf
        music_dir können auf einem Cloud-Laufwerk sekundenlang
        blockieren — das gehört nie auf den GUI-Thread. Läuft schon ein
        Resolve, wird nach dessen Ende erneut gestartet."""
        if self._watch_worker is not None and self._watch_worker.isRunning():
            self._watch_resolve_pending = True
            return
        # Lazy import wie beim ToolBootstrapWorker — hält den Import-Graph sauber.
        from musicautomate.gui.widgets.workers import DiscoveryWorker
        target_dir = self._watched_music_dir
        worker = DiscoveryWorker(
            lambda _cancelled, _dir=target_dir: self._resolve_watch_paths(_dir)
        )
        worker.finished_result.connect(
            lambda result, _dir=target_dir: self._apply_watch_paths(_dir, result.get("payload") or ([], []))
        )
        worker.error.connect(lambda _msg: None)
        # Restart-Wunsch erst prüfen, wenn der Thread WIRKLICH beendet ist —
        # aus dem finished_result-Slot heraus wäre isRunning() noch True und
        # der pending-Wunsch ginge verloren.
        worker.finished.connect(self._on_watch_worker_finished)
        self._watch_worker = worker
        worker.start()

    def _on_watch_worker_finished(self):
        if self._watch_resolve_pending:
            self._watch_resolve_pending = False
            self._start_watch_resolve()

    def _apply_watch_paths(self, for_dir: str, result) -> None:
        """Übernimmt das Resolve-Ergebnis (dirs, files) in den QFileSystemWatcher
        (GUI-Thread). Verwirft stale Ergebnisse, wenn music_dir inzwischen erneut
        geändert wurde. Eine reine Liste (alte Payload) gilt als Ordnerliste."""
        if for_dir != self._watched_music_dir:
            return
        if isinstance(result, (tuple, list)) and len(result) == 2                 and isinstance(result[0], list) and isinstance(result[1], list):
            dirs, files = result
        else:
            dirs, files = list(result or []), []
        for wanted, current in ((set(dirs), set(self._fs_watcher.directories())),
                                (set(files), set(self._fs_watcher.files()))):
            stale = current - wanted
            fresh = wanted - current
            if stale:
                self._fs_watcher.removePaths(list(stale))
            if fresh:
                self._fs_watcher.addPaths(list(fresh))

    # Quelle: core/audio_formats (Leaf-Modul ohne mutagen — Start bleibt leicht).
    _WATCH_AUDIO_EXTENSIONS = frozenset(AUDIO_EXTENSIONS)

    @classmethod
    def _resolve_watch_paths(cls, music_dir: str) -> tuple[list[str], list[str]]:
        """(Ordner, Audio-Dateien) unter music_dir — rekursiv wie der Scan.
        Läuft im Worker-Thread — music_dir kommt als Parameter rein, damit
        hier kein Config-Zugriff nötig ist. Die Dateien braucht der Watcher,
        weil ein In-place-Write den Ordner nicht ändert (fileChanged)."""
        if not music_dir or not os.path.isdir(music_dir):
            return [], []
        dirs = [music_dir]
        files: list[str] = []
        try:
            for root, subdirs, names in os.walk(music_dir):
                # Versteckte Ordner (.musicautomate = geteilter Watcher-Tracker)
                # nicht beobachten: jedes Speichern loeste sonst einen Reload
                # aller Seiten aus.
                subdirs[:] = [d for d in subdirs if not d.startswith(".")]
                for d in subdirs:
                    dirs.append(os.path.join(root, d))
                for n in names:
                    if os.path.splitext(n)[1].lower() in cls._WATCH_AUDIO_EXTENSIONS:
                        files.append(os.path.join(root, n))
        except OSError:
            pass
        return dirs, files

    def _on_watched_path_changed(self, _path: str):
        # Ordner ODER Datei geaendert. Bursts (Batch-Kopieren, Tag-Writes eines
        # Laufs) zusammenfassen — erst nach Ruhe reagieren. Der folgende
        # Re-Resolve nimmt neue Dateien in den Watch auf und ersetzt Eintraege,
        # die Qt nach Loeschen/Umbenennen still fallen laesst.
        self._watch_debounce.start()

    def _apply_watch_change(self):
        self._start_watch_resolve()  # neue/entfernte Unterordner einbeziehen
        self._mark_pages_dirty()

    def _mark_pages_dirty(self):
        for page in self._pages.values():
            if getattr(page, "WATCHES_MUSIC_DIR", False):
                page.mark_dirty()

    def _add_section_header(self, layout: QVBoxLayout, text: str):
        label = QLabel(t(text))
        label.setObjectName("sidebarHeader")
        layout.addWidget(label)
        # Sofort sichtbar: ein neues Kind eines sichtbaren Fensters blendet Qt
        # erst in der naechsten Runde der Ereignisschleife ein — beim Ziehen
        # eines Moduls rechnet das Layout aber sofort (_on_nav_dragged).
        label.show()
        self._section_headers.append((label, text))

    @staticmethod
    def _add_separator(layout: QVBoxLayout):
        sep = QLabel()
        sep.setObjectName("sidebarSeparator")
        layout.addWidget(sep)
        sep.show()   # wie die Ueberschrift: sofort im Layout mitrechnen

    def _connect_logging(self):
        """Verbindet AppLogger mit dem Log-Panel. Page-Signals werden in
        _ensure_page() lazy verbunden wenn die Page erstellt wird."""
        self._logger.signals.message.connect(self._log_panel.append_log)
        self._logger.signals.tracks_announced.connect(self._log_panel.register_tracks)

    # ------------------------------------------------------------------
    # Sprach-Umschaltung
    # ------------------------------------------------------------------

    def _on_lang_selected(self, idx: int):
        """User hat im Sidebar-Combobox eine Sprache gewaehlt. Setzt
        i18n.set_language(...), Config-Persistierung + Live-Reload passiert
        im _on_language_changed-Handler."""
        lang = self._lang_combo.itemData(idx) or "de"
        i18n.set_language(lang)

    def _on_language_changed(self, lang: str):
        """Slot fuer i18n.signals.language_changed. Speichert die Sprache in
        die Config, raeumt geladene Pages ab (laufende Worker werden
        gecancelt) und laesst den Switch zur aktuellen Page neu rendern.
        Sidebar-Chrome wird in-place retranslatet."""
        cfg = Config()
        cfg["language"] = lang
        cfg.save()

        # Aktuelle Page merken, damit wir nach Rebuild dorthin zurueckschalten.
        current_index = self._stack.currentIndex()
        # Getippte, nicht uebernommene Secrets ueberleben den Seiten-Neubau.
        settings_page = self._loaded_settings_page()
        self._pending_secret_texts = settings_page.pending_secret_texts() if settings_page is not None else {}

        # Laufende Worker stoppen, sonst leakt der QThread auf das tote Page-Objekt.
        # on_leave() zuerst (raeumt seiten-gebundene Aktivitaet ab, z.B. den
        # Zotify-Erstlogin der DownloadPage), dann stop_workers() das ALLE
        # QThread-Worker generisch abbricht und auf ihr Ende wartet.
        self._release_preview_before_stopping_runs()
        for page in self._pages.values():
            if hasattr(page, "on_leave"):
                try:
                    page.on_leave()
                except Exception:
                    pass
            if hasattr(page, "stop_workers"):
                page.stop_workers()

        # Pages abraeumen und durch neue Placeholder ersetzen, damit
        # _ensure_page() sie beim naechsten Klick frisch in der neuen
        # Sprache konstruiert.
        for idx, page in list(self._pages.items()):
            stack_idx = self._stack.indexOf(page)
            placeholder = QWidget()
            self._placeholders[idx] = placeholder
            self._stack.insertWidget(stack_idx, placeholder)
            self._stack.removeWidget(page)
            page.deleteLater()
        self._pages.clear()
        # Die zerstoerten Pages melden kein done/stopped mehr — Leiste zuruecksetzen.
        self._running_page = None
        if self._player_bar is not None:
            self._player_bar.set_idle()

        self._retranslate_chrome()

        # Logmessage + Page re-load.
        self._logger.log("App", t("MusicAutomate gestartet."))
        self._switch_page(current_index)

    def _retranslate_chrome(self):
        """Updated alle Sidebar/Toolbar/Statusbar-Widgets in-place. Pages
        werden NICHT hier behandelt — die werden in _on_language_changed
        abgeraeumt und vom naechsten _switch_page-Call neu gebaut."""
        # Nav-Buttons via gespeichertem i18n_key.
        for btn in self._nav_buttons:
            key = btn.property("i18n_key")
            if key:
                btn.setText(strip_label(t(key)))
        # Section-Header.
        for label, key in self._section_headers:
            label.setText(t(key))
        # Toolbar-Buttons (Text + Tooltip).
        for btn, text_key, tip_key in self._toolbar_buttons:
            if text_key:  # Topbar: Icon-only-Buttons haben keinen Text-Key
                btn.setText(strip_label(t(text_key)))
            btn.setToolTip(t(tip_key))
        # Sprach-Label neben dem Selector.
        self._lang_label.setText(t("Sprache"))
        # Log-Panel hat eigene Re-Translation.
        if hasattr(self._log_panel, "retranslate"):
            self._log_panel.retranslate()
        if self._player_bar is not None:
            self._player_bar.retranslate()
        if getattr(self, "_preview_player", None) is not None:
            self._preview_player.retranslate()
        self._fit_topbar()

    def _start_tool_bootstrap(self):
        """Startet den ToolBootstrapWorker im Hintergrund. Schreibt Status
        ins zentrale Log-Panel (Modul 'App').
        """
        # Test-/Skript-Naht: im Temp-APPDATA der Test-Suite wuerde der Bootstrap
        # sonst fehlende Tools herunterladen (tests/conftest.py setzt die Variable).
        if os.environ.get("MUSICAUTOMATE_NO_BOOTSTRAP", "") not in ("", "0"):
            return
        # Fenster schliesst schon (Timer nach einem langen closeEvent): kein
        # Worker mehr, auf den niemand wartet.
        if getattr(self, "_closing", False):
            return
        # Lazy import: Worker zieht musicautomate.bootstrap und PySide6.QtCore,
        # die zwar schon geladen sind, aber den Import-Graph sauber halten.
        from musicautomate.gui.widgets.workers import ToolBootstrapWorker
        self._tool_bootstrap_worker = ToolBootstrapWorker(self)
        self._tool_bootstrap_worker.log_message.connect(
            lambda msg: self._logger.log("Bootstrap", msg)
        )
        self._tool_bootstrap_worker.error.connect(
            lambda msg: self._logger.log(
                "Bootstrap",
                t("Tool-Bootstrap Fehler: {msg}").format(msg=msg),
            )
        )
        self._tool_bootstrap_worker.start()

    def _refresh_shell_icon(self):
        """Einmal je neuem Logo und Rechner den Icon-Cache der Windows-Shell
        auffrischen (app.refresh_shell_icon_if_changed) — sonst zeigt die
        Taskleiste das alte Logo weiter, waehrend der Fenstertitel schon das
        neue traegt. Nie mit Fehler nach aussen."""
        # Test-/Skript-Naht wie beim Tool-Bootstrap: kein Testfenster fasst die
        # echte Shell an (tests/conftest.py setzt die Variable).
        if os.environ.get("MUSICAUTOMATE_NO_SHELL_REFRESH", "") not in ("", "0"):
            return
        if getattr(self, "_closing", False):
            return
        try:
            from musicautomate import app as app_mod
            app_mod.refresh_shell_icon_if_changed(self._icon_path)
        except Exception:
            pass

    def _reapply_taskbar_icon(self):
        """Setzt das App- und Window-Icon erneut und schickt unter Windows
        zusaetzlich WM_SETICON direkt an das Window-Handle.

        Hintergrund: Bei Cloud-Sync-Ablage kann die ICO-Datei zum Zeitpunkt
        des ersten setWindowIcon() noch nicht physisch lokal sein — Qt laedt
        das Icon dann lazy und die Shell verpasst das Update. Re-apply nach
        dem Event-Loop-Tick (und nochmal nach 500ms) faengt das ab. Der
        zusaetzliche WM_SETICON-Send umgeht Qt komplett und garantiert,
        dass die Shell die neuen Icons sieht.
        """
        if not os.path.isfile(self._icon_path):
            return
        icon = QIcon(self._icon_path)
        if icon.isNull():
            return
        self.setWindowIcon(icon)
        app = QApplication.instance()
        if app is not None:
            app.setWindowIcon(icon)

        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            # restype/argtypes explizit setzen, damit HICON-HANDLEs auf 64-bit
            # Windows nicht in 32 Bit abgeschnitten werden. Ohne diese Decls
            # interpretiert ctypes Returnwerte als c_int (signed 32 Bit) —
            # ein 64-bit Handle wuerde verstuemmelt und SendMessage failte
            # silent. Das ist eine plausible Ursache fuer "manchmal fehlt".
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.SendMessageW.restype = ctypes.c_ssize_t  # LRESULT
            user32.SendMessageW.argtypes = [
                wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
            ]
            user32.GetSystemMetrics.restype = ctypes.c_int
            user32.GetSystemMetrics.argtypes = [ctypes.c_int]

            hwnd = int(self.winId())
            # LoadImageW(hInst=NULL, name, IMAGE_ICON=1, cx, cy, fuLoad)
            #   LR_LOADFROMFILE = 0x00000010
            flags = 0x00000010
            hicon_big = user32.LoadImageW(
                None, self._icon_path, 1,
                user32.GetSystemMetrics(11),  # SM_CXICON
                user32.GetSystemMetrics(12),  # SM_CYICON
                flags,
            )
            hicon_small = user32.LoadImageW(
                None, self._icon_path, 1,
                user32.GetSystemMetrics(49),  # SM_CXSMICON
                user32.GetSystemMetrics(50),  # SM_CYSMICON
                flags,
            )
            # WM_SETICON = 0x0080, ICON_SMALL = 0, ICON_BIG = 1
            if hicon_big:
                user32.SendMessageW(hwnd, 0x0080, 1, hicon_big)
            if hicon_small:
                user32.SendMessageW(hwnd, 0x0080, 0, hicon_small)
            self._taskbar_icon_reapplied = True
        except Exception:
            pass

    def keyPressEvent(self, event: QKeyEvent):
        """ESC -> Bestaetigungsdialog 'Programm beenden? Ja/Nein'.
        Im Dialog: Enter = Ja (beenden), ESC = Nein (Dialog schliessen).
        Andere Tasten gehen ihren normalen Weg.
        """
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self._confirm_quit()
            return
        super().keyPressEvent(event)

    def _confirm_quit(self):
        """Modaler Ja/Nein-Dialog. Enter beendet, ESC schliesst nur."""
        # Re-entrancy-Guard: wenn der Dialog bereits offen ist, ignorieren
        # — sonst koennte schneller ESC-Spam mehrere Dialoge stapeln.
        if getattr(self, "_quit_dialog_open", False):
            return
        self._quit_dialog_open = True
        try:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Question)
            box.setWindowTitle(t("MusicAutomate beenden?"))
            box.setText(t("Soll MusicAutomate beendet werden?"))
            yes_btn = box.addButton(t("Ja"), QMessageBox.ButtonRole.YesRole)
            no_btn = box.addButton(t("Nein"), QMessageBox.ButtonRole.NoRole)
            # Default = Ja: Enter loest "Ja" aus.
            box.setDefaultButton(yes_btn)
            # Escape-Button = Nein: ESC schliesst den Dialog ohne Beenden.
            box.setEscapeButton(no_btn)
            box.exec()
            if box.clickedButton() is yes_btn:
                self.close()
        finally:
            self._quit_dialog_open = False

    def closeEvent(self, event):
        """Cancel all running workers and kill subprocesses on window close."""
        if not self._confirm_pending_secrets():
            event.ignore()
            return
        # Ab hier schliesst das Fenster sicher: ein zweiter Start soll es
        # nicht mehr nach vorn holen (es verschwindet gleich), sondern warten,
        # bis diese Instanz beendet ist, und dann selbst starten — das
        # Stoppen der Worker unten kann Sekunden dauern.
        single_instance.unmark_main_window()
        # Und waehrenddessen faellige Start-Timer (_start_tool_bootstrap,
        # _start_history_sync) starten keinen Worker mehr.
        self._closing = True
        # Vorhoer-Player zuerst: Datei freigeben, keine Pages mehr bedienen.
        set_active_player(None)
        set_run_guard(None)
        preview = getattr(self, "_preview_player", None)
        if preview is not None:
            preview.release()
        for page in self._pages.values():
            if hasattr(page, "on_leave"):
                try:
                    page.on_leave()
                except Exception:
                    pass
            if hasattr(page, "stop_workers"):
                page.stop_workers()

        # Auto-Cue: laufenden Auftrag abbrechen — ein Schreiblauf haelt per
        # Stoppdatei zwischen zwei Tracks an; antwortet autocue nicht binnen
        # AutoCueWorker.STOP_GRACE_S, beendet die Bruecke es selbst (sicher:
        # autocue ersetzt Dateien atomar). stop() wartet so lange, bis dahin
        # steht das Fenster. Ein abgekoppelter Lernprozess laeuft weiter.
        service = getattr(self, "_autocue_service", None)
        if service is not None:
            service.stop()
        # Klang-Modell: nur den Takt beenden — ein losgeloester Bau laeuft weiter.
        genre_service = getattr(self, "_genre_sound_service", None)
        if genre_service is not None:
            genre_service.stop()

        # Tool-Bootstrap-Worker beenden (haengt nicht an einer Page).
        # subprocess.run() in pip-Install ist nicht cancellable; im worst
        # case laeuft pip noch weiter im Hintergrund — das ist OK, der
        # Prozess wird mit QApplication.quit() ohnehin aufgeraeumt.
        bootstrap = getattr(self, "_tool_bootstrap_worker", None)
        if bootstrap is not None and bootstrap.isRunning():
            bootstrap.cancel()
            bootstrap.wait(500)
            if bootstrap.isRunning():
                bootstrap.terminate()
                bootstrap.wait(500)

        # Watch-Resolve-Worker beenden (os.walk auf music_dir — kann auf dem
        # Cloud-Laufwerk haengen; kurz warten, dann hart beenden).
        watch = getattr(self, "_watch_worker", None)
        if watch is not None and watch.isRunning():
            watch.cancel()
            watch.wait(500)
            if watch.isRunning():
                watch.terminate()
                watch.wait(500)

        # Verlauf-Spiegeln beim Start (Cloud-Laufwerk kann haengen): etwas warten,
        # dann hart beenden. Unschaedlich — eine halb geschriebene Zeile
        # zaehlt beim Lesen nicht, der naechste Start spiegelt sie erneut.
        sync = getattr(self, "_history_sync_worker", None)
        if sync is not None and sync.isRunning():
            sync.cancel()
            sync.wait(2000)
            if sync.isRunning():
                sync.terminate()
                sync.wait(500)

        # Gegenstueck zu "MusicAutomate gestartet." — Sitzungsende im Log
        # (Auswertung: wann Auto-Cue-Trigger im Alltag greifen).
        self._logger.log("App", t("MusicAutomate beendet."))
        event.accept()
        # Ensure the process exits even if background threads linger
        QTimer.singleShot(0, lambda: QApplication.instance().quit())
