"""Auto-Cue: reines Ansichtsmodell der Statuszeile und des Moduls Auto-Cue (11/2026).

Snapshot (der Zustand, den AutoCueService sammelt) -> StripView (Text, bis
zu zwei Knoepfe, Ton) -> PageView (das Modul Auto-Cue: Statuszeile im Hero,
Chips, Knoepfe, leere Ansicht; siehe page_view unten). Keine Widgets, kein
Prozess, keine Datei: nur core.i18n.t (beim App-Start ohnehin geladen) und
die Konstanten von core.autocue_bridge (Standardbibliothek). Die Oberflaeche
ruft strip_view / page_view erst beim Zeichnen auf — nach einem Sprachwechsel
stimmt der Text deshalb sofort. Die Zeilen der Tabelle baut
core.autocue_rows.

strip_view ist die EINE Regel-Maschine fuer den Satz der Statuszeile (im
Hero des Moduls) und den Lern-Knopf; page_view setzt Chips und
Knopf-Zustaende darauf.

Haupttext, Regeln von oben nach unten, die erste passende gewinnt:
 1. Auto-Cue aus, Test-Schalter                     -> Leiste unsichtbar
 2. nicht verfuegbar (Ordner, Python, autocue zu alt, Rechner nicht freigegeben
    bzw. beim mitgelieferten autocue "noch nicht eingerichtet")
                                                     -> "Auto-Cue nicht verfügbar: ..." + Erneut prüfen
 3. setzt gerade Cues {current}/{total}               (keine Knoepfe)
 4. entfernt gerade Cues {current}/{total}            (keine Knoepfe)
 5. der letzte Auftrag ist gescheitert               -> Sperre belegt bzw. "Details im Log" + Erneut prüfen
 6. noch kein Status                                 -> "Auto-Cue prüft …"
 6b. Library von autocue (setup.library_root) passt nicht zu library_dir -> Hinweis
 7. kein Modell                                      -> "nicht verfügbar: kein Modell gefunden", Setzen gesperrt
    (kann autocue Modelle bauen: "noch kein Modell" bzw. "neues Modell gebaut – noch nicht aktiv")
 8. Serato laeuft (unbekannt zaehlt als laeuft, mit eigenem Text) und Tracks bereit
 9. mehr bereit als die Obergrenze (nur bei automatischem Setzen) -> per Klick
10. Tracks bereit                                    -> per Klick: "Cues jetzt setzen"
11. Tracks warten auf die Serato-Analyse
12. letzter MusicAutomate-Lauf in den letzten 7 Tagen
13. nichts zu tun
Faellt waehrend 2 oder 5 eine neue Pruefung (checking), steht "Auto-Cue
prüft …" da — so sieht man, dass "Erneut prüfen" wirkt.

Dahinter, nach " · ", hoechstens EIN Zusatz (erste passende): neue
Korrekturen von dir (aus dem Korrektur-Durchgang, 24 h lang), dann der
Lernzustand — der fehlt ganz, solange learning.state "nicht_verfuegbar" ist
oder fehlt (autocue kennt lernstand/lernen noch nicht). Kein Zusatz bei 2, 5
und 6 (die Meldung steht allein).

Knoepfe: primaer Setzen, Lernen ("Jetzt lernen", faellig und automatisches
Lernen aus) oder Erneut prüfen; sekundaer "Auto-Cues vom {date} entfernen",
wenn der letzte MusicAutomate-Lauf noch zuruecknehmbare Tracks hat. Waehrend
Serato laeuft (oder unbekannt ist) sind Setzen, Lernen und Entfernen gesperrt.

Snapshot.reason ist der Grund, warum Auto-Cue nicht verfuegbar ist bzw. warum
der letzte Auftrag scheiterte (Gruende der Bruecke und des Vertrags), sonst
"ok" oder "". Snapshot.error ist das technische Detail dazu (nicht
uebersetzt, nur fuers Log); ein Fehler zaehlt nur, wenn error nicht None ist.

page_view (Modul Auto-Cue):
* Leere Ansicht statt Tabelle (empty_text): Auto-Cue aus (bzw. noch nicht
  eingerichtet), Dienst noch nicht gestartet, nicht verfuegbar (Ordner, Python, Version,
  Rechner nicht freigegeben — dann bleibt "Prüfen" bedienbar). Sonst die
  Tabelle; Chips und Knoepfe gibt es nur mit Tabelle.
* Statuszeile = strip_view(s).text mit dessen Ton.
* Chips, feste Reihenfolge: Serato, Modell, Lernen, Geprüft.
* Knoepfe: Prüfen (gesperrt, solange eine Pruefung laeuft), Cues setzen
  (verfuegbar, Status da, nichts in Arbeit, kein Fehler, Modell da, Serato
  sicher zu, mindestens ein bereiter Track — in der Auswahl, sonst
  ueberhaupt), Zurücknehmen (ein Lauf mit zuruecknehmbaren Tracks, Serato
  zu, nichts in Arbeit), Stop (nur waehrend Setzen/Zuruecknehmen), Jetzt
  lernen (Regel wie in strip_view; None = unsichtbar). Ein gesperrter Knopf
  nennt im Tooltip den Grund.
* Einstieg in die Einrichtung (setup, setup_step; 04.12.2026):
  "Auto-Cue einrichten …" bei Auto-Cue aus und bei einem nicht eingerichteten
  Rechner, "Modell verwenden …" (Schritt "result") fuer ein gebautes, noch
  nicht aktives Modell, "Modell bauen …" (Schritt "build") ohne Modell,
  "Auto-Cue einrichten …" (Schritt "library") bei abweichender Library. Kein
  Einstieg fuer ein bekanntes ALTES autocue (Dokument ohne "features").

Neues Schema (mitgeliefertes autocue, Vertrag 5): learning.auto ist ein bool
bzw. learning.last traegt "activated". Dann gibt es ohne automatisches Lernen
keinen Zaehler, einen Phasen-Text beim Bauen und eigene Texte je Ergebnis;
ohne diese Felder (altes autocue) bleibt jede Anzeige wie bisher.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Mapping

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as setup_rules
from musicautomate.core.i18n import get_language, t

CAP = bridge.MAX_AUTO_TRACKS
RECENT_RUN_DAYS = 7
LEARNING_RESULT_DAYS = 7
CORRECTIONS_SHOW_HOURS = 24
DEFAULT_THRESHOLD = 100
SEPARATOR = " · "

ACTION_WRITE = "write"
ACTION_UNDO = "undo"
ACTION_LEARN = "learn"
ACTION_RETRY = "retry"  # auch "Prüfen" im Modul
ACTION_STOP = "stop"
ACTION_SETUP = "setup"  # oeffnet die Einrichtung (MainWindow.open_autocue_setup)

# Schritt, in dem die Einrichtung oeffnet ("" = Anfang).
SETUP_STEP_START = ""
SETUP_STEP_LIBRARY = "library"
SETUP_STEP_BUILD = "build"
SETUP_STEP_RESULT = "result"
NOT_SET_UP_REASON = bridge.MASCHINE_NICHT_FREIGEGEBEN

TONE_NORMAL = "normal"
TONE_BUSY = "busy"
TONE_WARN = "warn"
TONE_ERROR = "error"

NOT_AVAILABLE = bridge.NICHT_VERFUEGBAR
# Leiste unsichtbar (Auto-Cue aus). Ob ein Rechner schreiben darf, sagt
# autocue selbst (setup bzw. Exit 7) — keine Rechnersperre mehr.
HIDDEN_REASONS = frozenset({bridge.DEAKTIVIERT})
# "Auto-Cue nicht verfügbar: ..." — bleibt so, bis Einstellung oder autocue sich aendern.
UNAVAILABLE_REASONS = frozenset({
    bridge.ORDNER_FEHLT, bridge.KEIN_PYTHON, bridge.NICHT_VERFUEGBAR, bridge.VERSION,
    NOT_SET_UP_REASON, bridge.PAKETE_FEHLEN, bridge.BESITZER_FEHLT,
})
# Abbruch (App-Ende, Stoppdatei): kein Fehler fuer die Leiste — aber NUR,
# wenn MusicAutomate selbst abgebrochen hat (BridgeResult.cancelled). Sonst
# ist "abgebrochen" autocues Grund fuer einen internen Fehler (siehe
# autocue_bridge.CANCEL_REASONS) und wird als Fehler gezeigt (job_reason).
CANCEL_REASONS = bridge.CANCEL_REASONS
SERATO_REASON = "serato_laeuft"
NO_MODEL_REASON = "kein_modell"
LOCK_REASON = "sperre_belegt"
# Tool-Status (autocue/corrections.py), die DU in Serato ausgeloest hast —
# zurueckgenommen (Entfernen-Knopf), fehlt, audio_ersetzt, grid_geaendert sind
# keine Korrekturen von dir.
USER_CORRECTIONS = frozenset({"korrigiert", "eigene_cues", "entfernt"})


# --------------------------------------------------------------------------- Datentypen


@dataclass
class Snapshot:
    """Zustand von Auto-Cue fuer Statuszeile und Modul (Felder 1-18 zuerst,
    dahinter Ergaenzungen mit Standardwert — neue
    Felder immer ans Ende, Positions-Aufrufe bleiben gueltig)."""

    enabled: bool = False
    available: bool = False
    reason: str = ""
    checking: bool = False
    serato_running: bool | None = None  # None = unbekannt (zaehlt als laeuft)
    writing: tuple[int, int] | None = None  # (current, total) waehrend des Setzens
    undoing: tuple[int, int] | None = None  # (current, total) waehrend des Entfernens
    waiting: int = 0  # wartet_auf_serato
    ready: int = 0  # bereit
    not_mp3: int = 0  # exportiert, aber keine MP3 (aus der Exportliste)
    model_available: bool = True
    last_run: dict | None = None  # juengster runs-Eintrag mit origin "musicautomate"
    corrections_new: int = 0
    learning: dict = field(default_factory=lambda: dict(bridge.LEARNING_NOT_AVAILABLE))
    auto_write: bool = False
    auto_learn: bool = True
    error: str | None = None
    cap: int = CAP
    # Ergaenzungen:
    checked_at: str | None = None  # Zeit des letzten Status-Dokuments; None = noch kein Status
    autocue_dir: str = ""  # fuer "autocue-Ordner nicht gefunden ({path})"
    learn_threshold: int = DEFAULT_THRESHOLD  # Rueckfall, wenn learning.threshold fehlt
    corrections_at: str | None = None  # wann corrections_new gefunden wurde
    # Modul Auto-Cue (am Ende, damit die Positions-Reihenfolge oben bleibt):
    runs: tuple = ()  # alle runs-Eintraege des letzten Status-Dokuments, juengster zuerst
    model_version: str | None = None  # model.version des letzten Dokuments
    model_created: str | None = None  # model.created (Tooltip des Modell-Chips)
    # Mitgeliefertes autocue (04.12.2026), ebenfalls am Ende:
    features: tuple | None = None  # features des letzten Dokuments; None = keins, () = altes autocue
    setup: dict | None = None  # Umschlagfeld "setup" des letzten Dokuments (None = keins)
    library_dir: str = ""  # Library von MusicAutomate (Einstellung), fuer den Vergleich mit setup
    # Hinweis "last 32", ebenfalls am Ende: model.named des
    # letzten Dokuments; None = das Modell nennt keine Klassen (altes autocue)
    model_named: dict | None = None

    @property
    def has_status(self) -> bool:
        return self.checked_at is not None

    @property
    def busy(self) -> bool:
        """Setzt oder entfernt gerade Cues."""
        return self.writing is not None or self.undoing is not None


@dataclass(frozen=True)
class Button:
    action: str  # ACTION_WRITE | ACTION_UNDO | ACTION_LEARN | ACTION_RETRY
    label: str
    enabled: bool = True
    tooltip: str = ""


@dataclass(frozen=True)
class StripView:
    visible: bool
    text: str
    primary: Button | None = None
    secondary: Button | None = None
    tone: str = TONE_NORMAL  # TONE_NORMAL | TONE_BUSY | TONE_WARN | TONE_ERROR

    @property
    def buttons(self) -> list[Button]:
        return [b for b in (self.primary, self.secondary) if b is not None]


HIDDEN = StripView(False, "")


# --------------------------------------------------------------------------- Hilfen


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(0, int(value))


def _local(value: Any) -> datetime | None:
    """ISO-Zeit (str) oder datetime als naive lokale Zeit; None, wenn
    unlesbar. Zeiten mit Zeitzone (autocue schreibt UTC) werden in die
    lokale Zeit umgerechnet."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone().replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            # Zeit am Rand des Wertebereichs ("0001-01-01T00:00:00+14:00"):
            # astimezone() laeuft ueber — unlesbar statt Absturz beim Zeichnen.
            return None
    return dt


