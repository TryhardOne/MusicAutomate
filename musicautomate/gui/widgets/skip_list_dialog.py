"""
SkipListDialog — zeigt eine Track-Liste des Extended Finders als Tabelle mit
Cover/Titel/Artist statt nackter Spotify-IDs. Welche Liste, bestimmt
`list_key` (siehe core/skip_list.LIST_KEYS):

- "skip"  -> Skip-Liste (no_replacement_track_ids.txt): Tracks ohne Ersatz.
- "found" -> Fund-Liste (found_track_ids.txt): bereits als Upgrade gemeldet.
             Ein falsch erkannter Fund liess sich vorher nicht erneut
             durchlaufen lassen — die Liste war in der GUI unsichtbar
             (11.10.2026).

Die IDs werden im Hintergrund ueber die Spotify-API (Client-Credentials-Flow,
KEIN User-Login noetig — nur oeffentliche Track-Metadaten) aufgeloest, damit
der Main-Thread nicht blockiert. Einzelne Tracks koennen aus der Liste
entfernt werden, sodass der Extended Finder sie beim naechsten Lauf wieder
durchsucht (frueher ging nur "alles zuruecksetzen").

Wiederverwendet PlaylistTable (gleiche Cover/Title/Artist-Darstellung wie
Finder/Download), inklusive asynchronem Cover-Loading.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QTableWidget, QVBoxLayout,
)

from musicautomate.gui.widgets.playlist_table import PlaylistTable
from musicautomate.core.config import Config
from musicautomate.core.i18n import t
# Zentrale, lock-geschuetzte Listen-Zugriffe: der Finder-Worker haengt
# parallel Zeilen an — das fruehere lokale Read-Modify-Write hier verlor
# dabei Aenderungen (Lost Update, Audit 2026-08-31).
from musicautomate.core import skip_list
from musicautomate.core.skip_list import (  # noqa: F401
    LIST_KEYS, SOURCE_KEYS, SOURCE_LABELS, load_found_ids, load_skip_entries,
    load_skip_ids, locked, rewrite_found_ids, rewrite_skip_ids,
)

# Fenstertitel je Liste — auch die Finder-Seite beschriftet damit ihre
# Listen-Auswahl, damit Menueeintrag und Fenster gleich heissen. t() erst
# beim Aufruf (list_title), nicht beim Import: sonst bliebe der Titel nach
# einem Sprachwechsel auf der Import-Sprache haengen.
_LIST_TITLE_KEYS = {
    "skip": "Skip-Liste (ohne Ersatz)",
    "found": "Fund-Liste (bereits gemeldet)",
}


def list_title(key: str) -> str:
    """Anzeigename der Liste `key` in der aktiven Sprache (KeyError bei
    unbekanntem Key)."""
    return t(_LIST_TITLE_KEYS[key])

# Loader/Writer je Liste. Lambdas, damit sie die MODUL-Namen zur Laufzeit
# aufloesen — Tests patchen load_skip_ids/rewrite_found_ids am Modul.
_LOADERS = {
    "skip": lambda: load_skip_ids(),
    "found": lambda: load_found_ids(),
}
_WRITERS = {
    "skip": lambda ids: rewrite_skip_ids(ids),
    "found": lambda ids: rewrite_found_ids(ids),
}


def skip_entry_tooltip(entry) -> str:
    """Tooltip einer Skip-Listen-Zeile: mit welchen Quellen gesucht wurde,
    wann, und — bei einem Eintrag aus einer aelteren Suchlogik — dass der
    naechste Lauf ihn neu sucht (Umbau Suchstand der Skip-Liste, 02.12.2026). Eine
    reine ID-Zeile nennt keine Quellen; sie galt bis 01.12. als "mit allen
    Quellen gesucht"."""
    lines = []
    if entry.sources is not None or not entry.outdated:
        sources = entry.sources or frozenset()
        names = [SOURCE_LABELS[k] for k in SOURCE_KEYS if k in sources]
        names += sorted(sources - set(SOURCE_KEYS))
        lines.append(t("Gesucht mit: {sources}").format(sources=", ".join(names) or "–"))
    if entry.date:
        lines.append(t("Zuletzt ohne Ersatz: {date}").format(date=entry.date))
    if entry.outdated:
        lines.append(t("Wird im nächsten Lauf neu gesucht (ältere Suchlogik)"))
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Background-Resolver (Spotify-IDs -> Track-Dicts)
# ----------------------------------------------------------------------

