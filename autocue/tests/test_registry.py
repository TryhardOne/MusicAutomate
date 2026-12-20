"""Tests of autocue.registry and the "modell" command.

Every test works in its own state folder (conftest); the factory model is a fake production
in tmp_path (registry.FACTORY_DIR is pointed at it), and its bytes are compared after every
test, so no registry operation may touch the factory directory.
"""

import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from autocue import cli, locks, paths, registry, state
from autocue.commands import modell
from autocue.folds import FoldAssignment, write_folds
from autocue.library import CueRecord, GridMarkers, TrackRecord, write_index
from autocue.locks import LockBusyError
from autocue.paths import FOLDS_PATH, INDEX_PATH, PROJECT_ROOT
from autocue.state import MACHINE_ENV, MachineNotAllowed
from fake_cue_model import write_production

V1, V2, V3 = "v-20270301-0310", "v-20270401-0400", "v-20270501-0500"
FACTORY_META = {"created": "2026-11-16T02:00:00", "n_train_tracks": 2500, "cv_exact": {"precision": 0.76, "recall": 0.83, "f1": 0.794}}
REAL_FACTORY_DIR = registry.FACTORY_DIR  # before any fixture points it at a fake
REAL_OPEN_LEDGER = modell._open_ledger


def snapshot(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture(autouse=True)
def factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A fake factory production; after the test its bytes must be exactly as before."""
    folder = write_production(tmp_path / "werk", **FACTORY_META)
    monkeypatch.setattr(registry, "FACTORY_DIR", folder)
    before = snapshot(folder)
    yield folder
    assert snapshot(folder) == before, "the factory directory changed"
    assert sorted(p.name for p in folder.parent.iterdir() if p.name.startswith("werk")) == ["werk"]


def add_version(version_id: str, status: str = registry.ACCEPTED, *, model: bool = True, gain: float = 2.0, **meta) -> Path:
    """Stage (a FakeCueModel production when model) and commit version_id; returns its folder."""
    stage = registry.stage_dir(version_id)
    if model:
        write_production(stage, gain=gain)
    else:
        stage.mkdir(parents=True)
    registry.commit(version_id, {"status": status, "parent": registry.FACTORY_VERSION, "n_train": 10, **meta})
    return registry.version_dir(version_id)


class FakeLedger:
    """Records appends; like the real ledger it needs the write lock and the machine gate."""

    def __init__(self, fail: BaseException | None = None) -> None:
        self.events: list[tuple[str, str, dict]] = []
        self.fail = fail
        self.appended = 0
        self.mirrored = 0  # mirror_now calls

    def append(self, event: str, *, origin: str, run: str | None = None, ref: str | None = None, **data) -> None:
        assert locks.write_lock_held(), "append without the write lock"
        state.require_machine()
        if self.fail is not None:
            raise self.fail
        self.events.append((event, origin, data))
        self.appended += 1

    def mirror_now(self) -> None:
        self.mirrored += 1


def pointer() -> dict | None:
    path = registry.pointer_path()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ----------------------------------------------------------------------------- versions


def test_no_pointer_means_the_factory(factory, state_dir):
    ref = registry.current()
    assert (ref.id, ref.path, ref.status) == (registry.FACTORY_VERSION, factory, registry.FACTORY)
    assert (ref.created, ref.n_train, ref.cv_exact) == ("2026-11-16T02:00:00", 2500, FACTORY_META["cv_exact"])
    assert registry.resolve_production_dir() == (factory, registry.FACTORY_VERSION, None)
    assert registry.list_versions() == [ref]
    assert registry.active().pointer is None and registry.active().warning is None
    assert not state_dir.exists()  # reading creates nothing


def test_the_real_factory_is_models_production():
    """models/production below the data root (the old project folder on STUDIOPC), never in the code folder."""
    assert REAL_FACTORY_DIR == paths.DATA_ROOT / "models" / "production" == paths.PRODUCTION_DIR
    assert not REAL_FACTORY_DIR.is_relative_to(PROJECT_ROOT)
    assert registry.FACTORY_VERSION == "werk-20261116"


def test_new_version_id_and_id_checks():
    assert registry.new_version_id(datetime(2027, 3, 1, 3, 10, 59)) == V1
    assert registry.is_version_id(registry.new_version_id())
    for bad in (registry.FACTORY_VERSION, "../v-20270301-0310", "v-2027031-0310", "v-20270301-0310/..", "", "V-20270301-0310"):
        assert not registry.is_version_id(bad)
        with pytest.raises(registry.VersionError, match="Ungültige Modellversion"):
            registry.version_dir(bad)


def test_commit_creates_the_version_and_lists_it(state_dir):
    folder = add_version(V2, cv_exact={"f1": 0.8}, train_run="20270401-020000")
    add_version(V1, created="2027-03-01T03:10:00+01:00")
    assert folder == state_dir / "models" / V2 and not registry.stage_dir(V2).exists()
    document = json.loads((folder / registry.VERSION_FILE).read_text(encoding="utf-8"))
    assert list(document)[:4] == ["format", "id", "status", "created"]
    assert (document["format"], document["id"], document["status"]) == (registry.VERSION_FORMAT, V2, "accepted")
    assert document["train_run"] == "20270401-020000" and datetime.fromisoformat(document["created"]).tzinfo is not None
    assert [ref.id for ref in registry.list_versions()] == [registry.FACTORY_VERSION, V1, V2]
    ref = registry.read_version(V2)
    assert (ref.status, ref.parent, ref.n_train, ref.cv_exact, ref.path) == ("accepted", registry.FACTORY_VERSION, 10, {"f1": 0.8}, folder)
    assert registry.read_version(V1).created == "2027-03-01T03:10:00+01:00"
    assert registry.current().id == registry.FACTORY_VERSION  # commit does not switch


def test_commit_refuses_an_existing_id_and_keeps_it(state_dir):
    folder = add_version(V1)
    before = snapshot(folder)
    write_production(registry.stage_dir(V1), gain=9.0)
    with pytest.raises(registry.VersionError, match="gibt es schon"):
        registry.commit(V1, {"status": "accepted"})
    assert snapshot(folder) == before and registry.stage_dir(V1).is_dir()


@pytest.mark.parametrize(
    "version_id, meta, model, error, match",
    [
        (V1, {"status": "accepted"}, False, registry.VersionError, "unvollständig"),
        (V1, {"status": "gibt_es_nicht"}, True, ValueError, "status"),
        (V1, {"id": V2}, True, ValueError, "format/id"),
        (V1, {"format": "autocue-version/9"}, True, ValueError, "format/id"),
        (registry.FACTORY_VERSION, {}, True, registry.VersionError, "Ungültige Modellversion"),
    ],
    ids=["ohne-modell", "status", "id", "format", "werk"],
)
def test_commit_refuses_bad_input(version_id, meta, model, error, match):
    if registry.is_version_id(version_id):
        stage = registry.stage_dir(version_id)
        write_production(stage) if model else stage.mkdir(parents=True)
    with pytest.raises(error, match=match):
        registry.commit(version_id, meta)
    assert [ref.id for ref in registry.list_versions()] == [registry.FACTORY_VERSION]


def test_commit_without_a_stage_and_rejected_versions_without_a_model():
    with pytest.raises(registry.VersionError, match="Nichts zu übernehmen"):
        registry.commit(V1, {})
    add_version(V1, registry.REJECTED, model=False)
    assert registry.read_version(V1).status == "rejected"


def test_listing_skips_folders_that_are_no_versions(state_dir):
    add_version(V1)
    models = state_dir / "models"
    (models / V2).mkdir()  # no version.json
    (models / V3).mkdir()
    (models / V3 / registry.VERSION_FILE).write_text("{kaputt", encoding="utf-8")
    (models / "anderes").mkdir()
    write_production(registry.stage_dir("v-20270601-0600"))  # staged, not committed
    assert [ref.id for ref in registry.list_versions()] == [registry.FACTORY_VERSION, V1]


# ----------------------------------------------------------------------------- pointer and switch


def test_switch_writes_the_pointer_and_the_previous_version(state_dir):
    one, two = add_version(V1), add_version(V2)
    assert registry.switch(V1, reason="gate", ledger=None).id == V1
    document = pointer()
    assert set(document) == {"format", "version", "path", "previous", "switched", "reason"}
    assert (document["format"], document["version"], document["path"]) == (registry.CURRENT_FORMAT, V1, str(one))
    assert (document["previous"], document["reason"]) == (registry.FACTORY_VERSION, "gate")
    assert datetime.fromisoformat(document["switched"]).tzinfo is not None
    assert registry.current().id == V1 and registry.resolve_production_dir() == (one, V1, None)
    registry.switch(V2, reason="verwenden", ledger=None)
    assert (pointer()["version"], pointer()["previous"]) == (V2, V1)
    assert registry.resolve_production_dir() == (two, V2, None)


def test_switching_to_the_active_version_changes_nothing():
    add_version(V1)
    registry.switch(registry.FACTORY_VERSION, reason="verwenden", ledger=None)
    assert pointer() is None  # the factory was active already: no pointer written
    registry.switch(V1, reason="gate", ledger=None)
    before = registry.pointer_path().read_bytes()
    ledger = FakeLedger()
    assert registry.switch(V1, reason="nochmal", ledger=ledger).id == V1
    assert registry.pointer_path().read_bytes() == before and ledger.events == []


def test_the_pointer_path_is_information_only(state_dir, tmp_path, monkeypatch):
    add_version(V1)
    registry.switch(V1, reason="gate", ledger=None)
    moved = tmp_path / "umgezogen"
    os.replace(state_dir, moved)
    monkeypatch.setenv("AUTOCUE_STATE_DIR", str(moved))
    assert registry.resolve_production_dir() == (moved / "models" / V1, V1, None)


def test_switch_is_atomic(monkeypatch):
    add_version(V1), add_version(V2)
    registry.switch(V1, reason="gate", ledger=None)
    before = registry.pointer_path().read_bytes()

    def crash(src, dst):
        raise OSError("Absturz vor os.replace")

    with monkeypatch.context() as patch:
        patch.setattr(state.os, "replace", crash)
        with pytest.raises(OSError, match="Absturz"):
            registry.switch(V2, reason="gate", ledger=None)
    assert registry.pointer_path().read_bytes() == before
    assert sorted(p.name for p in registry.pointer_path().parent.iterdir()) == [registry.CURRENT_FILE, V1, V2]  # no temp file
    assert registry.current().id == V1


@pytest.mark.parametrize(
    "damage, match",
    [
        (lambda: registry.pointer_path().write_text("{kaputt", encoding="utf-8"), "beschädigt"),
        (lambda: registry.pointer_path().write_text('{"format": "x/1", "version": "v-20270301-0310"}', encoding="utf-8"), "kein Modellzeiger"),
        (lambda: _edit_pointer(version=12), "beschädigt"),
        (lambda: _edit_pointer(version="v-20991231-2359"), "gibt es nicht"),
        (lambda: _edit_pointer(version="..\\..\\boese"), "Ungültige Modellversion"),
        (lambda: _remove(registry.version_dir(V1) / "model"), "unvollständig"),
        (lambda: _remove(registry.version_dir(V1) / registry.VERSION_FILE), "keine Modellversion"),
        (lambda: _set_status(V1, "rejected"), "abgelehnt"),
    ],
    ids=["json", "format", "typ", "unbekannt", "pfad", "ohne-modell", "ohne-version-json", "abgelehnt"],
)
def test_a_broken_pointer_means_the_factory_with_a_warning(factory, damage, match):
    add_version(V1)
    registry.switch(V1, reason="gate", ledger=None)
    damage()
    resolved = registry.active()
    assert resolved.ref.id == registry.FACTORY_VERSION and registry.current().path == factory
    directory, version, warning = registry.resolve_production_dir()
    assert (directory, version) == (factory, registry.FACTORY_VERSION)
    assert warning == resolved.warning and "es gilt das Werksmodell werk-20261116" in warning
    assert match in warning


def _edit_pointer(**changes) -> None:
    document = pointer()
    document.update(changes)
    registry.pointer_path().write_text(json.dumps(document), encoding="utf-8")


def _remove(path: Path) -> None:
    import shutil

    shutil.rmtree(path) if path.is_dir() else path.unlink()


def _set_status(version_id: str, status: str) -> None:
    path = registry.version_dir(version_id) / registry.VERSION_FILE
    document = json.loads(path.read_text(encoding="utf-8"))
    document["status"] = status
    path.write_text(json.dumps(document), encoding="utf-8")


def test_switching_repairs_a_broken_pointer():
    add_version(V1)
    registry.switch(V1, reason="gate", ledger=None)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    registry.switch(registry.FACTORY_VERSION, reason="verwenden", ledger=None)
    assert pointer()["version"] == registry.FACTORY_VERSION and registry.active().warning is None


@pytest.mark.parametrize("status", [registry.REJECTED, registry.CANDIDATE])
def test_switch_refuses_versions_proposals_may_not_use(status):
    add_version(V1)
    add_version(V2, status)
    registry.switch(V1, reason="gate", ledger=None)
    before = registry.pointer_path().read_bytes()
    for version_id, match in ((V2, "nicht übernommen"), (V3, "gibt es nicht"), ("v-1", "Ungültige"), ("../" + V1, "Ungültige")):
        with pytest.raises(registry.VersionError, match=match):
            registry.switch(version_id, reason="verwenden", ledger=None)
    _remove(registry.version_dir(V1) / "model")
    with pytest.raises(registry.VersionError, match="unvollständig"):
        registry.switch(V1, reason="verwenden", ledger=None)
    assert registry.pointer_path().read_bytes() == before


def test_rollback_goes_to_the_previous_version_and_back():
    with pytest.raises(registry.VersionError, match="Kein vorheriges Modell"):
        registry.rollback(ledger=None)
    add_version(V1), add_version(V2)
    registry.switch(V1, reason="gate", ledger=None)
    registry.switch(V2, reason="gate", ledger=None)
    assert registry.rollback(ledger=None).id == V1
    assert (pointer()["version"], pointer()["previous"], pointer()["reason"]) == (V1, V2, "zurueck")
    assert registry.rollback(ledger=None).id == V2
    registry.switch(registry.FACTORY_VERSION, reason="verwenden", ledger=None)
    assert registry.rollback_target() == V2
    assert registry.rollback(ledger=None).id == V2 and registry.rollback(ledger=None).id == registry.FACTORY_VERSION
    assert registry.resolve_production_dir() == (registry.factory_dir(), registry.FACTORY_VERSION, None)


def test_rollback_with_a_broken_pointer_is_a_registry_error():
    add_version(V1)
    registry.switch(V1, reason="gate", ledger=None)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    with pytest.raises(registry.RegistryError, match="beschädigt") as caught:
        registry.rollback(ledger=None)
    assert not isinstance(caught.value, registry.VersionError)
    assert isinstance(caught.value, state.StateError)  # exit code 6 through exit_for


# ----------------------------------------------------------------------------- switch with a ledger


def test_switch_with_a_ledger_records_the_event_under_the_write_lock():
    folder = add_version(V1)
    ledger = FakeLedger()
    registry.switch(V1, reason="gate", ledger=ledger, origin="lernen")
    assert ledger.events == [
        ("model_switched", "lernen", {"version": V1, "previous": registry.FACTORY_VERSION, "reason": "gate", "path": str(folder)})
    ]
    registry.rollback(ledger=ledger)
    assert ledger.events[-1][0] == "model_switched" and ledger.events[-1][1] == "cli"
    assert ledger.events[-1][2]["version"] == registry.FACTORY_VERSION and ledger.events[-1][2]["previous"] == V1
    assert not locks.write_lock_held()


def test_switch_inside_a_held_write_lock():
    add_version(V1)
    ledger = FakeLedger()
    with locks.write_lock(purpose="test"):
        registry.switch(V1, reason="gate", ledger=ledger)
        assert locks.write_lock_held()
    assert len(ledger.events) == 1 and registry.current().id == V1


def test_a_foreign_machine_may_not_switch(monkeypatch):
    add_version(V1)
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    ledger = FakeLedger()
    with pytest.raises(MachineNotAllowed):
        registry.switch(V1, reason="gate", ledger=ledger)
    assert pointer() is None and ledger.events == []


@pytest.mark.parametrize("before_switch", [False, True], ids=["ohne-zeiger", "mit-zeiger"])
def test_a_failed_ledger_append_restores_the_old_pointer(before_switch):
    add_version(V1), add_version(V2)
    if before_switch:
        registry.switch(V1, reason="gate", ledger=None)
    before = registry.pointer_path().read_bytes() if before_switch else None
    with pytest.raises(RuntimeError, match="Ledger kaputt"):
        registry.switch(V2, reason="gate", ledger=FakeLedger(fail=RuntimeError("Ledger kaputt")))
    if before_switch:
        assert registry.pointer_path().read_bytes() == before
    else:
        assert not registry.pointer_path().exists()


CHILD = """
import sys, time
from autocue import locks
lock = locks.write_lock(purpose="kindprozess").acquire()
print("gesperrt", flush=True)
time.sleep(60)
"""


def test_a_busy_write_lock_refuses_the_switch(monkeypatch):
    add_version(V1)
    monkeypatch.setattr(registry, "LOCK_TIMEOUT_S", 0.0)
    child = subprocess.Popen([sys.executable, "-c", CHILD], cwd=PROJECT_ROOT, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "gesperrt"
        ledger = FakeLedger()
        with pytest.raises(LockBusyError, match="kindprozess"):
            registry.switch(V1, reason="gate", ledger=ledger)
        assert pointer() is None and ledger.events == []
    finally:
        child.kill()
        child.wait(timeout=30)
        child.stdout.close()


# ----------------------------------------------------------------------------- prune


def _ago(days: float) -> str:
    return (datetime.now().astimezone() - timedelta(days=days)).isoformat(timespec="seconds")


def test_prune_keeps_factory_current_previous_and_the_newest_accepted(factory):
    accepted = [f"v-2027010{i}-0100" for i in range(1, 8)]  # v1 (oldest) .. v7
    for version_id in accepted:
        add_version(version_id, created=_ago(60))
    add_version("v-20270201-0100", registry.REJECTED, model=False, created=_ago(31))
    add_version("v-20270202-0100", registry.REJECTED, model=False, created=_ago(29))
    add_version("v-20270203-0100", registry.CANDIDATE, created=_ago(40))
    add_version("v-20270204-0100", registry.REJECTED, model=False, created="kein Datum")
    registry.switch(accepted[0], reason="gate", ledger=None)
    registry.switch(accepted[1], reason="gate", ledger=None)  # current v2, previous v1
    deleted = registry.prune(keep_accepted=3, rejected_days=30)
    assert deleted == sorted([accepted[2], accepted[3], "v-20270201-0100", "v-20270203-0100"])
    kept = [ref.id for ref in registry.list_versions()]
    assert kept == [registry.FACTORY_VERSION, accepted[0], accepted[1], *accepted[4:], "v-20270202-0100", "v-20270204-0100"]
    assert registry.prune(keep_accepted=3, rejected_days=30) == []
    assert registry.prune(keep_accepted=0, rejected_days=0) == [*accepted[4:], "v-20270202-0100"]
    assert [ref.id for ref in registry.list_versions()] == [registry.FACTORY_VERSION, accepted[0], accepted[1], "v-20270204-0100"]
    assert registry.current().id == accepted[1] and registry.rollback_target() == accepted[0]


def test_prune_does_nothing_while_the_pointer_is_broken():
    add_version(V1), add_version(V2), add_version(V3)
    registry.switch(V3, reason="gate", ledger=None)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    assert registry.prune(keep_accepted=0, rejected_days=0) == []
    assert len(registry.list_versions()) == 4


def test_prune_without_a_pointer_protects_only_the_newest():
    add_version(V1), add_version(V2)
    assert registry.prune(keep_accepted=1) == [V1]
    assert registry.prune(keep_accepted=0) == [V2]
    assert registry.list_versions() == [registry.factory_ref()]


# ----------------------------------------------------------------------------- training manifest


def test_training_manifest_of_a_trained_version():
    entries = [{"id": "a1", "fold": 0, "origin": "hand", "fingerprint": "x"}, {"id": "b2", "fold": 3, "origin": "korrigiert", "fingerprint": "y"}]
    stage = registry.stage_dir(V1)
    write_production(stage)
    (stage / registry.MANIFEST_FILE).write_text("".join(json.dumps(e) + "\n" for e in entries) + "\n", encoding="utf-8")
    ref = registry.commit(V1, {})
    assert registry.training_manifest(ref) == entries
    (ref.path / registry.MANIFEST_FILE).write_text('{"id": "a1"}\n{kaputt\n', encoding="utf-8")
    with pytest.raises(registry.RegistryError, match="Zeile 2"):
        registry.training_manifest(ref)
    (ref.path / registry.MANIFEST_FILE).unlink()
    with pytest.raises(registry.RegistryError, match="fehlt"):
        registry.training_manifest(ref)


def _record(rel_path: str, cues: list[tuple[int, str]], cluster: str = "techno") -> TrackRecord:
    from autocue.library import track_id

    cue_records = [CueRecord(slot, pos_ms, name, "cc0000", "none" if not name else name.replace(" ", "")) for slot, (pos_ms, name) in enumerate(cues)]
    return TrackRecord(
        track_id(rel_path), f"C:/Lib/{rel_path}", rel_path, rel_path.split("/")[0], cluster, None, None, 200.0, 1, 0.0,
        GridMarkers([0.0], [], 128.0), True, True, True, True, cue_records, None,
    )


@pytest.fixture
def frozen_sources(tmp_path: Path, factory: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, list[TrackRecord]]:
    """A tiny folds.json + index.jsonl in tmp_path, registered as the frozen reference files."""
    records = [
        _record("Techno/A - B.mp3", [(1000, ""), (5000, "last 32")]),
        _record("House/C - D.mp3", [(2000, "")], "house"),
        _record("Hardcore/E - F.mp3", [(3000, ""), (4000, ""), (9000, "last 16")], "hardcore"),
        _record("Neu/ohne Fold.mp3", [(1000, "")], "other"),  # in the index, not in folds.json
    ]
    folds = {records[0].id: 2, records[1].id: -1, records[2].id: 0}
    groups = {records[0].id: "a|b", records[1].id: "c|d", records[2].id: "e|f"}
    folds_path, index_path = tmp_path / "ref" / "folds.json", tmp_path / "ref" / "index.jsonl"
    write_folds(FoldAssignment(folds, groups), folds_path)
    write_index(records, index_path)
    monkeypatch.setitem(state.FROZEN_FILES, "data/folds.json", folds_path)
    monkeypatch.setitem(state.FROZEN_FILES, "data/index.jsonl", index_path)
    monkeypatch.setitem(state.FROZEN_FILES, "models/production/production.json", factory / registry.PRODUCTION_FILE)
    return folds_path, index_path, records


def test_factory_manifest_is_derived_from_the_frozen_files(frozen_sources, state_dir):
    folds_path, _, records = frozen_sources
    fingerprint = lambda record: "|".join(f"{c.pos_ms}:{c.name}" for c in record.cues)  # noqa: E731
    entries = registry.training_manifest(registry.factory_ref(), fingerprint=fingerprint)
    by_id = {r.id: r for r in records}
    assert [e["id"] for e in entries] == sorted([records[0].id, records[1].id, records[2].id])
    for entry in entries:
        record = by_id[entry["id"]]
        assert set(entry) == {"id", "rel_path", "fold", "group", "cluster", "origin", "fingerprint"}
        assert (entry["rel_path"], entry["cluster"], entry["origin"]) == (record.rel_path, record.genre_cluster, "hand")
        assert entry["fingerprint"] == fingerprint(record)
    assert {e["rel_path"]: e["fold"] for e in entries} == {"Techno/A - B.mp3": 2, "House/C - D.mp3": -1, "Hardcore/E - F.mp3": 0}
    frozen = json.loads((state_dir / "frozen.json").read_text(encoding="utf-8"))
    assert set(frozen["files"]) == set(state.FROZEN_FILES)  # recorded on first use, every frozen file
    assert registry.training_manifest(registry.current(), fingerprint=fingerprint) == entries  # deterministic
    assert not (state_dir / "models").exists()  # nothing cached or written for the factory

    folds_path.write_text(folds_path.read_text(encoding="utf-8").replace('"seed"', '"seed" '), encoding="utf-8")
    with pytest.raises(registry.RegistryError, match="data/folds.json \\(geaendert\\)"):
        registry.training_manifest(registry.factory_ref(), fingerprint=fingerprint)


def test_factory_manifest_needs_every_folds_id_in_the_index(frozen_sources, tmp_path):
    _, index_path, records = frozen_sources
    write_index(records[1:], index_path)
    state.frozen_path().unlink(missing_ok=True)
    with pytest.raises(registry.RegistryError, match=f"Track {records[0].id} .* fehlt im Index"):
        registry.factory_manifest(fingerprint=lambda record: "x")


BAR_MS = 1875  # one bar of _record's grid: 128 bpm, first marker at 0 s


def test_label_fingerprint_is_the_fingerprint_of_the_training_target():
    """What training learns ({bar: class} of dataset.label_cues on the record's grid), as corrections compares it."""
    ledger = pytest.importorskip("autocue.ledger")
    record = _record("Techno/A - B.mp3", [(1 * BAR_MS, ""), (4 * BAR_MS, "last 32")])
    assert registry.label_fingerprint(record) == ledger.cue_fingerprint([(4, "last32"), (1, "none")])
    record.cues[0].name, record.cues[0].color, record.cues[0].pos_ms = "skip1", "00cc00", BAR_MS + 10  # same target
    assert registry.label_fingerprint(record) == ledger.cue_fingerprint([(1, "none"), (4, "last32")])
    record.cues.append(CueRecord(2, BAR_MS + 30, "", "cc0000", "none"))  # a second cue on bar 1 is not learned
    assert registry.label_fingerprint(record) == ledger.cue_fingerprint([(1, "none"), (4, "last32")])
    record.cues[1].pos_ms = 5 * BAR_MS
    assert registry.label_fingerprint(record) == ledger.cue_fingerprint([(1, "none"), (5, "last32")])
    record.cues[1].pos_ms = 5 * BAR_MS + 300  # off its bar line: training no longer learns it
    assert registry.label_fingerprint(record) == ledger.cue_fingerprint([(1, "none")])


def test_label_fingerprint_without_a_grid_uses_the_stored_bars():
    ledger = pytest.importorskip("autocue.ledger")
    record = _record("Techno/A - B.mp3", [(1000, ""), (5000, "last 32")])
    record.has_grid, record.grid = False, None
    record.cues[0].bar = 1
    assert registry.label_fingerprint(record) == ledger.cue_fingerprint([(1, "none"), (-1, "last32")])


def test_factory_manifest_of_the_real_reference_files():
    """data/folds.json and data/index.jsonl are only read: the hand-labelled ids, folds as in folds.json."""
    if not (FOLDS_PATH.is_file() and INDEX_PATH.is_file()):
        pytest.skip("no data/folds.json or data/index.jsonl")
    folds = json.loads(FOLDS_PATH.read_text(encoding="utf-8"))["folds"]
    entries = registry.factory_manifest(fingerprint=lambda record: str(len(record.cues)))
    assert len(entries) == len(folds) and {e["id"]: e["fold"] for e in entries} == folds
    assert {e["origin"] for e in entries} == {"hand"} and all(int(e["fingerprint"]) > 0 for e in entries)


# ----------------------------------------------------------------------------- the "modell" command


@pytest.fixture
def run_modell(capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[int, str, str]]:
    """cli.main(["modell", ...]) in-process with a FakeLedger: (exit code, stdout, stderr); .ledger is the fake."""
    ledger = FakeLedger()

    def open_ledger() -> FakeLedger:  # like a fresh Ledger object per command run
        ledger.appended = 0
        return ledger

    monkeypatch.setattr(modell, "_open_ledger", open_ledger)

    def run(*args: str) -> tuple[int, str, str]:
        code = cli.main(["modell", *args], serato_check=lambda: ["Serato DJ Pro.exe"])  # Serato may run
        out, err = capsys.readouterr()
        return code, out, err

    run.ledger = ledger
    return run


def test_modell_shows_the_active_version(run_modell, factory):
    code, out, err = run_modell()
    assert code == 0 and err == ""
    assert out.splitlines() == [
        "Aktives Modell: werk-20261116 (Werksmodell)",
        f"  Ordner: {factory}",
        "  erstellt: 16.11.2026, 02:00 Uhr",
        "  trainiert auf: 2500 Tracks mit Cues und Beatgrid",
        "  Kreuzvalidierung: Präzision 0,760  Recall 0,830  F1 0,794",
        "  bisher nicht umgeschaltet: es gilt das Werksmodell",
    ]


def test_modell_json_document(run_modell, tmp_path, factory):
    add_version(V1, cv_exact={"f1": 0.8})
    code, out, _ = run_modell("--liste", "--json", "--ergebnis", str(tmp_path / "e.json"))
    document = json.loads(out)
    assert code == 0 and document == json.loads((tmp_path / "e.json").read_text(encoding="utf-8")) | {"time": document["time"]}
    assert (document["schema"], document["format"], document["reason"], document["exit"]) == ("autocue-ma/1", "autocue-modell/1", "ok", 0)
    assert (document["action"], document["changed"], document["switched_from"], document["pointer"], document["warning"]) == ("liste", False, None, None, None)
    assert document["current"]["id"] == registry.FACTORY_VERSION and document["current"]["active"] is True
    assert [(v["id"], v["status"], v["active"]) for v in document["versions"]] == [
        (registry.FACTORY_VERSION, "factory", True), (V1, "accepted", False)
    ]
    assert document["versions"][1] == {
        "id": V1, "status": "accepted", "created": document["versions"][1]["created"], "parent": registry.FACTORY_VERSION,
        "n_train": 10, "cv_exact": {"f1": 0.8}, "path": str(registry.version_dir(V1)), "active": False, "previous": False,
    }


def test_modell_switches_lists_and_rolls_back(run_modell):
    add_version(V1, created="2027-03-01T03:10:00+01:00", cv_exact={"f1": 0.8})
    add_version(V2, registry.REJECTED, model=False)
    code, out, _ = run_modell("--verwenden", V1)
    assert code == 0
    assert out == f"Umgeschaltet: werk-20261116 -> {V1}.\nNeue Vorschläge verwenden ab jetzt dieses Modell (rückgängig: modell --zurueck).\n"
    assert registry.current().id == V1 and [e[2]["version"] for e in run_modell.ledger.events] == [V1]
    assert run_modell.ledger.mirrored == 1
    code, out, _ = run_modell("--liste")
    lines = out.splitlines()
    assert lines[0] == "Modellversionen (3; * = aktiv):"
    assert lines[1] == "  werk-20261116    Werksmodell  erstellt 16.11.2026, 02:00 Uhr  2500 Tracks  F1 0,794  vorher aktiv"
    assert lines[2].startswith(f"* {V1}  übernommen  erstellt ") and lines[2].endswith("10 Tracks  F1 0,800")
    assert lines[3].startswith(f"  {V2}  abgelehnt")
    code, out, _ = run_modell()
    assert f"Aktives Modell: {V1}" in out and "  Vorgänger: werk-20261116" in out
    assert "(Grund: verwenden)" in out and "  vorher aktiv: werk-20261116 (zurückschalten: modell --zurueck)" in out
    code, out, _ = run_modell("--verwenden", V1, "--json")
    document = json.loads(out)
    assert (code, document["changed"], document["switched_from"]) == (0, False, None) and len(run_modell.ledger.events) == 1
    assert run_modell.ledger.mirrored == 1  # nothing appended, nothing mirrored
    code, out, _ = run_modell("--zurueck", "--json")
    document = json.loads(out)
    assert (code, document["action"], document["changed"], document["switched_from"]) == (0, "zurueck", True, V1)
    assert document["current"]["id"] == registry.FACTORY_VERSION and document["pointer"]["previous"] == V1
    assert [e[2]["reason"] for e in run_modell.ledger.events] == ["verwenden", "zurueck"]
    assert run_modell.ledger.mirrored == 2


def test_modell_already_active_text(run_modell):
    code, out, _ = run_modell("--verwenden", registry.FACTORY_VERSION)
    assert (code, out) == (0, "werk-20261116 (Werksmodell) ist schon aktiv; nichts geändert.\n")
    assert run_modell.ledger.events == [] and pointer() is None


@pytest.mark.parametrize(
    "args, message",
    [
        (("--verwenden", V3), f"Modellversion {V3} gibt es nicht"),
        (("--verwenden", V2), f"Modellversion {V2} ist abgelehnt, nicht übernommen"),
        (("--verwenden", "..\\boese"), "Ungültige Modellversion"),
        (("--zurueck",), "Kein vorheriges Modell"),
    ],
    ids=["unbekannt", "abgelehnt", "pfad", "kein-vorheriges"],
)
def test_modell_usage_errors(run_modell, monkeypatch, tmp_path, args, message):
    add_version(V2, registry.REJECTED, model=False)
    monkeypatch.setattr(modell, "_open_ledger", lambda: pytest.fail("the ledger is opened only for a valid target"))
    code, out, err = run_modell(*args)
    assert (code, out) == (2, "") and message in err
    code, out, _ = run_modell(*args, "--json")
    document = json.loads(out)
    assert (code, document["reason"], document["exit"]) == (2, "aufruffehler", 2) and message in document["message"]
    assert pointer() is None


def test_modell_on_a_foreign_machine(run_modell, monkeypatch, tmp_path):
    add_version(V1)
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    assert run_modell()[0] == 0  # showing works anywhere
    code, out, _ = run_modell("--verwenden", V1, "--json")
    assert (code, json.loads(out)["reason"]) == (7, "maschine_nicht_freigegeben")
    assert pointer() is None and run_modell.ledger.events == []


def test_modell_with_a_broken_pointer(run_modell):
    add_version(V1)
    registry.switch(V1, reason="gate", ledger=None)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    code, out, err = run_modell()
    assert code == 0 and "Aktives Modell: werk-20261116 (Werksmodell)" in out and "Modellzeiger ungültig" in out
    assert err.startswith("Warnung: ") and "es gilt das Werksmodell werk-20261116" in err
    code, out, _ = run_modell("--json")
    assert "es gilt das Werksmodell" in json.loads(out)["warning"]
    code, out, err = run_modell("--zurueck", "--json")
    assert (code, json.loads(out)["reason"]) == (6, "ledger_fehler")
    code, out, _ = run_modell("--verwenden", registry.FACTORY_VERSION)
    assert (code, out) == (0, "Modellzeiger repariert: es gilt werk-20261116 (Werksmodell).\n")
    assert registry.active().warning is None


def test_modell_options_exclude_each_other(run_modell):
    code, _, err = run_modell("--liste", "--zurueck")
    assert code == 2 and "--zurueck" in err


def test_modell_records_the_switch_in_the_real_ledger(run_modell, monkeypatch):
    ledger_module = pytest.importorskip("autocue.ledger")
    monkeypatch.setattr(modell, "_open_ledger", REAL_OPEN_LEDGER)
    add_version(V1)
    assert run_modell("--verwenden", V1)[0] == 0
    events = [e for e in ledger_module.Ledger().events() if e.event == "model_switched"]
    assert len(events) == 1 and events[0].data["version"] == V1 and events[0].data["previous"] == registry.FACTORY_VERSION
    assert events[0].origin == "cli" and not locks.write_lock_held()
    assert state.mirror_path().read_bytes() == state.ledger_path().read_bytes()  # mirrored after the append
