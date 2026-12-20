"""Inference: the production model proposes cues for any MP3 with a Serato beat grid.

    production = load_production()               # the active model version (see WHICH MODEL)
    track = track_input_for(path)                # TrackInput of a file inside or outside the library
    cues = propose(production, track)            # list[PredCue], sorted by time, at most 8
    proposal = propose_file(production, path)    # the same with the skip rules, never raises

Nothing here writes audio files; autocue.tagwrite does that (see autocue.cli).

WHICH MODEL
load_production(path) loads that production directory. load_production() (path None) loads
the version the registry names (autocue.registry): the one in <state>/models/current.json,
else the factory model models/production (version "werk-20261116"). When the pointer is
broken, or the version it names cannot be loaded, the factory is loaded instead and
Production.warning says why (German; the caller shows it). Production.version names the
loaded version. Without a factory model (every computer but the owner's) nothing falls back:
no active version, or one that does not load, is a ProductionError (exit 4).

END CUES IN PROPOSALS
Proposals decode with the production's decoder parameters, except for the end rule
(autocue.decode, END RULE): end_rule None means DEFAULT_END_RULE ("never": no "last 24" /
"last 16"; "last 32" and the unnamed cues come out as with "model"), whatever the stored
parameters say. proposal_params gives the parameters really used; propose_file puts them
into Proposal.decode_params, so a writer can record them.

PRODUCTION FILES
A production directory holds production.json

    {"format": "autocue-production/1", "model_module": "...", "model_class": "...",
     "decode_params": {...DecodeParams fields...}, "meta": {...}}

and the sub-path "model", written by the model class's save(path) and read by its
classmethod load(path). meta is free-form (created, recipe, tracks, CV and test numbers);
its feature_version has to equal autocue.features.FEATURE_VERSION.

TRACKS
The tags are scanned with library.scan_track. A file under the library root gets the root,
id and genre cluster it has in the index; for any other file the folder holding it plays
the genre folder, matched ignoring case, spaces, "-" and "_" (".../hard style/new.mp3" ->
"hardcore", unknown folder names -> "other"), unless a cluster is given explicitly.
Features come from the feature cache when the manifest entry of the track still matches
its path, size and mtime, otherwise they are computed from the audio; the cache is never
written. The TrackInput is built exactly as dataset.Dataset.load_input builds it. There is
no locked-test guard here (as in features.load_features): this is for production use;
training and evaluation read their inputs through autocue.dataset.Dataset.

GRID CHECK
propose_file(..., grid_check=True) (what vorschlag does) adds to an OK proposal the verdict of
autocue.gridcheck: does Serato's grid stay on the audio (contract autocue-ma/1, section 9)?
It runs after the proposal and on the same decoded signal and frame features the features
were computed from; with features from the cache the file is decoded for it alone. It changes
nothing in the proposal, and any failure gives "unbekannt".

EXCLUDED FOLDERS
excluded_folders() (autocue.library, the one source; status and the choice of training
examples use it too) are genre folders left alone: on every computer "samples" (scratch
samples and vocal snippets, no music), on the owner's computer (paths.ALLOWED_MACHINES) also
the folders named in his owner file (OWNER_EXCLUDED_FOLDERS); the computer name is read at every call. Every file whose
genre folder (as above; matched ignoring case, spaces, "-" and "_") is one of them gets EXCLUDED,
whatever its tags, also with replace_existing. Only a file that cannot be scanned at all
stays FAILED. There is no switch to turn this off.
"""

import importlib
import json
import shutil
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, Self

import numpy as np
from numpy.typing import NDArray

