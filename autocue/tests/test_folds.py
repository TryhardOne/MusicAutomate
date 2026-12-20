"""Tests of autocue.folds: name parsing, song groups, deterministic stratified folds, write-once file."""

import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import pytest
from test_dataset import bar_ms, make_record

from autocue.folds import (
    CV_FOLDS,
    TEST_FOLD,
    assign_folds,
    base_title,
    create_folds,
    group_tracks,
    index_fingerprint,
    load_folds,
    normalise,
    parse_song,
    write_folds,
)
from autocue.paths import FOLDS_PATH

CLUSTERS = ("techno", "house", "hardcore", "dance", "other")


def _track(tid: str, rel_path: str, cluster: str = "techno"):
    return make_record(tid, [(bar_ms(16), "")], rel_path=rel_path, cluster=cluster)


def _synthetic_library(n: int = 1000, seed: int = 0) -> list:
    rng = random.Random(seed)
    records = []
    for i in range(n):
        cluster = rng.choices(CLUSTERS, weights=(45, 20, 20, 14, 1))[0]
        song = i if rng.random() > 0.1 else rng.randrange(max(i, 1))  # ~10 % remixes of earlier songs
        mix = "" if song == i else f" (Remixer {i} Remix)"
        records.append(_track(f"{i:04d}", f"{cluster}/Artist {song} - Song {song}{mix}.mp3", cluster))
    return records


@pytest.mark.parametrize(
    ("rel_path", "artists", "title"),
    [
        ("Techno/Artist A, Artist B - Title (Extended Mix).mp3", ("artist a", "artist b"), "title"),
        ("House/MADDOW Feat. Manela - What You Said (Extended Mix).mp3", ("maddow", "manela"), "what you said"),
        ("Dance/Esh, Huts - Safe & Sound feat. Mary Jensen (ESH Extended Remix).mp3", ("esh", "huts"), "safe and sound"),
        ("Hardcore/Hysta - Gabber Madness (Dr Donk Remix - Extended).mp3", ("hysta",), "gabber madness"),
        ("Electro House/Laidback Luke, Tujamo - S.A.X. - Original Mix.mp3", ("laidback luke", "tujamo"), "sax"),
        ("Tech House/Westend, No_Me - Push To Start(Original Mix).mp3", ("westend", "no me"), "push to start"),
        ("Electro House/Uberjak'd -  Twisted.mp3", ("uberjakd",), "twisted"),
        ("Bounce/In Da Club (Shameless & PhatWhore's Bootleg).mp3", (), "in da club"),
        ("Dance/LUM!X & Hyperclap - Major Tom (Extended Mix) [Spinnin Records].mp3", ("lumx", "hyperclap"), "major tom"),
        ("Hard/Brisk x S3RL ft Tamika - History Maker (DJ Edit).mp3", ("brisk", "s3rl", "tamika"), "history maker"),
        ("Melodic Techno/Elias Doré - Asura (Unclosed Remix.mp3", ("elias dore",), "asura"),
    ],
)
def test_parse_song(rel_path: str, artists: tuple[str, ...], title: str) -> None:
    song = parse_song(rel_path)
    assert song.artists == artists
    assert song.base_title == title


def test_normalise_strips_accents_case_and_punctuation() -> None:
    assert normalise("Tiësto’s  Big-Room!") == normalise("TIESTOS BIGROOM") == "tiestos bigroom"
    assert base_title("(Intro)") == "intro"  # a title made only of brackets keeps its text


def test_groups_join_remixes_second_artists_and_artistless_names() -> None:
    records = [
        _track("1", "Happy Hardcore/S3RL - Bass Slut (Original Mix).mp3"),
        _track("2", "Hardcore/S3RL - Bass Slut (NEKA Remix).mp3"),
        _track("3", "Happy Hardcore/Tamika, S3RL, Tha Apex - Bass Slut (Tha Apex Remix).mp3"),
        _track("4", "Bass House/Tujamo, SEVEK - In Da Club (Extended Mix).mp3"),
        _track("5", "Bounce/In Da Club (Shameless Bootleg).mp3"),
        _track("6", "Dance/Other Artist - Bass Slut.mp3"),
        _track("7", "Techno/S3RL - MTC.mp3"),
    ]
    groups = group_tracks(records)
    assert groups["1"] == groups["2"] == groups["3"]
    assert groups["4"] == groups["5"]
    assert len({groups["1"], groups["4"], groups["6"], groups["7"]}) == 4


