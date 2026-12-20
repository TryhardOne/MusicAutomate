"""Gemeinsame Basis der beiden Spotify-Module (Downloader, Extended Finder).

Buendelt, was beide Seiten identisch brauchen:

- Playlist-URL-Zeile (_make_url_row) und Playlist-Ansicht-Callbacks
  (_on_playlist_loaded / _on_track_state / _on_track_removed). Die Ansicht
  ist nicht anklickbar — der Lauf meldet pro Track seinen Zustand
  (track_state: aktiv / fertig / uebersprungen / kein Ersatz …), die
  Kachel bzw. Zeile wird entsprechend hervorgehoben und bleibt danach
  farblich hinterlegt stehen (seit 09.10.2026; vorher verschwand sie mit
  dem Playlist-Remove).
- Playlist-Vorschau beim Oeffnen: refresh() laedt die Spotify-Playlist im
  Hintergrund ueber den Discovery-Mechanismus der BasePage (DiscoveryWorker,
  Ergebnis wird bei laufendem Haupt-Worker verworfen) — statt erst beim
  Start eines Laufs (playlist_cb des Workers). Die Vorschau oeffnet NIE den
  OAuth-Browser (Gate auf gecachtes Token + Client ohne Browser); ohne
  brauchbares Token zeigt sie nur einen Hinweis, der Lauf-Start darf den
  Browser weiterhin oeffnen.
- Auto-Beenden: Kaestchen unter dem Hero (Status/Progress); nach dem REGULAEREN Ende
  eines Laufs bittet die Seite das Hauptfenster um das Beenden
  (MainWindow.quit_when_runs_finished wartet auf Laeufe anderer Module,
  closeEvent raeumt Worker ab und beendet die App). Nicht nach Stop, nicht
  nach Fehler. Session-Zustand, bewusst nicht in der Config persistiert.
"""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit

from musicautomate.core.config import Config
from musicautomate.core.i18n import t
from musicautomate.core.logger import AppLogger
# KEIN Import aus core.spotify_session auf Modulebene: das zieht spotipy ->
# redis -> asyncio nach (~0,3 s warm, nach dem Booten Sekunden), und dieses
# Modul wird beim ersten Klick auf Downloader/Extended Finder auf dem
# GUI-Thread importiert — die GUI hing, bevor Seite und Lade-Animation
# erschienen (12.11.2026). core.spotify_playlist ist bewusst spotipy-frei;
# describe_network_error wird im Worker-Thread der Vorschau importiert
# (_discovery_scan_fn). Regressionsbremse: tests/test_startup_warmup.py.
from musicautomate.core.spotify_playlist import (
    SpotifyLoginRequired, has_cached_spotify_token, load_playlist_entries,
)
from musicautomate.gui.pages.base_page import BasePage

# Payload-Marker der Vorschau: kein brauchbares Spotify-Token (z.B. totes
# Refresh-Token, das erst make_spotify erkennt) — Hinweis statt Fehler.
PREVIEW_LOGIN_REQUIRED = "login-required"
# Statuszeile ohne brauchbares Token. "Start eines Laufs", nicht "Start":
# gemeint ist der Start-Button, nicht der Programmstart.
LOGIN_HINT = "Spotify-Login nötig — Einstellungen ▸ Spotify API ▸ „Jetzt anmelden“ (oder einen Lauf starten), dann lädt die Playlist."


