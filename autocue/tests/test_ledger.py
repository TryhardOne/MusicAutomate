"""Tests of autocue.ledger: format, appends under the lock, torn lines, write entries, moves, journal, mirror.

Every ledger lies in the test's state folder or under tmp_path; tagged MP3s are copies
built by the conftest fixture serato_mp3. Real writes go through today's tagwrite.apply_write
into those copies only.
"""

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import serato_fixtures as sf
from autocue import ledger as ledger_module
from autocue import locks, state, tagwrite
from autocue.audio_identity import file_digests
from autocue.decode import DecodeParams
from autocue.grid import Grid
from autocue.ledger import (
    ENTRY_FAILED,
    ENTRY_PENDING,
    ENTRY_WRITTEN,
    EVENTS,
    MARKER_DESCS,
    MODEL_SWITCHED,
    MOVED,
    NO_PROPOSAL,
    NOTE,
    OBSERVED,
    PLANNED,
    RESTORED,
    TORN_NOTE,
    WRITE_FAILED,
    WRITTEN,
    Event,
    GridInfo,
    Ledger,
    LedgerCorrupt,
    LedgerCue,
    LedgerError,
    LedgerJournal,
    ModelRef,
    WriteJournal,
    cue_fingerprint,
    marker_digests,
    model_ref,
    plan_moves,
    track_data,
)
from autocue.library import track_id
from autocue.paths import PROJECT_ROOT
from autocue.serato_tags import MARKERS2, BeatGrid, Markers2Layout, parse_beatgrid, parse_markers2, read_geobs
from autocue.serato_tags import serialize_beatgrid, serialize_markers2
from autocue.state import MACHINE_ENV, MachineNotAllowed

SECONDS = 20  # 12 bars of the 150 bpm test grid
MODEL = ModelRef("werk-20261116", "2026-11-16T02:00:00", "C:/autocue/models/production",
                 {"t_cue": 0.45, "min_gap": 2, "end_rule": "never"})
DIGEST_A = (1000, "a" * 64)
DIGEST_B = (2000, "b" * 64)

# A child process appending argv[1] notes, each under its own short write lock.
CHILD = """
import sys
from autocue import locks, state
from autocue.ledger import Ledger
ledger = Ledger()
for i in range(int(sys.argv[1])):
    with locks.FileLock(state.locks_dir() / locks.WRITE_LOCK, purpose="kind", timeout_s=60, poll_s=0.002):
        ledger.append("note", origin=sys.argv[2], note=f"{sys.argv[2]}-{i}", filler="x" * 3000)
"""


@pytest.fixture
def lock():
    with locks.write_lock(purpose="test") as held:
        yield held


@pytest.fixture
def ledger(tmp_path, lock) -> Ledger:
    """A ledger under tmp_path, with the write lock held."""
    return Ledger(tmp_path / "ledger.jsonl")


def _planned(ledger: Ledger, path: str | Path, *, origin: str = "cli", tolerant=DIGEST_A, record: str | None = None,
             **extra) -> Event:
    """A minimal planned event for path (no file needed)."""
    return ledger.append(
        PLANNED, origin=origin, run="r1",
        track=track_data(path, strict=(tolerant[0] + 128, "c" * 64), tolerant=tolerant),
        grid=GridInfo.from_frame(sf.GRID_RAW).to_dict(),
        markers_before={desc: None for desc in MARKER_DESCS},
        markers_after={desc: "d" * 64 for desc in MARKER_DESCS},
        cues=[LedgerCue(0, 4850, "", "cc0000", "none", bar=3, score=0.9).to_dict()],
        model=MODEL.to_dict(), proposal={"features_source": "cache", "genre_cluster": "techno"},
        backup_record=record or str(Path(path).with_suffix(".json")), **extra,
    )


def _lines(path: Path) -> list[bytes]:
    return path.read_bytes().split(b"\n")


# ----------------------------------------------------------------------------- format and round trip


def test_default_ledger_and_mirror_lie_in_the_state_folder(state_dir):
    ledger = Ledger()
    assert ledger.path == state_dir / "ledger" / "ledger.jsonl"
    assert ledger.mirror == state_dir / "ledger_mirror" / "STUDIOPC.jsonl"
    assert ledger.events() == [] and not ledger.torn_last_line and not ledger.path.exists()


def test_round_trip_of_every_event_type(lock, state_dir):
    ledger = Ledger()
    first = _planned(ledger, "C:/Musik/Ä.mp3")
    second = _planned(ledger, "C:/Musik/B.mp3")
    appended = [
        first,
        second,
        ledger.append(WRITTEN, origin="cli", run="r1", ref=first.id, file={"size": 1, "mtime_ns": 2},
                      verified="read_back"),
        ledger.append(WRITE_FAILED, origin="cli", run="r1", ref=second.id, error="SeratoStartedError: läuft",
                      file_unchanged=True),
        ledger.append(OBSERVED, origin="musicautomate", ref=first.id, status="unveraendert", label=False,
                      fingerprint=cue_fingerprint([(4850, "")])),
        ledger.append(MOVED, origin="musicautomate", ref=first.id, from_path="C:/Musik/Ä.mp3",
                      to_path="C:/Musik/C.mp3"),
        ledger.append(RESTORED, origin="cli", ref=first.id, backup_record="C:/b/r.json", mode="strict", kept=[]),
        ledger.append(NO_PROPOSAL, origin="cli", track={"path": "C:/Musik/D.mp3"}, model=MODEL.to_dict()),
        ledger.append(MODEL_SWITCHED, origin="lernen", from_version="werk-20261116", to_version="20261201-1"),
        ledger.append(NOTE, origin="cli", note="Grüße"),
    ]
    assert {event.event for event in appended} == set(EVENTS)
    assert [event.seq for event in appended] == list(range(1, len(appended) + 1))
    assert len({event.id for event in appended}) == len(appended)
    assert Ledger(ledger.path).events() == appended == ledger.events()
    lines = _lines(ledger.path)
    assert lines[-1] == b"" and len(lines) == len(appended) + 1
    for raw, event in zip(lines, appended):
        obj = json.loads(raw)
        assert list(obj)[:9] == ["v", "seq", "event", "id", "time", "host", "origin", "run", "ref"]
        assert obj["v"] == 1 and obj["host"] == "STUDIOPC" and len(obj["id"]) == 32
        assert datetime.fromisoformat(obj["time"]).utcoffset().total_seconds() == 0
        assert Event.from_dict(obj) == event
    assert "Grüße".encode() in lines[-2]  # UTF-8, not escaped


