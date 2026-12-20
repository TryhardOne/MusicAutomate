"""Gemeinsamer App-Start fuer start.pyw und musicautomate/main.py.

Frueher hatten beide Entry-Points ihren eigenen, leicht abweichenden Startup-
Code (DPI/AppUserModelID/Icon/keyring) und drifteten auseinander — main.py hatte
z.B. den keyring-Pre-Install nicht, wodurch Secrets ohne installiertes keyring im
Klartext in der config.json landen konnten. Jetzt teilen sich beide diese Datei.

- configure_windows_process(): stdlib-only, MUSS vor der QApplication-Erstellung
  laufen (Encoding/AppUserModelID/Per-Monitor-DPI-Awareness V2).
- configure_window_relaunch(): Shell-Eigenschaften am Hauptfenster, aus denen
  Windows beim "An Taskleiste anheften" Befehl, Name und Icon der Verknuepfung
  baut — sonst heftet es pythonw.exe ohne Argumente mit Python-Icon an.
- refresh_shell_icon_if_changed(): nach einem neuen Logo (gleicher Dateiname,
  neuer Inhalt) die Windows-Shell einmal auffrischen — sie merkt sich Icons je
  Dateipfad, die Taskleiste zeigte sonst weiter das alte.
- main(): der Einstieg beider Entry-Points — Prozess konfigurieren,
  Einzelinstanz sichern (single_instance.py: ein zweiter Start holt das
  laufende Fenster nach vorn und endet), dann run_app unter
  run_with_autoinstall.
- run_app(): zieht die Drittanbieter-Imports erst zur Laufzeit, damit
  run_with_autoinstall ein fehlendes Paket nachinstallieren und run_app erneut
  aufrufen kann. Der eigentliche Start laeuft ueber gui/startup.py
  (StartupSequence): Splash mit Ladeanimation sofort, Hauptfenster erst, wenn
  es komplett gebaut ist.
"""

import hashlib
import logging
import os
import sys

from musicautomate import single_instance

APP_USER_MODEL_ID = "MusicAutomate.App"
APP_DISPLAY_NAME = "MusicAutomate"

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ICON_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "resources", "app_icon.ico",
)


def configure_windows_process() -> None:
    """Encoding + AppUserModelID + Per-Monitor-DPI-Awareness V2. Windows-only,
    stdlib-only, idempotent — vor der QApplication-Erstellung aufrufen."""
    if sys.platform != "win32":
        return

    # pythonw.exe hat keine Console; sys.stdout/stderr sind dort None — defensiv.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    # Explizite AppUserModelID, damit Windows die App von pythonw.exe
    # unterscheidet und das richtige Taskbar-Icon anzeigt.
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        return

    # Per-Monitor DPI-Awareness V2 (-4). Fallbacks fuer aeltere Windows.
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR
        except (AttributeError, OSError):
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass


def relaunch_command(executable: str | None = None,
                     project_root: str | None = None) -> str:
    """Befehlszeile, mit der Windows die App aus einem angehefteten Taskleisten-
    Eintrag neu startet: pythonw.exe (fensterlos) + start.pyw im Projektroot.

    Laeuft der Prozess unter python.exe (Konsole), wird auf das daneben liegende
    pythonw.exe umgestellt, sofern vorhanden — ein Klick auf das Taskleisten-
    Icon soll kein Konsolenfenster oeffnen."""
    exe = executable or sys.executable
    root = project_root or _PROJECT_ROOT
    exe_dir, exe_name = os.path.split(exe)
    if exe_name.lower() == "python.exe":
        windowed = os.path.join(exe_dir, "pythonw.exe")
        if os.path.isfile(windowed):
            exe = windowed
    return f'"{exe}" "{os.path.join(root, "start.pyw")}"'


def relaunch_icon_resource() -> str:
    """Icon der angehefteten Verknuepfung im Shell-Format 'pfad,index'."""
    return f"{_ICON_PATH},0"


