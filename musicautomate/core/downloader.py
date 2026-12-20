"""
Downloader - laedt Tracks von Spotify-Playlist via Zotify.
Matched heruntergeladene Dateien gegen Playlist und entfernt gefundene.
"""

import glob
import math
import os
import random
import re
import subprocess
import threading
import time

from rapidfuzz import fuzz

from musicautomate.core.artist_activity import ArtistActivityTracker
from musicautomate.core.config import (
    Config,
    DEFAULTS,
    resolve_executable_path,
)
from musicautomate.core.i18n import t
from musicautomate.core.library_index import (
    LibraryIndex, SUPPORTED_EXTS, bracket_version_tail, normalize_mix, split_artist_names, split_mix,
    duplicate_badge as _dup_badge, is_music_dir_match as _in_music_dir,
)
from musicautomate.shops.utils import artists_corroborate
from musicautomate.core.spotify_session import make_spotify
from musicautomate.core.spotify_playlist import extract_playlist_id, fetch_playlist_tracks

# Matches ANSI escape sequences: ESC[...letter  (cursor moves, colors, etc.)
_ANSI_RE = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
# Matches Zotify spinner frames like "[∙∙∙] Logging in..."
_SPINNER_RE = re.compile(r'^\s*\[[\s∙●]+\]\s')
# Matches tqdm-style progress updates like "Track Name:  42%|████..."
_TQDM_RE = re.compile(r'(\d+)%\|')
# Zotifys Pausen-Meldung (utils.py::wait_between_downloads): danach schlaeft
# zotify exakt so lange und schreibt nichts — der Countdown laeuft bei uns.
_PAUSE_RE = re.compile(r'PAUSED: WAITING FOR ([0-9.]+) SECONDS', re.IGNORECASE)
# Statuszeilen-Prefix des LogPanels (gui/widgets/log_panel.TRANSIENT_PREFIX):
# die Zeile ersetzt die vorige Statuszeile in-place statt neu anzuhaengen.
# Als Literal, damit core nicht von gui importiert.
TRANSIENT_PREFIX = "\r"

# Autofix beschaedigter Downloads: so oft wird ein als korrupt erkannter
# Track nach dem ersten Versuch erneut geladen (jeweils mit Rate-Limit-Pause).
MAX_REDOWNLOAD_ROUNDS = 2
# os.remove einer frischen MP3 scheitert auf Windows gern kurz (Virenscanner/
# Sync-Indexer haelt die Datei offen) — so oft/so lange wird wiederholt.
DELETE_RETRIES = 10
DELETE_RETRY_DELAY_S = 0.5
# Aufraeumen der zotify-Reste (.log/.tmp, _cleanup): so viele Wartepausen (je
# DELETE_RETRY_DELAY_S) gibt es je Aufraeumen MIT Warten insgesamt fuer
# gesperrte Dateien — hoechstens 2 s. Gewartet wird nur am Laufanfang und im
# finally eines nicht abgebrochenen Laufs; nach der Download-Runde und nach
# einem Stop gibt es einen einzigen Versuch je Datei (der Worker wird 3 s nach
# dem Schliessen abgewuergt, base_page.stop_workers — Audit 30.11.2026).
CLEANUP_RETRY_SLEEPS = 4
# Am Laufanfang werden nur Reste geloescht, die mindestens so alt sind: der
# Musikordner kann auf einem geteilten Laufwerk (z. B. ein Cloud-Laufwerk) liegen und von
# mehreren Rechnern benutzt werden — die .tmp
# eines Downloads, der gerade auf dem anderen Rechner laeuft, ist juenger
# (ein Track laedt und konvertiert in wenigen Minuten). Das gilt NUR fuer den
# Laufanfang: ein Lauf, der den Download-Block erreicht, raeumt nach jeder
# Runde und im finally wie schon immer alle Reste, frische und fremde.
START_CLEANUP_MIN_AGE_S = 600
# Namen der zotify-Reste, die _cleanup loescht — nur diese (Audit 30.11.2026,
# belegt 01.12.2026 an der Quelle von Googolplexed0/zotify 0.17.3, Commit
# 211647d; gleich in 0.17.0 und main/0.22.0):
#  * Log: ROOT_PATH / "zotify_[DEBUG_]%Y-%m-%d_%H-%M-%S.log" (config.py:661,
#    :759-763). zotify loescht es selbst, wenn es leer ist — liegen bleibt es
#    nur, wenn zotify abgewuergt wurde oder etwas hineingeschrieben hat.
#  * Temp: Zielpfad.with_suffix(".tmp") (api.py:928), d. h. "<OUTPUT>[_N].tmp"
#    — OUTPUT erzwingt build_zotify_config als "{artists} - {song_name}", der
#    Name enthaelt also immer ZOTIFY_TMP_SEPARATOR. Mit TEMP_DOWNLOAD_DIR
#    (setzt MusicAutomate nicht) "zotify_<uuid4>_<track-id>.tmp" (api.py:930).
#    Laesst sich die OUTPUT-Vorlage nicht fuellen, weicht zotify auf
#    "<track-id>.tmp" aus (22 Zeichen Base62, ohne " - ") — nur genau diese
#    Form zaehlt dazu (Gegenpruefung 01.12.2026).
# Alles andere (eine "notizen.log" oder "mix.tmp" des Nutzers) bleibt liegen.
_ZOTIFY_LOG_RE = re.compile(r"zotify_(?:DEBUG_)?\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.log")
_ZOTIFY_TEMPDIR_TMP_RE = re.compile(
    r"zotify_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_[0-9A-Za-z]+\.tmp"
)
_ZOTIFY_TRACK_ID_TMP_RE = re.compile(r"[0-9A-Za-z]{22}\.tmp")
ZOTIFY_TMP_SEPARATOR = " - "


def _is_zotify_leftover(name: str) -> bool:
    """True, wenn `name` (Dateiname ohne Ordner) ein Log/Temp von zotify ist.
    Gross-/Kleinschreibung zaehlt: zotify schreibt ".log"/".tmp" klein."""
    if (_ZOTIFY_LOG_RE.fullmatch(name) or _ZOTIFY_TEMPDIR_TMP_RE.fullmatch(name)
            or _ZOTIFY_TRACK_ID_TMP_RE.fullmatch(name)):
        return True
    if not name.endswith(".tmp") or name.lower().endswith(".mp3gain.tmp"):
        return False    # "<datei>.mp3gain.tmp" gehoert einem MP3Gain-Lauf
    return ZOTIFY_TMP_SEPARATOR in name[:-len(".tmp")]


class _VerifyState:
    """Zustand der Verify-/Match-Phase eines Downloader.run()-Laufs — geteilt
    zwischen dem Sofortpfad (pro DOWNLOADED-Zeile, zotify laeuft noch) und
    dem Post-Run-Batch (Nachzuegler + Autofix-Runden).

      good_files:       finaler Pfad -> gematchter Playlist-Track (oder None)
      file_keys:        finaler Pfad -> Schluessel (Track-ID bzw. Dateiname)
      to_remove:        IDs verifizierter, gematchter Tracks (auch fuer den
                        Ausschluss beim Fuzzy-Match weiterer Dateien)
      corrupt_seen:     Schluessel jeder Datei, die mindestens einmal als
                        beschaedigt erkannt wurde -> Grund (Bilanz)
      corrupt_now:      beschaedigte Dateien seit der letzten Loesch-Runde
                        (Pfad, zotify-Originalname, Match oder None, Grund)
      leftover_corrupt: beschaedigte Dateien, die NICHT geloescht werden
                        konnten (gesperrt) — liegen noch in music_dir
      renamed:          Original-Pfad -> finaler Pfad (Rename-Protokoll,
                        damit ein Fehler NACH dem Rename die Datei noch
                        unter ihrem aktuellen Namen wiederfindet)
      orig_names:       finaler Pfad -> von zotify gemeldeter Original-
                        Dateiname (Archiv-Feld 5, fuer den Purge ohne ID)
    """

    def __init__(self, playlist_tracks, tracker, stats, cancel_check):
        self.playlist_tracks = playlist_tracks
        self.by_id = {tr["id"]: tr for tr in playlist_tracks if tr.get("id")}
        self.tracker = tracker
        self.stats = stats
        self.cancel_check = cancel_check
        self.good_files: dict[str, dict | None] = {}
        self.file_keys: dict[str, str] = {}
        self.to_remove: list[str] = []
        self.corrupt_seen: dict[str, str] = {}
        self.corrupt_now: list[tuple[str, str, dict | None, str]] = []
        self.leftover_corrupt: set[str] = set()
        self.renamed: dict[str, str] = {}
        self.orig_names: dict[str, str] = {}

    def current_path(self, path: str) -> str:
        """Aktueller Pfad einer (evtl. inzwischen umbenannten) Datei."""
        return self.renamed.get(path, path)

    def is_settled(self, path: str) -> bool:
        """True, wenn die Datei (unter ihrem aktuellen Pfad) schon als gut
        oder beschaedigt verbucht ist — dann darf sie nicht erneut in die
        Pruefung laufen."""
        p = self.current_path(path)
        return p in self.good_files or any(c[0] == p for c in self.corrupt_now)


