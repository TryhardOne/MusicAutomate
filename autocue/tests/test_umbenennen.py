"""Patient renames on the save path of a training run (paket A6; Windows: a folder or file held open by a
virus scanner or the search indexer cannot be renamed for a moment).

state.replace_patiently retries os.replace after PermissionError only, a bounded number of times, and
passes the last error on unchanged. The renames are faked through state._rename and the pauses through
state._sleep, so no test here waits: the real os.replace is called only when the fake lets an attempt
through.
"""

import json
import os
from pathlib import Path

import pytest
from fake_cue_model import write_production

from autocue import library, predict, registry, scancache, state, trainstate
from autocue.audio_identity import DigestCache
from autocue.decode import DecodeParams
from autocue.scancache import ScanCache

V1 = "v-20270301-0310"
REAL_RENAME = os.replace


class Renames:
    """state._rename stand-in: the first `fail` attempts for a target whose name is in names raise error.

    fail None: every attempt for such a target fails. Other targets are renamed at once. Each raised
    error carries its attempt number, so a test can tell the last one from the others.
    """

    def __init__(self, names: set[str] | None = None, fail: int | None = 2, error: type[OSError] = PermissionError):
        self.names, self.fail, self.error = names, fail, error
        self.calls: list[tuple[Path, Path]] = []
        self.raised: list[OSError] = []
        self._seen: dict[str, int] = {}

    def __call__(self, source, target) -> None:
        source, target = Path(source), Path(target)
        self.calls.append((source, target))
        if self.names is None or target.name in self.names:
            n = self._seen[str(target)] = self._seen.get(str(target), 0) + 1
            if self.fail is None or n <= self.fail:
                exc = self.error(f"Versuch {n}: Zugriff verweigert")
                self.raised.append(exc)
                raise exc
        REAL_RENAME(source, target)

    def attempts(self, target: Path) -> int:
        return sum(1 for _, t in self.calls if t == target)


@pytest.fixture
def pauses(monkeypatch) -> list[float]:
    """state._sleep records the pauses; a helper without an upper bound ends the test instead of looping."""
    seen: list[float] = []

    def pause(seconds: float) -> None:
        seen.append(seconds)
        if len(seen) > 3 * state.RENAME_TRIES:
            raise AssertionError("replace_patiently has no upper bound")

    monkeypatch.setattr(state, "_sleep", pause)
    return seen


def fake(monkeypatch, *names: str, fail: int | None = 2, error: type[OSError] = PermissionError) -> Renames:
    renames = Renames(set(names) if names else None, fail, error)
    monkeypatch.setattr(state, "_rename", renames)
    return renames


def folder_with_file(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "datei.bin").write_bytes(b"inhalt")
    return path


def gain_in(production_dir: Path) -> float:
    return json.loads((production_dir / predict.MODEL_SUBPATH / "fake.json").read_text(encoding="utf-8"))["gain"]


def save(path: Path, gain: float, **kwargs) -> Path:
    from fake_cue_model import FakeCueModel

    return predict.save_production(FakeCueModel(gain), DecodeParams(), {"recipe": "fake"}, path, **kwargs)


# ----------------------------------------------------------------------------- the helper


@pytest.mark.parametrize("k", [0, 1, 2, 5])
def test_k_permission_errors_then_success(tmp_path, monkeypatch, pauses, k):
    source, target = folder_with_file(tmp_path / "quelle"), tmp_path / "ziel"
    renames = fake(monkeypatch, "ziel", fail=k)
    reported = []
    attempts = state.replace_patiently(source, target, retried=lambda t, n: reported.append((t, n)))
    assert attempts == k + 1 and len(renames.calls) == k + 1
    assert pauses == [state.RENAME_PAUSE_S] * k  # the first attempt at once: the normal case waits for nothing
    assert (target / "datei.bin").read_bytes() == b"inhalt" and not source.exists()
    assert reported == ([] if k == 0 else [(target, k + 1)])


def test_a_lasting_permission_error_ends_after_the_limit_with_the_last_error(tmp_path, monkeypatch, pauses):
    source, target = folder_with_file(tmp_path / "quelle"), tmp_path / "ziel"
    renames = fake(monkeypatch, "ziel", fail=None)
    with pytest.raises(PermissionError) as caught:
        state.replace_patiently(source, target, retried=lambda t, n: pytest.fail("reported a failure as success"))
    assert len(renames.calls) == state.RENAME_TRIES and len(pauses) == state.RENAME_TRIES - 1
    assert caught.value is renames.raised[-1]  # the last error, unchanged
    assert (source / "datei.bin").read_bytes() == b"inhalt" and not target.exists()