# ---------------------------------------------------------------------------
# Neues Logo unter demselben Dateinamen (06.12.2026)
#
# Windows merkt sich Icons je Dateipfad (Icon-Cache der Shell). app_icon.ico
# bekam ein neues Bild, der Pfad blieb — der Fenstertitel zeigte das neue Logo
# (WM_SETICON aus der Datei), die Taskleiste weiter das alte (beobachtet
# unter Windows). Abhilfe nach der
# Dokumentation von SHChangeNotify: SHCNE_UPDATEITEM fuer die Datei und
# SHCNE_ASSOCCHANGED, auf das die Shell ihren Icon-Cache verwirft. Einmal je
# neuem Logo und Rechner; gemerkt wird ein Fingerabdruck des Icon-Inhalts.
# Nicht unter Windows erprobt: ein
# schon angehefteter Taskleisten-Eintrag kann laut Erfahrungsberichten trotzdem
# das alte Bild behalten, bis er neu angeheftet wird.
#
# Dazu Kopien des Icons ausserhalb des Projekts: eine von Hand angelegte
# Desktop-Verknuepfung kann ihr Icon aus %LOCALAPPDATA%\Icons\app_icon.ico
# nehmen (dieses Programm legt die Datei nicht an) — solange dort das alte Logo liegt,
# hilft kein Signal. update_stale_icon_copies ersetzt dort NUR Dateien, deren
# Inhalt genau ein frueheres Logo von MusicAutomate ist.
# ---------------------------------------------------------------------------

# Merkzettel neben der config.json (je Rechner, nicht im Sync-Ordner).
ICON_SEEN_NAME = "app_icon_seen.txt"

# shlobj_core.h
_SHCNE_UPDATEITEM = 0x00002000
_SHCNE_ASSOCCHANGED = 0x08000000
_SHCNF_IDLIST = 0x0000        # bei SHCNE_ASSOCCHANGED Pflicht
_SHCNF_PATHW = 0x0005
_SHCNF_FLUSHNOWAIT = 0x3000   # zustellen, ohne auf die Empfaenger zu warten


# Fruehere Logos (sha256 des Dateiinhalts, aus der Git-Historie von
# musicautomate/resources). Nur Dateien mit GENAU diesem Inhalt gelten als
# "unsere alte Kopie". Beim naechsten Logo-Wechsel die Summen des dann alten
# Logos hier nachtragen.
_OLD_ICON_SHA256 = {
    "app_icon.ico": frozenset({
        "9ba19e7cbd93c1184b1b24c0629375ecd59ab1c57de4be0b933f225399405893",   # 27.09.2026 bis 1.16
        "dbba29c82bb35d311889d16efaa50d592535c704f4761bb38121893aa0ee19e4",   # 29.03.2026
    }),
    "app_icon.png": frozenset({
        "f56ae102345a5a64bd0e102ef509480ae4dde9027aefd4ae0b4f7235f1ddecb2",
        "7acdcd7855ca161cf1f5d8a82d76feb36eec80936cf865f2f3306e36405d44a5",
    }),
    "app_icon_512.png": frozenset({
        "bdaa27c807560a683a27d204ce62bfb1793b692028dd193e13edd76e0d611af2",
    }),
}


def _shortcut_icon_dir() -> str:
    """Ordner mit Icon-Kopien fuer Verknuepfungen (%LOCALAPPDATA%\\Icons); ''
    wenn es LOCALAPPDATA nicht gibt."""
    base = os.environ.get("LOCALAPPDATA", "")
    return os.path.join(base, "Icons") if base else ""


def update_stale_icon_copies(directory: str | None = None,
                             source_dir: str | None = None) -> list[str]:
    """Ersetzt in directory (Vorgabe: _shortcut_icon_dir) die Dateien
    app_icon.ico / app_icon.png / app_icon_512.png durch das aktuelle Logo —
    aber nur, wenn ihr Inhalt genau ein frueheres Logo ist (_OLD_ICON_SHA256).
    Alles andere bleibt unberuehrt; es wird nichts angelegt und nichts
    geloescht. Gibt die Pfade der ersetzten Dateien zurueck."""
    directory = _shortcut_icon_dir() if directory is None else directory
    if not directory or not os.path.isdir(directory):
        return []
    source_dir = source_dir or os.path.dirname(_ICON_PATH)
    replaced = []
    for name, old_sums in _OLD_ICON_SHA256.items():
        target = os.path.join(directory, name)
        try:
            with open(target, "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() not in old_sums:
                    continue
            with open(os.path.join(source_dir, name), "rb") as f:
                data = f.read()
        except OSError:
            continue
        tmp = target + ".neu"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, target)
        except OSError:
            # z.B. Datei gerade gesperrt: alte Kopie bleibt, keine Reste.
            try:
                os.remove(tmp)
            except OSError:
                pass
            continue
        replaced.append(target)
    return replaced


def _on_windows() -> bool:
    """Eigene Frage statt sys.platform in den Funktionen darunter: Tests stellen
    sie um, ohne sys.platform fuer den ganzen Prozess zu verbiegen."""
    return sys.platform == "win32"


