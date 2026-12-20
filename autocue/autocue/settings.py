"""The setup file of a computer: <state folder>/einrichtung.json (contract: autocue-ma/1 Einrichtung).

    {"schema": "autocue-einrichtung/1", "machine": "DJ-LAPTOP", "library_root": "D:/Musik/Library",
     "created": "<ISO>", "updated": "<ISO>"}

Written only by the command "einrichten" through write_setup (atomically, state.atomic_writer;
a second call changes only library_root and updated). Read only through read_setup, which
gives (Setup, None) for a usable file of THIS computer, (None, None) without a file and
(None, German warning) for an unusable one: broken, another schema, an empty library, a
library that is no absolute path of this platform or another computer's file (copied with a profile). An unusable file never stops a command: the
computer counts as not set up, and the warning goes into the envelope (setup.warning).

What the file decides (read on every call, it is tiny):
- state.machine_allowed(): a computer outside ALLOWED_MACHINES is allowed to write when its
  own setup file is usable;
- paths.LIBRARY_ROOT: the library, unless $AUTOCUE_LIBRARY says otherwise (read once, when
  autocue.paths is imported);
- tagwrite: the library set up in the DEFAULT state folder is written only with that state
  folder (paths.real_setup_library).

This module imports nothing of autocue at import time: autocue.paths needs it while it is
imported itself.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

SETUP_FILE = "einrichtung.json"
SETUP_SCHEMA = "autocue-einrichtung/1"
_KEYS = ("schema", "machine", "library_root", "created", "updated")


@dataclass(frozen=True)
class Setup:
    """A usable setup file of this computer."""

    machine: str
    library_root: Path
    created: str
    updated: str


class SetupRead(NamedTuple):
    """read_setup(): the setup (None when not set up) and why a present file was not used."""

    setup: Setup | None
    warning: str | None


def setup_path(folder: Path | None = None) -> Path:
    """<state folder>/einrichtung.json (folder None: paths.state_dir(), read now)."""
    if folder is None:
        from autocue import paths

        folder = paths.state_dir()
    return Path(folder) / SETUP_FILE


def read_setup(folder: Path | None = None, *, machine: str | None = None) -> SetupRead:
    """The setup file of folder (default: the state folder) for machine (default: this computer).

    Never raises: without a usable state folder, file or content the computer is not set up.
    """
    from autocue import paths

    try:
        path = setup_path(folder)
    except paths.StateError:
        return SetupRead(None, None)
    machine = paths.machine_name() if machine is None else machine
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return SetupRead(None, None)
    except (OSError, UnicodeDecodeError) as exc:
        return SetupRead(None, _unusable(path, f"nicht lesbar: {getattr(exc, 'strerror', None) or exc}"))
    try:
        data = json.loads(text)
    except ValueError as exc:
        return SetupRead(None, _unusable(path, f"kein gültiges JSON: {exc}"))
    problem = _content_problem(data)
    if problem is not None:
        return SetupRead(None, _unusable(path, problem))
    if data["machine"].strip().upper() != machine:
        return SetupRead(None, (
            f"Die Einrichtungsdatei {path} gehört zum Rechner {data['machine']}, nicht zu "
            f"{machine or 'diesem Rechner'} – dieser Rechner gilt als nicht eingerichtet "
            "(in MusicAutomate: Auto-Cue einrichten)."
        ))
    setup = Setup(data["machine"].strip().upper(), Path(data["library_root"]), data["created"], data["updated"])
    return SetupRead(setup, None)


def write_setup(library_root: str | os.PathLike, *, folder: Path | None = None, machine: str | None = None,
                now: datetime | None = None) -> tuple[Setup, Path | None]:
    """Write the setup file of folder (default: the state folder) for machine (default: this computer).

    Atomic (state.atomic_writer: the old file or the new one, never a mix). A usable file of
    this computer keeps its "created"; otherwise the file is written new. Returns the setup
    written and the library of the usable file before (None without one). OSError / StateError
    when the state folder cannot be written. Checks nothing else: "einrichten" does that.
    """
    from autocue import paths, state
    from autocue.surrogates import json_text

    machine = paths.machine_name() if machine is None else machine
    stamp = (now or datetime.now()).astimezone().isoformat(timespec="seconds")
    before, _ = read_setup(folder, machine=machine)
    library = Path(os.path.abspath(library_root))
    setup = Setup(machine, library, before.created if before is not None else stamp, stamp)
    document = {"schema": SETUP_SCHEMA, "machine": machine, "library_root": library.as_posix(),
                "created": setup.created, "updated": setup.updated}
    with state.atomic_writer(setup_path(folder)) as fh:
        fh.write(json_text(document, indent=1))  # a library name with a lone surrogate as \udXXX
        fh.write("\n")
    return setup, None if before is None else before.library_root


def setup_doc() -> dict[str, Any]:
    """The envelope field "setup" of every result document (contract section 1), as of now.

    done: a usable setup file of this computer; machine_allowed: state.machine_allowed();
    library_root / library_source: the effective library (paths.LIBRARY_ROOT, read now);
    protected: paths.music_folders(); warning: why a present setup file was not used.
    Never raises.
    """
    from autocue import paths, state

    setup, warning = read_setup()
    library = paths.LIBRARY_ROOT
    try:
        protected = [str(folder) for folder in paths.music_folders()]
    except OSError:  # resolving a folder failed: say nothing rather than fail the document
        protected = []
    return {
        "done": setup is not None,
        "machine": state.machine_name(),
        "machine_allowed": state.machine_allowed(),
        "library_root": None if library is None else str(library),
        "library_source": paths.LIBRARY_SOURCE,
        "protected": protected,
        "warning": warning,
    }


def _content_problem(data: Any) -> str | None:
    if not isinstance(data, dict):
        return "kein JSON-Objekt"
    if data.get("schema") != SETUP_SCHEMA:
        return f"Schema {data.get('schema')!r} statt {SETUP_SCHEMA}"
    for key in _KEYS[1:]:
        if not isinstance(data.get(key), str) or not data[key].strip():
            return f"Feld {key} fehlt oder ist leer"
    # write_setup writes an absolute path; anything else was not written by it. NUL: Path.resolve
    # raises ValueError (paths.music_folders, the --ergebnis check); relative: it would depend on the
    # caller's working folder (MusicAutomate's differs from a console's).
    library = data["library_root"]
    if "\0" in library or not Path(library).is_absolute():
        return f"Feld library_root ist kein absoluter Pfad: {library!r}"
    return None


def _unusable(path: Path, detail: str) -> str:
    return (
        f"Die Einrichtungsdatei {path} ist unbrauchbar ({detail}) – dieser Rechner gilt als nicht eingerichtet "
        "(in MusicAutomate: Auto-Cue einrichten)."
    )
