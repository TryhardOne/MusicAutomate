"""
Artist-Watcher-Status — der READ-ONLY-Blick auf das, was der Watcher
(core/followed_artists_check.py) beim naechsten Lauf entscheiden wuerde.

Das Watcher-Modul (gui/pages/watcher_page.py) zeigt pro gefolgtem Spotify-
Artist, wie lange sein letzter Treffer (Zotify-Download bzw. Extended-Finder-
Upgrade, ArtistActivityTracker) zurueckliegt und wo er auf der Stale-Uhr
steht. Hier wird NICHTS persistiert: keine Gnade gewaehrt, kein Tracker-
Eintrag veraendert. Deshalb kennt der Status neben ok/grace/stale den
Zustand "candidate": ueber der Schwelle, Gnade noch frei — der naechste
Watcher-Lauf gewaehrt sie (Uhr-Reset). Und "unrated": noch nie getroffen,
keine Uhr, nicht bewertbar.

Uhr-Logik = decide_artist() (Anker: last_seen; eine juengere Gnade verankert
nach vorn) — bewusst in einer eigenen, seiteneffektfreien Funktion
gespiegelt (classify_artist), damit die Tabelle den Zustand ohne Lauf zeigt.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from musicautomate.core.artist_activity import ArtistActivityTracker, norm_name
from musicautomate.core.config import APP_DATA_DIR, Config

# Letzte erfolgreich geladene Follow-Liste (Watcher-Lauf oder Seite) —
# Offline-/Login-Fallback der Seite, damit sie die ECHTEN gefolgten Artists
# zeigt statt aller je getroffenen Artists aus dem Tracker.
FOLLOWED_CACHE_FILE = APP_DATA_DIR / "followed_artists_cache.json"

STATE_UNRATED = "unrated"      # noch nie getroffen -> keine Uhr, nicht bewertbar
STATE_OK = "ok"                # innerhalb der Schwelle
STATE_GRACE = "grace"          # lebt auf einer gewaehrten Gnadenfrist
STATE_CANDIDATE = "candidate"  # ueber der Schwelle, Gnade noch frei -> Lauf gewaehrt sie
STATE_STALE = "stale"          # ueber der Schwelle, Gnade verbraucht -> Entfolgen vorschlagen

ANCHOR_SEEN = "seen"      # letzter Treffer
ANCHOR_START = "start"    # nie getroffen (unrated, kein Anker)
ANCHOR_GRACE = "grace"    # granted_at einer Gnadenfrist

# Payload-Marker (load_watch_status -> "followed"): die gefolgten Artists
# konnten nicht geladen werden, weil kein brauchbares Spotify-Token im Cache
# liegt. Die Seite zeigt dann die Tracker-Daten + einen Login-Hinweis.
FOLLOWED_LOGIN_REQUIRED = "login-required"
# Payload-Marker: Follow-Liste stammt aus FOLLOWED_CACHE_FILE (payload["cached_at"]).
FOLLOWED_CACHED = "cached"

# Sitzungs-Cache: in DIESER App-Sitzung per Rechtsklick entfolgte Artists
# (id -> name). Sie bleiben bis zum Beenden in der Watcher-Tabelle stehen
# (grau, "entfolgt") — auch wenn Spotify sie in der Follow-Liste noch kurz
# weiterliefert. Wieder-Folgen entfernt den Eintrag. Bewusst nur im
# Prozess, nicht auf Platte.
SESSION_UNFOLLOWED: dict[str, str] = {}


def mark_unfollowed(artist_id: str, name: str) -> None:
    if artist_id:
        SESSION_UNFOLLOWED[artist_id] = name or artist_id


def mark_followed(artist_id: str) -> None:
    SESSION_UNFOLLOWED.pop(artist_id, None)


def is_session_unfollowed(artist_id: str | None) -> bool:
    return bool(artist_id) and artist_id in SESSION_UNFOLLOWED


def set_follow_state(sp, artist_id: str, name: str, follow: bool) -> None:
    """Spotify-Follow-Status setzen (Scope user-follow-modify) und den
    Sitzungs-Cache nachziehen. Fehler der API werden durchgereicht.

    Endpunkt: PUT/DELETE /me/library mit {"uris": ["spotify:artist:<id>"]}.
    Spotify hat PUT/DELETE /me/following fuer Development-Mode-Apps im
    Februar 2026 entfernt (bestehende Apps am 09.03.2026 migriert) —
    spotipys user_follow_artists/user_unfollow_artists rufen noch den alten
    Pfad und bekaemen 403/404. GET /me/following (Follow-Liste) blieb.
    Extended-Quota-Apps akzeptieren den neuen Pfad ebenfalls."""
    if not artist_id:
        raise ValueError("Artist ohne Spotify-ID")
    payload = {"uris": [f"spotify:artist:{artist_id}"]}
    if follow:
        sp._put("me/library", payload=payload)
        mark_followed(artist_id)
    else:
        sp._delete("me/library", payload=payload)
        mark_unfollowed(artist_id, name)

# Sortier-Rang der Zustaende (collect_statuses: kritischste zuerst, nicht
# bewertbare ganz unten).
STATE_SEVERITY = {STATE_UNRATED: -1, STATE_OK: 0, STATE_GRACE: 1, STATE_CANDIDATE: 2, STATE_STALE: 3}


@dataclass(frozen=True)
class ArtistStatus:
    artist_id: str | None
    name: str
    followed: bool                 # in der Spotify-Follow-Liste (False = nur im Tracker)
    last_seen: datetime | None
    source: str | None             # "zotify" | "finder" | None
    anchor: datetime | None        # None = unrated (keine Uhr)
    anchor_kind: str               # ANCHOR_SEEN | ANCHOR_START | ANCHOR_GRACE
    days_silent: int               # 0 fuer unrated
    days_left: int                 # Tage bis zur Schwelle (<= 0 = darueber; stale_days fuer unrated)
    grace_count: int
    grace_granted_at: datetime | None
    grace_left: int                # noch freie Gnaden (grace_max - count, >= 0)
    state: str                     # STATE_*
    image_url: str | None = None
    # False = Follow-Status UNBEKANNT (keine Follow-Liste: Login noetig/
    # Fehler ohne Cache) — dann heisst followed=False nicht "entfolgt".
    follow_known: bool = True


def classify_artist(
    *,
    last_seen: datetime | None,
    grace_count: int,
    grace_granted_at: datetime | None,
    now: datetime,
    stale_days: int,
    grace_max: int,
) -> tuple[str, datetime | None, str, int, int]:
    """Seiteneffektfreier Zwilling von decide_artist(): (state, anchor,
    anchor_kind, days_silent, days_left). Ueber der Schwelle mit freier Gnade
    ist das Ergebnis STATE_CANDIDATE (der Lauf gewaehrt die Gnade); ohne
    Treffer STATE_UNRATED (keine Uhr)."""
    if last_seen is None:
        return STATE_UNRATED, None, ANCHOR_START, 0, int(stale_days)
    anchor, kind = last_seen, ANCHOR_SEEN
    if grace_granted_at is not None and grace_granted_at > anchor:
        anchor, kind = grace_granted_at, ANCHOR_GRACE

    silent_seconds = (now - anchor).total_seconds()
    days_silent = int(silent_seconds // 86400)
    days_left = int(stale_days) - days_silent

    if silent_seconds < stale_days * 86400:
        state = STATE_GRACE if kind == ANCHOR_GRACE else STATE_OK
    elif grace_count < grace_max:
        state = STATE_CANDIDATE
    else:
        state = STATE_STALE
    return state, anchor, kind, days_silent, days_left


def watcher_settings(cfg=None) -> dict:
    """Die Watcher-Parameter aus der Config — exakt wie FollowedArtistsCheck
    sie liest."""
    cfg = cfg or Config()
    return {
        "stale_days": int(cfg.get("artist_stale_days", 180)),
        "grace_max": int(cfg.get("artist_grace_max", 1)),
    }


def collect_statuses(
    followed: list[dict] | None,
    tracker: ArtistActivityTracker | None = None,
    *,
    now: datetime | None = None,
    settings: dict | None = None,
) -> list[ArtistStatus]:
    """Status je Artist. followed = Spotify-Follow-Liste (Dicts mit id/name,
    optional image_url) — None, wenn sie nicht geladen werden konnte: dann
    werden die Tracker-Eintraege selbst gelistet (followed=False), damit die
    Seite auch offline etwas zeigt.

    Sortierung: kritischste zuerst (stale > candidate > grace > ok > unrated),
    innerhalb eines Zustands die laengste Stille oben, dann Name — die
    "kaeltesten" Artists stehen oben, nicht bewertbare ganz unten."""
    tracker = tracker or ArtistActivityTracker()
    reload = getattr(tracker, "reload", None)
    if callable(reload):
        reload()   # Treffer der anderen Rechner frisch lesen
    settings = settings or watcher_settings()
    now = now or datetime.now()
    # Notfall-Sitzung des Trackers: Treffer anderer Rechner fehlen — keine
    # Entfolgen-Vorschlaege auf dieser Grundlage (Audit 30.11.2026, quer Q3).
    degraded = bool(getattr(tracker, "degraded", False))
    stale_days = settings["stale_days"]
    grace_max = settings["grace_max"]

    if followed is None:
        entries = []
        records = {k: v for k, v in tracker.all_records().items() if isinstance(v, dict)}
        # Ein Artist kann unter seiner id UND unter "name:<lower>" liegen
        # (Finder-Treffer ohne Spotify-ID): die Namenszeile entfaellt dann,
        # die id-Zeile schlaegt per Name-Fallback ohnehin beide Eintraege nach.
        id_names = {
            norm_name(v.get("name"))
            for k, v in records.items() if not k.startswith("name:")
        }
        listed_names: set = set()
        for key, rec in records.items():
            if key.startswith("name:"):
                n = norm_name(rec.get("name") or key[5:])
                if n in id_names or n in listed_names:
                    continue
                listed_names.add(n)
            artist_id = None if key.startswith("name:") else key
            entries.append({
                "id": artist_id,
                "name": rec.get("name") or key,
                "followed": False,
                "follow_known": False,
            })
    else:
        entries = []
        seen_ids: set = set()
        for a in followed:
            if not isinstance(a, dict):
                continue
            aid = a.get("id")
            seen_ids.add(aid)
            # In dieser Sitzung entfolgt -> nicht mehr "followed", auch wenn
            # Spotify die Liste noch nicht nachgezogen hat.
            entries.append(dict(a, followed=not is_session_unfollowed(aid)))
        # Snapshot: der Follow-Worker schreibt den Cache aus seinem Thread,
        # waehrend die Discovery hier iteriert.
        for aid, name in list(SESSION_UNFOLLOWED.items()):
            if aid not in seen_ids:
                entries.append({"id": aid, "name": name, "followed": False})

    statuses: list[ArtistStatus] = []
    for a in entries:
        artist_id = a.get("id")
        name = a.get("name") or "<unknown>"
        last_seen = tracker.get_last_seen(artist_id, name)
        source = tracker.get_source(artist_id, name)
        grace_count, grace_granted_at = tracker.get_grace(artist_id, name)
        state, anchor, kind, days_silent, days_left = classify_artist(
            last_seen=last_seen,
            grace_count=grace_count,
            grace_granted_at=grace_granted_at,
            now=now,
            stale_days=stale_days,
            grace_max=grace_max,
        )
        if degraded and state in (STATE_CANDIDATE, STATE_STALE):
            state = STATE_UNRATED
        statuses.append(ArtistStatus(
            artist_id=artist_id,
            name=name,
            followed=bool(a.get("followed", True)),
            last_seen=last_seen,
            source=source,
            anchor=anchor,
            anchor_kind=kind,
            days_silent=days_silent,
            days_left=days_left,
            grace_count=grace_count,
            grace_granted_at=grace_granted_at,
            grace_left=max(0, grace_max - grace_count),
            state=state,
            image_url=a.get("image_url"),
            follow_known=bool(a.get("follow_known", True)),
        ))

    statuses.sort(key=lambda s: (STATE_SEVERITY.get(s.state, 0) * -1, -s.days_silent, s.name.lower()))
    return statuses



def summarize(statuses: list[ArtistStatus]) -> dict:
    """Zaehler fuer die Statuszeile: total + je Zustand + nie getroffen
    (= unrated) — nur ueber gefolgte Artists (bzw. alle, wenn der
    Follow-Status unbekannt ist); entfolgte zaehlen separat unter "unfollowed"."""
    counts = {"total": 0, "never_seen": 0, "unfollowed": 0}
    for state in (STATE_UNRATED, STATE_OK, STATE_GRACE, STATE_CANDIDATE, STATE_STALE):
        counts[state] = 0
    for s in statuses:
        if s.follow_known and not s.followed:
            counts["unfollowed"] += 1
            continue
        counts["total"] += 1
        counts[s.state] = counts.get(s.state, 0) + 1
        if s.last_seen is None:
            counts["never_seen"] += 1
    return counts


def save_followed_cache(followed: list[dict], path=None) -> None:
    """Follow-Liste atomar cachen (best-effort, Fehler still)."""
    path = path or FOLLOWED_CACHE_FILE
    tmp = path.with_suffix(".json.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({
                "cached_at": datetime.now().isoformat(timespec="seconds"),
                "artists": [
                    {"id": a.get("id"), "name": a.get("name"), "image_url": a.get("image_url")}
                    for a in followed if isinstance(a, dict)
                ],
            }, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass
    finally:
        if tmp.exists():
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_followed_cache(path=None) -> tuple[list[dict], datetime | None] | None:
    """(Artists, cached_at) aus dem Cache — None, wenn keiner/unlesbar."""
    path = path or FOLLOWED_CACHE_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    artists = data.get("artists") if isinstance(data, dict) else None
    if not isinstance(artists, list):
        return None
    try:
        cached_at = datetime.fromisoformat(data.get("cached_at") or "")
    except ValueError:
        cached_at = None
    return [a for a in artists if isinstance(a, dict)], cached_at


def fetch_followed_artists_preview(log: Callable[[str], None] | None = None) -> list[dict] | str:
    """Follow-Liste fuer die Seite laden — OHNE jemals den OAuth-Browser zu
    oeffnen (wie die Playlist-Vorschau): Client mit open_browser=False, und
    ohne brauchbares Cache-Token kommt FOLLOWED_LOGIN_REQUIRED zurueck statt
    in spotipys Redirect-Warteschleife zu laufen. Ein blosser Tab-Klick darf
    kein Browserfenster aufmachen; der Watcher-Lauf (Start-Button) darf es.

    Returns: Liste {id, name, image_url} oder FOLLOWED_LOGIN_REQUIRED.
    Raises: SpotifyCredentialsError / Netzfehler (Aufrufer zeigt sie)."""
    # Lazy: spotipy erst im Worker-Thread, nicht beim Seitenaufbau.
    from musicautomate.core.spotify_session import make_spotify
    from musicautomate.core.followed_artists_check import FollowedArtistsCheck

    cfg = Config()
    sp = make_spotify(
        cfg["spotify_client_id"], cfg["spotify_client_secret"], cfg["spotify_redirect_uri"],
        open_browser=False, log=log,
    )
    cache_handler = getattr(getattr(sp, "auth_manager", None), "cache_handler", None)
    if cache_handler is not None and cache_handler.get_cached_token() is None:
        return FOLLOWED_LOGIN_REQUIRED
    return FollowedArtistsCheck._fetch_followed_artists(sp)


def load_watch_status(
    log: Callable[[str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict | None:
    """Kern der Seiten-Discovery (laeuft im DiscoveryWorker-Thread).

    Returns Payload:
        {
          "artists":   list[ArtistStatus],
          "followed":  "ok" | FOLLOWED_CACHED | FOLLOWED_LOGIN_REQUIRED | "error",
          "error":     str | None   (Fehlertext bei Netz-/Credential-Fehler),
          "cached_at": datetime | None  (bei FOLLOWED_CACHED),
          "settings":  watcher_settings(),
          "tracker_start": datetime,
        }
    oder None, wenn per cancel_check abgebrochen. Ohne frische Follow-Liste
    (Login noetig, Netzfehler, Client-ID fehlt) kommt die zuletzt gecachte
    Liste (FOLLOWED_CACHED, followed bleibt "ok"-aehnlich bewertet); ohne
    Cache werden die Tracker-Eintraege gelistet — die Seite bleibt nutzbar,
    zeigt aber den Grund."""
    from musicautomate.core.spotify_playlist import has_cached_spotify_token

    settings = watcher_settings()
    tracker = ArtistActivityTracker()
    followed: list[dict] | None = None
    followed_state = "ok"
    error = None

    if not has_cached_spotify_token():
        followed_state = FOLLOWED_LOGIN_REQUIRED
    else:
        try:
            result = fetch_followed_artists_preview(log=log)
        except Exception as exc:  # Credentials / Netz — Seite zeigt den Text
            from musicautomate.core.spotify_session import describe_network_error
            followed_state, error = "error", describe_network_error(exc)
        else:
            if result == FOLLOWED_LOGIN_REQUIRED:
                followed_state = FOLLOWED_LOGIN_REQUIRED
            else:
                followed = result
                save_followed_cache(followed)

    cached_at = None
    if followed is None:
        cached = load_followed_cache()
        if cached is not None:
            followed, cached_at = cached
            followed_state = FOLLOWED_CACHED if followed_state != "error" else "error"
            # Bei Netzfehler bleibt "error" (Grund anzeigen), die Liste ist
            # aber die gecachte — die Seite nennt beides.

    if cancel_check and cancel_check():
        return None

    return {
        "artists": collect_statuses(followed, tracker, settings=settings),
        "followed": followed_state,
        "error": error,
        "cached_at": cached_at,
        "settings": settings,
        "tracker_start": tracker.tracker_start,
        # Nach collect_statuses (dessen reload() kann die Ablage gefunden haben).
        "degraded": bool(getattr(tracker, "degraded", False)),
    }
