"""All filesystem locations of autocue in one place.

The code folder (PROJECT_ROOT, the folder holding this package; possibly inside a synced
repository) holds code only: nothing is searched for or created below it. Everything else
lies below the data root (DATA_ROOT) or in the state folder.

RESOLVED ONCE AT IMPORT. Every autocue call is a process of its own, so the module
constants below are computed once, when this module is imported (resolve), from the
environment and the setup file of the state folder (autocue.settings); modules copy them
(from autocue.paths import X, default arguments) and tests patch those copies. The one
process that changes its setup ("einrichten") does not go on with the new library itself.

Test mode (test_mode): "pytest" is imported or PYTEST_CURRENT_TEST is set (subprocesses
of a test inherit the second). tests/conftest.py sets AUTOCUE_STATE_DIR, AUTOCUE_MACHINE,
AUTOCUE_ALLOWED_MACHINES and AUTOCUE_OWNER_FILE before anything of autocue is imported;
AUTOCUE_ALLOWED_MACHINES replaces ALLOWED_MACHINES once, at import and only in test mode
(autocue.state and autocue.library copy the result).

OWNER FILE (read once, at import; read_owner): the owner's values ALLOWED_MACHINES, LEGACY_ROOT,
DEFAULT_LIBRARY_ROOT and OWNER_EXCLUDED_FOLDERS are not part of the code. They lie in <repository>/besitzer.lokal.json
(PROJECT_ROOT.parent; never tracked, template besitzer.beispiel.json), which only the owner's
computers have; MusicAutomate (musicautomate/core/autocue_bridge.py) reads the same file by the
same rules. In test mode only the file named by AUTOCUE_OWNER_FILE is read (none without it);
"off" switches it off everywhere; outside test mode a path in the variable is ignored.
  - missing: (), None, None, () - a foreign computer: no computer is allowed without a setup file,
    no rule 3, no "altvorgabe". Outside test mode, if an old autocue folder
    (<user folder>/Tools/autocue, owner_guard_folders) exists here, every command ends with
    exit 6 instead (the owner's computer before his file arrived must not write as a foreign one);
  - broken (not JSON, a key unknown, missing or twice, a wrong type, ...): every command ends with
    exit 6 and names the file (also in test mode);
  - present: the values as written there.

DATA ROOT (DATA_ROOT; data/, experiments/, models/ below it), the first rule that applies:
  1. $AUTOCUE_DATA_DIR (developers and tests, explicitly);
  2. in test mode $AUTOCUE_STATE_DIR; without it StateError (as state_dir());
  3. outside test mode on a computer of ALLOWED_MACHINES with its default state folder and an
     owner file: the old folder LEGACY_ROOT, even when it is missing - then
     data_root_problem() names it, and every command ends with exit 6 (no silent fallback);
  4. otherwise the state folder (state_dir()).
A data root inside the code folder is a problem as well (exit 6): there is no rule "the
code folder holds data/, so use it" - one empty folder synced into the repository would
otherwise switch the owner's computer over.

LIBRARY (LIBRARY_ROOT, Path or None; LIBRARY_SOURCE): $AUTOCUE_LIBRARY ("umgebung") >
library_root of the setup file of the state folder in effect at import ("einrichtung";
under test only from an explicit AUTOCUE_STATE_DIR) > DEFAULT_LIBRARY_ROOT, only on a
computer of ALLOWED_MACHINES with an owner file ("altvorgabe") > None (no library: a new computer before its
setup; nothing lies in it). The music library is read-only for every module but tagwrite.

The local state folder (ledger, locks, caches, training runs, model versions, setup file;
see autocue.state) is state_dir(): $AUTOCUE_STATE_DIR, else %LOCALAPPDATA%/autocue. It is
looked up on every call, and under pytest the variable is mandatory, so no test can reach
the real state folder.

is_inside / relative_inside decide whether a file lies in a folder for every spelling of
its path Windows allows (case, the extended-length prefix, 8.3 names, junctions, admin
shares); the library guards of tagwrite and the ledger use them.
"""

import json
import ntpath
import os
import platform
import re
import sys
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePath

from autocue import settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]  # the code folder: only for the launcher and help texts

