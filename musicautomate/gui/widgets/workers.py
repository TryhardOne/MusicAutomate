"""
Worker-Klassen für QThread-basierte Ausführung der Core-Module.
Jeder Worker emittiert progress/log/finished Signals.

Wichtig: Drittanbieter-Imports passieren bewusst erst in `_do_work()` (nicht
auf Modulebene). Damit kann `run()` sie via `run_with_autoinstall` umwickeln,
sodass ein fehlendes Paket (z.B. 'spotipy') automatisch nachinstalliert und
der Worker erneut gestartet wird, statt nur "FEHLER: No module named ..."
ins GUI zu schreiben.
"""

import threading
import time

from PySide6.QtCore import QThread, Signal, Qt
from PySide6.QtGui import QImage

from musicautomate.bootstrap import run_with_autoinstall


class WorkerBase(QThread):
    """Basis-Worker mit gemeinsamen Signals."""
    # Wie lange stop_workers() nach cancel() auf ein sauberes Thread-Ende
    # wartet, bevor terminate() als letztes Mittel greift. Worker, die echte
    # Dateien schreiben, setzen einen hoeheren Wert — terminate() mitten in
    # shutil.copy2 hinterlaesst halbe Dateien (Audit 2026-08-30).
    graceful_wait_ms = 3000
    progress = Signal(int, int)       # current, total
    # Schluessel einer Nachphase OHNE eigenen Zaehler, die nach dem letzten
    # progress-Tick noch im selben Lauf arbeitet ("thumbnails", "title_adder").
    # Die Page zeigt dann den Phasennamen und eine unbestimmte Leiste statt
    # eines vollen "N / N" (BasePage._set_run_phase).
    phase = Signal(str)
    log_message = Signal(str)         # message
    # message, track ("Artist - Titel") — nur fuer Logzeilen, die einem
    # konkreten Playlist-Track zugeordnet sind (Finder/Download). Eigenes
    # Signal statt log_message zu erweitern, damit die bestehenden
    # 1-arg-Verbindungen der uebrigen Pages unveraendert bleiben.
    track_log_message = Signal(str, str)
    finished_result = Signal(dict)    # result dict
    error = Signal(str)               # error message

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancelled = False
        # preview_player.FileClaim dieses Laufs (siehe _file_claim) — damit
        # stop_workers nach einem terminate() dessen Sperren aufheben kann.
        self._claim = None

    def cancel(self):
        self._cancelled = True

    def _is_cancelled(self) -> bool:
        return self._cancelled

    def _log(self, msg: str, track: str = ""):
        if track:
            self.track_log_message.emit(msg, track)
        else:
            self.log_message.emit(msg)

    def _file_claim(self):
        """Bruecke Core -> Vorhoer-Player (core.file_claim): der Core meldet
        damit jede Datei unmittelbar vor rename/replace/delete an; der Player
        gibt genau diese frei, alle anderen Tracks spielen weiter. Mit dem
        Cancel-Flag dieses Workers — stop_workers() ruft cancel() vor seinem
        wait(), der Worker wartet dann nicht mehr auf den GUI-Thread."""
        from musicautomate.gui.widgets import preview_player
        self._claim = preview_player.FileClaim(self._is_cancelled)
        return self._claim

    def run(self):
        """Default-Lauf: _do_work() in Auto-Install-Loop ausfuehren und
        Resultat als finished_result emittieren. Subclasses ueberschreiben
        _do_work(); run() bleibt einheitlich."""
        try:
            result = run_with_autoinstall(self._do_work, log=self._log)
        except Exception as e:
            self.error.emit(str(e))
            return
        if result is not None:
            self.finished_result.emit(result)

    def _do_work(self) -> dict | None:
        raise NotImplementedError


