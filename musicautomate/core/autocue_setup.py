"""Auto-Cue einrichten: Qt-freie Regeln fuer den Bau eines eigenen Cue-Modells
(04.12.2026: Einrichtungs-Dialog).

Nur Standardbibliothek; Texte laufen lazy ueber autocue_bridge._tr (core.i18n
erst beim Aufruf), wie in der Bruecke. Der Dialog
(gui/widgets/autocue_setup_dialog.py) zeigt nur, was hier entschieden wird.

Faehigkeiten ("features", Vertrag contract_autocue_ma_einrichtung.md Abschnitt 1): jedes Dokument
eines NEUEN autocue nennt sie; fehlt das Feld, ist es ein altes autocue (z.B.
der Altordner auf AUTOCUE_HOST, wo alles bleibt, wie es war). Ein altes autocue kennt die Befehle
der Einrichtung nicht — argparse endet mit Exit 2 ohne Dokument, die Bruecke
meldet nicht_verfuegbar. explain_unavailable deutet das: steht die Faehigkeit
des Befehls in den features des letzten bekannten Dokuments, war es ein
Aufruffehler (z.B. eine falsch geschriebene Option), sonst ein altes autocue.

Voraussetzungen prueft MusicAutomate SELBST, ohne autocue zu
importieren (der CLI-Start von autocue braucht schon numpy und mutagen,
Vertrag 0.4): Python-Version (MIN_PYTHON), Pakete (REQUIREMENTS,
importlib.util.find_spec), ffmpeg (cfg ffmpeg_path oder PATH) und die
NVIDIA-Karte (nvidia-smi, nie torch). Ob ein Bau JETZT die Grafikkarte nutzen
wuerde, sagt autocue (Befehl geraet, Faehigkeit geraet/1; device_info).
torch_plan waehlt daraus die torch-Variante (Tabelle mit Stand und Quelle).

Installation: eigener kleiner Weg (nicht bootstrap.py): Phase 1 "pip
download" in APP_DATA_DIR/autocue/wheels (abbrechbar — es wird noch nichts
installiert), Phase 2 "pip install --no-index --find-links" (NICHT
abbrechbar, kein Zeitlimit: halb ersetzte Pakete in der Umgebung der App
waeren schlimmer). Nie "pip install ./autocue".

Kein Aufruf hier startet etwas im GUI-Thread: check_environment,
nvidia_cards und install_packages laufen im Hintergrund des Dialogs.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from musicautomate.core import autocue_bridge as _bridge
from musicautomate.core.autocue_bridge import _tr

FEATURE_SETUP = "einrichten/1"      # Befehl einrichten (--pruefen und schreiben)
FEATURE_TRAIN = "lernen-neu/1"      # lernen --neu / --abbrechen
FEATURE_LERNSTAND = "lernstand/1"   # lernstand im neuen Schema
FEATURE_SETUP_FIELD = "setup/1"     # Umschlagfeld "setup"
FEATURE_GRID = "raster/1"           # grid_check im Ergebnis von vorschlag
FEATURE_DEVICE = "geraet/1"         # Befehl geraet (Vertrag 3.4)

# Auftrag des AutoCueService -> die Faehigkeit, die sein Befehl braucht
# (None: gibt es schon im alten autocue, z.B. modell --verwenden).
ACTION_FEATURES: dict[str, str | None] = {
    "setup_check": FEATURE_SETUP,
    "setup_apply": FEATURE_SETUP,
    "train": FEATURE_TRAIN,
    "train_cancel": FEATURE_TRAIN,
    "lernstand": FEATURE_LERNSTAND,
    "model_use": None,
    "device_check": FEATURE_DEVICE,
}

KIND_OLD = "altes_autocue"
KIND_USAGE = "aufruffehler"


@dataclass(frozen=True)
class Unavailable:
    """Gedeutetes nicht_verfuegbar: kind KIND_OLD | KIND_USAGE, text fuer den
    Nutzer (uebersetzt), detail = letzte Zeile der autocue-Ausgabe ("" ohne)."""

    kind: str
    text: str
    detail: str = ""


def features_of(doc: Any) -> tuple[str, ...] | None:
    """Die features eines autocue-Dokuments: None = kein Dokument, () = ein
    Dokument ohne das Feld (altes autocue)."""
    if not isinstance(doc, Mapping):
        return None
    found = doc.get("features")
    if not isinstance(found, list):
        return ()
    return tuple(f for f in found if isinstance(f, str))


def _has(features: Iterable[str] | None, name: str) -> bool:
    return features is not None and name in tuple(features)


def can_set_up(features: Iterable[str] | None) -> bool:
    """Dieses autocue kann einrichten (Befehl einrichten)."""
    return _has(features, FEATURE_SETUP)


def can_build_model(features: Iterable[str] | None) -> bool:
    """Dieses autocue kann ein eigenes Modell bauen (lernen --neu)."""
    return _has(features, FEATURE_TRAIN)


def can_check_device(features: Iterable[str] | None) -> bool:
    """Dieses autocue beantwortet "wuerde ein Bau JETZT die Grafikkarte
    nutzen?" (Befehl geraet). Ohne die Faehigkeit gilt das Geraet als
    unbekannt."""
    return _has(features, FEATURE_DEVICE)


def old_autocue_text() -> str:
    return _tr("dieses autocue kann kein eigenes Modell bauen – in den Einstellungen das "
               "Ordnerfeld leeren, um das mitgelieferte zu benutzen")


def explain_unavailable(action: str, features: Iterable[str] | None,
                        tail: Iterable[str] | None = ()) -> Unavailable:
    """nicht_verfuegbar (Exit 2 ohne Dokument) eines Einrichtungs-Auftrags
    deuten. features: die des letzten bekannten Dokuments (None = keins).
    tail: die letzten Klartextzeilen der Ausgabe (BridgeResult.tail)."""
    lines = [str(x) for x in (tail or ()) if str(x).strip()]
    detail = lines[-1].strip() if lines else ""
    needed = ACTION_FEATURES.get(action)
    if needed is None or _has(features, needed):
        return Unavailable(KIND_USAGE, _tr("autocue hat den Aufruf abgelehnt (Aufruffehler)"), detail)
    return Unavailable(KIND_OLD, old_autocue_text(), detail)


# --------------------------------------------------------------------------- Pflichtsatz


def gpu_sentence() -> str:
    """Der Satz steht WOERTLICH und immer sichtbar
    in Schritt 1 des Dialogs."""
    return _tr("Training ohne Grafikkarte wird nicht empfohlen.")


def gpu_reason() -> str:
    return _tr("Der Bau des Modells rechnet auf einer NVIDIA-Grafikkarte; ohne sie läuft er auf dem "
               "Prozessor und dauert deutlich länger (Messwerte in der Anleitung). Gemeint ist eine "
               "NVIDIA-Karte – andere Grafikkarten kann das Training nicht nutzen.")


def cpu_consent_text() -> str:
    """Text des Haekchens, ohne das nie ein Bau bzw. eine Installation ohne
    Grafikkarte startet."""
    return _tr("Trotzdem ohne Grafikkarte bauen (nicht empfohlen)")


# --------------------------------------------------------------------------- Voraussetzungen

# Mindestversion von Python fuer autocue (pyproject requires-python). KEINE
# Obergrenze: ob es fuer die Version des Nutzers fertige Pakete gibt, zeigt
# Phase 1 der Installation.
MIN_PYTHON = (3, 13)
# Abhaengigkeiten des mitgelieferten autocue, wie in <repo>/autocue/pyproject.toml
# (tests/test_autocue_setup_prereq haelt beide gleich). librosa, numba,
# soundfile und tqdm braucht es nicht mehr.
REQUIREMENTS = ("numpy>=2.0", "mutagen>=1.47", "scipy", "scikit-learn>=1.5", "torch>=2.5", "joblib",
                "threadpoolctl")
# Paketname -> Modulname, wo sie sich unterscheiden.
IMPORT_NAMES = {"scikit-learn": "sklearn"}
# Braucht schon der CLI-Start von autocue (Vertrag 0.4): davor ruft der Dialog
# autocue nie auf (Schritt Library gesperrt).
START_PACKAGES = _bridge.START_PACKAGES  # numpy, mutagen; die Vorpruefung der Bruecke prueft dieselben
TORCH = "torch"

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def requirement_name(spec: str) -> str:
    """"scikit-learn>=1.5" -> "scikit-learn"."""
    found = _NAME_RE.match(spec.strip())
    return found.group(0) if found else spec.strip()


def package_names(requirements: Sequence[str] = REQUIREMENTS) -> tuple[str, ...]:
    """requirements: Paketliste (Standard: die von Auto-Cue; das Klang-Modell
    der Genre-Erkennung gibt seine eigene mit, core/genre_setup)."""
    return tuple(requirement_name(spec) for spec in requirements)


def import_name(package: str) -> str:
    return IMPORT_NAMES.get(package, package)


def requirement_of(package: str, requirements: Sequence[str] = REQUIREMENTS) -> str:
    return next(spec for spec in requirements if requirement_name(spec) == package)


@dataclass(frozen=True)
class GpuCard:
    """Eine NVIDIA-Karte laut nvidia-smi: capability (major, minor) oder None
    (altes nvidia-smi), driver als Text ("621.47"), Speicher in MiB."""

    name: str
    capability: tuple[int, int] | None
    driver: str
    memory_mib: int | None

    @property
    def driver_major(self) -> int | None:
        found = re.match(r"\s*(\d+)", self.driver or "")
        return int(found.group(1)) if found else None


@dataclass(frozen=True)
class Environment:
    """Ergebnis von check_environment: Python-Version, fehlende Pakete
    (Paketnamen), ffmpeg da?, gefundene NVIDIA-Karten (die ERSTE zaehlt)."""

    python: tuple[int, ...]
    missing: tuple[str, ...]
    ffmpeg: bool
    cards: tuple[GpuCard, ...] = ()
    # Mindest-Python und Pakete fuer den Start des Werkzeugs (Standard:
    # Auto-Cue; das Klang-Modell traegt seine eigenen ein).
    min_python: tuple[int, int] = MIN_PYTHON
    start_packages: tuple[str, ...] = START_PACKAGES

    @property
    def python_ok(self) -> bool:
        return tuple(self.python[:2]) >= tuple(self.min_python)

    @property
    def start_ready(self) -> bool:
        """autocue laesst sich starten (Python passt, numpy und mutagen da)."""
        return self.python_ok and not any(p in self.missing for p in self.start_packages)

    @property
    def torch_missing(self) -> bool:
        return TORCH in self.missing


NVIDIA_SMI_TIMEOUT_S = 15
NVIDIA_FIELDS = ("name", "compute_cap", "driver_version", "memory.total")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def nvidia_smi_path(*, which: Callable[[str], str | None] = shutil.which,
                    environ: Mapping[str, str] | None = None,
                    isfile: Callable[[str], bool] = os.path.isfile) -> str | None:
    """nvidia-smi im PATH, sonst %SystemRoot%\\System32\\nvidia-smi.exe; None = keins."""
    found = which("nvidia-smi")
    if found:
        return found
    environ = os.environ if environ is None else environ
    root = environ.get("SystemRoot") or environ.get("SYSTEMROOT")
    if root:
        candidate = os.path.join(root, "System32", "nvidia-smi.exe")
        if isfile(candidate):
            return candidate
    return None


def nvidia_smi_command(exe: str, *, with_capability: bool = True) -> list[str]:
    fields = [f for f in NVIDIA_FIELDS if with_capability or f != "compute_cap"]
    return [exe, "--query-gpu=" + ",".join(fields), "--format=csv,noheader,nounits"]


def _na(value: str) -> bool:
    return not value or value.strip().strip("[]").upper() in ("N/A", "NOT SUPPORTED")


def _capability(text: str) -> tuple[int, int] | None:
    found = re.fullmatch(r"\s*(\d+)\.(\d+)\s*", text or "")
    return (int(found.group(1)), int(found.group(2))) if found else None


def parse_nvidia_smi(text: str, *, with_capability: bool = True) -> list[GpuCard] | None:
    """Ausgabe der Abfrage -> Karten. [] = keine Zeile (keine Karte); None =
    unbrauchbar (Fehlermeldung statt Zeilen, z.B. ein altes nvidia-smi ohne
    compute_cap)."""
    n = 4 if with_capability else 3
    cards: list[GpuCard] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.rsplit(",", n - 1)]
        if len(parts) != n or not parts[0]:
            return None
        if with_capability:
            name, cap_text, driver, memory = parts
            cap = None if _na(cap_text) else _capability(cap_text)
            if cap is None and not _na(cap_text):
                return None
        else:
            name, driver, memory = parts
            cap = None
        if _na(memory):
            mib = None
        elif memory.isdigit():
            mib = int(memory)
        else:
            return None
        if not re.match(r"\d", driver or ""):
            return None
        cards.append(GpuCard(name=name, capability=cap, driver=driver, memory_mib=mib))
    return cards


def _run_smi(cmd: list[str]) -> Any:
    """nvidia-smi starten: ohne Fenster, Zeitlimit NVIDIA_SMI_TIMEOUT_S."""
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=NVIDIA_SMI_TIMEOUT_S,
                          creationflags=_NO_WINDOW, check=False)


def nvidia_cards(*, runner: Callable[[list[str]], Any] | None = None,
                 which: Callable[[str], str | None] = shutil.which,
                 environ: Mapping[str, str] | None = None,
                 isfile: Callable[[str], bool] = os.path.isfile) -> list[GpuCard]:
    """NVIDIA-Karten (Qt-frei, nie im GUI-Thread, ohne autocue und torch).
    Leer bei: kein Werkzeug, keine Karte, Fehler, Zeitlimit. Kennt nvidia-smi
    compute_cap nicht (Fehlermeldung statt Zeilen): zweiter Versuch ohne."""
    exe = nvidia_smi_path(which=which, environ=environ, isfile=isfile)
    if exe is None:
        return []
    run = runner or _run_smi
    for with_cap in (True, False):
        try:
            done = run(nvidia_smi_command(exe, with_capability=with_cap))
        except (subprocess.TimeoutExpired, OSError, ValueError):
            return []
        found = None
        if getattr(done, "returncode", 1) == 0:
            found = parse_nvidia_smi(getattr(done, "stdout", "") or "", with_capability=with_cap)
        if found is not None:
            return found
    return []


def check_environment(cfg: Any, *, version_info: Sequence[int] | None = None,
                      find_spec: Callable[[str], Any] | None = None,
                      which: Callable[[str], str | None] = shutil.which,
                      cards: Iterable[GpuCard] | None = None,
                      smi_runner: Callable[[list[str]], Any] | None = None,
                      requirements: Sequence[str] = REQUIREMENTS,
                      min_python: tuple[int, int] = MIN_PYTHON,
                      start_packages: Sequence[str] = START_PACKAGES) -> Environment:
    """Voraussetzungen fuer autocue OHNE autocue zu importieren (M-08). Im
    Interpreter der App — autocue laeuft mit demselben (child_python).
    requirements/min_python/start_packages: fuer ein anderes Werkzeug mit
    derselben Installation (Klang-Modell, core/genre_setup)."""
    import sys
    version = tuple(version_info if version_info is not None else sys.version_info[:3])
    if find_spec is None:
        importlib.invalidate_caches()  # nach einer Installation im selben Prozess
        finder = importlib.util.find_spec
    else:
        finder = find_spec
    missing = []
    for package in package_names(requirements):
        try:
            spec = finder(import_name(package))
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            missing.append(package)
    ffmpeg = bool(_bridge.ffmpeg_dir_of(cfg)) or bool(which("ffmpeg"))
    if cards is None:
        cards = nvidia_cards(runner=smi_runner, which=which)
    return Environment(python=version, missing=tuple(missing), ffmpeg=ffmpeg, cards=tuple(cards),
                       min_python=tuple(min_python), start_packages=tuple(start_packages))


def python_text(env: Environment) -> str:
    version = ".".join(str(v) for v in env.python[:3])
    if env.python_ok:
        return _tr("Python {version}").format(version=version)
    return _tr("Python {version} – Auto-Cue braucht Python {minimum} oder neuer; die App selbst läuft "
               "weiter.").format(version=version, minimum="{}.{}".format(*MIN_PYTHON))


def packages_text(env: Environment) -> str:
    if not env.missing:
        return _tr("alle vorhanden")
    return _tr("es fehlen: {names}").format(names=", ".join(env.missing))


def ffmpeg_text(env: Environment) -> str:
    return _tr("vorhanden") if env.ffmpeg else _tr("fehlt")


def _gb(value: float) -> str:
    from musicautomate.core.i18n import get_language
    text = f"{value:.1f}"
    return text if get_language() == "en" else text.replace(".", ",")


def cards_text(cards: Sequence[GpuCard]) -> str:
    if not cards:
        return _tr("keine NVIDIA-Grafikkarte gefunden")
    first = cards[0]
    if first.memory_mib is None:
        return _tr("{name} – Treiber {driver}").format(name=first.name, driver=first.driver)
    return _tr("{name} – {gb} GB Grafikspeicher, Treiber {driver}").format(
        name=first.name, gb=_gb(first.memory_mib / 1024), driver=first.driver)


# --------------------------------------------------------------------------- Geraet (Vertrag 3.4)

DEVICE_CUDA = "cuda"
DEVICE_CPU = "cpu"
PROBLEM_TORCH_MISSING = "torch_fehlt"
PROBLEM_CPU_BUILD = "kein_cuda_build"
PROBLEM_NO_CARD = "keine_karte"
PROBLEM_CARD_UNUSABLE = "karte_nicht_nutzbar"
# Die Proberechnung scheiterte am vollen Grafikspeicher (ein anderes
# Programm belegt ihn gerade); Karte und torch sind in Ordnung (Vertrag 3.4).
PROBLEM_CARD_FULL = "karte_voll"
PROBLEM_FORCED = "erzwungen"
# device "cuda" + dieser Wert: ein Teil des Trainings wich mangels
# Grafikspeicher auf den Prozessor aus — der Bau ist gueltig (Vertrag 5).
PROBLEM_MEMORY = "speicher_reicht_nicht"


@dataclass(frozen=True)
class DeviceInfo:
    """Antwort von "autocue geraet": womit wuerde ein Bau JETZT rechnen?"""

    device: str | None
    problem: str | None
    detail: str
    torch: str | None
    cuda_build: str | None
    gpu_name: str | None = None
    gpu_memory_bytes: int | None = None
    gpu_capability: tuple[int, int] | None = None


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def device_info(doc: Any) -> DeviceInfo | None:
    """DeviceInfo aus dem geraet-Dokument (fehlende Felder werden None)."""
    if not isinstance(doc, Mapping):
        return None
    gpu = doc.get("gpu") if isinstance(doc.get("gpu"), Mapping) else {}
    memory = gpu.get("memory_bytes")
    device = doc.get("device") if doc.get("device") in (DEVICE_CUDA, DEVICE_CPU) else None
    return DeviceInfo(
        device=device, problem=_text(doc.get("problem")), detail=_text(doc.get("detail")) or "",
        torch=_text(doc.get("torch")), cuda_build=_text(doc.get("cuda_build")),
        gpu_name=_text(gpu.get("name")),
        gpu_memory_bytes=memory if isinstance(memory, int) and not isinstance(memory, bool) else None,
        gpu_capability=_capability(gpu.get("capability") or "") if isinstance(gpu.get("capability"), str)
        else None,
    )


def device_problem_text(problem: str | None, detail: str | None = None) -> str:
    """Grund in Klartext (Dialog-Schritt 1); unbekannte Werte roh (Leser sind
    tolerant, Vertrag 0)."""
    if problem == PROBLEM_CPU_BUILD:
        return _tr("Das installierte torch ist die Variante ohne Grafikkarten-Unterstützung.")
    if problem == PROBLEM_NO_CARD:
        return _tr("Keine nutzbare NVIDIA-Grafikkarte gefunden (keine Karte, oder der NVIDIA-Treiber fehlt "
                   "oder ist zu alt).")
    if problem == PROBLEM_CARD_UNUSABLE:
        return _tr("Die Grafikkarte wird von der installierten torch-Variante nicht unterstützt oder der "
                   "Treiber meldet einen Fehler: {detail}").format(detail=(detail or "").strip() or "–")
    if problem == PROBLEM_CARD_FULL:
        # Was los ist und was zu tun ist; die Zeile von torch (detail) gehoert
        # nicht in den Satz. "prüfe erneut": Schritt 1 "Erneut prüfen",
        # Schritt 3 "Gerät erneut prüfen" (beide sichtbar, Stufe fein F1).
        return _tr("Der Grafikspeicher ist gerade belegt (zum Beispiel durch ein Spiel oder ein anderes "
                   "Programm). Schließe es und prüfe erneut.")
    if problem == PROBLEM_TORCH_MISSING:
        return _tr("torch fehlt")
    return problem or ""


def device_text(env: Environment | None, info: DeviceInfo | None, *, checked: bool) -> str:
    """Zeile "Gerät" in Schritt 1. checked: geraet wurde gefragt (bzw. das
    autocue kann es nicht — dann ist info None und das Geraet unbekannt)."""
    if env is not None and not env.python_ok:
        # kein Knopf zum Installieren (Python zu alt): nicht "nach der Installation"
        return _tr("nicht prüfbar – Auto-Cue braucht Python {minimum} oder neuer").format(
            minimum="{}.{}".format(*MIN_PYTHON))
    if env is None or not env.start_ready or env.torch_missing:
        return _tr("noch nicht prüfbar – wird nach der Installation geprüft")
    if info is None:
        if checked:
            return _tr("unbekannt – ob eine Grafikkarte genutzt wird, zeigt sich erst beim Bau")
        return _tr("wird geprüft …")
    if info.device == DEVICE_CUDA:
        return _tr("Bau nutzt die Grafikkarte {name}").format(name=info.gpu_name or "NVIDIA")
    if info.device is None and info.problem in (None, PROBLEM_TORCH_MISSING):
        return _tr("noch nicht prüfbar – wird nach der Installation geprüft")
    return _tr("Bau würde OHNE Grafikkarte laufen: {reason}").format(
        reason=device_problem_text(info.problem, info.detail))


def needs_cpu_consent(info: DeviceInfo | None) -> bool:
    """Schritt 3: ein eigenes Haekchen ist Pflicht, wenn der Bau sicher auf
    dem Prozessor liefe. Unbekannt (kein geraet/1) verlangt keines."""
    return info is not None and info.device == DEVICE_CPU


_SHORT_PROBLEMS = {
    PROBLEM_CPU_BUILD: "torch ohne Grafikkarten-Unterstützung",
    PROBLEM_NO_CARD: "keine nutzbare NVIDIA-Grafikkarte",
    PROBLEM_CARD_UNUSABLE: "Grafikkarte nicht nutzbar",
    PROBLEM_CARD_FULL: "Grafikspeicher war beim Start belegt",
    PROBLEM_FORCED: "ausdrücklich ohne Grafikkarte gestartet",
}


def device_note(learning: Mapping[str, Any] | None) -> str:
    """Hinweis zum Geraet eines laufenden (bzw. mit last: gelaufenen) Baus
    fuer Dialog und Statuszeile: device "cpu" -> "ohne Grafikkarte –
    nicht empfohlen" (mit dem Grund aus device_problem); "cuda" +
    speicher_reicht_nicht -> der Satz zum Grafikspeicher (kein Fehler); ein
    unbekannter device_problem steht roh da; sonst ""."""
    if not isinstance(learning, Mapping):
        return ""
    device = learning.get("device")
    problem = learning.get("device_problem")
    problem = problem.strip() if isinstance(problem, str) and problem.strip() else None
    if device == DEVICE_CPU:
        text = _tr("ohne Grafikkarte – nicht empfohlen")
        if problem in _SHORT_PROBLEMS:
            return text + " (" + _tr(_SHORT_PROBLEMS[problem]) + ")"
        return text + (f" ({problem})" if problem else "")
    if device == DEVICE_CUDA and problem == PROBLEM_MEMORY:
        return _tr("Der Grafikspeicher reichte nicht für alles – ein Teil läuft ohne Grafikkarte und "
                   "dauert länger.")
    if device == DEVICE_CUDA and problem:
        return problem
    return ""


# --------------------------------------------------------------------------- torch-Variante

# Stand 04.12.2026. Quellen: PyTorch-Versionshinweise v2.8.0, v2.11.0, v2.12.0, v2.15.0
# (github.com/pytorch/pytorch/releases) und die Paketverzeichnisse download.pytorch.org/whl/<variante>/torch/.
# - PyPI liefert für Windows nur die CPU-Variante (torch 2.15.0: 0,13 GB).
# - cu132 (CUDA 13.2, torch 2.15.0, Python 3.11–3.15, Windows-Paket 2,1 GB): braucht NVIDIA-Treiber 580 oder
#   neuer und eine Karte ab Turing (Compute Capability 7.5: GTX 16xx, RTX 20xx und neuer).
# - cu126 (CUDA 12.6, zuletzt torch 2.14.1, Python 3.10–3.15, Windows-Paket 2,6 GB): für ältere Karten
#   (Maxwell, Pascal, Volta: Capability unter 7.5) und für ältere Treiber; kennt keine Karten ab Capability 10.
TORCH_INDEX_NEW = "https://download.pytorch.org/whl/cu132"
TORCH_INDEX_OLD = "https://download.pytorch.org/whl/cu126"
NEW_MIN_CAPABILITY = (7, 5)
NEW_MIN_DRIVER = 580
OLD_MAX_CAPABILITY = (9, 99)

VARIANT_NEW = "cu132"
VARIANT_OLD = "cu126"
VARIANT_CPU = "cpu"
VARIANT_INDEX = {VARIANT_NEW: TORCH_INDEX_NEW, VARIANT_OLD: TORCH_INDEX_OLD, VARIANT_CPU: None}
# Groesse des Windows-Pakets in GB (Tabelle oben, Stand 04.12.2026).
TORCH_DOWNLOAD_GB = {VARIANT_NEW: 2.1, VARIANT_OLD: 2.6, VARIANT_CPU: 0.13}
TABLE_DATE = "04.12.2026"

PLAN_NOTHING = "nichts"
PLAN_INSTALL = "installieren"
PLAN_DRIVER = "treiber"


@dataclass(frozen=True)
class TorchPlan:
    """Was mit torch zu tun ist: action PLAN_*, variant VARIANT_* (nur bei
    PLAN_INSTALL), replaces = ersetzt ein vorhandenes torch,
    newer_driver_hint = ein aktueller Treiber erlaubte die neuere Variante,
    needs_cpu_consent = CPU-Variante (nur mit dem Haekchen zur Installation der
    CPU-Variante in Dialog-Schritt 1, cpu_consent_text)."""

    action: str
    variant: str | None = None
    replaces: bool = False
    newer_driver_hint: bool = False

    @property
    def index_url(self) -> str | None:
        return VARIANT_INDEX.get(self.variant) if self.variant else None

    @property
    def size_gb(self) -> float | None:
        return TORCH_DOWNLOAD_GB.get(self.variant) if self.variant else None

    @property
    def needs_cpu_consent(self) -> bool:
        return self.action == PLAN_INSTALL and self.variant == VARIANT_CPU


def _variant_for(card: GpuCard | None) -> tuple[str, bool]:
    """(Variante bzw. PLAN_DRIVER, Hinweis "neuerer Treiber") fuer die erste Karte."""
    if card is None:
        return VARIANT_CPU, False
    cap = card.capability
    if cap is None or cap < NEW_MIN_CAPABILITY:
        return VARIANT_OLD, False
    driver = card.driver_major
    if driver is not None and driver >= NEW_MIN_DRIVER:
        return VARIANT_NEW, False
    if cap > OLD_MAX_CAPABILITY:
        return PLAN_DRIVER, False
    return VARIANT_OLD, True


def _installed_new(cuda_build: str | None) -> bool:
    found = re.match(r"\s*(\d+)", cuda_build or "")
    return bool(found) and int(found.group(1)) >= 13


def torch_plan(cards: Sequence[GpuCard], device: DeviceInfo | None, *, torch_installed: bool) -> TorchPlan:
    """Welche torch-Variante zu installieren ist (reine Funktion).
    Massgeblich ist die ERSTE Karte (autocue nutzt nur Geraet 0). device: die
    Antwort von geraet (None = nicht gefragt bzw. unbekannt)."""
    card = cards[0] if cards else None
    variant, hint = _variant_for(card)
    if not torch_installed:
        if variant == PLAN_DRIVER:
            return TorchPlan(PLAN_DRIVER)
        return TorchPlan(PLAN_INSTALL, variant, newer_driver_hint=hint)
    if device is None or device.device == DEVICE_CUDA or card is None:
        return TorchPlan(PLAN_NOTHING)
    if device.problem == PROBLEM_CPU_BUILD:
        if variant == PLAN_DRIVER:
            return TorchPlan(PLAN_DRIVER)
        return TorchPlan(PLAN_INSTALL, variant, replaces=True, newer_driver_hint=hint)
    if device.problem in (PROBLEM_NO_CARD, PROBLEM_CARD_UNUSABLE):
        # Variante fuer aeltere Karten anbieten, wenn die neue installiert ist
        # und die Karte sie braucht; sonst hilft nur ein neuerer Treiber.
        if variant == VARIANT_OLD and _installed_new(device.cuda_build):
            return TorchPlan(PLAN_INSTALL, VARIANT_OLD, replaces=True)
        return TorchPlan(PLAN_DRIVER)
    return TorchPlan(PLAN_NOTHING)


def plan_text(plan: TorchPlan) -> str:
    """Rat zum Plan ("" = nichts zu sagen)."""
    if plan.action == PLAN_DRIVER:
        return _tr("NVIDIA-Treiber aktualisieren ({driver} oder neuer), dann erneut prüfen.").format(
            driver=NEW_MIN_DRIVER)
    if plan.action == PLAN_INSTALL and plan.newer_driver_hint:
        return _tr("Installiert wird die Variante für ältere Karten und Treiber. Ein aktueller "
                   "NVIDIA-Treiber ({driver} oder neuer) erlaubt die neuere Variante.").format(
            driver=NEW_MIN_DRIVER)
    if plan.action == PLAN_INSTALL and plan.variant == VARIANT_OLD:
        return _tr("Installiert wird die Variante für ältere Karten.")
    return ""


def install_specs(env: Environment, plan: TorchPlan, requirements: Sequence[str] = REQUIREMENTS) -> list[str]:
    """Was installiert wird: fehlende Pakete (ausser torch) plus torch nach
    dem Plan (fehlt es, oder ersetzt der Plan das vorhandene)."""
    specs = [spec for spec in requirements
             if requirement_name(spec) in env.missing and requirement_name(spec) != TORCH]
    if plan.action == PLAN_INSTALL and (env.torch_missing or plan.replaces):
        specs.append(requirement_of(TORCH, requirements))
    return specs


def install_button_text(plan: TorchPlan, specs: Sequence[str]) -> str:
    """Beschriftung des Knopfs (Dialog-Schritt 1) mit der ungefaehren Groesse."""
    torch_in = any(requirement_name(s) == TORCH for s in specs)
    if torch_in and plan.variant in (VARIANT_NEW, VARIANT_OLD):
        gb = str(round(plan.size_gb or 0))  # "rund 2 GB" (Tabelle, Stand TABLE_DATE)
        if plan.replaces and len(specs) == 1:
            return _tr("Grafikkarten-Unterstützung installieren (ersetzt das vorhandene torch, lädt rund "
                       "{gb} GB)").format(gb=gb)
        return _tr("Fehlendes installieren (mit Grafikkarten-Unterstützung, lädt rund {gb} GB)").format(gb=gb)
    if torch_in and plan.variant == VARIANT_CPU:
        return _tr("Fehlendes installieren (ohne Grafikkarte – nicht empfohlen)")
    return _tr("Fehlendes installieren")


def size_note() -> str:
    return _tr("Größen: Stand {date}").format(date=TABLE_DATE)


# --------------------------------------------------------------------------- Installation

PHASE_DOWNLOAD = "laden"
PHASE_INSTALL = "installieren"
WHEELS_DIR = "wheels"
PIP_TAIL_LINES = 40
_PIP_COMMON = ("--disable-pip-version-check", "--no-input")


def wheels_dir(work_dir: str | os.PathLike) -> Path:
    """<APP_DATA_DIR>/autocue/wheels (work_dir der Bruecke)."""
    return Path(work_dir) / WHEELS_DIR


def download_commands(python: str, wheels: str | os.PathLike, specs: Sequence[str],
                      plan: TorchPlan) -> list[list[str]]:
    """Phase 1: torch mit Grafikkarten-Unterstuetzung aus dem
    PyTorch-Verzeichnis (eigener Aufruf), alles andere von PyPI."""
    base = [python, "-m", "pip", "download", "--only-binary=:all:", "-d", os.fspath(wheels),
            *_PIP_COMMON, "--progress-bar", "off"]
    torch_specs = [s for s in specs if requirement_name(s) == TORCH]
    others = [s for s in specs if requirement_name(s) != TORCH]
    cmds = []
    if torch_specs and plan.index_url:
        cmds.append(base + ["--index-url", plan.index_url, *torch_specs])
        torch_specs = []
    if others or torch_specs:
        cmds.append(base + [*others, *torch_specs])
    return cmds


_TORCH_WHEEL_RE = re.compile(r"^torch-([^-]+)-.+\.whl$", re.IGNORECASE)


def _release(version: str) -> tuple[int, ...]:
    """"2.15.0+cu132" -> (2, 15, 0) zum Vergleichen (Teile ohne Ziffern zaehlen 0)."""
    public = version.split("+", 1)[0]
    return tuple(int(part) if part.isdigit() else 0 for part in public.split("."))


def _local(version: str) -> str:
    return version.split("+", 1)[1].lower() if "+" in version else ""


def torch_version_of(filenames: Iterable[str], variant: str | None = None) -> str | None:
    """Version aus dem Dateinamen des geladenen torch ("2.15.0+cu132").
    variant (VARIANT_*): nur Dateien dieser Variante (lokaler Teil +cu132
    bzw. +cu126; CPU ohne lokalen Teil oder +cpu) — im wheels-Ordner kann
    nach einem abgebrochenen Laden noch eine andere Variante liegen.
    Von mehreren gilt die neueste."""
    found: list[str] = []
    for name in filenames:
        match = _TORCH_WHEEL_RE.match(os.path.basename(str(name)))
        if not match:
            continue
        version = match.group(1)
        local = _local(version)
        if variant == VARIANT_CPU and local not in ("", "cpu"):
            continue
        if variant in (VARIANT_NEW, VARIANT_OLD) and local != variant:
            continue
        found.append(version)
    return max(found, key=_release) if found else None


def install_command(python: str, wheels: str | os.PathLike, specs: Sequence[str],
                    torch_version: str | None) -> list[str]:
    """Phase 2: nur aus dem wheels-Ordner; torch mit der GENAUEN Version der
    geladenen Datei (ein blosses "torch" gaelte als erfuellt, ein
    CPU-torch bliebe)."""
    pinned = [f"torch=={torch_version}" if requirement_name(s) == TORCH and torch_version else s for s in specs]
    return [python, "-m", "pip", "install", "--no-index", "--find-links", os.fspath(wheels), *_PIP_COMMON,
            *pinned]


@dataclass
class InstallResult:
    ok: bool
    phase: str
    returncode: int | None = None
    tail: list[str] = field(default_factory=list)
    cancelled: bool = False
    torch_version: str | None = None


def run_pip(cmd: Sequence[str], *, on_line: Callable[[str], Any],
            cancel_check: Callable[[], bool] | None = None,
            popen: Callable[..., Any] | None = None) -> tuple[int | None, list[str], bool]:
    """Ein pip-Aufruf: Ausgabe zeilenweise an on_line, (Exit-Code, letzte
    Zeilen, abgebrochen). cancel_check nur fuer Phase 1 (Toeten ist dort
    unschaedlich); ohne cancel_check wird nie beendet, auch nicht nach Zeit."""
    import queue
    import threading
    import time

    starter = popen or subprocess.Popen
    proc = starter(list(cmd), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                   text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=_NO_WINDOW)
    lines: queue.Queue = queue.Queue()
    done = object()

    def pump() -> None:
        try:
            for line in iter(proc.stdout.readline, ""):
                lines.put(line.rstrip("\r\n"))
        except (OSError, ValueError):
            pass
        finally:
            lines.put(done)

    reader = threading.Thread(target=pump, name="pip-reader", daemon=True)
    reader.start()
    tail: list[str] = []
    cancelled = False
    eof = False
    while True:
        try:
            item = lines.get(timeout=0.2)
        except queue.Empty:
            item = None
        while item is not None:
            if item is done:
                eof = True
            elif item.strip():
                tail = (tail + [item])[-PIP_TAIL_LINES:]
                try:
                    on_line(item)
                except Exception:
                    pass
            try:
                item = lines.get_nowait()
            except queue.Empty:
                item = None
        if cancel_check is not None and not cancelled:
            try:
                wanted = bool(cancel_check())
            except Exception:
                wanted = False
            if wanted:
                cancelled = True
                try:
                    proc.kill()
                except OSError:
                    pass
        if proc.poll() is not None and (eof or cancelled):
            break
        if eof and proc.poll() is None:
            time.sleep(0.05)
    reader.join(timeout=1.0)
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    return proc.poll(), tail, cancelled


def install_packages(python: str, wheels: str | os.PathLike, specs: Sequence[str], plan: TorchPlan, *,
                     on_line: Callable[[str], Any], cancel_check: Callable[[], bool] | None = None,
                     on_phase: Callable[[str], Any] | None = None,
                     popen: Callable[..., Any] | None = None) -> InstallResult:
    """Phase 1 (laden, abbrechbar) und Phase 2 (installieren, NICHT
    abbrechbar); danach den wheels-Ordner loeschen. Scheitert Phase 2, bleibt
    er fuer einen neuen Versuch liegen. on_phase(PHASE_*) beim Beginn jeder
    Phase (der Dialog sperrt ab Phase 2 das Schliessen)."""
    folder = Path(wheels)
    folder.mkdir(parents=True, exist_ok=True)
    if on_phase is not None:
        on_phase(PHASE_DOWNLOAD)
    for cmd in download_commands(python, folder, specs, plan):
        code, tail, cancelled = run_pip(cmd, on_line=on_line, cancel_check=cancel_check, popen=popen)
        if cancelled or code != 0:
            return InstallResult(False, PHASE_DOWNLOAD, code, tail, cancelled)
    try:
        names = os.listdir(folder)
    except OSError:
        names = []
    version = torch_version_of(names, plan.variant) if any(requirement_name(s) == TORCH for s in specs) else None
    if on_phase is not None:
        on_phase(PHASE_INSTALL)
    code, tail, _ = run_pip(install_command(python, folder, specs, version), on_line=on_line,
                            cancel_check=None, popen=popen)
    if code != 0:
        return InstallResult(False, PHASE_INSTALL, code, tail, False, version)
    shutil.rmtree(folder, ignore_errors=True)
    return InstallResult(True, PHASE_INSTALL, code, tail, False, version)


def install_failure_text(result: InstallResult, *, min_python: tuple[int, int] = MIN_PYTHON) -> str:
    if result.cancelled:
        return _tr("Laden abgebrochen – es wurde nichts installiert.")
    if result.phase == PHASE_DOWNLOAD:
        return _tr("Laden fehlgeschlagen – es wurde nichts installiert. Häufige Ursachen: keine "
                   "Internetverbindung; oder für diese Python-Version gibt es von einem der Pakete noch kein "
                   "fertiges Paket – dann eine andere Python-Version ab {minimum} benutzen. Die Befehle "
                   "zum Installieren von Hand stehen in der Anleitung.").format(
            minimum="{}.{}".format(*min_python))
    return _tr("Installieren fehlgeschlagen – die geladenen Pakete bleiben liegen, du kannst es erneut "
               "versuchen.")


def no_restart_text() -> str:
    return _tr("Kein Neustart der App nötig: Auto-Cue läuft jedes Mal in einem frischen Prozess.")


# --------------------------------------------------------------------------- Library pruefen (Dialog-Schritt 2)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _dec(value: float) -> str:
    from musicautomate.core.i18n import get_language
    text = f"{value:.1f}"
    return text if get_language() == "en" else text.replace(".", ",")


def library_lines(doc: Mapping[str, Any]) -> list[str]:
    """Die Zahlen von einrichten --pruefen in Klartext. Alles ausser mp3,
    grid, cued, examples ist optional zu lesen: fehlt ein Feld, entfaellt
    seine Zeile."""
    lib = doc.get("library") if isinstance(doc.get("library"), Mapping) else {}
    lines = []
    mp3, grid, cued, examples = (_int(lib.get(k)) for k in ("mp3", "grid", "cued", "examples"))
    if mp3 is not None:
        lines.append((_tr("{n} MP3") if mp3 == 1 else _tr("{n} MP3s")).format(n=mp3))
    if grid is not None:
        lines.append(_tr("davon {n} von Serato analysiert").format(n=grid))
    if cued is not None:
        lines.append(_tr("davon {n} mit Hot Cues").format(n=cued))
    if examples is not None:
        if examples == 1:
            lines.append(_tr("davon {n} Lernbeispiel (mindestens ein Cue auf einem Taktanfang von Seratos "
                             "Raster)").format(n=examples))
        else:
            lines.append(_tr("davon {n} Lernbeispiele (mindestens ein Cue auf einem Taktanfang von Seratos "
                             "Raster)").format(n=examples))
    reachable = _int(lib.get("cues_reachable"))
    unreachable = lib.get("cues_unreachable")
    off = sum(_int(v) or 0 for v in unreachable.values()) if isinstance(unreachable, Mapping) else None
    if reachable is not None and off is not None:
        if reachable == 1:
            lines.append(_tr("{n} Cue auf einem Taktanfang, {off} daneben").format(n=reachable, off=off))
        else:
            lines.append(_tr("{n} Cues auf einem Taktanfang, {off} daneben").format(n=reachable, off=off))
    elif reachable is not None:
        if reachable == 1:
            lines.append(_tr("{n} Cue auf einem Taktanfang").format(n=reachable))
        else:
            lines.append(_tr("{n} Cues auf einem Taktanfang").format(n=reachable))
    named = lib.get("named")
    if isinstance(named, Mapping):
        parts = [f"»{name}« {count}" for name, count in named.items() if _int(count)]
        if parts:
            lines.append(_tr("benannte End-Cues: {list}").format(list=", ".join(parts)))
    top = lib.get("cue_names_top")
    if isinstance(top, list):
        parts = [f"{item[0]} ({item[1]})" for item in top
                 if isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], str)]
        if parts:
            lines.append(_tr("häufigste Cue-Namen: {list}").format(list=", ".join(parts)))
    tool_only = _int(lib.get("tool_only"))
    if tool_only:
        lines.append(_tr("{n} nur mit Cues von Auto-Cue (zählen nicht als Handarbeit)").format(n=tool_only))
    excluded = _int(lib.get("excluded"))
    if excluded:
        lines.append(_tr("{n} in ausgeschlossenen Ordnern").format(n=excluded))
    unreadable = _int(lib.get("unreadable"))
    if unreadable:
        lines.append(_tr("{n} nicht lesbar").format(n=unreadable))
    other = lib.get("other_audio")
    if isinstance(other, Mapping):
        counts = {str(k): _int(v) for k, v in other.items() if _int(v)}
        if counts:
            total, listed = sum(counts.values()), ", ".join(f"{k} {v}" for k, v in counts.items())
            if total == 1:
                lines.append(_tr("{n} Datei in einem anderen Format ({list}) bleibt außen vor – Auto-Cue kann "
                                 "nur MP3").format(n=total, list=listed))
            else:
                lines.append(_tr("{n} Dateien in anderen Formaten ({list}) bleiben außen vor – Auto-Cue kann "
                                 "nur MP3").format(n=total, list=listed))
    return lines


@dataclass(frozen=True)
class LibraryVerdict:
    """ready: der Bau darf starten; can_continue: Weiter erlaubt;
    choose_other: anderen Ordner waehlen anbieten; lines: was zu tun ist."""

    ready: bool
    can_continue: bool
    choose_other: bool
    lines: tuple[str, ...]
    examples: int = 0


def library_verdict(doc: Mapping[str, Any]) -> LibraryVerdict:
    """ready oder die Gruende (problems, library.problem) mit dem, was zu tun
    ist (Dialog-Schritt 2)."""
    lib = doc.get("library") if isinstance(doc.get("library"), Mapping) else {}
    problems = [p for p in doc.get("problems") or () if isinstance(p, str)]
    minimum_obj = doc.get("minimum") if isinstance(doc.get("minimum"), Mapping) else {}
    minimum = _int(minimum_obj.get("examples"))
    examples = _int(lib.get("examples")) or 0
    ready = doc.get("ready") is True and not problems
    lines: list[str] = []
    choose_other = False
    for problem in problems:
        if problem == "zu_wenig_beispiele":
            lines.append(_tr("Zu wenige Lernbeispiele: {n}, nötig sind mindestens {minimum}. Setze in Serato "
                             "von Hand Cues in mehr Tracks (auf Taktanfänge). Das ist nur die technische "
                             "Untergrenze – mehr Beispiele geben ein besseres Modell; wie viele es für ein "
                             "gutes braucht, ist nicht gemessen.").format(n=examples, minimum=minimum or "?"))
        elif problem == "cues_nicht_auf_takt":
            lines.append(_tr("Deine Cues sitzen meist nicht auf einem Taktanfang von Seratos Raster – Auto-Cue "
                             "lernt nur Cues auf Taktanfängen. Prüfe in Serato das Raster der Tracks."))
        elif problem == _bridge.FREMD_BESCHRIEBEN:
            lines.append(_tr("Diese Library wird schon auf einem anderen Rechner von Auto-Cue beschrieben. "
                             "Je Library darf das nur EIN Rechner."))
        elif problem == _bridge.LIBRARY_UNGEEIGNET:
            reason = lib.get("problem") if isinstance(lib.get("problem"), str) else ""
            lines.append(_tr("{reason} – anderen Ordner wählen").format(reason=reason.strip() or problem))
            choose_other = True
        elif problem == _bridge.LIBRARY_FEHLT:
            lines.append(_tr("Diesen Ordner gibt es nicht – anderen Ordner wählen."))
            choose_other = True
        elif problem == _bridge.NICHT_UNTERSTUETZT:
            lines.append(_tr("Auto-Cue baut Modelle nur unter Windows."))
        elif problem == _bridge.VORAUSSETZUNG_FEHLT:
            env = doc.get("environment") if isinstance(doc.get("environment"), Mapping) else {}
            missing = [m for m in env.get("missing") or () if isinstance(m, str)]
            lines.append(_tr("Es fehlen noch: {names} – in Schritt 1 installieren.").format(
                names=", ".join(missing) or "?"))
        else:
            lines.append(problem)
    if not problems and not ready:
        lines.append(_tr("Die Library ist noch nicht bereit."))
    grid = _int(lib.get("grid"))
    if not ready and grid == 0 and _int(lib.get("mp3")):
        lines.append(_tr("Serato muss die Tracks analysiert haben (Raster)."))
    can_continue = ready
    return LibraryVerdict(ready, can_continue, choose_other, tuple(lines), examples)


# Gruende aus Vertrag 2 ohne eigene Konstante in der Bruecke (EXIT_REASONS 5, 6)
REASON_LOCK_BUSY = "sperre_belegt"
REASON_LEDGER = "ledger_fehler"


def refusal_text(reason: str, doc: Mapping[str, Any] | None = None) -> str:
    """Ablehnung eines Auftrags der Einrichtung (Gruende aus Vertrag 2) in
    Klartext mit Rat; "" fuer unbekannte Gruende (der Dialog zeigt sie dann
    roh). doc: das Ergebnisdokument (state_dir, missing), wenn vorhanden."""
    doc = doc if isinstance(doc, Mapping) else {}
    if reason == REASON_LOCK_BUSY:
        return _tr("Auto-Cue setzt gerade Cues (die Schreibsperre ist belegt) – später erneut versuchen.")
    if reason == REASON_LEDGER:
        state_dir = doc.get("state_dir")
        if isinstance(state_dir, str) and state_dir.strip():
            # seit int2 auch bei einem nicht LESBAREN Ordner (Stufe fein F6.2)
            return _tr("Auto-Cue kann seinen Zustandsordner {path} nicht lesen oder beschreiben – Speicherplatz "
                       "und Zugriffsrechte prüfen.").format(path=state_dir.strip())
        return _tr("Auto-Cue kann seinen Zustandsordner nicht lesen oder beschreiben – Speicherplatz und "
                   "Zugriffsrechte prüfen.")
    if reason == _bridge.NICHT_UNTERSTUETZT:
        return _tr("Auto-Cue baut Modelle nur unter Windows.")
    if reason == _bridge.LAEUFT_SCHON:
        return _tr("Es läuft schon ein Bau – sein Fortschritt wird angezeigt.")
    if reason == _bridge.LIBRARY_FEHLT:
        return _tr("Diesen Ordner gibt es nicht – anderen Ordner wählen.")
    if reason == _bridge.FREMD_BESCHRIEBEN:
        return _tr("Diese Library wird schon auf einem anderen Rechner von Auto-Cue beschrieben. "
                   "Je Library darf das nur EIN Rechner.")
    if reason == _bridge.VORAUSSETZUNG_FEHLT:
        missing = [m for m in doc.get("missing") or () if isinstance(m, str)]
        return _tr("Es fehlen noch: {names} – in Schritt 1 installieren.").format(names=", ".join(missing) or "?")
    return ""


_INTERNAL_ERROR = "Interner Fehler:"


def device_failure_text(reason: str, doc: Mapping[str, Any] | None = None, error: str | None = None) -> str:
    """Warum geraet nicht geantwortet hat, fuer "Gerät: konnte nicht geprüft
    werden: …" (04.12.2026). Ein Absturz
    (Grund abgebrochen/fehler, message "Interner Fehler: …" bzw. kein
    Dokument) ist KEINE Ablehnung: eigener Text mit dem Kern der Meldung.
    Zeitlimit eigens; bekannte Gruende wie refusal_text."""
    doc = doc if isinstance(doc, Mapping) else {}
    message = doc.get("message") if isinstance(doc.get("message"), str) else ""
    message = message.strip()
    if reason == _bridge.ZEITLIMIT:
        return _tr("die Geräteprüfung von Auto-Cue hat nicht rechtzeitig geantwortet")
    if reason in (_bridge.FEHLER, _bridge.ABGEBROCHEN):
        detail = message[len(_INTERNAL_ERROR):].strip() if message.startswith(_INTERNAL_ERROR) else message
        detail = detail or (error or "").strip()
        text = _tr("die Geräteprüfung von Auto-Cue ist abgestürzt")
        return f"{text} ({detail})" if detail else text
    text = refusal_text(reason, doc) or _tr("autocue hat abgelehnt: {reason}").format(reason=reason or "?")
    if message:
        text += " – " + message
    return text


def not_learned_text() -> str:
    """Was Auto-Cue NICHT lernt."""
    return _tr("Nicht gelernt werden: Farben und Slot-Reihenfolge der Cues, Cue-Namen außer „last 32/24/16“, "
               "Loops und Flips. Cues, die ein anderes Werkzeug gesetzt hat, zählen wie deine Handarbeit.")


# --------------------------------------------------------------------------- Bau und Ergebnis (Dialog-Schritt 3/4)

_PHASE_TEXTS = {
    "scan": "Tracks einlesen",
    "merkmale": "Merkmale berechnen",
    "training": "Modell trainieren",
    "bewertung": "Modell prüfen",
    "speichern": "Modell speichern",
}


def _duration(seconds: float) -> str:
    minutes = max(0, int(seconds // 60))
    hours, minutes = divmod(minutes, 60)
    if hours:
        return _tr("{h} h {m} min").format(h=hours, m=minutes)
    return _tr("{m} min").format(m=minutes)


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def progress_lines(learning: Mapping[str, Any], *, now: datetime | None = None) -> list[str]:
    """Fortschritt eines laufenden Baus fuer den Dialog: Schritt n von m
    (phase_total aus dem Dokument), Name, done/total, detail, Laufzeit seit
    started_at, eta_s nur wenn geliefert, Geraet sobald bekannt. KEINE
    Angabe zur Gesamtdauer."""
    lines = []
    phase = learning.get("phase")
    n, total_phases = _int(learning.get("phase_n")), _int(learning.get("phase_total"))
    if isinstance(phase, str) and phase and n and total_phases:
        name = _tr(_PHASE_TEXTS[phase]) if phase in _PHASE_TEXTS else phase
        text = _tr("Schritt {n} von {total}: {phase}").format(n=n, total=total_phases, phase=name)
        done, total = _int(learning.get("done")), _int(learning.get("total"))
        if done is not None and total:
            text += f" ({done}/{total})"
        lines.append(text)
    else:
        lines.append(_tr("Der Bau startet …"))
    detail = learning.get("detail")
    if isinstance(detail, str) and detail.strip():
        lines.append(detail.strip())
    started = _parse_time(learning.get("started_at"))
    times = []
    if started is not None:
        current = now or datetime.now(started.tzinfo)
        if current.tzinfo is None and started.tzinfo is not None:
            current = current.replace(tzinfo=started.tzinfo)
        try:
            times.append(_tr("läuft seit {time}").format(time=_duration((current - started).total_seconds())))
        except TypeError:
            pass
    eta = _num(learning.get("eta_s"))
    if eta is not None and eta >= 0:
        times.append(_tr("noch etwa {time}").format(time=_duration(eta)))
    if times:
        lines.append(", ".join(times))
    device = learning.get("device")
    if device == DEVICE_CUDA and not learning.get("device_problem"):
        lines.append(_tr("mit Grafikkarte"))
    note = device_note(learning)
    if note:
        lines.append(note)
    if learning.get("stop_requested") is True:
        lines.append(_tr("wird beendet …"))
    return lines


def _quality_ok(quality: Any) -> bool:
    if not isinstance(quality, Mapping):
        return False
    return all(_num(quality.get(k)) is not None for k in ("precision", "recall"))


def _per100(value: Any) -> int:
    return int(round((_num(value) or 0.0) * 100))


def use_advised(last: Mapping[str, Any]) -> bool:
    """Rat zum Verwenden: nur fuer einen gebauten Stand; schlechter als die
    Vergleichsregel (ci_high < 0) -> abraten (nicht verbieten)."""
    if last.get("result") != "uebernommen":
        return False
    quality = last.get("quality") if isinstance(last.get("quality"), Mapping) else {}
    delta = quality.get("delta_f1") if isinstance(quality.get("delta_f1"), Mapping) else None
    if delta is not None and _num(delta.get("ci_high")) is not None and _num(delta.get("ci_high")) < 0:
        return False
    return True


def _quality_lines(last: Mapping[str, Any]) -> list[str]:
    quality = last.get("quality")
    if not _quality_ok(quality):
        return [_tr("Qualität konnte nicht gemessen werden.")]
    lines = [_tr("Von 100 vorgeschlagenen Cues lagen {p} genau auf einem Takt, auf dem auch du einen gesetzt "
                 "hast; von 100 deiner Cues wurden {r} getroffen.").format(
        p=_per100(quality.get("precision")), r=_per100(quality.get("recall")))]
    base = quality.get("baseline")
    if _quality_ok(base):
        lines.append(_tr("Zum Vergleich die einfache Regel „Cues immer an den häufigsten Stellen“: {p} von 100 "
                         "bzw. {r} von 100.").format(p=_per100(base.get("precision")),
                                                      r=_per100(base.get("recall"))))
    else:
        # Fehlt ein Wert -> "konnte nicht gemessen werden" statt still
        # wegzulassen
        lines.append(_tr("Vergleich mit der einfachen Regel konnte nicht gemessen werden."))
    proposed, own = _num(quality.get("proposed_per_track")), _num(quality.get("cues_per_track"))
    if proposed is not None and own is not None:
        lines.append(_tr("Das Modell schlägt im Mittel {p} Cues je Track vor, du hast im Mittel {c} "
                         "gesetzt.").format(p=_dec(proposed), c=_dec(own)))
    delta = quality.get("delta_f1")
    if isinstance(delta, Mapping):
        low, high = _num(delta.get("ci_low")), _num(delta.get("ci_high"))
        if low is not None and high is not None:
            if low > 0:
                lines.append(_tr("Der Vorsprung vor der Vergleichsregel ist gesichert."))
            elif high < 0:
                lines.append(_tr("Das Modell ist schlechter als die Vergleichsregel – Verwenden wird nicht "
                                 "empfohlen."))
            else:
                lines.append(_tr("Ein Vorsprung vor der Vergleichsregel ist nicht gesichert."))
    return lines


def result_lines(last: Mapping[str, Any]) -> list[str]:
    """Ergebnis des letzten Baus (Schritt 4). Nennt als "gebaut aus" trained,
    nie examples."""
    result = last.get("result")
    lines: list[str] = []
    if result == "uebernommen":
        version = last.get("version") if isinstance(last.get("version"), str) else ""
        if version:
            lines.append(_tr("Neues Modell {version}").format(version=version))
        trained, held_out = _int(last.get("trained")), _int(last.get("held_out"))
        if trained is not None and held_out is not None:
            lines.append(_tr("gebaut aus {trained} Tracks, geprüft an {held} zurückgehaltenen").format(
                trained=trained, held=held_out))
        elif trained is not None:
            lines.append(_tr("gebaut aus {trained} Tracks").format(trained=trained))
        skipped = _int(last.get("skipped_files"))
        if skipped:
            lines.append(_tr("{n} Tracks konnten nicht gelesen werden oder hatten nach dem Einlesen keinen Cue "
                             "auf einem Takt").format(n=skipped))
        lines.extend(_quality_lines(last))
        if held_out is not None:
            lines.append(_tr("Geprüft an {n} zurückgehaltenen Tracks – bei wenigen Tracks schwanken diese Zahlen "
                             "stark.").format(n=held_out))
        before = last.get("active_before")
        if isinstance(before, Mapping) and isinstance(before.get("version"), str):
            quality = before.get("quality")
            if _quality_ok(quality):
                lines.append(_tr("Bisheriges Modell {version}: {p} von 100 bzw. {r} von 100 – gemessen an "
                                 "verschiedenen zurückgehaltenen Tracks, deshalb nur ein Anhalt.").format(
                    version=before["version"], p=_per100(quality.get("precision")),
                    r=_per100(quality.get("recall"))))
            else:
                lines.append(_tr("Bisheriges Modell {version}: keine gespeicherten Zahlen.").format(
                    version=before["version"]))
    elif result in ("abgelehnt", "nicht_besser"):
        lines.append(_tr("Modell zu ungenau – mehr Tracks mit sauberen Cues sammeln und neu bauen."))
    elif result == "abgebrochen":
        lines.append(_tr("Der Bau wurde abgebrochen. Es wurde nichts eingeschaltet."))
    elif result == "fehler":
        reason = last.get("reason")
        if reason == "zu_wenig_beispiele":
            lines.append(_tr("Es gab zu wenige Tracks mit Cues auf dem Takt – in Serato mehr Tracks cuen und "
                             "neu bauen."))
        elif reason == "unterbrochen":
            lines.append(_tr("Der Bau wurde unterbrochen (z. B. Rechner neu gestartet) – bitte neu starten."))
        elif reason == _bridge.VORAUSSETZUNG_FEHLT:
            lines.append(_tr("Voraussetzungen fehlen – in Schritt 1 prüfen und installieren."))
        else:
            lines.append(_tr("Der Bau ist fehlgeschlagen."))
        message = last.get("message")
        if isinstance(message, str) and message.strip():
            lines.append(message.strip())
    note = finished_device_note(last)
    if note:
        lines.append(note)
    return lines


def finished_device_note(last: Mapping[str, Any] | None) -> str:
    """Hinweis zum Geraet eines BEENDETEN Baus (Ergebnis, Stufe fein F4):
    wie device_note, nur der Rueckfall auf den Prozessor (cuda +
    speicher_reicht_nicht) als eigener Satz in der Vergangenheit. Die rohe
    last.message kommt dabei nie dazu (bei keinem Ausgang): ihr erster Satz
    wiederholt das Ergebnis, der Rest nennt interne Bausteine ("crnn") auf
    Deutsch; die Einzelheiten stehen in lauf.log (Vertrag 5).
    Nur ein zu Ende gerechneter Bau behauptet, ein Teil sei ohne Karte
    gerechnet worden; nach "abgebrochen"/"fehler" wurde nichts fertig."""
    if isinstance(last, Mapping) and last.get("device") == DEVICE_CUDA \
            and last.get("device_problem") == PROBLEM_MEMORY:
        if last.get("result") in ("abgebrochen", "fehler"):
            return _tr("Der Grafikspeicher reichte nicht für alles – ein Teil sollte ohne Grafikkarte gerechnet "
                       "werden.")
        return _tr("Der Grafikspeicher reichte nicht für alles – ein Teil wurde ohne Grafikkarte gerechnet.")
    return device_note(last)


def next_steps_text(previous: str | None) -> str:
    """Nach "Modell verwenden": was jetzt zu tun ist."""
    text = _tr("Auto-Cue ist eingeschaltet. So geht es weiter: Tracks im Modul Export in die Library "
               "exportieren → Serato analysiert sie → Serato schließen → im Modul Auto-Cue „Cues setzen“.")
    if previous:
        text += " " + _tr("Zum vorherigen Modell ({version}) kannst du jederzeit zurück – wie, steht in der "
                          "Anleitung.").format(version=previous)
    return text
