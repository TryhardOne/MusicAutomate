"""Tests of autocue status (autocue/commands/status.py): states, provenance, the tool object, runs, --durchgang.

Every test builds a small library of tagged MP3 copies under tmp_path/Music/Library
(paths.LIBRARY_ROOT points there), a ledger in the test's own state folder and a fake
factory model folder; nothing reads or writes the real library except the test marked
"library", which only reads a few real files with the state folder in tmp_path.
"""

import ctypes
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

import serato_fixtures as sf
from autocue import cli, corrections, locks, paths, predict, registry, scancache, state, trainstate
from autocue.audio_identity import file_digests
from autocue.commands import status as status_cmd
from autocue.ledger import (
    MARKER_DESCS,
    MOVED,
    NO_PROPOSAL,
    OBSERVED,
    PLANNED,
    RESTORED,
    WRITE_FAILED,
    WRITTEN,
    Event,
    GridInfo,
    Ledger,
    LedgerCue,
    ModelRef,
    marker_digests,
    track_data,
)
from autocue.library import cue_class
from autocue.paths import PROJECT_ROOT
from autocue.serato_tags import BEATGRID, read_geobs
from autocue.state import MACHINE_ENV

VERSION = registry.FACTORY_VERSION
MODEL = ModelRef(VERSION, "2026-11-16T02:00:00", "C:/autocue/models/production", {"end_rule": "never", "beta": 1.0})
SECONDS = 20  # 12 bars of the 150 bpm test grid
TOOL_CUES = [(2, ""), (6, ""), (9, "last 32")]  # (bar, name) autocue "wrote", slots 0..2
RUN = "20261121-111714"
NO_CHANGES = {"moved": 0, "added": 0, "deleted": 0, "renamed": 0, "nudged": 0}

LOCK_CHILD = """
import time
from autocue import locks
lock = locks.write_lock(purpose="kindprozess").acquire()
print("gesperrt", flush=True)
time.sleep(60)
"""


def _file_cues(cues: list[tuple[int, str]]) -> list[tuple[int, str]]:
    return [(sf.bar_ms(bar), name) for bar, name in cues]


class Music:
    """tmp_path/Music/Library with tagged copies, the ledger of the test's state folder and run helpers."""

    def __init__(self, tmp_path: Path, make: Callable[..., Path]) -> None:
        self.tmp_path = tmp_path
        self.root = tmp_path / "Music" / "Library"
        self.make = make
        self.ledger = Ledger()
        self.ergebnis = tmp_path / "ergebnis.json"

    def track(self, rel: str, cues: list[tuple[int, str]] = (), *, seconds: float = SECONDS, **options) -> Path:
        """A tagged copy at <library>/rel with these (bar, name) cues (same seconds: same audio)."""
        return self.make(f"Music/Library/{rel}", seconds=seconds, cues=_file_cues(list(cues)), **options)

    def tool_track(self, rel: str, cues: list[tuple[int, str]] = TOOL_CUES, *, run: str = RUN, origin: str = "cli",
                   outcome: str | None = WRITTEN, backup: bool = True, seconds: float = SECONDS) -> tuple[Path, Event]:
        """A copy holding cues plus the planned + outcome events autocue's write would have left."""
        path = self.track(rel, cues, seconds=seconds)
        return path, self.record_write(path, cues, run=run, origin=origin, outcome=outcome, backup=backup)

    def record_write(self, path: Path, cues: list[tuple[int, str]], *, run: str = RUN, origin: str = "cli",
                     outcome: str | None = WRITTEN, backup: bool = True, planned_extra: dict | None = None,
                     written_extra: dict | None = None) -> Event:
        geobs = read_geobs(path)
        digests = file_digests(path)
        record = self.tmp_path / "backups" / run / f"{path.stem}.json"
        if backup:
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text("{}", encoding="utf-8")
        written = [LedgerCue(slot, sf.bar_ms(bar), name, bytes(sf.DEFAULT_CUE_COLORS[slot]).hex(), cue_class(name),
                             bar=bar, score=0.9) for slot, (bar, name) in enumerate(cues)]
        with self.lock():
            planned = self.ledger.append(
                PLANNED, origin=origin, run=run,
                track=track_data(path, strict=digests.strict, tolerant=digests.tolerant, library_root=self.root),
                grid=GridInfo.from_frame(geobs[BEATGRID]).to_dict(),
                markers_before={desc: None for desc in MARKER_DESCS}, markers_after=marker_digests(geobs),
                cues=[cue.to_dict() for cue in written], model=MODEL.to_dict(),
                proposal={"features_source": "audio", "genre_cluster": "techno"}, backup_record=str(record),
                **(planned_extra or {}),
            )
            if outcome == WRITTEN:
                self.ledger.append(WRITTEN, origin=origin, run=run, ref=planned.id, file=None, verified="read_back",
                                   **(written_extra or {}))
            elif outcome == WRITE_FAILED:
                self.ledger.append(WRITE_FAILED, origin=origin, run=run, ref=planned.id, error="x", file_unchanged=True)
        return planned

    def restore(self, path: Path, planned: Event) -> None:
        """What zurueck does: the old (empty) cues back in the file and a restored event."""
        sf.set_markers(path, [])
        with self.lock():
            self.ledger.append(RESTORED, origin="cli", run="undo", ref=planned.id,
                               backup_record=planned.data["backup_record"], mode="strict", kept=[],
                               track={"path": str(path)})

    def no_proposal(self, path: Path, version: str = VERSION) -> None:
        digests = file_digests(path)
        with self.lock():
            self.ledger.append(NO_PROPOSAL, origin="musicautomate", run="np",
                               track=track_data(path, strict=digests.strict, tolerant=digests.tolerant,
                                                library_root=self.root),
                               model={"version": version, "created": None, "path": None, "decode": None},
                               proposal={"features_source": "audio", "genre_cluster": "techno"})

    @staticmethod
    def lock():
        return locks.write_lock(purpose="test")

    def status(self, *argv: object, serato: Callable[[], list[str]] = list) -> tuple[int, dict]:
        """Run "status" through the CLI with --ergebnis; (exit code, document)."""
        code = cli.main(["status", *map(str, argv), "--ergebnis", str(self.ergebnis)], serato_check=serato)
        return code, json.loads(self.ergebnis.read_text(encoding="utf-8"))

    def mp3s(self) -> list[Path]:
        return sorted(self.tmp_path.rglob("*.mp3"))


@pytest.fixture
def music(tmp_path, monkeypatch, serato_mp3) -> Music:
    root = tmp_path / "Music" / "Library"
    root.mkdir(parents=True)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    factory = tmp_path / "factory"
    (factory / "model").mkdir(parents=True)
    production = {"format": "autocue-production/1", "meta": {"created": "2026-11-16T02:00:00"}}
    (factory / "production.json").write_text(json.dumps(production), encoding="utf-8")
    monkeypatch.setattr(registry, "FACTORY_DIR", factory)
    return Music(tmp_path, serato_mp3)


