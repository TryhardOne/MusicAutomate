"""Bruecke zu autocue (Auto-Cue): startet autocue als Kindprozess und liest
sein Ergebnisdokument (Vertrag "autocue-ma/1", 11/2026).

autocue (eigenes Projekt; mitgeliefert unter <repo>/autocue, auf dem Rechner
des Besitzers auch der Altordner LEGACY_AUTOCUE_DIR aus der Besitzerdatei)
setzt Serato-Hot-Cues in MP3s der Library und ist der EINZIGE Tag-Schreiber
dafuer. Alles, was MusicAutomate mit autocue tut, laeuft ueber dieses Modul.
Bindend ist der Vertrag autocue/docs/contract_autocue_ma.md.

Aufruf (Vertrag "Calling autocue"):
* ``<python> -P -m autocue <befehl> <optionen>``, Arbeitsordner = autocue-
  Ordner. python = sys.executable, pythonw.exe auf python.exe gemappt (damit
  die stdout-Pipe sicher ankommt) — NIE Config python_path (kann
  veraltet sein).
* Umgebung = die eigene plus PYTHONPATH=<autocue-Ordner>[;alter Wert],
  PYTHONIOENCODING=utf-8, PYTHONUNBUFFERED=1 und PYTHONDONTWRITEBYTECODE=1
  (MusicAutomate schreibt nie in den autocue-Ordner, auch kein __pycache__).
  AUTOCUE_LIBRARY, CUDA_VISIBLE_DEVICES und AUTOCUE_THREADS setzt
  MusicAutomate NICHT: autocue nimmt seine eigene Library und setzt mit
  ``--cpu`` (nur ``vorschlag`` laedt das Modell) selbst CUDA_VISIBLE_DEVICES=-1
  und AUTOCUE_THREADS=4. Ein geerbter LEERER Wert dieser beiden wird
  entfernt — der leere String laesst autocues Modell-Laden abstuerzen.
* Dateien gehen als JSON-Zeilen-Liste hinein (``--dateiliste``), nie als
  Argumente (32.767-Zeichen-Grenze der Kommandozeile).
* Das Ergebnis ist das Dokument in ``--ergebnis`` (autocue schreibt es bei
  JEDEM Ende atomar); es geht dem Exit-Code vor. ``--json`` gibt
  MusicAutomate nicht. Fehlt das Dokument bei Exit 2, kennt autocue den
  Befehl (noch) nicht: Grund ``nicht_verfuegbar`` (lernstand/lernen gibt es
  noch nicht — das ist kein Fehler, die Oberflaeche laesst den Teil weg).
* Fortschritt kommt als JSON-Zeilen ``{"event": ...}`` auf stderr; stderr und
  stdout laufen hier in EINER Pipe zusammen. Alle anderen Zeilen sind
  deutscher Klartext und landen nur im Rest (``tail``, letzte 40) fuer
  Fehlermeldungen.
* Stoppen: ``--stopdatei`` (nur vorschlag und zurueck) — autocue haelt
  zwischen zwei Tracks an (Grund ``stopdatei``). Antwortet es nicht innerhalb
  von STOP_GRACE_S, wird der Prozessbaum beendet (kill_tree, taskkill /T /F).
  Befehle ohne Stoppdatei (status, lernstand) werden beim Abbruch sofort
  beendet: sie schreiben keine Musikdateien.
* Nie ``--trotz-serato``, ``--ersetzen`` oder ``--erneut``: run() lehnt sie
  (und Abkuerzungen davon) ab, bevor ein Prozess startet.
* ``status --mit-ledger`` (status(with_ledger=True), Modul Auto-Cue): nach
  den gelisteten Dateien fuehrt autocue auch jeden Track mit Auto-Cues aus
  seinem Ledger auf; jeder Eintrag traegt dann "source" ("liste" | "ledger",
  SOURCE_LISTE / SOURCE_LEDGER) und "runs" nennt ALLE Schreiblaeufe. Ein
  aelteres autocue kennt die Option nicht: argparse-Fehler, Exit 2 ohne
  Dokument -> Grund ``nicht_verfuegbar`` wie ein unbekannter Befehl. Den
  einmaligen Rueckfall ohne die Option macht der Aufrufer (AutoCueService),
  nicht die Bruecke.

Arbeitsdateien (Dateiliste, Ergebnis, Stoppdatei) liegen im work_dir des
Aufrufers (MusicAutomate: APP_DATA_DIR/autocue, siehe default_work_dir) und
werden nach dem Lesen geloescht; liegengebliebene ``ac-*``-Dateien aelter als
ein Tag raeumt der naechste Lauf weg. Ein work_dir im autocue-Ordner wird
abgelehnt.

Gruende (BridgeResult.reason): die des Dokuments (Vertrag: ok, abgebrochen,
stopdatei, ausgabe_geschlossen, fehler, aufruffehler, serato_laeuft,
kein_modell, sperre_belegt, ledger_fehler, maschine_nicht_freigegeben; bei
lernen auch nicht_faellig, gpu_belegt, laeuft_schon; seit 04.12.2026 mit Exit
8 voraussetzung_fehlt, nicht_unterstuetzt, library_fehlt, library_ungeeignet,
fremd_beschrieben) und die eigenen der Bruecke: deaktiviert, ordner_fehlt,
kein_python
(Vorpruefung bzw. Start gescheitert), nicht_verfuegbar, fehler (kein oder
kaputtes Dokument), version (fremdes Schema), abgebrochen (Abbruch ohne
Dokument), zeitlimit, aufruffehler (unzulaessige Argumente, nichts
gestartet). Ein Dokument mit abgebrochen/stopdatei OHNE Abbruch von hier
(autocue schreibt "abgebrochen" fuer jede unerwartete Ausnahme) wird zu
fehler (bzw. zeitlimit) — Dokument und Meldung bleiben erhalten.

Zeitlimits: status STATUS_TIMEOUT_S, Setzen write_timeout_s(n), Entfernen
UNDO_TIMEOUT_S, lernstand/lernen LEARNING_TIMEOUT_S. Wirkt kill_tree nicht
(Prozess bleibt haengen), bleibt die Stoppdatei liegen.

Kein UI-Text: das Modul ist Qt-frei (nur Standardbibliothek) und importiert
weder i18n noch config auf Modulebene (config._load ruft current_host lazy).
Die Oberflaeche uebersetzt anhand von ``reason``; ``error`` ist ein
technisches Detail fuers Log (rot: "Auto-Cue-Fehler: ..."): autocues eigene
deutsche Meldung, wie sie kommt, bzw. ein Text dieser Bruecke — der laeuft
ueber _tr (core.i18n.t, erst beim Aufruf importiert), damit das englische
Log nicht halb deutsch ist.
Aufruf nur aus Worker-Threads: run() blockiert, bis autocue fertig ist.
"""

from __future__ import annotations

import importlib.util
import json
import ntpath
import os
import queue
import re
import subprocess
import sys
import threading
import time
import unicodedata
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from itertools import count
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

SCHEMA = "autocue-ma/1"
# Mitgeliefertes autocue (<repo>/autocue, Paket <repo>/autocue/autocue): gilt
# bei leerem autocue_dir. abspath+normpath, NIE resolve() — das loest unter
# Windows Laufwerke/Verknuepfungen auf, dann passten Vergleiche mit dem
# eingestellten Wert (_is_within) und die Anzeige nicht mehr.
BUNDLED_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "autocue"))

# Besitzerdatei (20.12.2026): Rechnername und Altordner des Besitzers stehen
# NICHT im Repo, sondern in <repo>/besitzer.lokal.json (nicht verfolgt, siehe
# .gitignore; Vorlage besitzer.beispiel.json). Der Repo-Ordner bringt sie auf
# die Rechner des Besitzers; Fremde haben sie nie. autocue/autocue/paths.py
# liest dieselbe Datei nach denselben Regeln (gemeinsame Fallsammlung
# autocue/tests/owner_file_cases.json). Ohne gueltige Datei sind
# AUTOCUE_HOST und LEGACY_AUTOCUE_DIR None: kein Rechner ist der des
# Besitzers, und ein Altordner wird nur nach seiner namensfreien Form erkannt
# (_looks_like_old_default) — lieber aus als falsch.
OWNER_FILE_NAME = "besitzer.lokal.json"
# Tests: Pfad einer Ersatzdatei (gilt NUR im Testmodus); "off" schaltet ueberall
# ab (Abschalten gibt nie Rechte). Ausserhalb des Testmodus zaehlt ein Pfad nie.
OWNER_FILE_ENV = "AUTOCUE_OWNER_FILE"
OWNER_SCHEMA = "musicautomate-besitzer/1"
OWNER_KEYS = ("schema", "AUTOCUE_HOST", "LEGACY_AUTOCUE_DIR", "ALLOWED_MACHINES", "LEGACY_ROOT",
              "DEFAULT_LIBRARY_ROOT", "OWNER_EXCLUDED_FOLDERS")
OWNER_MAX_BYTES = 64 * 1024
OWNER_DA, OWNER_FEHLT, OWNER_KAPUTT = "da", "fehlt", "kaputt"
OWNER_FILE = os.path.join(os.path.dirname(BUNDLED_DIR), OWNER_FILE_NAME)
# Fehlte die Datei beim Start (Sync-Ordner noch nicht fertig, Datei gesperrt),
# wird sie hoechstens so oft neu gelesen, bis sie da ist (refresh_owner).
OWNER_RETRY_S = 10.0
_PATH_KEYS = ("LEGACY_AUTOCUE_DIR", "LEGACY_ROOT", "DEFAULT_LIBRARY_ROOT")
_DRIVE_RE = re.compile(r"[A-Za-z]:")


