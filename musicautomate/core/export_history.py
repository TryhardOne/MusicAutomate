"""
Exportliste — MusicAutomates eigene Liste, welcher Track wann wohin exportiert
wurde. Grundlage fuer Auto-Cue (Vertrag "autocue-ma/1": die Eintraege gehen
als --dateiliste an autocue).

Bis 21.11.2026 stand das Ziel eines Exports nur als Zeile im App-Log
("[Export] Kopiert|Ueberschrieben: <datei> -> <genre>/"): ohne absoluten Pfad
und je nach UI-Sprache deutsch oder englisch. Jetzt:

    APP_DATA_DIR/export_history.jsonl

append-only, eine JSON-Zeile je erfolgreich kopiertem Track (Exporter Phase 1,
direkt nach dem os.replace). Pro Rechner (%APPDATA%, nicht im Cloud-Laufwerk). Geskippte
und fehlgeschlagene Kopien stehen nicht drin. Eine kaputte Zeile (Absturz
mitten im Schreiben, Hand-Edit) wird beim Lesen uebersprungen; der naechste
Datensatz beginnt trotzdem auf einer eigenen Zeile.

Datensatz:
    {"v": 1, "ts": "2026-11-21T01:42:46", "host": "STUDIOPC",
     "filename": str, "src": str|null, "dst": str (absolut), "genre": str,
     "ext": ".mp3", "overwritten": bool, "size": int|null,
     "mtime_ns": int|null, "source": "export"|"log_backfill"}
    optional (seit 04.12.2026): "genre_tag": str — das Genre laut Tag
    ("Techno Peak"), wenn es "genre" (der Library-ORDNER, "Techno") nicht
    ist oder sein koennte. Kein neues "v": der Leser nimmt jedes Feld per
    .get() und kennt keine Feldliste — ein aelterer Stand auf dem anderen
    Rechner liest solche Eintraege wie bisher (und zeigt den Ordner).
Kopfzeile der einmaligen Log-Uebernahme:
    {"v": 1, "backfilled": "<ISO>", "n": <uebernommen>, "found": <Ziele im Log>}

Log-Uebernahme (backfill_from_log): einmalig, idempotent ueber die Kopfzeile.
Alle Verb-Varianten (Kopiert, Überschrieben, Ueberschrieben, Copied,
Overwritten); Ziel = library_dir/<genre>/<datei>, pro Ziel die juengste Zeile;
uebernommen werden nur Ziele, die es noch gibt (Quelle "log_backfill", size und
mtime_ns null — der Stand zum Exportzeitpunkt ist unbekannt). Ziele, die schon
einen Datensatz haben, bleiben unangetastet.

Zuordnung: Schluessel = os.path.normcase(os.path.abspath(dst)), der juengste
Datensatz (ts, bei Gleichstand der spaetere in der Datei) gewinnt.

Hier steht KEIN Cue-Zustand: die Wahrheit sind die Tags und autocues Ledger.

Verlauf (28.11.2026): dieselbe Liste speist die Verlaufs-Ansicht der
Export-Seite (history_rows / load_history — jeder aufgezeichnete Export,
nicht nur der juengste je Ziel; juengste zuerst).
Damit PC und Laptop denselben Verlauf zeigen, spiegelt jeder Rechner seine
Datensaetze zusaetzlich nach
    <music_dir>/.musicautomate/export_history/<RECHNER>.jsonl
(sync_shared; neben dem Artist-Tracker, per Sync-Dienst geteilt) und liest die
Dateien aller Rechner mit. Auto-Cue liest weiter NUR die Liste in %APPDATA%:
der Vertrag oben bleibt "pro Rechner".

Umbenannt (02.12.2026: eine Datei in der Library von Hand umbenannt, und
MusicAutomate fand sie nicht mehr): fehlt eine aufgezeichnete Datei,
gilt im SELBEN Ordner genau EINE Datei als sie, die derselbe Track ist —
gleiche Artists (Menge), gleicher Basistitel (wortgleich), gleiche
Mix-Angabe, gleiche Endung (_identity, Regeln aus core.library_index; versteht
"Titel - Techno Version" wie "Titel (Techno Version)") — und die nicht selbst
Ziel eines anderen aufgezeichneten Exports ist (_RenameFinder). Kein oder
mehrere Treffer: fehlt wie bisher (nicht raten). Verlauf (history_rows) und
Auto-Cue (pending_entries) nehmen dann den neuen Namen und Ort; in die
Verlaufsdateien wird nichts zurueckgeschrieben (die geteilte Ablage ist ein
Einweg-Spiegel) — die Zuordnung passiert bei jedem Laden. Grenzen: in einen
anderen Ordner verschoben, Artist/Titel/Mix geaendert, konvertiert -> fehlt.

Volles Genre (04.12.2026: statt des ganzen Genres wie "Techno Peak" stand
nur "Techno"): HistoryRow.shown_genre ist das Genre der Datei.
Neue Eintraege bringen es mit ("genre_tag"); fuer aeltere liest history_rows
den Genre-Tag der Datei (file_genre) — nur fuer vorhandene Dateien in einem
Sammelordner (Exporter.collection_folders), je Datei-Stand (Pfad, Groesse,
Aenderungszeit) einmal pro Prozess, nur im Speicher. Gegenpruefung
04.12.2026: Groesse/Zeit aus dem Ordner-Listing (kein stat je Zeile), der
Merker verdraengt einzeln (am laengsten unbenutzt zuerst), und die Zeilen
kommen per on_rows VOR dem Lesen der Tags (die Tabelle wartet nicht).

Qt-frei, nur Standardbibliothek (die Strings fuer das Log kommen ueber einen
lazy Import von core.i18n, nur wenn ein log-Callback uebergeben wird).
"""

import contextlib
import json
import os
import re
import socket
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from musicautomate.core.config import APP_DATA_DIR, LOG_FILE, json_text

# Modul-Konstanten: zur Laufzeit gelesen (path=None), also patchbar.
EXPORT_HISTORY_FILE = APP_DATA_DIR / "export_history.jsonl"

VERSION = 1
SOURCE_EXPORT = "export"
SOURCE_LOG_BACKFILL = "log_backfill"
DEFAULT_DAYS = 180
# Herkunft im Vertrag (--dateiliste-Eintrag "source").
DATEILISTE_SOURCE = "musicautomate"

# Exporter-Thread (record_export) und Auto-Cue (backfill_from_log) koennen
# gleichzeitig schreiben — Zeilen duerfen sich nicht verschraenken.
_LOCK = threading.RLock()

# Ziele, deren Fehlen pending_entries schon gemeldet hat (pro Prozess):
# verschobene Tracks fallen aus MAs Blick, gemeldet wird einmal.
_REPORTED_MISSING: set[str] = set()