def icon_fingerprint(path: str | None = None) -> str:
    """Kurzer Fingerabdruck des Icon-INHALTS; '' wenn die Datei nicht lesbar ist."""
    try:
        with open(path or _ICON_PATH, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:16]
    except OSError:
        return ""


def notify_shell_icon_changed(*icon_paths: str) -> bool:
    """Sagt der Windows-Shell, dass diese Icon-Dateien einen neuen Inhalt haben
    (je Datei SHCNE_UPDATEITEM, danach einmal SHCNE_ASSOCCHANGED).
    Stdlib-only (ctypes), best effort — False statt Ausnahme."""
    if not _on_windows():
        return False
    try:
        import ctypes
        notify = ctypes.windll.shell32.SHChangeNotify
        notify.restype = None
        notify.argtypes = [ctypes.c_long, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
        for icon_path in icon_paths:
            notify(_SHCNE_UPDATEITEM, _SHCNF_PATHW, ctypes.c_wchar_p(icon_path), None)
        notify(_SHCNE_ASSOCCHANGED, _SHCNF_IDLIST | _SHCNF_FLUSHNOWAIT, None, None)
        return True
    except Exception:
        logging.getLogger(__name__).warning(
            "Icon-Cache der Shell konnte nicht aufgefrischt werden", exc_info=True)
        return False


def refresh_shell_icon_if_changed(icon_path: str | None = None,
                                  marker: str | None = None, notify=None) -> bool:
    """Frischt die Shell auf, wenn das Icon einen anderen Inhalt hat als beim
    letzten Mal auf diesem Rechner (auch beim allerersten Start mit dieser
    Funktion: da ist nichts gemerkt). Vorher werden alte Kopien des Logos fuer
    Verknuepfungen ersetzt (update_stale_icon_copies). True, wenn aufgefrischt
    wurde.

    marker: Merkzettel-Datei (Vorgabe: neben der config.json); notify:
    Ersatz fuer notify_shell_icon_changed (Tests). Scheitert das Auffrischen,
    wird nichts gemerkt — der naechste Start versucht es wieder."""
    if not _on_windows():
        return False
    path = icon_path or _ICON_PATH
    fingerprint = icon_fingerprint(path)
    if not fingerprint:
        return False
    if marker is None:
        from musicautomate.core import config as config_mod
        marker = os.path.join(str(config_mod.APP_DATA_DIR), ICON_SEEN_NAME)
    try:
        with open(marker, "r", encoding="utf-8") as f:
            seen = f.read().strip()
    except (OSError, ValueError):
        seen = ""
    if seen == fingerprint:
        return False
    copies = update_stale_icon_copies()
    if not (notify or notify_shell_icon_changed)(path, *copies):
        return False
    try:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "w", encoding="utf-8") as f:
            f.write(fingerprint)
    except OSError:
        pass  # dann eben beim naechsten Start noch einmal
    return True