def local_time(value: Any) -> datetime | None:
    """ISO-Zeit (autocue schreibt UTC) bzw. datetime als naive lokale Zeit,
    None wenn unlesbar (fuer core.autocue_rows)."""
    return _local(value)


def run_time(run: Mapping[str, Any] | None) -> datetime | None:
    """Ende eines Laufs: finished_at, sonst aus der Lauf-ID (Sicherungsordner
    "JJJJMMTT-HHMMSS")."""
    if not isinstance(run, Mapping):
        return None
    found = _local(run.get("finished_at"))
    if found is not None:
        return found
    run_id = run.get("run")
    if isinstance(run_id, str) and len(run_id) >= 15:
        try:
            return datetime.strptime(run_id[:15], "%Y%m%d-%H%M%S")
        except ValueError:
            return None
    return None


def format_date(dt: datetime) -> str:
    """21.11.2026 (deutsch) bzw. 2026-11-21 (englisch)."""
    return dt.strftime("%Y-%m-%d" if get_language() == "en" else "%d.%m.%Y")


def format_time(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def _within(value: Any, now: datetime, span: timedelta, *, unknown: bool) -> bool:
    when = _local(value)
    if when is None:
        return unknown
    return now - when <= span


def reason_text(reason: str, autocue_dir: str = "") -> str:
    """Kurzer Grund fuer "Auto-Cue nicht verfügbar: {reason}" (auch fuers Log)."""
    if reason == bridge.ORDNER_FEHLT:
        # Leer (bzw. der alte Vorgabewert auf einem anderen Rechner) meint das
        # mitgelieferte autocue — ein leeres Feld ist kein Fehler mehr.
        if not autocue_dir or bridge.uses_bundled(autocue_dir):
            return t("mitgeliefertes autocue fehlt ({path})").format(path=bridge.BUNDLED_DIR)
        return t("autocue-Ordner nicht gefunden ({path})").format(path=autocue_dir)
    if reason == bridge.BESITZER_FEHLT:
        return t("Besitzerdatei fehlt – alter autocue-Ordner bleibt aus")
    if reason == bridge.KEIN_PYTHON:
        return t("kein Python für autocue gefunden")
    if reason == bridge.PAKETE_FEHLEN:
        return t("es fehlen Python-Pakete – unter „Auto-Cue einrichten …“ installieren")
    if reason in (bridge.NICHT_VERFUEGBAR, bridge.VERSION):
        return t("autocue-Version passt nicht – autocue aktualisieren")
    if reason == "maschine_nicht_freigegeben":
        return t("dieser Rechner ist für autocue nicht freigegeben")
    if reason == NO_MODEL_REASON:
        return t("kein Modell gefunden")
    return t("Fehler – Details im Log")


def serato_unknown_text(*, auto: bool) -> str:
    """Serato-Zustand unbekannt (Toolhelp und tasklist gescheitert): zaehlt
    als laeuft, aber "Serato schliessen" hilft nicht — eigener Text (auch
    fuers Log des Dienstes). auto: die Cues kommen von selbst, sobald die
    Pruefung wieder geht."""
    if auto:
        return t("Auto-Cue kann nicht prüfen, ob Serato läuft – Cues werden erst gesetzt, wenn das wieder geht.")
    return t("Auto-Cue kann nicht prüfen, ob Serato läuft – bitte später erneut.")


def _undo_explanation() -> str:
    return t("Tracks, die du in Serato schon geändert hast, bleiben so. Entfernte Auto-Cues werden nicht noch einmal vorgeschlagen.")


def _write_button(*, enabled: bool = True, tooltip: str | None = None) -> Button:
    if tooltip is None:
        tooltip = t("Setzt Cues in die Tracks, die eine Serato-Analyse und noch keine Cues haben.")
    return Button(ACTION_WRITE, t("Cues jetzt setzen"), enabled, tooltip)


def _retry_button() -> Button:
    return Button(ACTION_RETRY, t("Erneut prüfen"))


def _checking_text() -> str:
    return t("Auto-Cue prüft …")


def _progress_text(kind: str, progress: tuple[int, int] | None) -> str:
    current = total = 0
    if isinstance(progress, (tuple, list)) and len(progress) == 2:
        current, total = _int(progress[0]), _int(progress[1])
    if kind == ACTION_WRITE:
        if total:
            return t("Auto-Cue setzt Cues … {current}/{total}").format(current=current, total=total)
        return t("Auto-Cue setzt Cues …")
    # Dasselbe Wort wie Knopf, Menue und Rueckfrage ("Zurücknehmen"): "entfernt
    # Cues" klang, als gingen auch die eigenen Cues weg (Review 29.11.2026).
    if total:
        return t("Auto-Cue nimmt Auto-Cues zurück … {current}/{total}").format(current=current, total=total)
    return t("Auto-Cue nimmt Auto-Cues zurück …")


def _error_kind(s: Snapshot) -> str | None:
    """Wie ein Fehler des letzten Auftrags gezeigt wird: None (keiner oder ein
    Abbruch), "unavailable", "serato", "model", "lock", "error"."""
    if s.error is None or s.reason in CANCEL_REASONS:
        return None
    if s.reason in UNAVAILABLE_REASONS:
        return "unavailable"
    if s.reason == SERATO_REASON:
        return "serato"
    if s.reason == NO_MODEL_REASON:
        return "model"
    if s.reason == LOCK_REASON:
        return "lock"
    return "error"


# --------------------------------------------------------------------------- Lern-Zusatz


def _learning(s: Snapshot) -> Mapping:
    return s.learning if isinstance(s.learning, Mapping) else {}


def _last(learning: Mapping) -> Mapping | None:
    found = learning.get("last")
    return found if isinstance(found, Mapping) else None


def new_learning_schema(learning: Any) -> bool:
    """learning im Schema des mitgelieferten autocue (Vertrag 5): auto ist ein
    bool bzw. last traegt "activated". Sonst altes autocue (Anzeige wie bisher)."""
    if not isinstance(learning, Mapping):
        return False
    last = _last(learning)
    return isinstance(learning.get("auto"), bool) or (last is not None and "activated" in last)


def pending_model(s: Snapshot) -> str | None:
    """Version eines gebauten, noch NICHT eingeschalteten Modells (Vertrag
    4.2: autocue schaltet nie selbst ein) bzw. None. Verschwindet, sobald
    model.version die gebaute Version ist. activated ("war schon einmal
    eingeschaltet", Vertrag 5) zaehlt nur, solange ein Modell aktiv ist: ohne
    aktives Modell stellt "Modell verwenden" den Zeiger wieder her."""
    learning = _learning(s)
    last = _last(learning)
    if not new_learning_schema(learning) or last is None or last.get("result") != "uebernommen":
        return None
    version = last.get("version")
    if not isinstance(version, str) or not version or (last.get("activated") is True and s.model_version):
        return None
    return None if version == s.model_version else version


def building(s: Snapshot) -> bool:
    """Ein Bau des mitgelieferten autocue laeuft (neues Schema, state
    "laeuft"); beim alten autocue False (dessen Lernstufe ist kein Bau)."""
    learning = _learning(s)
    return new_learning_schema(learning) and learning.get("state") == "laeuft"


# Phasen eines Lernlaufs (Vertrag 5); unbekannte stehen roh da.
_PHASE_TEXTS = {
    "scan": "Tracks einlesen",
    "merkmale": "Merkmale berechnen",
    "training": "Modell trainieren",
    "bewertung": "Modell prüfen",
    "speichern": "Modell speichern",
}


def build_progress_text(learning: Mapping) -> str:
    """"Modell wird gebaut – Schritt n von m: Phase (done/total) – Geraet –
    detail"; phase_total kommt aus dem Dokument (nie fest eingetragen), der
    Geraete-Hinweis aus autocue_setup.device_note."""
    phase = learning.get("phase")
    n, total_phases = _int(learning.get("phase_n")), _int(learning.get("phase_total"))
    if not isinstance(phase, str) or not phase or not n or not total_phases:
        return t("Modell wird gebaut …")
    name = t(_PHASE_TEXTS[phase]) if phase in _PHASE_TEXTS else phase
    text = t("Modell wird gebaut – Schritt {n} von {total}: {phase}").format(
        n=n, total=total_phases, phase=name)
    done, total = learning.get("done"), learning.get("total")
    if isinstance(done, int) and isinstance(total, int) and not isinstance(done, bool) and total > 0:
        text += f" ({done}/{total})"
    # Geraet: "ohne Grafikkarte – nicht empfohlen" bzw. der
    # Hinweis zum Grafikspeicher — ein Hinweis, nie ein Fehler.
    note = setup_rules.device_note(learning)
    if note:
        text += " – " + note
    detail = learning.get("detail")
    if isinstance(detail, str) and detail.strip():
        text += " – " + detail.strip()
    return text


def _new_result_segment(s: Snapshot, learning: Mapping, last: Mapping) -> tuple[str, bool]:
    """Ergebnis des letzten Lernlaufs im neuen Schema (Vertrag 5)."""
    result = last.get("result")
    if result == "uebernommen":
        if pending_model(s) is not None:
            return t("Neues Modell gebaut – noch nicht aktiv"), False
        version = last.get("version")
        if isinstance(version, str) and version and s.model_version and s.model_version != version:
            # war schon aktiv, der Nutzer ist zu einem anderen Modell gewechselt
            # (activated = "schon einmal eingeschaltet", Vertrag 5; Stufe int2)
            return "", False
        tracks = _int(last.get("trained")) or _int(last.get("examples"))
        if tracks:
            return t("Neues Modell aktiv (aus {n} Tracks)").format(n=tracks), False
        return t("Neues Modell aktiv"), False
    if result in ("abgelehnt", "nicht_besser"):
        return t("Modell zu ungenau – mehr Tracks mit sauberen Cues sammeln und neu bauen"), False
    if result == "abgebrochen":
        return t("Modellbau abgebrochen"), False
    if result == "fehler":
        return _build_failure_text(learning, last), True
    return "", False


def _build_failure_text(learning: Mapping, last: Mapping | None) -> str:
    detail = learning.get("detail")
    if learning.get("state") == "fehler" and isinstance(detail, str) and detail.strip():
        # Lernzustand unlesbar (Vertrag 5): autocue nennt Datei und Grund in
        # detail, ein Log gibt es dann nicht (Zusammenbau 04.12.2026).
        return detail.strip()
    reason = last.get("reason") if last is not None else None
    if reason == "zu_wenig_beispiele":
        return t("Modellbau: zu wenige Tracks mit Cues auf dem Takt")
    if reason == "unterbrochen":
        return t("Modellbau unterbrochen – bitte neu starten")
    if reason == bridge.VORAUSSETZUNG_FEHLT:
        return t("Modellbau: Voraussetzungen fehlen – unter „Auto-Cue einrichten …“ prüfen")
    log = learning.get("log")
    if isinstance(log, str) and log.strip():
        return t("Modellbau fehlgeschlagen – Details in {path}").format(path=log.strip())
    return t("Modellbau fehlgeschlagen – Details im Log")


def _new_learning_segment(s: Snapshot, learning: Mapping, now: datetime) -> tuple[str, bool]:
    state = learning.get("state")
    if state == "laeuft":
        return build_progress_text(learning), False
    last = _last(learning)
    if pending_model(s) is not None:
        return t("Neues Modell gebaut – noch nicht aktiv"), False  # gilt, bis eingeschaltet
    if state == "fehler":
        return _build_failure_text(learning, last), True
    if last is not None and _within(last.get("finished_at"), now, timedelta(days=LEARNING_RESULT_DAYS),
                                    unknown=True):
        found = _new_result_segment(s, learning, last)
        if found[0]:
            return found
    if learning.get("auto") is not True:
        return "", False  # kein Zaehler "n von 100" ohne automatisches Lernen
    return _old_counter_segment(s, learning)


def _old_counter_segment(s: Snapshot, learning: Mapping) -> tuple[str, bool]:
    trusted = _int(learning.get("trusted_new"))
    if trusted and learning.get("due") is True:
        # Faellig: kein "120 von 100" (liest sich wie ein uebergelaufener Zaehler).
        return t("Lernen fällig: {n} neue Beispiele").format(n=trusted), False
    if trusted:
        threshold = _int(learning.get("threshold")) or _int(s.learn_threshold) or DEFAULT_THRESHOLD
        return t("Lernen: {n} von {threshold} neuen Beispielen").format(n=trusted, threshold=threshold), False
    return "", False


def learning_segment(s: Snapshot, now: datetime | None = None) -> tuple[str, bool]:
    """(Text, ist_Fehler) des Zusatzes hinter " · "; ("", False) = keiner."""
    now = _now(now)
    n = _int(s.corrections_new)
    if n and _within(s.corrections_at, now, timedelta(hours=CORRECTIONS_SHOW_HOURS), unknown=True):
        if n == 1:
            return t("1 Korrektur von dir gefunden"), False
        return t("{n} Korrekturen von dir gefunden").format(n=n), False
    learning = _learning(s)
    state = learning.get("state")
    if not isinstance(state, str) or not state or state == NOT_AVAILABLE:
        return "", False
    if new_learning_schema(learning):
        return _new_learning_segment(s, learning, now)
    if state == "laeuft":
        return t("Lernt gerade im Hintergrund (ca. 1 Stunde)"), False
    if state == "fehler":
        return t("Lernen fehlgeschlagen – Details im Log"), True
    last = learning.get("last")
    if isinstance(last, Mapping) and _within(last.get("finished_at"), now,
                                             timedelta(days=LEARNING_RESULT_DAYS), unknown=True):
        result = last.get("result")
        if result == "uebernommen":
            return t("Neues Modell übernommen"), False
        if result in ("abgelehnt", "nicht_besser"):
            return t("Neues Modell war nicht besser – das bisherige bleibt"), False
        if result == "fehler":
            return t("Lernen fehlgeschlagen – Details im Log"), True
    if state == "pausiert":
        return t("Lernen pausiert"), False
    return _old_counter_segment(s, learning)


def _learn_button(s: Snapshot, blocked_tip: str) -> Button | None:
    """blocked_tip: "" = Serato zu, sonst der Tooltip des gesperrten Knopfs."""
    learning = s.learning if isinstance(s.learning, Mapping) else {}
    state = learning.get("state")
    if s.auto_learn or learning.get("due") is not True:
        return None
    if not isinstance(state, str) or state in (NOT_AVAILABLE, "laeuft"):
        return None
    if blocked_tip:
        return Button(ACTION_LEARN, t("Jetzt lernen"), False, blocked_tip)
    return Button(ACTION_LEARN, t("Jetzt lernen"), True,
                  t("Lernt aus deinen Korrekturen – läuft im Hintergrund (ca. 1 Stunde)."))


def _undo_button(s: Snapshot, blocked_tip: str) -> Button | None:
    run = s.last_run
    if not isinstance(run, Mapping) or _int(run.get("undoable")) <= 0:
        return None
    if not isinstance(run.get("run"), str) or not run.get("run"):
        return None
    when = run_time(run)
    if when is not None:
        label = t("Auto-Cues vom {date} entfernen").format(date=format_date(when))
    else:
        label = t("Auto-Cues des letzten Laufs entfernen")
    if blocked_tip:
        return Button(ACTION_UNDO, label, False, blocked_tip + "\n" + _undo_explanation())
    return Button(ACTION_UNDO, label, True, _undo_explanation())


# --------------------------------------------------------------------------- strip_view


def _now(now: datetime | None) -> datetime:
    found = _local(now) if now is not None else None
    return found if found is not None else datetime.now()


def strip_view(s: Snapshot, now: datetime | None = None) -> StripView:
    """Snapshot -> StripView (rein; now = Bezugszeit, Standard jetzt)."""
    now = _now(now)
    if not s.enabled or s.reason in HIDDEN_REASONS:
        return HIDDEN
    kind = _error_kind(s)

    # 2. nicht verfuegbar (ohne Grund: die Vorpruefung steht noch aus)
    if not s.available or kind == "unavailable":
        if s.checking or (not s.available and s.reason in ("", bridge.OK)):
            return StripView(True, _checking_text(), None, None, TONE_BUSY)
        if s.reason == NOT_SET_UP_REASON and offers_setup(s):
            text = not_set_up_text()
        else:
            text = t("Auto-Cue nicht verfügbar: {reason}").format(
                reason=reason_text(s.reason, s.autocue_dir))
        return StripView(True, text, _retry_button(), None, TONE_WARN)

    serato_blocked = s.serato_running is not False or kind == "serato"
    # Unbekannt (beide Pruefungen gescheitert): gesperrt wie "laeuft", aber
    # mit eigenem Text — "Serato schliessen" hilft dann nicht.
    serato_unknown = s.serato_running is None and kind != "serato"
    if not serato_blocked:
        blocked_tip = ""
    elif serato_unknown:
        blocked_tip = t("Auto-Cue kann nicht prüfen, ob Serato läuft")
    else:
        blocked_tip = t("Erst Serato schließen")
    model_ok = bool(s.model_available) and kind != "model"
    ready, waiting, cap = _int(s.ready), _int(s.waiting), _int(s.cap, CAP) or CAP

    primary: Button | None = None
    secondary_allowed = with_segment = True
    tone = TONE_NORMAL
    if s.writing is not None:  # 3.
        text, tone, secondary_allowed = _progress_text(ACTION_WRITE, s.writing), TONE_BUSY, False
    elif s.undoing is not None:  # 4.
        text, tone, secondary_allowed = _progress_text(ACTION_UNDO, s.undoing), TONE_BUSY, False
    elif kind in ("lock", "error"):  # 5.
        if s.checking:
            return StripView(True, _checking_text(), None, None, TONE_BUSY)
        secondary_allowed = with_segment = False
        primary = _retry_button()
        if kind == "lock":
            text, tone = t("Auto-Cue läuft schon in einem anderen Fenster – später erneut."), TONE_WARN
        else:
            text, tone = t("Auto-Cue: Fehler – Details im Log."), TONE_ERROR
    elif not s.has_status:  # 6.
        return StripView(True, _checking_text(), None, None, TONE_BUSY)
    elif library_mismatch(s) is not None:  # 6b.
        text, tone = library_mismatch_text(library_mismatch(s)), TONE_WARN
    elif not model_ok:  # 7.
        if pending_model(s) is not None:
            text = t("Auto-Cue: neues Modell gebaut – noch nicht aktiv.")
            with_segment = False
        elif building(s):
            # Kein zweites Bau-Angebot: der Zusatz zeigt den laufenden Bau.
            text = t("Auto-Cue: noch kein Modell.")
        elif setup_rules.can_build_model(s.features):
            text = t("Auto-Cue: noch kein Modell – „Modell bauen …“ baut eins aus deinen Tracks.")
        else:
            text = t("Auto-Cue nicht verfügbar: {reason}").format(reason=reason_text(NO_MODEL_REASON))
        tone = TONE_WARN
        if ready:
            primary = _write_button(enabled=False, tooltip=text)
    elif ready and serato_blocked:  # 8.
        auto_soon = s.auto_write and ready <= cap
        if serato_unknown and auto_soon:
            text, tone = serato_unknown_text(auto=True), TONE_WARN
        elif serato_unknown:
            text, tone = serato_unknown_text(auto=False), TONE_WARN
            primary = _write_button(enabled=False, tooltip=blocked_tip)
        elif auto_soon:
            if ready == 1:
                text = t("Serato läuft – 1 Track bekommt seine Cues, sobald Serato geschlossen ist.")
            else:
                text = t("Serato läuft – {n} Tracks bekommen ihre Cues, sobald Serato geschlossen ist.").format(n=ready)
        else:
            text, tone = t("Serato läuft – zum Setzen der Cues erst Serato schließen."), TONE_WARN
            primary = _write_button(enabled=False, tooltip=blocked_tip)
    elif ready > cap and s.auto_write:  # 9.
        text = t("Auto-Cue: {n} Tracks bereit – mehr als {max} auf einmal, bitte per Klick setzen.").format(
            n=ready, max=cap)
        tone, primary = TONE_WARN, _write_button()
    elif ready:  # 10.
        if s.auto_write:
            if ready == 1:
                text = t("Auto-Cue: 1 Track bereit – die Cues werden gleich gesetzt.")
            else:
                text = t("Auto-Cue: {n} Tracks bereit – die Cues werden gleich gesetzt.").format(n=ready)
        else:
            if ready == 1:
                text = t("Auto-Cue: 1 Track bereit für Cues.")
            else:
                text = t("Auto-Cue: {n} Tracks bereit für Cues.").format(n=ready)
            primary = _write_button()
    elif waiting:  # 11.
        if waiting == 1:
            text = t("Auto-Cue: 1 Track wartet auf die Serato-Analyse – in Serato importieren und analysieren lassen.")
        else:
            text = t("Auto-Cue: {n} Tracks warten auf die Serato-Analyse – in Serato importieren und analysieren lassen.").format(n=waiting)
    else:
        text = _recent_run_text(s, now) or t("Auto-Cue: nichts zu tun.")  # 12. / 13.

    if primary is None and not s.busy and kind is None:
        primary = _learn_button(s, blocked_tip)
    secondary = _undo_button(s, blocked_tip) if secondary_allowed else None
    segment, failed = learning_segment(s, now) if with_segment else ("", False)
    if segment:
        text = text + SEPARATOR + segment
        if failed and tone == TONE_NORMAL:
            tone = TONE_WARN
    return StripView(True, text, primary, secondary, tone)


def _recent_run_text(s: Snapshot, now: datetime) -> str:
    run = s.last_run
    if not isinstance(run, Mapping):
        return ""
    written = _int(run.get("written"))
    when = run_time(run)
    if not written or when is None or now - when > timedelta(days=RECENT_RUN_DAYS):
        return ""
    date, clock = format_date(when), format_time(when)
    if written == 1:
        return t("Auto-Cue: 1 Track hat am {date} um {time} Cues bekommen.").format(date=date, time=clock)
    return t("Auto-Cue: {n} Tracks haben am {date} um {time} Cues bekommen.").format(
        n=written, date=date, time=clock)


# --------------------------------------------------------------------------- page_view (Modul)

CHIP_SERATO = "serato"
CHIP_MODEL = "model"
CHIP_LEARNING = "learning"
CHIP_CHECKED = "checked"
CHIP_ORDER = (CHIP_SERATO, CHIP_MODEL, CHIP_LEARNING, CHIP_CHECKED)
# "Stop" heisst in beiden Sprachen so (wie "⏹  Stop" in i18n).
STOP_LABEL = "Stop"


@dataclass(frozen=True)
class Chip:
    """Ein Zustands-Chip im Hero (BadgeLabel; die Gross-Schreibung macht das
    Widget). variant: ok | neu | warn | bad | orange | neutral."""

    text: str
    variant: str
    tooltip: str = ""
    key: str = field(default="", compare=False)  # CHIP_SERATO ... CHIP_CHECKED


@dataclass(frozen=True)
class PageView:
    show_table: bool
    empty_text: str  # "" = Tabelle zeigen
    status_text: str  # Satz der Statuszeile (strip_view)
    tone: str  # TONE_*
    chips: tuple[Chip, ...]  # CHIP_ORDER; leer ohne Tabelle
    check: Button  # ACTION_RETRY ("Prüfen")
    write: Button
    undo: Button
    stop: Button
    learn: Button | None  # None = unsichtbar
    progress: tuple[int, int] | None  # (current, total) waehrend Setzen/Zuruecknehmen
    busy_kind: str  # ACTION_WRITE | ACTION_UNDO | ""
    setup: Button | None = None  # ACTION_SETUP: Einstieg in die Einrichtung (None = keiner)
    setup_step: str = SETUP_STEP_START  # Schritt, in dem die Einrichtung oeffnet


def _run_undoable(run: Any) -> bool:
    return (isinstance(run, Mapping) and isinstance(run.get("run"), str) and bool(run.get("run"))
            and _int(run.get("undoable")) > 0)


def _busy_tip() -> str:
    return t("Auto-Cue arbeitet gerade …")


def _serato_tip(s: Snapshot, kind: str | None) -> str:
    """Grund, warum Serato das Setzen/Zuruecknehmen sperrt ("" = Serato zu).
    Unbekannt zaehlt als laeuft (wie strip_view), mit eigenem Text."""
    if s.serato_running is True or kind == "serato":
        return t("Erst Serato schließen")
    if s.serato_running is None:
        return t("Auto-Cue kann nicht prüfen, ob Serato läuft")
    return ""


def _hidden_text(s: Snapshot) -> str:
    """Text der leeren Ansicht, wenn Auto-Cue hier gar nicht laeuft ("" = laeuft)."""
    if s.reason == bridge.DEAKTIVIERT:
        if offers_setup(s):
            # Neue Nutzer haben Auto-Cue aus, bis "Modell verwenden" gelang
            # gebautes Modell bzw. laufender Bau gehen vor.
            if pending_model(s) is not None:
                return t("Neues Modell gebaut – noch nicht aktiv")
            if building(s):
                return build_progress_text(_learning(s))
            return t("Auto-Cue ist noch nicht eingerichtet oder ausgeschaltet.")
        return t("Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue.")
    if not s.enabled:
        # Ohne Grund: der Dienst hat noch nicht geantwortet (bzw. startet in
        # Tests mit MUSICAUTOMATE_NO_AUTOCUE nie).
        if not s.reason:
            return t("Auto-Cue startet …")
        return t("Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue.")
    return ""


def _unavailable(s: Snapshot, kind: str | None) -> bool:
    """Nicht verfuegbar (Ordner, Python, Version, Rechner nicht freigegeben)
    — wie Regel 2 von strip_view; ohne Grund steht die Vorpruefung noch aus."""
    return kind == "unavailable" or (not s.available and s.reason not in ("", bridge.OK))


def _serato_chip(s: Snapshot) -> Chip:
    if s.serato_running is True:
        return Chip(t("Serato läuft"), "warn",
                    t("Cues werden erst gesetzt, wenn Serato geschlossen ist."), key=CHIP_SERATO)
    if s.serato_running is False:
        return Chip(t("Serato geschlossen"), "ok", key=CHIP_SERATO)
    if not s.has_status:
        return Chip(t("Serato: wird geprüft …"), "neutral", key=CHIP_SERATO)
    return Chip(t("Serato: unbekannt"), "bad", t("Auto-Cue kann nicht prüfen, ob Serato läuft"),
                key=CHIP_SERATO)


def _model_chip(s: Snapshot, kind: str | None) -> Chip:
    if not s.model_available or kind == "model":
        return Chip(t("kein Modell"), "bad", key=CHIP_MODEL)
    if not s.has_status:
        return Chip(t("Modell: wird geprüft …"), "neutral", key=CHIP_MODEL)
    created = _local(s.model_created)
    tip = t("erstellt {date}").format(date=format_date(created)) if created is not None else ""
    version = s.model_version.strip() if isinstance(s.model_version, str) else ""
    if version:
        return Chip(t("Modell {version}").format(version=version), "neutral", tip, key=CHIP_MODEL)
    return Chip(t("Modell vorhanden"), "neutral", tip, key=CHIP_MODEL)


def _new_learning_chip(s: Snapshot, learning: Mapping, now: datetime) -> Chip | None:
    """Lern-Chip im neuen Schema; None = wie beim alten autocue weiter
    (nur mit automatischem Lernen: faellig bzw. Zaehler)."""
    state = learning.get("state")
    if state == "laeuft":
        return Chip(t("Modell wird gebaut"), "ok", build_progress_text(learning), key=CHIP_LEARNING)
    if pending_model(s) is not None:
        return Chip(t("Modell nicht aktiv"), "warn", t("Neues Modell gebaut – noch nicht aktiv"),
                    key=CHIP_LEARNING)
    text, failed = _new_learning_segment(s, learning, now)
    if failed:
        return Chip(t("Modellbau fehlgeschlagen"), "bad", text, key=CHIP_LEARNING)
    if learning.get("auto") is not True:
        return Chip(t("Lernen: von Hand"), "neutral",
                    t("Ein eigenes Modell baust du unter „Auto-Cue einrichten …“."), key=CHIP_LEARNING)
    return None


def _learning_chip(s: Snapshot, now: datetime) -> Chip:
    learning = s.learning if isinstance(s.learning, Mapping) else {}
    state = learning.get("state")
    if not isinstance(state, str) or not state or state == NOT_AVAILABLE:
        return Chip(t("Lernen: noch nicht verfügbar"), "neutral", key=CHIP_LEARNING)
    if new_learning_schema(learning):
        found = _new_learning_chip(s, learning, now)
        if found is not None:
            return found
    if state == "laeuft":
        return Chip(t("lernt gerade"), "ok", t("Lernt gerade im Hintergrund (ca. 1 Stunde)"),
                    key=CHIP_LEARNING)
    last = learning.get("last")
    failed_lately = (isinstance(last, Mapping) and last.get("result") == "fehler"
                     and _within(last.get("finished_at"), now, timedelta(days=LEARNING_RESULT_DAYS),
                                 unknown=True))
    if state == "fehler" or failed_lately:
        return Chip(t("Lernen fehlgeschlagen"), "bad", t("Lernen fehlgeschlagen – Details im Log"),
                    key=CHIP_LEARNING)
    if state == "pausiert":
        return Chip(t("Lernen pausiert"), "neutral", key=CHIP_LEARNING)
    trusted = _int(learning.get("trusted_new"))
    if learning.get("due") is True:
        tip = t("Lernen fällig: {n} neue Beispiele").format(n=trusted) if trusted else ""
        return Chip(t("Lernen fällig"), "warn", tip, key=CHIP_LEARNING)
    threshold = _int(learning.get("threshold")) or _int(s.learn_threshold) or DEFAULT_THRESHOLD
    return Chip(t("Lernen: {n} von {threshold}").format(n=trusted, threshold=threshold), "neutral",
                t("Lernen: {n} von {threshold} neuen Beispielen").format(n=trusted, threshold=threshold),
                key=CHIP_LEARNING)


def _checked_chip(s: Snapshot, now: datetime) -> Chip:
    when = _local(s.checked_at) if not s.checking else None
    if when is None:
        return Chip(t("prüft …"), "neutral", key=CHIP_CHECKED)
    if when.date() == now.date():
        return Chip(t("geprüft {time}").format(time=format_time(when)), "neutral", key=CHIP_CHECKED)
    return Chip(t("geprüft {date} {time}").format(date=format_date(when), time=format_time(when)),
                "neutral", key=CHIP_CHECKED)


def _write_block(s: Snapshot, kind: str | None, n: int) -> str:
    """Grund, warum "Cues setzen" gesperrt ist ("" = frei). Reihenfolge: was
    zuerst geloest werden muss, steht vorn (ohne Modell hilft auch das
    Schliessen von Serato nicht)."""
    if s.busy:
        return _busy_tip()
    if not s.available or not s.has_status:
        return _checking_text()
    if kind == "lock":
        return t("Auto-Cue läuft schon in einem anderen Fenster – später erneut.")
    if kind == "error":
        return reason_text(s.reason)
    if not s.model_available or kind == "model":
        return reason_text(NO_MODEL_REASON)
    serato = _serato_tip(s, kind)
    if serato:
        return serato
    if n <= 0:
        return t("Keine Tracks bereit – erst in Serato importieren und analysieren lassen.")
    return ""


def _undo_block(s: Snapshot, kind: str | None) -> str:
    if s.busy:
        return _busy_tip()
    if not any(_run_undoable(run) for run in s.runs or ()):
        return t("Nichts zurückzunehmen.")
    return _serato_tip(s, kind)


def offers_setup(s: Snapshot) -> bool:
    """Darf das Modul die Einrichtung anbieten? Nicht fuer ein bekanntes ALTES
    autocue (Dokument ohne features: der Altordner auf AUTOCUE_HOST); unbekannt
    (noch kein Dokument) bzw. mit der Faehigkeit "einrichten/1": ja."""
    return s.features is None or setup_rules.can_set_up(s.features)


def not_set_up_text() -> str:
    return t("Auto-Cue ist auf diesem Rechner noch nicht eingerichtet.")


def _norm_dir(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)).rstrip("\\/")