STATE_ENV = "AUTOCUE_STATE_DIR"  # overrides the state folder; mandatory under pytest
DATA_ENV = "AUTOCUE_DATA_DIR"  # overrides the data root (rule 1)
LIBRARY_ENV = "AUTOCUE_LIBRARY"  # overrides the library root
MACHINE_ENV = "AUTOCUE_MACHINE"  # test override of the computer name (honoured only under test)
PLATFORM_ENV = "AUTOCUE_PLATFORM"  # test override of sys.platform (honoured only in test mode)
ALLOWED_ENV = "AUTOCUE_ALLOWED_MACHINES"  # test override of ALLOWED_MACHINES, comma-separated (honoured only in test mode)
_PYTEST_ENV = "PYTEST_CURRENT_TEST"  # set by pytest while a test runs, inherited by its subprocesses

# ALLOWED_MACHINES, LEGACY_ROOT, DEFAULT_LIBRARY_ROOT and OWNER_EXCLUDED_FOLDERS come from the owner file
# (OWNER FILE in the module docstring; set below, after test_mode): without a usable one (), None, None and ().

# data root sources (Resolution.data_source)
DATA_FROM_ENV, DATA_FROM_TEST_STATE, DATA_FROM_LEGACY, DATA_FROM_STATE = "umgebung", "test", "altordner", "zustand"
# LIBRARY_SOURCE values (setup.library_source of the contract)
LIBRARY_FROM_ENV, LIBRARY_FROM_SETUP, LIBRARY_FROM_DEFAULT = "umgebung", "einrichtung", "altvorgabe"


class StateError(RuntimeError):
    """The state folder cannot be used (re-exported by autocue.state)."""


def under_pytest() -> bool:
    """True while a pytest test runs, in its process or in a subprocess it started."""
    return _PYTEST_ENV in os.environ


def test_mode() -> bool:
    """True under pytest, also while collecting (pytest imported) and in a test's subprocesses."""
    return "pytest" in sys.modules or under_pytest()


# --------------------------------------------------------------------------- the owner file (once, at import)

OWNER_ENV = "AUTOCUE_OWNER_FILE"  # test override of the owner file: a path (test mode only) or "off" (always)
OWNER_FILE_NAME = "besitzer.lokal.json"  # in the repository folder, next to the code folder; never tracked
OWNER_SCHEMA = "musicautomate-besitzer/1"
OWNER_KEYS = ("schema", "AUTOCUE_HOST", "LEGACY_AUTOCUE_DIR", "ALLOWED_MACHINES", "LEGACY_ROOT", "DEFAULT_LIBRARY_ROOT",
              "OWNER_EXCLUDED_FOLDERS")
OWNER_MAX_BYTES = 64 * 1024
OWNER_PRESENT, OWNER_MISSING, OWNER_BROKEN = "da", "fehlt", "kaputt"  # Owner.state
_OWNER_PATH_KEYS = ("LEGACY_AUTOCUE_DIR", "LEGACY_ROOT", "DEFAULT_LIBRARY_ROOT")
_DRIVE_RE = re.compile(r"[A-Za-z]:")


@dataclass(frozen=True)
class Owner:
    """What read_owner found. The values only with state OWNER_PRESENT (else (), None, None, (); never a part)."""

    state: str  # OWNER_PRESENT, OWNER_MISSING or OWNER_BROKEN
    path: Path | None
    problem: str | None = None  # German, with OWNER_BROKEN: why
    allowed_machines: tuple[str, ...] = ()
    legacy_root: Path | None = None
    default_library_root: Path | None = None
    excluded_folders: tuple[str, ...] = ()  # OWNER_EXCLUDED_FOLDERS: genre folders left alone on his computers


def owner_file(environ: Mapping[str, str], *, test: bool) -> Path | None:
    """The owner file in effect: None with AUTOCUE_OWNER_FILE=off; in test mode only the path in
    AUTOCUE_OWNER_FILE (none without it: no test reads the real file); otherwise always
    <repository>/besitzer.lokal.json (a path in the variable is ignored: it grants nothing)."""
    value = environ.get(OWNER_ENV, "").strip()
    if value.lower() == "off":
        return None
    if test:
        return Path(value) if value else None
    return PROJECT_ROOT.parent / OWNER_FILE_NAME


def _no_duplicate_keys(pairs: list) -> dict:
    keys = [key for key, _value in pairs]
    double = sorted({key for key in keys if keys.count(key) > 1})
    if double:
        raise ValueError(f"Schlüssel doppelt: {', '.join(double)}")
    return dict(pairs)


