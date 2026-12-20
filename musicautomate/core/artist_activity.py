"""
Persistenter Tracker fuer "wann lief zuletzt ein Track eines Artists durch
die Pipeline" — Grundlage des Artist-Watchers.

Treffer kommen aus drei Stellen:
  * Downloader: Zotify-Download einem Playlist-Eintrag zugeordnet (mit
    Spotify-IDs, source "zotify")
  * Extended Finder: Upgrade gefunden (mit IDs, source "finder")
  * Export: Track in die Library kopiert (nur Namen aus dem Dateinamen,
    source "export"). Das ist die Stelle, durch die JEDER Track laeuft —
    auch Kaeufe von Beatport/Bandcamp und Dateien von einem anderen Rechner. Bis 08.11.2026
    fehlte sie: die meisten exportierten Tracks hatte nicht der Downloader dieses PCs
    geladen, und mehrere gefolgte Artists mit Exporten standen nie im Tracker.

Ablage (seit 08.11.2026) — geteilt zwischen den Rechnern:
    <music_dir>/.musicautomate/artist_activity/<RECHNER>.json
newTracks kann per Sync-Dienst (z. B. ein Cloud-Laufwerk) zwischen Rechnern geteilt sein.
Jeder Rechner schreibt NUR seine eigene Datei (keine Sync-Konflikte) und liest
die Zusammenfuehrung aller Dateien — alle Rechner sehen dieselbe Uhr. Vorher lag
der Tracker pro Rechner in %APPDATA% und lieferte auf jedem Rechner andere
Ergebnisse. Die alte %APPDATA%-Datei wird beim ersten Start einmalig
uebernommen und bleibt als Backup liegen; ihre Gnaden nur, wenn sie nach der
heutigen Regel verdient waren (siehe _migrate_appdata). Ohne nutzbaren music_dir
(oder mit MUSICAUTOMATE_ACTIVITY_DIR=off, so in der Test-Suite) faellt der
Tracker auf die alte Einzeldatei ARTIST_ACTIVITY_FILE zurueck. Ist music_dir
konfiguriert, aber gerade nicht da (Cloud-Laufwerk noch nicht eingehaengt), ist das
nur eine Notfall-Sitzung (degraded): reload() schaltet auf die geteilte Ablage
um, sobald sie erreichbar ist, und bis dahin wird keine Gnade vergeben — die
Altdatei steht seit dem 08.11.2026 still (Audit 30.11.2026).

Dateiformat (pro Rechner):
    {
      "tracker_start": "2026-05-01T12:34:56",
      "artists": {
        "<spotify_artist_id>":  {"name": ..., "last_seen": ISO, "source": ...},
        "name:<normalisiert>":  {"name": ..., "last_seen": ISO, "source": ...}
      },
      "grace": {"<id oder name:...>": {"name": ..., "count": 1, "granted_at": ISO}},
      "migrated_appdata": true, "export_log_backfill": true
    }

Zuordnung: Namen werden normalisiert verglichen (Gross/Klein, Akzente,
Satz-/Leerzeichen egal: "Balazs_" == "Balazs."). Ein Artist mit Spotify-ID
findet seine ID-Eintraege und alle reinen Namens-Eintraege (Export/Finder
ohne ID) — aber nie den ID-Eintrag eines ANDEREN Artists gleichen Namens.
Der juengste Treffer gewinnt. Eine Gnade gilt nur, solange danach kein
Treffer kam (ein Treffer nach der Gnade macht sie ungueltig — rechneruebergreifend,
ohne fremde Dateien anzufassen).

Thread-safe: Downloader, Finder und Export rufen record() aus Worker-Threads.
"""

import ctypes
import json
import os
import re
import socket
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from threading import RLock

from musicautomate.core.config import ARTIST_ACTIVITY_FILE, LOG_FILE

SHARED_DIR_NAME = ".musicautomate"
ACTIVITY_SUBDIR = "artist_activity"
# "off" (oder "0"/"none") schaltet die geteilte Ablage ab; ein Pfad ersetzt
# <music_dir>/.musicautomate/artist_activity.
ACTIVITY_DIR_ENV = "MUSICAUTOMATE_ACTIVITY_DIR"

