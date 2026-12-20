"""Papierkorb-Loeschung (Shift+Entf in den Datei-Tabellen).

Nutzt Send2Trash — lazy importiert und ueber run_with_autoinstall nachgezogen,
unter Windows samt pywin32 (siehe _import_backend).
Der Aufruf kommt aus dem TrashDeleteWorker (BasePage._delete_rows_to_trash;
die GUI wartet solange in einer lokalen Event-Schleife — frueher lief er auf
dem GUI-Thread). Damit ein fehlschlagender pip-Install nicht pro selektierter
Datei erneut minutenlang laeuft (~8-20 s pip-Retry je Datei
bei unerreichbarem Index), wird das aufgeloeste Modul gecacht und ein
Fehlschlag gemerkt — der Rest des Batches schlaegt dann sofort fehl. Neuer
Versuch erst nach App-Neustart.
"""

import importlib
import sys

_send2trash = None       # aufgeloestes Modul (Cache)
_resolve_failed = False  # Install/Import fehlgeschlagen -> fail fast
# Module, die pythoncom.py nachlaedt und die erst pywin32.pth erreichbar macht.
_PYWIN32_INTERNALS = ("pywintypes", "_win32sysloader")


def _t(text: str) -> str:
    """core.i18n.t, erst beim Aufruf importiert (wie bisher fuer den
    Neustart-Hinweis): die Texte landen im Log als "Papierkorb-Fehler bei
    {name}: {err}"."""
    from musicautomate.core.i18n import t
    return t(text)


def _import_backend():
    """send2trash importieren — unter Windows NACH pythoncom (pywin32).

    send2trash waehlt sein Windows-Backend beim Import: mit pythoncom die
    IFileOperation-Variante (echtes Recyceln), ohne faengt es den ImportError
    selbst ab und nimmt still das Legacy-Backend. Der Bootstrap reagiert nur
    auf ImportErrors, die bei ihm ankommen — er sah das fehlende pywin32 also
    nie, und auf jedem neuen Rechner/Interpreter blieb nur der Guard unten
    mit der Bitte um 'pip install pywin32' (Vorfall 21.11.2026). Der
    vorgezogene Import laesst den ImportError durch: run_with_autoinstall
    installiert pywin32 (pythoncom -> pywin32) und versucht es erneut."""
    if sys.platform == "win32":
        importlib.import_module("pythoncom")
    return importlib.import_module("send2trash")


def send_to_trash(path, log=None) -> None:
    """Verschiebt eine Datei in den Papierkorb. Wirft bei Fehlern (Datei
    gesperrt, send2trash nicht installierbar, ...). log wird an den
    Autoinstall durchgereicht (Status im Log-Panel statt stderr, das unter
    pythonw None ist)."""
    global _send2trash, _resolve_failed
    if _send2trash is None:
        if _resolve_failed:
            raise RuntimeError(_t(
                "send2trash nicht verfuegbar (Installation fehlgeschlagen; "
                "App-Neustart versucht es erneut)"
            ))
        try:
            from musicautomate.bootstrap import run_with_autoinstall
            _send2trash = run_with_autoinstall(_import_backend, log=log)
        except ImportError as exc:
            _resolve_failed = True
            if sys.platform == "win32" and getattr(exc, "name", None) in _PYWIN32_INTERNALS:
                # pythoncom.py ist da, seine Unterbauten aber (noch) nicht auf
                # sys.path: pywin32 wurde eben installiert, pywin32.pth liess
                # sich im laufenden Prozess nicht einhaengen. Beim naechsten
                # Start liest Python die .pth-Datei selbst.
                raise RuntimeError(_t(
                    "pywin32 wurde installiert, wirkt aber erst nach einem "
                    "Neustart der App. Bitte MusicAutomate neu starten — bis "
                    "dahin wird nichts gelöscht."
                )) from exc
            raise
        except Exception:
            _resolve_failed = True
            raise
    # Fail-closed gegen das Legacy-Windows-Backend: ohne pywin32 nutzt
    # send2trash SHFileOperationW(FOF_ALLOWUNDO) — auf Volumes OHNE
    # Papierkorb (z. B. ein Netzlaufwerk) loescht das ENDGUELTIG und
    # meldet keinen Fehler. Nur die IFileOperation-Variante (pythoncom)
    # erzwingt echtes Recyceln (FOFX_RECYCLEONDELETE) und schlaegt sonst
    # fehl. Lieber gar nicht loeschen als still endgueltig.
    if sys.platform == "win32":
        impl = getattr(_send2trash.send2trash, "__module__", "")
        if impl.endswith(".win.legacy"):
            raise RuntimeError(_t(
                "send2trash nutzt das Legacy-Backend (pywin32 fehlt) — auf "
                "Netzlaufwerken wuerde das ENDGUELTIG loeschen statt in den "
                "Papierkorb. Bitte 'pip install pywin32' und App neu starten."
            ))
    _send2trash.send2trash(str(path))
