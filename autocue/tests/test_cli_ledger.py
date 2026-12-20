"""The real flows of vorschlag / zurueck / info with the ledger, on copies only.

A temporary library (paths.LIBRARY_ROOT and cli.LIBRARY_ROOT point at tmp_path/Musik/Library)
holds tagged MP3 copies built by tests/serato_fixtures.py; the state folder is the test's
own (conftest: AUTOCUE_STATE_DIR = tmp_path/state, machine STUDIOPC); cli.BACKUPS_DIR is in
tmp_path; the model is tests/fake_cue_model.FakeCueModel; the Serato check is injected.
The result documents are checked against contract_autocue_ma.md ("autocue-ma/1").
"""

import json
import os
import subprocess
import sys
import textwrap
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

import serato_fixtures as sf
from autocue import backfill, cli, corrections, locks, paths, predict, registry, state, tagwrite
from autocue.commands._common import SCHEMA
from autocue.ledger import (
    NO_PROPOSAL,
    PLANNED,
    RESTORED,
    UNKNOWN_MODEL,
    WRITE_FAILED,
    WRITTEN,
    Ledger,
    LedgerJournal,
    marker_digests,
)
from autocue.serato_tags import read_geobs
from autocue.state import MACHINE_ENV
from fake_cue_model import FakeCueModel, write_production

# ----------------------------------------------------------------------------- the contract

REASON_EXIT = {
    "ok": 0, "abgebrochen": 1, "stopdatei": 1, "ausgabe_geschlossen": 1, "fehler": 1, "aufruffehler": 2,
    "serato_laeuft": 3, "kein_modell": 4, "sperre_belegt": 5, "ledger_fehler": 6, "maschine_nicht_freigegeben": 7,
}
ENVELOPE = {"schema", "format", "reason", "exit", "time", "host", "state_dir"}
VORSCHLAG_STATUSES = {
    "geschrieben", "vorschlag", "kein_vorschlag", "wartet_auf_serato", "hat_cues", "schon_bearbeitet",
    "ausgeschlossen", "ausserhalb", "nicht_geschrieben", "fehler",
}
ZURUECK_RESULTS = {"cues_zurueck", "identisch", "schon", "von_dir_geaendert", "fehler"}


def check_envelope(doc: dict, fmt: str) -> None:
    assert doc["schema"] == SCHEMA and doc["format"] == fmt
    assert ENVELOPE <= doc.keys(), ENVELOPE - doc.keys()
    assert REASON_EXIT[doc["reason"]] == doc["exit"], (doc["reason"], doc["exit"])
    assert datetime.fromisoformat(doc["time"]).tzinfo is not None
    assert {"running", "processes"} <= doc["serato"].keys()


def check_vorschlag(doc: dict) -> dict:
    """The vorschlag document as the contract describes it; returns it."""
    check_envelope(doc, "autocue-vorschlag/1")
    assert {"available", "version", "created", "warning"} <= doc["model"].keys()
    assert {"run", "writing", "origin", "end_rule", "backup_dir", "undo", "counts", "files"} <= doc.keys()
    assert doc["origin"] in ("cli", "musicautomate") and doc["end_rule"] in ("never", "model", "always")
    for item in doc["files"]:
        assert {"path", "status", "message", "genre_cluster", "cues", "ledger"} <= item.keys()
        assert item["status"] in VORSCHLAG_STATUSES and isinstance(item["message"], str)
        for slot, cue in enumerate(item["cues"], 1):
            assert set(cue) == {"slot", "bar", "ms", "name", "score"} and cue["slot"] == slot <= 8
            assert isinstance(cue["ms"], int) and (cue["bar"] is None or isinstance(cue["bar"], int))
    assert doc["counts"] == dict(Counter(item["status"] for item in doc["files"]))
    if any(item["status"] == "geschrieben" for item in doc["files"]):
        assert doc["writing"] and isinstance(doc["run"], str) and doc["undo"] is not None
    if not doc["writing"]:
        assert doc["run"] is None and doc["undo"] is None and doc["backup_dir"] is None
    if doc["undo"] is not None:
        assert set(doc["undo"]) == {"run", "command"} and doc["undo"]["run"] == doc["run"]
        assert doc["undo"]["command"].endswith(f"zurueck --lauf {doc['run']}")
    return doc


def check_zurueck(doc: dict) -> dict:
    check_envelope(doc, "autocue-zurueck/1")
    assert {"run", "counts", "files"} <= doc.keys() and set(doc["counts"]) == ZURUECK_RESULTS
    for item in doc["files"]:
        assert {"path", "result", "message", "kept"} <= item.keys() and item["result"] in ZURUECK_RESULTS
        assert isinstance(item["kept"], list)
    assert sum(doc["counts"].values()) == len(doc["files"])
    assert doc["counts"] == {key: sum(i["result"] == key for i in doc["files"]) for key in ZURUECK_RESULTS}
    return doc


# ----------------------------------------------------------------------------- fixtures


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """tmp_path/Musik/Library is the library for tagwrite, the ledger and the CLI; backups go to tmp_path."""
    root = tmp_path / "Musik" / "Library"  # its parent is the music folder: no --ergebnis there
    root.mkdir(parents=True)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "BACKUPS_DIR", tmp_path / "backups")
    return root


@pytest.fixture
def track(serato_mp3, library) -> Callable[..., Path]:
    """Factory: a tagged copy in the temporary library ("Techno/a.mp3" etc.; serato_fixtures options)."""

    def make(rel_path: str = "Techno/a.mp3", **options) -> Path:
        return serato_mp3(f"Musik/Library/{rel_path}", **options).resolve()

    return make


@pytest.fixture
def production(tmp_path: Path) -> Path:
    return write_production(tmp_path / "prod", recipe="fake-rezept", tracks=42)


@pytest.fixture
def run_cli(capsys, production):
    """In-process run: (exit code, stdout, stderr); --modell is the fake production."""

    def run(*args, serato: list[str] | Callable[[], list[str]] = (), model: bool = True):
        argv = [str(a) for a in args]
        if model and argv[0] in ("vorschlag", "info"):
            argv += ["--modell", str(production)]
        check = serato if callable(serato) else lambda: list(serato)
        code = cli.main(argv, serato_check=check)
        out, err = capsys.readouterr()
        return code, out, err

    return run


@pytest.fixture
def ergebnis(tmp_path: Path) -> Path:
    return tmp_path / "ergebnis.json"


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def events(kind: str | None = None) -> list:
    return [e for e in Ledger().events() if kind is None or e.event == kind]


def progress_lines(err: str) -> list[dict]:
    return [json.loads(line) for line in err.splitlines() if line.startswith('{"event":')]


def by_name(doc: dict) -> dict[str, dict]:
    return {Path(item["path"]).name: item for item in doc["files"]}


def snapshot(*files: Path) -> dict[Path, tuple[bytes, int]]:
    return {f: (f.read_bytes(), f.stat().st_mtime_ns) for f in files}


def status_state(run_cli, path: Path, result: Path) -> str | None:
    """The state the `status` command gives path (None when that command is not available)."""
    cli.build_parser()
    if "status" not in cli._COMMANDS:
        return None
    assert run_cli("status", path, "--ergebnis", result)[0] == 0
    return read(result)["files"][0]["state"]


# ----------------------------------------------------------------------------- dry run and write


