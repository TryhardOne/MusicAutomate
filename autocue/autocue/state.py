"""The local state folder of autocue and the machine gate.

Layout under paths.state_dir() ($AUTOCUE_STATE_DIR, else %LOCALAPPDATA%/autocue; not
synced, unlike the project folder):

    ledger/ledger.jsonl                  the append-only ledger of tool writes (autocue.ledger)
    locks/write.lock, locks/train.lock   OS-released file locks, each with a .info sidecar (autocue.locks)
    cache/digests.jsonl, cache/scan.jsonl
    folds_added.jsonl                    fold assignments of new training tracks
    models/<version>/, models/current.json
    train/status.json, train/runs/<run_id>/
    frozen.json                          sha256 of the frozen reference files, recorded on first use
    einrichtung.json                     the setup file of this computer (autocue.settings)

The functions below only compute paths; whoever writes a file creates its folder.
The ledger mirror is the exception to the layout: the real ledger (this computer's own
state folder) is mirrored into the data root (paths.MIRROR_DIR = <data root>/data/
ledger_mirror/<machine>.jsonl; on an allowed machine: the (synced) old folder); any other
state folder, and every test, mirrors to <state>/ledger_mirror.

Machine gate: ledger appends, library writes and training need machine_allowed(): the
computer name (COMPUTERNAME) upper-cased is in ALLOWED_MACHINES (checked first; then the
setup file is not even read), or this computer's own setup file is usable
(settings.read_setup, read on every call). Under pytest AUTOCUE_MACHINE overrides the
computer name, so tests can check both sides of the gate; outside pytest the variable is
ignored. Dry runs work on every machine.
"""

import errno
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from autocue import paths, settings
from autocue.paths import (
    ALLOWED_MACHINES,  # re-exported: the computers allowed without a setup file
    MACHINE_ENV,  # re-exported: test override of the computer name (honoured only under pytest)
    MIRROR_DIR,
    StateError,  # re-exported: state.StateError is the class paths.state_dir raises
    machine_name,  # re-exported: the computer name is needed by autocue.paths while it is imported
    state_dir,
    uses_default_state_dir,
)


def frozen_files(layout: Mapping[str, Path]) -> dict[str, Path]:
    """The reference files of the factory model below a data root (paths.layout), by their old project names."""
    return {
        "data/folds.json": layout["FOLDS_PATH"],
        "data/index.jsonl": layout["INDEX_PATH"],
        "models/production/production.json": layout["PRODUCTION_DIR"] / "production.json",
    }


# The reference files of the factory model; their hashes are recorded once in frozen.json.
FROZEN_FILES: dict[str, Path] = frozen_files(paths.layout(paths.DATA_ROOT))
FROZEN_FORMAT = "autocue-frozen/1"
MISSING = ""  # the "hash" of a frozen file that does not exist

# frozen_status values
SAME, CHANGED, GONE, NOT_RECORDED = "gleich", "geaendert", "fehlt", "nicht_erfasst"


class MachineNotAllowed(StateError):
    """This computer may not append to the ledger, write library files or train (exit code 7)."""


# --------------------------------------------------------------------------- layout


def ledger_path() -> Path:
    return state_dir() / "ledger" / "ledger.jsonl"


def locks_dir() -> Path:
    return state_dir() / "locks"


def train_dir() -> Path:
    return state_dir() / "train"


def models_dir() -> Path:
    return state_dir() / "models"


def folds_added_path() -> Path:
    return state_dir() / "folds_added.jsonl"


def digest_cache_path() -> Path:
    return state_dir() / "cache" / "digests.jsonl"


def scan_cache_path() -> Path:
    return state_dir() / "cache" / "scan.jsonl"


def frozen_path() -> Path:
    return state_dir() / "frozen.json"


def mirror_path() -> Path:
    """Where the ledger is mirrored after an append: data/ledger_mirror/<machine>.jsonl.

    Only the ledger of this computer's own state folder (paths.uses_default_state_dir) is
    mirrored into the project. Any other state folder (AUTOCUE_STATE_DIR pointing at a
    scratch or second folder, and every test) mirrors to <state>/ledger_mirror, so it can
    never replace the synced copy of the real ledger.
    """
    folder = MIRROR_DIR if uses_default_state_dir() else state_dir() / "ledger_mirror"
    return folder / f"{machine_name()}.jsonl"


# --------------------------------------------------------------------------- machine gate


def machine_allowed() -> bool:
    """This computer is in ALLOWED_MACHINES (the setup file is then not read) or has a usable own setup file."""
    name = machine_name()
    if name in ALLOWED_MACHINES:
        return True
    return settings.read_setup(machine=name).setup is not None


def require_machine() -> None:
    """Raise MachineNotAllowed unless this computer may write, append to the ledger and train."""
    if not machine_allowed():
        raise MachineNotAllowed(
            f"Dieser Rechner ({machine_name() or 'ohne Namen'}) ist für autocue nicht eingerichtet (in MusicAutomate: "
            "Auto-Cue einrichten): keine Schreibvorgänge, kein Ledger, kein Lernen; Probeläufe gehen überall."
        )


# --------------------------------------------------------------------------- atomic files