def _by_name(document: dict) -> dict[str, dict]:
    return {Path(item["path"]).name: item for item in document["files"]}


# ----------------------------------------------------------------------------- states and provenance


def test_every_state_in_input_order(music):
    ready = music.track("Techno/bereit.mp3")
    waiting = music.track("Techno/ohne grid.mp3", beatgrid=None)
    cued = music.track("Techno/hand.mp3", [(3, ""), (7, "last 32")])
    samples = music.track("samples/probe.mp3")
    eigenbau = music.track("Eigen Bau/lied.mp3", [(4, "")])
    outside = music.make("Downloads/fremd.mp3", seconds=SECONDS)
    at_root = music.track("direkt.mp3")
    broken = music.root / "Techno" / "kaputt.mp3"
    broken.write_bytes(b"keine MP3-Daten" * 50)
    wav = music.root / "Techno" / "welle.wav"
    wav.write_bytes(b"RIFF")
    missing = music.root / "Techno" / "gibt es nicht.mp3"
    listing = music.tmp_path / "liste.txt"
    lines = ["# von MusicAutomate", json.dumps({"path": str(waiting), "exported_at": None, "source": "musicautomate"}),
             str(cued), str(samples), str(eigenbau), str(outside), str(at_root), str(broken), str(wav), str(missing),
             "", str(ready)]
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")

    code, document = music.status(ready, "--dateiliste", listing)
    assert code == 0 and document["reason"] == "ok" and document["exit"] == 0
    states = [(Path(item["path"]).name, item["state"]) for item in document["files"]]
    assert states == [
        ("bereit.mp3", "bereit"), ("ohne grid.mp3", "wartet_auf_serato"), ("hand.mp3", "hat_cues"),
        ("probe.mp3", "ausgeschlossen"), ("lied.mp3", "ausgeschlossen"), ("fremd.mp3", "ausserhalb"),
        ("direkt.mp3", "bereit"), ("kaputt.mp3", "fehler"), ("welle.wav", "kein_mp3"),
        ("gibt es nicht.mp3", "fehlt"), ("bereit.mp3", "bereit"),
    ]
    assert document["counts"] == {
        "fehlt": 1, "kein_mp3": 1, "ausserhalb": 1, "ausgeschlossen": 2, "fehler": 1, "schon_bearbeitet": 0,
        "wartet_auf_serato": 1, "hat_cues": 1, "bereit": 3,
    }
    assert list(document["counts"]) == list(status_cmd.STATES)
    first = document["files"][0]
    assert first == {"path": str(ready), "exists": True, "state": "bereit", "grid": True, "cues": 0,
                     "provenance": None, "tool": None, "message": "bereit für Cues"}
    items = _by_name(document)
    assert items["hand.mp3"]["cues"] == 2 and items["hand.mp3"]["provenance"] == "hand"
    assert items["hand.mp3"]["message"] == "hat schon 2 Cues"
    assert items["ohne grid.mp3"]["grid"] is False and items["ohne grid.mp3"]["message"].startswith("kein Beatgrid")
    assert items["lied.mp3"]["provenance"] == "hand" and items["lied.mp3"]["message"] == "Ordner „Eigen Bau“ wird nicht bearbeitet"
    assert items["fremd.mp3"]["grid"] is True  # read for the information, never written
    assert items["kaputt.mp3"]["message"].startswith("keine lesbare MP3-Datei")
    assert items["gibt es nicht.mp3"]["exists"] is False and items["gibt es nicht.mp3"]["grid"] is False
    assert items["welle.wav"]["exists"] is True and items["welle.wav"]["message"].startswith("keine MP3-Datei")


def test_a_folder_stands_for_its_mp3_files_and_the_text_hides_cued_tracks(music, capsys):
    music.track("Techno/b.mp3")
    music.track("Techno/A.mp3", [(3, "")])
    music.track("Techno/sub/c.mp3", beatgrid=None)
    (music.root / "Techno" / "notiz.txt").write_text("x", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["status", str(music.root / "Techno")], serato_check=list) == 0
    out = capsys.readouterr().out
    assert "[1/3] Techno/A.mp3" not in out  # has cues: only counted
    assert "[2/3] Techno/b.mp3: bereit für Cues\n" in out
    assert "[3/3] Techno/sub/c.mp3: kein Beatgrid – erst in Serato analysieren\n" in out
    assert "3 Dateien: 1 warten auf Serato, 1 mit Cues, 1 bereit für Cues\n" in out
    assert "Nicht einzeln aufgeführt: 1 mit Cues (jede Datei zeigen: --alle).\n" in out
    assert "Modell: werk-20261116 (Werksmodell), erstellt 16.11.2026\n" in out
    assert cli.main(["status", str(music.root / "Techno"), "--alle"], serato_check=list) == 0
    assert "[1/3] Techno/A.mp3: hat schon 1 Cue\n" in capsys.readouterr().out


def test_tool_object_and_provenance_of_tool_written_files(music):
    same, planned = music.tool_track("Techno/gleich.mp3")
    moved, _ = music.tool_track("Techno/geaendert.mp3")
    sf.set_markers(moved, _file_cues([(2, ""), (7, ""), (9, "last 32")]))  # the user moved one cue by a bar
    own, _ = music.tool_track("Techno/eigen.mp3")
    sf.set_markers(own, _file_cues([(3, ""), (5, "")]))  # every tool cue replaced by the user's
    code, document = music.status(same, moved, own)
    assert code == 0
    items = _by_name(document)
    written_event = next(e for e in music.ledger.events() if e.event == WRITTEN and e.ref == planned.id)
    assert items["gleich.mp3"]["state"] == "hat_cues" and items["gleich.mp3"]["provenance"] == "tool"
    assert items["gleich.mp3"]["tool"] == {
        "entry": planned.id, "run": RUN, "written_at": written_event.time, "model_version": VERSION,
        "end_rule": "never", "grid_source": "serato", "cues_written": 3, "status": "unveraendert", "label": False,
        "changes": NO_CHANGES, "origin": "cli", "reason": "unverändert",
    }
    assert items["gleich.mp3"]["message"] == "3 Cues von autocue – unverändert"
    changed = items["geaendert.mp3"]
    assert changed["provenance"] == "tool" and changed["state"] == "hat_cues"
    assert changed["tool"]["status"] == "korrigiert" and changed["tool"]["label"] is True
    assert changed["tool"]["changes"] == {**NO_CHANGES, "moved": 1}
    assert items["eigen.mp3"]["provenance"] == "hand" and items["eigen.mp3"]["tool"]["status"] == "eigene_cues"
    assert items["eigen.mp3"]["message"] == "2 Cues, eigene statt der von autocue"
    assert not [e for e in music.ledger.events() if e.event == OBSERVED]  # without --durchgang nothing is appended


