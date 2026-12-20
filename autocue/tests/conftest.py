"""Shared fixtures. Library fixtures are session-scoped, read-only and skip without the library.

State isolation: every test gets its own state folder, AUTOCUE_STATE_DIR = tmp_path/"state"
(not created; fixture state_dir), and AUTOCUE_MACHINE = AUTOCUE_ALLOWED_MACHINES = STUDIOPC
(TEST_MACHINE, a neutral name for the owner's computer), so the machine gate is open. A
test overrides either with monkeypatch.setenv, e.g. AUTOCUE_MACHINE=LAPTOP to check the
gate. Before anything of autocue is imported (the top of this module, before its
imports; autocue.paths resolves the data root and the library once, at import) and so
before the first test, AUTOCUE_STATE_DIR points into a temporary folder that is removed at
the end: no code running under pytest can ever reach the real %LOCALAPPDATA%/autocue, the
data root of the tests is that folder (paths.DATA_ROOT), and the library is the old default
of the neutral owner file below (paths.DEFAULT_LIBRARY_ROOT, C:/Users/Studio/Music/Library; it
does not exist: library tests skip). To run them against a real library, set AUTOCUE_LIBRARY
(read-only for every test).

Owner file: the real <repository>/besitzer.lokal.json is never read under test. Before the
first import AUTOCUE_OWNER_FILE names a neutral one written to its own temporary folder
(TEST_OWNER: STUDIOPC, C:/Users/Studio/..., the folder "Eigenbau"; set again for every test, so subprocesses
inherit it); _never_the_real_owner_file checks the choice once per session. A subprocess
started outside test mode (no PYTEST_CURRENT_TEST) gets AUTOCUE_OWNER_FILE=off
(test_grundlage._child_env; test_owner_file checks every such place).

Reference numbers of a local reference library (file and frame counts, cue statistics, the
backup records of its write runs) are not part of the code either: the library tests that pin
them read <repository>/besitzer.lokal.referenz.json (fixture library_reference; untracked like
every besitzer.lokal* file) and skip without it.

Tagged MP3 copies: serato_mp3 builds them under tmp_path with tests/serato_fixtures.py
(BeatGrid, Markers2/Markers_, ID3v1, APE); silent_mp3_of renders silent sources of any length.
"""

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

TEST_MACHINE = "STUDIOPC"  # stands for the owner's computer: paths.ALLOWED_MACHINES under test
TEST_LEGACY_ROOT = Path("C:/Users/Studio/Tools/autocue")  # paths.LEGACY_ROOT under test
TEST_LIBRARY_ROOT = Path("C:/Users/Studio/Music/Library")  # paths.DEFAULT_LIBRARY_ROOT under test
TEST_OWNER_FOLDERS = ("Eigenbau",)  # paths.OWNER_EXCLUDED_FOLDERS under test (a neutral folder name)
TEST_OWNER = {
    "_hinweis": "neutrale Besitzerdatei der Tests (autocue/tests/conftest.py)",
    "schema": "musicautomate-besitzer/1",
    "AUTOCUE_HOST": TEST_MACHINE,
    "LEGACY_AUTOCUE_DIR": str(TEST_LEGACY_ROOT).replace("/", "\\"),
    "ALLOWED_MACHINES": [TEST_MACHINE],
    "LEGACY_ROOT": TEST_LEGACY_ROOT.as_posix(),
    "DEFAULT_LIBRARY_ROOT": TEST_LIBRARY_ROOT.as_posix(),
    "OWNER_EXCLUDED_FOLDERS": list(TEST_OWNER_FOLDERS),
}
# Before the first "import autocue...": autocue.paths reads all four while it is imported.
_session_state: Path | None = Path(tempfile.mkdtemp(prefix="autocue-test-state-"))
_session_owner: Path | None = Path(tempfile.mkdtemp(prefix="autocue-test-owner-"))
TEST_OWNER_FILE = _session_owner / "besitzer.test.json"
TEST_OWNER_FILE.write_text(json.dumps(TEST_OWNER, indent=1), encoding="utf-8")
os.environ["AUTOCUE_STATE_DIR"] = str(_session_state)
os.environ["AUTOCUE_MACHINE"] = TEST_MACHINE
os.environ["AUTOCUE_ALLOWED_MACHINES"] = TEST_MACHINE
os.environ["AUTOCUE_OWNER_FILE"] = str(TEST_OWNER_FILE)

import pytest  # noqa: E402 - after the variables above

import serato_fixtures  # noqa: E402
from autocue.folds import index_fingerprint, load_folds  # noqa: E402
from autocue.library import TrackRecord, scan_library  # noqa: E402
from autocue import paths  # noqa: E402
from autocue.paths import ALLOWED_ENV, FOLDS_PATH, LIBRARY_ROOT, OWNER_ENV, STATE_ENV  # noqa: E402
from autocue.serato_tags import read_geobs  # noqa: E402
from autocue.state import MACHINE_ENV  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    """Keep AUTOCUE_STATE_DIR, AUTOCUE_MACHINE, AUTOCUE_ALLOWED_MACHINES and AUTOCUE_OWNER_FILE as set above."""
    os.environ[STATE_ENV] = str(_session_state)
    os.environ[MACHINE_ENV] = TEST_MACHINE
    os.environ[ALLOWED_ENV] = TEST_MACHINE
    os.environ[OWNER_ENV] = str(TEST_OWNER_FILE)


def pytest_unconfigure(config: pytest.Config) -> None:
    for folder in (_session_state, _session_owner):
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def real_owner_file() -> Path:
    """Where the real owner file would lie (<repository>/besitzer.lokal.json); no test reads it."""
    return paths.PROJECT_ROOT.parent / paths.OWNER_FILE_NAME