def _owner_problem(data: object) -> str | None:
    """Why data is no usable owner file (German), else None. The same rules as
    musicautomate/core/autocue_bridge._owner_problem (tests/owner_file_cases.json holds both to them)."""
    if not isinstance(data, dict):
        return "oberste Ebene ist kein Objekt"
    for key in data:
        if not key.startswith("_") and key not in OWNER_KEYS:
            return f"unbekannter Schlüssel {key!r}"
    for key in OWNER_KEYS:
        if key not in data:
            return f"Schlüssel {key} fehlt"
    values = [data[key] for key in OWNER_KEYS if key not in ("ALLOWED_MACHINES", "OWNER_EXCLUDED_FOLDERS")]
    machines = data["ALLOWED_MACHINES"]
    folders = data["OWNER_EXCLUDED_FOLDERS"]
    for listed in (machines, folders):
        if isinstance(listed, list):
            values += listed
    if any(isinstance(v, str) and any(ord(c) < 32 for c in v) for v in values):
        return "Steuerzeichen in einem Wert (Rückstriche im JSON doppelt schreiben)"
    if data["schema"] != OWNER_SCHEMA:
        return f"schema ist nicht {OWNER_SCHEMA}"
    host = data["AUTOCUE_HOST"]
    if not isinstance(host, str) or not host or host != re.sub(r"[^A-Za-z0-9_-]", "_", host).upper():
        return "AUTOCUE_HOST ist kein Rechnername in Großbuchstaben"
    if (not isinstance(machines, list) or not machines
            or not all(isinstance(m, str) and m and m == m.strip() and m == m.upper() for m in machines)):
        return "ALLOWED_MACHINES ist keine Liste von Rechnernamen in Großbuchstaben"
    if host not in machines:
        return "AUTOCUE_HOST steht nicht in ALLOWED_MACHINES"
    if not isinstance(folders, list) or not all(
            isinstance(f, str) and f and f == f.strip() and not any(c in f for c in "/\\")
            and re.sub(r"[\s_-]", "", f.lower())
            and not any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in f) for f in folders):
        return ("OWNER_EXCLUDED_FOLDERS ist keine Liste von Ordnernamen (ohne Leerzeichen am Rand, ohne / und \\, "
                "ohne unsichtbare Zeichen, nicht nur aus Leerraum, - und _)")
    for key in _OWNER_PATH_KEYS:
        value = data[key]
        if (not isinstance(value, str) or not value or value != value.strip()
                or not _DRIVE_RE.fullmatch(ntpath.splitdrive(value)[0]) or not ntpath.isabs(value)):
            return f"{key} ist kein absoluter Pfad mit Laufwerksbuchstaben"
    legacy = (ntpath.normcase(ntpath.normpath(data[key])) for key in ("LEGACY_AUTOCUE_DIR", "LEGACY_ROOT"))
    if len(set(legacy)) != 1:
        return "LEGACY_AUTOCUE_DIR und LEGACY_ROOT meinen nicht denselben Ordner"
    return None


def read_owner(path: str | os.PathLike | None) -> Owner:
    """Read the owner file at path; never raises.

    Missing (or path None): OWNER_MISSING without a problem (the normal case of everybody but the
    owner). Unreadable, larger than OWNER_MAX_BYTES, not UTF-8 (a BOM is fine), not JSON, a key
    twice, unknown or missing, a wrong type or value: OWNER_BROKEN with the problem.
    """
    if path is None:
        return Owner(OWNER_MISSING, None)
    path = Path(path)
    try:
        with open(path, "rb") as handle:
            raw = handle.read(OWNER_MAX_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return Owner(OWNER_MISSING, path)
    except OSError as exc:
        return Owner(OWNER_BROKEN, path, f"nicht lesbar: {type(exc).__name__}")
    if len(raw) > OWNER_MAX_BYTES:
        return Owner(OWNER_BROKEN, path, f"größer als {OWNER_MAX_BYTES} Bytes")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_no_duplicate_keys)
    except UnicodeDecodeError:
        return Owner(OWNER_BROKEN, path, "kein UTF-8")
    except json.JSONDecodeError as exc:
        return Owner(OWNER_BROKEN, path, f"kein JSON (Zeile {exc.lineno})")
    except ValueError as exc:
        return Owner(OWNER_BROKEN, path, str(exc))
    problem = _owner_problem(data)
    if problem is not None:
        return Owner(OWNER_BROKEN, path, problem)
    return Owner(OWNER_PRESENT, path, None, tuple(data["ALLOWED_MACHINES"]), Path(data["LEGACY_ROOT"]),
                 Path(data["DEFAULT_LIBRARY_ROOT"]), tuple(data["OWNER_EXCLUDED_FOLDERS"]))