def test_schon_bearbeitet_after_removal_undo_or_an_empty_proposal(music):
    removed, _ = music.tool_track("Techno/geloescht.mp3")
    sf.set_markers(removed, [])
    undone, planned = music.tool_track("Techno/zurueck.mp3")
    music.restore(undone, planned)
    empty = music.track("Techno/leer.mp3")
    music.no_proposal(empty)
    other_model = music.track("Techno/anderes modell.mp3", seconds=SECONDS + 1)  # other audio
    music.no_proposal(other_model, version="v-20270301-0310")
    code, document = music.status(removed, undone, empty, other_model)
    assert code == 0
    items = _by_name(document)
    assert items["geloescht.mp3"]["state"] == "schon_bearbeitet" and items["geloescht.mp3"]["provenance"] is None
    assert items["geloescht.mp3"]["tool"]["status"] == "entfernt"
    assert items["geloescht.mp3"]["message"] == "Auto-Cues von dir gelöscht – bekommt keine neuen"
    assert items["zurueck.mp3"]["state"] == "schon_bearbeitet" and items["zurueck.mp3"]["tool"]["status"] == "zurueckgenommen"
    assert items["leer.mp3"]["state"] == "schon_bearbeitet" and items["leer.mp3"]["tool"] is None
    assert items["leer.mp3"]["message"].startswith("das Modell hatte hier keine Vorschläge")
    assert items["anderes modell.mp3"]["state"] == "bereit"  # another model version may try again
    assert document["counts"]["schon_bearbeitet"] == 3


def test_a_moved_track_keeps_its_history_and_a_copy_does_not(music):
    """As vorschlag's NEVER TWICE: the entry of the same audio counts when its own file is gone."""
    old, planned = music.tool_track("Techno/alt.mp3")
    sf.set_markers(old, [])  # the user removed every tool cue ...
    new = music.root / "House" / "neu.mp3"
    new.parent.mkdir(parents=True, exist_ok=True)
    os.replace(old, new)  # ... and then moved the file
    original, _ = music.tool_track("Dance/da.mp3", seconds=SECONDS + 1)
    sf.set_markers(original, [])
    copy = music.root / "Dance" / "kopie.mp3"
    shutil.copyfile(original, copy)  # a copy while the original is still there
    hand = music.track("Techno/hand nach leer.mp3", [(3, "")], seconds=SECONDS + 2)
    music.no_proposal(hand)  # the model had nothing, then the user cued it by hand
    _, document = music.status(new, copy, hand)
    items = _by_name(document)
    assert items["neu.mp3"]["state"] == "schon_bearbeitet" and items["neu.mp3"]["tool"]["entry"] == planned.id
    assert items["neu.mp3"]["tool"]["status"] == "entfernt"
    assert items["kopie.mp3"]["state"] == "bereit" and items["kopie.mp3"]["tool"] is None
    assert items["hand nach leer.mp3"]["state"] == "hat_cues" and items["hand nach leer.mp3"]["provenance"] == "hand"


def test_replaced_audio_closes_the_entry_and_a_missing_file_keeps_it(music):
    replaced, _ = music.tool_track("Techno/ersetzt.mp3")
    sf.set_markers(replaced, [])
    sf.flip_audio_byte(replaced)  # MusicAutomate "Überschreiben": other audio, no cues
    gone, planned = music.tool_track("Techno/weg.mp3")
    gone.unlink()
    code, document = music.status(replaced, gone)
    items = _by_name(document)
    assert items["ersetzt.mp3"]["state"] == "bereit" and items["ersetzt.mp3"]["tool"]["status"] == "audio_ersetzt"
    assert items["weg.mp3"]["state"] == "fehlt" and items["weg.mp3"]["exists"] is False
    assert items["weg.mp3"]["tool"]["entry"] == planned.id and items["weg.mp3"]["tool"]["status"] == "fehlt"


def test_a_failed_write_is_no_tool_entry(music):
    path, _ = music.tool_track("Techno/fehlgeschlagen.mp3", cues=[], outcome=WRITE_FAILED)
    _, document = music.status(path)
    assert document["files"][0]["state"] == "bereit" and document["files"][0]["tool"] is None


def test_excluded_folders_agree_with_predict():
    names = ["samples", "Samples", "SAM_PLES", "sam-ples", "sam ples", "Eigenbau", "eigen bau", "Techno",
             "Hard Techno", "sample", "Eigenbauer", ""]
    assert status_cmd.EXCLUDED_FOLDERS == predict.EXCLUDED_FOLDERS
    assert [status_cmd.is_excluded_folder(name) for name in names] == [predict.is_excluded_folder(n) for n in names]


@pytest.mark.parametrize(("machine", "eigenbau"), [("STUDIOPC", "ausgeschlossen"), ("DJ-LAPTOP", "bereit")])
def test_the_owner_folder_is_excluded_only_on_the_owners_computer(music, monkeypatch, machine, eigenbau):
    """Paket A9 F2: "samples" everywhere, "Eigenbau" (any spelling) only on a computer of ALLOWED_MACHINES."""
    monkeypatch.setenv(MACHINE_ENV, machine)
    files = [music.track("Eigenbau/a.mp3"), music.track("eigen-bau/b.mp3"), music.track("samples/c.mp3"),
             music.track("Techno/d.mp3")]
    code, document = music.status(*files)
    assert code == 0 and document["host"] == machine
    assert [item["state"] for item in document["files"]] == [eigenbau, eigenbau, "ausgeschlossen", "bereit"]


# ----------------------------------------------------------------------------- envelope, model, Serato, runs


def test_envelope_model_serato_and_learning(music, state_dir):
    _, document = music.status()
    assert document["schema"] == "autocue-ma/1" and document["format"] == "autocue-status/1"
    assert document["host"] == "STUDIOPC" and document["state_dir"] == str(state_dir)
    assert document["model"] == {"available": True, "version": VERSION, "created": "2026-11-16T02:00:00", "warning": None}
    assert document["serato"] == {"running": False, "processes": [], "checked": True}
    assert document["learning"] == trainstate.IDLE  # no training run yet (contract Einrichtung 5)
    assert document["files"] == [] and document["runs"] == [] and "durchgang" not in document
    assert set(document["counts"].values()) == {0}

    _, document = music.status(serato=lambda: ["Serato DJ Pro.exe"])
    assert document["serato"] == {"running": True, "processes": ["Serato DJ Pro.exe"], "checked": True}

    def broken() -> list[str]:
        raise OSError("Toolhelp32 kaputt")

    _, document = music.status(serato=broken)
    assert document["serato"] == {"running": None, "processes": [], "checked": False,
                                  "error": "Toolhelp32 kaputt"}  # unknown: a caller treats it as running


