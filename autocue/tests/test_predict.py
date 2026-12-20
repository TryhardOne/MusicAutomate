"""Tests of autocue.predict. Library tests only read the library and the feature cache;
the file "outside the library" is a copy in tmp_path."""

import json
import random
import shutil
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pytest
from mutagen.id3 import GEOB, ID3

from autocue import predict, state
from autocue.dataset import Dataset, TrackInput
from autocue.decode import DecodeParams
from autocue.evaluate import PredCue
from autocue.features import FEATURE_VERSION, load_manifest
from autocue.grid import Grid
from autocue.paths import FEATURES_DIR
from autocue.serato_tags import (
    BEATGRID,
    DEFAULT_CUE_COLORS,
    MARKERS2,
    BeatGrid,
    CueEntry,
    serialize_beatgrid,
    serialize_markers2,
)
from fake_cue_model import FakeCueModel, write_production


class FixedModel:
    """Returns the same probabilities for every track."""

    def __init__(self, p: np.ndarray) -> None:
        self.p = p

    def predict_proba(self, track: TrackInput) -> np.ndarray:
        return self.p


def synthetic_input(n_bars: int = 100, duration_s: float = 200.0) -> TrackInput:
    grid = Grid((0.0,), (), 120.0)  # 2 s per bar
    bars = np.arange(n_bars, dtype=np.int64)
    return TrackInput("synthetisch", "other", grid, duration_s, bars, np.asarray(grid.bar_time(bars)), None)


def production_with(p: np.ndarray, params: DecodeParams = DecodeParams()) -> predict.Production:
    return predict.Production(FixedModel(p), params, {}, Path("."), "test.FixedModel")


# ----------------------------------------------------------------------------- production directory


def test_save_and_load_production(tmp_path):
    params = DecodeParams(t_cue=0.25, min_gap=2)
    prod = tmp_path / "prod"
    target = predict.save_production(FakeCueModel(gain=2.5), params, {"recipe": "r1", "cv": {"f1": 0.7}}, prod)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["format"] == predict.PRODUCTION_FORMAT
    assert (document["model_module"], document["model_class"]) == ("fake_cue_model", "FakeCueModel")
    assert document["decode_params"] == json.loads(json.dumps(asdict(params)))  # JSON stores the cluster tuple as a list
    assert document["meta"]["feature_version"] == FEATURE_VERSION and "created" in document["meta"]
    production = predict.load_production(prod)
    assert isinstance(production.model, FakeCueModel) and production.model.gain == 2.5
    assert production.params == params
    assert production.meta["recipe"] == "r1" and production.meta["cv"] == {"f1": 0.7}
    assert production.model_name == "fake_cue_model.FakeCueModel"


def test_save_refuses_another_feature_version(tmp_path):
    with pytest.raises(ValueError):
        predict.save_production(FakeCueModel(), DecodeParams(), {"feature_version": FEATURE_VERSION + 1}, tmp_path)


def test_resave_replaces_the_whole_directory(tmp_path):
    prod = write_production(tmp_path / "prod", gain=1.0)
    stale = prod / predict.MODEL_SUBPATH / "alte_gewichte.bin"
    stale.write_bytes(b"alt")
    write_production(prod, gain=3.0)
    assert not stale.exists()  # no mix of old and new model files
    assert predict.load_production(prod).model.gain == 3.0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["prod"]  # no staging or old directory left


def test_save_refuses_classes_load_cannot_import(tmp_path):
    class Nested(FakeCueModel):
        pass

    from_script = type("FromScript", (FakeCueModel,), {"__module__": "__main__"})
    for model in (Nested(), from_script()):
        with pytest.raises(ValueError, match="cannot be imported"):
            predict.save_production(model, DecodeParams(), {}, tmp_path / "prod")
    assert not (tmp_path / "prod").exists()


def _edit_document(path: Path, **changes) -> None:
    file = path / predict.PRODUCTION_FILE
    document = json.loads(file.read_text(encoding="utf-8"))
    document.update(changes)
    file.write_text(json.dumps(document), encoding="utf-8")


def test_missing_production_says_not_trained(tmp_path):
    with pytest.raises(predict.ProductionError, match="noch nicht trainiert"):
        predict.load_production(tmp_path / "fehlt")