def owner_guard_folders(environ: Mapping[str, str]) -> list[Path]:
    """Where the owner's old autocue folder lies on his computers: <user folder>/Tools/autocue
    (USERPROFILE, HOME and Path.home()). Free of names."""
    homes = [environ.get("USERPROFILE", "").strip(), environ.get("HOME", "").strip()]
    try:
        homes.append(str(Path.home()))
    except RuntimeError:  # no home folder can be determined
        pass
    found: list[Path] = []
    for home in homes:
        if home and (folder := Path(home) / "Tools" / "autocue") not in found:
            found.append(folder)
    return found


def owner_problem(owner: Owner, environ: Mapping[str, str], *, test: bool) -> str | None:
    """Why no command may run because of the owner file (German; exit 6), else None.

    A broken owner file stops every command (in test mode as well). Outside test mode a missing
    one stops every command on a computer holding an old autocue folder (owner_guard_folders):
    that is the owner's computer before his file arrived, and as a foreign computer it could set
    up or use a setup file and write his library with another data root.
    """
    shown = owner.path or PROJECT_ROOT.parent / OWNER_FILE_NAME
    if owner.state == OWNER_BROKEN:
        return f"Besitzerdatei {shown} ist unbrauchbar ({owner.problem}) – bitte reparieren oder entfernen; nichts geändert"
    if owner.state == OWNER_PRESENT or test:
        return None
    for folder in owner_guard_folders(environ):
        if folder.is_dir():
            return (
                f"Besitzerdatei {shown} fehlt, aber hier liegt der alte autocue-Ordner {folder} – ohne die Datei "
                "ändert autocue auf diesem Rechner nichts (bitte die Datei synchronisieren); nichts geändert"
            )
    return None


_OWNER = read_owner(owner_file(os.environ, test=test_mode()))
OWNER_STATE = _OWNER.state
OWNER_PROBLEM = owner_problem(_OWNER, os.environ, test=test_mode())  # goes into DATA_ROOT_PROBLEM below
ALLOWED_MACHINES = _OWNER.allowed_machines  # computers allowed without a setup file (re-exported by autocue.state)
LEGACY_ROOT: Path | None = _OWNER.legacy_root  # the owner's old project folder: his data root (rule 3)
DEFAULT_LIBRARY_ROOT: Path | None = _OWNER.default_library_root  # the owner's library ("altvorgabe")
# genre folders left alone on a computer of ALLOWED_MACHINES (copied by autocue.library; excluded_folders there)
OWNER_EXCLUDED_FOLDERS: tuple[str, ...] = _OWNER.excluded_folders


def machine_name(environ: Mapping[str, str] | None = None, *, test: bool | None = None) -> str:
    """The upper-cased computer name: COMPUTERNAME, else platform.node().

    Under test (default: under_pytest(), read now) AUTOCUE_MACHINE wins when set.
    autocue.state.machine_name is this function.
    """
    environ = os.environ if environ is None else environ
    test = under_pytest() if test is None else test
    override = environ.get(MACHINE_ENV, "").strip() if test else ""
    name = override or environ.get("COMPUTERNAME", "").strip() or platform.node()
    return name.upper()


def platform_name() -> str:
    """sys.platform; in test mode AUTOCUE_PLATFORM overrides it (so Windows-only commands run in tests)."""
    override = os.environ.get(PLATFORM_ENV, "").strip() if test_mode() else ""
    return override or sys.platform


def state_dir() -> Path:
    """The local state folder: $AUTOCUE_STATE_DIR, else %LOCALAPPDATA%/autocue (nothing is created).

    Read on every call. Under pytest without AUTOCUE_STATE_DIR it raises StateError, so a
    test can never touch the real ledger.
    """
    return _state_dir_of(os.environ, test=under_pytest())