SOURCE_EXPORT = "export"
# Nach so vielen Sekunden werden die Dateien der anderen Rechner neu gelesen.
PEER_RESCAN_S = 5.0

_LOG_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ")
# Export-Zeilen im App-Log (DE + EN, je nach UI-Sprache zum Zeitpunkt).
_LOG_EXPORT_RE = re.compile(
    r"\[Export\] (?:Kopiert|Überschrieben|Ueberschrieben|Copied|Overwritten): (.+?) -> .*$"
)


# ----------------------------------------------------------------------
# Namen
# ----------------------------------------------------------------------

# Buchstaben, die NFKD nicht zerlegt ("lucavanrøssem" == "LUCAVANROSSEM").
_FOLD = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ł": "l", "đ": "d", "ð": "d",
                       "þ": "th", "ı": "i", "ŧ": "t", "ħ": "h"})
# Laenderkuerzel, die Beatport anhaengt und Spotify nicht (oder umgekehrt):
# "Kaspar (DE)", "HOF(DE)", "Manji (NL)", "Nocturne (ofc)".
_COUNTRY_TAG_RE = re.compile(r"\s*\((?:[A-Z]{2,3}|ofc|OFC)\)\s*$")


def norm_name(name: str | None) -> str:
    """Vergleichsform eines Artist-Namens: Akzente weg, casefold, nur
    Buchstaben/Ziffern. Dateinamen ersetzen verbotene Zeichen durch "_"
    ("Balazs_" fuer "Balazs.", "9_10" fuer "9/10") — darum zaehlen Satz- und
    Leerzeichen nicht. Besteht ein Name nur aus Sonderzeichen, bleibt die
    casefold-Form."""
    raw = (name or "").strip()
    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", raw)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().translate(_FOLD)
    compact = "".join(c for c in stripped if c.isalnum())
    return compact or stripped


def name_variants(name: str | None) -> list[str]:
    """Normalisierte Vergleichsformen: der Name selbst und — falls er ein
    Laenderkuerzel traegt — ohne es."""
    out = []
    for n in (name, _COUNTRY_TAG_RE.sub("", name or "")):
        k = norm_name(n)
        if k and k not in out:
            out.append(k)
    return out


# Remixer-Credits in Klammern (eine Verschachtelungsebene): "(X Remix)",
# "(X VIP)", "(X Refix)", "(X Remix Extended)", "(X Peak Time Remix)",
# "(X Remix - Extended)", "(X's Rave Mix)".
_PAREN_RE = re.compile(r"[\(\[]((?:[^()\[\]]|[\(\[][^()\[\]]*[\)\]])*)[\)\]]")
_REMIXER_RE = re.compile(
    r"^(?P<name>.+?)(?:'s?)?\s+"
    r"(?:(?:Peak\s+Time|Hard\s+Techno|Hardcore|Hardstyle|Uptempo|Frenchcore|Trance|Techno|"
    r"Rave|Club|Extended|Festival|Warehouse|Hard|HT|HC)\s+)*"
    r"(?:Remix|Refix|Rework|Bootleg|Flip|Edit|VIP|Dub|Mix|Version|Cut|Remake)\b",
    re.IGNORECASE,
)
_NOT_A_REMIXER = frozenset({
    "original", "extended", "radio", "club", "dub", "vip", "acid", "hard", "deep", "vocal",
    "instrumental", "rave", "short", "long", "album", "single", "edit", "remix", "mix",
    "festival", "main", "full", "alternative", "alt", "special", "bonus", "live", "the",
    "a", "pro", "mixed", "continuous", "clean", "explicit", "intro", "outro",
})


def _remixers_from_title(title: str) -> list[str]:
    from musicautomate.core.cover_fetcher import split_artists

    names = []
    for m in _PAREN_RE.finditer(title or ""):
        text = m.group(1).strip()
        if re.match(r"(?:feat\.?|ft\.?|featuring)\s", text, re.IGNORECASE):
            continue
        rm = _REMIXER_RE.match(text)
        if not rm:
            continue
        name = rm.group("name").strip(" -")
        if not name or name.casefold() in _NOT_A_REMIXER or name.isdigit():
            continue
        names.append(name)
        names += split_artists(name)
    return names


