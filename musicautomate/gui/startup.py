"""Startbildschirm mit Ladeanimation und die Startsequenz dahinter.

Hintergrund (18.10.2026): Das Hauptfenster soll erst erscheinen, wenn es fertig
ist (MainWindow.prepare_for_show baut die Startseite synchron) — bis dahin saehe
der Nutzer sonst gar nichts (warm ~1 s, Kaltstart mehrere Sekunden). Darum
zeigt run_app sofort einen framelosen Splash mit Spinner, Titel und Statuszeile
und arbeitet den Start in Schritten ab, waehrend die Animation laeuft:

1. Splash zeigen und malen; die schweren, Qt-freien Module, die das
   Page-Modul der Startseite importiert (PAGE_PRELOAD — z.B. Genre:
   core.exporter -> genre_detector, mutagen; der Extended Finder braucht
   fast nichts), in einem Thread vorladen.
   Der GUI-Thread bleibt frei: gemessen 380 ms Import bei max. 41 ms
   Animations-Luecke statt 409 ms Stillstand auf dem GUI-Thread.
2. MainWindow (nur das Chrome, keine Seite) auf dem GUI-Thread bauen (~340 ms).
3. Sobald das Vorladen fertig ist: prepare_for_show() (die Startseite — die
   Module sind warm, das dauert Millisekunden), Relaunch-Properties fuer die
   Taskleiste, showMaximized(); erst dann den Splash schliessen.
4. Aufwaermen (12.11.2026): steht das Fenster, laedt ein zweiter Thread
   zuerst spotipy (BACKGROUND_WARMUP) und dann die schweren Module der
   UEBRIGEN Seiten in Tab-Reihenfolge nach. Ohne das importierte der erste
   Klick auf Downloader/Extended Finder/Cover/Export spotipy auf dem
   GUI-Thread — die GUI hing ~0,35 s (nach dem Booten Sekunden), erst dann
   erschienen Modul und Lade-Animation. Jetzt kostet der erste Klick nur
   noch die Qt-Klassen der Seite (~15-30 ms); Downloader und Finder
   brauchen spotipy auf dem GUI-Thread gar nicht mehr.

Welche Seite die Startseite ist, bestimmt die gespeicherte Modul-Reihenfolge
(core/module_order): startup_plan() liefert dazu die Module
fuer Schritt 1 und Schritt 4, make_startup_sequence() baut die Sequenz damit
(run_app).

Fehler in Schritt 2/3 landen in StartupSequence.error; run_app wirft sie nach
app.exec() erneut, damit run_with_autoinstall einen ImportError wie bisher
behandeln kann. Fehler beim Vorladen/Aufwaermen werden nur geloggt — der
GUI-Thread importiert dann selbst, und MainWindow._ensure_page zeigt ggf. die
Fehlerseite.
"""

import importlib
import logging
import os
import threading
import time

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPen
from PySide6.QtWidgets import QWidget

from musicautomate.core.i18n import t
from musicautomate.gui.styles import BEATPORT_GREEN

_log = logging.getLogger(__name__)