def default_state_dir(environ: Mapping[str, str] | None = None) -> Path:
    """This computer's own state folder, %LOCALAPPDATA%/autocue, whatever AUTOCUE_STATE_DIR says."""
    environ = os.environ if environ is None else environ
    local = environ.get("LOCALAPPDATA", "").strip()
    return (Path(local) if local else Path.home() / "AppData" / "Local") / "autocue"


def uses_default_state_dir() -> bool:
    """True when state_dir() is this computer's own state folder (never under pytest).

    Only that folder holds the machine's real ledger; a scratch folder set through
    AUTOCUE_STATE_DIR must never write into the data root (e.g. the ledger mirror).
    """
    if under_pytest():
        return False
    return _same_place(state_dir(), default_state_dir())


def _state_dir_of(environ: Mapping[str, str], *, test: bool) -> Path:
    override = environ.get(STATE_ENV, "").strip()
    if override:
        return Path(os.path.abspath(os.path.expanduser(override)))
    if test:
        raise StateError(f"{STATE_ENV} fehlt: unter pytest wird der echte Zustandsordner nie benutzt")
    return default_state_dir(environ)


def _same_place(current: Path, default: Path) -> bool:
    if os.path.normcase(os.path.abspath(current)) == os.path.normcase(os.path.abspath(default)):
        return True
    try:
        return os.path.samefile(current, default)
    except OSError:  # one of them does not exist (yet): different spellings of a missing folder
        return False


# --------------------------------------------------------------------------- resolution at import


@dataclass(frozen=True)
class Resolution:
    """What resolve() found: the data root and the library, with their sources."""

    data_root: Path
    data_source: str  # DATA_FROM_*
    problem: str | None  # German: why commands must not run with this data root (exit 6), else None
    library_root: Path | None
    library_source: str | None  # LIBRARY_FROM_* or None
    setup_warning: str | None  # why the setup file of the state folder was not used (see settings.read_setup)


_MODULE = object()  # resolve: read the module's LEGACY_ROOT now


def resolve(
    environ: Mapping[str, str],
    *,
    test_mode: bool,
    legacy_root: "Path | None | object" = _MODULE,
    project_root: Path = PROJECT_ROOT,
) -> Resolution:
    """The data root and the library by the rules of the module docstring (pure but for reading files).

    Raises StateError in test mode without AUTOCUE_STATE_DIR (and without AUTOCUE_DATA_DIR).
    Without an owner file (LEGACY_ROOT, DEFAULT_LIBRARY_ROOT None) neither rule 3 nor "altvorgabe" apply.
    """
    if legacy_root is _MODULE:
        legacy_root = LEGACY_ROOT
    machine = machine_name(environ, test=test_mode)
    allowed = machine in ALLOWED_MACHINES
    explicit_state = environ.get(STATE_ENV, "").strip()
    state_folder = None
    if not test_mode or explicit_state:
        state_folder = _state_dir_of(environ, test=test_mode)
    data_env = environ.get(DATA_ENV, "").strip()
    problem = None
    if data_env:
        data_root, source = Path(os.path.abspath(os.path.expanduser(data_env))), DATA_FROM_ENV
    elif test_mode:
        data_root, source = _state_dir_of(environ, test=True), DATA_FROM_TEST_STATE
    elif allowed and legacy_root is not None and _same_place(state_folder, default_state_dir(environ)):
        data_root, source = Path(legacy_root), DATA_FROM_LEGACY
        if not data_root.is_dir():
            problem = (
                f"Datenordner {data_root} fehlt (dort liegen Werksmodell, Sicherungen und Ledger-Spiegel dieses "
                "Rechners) – bitte wiederherstellen; nichts geändert"
            )
    else:
        data_root, source = state_folder, DATA_FROM_STATE
    if problem is None and is_inside(os.path.abspath(data_root), project_root):
        problem = (
            f"Datenordner {data_root} liegt im Code-Ordner {project_root}; dort legt autocue nichts an – "
            f"bitte {DATA_ENV} bzw. {STATE_ENV} auf einen Ort außerhalb setzen; nichts geändert"
        )
    library_root: Path | None = None
    library_source: str | None = None
    setup_warning = None
    library_env = environ.get(LIBRARY_ENV, "").strip()
    if library_env:
        library_root, library_source = Path(library_env), LIBRARY_FROM_ENV
    if state_folder is not None:
        setup, setup_warning = settings.read_setup(state_folder, machine=machine)
        if library_root is None and setup is not None:
            library_root, library_source = setup.library_root, LIBRARY_FROM_SETUP
    if library_root is None and allowed and DEFAULT_LIBRARY_ROOT is not None:
        library_root, library_source = DEFAULT_LIBRARY_ROOT, LIBRARY_FROM_DEFAULT
    return Resolution(data_root, source, problem, library_root, library_source, setup_warning)


