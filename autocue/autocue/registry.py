"""Model registry: the factory model, the versions trained later, and which one proposals use.

    ref = current()                                    # the active version (VersionRef)
    resolved = active()                                # the same with current.json and a warning
    directory, version, warning = resolve_production_dir()   # what predict.load_production(None) loads
    switch("v-20270301-0310", reason="gate", ledger=ledger)  # make another version active
    rollback(ledger=ledger)                            # back to the version active before
    commit(new_id, meta); prune(); list_versions(); training_manifest(ref)

VERSIONS
- The factory version FACTORY_VERSION ("werk-20261116") is models/production below the data
  root (FACTORY_DIR; on an allowed machine the old project folder). It is virtual: the
  registry never writes, moves or deletes anything there, and it has no version.json. It
  exists only where it is usable (factory_available: production.json and model/ exist, the
  check status always made); without it (every other user's computer) it is not listed,
  cannot be switched to, and nothing falls back to it: active().ref is then None ("no
  model") until a version of the user's own is switched to.
- Every later version lives in <state>/models/<id>/ (state.models_dir(); id "v-YYYYMMDD-HHMM"
  from new_version_id, local time; a minute already taken counts up): the production layout
  of autocue.predict (production.json and model/) plus version.json and training_manifest.jsonl, and from training oof.jsonl and
  gate.json. A version is built in stage_dir(id) = <state>/models/<id>.new (for example by
  predict.save_production) and appears only through commit(), which writes version.json and
  renames the folder. A rejected or candidate version need not hold a model.
- version.json: {"format": "autocue-version/1", "id", "status" (accepted | rejected |
  candidate), "created", "parent", "n_train", "cv_exact", ...free fields of the trainer;
  "named": {class: count} of the named end cues it learned from, read into VersionRef.named}.

POINTER
<state>/models/current.json names the version proposals use:

    {"format": "autocue-current/1", "version": "v-20270301-0310", "path": "...",
     "previous": "werk-20261116", "switched": "2027-03-01T03:10:12+01:00", "reason": "gate"}

It is replaced atomically (temporary file + os.replace): a reader sees the old or the new
pointer, never a mix. Without it the factory is active (no model without a factory). A
broken pointer (unreadable, another format, an unknown, unaccepted or incomplete version)
also means the factory (or no model), plus a German warning (resolve_production_dir;
predict.Production.warning). "previous" is None when nothing was active before. "path" is information only: the
folder of a version is always state.models_dir()/<version>, so a moved state folder still works.

SWITCHING
switch() and rollback() (to "previous") accept only the factory or an accepted version that
holds production.json and model/. With a ledger, the machine gate applies first, the pointer
is replaced under the write lock (unless this process holds it already) and a
"model_switched" event is appended; when that append fails, the old pointer is put back.
Switching to the version that is already active changes nothing and appends nothing.

KEPT (prune)
Forever: the factory (never touched), current, previous and the keep_accepted newest accepted
versions. Older accepted versions are deleted; rejected and candidate versions once they are
older than rejected_days. Staging folders (<id>.new) are left alone.

TRAINING MANIFEST
training_manifest(version) lists the labelled tracks a version was trained on, one dict per
track: {"id", "rel_path", "fold", "group", "cluster", "origin", "fingerprint"}. A trained
version stores it in training_manifest.jsonl. For the factory it is derived on every call
from data/folds.json (all its tracks: CV folds 0-4 and the locked test fold -1, which the
factory was trained on) and data/index.jsonl, the frozen reference files: both must still
equal the hashes in state frozen.json (recorded on first use), otherwise RegistryError. Only
ids, folds and the cues' fingerprints are read; nothing is fitted or scored. The fingerprint
of a track is label_fingerprint(record), the fingerprint of its training target (the
{bar: class} training learns, corrections.label_target), unless the caller passes another
function. Nothing is cached or written for the factory.

Errors: RegistryError (a StateError: exit code 6 through commands._common.exit_for) when the
registry state cannot be used; VersionError (a RegistryError) when a named version does not
exist or cannot be used, or there is nothing to roll back to. Both carry German messages.
"""

import json
import os
import re
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from autocue import locks, state
from autocue.paths import PRODUCTION_DIR, StateError

if TYPE_CHECKING:
    from autocue.ledger import Ledger
    from autocue.library import TrackRecord

FACTORY_VERSION = "werk-20261116"
FACTORY_DIR = PRODUCTION_DIR  # read through factory_dir(); tests point it at a fake production