@pytest.mark.parametrize(
    "damage, message",
    [
        (lambda p: (p / predict.PRODUCTION_FILE).write_text("{kaputt", encoding="utf-8"), "unlesbar"),
        (lambda p: _edit_document(p, format="etwas/2"), "keine autocue-Produktionsdatei"),
        (lambda p: _edit_document(p, meta={"feature_version": FEATURE_VERSION + 1}), "Feature-Version"),
        (lambda p: _edit_document(p, meta={}), "ohne Feature-Version gespeichert"),
        (lambda p: _edit_document(p, decode_params={"gibt_es_nicht": 1}), "passt nicht zu dieser autocue-Version"),
        (lambda p: _edit_document(p, decode_params=None), "passt nicht zu dieser autocue-Version"),
        (lambda p: _drop_key(p, "model_class"), "unvollständig: es fehlt"),
        (lambda p: _edit_document(p, model_module="autocue.gibt_es_nicht"), "Modellklasse .* nicht gefunden"),
        (lambda p: _edit_document(p, model_class="GibtEsNicht"), "Modellklasse .* nicht gefunden"),
        (lambda p: (p / predict.MODEL_SUBPATH / "fake.json").write_text("{kaputt", encoding="utf-8"), "nicht ladbar"),
        (lambda p: shutil.rmtree(p / predict.MODEL_SUBPATH), "noch nicht"),
    ],
    ids=[
        "json", "format", "feature-version", "ohne-feature-version", "decode-params", "decode-params-null",
        "ohne-klasse", "modul", "klasse", "laden", "modelldaten",
    ],
)
def test_broken_production_is_a_production_error(tmp_path, damage, message):
    prod = write_production(tmp_path / "prod")
    damage(prod)
    with pytest.raises(predict.ProductionError, match=message):
        predict.load_production(prod)


def _drop_key(path: Path, key: str) -> None:
    file = path / predict.PRODUCTION_FILE
    document = json.loads(file.read_text(encoding="utf-8"))
    del document[key]
    file.write_text(json.dumps(document), encoding="utf-8")


# ----------------------------------------------------------------------------- propose


def test_propose_sorts_caps_and_keeps_one_cue_per_bar():
    p = np.zeros((100, 4), np.float32)
    p[:, 0] = np.linspace(0.4, 0.9, 100)
    p[30, 1] = 0.95
    p[38, 2] = 0.95
    p[46, 3] = 0.95
    params = DecodeParams(min_gap=1, max_cues=30)
    cues = predict.propose(production_with(p, params), synthetic_input(), end_rule="model")
    assert len(cues) == predict.MAX_PROPOSED
    assert [c.pos_ms for c in cues] == sorted(c.pos_ms for c in cues)
    assert len({c.bar for c in cues}) == len(cues)
    assert {"last 32", "last 24", "last 16"} <= {c.name for c in cues}  # named cues are kept first
    assert all(isinstance(c.pos_ms, int) and c.pos_ms == c.bar * 2000 for c in cues)
    # the proposal default (end rule "never"): no "last 24" / "last 16", "last 32" still kept first
    default = predict.propose(production_with(p, params), synthetic_input())
    assert len(default) == predict.MAX_PROPOSED and len({c.bar for c in default}) == len(default)
    assert "last 32" in {c.name for c in default} and not {"last 24", "last 16"} & {c.name for c in default}


def test_propose_keeps_cues_inside_the_track():
    p = np.zeros((100, 4), np.float32)
    p[:, 0] = np.linspace(0.4, 0.9, 100)  # the best bars are the last ones
    cues = predict.propose(production_with(p, DecodeParams(min_gap=1)), synthetic_input(), end_ms=150_000)
    assert cues and all(0 <= c.pos_ms < 150_000 for c in cues)


def test_clean_prefers_the_named_cue_on_a_shared_bar():
    cues = [PredCue(4000, "", 2, 0.99), PredCue(4000, "last 32", 2, 0.5), PredCue(-1, "", -1, 0.9)]
    assert predict._clean(cues, 10_000) == [PredCue(4000, "last 32", 2, 0.5)]


@pytest.mark.parametrize("p", [np.zeros((99, 4)), np.zeros((100, 3)), np.full((100, 4), np.nan)])
def test_propose_rejects_bad_probabilities(p):
    with pytest.raises(ValueError):
        predict.propose(production_with(p), synthetic_input())


# ----------------------------------------------------------------------------- track input


def _add_grid(path: Path, raw: bytes) -> Path:
    tags = ID3()
    tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=BEATGRID, data=raw))
    tags.save(path, v2_version=3)
    return path