def library_mismatch(s: Snapshot) -> str | None:
    """setup.library_root, wenn er nicht zur Library von MusicAutomate passt
    (normcase/abspath, reine Zeichenketten — kein Dateizugriff); sonst None
    (auch, wenn eine der beiden fehlt)."""
    setup = s.setup if isinstance(s.setup, Mapping) else None
    root = setup.get("library_root") if setup is not None else None
    mine = s.library_dir if isinstance(s.library_dir, str) else ""
    if not isinstance(root, str) or not root.strip() or not mine.strip():
        return None
    return None if _norm_dir(root) == _norm_dir(mine) else root


def library_mismatch_text(root: str | None) -> str:
    return t("Auto-Cue arbeitet in einer anderen Library ({path}) – unter „Auto-Cue einrichten …“ "
             "anpassen.").format(path=root or "")


def setup_button(s: Snapshot) -> tuple[Button | None, str]:
    """(Einstiegs-Knopf, Schritt der Einrichtung) — (None, "") = keiner."""
    if not offers_setup(s):
        return None, SETUP_STEP_START
    setup_tip = t("Öffnet die Einrichtung: Library wählen, Voraussetzungen prüfen, eigenes Modell bauen.")
    start = Button(ACTION_SETUP, t("Auto-Cue einrichten …"), True, setup_tip)
    use = Button(ACTION_SETUP, t("Modell verwenden …"), True,
                 t("Zeigt das neu gebaute Modell und schaltet es ein."))
    watch = Button(ACTION_SETUP, t("Bau ansehen …"), True, t("Zeigt den Fortschritt des Modellbaus."))
    if s.reason == bridge.DEAKTIVIERT:
        if pending_model(s) is not None:
            return use, SETUP_STEP_RESULT
        if building(s):
            return watch, SETUP_STEP_BUILD
        return start, SETUP_STEP_START
    if not s.enabled:
        return None, SETUP_STEP_START  # Dienst startet noch
    if s.reason in (NOT_SET_UP_REASON, bridge.PAKETE_FEHLEN) and not s.available:
        return start, SETUP_STEP_START
    if not s.available or not s.has_status:
        return None, SETUP_STEP_START
    if pending_model(s) is not None:
        return use, SETUP_STEP_RESULT
    if not s.model_available and building(s):
        return watch, SETUP_STEP_BUILD
    if not s.model_available and setup_rules.can_build_model(s.features):
        return Button(ACTION_SETUP, t("Modell bauen …"), True,
                      t("Baut ein eigenes Modell aus deinen Tracks mit Cues.")), SETUP_STEP_BUILD
    if library_mismatch(s) is not None:
        return start, SETUP_STEP_LIBRARY
    return None, SETUP_STEP_START