def configure_window_relaunch(hwnd, command: str | None = None,
                              icon_resource: str | None = None,
                              display_name: str | None = None) -> bool:
    """Hinterlegt am Top-Level-Fenster die Shell-Eigenschaften, aus denen
    Windows beim "An Taskleiste anheften" die Verknuepfung baut
    (System.AppUserModel.ID / RelaunchCommand / RelaunchIconResource /
    RelaunchDisplayNameResource).

    Ohne sie heftet Windows das Prozess-Image an: pythonw.exe ohne Argumente
    und mit Python-Icon ("Python.lnk", 27.09.2026). Stdlib-only (ctypes), best
    effort — liefert False statt zu werfen. Vor dem ersten Anzeigen des
    Fensters aufrufen (winId() erzeugt das native Fenster)."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", wintypes.BYTE * 8)]

        class PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PROPVARIANT(ctypes.Structure):
            # vt + 3 reservierte WORDs, dann die Union (hier nur pwszVal);
            # auf die 24 Byte des x64-Layouts aufgefuellt.
            _fields_ = [("vt", wintypes.USHORT), ("wReserved1", wintypes.USHORT),
                        ("wReserved2", wintypes.USHORT), ("wReserved3", wintypes.USHORT),
                        ("pwszVal", ctypes.c_wchar_p), ("_pad", ctypes.c_void_p)]

        VT_LPWSTR = 31
        COINIT_APARTMENTTHREADED = 2
        S_OK, S_FALSE = 0, 1
        # IPropertyStore-vtable: 0-2 IUnknown, 3 GetCount, 4 GetAt, 5 GetValue,
        # 6 SetValue, 7 Commit.
        VTBL_RELEASE, VTBL_SET_VALUE, VTBL_COMMIT = 2, 6, 7

        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        ole32.CoInitializeEx.restype = ctypes.c_long  # roh, kein Raise
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CLSIDFromString.restype = ctypes.HRESULT
        ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(GUID)]
        shell32.SHGetPropertyStoreForWindow.restype = ctypes.HRESULT
        shell32.SHGetPropertyStoreForWindow.argtypes = [
            wintypes.HWND, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p),
        ]

        def guid(text: str) -> GUID:
            g = GUID()
            ole32.CLSIDFromString(text, ctypes.byref(g))
            return g

        iid_property_store = guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
        fmtid_app_user_model = guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}")
        # PROPERTYKEY-PIDs aus propkey.h (PKEY_AppUserModel_*).
        values = {
            5: APP_USER_MODEL_ID,                            # ID
            2: command or relaunch_command(),                # RelaunchCommand
            3: icon_resource or relaunch_icon_resource(),    # RelaunchIconResource
            4: display_name or APP_DISPLAY_NAME,             # RelaunchDisplayNameResource
        }

        # Qt hat COM auf dem GUI-Thread schon initialisiert (S_FALSE), im
        # Zweifel (Tests/Skripte) initialisieren wir selbst und balancieren.
        hr_init = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        try:
            store = ctypes.c_void_p()
            shell32.SHGetPropertyStoreForWindow(
                hwnd, ctypes.byref(iid_property_store), ctypes.byref(store))
            vtbl = ctypes.cast(
                ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            release = ctypes.WINFUNCTYPE(
                wintypes.ULONG, ctypes.c_void_p)(vtbl[VTBL_RELEASE])
            set_value = ctypes.WINFUNCTYPE(
                ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(PROPERTYKEY),
                ctypes.POINTER(PROPVARIANT))(vtbl[VTBL_SET_VALUE])
            commit = ctypes.WINFUNCTYPE(
                ctypes.HRESULT, ctypes.c_void_p)(vtbl[VTBL_COMMIT])
            try:
                for pid, text in values.items():
                    key = PROPERTYKEY(fmtid_app_user_model, pid)
                    pv = PROPVARIANT()
                    pv.vt = VT_LPWSTR
                    pv.pwszVal = text  # Store kopiert den String bei SetValue
                    set_value(store, ctypes.byref(key), ctypes.byref(pv))
                commit(store)
            finally:
                release(store)
        finally:
            if hr_init in (S_OK, S_FALSE):
                ole32.CoUninitialize()
        return True
    except Exception:
        logging.getLogger(__name__).warning(
            "Taskleisten-Relaunch-Eigenschaften konnten nicht gesetzt werden",
            exc_info=True,
        )
        return False


def run_app() -> None:
    """Baut QApplication + MainWindow und startet die Event-Loop.

    Drittanbieter-Imports bewusst hier (lazy), damit run_with_autoinstall
    fehlende Pakete nachziehen kann, BEVOR die Event-Loop laeuft."""
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QIcon, QColor, QPalette, QGuiApplication

    from musicautomate.gui.main_window import MainWindow
    from musicautomate.gui.styles import themed_stylesheet

    # keyring wird vom Secret-Store (Config -> Windows Credential Manager)
    # gebraucht. Hier importiert, damit run_with_autoinstall es bei Bedarf via
    # pip nachzieht, BEVOR die Settings-Page Secrets liest/schreibt — sonst
    # landeten Secrets ohne keyring im Klartext in der config.json.
    import keyring  # noqa: F401

    # PassThrough statt Round: bei 150 %/175 % wuerde Qt sonst auf 100 %/200 %
    # runden (inkonsistente Schrift/Padding). MUSS vor QApplication gesetzt sein.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    # Idempotent: run_with_autoinstall kann run_app bei einem spaeten ImportError
    # erneut aufrufen — dann nicht ein zweites QApplication(sys.argv) bauen.
    app = QApplication.instance() or QApplication(sys.argv)
    # Logger VOR dem ersten Config() (themed_stylesheet liest die Config):
    # sonst gingen die Vault-Warnungen der Secret-Migration an
    # logging.lastResort — unter pythonw ins Leere (Review 26.09.2026).
    from musicautomate.core.logger import AppLogger
    AppLogger()
    # Erst jetzt hat der Logger eine Datei: eine Warnung der Einzelinstanz-
    # Sperre (vor run_app entstanden) nachreichen.
    single_instance.log_deferred_warning()
    app.setStyle("Fusion")
    app.setStyleSheet(themed_stylesheet())
    # Beatport-Redesign: gebuendelte Fonts (resources/fonts) registrieren und
    # die Fallback-Kette Aeonik -> Geist -> Segoe UI als App-Font setzen.
    from musicautomate.gui.styles import load_bundled_fonts, ui_font
    load_bundled_fonts()
    app.setFont(ui_font(10))

    # Placeholder-Textfarbe ueber die Palette setzen — Qt-QSS kennt kein
    # ::placeholder-Pseudo-Element (war ein toter QSS-Block in styles.py).
    pal = app.palette()
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor("#5e5e5e"))
    app.setPalette(pal)

    if os.path.isfile(_ICON_PATH):
        app.setWindowIcon(QIcon(_ICON_PATH))

    # Sprache VOR dem Splash aus der Config (MainWindow setzt sie spaeter
    # erneut, idempotent) — sonst stuende die Statuszeile des Splash auf Deutsch.
    from musicautomate.core import i18n
    from musicautomate.core.config import Config
    i18n.set_language(Config().get("language", "de") or "de")

    # Erst anzeigen, wenn alles steht — aber nie sekundenlang nichts zeigen:
    # StartupSequence blendet sofort den animierten Splash ein, laedt die
    # schweren Module der Startseite im Thread vor, baut das Fenster und zeigt
    # es maximiert, sobald die Startseite synchron gebaut ist
    # (MainWindow.prepare_for_show). Bis 18.10.2026 kam die Startseite 50 ms
    # NACH dem ersten Paint — der Inhaltsbereich stand ~0,4 s (kalt: Sekunden)
    # leer da, dann sprang der Header hinein. Der Scan von music_dir laeuft
    # weiter im Worker-Thread; auf ihn wird nicht gewartet.
    from musicautomate.gui.startup import StartupSplash, make_startup_sequence

    def before_show(window):
        # VOR dem ersten Anzeigen: Befehl/Name/Icon fuer "An Taskleiste
        # anheften" am nativen Fenster hinterlegen (winId() erzeugt es).
        if sys.platform == "win32":
            hwnd = int(window.winId())
            configure_window_relaunch(hwnd)
            # Einzelinstanz: an diesem Fenster erkennt ein zweiter Start die
            # laufende App und holt sie nach vorn (no-op ohne Sperre).
            single_instance.mark_main_window(hwnd)

    splash = StartupSplash(_ICON_PATH if os.path.isfile(_ICON_PATH) else None)
    # Die Startseite ist das erste Modul der gespeicherten Reihenfolge
    # (core/module_order): ihre schweren Module werden waehrend des Splash
    # vorgeladen, die der uebrigen Seiten nach dem ersten Anzeigen im
    # Hintergrund aufgewaermt — sonst blockiert der erste Klick auf einen Tab
    # den GUI-Thread mit Importen (spotipy & Co.). make_startup_sequence
    # verdrahtet beides nach startup_plan().
    sequence = make_startup_sequence(splash, MainWindow, before_show=before_show)
    sequence.start()
    rc = app.exec()
    if sequence.error is not None:
        # Fehler beim Fensteraufbau (z.B. ImportError) wie frueher aus run_app
        # heraus werfen: run_with_autoinstall installiert nach und startet neu.
        raise sequence.error
    sys.exit(rc)


def main() -> None:
    """Gemeinsamer Einstieg fuer start.pyw und `python -m musicautomate.main`:
    Prozess konfigurieren, Einzelinstanz sichern, App starten.

    Laeuft MusicAutomate schon (gleiches Datenverzeichnis), holt
    single_instance dessen Fenster nach vorn und dieser Prozess endet — ohne
    Qt zu laden. Zeigt die laufende Instanz gerade kein Fenster (Start oder
    Beenden), wartet er bis zu WAIT_FOR_WINDOW_S darauf und zeigt sonst einen
    Hinweis. Die Sperre wird freigegeben, sobald
    run_app zurueckkehrt (auch per sys.exit oder Fehler): ein Prozess, der
    nach dem Schliessen des Fensters noch auf Threads wartet, blockiert so
    keinen neuen Start."""
    configure_windows_process()
    if not single_instance.acquire_or_activate():
        sys.exit(0)
    try:
        # Bootstrap (stdlib-only): faengt ImportErrors aus run_app ab,
        # installiert das fehlende Paket nach und ruft run_app erneut auf.
        from musicautomate.bootstrap import run_with_autoinstall
        run_with_autoinstall(run_app)
    finally:
        single_instance.release()
