"""Auto-Cue-Dienst (11/2026): steuert autocue fuer das MainWindow.

autocue (eigenes Projekt, core/autocue_bridge) setzt Serato-Hot-Cues in die
MP3s, die MusicAutomate in die Library exportiert hat. Ablauf beim Nutzer:
Export -> in Serato importieren und analysieren lassen (Beat-Grid) -> Serato
schliessen -> Auto-Cue setzt die Cues (per Klick "Cues setzen" im Modul
Auto-Cue; automatisch nur mit autocue_auto_write). Jeder Status-Aufruf prueft
zugleich, ob der Nutzer Tool-Cues in Serato geaendert hat (status
--durchgang) — das sind die "Korrekturen von dir".

Der Dienst gehoert dem MainWindow (eine Instanz, ueberlebt Seiten-Neubau und
Sprachwechsel) und ist im Konstruktor arbeitslos. start() kommt 3 s nach dem
ersten Anzeigen (MainWindow._start_autocue), stop() aus closeEvent. Das Modul
Auto-Cue (gui/pages/autocue_page.py) zeichnet sich aus changed (Snapshot),
rows_changed (Zeilen der Tabelle, core/autocue_rows.Row), track_progress
(path, status je Track eines laufenden Setz-/Zuruecknehm-Laufs) und log.

Regeln:
* EIN Auftrag zur Zeit (AutoCueWorker), Wuensche sammeln sich und laufen
  danach in fester Reihenfolge: Entfernen, Setzen, Lernen starten, Status,
  Lernstand. Nichts davon laeuft auf dem GUI-Thread — auch das Lesen der
  Exportliste und die Serato-Pruefung nicht.
* Status bei: Start, nach jedem Export (note_export), Modul Auto-Cue gezeigt
  (hoechstens einmal pro STATUS_MIN_INTERVAL_S), nach jedem Setzen/Entfernen,
  SERATO_GRACE_MS nach dem Schliessen von Serato, Klick auf "Prüfen".
* Zeilen (rows): Exportliste der letzten export_history.DEFAULT_DAYS Tage
  (MP3 und andere) + status-Dokument. Der Status laeuft mit --mit-ledger
  (autocue fuehrt dann auch jeden Track mit Auto-Cues aus seinem Ledger
  auf). Kennt ein aelteres autocue die Option nicht (Exit 2 ohne Dokument),
  wiederholt der Dienst den Status EINMAL pro Sitzung ohne sie (eine
  Logzeile, sobald das gelingt) — die Tabelle zeigt dann nur die Exporte.
* Setzen per Klick: alles, was der letzte Status bereit nannte (auch Tracks
  nur aus dem Ledger), bzw. mit write_now(paths) nur die bereiten davon.
  Automatisch nur exportierte Tracks.
* Zuruecknehmen: undo_run(run_id) fuer jeden Lauf aus Snapshot.runs mit
  zuruecknehmbaren Tracks (undo_last = der juengste MusicAutomate-Lauf).
* Stop (cancel_job): ein laufendes Setzen/Zuruecknehmen haelt nach dem
  aktuellen Track an (Stoppdatei); ein angehaltener automatischer Lauf
  startet nicht gleich wieder. Der Status danach folgt.
* Nach einem Export (note_export): nach dem naechsten Status EINE Logzeile,
  wie viele der exportierten Tracks bereit sind (sonst: auf Serato warten).
* Serato-Waechter: alle SERATO_POLL_MS eine Prozess-Pruefung im
  DiscoveryWorker (core/serato_watch). Unbekannt (None) zaehlt als laeuft.
  laeuft -> weg: Logzeile, Gnadenfrist, erneute Pruefung, dann Status.
* Setzen/Entfernen/Lernen nur, wenn Serato FRISCH als geschlossen geprueft
  ist (im Worker, unmittelbar vor dem Aufruf; autocue prueft vor jedem
  Datei-Ersetzen selbst noch einmal) und kein Export laeuft (sonst
  aufgeschoben, bis er fertig ist). Automatisch nur mit autocue_auto_write,
  hoechstens CAP Tracks, Serato vom Waechter (und vom letzten Status) als
  geschlossen gesehen und die Gnadenfrist vorbei, Modell vorhanden, kein
  Lernlauf aktiv — und jeden Track hoechstens einmal pro Sitzung, auch wenn
  der ganze Lauf scheitert (sonst setzte ein Track oder Lauf, der immer
  wieder scheitert, eine Endlosschleife Status -> Setzen -> Status in Gang).
  Ist so nichts mehr offen, bietet das Modul den Klick an; ein neuer Export
  des Tracks gibt ihn wieder frei.
* Vorhoer-Player: die Dateien eines Schreib-/Entfernen-Laufs werden vor dem
  Start gesperrt (preview_player.claim_files) und danach freigegeben.
* Ergebnisse ins Log unter dem Modul "Auto-Cue" (Signal log(text, level));
  Fehler mit level "alert". Neue Korrekturen erscheinen genau einmal (die
  gesehenen merkt sich APP_DATA_DIR/autocue/ui_state.json — ein Cache, der
  sich jederzeit neu aufbaut).
* Lernen: faellig + autocue_auto_learn + Serato zu -> "lernen --auto"
  (autocue_bridge.launch_learning; autocue startet das Lernen selbst
  abgekoppelt und antwortet sofort). Erst Grund ok heisst "lernt"; solange
  "laeuft", alle LEARN_POLL_MS lernstand (bei offenem Einrichtungs-Dialog
  alle LEARN_POLL_DIALOG_MS). Lehnt autocue ab (nicht faellig,
  GPU belegt, ...), automatisch erst nach LEARN_RETRY_S wieder. Kennt autocue
  lernstand/lernen noch nicht (Exit 2 ohne Dokument), faellt der Teil still
  weg — kein Fehler.
* Einrichtung (Dialog gui/widgets/autocue_setup_dialog.py):
  run_setup_job(action, ...) fuer setup_check (einrichten --pruefen),
  setup_apply (einrichten), train (lernen --neu), train_cancel (lernen
  --abbrechen) und model_use (modell --verwenden) — derselbe EINE Auftrag zur
  Zeit, auch wenn Auto-Cue noch aus ist. Hoechstens ein
  solcher Wunsch wartet. Ergebnis per setup_result(action, payload),
  Fortschritt per setup_progress/setup_phase. Diese Ergebnisse aendern das
  Modul nur ueber features/setup/learning — nie ueber snapshot_failed. Nach
  train ok verfolgt der Dienst den Lauf (lernstand, auch bei Auto-Cue aus)
  bis er endet; setup_apply/model_use ok fordern einen Status an.
* Hinweise "last 32"/Raster: nach jedem Setz-Lauf je
  geschriebener Datei aus cues/grid_check des vorschlag-Ergebnisses
  (autocue_rows.proposal_hints), EINE Logzeile mit der Zahl der Tracks,
  gespeichert unter CUE_HINTS_KEY in ui_state.json und an die Zeilen jedes
  Status gehaengt; geloescht, sobald tool.status nicht mehr "unveraendert"
  ist (ausser den voruebergehenden nicht_lesbar/fehlt: behalten, nicht
  gezeigt), tool.run ein anderer Lauf ist oder der Lauf zurueckgenommen wurde.
* Library-Vergleich: weicht setup.library_root von library_dir ab, EINE
  Logzeile je abweichendem Ordner (das Modul zeigt den Einstieg).
* Installation im Einrichtungsdialog: begin_install()
  sperrt, release_install(token) gibt frei (aus jedem Thread; der Dialog ruft
  es, wenn sein Installer-Auftrag wirklich zu Ende ist). Solange gesperrt,
  startet kein Auftrag aus AUTOCUE_INSTALL_BLOCKED: ein Klick (Cues setzen,
  Jetzt lernen) bekommt EINE Logzeile, automatisches Setzen/Lernen wartet
  still und kommt nach der Freigabe von selbst, ein Auftrag der Einrichtung
  wartet. Laeuft ein solcher Auftrag schon, gibt begin_install None (die
  Installation startet nicht).
* "abgebrochen"/"stopdatei" ohne eigenen Abbruch (BridgeResult.cancelled)
  ist ein interner autocue-Fehler (autocue_view.job_reason), kein Abbruch.
* Nicht verfuegbar (autocue-Ordner fehlt, autocue zu alt, ...): einmal pro
  Sitzung ins Log, Serato-Waechter aus bis zum naechsten erfolgreichen Status.
* stop(): Auftrag abbrechen (Stoppdatei, autocue haelt zwischen zwei Tracks;
  nach AutoCueWorker.STOP_GRACE_S beendet die Bruecke autocue selbst), bis
  graceful_wait_ms des Workers warten (laenger als dieser Kill-Pfad), erst
  dann hart beenden. Ein abgekoppelter Lernprozess laeuft weiter.

Test-Naht: MUSICAUTOMATE_NO_AUTOCUE (tests/conftest.py) — start() tut dann
nichts. Bruecke, Serato-Pruefung, Exportliste, Config, Uhr und Arbeitsordner
sind injizierbar.

Leichter Import: nur PySide6.QtCore und Projekt-Module ohne Fremdpakete;
Worker, Config, Exportliste, Serato-Pruefung und Vorhoer-Player kommen erst
bei Bedarf.
"""

from __future__ import annotations

import functools
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from musicautomate.core import autocue_bridge as _bridge_mod
from musicautomate.core import autocue_rows
from musicautomate.core import autocue_setup
from musicautomate.core import autocue_view as view
from musicautomate.core.config import json_text
from musicautomate.core.i18n import t

MODULE = "Auto-Cue"
NO_AUTOCUE_ENV = "MUSICAUTOMATE_NO_AUTOCUE"
UI_STATE_FILE = "ui_state.json"
# ui_state.json: ein Bau laeuft bzw. ein gebautes Modell ist noch nicht
# eingeschaltet -> nach dem Neustart einmal lernstand, auch bei Auto-Cue aus.
BUILD_WATCH_KEY = "build_watch"
SEEN_CORRECTIONS_MAX = 2000
# ui_state.json: Hinweise "last 32"/Raster je Track aus dem Setz-Lauf
# — {Schluessel: {"run": Lauf-ID, "hints": [[art, ...], ...]}}.
CUE_HINTS_KEY = "cue_hints"
CUE_HINTS_MAX = 2000
# tool.status, die nichts ueber die Auto-Cues sagen (autocue: "naechster
# Durchgang prueft neu" bzw. Datei gerade nicht da, z.B. ein Netzlaufwerk nicht
# eingehaengt): der Hinweis bleibt gespeichert, gezeigt wird er nur bei
# "unveraendert" (autocue_rows.note_text).
HINT_KEEP_TOOL_STATUSES = frozenset({"nicht_lesbar", "fehlt"})

# Einstellungen, die jeder Auftrag frisch aus der Config liest.
# ffmpeg_path: die Bruecke haengt seinen Ordner ans Ende von PATH.
CONFIG_KEYS = ("autocue_enabled", "autocue_dir", "autocue_auto_write", "autocue_auto_learn",
               "autocue_learn_threshold", "library_dir", "ffmpeg_path")
# Auftraege der Einrichtung (run_setup_job; AutoCueWorker.ACTIONS).
# device_check (geraet) fragt, ob ein Bau die Grafikkarte nutzte.
SETUP_ACTIONS = ("setup_check", "setup_apply", "train", "train_cancel", "model_use", "device_check")
# Nur lesende Auftraege der Einrichtung: der Dialog darf sie abbrechen
# (cancel_setup_check; Abwuergen ist sicher).
SETUP_READ_ACTIONS = ("setup_check", "device_check")
# install_blocker: ein Einrichtungsfenster installiert schon (begin_install).
INSTALL_RUNNING = "installation"

# Gruende, mit denen ein Auftrag des DIENSTES laut Vertrag (autocue/docs/
# contract_autocue_ma_einrichtung.md, Abschnitt 2 und Tabelle 8) enden kann und
# fuer die autocue_setup.refusal_text einen Klartext mit Rat hat: ledger_fehler
# (status --durchgang, vorschlag --schreiben, zurueck, lernstand, lernen --auto).
# sperre_belegt (vorschlag --schreiben, zurueck) hat schon vorher eine eigene
# Zeile mit Rat (view.LOCK_REASON); laeuft_schon (lernen --auto) ist kein Fehler
# (_on_learn_result); die uebrigen Gruende von refusal_text (nicht_unterstuetzt,
# library_fehlt, fremd_beschrieben, voraussetzung_fehlt) kommen nur von
# einrichten bzw. lernen --neu, also aus dem Dialog.
ADVICE_REASONS = frozenset({autocue_setup.REASON_LEDGER})

# Auftraege, die waehrend einer Paket-/ffmpeg-Installation im
# Einrichtungsdialog NICHT starten: sie laden torch bzw. das
# Modell oder starten einen Bau. write = vorschlag --schreiben (predict.
# load_production -> ensemble -> autocue.models.crnn/structnet "import torch";
# dazu ffmpeg zum Dekodieren), lernen = lernen --auto (das mitgelieferte autocue
# startet nie, ein autocue mit Lernstufe startete einen Lernlauf — im Zweifel
# gesperrt), train = lernen --neu (das Kind "lernen --lauf" importiert
# autocue.train -> torch), device_check = geraet (importiert torch, gemessen).
# Alle anderen ziehen nur numpy und mutagen (CLI-Start) und kein torch
# (gemessen, 05.12.2026): status, lernstand,
# zurueck (undo), einrichten --pruefen / einrichten (setup_check/setup_apply),
# lernen --abbrechen (train_cancel), modell --verwenden (model_use).
AUTOCUE_INSTALL_BLOCKED = frozenset({"write", "lernen", "train", "device_check"})

_UNSET = object()