@dataclass(frozen=True)
class OwnerValues:
    """Ergebnis von read_owner_values: state OWNER_DA/OWNER_FEHLT/OWNER_KAPUTT;
    host/legacy_dir nur bei OWNER_DA (sonst None, nie Teilwerte)."""
    state: str
    path: str | None
    problem: str | None = None  # bei OWNER_KAPUTT: warum (deutsch, fuers Log)
    host: str | None = None
    legacy_dir: str | None = None


def _test_mode() -> bool:
    """Dieselbe Regel wie autocue.paths.test_mode: pytest geladen oder
    PYTEST_CURRENT_TEST gesetzt (Kindprozesse eines Tests erben es)."""
    return "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ


def owner_file_path(environ: Mapping[str, str] | None = None, *, test: bool | None = None) -> str | None:
    """Welche Besitzerdatei gilt: None bei OWNER_FILE_ENV=off; im Testmodus
    nur der Pfad aus OWNER_FILE_ENV (ohne ihn keiner — die echte Datei liest
    kein Test); sonst immer OWNER_FILE."""
    environ = os.environ if environ is None else environ
    test = _test_mode() if test is None else test
    value = (environ.get(OWNER_FILE_ENV) or "").strip()
    if value.lower() == "off":
        return None
    if test:
        return value or None
    return OWNER_FILE


def _no_duplicate_keys(pairs: list) -> dict:
    keys = [key for key, _value in pairs]
    double = sorted({key for key in keys if keys.count(key) > 1})
    if double:
        raise ValueError(f"Schlüssel doppelt: {', '.join(double)}")
    return dict(pairs)


def _owner_problem(data: Any) -> str | None:
    """Warum data keine gueltige Besitzerdatei ist (deutsch), sonst None.
    Dieselben Regeln wie autocue.paths._owner_problem."""
    if not isinstance(data, dict):
        return "oberste Ebene ist kein Objekt"
    for key in data:
        if not key.startswith("_") and key not in OWNER_KEYS:
            return f"unbekannter Schlüssel {key!r}"
    for key in OWNER_KEYS:
        if key not in data:
            return f"Schlüssel {key} fehlt"
    values = [data[key] for key in OWNER_KEYS if key not in ("ALLOWED_MACHINES", "OWNER_EXCLUDED_FOLDERS")]
    machines = data["ALLOWED_MACHINES"]
    folders = data["OWNER_EXCLUDED_FOLDERS"]
    for listed in (machines, folders):
        if isinstance(listed, list):
            values += listed
    if any(isinstance(v, str) and any(ord(c) < 32 for c in v) for v in values):
        return "Steuerzeichen in einem Wert (Rückstriche im JSON doppelt schreiben)"
    if data["schema"] != OWNER_SCHEMA:
        return f"schema ist nicht {OWNER_SCHEMA}"
    host = data["AUTOCUE_HOST"]
    if not isinstance(host, str) or not host or host != re.sub(r"[^A-Za-z0-9_-]", "_", host).upper():
        return "AUTOCUE_HOST ist kein Rechnername in Großbuchstaben"
    if (not isinstance(machines, list) or not machines
            or not all(isinstance(m, str) and m and m == m.strip() and m == m.upper() for m in machines)):
        return "ALLOWED_MACHINES ist keine Liste von Rechnernamen in Großbuchstaben"
    if host not in machines:
        return "AUTOCUE_HOST steht nicht in ALLOWED_MACHINES"
    # Nur autocue benutzt die Ordner (library.excluded_folders); geprueft wird
    # hier trotzdem, damit beide Leser dieselbe Datei gleich beurteilen.
    if not isinstance(folders, list) or not all(
            isinstance(f, str) and f and f == f.strip() and not any(c in f for c in "/\\")
            and re.sub(r"[\s_-]", "", f.lower())
            and not any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in f) for f in folders):
        return ("OWNER_EXCLUDED_FOLDERS ist keine Liste von Ordnernamen (ohne Leerzeichen am Rand, ohne / und \\, "
                "ohne unsichtbare Zeichen, nicht nur aus Leerraum, - und _)")
    for key in _PATH_KEYS:
        value = data[key]
        if (not isinstance(value, str) or not value or value != value.strip()
                or not _DRIVE_RE.fullmatch(ntpath.splitdrive(value)[0]) or not ntpath.isabs(value)):
            return f"{key} ist kein absoluter Pfad mit Laufwerksbuchstaben"
    legacy = (ntpath.normcase(ntpath.normpath(data[key])) for key in ("LEGACY_AUTOCUE_DIR", "LEGACY_ROOT"))
    if len(set(legacy)) != 1:
        return "LEGACY_AUTOCUE_DIR und LEGACY_ROOT meinen nicht denselben Ordner"
    return None


def read_owner_values(path: str | os.PathLike | None) -> OwnerValues:
    """Liest die Besitzerdatei path; wirft nie. Fehlt sie (oder path None):
    OWNER_FEHLT ohne Problemtext (fuer Fremde der Normalfall). Nicht lesbar,
    groesser als OWNER_MAX_BYTES, kein UTF-8 (BOM erlaubt), kein JSON,
    doppelter/unbekannter/fehlender Schluessel, falscher Typ oder Wert:
    OWNER_KAPUTT mit Problemtext. Nie Teilwerte."""
    if path is None:
        return OwnerValues(OWNER_FEHLT, None)
    path = os.fspath(path)
    try:
        with open(path, "rb") as handle:
            raw = handle.read(OWNER_MAX_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return OwnerValues(OWNER_FEHLT, path)
    except OSError as exc:
        return OwnerValues(OWNER_KAPUTT, path, f"nicht lesbar: {type(exc).__name__}")
    if len(raw) > OWNER_MAX_BYTES:
        return OwnerValues(OWNER_KAPUTT, path, f"größer als {OWNER_MAX_BYTES} Bytes")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_no_duplicate_keys)
    except UnicodeDecodeError:
        return OwnerValues(OWNER_KAPUTT, path, "kein UTF-8")
    except json.JSONDecodeError as exc:
        return OwnerValues(OWNER_KAPUTT, path, f"kein JSON (Zeile {exc.lineno})")
    except ValueError as exc:
        return OwnerValues(OWNER_KAPUTT, path, str(exc))
    problem = _owner_problem(data)
    if problem is not None:
        return OwnerValues(OWNER_KAPUTT, path, problem)
    return OwnerValues(OWNER_DA, path, None, data["AUTOCUE_HOST"], data["LEGACY_AUTOCUE_DIR"])


_OWNER_LOCK = threading.Lock()
_OWNER_PATH = owner_file_path()  # einmal beim Import gewaehlt; tests/conftest.py biegt ihn ueber OWNER_FILE_ENV um
_OWNER = read_owner_values(_OWNER_PATH)
_owner_checked_at = time.monotonic()
OWNER_STATE = _OWNER.state
OWNER_PROBLEM = _OWNER.problem
# Nur noch fuer config._seed_machine_defaults (Erstwert autocue_enabled) und
# die Ordnerregel (_autocue_dir_of): ob ein Rechner schreiben darf, sagt seit
# 04.12.2026 autocue selbst (Umschlagfeld "setup" bzw. Exit 7). Wert aus der
# Besitzerdatei, ohne sie None.
AUTOCUE_HOST: str | None = _OWNER.host
# Alter Vorgabewert von autocue_dir (bis 04.12.2026): Config._load hat ihn auf
# JEDEM Rechner in die config.json geschrieben. Ausserhalb von AUTOCUE_HOST gilt
# er deshalb als "mitgeliefert" (Laufzeitregel, die Konfiguration bleibt).
# Wert aus der Besitzerdatei, ohne sie None.
LEGACY_AUTOCUE_DIR: str | None = _OWNER.legacy_dir
MAX_AUTO_TRACKS = 80
STATUS_TIMEOUT_S = 180
LEARNING_TIMEOUT_S = 60
# geraet importiert torch (Sekunden; direkt nach einer Installation laenger):
# Zeitlimit laut contract_autocue_ma_einrichtung.md 3.4. Abwuergen ist
# unschaedlich (nur lesend).
DEVICE_TIMEOUT_S = 180
# Zeitlimit fuer Setzen (vorschlag --schreiben): Modell laden plus je
# gelistetem Track grosszuegig eine Minute; fuer Entfernen (zurueck) fest.
# Ein haengendes autocue blockiert so nie die ganze Sitzung (Exporte warten,
# solange Auto-Cue schreibt). Abwuergen ist sicher: autocue ersetzt Dateien
# atomar (Vertrag "Stopping").
WRITE_TIMEOUT_BASE_S = 120
WRITE_TIMEOUT_PER_TRACK_S = 60
UNDO_TIMEOUT_S = 1800
STOP_GRACE_S = 30
KILL_TIMEOUT_S = 10
# kill_tree wartet nach taskkill bzw. proc.kill() je hoechstens so lange.
KILL_WAIT_S = 5
POLL_S = 0.2
# Nach dem Prozessende hoechstens so lange auf das Pipe-Ende warten (ein
# Enkelprozess koennte die Pipe geerbt haben und offen halten).
EOF_GRACE_S = 2.0
# Stirbt der Prozess auch nach kill_tree nicht, gibt die Schleife nach dieser
# Zeit auf (returncode None) statt den Worker ewig zu blockieren.
KILL_GIVE_UP_S = 15.0
TAIL_LINES = 40
WORK_PREFIX = "ac-"
STALE_WORK_FILE_S = 24 * 3600
ORIGIN = "musicautomate"
# status --mit-ledger (Vertrag "status"): Option und Werte von files[i].source.
MIT_LEDGER = "--mit-ledger"
SOURCE_LISTE = "liste"
SOURCE_LEDGER = "ledger"