# Je Seite (Key wie core/module_order bzw. main_window._PAGE_KEYS) die
# Module, die ihr PAGE-MODUL beim Import braucht und die den GUI-Thread sonst
# beim ersten Oeffnen blockieren — gemessen am 12.11.2026 (ms = Import des
# Page-Moduls auf dem GUI-Thread ohne / mit Vorladen):
#   Cover 370 / 15, Export 370 / 15 (beide: core.cover_fetcher -> spotipy ->
#   redis -> asyncio), Genre 70 / 22 (mutagen), Watcher 32 / 14; Finder,
#   Downloader, MP3Gain und Einstellungen haben keinen schweren Anteil.
# NUR was der Seiten-Import selbst braucht, gehoert hierher: auf die Liste der
# Startseite WARTET der Splash. Deshalb steht core.spotify_session (spotipy)
# NICHT bei Finder/Downloader — deren Page-Module importieren es nicht mehr
# (siehe gui/pages/spotify_page.py); die Playlist-Vorschau laedt es in ihrem
# eigenen Worker-Thread, waehrend Fenster und Lade-Animation schon stehen.
# Die Ketten duerfen im Thread keine GUI-Objekte erzeugen (QPixmap/QWidget &
# Co. entstehen nur auf dem GUI-Thread) und nichts schreiben; die QObject-
# Singletons in core.i18n/core.logger sind unkritisch und ueber main_window
# ohnehin schon geladen. Page-Module (gui.pages.*) gehoeren NICHT hierher —
# sie definieren Qt-Klassen und bleiben auf dem GUI-Thread (~15 ms).
# Regressionsbremse: tests/test_startup_warmup.py prueft in frischen
# Interpretern, dass nach dem Vorladen kein Seiten-Import mehr ein
# Fremdpaket nachzieht.
PAGE_PRELOAD: dict[str, tuple[str, ...]] = {
    "genre": ("musicautomate.core.exporter", "musicautomate.core.genre_list"),
    "cover": ("musicautomate.core.cover_fetcher",),
    # export_criteria zieht exporter, mp3gain und cover_fetcher mit.
    "export": ("musicautomate.core.export_criteria",),
    "mp3gain": ("musicautomate.core.mp3gain",),
    "download": ("musicautomate.core.spotify_playlist",),
    "finder": ("musicautomate.core.spotify_playlist", "musicautomate.core.skip_list"),
    "watcher": ("musicautomate.core.artist_watch_status", "webbrowser"),
    # Auto-Cue: das Modul braucht nur Qt + das Zeilenmodell (stdlib + i18n);
    # der AutoCueService (MainWindow) hat es meist schon geladen.
    "autocue": ("musicautomate.core.autocue_rows",),
    "settings": ("musicautomate.core.settings_search", "musicautomate.core.spotify_playlist"),
}

# Zusaetzlich im Hintergrund aufzuwaermen (nie Teil des Vorladens, der Splash
# wartet nicht darauf) — und zwar ZUERST: core.spotify_session bringt spotipy
# -> redis -> asyncio mit, den mit Abstand groessten Brocken (~0,3 s). Den
# brauchen die Page-Module von Cover und Export (ueber core.cover_fetcher)
# sowie die Worker von Downloader/Finder/Watcher (Playlist-Vorschau,
# Watcher-Lauf). Je frueher er warm ist, desto kuerzer das Fenster nach dem
# Start, in dem ein Klick auf Cover/Export noch auf diesen Import warten
# muesste (gemessen: ~0,4 s bei einem Klick direkt nach dem ersten Frame).
BACKGROUND_WARMUP: tuple[str, ...] = (
    "musicautomate.core.spotify_session",
)


def preload_modules_for(page_key: str) -> tuple[str, ...]:
    """Vorzuladende Module einer Seite (unbekannter Key: keine)."""
    return PAGE_PRELOAD.get(page_key, ())


def warmup_modules(page_keys, skip=()) -> tuple[str, ...]:
    """Module der genannten Seiten in deren Reihenfolge, ohne Dubletten und
    ohne die in skip (bereits fuer die Startseite vorgeladen)."""
    seen = set(skip)
    modules: list[str] = []
    for key in page_keys:
        for name in PAGE_PRELOAD.get(key, ()):
            if name not in seen:
                seen.add(name)
                modules.append(name)
    return tuple(modules)