def test_dry_run_document_and_nothing_written(track, run_cli, ergebnis, library, tmp_path):
    new = track("Techno/a.mp3")
    cued = track("Techno/b.mp3", cues=[(sf.bar_ms(4), "")])
    no_grid = track("House/c.mp3", beatgrid=None)
    sample = track("samples/d.mp3")
    before = snapshot(new, cued, no_grid, sample)
    code, out, err = run_cli("vorschlag", library, "--ergebnis", ergebnis)
    assert code == 0 and snapshot(new, cued, no_grid, sample) == before
    doc = check_vorschlag(read(ergebnis))
    assert (doc["reason"], doc["writing"], doc["origin"], doc["end_rule"], doc["run"]) == ("ok", False, "cli", "never", None)
    items = by_name(doc)
    assert {name: item["status"] for name, item in items.items()} == {
        "a.mp3": "vorschlag", "b.mp3": "hat_cues", "c.mp3": "wartet_auf_serato", "d.mp3": "ausgeschlossen",
    }
    assert items["a.mp3"]["cues"] and items["a.mp3"]["genre_cluster"] == "techno" and items["a.mp3"]["ledger"] is None
    assert [item["path"] for item in doc["files"]] == [str(p) for p in sorted([new, cued, no_grid, sample], key=lambda p: str(p).lower())]
    assert doc["model"]["available"] and doc["model"]["version"] == "extern-prod"
    assert doc["serato"] == {"running": False, "processes": [], "checked": True}
    assert not (tmp_path / "backups").exists() and not Ledger().path.exists()  # a dry run appends nothing
    assert "Probelauf: keine Audiodatei wurde verändert." in out  # the human output stays
    events_ = progress_lines(err)  # --ergebnis alone turns the progress lines on
    assert [e["event"] for e in events_] == ["progress", "track"] * 4
    assert [e["status"] for e in events_ if e["event"] == "track"] == [i["status"] for i in doc["files"]]


def test_write_appends_planned_and_written_with_bars_scores_and_model(track, run_cli, ergebnis, library, tmp_path):
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3")
    code, out, _ = run_cli("vorschlag", a, b, "--schreiben", "--ergebnis", ergebnis)
    assert code == 0, out
    doc = check_vorschlag(read(ergebnis))
    (run_folder,) = (tmp_path / "backups").iterdir()
    assert doc["run"] == run_folder.name and doc["backup_dir"] == str(run_folder)
    assert doc["undo"]["command"] == f"{cli.LAUNCHER} zurueck --lauf {run_folder.name}"
    assert out.splitlines()[-1] == f"Rückgängig machen: {cli.LAUNCHER} zurueck --lauf {run_folder.name}"
    planned, written = events(PLANNED), events(WRITTEN)
    assert len(planned) == len(written) == 2
    for item, plan, done in zip(doc["files"], planned, written):
        assert item["status"] == "geschrieben" and item["ledger"] == plan.id
        assert done.ref == plan.id and done.seq == plan.seq + 1
        assert (plan.origin, plan.run, plan.data["track"]["path"]) == ("cli", run_folder.name, item["path"])
        assert plan.data["track"]["rel_path"] == Path(item["path"]).relative_to(library).as_posix()
        assert plan.data["model"]["version"] == "extern-prod" and plan.data["model"]["decode"]["end_rule"] == "never"
        assert plan.data["proposal"] == {"features_source": "audio", "genre_cluster": "techno"}
        assert [(c["slot"] - 1, c["bar"], c["ms"], c["name"]) for c in item["cues"]] == [
            (c["slot"], c["bar"], c["pos_ms"], c["name"]) for c in plan.data["cues"]
        ]
        assert [c["score"] for c in item["cues"]] == [round(c["score"], 4) for c in plan.data["cues"]]
        record = read(Path(plan.data["backup_record"]))
        assert record["run"] == run_folder.name and Path(record["path"]) == Path(item["path"])
    assert (tmp_path / "state" / "ledger_mirror").is_dir()  # mirrored after the appends (test mirror)


def test_write_again_and_ersetzen_make_a_new_entry_that_the_ledger_and_the_pass_use(
    track, run_cli, ergebnis, monkeypatch, library
):
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben")
    first = events(PLANNED)[-1]
    code, out, _ = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)  # it holds cues now
    assert code == 0 and check_vorschlag(read(ergebnis))["files"][0]["status"] == "hat_cues"
    assert len(events(PLANNED)) == 1 and "Rückgängig machen" not in out
    monkeypatch.setattr(predict, "MAX_PROPOSED", 2)  # other cues than the first write
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--ersetzen", "--ergebnis", ergebnis)
    assert code == 0
    second = events(PLANNED)[-1]
    assert second.id != first.id and check_vorschlag(read(ergebnis))["files"][0]["ledger"] == second.id
    assert second.data["markers_before"] == first.data["markers_after"]  # it replaced the tool's own cues
    assert Ledger().entry_for_path(path).id == second.id  # the newest entry counts
    result = corrections.run_pass(Ledger(), library_root=library, append=False)
    (diff,) = result.diffs
    assert diff.ref == second.id and diff.status == corrections.Status.UNVERAENDERT


def test_zurueck_lauf_restores_that_run_only_and_the_track_is_then_handled(track, run_cli, ergebnis, tmp_path):
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3")
    original = snapshot(a, b)
    run_cli("vorschlag", a, "--schreiben", "--sicherung", tmp_path / "lauf1")
    run_cli("vorschlag", b, "--schreiben", "--sicherung", tmp_path / "lauf2")
    written_b = b.read_bytes()
    code, out, _ = run_cli("zurueck", "--lauf", "lauf1", "--ergebnis", ergebnis)
    assert code == 0, out
    assert snapshot(a) == {a: original[a]} and b.read_bytes() == written_b  # byte-identical, mtime too
    doc = check_zurueck(read(ergebnis))
    assert doc["run"] == "lauf1" and doc["counts"]["identisch"] == 1
    assert [(Path(i["path"]), i["result"]) for i in doc["files"]] == [(a, "identisch")]
    (restored,) = events(RESTORED)
    assert restored.ref == events(PLANNED)[0].id and restored.data["mode"] == "strict" and restored.run == "lauf1"
    code, out, _ = run_cli("vorschlag", a, "--schreiben", "--ergebnis", ergebnis)  # never twice
    item = check_vorschlag(read(ergebnis))["files"][0]
    assert code == 0 and item["status"] == "schon_bearbeitet" and item["ledger"] == events(PLANNED)[0].id
    assert "zurückgenommen" in item["message"] and snapshot(a) == {a: original[a]}
    assert "1 schon bearbeitet" in out
    code, _, _ = run_cli("zurueck", "--lauf", "lauf1", "--ergebnis", ergebnis)  # a second time: nothing to do
    assert code == 0 and check_zurueck(read(ergebnis))["files"][0]["result"] == "schon"
    assert run_cli("zurueck", "--lauf", "gibt-es-nicht")[0] == 2


def test_never_twice_after_the_user_deleted_the_cues_and_erneut(track, run_cli, ergebnis, tmp_path):
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben")
    sf.set_markers(path, cues=())  # the user deleted every cue in Serato
    deleted = path.read_bytes()
    for writing in ([], ["--schreiben"]):
        code, out, _ = run_cli("vorschlag", path, *writing, "--ergebnis", ergebnis)
        item = check_vorschlag(read(ergebnis))["files"][0]
        assert code == 0 and item["status"] == "schon_bearbeitet" and item["cues"] == []
        assert "gelöscht" in item["message"] and path.read_bytes() == deleted
        assert "Nicht einzeln aufgeführt: 1 schon bearbeitet (jeden Track zeigen: --alle)." in out
    _, out, _ = run_cli("vorschlag", path, "--alle")
    assert "übersprungen: schon bearbeitet: die Cues von autocue wurden gelöscht (trotzdem: --erneut)" in out
    assert status_state(run_cli, path, tmp_path / "status.json") in ("schon_bearbeitet", None)
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--erneut", "--ergebnis", ergebnis)
    assert code == 0 and check_vorschlag(read(ergebnis))["files"][0]["status"] == "geschrieben"
    assert len(events(PLANNED)) == 2 and sf.read_cues(path)


