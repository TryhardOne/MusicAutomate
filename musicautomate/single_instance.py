"""Nur eine laufende Instanz pro Datenverzeichnis (15.11.2026).

Zwei gleichzeitig laufende MusicAutomate-Fenster teilen sich config.json,
Spotify-Token, Skip-/Fund-Listen, den Zotify-Ordner und die Playlists — das
zweite ueberschreibt die Einstellungen des ersten und startet Laeufe auf
denselben Dateien. Darum startet die App nur einmal; ein zweiter Start holt
stattdessen das vorhandene Fenster nach vorn und beendet sich sofort.

Ablauf (app.main ruft das VOR jedem Qt-Import, der zweite Start kostet so
nur Millisekunden statt eines kompletten Kaltstarts):

1. acquire_or_activate() legt einen benannten Windows-Mutex an. Der Name
   haengt am Datenverzeichnis (%APPDATA%/MusicAutomate): Instanzen mit
   demselben Verzeichnis schliessen sich aus, die Testsuite (Temp-APPDATA)
   und die echte App kommen sich nie in die Quere. "Local\\": pro
   Windows-Sitzung.
2. Gab es den Mutex schon, sucht der zweite Start das Hauptfenster der ersten
   Instanz (Fenster-Property, die run_app vor dem ersten Anzeigen setzt),
   stellt es aus der Taskleiste wieder her und holt es nach vorn. Das macht
   bewusst der ZWEITE Prozess: nur er hat (als gerade vom Nutzer gestarteter
   Prozess) das Recht, den Vordergrund zu wechseln — die erste Instanz
   bekaeme von Windows nur ein blinkendes Taskleisten-Icon.
3. Zeigt die erste Instanz (noch) kein Fenster — sie startet gerade oder
   beendet sich —, wartet der zweite Start: erscheint das Fenster, wird es
   aktiviert; gibt die erste Instanz den Mutex frei, uebernimmt der zweite
   Start und laeuft normal an (Schliessen + sofort neu oeffnen). Nach
   WAIT_FOR_WINDOW_S ohne beides erklaert ein Hinweisfenster die Lage — ein
   Start wird nie stillschweigend verschluckt.

Bewusste Grenze: freigegeben wird, sobald das Fenster zu ist und run_app
zurueckkehrt — nicht erst am Prozessende. Der alte Prozess kann danach noch
kurz angefangene Arbeit zu Ende bringen (Finder-Threads bis zur naechsten
Abbruch-Stelle, wartende Tag-Schreibvorgaenge), waehrend eine neue Instanz
schon startet. Umgekehrt hielte ein Prozess, der beim Beenden haengt, die App
bis zum Eingriff im Task-Manager unstartbar; das waere der schlimmere Fehler.

Der Mutex gehoert dem Prozess: stuerzt er ab oder wird er beendet, raeumt
Windows ihn weg — es gibt keine Sperrdatei, die liegen bleiben koennte.
app.main gibt ihn zusaetzlich frei, sobald run_app zurueckkehrt, damit ein
Prozess, der nach dem Schliessen des Fensters noch auf Threads wartet, keinen
neuen Start blockiert.

Stdlib-only (ctypes) wie bootstrap.py. Wirksam nur unter Windows; auf anderen
Plattformen startet die App wie bisher ohne Sperre. Laesst sich die Sperre
nicht anlegen, startet die App ohne sie (fail-open) — ein Fehler der Sperre
macht die App nie unstartbar.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import threading
import time
import traceback

_log = logging.getLogger(__name__)

_NAME_PREFIX = "MusicAutomate.SingleInstance."

# So lange wartet ein zweiter Start auf das Fenster der ersten Instanz (bzw.
# darauf, dass sie sich beendet), bevor er den Hinweis zeigt. Ohne Fenster ist
# die erste Instanz im Uebergang: Kaltstart bis zum Hauptfenster (Sekunden)
# oder Schliessen — closeEvent stoppt die Worker bei noch sichtbarem Fenster,
# meist unter 1 s, bei laufendem Export bis ~30 s (ExportWorker wartet, bis
# die aktuelle Datei fertig kopiert ist).
WAIT_FOR_WINDOW_S = 30.0
POLL_INTERVAL_S = 0.1
# Obergrenze fuer das Aktivieren (laeuft in einem Daemon-Thread): haengt die
# erste Instanz oder das gerade aktive Fremdfenster, beendet sich der zweite
# Start trotzdem.
ACTIVATE_TIMEOUT_S = 3.0
_RESTORE_WAIT_S = 1.0
_FOREGROUND_WAIT_S = 0.3

_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183
_SW_RESTORE = 9

# Der Hinweis muss in jeder Lage stimmen, in der kein Fenster zu finden ist:
# Start (auch ein minutenlanger pip-Erstlauf), Schliessen (das Fenster kann
# dabei noch sichtbar sein) und ein dabei haengender Prozess. Darum zuerst
# "warten" — ein vorschnelles Beenden im Task-Manager braeche einen laufenden
# Export oder pip-Install ab.
BUSY_MESSAGE = (
    "MusicAutomate läuft bereits und wird gerade gestartet oder beendet.\n\n"
    "Bitte einen Moment warten und dann erneut starten. Reagiert das Programm "
    "dauerhaft nicht, den Python-Prozess (pythonw.exe) im Task-Manager beenden."
)


def instance_key(app_data_dir=None) -> str:
    """Schluessel der Instanz: stabil je Datenverzeichnis (Gross-/Klein-
    schreibung und Schreibweise des Pfads egal)."""
    if app_data_dir is None:
        from musicautomate.core.config import APP_DATA_DIR
        app_data_dir = APP_DATA_DIR
    norm = os.path.normcase(os.path.abspath(str(app_data_dir)))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


class _Win32:
    """Duenne ctypes-Schicht ueber kernel32/user32 (Tests ersetzen sie durch
    einen Fake). Eigene WinDLL-Objekte statt ctypes.windll.*: use_last_error
    liefert den Fehlercode genau dieses Aufrufs, und die argtypes kollidieren
    nicht mit anderen Nutzern der prozessweit geteilten windll-Objekte."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        k32 = self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32 = self._u32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd, bool_, dword = wintypes.HWND, wintypes.BOOL, wintypes.DWORD

        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, bool_, wintypes.LPCWSTR]
        k32.CloseHandle.restype = bool_
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.GetCurrentThreadId.restype = dword
        k32.GetCurrentThreadId.argtypes = []

        self._enum_proc = ctypes.WINFUNCTYPE(bool_, hwnd, wintypes.LPARAM)
        u32.EnumWindows.restype = bool_
        u32.EnumWindows.argtypes = [self._enum_proc, wintypes.LPARAM]
        u32.GetPropW.restype = wintypes.HANDLE
        u32.GetPropW.argtypes = [hwnd, wintypes.LPCWSTR]
        u32.SetPropW.restype = bool_
        u32.SetPropW.argtypes = [hwnd, wintypes.LPCWSTR, wintypes.HANDLE]
        u32.RemovePropW.restype = wintypes.HANDLE
        u32.RemovePropW.argtypes = [hwnd, wintypes.LPCWSTR]
        for name in ("IsWindow", "IsWindowVisible", "IsIconic",
                     "SetForegroundWindow", "BringWindowToTop"):
            fn = getattr(u32, name)
            fn.restype = bool_
            fn.argtypes = [hwnd]
        u32.ShowWindowAsync.restype = bool_
        u32.ShowWindowAsync.argtypes = [hwnd, ctypes.c_int]
        u32.GetForegroundWindow.restype = hwnd
        u32.GetForegroundWindow.argtypes = []
        u32.GetLastActivePopup.restype = hwnd
        u32.GetLastActivePopup.argtypes = [hwnd]
        u32.GetWindowThreadProcessId.restype = dword
        u32.GetWindowThreadProcessId.argtypes = [hwnd, ctypes.POINTER(dword)]
        u32.AttachThreadInput.restype = bool_
        u32.AttachThreadInput.argtypes = [dword, dword, bool_]
        u32.MessageBoxW.restype = ctypes.c_int
        u32.MessageBoxW.argtypes = [hwnd, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", hwnd),
                        ("dwFlags", dword), ("uCount", wintypes.UINT),
                        ("dwTimeout", dword)]

        self._flashwinfo = FLASHWINFO
        u32.FlashWindowEx.restype = bool_
        u32.FlashWindowEx.argtypes = [ctypes.POINTER(FLASHWINFO)]

    # -- Mutex -------------------------------------------------------------
    def create_mutex(self, name: str) -> tuple[int, bool]:
        """(Handle, existierte_schon). Handle 0 + True: der Mutex gehoert
        einem Prozess mit anderen Rechten (z.B. als Administrator gestartet)
        — auch dann laeuft bereits eine Instanz. Sonstige Fehler: OSError."""
        ctypes = self._ctypes
        ctypes.set_last_error(0)
        handle = self._k32.CreateMutexW(None, False, name)
        error = ctypes.get_last_error()
        if not handle:
            if error == _ERROR_ACCESS_DENIED:
                return 0, True
            raise ctypes.WinError(error)
        return int(handle), error == _ERROR_ALREADY_EXISTS

    def close_handle(self, handle: int) -> None:
        self._k32.CloseHandle(handle)

    # -- Fenster-Property --------------------------------------------------
    def set_prop(self, hwnd: int, name: str) -> bool:
        return bool(self._u32.SetPropW(hwnd, name, 1))

    def remove_prop(self, hwnd: int, name: str) -> None:
        self._u32.RemovePropW(hwnd, name)

    def find_window(self, prop: str) -> int:
        """Erstes SICHTBARE Top-Level-Fenster mit der Property (ein in die
        Taskleiste minimiertes Fenster gilt fuer Windows als sichtbar)."""
        u32 = self._u32
        found: list[int] = []

        @self._enum_proc
        def visit(hwnd, _lparam):
            if u32.GetPropW(hwnd, prop) and u32.IsWindowVisible(hwnd):
                found.append(int(hwnd))
                return False
            return True

        u32.EnumWindows(visit, 0)
        return found[0] if found else 0

    # -- Fensterzustand ----------------------------------------------------
    def is_window(self, hwnd: int) -> bool:
        return bool(self._u32.IsWindow(hwnd))

    def is_visible(self, hwnd: int) -> bool:
        return bool(self._u32.IsWindowVisible(hwnd))

    def is_iconic(self, hwnd: int) -> bool:
        return bool(self._u32.IsIconic(hwnd))

    def restore(self, hwnd: int) -> None:
        # Async: blockiert nicht, falls der GUI-Thread der ersten Instanz
        # gerade beschaeftigt ist. SW_RESTORE stellt ein vor dem Minimieren
        # maximiertes Fenster wieder maximiert her.
        self._u32.ShowWindowAsync(hwnd, _SW_RESTORE)

    def last_active_popup(self, hwnd: int) -> int:
        return int(self._u32.GetLastActivePopup(hwnd) or 0)

    def foreground_window(self) -> int:
        return int(self._u32.GetForegroundWindow() or 0)

    def set_foreground(self, hwnd: int) -> None:
        self._u32.SetForegroundWindow(hwnd)

    def force_foreground(self, hwnd: int) -> None:
        """Ausweichweg, wenn Windows SetForegroundWindow ablehnt (der Start kam
        nicht direkt aus dem Vordergrund-Prozess, z.B. ueber den py-Launcher
        oder ein Skript): die Eingabe kurz an den Thread des aktiven Fensters
        haengen — dann darf dieser Prozess den Vordergrund wechseln."""
        u32 = self._u32
        current = u32.GetForegroundWindow()
        fg_thread = u32.GetWindowThreadProcessId(current, None) if current else 0
        own_thread = self._k32.GetCurrentThreadId()
        if not fg_thread or fg_thread == own_thread:
            return
        if not u32.AttachThreadInput(own_thread, fg_thread, True):
            return
        try:
            u32.BringWindowToTop(hwnd)
            u32.SetForegroundWindow(hwnd)
        finally:
            u32.AttachThreadInput(own_thread, fg_thread, False)

    def flash(self, hwnd: int) -> None:
        """Taskleisten-Eintrag blinken lassen, bis das Fenster vorn ist."""
        flash_tray, flash_until_foreground = 0x2, 0xC
        info = self._flashwinfo(self._ctypes.sizeof(self._flashwinfo), hwnd,
                                flash_tray | flash_until_foreground, 0, 0)
        self._u32.FlashWindowEx(self._ctypes.byref(info))

    def message_box(self, title: str, text: str) -> None:
        # TOPMOST: der Hinweis kommt erst nach WAIT_FOR_WINDOW_S — bis dahin
        # hat dieser Prozess das Vordergrundrecht meist verloren, und ohne
        # das Flag laege das Fenster hinter der gerade aktiven Anwendung.
        mb_iconinformation, mb_setforeground, mb_topmost = 0x40, 0x10000, 0x40000
        self._u32.MessageBoxW(None, text, title,
                              mb_iconinformation | mb_setforeground | mb_topmost)