def page_view(s: Snapshot, *, selected_ready: int = 0, now: datetime | None = None) -> PageView:
    """Snapshot -> PageView des Moduls Auto-Cue (rein). selected_ready: Zahl
    der bereiten Tracks in der Tabellen-Auswahl (core.autocue_rows.ready_count)
    — mit Auswahl setzt "Cues setzen" nur diese."""
    now = _now(now)
    strip = strip_view(s, now)
    kind = _error_kind(s)
    empty = _hidden_text(s)
    unavailable = not empty and _unavailable(s, kind)
    if unavailable:
        # "Auto-Cue nicht verfügbar: ..." bzw. "Auto-Cue prüft …" nach "Prüfen"
        # (bzw. "noch nicht eingerichtet").
        empty = strip.text
    status_text = strip.text if strip.visible else ""
    tone = strip.tone if strip.visible else TONE_NORMAL

    check = Button(ACTION_RETRY, t("Prüfen"), (not empty or unavailable) and not s.checking,
                   t("Prüft jetzt, welche Tracks Cues bekommen können."))

    ready, selected = _int(s.ready), _int(selected_ready)
    n = selected or ready
    if selected:
        label = t("Auswahl: Cues setzen ({n})").format(n=selected)
    elif ready:
        label = t("Cues setzen ({n})").format(n=ready)
    else:
        label = t("Cues setzen")
    block = empty or _write_block(s, kind, n)
    if block:
        write = Button(ACTION_WRITE, label, False, block)
    elif selected:
        write = Button(ACTION_WRITE, label, True, t("Setzt Cues nur in die ausgewählten bereiten Tracks."))
    else:
        write = Button(ACTION_WRITE, label, True,
                       t("Setzt Cues in alle bereiten Tracks (Serato-Analyse da, noch keine Cues)."))

    # Zurueckgenommene Tracks bekommen nie wieder Auto-Cues (autocue:
    # schon_bearbeitet; MusicAutomate gibt nie --erneut) — das muss VOR dem
    # Klick dastehen (Review 29.11.2026).
    block = empty or _undo_block(s, kind)
    undo = Button(ACTION_UNDO, t("Zurücknehmen"), not block, block or t(
        "Nimmt die Auto-Cues eines Laufs zurück. Tracks, die du in Serato geändert hast, bleiben so. "
        "Zurückgenommene Tracks bekommen keine Auto-Cues mehr."))

    # Anhalten geht immer, solange etwas laeuft — auch wenn die Ansicht leer ist.
    stop = Button(ACTION_STOP, STOP_LABEL, s.busy, t("Hält Auto-Cue nach dem aktuellen Track an."))

    learn: Button | None = None
    if not empty and s.has_status:
        learn = _learn_button(s, _busy_tip() if s.busy else _serato_tip(s, kind))

    progress: tuple[int, int] | None = None
    busy_kind = ""
    running = s.writing if s.writing is not None else s.undoing
    if running is not None:
        busy_kind = ACTION_WRITE if s.writing is not None else ACTION_UNDO
        current = total = 0
        if isinstance(running, (tuple, list)) and len(running) == 2:
            current, total = _int(running[0]), _int(running[1])
        progress = (current, total)

    chips: tuple[Chip, ...] = ()
    if not empty:
        chips = (_serato_chip(s), _model_chip(s, kind), _learning_chip(s, now), _checked_chip(s, now))
    setup, setup_step = setup_button(s)
    return PageView(
        show_table=not empty, empty_text=empty, status_text=status_text, tone=tone, chips=chips,
        check=check, write=write, undo=undo, stop=stop, learn=learn, progress=progress,
        busy_kind=busy_kind, setup=setup, setup_step=setup_step,
    )


