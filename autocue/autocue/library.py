"""Read-only library scan and the track index (data/index.jsonl, one JSON object per MP3).

    records = scan_library()      # rescan the library and rewrite the index
    records = load_index()        # read the index written earlier
    grid = record.beat_grid()     # autocue.grid.Grid or None

A record is usable when it has a beat grid with markers and at least one cue. Cue fields
beat / bar / delta_ms / on_bar refer to that grid (None / False without one).

python -m autocue.library rescans the library and prints a German summary.
"""

import argparse
import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from mutagen import MutagenError
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

from autocue import state
from autocue.grid import BEATS_PER_BAR, Grid
from autocue.paths import ALLOWED_MACHINES, INDEX_PATH, LIBRARY_ROOT, OWNER_EXCLUDED_FOLDERS
from autocue.serato_tags import (
    BEATGRID,
    MARKERS2,
    MARKERS_V1,
    CueEntry,
    geobs_from_tags,
    parse_beatgrid,
    parse_markers2,
)
from autocue.surrogates import json_text, utf8_bytes

# Folder name -> cluster, as in the March 2026 prototype; other folders map to "other".
GENRE_CLUSTERS: dict[str, tuple[str, ...]] = {
    "techno": ("Techno", "Hard Techno", "Melodic Techno", "Hypertechno", "Minimal Techno", "Industrial", "Dark House"),
    "house": (
        "House", "Deep House", "Bass House", "Future House", "Tech House", "Electro House", "Progressive House",
        "Slap House", "Funky House", "Jackin House", "Acid House", "Bassline House", "Euro House", "Speed House",
        "Melodic House", "Hard House", "Phonk House",
    ),
    "hardcore": ("Hardcore", "Happy Hardcore", "Hardstyle", "Hard Dance", "Hardtekk", "Hardbass", "Hard"),
    "dance": (
        "Dance", "Bounce", "Trance", "HandsUp", "Big Room", "Mainstage", "Eurodance", "Phonk", "Drum & Bass", "Trap",
    ),
}
_CLUSTER_OF_FOLDER = {folder: cluster for cluster, folders in GENRE_CLUSTERS.items() for folder in folders}

CUE_CLASSES = ("none", "last32", "last24", "last16")
# "last 32", "last  32", "LAST 32!", "lat 32", "last24", "220 bpm / last 32", ...
_LAST_N = re.compile(r"\bla?s?t\s*(32|24|16)(?!\d)", re.IGNORECASE)

ON_BEAT_TOLERANCE = 0.125  # beats

# Genre folders left alone, matched ignoring case, spaces, "-" and "_"; excluded_folders() gives
# the list of THIS computer. The one source for proposals (predict), status, the choice of
# training examples (trainset) and the texts and counts of the CLI. On every computer:
# "samples" (scratch samples and vocal snippets, no music).
EXCLUDED_FOLDERS = ("samples",)
# Folders the owner names in his owner file (OWNER_EXCLUDED_FOLDERS, copied from autocue.paths; () without
# a usable file); only on a computer of paths.ALLOWED_MACHINES - in another user's library such a folder
# is music like any other.


@dataclass
class CueRecord:
    """One hot cue of a track; color is "rrggbb", cls one of CUE_CLASSES."""

    slot: int
    pos_ms: int
    name: str
    color: str
    cls: str
    beat: float | None = None
    bar: int | None = None
    delta_ms: float | None = None
    on_bar: bool = False


@dataclass
class GridMarkers:
    """Markers of the "Serato BeatGrid" frame; all lists empty and bpm None for an empty grid."""

    positions_s: list[float]
    beats_to_next: list[int]
    bpm: float | None


