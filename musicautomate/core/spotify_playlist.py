"""Spotify-Playlist lesen — gemeinsamer Kern fuer Downloader, Extended Finder
und die Playlist-Vorschau der GUI-Seiten (Laden beim Oeffnen des Moduls).

Bewusst OHNE spotipy-Import auf Modulebene: die GUI-Seiten importieren
dieses Modul beim Seitenaufbau (has_cached_spotify_token laeuft auf dem
GUI-Thread), spotipy kommt erst im Hintergrund-Worker ueber
core.spotify_session dazu. Fehlt spotipy, meldet die Vorschau das als
Fehler (der DiscoveryWorker hat bewusst keinen Auto-Install-Loop);
nachinstalliert wird es wie bisher beim Start eines Laufs.
"""

import json
import re
from pathlib import Path

from musicautomate.core.config import Config, SPOTIFY_CACHE_FILE, SPOTIFY_SCOPE
from musicautomate.core.i18n import t

# Nur die Felder, die Downloader/Finder/GUI brauchen: duration_ms + album.images
# fuer die Playlist-Ansicht (Laenge + Cover-Thumbnail), artists(id,name) fuer
# den Artist-Watcher (genaue Spotify-Artist-ID beim Match).
PLAYLIST_FIELDS = "items(track(id,name,duration_ms,artists(id,name),album(images))),next"


class SpotifyLoginRequired(RuntimeError):
    """Die Playlist-Vorschau hat kein brauchbares Spotify-Token (totes
    Refresh-Token: make_spotify hat den Cache verworfen). Die Vorschau
    oeffnet dafuer bewusst KEINEN Browser — der Lauf-Start tut das."""


def extract_playlist_id(url) -> str | None:
    """Liest die Spotify-Playlist-ID aus einer URL ODER einer URI.

    Akzeptiert sowohl 'open.spotify.com/playlist/<id>' als auch die URI-Form
    'spotify:playlist:<id>'. Gibt None zurueck wenn nichts passt — der Aufrufer
    soll dann eine klare Fehlermeldung loggen statt mit einem IndexError/None
    in einen Spotify-Call zu laufen.
    """
    if not url:
        return None
    m = re.search(r"playlist[/:]([A-Za-z0-9]+)", url)
    return m.group(1) if m else None


def fetch_playlist_tracks(sp, playlist_id, cancel_check=None) -> list[dict]:
    """Alle Tracks der Playlist (paginiert) als flache Dicts:
    id / artist / artists / title / duration_ms / cover_url.

    cancel_check: optional Callable() -> bool; True bricht ZWISCHEN den
    Seiten ab (Rueckgabe = bis dahin gelesene Tracks). Items ohne Track
    bzw. ohne ID (Local Files, geloeschte Tracks) werden uebersprungen.
    """
    tracks: list[dict] = []
    results = sp.playlist_items(playlist_id, fields=PLAYLIST_FIELDS)
    while results:
        for item in results.get("items") or []:
            track = item.get("track")
            if not track or not track.get("id"):
                continue
            artist_objs = track.get("artists") or []
            tracks.append({
                "id": track["id"],
                "artist": ", ".join(a.get("name", "") for a in artist_objs),
                "artists": [
                    {"id": a.get("id"), "name": a.get("name")}
                    for a in artist_objs
                    if a.get("id") or a.get("name")
                ],
                "title": track.get("name", ""),
                "duration_ms": track.get("duration_ms", 0),
                "cover_url": _smallest_cover(track),
            })
        if not results.get("next"):
            break
        if cancel_check and cancel_check():
            break
        results = sp.next(results)
    return tracks


def _smallest_cover(track: dict) -> str | None:
    """Letztes Album-Image ist das kleinste (~64x64) — ideal als Thumbnail."""
    images = (track.get("album") or {}).get("images") or []
    return images[-1].get("url") if images else None


def playlist_entry(track: dict) -> dict:
    """Reduziert einen Track aus fetch_playlist_tracks auf die Felder der
    Playlist-Ansicht (PlaylistTable/PlaylistTiles.set_tracks)."""
    return {
        "id": track.get("id", ""),
        "title": track.get("title", ""),
        "artist": track.get("artist", ""),
        "duration_ms": track.get("duration_ms", 0),
        "cover_url": track.get("cover_url"),
    }


def load_playlist_entries(log=None, cancel_check=None) -> list[dict] | None:
    """Playlist aus der Config (playlist_url + Spotify-Zugangsdaten) laden und
    als GUI-Eintraege zurueckgeben — der Kern der Vorschau beim Oeffnen der
    Downloader-/Finder-Seite. Laeuft im Hintergrund-Thread.

    Oeffnet NIE den OAuth-Browser: der Client wird mit open_browser=False
    gebaut, und hat make_spotify das Cache-Token verworfen (invalid_grant),
    wird SpotifyLoginRequired gemeldet statt in den Login-Flow zu laufen —
    ein blosser Tab-Klick soll kein Browserfenster oeffnen und den Worker-
    Thread nicht in spotipys Redirect-Warteschleife haengen lassen.

    Returns: Liste der Eintraege, oder None wenn per cancel_check abgebrochen.
    Raises: ValueError bei ungueltiger Playlist-URL (gleiche Meldung wie die
    Laeufe); SpotifyLoginRequired ohne brauchbares Token;
    SpotifyCredentialsError bei fehlenden/Platzhalter- oder von Spotify
    abgelehnten (invalid_client) Client-Zugangsdaten; sonstige Spotify-/
    Netzfehler werden durchgereicht (Aufrufer zeigt sie).
    """
    # Lazy: spotipy erst hier (Worker-Thread), nicht beim Seitenaufbau.
    from musicautomate.core.spotify_session import make_spotify

    cfg = Config()
    playlist_id = extract_playlist_id(cfg["playlist_url"])
    if not playlist_id:
        raise ValueError(t("Ungültige Playlist-URL — erwarte open.spotify.com/playlist/... oder spotify:playlist:..."))
    sp = make_spotify(
        cfg["spotify_client_id"], cfg["spotify_client_secret"], cfg["spotify_redirect_uri"],
        open_browser=False, log=log,
    )
    cache_handler = getattr(getattr(sp, "auth_manager", None), "cache_handler", None)
    if cache_handler is not None and cache_handler.get_cached_token() is None:
        raise SpotifyLoginRequired("kein brauchbares Spotify-Token im Cache")
    tracks = fetch_playlist_tracks(sp, playlist_id, cancel_check=cancel_check)
    if cancel_check and cancel_check():
        return None
    return [playlist_entry(tr) for tr in tracks]


def has_cached_spotify_token(cache_path=SPOTIFY_CACHE_FILE, scope=SPOTIFY_SCOPE) -> bool:
    """True, wenn im geteilten Token-Cache ein brauchbares Token liegt: mit
    Refresh-Token und allen Scopes, die die App braucht — dieselbe Pruefung,
    mit der spotipy (SpotifyOAuth.validate_token) ein Cache-Token akzeptiert.

    Gate der Playlist-Vorschau: ohne solches Token wuerde make_spotify beim
    ersten API-Call den OAuth-Browser oeffnen — das soll ein blosser Tab-
    Klick nicht ausloesen (der Lauf-Start darf es). Ein abgelaufenes
    Refresh-Token (invalid_grant) erkennt erst make_spotify; das ist selten
    und wird dort wie bei den Laeufen behandelt.
    """
    try:
        token = json.loads(Path(cache_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(token, dict) or not token.get("refresh_token"):
        return False
    need = set((scope or "").split())
    have = set((token.get("scope") or "").split())
    return need <= have