# --------------------------------------------------------------------------- Snapshot aus Ergebnissen


def _cfg_get(cfg: Any, key: str, default: Any) -> Any:
    getter = getattr(cfg, "get", None)
    if getter is None:
        return default
    try:
        value = getter(key, default)
    except Exception:
        return default
    return default if value is None else value


def with_settings(prev: Snapshot, cfg: Any) -> Snapshot:
    """prev mit den Auto-Cue-Einstellungen aus cfg (Config oder Mapping):
    autocue_auto_write, autocue_auto_learn, autocue_learn_threshold,
    autocue_dir, library_dir. cfg None -> prev unveraendert."""
    if cfg is None:
        return prev
    threshold = _cfg_get(cfg, "autocue_learn_threshold", prev.learn_threshold)
    folder = _cfg_get(cfg, "autocue_dir", prev.autocue_dir)
    library = _cfg_get(cfg, "library_dir", prev.library_dir)
    return replace(
        prev,
        library_dir=str(library) if isinstance(library, str) else prev.library_dir,
        auto_write=bool(_cfg_get(cfg, "autocue_auto_write", prev.auto_write)),
        auto_learn=bool(_cfg_get(cfg, "autocue_auto_learn", prev.auto_learn)),
        learn_threshold=_int(threshold) or prev.learn_threshold,
        autocue_dir=str(folder) if isinstance(folder, str) else prev.autocue_dir,
    )