class _ResolveSignals(QObject):
    done = Signal(int, list)    # generation, list[dict]
    failed = Signal(int, str)   # generation, error


class _ResolveRunnable(QRunnable):
    """Loest eine Liste von Spotify-Track-IDs im Hintergrund zu Metadaten auf."""

    def __init__(self, generation: int, ids: list[str], signals: _ResolveSignals):
        super().__init__()
        self._gen = generation
        self._ids = ids
        self._signals = signals
        self.setAutoDelete(True)

    def run(self):
        try:
            import spotipy
            from spotipy.oauth2 import SpotifyClientCredentials

            cfg = Config()
            auth_kwargs = dict(
                client_id=cfg.get("spotify_client_id"),
                client_secret=cfg.get("spotify_client_secret"),
            )
            # In-Memory-Cache statt .cache-Datei im Arbeitsverzeichnis.
            try:
                from spotipy.cache_handler import MemoryCacheHandler
                auth_kwargs["cache_handler"] = MemoryCacheHandler()
            except Exception:
                pass

            # Leere/Platzhalter-Zugangsdaten nicht an Spotify schicken; klare
            # Meldung statt "error: invalid_client, ..." (Review 26.09.2026).
            from musicautomate.core.spotify_session import (
                SPOTIFY_REQUEST_TIMEOUT_S, check_spotify_credentials,
            )
            check_spotify_credentials(auth_kwargs["client_id"], auth_kwargs["client_secret"])
            auth_kwargs["requests_timeout"] = 15  # Token-POST darf den Runnable nicht ewig blockieren
            sp = spotipy.Spotify(auth_manager=SpotifyClientCredentials(**auth_kwargs),
                                 requests_timeout=SPOTIFY_REQUEST_TIMEOUT_S)

            entries: list[dict] = []
            for i in range(0, len(self._ids), 50):  # Spotify-API: max 50 IDs/Call
                batch = self._ids[i:i + 50]
                resp = sp.tracks(batch)
                tracks = resp.get("tracks") or []
                for sid, tr in zip(batch, tracks):
                    if not tr:
                        # Track nicht mehr verfuegbar / ungueltige ID — trotzdem
                        # listen, damit der User ihn entfernen kann.
                        entries.append({
                            "id": sid,
                            "title": sid,
                            "artist": t("(nicht verfügbar)"),
                        })
                        continue
                    artists = tr.get("artists") or []
                    images = (tr.get("album") or {}).get("images") or []
                    entries.append({
                        "id": tr.get("id", sid),
                        "title": tr.get("name", ""),
                        "artist": ", ".join(a.get("name", "") for a in artists),
                        "duration_ms": tr.get("duration_ms", 0),
                        # Letztes (kleinstes) Album-Image als Thumbnail.
                        "cover_url": images[-1]["url"] if images else None,
                    })
            self._signals.done.emit(self._gen, entries)
        except Exception as e:
            from musicautomate.core.reauth_logic import is_invalid_client
            if is_invalid_client(e):
                from musicautomate.core.spotify_session import credentials_error
                e = credentials_error(e)
            self._signals.failed.emit(self._gen, str(e))


# ----------------------------------------------------------------------
# Dialog
# ----------------------------------------------------------------------

