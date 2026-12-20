"""Zentrale Zugriffe auf die Track-Listen des Extended Finders.

Zwei Listen, eine Spotify-Track-ID pro Zeile:

- "skip"  -> no_replacement_track_ids.txt: Tracks ohne Ersatz (Skip-Liste).
- "found" -> found_track_ids.txt: bereits als Upgrade gemeldete Tracks
             (Fund-Liste). Ohne sie meldete jeder Lauf denselben Fund erneut.

Beide sind in der GUI einsehbar und pflegbar (SkipListDialog, Listen-Auswahl
auf der Finder-Seite, 11.10.2026) — vorher war nur die Skip-Liste sichtbar,
und ein falsch erkannter Fund liess sich nicht erneut durchlaufen lassen.

Alle Lese-/Schreibzugriffe laufen ueber EIN prozessweites Lock: der
Finder-Worker haengt Zeilen an (append_*_id), waehrend der SkipListDialog in
der GUI die Datei per Read-Modify-Write komplett neu schreibt (load +
rewrite) — ohne gemeinsames Lock verlor einer von beiden seine Aenderung
(Lost Update, Audit 2026-08-31). rewrite ist zusaetzlich atomar (tmp +
os.replace), damit ein Abbruch die Liste nicht halb geschrieben hinterlaesst.

Skip-Liste mit Quellen-Satz (01.12.2026) und Suchstand (02.12.2026): eine
Zeile ist ``ID<TAB>sources=a,b,c<TAB>date=JJJJ-MM-TT<TAB>stand=N`` oder ein
Rest aelterer Formate (nur die ID; ohne stand=). Der Finder ueberspringt einen
Eintrag nur, wenn er den aktuellen Suchstand (SEARCH_LOGIC) traegt und jede
jetzt aktive Quelle im Satz steht; sonst sucht er mit allen aktiven Quellen
und schreibt danach record_skip_search: bei aktuellem Stand die Vereinigung,
bei veraltetem (kein oder kleinerer Stand) genau die gesuchten Quellen — die
alten wurden mit der alten Fundlogik gesucht und zaehlen nicht mehr. Bis
01.12. galt die reine ID als "mit allen Quellen gesucht"; seit dem 02.12.
deckt ein veralteter Eintrag KEINE Quelle (er soll sofort neu gesucht werden).
Unbekannte Felder bleiben beim Neuschreiben unveraendert stehen. Alle
ID-Leser (load_*_ids, remove_list_id) nehmen nur das erste Feld als ID. Eine
Programmversion vor dem 01.12. liest eine Zeile mit Feldern als unbekannte ID
und sucht den Track erneut — hingenommen; die Version vom 01.12. ignoriert
stand= als unbekanntes Feld. Die Fund-Liste bleibt bei reinen IDs.

Die Dateipfade werden bei JEDEM Zugriff aus den Modul-Globals aufgeloest
(_list_file), damit Tests sie per mock.patch.object(skip_list, "FOUND_IDS_FILE",
...) umbiegen koennen.
"""

from __future__ import annotations

import datetime
import os
import threading
from dataclasses import dataclass

from musicautomate.core.config import FOUND_IDS_FILE, NO_REPLACEMENT_FILE

_LOCK = threading.RLock()

# Reihenfolge = Anzeige-Reihenfolge in der Listen-Auswahl der Finder-Seite.
LIST_KEYS = ("skip", "found")

_LIST_FILE_GLOBALS = {
    "skip": "NO_REPLACEMENT_FILE",
    "found": "FOUND_IDS_FILE",
}


# Quellen des Extended Finders: stabile Schluessel fuer das Feld "sources="
# (Reihenfolge = Schreib-Reihenfolge = Suchreihenfolge des Finders). Jede
# laesst sich in den Einstellungen einzeln schalten; Beatport faellt zudem
# ohne Zugangsdaten aus. Der Finder liest ihren Schalter als
# ExtendedFinder._<key>_active.
SOURCE_KEYS = ("spotify", "soundcloud", "hypeddit", "beatport",
               "bandcamp", "hardtunes", "blackreaper")
