"""
Auto-Installer fuer externe Tools (ffmpeg, mp3gain, zotify, geckodriver).

Wird beim App-Start im Hintergrund-Thread aufgerufen. Pro Tool:
  1. Wenn schon vorhanden (Config-Pfad gueltig oder im PATH) -> nichts tun.
  2. Sonst: Download/Install, Datei nach %APPDATA%/MusicAutomate/tools/ ablegen.
  3. Gefundenen Pfad in Config persistieren.

Best-effort: Schlaegt ein einzelnes Tool fehl, wird der Fehler geloggt und
die anderen werden trotzdem versucht. Ohne Tool laufen die jeweiligen
Module mit der bekannten Fehlermeldung weiter — kein Crash.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from musicautomate.core.config import APP_DATA_DIR, Config, resolve_executable_path
from musicautomate.core.i18n import t


TOOLS_DIR = APP_DATA_DIR / "tools"

# Pinned Versions/URLs. Bewusst nicht "latest"-Aliase fuer mp3gain/geckodriver,
# damit eine Aenderung am Upstream-Release-Asset-Layout uns nicht ueberraschend
# die Auto-Install bricht.
_URLS = {
    "ffmpeg": (
        "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/"
        "ffmpeg-master-latest-win64-gpl.zip"
    ),
    "geckodriver": (
        "https://github.com/mozilla/geckodriver/releases/download/v0.36.0/"
        "geckodriver-v0.36.0-win64.zip"
    ),
    # MP3Gain 1.6.2 ("full") gibt's auf SourceForge nicht als ZIP — die einzige
    # Windows-ZIP unter /files/ ist die 1.3.4 Beta. Die enthaelt mp3gain.exe
    # gleichwertig (gleiche CLI), das reicht uns. Pfad ist URL-encoded:
    # "MP3Gain-Windows (Beta)" -> "MP3Gain-Windows%20%28Beta%29".
    "mp3gain": (
        "https://master.dl.sourceforge.net/project/mp3gain/"
        "MP3Gain-Windows%20%28Beta%29/1.3.4/mp3gain-win-1_3_4.zip"
    ),
}

# SHA256-Pins fuer die versionierten Assets. ffmpeg nutzt bewusst den
# "latest"-Alias von BtbN (alte Autobuilds werden dort geloescht, ein
# versionierter Pin wuerde nach Wochen 404en) — dafuer existiert kein
# stabiler Hash; https-Pflicht + Groessenlimit gelten trotzdem.
_SHA256 = {
    "geckodriver": "4c23d54681d431b42575a66c3c89202a40add3ef45e64b94acac620a89774ad2",
    "mp3gain": "16b65c7d99e1557f77cc20d21e3319d2fda154c6d6ac8ec6214dd52107620cdb",
}

# Zotify ist nicht auf PyPI — wir installieren von GitHub. pip kann
# GitHub-ZIPs direkt installieren — KEIN git im PATH notwendig.
# Quelle ist Googolplexed0/zotify: gegen diese Linie (>= 0.17, mit
# zotify/api.py) ist die App gebaut — die Patches in core/zotify_config.py,
# die Reihenfolge der Ausgaben in core/downloader.py und die Namen der Reste,
# die der Downloader aufraeumt. Bis 01.12.2026 stand hier
# DraftKinner/zotify 08d844f: das ist zotify 0.6.14 vom 01.09.2024 ohne
# api.py — ein frisch eingerichteter Rechner bekam damit ein zotify, zu dem
# die App nicht passt.
# Auf einen konkreten Commit gepinnt: der Branch-Head konnte sich sonst
# zwischen zwei App-Starts beliebig aendern und wurde unbeaufsichtigt in den
# laufenden Interpreter installiert (Audit 2026-08-31). Der Commit ist
# "version bump v0.17.3" vom 26.04.2026 — die Version, die am PC laeuft und
# gegen die der Downloader verifiziert ist. Zum Aktualisieren: neuen SHA von
# https://github.com/Googolplexed0/zotify/commits/main eintragen und die
# Patches in core/zotify_config.py gegen die neue api.py pruefen.
ZOTIFY_PINNED_VERSION = "0.17.3"
_ZOTIFY_PIP_SOURCE = (
    "https://github.com/Googolplexed0/zotify/archive/"
    "211647da0fc446f2309cb01e9bcddce1fd6ee992.zip"
)

_USER_AGENT = "MusicAutomate-Bootstrap/1.0"

# Obergrenze fuer Tool-Downloads (ffmpeg-Build ~120 MB ist das groesste).
_MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024


def _download(url: str, log, sha256: str | None = None) -> bytes:
    """Laedt eine URL und gibt die Bytes zurueck. Folgt Redirects (urllib
    default), erzwingt aber https auch fuer das Redirect-Ziel, deckelt die
    Groesse und verifiziert optional einen SHA256-Pin — die Binaries werden
    anschliessend ausgefuehrt (Audit 2026-08-31)."""
    if not url.lower().startswith("https://"):
        raise ValueError(t("Nur https-Downloads erlaubt: {url}").format(url=url))
    log(t("Lade: {url}").format(url=url))
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        final_url = resp.geturl()
        if not final_url.lower().startswith("https://"):
            raise ValueError(t("Redirect auf nicht-https abgelehnt: {url}").format(url=final_url))
        chunks = []
        total = 0
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_DOWNLOAD_BYTES:
                raise ValueError(t("Download ueberschreitet das Limit ({n} Bytes): {url}").format(
                    n=_MAX_DOWNLOAD_BYTES, url=url))
            chunks.append(chunk)
        data = b"".join(chunks)
    if sha256:
        actual = hashlib.sha256(data).hexdigest()
        if actual != sha256.lower():
            raise ValueError(t("SHA256-Mismatch fuer {url}: erwartet {expected}, erhalten {actual}").format(
                url=url, expected=sha256, actual=actual))
    log(t("  -> {kb} KB heruntergeladen").format(kb=len(data) // 1024))
    return data


def _extract_exe_from_zip(zip_bytes: bytes, exe_name: str, dest_dir: Path, log) -> Path | None:
    """Sucht eine bestimmte .exe in einem ZIP-Stream und entpackt sie nach
    dest_dir/<exe_name>.

    Returns: Pfad zur entpackten Datei, oder None wenn nicht im ZIP.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / exe_name

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        candidates = [n for n in zf.namelist() if n.lower().endswith("/" + exe_name.lower())
                       or n.lower() == exe_name.lower()]
        if not candidates:
            log(t("  WARNUNG: '{exe}' nicht im ZIP gefunden").format(exe=exe_name))
            return None
        # Kuerzester Pfad gewinnt — vermeidet versehentliches Picken eines
        # Test-/Hilfsfiles wenn das ZIP mehrere ffmpeg.exe's haette.
        candidates.sort(key=len)
        member = candidates[0]
        with zf.open(member) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
    log(t("  Entpackt: {path}").format(path=target))
    return target