class SkipListDialog(QDialog):
    """Fenster zum Anzeigen + Pflegen einer Finder-Liste (Skip- oder Fund-
    Liste, siehe `list_key`)."""

    def __init__(self, parent=None, list_key: str = "skip"):
        super().__init__(parent)
        if list_key not in LIST_KEYS:
            raise KeyError(list_key)
        self._list_key = list_key
        self.setWindowTitle(list_title(list_key))
        self.resize(840, 560)

        self._gen = 0
        self._displayed: list[dict] = []   # row -> entry (gleiche Reihenfolge wie Tabelle)
        self._modified = False             # wurde die Skip-Liste geaendert?
        self._tooltips: dict[str, str] = {}  # ID -> Tooltip (nur Skip-Liste)

        # Eigener Pool: dessen Destruktor wartet beim Schliessen auf den
        # laufenden Resolver -> kein "QThread destroyed while running".
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._signals = _ResolveSignals(self)
        self._signals.done.connect(self._on_resolved)
        self._signals.failed.connect(self._on_error)

        self._setup_ui()
        self._reload()

    @property
    def list_key(self) -> str:
        return self._list_key

    def was_modified(self) -> bool:
        return self._modified

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._info = QLabel("")
        self._info.setObjectName("statusLabel")
        layout.addWidget(self._info)

        self._table = PlaylistTable(widths_key="skip_list")
        # Mehrfachauswahl, damit man mehrere Tracks auf einmal entfernen kann.
        self._table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self._table.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self._table, 1)

        btn_row = QHBoxLayout()
        self._remove_btn = QPushButton(t("Aus Liste entfernen"))
        self._remove_btn.setObjectName("dangerBtn")
        self._remove_btn.setEnabled(False)
        self._remove_btn.clicked.connect(self._remove_selected)
        btn_row.addWidget(self._remove_btn)

        self._refresh_btn = QPushButton(t("Neu laden"))
        self._refresh_btn.clicked.connect(self._reload)
        btn_row.addWidget(self._refresh_btn)

        btn_row.addStretch()

        close_btn = QPushButton(t("Schließen"))
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)

        layout.addLayout(btn_row)

    def _reload(self):
        self._gen += 1
        self._displayed = []
        self._table.clear_tracks()
        self._remove_btn.setEnabled(False)
        ids = _LOADERS[self._list_key]()
        self._tooltips = {}
        if self._list_key == "skip":
            try:
                # Ueber das Modul, zur Laufzeit: ein beim Import gebundener
                # Name behielte eine Test-Attrappe fuer immer (Gegenpruefung
                # 01.12.2026).
                self._tooltips = {
                    tid: skip_entry_tooltip(entry)
                    for tid, entry in skip_list.load_skip_entries().items()
                }
            except OSError:
                pass  # nur der Tooltip fehlt dann
        if not ids:
            self._info.setText(t("Liste ist leer."))
            return
        self._info.setText(t("Lade {count} Tracks...").format(count=len(ids)))
        self._pool.start(_ResolveRunnable(self._gen, ids, self._signals))

    def _on_resolved(self, generation: int, entries: list):
        if generation != self._gen:
            return  # veraltetes Ergebnis (zwischenzeitlich neu geladen)
        self._displayed = entries
        self._table.set_tracks(entries)
        if self._tooltips:
            self._table.set_track_marks({
                e["id"]: ("", self._tooltips[e["id"]])
                for e in entries if e.get("id") in self._tooltips
            })
        self._info.setText(t("{count} Tracks in der Liste").format(count=len(entries)))

    def _on_error(self, generation: int, msg: str):
        if generation != self._gen:
            return
        self._info.setText(t("Fehler beim Laden: {msg}").format(msg=msg))

    def _on_selection_changed(self):
        self._remove_btn.setEnabled(bool(self._table.selectionModel().selectedRows()))

    def _remove_selected(self):
        # Ansichts-Zeile -> Datenindex ueber den Row-Key aufloesen: die Tabelle
        # kann per Header-Klick sortiert sein, dann ist Zeile r NICHT mehr
        # _displayed[r] — ein direkter Index-Zugriff wuerde die FALSCHEN
        # Tracks aus der Skip-Liste loeschen.
        keys = [
            self._table.row_key(idx.row())
            for idx in self._table.selectionModel().selectedRows()
        ]
        remove_ids = {
            self._displayed[k]["id"]
            for k in keys
            if isinstance(k, int) and 0 <= k < len(self._displayed)
        }
        if not remove_ids:
            return
        # Lesen und Neuschreiben in EINEM Lock-Griff: sonst geht ein Eintrag,
        # den der Finder-Worker dazwischen anhaengt, mit dem veralteten Stand
        # verloren (Lost Update, Pruefung 01.12.2026).
        with locked():
            remaining = [sid for sid in _LOADERS[self._list_key]() if sid not in remove_ids]
            _WRITERS[self._list_key](remaining)
        self._modified = True
        self._reload()