# Exit-Code -> Grund (Vertrag "Exit codes and reasons"). Exit 1 hat dort
# mehrere Gruende; ohne Dokument steht er fuer "fehler".
EXIT_REASONS = {
    0: "ok",
    1: "fehler",
    2: "aufruffehler",
    3: "serato_laeuft",
    4: "kein_modell",
    5: "sperre_belegt",
    6: "ledger_fehler",
    7: "maschine_nicht_freigegeben",
    # contract_autocue_ma_einrichtung.md Abschnitt 2 (04.12.2026): "Vorbedingung nicht erfuellt:
    # nichts gestartet, nichts geaendert". Gilt nur ohne Dokument — mit
    # Dokument zaehlt dessen reason (nicht_unterstuetzt, library_fehlt, ...).
    8: "voraussetzung_fehlt",
}
EXIT = EXIT_REASONS  # kurzer Alias

OK = "ok"
DEAKTIVIERT = "deaktiviert"
ORDNER_FEHLT = "ordner_fehlt"
KEIN_PYTHON = "kein_python"
# Vertrag 0.4: numpy und mutagen braucht schon der Start von autocue — fehlen
# sie im Interpreter der App, startet autocue nie (Exit 1 ohne Dokument).
PAKETE_FEHLEN = "pakete_fehlen"
START_PACKAGES = ("numpy", "mutagen")
NICHT_VERFUEGBAR = "nicht_verfuegbar"
FEHLER = "fehler"
VERSION = "version"
ABGEBROCHEN = "abgebrochen"
STOPDATEI = "stopdatei"
ZEITLIMIT = "zeitlimit"
AUFRUFFEHLER = "aufruffehler"
# Ohne gueltige Besitzerdatei steht ein vorhandener Ordner in der Form des
# alten Vorgabewerts ein (blocked_old_dir): nichts startet (Besitzerdatei 20.12.2026).
BESITZER_FEHLT = "besitzer_fehlt"
PREFLIGHT_REASONS = (OK, DEAKTIVIERT, ORDNER_FEHLT, KEIN_PYTHON, PAKETE_FEHLEN, BESITZER_FEHLT)
# Gruende der Einrichtung und des Lernens (contract_autocue_ma_einrichtung.md Abschnitt 2).
LAEUFT_SCHON = "laeuft_schon"
MASCHINE_NICHT_FREIGEGEBEN = "maschine_nicht_freigegeben"
VORAUSSETZUNG_FEHLT = "voraussetzung_fehlt"
NICHT_UNTERSTUETZT = "nicht_unterstuetzt"
LIBRARY_FEHLT = "library_fehlt"
LIBRARY_UNGEEIGNET = "library_ungeeignet"
FREMD_BESCHRIEBEN = "fremd_beschrieben"
NICHT_FAELLIG = "nicht_faellig"

LEARNING_NOT_AVAILABLE = {"state": NICHT_VERFUEGBAR}

# Befehle mit --stopdatei (Vertrag "Stopping").
STOPPABLE_COMMANDS = frozenset({"vorschlag", "zurueck"})
# Nie von MusicAutomate: Vertrag ("MusicAutomate never passes ...") plus
# --json (das Dokument kommt aus --ergebnis). --force ist autocues Alias
# fuer --ersetzen (cli.py: "--ersetzen", "--force") — bei neuen Aliassen
# hier nachziehen.
FORBIDDEN_OPTIONS = frozenset({"--trotz-serato", "--ersetzen", "--force", "--erneut", "--json"})
# Setzt run() selbst — Aufrufer duerfen sie nicht mitgeben.
MANAGED_OPTIONS = frozenset({"--ergebnis", "--dateiliste", "--stopdatei"})

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Umgebungs-Schluessel ohne Ruecksicht auf Gross/Klein (Windows); Tests
# setzen es, um den Windows-Weg auf anderen Systemen zu pruefen.
_IS_WINDOWS = os.name == "nt"

_COMMAND_RE = re.compile(r"[a-z][a-z_]*")
_RUN_ID_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z_.:+-]*")
_SCHEMA_RE = re.compile(r"autocue-ma/(\d+)(?:\.\d+)*")
_ENTRY_KEYS = ("path", "exported_at", "overwritten", "source")
_EOF = object()
_SEQ = count(1)


# --------------------------------------------------------------------------- Rechner + Interpreter


def current_host() -> str:
    """Name dieses Rechners — dieselbe Regel wie artist_activity._host_id:
    COMPUTERNAME (sonst socket.gethostname()), alles ausser [A-Za-z0-9_-]
    durch "_" ersetzt, in Grossbuchstaben."""
    raw = os.environ.get("COMPUTERNAME")
    if not raw:
        import socket  # lazy: nur der Rueckfall braucht es
        try:
            raw = socket.gethostname()
        except OSError:
            raw = ""
    raw = raw or "host"
    return re.sub(r"[^A-Za-z0-9_-]", "_", raw).upper() or "HOST"


def refresh_owner(*, force: bool = False) -> str:
    """OWNER_STATE, bei Bedarf neu gelesen: fehlte die Besitzerdatei beim Start
    oder war sie unbrauchbar, wird _OWNER_PATH hoechstens alle OWNER_RETRY_S
    Sekunden (force: sofort) erneut gelesen. Ist sie dann gueltig, gelten ab
    da AUTOCUE_HOST und LEGACY_AUTOCUE_DIR aus ihr (kein Neustart noetig).
    Eine einmal gueltige Datei wird in dieser Sitzung nicht mehr gelesen."""
    global OWNER_STATE, OWNER_PROBLEM, AUTOCUE_HOST, LEGACY_AUTOCUE_DIR, _owner_checked_at
    with _OWNER_LOCK:
        if OWNER_STATE == OWNER_DA or _OWNER_PATH is None:
            return OWNER_STATE
        now = time.monotonic()
        if not force and now - _owner_checked_at < OWNER_RETRY_S:
            return OWNER_STATE
        _owner_checked_at = now
        found = read_owner_values(_OWNER_PATH)
        OWNER_STATE, OWNER_PROBLEM = found.state, found.problem
        if found.state == OWNER_DA:
            AUTOCUE_HOST, LEGACY_AUTOCUE_DIR = found.host, found.legacy_dir
        return OWNER_STATE


def _owner_known() -> bool:
    """True mit gueltiger Besitzerdatei (beide Werte da)."""
    refresh_owner()
    return AUTOCUE_HOST is not None and LEGACY_AUTOCUE_DIR is not None


def is_autocue_host(host: str | None = None) -> bool:
    """True nur auf dem Rechner des Besitzers (AUTOCUE_HOST). Seit 04.12.2026
    nur noch fuer den Erstwert von autocue_enabled (config) und die
    Ordnerregel — KEINE Sperre mehr. Ohne Besitzerdatei nie."""
    refresh_owner()
    if AUTOCUE_HOST is None:
        return False
    if host is None:
        host = current_host()
    return re.sub(r"[^A-Za-z0-9_-]", "_", host or "").upper() == AUTOCUE_HOST


def _home_old_dirs() -> list[str]:
    """Wo der alte autocue-Ordner auf einem Rechner des Besitzers liegt:
    <Benutzerordner>/Tools/autocue (Benutzerordner aus ~ und USERPROFILE).
    Namensfrei; eigener Name, damit Tests ihn ersetzen koennen."""
    homes = [os.path.expanduser("~")]
    profile = (os.environ.get("USERPROFILE") or "").strip()
    if profile:
        homes.append(profile)
    found: list[str] = []
    for home in homes:
        folder = os.path.join(home, "Tools", "autocue")
        if folder not in found:
            found.append(folder)
    return found


def owner_folder_here() -> bool:
    """Gibt es hier einen alten autocue-Ordner (_home_old_dirs)?"""
    return any(os.path.isdir(folder) for folder in _home_old_dirs())


def owner_seed_blocked() -> bool:
    """config._seed_machine_defaults belegt autocue_enabled NICHT vor (der
    Schluessel bleibt offen, ein spaeterer Start belegt richtig vor), wenn die
    Besitzerdatei unbrauchbar ist oder fehlt, obwohl hier ein alter
    autocue-Ordner liegt (dann ist dies wohl ein Rechner des Besitzers, dessen
    Datei noch nicht synchronisiert ist)."""
    state = refresh_owner()
    if state == OWNER_DA:
        return False
    return state == OWNER_KAPUTT or owner_folder_here()


def child_python(executable: str | None = None) -> str | None:
    """Interpreter fuer autocue: sys.executable, pythonw*.exe auf das
    python*.exe daneben gemappt (gibt es das nicht, bleibt es bei pythonw).
    None, wenn kein Interpreter existiert. Config python_path zaehlt nie."""
    exe = sys.executable if executable is None else executable
    if not exe:
        return None
    head, tail = os.path.split(exe)
    low = tail.lower()
    if low.startswith("pythonw") and low.endswith(".exe"):
        console = os.path.join(head, "python" + tail[len("pythonw"):])
        if os.path.isfile(console):
            return console
    return exe if os.path.isfile(exe) else None


# --------------------------------------------------------------------------- Vorpruefung


@dataclass(frozen=True)
class Preflight:
    ok: bool
    reason: str  # PREFLIGHT_REASONS
    autocue_dir: str
    python: str | None
    missing: tuple[str, ...] = ()  # bei PAKETE_FEHLEN: die fehlenden START_PACKAGES


def missing_start_packages(find_spec: Callable[[str], Any] | None = None) -> tuple[str, ...]:
    """Die START_PACKAGES, die importlib.util.find_spec im Interpreter der App
    nicht findet (ohne sie zu importieren)."""
    finder = importlib.util.find_spec if find_spec is None else find_spec
    missing = []
    for name in START_PACKAGES:
        try:
            found = finder(name)
        except (ImportError, ValueError):
            found = None
        if found is None:
            missing.append(name)
    return tuple(missing)