def test_never_twice_follows_a_renamed_file(track, run_cli, ergebnis):
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben")
    sf.set_markers(path, cues=())
    renamed = path.with_name("a (umbenannt).mp3")
    path.rename(renamed)
    code, _, _ = run_cli("vorschlag", renamed, "--schreiben", "--ergebnis", ergebnis)
    item = check_vorschlag(read(ergebnis))["files"][0]
    assert code == 0 and item["status"] == "schon_bearbeitet" and not sf.read_cues(renamed)


def test_undone_ersetzen_with_hand_cues_is_handled_and_agrees_with_status(track, run_cli, ergebnis, tmp_path):
    """After an undo the hand cues are back: schon_bearbeitet (before hat_cues), as `status` says."""
    path = track("Techno/a.mp3", cues=[(sf.bar_ms(2), "hand")])
    run_cli("vorschlag", path, "--schreiben", "--ersetzen")
    run_cli("zurueck", "--datei", path)
    for options in ([], ["--ersetzen"]):
        code, _, _ = run_cli("vorschlag", path, *options, "--ergebnis", ergebnis)
        item = check_vorschlag(read(ergebnis))["files"][0]
        assert code == 0 and item["status"] == "schon_bearbeitet" and "zurückgenommen" in item["message"]
    assert status_state(run_cli, path, tmp_path / "status.json") in ("schon_bearbeitet", None)


def test_a_copy_of_a_written_track_is_not_blocked(track, run_cli, ergebnis, tmp_path):
    """Same audio at another path while the written file is still there: a duplicate, not a move."""
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben")
    copy = track("House/a.mp3")
    code, _, _ = run_cli("vorschlag", copy, "--ergebnis", ergebnis)
    assert code == 0 and check_vorschlag(read(ergebnis))["files"][0]["status"] == "vorschlag"


def test_empty_proposal_appends_no_proposal_and_is_then_handled(
    track, run_cli, ergebnis, monkeypatch, production, tmp_path
):
    """Without --modell the active version is used (here: the fake production as the factory model)."""
    monkeypatch.setattr(registry, "FACTORY_DIR", production)
    path = track("Techno/a.mp3")
    monkeypatch.setattr(FakeCueModel, "predict_proba", lambda self, t: np.zeros((t.n_bars, 4), np.float32))
    code, _, _ = run_cli("vorschlag", path, "--ergebnis", ergebnis, model=False)  # a dry run appends nothing
    doc = check_vorschlag(read(ergebnis))
    assert code == 0 and doc["files"][0]["status"] == "kein_vorschlag" and not events()
    assert doc["model"]["version"] == registry.FACTORY_VERSION and doc["model"]["available"]
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis, model=False)
    item = check_vorschlag(read(ergebnis))["files"][0]
    (event,) = events(NO_PROPOSAL)
    assert code == 0 and item["status"] == "kein_vorschlag" and item["ledger"] == event.id
    assert event.data["model"]["version"] == registry.FACTORY_VERSION
    assert event.data["track"]["rel_path"] == "Techno/a.mp3"
    for writing in ([], ["--schreiben"]):
        run_cli("vorschlag", path, *writing, "--ergebnis", ergebnis, model=False)
        item = check_vorschlag(read(ergebnis))["files"][0]
        assert item["status"] == "schon_bearbeitet" and "keine Cues vorgeschlagen" in item["message"]
    assert status_state(run_cli, path, tmp_path / "status.json") in ("schon_bearbeitet", None)
    other = write_production(tmp_path / "anderes")  # another model version may try again
    run_cli("vorschlag", path, "--modell", other, "--ergebnis", ergebnis, model=False)
    assert read(ergebnis)["files"][0]["status"] == "kein_vorschlag" and read(ergebnis)["model"]["version"] == "extern-anderes"
    run_cli("vorschlag", path, "--schreiben", "--erneut", "--ergebnis", ergebnis, model=False)
    assert check_vorschlag(read(ergebnis))["files"][0]["status"] == "kein_vorschlag"
    assert len(events(NO_PROPOSAL)) == 1  # recorded once


def test_files_outside_the_library_are_written_but_never_blocked(serato_mp3, library, run_cli, ergebnis, tmp_path):
    """Copies outside the library (tests, demo/) are written by a command line run, with a ledger entry; no never-twice."""
    outside = serato_mp3("woanders/a.mp3").resolve()
    run_cli("vorschlag", outside, "--schreiben")
    sf.set_markers(outside, cues=())
    code, out, _ = run_cli("vorschlag", outside, "--schreiben")
    assert code == 0 and "geschrieben und geprüft" in out and sf.read_cues(outside)
    assert [e.data["track"]["rel_path"] for e in events(PLANNED)] == [None, None]


def test_a_program_run_never_writes_files_outside_the_library(serato_mp3, library, run_cli, ergebnis):
    """Fixed bug: without --herkunft musicautomate an --ergebnis run wrote outside files that the contract
    calls "ausserhalb: never written" (and status then contradicted itself)."""
    outside = serato_mp3("woanders/a.mp3").resolve()
    before = snapshot(outside)
    for machine in (["--ergebnis", ergebnis], ["--json"]):
        for writing in ([], ["--schreiben"]):
            code, _, _ = run_cli("vorschlag", outside, *writing, *machine)
            assert code == 0 and snapshot(outside) == before
            if machine[0] == "--ergebnis":
                item = check_vorschlag(read(ergebnis))["files"][0]
                assert item["status"] == "ausserhalb" and item["cues"] == [] and item["ledger"] is None
    assert not events(PLANNED)
    assert status_state(run_cli, outside, ergebnis) in ("ausserhalb", None)


def test_musicautomate_never_touches_files_outside_the_library(serato_mp3, track, run_cli, ergebnis):
    inside, outside = track("Techno/a.mp3"), serato_mp3("woanders/b.mp3").resolve()
    before = outside.read_bytes()
    code, _, _ = run_cli("vorschlag", inside, outside, "--schreiben", "--herkunft", "musicautomate", "--ergebnis", ergebnis)
    doc = check_vorschlag(read(ergebnis))
    assert code == 0 and doc["origin"] == "musicautomate"
    assert [item["status"] for item in doc["files"]] == ["geschrieben", "ausserhalb"]
    assert outside.read_bytes() == before and events(PLANNED)[0].origin == "musicautomate"


# ----------------------------------------------------------------------------- stopping early


