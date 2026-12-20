"""Tests of the end rule of autocue.decode (DecodeParams.end_rule / end_rule_clusters).

The reference decoder below is decode_rows as it was before the end rule existed (copied on
2026-11-21); "model" must reproduce it exactly and "never" must equal it minus "last 24" / "last 16".
"""

import json
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pytest
from test_dataset import bar_ms, make_record

from autocue import predict
from autocue.dataset import TrackInput, default_dataset
from autocue.decode import (
    END_RULE_CLUSTER_NAMES,
    END_RULES,
    LAST16,
    LAST16_OFFSET,
    LAST24,
    LAST24_OFFSET,
    LAST32,
    PARAM_GRID,
    PARAMS_FILE,
    UNNAMED,
    DecodeParams,
    Sample,
    decode_cues,
    decode_rows,
    decode_track,
    effective_end_rule,
    load_final_params,
    micro_f1,
    tune,
)
from autocue.evaluate import evaluate, read_oof
from autocue.folds import CV_FOLDS, load_folds
from autocue.paths import EXPERIMENTS_DIR, FOLDS_PATH
from autocue.probs import bar_index_of, check_probs, probs_path, read_probs
from fake_cue_model import write_production

N_BARS = 120
END_CLASSES = (LAST24, LAST16)


def _probs(entries: dict[tuple[int, int], float], n: int = N_BARS) -> np.ndarray:
    p = np.zeros((n, 4), dtype=np.float32)
    for (row, cls), value in entries.items():
        p[row, cls] = value
    return p


def _reference_rows(p: np.ndarray, params: DecodeParams) -> list[tuple[int, int]]:
    """decode_rows before the end rule (verbatim logic of 2026-11-21)."""
    n = p.shape[0]
    picks: list[tuple[int, int]] = []
    if n:
        p32, p24, p16 = p[:, LAST32], p[:, LAST24], p[:, LAST16]
        support = np.zeros(n, dtype=np.float64)
        if n > LAST24_OFFSET:
            support[: n - LAST24_OFFSET] += p24[LAST24_OFFSET:]
        if n > LAST16_OFFSET:
            support[: n - LAST16_OFFSET] += p16[LAST16_OFFSET:]
        anchor = int(np.argmax(p32 + params.joint * support))
        if p32[anchor] >= params.t_last32:
            picks.append((anchor, LAST32))
            for column, offset, threshold in ((p24, LAST24_OFFSET, params.t_last24), (p16, LAST16_OFFSET, params.t_last16)):
                row = anchor + offset
                if row < n and column[row] >= threshold:
                    picks.append((row, LAST24 if column is p24 else LAST16))
        else:
            for column, cls, threshold in ((p24, LAST24, params.t_last24), (p16, LAST16, params.t_last16)):
                row = int(np.argmax(column))
                if column[row] >= threshold and all(row != other for other, _ in picks):
                    picks.append((row, cls))
    taken = [row for row, _ in picks]
    score = p[:, UNNAMED]
    candidates = np.flatnonzero(score >= params.t_cue)
    for row in candidates[np.argsort(-score[candidates], kind="stable")].tolist():
        if len(picks) >= params.max_cues:
            break
        if all(abs(row - other) >= params.min_gap for other in taken):
            picks.append((row, UNNAMED))
            taken.append(row)
    return sorted(picks)


def _random_cases(count: int, seed: int = 7) -> list[tuple[np.ndarray, DecodeParams]]:
    """Random marginal probabilities and decoder settings, also tiny, empty and slot-bound tracks."""
    rng = np.random.default_rng(seed)
    cases = []
    for i in range(count):
        n = int(rng.integers(0, 130))
        p = rng.uniform(0.0, 1.0, (n, 4)) ** rng.uniform(1.0, 6.0)
        p = p / np.maximum(p.sum(axis=1, keepdims=True), 1.0)
        params = DecodeParams(
            t_cue=float(rng.choice([0.05, 0.1, 0.3, 0.45])),
            min_gap=int(rng.choice([1, 2, 4, 8])),
            t_last32=float(rng.choice([0.02, 0.1, 0.25, 0.5])),
            t_last24=float(rng.choice([0.05, 0.1, 0.3, 0.6])),
            t_last16=float(rng.choice([0.05, 0.1, 0.3, 0.6])),
            joint=float(rng.choice([0.0, 0.5, 1.5])),
            max_cues=int(rng.choice([2, 3, 4, 8, 30])),
        )
        cases.append((p.astype(np.float32 if i % 2 else np.float64), params))
    return cases