def start_packages_missing() -> tuple[str, ...]:
    """Pruefung der Vorpruefung (eigener Name: tests/conftest.py schaltet sie
    fuer die Suite ab — deren Interpreter hat kein numpy, die Attrappe braucht
    es nicht)."""
    importlib.invalidate_caches()  # nach einer Installation im selben Prozess
    return missing_start_packages()


def _tr(text: str) -> str:
    """core.i18n.t lazy: i18n zieht PySide6.QtCore, die Bruecke bleibt beim
    Import Qt-frei (Worker-Threads, config._load). Ohne i18n der deutsche
    Text (wie export_history._tr)."""
    try:
        from musicautomate.core.i18n import t
    except Exception:  # noqa: BLE001 — im Zweifel der deutsche Originaltext
        return text
    return t(text)


def _cfg_get(cfg: Any, key: str, default: Any = None) -> Any:
    getter = getattr(cfg, "get", None)
    if getter is None:
        return default
    try:
        value = getter(key, default)
    except Exception:
        return default
    return default if value is None else value


def _is_legacy_dir(raw: str) -> bool:
    """raw ist der alte Vorgabewert LEGACY_AUTOCUE_DIR — als Windows-Pfad
    normalisiert (ntpath.normpath: Schraegstriche, doppelte Trenner, "."/".."
    und Schlussstrich; auf jedem Betriebssystem gleich) und ohne Ruecksicht
    auf Gross/Klein. Ohne Besitzerdatei (LEGACY_AUTOCUE_DIR None) nie."""
    if LEGACY_AUTOCUE_DIR is None:
        return False

    def norm(text: str) -> str:
        return ntpath.normpath(text.strip()).lower()
    return norm(raw) == norm(LEGACY_AUTOCUE_DIR)


# Namensfreie Form des alten Vorgabewerts: <LW>:\Users\<x>\Tools\autocue bzw.
# die Admin-Freigabe \\<rechner>\<lw>$\Users\<x>\Tools\autocue (nach
# _old_shape_key, klein geschrieben).
_OLD_DEFAULT_SHAPE = re.compile(r"(?:[a-z]:|\\\\[^\\]+\\[a-z]\$)\\users\\[^\\]+\\tools\\autocue")


def _effective_dir(raw: str) -> str:
    """Der Ordner, den _autocue_dir_of aus raw macht (expanduser+abspath)."""
    return os.path.normpath(os.path.abspath(os.path.expanduser(raw)))


def _spellings(raw: str) -> list[str]:
    """raw, mit Umgebungsvariablen (%USERPROFILE%) und ~ aufgeloest, und der
    wirksame Ordner davon — jede Schreibweise, unter der Windows denselben
    Ordner oeffnen koennte."""
    text = raw.strip()
    expanded = ntpath.expanduser(ntpath.expandvars(text))
    found: list[str] = []
    for item in (text, ntpath.expandvars(text), expanded, _effective_dir(text), _effective_dir(expanded)):
        if item and item not in found:
            found.append(item)
    return found


def _old_shape_key(text: str) -> str:
    """text als Windows-Pfad zum Vergleich mit _OLD_DEFAULT_SHAPE: Praefix
    \\\\?\\ bzw. \\\\?\\UNC\\ weg, ntpath.normpath, Punkte und Leerzeichen am
    Ende jedes Teils weg (Windows entfernt sie), klein geschrieben."""
    t = text.strip().replace("/", "\\")
    if t[:8].upper() == "\\\\?\\UNC\\":
        t = "\\\\" + t[8:]
    elif t.startswith(("\\\\?\\", "\\\\.\\")):
        t = t[4:]
    t = ntpath.normpath(t)
    parts = [part if part in (".", "..") else part.rstrip(". ") for part in t.split("\\")]
    return ntpath.normpath("\\".join(parts)).lower()


def _looks_like_old_default(raw: str) -> bool:
    """raw hat (in irgendeiner Schreibweise, _spellings) die namensfreie Form
    des alten Vorgabewerts — oder ist derselbe Ordner wie ein alter
    autocue-Ordner hier (_home_old_dirs, os.path.samefile)."""
    spellings = _spellings(raw)
    if any(_OLD_DEFAULT_SHAPE.fullmatch(_old_shape_key(item)) for item in spellings):
        return True
    for home in _home_old_dirs():
        for item in spellings:
            try:
                if os.path.samefile(item, home):
                    return True
            except (OSError, ValueError):
                continue
    return False


def _exists_here(raw: str) -> bool:
    """Gibt es den Ordner raw hier (in einer seiner Schreibweisen)? Eigener
    Name, damit Tests ihn ersetzen koennen."""
    return any(os.path.isdir(item) for item in _spellings(raw))


def _raw_setting(cfg_or_dir: Any) -> str:
    if cfg_or_dir is None or isinstance(cfg_or_dir, (str, os.PathLike)):
        raw = cfg_or_dir
    else:
        raw = _cfg_get(cfg_or_dir, "autocue_dir", "")
    return os.fspath(raw).strip() if isinstance(raw, (str, os.PathLike)) else ""


def uses_bundled(cfg_or_dir: Any) -> bool:
    """True, wenn der eingestellte Ordner das MITGELIEFERTE autocue meint:
    leer, oder der alte Vorgabewert auf einem anderen Rechner als AUTOCUE_HOST
    (dort steht der Altordner bewusst: alles bleibt, wie es war). cfg_or_dir: Config,
    Mapping oder der eingestellte Wert selbst.

    Ohne gueltige Besitzerdatei gilt die namensfreie Form des alten
    Vorgabewerts (_looks_like_old_default) als mitgeliefert, aber nur, wenn
    es den Ordner hier NICHT gibt (Fremde mit alter config.json). Gibt es
    ihn, sperrt blocked_old_dir."""
    raw = _raw_setting(cfg_or_dir)
    if not raw:
        return True
    if _owner_known():
        return _is_legacy_dir(raw) and not is_autocue_host()
    return _looks_like_old_default(raw) and not _exists_here(raw)


def blocked_old_dir(cfg_or_dir: Any) -> bool:
    """True, wenn ohne gueltige Besitzerdatei ein hier VORHANDENER Ordner in
    der Form des alten Vorgabewerts eingestellt ist: das kann das alte autocue
    des Besitzers sein (es kennt die Datei nicht und schreibt) — es startet
    nicht (BESITZER_FEHLT), lieber aus als falsch."""
    raw = _raw_setting(cfg_or_dir)
    if not raw or _owner_known():
        return False
    return _looks_like_old_default(raw) and _exists_here(raw)


def _autocue_dir_of(cfg_or_dir: Any) -> str:
    """Wirksamer autocue-Ordner aus einer Config (Mapping mit .get) oder dem
    eingestellten Wert. Laufzeitregel (schreibt nie in die Konfiguration):
    uses_bundled -> BUNDLED_DIR; jeder andere Ordner gilt wie eingestellt,
    auch ein ungueltiger (dann ORDNER_FEHLT, kein stiller Rueckfall)."""
    if uses_bundled(cfg_or_dir):
        return BUNDLED_DIR
    return os.path.normpath(os.path.abspath(os.path.expanduser(_raw_setting(cfg_or_dir))))


def preflight(cfg: Any, *, require_enabled: bool = True, executable: str | None = None) -> Preflight:
    """Darf/kann autocue hier laufen? Reihenfolge: autocue_enabled (nur mit
    require_enabled — die Einrichtung ruft autocue, solange Auto-Cue noch aus
    ist), <autocue_dir>/autocue/__main__.py existiert, ein Kind-Interpreter
    existiert, beim mitgelieferten autocue die Startpakete im eigenen
    Interpreter (pakete_fehlen). Keine Rechnerpruefung: ob ein Rechner schreiben darf, sagt
    autocue (setup, Exit 7). Ohne gueltige Besitzerdatei startet ein
    vorhandener Ordner in der Form des alten Vorgabewerts nie
    (besitzer_fehlt, blocked_old_dir). Startet nichts."""
    autocue_dir = _autocue_dir_of(cfg)
    if require_enabled and not bool(_cfg_get(cfg, "autocue_enabled", False)):
        return Preflight(False, DEAKTIVIERT, autocue_dir, None)
    if blocked_old_dir(cfg):
        return Preflight(False, BESITZER_FEHLT, autocue_dir, None)
    if not autocue_dir or not os.path.isfile(os.path.join(autocue_dir, "autocue", "__main__.py")):
        return Preflight(False, ORDNER_FEHLT, autocue_dir, None)
    python = child_python(executable)
    if python is None:
        return Preflight(False, KEIN_PYTHON, autocue_dir, None)
    if executable is None and os.path.normcase(autocue_dir) == os.path.normcase(BUNDLED_DIR):
        # Vertrag 0.4: nur der eigene Interpreter laesst sich hier pruefen
        # (child_python: sys.executable bzw. das python.exe daneben). Nur fuer
        # das MITGELIEFERTE autocue (Stufe int2): ein ausdruecklich
        # eingestellter anderer Ordner (das alte autocue auf AUTOCUE_HOST) startet
        # wie im Ausgangsstand - der Dialog installiert nur die Pakete des
        # mitgelieferten, das alte braucht weitere (Sackgasse).
        missing = start_packages_missing()
        if missing:
            return Preflight(False, PAKETE_FEHLEN, autocue_dir, None, missing)
    return Preflight(True, OK, autocue_dir, python)


def missing_dir_text(autocue_dir: str) -> str:
    """Text zu ORDNER_FEHLT (Log und Oberflaeche): das mitgelieferte autocue
    fehlt bzw. der eingestellte Ordner."""
    if not autocue_dir or os.path.normcase(autocue_dir) == os.path.normcase(BUNDLED_DIR):
        return _tr("mitgeliefertes autocue fehlt ({path})").format(path=BUNDLED_DIR)
    return _tr("autocue nicht gefunden: {path}").format(path=autocue_dir)


