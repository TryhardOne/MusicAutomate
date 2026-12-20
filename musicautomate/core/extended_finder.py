"""
Extended Finder - sucht laengere/bessere Versionen auf externen Shops.
Nutzt SoundCloud, Hypeddit, Beatport, Bandcamp, Hardtunes, Blackreaper.
"""

import os
import traceback
import webbrowser
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from threading import Lock, Event
import threading
import time

from musicautomate.core.artist_activity import ArtistActivityTracker
from musicautomate.core.config import Config, DEFAULTS, FOUND_UPGRADES_FILE
from musicautomate.core import skip_list
from musicautomate.core.i18n import t
from musicautomate.core.library_index import (
    LibraryIndex, duplicate_badge as _dup_badge, is_music_dir_match as _in_music_dir,
)
from musicautomate.core.spotify_session import make_spotify
from musicautomate.core.spotify_playlist import extract_playlist_id  # noqa: F401 (oeffentlich)
from musicautomate.shops.beatport import BeatportSearch
from musicautomate.shops.beatport_auth import BeatportAuth
from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.soundcloud import SoundCloudSearch
from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.hardtunes import HardtunesSearch
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.hypeddit import HypedditSearch
from musicautomate.shops.utils import kill_all_active_drivers, reset_selenium_slots, cancel_pending_waits
from musicautomate.shops.utils import clean_base_title, normalize_artist_name


# extract_playlist_id lebt seit 22.09.2026 in core/spotify_playlist (gemeinsam
# mit Downloader und Playlist-Vorschau der GUI) und wird oben re-exportiert.


# Fund-Links gesammelt am Lauf-Ende oeffnen (Anforderung vom 28.11.2026):
# waehrend des Laufs nur anzeigen (Log, Kachel, found_upgrades.txt, Panel),
# den Browser erst am Ende — dann alle auf einmal, in Fund-Reihenfolge.
# Pause zwischen zwei Links, damit der Browser hinterherkommt; nach dem
# ERSTEN laenger: ist der Browser noch zu, startet ihn erst dieser Link, und
# eine Salve waehrend des Starts verschluckt Tabs (Firefox meldet dann
# "laeuft bereits, reagiert aber nicht").
# Shops, deren Treffer "richtiger Track, aber nicht laenger" als Beweis gilt,
# dass es keinen laengeren Mix gibt (_process_track_once, "Beweis"). Spotify
# steht bewusst nicht hier: derselbe Track auf einer anderen Veroeffentlichung
# sagt nichts ueber die Shops - genau dafuer sucht der Finder dort.
# Die Namen sind die aus near_misses und failed.
_PROOF_SOURCES = ("Beatport", "Bandcamp", "Hardtunes")

FIRST_LINK_PAUSE_S = 1.5
LINK_PAUSE_S = 0.4
# Schliesst das Fenster (oder wechselt die Sprache), wartet der GUI-Thread
# in stop_workers auf das Lauf-Ende (FinderPage.STOP_GRACE_MS, danach
# terminate). Dann ab dem zweiten Link nur diese kurze Pause (hurry_links):
# 60 Links brauchten sonst ~25 s — das Fenster hinge, und terminate()
# schnitte die letzten Links ab (Review 29.11.2026). Die lange Pause nach
# dem ERSTEN Link bleibt: sie gibt dem Browser Zeit zum Starten.
HURRY_LINK_PAUSE_S = 0.1

# Lazy-Init der Link-Sammlung (Tests bauen den Finder per __new__, ohne
# __init__) — ohne dieses Lock koennten zwei Worker je eine eigene anlegen.
_LINKS_INIT_LOCK = Lock()

# Playlist-Dubletten (Audit 04.12.2026, FI-03): die zweite Kopie einer
# Track-ID wartet, bis die erste fertig ist — so oft prueft sie dabei auf Stop.
DUP_GATE_POLL_S = 0.5


def _release_day(track) -> str | None:
    """Erscheinungstag des Spotify-Tracks ('JJJJ-MM-TT') oder None, wenn
    das Album fehlt oder Spotify nur Jahr/Monat kennt (Audit 04.12.2026,
    FI-05: Neuerscheinungen auf der Skip-Liste)."""
    album = track.get("album") if isinstance(track, dict) else None
    if not isinstance(album, dict):
        return None
    if album.get("release_date_precision", "day") != "day":
        return None
    return album.get("release_date") or None


def _link_pause(seconds: float) -> None:
    """Pause zwischen zwei Browser-Links (eigene Funktion: Tests ersetzen sie)."""
    time.sleep(seconds)