def _persist_path(key: str, path: Path | str, log) -> None:
    """Schreibt einen Tool-Pfad in die Config."""
    cfg = Config()
    cfg[key] = str(path)
    cfg.save()
    log(t("  Config-Eintrag '{key}' gesetzt -> {path}").format(key=key, path=path))


# ----------------------------------------------------------------------
# Tool-spezifische Installer
# ----------------------------------------------------------------------

def ensure_ffmpeg(log) -> str | None:
    """ffmpeg.exe sicherstellen. Returns absoluter Pfad oder None bei Fehler."""
    existing = resolve_executable_path("ffmpeg_path")
    if existing:
        return existing
    log(t("ffmpeg fehlt — installiere automatisch …"))
    try:
        data = _download(_URLS["ffmpeg"], log)
        target = _extract_exe_from_zip(data, "ffmpeg.exe", TOOLS_DIR / "ffmpeg", log)
        if target:
            _persist_path("ffmpeg_path", target, log)
            return str(target)
    except Exception as e:
        log(t("ffmpeg-Install fehlgeschlagen: {err}").format(err=e))
    return None


def ensure_geckodriver(log) -> str | None:
    existing = resolve_executable_path("geckodriver_path")
    if existing:
        return existing
    log(t("geckodriver fehlt — installiere automatisch …"))
    try:
        data = _download(_URLS["geckodriver"], log, sha256=_SHA256["geckodriver"])
        target = _extract_exe_from_zip(data, "geckodriver.exe", TOOLS_DIR / "geckodriver", log)
        if target:
            _persist_path("geckodriver_path", target, log)
            return str(target)
    except Exception as e:
        log(t("geckodriver-Install fehlgeschlagen: {err}").format(err=e))
    return None