def test_the_model_is_never_loaded_and_a_missing_one_is_reported(music, monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise AssertionError("status darf kein Modell laden")

    monkeypatch.setattr(predict, "load_production", refuse)
    monkeypatch.setattr(registry, "FACTORY_DIR", tmp_path / "kein modell")
    code, document = music.status(music.track("Techno/x.mp3"))
    assert code == 0 and document["files"][0]["state"] == "bereit"
    model = document["model"]
    assert model["available"] is False and model["version"] is None and model["created"] is None and model["warning"]


def test_runs_newest_five_with_written_and_undoable(music):
    runs = [f"2026112{n}-100000" for n in range(6)]  # written one after the other
    music.tool_track("Techno/lauf0.mp3", run=runs[0])
    music.tool_track("Techno/lauf1.mp3", run=runs[1], origin="musicautomate")
    music.tool_track("Techno/lauf2.mp3", run=runs[2])
    music.tool_track("Techno/gescheitert.mp3", run=runs[2], outcome=WRITE_FAILED)
    music.tool_track("Techno/lauf3.mp3", run=runs[3], origin="musicautomate")
    removed, _ = music.tool_track("Techno/geloescht.mp3", run=runs[3], origin="musicautomate")
    music.tool_track("Techno/lauf4.mp3", run=runs[4])
    music.tool_track("Techno/ohne sicherung.mp3", run=runs[4], backup=False)
    music.tool_track("Techno/lauf5.mp3", run=runs[5], origin="musicautomate")
    second, planned = music.tool_track("Techno/lauf5b.mp3", run=runs[5], origin="musicautomate")
    last_write = music.ledger.events()[-1].time
    music.tool_track("Demo/kopie.mp3", run="demo-run", origin="demo")
    music.restore(second, planned)  # an undo later does not make its run newer
    sf.set_markers(removed, [])
    _, document = music.status(removed)  # this run's classification of the removed track counts
    assert [run["run"] for run in document["runs"]] == [runs[5], runs[4], runs[3], runs[2], runs[1]]
    by_run = {run["run"]: run for run in document["runs"]}
    assert by_run[runs[5]] == {"run": runs[5], "finished_at": last_write, "origin": "musicautomate",
                               "written": 2, "undoable": 1}
    assert (by_run[runs[4]]["written"], by_run[runs[4]]["undoable"], by_run[runs[4]]["origin"]) == (2, 1, "cli")
    assert (by_run[runs[3]]["written"], by_run[runs[3]]["undoable"]) == (2, 1)
    assert (by_run[runs[2]]["written"], by_run[runs[2]]["undoable"]) == (1, 1)
    assert (by_run[runs[1]]["written"], by_run[runs[1]]["undoable"]) == (1, 1)
    times = [run["finished_at"] for run in document["runs"]]
    assert times == sorted(times, reverse=True)


# ----------------------------------------------------------------------------- --mit-ledger

ITEM_KEYS = ["path", "exists", "state", "grid", "cues", "provenance", "tool", "message"]  # without --mit-ledger


def _rows(document: dict) -> list[tuple]:
    """(file name, source, state) of every files item."""
    return [(Path(item["path"]).name, item.get("source"), item["state"]) for item in document["files"]]


def _events(err: str, kind: str) -> list[dict]:
    return [event for text in err.splitlines() if text.startswith('{"event":')
            if (event := json.loads(text))["event"] == kind]


def test_mit_ledger_adds_every_tool_track_after_the_listed_files(music, capsys):
    plain = music.track("Techno/d.mp3", seconds=SECONDS + 1)
    listed, listed_planned = music.tool_track("Techno/a.mp3")
    unlisted, unlisted_planned = music.tool_track("House/b.mp3")
    music.tool_track("Demo/kopie.mp3", run="demo-run", origin="demo")  # a demo copy is no tool track
    music.tool_track("Techno/fehlgeschlagen.mp3", cues=[], outcome=WRITE_FAILED)  # nor is a failed write
    other_spelling = music.root / "Techno" / ".." / "Techno" / "a.mp3"  # the same file as listed
    capsys.readouterr()
    code, document = music.status(plain, other_spelling, "--mit-ledger")
    captured = capsys.readouterr()
    assert code == 0 and document["reason"] == "ok"
    assert _rows(document) == [("d.mp3", "liste", "bereit"), ("a.mp3", "liste", "hat_cues"),
                               ("b.mp3", "ledger", "hat_cues")]  # a.mp3 is listed, so it is not added again
    added = document["files"][2]
    assert added["path"] == str(unlisted.resolve()) and added["exists"] is True and added["provenance"] == "tool"
    assert added["tool"]["entry"] == unlisted_planned.id and added["tool"]["status"] == "unveraendert"
    assert added["message"] == "3 Cues von autocue – unverändert"
    assert list(added) == [*ITEM_KEYS, "source"]
    assert document["files"][1]["tool"]["entry"] == listed_planned.id
    assert document["files"][1]["path"] == str(listed)  # the listed spelling, made absolute
    assert document["counts"]["hat_cues"] == 2 and document["counts"]["bereit"] == 1
    assert sum(document["counts"].values()) == 3
    progress = _events(captured.err, "progress")
    assert [(event["n"], event["total"]) for event in progress] == [(1, 3), (2, 3), (3, 3)]
    assert progress[2]["path"] == str(unlisted.resolve())
    assert [event["status"] for event in _events(captured.err, "track")] == ["bereit", "hat_cues", "hat_cues"]
    assert "3 Dateien (davon 1 aus dem Ledger): 2 mit Cues, 1 bereit für Cues\n" in captured.out


def test_without_mit_ledger_the_document_is_unchanged(music, capsys):
    runs = [f"2026112{n}-100000" for n in range(7)]
    tracks = [music.tool_track(f"Techno/lauf{n}.mp3", run=run)[0] for n, run in enumerate(runs)]
    plain = music.track("Techno/neu.mp3", seconds=SECONDS + 1)
    capsys.readouterr()
    code, document = music.status(plain, tracks[0])
    out = capsys.readouterr().out
    assert code == 0
    assert _rows(document) == [("neu.mp3", None, "bereit"), ("lauf0.mp3", None, "hat_cues")]  # only the listed files
    assert all(list(item) == ITEM_KEYS for item in document["files"])  # no "source"
    assert [run["run"] for run in document["runs"]] == runs[:1:-1]  # the newest 5
    assert "aus dem Ledger" not in out and "ältere" not in out

    # the option only adds: without its additions the document is the same
    _, with_ledger = music.status(plain, tracks[0], "--mit-ledger")
    assert [item["source"] for item in with_ledger["files"]] == ["liste"] * 2 + ["ledger"] * 6
    listed = [{key: value for key, value in item.items() if key != "source"} for item in with_ledger["files"][:2]]
    assert listed == document["files"]
    assert with_ledger["runs"][:5] == document["runs"] and len(with_ledger["runs"]) == 7
    assert list(with_ledger) == list(document)
    unchanged = ("time", "files", "runs", "counts")
    assert ({key: value for key, value in with_ledger.items() if key not in unchanged}
            == {key: value for key, value in document.items() if key not in unchanged})


def test_mit_ledger_lists_a_missing_tool_track_as_fehlt(music):
    gone, planned = music.tool_track("Techno/weg.mp3")
    gone.unlink()
    code, document = music.status("--mit-ledger")
    assert code == 0 and _rows(document) == [("weg.mp3", "ledger", "fehlt")]
    (item,) = document["files"]
    assert item["exists"] is False and item["message"] == "nicht gefunden" and item["provenance"] is None
    assert item["tool"]["entry"] == planned.id and item["tool"]["status"] == "fehlt"
    assert document["counts"]["fehlt"] == 1


def test_mit_ledger_with_durchgang_lists_a_moved_track_once_at_its_new_path(music, monkeypatch):
    old, planned = music.tool_track("Techno/alt.mp3")
    music.tool_track("House/anderer.mp3", seconds=SECONDS + 1)
    plain = music.track("Techno/neu da.mp3", seconds=SECONDS + 2)
    new = music.root / "Trance" / "verschoben.mp3"
    new.parent.mkdir(parents=True)
    os.replace(old, new)  # moved together with autocue's cues: the pass follows it
    _, document = music.status("--mit-ledger")  # without a pass only the path the ledger knows
    assert _rows(document) == [("alt.mp3", "ledger", "fehlt"), ("anderer.mp3", "ledger", "hat_cues")]

    state.scan_cache_path().unlink(missing_ok=True)  # count every tag scan from now on
    scanned = Counter()
    real_scan = scancache.scan_track

    def counting_scan(path, *rest):
        scanned[os.path.normcase(str(path))] += 1
        return real_scan(path, *rest)

    with monkeypatch.context() as patch:
        patch.setattr(scancache, "scan_track", counting_scan)
        patch.setattr(status_cmd.Lookup, "_classify", lambda *a: pytest.fail("Ergebnis des Durchgangs nicht genutzt"))
        code, document = music.status(plain, "--durchgang", "--mit-ledger")
        assert code == 0 and document["durchgang"]["moved"] == 1 and document["durchgang"]["tracks"] == 2
        assert _rows(document) == [("neu da.mp3", "liste", "bereit"), ("verschoben.mp3", "ledger", "hat_cues"),
                                   ("anderer.mp3", "ledger", "hat_cues")]
        moved = document["files"][1]
        assert moved["path"] == str(new.resolve()) and moved["provenance"] == "tool"
        assert moved["tool"]["entry"] == planned.id and moved["tool"]["status"] == "unveraendert"
        assert len(scanned) == 3 and set(scanned.values()) == {1}  # each file read once: the pass's scans are reused

        _, document = music.status(new, "--durchgang", "--mit-ledger")  # listed at the new path: not added again
        assert _rows(document) == [("verschoben.mp3", "liste", "hat_cues"), ("anderer.mp3", "ledger", "hat_cues")]
    _, document = music.status("--mit-ledger")  # the pass recorded the move: the ledger knows the new path
    assert _rows(document) == [("verschoben.mp3", "ledger", "hat_cues"), ("anderer.mp3", "ledger", "hat_cues")]


def test_mit_ledger_lists_every_run(music, capsys):
    runs = [f"2026112{n}-100000" for n in range(7)]
    for n, run in enumerate(runs):
        music.tool_track(f"Techno/lauf{n}.mp3", run=run, origin="musicautomate" if n % 2 else "cli")
    capsys.readouterr()
    _, document = music.status("--mit-ledger")
    out = capsys.readouterr().out
    assert [run["run"] for run in document["runs"]] == runs[::-1]  # every run, newest first
    assert all(set(run) == {"run", "finished_at", "origin", "written", "undoable"} for run in document["runs"])
    assert [(run["origin"], run["written"], run["undoable"]) for run in document["runs"][-2:]] == [
        ("musicautomate", 1, 1), ("cli", 1, 1)]
    assert "  … und 2 ältere Läufe\n" in out  # the text names the newest RUNS_SHOWN
    _, document = music.status()
    assert [run["run"] for run in document["runs"]] == runs[:1:-1]


def test_mit_ledger_alone_without_files_lists_the_ledger(music, capsys):
    capsys.readouterr()
    code, document = music.status("--mit-ledger")
    assert code == 0 and document["files"] == [] and document["runs"] == []
    assert "Keine Dateien angegeben, keine Tracks mit Auto-Cues im Ledger.\n" in capsys.readouterr().out
    first, _ = music.tool_track("Techno/eins.mp3")
    second, _ = music.tool_track("House/zwei.mp3", seconds=SECONDS + 1)
    sf.set_markers(second, [])  # the user removed every tool cue
    code, document = music.status("--mit-ledger")
    assert code == 0
    assert _rows(document) == [("eins.mp3", "ledger", "hat_cues"), ("zwei.mp3", "ledger", "schon_bearbeitet")]
    assert [item["path"] for item in document["files"]] == [str(first.resolve()), str(second.resolve())]
    assert document["counts"]["hat_cues"] == 1 and document["counts"]["schon_bearbeitet"] == 1
    assert len(document["runs"]) == 1 and document["runs"][0]["written"] == 2


def test_tracked_paths_newest_per_path_in_ledger_order(music):
    a, _ = music.tool_track("Techno/a.mp3", run="20261120-100000")
    b, _ = music.tool_track("House/b.mp3", run="20261120-100000")
    music.tool_track("Techno/fehlgeschlagen.mp3", cues=[], outcome=WRITE_FAILED)
    demo, _ = music.tool_track("Demo/kopie.mp3", run="demo-run", origin="demo")
    music.record_write(a, TOOL_CUES, run="20261121-100000")  # a written again later: its newest entry counts
    c, _ = music.tool_track("Trance/c.mp3", run="20261121-100000")
    ledger = Ledger()
    assert corrections.tracked_paths(ledger) == [str(b.resolve()), str(a.resolve()), str(c.resolve())]
    assert corrections.tracked_paths(ledger, include_demo=True) == [
        str(b.resolve()), str(demo.resolve()), str(a.resolve()), str(c.resolve())]
    assert status_cmd.ledger_paths(ledger, None) == corrections.tracked_paths(ledger)
    assert corrections.tracked_paths(Ledger(music.tmp_path / "leer" / "ledger.jsonl")) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only: takes A.MP3 for another spelling of a.mp3 (normcase)")
def test_mit_ledger_marks_dateiliste_entries_as_liste_and_json_prints_one_document(music, capsys):
    """As MusicAutomate calls it: its export list as --dateiliste, --mit-ledger, --json."""
    listed, listed_planned = music.tool_track("Techno/a.mp3")
    unlisted, _ = music.tool_track("House/b.mp3", seconds=SECONDS + 1)
    plain = music.track("Techno/neu.mp3", seconds=SECONDS + 2)
    listing = music.tmp_path / "liste.txt"
    other_case = listed.with_name("A.MP3")  # the same file in another spelling (normcase)
    lines = [json.dumps({"path": str(plain), "exported_at": "2026-11-22T03:04:25", "source": "musicautomate"}),
             json.dumps({"path": str(other_case), "exported_at": None, "source": "musicautomate"})]
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["status", "--dateiliste", str(listing), "--mit-ledger", "--json"], serato_check=list) == 0
    (line,) = capsys.readouterr().out.splitlines()
    document = json.loads(line)
    assert _rows(document) == [("neu.mp3", "liste", "bereit"), ("A.MP3", "liste", "hat_cues"),
                               ("b.mp3", "ledger", "hat_cues")]
    assert document["files"][1]["tool"]["entry"] == listed_planned.id
    assert document["files"][2]["path"] == str(unlisted.resolve())
    assert sum(document["counts"].values()) == 3


