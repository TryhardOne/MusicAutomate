"""Tests of tagwrite's journal hooks, backup record /3 and the ID3 version of rewritten tags.

Every file is a tagged copy under pytest's tmp_path (conftest fixture serato_mp3); nothing
reads or writes the music library. Faults are injected at every step of apply_write and
the file, the backup record and the journal are checked afterwards.
"""

import base64
import ctypes
import hashlib
import json
import os
import shutil
import struct
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TDAT, TDOR, TDRC, TORY, TYER

import serato_fixtures as sf
from autocue import corrections, locks, paths, tagwrite
from autocue.ledger import ENTRY_FAILED, ENTRY_WRITTEN, PLANNED, RESTORED, WRITE_FAILED, WRITTEN, Ledger
from autocue.ledger import LedgerCorrupt, LedgerError, LedgerJournal, ModelRef, WriteJournal
from autocue.serato_tags import BEATGRID, MARKERS2, CueEntry, read_geobs
from autocue.state import MACHINE_ENV, MachineNotAllowed
from autocue.tagwrite import (
    MARKER_FRAMES,
    RESTORE_STRICT,
    AlreadyRestoredError,
    RollbackError,
    SeratoStartedError,
    StalePlanError,
    TagWriteError,
    VerificationError,
    apply_write,
    plan_write,
    record_cues,
    restore,
    restore_tolerant,
)

SECONDS = 20  # 12 bars of the 150 bpm test grid
V2 = "autocue-tagwrite-backup/2"
V3 = "autocue-tagwrite-backup/3"
MODEL = ModelRef("werk-20261116", "2026-11-16T02:00:00", "C:/autocue/models/production", {"end_rule": "never"})
V24_ONLY = frozenset({"TDRC", "TDOR", "TDRL", "TDEN", "TDTG", "TSOP", "TSOA", "TSOT", "TMOO", "TPRO", "TSST",
                      "TIPL", "TMCL", "ASPI", "EQU2", "RVA2", "SEEK", "SIGN"})


# ----------------------------------------------------------------------------- helpers


@dataclass
class SpyJournal:
    """A WriteJournal that records its calls; fail_on names a method that raises instead."""

    calls: list[tuple] = field(default_factory=list)
    fail_on: str | None = None
    error: BaseException = field(default_factory=lambda: LedgerError("Ledger kaputt"))

    def _call(self, name: str, *args) -> None:
        self.calls.append((name, *args))
        if self.fail_on == name:
            raise self.error

    def planned(self, plan: tagwrite.WritePlan, record_path: Path) -> str:
        self._call("planned", plan.path, Path(record_path), Path(record_path).exists())
        return "p1"

    def written(self, planned_id: str, path: Path) -> None:
        self._call("written", planned_id, Path(path))

    def failed(self, planned_id: str, error: BaseException, *, file_unchanged: bool) -> None:
        self._call("failed", planned_id, type(error).__name__, file_unchanged)

    def restored(self, record_path: Path, mode: str, kept) -> None:
        self._call("restored", Path(record_path), mode, tuple(kept))

    @property
    def names(self) -> list[str]:
        return [call[0] for call in self.calls]


def records(backup_dir: Path) -> list[Path]:
    return sorted(backup_dir.glob("*.json")) if backup_dir.exists() else []


def leftovers(directory: Path) -> list[Path]:
    return sorted(directory.rglob("*.autocue-tmp"))


@dataclass
class Prepared:
    path: Path
    plan: tagwrite.WritePlan
    before: bytes
    backups: Path


@pytest.fixture
def prepared(serato_mp3, tmp_path) -> Prepared:
    """A tagged copy with one old cue, an ID3v1 tag and a plan replacing it with two cues."""
    path = serato_mp3("musik/A.mp3", seconds=SECONDS, cues=[(sf.bar_ms(1), "alt")], id3v1=True)
    plan = plan_write(path, [(sf.bar_ms(2), ""), (sf.bar_ms(8), "last 32")], replace_existing=True)
    return Prepared(path, plan, path.read_bytes(), tmp_path / "backups")


def assert_untouched(p: Prepared) -> None:
    assert p.path.read_bytes() == p.before
    assert records(p.backups) == []
    assert leftovers(p.path.parent) == []


def as_v2(record: Path) -> dict:
    """Rewrite a /3 record in place as the /2 record today's runs left behind; returns its data."""
    data = json.loads(record.read_text(encoding="utf-8"))
    for key in ("run", "audio_tolerant", "beatgrid_b64"):
        del data[key]
    data["format"] = V2
    record.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def walk_frames(data: bytes) -> tuple[int, list[bytes]]:
    """ID3v2 version and the frames as stored, in order (independent walker, as in test_tagwrite)."""
    assert data[:3] == b"ID3"
    size = sum((b & 0x7F) << (7 * (3 - i)) for i, b in enumerate(data[6:10]))
    frames, pos = [], 10
    while pos + 10 <= 10 + size and data[pos]:
        size_field = data[pos + 4 : pos + 8]
        if data[3] == 4:
            length = sum(b << (7 * (3 - i)) for i, b in enumerate(size_field))
        else:
            length = struct.unpack(">I", size_field)[0]
        frames.append(data[pos : pos + 10 + length])
        pos += 10 + length
    return data[3], frames


