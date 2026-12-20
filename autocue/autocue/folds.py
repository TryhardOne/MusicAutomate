"""Locked test set and cross-validation folds (data/folds.json).

Every usable track gets fold -1 (the LOCKED TEST SET, about 10 %) or one of the
cross-validation folds 0..4, stratified by genre_cluster with a fixed seed.

Tracks of the same song share a fold. Two tracks are linked when their base titles agree
once all spaces are removed ("Love Parade" = "Loveparade") and they share an artist of
their artist fields, where artist names of at least FUZZY_ARTIST_MIN_LENGTH characters
may differ by one edit ("Schuhmacher" = "Schumacher"). The base title drops bracketed
parts, mix names after a further " - " and "feat." credits. Groups are the connected
components of these links, so the plain key "first artist + base title" never splits a
group, and "A, B - X" ends up together with "B - X (C Remix)". File names without " - "
have no artist; they join every track with the same base title. Covers credited only to
a new artist are not recognised.

The file is written once: create_folds refuses to overwrite it unless force=True, and
python -m autocue.folds prints the existing assignment unless --force is given.
"""

import argparse
import hashlib
import json
import os
import random
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from autocue.library import TrackRecord, load_index
from autocue.paths import FOLDS_PATH, INDEX_PATH

TEST_FOLD = -1
N_CV_FOLDS = 5
CV_FOLDS = tuple(range(N_CV_FOLDS))
DEFAULT_SEED = 20261115
TEST_FRACTION = 0.10
FOLDS_FORMAT_VERSION = 1
FUZZY_ARTIST_MIN_LENGTH = 8

_ARTIST_SEPARATORS = re.compile(
    r"\s*,\s*|\s*;\s*|\s+(?:&|\+|and|x|vs\.?|feat\.?|ft\.?|featuring|with)\s+", re.IGNORECASE
)
_FEAT_CREDIT = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)
_BRACKETED = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_UNCLOSED_BRACKET = re.compile(r"\s*[(\[].*$")


@dataclass(frozen=True)
class SongName:
    """Artists and base title parsed from a file name, both normalised."""

    artists: tuple[str, ...]
    base_title: str

    @property
    def strict_key(self) -> str:
        """The plain grouping key: first artist plus base title."""
        return f"{self.artists[0] if self.artists else ''}|{self.base_title}"


@dataclass
class FoldAssignment:
    """Track id -> fold (-1 = locked test set) and track id -> song group key."""

    folds: dict[str, int]
    groups: dict[str, str]
    seed: int = DEFAULT_SEED
    n_folds: int = N_CV_FOLDS
    test_fraction: float = TEST_FRACTION
    index_fingerprint: str = ""
    created: str = ""
    meta: dict = field(default_factory=dict)

    def ids(self, fold: int) -> list[str]:
        """Sorted track ids of one fold."""
        return sorted(tid for tid, f in self.folds.items() if f == fold)

    def validate(self) -> None:
        """Raise ValueError when a fold is out of range or a song group spans two folds."""
        if self.folds.keys() != self.groups.keys():
            raise ValueError("folds and groups cover different tracks")
        allowed = {TEST_FOLD, *range(self.n_folds)}
        bad = {f for f in self.folds.values() if f not in allowed}
        if bad:
            raise ValueError(f"unknown fold numbers {sorted(bad)}")
        fold_of_group: dict[str, int] = {}
        for tid, group in self.groups.items():
            if fold_of_group.setdefault(group, self.folds[tid]) != self.folds[tid]:
                raise ValueError(f"song group {group!r} spans several folds")