def test_serato_appearing_mid_batch_stops_before_the_next_replace(track, run_cli, ergebnis):
    a, b, c = track("Techno/a.mp3"), track("Techno/b.mp3"), track("Techno/c.mp3")
    before = snapshot(b, c)
    calls = []

    def serato_comes_up() -> list[str]:
        calls.append(1)  # 1: start of the run; 2: right before a's replace; 3: right before b's replace
        return ["Serato DJ Pro.exe"] if len(calls) >= 3 else []

    code, out, err = run_cli("vorschlag", a, b, c, "--schreiben", "--ergebnis", ergebnis, serato=serato_comes_up)
    assert code == 3
    assert sf.read_cues(a) and snapshot(b, c) == before
    doc = check_vorschlag(read(ergebnis))
    assert (doc["reason"], doc["exit"]) == ("serato_laeuft", 3) and "Serato wurde gestartet" in doc["message"]
    # fixed bug: the document said running false (the check before the batch) although Serato stopped it
    assert doc["serato"] == {"running": True, "processes": ["Serato DJ Pro.exe"], "checked": True}
    assert [item["status"] for item in doc["files"]] == ["geschrieben", "nicht_geschrieben", "nicht_geschrieben"]
    planned, failed = events(PLANNED), events(WRITE_FAILED)
    assert len(planned) == 2 and len(failed) == 1 and len(events(WRITTEN)) == 1
    assert failed[0].ref == planned[1].id == by_name(doc)["b.mp3"]["ledger"] and failed[0].data["file_unchanged"]
    assert "SeratoStartedError" in failed[0].data["error"]
    assert doc["undo"] is not None and len(list((Path(doc["backup_dir"])).glob("*.json"))) == 1
    assert "Abgebrochen nach 1 von 3 Dateien: Serato wurde gestartet (Serato DJ Pro.exe)." in out


def test_stop_file_stops_between_two_tracks(track, run_cli, ergebnis, tmp_path):
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3")
    stop = tmp_path / "stop"
    calls = []

    def create_stop_file() -> list[str]:
        calls.append(1)  # 1: start of the run; 2: right before a's replace (MusicAutomate creates the file now)
        if len(calls) == 2:
            stop.write_text("", encoding="utf-8")
        return []

    code, out, _ = run_cli("vorschlag", a, b, "--schreiben", "--stopdatei", stop, "--ergebnis", ergebnis,
                           serato=create_stop_file)
    assert code == 1 and sf.read_cues(a) and not sf.read_cues(b)
    doc = check_vorschlag(read(ergebnis))
    assert doc["reason"] == "stopdatei" and [i["status"] for i in doc["files"]] == ["geschrieben", "nicht_geschrieben"]
    assert "Abgebrochen nach 1 von 2 Dateien: Stoppdatei gefunden." in out


def test_max_caps_the_written_files(track, run_cli, ergebnis):
    files = [track(f"Techno/{name}.mp3") for name in "abc"]
    code, out, _ = run_cli("vorschlag", *files, "--schreiben", "--max", "2", "--ergebnis", ergebnis)
    doc = check_vorschlag(read(ergebnis))
    assert code == 0 and doc["reason"] == "ok"
    assert [i["status"] for i in doc["files"]] == ["geschrieben", "geschrieben", "nicht_geschrieben"]
    assert "--max 2 erreicht" in doc["files"][2]["message"] and not sf.read_cues(files[2])
    assert "--max 2 erreicht: 2 von 3 Dateien bearbeitet." in out
    code, _, _ = run_cli("vorschlag", *files[2:], "--max", "1", "--ergebnis", ergebnis)  # dry run: it counts proposals
    assert code == 0 and [i["status"] for i in read(ergebnis)["files"]] == ["vorschlag"]


def test_lock_held_by_another_process_is_exit_5(track, run_cli, ergebnis, state_dir):
    path = track("Techno/a.mp3")
    before = path.read_bytes()
    holder = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent("""
            import sys, time
            from autocue import locks
            lock = locks.write_lock(purpose="anderer Lauf").acquire()
            print("gesperrt", flush=True)
            sys.stdin.read()
        """)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=os.environ | {"PYTHONPATH": str(cli.PROJECT_ROOT)},
    )
    try:
        assert holder.stdout.readline().strip() == "gesperrt"
        code, _, err = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
        assert code == 5 and path.read_bytes() == before and "anderer Lauf" in err
        doc = check_vorschlag(read(ergebnis))
        assert doc["reason"] == "sperre_belegt" and doc["lock_holder"]["purpose"] == "anderer Lauf"
        assert doc["serato"]["running"] is None and doc["serato"]["checked"] is False  # not checked: unknown
        assert [(i["path"], i["status"]) for i in doc["files"]] == [(str(path), "nicht_geschrieben")]
        assert run_cli("zurueck", "--lauf", "x", "--ergebnis", ergebnis)[0] == 5
        assert check_zurueck(read(ergebnis))["reason"] == "sperre_belegt"
    finally:
        holder.stdin.close()
        holder.wait(timeout=30)
    assert not Ledger().path.exists()


def test_foreign_machine_is_exit_7_and_writes_nothing(track, run_cli, ergebnis, monkeypatch, tmp_path):
    path = track("Techno/a.mp3")
    before = path.read_bytes()
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    code, _, err = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
    assert code == 7 and path.read_bytes() == before and "LAPTOP" in err
    doc = check_vorschlag(read(ergebnis))
    assert doc["reason"] == "maschine_nicht_freigegeben" and doc["serato"]["running"] is None
    assert [i["status"] for i in doc["files"]] == ["nicht_geschrieben"]
    assert not (tmp_path / "state").exists() and not (tmp_path / "backups").exists()
    assert run_cli("zurueck", "--lauf", "x")[0] == 7
    assert run_cli("vorschlag", path)[0] == 0  # dry runs work everywhere


def test_damaged_ledger_is_exit_6_and_writes_nothing(track, run_cli, ergebnis):
    path = track("Techno/a.mp3")
    run_cli("vorschlag", track("Techno/b.mp3"), "--schreiben")
    ledger_path = Ledger().path
    ledger_path.write_bytes(b"kaputt\n" + ledger_path.read_bytes())
    before = path.read_bytes()
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
    assert code == 6 and path.read_bytes() == before
    doc = check_vorschlag(read(ergebnis))
    assert doc["reason"] == "ledger_fehler" and [i["status"] for i in doc["files"]] == ["nicht_geschrieben"]


def test_no_model_is_exit_4_with_a_document(track, run_cli, ergebnis, tmp_path):
    code, _, _ = run_cli("vorschlag", track(), "--modell", tmp_path / "nichts", "--ergebnis", ergebnis, model=False)
    doc = check_vorschlag(read(ergebnis))
    assert code == 4 and doc["reason"] == "kein_modell" and doc["model"]["available"] is False
    assert [i["status"] for i in doc["files"]] == ["nicht_geschrieben"]


# ----------------------------------------------------------------------------- machine options


def test_json_prints_one_document_and_progress_lines(track, run_cli, ergebnis, tmp_path):
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3", cues=[(sf.bar_ms(4), "")])
    code, out, err = run_cli("vorschlag", a, b, "--schreiben", "--json", "--ergebnis", ergebnis)
    assert code == 0
    (line,) = out.splitlines()  # nothing but the document on stdout
    doc = check_vorschlag(json.loads(line))
    assert doc == read(ergebnis) and line.isascii()
    assert [i["status"] for i in doc["files"]] == ["geschrieben", "hat_cues"]
    assert progress_lines(err) == [
        {"event": "progress", "n": 1, "total": 2, "path": str(a)},
        {"event": "track", "path": str(a), "status": "geschrieben"},
        {"event": "progress", "n": 2, "total": 2, "path": str(b)},
        {"event": "track", "path": str(b), "status": "hat_cues"},
    ]