@dataclass
class TrackRecord:
    """Index entry of one MP3 (see module docstring); grid is None without a BeatGrid frame."""

    id: str
    path: str
    rel_path: str
    genre_folder: str
    genre_cluster: str
    tcon: str | None
    bpm_tag: float | None
    duration_s: float | None
    size: int
    mtime: float
    grid: GridMarkers | None
    has_markers2: bool
    has_markers_v1: bool
    has_grid: bool
    usable: bool
    cues: list[CueRecord] = field(default_factory=list)
    error: str | None = None

    def beat_grid(self) -> Grid | None:
        """The track's Grid, or None when it has no usable grid."""
        if not self.has_grid or self.grid is None:
            return None
        return Grid(tuple(self.grid.positions_s), tuple(self.grid.beats_to_next), self.grid.bpm)

    def to_json(self) -> str:
        return json_text(asdict(self))

    @classmethod
    def from_json(cls, line: str) -> "TrackRecord":
        data = json.loads(line)
        data["cues"] = [CueRecord(**cue) for cue in data["cues"]]
        if data["grid"] is not None:
            data["grid"] = GridMarkers(**data["grid"])
        return cls(**data)


def track_id(rel_path: str) -> str:
    """Stable short id of a track: hash of its POSIX path relative to the library root.

    A name with a lone surrogate (not writable as UTF-8) gets a stable id as well (surrogates.utf8_bytes);
    every other name keeps the id it always had.
    """
    return hashlib.sha1(utf8_bytes(rel_path)).hexdigest()[:12]


def genre_cluster(genre_folder: str) -> str:
    """techno / house / hardcore / dance / other for a genre folder name."""
    return _CLUSTER_OF_FOLDER.get(genre_folder, "other")


def folder_key(name: str) -> str:
    """A folder name without case, spaces, "-" and "_" (how folder names are compared)."""
    return re.sub(r"[\s_-]", "", name.lower())


def excluded_folders() -> tuple[str, ...]:
    """The excluded genre folders on this computer: EXCLUDED_FOLDERS, plus OWNER_EXCLUDED_FOLDERS on the owner's.

    The computer name is read at every call (state.machine_name: under test AUTOCUE_MACHINE),
    never frozen at the import.
    """
    if state.machine_name() in ALLOWED_MACHINES:
        return EXCLUDED_FOLDERS + OWNER_EXCLUDED_FOLDERS
    return EXCLUDED_FOLDERS


def is_excluded_folder(genre_folder: str) -> bool:
    """True for a genre folder in excluded_folders(), ignoring case, spaces, "-" and "_"."""
    key = folder_key(genre_folder)
    return any(key == folder_key(name) for name in excluded_folders())


def genre_folder_of(path: str | Path, root: str | Path | None) -> str:
    """The genre folder of a file - the one folder that decides whether it is excluded (stage "fein" F6.6).

    Inside root: the first folder under it ("" for a file directly in root), as scan_track records it;
    folders above root never count. Outside root (or root None): the folder that holds the file, as
    predict.scan_file records it. Only status asks this function; vorschlag scans on its own and gives the same
    folder (tests/test_genre_folder.py holds the two together).
    """
    path = Path(path)
    if root is not None:
        try:
            parts = path.relative_to(Path(root)).parts
        except ValueError:
            parts = None
        if parts is not None:
            return parts[0] if len(parts) > 1 else ""
    return path.parent.name


def cue_class(name: str) -> str:
    """last32 / last24 / last16 for countdown cue names (tolerant spelling), otherwise none."""
    match = _LAST_N.search(name)
    return f"last{match.group(1)}" if match else "none"