CURRENT_FILE = "current.json"
CURRENT_FORMAT = "autocue-current/1"
VERSION_FILE = "version.json"
VERSION_FORMAT = "autocue-version/1"
MANIFEST_FILE = "training_manifest.jsonl"
STAGE_SUFFIX = ".new"
# The production layout; autocue.predict takes its PRODUCTION_FILE and MODEL_SUBPATH from here
# (predict pulls in librosa and imports this module, so the registry never imports predict).
PRODUCTION_FILE = "production.json"
MODEL_SUBPATH = "model"

FACTORY, ACCEPTED, REJECTED, CANDIDATE = "factory", "accepted", "rejected", "candidate"
STATUSES = (ACCEPTED, REJECTED, CANDIDATE)  # of committed versions
SWITCH_EVENT = "model_switched"
LOCK_TIMEOUT_S = 10.0  # how long switch() waits for the write lock
FACTORY_SOURCES = ("data/folds.json", "data/index.jsonl")  # keys of state.FROZEN_FILES
_VERSION_ID = re.compile(r"v-\d{8}-\d{4}")


class RegistryError(StateError):
    """The registry state cannot be used (exit code 6); German message."""


class VersionError(RegistryError):
    """A named version does not exist or cannot be used, or there is nothing to roll back to."""


@dataclass(frozen=True)
class VersionRef:
    """One model version: the factory or a folder under <state>/models."""

    id: str
    path: Path
    status: str  # factory | accepted | rejected | candidate
    created: str | None = None
    parent: str | None = None
    n_train: int | None = None
    cv_exact: dict | None = None
    named: dict | None = None  # version.json "named" (contract: model.named); None for the factory


# --------------------------------------------------------------------------- locations


def factory_dir() -> Path:
    return Path(FACTORY_DIR)


def pointer_path() -> Path:
    """<state>/models/current.json."""
    return state.models_dir() / CURRENT_FILE


def version_dir(version_id: str) -> Path:
    """<state>/models/<id> of a trained version (not the factory)."""
    return state.models_dir() / _checked_id(version_id)


def stage_dir(version_id: str) -> Path:
    """<state>/models/<id>.new, where a version is built before commit() (only the path)."""
    return state.models_dir() / (_checked_id(version_id) + STAGE_SUFFIX)


def new_version_id(now: datetime | None = None) -> str:
    """"v-YYYYMMDD-HHMM" of now (local time); a minute whose version or stage exists counts up.

    So two versions built in the same minute never collide, and ids keep their form and
    sort by time (the later build gets the later minute).
    """
    moment = now or datetime.now()
    while True:
        version_id = f"v-{moment:%Y%m%d-%H%M}"
        if not (version_dir(version_id).exists() or stage_dir(version_id).exists()):
            return version_id
        moment += timedelta(minutes=1)


def is_version_id(text: str) -> bool:
    """True for the id of a trained version ("v-YYYYMMDD-HHMM"); the factory id is not one."""
    return _VERSION_ID.fullmatch(text) is not None


def _checked_id(version_id: str) -> str:
    if not isinstance(version_id, str) or not is_version_id(version_id):
        raise VersionError(f"Ungültige Modellversion „{version_id}“ (erwartet: v-JJJJMMTT-HHMM oder {FACTORY_VERSION})")
    return version_id


# --------------------------------------------------------------------------- versions


def present(path: Path) -> bool:
    """path exists; an OSError of the check (an unreadable state folder) counts as not there.

    Python 3.14's Path.exists() says False then, 3.13's raises PermissionError: the model
    lookup of every document ran before the commands' own handling of an unusable state folder
    (ledger_fehler) and ended them with "Interner Fehler" under 3.13.
    """
    try:
        return path.exists()
    except OSError:
        return False


def present_dir(path: Path) -> bool:
    """path is a folder; an OSError of the check counts as not there (see present)."""
    try:
        return path.is_dir()
    except OSError:
        return False


def factory_available() -> bool:
    """The factory model is there: production.json and model/ exist in factory_dir() (status' check)."""
    folder = factory_dir()
    return all(present(folder / name) for name in (PRODUCTION_FILE, MODEL_SUBPATH))


def factory_ref() -> VersionRef:
    """The factory version; created, n_train and cv_exact come from its production.json (when readable)."""
    meta = _factory_meta()
    return VersionRef(
        FACTORY_VERSION,
        factory_dir(),
        FACTORY,
        created=_text_or_none(meta.get("created")),
        n_train=_int_or_none(meta.get("n_train_tracks", meta.get("tracks"))),
        cv_exact=meta.get("cv_exact") if isinstance(meta.get("cv_exact"), dict) else None,
    )