def _preflight_detail(pre: Preflight) -> str:
    if pre.reason == DEAKTIVIERT:
        return _tr("Auto-Cue ist in den Einstellungen ausgeschaltet")
    if pre.reason == ORDNER_FEHLT:
        return missing_dir_text(pre.autocue_dir)
    if pre.reason == BESITZER_FEHLT:
        text = _tr("Besitzerdatei {file} fehlt oder ist unbrauchbar – der alte autocue-Ordner {path} "
                   "wird ohne sie nicht gestartet").format(file=_OWNER_PATH or OWNER_FILE, path=pre.autocue_dir)
        if OWNER_PROBLEM:
            text += f" ({OWNER_PROBLEM})"
        return text
    if pre.reason == PAKETE_FEHLEN:
        return _tr("im Python der App fehlen Pakete für autocue: {names}").format(names=", ".join(pre.missing))
    return _tr("kein Python-Interpreter für autocue gefunden")


# --------------------------------------------------------------------------- Umgebung + Befehl


def _pop_env(env: dict[str, str], name: str) -> str | None:
    """Entfernt name (unter Windows ohne Ruecksicht auf Gross/Klein) und gibt
    den Wert zurueck."""
    if _IS_WINDOWS:
        found = None
        for key in [k for k in env if k.upper() == name.upper()]:
            found = env.pop(key)
        return found
    return env.pop(name, None)


def _append_path(env: dict[str, str], folder: str) -> None:
    """folder ans ENDE von PATH (ein Eintrag des Nutzers behaelt Vorrang);
    unter Windows den vorhandenen Schluessel ohne Ruecksicht auf Gross/Klein
    ("Path") weiterbenutzen."""
    key = "PATH"
    if _IS_WINDOWS:
        key = next((k for k in env if k.upper() == "PATH"), "PATH")
    old = env.get(key) or ""
    parts = [p for p in old.split(os.pathsep) if p]
    if folder not in parts:
        parts.append(folder)
    env[key] = os.pathsep.join(parts)


def build_env(cfg: Any, base: Mapping[str, str] | None = None, *,
              ffmpeg_dir: str | None = None) -> dict[str, str]:
    """Umgebung des autocue-Prozesses (Vertrag): base (Standard os.environ)
    plus PYTHONPATH=<autocue-Ordner>[;alt], PYTHONIOENCODING=utf-8,
    PYTHONUNBUFFERED=1, PYTHONDONTWRITEBYTECODE=1. cfg ist eine Config oder
    direkt der autocue-Ordner. ffmpeg_dir (Ordner des ffmpeg der App) kommt
    ans ENDE von PATH — autocue braucht ffmpeg, ein ffmpeg im PATH des
    Nutzers bleibt vorn. base wird nicht veraendert."""
    autocue_dir = _autocue_dir_of(cfg)
    env = dict(os.environ if base is None else base)
    old = _pop_env(env, "PYTHONPATH")
    env["PYTHONPATH"] = autocue_dir + (os.pathsep + old if old else "")
    for name, value in (("PYTHONIOENCODING", "utf-8"), ("PYTHONUNBUFFERED", "1"),
                        ("PYTHONDONTWRITEBYTECODE", "1")):
        _pop_env(env, name)
        env[name] = value
    for name in ("AUTOCUE_THREADS", "CUDA_VISIBLE_DEVICES"):
        value = _pop_env(env, name)
        if value is not None and value.strip():
            env[name] = value
    if ffmpeg_dir:
        _append_path(env, ffmpeg_dir)
    return env


def ffmpeg_dir_of(cfg: Any) -> str | None:
    """Ordner von cfg ffmpeg_path, nur wenn die Datei existiert. Bewusst NICHT
    resolve_executable_path: das schriebe einen Fund in die Konfiguration."""
    raw = _cfg_get(cfg, "ffmpeg_path", "")
    if not isinstance(raw, (str, os.PathLike)) or not os.fspath(raw).strip():
        return None
    path = os.path.abspath(os.fspath(raw).strip())
    return os.path.dirname(path) if os.path.isfile(path) else None


def _check_options(args: Iterable[str], banned: frozenset[str]) -> None:
    """ValueError, wenn eine Option aus banned (oder eine Abkuerzung davon —
    argparse nimmt eindeutige Praefixe an) dabei ist."""
    for arg in args:
        if not arg.startswith("--") or len(arg) <= 2:
            continue
        name = arg.split("=", 1)[0]
        hit = sorted(opt for opt in banned if opt.startswith(name))
        if hit:
            raise ValueError(f"Option {arg} ist für MusicAutomate nicht erlaubt ({', '.join(hit)})")


def build_command(python: str, sub: str, *args: Any) -> list[str]:
    """[python, "-P", "-m", "autocue", sub, *args]. ValueError bei einem
    ungueltigen Befehlsnamen oder einer verbotenen Option."""
    if not isinstance(sub, str) or not _COMMAND_RE.fullmatch(sub):
        raise ValueError(f"ungültiger autocue-Befehl: {sub!r}")
    argv = [os.fspath(a) if isinstance(a, os.PathLike) else str(a) for a in args]
    _check_options(argv, FORBIDDEN_OPTIONS)
    return [python, "-P", "-m", "autocue", sub, *argv]


# --------------------------------------------------------------------------- Dateiliste


def _json_default(value: Any) -> str:
    if isinstance(value, os.PathLike):
        return os.fspath(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def dateiliste_entry(entry: Any) -> dict[str, Any]:
    """Eine Zeile der Dateiliste als Objekt (Vertrag "Input files"):
    {"path": <absolut>, "exported_at": ISO|None, "overwritten": bool,
    "source": "musicautomate"} plus weitere Schluessel des Eintrags.
    entry ist ein Pfad (str/PathLike) oder ein Mapping mit "path"."""
    extra: dict[str, Any] = {}
    exported_at: Any = None
    overwritten: Any = False
    source: Any = ORIGIN
    if isinstance(entry, Mapping):
        raw = entry.get("path")
        exported_at = entry.get("exported_at")
        overwritten = entry.get("overwritten", False)
        source = entry.get("source") or ORIGIN
        extra = {str(k): v for k, v in entry.items() if k not in _ENTRY_KEYS}
    else:
        raw = entry
    if isinstance(raw, os.PathLike):
        raw = os.fspath(raw)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"Dateilisten-Eintrag ohne Pfad: {entry!r}")
    if isinstance(exported_at, (datetime, date)):
        exported_at = exported_at.isoformat()
    elif exported_at is not None:
        exported_at = str(exported_at)
    out = {"path": os.path.abspath(raw), "exported_at": exported_at,
           "overwritten": bool(overwritten), "source": str(source)}
    out.update(extra)
    return out


def write_dateiliste(entries: Iterable[Any], path: str | os.PathLike) -> int:
    """Schreibt die Dateiliste als UTF-8-JSON-Zeilen (ASCII-maskiert, damit
    auch exotische Dateinamen heil ankommen). Gibt die Zahl der Eintraege
    zurueck; ValueError bei einem Eintrag ohne Pfad (dann wird nichts
    geschrieben)."""
    lines = [json.dumps(dateiliste_entry(e), ensure_ascii=True, default=_json_default)
             for e in entries]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# MusicAutomate -> autocue (autocue-ma/1), ein Track je Zeile\n")
        for line in lines:
            fh.write(line + "\n")
    return len(lines)


# --------------------------------------------------------------------------- Fortschritt


def parse_event(line: str) -> dict[str, Any] | None:
    """Ein Fortschrittsereignis ({"event": ...}-Zeile) als dict, sonst None."""
    text = line.strip()
    if not text.startswith('{"event"'):
        return None
    try:
        event = json.loads(text)
    except ValueError:
        return None
    if not isinstance(event, dict) or not isinstance(event.get("event"), str):
        return None
    return event


def _count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def progress_of(event: Mapping[str, Any] | None) -> tuple[int, int] | None:
    """(n, total) eines "progress"-Ereignisses, sonst None."""
    if not event or event.get("event") != "progress":
        return None
    n, total = _count(event.get("n")), _count(event.get("total"))
    if n is None or total is None:
        return None
    return n, total


def parse_progress(line: str) -> tuple[int, int] | None:
    """(n, total) aus einer Zeile {"event":"progress","n":3,"total":70,...}."""
    return progress_of(parse_event(line))


# --------------------------------------------------------------------------- Ergebnis


@dataclass
class BridgeResult:
    """Ergebnis eines autocue-Aufrufs. data = das Ergebnisdokument (die
    Wahrheit) oder None; tail = letzte Klartextzeilen der Ausgabe; error =
    technisches Detail, wenn nicht ok. exit_code = "exit" des Dokuments,
    sonst der Prozess-Exit-Code (returncode)."""

    ok: bool
    reason: str
    exit_code: int | None
    data: dict | None = None
    tail: list[str] = field(default_factory=list)
    error: str | None = None
    command: str = ""
    returncode: int | None = None
    cancelled: bool = False
    timed_out: bool = False

    @property
    def files(self) -> list[dict]:
        """Die Eintraege des Dokuments (Schluessel "files"), sonst []."""
        items = (self.data or {}).get("files")
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    @property
    def counts(self) -> dict:
        found = (self.data or {}).get("counts")
        return dict(found) if isinstance(found, dict) else {}

    def to_dict(self) -> dict:
        return asdict(self)


def schema_supported(schema: Any) -> bool:
    """True fuer "autocue-ma/1" (und spaetere 1.x — Felder duerfen dazukommen)."""
    if not isinstance(schema, str):
        return False
    match = _SCHEMA_RE.fullmatch(schema.strip())
    return bool(match) and int(match.group(1)) == 1