def test_mit_ledger_with_a_damaged_ledger_is_exit_6_with_a_complete_document(music):
    path = music.tool_track("Techno/a.mp3")[0]
    music.ledger.path.write_bytes(b"kaputt\n" + music.ledger.path.read_bytes())
    code, document = music.status(path, "--mit-ledger")
    assert code == 6 and document["reason"] == "ledger_fehler" and _complete(document)
    assert document["files"] == [] and document["runs"] == []


def _short_name(path: Path) -> Path | None:
    """The 8.3 spelling of an existing path, None when the volume makes no 8.3 names."""
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
    return Path(buffer.value) if buffer.value and Path(buffer.value).name != path.name else None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path spellings")
def test_mit_ledger_adds_no_listed_tool_track_again_in_another_spelling(music):
    """Fixed bug: the listed files were compared by normcase/abspath only, so a listed tool track in a
    junction or 8.3 spelling (which still gets its tool entry) came back as a second "ledger" row."""
    import _winapi

    long_name, planned = music.tool_track("Techno/ein sehr langer dateiname.mp3")
    gone, gone_planned = music.tool_track("Techno/weg.mp3", seconds=SECONDS + 1)
    gone.unlink()
    music.tool_track("House/b.mp3", seconds=SECONDS + 2)
    junction = music.tmp_path / "zur-bibliothek"
    _winapi.CreateJunction(str(music.root), str(junction))
    spellings = [junction / "Techno" / long_name.name]
    short = _short_name(long_name)
    if short is not None:
        spellings.append(short)
    for spelling in spellings:
        code, document = music.status(spelling, junction / "Techno" / gone.name, "--mit-ledger")
        assert code == 0
        assert _rows(document) == [(spelling.name, "liste", "hat_cues"), ("weg.mp3", "liste", "fehlt"),
                                   ("b.mp3", "ledger", "hat_cues")], spelling
        assert document["files"][0]["tool"]["entry"] == planned.id
        assert document["files"][1]["tool"]["entry"] == gone_planned.id
        assert sum(document["counts"].values()) == 3