_api_cache: _Win32 | None = None


def _default_api():
    """Die Win32-Schicht — None auf anderen Plattformen (keine Sperre)."""
    global _api_cache
    if sys.platform != "win32":
        return None
    if _api_cache is None:
        _api_cache = _Win32()
    return _api_cache


class InstanceGuard:
    """Haelt den Mutex einer Instanz und kennt deren Fenster-Property."""

    def __init__(self, key: str, api):
        self.key = key
        self._api = api
        self._handle = 0
        self._hwnd = 0

    @property
    def mutex_name(self) -> str:
        return "Local\\" + _NAME_PREFIX + self.key

    @property
    def window_prop(self) -> str:
        return _NAME_PREFIX + self.key

    @property
    def held(self) -> bool:
        return bool(self._handle)

    def try_acquire(self) -> bool:
        """True: dieser Prozess ist (jetzt) die einzige Instanz. False: eine
        andere haelt den Mutex. Das eigene Handle auf einen FREMDEN Mutex wird
        sofort geschlossen — sonst hielte ein wartender zweiter Start ihn am
        Leben, nachdem die erste Instanz laengst beendet ist."""
        if self._handle:
            return True
        handle, existed = self._api.create_mutex(self.mutex_name)
        if existed:
            if handle:
                self._api.close_handle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        """Property entfernen und Mutex freigeben. Idempotent."""
        self.unmark_window()
        handle, self._handle = self._handle, 0
        if handle:
            self._api.close_handle(handle)

    def mark_window(self, hwnd: int) -> None:
        """Kennzeichnet das Hauptfenster, damit ein zweiter Start es findet."""
        if not self._handle or not hwnd:
            return
        self.unmark_window()
        if self._api.set_prop(hwnd, self.window_prop):
            self._hwnd = hwnd

    def unmark_window(self) -> None:
        hwnd, self._hwnd = self._hwnd, 0
        if hwnd and self._api.is_window(hwnd):
            self._api.remove_prop(hwnd, self.window_prop)

    def find_window(self) -> int:
        return self._api.find_window(self.window_prop)