def geob_desc(frame: bytes) -> str | None:
    """Description of a Latin-1 GEOB frame: body = encoding, mime 00, filename 00, desc 00, data."""
    return frame[11:].split(b"\x00", 3)[2].decode("latin-1") if frame[:4] == b"GEOB" else None


def frame_ids(data: bytes) -> tuple[int, list[str]]:
    """ID3v2 version and frame IDs in stored order."""
    version, frames = walk_frames(data)
    return version, [frame[:4].decode("ascii") for frame in frames]


def raw_frames(data: bytes) -> list[bytes]:
    """Every frame as stored except the two marker frames."""
    return [frame for frame in walk_frames(data)[1] if geob_desc(frame) not in MARKER_FRAMES]


# ----------------------------------------------------------------------------- order of the steps


def test_success_calls_planned_before_the_replace_and_written_after_it(prepared, monkeypatch):
    p = prepared
    journal = SpyJournal()
    events: list[str] = []
    real_replace = os.replace

    def spy_replace(src, dst, *args, **kwargs):
        if Path(dst) == p.plan.path:
            assert journal.names == ["planned"], "planned must come before the music file is replaced"
            assert journal.calls[0][3] is True, "the backup record must exist when planned is called"
            events.append("replace")
        return real_replace(src, dst, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(tagwrite.os, "replace", spy_replace)
        record = apply_write(p.plan, p.backups, journal=journal,
                             before_replace=lambda: events.append("before_replace"), run="20261122-101500")
    assert events == ["before_replace", "replace"]
    assert journal.calls == [("planned", p.plan.path, record, True), ("written", "p1", p.plan.path)]
    assert records(p.backups) == [record]
    assert tuple(sf.read_cues(p.path)) == p.plan.cues
    assert restore(record) is True and p.path.read_bytes() == p.before


def test_before_replace_runs_after_planned(prepared):
    p = prepared
    journal = SpyJournal()
    apply_write(p.plan, p.backups, journal=journal, before_replace=lambda: journal.calls.append(("check",)))
    assert journal.names == ["planned", "check", "written"]


def test_the_journal_is_a_write_journal():
    assert isinstance(SpyJournal(), WriteJournal)


# ----------------------------------------------------------------------------- fault injection


def test_a_failing_planned_leaves_file_and_backups_untouched(prepared):
    p = prepared
    journal = SpyJournal(fail_on="planned")
    called = []
    with pytest.raises(LedgerError, match="Ledger kaputt"):
        apply_write(p.plan, p.backups, journal=journal, before_replace=lambda: called.append(1))
    assert_untouched(p)
    assert journal.names == ["planned"] and called == []  # no failed: there is no planned event to refer to


@pytest.mark.parametrize(
    "error",
    [SeratoStartedError("Serato wurde gestartet"), OSError("Prozessliste nicht lesbar"), KeyboardInterrupt()],
    ids=["serato", "oserror", "strg-c"],
)
def test_a_refusing_before_replace_leaves_the_file_unchanged(prepared, error):
    p = prepared
    journal = SpyJournal()

    def refuse() -> None:
        raise error

    with pytest.raises(type(error)) as raised:
        apply_write(p.plan, p.backups, journal=journal, before_replace=refuse)
    assert raised.value is error
    assert_untouched(p)
    assert journal.calls[1:] == [("failed", "p1", type(error).__name__, True)]


def test_serato_started_error_is_a_tag_write_error():
    assert issubclass(SeratoStartedError, TagWriteError)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing semantics")
def test_a_failing_replace_is_reported_as_unchanged(prepared):
    """A plain open handle (Serato with the track loaded) makes os.replace fail."""
    p = prepared
    journal = SpyJournal()
    with p.path.open("rb"):
        with pytest.raises(PermissionError):
            apply_write(p.plan, p.backups, journal=journal)
    assert_untouched(p)
    assert journal.calls[1:] == [("failed", "p1", "PermissionError", True)]


def test_a_disk_error_while_replacing_is_reported_as_unchanged(prepared, monkeypatch):
    p = prepared
    journal = SpyJournal()

    def disk_full(path, content, state):
        raise OSError(28, "Datenträger voll")

    monkeypatch.setattr(tagwrite, "_replace_file", disk_full)
    with pytest.raises(OSError, match="voll"):
        apply_write(p.plan, p.backups, journal=journal)
    assert_untouched(p)
    assert journal.calls[1:] == [("failed", "p1", "OSError", True)]


def test_a_change_by_another_program_during_the_write_is_reported(prepared, monkeypatch):
    p = prepared
    journal = SpyJournal()
    real_copymode = shutil.copymode

    def meddle(src, dst, **kwargs):
        with open(src, "ab") as fh:
            fh.write(b"!")
        real_copymode(src, dst, **kwargs)

    monkeypatch.setattr(tagwrite.shutil, "copymode", meddle)
    with pytest.raises(StalePlanError):
        apply_write(p.plan, p.backups, journal=journal)
    assert p.path.read_bytes() == p.before + b"!" and records(p.backups) == []
    assert journal.calls[1:] == [("failed", "p1", "StalePlanError", True)]


def test_a_read_back_mismatch_is_rolled_back_and_reported(prepared, monkeypatch):
    p = prepared
    journal = SpyJournal()
    real_replace = tagwrite._replace_file
    calls: list[int] = []

    def corrupt_first(target, content, state):
        calls.append(len(content))
        if len(calls) == 1:
            at = content.index(p.plan.new_markers2[:40]) + 20
            content = content[:at] + bytes([content[at] ^ 0x01]) + content[at + 1 :]
        real_replace(target, content, state)

    monkeypatch.setattr(tagwrite, "_replace_file", corrupt_first)
    with pytest.raises(VerificationError):
        apply_write(p.plan, p.backups, journal=journal)
    assert len(calls) == 2
    assert_untouched(p)
    assert journal.calls[1:] == [("failed", "p1", "VerificationError", True)]


def test_a_failed_rollback_keeps_the_record_and_reports_a_changed_file(prepared, monkeypatch):
    p = prepared
    journal = SpyJournal()
    real_replace = tagwrite._replace_file
    calls: list[int] = []

    def corrupt_then_fail(target, content, state):
        calls.append(len(content))
        if len(calls) > 1:
            raise PermissionError("gesperrt")
        real_replace(target, content[:-1] + bytes([content[-1] ^ 0x01]), state)

    monkeypatch.setattr(tagwrite, "_replace_file", corrupt_then_fail)
    with pytest.raises(RollbackError):
        apply_write(p.plan, p.backups, journal=journal)
    assert len(records(p.backups)) == 1
    assert p.path.read_bytes() != p.before  # the damaged content is still there: the record is needed
    assert journal.calls[1:] == [("failed", "p1", "RollbackError", False)]
    assert leftovers(p.path.parent) == []


def test_an_error_of_journal_failed_never_hides_the_original_error(prepared):
    p = prepared
    journal = SpyJournal(fail_on="failed")
    error = SeratoStartedError("Serato wurde gestartet")

    def refuse() -> None:
        raise error

    with pytest.raises(SeratoStartedError) as raised:
        apply_write(p.plan, p.backups, journal=journal, before_replace=refuse)
    assert raised.value is error
    assert any("Ledger" in note and "Ledger kaputt" in note for note in raised.value.__notes__)
    assert_untouched(p)


def test_an_error_of_journal_written_propagates_after_a_verified_write(prepared):
    p = prepared
    journal = SpyJournal(fail_on="written")
    with pytest.raises(LedgerError):
        apply_write(p.plan, p.backups, journal=journal)
    assert tuple(sf.read_cues(p.path)) == p.plan.cues  # written and verified
    (record,) = records(p.backups)  # kept for the undo
    assert restore(record) is True and p.path.read_bytes() == p.before


def test_a_record_that_cannot_be_deleted_is_noted(prepared, monkeypatch):
    p = prepared
    journal = SpyJournal()
    real_unlink = Path.unlink

    def locked(self, *args, **kwargs):
        if self.suffix == ".json":
            raise PermissionError("Sync-Dienst hält die Datei")
        return real_unlink(self, *args, **kwargs)

    def refuse() -> None:
        raise SeratoStartedError("Serato wurde gestartet")

    with monkeypatch.context() as patched:
        patched.setattr(Path, "unlink", locked)
        with pytest.raises(SeratoStartedError) as raised:
            apply_write(p.plan, p.backups, journal=journal, before_replace=refuse)
    assert any("bleibt liegen" in note for note in raised.value.__notes__)
    assert p.path.read_bytes() == p.before
    (record,) = records(p.backups)
    assert journal.calls[1:] == [("failed", "p1", "SeratoStartedError", True)]
    with pytest.raises(tagwrite.AlreadyRestoredError):  # the leftover record is harmless
        restore(record)


def test_stale_checks_come_before_the_record_and_the_journal(prepared):
    p = prepared
    sf.flip_audio_byte(p.path)
    changed = p.path.read_bytes()
    journal = SpyJournal()
    with pytest.raises(StalePlanError, match="Audio"):
        apply_write(p.plan, p.backups, journal=journal)
    assert p.path.read_bytes() == changed and records(p.backups) == [] and journal.calls == []


# ----------------------------------------------------------------------------- library guard


@pytest.fixture
def library(serato_mp3, tmp_path, monkeypatch) -> Path:
    """paths.LIBRARY_ROOT points at tmp_path/Library, which holds one tagged track."""
    monkeypatch.setattr(paths, "LIBRARY_ROOT", tmp_path / "Library")
    return serato_mp3("Library/Techno/A - B.mp3", seconds=SECONDS)


def test_a_library_write_without_a_journal_is_refused(library, tmp_path):
    before = library.read_bytes()
    plan = plan_write(library, [(sf.bar_ms(2), "")])
    with pytest.raises(TagWriteError, match="Schreiben in die Bibliothek nur mit Ledger"):
        apply_write(plan, tmp_path / "backups")
    assert library.read_bytes() == before and records(tmp_path / "backups") == []


def test_a_library_write_with_a_journal_under_the_write_lock_is_done(library, tmp_path):
    plan = plan_write(library, [(sf.bar_ms(2), "")])
    journal = SpyJournal()
    with locks.write_lock(purpose="test"):
        record = apply_write(plan, tmp_path / "backups", journal=journal)
    assert journal.names == ["planned", "written"] and tuple(sf.read_cues(library)) == plan.cues
    assert restore(record) is True


def test_a_library_write_needs_the_write_lock_whatever_the_journal(library, tmp_path):
    """Any object with planned/written/failed is a journal; tagwrite itself checks the lock (and the gate)."""
    before = library.read_bytes()
    plan = plan_write(library, [(sf.bar_ms(2), "")])
    journal = SpyJournal()
    with pytest.raises(TagWriteError, match="Schreibsperre"):
        apply_write(plan, tmp_path / "backups", journal=journal)
    assert library.read_bytes() == before and records(tmp_path / "backups") == [] and journal.calls == []


def test_a_library_write_on_a_foreign_machine_is_refused(library, tmp_path, monkeypatch):
    before = library.read_bytes()
    plan = plan_write(library, [(sf.bar_ms(2), "")])
    journal = SpyJournal()
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    with locks.write_lock(purpose="test"), pytest.raises(MachineNotAllowed):
        apply_write(plan, tmp_path / "backups", journal=journal)
    assert library.read_bytes() == before and records(tmp_path / "backups") == [] and journal.calls == []


def test_the_library_guard_is_case_insensitive_and_covers_the_default_library(library, tmp_path):
    assert tagwrite._in_library(library)
    if sys.platform == "win32":
        assert tagwrite._in_library(Path(str(library).upper()))
    assert tagwrite._in_library(paths.DEFAULT_LIBRARY_ROOT / "Techno" / "x.mp3")  # only a path check, nothing opened
    assert not tagwrite._in_library(tmp_path / "Libraryx" / "a.mp3")
    assert not tagwrite._in_library(tmp_path / "musik" / "a.mp3")


def test_the_guard_covers_the_music_folder_around_the_default_library(serato_mp3, tmp_path, monkeypatch):
    """Tool cues written into Music/Downloads without a ledger would enter the library unrecorded."""
    monkeypatch.setattr(paths, "DEFAULT_LIBRARY_ROOT", tmp_path / "Music" / "Library")
    download = serato_mp3("Music/Downloads/x.mp3", seconds=SECONDS)
    before = download.read_bytes()
    assert tagwrite._in_library(download) and not tagwrite._in_library(tmp_path / "Musik" / "x.mp3")
    with pytest.raises(TagWriteError, match="nur mit Ledger"):
        apply_write(plan_write(download, [(sf.bar_ms(2), "")]), tmp_path / "backups")
    assert download.read_bytes() == before and records(tmp_path / "backups") == []


def _extended(path: Path) -> Path:
    return Path("\\\\?\\" + str(path.resolve()))


def _admin_share(path: Path) -> Path:
    resolved = str(path.resolve())
    return Path(f"\\\\localhost\\{resolved[0]}$" + resolved[2:])


def _junction(target: Path, link: Path) -> Path:
    import _winapi

    _winapi.CreateJunction(str(target), str(link))
    return link


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path spellings")
@pytest.mark.parametrize("spelling", ["erweitert", "admin-freigabe", "verbindung", "kurzname"])
def test_every_spelling_of_a_library_path_is_guarded(library, tmp_path, spelling):
    """\\\\?\\ prefix, \\\\localhost\\C$ share, junction and 8.3 name all reach the library file."""
    if spelling == "erweitert":
        other = _extended(library)
    elif spelling == "admin-freigabe":
        other = _admin_share(library)
        if not other.exists():
            pytest.skip("no admin share \\\\localhost\\C$ here")
    elif spelling == "verbindung":
        other = _junction(tmp_path / "Library", tmp_path / "zur-bibliothek") / "Techno" / library.name
    else:
        buffer = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(library), buffer, len(buffer))
        if not buffer.value or Path(buffer.value).name == library.name:
            pytest.skip("no 8.3 names on this volume")
        other = Path(buffer.value)
    assert other.exists() and str(other) != str(library)
    assert tagwrite._in_library(other)
    before = library.read_bytes()
    with pytest.raises(TagWriteError, match="nur mit Ledger"):
        apply_write(plan_write(other, [(sf.bar_ms(2), "")]), tmp_path / "backups")
    assert library.read_bytes() == before