def test_a_move_the_pass_did_not_record_leaves_no_tool_entry_at_the_old_path(music):
    """Fixed bug: while Serato ran (provisional pass: the move is not recorded) the old path of a moved
    tool track still had the entry (tool.status fehlt, or audio_ersetzt where a new file took the name)
    next to the row of the new path (unveraendert); after a saved pass the old path has none."""
    old, planned = music.tool_track("Techno/alt.mp3")
    renamed, renamed_planned = music.tool_track("House/name.mp3", seconds=SECONDS + 1)
    new = music.root / "Trance" / "neu.mp3"
    new.parent.mkdir(parents=True)
    os.replace(old, new)  # moved with autocue's cues
    os.replace(renamed, renamed.with_name("umbenannt.mp3"))
    music.track("House/name.mp3", seconds=SECONDS + 2)  # other audio, no cues, under the old name
    serato = lambda: ["Serato DJ Pro.exe"]  # noqa: E731

    def run() -> dict:
        code, document = music.status(old, renamed, "--durchgang", "--mit-ledger", serato=serato)
        assert code == 0 and document["durchgang"]["moved"] == 2
        return document

    provisional = run()
    assert provisional["durchgang"]["provisional"] is True
    assert not [event for event in music.ledger.events() if event.event == MOVED]  # nothing recorded
    assert _rows(provisional) == [("alt.mp3", "liste", "fehlt"), ("name.mp3", "liste", "bereit"),
                                  ("neu.mp3", "ledger", "hat_cues"), ("umbenannt.mp3", "ledger", "hat_cues")]
    assert [item["tool"] for item in provisional["files"][:2]] == [None, None]
    assert [item["tool"]["entry"] for item in provisional["files"][2:]] == [planned.id, renamed_planned.id]
    assert {item["tool"]["status"] for item in provisional["files"][2:]} == {"unveraendert"}
    assert provisional["runs"][0]["undoable"] == 2

    serato = list  # Serato closed: the pass records both moves, the answer stays the same
    saved = run()
    assert len([event for event in music.ledger.events() if event.event == MOVED]) == 2
    assert saved["files"] == provisional["files"] and saved["counts"] == provisional["counts"]
    assert saved["runs"] == provisional["runs"]


def test_runs_leave_demo_copies_out_also_with_mit_ledger(music):
    """Fixed bug: the contract's "runs" bullet named only the newest 5 runs and not that demo copies are
    left out; with --mit-ledger every write run is listed, a demo copy's never."""
    music.tool_track("Techno/a.mp3")
    music.tool_track("Demo/kopie.mp3", run="demo-run", origin="demo", seconds=SECONDS + 1)
    for flags in ((), ("--mit-ledger",)):
        _, document = music.status(*flags)
        assert [run["run"] for run in document["runs"]] == [RUN], flags
    contract = (PROJECT_ROOT / "docs" / "contract_autocue_ma.md").read_text(encoding="utf-8")
    (bullet,) = [text for text in contract.split("\n- ") if "`runs`:" in text]
    assert "--mit-ledger" in bullet and "demo" in bullet


