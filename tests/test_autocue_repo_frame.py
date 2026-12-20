"""Repo-Rahmen fuer das mitgelieferte autocue (04.12.2026).

Anlass: autocue liegt kuenftig im Repo unter <repo>/autocue und ist mit
autocue_dir "" der Standard. Ursache der Sorge: ein versehentlich gestartetes
ECHTES autocue (ein Test mit leerem Ordner) erreichte sonst den echten
Zustandsordner und die echte Library; pytest sammelte die autocue-eigenen
Tests mit ein (andere Umgebung: numpy, torch); Modelle und Daten landeten in
git. Absicht: conftest biegt AUTOCUE_STATE_DIR/AUTOCUE_LIBRARY vor dem ersten
Import in Temp-Ordner um, pytest.ini begrenzt die Sammlung auf tests/, und
.gitignore haelt die grossen autocue-Ordner draussen.
"""

from __future__ import annotations

import configparser
import os
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _under_temp(value: str | None) -> bool:
    if not value:
        return False
    temp = os.path.normcase(os.path.abspath(tempfile.gettempdir()))
    return os.path.normcase(os.path.abspath(value)).startswith(temp + os.sep) or \
        os.path.basename(value).startswith("ma-tests-autocue-")


def test_conftest_points_autocue_state_and_library_to_temp():
    state, library = os.environ.get("AUTOCUE_STATE_DIR"), os.environ.get("AUTOCUE_LIBRARY")
    assert _under_temp(state) and os.path.isdir(state), state
    assert _under_temp(library) and os.path.isdir(library), library
    assert os.path.basename(state).startswith("ma-tests-autocue-state-")
    assert os.path.basename(library).startswith("ma-tests-autocue-library-")


def test_pytest_ini_collects_only_the_suite():
    ini = configparser.ConfigParser()
    assert ini.read(PROJECT_ROOT / "pytest.ini", encoding="utf-8")
    assert ini["pytest"]["testpaths"].split() == ["tests"]
    patterns = ini["pytest"]["norecursedirs"].split()
    assert "autocue" in patterns
    for default in (".*", "build", "dist", "*.egg", "venv"):  # pytest-Standard bleibt
        assert default in patterns


def test_gitignore_keeps_autocue_data_out():
    lines = {line.strip() for line in (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for entry in ("/autocue/data/", "/autocue/models/", "/autocue/experiments/", "/autocue/build/",
                  "/autocue/*.egg-info"):
        assert entry in lines, entry