def test_files_outside_the_library_need_no_journal(prepared):
    record = apply_write(prepared.plan, prepared.backups)
    assert restore(record) is True


# ----------------------------------------------------------------------------- record /3 and /2


def test_record_v3_holds_tolerant_digest_beatgrid_and_run(prepared):
    p = prepared
    record = apply_write(p.plan, p.backups, run="20261122-101500")
    data = json.loads(record.read_text(encoding="utf-8"))
    assert data["format"] == V3 == tagwrite._RECORD_FORMAT
    parts = sf.split_file(p.before)  # independent splitter: ID3v2 | audio | APE | ID3v1
    assert parts.id3v1 and data["audio_tolerant"] == {"size": len(parts.audio), "sha256": parts.audio_sha256()}
    after_tag = p.before[len(parts.tag):]
    assert data["audio"] == {"size": len(after_tag), "sha256": hashlib.sha256(after_tag).hexdigest()}
    assert base64.b64decode(data["beatgrid_b64"]) == p.plan.beatgrid == read_geobs(p.path)[BEATGRID]
    assert data["run"] == "20261122-101500"
    assert data["cues"] == [{"slot": c.index, "pos_ms": c.position_ms, "name": c.name, "color": bytes(c.color).hex()}
                            for c in p.plan.cues]
    assert tagwrite._RECORD_FORMATS_READ == (V2, V3)


