"""
Bootstrap: Faengt ImportError ab und installiert das fehlende Paket on-the-fly
via `pip install`, dann Retry. Idee: wir muessen weder eine requirements.txt
parsen noch proaktiv pruefen — wenn Python beim Import meckert, reagieren wir.
Das matched dem klassischen Workflow:

    ImportError: No module named 'spotipy'
    -> pip install spotipy
    -> retry

Wird sowohl beim App-Start (app.main umwickelt run_app) als auch in den
QThread-Workern (gui/widgets/workers.py) genutzt — letzteres ist wichtig,
weil Drittanbieter-Imports erst beim Klick auf "Start" einer Feature-Seite
gezogen werden, also lange nachdem main() durchgelaufen ist.

Nutzt nur Python-stdlib, damit der Bootstrap selbst keine Abhaengigkeiten
hat.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import site
import subprocess
import sys
from typing import Callable, TypeVar

T = TypeVar("T")


# Wenige Pakete heissen auf PyPI anders als ihr Top-Level-Modul. Wenn der
# ImportError "No module named 'X'" sagt, mappen wir X auf den korrekten
# pip-Namen. Eintraege nur fuer wirklich genutzte Drittanbieter.
_MODULE_TO_PIP_NAME: dict[str, str] = {
    "bs4": "beautifulsoup4",
    "PIL": "pillow",
    "yaml": "pyyaml",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "cv2": "opencv-python",
    "google.protobuf": "protobuf",
    "OpenSSL": "pyOpenSSL",
    "Crypto": "pycryptodome",
    # pywin32: send2trash braucht es fuer echtes Recyceln (core/trash.py).
    # send2trash faengt den ImportError selbst ab und faellt still auf das
    # Legacy-Backend zurueck — darum importiert trash.py pythoncom vorab.
    "pythoncom": "pywin32",
}

# Sicherheitsnetz gegen Endlos-Schleifen falls pip einen Erfolg meldet,
# das Paket aber trotzdem nicht importierbar ist.
_MAX_INSTALL_ATTEMPTS = 8

# Allowlist der Module, die der Bootstrap unbeaufsichtigt installieren darf.
# Frueher wanderte JEDER Modulname aus der ImportError-Meldung 1:1 als
# PyPI-Paketname in pip install — ein Typo im Import (oder ein bewusst
# gleichnamig registriertes Fremdpaket) haette beliebigen Code in den
# laufenden Interpreter gezogen (Audit 2026-08-31). Neue echte Dependency
# -> hier eintragen.
_ALLOWED_MODULES: set[str] = set(_MODULE_TO_PIP_NAME) | {
    "spotipy", "rapidfuzz", "mutagen", "selenium", "requests",
    "PySide6", "keyring", "send2trash", "urllib3", "certifi",
    # Websuche (shops/hypeddit.py, shops/bandcamp.py); bringt lxml und primp
    # selbst mit. Fehlte bis zum Audit 04.12.2026 (WS-02); der Test
    # tests/test_audit_websuche_ws02_allowlist.py haelt Liste und Importe
    # zusammen.
    "ddgs",
}


def _resolve_pip_name(module_name: str) -> str:
    """Wandelt einen Top-Level-Modulnamen in den PyPI-Paketnamen um.

    Bei verschachtelten Modulen wird zuerst das Top-Level probiert
    (`google.protobuf` -> `google.protobuf`), dann die erste Komponente
    (`google`).
    """
    if module_name in _MODULE_TO_PIP_NAME:
        return _MODULE_TO_PIP_NAME[module_name]
    top = module_name.split(".", 1)[0]
    return _MODULE_TO_PIP_NAME.get(top, top)


def _pip_install(pip_name: str) -> bool:
    """`pip install <pip_name>` ausfuehren. Returns True bei Exit 0."""
    cmd = [
        sys.executable, "-m", "pip", "install",
        "--disable-pip-version-check",
        pip_name,
    ]
    creationflags = 0
    if sys.platform == "win32":
        # Unter pythonw.exe wuerde sonst fuer pip ein cmd-Fenster aufflackern.
        # Mit Konsole (python.exe) sieht der User den pip-Output trotzdem,
        # weil wir stdout/stderr nicht umleiten.
        creationflags = subprocess.CREATE_NO_WINDOW

    try:
        # timeout: der Aufruf sitzt im Startpfad — unter pythonw.exe (keine
        # Konsole, kein Fenster) hing die App sonst unsichtbar, wenn der
        # Paket-Index nicht erreichbar war (Audit 2026-08-31).
        proc = subprocess.run(cmd, creationflags=creationflags, timeout=600)
    except FileNotFoundError:
        return False
    except subprocess.TimeoutExpired:
        return False
    return proc.returncode == 0


def _site_dirs() -> list[str]:
    """site-packages-Verzeichnisse dieses Interpreters (inkl. User-Site, wenn
    sie aktiv ist — in einer venv ohne System-Pakete ist sie es nicht)."""
    dirs: list[str] = []
    try:
        dirs.extend(site.getsitepackages())
    except Exception:
        pass
    try:
        if site.ENABLE_USER_SITE:
            dirs.append(site.getusersitepackages())
    except Exception:
        pass
    return [d for d in dirs if d and os.path.isdir(d)]


def _pth_files() -> set[tuple[str, str]]:
    """Alle (Verzeichnis, Dateiname) der .pth-Dateien in den site-Verzeichnissen."""
    found: set[tuple[str, str]] = set()
    for sitedir in _site_dirs():
        try:
            names = os.listdir(sitedir)
        except OSError:
            continue
        found.update((sitedir, name) for name in names if name.endswith(".pth"))
    return found


def _activate_new_pth_files(before: set[tuple[str, str]]) -> None:
    """.pth-Dateien, die ein pip-Lauf NEU angelegt hat, sofort wirksam machen.

    Python liest .pth-Dateien nur beim Interpreter-Start. Ein frisch
    installiertes Paket, das seine Module erst darueber auf sys.path bringt,
    bleibt im laufenden Prozess sonst unsichtbar — so pywin32: pywin32.pth
    haengt win32/, win32/lib/ und (per pywin32_bootstrap) die DLL-Suche ein;
    ohne das scheitert `import pythoncom` direkt nach der Installation an
    "No module named 'pywintypes'" und der Retry laeuft ins Leere
    (21.11.2026). Nur NEUE Dateien: bereits beim Start verarbeitete nicht
    noch einmal ausfuehren (ihre import-Zeilen liefen sonst doppelt).

    Ein site-Verzeichnis, das noch gar nicht auf sys.path steht — die
    User-Site auf einem frischen Rechner: Python fuer alle Benutzer
    installiert, pip weicht auf --user aus und legt sie erst an (oder sie
    entstand, waehrend die App schon lief) —, wird als Ganzes eingehaengt:
    site.addsitedir nimmt das Verzeichnis auf UND verarbeitet seine
    .pth-Dateien. Sonst blieben pythoncom.py und pywin32_system32 unsichtbar."""
    on_path = set()
    for entry in sys.path:
        try:
            on_path.add(os.path.normcase(os.path.abspath(entry)))
        except (OSError, ValueError, TypeError):
            pass
    fresh_dirs: set[str] = set()
    for sitedir in _site_dirs():
        if os.path.normcase(os.path.abspath(sitedir)) in on_path:
            continue
        fresh_dirs.add(sitedir)
        try:
            site.addsitedir(sitedir)
        except Exception:
            pass
    for sitedir, name in sorted(_pth_files() - before):
        if sitedir in fresh_dirs:
            continue  # schon von addsitedir verarbeitet
        try:
            site.addpackage(sitedir, name, None)
        except Exception:
            # Dann wirkt die Datei eben erst nach dem naechsten App-Start.
            pass


def _extract_missing_module(err: ImportError) -> str | None:
    """Versucht den fehlenden Modul-Namen aus einem ImportError zu lesen."""
    # Python >=3.3 setzt err.name fuer "No module named 'X'"
    name = getattr(err, "name", None)
    if name:
        return name
    # Fallback: Fehlermeldung parsen ("No module named 'X'")
    msg = str(err)
    marker = "No module named "
    if marker in msg:
        rest = msg.split(marker, 1)[1].strip()
        return rest.strip("'\"")
    return None


def _emit(msg: str, log: Callable[[str], None] | None) -> None:
    """Bootstrap-Statusmeldung sowohl an stderr als auch an einen optionalen
    Log-Callback (z.B. Worker-Log → GUI-Log-Panel) ausgeben. stderr kann
    unter pythonw.exe None sein — defensiver Check."""
    if sys.stderr is not None:
        try:
            print(msg, file=sys.stderr)
        except Exception:
            pass
    if log is not None:
        try:
            log(msg)
        except Exception:
            pass


def run_with_autoinstall(
    fn: Callable[[], T],
    log: Callable[[str], None] | None = None,
) -> T:
    """Ruft fn() auf und installiert fehlende Pakete on-the-fly.

    Bei ImportError wird das fehlende Top-Level-Modul ermittelt, das
    passende PyPI-Paket per pip nachinstalliert und fn() neu aufgerufen.
    Eigene Module (musicautomate.*) sind ausgeschlossen — die deuten auf
    einen echten Bug hin und werden weitergeworfen.

    Args:
        fn: Aufzurufende Funktion. Ihr Rueckgabewert wird durchgereicht.
        log: Optionaler Log-Callback. Wenn gesetzt, werden Bootstrap-Status-
            meldungen auch an den Callback geschickt — gedacht fuer Worker,
            damit der User die "installiere xxx ..."-Meldung im GUI-Log sieht.

    Returns:
        Was fn() zurueckgibt.

    Raises:
        ImportError: Wenn pip selbst fehlschlaegt oder der Import nach
            mehreren Install-Versuchen weiter scheitert. Aufrufer (Worker
            via try/except, oder start.pyw via Process-Exit) entscheidet
            wie damit umgegangen wird.
    """
    attempts: dict[str, int] = {}

    while True:
        try:
            return fn()
        except ImportError as e:
            mod = _extract_missing_module(e)
            if not mod:
                # Konnten den Modulnamen nicht parsen -> rauswerfen.
                raise
            if mod.split(".", 1)[0] == "musicautomate":
                # Unser eigener Code — pip wuerde nicht helfen.
                raise

            # "cannot import name X from Y" setzt err.name auf Y, obwohl Y
            # installiert ist (API-Drift/veraltete Version) — pip wuerde bis
            # zum Loop-Schutz sinnlos laufen. Nur installieren, wenn das
            # Modul wirklich fehlt (Audit 2026-08-31).
            try:
                spec = importlib.util.find_spec(mod)
            except Exception:
                spec = None
            if spec is not None:
                raise

            # i18n-Import lazy hier (auf Modulebene wuerden wir die PySide6-
            # Dependency in einen stdlib-only-Bootstrap reinziehen). Fallback
            # auf die deutsche Original-Meldung wenn i18n nicht ladbar ist —
            # die Bootstrap-Maschine soll immer funktionieren.
            try:
                from musicautomate.core.i18n import t as _t
            except Exception:
                _t = lambda s: s

            top = mod.split(".", 1)[0]
            if mod not in _ALLOWED_MODULES and top not in _ALLOWED_MODULES:
                _emit(
                    _t("[bootstrap] Modul '{mod}' ist nicht in der Autoinstall-"
                       "Allowlist — bitte manuell pruefen/installieren.").format(mod=mod),
                    log,
                )
                raise

            attempts[mod] = attempts.get(mod, 0) + 1
            if attempts[mod] > _MAX_INSTALL_ATTEMPTS:
                # Loop-Schutz: pip hat das Paket scheinbar installiert, aber
                # der Import schlaegt weiter fehl. Eigentliche Ursache nicht
                # auflösbar -> abbrechen statt endlos zu drehen.
                raise

            pip_name = _resolve_pip_name(mod)
            _emit(
                _t("[bootstrap] fehlendes Modul '{mod}' erkannt, installiere '{pip_name}' via pip ...").format(
                    mod=mod, pip_name=pip_name,
                ),
                log,
            )

            pth_before = _pth_files()
            if not _pip_install(pip_name):
                # pip selbst gescheitert. Re-raise statt sys.exit, damit
                # ein Worker-Aufrufer es als normalen Fehler an die GUI
                # melden kann; ein start.pyw-Aufrufer crasht den Prozess
                # mit Traceback, was im pythonw-Kontext akzeptabel ist.
                _emit(
                    _t("[bootstrap] 'pip install {pip_name}' fehlgeschlagen. Bitte manuell ausfuehren:\n  {python} -m pip install {pip_name}").format(
                        pip_name=pip_name, python=sys.executable,
                    ),
                    log,
                )
                raise

            # Cache invalidieren damit der naechste Import-Versuch das
            # frisch installierte Paket findet — und .pth-Dateien, die das
            # Paket mitgebracht hat, ohne Neustart wirksam machen.
            importlib.invalidate_caches()
            _activate_new_pth_files(pth_before)