def test_file_without_grid_raises_no_grid_error(mp3_copy, tmp_path):
    path = mp3_copy("Hardstyle/ohne_grid.mp3")
    with pytest.raises(predict.NoGridError, match="kein Beatgrid"):
        predict.track_input_for(path)
    no_markers = _add_grid(mp3_copy("Neu/leer.mp3"), serialize_beatgrid(BeatGrid((), (), None, 0)))
    with pytest.raises(predict.NoGridError, match="kein Beatgrid"):
        predict.track_input_for(no_markers)
    proposal = predict.propose_file(predict.load_production(write_production(tmp_path / "prod")), no_markers)
    assert (proposal.status, proposal.message) == (predict.NO_GRID, predict.NO_GRID_MESSAGE)


@pytest.mark.parametrize(
    "content, message",
    [
        (b"", "keine lesbare MP3-Datei"),
        ("das ist Text, keine Musik\n".encode() * 50, "keine lesbare MP3-Datei"),
        (None, "Serato-Daten beschädigt: in Serato neu analysieren"),
    ],
    ids=["leer", "text", "kaputtes-grid"],
)
def test_unreadable_files_get_a_german_error(mp3_copy, tmp_path, content, message):
    path = mp3_copy("Neu/x.mp3")
    if content is None:
        _add_grid(path, b"\x01\x00kaputt")
    else:
        path.write_bytes(content)
    proposal = predict.propose_file(predict.load_production(write_production(tmp_path / "prod")), path)
    assert proposal.status == predict.FAILED
    assert proposal.message.startswith(message), proposal.message


def test_scan_file_root_inside_and_outside_the_library(mp3_copy, tmp_path):
    inside = mp3_copy("lib/Techno/Unterordner/a.mp3")
    record = predict.scan_file(inside, library_root=tmp_path / "lib")
    assert (record.rel_path, record.genre_folder, record.genre_cluster) == ("Techno/Unterordner/a.mp3", "Techno", "techno")
    outside = mp3_copy("downloads/Hardstyle/b.mp3")
    record = predict.scan_file(outside, library_root=tmp_path / "lib")
    assert (record.rel_path, record.genre_cluster) == ("Hardstyle/b.mp3", "hardcore")
    assert predict.scan_file(mp3_copy("downloads/neu/c.mp3"), library_root=tmp_path / "lib").genre_cluster == "other"
    for folder in ("hard style", "HARDSTYLE", "Hard-Style"):
        record = predict.scan_file(mp3_copy(f"downloads/{folder}/d.mp3"), library_root=tmp_path / "lib")
        assert record.genre_cluster == "hardcore", folder
    explicit = predict.scan_file(mp3_copy("downloads/Neue Tracks/e.mp3"), library_root=tmp_path / "lib", genre="house")
    assert explicit.genre_cluster == "house"
    # library files keep the cluster of the index, whatever genre says
    assert predict.scan_file(inside, library_root=tmp_path / "lib", genre="house").genre_cluster == "techno"


# ----------------------------------------------------------------------------- excluded folders (samples)


def _add_tags(path: Path, *, grid: bool = True, cues: int = 0) -> Path:
    """Give path a Serato beat grid (1.6 s per bar) and/or `cues` hot cues."""
    tags = ID3()
    if grid:
        raw = serialize_beatgrid(BeatGrid((0.05,), (), 150.0, 0))
        tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=BEATGRID, data=raw))
    if cues:
        entries = [CueEntry(i, 200 + 500 * i, DEFAULT_CUE_COLORS[i], f"alt {i}") for i in range(cues)]
        tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=MARKERS2, data=serialize_markers2(entries)))
    tags.save(path, v2_version=3)
    return path


@pytest.fixture
def fake_production(tmp_path) -> predict.Production:
    return predict.load_production(write_production(tmp_path / "prod"))