def _without_end_cues(rows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    return [(row, cls) for row, cls in rows if cls not in END_CLASSES]


# ----------------------------------------------------------------------------- "model" = today


def test_model_is_the_default_and_matches_the_old_decoder_on_random_tracks() -> None:
    assert DecodeParams().end_rule == "model" and DecodeParams().end_rule_clusters == ()
    for p, params in _random_cases(1500):
        expected = _reference_rows(p, params)
        assert decode_rows(p, params) == expected
        assert decode_rows(p, replace(params, end_rule="model"), cluster="house") == expected
        # "cluster" outside the listed clusters is "model"
        assert decode_rows(p, replace(params, end_rule="cluster", end_rule_clusters=("house",)), cluster="techno") == expected


def test_model_on_the_fixtures_of_test_decode() -> None:
    """The expected rows of tests/test_decode.py, now with end_rule="model" spelled out."""
    model = DecodeParams(end_rule="model")
    p = _probs({(80, LAST32): 0.9, (88, LAST24): 0.8, (96, LAST16): 0.7, (40, LAST24): 0.95})
    assert decode_rows(p, replace(model, joint=0.0)) == [(80, LAST32), (88, LAST24), (96, LAST16)]
    p = _probs({(80, LAST32): 0.9, (88, LAST24): 0.35, (96, LAST16): 0.45})
    assert decode_rows(p, replace(model, t_last24=0.4, t_last16=0.4)) == [(80, LAST32), (96, LAST16)]
    assert decode_rows(p, replace(model, t_last32=0.95)) == [(96, LAST16)]
    p = _probs({(72, LAST32): 0.45, (80, LAST32): 0.40, (88, LAST24): 0.6, (96, LAST16): 0.6})
    assert decode_rows(p, replace(model, joint=0.5)) == [(80, LAST32), (88, LAST24), (96, LAST16)]
    p = _probs({(16, UNNAMED): 0.9, (18, UNNAMED): 0.8, (32, UNNAMED): 0.5, (48, UNNAMED): 0.2,
                (80, LAST32): 0.9, (82, UNNAMED): 0.7})
    assert decode_rows(p, replace(model, t_cue=0.3, min_gap=4)) == [(16, UNNAMED), (32, UNNAMED), (80, LAST32)]
    entries = {(row, UNNAMED): 0.5 + row / 1000 for row in range(0, 80, 8)}
    entries[(100, LAST32)] = 0.9
    assert decode_rows(_probs(entries), replace(model, max_cues=4)) == [(56, UNNAMED), (64, UNNAMED), (72, UNNAMED), (100, LAST32)]
    assert decode_rows(np.zeros((0, 4), dtype=np.float32), model) == []


# ----------------------------------------------------------------------------- "never"


def test_never_is_model_minus_the_two_end_cues_on_random_tracks() -> None:
    for p, params in _random_cases(1500, seed=8):
        rows = decode_rows(p, replace(params, end_rule="never"))
        assert rows == _without_end_cues(_reference_rows(p, params))
        assert all(cls not in END_CLASSES for _, cls in rows)


def test_never_keeps_last32_the_joint_anchor_and_the_unnamed_cues() -> None:
    p = _probs({(72, LAST32): 0.45, (80, LAST32): 0.40, (88, LAST24): 0.6, (96, LAST16): 0.6, (20, UNNAMED): 0.8})
    assert decode_rows(p, DecodeParams(joint=0.5, end_rule="never")) == [(20, UNNAMED), (80, LAST32)]
    # without an anchor the stand-alone end cues are dropped as well
    assert decode_rows(p, DecodeParams(t_last32=0.95, end_rule="never")) == [(20, UNNAMED)]


def test_never_leaves_freed_slots_and_gaps_empty() -> None:
    """A dropped end cue's slot is not refilled and its bar still keeps unnamed cues min_gap away."""
    entries = {(row, UNNAMED): 0.5 + row / 1000 for row in range(0, 64, 8)}
    entries.update({(80, LAST32): 0.9, (88, LAST24): 0.9, (96, LAST16): 0.9})
    p = _probs(entries)
    params = DecodeParams(max_cues=8, min_gap=4, joint=0.0)
    model = decode_rows(p, params)
    assert len(model) == 8 and (88, LAST24) in model and (96, LAST16) in model
    assert decode_rows(p, replace(params, end_rule="never")) == _without_end_cues(model)  # 6 cues, not 8
    near = _probs({(80, LAST32): 0.9, (88, LAST24): 0.9, (89, UNNAMED): 0.6})
    assert decode_rows(near, replace(params, end_rule="never")) == [(80, LAST32)]  # bar 89 stays blocked


# ----------------------------------------------------------------------------- "always"


def test_always_sets_both_on_every_anchor_inside_the_track() -> None:
    p = _probs({(80, LAST32): 0.9})
    assert decode_rows(p) == [(80, LAST32)]
    assert decode_rows(p, DecodeParams(end_rule="always")) == [(80, LAST32), (88, LAST24), (96, LAST16)]
    near_end = _probs({(110, LAST32): 0.9})  # 110 + 16 is past the last row 119
    assert decode_rows(near_end, DecodeParams(end_rule="always")) == [(110, LAST32), (118, LAST24)]
    at_end = _probs({(115, LAST32): 0.9})
    assert decode_rows(at_end, DecodeParams(end_rule="always")) == [(115, LAST32)]


def test_always_sets_neither_without_last32() -> None:
    p = _probs({(80, LAST32): 0.2, (88, LAST24): 0.9, (96, LAST16): 0.9})
    params = DecodeParams(t_last32=0.95)
    assert decode_rows(p, params) == [(88, LAST24), (96, LAST16)]  # "model": stand-alone placement
    assert decode_rows(p, replace(params, end_rule="always")) == []


def test_always_respects_max_cues_by_dropping_the_lowest_unnamed_cues() -> None:
    entries = {(row, UNNAMED): 0.5 + row / 1000 for row in range(0, 80, 8)}
    entries[(100, LAST32)] = 0.9
    p = _probs(entries, n=130)
    assert decode_rows(p, DecodeParams(max_cues=5)) == [(48, UNNAMED), (56, UNNAMED), (64, UNNAMED), (72, UNNAMED), (100, LAST32)]
    assert decode_rows(p, DecodeParams(max_cues=5, end_rule="always")) == [
        (64, UNNAMED), (72, UNNAMED), (100, LAST32), (108, LAST24), (116, LAST16)
    ]
    for p_case, params in _random_cases(400, seed=9):
        rows = decode_rows(p_case, replace(params, end_rule="always"))
        assert len(rows) <= max(params.max_cues, 3) and len({row for row, _ in rows}) == len(rows)


def test_always_blocks_unnamed_cues_near_the_forced_cues() -> None:
    p = _probs({(80, LAST32): 0.9, (89, UNNAMED): 0.6, (40, UNNAMED): 0.6})
    params = DecodeParams(min_gap=4)
    assert decode_rows(p, params) == [(40, UNNAMED), (80, LAST32), (89, UNNAMED)]
    assert decode_rows(p, replace(params, end_rule="always")) == [(40, UNNAMED), (80, LAST32), (88, LAST24), (96, LAST16)]


def test_always_cues_carry_their_probability_as_score() -> None:
    record = make_record("x", [(bar_ms(16), "")])
    bar_index = np.arange(0, N_BARS)
    p = _probs({(80, LAST32): 0.8, (88, LAST24): 0.1})
    cues = decode_cues(record.beat_grid(), bar_index, p, DecodeParams(end_rule="always"))
    assert [(c.bar, c.name, c.score) for c in cues] == [(80, "last 32", pytest.approx(0.8)), (88, "last 24", pytest.approx(0.1)),
                                                        (96, "last 16", 0.0)]
    assert [c.pos_ms for c in cues] == [round(bar_ms(b)) for b in (80, 88, 96)]


# ----------------------------------------------------------------------------- "cluster"


def test_cluster_applies_always_only_to_the_listed_clusters() -> None:
    p = _probs({(80, LAST32): 0.9, (88, LAST24): 0.5})
    params = DecodeParams(end_rule="cluster", end_rule_clusters=("house", "dance"))
    always = [(80, LAST32), (88, LAST24), (96, LAST16)]
    model = [(80, LAST32), (88, LAST24)]
    assert decode_rows(p, params, cluster="house") == decode_rows(p, params, cluster="dance") == always
    for cluster in ("techno", "hardcore", "other"):
        assert decode_rows(p, params, cluster=cluster) == model
    with pytest.raises(ValueError, match="genre cluster"):
        decode_rows(p, params)
    assert decode_rows(p, DecodeParams(end_rule="cluster"), cluster="house") == model  # no cluster listed


def test_effective_end_rule() -> None:
    assert [effective_end_rule(DecodeParams(end_rule=rule)) for rule in ("model", "never", "always")] == ["model", "never", "always"]
    params = DecodeParams(end_rule="cluster", end_rule_clusters=("techno",))
    assert (effective_end_rule(params, "techno"), effective_end_rule(params, "house")) == ("always", "model")


def test_decode_track_passes_the_genre_cluster() -> None:
    record = make_record("x", [(bar_ms(16), "")])
    grid = record.beat_grid()
    bars = np.arange(0, N_BARS, dtype=np.int64)
    p = _probs({(80, LAST32): 0.9})
    params = DecodeParams(end_rule="cluster", end_rule_clusters=("hardcore",))

    def names(cluster: str) -> list[str]:
        track = TrackInput("x", cluster, grid, 240.0, bars, np.asarray(grid.bar_time(bars)), None)
        return [c.name for c in decode_track(track, p, params)]

    assert names("hardcore") == ["last 32", "last 24", "last 16"]
    assert names("techno") == ["last 32"]


def test_micro_f1_and_tune_use_the_sample_cluster() -> None:
    p = _probs({(80, LAST32): 0.9, (88, LAST24): 0.1})
    truth = frozenset({80, 88, 96})
    params = DecodeParams(end_rule="cluster", end_rule_clusters=("house",))
    assert micro_f1([Sample(p, truth, 3, "house")], params) == 1.0
    assert micro_f1([Sample(p, truth, 3, "techno")], params) == pytest.approx(2 / 4)
    with pytest.raises(ValueError, match="genre cluster"):
        micro_f1([Sample(p, truth, 3)], params)
    tuned = tune([Sample(p, truth, 3, "house")], params, sweeps=1)
    assert (tuned.end_rule, tuned.end_rule_clusters) == ("cluster", ("house",))


# ----------------------------------------------------------------------------- parameters and files


def test_param_grid_never_tunes_the_end_rule() -> None:
    assert list(PARAM_GRID) == ["t_last32", "joint", "t_last24", "t_last16", "min_gap", "t_cue"]


def test_invalid_end_rules_and_clusters_are_refused() -> None:
    assert END_RULES == ("model", "never", "always", "cluster")
    assert set(END_RULE_CLUSTER_NAMES) == {"techno", "house", "hardcore", "dance", "other"}
    with pytest.raises(ValueError, match="end_rule"):
        DecodeParams(end_rule="nie")
    with pytest.raises(ValueError, match="unknown genre clusters"):
        DecodeParams(end_rule="cluster", end_rule_clusters=("House",))
    with pytest.raises(ValueError, match="unknown genre clusters"):
        DecodeParams(end_rule="cluster", end_rule_clusters="house")  # a bare string is not a list of clusters


def test_clusters_from_json_become_a_hashable_tuple() -> None:
    params = DecodeParams(**json.loads(json.dumps(asdict(DecodeParams(end_rule="cluster", end_rule_clusters=("house", "dance"))))))
    assert params.end_rule_clusters == ("house", "dance") and params == DecodeParams(end_rule="cluster", end_rule_clusters=("house", "dance"))
    assert hash(params) == hash(replace(params))


def _old_fields(params: DecodeParams) -> dict:
    """The decode_params of a production.json / decode_params.json written before the end rule."""
    return {k: v for k, v in asdict(params).items() if k not in ("end_rule", "end_rule_clusters")}


def test_old_production_json_without_the_fields_still_loads(tmp_path: Path) -> None:
    path = write_production(tmp_path / "prod")
    document = json.loads((path / predict.PRODUCTION_FILE).read_text(encoding="utf-8"))
    document["decode_params"] = _old_fields(DecodeParams(t_cue=0.45, min_gap=2, t_last32=0.25, t_last24=0.3, t_last16=0.3))
    assert sorted(document["decode_params"]) == ["joint", "max_cues", "min_gap", "t_cue", "t_last16", "t_last24", "t_last32"]
    (path / predict.PRODUCTION_FILE).write_text(json.dumps(document), encoding="utf-8")
    params = predict.load_production(path).params
    assert params == DecodeParams(t_cue=0.45, min_gap=2, t_last32=0.25, t_last24=0.3, t_last16=0.3)
    assert (params.end_rule, params.end_rule_clusters) == ("model", ())


def test_end_rule_round_trips_through_production_json(tmp_path: Path) -> None:
    params = DecodeParams(t_cue=0.45, end_rule="cluster", end_rule_clusters=("house",))
    predict.save_production(predict.load_production(write_production(tmp_path / "a")).model, params, {}, tmp_path / "b")
    assert predict.load_production(tmp_path / "b").params == params


def test_old_decode_params_json_still_loads(tmp_path: Path) -> None:
    final = DecodeParams(t_cue=0.45, min_gap=2)
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / PARAMS_FILE).write_text(json.dumps({"folds": {}, "final": _old_fields(final)}), encoding="utf-8")
    assert load_final_params("x", tmp_path) == final