def test_groups_join_spelling_variants() -> None:
    records = [
        _track("1", "Trance/Da Hool - Meet Her At The Loveparade (Hooligans 2001 Club Remix).mp3"),
        _track("2", "Trance/Da Hool - Meet Her At The Love Parade (RBX Edit).mp3"),
        _track("3", "Techno/Thomas Schuhmacher - When I Rock.mp3"),
        _track("4", "Techno/Thomas Schumacher - When I Rock (A.D.H.S. Remix).mp3"),
        _track("5", "House/DJ Bo - Party.mp3"),
        _track("6", "House/DJ Mo - Party.mp3"),  # short names one letter apart stay different artists
        _track("7", "Techno/Thomas Schumacher - When I Roll.mp3"),
    ]
    groups = group_tracks(records)
    assert groups["1"] == groups["2"]
    assert groups["3"] == groups["4"] != groups["7"]
    assert groups["5"] != groups["6"]


def _multi_group_share_in_test(assignment) -> float:
    sizes = Counter(assignment.groups.values())
    multi = [tid for tid, group in assignment.groups.items() if sizes[group] > 1]
    return sum(assignment.folds[tid] == TEST_FOLD for tid in multi) / len(multi)


def test_multi_track_groups_reach_the_locked_test_set() -> None:
    """Song families are spread like single tracks: about 10 % of them land in the test fold."""
    records = _synthetic_library()
    shares = [_multi_group_share_in_test(assign_folds(records, seed=seed)) for seed in range(10)]
    assert all(share > 0 for share in shares)
    assert 0.06 <= sum(shares) / len(shares) <= 0.14


def test_assignment_is_deterministic_and_order_independent() -> None:
    records = _synthetic_library()
    shuffled = records[:]
    random.Random(5).shuffle(shuffled)
    first, second = assign_folds(records), assign_folds(shuffled)
    assert first.folds == second.folds and first.groups == second.groups
    assert assign_folds(records, seed=1).folds != first.folds


def test_groups_never_span_folds_and_strata_are_balanced() -> None:
    records = _synthetic_library()
    assignment = assign_folds(records)
    assignment.validate()
    fold_of_group = defaultdict(set)
    for tid, group in assignment.groups.items():
        fold_of_group[group].add(assignment.folds[tid])
    assert all(len(f) == 1 for f in fold_of_group.values())
    assert any(Counter(assignment.groups.values())[g] > 1 for g in fold_of_group)
    per_cluster = defaultdict(Counter)
    for r in records:
        per_cluster[r.genre_cluster][assignment.folds[r.id]] += 1
    for cluster, counts in per_cluster.items():
        total = sum(counts.values())
        if total >= 100:
            assert abs(counts[TEST_FOLD] / total - 0.10) < 0.02, cluster
            for fold in CV_FOLDS:
                assert abs(counts[fold] / total - 0.18) < 0.03, (cluster, fold)


def test_only_usable_tracks_get_a_fold() -> None:
    records = _synthetic_library(50)
    records[0].usable = False
    assert records[0].id not in assign_folds(records).folds


def test_folds_file_is_written_once(tmp_path: Path) -> None:
    records = _synthetic_library(200)
    path = tmp_path / "folds.json"
    created = create_folds(records, path)
    assert load_folds(path).folds == created.folds
    with pytest.raises(FileExistsError):
        create_folds(records, path)
    with pytest.raises(FileExistsError):
        write_folds(created, path)
    regenerated = create_folds(records, path, force=True, seed=99)
    assert load_folds(path).folds == regenerated.folds != created.folds


def test_load_rejects_a_group_spanning_two_folds(tmp_path: Path) -> None:
    path = tmp_path / "folds.json"
    create_folds(_synthetic_library(200), path)
    data = json.loads(path.read_text(encoding="utf-8"))
    group = Counter(data["groups"].values()).most_common(1)[0][0]
    members = [t for t, g in data["groups"].items() if g == group]
    data["folds"][members[0]] = (data["folds"][members[0]] + 1) % 5
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="spans"):
        load_folds(path)


@pytest.mark.library
def test_real_library_assignment(library_records: list) -> None:
    assignment = assign_folds(library_records)
    assignment.validate()
    usable = [r for r in library_records if r.usable]
    assert set(assignment.folds) == {r.id for r in usable}
    share = sum(f == TEST_FOLD for f in assignment.folds.values()) / len(usable)
    assert 0.09 <= share <= 0.11
    assert 0.05 <= _multi_group_share_in_test(assignment) <= 0.15
    assert assign_folds(list(reversed(library_records))).folds == assignment.folds


@pytest.mark.library
def test_stored_folds_match_the_current_index(library_records: list) -> None:
    """data/folds.json is valid and, while the library is unchanged, exactly reproducible from its seed."""
    if not FOLDS_PATH.exists():
        pytest.skip("data/folds.json not created yet")
    stored = load_folds(FOLDS_PATH)
    if stored.index_fingerprint != index_fingerprint(library_records):
        pytest.skip("library changed since the folds were created")
    assert assign_folds(library_records, seed=stored.seed).folds == stored.folds