def startup_plan() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(Vorladen, Aufwaermen) zur konfigurierten Modul-Reihenfolge. Vorladen:
    die Module der Startseite (erstes Modul). Aufwaermen: zuerst
    BACKGROUND_WARMUP (spotipy), danach die Module der uebrigen Seiten in
    Tab-Reihenfolge — so ist am ehesten warm, was als Naechstes geklickt
    wird — und zuletzt die der Einstellungen."""
    from musicautomate.core.module_order import configured_module_order
    order = configured_module_order()
    preload = preload_modules_for(order[0])
    first = tuple(name for name in BACKGROUND_WARMUP if name not in preload)
    return preload, first + warmup_modules(order[1:] + ["settings"], skip=preload + first)


def make_startup_sequence(splash: "StartupSplash", window_factory, before_show=None,
                          parent=None) -> "StartupSequence":
    """Die Startsequenz, wie run_app sie braucht: Vorladen und Aufwaermen
    nach startup_plan(). Eigene Funktion, damit die Verdrahtung testbar ist —
    ohne den Plan importierte der erste Klick auf einen Tab wieder schwere
    Pakete auf dem GUI-Thread (StartupSequence allein laedt nichts vor)."""
    preload, warmup = startup_plan()
    return StartupSequence(splash, window_factory, before_show=before_show,
                           preload=preload, warmup=warmup, parent=parent)


_CARD_W, _CARD_H = 460, 168
_BG, _BORDER = "#0e0e10", "#232323"
_TITLE, _MUTED, _TRACK = "#ffffff", "#8c8c8c", "#232323"


class StartupSplash(QWidget):
    """Framelose Lade-Karte im Beatport-Look: App-Icon, Eyebrow, Titel,
    Statuszeile, rechts ein rotierender Bogen.

    Die Animation ist ZEITBASIERT (Winkel aus der verstrichenen Zeit): blockiert
    der GUI-Thread kurz (MainWindow-Aufbau ~340 ms), springt der Spinner danach
    an die richtige Stelle, statt die verpassten Frames nachzuholen."""

    FRAME_MS = 24       # ~40 Frames/s
    TURN_MS = 1100      # Dauer einer Umdrehung

    def __init__(self, icon_path: str | None = None, parent=None):
        # Wie QSplashScreen: SplashScreen + Frameless, bewusst OHNE
        # WindowStaysOnTopHint — beim Kaltstart steht die Karte Sekunden, ein
        # Alt-Tab zu einer anderen App soll sie verdecken koennen.
        super().__init__(
            parent,
            Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint,
        )
        self.setObjectName("startupSplash")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(_CARD_W, _CARD_H)
        self._status = ""
        self._icon = QIcon(icon_path) if icon_path and os.path.isfile(icon_path) else QIcon()
        self._t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME_MS)
        self._timer.timeout.connect(self.update)
        self._center_on_screen()

    # -- API -------------------------------------------------------------
    def set_status(self, text: str) -> None:
        self._status = text or ""
        self.update()

    def status(self) -> str:
        return self._status

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def angle(self) -> float:
        """Aktueller Spinner-Winkel in Grad (zeitbasiert, 0..360)."""
        elapsed_ms = (time.monotonic() - self._t0) * 1000.0
        return (elapsed_ms / self.TURN_MS * 360.0) % 360.0

    # -- Qt --------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2,
                  area.center().y() - self.height() // 2)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        card = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(_BORDER), 1))
        p.setBrush(QColor(_BG))
        p.drawRoundedRect(card, 14, 14)

        x = 28.0
        if not self._icon.isNull():
            # 2x anfordern und herunterskalieren: scharf auf High-DPI, ohne
            # DPR-Sonderfaelle der QIcon-API.
            pm = self._icon.pixmap(QSize(112, 112))
            if not pm.isNull():
                p.drawPixmap(QRectF(x, (_CARD_H - 56) / 2, 56, 56), pm, QRectF(pm.rect()))
                x += 56 + 22

        text_w = _CARD_W - x - 28 - 64  # rechts bleibt Platz fuer den Spinner
        # Textblock (Eyebrow 16 + 2 + Titel 36 + 4 + Status 22 = 80 px) vertikal
        # auf der Mittellinie von Icon und Spinner zentrieren.
        top = (_CARD_H - 80) / 2

        eyebrow = QFont(self.font())
        eyebrow.setPixelSize(11)
        eyebrow.setWeight(QFont.Weight.Bold)
        eyebrow.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        p.setFont(eyebrow)
        p.setPen(QColor(BEATPORT_GREEN))
        p.drawText(QRectF(x, top, text_w, 16),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   t("WIRD GESTARTET"))

        title = QFont(self.font())
        title.setPixelSize(26)
        title.setWeight(QFont.Weight.ExtraBold)
        title.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -1.0)
        p.setFont(title)
        p.setPen(QColor(_TITLE))
        p.drawText(QRectF(x, top + 18, text_w, 36),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   "MusicAutomate")

        status = QFont(self.font())
        status.setPixelSize(13)
        p.setFont(status)
        p.setPen(QColor(_MUTED))
        fm = p.fontMetrics()
        p.drawText(QRectF(x, top + 58, text_w, 22),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self._status, Qt.TextElideMode.ElideRight, int(text_w)))

        # Spinner: dezenter Kreis als Spur, darauf ein 270-Grad-Bogen, der sich
        # im Uhrzeigersinn dreht (Qt zaehlt Winkel gegen den Uhrzeigersinn in
        # 1/16 Grad).
        r = 18.0
        cx, cy = _CARD_W - 28 - 22, _CARD_H / 2
        ring = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(_TRACK), 3))
        p.drawEllipse(ring)
        pen = QPen(QColor(BEATPORT_GREEN), 3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        start = int((90 - self.angle()) * 16)
        p.drawArc(ring, start, -270 * 16)
        p.end()


class StartupSequence(QObject):
    """Fuehrt den Start in Schritten durch (siehe Modul-Doku), waehrend der
    Splash animiert. window_factory() baut das Hauptfenster (MainWindow);
    before_show(window) laeuft nach prepare_for_show() und vor showMaximized()
    (Taskleisten-Relaunch-Properties brauchen das native Fenster VOR dem
    ersten Anzeigen). preload = Module der Startseite (vor dem Fenster, der
    Splash wartet darauf), warmup = Module der uebrigen Seiten (nach dem
    ersten Anzeigen, im Hintergrund) — run_app uebergibt startup_plan()."""

    finished = Signal()

    POLL_MS = 30
    # Aufwaermen direkt NACH dem ersten Frame starten (nur ein Atemzug Abstand,
    # damit dessen Folge-Events zuerst laufen). Gemessen stoert es die
    # Startseite nicht (Event-Loop-Luecken <= 30 ms, waehrend parallel die
    # Playlist eintrifft); nach ~0,4 s ist spotipy warm. Nur ein Klick auf
    # Cover/Export in genau dieser Zeit wartet noch auf den Rest des Imports.
    WARMUP_DELAY_MS = 50
    # Atempause zwischen zwei Modulen: gibt den GIL sicher an den GUI-Thread.
    WARMUP_PAUSE_S = 0.005

    def __init__(self, splash: StartupSplash, window_factory, before_show=None,
                 preload=(), warmup=(), parent=None):
        super().__init__(parent)
        self._splash = splash
        self._factory = window_factory
        self._before_show = before_show
        self._preload = tuple(preload)
        self._warmup = tuple(warmup)
        self._thread: threading.Thread | None = None
        self._warmup_thread: threading.Thread | None = None
        self.window = None
        self.error: BaseException | None = None
        self.preload_errors: dict[str, BaseException] = {}
        self.warmup_errors: dict[str, BaseException] = {}
        self._done = False
        self._built_at = 0.0
        self._poll = QTimer(self)
        self._poll.setInterval(self.POLL_MS)
        self._poll.timeout.connect(self._poll_preload)

    # -- Ablauf ------------------------------------------------------------
    def start(self) -> None:
        self._splash.set_status(t("Oberfläche wird aufgebaut..."))
        self._splash.show()
        self._thread = threading.Thread(
            target=self._run_preload, name="musicautomate-preload", daemon=True)
        self._thread.start()
        # Den Splash JETZT malen lassen: ohne diesen Durchlauf kaeme der
        # Zero-Timer fuer den Fensteraufbau vor dem ersten Expose/Paint, und
        # der Splash erschiene erst nach dem ~340-ms-Aufbau. Ausser dem Splash
        # existiert noch kein Fenster und kein Timer, der hier feuern koennte.
        QCoreApplication.processEvents()
        QTimer.singleShot(0, self, self._build_window)

    def _run_preload(self) -> None:
        """Worker-Thread: Qt-freie Module importieren. Niemals werfen — der
        GUI-Thread importiert bei Bedarf selbst (Fehlerseite statt Absturz)."""
        for name in self._preload:
            try:
                importlib.import_module(name)
            except BaseException as exc:  # noqa: BLE001 — bewusst alles fangen
                self.preload_errors[name] = exc
                _log.warning("Vorladen von %s fehlgeschlagen: %r", name, exc)

    def _build_window(self) -> None:
        self._splash.repaint()  # Statuszeile vor dem blockierenden Aufbau zeigen
        _log.debug("Startsequenz: Hauptfenster bauen")
        try:
            self.window = self._factory()
        except BaseException as exc:  # noqa: BLE001 — in error ablegen, run_app wirft
            self._fail(exc)
            return
        self._built_at = time.monotonic()
        self._poll.start()
        self._poll_preload()

    # Erst nach dieser Wartezeit auf "Module werden geladen..." umschalten: beim
    # Warmstart ist das Vorladen 0-60 ms nach dem Fensteraufbau fertig — der
    # Text waere nur ein Flackern; beim Kaltstart (Sekunden) erklaert er die Zeit.
    SLOW_PRELOAD_STATUS_AFTER_S = 0.15

    def _poll_preload(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            if time.monotonic() - self._built_at >= self.SLOW_PRELOAD_STATUS_AFTER_S:
                self._splash.set_status(t("Module werden geladen..."))
            return
        self._poll.stop()
        _log.debug("Startsequenz: Vorladen fertig (Fehler: %s)", list(self.preload_errors) or "keine")
        self._finish()

    def _finish(self) -> None:
        self._splash.set_status(t("Fenster wird geöffnet..."))
        self._splash.repaint()
        try:
            _log.debug("Startsequenz: prepare_for_show()")
            self.window.prepare_for_show()
            if self._before_show is not None:
                self._before_show(self.window)
            _log.debug("Startsequenz: showMaximized()")
            self.window.showMaximized()
        except BaseException as exc:  # noqa: BLE001
            self._fail(exc)
            return
        # Splash erst schliessen, wenn das Hauptfenster seinen ERSTEN Frame
        # gemalt hat — showMaximized() zeigt das native Fenster, der Paint kommt
        # aber erst im naechsten Event-Loop-Durchlauf (gemessen ~20 ms spaeter);
        # sofort geschlossen blitzte dazwischen ein ungemalter Rahmen auf.
        # Sicherheitsnetz: nach FIRST_PAINT_TIMEOUT_MS auch ohne Paint-Event.
        self.window.installEventFilter(self)
        QTimer.singleShot(self.FIRST_PAINT_TIMEOUT_MS, self, self._on_window_painted)

    FIRST_PAINT_TIMEOUT_MS = 500

    def eventFilter(self, obj, event):
        if obj is self.window and event.type() == QEvent.Type.Paint and not self._done:
            # Der Filter laeuft VOR dem paintEvent des Fensters — erst ein
            # Zero-Timer feuert, wenn dieser Frame wirklich gezeichnet ist.
            # Filter sofort abhaengen (laut Qt auch aus eventFilter() heraus
            # sicher), damit weitere Paints nicht noch einmal planen.
            self.window.removeEventFilter(self)
            QTimer.singleShot(0, self, self._on_window_painted)
        return False

    def _on_window_painted(self) -> None:
        if self._done:
            return
        self._done = True
        if self.window is not None:
            self.window.removeEventFilter(self)
        _log.debug("Startsequenz: Hauptfenster gemalt, Splash schliessen")
        self._splash.close()
        self.finished.emit()
        if self._warmup:
            QTimer.singleShot(self.WARMUP_DELAY_MS, self, self._start_warmup)

    # -- Aufwaermen -----------------------------------------------------------
    def _start_warmup(self) -> None:
        """Die schweren Module der uebrigen Seiten im Hintergrund laden, damit
        der erste Klick auf einen Tab den GUI-Thread nicht mit Importen
        blockiert. Daemon-Thread: haelt das Beenden nie auf."""
        if self._warmup_thread is not None:
            return
        _log.debug("Startsequenz: Aufwaermen von %d Modulen", len(self._warmup))
        self._warmup_thread = threading.Thread(
            target=self._run_warmup, name="musicautomate-warmup", daemon=True)
        self._warmup_thread.start()

    def _run_warmup(self) -> None:
        """Worker-Thread: wie _run_preload — niemals werfen. Klickt der Nutzer
        ein Modul an, waehrend dessen Kette hier gerade laedt, wartet der
        GUI-Thread nur noch auf den Rest (Import-Lock), nie laenger als ohne
        Aufwaermen."""
        for name in self._warmup:
            try:
                importlib.import_module(name)
            except BaseException as exc:  # noqa: BLE001 — bewusst alles fangen
                self.warmup_errors[name] = exc
                _log.warning("Aufwaermen von %s fehlgeschlagen: %r", name, exc)
            time.sleep(self.WARMUP_PAUSE_S)

    def _fail(self, exc: BaseException) -> None:
        _log.error("Startsequenz abgebrochen: %r", exc)
        self.error = exc
        self._poll.stop()
        self._splash.close()
        app = QCoreApplication.instance()
        if app is not None:
            app.quit()