def _wait_until(predicate, timeout_s: float, sleep, clock, step_s: float = 0.02) -> bool:
    deadline = clock() + timeout_s
    while True:
        if predicate():
            return True
        if clock() >= deadline:
            return False
        sleep(step_s)


def activate_window(hwnd: int, api, sleep=time.sleep, clock=time.monotonic) -> bool:
    """Stellt das Fenster einer anderen Instanz wieder her und holt es nach
    vorn. True, wenn es (bzw. sein offener Dialog) danach im Vordergrund ist;
    sonst blinkt der Taskleisten-Eintrag."""
    if api.is_iconic(hwnd):
        api.restore(hwnd)
        _wait_until(lambda: not api.is_iconic(hwnd), _RESTORE_WAIT_S, sleep, clock)

    # Steht ein modaler Dialog offen, ist das Hauptfenster gesperrt — dann
    # gehoert der Dialog nach vorn. Erst NACH dem Wiederherstellen fragen:
    # solange das Hauptfenster minimiert ist, sind seine Dialoge versteckt.
    target = hwnd
    popup = api.last_active_popup(hwnd)
    if popup and popup != hwnd and api.is_visible(popup):
        target = popup

    def in_front() -> bool:
        return api.foreground_window() == target

    api.set_foreground(target)
    if _wait_until(in_front, _FOREGROUND_WAIT_S, sleep, clock):
        return True
    api.force_foreground(target)
    if _wait_until(in_front, _FOREGROUND_WAIT_S, sleep, clock):
        return True
    api.flash(hwnd)
    return False


