"""
Finder Page - Extended Finder für laengere Versionen auf externen Shops.
Zeigt Upgrades in eigenem Panel + persistiert in found_upgrades.txt.

Upgrades-Panel eingeklappt (19.12.2026: das Panel ist nicht sichtbar,
sondern nur bei Bedarf ausklappbar): unter der Playlist steht nur noch die Kopfzeile des Panels
(Pfeil, Titel, Zahl der Funde seit dem Start der App); ein Klick darauf klappt
das Panel aus, der naechste wieder ein. Ein Fund klappt es nicht von selbst
aus — er steht weiter im Log, auf der Kachel und in found_upgrades.txt
(gui/widgets/collapsible_panel.py, tests/test_collapsed_bottom_panels.py).

Listen-Klick (01.12.2026): Tracks der Playlist-Ansicht, die auf der Skip-
oder Fund-Liste stehen, sind markiert (Badge auf der Kachel, Tooltip, Hand-
Zeiger); ein Klick oeffnet an der Maus ein Menue "Von der …-Liste entfernen"
mit genau den Listen, auf denen der Track beim Klick (frisch gelesen) steht.
Die Markierung gleicht _update_skip_count ab — nach dem Laden der Playlist,
bei jedem Fortschritt, am Lauf-Ende und nach Dialog/Reset.
"""

import re
import webbrowser