SOURCE_LABELS = {
    "spotify": "Spotify", "soundcloud": "SoundCloud", "hypeddit": "Hypeddit",
    "beatport": "Beatport", "bandcamp": "Bandcamp", "hardtunes": "Hardtunes",
    "blackreaper": "Blackreaper",
}

_FIELD_SOURCES = "sources"
_FIELD_DATE = "date"
_FIELD_STAND = "stand"

# Stand der Fundlogik, mit dem ein Skip-Eintrag gesucht wurde (Feld stand=).
# Bei JEDER Aenderung der Fundlogik eines Shops oder des Kerns (shops/*.py,
# Fund-Entscheidung im Finder) um eins erhoehen — dann laufen alle
# Skip-Eintraege im naechsten Lauf neu (Umbau Suchstand der Skip-Liste, 02.12.2026).
# 1 = Fundlogik vom 02.12.2026.
# 2 = Audit vom 04.12.2026: Fundlogik aller sieben Quellen und des Kerns
#     geaendert (Titel- und Artist-Vergleich, Suchanfragen ohne
#     Fassungszusatz, Laengen-Obergrenze, 'keine Treffer' nur mit Beleg,
#     Blackreaper-EPs, Beatport-Release-Rueckfall, Hypeddit-Laenge,
#     Websuche mit Wiederholung).
SEARCH_LOGIC = 2


# Neuerscheinungen (Audit 04.12.2026, FI-05): der Suchindex eines Shops
# fuellt sich am Erscheinungstag erst nach und nach (Beatport: innerhalb von
# Minuten); eine Playlist kann Neuerscheinungen aber schon in der
# Erscheinungsnacht enthalten. Ein Eintrag deckt
# deshalb erst, wenn die letzte Suche (date=) mindestens so viele
# Kalendertage nach dem Erscheinungstag (Spotify, nur tagesgenau) lag. Zwei:
# das Spotify-Datum hat keine Uhrzeit, der Shop folgt mit bis zu einem Tag
# Zeitzonen-Versatz - "Suchtag <= Erscheinungstag + 1" kann noch der
# Erscheinungstag des Shops sein.
RELEASE_SETTLE_DAYS = 2


def _parse_day(value) -> datetime.date | None:
    """Tagesgenaues ISO-Datum 'JJJJ-MM-TT', sonst None (Jahr/Monat, Muell)."""
    if not isinstance(value, str) or len(value.strip()) != 10:
        return None
    try:
        return datetime.date.fromisoformat(value.strip())
    except ValueError:
        return None


def locked():
    """Das prozessweite Listen-Lock (RLock) fuer Aufrufer, die ein eigenes
    Read-Modify-Write ueber load_*_ids + rewrite_*_ids machen (Entfernen im
    SkipListDialog): `with skip_list.locked(): ...` haelt Lesen und
    Neuschreiben in EINEM Griff, sonst geht ein dazwischen angehaengter
    Eintrag des Finder-Workers verloren. Reentrant: die Funktionen dieses
    Moduls duerfen darin aufgerufen werden."""
    return _LOCK


def _list_file(key: str):
    """Pfad der Liste `key` — KeyError bei unbekanntem Key."""
    return globals()[_LIST_FILE_GLOBALS[key]]


def _today() -> str:
    """Datum fuer das Feld date= (eigene Funktion: Tests ersetzen sie)."""
    return datetime.date.today().isoformat()


def _line_id(line: str) -> str:
    """ID einer Listenzeile = erstes Tab-Feld (Altbestand: die ganze Zeile)."""
    return line.split("\t", 1)[0].strip()