class DownloadWorker(WorkerBase):
    playlist_loaded = Signal(list)  # list[dict] mit id/title/artist/duration_ms/cover_url
    dedup_progress = Signal(int, int)  # Fortschritt des zentralen Library-Abgleichs
    # Spotify-Track-ID, sobald der Downloader den Track aus der Playlist
    # entfernt hat — sofort nach dem jeweiligen Download, damit die
    # Playlist-Ansicht live nachzieht statt erst am Ende des Laufs.
    track_removed = Signal(str)
    # (Track-ID, Zustand, Label) — Lauf-Zustand eines Playlist-Tracks fuer
    # die Hervorhebung in der Ansicht: "active" (zotify laedt ihn gerade),
    # "done" (geladen+gematcht), "skip" (schon in der Library), "warn"
    # (beschaedigt), "bad" (nicht verfuegbar). Label = Badge-Text (uebersetzt).
    track_state = Signal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._downloader = None

    def _do_work(self) -> dict:
        from musicautomate.core.downloader import Downloader
        self._downloader = Downloader(log=self._log)
        return self._downloader.run(
            progress_cb=lambda c, t: self.progress.emit(c, t),
            cancel_check=self._is_cancelled,
            playlist_cb=lambda tracks: self.playlist_loaded.emit(tracks),
            dedup_cb=lambda c, t: self.dedup_progress.emit(c, t),
            track_removed_cb=lambda tid: self.track_removed.emit(tid),
            track_state_cb=lambda tid, state, label: self.track_state.emit(tid, state, label),
        )

    def cancel(self):
        super().cancel()
        if self._downloader:
            self._downloader.kill()