def scan_track(path: Path, root: Path) -> TrackRecord:
    """Read one MP3 (read-only) into a TrackRecord; tag problems end up in record.error."""
    rel_path = path.relative_to(root).as_posix()
    parts = rel_path.split("/")
    genre_folder = parts[0] if len(parts) > 1 else ""
    stat = path.stat()
    record = TrackRecord(
        id=track_id(rel_path),
        path=path.as_posix(),
        rel_path=rel_path,
        genre_folder=genre_folder,
        genre_cluster=genre_cluster(genre_folder),
        tcon=None,
        bpm_tag=None,
        duration_s=None,
        size=stat.st_size,
        mtime=stat.st_mtime,
        grid=None,
        has_markers2=False,
        has_markers_v1=False,
        has_grid=False,
        usable=False,
    )
    try:
        audio = MP3(os.fspath(path))
    except MutagenError as exc:
        record.error = f"mp3: {exc}"
        return record
    record.duration_s = round(audio.info.length, 4)
    record.tcon = _text_frame(audio.tags, "TCON")
    record.bpm_tag = _to_float(_text_frame(audio.tags, "TBPM"))
    geobs = geobs_from_tags(audio.tags)
    record.has_markers2 = MARKERS2 in geobs
    record.has_markers_v1 = MARKERS_V1 in geobs
    errors: list[str] = []
    grid = None
    if BEATGRID in geobs:
        try:
            beatgrid = parse_beatgrid(geobs[BEATGRID])
            record.grid = GridMarkers(list(beatgrid.positions_s), list(beatgrid.beats_to_next), beatgrid.bpm)
            if beatgrid.positions_s:
                grid = Grid.from_beatgrid(beatgrid)
        except ValueError as exc:
            errors.append(f"grid: {exc}")
    record.has_grid = grid is not None
    if record.has_markers2:
        try:
            cues = [e for e in parse_markers2(geobs[MARKERS2]) if isinstance(e, CueEntry)]
            record.cues = [_cue_record(cue, grid) for cue in cues]
        except ValueError as exc:
            errors.append(f"markers2: {exc}")
    record.usable = record.has_grid and bool(record.cues)
    record.error = "; ".join(errors) or None
    return record


def scan_library(root: Path = LIBRARY_ROOT, out_path: Path | None = INDEX_PATH) -> list[TrackRecord]:
    """Scan every MP3 under root (FLAC and other files are ignored) and write the index.

    The library is only read. out_path=None skips writing the index.
    """
    root = Path(root)
    paths = sorted(root.rglob("*.mp3"), key=lambda p: p.relative_to(root).as_posix().lower())
    records = [scan_track(path, root) for path in paths]
    ids = Counter(r.id for r in records)
    if len(ids) != len(records):
        raise RuntimeError(f"track id collision: {[i for i, n in ids.items() if n > 1]}")
    if out_path is not None:
        write_index(records, out_path)
    return records