def _read_lines_unlocked(path) -> list[str]:
    """Nicht-leere Zeilen (ohne Leerraum am Rand); [] ohne Datei. Aufrufer
    haelt _LOCK. utf-8-sig: ein BOM am Dateianfang (von Hand mit einem Editor
    gespeichert) gehoerte sonst zur ersten ID, die dann nie die echte traf
    (Gegenpruefung 02.12.2026); beim naechsten Neuschreiben faellt er weg."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return [line.strip() for line in f if line.strip()]
    except FileNotFoundError:
        return []


def _write_lines_unlocked(path, lines: list[str]) -> None:
    """Schreibt `lines` atomar (tmp + os.replace). Aufrufer haelt _LOCK."""
    tmp = str(path) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            for line in lines:
                f.write(line + "\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ----------------------------------------------------------------------
# Generisch
# ----------------------------------------------------------------------

def load_list_ids(key: str) -> list[str]:
    """Liest die IDs der Liste `key` (Reihenfolge erhalten, Duplikate und
    Leerzeilen entfernt; Felder hinter der ID werden ignoriert)."""
    path = _list_file(key)
    with _LOCK:
        lines = _read_lines_unlocked(path)
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        sid = _line_id(line)
        if sid and sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def _append_line_unlocked(path, line: str) -> None:
    """Haengt `line` als eigene Zeile an. Endet die Datei ohne
    Zeilenumbruch (von Hand im Windows-Editor gespeichert), klebte die neue
    Zeile sonst an der letzten — beide Eintraege unlesbar (Gegenpruefung
    02.12.2026). Aufrufer haelt _LOCK."""
    lead = ""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) not in (b"\n", b"\r"):
                    lead = "\n"
    except FileNotFoundError:
        pass
    with open(path, "a", encoding="utf-8") as f:
        f.write(lead + line + "\n")


def append_list_id(key: str, track_id: str) -> None:
    if not track_id:
        return
    path = _list_file(key)
    with _LOCK:
        _append_line_unlocked(path, track_id)


def rewrite_list_ids(key: str, ids: list[str]) -> None:
    """Schreibt die Liste `key` komplett neu — atomar via tmp + os.replace.
    Jeder Eintrag wird als ganze Zeile geschrieben (nackte ID oder Zeile mit
    Feldern); fuer die Skip-Liste mit Erhalt der Felder: rewrite_skip_ids."""
    path = _list_file(key)
    with _LOCK:
        _write_lines_unlocked(path, list(ids))


def clear_list(key: str) -> None:
    """Leert die Liste `key` ("Reset Skip-Liste") — atomar, unter dem Lock."""
    rewrite_list_ids(key, [])


def remove_list_id(key: str, track_id: str) -> bool:
    """Nimmt ALLE Vorkommen von `track_id` aus der Liste `key` (Klick auf
    einen Track im Extended Finder, 01.12.2026). Lesen und Neuschreiben unter
    EINEM Lock-Griff, damit kein append_*_id des Finder-Workers dazwischen
    verloren geht; geschrieben wird atomar ueber rewrite_list_ids. Die
    uebrigen IDs bleiben in ihrer Reihenfolge stehen (auch Dubletten);
    Leerzeilen und Leerraum um eine ID fallen dabei weg.

    Verglichen wird nur die ID (erstes Feld); die Felder der uebrigen Zeilen
    bleiben stehen.

    Returns: True, wenn etwas entfernt wurde; False, wenn die ID (oder die
    Datei) fehlt — dann wird nichts geschrieben. OSError beim Lesen/Schreiben
    geht an den Aufrufer (die Liste bleibt dann unveraendert)."""
    path = _list_file(key)
    if not track_id:
        return False
    with _LOCK:
        lines = _read_lines_unlocked(path)
        kept = [line for line in lines if _line_id(line) != track_id]
        if len(kept) == len(lines):
            return False
        _write_lines_unlocked(path, kept)
        return True


# ----------------------------------------------------------------------
# Skip-Liste (no_replacement_track_ids.txt)
# ----------------------------------------------------------------------

def load_skip_ids() -> list[str]:
    return load_list_ids("skip")


def load_skip_id_set() -> set[str]:
    return set(load_skip_ids())


def append_skip_id(track_id: str) -> None:
    append_list_id("skip", track_id)


def rewrite_skip_ids(ids: list[str]) -> None:
    """Die Skip-Liste enthaelt danach genau `ids` (in dieser Reihenfolge).
    Eine ID, die schon in der Datei steht, behaelt ihre Zeile samt Feldern
    (Stand der Datei beim Schreiben, nicht beim Laden des Aufrufers) — sonst
    verloren beim Entfernen im SkipListDialog alle uebrigen Eintraege Quellen
    und Suchstand (und liefen ohne Grund neu)."""
    path = _list_file("skip")
    with _LOCK:
        current: dict[str, str] = {}
        for line in _read_lines_unlocked(path):
            current.setdefault(_line_id(line), line)
        _write_lines_unlocked(path, [current.get(sid, sid) for sid in ids])


@dataclass(frozen=True)
class SkipEntry:
    """Ein Eintrag der Skip-Liste.

    sources: Quellen, mit denen ohne Ersatz gesucht wurde; None = Zeile ohne
             Feld sources= (keine Quelle bekannt).
    date:    Datum der letzten vollstaendigen Suche ohne Fund; zaehlt nur
             bei Neuerscheinungen (searched_too_early).
    stand:   Suchstand (SEARCH_LOGIC) dieser Suche; None = Feld fehlt oder
             ist keine ganze Zahl.
    """
    track_id: str
    sources: frozenset | None = None
    date: str | None = None
    stand: int | None = None

    @property
    def outdated(self) -> bool:
        """Mit einer aelteren Fundlogik gesucht (kein oder kleinerer Stand):
        gilt als mit KEINER Quelle gesucht. Ein hoeherer Stand stammt aus
        einer neueren Programmversion und gilt als aktuell — die aeltere
        Logik soll ihn nicht neu bewerten (Praezision vor Recall)."""
        return self.stand is None or self.stand < SEARCH_LOGIC

    def missing(self, active) -> frozenset:
        """Aktive Quellen, die mit dem aktuellen Stand NICHT gesucht haben
        (leer = ueberspringen)."""
        if self.outdated:
            return frozenset(active)
        return frozenset(active) - (self.sources or frozenset())

    def covers(self, active) -> bool:
        return not self.missing(active)

    def searched_too_early(self, release_date, today: str | None = None) -> bool:
        """True: die letzte Suche ohne Fund (date=) lag weniger als
        RELEASE_SETTLE_DAYS Kalendertage nach dem Erscheinungstag
        `release_date` ('JJJJ-MM-TT'), und heute wurde noch nicht gesucht -
        der Track wird erneut gesucht, hoechstens einmal je Kalendertag
        (Audit 04.12.2026, FI-05). Ohne tagesgenaues Erscheinungsdatum oder
        ohne lesbares date= False (Verhalten wie bisher). today: Tests;
        sonst _today()."""
        searched = _parse_day(self.date)
        released = _parse_day(release_date)
        if searched is None or released is None:
            return False
        if searched >= released + datetime.timedelta(days=RELEASE_SETTLE_DAYS):
            return False
        now = _parse_day(today if today is not None else _today())
        return now is not None and searched < now


def _split_fields(line: str) -> tuple[str, list[str]]:
    parts = line.split("\t")
    return parts[0].strip(), [p for p in parts[1:] if p.strip()]


def _parse_stand(value: str) -> int | None:
    """Ganze Zahl >= 0 aus ASCII-Ziffern, sonst None (Muell, leer, '-1',
    '1.5'; int() naehme auch '1_0' oder fremde Ziffern)."""
    value = value.strip()
    return int(value) if value.isascii() and value.isdigit() else None


def _parse_entry(line: str) -> SkipEntry:
    track_id, fields = _split_fields(line)
    sources = date = stand = None
    seen: set[str] = set()
    for field in fields:
        name, sep, value = field.partition("=")
        if not sep:
            continue
        name = name.strip()     # von Hand bearbeitete Datei: 'sources = beatport'
        if name in seen:
            continue            # doppeltes Feld: das erste gilt
        seen.add(name)
        if name == _FIELD_SOURCES:
            sources = frozenset(v.strip() for v in value.split(",") if v.strip())
        elif name == _FIELD_DATE:
            date = value.strip() or None
        elif name == _FIELD_STAND:
            stand = _parse_stand(value)
    return SkipEntry(track_id, sources, date, stand)


def _format_sources(sources) -> str:
    known = [k for k in SOURCE_KEYS if k in sources]
    return ",".join(known + sorted(set(sources) - set(SOURCE_KEYS)))


def load_skip_entries() -> dict[str, SkipEntry]:
    """{ID: SkipEntry} der Skip-Liste in Datei-Reihenfolge; bei doppelter ID
    gilt die erste Zeile (wie load_skip_ids)."""
    path = _list_file("skip")
    with _LOCK:
        lines = _read_lines_unlocked(path)
    out: dict[str, SkipEntry] = {}
    for line in lines:
        entry = _parse_entry(line)
        if entry.track_id and entry.track_id not in out:
            out[entry.track_id] = entry
    return out


def record_skip_search(track_id: str, sources, *, refresh: bool = False) -> None:
    """Haelt fest: `track_id` wurde mit `sources` vollstaendig und ohne Fund
    gesucht, mit der Fundlogik SEARCH_LOGIC. Neuer Track -> Zeile
    ``ID<TAB>sources=…<TAB>date=…<TAB>stand=…`` anhaengen. Vorhandener
    Eintrag -> an Ort und Stelle neue Quellen, neues Datum und stand=
    SEARCH_LOGIC: bei aktuellem Stand die Vereinigung, bei veraltetem genau
    `sources` (die alten Quellen sind mit der alten Logik gesucht). Unbekannte
    Felder und alle anderen Zeilen bleiben unveraendert, atomar neu
    geschrieben. Ein Eintrag, der `sources` schon mit aktuellem Stand deckt,
    bleibt unveraendert (kein Schreiben). Lesen und Schreiben unter EINEM
    Lock-Griff (kein Lost Update mit dem SkipListDialog).

    refresh=True: die letzte Suche des Eintrags lag zu nah am Erscheinungstag
    (SkipEntry.searched_too_early) - date= wird auch dann auf heute gesetzt,
    wenn er die Quellen schon deckt, und sources= wird GENAU `sources`: eine
    Quelle, die bei dieser Suche nicht aktiv war, faellt heraus und wird
    nachgesucht, sobald sie wieder an ist. Sonst galte ihre Suche am
    Erscheinungstag mit dem neuen date= als spaete Suche (Audit 04.12.2026,
    FI-05)."""
    if not track_id:
        return
    sources = frozenset(sources or ())
    path = _list_file("skip")
    with _LOCK:
        lines = _read_lines_unlocked(path)
        for i, line in enumerate(lines):
            if _line_id(line) != track_id:
                continue
            entry = _parse_entry(line)
            if entry.covers(sources) and not refresh:
                return
            merged = sources if entry.outdated or refresh else (entry.sources or frozenset()) | sources
            values = {
                _FIELD_SOURCES: _format_sources(merged),
                _FIELD_DATE: _today(),
                _FIELD_STAND: str(SEARCH_LOGIC),
            }
            _, fields = _split_fields(line)
            new_fields, seen = [], set()
            for field in fields:
                # .strip() wie in _parse_entry: sonst bekaeme eine von Hand
                # bearbeitete Zeile ('sources = a') ein ZWEITES sources-Feld,
                # und beim Lesen gewinnt das erste (Gegenpruefung 01.12.2026).
                name = field.partition("=")[0].strip()
                if name in values and name not in seen:
                    field = f"{name}={values[name]}"
                seen.add(name)
                new_fields.append(field)
            new_fields += [f"{name}={value}" for name, value in values.items() if name not in seen]
            lines[i] = "\t".join([track_id] + new_fields)
            _write_lines_unlocked(path, lines)
            return
        _append_line_unlocked(
            path,
            f"{track_id}\t{_FIELD_SOURCES}={_format_sources(sources)}"
            f"\t{_FIELD_DATE}={_today()}\t{_FIELD_STAND}={SEARCH_LOGIC}",
        )


# ----------------------------------------------------------------------
# Fund-Liste (found_track_ids.txt)
# ----------------------------------------------------------------------

def load_found_ids() -> list[str]:
    return load_list_ids("found")


def load_found_id_set() -> set[str]:
    """IDs bereits gemeldeter Funde (found_track_ids.txt)."""
    return set(load_found_ids())


def append_found_id(track_id: str) -> None:
    append_list_id("found", track_id)


def rewrite_found_ids(ids: list[str]) -> None:
    rewrite_list_ids("found", ids)