def test_trotz_serato_with_a_machine_option_is_a_usage_error(track, run_cli, ergebnis):
    path = track()
    before = path.read_bytes()
    for machine in (["--json"], ["--ergebnis", ergebnis]):
        code, _, _ = run_cli("vorschlag", path, "--schreiben", "--trotz-serato", *machine, serato=["Serato.exe"])
        assert code == 2 and path.read_bytes() == before
    assert check_vorschlag(read(ergebnis))["reason"] == "aufruffehler"
    assert run_cli("zurueck", "--lauf", "x", "--trotz-serato", "--ergebnis", ergebnis)[0] == 2
    assert check_zurueck(read(ergebnis))["reason"] == "aufruffehler"


def test_serato_running_refuses_with_a_document(track, run_cli, ergebnis):
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3")
    code, _, _ = run_cli("vorschlag", a, b, "--schreiben", "--ergebnis", ergebnis, serato=["Serato DJ Pro.exe"])
    doc = check_vorschlag(read(ergebnis))
    assert code == 3 and doc["serato"] == {"running": True, "processes": ["Serato DJ Pro.exe"], "checked": True}
    # fixed bug: a refusal before the batch listed no files; now every file is nicht_geschrieben
    assert [(i["path"], i["status"]) for i in doc["files"]] == [(str(a), "nicht_geschrieben"), (str(b), "nicht_geschrieben")]
    assert doc["counts"] == {"nicht_geschrieben": 2} and "Serato läuft" in doc["files"][0]["message"]
    assert not Ledger().path.exists()


def test_dateiliste_with_json_lines_and_a_missing_entry(track, run_cli, ergebnis, library, tmp_path):
    a, b = track("Techno/a.mp3"), track("House/b.mp3")
    gone = library / "Techno" / "weg.mp3"
    listing = tmp_path / "liste.txt"
    listing.write_text(
        "# von MusicAutomate\n"
        + json.dumps({"path": str(b), "exported_at": "2026-11-22T10:15:00", "overwritten": False, "source": "musicautomate"})
        + f"\n{gone}\n{a}\n",
        encoding="utf-8",
    )
    code, out, _ = run_cli("vorschlag", "--dateiliste", listing, "--ergebnis", ergebnis)
    doc = check_vorschlag(read(ergebnis))
    assert code == 1 and doc["reason"] == "fehler"
    assert [(Path(i["path"]).name, i["status"]) for i in doc["files"]] == [
        ("b.mp3", "vorschlag"), ("weg.mp3", "fehler"), ("a.mp3", "vorschlag")
    ]
    assert by_name(doc)["weg.mp3"]["message"] == "Datei nicht gefunden"
    assert run_cli("vorschlag", "--dateiliste", tmp_path / "fehlt.txt", "--ergebnis", ergebnis)[0] == 2
    assert check_vorschlag(read(ergebnis))["reason"] == "aufruffehler"
    assert run_cli("vorschlag")[0] == 2  # neither PFAD nor --dateiliste


def test_endcues_option_goes_into_the_document_and_the_ledger(track, run_cli, ergebnis):
    run_cli("vorschlag", track(), "--schreiben", "--endcues", "gelernt", "--ergebnis", ergebnis)
    assert check_vorschlag(read(ergebnis))["end_rule"] == "model"
    assert events(PLANNED)[0].data["model"]["decode"]["end_rule"] == "model"


def test_cpu_sets_the_environment_unless_set(track, run_cli, monkeypatch):
    # setenv first, so monkeypatch removes the variable again afterwards (delenv of an unset variable
    # records nothing, and a leaked CUDA_VISIBLE_DEVICES=-1 would hide the GPU from later tests)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES")
    monkeypatch.setenv("AUTOCUE_THREADS", "2")
    assert run_cli("vorschlag", track(), "--cpu")[0] == 0
    assert os.environ["CUDA_VISIBLE_DEVICES"] == "-1" and os.environ["AUTOCUE_THREADS"] == "2"


# ----------------------------------------------------------------------------- zurueck


def test_zurueck_datei_takes_back_every_write_of_that_file(track, run_cli, ergebnis, monkeypatch):
    path = track("Techno/a.mp3", cues=[(sf.bar_ms(2), "hand")])
    original = path.read_bytes()
    run_cli("vorschlag", path, "--schreiben", "--ersetzen")
    monkeypatch.setattr(predict, "MAX_PROPOSED", 2)
    run_cli("vorschlag", path, "--schreiben", "--ersetzen")
    code, out, _ = run_cli("zurueck", "--datei", path, "--ergebnis", ergebnis)
    doc = check_zurueck(read(ergebnis))
    assert code == 0 and path.read_bytes() == original
    assert [i["result"] for i in doc["files"]] == ["identisch", "identisch"] and doc["run"] is None
    assert len(events(RESTORED)) == 2


def test_zurueck_keeps_the_users_cues_and_restores_after_a_serato_resave(track, run_cli, ergebnis):
    edited, resaved = track("Techno/a.mp3"), track("Techno/b.mp3")
    run_cli("vorschlag", edited, resaved, "--schreiben", "--sicherung", Path(ergebnis).parent / "lauf")
    sf.set_markers(edited, cues=[(sf.bar_ms(6), "meins")])  # the user moved the cues
    user = edited.read_bytes()
    sf.set_id3v1(resaved, title="neu gespeichert")  # Serato only re-saved the ID3v1 tag
    code, out, _ = run_cli("zurueck", "--lauf", "lauf", "--ergebnis", ergebnis)
    doc = check_zurueck(read(ergebnis))
    assert code == 0, out  # the user's change is no failure
    results = {Path(i["path"]).name: i for i in doc["files"]}
    assert results["a.mp3"]["result"] == "von_dir_geaendert" and edited.read_bytes() == user
    assert "von dir geändert – bleibt so" in results["a.mp3"]["message"]
    assert results["b.mp3"]["result"] == "cues_zurueck" and results["b.mp3"]["kept"] == ["ID3v1"]
    assert sf.read_cues(resaved) == () and "Cues zurückgenommen; von Serato behalten: ID3v1" in out
    assert "  1 von dir geändert – bleiben so\n" in out


def test_undoable_of_status_counts_only_what_zurueck_takes_back(track, run_cli, ergebnis, tmp_path):
    """runs[].undoable (status) agrees with zurueck: a corrected track (korrigiert) is kept by zurueck
    (von_dir_geaendert), so it is not undoable; after the undo nothing of the run is (MusicAutomate
    shows "Auto-Cues vom … entfernen" while undoable > 0 - found end to end, 22.11.2026)."""
    same, corrected = track("Techno/a.mp3"), track("Techno/b.mp3")
    assert run_cli("vorschlag", same, corrected, "--schreiben", "--sicherung", tmp_path / "lauf")[0] == 0
    first, *rest = sf.read_cues(corrected)
    sf.set_markers(corrected, cues=[replace(first, position_ms=first.position_ms + round(sf.BAR_S * 1000)), *rest])

    def run_of_status() -> tuple[dict, dict]:
        assert run_cli("status", same, corrected, "--durchgang", "--ergebnis", ergebnis)[0] == 0
        doc = read(ergebnis)
        return next(r for r in doc["runs"] if r["run"] == "lauf"), by_name(doc)

    run, items = run_of_status()
    assert items["b.mp3"]["tool"]["status"] == "korrigiert" and items["a.mp3"]["tool"]["status"] == "unveraendert"
    assert (run["written"], run["undoable"]) == (2, 1)
    assert run_cli("zurueck", "--lauf", "lauf", "--ergebnis", ergebnis)[0] == 0
    results = {Path(i["path"]).name: i["result"] for i in check_zurueck(read(ergebnis))["files"]}
    assert results["a.mp3"] in ("identisch", "cues_zurueck") and results["b.mp3"] == "von_dir_geaendert"
    run, items = run_of_status()
    assert (run["written"], run["undoable"]) == (2, 0)
    assert items["a.mp3"]["state"] == "schon_bearbeitet" and items["b.mp3"]["tool"]["status"] == "korrigiert"