@pytest.fixture(autouse=True, scope="session")
def _never_the_real_owner_file() -> None:
    """Once per session: the owner file autocue reads under test is the neutral one, never the real one."""
    chosen = paths.owner_file(os.environ, test=True)
    real = real_owner_file()
    for found in (chosen, paths._OWNER.path):
        assert found is not None and found.resolve() != real.resolve(), "tests must never read the real owner file"
    assert paths.OWNER_STATE == paths.OWNER_PRESENT and paths.ALLOWED_MACHINES == (TEST_MACHINE,)


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test: its own state folder tmp_path/state (not created) and the allowed machine name.

    AUTOCUE_ALLOWED_MACHINES and AUTOCUE_OWNER_FILE are set again so that subprocesses of the test inherit them.
    """
    monkeypatch.setenv(STATE_ENV, str(tmp_path / "state"))
    monkeypatch.setenv(MACHINE_ENV, TEST_MACHINE)
    monkeypatch.setenv(ALLOWED_ENV, TEST_MACHINE)
    monkeypatch.setenv(OWNER_ENV, str(TEST_OWNER_FILE))


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    """The state folder of this test (AUTOCUE_STATE_DIR; created only by code that writes state)."""
    return tmp_path / "state"


@pytest.fixture(scope="session")
def library_root() -> Path:
    if LIBRARY_ROOT is None or not LIBRARY_ROOT.is_dir():
        pytest.skip(f"music library not found at {LIBRARY_ROOT}")
    return LIBRARY_ROOT


@pytest.fixture(scope="session")
def library_mp3s(library_root: Path) -> list[Path]:
    return sorted(library_root.rglob("*.mp3"))


@pytest.fixture(scope="session")
def library_geobs(library_root: Path, library_mp3s: list[Path]) -> dict[str, dict[str, bytes]]:
    """GEOB frames of every library MP3, keyed by POSIX path relative to the library root."""
    return {p.relative_to(library_root).as_posix(): read_geobs(p) for p in library_mp3s}


@pytest.fixture(scope="session")
def library_records(library_root: Path) -> list[TrackRecord]:
    """A fresh in-memory scan of the library (the index file is not touched)."""
    return scan_library(library_root, out_path=None)


@pytest.fixture(scope="session")
def library_snapshot(library_records: list[TrackRecord]) -> None:
    """Skip tests that pin numbers of the library as it was when data/folds.json was made."""
    if not FOLDS_PATH.exists() or load_folds(FOLDS_PATH).index_fingerprint != index_fingerprint(library_records):
        pytest.skip("library changed since the reference numbers were taken")


REFERENCE_FILE_NAME = "besitzer.lokal.referenz.json"  # next to the owner file; never tracked (besitzer.lokal*)


def library_reference_file() -> Path:
    """Where the reference numbers of the local reference library lie: <repository>/besitzer.lokal.referenz.json."""
    return paths.PROJECT_ROOT.parent / REFERENCE_FILE_NAME


@pytest.fixture(scope="session")
def library_reference() -> dict:
    """The reference numbers of the local reference library (only read); skips without the file."""
    path = library_reference_file()
    if not path.is_file():
        pytest.skip(f"no {REFERENCE_FILE_NAME} next to the autocue folder (reference numbers of the library)")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _render_silence(path: Path, seconds: float) -> Path:
    """A silent stereo MP3 (128 kbit/s, Xing header) without any tag, rendered by ffmpeg."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", f"{seconds:g}",
         "-codec:a", "libmp3lame", "-b:a", "128k", "-id3v2_version", "0", "-write_xing", "1", str(path)],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def silent_mp3(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A 3 s silent MP3 without tags, rendered once by ffmpeg."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    return _render_silence(tmp_path_factory.mktemp("audio") / "silence.mp3", 3)


@pytest.fixture(scope="session")
def silent_mp3_of(tmp_path_factory: pytest.TempPathFactory) -> Callable[[float], Path]:
    """Factory: a silent MP3 of the given length in seconds without tags, rendered once per length."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not on PATH")
    rendered: dict[float, Path] = {}

    def make(seconds: float = 60) -> Path:
        if seconds not in rendered:
            rendered[seconds] = _render_silence(tmp_path_factory.mktemp("audio") / f"silence_{seconds:g}s.mp3", seconds)
        return rendered[seconds]

    return make


@pytest.fixture
def mp3_copy(silent_mp3: Path, tmp_path: Path) -> Callable[[str], Path]:
    """Factory placing a copy of the silent MP3 at tmp_path/<rel_path>."""

    def make(rel_path: str) -> Path:
        target = tmp_path / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(silent_mp3, target)
        return target

    return make


@pytest.fixture
def serato_mp3(silent_mp3_of: Callable[[float], Path], tmp_path: Path) -> Callable[..., Path]:
    """Factory: a tagged copy of a silent MP3 at tmp_path/<rel_path> (serato_fixtures.write_tagged).

        serato_mp3("Library/Techno/A - B.mp3", cues=[(bar_ms(4), ""), (bar_ms(20), "last 32")])
        serato_mp3("neu.mp3", beatgrid=None)             # not analysed by Serato yet
        serato_mp3("alt.mp3", id3v1=True, ape={"Artist": "A"})

    seconds: length of the silent audio (default 60 s = 37 bars of the 150 bpm test grid).
    The other keywords are those of serato_fixtures.write_tagged.
    """

    def make(rel_path: str = "music/track.mp3", *, seconds: float = 60, **options) -> Path:
        return serato_fixtures.write_tagged(silent_mp3_of(seconds), tmp_path / rel_path, **options)

    return make