def test_record_without_run_stores_null(prepared):
    record = apply_write(prepared.plan, prepared.backups)
    assert json.loads(record.read_text(encoding="utf-8"))["run"] is None


def test_record_cues_reads_v2_and_v3(prepared):
    record = apply_write(prepared.plan, prepared.backups)
    assert record_cues(record) == prepared.plan.cues
    as_v2(record)
    assert record_cues(record) == prepared.plan.cues
    assert all(isinstance(cue, CueEntry) for cue in record_cues(record))


def test_v2_records_still_load_and_restore(prepared):
    p = prepared
    record = apply_write(p.plan, p.backups)
    as_v2(record)
    assert restore(record) is True and p.path.read_bytes() == p.before
    second = apply_write(plan_write(p.path, [(sf.bar_ms(3), "")], replace_existing=True), p.backups)
    as_v2(second)
    result = restore_tolerant(second)
    assert (result.identical, result.mode, result.kept) == (True, RESTORE_STRICT, ())
    assert p.path.read_bytes() == p.before


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(format="autocue-tagwrite-backup/9"),
        lambda d: d.pop("audio_tolerant"),
        lambda d: d.update(audio_tolerant={"size": 1, "sha256": "x"}),
        lambda d: d.pop("beatgrid_b64"),
        lambda d: d.update(run=5),
    ],
    ids=["format", "ohne-tolerant", "tolerant-kaputt", "ohne-beatgrid", "run-zahl"],
)
def test_broken_v3_records_are_tag_write_errors(prepared, change):
    record = apply_write(prepared.plan, prepared.backups)
    data = json.loads(record.read_text(encoding="utf-8"))
    change(data)
    record.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(TagWriteError, match="Sicherung"):
        record_cues(record)
    with pytest.raises(TagWriteError, match="Sicherung"):
        restore_tolerant(record)