from autocue import gridcheck, registry, state
from autocue.audio import decode, mp3_header
from autocue.dataset import BAR_TIME_TOLERANCE_S, FEATURE_SCALARS, Features, TrackInput, read_features
from autocue.decode import DecodeParams, decode_track
from autocue.evaluate import PredCue
from autocue.features import (
    FEATURE_VERSION,
    FrameFeatures,
    cache_path,
    features_from_signal,
    frame_features,
    header_lag_s,
    load_manifest,
)
from autocue.grid import Grid
from autocue.gridcheck import GridCheck
from autocue.library import EXCLUDED_FOLDERS, excluded_folders, is_excluded_folder  # noqa: F401 - re-exported (one source)
from autocue.library import GENRE_CLUSTERS, CueRecord, TrackRecord, scan_track
from autocue.library import folder_key as _folder_key
from autocue.paths import FEATURES_DIR, LIBRARY_ROOT, PRODUCTION_DIR
from autocue.probs import N_PROB_CLASSES, as_marginals

PRODUCTION_FORMAT = "autocue-production/1"
PRODUCTION_FILE = registry.PRODUCTION_FILE  # "production.json"
MODEL_SUBPATH = registry.MODEL_SUBPATH  # "model"
MAX_PROPOSED = 8  # Serato hot cue slots
CLUSTERS = (*GENRE_CLUSTERS, "other")
DEFAULT_END_RULE = "never"  # end rule of proposals when the caller gives none (see END CUES IN PROPOSALS)

# Proposal.status values
OK, NO_GRID, HAS_CUES, FAILED, EXCLUDED = "ok", "kein_grid", "hat_cues", "fehler", "ausgeschlossen"
NO_GRID_MESSAGE = "kein Beatgrid: erst in Serato analysieren"


class ProductionError(Exception):
    """No usable production model (missing, unreadable or built for other features); German message."""


class NoGridError(ValueError):
    """The file has no Serato beat grid with markers; German message."""


class ProductionModel(Protocol):
    """What a production model class provides (autocue.probs.ProbModel plus save/load)."""

    def predict_proba(self, track: TrackInput) -> NDArray[np.floating]: ...

    def save(self, path: Path) -> None: ...

    @classmethod
    def load(cls, path: Path) -> Self: ...


@dataclass(frozen=True)
class Production:
    """A loaded production directory."""

    model: ProductionModel
    params: DecodeParams  # as stored in production.json (proposals change the end rule: proposal_params)
    meta: dict[str, Any]
    path: Path
    model_name: str  # "module.Class"
    version: str = ""  # registry version, e.g. "werk-20261116" ("" for a Production built by hand)
    warning: str | None = None  # German: why another version than the pointer's was loaded


@dataclass(frozen=True)
class Proposal:
    """Result for one file: status OK, NO_GRID, HAS_CUES, FAILED or EXCLUDED, and why (message)."""

    path: Path
    status: str
    message: str = ""
    existing: tuple[CueRecord, ...] = ()
    proposed: tuple[PredCue, ...] = ()
    grid: Grid | None = None  # the grid the proposal was computed on
    features_source: str | None = None  # "cache" or "audio"
    genre_cluster: str | None = None
    decode_params: DecodeParams | None = None  # the parameters the proposal was decoded with (status OK)
    grid_check: GridCheck | None = None  # status OK with propose_file(grid_check=True): see GRID CHECK


@dataclass(frozen=True)
class _Audio:
    """A decoded file as its features are computed from it; kept for the grid check."""

    y: NDArray[np.float32]
    lag_s: float  # header lag (features.header_lag_s), what both the features and gridcheck.check_grid take
    frames: FrameFeatures


@dataclass(frozen=True)
class PreparedTrack:
    """A file's freshly scanned tags and its model input."""

    record: TrackRecord
    input: TrackInput
    features_source: str  # "cache" or "audio"


# --------------------------------------------------------------------------- production directory