def test_an_unknown_status_option_is_exit_2_without_a_document(music, capsys):
    """What an autocue older than --mit-ledger answers to it (contract: Compatibility); MusicAutomate
    then repeats its status without the option."""
    capsys.readouterr()
    code = cli.main(["status", "--gibt-es-nicht", "--json", "--ergebnis", str(music.ergebnis)], serato_check=list)
    captured = capsys.readouterr()
    assert code == 2 and not music.ergebnis.exists() and captured.out == ""
    assert "unbekannte Angaben: --gibt-es-nicht" in captured.err


# ----------------------------------------------------------------------------- --durchgang


def _observed(ledger: Ledger) -> list[Event]:
    return [event for event in ledger.events() if event.event == OBSERVED]


def test_durchgang_observes_every_tool_track_and_reports_new_corrections(music, capsys):
    listed, planned = music.tool_track("Techno/gelistet.mp3")
    other, other_planned = music.tool_track("House/nicht gelistet.mp3")
    code, document = music.status(listed, "--durchgang")
    assert code == 0
    run = document["durchgang"]
    assert run["tracks"] == 2 and run["by_status"]["unveraendert"] == 2 and run["labels"] == 0
    assert run["new_corrections"] == [] and run["saved"] is True and run["provisional"] is False
    assert {"tracks", "by_status", "labels", "new_corrections"} <= set(run)
    assert [e.ref for e in _observed(music.ledger)] == [planned.id, other_planned.id]  # every tool track, not only the listed
    assert document["files"][0]["tool"]["status"] == "unveraendert"
    assert "2 Tracks mit Auto-Cues geprüft: 2 unverändert, 0 von dir korrigiert.\n" in capsys.readouterr().out

    events = len(music.ledger.events())
    _, document = music.status(listed, "--durchgang")
    assert len(music.ledger.events()) == events and document["durchgang"]["new_corrections"] == []

    sf.set_markers(other, _file_cues([(2, ""), (7, ""), (9, "last 32")]))
    _, document = music.status("--durchgang")
    (new,) = document["durchgang"]["new_corrections"]
    assert new["path"] == str(other.resolve()) and new["status"] == "korrigiert" and new["previous"] == "unveraendert"
    assert new["changes"] == {**NO_CHANGES, "moved": 1} and new["label"] is True and new["detected_at"]
    assert document["durchgang"]["labels"] == 1 and document["durchgang"]["by_status"]["korrigiert"] == 1
    assert _observed(music.ledger)[-1].data["status"] == "korrigiert"
    _, document = music.status("--durchgang")
    assert document["durchgang"]["new_corrections"] == []


def test_durchgang_on_another_machine_answers_without_saving(music, monkeypatch, capsys):
    path, _ = music.tool_track("Techno/a.mp3")
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    before = music.ledger.path.read_bytes()
    capsys.readouterr()
    code, document = music.status(path, "--durchgang")
    assert code == 0 and document["reason"] == "ok" and document["host"] == "LAPTOP"
    assert document["durchgang"]["saved"] is False and "LAPTOP" in document["durchgang"]["warning"]
    assert document["durchgang"]["by_status"]["unveraendert"] == 1
    assert document["files"][0]["state"] == "hat_cues"
    assert music.ledger.path.read_bytes() == before
    assert "Hinweis: Dieser Rechner (LAPTOP) trägt nichts ins Ledger ein" in capsys.readouterr().err