BROKEN_CUES = [lambda d: d.pop("cues"), lambda d: d["cues"][0].update(color="cc00"), lambda d: d.update(cues=5)]


@pytest.mark.parametrize("change", BROKEN_CUES, ids=["ohne-cues", "farbe", "keine-liste"])
@pytest.mark.parametrize("fmt", ["v3", "v2"])
def test_a_broken_cues_field_only_stops_the_cue_level_undo(prepared, change, fmt):
    """The strict undo needs frames, audio, sizes and hashes only (as before /3): a hand-edited "cues" list
    no longer blocks restore() or the strict path of restore_tolerant; record_cues and the cue level refuse."""
    p = prepared
    record = apply_write(p.plan, p.backups)
    data = as_v2(record) if fmt == "v2" else json.loads(record.read_text(encoding="utf-8"))
    change(data)
    record.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(TagWriteError, match="Sicherung unlesbar.*Cues"):
        record_cues(record)
    assert restore(record) is True and p.path.read_bytes() == p.before
    second = apply_write(plan_write(p.path, [(sf.bar_ms(3), "")], replace_existing=True), p.backups)
    data = as_v2(second) if fmt == "v2" else json.loads(second.read_text(encoding="utf-8"))
    change(data)
    second.write_text(json.dumps(data), encoding="utf-8")
    assert restore_tolerant(second) == tagwrite.RestoreResult(True, RESTORE_STRICT, ())
    third = apply_write(plan_write(p.path, [(sf.bar_ms(3), "")], replace_existing=True), p.backups)
    data = as_v2(third) if fmt == "v2" else json.loads(third.read_text(encoding="utf-8"))
    change(data)
    third.write_text(json.dumps(data), encoding="utf-8")
    sf.set_id3v1(p.path, title="neu von Serato")  # forces the cue level
    changed = p.path.read_bytes()
    with pytest.raises(TagWriteError, match="Sicherung unlesbar.*Cues"):
        restore_tolerant(third)
    assert p.path.read_bytes() == changed