def read_version(version_id: str) -> VersionRef:
    """The committed version version_id; VersionError when it does not exist or its version.json is broken."""
    if version_id == FACTORY_VERSION:
        if not factory_available():
            raise VersionError(
                f"Modellversion {version_id}: auf diesem Rechner gibt es kein Werksmodell ({factory_dir()})"
            )
        return factory_ref()
    directory = version_dir(version_id)
    if not directory.is_dir():
        raise VersionError(f"Modellversion {version_id} gibt es nicht (Ordner {directory} fehlt)")
    return _ref_from_document(directory, _read_version_json(directory))


def usable_version(version_id: str) -> VersionRef:
    """The version if proposals may use it: the factory, or accepted with production.json and model/."""
    ref = read_version(version_id)
    if ref.status == FACTORY:
        return ref
    if ref.status != ACCEPTED:
        raise VersionError(f"Modellversion {version_id} ist {_STATUS_TEXT.get(ref.status, ref.status)}, nicht übernommen")
    missing = [name for name in (PRODUCTION_FILE, MODEL_SUBPATH) if not present(ref.path / name)]
    if missing:
        raise VersionError(f"Modellversion {version_id} ist unvollständig: es fehlt {', '.join(missing)} in {ref.path}")
    return ref


def list_versions() -> list[VersionRef]:
    """The factory first (when there is one), then every committed version in id order.

    Folders without a valid version.json are skipped.
    """
    refs = [factory_ref()] if factory_available() else []
    folder = state.models_dir()
    if present_dir(folder):
        for directory in sorted(folder.iterdir()):
            if not directory.is_dir() or not is_version_id(directory.name):
                continue
            try:
                refs.append(_ref_from_document(directory, _read_version_json(directory)))
            except VersionError:
                continue
    return refs