def snapshot_failed(prev: Snapshot, reason: str, error: str | None = None, *,
                    cfg: Any = None, autocue_dir: str | None = None) -> Snapshot:
    """Snapshot nach einem Auftrag ohne (brauchbares) Dokument bzw. nach einer
    gescheiterten Vorpruefung: deaktiviert -> unsichtbar,
    UNAVAILABLE_REASONS -> nicht verfuegbar, serato_laeuft -> Serato laeuft,
    kein_modell -> kein Modell, Abbruch -> nur checking aus, sonst Fehler
    (error = Detail, Standard der Grund). Zaehler und letzter Lauf bleiben."""
    base = with_settings(prev, cfg)
    if autocue_dir is not None:
        base = replace(base, autocue_dir=autocue_dir)
    base = replace(base, checking=False)
    if not reason or reason == bridge.OK:
        return replace(base, enabled=True, available=True, reason=bridge.OK, error=None)
    if reason in HIDDEN_REASONS:
        return replace(base, enabled=False, available=False, reason=reason, error=None)
    if reason in UNAVAILABLE_REASONS:
        return replace(base, enabled=True, available=False, reason=reason, error=error)
    if reason in CANCEL_REASONS:
        return base
    base = replace(base, enabled=True, available=True)
    if reason == SERATO_REASON:
        return replace(base, serato_running=True, reason=reason, error=None)
    if reason == NO_MODEL_REASON:
        return replace(base, model_available=False, reason=reason, error=None)
    return replace(base, reason=reason, error=error if error else reason)