# ----------------------------------------------------------------------------- with the real ledger


@pytest.fixture
def ledger(tmp_path) -> Iterator[Ledger]:
    """A ledger under tmp_path, with the write lock of the test's state folder held."""
    with locks.write_lock(purpose="test"):
        yield Ledger(tmp_path / "ledger.jsonl")


def test_ledger_journal_records_planned_written_and_restored(prepared, ledger, monkeypatch):
    p = prepared
    monkeypatch.setattr("autocue.ledger.file_digests", lambda path: pytest.fail("the /3 record has the digest"))
    journal = LedgerJournal(ledger, run="20261122-101500", origin="cli", model=MODEL)
    record = apply_write(p.plan, p.backups, journal=journal, run="20261122-101500")
    planned, written = ledger.events()
    assert (planned.event, written.event, written.ref) == (PLANNED, WRITTEN, planned.id)
    tolerant = json.loads(record.read_text(encoding="utf-8"))["audio_tolerant"]
    assert planned.data["track"]["audio_tolerant"] == tolerant and planned.data["backup_record"] == str(record)
    assert ledger.entry_for_path(p.path).status == ENTRY_WRITTEN

    result = restore_tolerant(record, journal=journal)
    assert result.mode == RESTORE_STRICT and p.path.read_bytes() == p.before
    restored = ledger.events()[-1]
    assert (restored.event, restored.ref, restored.data["mode"], restored.data["kept"]) == (RESTORED, planned.id,
                                                                                            RESTORE_STRICT, [])


def test_ledger_journal_records_a_refused_write_as_failed(prepared, ledger):
    p = prepared
    journal = LedgerJournal(ledger, run="r", origin="cli", model=MODEL)

    def refuse() -> None:
        raise SeratoStartedError("Serato wurde gestartet")

    with pytest.raises(SeratoStartedError):
        apply_write(p.plan, p.backups, journal=journal, before_replace=refuse)
    planned, failed = ledger.events()
    assert failed.event == WRITE_FAILED and failed.ref == planned.id
    assert failed.data == {"error": "SeratoStartedError: Serato wurde gestartet", "file_unchanged": True}
    assert ledger.entries()[planned.id].status == ENTRY_FAILED
    assert_untouched(p)


def test_a_journal_without_the_write_lock_leaves_everything_untouched(prepared, tmp_path):
    p = prepared
    journal = LedgerJournal(Ledger(tmp_path / "ledger.jsonl"), run="r", origin="cli", model=MODEL)
    with pytest.raises(LedgerError):
        apply_write(p.plan, p.backups, journal=journal)
    assert_untouched(p)


# ----------------------------------------------------------------------------- undo: gate, lock and ledger first


@dataclass
class Journaled:
    """A write through a LedgerJournal into a tagged copy: the file, its record, the ledger, the bytes before."""

    path: Path
    record: Path
    ledger: Ledger
    before: bytes
    written: bytes

    def journal(self) -> LedgerJournal:
        return LedgerJournal(self.ledger, run="zurueck-1", origin="cli", model=MODEL)

    def unchanged(self, ledger_bytes: bytes) -> bool:
        return self.path.read_bytes() == self.written and self.ledger.path.read_bytes() == ledger_bytes


@pytest.fixture
def journaled(prepared, tmp_path) -> Journaled:
    p = prepared
    ledger = Ledger(tmp_path / "ledger.jsonl")
    with locks.write_lock(purpose="test"):
        record = apply_write(p.plan, p.backups, journal=LedgerJournal(ledger, run="r1", origin="cli", model=MODEL))
    return Journaled(p.path, record, ledger, p.before, p.path.read_bytes())


def test_an_undo_without_the_write_lock_is_refused_before_the_file_changes(journaled):
    """Before the fix the file was restored first and the ledger refused afterwards (nothing recorded)."""
    j = journaled
    ledger_bytes = j.ledger.path.read_bytes()
    with pytest.raises(LedgerError, match="Schreibsperre"):
        restore_tolerant(j.record, journal=j.journal())
    assert j.unchanged(ledger_bytes)


def test_an_undo_on_a_foreign_machine_is_refused_before_the_file_changes(journaled, monkeypatch):
    j = journaled
    ledger_bytes = j.ledger.path.read_bytes()
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    with locks.write_lock(purpose="test"), pytest.raises(MachineNotAllowed):
        restore_tolerant(j.record, journal=j.journal())
    assert j.unchanged(ledger_bytes)


def test_an_undo_with_a_damaged_ledger_is_refused_before_the_file_changes(journaled):
    j = journaled
    lines = j.ledger.path.read_bytes().split(b"\n")
    damaged = b"\n".join([b"kaputt", *lines])
    j.ledger.path.write_bytes(damaged)
    with locks.write_lock(purpose="test"), pytest.raises(LedgerCorrupt):
        restore_tolerant(j.record, journal=j.journal())
    assert j.unchanged(damaged)