def test_durchgang_with_a_busy_write_lock_answers_without_saving(music):
    path, _ = music.tool_track("Techno/a.mp3")
    before = music.ledger.path.read_bytes()
    child = subprocess.Popen([sys.executable, "-c", LOCK_CHILD], cwd=PROJECT_ROOT, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "gesperrt"
        code, document = music.status(path, "--durchgang")
    finally:
        child.kill()
        child.wait(timeout=30)
        child.stdout.close()
    assert code == 0 and document["durchgang"]["saved"] is False
    assert "kindprozess" in document["durchgang"]["warning"]
    assert music.ledger.path.read_bytes() == before


def test_durchgang_is_provisional_while_serato_runs(music):
    path, _ = music.tool_track("Techno/a.mp3")
    _, document = music.status(path, "--durchgang", serato=lambda: ["Serato DJ Pro.exe"])
    assert document["durchgang"]["provisional"] is True and document["durchgang"]["serato_running"] is True
    (observed,) = _observed(music.ledger)
    assert observed.data["provisional"] is True

    def unknown() -> list[str]:
        raise OSError("weder Toolhelp32 noch tasklist")

    _, document = music.status(path, "--durchgang", serato=unknown)
    assert document["durchgang"]["provisional"] is True  # unknown counts as running


def test_status_only_reads_music_files(music):
    a, _ = music.tool_track("Techno/a.mp3")
    b, _ = music.tool_track("House/b.mp3")
    sf.set_markers(b, [])
    music.track("Techno/hand.mp3", [(3, "")])
    music.track("Techno/neu.mp3")
    music.make("Downloads/fremd.mp3", seconds=SECONDS)
    snapshot = sf.snapshot(music.mp3s())
    assert music.status(*music.mp3s())[0] == 0
    assert music.status(*music.mp3s(), "--durchgang")[0] == 0
    assert sf.snapshot(music.mp3s()) == snapshot


def test_a_warm_status_scans_no_file_again(music, monkeypatch):
    paths_ = [music.track(f"Techno/{n}.mp3") for n in range(3)]
    tool, _ = music.tool_track("Techno/tool.mp3")
    assert music.status(*paths_, tool)[0] == 0
    assert state.scan_cache_path().is_file()
    monkeypatch.setattr(scancache, "scan_track", lambda *a: pytest.fail("scan_track ohne Not aufgerufen"))
    code, document = music.status(*paths_, tool)
    assert code == 0 and [item["state"] for item in document["files"]] == ["bereit"] * 3 + ["hat_cues"]


# ----------------------------------------------------------------------------- machine interface


def test_json_prints_one_document_and_progress_goes_to_stderr(music, capsys):
    path = music.track("Techno/x.mp3")
    capsys.readouterr()
    assert cli.main(["status", str(path), "--json"], serato_check=list) == 0
    captured = capsys.readouterr()
    (line,) = captured.out.splitlines()
    document = json.loads(line)
    assert document["format"] == "autocue-status/1" and document["files"][0]["state"] == "bereit"
    events = [json.loads(text) for text in captured.err.splitlines() if text.startswith('{"event":')]
    assert events == [{"event": "progress", "n": 1, "total": 1, "path": str(path)},
                      {"event": "track", "path": str(path), "status": "bereit"}]


def test_progress_lines_also_with_ergebnis_only(music, capsys):
    path = music.track("Techno/x.mp3")
    capsys.readouterr()
    music.status(path)
    err = capsys.readouterr().err
    assert '{"event": "track"' in err or '{"event":"track"' in err


def test_backfilled_entries_show_the_time_of_the_write_not_of_the_import(music):
    """Fixed bug: tool.written_at and runs.finished_at of ledger-import entries were the import time."""
    created = "2026-11-21T10:18:03.123456+00:00"  # record.created of the write; the import ran hours later
    path = music.track("Techno/alt.mp3", TOOL_CUES)
    music.record_write(path, TOOL_CUES, origin="backfill", planned_extra={"backfill": {"created": created}},
                       written_extra={"written_at": created})
    newer, _ = music.tool_track("Techno/neu.mp3", run="20261122-101500")
    code, document = music.status(path, newer)
    old, new = (item["tool"] for item in document["files"])
    assert code == 0 and old["written_at"] == created and new["written_at"] != created
    runs = {run["run"]: run for run in document["runs"]}
    assert runs[RUN]["finished_at"] == created and runs[RUN]["origin"] == "backfill"
    assert [run["run"] for run in document["runs"]] == ["20261122-101500", RUN]  # newest first by write time


def _complete(document: dict) -> bool:
    """The fields every status document carries, also after an early end (contract: model and serato)."""
    return (
        {"host", "state_dir", "model", "serato", "counts", "runs", "learning"} <= document.keys()
        and {"available", "version", "created", "warning"} <= document["model"].keys()
        and {"running", "processes"} <= document["serato"].keys()
        and set(document["counts"]) == set(status_cmd.STATES) and isinstance(document["runs"], list)
        and document["learning"] == trainstate.IDLE
    )


def test_every_document_has_model_serato_counts_runs_and_learning(music):
    """Fixed bug: usage errors, Ctrl+C in the Serato check and a damaged ledger left fields out."""
    code, document = music.status("--dateiliste", music.tmp_path / "fehlt.txt")
    assert code == 2 and document["reason"] == "aufruffehler" and _complete(document)
    assert document["model"]["available"] and document["serato"]["checked"] is True

    def interrupted() -> list[str]:
        raise KeyboardInterrupt

    path = music.tool_track("Techno/a.mp3")[0]
    code, document = music.status(path, serato=interrupted)
    assert code == 1 and document["reason"] == "abgebrochen" and _complete(document)
    assert document["model"]["available"] and document["serato"]["running"] is None
    music.ledger.path.write_bytes(b"kaputt\n" + music.ledger.path.read_bytes())
    code, document = music.status(path, "--durchgang")
    assert code == 6 and document["reason"] == "ledger_fehler" and _complete(document)
    assert document["counts"] == {state_name: 0 for state_name in status_cmd.STATES} and document["runs"] == []


def test_a_damaged_ledger_is_exit_6_with_a_document(music):
    path = music.tool_track("Techno/a.mp3")[0]
    raw = music.ledger.path.read_bytes()
    music.ledger.path.write_bytes(b"kaputt\n" + raw)
    code, document = music.status(path)
    assert code == 6 and document["reason"] == "ledger_fehler" and document["exit"] == 6


def test_an_unreadable_file_list_is_a_usage_error(music):
    code, document = music.status("--dateiliste", music.tmp_path / "fehlt.txt")
    assert code == 2 and document["reason"] == "aufruffehler" and "nicht gefunden" in document["message"]


def test_no_torch_sklearn_or_librosa(music, tmp_path):
    """Importing and running the status command loads none of them (the CLI itself loads librosa via predict)."""
    path, _ = music.tool_track("Techno/a.mp3")
    child = (
        "import argparse, json, sys\n"
        "from pathlib import Path\n"
        "from autocue.commands import status\n"
        "args = argparse.Namespace(pfad=[Path(sys.argv[1])], dateiliste=None, durchgang=True, alle=False,\n"
        "                          json=False, ergebnis=Path(sys.argv[2]))\n"
        "code = status.run(args, lambda: [])\n"
        "heavy = sorted(m for m in sys.modules if m.split('.')[0] in ('torch', 'sklearn', 'librosa', 'lightgbm'))\n"
        "models = sorted(m for m in sys.modules if m.startswith(('autocue.models', 'autocue.ensemble', 'autocue.predict')))\n"
        "print('ERGEBNIS:' + json.dumps({'code': code, 'heavy': heavy, 'models': models}))\n"
    )
    env = {**os.environ, "AUTOCUE_LIBRARY": str(music.root), "PYTHONIOENCODING": "utf-8"}
    out = tmp_path / "kind.json"
    done = subprocess.run([sys.executable, "-c", child, str(path), str(out)], cwd=PROJECT_ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    line = next(text for text in done.stdout.splitlines() if text.startswith("ERGEBNIS:"))
    report = json.loads(line.removeprefix("ERGEBNIS:"))
    assert report == {"code": 0, "heavy": [], "models": []}, done.stderr
    document = json.loads(out.read_text(encoding="utf-8"))
    assert document["files"][0]["provenance"] == "tool" and document["durchgang"]["tracks"] == 1

    # fixed bug: through the CLI, status loaded librosa and scipy (cli imported predict and evaluate)
    via_cli = (
        "import sys\n"
        "from autocue import cli\n"
        "code = cli.main(['status', sys.argv[1], '--durchgang'], serato_check=lambda: [])\n"
        "heavy = ('torch', 'sklearn', 'librosa', 'scipy', 'lightgbm', 'autocue.predict', 'autocue.evaluate')\n"
        "print('HEAVY:' + ','.join(sorted(m for m in heavy if m in sys.modules)) + ':' + str(code))\n"
    )
    done = subprocess.run([sys.executable, "-c", via_cli, str(path)], cwd=PROJECT_ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert "HEAVY::0" in done.stdout, done.stdout + done.stderr


# ----------------------------------------------------------------------------- the real library (read only)


@pytest.mark.library
def test_real_library_files_are_only_read(library_root, library_mp3s, tmp_path):
    files = library_mp3s[:: max(1, len(library_mp3s) // 40)][:40]
    before = {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in files}
    out = tmp_path / "ergebnis.json"
    assert cli.main(["status", *map(str, files), "--ergebnis", str(out)], serato_check=list) == 0
    document = json.loads(out.read_text(encoding="utf-8"))
    assert len(document["files"]) == len(files)
    assert {item["state"] for item in document["files"]} <= set(status_cmd.STATES)
    assert all(item["tool"] is None for item in document["files"])  # the test's ledger is empty
    assert {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in files} == before