def write_index(
    records: Iterable[TrackRecord], path: Path = INDEX_PATH, *, retried: state.Retried | None = None
) -> None:
    """Write records as JSON lines, replacing the file atomically (retried given: patiently, see state)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        for record in records:
            fh.write(record.to_json() + "\n")
    if retried is not None:
        state.replace_patiently(tmp, path, retried=retried)
    else:
        os.replace(tmp, path)


def load_index(path: Path = INDEX_PATH) -> list[TrackRecord]:
    """Records of a previously written index."""
    with Path(path).open(encoding="utf-8") as fh:
        return [TrackRecord.from_json(line) for line in fh if line.strip()]


def summarize(records: list[TrackRecord]) -> dict:
    """Library statistics used by the CLI summary and the reference tests."""
    cues = [c for r in records for c in r.cues]
    gridded = [c for r in records if r.has_grid for c in r.cues]
    on_beat = [c for c in gridded if abs(c.beat - round(c.beat)) <= ON_BEAT_TOLERANCE]
    single_grid_deltas = [
        abs(c.delta_ms) for r in records if r.has_grid and len(r.grid.positions_s) == 1 for c in r.cues
    ]
    colors: dict[int, Counter] = {}
    for c in cues:
        colors.setdefault(c.slot, Counter())[c.color] += 1
    return {
        "files": len(records),
        "errors": sum(r.error is not None for r in records),
        "markers2": sum(r.has_markers2 for r in records),
        "markers_v1": sum(r.has_markers_v1 for r in records),
        "beatgrid_frames": sum(r.grid is not None for r in records),
        "grid_marker_counts": dict(sorted(Counter(len(r.grid.positions_s) for r in records if r.grid).items())),
        "files_with_cues": sum(bool(r.cues) for r in records),
        "cues": len(cues),
        "cues_per_file": dict(sorted(Counter(len(r.cues) for r in records).items())),
        "cue_classes": {cls: sum(c.cls == cls for c in cues) for cls in CUE_CLASSES},
        "cue_names_top": Counter(c.name for c in cues).most_common(6),
        "usable": sum(r.usable for r in records),
        "usable_multi_marker": sum(r.usable and len(r.grid.positions_s) > 1 for r in records),
        "cues_on_grid": len(gridded),
        "on_bar": sum(c.on_bar for c in gridded),
        "on_beat_not_downbeat": len(on_beat) - sum(c.on_bar for c in gridded),
        "off_beat": len(gridded) - len(on_beat),
        "single_grid_cues": len(single_grid_deltas),
        "single_grid_within_5ms": sum(d <= 5 for d in single_grid_deltas),
        "single_grid_within_15ms": sum(d <= 15 for d in single_grid_deltas),
        "slot_colors": {slot: colors[slot].most_common(1)[0] for slot in sorted(colors)},
    }


def _cue_record(cue: CueEntry, grid: Grid | None) -> CueRecord:
    record = CueRecord(
        slot=cue.index,
        pos_ms=cue.position_ms,
        name=cue.name,
        color=bytes(cue.color).hex(),
        cls=cue_class(cue.name),
    )
    if grid is not None:
        t = cue.position_ms / 1000.0
        beat = grid.beat_index(t)
        nearest_beat = round(beat)
        bar, delta_s = grid.nearest_bar(t)
        record.beat = round(beat, 6)
        record.bar = bar
        record.delta_ms = round(delta_s * 1000.0, 3)
        record.on_bar = abs(beat - nearest_beat) <= ON_BEAT_TOLERANCE and nearest_beat % BEATS_PER_BAR == 0
    return record


def _text_frame(tags: ID3 | None, key: str) -> str | None:
    frame = tags.get(key) if tags is not None else None
    return str(frame.text[0]) if frame is not None and frame.text else None


def _to_float(text: str | None) -> float | None:
    try:
        return float(text.replace(",", ".")) if text else None
    except ValueError:
        return None


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}".replace(".", ",") + " %" if whole else "–"


def _print_summary(stats: dict, root: Path, out_path: Path | None) -> None:
    per_file = " ".join(f"{n}:{k}" for n, k in stats["cues_per_file"].items())
    classes = ", ".join(f"{cls} {n}" for cls, n in stats["cue_classes"].items())
    markers = " ".join(f"{n}:{k}" for n, k in stats["grid_marker_counts"].items())
    print(f"Bibliothek: {root.as_posix()}")
    print(f"MP3-Dateien: {stats['files']} (mit Lesefehlern: {stats['errors']})")
    print(
        f"Mit Markers2: {stats['markers2']} | mit Markers_: {stats['markers_v1']}"
        f" | mit BeatGrid: {stats['beatgrid_frames']}"
    )
    print(f"Beatgrid-Marker pro Datei: {markers}")
    print(f"Dateien mit Cues: {stats['files_with_cues']} | Cues gesamt: {stats['cues']}")
    print(f"Cues pro Datei: {per_file}")
    print(f"Cue-Klassen: {classes}")
    on_bar = _percent(stats["on_bar"], stats["cues_on_grid"])
    print(f"Cues auf Taktlinie: {on_bar} von {stats['cues_on_grid']} Cues mit Beatgrid")
    print(
        f"Nutzbare Tracks (Beatgrid + Cues): {stats['usable']}"
        f" (davon mit Mehrfach-Markern: {stats['usable_multi_marker']})"
    )
    if out_path is not None:
        print(f"Index geschrieben: {out_path.as_posix()}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Bibliothek nur lesend scannen und den Track-Index neu schreiben.")
    parser.add_argument("--root", type=Path, default=LIBRARY_ROOT, help="Wurzel der Musikbibliothek")
    parser.add_argument("--out", type=Path, default=INDEX_PATH, help="Zieldatei für den Index (JSONL)")
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        parser.error(f"Bibliothek nicht gefunden: {args.root}")
    print("Scanne Bibliothek (nur lesend) …")
    records = scan_library(args.root, args.out)
    _print_summary(summarize(records), args.root, args.out)


if __name__ == "__main__":
    main()