def ensure_mp3gain(log) -> str | None:
    existing = resolve_executable_path("mp3gain_path")
    if existing:
        return existing
    log(t("mp3gain fehlt — installiere automatisch …"))
    try:
        data = _download(_URLS["mp3gain"], log, sha256=_SHA256["mp3gain"])
        target = _extract_exe_from_zip(data, "mp3gain.exe", TOOLS_DIR / "mp3gain", log)
        if target:
            _persist_path("mp3gain_path", target, log)
            return str(target)
        log(t("Hinweis: Auto-Install fehlgeschlagen. Lade mp3gain manuell von https://mp3gain.sourceforge.net/ und setze den Pfad in den Settings."))
    except Exception as e:
        log(t("mp3gain-Install fehlgeschlagen: {err}").format(err=e))
        log(t("Hinweis: Lade mp3gain manuell von https://mp3gain.sourceforge.net/ und setze den Pfad in den Settings."))
    return None


def ensure_zotify(log) -> str | None:
    """zotify per pip vom GitHub-Fork installieren (kein git noetig — pip
    laedt das ZIP-Archive direkt).
    """
    existing = resolve_executable_path("zotify_path")
    if existing:
        return existing
    log(t("zotify fehlt — installiere via pip aus {url} …").format(url=_ZOTIFY_PIP_SOURCE))
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    # --user scheitert INNERHALB eines venv ("User site-packages are not visible
    # in this virtualenv") und liess zotify dort nie installieren. Nur ausserhalb
    # eines venv nutzen; im venv (oder generell) in den aktiven Interpreter
    # installieren — konsistent mit bootstrap._pip_install.
    in_venv = sys.prefix != sys.base_prefix
    user_flag = [] if in_venv else ["--user"]
    cmd = [sys.executable, "-m", "pip", "install", *user_flag, "--upgrade",
           "--disable-pip-version-check", _ZOTIFY_PIP_SOURCE]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=600,  # GitHub-ZIP + deps koennen einige Minuten dauern
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        log(t("zotify-Install: pip-Timeout (10 Minuten) — Abbruch"))
        return None
    except FileNotFoundError as e:
        log(t("zotify-Install: pip nicht aufrufbar: {err}").format(err=e))
        return None

    if proc.returncode != 0:
        # Letzte 15 Zeilen vom pip-stderr loggen, damit der User die Ursache sieht
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        for line in err[-15:]:
            log(t("  pip: {line}").format(line=line))
        log(t("zotify-Install: pip-Exit != 0 — Abbruch"))
        return None

    log(t("  pip-Install erfolgreich, ermittle zotify-Pfad …"))
    found = resolve_executable_path("zotify_path")
    if found:
        log(t("  zotify gefunden: {path}").format(path=found))
        return found
    log(t("zotify-Install lief durch, aber Executable nicht auffindbar. Pruefe %APPDATA%\\Python\\Scripts oder setze den Pfad manuell."))
    return None


# ----------------------------------------------------------------------
# Public entry point
# ----------------------------------------------------------------------

def ensure_all_tools(log=lambda _msg: None) -> dict[str, str | None]:
    """Sicherstellt alle vier Tools. Returns Dict mit den finalen Pfaden
    (oder None pro Tool das nicht installiert werden konnte)."""
    log("=" * 60)
    log(t("Tool-Bootstrap: pruefe ffmpeg, mp3gain, zotify, geckodriver …"))
    log("=" * 60)
    results = {
        "ffmpeg_path": ensure_ffmpeg(log),
        "mp3gain_path": ensure_mp3gain(log),
        "zotify_path": ensure_zotify(log),
        "geckodriver_path": ensure_geckodriver(log),
    }
    log("-" * 60)
    for key, path in results.items():
        status = t("OK") if path else t("FEHLT")
        log(f"  {key:20s} {status}  {path or ''}")
    log("=" * 60)
    return results