from PySide6.QtWidgets import (
    QLabel, QTextBrowser, QHBoxLayout, QVBoxLayout, QPushButton,
    QSplitter, QWidget, QMenu,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCharFormat, QColor, QTextCursor, QTextBlockFormat

from musicautomate.gui.pages.spotify_page import SpotifyPlaylistPage
from musicautomate.gui.widgets.workers import FinderWorker
from musicautomate.gui.widgets.playlist_table import PlaylistTable
from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
from musicautomate.gui.styles import PLAYLIST_TILES
from musicautomate.gui.widgets.skip_list_dialog import SkipListDialog, list_title
from musicautomate.gui.widgets.collapsible_panel import CollapsiblePanel
from musicautomate.core import skip_list
from musicautomate.core.config import Config
from musicautomate.core.i18n import t
from musicautomate.gui.styles import BEATPORT_GREEN


class FinderPage(SpotifyPlaylistPage):
    MODULE_NAME = "Finder"
    # Wie lange stop_workers() (Fenster schliessen, Sprachwechsel) auf das
    # Ende des Finder-Laufs wartet, bevor terminate() greift. Der Lauf oeffnet
    # zum Schluss alle Fund-Links gesammelt im Browser (ExtendedFinder.
    # _open_found_links, ~0,4 s pro Link; waehrend stop_workers dank
    # hurry_links nur 0,1 s) — die WorkerBase-Vorgabe (3 s) wuerde das ab
    # etwa fuenf Links abwuergen, und die Tracks sind dann schon aus der
    # Playlist.
    STOP_GRACE_MS = 20000
    # Aufteilung Playlist : AUSGEKLAPPTES Upgrades-Panel, solange der Nutzer
    # den Griff dazwischen nicht gezogen hat — dieselbe wie zu der Zeit, als
    # das Panel immer sichtbar war (bis 19.12.2026). Der Splitter rechnet
    # die Werte auf seine Hoehe um und haelt die Mindesthoehen ein: das
    # Panel bekommt ein Sechstel, mindestens Kopfzeile + drei Textzeilen.
    UPGRADES_SPLIT = (700, 140)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Track-ID -> "Artist - Titel" der angezeigten Playlist (Logzeile
        # beim Entfernen von einer Liste, Auswahl der zu markierenden IDs).
        self._track_names: dict[str, str] = {}
        # Zeilen im Upgrades-Panel = Funde seit dem Start der App; die
        # Kopfzeile des (eingeklappten) Panels zeigt die Zahl.
        self._upgrades_count = 0
        # Kam ein Fund, waehrend das Panel eingeklappt war? Dann zeigt es
        # nach dem Ausklappen die neueste Zeile (_on_upgrades_toggled).
        self._upgrades_unseen = False
        self._setup_ui()

    def stop_workers(self):
        """Fenster schliessen / Sprachwechsel: der GUI-Thread wartet gleich
        auf das Lauf-Ende — die Fund-Links dann mit kurzen Pausen oeffnen
        (ExtendedFinder.hurry_links), damit auch viele Links in
        STOP_GRACE_MS passen und keiner durch terminate() verloren geht. Der
        Stop-Knopf (_stop) bleibt beim gewohnten Tempo."""
        worker = getattr(self, "_worker", None)
        hurry = getattr(worker, "hurry_links", None)
        if callable(hurry):
            try:
                if worker.isRunning():
                    hurry()
            except RuntimeError:
                pass   # Worker schon abgebaut
        super().stop_workers()

    def refresh(self):
        # Basis: URL aus der Config + Playlist-Vorschau im Hintergrund laden.
        super().refresh()
        self._update_skip_count()

    def _setup_ui(self):
        self._make_header(
            t("\U0001f50d  Extended Finder"),
            t("Sucht längere Versionen auf Spotify, SoundCloud, Beatport, Bandcamp, Hardtunes, Blackreaper, Hypeddit")
        )

        # Playlist URL (gemeinsame Zeile der Spotify-Seiten)
        self._layout.addLayout(self._make_url_row())

        # Buttons
        btn_row = self._make_button_row([
            (t("▶  Start"), "startBtn", self._start),
            (t("⏹  Stop"), "stopBtn", self._stop),
        ])
        self._layout.addLayout(btn_row)
        self._btn_stopBtn.setEnabled(False)

        # Progress + Status
        self._progress = self._make_progress_bar()

        status_row = QHBoxLayout()
        self._status = QLabel(t("Bereit"))
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)  # Statuszeile sitzt im Hero

        status_row.addStretch()

        self._skip_label = QLabel("")
        self._skip_label.setObjectName("statusLabel")
        status_row.addWidget(self._skip_label)

        # Listen-Auswahl statt eines reinen Skip-Buttons: Skip-Liste UND
        # Fund-Liste sind einsehbar/pflegbar (11.10.2026 — ein falsch erkannter
        # Fund liess sich sonst nicht erneut durchlaufen lassen).
        # Der EINE Pfeil steht im Text; Qts eigenen Menue-Pfeil blendet das
        # QSS aus (QPushButton::menu-indicator in styles._WIDGETS_QSS) — sonst
        # zeigte der Knopf zwei (tests/test_menu_button_single_arrow.py).
        self._list_btn = QPushButton(t("Listen anzeigen ▾"))
        self._list_menu = QMenu(self._list_btn)
        for key in skip_list.LIST_KEYS:
            action = self._list_menu.addAction(list_title(key))
            action.setData(key)
            action.triggered.connect(
                lambda _checked=False, k=key: self._show_skip_list(k)
            )
        self._list_btn.setMenu(self._list_menu)
        status_row.addWidget(self._list_btn)

        reset_btn = QPushButton(t("Reset Skip-Liste"))
        reset_btn.setObjectName("dangerBtn")
        reset_btn.clicked.connect(self._reset_skip_list)
        status_row.addWidget(reset_btn)

        # Auto-Beenden-Kaestchen in DIESER Zeile (neben Skip-Liste/Reset, unter
        # Hero mit Status + Progress): kostet keine zusaetzliche Seitenhoehe.
        # Eine eigene Zeile unter dem Splitter liess bei der Mindestfenster-
        # groesse (1100x750, dreizeiliger Untertitel) die Kacheln wieder aus
        # ihrem Container ragen (Review 22.09.2026).
        status_row.addSpacing(16)
        status_row.addWidget(self._make_auto_quit_check())

        self._layout.addLayout(status_row)

        # Update skip count
        self._update_skip_count()

        # Splitter mit Spotify Playlist (oben) + Upgrades-Panel (unten).
        # Playlist zeigt die geladene Spotify-Playlist (Cover/Title/Artist/Remixer/Laenge),
        # Upgrades-Panel zeigt die Funde seit dem Start der App (dieselben
        # Zeilen stehen dauerhaft in found_upgrades.txt). Es ist eingeklappt:
        # sichtbar ist nur seine Kopfzeile (CollapsiblePanel, 19.12.2026).
        splitter = QSplitter(Qt.Orientation.Vertical)
        # Kein Kollabieren (wie der Content-Splitter im MainWindow): mit dem
        # Qt-Default sprang der Splitter jenseits der Mindesthoehen zwischen
        # "Upgrades-Panel weg" und "Panel fuellt alles" — die Playlist war
        # dann abgeschnitten (Bug 22.09.2026, tests/test_playlist_splitter_layout.py).
        # Beide Bereiche behalten ihre Mindesthoehe (Kacheln: halbe Kachel,
        # Rest scrollt; Panel: Kopfzeile, ausgeklappt + ein paar Zeilen).
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(6)

        playlist_container = QWidget()
        playlist_layout = QVBoxLayout(playlist_container)
        playlist_layout.setContentsMargins(0, 0, 0, 0)
        playlist_layout.setSpacing(4)
        playlist_label = QLabel(t("Spotify Playlist"))
        playlist_label.setStyleSheet("color: #8c8c8c; font-weight: 700; font-size: 11px; margin-top: 8px; letter-spacing: 2px; background: transparent;")
        playlist_layout.addWidget(playlist_label)
        # Beatport: Cover-Kacheln mit Rangnummer (Schalter PLAYLIST_TILES in styles.py).
        # Keine Auswahl — der Lauf hebt die gerade gesuchten Tracks hervor (track_state).
        # track_clicks: ein Klick auf einen Track der Skip-/Fund-Liste bietet
        # das Entfernen an (_on_list_track_clicked, 01.12.2026).
        if PLAYLIST_TILES:
            self._playlist_table = PlaylistTiles(track_clicks=True)
        else:
            self._playlist_table = PlaylistTable(selectable=False, track_clicks=True)
        self._playlist_table.track_clicked.connect(self._on_list_track_clicked)
        # Niedrige Mindesthoehe (~2 Zeilen) damit der Splitter auf kleinen
        # Laptop-Fenstern die Playlist nicht auf einen Streifen quetscht UND
        # die Tabelle nicht aus dem sichtbaren Bereich rausschiebt. Frueherer
        # 240px-Wert war zu hoch fuer 1440x900-Aufloesungen.
        if not PLAYLIST_TILES:
            # Nur die Tabelle: die Kacheln setzen ihre Mindesthoehe selbst
            # (halbe Kachel, siehe PlaylistTiles._sync_grid).
            self._playlist_table.setMinimumHeight(120)
        playlist_layout.addWidget(self._playlist_table)
        splitter.addWidget(playlist_container)

        self._upgrades_text = QTextBrowser()
        self._upgrades_text.setReadOnly(True)
        # Mindesthoehe ~3 Zeilen statt QAbstractScrollArea-Default (78 px):
        # der HeroHeader meldet dem Layout ~14 px weniger Mindesthoehe als
        # er belegt, deshalb bekam der Splitter auf Mindest-Seitenhoehe zu
        # wenig Platz und die Kacheln ragten wieder aus ihrem Container
        # (Review 22.09.2026, tests/test_playlist_splitter_layout.py).
        self._upgrades_text.setMinimumHeight(60)
        # Ergebnis-URLs als klickbare Anker: setOpenLinks(False) verhindert, dass
        # ein Klick den Panel-Inhalt durch die Ziel-Seite ersetzt (QTextBrowser-
        # Default) — wir oeffnen die URL stattdessen im System-Browser
        # (_on_upgrade_link_clicked), sofort beim Klick, auch mitten im Lauf.
        # Von selbst oeffnet der Finder die Funde erst am Lauf-Ende gesammelt
        # (ExtendedFinder._open_found_links).
        self._upgrades_text.setOpenLinks(False)
        self._upgrades_text.setOpenExternalLinks(False)
        self._upgrades_text.anchorClicked.connect(self._on_upgrade_link_clicked)
        # color wird pro Zeile via QTextCharFormat gesetzt (grün oder gelb),
        # daher hier kein globaler color-Eintrag.
        self._upgrades_text.setStyleSheet("""
            QTextBrowser {
                background-color: #141414;
                border: 1px solid #232323;
                border-radius: 8px;
                font-family: 'Geist Mono', 'Cascadia Code', 'Consolas', monospace;
                font-size: 12px;
                padding: 4px;
            }
        """)
        # Kopfzeile + Textfeld als einklappbares Panel; die Kopfzeile ist
        # die Ueberschrift, die hier schon immer stand, jetzt klickbar.
        self._upgrades_panel = CollapsiblePanel(
            t("Gefundene Upgrades (found_upgrades.txt)"), self._upgrades_text,
            split=self.UPGRADES_SPLIT,
            show_tip=t("Gefundene Upgrades anzeigen"),
            hide_tip=t("Gefundene Upgrades ausblenden"),
        )
        self._upgrades_toggle = self._upgrades_panel.header
        self._upgrades_panel.toggled.connect(self._on_upgrades_toggled)
        splitter.addWidget(self._upgrades_panel)

        # Playlist bekommt den 5x groesseren Anteil — vorher 3:1 reichte nicht,
        # auf kleinen Laptop-Fenstern blieb die Tabelle dann auf ~2 Zeilen
        # sichtbar. Mit 5:1 + dynamischem Stretch ist die Verteilung selbst
        # nach Page-Switch noch playlist-lastig. (Die Groessen dazu setzt das
        # Panel beim Ausklappen: UPGRADES_SPLIT.)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 1)
        self._layout.addWidget(splitter, 1)
        # Startzustand: eingeklappt, die Playlist hat die ganze Hoehe.
        self._upgrades_panel.attach(splitter)

    def _on_upgrades_toggled(self, open_: bool):
        """Upgrades-Panel aus- oder eingeklappt. Kamen Funde, waehrend es
        eingeklappt war, steht es nach dem Ausklappen bei der neuesten Zeile:
        das versteckte Textfeld rollt zwar mit, aber fuer seine ALTE Hoehe —
        wurde das Fenster inzwischen kleiner, laege die neueste Zeile sonst
        unter dem Rand. Ohne neue Funde bleibt die Stelle, an die der Nutzer
        gerollt hatte."""
        if not open_:
            return
        if self._upgrades_unseen:
            bar = self._upgrades_text.verticalScrollBar()
            bar.setValue(bar.maximum())
        self._upgrades_unseen = False

    def _start(self):
        cfg = Config()
        cfg["playlist_url"] = self._url_input.text().strip()
        cfg.save()

        # Laufende Playlist-Vorschau abbrechen (der Lauf laedt selbst) und
        # ein noch geplantes Auto-Beenden des vorigen Laufs verwerfen.
        self._prepare_run()

        self._set_running(True)
        self._progress_reset(self._progress)
        self._playlist_table.clear_tracks()
        self._status.setText(t("Starte..."))

        self._worker = FinderWorker()
        self._worker.graceful_wait_ms = self.STOP_GRACE_MS
        self._worker.log_message.connect(self._on_log)
        self._worker.track_log_message.connect(self._on_track_log)
        self._worker.progress.connect(self._on_progress)
        self._worker.dedup_progress.connect(self._on_dedup_progress)
        self._worker.finished_result.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.upgrade_found.connect(self._on_upgrade)
        self._worker.playlist_loaded.connect(self._on_playlist_loaded)
        self._worker.track_state.connect(self._on_track_state)
        self._worker.track_removed.connect(self._on_track_removed)
        self._worker.track_inserted.connect(self._on_track_inserted)
        self._worker.start()

    def _stop(self):
        if self._worker:
            self._worker.cancel()
        self._show_stopping()

    def _on_log(self, msg: str):
        self._log(msg)

    def _on_track_log(self, msg: str, track: str):
        self._log(msg, track=track)

    def _on_track_inserted(self, before_id: str, track: dict):
        """Spotify-Swap: die laengere Spotify-Version wurde an der Position
        des alten Tracks in die Playlist eingefuegt — in der Ansicht vor
        dessen Zeile/Kachel ("" = ans Ende). Bei finder_remove_on_found folgt
        direkt track_removed fuer den alten Track."""
        self._remember_track_names([track])
        self._playlist_table.insert_track(before_id, track)
        self._update_skip_count()

    def _on_playlist_loaded(self, tracks: list):
        """Vorschau UND Lauf: nach dem Befuellen die Listen-Markierung setzen."""
        self._track_names = {}
        self._remember_track_names(tracks)
        super()._on_playlist_loaded(tracks)
        self._update_skip_count()

    def _remember_track_names(self, tracks: list):
        for track in tracks:
            tid = str(track.get("id") or "")
            if tid:
                self._track_names[tid] = (
                    f"{track.get('artist', '')} - {track.get('title', '')}".strip(" -")
                )

    def _on_progress(self, current: int, total: int):
        self._progress.setMaximum(total)
        self._progress.setValue(current)
        self._set_progress_text(
            t("Verarbeite {current}/{total}...").format(current=current, total=total)
        )
        self._update_skip_count()

    def _on_dedup_progress(self, current: int, total: int):
        """Zentraler Library-Abgleich (laeuft VOR der Shop-Suche) — eine
        eigene Phase mit Namen, aber OHNE den Zaehler der Shop-Suche: der
        Abgleich laeuft in Millisekunden auf N/N, die Shop-Suche tickt erst
        nach Minuten. Auf demselben Balken stand deshalb direkt nach dem Start
        "3 / 3", als waere schon alles erledigt (Bug 10.11.2026). Der Zaehler
        beginnt mit dem ersten _on_progress(0, N) des Cores."""
        self._set_run_phase(t("Gleiche Playlist mit Library ab..."))

    def _on_upgrade(self, line: str):
        """Neuen Upgrade-Fund ins Panel schreiben — mit klickbarer Ergebnis-URL.

        Der extended_finder prefixt die Zeile bereits mit einem Marker:
          \U0001f7e2 (grün) = nachweislich länger, oder Länge unbekannt (SoundCloud/
                       Hypeddit/Blackreaper: Zeile endet auf den Quell-Marker,
                       z. B. "-> (soundcloud DL)"; gewollt, Audit 04.12.2026 FI-02)
          \U0001f7e1 (gelb) = nachweislich NICHT länger
          \U0001f7e0 (orange) = Spotify-eigene laengere Version
        Aeltere Zeilen ohne Marker werden als grün behandelt. Die in der Zeile
        enthaltene http(s)-URL wird als Anker eingefuegt; ein Klick oeffnet sie
        im Browser (_on_upgrade_link_clicked).
        """
        cursor = self._upgrades_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)

        stripped = line.lstrip()
        if stripped.startswith("\U0001f7e1"):  # gelb
            color = "#e8c547"
            display = stripped
        elif stripped.startswith("\U0001f7e0"):  # orange: Spotify-eigene laengere Version
            color = "#f0883e"
            display = stripped
        elif stripped.startswith("\U0001f7e2"):  # grün
            color = BEATPORT_GREEN
            display = stripped
        else:
            # Alte Zeilen ohne Marker -> grün mit Marker anreichern
            color = BEATPORT_GREEN
            display = f"\U0001f7e2 {stripped}"

        # Block-Format mit erhöhter Line-Height — der grüne/gelbe Marker-
        # Emoji ist höher als die Font-Cell und würde sonst unten
        # abgeschnitten. 140% Line-Height gibt dem Glyph genug Luft.
        # PySide6 castet das Enum hier nicht automatisch — Signatur ist
        # (float, int), Enum braucht expliziten .value-Zugriff.
        block_fmt = QTextBlockFormat()
        block_fmt.setLineHeight(140, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        cursor.setBlockFormat(block_fmt)

        base_fmt = QTextCharFormat()
        base_fmt.setForeground(QColor(color))

        # Die erste http(s)-URL der Zeile als klickbaren Anker einfuegen, der Rest
        # der Zeile in derselben Farbe daneben. Kein Match (sollte nicht
        # vorkommen) -> ganze Zeile als reiner Text.
        match = re.search(r"https?://\S+", display)
        if match:
            url = match.group(0)
            cursor.insertText(display[:match.start()], base_fmt)
            link_fmt = QTextCharFormat(base_fmt)
            link_fmt.setAnchor(True)
            link_fmt.setAnchorHref(url)
            link_fmt.setFontUnderline(True)
            cursor.insertText(url, link_fmt)
            cursor.insertText(display[match.end():] + "\n", base_fmt)
        else:
            cursor.insertText(display + "\n", base_fmt)

        self._upgrades_text.ensureCursorVisible()
        # Auch bei eingeklapptem Panel sichtbar: die Kopfzeile zaehlt mit.
        # Das Panel klappt dabei NICHT von selbst aus (19.12.2026: nur bei
        # Bedarf ausklappbar).
        self._upgrades_count += 1
        self._upgrades_panel.set_note(t("{n} neu").format(n=self._upgrades_count))
        if not self._upgrades_panel.is_open():
            self._upgrades_unseen = True

    def _on_upgrade_link_clicked(self, url):
        """Klick auf eine Ergebnis-URL im Upgrades-Panel: im System-Browser
        oeffnen, statt QTextBrowser intern zur Seite navigieren zu lassen."""
        target = url.toString() if hasattr(url, "toString") else str(url)
        if target:
            webbrowser.open(target)

    def _on_finished(self, result: dict):
        # Zuerst, solange self._worker noch den Cancel-Zustand kennt.
        self._finish_active_tracks(result)
        self._set_running(False)
        total = result.get("total", 0)
        found = result.get("found", 0)
        library_dups = result.get("library_dups", 0)
        aborted = result.get("aborted", False)
        self._progress_done(self._progress, success=not aborted)
        key = "Abgebrochen: {found}/{total} Upgrades gefunden" if aborted else "Fertig: {found}/{total} Upgrades gefunden"
        status = t(key).format(found=found, total=total)
        if library_dups:
            status += t(" ({dups} bereits in Library)").format(dups=library_dups)
        self._status.setText(status)
        self._update_skip_count()
        # Kaestchen "Programm nach Abschluss beenden" — nur bei regulaerem Ende.
        self._maybe_auto_quit(result)

    def _on_error(self, msg: str):
        self._finish_active_tracks(error=True)
        self._set_running(False)
        self._progress_done(self._progress, success=False)
        self._status.setText(t("Fehler: {msg}").format(msg=msg))
        self._log(t("FEHLER: {msg}").format(msg=msg))

    def _update_skip_count(self):
        # Beide Listen ueber die zentralen (lock-geschuetzten) Loader zaehlen.
        try:
            skip_ids = skip_list.load_skip_ids()
            found_ids = skip_list.load_found_ids()
        except OSError:
            skip_ids = found_ids = []
        self._skip_label.setText(
            t("Übersprungen: {count} · Funde: {found}").format(count=len(skip_ids), found=len(found_ids))
        )
        # Mit demselben Lesestand die Markierung der Playlist-Ansicht abgleichen.
        self._apply_list_marks({"skip": set(skip_ids), "found": set(found_ids)})

    # ------------------------------------------------------------------
    # Listen-Klick: Track von der Skip-/Fund-Liste nehmen (01.12.2026)
    # ------------------------------------------------------------------

    @staticmethod
    def _list_name(key: str) -> str:
        return t("Skip-Liste") if key == "skip" else t("Fund-Liste")

    @staticmethod
    def _list_mark(keys: list) -> tuple[str, str]:
        """(Badge, Tooltip) fuer einen Track auf den Listen `keys`."""
        tips = []
        for key in keys:
            if key == "skip":
                tips.append(t("Auf der Skip-Liste – klicken zum Entfernen"))
            else:
                tips.append(t("Auf der Fund-Liste – klicken zum Entfernen"))
        if len(keys) > 1:
            badge = t("Skip- & Fund-Liste")
        else:
            badge = FinderPage._list_name(keys[0])
        return badge, "\n".join(tips)

    def _apply_list_marks(self, lists: dict):
        """lists = {Listen-Key: Menge der IDs} -> Markierung der Ansicht."""
        widget = getattr(self, "_playlist_table", None)
        if widget is None:
            return  # _setup_ui: Zaehler steht vor der Ansicht
        marks = {}
        for tid in self._track_names:
            keys = [key for key in skip_list.LIST_KEYS if tid in lists.get(key, ())]
            if keys:
                marks[tid] = self._list_mark(keys)
        widget.set_track_marks(marks)

    def _lists_containing(self, track_id: str) -> list:
        """Listen, auf denen der Track JETZT steht (frisch gelesen)."""
        keys = []
        for key in skip_list.LIST_KEYS:
            try:
                if track_id in skip_list.load_list_ids(key):
                    keys.append(key)
            except OSError as e:
                self._log_alert(t("Fehler: {msg}").format(msg=str(e)))
        return keys

    def _build_list_menu(self, track_id: str):
        """Menue mit genau den zutreffenden "Von der …-Liste entfernen"-
        Eintraegen, oder None (Track auf keiner Liste / ohne ID). Eine
        veraltete Markierung wird dabei abgeglichen."""
        track_id = str(track_id or "")
        if not track_id:
            return None
        keys = self._lists_containing(track_id)
        if not keys:
            if self._playlist_table.track_mark(track_id) is not None:
                self._update_skip_count()
            return None
        menu = QMenu(self)
        for key in keys:
            text = t("Von der Skip-Liste entfernen") if key == "skip" else t("Von der Fund-Liste entfernen")
            action = menu.addAction(text)
            action.setData(key)
            action.triggered.connect(
                lambda _checked=False, k=key: self._remove_from_list(track_id, k)
            )
        return menu

    def _on_list_track_clicked(self, track_id: str, global_pos):
        """Klick auf einen Track der Ansicht (track_clicked): Menue an der
        Maus, falls er auf einer Liste steht — sonst nichts. Entfernt wird
        erst durch die Menue-Auswahl."""
        menu = self._build_list_menu(track_id)
        if menu is None:
            return
        try:
            self._exec_menu(menu, global_pos)
        finally:
            menu.deleteLater()

    @staticmethod
    def _exec_menu(menu, global_pos):
        """Modal an der Maus zeigen — eigene Methode, damit Tests das Menue
        ohne modale Schleife pruefen koennen."""
        menu.exec(global_pos)

    def _remove_from_list(self, track_id: str, key: str) -> bool:
        """Track von der Liste `key` nehmen. Ohne laufenden Lauf verliert die
        Kachel ihr altes Lauf-Ergebnis; waehrend eines Laufs bleibt ihr
        Zustand (der Lauf hat die Listen schon geladen — es wirkt ab dem
        naechsten). Returns: True, wenn etwas entfernt wurde."""
        name = self._track_names.get(track_id) or track_id
        list_name = self._list_name(key)
        try:
            removed = skip_list.remove_list_id(key, track_id)
        except OSError as e:
            self._log_alert(
                t("{track}: konnte nicht von der {list} entfernt werden: {msg}").format(
                    track=name, list=list_name, msg=str(e))
            )
            return False
        if not removed:
            self._log(t("{track}: stand nicht (mehr) auf der {list}.").format(track=name, list=list_name))
            self._update_skip_count()
            return False
        running = self._is_busy()
        if not running:
            self._playlist_table.set_track_state(track_id, "")
        self._update_skip_count()
        if running:
            msg = t("{track}: von der {list} entfernt — wirkt ab dem nächsten Lauf (der laufende Lauf bleibt unverändert), dann wird der Track wieder gesucht.")
        else:
            msg = t("{track}: von der {list} entfernt — wird beim nächsten Lauf wieder gesucht.")
        self._log(msg.format(track=name, list=list_name), track=name)
        return True

    def _show_skip_list(self, list_key: str = "skip"):
        dlg = SkipListDialog(self, list_key=list_key)
        dlg.exec()
        # Track(s) koennten entfernt worden sein -> Count neu berechnen.
        self._update_skip_count()

    def _reset_skip_list(self):
        try:
            skip_list.clear_list("skip")
            self._update_skip_count()
            self._log(t("Skip-Liste zurückgesetzt."))
        except Exception as e:
            self._log(t("Fehler: {msg}").format(msg=str(e)))