class Downloader:
    def __init__(self, log=None):
        # log: Callback (msg: str, track: str = "") — track traegt
        # "Artist - Titel" fuer per-Track-Zeilen (Track-Filter im LogPanel).
        self._log = log or (lambda msg, track="": None)
        # Stop-Event des laufenden Pause-Countdowns (_start_pause_countdown).
        self._pause_stop = None
        cfg = Config()
        self._music_dir = cfg["music_dir"]
        self._playlist_url = cfg["playlist_url"]
        self._client_id = cfg["spotify_client_id"]
        self._client_secret = cfg["spotify_client_secret"]
        self._redirect_uri = cfg["spotify_redirect_uri"]
        self._sp = None
        self._proc = None  # active Zotify subprocess
        # time.monotonic() der letzten DOWNLOADED-Zeile — Basis fuer die
        # Rate-Limit-Pause vor einem Re-Download (zotify wird nach dem letzten
        # Track gekillt, seine eigene BULK_WAIT_TIME-Pause entfaellt dadurch).
        self._last_download_ts = None

    def _get_spotify(self):
        if self._sp is None:
            self._sp = make_spotify(
                self._client_id, self._client_secret, self._redirect_uri,
                open_browser=True, log=self._log,
            )
        return self._sp

    def kill(self):
        """Forcefully terminate the Zotify subprocess and its children.

        Zotify spawnt ffmpeg fuer die Konvertierung als Kind-Prozess. Ein
        einfaches Popen.kill() beendet nur den Python-Wrapper; ffmpeg laeuft
        verwaist weiter (sichtbar im Task-Manager, haelt MP3-Files locked).
        Auf Windows nutzen wir daher taskkill /T /F um den ganzen
        Prozessbaum sauber abzuraeumen.
        """
        self._stop_pause_countdown()
        proc = self._proc
        if not proc or proc.poll() is not None:
            self._proc = None
            return
        try:
            if os.name == "nt":
                creationflags = subprocess.CREATE_NO_WINDOW
                try:
                    # timeout: kill() laeuft im Stop-Button-Slot auf dem
                    # GUI-Thread — ein haengendes taskkill wuerde die GUI
                    # einfrieren (Audit 2026-08-31).
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True,
                        check=False,
                        creationflags=creationflags,
                        timeout=10,
                    )
                except (subprocess.TimeoutExpired, OSError):
                    # taskkill haengt/fehlt — wenigstens den Python-Wrapper
                    # direkt killen, statt eine Exception in den GUI-Slot
                    # zu werfen.
                    proc.kill()
                # taskkill terminiert asynchron; kurz warten damit der
                # Subprocess-Handle wirklich tot ist bevor wir weitergehen.
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            else:
                proc.kill()
        finally:
            self._proc = None

    def run(self, progress_cb=None, cancel_check=None, playlist_cb=None, dedup_cb=None,
            track_removed_cb=None, track_state_cb=None) -> dict:
        """Fuehrt den kompletten Download-Workflow aus.

        Jeder von zotify fertig gemeldete Track wird SOFORT verarbeitet
        (Rename, Tag-Fix, Integritaetspruefung, Playlist-Match) und bei
        Erfolg direkt aus der Spotify-Playlist entfernt — nicht erst am Ende
        des Laufs. Der Post-Run-Batch bleibt fuer Nachzuegler, den Autofix
        beschaedigter Downloads und die Library-Duplikate.

        Args:
            progress_cb: optional Callable(current, total) fuer Track-Fortschritt.
            cancel_check: optional Callable() -> bool. Bei True wird abgebrochen.
            playlist_cb: optional Callable(tracks: list[dict]). Wird einmal
                aufgerufen sobald die Spotify-Playlist geladen ist. Jedes Dict
                enthaelt id/title/artist/duration_ms/cover_url -- gedacht fuer
                die GUI-Anzeige (PlaylistTable).
            dedup_cb: optional Callable(current, total) fuer den Fortschritt
                des zentralen Library-Abgleichs (ein Tick pro Playlist-Track).
            track_removed_cb: optional Callable(track_id: str). Wird pro Track
                aufgerufen, sobald er aus der Spotify-Playlist entfernt wurde
                (sofort nach dem Download bzw. im End-Batch) — gedacht, damit
                die GUI die Playlist-Ansicht live nachzieht.
            track_state_cb: optional Callable(track_id: str, state: str,
                label: str). Lauf-Zustand pro Playlist-Track fuer die
                Hervorhebung in der Ansicht: "active" (zotify laedt den Track
                gerade), "done" (geladen + gematcht), "skip" (liegt schon in
                der Library), "warn" (beschaedigt, wird neu geladen), "bad"
                (von zotify als nicht verfuegbar uebersprungen). label ist
                der uebersetzte Badge-Text. Abgeschlossene Zustaende (done/
                skip) werden nicht mehr ueberschrieben (_notify_state).
        """
        self._track_state_cb = track_state_cb
        self._track_states = {}
        # Reste frueherer Laeufe zuerst wegraeumen — auch eines Laufs, der mit
        # einem Fehler endete oder beim Schliessen abgewuergt wurde (dort
        # kommt kein finally mehr dran). Nur Reste ab START_CLEANUP_MIN_AGE_S;
        # juengere raeumt das finally eines Laufs, der den Download-Block
        # erreicht. zotify laeuft hier noch nicht.
        self._cleanup_leftovers(min_age_s=START_CLEANUP_MIN_AGE_S)
        sp = self._get_spotify()
        playlist_id = self._extract_playlist_id(self._playlist_url)
        if not playlist_id:
            self._log(t("Ungültige Playlist-URL — erwarte open.spotify.com/playlist/... oder spotify:playlist:..."))
            # aborted: Fehl-Lauf, kein regulaeres Ende (Auto-Beenden der
            # DownloadPage bleibt aus — wie beim Finder).
            return {"downloaded": 0, "matched": 0, "removed": 0, "library_dups": 0, "aborted": True}

        self._log(t("Lade Playlist-Tracks von Spotify..."))
        playlist_tracks = self._get_playlist_tracks(sp, playlist_id)
        self._log(t("{count} Tracks in Playlist.").format(count=len(playlist_tracks)))

        if playlist_cb:
            try:
                playlist_cb([
                    {
                        "id": t["id"],
                        "title": t["title"],
                        "artist": t["artist"],
                        "duration_ms": t.get("duration_ms", 0),
                        "cover_url": t.get("cover_url"),
                    }
                    for t in playlist_tracks
                ])
            except Exception as e:
                self._log(t("playlist_cb Fehler (ignoriert): {err}").format(err=e))

        if not playlist_tracks:
            self._log(t("Playlist ist leer — nichts zu tun."))
            return {"downloaded": 0, "matched": 0, "removed": 0, "library_dups": 0}

        # Zentraler Library-Abgleich: ALLE Playlist-Tracks werden in EINEM
        # Batch-Schritt gegen die Library gematcht, BEVOR Zotify startet —
        # nicht erst beim Export. Duplikate werden unten ins Zotify-Archiv
        # geseedet und dadurch ohne Download uebersprungen.
        library_dups = self._check_library_duplicates(
            playlist_tracks, dedup_cb=dedup_cb, cancel_check=cancel_check,
        )
        if cancel_check and cancel_check():
            self._log(t("Download abgebrochen."))
            return {"downloaded": 0, "matched": 0, "removed": 0, "library_dups": 0, "aborted": True}
        # Ansicht: Library-Duplikate werden nicht geladen -> grau "In Library"
        # bzw. "Im Download-Ordner" (liegt schon in newTracks, noch nicht
        # exportiert).
        for dup_id, m in library_dups.items():
            self._notify_state(dup_id, "skip", _dup_badge(m))

        files_before = set(glob.glob(os.path.join(self._music_dir, "*.mp3")))
        stats = {"downloaded": 0, "matched": 0, "removed": 0, "library_dups": len(library_dups),
                 "corrupt": 0, "redownloaded": 0}
        total = len(playlist_tracks)
        # Von Zotify gemeldete Downloads (Dateinamen aus den
        # '###   DOWNLOADED: "..."'-Zeilen), die NICHT schon im Sofortpfad
        # (on_downloaded unten) verarbeitet wurden — der Post-Run-Batch holt
        # sie nach. Zusammen mit dem Sofortpfad die einzige Quelle der
        # Wahrheit dafuer, was DIESER Run wirklich geladen hat.
        downloaded_names: set[str] = set()
        # Verify-/Match-Zustand des Laufs — geteilt zwischen Sofortpfad und
        # Post-Run-Batch (siehe _VerifyState).
        st = _VerifyState(playlist_tracks, ArtistActivityTracker(), stats, cancel_check)
        # Playlist-Remove-Buchhaltung:
        #   removed_ids:    bereits aus der Spotify-Playlist entfernt
        #   pending_remove: verifiziert + gematcht, Remove steht noch aus
        #                   (Batch-Pfad, Stop gedrueckt, oder Sofort-Remove
        #                   fehlgeschlagen) -> End-Batch
        removed_ids: list[str] = []
        pending_remove: list[str] = []
        # Dateien, deren Sofort-Verarbeitung mit einer Exception abbrach —
        # als AKTUELLE Pfade (die Datei kann da schon umbenannt sein, ueber
        # den zotify-Namen faende der Batch sie nicht mehr). Der Post-Run-
        # Batch zieht sie nach.
        pending_paths: set[str] = set()

        def notify_removed(track_ids):
            if not track_removed_cb:
                return
            for tid in track_ids:
                try:
                    track_removed_cb(tid)
                except Exception as e:
                    self._log(t("track_removed_cb Fehler (ignoriert): {err}").format(err=e))

        def remove_now(track):
            """Sofort-Remove eines verifizierten, gematchten Tracks aus der
            Spotify-Playlist. Scheitert der API-Call (Netz, Token), wandert
            die ID in den End-Batch statt den Lauf zu kippen."""
            tid = track["id"]
            label = f"{track['artist']} - {track['title']}".strip(" -")
            if tid in removed_ids:
                return  # schon raus (Library-Duplikat, trotz Seeding geladen)
            if cancel_check and cancel_check():
                # Abbruch-Regel: nach einem User-Stop keine Spotify-Mutation
                # mehr (der End-Batch meldet das dann).
                pending_remove.append(tid)
                return
            try:
                self._remove_from_playlist(sp, playlist_id, [tid])
            except Exception as e:
                self._log(t("Playlist-Entfernung für {label} fehlgeschlagen — wird am Ende erneut versucht: {err}").format(
                    label=label, err=e), track=label)
                pending_remove.append(tid)
                return
            removed_ids.append(tid)
            self._log(t("  [Playlist] {artist} - {title} entfernt").format(
                artist=track["artist"], title=track["title"]), track=label)
            notify_removed([tid])

        def on_downloaded(name):
            """Sofortpfad — laeuft direkt nach Zotifys DOWNLOADED-Zeile,
            waehrend zotify seine BULK_WAIT_TIME-Pause schlaeft: Datei
            umbenennen, Tags fixen, Integritaet pruefen, gegen die Playlist
            matchen und den Track SOFORT aus der Playlist nehmen — nicht
            erst am Ende des Laufs. Beschaedigte Dateien landen in
            st.corrupt_now und werden nach dem Zotify-Lauf wie bisher
            geloescht + neu geladen (der Archiv-Purge darf nicht parallel
            zum laufenden zotify passieren)."""
            reported = self._collect_reported_files({name})
            if not reported:
                return
            try:
                newly = self._verify_and_match(reported, st)
            except Exception as e:
                # Fehler VOR/IM Rename-/Tag-Schritt (die Pruefung selbst ist
                # pro Datei abgeschirmt): Datei unter ihrem AKTUELLEN Pfad
                # fuer den Post-Run-Batch vormerken — nicht unter dem
                # zotify-Namen, den gaebe es nach einem Rename nicht mehr.
                for p in reported:
                    if not st.is_settled(p) and os.path.isfile(st.current_path(p)):
                        pending_paths.add(st.current_path(p))
                self._log(t("Sofort-Verarbeitung von '{name}' fehlgeschlagen — wird nach dem Zotify-Lauf nachgeholt: {err}").format(
                    name=name, err=e))
                return
            for track in newly:
                remove_now(track)

        # Library-Duplikate SOFORT aus der Playlist nehmen (Einstellung
        # library_dedup_remove_from_playlist, Default an) — BEVOR zotify
        # startet, mit Verweis auf die Library-Datei. Nach einem User-Stop
        # keine Spotify-Mutation; scheitert der API-Call, uebernimmt der
        # End-Batch. Schalter aus: Duplikate bleiben in der Playlist und
        # werden nur per Archiv-Seed uebersprungen.
        remove_dups = bool(library_dups) and bool(Config().get(
            "library_dedup_remove_from_playlist",
            DEFAULTS["library_dedup_remove_from_playlist"],
        ))
        dup_pending: list[str] = []
        if remove_dups and cancel_check and cancel_check():
            dup_pending = list(library_dups.keys())
        elif remove_dups:
            self._log(t("{count} Library-Duplikat(e) werden aus der Playlist entfernt.").format(
                count=len(library_dups)))
            for tid, m in library_dups.items():
                if cancel_check and cancel_check():
                    dup_pending.append(tid)  # Stop: keine weitere Mutation
                    continue
                label = f"{m.get('artist', '')} - {m.get('title', '')}".strip(" -")
                try:
                    self._remove_from_playlist(sp, playlist_id, [tid])
                except Exception as e:
                    self._log(t("Playlist-Entfernung für {label} fehlgeschlagen — wird am Ende erneut versucht: {err}").format(
                        label=label, err=e), track=label)
                    dup_pending.append(tid)
                    continue
                removed_ids.append(tid)
                if _in_music_dir(m):
                    line = t("  [Playlist] {label} entfernt — bereits im Download-Ordner: {file}")
                else:
                    line = t("  [Playlist] {label} entfernt — bereits in Library: {file}")
                self._log(line.format(label=label, file=m.get("filename") or "?"), track=label)
                notify_removed([tid])
        # Was zotify in der Playlist noch vorfindet: alles ausser den gerade
        # entfernten Duplikaten. Davon haengt sein total ab (Early-Kill
        # "alle durch") — mit dem alten total schliefe zotify nach dem
        # letzten Track ~70s BULK_WAIT_TIME, weil processed nie total
        # erreicht. Offene Duplikate (dup_pending) sieht es noch und
        # ueberspringt sie per Archiv-Seed (zaehlt als SKIPPING).
        n_dups_removed = len(removed_ids)
        zotify_total = sum(1 for tr in playlist_tracks if tr["id"] not in removed_ids)
        open_dups = {tid: m for tid, m in library_dups.items() if tid not in removed_ids}
        # Bleibt nach Duplikaten (entfernt oder offen) kein Track uebrig?
        # Ueber IDs, nicht Listenlaenge: dieselbe ID kann doppelt in der
        # Playlist stehen.
        nothing_to_download = bool(library_dups) and not (
            {tr["id"] for tr in playlist_tracks} - set(removed_ids) - set(library_dups)
        )

        from musicautomate.core.zotify_config import seed_song_archive, unseed_song_archive
        # Verwaiste Seeds aus einem frueheren Crash/Kill IMMER zuerst
        # entfernen — die Library ist die einzige Wahrheit, nicht das Archiv
        # (loescht der User einen Track aus der Library, soll er beim
        # naechsten Run wieder geladen werden statt fuer immer geskippt).
        try:
            unseed_song_archive(log=self._log)
        except Exception as e:
            self._log(t("Zotify-Archiv-Unseed fehlgeschlagen (ignoriert): {err}").format(err=e))

        seeded = False
        try:
            if nothing_to_download:
                # Alle Tracks liegen schon in der Library — Zotify-Start
                # sparen. Bewusst OHNE Seeding: die Archiv-Seeds existieren
                # nur, damit ein LAUFENDES zotify Duplikate innerhalb einer
                # gemischten Playlist ueberspringt — laeuft zotify gar nicht,
                # braucht (und riskiert) es keine Archiv-Mutation.
                self._log(t("Alle {count} Tracks bereits in der Library — Zotify-Download übersprungen.").format(count=total))
                if progress_cb:
                    progress_cb(total, total)
            else:
                if open_dups:
                    try:
                        seeded = seed_song_archive(
                            [
                                {"id": tid, "artist": m["artist"], "title": m["title"], "path": m["path"]}
                                for tid, m in open_dups.items()
                            ],
                            log=self._log,
                        ) > 0
                    except Exception as e:
                        self._log(t("Zotify-Archiv-Seeding fehlgeschlagen (ignoriert): {err}").format(err=e))

                # Zotify Download — jeder fertige Track wird per on_downloaded
                # sofort verarbeitet und aus der Playlist entfernt.
                self._log(t("Starte Zotify Download..."))
                if progress_cb:
                    progress_cb(n_dups_removed, total)
                # GUI zaehlt weiter ueber die GANZE Playlist (entfernte
                # Duplikate gelten als erledigt), zotify ueber seinen Rest.
                self._run_zotify(cancel_check,
                                 progress_cb=(lambda c, _t: progress_cb(min(total, c + n_dups_removed), total)) if progress_cb else None,
                                 total=zotify_total,
                                 playlist_tracks=playlist_tracks,
                                 downloaded_names=downloaded_names,
                                 on_downloaded=on_downloaded)

                # Nachzuegler + Autofix (Vorfall 2026-09-06: zwei Downloads mit
                # voller Groesse, aber Nullbytes bzw. Ogg-Rohdaten im Audio —
                # Serato zeigte falsche Laufzeit / Ausrufezeichen). Dateien,
                # die der Sofortpfad nicht verarbeitet hat (Callback-Fehler,
                # Fake-Zotify in Tests), werden hier im Batch nachgezogen —
                # ihr Playlist-Remove folgt gesammelt am Ende. Beschaedigte
                # Dateien (aus beiden Pfaden) werden geloescht, aus dem
                # zotify-Archiv genommen und — nach der Rate-Limit-Pause —
                # erneut geladen; zotify ueberspringt die intakten Tracks
                # dabei per Archiv. Laeuft INNERHALB des Seed-Blocks, damit
                # Library-Duplikate auch beim Re-Download geskippt bleiben.
                rounds_left = MAX_REDOWNLOAD_ROUNDS
                while True:
                    reported = self._collect_reported_files(downloaded_names)
                    downloaded_names.clear()
                    reported |= {p for p in pending_paths if os.path.isfile(p) and not st.is_settled(p)}
                    pending_paths.clear()
                    pending_remove.extend(
                        tr["id"] for tr in self._verify_and_match(reported, st)
                    )
                    # .tmp/.log-Reste erst jetzt — zotify ist beendet, die
                    # .tmp des naechsten Tracks kann nicht mehr betroffen sein.
                    # Ein Versuch je Datei, ohne Warten: das finally raeumt
                    # (mit Warten) nach.
                    self._cleanup(retry=False)

                    if not st.corrupt_now:
                        break
                    corrupt_now = st.corrupt_now
                    st.corrupt_now = []
                    deleted, stuck = self._discard_corrupt_files(corrupt_now, cancel_check=cancel_check)
                    st.leftover_corrupt.update(p for p, _n, _m, _r in stuck)
                    if not deleted or rounds_left <= 0 or (cancel_check and cancel_check()):
                        # Ohne geloeschte Datei ist ein Re-Download sinnlos:
                        # zotify sieht die Datei und skippt (FILE ALREADY EXISTS).
                        break
                    rounds_left -= 1
                    self._log(t("{count} beschädigte(r) Download(s) — erneuter Versuch {round}/{max} nach der Rate-Limit-Pause...").format(
                        count=len(deleted), round=MAX_REDOWNLOAD_ROUNDS - rounds_left, max=MAX_REDOWNLOAD_ROUNDS))
                    if not self._wait_rate_limit_gap(cancel_check):
                        break
                    # Progressbar im Retry NICHT zuruecklaufen lassen: zotify
                    # zaehlt wieder von 0 (SKIPPING-Zeilen fuer die noch
                    # gelisteten, fertigen Tracks) — die Bar bleibt auf N/N.
                    # total fuer den Early-Kill: zotify liest die Playlist
                    # NEU — die sofort entfernten Tracks sieht es nicht mehr.
                    # Mit dem alten total wuerde "alle durch" nie erreicht
                    # und zotify nach dem letzten Track ~70s BULK_WAIT_TIME
                    # schlafen, bevor es von selbst endet.
                    self._run_zotify(cancel_check,
                                     progress_cb=(lambda _c, tot: progress_cb(total, total)) if progress_cb else None,
                                     total=max(0, total - len(removed_ids)),
                                     playlist_tracks=playlist_tracks,
                                     downloaded_names=downloaded_names,
                                     on_downloaded=on_downloaded)
        finally:
            # Seeds nach dem Run wieder entfernen (auch bei Exception) —
            # sonst blieben die Duplikate dauerhaft im Archiv haengen.
            if seeded:
                try:
                    unseed_song_archive(log=self._log)
                except Exception as e:
                    self._log(t("Zotify-Archiv-Unseed fehlgeschlagen (ignoriert): {err}").format(err=e))
            # .tmp/.log-Reste IMMER wegraeumen: auch wenn zotify gar nicht lief
            # (alle Tracks Library-Duplikate) und auch, wenn der Lauf mit einer
            # Exception endet (30.11.2026: es lagen wieder mehrere zotify-Logs herum).
            # Nach einem Stop nicht auf gesperrte Reste warten.
            stuck = self._cleanup_leftovers(retry=not (cancel_check and cancel_check()))

        if stuck:
            self._log(t("{count} Zotify-Rest(e) (.log/.tmp) im Musik-Ordner gesperrt — wird beim nächsten Lauf erneut versucht.").format(
                count=len(stuck)))

        # Autofix-Bilanz: was einmal beschaedigt war und nach dem Re-Download
        # als intakt vorliegt, zaehlt als repariert; der Rest wurde geloescht
        # (oder liegt gesperrt noch da) und bleibt in der Playlist.
        good_keys = {st.file_keys.get(p, os.path.basename(p).lower()) for p in st.good_files}
        still_bad = [k for k in st.corrupt_seen if k not in good_keys]
        stats["corrupt"] = len(still_bad)
        stats["redownloaded"] = len(st.corrupt_seen) - len(still_bad)
        if stats["redownloaded"]:
            self._log(t("{count} beschädigte(r) Download(s) durch erneutes Laden repariert.").format(count=stats["redownloaded"]))
        n_deleted_bad = len(still_bad) - len(st.leftover_corrupt)
        if n_deleted_bad > 0:
            self._log(t("{count} Download(s) blieben beschädigt und wurden gelöscht — die Tracks bleiben in der Playlist für den nächsten Lauf.").format(count=n_deleted_bad))
        if st.leftover_corrupt:
            self._log(t("{count} beschädigte(r) Download(s) konnte(n) nicht gelöscht werden und liegen noch im Musik-Ordner — bitte manuell löschen.").format(count=len(st.leftover_corrupt)))

        new_files = set(st.good_files)
        files_after = set(glob.glob(os.path.join(self._music_dir, "*.mp3")))
        foreign = files_after - files_before - new_files - st.leftover_corrupt
        if foreign:
            if cancel_check and cancel_check():
                # Nach einem Abbruch kann der Diff auch FERTIGE Zotify-Files
                # enthalten, deren DOWNLOADED-Zeile durch den Kill nie ankam
                # (zotify schreibt die finale Datei + Archiv VOR dem Print) —
                # hier also keine "extern reingelegt"-Behauptung.
                self._log(t("{count} nicht zugeordnete neue Datei(en) im Musik-Ordner — bei Abbruch können sie auch aus dem gestoppten Zotify-Download stammen. Bleiben unangetastet.").format(count=len(foreign)))
            else:
                self._log(t("{count} Datei(en) während des Runs extern in den Musik-Ordner gelegt — bleiben unangetastet und zählen nicht als Download.").format(count=len(foreign)))

        stats["downloaded"] = len(new_files)
        if not new_files:
            self._log(t("Keine neuen Dateien heruntergeladen."))

        # Library-Duplikate, die oben nicht sofort entfernt werden konnten
        # (API-Fehler) bzw. wegen eines Stops zurueckgehalten wurden.
        dup_remove: list[str] = dup_pending

        # End-Batch: Nachzuegler aus dem Batch-Pfad, fehlgeschlagene
        # Sofort-Removes und offene Library-Duplikate — ohne das, was der
        # Sofortpfad schon entfernt hat.
        seen_ids = set(removed_ids)
        batch: list[str] = []
        for tid in pending_remove + dup_remove:
            if tid not in seen_ids:
                seen_ids.add(tid)
                batch.append(tid)

        if batch:
            # Nach einem User-Stop die Tracks NICHT aus der Remote-Playlist
            # entfernen — ein expliziter Abbruch soll keine weitere
            # irreversible Spotify-Mutation ausloesen. Was der Sofortpfad vor
            # dem Stop schon entfernt hat, bleibt entfernt (die Dateien sind
            # geladen und verifiziert). Umbenennen/Taggen der schon
            # geladenen Files lief oben bereits durch (gewollt).
            if cancel_check and cancel_check():
                loaded_removed = [tid for tid in removed_ids if tid not in library_dups]
                dups_removed = len(removed_ids) - len(loaded_removed)
                if loaded_removed:
                    self._log(t("Download abgebrochen — {count} vor dem Stop geladene Track(s) sind bereits aus der Playlist entfernt, weitere Playlist-Änderungen unterbleiben.").format(count=len(loaded_removed)))
                elif dups_removed:
                    self._log(t("Download abgebrochen — {count} Library-Duplikat(e) sind bereits aus der Playlist entfernt, weitere Playlist-Änderungen unterbleiben.").format(count=dups_removed))
                else:
                    self._log(t("Download abgebrochen — Playlist nicht verändert."))
            else:
                if dup_remove:
                    self._log(t("{count} Library-Duplikat(e) werden aus der Playlist entfernt.").format(count=len(dup_remove)))
                try:
                    self._remove_from_playlist(sp, playlist_id, batch)
                except Exception as e:
                    # Der Download selbst ist fertig — ein API-Fehler hier
                    # darf weder stats noch Zusammenfassung verschlucken.
                    self._log(t("Playlist-Entfernung am Ende fehlgeschlagen — {count} Track(s) bleiben in der Playlist: {err}").format(
                        count=len(batch), err=e))
                else:
                    self._log(t("{count} Track(s) aus Playlist entfernt.").format(count=len(batch)))
                    removed_ids.extend(batch)
                    notify_removed(batch)

        stats["removed"] = len(removed_ids)
        return stats

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_playlist_id(url):
        # Gemeinsamer Kern (core/spotify_playlist): URL- und URI-Form,
        # None -> Aufrufer loggt klare Fehlermeldung.
        return extract_playlist_id(url)

    def _get_playlist_tracks(self, sp, playlist_id):
        # Gemeinsamer Kern (core/spotify_playlist): liefert die Felder fuer
        # die GUI-Ansicht (Laenge + Cover) und den Artist-Watcher (Artist-
        # IDs). Bleibt als Methode, damit Tests sie weiterhin patchen koennen.
        return fetch_playlist_tracks(sp, playlist_id)

    def _check_library_duplicates(self, playlist_tracks, dedup_cb=None, cancel_check=None) -> dict:
        """Zentraler Library-Abgleich: matcht ALLE Playlist-Tracks in einem
        Batch gegen die Library (LibraryIndex, Dateinamen-basiert).

        Returns: {track_id: match_info} — leer wenn deaktiviert, abgebrochen
        oder ohne Treffer. Bei Abbruch bewusst leer, damit niemals auf einem
        unvollstaendigen Abgleich Skip-/Remove-Entscheidungen basieren.
        """
        cfg = Config()
        if not cfg.get("library_dedup_enabled", DEFAULTS["library_dedup_enabled"]):
            return {}

        index = LibraryIndex(log=self._log)
        self._log(t("Library-Abgleich: scanne Library..."))
        # Sofort auf die Abgleich-Phase umschalten (0/N) — der Library-Walk
        # selbst hat keine Ticks und kann auf einem Netzlaufwerk dauern; ohne
        # diesen Initial-Tick zeigte die GUI solange den alten Status.
        if dedup_cb:
            dedup_cb(0, len(playlist_tracks))
        n_files = index.scan(cancel_check=cancel_check)
        if cancel_check and cancel_check():
            return {}
        if not n_files:
            self._log(t("Library-Abgleich: keine Library-Dateien indexiert — Abgleich übersprungen."))
            return {}

        self._log(t("Library-Abgleich: {files} Library-Dateien — gleiche {tracks} Playlist-Tracks ab...").format(
            files=n_files, tracks=len(playlist_tracks),
        ))
        dups = index.match_tracks(
            playlist_tracks, progress_cb=dedup_cb, cancel_check=cancel_check,
        )
        if cancel_check and cancel_check():
            return {}

        for match in dups.values():
            if _in_music_dir(match):
                line = t("  Bereits im Download-Ordner: {artist} - {title} -> {file} (Score {score})")
            else:
                line = t("  Bereits in Library: {artist} - {title} -> {file} (Score {score})")
            self._log(line.format(
                artist=match["artist"], title=match["title"],
                file=match["filename"], score=f"{match['score']:.0f}",
            ), track=f"{match['artist']} - {match['title']}".strip(" -"))
        if dups:
            self._log(t("Library-Abgleich: {dupes} von {tracks} Tracks bereits in der Library — werden beim Download übersprungen.").format(
                dupes=len(dups), tracks=len(playlist_tracks),
            ))
        else:
            self._log(t("Library-Abgleich: keine Duplikate — alle {tracks} Tracks werden geladen.").format(
                tracks=len(playlist_tracks),
            ))
        return dups

    def ensure_logged_in(self, cancel_check=None) -> bool:
        """Stellt sicher, dass eine credentials.json existiert. Fehlt sie, wird
        der headless OAuth-Erstlogin (Browser) durchgefuehrt. Gibt True zurueck,
        wenn am Ende Credentials vorliegen.

        Wird sowohl beim Oeffnen der Download-Page (damit der Login passiert,
        sobald das Modul offen ist — nicht erst beim Download-Start) als auch
        vom Silent-Download-Pfad aufgerufen. Egal welcher zuerst kommt: es wird
        hoechstens einmal eingeloggt (credentials.json-Check vorab).
        """
        from musicautomate.core.zotify_config import (
            credentials_from_own_client_id, zotify_credentials_path,
        )
        cred_path = zotify_credentials_path()
        if cred_path.exists():
            # Zugangsdaten aus einem frueheren Login MIT eigener Client-ID:
            # zotify nimmt dann immer diese (config.py:680-687), Spotify lehnt
            # sie fuer Downloads seit August 2026 ab. Nur erklaeren, nie von
            # selbst loeschen; einmal je Downloader.
            if not getattr(self, "_own_client_hint_done", False) and credentials_from_own_client_id(cred_path):
                self._own_client_hint_done = True
                self._log(t("Die zotify-Zugangsdaten stammen von einem Login mit eigener Client-ID. Solche Zugangsdaten lehnt Spotify für Downloads seit August 2026 ab. Schlägt der Download fehl: {path} löschen und den Download neu starten — MusicAutomate meldet zotify dann ohne eigene Client-ID an.").format(path=cred_path))
            return True
        self._interactive_first_login(cancel_check)
        return zotify_credentials_path().exists()

    def _interactive_first_login(self, cancel_check=None):
        """Headless OAuth-Login fuer den Erstlauf, wenn credentials.json fehlt.

        In dieser Zotify-Version ist der Login rein Browser-basiert (OAuth
        PKCE mit localhost-Callback auf Port 4381) — es gibt KEINE stdin-
        Eingabe von Username/Passwort mehr (siehe Zotify.login -> librespot
        OAuth.flow). Darum brauchen wir kein sichtbares Konsolen-Fenster:

          * zotify wird als stiller Subprozess gestartet — WICHTIG: OHNE
            URL-Argument. Kein URL == kein Download. GENAU DAS war der Bug
            vorher: die Playlist-URL wurde an den Login-Call uebergeben,
            weshalb der Download sofort in der Shell lossprang.
          * Der Login passiert in Zotify.configure() VOR client(); dabei wird
            credentials.json geschrieben. zotify printet die OAuth-Login-URL
            nach stdout — die fangen wir ab und oeffnen sie im Browser.
          * Mangels Modus liefe zotify danach in einen interaktiven Such-
            Prompt. Den fangen wir doppelt ab: stdin=DEVNULL laesst input()
            mit EOFError aussteigen, und sobald credentials.json auf der
            Platte liegt beenden wir den Prozess ohnehin.

        Ergebnis: garantiert kein Download, kein Konsolen-Fenster, ein
        Browser-Klick. Der eigentliche Playlist-Download laeuft anschliessend
        im Silent-Pfad von _run_zotify (Log-Panel).
        """
        import threading
        import webbrowser
        from musicautomate.core.zotify_config import (
            write_zotify_config, zotify_credentials_path,
        )

        self._log("=" * 60)
        self._log(t("Zotify-Erstlogin: noch keine credentials.json vorhanden."))
        self._log(t("Es öffnet sich gleich dein Browser für den Spotify-Login."))
        self._log("=" * 60)

        # Config vorab schreiben, damit ROOT_PATH + Credentials-Location schon
        # beim Login stimmen (der Silent-Pfad schreibt sie danach eh nochmal).
        # Nicht fatal wenn es fehlschlaegt — zotify legt sonst eine Default-
        # config an.
        try:
            write_zotify_config(log=self._log)
        except Exception as e:
            self._log(t("Zotify-Config konnte nicht geschrieben werden: {err}").format(err=e))

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        # ffmpeg an PATH — Login braucht es nicht, schadet aber nicht (gleicher
        # Workaround wie im Silent-Pfad, falls zotify es doch anfasst).
        ffmpeg_exe = resolve_executable_path("ffmpeg_path")
        if ffmpeg_exe:
            env["PATH"] = os.path.dirname(ffmpeg_exe) + os.pathsep + env.get("PATH", "")

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        # Gleiche Executable-Aufloesung wie der Silent-Pfad: der zotify-Shim
        # (pipx/console-script) hat den richtigen venv-Python eingebacken — wir
        # brauchen also weder python_path noch einen Helper.
        zotify_cmd = resolve_executable_path("zotify_path") or "zotify"

        try:
            proc = subprocess.Popen(
                # KEIN URL-Argument -> kein Download. Und NIE eine eigene
                # Client-ID (05.12.2026): ein Login damit speichert
                # OAuth-Zugangsdaten dieser App (zotify 0.17.3 config.py:715-727),
                # die Spotify fuer Downloads seit August 2026 ablehnt — wer
                # bis 1.14 seine Spotify-Client-ID eintrug, bevor zotify
                # eingeloggt war, konnte danach nichts laden.
                [zotify_cmd, "--no-splash"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
                env=env,
            )
        except OSError as e:
            self._log(t("Zotify nicht startbar: {err}").format(err=e))
            return
        # self._proc setzen, damit der GUI-Cancel-Button (DownloadWorker.cancel
        # -> Downloader.kill) auch den Login-Prozess sauber abraeumt.
        self._proc = proc

        # stdout in einem Reader-Thread leeren (sonst laeuft die Pipe voll und
        # zotify blockiert): Zeilen ins Log, Login-URL abfangen + Browser
        # oeffnen. Der Hauptthread pollt parallel auf credentials.json / cancel
        # / Timeout, damit Cancel auch waehrend des langen Browser-Logins
        # reagiert (sonst haengt zotify ewig im run_callback_server).
        url_re = re.compile(r'(https://accounts\.spotify\.com/authorize\?\S+)')
        browser_opened = {"done": False}

        # Nach erfolgtem OAuth-Login laeuft zotify mangels Modus in einen
        # interaktiven Such-Prompt und stirbt dort sofort mit EOFError, weil
        # stdin=DEVNULL ist (siehe Docstring). Das ist ERWARTET — der Prozess
        # wird ohnehin gekillt sobald credentials.json da ist. Diese Tail-
        # Zeilen (NO MODE SELECTED / Enter search / Traceback / EOFError) NICHT
        # ins Log kippen: ein erfolgreicher Login sah dadurch aus wie ein
        # Absturz. Echte Fehler VOR dem Login (kein solcher Marker) bleiben
        # sichtbar.
        def _pump_stdout():
            suppress_tail = False
            try:
                for line in proc.stdout:
                    clean = _ANSI_RE.sub('', line.rstrip("\r\n")).strip()
                    if not clean or _SPINNER_RE.match(clean):
                        continue
                    m = url_re.search(clean)
                    if m and not browser_opened["done"]:
                        browser_opened["done"] = True
                        url = m.group(1)
                        self._log(t("Öffne Spotify-Login im Browser..."))
                        self._log(t("Falls sich nichts öffnet, diesen Link manuell aufrufen:"))
                        self._log(url)
                        try:
                            webbrowser.open(url, new=2)
                        except Exception:
                            pass
                        continue
                    if suppress_tail:
                        continue
                    if ("NO MODE SELECTED" in clean
                            or "Enter search" in clean
                            or clean.startswith("Traceback")):
                        suppress_tail = True
                        continue
                    self._log(t("[Zotify-Login] {line}").format(line=clean))
            except Exception:
                pass

        reader = threading.Thread(target=_pump_stdout, daemon=True)
        reader.start()

        cred_path = zotify_credentials_path()
        creds_seen_at = None
        deadline = time.time() + 300  # 5-Min-Hard-Timeout gegen haengenden Login

        while proc.poll() is None:
            if cancel_check and cancel_check():
                self.kill()
                self._log(t("Zotify-Login abgebrochen."))
                return
            if time.time() > deadline:
                self.kill()
                self._log(t("Zotify-Login Timeout (5 Min) — abgebrochen."))
                return
            if cred_path.exists():
                # credentials.json ist da -> Login durch. Kurz settlen lassen
                # (vollstaendiger Write), dann Prozess beenden, falls er nicht
                # ohnehin gleich am Such-Prompt per EOFError aussteigt.
                if creds_seen_at is None:
                    creds_seen_at = time.time()
                    self._log(t("Login erkannt — schließe Zotify-Vorgang ab."))
                elif time.time() - creds_seen_at > 2:
                    self.kill()
                    break
            time.sleep(0.3)

        reader.join(timeout=2)

        if not cred_path.exists():
            self._log(t("credentials.json wurde nicht angelegt — Login fehlgeschlagen oder abgebrochen."))
            return

        self._log(t("Zotify-Login erfolgreich, credentials.json angelegt."))

    def _run_zotify(self, cancel_check=None, progress_cb=None, total=0, playlist_tracks=None,
                    downloaded_names=None, on_downloaded=None):
        # on_downloaded: optionaler Callable(name) — wird SOFORT pro Zotify-
        # '###   DOWNLOADED: "..."'-Zeile mit dem Dateinamen gerufen (Sofort-
        # pfad von run(): pruefen, matchen, aus der Playlist entfernen).
        # downloaded_names: optionales Out-Set — nimmt die Dateinamen auf, die
        # NICHT per Callback verarbeitet wurden (kein Callback, oder Callback
        # hat geworfen), ueber alle Versuche hinweg. run() holt sie im Batch
        # nach. Zusammen sind Callback + Set die einzige Quelle der Wahrheit
        # dafuer, was dieser Run geladen hat.
        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW

        # Pre-Check: Wenn credentials.json fehlt, erst headless einloggen
        # (Browser-OAuth, kein Fenster, KEINE URL -> kein Download). Erst
        # danach faellt der Flow durch in den Silent-Pfad unten, der die
        # Playlist-URL mit CREATE_NO_WINDOW laedt — zotify-Output landet im
        # Log-Panel statt in einer Shell.
        from musicautomate.core.zotify_config import (
            write_zotify_config, sanitize_song_archives, patch_zotify_type_dispatch,
            patch_zotify_bulk_wait_jitter,
        )
        if not self.ensure_logged_in(cancel_check):
            # Login fehlgeschlagen oder vom User abgebrochen
            return
        # Eingeloggt — weiter im Silent-Pfad

        # Silent path: Config IMMER vor dem Run schreiben — Format,
        # Quality, Skip-Existing, OUTPUT-Template, Archive-Location werden
        # so jedesmal mit den aktuellen Settings refresht.
        try:
            write_zotify_config(log=self._log)
        except Exception as e:
            self._log(t("Zotify-Config konnte nicht geschrieben werden: {err}").format(err=e))

        # Beschädigte .song_archive/.song_ids reparieren, sonst crasht zotify
        # mit UnicodeDecodeError in check_skippable BEVOR der erste Track laedt.
        try:
            sanitize_song_archives(log=self._log)
        except Exception as e:
            self._log(t("Zotify-Archiv-Sanitize fehlgeschlagen (ignoriert): {err}").format(err=e))

        # zotify >= 0.17 crasht in api.py::parse_relatives (Googolplexed-zotify
        # Issue #226), sobald Spotify einen unbekannten content-`type` liefert —
        # betrifft JEDEN Download. Defensiver, idempotenter On-Disk-Patch der
        # installierten api.py (gleiches Prinzip wie der Archiv-Sanitize oben).
        try:
            patch_zotify_type_dispatch(
                zotify_exe=resolve_executable_path("zotify_path"), log=self._log,
            )
        except Exception as e:
            self._log(t("zotify-Patch fehlgeschlagen (ignoriert): {err}").format(err=e))

        # Pro-Track-Zufallspause: zotify wartet sonst nach JEDEM Track exakt
        # BULK_WAIT_TIME (fixes, erkennbares Muster). Wir addieren pro Track
        # einen Zufallswert (zotify_config._ZOTIFY_JITTER_MIN.._MAX Sekunden)
        # auf die Basis -> Wartezeit variiert je Track. Idempotenter,
        # self-healing On-Disk-Patch (wie der #226-Patch oben).
        try:
            patch_zotify_bulk_wait_jitter(
                zotify_exe=resolve_executable_path("zotify_path"), log=self._log,
            )
        except Exception as e:
            self._log(t("zotify-Jitter-Patch fehlgeschlagen (ignoriert): {err}").format(err=e))

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        # Stdout unbuffered damit Zeilen sofort durchkommen und nicht erst
        # nach Zotifys 70-Sekunden-Pausen im Log erscheinen.
        env["PYTHONUNBUFFERED"] = "1"
        # zotify ruft ffmpeg via ffmpy ohne explizites executable-Argument auf
        # — ffmpy sucht stur in PATH. Wenn MusicAutomate ffmpeg per
        # Tool-Bootstrap unter %APPDATA%/MusicAutomate/tools/ffmpeg/ installiert
        # hat, ist es nicht im System-PATH. zotify catched
        # FFExecutableNotFoundError dann silent, ueberspringt das Transcoding,
        # haelt die Datei als .ogg, schreibt aber Tags via mp3-Pfad — bricht
        # mit "OggVCommentDict has no attribute 'add'". Wir haengen den
        # ffmpeg-Ordner an PATH dran NUR fuer diesen Subprocess.
        ffmpeg_exe = resolve_executable_path("ffmpeg_path")
        if ffmpeg_exe:
            ffmpeg_dir = os.path.dirname(ffmpeg_exe)
            env["PATH"] = ffmpeg_dir + os.pathsep + env.get("PATH", "")

        max_attempts = 3
        attempt = 0
        rate_limit_retried = False  # ein 429 wird genau einmal mit Backoff retryt
        # `processed` wird pro Versuch im Reset-Block unten neu auf 0 gesetzt.

        while attempt < max_attempts:
            attempt += 1
            if cancel_check and cancel_check():
                self._log(t("Download abgebrochen."))
                return

            if attempt > 1:
                self._log(t("Zotify Versuch {attempt}/{max}...").format(attempt=attempt, max=max_attempts))

            # Wenn der User in den Settings einen expliziten Zotify-Pfad
            # hinterlegt hat (oder Auto-Detection einen findet), nutze den —
            # sonst bleibt es beim PATH-Lookup.
            zotify_cmd = resolve_executable_path("zotify_path") or "zotify"
            # Ohne eigene Client-ID: zotify 0.17.3 nimmt fuer die Sitzung die
            # aus den gespeicherten Zugangsdaten oder gar keine
            # (config.py:680-691), eine mitgegebene aendert nichts. Die zwei
            # Einstellungen dafuer sind am 05.12.2026 entfernt worden
            # (Begruendung: core/config.py bei zotify_bulk_wait_time).
            self._proc = subprocess.Popen(
                [zotify_cmd, self._playlist_url],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,  # Line-buffered — reduziert Latenz beim Lesen
                creationflags=creationflags,
                env=env,
            )
            proc = self._proc
            saw_download_progress = False
            saw_rate_limit = False  # Spotify-429 in dieser Iteration gesehen?
            tb_suppressed_429 = False  # zotifys 429-Folge-Traceback unterdruecken
            last_total_pct = -1  # Dedup fuer "Total Progress: X%|..." Zeilen
            last_track_key = (None, -1)  # Dedup fuer "Track Name: X%|..." Zeilen
            # Track-Kontext fuer den Track-Filter im LogPanel: zotify laedt
            # sequenziell — Zeilen zwischen zwei Track-Progress-Zeilen gehoeren
            # zum zuletzt gesehenen Track. Nach DOWNLOADED/SKIPPING wird der
            # Kontext geleert (naechste Zeilen sind global oder naechster Track).
            current_track = ""
            # Playlist-Track-ID des gerade ladenden Tracks (track_state_cb
            # "active") — nur bei Wechsel melden, nicht pro Progress-Zeile.
            active_id = None
            # Pro Versuch zuruecksetzen: auf dem Retry-Pfad re-emittiert Zotify
            # (SKIP_EXISTING=True) fuer jeden bereits geladenen Track eine
            # SKIPPING-Zeile. Ohne Reset summiert sich `processed` ueber Versuche
            # und der "processed >= total"-Early-Kill unten wuerde Zotify killen,
            # waehrend es noch die fertigen Tracks ueberspringt — die wirklich
            # fehlenden Tracks wuerden nie nachgeladen.
            processed = 0  # Anzahl erledigter Tracks (downloaded + skipped)
            # Lesezeitpunkt der letzten DOWNLOADED-Zeile = Beginn von zotifys
            # Pause; die folgende PAUSED-Zeile verbraucht ihn (Countdown-Anker).
            pause_anchor = None

            for line in proc.stdout:
                line = line.rstrip("\n\r")
                if not line:
                    continue
                # Strip ANSI escape sequences
                clean = _ANSI_RE.sub('', line).strip()
                if not clean:
                    continue
                # Jede neue zotify-Zeile heisst: die Pause ist vorbei.
                self._stop_pause_countdown()

                # Track-Zuordnung dieser Zeile — Default: laufender Kontext.
                line_track = current_track

                # Spotify-429-Signatur merken: zotify crasht gleich danach mit
                # KeyError 'id' (es parst den 429-Error-Body nicht). Steuert die
                # Retry-Entscheidung unten — das ist KEIN "Bug/Config-Fehler".
                if "429" in clean or "rate limit" in clean.lower():
                    saw_rate_limit = True

                # Track-Completion erkennen: Zotify schreibt
                #   "###   DOWNLOADED: ..."  wenn Track fertig ist
                #   "###   SKIPPING:   ..."  wenn Track nicht verfuegbar
                # Dann progress_cb aufrufen.
                if "DOWNLOADED:" in clean or "SKIPPING:" in clean:
                    marker = "DOWNLOADED:" if "DOWNLOADED:" in clean else "SKIPPING:"
                    name_part = clean.split(marker, 1)[1].strip(" #").strip()
                    # Zotify quotet den Namen und haengt ggf. einen Grund an:
                    #   SKIPPING: "Song" (SONG IS UNAVAILABLE)
                    #   SKIPPING: "Song" (TRACK DOWNLOADED PREVIOUSLY)
                    #   SKIPPING: "Song" (SONG ALREADY EXISTS)
                    skip_reason = ""
                    if name_part.startswith('"') and '"' in name_part[1:]:
                        end = name_part.index('"', 1)
                        skip_reason = name_part[end + 1:].strip(" ()").upper()
                        name_part = name_part[1:end]
                    # Playlist-Label > laufender Track-Kontext > Rohname —
                    # DOWNLOADED nennt oft den Dateinamen, der nicht aufs
                    # Playlist-Label matcht; dann gehoert die Zeile zum gerade
                    # laufenden Track.
                    line_track = (self._resolve_track_label(name_part, playlist_tracks)
                                  or current_track or name_part)
                    prev_track = current_track
                    current_track = ""  # Track fertig — Folgezeilen nicht mehr zuordnen
                    active_id = None
                    if marker == "SKIPPING:":
                        # Grund unterscheiden: "DOWNLOADED PREVIOUSLY"/"ALREADY
                        # EXISTS" (Archiv-/Dateitreffer eines frueheren Laufs)
                        # ist kein Fehler -> grau; alles andere (UNAVAILABLE,
                        # DOWNLOAD ERROR) -> rot. Auf dem Retry-Pfad meldet
                        # zotify auch fertige/geseedete Tracks als SKIPPING —
                        # deren done/skip-Zustand bleibt (_notify_state).
                        entry = (self._resolve_track(name_part, playlist_tracks)
                                 or self._resolve_track(prev_track, playlist_tracks))
                        if entry is not None:
                            state, label = self._classify_skip_reason(skip_reason)
                            self._notify_state(entry.get("id"), state, label, weak=(state == "skip"))
                    processed += 1
                    if progress_cb and total:
                        progress_cb(min(processed, total), total)
                    # Die Zotify-Zeile VOR der Sofort-Verarbeitung loggen,
                    # damit Match-/Playlist-Zeilen im Log hinter DOWNLOADED
                    # stehen (und nie vom 429-Traceback-Filter unten
                    # verschluckt werden).
                    self._log(t("[Zotify] {line}").format(line=clean), track=line_track)
                    if marker == "DOWNLOADED:":
                        self._last_download_ts = time.monotonic()
                        # Ab JETZT schlaeft zotify (PAUSED folgt direkt auf
                        # DOWNLOADED) — der Countdown zaehlt ab hier, nicht ab
                        # dem Lesen der PAUSED-Zeile nach der Sofort-Verarbeitung.
                        pause_anchor = self._last_download_ts
                        # Sofortpfad: Datei UND Archiv sind jetzt fertig
                        # (Reihenfolge in zotify/api.py 0.17.3, verifiziert:
                        # convert (finale MP3 am Zielpfad) -> Archiv-Update ->
                        # tags+cover -> "Downloaded" PRINT -> SLEEP). Waehrend
                        # zotify BULK_WAIT_TIME schlaeft, wird die Datei
                        # geprueft, gematcht und der Track aus der Playlist
                        # genommen — der Sleep ist dafuer mehr als genug Zeit,
                        # und selbst ohne Pause (eigener Rate-Bucket) blockiert
                        # zotify hoechstens kurz auf seiner stdout-Pipe.
                        self._dispatch_downloaded(name_part, downloaded_names, on_downloaded)
                    # Zotify wartet nach JEDEM Track BULK_WAIT_TIME (~70s),
                    # auch nach dem letzten — der Sleep sitzt in
                    # download_track() selbst und prueft nicht "letzter Track?"
                    # Wir killen Zotify sobald alle Tracks durch sind.
                    # Sehen wir den Print, sind Datei UND Archiv sicher fertig.
                    # Die 3s Grace lassen restliches Aufräumen durchlaufen,
                    # bevor wir killen — das spart immer noch ~67s.
                    if total and processed >= total:
                        self._log(t("[Zotify] Alle Tracks durch — beende Subprocess statt ~70s BULK_WAIT_TIME abzuwarten (3s Grace für Archive-Update)."))
                        for _ in range(30):
                            if cancel_check and cancel_check():
                                break
                            time.sleep(0.1)
                        self.kill()
                        return
                    if cancel_check and cancel_check():
                        self.kill()
                        self._log(t("Download abgebrochen."))
                        return
                    continue

                # Pause zwischen zwei Tracks: zotify meldet die (gejitterte)
                # Dauer EINMAL und schweigt dann — ab hier zaehlt ein eigener
                # Thread live im Log herunter (Statuszeile, in-place).
                pause_match = _PAUSE_RE.search(clean)
                if pause_match:
                    self._log(t("[Zotify] {line}").format(line=clean), track=line_track)
                    try:
                        pause_secs = float(pause_match.group(1))
                    except ValueError:
                        pause_secs = 0.0
                    if pause_secs > 0:
                        self._start_pause_countdown(pause_secs, started_at=pause_anchor)
                    # Der Anker gehoert zu genau dieser Pause.
                    pause_anchor = None
                    continue

                # Drop spinner animation frames
                if _SPINNER_RE.match(clean):
                    continue

                # tqdm-Progress-Zeilen filtern + deduplizieren.
                tqdm_match = _TQDM_RE.search(clean)
                if tqdm_match:
                    saw_download_progress = True
                    pct = int(tqdm_match.group(1))
                    if "Total Progress" in clean:
                        # Total Progress: nur loggen wenn sich Prozentsatz
                        # geaendert hat (kein Spam von "0%" bei jedem Update).
                        if pct == last_total_pct:
                            continue
                        last_total_pct = pct
                        line_track = ""  # globale Zeile, kein Track-Kontext
                    else:
                        # Track-Level Progress: nur 25/50/75% und dedup pro Track.
                        # Greedy bis zum LETZTEN ":" vor der Prozentzahl — der
                        # Titel selbst darf Doppelpunkte enthalten ("Opus: Part 2").
                        name_match = re.match(r'(.*):\s*\d+%\|', clean)
                        track_name = name_match.group(1).strip() if name_match else ""
                        if track_name:
                            current_track = (self._resolve_track_label(track_name, playlist_tracks)
                                             or track_name)
                            line_track = current_track
                            entry = self._resolve_track(track_name, playlist_tracks)
                            tid = entry.get("id") if entry else None
                            if tid and tid != active_id:
                                active_id = tid
                                self._notify_state(tid, "active", t("Läuft"))
                        if pct % 25 != 0:
                            continue
                        key = (track_name, pct)
                        if key == last_track_key:
                            continue
                        last_track_key = key

                # Nach einem 429 crasht zotify mit einem KeyError-Traceback
                # (es parst den Error-Body nicht). Dieser Python-Traceback ist
                # reines Rauschen ueber der klaren 429-Meldung unten — bei
                # erkanntem Rate-Limit unterdruecken. Echte Nicht-429-Tracebacks
                # bleiben sichtbar.
                if saw_rate_limit and (tb_suppressed_429 or clean.startswith("Traceback")):
                    tb_suppressed_429 = True
                    continue

                self._log(t("[Zotify] {line}").format(line=clean), track=line_track)
                if cancel_check and cancel_check():
                    self.kill()
                    self._log(t("Download abgebrochen."))
                    return

            self._stop_pause_countdown()
            proc.wait()

            if proc.returncode == 0:
                self._log(t("Alle Downloads abgeschlossen."))
                return

            # Spotify-Rate-Limit: zotify meldet HTTP 429 — oder, bei JEDEM
            # verweigerten Audio-Schluessel, "MAY BE CAUSED BY RATE LIMITS"
            # (zotify 0.17.3 config.py:949-951); beides setzt saw_rate_limit.
            # Wessen Limit es ist, laesst sich hier nicht sagen. Bei 429
            # crasht zotify (KeyError 'id', weil es den Error-Body nicht
            # abfaengt). Das ist KEIN Bug/Config-Fehler:
            # ein einmaliger 30s-Backoff kann ein kurzes Limit-Fenster
            # ueberbruecken; bei Dauerblock geben wir mit klarer Meldung auf
            # (laesst sich nicht wegretryen).
            if saw_rate_limit and not saw_download_progress:
                if rate_limit_retried:
                    self._log(t("Spotify-Rate-Limit — zotify hat nichts geladen (HTTP 429, oder der Audio-Schlüssel wurde verweigert). Bitte später (Minuten bis Stunde) erneut versuchen."))
                    return
                rate_limit_retried = True
                self._log(t("Spotify-Rate-Limit (429) — warte 30s und versuche EINMAL erneut..."))
                for left in range(30, 0, -1):
                    if cancel_check and cancel_check():
                        return
                    self._log(TRANSIENT_PREFIX + t("Spotify-Rate-Limit (429): erneuter Versuch in {left}s").format(left=left))
                    time.sleep(1)
                continue

            # Wenn Zotify ohne jeglichen Download-Progress gecrashed ist,
            # ist das ein Bug/Config-Fehler — kein Retry sinnvoll.
            if not saw_download_progress:
                self._log(t("Zotify ist vor dem ersten Download abgestürzt — Abbruch (kein Retry weil Bug/Config-Fehler vermutet)."))
                return

            if attempt >= max_attempts:
                self._log(t("Zotify nach {max} Versuchen nicht erfolgreich — Abbruch.").format(max=max_attempts))
                return

            self._log(t("Zotify-Fehler — Neustart in 10 Sekunden..."))
            for left in range(10, 0, -1):
                if cancel_check and cancel_check():
                    return
                self._log(TRANSIENT_PREFIX + t("Zotify-Fehler — Neustart in {left}s").format(left=left))
                time.sleep(1)

    # ------------------------------------------------------------------
    # Verify + Autofix beschaedigter Downloads
    # ------------------------------------------------------------------

    def _dispatch_downloaded(self, name, downloaded_names, on_downloaded):
        """DOWNLOADED-Zeile weiterreichen: Sofortpfad (Callback) oder
        Sammelmenge fuer den Post-Run-Batch. Wirft der Callback, faellt die
        Datei in den Batch zurueck — ein Verarbeitungsfehler darf den
        laufenden Zotify-Lauf nie kippen."""
        if on_downloaded is not None:
            try:
                on_downloaded(name)
                return
            except Exception as e:
                self._log(t("Sofort-Verarbeitung von '{name}' fehlgeschlagen — wird nach dem Zotify-Lauf nachgeholt: {err}").format(
                    name=name, err=e))
        if downloaded_names is not None:
            downloaded_names.add(name)

    def _verify_and_match(self, reported, st) -> list:
        """Rename + Tag-Fix + Integritaetspruefung + Playlist-Match fuer die
        uebergebenen Zotify-Downloads (gemeldete Original-Pfade).

        Ergebnis landet in `st` (_VerifyState: good_files/file_keys/
        to_remove/corrupt_*). Rueckgabe: die in DIESEM Aufruf neu
        verifizierten UND gematchten Playlist-Tracks — der Aufrufer
        entscheidet, wann ihr Playlist-Remove passiert (sofort im
        Sofortpfad, gesammelt im End-Batch).

        Wird pro Datei aus dem Sofortpfad (direkt nach der DOWNLOADED-Zeile,
        zotify laeuft noch) UND fuer den Post-Run-Batch gerufen. Deshalb
        KEIN _cleanup() hier: das wuerde die .tmp des gerade ladenden
        naechsten Tracks loeschen.
        """
        renamed = self._rename_files(only=reported)
        st.renamed.update(renamed)
        # finaler Pfad -> von zotify gemeldeter Original-Dateiname
        # (Archiv-Feld 5), fuer den Archiv-Purge ohne Track-ID. Kommt eine
        # Datei nach einem Fehler im Sofortpfad schon umbenannt hier an,
        # bleibt ihr urspruenglicher zotify-Name aus st.orig_names erhalten.
        orig_names = {
            renamed.get(p, p): st.orig_names.get(p, os.path.basename(p)) for p in reported
        }
        st.orig_names.update(orig_names)
        new_files = set(orig_names)
        self._fix_title_tags(only=new_files)

        newly_matched: list = []
        if len(new_files) > 1:
            # Nur im Batch (Nachzuegler/Retry) — im Sofortpfad kommt genau
            # eine Datei, dort reicht die [Match]-Zeile.
            self._log(t("{count} neue Datei(en) heruntergeladen. Matche gegen Playlist...").format(count=len(new_files)))
        cancel_check = st.cancel_check
        pending = sorted(new_files)
        for idx, filepath in enumerate(pending):
            if cancel_check and cancel_check():
                # Stop waehrend der Pruefung: Rest ungeprueft behalten — nach
                # einem Abbruch wird nichts mehr geloescht (und die Playlist
                # nicht mehr angefasst).
                rest = pending[idx:]
                for p in rest:
                    st.good_files[p] = None
                    st.file_keys[p] = os.path.basename(p).lower()
                self._log(t("Prüfung abgebrochen — {count} Datei(en) ungeprüft übernommen.").format(count=len(rest)))
                break
            try:
                self._verify_one(filepath, orig_names, st, newly_matched)
            except Exception as e:
                # Unerwarteter Fehler bei EINER Datei darf weder den Batch
                # noch den laufenden Zotify-Lauf kippen. Datei ungeprueft
                # behalten (zaehlt als Download; ohne Match kein Playlist-
                # Remove — ein schon verbuchter Match bleibt bestehen).
                st.good_files.setdefault(filepath, None)
                st.file_keys.setdefault(filepath, os.path.basename(filepath).lower())
                self._log(t("Prüfung/Zuordnung von {fname} fehlgeschlagen — Datei ungeprüft übernommen: {err}").format(
                    fname=os.path.basename(filepath), err=e))
        return newly_matched

    def _verify_one(self, filepath, orig_names, st, newly_matched):
        """Eine Datei: Integritaetspruefung + Playlist-Match (Teil von
        _verify_and_match, dort pro Datei gegen Exceptions abgeschirmt)."""
        fname = os.path.basename(filepath)
        # Zugeordnet wird ueber zotifys EIGENEN Dateinamen (vor dem
        # Umbenennen): er ist aus dem Spotify-Titel gebaut ('T2 - VIP').
        # Geklammert ('T2 (VIP)') striche _strip_parens die Fassung weg, und
        # das Original 'T2' der Playlist zoege gleich — kein Treffer
        # (02.12.2026, tests/test_version_tail_brackets.py).
        match_name = orig_names.get(filepath) or fname
        # Exakte Referenz zuerst: zotify schreibt die Spotify-Track-ID in
        # TXXX:TRACKID. Damit ist Laufzeit-Referenz UND Playlist-
        # Zuordnung eindeutig; der Fuzzy-Match (Dateiname) bleibt
        # Fallback fuer Dateien ohne Tag.
        tag_id = self._spotify_id_from_tags(filepath)
        ref = st.by_id.get(tag_id) if tag_id else None
        if ref is not None:
            matched, score = ref, "ID"
        elif tag_id:
            # Die Datei traegt eine ID, die NICHT in der Playlist steht: meist
            # ein Track, der waehrend des Laufs dazukam (zotify liest die
            # Playlist selbst). Kein Fuzzy-Match — 'Faded (VIP)' griff sonst
            # 'Faded' und der nie geladene Track flog aus der Playlist (Audit
            # 30.11.2026). Nur exakt gleicher Artist + Titel (relinkter Track).
            matched, score = self._match_exact(
                match_name, st.playlist_tracks, exclude_ids=set(st.to_remove),
            )
            score = f"{score:.0f}"
        else:
            # Bereits zugeordnete Playlist-Eintraege ausschliessen, damit
            # eine zweite Datei nicht denselben (oder einen falschen)
            # Eintrag greift.
            matched, score = self._match_track(
                match_name, st.playlist_tracks, exclude_ids=set(st.to_remove),
            )
            score = f"{score:.0f}"
        track_label = (f"{matched['artist']} - {matched['title']}".strip(" -")
                       if matched else "")
        # Laufzeit-Referenz nur aus einer sicheren Quelle: Tag-ID (exakt)
        # oder — ohne Tag — der Fuzzy-Match. Traegt die Datei eine ID, die
        # NICHT in der Playlist ist (Playlist waehrend des Runs geaendert),
        # lieber keine Referenz als eine falsche (die wuerde einen guten
        # Download loeschen).
        if ref is not None:
            expected_ms = ref.get("duration_ms") or None
        elif tag_id is None and matched:
            expected_ms = matched.get("duration_ms") or None
        else:
            expected_ms = None
        key = tag_id or (matched["id"] if matched else fname.lower())
        st.file_keys[filepath] = key
        result = self._check_integrity(filepath, expected_ms)
        if not result.ok:
            st.corrupt_seen[key] = result.reason
            st.corrupt_now.append((filepath, orig_names.get(filepath, fname), matched, result.reason))
            self._log(t("  [Beschädigt] {fname} — {reason}").format(
                fname=fname, reason=result.reason), track=track_label)
            # Gelb: wird nach der Rate-Limit-Pause neu geladen (dann done).
            self._notify_state((matched or {}).get("id") or tag_id, "warn", t("Beschädigt"))
            return
        if result.check_skipped:
            self._log(t("  [Prüfung unvollständig] {fname} — {hint}").format(
                fname=fname, hint=result.check_skipped), track=track_label)
        st.good_files[filepath] = matched
        if matched:
            self._log(t("  [Match {score}] {fname} -> {artist} - {title}").format(
                score=score, fname=fname,
                artist=matched["artist"], title=matched["title"],
            ), track=track_label)
            if matched["id"] not in st.to_remove:
                st.to_remove.append(matched["id"])
                st.stats["matched"] += 1
                newly_matched.append(matched)
            self._notify_state(matched["id"], "done", t("Geladen"))
            # Artist-Aktivitaet fuer den Watcher festhalten.
            artists = matched.get("artists") or []
            if artists:
                st.tracker.record(artists, source="zotify")
        else:
            self._log(t("  [Kein Match {score}] {fname}").format(score=score, fname=fname))
            # Die Datei gehoert zu keinem Playlist-Eintrag — der gerade
            # ladende Track (zotify arbeitet sequenziell, hoechstens einer
            # ist "active") bliebe sonst weiss "angewaehlt" (Review 09.10.2026).
            for tid, state in list(getattr(self, "_track_states", {}).items()):
                if state == "active":
                    self._notify_state(tid, "warn", t("Kein Match"))

    @staticmethod
    def _classify_skip_reason(reason: str) -> tuple[str, str]:
        """Zotify-SKIPPING-Grund -> (Zustand, Badge-Label) fuer die Ansicht."""
        reason = (reason or "").upper()
        if "PREVIOUSLY" in reason or "EXISTS" in reason:
            return "skip", t("Übersprungen")
        return "bad", t("Nicht verfügbar")

    def _collect_reported_files(self, downloaded_names) -> set[str]:
        """Pfade der von Zotify per DOWNLOADED-Zeile gemeldeten Dateien.

        Rename + Tag-Fix + Playlist-Match werden NUR auf diese angewendet.
        Der fruehere Ordner-Diff (files_after - files_before) hat auch Dateien
        erfasst, die WAEHREND des Runs extern in music_dir auftauchten
        (manueller Store-Download, Cloud-Sync vom anderen Geraet) — die
        wurden faelschlich als Download gezaehlt, umbenannt, getaggt und gegen
        die Playlist gematcht (Vorfall 09.08.2026: 2 Beatport/Hardtunes-Files).
        """
        files: set[str] = set()
        for name in downloaded_names:
            path = os.path.join(self._music_dir, name)
            if os.path.isfile(path):
                files.add(path)
            else:
                self._log(t("Zotify meldete '{name}' als geladen, die Datei fehlt aber in music_dir — übersprungen.").format(name=name))
        return files

    def _check_integrity(self, filepath: str, expected_ms: int | None = None):
        """Integritaetspruefung einer frischen MP3 (core/mp3_integrity).

        Fail-open: kann die Pruefung selbst nicht laufen (Datei gesperrt vom
        Virenscanner/Sync-Indexer, Lesefehler), gilt die Datei als OK mit
        Hinweis — ein Pruef-Problem darf nie einen guten Download loeschen.
        """
        from musicautomate.core.mp3_integrity import IntegrityResult, check_mp3_integrity
        if os.path.splitext(filepath)[1].lower() != ".mp3":
            # zotify haelt Dateien als .ogg, wenn ffmpeg fehlt — das ist kein
            # Schaden, sondern ein fehlendes Tool. Nie loeschen.
            return IntegrityResult(ok=True, check_skipped=t("kein MP3 — Prüfung übersprungen"))
        try:
            return check_mp3_integrity(
                filepath, expected_ms=expected_ms,
                ffmpeg_exe=resolve_executable_path("ffmpeg_path"),
            )
        except Exception as e:
            self._log(t("Integritätsprüfung für {fname} nicht möglich (übersprungen): {err}").format(
                fname=os.path.basename(filepath), err=e))
            return IntegrityResult(ok=True, check_skipped=str(e))

    @staticmethod
    def _spotify_id_from_tags(filepath: str) -> str | None:
        """Spotify-Track-ID aus den ID3-Tags (zotify schreibt TXXX:TRACKID und
        TXXX:URI 'track:<id>'). None, wenn kein Tag/kein mutagen."""
        try:
            from mutagen.id3 import ID3
            tags = ID3(filepath)
        except Exception:
            return None
        for key in ("TXXX:TRACKID", "TXXX:URI"):
            frame = tags.get(key)
            if not frame or not getattr(frame, "text", None):
                continue
            value = str(frame.text[0]).strip()
            value = value.rsplit(":", 1)[-1] if ":" in value else value
            if re.fullmatch(r"[0-9A-Za-z]{22}", value):
                return value
        return None

    def _discard_corrupt_files(self, entries, cancel_check=None) -> tuple[list, list]:
        """Beschaedigte Downloads loeschen und ihre Archiv-Eintraege freigeben.

        entries: Liste (finaler Pfad, zotify-Originalname, gematchter
        Playlist-Track oder None, Grund). Der Archiv-Purge ist Pflicht: zotify
        hat den Track via mark_downloaded() eingetragen und wuerde ihn beim
        Re-Download sonst als 'DOWNLOADED PREVIOUSLY' ueberspringen.

        Frische MP3s sind auf Windows gern kurz gesperrt (Virenscanner,
        Sync-Indexer) — os.remove wird deshalb einige Sekunden lang
        wiederholt. Bleibt eine Datei trotzdem liegen, wird sie NICHT als
        geloescht gemeldet: der Aufrufer versucht sie in diesem Run nicht
        erneut zu laden (zotify wuerde sie ohnehin als vorhanden skippen)
        und warnt den User. Der Archiv-Eintrag wird trotzdem entfernt, damit
        nach manuellem Loeschen der naechste Run den Track neu laedt.

        Der Purge laeuft VOR dem Loeschen (Audit 30.11.2026): beim Schliessen
        wird der Worker nach 3 s abgewuergt (base_page.stop_workers) — mitten
        in den Loesch-Wiederholungen war sonst eine Datei schon weg, ihr
        Archiv-Eintrag aber noch da, und zotify ueberspraenge den Track fuer
        immer ('DOWNLOADED PREVIOUSLY'). cancel_check: nach einem Stop ein
        einziger Loeschversuch je Datei, kein Warten.

        Returns: (geloeschte Eintraege, liegengebliebene Eintraege).
        """
        from musicautomate.core.zotify_config import purge_song_archive_entries
        ids: list[str] = []
        names: list[str] = []
        deleted: list = []
        stuck: list = []
        for filepath, orig_name, matched, _reason in entries:
            if matched and matched.get("id"):
                ids.append(matched["id"])
            else:
                # Ohne Track-ID bleibt nur der Dateiname (Archiv-Feld 5);
                # Library-Duplikat-Seeds sind im Purge selbst geschuetzt.
                names.append(orig_name)
                names.append(os.path.basename(filepath))
        try:
            purge_song_archive_entries(ids=ids, filenames=names, log=self._log)
        except Exception as e:
            self._log(t("Zotify-Archiv-Bereinigung fehlgeschlagen (ignoriert): {err}").format(err=e))
        retries = 1 if (cancel_check and cancel_check()) else DELETE_RETRIES
        for entry in entries:
            filepath = entry[0]
            fname = os.path.basename(filepath)
            err = None
            for attempt in range(retries):
                try:
                    os.remove(filepath)
                    err = None
                    break
                except FileNotFoundError:
                    err = None
                    break
                except OSError as e:
                    err = e
                    if attempt >= retries - 1:
                        break
                    # Stop vor jeder Pause neu abfragen: kommt er mitten in
                    # den Wiederholungen, nicht weiter warten (err bleibt).
                    if cancel_check and cancel_check():
                        retries = 1
                        break
                    time.sleep(DELETE_RETRY_DELAY_S)
            if err is None:
                deleted.append(entry)
                self._log(t("Beschädigte Datei gelöscht: {fname}").format(fname=fname))
            else:
                stuck.append(entry)
                self._log(t("Beschädigte Datei konnte nicht gelöscht werden ({fname}): {err} — bitte manuell löschen, sonst landet sie beim Export in der Library!").format(
                    fname=fname, err=err))
        return deleted, stuck

    # ------------------------------------------------------------------
    # Live-Countdown fuer zotifys Pause zwischen zwei Tracks
    # ------------------------------------------------------------------

    def _start_pause_countdown(self, seconds: float, started_at: float | None = None):
        """Zaehlt zotifys BULK_WAIT_TIME-Pause live im Log herunter.

        zotify meldet 'PAUSED: WAITING FOR 63.4 SECONDS' und schlaeft dann
        stumm — unser Lesethread haengt solange an der Pipe. Ein kleiner
        Daemon-Thread schreibt deshalb jede Sekunde eine Statuszeile
        (TRANSIENT_PREFIX: das LogPanel ersetzt die vorige in-place, die
        Log-Datei bekommt sie nicht). Endet mit der naechsten zotify-Zeile
        (_stop_pause_countdown), beim Kill oder wenn die Zeit abgelaufen ist.

        started_at: time.monotonic()-Zeitpunkt, an dem zotifys Pause BEGANN.
        Das ist nicht der Moment, in dem wir die PAUSED-Zeile lesen: zotify
        druckt DOWNLOADED und PAUSED direkt hintereinander und schlaeft ab
        da, unser Lesethread verarbeitet den fertigen Track aber erst
        komplett (Sofortpfad: umbenennen, pruefen, matchen, Playlist-Remove),
        bevor er die PAUSED-Zeile ueberhaupt aus der Pipe holt. Ab dem Lesen
        gezaehlt lief der Countdown um genau diese Verarbeitungszeit nach —
        'noch 7s von 64s', waehrend zotify schon den naechsten Track lud
        (Bug 10.11.2026, im Log 6 s Sofort-Verarbeitung). None oder ein
        Zeitpunkt in der Zukunft -> ab jetzt.
        """
        self._stop_pause_countdown()
        stop = threading.Event()
        total = int(math.ceil(seconds))
        now = time.monotonic()
        if started_at is None or started_at > now:
            started_at = now
        deadline = started_at + seconds
        log = self._log

        def run():
            while not stop.is_set():
                left = deadline - time.monotonic()
                if left <= 0:
                    log(TRANSIENT_PREFIX + t("[Zotify] Pause abgewartet ({total}s) — nächster Track...").format(total=total))
                    return
                log(TRANSIENT_PREFIX + t("[Zotify] Pause: noch {left}s von {total}s").format(
                    left=int(math.ceil(left)), total=total,
                ))
                stop.wait(min(1.0, left))

        self._pause_stop = stop
        threading.Thread(target=run, name="zotify-pause-countdown", daemon=True).start()

    def _stop_pause_countdown(self):
        """Beendet einen laufenden Pause-Countdown (no-op ohne laufenden)."""
        stop = getattr(self, "_pause_stop", None)
        if stop is not None:
            stop.set()
            self._pause_stop = None

    def _rate_limit_gap_seconds(self) -> float:
        """Pause, die zotify selbst zwischen zwei Downloads einlegen wuerde:
        Basis zotify_bulk_wait_time + derselbe Zufalls-Jitter wie im
        On-Disk-Patch (zotify_config._ZOTIFY_JITTER_*)."""
        from musicautomate.core.zotify_config import _ZOTIFY_JITTER_MAX, _ZOTIFY_JITTER_MIN
        try:
            base = float(Config().get("zotify_bulk_wait_time",
                                      DEFAULTS["zotify_bulk_wait_time"]) or 0)
        except Exception:
            base = float(DEFAULTS["zotify_bulk_wait_time"])
        if base <= 0:
            # Pause explizit abgeschaltet (eigener Rate-Bucket) — dann auch
            # kein Jitter, sonst blockiert der Retry grundlos 5-25 s.
            return 0.0
        return base + random.uniform(_ZOTIFY_JITTER_MIN, _ZOTIFY_JITTER_MAX)

    def _wait_rate_limit_gap(self, cancel_check=None) -> bool:
        """Wartet vor einem Re-Download die Rate-Limit-Pause ab — gemessen ab
        der letzten DOWNLOADED-Zeile (zotify wurde danach gekillt, seine
        eigene Pause ist entfallen). Returns False bei User-Abbruch."""
        gap = self._rate_limit_gap_seconds()
        last = getattr(self, "_last_download_ts", None)
        remaining = gap if last is None else gap - (time.monotonic() - last)
        if remaining <= 0:
            return True
        self._log(t("Rate-Limit-Pause: warte {secs:.0f}s vor dem erneuten Download...").format(secs=remaining))
        deadline = time.monotonic() + remaining
        total = int(math.ceil(remaining))
        shown = None
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return True
            if cancel_check and cancel_check():
                self._log(t("Download abgebrochen."))
                return False
            # Live-Countdown: eine Statuszeile pro Sekunde, in-place im Panel.
            secs = int(math.ceil(left))
            if secs != shown:
                shown = secs
                self._log(TRANSIENT_PREFIX + t("Rate-Limit-Pause: noch {left}s von {total}s").format(
                    left=secs, total=total,
                ))
            time.sleep(min(0.5, left))

    def _rename_files(self, only: set | None = None) -> dict:
        """Renames Zotify-Output (e.g. 'Artist - Title - Techno Version.mp3')
        into the canonical bracket format ('Artist - Title (Techno Version).mp3')
        — library_index.bracket_version_tail, dieselbe Regel wie im
        Genre-Modul (02.12.2026; vorher nur MIX_SUFFIXES und nur EIN Segment).
        Bei nur EINEM ' - ' bleibt der Name (der vermeintliche Mix ist der
        Songtitel: 'Kalibra - Ibiza Summer Mix', Audit 2026-08-31).

        only: Pfade der in DIESEM Run von Zotify gemeldeten Downloads —
        ausschliesslich diese werden angefasst. Alles andere in music_dir
        (vorbestehend ODER waehrend des Runs extern dazugekommen, z.B.
        manuelle Beatport-Downloads / Cloud-Sync) bleibt unangetastet.
        Gibt es den Zielnamen schon, bleibt die Datei, wie sie ist (geloggt).

        Returns: Mapping alter Pfad -> neuer Pfad fuer tatsaechlich
        umbenannte Dateien (run() verfolgt darueber die finalen Pfade).
        """
        renamed: dict = {}
        for filepath in sorted(only or ()):
            filename = os.path.basename(filepath)
            stem, ext = os.path.splitext(filename)
            if ext.lower() not in SUPPORTED_EXTS:
                continue
            new_stem = bracket_version_tail(stem)
            if new_stem == stem:
                continue
            new_name = new_stem + ext
            new_path = os.path.join(self._music_dir, new_name)
            if os.path.exists(new_path):
                self._log(t("Nicht umbenannt, Zielname existiert schon: {old} -> {new}").format(
                    old=filename, new=new_name,
                ))
                continue
            try:
                os.rename(filepath, new_path)
            except OSError as e:
                # Gelockte Datei (Sync-Indexer/Virenscanner haelt
                # die frische MP3 offen) darf nicht den ganzen Run
                # abbrechen — Original behalten, weiter im Batch.
                self._log(t("Umbenennen fehlgeschlagen für {file}: {err}").format(
                    file=filename, err=e,
                ))
                continue
            renamed[filepath] = new_path
            self._log(t("Umbenannt: {old} -> {new}").format(old=filename, new=new_name))
        return renamed

    def _fix_title_tags(self, only: set | None = None):
        """Korrigiert ID3 TIT2-Tags vom Spotify-Format "Song - Extended Mix"
        zum Ziel-Format "Song (Extended Mix)".

        Spotify liefert Titel wie "That Track - Extended Mix", aber das
        gewuenschte Format ist "That Track (Extended Mix)" (Remixer/Mix in
        Klammern) — dieselbe Regel wie fuer den Dateinamen
        (bracket_version_tail, hier ohne Artist-Teil). TPE1 (Artists) bleibt
        unveraendert.

        only: wie bei _rename_files — es werden ausschliesslich die in
        DIESEM Run von Zotify gemeldeten Downloads angefasst.
        """
        try:
            import mutagen.id3
            from mutagen.id3 import TIT2
        except ImportError:
            self._log(t("mutagen nicht verfügbar — Tag-Fix übersprungen."))
            return

        fixed = 0
        for filepath in sorted(only or ()):
            try:
                tags = mutagen.id3.ID3(filepath)
            except Exception:
                continue

            tit2 = tags.get("TIT2")
            if not tit2 or not tit2.text:
                continue

            old_title = str(tit2.text[0]).strip()
            new_title = bracket_version_tail(old_title, with_artist=False)
            if new_title == old_title:
                continue

            tags["TIT2"] = TIT2(encoding=3, text=new_title)
            try:
                # ID3v2.3 erzwingen (projektweites Invariant, siehe cover_fetcher/
                # genre_detector) — mutagen-Default waere v2.4.
                tags.update_to_v23()
                tags.save(filepath, v2_version=3)
                fixed += 1
                self._log(t("Tag korrigiert: {file} — Title: {old} -> {new}").format(
                    file=os.path.basename(filepath), old=repr(old_title), new=repr(new_title),
                ))
            except Exception as e:
                self._log(t("Tag-Update fehlgeschlagen für {file}: {err}").format(
                    file=os.path.basename(filepath), err=e,
                ))

        if fixed:
            self._log(t("{count} Title-Tag(s) ins Ziel-Format konvertiert.").format(count=fixed))

    def _cleanup(self, *, retry: bool = True, min_age_s: float = 0) -> list[str]:
        """Loescht zotify-Reste direkt im Musikordner — nur Namen, die
        _is_zotify_leftover als zotifys eigene erkennt — und gibt
        zurueck, was gesperrt liegen blieb. retry=False: ein Versuch je Datei,
        kein Warten. min_age_s: nur Dateien, die mindestens so alt sind
        (Laufanfang, START_CLEANUP_MIN_AGE_S).

        Eine gesperrte Datei (Cloud-Sync oder Virenscanner haelt sie kurz
        offen) wird wiederholt — frueher genau ein Versuch, dann still
        uebersprungen. Insgesamt hoechstens CLEANUP_RETRY_SLEEPS Wartepausen
        je Aufruf; danach zaehlt jede weitere gesperrte Datei sofort als
        liegen geblieben. glob.escape: ein Musikordner mit "[...]" im Pfad
        fand sonst gar nichts. "<datei>.mp3gain.tmp" gehoert einem (parallel
        laufenden) MP3Gain-Lauf und bleibt, ebenso jede fremde .log/.tmp."""
        music_dir = self._music_dir
        if not music_dir:
            return []
        stuck: list[str] = []
        sleeps_left = CLEANUP_RETRY_SLEEPS if retry else 0
        base = glob.escape(music_dir)
        newest = time.time() - min_age_s if min_age_s > 0 else None
        for ext in ("*.log", "*.tmp"):
            for f in glob.glob(os.path.join(base, ext)):
                if not _is_zotify_leftover(os.path.basename(f)):
                    continue
                if newest is not None:
                    try:
                        if os.path.getmtime(f) > newest:
                            continue    # zu frisch: evtl. ein laufender Download des anderen Rechners
                    except OSError:
                        continue
                while True:
                    try:
                        os.remove(f)
                        break
                    except FileNotFoundError:
                        break
                    except OSError:
                        if sleeps_left <= 0:
                            stuck.append(f)
                            break
                        sleeps_left -= 1
                        time.sleep(DELETE_RETRY_DELAY_S)
        return stuck

    def _cleanup_leftovers(self, **options) -> list[str]:
        """_cleanup fuer Laufanfang und finally: wirft nie (ein Fehler beim
        Aufraeumen darf weder den Lauf verhindern noch dessen eigentliche
        Exception ueberdecken)."""
        try:
            return self._cleanup(**options)
        except Exception:
            return []

    @staticmethod
    def _parse_filename(filename):
        base = os.path.splitext(os.path.basename(filename))[0]
        parts = base.split(" - ", 1)
        if len(parts) == 2:
            return parts[0].strip(), parts[1].strip()
        return "", base.strip()

    @staticmethod
    def _clean(s):
        return re.sub(r'\s+', ' ', re.sub(r'[,()\[\]&\-]', ' ', s)).strip().lower()

    @staticmethod
    def _strip_parens(s):
        """Klammergruppen ('(feat. X)') fuer den Titel-Zweitvergleich weg —
        Spotify packt Feats in die Artist-Liste, Dateinamen teils in den
        Titel."""
        return re.sub(r'\s*\([^)]*\)', '', s or '').strip()

    # Zustaende, die ein Track nicht mehr verlaesst: "done" (geladen) und
    # "skip" (in der Library). Alles andere (active/warn/bad) darf wechseln —
    # ein beschaedigter Download wird neu geladen (warn -> active -> done),
    # ein SKIPPING auf dem Retry-Pfad darf einen fertigen Track nicht roeten.
    _TERMINAL_TRACK_STATES = frozenset({"done", "skip"})

    def _notify_state(self, track_id, state: str, label: str = "", *, weak: bool = False):
        """GUI-Rueckkanal (track_state_cb): Lauf-Zustand eines Playlist-
        Tracks. Ohne Abnehmer/ID ein No-op; ein Fehler im Abnehmer (GUI schon
        abgebaut) darf den Lauf nicht kippen. weak=True: nur setzen, wenn der
        Track noch keinen Zustand hat oder "active" ist — fuer zotifys
        "DOWNLOADED PREVIOUSLY"/"ALREADY EXISTS"-Skips, die auf einer Retry-
        Runde sonst ein gelbes "Kein Match"/"Beschädigt" grau ueberschreiben
        wuerden. getattr, weil Tests den Downloader per __new__ bauen koennen."""
        cb = getattr(self, "_track_state_cb", None)
        if cb is None or not track_id:
            return
        states = getattr(self, "_track_states", None)
        if states is None:
            states = self._track_states = {}
        current = states.get(track_id)
        if current in self._TERMINAL_TRACK_STATES and state != current:
            return
        if weak and current not in (None, "", "active"):
            return
        states[track_id] = state
        try:
            cb(track_id, state, label)
        except Exception as e:
            self._log(t("track_state_cb Fehler (ignoriert): {err}").format(err=e))

    # zotifys fix_filename (utils.py): ungueltige Dateinamen-Zeichen, fuehrende
    # Leerzeichen und ein Leerzeichen/Punkt am Ende werden zu "_" — und
    # genau dieser String steht in zotifys Progress- und SKIPPING-Zeilen
    # (str(Track) = fix_filename("Erst-Artist - Titel")). Dieselbe Normal-
    # isierung auf BEIDEN Seiten, sonst matcht "Rave Is My Religion?" nie.
    _ZOTIFY_NAME_RE = re.compile(r'[/\\:|<>"?*\0-\x1f]|^\s|[\s.]$')

    @classmethod
    def _zotify_name_keys(cls, pt) -> set[str]:
        """Alle Schreibweisen, unter denen zotify einen Playlist-Eintrag
        drucken kann (casefold): Titel, "alle Artists - Titel" (unsere
        Label-Konvention) und "Erst-Artist - Titel" (zotifys str(Track) —
        Kollabs wie "Angerfist, Miss K8" druckt es nur mit dem ersten
        Artist), jeweils roh und fix_filename-normalisiert."""
        title = pt.get("title") or ""
        artists = pt.get("artists") or []
        first = (artists[0].get("name") if artists and isinstance(artists[0], dict) else None) \
            or (pt.get("artist") or "").split(",")[0].strip()
        raw = {title, f"{pt.get('artist') or ''} - {title}", f"{first} - {title}"}
        keys = set()
        for s in raw:
            if not s.strip(" -"):
                continue
            keys.add(s.casefold())
            keys.add(cls._ZOTIFY_NAME_RE.sub("_", s).casefold())
        return keys

    @classmethod
    def _resolve_track(cls, name, playlist_tracks):
        """Mappt einen von zotify gedruckten Track-Namen auf den Playlist-
        Eintrag (Dict mit id/artist/title) — Basis von _resolve_track_label
        und der Zustands-Hervorhebung. Bewusst konservativ (normalisierte
        Gleichheit gegen Titel, "Artists - Titel" bzw. "Erst-Artist - Titel",
        s. _zotify_name_keys; nur bei eindeutigem Treffer): lieber None (kein
        Match, Aufrufer waehlt Fallback) als eine Fehlzuordnung durch
        Fuzzy-Matching."""
        name = (name or "").strip().strip('"').strip()
        if not name or not playlist_tracks:
            return None
        key = name.casefold()
        hits = [pt for pt in playlist_tracks if key in cls._zotify_name_keys(pt)]
        if len(hits) == 1:
            return hits[0]
        return None

    @classmethod
    def _resolve_track_label(cls, name, playlist_tracks):
        """"Artist - Titel"-Label des per _resolve_track gefundenen Playlist-
        Eintrags — fuer den Track-Filter im LogPanel; "" ohne eindeutigen
        Treffer."""
        hit = cls._resolve_track(name, playlist_tracks)
        if hit is None:
            return ""
        return f"{hit.get('artist') or ''} - {hit.get('title') or ''}".strip(" -")

    def _match_track(self, filepath, playlist_tracks, exclude_ids=None):
        file_artist, file_title = self._parse_filename(filepath)
        file_base, file_mix = split_mix(file_title)
        file_names = split_artist_names(file_artist)
        best_score = 0
        best_tracks = []
        for t in playlist_tracks:
            if exclude_ids and t.get("id") in exclude_ids:
                continue
            # Mix-Bezeichnung ist HARTES Kriterium: 'Faded' und
            # 'Faded - Extended Mix' scoreten frueher beide 100 und die
            # Playlist-Reihenfolge entschied, welcher Eintrag entfernt
            # wurde (Audit 2026-08-30).
            t_base, t_mix = split_mix(t["title"])
            if normalize_mix(file_mix) != normalize_mix(t_mix):
                continue
            # Artist-Korroboration ueber Einzelnamen statt token_set_ratio
            # (Teilmengen scoreten 100: Datei von 'MBK Heem' matchte den
            # Playlist-Track von 'MBK' — falscher Track entfernt).
            t_names = split_artist_names(t["artist"])
            if not (artists_corroborate(file_names, t_names)
                    and artists_corroborate(t_names, file_names)):
                continue
            a_score = fuzz.token_sort_ratio(self._clean(file_artist), self._clean(t["artist"]))
            t_score = max(
                fuzz.token_sort_ratio(self._clean(file_base), self._clean(t_base)),
                fuzz.token_sort_ratio(
                    self._clean(self._strip_parens(file_base)),
                    self._clean(self._strip_parens(t_base)),
                ),
            )
            score = (a_score + t_score) / 2
            if score > best_score:
                best_score = score
                best_tracks = [t]
            elif score == best_score and best_score > 0:
                best_tracks.append(t)
        # Echter Gleichstand -> NICHT raten (kein Remove); der naechste Run
        # sieht den Track erneut, das ist billiger als ein Fehl-Delete.
        if best_score >= 75 and len(best_tracks) == 1:
            return best_tracks[0], best_score
        return None, best_score

    def _match_exact(self, filepath, playlist_tracks, exclude_ids=None):
        """Strenge Zuordnung fuer Dateien mit fremder TRACKID: Artist und
        Titel muessen nach _clean exakt gleich sein (ohne _strip_parens,
        ohne Schwelle) und genau ein Playlist-Eintrag darf passen.
        Rueckgabe wie _match_track: (Track oder None, Score)."""
        file_artist, file_title = self._parse_filename(filepath)
        key = (self._clean(file_artist), self._clean(file_title))
        if not key[1]:
            return None, 0

        def keys(t):
            # zotify bildet den Dateinamen je Feld per fix_filename ('?', '/',
            # ':', Punkt am Ende -> '_'); die Playlist-Seite roh UND so
            # normalisiert vergleichen, sonst gilt 'Religion?' als Kein Match.
            a, ti = t["artist"], t["title"]
            sub = self._ZOTIFY_NAME_RE.sub
            return {(self._clean(a), self._clean(ti)),
                    (self._clean(sub("_", a)), self._clean(sub("_", ti)))}

        hits = [
            t for t in playlist_tracks
            if not (exclude_ids and t.get("id") in exclude_ids)
            and key in keys(t)
        ]
        if len(hits) == 1:
            return hits[0], 100
        return None, 0

    def _remove_from_playlist(self, sp, playlist_id, track_ids):
        """Reiner Spotify-API-Call (100er-Batches). Die Log-Zeile liegt beim
        Aufrufer — pro Track im Sofortpfad, als Summe im End-Batch."""
        for i in range(0, len(track_ids), 100):
            batch = track_ids[i:i + 100]
            sp.playlist_remove_all_occurrences_of_items(playlist_id, batch)