def normalise(text: str) -> str:
    """Case-folded text without accents and punctuation, single spaces, '&' -> 'and'."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()
    plain = plain.replace("&", " and ").replace("_", " ")
    return " ".join(re.sub(r"[^\w\s]", "", plain).split())


def parse_song(rel_path: str) -> SongName:
    """Artists and base title of 'Folder/Artist A, Artist B - Title (Mix).mp3'."""
    stem = rel_path.rsplit("/", 1)[-1]
    stem = stem[: -len(".mp3")] if stem.lower().endswith(".mp3") else stem
    artist_field, sep, title = stem.partition(" - ")
    if not sep:
        artist_field, title = "", stem
    artists = tuple(dict.fromkeys(a for a in (normalise(p) for p in _ARTIST_SEPARATORS.split(artist_field)) if a))
    return SongName(artists, base_title(title))


def base_title(title: str) -> str:
    """Normalised title without bracketed parts, mix names after ' - ' and feat. credits."""
    previous = None
    stripped = title
    while stripped != previous:
        previous, stripped = stripped, _BRACKETED.sub(" ", stripped)
    stripped = _UNCLOSED_BRACKET.sub("", stripped)
    stripped = stripped.split(" - ", 1)[0]
    stripped = _FEAT_CREDIT.sub("", stripped)
    return normalise(stripped) or normalise(title)


def group_tracks(records: Iterable[TrackRecord]) -> dict[str, str]:
    """Track id -> song group key (see module docstring); the key is the group's smallest strict key."""
    songs = {r.id: parse_song(r.rel_path) for r in records}
    parent = {tid: tid for tid in songs}

    def find(tid: str) -> str:
        while parent[tid] != tid:
            parent[tid] = parent[parent[tid]]
            tid = parent[tid]
        return tid

    def union(a: str, b: str) -> None:
        root_a, root_b = find(a), find(b)
        if root_a != root_b:
            parent[max(root_a, root_b)] = min(root_a, root_b)

    by_title: dict[str, list[str]] = defaultdict(list)
    for tid in sorted(songs):
        by_title[songs[tid].base_title.replace(" ", "")].append(tid)
    for tids in by_title.values():
        for i, a in enumerate(tids):
            for b in tids[i + 1 :]:
                if _share_an_artist(songs[a].artists, songs[b].artists):
                    union(a, b)
    members: dict[str, list[str]] = defaultdict(list)
    for tid in songs:
        members[find(tid)].append(tid)
    groups: dict[str, str] = {}
    for tids in members.values():
        key = min(songs[t].strict_key for t in tids)
        groups.update(dict.fromkeys(tids, key))
    return groups