def save_production(
    model: ProductionModel, params: DecodeParams, meta: dict[str, Any], path: Path = PRODUCTION_DIR,
    *, retried: "state.Retried | None" = None,
) -> Path:
    """Write model (model.save(path / "model")) and production.json; returns production.json.

    meta gets "created" and "feature_version" unless it has them. The whole directory is
    built next to path ("<name>.new") and then swapped in, so an interrupted save never
    mixes old and new model files: path then holds the old or the new model, or is missing
    while the old one waits in "<name>.old". Whatever else was in path is replaced.
    The renames are patient (state.replace_patiently; retried is told about a late success).
    When the swap finally fails, the old model is moved back to path (if that fails as well,
    it waits in "<name>.old" as above) and the new one stays in "<name>.new"; the next save
    removes both leftovers.
    """
    path = Path(path)
    cls = type(model)
    if cls.__module__ == "__main__" or "." in cls.__qualname__:
        raise ValueError(f"model class {cls.__module__}.{cls.__qualname__} cannot be imported by load_production")
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "feature_version": FEATURE_VERSION, **meta}
    if meta["feature_version"] != FEATURE_VERSION:
        raise ValueError(f"meta feature_version {meta['feature_version']} != FEATURE_VERSION {FEATURE_VERSION}")
    staging, old = path.with_name(path.name + ".new"), path.with_name(path.name + ".old")
    for leftover in (staging, old):
        if leftover.exists():
            shutil.rmtree(leftover)
    staging.mkdir(parents=True)
    model.save(staging / MODEL_SUBPATH)
    document = {
        "format": PRODUCTION_FORMAT,
        "model_module": cls.__module__,
        "model_class": cls.__qualname__,
        "decode_params": asdict(params),
        "meta": meta,
    }
    (staging / PRODUCTION_FILE).write_text(json.dumps(document, ensure_ascii=False, indent=1), encoding="utf-8")
    moved_aside = path.exists()
    if moved_aside:
        state.replace_patiently(path, old, retried=retried)
    try:
        state.replace_patiently(staging, path, retried=retried)
    except OSError:
        if moved_aside:
            try:
                state.replace_patiently(old, path, retried=retried)
            except OSError:
                pass  # the old model waits in <name>.old (docstring); the swap's error is the one raised
        raise
    if old.exists():
        shutil.rmtree(old)
    return path / PRODUCTION_FILE


def load_production(path: Path | None = None) -> Production:
    """Load a production directory, by default the active version (see WHICH MODEL).

    ProductionError with a German message when that fails: for an explicit path, or when
    even the factory model cannot be loaded.
    """
    directory, version, warning = registry.resolve_production_dir(None if path is None else Path(path))
    if directory is None:
        problem = "Kein Modell: auf diesem Rechner ist noch keines gebaut und aktiviert"
        raise ProductionError(f"{problem} ({warning})" if warning else problem)
    try:
        production = _load_directory(directory)
    except ProductionError as exc:
        if path is not None or version == registry.FACTORY_VERSION or not registry.factory_available():
            raise
        warning = f"Modellversion {version} nicht ladbar ({exc}) – es gilt das Werksmodell {registry.FACTORY_VERSION}."
        directory, version = registry.factory_dir(), registry.FACTORY_VERSION
        production = _load_directory(directory)
    return replace(production, version=version, warning=warning)