def test_appended_data_reads_back_as_json(ledger):
    event = ledger.append(NOTE, origin="cli", note="x", where=Path("C:/a/b.mp3"), pair=(1, 2),
                          cue=LedgerCue(1, 2, "", "cc0000", "none"))
    assert event.data == {"note": "x", "where": str(Path("C:/a/b.mp3")), "pair": [1, 2],
                          "cue": LedgerCue(1, 2, "", "cc0000", "none").to_dict()}
    assert Ledger(ledger.path).events() == [event]


def test_seq_is_monotonic_across_two_processes_appending_under_the_lock(state_dir):
    n = 40
    children = [
        subprocess.Popen([sys.executable, "-c", CHILD, str(n), name], cwd=PROJECT_ROOT, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
        for name in ("eins", "zwei")
    ]
    outputs = [child.communicate(timeout=120)[0] for child in children]
    assert [child.returncode for child in children] == [0, 0], outputs
    ledger = Ledger()
    events = ledger.events()
    assert not ledger.torn_last_line
    assert [event.seq for event in events] == list(range(1, 2 * n + 1))
    for name in ("eins", "zwei"):
        assert [e.data["note"] for e in events if e.origin == name] == [f"{name}-{i}" for i in range(n)]
    lines = _lines(ledger.path)
    assert len(lines) == 2 * n + 1 and lines[-1] == b""
    assert all(json.loads(line)["filler"] == "x" * 3000 for line in lines[:-1])  # no line torn or interleaved


def test_a_reader_sees_later_appends_and_notices_a_replaced_file(ledger, tmp_path):
    reader = Ledger(ledger.path)
    a = ledger.append(NOTE, origin="cli", note="a")
    assert reader.events() == [a]
    b = ledger.append(NOTE, origin="cli", note="b")
    assert reader.events() == [a, b]
    other = Ledger(tmp_path / "anderes.jsonl")
    replacement = [other.append(NOTE, origin="cli", note=f"neu {i}") for i in range(3)]
    os.replace(other.path, ledger.path)
    assert reader.events() == replacement


# ----------------------------------------------------------------------------- torn lines and corruption


def test_a_torn_last_line_is_skipped_and_the_next_append_starts_on_a_new_line(ledger):
    first = ledger.append(NOTE, origin="cli", note="eins")
    second = ledger.append(NOTE, origin="cli", note="zwei")
    torn = b'{"v":1,"seq":3,"event":"planned","id":"5f0c1e2a'  # the process died mid-line
    with ledger.path.open("ab") as fh:
        fh.write(torn)
    reader = Ledger(ledger.path)
    assert reader.events() == [first, second]
    assert reader.torn_last_line

    third = ledger.append(NOTE, origin="cli", note="drei")  # this object had read the file before the tear
    lines = _lines(ledger.path)
    assert lines[2] == torn  # kept as it was, now ended by a newline
    note = Event.from_dict(json.loads(lines[3]))
    assert note.event == NOTE and note.data == {
        "note": TORN_NOTE, "torn_bytes": len(torn), "torn_sha256": hashlib.sha256(torn).hexdigest()}
    assert Event.from_dict(json.loads(lines[4])) == third and lines[5] == b""

    after = Ledger(ledger.path)
    assert after.events() == [first, second, note, third]
    assert [event.seq for event in after.events()] == [1, 2, 3, 4]
    assert not after.torn_last_line and not reader.torn_last_line
    assert reader.events() == after.events()


def test_power_loss_zeros_and_a_torn_repair_are_acknowledged_too(ledger):
    first = ledger.append(NOTE, origin="cli", note="eins")
    with ledger.path.open("ab") as fh:
        fh.write(b"\x00" * 300)  # NTFS: size committed, data not
    assert Ledger(ledger.path).torn_last_line
    with ledger.path.open("ab") as fh:  # a writer died while repairing it
        fh.write(b'\n{"v":1,"seq":2,"event":"note","id":"ab')
    second = ledger.append(NOTE, origin="cli", note="zwei")
    events = Ledger(ledger.path).events()
    assert events[0] == first and events[-1] == second
    assert events[1].data["note"] == TORN_NOTE and len(events) == 3


def test_a_last_line_without_newline_still_counts_and_gets_one(ledger):
    first = ledger.append(NOTE, origin="cli", note="eins")
    data = ledger.path.read_bytes()
    ledger.path.write_bytes(data[:-1])  # only the newline was lost
    reader = Ledger(ledger.path)
    assert reader.events() == [first] and not reader.torn_last_line
    second = reader.append(NOTE, origin="cli", note="zwei")
    assert ledger.path.read_bytes().startswith(data)
    assert Ledger(ledger.path).events() == [first, second]
    assert [event.data.get("note") for event in Ledger(ledger.path).events()] == ["eins", "zwei"]


def _damage(lines: list[bytes], how: str) -> None:
    obj = json.loads(lines[1])
    if how == "kaputt":
        lines[1] = b"kaputt"
    elif how == "leer":
        lines[1] = b""
    elif how == "feld-fehlt":
        del obj["origin"]
        lines[1] = json.dumps(obj).encode()
    elif how == "seq-faellt":
        obj["seq"] = 7
        lines[1] = json.dumps(obj).encode()
    elif how == "id-doppelt":
        third = json.loads(lines[2])
        third["id"] = json.loads(lines[0])["id"]
        lines[2] = json.dumps(third).encode()


@pytest.mark.parametrize(
    ("how", "line"), [("kaputt", 2), ("leer", 2), ("feld-fehlt", 2), ("seq-faellt", 3), ("id-doppelt", 3)]
)
def test_corruption_in_the_middle_raises_ledgercorrupt(ledger, how, line):
    for i in range(4):
        ledger.append(NOTE, origin="cli", note=str(i))
    lines = _lines(ledger.path)
    _damage(lines, how)
    ledger.path.write_bytes(b"\n".join(lines))
    reader = Ledger(ledger.path)
    with pytest.raises(LedgerCorrupt, match=f"Zeile {line}"):
        reader.events()
    with pytest.raises(LedgerCorrupt):
        reader.entries()
    before = ledger.path.read_bytes()
    with pytest.raises(LedgerCorrupt):
        Ledger(ledger.path).append(NOTE, origin="cli", note="nie")
    assert ledger.path.read_bytes() == before


def test_an_acknowledged_torn_region_must_stay_as_it_was(ledger):
    ledger.append(NOTE, origin="cli", note="eins")
    with ledger.path.open("ab") as fh:
        fh.write(b'{"v":1,"seq":2,"ev')
    ledger.append(NOTE, origin="cli", note="zwei")
    lines = _lines(ledger.path)
    lines[1] = b'{"v":1,"seq":2,"eX'
    ledger.path.write_bytes(b"\n".join(lines))
    with pytest.raises(LedgerCorrupt, match="Zeile 2"):
        Ledger(ledger.path).events()


def test_a_long_lived_ledger_finds_damage_before_what_it_read_last(ledger):
    """Fixed bug: an object re-read only its new bytes (and the 64 before), so it appended to a ledger
    damaged at line 1; fresh readers then raised LedgerCorrupt. Now append and check_appendable re-hash."""
    for i in range(3):
        ledger.append(NOTE, origin="cli", note=str(i))
    data = ledger.path.read_bytes()
    damaged = b"X" + data[1:]
    ledger.path.write_bytes(damaged)
    with pytest.raises(LedgerCorrupt, match="Zeile 1"):
        ledger.check_appendable()
    with pytest.raises(LedgerCorrupt, match="Zeile 1"):
        ledger.append(NOTE, origin="cli", note="nie")
    assert ledger.path.read_bytes() == damaged
    ledger.path.write_bytes(data)  # repaired: the same object appends again
    event = ledger.append(NOTE, origin="cli", note="3")
    assert Ledger(ledger.path).events()[-1] == event and event.seq == 4


def test_check_appendable_refuses_what_append_would_refuse(tmp_path, monkeypatch):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    with pytest.raises(LedgerError, match="Schreibsperre"):
        ledger.check_appendable()
    with locks.write_lock(purpose="test"):
        ledger.check_appendable()  # no file yet: fine
        ledger.append(NOTE, origin="cli", note="x")
        ledger.check_appendable()
        monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
        with pytest.raises(MachineNotAllowed):
            ledger.check_appendable()
    assert len(Ledger(ledger.path).events()) == 1


def test_a_line_of_a_newer_schema_is_refused(ledger):
    ledger.append(NOTE, origin="cli", note="eins")
    obj = json.loads(_lines(ledger.path)[0])
    obj.update(v=2, seq=2, id="f" * 32)
    with ledger.path.open("ab") as fh:
        fh.write(json.dumps(obj).encode() + b"\n")
    with pytest.raises(LedgerError, match="neueren autocue-Version") as caught:
        Ledger(ledger.path).events()
    assert not isinstance(caught.value, LedgerCorrupt)


# ----------------------------------------------------------------------------- append rules


def test_append_needs_the_write_lock(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    with pytest.raises(LedgerError, match="Schreibsperre"):
        ledger.append(NOTE, origin="cli", note="x")
    assert not ledger.path.exists()


def test_append_on_a_foreign_machine_is_refused_and_reading_works(ledger, monkeypatch):
    event = ledger.append(NOTE, origin="cli", note="x")
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    before = ledger.path.read_bytes()
    with pytest.raises(MachineNotAllowed):
        ledger.append(NOTE, origin="cli", note="y")
    assert ledger.path.read_bytes() == before
    assert Ledger(ledger.path).events() == [event]


def test_fsync_is_called_once_per_append(ledger, monkeypatch):
    calls = []
    real = os.fsync

    def counted(fd: int) -> None:
        calls.append(fd)
        real(fd)

    monkeypatch.setattr(os, "fsync", counted)
    ledger.append(NOTE, origin="cli", note="eins")
    assert len(calls) == 1
    with ledger.path.open("ab") as fh:
        fh.write(b"{zerrissen")
    ledger.append(NOTE, origin="cli", note="zwei")  # repair note and event in one write
    assert len(calls) == 2


def test_append_refuses_bad_events_and_writes_nothing(ledger):
    planned = _planned(ledger, "C:/Musik/A.mp3")
    note = ledger.append(NOTE, origin="cli", note="x")
    ledger.append(WRITTEN, origin="cli", ref=planned.id, file=None, verified="read_back")
    before = ledger.path.read_bytes()
    with pytest.raises(ValueError, match="unbekanntes"):
        ledger.append("erfunden", origin="cli")
    with pytest.raises(ValueError, match="reserviert"):
        ledger.append(NOTE, origin="cli", seq=99)
    with pytest.raises(ValueError, match="origin"):
        ledger.append(NOTE, origin="")
    with pytest.raises(TypeError):
        ledger.append(NOTE, origin="cli", what=object())
    with pytest.raises(ValueError):
        ledger.append(NOTE, origin="cli", score=float("nan"))
    with pytest.raises(LedgerError, match="ref"):
        ledger.append(WRITTEN, origin="cli", file=None)
    with pytest.raises(LedgerError, match="ref"):
        ledger.append(MOVED, origin="cli", ref=note.id, from_path="a", to_path="b")
    with pytest.raises(LedgerError, match="schon ein Ergebnis"):
        ledger.append(WRITE_FAILED, origin="cli", ref=planned.id, error="x", file_unchanged=True)
    with pytest.raises(LedgerError, match="gibt es nicht"):
        ledger.append(NOTE, origin="cli", ref="0" * 32)
    assert ledger.path.read_bytes() == before


# ----------------------------------------------------------------------------- write entries


def test_entries_pair_planned_events_with_what_became_of_them(ledger):
    a = _planned(ledger, "C:/Musik/A.mp3", record="C:/b/a.json")
    b = _planned(ledger, "C:/Musik/B.mp3")
    c = _planned(ledger, "C:/Musik/C.mp3")
    written = ledger.append(WRITTEN, origin="cli", ref=a.id, file=None, verified="read_back")
    failed = ledger.append(WRITE_FAILED, origin="cli", ref=b.id, error="OSError: x", file_unchanged=True)
    move = ledger.append(MOVED, origin="cli", ref=a.id, from_path="C:/Musik/A.mp3", to_path="C:/Musik/Neu/A.mp3")
    ledger.append(OBSERVED, origin="cli", ref=a.id, status="unveraendert")
    observed = ledger.append(OBSERVED, origin="cli", ref=a.id, status="korrigiert")
    restored = ledger.append(RESTORED, origin="cli", backup_record="C:/b/a.json", mode="before_ledger", kept=[])
    entries = Ledger(ledger.path).entries(resolve=False)
    assert list(entries) == [a.id, b.id, c.id]
    ea, eb, ec = entries.values()
    assert (ea.planned, ea.outcome, ea.restored, ea.moves, ea.last_observed) == (a, written, restored, [move], observed)
    assert ea.status == ENTRY_WRITTEN and ea.path == "C:/Musik/Neu/A.mp3"
    assert ea.planned_path == str(Path("C:/Musik/A.mp3"))
    assert ea.cues == (LedgerCue(0, 4850, "", "cc0000", "none", bar=3, score=0.9),)
    assert ea.grid == GridInfo.from_frame(sf.GRID_RAW) and ea.model == MODEL
    assert ea.audio_tolerant == DIGEST_A and ea.origin == "cli" and not ea.is_demo
    assert ea.backup_record == "C:/b/a.json"
    assert (eb.outcome, eb.status) == (failed, ENTRY_FAILED)
    assert ec.outcome is None and ec.needs_resolution and ec.status == ENTRY_PENDING


def test_entry_for_path_is_the_newest_entry_that_was_not_failed(ledger, tmp_path):
    path = tmp_path / "Musik" / "A.mp3"
    first = _planned(ledger, path)
    ledger.append(WRITTEN, origin="cli", ref=first.id, file=None, verified="read_back")
    retry = _planned(ledger, path)
    ledger.append(WRITE_FAILED, origin="cli", ref=retry.id, error="x", file_unchanged=True)
    assert ledger.entry_for_path(path).id == first.id
    if os.name == "nt":
        assert ledger.entry_for_path(str(path).upper()).id == first.id
    again = _planned(ledger, path)
    ledger.append(WRITTEN, origin="cli", ref=again.id, file=None, verified="read_back")
    assert ledger.entry_for_path(path).id == again.id
    assert ledger.entry_for_path(tmp_path / "anders.mp3") is None


@pytest.fixture
def planned_write(serato_mp3, tmp_path, lock):
    """A real plan for a tagged copy, its planned event (no outcome) and the ledger."""
    path = serato_mp3("Musik/A.mp3", seconds=SECONDS, id3v1=True)
    plan = tagwrite.plan_write(path, [(sf.bar_ms(2), ""), (sf.bar_ms(6), "last 32")])
    ledger = Ledger(tmp_path / "ledger.jsonl")
    journal = LedgerJournal(ledger, run="r1", origin="cli", model=MODEL)
    planned_id = journal.planned(plan, tmp_path / "noch-keine-sicherung.json")
    return SimpleNamespace(path=path, plan=plan, ledger=ledger, journal=journal, id=planned_id,
                           backups=tmp_path / "backups")


def test_a_planned_event_without_outcome_is_decided_from_the_file(planned_write):
    w = planned_write
    assert w.ledger.entries()[w.id].status == ENTRY_FAILED  # killed before os.replace: markers as before
    assert w.ledger.entries(resolve=False)[w.id].status == ENTRY_PENDING
    tagwrite.apply_write(w.plan, w.backups)  # killed after os.replace, before "written"
    entry = w.ledger.entries()[w.id]
    assert entry.status == ENTRY_WRITTEN and entry.resolution == ENTRY_WRITTEN and entry.outcome is None
    assert w.ledger.entry_for_path(w.path).id == w.id

    # Serato re-encoded the frame with the same cues: still written (cue level)
    raw = read_geobs(w.path)[MARKERS2]
    sf.set_geobs(w.path, {MARKERS2: serialize_markers2(parse_markers2(raw), Markers2Layout(padded_b64=True))})
    assert read_geobs(w.path)[MARKERS2] != raw
    assert w.ledger.entries()[w.id].status == ENTRY_WRITTEN

    sf.set_markers(w.path, cues=[(sf.bar_ms(3), "")])  # the user changed the cues meanwhile: undecided
    assert w.ledger.entries()[w.id].status == ENTRY_PENDING
    w.path.unlink()
    assert w.ledger.entries()[w.id].status == ENTRY_PENDING


def test_a_failed_write_that_may_have_changed_the_file_is_decided_from_it(planned_write):
    w = planned_write
    tagwrite.apply_write(w.plan, w.backups)
    w.journal.failed(w.id, tagwrite.RollbackError("kaputt"), file_unchanged=False)
    entry = w.ledger.entries()[w.id]
    assert entry.outcome.data == {"error": "RollbackError: kaputt", "file_unchanged": False}
    assert entry.status == ENTRY_WRITTEN  # the file holds the new frames


# ----------------------------------------------------------------------------- identity and moves


def test_demo_and_outside_entries_never_claim_library_files(ledger, tmp_path):
    root = tmp_path / "Library"
    original = root / "Techno" / "A.mp3"  # hand-cued original with the same audio as the demo copy
    original.parent.mkdir(parents=True)
    original.write_bytes(b"x")
    demo = _planned(ledger, tmp_path / "demo" / "vergleich" / "A.mp3", origin="demo")
    outside = _planned(ledger, tmp_path / "Downloads" / "A.mp3")
    demo_inside = _planned(ledger, root / "Weg" / "A.mp3", origin="demo")
    for event in (demo, outside, demo_inside):
        ledger.append(WRITTEN, origin=event.origin, ref=event.id, file=None, verified="read_back")
    report = ledger.follow_moves({original: DIGEST_A}, origin="cli", library_root=root)
    assert report.moved == [] and report.targets == {} and report.ambiguous == [] and report.events == []
    assert not any(event.event == MOVED for event in ledger.events())
    assert ledger.entries_by_tolerant(DIGEST_A, library_root=root) == []
    assert {e.id for e in ledger.entries_by_tolerant(DIGEST_A, include_foreign=True, library_root=root)} == {
        demo.id, outside.id, demo_inside.id}
    assert ledger.entry_for_path(original) is None
    entries = ledger.entries()
    assert entries[demo.id].is_demo and not entries[demo.id].can_claim_library(root)
    assert not entries[outside.id].can_claim_library(root) and not entries[outside.id].in_library(root)


def test_entries_by_tolerant_finds_library_entries(ledger, tmp_path):
    root = tmp_path / "Library"
    a = _planned(ledger, root / "Techno" / "A.mp3")
    failed = _planned(ledger, root / "Techno" / "B.mp3")
    ledger.append(WRITE_FAILED, origin="cli", ref=failed.id, error="x", file_unchanged=True)
    _planned(ledger, root / "House" / "C.mp3", tolerant=DIGEST_B)
    assert [e.id for e in ledger.entries_by_tolerant(DIGEST_A, library_root=root)] == [a.id]


def _move_scenario(ledger: Ledger, tmp_path: Path, case: str) -> tuple[dict, Path, Event]:
    """A library under tmp_path with one tool-written track that is gone from its old path."""
    root = tmp_path / "Library"
    old = root / "Techno" / "alt.mp3"
    new = root / "House" / "neu.mp3"
    entry = _planned(ledger, old)
    ledger.append(WRITTEN, origin="cli", ref=entry.id, file=None, verified="read_back")
    digests = {new: DIGEST_A, root / "Techno" / "anderes.mp3": DIGEST_B}
    if case == "zwei-kandidaten":
        digests[root / "Dance" / "kopie.mp3"] = DIGEST_A
    elif case == "alter-pfad-da":
        old.parent.mkdir(parents=True)
        old.write_bytes(b"x")
    elif case == "kandidat-belegt":
        new.parent.mkdir(parents=True)
        new.write_bytes(b"x")  # another tool-written track lives there
        other = _planned(ledger, new, tolerant=DIGEST_B)
        ledger.append(WRITTEN, origin="cli", ref=other.id, file=None, verified="read_back")
    elif case == "konkurrenz":
        rival = _planned(ledger, root / "Techno" / "zweites.mp3")
        ledger.append(WRITTEN, origin="cli", ref=rival.id, file=None, verified="read_back")
    elif case == "anderer-digest":
        digests[new] = DIGEST_B
    elif case == "ausserhalb":
        digests = {tmp_path / "Downloads" / "neu.mp3": DIGEST_A}
    return digests, root, entry


def test_a_move_is_followed_with_exactly_one_candidate(ledger, tmp_path):
    digests, root, entry = _move_scenario(ledger, tmp_path, "eins")
    old, new = str(root / "Techno" / "alt.mp3"), str(root / "House" / "neu.mp3")
    report = ledger.follow_moves(digests, origin="cli", run="d1", library_root=root)
    assert report.moved == [(old, new)] and report.targets == {entry.id: new} and report.ambiguous == []
    (move,) = report.events
    assert move.event == MOVED and move.ref == entry.id and move.run == "d1"
    assert move.data == {"from_path": old, "to_path": new, "rel_path": "House/neu.mp3",
                         "track_id": track_id("House/neu.mp3"), "audio_tolerant": {"size": 1000, "sha256": "a" * 64}}
    followed = Ledger(ledger.path).entries()[entry.id]
    assert followed.path == new and followed.moves == [move]
    assert ledger.entry_for_path(new).id == entry.id and ledger.entry_for_path(old) is None
    assert ledger.follow_moves(digests, origin="cli", library_root=root).events == []  # nothing new to follow


@pytest.mark.parametrize("case", ["zwei-kandidaten", "alter-pfad-da", "kandidat-belegt", "konkurrenz",
                                  "anderer-digest", "ausserhalb"])
def test_a_move_is_not_followed_without_a_unique_free_candidate(ledger, tmp_path, case):
    digests, root, entry = _move_scenario(ledger, tmp_path, case)
    before = ledger.path.read_bytes()
    report = ledger.follow_moves(digests, origin="cli", library_root=root)
    assert report.moved == [] and report.events == [] and ledger.path.read_bytes() == before
    old = str(root / "Techno" / "alt.mp3")
    if case in ("zwei-kandidaten", "konkurrenz"):
        assert old in report.ambiguous and entry.id in report.candidates
    else:
        assert report.ambiguous == []
    assert ledger.entries()[entry.id].path == old


def test_plan_moves_without_appending(ledger, tmp_path):
    digests, root, entry = _move_scenario(ledger, tmp_path, "eins")
    report = ledger.follow_moves(digests, origin="cli", library_root=root, append=False)
    assert report.targets == {entry.id: str(root / "House" / "neu.mp3")} and report.events == []
    assert not any(event.event == MOVED for event in ledger.events())
    targets, ambiguous = plan_moves(ledger.entries().values(), digests, library_root=root)
    assert targets == report.targets and ambiguous == {}


def test_a_failed_entry_does_not_follow_or_claim(ledger, tmp_path):
    root = tmp_path / "Library"
    failed = _planned(ledger, root / "Techno" / "alt.mp3")
    ledger.append(WRITE_FAILED, origin="cli", ref=failed.id, error="x", file_unchanged=True)
    report = ledger.follow_moves({root / "House" / "neu.mp3": DIGEST_A}, origin="cli", library_root=root)
    assert report.moved == [] and report.ambiguous == []


# ----------------------------------------------------------------------------- journal


def test_journal_records_planned_and_written_with_proposal_details(serato_mp3, tmp_path, lock):
    root = tmp_path / "Library"
    path = serato_mp3("Library/Techno/A - B.mp3", seconds=SECONDS, id3v1=True)
    plan = tagwrite.plan_write(path, [(sf.bar_ms(2), ""), (sf.bar_ms(6), "last 32")])
    ledger = Ledger(tmp_path / "ledger.jsonl")
    journal = LedgerJournal(ledger, run="20261122-101500", origin="musicautomate", model=MODEL, library_root=root)
    assert isinstance(journal, WriteJournal)
    journal.bind(path, cues_meta=[{"pos_ms": sf.bar_ms(6), "bar": 6, "score": 0.88},
                                  {"pos_ms": sf.bar_ms(2), "bar": 2, "score": 0.91, "cls": "none"}],
                 features_source="cache", genre_cluster="techno")
    record = tmp_path / "backups" / "r.json"  # /2 records have no tolerant digest: computed from the file
    planned_id = journal.planned(plan, record)
    tagwrite.apply_write(plan, tmp_path / "backups")
    journal.written(planned_id, path)

    planned, written = Ledger(ledger.path).events()
    digests = file_digests(path)
    assert planned.id == planned_id and planned.origin == "musicautomate" and planned.run == "20261122-101500"
    assert planned.data["track"] == {
        "path": str(path.resolve()), "rel_path": "Techno/A - B.mp3", "track_id": track_id("Techno/A - B.mp3"),
        "genre_folder": "Techno", "audio": {"size": plan.audio[0], "sha256": plan.audio[1]},
        "audio_tolerant": {"size": digests.tolerant[0], "sha256": digests.tolerant[1]},
    }
    assert digests.tolerant != digests.strict == plan.audio  # the ID3v1 tag is left out
    assert planned.data["grid"] == GridInfo.from_frame(sf.GRID_RAW).to_dict()
    assert planned.data["markers_before"] == marker_digests(plan.old_frames())
    assert planned.data["markers_after"] == marker_digests(plan.new_frames()) == marker_digests(read_geobs(path))
    assert planned.data["cues"] == [
        {"slot": 0, "pos_ms": sf.bar_ms(2), "bar": 2, "name": "", "cls": "none", "color": "cc0000", "score": 0.91},
        {"slot": 1, "pos_ms": sf.bar_ms(6), "bar": 6, "name": "last 32", "cls": "last32", "color": "cc8800",
         "score": 0.88},
    ]
    assert planned.data["model"] == MODEL.to_dict()
    assert planned.data["proposal"] == {"features_source": "cache", "genre_cluster": "techno"}
    assert planned.data["backup_record"] == str(record)
    stat = path.stat()
    assert written.ref == planned_id and written.data == {
        "file": {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}, "verified": "read_back"}
    entry = ledger.entry_for_path(path)
    assert entry.id == planned_id and entry.status == ENTRY_WRITTEN and entry.audio_tolerant == digests.tolerant
    assert entry.grid.grid() == Grid.from_beatgrid(parse_beatgrid(sf.GRID_RAW))


def test_journal_without_binding_computes_bars_and_reads_a_v3_record(serato_mp3, tmp_path, lock, monkeypatch):
    path = serato_mp3("Musik/A.mp3", seconds=SECONDS)
    plan = tagwrite.plan_write(path, [(sf.bar_ms(3), "LAST 32!"), (sf.bar_ms(9), "")])
    record = tmp_path / "r.json"
    v3 = {"format": "autocue-tagwrite-backup/3", "audio_tolerant": {"size": 5, "sha256": "e" * 64}}
    record.write_text(json.dumps(v3), encoding="utf-8")
    monkeypatch.setattr(ledger_module, "file_digests", lambda path: pytest.fail("read the file"))
    ledger = Ledger(tmp_path / "ledger.jsonl")
    planned_id = LedgerJournal(ledger, run="r", origin="cli", model=MODEL).planned(plan, record)
    entry = ledger.entries(resolve=False)[planned_id]
    assert entry.audio_tolerant == (5, "e" * 64)
    assert [(c.bar, c.cls, c.score) for c in entry.cues] == [(3, "last32", None), (9, "none", None)]
    assert entry.track["rel_path"] is None and entry.track["genre_folder"] == "Musik"  # outside the library


def test_journal_refuses_a_file_that_changed_since_the_plan(serato_mp3, tmp_path, lock):
    path = serato_mp3("Musik/A.mp3", seconds=SECONDS)
    plan = tagwrite.plan_write(path, [(sf.bar_ms(3), "")])
    sf.flip_audio_byte(path)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    with pytest.raises(tagwrite.StalePlanError):
        LedgerJournal(ledger, run="r", origin="cli", model=MODEL).planned(plan, tmp_path / "r.json")
    assert ledger.events() == []


def test_journal_failed_and_restored(planned_write, tmp_path):
    w = planned_write

    class SeratoStartedError(tagwrite.TagWriteError):
        pass

    w.journal.failed(w.id, SeratoStartedError("Serato wurde gestartet"), file_unchanged=True)
    entry = w.ledger.entries()[w.id]
    assert entry.status == ENTRY_FAILED
    assert entry.outcome.data == {"error": "SeratoStartedError: Serato wurde gestartet", "file_unchanged": True}

    w.journal.restored(tmp_path / "noch-keine-sicherung.json", "cue_level", ["Trackfarbe", "Loops"])
    restored = w.ledger.events()[-1]
    assert restored.event == RESTORED and restored.ref == w.id
    assert restored.data == {"backup_record": str(tmp_path / "noch-keine-sicherung.json"), "mode": "cue_level",
                             "kept": ["Trackfarbe", "Loops"], "track": {"path": str(w.path.resolve())}}
    assert w.ledger.entries()[w.id].restored == restored

    foreign = tmp_path / "alt" / "x.json"  # a record from before the ledger
    foreign.parent.mkdir()
    foreign.write_text(json.dumps({"path": "C:/Musik/alt.mp3"}), encoding="utf-8")
    w.journal.restored(foreign, "strict", [])
    last = w.ledger.events()[-1]
    assert last.ref is None and last.data["track"] == {"path": "C:/Musik/alt.mp3"}


def test_a_successful_undo_keeps_an_entry_without_outcome_written(planned_write, tmp_path):
    """Fixed bug: the writer died after os.replace, the undo then put the old frames back. Before the
    fix the entry was decided from the file on every read and turned into a failed write (entry_for_path
    None, the undo ignored); now the undo appends the missing outcome before its restored event."""
    w = planned_write
    real_record = tagwrite.apply_write(w.plan, w.backups)  # written; "written" was never appended
    record = tmp_path / "noch-keine-sicherung.json"  # the record name the planned event names
    record.write_bytes(real_record.read_bytes())
    assert w.ledger.entries()[w.id].status == ENTRY_WRITTEN
    assert tagwrite.restore(record) is True  # the file holds markers_before again
    assert w.ledger.entries()[w.id].status == ENTRY_FAILED and w.ledger.entry_for_path(w.path) is None

    w.journal.restored(record, "strict", ())
    planned, written, restored = w.ledger.events()
    assert (written.event, written.ref, written.run) == (WRITTEN, w.id, "r1")
    assert written.data == {"file": None, "verified": "restore", "resolved_from_file": True}
    assert (restored.event, restored.ref, restored.data["mode"]) == (RESTORED, w.id, "strict")
    entry = Ledger(w.ledger.path).entry_for_path(w.path)
    assert entry.id == w.id and entry.status == ENTRY_WRITTEN and entry.restored == restored


def test_a_restored_event_of_a_successful_undo_proves_the_write_without_the_file(ledger, tmp_path):
    proven = _planned(ledger, tmp_path / "weg" / "A.mp3", record="C:/b/a.json")
    unproven = _planned(ledger, tmp_path / "weg" / "B.mp3", record="C:/b/b.json")
    strict = ledger.append(RESTORED, origin="cli", ref=proven.id, backup_record="C:/b/a.json", mode="strict", kept=[])
    ledger.append(RESTORED, origin="cli", ref=proven.id, backup_record="C:/b/a.json", mode="already", kept=[])
    ledger.append(RESTORED, origin="cli", ref=unproven.id, backup_record="C:/b/b.json", mode="already", kept=[])
    entries = Ledger(ledger.path).entries()  # the files do not exist: only the events can decide
    assert entries[proven.id].status == ENTRY_WRITTEN and entries[proven.id].restored == strict
    assert entries[unproven.id].status == ENTRY_PENDING  # "already" proves nothing about the write


def test_journal_records_an_already_restored_undo_only_to_close_a_gap(planned_write, tmp_path):
    w = planned_write
    record = tmp_path / "noch-keine-sicherung.json"
    count = len(w.ledger.events())
    w.journal.restored(record, "already", ())  # no outcome yet: the file proves nothing
    w.journal.restored(tmp_path / "fremd.json", "already", ())  # no entry for this record
    assert len(w.ledger.events()) == count
    w.journal.written(w.id, w.path)
    w.journal.restored(record, "already", ())
    last = w.ledger.events()[-1]
    assert (last.event, last.ref, last.data["mode"]) == (RESTORED, w.id, "already")
    w.journal.restored(record, "already", ())  # once is enough
    assert w.ledger.events()[-1] == last


@pytest.mark.skipif(os.name != "nt", reason="Windows path spellings")
def test_a_restored_event_finds_its_entry_in_any_spelling_of_the_record_path(ledger, tmp_path):
    """Fixed bug: the record path was compared as a string; via a junction the event got ref None."""
    import _winapi

    backups = tmp_path / "backups"
    backups.mkdir()
    record = backups / "20261122T101500123456Z_abcdef012345.json"
    record.write_text(json.dumps({"path": str(tmp_path / "A.mp3")}), encoding="utf-8")
    planned = _planned(ledger, tmp_path / "A.mp3", record=str(record))
    _winapi.CreateJunction(str(backups), str(tmp_path / "backups_link"))
    journal = LedgerJournal(ledger, run="z1", origin="cli", model=MODEL)
    spellings = [tmp_path / "backups_link" / record.name, Path("\\\\?\\" + str(record)), Path(str(record).upper())]
    for spelling in spellings:
        journal.restored(spelling, "cue_level", ["Loops"])
        assert ledger.events()[-1].ref == planned.id, spelling
    copy = tmp_path / "kopie" / record.name  # a copy of the record elsewhere: the newest entry with that name
    copy.parent.mkdir()
    copy.write_bytes(record.read_bytes())
    journal.restored(copy, "cue_level", [])
    assert ledger.events()[-1].ref == planned.id


@pytest.mark.skipif(os.name != "nt", reason="Windows path spellings")
def test_a_library_file_is_recorded_under_its_library_spelling(ledger, tmp_path):
    root = tmp_path / "Library"
    path = root / "Techno" / "A.mp3"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x")
    extended = "\\\\?\\" + str(path.resolve())
    data = track_data(extended, strict=None, tolerant=DIGEST_A, library_root=root)
    assert (data["path"], data["rel_path"], data["genre_folder"]) == (str(path.resolve()), "Techno/A.mp3", "Techno")
    planned = ledger.append(PLANNED, origin="cli", track=data, cues=[], model=MODEL.to_dict())
    ledger.append(WRITTEN, origin="cli", ref=planned.id, file=None, verified="read_back")
    assert ledger.entry_for_path(path).id == planned.id == ledger.entry_for_path(extended).id
    assert [e.id for e in ledger.entries_by_tolerant(DIGEST_A, library_root=root)] == [planned.id]


def test_bind_records_the_decode_parameters_the_proposal_really_used(serato_mp3, tmp_path, lock):
    """Fixed bug: model_ref(end_rule=...) and the end rule passed to propose_file were not tied together."""
    path = serato_mp3("Musik/A.mp3", seconds=SECONDS)
    plan = tagwrite.plan_write(path, [(sf.bar_ms(3), "last 32")])
    ledger = Ledger(tmp_path / "ledger.jsonl")
    journal = LedgerJournal(ledger, run="r", origin="cli", model=MODEL)
    used = DecodeParams(t_cue=0.45, min_gap=2, t_last32=0.25, t_last24=0.3, t_last16=0.3, joint=0.5, max_cues=8,
                        end_rule="always")
    journal.bind(path, cues_meta=[], features_source="cache", genre_cluster="techno", decode=used)
    first_id = journal.planned(plan, tmp_path / "r.json")
    first = ledger.entries(resolve=False)[first_id]
    assert first.model.decode == json.loads(json.dumps(asdict(used))) and first.model.decode["end_rule"] == "always"
    assert first.model.version == MODEL.version
    second_id = journal.planned(plan, tmp_path / "r2.json")  # the binding is used once
    assert ledger.entries(resolve=False)[second_id].model == MODEL
    with pytest.raises(TypeError):
        journal.bind(path, cues_meta=[], features_source=None, genre_cluster=None, decode="never")


def test_no_proposal_counts_only_for_library_files_and_the_same_model(serato_mp3, tmp_path, lock):
    root = tmp_path / "Library"
    path = serato_mp3("Library/Techno/leer.mp3", seconds=SECONDS)
    copy = serato_mp3("demo/neu/leer.mp3", seconds=SECONDS)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    digest = file_digests(path).tolerant
    assert file_digests(copy).tolerant == digest
    LedgerJournal(ledger, run="r", origin="demo", model=MODEL, library_root=root).no_proposal(copy)
    assert not ledger.no_proposal_for(digest, MODEL.version, library_root=root)
    event = LedgerJournal(ledger, run="r", origin="cli", model=MODEL, library_root=root).no_proposal(
        path, features_source="audio", genre_cluster="techno")
    assert event.data["track"]["rel_path"] == "Techno/leer.mp3"
    assert event.data["proposal"] == {"features_source": "audio", "genre_cluster": "techno"}
    assert ledger.no_proposal_for(digest, MODEL.version, library_root=root)
    assert not ledger.no_proposal_for(digest, "20261201-1", library_root=root)
    assert not ledger.no_proposal_for(DIGEST_B, MODEL.version, library_root=root)


# ----------------------------------------------------------------------------- parts


def _production(**extra):
    params = DecodeParams(t_cue=0.45, min_gap=2, t_last32=0.25, t_last24=0.3, t_last16=0.3, joint=0.5, max_cues=8)
    return SimpleNamespace(meta={"created": "2026-11-16T02:00:00", "tracks": 2500}, params=params,
                           path=Path("C:/autocue/models/production"), **extra)


def test_model_ref_of_the_factory_model_records_the_end_rule_used():
    production = _production()
    ref = model_ref(production, end_rule="never")
    expected = json.loads(json.dumps({**asdict(production.params), "end_rule": "never"}))
    assert ref == ModelRef("werk-20261116", "2026-11-16T02:00:00", str(Path("C:/autocue/models/production")),
                           expected, "loaded")
    assert model_ref(production, end_rule="always").decode["end_rule"] == "always"
    assert model_ref(_production(version="20261201-1"), end_rule="never").version == "20261201-1"


def test_model_ref_defaults_to_the_end_rule_of_proposals(monkeypatch):
    from autocue import predict

    monkeypatch.setattr(predict, "DEFAULT_END_RULE", "never", raising=False)
    assert model_ref(_production()).decode["end_rule"] == "never"
    monkeypatch.setattr(predict, "DEFAULT_END_RULE", "always")
    assert model_ref(_production()).decode["end_rule"] == "always"


def test_cue_fingerprint_ignores_order_and_sees_every_change():
    cues = [(37980, ""), (127980, "last 32")]
    print_ = cue_fingerprint(cues)
    assert len(print_) == 64 and print_ == cue_fingerprint(reversed(cues))
    assert print_ != cue_fingerprint([(37980, ""), (127981, "last 32")])
    assert print_ != cue_fingerprint([(37980, ""), (127980, "last 24")])
    assert print_ != cue_fingerprint([*cues, (37980, "")])
    assert cue_fingerprint([]) == cue_fingerprint(())


def test_grid_info_from_frame_rebuilds_the_grid():
    info = GridInfo.from_frame(sf.GRID_RAW)
    assert (info.source, info.evidence, info.n_markers, info.bpm, info.estimator, info.confidence) == (
        "serato", "plan", 1, 150.0, None, None)
    assert info.first_marker_s == pytest.approx(0.05) and info.frame() == sf.GRID_RAW
    assert info.frame_sha256 == hashlib.sha256(sf.GRID_RAW).hexdigest()
    assert info.grid() == Grid.from_beatgrid(parse_beatgrid(sf.GRID_RAW))
    assert GridInfo.from_dict(info.to_dict()) == info and "confidence" not in info.to_dict()
    multi = serialize_beatgrid(BeatGrid((0.05, 10.05), (24,), 144.0, 0))
    assert GridInfo.from_frame(multi).grid().positions_s == parse_beatgrid(multi).positions_s
    empty = GridInfo.from_frame(serialize_beatgrid(BeatGrid((), (), None, 0)))
    assert (empty.n_markers, empty.bpm, empty.first_marker_s, empty.grid()) == (0, None, None, None)
    assert GridInfo("serato", None, None, None, None, 0).grid() is None


def test_an_own_grid_round_trips_through_the_ledger(ledger):
    own = GridInfo.from_frame(sf.beatgrid_frame(0.12, 174.0), source="own", estimator="owngrid/1", confidence=0.83)
    planned = _planned(ledger, "C:/Musik/neu.mp3")
    event = ledger.append(PLANNED, origin="cli", track={"path": "C:/Musik/vor-analyse.mp3"}, grid=own.to_dict(),
                          cues=[], model=MODEL.to_dict())
    entries = Ledger(ledger.path).entries(resolve=False)
    assert entries[event.id].grid == own and entries[planned.id].grid.source == "serato"
    assert entries[event.id].grid.grid().bpm == pytest.approx(174.0)
    raw = json.loads(_lines(ledger.path)[1])["grid"]
    assert (raw["source"], raw["estimator"], raw["confidence"]) == ("own", "owngrid/1", 0.83)


# ----------------------------------------------------------------------------- mirror


def test_the_mirror_equals_the_ledger_byte_for_byte(lock, state_dir):
    ledger = Ledger()
    for text in ("eins", "zwei", "Grüße"):
        ledger.append(NOTE, origin="cli", note=text)
    ledger.mirror_now()
    assert ledger.mirror.read_bytes() == ledger.path.read_bytes()
    ledger.append(NOTE, origin="cli", note="drei")
    assert ledger.mirror.read_bytes() != ledger.path.read_bytes()  # only mirror_now() writes it
    ledger.mirror_now()
    assert ledger.mirror.read_bytes() == ledger.path.read_bytes()
    assert ledger.mirror_error is None and ledger.appended == 4
    assert [p.name for p in ledger.mirror.parent.iterdir()] == ["STUDIOPC.jsonl"]


def test_a_mirror_failure_is_only_a_warning(ledger, tmp_path, capsys):
    blocked = tmp_path / "spiegel.jsonl"
    blocked.mkdir()  # a folder where the mirror file should go
    mirrored = Ledger(ledger.path, mirror=blocked)
    mirrored.append(NOTE, origin="cli", note="x")
    mirrored.mirror_now()
    assert "Ledger-Spiegel nicht geschrieben" in mirrored.mirror_error
    assert "Warnung: Ledger-Spiegel" in capsys.readouterr().err
    assert list(blocked.iterdir()) == []


def test_the_mirror_of_another_ledger_is_never_replaced(lock, tmp_path, capsys):
    """Fixed bug: mirror_now replaced the mirror byte for byte whatever ledger it held (a scratch or
    new ledger overwrote the synced copy of the real one)."""
    mirror = tmp_path / "spiegel" / "STUDIOPC.jsonl"
    real = Ledger(tmp_path / "echt.jsonl", mirror=mirror)
    real.append(NOTE, origin="cli", note="echt")
    real.mirror_now()
    kept = mirror.read_bytes()
    foreign = Ledger(tmp_path / "fremd.jsonl", mirror=mirror)  # e.g. a new ledger after the real one was lost
    foreign.append(NOTE, origin="cli", note="fremd")
    foreign.mirror_now()
    assert mirror.read_bytes() == kept and "anderen Ledger" in foreign.mirror_error
    assert "Warnung: Ledger-Spiegel nicht geschrieben" in capsys.readouterr().err
    real.append(NOTE, origin="cli", note="weiter")
    real.mirror_now()
    assert mirror.read_bytes() == real.path.read_bytes() and real.mirror_error is None


def test_a_damaged_ledger_is_not_mirrored(lock, tmp_path):
    mirror = tmp_path / "spiegel.jsonl"
    ledger = Ledger(tmp_path / "ledger.jsonl", mirror=mirror)
    for i in range(3):
        ledger.append(NOTE, origin="cli", note=str(i))
    ledger.mirror_now()
    kept = mirror.read_bytes()
    lines = _lines(ledger.path)
    lines[1] = b"kaputt"
    ledger.path.write_bytes(b"\n".join(lines))
    ledger.mirror_now()
    assert mirror.read_bytes() == kept and "beschädigt" in ledger.mirror_error


def test_an_explicit_ledger_path_is_not_mirrored_by_default(ledger, state_dir):
    assert ledger.mirror is None
    ledger.append(NOTE, origin="cli", note="x")
    ledger.mirror_now()
    assert not state.mirror_path().exists()
