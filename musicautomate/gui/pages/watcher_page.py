"""
Artist-Watcher-Seite — gefolgte Spotify-Artists und ihr Stand auf der
Stale-Uhr des Watchers (core/followed_artists_check.py) als Tabelle. Der
Watcher laeuft nur hier (bis 08.11.2026 auch nach jedem Export); die
Konsole bekommt nur Zusammenfassungen, die Details stehen in der Tabelle.

Was die Seite tut:
- Beim Oeffnen (und bei jedem erneuten Oeffnen) laedt sie im Hintergrund
  (Discovery-Mechanismus der BasePage) die Follow-Liste von Spotify und
  rechnet pro Artist den Watcher-Status aus dem ArtistActivityTracker
  (core/artist_watch_status.py). Das ist READ-ONLY: keine Gnade wird
  gewaehrt, nichts persistiert.
- Die Vorschau oeffnet NIE den OAuth-Browser (Gate auf gecachtes Token,
  Client ohne Browser — wie die Playlist-Vorschau). Ohne Token zeigt sie
  die Tracker-Eintraege plus Login-Hinweis.
- "Watcher ausfuehren" startet den ECHTEN Watcher-Lauf (ArtistActivityWorker)
  — der darf den Browser oeffnen und gewaehrt Gnaden. Danach laedt die
  Tabelle neu.
- Doppelklick auf eine Zeile oeffnet den Artist auf open.spotify.com.

Zustaende (Badge in der Spalte "Status"):
    OK               innerhalb der Schwelle (gruen)
    Gnade            lebt auf der einmaligen Gnadenfrist (orange)
    Kandidat         ueber der Schwelle, Gnade noch frei — der naechste Lauf
                     gewaehrt sie (gelb)
    Entfolgen?       auch nach der Gnade ueber der Schwelle — Vorschlag,
                     per Rechtsklick zu entfolgen (rot)
    Nicht bewertet   noch nie getroffen — keine Uhr (neutral, ganz unten)
"""

import dataclasses
import webbrowser
from datetime import datetime

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QLabel, QMenu, QTableWidget, QTableWidgetItem

from musicautomate.core.artist_watch_status import (
    ANCHOR_GRACE, ANCHOR_SEEN, FOLLOWED_CACHED, FOLLOWED_LOGIN_REQUIRED,
    STATE_CANDIDATE, STATE_GRACE, STATE_OK, STATE_STALE, STATE_UNRATED,
    is_session_unfollowed, load_watch_status, summarize,
)
from musicautomate.core.i18n import t
from musicautomate.gui.pages.base_page import BasePage
from musicautomate.gui.widgets.auto_row_table import (
    AutoRowTable, SortKeyItem, SORT_KEY_ROLE,
)
from musicautomate.gui.widgets.beatport_widgets import (
    BADGE_LABEL_ROLE, BADGE_VARIANT_ROLE, BadgeLabel, install_badges,
)
from musicautomate.gui.widgets.workers import ArtistActivityWorker, ArtistFollowWorker

# Zeilenfarbe nicht (mehr) gefolgter Artists (entfolgt in dieser Sitzung
# oder nur noch im Tracker): gedimmt, Badges bleiben lesbar.
UNFOLLOWED_FG = "#8c8c8c"

# Zustand -> (deutsches Badge-Label, Badge-Variante). Label laeuft durch t().
STATE_BADGES = {
    STATE_OK: ("OK", "ok"),
    STATE_GRACE: ("Gnade", "orange"),
    STATE_CANDIDATE: ("Kandidat", "warn"),
    STATE_STALE: ("Entfolgen?", "bad"),
    STATE_UNRATED: ("Nicht bewertet", "neutral"),
}
SOURCE_BADGES = {
    "zotify": ("Zotify", "neutral"),
    "finder": ("Finder", "neutral"),
    "export": ("Export", "neutral"),
}

# Statuszeile ohne brauchbares Token (Pendant zu spotify_page.LOGIN_HINT).
LOGIN_HINT = "Spotify-Login nötig — Einstellungen ▸ Spotify API ▸ „Jetzt anmelden“ (oder „Watcher ausführen“); bis dahin Cache bzw. Tracker-Einträge."