def _load_directory(path: Path) -> Production:
    path = Path(path)
    document = _read_production_json(path)
    meta = document.get("meta")
    if not isinstance(meta, dict):
        raise ProductionError(f"{path / PRODUCTION_FILE}: Feld 'meta' fehlt")
    if "feature_version" not in meta:
        raise ProductionError(f"Das Modell in {path} wurde ohne Feature-Version gespeichert – Produktionsmodell neu speichern.")
    if meta["feature_version"] != FEATURE_VERSION:
        raise ProductionError(
            f"Das Modell in {path} wurde mit Feature-Version {meta['feature_version']} trainiert, "
            f"autocue rechnet mit Version {FEATURE_VERSION} – Modell neu trainieren."
        )
    try:
        module_name, class_name = document["model_module"], document["model_class"]
        decode_params = document["decode_params"]
    except KeyError as exc:
        raise ProductionError(f"{path / PRODUCTION_FILE} ist unvollständig: es fehlt {exc}") from exc
    try:
        params = DecodeParams(**decode_params)
    except (TypeError, ValueError) as exc:  # unknown fields, no mapping, or a field DecodeParams refuses
        raise ProductionError(
            f"{path / PRODUCTION_FILE} passt nicht zu dieser autocue-Version – Produktionsmodell neu speichern "
            f"(Decoder-Parameter: {exc})"
        ) from exc
    model_path = path / MODEL_SUBPATH
    if not model_path.exists():
        raise ProductionError(f"Modelldaten fehlen: {model_path} – das Modell wurde noch nicht (fertig) trainiert.")
    try:
        cls = getattr(importlib.import_module(module_name), class_name)
    except Exception as exc:  # also ValueError (empty name), TypeError (no text) or any error of the module itself
        raise ProductionError(
            f"Modellklasse {module_name}.{class_name} nicht gefunden – Produktionsmodell neu speichern ({exc})"
        ) from exc
    try:
        model = cls.load(model_path)
    except Exception as exc:  # arbitrary model code: every failure means "no usable model"
        raise ProductionError(f"Modell {module_name}.{class_name} aus {path} nicht ladbar ({exc})") from exc
    return Production(model, params, meta, path, f"{module_name}.{class_name}")


def _read_production_json(path: Path) -> dict[str, Any]:
    file = path / PRODUCTION_FILE
    if not file.is_file():
        raise ProductionError(f"Kein Modell in {path} – das Modell wurde noch nicht trainiert.")
    try:
        document = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProductionError(f"{file} ist unlesbar ({exc}) – das Modell wurde wohl noch nicht fertig trainiert.") from exc
    if not isinstance(document, dict) or document.get("format") != PRODUCTION_FORMAT:
        raise ProductionError(f"{file} ist keine autocue-Produktionsdatei (erwartet: {PRODUCTION_FORMAT}).")
    return document


# --------------------------------------------------------------------------- track input


_CLUSTER_OF_KEY = {_folder_key(folder): cluster for cluster, folders in GENRE_CLUSTERS.items() for folder in folders}


def scan_file(path: str | Path, library_root: Path | None = LIBRARY_ROOT, genre: str | None = None) -> TrackRecord:
    """Scan a file's tags (read-only) with the root and cluster described in the module docstring.

    genre (one of CLUSTERS) sets the cluster of a file outside the library; library files
    keep the cluster they have in the index. library_root None: no library, every file is outside.
    """
    path = Path(path).resolve()
    root = None if library_root is None else Path(library_root).resolve()
    if root is not None and path.is_relative_to(root):
        return scan_track(path, root)
    record = scan_track(path, path.parent.parent)  # the folder holding the file becomes the genre folder
    record.genre_cluster = genre or _CLUSTER_OF_KEY.get(_folder_key(record.genre_folder), "other")
    return record


def input_for_record(record: TrackRecord, features_dir: Path = FEATURES_DIR) -> tuple[TrackInput, str]:
    """TrackInput of a scanned file and where its features came from ("cache" or "audio")."""
    track_input, source, _audio = _prepare_input(record, features_dir)
    return track_input, source


def _prepare_input(record: TrackRecord, features_dir: Path) -> tuple[TrackInput, str, _Audio | None]:
    """input_for_record, plus the decoded audio when the features were computed from it (else None)."""
    grid = record.beat_grid()
    if grid is None:
        raise NoGridError(NO_GRID_MESSAGE)
    features, source, audio = _cached_features(record, grid, features_dir), "cache", None
    if features is None:
        audio = _decoded(record.path)
        features, source = _features_from_audio(audio, grid), "audio"
    track_input = TrackInput(
        record.id,
        record.genre_cluster,
        grid,
        features.duration_s,
        features.bar_index.astype(np.int64),
        features.bar_time.astype(np.float64),
        features,
    )
    return track_input, source, audio