@pytest.mark.parametrize("journal", [False, True], ids=["ohne-journal", "mit-journal"])
def test_a_library_undo_on_a_foreign_machine_is_refused(library, tmp_path, monkeypatch, journal):
    """restore() and restore_tolerant() of a library file: the machine gate first, even without a journal."""
    plan = plan_write(library, [(sf.bar_ms(2), "")])
    with locks.write_lock(purpose="test"):
        record = apply_write(plan, tmp_path / "backups", journal=SpyJournal())
    written = library.read_bytes()
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    spy = SpyJournal()
    with pytest.raises(MachineNotAllowed):
        restore(record)
    with locks.write_lock(purpose="test"), pytest.raises(MachineNotAllowed):
        restore_tolerant(record, journal=spy if journal else None)
    assert library.read_bytes() == written and spy.calls == []
    monkeypatch.setenv(MACHINE_ENV, "STUDIOPC")
    assert restore(record) is True  # on the PC the legacy undo (today's zurueck) still works without the lock


@pytest.mark.parametrize("journal", [False, True], ids=["ohne-journal", "stub-journal"])
def test_a_library_undo_needs_the_write_lock_whatever_the_journal(library, tmp_path, journal):
    """restore_tolerant of a library file checks gate and lock itself, like apply_write (a stub journal without
    check_ready, or none, must not open the way); restore() stays the lock-free undo of today's zurueck."""
    plan = plan_write(library, [(sf.bar_ms(2), "")])
    with locks.write_lock(purpose="test"):
        record = apply_write(plan, tmp_path / "backups", journal=SpyJournal())
    written = library.read_bytes()
    spy = SpyJournal()
    with pytest.raises(TagWriteError, match="Schreibsperre"):
        restore_tolerant(record, journal=spy if journal else None)
    assert library.read_bytes() == written and spy.calls == []
    with locks.write_lock(purpose="test"):
        assert restore_tolerant(record, journal=spy if journal else None).mode == RESTORE_STRICT
    assert library.read_bytes() != written


@pytest.mark.parametrize("serato", [False, True], ids=["strikt", "cue-ebene"])
def test_before_replace_of_an_undo_runs_right_before_the_replace(journaled, monkeypatch, serato):
    j = journaled
    if serato:
        sf.set_id3v1(j.path, title="neu von Serato")  # the cue-level path
        j.written = j.path.read_bytes()
    ledger_bytes = j.ledger.path.read_bytes()
    replaced: list[Path] = []
    real_replace = os.replace

    def spy_replace(src, dst, *args, **kwargs):
        if Path(dst) == j.path:
            replaced.append(Path(dst))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(tagwrite.os, "replace", spy_replace)

    def refuse() -> None:
        assert replaced == []
        raise SeratoStartedError("Serato wurde gestartet")

    with locks.write_lock(purpose="test"):
        with pytest.raises(SeratoStartedError):
            restore_tolerant(j.record, journal=j.journal(), before_replace=refuse)
        assert j.unchanged(ledger_bytes) and leftovers(j.path.parent) == []
        checked: list[str] = []
        result = restore_tolerant(j.record, journal=j.journal(), before_replace=lambda: checked.append("ok"))
    assert checked == ["ok"] and replaced == [j.path]
    assert result.mode == (tagwrite.RESTORE_CUE_LEVEL if serato else RESTORE_STRICT)


def test_an_undo_whose_ledger_event_was_lost_is_recorded_by_the_next_undo(journaled):
    """The undo replaced the file and died before its restored event; a second undo closes the gap."""
    j = journaled
    assert restore(j.record) is True  # the file is restored, the ledger knows nothing of it
    planned = j.ledger.events()[0]
    with locks.write_lock(purpose="test"):
        with pytest.raises(AlreadyRestoredError):
            restore_tolerant(j.record, journal=j.journal())
        restored = j.ledger.events()[-1]
        assert (restored.event, restored.ref, restored.data["mode"], restored.data["kept"]) == (
            RESTORED, planned.id, tagwrite.RESTORE_ALREADY, [])
        count = len(j.ledger.events())
        with pytest.raises(AlreadyRestoredError):  # once is enough
            restore_tolerant(j.record, journal=j.journal())
    assert len(j.ledger.events()) == count
    entry = Ledger(j.ledger.path).entry_for_path(j.path)
    assert entry.id == planned.id and entry.status == ENTRY_WRITTEN and entry.restored == restored


class _DiskFull(LedgerJournal):
    """journal.written fails (disk full, a file held by a virus scanner): like a kill after os.replace."""

    def written(self, planned_id: str, path: Path) -> None:
        raise LedgerError("Ledger nicht beschreibbar: Datenträger voll")


