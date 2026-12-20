"""A file name that is not valid UTF-8 in the training run (contract Einrichtung 4, 5).

library.scan hands such a name on as a str with a lone surrogate (autocue.surrogates): on POSIX
a byte that is not UTF-8 (\\udc80..\\udcff), on Windows half of a UTF-16 pair (\\ud800..\\udfff).
The run learns from such a track like from any other: the manifest of the built version names
it, and status.json stays writable whatever text ends up in it (a message with the library
folder, the path of the log).
"""

import json
import os
import sys
from pathlib import Path

import lernlauf_audio as la
import pytest
from test_train import SMALL, WORKERS, InProcessChild, call, last_of

from autocue import cli, features, paths, registry, state, train, trainstate
from autocue.commands import lernen

POSIX_FORM = "Musik/kaputt\udcff name.mp3"
WINDOWS_FORM = "C:/Musik/halb\ud800 name.mp3"
ORDINARY = "Für Elise – Кино 東京 🎧.mp3"


@pytest.fixture
def lib(tmp_path, monkeypatch, tmp_path_factory) -> Path:
    """The small library and recipe of test_train (ten tracks, two workers, the child in this process)."""
    monkeypatch.setattr(train, "RECIPE", SMALL)
    monkeypatch.setattr(features, "default_workers", lambda: WORKERS)
    root = tmp_path / "Musik" / "Library"
    la.write_library(root, la.rule_tracks(10), tmp_path_factory.mktemp("lernlauf_audio"))
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", root)
    monkeypatch.setenv(paths.LIBRARY_ENV, str(root))
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    return root


@pytest.fixture
def child(monkeypatch) -> InProcessChild:
    spawner = InProcessChild()
    monkeypatch.setattr(lernen, "spawn_child", spawner)
    return spawner


@pytest.mark.parametrize("text", [POSIX_FORM, WINDOWS_FORM])
def test_status_json_takes_a_text_with_a_lone_surrogate(tmp_path, text):
    path = tmp_path / "status.json"
    writer = trainstate.StatusWriter({"state": trainstate.RUNNING, "detail": None}, path=path)

    assert writer.update(force=True, detail=text, log=text) is True

    document = json.loads(path.read_text(encoding="utf-8"))  # strict UTF-8, as every reader opens it
    assert document["detail"] == text and document["log"] == text
    assert writer.failures == 0 and list(tmp_path.iterdir()) == [path]  # no temporary file left behind


def test_status_json_keeps_its_bytes_for_ordinary_text(tmp_path):
    path = tmp_path / "status.json"
    writer = trainstate.StatusWriter({"state": trainstate.RUNNING, "detail": ORDINARY}, path=path)

    assert writer.update(force=True) is True

    expected = json.dumps(writer.fields, ensure_ascii=False, indent=1) + "\n"
    assert path.read_bytes() == expected.encode("utf-8")


@pytest.mark.parametrize("name", [POSIX_FORM, WINDOWS_FORM])
def test_the_manifest_of_a_run_takes_a_name_with_a_lone_surrogate(tmp_path, name):
    rows = [{"id": "0a", "rel_path": name, "fold": -1}, {"id": "0b", "rel_path": ORDINARY, "fold": 0}]
    path = tmp_path / registry.MANIFEST_FILE

    train.write_manifest(path, rows)

    lines = path.read_text(encoding="utf-8").splitlines()  # strict UTF-8, as registry.training_manifest reads it
    assert [json.loads(line) for line in lines] == rows
    assert lines[1] == json.dumps(rows[1], ensure_ascii=False)  # an ordinary name: the same bytes as before


@pytest.mark.skipif(sys.platform == "win32", reason="a file name of bytes that are not UTF-8 exists only on POSIX")
def test_a_track_whose_name_is_not_utf8_is_learned_from_like_any_other(lib, child, capsys, monkeypatch, tmp_path):
    """einrichten --pruefen -> einrichten -> lernen --neu with one file renamed to bytes that are not UTF-8."""
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    monkeypatch.setenv(paths.DATA_ENV, str(tmp_path / "daten"))
    victim = sorted(lib.rglob("*.mp3"))[0]
    broken = os.path.join(os.fsencode(victim.parent), b"kaputt\xff name.mp3")
    os.rename(os.fsencode(victim), broken)
    name = Path(os.fsdecode(broken)).name
    assert "\udcff" in name

    code, check = call(capsys, "einrichten", "--pruefen", "--library", str(lib))
    assert code == 0 and check["ready"] is True and check["library"]["examples"] == 10
    code, _ = call(capsys, "einrichten", "--library", str(lib))
    assert code == 0
    code, started = call(capsys, "lernen", "--neu")
    assert (code, started["reason"], child.codes) == (0, "ok", [0]), started

    last = last_of(capsys)
    assert last["result"] == "uebernommen" and last["reason"] is None, last
    assert last["examples"] == 10 and last["skipped_files"] == 0 and last["trained"] + last["held_out"] == 10
    manifest = registry.training_manifest(registry.read_version(last["version"]))
    assert len(manifest) == 10 and [row["rel_path"] for row in manifest if name in row["rel_path"]] != []
    assert sum(name in row["rel_path"] for row in manifest) == 1
    status = json.loads(trainstate.status_path().read_text(encoding="utf-8"))
    assert status["state"] == trainstate.FINISHED and status["last"]["result"] == "uebernommen"
