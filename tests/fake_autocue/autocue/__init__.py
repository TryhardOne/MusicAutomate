"""Fake-autocue fuer die MusicAutomate-Tests (Vertrag "autocue-ma/1", 11/2026,
mit der Ergaenzung "Einrichtung und Lernen", contract_autocue_ma_einrichtung.md vom 04.12.2026).

Wird wie das echte autocue gestartet: ``python -P -m autocue <befehl> ...``
mit PYTHONPATH=tests/fake_autocue (das macht core.autocue_bridge, wenn
autocue_dir auf tests/fake_autocue zeigt). Nur Standardbibliothek. Der Fake
schreibt NIE in die gelisteten Musikdateien und nirgends ausser in die
--ergebnis-Datei und (nur wenn gesetzt) FAKE_AUTOCUE_STATE_DIR.

Zwei Gestalten:
* Standard = das NEUE (mitgelieferte) autocue: Befehle status, vorschlag,
  zurueck, modell, einrichten, lernen (--neu/--auto/--abbrechen), lernstand;
  jedes Dokument traegt "features" und "setup", model traegt "named", das
  learning-Objekt das neue Schema (auto false), vorschlag traegt grid_check.
* FAKE_AUTOCUE_OLD=1 = das ALTE autocue (wie der Altordner auf STUDIOPC):
  Befehle status, vorschlag, zurueck, modell; lernstand und lernen (nur
  --auto) nur, wenn FAKE_AUTOCUE_COMMANDS sie nennt; kein features/setup/
  named/grid_check, learning {"state": "nicht_verfuegbar"}. Ein unbekannter
  Befehl ist ein argparse-Fehler, Exit 2, KEIN Dokument.
Die Optionen sind genau die des Vertrags (allow_abbrev aus): eine fremde Option
endet ebenfalls mit Exit 2 ohne Dokument. Bei einrichten/lernen ist auf
argparse-Ebene jede Option optional; fehlt eine Pflichtangabe, kommt ein
Dokument "aufruffehler" (Exit 2) — Vertrag 0.1.

Zustand einer gelisteten Datei (status; erste Regel gewinnt, wie im Vertrag):
  fehlt          die Datei gibt es nicht
  kein_mp3       Endung nicht .mp3
  ausserhalb     es gibt eine wirksame Library (FAKE_AUTOCUE_LIBRARY bzw. die
                 eingerichtete) und die Datei liegt nicht darunter
  ausgeschlossen der Genre-Ordner heisst "samples" oder (nur auf einem Rechner
                 der Freigabeliste) wie ein Ordner der Besitzerdatei ("Eigenbau")
  fehler         Inhalt enthaelt FAKE:BROKEN
  schon_bearbeitet  FAKE:DONE, Tool-Cues zurueckgenommen/entfernt, oder ein
                 Schreiblauf hatte keinen Vorschlag dafuer
  wartet_auf_serato FAKE:NOGRID (kein Serato-BeatGrid)
  hat_cues       FAKE:CUES (Hand-Cues) oder vom Fake geschrieben (Tool-Cues)
  bereit         sonst (auch eine leere Datei)
Weitere Inhalts-Marker: FAKE:NOSUGGEST (vorschlag: kein_vorschlag),
FAKE:WRITEFAIL (vorschlag: fehler), FAKE:CHANGED (Tool-Cues von dir
verschoben: status korrigiert, zurueck: von_dir_geaendert), FAKE:REMOVED
(alle Tool-Cues von dir entfernt: entfernt), FAKE:SURROGATE (status: die
Meldung des Eintrags nennt einen Namen mit einzelnen Surrogaten \\ud800 und
\\udcff — wie ein Windows-Dateiname; das Ergebnisdokument schreibt sie wie
das echte autocue als \\udXXX, autocue/surrogates.py).
vorschlag — Cues: fuenf Cues, der fuenfte heisst "last 32" (Score 0.8);
FAKE:NOLAST32 = ohne Namen, FAKE:LAST32LOW = Score 0.3. Neues autocue:
grid_check je Eintrag mit Vorschlag — "ok", FAKE:GRIDOFF = "abweichung"
(hoch, ab Takt 122), FAKE:GRIDUNKNOWN = "unbekannt".
einrichten --pruefen — je MP3 unter --library: FAKE:NOGRID (kein Raster),
FAKE:CUES (4 Hand-Cues auf Taktanfaengen), FAKE:OFFBAR (3 Cues neben dem
Takt), FAKE:LAST32 (zusaetzlich ein benannter "last 32" auf dem Takt),
FAKE:BROKEN (unlesbar), Genre-Ordner samples bzw. (nur auf einem Rechner der
Freigabeliste) die Ordner der Besitzerdatei ausgeschlossen (siehe excluded_folders); andere
Audio-Endungen zaehlen unter other_audio.

Ledger: nur mit FAKE_AUTOCUE_STATE_DIR (JSON fake_ledger.json darin) merkt
sich der Fake geschriebene Laeufe; dann zeigen status/zurueck realistische
Ablaeufe (schreiben -> hat_cues/tool -> zurueck -> schon_bearbeitet).
Ohne die Variable ist jeder Aufruf zustandslos. Im selben Ordner liegen die
Einrichtung (fake_einrichtung.json) und Lernlaeufe/Modelle (fake_train.json).

status --mit-ledger (Vertrag "status"): nach den gelisteten Dateien jeder
Track des Fake-Ledgers, der nicht gelistet ist (in Ledger-Reihenfolge, je
Pfad einmal, normcase/abspath), genauso eingeordnet wie eine gelistete Datei
(auch "fehlt" mit tool-Objekt). Jeder Eintrag traegt dann "source": "liste"
bzw. "ledger"; counts und Fortschritt zaehlen alle Eintraege; "runs" nennt
JEDEN Schreiblauf statt der juengsten 5. Ohne die Option ist das Dokument
unveraendert (kein "source"). Der Fake-Ledger kennt nur erfolgreiche
Schreibvorgaenge (keine Demo-Kopien) — alle seine Tracks zaehlen.
FAKE_AUTOCUE_OLD_STATUS=1 spielt ein aelteres autocue ohne die Option: dann
ist sie unbekannt, argparse endet mit Exit 2 und KEINEM Dokument.

Lernlauf (neues autocue): lernen --neu legt in fake_train.json einen
laufenden Lauf an (kein Kindprozess). Jeder lernstand-Aufruf ist ein Schritt:
die Phasen scan, merkmale, training, bewertung, speichern; nach
FAKE_AUTOCUE_TRAIN_POLLS Aufrufen endet er mit FAKE_AUTOCUE_TRAIN_RESULT. Ein
gebauter Stand ("uebernommen") ist NICHT aktiv — erst modell --verwenden
schaltet ihn ein (Vertrag 4.2). status liest den Lauf, ohne ihn fortzusetzen.

Steuerung ueber Umgebungsvariablen:
  FAKE_AUTOCUE_EXIT / FAKE_AUTOCUE_REASON  erzwungenes Ende. Ein Grund, der
      einen Lauf gar nicht erst beginnen laesst (EARLY_REASONS: serato_laeuft,
      kein_modell, sperre_belegt, ledger_fehler, maschine_nicht_freigegeben,
      aufruffehler, laeuft_schon, und die Vorbedingungen mit Exit 8), endet
      sofort ohne Eintraege; andere (ok, fehler, abgebrochen, stopdatei, ...)
      ueberschreiben das Ende eines normalen Laufs. Fehlt eines von beiden,
      kommt es aus der Vertragstabelle.
  FAKE_AUTOCUE_SLEEP_S     Pause je Track (Stoppdatei wird VOR jedem Track geprueft)
  FAKE_AUTOCUE_COMMANDS    bekannte Befehle (Komma; Standard alle bzw. beim alten
                           autocue status,vorschlag,zurueck,modell)
  FAKE_AUTOCUE_UNKNOWN     Befehle, die als unbekannt gelten (Komma)
  FAKE_AUTOCUE_IGNORE_STOP=1  die Stoppdatei ignorieren (Kill-Pfad testen)
  FAKE_AUTOCUE_DOCUMENT    none (kein Dokument) | invalid (kaputtes JSON) |
                           list (JSON-Liste) | schema2 (Schema autocue-ma/2)
  FAKE_AUTOCUE_SERATO=1    Serato laeuft (vorschlag --schreiben/zurueck: Exit 3)
  FAKE_AUTOCUE_SERATO_AFTER=N  Serato startet nach N geschriebenen bzw.
                           zurueckgenommenen Dateien (vorschlag, zurueck)
  FAKE_AUTOCUE_NO_MODEL=1  kein Werksmodell (vorschlag ohne aktiven Stand: Exit 4)
  FAKE_AUTOCUE_MODEL_VERSION  Version des Werksmodells (Standard fake-20261116)
                           (auch mit FAKE_AUTOCUE_OLD, z.B. werk-20261116 wie auf STUDIOPC)
  FAKE_AUTOCUE_NAMED       JSON fuer model.named bzw. "none" (Feld fehlt)
  FAKE_AUTOCUE_LIBRARY     Library-Wurzel aus der Umgebung (setup.library_source
                           "umgebung"; fuer "ausserhalb")
  FAKE_AUTOCUE_STATE_DIR   Zustandsordner (Ledger, Einrichtung, Lernen); dort auch
                           die Schreibsperre (vorschlag --schreiben, zurueck): ein
                           zweiter Lauf zur selben Zeit endet mit sperre_belegt
                           (Exit 5), wie beim echten autocue (OS-Sperre)
  FAKE_AUTOCUE_LEARNING    JSON des learning-Objekts (status, lernstand) — geht
                           allem anderen vor
  FAKE_AUTOCUE_LERNEN_REASON  Grund von "lernen --auto" (Standard: altes autocue
                           ok, neues nicht_faellig)
  FAKE_AUTOCUE_CRASH       Befehle (Komma, "1" = alle), die vor dem ersten
                           Track mit einer unerwarteten Ausnahme enden — wie das
                           echte autocue: Dokument mit Grund "abgebrochen",
                           Exit 1, message "Interner Fehler: ...", Traceback
                           auf stderr (commands/_common.py _UNMAPPED)
  FAKE_AUTOCUE_OLD_STATUS=1  status kennt --mit-ledger nicht (aelteres autocue)
  FAKE_AUTOCUE_OLD=1       das alte autocue (siehe oben)
  FAKE_AUTOCUE_MACHINE     Rechnername (Standard COMPUTERNAME bzw. HOST)
  FAKE_AUTOCUE_ALLOWED     freigegebene Rechner (Komma; "*" = jeder; Standard
                           ALLOWED_MACHINES = STUDIOPC wie das echte autocue)
  FAKE_AUTOCUE_DEFAULT_LIBRARY  Library der Besitzerdatei (Altvorgabe; fuer
                           fremd_beschrieben und library_source "altvorgabe")
  FAKE_AUTOCUE_UNSUPPORTED=1  keine Windows-Plattform (Exit 8 nicht_unterstuetzt)
  FAKE_AUTOCUE_MISSING     fehlende Pakete (Komma; "ffmpeg" = ffmpeg fehlt)
  FAKE_AUTOCUE_MIN_EXAMPLES  Mindestzahl Lernbeispiele (Standard 3)
  FAKE_AUTOCUE_TRAIN_POLLS   lernstand-Aufrufe bis zum Ende eines Laufs (Standard 3)
  FAKE_AUTOCUE_PHASE_POLLS   n >= 2: jede Phase n lernstand lang, erst am Anfang
                             (done 0, total null), dann mit Zahl (Standard 1); ab 3
                             zeigt die letzte Abfrage des Trainings dessen Ende
                             (detail = Hinweise zum Rueckfall bzw. null, wie echt)
  FAKE_AUTOCUE_TRAIN_RESULT  uebernommen (Standard) | abgebrochen | fehler:<reason>
  FAKE_AUTOCUE_QUALITY       JSON fuer last.quality bzw. "none" (null)
  FAKE_AUTOCUE_DEVICE        geraet (Vertrag 3.4): cuda (Standard) | cpu | none
                             (torch fehlt); FAKE_AUTOCUE_UNKNOWN=geraet nimmt den
                             Befehl samt Faehigkeit geraet/1 weg
  FAKE_AUTOCUE_DEVICE_PROBLEM  problem bei cpu (Standard kein_cuda_build)
  FAKE_AUTOCUE_DEVICE_DETAIL   detail (bei karte_nicht_nutzbar und karte_voll mit Standardtext)
  FAKE_AUTOCUE_DEVICE_GPU=none  gpu null bei karte_nicht_nutzbar/karte_voll (echt: schon das
                             Lesen der Kartendaten scheiterte; Vertrag 3.4, Ergaenzung A9)
  FAKE_AUTOCUE_TRAIN_DEVICE  Geraet eines Lernlaufs ab der Phase training: cpu
                             (Standard) | cuda
  FAKE_AUTOCUE_TRAIN_DEVICE_PROBLEM  device_problem dazu (Standard bei cpu
                             keine_karte, bei cuda null); cuda + speicher_reicht_nicht
                             = FAKE_AUTOCUE_FALLBACK=training
  FAKE_AUTOCUE_FALLBACK      Rueckfall auf den Prozessor wie echt (Vertrag 5, Pakete
                             A8/A10; Geraet cuda): training (crnn und structnet
                             rechnen im Training einmal auf der CPU neu) | bewertung
                             (crnn zieht erst in der Bewertung um) | gemischt (crnn im
                             Training, structnet in der Bewertung)
  FAKE_AUTOCUE_DELAY_S      Pause zu Beginn einzelner Befehle (Komma, "befehl:sekunden",
                             z. B. "lernstand:1,geraet:5"): ein Auftrag wartet dann
                             verlaesslich hinter einem anderen bzw. laeuft lange genug,
                             um ihn abzubrechen (04.12.2026)

Jedes Dokument traegt zusaetzlich "fake": argv, cwd, sys.path, safe_path
(-P), die relevanten Umgebungsvariablen (vor und nach --cpu), die gelesene
Dateiliste und die PID — Leser des Vertrags ignorieren unbekannte Felder.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "autocue-ma/1"
MODEL_VERSION = "fake-20261116"
MODEL_CREATED = "2026-11-16T02:00:00"
# Kein Modell (Vertrag 1, "model ohne Modell"; Text wie commands/status.py des echten autocue).
NO_MODEL = {"available": False, "version": None, "created": None,
            "warning": "Kein Modell: auf diesem Rechner ist noch keines gebaut und aktiviert"}
DEFAULT_COMMANDS = ("status", "vorschlag", "zurueck", "modell")
ALL_COMMANDS = ("status", "vorschlag", "zurueck", "modell", "einrichten", "lernstand", "lernen", "geraet")
# Reihenfolge wie das echte autocue (commands/__init__.features: erst die
# Kern-Faehigkeiten, dann die der Befehlsmodule nach Modulnamen).
FEATURES = ["setup/1", "raster/1", "einrichten/1", "geraet/1", "lernen-neu/1", "lernstand/1"]
# Faehigkeit -> Befehl: ein per FAKE_AUTOCUE_UNKNOWN unbekannter Befehl fehlt
# auch in features (Vertrag 1: nur erfolgreich registrierte Befehle).
FEATURE_COMMANDS = {"einrichten/1": "einrichten", "lernen-neu/1": "lernen", "lernstand/1": "lernstand",
                    "geraet/1": "geraet"}
# geraet (Vertrag 3.4): Beispielwerte wie im Vertrag.
DEVICE_GPU = {"name": "NVIDIA Testkarte 12 GB", "memory_bytes": 12884901888, "capability": "8.9"}
# geraet bei "karte_voll": eine Zeile von torch (Beispieltext, nicht gemessen)
CARD_FULL_DETAIL = "OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 MiB."
# Rueckfall auf den Prozessor (FAKE_AUTOCUE_FALLBACK): die Hinweise der
# Komponenten woertlich wie echt (models/crnn.py, models/structnet.py; kurzer
# Grund = erster Satz der Meldung von torch, fitcontrol.short_reason).
MEMORY = "speicher_reicht_nicht"
FALLBACK_REASON = "CUDA out of memory"
FIT_NOTE = "{name}: Grafikspeicher reicht nicht ({reason}); die Komponente wurde einmal auf der CPU gerechnet"
MOVED_NOTE = ("{name}: Grafikspeicher reichte bei der Bewertung nicht ({reason}); die Komponente hat ab da auf "
              "der CPU gerechnet")
# Modus -> (Komponenten, die im Training zurueckfallen; Komponenten, die in der Bewertung umziehen)
FALLBACK_MODES = {"training": (("crnn", "structnet"), ()), "bewertung": ((), ("crnn",)),
                  "gemischt": (("crnn",), ("structnet",))}
EXIT_BY_REASON = {
    "ok": 0, "nicht_faellig": 0, "gpu_belegt": 0,
    "abgebrochen": 1, "stopdatei": 1, "ausgabe_geschlossen": 1, "fehler": 1,
    "aufruffehler": 2, "serato_laeuft": 3, "kein_modell": 4, "sperre_belegt": 5, "laeuft_schon": 5,
    "ledger_fehler": 6, "maschine_nicht_freigegeben": 7,
    "voraussetzung_fehlt": 8, "nicht_unterstuetzt": 8, "library_fehlt": 8, "library_ungeeignet": 8,
    "fremd_beschrieben": 8,
}
REASON_BY_EXIT = {0: "ok", 1: "fehler", 2: "aufruffehler", 3: "serato_laeuft", 4: "kein_modell",
                  5: "sperre_belegt", 6: "ledger_fehler", 7: "maschine_nicht_freigegeben",
                  8: "voraussetzung_fehlt"}
EARLY_REASONS = frozenset({"serato_laeuft", "kein_modell", "sperre_belegt", "ledger_fehler",
                           "maschine_nicht_freigegeben", "aufruffehler", "laeuft_schon",
                           "voraussetzung_fehlt", "nicht_unterstuetzt", "library_fehlt",
                           "library_ungeeignet", "fremd_beschrieben"})
ENV_KEYS = ("PYTHONPATH", "PYTHONIOENCODING", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
            "AUTOCUE_LIBRARY", "CUDA_VISIBLE_DEVICES", "AUTOCUE_THREADS", "COMPUTERNAME",
            "MUSICAUTOMATE_TEST_MARKER", "PATH")
# Ausgeschlossene Genre-Ordner wie echt (library.EXCLUDED_FOLDERS /
# OWNER_EXCLUDED_FOLDERS, Paket A9): "samples" auf jedem Rechner, die Ordner
# der Besitzerdatei nur auf einem Rechner der Freigabeliste (excluded_folders). Der
# Fake liest keine Besitzerdatei: OWNER_EXCLUDED_FOLDERS ist der Wert der
# neutralen Testdatei (tests/conftest.py TEST_OWNER). Das alte autocue
# (FAKE_AUTOCUE_OLD) nimmt wie bisher jeden Pfadteil mit einem der alten Namen aus.
EXCLUDED_FOLDERS = ("samples",)
OWNER_EXCLUDED_FOLDERS = ("Eigenbau",)
OLD_EXCLUDED_FOLDERS = ("samples", "eigenbau")
RUNS_SHOWN = 5  # status ohne --mit-ledger: die juengsten 5 Laeufe
SOURCE_LISTE = "liste"
SOURCE_LEDGER = "ledger"
DEFAULT_LIBRARY = "C:/Users/owner/Music/Library"
# Wie state.ALLOWED_MACHINES des echten autocue (Vertrag 1: machine_allowed =
# Rechner in dieser Liste ODER eingerichtet); FAKE_AUTOCUE_ALLOWED uebersteuert.
ALLOWED_MACHINES = ("STUDIOPC",)
# Abhaengigkeiten des mitgelieferten autocue (Vertrag 3.2, "missing").
PACKAGES = ("numpy", "scipy", "scikit-learn", "joblib", "threadpoolctl", "mutagen", "torch")
AUDIO_SUFFIXES = (".flac", ".m4a", ".wav", ".aif", ".aiff", ".ogg", ".opus", ".alac", ".aac", ".wma")
NAMED_CLASSES = ("last 32", "last 24", "last 16")
FACTORY_NAMED = {"last 32": 400, "last 24": 120, "last 16": 80}
PHASES = (("scan", "tracks"), ("merkmale", "tracks"), ("training", "komponenten"),
          ("bewertung", "tracks"), ("speichern", "schritte"))
# Wortlaut wie das echte autocue (commands/status.py, predict.py, cli.py) —
# MusicAutomate erkennt bekannte Fehlertexte und uebersetzt sie; ein
# erfundener Text ("Tags nicht lesbar") stand sonst in der englischen
# Oberflaeche (Review 29.11.2026).
STATE_MESSAGES = {
    "fehlt": "nicht gefunden",
    "kein_mp3": "keine MP3-Datei – Auto-Cue setzt Cues nur in MP3s",
    "ausserhalb": "liegt nicht in der Bibliothek – wird nie automatisch bearbeitet",
    "ausgeschlossen": "Ordner „{folder}“ wird nicht bearbeitet",
    "fehler": "keine lesbare MP3-Datei (mp3: can't sync to MPEG frame)",
    "schon_bearbeitet": "das Modell hatte hier keine Vorschläge – wird nicht noch einmal versucht",
    "wartet_auf_serato": "kein Beatgrid – erst in Serato analysieren",
    "hat_cues": "hat schon Cues",
    "bereit": "bereit für Cues",
}
# vorschlag: Fehlertexte je Zustand (cli.py _propose, predict.py) und der
# eines abgelehnten Schreibens (FAKE:WRITEFAIL; cli.py _describe bei
# PermissionError, der haeufigste echte Schreibfehler).
VORSCHLAG_FAILURES = {
    "fehlt": "Datei nicht gefunden",
    "kein_mp3": "keine lesbare MP3-Datei",
    "fehler": STATE_MESSAGES["fehler"],
}
NO_LIBRARY_MESSAGE = "keine Bibliothek eingerichtet (in MusicAutomate: Auto-Cue einrichten) – wird nicht bearbeitet"
# vorschlag, vor dem ersten Track abgelehnt (neues autocue): jede gelistete
# Datei steht als nicht_geschrieben mit diesem Grund im Dokument (cli.py).
NOT_PROCESSED = {"maschine_nicht_freigegeben": "nicht bearbeitet: dieser Rechner darf nicht schreiben",
                 "kein_modell": "nicht bearbeitet: kein Modell",
                 "serato_laeuft": "nicht bearbeitet: Serato läuft",
                 "sperre_belegt": "nicht bearbeitet: ein anderer autocue-Lauf schreibt gerade"}
# Feste Meldungstexte wie das echte autocue (Stufe int2; der
# Vertragstest vergleicht sie woertlich, Ziffern/Pfade/Zeiten ausgeblendet).
NOT_SET_UP_SUFFIX = ("(in MusicAutomate: Auto-Cue einrichten): keine Schreibvorgänge, kein Ledger, kein Lernen; "
                     "Probeläufe gehen überall.")  # state.require_machine
SERATO_REFUSAL = ("Serato läuft ({names}). Serato schreibt die Tags geladener Tracks zurück und kann neue Cues "
                  "überschreiben. Bitte Serato beenden (oder --trotz-serato angeben).")  # cli._serato_refusal
WRITE_FAILURE = "Datei ist schreibgeschützt oder in einem anderen Programm geöffnet – nichts geändert"
FAKE_CUES = [
    {"slot": 1, "bar": 1, "ms": 0, "name": "", "score": 0.97},
    {"slot": 2, "bar": 17, "ms": 30000, "name": "", "score": 0.91},
    {"slot": 3, "bar": 33, "ms": 60000, "name": "", "score": 0.88},
    {"slot": 4, "bar": 65, "ms": 120000, "name": "", "score": 0.84},
    {"slot": 5, "bar": 97, "ms": 180000, "name": "last 32", "score": 0.8},
]
LAST32_LOW_SCORE = 0.3
# minimum.examples des echten autocue (Vertrag 3.2: 7, trainset.MINIMUM);
# FAKE_AUTOCUE_MIN_EXAMPLES uebersteuert.
MIN_EXAMPLES = 7
GRID_OFF = {"state": "abweichung", "confidence": "hoch", "from_bar": 122}
GRID_OK = {"state": "ok", "confidence": None, "from_bar": None}
GRID_UNKNOWN = {"state": "unbekannt", "confidence": None, "from_bar": None}
GRID_STATUSES = frozenset({"vorschlag", "geschrieben", "nicht_geschrieben", "kein_vorschlag"})
# --endcues -> end_rule im Dokument (echtes autocue: cli.END_RULES)
END_RULES = {"nie": "never", "gelernt": "model", "immer": "always"}
# counts nennt jeden Zustand bzw. jedes Ergebnis, auch mit 0 (echtes autocue)
STATUS_STATES = ("fehlt", "kein_mp3", "ausserhalb", "ausgeschlossen", "fehler", "schon_bearbeitet",
                 "wartet_auf_serato", "hat_cues", "bereit")
TOOL_STATUSES = ("unveraendert", "korrigiert", "eigene_cues", "entfernt", "zurueckgenommen", "grid_geaendert",
                 "audio_ersetzt", "fehlt", "nicht_lesbar")
UNDO_RESULTS = ("cues_zurueck", "identisch", "schon", "von_dir_geaendert", "fehler")


class UsageError(Exception):
    """Aufruffehler NACH dem Parsen (Exit 2 MIT Dokument)."""


# --------------------------------------------------------------------------- Hilfen


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local_now() -> str:
    """Ortszeit mit Versatz, wie das echte autocue fuer created/finished_at
    (registry._now_text, trainstate.now_text); _now() bleibt fuer "time" (UTC)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _not_set_up(*, long: bool = False, hint: bool = False) -> str:
    """Text zu maschine_nicht_freigegeben wie echt: long = state.require_machine
    (vorschlag/zurueck/modell), hint = lernen --neu, sonst lernen --auto."""
    head = f"Dieser Rechner ({machine_name() or 'ohne Namen'}) ist für autocue nicht eingerichtet"
    if long:
        return f"{head} {NOT_SET_UP_SUFFIX}"
    return f"{head} (in MusicAutomate: Auto-Cue einrichten)" if hint else head


