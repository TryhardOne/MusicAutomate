"""Modul Auto-Cue: die Zeilen der Tabelle — reines Modell (11/2026).

Exportliste (MusicAutomates Exporte, MP3 und andere; der Dienst nimmt die
letzten 180 Tage, export_history.DEFAULT_DAYS) + status-Dokument von autocue
(Vertrag "autocue-ma/1"; mit --mit-ledger auch jeder Track, in den autocue
Cues geschrieben hat, "source": "ledger") -> EINE Zeile je Track (Row).
Dazu die natuerliche Reihenfolge, Filter, Zaehler, Badge-Texte, der Text der
Spalte "Hinweis" (note_text: aus den Feldern, nicht aus autocues deutschem
"message") und das Menue der zuruecknehmbaren Laeufe. Dazu die Hinweise
"last 32"/Raster aus dem vorschlag-Ergebnis eines Setz-Laufs (proposal_hints,
hint_text) — die Zeile traegt sie im Feld hints, der Dienst
haelt sie zwischen den Status-Laeufen.

Zuordnung: Schluessel = os.path.normcase(os.path.abspath(path)) — wie
export_history.dst_key und der Dienst (Gross/Klein und Trenner egal).
* Quelle "export", wenn der Track in der Exportliste steht, sonst "ledger".
* Genre: das des Exports, sonst der erste Ordner unter library_dir, sonst
  der Name des Elternordners (Row.genre = der ORDNER). Angezeigt wird
  display_genre (04.12.2026): das Genre laut Tag beim Export (genre_tag),
  sonst der Genre-Tag aus dem Lesen fuer die Waveform, wenn der Ordner ein
  Sammelordner ist und der Tag dorthin fuehrt, sonst der Ordner.
* Ein Export ohne Eintrag im Dokument: keine MP3 -> "kein_mp3" (MusicAutomate
  gibt autocue nur MP3s), sonst STATE_NOT_CHECKED ("ungeprueft": noch kein
  Status bzw. autocue kennt den Track nicht).
* Das tool-Objekt des Dokuments wird flach in die Zeile gelegt (tool_*).
* Reihenfolge: der juengste Export zuerst, wie der Verlauf der Export-Seite
  (ohne Export: wann Auto-Cue schrieb; ganz ohne Zeit ans Ende), dann der
  Name. Der Zustand spielt dafuer keine Rolle (Anforderung vom 01.12.2026:
  Standardsortierung ist der zuletzt verarbeitete Track zuerst, wie der
  Verlauf der Export-Seite; vorher: was zu tun ist zuerst).

Exportzeilen: dicts {path, exported_at, genre, filename, ext, overwritten}
(optional exists, genre_tag) — export_row() macht sie aus export_history.ExportEntry
(pending_entries) bzw. HistoryRow (history_rows) oder einem dict.

Keine Widgets, kein Prozess, keine Datei: nur Standardbibliothek, core.i18n.t
und core.autocue_view (Datum/Uhrzeit, Laufzeit). Texte entstehen beim Aufruf
(t() zur Zeichenzeit) — nach einem Sprachwechsel stimmen sie sofort.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Iterable, Mapping

from musicautomate.core.autocue_view import format_date, format_time, local_time, run_time
from musicautomate.core.i18n import DEFAULT_LANGUAGE, get_language, t

SOURCE_EXPORT = "export"
SOURCE_LEDGER = "ledger"

STATE_READY = "bereit"
STATE_WAITING = "wartet_auf_serato"
STATE_ERROR = "fehler"
STATE_MISSING = "fehlt"
STATE_HAS_CUES = "hat_cues"
STATE_DONE = "schon_bearbeitet"
STATE_EXCLUDED = "ausgeschlossen"
STATE_NOT_MP3 = "kein_mp3"
STATE_OUTSIDE = "ausserhalb"
STATE_NOT_CHECKED = "ungeprueft"
# Rangfolge der Zustaende (was zu tun ist bzw. klemmt zuerst) — fuer das
# Sortieren nach der Spalte "Zustand" (state_rank). Die natuerliche
# Reihenfolge der Tabelle haengt seit 01.12.2026 nicht mehr daran (natural_key).
STATE_ORDER = (
    STATE_READY, STATE_WAITING, STATE_ERROR, STATE_MISSING, STATE_HAS_CUES, STATE_DONE,
    STATE_EXCLUDED, STATE_NOT_MP3, STATE_OUTSIDE, STATE_NOT_CHECKED,
)
_STATE_RANK = {state: i for i, state in enumerate(STATE_ORDER)}

PROVENANCE_HAND = "hand"
PROVENANCE_TOOL = "tool"

# Tool-Status (autocue/corrections.py), die DU in Serato ausgeloest hast —
# wie autocue_view.USER_CORRECTIONS.
USER_CHANGES = frozenset({"korrigiert", "eigene_cues", "entfernt"})
PROBLEM_STATES = frozenset({STATE_MISSING, STATE_ERROR, STATE_NOT_MP3, STATE_OUTSIDE})
PROBLEM_TOOL_STATUSES = frozenset({"fehlt", "nicht_lesbar"})
CHANGE_KEYS = ("moved", "added", "deleted", "renamed", "nudged")

# Filter der Auswahl "Anzeigen:" (Schluessel, deutsche Beschriftung;
# uebersetzt: filter_label).
FILTER_ALL = "alle"
FILTERS: tuple[tuple[str, str], ...] = (
    (FILTER_ALL, "Alle"),
    ("bereit", "Bereit für Cues"),
    ("wartet", "Wartet auf Serato"),
    ("auto", "Mit Auto-Cues"),
    ("geaendert", "Von dir geändert"),
    ("hand", "Von dir gecuet"),
    ("erledigt", "Schon bearbeitet"),
    ("probleme", "Probleme"),
)

DASH = "—"
NEUTRAL = "neutral"
_EPOCH = datetime(1970, 1, 1)


# --------------------------------------------------------------------------- Datentypen


@dataclass(frozen=True)
class Row:
    """Eine Zeile der Tabelle: ein Track."""

    key: str  # normcase(abspath(path))
    path: str
    name: str  # Dateiname ohne .mp3 ("Artist - Title")
    genre: str
    exported_at: str | None  # ISO, lokale Zeit; None = nicht (im Zeitfenster) exportiert
    overwritten: bool
    source: str  # SOURCE_EXPORT | SOURCE_LEDGER
    state: str  # status-Zustand (STATE_ORDER) bzw. roh, wie autocue ihn nennt
    exists: bool
    grid: bool
    cues: int  # Hot-Cues jetzt in der Datei
    provenance: str | None  # None | "hand" | "tool"
    tool_status: str | None
    tool_run: str | None
    tool_written_at: str | None
    tool_origin: str | None
    tool_model: str | None
    tool_cues_written: int
    tool_label: bool
    tool_changes: tuple[int, int, int, int, int]  # moved, added, deleted, renamed, nudged
    message: str  # autocues deutscher Hinweis (bzw. unserer fuer kein_mp3); die Spalte baut note_text
    genre_tag: str = ""  # Genre laut Tag beim Export ("Techno Peak"); "" = unbekannt (siehe display_genre)
    # Hinweise aus dem vorschlag-Ergebnis des Setz-Laufs (der
    # Dienst haelt sie in ui_state.json): ((HINT_NO_LAST32,), (HINT_GRID, from_bar), ...)
    hints: tuple = ()

    @property
    def exported(self) -> bool:
        return self.source == SOURCE_EXPORT


@dataclass(frozen=True)
class RunChoice:
    """Ein Eintrag im Menue von "Zurücknehmen"."""

    run_id: str
    label: str
    enabled: bool  # undoable > 0
    is_default: bool  # juengster Lauf mit zuruecknehmbaren Tracks
    tooltip: str
    written: int = 0
    undoable: int = 0
    origin: str = ""  # roh (cli | backfill | musicautomate)
    when: datetime | None = None  # Ende des Laufs, lokale Zeit


# --------------------------------------------------------------------------- Hilfen


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(0, int(value))


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def row_key(path: Any) -> str:
    """Schluessel eines Pfads (wie export_history.dst_key)."""
    try:
        return os.path.normcase(os.path.abspath(os.fspath(path)))
    except (TypeError, ValueError):
        return str(path)


def display_time(iso: Any) -> str:
    """"21.11.2026 11:18" (deutsch) bzw. "2026-11-21 11:18" (englisch);
    UTC wird lokale Zeit. Ohne Zeit "—", unlesbar: der Text selbst."""
    when = local_time(iso)
    if when is None:
        return str(iso) if isinstance(iso, str) and iso.strip() else DASH
    return f"{format_date(when)} {format_time(when)}"


def sort_time(iso: Any) -> float:
    """Sekunden seit 1970 (lokal, naiv) zum Sortieren; ohne Zeit 0.0."""
    when = local_time(iso)
    return (when - _EPOCH).total_seconds() if when is not None else 0.0


def state_rank(state: Any) -> int:
    """Position in STATE_ORDER; Unbekanntes dahinter."""
    return _STATE_RANK.get(state, len(STATE_ORDER)) if isinstance(state, str) else len(STATE_ORDER)


def _strip_mp3(filename: str) -> str:
    return filename[:-4] if filename.lower().endswith(".mp3") else filename


def folder_genre(path: str, library_dir: str = "") -> str:
    """Erster Ordner unter library_dir, sonst der Name des Elternordners."""
    try:
        absolute = os.path.abspath(path)
    except (TypeError, ValueError):
        return ""
    if library_dir:
        try:
            lib = os.path.abspath(library_dir).rstrip("\\/")
        except (TypeError, ValueError):
            lib = ""
        prefix = os.path.normcase(lib) + os.sep
        if lib and os.path.normcase(absolute).startswith(prefix):
            parts = [p for p in absolute[len(prefix):].split(os.sep) if p]
            if len(parts) >= 2:
                return parts[0]
    return os.path.basename(os.path.dirname(absolute))


def export_row(entry: Any) -> dict | None:
    """Exportzeile {path, exported_at, genre, filename, ext, overwritten}
    (dazu exists und genre_tag, wenn bekannt) aus einem dict (path oder dst, exported_at
    oder ts), einer export_history.ExportEntry (dst, ts) oder einer
    HistoryRow (path = Ort auf diesem Rechner, ts, exists). None ohne Pfad."""

    def get(*names: str) -> Any:
        for name in names:
            value = entry.get(name) if isinstance(entry, Mapping) else getattr(entry, name, None)
            if value is not None and value != "":
                return value
        return None

    path = get("path", "dst")
    if not isinstance(path, str) or not path.strip():
        return None
    filename = get("filename")
    filename = filename if isinstance(filename, str) else os.path.basename(path)
    ext = get("ext")
    ext = ext.lower() if isinstance(ext, str) else os.path.splitext(path)[1].lower()
    genre = get("genre")
    exported_at = get("exported_at", "ts")
    row = {
        "path": path,
        "exported_at": exported_at if isinstance(exported_at, str) else None,
        "genre": genre if isinstance(genre, str) else "",
        "filename": filename,
        "ext": ext,
        "overwritten": get("overwritten") is True,
    }
    exists = get("exists")
    if isinstance(exists, bool):
        row["exists"] = exists
    genre_tag = get("genre_tag")
    if isinstance(genre_tag, str) and genre_tag.strip():
        row["genre_tag"] = genre_tag.strip()
    return row


# --------------------------------------------------------------------------- build_rows


def _tool_fields(tool: Any) -> dict[str, Any]:
    if not isinstance(tool, Mapping):
        return dict(tool_status=None, tool_run=None, tool_written_at=None, tool_origin=None,
                    tool_model=None, tool_cues_written=0, tool_label=False,
                    tool_changes=(0, 0, 0, 0, 0))
    changes = tool.get("changes")
    changes = changes if isinstance(changes, Mapping) else {}
    return dict(
        tool_status=_text(tool.get("status")),
        tool_run=_text(tool.get("run")),
        tool_written_at=_text(tool.get("written_at")),
        tool_origin=_text(tool.get("origin")),
        tool_model=_text(tool.get("model_version")),
        tool_cues_written=_int(tool.get("cues_written")),
        tool_label=tool.get("label") is True,
        tool_changes=tuple(_int(changes.get(name)) for name in CHANGE_KEYS),
    )


def _newest(row: Row) -> float:
    return sort_time(row.exported_at) if row.exported_at else sort_time(row.tool_written_at)


def natural_key(row: Row) -> tuple:
    """Sortierschluessel der natuerlichen Reihenfolge: der juengste Export
    zuerst (ohne Export: wann Auto-Cue schrieb), dann der Name."""
    return (-_newest(row), row.name.casefold(), row.key)


def build_rows(export_rows: Iterable[Any], files: Iterable[Any], library_dir: str = "") -> tuple[Row, ...]:
    """Exportzeilen (siehe export_row) + files des status-Dokuments -> eine
    Zeile je Track, natuerlich sortiert. Je Schluessel gewinnt der juengste
    Export bzw. der erste files-Eintrag (autocue listet die Liste zuerst)."""
    exports: dict[str, dict] = {}
    for raw in export_rows or ():
        row = export_row(raw)
        if row is None:
            continue
        key = row_key(row["path"])
        known = exports.get(key)
        if known is None or sort_time(row["exported_at"]) >= sort_time(known["exported_at"]):
            exports[key] = row
    items: dict[str, Mapping] = {}
    for item in files or ():
        if not isinstance(item, Mapping):
            continue
        path = item.get("path")
        if not isinstance(path, str) or not path.strip():
            continue
        items.setdefault(row_key(path), item)

    rows: list[Row] = []
    for key in list(exports) + [k for k in items if k not in exports]:
        export = exports.get(key)
        item = items.get(key)
        if export is not None:
            path = export["path"]
            name = _strip_mp3(export["filename"] or os.path.basename(path))
        else:
            path = os.path.normpath(str(item["path"]))
            name = _strip_mp3(os.path.basename(path))
        genre = (export or {}).get("genre") or folder_genre(path, library_dir)
        genre_tag = (export or {}).get("genre_tag") or ""
        if item is not None:
            state = item.get("state") if isinstance(item.get("state"), str) and item.get("state") \
                else STATE_NOT_CHECKED
            exists = item.get("exists") if isinstance(item.get("exists"), bool) else state != STATE_MISSING
            message = item.get("message") if isinstance(item.get("message"), str) else ""
            fields = dict(state=state, exists=exists, grid=item.get("grid") is True,
                          cues=_int(item.get("cues")), provenance=_text(item.get("provenance")),
                          message=message, **_tool_fields(item.get("tool")))
        else:
            exists = export.get("exists") is not False
            if export["ext"] != ".mp3":
                state, message = STATE_NOT_MP3, t("keine MP3 – Auto-Cue setzt Cues nur in MP3s")
            elif not exists:
                state, message = STATE_MISSING, ""
            else:
                state, message = STATE_NOT_CHECKED, ""
            fields = dict(state=state, exists=exists, grid=False, cues=0, provenance=None,
                          message=message, **_tool_fields(None))
        rows.append(Row(
            key=key, path=path, name=name, genre=genre,
            exported_at=export["exported_at"] if export is not None else None,
            overwritten=bool(export and export["overwritten"]),
            source=SOURCE_EXPORT if export is not None else SOURCE_LEDGER,
            genre_tag=genre_tag,
            **fields,
        ))
    rows.sort(key=natural_key)
    return tuple(rows)


def display_genre(row: Row, file_genre: Any = None) -> str:
    """Das Genre der Spalte "Genre" (04.12.2026: "Techno Peak" statt des
    Sammelordners "Techno"): das beim Export aufgezeichnete (genre_tag);
    sonst file_genre — der Genre-Tag der Datei, den das Lesen fuer die
    Waveform mitbringt —, wenn row.genre ein Sammelordner ist und der Tag in
    genau diesen Ordner fuehrt (Exporter.genre_in_folder); sonst row.genre.
    Exporter erst hier (zieht mutagen; Auto-Cue-Module bleiben beim Import
    leicht) und nur mit einem gelesenen Tag."""
    if row.genre_tag:
        return row.genre_tag
    if isinstance(file_genre, str) and file_genre.strip() and row.genre:
        try:
            from musicautomate.core.exporter import Exporter
            if row.genre.casefold() in Exporter.collection_folders():
                return Exporter.genre_in_folder(file_genre, row.genre)
        except Exception:
            pass
    return row.genre


# --------------------------------------------------------------------------- Badges und Texte


def state_badge(state: Any) -> tuple[str, str]:
    """(Label, Variante) der Spalte "Zustand"."""
    # "wartet auf Serato" wie der Filter: die laengste Badge bestimmte die
    # Breite der Spalte, und die Track-Spalte bekam den Rest (Review 29.11.2026).
    table = {
        STATE_READY: (t("bereit"), "neu"),
        STATE_WAITING: (t("wartet auf Serato"), "warn"),
        STATE_HAS_CUES: (t("hat Cues"), "ok"),
        STATE_DONE: (t("schon bearbeitet"), NEUTRAL),
        STATE_EXCLUDED: (t("ausgeschlossen"), NEUTRAL),
        STATE_MISSING: (t("fehlt"), "bad"),
        STATE_NOT_MP3: (t("kein MP3"), NEUTRAL),
        STATE_ERROR: (t("Fehler"), "bad"),
        STATE_OUTSIDE: (t("außerhalb der Library"), NEUTRAL),
        STATE_NOT_CHECKED: (t("nicht geprüft"), NEUTRAL),
    }
    return _lookup(table, state)


def provenance_badge(provenance: Any) -> tuple[str, str]:
    """(Label, Variante) der Spalte "Cues von"."""
    if provenance is None or provenance == "":
        return DASH, NEUTRAL
    table = {
        PROVENANCE_HAND: (t("du"), "orange"),
        PROVENANCE_TOOL: (t("Auto-Cue"), "ok"),
    }
    return _lookup(table, provenance)


def tool_badge(status: Any) -> tuple[str, str]:
    """(Label, Variante) der Spalte "Auto-Cue-Status" (tool.status); ohne
    Status leer."""
    if status is None or status == "":
        return "", NEUTRAL
    table = {
        "unveraendert": (t("unverändert"), "ok"),
        "korrigiert": (t("von dir korrigiert"), "orange"),
        "eigene_cues": (t("eigene Cues"), "orange"),
        "entfernt": (t("von dir gelöscht"), "warn"),
        "zurueckgenommen": (t("zurückgenommen"), NEUTRAL),
        "grid_geaendert": (t("Beatgrid geändert"), "warn"),
        "audio_ersetzt": (t("Audio ersetzt"), NEUTRAL),
        "fehlt": (t("fehlt"), "bad"),
        "nicht_lesbar": (t("nicht lesbar"), "bad"),
        "wartet_auf_serato_grid": (t("wartet auf Beatgrid"), "warn"),
    }
    return _lookup(table, status)


def live_badge(status: Any) -> tuple[str, str]:
    """(Label, Variante) fuer die Spalte "Zustand" waehrend eines Laufs:
    track-Ereignis von vorschlag (status) bzw. result von zurueck."""
    table = {
        # vorschlag --schreiben
        "geschrieben": (t("Cues gesetzt"), "ok"),
        "vorschlag": (t("Vorschlag"), NEUTRAL),  # Probelauf (gibt MusicAutomate nicht)
        "kein_vorschlag": (t("kein Vorschlag"), NEUTRAL),
        "nicht_geschrieben": (t("nicht geschrieben"), NEUTRAL),
        # zurueck
        "cues_zurueck": (t("zurückgenommen"), "ok"),
        "identisch": (t("schon zurückgenommen"), NEUTRAL),
        "schon": (t("schon zurückgenommen"), NEUTRAL),
        "von_dir_geaendert": (t("von dir geändert – bleibt"), "orange"),
    }
    if status in table:
        return table[status]
    # wartet_auf_serato, hat_cues, schon_bearbeitet, ausgeschlossen,
    # ausserhalb, fehler: wie der Zustand.
    return state_badge(status)


def origin_text(origin: Any) -> str:
    """Herkunft eines Laufs fuer Menschen."""
    if origin is None or origin == "":
        return DASH
    table = {
        "musicautomate": t("MusicAutomate"),
        "cli": t("Befehlszeile"),
        "backfill": t("nachgetragen"),
    }
    return table.get(origin, str(origin)) if isinstance(origin, str) else str(origin)


def _lookup(table: Mapping[str, tuple[str, str]], value: Any) -> tuple[str, str]:
    if isinstance(value, str) and value in table:
        return table[value]
    return ("" if value is None else str(value)), NEUTRAL


# --------------------------------------------------------------------------- Filter und Zaehler


def filter_label(key: str) -> str:
    """Uebersetzte Beschriftung eines Filters (ohne Zahl)."""
    table = {
        FILTER_ALL: t("Alle"),
        "bereit": t("Bereit für Cues"),
        "wartet": t("Wartet auf Serato"),
        "auto": t("Mit Auto-Cues"),
        "geaendert": t("Von dir geändert"),
        "hand": t("Von dir gecuet"),
        "erledigt": t("Schon bearbeitet"),
        "probleme": t("Probleme"),
    }
    return table.get(key, str(key))


def matches(row: Row, filter_key: str) -> bool:
    """Gehoert die Zeile zum Filter? Unbekannter Filter = alle."""
    if filter_key == "bereit":
        return row.state == STATE_READY
    if filter_key == "wartet":
        return row.state == STATE_WAITING
    if filter_key == "auto":
        return row.provenance == PROVENANCE_TOOL
    if filter_key == "geaendert":
        return row.tool_status in USER_CHANGES
    if filter_key == "hand":
        return row.provenance == PROVENANCE_HAND
    if filter_key == "erledigt":
        return row.state == STATE_DONE
    if filter_key == "probleme":
        return row.state in PROBLEM_STATES or row.tool_status in PROBLEM_TOOL_STATUSES
    return True


def filter_counts(rows: Iterable[Row]) -> dict[str, int]:
    """{Filter-Schluessel: Zahl der Zeilen} fuer jeden Filter."""
    rows = tuple(rows)
    return {key: sum(1 for row in rows if matches(row, key)) for key, _ in FILTERS}


def summary_text(rows: Iterable[Row]) -> str:
    """"120 Tracks · 80 exportiert · 40 aus Auto-Cue-Läufen" (der letzte
    Teil nur, wenn es Zeilen ohne Export gibt). Nach der HERKUNFT benannt:
    eine Ledger-Zeile hat nicht unbedingt (noch) Auto-Cues — zurueckgenommen,
    von dir geloescht, Datei fehlt (Review 29.11.2026: "nur mit Auto-Cues"
    passte nicht zum Filter "Mit Auto-Cues")."""
    rows = tuple(rows)
    total = len(rows)
    exported = sum(1 for row in rows if row.source == SOURCE_EXPORT)
    ledger = total - exported
    parts = [t("1 Track") if total == 1 else t("{n} Tracks").format(n=total)]
    if total:
        parts.append(t("{n} exportiert").format(n=exported))
    if ledger:
        parts.append(t("{n} aus Auto-Cue-Läufen").format(n=ledger))
    return " · ".join(parts)


# --------------------------------------------------------------------------- Spalte "Hinweis"
#
# Der Hinweis entsteht aus den FELDERN des status-Eintrags (state,
# provenance, tool.status, tool.changes, tool.label; contract_autocue_ma.md)
# mit t() — nicht aus autocues deutschem "message" (sonst stand im
# Englischen "bereit für Cues", "von dir geändert: 1 verschoben" usw.;
# Uebersetzungen vervollstaendigt am 29.11.2026). autocues Text zaehlt
# nur noch, wo die Felder nichts sagen: der Ordner eines ausgeschlossenen
# Tracks (steht nur im Text) und die Art eines Lesefehlers (state "fehler"
# ohne Unterart) — bekannte Fehlertexte werden uebersetzt, ein unbekannter
# bleibt, wie autocue ihn schreibt (besser als nichts).
#
# Leer bleibt der Hinweis, wo er nur wiederholen wuerde, was Zustand,
# "Cues von", "Auto-Cue-Status" und Cues schon sagen (bereit, ungeprueft,
# eigene Cues ohne Auto-Cue-Bezug, unveraenderte Auto-Cues) — sonst stand in
# fast jeder Zeile derselbe Satz und die Spalte nahm der Track-Spalte den
# Platz (Review 29.11.2026).

# Ordnername in autocues Text des Zustands "ausgeschlossen" (status.py:
# 'Ordner „samples“ wird nicht bearbeitet'). Welche Ordner ausgenommen sind,
# entscheidet autocue je Rechner (library.excluded_folders:
# "samples" ueberall, dazu die Ordner der Besitzerdatei nur auf dem Rechner
# des Besitzers); die App
# verdrahtet keinen Ordnernamen, sie zeigt den aus dem Text.
_EXCLUDED_FOLDER = re.compile(r"[„\"“”']([^„“”\"']+)[“”\"']")
# Lesefehler (state "fehler"), wie autocue sie schreibt (commands/status.py
# Lookup.scan + tag_error_text; vorschlag: predict.py, mit "Fehler: " davor).
# Zuruecknehmen: "  Fehler: ..." bzw. "  nicht wiederhergestellt: ..." (cli.py
# _restore / _conflict) — die Logzeile des Dienstes sagt "nicht
# zurückgenommen" schon selbst.
_ERROR_PREFIXES = ("Fehler: ", "nicht wiederhergestellt: ")
_ERR_VANISHED = "Datei während des Lesens verschwunden"
_ERR_LOCKED = "Datei nicht lesbar: in einem anderen Programm geöffnet oder keine Leserechte"
_ERR_UNREADABLE = "Datei nicht lesbar:"
_ERR_NOT_MP3 = "keine lesbare MP3-Datei"
_ERR_SERATO = "Serato-Daten beschädigt: in Serato neu analysieren"
# Schreib- und Zuruecknehm-Fehler (autocue/cli.py _describe, plan_write,
# _propose, _conflict; predict.py propose_file) — Review 29.11.2026: im
# Englischen stand sonst z. B. "not written – Datei ist schreibgeschützt ...".
_ERR_NOT_FOUND = "Datei nicht gefunden"
_ERR_READ_ONLY = "Datei ist schreibgeschützt oder in einem anderen Programm geöffnet"
_ERR_NO_WRITE_ACCESS = "kein Schreibzugriff auf "
_NOTHING_CHANGED = " – nichts geändert"
_ERR_VERIFY = "Prüfung nach dem Schreiben fehlgeschlagen, Original zurückgeschrieben:"
_ERR_FATAL = "SCHWERWIEGEND:"
_FATAL_SUFFIX = " – die Sicherung bleibt im Sicherungsordner"
_ERR_FILE = re.compile(r"Dateifehler(?: \((?P<file>.+?)\))?:(?P<detail>.*)\Z", re.S)
_ERR_REFUSED = ("Schreiben abgelehnt:", "Schreiben würde abgelehnt:")
_ERR_NO_PROPOSAL = "Vorschlag nicht möglich:"
_ERR_REWRITTEN = "autocue hat die Datei danach noch einmal beschrieben"
_REWRITTEN_HINT = "erst die neueren Sicherungen dieser Datei zurückspielen (neueste zuerst):"

# Hinweise "last 32" und Raster (Vertrag contract_autocue_ma_einrichtung.md 1 und 9):
# aus dem vorschlag-Ergebnis eines Setz-Laufs (cues [{slot, bar, ms, name,
# score}] — gibt es schon im alten autocue — und grid_check, nur im neuen).
# Gespeichert sprachfrei als Tupel; Text erst beim Zeichnen (hint_text).
HINT_NO_LAST32 = "kein_last32"
HINT_LAST32_UNSURE = "last32_unsicher"
HINT_GRID = "raster"  # (HINT_GRID, from_bar) — from_bar zaehlt wie autocue ab 0
LAST32 = "last 32"
FACTORY_MODEL_PREFIX = "werk-"
# Unter diesem Score gilt ein "last 32" des WERKSMODELLS als unsicher.
# Herkunft: Kreuzvalidierung des Werksmodells (04.12.2026) — "last 32" mit
# Score 0,25–0,50: knapp die Haelfte richtig, gut ein Drittel falscher Takt,
# der Rest auf Tracks ohne. Fuer andere Modelle nicht gemessen, deshalb dort kein "unsicher".
LAST32_UNSURE_BELOW = 0.5
HINT_SEPARATOR = " · "
GRID_DEVIATION = "abweichung"


def model_knows_last32(version: Any, named: Any) -> bool:
    """Kennt das Modell die Klasse "last 32"? model.named (neues autocue)
    entscheidet: Zaehler > 0. Fehlt named (altes autocue): nur das
    Werksmodell (Version "werk-...") kennt sie sicher."""
    if isinstance(named, Mapping):
        count = named.get(LAST32)
        return isinstance(count, int) and not isinstance(count, bool) and count > 0
    return isinstance(version, str) and version.startswith(FACTORY_MODEL_PREFIX)


def _named_cues(cues: Any) -> list[Mapping] | None:
    """Die Cue-Eintraege, wenn sie Namen tragen; sonst None (kein Urteil)."""
    if not isinstance(cues, list):
        return None
    found = [c for c in cues if isinstance(c, Mapping)]
    if not found or not all(isinstance(c.get("name"), str) for c in found):
        return None
    return found


def _bar(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def proposal_hints(item: Any, *, model_version: Any = None, model_named: Any = None) -> tuple:
    """Hinweise zu EINEM Eintrag des vorschlag-Ergebnisses: kein "last 32"
    (nur wenn das Modell die Klasse kennt), "last 32" unsicher (Score unter
    LAST32_UNSURE_BELOW, nur beim Werksmodell), Raster weicht ab
    (grid_check.state "abweichung" mit from_bar). Was die Felder nicht
    sicher sagen, ergibt keinen Hinweis — nie etwas Falsches."""
    if not isinstance(item, Mapping):
        return ()
    out: list[tuple] = []
    cues = _named_cues(item.get("cues"))
    if cues is not None and model_knows_last32(model_version, model_named):
        scores = [c.get("score") for c in cues if c.get("name") == LAST32]
        if not scores:
            out.append((HINT_NO_LAST32,))
        else:
            numbers = [s for s in scores if isinstance(s, (int, float)) and not isinstance(s, bool)]
            factory = isinstance(model_version, str) and model_version.startswith(FACTORY_MODEL_PREFIX)
            if factory and numbers and max(numbers) < LAST32_UNSURE_BELOW:
                out.append((HINT_LAST32_UNSURE,))
    grid = item.get("grid_check")
    if isinstance(grid, Mapping) and grid.get("state") == GRID_DEVIATION:
        bar = _bar(grid.get("from_bar"))
        if bar is not None:
            out.append((HINT_GRID, bar))
    return tuple(out)


def hints_of(raw: Any) -> tuple:
    """Hinweise aus gespeichertem JSON (Listen) pruefen und als Tupel; alles
    Unbekannte faellt weg."""
    out: list[tuple] = []
    for entry in raw if isinstance(raw, (list, tuple)) else ():
        if not isinstance(entry, (list, tuple)) or not entry:
            continue
        kind = entry[0]
        if kind in (HINT_NO_LAST32, HINT_LAST32_UNSURE) and len(entry) == 1:
            out.append((kind,))
        elif kind == HINT_GRID and len(entry) == 2 and _bar(entry[1]) is not None:
            out.append((HINT_GRID, entry[1]))
    return tuple(out)


def hint_text(hints: Any) -> str:
    """Text der Hinweise, mit " · " hintereinander. Taktnummern ab 1 wie in
    Serato (autocue zaehlt ab 0; Vertrag Abschnitt 10)."""
    parts = []
    for hint in hints_of(hints):
        if hint[0] == HINT_NO_LAST32:
            parts.append(t("kein »last 32« gesetzt – in Serato prüfen"))
        elif hint[0] == HINT_LAST32_UNSURE:
            parts.append(t("»last 32« unsicher – in Serato prüfen"))
        else:
            parts.append(t("Raster passt etwa ab Takt {bar} nicht – in Serato prüfen").format(bar=hint[1] + 1))
    return HINT_SEPARATOR.join(parts)


def _shows_hints(row: Row) -> bool:
    """Die Hinweise gelten, solange Auto-Cues unveraendert in der Datei sind."""
    return bool(row.hints) and row.state == STATE_HAS_CUES and row.tool_status == "unveraendert"


def attach_hints(rows: Iterable[Row], by_key: Mapping[str, tuple]) -> tuple[Row, ...]:
    """Zeilen mit den Hinweisen je Schluessel (andere Zeilen unveraendert)."""
    return tuple(replace(row, hints=by_key[row.key]) if row.key in by_key else row for row in rows)


def note_tooltip(row: Row) -> str:
    """Tooltip der Spalte "Hinweis": der Text; bei einem Raster-Hinweis dazu,
    dass er aus dem Audio kommt und keine Gewissheit ist."""
    text = note_text(row)
    if _shows_hints(row) and any(h[0] == HINT_GRID for h in hints_of(row.hints)):
        return text + "\n" + t("Hinweis aus dem Audio, keine Gewissheit – Cues dort und kurz davor können "
                               "daneben liegen.")
    return text


def _changes_text(row: Row) -> str:
    """"1 verschoben, 2 neu" — die Aenderungen, die autocue als Korrektur
    zaehlt (verschoben, geloescht, neu, umbenannt; tool.changes)."""
    moved, added, deleted, renamed, _nudged = row.tool_changes
    parts = []
    if moved:
        parts.append(t("{n} verschoben").format(n=moved))
    if deleted:
        parts.append(t("{n} gelöscht").format(n=deleted))
    if added:
        parts.append(t("{n} neu").format(n=added))
    if renamed:
        parts.append(t("{n} umbenannt").format(n=renamed))
    return ", ".join(parts)


def _minor_text(row: Row) -> str:
    """Unveraenderte Auto-Cues mit Kleinigkeiten: "nur leicht verschoben"
    (Farbe und Slot nennt tool.changes nicht)."""
    _moved, _added, _deleted, renamed, nudged = row.tool_changes
    parts = []
    if nudged:
        parts.append(t("leicht verschoben"))
    if renamed:
        parts.append(t("umbenannt"))
    return t("nur {what}").format(what=", ".join(parts)) if parts else ""


def _label_text(row: Row) -> str:
    """Bei einer Korrektur von dir: lernt autocue daraus (tool.label)?"""
    return t("Lernbeispiel") if row.tool_label else t("kein Lernbeispiel")


def _joined(*parts: str) -> str:
    return " – ".join(p for p in parts if p)


def _detail(text: str, prefix: str) -> str:
    """Was nach prefix kommt, ohne Klammern drumherum ("(mp3: ...)" -> "mp3: ...")."""
    detail = text[len(prefix):].strip()
    if detail.startswith("(") and detail.endswith(")"):
        detail = detail[1:-1].strip()
    return detail


def _known_error(text: str) -> str | None:
    """Ein bekannter Fehlertext von autocue uebersetzt (das technische Detail
    bleibt, wie es ist), sonst None."""
    if text.startswith(_ERR_VANISHED):
        return t("Datei beim Lesen verschwunden")
    if text.startswith(_ERR_LOCKED):
        return t("Datei nicht lesbar – in einem anderen Programm offen oder keine Leserechte")
    if text.startswith(_ERR_UNREADABLE):
        detail = _detail(text, _ERR_UNREADABLE)
        return t("Datei nicht lesbar ({detail})").format(detail=detail) if detail else t("Datei nicht lesbar")
    if text.startswith(_ERR_NOT_MP3):
        detail = _detail(text, _ERR_NOT_MP3)
        return t("keine lesbare MP3 ({detail})").format(detail=detail) if detail else t("keine lesbare MP3")
    if text.startswith(_ERR_SERATO):
        detail = _detail(text, _ERR_SERATO)
        if detail:
            return t("Serato-Daten beschädigt – in Serato neu analysieren ({detail})").format(detail=detail)
        return t("Serato-Daten beschädigt – in Serato neu analysieren")
    if text == _ERR_NOT_FOUND:
        return t("Datei nicht gefunden")
    if text.startswith(_ERR_READ_ONLY):
        return t("Datei schreibgeschützt oder in einem anderen Programm offen – nichts geändert")
    if text.startswith(_ERR_NO_WRITE_ACCESS):
        target = text[len(_ERR_NO_WRITE_ACCESS):].strip()
        if target.endswith(_NOTHING_CHANGED.strip()):
            target = target[:-len(_NOTHING_CHANGED.strip())].rstrip(" –")
        if target:
            return t("kein Schreibzugriff auf {file} – nichts geändert").format(file=target)
    if text.startswith(_ERR_VERIFY):
        detail = _detail(text, _ERR_VERIFY)
        if detail:
            return t("Prüfung nach dem Schreiben fehlgeschlagen – Original zurückgeschrieben ({detail})").format(
                detail=detail)
        return t("Prüfung nach dem Schreiben fehlgeschlagen – Original zurückgeschrieben")
    if text.startswith(_ERR_FATAL):
        detail = text[len(_ERR_FATAL):].strip()
        if detail.endswith(_FATAL_SUFFIX):
            detail = detail[:-len(_FATAL_SUFFIX)].strip()
        return t("SCHWERWIEGEND: {detail} – die Sicherung bleibt im Sicherungsordner").format(detail=detail)
    found = _ERR_FILE.match(text)
    if found:
        target, detail = (found.group("file") or "").strip(), found.group("detail").strip()
        if target:
            return t("Dateifehler bei {file}: {detail}").format(file=target, detail=detail)
        return t("Dateifehler: {detail}").format(detail=detail)
    for prefix in _ERR_REFUSED:
        if text.startswith(prefix):
            detail = _detail(text, prefix)
            return t("Schreiben abgelehnt ({detail})").format(detail=detail) if detail else t("Schreiben abgelehnt")
    if text.startswith(_ERR_NO_PROPOSAL):
        detail = _detail(text, _ERR_NO_PROPOSAL)
        return t("Vorschlag nicht möglich ({detail})").format(detail=detail) if detail else t("Vorschlag nicht möglich")
    if text.startswith(_ERR_REWRITTEN):
        hint = _detail(text, _ERR_REWRITTEN)
        if hint.startswith(_REWRITTEN_HINT):
            files = hint[len(_REWRITTEN_HINT):].strip()
            if files:
                return t("autocue hat die Datei danach noch einmal beschrieben – erst die neueren "
                         "Sicherungen zurückspielen, neueste zuerst: {files}").format(files=files)
        return t("autocue hat die Datei danach noch einmal beschrieben")
    return None


def error_text(message: Any, empty: str | None = None, unknown: str | None = None) -> str:
    """Ein Fehlertext von autocue in der Sprache der Oberflaeche: bekannte
    Lese-, Schreib- und Zuruecknehm-Fehler uebersetzt (Detail bleibt, wie es
    ist); leer -> empty (Standard "Datei nicht lesbar"). Ein unbekannter Text
    bleibt im Deutschen, wie autocue ihn schreibt; in jeder anderen Sprache
    steht davor die Art des Fehlers (unknown, Standard: empty) und autocues
    Text in Klammern — nie ein nackter deutscher Satz (Review 29.11.2026).
    Auch fuers Log des Dienstes (vorschlag: "Fehler: ..." davor, zurueck:
    "nicht wiederhergestellt: ...")."""
    text = message.strip() if isinstance(message, str) else ""
    for prefix in _ERROR_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    fallback = t("Datei nicht lesbar") if empty is None else empty
    if not text:
        return fallback
    known = _known_error(text)
    if known is not None:
        return known
    if get_language() == DEFAULT_LANGUAGE:
        return text
    return f"{fallback if unknown is None else unknown} ({text})"


def _excluded_text(row: Row) -> str:
    found = _EXCLUDED_FOLDER.search(row.message) if isinstance(row.message, str) else None
    folder = found.group(1).strip() if found else (row.genre or "").strip()
    if folder:
        return t("Ordner „{folder}“ wird nicht bearbeitet").format(folder=folder)
    return t("Ordner wird nicht bearbeitet")


def _cues_note(row: Row) -> str:
    """Zustand "hat_cues": was mit den Cues ist (tool.status, tool.changes,
    tool.label); ohne Auto-Cue-Bezug leer ("Cues von: du" sagt es)."""
    status = row.tool_status
    if status == "korrigiert":
        return _joined(_changes_text(row), _label_text(row))
    if status == "eigene_cues":
        return _joined(t("deine Cues statt der Auto-Cues"), _label_text(row))
    if status == "grid_geaendert":
        return t("Cues gleich geblieben")
    if status == "audio_ersetzt":
        return t("zählt als neuer Track")
    if status == "unveraendert":
        return _minor_text(row)
    if status == "nicht_lesbar":
        return t("Audio nicht lesbar – nächstes Prüfen versucht es neu")
    # wartet_auf_serato_grid ("wartet auf Beatgrid" steht in der Spalte
    # daneben), kein tool-Objekt (eigene Cues): nichts zu ergaenzen.
    return ""


def note_text(row: Row) -> str:
    """Text der Spalte "Hinweis" in der Sprache der Oberflaeche (t() beim
    Aufruf), gebaut aus state / provenance / tool.* — siehe oben."""
    state = row.state
    if state in (STATE_READY, STATE_NOT_CHECKED):
        return ""
    if state == STATE_HAS_CUES:
        if _shows_hints(row):
            return HINT_SEPARATOR.join(p for p in (hint_text(row.hints), _cues_note(row)) if p)
        return _cues_note(row)
    if state == STATE_WAITING:
        return t("noch kein Beatgrid – in Serato analysieren lassen")
    if state == STATE_DONE:
        if row.tool_status == "entfernt":
            return t("Auto-Cues von dir gelöscht – bekommt keine neuen")
        if row.tool_status == "zurueckgenommen":
            return t("Auto-Cues zurückgenommen – bekommt keine neuen")
        if row.cues:
            # Kommt bei autocue nicht vor (sonst immer entfernt/zurueckgenommen
            # bzw. ohne Cues) — nichts behaupten, was die Felder nicht sagen.
            return t("bekommt keine neuen Auto-Cues")
        # autocue: das aktive Modell hatte fuer dieses Audio keinen Vorschlag.
        return t("Modell fand keine Cues – kein zweiter Versuch")
    if state == STATE_MISSING:
        return t("nicht gefunden – verschoben oder gelöscht?")
    if state == STATE_ERROR:
        return error_text(row.message)
    if state == STATE_EXCLUDED:
        return _excluded_text(row)
    if state == STATE_NOT_MP3:
        return t("keine MP3 – Auto-Cue setzt Cues nur in MP3s")
    if state == STATE_OUTSIDE:
        return t("nicht in der Library – bekommt keine Auto-Cues")
    # Ein Zustand, den dieser Stand noch nicht kennt: autocues Text.
    return row.message.strip() if isinstance(row.message, str) else ""


def _wanted(keys: Iterable[Any] | None) -> set[str] | None:
    return None if keys is None else {row_key(k) for k in keys}


def ready_count(rows: Iterable[Row], keys: Iterable[Any] | None = None) -> int:
    """Bereite Zeilen — alle, bzw. nur die mit diesen Schluesseln (oder Pfaden)."""
    wanted = _wanted(keys)
    return sum(1 for row in rows if row.state == STATE_READY and (wanted is None or row.key in wanted))


def ready_paths(rows: Iterable[Row], keys: Iterable[Any] | None = None) -> list[str]:
    """Pfade der bereiten Zeilen (wie ready_count), in Zeilen-Reihenfolge."""
    wanted = _wanted(keys)
    return [row.path for row in rows if row.state == STATE_READY and (wanted is None or row.key in wanted)]


# --------------------------------------------------------------------------- Laeufe


def run_choices(runs: Any) -> list[RunChoice]:
    """Menue von "Zurücknehmen" aus Snapshot.runs: juengster zuerst, je
    Lauf-ID einmal (der erste gewinnt); Laeufe ohne ID fehlen (nicht
    zuruecknehmbar). Vorauswahl = der juengste mit zuruecknehmbaren Tracks."""
    seen: set[str] = set()
    found: list[tuple[Mapping, str, datetime | None]] = []
    for run in runs if isinstance(runs, (list, tuple)) else ():
        if not isinstance(run, Mapping):
            continue
        run_id = run.get("run")
        if not isinstance(run_id, str) or not run_id or run_id in seen:
            continue
        seen.add(run_id)
        found.append((run, run_id, run_time(run)))
    found.sort(key=lambda item: item[2] or datetime.min, reverse=True)
    default = next((run_id for run, run_id, _ in found if _int(run.get("undoable")) > 0), None)
    choices: list[RunChoice] = []
    for run, run_id, when in found:
        written, undoable = _int(run.get("written")), _int(run.get("undoable"))
        origin = run.get("origin") if isinstance(run.get("origin"), str) else ""
        if when is not None:
            date, clock = format_date(when), format_time(when)
        else:
            date, clock = run_id, ""
        label = t("{date} {time} · {origin} · {written} geschrieben, {undoable} zurücknehmbar").format(
            date=date, time=clock, origin=origin_text(origin), written=written, undoable=undoable)
        choices.append(RunChoice(
            run_id=run_id, label=" ".join(label.split()), enabled=undoable > 0,
            is_default=run_id == default, tooltip=t("Lauf {run}").format(run=run_id),
            written=written, undoable=undoable, origin=origin, when=when,
        ))
    return choices


def default_run(runs: Any) -> str | None:
    """Lauf-ID der Vorauswahl von run_choices (None = nichts zurueckzunehmen)."""
    return next((choice.run_id for choice in run_choices(runs) if choice.is_default), None)