def _share_an_artist(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """True when the artist lists name a common artist; a name without artist matches every list."""
    if not a or not b:
        return True
    return any(_same_artist(x, y) for x in a for y in b)


def _same_artist(x: str, y: str) -> bool:
    if x == y:
        return True
    return min(len(x), len(y)) >= FUZZY_ARTIST_MIN_LENGTH and _one_edit_apart(x, y)


def _one_edit_apart(x: str, y: str) -> bool:
    """True when one substitution, insertion or deletion turns x into y (x != y)."""
    if len(x) > len(y):
        x, y = y, x
    if len(y) - len(x) > 1:
        return False
    i = next((k for k, (cx, cy) in enumerate(zip(x, y)) if cx != cy), len(x))
    rest = i + 1 if len(x) == len(y) else i
    return x[rest:] == y[i + 1 :]


def assign_folds(
    records: Iterable[TrackRecord],
    seed: int = DEFAULT_SEED,
    n_folds: int = N_CV_FOLDS,
    test_fraction: float = TEST_FRACTION,
) -> FoldAssignment:
    """Group-aware, cluster-stratified assignment of every usable record (pure function).

    Each group takes its most common genre_cluster as stratum. Within a stratum the groups
    are shuffled with the seed, sorted by size (largest first) and each goes to the fold
    that would be least full relative to its target after taking it (target: test_fraction
    of the stratum for the locked test set, the rest split evenly over the CV folds), ties
    broken at random. Relative fill keeps multi-track groups spread over all folds in
    proportion, the locked test set included.
    """
    usable = sorted((r for r in records if r.usable), key=lambda r: r.id)
    groups = group_tracks(usable)
    cluster_of = {r.id: r.genre_cluster for r in usable}
    members: dict[str, list[str]] = defaultdict(list)
    for tid in sorted(groups):
        members[groups[tid]].append(tid)
    strata: dict[str, list[str]] = defaultdict(list)
    for key in sorted(members):
        clusters = Counter(cluster_of[t] for t in members[key])
        strata[min(clusters, key=lambda c: (-clusters[c], c))].append(key)
    labels = (TEST_FOLD, *range(n_folds))
    shares = (test_fraction, *([(1.0 - test_fraction) / n_folds] * n_folds))
    rng = random.Random(seed)
    folds: dict[str, int] = {}
    for stratum in sorted(strata):
        keys = strata[stratum]
        rng.shuffle(keys)
        keys.sort(key=lambda k: -len(members[k]))
        size = sum(len(members[k]) for k in keys)
        targets = {f: share * size for f, share in zip(labels, shares)}
        counts = dict.fromkeys(labels, 0)
        for key in keys:
            n = len(members[key])
            tie_break = {f: rng.random() for f in labels}
            fold = min(labels, key=lambda f: ((counts[f] + n) / targets[f], tie_break[f]))
            counts[fold] += n
            folds.update(dict.fromkeys(members[key], fold))
    return FoldAssignment(
        folds=dict(sorted(folds.items())),
        groups=dict(sorted(groups.items())),
        seed=seed,
        n_folds=n_folds,
        test_fraction=test_fraction,
        index_fingerprint=index_fingerprint(usable),
    )


def index_fingerprint(records: Iterable[TrackRecord]) -> str:
    """Short hash of the sorted ids of the usable records."""
    ids = sorted(r.id for r in records if r.usable)
    return hashlib.sha1("\n".join(ids).encode()).hexdigest()[:16]


def write_folds(assignment: FoldAssignment, path: Path = FOLDS_PATH, force: bool = False) -> None:
    """Write the assignment as JSON; FileExistsError when the file exists and force is False."""
    path = Path(path)
    if path.exists() and not force:
        raise FileExistsError(f"{path} exists; regenerating the folds needs force=True")
    assignment.validate()
    payload = {
        "version": FOLDS_FORMAT_VERSION,
        "seed": assignment.seed,
        "n_folds": assignment.n_folds,
        "test_fraction": assignment.test_fraction,
        "test_fold": TEST_FOLD,
        "created": assignment.created or datetime.now().isoformat(timespec="seconds"),
        "index_fingerprint": assignment.index_fingerprint,
        "n_tracks": len(assignment.folds),
        "meta": assignment.meta,
        "folds": assignment.folds,
        "groups": assignment.groups,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load_folds(path: Path = FOLDS_PATH) -> FoldAssignment:
    """Read and validate data/folds.json."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("version") != FOLDS_FORMAT_VERSION:
        raise ValueError(f"unsupported folds format {data.get('version')!r}")
    assignment = FoldAssignment(
        folds={tid: int(f) for tid, f in data["folds"].items()},
        groups=dict(data["groups"]),
        seed=data["seed"],
        n_folds=data["n_folds"],
        test_fraction=data["test_fraction"],
        index_fingerprint=data["index_fingerprint"],
        created=data["created"],
        meta=data.get("meta", {}),
    )
    assignment.validate()
    return assignment


def create_folds(
    records: Sequence[TrackRecord] | None = None,
    path: Path = FOLDS_PATH,
    force: bool = False,
    seed: int = DEFAULT_SEED,
) -> FoldAssignment:
    """Assign folds for the index (default data/index.jsonl) and write them once."""
    if Path(path).exists() and not force:
        raise FileExistsError(f"{path} exists; regenerating the folds needs force=True")
    records = load_index(INDEX_PATH) if records is None else records
    assignment = assign_folds(records, seed=seed)
    assignment.meta = {"group_stats": group_stats(assignment.groups, records)}
    write_folds(assignment, path, force=force)
    return assignment


def group_stats(groups: dict[str, str], records: Iterable[TrackRecord], n_examples: int = 10) -> dict:
    """Group counts, size distribution, groups the strict key would split, and examples."""
    rel_path = {r.id: r.rel_path for r in records}
    members: dict[str, list[str]] = defaultdict(list)
    for tid, key in sorted(groups.items()):
        members[key].append(tid)
    multi = sorted((k for k in members if len(members[k]) > 1), key=lambda k: (-len(members[k]), k))
    strict = {tid: parse_song(rel_path[tid]).strict_key for tid in groups}
    beyond_strict = [k for k in multi if len({strict[t] for t in members[k]}) > 1]
    return {
        "tracks": len(groups),
        "groups": len(members),
        "groups_multi": len(multi),
        "tracks_in_multi": sum(len(members[k]) for k in multi),
        "size_distribution": dict(sorted(Counter(len(m) for m in members.values()).items())),
        "groups_beyond_strict_key": len(beyond_strict),
        "examples": [sorted(rel_path[t] for t in members[k]) for k in multi[:n_examples]],
        "examples_beyond_strict_key": [sorted(rel_path[t] for t in members[k]) for k in beyond_strict[:n_examples]],
    }


def fold_table(assignment: FoldAssignment, records: Iterable[TrackRecord]) -> dict[str, dict[int, int]]:
    """genre_cluster -> fold -> track count (plus the row 'gesamt')."""
    cluster_of = {r.id: r.genre_cluster for r in records}
    table: dict[str, dict[int, int]] = defaultdict(lambda: dict.fromkeys((TEST_FOLD, *range(assignment.n_folds)), 0))
    for tid, fold in assignment.folds.items():
        table[cluster_of.get(tid, "?")][fold] += 1
        table["gesamt"][fold] += 1
    return dict(sorted(table.items(), key=lambda kv: (kv[0] == "gesamt", kv[0])))


def _print_summary(assignment: FoldAssignment, records: list[TrackRecord]) -> None:
    labels = (TEST_FOLD, *range(assignment.n_folds))
    header = "Cluster".ljust(10) + "".join(("Test" if f == TEST_FOLD else f"Fold {f}").rjust(8) for f in labels)
    print(header + "  gesamt")
    for cluster, row in fold_table(assignment, records).items():
        print(cluster.ljust(10) + "".join(str(row[f]).rjust(8) for f in labels) + str(sum(row.values())).rjust(8))
    stats = assignment.meta.get("group_stats") or group_stats(assignment.groups, records)
    print(
        f"Song-Gruppen: {stats['groups']} für {stats['tracks']} Tracks; {stats['groups_multi']} Gruppen mit"
        f" mehreren Tracks ({stats['tracks_in_multi']} Tracks), davon {stats['groups_beyond_strict_key']}"
        " nur über Zweit-Artists verbunden"
    )
    print("Beispiele:")
    for example in stats["examples"]:
        print("  " + " | ".join(example))
    current = index_fingerprint(records)
    if current != assignment.index_fingerprint:
        new = sum(1 for r in records if r.usable and r.id not in assignment.folds)
        print(f"Hinweis: Der Index hat sich seit der Fold-Erzeugung geändert ({new} nutzbare Tracks ohne Fold).")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Locked-Test-Set und CV-Folds einmalig erzeugen bzw. anzeigen.")
    parser.add_argument("--out", type=Path, default=FOLDS_PATH, help="Fold-Datei (JSON)")
    parser.add_argument("--force", action="store_true", help="bestehende Fold-Datei bewusst neu erzeugen")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Zufalls-Seed der Zuordnung")
    args = parser.parse_args(argv)
    records = load_index(INDEX_PATH)
    if args.out.exists() and not args.force:
        print(f"Fold-Datei existiert bereits und bleibt unverändert: {args.out.as_posix()}")
        assignment = load_folds(args.out)
    else:
        assignment = create_folds(records, args.out, force=args.force, seed=args.seed)
        print(f"Fold-Datei geschrieben: {args.out.as_posix()}")
    _print_summary(assignment, records)


if __name__ == "__main__":
    main()