def _activate_bounded(hwnd: int, api) -> bool:
    """activate_window mit Zeitgrenze: die Win32-Aufrufe koennen an einem
    haengenden Fremdfenster blockieren — der zweite Start soll dann trotzdem
    enden (Daemon-Thread haelt den Prozess nicht auf)."""
    result: list[bool] = []

    def run():
        try:
            result.append(activate_window(hwnd, api))
        except Exception:  # noqa: BLE001 — Aktivieren ist Komfort, nie fatal
            _log.warning("Vorhandenes Fenster konnte nicht aktiviert werden", exc_info=True)

    worker = threading.Thread(target=run, name="musicautomate-activate", daemon=True)
    try:
        worker.start()
    except RuntimeError:  # kein Thread mehr zu bekommen
        _log.warning("Vorhandenes Fenster konnte nicht aktiviert werden", exc_info=True)
        return False
    worker.join(ACTIVATE_TIMEOUT_S)
    return bool(result and result[0])


def _translate(text: str) -> str:
    """Text in der Sprache aus der config.json. Nur LESEND: ein Config()-
    Objekt wuerde beim Laden migrieren/speichern und den Credential Manager
    anfassen — nichts fuer einen zweiten Prozess neben der laufenden App.
    core.i18n zieht PySide6 nach; das trifft nur den seltenen Hinweis-Pfad."""
    try:
        import json
        from musicautomate.core.config import CONFIG_FILE
        with open(CONFIG_FILE, encoding="utf-8") as fh:
            language = json.load(fh).get("language") or "de"
        if language == "de":
            return text
        from musicautomate.core import i18n
        i18n.set_language(language)
        return i18n.t(text)
    except Exception:  # noqa: BLE001 — im Zweifel der deutsche Originaltext
        return text