@pytest.mark.parametrize("error", [FileNotFoundError, FileExistsError, NotADirectoryError, IsADirectoryError, OSError])
def test_every_other_error_comes_through_at_once(tmp_path, monkeypatch, pauses, error):
    source, target = folder_with_file(tmp_path / "quelle"), tmp_path / "ziel"
    renames = fake(monkeypatch, "ziel", fail=None, error=error)
    with pytest.raises(error) as caught:
        state.replace_patiently(source, target)
    assert type(caught.value) is error and caught.value is renames.raised[0]
    assert len(renames.calls) == 1 and pauses == []


def test_a_folder_onto_an_existing_folder_is_file_exists_at_once(tmp_path, monkeypatch, pauses):
    """Windows says PermissionError (WinError 5) for os.replace(folder, existing folder): no waiting for that (A10)."""
    source, target = folder_with_file(tmp_path / "quelle"), folder_with_file(tmp_path / "ziel")
    renames = fake(monkeypatch, "ziel", fail=None)
    with pytest.raises(FileExistsError) as caught:
        state.replace_patiently(source, target, retried=lambda t, n: pytest.fail("reported a failure as success"))
    assert caught.value.__cause__ is renames.raised[0]  # chained to the cause
    assert len(renames.calls) == 1 and pauses == []
    assert caught.value.filename == str(target)
    assert (source / "datei.bin").read_bytes() == b"inhalt" and (target / "datei.bin").read_bytes() == b"inhalt"


def test_a_file_onto_an_existing_file_is_still_retried(tmp_path, monkeypatch, pauses):
    """status.json while someone reads it (seen in a run: 2 failed writes, retried): still patient."""
    source, target = tmp_path / "status.json.tmp", tmp_path / "status.json"
    source.write_text("neu", encoding="utf-8")
    target.write_text("alt", encoding="utf-8")
    renames = fake(monkeypatch, "status.json", fail=2)
    assert state.replace_patiently(source, target) == 3
    assert len(renames.calls) == 3 and pauses == [state.RENAME_PAUSE_S] * 2
    assert target.read_text(encoding="utf-8") == "neu"


def test_a_folder_whose_target_is_missing_is_still_retried(tmp_path, monkeypatch, pauses):
    """A file held open below the source folder (seen in a run: both renames worked at the 13th attempt): patient."""
    source, target = folder_with_file(tmp_path / "quelle"), tmp_path / "ziel"
    renames = fake(monkeypatch, "ziel", fail=12)
    assert state.replace_patiently(source, target) == 13
    assert len(renames.calls) == 13 and len(pauses) == 12 and (target / "datei.bin").exists()


def test_a_file_onto_an_existing_folder_is_still_retried(tmp_path, monkeypatch, pauses):
    """Only a folder onto a folder is known to fail for good; other pairs keep the rule of the helper."""
    source, target = tmp_path / "datei.tmp", folder_with_file(tmp_path / "ziel")
    source.write_text("x", encoding="utf-8")
    renames = fake(monkeypatch, "ziel", fail=None)
    with pytest.raises(PermissionError):
        state.replace_patiently(source, target)
    assert len(renames.calls) == state.RENAME_TRIES


def test_the_limit_waits_at_least_as_long_as_the_last_status_write():
    """Design value (state.RENAME_WAIT_S): never shorter than the final status.json write (trainstate.FINAL_*)."""
    assert (state.RENAME_TRIES - 1) * state.RENAME_PAUSE_S >= state.RENAME_WAIT_S
    assert state.RENAME_WAIT_S >= trainstate.FINAL_TRIES * trainstate.FINAL_PAUSE_S


# ----------------------------------------------------------------------------- registry.commit


def staged(version_id: str = V1) -> Path:
    stage = registry.stage_dir(version_id)
    write_production(stage, gain=2.0)  # before the fake: write_production renames, too
    return stage