# Windows refuses to rename a folder (PermissionError, WinError 5 or 32) while another process holds
# a file below it open, and a file while it is held without delete sharing: a virus scanner or the
# search indexer reading the model files a training run has just written does that for a moment.
# replace_patiently waits for that: the first attempt at once, then one every RENAME_PAUSE_S for up
# to RENAME_WAIT_S. A design value, not a measurement (how long a scanner holds a model folder of
# about 10 MB is not measured): never
# shorter than the last status.json write of a run (trainstate.FINAL_TRIES x FINAL_PAUSE_S, 10 s),
# and short against the hours of training a give-up would throw away.
RENAME_WAIT_S = 60.0
RENAME_PAUSE_S = 0.25  # as trainstate.FINAL_PAUSE_S
RENAME_TRIES = 1 + round(RENAME_WAIT_S / RENAME_PAUSE_S)  # 241 attempts, 240 pauses

type Retried = Callable[[Path, int], None]  # (target, attempts): a rename worked only after a retry


def _rename(source: str | Path, target: str | Path) -> None:
    os.replace(source, target)  # its own name: tests make it fail


def _sleep(seconds: float) -> None:
    time.sleep(seconds)  # its own name: tests count the pauses instead of waiting


def replace_patiently(source: str | Path, target: str | Path, *, retried: Retried | None = None) -> int:
    """os.replace(source, target), tried again after a PermissionError; returns the number of attempts.

    Up to RENAME_TRIES attempts with a pause of RENAME_PAUSE_S before each repeat (the first one
    at once); then the last PermissionError is raised unchanged. Every other error
    (FileNotFoundError, FileExistsError, NotADirectoryError, any other OSError) is raised at
    once. A folder onto an existing folder is FileExistsError at once, too (chained to the
    PermissionError): Windows refuses that rename with PermissionError (WinError 5) however
    often it is tried. A file as target (status.json while someone reads it) or a missing
    target (a file held open below the source folder) is retried as above.
    retried(target, attempts) is called when the rename worked only after a repeat.
    """
    for attempt in range(1, RENAME_TRIES + 1):
        try:
            _rename(source, target)
        except PermissionError as exc:
            if Path(source).is_dir() and Path(target).is_dir():
                raise FileExistsError(errno.EEXIST, "Ziel ist ein vorhandener Ordner", str(target)) from exc
            if attempt == RENAME_TRIES:
                raise
            _sleep(RENAME_PAUSE_S)
            continue
        if attempt > 1 and retried is not None:
            retried(Path(target), attempt)
        return attempt
    raise AssertionError("unreachable")  # pragma: no cover - the loop returns or raises


@contextmanager
def atomic_writer(
    path: Path, *, encoding: str = "utf-8", patient: bool = False, retried: Retried | None = None
) -> Iterator[TextIO]:
    """A text file handle whose content replaces path only when the block ends without an error.

    The text goes to a temporary file next to path, is fsynced and then moved over path
    (os.replace; patient: replace_patiently with retried - only the training run, the other
    writers keep failing at once). On any error the temporary file is removed and path stays
    as it was. The parent folder is created when missing.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            yield fh
            fh.flush()
            os.fsync(fh.fileno())
        if patient:
            replace_patiently(tmp_name, path, retried=retried)
        else:
            os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- frozen reference files


def current_hashes(files: Mapping[str, Path] | None = None) -> dict[str, str]:
    """sha256 (hex) of each file now, MISSING for a file that does not exist."""
    return {name: _sha256(path) for name, path in (FROZEN_FILES if files is None else files).items()}


def frozen_hashes(record_if_missing: bool = True, *, files: Mapping[str, Path] | None = None) -> dict[str, str]:
    """The hashes recorded in frozen.json on first use.

    Without a record, the current hashes are recorded (record_if_missing) and returned;
    with record_if_missing=False the result is {} and nothing is written. A record is
    never updated: compare with frozen_status(). Raises StateError for an unreadable record.
    """
    recorded = _read_frozen()
    if recorded is not None:
        return recorded
    if not record_if_missing:
        return {}
    hashes = current_hashes(files)
    record = {
        "format": FROZEN_FORMAT,
        "recorded": datetime.now(UTC).isoformat(timespec="seconds"),
        "host": machine_name(),
        "files": hashes,
    }
    with atomic_writer(frozen_path()) as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    return hashes


def frozen_status(files: Mapping[str, Path] | None = None) -> dict[str, str]:
    """Per frozen file: "gleich", "geaendert", "fehlt" (gone since the record) or "nicht_erfasst" (no record).

    Reads only; a file missing both then and now counts as "gleich".
    """
    recorded = _read_frozen() or {}
    status = {}
    for name, digest in current_hashes(files).items():
        if name not in recorded:
            status[name] = NOT_RECORDED
        elif recorded[name] == digest:
            status[name] = SAME
        else:
            status[name] = GONE if digest == MISSING else CHANGED
    return status


def _read_frozen() -> dict[str, str] | None:
    path = frozen_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise StateError(f"{path} nicht lesbar: {exc}") from exc
    try:
        record = json.loads(text)
        files = record["files"]
        if record.get("format") != FROZEN_FORMAT or not all(isinstance(v, str) for v in files.values()):
            raise ValueError("unerwarteter Inhalt")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise StateError(f"{path} unlesbar: {exc}") from exc
    return dict(files)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
    except FileNotFoundError:
        return MISSING
    return digest.hexdigest()