class ExtendedFinder:
    def __init__(self, log=None, upgrade_cb=None):
        """
        Args:
            log: Logging-Callback (msg: str, track: str = "") — track traegt
                "Artist - Titel" fuer per-Track-Zeilen (Track-Filter im LogPanel)
            upgrade_cb: Callback wenn ein Upgrade gefunden wird (line: str)
        """
        self._log = log or (lambda msg, track="": None)
        self._upgrade_cb = upgrade_cb or (lambda line: None)
        self._stop_event = Event()
        self._file_lock = Lock()
        self._no_replacement_lock = Lock()
        self._found_lock = Lock()
        self._found_ids: set[str] = set()
        # Serialisiert ALLE Playlist-Mutationen (Swap + Remove), damit parallele
        # Worker die Positionsermittlung beim In-Place-Swap nicht verfaelschen.
        self._playlist_lock = Lock()
        self._no_replacement_ids: set[str] = set()
        # Quellen-Satz je Skip-Listen-Eintrag (unter _no_replacement_lock):
        # {ID: frozenset der Quellen-Schluessel, die mit dem aktuellen
        # Suchstand gesucht haben} — ein veralteter Eintrag steht mit dem
        # leeren Satz drin (core.skip_list, 01./02.12.2026). Fehlt eine ID
        # (nur bei per __new__ gebauten Findern in Tests), gilt sie als gedeckt.
        self._no_replacement_sources: dict[str, frozenset | None] = {}
        # IDs, deren Eintrag aus einer aelteren Suchlogik stammt (kein oder
        # kleinerer stand=): fuer die Start- und die Track-Logzeile; nach der
        # Neusuche ohne Fund faellt die ID heraus (unter _no_replacement_lock).
        self._skip_outdated: set[str] = set()
        # Eintraege der Skip-Liste {ID: SkipEntry} fuer die Pruefung auf zu
        # frueh gesuchte Neuerscheinungen (date=, Audit 04.12.2026, FI-05);
        # nach der Neusuche ohne Fund faellt die ID heraus (gilt dann fuer
        # diesen Lauf als gedeckt).
        self._skip_entries: dict = {}
        # GUI-Rueckkanal (von run() gesetzt): pro Track SOFORT nach dem
        # Playlist-Remove bzw. dem Spotify-Swap, damit die Playlist-Ansicht
        # live nachzieht statt bis zum naechsten Start eingefroren zu bleiben
        # (Downloader-Pendant seit 09.09.2026). None = kein Abnehmer.
        self._track_removed_cb = None
        self._track_inserted_cb = None
        # Lauf-Zustand pro Track fuer die Hervorhebung in der Ansicht
        # (active/done/skip/bad/warn, 09.10.2026). None = kein Abnehmer.
        self._track_state_cb = None
        # Buchhaltung dazu (unter _state_lock, Worker-Threads):
        #   _state_active:   IDs, die gerade "active" gemeldet sind — am
        #                    Lauf-Ende werden sie abgeschlossen (sonst bliebe
        #                    ein beim Stop unterbrochener Track weiss).
        #   _state_terminal: IDs mit einem Ergebnis in DIESEM Lauf — eine
        #                    Playlist-Dublette darf es nicht mit "Übersprungen"
        #                    ueberschreiben (keep_result).
        self._state_lock = Lock()
        self._state_active: set[str] = set()
        self._state_terminal: set[str] = set()
        # Fund-Links fuer das Sammel-Oeffnen am Lauf-Ende (unter _links_lock,
        # Worker-Threads): _links in Fund-Reihenfolge, _links_seen gegen
        # Dubletten; _links_closed ab dem Sammel-Oeffnen — ein Nachzuegler
        # (Shop-Thread, der seinen Fund erst nach dem Lauf-Ende meldet)
        # oeffnet dann sofort ueber _link_opener (s. _queue_link).
        self._links_lock = Lock()
        self._links: list[str] = []
        self._links_seen: set[str] = set()
        self._links_closed = False
        self._link_opener = None
        self._links_hurry = False     # hurry_links(): kurze Pausen beim Sammel-Oeffnen
        # Playlist-Dubletten (Audit 04.12.2026, FI-03), von run() je Lauf neu
        # angelegt: _dup_gates {ID: Lock} — pro Track-ID sucht immer nur ein
        # Worker; _run_searched: IDs, deren Shop-Suche in diesem Lauf schon
        # lief (die naechste Kopie uebernimmt das Ergebnis). None = ausserhalb
        # von run() (Tests rufen _process_track direkt): keine Entdoppelung.
        self._dup_gates: dict[str, Lock] | None = None
        self._dup_gates_lock = Lock()
        self._run_searched: set[str] | None = None

        cfg = Config()
        self._playlist_url = cfg["playlist_url"]
        self._client_id = cfg["spotify_client_id"]
        self._client_secret = cfg["spotify_client_secret"]
        self._redirect_uri = cfg["spotify_redirect_uri"]
        self._max_workers = cfg.get("finder_max_workers", 8)
        self._spotify_active = cfg.get("finder_spotify_active", True)
        self._soundcloud_active = cfg.get("finder_soundcloud_active", True)
        self._hypeddit_active = cfg.get("finder_hypeddit_active", True)
        self._beatport_active = cfg.get("finder_beatport_active", True)
        # Shops einzeln (Einstellungen > Extended Finder; Default alle an).
        self._bandcamp_active = cfg.get("finder_bandcamp_active", True)
        self._hardtunes_active = cfg.get("finder_hardtunes_active", True)
        self._blackreaper_active = cfg.get("finder_blackreaper_active", True)
        self._remove_on_found = cfg.get("finder_remove_on_found", True)
        self._save_no_match = cfg.get("finder_save_no_match", True)
        self._library_dedup_enabled = cfg.get(
            "library_dedup_enabled", DEFAULTS["library_dedup_enabled"],
        )
        self._library_dedup_remove = cfg.get(
            "library_dedup_remove_from_playlist",
            DEFAULTS["library_dedup_remove_from_playlist"],
        )
        # {track_id: match_info} aus dem zentralen Library-Abgleich — wird in
        # run() EINMAL fuer alle Playlist-Tracks befuellt; _process_track
        # skippt Treffer, bevor irgendein Shop durchsucht wird.
        self._library_dup_ids: dict[str, dict] = {}

        # Auto-Skip: Beatport-Auth braucht Account-Credentials. Ohne diese
        # wuerde jeder Track erst den Auth-Versuch durchlaufen und mit
        # "kein Username/Passwort konfiguriert" loggen — das ist Spam.
        # Stattdessen Beatport hier zentral abschalten und einmal loggen.
        # Ein Nicht-Fund kommt dann mit dem Quellen-Satz OHNE Beatport in die
        # Skip-Liste und wird nachgesucht, sobald Beatport aktiv ist
        # (_active_sources, 01.12.2026). Frueher hielt ein Flag den Track
        # ganz aus der Liste — er lief dann in JEDEM Lauf erneut durch alle
        # Quellen (Audit 2026-08-31 / 30.11.2026).
        if self._beatport_active:
            bp_user = (cfg.get("beatport_username", "") or "").strip()
            bp_pass = cfg.get("beatport_password", "") or ""
            if not bp_user or not bp_pass:
                self._log(t("Beatport: keine Account-Daten in den Settings — Beatport wird übersprungen."))
                self._beatport_active = False

        # EINE geteilte BeatportAuth fuer alle Worker: nur dann serialisiert ihr
        # Lock Login/Refresh ueber die parallelen Threads (sonst baut jeder Worker
        # seine eigene Instanz mit eigenem Lock -> bis zu N gleichzeitige Logins +
        # konkurrierende Token-Writes). Wird per BeatportSearch(auth=...) durchgereicht.
        self._beatport_auth = BeatportAuth(log=self._log) if self._beatport_active else None

    def stop(self):
        self._stop_event.set()
        # Ein evtl. laufendes Warten auf ein Firefox-Update (in make_firefox_driver)
        # sofort abbrechen — sonst haengt Stop bis das Update durch ist.
        try:
            cancel_pending_waits()
        except Exception:
            pass
        # Alle aktiven Selenium-Driver zwangskillen, damit stuck Calls sofort
        # mit WebDriverException abbrechen statt auf ihr internes Timeout zu warten.
        try:
            killed = kill_all_active_drivers()
            if killed:
                self._log(t("STOP: {n} Selenium-Driver gekillt").format(n=killed))
        except Exception:
            pass

    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    def hurry_links(self) -> None:
        """Das Sammel-Oeffnen am Lauf-Ende (auch ein schon laufendes) nimmt
        ab dem zweiten Link nur noch HURRY_LINK_PAUSE_S Pause — fuer
        FinderPage.stop_workers (Fenster schliessen, Sprachwechsel), wo der
        GUI-Thread auf das Lauf-Ende wartet. Kein Link geht verloren."""
        self._links_hurry = True

    def run(self, progress_cb=None, playlist_cb=None, dedup_cb=None,
            track_removed_cb=None, track_inserted_cb=None, track_state_cb=None) -> dict:
        """Hauptloop: laedt Playlist, durchsucht alle Shops.

        Args:
            progress_cb: optional Callable(current, total) fuer Track-Fortschritt
                der Shop-Suche: (0, total) zu ihrem Beginn — nach dem
                kompletten Library-Abgleich —, danach ein Tick pro fertig
                gesuchtem Track.
            playlist_cb: optional Callable(tracks: list[dict]). Wird einmal
                aufgerufen sobald die Spotify-Playlist geladen ist. Jedes Dict
                enthaelt id/title/artist/duration_ms/cover_url -- gedacht fuer
                die GUI-Anzeige (PlaylistTable).
            dedup_cb: optional Callable(current, total) fuer den Fortschritt
                des zentralen Library-Abgleichs (ein Tick pro Playlist-Track).
                Eigene Phase VOR der Shop-Suche — nicht auf denselben Zaehler
                wie progress_cb legen (sie endet bei N/N, bevor die
                eigentliche Arbeit beginnt).
            track_removed_cb: optional Callable(track_id: str). Wird pro Track
                aufgerufen, SOBALD er aus der Spotify-Playlist entfernt wurde
                (Fund in einem Shop, Spotify-Swap, Library-Duplikat) — sofort
                aus dem jeweiligen Worker-Thread heraus, nicht erst am Ende
                des Laufs. Gedacht, damit die GUI die Playlist-Ansicht live
                nachzieht.
            track_inserted_cb: optional Callable(before_id: str, track: dict).
                Spotify-Swap: die laengere Spotify-Version wurde an der
                Position des alten Tracks in die Playlist eingefuegt; track
                ist ein Eintrag wie in playlist_cb (id/title/artist/
                duration_ms/cover_url), before_id die ID des alten Tracks
                ("" = ans Playlist-Ende angehaengt). Bei
                finder_remove_on_found folgt direkt track_removed_cb(old).
            track_state_cb: optional Callable(track_id: str, state: str,
                label: str). Lauf-Zustand pro Track fuer die Hervorhebung in
                der Playlist-Ansicht, aus den Worker-Threads heraus: "active"
                sobald die Shop-Suche fuer den Track beginnt, danach "done"
                (Upgrade gefunden), "skip" (Skip-Liste / schon gemeldet / in
                der Library), "bad" (kein Ersatz), "warn" (Suche
                unvollstaendig, Fehler, abgebrochen). label = Badge-Text.

        Browser: die Shop-Funde (SoundCloud, Hypeddit, Beatport, Bandcamp,
        Hardtunes, Blackreaper) erscheinen sofort in Log, Ansicht und
        found_upgrades.txt; ihre Links oeffnet run() erst AM ENDE gesammelt
        im Browser — im finally, also auch nach Stop und Fehler (der Track
        ist dann schon aus der Playlist, sein Link darf nicht verloren
        gehen). Das geschieht im Thread, der run() aufruft (FinderWorker),
        nie im GUI-Thread.
        """
        self._stop_event.clear()
        self._aborted = False
        self._track_removed_cb = track_removed_cb
        self._track_inserted_cb = track_inserted_cb
        self._track_state_cb = track_state_cb
        self._state_active = set()
        self._state_terminal = set()
        self._dup_gates, self._run_searched = {}, set()
        self._dup_gates_lock = Lock()
        with self._links_guard():
            self._links, self._links_seen = [], set()
            self._links_closed, self._link_opener = False, None
        stats = {"total": 0, "found": 0, "skipped": 0, "not_found": 0, "errors": 0,
                 "library_dups": 0, "aborted": False}

        # Selenium-Slot-Recovery: nach einem vorherigen Abbruch koennen Slots
        # "verloren" haengen geblieben sein (Driver-Aufbau zwischen acquire()
        # und Registry-Eintrag wird von kill_all_active_drivers nicht erfasst).
        # Frischer Pool fuer jeden neuen Lauf — kein Neustart noetig.
        try:
            reset_selenium_slots(log=self._log)
        except Exception as e:
            self._log(t("Slot-Reset Fehler (ignoriert): {err}").format(err=e))

        executor: ThreadPoolExecutor | None = None
        try:
            sp = self._create_spotify()
            playlist_id = extract_playlist_id(self._playlist_url)
            if not playlist_id:
                self._log(t("Ungültige Playlist-URL — erwarte open.spotify.com/playlist/... oder spotify:playlist:..."))
                return stats
            self._load_skip_list()
            # Bereits gemeldete Funde (bei finder_remove_on_found=False
            # bleibt der Track in der Playlist) — sonst wiederholte jeder
            # Lauf Fund, Doppelzeile und Browser-Tab (Audit 2026-08-31).
            self._found_ids = skip_list.load_found_id_set()

            self._log(t("Lade Playlist..."))
            tracks = self._fetch_playlist_tracks(sp, playlist_id)
            stats["total"] = len(tracks)
            self._log(t("{count} Tracks geladen").format(count=len(tracks)))
            self._log(t("Bereits bekannte Tracks ohne Ersatz: {count}").format(count=len(self._no_replacement_ids)))
            if playlist_cb:
                try:
                    playlist_cb([self._build_playlist_entry(t) for t in tracks])
                except Exception as e:
                    self._log(t("playlist_cb Fehler (ignoriert): {err}").format(err=e))

            # Zentraler Library-Abgleich: ALLE Playlist-Tracks EINMAL im Batch
            # gegen die Library matchen, BEVOR irgendein Shop durchsucht wird.
            # Tracks, die schon in der Library liegen, brauchen kein Upgrade-
            # Match — _process_track skippt sie anhand dieses Ergebnisses.
            self._library_dup_ids = {}
            if self._library_dedup_enabled and tracks:
                self._library_dup_ids = self._check_library_duplicates(tracks, dedup_cb)
                stats["library_dups"] = len(self._library_dup_ids)
                if self._stop_event.is_set():
                    self._aborted = True
                    return stats
                # Einstellung library_dedup_remove_from_playlist (Default an):
                # Library-Treffer sofort aus der Playlist, mit Verweis auf
                # die Library-Datei.
                if self._library_dup_ids and self._library_dedup_remove:
                    n_longer = sum(
                        1 for m in self._library_dup_ids.values() if m.get("longer_version")
                    )
                    if n_longer:
                        # Kein "Duplikat": die Playlist-Fassung selbst liegt
                        # NICHT vor, sondern ihre laengere Version.
                        self._log(t("{count} Library-Treffer werden aus der Playlist entfernt ({longer} davon: längere Version liegt bereits vor).").format(
                            count=len(self._library_dup_ids), longer=n_longer,
                        ))
                    else:
                        self._log(t("{count} Library-Duplikat(e) werden aus der Playlist entfernt.").format(
                            count=len(self._library_dup_ids),
                        ))
                    for dup_id, dup_match in self._library_dup_ids.items():
                        if self._stop_event.is_set():
                            # Stop: keine weitere Playlist-Mutation.
                            self._aborted = True
                            return stats
                        dup_label = f"{dup_match.get('artist', '')} - {dup_match.get('title', '')}".strip(" -")
                        # Kachel SOFORT grau "In Library" — sonst stuende sie
                        # bis zum Worker-Besuch gruen "Entfernt" (track_removed).
                        self._notify_state(dup_id, "skip", _dup_badge(dup_match), track=dup_label)
                        self._remove_track_from_playlist(
                            sp, playlist_id, dup_id,
                            track=dup_label,
                            library_file=dup_match.get("filename") or "?",
                            longer_version=bool(dup_match.get("longer_version")),
                            source=dup_match.get("source"),
                        )

            # Eintraege aus einer aelteren Suchlogik laufen sofort neu
            # (Umbau Suchstand der Skip-Liste, 02.12.2026). Gezaehlt nur, was dieser
            # Lauf wirklich neu sucht: Tracks dieser Playlist, ohne
            # Library-Treffer und Fund-Liste, nur mit aktiver Quelle — sonst
            # stand eine Zahl da, die nie sank (Gegenpruefung 02.12.2026).
            if self._any_source_active():
                outdated_here = (self._skip_outdated
                                 & {tr.get("id") for tr in tracks if tr.get("id")})
                outdated_here -= set(self._library_dup_ids) | set(self._found_ids)
                if outdated_here:
                    self._log(t("{n} Tracks der Playlist stehen aus einer älteren Suchlogik auf der Skip-Liste und werden in diesem Lauf neu gesucht.").format(
                        n=len(outdated_here),
                    ))

            self._log(t("Starte Verarbeitung mit {n} Threads...").format(n=self._max_workers))
            processed = 0
            # Beginn der Shop-Suche melden (0/N). progress_cb tickt sonst erst,
            # wenn ein Track FERTIG gesucht ist — das dauert Minuten, und bis
            # dahin stand die Anzeige auf dem letzten Stand der Vorphase: der
            # Library-Abgleich laeuft in Millisekunden auf N/N, die GUI zeigte
            # direkt nach dem Start "alle erledigt" (Bug 10.11.2026).
            if progress_cb and tracks:
                progress_cb(0, stats["total"])

            # Manuelles Executor-Management (kein 'with'), damit wir bei
            # Timeout/Stop sofort mit shutdown(wait=False) zurueckkehren koennen
            # ohne auf stuck Selenium-Threads zu warten.
            executor = ThreadPoolExecutor(max_workers=self._max_workers)
            futures = [
                executor.submit(self._process_track, sp, playlist_id, track, i, len(tracks))
                for i, track in enumerate(tracks, start=1)
            ]

            # Polling-Loop statt as_completed — erlaubt uns, stop_event alle
            # ~1s zu checken UND hat kein Gesamt-Timeout (Tracks brauchen wegen
            # Selenium/Shops realistisch mehrere Minuten jeweils). Bei Stop
            # killen wir aktive Selenium-Driver, dadurch werden stuck Futures
            # schnell ready (mit Exception).
            pending = set(futures)
            # Tracks, deren Worker beim Stop ueber _check_cancel abbrach.
            interrupted = 0
            while pending:
                if self._stop_event.is_set():
                    self._aborted = True
                    break
                done, pending = wait(pending, timeout=1.0, return_when=FIRST_COMPLETED)
                for f in done:
                    try:
                        result = f.result(timeout=1)
                        if result == "found":
                            stats["found"] += 1
                        elif result == "skipped":
                            stats["skipped"] += 1
                        elif result == "not_found":
                            stats["not_found"] += 1
                        elif result == "error":
                            stats["errors"] += 1
                    except KeyboardInterrupt:
                        # Stop: der Worker brach ueber _check_cancel ab — kein
                        # abgeschlossener Track, zaehlt unten mit den offenen.
                        # KeyboardInterrupt ist keine Exception: frueher flog er
                        # bis ans Ende von run(), Abbruch-Zeile und Fehlerzahl
                        # fehlten, die uebrigen fertigen Futures desselben
                        # wait() blieben ungezaehlt (Audit 04.12.2026, FI-01).
                        self._aborted = True
                        interrupted += 1
                        continue
                    except Exception as e:
                        self._log(t("THREAD EXCEPTION: {err}").format(err=e))
                        stats["errors"] += 1
                    processed += 1
                    if progress_cb:
                        progress_cb(processed, stats["total"])

            # Bei Abort: unterbrochene und verbleibende Tracks als Fehler
            # zaehlen — unabhaengig davon, wie schnell der Shop beim Stop
            # zurueckkehrt.
            not_finished = len(pending) + interrupted
            if self._aborted and not_finished:
                stats["errors"] += not_finished
                self._log(t("Abgebrochen — {n} Tracks nicht abgeschlossen").format(n=not_finished))

        except KeyboardInterrupt:
            self._aborted = True
            self._stop_event.set()
        except Exception as e:
            self._log(t("FEHLER: {msg}").format(msg=e))
            traceback.print_exc()
            self._aborted = True
            self._stop_event.set()
        finally:
            try:
                stats["aborted"] = self._aborted

                # Summary garantiert ausgeben — egal ob normaler Durchlauf,
                # KeyboardInterrupt oder Exception. Kommt vor dem _log No-Op
                # am Ende, damit die Zeile noch durch die GUI/das Log-File geht.
                self._log("=" * 50)
                key = (
                    "ABGEBROCHEN — {found} Upgrades gefunden, {skipped} übersprungen, {not_found} ohne Ersatz, {errors} Fehler (von {total} Tracks)"
                    if self._aborted else
                    "FERTIG — {found} Upgrades gefunden, {skipped} übersprungen, {not_found} ohne Ersatz, {errors} Fehler (von {total} Tracks)"
                )
                self._log(t(key).format(
                    found=stats["found"], skipped=stats["skipped"],
                    not_found=stats["not_found"], errors=stats["errors"], total=stats["total"],
                ))
                if stats.get("library_dups"):
                    self._log(t("  davon {n} Track(s) bereits in der Library — ohne Shop-Suche übersprungen.").format(
                        n=stats["library_dups"],
                    ))
                self._log("=" * 50)

                # Not-Shutdown: aktive Driver killen und Executor ohne wait beenden.
                # Dadurch kehrt run() SOFORT zurueck, auch wenn Threads in Selenium
                # stuck sind. Die stuck Threads bekommen WebDriverException durch
                # den kill, terminieren sich selbst und werden als Daemon aufgegeben.
                if self._stop_event.is_set():
                    try:
                        killed = kill_all_active_drivers()
                        if killed:
                            self._log(t("CLEANUP: {n} Selenium-Driver gekillt").format(n=killed))
                    except Exception:
                        pass
                if executor is not None:
                    try:
                        executor.shutdown(wait=False, cancel_futures=True)
                    except TypeError:
                        # Python < 3.9 ohne cancel_futures
                        executor.shutdown(wait=False)

                # Tracks, deren Suche noch laeuft (Stop: die Threads merken den
                # Abbruch erst spaeter — ihr eigenes "Abgebrochen" kaeme nach dem
                # Abraeumen der Callbacks unten an und wuerde verworfen; die
                # Kachel bliebe weiss "angewaehlt"). Hier abschliessen, solange
                # der Rueckkanal noch steht (Review 09.10.2026).
                with self._state_lock:
                    still_active = list(self._state_active)
                label = t("Abgebrochen") if self._aborted else t("Unvollständig")
                for tid in still_active:
                    self._notify_state(tid, "warn", label)
            finally:
                try:
                    # Alle Fund-Links dieses Laufs jetzt gesammelt oeffnen —
                    # im inneren finally, damit sie auch dann aufgehen, wenn
                    # oben etwas wirft; vor dem Log-No-Op, damit die
                    # Sammelzeile noch ankommt.
                    self._open_found_links()
                finally:
                    # Background-Threads die wir nicht killen konnten (requests, etc.)
                    # sollen die UI nicht mehr mit verwaisten Log-Eintraegen zumüllen
                    # nachdem "Fertig"/"Abgebrochen" gemeldet wurde. Wir ersetzen das
                    # Log-Callback durch ein No-Op — lauffaehige Threads geben dann
                    # stillschweigend auf.
                    self._log = lambda _msg, track="": None
                    self._upgrade_cb = lambda _line: None
                    self._track_removed_cb = None
                    self._track_inserted_cb = None
                    self._track_state_cb = None

        return stats

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    def _check_cancel(self):
        if self._stop_event.is_set():
            raise KeyboardInterrupt("STOP requested")

    def _create_spotify(self):
        return make_spotify(
            self._client_id, self._client_secret, self._redirect_uri,
            open_browser=True, log=self._log,
        )

    def _fetch_playlist_tracks(self, sp, playlist_id):
        tracks, offset = [], 0
        while True:
            res = sp.playlist_items(playlist_id, offset=offset, limit=100)
            for item in res["items"]:
                if item["track"]:
                    tracks.append(item["track"])
            if not res["next"]:
                break
            offset += 100
        return tracks

    @staticmethod
    def _build_playlist_entry(track: dict) -> dict:
        """Reduziert ein Spotify-Track-Dict auf die Felder, die die GUI
        PlaylistTable braucht (id/title/artist/duration_ms/cover_url).
        Letztes Album-Image ist das kleinste -- ideal als Thumbnail.
        """
        artists = track.get("artists") or []
        artist = ", ".join(a.get("name", "") for a in artists)
        images = (track.get("album") or {}).get("images") or []
        cover_url = images[-1]["url"] if images else None
        return {
            "id": track.get("id", ""),
            "title": track.get("name", ""),
            "artist": artist,
            "duration_ms": track.get("duration_ms", 0),
            "cover_url": cover_url,
        }

    def _check_library_duplicates(self, tracks: list[dict], dedup_cb=None) -> dict:
        """Zentraler Library-Abgleich fuer den Finder (ein Batch, nicht pro
        Track). tracks sind ROHE Spotify-Track-Dicts — fuer den Matcher auf
        id/artist/title reduziert. Returns {track_id: match_info}; leer wenn
        abgebrochen (niemals auf unvollstaendigem Abgleich skippen)."""
        index = LibraryIndex(log=self._log)
        self._log(t("Library-Abgleich: scanne Library..."))
        # Sofort auf die Abgleich-Phase umschalten (0/N) — der Library-Walk
        # selbst hat keine Ticks und kann auf einem Netzlaufwerk dauern; ohne
        # diesen Initial-Tick zeigte die GUI solange den alten Status.
        if dedup_cb:
            dedup_cb(0, len(tracks))
        n_files = index.scan(cancel_check=self._stop_event.is_set)
        if self._stop_event.is_set():
            return {}
        if not n_files:
            self._log(t("Library-Abgleich: keine Library-Dateien indexiert — Abgleich übersprungen."))
            return {}

        self._log(t("Library-Abgleich: {files} Library-Dateien — gleiche {tracks} Playlist-Tracks ab...").format(
            files=n_files, tracks=len(tracks),
        ))
        # accept_longer_version: der Finder sucht die LAENGERE Version — liegt
        # die (z.B. als 'Extended Mix') schon in der Library, ist nichts mehr
        # zu finden. Ohne das Flag verglich der Abgleich nur den exakten Mix:
        # 'FKN LOUD' (Spotify) vs. 'FKN LOUD (Extended Mix).mp3' -> kein
        # Treffer -> Beatport-Tab fuer einen Track, den es laengst gab
        # (Bug 19.09.2026). Der Downloader bleibt bewusst beim exakten Mix.
        dups = index.match_tracks(
            [self._build_playlist_entry(track) for track in tracks],
            progress_cb=dedup_cb,
            cancel_check=self._stop_event.is_set,
            accept_longer_version=True,
        )
        if self._stop_event.is_set():
            return {}

        for match in dups.values():
            if match.get("longer_version") and _in_music_dir(match):
                line = t("  Längere Version bereits im Download-Ordner: {artist} - {title} -> {file} (Score {score})")
            elif match.get("longer_version"):
                line = t("  Längere Version bereits in Library: {artist} - {title} -> {file} (Score {score})")
            elif _in_music_dir(match):
                line = t("  Bereits im Download-Ordner: {artist} - {title} -> {file} (Score {score})")
            else:
                line = t("  Bereits in Library: {artist} - {title} -> {file} (Score {score})")
            self._log(line.format(
                artist=match["artist"], title=match["title"],
                file=match["filename"], score=f"{match['score']:.0f}",
            ), track=f"{match['artist']} - {match['title']}".strip(" -"))
        if dups:
            self._log(t("Library-Abgleich: {dupes} von {tracks} Tracks bereits in der Library — werden übersprungen.").format(
                dupes=len(dups), tracks=len(tracks),
            ))
        else:
            self._log(t("Library-Abgleich: keine Duplikate — alle {tracks} Tracks werden durchsucht.").format(
                tracks=len(tracks),
            ))
        return dups

    def _save_shop_result(self, url: str, spotify_artist: str, spotify_title: str, spotify_len, shop,
                          label: str):
        """Fundzeile eines Shops, der die Laenge seines Fundes kennen kann
        (Attribut found_len, ganze Sekunden): bekannt -> Marker nach Laenge und
        "210s -> 210s (soundcloud DL)"; unbekannt -> nur die Quelle, gruen wie
        bisher. Eine Stelle fuer SoundCloud und Hypeddit (Audit 04.12.2026,
        SC-05 und HY-01, Rest)."""
        found_len = getattr(shop, "found_len", None)
        if isinstance(found_len, int) and not isinstance(found_len, bool):
            self._save_result(url, spotify_artist, spotify_title, spotify_len, found_len, label=label)
        else:
            self._save_result(url, spotify_artist, spotify_title, spotify_len, label)

    def _save_result(self, url: str, spotify_artist: str, spotify_title: str, spotify_len, new_len, *,
                     source: str | None = None, label: str | None = None):
        # Marker:
        #   \U0001f7e2 (grün) = Ersatz ist nachweislich länger
        #   \U0001f7e1 (gelb) = Ersatz ist nachweislich NICHT länger (<=)
        # Bei String-Markern ("(soundcloud DL)", "(hypeddit)", "(blackreaper)")
        # ist die Laenge unbekannt -> default grün (gewollt, s. soundcloud.py:
        # ein gleich langer Free Download bleibt ein Fund). Kennen SoundCloud
        # oder Hypeddit die Laenge, kommt sie ueber _save_shop_result.
        if source == "spotify":
            marker = "\U0001f7e0"
        else:
            is_shorter_or_equal = (
                isinstance(new_len, int)
                and isinstance(spotify_len, int)
                and new_len <= spotify_len
            )
            marker = "\U0001f7e1" if is_shorter_or_equal else "\U0001f7e2"
        # "s" nur an Laengen, nicht an die Text-Marker — sonst stand
        # "-> (soundcloud DL)s" da (Audit 04.12.2026, FI-02).
        new_txt = f"{new_len}s" if isinstance(new_len, (int, float)) else f"{new_len}"
        # label: Quell-Marker hinter einer bekannten Laenge ("210s (soundcloud
        # DL)", Audit 04.12.2026, SC-05) — die Zeile bleibt fuer alle Leser
        # gleich aufgebaut (Marker vorn, URL, "->" mit Text dahinter).
        if label:
            new_txt = f"{new_txt} {label}"
        line = f"{marker} {url}  |  {spotify_artist} - {spotify_title}  |  {spotify_len}s -> {new_txt}"
        with self._file_lock:
            with open(FOUND_UPGRADES_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        self._upgrade_cb(line)

    # ------------------------------------------------------------------
    # Fund-Links: waehrend des Laufs sammeln, am Ende gesammelt oeffnen
    # ------------------------------------------------------------------

    def _links_guard(self) -> Lock:
        """Lock der Link-Sammlung. Lazy-Init, weil Tests den Finder per
        __new__ bauen (ohne __init__)."""
        lock = getattr(self, "_links_lock", None)
        if lock is None:
            with _LINKS_INIT_LOCK:
                lock = getattr(self, "_links_lock", None)
                if lock is None:
                    self._links, self._links_seen = [], set()
                    self._links_closed, self._link_opener = False, None
                    lock = self._links_lock = Lock()
        return lock

    def _queue_link(self, url) -> None:
        """Merkt den Link eines Shop-Funds fuer das Sammel-Oeffnen am
        Lauf-Ende (statt sofort webbrowser.open). Thread-sicher, in
        Fund-Reihenfolge, jeder Link nur einmal pro Lauf. Ist das
        Sammel-Oeffnen schon gelaufen (Nachzuegler: ein Shop-Thread meldet
        nach Stop seinen Fund erst nach dem Lauf-Ende — der Track ist dann
        schon aus der Playlist), oeffnet der Link sofort, sonst ginge er
        verloren."""
        if not url:
            return
        with self._links_guard():
            if url in self._links_seen:
                return
            self._links_seen.add(url)
            if not self._links_closed:
                self._links.append(url)
                return
            opener = self._link_opener or webbrowser.open
        self._open_link(opener, url)

    def _open_link(self, opener, url) -> bool:
        """Oeffnet einen Link; ein Fehler kippt weder den Lauf noch die
        uebrigen Links (die Logzeile nennt den Link, damit er nicht verloren
        geht — er steht ausserdem in found_upgrades.txt)."""
        try:
            if opener(url) is False:
                raise OSError(t("kein Browser gefunden"))
            return True
        except Exception as e:
            try:
                self._log(t("Browser konnte den Link nicht öffnen: {url} ({err})").format(url=url, err=e))
            except Exception:
                pass
            return False

    def _open_found_links(self) -> int:
        """Sammel-Oeffnen am Lauf-Ende (aus dem finally von run(): auch nach
        Stop und Fehler). Oeffnet alle gesammelten Links in Fund-Reihenfolge
        mit kurzer Pause dazwischen und meldet EINE Sammelzeile (keine bei
        null Links). Laeuft im Thread von run() (FinderWorker), nie im
        GUI-Thread. Returns: Anzahl geoeffneter Links."""
        with self._links_guard():
            links, self._links = list(self._links), []
            self._links_closed = True
            # Hier aufloesen und merken: auch Nachzuegler (_queue_link)
            # oeffnen ueber genau diese Funktion.
            opener = self._link_opener = webbrowser.open
        opened = 0
        for i, url in enumerate(links):
            if i == 1:
                _link_pause(FIRST_LINK_PAUSE_S)
            elif i:
                # Je Link neu gelesen: hurry_links() kann mitten im Oeffnen kommen.
                hurry = getattr(self, "_links_hurry", False)
                _link_pause(HURRY_LINK_PAUSE_S if hurry else LINK_PAUSE_S)
            if self._open_link(opener, url):
                opened += 1
        if opened == 1:
            self._log(t("1 Link im Browser geöffnet."))
        elif opened:
            self._log(t("{n} Links im Browser geöffnet.").format(n=opened))
        return opened

    def _load_skip_list(self) -> None:
        """Skip-Liste samt Quellen-Satz je Eintrag in den Speicher laden. Ein
        Eintrag aus einer aelteren Suchlogik (core.skip_list.SEARCH_LOGIC)
        gilt als mit KEINER Quelle gesucht: leerer Satz, ID in _skip_outdated
        (Umbau Suchstand der Skip-Liste, 02.12.2026)."""
        entries = skip_list.load_skip_entries()
        self._no_replacement_ids = set(entries)
        self._skip_outdated = {tid for tid, e in entries.items() if e.outdated}
        self._skip_entries = dict(entries)
        self._no_replacement_sources = {
            tid: frozenset() if e.outdated else (e.sources or frozenset())
            for tid, e in entries.items()
        }

    def _skip_sources(self) -> dict:
        # Per __new__ gebaute Finder (Tests) kennen das Attribut nicht —
        # eine fehlende ID gilt dort als gedeckt (_load_skip_list traegt
        # jede ID ein).
        return self.__dict__.setdefault("_no_replacement_sources", {})

    def _skip_outdated_ids(self) -> set:
        # Wie _skip_sources: per __new__ gebaute Finder kennen es nicht.
        return self.__dict__.setdefault("_skip_outdated", set())

    def _skip_entry_map(self) -> dict:
        # Wie _skip_sources: per __new__ gebaute Finder kennen es nicht —
        # eine fehlende ID gilt als gedeckt (keine Neuerscheinungs-Pruefung).
        return self.__dict__.setdefault("_skip_entries", {})

    def _active_sources(self) -> frozenset:
        """Schluessel der Quellen, die in diesem Lauf suchen (Schalter in den
        Einstellungen; Beatport ohne Zugangsdaten ist in __init__ aus)."""
        return frozenset(
            key for key in skip_list.SOURCE_KEYS if getattr(self, f"_{key}_active", False)
        )

    def _already_found(self, track_id) -> bool:
        """track_id steht auf der Fund-Liste (geladen oder in diesem Lauf
        gemeldet). getattr, weil Tests den Finder per __new__ bauen."""
        if not track_id:
            return False
        lock = getattr(self, "_found_lock", None)
        found_ids = getattr(self, "_found_ids", None) or set()
        if lock is None:
            return track_id in found_ids
        with lock:
            return track_id in found_ids

    def _mark_found(self, track_id):
        """Merkt einen gemeldeten Fund dauerhaft (found_track_ids.txt),
        damit Folgelaeufe ihn nicht erneut melden/oeffnen."""
        with self._found_lock:
            if track_id in self._found_ids:
                return
            self._found_ids.add(track_id)
            skip_list.append_found_id(track_id)

    def _forget_no_replacement(self, track_id, track: str = "") -> None:
        """Ein vermerkter Fund hebt den Eintrag "ohne Ersatz" auf: fand die
        Nachsuche ueber eine neu aktive Quelle doch einen Ersatz, stand der
        Track sonst auf Skip- UND Fund-Liste (Gegenpruefung 01.12.2026).
        Ein Schreibfehler kippt den Lauf nicht — der Eintrag bleibt dann
        stehen (die Fund-Liste greift im naechsten Lauf ohnehin zuerst).
        getattr, weil Tests den Finder per __new__ bauen."""
        lock = getattr(self, "_no_replacement_lock", None)
        if lock is None or not track_id:
            return
        with lock:
            if track_id not in self._no_replacement_ids:
                return
            try:
                skip_list.remove_list_id("skip", track_id)
            except OSError as e:
                self._log(t("Skip-Liste konnte nicht aktualisiert werden: {err}").format(err=e), track=track)
                return
            self._no_replacement_ids.discard(track_id)
            self._skip_sources().pop(track_id, None)
            self._skip_outdated_ids().discard(track_id)

    def _save_no_replacement_id(self, track_id, sources, refresh: bool = False):
        # Caller haelt _no_replacement_lock (In-Memory-Set); die DATEI wird
        # zusaetzlich ueber das prozessweite Lock in core.skip_list
        # serialisiert — der SkipListDialog schreibt sie parallel per
        # Read-Modify-Write neu (Audit 2026-08-31). sources = Quellen dieser
        # vollstaendigen Suche ohne Fund; skip_list vereinigt sie mit dem
        # schon gespeicherten Satz (veralteter Stand: ersetzt sie) und
        # schreibt den aktuellen Suchstand. refresh: Neusuche einer zu frueh
        # gesuchten Neuerscheinung — date= geht auch bei gedeckten Quellen
        # auf heute (Audit 04.12.2026, FI-05).
        if self._save_no_match and track_id:
            if refresh:
                skip_list.record_skip_search(track_id, sources, refresh=True)
            else:
                skip_list.record_skip_search(track_id, sources)

    def _notify_removed(self, track_id, track: str = ""):
        """GUI-Rueckkanal: Track ist aus der Spotify-Playlist raus. Laeuft aus
        Worker-Threads; ein Fehler im Abnehmer (GUI schon abgebaut) darf den
        Lauf nicht kippen. getattr, weil Tests den Finder per __new__ bauen."""
        cb = getattr(self, "_track_removed_cb", None)
        if cb is None or not track_id:
            return
        try:
            cb(track_id)
        except Exception as e:
            self._log(t("track_removed_cb Fehler (ignoriert): {err}").format(err=e), track=track)

    def _notify_inserted(self, before_id, entry, track: str = ""):
        """GUI-Rueckkanal: Spotify-Extended wurde vor before_id eingefuegt
        ("" = ans Ende). Ohne Eintrag (kein Roh-Item) gibt es nichts zu zeigen."""
        cb = getattr(self, "_track_inserted_cb", None)
        if cb is None or not entry:
            return
        try:
            cb(before_id or "", entry)
        except Exception as e:
            self._log(t("track_inserted_cb Fehler (ignoriert): {err}").format(err=e), track=track)

    def _notify_state(self, track_id, state: str, label: str = "", track: str = "",
                      keep_result: bool = False):
        """GUI-Rueckkanal: Lauf-Zustand eines Tracks (s. run(track_state_cb)).
        Laeuft aus Worker-Threads; ohne Abnehmer/ID ein No-op, ein Fehler im
        Abnehmer darf den Lauf nicht kippen. Fuehrt _state_active/_state_
        terminal mit (Lauf-Ende, Dubletten). keep_result=True: nicht melden,
        wenn der Track in diesem Lauf schon ein Ergebnis hat — die zweite
        Kopie einer Playlist-Dublette ueberschreibt sonst "Upgrade"/"Kein
        Ersatz" der ersten mit "Übersprungen" (beide Kacheln teilen die ID).
        getattr/Lazy-Init, weil Tests den Finder per __new__ bauen."""
        cb = getattr(self, "_track_state_cb", None)
        if cb is None or not track_id:
            return
        lock = getattr(self, "_state_lock", None)
        if lock is None:
            lock = self._state_lock = Lock()
            self._state_active, self._state_terminal = set(), set()
        with lock:
            if keep_result and track_id in self._state_terminal:
                return
            if state == "active":
                self._state_active.add(track_id)
            else:
                self._state_active.discard(track_id)
                self._state_terminal.add(track_id)
        try:
            cb(track_id, state, label)
        except Exception as e:
            self._log(t("track_state_cb Fehler (ignoriert): {err}").format(err=e), track=track)

    def _remove_track_from_playlist(self, sp, playlist_id, track_id, track: str = "",
                                    library_file: str | None = None,
                                    longer_version: bool = False,
                                    source: str | None = None) -> bool:
        """Returns: True, wenn der Track entfernt wurde; False bei einem
        API-Fehler (Audit 30.11.2026: der Shop-Fund-Pfad vermerkt den Fund
        dann nicht, damit der naechste Lauf das Entfernen nachholt).

        library_file: gesetzt beim Library-Abgleich — die Logzeile nennt
        dann die Library-Datei, wegen der der Track aus der Playlist fliegt.
        source: LibraryIndex.SOURCE_MUSIC_DIR, wenn die Datei im Download-
        Ordner (noch nicht exportiert) liegt — die Zeile sagt dann das."""
        # Ueber den Helper statt LibraryIndex.SOURCE_MUSIC_DIR — Tests
        # patchen ef_mod.LibraryIndex mit einem functools.partial.
        in_music_dir = _in_music_dir({"source": source})
        with self._playlist_lock:
            try:
                sp.playlist_remove_all_occurrences_of_items(playlist_id, [track_id])
                if library_file and longer_version and in_music_dir:
                    self._log(t("  [Playlist] {label} entfernt — längere Version bereits im Download-Ordner: {file}").format(
                        label=track or track_id, file=library_file), track=track)
                elif library_file and longer_version:
                    self._log(t("  [Playlist] {label} entfernt — längere Version bereits in Library: {file}").format(
                        label=track or track_id, file=library_file), track=track)
                elif library_file and in_music_dir:
                    self._log(t("  [Playlist] {label} entfernt — bereits im Download-Ordner: {file}").format(
                        label=track or track_id, file=library_file), track=track)
                elif library_file:
                    self._log(t("  [Playlist] {label} entfernt — bereits in Library: {file}").format(
                        label=track or track_id, file=library_file), track=track)
                else:
                    self._log(t("Spotify Track entfernt: {id}").format(id=track_id), track=track)
            except Exception as e:
                if library_file:
                    self._log(t("Playlist-Entfernung für {label} fehlgeschlagen (bleibt in der Playlist, Library: {file}): {err}").format(
                        label=track or track_id, file=library_file, err=e), track=track)
                else:
                    self._log(t("Konnte Track nicht entfernen: {err}").format(err=e), track=track)
                return False
        # Ansicht SOFORT nachziehen (ausserhalb des Locks — der Abnehmer ist
        # ein Qt-Signal-Emit, muss aber nicht unter dem Playlist-Lock laufen).
        self._notify_removed(track_id, track=track)
        return True

    def _swap_in_playlist(self, sp, playlist_id, old_id, new_id, track: str = "", new_entry: dict | None = None,
                          outcome: dict | None = None) -> bool:
        """Tauscht den alten Track gegen den Spotify-Extended AN DERSELBEN
        Position. Atomar unter _playlist_lock, damit parallele Worker die
        Position nicht durch zwischenzeitliches Entfernen verschieben.

        Der Extended wird IMMER eingefuegt (das ist das "uebernehmen"); der alte
        Track wird nur entfernt, wenn finder_remove_on_found aktiv ist.

        new_entry: Playlist-Eintrag des Extended (wie playlist_cb) fuer die
        GUI — nach dem Tausch geht track_inserted_cb(old_id, new_entry) und
        ggf. track_removed_cb(old_id) raus, in Playlist-Reihenfolge und
        ausserhalb des Locks. Auch bei einem Fehler auf halbem Weg wird
        gemeldet, was tatsaechlich schon passiert ist.

        Returns: True nur wenn der Tausch komplett durchlief. False bei
        API-Fehlern — der Aufrufer zaehlt den Track dann als "error", damit
        der naechste Lauf ihn wiederholt, statt ihn faelschlich als erledigt
        ("found") zu melden (Audit 2026-08-31).

        outcome: optionales Dict; bekommt "extended_in_playlist" = True, wenn
        der Extended nach dem Aufruf in der Playlist steht (eingefuegt oder
        schon drin) — auch wenn danach das Entfernen scheiterte. Der Aufrufer
        sucht dann nicht weiter (Audit 30.11.2026, Nachtrag 1)."""
        if not new_id:
            return False
        extended_in = False
        did_insert = False
        inserted_before = ""  # Anker fuer die Ansicht, "" = Ende
        removed = False
        ok = False
        with self._playlist_lock:
            try:
                # Aktuelle Position des alten Tracks suchen (Playlist aendert sich
                # waehrend des Laufs) und pruefen, ob der neue schon drin ist.
                old_idx = None
                new_present = False
                offset = 0
                while True:
                    res = sp.playlist_items(
                        playlist_id, offset=offset, limit=100,
                        fields="items(track(id)),next",
                    )
                    items = res.get("items") or []
                    for i, item in enumerate(items):
                        tid = (item.get("track") or {}).get("id")
                        if tid == old_id and old_idx is None:
                            old_idx = offset + i
                        if tid == new_id:
                            new_present = True
                    if not res.get("next"):
                        break
                    offset += 100

                new_uri = f"spotify:track:{new_id}"
                if new_present:
                    extended_in = True
                    self._log(t("Spotify: Extended-Mix ist bereits in der Playlist"), track=track)
                elif old_idx is not None:
                    sp.playlist_add_items(playlist_id, [new_uri], position=old_idx)
                    # old_id kann None sein (Local File ohne Spotify-ID) —
                    # dann ohne Anker melden, aber melden (Review 13.09.).
                    did_insert, inserted_before = True, (old_id or "")
                    extended_in = True
                    self._log(t("Spotify: Extended-Mix an Position {pos} eingefügt").format(pos=old_idx), track=track)
                else:
                    sp.playlist_add_items(playlist_id, [new_uri])
                    did_insert, inserted_before = True, ""
                    extended_in = True
                    self._log(t("Spotify: Extended-Mix ans Playlist-Ende angehängt (alte Position nicht gefunden)"), track=track)

                if self._remove_on_found and old_id:
                    sp.playlist_remove_all_occurrences_of_items(playlist_id, [old_id])
                    removed = True
                    self._log(t("Spotify: Original aus Playlist entfernt"), track=track)
                ok = True
            except Exception as e:
                self._log(t("Spotify: Playlist-Tausch fehlgeschlagen: {err}").format(err=e), track=track)
        if outcome is not None:
            outcome["extended_in_playlist"] = extended_in
        # GUI-Rueckkanal in Playlist-Reihenfolge: erst der Extended an der
        # alten Position, dann das Original raus.
        if did_insert:
            self._notify_inserted(inserted_before, new_entry, track=track)
        if removed:
            self._notify_removed(old_id, track=track)
        return ok

    def _process_track(self, sp, playlist_id, track, idx, total) -> str:
        """Ein Playlist-Eintrag (Worker-Thread). Steht dieselbe Track-ID
        mehrfach in der Playlist, sucht pro Lauf nur EIN Worker: die weitere
        Kopie wartet, bis die erste fertig ist, und uebernimmt ihr Ergebnis
        (_process_track_once: "Uebersprungen"). Vorher prueften zwei nahe
        Kopien gleichzeitig Skip- und Fund-Liste und liefen beide durch alle
        Quellen — doppelte Last, zwei Fund-Zeilen, "2 Upgrades" (Audit
        04.12.2026, FI-03). Tracks ohne ID (Local Files) sind keine
        Dubletten voneinander. Ausserhalb von run() (Tests) ohne Entdoppelung."""
        gates = getattr(self, "_dup_gates", None)
        track_id = track.get("id") if isinstance(track, dict) else None
        if gates is None or not track_id:
            return self._process_track_once(sp, playlist_id, track, idx, total)
        with self._dup_gates_lock:
            gate = gates.setdefault(track_id, Lock())
        # Warten mit Stop-Pruefung: ein Stop beendet auch die wartende Kopie.
        while not gate.acquire(timeout=DUP_GATE_POLL_S):
            self._check_cancel()
        try:
            return self._process_track_once(sp, playlist_id, track, idx, total)
        finally:
            gate.release()

    def _process_track_once(self, sp, playlist_id, track, idx, total) -> str:
        # Parameter heisst 'track' (nicht 't'), weil 't' das i18n-Translator-
        # Symbol ist (from musicautomate.core.i18n import t) und sonst
        # innerhalb der Funktion durch das Track-Dict shadowed wuerde —
        # spaetere t("...")-Aufrufe wuerden dann "'dict' object is not
        # callable" werfen.
        self._check_cancel()
        prefix = f"[{idx}/{total}]"

        # "Artist - Titel" fuer den Track-Filter im LogPanel. ALLE Artists
        # komma-verkettet — exakt wie _build_playlist_entry und der
        # Downloader, sonst bekommt derselbe Track mehrere Dropdown-Eintraege.
        # Defensiv per .get() — die Skip-Pfade unten laufen VOR dem try, ein
        # kaputtes Playlist-Item (Local File ohne artists) darf nicht crashen.
        artists = track.get("artists") or []
        artist_names = ", ".join(a.get("name", "") for a in artists)
        track_label = f"{artist_names} - {track.get('name') or ''}".strip(" -")

        track_id = track["id"]
        # Zentraler Library-Abgleich (EINMAL in run() fuer alle Tracks
        # berechnet): Track liegt schon in der Library -> kein Shop-Match
        # noetig, gar nicht erst suchen. VOR Skip-/Fund-Liste: der Track
        # wurde in run() deswegen aus der Playlist entfernt — das soll auch
        # seine Zeile und Kachel sagen, nicht "bereits ohne Ersatz".
        library_dup = self._library_dup_ids.get(track_id)
        if library_dup:
            if library_dup.get("longer_version") and _in_music_dir(library_dup):
                line = t("{prefix} Übersprungen (längere Version bereits im Download-Ordner: {file})")
            elif library_dup.get("longer_version"):
                line = t("{prefix} Übersprungen (längere Version bereits in Library: {file})")
            elif _in_music_dir(library_dup):
                line = t("{prefix} Übersprungen (bereits im Download-Ordner: {file})")
            else:
                line = t("{prefix} Übersprungen (bereits in Library: {file})")
            self._log(line.format(
                prefix=prefix, file=library_dup["filename"],
            ), track=track_label)
            self._notify_state(track_id, "skip", _dup_badge(library_dup), track=track_label)
            return "skipped"

        # Playlist-Dublette, deren Shop-Suche in diesem Lauf schon lief (auch
        # ohne Ergebnis auf einer Liste, z. B. nach einem Shop-Fehler): nicht
        # noch einmal suchen, die Kachel behaelt das Ergebnis der ersten
        # Kopie (Audit 04.12.2026, FI-03; _process_track serialisiert je ID).
        searched = getattr(self, "_run_searched", None)
        if searched is not None and track_id and track_id in searched:
            self._log(t("{prefix} Übersprungen (steht mehrfach in der Playlist — in diesem Lauf schon gesucht)").format(prefix=prefix), track=track_label)
            self._notify_state(track_id, "skip", t("Übersprungen"), track=track_label, keep_result=True)
            return "skipped"

        # Skip-Liste: nur ueberspringen, wenn JEDE jetzt aktive Quelle schon
        # mit dem aktuellen Suchstand gesucht hat. Fehlt eine, wird nachgesucht
        # (Umbau "Skip-Liste je Quellen-Satz", 01.12.2026); ein Eintrag aus
        # einer aelteren Suchlogik hat den leeren Satz und laeuft mit allen
        # aktiven Quellen neu (Umbau Suchstand der Skip-Liste, 02.12.2026).
        # Neuerscheinung (Audit 04.12.2026, FI-05): lag die letzte Suche ohne
        # Fund zu nah am Erscheinungstag (Shop-Index noch nicht voll), wird
        # der Track erneut gesucht — hoechstens einmal je Kalendertag
        # (skip_list.SkipEntry.searched_too_early).
        resume_missing = frozenset()
        outdated = False
        recheck_entry = None
        if track_id in self._no_replacement_ids:
            outdated = track_id in self._skip_outdated_ids()
            known = self._skip_sources().get(track_id)
            if known is not None:
                resume_missing = self._active_sources() - known
            if not resume_missing:
                entry = self._skip_entry_map().get(track_id)
                if entry is not None and entry.searched_too_early(_release_day(track)):
                    recheck_entry = entry
            if not resume_missing and recheck_entry is None:
                self._log(t("{prefix} Übersprungen (bereits ohne Ersatz)").format(prefix=prefix), track=track_label)
                self._notify_state(track_id, "skip", t("Übersprungen"), track=track_label, keep_result=True)
                return "skipped"
        # Fund-Liste: bei finder_remove_on_found=False bleibt ein gefundener
        # Track in der Playlist — ohne diesen Check meldete jeder Lauf den
        # Fund erneut (Doppelzeile in found_upgrades.txt + Browser-Tab).
        # Reset: found_track_ids.txt in %APPDATA%/MusicAutomate löschen.
        if track_id and track_id in self._found_ids:
            self._log(t("{prefix} Übersprungen (bereits als Fund gemeldet)").format(prefix=prefix), track=track_label)
            self._notify_state(track_id, "skip", t("Übersprungen"), track=track_label, keep_result=True)
            return "skipped"
        # Keine Quelle an: nichts suchen und NICHTS in die Skip-Liste
        # schreiben — sonst kaeme jeder Track ohne eine einzige Suche
        # dauerhaft dorthin (Audit 30.11.2026, extended_finder.py:1077).
        if not self._any_source_active():
            self._log(t("{prefix} Übersprungen (keine Quelle aktiv) — Track NICHT in Skip-Liste.").format(prefix=prefix), track=track_label)
            self._notify_state(track_id, "skip", t("Übersprungen"), track=track_label, keep_result=True)
            return "skipped"

        try:
            name = track["name"]
            artist = track["artists"][0]["name"]
            all_artists = [a["name"] for a in track["artists"]]
            spotify_len = int(track["duration_ms"] / 1000)
            self._log(t("{prefix} Track: {artist} - {name}").format(prefix=prefix, artist=artist, name=name), track=track_label)
            # Leerer Basistitel ('?', Emoji, nur 'Extended Mix') oder leerer
            # Erst-Artist ('!!!'): Spotify, SoundCloud, Beatport, Bandcamp,
            # Hardtunes und Blackreaper liefern danach None ohne Fehler. Das
            # ist kein "kein Ersatz" — NICHT in die Skip-Liste, wie eine
            # unvollstaendige Suche (Audit 30.11.2026, quer Q2).
            # Bekannte Grenze: Hypeddit vergleicht ueber eigene Schluessel und
            # koennte bei Titeln nur aus Mix-/Remix-Woertern ('Radio Edit',
            # '(Mike Remix)') oder Artist '!!!' noch treffen — bewusst nicht
            # gesucht, ein so duenner Abgleich waere kein Beleg (Praezision
            # vor Recall).
            if not clean_base_title(name) or not normalize_artist_name(artist):
                self._log(t("{prefix} Track nicht durchsuchbar (Titel oder Artist ohne suchbare Wörter) — keine Shop-Suche, Track NICHT in Skip-Liste.").format(prefix=prefix), track=track_label)
                self._notify_state(track_id, "warn", t("Unvollständig"), track=track_label)
                return "error"
            if outdated and resume_missing:
                self._log(t("{prefix} Auf der Skip-Liste aus einer älteren Suchlogik — wird neu gesucht.").format(prefix=prefix), track=track_label)
            elif resume_missing:
                self._log(t("{prefix} Auf der Skip-Liste, aber noch nicht gesucht mit: {sources} — wird erneut gesucht.").format(
                    prefix=prefix,
                    sources=", ".join(skip_list.SOURCE_LABELS[k] for k in skip_list.SOURCE_KEYS if k in resume_missing),
                ), track=track_label)
            elif recheck_entry is not None:
                self._log(t("{prefix} Auf der Skip-Liste, aber kurz nach dem Erscheinen ({release}) gesucht (zuletzt {date}) — wird erneut gesucht.").format(
                    prefix=prefix, release=_release_day(track), date=recheck_entry.date,
                ), track=track_label)
            # Ansicht: Kachel "anwaehlen" — die Shop-Suche fuer diesen Track beginnt.
            self._notify_state(track_id, "active", t("Läuft"), track=track_label)
            if searched is not None and track_id:
                searched.add(track_id)

            found = False
            swapped = False  # Spotify-Treffer wird in-place getauscht (s.u.)
            # True sobald IRGENDEIN Shop transient fehlschlug (Slot-Timeout,
            # Driver-Crash, Netz). Ein so fehlgeschlagener Track wird NICHT in
            # die permanente Skip-Liste geschrieben, sondern als "error" gezaehlt
            # und beim naechsten Lauf erneut gesucht — sonst macht ein einmaliger
            # transienter Fehler den Track dauerhaft unsichtbar.
            errored = False
            # Namen der Quellen, deren Suche fehlschlug, und ob Spotify eine
            # laengere Fassung FAND, die sich nur nicht tauschen liess. Ein
            # Shop-Treffer, der nicht laenger ist, wiegt den Ausfall ANDERER
            # Quellen auf ("Beweis" weiter unten) - den gescheiterten Tausch nie.
            failed: list[str] = []
            swap_failed = False
            # Sammelt (Quelle, Laenge) fuer Treffer, die zwar der richtige Track
            # waren, aber NICHT laenger als das Original. Wird am Ende — falls
            # gar kein Upgrade gefunden wurde — als eine erkennbare Zeile in die
            # Konsole geloggt, damit "Track existiert, nur nicht laenger" vom
            # Fall "gar nichts gefunden" unterscheidbar ist.
            near_misses: list[tuple[str, int]] = []
            # Exakte Hypeddit-Gate-URL, falls SoundCloud eine findet (purchase_url).
            # Wird der Hypeddit-Stufe als bevorzugte Quelle vor die DDG-Suche gestellt.
            sc_gate_url: str | None = None
            log = lambda msg, _p=prefix, _t=track_label: self._log(f"{_p} {msg}", track=_t)

            # Spotify (eigene laengere Version) — ZUERST, weil exakteste Quelle.
            # Praeziser Same-Mix-Matcher: nur derselbe Mix, nur laenger. Da der
            # Treffer ein NATIVER Spotify-Track ist, wird er direkt in die Playlist
            # an die Position des alten Tracks getauscht — kein Browser-Tab noetig.
            if self._spotify_active:
                self._check_cancel()
                self._log(t("{prefix} STEP: Spotify").format(prefix=prefix), track=track_label)
                sps = SpotifySearch(sp, log=log)
                sp_result = sps.find_upgrade(
                    artist, name, spotify_len, exclude_id=track_id,
                    all_artists=all_artists,
                )
                if sp_result and self._already_found(sp_result[2]):
                    # Die laengere Spotify-Fassung ist selbst schon als Fund
                    # gemeldet (ein Shop fand etwas noch Laengeres, sie flog
                    # aus der Playlist). Nicht wieder einfuegen — sie stuende
                    # sonst dauerhaft in der Playlist (Fund-Liste: nie wieder
                    # gesucht). Dieser Track ist damit ebenfalls erledigt:
                    # Fund, das Entfernen macht der Cleanup unten (Audit
                    # 04.12.2026).
                    url, sp_new_len, new_id = sp_result
                    self._log(t("{prefix} Spotify: längere Fassung {id} wurde schon als Fund gemeldet — wird nicht wieder eingefügt.").format(
                        prefix=prefix, id=new_id), track=track_label)
                    self._save_result(url, artist, name, spotify_len, sp_new_len, source="spotify")
                    found = True
                elif sp_result:
                    url, sp_new_len, new_id = sp_result
                    # Eintrag fuer die Playlist-Ansicht aus dem Roh-Item des
                    # Treffers (kein zweiter API-Call).
                    best_item = getattr(sps, "best_item", None)
                    new_entry = self._build_playlist_entry(best_item) if best_item else None
                    # Erst tauschen, dann als Fund melden: schlaegt der Swap
                    # fehl (API-Fehler), zaehlt der Track als "error" und der
                    # naechste Lauf wiederholt ihn — frueher wurde er trotz
                    # fehlgeschlagenem Tausch als "found" gemeldet und die
                    # Fund-Zeile stand schon in found_upgrades.txt.
                    swap_outcome: dict = {}
                    if self._swap_in_playlist(sp, playlist_id, track_id, new_id, track=track_label,
                                              new_entry=new_entry, outcome=swap_outcome):
                        self._save_result(url, artist, name, spotify_len, sp_new_len, source="spotify")
                        found = True
                        swapped = True
                    elif swap_outcome.get("extended_in_playlist"):
                        # Halber Tausch: der Extended steht schon in der
                        # Playlist, nur das Entfernen des Originals scheiterte.
                        # Nicht weitersuchen — ein Shop-Fund meldete sonst
                        # einen zweiten Fund. Der naechste Lauf findet den
                        # Extended in der Playlist und holt nur das Entfernen
                        # nach (Audit 30.11.2026, Nachtrag 1).
                        self._log(t("{prefix} Spotify-Extended steht in der Playlist, das Original konnte aber nicht entfernt werden — keine weitere Suche, nächster Lauf versucht erneut.").format(prefix=prefix), track=track_label)
                        self._notify_state(track_id, "warn", t("Unvollständig"), track=track_label)
                        return "error"
                    else:
                        errored = True
                        swap_failed = True
                elif sps.not_longer_len is not None:
                    near_misses.append(("Spotify", sps.not_longer_len))
                if sps.errored:
                    failed.append("Spotify")
                errored = errored or sps.errored

            # Shop-Funde ab hier: der Link geht per _queue_link in die
            # Sammlung fuer das Sammel-Oeffnen am Lauf-Ende (run()), nicht
            # sofort in den Browser. Angezeigt wird der Fund trotzdem sofort
            # (_save_result -> found_upgrades.txt + Panel, Log, Kachel).

            # SoundCloud
            if not found and self._soundcloud_active:
                self._check_cancel()
                self._log(t("{prefix} STEP: SoundCloud").format(prefix=prefix), track=track_label)
                # Mit Spotify-Laenge: ein kuerzerer Upload (Teaser, Short Edit)
                # ist kein Fund (Audit 30.11.2026, extended_finder.py:983).
                sc = SoundCloudSearch(log=log, spotify_len=spotify_len)
                url = sc.find_download(artist, name, all_artists=all_artists)
                if url:
                    self._queue_link(url)
                    self._save_shop_result(url, artist, name, spotify_len, sc, "(soundcloud DL)")
                    found = True
                # Exakte Gate-URL fuer die Hypeddit-Stufe uebernehmen (auch wenn
                # SoundCloud selbst keinen direkten Download lieferte).
                sc_gate_url = sc.gate_url
                if sc.errored:
                    failed.append("SoundCloud")
                errored = errored or sc.errored

            # Hypeddit
            if not found and self._hypeddit_active:
                self._check_cancel()
                self._log(t("{prefix} STEP: Hypeddit").format(prefix=prefix), track=track_label)
                # Mit Spotify-Laenge: ein mehr als 5 s kuerzeres Gate ist kein
                # Fund (Audit 04.12.2026, HY-01).
                hypeddit = HypedditSearch(log=log, spotify_len=spotify_len)
                # SoundCloud liefert bei einem Hypeddit-Gate die EXAKTE Gate-URL.
                # Die ist zuverlaessiger als die DDG-Discovery (die genau diese
                # Seite oft nicht findet) — zuerst direkt validieren, erst dann
                # auf die Suche zurueckfallen.
                url = None
                if sc_gate_url:
                    # Mit Artist/Titel: ohne sie ist das Gate nicht pruefbar und
                    # resolve_gate_url liefert fail-closed None (Audit 30.11.2026,
                    # quer Q1).
                    url = hypeddit.resolve_gate_url(sc_gate_url, artist, name, all_artists=all_artists)
                # Sperrte Hypeddit schon die Gate-Seite (403/429/Timeout), keine
                # Websuche mit bis zu 30 weiteren Abrufen hinterher; errored
                # bleibt gesetzt, der Track wird beim naechsten Lauf erneut
                # gesucht. Ein HTTP 500 oder Parserfehler der Gate-Seite ist
                # keine Sperre (R2, Gegenpruefung 01.12.2026).
                if not url and getattr(hypeddit, "blocked", False):
                    self._log(t("{prefix} Hypeddit blockt, Websuche übersprungen").format(prefix=prefix), track=track_label)
                elif not url:
                    url = hypeddit.find_track_url(artist, name, all_artists=all_artists)
                if url:
                    self._queue_link(url)
                    self._save_shop_result(url, artist, name, spotify_len, hypeddit, "(hypeddit)")
                    found = True
                if hypeddit.errored:
                    failed.append("Hypeddit")
                errored = errored or hypeddit.errored

            # Beatport
            if not found and self._beatport_active:
                self._check_cancel()
                self._log(t("{prefix} STEP: Beatport").format(prefix=prefix), track=track_label)
                bp = BeatportSearch(log=log, auth=self._beatport_auth)
                bp_result = bp.find_upgrade(artist, name, spotify_len, all_artists=all_artists)
                if bp_result:
                    url, bp_new_len = bp_result
                    self._queue_link(url)
                    self._save_result(url, artist, name, spotify_len, bp_new_len)
                    found = True
                elif bp.not_longer_len is not None:
                    near_misses.append(("Beatport", bp.not_longer_len))
                if bp.errored:
                    failed.append("Beatport")
                errored = errored or bp.errored

            # Shops (Bandcamp, Hardtunes, Blackreaper) — nur die aktivierten
            if not found and self._any_shop_active():
                self._check_cancel()
                found, shop_errored = self._shop_search(
                    name, artist, spotify_len, prefix, near_misses, track_label,
                    all_artists=all_artists, failed=failed,
                )
                errored = errored or shop_errored

            # Cleanup — der Spotify-Swap hat das Entfernen schon erledigt.
            # Scheitert das Entfernen, wird der Fund NICHT vermerkt: sonst
            # uebersprange ihn jeder Folgelauf und das Entfernen kaeme nie
            # (Audit 30.11.2026, extended_finder.py:1038).
            removed_ok = True
            if found and self._remove_on_found and not swapped:
                removed_ok = self._remove_track_from_playlist(sp, playlist_id, track_id, track=track_label)

            if found and track_id and removed_ok:
                self._mark_found(track_id)
                self._forget_no_replacement(track_id, track_label)

            if found:
                # Artist-Aktivitaet fuer den Watcher festhalten — alle
                # gemappten Artists des Tracks bekommen den aktuellen
                # Zeitstempel als "letzter Treffer per Finder".
                tracker_artists = [
                    {"id": a.get("id"), "name": a.get("name")}
                    for a in (track.get("artists") or [])
                    if a.get("id") or a.get("name")
                ]
                if tracker_artists:
                    try:
                        ArtistActivityTracker().record(tracker_artists, source="finder")
                    except Exception as exc:
                        self._log(t("{prefix} Tracker-Update fehlgeschlagen: {err}").format(prefix=prefix, err=exc), track=track_label)
                if not removed_ok:
                    self._log(t("{prefix} Fund gemeldet, aber der Track blieb in der Playlist — nicht als Fund vermerkt, nächster Lauf versucht erneut.").format(prefix=prefix), track=track_label)
                    self._notify_state(track_id, "warn", t("Fehler"), track=track_label)
                    return "error"

            if not found:
                # Erkennbar machen, dass ein passender Treffer existierte, der
                # nur nicht laenger war (im Gegensatz zu "gar nichts gefunden").
                if near_misses:
                    detail = ", ".join(f"{src} {ln}s" for src, ln in near_misses)
                    self._log(t("{prefix} \U0001f7e1 Treffer gefunden, aber NICHT länger als das Original ({orig}s) — kein Upgrade: {detail}").format(
                        prefix=prefix, orig=spotify_len, detail=detail,
                    ), track=track_label)
                # Wurde gerade Stop gedrueckt, kann der letzte Shop seinen Driver-
                # Kill als leeres Ergebnis (statt Exception) zurueckgemeldet haben.
                # Ohne diesen Check wuerde der nur abgebrochene Track DAUERHAFT in
                # die Skip-Liste wandern und nie wieder gesucht. -> als abgebrochen
                # melden statt persistieren.
                self._check_cancel()
                # Hat ein Shop transient gefehlt, war die Suche unvollstaendig —
                # NICHT in die Skip-Liste schreiben (sonst macht ein einmaliger
                # Netz-/Selenium-Fehler den Track dauerhaft unsichtbar). Als
                # "error" zaehlen, naechster Lauf versucht ihn erneut.
                # Eine abgeschaltete Quelle (Schalter oder Beatport ohne
                # Zugangsdaten) macht die Suche NICHT unvollstaendig: sie fehlt
                # nur im Quellen-Satz des Eintrags, und der Track wird
                # nachgesucht, sobald sie aktiv ist (Audit 30.11.2026,
                # extended_finder.py:1077; Skip-Liste je Quellen-Satz).
                #
                # Beweis (Anforderung vom 12.12.2026: findet ein anderer Shop
                # den Track und ist er dort nicht laenger, reicht das als Beleg,
                # dass es keinen laengeren Mix gibt - die Suche ist dann nicht
                # unvollstaendig, nur weil eine andere Quelle ausfiel): Fuehrt
                # ein Shop den richtigen Track und er ist dort nicht laenger,
                # gilt die Suche als vollstaendig, auch wenn eine ANDERE Quelle
                # ausfiel - Skip-Liste mit allen aktiven Quellen, wie nach einer
                # Suche ohne Ausfall. Ein Log vom selben Tag: 3 von 6 Tracks
                # "unvollständig", alle drei mit Beatport-Treffer gleicher
                # Laenge, ausgefallen war nur Blackreaper.
                # Kein Beweis: ein Spotify-Treffer (_PROOF_SOURCES), ein Treffer
                # aus einem Shop, dessen EIGENE Suche einen Fehler meldete (ein
                # zweiter Kandidat dort konnte der laengere sein), und nichts,
                # wenn Spotify eine laengere Fassung fand und nur der Tausch
                # scheiterte (swap_failed: der naechste Lauf muss ihn wiederholen).
                proof = [(src, ln) for src, ln in near_misses
                         if src in _PROOF_SOURCES and src not in failed]
                if errored and (swap_failed or not failed or not proof):
                    self._log(t("{prefix} Suche unvollständig (Shop-Fehler) — Track NICHT in Skip-Liste, nächster Lauf versucht erneut.").format(prefix=prefix), track=track_label)
                    self._notify_state(track_id, "warn", t("Unvollständig"), track=track_label)
                    return "error"
                if errored:
                    self._log(t("{prefix} Ausgefallen: {failed} — die Suche gilt trotzdem als vollständig: {proof} führt den Track, dort ist er nicht länger.").format(
                        prefix=prefix, failed=", ".join(failed),
                        proof=", ".join(f"{src} {ln}s" for src, ln in proof),
                    ), track=track_label)
                if track_id:
                    active = self._active_sources()
                    with self._no_replacement_lock:
                        known = self._skip_sources()
                        listed = track_id in self._no_replacement_ids
                        prev = known.get(track_id) if listed else frozenset()
                        # Nur schreiben, wenn der Satz waechst (Playlist-
                        # Dublette im selben Lauf schreibt nicht doppelt). Ein
                        # veralteter Eintrag hat den leeren Satz (wird also
                        # geschrieben) und ist danach auch im Speicher aktuell.
                        # prev None nur bei per __new__ gebauten Findern.
                        # Lag die letzte Suche des Eintrags zu nah am
                        # Erscheinungstag (FI-05; Neusuche ODER Nachsuche
                        # einer fehlenden Quelle): date= auf heute, auch wenn
                        # der Satz nicht waechst, und der Satz wird GENAU die
                        # heute aktiven Quellen. Eine heute abgeschaltete
                        # Quelle faellt heraus und wird nachgesucht, sobald sie
                        # wieder an ist — sonst galte ihre Suche am
                        # Erscheinungstag mit dem neuen date= als spaete Suche.
                        # pop: die Playlist-Dublette
                        # schreibt nicht doppelt.
                        entry = self._skip_entry_map().pop(track_id, None) if listed else None
                        recheck = entry is not None and entry.searched_too_early(_release_day(track))
                        if prev is not None and (recheck or not active <= prev):
                            self._no_replacement_ids.add(track_id)
                            known[track_id] = active if recheck else prev | active
                            self._skip_outdated_ids().discard(track_id)
                            self._save_no_replacement_id(track_id, known[track_id], refresh=recheck)
                    self._log(t("{prefix} Kein Ersatz gefunden.").format(prefix=prefix), track=track_label)
                else:
                    # Local-Files / kaputte Playlist-Items haben keine
                    # Spotify-ID — die koennen wir nicht in die Skip-Liste
                    # schreiben (sonst landet None drin und beim naechsten
                    # Run wuerden sie wieder durch alle Shops gejagt).
                    # Frueher wurde das stillschweigend verworfen, was so
                    # aussah als waere die Datei kaputt — jetzt sichtbar.
                    self._log(t("{prefix} Kein Ersatz gefunden — Track hat keine Spotify-ID, wird NICHT in Skip-Liste persistiert.").format(prefix=prefix), track=track_label)
                self._notify_state(track_id, "bad", t("Kein Ersatz"), track=track_label)
                return "not_found"

            self._notify_state(track_id, "done", t("Upgrade"), track=track_label)
            return "found"

        except KeyboardInterrupt:
            # Stop gedrueckt: die gerade laufende Suche bleibt sonst als
            # "aktiv" (weiss) in der Ansicht stehen.
            self._notify_state(track_id, "warn", t("Abgebrochen"), track=track_label)
            raise
        except Exception as e:
            self._log(t("{prefix} EXCEPTION: {err}").format(prefix=prefix, err=e), track=track_label)
            self._notify_state(track_id, "warn", t("Fehler"), track=track_label)
            return "error"

    def _any_source_active(self) -> bool:
        """Mindestens eine der sieben Quellen sucht (Beatport ohne
        Zugangsdaten ist schon in __init__ abgeschaltet)."""
        return bool(self._active_sources())

    def _any_shop_active(self) -> bool:
        return bool(self._bandcamp_active or self._hardtunes_active
                    or self._blackreaper_active)

    def _shop_search(self, spotify_track, spotify_artist, spotify_len, prefix, near_misses, track_label="",
                     *, all_artists=None, failed=None) -> tuple[bool, bool]:
        """Durchsucht Bandcamp/Hardtunes/Blackreaper — jeden Shop nur, wenn
        sein Schalter (finder_<shop>_active) an ist. Returns (found, errored):
        errored=True wenn IRGENDEINER der Shops transient fehlschlug — der
        Aufrufer schreibt den Track dann NICHT in die Skip-Liste, ausser ein
        anderer Shop beweist "nicht laenger" (_process_track_once).

        failed: Liste, an die die Namen der fehlgeschlagenen Shops angehaengt
        werden (dieselben Namen wie in near_misses).

        all_artists: komplette Artist-Liste des Quell-Tracks (wie bei Spotify/
        Beatport). Die Shops schreiben Collabs als "A & B - Titel" — nur mit
        der ganzen Liste koennen sie den Zweit-Artist vom Titel trennen
        (Hardtunes) bzw. den Artist-Credit korroborieren (Bandcamp/Blackreaper)."""
        log = lambda msg, _p=prefix, _t=track_label: self._log(f"{_p} {msg}", track=_t)
        errored = False

        if self._bandcamp_active:
            self._check_cancel()
            self._log(t("{prefix} STEP: Bandcamp").format(prefix=prefix), track=track_label)
            bc = BandcampSearch(log=log)
            bc_result = bc.find_upgrade(spotify_artist, spotify_track, spotify_len, all_artists=all_artists)
            if bc_result:
                url, bc_new_len = bc_result
                self._queue_link(url)
                self._save_result(url, spotify_artist, spotify_track, spotify_len, bc_new_len)
                return True, errored or bc.errored
            if bc.not_longer_len is not None:
                near_misses.append(("Bandcamp", bc.not_longer_len))
            if bc.errored and failed is not None:
                failed.append("Bandcamp")
            errored = errored or bc.errored

        if self._hardtunes_active:
            self._check_cancel()
            self._log(t("{prefix} STEP: Hardtunes").format(prefix=prefix), track=track_label)
            ht = HardtunesSearch(log=log)
            ht_result = ht.find_upgrade(spotify_artist, spotify_track, spotify_len, all_artists=all_artists)
            if ht_result:
                url, ht_new_len = ht_result
                self._queue_link(url)
                self._save_result(url, spotify_artist, spotify_track, spotify_len, ht_new_len)
                return True, errored or ht.errored
            if ht.not_longer_len is not None:
                near_misses.append(("Hardtunes", ht.not_longer_len))
            if ht.errored and failed is not None:
                failed.append("Hardtunes")
            errored = errored or ht.errored

        if self._blackreaper_active:
            self._check_cancel()
            self._log(t("{prefix} STEP: Blackreaper").format(prefix=prefix), track=track_label)
            br = BlackreaperSearch(log=log)
            url = br.find_upgrade(spotify_artist, spotify_track, spotify_len, all_artists=all_artists)
            if url:
                self._queue_link(url)
                self._save_result(url, spotify_artist, spotify_track, spotify_len, "(blackreaper)")
                return True, errored or br.errored
            if br.errored and failed is not None:
                failed.append("Blackreaper")
            errored = errored or br.errored

        return False, errored