def layout(data_root: Path) -> dict[str, Path]:
    """The data paths below data_root, keyed by their names in this module (the old project layout)."""
    data = Path(data_root) / "data"
    cache = data / "cache"
    models = Path(data_root) / "models"
    return {
        "DATA_DIR": data,
        "INDEX_PATH": data / "index.jsonl",
        "FOLDS_PATH": data / "folds.json",
        "CACHE_DIR": cache,
        "FEATURES_DIR": cache / "features",
        "LOGS_DIR": data / "logs",
        "TMP_DIR": data / "tmp",
        "REPORTS_DIR": data / "reports",
        "BACKUPS_DIR": data / "backups",  # default folder for tagwrite's backup records
        "EXPERIMENTS_DIR": Path(data_root) / "experiments",  # out-of-fold predictions per model
        "MODELS_DIR": models,
        "PRODUCTION_DIR": models / "production",  # the factory model (registry.FACTORY_DIR)
        "MIRROR_DIR": data / "ledger_mirror",  # write-only copy of the real ledger (state.mirror_path)
    }


def data_root_problem() -> str | None:
    """Why no command may run with this data root (German; exit 6), None when it is fine."""
    return DATA_ROOT_PROBLEM


def real_setup_library() -> Path | None:
    """The library set up in the setup file of this computer's DEFAULT state folder, None without one.

    Read at call time, ignoring AUTOCUE_STATE_DIR and AUTOCUE_LIBRARY; never in test mode.
    tagwrite writes there only with the default state folder (its real ledger).
    """
    if test_mode():
        return None
    setup, _ = settings.read_setup(default_state_dir(), machine=machine_name())
    return None if setup is None else setup.library_root




# --------------------------------------------------------------------------- path spellings

_EXTENDED_PREFIX = "\\\\?\\"  # \\?\C:\... (Windows extended-length path)
_EXTENDED_UNC_PREFIX = "\\\\?\\UNC\\"  # \\?\UNC\server\share\...


def plain_path(path: str | os.PathLike) -> str:
    """path without the Windows extended-length prefix: \\\\?\\C:\\x -> C:\\x, \\\\?\\UNC\\srv\\x -> \\\\srv\\x."""
    text = os.fspath(path)
    if os.name == "nt":
        text = text.replace("/", "\\")
    if text.startswith(_EXTENDED_UNC_PREFIX):
        return "\\\\" + text[len(_EXTENDED_UNC_PREFIX) :]
    if text.startswith(_EXTENDED_PREFIX):
        return text[len(_EXTENDED_PREFIX) :]
    return text


def relative_inside(path: str | os.PathLike, root: str | os.PathLike | None) -> PurePath | None:
    """The part of path below root, or None when path does not lie in root (root itself gives ".").

    root None (no library) holds nothing.

    Every spelling Windows allows counts: other case, the \\\\?\\ prefix, 8.3 short names,
    junctions and symbolic links (both sides resolved) and other routes to the same folder
    such as an admin share (\\\\localhost\\C$\\...), found by comparing the folders' file
    identity (os.stat) along path's existing parents. Reads only file metadata.
    """
    if root is None:
        return None
    target = Path(plain_path(path))
    folder = Path(plain_path(root))
    for a, b in ((target, folder), (_resolved(target), _resolved(folder))):
        relative = _below(a, b)
        if relative is not None:
            return relative
    try:
        identity = _identity(os.stat(folder))
    except OSError:  # a missing root holds nothing
        return None
    if identity is None:
        return None
    resolved = _resolved(target)
    for ancestor in (resolved, *resolved.parents):
        try:
            if _identity(os.stat(ancestor)) == identity:
                return PurePath(resolved.relative_to(ancestor))
        except (OSError, ValueError):
            continue
    return None


def is_inside(path: str | os.PathLike, root: str | os.PathLike | None) -> bool:
    """True when path lies in root (or is root), in any spelling (see relative_inside)."""
    return relative_inside(path, root) is not None