class LoginWorker(WorkerBase):
    """Headless Zotify-Erstlogin (Browser-OAuth). Wird von der DownloadPage
    beim Oeffnen gestartet, wenn noch keine credentials.json existiert — damit
    der Login passiert sobald das Modul offen ist, nicht erst beim Download.
    Laedt NICHTS herunter."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._downloader = None

    def _do_work(self) -> dict:
        from musicautomate.core.downloader import Downloader
        self._downloader = Downloader(log=self._log)
        logged_in = self._downloader.ensure_logged_in(cancel_check=self._is_cancelled)
        return {"logged_in": logged_in}

    def cancel(self):
        super().cancel()
        if self._downloader:
            self._downloader.kill()


class GenreWorker(WorkerBase):
    """Genre-Lauf (GenreDetector.detect_directory).

    sound_service: der GenreSoundService des Hauptfensters (oder None). Der
    Lauf meldet ihm Beginn und Ende der Klang-Nutzung, damit waehrenddessen
    keine Installation torch ersetzt — ueber Signale: die Slots laufen im
    GUI-Thread (das Worker-Objekt lebt dort), nur sie fassen den Dienst an."""

    _sound_requested = Signal()
    _sound_done = Signal()
    # So lange wartet der Lauf auf die Antwort des GUI-Threads, dann ohne Klang.
    SOUND_GATE_TIMEOUT_S = 30.0

    def __init__(self, directory: str, parent=None, *, sound_service=None):
        super().__init__(parent)
        self._directory = directory
        self._sound_service = sound_service
        self._sound_registered = False  # nur im GUI-Thread benutzt
        self._sound_answer = None
        self._sound_event = threading.Event()
        if sound_service is not None:
            self._sound_requested.connect(self._on_sound_requested)
            self._sound_done.connect(self._on_sound_done)
            # Auch nach terminate() oder einer Ausnahme abmelden.
            self.finished.connect(self._on_sound_done)

    def _on_sound_requested(self) -> None:
        """GUI-Thread: erst anmelden, dann pruefen — so kann zwischen beidem
        keine Installation beginnen (begin_install laeuft auch hier)."""
        svc = self._sound_service
        try:
            svc.worker_started()
            self._sound_registered = True
            blocker = svc.sound_blocker()
        except Exception as exc:  # noqa: BLE001 - im Zweifel ohne Klang
            blocker = type(exc).__name__
        if blocker:
            self._on_sound_done()
        self._sound_answer = blocker
        self._sound_event.set()

    def _on_sound_done(self) -> None:
        if self._sound_registered:
            self._sound_registered = False
            self._sound_service.worker_finished()

    def _sound_gate(self):
        """Worker-Thread, vor dem Start des Klang-Prozesses: Sperrgrund oder None."""
        self._sound_event.clear()
        self._sound_answer = None
        self._sound_requested.emit()
        deadline = time.monotonic() + self.SOUND_GATE_TIMEOUT_S
        while not self._sound_event.wait(0.1):
            if self._is_cancelled():
                return "abgebrochen"
            if time.monotonic() >= deadline:
                return "zeitlimit"
        return self._sound_answer

    def _do_work(self) -> dict:
        from musicautomate.core.genre_detector import GenreDetector
        detector = GenreDetector(log=self._log)
        detector.file_claim = self._file_claim()
        if self._sound_service is not None:
            detector.sound_gate = self._sound_gate
            detector.sound_release = self._sound_done.emit
        try:
            results = detector.detect_directory(
                self._directory,
                progress_cb=lambda c, t: self.progress.emit(c, t),
                cancel_check=self._is_cancelled,
            )
        finally:
            # Klang-Prozess in jedem Ende beenden (Stop, Ausnahme, normal).
            close = getattr(detector, "close", None)
            if callable(close):
                close()
        return {
            "total": len(results),
            "detected": sum(1 for r in results if r.genre and r.genre not in ("Unknown", "UNUSUAL", "CONFLICT")),
            "results": [r.to_dict() for r in results],
            # Vom Core: Schleife per Stop beendet (BasePage._run_aborted).
            "aborted": bool(getattr(detector, "aborted", False)),
        }


class CoverWorker(WorkerBase):
    # Spiegelt cover_page.COVER_SIZE. Thumbnails werden HIER im Worker-Thread
    # dekodiert (QImage ist thread-safe, QPixmap NICHT), damit die Cover-Page
    # sie in _on_finished nur noch billig per QPixmap.fromImage anzeigt statt
    # jede Datei erneut auf dem GUI-Thread zu lesen+dekodieren (GUI-Freeze).
    THUMB_PX = 100

    def __init__(self, directory: str, parent=None):
        super().__init__(parent)
        self._directory = directory

    def _do_work(self) -> dict:
        from musicautomate.core.cover_fetcher import CoverArtFetcher
        fetcher = CoverArtFetcher(log=self._log)
        fetcher.file_claim = self._file_claim()
        result = fetcher.process_directory(
            self._directory,
            progress_cb=lambda c, t: self.progress.emit(c, t),
            cancel_check=self._is_cancelled,
        )
        # Cover-Thumbnails off-thread vordekodieren und an die file-Eintraege
        # haengen (QImage durchs finished_result-Signal ist unkritisch).
        # Das liest ALLE Dateien (Cloud-Laufwerk!) und folgt auf den letzten Tick M/M
        # der Spotify-Suche — als eigene Phase melden, sonst steht die Anzeige
        # solange auf "fertig".
        files = result.get("files", [])
        if files:
            self.phase.emit("thumbnails")
        for entry in files:
            if self._is_cancelled():
                # Stop greift auch hier: die uebrigen Zeilen bleiben ohne
                # Vorschaubild, der Lauf endet als abgebrochen.
                result["aborted"] = True
                break
            entry["thumb"] = self._decode_thumb(entry.get("filepath"))
        return result

    @classmethod
    def _decode_thumb(cls, filepath):
        if not filepath:
            return None
        from musicautomate.core.cover_fetcher import CoverArtFetcher
        data = CoverArtFetcher.extract_cover(str(filepath))
        if not data:
            return None
        img = QImage()
        if img.loadFromData(data):
            return img.scaled(
                cls.THUMB_PX, cls.THUMB_PX,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return None


class ExportWorker(WorkerBase):
    # Schreibt/loescht echte Musikdateien: cancel() greift zwischen den
    # Dateien; bis dahin darf stop_workers() NICHT terminieren (eine grosse
    # Datei auf einem Cloud-Laufwerk kann laenger als 3 s kopieren).
    graceful_wait_ms = 30000

    def __init__(
        self,
        planned_actions: list,
        copy_to_dump: bool = False,
        skip_filenames: set | None = None,
        dump_filenames: set | None = None,
        exporter=None,
        parent=None,
    ):
        super().__init__(parent)
        self._planned_actions = planned_actions
        self._copy_to_dump = copy_to_dump
        self._skip_filenames = set(skip_filenames or ())
        # Von den Export-Kriterien gepruefte Dateien (None = keine Pruefung).
        self._dump_filenames = None if dump_filenames is None else set(dump_filenames)
        # Der Exporter des Prechecks (gleiche Verzeichnisse wie die Pruefung);
        # None = einen aus der aktuellen Config bauen.
        self._exporter = exporter

    def _do_work(self) -> dict:
        exporter = self._exporter
        if exporter is None:
            from musicautomate.core.exporter import Exporter
            exporter = Exporter()
        exporter._log = self._log
        return exporter.execute(
            self._planned_actions,
            progress_cb=lambda c, t: self.progress.emit(c, t),
            copy_to_dump=self._copy_to_dump,
            skip_filenames=self._skip_filenames,
            cancel_check=self._is_cancelled,
            dump_filenames=self._dump_filenames,
            phase_cb=lambda key: self.phase.emit(key),
        )


class ExportCriteriaWorker(WorkerBase):
    """Precheck vor dem Export (core/export_criteria.precheck): scannt den
    Export-Plan FRISCH und prueft die Export-Kriterien (Genre/Cover/MP3Gain)
    der Tracks, die der Export anfasst. Liest dafuer Tags und Cover jeder
    Datei — der Quellordner liegt ggf. auf einem Cloud-Laufwerk, also nie auf dem GUI-Thread.

    exporter: der Exporter, mit dem danach auch exportiert wird (ExportWorker)
    — Pruefung und Export sehen so dieselben Verzeichnisse, auch wenn die
    Einstellungen dazwischen geaendert werden."""

    def __init__(self, criteria: list, copy_to_dump: bool, exporter, parent=None):
        super().__init__(parent)
        self._criteria = list(criteria)
        self._copy_to_dump = copy_to_dump
        self._exporter = exporter

    def _do_work(self) -> dict | None:
        from musicautomate.core.export_criteria import precheck
        return precheck(
            self._exporter,
            self._criteria,
            self._copy_to_dump,
            progress_cb=lambda c, t: self.progress.emit(c, t),
            cancel_check=self._is_cancelled,
        )


class TrashDeleteWorker(WorkerBase):
    """Verschiebt Dateien in den Papierkorb — off dem GUI-Thread, weil
    is_file()/send2trash auf einem Cloud-Laufwerk pro Datei Sekunden
    blockieren koennen (Audit 2026-08-31). items: Liste (row_key, Path)."""

    def __init__(self, items: list, trash_fn=None, parent=None):
        super().__init__(parent)
        self._items = items
        self._trash_fn = trash_fn

    def _do_work(self) -> dict:
        trash_fn = self._trash_fn
        if trash_fn is None:
            from musicautomate.core.trash import send_to_trash as trash_fn
        deleted, errors = [], []
        for key, path in self._items:
            if self._is_cancelled():
                break
            try:
                if not path.is_file():
                    continue
                trash_fn(path, log=self._log)
            except Exception as e:
                errors.append(f"{path.name}: {e}")
                continue
            deleted.append(key)
        return {"deleted_keys": deleted, "errors": errors}


class DuplicateCheckWorker(WorkerBase):
    def _do_work(self) -> dict:
        from musicautomate.core.exporter import Exporter
        exporter = Exporter(log=self._log)
        dupes = exporter.find_duplicates(
            progress_cb=lambda c, t: self.progress.emit(c, t),
            cancel_check=self._is_cancelled,
        )
        return {"duplicates": dupes}


class ArtistActivityWorker(WorkerBase):
    """Watcher-Lauf: gefolgte Spotify-Artists auf der Stale-Uhr pruefen,
    Gnaden gewaehren, Entfolgen-Vorschlaege zaehlen. Laeuft NUR auf
    Knopfdruck im Watcher-Modul (bis 08.11.2026 auch nach jedem Export);
    dessen _run_active-Flag verhindert einen zweiten parallelen Lauf."""
    alert_log_message = Signal(str)  # rote Konsolen-Zeilen

    def _do_work(self) -> dict:
        from musicautomate.core.followed_artists_check import FollowedArtistsCheck
        check = FollowedArtistsCheck(
            log=self._log,
            alert_log=lambda msg: self.alert_log_message.emit(msg),
        )
        return check.run(progress_cb=lambda c, t: self.progress.emit(c, t),
                         cancel_check=self._is_cancelled)


class SpotifyLoginWorker(WorkerBase):
    """Spotify-Login (neu) durchfuehren — Einstellungen > Spotify API >
    "Jetzt anmelden". Erzwingt den OAuth-Browser mit Konto-Dialog
    (make_spotify force_login=True: Cache-Token wird ignoriert, nicht nur bei
    fehlenden Scopes), prueft das neue Token mit einem billigen Call und
    liefert den Nutzernamen — so sieht man im Log, WELCHES Konto jetzt
    angemeldet ist. Noetig, wenn das Cache-Token nicht alle Scopes der App
    hat (z.B. nach dem neuen user-follow-modify, 18.10.2026) oder das falsche
    Spotify-Konto autorisiert wurde (21.10.2026: gueltiges Token, aber 403
    'user is not registered' — ohne force_login oeffnete sich nie ein
    Browser). Bis dahin zeigen die Playlist-/Watcher-Vorschauen nur den
    Login-Hinweis bzw. den 403-Fehler. Der Browser-Schritt hat ein Zeitlimit
    und endet per cancel() (stop_workers beim Schliessen/Sprachwechsel)
    sauber — kein terminate() mit offenem Callback-Port, der Knopf kommt
    ueber den Fehlerpfad zurueck."""

    def _do_work(self) -> dict:
        from musicautomate.core.config import Config
        from musicautomate.core.spotify_session import make_spotify
        cfg = Config()
        sp = make_spotify(
            cfg["spotify_client_id"], cfg["spotify_client_secret"], cfg["spotify_redirect_uri"],
            open_browser=True, log=self._log, force_login=True,
            cancel_check=self._is_cancelled,
        )
        me = sp.current_user() or {}
        return {"user": me.get("display_name") or me.get("id") or "?"}


class ArtistFollowWorker(WorkerBase):
    """Artist auf Spotify folgen / entfolgen (Watcher-Modul, Rechtsklick).
    Oeffnet NIE den OAuth-Browser: spotipys Login-Server blockiert ohne
    Timeout, ein abgebrochener Login liesse diesen Worker (und damit das
    Kontextmenue) fuer die ganze Sitzung haengen. Fehlt ein brauchbares
    Token (z.B. einmalig wegen des neuen Scopes user-follow-modify), meldet
    der Worker einen Fehler mit Hinweis auf "Watcher ausfuehren" — der Lauf
    darf den Login oeffnen."""

    def __init__(self, artist_id: str, name: str, follow: bool, parent=None):
        super().__init__(parent)
        self._artist_id = artist_id
        self._name = name
        self._follow = follow

    def _do_work(self) -> dict:
        from musicautomate.core.artist_watch_status import set_follow_state
        from musicautomate.core.config import Config
        from musicautomate.core.spotify_session import make_spotify
        from musicautomate.core.i18n import t
        cfg = Config()
        sp = make_spotify(
            cfg["spotify_client_id"], cfg["spotify_client_secret"], cfg["spotify_redirect_uri"],
            open_browser=False, log=self._log,
        )
        cache_handler = getattr(getattr(sp, "auth_manager", None), "cache_handler", None)
        if cache_handler is not None and cache_handler.get_cached_token() is None:
            raise RuntimeError(t("Spotify-Login nötig — zuerst „Watcher ausführen“ (öffnet den Login), dann erneut versuchen."))
        set_follow_state(sp, self._artist_id, self._name, self._follow)
        return {"artist_id": self._artist_id, "name": self._name, "follow": self._follow}


class FinderWorker(WorkerBase):
    upgrade_found = Signal(str)      # upgrade line
    playlist_loaded = Signal(list)   # list[dict] mit id/title/artist/duration_ms/cover_url
    dedup_progress = Signal(int, int)  # Fortschritt des zentralen Library-Abgleichs
    # Playlist-Ansicht live nachziehen (Pendant zu DownloadWorker.track_removed):
    # track_removed: Spotify-Track-ID, sobald der Finder den Track aus der
    #   Playlist entfernt hat (Fund, Spotify-Swap, Library-Duplikat) — sofort
    #   pro Track, nicht erst am Ende des Laufs.
    # track_inserted: (Anker-Track-ID, Track-Dict) — die laengere Spotify-
    #   Version wurde an der Position des Ankers eingefuegt ("" = ans Ende).
    track_removed = Signal(str)
    track_inserted = Signal(str, dict)
    # (Track-ID, Zustand, Label) — Lauf-Zustand pro Track fuer die
    # Hervorhebung in der Ansicht (bis zu max_workers Tracks gleichzeitig
    # "active"): "done" = Upgrade gefunden, "skip" = uebersprungen (Library/
    # Skip-Liste), "bad" = kein Ersatz, "warn" = unvollstaendig/abgebrochen.
    track_state = Signal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._finder = None
        self._hurry = False

    def hurry_links(self) -> None:
        """FinderPage.stop_workers: die Fund-Links am Lauf-Ende mit kurzen
        Pausen oeffnen (ExtendedFinder.hurry_links) — der GUI-Thread wartet.
        Gemerkt, falls der Finder noch nicht gebaut ist."""
        self._hurry = True
        finder = self._finder
        if finder is not None:
            finder.hurry_links()

    def _do_work(self) -> dict:
        from musicautomate.core.extended_finder import ExtendedFinder
        self._finder = ExtendedFinder(
            log=self._log,
            upgrade_cb=lambda line: self.upgrade_found.emit(line),
        )
        if self._hurry:
            self._finder.hurry_links()
        return self._finder.run(
            progress_cb=lambda c, t: self.progress.emit(c, t),
            playlist_cb=lambda tracks: self.playlist_loaded.emit(tracks),
            dedup_cb=lambda c, t: self.dedup_progress.emit(c, t),
            track_removed_cb=lambda tid: self.track_removed.emit(tid),
            track_inserted_cb=lambda before_id, entry: self.track_inserted.emit(before_id, entry),
            track_state_cb=lambda tid, state, label: self.track_state.emit(tid, state, label),
        )

    def cancel(self):
        super().cancel()
        if self._finder:
            self._finder.stop()


class ToolBootstrapWorker(WorkerBase):
    """Hintergrund-Worker fuer den Tool-Bootstrap.

    Prueft beim App-Start ob ffmpeg/mp3gain/zotify/geckodriver vorhanden sind
    und installiert fehlende automatisch in %APPDATA%/MusicAutomate/tools/.
    Non-blocking — die GUI ist waehrenddessen bedienbar, der Bootstrap-Log
    erscheint im Log-Panel.
    """

    def _do_work(self) -> dict:
        from musicautomate.core.tool_installer import ensure_all_tools
        results = ensure_all_tools(log=self._log)
        return {"results": results}


class MP3GainWorker(WorkerBase):
    track_result = Signal(dict)  # per-Track Result-Dict fuer Live-Updates

    def __init__(self, files: list, parent=None):
        super().__init__(parent)
        self._files = files

    def _do_work(self) -> dict:
        from musicautomate.core.mp3gain import MP3Gain
        mp3gain = MP3Gain(log=self._log)
        mp3gain.file_claim = self._file_claim()
        return mp3gain.process(
            self._files,
            progress_cb=lambda c, t: self.progress.emit(c, t),
            cancel_check=self._is_cancelled,
            result_cb=lambda r: self.track_result.emit(r),
        )


class AutoCueWorker(WorkerBase):
    """Ein Auftrag an autocue (Auto-Cue, 11/2026) ueber core.autocue_bridge:
    status, write (vorschlag --schreiben), undo (zurueck --lauf), lernstand
    oder lernen (lernen --auto: autocue startet das Lernen selbst
    abgekoppelt und kehrt sofort zurueck — der Lernprozess laeuft nie in
    diesem Worker). Gestartet und ausgewertet
    vom AutoCueService (gui/widgets/autocue_service.py), nie von einer Page.

    kwargs gehen als Schluesselwort-Argumente an die Bruecken-Funktion (cfg,
    entries/paths/run_id, work_dir, ...). Sonderschluessel "prepare": eine
    Funktion prepare(cancel_check) -> dict, die HIER im Thread vor dem
    Aufruf laeuft (Exportliste lesen, Serato frisch pruefen — beides I/O,
    nie auf dem GUI-Thread). Ihr dict landet im Ergebnis; sein Schluessel
    "kwargs" ergaenzt die Aufruf-Argumente, "refused" (True/Grund) laesst
    den Aufruf ganz aus (z.B. Serato laeuft doch).

    finished_result: {"action", "result": BridgeResult als dict (None bei
    refused), plus die prepare-Felder}; dasselbe dict steht danach auch in
    result_payload (AutoCueService.stop() liest es nach seinem wait(), wenn
    das Signal nicht mehr zugestellt wird). progress kommt aus on_progress
    der Bruecke, track_event(path, status) aus ihrem on_event — je
    "track"-Ereignis von autocue (vorschlag: status, zurueck: result), beides
    nur bei write/undo. Die Bruecke ruft on_event im Worker-Thread; das
    Signal kommt gequeued im GUI-Thread an.

    Abbruch: beim Schliessen (AutoCueService.stop()) und per "Stop" im Modul
    Auto-Cue (AutoCueService.cancel_job()): cancel() -> die
    Bruecke legt bei write/undo die Stoppdatei an (autocue haelt zwischen
    zwei Tracks an) und beendet den Prozessbaum nach STOP_GRACE_S selbst
    (kill_tree; Abwuergen ist sicher, autocue ersetzt Dateien atomar);
    status/lernstand beendet sie sofort. graceful_wait_ms (je Instanz) ist
    die Obergrenze, bis die Bruecke danach zurueckkehrt
    (autocue_bridge.cancel_bound_s) — so wartet stop() IMMER laenger als der
    eigene kill_tree der Bruecke und terminate() bleibt ein letztes Mittel
    fuer einen Thread, der wirklich haengt. lernen ist nicht abbrechbar
    (autocue spaltet dabei den Lernprozess ab) und kehrt sofort zurueck.

    Einrichtung (04.12.2026): setup_check (einrichten
    --pruefen; Fortschritt, abbrechbar — autocue liest nur), setup_apply,
    train (lernen --neu; nie abbrechbar), train_cancel (lernen
    --abbrechen) und model_use (modell --verwenden); device_check (geraet;
    nur lesend, abbrechbar). Ein "phase"-Ereignis von autocue kommt als
    phase(name)."""

    # Gnadenfrist der Stoppdatei beim Schliessen (statt der 30 s der Bruecke):
    # das Fenster friert waehrend stop() ein; danach kill_tree.
    STOP_GRACE_S = 15
    graceful_wait_ms = 40000  # Klassenwert; jede Instanz rechnet ihn genau aus

    # path, status (vorschlag) bzw. result (zurueck). Beide Signale tragen
    # Python-Objekte unveraendert: Signal(str)/Signal(dict) wandeln jeden
    # String in einen QString, und PySide6 laesst dabei ein einzelnes Surrogat
    # im Dateinamen stillschweigend weg — die Zeile traefe eine andere Datei
    # (Zusammenbau 04.12.2026, tests/test_autocue_surrogates.py).
    track_event = Signal(object, object)
    finished_result = Signal(object)  # {"action", "result": BridgeResult als dict, ...}
    phase = Signal(str)  # name eines "phase"-Ereignisses (einrichten --pruefen)

    # Aktion -> (Funktion der Bruecke, bekommt on_progress + on_event, bekommt cancel_check)
    ACTIONS = {
        "status": ("status", False, True),
        "write": ("write", True, True),
        "undo": ("undo", True, True),
        "lernstand": ("learning_state", False, True),
        "lernen": ("launch_learning", False, False),
        # Einrichtung (MainWindow.open_autocue_setup -> AutoCueService.run_setup_job)
        "setup_check": ("setup_check", True, True),
        "setup_apply": ("setup_apply", False, False),
        "train": ("launch_training", False, False),
        "train_cancel": ("cancel_training", False, False),
        "model_use": ("use_model", False, False),
        # geraet: nur lesend, abbrechbar
        "device_check": ("device_check", False, True),
    }
    # Aktionen mit Stoppdatei (Gnadenfrist STOP_GRACE_S statt Sofort-Kill).
    STOPPABLE = frozenset({"write", "undo"})

    def __init__(self, action: str, kwargs: dict, bridge=None, parent=None):
        super().__init__(parent)
        if action not in self.ACTIONS:
            raise ValueError(f"unbekannte Auto-Cue-Aktion: {action!r}")
        self._action = action
        self._kwargs = dict(kwargs or {})
        # Injizierbar (Tests geben ein Fake-Modul); None = core.autocue_bridge.
        self._bridge = bridge
        self.result_payload = None
        # Konstanten immer aus der echten Bruecke (Standardbibliothek, leicht).
        from musicautomate.core import autocue_bridge
        grace = self.STOP_GRACE_S if action in self.STOPPABLE else 0
        self.graceful_wait_ms = int(autocue_bridge.cancel_bound_s(grace) * 1000)

    @property
    def action(self) -> str:
        return self._action

    def run(self):
        # Eigenes run() ohne run_with_autoinstall: die Bruecke braucht nur die
        # Standardbibliothek, ein Paket nachzuinstallieren gibt es hier nicht.
        try:
            result = self._do_work()
        except Exception as e:
            self.error.emit(str(e) or type(e).__name__)
            return
        self.result_payload = result
        self.finished_result.emit(result)

    def _do_work(self) -> dict:
        bridge = self._bridge
        if bridge is None:
            from musicautomate.core import autocue_bridge as bridge
        name, with_progress, with_cancel = self.ACTIONS[self._action]
        kwargs = dict(self._kwargs)
        prepare = kwargs.pop("prepare", None)
        out: dict = {"action": self._action, "result": None}
        if prepare is not None:
            extra = dict(prepare(self._is_cancelled) or {})
            kwargs.update(extra.pop("kwargs", None) or {})
            out.update(extra)
            if extra.get("refused"):
                return out
            if with_cancel and self._is_cancelled():
                # Waehrend prepare (Serato-Pruefung, Exportliste) abgebrochen —
                # App wird geschlossen: autocue gar nicht erst starten.
                out["refused"] = "abgebrochen"
                return out
        if with_progress:
            kwargs["on_progress"] = self.progress.emit
            kwargs["on_event"] = self._on_bridge_event
        if with_cancel:
            kwargs["cancel_check"] = self._is_cancelled
        if self._action in self.STOPPABLE:
            kwargs.setdefault("stop_grace_s", self.STOP_GRACE_S)
        result = getattr(bridge, name)(**kwargs)
        out["result"] = self._as_dict(result)
        return out

    def _on_bridge_event(self, event) -> None:
        """on_event der Bruecke (Worker-Thread): ein "track"-Ereignis mit Pfad
        wird zu track_event(path, status); status kommt aus "status"
        (vorschlag) bzw. "result" (zurueck); ein "phase"-Ereignis wird zu
        phase(name). Alles andere faellt weg."""
        if isinstance(event, dict) and event.get("event") == "phase":
            name = event.get("name")
            if isinstance(name, str) and name:
                self.phase.emit(name)
            return
        if not isinstance(event, dict) or event.get("event") != "track":
            return
        path = event.get("path")
        if not isinstance(path, str) or not path:
            return
        status = event.get("status")
        if not isinstance(status, str) or not status:
            status = event.get("result")
        self.track_event.emit(path, status if isinstance(status, str) else "")

    @staticmethod
    def _as_dict(result) -> dict:
        """BridgeResult (oder ein Ersatz) als reines dict — Signale tragen
        Daten, keine Objekte mit Verhalten. Eine blosse Zahl (alter
        Lern-Start: PID) wird zu {"pid": ...}."""
        if result is None or isinstance(result, (int, bool)):
            return {"pid": result if isinstance(result, int) and not isinstance(result, bool) else None}
        to_dict = getattr(result, "to_dict", None)
        if callable(to_dict):
            return dict(to_dict())
        if isinstance(result, dict):
            return dict(result)
        return dict(vars(result))


class DiscoveryWorker(WorkerBase):
    """Leichter Hintergrund-Scan fuer die Auto-Discovery der Pages.

    Fuehrt eine reine Daten-Sammelfunktion im Thread aus -- KEIN QWidget- oder
    QPixmap-Zugriff (QImage ist thread-safe, QPixmap nicht). Das Ergebnis wird
    als {"payload": ...} via finished_result emittiert, sodass die Page die
    Tabelle erst im Main-Thread baut und die GUI waehrend des I/O nicht haengt.
    """

    # Zwischenstand vor dem Ergebnis ({"payload": ...}) — nur mit partial=True
    # (Verlauf der Export-Seite: die Zeilen, bevor die Genre-Tags gelesen sind).
    partial_result = Signal(dict)

    def __init__(self, scan_fn, parent=None, *, partial: bool = False):
        super().__init__(parent)
        self._scan_fn = scan_fn
        # partial=True: scan_fn(cancel, publish) — publish(payload) meldet
        # einen Zwischenstand (partial_result), das Ergebnis kommt danach.
        self._partial = partial

    def _publish(self, payload) -> None:
        self.partial_result.emit({"payload": payload})

    def run(self):
        # Eigenes run() ohne run_with_autoinstall: Discovery braucht keine
        # Paket-Nachinstallation und meldet Fehler direkt. Emittiert immer
        # (auch bei payload=None -- das ist ein gueltiges Signal).
        try:
            if self._partial:
                payload = self._scan_fn(self._is_cancelled, self._publish)
            else:
                payload = self._scan_fn(self._is_cancelled)
        except Exception as e:
            self.error.emit(str(e))
            return
        self.finished_result.emit({"payload": payload})