def test_commit_retries_the_folder_rename(monkeypatch, pauses, state_dir):
    stage = staged()
    renames = fake(monkeypatch, V1)
    reported = []
    ref = registry.commit(V1, {"status": registry.ACCEPTED}, retried=lambda t, n: reported.append((t, n)))
    final = registry.version_dir(V1)
    assert ref.path == final and renames.attempts(final) == 3 and reported == [(final, 3)]
    assert {p.name for p in final.iterdir()} == {registry.VERSION_FILE, registry.PRODUCTION_FILE, registry.MODEL_SUBPATH}
    assert json.loads((final / registry.VERSION_FILE).read_text(encoding="utf-8"))["id"] == V1
    assert not stage.exists() and [p.name for p in state.models_dir().iterdir()] == [V1]
    assert registry.read_version(V1).status == registry.ACCEPTED


def test_commit_retries_writing_version_json(monkeypatch, pauses, state_dir):
    staged()
    renames = fake(monkeypatch, registry.VERSION_FILE)
    registry.commit(V1, {"status": registry.ACCEPTED})
    assert sum(1 for _, t in renames.calls if t.name == registry.VERSION_FILE) == 3
    assert registry.read_version(V1).status == registry.ACCEPTED


def test_a_commit_that_keeps_failing_leaves_the_stage_whole_and_no_version(monkeypatch, pauses, state_dir):
    stage = staged()
    renames = fake(monkeypatch, V1, fail=None)
    with pytest.raises(PermissionError):
        registry.commit(V1, {"status": registry.ACCEPTED})
    assert renames.attempts(registry.version_dir(V1)) == state.RENAME_TRIES
    assert not registry.version_dir(V1).exists()
    assert {p.name for p in stage.iterdir()} == {registry.VERSION_FILE, registry.PRODUCTION_FILE, registry.MODEL_SUBPATH}
    assert gain_in(stage) == 2.0 and json.loads((stage / registry.VERSION_FILE).read_text(encoding="utf-8"))["id"] == V1


# ----------------------------------------------------------------------------- predict.save_production


def test_save_production_without_an_old_folder_retries_the_swap(tmp_path, monkeypatch, pauses):
    path = tmp_path / "v.new"
    renames = fake(monkeypatch, "v.new")
    reported = []
    save(path, 3.0, retried=lambda t, n: reported.append((t, n)))
    assert renames.attempts(path) == 3 and reported == [(path, 3)]
    assert gain_in(path) == 3.0 and (path / predict.PRODUCTION_FILE).is_file()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v.new"]  # no .new / .old left


def test_save_production_without_an_old_folder_that_keeps_failing(tmp_path, monkeypatch, pauses):
    """The training run's case: path never existed; the new model stays whole in <path>.new."""
    path = tmp_path / "v.new"
    renames = fake(monkeypatch, "v.new", fail=None)
    with pytest.raises(PermissionError):
        save(path, 3.0)
    assert renames.attempts(path) == state.RENAME_TRIES and not path.exists()
    staging = tmp_path / "v.new.new"
    assert gain_in(staging) == 3.0 and (staging / predict.PRODUCTION_FILE).is_file()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v.new.new"]


@pytest.mark.parametrize("which", ["production", "production.old"])
def test_save_production_over_an_old_folder_retries_both_renames(tmp_path, monkeypatch, pauses, which):
    path = write_production(tmp_path / "production", gain=1.0)
    renames = fake(monkeypatch, which)
    save(path, 3.0)
    assert renames.attempts(tmp_path / which) == 3
    assert gain_in(path) == 3.0 and sorted(p.name for p in tmp_path.iterdir()) == ["production"]


def test_save_production_puts_the_old_folder_back_when_the_swap_keeps_failing(tmp_path, monkeypatch, pauses):
    path = write_production(tmp_path / "production", gain=1.0)
    renames = fake(monkeypatch, "production", fail=None)
    with pytest.raises(PermissionError) as caught:
        save(path, 3.0)
    assert caught.value is renames.raised[state.RENAME_TRIES - 1]  # the swap's last error, not the restore's
    # the restore (production.old -> production) is a target "production" as well: it failed, too
    assert renames.attempts(path) == 2 * state.RENAME_TRIES
    assert gain_in(tmp_path / "production.old") == 1.0 and not path.exists()  # as the docstring allows
    assert gain_in(tmp_path / "production.new") == 3.0