# Export-Zeile im App-Log, z.B.
#   2026-03-27 14:58:35 [musicautomate] [Export] Kopiert: A - B.mp3 -> Techno/
# Dateiname und Genre koennen unter Windows kein '>' enthalten — " -> " ist
# eindeutig. Das Genre ist ein einzelner Ordnername (Exporter.library_folder).
_LOG_EXPORT_LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})(?:[.,]\d+)?\s+"
    r"(?:\[[^\]\r\n]*\]\s+)*?\[Export\] "
    r"(?P<verb>Kopiert|Überschrieben|Ueberschrieben|Copied|Overwritten): "
    r"(?P<filename>.+?) -> (?P<genre>[^<>/\\\r\n]+)/\s*$"
)
_OVERWRITE_VERBS = frozenset({"Überschrieben", "Ueberschrieben", "Overwritten"})


@dataclass(frozen=True)
class ExportEntry:
    ts: str            # ISO, lokale Zeit ("2026-11-21T01:42:46"); "" = unbekannt
    filename: str
    dst: str           # absoluter Pfad in der Library
    genre: str
    ext: str           # klein, mit Punkt (".mp3")
    overwritten: bool
    source: str        # "export" | "log_backfill"
    genre_tag: str = ""  # Genre laut Tag beim Export ("Techno Peak"); "" = nicht aufgezeichnet

    @property
    def key(self) -> str:
        """Vergleichsschluessel des Ziels (normcase + abspath)."""
        return dst_key(self.dst)

    @property
    def when(self) -> datetime | None:
        return _parse_ts(self.ts)

    def dateiliste_entry(self) -> dict:
        """Eintrag fuer autocues --dateiliste (Vertrag autocue-ma/1)."""
        return {
            "path": self.dst,
            "exported_at": self.ts or None,
            "overwritten": self.overwritten,
            "source": DATEILISTE_SOURCE,
        }


# ----------------------------------------------------------------------
# Hilfen
# ----------------------------------------------------------------------

def dst_key(dst: str) -> str:
    """Schluessel eines Ziels: Windows-Pfade sind case-insensitiv."""
    return os.path.normcase(os.path.abspath(dst))


def current_host() -> str:
    """Rechnername — dieselbe Regel wie artist_activity._host_id."""
    raw = os.environ.get("COMPUTERNAME") or socket.gethostname() or "host"
    return re.sub(r"[^A-Za-z0-9_-]", "_", raw).upper() or "HOST"


def _history_path(path) -> Path:
    return Path(path) if path is not None else Path(EXPORT_HISTORY_FILE)


def _naive(dt: datetime) -> datetime:
    """Zeitzonen-behaftete Zeiten in lokale naive umrechnen (vergleichbar)."""
    if dt.tzinfo is not None:
        return dt.astimezone().replace(tzinfo=None)
    return dt