# ----------------------------------------------------------------------------- the real CV probabilities

@pytest.mark.library
def test_cv_re_decode_of_the_ensemble_probabilities(library_reference) -> None:
    """Read-only on experiments/ensemble (CV folds 0-4 only), data/index.jsonl, data/folds.json and the feature cache.

    "model" reproduces the stored oof.jsonl cue for cue, "never" differs from it only by the
    removed "last 24" / "last 16" and "always" reproduces the F1 of the endcues analysis. Track
    number, F1 values and the folds fingerprint when they were taken come from the reference
    file of the local library (cv_decode).
    """
    ref = library_reference["cv_decode"]
    exp = EXPERIMENTS_DIR / "ensemble"
    files = [probs_path("ensemble", fold) for fold in CV_FOLDS]
    if not FOLDS_PATH.exists() or not all(f.is_file() for f in files) or not (exp / PARAMS_FILE).is_file():
        pytest.skip("ensemble CV probabilities or data/folds.json missing")
    if load_folds(FOLDS_PATH).index_fingerprint != ref["folds_fingerprint"]:
        pytest.skip("data/folds.json changed since the reference numbers were taken")
    dataset = default_dataset()
    fold_params = {int(k): DecodeParams(**v) for k, v in json.loads((exp / PARAMS_FILE).read_text(encoding="utf-8"))["folds"].items()}
    tracks = {}
    for fold, path in zip(CV_FOLDS, files, strict=True):
        probs = read_probs(path)
        check_probs(probs, dataset, fold)
        for tid, p in probs.items():
            record = dataset.record(tid)
            tracks[tid] = (fold, record, bar_index_of(tid, dataset), p)
    assert len(tracks) == ref["tracks"]

    def decode_all(**changes: object) -> dict:
        return {
            tid: decode_cues(record.beat_grid(), bars, p, replace(fold_params[fold], **changes), cluster=record.genre_cluster)
            for tid, (fold, record, bars, p) in tracks.items()
        }

    def f1(predictions: dict) -> float:
        report = evaluate(
            predictions,
            {tid: t[1] for tid, t in tracks.items()},
            bar_ranges={tid: dataset.bar_range(tid) for tid in tracks},
            fold_of={tid: t[0] for tid, t in tracks.items()},
            n_boot=0,
        )
        return report["exact"]["f1"]

    model, never, always = decode_all(), decode_all(end_rule="never"), decode_all(end_rule="always")
    stored = {row.track_id: row.cues for row in read_oof(exp / "oof.jsonl")}
    assert model == {tid: stored[tid] for tid in tracks}
    for tid in tracks:
        assert never[tid] == [c for c in model[tid] if c.name not in ("last 24", "last 16")], tid
        assert [c for c in always[tid] if c.name == "last 32"] == [c for c in model[tid] if c.name == "last 32"], tid
    assert any(len(never[tid]) < len(model[tid]) for tid in tracks)
    assert f1(model) == pytest.approx(ref["f1_model"], abs=0.0005)
    assert f1(always) == pytest.approx(ref["f1_always"], abs=0.002)