def _badge_item(text: str, label: str, variant: str, sort_key=None) -> SortKeyItem:
    """Zelle mit explizitem Badge (Label/Variante als Item-Rollen — kein
    Text-Mapping, damit DE/EN nicht auseinanderlaufen)."""
    item = SortKeyItem(text)
    item.setData(BADGE_LABEL_ROLE, label)
    item.setData(BADGE_VARIANT_ROLE, variant)
    if sort_key is not None:
        item.setData(SORT_KEY_ROLE, sort_key)
    return item


def _num_item(value: int, text: str | None = None) -> SortKeyItem:
    item = SortKeyItem(text if text is not None else str(value))
    item.setData(SORT_KEY_ROLE, float(value))
    return item


def _date_item(value: datetime | None, placeholder: str) -> SortKeyItem:
    if value is None:
        item = SortKeyItem(placeholder)
        item.setData(SORT_KEY_ROLE, float("-inf"))
        return item
    item = SortKeyItem(value.strftime("%Y-%m-%d"))
    item.setData(SORT_KEY_ROLE, value.timestamp())
    return item


class WatcherPage(BasePage):
    MODULE_NAME = "Watcher"
    # Der Watcher-Lauf (ArtistActivityWorker) spricht nur mit der Spotify-API
    # und fasst keine Audio-Dateien an — Vorhoeren bleibt erlaubt.
    PREVIEW_DURING_RUN = True

    COL_ARTIST = 0
    COL_STATE = 1
    COL_DAYS = 2
    COL_LEFT = 3
    COL_LAST = 4
    COL_SOURCE = 5
    COL_GRACE = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self._statuses: list = []        # ArtistStatus je Row-Key
        self._payload: dict | None = None
        # Lauf-Flag statt QThread.isRunning(): finished_result kommt aus run()
        # heraus, der Thread lebt dann noch kurz — der Reload am Lauf-Ende
        # (_on_finished -> refresh) darf sein Ergebnis nicht als "waehrend
        # eines Laufs eingetroffen" verwerfen (BasePage._on_discovery_done).
        self._run_active = False
        self._setup_ui()

    # ------------------------------------------------------------------
    # Aufbau
    # ------------------------------------------------------------------

    def _setup_ui(self):
        self._make_header(
            t("👁  Artist Watcher"),
            t("Gefolgte Spotify-Artists: wann lief zuletzt ein Track durch Downloader, Finder oder Export (alle Rechner)"),
        )
        btn_row = self._make_button_row([
            (t("▶  Watcher ausführen"), "startBtn", self._run_watcher),
            (t("⏹  Stop"), "stopBtn", self._stop),
            (t("🔄  Neu laden"), "reloadBtn", self._reload),
        ])
        self._layout.addLayout(btn_row)
        self._btn_stopBtn.setEnabled(False)
        self._progress = self._make_progress_bar()

        self._status = QLabel(t("Bereit"))
        self._status.setObjectName("statusLabel")
        self._hero.set_status_label(self._status)

        # Zaehler-Chips (Entfolgen? / Kandidat / Gnade / OK / Nicht bewertet)
        # unter dem Untertitel.
        chips = QHBoxLayout()
        chips.setSpacing(8)
        chips.setContentsMargins(0, 6, 0, 0)
        self._chips: dict[str, BadgeLabel] = {}
        for state in (STATE_STALE, STATE_CANDIDATE, STATE_GRACE, STATE_OK, STATE_UNRATED):
            chip = BadgeLabel("")
            chip.setVisible(False)
            self._chips[state] = chip
            chips.addWidget(chip)
        chips.addStretch()
        self._hero.add_left(chips)

        self._table = AutoRowTable()
        self._table.setColumnCount(7)
        self._table.setHorizontalHeaderLabels([
            t("Artist"), t("Status"), t("Tage still"), t("Bis Schwelle"),
            t("Zuletzt"), t("Quelle"), t("Gnade"),
        ])
        install_badges(self._table, {self.COL_STATE: None, self.COL_SOURCE: None})
        # Alles ausser dem Artist ist kurz und fest: mittig (Stand 01.12.2026).
        self._table.set_centered_columns({
            self.COL_STATE, self.COL_DAYS, self.COL_LEFT, self.COL_LAST, self.COL_SOURCE,
            self.COL_GRACE,
        })
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(self.COL_ARTIST, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 7):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self._table.enable_persistent_widths(
            "watcher", ("artist", "status", "days_quiet", "until_threshold", "last", "source", "grace"))
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        # Rechtsklick: Spotify oeffnen, folgen / entfolgen.
        self._table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._on_context_menu)
        self._follow_worker = None
        # Klick-Sortierung; Default = natuerliche Reihenfolge (kritischste
        # Artists oben, siehe collect_statuses) bis zum ersten Header-Klick.
        self._table.enable_click_sort(default_col=None)
        self._layout.addWidget(self._table, 1)

    # ------------------------------------------------------------------
    # Lebenszyklus / Discovery
    # ------------------------------------------------------------------

    def _is_busy(self) -> bool:
        return self._run_active

    def refresh(self):
        """Seite geoeffnet: Status im Hintergrund (neu) laden — nicht waehrend
        ein Watcher-Lauf laeuft (der laedt am Ende selbst neu), nicht doppelt."""
        if self._is_busy():
            return
        worker = self._scan_worker
        if worker is not None and worker.isRunning():
            if worker._is_cancelled():
                self._scan_pending = True
            return
        self._dirty = True
        self._start_discovery()

    def _reload(self):
        self.refresh()

    def _cancel_discovery(self):
        worker = self._scan_worker
        if worker is not None and worker.isRunning():
            worker.cancel()
        self._scan_pending = False
        self._stop_loading()  # der Lauf zeigt seinen eigenen Fortschritt

    def _discovery_scan_fn(self):
        log = self._log

        def scan(cancel_check):
            return load_watch_status(log=log, cancel_check=cancel_check)
        return scan

    def _loading_target(self):
        return self._table

    def _on_discovery_started(self):
        # Tabelle bleibt sonst sekundenlang leer, waehrend Spotify die
        # Follow-Liste liefert — Lade-Animation ueber der Tabelle.
        self._status.setText(t("Lade gefolgte Artists..."))
        self._start_loading(t("Lade gefolgte Artists..."))

    def _on_discovery_error(self, msg: str):
        worker = self._scan_worker
        if self._is_busy() or (worker is not None and worker._is_cancelled()):
            return
        self._status.setText(t("Status konnte nicht geladen werden: {msg}").format(msg=msg))
        self._log(t("Watcher-Status: {msg}").format(msg=msg))

    def _populate_from_payload(self, payload):
        if payload is None:
            return  # abgebrochen — Tabelle unveraendert lassen
        self._payload = payload
        statuses = list(payload.get("artists") or [])
        settings = payload.get("settings") or {}
        self._statuses = statuses
        self._fill_table(statuses, settings)
        self._update_chips(statuses)
        text = self._status_text(payload)
        if payload.get("degraded"):
            # Im Worker gelesen (load_watch_status), hier kein Dateizugriff
            # (Audit 30.11.2026, quer Q3).
            text = t("Angaben zur Artist-Aktivität unvollständig (geteilte Ablage im Musikordner nicht erreichbar oder eigene Aktivitätsdatei unlesbar) — in diesem Lauf keine Stale-Hinweise und Entfolgen-Vorschläge.") + "\n" + text
        self._status.setText(text)

    # ------------------------------------------------------------------
    # Tabelle
    # ------------------------------------------------------------------

    def _fill_table(self, statuses: list, settings: dict):
        table = self._table
        table.setRowCount(0)
        grace_max = int(settings.get("grace_max", 0))
        never = t("nie")
        for key, s in enumerate(statuses):
            row = table.rowCount()
            table.insertRow(row)

            table.setItem(row, self.COL_ARTIST, QTableWidgetItem(s.name))
            table.set_row_key(row, key)

            label, variant = STATE_BADGES.get(s.state, ("?", "neutral"))
            state_item = _badge_item(s.state, t(label), variant, sort_key=self._severity(s.state))
            state_item.setToolTip(self._state_tooltip(s))
            table.setItem(row, self.COL_STATE, state_item)

            if s.state == STATE_UNRATED:
                # Keine Uhr: Spalten leer, beim Sortieren ganz unten.
                table.setItem(row, self.COL_DAYS, _num_item(-1, "–"))
                table.setItem(row, self.COL_LEFT, _num_item(10 ** 6, "–"))
            else:
                table.setItem(row, self.COL_DAYS, _num_item(s.days_silent))
                table.setItem(row, self.COL_LEFT, _num_item(s.days_left, f"{s.days_left:+d}"))
            table.setItem(row, self.COL_LAST, _date_item(s.last_seen, never))

            if s.source in SOURCE_BADGES:
                src_label, src_variant = SOURCE_BADGES[s.source]
                table.setItem(row, self.COL_SOURCE, _badge_item(s.source, src_label, src_variant))
            else:
                table.setItem(row, self.COL_SOURCE, _badge_item("", "", "neutral"))

            grace_text = f"{s.grace_count}/{grace_max}"
            grace_item = _num_item(s.grace_count, grace_text)
            if s.grace_granted_at is not None:
                grace_item.setToolTip(
                    t("Gnade gewährt am {date}").format(date=s.grace_granted_at.strftime("%Y-%m-%d"))
                )
            table.setItem(row, self.COL_GRACE, grace_item)
            self._style_row(row, s)
        table.reapply_sort()

    def _style_row(self, row: int, s) -> None:
        """Nicht gefolgte Artists grau: entfolgt in dieser Sitzung (Name mit
        Suffix, bleibt bis zum Beenden stehen) oder nur noch im Tracker."""
        table = self._table
        name_item = table.item(row, self.COL_ARTIST)
        if name_item is None:
            return
        if s.followed or not s.follow_known:
            name_item.setText(s.name)
            name_item.setToolTip(
                "" if s.follow_known else t("Follow-Status unbekannt — Spotify-Login nötig"))
            brush = QBrush()
        else:
            if is_session_unfollowed(s.artist_id):
                name_item.setText(f"{s.name}  ({t('entfolgt')})")
                name_item.setToolTip(t("In dieser Sitzung entfolgt — bleibt bis zum Beenden in der Liste. Rechtsklick: wieder folgen."))
            else:
                name_item.setText(s.name)
                name_item.setToolTip(t("Nur im Tracker — nicht (mehr) in der Spotify-Follow-Liste"))
            brush = QBrush(QColor(UNFOLLOWED_FG))
        for col in range(table.columnCount()):
            item = table.item(row, col)
            if item is not None:
                item.setForeground(brush)

    @staticmethod
    def _severity(state: str) -> float:
        from musicautomate.core.artist_watch_status import STATE_SEVERITY
        return float(STATE_SEVERITY.get(state, 0))

    @staticmethod
    def _state_tooltip(s) -> str:
        if s.state == STATE_UNRATED and s.last_seen is not None:
            # In einer degraded-Sitzung herabgestuft: der Artist hatte Treffer,
            # nur die Angaben sind unvollstaendig (Audit 30.11.2026, quer Q3).
            return t("Aktivitätsangaben in dieser Sitzung unvollständig — nicht bewertet, keine Uhr.")
        if s.state == STATE_UNRATED or s.anchor is None:
            return t("Noch nie durch Downloader, Finder oder Export gelaufen — nicht bewertbar, keine Uhr.")
        date = s.anchor.strftime("%Y-%m-%d")
        if s.anchor_kind == ANCHOR_GRACE:
            anchor = t("Uhr läuft seit Gnade am {date}").format(date=date)
        else:
            anchor = t("Uhr läuft seit letztem Treffer am {date}").format(date=date)
        if s.state == STATE_CANDIDATE:
            anchor += "\n" + t("Über der Schwelle: der nächste Watcher-Lauf gewährt die einmalige Gnade (Uhr-Reset).")
        elif s.state == STATE_STALE:
            anchor += "\n" + t("Auch nach der Gnade über der Schwelle — Vorschlag: entfolgen (Rechtsklick).")
        return anchor

    def _update_chips(self, statuses: list):
        counts = summarize(statuses)
        for state, chip in self._chips.items():
            n = counts.get(state, 0)
            label, variant = STATE_BADGES[state]
            chip.set_badge(f"{n} {t(label)}", variant)
            chip.setVisible(bool(statuses))

    def _status_text(self, payload: dict) -> str:
        counts = summarize(payload.get("artists") or [])
        settings = payload.get("settings") or {}
        days = settings.get("stale_days", 0)
        followed = payload.get("followed")
        cached_at = payload.get("cached_at")
        cached_date = cached_at.strftime("%Y-%m-%d") if isinstance(cached_at, datetime) else "?"
        # Einzahl/Mehrzahl je Teil (Review 29.11.2026: "1 candidates" bzw.
        # "1 gefolgte Artists").
        total, candidates = counts["total"], counts[STATE_CANDIDATE]
        summary = " · ".join((
            t("1 gefolgter Artist") if total == 1 else t("{n} gefolgte Artists").format(n=total),
            t("{n} zum Entfolgen").format(n=counts[STATE_STALE]),
            t("1 Kandidat") if candidates == 1 else t("{n} Kandidaten").format(n=candidates),
            t("{n} Gnade").format(n=counts[STATE_GRACE]),
            # Wie der Chip: alle unrated, auch die in einer degraded-Sitzung
            # herabgestuften.
            t("{n} nicht bewertet").format(n=counts[STATE_UNRATED]),
            t("Schwelle 1 Tag") if days == 1 else t("Schwelle {days} Tage").format(days=days),
        ))
        if followed == FOLLOWED_LOGIN_REQUIRED:
            return t(LOGIN_HINT)
        if followed == FOLLOWED_CACHED:
            return summary + "\n" + t("Follow-Liste aus Cache vom {date} — Spotify-Login nötig für eine frische Liste.").format(date=cached_date)
        if followed == "error" and cached_at is not None:
            return summary + "\n" + t("Follow-Liste aus Cache vom {date} — Spotify nicht erreichbar: {msg}").format(
                date=cached_date, msg=payload.get("error") or "?",
            )
        if followed == "error":
            return t("Follow-Liste konnte nicht geladen werden: {msg} — zeige {total} Tracker-Einträge.").format(
                msg=payload.get("error") or "?", total=counts["total"],
            )
        return summary

    def _status_at_row(self, row: int):
        """(Row-Key, ArtistStatus) der Ansichts-Zeile — (None, None) wenn leer."""
        key = self._table.row_key(row)
        if not isinstance(key, int) or not (0 <= key < len(self._statuses)):
            return None, None
        return key, self._statuses[key]

    def _on_cell_double_clicked(self, row: int, col: int):
        _key, s = self._status_at_row(row)
        if s is not None and s.artist_id:
            webbrowser.open(f"https://open.spotify.com/artist/{s.artist_id}")

    # ------------------------------------------------------------------
    # Rechtsklick: Spotify oeffnen, folgen / entfolgen
    # ------------------------------------------------------------------

    def _follow_action_label(self, s) -> str:
        return t("Artist wieder folgen") if not s.followed else t("Artist entfolgen")

    def _follow_busy(self) -> bool:
        w = self._follow_worker
        return w is not None and w.isRunning()

    def _on_context_menu(self, pos: QPoint):
        row = self._table.rowAt(pos.y())
        key, s = self._status_at_row(row)
        if s is None:
            return
        menu = self._build_context_menu(key, s)
        menu.exec(self._table.viewport().mapToGlobal(pos))

    def _build_context_menu(self, key: int, s) -> QMenu:
        menu = QMenu(self)
        open_act = menu.addAction(t("Auf Spotify öffnen"))
        open_act.setEnabled(bool(s.artist_id))
        open_act.triggered.connect(
            lambda _c=False, aid=s.artist_id: webbrowser.open(f"https://open.spotify.com/artist/{aid}"))
        menu.addSeparator()
        follow_act = menu.addAction(
            self._follow_action_label(s) if s.follow_known
            else t("Folgen/Entfolgen — Follow-Status unbekannt (Spotify-Login nötig)"))
        follow_act.setEnabled(bool(s.artist_id) and s.follow_known and not self._follow_busy())
        follow_act.triggered.connect(lambda _c=False, k=key, f=(not s.followed): self._set_follow(k, f))
        return menu

    def _set_follow(self, key: int, follow: bool):
        if self._follow_busy() or not (0 <= key < len(self._statuses)):
            return
        s = self._statuses[key]
        if not s.artist_id:
            return
        self._status.setText(
            (t("Folge {name} …") if follow else t("Entfolge {name} …")).format(name=s.name))
        worker = ArtistFollowWorker(s.artist_id, s.name, follow)
        worker.log_message.connect(self._log)
        worker.finished_result.connect(self._on_follow_finished)
        worker.error.connect(self._on_follow_error)
        self._follow_worker = worker
        worker.start()

    def _on_follow_finished(self, result: dict):
        """Worker fertig: den Artist ueber seine Spotify-ID finden — NICHT
        ueber den Zeilen-Key vom Klick: die Tabelle kann inzwischen neu
        geladen (anders sortiert) worden sein."""
        follow = bool(result.get("follow"))
        artist_id = result.get("artist_id")
        name = result.get("name") or artist_id or "?"
        key = next((i for i, s in enumerate(self._statuses) if s.artist_id == artist_id), None)
        if key is not None:
            s = dataclasses.replace(self._statuses[key], followed=follow, follow_known=True)
            self._statuses[key] = s
            name = s.name
            row = self._table.row_for_key(key)
            if row >= 0:
                self._style_row(row, s)
            if self._payload is not None:
                self._payload["artists"] = self._statuses
            self._update_chips(self._statuses)
        msg = (t("Artist gefolgt: {name}") if follow else t("Artist entfolgt: {name} — bleibt bis zum Beenden grau in der Liste")).format(name=name)
        self._log(msg)
        self._status.setText(msg)

    def _on_follow_error(self, msg: str):
        text = t("Folgen/Entfolgen fehlgeschlagen: {msg}").format(msg=msg)
        self._log_alert(text)
        self._status.setText(text)

    # ------------------------------------------------------------------
    # Watcher-Lauf (echte Pruefung, wie nach dem Export)
    # ------------------------------------------------------------------

    def _run_watcher(self):
        if self._is_busy():
            return
        self._cancel_discovery()
        self._run_active = True
        self._set_running(True)
        self._btn_reloadBtn.setEnabled(False)
        self._progress_reset(self._progress)
        self._status.setText(t("Prüfe gefolgte Artists..."))

        self._worker = ArtistActivityWorker()
        self._worker.log_message.connect(self._log)
        self._worker.alert_log_message.connect(self._log_alert)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_result.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _stop(self):
        """Bricht den Lauf zwischen zwei Artists ab (FollowedArtistsCheck
        prueft cancel_check pro Artist). Ein offener OAuth-Browser-Login
        laesst sich — wie in den anderen Modulen — nicht unterbrechen."""
        if self._worker is not None:
            self._worker.cancel()
        self._show_stopping()

    def _on_progress(self, current: int, total: int):
        self._progress.setMaximum(total)
        self._progress.setValue(current)

    def _on_finished(self, result: dict):
        self._run_active = False
        self._set_running(False)
        self._btn_reloadBtn.setEnabled(True)
        if result.get("skipped"):
            self._progress_done(self._progress, success=False)
            self._status.setText(t("Spotify-Client-ID nicht konfiguriert — Watcher übersprungen."))
            return
        if result.get("error"):
            self._progress_done(self._progress, success=False)
            self._status.setText(t("Watcher Fehler: {msg}").format(msg=result["error"]))
            return
        if result.get("aborted"):
            self._progress_done(self._progress, success=False)
            self._status.setText(t("Watcher abgebrochen."))
        else:
            self._progress_done(self._progress, success=True)
            if result.get("degraded"):
                # Der Lauf hat nichts bewertet und die Warnung schon rot
                # geloggt (Audit 30.11.2026, quer Q3).
                self._status.setText(t("Angaben zur Artist-Aktivität unvollständig (geteilte Ablage im Musikordner nicht erreichbar oder eigene Aktivitätsdatei unlesbar) — in diesem Lauf keine Stale-Hinweise und Entfolgen-Vorschläge."))
            else:
                summary = t("Watcher fertig: {stale} zum Entfolgen / {graced} neu begnadigt / {total} Artists (Schwelle {days} Tage)").format(
                    stale=result.get("stale", 0), graced=result.get("graced", 0),
                    total=result.get("total", 0), days=result.get("threshold_days", 0),
                )
                self._log(summary)
                self._status.setText(summary)
        # Der Lauf hat Gnaden gewaehrt -> Tabelle neu
        # aufbauen (_run_active ist schon False, refresh() laedt also).
        # Einen Tick spaeter: _progress_done meldet den Endzustand mit dem
        # Statustext erst im naechsten Event-Loop-Tick an die Player-Leiste —
        # ein sofortiges "Lade gefolgte Artists..." stuende sonst als
        # Ergebnis des Laufs dort.
        QTimer.singleShot(0, self.refresh)

    def _on_error(self, msg: str):
        self._run_active = False
        self._set_running(False)
        self._btn_reloadBtn.setEnabled(True)
        self._progress_done(self._progress, success=False)
        self._status.setText(t("Watcher Fehler: {msg}").format(msg=msg))
        self._log(t("Watcher Fehler: {msg}").format(msg=msg))