def _unreadable_state_error() -> str | None:
    """strerror, wenn der Zustandsordner da, aber nicht lesbar ist (Rechte 000), sonst None."""
    state = _state_dir()
    if not state:
        return None
    try:
        os.listdir(state)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return exc.strerror or str(exc)
    return None


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip() not in ("", "0")


def _env_list(name: str) -> list[str]:
    return [p.strip() for p in os.environ.get(name, "").split(",") if p.strip()]


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default


def _env_json(name: str):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def old_autocue() -> bool:
    return _env_flag("FAKE_AUTOCUE_OLD")


def _known_commands() -> list[str]:
    default = DEFAULT_COMMANDS if old_autocue() else ALL_COMMANDS
    known = _env_list("FAKE_AUTOCUE_COMMANDS") or list(default)
    unknown = set(_env_list("FAKE_AUTOCUE_UNKNOWN"))
    return [c for c in ALL_COMMANDS if c in known and c not in unknown]


def _key(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _within(path: str | os.PathLike, folder: str | os.PathLike) -> bool:
    child, parent = _key(path), _key(folder).rstrip("\\/")
    return child == parent or child.startswith(parent + os.sep)


def _markers(path: Path) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(65536)
    except OSError:
        return b"FAKE:BROKEN"


def _state_dir() -> str:
    return os.environ.get("FAKE_AUTOCUE_STATE_DIR", "").strip()


def _read_json(path: Path | None) -> dict | None:
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class Output:
    """Klartext auf stdout (nicht mit --json), Fortschritt als JSON-Zeilen
    auf stderr (mit --ergebnis oder --json), wie im Vertrag."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.json = bool(getattr(args, "json", False))
        self.events = self.json or getattr(args, "ergebnis", None) is not None

    def say(self, text: str) -> None:
        if not self.json:
            print(text, flush=True)

    def warn(self, text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    def event(self, event: str, **fields) -> None:
        if self.events:
            sys.stderr.write(json.dumps({"event": event, **fields}, ensure_ascii=True) + "\n")
            sys.stderr.flush()


# --------------------------------------------------------------------------- Ledger


class Ledger:
    def __init__(self) -> None:
        state_dir = _state_dir()
        self.path = Path(state_dir) / "fake_ledger.json" if state_dir else None
        self.data = {"runs": [], "tracks": {}, "no_proposal": [], "seq": 0}
        # Zustandsordner nicht lesbar (wie das echte autocue: ledger_fehler 6
        # bei status und einrichten --pruefen); fehlt die Datei nur: leer.
        self.unreadable: str | None = None
        if self.path is not None:
            try:
                self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except FileNotFoundError:
                pass
            except OSError as exc:
                self.unreadable = f"Ledger nicht lesbar: {self.path} ({exc.strerror or exc})"
            except ValueError:
                pass

    @property
    def state_dir(self) -> str:
        return str(self.path.parent) if self.path is not None else ""

    def track(self, path) -> dict | None:
        return self.data["tracks"].get(_key(path))

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=1))

    def new_run_id(self) -> str:
        base = datetime.now().strftime("%Y%m%d-%H%M%S")
        taken = {r["run"] for r in self.data["runs"]}
        run, n = base, 1
        while run in taken:
            n += 1
            run = f"{base}-{n}"
        return run

    def record(self, run: str, path: str) -> dict:
        self.data["seq"] += 1
        entry = {
            "path": path, "entry": f"fake-{self.data['seq']:04d}", "run": run,
            "written_at": _now(), "cues_written": len(FAKE_CUES),
            "status": "unveraendert", "last_seen": "unveraendert",
        }
        self.data["tracks"][_key(path)] = entry
        return entry

    def tool_status(self, track: dict) -> str:
        if track.get("status") == "zurueckgenommen":
            return "zurueckgenommen"
        path = Path(track["path"])
        if not path.is_file():
            return "fehlt"
        content = _markers(path)
        if b"FAKE:BROKEN" in content:
            return "nicht_lesbar"
        if b"FAKE:REMOVED" in content:
            return "entfernt"
        if b"FAKE:CHANGED" in content:
            return "korrigiert"
        return "unveraendert"

    def tool_object(self, track: dict) -> dict:
        status = self.tool_status(track)
        changes = {"moved": 0, "added": 0, "deleted": 0, "renamed": 0, "nudged": 0}
        if status == "korrigiert":
            changes["moved"] = 1
        elif status == "entfernt":
            changes["deleted"] = track["cues_written"]
        return {
            "entry": track["entry"], "run": track["run"], "written_at": track["written_at"],
            "model_version": MODEL_VERSION, "end_rule": "never", "grid_source": "serato",
            "cues_written": track["cues_written"], "status": status,
            "label": status == "korrigiert", "changes": changes,
        }

    def tracked_paths(self) -> list[str]:
        """Pfade aller Tool-Tracks in Ledger-Reihenfolge (wie
        autocue.corrections.tracked_paths: je Pfad der aktuelle Eintrag)."""
        return [str(track["path"]) for track in self.data["tracks"].values()]

    def runs(self, limit: int | None = RUNS_SHOWN) -> list[dict]:
        out = []
        chosen = self.data["runs"] if limit is None else self.data["runs"][-limit:]
        for run in reversed(chosen):
            tracks = [self.data["tracks"].get(_key(p)) for p in run["paths"]]
            # Wie das echte autocue (commands/status.py NOT_UNDOABLE, E2E 22.11.2026):
            # korrigiert ist NICHT zuruecknehmbar — zurueck laesst einen von dir
            # korrigierten Track stehen (von_dir_geaendert).
            undoable = sum(1 for t in tracks if t is not None
                           and self.tool_status(t) == "unveraendert")
            out.append({"run": run["run"], "finished_at": run["finished_at"],
                        "origin": run["origin"], "written": len(run["paths"]),
                        "undoable": undoable})
        return out


class WriteLock:
    """Schreibsperre im FAKE_AUTOCUE_STATE_DIR (ohne die Variable: keine).
    OS-Sperre auf ein Byte der Sperrdatei — faellt mit dem Prozess, auch
    wenn er abgewuergt wird."""

    def __init__(self, state_dir: str, purpose: str = "autocue") -> None:
        self.path = Path(state_dir) / "fake_write.lock" if state_dir else None
        self.purpose = purpose
        self._fh = None

    @property
    def info_path(self) -> Path | None:
        return None if self.path is None else self.path.with_name(self.path.name + ".info")

    def holder(self) -> dict | None:
        """Inhaber der Sperre (wie echt locks.FileLock.holder, aus der .info-Datei)."""
        found = _read_json(self.info_path) if self.info_path is not None and self.info_path.is_file() else None
        return found if isinstance(found, dict) else None

    def busy_text(self) -> str:
        """Wortlaut wie echt (locks._busy_text)."""
        holder = self.holder()
        if not holder:
            return f"Sperre belegt: {self.path} (ein anderer autocue-Vorgang läuft gerade; Inhaber unbekannt)"
        try:
            since = f", seit {datetime.fromisoformat(str(holder.get('started'))).astimezone():%d.%m.%Y %H:%M:%S}"
        except ValueError:
            since = f", seit {holder.get('started')}" if holder.get("started") else ""
        host = f" auf {holder['host']}" if holder.get("host") else ""
        return (f"Sperre belegt: {holder.get('purpose') or 'autocue'} (PID {holder.get('pid', '?')}{host}{since}) "
                "– bitte warten, bis er fertig ist")

    def acquire(self) -> bool:
        if self.path is None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:  # pragma: no cover - die Suite laeuft unter Windows
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        try:  # Inhaber fuer andere Leser (wie echt: <sperre>.info)
            _atomic_write(self.info_path, json.dumps({"pid": os.getpid(), "host": machine_name(),
                                                      "purpose": self.purpose, "started": _now(),
                                                      "command": " ".join(sys.argv)}))
        except OSError:
            pass
        return True


SURROGATE_MESSAGE = "bereit für Cues (Name: A\ud800 - B\udcff)"


def _escape_surrogates(text: str) -> str:
    """Ein einzelnes Surrogat als \\udXXX (wie autocue/surrogates.py
    EscapingWriter): gueltiges UTF-8-JSON, json.loads gibt es zurueck."""
    return "".join(f"\\u{ord(c):04x}" if 0xD800 <= ord(c) <= 0xDFFF else c for c in text)


def _atomic_write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- Einrichtung (setup)


def machine_name() -> str:
    raw = os.environ.get("FAKE_AUTOCUE_MACHINE", "").strip() or os.environ.get("COMPUTERNAME", "").strip()
    return (raw or "HOST").upper()


def _allowed_list() -> list[str]:
    return [m.upper() for m in (_env_list("FAKE_AUTOCUE_ALLOWED") or list(ALLOWED_MACHINES))]


def _in_allowed_list(machine: str) -> bool:
    allowed = _allowed_list()
    return "*" in allowed or machine in allowed


def default_library() -> str:
    return os.environ.get("FAKE_AUTOCUE_DEFAULT_LIBRARY", "").strip() or DEFAULT_LIBRARY


def _setup_path() -> Path | None:
    state = _state_dir()
    return Path(state) / "fake_einrichtung.json" if state else None


def _unusable_setup(path: Path, detail: str) -> str:
    """Wie echt (settings._unusable)."""
    return (f"Die Einrichtungsdatei {path} ist unbrauchbar ({detail}) – dieser Rechner gilt als nicht eingerichtet "
            "(in MusicAutomate: Auto-Cue einrichten).")


def _einrichtung() -> tuple[dict | None, str | None]:
    """(gueltige Einrichtung dieses Rechners, Warnung)."""
    path = _setup_path()
    if path is not None and (error := _unreadable_state_error()):
        # wie echt (settings.read_setup): die Datei liess sich nicht lesen
        return None, (f"Die Einrichtungsdatei {path} ist unbrauchbar (nicht lesbar: {error}) – dieser Rechner "
                      "gilt als nicht eingerichtet (in MusicAutomate: Auto-Cue einrichten).")
    if path is None or not path.exists():
        return None, None
    # wie echt (settings.read_setup, _unusable): fester Text bis zum Detail (Stufe fein F6.3)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        return None, _unusable_setup(path, f"nicht lesbar: {getattr(exc, 'strerror', None) or exc}")
    except ValueError as exc:
        return None, _unusable_setup(path, f"kein gültiges JSON: {exc}")
    if not isinstance(data, dict):
        return None, _unusable_setup(path, "kein JSON-Objekt")
    if not isinstance(data.get("library_root"), str) or not data["library_root"].strip():
        return None, _unusable_setup(path, "Feld library_root fehlt oder ist leer")
    if str(data.get("machine", "")).upper() != machine_name():
        return None, (f"Die Einrichtungsdatei {path} gehört zum Rechner {data.get('machine')}, nicht zu "
                      f"{machine_name() or 'diesem Rechner'} – dieser Rechner gilt als nicht eingerichtet "
                      "(in MusicAutomate: Auto-Cue einrichten).")
    return data, None


def effective_library() -> tuple[str | None, str | None]:
    """(wirksame Library-Wurzel, library_source)."""
    env = os.environ.get("FAKE_AUTOCUE_LIBRARY", "").strip()
    if env:
        return env, "umgebung"
    if old_autocue():
        return None, None
    found, _warning = _einrichtung()
    if found is not None:
        return found["library_root"], "einrichtung"
    explicit = [m for m in _allowed_list() if m != "*"]
    if machine_name() in explicit:
        return default_library(), "altvorgabe"
    return None, None


def setup_object() -> dict:
    found, warning = _einrichtung()
    machine = machine_name()
    root, source = effective_library()
    protected = [root] if root else []
    protected.append(str(Path(default_library()).parent).replace("\\", "/"))
    return {"done": found is not None, "machine": machine,
            "machine_allowed": _in_allowed_list(machine) or found is not None,
            "library_root": root, "library_source": source, "protected": protected, "warning": warning}


def machine_allowed() -> bool:
    if old_autocue():
        return True
    return bool(setup_object()["machine_allowed"])


def foreign_library(library: str | os.PathLike) -> bool:
    """Vertrag 3.3 Punkt 4a: auf einem Rechner ausserhalb der Freigabeliste ist
    die Library die Altvorgabe der Besitzerdatei oder liegt darin."""
    explicit = [m for m in _allowed_list() if m != "*"]
    if not explicit or machine_name() in explicit:
        return False
    return _within(library, default_library())


def code_dir() -> str:
    return str(Path(__file__).resolve().parent.parent)


def unsuitable_reason(library: str | os.PathLike, ergebnis: str | os.PathLike | None) -> str | None:
    """Text, wenn die Library Zustandsordner, Code-Ordner oder --ergebnis enthaelt."""
    state = _state_dir()
    held = [("den Zustandsordner", state), ("den Code-Ordner", code_dir())]
    if ergebnis is not None:
        held.append(("die Ergebnisdatei", str(ergebnis)))
    for what, path in held:  # Wortlaut wie echt (commands/einrichten.library_problem)
        if path and _within(path, library):
            return (f"Die Library {library} enthält {what} {path}; autocue legt dort nichts an – "
                    "bitte den Ordner wählen, der nur die Musik enthält")
    return None


def missing_packages() -> list[str]:
    return _env_list("FAKE_AUTOCUE_MISSING")


# --------------------------------------------------------------------------- Modelle + Lernlauf


class Training:
    """fake_train.json: laufender Lauf ("current"), letzter Ausgang ("last"),
    gebaute Staende ("models"), der aktive ("active"; None = Werksmodell), der
    vorher aktive ("previous") und jedes Umschalten ("switched_to")."""

    def __init__(self) -> None:
        state = _state_dir()
        self.path = Path(state) / "fake_train.json" if state else None
        self.data = {"current": None, "last": None, "models": [], "active": None}
        # Wie das echte autocue (trainstate.py): ein unlesbarer Lernzustand
        # gibt learning.state "fehler" mit detail (Vertrag 5).
        self.broken: str | None = None
        # Zustandsordner selbst nicht lesbar (echt: die Probe der Lernsperre
        # scheitert): learning "fehler", lernstand und lernen --abbrechen
        # enden mit ledger_fehler 6 (Vertrag 5).
        self.unreadable: str | None = None
        if self.path is not None:
            try:
                found = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                found = None
            except IsADirectoryError as exc:
                found = None
                self.broken = f"Lernzustand {self.path} ist nicht lesbar ({type(exc).__name__}: {exc})"
            except OSError as exc:
                found = None
                self.unreadable = str(exc)
                self.broken = f"Lernzustand nicht lesbar: {exc}"
            except ValueError as exc:
                found = None
                self.broken = f"Lernzustand {self.path} ist nicht lesbar ({type(exc).__name__}: {exc})"
            if isinstance(found, dict):
                self.data.update(found)

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=1))

    @property
    def running(self) -> dict | None:
        return self.data.get("current")

    def pointer_problem(self) -> str | None:
        """Wie echt (registry.read_pointer): models/current.json da, aber kein
        JSON -> der Grund, sonst None. Die Attrappe fuehrt den Zeiger in
        fake_train.json und schreibt die Datei nie; nur Tests legen sie kaputt
        an (Stufe int2). Dann ist kein gebautes Modell
        aktiv (Werksmodell bzw. keines), und "activated" ist false."""
        state = _state_dir()
        if not state:
            return None
        pointer = Path(state) / "models" / "current.json"
        try:
            json.loads(pointer.read_text(encoding="utf-8"))
        except OSError:  # fehlt (der Normalfall) bzw. Zustandsordner unlesbar: siehe model()
            return None
        except ValueError as exc:
            return f"{pointer} ist beschädigt ({exc})"
        return None

    def model(self) -> dict:
        """model-Objekt des Umschlags (neues autocue)."""
        problem = self.pointer_problem()
        active = None if problem else self.data.get("active")
        if active:
            built = next((m for m in self.data["models"] if m.get("version") == active), None)
            out = {"available": True, "version": active,
                   "created": (built or {}).get("created") or MODEL_CREATED, "warning": None}
            named = (built or {}).get("named")
            if isinstance(named, dict):
                out["named"] = named
            return out
        if not factory_available():
            if problem:  # wie echt (registry._fallback_text, status.no_model_text)
                return {**NO_MODEL, "warning": f"{NO_MODEL['warning']} ({problem} – es ist kein Modell aktiv "
                                               "(kein Werksmodell auf diesem Rechner).)"}
            error = _unreadable_state_error()
            if error is None:
                return dict(NO_MODEL)
            pointer = Path(_state_dir()) / "models" / "current.json"  # wie echt (registry.read_pointer)
            return {**NO_MODEL, "warning": f"{NO_MODEL['warning']} ({pointer} nicht lesbar ({error}) – es ist "
                                           "kein Modell aktiv (kein Werksmodell auf diesem Rechner).)"}
        out = {"available": True, "version": factory_version(), "created": MODEL_CREATED,
               "warning": f"{problem} – es gilt das Werksmodell {factory_version()}." if problem else None}
        named = os.environ.get("FAKE_AUTOCUE_NAMED", "").strip()
        if named.lower() != "none":
            value = _env_json("FAKE_AUTOCUE_NAMED")
            out["named"] = value if isinstance(value, dict) else dict(FACTORY_NAMED)
        return out

    def versions(self) -> list[str]:
        found = [factory_version()] if factory_available() else []
        return found + [m["version"] for m in self.data["models"]]

    def active_version(self) -> str | None:
        """Die aktive Version (gebaut oder Werksmodell), None = kein Modell."""
        built = None if self.pointer_problem() else self.data.get("active")
        return built or (factory_version() if factory_available() else None)

    def version_doc(self, version: str) -> dict:
        """Ein Eintrag von "versions" wie beim echten autocue (commands/modell.py _version_doc)."""
        built = next((m for m in self.data["models"] if m.get("version") == version), None)
        state = _state_dir()
        return {"id": version, "status": "accepted" if built else "factory",
                "created": (built or {}).get("created") or MODEL_CREATED, "parent": None,
                "n_train": 8 if built else None, "cv_exact": None,
                "path": str(Path(state) / "models" / version) if state else None,
                "active": version == self.active_version(),
                "previous": version == self.data.get("previous")}

    def start(self, state_dir: str) -> dict:
        run = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.data["current"] = {"run": run, "pid": os.getpid(), "started_at": _local_now(), "polls": 0,
                                "stop": False,
                                "log": str(Path(state_dir) / "train" / "runs" / run / "lauf.log")}
        self.save()
        return self.data["current"]

    def step(self) -> None:
        """Ein lernstand-Aufruf: der laufende Lauf kommt einen Schritt weiter
        bzw. endet."""
        current = self.running
        if current is None:
            return
        current["polls"] = int(current.get("polls", 0)) + 1
        if current.get("stop") and current.get("stop_seen"):
            self._finish("abgebrochen", None)
        elif current.get("stop"):
            current["stop_seen"] = True
        elif current["polls"] >= max(1, _env_int("FAKE_AUTOCUE_TRAIN_POLLS", 3)):
            outcome = os.environ.get("FAKE_AUTOCUE_TRAIN_RESULT", "").strip() or "uebernommen"
            if outcome.startswith("fehler"):
                self._finish("fehler", outcome.partition(":")[2] or "intern")
            else:
                self._finish(outcome, None)
        self.save()

    def _finish(self, result: str, reason: str | None) -> None:
        current = self.data["current"]
        active_before = self.active_version()
        version = self.new_version_id() if result == "uebernommen" else None
        quality = _quality()
        # Das Geraet steht erst ab der Phase training fest (wie in learning());
        # ein Lauf, der davor endet, meldet es nicht (echtes autocue: device null).
        mode = fallback_mode()
        phases = _phases_reached(result, reason, current)
        if mode and result == "fehler" and reason != "unterbrochen":
            phases = self.phase_n()  # wie echt: die Phase, in der der Lauf scheiterte
        reached = phases >= 3
        device, device_problem = train_device() if reached else (None, None)
        built = "Neues Modell aus 8 Tracks gebaut (noch nicht aktiv)."
        if mode:
            fit, moved = FALLBACK_MODES[mode]
            device = "cuda" if reached else None
            # einmal gesetzt, bleibt der Wert bis last - gleich, wie der Lauf endet (Vertrag 5)
            device_problem = MEMORY if (fit and reached) or (moved and phases >= 4) else None
            notes = fallback_notes(fit, moved) if result == "uebernommen" else None
            if notes:  # wie echt (train.py _phases): last.message nur bei "uebernommen"
                built += " " + notes
        # Texte woertlich wie echt (Stufe int2): train.py
        # execute (abgebrochen, intern), _scan (zu_wenig_beispiele), _phases
        # (voraussetzung_fehlt), trainstate.INTERRUPTED_TEXT (unterbrochen).
        minimum = _env_int("FAKE_AUTOCUE_MIN_EXAMPLES", MIN_EXAMPLES)
        # echt steht der Satz nur unter der Mindestmenge: erzwungen nennt er
        # hoechstens minimum - 1 (Stufe fein F6.10)
        examples = max(0, min(_library_examples(), minimum - 1)) if reason == "zu_wenig_beispiele" else 10
        messages = {"uebernommen": built,
                    "abgebrochen": "Lernlauf abgebrochen – nichts übernommen.",
                    "fehler": {"zu_wenig_beispiele": f"Zu wenige Lernbeispiele: {examples} (mindestens {minimum}).",
                               "unterbrochen": "Lernlauf wurde unterbrochen",
                               # Beispiel-Paket, wenn FAKE_AUTOCUE_MISSING keines nennt
                               "voraussetzung_fehlt": f"Es fehlt: {', '.join(missing_packages() or ['numpy'])}",
                               }.get(reason or "", "Lernlauf mit internem Fehler beendet (siehe lauf.log)")}
        if reason == "unterbrochen":
            # wie echt (trainstate.interrupted_last): ein hart beendeter Lauf
            # hinterlaesst nur, was status.json waehrend des Laufs trug
            self.data["last"] = {"run": current["run"], "finished_at": _local_now(), "result": result, "reason": reason,
                                 "activated": False, "version": None, "message": messages["fehler"],
                                 "device": device, "device_problem": device_problem}
            self.data["current"] = None
            return
        self.data["last"] = {
            "run": current["run"], "finished_at": _local_now(), "result": result, "reason": reason,
            "activated": False, "version": version, "message": messages.get(result, result),
            "examples": examples, "trained": 8, "held_out": 2,
            "named": {"last 32": 6, "last 24": 0, "last 16": 0},
            "skipped_files": 0, "device": device, "device_problem": device_problem, "duration_s": 60.0,
            # Vertrag 5: nur durchlaufene Phasen; Sekunden als float wie echt
            # (train.py: round(..., 3)). Beispielwerte, nicht gemessen.
            "phases_s": {name: 12.0 for name, _unit in PHASES[:phases]},
            "active_before": ({"version": active_before, "quality": None} if active_before else None),
            "quality": quality if result == "uebernommen" else None,
        }
        if version is not None:
            self.data["models"].append({"version": version, "created": _local_now(),
                                        "named": self.data["last"]["named"]})
        self.data["current"] = None

    def new_version_id(self) -> str:
        """Wie das echte autocue (registry.new_version_id): v-JJJJMMTT-HHMM, ist
        die Minute schon vergeben, die naechste."""
        taken = {m.get("version") for m in self.data["models"]}
        moment = datetime.now()
        while (version := f"v-{moment:%Y%m%d-%H%M}") in taken:
            moment += timedelta(minutes=1)
        return version

    def with_activation(self, last):
        """Wie das echte autocue (trainstate._with_activation, Vertrag 5): ein
        gebauter Stand ("uebernommen" mit Version) ist "activated", sobald er
        schon einmal eingeschaltet war — aktiv, "previous" oder irgendwann
        umgeschaltet (switched_to = die model_switched-Ereignisse)."""
        if not isinstance(last, dict) or last.get("result") != "uebernommen" or last.get("activated") is True:
            return last
        version = last.get("version")
        if not isinstance(version, str) or not version:
            return last
        if self.pointer_problem():  # wie echt: Zeiger unlesbar -> false, das Ledger wird nicht gefragt
            return {**last, "activated": False}
        ever = (version in (self.data.get("active"), self.data.get("previous"))
                or version in (self.data.get("switched_to") or []))
        return {**last, "activated": ever}

    def phase_n(self) -> int:
        """Die Phase (1..5), die lernstand fuer den laufenden Lauf zeigt."""
        return self.position()[0]

    def _fallback_state(self, mode: str, index: int, fresh: bool, known: bool,
                        detail: str | None) -> tuple[str | None, str | None, str | None]:
        """(device, device_problem, detail) eines laufenden Laufs mit Rueckfall
        wie echt (train.py _restart, _moved, _training): device_problem wechselt
        von null auf speicher_reicht_nicht, sobald eine Komponente im Training
        neu anfaengt (detail "crnn: neu ohne Grafikkarte", danach jede
        Epochen-Zeile mit dem Zusatz) bzw. erst in der Bewertung (spaetestens
        mit dem naechsten Schritt, detail ohne Zusatz); am Ende der
        Trainingsphase traegt detail die Hinweise zum Training."""
        fit, moved = FALLBACK_MODES[mode]
        per_phase = max(1, _env_int("FAKE_AUTOCUE_PHASE_POLLS", 1))
        step = int((self.running or {}).get("polls", 0)) % per_phase
        # ab 4 Abfragen je Phase rechnet die erste Komponente zuerst mit der
        # Karte (device cuda, device_problem null, detail = ihr Name wie echt
        # bei ComponentStart), erst die naechste Abfrage zeigt den Neuanfang
        before_restart = index == 2 and not fresh and per_phase >= 4 and step == 1
        problem = MEMORY if (fit and known and not before_restart) or \
            (moved and (index > 3 or (index == 3 and not fresh))) else None
        if index == 2 and not fresh:
            if per_phase >= 3 and step == per_phase - 1:
                detail = notes_text([FIT_NOTE.format(name=n, reason=FALLBACK_REASON) for n in fit])
            elif before_restart:
                detail = "crnn"
            elif fit and step <= (2 if per_phase >= 4 else 1):
                detail = f"{fit[0]}: neu ohne Grafikkarte"
            elif fit:
                detail = f"{fit[0]}: neu ohne Grafikkarte, Epoche 1 von 2"
        return ("cuda" if known else None), problem, detail

    def position(self) -> tuple[int, bool]:
        """(Phase 1..5, am Anfang der Phase?) des laufenden Laufs. Standard:
        jeder lernstand eine Phase, am Anfang steht nur der Start.
        FAKE_AUTOCUE_PHASE_POLLS=2: jede Phase zwei lernstand lang, erst am
        Anfang (done 0, total null - wie echt zu Beginn JEDER Phase,
        train.py _timed), dann mit Zahl (Stufe int2)."""
        polls = int((self.running or {}).get("polls", 0))
        per_phase = _env_int("FAKE_AUTOCUE_PHASE_POLLS", 1)
        if per_phase >= 2:
            return min(polls // per_phase + 1, len(PHASES)), polls % per_phase == 0
        return min(max(polls, 1), len(PHASES)), polls == 0

    def learning(self, *, idle: bool = False) -> dict:
        """learning-Objekt im neuen Schema (Vertrag 5); idle: das leere Objekt,
        mit dem das echte autocue ein Dokument beginnt (trainstate.IDLE)."""
        current = None if idle else self.running
        out = {"state": "bereit", "auto": False, "trusted_new": 0, "threshold": None, "due": False,
               "pid": None, "run": None, "stop_requested": False, "device": None, "device_problem": None,
               "phase": None, "phase_n": None, "phase_total": len(PHASES), "unit": None,
               "done": None, "total": None, "detail": None, "started_at": None,
               "phase_started_at": None, "eta_s": None, "log": None,
               "last": None if idle else self.with_activation(self.data.get("last"))}
        if idle:
            return out
        if self.broken is not None:
            out.update(state="fehler", detail=self.broken, last=None)
            return out
        if current is None:
            return out
        # Am Anfang einer Phase (direkt nach dem Start; mit
        # FAKE_AUTOCUE_PHASE_POLLS=2 jeder): wie echt done 0, total null (Stufe
        # int2); im Training auch noch kein Geraet (echt setzt
        # _decide_device es zusammen mit total).
        n, fresh = self.position()
        index = n - 1
        phase, unit = PHASES[index]
        known = index > 2 or (index == 2 and not fresh)
        device, device_problem = train_device() if known else (None, None)
        detail = None
        if phase == "training" and not fresh:
            detail = "crnn: Epoche 1 von 2"
        mode = fallback_mode()
        if mode:
            device, device_problem, detail = self._fallback_state(mode, index, fresh, known, detail)
        out.update(state="laeuft", pid=current.get("pid"), run=current.get("run"),
                   stop_requested=bool(current.get("stop")), device=device, device_problem=device_problem,
                   phase=phase, phase_n=index + 1, unit=unit, done=0 if fresh else 3, total=None if fresh else 10,
                   detail=detail,
                   started_at=current.get("started_at"), phase_started_at=current.get("started_at"),
                   log=current.get("log"))
        return out


def _library_examples() -> int:
    """Lernbeispiele der wirksamen Library, vereinfacht: MP3s mit FAKE:CUES
    (fuer die Zahl in "Zu wenige Lernbeispiele: n (mindestens m).")."""
    library, _source = effective_library()
    if not library or not Path(library).is_dir():
        return 0
    return sum(1 for path in Path(library).rglob("*.mp3") if b"FAKE:CUES" in _markers(path))


def _phases_reached(result: str, reason: str | None, current: dict | None = None) -> int:
    """Wie viele Phasen ein Lauf mit diesem Ausgang durchlaufen hat (fuer last.phases_s).
    Abgebrochen: bis zur Phase, die lernstand beim Abbruch zeigte (stop_phase_n;
    Stufe int2 - vorher immer 2, echt waren es 3)."""
    if result == "uebernommen":
        return len(PHASES)
    if result == "abgebrochen":
        return int((current or {}).get("stop_phase_n") or 2)
    if reason == "zu_wenig_beispiele":
        return 1
    return min(max(int((current or {}).get("polls", 0)), 2), len(PHASES)) if reason == "unterbrochen" else 2


def fallback_mode() -> str | None:
    """FAKE_AUTOCUE_FALLBACK (training | bewertung | gemischt); cuda +
    speicher_reicht_nicht ueber FAKE_AUTOCUE_TRAIN_DEVICE* gilt als training."""
    mode = os.environ.get("FAKE_AUTOCUE_FALLBACK", "").strip().lower()
    if mode in FALLBACK_MODES:
        return mode
    if train_device() == ("cuda", MEMORY):
        return "training"
    return None


def notes_text(notes: list[str]) -> str | None:
    """Wie echt (train.notes_text): die Hinweise als Saetze, None ohne einen."""
    return " ".join(note if note.endswith(".") else f"{note}." for note in notes) or None


def fallback_notes(fit: tuple[str, ...], moved: tuple[str, ...]) -> str | None:
    """Die Hinweise eines fertigen Laufs (EnsembleModel.notes: erst die des
    Trainings, dann die der Bewertung) als Saetze."""
    return notes_text([FIT_NOTE.format(name=n, reason=FALLBACK_REASON) for n in fit]
                      + [MOVED_NOTE.format(name=n, reason=FALLBACK_REASON) for n in moved])


def train_device() -> tuple[str, str | None]:
    """(device, device_problem) eines Lernlaufs (FAKE_AUTOCUE_TRAIN_DEVICE*)."""
    device = os.environ.get("FAKE_AUTOCUE_TRAIN_DEVICE", "").strip() or "cpu"
    problem = os.environ.get("FAKE_AUTOCUE_TRAIN_DEVICE_PROBLEM", "").strip() or (
        "keine_karte" if device == "cpu" else None)
    return device, problem


def factory_version() -> str:
    return os.environ.get("FAKE_AUTOCUE_MODEL_VERSION", "").strip() or MODEL_VERSION


def factory_available() -> bool:
    """Gibt es ein Werksmodell? Wie beim echten autocue (paths.py, Datenwurzel):
    nur auf einem Rechner der Freigabeliste ("*" zaehlt
    nicht) liegt es im Datenordner — jeder andere Rechner hat keines, bis er
    ein eigenes gebaut UND eingeschaltet hat (Vertrag 8, Zeile N/E).
    FAKE_AUTOCUE_NO_MODEL=1 nimmt es auch dort weg."""
    if _env_flag("FAKE_AUTOCUE_NO_MODEL"):
        return False
    return machine_name() in [m for m in _allowed_list() if m != "*"]


def _quality() -> dict | None:
    raw = os.environ.get("FAKE_AUTOCUE_QUALITY", "").strip()
    if raw.lower() == "none":
        return None
    value = _env_json("FAKE_AUTOCUE_QUALITY")
    if isinstance(value, dict):
        return value
    # delta_f1 null: 2 zurueckgehaltene Tracks sind zu wenige (echt:
    # train.DELTA_MIN_TRACKS = 4; Stufe int2). Mit Spanne: FAKE_AUTOCUE_QUALITY.
    return {"precision": 0.62, "recall": 0.55, "f1": 0.58, "n_tracks": 2, "n_cues": 12,
            "proposed_per_track": 5.0, "cues_per_track": 6.0,
            "baseline": {"precision": 0.41, "recall": 0.37, "f1": 0.39},
            "delta_f1": None}


# --------------------------------------------------------------------------- Zustand einer Datei


def folder_key(name: str) -> str:
    """Wie echt (library.folder_key): ohne Gross/Klein, Leerzeichen, "-" und "_"."""
    return re.sub(r"[\s_-]", "", name.lower())


def excluded_folders() -> tuple[str, ...]:
    """Wie echt (library.excluded_folders): OWNER_EXCLUDED_FOLDERS nur auf einem Rechner
    der Freigabeliste (ALLOWED_MACHINES bzw. FAKE_AUTOCUE_ALLOWED ohne "*" - ein
    eingerichteter Rechner zaehlt nicht), Rechnername bei jedem Aufruf."""
    if machine_name() in [m for m in _allowed_list() if m != "*"]:
        return EXCLUDED_FOLDERS + OWNER_EXCLUDED_FOLDERS
    return EXCLUDED_FOLDERS


def genre_folder(p: Path, root: str | os.PathLike | None) -> str:
    """Der Genre-Ordner einer Datei wie echt: in der Library der erste Ordner
    unter der Wurzel ("" direkt in der Wurzel; library.scan_track, status.py
    file_state), ausserhalb der Ordner, der die Datei haelt (predict.scan_file)."""
    if root and _within(p, root) and _key(p) != _key(root):
        relative = Path(os.path.relpath(os.path.abspath(p), os.path.abspath(root))).parts
        return relative[0] if len(relative) > 1 else ""
    return Path(p).parent.name


def _excluded_folder(p: Path, root: str | os.PathLike | None = None) -> str:
    """Der ausgeschlossene Genre-Ordner der Datei, wie er heisst (fuer die
    message), sonst "". EINE Regel fuer status, vorschlag und einrichten
    --pruefen; root None = die wirksame Library."""
    if old_autocue():
        return next((part for part in p.parent.parts if part.lower() in OLD_EXCLUDED_FOLDERS), "")
    folder = genre_folder(p, effective_library()[0] if root is None else root)
    keys = {folder_key(name) for name in excluded_folders()}
    return folder if folder and folder_key(folder) in keys else ""


def classify(path: str, ledger: Ledger) -> dict:
    p = Path(path)
    item = {"path": str(p), "exists": p.is_file(), "state": "bereit", "grid": False,
            "cues": 0, "provenance": None, "tool": None}
    track = ledger.track(p)
    if track is not None:
        item["tool"] = ledger.tool_object(track)

    def done(state: str) -> dict:
        item["state"] = state
        item["message"] = STATE_MESSAGES[state].replace("{folder}", _excluded_folder(p))
        return item

    if not p.is_file():
        return done("fehlt")
    if p.suffix.lower() != ".mp3":
        return done("kein_mp3")
    library, _source = effective_library()
    if library and not _key(p).startswith(_key(library).rstrip("\\/") + os.sep):
        return done("ausserhalb")
    if not library and not old_autocue():
        # Neues autocue ohne Library (ein Rechner vor der Einrichtung): nichts
        # liegt darin, jede Datei ist "ausserhalb" (echtes autocue, status.py).
        done("ausserhalb")
        item["message"] = NO_LIBRARY_MESSAGE
        return item
    if _excluded_folder(p):
        return done("ausgeschlossen")
    content = _markers(p)
    if b"FAKE:BROKEN" in content:
        return done("fehler")
    if b"FAKE:SURROGATE" in content:
        done("bereit")
        item["message"] = SURROGATE_MESSAGE
        return item
    item["grid"] = b"FAKE:NOGRID" not in content
    tool_state = item["tool"]["status"] if item["tool"] else None
    if b"FAKE:CUES" in content:
        item["cues"], item["provenance"] = 4, "hand"
    if tool_state in ("unveraendert", "korrigiert"):
        item["cues"], item["provenance"] = track["cues_written"], "tool"
    if (b"FAKE:DONE" in content or tool_state in ("zurueckgenommen", "entfernt")
            or _key(p) in ledger.data["no_proposal"]):
        return done("schon_bearbeitet")
    if not item["grid"]:
        return done("wartet_auf_serato")
    if item["cues"]:
        return done("hat_cues")
    return done("bereit")


def proposed_cues(content: bytes) -> list[dict]:
    """Die fuenf Fake-Cues; der fuenfte heisst "last 32" (Marker siehe oben)."""
    cues = [dict(c) for c in FAKE_CUES]
    if b"FAKE:NOLAST32" in content:
        cues[-1]["name"] = ""
    elif b"FAKE:LAST32LOW" in content:
        cues[-1]["score"] = LAST32_LOW_SCORE
    return cues


def grid_check(content: bytes) -> dict:
    if b"FAKE:GRIDOFF" in content:
        return dict(GRID_OFF)
    if b"FAKE:GRIDUNKNOWN" in content:
        return dict(GRID_UNKNOWN)
    return dict(GRID_OK)


# --------------------------------------------------------------------------- Dokument


class Run:
    def __init__(self, command: str, args: argparse.Namespace, out: Output) -> None:
        self.command = command
        self.args = args
        self.out = out
        self.ledger = Ledger()
        self.training = Training()
        self.lock = WriteLock(_state_dir())
        self.entries: list = []
        self.items: list[dict] = []
        self.fields: dict = {}
        self.env_before = {k: os.environ.get(k) for k in ENV_KEYS}
        self.serato_started = False  # FAKE_AUTOCUE_SERATO_AFTER hat gegriffen
        # vorschlag hat das Modell "geladen": model traegt dann path wie echt
        # (cli._loaded_model_doc; Stufe int2, gefunden beim Vergleich von Exit 3)
        self.model_loaded = False
        # Hat dieser Befehl Serato geprueft? vorschlag/zurueck erst, wenn sie
        # schreiben wuerden (echtes autocue: serato.checked, sonst running null).
        self.serato_checked = command not in ("vorschlag", "zurueck")

    @property
    def serato_running(self) -> bool:
        return _env_flag("FAKE_AUTOCUE_SERATO") or self.serato_started

    def model(self) -> dict:
        if old_autocue():
            return {"available": not _env_flag("FAKE_AUTOCUE_NO_MODEL"),
                    "version": None if _env_flag("FAKE_AUTOCUE_NO_MODEL") else factory_version(),
                    "created": MODEL_CREATED, "warning": None}
        return self.training.model()

    def envelope(self, reason: str, exit_code: int, message: str | None) -> dict:
        doc = {
            "schema": SCHEMA, "format": f"autocue-{self.command}/1",
            "reason": reason, "exit": exit_code, "time": _now(),
            "host": (os.environ.get("COMPUTERNAME") or "").upper(),
            "state_dir": self.ledger.state_dir,
            "model": self.model(),
            "serato": {"running": self.serato_running,
                       "processes": ["Serato DJ Pro.exe"] if self.serato_running else []},
        }
        if not old_autocue():
            # Wie das echte autocue: host = der Rechnername, den es sieht
            # (state.machine_name); serato traegt "checked" (False = nicht
            # geprueft, dann running null); modell sieht Serato nicht an.
            doc["host"] = machine_name()
            if self.serato_checked:
                doc["serato"]["checked"] = True
            else:
                doc["serato"] = {"running": None, "processes": [], "checked": False}
            if self.command == "modell":
                del doc["serato"]
            if self.command == "zurueck":
                del doc["model"]  # zurueck sieht das Modell nicht an
            elif self.model_loaded and doc["model"].get("available"):
                doc["model"]["path"] = str(Path(_state_dir() or code_dir()) / "models" / str(doc["model"]["version"]))
            known = set(_known_commands())
            doc["features"] = [f for f in FEATURES if FEATURE_COMMANDS.get(f, "status") in known]
            doc["setup"] = setup_object()
        if message is not None:
            doc["message"] = message
        doc.update(self.fields)
        if self.command == "modell" and not old_autocue():
            doc["versions"] = self.items  # wie das echte autocue: Eintraege unter "versions"
        else:
            doc["files"] = self.items
        doc["fake"] = {
            "argv": sys.argv[1:], "cwd": os.getcwd(), "sys_path": list(sys.path),
            "safe_path": bool(getattr(sys.flags, "safe_path", False)),
            "dont_write_bytecode": bool(sys.dont_write_bytecode),
            "env": self.env_before, "effective_env": {k: os.environ.get(k) for k in ENV_KEYS},
            "entries": self.entries, "pid": os.getpid(), "stdout_encoding": sys.stdout.encoding,
        }
        return doc

    def finish(self, reason: str, exit_code: int | None = None, message: str | None = None) -> int:
        if exit_code is None:
            exit_code = EXIT_BY_REASON.get(reason, 1)
        forced_reason = os.environ.get("FAKE_AUTOCUE_REASON", "").strip()
        forced_exit = os.environ.get("FAKE_AUTOCUE_EXIT", "").strip()
        if forced_reason or forced_exit:
            reason, exit_code = _forced(reason, exit_code, forced_reason, forced_exit)
        self.write_document(self.envelope(reason, exit_code, message))
        if self.args.json:
            print(json.dumps(self.envelope(reason, exit_code, message), ensure_ascii=True), flush=True)
        self.out.say(f"Fertig ({reason}).")
        return exit_code

    def write_document(self, doc: dict) -> None:
        target = getattr(self.args, "ergebnis", None)
        if target is None:
            return
        mode = os.environ.get("FAKE_AUTOCUE_DOCUMENT", "").strip().lower()
        if mode == "none":
            return
        if mode == "invalid":
            text = '{"schema": "autocue-ma/1", kaputt'
        elif mode == "list":
            text = "[]"
        else:
            if mode == "schema2":
                doc["schema"] = "autocue-ma/2"
            text = _escape_surrogates(json.dumps(doc, ensure_ascii=False, indent=1))
        _atomic_write(Path(target), text)

    def stop_requested(self) -> bool:
        stop = getattr(self.args, "stopdatei", None)
        return bool(stop) and not _env_flag("FAKE_AUTOCUE_IGNORE_STOP") and os.path.exists(stop)

    def pause(self) -> None:
        try:
            seconds = float(os.environ.get("FAKE_AUTOCUE_SLEEP_S", "0") or 0)
        except ValueError:
            seconds = 0.0
        if seconds > 0:
            time.sleep(seconds)

    def paths(self) -> list[str]:
        """Positionsargumente plus --dateiliste (Format wie autocue: Zeile =
        Pfad oder JSON-Objekt mit "path"; # und Leerzeilen zaehlen nicht)."""
        found = [str(p) for p in getattr(self.args, "paths", None) or []]
        self.entries.extend(found)
        listing = getattr(self.args, "dateiliste", None)
        if listing is None:
            return found
        try:
            text = Path(listing).read_bytes().decode("utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise UsageError(f"Dateiliste nicht lesbar: {listing} ({exc})") from None
        for number, line in enumerate(text.split("\n"), 1):
            line = line.strip(" \t\r\v\f")
            if not line or line.startswith("#"):
                continue
            if line.startswith("{"):
                try:
                    entry = json.loads(line)
                except ValueError:
                    raise UsageError(f"Dateiliste {listing}, Zeile {number}: kein gültiges JSON") from None
                if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                    raise UsageError(f"Dateiliste {listing}, Zeile {number}: JSON-Objekt ohne \"path\"")
                self.entries.append(entry)
                found.append(entry["path"])
            else:
                self.entries.append(line)
                found.append(line)
        return found


def _serato_after() -> int | None:
    raw = os.environ.get("FAKE_AUTOCUE_SERATO_AFTER", "").strip()
    return int(raw) if raw else None


def _delay(command: str) -> None:
    """FAKE_AUTOCUE_DELAY_S: Pause zu Beginn des Befehls."""
    for item in _env_list("FAKE_AUTOCUE_DELAY_S"):
        name, _, seconds = item.partition(":")
        if name.strip() == command:
            time.sleep(float(seconds or 0))


def _crashes(command: str) -> bool:
    wanted = _env_list("FAKE_AUTOCUE_CRASH")
    return bool(wanted) and ("1" in wanted or command in wanted)


def _crash(run: "Run") -> int:
    """Wie das echte autocue bei einer unerwarteten Ausnahme (ein Bug, z.B.
    torch fehlt beim Modell-Laden): Dokument "abgebrochen", Exit 1, Meldung
    "Interner Fehler: ...", danach der Traceback auf stderr."""
    error = "ModuleNotFoundError: No module named 'torch'"
    run.items.clear()
    code = run.finish("abgebrochen", 1, f"Interner Fehler: {error}")
    sys.stderr.write("Traceback (most recent call last):\n"
                     '  File "autocue/predict.py", line 1, in <module>\n'
                     f"{error}\n")
    sys.stderr.flush()
    return code


def _forced(reason: str, exit_code: int, forced_reason: str, forced_exit: str) -> tuple[str, int]:
    if forced_exit:
        exit_code = int(forced_exit)
        reason = forced_reason or REASON_BY_EXIT.get(exit_code, "fehler")
    else:
        reason = forced_reason
        exit_code = EXIT_BY_REASON.get(reason, 0)
    return reason, exit_code


def _learning(run: Run | None = None) -> dict:
    forced = _env_json("FAKE_AUTOCUE_LEARNING")
    if isinstance(forced, dict):
        return forced
    if old_autocue() or run is None:
        return {"state": "nicht_verfuegbar"}
    return run.training.learning()


# --------------------------------------------------------------------------- Befehle


def _status_items(run: Run, listed: list[str]) -> list[tuple[str, str]]:
    """(Pfad, Quelle) je Eintrag: die gelisteten (Reihenfolge und Doppelte
    bleiben), mit --mit-ledger dahinter jeder Ledger-Track, der nicht
    gelistet ist (je Pfad einmal)."""
    items = [(path, SOURCE_LISTE) for path in listed]
    if getattr(run.args, "mit_ledger", False):
        seen = {_key(path) for path in listed}
        for path in run.ledger.tracked_paths():
            key = _key(path)
            if key not in seen:
                seen.add(key)
                items.append((path, SOURCE_LEDGER))
    return items


def cmd_status(run: Run) -> int:
    with_ledger = bool(getattr(run.args, "mit_ledger", False))
    if run.ledger.unreadable and not old_autocue():
        # wie echt: counts (alle Zustaende 0) und runs stehen trotzdem im Dokument
        run.fields.update(counts=dict.fromkeys(STATUS_STATES, 0), runs=[], learning=_learning(run))
        return run.finish("ledger_fehler", 6, run.ledger.unreadable)
    items = _status_items(run, run.paths())
    run.out.say(f"Prüfe {len(items)} Dateien …")
    counts: dict[str, int] = {} if old_autocue() else dict.fromkeys(STATUS_STATES, 0)
    for n, (path, source) in enumerate(items, 1):
        run.out.event("progress", n=n, total=len(items), path=str(Path(path)))
        run.pause()
        item = classify(path, run.ledger)
        if with_ledger:
            item["source"] = source
        run.items.append(item)
        counts[item["state"]] = counts.get(item["state"], 0) + 1
        run.out.event("track", path=item["path"], status=item["state"])
    run.fields["counts"] = counts
    run.fields["runs"] = run.ledger.runs(limit=None if with_ledger else RUNS_SHOWN)
    run.fields["learning"] = _learning(run)
    if run.args.durchgang:
        by_status: dict[str, int] = {}
        new = []
        for track in run.ledger.data["tracks"].values():
            status = run.ledger.tool_status(track)
            by_status[status] = by_status.get(status, 0) + 1
            if status != track.get("last_seen"):
                changes = run.ledger.tool_object(track)["changes"]
                new.append({"path": track["path"], "status": status,
                            "detected_at": _now(), "changes": changes})
                track["last_seen"] = status
        run.fields["durchgang"] = {"tracks": len(run.ledger.data["tracks"]), "by_status": by_status,
                                   "labels": by_status.get("korrigiert", 0), "new_corrections": new}
        if not old_autocue():
            # Schluessel wie das echte autocue (commands/durchgang.py); MusicAutomate liest new_corrections.
            allowed = machine_allowed()
            run.fields["durchgang"]["by_status"] = {**dict.fromkeys(TOOL_STATUSES, 0), **by_status}
            run.fields["durchgang"].update(
                saved=allowed, provisional=False, serato_running=run.serato_running, time=_now(), moved=0,
                ambiguous=0, warning=None if allowed else
                f"Dieser Rechner ({machine_name()}) trägt nichts ins Ledger ein: Durchgang nur angesehen, "
                "nicht im Ledger vermerkt.")
        if new:  # das einzige Schreiben von status ("observed"); ohne Neues schreibt es nichts
            run.ledger.save()
    return run.finish("ok", 0)


def cmd_vorschlag(run: Run) -> int:
    args = run.args
    if args.trotz_serato and (args.json or args.ergebnis is not None):
        return run.finish("aufruffehler", 2, "--trotz-serato geht nicht zusammen mit --json oder --ergebnis")
    if args.cpu:  # wie autocue: nur setzen, was nicht gesetzt ist
        for name, value in (("CUDA_VISIBLE_DEVICES", "-1"), ("AUTOCUE_THREADS", "4")):
            if not os.environ.get(name, "").strip():
                os.environ[name] = value
    paths = run.paths()
    writing = bool(args.schreiben)
    end_rule = args.endcues if old_autocue() else END_RULES[args.endcues]
    run.fields.update(writing=writing, origin=args.herkunft, end_rule=end_rule,
                      run=None, backup_dir=None, undo=None, counts={})
    if writing and not machine_allowed():
        unreadable = _state_unreadable(run)
        if unreadable:  # wie echt (cli.py): die Freigabe liess sich gar nicht lesen
            return _not_processed(run, paths, "ledger_fehler", 6, unreadable,
                                  item_message=f"nicht bearbeitet: Ledger-Fehler ({unreadable})")
        return _not_processed(run, paths, "maschine_nicht_freigegeben", 7,
                              "dieser Rechner ist nicht eingerichtet" if old_autocue() else _not_set_up(long=True))
    if writing and not old_autocue() and not run.lock.acquire():
        # wie echt (cli.py): die Schreibsperre vor dem Modell
        run.fields["lock_holder"] = run.lock.holder()
        return _not_processed(run, paths, "sperre_belegt", 5, run.lock.busy_text())
    if not run.model().get("available"):
        # neues autocue: die message ist model.warning (mit dem Grund, z. B. ein
        # unlesbarer Zeiger - wie echt; Stufe int2)
        return _not_processed(run, paths, "kein_modell", 4, "kein brauchbares Modell gefunden" if old_autocue()
                              else run.model().get("warning") or NO_MODEL["warning"])
    run.model_loaded = True
    run.serato_checked = writing
    if writing and run.serato_running:
        if old_autocue():
            return run.finish("serato_laeuft", 3, "Serato läuft – nichts geschrieben")
        return _not_processed(run, paths, "serato_laeuft", 3, SERATO_REFUSAL.format(names="Serato DJ Pro.exe"))
    if writing and old_autocue() and not run.lock.acquire():
        return run.finish("sperre_belegt", 5, "ein anderer autocue-Lauf schreibt gerade")
    run_id = run.ledger.new_run_id() if writing else None
    serato_after_n = _serato_after()
    written: list[str] = []
    stopped = serato = failed = False
    run.out.say(f"Schlage Cues für {len(paths)} Dateien vor …")
    for n, path in enumerate(paths, 1):
        run.out.event("progress", n=n, total=len(paths), path=str(Path(path)))
        if not stopped and not serato and run.stop_requested():
            stopped = True
        item = {"path": str(Path(path)), "status": "nicht_geschrieben", "message": "nicht geschrieben",
                "genre_cluster": "techno", "cues": [], "ledger": None}
        content = None  # None = fuer diesen Eintrag wurde nichts gerechnet
        if not stopped and not serato:
            run.pause()
            state = classify(path, run.ledger)["state"]
            content = _markers(Path(path)) if state == "bereit" else None
            if state in ("fehlt", "kein_mp3", "fehler"):
                item.update(status="fehler", message=VORSCHLAG_FAILURES[state])
                failed = True
            elif state != "bereit":
                item.update(status=state, message=STATE_MESSAGES[state].replace("{folder}", _excluded_folder(Path(path))))
            elif b"FAKE:NOSUGGEST" in (content or b""):
                item.update(status="kein_vorschlag", message="das Modell hat keinen Vorschlag")
                if writing:
                    run.ledger.data["no_proposal"].append(_key(path))
            elif writing and args.max is not None and len(written) >= args.max:
                item.update(message=f"--max {args.max} erreicht")
            elif writing and serato_after_n is not None and len(written) >= serato_after_n:
                serato = True
                item.update(message="Serato wurde gestartet – angehalten")
            elif b"FAKE:WRITEFAIL" in (content or b""):
                item.update(status="fehler", message=WRITE_FAILURE)
                failed = True
            elif writing:
                entry = run.ledger.record(run_id, str(Path(path)))
                written.append(str(Path(path)))
                item.update(status="geschrieben", message="Cues gesetzt", cues=proposed_cues(content),
                            ledger=entry["entry"])
            else:
                item.update(status="vorschlag", message="Vorschlag (nicht geschrieben)",
                            cues=proposed_cues(content))
        if not old_autocue() and item["status"] in GRID_STATUSES:
            # Vertrag 9: nur fuer Eintraege, fuer die ein Vorschlag gerechnet wurde
            # (ein Track, zu dem der Lauf nicht mehr kam, ist "unbekannt").
            item["grid_check"] = grid_check(content) if content is not None else dict(GRID_UNKNOWN)
        run.items.append(item)
        run.out.event("track", path=item["path"], status=item["status"])
    counts: dict[str, int] = {}
    for item in run.items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    run.fields["counts"] = counts
    if written:
        run.ledger.data["runs"].append({"run": run_id, "finished_at": _now(),
                                        "origin": args.herkunft, "paths": written})
        run.fields["undo"] = {"run": run_id, "command": f"autocue.cmd zurueck --lauf {run_id}"}
    if writing:
        run.fields["run"] = run_id
        state_dir = run.ledger.state_dir
        run.fields["backup_dir"] = str(Path(state_dir) / "backups" / run_id) if state_dir else None
        run.ledger.save()
    if serato:
        run.serato_started = True
        return run.finish("serato_laeuft", 3, "Serato wurde gestartet – Rest nicht geschrieben")
    if stopped:
        return run.finish("stopdatei", 1, "angehalten (Stoppdatei)")
    if failed:
        return run.finish("fehler", 1, "mindestens ein Track ist fehlgeschlagen")
    return run.finish("ok", 0)


def _state_unreadable(run: Run) -> str | None:
    """Wie das echte autocue (trainstate.state_unreadable, die Pruefung von
    lernstand): der Text, wenn der Zustandsordner nicht lesbar ist, sonst None.
    Nur das neue autocue kennt die Regel (Stufe int2)."""
    if old_autocue() or not run.training.unreadable:
        return None
    return f"Zustandsordner nicht lesbar: {run.training.unreadable}"


def _not_processed(run: Run, paths: list[str], reason: str, code: int, message: str, *,
                   item_message: str | None = None) -> int:
    """vorschlag lehnt vor dem ersten Track ab; das neue autocue listet dann
    jede Datei als nicht_geschrieben (das alte: keine Eintraege)."""
    if not old_autocue():
        for path in paths:
            run.items.append({"path": str(Path(path)), "status": "nicht_geschrieben",
                              "message": item_message or NOT_PROCESSED[reason], "genre_cluster": None, "cues": [],
                              "ledger": None})
        if paths:
            run.fields["counts"] = {"nicht_geschrieben": len(paths)}
    return run.finish(reason, code, message)


def cmd_zurueck(run: Run) -> int:
    args = run.args
    chosen = [x for x in (args.sicherung, args.lauf, args.datei) if x]
    run.fields.update(run=None, counts={} if old_autocue() else dict.fromkeys(UNDO_RESULTS, 0))
    if len(chosen) != 1:
        return run.finish("aufruffehler", 2, "genau eines von SICHERUNG, --lauf oder --datei angeben")
    if not machine_allowed():
        unreadable = _state_unreadable(run)
        if unreadable:  # wie echt (cli.py, Stufe fein F6.1): wie vorschlag --schreiben
            return run.finish("ledger_fehler", 6, unreadable)
        return run.finish("maschine_nicht_freigegeben", 7,
                          "dieser Rechner ist nicht eingerichtet" if old_autocue() else _not_set_up(long=True))
    run.serato_checked = True
    if run.serato_running:
        return run.finish("serato_laeuft", 3, "Serato läuft – nichts zurückgenommen")
    try:
        got = run.lock.acquire()
    except OSError as exc:
        if old_autocue():
            raise
        # wie echt (cli.py, Stufe fein): auch auf einem freigegebenen Rechner 6
        return run.finish("ledger_fehler", 6, f"Zustandsordner nicht nutzbar (Schreibsperre anlegen): {exc}")
    if not got:
        return run.finish("sperre_belegt", 5, "ein anderer autocue-Lauf schreibt gerade")
    serato_after_n = _serato_after()
    ledger = run.ledger
    if args.datei:
        track = ledger.track(args.datei)
        tracks = [track] if track is not None else []
        run_id = track["run"] if track is not None else None
        if track is None:
            run.items.append({"path": str(Path(args.datei)), "result": "fehler",
                              "message": "nicht von autocue geschrieben", "kept": []})
    else:
        run_id = Path(args.sicherung).name if args.sicherung else args.lauf
        found = next((r for r in ledger.data["runs"] if r["run"] == run_id), None)
        if found is None:
            if old_autocue():
                return run.finish("aufruffehler", 2, f"Lauf {run_id} nicht gefunden")
            backups = Path(run.ledger.state_dir or ".") / "data" / "backups"  # wie echt (cli.BACKUPS_DIR)
            return run.finish("aufruffehler", 2,
                              f"Lauf {run_id} nicht gefunden: weder im Ledger noch als Sicherungsordner in {backups}")
        tracks = [ledger.track(p) for p in found["paths"]]
        tracks = [t for t in tracks if t is not None]
    run.fields["run"] = run_id
    stopped = failed = serato = False
    done = 0
    for n, track in enumerate(tracks, 1):
        if run.stop_requested():  # zwischen zwei Tracks; der Rest bleibt ungelistet
            stopped = True
            break
        if serato_after_n is not None and done >= serato_after_n:
            serato = True  # vor jedem Ersetzen geprueft: der Rest bleibt ungelistet
            break
        run.out.event("progress", n=n, total=len(tracks), path=track["path"])
        run.pause()
        item = {"path": track["path"], "result": "fehler", "message": "", "kept": []}
        status = ledger.tool_status(track)
        if status == "zurueckgenommen":
            item.update(result="schon", message="schon zurückgenommen")
        elif status in ("korrigiert", "entfernt"):
            item.update(result="von_dir_geaendert", message="von dir geändert – bleibt")
        elif status in ("fehlt", "nicht_lesbar"):
            item.update(message="Datei fehlt oder ist nicht lesbar")
            failed = True
        else:
            track["status"] = track["last_seen"] = "zurueckgenommen"
            item.update(result="cues_zurueck", message="Cues zurückgenommen",
                        kept=["Trackfarbe", "ID3v1"])
            done += 1
        run.items.append(item)
        run.out.event("track", path=item["path"], status=item["result"])
    counts: dict[str, int] = {} if old_autocue() else dict.fromkeys(UNDO_RESULTS, 0)
    for item in run.items:
        counts[item["result"]] = counts.get(item["result"], 0) + 1
    run.fields["counts"] = counts
    ledger.save()
    if serato:
        run.serato_started = True
        return run.finish("serato_laeuft", 3, "Serato wurde gestartet – Rest nicht zurückgenommen")
    if stopped:
        return run.finish("stopdatei", 1, "angehalten (Stoppdatei)")
    if failed:
        return run.finish("fehler", 1, "mindestens ein Track ist fehlgeschlagen")
    return run.finish("ok", 0)


def cmd_modell(run: Run) -> int:
    """modell [--liste | --zurueck | --verwenden ID] (gibt es auch im alten autocue)."""
    args = run.args
    chosen = [a for a in ("liste", "zurueck") if getattr(args, a)] + (["verwenden"] if args.verwenden else [])
    action = chosen[0] if len(chosen) == 1 else "zeigen"
    run.fields.update(action=action)
    if len(chosen) > 1:
        return run.finish("aufruffehler", 2, "höchstens eine Aktion angeben")
    training = run.training
    if old_autocue():
        if action in ("verwenden", "zurueck"):
            if action == "verwenden" and args.verwenden not in training.versions():
                return run.finish("aufruffehler", 2, f"Modellversion {args.verwenden} gibt es nicht")
            if not machine_allowed():
                return run.finish("maschine_nicht_freigegeben", 7, "dieser Rechner ist nicht eingerichtet")
            training.data["active"] = (None if action == "zurueck" or args.verwenden == factory_version()
                                       else args.verwenden)
            training.save()
        run.fields.update(current=run.model(), versions=training.versions())
        return run.finish("ok", 0,
                          "Neue Vorschläge verwenden ab jetzt dieses Modell." if action == "verwenden" else None)
    # Neues autocue: Dokument wie commands/modell.py (current/versions als
    # Versions-Eintraege, pointer, changed, switched_from, warning; kein serato).
    run.fields.update(changed=False, switched_from=None)
    _model_fields(run)
    if action in ("verwenden", "zurueck"):
        # Wie das echte autocue: erst das Ziel ("a wrong id is a usage error
        # everywhere"; nichts zum Zurueckschalten ebenso), dann die Freigabe.
        if action == "verwenden" and (unreadable := _state_unreadable(run)):
            # wie echt (commands/modell.py, Stufe fein F6.1): ob es die Version
            # gibt, ist nicht zu sehen - der Text von lernstand
            return run.finish("ledger_fehler", 6, unreadable)
        if action == "zurueck":
            # wie echt (registry.rollback_target liest den Zeiger): unlesbar bzw.
            # kaputt -> ledger_fehler 6 (Stufe int2)
            error = _unreadable_state_error()
            pointer = Path(_state_dir() or ".") / "models" / "current.json"
            problem = f"{pointer} nicht lesbar ({error})" if error else training.pointer_problem()
            if problem:
                return run.finish("ledger_fehler", 6, problem)
        target = args.verwenden if action == "verwenden" else training.data.get("previous")
        if action == "verwenden" and target not in training.versions():
            folder = Path(_state_dir() or ".") / "models" / str(target)  # wie echt (registry.version_dir)
            return run.finish("aufruffehler", 2, f"Modellversion {target} gibt es nicht (Ordner {folder} fehlt)")
        if action == "zurueck" and not target:
            return run.finish("aufruffehler", 2, "Kein vorheriges Modell: es wurde noch nie umgeschaltet")
        if not machine_allowed():
            return run.finish("maschine_nicht_freigegeben", 7, _not_set_up(long=True))
        before = training.active_version()
        broken = training.pointer_problem()
        if broken:  # wie echt (registry._replace_pointer): ein kaputter Zeiger wird ersetzt
            (Path(_state_dir()) / "models" / "current.json").unlink()
        if target != before or broken:
            training.data["previous"] = before
            training.data["active"] = None if target == factory_version() else target
            # wie das model_switched-Ereignis im Ledger des echten autocue (registry.switch)
            training.data.setdefault("switched_to", []).append(target)
            training.data["switched"] = {"at": _local_now(), "reason": action}
            training.save()
            run.fields.update(changed=True, switched_from=before)
        _model_fields(run)
    # wie echt (commands/modell.py): das Dokument traegt keine message, der Satz steht nur in der Ausgabe
    run.out.say("Neue Vorschläge verwenden ab jetzt dieses Modell." if action == "verwenden" else "Zurückgeschaltet.")
    return run.finish("ok", 0)


def _model_fields(run: Run) -> None:
    """current, pointer, warning und die Eintraege (versions) des modell-Dokuments."""
    training = run.training
    active = training.active_version()
    run.items[:] = [training.version_doc(v) for v in training.versions()]
    run.fields["current"] = training.version_doc(active) if active else None
    built = training.data.get("active")
    # wie echt (registry.switch): path und switched sind gesetzt
    switched = training.data.get("switched") or {}
    state = _state_dir()
    run.fields["pointer"] = ({"format": "autocue-current/1", "version": built,
                              "path": str(Path(state) / "models" / built) if state else "",
                              "previous": training.data.get("previous"), "switched": switched.get("at") or _local_now(),
                              "reason": switched.get("reason") or "verwenden"} if built else None)
    run.fields["warning"] = None


def cmd_einrichten(run: Run) -> int:
    args = run.args
    run.fields["action"] = "pruefen" if args.pruefen else "einrichten"
    if not args.library:
        return run.finish("aufruffehler", 2, "--library fehlt: welcher Ordner ist die Library?")
    library = str(Path(args.library))
    if args.pruefen:
        return _setup_check(run, library)
    if _env_flag("FAKE_AUTOCUE_UNSUPPORTED"):
        return run.finish("nicht_unterstuetzt", 8, "autocue wird nur unter Windows eingerichtet "
                          f"(dieses System: {sys.platform}) – nichts geändert")
    if not Path(library).is_dir():
        return run.finish("library_fehlt", 8, f"Den Ordner {library} gibt es nicht – nichts geändert")
    unsuitable = unsuitable_reason(library, args.ergebnis)
    if unsuitable:
        return run.finish("library_ungeeignet", 8, f"{unsuitable} – nichts geändert")
    if foreign_library(library):
        return run.finish("fremd_beschrieben", 8, "diese Library beschreibt schon ein anderer Rechner")
    if run.training.running is not None:
        current = run.training.running
        run.fields.update(pid=current.get("pid"), run=current.get("run"))
        return run.finish("laeuft_schon", 5, "ein Lernlauf läuft")
    # Vertrag 3.3: Schreibsperre (Punkt 6) vor dem Zustandsordner (Punkt 7).
    try:
        locked = run.lock.acquire()
    except OSError as exc:  # Zustandsordner nicht beschreibbar (Vertrag 3.3 Punkt 7)
        return run.finish("ledger_fehler", 6, f"Zustandsordner nicht beschreibbar: {exc}")
    if not locked:
        return run.finish("sperre_belegt", 5, "ein anderer autocue-Lauf schreibt gerade")
    path = _setup_path()
    if path is None:
        return run.finish("ledger_fehler", 6, "kein Zustandsordner (FAKE_AUTOCUE_STATE_DIR)")
    before, _warning = _einrichtung()
    previous = before["library_root"] if before else None
    data = {"schema": "autocue-einrichtung/1", "machine": machine_name(), "library_root": library,
            "created": (before or {}).get("created") or _local_now(), "updated": _local_now()}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))
    except OSError as exc:  # Zustandsordner nicht beschreibbar (Vertrag 3.3 Punkt 7)
        return run.finish("ledger_fehler", 6, f"Zustandsordner nicht beschreibbar: {exc}")
    run.fields.update(changed=previous != library, previous_library_root=previous)
    return run.finish("ok", 0)


def _setup_check(run: Run, library: str) -> int:
    """einrichten --pruefen (Vertrag 3.2; Zaehlregeln wie trainset.select des
    echten autocue). Fehlt die Library oder taugt sie nicht (ungeeignet,
    fremd_beschrieben), wird NICHT gescannt: alle Zahlen 0, cues_per_track
    null, und zu_wenig_beispiele/cues_nicht_auf_takt kommen nicht dazu."""
    root = Path(library)
    exists = root.is_dir()
    unsuitable = unsuitable_reason(library, run.args.ergebnis) if exists else None
    problem_name = "library_ungeeignet" if unsuitable else None
    if exists and not unsuitable and foreign_library(library):
        unsuitable = "Diese Library wird schon auf einem anderen Rechner von Auto-Cue beschrieben."
        problem_name = "fremd_beschrieben"
    run.out.event("phase", name="liste")
    if exists and not unsuitable and run.ledger.unreadable:
        return run.finish("ledger_fehler", 6, run.ledger.unreadable)
    mp3s: list[Path] = []
    other: dict[str, int] = {}
    if exists and not unsuitable:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix == ".mp3":
                mp3s.append(path)
            elif suffix in AUDIO_SUFFIXES:
                other[suffix[1:]] = other.get(suffix[1:], 0) + 1
    counts = dict(mp3=len(mp3s), grid=0, cued=0, examples=0, tool_only=0, excluded=0, unreadable=0,
                  cues=0, cues_reachable=0)
    unreachable = {"off_bar": 0, "outside": 0, "duplicate_bar": 0}
    named = {name: 0 for name in NAMED_CLASSES}
    folders: dict[str, int] = {}
    candidates = 0
    for n, path in enumerate(mp3s, 1):
        run.out.event("progress", n=n, total=len(mp3s), path=str(path))
        run.pause()
        # mp3, grid, cued, unreadable zaehlen ALLE MP3s, auch ausgeschlossene (Vertrag 3.2)
        content = _markers(path)
        broken = b"FAKE:BROKEN" in content
        grid = not broken and b"FAKE:NOGRID" not in content
        track = run.ledger.track(path)
        tool = track is not None and run.ledger.tool_status(track) == "unveraendert"
        hand = b"FAKE:CUES" in content or b"FAKE:OFFBAR" in content
        cued = grid and (hand or tool)
        counts["grid"] += grid
        counts["cued"] += cued
        counts["unreadable"] += broken
        if _excluded_folder(path, root):
            counts["excluded"] += 1
            continue
        if not cued:
            continue
        if not hand:  # nur Auto-Cues, die du nicht geaendert hast
            counts["tool_only"] += 1
            continue
        candidates += 1
        reachable = 4 if b"FAKE:CUES" in content else 0
        if b"FAKE:LAST32" in content:
            reachable += 1
            named["last 32"] += 1
        off = 3 if b"FAKE:OFFBAR" in content else 0
        counts["cues"] += reachable + off
        counts["cues_reachable"] += reachable
        unreachable["off_bar"] += off
        if reachable:
            counts["examples"] += 1
            parts = path.relative_to(root).parts
            top = parts[0] if len(parts) > 1 else ""
            folders[top] = folders.get(top, 0) + 1
    try:
        _save_scan_cache(mp3s)
    except OSError as exc:  # Vertrag 3.2: nur ein unbrauchbarer Zustandsordner endet anders (6)
        return run.finish("ledger_fehler", 6, f"Zustandsordner nicht beschreibbar: {exc}")
    minimum = _env_int("FAKE_AUTOCUE_MIN_EXAMPLES", MIN_EXAMPLES)
    missing = missing_packages()
    supported = not _env_flag("FAKE_AUTOCUE_UNSUPPORTED")
    examples = counts["examples"]
    protected = [library, str(Path(default_library()).parent).replace("\\", "/")]
    run.fields.update(
        environment={"python": "{}.{}.{}".format(*sys.version_info[:3]), "platform": "win32",
                     "supported": supported, "ffmpeg": "ffmpeg" not in missing,
                     "cpus": os.cpu_count(), "ram_bytes": 17000000000,
                     "free_bytes": 123456789, "missing": missing},
        library={"root": library, "exists": exists, "protected": protected,
                 "suitable": not unsuitable, "problem": unsuitable,
                 **counts, "cues_unreachable": unreachable,
                 "cues_per_track": round(counts["cues_reachable"] / examples, 2) if examples else None,
                 "named": named,
                 "cue_names_top": [[k, v] for k, v in sorted(named.items(), key=lambda kv: -kv[1]) if v][:6],
                 "other_audio": other, "folders": folders},
        minimum={"examples": minimum, "source": "tests/fake_autocue (FAKE_AUTOCUE_MIN_EXAMPLES)"},
    )
    problems = []
    if not supported:
        problems.append("nicht_unterstuetzt")
    if missing:
        problems.append("voraussetzung_fehlt")
    if not exists:
        problems.append("library_fehlt")
    elif problem_name:
        problems.append(problem_name)
    elif examples < minimum:
        # Vertrag 3.2: genug Kandidaten (Raster und Cues, nicht ausgeschlossen,
        # nicht nur Auto-Cues), aber zu wenige mit erreichbaren -> cues_nicht_auf_takt.
        problems.append("cues_nicht_auf_takt" if candidates >= minimum else "zu_wenig_beispiele")
    run.fields.update(ready=not problems, problems=problems)
    return run.finish("ok", 0)


def _save_scan_cache(mp3s: list[Path]) -> None:
    """Wie der Scan-Cache des echten autocue (scancache.ScanCache.save): er
    entsteht im Zustandsordner, sobald eine MP3 lesbar war (nicht leer, nicht
    FAKE:BROKEN); ohne lesbare MP3 schreibt die Pruefung nichts."""
    state = _state_dir()
    readable = [str(p) for p in mp3s if (content := _markers(p)) and b"FAKE:BROKEN" not in content]
    if not state or not readable:
        return
    Path(state).mkdir(parents=True, exist_ok=True)
    _atomic_write(Path(state) / "fake_scan.json", json.dumps(readable, ensure_ascii=False))


def cmd_lernstand(run: Run) -> int:
    if run.training.unreadable and not old_autocue():
        run.fields["learning"] = run.training.learning(idle=True)
        return run.finish("ledger_fehler", 6, f"Zustandsordner nicht lesbar: {run.training.unreadable}")
    if not old_autocue() and _env_json("FAKE_AUTOCUE_LEARNING") is None:
        run.training.step()
    run.fields["learning"] = _learning(run)
    return run.finish("ok", 0)


def cmd_lernen(run: Run) -> int:
    args = run.args
    if old_autocue():
        if not args.auto:
            return run.finish("aufruffehler", 2, "lernen braucht --auto")
        reason = os.environ.get("FAKE_AUTOCUE_LERNEN_REASON", "").strip() or "ok"
        run.fields["pid"] = None
        return run.finish(reason, EXIT_BY_REASON.get(reason, 0))
    actions = [a for a in ("neu", "auto", "abbrechen") if getattr(args, a)]
    run.fields["action"] = actions[0] if len(actions) == 1 else None
    training = run.training
    current = training.running
    # Wie das echte autocue (commands/lernen.py): JEDES Dokument traegt run,
    # pid, log, missing und learning (wie lernstand).
    run.fields.update(run=None, pid=None, log=None, missing=[], learning=training.learning())
    if len(actions) != 1:
        given = ", ".join("--" + name for name in actions)  # Wortlaut wie echt (commands/lernen.py)
        text = f"genau eine Aktion angeben, nicht {given}" if actions else "keine Aktion angegeben"
        return run.finish("aufruffehler", 2, f"{text}: --neu, --auto oder --abbrechen")
    if actions[0] == "abbrechen":
        if training.unreadable:
            run.fields.update(stop_requested=False)
            return run.finish("ledger_fehler", 6, f"Zustandsordner nicht nutzbar (Lernsperre prüfen): {training.unreadable}")
        if current is None:
            run.fields.update(stop_requested=False)
            return run.finish("ok", 0, "Es läuft kein Lernlauf.")
        current["stop"] = True
        # wie echt: der Lauf endet in der Phase, die lernstand gerade zeigt
        # (train.py: Stopp im Training bzw. vor der naechsten Phase)
        current["stop_phase_n"] = training.phase_n()
        training.save()
        run.fields.update(stop_requested=True, run=current["run"], pid=current["pid"], log=current.get("log"),
                          learning=training.learning())
        return run.finish("ok", 0, f"Abbruch von Lernlauf {current['run']} angefordert.")  # wie echt
    if actions[0] == "auto":
        if not machine_allowed():
            unreadable = _state_unreadable(run)
            if unreadable:  # wie echt (lernen.py): die Freigabe liess sich gar nicht lesen
                return run.finish("ledger_fehler", 6, unreadable)
            return run.finish("maschine_nicht_freigegeben", 7, _not_set_up())
        if current is not None:
            run.fields.update(pid=current["pid"], run=current["run"])
            return run.finish("laeuft_schon", 5, "Ein Lernlauf läuft schon")
        reason = os.environ.get("FAKE_AUTOCUE_LERNEN_REASON", "").strip() or "nicht_faellig"
        return run.finish(reason, EXIT_BY_REASON.get(reason, 0),
                          "Automatisches Lernen gibt es nicht – nichts gestartet." if reason == "nicht_faellig" else None)
    # --neu (Vertrag 4.2)
    if _env_flag("FAKE_AUTOCUE_UNSUPPORTED"):
        return run.finish("nicht_unterstuetzt", 8, f"Lernen gibt es nur unter Windows (dieses System: {sys.platform})")
    if not machine_allowed():
        unreadable = _state_unreadable(run)
        if unreadable:  # wie echt (lernen.py): die Freigabe liess sich gar nicht lesen
            return run.finish("ledger_fehler", 6, unreadable)
        return run.finish("maschine_nicht_freigegeben", 7, _not_set_up(hint=True))
    library, _source = effective_library()
    if not library or not Path(library).is_dir():
        return run.finish("library_fehlt", 8,
                          "Keine Library eingerichtet" if not library else f"Die Library {library} gibt es nicht")
    if current is not None:
        run.fields.update(pid=current["pid"], run=current["run"], learning=training.learning())
        return run.finish("laeuft_schon", 5, "Ein Lernlauf läuft schon")
    missing = missing_packages()
    if missing:
        run.fields["missing"] = missing
        return run.finish("voraussetzung_fehlt", 8, "es fehlen: " + ", ".join(missing))
    state = _state_dir()
    if not state:
        return run.finish("ledger_fehler", 6, "kein Zustandsordner (FAKE_AUTOCUE_STATE_DIR)")
    try:
        started = training.start(state)
    except OSError as exc:  # wie echt: der Laufordner laesst sich nicht anlegen
        run.fields["learning"] = training.learning(idle=True)
        return run.finish("ledger_fehler", 6, f"Zustandsordner nicht nutzbar (Laufordner anlegen): {exc}")
    run.fields.update(run=started["run"], pid=started["pid"], log=started["log"],
                      learning=training.learning())
    if args.cpu:
        run.fields["cpu"] = True
    return run.finish("ok", 0, f"Lernlauf {started['run']} gestartet (Protokoll: {started['log']})")  # wie echt


def cmd_geraet(run: Run) -> int:
    """geraet (Vertrag 3.4): nur lesend, immer ok/0."""
    device = os.environ.get("FAKE_AUTOCUE_DEVICE", "").strip().lower() or "cuda"
    detail = os.environ.get("FAKE_AUTOCUE_DEVICE_DETAIL", "").strip() or None
    if device == "none":
        run.fields.update(device=None, problem="torch_fehlt", detail=detail, torch=None, cuda_build=None,
                          gpu=None)
    elif device == "cpu":
        problem = os.environ.get("FAKE_AUTOCUE_DEVICE_PROBLEM", "").strip() or "kein_cuda_build"
        cpu_build = problem == "kein_cuda_build"
        if problem == "karte_nicht_nutzbar" and detail is None:
            detail = "CUDA error: no kernel image is available for execution on the device"
        if problem == "karte_voll" and detail is None:  # echt: device.one_line der Meldung von torch
            detail = CARD_FULL_DETAIL
        # gpu: gefuellt, sobald is_available() gilt und das Lesen gelang (echt device.probe)
        with_gpu = problem in ("karte_nicht_nutzbar", "karte_voll") and \
            os.environ.get("FAKE_AUTOCUE_DEVICE_GPU", "").strip().lower() != "none"
        run.fields.update(device="cpu", problem=problem, detail=detail,
                          torch="2.15.0+cpu" if cpu_build else "2.15.0+cu132",
                          cuda_build=None if cpu_build else "13.2",
                          gpu=dict(DEVICE_GPU) if with_gpu else None)
    else:
        run.fields.update(device="cuda", problem=None, detail=None, torch="2.15.0+cu132", cuda_build="13.2",
                          gpu=dict(DEVICE_GPU))
    return run.finish("ok", 0)


COMMANDS = {"status": cmd_status, "vorschlag": cmd_vorschlag, "zurueck": cmd_zurueck,
            "modell": cmd_modell, "einrichten": cmd_einrichten,
            "lernstand": cmd_lernstand, "lernen": cmd_lernen, "geraet": cmd_geraet}


# --------------------------------------------------------------------------- Parser


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"keine ganze Zahl: {text}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"muss mindestens 1 sein, nicht {value}")
    return value


def _ergebnis_path(text: str) -> Path:
    path = Path(text)
    if path.suffix.lower() != ".json":
        raise argparse.ArgumentTypeError(f"braucht einen Dateinamen mit der Endung .json, nicht {text}")
    return path.resolve()


def _machine_options(p: argparse.ArgumentParser, *, dateiliste: bool = False,
                     stopdatei: bool = False) -> None:
    p.add_argument("--json", action="store_true")
    p.add_argument("--ergebnis", type=_ergebnis_path, metavar="DATEI")
    if dateiliste:
        p.add_argument("--dateiliste", type=Path, metavar="DATEI")
    if stopdatei:
        p.add_argument("--stopdatei", type=Path, metavar="DATEI")


def build_parser(known: list[str]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autocue", allow_abbrev=False,
                                     description="Fake-autocue für die MusicAutomate-Tests")
    sub = parser.add_subparsers(dest="command", required=True)
    if "status" in known:
        p = sub.add_parser("status", allow_abbrev=False)
        p.add_argument("paths", nargs="*", metavar="PFAD")
        p.add_argument("--durchgang", action="store_true")
        if not _env_flag("FAKE_AUTOCUE_OLD_STATUS"):  # aelteres autocue: Option unbekannt
            p.add_argument("--mit-ledger", action="store_true")
        _machine_options(p, dateiliste=True)
    if "vorschlag" in known:
        p = sub.add_parser("vorschlag", allow_abbrev=False)
        p.add_argument("paths", nargs="*", metavar="PFAD")
        p.add_argument("--schreiben", action="store_true")
        p.add_argument("--max", type=_positive_int)  # wie autocue: N >= 1
        p.add_argument("--endcues", choices=("nie", "gelernt", "immer"), default="nie")
        p.add_argument("--cpu", action="store_true")
        p.add_argument("--herkunft", choices=("cli", "musicautomate"), default="cli")
        p.add_argument("--trotz-serato", action="store_true")
        _machine_options(p, dateiliste=True, stopdatei=True)
    if "zurueck" in known:
        p = sub.add_parser("zurueck", allow_abbrev=False)
        p.add_argument("sicherung", nargs="?", metavar="SICHERUNG")
        p.add_argument("--lauf")
        p.add_argument("--datei")
        p.add_argument("--herkunft", choices=("cli", "musicautomate"), default="cli")
        _machine_options(p, stopdatei=True)
    if "modell" in known:
        p = sub.add_parser("modell", allow_abbrev=False)
        p.add_argument("--liste", action="store_true")
        p.add_argument("--zurueck", action="store_true")
        p.add_argument("--verwenden", metavar="ID")
        _machine_options(p)
    if "einrichten" in known and not old_autocue():
        # Vertrag 0.1: jede Option optional; Pflichtangaben prueft der Handler.
        p = sub.add_parser("einrichten", allow_abbrev=False)
        p.add_argument("--pruefen", action="store_true")
        p.add_argument("--library", metavar="DIR")
        _machine_options(p)
    if "lernstand" in known:
        p = sub.add_parser("lernstand", allow_abbrev=False)
        _machine_options(p)
    if "lernen" in known:
        p = sub.add_parser("lernen", allow_abbrev=False)
        p.add_argument("--auto", action="store_true")
        if not old_autocue():
            p.add_argument("--neu", action="store_true")
            p.add_argument("--abbrechen", action="store_true")
            p.add_argument("--cpu", action="store_true")
            p.add_argument("--lauf", metavar="ID")
        _machine_options(p)
    if "geraet" in known and not old_autocue():
        p = sub.add_parser("geraet", allow_abbrev=False)
        _machine_options(p)
    return parser


def main(argv: list[str] | None = None) -> int:
    known = _known_commands()
    args = build_parser(known).parse_args(sys.argv[1:] if argv is None else argv)
    out = Output(args)
    out.warn("Hinweis: Fake-autocue für Tests – es werden keine Tags geschrieben.")
    run = Run(args.command, args, out)
    forced_reason = os.environ.get("FAKE_AUTOCUE_REASON", "").strip()
    forced_exit = os.environ.get("FAKE_AUTOCUE_EXIT", "").strip()
    if forced_reason or forced_exit:
        reason, code = _forced("ok", 0, forced_reason, forced_exit)
        if reason in EARLY_REASONS:
            return run.finish(reason, code, f"erzwungen: {reason}")
    _delay(args.command)
    if _crashes(args.command):
        return _crash(run)
    try:
        return COMMANDS[args.command](run)
    except UsageError as exc:
        run.items.clear()
        return run.finish("aufruffehler", 2, str(exc))
