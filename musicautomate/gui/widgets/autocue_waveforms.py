"""Modul Auto-Cue: Waveform + Cue-Positionen im Hintergrund lesen (30.11.2026).

Anlass: Im Modul Auto-Cue soll eine Tabellenzelle
die Waveform des Tracks zeigen, mit Markierungen, wo die Cues gesetzt wurden.

WaveformLoader liest je Track die Serato-Tags (core.serato_tags.read_serato:
"Serato Overview" + "Serato Markers2") in EINEM Hintergrund-Thread, eine
Datei zur Zeit (Cloud-freundlich), und meldet das Ergebnis als WaveData
ueber das Signal ready — zugestellt im Thread des Loader-Objekts (GUI).

* request([(key, path), ...]): Reihenfolge = Prioritaet; ersetzt die noch
  wartende Liste (die laufende Datei wird fertig); derselbe key einmal.
* Je Datei zuerst stat: (st_mtime_ns, st_size) wie im Cache -> nicht neu
  lesen, das gecachte WaveData aber erneut melden (eine neu gebaute Seite
  braucht es wieder). Sonst read -> WaveData -> Cache -> ready.
* WaveData.genre: der Genre-Tag aus demselben Lesen (kein zweiter
  Dateizugriff) — die Seite zeigt damit bei Sammelordnern das volle Genre
  (autocue_rows.display_genre, 04.12.2026).
* request(items, genres=[(key, path), ...]) (Gegenpruefung
  04.12.2026): fuer diese Zeilen NUR den Genre-Tag lesen, keine Waveform
  (die Spalte ist ausgeblendet) — nach den Waveform-Zeilen, im selben
  Thread, mit derselben Pause. Gelesen ueber export_history._genre_tag
  (derselbe Merker wie der Verlauf, Schluessel Pfad+Groesse+Zeit aus dem
  stat); ein Waveform-Cache-Treffer mit gleichem Stand liefert ihn ohne
  Lesen. Ergebnis: genre_ready(key, Tag oder None).
* WaveData.levels: je Overview-Spalte der Mittelwert ihrer 16 Werte (0..255)
  — daraus zeichnet die Seite die Huellkurve (autocue_page.render_wave).
  WaveData.image bleibt das rohe Graustufenbild der Overview.
* Status-Codes (nie Nutzertext): "ok" (Overview da), "keine_waveform"
  (lesbar, aber keine/kaputte Overview — Cues trotzdem dabei), "gesperrt"
  (PermissionError/anderer OSError), "fehlt" (FileNotFoundError),
  "unlesbar" (jede andere Ausnahme). Nur "ok" und "keine_waveform" kommen in
  den Cache; alles andere wird bei der naechsten Anfrage erneut versucht.
* pause(True): keine weitere Datei oeffnen (die laufende wird fertig) —
  solange Auto-Cue schreibt oder zuruecknimmt (Windows: ein offenes Handle
  kann das Ersetzen der Datei scheitern lassen). Schuetzt nur vor Jobs aus
  der App; gegen CLI-Laeufe und Serato selbst hilft nur kurzes Oeffnen und
  das erneute Lesen nach "gesperrt".
* Cache nur im Speicher, gedeckelt (CACHE_MAX, am laengsten nicht
  benutzte zuerst raus).
* stop(): beim Schliessen; endet auch im Pausenzustand, ohne terminate.
  Danach sind request/pause wirkungslos, Ergebnisse werden verworfen.

Das QImage (Format_Grayscale8, Spalten x 16) baut der Thread — QImage ist
thread-safe, QPixmap NICHT (wie workers.py). Kein Zugriff auf Config.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QImage

from musicautomate.core import serato_tags

log = logging.getLogger(__name__)

STATUS_OK = "ok"
STATUS_NO_WAVEFORM = "keine_waveform"
STATUS_LOCKED = "gesperrt"
STATUS_MISSING = "fehlt"
STATUS_UNREADABLE = "unlesbar"

OVERVIEW_ROWS = serato_tags.OVERVIEW_COLUMN  # 16 Werte je Spalte = Bildhoehe


@dataclass(frozen=True)
class _GenreOnly:
    """Ergebnis einer Nur-Genre-Anfrage (intern, Worker -> Loader-Thread)."""
    genre: str | None


@dataclass(frozen=True)
class WaveData:
    status: str                         # STATUS_*
    image: object | None                # QImage (Grayscale8, Spalten x 16); None ohne Overview
    cues: tuple                         # serato_tags.Cue, nach index
    length_s: float | None
    levels: tuple = ()                  # je Overview-Spalte der Mittelwert ihrer 16 Werte (0..255)
    genre: str | None = None            # Genre-Tag aus demselben Lesen (Spalte "Genre", 04.12.2026)


def overview_image(columns) -> QImage:
    """Spalten zu 16 Byte -> Graustufenbild (Breite = Spaltenzahl, Hoehe 16;
    Byte r der Spalte x = Pixel (x, r), wie Holzhaus draw_waveform). Die
    Bytes werden kopiert — das Bild zeigt nie auf einen fremden Puffer."""
    cols = [bytes(c) for c in columns]
    if not cols:
        raise ValueError("overview has no columns")
    if any(len(c) != OVERVIEW_ROWS for c in cols):
        raise ValueError("overview column is not 16 bytes")
    width = len(cols)
    # zeilenweise umsortieren: Zeile r = Byte r jeder Spalte
    data = bytes(c[r] for r in range(OVERVIEW_ROWS) for c in cols)
    img = QImage(data, width, OVERVIEW_ROWS, width, QImage.Format.Format_Grayscale8)
    return img.copy()  # eigener Speicher; data darf danach weg


def overview_levels(columns) -> tuple:
    """Je Spalte der Mittelwert ihrer 16 Werte (0..255): der Pegel ueber die
    Zeit, egal ob die 16 Werte Frequenzbaender oder Bildzeilen sind (das
    laesst die Formatbeschreibung offen)."""
    out = []
    for column in columns:
        column = bytes(column)
        out.append(sum(column) // len(column) if column else 0)
    return tuple(out)


def _wave_from_info(info) -> WaveData:
    overview = info.overview
    image = overview_image(overview) if overview else None
    status = STATUS_OK if image is not None else STATUS_NO_WAVEFORM
    levels = overview_levels(overview) if overview else ()
    genre = getattr(info, "genre", None)
    return WaveData(status, image, tuple(info.cues), info.length_s, levels,
                    genre if isinstance(genre, str) and genre else None)


class WaveformLoader(QObject):
    """Ein Hintergrund-Thread liest die Waveforms der Zeilen; siehe Modul-Docstring."""

    # key als object, nie als str: PySide6 laesst beim Wandeln in einen
    # QString ein einzelnes Surrogat im Pfad weg (Zusammenbau 04.12.2026).
    ready = Signal(object, object)        # key, WaveData — im Thread des Loaders (GUI)
    genre_ready = Signal(object, object)  # key, Genre-Tag (str) oder None — Nur-Genre-Anfragen
    _deliver = Signal(object, object)     # intern: Worker -> Loader-Thread (queued)

    CACHE_MAX = 2000

    def __init__(self, parent=None, *, read=None, stat=None):
        super().__init__(parent)
        self._read = read if read is not None else serato_tags.read_serato
        self._stat = stat if stat is not None else os.stat
        self._cond = threading.Condition()
        self._queue: list[tuple[str, str, bool]] = []   # (key, path, Waveform? sonst nur Genre)
        # key -> ((st_mtime_ns, st_size), WaveData); Reihenfolge = zuletzt benutzt hinten
        self._cache: OrderedDict[str, tuple[tuple[int, int], WaveData]] = OrderedDict()
        self._paused = False
        self._stopped = False
        self._busy = False
        self._in_flight = 0                # gemeldet, aber noch nicht im GUI-Thread zugestellt
        self._thread: threading.Thread | None = None
        self._deliver.connect(self._on_deliver, Qt.ConnectionType.QueuedConnection)

    # -- oeffentlich (GUI-Thread) ------------------------------------------

    def request(self, items, genres=()) -> None:
        """[(key, path), ...] in Prioritaets-Reihenfolge; ersetzt die wartende
        Liste. genres: Zeilen, von denen nur der Genre-Tag gebraucht wird
        (danach; eine Zeile aus items bekommt ihn mit der Waveform)."""
        seen = set()
        queue = []
        for wave, batch in ((True, items), (False, genres)):
            for key, path in batch:
                if key in seen:
                    continue
                seen.add(key)
                queue.append((key, path, wave))
        with self._cond:
            if self._stopped:
                return
            self._queue = queue
            if queue and self._thread is None:
                self._thread = threading.Thread(target=self._run, name="autocue-waveforms",
                                                daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def pause(self, on: bool) -> None:
        """Solange True: keine weitere Datei oeffnen (die laufende wird fertig)."""
        with self._cond:
            if self._stopped:
                return
            self._paused = bool(on)
            self._cond.notify_all()

    def cached(self, key: str) -> WaveData | None:
        with self._cond:
            hit = self._cache.get(key)
            return hit[1] if hit is not None else None

    def is_idle(self) -> bool:
        """Nichts wartet, nichts laeuft, nichts ist noch unterwegs zum GUI-Thread."""
        with self._cond:
            if self._stopped:
                return True
            return not self._queue and not self._busy and self._in_flight == 0

    def stop(self, wait_ms: int = 3000) -> bool:
        """Thread beenden (beim Schliessen). True, wenn er innerhalb von wait_ms
        endete; sonst haengt er noch in einer Datei und endet danach von selbst
        (Daemon-Thread, sein Ergebnis wird verworfen)."""
        with self._cond:
            self._stopped = True
            self._queue = []
            self._cond.notify_all()
            thread = self._thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(max(0, wait_ms) / 1000.0)
        return not thread.is_alive()

    # -- Hintergrund-Thread --------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._stopped and (self._paused or not self._queue):
                    self._cond.wait()
                if self._stopped:
                    return
                key, path, wave = self._queue.pop(0)
                self._busy = True
                hit = self._cache.get(key)
            try:
                data = self._load(key, path, hit) if wave else self._load_genre(path, hit)
                with self._cond:
                    if self._stopped:
                        return
                    self._in_flight += 1
                try:
                    self._deliver.emit(key, data)
                except RuntimeError:       # Loader-Objekt schon zerstoert
                    return
            finally:
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()

    def _load(self, key: str, path: str, hit) -> WaveData:
        """Eine Datei: stat, ggf. read; Cache pflegen. Wirft nie."""
        try:
            st = self._stat(path)
            sig = (int(st.st_mtime_ns), int(st.st_size))
        except FileNotFoundError:
            self._forget(key)
            return WaveData(STATUS_MISSING, None, (), None)
        except OSError:
            return WaveData(STATUS_LOCKED, None, (), None)
        except Exception:
            log.debug("waveform stat failed: %s", path, exc_info=True)
            return WaveData(STATUS_UNREADABLE, None, (), None)

        if hit is not None and hit[0] == sig:
            with self._cond:
                if key in self._cache:
                    self._cache.move_to_end(key)
            return hit[1]

        try:
            data = _wave_from_info(self._read(path))
        except FileNotFoundError:
            self._forget(key)
            return WaveData(STATUS_MISSING, None, (), None)
        except OSError:
            return WaveData(STATUS_LOCKED, None, (), None)
        except Exception:
            log.debug("waveform read failed: %s", path, exc_info=True)
            return WaveData(STATUS_UNREADABLE, None, (), None)

        with self._cond:
            self._cache[key] = (sig, data)
            self._cache.move_to_end(key)
            while len(self._cache) > self.CACHE_MAX:
                self._cache.popitem(last=False)
        return data

    def _load_genre(self, path: str, hit) -> _GenreOnly:
        """Nur der Genre-Tag einer Datei (keine Waveform). Wirft nie: jeder
        Fehler -> None (die Seite zeigt dann den Ordner)."""
        try:
            st = self._stat(path)
            sig = (int(st.st_mtime_ns), int(st.st_size))
        except Exception:
            return _GenreOnly(None)
        if hit is not None and hit[0] == sig:
            return _GenreOnly(hit[1].genre)
        try:
            from musicautomate.core import export_history
            return _GenreOnly(export_history._genre_tag(path, (sig[1], sig[0])))
        except Exception:
            log.debug("genre read failed: %s", path, exc_info=True)
            return _GenreOnly(None)

    def _forget(self, key: str) -> None:
        with self._cond:
            self._cache.pop(key, None)

    # -- Zustellung (Thread des Loaders) -------------------------------------

    def _on_deliver(self, key: str, data) -> None:
        with self._cond:
            self._in_flight = max(0, self._in_flight - 1)
            if self._stopped:
                return
        if isinstance(data, _GenreOnly):
            self.genre_ready.emit(key, data.genre)
            return
        self.ready.emit(key, data)