def _record_decoding(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace predict._prepare_input (features from the cache or the audio; input_for_record and propose_file
    go through it) by a recorder of its calls."""
    calls: list[str] = []
    monkeypatch.setattr(predict, "_prepare_input", lambda record, *args, **kwargs: calls.append(record.path))
    return calls


def test_library_files_in_samples_are_excluded(mp3_copy, tmp_path, fake_production):
    lib = tmp_path / "lib"
    for rel_path in ("samples/a.mp3", "samples/Unterordner/b.mp3"):
        path = _add_tags(mp3_copy(f"lib/{rel_path}"))
        proposal = predict.propose_file(fake_production, path, library_root=lib)
        assert proposal.status == predict.EXCLUDED == "ausgeschlossen", rel_path
        assert proposal.message == "Ordner „samples“ wird nicht bearbeitet"
        assert proposal.proposed == () and proposal.grid is None
    # only the genre folder counts: a "samples" folder inside a genre folder is music
    nested = mp3_copy("lib/Techno/samples/c.mp3")
    assert predict.propose_file(fake_production, nested, library_root=lib).status == predict.NO_GRID


@pytest.mark.parametrize("folder", ["Samples", "SAMPLES", "sam_ples", "Sam-Ples", "sam ples", "Eigenbau", "eigenbau"])
def test_folder_named_samples_outside_the_library_is_excluded(mp3_copy, fake_production, folder):
    path = mp3_copy(f"downloads/{folder}/x.mp3")
    proposal = predict.propose_file(fake_production, path)
    assert (proposal.status, proposal.message) == (predict.EXCLUDED, f"Ordner „{folder}“ wird nicht bearbeitet")
    assert predict.is_excluded_folder(folder)


@pytest.mark.parametrize("folder", ["my-samples", "samples2", "sample", "Neu"])
def test_other_folders_are_not_excluded(mp3_copy, fake_production, folder):
    path = mp3_copy(f"downloads/{folder}/x.mp3")
    assert predict.propose_file(fake_production, path).status == predict.NO_GRID  # the silent copy has no grid
    assert not predict.is_excluded_folder(folder)


@pytest.mark.parametrize("folder", ["Eigenbau", "eigen bau", "EIGEN-BAU", "Eigen_Bau"])
def test_the_owner_folder_is_not_skipped_on_another_computer(mp3_copy, tmp_path, fake_production, monkeypatch, folder):
    """Paket A9 F2: the folder "Eigenbau" is the owner's rule; elsewhere it is music like any other."""
    monkeypatch.setenv(state.MACHINE_ENV, "DJ-LAPTOP")
    lib = tmp_path / "lib"
    path = _add_tags(mp3_copy(f"lib/{folder}/x.mp3"), cues=2)
    assert predict.propose_file(fake_production, path, library_root=lib).status == predict.HAS_CUES
    assert predict.propose_file(fake_production, mp3_copy(f"downloads/{folder}/y.mp3")).status == predict.NO_GRID
    samples = _add_tags(mp3_copy("lib/samples/z.mp3"))
    assert predict.propose_file(fake_production, samples, library_root=lib).status == predict.EXCLUDED  # everywhere


def test_samples_file_with_cues_stays_excluded_with_replace_existing(mp3_copy, fake_production, monkeypatch):
    path = _add_tags(mp3_copy("downloads/samples/mit_cues.mp3"), cues=3)
    with monkeypatch.context() as patch:
        decoded = _record_decoding(patch)
        for replace_existing in (False, True):
            proposal = predict.propose_file(fake_production, path, replace_existing=replace_existing)
            assert proposal.status == predict.EXCLUDED, replace_existing
            assert len(proposal.existing) == 3 and proposal.proposed == ()
        assert decoded == []  # decided before any feature is read or computed
    # the same file in a music folder: HAS_CUES, and with replace_existing it gets a proposal
    music = _add_tags(mp3_copy("downloads/Neu/mit_cues.mp3"), cues=3)
    assert predict.propose_file(fake_production, music).status == predict.HAS_CUES
    assert predict.propose_file(fake_production, music, replace_existing=True).status == predict.OK


def test_samples_file_without_grid_or_with_broken_tags_is_excluded(mp3_copy, fake_production):
    no_grid = mp3_copy("downloads/samples/ohne_grid.mp3")
    no_grid_with_cues = _add_tags(mp3_copy("downloads/samples/ohne_grid_cues.mp3"), grid=False, cues=2)
    not_an_mp3 = mp3_copy("downloads/samples/text.mp3")
    not_an_mp3.write_bytes("das ist Text, keine Musik\n".encode() * 50)
    broken_grid = _add_grid(mp3_copy("downloads/samples/kaputt.mp3"), b"\x01\x00kaputt")
    for path in (no_grid, no_grid_with_cues, not_an_mp3, broken_grid):
        assert predict.propose_file(fake_production, path).status == predict.EXCLUDED, path.name
    # controls in a music folder
    assert predict.propose_file(fake_production, mp3_copy("downloads/Neu/ohne_grid.mp3")).status == predict.NO_GRID
    assert predict.propose_file(fake_production, _add_grid(mp3_copy("downloads/Neu/k.mp3"), b"\x01\x00kaputt")).status == predict.FAILED


def test_unreadable_samples_file_stays_failed(tmp_path, fake_production):
    (tmp_path / "samples").mkdir()
    proposal = predict.propose_file(fake_production, tmp_path / "samples" / "weg.mp3")  # gone before it was scanned
    assert proposal.status == predict.FAILED and proposal.message.startswith("Datei nicht lesbar: ")


@pytest.mark.library
def test_real_samples_folder_is_excluded(library_root, tmp_path, monkeypatch):
    """The real library's samples folder (only read): every file is excluded, none is decoded."""
    files = sorted((library_root / "samples").glob("*.mp3"))
    if not files:
        pytest.skip(f"no samples folder in {library_root}")
    production = predict.load_production(write_production(tmp_path / "prod"))
    before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in files}
    decoded = _record_decoding(monkeypatch)
    for path in files:
        proposal = predict.propose_file(production, path, replace_existing=True, library_root=library_root)
        assert (proposal.status, proposal.message) == (predict.EXCLUDED, "Ordner „samples“ wird nicht bearbeitet"), path
    assert decoded == []
    assert {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in files} == before