# Status eines vorschlag-Eintrags, mit dem autocue den Track wirklich
# versucht hat (nicht_geschrieben = Lauf vorher angehalten / --max erreicht).
_ATTEMPTED = frozenset({"geschrieben", "kein_vorschlag", "fehler"})


def autocue_disabled_by_env() -> bool:
    """Test-/Skript-Naht: MUSICAUTOMATE_NO_AUTOCUE gesetzt (nicht "" / "0")."""
    return os.environ.get(NO_AUTOCUE_ENV, "") not in ("", "0")


# JSON fuer ui_state.json, lesbar mit Umlauten. Ein Pfad mit einzelnem Surrogat
# (Windows-Dateiname) laesst sich nicht als UTF-8 schreiben — dann ASCII-escaped;
# json.loads liefert denselben String zurueck (Zusammenbau 04.12.2026). Derselbe
# Helfer wie fuer config.json und die Exportliste (Stufe int2).
_dumps = json_text


def _key(path: Any) -> str:
    try:
        return os.path.normcase(os.path.abspath(os.fspath(path)))
    except (TypeError, ValueError):
        return str(path)


def _name(path: Any) -> str:
    """Anzeigename eines Tracks im Log: Dateiname ohne Endung."""
    base = os.path.basename(str(path or ""))
    return os.path.splitext(base)[0] or base


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


# --------------------------------------------------------------------------- Thread-Seite
# Diese Funktionen laufen IM Worker-Thread (functools.partial mit reinen
# Daten — kein Qt-Objekt, keine Referenz auf den Dienst).


def _probe_serato(probe: Callable[[], Any], _cancel=None):
    """Serato-Pruefung; jeder Fehler = unbekannt (None, zaehlt als laeuft)."""
    try:
        names = probe()
    except Exception:
        return None
    if names is None:
        return None
    try:
        return sorted(str(n) for n in names)
    except TypeError:
        return None


def _serato_gate(probe: Callable[[], Any], cancel=None) -> dict:
    """Vor Setzen/Entfernen/Lernen: Serato FRISCH pruefen. Laeuft es (oder
    ist es unbekannt), unterbleibt der Aufruf."""
    names = _probe_serato(probe, cancel)
    if names is None or names:
        return {"refused": "serato", "serato": names}
    return {"serato": names}


def _export_rows(items: Any) -> list[dict]:
    rows = []
    for entry in items or ():
        try:
            row = autocue_rows.export_row(entry)
        except Exception:
            continue
        if row is not None:
            rows.append(row)
    return rows


def _status_prepare(history: Any, library_dir: str, with_ledger: bool = False, _cancel=None) -> dict:
    """Vor status: Exportliste lesen (einmalig vorher die Log-Uebernahme;
    die letzten export_history.DEFAULT_DAYS Tage) und nach MP3 / andere
    teilen. Liefert die Dateiliste fuer autocue (nur MP3s), die Exportzeilen
    fuer die Tabelle (MP3 und andere, autocue_rows.export_row) und, ob der
    Status mit --mit-ledger laeuft."""
    logs: list[str] = []
    base = {"with_ledger": bool(with_ledger), "library_dir": library_dir or "", "logs": logs}
    try:
        mp3, other = history.pending_entries(library_dir or "", log=logs.append)
    except Exception as exc:  # Exportliste unlesbar: Status trotzdem (Durchgang, Laeufe)
        return dict(base, kwargs={"entries": [], "with_ledger": bool(with_ledger)}, entries=[],
                    export_rows=[], not_mp3=None, history_error=str(exc) or type(exc).__name__)
    entries = []
    for entry in mp3:
        try:
            entries.append(dict(entry.dateiliste_entry()))
        except Exception:
            continue
    return dict(base, kwargs={"entries": entries, "with_ledger": bool(with_ledger)}, entries=entries,
                export_rows=_export_rows(list(mp3) + list(other)), not_mp3=len(other))


def _default_config() -> Any:
    from musicautomate.core.config import Config
    return Config()


def _default_history() -> Any:
    from musicautomate.core import export_history
    return export_history


def _default_probe() -> Callable[[], Any]:
    from musicautomate.core import serato_watch
    return serato_watch.serato_processes


# --------------------------------------------------------------------------- Dienst