class SpotifyPlaylistPage(BasePage):
    # Kurze Pause vor dem Beenden, damit Endstatus und letzte Logzeilen
    # noch sichtbar/geschrieben sind.
    AUTO_QUIT_DELAY_MS = 1500
    # Downloader/Finder fassen vorhandene Dateien nicht an — Vorhoeren
    # waehrend des (minutenlangen) Laufs ist hier erlaubt (BasePage-Doku).
    PREVIEW_DURING_RUN = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self._url_input: QLineEdit | None = None
        self._auto_quit_check: QCheckBox | None = None
        self._auto_quit_timer: QTimer | None = None

    # ------------------------------------------------------------------
    # Aufbau-Helfer
    # ------------------------------------------------------------------

    def _make_url_row(self) -> QHBoxLayout:
        """'Playlist URL:' + Eingabefeld (aus der Config vorbelegt)."""
        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel(t("Playlist URL:"))
        # Mindestbreite statt fixer Breite: bei größerer font_body wird der Text
        # sonst rechts abgeschnitten ("Playlist UR…").
        label.setMinimumWidth(100)
        row.addWidget(label)
        self._url_input = QLineEdit()
        self._url_input.setText(Config()["playlist_url"])
        row.addWidget(self._url_input)
        return row

    def _make_auto_quit_check(self) -> QCheckBox:
        """Kaestchen 'Programm nach Abschluss beenden' (Session-Zustand, nicht
        in der Config). Sitzt auf beiden Seiten unter dem Hero (Status +
        Progress), ueber der Playlist — NICHT in einer eigenen Zeile unter
        dem Splitter: die kostete 30 px und liess bei der Mindestfenster-
        groesse die Kacheln wieder aus ihrem Container ragen."""
        self._auto_quit_check = QCheckBox(t("Programm nach Abschluss beenden"))
        self._auto_quit_check.setObjectName("autoQuitCheck")
        self._auto_quit_check.setToolTip(t(
            "Beendet MusicAutomate automatisch, sobald der laufende Lauf regulär abgeschlossen ist — nicht nach Stop oder Fehler."
        ))
        return self._auto_quit_check

    def _make_auto_quit_row(self) -> QHBoxLayout:
        """Eigene, rechtsbuendige Zeile fuer das Kaestchen (DownloadPage); der
        Finder haengt es in seine Status-/Skip-Zeile."""
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(self._make_auto_quit_check())
        return row

    # ------------------------------------------------------------------
    # Lebenszyklus
    # ------------------------------------------------------------------

    def refresh(self):
        """Seite wurde geoeffnet: URL aus der Config, Playlist-Vorschau laden.
        Subclasses haengen ihre Extras an (super().refresh() zuerst)."""
        if self._url_input is not None:
            self._url_input.setText(Config()["playlist_url"])
        self._refresh_playlist_preview()

    def _prepare_run(self):
        """Vor dem Start eines Laufs (Start-Button): eine laufende Vorschau
        abbrechen (der Lauf laedt die Playlist selbst) und ein noch geplantes
        Auto-Beenden verwerfen (sonst schloesse der Timer des vorigen Laufs
        das Fenster mitten im neuen)."""
        self._cancel_playlist_preview()
        self._cancel_auto_quit()
        # Der Lauf laedt die Playlist selbst (playlist_cb) — bis sie da ist
        # (_on_playlist_loaded) laeuft die Lade-Animation ueber den Kacheln.
        self._start_loading(t("Lade Spotify-Playlist..."))

    # ------------------------------------------------------------------
    # Playlist-Vorschau (Discovery-Hooks der BasePage)
    # ------------------------------------------------------------------

    def _refresh_playlist_preview(self):
        if self._is_busy():
            # Der Lauf laedt die Playlist selbst (playlist_cb) und zieht sie
            # live nach — eine Vorschau kaeme ihm nur in die Quere.
            return
        worker = self._scan_worker
        if worker is not None and worker.isRunning():
            # Vorschau laeuft bereits (Tab weg und sofort wieder hin) — ihr
            # Ergebnis kommt gleich, KEIN zweiter Lauf hinterher. Ausnahme:
            # sie wurde schon abgebrochen (Lauf-Start), ihr Ergebnis (None)
            # wird verworfen — dann nach ihrem Ende neu laden (BasePage
            # startet bei _scan_pending in _on_discovery_done neu).
            if worker._is_cancelled():
                self._scan_pending = True
            return
        if not has_cached_spotify_token():
            self._set_preview_status(t(LOGIN_HINT))
            return
        self._dirty = True
        self._start_discovery()

    def _cancel_playlist_preview(self):
        """Laufende Vorschau abbrechen. Ein trotzdem noch eintreffendes
        Ergebnis verwirft _on_discovery_done (Haupt-Worker laeuft), einen
        spaeten Fehler verwirft _on_discovery_error (Worker gecancelt)."""
        worker = self._scan_worker
        if worker is not None and worker.isRunning():
            worker.cancel()
        self._scan_pending = False
        self._stop_loading()

    def _loading_target(self):
        return getattr(self, "_playlist_table", None)

    def _discovery_scan_fn(self):
        log = self._log

        def scan(cancel_check):
            try:
                return load_playlist_entries(log=log, cancel_check=cancel_check)
            except SpotifyLoginRequired:
                return PREVIEW_LOGIN_REQUIRED
            except Exception as exc:
                # Netz-/Timeout-Fehler lesbar machen (der Worker meldet str(e));
                # alle anderen Texte bleiben, wie sie sind. Import erst hier,
                # im Worker-Thread (siehe Kommentar bei den Modul-Importen).
                from musicautomate.core.spotify_session import describe_network_error
                raise RuntimeError(describe_network_error(exc)) from exc
        return scan

    def _preview_may_set_status(self) -> bool:
        """Hook: darf die Vorschau die Statuszeile beschreiben? Die
        DownloadPage sagt Nein, solange der Zotify-Erstlogin-Hinweis dort
        steht (er erklaert den offenen Browser und den grauen Start-Button)."""
        return True

    def _set_preview_status(self, text: str):
        if self._preview_may_set_status():
            self._status.setText(text)

    def _on_discovery_started(self):
        self._set_preview_status(t("Lade Spotify-Playlist..."))
        # Kacheln bleiben sonst leer, bis Spotify die Playlist liefert.
        self._start_loading(t("Lade Spotify-Playlist..."))

    def _populate_from_payload(self, payload):
        if payload is None:
            return  # abgebrochen — Ansicht unveraendert lassen
        if payload == PREVIEW_LOGIN_REQUIRED:
            self._set_preview_status(t(LOGIN_HINT))
            return
        self._on_playlist_loaded(payload)
        self._set_preview_status(t("Playlist: {count} Tracks").format(count=len(payload)))

    def _on_discovery_error(self, msg: str):
        # Gegenstueck zum Busy-Guard in BasePage._on_discovery_done: ein
        # spaeter Fehler einer abgebrochenen Vorschau (der laufende Request
        # laesst sich nicht unterbrechen) darf weder die Statuszeile des
        # Laufs ueberschreiben noch eine irrefuehrende Logzeile erzeugen.
        worker = self._scan_worker
        if self._is_busy() or (worker is not None and worker._is_cancelled()):
            return
        self._set_preview_status(t("Playlist konnte nicht geladen werden: {msg}").format(msg=msg))
        self._log(t("Playlist-Vorschau: {msg}").format(msg=msg))

    # ------------------------------------------------------------------
    # Playlist-Ansicht (Lauf UND Vorschau)
    # ------------------------------------------------------------------

    def _on_playlist_loaded(self, tracks: list):
        self._stop_loading()
        self._playlist_table.set_tracks(tracks)
        # Track-Filter im LogPanel vorab mit der kompletten Playlist befuellen
        # (gleiche Label-Konvention wie die per-Track-Logzeilen).
        AppLogger().announce_tracks([
            f"{track.get('artist', '')} - {track.get('title', '')}".strip(" -")
            for track in tracks
        ])

    def _on_track_state(self, track_id: str, state: str, label: str = ""):
        """Der Lauf meldet den Zustand eines Tracks (Worker.track_state):
        "active" waehrend der Verarbeitung (Kachel wird sichtbar angewaehlt
        und in den Bildbereich gescrollt), danach "done" (gruen), "skip"
        (grau), "warn" (gelb) oder "bad" (rot) mit dem Label des Cores als
        Badge. Unbekannte IDs (nie angezeigt) sind ein No-op."""
        self._playlist_table.set_track_state(track_id, state, label)

    def _finish_active_tracks(self, result: dict | None = None, error: bool = False) -> int:
        """Lauf-Ende (_on_finished/_on_error): Tracks, die noch als "active"
        (weiss, "Läuft") markiert sind, gelb abschliessen — nach Stop (Worker
        gecancelt / result['aborted']) als "Abgebrochen", nach einem Fehl-
        Lauf als "Fehler", sonst als "Unvollständig" (z.B. zotify-Crash
        mitten im Track, Download ohne Playlist-Match). Ohne diesen Sweep
        bliebe die Kachel bis zum naechsten Lauf weiss "angewaehlt"
        (Review 09.10.2026). Returns: Anzahl umgestellter Kacheln."""
        self._stop_loading()  # Lauf endete, bevor die Playlist kam (Login/Fehler)
        worker = self._worker
        cancelled = getattr(worker, "_is_cancelled", None)
        if error:
            label = t("Fehler")
        elif (result and result.get("aborted")) or (callable(cancelled) and cancelled()):
            label = t("Abgebrochen")
        else:
            label = t("Unvollständig")
        return self._playlist_table.finish_active("warn", label)

    def _on_track_removed(self, track_id: str):
        """Der Lauf hat den Track aus der Spotify-Playlist entfernt (Download,
        Fund in einem Shop, Spotify-Swap, Library-Duplikat) — sofort nach dem
        jeweiligen Track. Die Kachel bleibt STEHEN und wird als erledigt
        (gruen, "Entfernt") hinterlegt — ein praeziseres Ergebnis des Cores
        ("Geladen", "Upgrade", "In Library" …) bleibt erhalten (override=
        False). Unbekannte IDs (nie angezeigt) sind ein No-op."""
        self._playlist_table.set_track_state(track_id, "done", t("Entfernt"), override=False)

    # ------------------------------------------------------------------
    # Auto-Beenden
    # ------------------------------------------------------------------

    def _maybe_auto_quit(self, result: dict | None = None) -> bool:
        """Am Ende eines Laufs (_on_finished): bei gesetztem Kaestchen das
        Beenden anstossen — nur nach REGULAEREM Ende: nicht wenn der User
        gestoppt hat (Worker gecancelt) und nicht nach einem Fehl-Lauf
        (result['aborted'], z.B. ungueltige Playlist-URL). Returns: True
        wenn das Beenden geplant wurde."""
        check = self._auto_quit_check
        if check is None or not check.isChecked():
            return False
        if result and result.get("aborted"):
            return False
        worker = self._worker
        cancelled = getattr(worker, "_is_cancelled", None)
        if callable(cancelled) and cancelled():
            return False
        self._log(t("Lauf abgeschlossen — MusicAutomate wird beendet."))
        # GENAU EIN page-eigener Timer (kein QTimer.singleShot mit gebundener
        # Methode): wird die Page vorher abgebaut (Sprachwechsel), stirbt der
        # Timer mit ihr; ein neuer Lauf-Start (_prepare_run) stoppt ihn.
        self._cancel_auto_quit()
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(self._fire_auto_quit)
        timer.start(self.AUTO_QUIT_DELAY_MS)
        self._auto_quit_timer = timer
        return True

    def _cancel_auto_quit(self):
        timer = self._auto_quit_timer
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._auto_quit_timer = None

    def _fire_auto_quit(self):
        """Timer-Ende: erneut pruefen — der User kann das Kaestchen inzwischen
        abgewaehlt oder einen neuen Lauf gestartet haben."""
        self._cancel_auto_quit()
        check = self._auto_quit_check
        if check is None or not check.isChecked() or self._is_busy():
            return
        self._auto_quit()

    def _auto_quit(self):
        """Hauptfenster um das Beenden bitten: MainWindow.quit_when_runs_finished
        wartet, bis Laeufe ANDERER Module fertig sind (closeEvent wuerde sie
        abwuergen), und schliesst dann — closeEvent stoppt alle Worker und
        beendet die Anwendung. Ohne MainWindow (Tests) direkt schliessen."""
        win = self.window()
        request = getattr(win, "quit_when_runs_finished", None)
        if callable(request):
            request(self)
        else:
            win.close()
