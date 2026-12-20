"""Tests of autocue durchgang (autocue/commands/durchgang.py): the processing pass as its own command.

A small library of tagged MP3 copies under tmp_path/Music/Library (paths.LIBRARY_ROOT points
there, built with tests/serato_fixtures.py) and a ledger in the test's own state folder;
nothing touches the real library.
"""

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

import serato_fixtures as sf
from autocue import cli, corrections, locks, paths
from autocue.audio_identity import file_digests
from autocue.commands import durchgang
from autocue.ledger import (
    MARKER_DESCS,
    OBSERVED,
    PLANNED,
    RESTORED,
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

MODEL = ModelRef("werk-20261116", "2026-11-16T02:00:00", "C:/autocue/models/production", {"end_rule": "never"})
SECONDS = 20  # 12 bars of the 150 bpm test grid
TOOL_CUES = [(2, ""), (6, ""), (9, "last 32")]  # (bar, name) autocue "wrote", slots 0..2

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
    """tmp_path/Music/Library with tool-written copies and the ledger of the test's state folder."""

    def __init__(self, tmp_path: Path, make: Callable[..., Path]) -> None:
        self.tmp_path = tmp_path
        self.root = tmp_path / "Music" / "Library"
        self.make = make
        self.ledger = Ledger()
        self.ergebnis = tmp_path / "ergebnis.json"

    def tool_track(self, rel: str, cues: list[tuple[int, str]] = TOOL_CUES, *, origin: str = "cli",
                   under: str = "Music/Library", seconds: float = SECONDS) -> tuple[Path, Event]:
        path = self.make(f"{under}/{rel}", seconds=seconds, cues=_file_cues(cues))
        geobs, digests = read_geobs(path), file_digests(path)
        written = [LedgerCue(slot, sf.bar_ms(bar), name, bytes(sf.DEFAULT_CUE_COLORS[slot]).hex(), cue_class(name),
                             bar=bar, score=0.9) for slot, (bar, name) in enumerate(cues)]
        with locks.write_lock(purpose="test"):
            planned = self.ledger.append(
                PLANNED, origin=origin, run="20261121-111714",
                track=track_data(path, strict=digests.strict, tolerant=digests.tolerant, library_root=self.root),
                grid=GridInfo.from_frame(geobs[BEATGRID]).to_dict(),
                markers_before={desc: None for desc in MARKER_DESCS}, markers_after=marker_digests(geobs),
                cues=[cue.to_dict() for cue in written], model=MODEL.to_dict(),
                proposal={"features_source": "audio", "genre_cluster": "techno"},
                backup_record=str(self.tmp_path / "backups" / f"{path.stem}.json"),
            )
            self.ledger.append(WRITTEN, origin=origin, run="20261121-111714", ref=planned.id, file=None,
                               verified="read_back")
        return path, planned

    def run(self, *argv: str, serato: Callable[[], list[str]] = list) -> tuple[int, dict]:
        code = cli.main(["durchgang", *argv, "--ergebnis", str(self.ergebnis)], serato_check=serato)
        return code, json.loads(self.ergebnis.read_text(encoding="utf-8"))

    def observed(self) -> list[Event]:
        return [event for event in self.ledger.events() if event.event == OBSERVED]

    def mp3s(self) -> list[Path]:
        return sorted(self.tmp_path.rglob("*.mp3"))


@pytest.fixture
def music(tmp_path, monkeypatch, serato_mp3) -> Music:
    root = tmp_path / "Music" / "Library"
    root.mkdir(parents=True)
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    return Music(tmp_path, serato_mp3)


def test_json_document_keys_and_counts(music, state_dir):
    a, planned_a = music.tool_track("Techno/A.mp3")
    b, _ = music.tool_track("House/B.mp3", seconds=SECONDS + 1)
    sf.set_markers(b, _file_cues([(2, ""), (7, ""), (9, "last 32")]))  # the user moved one cue by a bar
    code, document = music.run()
    assert code == 0 and document["reason"] == "ok" and document["exit"] == 0
    assert document["schema"] == "autocue-ma/1" and document["format"] == "autocue-durchgang/1"
    assert document["host"] == "STUDIOPC" and document["state_dir"] == str(state_dir)
    assert document["serato"] == {"running": False, "processes": [], "checked": True}
    assert (document["serato_running"], document["provisional"], document["saved"]) == (False, False, True)
    assert document["counts"] == {"unveraendert": 1, "korrigiert": 1, "eigene_cues": 0, "entfernt": 0,
                                  "zurueckgenommen": 0, "grid_geaendert": 0, "audio_ersetzt": 0, "fehlt": 0,
                                  "nicht_lesbar": 0}
    assert document["labels"] == {"korrigiert": 1, "eigene_cues": 0}
    assert document["moved"] == 0 and document["moved_files"] == [] and document["ambiguous"] == []
    ledger = document["ledger"]
    assert ledger == {"path": str(state_dir / "ledger" / "ledger.jsonl"), "events": 6, "torn_last_line": False}
    first, second = document["tracks"]
    assert first["path"] == str(a.resolve()) and first["ref"] == planned_a.id and first["status"] == "unveraendert"
    assert set(first) == {"path", "ref", "written", "model", "origin", "status", "label", "grid_changed", "reason",
                          "changes"}
    assert first["model"] == "werk-20261116" and first["changes"] == [] and first["label"] is False
    assert second["status"] == "korrigiert" and second["label"] is True
    assert second["changes"] == [{"kind": "moved", "slot_before": 1, "slot_after": 1, "bar_before": 6, "bar_after": 7,
                                  "ms_before": sf.bar_ms(6), "ms_after": sf.bar_ms(7), "cls_before": "none",
                                  "cls_after": "none"}]
    (new,) = document["new_corrections"]  # a fresh write counts as unveraendert before its first observation
    assert new["path"] == str(b.resolve()) and new["status"] == "korrigiert" and new["previous"] is None
    assert new["changes"] == {"moved": 1, "added": 0, "deleted": 0, "renamed": 0, "nudged": 0}


def test_german_summary_lines(music, capsys):
    music.tool_track("Techno/A.mp3")
    b, _ = music.tool_track("House/B.mp3", seconds=SECONDS + 1)
    c, planned_c = music.tool_track("Dance/C.mp3", seconds=SECONDS + 2)
    sf.set_markers(b, [])
    sf.set_markers(c, [])
    with locks.write_lock(purpose="test"):
        music.ledger.append(RESTORED, origin="cli", run="undo", ref=planned_c.id, backup_record="x.json",
                            mode="strict", kept=[], track={"path": str(c)})
    capsys.readouterr()
    assert music.run()[0] == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Auto-Cue-Durchgang ")
    assert lines[1:] == [
        "3 Tracks mit Auto-Cues geprüft: 1 unverändert, 0 von dir korrigiert.",
        "  1 mit allen Auto-Cues von dir gelöscht (bekommen keine neuen)",
        "  1 zurückgenommen (bekommen keine neuen)",
        "Neu seit dem letzten Durchgang:",
        "  B.mp3: alle Cues gelöscht",
        "  C.mp3: Cues von autocue zurückgenommen",
    ]
    assert music.run()[0] == 0
    assert capsys.readouterr().out.splitlines()[1:] == lines[1:4]  # nothing new the second time


def test_summary_without_tool_tracks(music, capsys):
    assert music.run()[0] == 0
    assert capsys.readouterr().out.splitlines()[1:] == ["Noch keine Tracks mit Auto-Cues – nichts zu prüfen."]


def test_an_observed_event_only_on_a_change(music):
    a, planned = music.tool_track("Techno/A.mp3")
    music.run()
    (observed,) = music.observed()
    assert observed.ref == planned.id and observed.origin == "durchgang" and observed.data["status"] == "unveraendert"
    before = music.ledger.path.read_bytes()
    code, document = music.run()
    assert code == 0 and music.ledger.path.read_bytes() == before and document["new_corrections"] == []
    sf.set_markers(a, _file_cues([(2, ""), (6, "")]))  # one cue deleted
    _, document = music.run()
    assert [e.data["status"] for e in music.observed()] == ["unveraendert", "korrigiert"]
    assert document["new_corrections"][0]["previous"] == "unveraendert"
    assert document["new_corrections"][0]["changes"]["deleted"] == 1
    mirror = music.ledger.mirror
    assert mirror is not None and mirror.read_bytes() == music.ledger.path.read_bytes()  # mirrored after appending


def test_provisional_while_serato_runs(music, capsys):
    music.tool_track("Techno/A.mp3")
    capsys.readouterr()
    code, document = music.run(serato=lambda: ["Serato DJ Pro.exe"])
    assert code == 0 and document["provisional"] is True and document["serato_running"] is True
    assert document["serato"] == {"running": True, "processes": ["Serato DJ Pro.exe"], "checked": True}
    assert music.observed()[0].data["provisional"] is True
    assert durchgang.PROVISIONAL_TEXT in capsys.readouterr().out
    _, document = music.run()  # Serato closed: the final observation replaces the provisional one
    assert document["provisional"] is False and [e.data["provisional"] for e in music.observed()] == [True, False]


def test_exit_5_while_another_process_holds_the_write_lock(music, monkeypatch):
    music.tool_track("Techno/A.mp3")  # never observed: the pass has to append
    monkeypatch.setattr(corrections, "LOCK_TIMEOUT_S", 0.3)
    before = music.ledger.path.read_bytes()
    child = subprocess.Popen([sys.executable, "-c", LOCK_CHILD], cwd=PROJECT_ROOT, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "gesperrt"
        code, document = music.run()
    finally:
        child.kill()
        child.wait(timeout=30)
        child.stdout.close()
    assert code == 5 and document["reason"] == "sperre_belegt" and "kindprozess" in document["message"]
    assert music.ledger.path.read_bytes() == before


def test_another_machine_needs_ohne_speichern(music, monkeypatch, capsys):
    music.tool_track("Techno/A.mp3")
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    before = music.ledger.path.read_bytes()
    code, document = music.run()
    assert code == 7 and document["reason"] == "maschine_nicht_freigegeben"
    assert "--ohne-speichern" in document["message"] and document["tracks"] == []
    capsys.readouterr()
    code, document = music.run("--ohne-speichern")
    assert code == 0 and document["saved"] is False and document["counts"]["unveraendert"] == 1
    assert "Nichts im Ledger vermerkt (--ohne-speichern)." in capsys.readouterr().out
    assert music.ledger.path.read_bytes() == before


def test_demo_copies_only_with_mit_demo(music):
    music.tool_track("Techno/A.mp3")
    music.tool_track("vergleich/A.mp3", origin="demo", under="demo")
    _, document = music.run("--ohne-speichern")
    assert len(document["tracks"]) == 1
    _, document = music.run("--ohne-speichern", "--mit-demo")
    assert [track["origin"] for track in document["tracks"]] == ["cli", "demo"]


def test_music_files_are_only_read(music):
    music.tool_track("Techno/A.mp3")
    b, _ = music.tool_track("House/B.mp3", seconds=SECONDS + 1)
    gone, _ = music.tool_track("Dance/C.mp3", seconds=SECONDS + 2)
    gone.unlink()
    sf.set_markers(b, _file_cues([(3, "")]))
    music.make("Music/Library/Techno/hand.mp3", seconds=SECONDS + 3, cues=_file_cues([(4, "")]))
    snapshot = sf.snapshot(music.mp3s())
    for _ in range(2):
        assert music.run()[0] == 0
    assert sf.snapshot(music.mp3s()) == snapshot


def test_a_damaged_ledger_is_exit_6(music):
    music.tool_track("Techno/A.mp3")
    music.ledger.path.write_bytes(b"kaputt\n" + music.ledger.path.read_bytes())
    code, document = music.run()
    assert code == 6 and document["reason"] == "ledger_fehler"


def test_json_prints_one_document(music, capsys):
    music.tool_track("Techno/A.mp3")
    capsys.readouterr()
    assert cli.main(["durchgang", "--json"], serato_check=list) == 0
    captured = capsys.readouterr()
    (line,) = captured.out.splitlines()
    document = json.loads(line)
    assert document["format"] == "autocue-durchgang/1" and len(document["tracks"]) == 1
    events = [json.loads(text) for text in captured.err.splitlines() if text.startswith('{"event":')]
    assert [event["status"] for event in events] == ["unveraendert"]
