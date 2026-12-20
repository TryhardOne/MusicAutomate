"""
Basis-Klasse für alle Modul-Seiten.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QProgressBar, QSizePolicy,
)
from PySide6.QtCore import QEventLoop, Signal, QSize, QThread, QTimer, Qt

from musicautomate.core.trash import send_to_trash
from musicautomate.gui.icons import get_icon, strip_label, BTN_GLYPH_ICONS

from musicautomate.core.i18n import t
from musicautomate.gui.styles import BEATPORT_GREEN, start_button_fg
from musicautomate.gui.widgets.workers import DiscoveryWorker
from musicautomate.gui.widgets.beatport_widgets import (
    HeroHeader, PlayButton, MODULE_EYEBROWS,
)
from musicautomate.gui.widgets import preview_player


class BasePage(QWidget):
    """Gemeinsame Basis für alle Modul-Seiten."""
    # module_name, message, level ("" oder "alert"), track ("" oder "Artist - Titel")
    log_signal = Signal(str, str, str, str)
    # module_name, status_text, current, total, state (idle|running|done|stopped)
    # — fuettert die Player-Leiste (MainWindow) und die Hero-Kennzahl.
    run_changed = Signal(str, str, int, int, str)

    MODULE_NAME = "Base"

    # Discovery-Pages (die ein Verzeichnis automatisch einlesen) setzen das auf
    # True; dann meldet der MainWindow-Verzeichniswächter Änderungen via
    # mark_dirty(). Andere Pages bleiben False.
    WATCHES_MUSIC_DIR = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = None          # Haupt-Worker (Erkennung/Export/...)
        self._scan_worker = None     # Hintergrund-Discovery-Worker
        self._dirty = True           # True = Verzeichnis seit letztem Scan geändert
        self._scan_pending = False   # Änderung kam während ein Scan lief
        self._scan_seq = 0           # laufende Nummer des aktuellen Discovery-Scans
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(24, 20, 24, 12)
        self._layout.setSpacing(12)

    def refresh(self):
        """Wird aufgerufen wenn die Seite sichtbar wird. Discovery-Pages lesen
        nur dann neu ein, wenn sich das überwachte Verzeichnis seit dem letzten
        Mal geändert hat (_dirty) — sonst ist der Seitenwechsel sofort da.
        Nicht-Discovery-Pages überschreiben refresh() für Config-Reload."""
        if not self._dirty:
            return
        if self._is_busy():
            return  # Haupt-Worker läuft -> _dirty bleibt, Reload folgt später
        self._start_discovery()

    def on_leave(self):
        """Wird aufgerufen, wenn von dieser Seite WEG zu einer anderen
        gewechselt wird (Gegenstueck zu refresh()). Default: nichts tun.
        Pages mit seiten-gebundener Hintergrund-Aktivitaet, die nicht ueber
        die Seite hinaus weiterlaufen soll, brechen sie hier ab — siehe
        DownloadPage (Zotify-Erstlogin)."""
        pass

    def stop_workers(self):
        """Bricht ALLE laufenden QThread-Worker dieser Page ab und wartet auf
        ihr Ende. Generisch ueber alle QThread-Attribute statt einer festen
        Attribut-Liste — damit kuenftige Worker (z.B. _login_worker,
        _dupe_worker, _activity_worker) nicht vergessen werden und der QThread
        nicht auf einem geloeschten Page-Objekt weiterlaeuft ('QThread:
        Destroyed while thread is still running'). Wird vom MainWindow beim
        Sprachwechsel und beim Schliessen aufgerufen."""
        for val in list(vars(self).values()):
            # Widgets mit eigenem QThreadPool (PlaylistTable-Cover-Loader)
            # zuerst entleeren — ihr Destruktor wuerde sonst die komplette
            # Download-Warteschlange abwarten (Audit 2026-08-31).
            shutdown_pool = getattr(val, "shutdown_pool", None)
            if callable(shutdown_pool):
                try:
                    shutdown_pool()
                except Exception:
                    pass
            if isinstance(val, QThread) and val.isRunning():
                cancel = getattr(val, "cancel", None)
                if callable(cancel):
                    try:
                        cancel()
                    except Exception:
                        pass
                # Datei-schreibende Worker (ExportWorker) deklarieren eine
                # laengere Graceful-Wartezeit: terminate() mitten in
                # shutil.copy2 hinterlaesst halbe Dateien in der Library
                # (Audit 2026-08-30). cancel() greift dort zwischen den
                # Dateien; hier nur noch als allerletztes Mittel terminieren.
                val.wait(int(getattr(val, "graceful_wait_ms", 3000)))
                if val.isRunning():
                    val.terminate()
                    val.wait(1000)
                    # Der abgewuergte Thread hebt seine Player-Sperren nicht
                    # mehr selbst auf (kein finally nach terminate).
                    claim = getattr(val, "_claim", None)
                    if claim is not None:
                        try:
                            claim.abandon()
                        except Exception:
                            pass
        # Die Page wird abgebaut: ihr Lauf meldet kein Ende mehr — Sperren fuer
        # den Vorhoer-Player nicht bis zum App-Ende stehen lassen.
        self._release_run_files()

    # ------------------------------------------------------------------
    # Dateien eines Laufs fuer den Vorhoer-Player sperren
    # ------------------------------------------------------------------

    def _claim_run_files(self, paths) -> None:
        """Dateien, die der anstehende Lauf SICHER loescht/verschiebt/ersetzt
        (Export: der eingefrorene Plan): im Player sperren und — nur wenn
        genau eine davon geladen ist — freigeben. VOR dem Start des Workers
        rufen (GUI-Thread); aufgehoben beim Lauf-Ende (_set_run_state) bzw.
        in stop_workers. Laeufe, die erst mittendrin wissen, welche Datei sie
        anfassen (Genre, Cover, MP3Gain), melden sie stattdessen aus dem Core
        an (core.file_claim)."""
        paths = [str(p) for p in paths if p]
        if not paths:
            return
        preview_player.claim_files(paths)
        self._run_claims = list(getattr(self, "_run_claims", ())) + paths

    def _release_run_files(self) -> None:
        claims = getattr(self, "_run_claims", None)
        if claims:
            self._run_claims = []
            preview_player.unlock_paths(claims)

    def _is_busy(self) -> bool:
        """True solange ein Haupt-Worker läuft — dann kein Discovery-Reload."""
        return self._worker is not None and self._worker.isRunning()

    def mark_dirty(self):
        """Vom Verzeichniswächter (MainWindow) aufgerufen, wenn sich das
        überwachte Verzeichnis geändert hat. Markiert die Daten als veraltet und
        lädt sofort im Hintergrund neu, falls die Page gerade sichtbar ist."""
        self._dirty = True
        if self.isVisible():
            self.refresh()

    def _start_discovery(self):
        """Startet den Hintergrund-Scan. Läuft schon einer, wird er nach dessen
        Ende erneut gestartet (zwischenzeitlich kam eine Änderung)."""
        scan_fn = self._discovery_scan_fn()
        if scan_fn is None:
            self._dirty = False
            return
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_pending = True
            return
        self._dirty = False
        self._on_discovery_started()
        self._scan_seq += 1
        self._scan_worker = DiscoveryWorker(scan_fn)
        # Laufende Nummer am Worker (_deliver_discovery_result): das Ergebnis
        # kommt als queued Signal — isRunning() ist direkt nach run() schon
        # False, das Ergebnis liegt aber noch in der Queue. Startet in diesem
        # Fenster ein neuer Scan (mark_dirty), ist das alte Ergebnis veraltet.
        # Gebundene Methode als Slot, KEIN Lambda: PySide trennt eine
        # gebundene Methode beim Abbau der Page automatisch; ein Lambda
        # hielte die Page stark (Zyklus Page -> Worker -> Verbindung ->
        # Lambda -> Page), beim Sprachwechsel blieben alle Discovery-Pages
        # im Speicher (Review 24.10.2026).
        self._scan_worker.scan_seq = self._scan_seq
        self._scan_worker.finished_result.connect(self._on_discovery_result)
        self._scan_worker.error.connect(self._on_discovery_failed)
        self._scan_worker.start()

    def _on_discovery_result(self, result: dict):
        """Slot fuer finished_result. sender() ist der Worker, der gesendet
        hat — seine Nummer entscheidet, ob das Ergebnis noch aktuell ist."""
        worker = self.sender()
        seq = getattr(worker, "scan_seq", self._scan_seq)
        self._deliver_discovery_result(seq, result)

    def _deliver_discovery_result(self, seq: int, result: dict):
        """Ergebnis eines Discovery-Workers zustellen — nur, wenn er noch der
        aktuelle ist. Ein bereits ERSETZTER Worker lieferte einen veralteten
        Stand: angewendet baute er die Tabelle mit alten Werten neu (Genre-
        Mehrfachbearbeitung: alte Genres, Quelle zurueck, Auswahl weg), bevor
        der laufende Scan sie gleich wieder ersetzt. Den ausstehenden
        Neustart (_scan_pending) bedient der laufende Worker in seinem
        _on_discovery_done (Review 24.10.2026)."""
        if seq != self._scan_seq:
            return
        self._on_discovery_done(result)

    def _on_discovery_failed(self, msg: str):
        """Slot fuer error: Lade-Overlay weg, dann der Page-Hook."""
        self._stop_loading()
        self._on_discovery_error(msg)

    def _on_discovery_done(self, result: dict):
        # Ergebnis (oder Verwurf) ist da — die Lade-Animation ist vorbei.
        # Ein noch ausstehender Neustart (_scan_pending) startet sie unten
        # ueber _on_discovery_started gleich wieder.
        self._stop_loading()
        # Hat inzwischen der Haupt-Worker übernommen, gewinnt dessen Ergebnis.
        if not self._is_busy():
            self._populate_from_payload(result.get("payload"))
        if self._scan_pending:
            self._scan_pending = False
            self._start_discovery()

    # ---- Discovery-Hooks: von Discovery-Pages überschrieben ----

    def _discovery_scan_fn(self):
        """Gibt eine Funktion (cancel_check) -> payload zurück, die im Thread
        läuft und Daten sammelt (KEIN QWidget-/QPixmap-Zugriff!). None = die
        Page macht keine Auto-Discovery."""
        return None

    def _on_discovery_started(self):
        """Hook für 'Lade...'-Status, bevor der Hintergrund-Scan startet."""
        pass

    def _populate_from_payload(self, payload):
        """Baut die Tabelle aus dem im Thread gesammelten Payload (Main-Thread)."""
        pass

    def _on_discovery_error(self, msg: str):
        """Hook für Fehler im Hintergrund-Scan. Default: still ignorieren."""
        pass

    # ---- Lade-Overlay (widgets/loading_overlay) ----

    def _loading_target(self):
        """Widget, ueber dem die Lade-Animation liegt (Tabelle, Kacheln).
        None = Page zeigt keine. Pages ueberschreiben das."""
        return None

    def _start_loading(self, text: str = ""):
        """Lade-Overlay ueber dem Ziel-Widget einblenden (lazy angelegt).
        Pages rufen das in _on_discovery_started (und wo sonst Daten
        nachgeladen werden, z.B. Playlist beim Lauf-Start); BasePage
        blendet es bei Ergebnis/Fehler der Discovery wieder aus."""
        target = self._loading_target()
        if target is None:
            return
        overlay = getattr(self, "_loading_overlay", None)
        if overlay is None or overlay.parent() is not target:
            from musicautomate.gui.widgets.loading_overlay import LoadingOverlay
            overlay = LoadingOverlay(target)
            self._loading_overlay = overlay
        overlay.start(text)

    def _stop_loading(self):
        overlay = getattr(self, "_loading_overlay", None)
        if overlay is not None:
            overlay.stop()

    def _is_loading(self) -> bool:
        overlay = getattr(self, "_loading_overlay", None)
        return overlay is not None and overlay.is_active()

    def _ensure_hero(self):
        """HeroHeader (Beatport-Seitenkopf) einmalig anlegen und ans Layout haengen.
        _make_header() und _make_button_row() koennen in beliebiger Reihenfolge
        kommen — der erste Aufruf baut den Hero, der zweite fuellt ihn."""
        hero = getattr(self, "_hero", None)
        if hero is None:
            eyebrow = MODULE_EYEBROWS.get(self.MODULE_NAME, "")
            hero = HeroHeader("", "", eyebrow=t(eyebrow) if eyebrow else "")
            hero.progress.changed.connect(self._on_run_progress)
            self._hero = hero
            self._run_state = "idle"
            self._layout.addWidget(hero)
        return hero

    def _make_header(self, title: str, subtitle: str = ""):
        """Beatport-Hero: Eyebrow (Modulgruppe) · Titel · Untertitel links; rechts
        Kennzahl, Statuszeile (set_status_label) und die 4px-Fortschrittsleiste,
        ganz rechts die Aktions-Buttons aus _make_button_row().
        strip_label(): das fuehrende Emoji entfaellt — Icons sitzen in der Nav."""
        hero = self._ensure_hero()
        hero.set_title(strip_label(title), subtitle)

    def _make_button_row(self, buttons: list[tuple[str, str, callable]]) -> QHBoxLayout:
        """Buttons landen rechts im Hero: Start/Ausfuehren als runder PlayButton
        (Gruen-Verlauf, dunkles Glyph), Stop als Ghost-Kreis, alles andere als
        normaler Button. Die Progress-Bar ist die 4px-Leiste des Heros
        (self._progress, kompatibel zu _make_progress_bar()).

        Rueckgabe: ein leeres QHBoxLayout — die Pages haengen es wie gewohnt per
        addLayout() ein; leere Layout-Items bekommen in QBoxLayout weder Hoehe
        noch Abstand.
        """
        hero = self._ensure_hero()
        for text, obj_name, callback in buttons:
            label = strip_label(text)
            glyph = text.strip()[:1]
            icon_name = BTN_GLYPH_ICONS.get(glyph)
            if obj_name in ("startBtn", "execBtn"):
                btn = PlayButton(label, glyph="play", variant="primary")
            elif obj_name == "stopBtn":
                btn = PlayButton(label, glyph="square", variant="ghost")
            else:
                btn = QPushButton(label)
                if icon_name:
                    btn.setIcon(get_icon(icon_name, "#b3b3b3", 15))
                    btn.setIconSize(QSize(15, 15))
            btn.setObjectName(obj_name)
            btn.clicked.connect(callback)
            setattr(self, f"_btn_{obj_name}", btn)
            hero.add_action(btn)
        self._progress = hero.progress
        return QHBoxLayout()

    def _make_progress_bar(self) -> QProgressBar:
        """Gibt die in _make_button_row angelegte Progress-Bar zurueck.

        Pages rufen das nach _make_button_row() auf um sich self._progress
        zu setzen — backwards-kompatibel mit dem alten getrennten Layout.
        Falls _make_button_row nicht aufgerufen wurde (Page ohne Buttons),
        wird hier eine eigene Bar erzeugt und ans Hauptlayout gehaengt.
        """
        bar = getattr(self, "_progress", None)
        if bar is not None:
            return bar
        bar = QProgressBar()
        bar.setVisible(False)
        bar.setTextVisible(True)
        self._progress = bar
        self._layout.addWidget(bar)
        return bar

    def _progress_reset(self, bar: QProgressBar):
        """Setzt die Progress-Bar auf den Lauf-Zustand (Verlauf, sichtbar, 0%)."""
        bar.setStyleSheet("")  # zurueck zum globalen QSS (Gruen-Verlauf)
        bar.setVisible(True)
        # Unbestimmt bis zum ersten echten Fortschritt: die Bar traegt hier noch
        # das QProgressBar-Default (100) bzw. die 100 aus _progress_done — sonst
        # meldeten Hero und Player-Leiste beim Start ein erfundenes '0 / 100'.
        bar.setRange(0, 0)
        # Neuer Lauf: kein "Wird gestoppt..." und kein gemerkter Zaehler des
        # vorigen Laufs mehr (siehe _show_stopping / _set_run_phase).
        self._stop_shown = False
        self._main_counts = None
        self._set_run_state("running", 0, 0)

    def _progress_done(self, bar: QProgressBar, success: bool = True):
        """Markiert die Progress-Bar als abgeschlossen — 100% + gruen (oder
        gelb bei success=False fuer Abort/Timeout). Bleibt sichtbar damit
        der 'fertig'-Zustand visuell klar ist."""
        # Echte Zaehler VOR dem 100%-Fuellen sichern — sonst meldete die
        # Player-Leiste "100 / 100" statt "9 / 10". Den Endzustand schon jetzt
        # setzen, damit die Fuell-Ticks (changed-Signal) nicht als Lauf zaehlen.
        current, total = max(0, bar.value()), max(0, bar.maximum())
        # Endete der Lauf in einer Nachphase ohne Zaehler (_set_run_phase:
        # Leiste unbestimmt), zaehlt der Stand der Hauptphase als Endstand.
        saved = getattr(self, "_main_counts", None)
        if total == 0 and saved:
            current, total = saved
        self._main_counts = None
        self._run_state = "done" if success else "stopped"
        bar.setMaximum(100)
        bar.setValue(100)
        bar.setVisible(True)
        color = BEATPORT_GREEN if success else "#e8c547"
        bar.setStyleSheet(
            "QProgressBar { color: #0e0e10; } "
            "QProgressBar::chunk { background-color: " + color + "; border-radius: 2px; }"
        )
        self._set_run_state(self._run_state, current, total)

    def _on_run_progress(self, current: int, total: int):
        """RunProgressBar.changed: waehrend eines Laufs Kennzahl + Player-Leiste
        nachziehen (Pages rufen weiter self._progress.setValue/setMaximum)."""
        if getattr(self, "_run_state", "idle") == "running":
            if total > 0:
                # Eine gezaehlte Phase laeuft (wieder): ihr Stand ist die
                # Wahrheit, ein vor einer Zwischenphase gemerkter verfaellt.
                self._main_counts = None
            self._set_run_state("running", current, total)

    # ------------------------------------------------------------------
    # Phasen und Statuswechsel WAEHREND eines Laufs
    # ------------------------------------------------------------------

    def _set_run_phase(self, text: str):
        """Vor-/Nachphase eines laufenden Laufs OHNE eigenen Zaehler anzeigen
        (Library-Abgleich vor Finder/Downloader, Dump-Nachbearbeitung nach
        dem Export, Vorschaubilder nach dem Cover-Lauf): Statuszeile = Name
        der Phase, Leiste unbestimmt, Kennzahl '…'.

        Der Zaehler gehoert allein der Hauptphase. Bis 10.11.2026 fuetterte
        der Library-Abgleich denselben Balken wie die Shop-Suche: er lief in
        Millisekunden auf N/N und blieb dort stehen, bis der erste Track
        fertig gesucht war — die Anzeige behauptete 'alles erledigt', waehrend
        die eigentliche Arbeit erst begann. text traegt bewusst KEINEN
        Zaehler: einen Statustext mit 'c/t' blendet _sync_hero_status als
        Duplikat der Kennzahl aus, der Phasenname waere wieder unsichtbar.

        Idempotent (ein Aufruf pro Tick der Phase kostet nichts) und ausserhalb
        eines Laufs ein No-op (verspaetetes Worker-Signal nach dem Ende). Ein
        schon angezeigtes 'Wird gestoppt...' bleibt stehen. Der Stand einer
        vorangegangenen gezaehlten Phase wird gemerkt und ist der Endstand,
        falls der Lauf in dieser Phase endet (_progress_done)."""
        if getattr(self, "_run_state", "idle") != "running":
            return
        bar = getattr(self, "_progress", None)
        status = getattr(self, "_status", None)
        indeterminate = bar is None or (bar.minimum() == 0 and bar.maximum() == 0)
        keep_text = (
            getattr(self, "_stop_shown", False)
            or not isinstance(status, QLabel)
            or status.text() == text
        )
        if indeterminate and keep_text:
            return
        if not indeterminate:
            self._main_counts = (max(0, bar.value()), max(0, bar.maximum()))
            bar.setRange(0, 0)
        if not keep_text:
            status.setText(text)
        self._set_run_state("running", 0, 0)

    def _set_run_status(self, text: str):
        """Statuszeile waehrend eines Laufs aendern und Hero + Player-Leiste
        SOFORT nachziehen. Ein blosses setText() reicht nicht: die Sichtbarkeit
        der Hero-Statuszeile und der Titel der Player-Leiste werden nur aus
        _set_run_state heraus neu bestimmt, also erst beim naechsten
        Fortschritts-Tick — war die Zeile gerade als Zaehler-Duplikat
        ausgeblendet, blieb der neue Text bis dahin unsichtbar."""
        status = getattr(self, "_status", None)
        if isinstance(status, QLabel):
            status.setText(text)
        if getattr(self, "_run_state", "idle") == "running":
            self._set_run_state("running")

    def _show_stopping(self, text: str | None = None):
        """Stop wurde angefordert: 'Wird gestoppt...' sofort zeigen und bis zum
        Lauf-Ende stehen lassen — der Track, der gerade noch fertig wird,
        tickt den Zaehler weiter, ueberschreibt den Hinweis aber nicht mehr
        (_set_progress_text)."""
        if getattr(self, "_run_state", "idle") == "running":
            self._stop_shown = True
        self._set_run_status(t("Wird gestoppt...") if text is None else text)

    def _set_progress_text(self, text: str):
        """Zaehler-Statustext eines Fortschritts-Ticks ('Verarbeite 3/10...')
        setzen — ausser nach einem Stop (siehe _show_stopping)."""
        if getattr(self, "_stop_shown", False):
            return
        status = getattr(self, "_status", None)
        if isinstance(status, QLabel):
            status.setText(text)

    def _run_aborted(self, result: dict | None = None) -> bool:
        """True, wenn der Lauf NICHT regulaer endete. Solche Laeufe enden gelb
        als 'Abgebrochen', nicht gruen als 'Fertig' — der Finder macht das
        seit jeher so.

        Das Urteil des Cores gewinnt: meldet er result['aborted'] (True nach
        Stop/ungueltiger Eingabe, False nach einem kompletten Durchlauf), gilt
        das. Nur wenn er nichts meldet, entscheidet das Cancel-Flag des
        Workers — das allein ist kein Beleg: kommt der Stop, waehrend der
        letzte Eintrag schon laeuft, verarbeitet der Core trotzdem alles."""
        if result is not None and "aborted" in result:
            return bool(result["aborted"])
        cancelled = getattr(self._worker, "_is_cancelled", None)
        return callable(cancelled) and cancelled() is True

    def _set_run_state(self, state: str, current: int | None = None, total: int | None = None):
        bar = getattr(self, "_progress", None)
        if current is None and bar is not None:
            current, total = bar.value(), bar.maximum()
        current = max(0, int(current or 0))
        total = max(0, int(total or 0))
        # Der Lauf-START gibt den Vorhoer-Player NICHT mehr pauschal frei
        # (bis 21.11.2026: release_file() fuer jede dateiveraendernde Page —
        # der Player ging auch aus, wenn der Lauf nur schon verarbeitete
        # Tracks durchsah). Freigegeben wird dateigenau: der Core meldet eine
        # Datei unmittelbar vor rename/replace/delete an (core.file_claim ueber
        # die Worker), der Export seinen Plan vor dem Start (_claim_run_files).
        if state != "running":
            # Lauf zu Ende (fertig/abgebrochen/idle): seine Sperren aufheben.
            self._release_run_files()
        self._run_state = state
        hero = getattr(self, "_hero", None)
        if hero is not None:
            hero.set_state(state, current, total)
            # Statuszeile waehrend des Laufs nur zeigen, wenn sie mehr sagt als
            # die Kennzahl ("Verarbeite 3/10..." war ein doppelter Zaehler).
            # Einen Tick spaeter pruefen — die Pages setzen ihren Text NACH
            # setValue()/setMaximum().
            QTimer.singleShot(0, self._sync_hero_status)

        def _emit():
            try:
                status = getattr(self, "_status", None)
                status_text = status.text() if isinstance(status, QLabel) else ""
                if state == "running" and self._COUNTER_RE.search(status_text):
                    # Die Player-Leiste zeigt den Zaehler selbst (3 ——— 10); ein
                    # Statustext "Verarbeite 3/10..." waere dort der gleiche
                    # doppelte Zaehler wie im Hero. Dann lieber den Seitentitel.
                    status_text = hero.title.text() if hero is not None else self.MODULE_NAME
                self.run_changed.emit(self.MODULE_NAME, status_text, current, total, state)
            except RuntimeError:
                # Page zwischen Planung und Tick abgebaut (Sprachwechsel,
                # Tests): die Qt-Objekte sind weg, nichts mehr zu melden.
                return

        # Immer einen Event-Loop-Tick spaeter melden: die Pages setzen ihren
        # Statustext ERST NACH setValue()/_progress_done() ("Verarbeite 3/10...",
        # "Fertig: 9/10 ..."); direkt emittiert zeigte die Player-Leiste den
        # vorletzten Text.
        QTimer.singleShot(0, _emit)

    # "3/10", "3 / 10" — ein Zaehler im Statustext, den die Hero-Kennzahl schon zeigt.
    _COUNTER_RE = re.compile(r"\b\d+\s*/\s*\d+\b")

    def _sync_hero_status(self):
        """Statuszeile im Hero ausblenden, solange ein Lauf laeuft UND der Text
        nur den Zaehler wiederholt; sonst (idle, done, stopped, oder Text mit
        Mehrwert wie 'Wird gestoppt...') anzeigen."""
        hero = getattr(self, "_hero", None)
        if hero is None:
            return
        try:
            status = hero.status
            running = getattr(self, "_run_state", "idle") == "running"
            duplicate = bool(self._COUNTER_RE.search(status.text() or ""))
            hero.set_status_visible(not (running and duplicate))
        except RuntimeError:
            # C++-Objekt schon geloescht (Seite beim Sprachwechsel abgeraeumt,
            # der singleShot(0) feuert danach) — nichts mehr zu synchronisieren.
            return

    def _log(self, msg: str, level: str = "", track: str = ""):
        self.log_signal.emit(self.MODULE_NAME, msg, level, track)

    def _log_alert(self, msg: str):
        """Loggt eine Zeile in roter "Alert"-Farbe (z.B. fuer Watcher-Warnungen)."""
        self.log_signal.emit(self.MODULE_NAME, msg, "alert", "")

    def _log_as(self, module: str, msg: str, level: str = ""):
        """Loggt unter einem anderen Modul-Tag als MODULE_NAME (z.B. damit
        ein Sub-Worker sich als 'Watcher' meldet, obwohl er von ExportPage
        gestartet wurde)."""
        self.log_signal.emit(module, msg, level, "")

    def _set_running(self, running: bool):
        """Setzt UI-State für laufende/gestoppte Verarbeitung."""
        start = getattr(self, "_btn_startBtn", None)
        stop = getattr(self, "_btn_stopBtn", None)
        if start:
            start.setEnabled(not running)
        if stop:
            stop.setEnabled(running)

    def _delete_rows_to_trash(self, keys: list, key_to_path) -> list:
        """Shift+Entf-Handler-Kern: verschiebt die Dateien der Row-Keys in den
        Papierkorb. key_to_path mappt einen Row-Key auf den Dateipfad (oder
        None bei ungültigem Key). Gibt die Keys der tatsächlich gelöschten
        Dateien zurück (DownloadPage entfernt damit ihre Zeilen manuell;
        Watcher-Pages laden ohnehin automatisch neu).

        Busy-Guard: solange ein Haupt-Worker läuft, wird nicht gelöscht —
        der Lauf könnte die Dateien gerade lesen/schreiben.

        Die FS-Operationen (is_file + send2trash, auf einem Cloud-Laufwerk pro
        Datei potenziell Sekunden) laufen in einem TrashDeleteWorker; der
        Aufrufer wartet in einer lokalen QEventLoop, waehrend die GUI
        Events weiter verarbeitet (Audit 2026-08-31). Die synchrone API
        bleibt dadurch erhalten."""
        if self._is_busy():
            self._log_alert(t("Löschen nicht möglich, solange ein Lauf aktiv ist."))
            return []
        if getattr(self, "_trash_worker_running", False):
            self._log_alert(t("Löschen läuft bereits — bitte warten."))
            return []
        items = []
        for key in keys:
            path = key_to_path(key)
            if path:
                items.append((key, Path(path)))
        if not items:
            return []
        # Eine im Vorhoer-Player geladene Datei ist gesperrt — vorher freigeben
        # UND bis zum Ende des Workers sperren (Auto-Weiter/Doppelklick in der
        # lokalen Event-Schleife wuerde sie sonst wieder laden, Audit 01.11.2026).
        paths = [str(path) for _key, path in items]
        for path in paths:
            preview_player.release_file(path)
        preview_player.lock_paths(paths)

        from musicautomate.gui.widgets.workers import TrashDeleteWorker
        self._trash_worker_running = True
        try:
            result: dict = {}
            loop = QEventLoop()
            # trash_fn injizieren: Modul-Symbol dieses Moduls, damit
            # Tests/Aufrufer es weiterhin hier patchen koennen.
            worker = TrashDeleteWorker(items, trash_fn=send_to_trash, parent=self)
            worker.log_message.connect(self._log)
            worker.finished_result.connect(
                lambda r: (result.update(r), loop.quit()))
            worker.error.connect(
                lambda msg: (result.setdefault("errors", []).append(msg), loop.quit()))
            worker.start()
            loop.exec()
            worker.wait(2000)
        finally:
            self._trash_worker_running = False
            preview_player.unlock_paths(paths)

        for err in result.get("errors", []):
            self._log_alert(t("Papierkorb-Fehler bei {name}").format(name=err))
        deleted = result.get("deleted_keys", [])
        for key, path in items:
            if key in deleted:
                self._log(t("In den Papierkorb: {name}").format(name=path.name))
        return deleted

    # False = die Laeufe dieser Page veraendern Dateien im Quellordner
    # (Genre-Scan, Cover, MP3Gain, Export benennen um / ersetzen / verschieben).
    # Playlist-Pages (Downloader/Finder/Watcher) setzen True: sie fassen
    # vorhandene Dateien nicht an. Das Flag speist nur noch die Frage "laeuft
    # irgendwo ein dateiveraendernder Lauf?" (MainWindow.
    # _file_changing_run_active). Vorhoeren ist seit 21.11.2026 auch waehrend
    # solcher Laeufe moeglich: gesperrt sind nur die Dateien, die der Lauf
    # gerade anfasst (preview_player.claim_files / is_locked) — der Schutz aus
    # dem Review 01.11.2026 (Export konnte eine geladene Quelle nicht loeschen
    # -> Track doppelt) haengt jetzt an genau diesen Sperren.
    PREVIEW_DURING_RUN = False

    def _open_file(self, filepath: str | Path):
        """Track vorhoeren: im integrierten Player (preview_player), wenn das
        MainWindow einen registriert hat und Audio verfuegbar ist — sonst wie
        frueher mit der Standard-Anwendung des Systems. Tests patchen diese
        Methode pro Page-Instanz."""
        filepath = str(filepath)
        if not os.path.isfile(filepath):
            return
        if preview_player.is_locked(filepath):
            # Wird gerade umbenannt/geloescht (kurz, kommentarlos) oder von
            # einem Lauf bearbeitet bzw. gleich exportiert — dann sagen, warum
            # nichts spielt. Eigene Page beschaeftigt ODER irgendeine andere
            # mit einem dateiveraendernden Lauf (set_run_guard, MainWindow).
            if ((not self.PREVIEW_DURING_RUN and self._is_busy())
                    or preview_player.runs_block_preview()):
                self._log_alert(t("Vorhören erst nach dem Lauf möglich — die Datei wäre sonst gesperrt: {name}").format(
                    name=os.path.basename(filepath)))
            return
        # Die Page-Methode selbst (nicht ihr Ergebnis) uebergeben: der Player
        # fragt sie bei Weiter/Zurueck erneut — folgt Umsortierung/neuen Zeilen.
        queue = self._preview_queue if self._preview_queue() is not None else None
        if preview_player.preview_file(filepath, queue):
            return
        self._open_file_external(filepath)

    def _preview_queue(self):
        """Pfade fuer Weiter/Zurueck im Vorhoer-Player — in Ansichts-
        Reihenfolge der Tabelle. Default None (nur der Track selbst); Pages
        mit Datei-Tabelle liefern ``self._queue_from_table(...)``."""
        return None

    @staticmethod
    def _queue_from_table(table, key_to_path) -> list[str]:
        """Dateipfade aller Tabellenzeilen in ANSICHTS-Reihenfolge (sortiert
        wie angezeigt). key_to_path(row_key) -> Pfad oder None."""
        queue: list[str] = []
        for row in range(table.rowCount()):
            try:
                path = key_to_path(table.row_key(row))
            except Exception:
                path = None
            if path:
                queue.append(str(path))
        return queue

    @staticmethod
    def _open_file_external(filepath: str | Path):
        """Öffnet eine Datei mit der Standard-Anwendung des Systems."""
        filepath = str(filepath)
        if not os.path.isfile(filepath):
            return
        if sys.platform == "win32":
            os.startfile(filepath)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", filepath])
        else:
            subprocess.Popen(["xdg-open", filepath])