class AutoCueService(QObject):
    """Auto-Cue fuer das MainWindow. Signale: changed(Snapshot) bei jeder
    Zustandsaenderung (das Modul Auto-Cue zeichnet daraus Kopf und Knoepfe),
    rows_changed(tuple[autocue_rows.Row, ...]) nach einem Status mit anderen
    Zeilen, track_progress(path, status) je Track eines laufenden Setz-/
    Zuruecknehm-Laufs (vorschlag: status, zurueck: result — siehe
    autocue_rows.live_badge), log(text, level) fuer das Log-Panel (Modul
    "Auto-Cue")."""

    changed = Signal(object)
    rows_changed = Signal(object)
    # Pfade/Schluessel als object, nie als str: PySide6 laesst beim Wandeln in
    # einen QString ein einzelnes Surrogat weg (Zusammenbau 04.12.2026).
    track_progress = Signal(object, object)
    log = Signal(str, str)
    # Waveform einer Zeile gelesen: (Row.key, autocue_waveforms.WaveData) —
    # nur, wenn die Seite sie angefordert hat (request_waveforms).
    waveform_ready = Signal(object, object)
    # Nur der Genre-Tag einer Zeile gelesen (Row.key, Tag oder None) — fuer
    # Zeilen in Sammelordnern ohne aufgezeichneten Tag, deren Genre nicht mit
    # einer Waveform kommt (request_genres; Gegenpruefung 04.12.2026).
    genre_ready = Signal(object, object)
    # Einrichtung (Einrichtungsdialog): Ergebnis eines run_setup_job-Auftrags
    # (action, {"action", "result": BridgeResult als dict, "unavailable":
    # None | {"kind", "text", "detail"} (autocue_setup.explain_unavailable),
    # "error": Ausnahmetext oder None}), Fortschritt und Phase von setup_check.
    setup_result = Signal(str, object)
    setup_progress = Signal(int, int)
    setup_phase = Signal(str)
    # Ein Auftrag der Einrichtung LAEUFT jetzt an (auch ein eingereihter,
    # spaeter gestarteter): der Dialog sperrt waehrend seiner Geraetepruefung
    # die Installation.
    setup_started = Signal(str)
    # Ende einer Installation des Einrichtungsdialogs (release_install; aus dem
    # Pool-Thread des Dialogs gesendet, im GUI-Thread ausgewertet).
    _install_over = Signal(object)

    # Fristen (Instanz-Override in Tests).
    START_DELAY_MS = 3000
    SERATO_POLL_MS = 15000
    SERATO_GRACE_MS = 30000
    STATUS_MIN_INTERVAL_S = 60
    # lernstand-Takt, solange ein Lernlauf laeuft — Anzeige-Takte, keine
    # Messung: 30 s, bei offenem Einrichtungs-Dialog 5 s.
    LEARN_POLL_MS = 30000
    LEARN_POLL_DIALOG_MS = 5000
    EXPORT_RECHECK_MS = 2000
    # stop(): so lange auf eine laufende Serato-Pruefung warten (Toolhelp
    # ~25 ms, tasklist-Rueckfall ~0,7 s), erst dann terminate().
    PROBE_STOP_WAIT_MS = 3000
    # Lehnt autocue "lernen --auto" ab (nicht_faellig, gpu_belegt, ...),
    # versucht der Dienst es automatisch erst nach dieser Zeit wieder.
    LEARN_RETRY_S = 3600
    CAP = _bridge_mod.MAX_AUTO_TRACKS

    def __init__(self, parent=None, *, bridge=None, serato_probe=None, history=None,
                 clock=None, config=None, work_dir=None, waveforms=None):
        super().__init__(parent)
        self._bridge = bridge
        self._probe_fn = serato_probe
        self._history = history
        self._clock = clock or time.monotonic
        self._config_factory = config
        self._work_dir = Path(work_dir) if work_dir is not None else None
        self._export_busy_probe: Callable[[], bool] | None = None

        self._snap = view.Snapshot()
        self._started = False
        self._stopped = False
        self._active = False

        # Auftrag + Wuensche
        self._job = None
        self._job_action = ""
        # Auftrag, dessen Antwort schon ausgewertet wird (Prozess zu Ende,
        # Thread laeuft evtl. noch bis _on_job_finished): haelt keine
        # Installation mehr auf (install_blocker).
        self._job_over = None
        self._job_kind = ""
        self._handled_job = None      # Worker, dessen Ergebnis schon ausgewertet ist
        self._want_status: str | None = None
        self._want_write: str | None = None      # "auto" | "click"
        # Lauf-IDs, die zurueckgenommen werden sollen — eine LISTE in
        # Klick-Reihenfolge (ohne Doppelte): wartet die erste Wahl hinter
        # einem Status oder einem Export, ging eine zweite, ebenfalls
        # bestaetigte Wahl sonst still verloren (Review 29.11.2026).
        self._want_undo: list[str] = []
        self._want_learn: str | None = None      # "auto" | "click"
        self._want_lernstand = False
        self._want_setup: tuple[str, dict] | None = None   # (Aktion, Parameter) der Einrichtung
        self._setup_open = False        # Einrichtungs-Dialog offen (set_setup_open)
        self._train_tracked = False     # ein mit "train" gestarteter Lauf wird verfolgt
        self._build_watch: bool | None = None   # BUILD_WATCH_KEY (None = noch nicht gelesen)
        self._lernstand_at_start = False   # das EINE lernstand nach start() fuer einen gemerkten Bau steht aus
        self._own_build = False            # ein Bau wurde in DIESER Sitzung mit "train" gestartet
        self._logged_mismatch: str | None = None
        self._claims: list[str] = []
        self._defer_logged = False
        self._write_selection: set[str] | None = None   # write_now(paths): nur diese Schluessel
        self._install_tokens: set = set()   # laufende Installationen des Einrichtungsdialogs (begin_install)
        # Fremder torch-Nutzer (Klang-Modell der Genre-Erkennung, 15.12.2026):
        # liefert dessen Code, solange er rechnet (set_install_guard).
        self._install_guard: Callable[[], str | None] | None = None
        self._user_cancel = False                       # cancel_job() hat den laufenden Auftrag angehalten

        # status --mit-ledger: ein aelteres autocue kennt die Option nicht
        # (Exit 2 ohne Dokument) -> fuer die Sitzung ohne sie.
        self._ledger_supported = True
        self._ledger_note_due = False     # Logzeile "autocue ist älter ...", sobald der Status ohne gelingt
        self._ledger_note_logged = False

        # Wissen aus den letzten Ergebnissen
        self._last_status_at: float | None = None
        self._entries: list[dict] = []
        self._ready_entries: list[dict] = []
        self._ready_ledger_keys: set[str] = set()   # bereit, aber nicht exportiert (nur aus dem Ledger)
        self._rows: tuple = ()                      # autocue_rows.Row je Track
        # Waveform-Spalte des Moduls (30.11.2026): der Hintergrund-Leser
        # (autocue_waveforms.WaveformLoader bzw. in Tests ein Fake) entsteht
        # erst, wenn die Seite Waveforms verlangt.
        self._waveforms = waveforms
        self._waves_connected = False
        self._waves_wanted = False
        self._genres_wanted = False
        self._wave_first: tuple = ()
        self._auto_attempted: set[str] = set()
        # note_export: exportierte Tracks fuer die Logzeile nach dem naechsten
        # Status — erst gemerkt, dann vom naechsten gestarteten Status uebernommen.
        self._pointer_pending: set[str] = set()
        self._pointer_keys: set[str] = set()
        self._write_batch: list[str] = []         # Schluessel der Tracks des laufenden Setz-Laufs
        self._undo_run = ""                       # Lauf-ID des laufenden Entfernens
        self._run_paths: dict[str, list[str]] = {}
        self._tool_paths_by_run: dict[str, list[str]] = {}
        self._logged_unavailable: set[str] = set()
        self._logged_error: tuple | None = None
        self._logged_history_error: str | None = None
        self._logged_not_mp3: int | None = None
        self._logged_cap: int | None = None
        self._serato_wait_logged = False
        self._seen_order: list[str] | None = None
        self._seen: set[str] = set()
        self._cue_hints: dict[str, dict] | None = None   # CUE_HINTS_KEY (None = noch nicht gelesen)
        self._learn_launched = False
        self._learn_seen_running = False
        self._learn_declined_at: float | None = None   # Uhr, als autocue "lernen" zuletzt ablehnte

        # Serato
        self._serato: Any = _UNSET   # list[str] | None (unbekannt) | _UNSET (noch nie geprueft)
        self._probe_worker = None
        self._probe_again = False

        # Timer (Kinder des Dienstes — sterben mit ihm)
        self._serato_timer = QTimer(self)
        self._serato_timer.timeout.connect(self._on_poll_tick)
        self._grace_timer = QTimer(self)
        self._grace_timer.setSingleShot(True)
        self._grace_timer.timeout.connect(self._on_grace_over)
        self._learn_timer = QTimer(self)
        self._learn_timer.timeout.connect(self._on_learn_poll)
        self._defer_timer = QTimer(self)
        self._defer_timer.timeout.connect(self._on_defer_tick)
        self._install_over.connect(self._on_install_over)

    # ------------------------------------------------------------------ Hilfen

    def _bridge_api(self):
        return self._bridge if self._bridge is not None else _bridge_mod

    def _probe_callable(self) -> Callable[[], Any]:
        if self._probe_fn is None:
            self._probe_fn = _default_probe()
        return self._probe_fn

    def _history_api(self):
        if self._history is None:
            self._history = _default_history()
        return self._history

    def _cfg(self) -> dict:
        """Die Auto-Cue-Einstellungen FRISCH aus der Config (die Einstellungs-
        seite speichert sofort, meldet aber nichts) — als reines dict, das
        der Worker-Thread gefahrlos lesen kann."""
        try:
            source = self._config_factory() if self._config_factory is not None else _default_config()
        except Exception:
            source = {}
        out = {}
        for key in CONFIG_KEYS:
            try:
                out[key] = source.get(key)
            except Exception:
                out[key] = None
        return out

    def _work_path(self) -> Path:
        if self._work_dir is None:
            self._work_dir = Path(self._bridge_api().default_work_dir())
        return self._work_dir

    def _forward_waveform(self, key: Any, data: Any) -> None:
        self.waveform_ready.emit(key, data)

    def _forward_genre(self, key: Any, genre: Any) -> None:
        self.genre_ready.emit(key, genre)

    def _emit_log(self, text: str, level: str = "") -> None:
        self.log.emit(text, level)

    def _set_snapshot(self, snap: view.Snapshot) -> None:
        if not self._active and snap.enabled:
            # Aus (Einstellung) oder gestoppt: ein spaet
            # eintreffendes Ergebnis macht die Leiste nicht wieder sichtbar.
            snap = replace(snap, enabled=False)
        snap = self._present(snap)
        self._snap = snap
        self.changed.emit(snap)

    def _auto_ready(self) -> list[dict]:
        """Bereite Tracks, die das automatische Setzen ueberhaupt nehmen darf:
        nur exportierte (Tracks allein aus dem Ledger nur per Klick)."""
        return [e for e in self._ready_entries if _key(e.get("path")) not in self._ready_ledger_keys]

    def _auto_pending(self) -> list[dict]:
        """Bereite exportierte Tracks, die das automatische Setzen in dieser
        Sitzung noch nicht versucht hat."""
        return [e for e in self._auto_ready() if _key(e.get("path")) not in self._auto_attempted]

    def _present(self, snap: view.Snapshot) -> view.Snapshot:
        """Auto-Modus, aber nichts mehr offen: alles Bereite hat Auto-Cue in
        dieser Sitzung schon versucht (ein Track oder Lauf scheitert immer
        wieder) bzw. ist nur aus dem Ledger. Dann setzt der Dienst nichts mehr
        von selbst — das Modul zeigt deshalb den Klick ("Cues setzen") statt
        "die Cues werden gleich gesetzt" (auto_write=False nur in der Anzeige;
        der Dienst liest die Einstellung fuer jeden Lauf frisch)."""
        ready = _count(snap.ready)
        if snap.auto_write and 0 < ready <= self.CAP and not self._auto_pending():
            return replace(snap, auto_write=False)
        return snap

    def _hidden_reason(self, cfg: dict) -> str:
        """Billige Vorpruefung ohne I/O: "" = Auto-Cue darf laufen, sonst der
        Grund (deaktiviert — die Leiste bleibt unsichtbar). Keine
        Rechnersperre mehr: ob ein Rechner schreiben darf, sagt
        autocue (setup bzw. Exit 7). autocue-Ordner und Python prueft die
        Bruecke im Worker."""
        if not cfg.get("autocue_enabled"):
            return _bridge_mod.DEAKTIVIERT
        return ""

    def _clock_s(self) -> float:
        try:
            return float(self._clock())
        except Exception:
            return time.monotonic()

    # ------------------------------------------------------------------ oeffentlich

    def snapshot(self) -> view.Snapshot:
        return self._snap

    def rows(self) -> tuple:
        """Die Zeilen der Tabelle (autocue_rows.Row, natuerlich sortiert) aus
        dem letzten Status mit Dokument; () vor dem ersten."""
        return self._rows

    # -- Waveform-Spalte des Moduls (30.11.2026) -------------------------

    def request_waveforms(self, first_keys=()) -> None:
        """Waveforms der Zeilen im Hintergrund lesen (Serato-Overview und
        Cue-Positionen aus den Tags der Dateien, gui/widgets/
        autocue_waveforms.py) — die Seite ruft das, solange ihre Spalte
        "Waveform" sichtbar ist. first_keys: Zeilen-Schluessel, die zuerst
        drankommen (die sichtbaren). Ergebnisse: waveform_ready(key,
        WaveData). Nach jedem Status wird von selbst nachgesehen (Serato
        schreibt Overview und Cues erst nach seiner Analyse in die Datei);
        der Leser liest nur neu, was sich geaendert hat. Solange Auto-Cue
        Cues setzt oder zuruecknimmt, ruht das Lesen."""
        if self._stopped:
            return
        self._waves_wanted = True
        self._genres_wanted = True
        self._wave_first = tuple(first_keys or ())
        self._queue_waveforms()

    def request_genres(self, first_keys=()) -> None:
        """Ohne sichtbare Waveform-Spalte (Gegenpruefung 04.12.2026):
        nur die Genre-Tags der Zeilen lesen, die sie brauchen — vorhandene
        Dateien in einem Sammelordner ("Techno") ohne aufgezeichneten Tag;
        keine Waveform. Im selben Hintergrund-Leser, mit derselben Pause
        waehrend eines Schreiblaufs, nach jedem Status erneut (gemerkte Tags
        kosten nur ein stat). Ergebnisse: genre_ready(key, Tag)."""
        if self._stopped:
            return
        self._genres_wanted = True
        self._wave_first = tuple(first_keys or ())
        self._queue_waveforms()

    def stop_waveforms(self) -> None:
        """Die Spalte "Waveform" ist ausgeblendet: nichts mehr lesen (die
        Seite verlangt danach ggf. nur die Genres, request_genres)."""
        self._waves_wanted = False
        self._genres_wanted = False
        loader = self._waveforms
        if loader is not None and not self._stopped:
            loader.request([])

    def waveform(self, key: str):
        """Das schon gelesene WaveData einer Zeile oder None (eine nach dem
        Sprachwechsel neu gebaute Seite zeigt es sofort)."""
        loader = self._waveforms
        return loader.cached(key) if loader is not None else None

    def _wave_loader(self):
        """Der Hintergrund-Leser — erst angelegt, wenn die Seite Waveforms
        verlangt (ohne sichtbare Spalte kein Zugriff auf die Library)."""
        if self._waveforms is None:
            from musicautomate.gui.widgets.autocue_waveforms import WaveformLoader
            self._waveforms = WaveformLoader(self)
        if not self._waves_connected:
            # Ueber eine Python-Methode statt Signal an Signal: das gilt fuer
            # jeden Leser, gleich wie seine Signale typisiert sind (Schluessel
            # bleiben Python-Objekte, Zusammenbau 04.12.2026).
            self._waveforms.ready.connect(self._forward_waveform)
            genre_ready = getattr(self._waveforms, "genre_ready", None)
            if genre_ready is not None:
                genre_ready.connect(self._forward_genre)
            self._waves_connected = True
            # Entsteht der Leser erst WAEHREND eines Setz-/Zuruecknehm-Laufs
            # (Modul zum ersten Mal geoeffnet, waehrend der automatische Lauf
            # nach einem Export laeuft), hat _start_job ihn nicht pausiert
            # (Audit 30.11.2026) — _on_job_finished hebt die Pause wieder auf.
            if self.is_writing():
                self._waveforms.pause(True)
        return self._waveforms

    def _queue_waveforms(self) -> None:
        """Die lesbaren MP3-Zeilen an den Leser geben: die gewuenschten zuerst,
        dann der Rest in Zeilen-Reihenfolge."""
        if not (self._waves_wanted or self._genres_wanted) or self._stopped:
            return
        rows = {}
        if self._waves_wanted:
            rows = {row.key: row for row in self._rows
                    if row.exists and row.path.lower().endswith(".mp3")}
        genre_rows = {}
        if self._genres_wanted:
            from musicautomate.core.export_history import _collection_folder
            genre_rows = {row.key: row for row in self._rows
                          if row.key not in rows and row.exists and not row.genre_tag
                          and _collection_folder(row.genre)}
        if not self._waves_wanted and not genre_rows and self._waveforms is None:
            return   # nur Genres gewuenscht, keine noetig: den Leser gar nicht erst anlegen
        first = list(dict.fromkeys(self._wave_first))

        def order(wanted):
            keys = [k for k in first if k in wanted]
            seen = set(keys)
            return keys + [k for k in wanted if k not in seen]

        items = [(k, rows[k].path) for k in order(rows)]
        if genre_rows:
            self._wave_loader().request(items, genres=[(k, genre_rows[k].path) for k in order(genre_rows)])
        else:
            self._wave_loader().request(items)

    def _pause_waveforms(self, on: bool) -> None:
        """Waehrend eines Setz-/Zuruecknehm-Laufs keine Library-Datei oeffnen:
        unter Windows kann ein offenes Handle das Ersetzen der Datei durch
        autocue scheitern lassen."""
        loader = self._waveforms
        if loader is not None:
            loader.pause(on)

    def is_writing(self) -> bool:
        """Setzt oder entfernt gerade Cues (veraendert Library-Dateien)."""
        job = self._job
        return job is not None and self._job_action in ("write", "undo") and job.isRunning()

    def is_busy(self) -> bool:
        """Fuer MainWindow._any_run_active: ein Schreib-/Entfernen-Lauf ist aktiv."""
        return self.is_writing()

    def set_export_busy_probe(self, fn: Callable[[], bool] | None) -> None:
        """fn() True = ein Export laeuft (dann wird nicht in die Library geschrieben)."""
        self._export_busy_probe = fn

    def start(self) -> None:
        """Einmal nach dem ersten Anzeigen (MainWindow._start_autocue)."""
        if self._started or self._stopped or autocue_disabled_by_env():
            return
        self._started = True
        if not self._activate(self._cfg()):
            if self._build_watched():
                # Bau vor dem Neustart (Auto-Cue noch aus): Stand holen.
                self._train_tracked = True
                self._want_lernstand = True
                self._lernstand_at_start = True
                self._pump()
            return
        self._want_status = "start"
        self._pump()

    def stop(self) -> None:
        """Beim Schliessen: Timer aus, laufenden Auftrag abbrechen. Die
        Bruecke legt die Stoppdatei an (autocue haelt zwischen zwei Tracks
        an) und beendet autocue nach AutoCueWorker.STOP_GRACE_S selbst;
        gewartet wird bis graceful_wait_ms des Workers (laenger als dieser
        eigene Kill-Pfad), erst danach hart beenden — terminate() mitten in
        der Bruecke liesse autocue verwaist weiterlaufen. Das Ergebnis eines
        Setz-/Entfernen-Laufs kommt noch ins Log (das Signal wird nach dem
        Schliessen nicht mehr zugestellt). Ein abgekoppelter Lernprozess
        bleibt."""
        if self._stopped:
            return
        self._stopped = True
        loader = self._waveforms
        if loader is not None:
            # Der Leser haengt hoechstens in EINER Datei; nicht lange warten —
            # er ist ein Daemon-Thread und endet danach von selbst.
            try:
                loader.stop(1000)
            except RuntimeError:
                pass
        self._deactivate()
        self._want_status = self._want_write = self._want_learn = None
        self._want_undo = []
        self._want_lernstand = False
        self._want_setup = None
        job = self._job
        if job is not None and job.isRunning():
            try:
                job.cancel()
            except Exception:
                pass
            job.wait(int(getattr(job, "graceful_wait_ms", 40000)))
            if job.isRunning():
                # Letztes Mittel. terminate() sendet finished SYNCHRON hier im
                # GUI-Thread (unter der Thread-Sperre): _on_job_finished wartet
                # deshalb nicht, sobald _stopped gesetzt ist.
                job.terminate()
                job.wait(1000)
        if job is not None and not job.isRunning():
            self._finish_on_stop(job)
        self._release_claims()
        probe = self._probe_worker
        if probe is not None and probe.isRunning():
            try:
                probe.cancel()
            except Exception:
                pass
            probe.wait(self.PROBE_STOP_WAIT_MS)
            if probe.isRunning():
                probe.terminate()  # _on_probe_finished wartet dann nicht (s.o.)
                probe.wait(500)

    def _finish_on_stop(self, job) -> None:
        """Ergebnis eines Setz-/Entfernen-Laufs, der waehrend stop() endete,
        noch auswerten — vor allem fuers Log (welche Tracks Cues bekamen).
        Das finished_result-Signal steht dann noch in der Warteschlange und
        verfaellt (_on_job_result ignoriert nach stop() alles)."""
        if self._handled_job is job:
            return
        payload = getattr(job, "result_payload", None)
        action = getattr(job, "action", "")
        if not isinstance(payload, dict) or payload.get("refused") or action not in ("write", "undo"):
            return
        self._handled_job = job
        if action == "write":
            self._on_write_result(payload)
        else:
            self._on_undo_result(payload)

    def request_status(self, reason: str = "") -> None:
        """Status anfordern. reason "seite" (Modul Auto-Cue gezeigt) nur, wenn
        der letzte Status aelter als STATUS_MIN_INTERVAL_S ist."""
        if not self._started or self._stopped:
            return
        if not self._activate(self._cfg()):
            return
        if reason == "seite":
            pending = self._want_status is not None or (
                self._job is not None and self._job_action == "status")
            last = self._last_status_at
            recent = last is not None and self._clock_s() - last < self.STATUS_MIN_INTERVAL_S
            if pending or recent:
                self._pump()  # ein schon angeforderter Status (Einschalten) laeuft trotzdem
                return
        self._want_status = reason or "anfrage"
        self._pump()

    def note_export(self, exported: list[dict] | None) -> None:
        """ExportPage._finalize_export: diese Tracks sind gerade in die
        Library kopiert worden (stats["exported"]; die Exportliste hat sie
        schon). Ein neu exportierter Track darf wieder automatisch Cues
        bekommen. Nach dem naechsten Status kommt EINE Logzeile, wie viele
        davon bereit sind bzw. auf die Serato-Analyse warten (_log_pointer)."""
        items = [e for e in (exported or []) if isinstance(e, dict) and e.get("dst")]
        if not items:
            return
        for item in items:
            key = _key(item["dst"])
            self._auto_attempted.discard(key)
            self._pointer_pending.add(key)
        self.request_status("export")

    def write_now(self, paths: list[str] | None = None) -> None:
        """Klick "Cues setzen". paths None: alles, was der letzte Status
        bereit nannte; sonst nur die bereiten unter diesen Pfaden (Auswahl der
        Tabelle) — ist keiner davon bereit, eine Logzeile und nichts weiter."""
        if not self._started or self._stopped:
            return
        if paths is None:
            self._write_selection = None
        else:
            self._write_selection = {_key(p) for p in paths if p}
        self._want_write = "click"
        self._pump()

    def undo_run(self, run_id: str) -> None:
        """Klick auf einen Lauf im Menue "Zurücknehmen" (nach der Rueckfrage
        der Seite): nur ein Lauf aus Snapshot.runs mit zuruecknehmbaren
        Tracks, sonst eine Logzeile. Mehrere Wahlen, waehrend noch etwas
        laeuft (Status, Export): eine nach der anderen, in Klick-Reihenfolge;
        derselbe Lauf zweimal zaehlt einmal."""
        if not self._started or self._stopped:
            return
        runs = self._snap.runs or ()
        found = next((r for r in runs if isinstance(r, dict) and r.get("run") == run_id), None)
        if not isinstance(run_id, str) or not run_id or found is None or not _count(found.get("undoable")):
            self._emit_log(t("Dieser Lauf hat nichts mehr zum Zurücknehmen."))
            return
        if run_id not in self._want_undo:
            self._want_undo.append(run_id)
        self._pump()

    def undo_last(self) -> None:
        """Den juengsten MusicAutomate-Lauf zuruecknehmen (Snapshot.last_run;
        ueber undo_run)."""
        if not self._started or self._stopped:
            return
        run = self._snap.last_run if isinstance(self._snap.last_run, dict) else {}
        run_id = run.get("run")
        if not isinstance(run_id, str) or not run_id:
            return
        self.undo_run(run_id)

    def cancel_job(self) -> None:
        """Klick "Stop": ein laufendes Setzen/Zuruecknehmen haelt nach dem
        aktuellen Track an (Stoppdatei; nach AutoCueWorker.STOP_GRACE_S
        beendet die Bruecke autocue selbst — sicher, autocue ersetzt Dateien
        atomar). Wartende Setz-/Zuruecknehm-Wuensche verfallen. Sonst nichts."""
        if self._stopped or not self.is_writing():
            return
        self._want_write = None
        self._want_undo = []
        self._write_selection = None
        if self._user_cancel:
            return
        self._user_cancel = True
        try:
            self._job.cancel()
        except Exception:
            pass
        self._emit_log(t("Auto-Cue hält nach dem aktuellen Track an …"))

    def start_learning(self) -> None:
        """Klick "Jetzt lernen" (automatisches Lernen aus)."""
        if not self._started or self._stopped:
            return
        self._want_learn = "click"
        self._pump()

    def retry(self) -> None:
        """Klick "Prüfen": Status sofort, ein Fehler wird wieder gemeldet."""
        if not self._started or self._stopped:
            return
        if not self._activate(self._cfg()):
            return
        self._logged_error = None
        self._want_status = "erneut"
        if self._job is None:
            self._set_snapshot(replace(self._snap, checking=True))
        self._pump()

    # -- Einrichtung (Einrichtungsdialog) -----------------------------

    def run_setup_job(self, action: str, *, library_dir: str | None = None,
                      version: str | None = None) -> bool:
        """Einen Auftrag der Einrichtung einreihen (SETUP_ACTIONS). Laeuft
        auch, wenn Auto-Cue aus ist. False: unbekannte Aktion, Dienst nicht
        gestartet bzw. gestoppt, oder ein Auftrag der Einrichtung wartet bzw.
        laeuft schon. Das Ergebnis kommt per setup_result."""
        if action not in SETUP_ACTIONS or self._stopped or not self._started:
            return False
        if self._want_setup is not None or (self._job is not None and self._job_action in SETUP_ACTIONS):
            return False
        params: dict = {}
        if action in ("setup_check", "setup_apply"):
            params["library_dir"] = library_dir or ""
        elif action == "model_use":
            params["version"] = version or ""
        self._want_setup = (action, params)
        self._pump()
        return True

    def cancel_setup_check(self) -> None:
        """Eine lesende Pruefung der Einrichtung abbrechen (setup_check bzw.
        device_check, SETUP_READ_ACTIONS; Abwuergen ist sicher, autocue liest
        nur). Ein wartender Wunsch verfaellt — und wird trotzdem beantwortet
        (setup_result "abgebrochen"): ohne Antwort hielt der Dialog den Auftrag
        fuer laufend und startete nie wieder einen."""
        if self._want_setup is not None and self._want_setup[0] in SETUP_READ_ACTIONS:
            action = self._want_setup[0]
            self._want_setup = None
            result = _bridge_mod.BridgeResult(False, _bridge_mod.ABGEBROCHEN, None, None,
                                              error=t("Prüfung abgebrochen."), command=action, cancelled=True)
            self.setup_result.emit(action, {"action": action, "result": result.to_dict(), "unavailable": None,
                                            "error": None})
            return
        if self._job is not None and self._job_action in SETUP_READ_ACTIONS:
            try:
                self._job.cancel()
            except Exception:
                pass

    def set_setup_open(self, is_open: bool) -> None:
        """Der Einrichtungs-Dialog ist offen bzw. zu: ein laufender Lernlauf
        wird dann alle LEARN_POLL_DIALOG_MS bzw. LEARN_POLL_MS abgefragt.
        Beim Oeffnen einmal lernstand — auch bei Auto-Cue aus: nach einem
        Neustart der App kennt sonst niemand den laufenden bzw. fertigen Bau
        und last.version fuer "Modell verwenden"."""
        self._setup_open = bool(is_open)
        if self._stopped:
            return
        if self._learning().get("state") == "laeuft":
            self._after_learning_update(seen=False)
        if self._setup_open and self._started:
            self._want_lernstand = True
            self._pump()

    # -- Installation im Einrichtungsdialog -----------------------------

    def begin_install(self) -> object | None:
        """Der Dialog beginnt eine Installation (Pakete oder ffmpeg): ab jetzt
        startet kein Auftrag aus AUTOCUE_INSTALL_BLOCKED. Gibt ein Zeichen fuer
        release_install zurueck — oder None, wenn ein solcher Auftrag gerade
        LAEUFT (dann startet die Installation nicht). Ein nur wartender Wunsch
        haelt sie nicht auf: die Installation gewinnt."""
        if self.install_blocker() is not None:
            return None
        token = object()
        self._install_tokens.add(token)
        return token

    def install_blocker(self) -> str | None:
        """Der LAUFENDE Auftrag aus AUTOCUE_INSTALL_BLOCKED, der eine
        Installation verhindert (sonst None) — der Dialog nennt ihn im
        Hinweis. Dann INSTALL_RUNNING, solange schon
        eine Installation laeuft. Danach fragt sie den Pruefer fremder
        torch-Nutzer (set_install_guard) und liefert dessen Code."""
        if self._job is not None and self._job is not self._job_over \
                and self._job_action in AUTOCUE_INSTALL_BLOCKED:
            return self._job_action
        if self._install_tokens:
            # Das andere Einrichtungsfenster installiert schon: zwei pip-Laeufe
            # in dieselbe Python-Umgebung koennen torch zerschiessen.
            return INSTALL_RUNNING
        guard = self._install_guard
        if guard is not None:
            try:
                code = guard()
            except Exception:  # noqa: BLE001 — ein kaputter Pruefer sperrt nicht dauerhaft
                code = None
            if isinstance(code, str) and code:
                return code
        return None

    def set_install_guard(self, probe: Callable[[], str | None] | None) -> None:
        """Pruefer fuer einen fremden torch-Nutzer (der Klang-Prozess der
        Genre-Erkennung): liefert er einen Code, startet keine Installation
        (begin_install gibt None, install_blocker nennt den Code). Beide
        Einrichtungsdialoge installieren in dieselbe Python-Umgebung."""
        self._install_guard = probe

    def release_install(self, token: object) -> None:
        """Die Installation ist zu Ende (gleich wie). Aus jedem Thread: der
        Dialog ruft es aus seinem Installer-Auftrag, damit die Sperre auch
        faellt, wenn das Fenster inzwischen zu oder geloescht ist."""
        self._install_over.emit(token)

    def install_running(self) -> bool:
        return bool(self._install_tokens)

    def _on_install_over(self, token: object) -> None:
        if token not in self._install_tokens:
            return
        self._install_tokens.discard(token)
        if self._install_tokens or self._stopped or not self._started:
            return
        # Zurueckgestelltes ohne Zutun nachholen (automatisches Setzen/Lernen
        # prueft seine Bedingungen frisch; wartende Einrichtungs-Auftraege).
        self._maybe_auto_write()
        self._maybe_auto_learn()
        self._pump()

    def _setup_waits(self) -> bool:
        """Der wartende Auftrag der Einrichtung bleibt waehrend einer
        Installation liegen (AUTOCUE_INSTALL_BLOCKED)."""
        return bool(self._install_tokens) and self._want_setup is not None \
            and self._want_setup[0] in AUTOCUE_INSTALL_BLOCKED

    def _tracking(self) -> bool:
        """Ein Lernlauf wird auch bei Auto-Cue aus verfolgt: nach "train" bzw.
        solange der Dialog offen ist."""
        return self._train_tracked or self._setup_open

    # ------------------------------------------------------------------ an/aus

    def _activate(self, cfg: dict) -> bool:
        """Einstellungen pruefen. False (Auto-Cue aus):
        Leiste unsichtbar, Timer aus. Beim (Wieder-)Einschalten startet der
        Serato-Waechter und ein Status wird angefordert."""
        hidden = self._hidden_reason(cfg)
        if hidden:
            if self._active or self._snap.enabled or self._snap.reason != hidden:
                self._deactivate()
                self._set_snapshot(view.snapshot_failed(self._snap, hidden, cfg=cfg))
            return False
        if not self._active:
            self._active = True
            snap = replace(view.with_settings(self._snap, cfg), cap=self.CAP)
            if not snap.enabled or snap.reason in view.HIDDEN_REASONS:
                snap = replace(snap, enabled=True, available=True, reason=_bridge_mod.OK, error=None)
                self._want_status = self._want_status or "aktiv"
            self._set_snapshot(snap)
            self._ensure_watch()
        return True

    def _deactivate(self) -> None:
        self._active = False
        self._stop_watch()

    def _ensure_watch(self) -> None:
        if self._active and not self._stopped and not self._serato_timer.isActive():
            self._serato_timer.start(self.SERATO_POLL_MS)
            self._probe()

    def _stop_watch(self) -> None:
        for timer in (self._serato_timer, self._grace_timer, self._defer_timer):
            timer.stop()
        if not self._tracking():
            self._learn_timer.stop()

    # ------------------------------------------------------------------ Serato

    def _on_poll_tick(self) -> None:
        self._probe()

    def _probe(self, after_grace: bool = False) -> None:
        if self._stopped:
            return
        worker = self._probe_worker
        if worker is not None:
            # Eine Pruefung laeuft: ihr Ergebnis reicht — nach der
            # Gnadenfrist aber eine FRISCHE abwarten.
            self._probe_again = self._probe_again or after_grace
            return
        from musicautomate.gui.widgets.workers import DiscoveryWorker
        worker = DiscoveryWorker(functools.partial(_probe_serato, self._probe_callable()))
        worker.after_grace = after_grace
        worker.finished_result.connect(self._on_probe_result)
        worker.finished.connect(self._on_probe_finished)
        self._probe_worker = worker
        worker.start()

    def _on_probe_result(self, result: dict) -> None:
        # Es laeuft hoechstens EINE Pruefung; _probe_worker wird erst in
        # _on_probe_finished (nach diesem Slot) geleert.
        worker = self._probe_worker
        if self._stopped:
            return
        self._on_serato(result.get("payload"), bool(getattr(worker, "after_grace", False)))

    def _on_probe_finished(self) -> None:
        worker = self._probe_worker
        self._probe_worker = None
        if self._stopped:
            return  # nie wait() nach stop() — siehe _on_job_finished
        if worker is not None:
            worker.wait(1000)
        if self._probe_again and not self._stopped:
            self._probe_again = False
            self._probe(after_grace=True)

    def _on_serato(self, names, after_grace: bool = False) -> None:
        """Ergebnis einer Serato-Pruefung: [] = zu, Namen = laeuft, None =
        unbekannt (zaehlt als laeuft)."""
        prev = self._serato
        self._serato = names
        first = prev is _UNSET
        running = names is None or bool(names)
        was_running = first or prev is None or bool(prev)
        state = None if names is None else bool(names)
        if self._snap.serato_running != state:
            self._set_snapshot(replace(self._snap, serato_running=state))
        if first:
            # Erste Pruefung: der Start-Status kann schon da sein und hat auf
            # diese Antwort gewartet (_maybe_auto_write).
            self._maybe_auto_write()
            self._maybe_auto_learn()
            return
        if running:
            # Laeuft (wieder) — eine laufende Gnadenfrist verfaellt.
            self._grace_timer.stop()
            if not was_running and names:
                self._emit_log(t("Serato gestartet."))
            return
        if after_grace:
            self.request_status("serato")
        elif was_running:
            # laeuft (oder unbekannt) -> zu: erst nach der Gnadenfrist pruefen —
            # Serato schreibt beim Beenden noch Tags zurueck.
            self._serato_wait_logged = False
            self._emit_log(t("Serato geschlossen – Auto-Cue prüft in {s} Sekunden.").format(
                s=max(1, round(self.SERATO_GRACE_MS / 1000))))
            self._grace_timer.start(self.SERATO_GRACE_MS)

    def _on_grace_over(self) -> None:
        if not self._stopped and self._active:
            self._probe(after_grace=True)

    def _serato_closed(self) -> bool:
        return isinstance(self._serato, list) and not self._serato

    # ------------------------------------------------------------------ Export laeuft?

    def _export_busy(self) -> bool:
        probe = self._export_busy_probe
        if probe is None:
            return False
        try:
            return bool(probe())
        except Exception:
            return True  # im Zweifel nicht in die Library schreiben

    def _defer_for_export(self) -> None:
        if not self._defer_logged:
            self._defer_logged = True
            self._emit_log(t("Auto-Cue wartet, bis der Export fertig ist."))
        if not self._defer_timer.isActive():
            self._defer_timer.start(self.EXPORT_RECHECK_MS)

    def _on_defer_tick(self) -> None:
        if self._stopped or not self._export_busy():
            self._defer_timer.stop()
            self._defer_logged = False
            self._pump()

    # ------------------------------------------------------------------ Auftraege

    def _pump(self) -> None:
        """Naechsten Wunsch starten, wenn gerade nichts laeuft. Ist Auto-Cue
        aus, laufen nur Auftraege der Einrichtung und lernstand eines
        verfolgten Laufs."""
        if self._stopped or not self._started or self._job is not None:
            return
        if not self._active:
            if self._want_setup is not None and not self._setup_waits():
                self._start_setup(self._cfg())
            elif self._want_lernstand and self._tracking():
                self._start_lernstand(self._cfg())
            return
        cfg = self._cfg()
        if (self._want_undo or self._want_write is not None) and self._export_busy():
            self._defer_for_export()
            if self._want_status is not None:
                self._start_status(cfg)  # lesen darf auch waehrend des Exports
            return
        if self._want_undo:
            run_id = self._want_undo.pop(0)
            self._start_undo(cfg, run_id)
            return
        if self._want_write is not None:
            kind, self._want_write = self._want_write, None
            if self._start_write(cfg, kind):
                return
        if self._want_setup is not None and not self._setup_waits():
            self._start_setup(cfg)
            return
        if self._want_learn is not None:
            kind, self._want_learn = self._want_learn, None
            if self._start_learn(cfg, kind):
                return
        if self._want_status is not None:
            self._start_status(cfg)
            return
        if self._want_lernstand:
            self._start_lernstand(cfg)

    def _start_lernstand(self, cfg: dict) -> None:
        """lernstand liest nur (Vertrag 5) und laeuft auch bei Auto-Cue aus,
        wenn ein Bau verfolgt wird bzw. der Dialog offen ist — deshalb ohne
        die Auto-Cue-Pruefung der Vorpruefung (sonst antwortete die Bruecke
        dann immer "deaktiviert")."""
        self._want_lernstand = False
        self._start_job("lernstand", {"cfg": cfg, "work_dir": self._work_path(), "require_enabled": False})

    def _start_job(self, action: str, kwargs: dict, kind: str = "") -> None:
        from musicautomate.gui.widgets.workers import AutoCueWorker
        worker = AutoCueWorker(action, kwargs, bridge=self._bridge)
        worker.progress.connect(self._on_job_progress)
        worker.track_event.connect(self._on_track_event)
        worker.phase.connect(self._on_job_phase)
        worker.finished_result.connect(self._on_job_result)
        worker.error.connect(self._on_job_error)
        worker.finished.connect(self._on_job_finished)
        self._job = worker
        self._job_action = action
        self._job_kind = kind
        if action in ("write", "undo"):
            self._pause_waveforms(True)
        worker.start()

    def _start_status(self, cfg: dict) -> None:
        self._want_status = None
        # Die Logzeile nach einem Export gilt erst fuer einen Status, der
        # NACH dem Export gestartet ist (ein schon laufender las die
        # Exportliste davor).
        self._pointer_keys |= self._pointer_pending
        self._pointer_pending = set()
        self._set_snapshot(replace(view.with_settings(self._snap, cfg), checking=True))
        with_ledger = bool(self._ledger_supported)
        prepare = functools.partial(_status_prepare, self._history_api(), cfg.get("library_dir") or "",
                                    with_ledger)
        self._start_job("status", {"cfg": cfg, "entries": [], "work_dir": self._work_path(),
                                   "durchgang": True, "with_ledger": with_ledger, "prepare": prepare})

    def _start_write(self, cfg: dict, kind: str) -> bool:
        selection, self._write_selection = self._write_selection, None
        if self._install_tokens:
            # Installation im Einrichtungsdialog: automatisch still (kommt nach
            # release_install wieder), per Klick EINE Zeile.
            if kind == "click":
                self._emit_log(t("Auto-Cue: Während im Fenster „Auto-Cue einrichten“ etwas installiert wird, "
                                 "werden keine Cues gesetzt – danach erneut."))
            return False
        snap = view.with_settings(self._snap, cfg)
        learning = snap.learning if isinstance(snap.learning, dict) else {}
        if not snap.model_available:
            if kind == "click":
                self._emit_log(t("Auto-Cue nicht verfügbar: {reason}").format(
                    reason=view.reason_text(view.NO_MODEL_REASON)), "alert")
            return False
        if learning.get("state") == "laeuft":
            if kind == "click":
                self._emit_log(t("Auto-Cue lernt gerade – Cues werden erst danach gesetzt."))
            return False
        if kind == "auto":
            if self._grace_timer.isActive():
                return False  # nach der Gnadenfrist kommt ein Status, dann erneut
            entries = self._auto_pending()
            if not entries or len(entries) > self.CAP or not snap.auto_write:
                return False
            max_tracks: int | None = self.CAP
        else:
            # Per Klick: alles, was der LETZTE Status bereit nannte (ohne
            # Obergrenze; auch Tracks nur aus dem Ledger), bzw. nur die
            # bereiten der Auswahl. Nichts bereit (z.B. ein Klick, der hinter
            # einem Status wartete, der nun 0 meldet) = nichts tun — nie die
            # ganze Exportliste (autocue laedt sonst das Modell fuer nichts,
            # und der Vorhoer-Player gaebe alle diese Dateien frei).
            entries = list(self._ready_entries)
            if selection is not None:
                entries = [e for e in entries if _key(e.get("path")) in selection]
                if not entries:
                    self._emit_log(t("Keiner der ausgewählten Tracks ist bereit für Cues."))
                    return False
            max_tracks = None
        if not entries:
            return False
        paths = [str(e.get("path")) for e in entries if e.get("path")]
        self._write_batch = [_key(p) for p in paths]
        self._claim(paths)
        self._set_snapshot(replace(snap, writing=(0, len(paths)), error=None))
        self._start_job("write", {
            "cfg": cfg, "paths": entries, "work_dir": self._work_path(), "max_tracks": max_tracks,
            "prepare": functools.partial(_serato_gate, self._probe_callable()),
        }, kind)
        return True

    def _start_undo(self, cfg: dict, run_id: str) -> None:
        paths = list(dict.fromkeys(self._run_paths.get(run_id, []) + self._tool_paths_by_run.get(run_id, [])))
        self._undo_run = run_id
        self._claim(paths)
        self._set_snapshot(replace(view.with_settings(self._snap, cfg), undoing=(0, 0), error=None))
        self._start_job("undo", {
            "cfg": cfg, "run_id": run_id, "work_dir": self._work_path(),
            "prepare": functools.partial(_serato_gate, self._probe_callable()),
        }, "click")

    def _start_setup(self, cfg: dict) -> None:
        action, params = self._want_setup
        self._want_setup = None
        self._start_job(action, dict(params, cfg=cfg, work_dir=self._work_path()), "setup")
        self.setup_started.emit(action)

    def _start_learn(self, cfg: dict, kind: str) -> bool:
        if self._install_tokens:
            # wie _start_write: automatisch still, per Klick EINE Zeile
            if kind == "click":
                self._emit_log(t("Auto-Cue: Während im Fenster „Auto-Cue einrichten“ etwas installiert wird, "
                                 "wird nicht gelernt – danach erneut."))
            return False
        self._start_job("lernen", {
            "cfg": cfg, "work_dir": self._work_path(),
            "prepare": functools.partial(_serato_gate, self._probe_callable()),
        }, kind)
        return True

    # ------------------------------------------------------------------ Vorhoer-Player

    def _claim(self, paths: list[str]) -> None:
        if not paths:
            return
        from musicautomate.gui.widgets import preview_player
        try:
            preview_player.claim_files(paths)
        except Exception:
            return
        self._claims = list(self._claims) + list(paths)

    def _release_claims(self) -> None:
        claims, self._claims = self._claims, []
        if not claims:
            return
        from musicautomate.gui.widgets import preview_player
        try:
            preview_player.unlock_paths(claims)
        except Exception:
            pass

    # ------------------------------------------------------------------ Worker-Slots

    def _on_job_progress(self, current: int, total: int) -> None:
        if self._stopped:
            return
        if self._job_action == "setup_check":
            self.setup_progress.emit(current, total)
        elif self._job_action == "write":
            self._set_snapshot(replace(self._snap, writing=(current, total)))
            self._emit_log("\r" + t("Auto-Cue setzt Cues … {current}/{total}").format(
                current=current, total=total))
        elif self._job_action == "undo":
            self._set_snapshot(replace(self._snap, undoing=(current, total)))
            self._emit_log("\r" + t("Auto-Cue nimmt Auto-Cues zurück … {current}/{total}").format(
                current=current, total=total))

    def _on_job_phase(self, name: str) -> None:
        if not self._stopped and self._job_action == "setup_check":
            self.setup_phase.emit(name)

    def _on_track_event(self, path: str, status: str) -> None:
        """track-Ereignis des laufenden Setz-/Zuruecknehm-Laufs weiterreichen."""
        if self._stopped or self._job_action not in ("write", "undo"):
            return
        self.track_progress.emit(path, status)

    def _on_job_result(self, payload: dict) -> None:
        self._job_over = self._job
        action = payload.get("action") or self._job_action
        if action in ("write", "undo"):
            self._release_claims()
        if self._stopped:
            return  # ein Setz-/Entfernen-Ergebnis hat stop() schon ausgewertet
        self._handled_job = self._job
        if not self._active and (action == "status" or (action == "lernstand" and not self._tracking())):
            return  # inzwischen ausgeschaltet: lesende Ergebnisse verfallen
        if action in SETUP_ACTIONS:
            self._on_setup_result(payload)
            return
        handler = {
            "status": self._on_status_result,
            "write": self._on_write_result,
            "undo": self._on_undo_result,
            "lernstand": self._on_lernstand_result,
            "lernen": self._on_learn_result,
        }.get(action)
        if handler is not None:
            handler(payload)

    def _on_job_error(self, msg: str) -> None:
        self._job_over = self._job
        action = self._job_action
        if action in ("write", "undo"):
            self._release_claims()
        if action == "write" and self._job_kind == "auto":
            self._give_up_auto_batch()
        if self._stopped:
            return
        if action in SETUP_ACTIONS:
            # Nie snapshot_failed: der Dialog zeigt den Fehler, das Modul bleibt.
            self.setup_result.emit(action, {"action": action, "result": None, "unavailable": None,
                                            "error": msg or _bridge_mod.FEHLER})
            return
        snap = replace(self._snap, writing=None, undoing=None, checking=False)
        if action == "lernen":
            self._learn_declined_at = self._clock_s()  # nicht bei jedem Status neu versuchen
        if action in ("lernstand", "lernen"):
            self._set_snapshot(snap)
            return
        self._set_snapshot(view.snapshot_failed(snap, _bridge_mod.FEHLER, msg or _bridge_mod.FEHLER))
        self._log_error(_bridge_mod.FEHLER, msg)

    def _on_job_finished(self) -> None:
        job = self._job
        action = self._job_action
        self._job = None
        self._job_action = ""
        self._user_cancel = False
        if action in ("write", "undo"):
            self._pause_waveforms(False)
        if self._stopped:
            # Nie wait() nach stop(): kommt finished aus job.terminate() (unter
            # Windows synchron im GUI-Thread, Thread-Sperre gehalten), haengt
            # wait() auf derselben Sperre fuer immer. stop() wartet selbst.
            return
        if job is not None:
            job.wait(1000)
        self._pump()

    # ------------------------------------------------------------------ Ergebnisse

    @staticmethod
    def _result_obj(payload: dict) -> SimpleNamespace:
        """Das BridgeResult-dict des Workers als Objekt (reason/data/error),
        so wie autocue_view es liest."""
        raw = payload.get("result") or {}
        fields = dict(ok=False, reason=_bridge_mod.FEHLER, exit_code=None, data=None, tail=[],
                      error=None, command="", returncode=None, cancelled=False, timed_out=False)
        fields.update(raw if isinstance(raw, dict) else {})
        return SimpleNamespace(**fields)

    def _log_error(self, reason: str, error: str | None, doc: dict | None = None) -> None:
        """Eine Fehlerzeile (rot) — derselbe Fehler hintereinander nur einmal.
        Bei ADVICE_REASONS zuerst der Klartext mit Rat (autocue_setup.
        refusal_text, mit state_dir aus doc), dahinter die Meldung von
        autocue als Einzelheit — dasselbe Muster wie der Einrichtungsdialog
        (_failure)."""
        marker = (reason, error)
        if marker == self._logged_error:
            return
        self._logged_error = marker
        if reason == view.LOCK_REASON:
            self._emit_log(t("Auto-Cue läuft schon in einem anderen Fenster – später erneut."))
            return
        advice = autocue_setup.refusal_text(reason, doc) if reason in ADVICE_REASONS else ""
        if advice:
            detail = (error or "").strip()
            msg = advice + (" – " + detail if detail else "")
        else:
            msg = error or reason
        self._emit_log(t("Auto-Cue-Fehler: {msg}").format(msg=msg), "alert")

    def _log_unavailable(self, snap: view.Snapshot) -> None:
        """"Auto-Cue nicht verfügbar: ..." einmal pro Sitzung und Grund."""
        reason = snap.reason
        if reason in self._logged_unavailable:
            return
        self._logged_unavailable.add(reason)
        self._emit_log(t("Auto-Cue nicht verfügbar: {reason}").format(
            reason=view.reason_text(reason, snap.autocue_dir)))

    def _on_status_result(self, payload: dict) -> None:
        cfg = self._cfg()
        for line in payload.get("logs") or []:
            self._emit_log(str(line))
        result = self._result_obj(payload)
        if (payload.get("with_ledger") and result.reason == _bridge_mod.NICHT_VERFUEGBAR
                and not isinstance(result.data, dict)):
            # Aelteres autocue: kennt --mit-ledger nicht (Exit 2 ohne
            # Dokument). Fuer die Sitzung ohne die Option, gleich noch einmal
            # — erst wenn auch das scheitert, ist Auto-Cue nicht verfuegbar.
            self._ledger_supported = False
            self._ledger_note_due = True
            self._want_status = self._want_status or "ohne_ledger"
            return
        not_mp3 = payload.get("not_mp3")
        self._last_status_at = self._clock_s()
        prev = replace(self._snap, checking=False)
        snap = view.snapshot_from_status(result, prev=prev, cfg=cfg,
                                         not_mp3=not_mp3 if isinstance(not_mp3, int) else None)
        snap = replace(snap, checking=False, cap=self.CAP)
        doc = result.data if isinstance(result.data, dict) else None

        if not snap.enabled or snap.reason in view.HIDDEN_REASONS:
            self._deactivate()
            self._set_snapshot(snap)
            return
        if not snap.available:
            # autocue-Ordner fehlt, Python fehlt, autocue zu alt, Rechner nicht
            # freigegeben: einmal pro Sitzung melden, Waechter aus.
            self._ledger_note_due = False  # "nicht verfügbar" sagt schon alles
            self._stop_watch()
            self._set_snapshot(snap)
            self._log_unavailable(snap)
            return
        rows_before = self._rows
        if doc is not None:
            # Vor dem Anzeigen: _present braucht die bereiten Tracks dieses Status.
            self._remember_files(payload.get("entries") or [], doc, payload.get("export_rows") or [],
                                 str(payload.get("library_dir") or cfg.get("library_dir") or ""))
            snap = self._merge_serato(snap, doc)
        self._set_snapshot(snap)
        if doc is not None and self._rows != rows_before:
            self.rows_changed.emit(self._rows)
        if doc is not None:
            self._queue_waveforms()
        if doc is not None:
            self._ensure_watch()
            if self._ledger_note_due and not self._ledger_note_logged:
                self._ledger_note_logged = True
                self._emit_log(t("autocue ist älter als MusicAutomate – das Modul Auto-Cue zeigt nur "
                                 "die exportierten Tracks (autocue aktualisieren)."))
            self._ledger_note_due = False

        if snap.error is not None:
            self._log_error(snap.reason, result.error or snap.error, doc)
        elif doc is not None:
            self._logged_error = None
        self._log_library_mismatch(snap)

        history_error = payload.get("history_error")
        if history_error and history_error != self._logged_history_error:
            self._logged_history_error = history_error
            self._emit_log(t("Auto-Cue-Fehler: {msg}").format(msg=history_error), "alert")
        if isinstance(not_mp3, int) and not_mp3 > 0 and not_mp3 != self._logged_not_mp3:
            self._logged_not_mp3 = not_mp3
            if not_mp3 == 1:
                self._emit_log(t("1 exportierter Track ist keine MP3 – Auto-Cue setzt Cues nur in MP3s."))
            else:
                self._emit_log(t("{n} exportierte Tracks sind keine MP3 – Auto-Cue setzt Cues nur in MP3s.").format(
                    n=not_mp3))
        if doc is None:
            return
        self._log_corrections(doc)
        self._log_pointer()
        self._after_learning_update()
        self._maybe_auto_write()
        self._maybe_auto_learn()

    def _log_library_mismatch(self, snap: view.Snapshot) -> None:
        """Library von autocue (setup.library_root) != library_dir: EINE
        Logzeile je abweichendem Ordner (das Modul bietet den Einstieg)."""
        root = view.library_mismatch(snap)
        if root is None:
            self._logged_mismatch = None
            return
        if root != self._logged_mismatch:
            self._logged_mismatch = root
            self._emit_log(view.library_mismatch_text(root))

    def _log_pointer(self) -> None:
        """Nach dem ersten Status seit einem Export: EINE Zeile, wie viele der
        exportierten Tracks jetzt bereit sind (setzt der Auto-Modus sie
        ohnehin, entfaellt sie) — sonst, wie viele auf die Serato-Analyse
        warten. Danach vergessen."""
        keys, self._pointer_keys = self._pointer_keys, set()
        if not keys:
            return
        states = {row.key: row.state for row in self._rows if row.key in keys}
        ready = sum(1 for state in states.values() if state == autocue_rows.STATE_READY)
        waiting = sum(1 for state in states.values() if state == autocue_rows.STATE_WAITING)
        auto = bool(self._snap.auto_write)
        if ready and not auto:
            if ready == 1:
                self._emit_log(t("Auto-Cue: 1 exportierter Track ist bereit für Cues – jetzt im Modul "
                                 "Auto-Cue Cues setzen."))
            else:
                self._emit_log(t("Auto-Cue: {n} exportierte Tracks sind bereit für Cues – jetzt im Modul "
                                 "Auto-Cue Cues setzen.").format(n=ready))
        elif waiting and not auto:
            if waiting == 1:
                self._emit_log(t("Auto-Cue: 1 exportierter Track wartet auf die Serato-Analyse – danach "
                                 "im Modul Auto-Cue Cues setzen."))
            else:
                self._emit_log(t("Auto-Cue: {n} exportierte Tracks warten auf die Serato-Analyse – danach "
                                 "im Modul Auto-Cue Cues setzen.").format(n=waiting))
        elif waiting:
            if waiting == 1:
                self._emit_log(t("Auto-Cue: 1 exportierter Track wartet auf die Serato-Analyse – danach "
                                 "setzt Auto-Cue die Cues."))
            else:
                self._emit_log(t("Auto-Cue: {n} exportierte Tracks warten auf die Serato-Analyse – danach "
                                 "setzt Auto-Cue die Cues.").format(n=waiting))

    def _merge_serato(self, snap: view.Snapshot, doc: dict) -> view.Snapshot:
        """Serato aus dem Status-Dokument (autocues eigene Pruefung) und dem
        Waechter zusammenfuehren: Serato laeuft, sobald EINER es sieht (oder
        der Waechter es nicht weiss). Sieht nur das Dokument Serato, zaehlt das
        wie eine Waechter-Beobachtung — das naechste "zu" des Waechters ist dann
        ein Schliessen mit Gnadenfrist, kein stiller Wechsel."""
        serato = doc.get("serato")
        if isinstance(serato, dict) and serato.get("running") is True:
            if self._serato is _UNSET or self._serato_closed():
                procs = serato.get("processes")
                names = sorted(str(p) for p in procs) if isinstance(procs, list) and procs else ["Serato"]
                self._serato = names
                self._grace_timer.stop()
            return replace(snap, serato_running=True)
        watched = self._serato
        if watched is _UNSET or self._serato_closed():
            return snap
        return replace(snap, serato_running=None if watched is None else True)

    def _remember_files(self, entries: list[dict], doc: dict, export_rows: list[dict] | None = None,
                        library_dir: str = "") -> None:
        """Aus dem Status-Dokument: bereite Tracks (je Schluessel einmal; die
        nicht exportierten merkt _ready_ledger_keys — die setzt nur ein
        Klick), Tool-Pfade je Lauf (mit --mit-ledger jeder Track mit
        Auto-Cues: Zuruecknehmen sperrt so alle im Vorhoer-Player) und die
        Zeilen der Tabelle (autocue_rows.build_rows)."""
        by_key = {_key(e.get("path")): e for e in entries if isinstance(e, dict) and e.get("path")}
        self._entries = list(by_key.values())
        exported = set(by_key)
        for row in export_rows or ():
            if isinstance(row, dict) and row.get("path"):
                exported.add(_key(row["path"]))
        ready: list[dict] = []
        ready_keys: set[str] = set()
        ledger_keys: set[str] = set()
        tools: dict[str, list[str]] = {}
        files = doc.get("files")
        items = [i for i in files if isinstance(i, dict) and i.get("path")] if isinstance(files, list) else []
        for item in items:
            key = _key(item["path"])
            if item.get("state") == "bereit" and key not in ready_keys:
                ready_keys.add(key)
                ready.append(by_key.get(key) or {"path": str(item["path"])})
                if key not in exported:
                    ledger_keys.add(key)
            tool = item.get("tool")
            if isinstance(tool, dict) and isinstance(tool.get("run"), str):
                paths = tools.setdefault(tool["run"], [])
                if str(item["path"]) not in paths:
                    paths.append(str(item["path"]))
        self._ready_entries = ready
        self._ready_ledger_keys = ledger_keys
        self._tool_paths_by_run = tools
        try:
            self._rows = autocue_rows.build_rows(export_rows or [], items, library_dir)
        except Exception:  # ein fremdes Dokument darf den Dienst nicht anhalten
            self._rows = ()
        self._rows = self._rows_with_hints(self._rows)

    # ---- Korrekturen

    def _state_path(self) -> Path:
        return self._work_path() / UI_STATE_FILE

    def _read_ui_state(self) -> dict:
        try:
            data = json.loads(self._state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_ui_state(self, **fields: Any) -> None:
        """Felder in ui_state.json setzen (atomar); andere Felder bleiben."""
        data = self._read_ui_state()
        data["v"] = 1
        data.update(fields)
        path = self._state_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(_dumps(data), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass  # nur ein Cache

    def _load_seen(self) -> None:
        if self._seen_order is not None:
            return
        items = self._read_ui_state().get("seen_corrections")
        order = [str(x) for x in items] if isinstance(items, list) else []
        self._seen_order = order
        self._seen = set(order)

    def _save_seen(self) -> None:
        order = (self._seen_order or [])[-SEEN_CORRECTIONS_MAX:]
        self._seen_order = order
        self._seen = set(order) | self._seen
        # nur ein Cache — schlimmstenfalls erscheint eine Korrektur noch einmal
        self._write_ui_state(seen_corrections=order)

    # ---- Hinweise "last 32" und Raster

    def _hints(self) -> dict[str, dict]:
        """Schluessel -> {"run", "hints"} aus ui_state.json (einmal gelesen)."""
        if self._cue_hints is None:
            raw = self._read_ui_state().get(CUE_HINTS_KEY)
            found: dict[str, dict] = {}
            for key, value in (raw.items() if isinstance(raw, dict) else ()):
                if not isinstance(value, dict):
                    continue
                hints = autocue_rows.hints_of(value.get("hints"))
                if hints:
                    run = value.get("run")
                    found[str(key)] = {"run": run if isinstance(run, str) else "", "hints": hints}
            self._cue_hints = found
        return self._cue_hints

    def _save_hints(self) -> None:
        hints = self._hints()
        for key in list(hints)[:-CUE_HINTS_MAX] if len(hints) > CUE_HINTS_MAX else ():
            del hints[key]   # die aeltesten zuerst (Einfuege-Reihenfolge)
        # nur ein Cache — schlimmstenfalls fehlt ein Hinweis
        self._write_ui_state(**{CUE_HINTS_KEY: {
            key: {"run": value["run"], "hints": [list(h) for h in value["hints"]]}
            for key, value in hints.items()}})

    def _note_hints(self, written: list[dict], doc: dict | None, run_id: str) -> None:
        """Nach einem Setz-Lauf: Hinweise je geschriebener Datei merken (eine
        neu geschriebene Datei ohne Hinweis verliert ihren alten) und EINE
        Logzeile mit der Zahl der Tracks. Ob das Modell "last 32" kennt, sagt
        das model-Objekt des vorschlag-Dokuments, sonst das des letzten Status."""
        model = (doc or {}).get("model")
        if isinstance(model, dict) and "version" in model:
            version, named = model.get("version"), model.get("named")
        else:
            version, named = self._snap.model_version, self._snap.model_named
        hints = self._hints()
        changed = False
        last32 = grid = 0
        for item in written:
            if not isinstance(item.get("path"), str):
                continue   # Vertragsbruch: ohne Pfad keine Zuordnung
            key = _key(item["path"])
            found = autocue_rows.proposal_hints(item, model_version=version, model_named=named)
            kinds = {h[0] for h in found}
            last32 += bool(kinds & {autocue_rows.HINT_NO_LAST32, autocue_rows.HINT_LAST32_UNSURE})
            grid += autocue_rows.HINT_GRID in kinds
            if found:
                hints.pop(key, None)   # ans Ende: juengster zuletzt
                hints[key] = {"run": run_id, "hints": found}
                changed = True
            elif key in hints:
                del hints[key]
                changed = True
        if changed:
            self._save_hints()
        self._log_hints(last32, grid)

    def _log_hints(self, last32: int, grid: int) -> None:
        parts = []
        if last32 == 1:
            parts.append(t("1 Track ohne sicheres »last 32«"))
        elif last32:
            parts.append(t("{n} Tracks ohne sicheres »last 32«").format(n=last32))
        if grid == 1:
            parts.append(t("1 Track, dessen Raster nicht zum Audio passt"))
        elif grid:
            parts.append(t("{n} Tracks, deren Raster nicht zum Audio passt").format(n=grid))
        if parts:
            self._emit_log(t("Auto-Cue-Hinweise: {parts} – in Serato prüfen (Spalte „Hinweis“).").format(
                parts=", ".join(parts)))

    def _rows_with_hints(self, rows: tuple) -> tuple:
        """Hinweise an die Zeilen eines Status haengen. Ein Hinweis gilt nur,
        solange autocue die Auto-Cues der Datei aus DEMSELBEN Lauf
        "unveraendert" nennt: sonst (korrigiert, zurueckgenommen, kein
        tool-Objekt mehr, Auto-Cues eines anderen Laufs am selben Pfad, ...)
        wird er geloescht. Zeilen ohne Urteil (ungeprueft), Tracks, die der
        Status nicht nennt, und die voruebergehenden HINT_KEEP_TOOL_STATUSES
        behalten ihn (gezeigt wird er dort nicht)."""
        hints = self._hints()
        if not hints:
            return rows

        def stale(row) -> bool:
            run = hints[row.key]["run"]
            if run and row.tool_run and row.tool_run != run:
                return True
            return (row.state != autocue_rows.STATE_NOT_CHECKED and row.tool_status != "unveraendert"
                    and row.tool_status not in HINT_KEEP_TOOL_STATUSES)

        gone = [row.key for row in rows if row.key in hints and stale(row)]
        for key in gone:
            del hints[key]
        if gone:
            self._save_hints()
        return autocue_rows.attach_hints(rows, {key: value["hints"] for key, value in hints.items()})

    def _drop_hints_of_run(self, run_id: str) -> None:
        """Ein Lauf ist zurueckgenommen: seine Hinweise gelten nicht mehr."""
        hints = self._hints()
        gone = [key for key, value in hints.items() if value["run"] == run_id]
        for key in gone:
            del hints[key]
        if gone:
            self._save_hints()

    # ---- Bau merken (Neustart bei Auto-Cue aus)

    def _build_watched(self) -> bool:
        if self._build_watch is None:
            self._build_watch = self._read_ui_state().get(BUILD_WATCH_KEY) is True
        return self._build_watch

    def _note_build_watch(self, wanted: bool | None = None) -> None:
        """Merken, ob ein Bau laeuft bzw. ein gebautes Modell noch nicht
        eingeschaltet ist: nur dann fragt der Dienst
        nach einem Neustart bei Auto-Cue aus einmal lernstand ab. Geschrieben
        wird nur bei einer Aenderung."""
        if wanted is None:
            wanted = view.building(self._snap) or view.pending_model(self._snap) is not None
        if wanted != self._build_watched():
            self._build_watch = wanted
            self._write_ui_state(**{BUILD_WATCH_KEY: wanted})

    def _log_corrections(self, doc: dict) -> None:
        """Neue Korrekturen von dir (status --durchgang) einmal ins Log."""
        durchgang = doc.get("durchgang")
        found = durchgang.get("new_corrections") if isinstance(durchgang, dict) else None
        if not isinstance(found, list) or not found:
            return
        self._load_seen()
        fresh = []
        for item in found:
            if not isinstance(item, dict) or item.get("status") not in view.USER_CORRECTIONS:
                continue
            marker = "|".join((_key(item.get("path")), str(item.get("status")),
                               str(item.get("detected_at") or "")))
            if marker in self._seen:
                continue
            self._seen.add(marker)
            self._seen_order.append(marker)
            fresh.append(item)
        if not fresh:
            return
        if len(fresh) == 1:
            self._emit_log(t("1 Track mit Auto-Cues hast du in Serato geändert."))
        else:
            self._emit_log(t("{n} Tracks mit Auto-Cues hast du in Serato geändert.").format(n=len(fresh)))
        for item in fresh:
            changes = item.get("changes") if isinstance(item.get("changes"), dict) else {}
            self._emit_log(t("  {name}: von dir geändert ({moved} verschoben, {added} neu, {removed} gelöscht)").format(
                name=_name(item.get("path")), moved=_count(changes.get("moved")),
                added=_count(changes.get("added")), removed=_count(changes.get("deleted"))))
        self._save_seen()

    # ---- Setzen

    def _maybe_auto_write(self) -> None:
        """Nach einem Status bzw. wenn Serato als geschlossen erkannt ist:
        automatisch setzen, wenn alles passt (nur mit autocue_auto_write)."""
        snap = self._snap
        if (self._stopped or not self._active or not snap.auto_write or not snap.available
                or snap.error is not None or snap.busy or not snap.has_status):
            return
        # Nur exportierte Tracks zaehlen (Tracks allein aus dem Ledger: per Klick).
        ready = min(_count(snap.ready), len(self._auto_ready()))
        if not ready:
            return
        if ready > self.CAP:
            if self._logged_cap != ready:
                self._logged_cap = ready
                self._emit_log(t("Auto-Cue: {n} Tracks bereit – mehr als {max} auf einmal, bitte per Klick setzen.").format(
                    n=ready, max=self.CAP))
            return
        if self._serato is _UNSET:
            return  # die erste Serato-Pruefung kommt gleich (_on_serato)
        if self._grace_timer.isActive():
            return  # Serato eben geschlossen: nach der Gnadenfrist Status, dann hier erneut
        if not self._serato_closed() or snap.serato_running is True:
            if not self._serato_wait_logged:
                self._serato_wait_logged = True
                if self._serato is None and snap.serato_running is not True:
                    self._emit_log(view.serato_unknown_text(auto=True))
                else:
                    self._emit_log(t("Serato ist offen – die Cues kommen, sobald Serato geschlossen ist."))
            return
        if not snap.model_available:
            return
        if isinstance(snap.learning, dict) and snap.learning.get("state") == "laeuft":
            return
        if not self._auto_pending():
            return
        if self._want_write is None:
            self._want_write = "auto"
        self._pump()

    def _give_up_auto_batch(self) -> None:
        """Ein automatischer Setz-Lauf ist als Ganzes gescheitert (Absturz,
        Schreibsperre belegt, Modell nicht ladbar, ...): seine Tracks in dieser
        Sitzung nicht noch einmal automatisch — sonst liefe Setzen -> Status ->
        Setzen im Kreis (der Status danach gelingt ja). Per Klick jederzeit,
        automatisch wieder nach einem neuen Export des Tracks (note_export).
        Serato-Abbrueche und Abbrueche zaehlen nicht: dort setzt das naechste
        Schliessen von Serato bzw. der naechste Start wieder an."""
        self._auto_attempted.update(self._write_batch)

    def _serato_refused(self, names, text: str, *, auto: bool = False) -> None:
        """Die frische Pruefung im Worker fand Serato (oder keine Antwort:
        names None — dann der eigene Text "kann nicht prüfen", denn Serato
        schliessen hilft da nicht)."""
        self._serato = names
        self._set_snapshot(replace(self._snap, writing=None, undoing=None,
                                   serato_running=None if names is None else True))
        self._emit_log(view.serato_unknown_text(auto=auto) if names is None else text)

    def _cancelled_before_start(self, payload: dict, *, auto: bool = False) -> bool:
        """Stop, waehrend der Worker noch Serato pruefte: autocue lief gar
        nicht erst (refused "abgebrochen") — kein Serato-Text, nur angehalten."""
        if payload.get("refused") != "abgebrochen" or not self._user_cancel:
            return False
        if auto:
            self._give_up_auto_batch()
        self._set_snapshot(replace(self._snap, writing=None, undoing=None))
        self._emit_log(t("Auto-Cue angehalten."))
        return True

    def _provisional_runs(self, snap: view.Snapshot, run: dict) -> tuple:
        """Snapshot.runs mit dem eben geschriebenen Lauf vorn (bis der Status
        danach die Laeufe aus autocues Ledger bringt). Immer ein neues Tupel."""
        rest = tuple(r for r in (snap.runs or ()) if not (isinstance(r, dict) and r.get("run") == run["run"]))
        return (dict(run),) + rest

    def _on_write_result(self, payload: dict) -> None:
        kind = self._job_kind or "auto"
        serato_text = (t("Serato läuft – zum Setzen der Cues erst Serato schließen.") if kind == "click"
                       else t("Serato ist offen – die Cues kommen, sobald Serato geschlossen ist."))
        if self._cancelled_before_start(payload, auto=kind == "auto"):
            return
        if payload.get("refused"):
            self._serato_wait_logged = kind != "click"
            self._serato_refused(payload.get("serato"), serato_text, auto=kind != "click")
            return
        result = self._result_obj(payload)
        doc = result.data if isinstance(result.data, dict) else None
        files = [f for f in ((doc or {}).get("files") or []) if isinstance(f, dict)]
        written = [f for f in files if f.get("status") == "geschrieben"]
        for item in files:
            if item.get("status") in _ATTEMPTED and item.get("path"):
                self._auto_attempted.add(_key(item["path"]))
        snap = self._without_finished(replace(self._snap, writing=None), files)
        run_id = doc.get("run") if doc is not None and isinstance(doc.get("run"), str) else None
        undo = doc.get("undo") if doc is not None else None
        if not run_id and isinstance(undo, dict) and isinstance(undo.get("run"), str):
            run_id = undo["run"]
        if run_id and written:
            self._run_paths[run_id] = [str(f["path"]) for f in written]
            run = {"run": run_id, "finished_at": doc.get("time"), "origin": _bridge_mod.ORIGIN,
                   "written": len(written), "undoable": len(written)}
            snap = replace(snap, last_run=run, runs=self._provisional_runs(snap, run))
        if written:
            if len(written) == 1:
                self._emit_log(t("1 Track hat Cues bekommen."))
            else:
                self._emit_log(t("{n} Tracks haben Cues bekommen.").format(n=len(written)))
        for item in files:
            status = item.get("status")
            name = _name(item.get("path"))
            if status == "geschrieben":
                cues = item.get("cues")
                k = len(cues) if isinstance(cues, list) else 0
                if k == 1:
                    self._emit_log(t("  {name}: 1 Cue gesetzt").format(name=name))
                else:
                    self._emit_log(t("  {name}: {k} Cues gesetzt").format(name=name, k=k))
            elif status == "kein_vorschlag":
                self._emit_log(t("  {name}: kein Vorschlag").format(name=name))
            elif status == "fehler":
                # autocues Fehlertext: bekannte uebersetzt; ein unbekannter
                # im Englischen als "write failed (<autocues Text>)".
                self._emit_log(t("  {name}: nicht geschrieben – {msg}").format(
                    name=name, msg=autocue_rows.error_text(
                        item.get("message"), t("Fehler"), t("Schreiben fehlgeschlagen"))), "alert")
            elif status == "nicht_geschrieben":
                # Vertrag: der Lauf hielt vor diesem Track an (Stop, Serato,
                # --max erreicht) — das sagt der Status selbst; autocues
                # deutsches "nicht bearbeitet: ..." braucht es dafuer nicht.
                self._emit_log(t("  {name}: nicht geschrieben – der Lauf endete vorher").format(name=name))
        if written:
            self._note_hints(written, doc, run_id or "")
        # "abgebrochen"/"stopdatei" ohne Abbruch von hier = interner autocue-Fehler.
        reason = view.job_reason(result)
        if (kind == "auto" and not (reason == _bridge_mod.OK and doc is not None)
                and reason not in view.CANCEL_REASONS and reason != view.SERATO_REASON):
            self._give_up_auto_batch()
        user_cancel = self._user_cancel and reason in view.CANCEL_REASONS
        if user_cancel and kind == "auto":
            # Von dir angehalten: nicht gleich nach dem naechsten Status wieder.
            self._give_up_auto_batch()
        failed_tracks = any(f.get("status") == "fehler" for f in files)
        snap = self._apply_job_reason(snap, reason, result.error, doc, failed_tracks, serato_text)
        self._set_snapshot(snap)
        if user_cancel:
            self._emit_log(t("Auto-Cue angehalten."))
        elif doc is None and reason in view.CANCEL_REASONS:
            return
        self._want_status = self._want_status or "nach_schreiben"

    def _without_finished(self, snap: view.Snapshot, files: list[dict]) -> view.Snapshot:
        """Bis der Status nach dem Lauf da ist: was autocue eben geschrieben
        (oder als "kein Vorschlag" abgehakt) hat, ist nicht mehr bereit — die
        Leiste bietet diese Tracks sonst ein, zwei Sekunden lang noch einmal
        an. Gescheiterte und nicht mehr drangekommene Tracks bleiben bereit."""
        done = {_key(f["path"]) for f in files
                if f.get("path") and f.get("status") not in ("fehler", "nicht_geschrieben")}
        if not done:
            return snap
        before = len(self._ready_entries)
        self._ready_entries = [e for e in self._ready_entries if _key(e.get("path")) not in done]
        gone = before - len(self._ready_entries)
        return replace(snap, ready=max(0, _count(snap.ready) - gone)) if gone else snap

    def _apply_job_reason(self, snap: view.Snapshot, reason: str, error: str | None,
                          doc: dict | None, failed_tracks: bool, serato_text: str) -> view.Snapshot:
        """Grund eines Setz-/Entfernen-Laufs in Snapshot + Log uebernehmen."""
        if reason == _bridge_mod.OK and doc is not None:
            self._logged_error = None
            return replace(snap, reason=_bridge_mod.OK, error=None)
        if reason in view.CANCEL_REASONS:
            return snap
        snap = view.snapshot_failed(snap, reason, error)
        if reason == view.SERATO_REASON:
            self._serato = None  # bis der Waechter Serato wieder als zu sieht
            self._emit_log(serato_text)
        elif not snap.available:
            self._log_unavailable(snap)
        elif reason == view.NO_MODEL_REASON:
            self._emit_log(t("Auto-Cue nicht verfügbar: {reason}").format(
                reason=view.reason_text(view.NO_MODEL_REASON)), "alert")
        elif doc is None or not failed_tracks:
            self._log_error(reason, error, doc)
        return snap

    # ---- Entfernen

    def _on_undo_result(self, payload: dict) -> None:
        serato_text = t("Serato läuft – zum Zurücknehmen der Auto-Cues erst Serato schließen.")
        if self._cancelled_before_start(payload):
            return
        if payload.get("refused"):
            self._serato_refused(payload.get("serato"), serato_text)
            return
        result = self._result_obj(payload)
        doc = result.data if isinstance(result.data, dict) else None
        files = [f for f in ((doc or {}).get("files") or []) if isinstance(f, dict)]
        back = [f for f in files if f.get("result") in ("cues_zurueck", "identisch")]
        kept = [f for f in files if f.get("result") == "von_dir_geaendert"]
        if back:
            if len(back) == 1:
                self._emit_log(t("1 Track: Auto-Cues zurückgenommen."))
            else:
                self._emit_log(t("{n} Tracks: Auto-Cues zurückgenommen.").format(n=len(back)))
        if kept:
            if len(kept) == 1:
                self._emit_log(t("1 Track hast du in Serato schon geändert – bleibt so."))
            else:
                self._emit_log(t("{n} Tracks hast du in Serato schon geändert – bleiben so.").format(n=len(kept)))
        failed = [f for f in files if f.get("result") == "fehler"]
        for item in failed:
            self._emit_log(t("  {name}: nicht zurückgenommen – {msg}").format(
                name=_name(item.get("path")), msg=autocue_rows.error_text(item.get("message"), t("Fehler"))), "alert")
        snap = replace(self._snap, undoing=None)
        reason = view.job_reason(result)
        if reason == _bridge_mod.OK and doc is not None and self._undo_run:
            # Bis der Status danach da ist: dieser Lauf ist zurueckgenommen —
            # kein zweites Zuruecknehmen desselben Laufs (Menue und Knopf).
            run = snap.last_run
            if isinstance(run, dict) and run.get("run") == self._undo_run:
                snap = replace(snap, last_run=dict(run, undoable=0))
            snap = replace(snap, runs=tuple(
                dict(r, undoable=0) if isinstance(r, dict) and r.get("run") == self._undo_run else r
                for r in (snap.runs or ())))
        if reason == _bridge_mod.OK and doc is not None and self._undo_run:
            self._drop_hints_of_run(self._undo_run)
        user_cancel = self._user_cancel and reason in view.CANCEL_REASONS
        snap = self._apply_job_reason(snap, reason, result.error, doc, bool(failed), serato_text)
        self._set_snapshot(snap)
        if user_cancel:
            self._emit_log(t("Auto-Cue angehalten."))
        elif doc is None and reason in view.CANCEL_REASONS:
            return
        self._want_status = self._want_status or "nach_entfernen"

    # ---- Lernen

    def _learning(self) -> dict:
        learning = self._snap.learning
        return learning if isinstance(learning, dict) else {}

    def _after_learning_update(self, seen: bool = True) -> None:
        """Lern-Zyklus verfolgen: solange "laeuft", lernstand alle
        LEARN_POLL_MS; ist ein Lauf vorbei, darf wieder gestartet werden.
        seen False: "laeuft" stammt aus der eigenen Annahme nach dem Start
        (zaehlt nicht als von autocue gemeldeter Lauf)."""
        if seen:
            self._note_build_watch()
        state = self._learning().get("state")
        if state == "laeuft":
            if seen:
                self._learn_seen_running = True
            if not self._stopped and (self._active or self._tracking()):
                interval = self.LEARN_POLL_DIALOG_MS if self._setup_open else self.LEARN_POLL_MS
                if not self._learn_timer.isActive() or self._learn_timer.interval() != interval:
                    self._learn_timer.start(interval)
            return
        self._learn_timer.stop()
        self._train_tracked = False
        if self._learn_seen_running:
            self._learn_seen_running = False
            self._learn_launched = False

    def _maybe_auto_learn(self) -> None:
        snap = self._snap
        learning = self._learning()
        if self._stopped or not self._active or not snap.auto_learn or learning.get("due") is not True:
            return
        if learning.get("state") in (None, view.NOT_AVAILABLE, "laeuft"):
            return
        if self._learn_launched or not self._serato_closed() or snap.busy or self._grace_timer.isActive():
            return
        declined = self._learn_declined_at
        if declined is not None and self._clock_s() - declined < self.LEARN_RETRY_S:
            return  # autocue hat eben abgelehnt (nicht faellig, GPU belegt, ...)
        if self._want_learn is None:
            self._want_learn = "auto"
        self._pump()

    def _on_learn_poll(self) -> None:
        if self._stopped or not (self._active or self._tracking()):
            return
        self._want_lernstand = True
        self._pump()

    def _on_lernstand_result(self, payload: dict) -> None:
        result = self._result_obj(payload)
        at_start, self._lernstand_at_start = self._lernstand_at_start, False
        if result.reason == _bridge_mod.NICHT_VERFUEGBAR or not isinstance(result.data, dict):
            # autocue kennt lernstand (noch) nicht: der Status liefert den Zustand mit.
            if at_start:
                self._forget_failed_build_watch(result)
            self._want_status = self._want_status or "lernen"
            return
        # Das Dokument, nicht das Ergebnis-Objekt: learning_of kennt nur
        # BridgeResult und Mappings — mit dem SimpleNamespace aus _result_obj
        # blieb jede lernstand-Antwort bisher folgenlos (gefunden 04.12.2026).
        # features/setup des Umschlags dazu: bei Auto-Cue aus ist lernstand
        # das einzige Dokument, aus dem der Einrichtungs-Dialog erfaehrt, ob
        # dieses autocue Modelle bauen kann.
        snap = view.snapshot_with_setup(self._snap, result.data)
        self._set_snapshot(view.snapshot_with_learning(snap, result.data))
        if self._learning().get("state") == "laeuft":
            # Ein von autocue gemeldeter Lauf (z.B. nach einem Neustart der
            # App) wird verfolgt wie nach "train" — auch bei Auto-Cue aus.
            self._train_tracked = True
            self._after_learning_update()
            return
        self._after_learning_update()
        self._want_status = self._want_status or "lernen"

    def _forget_failed_build_watch(self, result: Any) -> None:
        """Kommt das beim Start gemerkte lernstand (build_watch, Auto-Cue
        aus) ohne Dokument zurueck — sonst fragte JEDER Start erneut und
        scheiterte erneut —, gilt die Regel: die
        Marke faellt weg, EINE Logzeile sagt, wo der Stand zu sehen ist (der
        Einrichtungsdialog fragt selbst nach). Ein Abbruch (App schliesst)
        und Auto-Cue an (dann liefert der Status den Stand) zaehlen nicht.
        Nur fuer DIESES lernstand nach start(): eine
        gescheiterte Abfrage waehrend eines verfolgten Baus (Dialog offen
        oder eigenes "train") beendet die Verfolgung nicht — der Takt fragt
        weiter.
        Dasselbe gilt, wenn der Dialog
        offen ist, WAEHREND dieses Start-lernstand scheitert, oder der Bau in
        dieser Sitzung selbst gestartet wurde — dann laeuft der Takt, die
        Marke bleibt, keine Logzeile; ohne eigenen Bau gilt die Regel erneut
        fuer die naechste gescheiterte Abfrage (nach dem Schliessen des
        Dialogs: Marke weg wie oben).
        Kennt dieses autocue lernstand gar
        nicht (nicht_verfuegbar), geht keine Abfrage je gut - dann haelt der
        offene Dialog nur die Marke und startet KEINEN Takt (sonst ein Prozess
        alle LEARN_POLL_DIALOG_MS, solange er offen ist)."""
        if self._active or getattr(result, "cancelled", False) or not self._build_watched():
            return
        if self._setup_open or self._own_build:
            self._lernstand_at_start = not self._own_build
            if getattr(result, "reason", None) == _bridge_mod.NICHT_VERFUEGBAR:
                return
            if not self._stopped and self._tracking():
                interval = self.LEARN_POLL_DIALOG_MS if self._setup_open else self.LEARN_POLL_MS
                if not self._learn_timer.isActive() or self._learn_timer.interval() != interval:
                    self._learn_timer.start(interval)
            return
        self._train_tracked = False
        self._learn_timer.stop()
        self._note_build_watch(False)
        self._emit_log(t("Auto-Cue: der Stand des Modellbaus ließ sich nicht abfragen – „Auto-Cue einrichten …“ "
                         "zeigt ihn."))

    def _on_learn_result(self, payload: dict) -> None:
        """Antwort auf "lernen --auto" (kehrt sofort zurueck, Vertrag). Nur
        ok heisst "lernt jetzt" (laeuft_schon: lernte schon). Lehnt autocue ab
        (nicht_faellig, gpu_belegt, serato_laeuft, ...) oder kennt den Befehl
        nicht (nicht_verfuegbar), bleibt sein gemeldeter Zustand stehen und
        der Dienst versucht es automatisch erst nach LEARN_RETRY_S wieder —
        per Klick jederzeit (dann mit einer Logzeile zum Grund)."""
        click = self._job_kind == "click"
        if payload.get("refused"):
            if click:
                self._serato_refused(payload.get("serato"), t("Serato läuft – zum Lernen erst Serato schließen."))
            else:
                self._serato = payload.get("serato")
            return
        result = self._result_obj(payload)
        reason = view.job_reason(result)
        doc = result.data if isinstance(result.data, dict) else None
        if doc is not None and reason in (_bridge_mod.OK, "laeuft_schon"):
            self._learn_launched = True
            self._learn_declined_at = None
            if reason == _bridge_mod.OK:
                self._emit_log(t("Lernen gestartet – läuft im Hintergrund (ca. 1 Stunde)."))
            elif click:
                self._emit_log(t("autocue lernt schon im Hintergrund."))
            learning = dict(self._learning())
            reported = _bridge_mod.learning_of(doc)
            if reported.get("state") not in (None, view.NOT_AVAILABLE):
                learning.update(reported)
            learning.update(state="laeuft", due=False)
            pid = doc.get("pid")
            if isinstance(pid, int) and not isinstance(pid, bool):
                learning["pid"] = pid
            self._set_snapshot(replace(self._snap, learning=learning))
            # Nur der Timer (lernstand), kein "laeuft gesehen": das muss
            # autocue selbst melden, sonst startete ein abweichender Status
            # ("bereit", faellig) das Lernen gleich noch einmal.
            self._after_learning_update(seen=False)
            return
        self._learn_declined_at = self._clock_s()
        if reason == _bridge_mod.NICHT_VERFUEGBAR:
            return  # autocue kennt "lernen" noch nicht — still
        if reason == view.SERATO_REASON:
            if click:
                self._emit_log(t("Serato läuft – zum Lernen erst Serato schließen."))
            return
        if reason == "nicht_faellig":
            if click:
                self._emit_log(t("Lernen ist noch nicht fällig – zu wenige neue Beispiele."))
            return
        if reason == "gpu_belegt":
            if click:
                self._emit_log(t("Lernen später – die Grafikkarte ist gerade belegt."))
            return
        self._log_error(reason, result.error, doc)

    # ---- Einrichtung

    def _on_setup_result(self, payload: dict) -> None:
        """Ergebnis eines Auftrags der Einrichtung: an den Dialog
        (setup_result); das Modul erfaehrt nur features/setup/learning —
        nie snapshot_failed (sonst zeigte es "autocue-Version passt nicht")."""
        action = str(payload.get("action") or self._job_action)
        result = self._result_obj(payload)
        doc = result.data if isinstance(result.data, dict) else None
        out = {"action": action, "result": dict(payload.get("result") or {}), "unavailable": None,
               "error": None}
        if doc is None and result.reason == _bridge_mod.NICHT_VERFUEGBAR:
            found = autocue_setup.explain_unavailable(action, self._snap.features, result.tail)
            out["unavailable"] = {"kind": found.kind, "text": found.text, "detail": found.detail}
        reason = view.job_reason(result)
        snap = view.snapshot_with_setup(self._snap, doc) if doc is not None else self._snap
        started = action == "train" and doc is not None and reason in (_bridge_mod.OK, _bridge_mod.LAEUFT_SCHON)
        if started:
            learning = dict(self._learning())
            reported = _bridge_mod.learning_of(doc)
            if reported.get("state") not in (None, view.NOT_AVAILABLE):
                learning = dict(reported)
            learning["state"] = "laeuft"
            for key in ("run", "pid"):
                if doc.get(key) is not None:
                    learning[key] = doc[key]
            snap = replace(snap, learning=learning)
            self._train_tracked = True
            self._own_build = True  # _forget_failed_build_watch: die Verfolgung bleibt (N1)
            if reason == _bridge_mod.OK:
                self._emit_log(t("Modell wird gebaut – läuft im Hintergrund."))
        elif doc is not None and "learning" in doc:
            found_learning = _bridge_mod.learning_of(doc)
            if found_learning.get("state") not in (None, view.NOT_AVAILABLE):
                snap = replace(snap, learning=found_learning)
        self._set_snapshot(snap)
        if started:
            self._note_build_watch(True)
            self._after_learning_update(seen=False)
        if doc is not None and reason == _bridge_mod.OK:
            if action in ("setup_apply", "model_use") and self._active:
                self._want_status = self._want_status or "einrichtung"
            elif action == "train_cancel":
                self._want_lernstand = True
        self.setup_result.emit(action, out)