def test_zurueck_stops_when_serato_appears(track, run_cli, ergebnis, tmp_path):
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3")
    run_cli("vorschlag", a, b, "--schreiben", "--sicherung", tmp_path / "lauf")
    calls = []

    def serato_comes_up() -> list[str]:
        calls.append(1)  # 1: start; 2: before the first replace; 3: before the second
        return ["Serato DJ Pro.exe"] if len(calls) >= 3 else []

    code, out, err = run_cli("zurueck", "--lauf", "lauf", "--ergebnis", ergebnis, serato=serato_comes_up)
    doc = check_zurueck(read(ergebnis))
    assert code == 3 and doc["reason"] == "serato_laeuft" and len(doc["files"]) == 1
    assert doc["serato"] == {"running": True, "processes": ["Serato DJ Pro.exe"], "checked": True}
    assert sum(not sf.read_cues(p) for p in (a, b)) == 1
    # fixed bug: progress events named the backup record, not the track
    progress = [e for e in progress_lines(err) if e["event"] == "progress"]
    assert [e["path"] for e in progress] == [doc["files"][0]["path"], str(next(p for p in (a, b) if sf.read_cues(p)))]
    assert all(e["path"].endswith(".mp3") for e in progress_lines(err))


def test_zurueck_lauf_finds_a_backup_folder_from_before_the_ledger(serato_mp3, library, run_cli, tmp_path):
    """Records written without the ledger (old runs) are found under BACKUPS_DIR/<run>."""
    path = serato_mp3("woanders/a.mp3")
    before = path.read_bytes()
    plan = tagwrite.plan_write(path, [(sf.bar_ms(2), "")])
    tagwrite.apply_write(plan, tmp_path / "backups" / "20261116-120000")  # outside the library: no journal needed
    code, out, _ = run_cli("zurueck", "--lauf", "20261116-120000")
    assert code == 0 and path.read_bytes() == before
    (restored,) = events(RESTORED)
    assert restored.ref is None and restored.run == "20261116-120000"


# ----------------------------------------------------------------------------- as MusicAutomate calls it


def test_end_to_end_in_a_subprocess_as_musicautomate_calls_it(serato_mp3, production, tmp_path):
    """`python -P -m autocue …` with AUTOCUE_LIBRARY, --dateiliste and --ergebnis; the real Serato check runs."""
    library = tmp_path / "Musik" / "Library"
    a = serato_mp3("Musik/Library/Techno/Ärger – neu!.mp3").resolve()
    b = serato_mp3("Musik/Library/House/b.mp3", beatgrid=None).resolve()
    listing = tmp_path / "liste.txt"
    listing.write_text("\n".join(json.dumps({"path": str(p), "exported_at": None, "overwritten": False,
                                             "source": "musicautomate"}, ensure_ascii=False) for p in (a, b)) + "\n",
                       encoding="utf-8")
    result = tmp_path / "ergebnis.json"
    env = os.environ | {
        "AUTOCUE_LIBRARY": str(library), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
        "PYTHONPATH": os.pathsep.join([str(cli.PROJECT_ROOT), str(Path(__file__).parent)]),
    }

    def autocue(*args) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-P", "-m", "autocue", *map(str, args)], cwd=cli.PROJECT_ROOT, env=env,
            capture_output=True, text=True, encoding="utf-8", timeout=600,
        )

    done = autocue(
        "vorschlag", "--dateiliste", listing, "--schreiben", "--max", "80", "--cpu", "--herkunft", "musicautomate",
        "--stopdatei", tmp_path / "stop", "--ergebnis", result, "--modell", production,
        "--sicherung", tmp_path / "backups" / "20261122-101500",  # never the real data/backups
    )
    doc = check_vorschlag(read(result))
    if doc["reason"] == "serato_laeuft":
        pytest.skip("Serato läuft auf diesem Rechner: der echte Serato-Check verweigert das Schreiben")
    assert done.returncode == doc["exit"] == 0, done.stderr
    assert [item["status"] for item in doc["files"]] == ["geschrieben", "wartet_auf_serato"]
    assert doc["run"] == "20261122-101500" and doc["origin"] == "musicautomate" and doc["host"] == "STUDIOPC"
    assert doc["state_dir"] == str(tmp_path / "state")
    lines = [line for line in done.stderr.splitlines() if line.startswith('{"event":')]
    assert len(lines) == 4 and [json.loads(line)["event"] for line in lines] == ["progress", "track"] * 2
    assert sf.read_cues(a)
    done = autocue("zurueck", "--lauf", "20261122-101500", "--ergebnis", result)
    undo = check_zurueck(read(result))
    assert done.returncode == 0 and [i["result"] for i in undo["files"]] == ["identisch"] and not sf.read_cues(a)


# ----------------------------------------------------------------------------- regressions of stage 1b

RUN_OLD = "20261121-111714"


@pytest.fixture
def import_paths(tmp_path, monkeypatch, library) -> None:
    """ledger-import reads the test's backups only (no demo, no run CSVs, no index)."""
    monkeypatch.setattr(backfill, "BACKUPS_DIR", tmp_path / "backups")
    monkeypatch.setattr(backfill, "DEMO_DIR", tmp_path / "keine_demo")
    monkeypatch.setattr(backfill, "DEFAULT_RUN_CSVS", {})
    monkeypatch.setattr(backfill, "INDEX_PATH", tmp_path / "kein_index.jsonl")


def test_a_lost_ledger_is_never_restarted_over_its_mirror(track, run_cli, ergebnis, import_paths, tmp_path):
    """Fixed bug: with the ledger gone but its mirror there, --schreiben started a new ledger and cued a
    track again whose tool cues the user had deleted; the mirror could then not be taken back."""
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "lauf1")
    sf.set_markers(path, cues=())  # the user deleted every cue
    mirror = state.mirror_path()
    assert mirror.read_bytes() == Ledger().path.read_bytes()
    Ledger().path.unlink()  # a new Windows: the state folder is gone, the synced mirror is not
    cleared = snapshot(path)
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
    doc = check_vorschlag(read(ergebnis))
    assert code == 6 and doc["reason"] == "ledger_fehler" and "--aus-spiegel" in doc["message"]
    assert snapshot(path) == cleared and not Ledger().path.exists()
    assert run_cli("zurueck", tmp_path / "lauf1", "--ergebnis", ergebnis)[0] == 6 and snapshot(path) == cleared
    assert run_cli("ledger-import", "--aus-spiegel")[0] == 0
    assert Ledger().path.read_bytes() == mirror.read_bytes()
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
    assert code == 0 and check_vorschlag(read(ergebnis))["files"][0]["status"] == "schon_bearbeitet"
    assert snapshot(path) == cleared