def commit(version_id: str, version_meta: dict[str, Any], *, retried: "state.Retried | None" = None) -> VersionRef:
    """Turn stage_dir(version_id) into the version version_id: write version.json, rename the folder.

    version_meta holds the version.json fields besides "format" and "id" (status, default
    "accepted"; created, default now; parent, n_train, cv_exact, ...). An accepted version
    needs production.json and model/ in the stage. Refuses an id that exists already.
    Commit does not switch the pointer (see switch).
    Both renames (version.json, the folder) are patient (state.replace_patiently; retried is
    told about a late success); while it waits nothing looks at a stop file - the model is
    built, it is a matter of seconds. When the folder rename finally fails, the stage stays
    whole (with its version.json) and the version does not exist.
    """
    final, stage = version_dir(version_id), stage_dir(version_id)
    if final.exists():
        raise VersionError(f"Modellversion {version_id} gibt es schon ({final}); eine Version wird nie überschrieben")
    if not stage.is_dir():
        raise VersionError(f"Nichts zu übernehmen: {stage} fehlt")
    meta = dict(version_meta)
    if meta.pop("format", VERSION_FORMAT) != VERSION_FORMAT or meta.pop("id", version_id) != version_id:
        raise ValueError(f"version_meta: format/id passen nicht zu {VERSION_FORMAT} / {version_id}")
    status = meta.pop("status", ACCEPTED)
    if status not in STATUSES:
        raise ValueError(f"version_meta: status must be one of {STATUSES}, got {status!r}")
    if status == ACCEPTED:
        missing = [name for name in (PRODUCTION_FILE, MODEL_SUBPATH) if not (stage / name).exists()]
        if missing:
            raise VersionError(f"Modellversion {version_id} ist unvollständig: es fehlt {', '.join(missing)} in {stage}")
    document = {"format": VERSION_FORMAT, "id": version_id, "status": status, "created": meta.pop("created", _now_text()), **meta}
    with state.atomic_writer(stage / VERSION_FILE, patient=True, retried=retried) as fh:
        json.dump(document, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    state.replace_patiently(stage, final, retried=retried)
    return _ref_from_document(final, document)


def prune(keep_accepted: int = 3, rejected_days: int = 30, *, now: datetime | None = None) -> list[str]:
    """Delete the versions the KEPT rules (module docstring) do not keep; returns their ids.

    Nothing is deleted while current.json is broken (current and previous are unknown then),
    and a version whose "created" cannot be read is kept.
    """
    try:
        pointer = read_pointer()
    except RegistryError:
        return []
    protected = {pointer["version"], pointer.get("previous")} if pointer else set()
    versions = [ref for ref in list_versions() if ref.status != FACTORY]
    accepted = sorted((ref for ref in versions if ref.status == ACCEPTED), key=lambda ref: ref.id, reverse=True)
    protected |= {ref.id for ref in accepted[: max(keep_accepted, 0)]}
    limit = (now or datetime.now()).astimezone() - timedelta(days=rejected_days)
    doomed = []
    for ref in versions:
        if ref.id in protected:
            continue
        if ref.status == ACCEPTED or ((created := _parse_time(ref.created)) is not None and created < limit):
            doomed.append(ref.id)
    for version_id in doomed:
        shutil.rmtree(version_dir(version_id))
    return sorted(doomed)


# --------------------------------------------------------------------------- pointer


def read_pointer() -> dict[str, Any] | None:
    """current.json as a dict, None when there is none; RegistryError when it is unreadable or malformed."""
    path = pointer_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RegistryError(f"{path} nicht lesbar ({exc.strerror or exc})") from exc
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise RegistryError(f"{path} ist beschädigt ({exc})") from exc
    if not isinstance(document, dict) or document.get("format") != CURRENT_FORMAT:
        raise RegistryError(f"{path} ist kein Modellzeiger von autocue (erwartet: {CURRENT_FORMAT})")
    version, previous = document.get("version"), document.get("previous")
    if not isinstance(version, str) or not (previous is None or isinstance(previous, str)):
        raise RegistryError(f"{path} ist beschädigt (Feld version/previous)")
    return document


@dataclass(frozen=True)
class ActiveVersion:
    """What current.json resolves to."""

    ref: VersionRef | None  # the version proposals use; None: no model (no pointer and no factory)
    pointer: dict[str, Any] | None  # current.json; None when there is none or it is unreadable
    warning: str | None  # German: why the pointer was ignored (then ref is the factory, or None)


def active() -> ActiveVersion:
    """The active version with the pointer behind it (see POINTER)."""
    try:
        pointer = read_pointer()
    except RegistryError as exc:
        return ActiveVersion(_fallback_ref(), None, _fallback_text(str(exc)))
    if pointer is None:
        return ActiveVersion(_fallback_ref(), None, None)
    try:
        return ActiveVersion(usable_version(pointer["version"]), pointer, None)
    except VersionError as exc:
        problem = f"{pointer_path()} zeigt auf eine unbrauchbare Version: {exc}"
        return ActiveVersion(_fallback_ref(), pointer, _fallback_text(problem))


def current() -> VersionRef | None:
    """The version proposals use now (the factory when there is no usable pointer; None: no model)."""
    return active().ref


def _fallback_ref() -> VersionRef | None:
    return factory_ref() if factory_available() else None


def resolve_production_dir(explicit: Path | None = None) -> tuple[Path | None, str | None, str | None]:
    """(directory, version, warning) for predict.load_production.

    An explicit directory wins (version: see version_of_dir; no warning). Otherwise the
    pointer's version, or the factory without a pointer; a broken pointer gives the factory
    and a German warning. Without any model: (None, None, warning or None).
    """
    if explicit is not None:
        return Path(explicit), version_of_dir(explicit), None
    resolved = active()
    if resolved.ref is None:
        return None, None, resolved.warning
    return resolved.ref.path, resolved.ref.id, resolved.warning


def version_of_dir(directory: Path) -> str:
    """The version name of a production directory given explicitly.

    The factory directory -> FACTORY_VERSION; a folder with a readable version.json -> its id;
    any other folder (e.g. models/cv_only) -> "extern-<folder name>".
    """
    directory = Path(directory)
    if _same_dir(directory, factory_dir()):
        return FACTORY_VERSION
    try:
        return _ref_from_document(directory, _read_version_json(directory)).id
    except VersionError:
        return f"extern-{directory.resolve().name}"


def switch(version_id: str, *, reason: str, ledger: "Ledger | None", origin: str = "cli") -> VersionRef:
    """Make version_id the active version (see SWITCHING); returns it.

    reason goes into current.json and the ledger event; origin is the ledger origin of the
    event (e.g. "cli", "lernen"). Raises VersionError for a version proposals may not use,
    MachineNotAllowed / LockBusyError with a ledger, and whatever the ledger append raises.
    """
    target = usable_version(version_id)
    if ledger is None:
        _replace_pointer(target, reason)
        return target
    state.require_machine()
    with _write_lock(f"modell {reason}"):
        old = _raw_pointer()
        before = current()
        if not _replace_pointer(target, reason):
            return target
        try:
            previous = None if before is None else before.id
            ledger.append(SWITCH_EVENT, origin=origin, version=target.id, previous=previous, reason=reason,
                          path=str(target.path))
        except BaseException:
            _restore_pointer(old)
            raise
    return target


def rollback_target() -> str:
    """The version rollback() switches to: the pointer's "previous"; VersionError when there is none.

    RegistryError when current.json is broken (switch to a version by id to repair it).
    """
    pointer = read_pointer()
    if pointer is None or not pointer.get("previous"):
        raise VersionError("Kein vorheriges Modell: es wurde noch nie umgeschaltet")
    return pointer["previous"]


def rollback(*, ledger: "Ledger | None", origin: str = "cli") -> VersionRef:
    """Switch back to the pointer's "previous" version (rollback_target) with reason "zurueck"."""
    return switch(rollback_target(), reason="zurueck", ledger=ledger, origin=origin)


def _fallback_text(problem: str) -> str:
    if factory_available():
        return f"{problem} – es gilt das Werksmodell {FACTORY_VERSION}."
    return f"{problem} – es ist kein Modell aktiv (kein Werksmodell auf diesem Rechner)."


def _replace_pointer(target: VersionRef, reason: str) -> bool:
    """Write current.json for target; False (nothing written) when target is active already.

    A broken pointer is replaced even when target is the factory it falls back to (repair).
    """
    now = active()
    active_id = None if now.ref is None else now.ref.id
    if active_id == target.id and now.warning is None:
        return False
    previous = active_id if active_id != target.id else (now.pointer or {}).get("previous")
    document = {
        "format": CURRENT_FORMAT,
        "version": target.id,
        "path": str(target.path),
        "previous": previous,
        "switched": _now_text(),
        "reason": reason,
    }
    with state.atomic_writer(pointer_path()) as fh:
        json.dump(document, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    return True


def _raw_pointer() -> bytes | None:
    try:
        return pointer_path().read_bytes()
    except FileNotFoundError:
        return None


def _restore_pointer(raw: bytes | None) -> None:
    """Put current.json back as it was (raw bytes, or no file)."""
    path = pointer_path()
    if raw is None:
        path.unlink(missing_ok=True)
        return
    with state.atomic_writer(path) as fh:
        fh.write(raw.decode("utf-8"))


@contextmanager
def _write_lock(purpose: str) -> Iterator[None]:
    if locks.write_lock_held():
        yield
        return
    with locks.write_lock(purpose=purpose, timeout_s=LOCK_TIMEOUT_S):
        yield


# --------------------------------------------------------------------------- training manifest


def training_manifest(version: VersionRef, *, fingerprint: "Callable[[TrackRecord], str] | None" = None) -> list[dict]:
    """The tracks version was trained on (see TRAINING MANIFEST); RegistryError when unavailable.

    fingerprint: the label fingerprint of a record for the derived factory manifest
    (default label_fingerprint); trained versions store theirs.
    """
    if version.id == FACTORY_VERSION:
        return factory_manifest(fingerprint=fingerprint)
    return read_manifest(version.path / MANIFEST_FILE)


def factory_manifest(*, fingerprint: "Callable[[TrackRecord], str] | None" = None) -> list[dict]:
    """The factory's training manifest from the frozen folds.json and index.jsonl, sorted by id."""
    from autocue.folds import load_folds  # light, but only needed here
    from autocue.library import load_index

    fingerprint = fingerprint or label_fingerprint
    folds_path, index_path = _factory_sources()
    try:
        assignment = load_folds(folds_path)
        records = {record.id: record for record in load_index(index_path)}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RegistryError(f"Trainingsliste des Werksmodells nicht ableitbar ({exc})") from exc
    entries = []
    for tid, fold in sorted(assignment.folds.items()):
        record = records.get(tid)
        if record is None:
            raise RegistryError(f"Track {tid} aus {folds_path} fehlt im Index {index_path}")
        entries.append({
            "id": tid,
            "rel_path": record.rel_path,
            "fold": fold,
            "group": assignment.groups[tid],
            "cluster": record.genre_cluster,
            "origin": "hand",
            "fingerprint": fingerprint(record),
        })
    return entries


def label_fingerprint(record: "TrackRecord") -> str:
    """The fingerprint of a track's training label: of what training learns from its cues.

    With a grid: corrections.target_fingerprint of corrections.label_target(record.cues,
    grid, duration_s) - the {bar: class} of dataset.label_cues, the same target
    corrections.label_equivalent compares and the "label_fingerprint" of observed events.
    So a recolour, a renamed cue of the same class, a nudge on the bar line, a second cue on
    a bar or a cue off the bar lines keep the fingerprint. Without a grid (not usable for
    training): ledger.cue_fingerprint of the (bar, cls) pairs, a missing bar as -1.
    trainset's Candidate.fingerprint has to be this function, or every factory track would
    count as a new label.
    """
    from autocue import corrections  # the one definition of a training target
    from autocue.ledger import cue_fingerprint

    grid = record.beat_grid()
    if grid is None:
        return cue_fingerprint((-1 if cue.bar is None else cue.bar, cue.cls) for cue in record.cues)
    return corrections.target_fingerprint(corrections.label_target(record.cues, grid, duration_s=record.duration_s))


def read_manifest(path: Path) -> list[dict]:
    """A training_manifest.jsonl: one JSON object per line (blank lines skipped)."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise RegistryError(f"Trainingsliste fehlt: {path}") from None
    except OSError as exc:
        raise RegistryError(f"Trainingsliste nicht lesbar: {path} ({exc.strerror or exc})") from exc
    entries = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError as exc:
            raise RegistryError(f"Trainingsliste {path}, Zeile {number}: kein gültiges JSON ({exc})") from exc
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise RegistryError(f"Trainingsliste {path}, Zeile {number}: Eintrag ohne \"id\"")
        entries.append(entry)
    return entries


def _factory_sources() -> tuple[Path, Path]:
    """folds.json and index.jsonl of state.FROZEN_FILES, after checking them against frozen.json."""
    state.frozen_hashes()  # records every frozen file on first use
    status = state.frozen_status()
    changed = [f"{name} ({status.get(name, '?')})" for name in FACTORY_SOURCES if status.get(name) != state.SAME]
    if changed:
        raise RegistryError(
            "Die Referenzdateien des Werksmodells passen nicht mehr zu frozen.json: " + ", ".join(changed)
        )
    return state.FROZEN_FILES[FACTORY_SOURCES[0]], state.FROZEN_FILES[FACTORY_SOURCES[1]]


# --------------------------------------------------------------------------- helpers

_STATUS_TEXT = {FACTORY: "das Werksmodell", ACCEPTED: "übernommen", REJECTED: "abgelehnt", CANDIDATE: "ein Kandidat"}


def _read_version_json(directory: Path) -> dict[str, Any]:
    path = Path(directory) / VERSION_FILE
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise VersionError(f"{directory} ist keine Modellversion ({VERSION_FILE} fehlt)") from None
    except (OSError, ValueError) as exc:
        raise VersionError(f"{path} ist unlesbar ({exc})") from exc
    if not isinstance(document, dict) or document.get("format") != VERSION_FORMAT:
        raise VersionError(f"{path} ist keine Versionsdatei von autocue (erwartet: {VERSION_FORMAT})")
    if document.get("status") not in STATUSES or not isinstance(document.get("id"), str):
        raise VersionError(f"{path} ist beschädigt (Feld id/status)")
    return document


def _ref_from_document(directory: Path, document: dict[str, Any]) -> VersionRef:
    if document["id"] != Path(directory).name:
        raise VersionError(f"{Path(directory) / VERSION_FILE} gehört zu Version {document['id']}, nicht zu {Path(directory).name}")
    return VersionRef(
        document["id"],
        Path(directory),
        document["status"],
        created=_text_or_none(document.get("created")),
        parent=_text_or_none(document.get("parent")),
        n_train=_int_or_none(document.get("n_train")),
        cv_exact=document.get("cv_exact") if isinstance(document.get("cv_exact"), dict) else None,
        named=document.get("named") if isinstance(document.get("named"), dict) else None,
    )


def _factory_meta() -> dict[str, Any]:
    try:
        document = json.loads((factory_dir() / PRODUCTION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    meta = document.get("meta") if isinstance(document, dict) else None
    return meta if isinstance(meta, dict) else {}


def _same_dir(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_time(text: str | None) -> datetime | None:
    """An ISO time as an aware datetime (naive ones count as local time); None when unreadable."""
    try:
        return datetime.fromisoformat(str(text)).astimezone() if text else None
    except ValueError:
        return None


def _text_or_none(value: object) -> str | None:
    return None if value is None else str(value)


def _int_or_none(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None