def _read_document(path: Path) -> tuple[dict | None, str | None]:
    """(Dokument, Problem): Problem None | "fehlt" | "json" | "version"."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None, "fehlt"
    except (OSError, ValueError):
        return None, "json"
    try:
        doc = json.loads(text)
    except ValueError:
        return None, "json"
    if not isinstance(doc, dict) or not isinstance(doc.get("schema"), str):
        return None, "json"
    if not schema_supported(doc["schema"]):
        return doc, "version"
    return doc, None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass
class _Outcome:
    returncode: int | None
    tail: list[str]
    cancelled: bool
    timed_out: bool


def _with_tail(text: str, tail: list[str]) -> str:
    return f"{text}: {tail[-1].strip()}" if tail and tail[-1].strip() else text


# Gruende, die "angehalten" bedeuten — nur echt, wenn MusicAutomate selbst
# abgebrochen hat (Stoppdatei bzw. Kill). Ohne Abbruch schreibt autocue
# "abgebrochen" fuer JEDE unerwartete Ausnahme ("Interner Fehler: ...",
# commands/_common.py _UNMAPPED) — das ist ein Fehler, kein Abbruch.
# MusicAutomate sendet nie Strg+C (CREATE_NO_WINDOW) und legt die Stoppdatei
# nur beim Abbruch an.
CANCEL_REASONS = frozenset({ABGEBROCHEN, STOPDATEI})


def _result(sub: str, outcome: _Outcome, doc: dict | None, problem: str | None,
            timeout_s: float | None, pid: Any = None) -> BridgeResult:
    rc = outcome.returncode
    common = dict(tail=outcome.tail, command=sub, returncode=rc,
                  cancelled=outcome.cancelled, timed_out=outcome.timed_out)
    if problem is None and doc is not None:
        exit_code = doc.get("exit") if _is_int(doc.get("exit")) else rc
        reason = doc.get("reason")
        if not isinstance(reason, str) or not reason:
            reason = EXIT_REASONS.get(exit_code, FEHLER) if _is_int(exit_code) else FEHLER
        message = doc.get("message") if isinstance(doc.get("message"), str) else None
        if reason in CANCEL_REASONS and not outcome.cancelled:
            # Kein Abbruch von hier: autocue ist intern gescheitert.
            reason = ZEITLIMIT if outcome.timed_out else FEHLER
            message = message or _tr("autocue {sub}: {reason} ohne Abbruch (Exit {code})").format(
                sub=sub, reason=doc.get("reason"), code=exit_code)
        ok = reason == OK
        error = None if ok else (message or f"autocue {sub}: {reason} (Exit {exit_code})")
        return BridgeResult(ok, reason, exit_code, doc, error=error, **common)
    if problem == "version":
        schema = (doc or {}).get("schema")
        return BridgeResult(False, VERSION, rc, None,
                            error=_tr("unbekanntes Ergebnisformat {schema} (erwartet {expected})").format(
                                schema=repr(schema), expected=SCHEMA),
                            **common)
    if outcome.timed_out:
        reason, error = ZEITLIMIT, _tr("autocue {sub} antwortete nicht innerhalb von {s} s").format(
            sub=sub, s=f"{timeout_s:g}")
    elif outcome.cancelled:
        reason, error = ABGEBROCHEN, _tr("autocue {sub} abgebrochen").format(sub=sub)
    elif problem == "json":
        reason, error = FEHLER, _with_tail(
            _tr("autocue {sub}: Ergebnisdokument unlesbar (Exit {code})").format(sub=sub, code=rc), outcome.tail)
    elif rc == 2:
        reason, error = NICHT_VERFUEGBAR, _tr("autocue kennt den Befehl {sub} (noch) nicht").format(sub=sub)
    elif _is_int(rc) and rc >= 3 and rc in EXIT_REASONS:
        reason, error = EXIT_REASONS[rc], _with_tail(
            _tr("autocue {sub} endete mit Exit {code} ohne Ergebnisdokument").format(sub=sub, code=rc),
            outcome.tail)
    else:
        reason, error = FEHLER, _with_tail(
            _tr("autocue {sub} endete ohne Ergebnisdokument (Exit {code})").format(sub=sub, code=rc),
            outcome.tail)
    if rc is None and (outcome.cancelled or outcome.timed_out):
        # kill_tree hat nicht gewirkt (KILL_GIVE_UP_S): run() laesst die
        # Stoppdatei liegen, damit autocue anhaelt, falls es weiterlaeuft.
        error += _tr(" – der Prozess (PID {pid}) reagiert nicht und läuft womöglich weiter").format(pid=pid)
    return BridgeResult(False, reason, rc, None, error=error, **common)


def _refused(sub: str, reason: str, error: str) -> BridgeResult:
    return BridgeResult(False, reason, None, None, error=error, command=sub)


# --------------------------------------------------------------------------- Prozess


def _taskkill_exe() -> str:
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
    return exe if os.path.isfile(exe) else "taskkill"


def kill_tree(proc: Any, timeout_s: float = KILL_TIMEOUT_S) -> None:
    """Beendet proc samt Kindprozessen (Windows: taskkill /F /T, ohne
    Konsolenfenster, mit Timeout; Rueckfall proc.kill()). Nie fuer den
    abgekoppelten Lernprozess."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                [_taskkill_exe(), "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL, capture_output=True, check=False,
                creationflags=_NO_WINDOW, timeout=timeout_s,
            )
        except (subprocess.TimeoutExpired, OSError):
            pass
    try:
        proc.wait(timeout=KILL_WAIT_S)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.kill()
        proc.wait(timeout=KILL_WAIT_S)
    except (OSError, subprocess.TimeoutExpired):
        pass


def cancel_bound_s(stop_grace_s: float) -> float:
    """Obergrenze, bis run() nach einem Abbruch zurueckkehrt: Abbruch bemerkt
    (POLL_S), Gnadenfrist, kill_tree (taskkill-Timeout + zwei Wartezeiten),
    danach Pipe-Ende (EOF_GRACE_S) bzw. Aufgeben (KILL_GIVE_UP_S ab dem Kill),
    Leser-Thread und Aufraeumen (1 s). Wer auf run() wartet (AutoCueWorker
    beim Schliessen), wartet mindestens so lange — sonst kaeme sein
    terminate() dem eigenen kill_tree zuvor."""
    kill = KILL_TIMEOUT_S + 2 * KILL_WAIT_S
    return (max(0.0, float(stop_grace_s)) + 2 * POLL_S
            + max(kill + EOF_GRACE_S, KILL_GIVE_UP_S) + POLL_S + 1.0)


def _kill_quietly(proc: Any) -> None:
    try:
        kill_tree(proc)  # Modul-Global: Tests ersetzen kill_tree per monkeypatch
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _pump(stream: Any, lines: queue.Queue) -> None:
    """Leser-Thread: Zeilen der Pipe in die Queue, am Ende _EOF."""
    try:
        if stream is not None:
            for line in iter(stream.readline, ""):
                lines.put(line.rstrip("\r\n"))
    except (OSError, ValueError):
        pass
    finally:
        lines.put(_EOF)


def _safe_call(fn: Callable, *args: Any) -> Any:
    try:
        return fn(*args)
    except Exception:
        return None


def _handle_line(line: str, tail: deque, on_progress: Callable | None,
                 on_event: Callable | None) -> None:
    event = parse_event(line)
    if event is None:
        if line.strip():
            tail.append(line)
        return
    if on_event is not None:
        _safe_call(on_event, event)
    if on_progress is not None:
        progress = progress_of(event)
        if progress is not None:
            _safe_call(on_progress, *progress)


def _touch(path: Path) -> bool:
    try:
        with open(path, "a", encoding="utf-8"):
            pass
        return True
    except OSError:
        return False


def _supervise(proc: Any, *, stop_path: Path | None, on_progress: Callable | None,
               on_event: Callable | None, cancel_check: Callable[[], bool] | None,
               timeout_s: float | None, stop_grace_s: float | None,
               kill_on_timeout: bool = True) -> _Outcome:
    """Liest die Ausgabe (Leser-Thread + Queue), prueft alle POLL_S den
    Abbruch und das Zeitlimit und beendet den Prozess bei Bedarf.
    kill_on_timeout False: beim Zeitlimit NICHT beenden, nur nicht laenger
    warten (Start eines abgekoppelten Lernlaufs — kill_tree /T traefe das
    Kind)."""
    lines: queue.Queue = queue.Queue()
    reader = threading.Thread(target=_pump, args=(getattr(proc, "stdout", None), lines),
                              name="autocue-reader", daemon=True)
    reader.start()
    tail: deque = deque(maxlen=TAIL_LINES)
    started = time.monotonic()
    cancelled = timed_out = eof = False
    kill_at: float | None = None
    killed_at: float | None = None
    exited_at: float | None = None
    while True:
        try:
            item = lines.get(timeout=POLL_S)
        except queue.Empty:
            item = None
        while item is not None:
            if item is _EOF:
                eof = True
            else:
                _handle_line(item, tail, on_progress, on_event)
            try:
                item = lines.get_nowait()
            except queue.Empty:
                item = None
        now = time.monotonic()
        if proc.poll() is not None:
            if eof:
                break
            if exited_at is None:
                exited_at = now
            elif now - exited_at >= EOF_GRACE_S:
                break
            continue
        if killed_at is not None:
            if now - killed_at >= KILL_GIVE_UP_S:
                break
            continue
        if not cancelled and cancel_check is not None and _safe_call(cancel_check):
            cancelled = True
            if stop_path is not None and _touch(stop_path):
                grace = STOP_GRACE_S if stop_grace_s is None else stop_grace_s
                kill_at = now + max(0.0, grace)
            else:
                kill_at = now
        if not timed_out and timeout_s is not None and now - started >= timeout_s:
            timed_out = True
            if not kill_on_timeout:
                break
            kill_at = now
            if stop_path is not None:
                _touch(stop_path)  # haelt autocue an, falls auch der Kill nicht wirkt
        if kill_at is not None and now >= kill_at:
            killed_at = now
            _kill_quietly(proc)
    reader.join(timeout=0.5)
    if eof:
        stream = getattr(proc, "stdout", None)
        try:
            if stream is not None:
                stream.close()
        except Exception:
            pass
    return _Outcome(proc.poll(), list(tail), cancelled, timed_out)