def _pre_ledger_write(run_cli, path: Path, tmp_path: Path) -> Path:
    """A write as the tool made it before the ledger existed: a /2 record in BACKUPS_DIR/RUN_OLD, no ledger."""
    run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "alt")
    (record,) = (tmp_path / "alt").glob("*.json")
    data = json.loads(record.read_text(encoding="utf-8"))
    data["format"] = "autocue-tagwrite-backup/2"
    for key in ("run", "audio_tolerant", "beatgrid_b64"):
        del data[key]
    target = tmp_path / "backups" / RUN_OLD / record.name
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    record.unlink()
    Ledger().path.unlink()
    state.mirror_path().unlink()
    return target


def test_writing_and_undoing_wait_for_the_import_of_the_writes_from_before_the_ledger(
    track, run_cli, ergebnis, import_paths, tmp_path
):
    """Fixed bug: before ledger-import ran, a track whose old tool cues the user had deleted was cued
    again, and an undo of an old run left a restored event that the import could not attach."""
    path, other = track("Techno/a.mp3"), track("Techno/b.mp3")
    _pre_ledger_write(run_cli, path, tmp_path)
    sf.set_markers(path, cues=())  # the user deleted the old run's cues
    cleared, untouched = snapshot(path), snapshot(other)
    code, _, _ = run_cli("vorschlag", path, other, "--schreiben", "--ergebnis", ergebnis)
    doc = check_vorschlag(read(ergebnis))
    assert code == 6 and doc["reason"] == "ledger_fehler" and "ledger-import" in doc["message"]
    assert [i["status"] for i in doc["files"]] == ["nicht_geschrieben"] * 2
    assert snapshot(path) == cleared and snapshot(other) == untouched and not events()
    assert run_cli("zurueck", "--lauf", RUN_OLD, "--ergebnis", ergebnis)[0] == 6 and not events()
    assert run_cli("vorschlag", path, "--ergebnis", ergebnis)[0] == 0  # a dry run writes nothing: it may run
    assert run_cli("ledger-import")[0] == 0
    code, _, _ = run_cli("vorschlag", path, other, "--schreiben", "--ergebnis", ergebnis)
    statuses = [i["status"] for i in check_vorschlag(read(ergebnis))["files"]]
    assert code == 0 and statuses == ["schon_bearbeitet", "geschrieben"] and snapshot(path) == cleared


def test_a_write_killed_after_the_replace_is_not_cued_again_once_the_user_cleared_it(
    track, run_cli, ergebnis, tmp_path
):
    """Fixed bug: a planned entry without outcome was decided from the marker bytes only; after the user
    deleted the cues (Serato saves the frames from before) it read as a failed write and was cued again."""
    path = track("Techno/a.mp3")
    plan = tagwrite.plan_write(path, [(sf.bar_ms(4), ""), (sf.bar_ms(8), "")])
    with locks.write_lock(purpose="test"):
        journal = LedgerJournal(Ledger(), run="lauf1", origin="cli", model=UNKNOWN_MODEL)
        journal.written = lambda planned_id, written_path: None  # the process died right after the replace
        tagwrite.apply_write(plan, tmp_path / "lauf1", journal=journal, run="lauf1")
    (planned,) = events(PLANNED)
    assert [e.event for e in events()] == [PLANNED] and sf.read_cues(path)
    sf.set_markers(path, cues=())  # the user deleted every cue: the frames are those from before the write
    assert marker_digests(read_geobs(path)) == planned.data["markers_before"]
    cleared = snapshot(path)
    for writing in ([], ["--schreiben"]):
        code, _, _ = run_cli("vorschlag", path, *writing, "--ergebnis", ergebnis)
        item = check_vorschlag(read(ergebnis))["files"][0]
        assert code == 0 and item["status"] == "schon_bearbeitet" and item["ledger"] == planned.id
    assert snapshot(path) == cleared and len(events(PLANNED)) == 1
    assert status_state(run_cli, path, tmp_path / "status.json") in ("schon_bearbeitet", None)


def test_the_next_write_run_records_the_outcome_of_killed_ones(track, run_cli, ergebnis, tmp_path, monkeypatch):
    """Fixed bug: only the durchgang persisted outcomes, and a write killed before its replace read as
    written once a later run put the same frames in (zurueck --lauf of the dead run then undid the other)."""
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3")
    plan = tagwrite.plan_write(a, [(sf.bar_ms(4), "")])
    with locks.write_lock(purpose="test"):
        journal = LedgerJournal(Ledger(), run="lauf1", origin="cli", model=UNKNOWN_MODEL)
        journal.written = lambda planned_id, written_path: None  # a: died right after the replace
        tagwrite.apply_write(plan, tmp_path / "lauf1", journal=journal, run="lauf1")
    real_replace, kill = tagwrite._replace_file, [True]

    def replace_or_die(*args):
        if kill[0]:
            raise KeyboardInterrupt  # b: died before the replace (the record is there, the file unchanged)
        return real_replace(*args)

    monkeypatch.setattr(tagwrite, "_replace_file", replace_or_die)
    assert run_cli("vorschlag", b, "--schreiben", "--sicherung", tmp_path / "lauf2")[0] == 1 and not sf.read_cues(b)
    kill[0] = False
    assert run_cli("vorschlag", b, "--schreiben", "--sicherung", tmp_path / "lauf3")[0] == 0 and sf.read_cues(b)
    planned = {e.run: e for e in events(PLANNED)}
    outcomes = {e.ref: e for e in events() if e.event in (WRITTEN, WRITE_FAILED)}
    assert (outcomes[planned["lauf1"].id].event, outcomes[planned["lauf1"].id].data["verified"]) == (WRITTEN, "file")
    assert outcomes[planned["lauf2"].id].event == WRITE_FAILED and outcomes[planned["lauf2"].id].data["file_unchanged"]
    assert all(outcomes[planned[run].id].data["resolved_from_file"] for run in ("lauf1", "lauf2"))
    assert outcomes[planned["lauf2"].id].run == "lauf2" and outcomes[planned["lauf3"].id].event == WRITTEN
    written_b = snapshot(b)
    assert run_cli("zurueck", "--lauf", "lauf2")[0] == 2 and snapshot(b) == written_b  # nothing of lauf2 to undo
    sf.set_markers(a, cues=())
    code, _, _ = run_cli("vorschlag", a, "--schreiben", "--ergebnis", ergebnis)
    assert code == 0 and check_vorschlag(read(ergebnis))["files"][0]["status"] == "schon_bearbeitet"


def test_tests_never_reach_the_real_backups_or_the_real_music_folder(track, run_cli, ergebnis, monkeypatch, tmp_path, library):
    """Fixed bug: under pytest only the test itself kept writes out of data/backups and the music folder."""
    path = track("Techno/a.mp3")
    before = snapshot(path)
    real_backups = tmp_path / "echte_sicherungen"  # stands in for the real data/backups
    monkeypatch.setattr(paths, "BACKUPS_DIR", real_backups)
    monkeypatch.setattr(cli, "BACKUPS_DIR", real_backups)
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
    assert code == 6 and "unter pytest" in read(ergebnis)["message"] and not real_backups.exists()
    monkeypatch.setattr(cli, "BACKUPS_DIR", tmp_path / "backups")
    monkeypatch.setattr(paths, "DEFAULT_LIBRARY_ROOT", library)  # the test library stands in for the real one
    code, _, _ = run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
    item = check_vorschlag(read(ergebnis))["files"][0]
    assert code == 1 and item["status"] == "fehler" and "Musikordner" in item["message"]
    assert snapshot(path) == before and not events(PLANNED)