def job_reason(result: Any) -> str:
    """Grund eines Auftrags-Ergebnisses (BridgeResult oder Ersatz mit reason,
    cancelled, timed_out): ein Abbruch-Grund (abgebrochen, stopdatei) zaehlt
    nur, wenn MusicAutomate wirklich abgebrochen hat (cancelled) — sonst ist
    es autocues Grund fuer einen internen Fehler: fehler (bzw. zeitlimit)."""
    reason = getattr(result, "reason", None)
    if not isinstance(reason, str) or not reason:
        return bridge.FEHLER
    if reason in CANCEL_REASONS and getattr(result, "cancelled", False) is not True:
        return bridge.ZEITLIMIT if getattr(result, "timed_out", False) is True else bridge.FEHLER
    return reason


def _unpack(data: Any) -> tuple[Mapping | None, str, str | None]:
    """(Dokument, Grund, Fehlerdetail) aus einem Dokument (dict) oder einem
    BridgeResult (Attribute data, reason, error). Ein Abbruch-Grund ohne
    Abbruch von MusicAutomate (job_reason; ein Dokument allein ist nie ein
    Abbruch von hier) wird zum Fehler."""
    if hasattr(data, "reason") and hasattr(data, "data"):
        doc = data.data if isinstance(data.data, Mapping) else None
        reason = job_reason(data)
        error = data.error if isinstance(getattr(data, "error", None), str) else None
        if error is None and reason != data.reason and isinstance(data.reason, str):
            error = data.reason
        return doc, reason, error
    if isinstance(data, Mapping):
        reason = data.get("reason") if isinstance(data.get("reason"), str) else bridge.OK
        message = data.get("message") if isinstance(data.get("message"), str) else None
        if reason in CANCEL_REASONS:
            return data, bridge.FEHLER, message or reason
        return data, reason or bridge.OK, message
    return None, bridge.FEHLER, None