def _notify_busy(api) -> None:
    api.message_box("MusicAutomate", _translate(BUSY_MESSAGE))


# Die Sperre DIESES Prozesses (None: nicht erste Instanz bzw. keine Sperre).
_guard: InstanceGuard | None = None


# Warnung aus acquire_or_activate, die erst spaeter ins Log kann: vor run_app
# hat der Logger "musicautomate" noch keinen Handler (AppLogger entsteht erst
# dort) — unter pythonw ginge die Meldung sonst spurlos verloren.
_deferred_warning: str | None = None

# Ausgaenge von _wait_for_first_instance.
_ACTIVATED, _TOOK_OVER, _NO_WINDOW = "activated", "took_over", "no_window"


def acquire_or_activate(key: str | None = None, *, api=None, wait_s: float | None = None,
                        notify=None, sleep=time.sleep, clock=time.monotonic) -> bool:
    """True: dieser Prozess darf starten (er ist die einzige Instanz).
    False: es laeuft bereits eine — ihr Fenster wurde nach vorn geholt (oder
    der Hinweis gezeigt); der Aufrufer beendet sich.

    Idempotent, solange die Sperre gehalten wird. Wirft nie. Laesst sich die
    Sperre gar nicht erst anlegen, startet die App ohne sie (fail-open, die
    Warnung gibt log_deferred_warning() aus). Steht dagegen fest, dass schon
    eine Instanz laeuft, laesst kein spaeterer Fehler einen zweiten Start
    durch."""
    global _guard, _deferred_warning
    if _guard is not None and _guard.held:
        return True
    try:
        if api is None:
            api = _default_api()
        if api is None:  # nicht Windows
            return True
        guard = InstanceGuard(key or instance_key(), api)
        if guard.try_acquire():
            _guard = guard
            return True
    except Exception:  # noqa: BLE001 — fail-open
        _deferred_warning = ("Einzelinstanz-Sperre nicht verfuegbar, starte ohne:\n"
                             + traceback.format_exc())
        return True

    # Ab hier laeuft nachweislich eine andere Instanz.
    try:
        outcome = _wait_for_first_instance(guard, api, wait_s, sleep, clock)
    except Exception:  # noqa: BLE001 — trotzdem nicht doppelt starten
        _log.warning("Warten auf die laufende Instanz fehlgeschlagen", exc_info=True)
        outcome = _NO_WINDOW
    if outcome == _TOOK_OVER:
        _guard = guard
        return True
    if outcome == _NO_WINDOW:
        try:
            (notify or _notify_busy)(api)
        except Exception:  # noqa: BLE001
            _log.warning("Hinweis auf die laufende Instanz fehlgeschlagen", exc_info=True)
    return False