def test_two_backup_folders_of_the_same_name_never_make_one_run(track, run_cli, ergebnis, tmp_path):
    """Fixed bug: --sicherung x/lauf and y/lauf became one run, and zurueck --lauf lauf undid both."""
    a, b = track("Techno/a.mp3"), track("Techno/b.mp3")
    assert run_cli("vorschlag", a, "--schreiben", "--sicherung", tmp_path / "x" / "lauf")[0] == 0
    before = snapshot(b)
    code, _, _ = run_cli("vorschlag", b, "--schreiben", "--sicherung", tmp_path / "y" / "lauf", "--ergebnis", ergebnis)
    doc = check_vorschlag(read(ergebnis))
    assert code == 2 and doc["reason"] == "aufruffehler" and "gibt es schon" in doc["message"]
    assert snapshot(b) == before and not (tmp_path / "y").exists()
    assert run_cli("vorschlag", b, "--schreiben", "--sicherung", tmp_path / "x" / "lauf")[0] == 0  # the same folder
    code, _, _ = run_cli("zurueck", "--lauf", "lauf", "--ergebnis", ergebnis)
    assert code == 0 and len(check_zurueck(read(ergebnis))["files"]) == 2
    first = cli._new_backup_dir()
    assert cli._new_backup_dir({first.name}).name != first.name  # a default folder skips the run ids it is told


def test_zurueck_lauf_also_takes_the_records_of_the_run_folder_the_ledger_lacks(
    track, serato_mp3, run_cli, ergebnis, tmp_path
):
    """Fixed bug: records of a run that the ledger did not name were skipped once the run had one entry."""
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben", "--ergebnis", ergebnis)
    run = read(ergebnis)["run"]
    outside = serato_mp3("woanders/b.mp3").resolve()
    before = outside.read_bytes()
    tagwrite.apply_write(tagwrite.plan_write(outside, [(sf.bar_ms(2), "")]), tmp_path / "backups" / run)  # no ledger
    code, out, _ = run_cli("zurueck", "--lauf", run, "--ergebnis", ergebnis)
    doc = check_zurueck(read(ergebnis))
    assert code == 0 and sorted(Path(i["path"]).name for i in doc["files"]) == ["a.mp3", "b.mp3"]
    assert outside.read_bytes() == before and not sf.read_cues(path)
    assert "1 Sicherung ohne Ledger-Eintrag" in out


def test_undoing_a_track_whose_cues_the_user_deleted_keeps_it_entfernt(track, run_cli, ergebnis, library, tmp_path):
    """Fixed bug: the undo said "schon wiederhergestellt" and turned "entfernt" into "zurueckgenommen"."""
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "lauf")
    sf.set_markers(path, cues=())  # the user deleted every cue autocue wrote
    cleared = snapshot(path)
    code, out, _ = run_cli("zurueck", "--lauf", "lauf", "--ergebnis", ergebnis)
    doc = check_zurueck(read(ergebnis))
    assert code == 0 and [i["result"] for i in doc["files"]] == ["von_dir_geaendert"] and snapshot(path) == cleared
    assert "alle Cues von autocue hast du gelöscht" in doc["files"][0]["message"] and not events(RESTORED)
    assert "1 von dir geändert – bleiben so" in out
    result = corrections.run_pass(Ledger(), library_root=library, append=False)
    assert [d.status for d in result.diffs] == [corrections.Status.ENTFERNT]


def test_an_undone_ersetzen_over_the_tools_own_write_makes_that_write_current_again(
    track, run_cli, ergebnis, monkeypatch, library, tmp_path
):
    """Fixed bug: after the undo the file held the first write's cues, yet status said provenance "hand"
    and the pass tracked only the undone entry, so the user's later edits of those cues went unseen."""
    path = track("Techno/a.mp3")
    run_cli("vorschlag", path, "--schreiben", "--sicherung", tmp_path / "lauf1")
    first_cues = sf.read_cues(path)
    monkeypatch.setattr(predict, "MAX_PROPOSED", 2)  # other cues than the first write
    run_cli("vorschlag", path, "--schreiben", "--ersetzen", "--sicherung", tmp_path / "lauf2")
    first, second = events(PLANNED)
    assert second.data["markers_before"] == first.data["markers_after"]
    assert run_cli("zurueck", "--lauf", "lauf2")[0] == 0 and sf.read_cues(path) == first_cues
    assert Ledger().entry_for_path(path).id == first.id
    result = corrections.run_pass(Ledger(), library_root=library, append=False)
    assert [(d.ref, d.status) for d in result.diffs] == [(first.id, corrections.Status.UNVERAENDERT)]
    cli.build_parser()
    if "status" in cli._COMMANDS:
        assert run_cli("status", path, "--ergebnis", ergebnis)[0] == 0
        item = read(ergebnis)["files"][0]
        assert (item["state"], item["provenance"], item["tool"]["run"], item["tool"]["status"]) == (
            "hat_cues", "tool", "lauf1", "unveraendert")
    code, _, _ = run_cli("vorschlag", path, "--ergebnis", ergebnis)
    assert code == 0 and check_vorschlag(read(ergebnis))["files"][0]["status"] == "hat_cues"
    sf.set_markers(path, [(sf.bar_ms(6), "meins")])  # the user now changes those cues
    result = corrections.run_pass(Ledger(), library_root=library, append=False)
    assert [(d.ref, d.status) for d in result.diffs] == [(first.id, corrections.Status.EIGENE_CUES)]


def test_modell_documents_carry_host_state_folder_and_model(run_cli, ergebnis, production, monkeypatch, tmp_path):
    """Fixed bug: modell documents had neither host nor state_dir (the contract's envelope)."""
    monkeypatch.setattr(registry, "FACTORY_DIR", production)
    for options in ([], ["--liste"]):
        code, _, _ = run_cli("modell", *options, "--ergebnis", ergebnis)
        doc = read(ergebnis)
        assert code == 0 and doc["host"] == "STUDIOPC" and doc["state_dir"] == str(tmp_path / "state")
        assert doc["model"]["available"] and doc["model"]["version"] == registry.FACTORY_VERSION
        assert {"available", "version", "created", "warning"} <= doc["model"].keys()


def test_the_light_constants_of_the_cli_agree_with_predict():
    """cli no longer imports predict (librosa) at import time; what it repeats must stay predict's."""
    assert cli.CLUSTERS == predict.CLUSTERS and cli.EXCLUDED_FOLDERS == predict.EXCLUDED_FOLDERS
    assert cli._Run(False, False, None, Path("."), 0).end_rule == predict.DEFAULT_END_RULE
    assert cli.evaluate.EXACT_TOL_MS == __import__("autocue.evaluate").evaluate.EXACT_TOL_MS


# ----------------------------------------------------------------------------- info


def test_info_names_state_ledger_version_and_end_cues(track, run_cli, tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "FACTORY_DIR", write_production(tmp_path / "werk"))  # reference files: of a factory
    code, out, _ = run_cli("info")
    assert code == 0
    assert "  Version: extern-prod\n" in out
    assert "  Endcues: nie (24er/16er werden nicht vorgeschlagen)\n" in out
    decoder = next(line for line in out.splitlines() if line.startswith("  Decoder: "))
    assert "end_rule" not in decoder and "t_cue=" in decoder
    assert f"  Zustandsordner: {tmp_path / 'state'}\n" in out
    assert "(noch keine Einträge)" in out and "  Referenzdateien des Werksmodells: Prüfsummen noch nicht erfasst\n" in out
    run_cli("vorschlag", track(), "--schreiben")
    _, out, _ = run_cli("info")
    assert "(2 Einträge, zuletzt geschrieben " in out