@pytest.fixture(scope="module")
def dataset() -> Dataset:
    return Dataset()


def _cached_tracks(dataset: Dataset, library_root: Path, count: int) -> list[str]:
    """Non-locked library tracks whose cache entry still matches the file (one multi-marker grid)."""
    manifest = load_manifest(FEATURES_DIR)
    ids = []
    for tid, record in sorted(dataset.records.items()):
        if record.has_grid and tid in manifest and manifest[tid].matches(predict.scan_file(record.path, library_root)):
            ids.append(tid)
        if len(ids) >= 80:
            break
    multi = [tid for tid in ids if len(dataset.records[tid].grid.positions_s) > 1]
    return [*random.Random("predict").sample(ids, count - 1), *multi[:1]]


def assert_same_input(a: TrackInput, b: TrackInput, exact: bool = True) -> None:
    assert (a.track_id, a.genre_cluster, a.grid, a.duration_s) == (b.track_id, b.genre_cluster, b.grid, b.duration_s)
    for name in ("bar_index", "bar_time"):
        assert getattr(a, name).dtype == getattr(b, name).dtype
        assert np.array_equal(getattr(a, name), getattr(b, name))
    for name in ("mel_mean", "mel_max", "flux", "bar_index", "bar_time"):
        x, y = getattr(a.features, name), getattr(b.features, name)
        assert x.dtype == y.dtype and x.shape == y.shape
        assert np.array_equal(x, y) if exact else np.allclose(x, y, atol=1e-3)
    assert (a.features.lag_s, a.features.duration_s, a.features.sr) == (b.features.lag_s, b.features.duration_s, b.features.sr)


@pytest.mark.library
def test_track_input_equals_dataset_load_input(library_root, dataset):
    track_ids = _cached_tracks(dataset, library_root, 5)
    assert len(track_ids) == 5
    for tid in track_ids:
        prepared = predict.prepare_track(dataset.records[tid].path, library_root=library_root)
        assert prepared.features_source == "cache", tid
        assert_same_input(prepared.input, dataset.load_input(tid))


@pytest.mark.library
def test_copy_outside_the_library_gets_the_same_proposal(library_root, dataset, tmp_path):
    (tid,) = random.Random("outside").sample(_cached_tracks(dataset, library_root, 3), 1)
    original = Path(dataset.records[tid].path)
    copy = tmp_path / "Eingang" / dataset.records[tid].genre_folder / original.name
    copy.parent.mkdir(parents=True)
    shutil.copyfile(original, copy)
    production = predict.load_production(write_production(tmp_path / "prod"))

    from_cache = predict.prepare_track(original, library_root=library_root)
    from_audio = predict.prepare_track(copy, library_root=library_root)
    assert (from_cache.features_source, from_audio.features_source) == ("cache", "audio")
    assert from_audio.input.genre_cluster == from_cache.input.genre_cluster
    # Same features up to float16 rounding (the id differs: it hashes the path below the root).
    assert_same_input(replace(from_audio.input, track_id=tid), from_cache.input, exact=False)

    cached = predict.propose_file(production, original, replace_existing=True, library_root=library_root)
    fresh = predict.propose_file(production, copy, replace_existing=True, library_root=library_root)
    assert cached.status == fresh.status == predict.OK
    assert cached.proposed, "the fake model proposes cues for real tracks"
    assert [(c.pos_ms, c.name, c.bar) for c in fresh.proposed] == [(c.pos_ms, c.name, c.bar) for c in cached.proposed]
    assert [c.score for c in fresh.proposed] == pytest.approx([c.score for c in cached.proposed], abs=1e-3)