# --------------------------------------------------------------------------- Arbeitsdateien


class _WorkFiles:
    def __init__(self, work_dir: Path, sub: str) -> None:
        stem = f"{WORK_PREFIX}{sub}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{next(_SEQ)}"
        self.dir = work_dir
        self.dateiliste = work_dir / f"{stem}.dateiliste.txt"
        self.ergebnis = work_dir / f"{stem}.ergebnis.json"
        self.stop = work_dir / f"{stem}.stop"

    def remove(self, *, keep_stop: bool = False) -> None:
        """Arbeitsdateien loeschen. keep_stop: die Stoppdatei bleibt (der
        Prozess ist nicht sicher beendet — sie haelt ihn an, falls er
        weiterlaeuft; der naechste Lauf raeumt sie nach STALE_WORK_FILE_S)."""
        paths = [self.dateiliste, self.ergebnis] + ([] if keep_stop else [self.stop])
        try:  # Rest von autocues atomic_writer (".<name>.<zufall>.tmp")
            paths.extend(self.dir.glob(f".{self.ergebnis.name}.*.tmp"))
        except OSError:
            pass
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _sweep_stale(work_dir: Path) -> None:
    """Loescht liegengebliebene ac-*-Arbeitsdateien aelter als STALE_WORK_FILE_S."""
    limit = time.time() - STALE_WORK_FILE_S
    try:
        with os.scandir(work_dir) as entries:
            for entry in entries:
                if not entry.name.startswith((WORK_PREFIX, "." + WORK_PREFIX)):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False) and entry.stat().st_mtime < limit:
                        os.remove(entry.path)
                except OSError:
                    pass
    except OSError:
        pass


def _is_within(path: str | os.PathLike, folder: str) -> bool:
    if not folder:
        return False
    try:
        child = os.path.normcase(os.path.abspath(path))
        parent = os.path.normcase(os.path.abspath(folder))
        return os.path.commonpath([child, parent]) == parent
    except ValueError:  # anderes Laufwerk
        return False


def default_work_dir() -> Path:
    """APP_DATA_DIR/autocue — der Ordner fuer MusicAutomates Arbeitsdateien
    (config wird erst hier importiert)."""
    from musicautomate.core.config import APP_DATA_DIR
    return Path(APP_DATA_DIR) / "autocue"


# --------------------------------------------------------------------------- run


def run(cfg: Any, sub: str, args: Iterable[Any] = (), *, work_dir: str | os.PathLike,
        entries: Iterable[Any] | None = None,
        on_progress: Callable[[int, int], Any] | None = None,
        on_event: Callable[[dict], Any] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        timeout_s: float | None = None,
        popen: Callable[..., Any] | None = None,
        stop_grace_s: float | None = None,
        require_enabled: bool = True,
        executable: str | None = None,
        kill_on_timeout: bool = True) -> BridgeResult:
    """Fuehrt ``autocue <sub> <args>`` aus und liefert das Ergebnis.

    entries: Dateiliste (None = ohne --dateiliste). --stopdatei bekommen nur
    STOPPABLE_COMMANDS, --ergebnis jeder Aufruf. on_progress(n, total) und
    on_event(ereignis) laufen im aufrufenden Thread. cancel_check() wird alle
    POLL_S gefragt; True = abbrechen (Stoppdatei, nach stop_grace_s
    [Standard STOP_GRACE_S] kill_tree). timeout_s: danach kill_tree, Grund
    zeitlimit — mit kill_on_timeout False wird NICHT beendet, nur nicht
    laenger gewartet. require_enabled/executable gehen an preflight (die
    Einrichtung laeuft auch bei ausgeschaltetem Auto-Cue; der Verbundtest
    nimmt einen anderen Interpreter). popen: Ersatz fuer subprocess.Popen
    (Tests). Den Ordner von cfg ffmpeg_path haengt run() ans Ende von PATH.
    """
    pre = preflight(cfg, require_enabled=require_enabled, executable=executable)
    if not pre.ok:
        return _refused(sub, pre.reason, _preflight_detail(pre))
    try:
        extra = [os.fspath(a) if isinstance(a, os.PathLike) else str(a) for a in args]
        _check_options(extra, FORBIDDEN_OPTIONS | MANAGED_OPTIONS)
        build_command(pre.python, sub)
    except ValueError as exc:
        return _refused(sub, AUFRUFFEHLER, str(exc))
    work = Path(work_dir)
    if _is_within(work, pre.autocue_dir):
        return _refused(sub, AUFRUFFEHLER,
                        _tr("Arbeitsordner {path} liegt im autocue-Ordner – dort schreibt MusicAutomate nicht").format(
                            path=work))
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _refused(sub, FEHLER, _tr("Arbeitsordner {path} nicht anlegbar ({err})").format(path=work, err=exc))
    _sweep_stale(work)
    files = _WorkFiles(work, sub)
    keep_stop = False
    try:
        managed: list[str] = []
        if entries is not None:
            try:
                write_dateiliste(entries, files.dateiliste)
            except ValueError as exc:
                return _refused(sub, AUFRUFFEHLER, str(exc))
            except OSError as exc:
                return _refused(sub, FEHLER, _tr("Dateiliste nicht schreibbar ({err})").format(err=exc))
            managed += ["--dateiliste", str(files.dateiliste)]
        stop_path = files.stop if sub in STOPPABLE_COMMANDS else None
        if stop_path is not None:
            managed += ["--stopdatei", str(stop_path)]
        managed += ["--ergebnis", str(files.ergebnis)]
        cmd = build_command(pre.python, sub, *extra, *managed)
        starter = subprocess.Popen if popen is None else popen
        try:
            proc = starter(
                cmd, cwd=pre.autocue_dir, env=build_env(pre.autocue_dir, ffmpeg_dir=ffmpeg_dir_of(cfg)),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            return _refused(sub, KEIN_PYTHON, _tr("autocue nicht startbar: {err}").format(err=exc))
        outcome = _supervise(proc, stop_path=stop_path, on_progress=on_progress,
                             on_event=on_event, cancel_check=cancel_check,
                             timeout_s=timeout_s, stop_grace_s=stop_grace_s,
                             kill_on_timeout=kill_on_timeout)
        # Nicht sicher beendet (kill_tree wirkungslos): die Stoppdatei bleibt.
        keep_stop = stop_path is not None and outcome.returncode is None
        doc, problem = _read_document(files.ergebnis)
        result = _result(sub, outcome, doc, problem, timeout_s, getattr(proc, "pid", None))
        if outcome.timed_out and not kill_on_timeout and result.data is None:
            result.error = _tr("autocue {sub} antwortete nicht innerhalb von {s} s – nicht beendet, "
                               "es läuft womöglich weiter").format(sub=sub, s=f"{timeout_s:g}")
        return result
    finally:
        files.remove(keep_stop=keep_stop)


# --------------------------------------------------------------------------- Befehle


def status(cfg: Any, entries: Iterable[Any] | None, *, work_dir: str | os.PathLike,
           durchgang: bool = True, with_ledger: bool = False, threshold: int | None = None,
           timeout_s: float | None = STATUS_TIMEOUT_S, **kw: Any) -> BridgeResult:
    """``status --dateiliste F [--durchgang] [--mit-ledger]``: Zustand der
    Dateien, mit durchgang zugleich der Korrektur-Durchgang ueber alle
    Tool-Tracks des Ledgers. with_ledger: dazu jeder Track mit Auto-Cues
    aus dem Ledger ("source": "ledger") und alle Laeufe — ein aelteres
    autocue antwortet darauf mit Exit 2 ohne Dokument (Grund
    nicht_verfuegbar). threshold wird angenommen, aber nicht weitergegeben
    (der Vertrag kennt keine Schwelle; autocue meldet sie in "learning")."""
    del threshold
    args = ["--durchgang"] if durchgang else []
    if with_ledger:
        args.append(MIT_LEDGER)
    return run(cfg, "status", args, work_dir=work_dir,
               entries=list(entries) if entries is not None else None,
               timeout_s=timeout_s, **kw)


def write_timeout_s(n_tracks: int) -> float:
    """Zeitlimit eines Setz-Laufs mit n gelisteten Tracks (WRITE_TIMEOUT_*)."""
    return WRITE_TIMEOUT_BASE_S + WRITE_TIMEOUT_PER_TRACK_S * max(0, int(n_tracks))


def write(cfg: Any, paths: Iterable[Any], *, work_dir: str | os.PathLike,
          max_tracks: int | None = MAX_AUTO_TRACKS, **kw: Any) -> BridgeResult:
    """``vorschlag --dateiliste F --schreiben [--max N] --cpu --herkunft
    musicautomate --stopdatei S``: setzt Cues (autocue schreibt nur, was
    bereit ist). max_tracks begrenzt die Zahl GESCHRIEBENER Dateien (None =
    ohne Grenze, z.B. per Klick); Standard MAX_AUTO_TRACKS. Zeitlimit
    (timeout_s) standardmaessig write_timeout_s(Zahl der Eintraege)."""
    args = ["--schreiben"]
    if max_tracks is not None:
        if not _is_int(max_tracks) or max_tracks < 1:
            return _refused("vorschlag", AUFRUFFEHLER,
                            _tr("ungültiges max_tracks: {value}").format(value=repr(max_tracks)))
        args += ["--max", str(max_tracks)]
    args += ["--cpu", "--herkunft", ORIGIN]
    entries = list(paths)
    kw.setdefault("timeout_s", write_timeout_s(len(entries)))
    return run(cfg, "vorschlag", args, work_dir=work_dir, entries=entries, **kw)


def undo(cfg: Any, run_id: str, *, work_dir: str | os.PathLike, **kw: Any) -> BridgeResult:
    """``zurueck --lauf RUN --herkunft musicautomate --stopdatei S``: nimmt die
    Cues eines Laufs zurueck (von dir geaenderte Tracks bleiben). Zeitlimit
    standardmaessig UNDO_TIMEOUT_S."""
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id):
        return _refused("zurueck", AUFRUFFEHLER, _tr("ungültige Lauf-ID: {run}").format(run=repr(run_id)))
    kw.setdefault("timeout_s", UNDO_TIMEOUT_S)
    return run(cfg, "zurueck", ["--lauf", run_id, "--herkunft", ORIGIN], work_dir=work_dir, **kw)