def _state_counts(doc: Mapping) -> dict[str, int]:
    counts = doc.get("counts")
    if isinstance(counts, Mapping):
        return {str(k): _int(v) for k, v in counts.items()}
    out: dict[str, int] = {}
    files = doc.get("files")
    for item in files if isinstance(files, list) else []:
        state = item.get("state") if isinstance(item, Mapping) else None
        if isinstance(state, str):
            out[state] = out.get(state, 0) + 1
    return out


def last_ma_run(runs: Any) -> dict | None:
    """Juengster Lauf mit origin "musicautomate" aus status.runs, sonst None."""
    best: dict | None = None
    best_when = datetime.min
    for run in runs if isinstance(runs, list) else []:
        if not isinstance(run, Mapping) or run.get("origin") != bridge.ORIGIN:
            continue
        when = run_time(run) or datetime.min
        if best is None or when > best_when:
            best, best_when = dict(run), when
    return best


def all_runs(runs: Any) -> tuple[dict, ...]:
    """Alle runs-Eintraege (jeder Herkunft) als Kopien, juengster zuerst;
    ohne lesbare Zeit ans Ende, sonst in Dokument-Reihenfolge."""
    found = [dict(run) for run in runs if isinstance(run, Mapping)] if isinstance(runs, list) else []
    found.sort(key=lambda run: run_time(run) or datetime.min, reverse=True)
    return tuple(found)


def _text_or_none(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def user_corrections(doc: Mapping) -> int | None:
    """Zahl der neuen Korrekturen von dir im Korrektur-Durchgang (status
    --durchgang: durchgang.new_corrections mit Status korrigiert,
    eigene_cues oder entfernt); None, wenn das Dokument keinen Durchgang hat."""
    durchgang = doc.get("durchgang")
    if not isinstance(durchgang, Mapping):
        return None
    found = durchgang.get("new_corrections")
    return sum(1 for c in found if isinstance(c, Mapping) and c.get("status") in USER_CORRECTIONS) \
        if isinstance(found, list) else 0


def snapshot_from_status(data: Any, *, prev: Snapshot | None = None, cfg: Any = None,
                         not_mp3: int | None = None, now: datetime | None = None) -> Snapshot:
    """Snapshot aus dem status-Dokument (Vertrag "autocue-ma/1", dict) oder
    direkt aus dem BridgeResult von autocue_bridge.status.

    Aus dem Dokument: counts (bereit -> ready, wartet_auf_serato -> waiting;
    ohne counts aus files gezaehlt), model.available, model.version/created
    (-> model_version/model_created), model.named (-> model_named; fehlt es,
    None), serato.running, runs (-> runs, alle,
    juengster zuerst; -> last_run, juengster MusicAutomate-Lauf), durchgang.new_corrections
    (-> corrections_new, nur Korrekturen von dir; ein Durchgang ohne neue
    laesst die vorigen stehen, die Leiste zeigt sie 24 h), learning, time
    (-> checked_at). Was das Dokument nicht nennt, bleibt wie in prev.
    not_mp3 kommt aus der Exportliste (MusicAutomate gibt autocue nur MP3s);
    None = wie in prev. cfg liefert auto_write, auto_learn, Schwelle und
    autocue-Ordner. Ohne Dokument -> snapshot_failed."""
    prev = prev if prev is not None else Snapshot()
    doc, reason, error = _unpack(data)
    if not_mp3 is not None:
        prev = replace(prev, not_mp3=_int(not_mp3))
    if doc is None:
        return snapshot_failed(prev, reason, error, cfg=cfg)
    prev = snapshot_with_setup(prev, doc)
    if reason in HIDDEN_REASONS or reason in UNAVAILABLE_REASONS:
        return snapshot_failed(prev, reason, error, cfg=cfg)
    base = with_settings(prev, cfg)
    stamp = doc.get("time") if isinstance(doc.get("time"), str) and _local(doc.get("time")) else None
    stamp = stamp or _now(now).isoformat(timespec="seconds")
    counts = _state_counts(doc)
    changes: dict[str, Any] = dict(
        enabled=True, available=True, checking=False, checked_at=stamp,
        ready=counts.get("bereit", 0), waiting=counts.get("wartet_auf_serato", 0),
        reason=reason, error=None,
    )
    model = doc.get("model")
    if isinstance(model, Mapping) and isinstance(model.get("available"), bool):
        changes["model_available"] = model["available"]
    if isinstance(model, Mapping):
        if "version" in model:
            changes["model_version"] = _text_or_none(model.get("version"))
        if "created" in model:
            changes["model_created"] = _text_or_none(model.get("created"))
        named = model.get("named")
        changes["model_named"] = dict(named) if isinstance(named, Mapping) else None
    serato = doc.get("serato")
    if isinstance(serato, Mapping) and isinstance(serato.get("running"), bool):
        changes["serato_running"] = serato["running"]
    if isinstance(doc.get("runs"), list):
        changes["last_run"] = last_ma_run(doc["runs"])
        changes["runs"] = all_runs(doc["runs"])
    corrections = user_corrections(doc)
    if corrections:
        changes["corrections_new"] = corrections
        changes["corrections_at"] = stamp
    if "learning" in doc:
        changes["learning"] = bridge.learning_of(doc)
    snap = replace(base, **changes)
    if isinstance(snap.setup, Mapping) and snap.setup.get("machine_allowed") is False \
            and reason == bridge.OK and offers_setup(snap):
        # autocue wuerde jedes Schreiben ablehnen (Exit 7): wie dort zeigen.
        return snapshot_failed(snap, NOT_SET_UP_REASON, None)
    if reason == bridge.OK or reason in CANCEL_REASONS:
        return snap
    # status mit Dokument, aber nicht ok (z.B. ledger_fehler, sperre_belegt):
    # Zaehler uebernehmen, den Grund wie einen gescheiterten Auftrag zeigen.
    return snapshot_failed(snap, reason, error)


def snapshot_with_setup(prev: Snapshot, doc: Any) -> Snapshot:
    """prev mit features und setup eines autocue-Dokuments (auch von den
    Auftraegen der Einrichtung). Ein Dokument ohne features ist ein altes
    autocue: features (), setup None. Kein Dokument -> prev."""
    features = setup_rules.features_of(doc)
    if features is None:
        return prev
    setup = doc.get("setup")
    return replace(prev, features=features, setup=dict(setup) if isinstance(setup, Mapping) else None)


def snapshot_with_learning(prev: Snapshot, source: Any) -> Snapshot:
    """prev mit dem learning-Objekt eines lernstand-Ergebnisses (BridgeResult
    oder Dokument). "nicht_verfuegbar" (autocue kennt lernstand noch nicht)
    ueberschreibt keinen bekannten Lernzustand aus status."""
    found = bridge.learning_of(source)
    if found.get("state") == NOT_AVAILABLE and isinstance(prev.learning, Mapping) \
            and prev.learning.get("state") not in (None, NOT_AVAILABLE):
        return prev
    return replace(prev, learning=found)
