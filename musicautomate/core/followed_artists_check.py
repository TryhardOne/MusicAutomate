"""
FollowedArtistsCheck — der Watcher-Lauf des Artist-Watcher-Moduls
(gui/pages/watcher_page.py, Button "Watcher ausfuehren").

Aufgabe:
  * lade die auf Spotify gefolgten Artists des Users (user-follow-read)
  * vergleiche mit dem ArtistActivityTracker (letzter Treffer per
    Zotify-Download, Finder-Upgrade oder Export — von allen Rechnern)
  * Stale-Uhr pro Artist (artist_stale_days, default 180):
      - noch nie getroffen           -> "unrated": nicht bewertbar, keine Uhr
      - < stale_days still           -> ok
      - >= stale_days, Gnade frei    -> einmalig Gnade (Uhr-Reset auf jetzt)
      - >= stale_days nach der Gnade -> stale = Vorschlag, den Artist zu
                                        entfolgen (Watcher-Tabelle, rot)

Die Konsole bekommt nur Zusammenfassungen (Gnaden-Vergaben als Spur, ein
roter Hinweis mit der Zahl der Entfolgen-Vorschlaege) — die Details stehen in
der Watcher-Tabelle. Bis 08.11.2026 listete der Lauf jeden stale Artist rot
in der Konsole und lief automatisch nach jedem Export; ausserdem zaehlte er
vor der Gnade die Releases des Artists (ArtistReleaseCounter) und flaggte
Artists mit genug Releases sofort. Beides ist weg: der Lauf gehoert zum Modul,
und die Gnade ist bedingungslos einmalig.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

import spotipy

from musicautomate.core.artist_activity import ArtistActivityTracker
from musicautomate.core.config import Config
from musicautomate.core.i18n import t
from musicautomate.core.spotify_session import make_spotify


VERDICT_UNRATED = "unrated"   # noch nie getroffen -> nicht bewertbar
VERDICT_OK = "ok"
VERDICT_GRACE = "grace"       # jetzt Gnade gewaehren (Uhr-Reset)
VERDICT_STALE = "stale"       # Gnade verbraucht -> Entfolgen vorschlagen


@dataclass(frozen=True)
class Decision:
    """Ergebnis der reinen Stale-Entscheidung fuer einen Artist."""

    verdict: str             # VERDICT_*
    days_silent: int         # 0 fuer unrated
    new_grace_count: int     # zu persistierender Grace-Zaehler


def decide_artist(
    *,
    last_seen: datetime | None,
    grace_count: int,
    grace_granted_at: datetime | None,
    now: datetime,
    stale_days: int,
    grace_max: int,
) -> Decision:
    """Reine State-Machine: unrated / ok / grace / stale fuer EINEN Artist.

    Anker der Uhr ist der letzte Treffer; eine juengere Gnade verankert die
    Uhr neu nach vorn. Ohne Treffer gibt es keine Uhr — ein Artist, der noch
    nie durch Downloader oder Finder lief, kann nicht bewertet werden
    (bis 08.11.2026 diente tracker_start als Ersatz-Anker: am Tag, an dem
    der Tracker 180 Tage alt wurde, kippten 260 nie getroffene Artists auf
    einmal ueber die Schwelle).

    grace_max == 0 schaltet die Gnade ab: jeder stale-Kandidat ist sofort stale.
    """
    if last_seen is None:
        return Decision(VERDICT_UNRATED, 0, grace_count)

    anchor = last_seen
    if grace_granted_at is not None and grace_granted_at > anchor:
        anchor = grace_granted_at

    silent_seconds = (now - anchor).total_seconds()
    days_silent = int(silent_seconds // 86400)

    if silent_seconds < stale_days * 86400:
        return Decision(VERDICT_OK, days_silent, grace_count)
    if grace_count < grace_max:
        return Decision(VERDICT_GRACE, days_silent, grace_count + 1)
    return Decision(VERDICT_STALE, days_silent, grace_count)


class FollowedArtistsCheck:
    def __init__(
        self,
        log: Callable[[str], None] | None = None,
        alert_log: Callable[[str], None] | None = None,
    ):
        self._log = log or (lambda _msg: None)
        # alert_log: gleiche Signatur wie log, aber Empfaenger rendert rot.
        # Wenn kein eigener Alert-Sink uebergeben wurde, faellt das auf den
        # normalen Log-Sink zurueck (Output erscheint dann unmarkiert).
        self._alert = alert_log or self._log

        cfg = Config()
        self._client_id = cfg["spotify_client_id"]
        self._client_secret = cfg["spotify_client_secret"]
        self._redirect_uri = cfg["spotify_redirect_uri"]
        self._stale_days = int(cfg.get("artist_stale_days", 180))
        self._grace_max = int(cfg.get("artist_grace_max", 1))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _result(self, **extra) -> dict:
        base = {"total": 0, "stale": 0, "graced": 0, "never_seen": 0,
                "threshold_days": self._stale_days}
        base.update(extra)
        return base

    def run(
        self,
        progress_cb: Callable[[int, int], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict:
        """Liefert dict mit total/stale/graced/never_seen/threshold_days
        (never_seen = nicht bewertbare Artists ohne Treffer).
        cancel_check: zwischen zwei Artists geprueft (Stop im Watcher-Modul)
        -> Ergebnis mit aborted=True, Gnaden bis dahin bleiben gewaehrt."""
        self._log(t("Prüfe gefolgte Spotify-Artists auf Aktivität..."))

        if self._client_id in ("", None, "YOUR_SPOTIFY_CLIENT_ID"):
            self._log(t("Spotify-Client-ID nicht konfiguriert — Watcher übersprungen."))
            return self._result(skipped=True)

        try:
            sp = self._create_spotify()
            artists = self._fetch_followed_artists(sp)
        except Exception as exc:
            self._log(t("Konnte gefolgte Artists nicht laden: {err}").format(err=exc))
            return self._result(error=str(exc))

        self._log(t("{count} gefolgte Artists geladen.").format(count=len(artists)))
        # Follow-Liste fuer das Watcher-Modul cachen (Offline-/Login-Fallback).
        try:
            from musicautomate.core.artist_watch_status import save_followed_cache
            save_followed_cache(artists)
        except Exception:
            pass

        tracker = ArtistActivityTracker()
        # Treffer der anderen Rechner (geteilte Ablage in newTracks) frisch lesen.
        tracker.reload()
        # Notfall-Sitzung (geteilte Ablage nicht erreichbar ODER eigene Datei
        # unlesbar): Treffer fehlen, aktive Artists saehen still aus. EINE
        # Warnung, keine Gnade, keine Entfolgen-Vorschlaege (Audit 30.11.2026,
        # quer Q3; der Wortlaut nennt beide Ursachen).
        # degraded nur lesen, nicht neu pruefen.
        if getattr(tracker, "degraded", False):
            self._alert(t("Angaben zur Artist-Aktivität unvollständig (geteilte Ablage im Musikordner nicht erreichbar oder eigene Aktivitätsdatei unlesbar) — in diesem Lauf keine Stale-Hinweise und Entfolgen-Vorschläge."))
            return self._result(total=len(artists), degraded=True)
        now = datetime.now()

        stale_count = 0
        graced: list[tuple[str, int]] = []   # (name, days_silent)
        never_seen_count = 0

        for idx, a in enumerate(artists, start=1):
            if cancel_check and cancel_check():
                self._log(t("Watcher abgebrochen."))
                return self._result(total=len(artists), stale=stale_count, graced=len(graced),
                                    never_seen=never_seen_count, aborted=True)
            artist_id = a.get("id")
            artist_name = a.get("name", "<unknown>")
            last_seen = tracker.get_last_seen(artist_id, artist_name)
            grace_count, grace_granted_at = tracker.get_grace(artist_id, artist_name)

            decision = decide_artist(
                last_seen=last_seen,
                grace_count=grace_count,
                grace_granted_at=grace_granted_at,
                now=now,
                stale_days=self._stale_days,
                grace_max=self._grace_max,
            )

            if decision.verdict == VERDICT_UNRATED:
                never_seen_count += 1
                if grace_count:
                    # Ein nie getroffener Artist traegt keine Gnade (Altlast
                    # des tracker_start-Ankers vom 08.11.2026): aufraeumen,
                    # damit seine erste echte Stale-Phase die Gnade bekommt.
                    tracker.clear_grace(artist_id, artist_name)
            elif decision.verdict == VERDICT_GRACE:
                tracker.grant_grace(artist_id, artist_name)
                graced.append((artist_name, decision.days_silent))
                self._log(
                    t("Gnade gewährt: {name} ({days} Tage ohne Treffer) — Uhr zurückgesetzt").format(
                        name=artist_name, days=decision.days_silent,
                    )
                )
            elif decision.verdict == VERDICT_STALE:
                stale_count += 1

            if progress_cb:
                progress_cb(idx, len(artists))

        if stale_count:
            self._alert(
                t("{n} Artist(s) auch nach der Gnade >= {days} Tage ohne Treffer — Vorschlag: entfolgen (Watcher-Tabelle, Rechtsklick).").format(
                    n=stale_count, days=self._stale_days,
                )
            )
        if graced:
            self._log(t("{n} Artist(s) neu auf Gnadenfrist.").format(n=len(graced)))
        if not stale_count and not graced:
            self._log(
                t("Kein gefolgter Artist über der Schwelle von {days} Tagen ({unrated} noch nie getroffen, nicht bewertet).").format(
                    days=self._stale_days, unrated=never_seen_count,
                )
            )

        return self._result(total=len(artists), stale=stale_count, graced=len(graced),
                            never_seen=never_seen_count)

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _create_spotify(self) -> spotipy.Spotify:
        return make_spotify(
            self._client_id, self._client_secret, self._redirect_uri,
            open_browser=True, log=self._log,
        )

    @staticmethod
    def _fetch_followed_artists(sp: spotipy.Spotify) -> list[dict]:
        """Pagination ueber sp.current_user_followed_artists (cursor-based)."""
        artists: list[dict] = []
        results = sp.current_user_followed_artists(limit=50)
        while results:
            block = results.get("artists", {})
            for item in block.get("items", []):
                images = item.get("images") or []
                artists.append({
                    "id": item.get("id"),
                    "name": item.get("name", "<unknown>"),
                    # Kleinstes Bild (Spotify sortiert gross -> klein) fuer das
                    # Watcher-Modul; der Check selbst ignoriert das Feld.
                    "image_url": (images[-1] or {}).get("url") if images else None,
                })
            if block.get("next"):
                results = sp.next(block)
            else:
                break
        return artists