def learning_state(cfg: Any, *, work_dir: str | os.PathLike, threshold: int | None = None,
                   timeout_s: float | None = LEARNING_TIMEOUT_S, **kw: Any) -> BridgeResult:
    """``lernstand``: Lernzustand ohne Datei-Scan. Solange autocue den Befehl
    nicht kennt: reason nicht_verfuegbar (learning_of -> nicht_verfuegbar).
    threshold wird nicht weitergegeben (siehe status)."""
    del threshold
    return run(cfg, "lernstand", [], work_dir=work_dir, timeout_s=timeout_s, **kw)


def learning_of(source: BridgeResult | Mapping[str, Any] | None) -> dict[str, Any]:
    """Das learning-Objekt aus einem status-/lernstand-Ergebnis; ohne eines
    {"state": "nicht_verfuegbar"}."""
    data = source.data if isinstance(source, BridgeResult) else source
    if isinstance(data, Mapping):
        found = data.get("learning")
        if isinstance(found, Mapping) and isinstance(found.get("state"), str):
            return dict(found)
        if str(data.get("format", "")).startswith("autocue-lernstand") \
                and isinstance(data.get("state"), str):
            return {k: v for k, v in data.items()
                    if k not in ("schema", "format", "reason", "exit", "time")}
    return dict(LEARNING_NOT_AVAILABLE)


def launch_learning(cfg: Any, *, threshold: int | None = None,
                    work_dir: str | os.PathLike | None = None,
                    timeout_s: float | None = LEARNING_TIMEOUT_S, **kw: Any) -> BridgeResult:
    """``lernen --auto --ergebnis E``: autocue startet das Lernen, wenn es
    faellig ist, SELBST abgekoppelt und kehrt sofort zurueck (Vertrag "Later
    commands"). Grund: ok (gestartet), nicht_faellig, serato_laeuft,
    gpu_belegt, laeuft_schon — bzw. nicht_verfuegbar, solange autocue den
    Befehl nicht kennt (Exit 2 ohne Dokument). Erst Grund ok heisst "lernt".
    Aufrufer geben KEIN cancel_check: ein kill_tree in dem Moment, in dem
    autocue den Lernprozess abspaltet, traefe ihn mit; MusicAutomate beendet
    das Lernen nie — auch nicht beim Zeitlimit (kill_on_timeout False: nur
    nicht laenger warten, Grund zeitlimit). threshold wird nicht
    weitergegeben (siehe status); work_dir None = default_work_dir()."""
    del threshold
    if work_dir is None:
        work_dir = default_work_dir()
    kw.pop("cancel_check", None)
    kw["kill_on_timeout"] = False
    return run(cfg, "lernen", ["--auto"], work_dir=work_dir, timeout_s=timeout_s, **kw)


# --------------------------------------------------------------------------- Einrichtung + eigenes Modell
# contract_autocue_ma_einrichtung.md (04.12.2026). Alle mit Ergebnisdatei (run), nie --json, nie
# --cpu (lernen laedt kein Produktionsmodell; --cpu verboete die
# Grafikkarte). require_enabled False: der Einrichtungs-Dialog ruft sie,
# solange Auto-Cue noch aus ist. Ein altes autocue kennt die Befehle nicht:
# Exit 2 ohne Dokument -> nicht_verfuegbar (die Deutung macht
# core/autocue_setup.explain_unavailable).


def _library_arg(library_dir: Any) -> str | None:
    if isinstance(library_dir, os.PathLike):
        library_dir = os.fspath(library_dir)
    if not isinstance(library_dir, str) or not library_dir.strip():
        return None
    return library_dir.strip()


def setup_check(cfg: Any, library_dir: Any, *, work_dir: str | os.PathLike,
                progress_cb: Callable[[int, int], Any] | None = None,
                cancel_check: Callable[[], bool] | None = None, **kw: Any) -> BridgeResult:
    """``einrichten --pruefen --library DIR``: prueft die Library (nur
    lesend). KEIN Gesamtzeitlimit (die Dauer des ersten Scans ist nicht
    gemessen und waechst mit der Library); Abbruch ueber cancel_check —
    Abwuergen ist sicher, autocue liest nur. progress_cb(n, total) je MP3."""
    library = _library_arg(library_dir)
    if library is None:
        return _refused("einrichten", AUFRUFFEHLER, _tr("kein Library-Ordner angegeben"))
    if progress_cb is not None:
        kw["on_progress"] = progress_cb
    kw.setdefault("timeout_s", None)
    kw.setdefault("require_enabled", False)
    return run(cfg, "einrichten", ["--pruefen", "--library", library], work_dir=work_dir,
               cancel_check=cancel_check, **kw)


def setup_apply(cfg: Any, library_dir: Any, *, work_dir: str | os.PathLike, **kw: Any) -> BridgeResult:
    """``einrichten --library DIR``: richtet DIESEN Rechner fuer die Library
    ein (autocue schreibt einrichtung.json, unter 1 s plus hoechstens 10 s
    Sperrwartezeit). Zeitlimit LEARNING_TIMEOUT_S."""
    library = _library_arg(library_dir)
    if library is None:
        return _refused("einrichten", AUFRUFFEHLER, _tr("kein Library-Ordner angegeben"))
    kw.setdefault("timeout_s", LEARNING_TIMEOUT_S)
    kw.setdefault("require_enabled", False)
    return run(cfg, "einrichten", ["--library", library], work_dir=work_dir, **kw)


def launch_training(cfg: Any, *, work_dir: str | os.PathLike, **kw: Any) -> BridgeResult:
    """``lernen --neu``: autocue startet den Bau eines eigenen Modells
    abgekoppelt (ok = das Kind haelt train.lock). Zeitlimit
    LEARNING_TIMEOUT_S, kein cancel_check (ein Bau wird nie von hier beendet); laeuft das Limit
    ab, wird NICHT beendet (kein kill_tree, kein /T) — nur nicht laenger
    gewartet, Grund zeitlimit. Nie --cpu."""
    kw.pop("cancel_check", None)
    kw["kill_on_timeout"] = False
    kw.setdefault("timeout_s", LEARNING_TIMEOUT_S)
    kw.setdefault("require_enabled", False)
    return run(cfg, "lernen", ["--neu"], work_dir=work_dir, **kw)


def cancel_training(cfg: Any, *, work_dir: str | os.PathLike, **kw: Any) -> BridgeResult:
    """``lernen --abbrechen``: bittet einen laufenden Bau anzuhalten (autocue
    legt die Stoppdatei des Laufs an; ok mit stop_requested true/false).
    Zeitlimit LEARNING_TIMEOUT_S."""
    kw.setdefault("timeout_s", LEARNING_TIMEOUT_S)
    kw.setdefault("require_enabled", False)
    return run(cfg, "lernen", ["--abbrechen"], work_dir=work_dir, **kw)


def use_model(cfg: Any, version: Any, *, work_dir: str | os.PathLike, **kw: Any) -> BridgeResult:
    """``modell --verwenden VERSION`` (gibt es schon im alten autocue):
    schaltet einen gebauten Stand ein — autocue schaltet nie selbst um
    (Vertrag 4.2). Zeitlimit LEARNING_TIMEOUT_S."""
    if not isinstance(version, str) or not _RUN_ID_RE.fullmatch(version):
        return _refused("modell", AUFRUFFEHLER,
                        _tr("ungültige Modellversion: {version}").format(version=repr(version)))
    kw.setdefault("timeout_s", LEARNING_TIMEOUT_S)
    kw.setdefault("require_enabled", False)
    return run(cfg, "modell", ["--verwenden", version], work_dir=work_dir, **kw)


def device_check(cfg: Any, *, work_dir: str | os.PathLike,
                 cancel_check: Callable[[], bool] | None = None, **kw: Any) -> BridgeResult:
    """``geraet`` (contract_autocue_ma_einrichtung.md 3.4, Faehigkeit geraet/1): wuerde ein Bau
    JETZT die Grafikkarte nutzen? Nur lesend, Zeitlimit DEVICE_TIMEOUT_S,
    abbrechbar (Abwuergen unschaedlich). Ein autocue ohne den Befehl: Exit 2
    ohne Dokument -> nicht_verfuegbar (Geraet unbekannt)."""
    kw.setdefault("timeout_s", DEVICE_TIMEOUT_S)
    kw.setdefault("require_enabled", False)
    return run(cfg, "geraet", [], work_dir=work_dir, cancel_check=cancel_check, **kw)