def _parse_ts(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return _naive(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        # OverflowError: Zeit am Rand des Wertebereichs mit Zeitzone
        # ("0001-01-01T00:00:00+14:00") — astimezone() laeuft ueber. Die
        # Dateien der anderen Rechner sind Fremd-Input (Review 28.11.2026).
        return None


def _stamp(when: datetime | None = None) -> str:
    return _naive(when or datetime.now()).isoformat(timespec="seconds")


# Eine JSON-Zeile, lesbar mit Umlauten. Namen mit einzelnen Surrogaten (lassen
# sich nicht als UTF-8 schreiben) werden ASCII-escaped — json.loads liefert
# denselben String zurueck. Derselbe Helfer wie fuer config.json (Stufe int2).
_dumps = json_text


def _append_records(path: Path, records: list[dict], lock=None) -> None:
    """Haengt Datensaetze an (eine Zeile je Datensatz). Endet die Datei nicht
    mit einem Zeilenumbruch (abgebrochener Schreibvorgang), beginnt der neue
    Block auf einer eigenen Zeile — sonst ginge er mit der kaputten unter.
    Wirft OSError. lock: Sperre fuer diesen Schreibvorgang (Standard _LOCK,
    die der Exportliste; die geteilte Ablage schreibt ohne Sperre, siehe
    sync_shared)."""
    payload = "".join(_dumps(r) + "\n" for r in records).encode("utf-8")
    with (lock if lock is not None else _LOCK):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a+b") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            if size:
                f.seek(size - 1)
                if f.read(1) != b"\n":
                    payload = b"\n" + payload
                f.seek(0, os.SEEK_END)
            f.write(payload)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass


def _read_objects(path: Path) -> list[dict]:
    """Alle lesbaren JSON-Objekte der Datei, in Dateireihenfolge. Kaputte
    Zeilen werden uebersprungen. Fehlt die Datei: []. Andere Lesefehler
    (gesperrt, keine Rechte) -> OSError."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    out = []
    for bline in raw.splitlines():
        bline = bline.strip()
        if not bline:
            continue
        try:
            obj = json.loads(bline.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _is_header(obj: dict) -> bool:
    return "backfilled" in obj and not obj.get("dst")


def _entry_from_record(obj: dict) -> ExportEntry | None:
    if _is_header(obj):
        return None
    dst = obj.get("dst")
    if not isinstance(dst, str) or not dst.strip():
        return None
    filename = obj.get("filename")
    if not isinstance(filename, str) or not filename:
        filename = os.path.basename(dst)
    genre = obj.get("genre")
    ext = obj.get("ext")
    if not isinstance(ext, str) or not ext:
        ext = os.path.splitext(dst)[1]
    ts = obj.get("ts")
    source = obj.get("source")
    genre_tag = obj.get("genre_tag")
    return ExportEntry(
        ts=ts if isinstance(ts, str) else "",
        filename=filename,
        dst=dst,
        genre=genre if isinstance(genre, str) else "",
        ext=ext.lower(),
        overwritten=obj.get("overwritten") is True,
        source=source if isinstance(source, str) and source else SOURCE_EXPORT,
        genre_tag=genre_tag.strip() if isinstance(genre_tag, str) else "",
    )


def _tr(text: str) -> str:
    """t() lazy — core.i18n zieht PySide6.QtCore, dieses Modul bleibt Qt-frei."""
    try:
        from musicautomate.core.i18n import t
        return t(text)
    except Exception:
        return text


# ----------------------------------------------------------------------
# Schreiben
# ----------------------------------------------------------------------

def record_export(
    dst: str,
    *,
    filename: str,
    genre: str,
    src: str | None,
    overwritten: bool,
    genre_tag: str | None = None,
    path: Path | None = None,
    when: datetime | None = None,
    on_error=None,
) -> bool:
    """Einen erfolgreichen Export anhaengen. Wirft NIE: ein Fehler (Datei
    gesperrt, keine Rechte, Platte voll) landet bei on_error(exc), falls
    gegeben — der Exporter loggt ihn. True = geschrieben. genre = der
    Library-Ordner, genre_tag = das Genre laut Tag (optionales Feld, nur
    geschrieben, wenn gegeben)."""
    try:
        absolute = os.path.abspath(dst)
        size = mtime_ns = None
        try:
            st = os.stat(absolute)
            size, mtime_ns = st.st_size, st.st_mtime_ns
        except OSError:
            pass
        record = {
            "v": VERSION,
            "ts": _stamp(when),
            "host": current_host(),
            "filename": filename or os.path.basename(absolute),
            "src": os.path.abspath(src) if src else None,
            "dst": absolute,
            "genre": genre or "",
            "ext": os.path.splitext(absolute)[1].lower(),
            "overwritten": bool(overwritten),
            "size": size,
            "mtime_ns": mtime_ns,
            "source": SOURCE_EXPORT,
        }
        if isinstance(genre_tag, str) and genre_tag.strip():
            record["genre_tag"] = genre_tag.strip()
        _append_records(_history_path(path), [record])
        return True
    except Exception as exc:
        if on_error is not None:
            try:
                on_error(exc)
            except Exception:
                pass
        return False


# ----------------------------------------------------------------------
# Lesen
# ----------------------------------------------------------------------

def load(path: Path | None = None) -> list[ExportEntry]:
    """Alle Datensaetze in Dateireihenfolge (ohne Kopfzeile). Kaputte Zeilen
    und eine unlesbare Datei ergeben keine Eintraege statt eines Fehlers."""
    try:
        objs = _read_objects(_history_path(path))
    except OSError:
        return []
    return [e for e in map(_entry_from_record, objs) if e is not None]


def latest_by_dst(entries) -> dict[str, ExportEntry]:
    """Juengster Eintrag je Ziel (Schluessel dst_key). Gleiche Zeit: der
    spaetere in der Liste gewinnt. Ohne lesbare Zeit zaehlt der Eintrag als
    aeltester."""
    best: dict[str, ExportEntry] = {}
    best_when: dict[str, datetime] = {}
    for entry in entries:
        key = dst_key(entry.dst)
        when = _parse_ts(entry.ts) or datetime.min
        if key not in best or when >= best_when[key]:
            best[key] = entry
            best_when[key] = when
    return best


def pending_entries(
    library_dir: str,
    *,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
    path: Path | None = None,
    backfill: bool = True,
    log_file: Path | None = None,
    log=None,
    on_missing=None,
) -> tuple[list[ExportEntry], list[ExportEntry]]:
    """(mp3, andere): die juengsten Eintraege je Ziel aus den letzten `days`
    Tagen, deren Datei es noch gibt — nach Exportzeit sortiert, aelteste
    zuerst. Fehlt eine Datei, aber liegt sie im selben Ordner umbenannt
    (_RenameFinder; ein Listing je Ordner mit fehlenden Dateien, nicht je
    Eintrag), kommt der Eintrag mit dem NEUEN Pfad und Namen (dst, filename)
    zurueck; zeigen zwei Eintraege so auf eine Datei, zaehlt der juengste.
    Sonst (verschoben/konvertiert/geloescht) wird sie einmal pro Prozess an
    on_missing(entry) gemeldet und dann ignoriert.

    backfill=True: vorher einmalig die Export-Zeilen des App-Logs uebernehmen
    (backfill_from_log mit log_file, Default LOG_FILE; log wie dort)."""
    if backfill and library_dir:
        backfill_from_log(
            log_file if log_file is not None else LOG_FILE, library_dir, path, log=log,
        )
    entries = load(path)
    latest = latest_by_dst(entries)
    cutoff = (_naive(now) if now is not None else datetime.now()) - timedelta(days=days)
    found: list[ExportEntry] = []
    missing: list[tuple[str, ExportEntry]] = []
    for key, entry in latest.items():
        when = _parse_ts(entry.ts)
        if when is None or when < cutoff:
            continue
        if os.path.isfile(entry.dst):
            found.append(entry)
        else:
            missing.append((key, entry))
    if missing:
        # Umbenannt im selben Ordner (02.12.2026)? Kandidaten-Ausschluss ueber
        # ALLE aufgezeichneten Ziele, auch die ausserhalb des Zeitfensters.
        renames = _RenameFinder(e.dst for e in entries)
        listings: dict[str, list[str] | None] = {}
        resolved = False
        for key, entry in missing:
            folder = os.path.dirname(entry.dst)
            folder_key = _folder_key(folder)
            if folder_key not in listings:
                listings[folder_key] = _listing(folder)
            new_name = renames.find(folder, os.path.basename(entry.dst), listings[folder_key])
            if new_name is not None:
                found.append(replace(entry, dst=os.path.join(folder, new_name), filename=new_name))
                resolved = True
                continue
            with _LOCK:
                first = key not in _REPORTED_MISSING
                _REPORTED_MISSING.add(key)
            if first and on_missing is not None:
                try:
                    on_missing(entry)
                except Exception:
                    pass
        if resolved:
            # Zwei aufgezeichnete Namen desselben Tracks, eine Datei: einmal
            # (der juengste) — autocue bekaeme sie sonst doppelt.
            found = list(latest_by_dst(found).values())
    mp3 = [e for e in found if e.ext == ".mp3"]
    other = [e for e in found if e.ext != ".mp3"]
    mp3.sort(key=lambda e: _parse_ts(e.ts))
    other.sort(key=lambda e: _parse_ts(e.ts))
    return mp3, other


# ----------------------------------------------------------------------
# Einmalige Uebernahme aus dem App-Log
# ----------------------------------------------------------------------

def _decode_log_line(bline: bytes) -> str:
    try:
        return bline.decode("utf-8")
    except UnicodeDecodeError:
        return bline.decode("cp1252", errors="replace")


def parse_export_log(raw: bytes, library_dir: str) -> dict[str, dict]:
    """Export-Zeilen des App-Logs -> {dst_key: {"ts", "filename", "genre",
    "dst", "overwritten"}}, je Ziel die juengste Zeile. Nur Ziele genau eine
    Genre-Ebene unter library_dir (kein Pfad-Trick ueber Dateiname/Genre).
    Prueft NICHT, ob die Dateien existieren."""
    lib = os.path.abspath(library_dir)
    lib_key = os.path.normcase(lib)
    found: dict[str, dict] = {}
    for bline in raw.splitlines():
        if b"[Export] " not in bline:
            continue
        m = _LOG_EXPORT_LINE_RE.match(_decode_log_line(bline))
        if not m:
            continue
        filename = m.group("filename")
        genre = m.group("genre").strip()
        if (not filename.strip() or "/" in filename or "\\" in filename
                or genre in ("", ".", "..")):
            continue
        dst = os.path.abspath(os.path.join(lib, genre, filename))
        if os.path.normcase(os.path.dirname(os.path.dirname(dst))) != lib_key:
            continue
        ts = m.group("ts").replace(" ", "T")
        key = dst_key(dst)
        prev = found.get(key)
        if prev is None or ts >= prev["ts"]:
            found[key] = {
                "ts": ts,
                "filename": filename,
                "genre": genre,
                "dst": dst,
                "overwritten": m.group("verb") in _OVERWRITE_VERBS,
            }
    return found


def is_backfilled(path: Path | None = None) -> bool:
    """Hat die Exportliste schon die Kopfzeile der Log-Uebernahme?"""
    try:
        return any(_is_header(o) for o in _read_objects(_history_path(path)))
    except OSError:
        return False


def backfill_from_log(
    log_file: Path,
    library_dir: str,
    path: Path | None = None,
    *,
    log=None,
) -> int:
    """Einmalig die Export-Zeilen des App-Logs in die Exportliste uebernehmen
    (nur Ziele, die es noch gibt). Liefert die Zahl der uebernommenen Tracks;
    0, wenn schon geschehen (idempotent ueber die Kopfzeile) oder gerade nicht
    moeglich (Exportliste/Log unlesbar, library_dir fehlt — dann bleibt die
    Uebernahme fuer spaeter offen). Ein fehlendes Log zaehlt als leer.
    log(msg): optional, meldet einen erfolgten Lauf."""
    hist = _history_path(path)
    if not library_dir or not os.path.isdir(library_dir):
        return 0

    def _known(objs) -> set[str]:
        return {
            dst_key(o["dst"]) for o in objs
            if isinstance(o.get("dst"), str) and o.get("dst").strip()
        }

    # Alles Langsame OHNE die Sperre der Exportliste (28.11.2026): das Log
    # lesen und je Ziel das Dateisystem fragen (Cloud-Laufwerk). Mit Sperre wartete
    # record_export eines laufenden Exports so lange — und ein in dieser Zeit
    # abgewuergter Worker (stop_workers -> terminate) liesse sie fuer immer
    # belegt. Unter der Sperre wird danach nur noch neu geprueft und angehaengt.
    try:
        objs = _read_objects(hist)
    except OSError:
        return 0
    if any(_is_header(o) for o in objs):
        return 0
    try:
        raw = Path(log_file).read_bytes()
    except FileNotFoundError:
        raw = b""
    except OSError:
        return 0
    found = parse_export_log(raw, library_dir)
    known_before = _known(objs)
    existing = {
        key for key, item in found.items()
        if key not in known_before and os.path.isfile(item["dst"])
    }
    with _LOCK:
        try:
            objs = _read_objects(hist)
        except OSError:
            return 0
        if any(_is_header(o) for o in objs):
            return 0   # inzwischen hat ein anderer Thread uebernommen
        known = _known(objs)
        host = current_host()
        records = []
        for key, item in sorted(found.items(), key=lambda kv: kv[1]["ts"]):
            if key in known or key not in existing:
                continue
            records.append({
                "v": VERSION,
                "ts": item["ts"],
                "host": host,
                "filename": item["filename"],
                "src": None,
                "dst": item["dst"],
                "genre": item["genre"],
                "ext": os.path.splitext(item["dst"])[1].lower(),
                "overwritten": item["overwritten"],
                "size": None,
                "mtime_ns": None,
                "source": SOURCE_LOG_BACKFILL,
            })
        header = {"v": VERSION, "backfilled": _stamp(), "n": len(records), "found": len(found)}
        try:
            _append_records(hist, [header] + records)
        except OSError:
            return 0
    if log is not None:
        try:
            log(_tr("Exportliste aus dem Log übernommen: {n} Tracks.").format(n=len(records)))
        except Exception:
            pass
    return len(records)


# ----------------------------------------------------------------------
# Verlauf (Export-Seite, 28.11.2026): geteilte Ablage und Zeilen der Ansicht
# ----------------------------------------------------------------------

SHARED_DIR_NAME = ".musicautomate"
HISTORY_SUBDIR = "export_history"
# "off" (oder "0"/"none"/leer) schaltet die geteilte Ablage ab; ein Pfad
# ersetzt <music_dir>/.musicautomate/export_history.
HISTORY_DIR_ENV = "MUSICAUTOMATE_HISTORY_DIR"
# Schalter des Artist-Trackers (core/artist_activity.ACTIVITY_DIR_ENV). Ist er
# gesetzt, laeuft der Prozess in einer umgebogenen Umgebung (Test-Suite, deren
# Kindprozesse) — dann nie in den echten music_dir schreiben.
_ACTIVITY_DIR_ENV = "MUSICAUTOMATE_ACTIVITY_DIR"
_OFF_VALUES = ("", "off", "0", "none")
# Platzhalter "nicht uebergeben" (None heisst: ausdruecklich ohne geteilte Ablage).
_AUTO = object()
# Um die geteilte Ablage liegt bewusst KEINE Sperre (28.11.2026):
# sie liegt ggf. auf einem Cloud-Laufwerk (Sekunden Latenz moeglich), und ein Verlaufs-Worker,
# der dort haengt, wird beim Sprachwechsel abgewuergt (stop_workers ->
# terminate) — eine in dem Moment gehaltene Sperre bliebe fuer immer belegt.
# Mit _LOCK hinge danach jeder Export in record_export, mit einer eigenen
# wartenden Sperre das Spiegeln des Exporters, mit einer nicht-wartenden fiele
# das Spiegeln bis zum Neustart still aus. Stattdessen ist das Spiegeln so
# gebaut, dass Gleichzeitigkeit nichts kaputt macht (siehe sync_shared).


@dataclass(frozen=True)
class HistoryRow:
    """Eine Zeile des Verlaufs: EIN Export (auch der aeltere von zweien auf
    dasselbe Ziel)."""
    ts: str            # ISO, lokale Zeit; "" oder unlesbar = unbekannt
    filename: str      # Dateiname (umbenannt gefunden: der NEUE)
    genre: str
    dst: str           # Ziel, wie es der exportierende Rechner aufgezeichnet hat
    path: str          # Ort der Datei auf DIESEM Rechner (siehe local_path; umbenannt: der neue)
    host: str          # Rechner, der exportiert hat ("" = unbekannt)
    overwritten: bool
    source: str        # "export" | "log_backfill"
    exists: bool | None   # liegt die Datei noch dort? None = nicht geprueft/pruefbar
    # Von einem ANDEREN Rechner exportiert (host bekannt, nicht dieser): fehlt
    # die Datei hier, heisst das "nicht in dieser Library", nicht "verschoben"
    # (z. B. ist die Library eines Rechners eine Einweg-Sicherung, ein anderer hat eine eigene).
    foreign: bool = False
    # Umbenannt (02.12.2026): die aufgezeichnete Datei fehlt, im selben Ordner
    # liegt sie unter neuem Namen (filename/path = neu, exists=True). Hier der
    # aufgezeichnete Dateiname; "" = nicht umbenannt.
    renamed_from: str = ""
    # Volles Genre (04.12.2026): das Genre der Datei, wenn es nicht der
    # Ordner ist ("Techno Peak" im Ordner "Techno") — aufgezeichnet oder aus
    # dem Tag gelesen (file_genre). "" = der Ordner ist das Genre.
    genre_tag: str = ""

    @property
    def when(self) -> datetime | None:
        return _parse_ts(self.ts)

    @property
    def shown_genre(self) -> str:
        """Das Genre der Spalte (Anzeige, Sortieren, Suchen)."""
        return self.genre_tag or self.genre

    @property
    def renamed_note(self) -> str:
        """Tooltip einer umbenannt wiedergefundenen Datei (t() beim Aufruf —
        nach einem Sprachwechsel stimmt er sofort); "" sonst."""
        if not self.renamed_from:
            return ""
        return _tr("Umbenannt (aufgezeichnet als: {name})").format(name=self.renamed_from)


def _music_dir() -> str:
    """music_dir aus der Config (eigene Funktion: in Tests patchbar)."""
    from musicautomate.core.config import Config
    return (Config().get("music_dir") or "").strip()


def resolve_shared_dir() -> Path | None:
    """Ordner der geteilten Verlaufs-Dateien — None = nur die Liste dieses
    Rechners. Standard: <music_dir>/.musicautomate/export_history, neben dem
    Artist-Tracker (newTracks kann per Sync-Dienst, z. B. ein Cloud-Laufwerk, zwischen
    Rechnern synchronisiert sein). Prueft, ob es music_dir gibt (Dateisystem!) — nur aus
    einem Worker-Thread rufen."""
    override = os.environ.get(HISTORY_DIR_ENV)
    if override is not None:
        if override.strip().lower() in _OFF_VALUES:
            return None
        return Path(override)
    if os.environ.get(_ACTIVITY_DIR_ENV) is not None:
        return None
    try:
        music_dir = _music_dir()
    except Exception:
        return None
    if not music_dir or not os.path.isdir(music_dir):
        return None
    return Path(music_dir) / SHARED_DIR_NAME / HISTORY_SUBDIR


def _fold_path(value: str) -> str:
    """Vergleichsform eines Pfads ueber Rechner hinweg: Trenner egal, casefold
    (der Datensatz eines Windows-Rechners soll auch dort als derselbe gelten,
    wo os.path ihn nicht zerlegen kann)."""
    return re.sub(r"[\\/]+", "/", value).casefold()


def _record_key(obj: dict) -> tuple | None:
    """Identitaet eines Datensatzes (Rechner, Zeit, Ziel) — None fuer die
    Kopfzeile und alles ohne Ziel."""
    dst = obj.get("dst")
    if _is_header(obj) or not isinstance(dst, str) or not dst.strip():
        return None
    ts = obj.get("ts")
    host = obj.get("host")
    return (
        host if isinstance(host, str) else "",
        ts if isinstance(ts, str) else "",
        _fold_path(dst),
    )


def _unhide_shared_root(shared_dir: Path) -> None:
    """.musicautomate sichtbar halten (best effort): ein Sync-Client laedt nichts
    unterhalb eines versteckten Ordners hoch (siehe
    artist_activity._unhide_on_windows) — ein vom alten Artist-Tracker
    versteckter Ordner wird hier wieder sichtbar."""
    try:
        from musicautomate.core.artist_activity import _unhide_on_windows
        if Path(shared_dir).parent.name == SHARED_DIR_NAME:
            _unhide_on_windows(Path(shared_dir).parent)
    except Exception:
        pass


def sync_shared(path: Path | None = None, shared_dir=_AUTO, *, on_error=None) -> int:
    """Die Datensaetze dieses Rechners in die geteilte Ablage spiegeln:
    <shared_dir>/<RECHNER>.jsonl bekommt angehaengt, was in der Exportliste
    steht und dort noch fehlt (Vergleich ueber Rechner+Zeit+Ziel). Jeder
    Rechner schreibt NUR seine eigene Datei — keine Sync-Konflikte.

    Holt damit auch nach, was ein frueherer Lauf nicht schreiben konnte
    (Cloud-Laufwerk weg, Schreibabbruch: eine halbe Zeile zaehlt beim Lesen nicht).
    Liefert die Zahl der angehaengten Datensaetze. Wirft NIE: ein Fehler
    landet bei on_error(exc), falls gegeben. shared_dir: Standard
    resolve_shared_dir(); None = keine geteilte Ablage (0).

    Ohne Sperre, also nie hinter einem anderen Spiegeln wartend (Export-Thread
    und Verlaufs-Worker koennen zugleich hier sein). Schlimmstenfalls haengen
    zwei gleichzeitige Aufrufe dieselben Datensaetze an: beim Lesen faellt
    Doppeltes ueber den Schluessel zusammen (_all_records), der naechste
    Aufruf sieht sie als vorhanden. Verschraenkten sich zwei Schreibvorgaenge
    je zu einer kaputten Zeile, zaehlt sie nicht — die Datensaetze kommen
    beim naechsten Spiegeln erneut."""
    try:
        if shared_dir is _AUTO:
            shared_dir = resolve_shared_dir()
        if shared_dir is None:
            return 0
        shared_dir = Path(shared_dir)
        # Vor jedem fruehen Ausstieg: auch ohne Neues muss ein versteckter
        # Ordner sichtbar werden, sonst laedt der Sync-Client den Spiegel nie hoch.
        _unhide_shared_root(shared_dir)
        target = shared_dir / f"{current_host()}.jsonl"
        # Die eigene Liste ohne _LOCK lesen: haengt der Export gerade an,
        # fehlt hoechstens dessen letzte (halbe) Zeile — sie kommt beim
        # naechsten Spiegeln mit.
        local = [o for o in _read_objects(_history_path(path)) if _record_key(o) is not None]
        if not local:
            return 0
        known = {_record_key(o) for o in _read_objects(target)}
        missing: list[dict] = []
        for obj in local:
            key = _record_key(obj)
            if key in known:
                continue
            known.add(key)
            missing.append(obj)
        if not missing:
            return 0
        _append_records(target, missing, lock=contextlib.nullcontext())
        return len(missing)
    except Exception as exc:
        if on_error is not None:
            try:
                on_error(exc)
            except Exception:
                pass
        return 0


def local_path(dst: str, library_dir: str | None) -> str:
    """Wo die Datei eines Datensatzes auf DIESEM Rechner liegt. Ein Ziel in
    der hiesigen Library bleibt, wie es ist; sonst (anderer Rechner mit
    anderem Library-Pfad, Library umgezogen) dieselbe Stelle in der hiesigen
    Library: <library_dir>/<Genre-Ordner>/<Datei>. Rein rechnerisch, ohne
    Dateisystem."""
    if not library_dir:
        return dst
    lib = _fold_path(os.path.abspath(library_dir)).rstrip("/")
    if _fold_path(dst).startswith(lib + "/"):
        return dst
    parts = [p for p in re.split(r"[\\/]+", dst) if p]
    # Ohne brauchbaren Genre-Ordner nichts umsetzen: "Q:\\a.mp3" ergaebe den
    # laufwerksrelativen Pfad "Q:a.mp3", ".." einen Sprung aus der Library.
    if (len(parts) < 2 or parts[-2] in (".", "..") or parts[-1] in (".", "..")
            or ":" in parts[-2]):
        return dst
    return os.path.join(library_dir, parts[-2], parts[-1])


def _listing(directory: str, stats: dict | None = None) -> list[str] | None:
    """Die echten Dateinamen eines Ordners (EIN Listing; die Identitaet einer
    umbenannten Datei braucht sie, nicht nur die normcase-Form). Leere Liste,
    wenn es den Ordner nicht gibt; None, wenn er sich nicht lesen laesst.

    stats (04.12.2026, Merker der Genre-Tags): bekommt je Datei
    {normcase-Name: (Groesse, Aenderungszeit ns)} aus demselben Listing —
    unter Windows liefert os.scandir beides ohne eigenen Aufruf je Datei.
    Eine Datei, deren Stand sich nicht lesen laesst, fehlt dort einfach."""
    try:
        with os.scandir(directory) as it:
            if stats is None:
                return [entry.name for entry in it]
            names = []
            for entry in it:
                names.append(entry.name)
                try:
                    st = entry.stat()
                    stats[os.path.normcase(entry.name)] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    pass
            return names
    except (FileNotFoundError, NotADirectoryError):
        return []
    except (OSError, ValueError):
        # ValueError: NUL-Zeichen im Pfad eines fremden Datensatzes.
        return None


# ----------------------------------------------------------------------
# Umbenannte Dateien wiederfinden (02.12.2026)
# ----------------------------------------------------------------------

def _identity(filename: str) -> tuple | None:
    """Welcher Track ein Library-Dateiname ist: (Endung klein, Artists als
    Menge, Woerter des Basistitels, Mix) — None ohne 'Artist - Titel'.

    Die Regeln des Library-Abgleichs (core/library_index): Artists einzeln
    ('A & B' == 'B, A'; auch 'feat.' trennt) und normalisiert (_clean:
    Gross/Klein, Satzzeichen); der Basistitel WORTGLEICH (Faltung wie _title_words:
    Gross/Klein, Akzente, Apostrophe egal, kein Wort mehr oder weniger) und in
    derselben REIHENFOLGE (_title_word_sequence: 'Love Me' ist nicht 'Me Love',
    'Rock Roll' nicht 'Rock and Roll' — die sortierte Form des Abgleichs ordnete
    so eine andere Datei zu, 03.12.2026); der
    Mix exakt nach normalize_mix — split_mix versteht 'Titel - Techno Version'
    wie 'Titel (Techno Version)'. normalize_mix setzt 'Original Mix' gleich
    "kein Mix" (Beatport-Konvention: der Original Mix IST der Track): fuer die
    Identitaet einer Datei richtig ('Titel.mp3' <-> 'Titel (Original
    Mix).mp3' ist dieselbe Aufnahme, der Library-Abgleich sieht sie genauso);
    'Extended Mix', 'Radio Edit', 'Techno Version' bleiben eigene Fassungen und
    fallen nie mit dem Original zusammen. Liegen beide Schreibweisen im Ordner,
    sind es zwei Treffer -> fehlt.
    library_index erst hier: es zieht core.i18n (PySide6.QtCore) und
    rapidfuzz — der Import dieses Moduls bleibt Qt-frei."""
    from musicautomate.core.library_index import (
        _clean, _title_word_sequence, normalize_mix, split_artist_names, split_artist_title, split_mix,
    )
    stem, ext = os.path.splitext(filename or "")
    artist, title = split_artist_title(stem)
    base, mix = split_mix(title)
    artists = frozenset(filter(None, (_clean(name) for name in split_artist_names(artist))))
    words = _title_word_sequence(base)
    if not ext or not artists or not words:
        return None
    return ext.lower(), artists, words, normalize_mix(mix)


def _folder_key(folder: str) -> str:
    """Vergleichsform eines Ordners (wie dst_key); ein unbrauchbarer Pfad
    eines fremden Datensatzes (NUL-Zeichen) bleibt, wie er ist."""
    try:
        return dst_key(folder)
    except (TypeError, ValueError):
        return folder


class _RenameFinder:
    """Findet zu einer fehlenden Datei die umbenannte im SELBEN Ordner.

    recorded: alle aufgezeichneten Ziele (Pfade auf diesem Rechner). Ein
    Kandidat, der selbst Ziel eines ANDEREN Exports ist, wird nie uebernommen
    (sonst stuende ein fremder Export fuer diese Datei). Das Listing kommt vom
    Aufrufer — hier kein Dateisystem-Zugriff; die Identitaet jedes Namens
    eines Ordners wird einmal berechnet."""

    def __init__(self, recorded):
        self._taken: dict[str, set[str]] = {}
        for path in recorded:
            self._taken.setdefault(_folder_key(os.path.dirname(path)), set()).add(
                os.path.basename(path).casefold())
        self._by_identity: dict[str, dict[tuple, list[str]]] = {}

    def find(self, folder: str, recorded_name: str, names) -> str | None:
        """Der neue Name der fehlenden Datei recorded_name in folder (names:
        das Listing von folder). None: kein oder mehr als ein Treffer, keine
        Identitaet ('Artist - Titel'), Listing fehlt/leer, oder der Treffer
        ist Ziel eines anderen aufgezeichneten Exports. Gezaehlt wird VOR
        diesem Ausschluss: zwei Treffer bleiben unklar, auch wenn einer davon
        ein eigener Export ist. Wirft nicht (Fremd-Input der anderen Rechner):
        ein Fehler heisst "fehlt", wie ohne diese Suche."""
        try:
            return self._find(folder, recorded_name, names)
        except Exception:
            return None

    def _find(self, folder: str, recorded_name: str, names) -> str | None:
        if not names:
            return None
        wanted = _identity(recorded_name)
        if wanted is None:
            return None
        key = _folder_key(folder)
        index = self._by_identity.get(key)
        if index is None:
            index = {}
            for name in names:
                found = _identity(name)
                if found is not None:
                    index.setdefault(found, []).append(name)
            self._by_identity[key] = index
        hits = index.get(wanted, ())
        if len(hits) != 1:
            return None
        hit = hits[0]
        folded = hit.casefold()
        # Nur die Schreibweise des EIGENEN Ziels geaendert: kein anderer Export.
        if folded != recorded_name.casefold() and folded in self._taken.get(key, ()):
            return None
        return hit


def _all_records(path: Path | None, shared_dir) -> list[dict]:
    """Datensaetze der eigenen Exportliste und aller Dateien der geteilten
    Ablage, jeder Datensatz einmal (der eigene Spiegel doppelt nichts)."""
    objs: list[dict] = []
    try:
        objs.extend(_read_objects(_history_path(path)))
    except OSError:
        pass
    if shared_dir is not None:
        try:
            files = sorted(Path(shared_dir).glob("*.jsonl"))
        except OSError:
            files = []
        for file in files:
            try:
                objs.extend(_read_objects(file))
            except OSError:
                continue
    out: list[dict] = []
    seen: set[tuple] = set()
    for obj in objs:
        key = _record_key(obj)
        if key is None or key in seen:
            continue
        seen.add(key)
        out.append(obj)
    return out


# Volles Genre (04.12.2026): gelesene Genre-Tags je Datei-Stand
# (normcase-Pfad, Groesse, Aenderungszeit) -> Tag oder None. Nur im Speicher,
# nie zurueck auf die Platte. Gegenpruefung 04.12.2026: bei voller Grenze
# wird der am laengsten unbenutzte Eintrag EINZELN verdraengt (vorher:
# clear() — ab 5000 Eintraegen las jedes Laden alles neu). Ein Eintrag ist
# ein kurzer Text: 50000 (~15 MB im schlimmsten Fall) fasst eine grosse
# Library. Der Verlauf und die Auto-Cue-Tabelle (Genre ohne Waveform) teilen
# ihn.
_GENRE_TAG_CACHE: "OrderedDict[tuple, str | None]" = OrderedDict()
_GENRE_TAG_CACHE_MAX = 50000
_GENRE_TAG_LOCK = threading.Lock()
_NOT_CACHED = object()


def _genre_cache_key(path: str, size: int, mtime_ns: int) -> tuple:
    return (os.path.normcase(os.path.abspath(path)), int(size), int(mtime_ns))


def _cached_genre_tag(key: tuple):
    """Der gemerkte Tag zu key (zaehlt als Benutzung) oder _NOT_CACHED.
    Kein Dateizugriff."""
    with _GENRE_TAG_LOCK:
        if key not in _GENRE_TAG_CACHE:
            return _NOT_CACHED
        _GENRE_TAG_CACHE.move_to_end(key)
        return _GENRE_TAG_CACHE[key]


def _read_genre_tag(path: str, key: tuple) -> str | None:
    """Den Genre-Tag lesen (Exporter._read_tags) und unter key merken. Wirft
    nicht: Lesefehler, kein Tag, kaputter Tag -> None."""
    try:
        from musicautomate.core.exporter import Exporter
        tag = Exporter._read_tags(path)[0]
    except Exception:
        tag = None
    with _GENRE_TAG_LOCK:
        _GENRE_TAG_CACHE[key] = tag
        _GENRE_TAG_CACHE.move_to_end(key)
        while len(_GENRE_TAG_CACHE) > _GENRE_TAG_CACHE_MAX:
            _GENRE_TAG_CACHE.popitem(last=False)
    return tag


def _genre_tag(path: str, sig: tuple | None = None) -> str | None:
    """Der Genre-Tag einer Datei, gemerkt je Datei-Stand. sig = (Groesse,
    Aenderungszeit ns), wenn der Aufrufer sie schon hat (Ordner-Listing,
    stat des Waveform-Lesers) — sonst ein stat. Wirft nicht."""
    try:
        if sig is None:
            st = os.stat(path)
            sig = (st.st_size, st.st_mtime_ns)
        key = _genre_cache_key(path, sig[0], sig[1])
    except (OSError, ValueError, TypeError):
        return None
    tag = _cached_genre_tag(key)
    if tag is _NOT_CACHED:
        tag = _read_genre_tag(path, key)
    return tag


def _collection_folder(folder: str) -> bool:
    """Ist folder ein Sammelordner (Exporter.collection_folders)? Wirft nicht."""
    try:
        from musicautomate.core.exporter import Exporter
        return bool(folder) and folder.casefold() in Exporter.collection_folders()
    except Exception:
        return False


def _shown_in_folder(tag: str | None, folder: str) -> str:
    try:
        from musicautomate.core.exporter import Exporter
        return Exporter.genre_in_folder(tag, folder)
    except Exception:
        return folder


def file_genre(path: str, folder: str, sig: tuple | None = None) -> str:
    """Das Genre einer VORHANDENEN Library-Datei im Ordner folder: liegt sie
    in einem Sammelordner (Exporter.collection_folders, "Techno"), der
    Genre-Tag der Datei, wenn er in genau diesen Ordner fuehrt
    (Exporter.genre_in_folder); sonst — und fuer jeden anderen Ordner, OHNE
    die Datei anzufassen — der Ordnername. sig wie bei _genre_tag. Wirft
    nicht. Dateisystem: nur aus einem Worker-Thread rufen."""
    if not _collection_folder(folder):
        return folder
    return _shown_in_folder(_genre_tag(path, sig), folder)


def history_rows(
    library_dir: str | None = None,
    *,
    path: Path | None = None,
    shared_dir=_AUTO,
    check_exists: bool = True,
    cancel=None,
    on_rows=None,
) -> list[HistoryRow]:
    """Der Verlauf: alle AUFGEZEICHNETEN Exporte dieses Rechners und der
    anderen (geteilte Ablage), juengste zuerst; bei gleicher Sekunde der
    spaeter geschriebene zuerst, ohne lesbare Zeit ans Ende. Wirft nicht:
    unlesbare Dateien und kaputte Zeilen fehlen einfach. Aufgezeichnet wird
    seit 21.11.2026 jeder Export; aus der Zeit davor steht drin, was die
    Log-Uebernahme fand (je Ziel der juengste Export, nur noch vorhandene
    Dateien — siehe backfill_from_log).

    check_exists: nachsehen, ob die Dateien noch an ihrem Ort liegen — EIN
    Ordner-Listing je Genre-Ordner, nie ein Aufruf je Zeile (Cloud-Laufwerk). Liegt
    eine fehlende Datei im selben Ordner umbenannt (_RenameFinder, aus
    demselben Listing), zeigt die Zeile den neuen Namen und Ort, exists=True,
    renamed_from = der aufgezeichnete Name (dst bleibt das aufgezeichnete
    Ziel). Ist die Library selbst nicht erreichbar (Laufwerk nicht
    eingebunden), bleibt exists None statt alles als fehlend zu melden.
    Volles Genre (04.12.2026): genre_tag aus dem Datensatz; fehlt er, fuer
    vorhandene Dateien (exists True) in einem Sammelordner der Genre-Tag der
    Datei (file_genre) — nur mit check_exists. Groesse und Aenderungszeit
    (Schluessel des Merkers) kommen aus demselben Ordner-Listing; ein schon
    gemerkter Tag kostet keinen Dateizugriff.
    on_rows(rows) (Gegenpruefung 04.12.2026): muessen Tags erst GELESEN
    werden, kommen die Zeilen vorher einmal an on_rows — mit dem Ordner als
    Genre bzw. dem schon gemerkten Tag; danach wird gelesen, und die
    Rueckgabe traegt die gelesenen Genres (sonst dieselben Zeilen). Ohne
    Lesebedarf wird on_rows nicht gerufen.
    cancel(): bricht die
    Ordner-Listings und das Tag-Lesen ab (die Zeilen kommen trotzdem,
    exists None bzw. der Ordner als Genre).
    Dateisystem-Zugriffe — nur aus einem Worker-Thread rufen."""
    if shared_dir is _AUTO:
        shared_dir = resolve_shared_dir()
    records = _all_records(path, shared_dir)
    order = sorted(
        range(len(records)),
        key=lambda i: (_parse_ts(records[i].get("ts")) or datetime.min, i),
        reverse=True,
    )
    raw: list[tuple[ExportEntry, str, str]] = []
    for i in order:
        entry = _entry_from_record(records[i])
        if entry is None:
            continue
        host = records[i].get("host")
        raw.append((entry, host if isinstance(host, str) else "", local_path(entry.dst, library_dir)))

    listings: dict[str, list[str] | None] = {}
    # Groesse/Aenderungszeit je Datei, nur fuer Sammelordner (dort braucht
    # der Merker sie): {Ordner: {normcase-Name: (Groesse, mtime_ns)}}.
    sigs: dict[str, dict] = {}
    if check_exists and library_dir and not os.path.isdir(library_dir):
        check_exists = False
    if check_exists:
        for _entry, _host, where in raw:
            folder = os.path.dirname(where)
            if folder in listings:
                continue
            if cancel is not None and cancel():
                break
            stats = sigs[folder] = {} if _collection_folder(os.path.basename(folder)) else None
            listings[folder] = _listing(folder, stats)
    names = {folder: None if found is None else {os.path.normcase(n) for n in found}
             for folder, found in listings.items()}

    me = current_host()
    renames: _RenameFinder | None = None
    rows: list[HistoryRow] = []
    # Noch zu lesen: Pfad -> (Merker-Schluessel, Ordnername, [Zeilen-Index]).
    to_read: dict[str, tuple[tuple, str, list[int]]] = {}
    for entry, host, where in raw:
        folder = os.path.dirname(where)
        listing = names.get(folder)
        exists = None if listing is None else os.path.normcase(os.path.basename(where)) in listing
        filename, path, renamed_from = entry.filename, where, ""
        if exists is False:
            # Umbenannt im selben Ordner (02.12.2026)?
            if renames is None:
                renames = _RenameFinder(w for _e, _h, w in raw)
            new_name = renames.find(folder, os.path.basename(where), listings.get(folder))
            if new_name is not None:
                filename, path, renamed_from = new_name, os.path.join(folder, new_name), entry.filename
                exists = True
        genre_tag = entry.genre_tag
        folder_name = os.path.basename(folder)
        if not genre_tag and exists is True and sigs.get(folder) is not None:
            pending = to_read.get(path)
            if pending is not None:
                # Mehrere Exporte derselben Datei: einmal lesen.
                pending[2].append(len(rows))
            else:
                sig = sigs[folder].get(os.path.normcase(os.path.basename(path)))
                key = None
                if sig is not None:
                    try:
                        key = _genre_cache_key(path, sig[0], sig[1])
                    except (TypeError, ValueError):
                        key = None
                if key is not None:
                    tag = _cached_genre_tag(key)
                    if tag is _NOT_CACHED:
                        to_read[path] = (key, folder_name, [len(rows)])
                    else:
                        shown = _shown_in_folder(tag, folder_name)
                        if shown != folder_name:
                            genre_tag = shown
        if genre_tag == entry.genre:
            genre_tag = ""
        rows.append(HistoryRow(
            ts=entry.ts,
            filename=filename,
            genre=entry.genre,
            dst=entry.dst,
            path=path,
            host=host,
            overwritten=entry.overwritten,
            source=entry.source,
            exists=exists,
            foreign=bool(host) and host != me,
            renamed_from=renamed_from,
            genre_tag=genre_tag,
        ))

    if to_read and on_rows is not None:
        try:
            on_rows(list(rows))
        except Exception:
            pass
    # Erst alle Treffer des Merkers (oben, zaehlen als benutzt), dann lesen:
    # bei mehr Dateien als der Grenze verdraengt das Lesen nur die am
    # laengsten unbenutzten Eintraege, nicht die dieses Aufrufs.
    for path, (key, folder_name, indexes) in to_read.items():
        if cancel is not None and cancel():
            break
        shown = _shown_in_folder(_read_genre_tag(path, key), folder_name)
        if shown == folder_name:
            continue
        for i in indexes:
            if shown != rows[i].genre:
                rows[i] = replace(rows[i], genre_tag=shown)
    return rows


def load_history(
    library_dir: str | None,
    *,
    path: Path | None = None,
    shared_dir=_AUTO,
    log_file: Path | None = None,
    backfill: bool = True,
    sync: bool = True,
    check_exists: bool = True,
    cancel=None,
    log=None,
    on_error=None,
    on_rows=None,
) -> list[HistoryRow]:
    """Der eine Aufruf der Export-Seite (im Worker): einmalige Log-Uebernahme
    (backfill_from_log, idempotent), die eigenen Datensaetze in die geteilte
    Ablage spiegeln (sync_shared), dann history_rows. Die beiden Vorarbeiten
    duerfen scheitern — der Verlauf zeigt, was lesbar ist. log wie bei
    backfill_from_log, on_error wie bei sync_shared. cancel(): True (die
    Seite wird abgebaut) ueberspringt die beiden schreibenden Vorarbeiten
    und die Ordner-Listings. on_rows wie bei history_rows (die Zeilen,
    bevor Genre-Tags gelesen werden)."""
    def cancelled() -> bool:
        try:
            return bool(cancel is not None and cancel())
        except Exception:
            return False

    if cancelled():
        shared_dir = None if shared_dir is _AUTO else shared_dir
        backfill = sync = False
    if shared_dir is _AUTO:
        shared_dir = resolve_shared_dir()
    if backfill and library_dir:
        try:
            backfill_from_log(
                log_file if log_file is not None else LOG_FILE, library_dir, path, log=log,
            )
        except Exception:
            pass
    if sync and shared_dir is not None and not cancelled():
        sync_shared(path, shared_dir, on_error=on_error)
    return history_rows(
        library_dir, path=path, shared_dir=shared_dir, check_exists=check_exists, cancel=cancel,
        on_rows=on_rows,
    )