def prepare_track(
    path: str | Path, *, library_root: Path | None = LIBRARY_ROOT, features_dir: Path = FEATURES_DIR, genre: str | None = None
) -> PreparedTrack:
    record = scan_file(path, library_root, genre)
    track_input, source = input_for_record(record, features_dir)
    return PreparedTrack(record, track_input, source)


def track_input_for(
    path: str | Path, *, library_root: Path | None = LIBRARY_ROOT, features_dir: Path = FEATURES_DIR, genre: str | None = None
) -> TrackInput:
    """TrackInput of any MP3 with a Serato beat grid; NoGridError without one."""
    return prepare_track(path, library_root=library_root, features_dir=features_dir, genre=genre).input


def _cached_features(record: TrackRecord, grid: Grid, features_dir: Path) -> Features | None:
    """The track's cache file if its manifest entry still matches the file and its bars the grid."""
    entry = load_manifest(features_dir).get(record.id)
    file = cache_path(record.id, features_dir)
    if entry is None or not entry.matches(record) or not file.is_file():
        return None
    features = read_features(file)
    if features.feature_version != FEATURE_VERSION or _bar_drift(features, grid) > BAR_TIME_TOLERANCE_S:
        return None
    return features


def _decoded(path: str | Path) -> _Audio:
    """Decode an MP3 (read-only) as features.extract_features does, keeping signal and frames."""
    y = decode(path)
    return _Audio(y, header_lag_s(mp3_header(path)), frame_features(y))


def _features_from_audio(audio: _Audio, grid: Grid) -> Features:
    """What features.extract_features gives for the file (same signal, lag and frames)."""
    arrays = features_from_signal(audio.y, grid, audio.lag_s, frames=audio.frames).arrays()
    return Features(**{name: arrays[name].item() if name in FEATURE_SCALARS else arrays[name] for name in arrays})


def _bar_drift(features: Features, grid: Grid) -> float:
    return float(np.max(np.abs(features.bar_time.astype(np.float64) - grid.bar_time(features.bar_index.astype(np.int64)))))


# --------------------------------------------------------------------------- proposals


def proposal_params(production: Production, end_rule: str | None = None) -> DecodeParams:
    """The decoder parameters of a proposal: the production's, with end_rule (None: DEFAULT_END_RULE).

    ValueError for an end rule autocue.decode does not know.
    """
    return replace(production.params, end_rule=DEFAULT_END_RULE if end_rule is None else end_rule)


def propose(
    production: Production, track_input: TrackInput, end_ms: float | None = None, *, end_rule: str | None = None
) -> list[PredCue]:
    """Decoded cues: sorted by time, at most MAX_PROPOSED, one per bar, inside the track.

    end_ms (default: the track's duration) is the exclusive upper bound for positions; bars
    starting at or after it get probability 0 before decoding, so the decoder picks others.
    end_rule: see proposal_params.
    """
    params = proposal_params(production, end_rule)
    p = np.asarray(production.model.predict_proba(track_input))
    if p.shape != (track_input.n_bars, N_PROB_CLASSES):
        raise ValueError(f"Modell liefert Wahrscheinlichkeiten der Form {p.shape}, erwartet {(track_input.n_bars, N_PROB_CLASSES)}")
    if not np.all(np.isfinite(p)):
        raise ValueError("Modell liefert ungültige Wahrscheinlichkeiten (NaN/unendlich)")
    limit = track_input.duration_s * 1000.0 if end_ms is None else min(end_ms, track_input.duration_s * 1000.0)
    p = as_marginals(p)
    p[np.round(track_input.bar_time * 1000.0) >= limit] = 0.0
    return _clean(decode_track(track_input, p, params), limit)