def test_save_production_restores_the_old_folder_when_only_the_swap_fails(tmp_path, monkeypatch, pauses):
    path = write_production(tmp_path / "production", gain=1.0)

    def swap_fails(source, target):
        source, target = Path(source), Path(target)
        if source.name == "production.new":
            raise PermissionError("Zugriff verweigert")
        REAL_RENAME(source, target)

    monkeypatch.setattr(state, "_rename", swap_fails)
    with pytest.raises(PermissionError):
        save(path, 3.0)
    assert gain_in(path) == 1.0  # the old model is back in its place
    assert sorted(p.name for p in tmp_path.iterdir()) == ["production", "production.new"]
    assert gain_in(tmp_path / "production.new") == 3.0  # the next save removes it (leftover)
    monkeypatch.setattr(state, "_rename", REAL_RENAME)
    save(path, 4.0)
    assert gain_in(path) == 4.0 and sorted(p.name for p in tmp_path.iterdir()) == ["production"]


def test_save_production_keeps_the_old_folder_when_moving_it_aside_keeps_failing(tmp_path, monkeypatch, pauses):
    path = write_production(tmp_path / "production", gain=1.0)
    fake(monkeypatch, "production.old", fail=None)
    with pytest.raises(PermissionError):
        save(path, 3.0)
    assert gain_in(path) == 1.0 and sorted(p.name for p in tmp_path.iterdir()) == ["production", "production.new"]


# ----------------------------------------------------------------------------- files the training run replaces


def test_a_patient_atomic_writer_retries_and_a_lasting_failure_keeps_the_old_file(tmp_path, monkeypatch, pauses):
    path = tmp_path / "datei.json"
    path.write_text("alt", encoding="utf-8")
    renames = fake(monkeypatch, "datei.json")
    reported = []
    with state.atomic_writer(path, patient=True, retried=lambda t, n: reported.append((t, n))) as fh:
        fh.write("neu")
    assert path.read_text(encoding="utf-8") == "neu" and renames.attempts(path) == 3 and reported == [(path, 3)]
    fake(monkeypatch, "datei.json", fail=None)
    with pytest.raises(PermissionError), state.atomic_writer(path, patient=True) as fh:
        fh.write("verloren")
    assert path.read_text(encoding="utf-8") == "neu" and [p.name for p in tmp_path.iterdir()] == ["datei.json"]


def test_an_atomic_writer_that_is_not_patient_tries_once(tmp_path, monkeypatch, pauses):
    """Every other writer (setup file, pointer, --ergebnis) keeps failing fast: the bridge has time limits."""
    path = tmp_path / "datei.json"
    renames = fake(monkeypatch, fail=None)
    with state.atomic_writer(path) as fh:
        fh.write("neu")
    assert path.read_text(encoding="utf-8") == "neu" and renames.calls == [] and pauses == []


def test_write_index_scan_and_digest_caches_retry_when_given_a_report(tmp_path, monkeypatch, pauses):
    renames = fake(monkeypatch, "index.jsonl", "scan.jsonl", "digests.jsonl")
    reported = []

    def note(target, n):
        reported.append((target.name, n))

    library.write_index([], tmp_path / "index.jsonl", retried=note)
    scans = ScanCache(tmp_path / "scan.jsonl", library_root=tmp_path, retried=note)
    scans._new = {"k": scancache._Cached(1, 2, str(tmp_path), {})}  # something to save
    scans.save()
    digests = DigestCache(tmp_path / "digests.jsonl", retried=note)
    digests._new = {"k": _Digest()}
    digests.save()
    assert sorted(reported) == [("digests.jsonl", 3), ("index.jsonl", 3), ("scan.jsonl", 3)]
    assert sorted(renames._seen.values()) == [3, 3, 3]
    assert all((tmp_path / name).is_file() for name in ("index.jsonl", "scan.jsonl", "digests.jsonl"))


class _Digest:
    """Enough of a FileDigests for DigestCache.save."""

    def to_dict(self) -> dict:
        return {"path": "x"}


def test_caches_and_index_without_a_report_try_once(tmp_path, monkeypatch, pauses):
    """Outside the training run (status, einrichten --pruefen, vorschlag) nothing waits: the same as before."""
    renames = fake(monkeypatch, fail=None)
    library.write_index([], tmp_path / "index.jsonl")
    scans = ScanCache(tmp_path / "scan.jsonl", library_root=tmp_path)
    scans._new = {"k": scancache._Cached(1, 2, str(tmp_path), {})}
    scans.save()
    digests = DigestCache(tmp_path / "digests.jsonl")
    digests._new = {"k": _Digest()}
    digests.save()
    assert renames.calls == [] and pauses == []
    assert all((tmp_path / name).is_file() for name in ("index.jsonl", "scan.jsonl", "digests.jsonl"))