def _resolved(path: Path) -> Path:
    try:
        return Path(plain_path(path.resolve()))
    except (OSError, RuntimeError):  # RuntimeError: a symlink loop
        return Path(os.path.abspath(path))


def _below(path: Path, root: Path) -> PurePath | None:
    a = os.path.normcase(os.path.abspath(path))
    b = os.path.normcase(os.path.abspath(root))
    try:
        if os.path.commonpath([a, b]) != b:
            return None
    except ValueError:  # different drives
        return None
    return PurePath(os.path.relpath(os.path.abspath(path), os.path.abspath(root)))


def _identity(stat: os.stat_result) -> tuple[int, int] | None:
    """(device, file index) of a folder; None when the file system gives no file index."""
    return (stat.st_dev, stat.st_ino) if stat.st_ino else None


_CURRENT = object()  # music_folders: read the module's LIBRARY_ROOT / LIBRARY_SOURCE now


def music_folders(
    library_root: "Path | None | object" = _CURRENT, source: "str | None | object" = _CURRENT
) -> list[Path]:
    """The folders autocue creates no files in (result files, backups), each once, read at call time.

    - the music folder of the old default (the folder holding DEFAULT_LIBRARY_ROOT,
      which also holds Serato's database), as always - with an owner file only;
    - a library from $AUTOCUE_LIBRARY or the old default: its parent folder, as always;
    - a library from the setup file: only the library itself - its parent is often the user
      profile (C:/Users/x/Music), and every result file under %APPDATA% would be refused;
    - no library: nothing more.
    A library directly on a drive root protects only the library itself. library_root /
    source: another library than LIBRARY_ROOT / LIBRARY_SOURCE (cli passes its copy).
    """
    library_root = LIBRARY_ROOT if library_root is _CURRENT else library_root
    source = LIBRARY_SOURCE if source is _CURRENT else source
    folders = []
    if library_root is not None:
        library = Path(library_root).resolve()
        own = source == LIBRARY_FROM_SETUP or library.parent == Path(library.anchor)
        folders.append(library if own else library.parent)
    if DEFAULT_LIBRARY_ROOT is not None:
        default = Path(DEFAULT_LIBRARY_ROOT).resolve()
        folders.append(default if default.parent == Path(default.anchor) else default.parent)
    unique: list[Path] = []
    for folder in folders:
        if folder not in unique:
            unique.append(folder)
    return unique


# --------------------------------------------------------------------------- the constants (once, at import)

if test_mode():  # tests name the owner's computer neutrally; outside test mode ALLOWED_MACHINES stays as read above
    _test_allowed = tuple(n.strip().upper() for n in os.environ.get(ALLOWED_ENV, "").split(",") if n.strip())
    if _test_allowed:
        ALLOWED_MACHINES = _test_allowed
_RESOLVED = resolve(os.environ, test_mode=test_mode())
DATA_ROOT = _RESOLVED.data_root
DATA_ROOT_PROBLEM = OWNER_PROBLEM or _RESOLVED.problem  # read through data_root_problem(); tests patch it
_LAYOUT = layout(DATA_ROOT)
DATA_DIR = _LAYOUT["DATA_DIR"]
INDEX_PATH = _LAYOUT["INDEX_PATH"]
FOLDS_PATH = _LAYOUT["FOLDS_PATH"]
CACHE_DIR = _LAYOUT["CACHE_DIR"]
FEATURES_DIR = _LAYOUT["FEATURES_DIR"]
LOGS_DIR = _LAYOUT["LOGS_DIR"]
TMP_DIR = _LAYOUT["TMP_DIR"]
REPORTS_DIR = _LAYOUT["REPORTS_DIR"]
BACKUPS_DIR = _LAYOUT["BACKUPS_DIR"]
EXPERIMENTS_DIR = _LAYOUT["EXPERIMENTS_DIR"]
MODELS_DIR = _LAYOUT["MODELS_DIR"]
PRODUCTION_DIR = _LAYOUT["PRODUCTION_DIR"]
MIRROR_DIR = _LAYOUT["MIRROR_DIR"]

LIBRARY_ROOT: Path | None = _RESOLVED.library_root
LIBRARY_SOURCE: str | None = _RESOLVED.library_source