@pytest.mark.parametrize("serato", [False, True], ids=["strikt", "cue-ebene"])
def test_an_undone_write_without_outcome_stays_written_and_restored(prepared, tmp_path, serato):
    """Before the fix the entry read as failed after the undo: entry_for_path None, the pass saw nothing."""
    p = prepared
    ledger = Ledger(tmp_path / "ledger.jsonl")
    with locks.write_lock(purpose="test"):
        with pytest.raises(LedgerError, match="voll"):
            apply_write(p.plan, p.backups, journal=_DiskFull(ledger, run="r1", origin="cli", model=MODEL))
        (record,) = records(p.backups)
        (planned,) = ledger.events()
        assert ledger.entries()[planned.id].status == ENTRY_WRITTEN  # decided from the file
        if serato:
            sf.set_id3v1(p.path, title="neu von Serato")
        result = restore_tolerant(record, journal=LedgerJournal(ledger, run="z1", origin="cli", model=MODEL))
    assert result.mode == (tagwrite.RESTORE_CUE_LEVEL if serato else RESTORE_STRICT)
    _, written, restored = ledger.events()
    assert (written.event, written.ref, written.run) == (WRITTEN, planned.id, "r1")
    assert written.data == {"file": None, "verified": "restore", "resolved_from_file": True}
    assert (restored.event, restored.ref, restored.run) == (RESTORED, planned.id, "z1")
    fresh = Ledger(ledger.path)
    entry = fresh.entry_for_path(p.path)
    assert entry is not None and entry.id == planned.id and entry.status == ENTRY_WRITTEN
    assert entry.restored == restored
    passed = corrections.run_pass(fresh, library_root=tmp_path / "Library", append=False)
    assert passed.counts["zurueckgenommen"] == 1 and [d.status for d in passed.diffs] == ["zurueckgenommen"]


# ----------------------------------------------------------------------------- ID3 version of rewritten tags


def _date_frames(version: int) -> list:
    """Date frames as a correct tagger writes them: ID3v2.3 TYER/TDAT/TORY, ID3v2.4 TDRC/TDOR."""
    if version == 3:
        return [TYER(encoding=1, text="2019"), TDAT(encoding=1, text="0605"), TORY(encoding=1, text="2018")]
    return [TDRC(encoding=3, text="2019-05-06"), TDOR(encoding=3, text="2018")]


@pytest.mark.parametrize("version", [3, 4])
def test_rewriting_keeps_the_id3_version_and_never_adds_v24_frames(serato_mp3, tmp_path, version):
    """tagwrite never saves through mutagen: a v2.3 tag stays v2.3 without TDRC/TDOR, frames keep their bytes."""
    path = serato_mp3("musik/datum.mp3", seconds=SECONDS, version=version, frames=_date_frames(version), id3v1=True)
    before = path.read_bytes()
    version_before, ids_before = frame_ids(before)
    assert version_before == version
    if version == 3:
        assert {"TYER", "TDAT", "TORY"} <= set(ids_before) and not V24_ONLY & set(ids_before)
    plan = plan_write(path, [(sf.bar_ms(2), ""), (sf.bar_ms(8), "last 32")])
    record = apply_write(plan, tmp_path / "backups")
    written = path.read_bytes()
    version_after, ids_after = frame_ids(written)
    assert version_after == version
    assert [i for i in ids_after if i != "GEOB"] == [i for i in ids_before if i != "GEOB"]
    assert raw_frames(written) == raw_frames(before)  # every non-marker frame byte for byte
    if version == 3:
        assert not V24_ONLY & set(ids_after)
    stored = ID3(path, translate=False)  # as stored, without mutagen's upgrade to v2.4 on load
    assert stored.version[:2] == (2, version)
    assert ("TYER" in stored) == (version == 3) and ("TDRC" in stored) == (version == 4)
    assert read_geobs(path)[MARKERS2] == plan.new_markers2  # mutagen reads the new GEOBs: sized for this version

    sf.set_id3v1(path, title="neu von Serato")  # forces the cue-level undo, which rewrites the tag as well
    result = restore_tolerant(record)
    assert result.mode == tagwrite.RESTORE_CUE_LEVEL and result.kept == (tagwrite.KEPT_ID3V1,)
    restored = path.read_bytes()
    assert frame_ids(restored)[0] == version and raw_frames(restored) == raw_frames(before)
    assert {d: read_geobs(path).get(d) for d in MARKER_FRAMES} == plan.old_frames()


def test_a_v23_tag_that_already_holds_v24_frames_is_kept_as_it_is(serato_mp3, tmp_path):
    """The trap (mutagen saving TDRC into a v2.3 tag without update_to_v23) is not tagwrite's: such
    frames are neither created nor converted, the file only gets its cues (many library tags hold
    RVA2 or TDRL in v2.3; tagwrite leaves those bytes alone as well)."""
    path = serato_mp3("musik/falle.mp3", seconds=SECONDS, version=3, frames=_date_frames(4))
    before = path.read_bytes()
    assert frame_ids(before)[0] == 3 and {"TDRC", "TDOR"} <= set(frame_ids(before)[1])  # built with the trap
    record = apply_write(plan_write(path, [(sf.bar_ms(2), "")]), tmp_path / "backups")
    after = path.read_bytes()
    assert frame_ids(after)[0] == 3 and raw_frames(after) == raw_frames(before)
    assert restore(record) is True and path.read_bytes() == before