def _clean(cues: list[PredCue], end_ms: float) -> list[PredCue]:
    """Integer positions in [0, end_ms), the named cue first on a shared bar, the best MAX_PROPOSED."""
    kept: dict[int, PredCue] = {}
    for cue in sorted(cues, key=lambda c: (c.name == "", -(c.score or 0.0))):
        cue = replace(cue, pos_ms=round(cue.pos_ms))
        if 0 <= cue.pos_ms < end_ms and cue.bar not in kept:
            kept[cue.bar] = cue
    best = sorted(kept.values(), key=lambda c: (c.name == "", -(c.score or 0.0)))[:MAX_PROPOSED]
    return sorted(best, key=lambda c: c.pos_ms)


def propose_file(
    production: Production,
    path: str | Path,
    *,
    replace_existing: bool = False,
    library_root: Path | None = LIBRARY_ROOT,
    features_dir: Path = FEATURES_DIR,
    genre: str | None = None,
    end_rule: str | None = None,
    grid_check: bool = False,
) -> Proposal:
    """The proposal for one file; problems end up in the status, nothing is raised for them.

    Files in an excluded folder get EXCLUDED whatever their tags (also with replace_existing),
    files without beat grid NO_GRID, files with cues HAS_CUES unless replace_existing (all
    decided before any audio is decoded: EXCLUDED from the folder, the others from the tags).
    end_rule: see proposal_params (an unknown rule is a ValueError, raised before the file
    is read); an OK proposal carries the parameters used in decode_params.
    grid_check: an OK proposal also carries the verdict of the grid check (see GRID CHECK).
    """
    path = Path(path)
    params = proposal_params(production, end_rule)
    try:
        record = scan_file(path, library_root, genre)
    except OSError as exc:
        return Proposal(path, FAILED, f"Datei nicht lesbar: {exc.strerror or exc}")
    existing = tuple(record.cues)
    if is_excluded_folder(record.genre_folder):
        return Proposal(path, EXCLUDED, f"Ordner „{record.genre_folder}“ wird nicht bearbeitet", existing)
    if record.error is not None:
        return Proposal(path, FAILED, _tag_error_text(record.error), existing)
    grid = record.beat_grid()
    if grid is None:
        return Proposal(path, NO_GRID, NO_GRID_MESSAGE, existing)
    if existing and not replace_existing:
        return Proposal(path, HAS_CUES, f"hat schon {len(existing)} Cue(s)", existing, grid=grid)
    try:
        track_input, source, audio = _prepare_input(record, features_dir)
        cues = propose(production, track_input, end_ms=record.duration_s * 1000.0 - 1.0, end_rule=params.end_rule)
    except Exception as exc:  # decoding and model code: one bad file must not stop a batch
        return Proposal(path, FAILED, f"Vorschlag nicht möglich: {exc}", existing, grid=grid)
    message = "" if cues else "das Modell schlägt hier keine Cues vor" + (", vorhandene Cues bleiben" if existing else "")
    checked = _grid_check(record.path, grid, audio) if grid_check else None
    return Proposal(path, OK, message, existing, tuple(cues), grid, source, record.genre_cluster, params, checked)


def _grid_check(path: str | Path, grid: Grid, audio: _Audio | None) -> GridCheck:
    """The grid check of a proposed file on the audio its features came from (decoded now if they came from the cache).

    Never raises: any failure is "unbekannt" (contract 9: never a reason to stop a proposal).
    """
    try:
        if audio is None:
            audio = _decoded(path)
        return gridcheck.check_grid(audio.y, grid, audio.lag_s, frames=audio.frames)
    except Exception as exc:  # noqa: BLE001 - see the docstring
        return GridCheck("unbekannt", reason=f"error: {type(exc).__name__}")


def _tag_error_text(error: str) -> str:
    """German text for TrackRecord.error ("mp3: ..." or "grid: ...; markers2: ...")."""
    if error.startswith("mp3:"):
        detail = error.removeprefix("mp3:").strip()
        return "keine lesbare MP3-Datei" + (f" ({detail})" if detail else "")
    return f"Serato-Daten beschädigt: in Serato neu analysieren ({error})"