def artists_from_filename(filename: str) -> list[dict]:
    """Artists eines Tracks aus "Artists - Titel (Mix).mp3": alle Komma-
    Segmente unzerteilt ("Styles & Breeze" bleibt ein Name, so fuehrt ihn
    Spotify), dazu die feiner zerlegten Namen (&, x, vs, feat.), Remixer aus
    "(X Remix)" und Gaeste aus "(feat. X)". Lieber ein Name zu viel (der
    trifft dann einfach keinen gefolgten Artist) als ein echter Artist zu
    wenig. Leer, wenn der Name nicht dem Schema folgt."""
    from musicautomate.core.cover_fetcher import parse_filename, split_artists

    base = os.path.basename(filename or "")
    parsed = parse_filename(base)
    if not parsed:
        return []
    names = [seg.strip() for seg in parsed["artist_str"].split(",")]
    names += parsed.get("artists") or []
    remixer = parsed.get("remix_artist")
    if remixer:
        names.append(remixer)
        names += split_artists(remixer)
    names += parsed.get("feat_artists") or []
    names += _remixers_from_title(parsed.get("full_title") or "")
    out, seen = [], set()
    for n in names:
        n = (n or "").strip()
        for variant in (n, _COUNTRY_TAG_RE.sub("", n).strip()):
            key = norm_name(variant)
            if key and key not in seen:
                seen.add(key)
                out.append({"id": None, "name": variant})
    return out


def _host_id() -> str:
    raw = os.environ.get("COMPUTERNAME") or socket.gethostname() or "host"
    return re.sub(r"[^A-Za-z0-9_-]", "_", raw).upper() or "HOST"


def resolve_shared_dir() -> Path | None:
    """Ordner der geteilten Tracker-Dateien — None = Einzeldatei-Modus."""
    override = os.environ.get(ACTIVITY_DIR_ENV)
    if override is not None:
        if override.strip().lower() in ("", "off", "0", "none"):
            return None
        return Path(override)
    try:
        from musicautomate.core.config import Config
        music_dir = (Config().get("music_dir") or "").strip()
    except Exception:
        return None
    if not music_dir or not os.path.isdir(music_dir):
        return None
    return Path(music_dir) / SHARED_DIR_NAME / ACTIVITY_SUBDIR


def _shared_expected() -> bool:
    """Soll die geteilte Ablage genutzt werden (Pfad per Umgebung gesetzt
    oder music_dir konfiguriert)? False = gewollter Einzeldatei-Modus."""
    override = os.environ.get(ACTIVITY_DIR_ENV)
    if override is not None:
        return override.strip().lower() not in ("", "off", "0", "none")
    try:
        from musicautomate.core.config import Config
        return bool((Config().get("music_dir") or "").strip())
    except Exception:
        return False


def _unhide_on_windows(path: Path) -> None:
    """.musicautomate NIE verstecken — ein verstecktes wieder sichtbar machen
    (best effort). Ein Sync-Client laedt nichts unterhalb eines versteckten
    Ordners hoch: beobachtet kam so artist_activity/<RECHNER>.json eines
    Rechners mit Sync-Client nie in der Cloud an (ein anderer Rechner, der ueber
    ein Cloud-Laufwerk schreibt, war nicht betroffen), export_history/<RECHNER>.jsonl
    ebenso."""
    if os.name != "nt":
        return
    try:
        FILE_ATTRIBUTE_HIDDEN = 0x02
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs != -1 and attrs & FILE_ATTRIBUTE_HIDDEN:
            ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs & ~FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass


def _parse(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _load_json(path: Path) -> dict | None:
    """Datei lesen — None, wenn sie fehlt oder (z.B. mitten im Sync) kaputt ist."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# ----------------------------------------------------------------------
# Tracker
# ----------------------------------------------------------------------

class ArtistActivityTracker:
    """Singleton — eine eigene JSON-Datei pro Rechner, ein Lock pro Prozess."""

    _instance = None
    _lock = RLock()

    SOURCES = ("zotify", "finder", SOURCE_EXPORT)

    # Zustand der Sitzung (in _init gesetzt; Klassenwerte als Vorgabe fuer
    # Instanzen ohne _init).
    _read_only = False
    _restored = False
    _fallback = False

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._init()
            return cls._instance

    def _init(self):
        self._shared_dir: Path | None = None
        # Eigene Datei vorhanden, aber unlesbar -> diese Sitzung nichts
        # schreiben (siehe _load). _restored: aus einer .corrupt-Sicherung
        # zurueckgeholt -> als eigene Datei neu schreiben.
        self._read_only = False
        self._restored = False
        shared = resolve_shared_dir()
        if shared is not None:
            try:
                shared.mkdir(parents=True, exist_ok=True)
                _unhide_on_windows(shared.parent)
                self._shared_dir = shared
            except OSError:
                self._shared_dir = None
        if self._shared_dir is not None:
            self._path: Path = self._shared_dir / f"{_host_id()}.json"
        else:
            self._path = ARTIST_ACTIVITY_FILE
        # music_dir konfiguriert, aber nicht erreichbar: Notfall-Sitzung auf
        # der stillgelegten Altdatei (Audit 30.11.2026).
        self._fallback = self._shared_dir is None and _shared_expected()
        self._data: dict = self._load()
        self._peers: dict[Path, tuple[tuple, dict]] = {}
        self._peer_scan_at = 0.0
        self._force_peer_reload = False
        self._index = None
        changed = self._restored
        if "tracker_start" not in self._data:
            self._data["tracker_start"] = datetime.now().isoformat(timespec="seconds")
            changed = True
        self._data.setdefault("artists", {})
        self._data.setdefault("grace", {})
        if self._shared_dir is not None:
            changed = self._migrate_appdata() or changed
            changed = self._backfill_from_export_log() or changed   # no-op nach der Migration
            # Treffer einer Notfall-Sitzung (music_dir fehlte -> Einzeldatei)
            # bei jedem Start nachziehen; aeltere Eintraege ersetzen nie juengere.
            changed = self._merge_legacy_hits(_load_json(ARTIST_ACTIVITY_FILE)) or changed
        if changed:
            self._save()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def path(self) -> Path:
        return self._path

    @property
    def shared(self) -> bool:
        return self._shared_dir is not None

    @property
    def degraded(self) -> bool:
        """True = die Historie ist in dieser Sitzung unvollstaendig: music_dir
        konfiguriert, aber nicht erreichbar (nur die stillgelegte Altdatei),
        oder die eigene Datei war beim Start unlesbar. Dann vergibt der
        Tracker keine Gnade; der Watcher sollte nichts als stale werten."""
        return self._fallback or self._read_only

    def record(self, artists: list, source: str, when: datetime | None = None) -> None:
        """Markiert die uebergebenen Artists als aktiv (Zeitpunkt jetzt bzw.
        `when`). artists: Dicts mit "id" und/oder "name". Ohne id wird der
        Artist unter seinem normalisierten Namen abgelegt. Ein juengerer
        vorhandener Eintrag wird nie durch einen aelteren ersetzt."""
        if not artists:
            return
        stamp = (when or datetime.now()).isoformat(timespec="seconds")
        with self._lock:
            bucket = self._data.setdefault("artists", {})
            grace_bucket = self._data.setdefault("grace", {})
            for a in artists:
                if not isinstance(a, dict):
                    continue
                key = self._artist_key(a.get("id"), a.get("name"))
                if not key:
                    continue
                old = bucket.get(key)
                if old and (old.get("last_seen") or "") > stamp:
                    continue
                bucket[key] = {"name": a.get("name") or key, "last_seen": stamp, "source": source}
                # Revive in der eigenen Datei aufraeumen (Gnaden anderer
                # Rechner macht der Treffer ueber den Zeitvergleich ungueltig).
                grace_bucket.pop(key, None)
                name_key = self._artist_key(None, a.get("name"))
                if name_key:
                    grace_bucket.pop(name_key, None)
            self._index = None
            self._save()

    def record_export(self, filename: str, when: datetime | None = None) -> list[str]:
        """Export-Treffer fuer alle Artists aus dem Dateinamen. Liefert die
        erkannten Namen (leer, wenn der Name nicht dem Schema folgt)."""
        artists = artists_from_filename(filename)
        self.record(artists, SOURCE_EXPORT, when=when)
        return [a["name"] for a in artists]

    def get_last_seen(self, artist_id: str | None, artist_name: str | None = None) -> datetime | None:
        hit = self._best_hit(artist_id, artist_name)
        return hit[0] if hit else None

    def get_source(self, artist_id: str | None, artist_name: str | None = None) -> str | None:
        hit = self._best_hit(artist_id, artist_name)
        return hit[1] if hit else None

    @property
    def tracker_start(self) -> datetime:
        with self._lock:
            starts = [_parse(d.get("tracker_start")) for d in self._sources()]
            starts = [s for s in starts if s is not None]
            return min(starts) if starts else datetime.now()

    def all_records(self) -> dict:
        """Zusammengefuehrte Aktivitaets-Tabelle aller Rechner (Copy):
        key -> {"name", "last_seen" (ISO), "source"}, je Key der juengste."""
        with self._lock:
            merged: dict = {}
            for data in self._sources():
                for key, entry in (data.get("artists") or {}).items():
                    if not isinstance(entry, dict):
                        continue
                    old = merged.get(key)
                    if old is None or (entry.get("last_seen") or "") > (old.get("last_seen") or ""):
                        merged[key] = dict(entry)
            return merged

    def reload(self) -> None:
        """Dateien der anderen Rechner sofort und vollstaendig neu lesen
        (statt nach PEER_RESCAN_S, unabhaengig vom Cache-Schluessel) — vor
        einem Watcher-Lauf / einer Vorschau. Lief die Sitzung bisher auf der
        Altdatei, weil music_dir fehlte, wird jetzt auf die geteilte Ablage
        umgeschaltet, sobald sie da ist (Treffer der Notfall-Sitzung zieht
        _init per _merge_legacy_hits nach)."""
        with self._lock:
            if self._fallback and resolve_shared_dir() is not None:
                self._init()
            self._peer_scan_at = 0.0
            self._force_peer_reload = True
            self._index = None

    # ------------------------------------------------------------------
    # Gnade: einmal pro Stale-Phase. Gemessen wird bei JEDEM Lesen an der
    # zusammengefuehrten Historie: gueltig nur, wenn der juengste Treffer
    # mindestens artist_stale_days vor der Gnade lag. Damit heilt sich eine
    # Gnade, die auf unvollstaendigen Daten vergeben wurde (anderer Rechner
    # offline, Sync-Verzug, anderer Rechner noch ohne neuen Code), sobald dessen aelterer
    # Treffer ankommt — und ein Treffer nach der Gnade beendet sie ohnehin.
    # ------------------------------------------------------------------

    @staticmethod
    def _stale_days() -> int:
        try:
            from musicautomate.core.config import Config
            return int(Config().get("artist_stale_days", 180))
        except Exception:
            return 180

    def get_grace(self, artist_id: str | None, artist_name: str | None = None) -> tuple[int, datetime | None]:
        """(Anzahl gewaehrter Gnaden, granted_at) — (0, None) wenn keine oder
        wenn sie nach der zusammengefuehrten Historie nicht verdient ist."""
        with self._lock:
            idx = self._ensure_index()
            entry = self._pick(idx["grace_id"], idx["grace_name"], idx["grace_any"],
                               artist_id, artist_name, field="granted_at")
            if entry is None or entry["granted_at"] is None:
                return (0, None)
            granted = entry["granted_at"]
            hit = self._best_hit(artist_id, artist_name)
            if hit is None or (granted - hit[0]).total_seconds() < self._stale_days() * 86400:
                return (0, None)
            return (int(entry.get("count", 0)), granted)

    def grant_grace(self, artist_id: str | None, artist_name: str | None = None) -> None:
        """Gewaehrt eine Gnade: Zaehler +1, granted_at = jetzt (= Uhr fuer
        diesen Artist auf jetzt zuruecksetzen). Landet in der eigenen Datei.
        In einer degraded-Sitzung nie: die Historie ist unvollstaendig, die
        Gnade waere auf falscher Grundlage verbraucht (Audit 30.11.2026)."""
        key = self._artist_key(artist_id, artist_name)
        if not key or self.degraded:
            return
        with self._lock:
            count, _ = self.get_grace(artist_id, artist_name)
            self._data.setdefault("grace", {})[key] = {
                "name": artist_name or key,
                "count": count + 1,
                "granted_at": datetime.now().isoformat(timespec="seconds"),
            }
            self._index = None
            self._save()

    def clear_grace(self, artist_id: str | None, artist_name: str | None = None) -> None:
        with self._lock:
            bucket = self._data.get("grace", {})
            changed = False
            for k in (self._artist_key(artist_id, artist_name), self._artist_key(None, artist_name)):
                if k and bucket.pop(k, None) is not None:
                    changed = True
            if changed:
                self._index = None
                self._save()

    # ------------------------------------------------------------------
    # Zusammenfuehrung
    # ------------------------------------------------------------------

    def _sources(self) -> list[dict]:
        """Eigene Daten + die der anderen Rechner (gecacht, Rescan nach
        PEER_RESCAN_S; eine gerade unlesbare Datei behaelt ihren letzten Stand)."""
        if self._shared_dir is None:
            return [self._data]
        now = time.monotonic()
        if now - self._peer_scan_at >= PEER_RESCAN_S:
            self._peer_scan_at = now
            seen = set()
            try:
                files = [p for p in self._shared_dir.glob("*.json") if p != self._path]
            except OSError:
                files = list(self._peers)
            force, self._force_peer_reload = self._force_peer_reload, False
            for p in files:
                seen.add(p)
                try:
                    st = p.stat()
                except OSError:
                    continue
                # Cloud-Laufwerk setzt bei Downloads ganze Sekunden — mtime allein
                # erkennt zwei Versionen derselben Sekunde nicht.
                stamp = (st.st_mtime_ns, st.st_size)
                cached = self._peers.get(p)
                if cached is not None and cached[0] == stamp and not force:
                    continue
                data = _load_json(p)
                if data is not None:
                    self._peers[p] = (stamp, data)
                    self._index = None
            for p in list(self._peers):
                if p not in seen:
                    del self._peers[p]
                    self._index = None
        return [self._data] + [d for _m, d in self._peers.values()]

    def _ensure_index(self) -> dict:
        sources = self._sources()   # kann den Index invalidieren
        if self._index is not None:
            return self._index
        act_id, act_name, act_any = {}, {}, {}
        gr_id, gr_name, gr_any = {}, {}, {}

        def keep(target, k, entry, field):
            old = target.get(k)
            if old is None or (entry[field] or datetime.min) > (old[field] or datetime.min):
                target[k] = entry

        for data in sources:
            for key, raw in (data.get("artists") or {}).items():
                if not isinstance(raw, dict):
                    continue
                seen = _parse(raw.get("last_seen"))
                if seen is None:
                    continue
                entry = {"last_seen": seen, "source": raw.get("source")}
                is_name_key = key.startswith("name:")
                n = norm_name(raw.get("name") or (key[5:] if is_name_key else ""))
                if is_name_key:
                    if n:
                        keep(act_name, n, entry, "last_seen")
                else:
                    keep(act_id, key, entry, "last_seen")
                if n:
                    keep(act_any, n, entry, "last_seen")
            for key, raw in (data.get("grace") or {}).items():
                if not isinstance(raw, dict):
                    continue
                entry = {"granted_at": _parse(raw.get("granted_at")), "count": raw.get("count", 0)}
                is_name_key = key.startswith("name:")
                n = norm_name(raw.get("name") or (key[5:] if is_name_key else ""))
                if is_name_key:
                    if n:
                        keep(gr_name, n, entry, "granted_at")
                else:
                    keep(gr_id, key, entry, "granted_at")
                if n:
                    keep(gr_any, n, entry, "granted_at")
        self._index = {"act_id": act_id, "act_name": act_name, "act_any": act_any,
                       "grace_id": gr_id, "grace_name": gr_name, "grace_any": gr_any}
        return self._index

    @staticmethod
    def _pick(by_id: dict, by_name_only: dict, by_name_any: dict,
              artist_id, artist_name, field: str):
        """Juengster passender Eintrag: mit ID -> ID-Eintrag + reine
        Namens-Eintraege (nie die ID-Eintraege anderer Artists gleichen
        Namens); ohne ID -> alle Eintraege mit dem Namen."""
        variants = name_variants(artist_name)
        if artist_id:
            candidates = [by_id.get(artist_id)] + [by_name_only.get(v) for v in variants]
        else:
            candidates = [by_name_any.get(v) for v in variants]
        candidates = [c for c in candidates if c is not None]
        if not candidates:
            return None
        return max(candidates, key=lambda c: c[field] or datetime.min)

    def _best_hit(self, artist_id, artist_name) -> tuple[datetime, str | None] | None:
        with self._lock:
            idx = self._ensure_index()
            entry = self._pick(idx["act_id"], idx["act_name"], idx["act_any"],
                               artist_id, artist_name, field="last_seen")
            return (entry["last_seen"], entry["source"]) if entry else None

    # ------------------------------------------------------------------
    # Einmalige Uebernahmen in die geteilte Datei
    # ------------------------------------------------------------------

    def _migrate_appdata(self) -> bool:
        """Alte %APPDATA%-Datei dieses Rechners einmalig uebernehmen:
        Treffer + tracker_start, danach (mit nachgetragener Export-Historie
        und den Daten der anderen Rechner) die Gnaden — aber nur verdiente:
        der juengste Treffer vor der Gnade lag mindestens artist_stale_days
        zurueck. Die release-basierte Logik bis 08.11.2026 vergab Gnaden auch
        an nie getroffene Artists (82 Stueck) bzw. an Artists, deren Export
        nie aufgezeichnet wurde — die wuerden sonst die eine echte Gnade
        verbrauchen."""
        if self._data.get("migrated_appdata"):
            return False
        self._data["migrated_appdata"] = True
        legacy = _load_json(ARTIST_ACTIVITY_FILE)
        if not legacy:
            return True
        self._merge_legacy_hits(legacy)
        start = _parse(legacy.get("tracker_start"))
        own_start = _parse(self._data.get("tracker_start"))
        if start is not None and (own_start is None or start < own_start):
            self._data["tracker_start"] = start.isoformat(timespec="seconds")
        self._backfill_from_export_log()
        self._index = None
        try:
            from musicautomate.core.config import Config
            stale_days = int(Config().get("artist_stale_days", 180))
        except Exception:
            stale_days = 180
        grace_bucket = self._data.setdefault("grace", {})
        if self._read_only or self._corrupt_backups():
            # Die eigene Historie ist (noch) nicht da: gegen sie gemessen
            # saehen die bei der Migration verworfenen Alt-Gnaden verdient aus.
            return True
        for key, entry in (legacy.get("grace") or {}).items():
            if not isinstance(entry, dict):
                continue
            granted = _parse(entry.get("granted_at"))
            if granted is None:
                continue
            artist_id = None if key.startswith("name:") else key
            hit = self._best_hit(artist_id, entry.get("name") or key[5:])
            if hit is None:
                continue   # nie getroffen -> nicht bewertbar, keine Gnade
            if hit[0] < granted and (granted - hit[0]).total_seconds() < stale_days * 86400:
                continue   # Treffer lag weniger als die Schwelle zurueck -> unverdient
            grace_bucket[key] = dict(entry)
        self._index = None
        return True

    def _merge_legacy_hits(self, legacy: dict | None) -> bool:
        """Treffer der alten Einzeldatei uebernehmen, wo sie juenger sind."""
        if not legacy:
            return False
        bucket = self._data.setdefault("artists", {})
        changed = False
        for key, entry in (legacy.get("artists") or {}).items():
            if not isinstance(entry, dict) or not entry.get("last_seen"):
                continue
            old = bucket.get(key)
            if old is None or (entry.get("last_seen") or "") > (old.get("last_seen") or ""):
                bucket[key] = dict(entry)
                changed = True
        if changed:
            self._index = None
        return changed

    def _backfill_from_export_log(self) -> bool:
        """Export-Historie aus dem App-Log einmalig nachtragen ("[Export]
        Kopiert/Ueberschrieben: <datei> -> ..." mit Zeitstempel) — damit
        zaehlen auch die Exporte vor dem 08.11.2026, die nie aufgezeichnet
        wurden. Juengere Eintraege bleiben unangetastet."""
        if self._data.get("export_log_backfill"):
            return False
        self._data["export_log_backfill"] = True
        try:
            raw = Path(LOG_FILE).read_bytes()
        except OSError:
            return True
        bucket = self._data.setdefault("artists", {})
        for bline in raw.splitlines():
            try:
                line = bline.decode("utf-8")
            except UnicodeDecodeError:
                line = bline.decode("cp1252", errors="replace")
            m = _LOG_EXPORT_RE.search(line)
            ts = _LOG_TS_RE.match(line) if m else None
            if not ts:
                continue
            stamp = ts.group(1).replace(" ", "T")
            for a in artists_from_filename(m.group(1).strip()):
                key = self._artist_key(None, a["name"])
                old = bucket.get(key)
                if old is None or (old.get("last_seen") or "") < stamp:
                    bucket[key] = {"name": a["name"], "last_seen": stamp, "source": SOURCE_EXPORT}
        return True

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    @staticmethod
    def _artist_key(artist_id: str | None, artist_name: str | None = None) -> str | None:
        """Bucket-Key: id wenn vorhanden, sonst name:<normalisiert>."""
        if artist_id:
            return artist_id
        n = norm_name(artist_name)
        return f"name:{n}" if n else None

    def _corrupt_backups(self) -> list[Path]:
        """Beiseitegelegte eigene Dateien (.corrupt-<zeit>), juengste zuerst."""
        try:
            found = self._path.parent.glob(f"{self._path.name}.corrupt-*")
            return sorted(found, key=lambda p: p.name, reverse=True)
        except OSError:
            return []

    def _load(self) -> dict:
        """Eigene Datei laden. Existiert sie, ist aber (Sync-Client/Virenscanner
        haelt sie, kaputt nach Absturz) nicht lesbar: kurz erneut versuchen,
        dann als .corrupt-<zeit> beiseitelegen und in DIESER Sitzung nichts
        schreiben (_read_only) — sonst ersetzte das erste _save die Historie
        durch eine ohne die eigenen Treffer bzw. ueberschriebe die intakte,
        nur gesperrte Datei (Audit 30.11.2026). Fehlt die Datei beim naechsten
        Start, wird die juengste lesbare Sicherung zurueckgeholt."""
        if not self._path.exists():
            for backup in self._corrupt_backups():
                data = _load_json(backup)
                if data is not None:
                    self._restored = True
                    return data
            return {}
        for attempt in range(3):
            data = _load_json(self._path)
            if data is not None:
                return data
            time.sleep(0.3)
        self._read_only = True
        try:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            os.replace(self._path, self._path.with_name(f"{self._path.name}.corrupt-{stamp}"))
        except OSError:
            pass
        return {}

    def _save(self) -> None:
        if self._read_only:
            return   # eigene Datei war unlesbar (s. _load)
        # Atomar via Temp-Datei + os.replace: direktes open("w") truncatete
        # zuerst — ein Fehler zwischen Truncate und Dump zerstoerte die
        # komplette Aktivitaetshistorie (Audit 2026-08-31).
        tmp = self._path.with_suffix(".json.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
        except OSError:
            pass
        finally:
            if tmp.exists():
                try:
                    os.remove(tmp)
                except OSError:
                    pass