def _wait_for_first_instance(guard: InstanceGuard, api, wait_s, sleep, clock) -> str:
    """Zweiter Start: _ACTIVATED — das Fenster der ersten Instanz wurde nach
    vorn geholt; _TOOK_OVER — sie hat sich inzwischen beendet, `guard` haelt
    jetzt die Sperre; _NO_WINDOW — Wartezeit um, ohne dass eines von beidem
    eintrat (der Aufrufer zeigt den Hinweis)."""
    deadline = clock() + (WAIT_FOR_WINDOW_S if wait_s is None else wait_s)
    while True:
        hwnd = guard.find_window()
        if hwnd:
            _activate_bounded(hwnd, api)
            return _ACTIVATED
        if clock() >= deadline:
            return _NO_WINDOW
        sleep(POLL_INTERVAL_S)
        try:
            if guard.try_acquire():
                return _TOOK_OVER
        except OSError:
            # Ein fehlgeschlagener Versuch ist kein Grund, doppelt zu
            # starten: weiter warten, die Frist begrenzt die Schleife.
            _log.warning("Sperre konnte nicht geprueft werden", exc_info=True)


def log_deferred_warning() -> None:
    """Gibt eine gemerkte Warnung der Sperre aus (run_app, direkt nach
    AppLogger()). Einmalig: run_with_autoinstall kann run_app erneut rufen."""
    global _deferred_warning
    message, _deferred_warning = _deferred_warning, None
    if message:
        _log.warning(message)


def mark_main_window(hwnd: int) -> None:
    """Hauptfenster fuer einen zweiten Start auffindbar machen (run_app, vor
    dem ersten Anzeigen). No-op ohne gehaltene Sperre (Tests, Skripte)."""
    guard = _guard
    if guard is None:
        return
    try:
        guard.mark_window(int(hwnd))
    except Exception:  # noqa: BLE001
        _log.warning("Hauptfenster konnte nicht gekennzeichnet werden", exc_info=True)


def unmark_main_window() -> None:
    """Das Fenster schliesst sich (MainWindow.closeEvent): ein zweiter Start
    soll es nicht mehr nach vorn holen, sondern warten, bis diese Instanz
    beendet ist, und dann selbst starten."""
    guard = _guard
    if guard is None:
        return
    try:
        guard.unmark_window()
    except Exception:  # noqa: BLE001
        _log.warning("Fenster-Kennzeichnung konnte nicht entfernt werden", exc_info=True)


def release() -> None:
    """Sperre freigeben (app.main, sobald run_app zurueckkehrt). Idempotent."""
    global _guard
    guard, _guard = _guard, None
    if guard is None:
        return
    try:
        guard.release()
    except Exception:  # noqa: BLE001
        _log.warning("Einzelinstanz-Sperre konnte nicht freigegeben werden", exc_info=True)
