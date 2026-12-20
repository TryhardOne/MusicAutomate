"""The choice of training examples from a library, counted (for "einrichten --pruefen" AND the training run).

    scans = ScanCache(library_root=root)
    scan = scan_library(root, scans=scans, progress=progress.progress)   # tag scan, cached
    selection = select(scan, Ledger(), library_root=root, scans=scans)  # what may be learned from
    selection.examples, selection.summary()                             # the contract's "library" counts
    minimum_examples()                                                  # the technical lower bound

ONE choice for both: "einrichten --pruefen" shows the numbers the training run keeps to, so
the dialog never promises examples the run then leaves out.

THE SCAN (scan_library). Every MP3 under the library (scancache.mp3_files, as
library.scan_library lists them) through the scan cache of the state folder: an unchanged file
costs a stat. The cache is saved every SAVE_EVERY files and at the end (contract 3.2: a scan
that MusicAutomate kills starts again from there, not from scratch). Files of other audio
formats are only counted by their extension (OTHER_AUDIO), never read: autocue reads and writes
MP3 only.

THE CHOICE (select), per scanned MP3:
  - excluded: in an excluded genre folder (library.excluded_folders(): the list of this computer,
    as proposals);
  - not cued: no Serato grid with markers, or no hot cue (TrackRecord.usable);
  - tool_only: the ledger knows the file and the processing pass (corrections.run_pass with
    append=False: reads only, follows renamed and moved files by their audio digest) does not
    call it a training label (TrackDiff.label: corrected by the user or replaced by own cues),
    or its write entry is still undecided (pending: possibly written by autocue). The rule:
    never learn from cues autocue wrote itself. Not decided by path, nor by the "label" of an
    old observed event;
  - tool_only as well: a file the ledger does not know (or not at this path) that has the
    tolerant audio digest of a ledger entry and carries its cues (corrections._carries_cues,
    the rule by which the pass follows a moved file: one written cue within NUDGE_MS, or exactly
    the cues last observed). That is a copy of a tool track (the original stays), or a renamed
    tool track the pass cannot follow because a second file has the same audio (ambiguous: the
    entry stays "fehlt" at its old path). A duplicate with other cues stays hand work. The
    copy of a tool track the user corrected is judged the same way, because it may have been
    made BEFORE the correction and then still holds what autocue wrote; it is an example only
    when it holds exactly the cues of the corrected file as it is now (position in ms and
    name: then it teaches what that file teaches). Only files whose audio size matches an
    entry are digested (audio_bounds reads the tag bounds of each other cued file first;
    nothing when the ledger has no entry with a digest); digests of files the ledger does not
    know are not added to the digest cache. A copy whose user moved only some of the tool cues
    is left out too (the cautious side: it costs an example);
  - every other cued file counts as the user's own work (a file the ledger does not know: on a
    new computer all of them). Its cues are placed on its grid as the training does it
    (dataset.label_cues on the bars of grid.bar_range(duration): on a bar line, within
    HIT_TOL_MS, one per bar, the bars of the index estimate as dataset.Dataset without a feature
    file); unreachable cues are counted by reason. A file with at least one reachable cue is an
    example. The duration is that of the tags (mutagen), as Dataset without a feature file; the
    training with features takes the decoded one (features.py, grid.bar_range of the decoded
    duration). Both differ by some ms, so a cue in the last bar can count differently: measured
    (04.12.2026) a bar starting at 19.308 s with 19.3045 s by mutagen and 19.313 s
    decoded is "outside" here and a label there; the other way round (decoded shorter) this
    counts an example the run has no label for. At most one cue per track (only the last bar
    differs); the run checks the minimum again after its feature step.

COUNTS (Selection.summary, the contract's "library" fields): mp3 = every MP3 file; grid, cued
(grid and at least one hot cue) and unreadable (the file or its tags could not be read, a
damaged Serato frame included) count every MP3, excluded ones too; excluded = MP3s in an
excluded folder; tool_only = cued files left out by the ledger (copies included). cues, cues_reachable,
cues_unreachable, named (reachable cues per "last 32/24/16"), cue_names_top (the 6 most frequent
non-empty names, ties by name) count the cued files that are neither excluded nor tool_only
(Selection.candidates); examples, folders (examples per genre folder, "" for the library's
top level) and cues_per_track (reachable cues per example, None without examples) the examples.

A lost ledger whose mirror survived (ledger LOST LEDGER) raises LedgerError: without it every
tool cue would look like the user's own. More cannot be known: a ledger lost without a mirror
looks like a new computer (move the state folder along when changing computers).

THE MINIMUM (minimum_examples, MINIMUM_SOURCE). The technical lower bound only: the smallest
number of examples for which the split of the run (folds.assign_folds with TEST_FRACTION)
holds back at least two tracks and trains on tracks of at least two folds, so that no part of
the model breaks. It says nothing about when a model is good: that was not measured.
"""

import os
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from autocue import corrections
from autocue.audio_identity import DigestCache, audio_bounds, file_digests
from autocue.dataset import CLASS_CUE_NAME, CLASS_ID, label_cues
from autocue.corrections import _carries_cues  # the rule by which the pass follows a moved tool track
from autocue.ledger import ENTRY_PENDING, Ledger, WriteEntry, cue_fingerprint
from autocue.library import TrackRecord, is_excluded_folder
from autocue.scancache import ScanCache, mp3_files

SAVE_EVERY = 500  # files between two saves of the scan cache (contract 3.2, accepted proposal; not measured)
# Extensions counted as "other_audio" (audio Serato plays that autocue does not read); never opened.
OTHER_AUDIO = ("flac", "aiff", "aif", "wav", "m4a", "mp4", "aac", "alac", "ogg", "opus", "wma")
UNREACHABLE_REASONS = ("off_bar", "outside", "duplicate_bar")  # dataset.UnreachableCue.reason
NAMED = tuple(name for name in CLASS_CUE_NAME if name)  # "last 32", "last 24", "last 16"
TOP_NAMES = 6  # contract 3.2: cue_names_top lists at most 6 names

# The share of examples the training run holds back for its quality figures
# (folds.assign_folds(test_fraction=0.2)); the minimum below is derived for this split.
TEST_FRACTION = 0.2

# MINIMUM. assign_folds (folds.py:211, 224) puts each song group of a genre stratum into the fold
# that is least full relative to its target: the held-back fold -1 has the target
# TEST_FRACTION * n, each of the 5 training folds (1 - TEST_FRACTION) / 5 * n = 0.16 * n. With
# single-track groups in one stratum, n cancels out: track 1 goes to the held-back fold
# (1 / 0.2 = 5 < 1 / 0.16 = 6.25), tracks 2-6 to the five training folds (6.25 < 2 / 0.2 = 10),
# track 7 is the second held-back one (10 < 2 / 0.16 = 12.5). So 7 is the smallest number with 2
# held-back tracks (a requirement of the setup step) and training tracks from 2 or more folds
# (baselines.py:172-173: the prior raises below 2 folds; models/gbm.py:491-492: below 2 training tracks).
# Measured on a test machine for 1-40 tracks (assign_folds, one stratum, distinct songs): 1-6 tracks
# hold back 1, 7-40 hold back 2-8, always with 5 training folds from 7 on. That every part of the
# model trains on 5 tracks was measured on 04.12.2026 (N = 2, 3, 5, 8
# training tracks ran through, N = 1 broke gbm).
# Not a guarantee: several genre strata or remixes of one song (one song group) split
# differently, so the run checks its actual split as well.
MINIMUM_EXAMPLES = 7
MINIMUM_SOURCE = (
    "technische Untergrenze, keine Qualitätsaussage (ab wann ein Modell gut ist, ist nicht gemessen): "
    "kleinste Zahl, bei der folds.py:211/224 (assign_folds, test_fraction 0.2) 2 Tracks zurückhält und aus "
    "mindestens 2 Folds trainiert (baselines.py:172-173 braucht 2 Folds, models/gbm.py:491-492 2 Trainingstracks); "
    "hergeleitet in autocue/trainset.py (MINIMUM), nachgemessen für 1-40 Tracks einer Genre-Gruppe"
)


def minimum_examples() -> int:
    """The technical lower bound of examples for a training run (see MINIMUM); no statement about quality."""
    return MINIMUM_EXAMPLES


@dataclass
class LibraryScan:
    """What scan_library found: the records of the MP3s, the files that could not be read, other audio by extension."""

    root: Path
    records: list[TrackRecord]
    unreadable: list[Path] = field(default_factory=list)  # MP3s whose file could not even be opened
    other_audio: dict[str, int] = field(default_factory=dict)

    @property
    def mp3(self) -> int:
        return len(self.records) + len(self.unreadable)


@dataclass
class Selection:
    """The examples of a library and the counts of the contract's "library" object (see THE CHOICE)."""

    examples: list[TrackRecord]
    tool_only: list[str]  # paths of cued files whose cues autocue wrote and the user left alone (or pending)
    other_audio: dict[str, int]
    counts: dict[str, Any]
    candidates: int  # cued files neither excluded nor tool-only: examples if at least one cue sat on a bar line

    def summary(self) -> dict[str, Any]:
        """mp3, grid, cued, examples, tool_only, excluded, unreadable, cues, cues_reachable, cues_unreachable,
        cues_per_track, named, cue_names_top, folders (contract 3.2)."""
        return {key: (dict(value) if isinstance(value, dict) else value) for key, value in self.counts.items()}


def scan_library(
    root: str | Path,
    *,
    scans: ScanCache,
    progress: Callable[[int, int, Path], None] | None = None,
) -> LibraryScan:
    """Every MP3 under root through the scan cache, saved every SAVE_EVERY files and at the end (see THE SCAN)."""
    root = Path(root)
    other = count_other_audio(root)
    unreadable: list[Path] = []
    records = scans.scan_all(root, progress=progress, save_every=SAVE_EVERY, unreadable=unreadable)
    scans.save()
    return LibraryScan(root, records, unreadable, other)


def count_other_audio(root: Path) -> dict[str, int]:
    """Files under root with an OTHER_AUDIO extension, by extension (only names are looked at)."""
    counts: Counter = Counter()
    for _folder, _dirs, names in os.walk(root):
        for name in names:
            extension = os.path.splitext(name)[1][1:].lower()
            if extension in OTHER_AUDIO:
                counts[extension] += 1
    return dict(sorted(counts.items()))


def select(
    scan: LibraryScan,
    ledger: Ledger,
    *,
    library_root: Path,
    scans: ScanCache | None = None,
    digests: DigestCache | None = None,
) -> Selection:
    """The examples of a scanned library and its counts (see THE CHOICE); reads only (caches aside).

    Raises LedgerError for a lost or unreadable ledger (LedgerCorrupt for a damaged one).
    """
    ledger.check_not_lost()
    scans = scans if scans is not None else ScanCache(library_root=library_root)
    digests = digests if digests is not None else DigestCache()  # what run_pass would make itself
    tracked, not_learnable, tool = _tool_paths(ledger, library_root, scans, digests)
    not_learnable |= _copies(scan.records, tracked, tool, scans, digests)
    counts = Counter()
    unreachable = Counter({reason: 0 for reason in UNREACHABLE_REASONS})
    named = Counter({name: 0 for name in NAMED})
    names: Counter = Counter()
    folders: Counter = Counter()
    examples: list[TrackRecord] = []
    tool_only: list[str] = []
    for record in scan.records:
        counts["grid"] += record.has_grid
        counts["cued"] += record.usable
        counts["unreadable"] += record.error is not None
        if is_excluded_folder(record.genre_folder):
            counts["excluded"] += 1
            continue
        if not record.usable:
            continue
        if _key(record.path) in not_learnable:
            tool_only.append(record.path)
            continue
        counts["candidates"] += 1
        kept, lost = _labels(record)
        counts["cues"] += len(record.cues)
        counts["cues_reachable"] += len(kept)
        unreachable.update(cue.reason for cue in lost)
        named.update(CLASS_CUE_NAME[CLASS_ID[record.cues[i].cls]] for i in kept.values()
                     if record.cues[i].cls != "none")
        names.update(cue.name for cue in record.cues if cue.name.strip())
        if kept:
            examples.append(record)
            folders[record.genre_folder] += 1
    reachable = counts["cues_reachable"]
    summary = {
        "mp3": scan.mp3,
        "grid": counts["grid"],
        "cued": counts["cued"],
        "examples": len(examples),
        "tool_only": len(tool_only),
        "excluded": counts["excluded"],
        "unreadable": counts["unreadable"] + len(scan.unreadable),
        "cues": counts["cues"],
        "cues_reachable": reachable,
        "cues_unreachable": {reason: unreachable[reason] for reason in UNREACHABLE_REASONS},
        "cues_per_track": round(reachable / len(examples), 2) if examples else None,
        "named": {name: named[name] for name in NAMED},
        "cue_names_top": [[name, n] for name, n in sorted(names.items(), key=lambda item: (-item[1], item[0]))][
            :TOP_NAMES],
        "folders": dict(sorted(folders.items())),
    }
    return Selection(examples, tool_only, dict(scan.other_audio), summary, counts["candidates"])


def _labels(record: TrackRecord) -> tuple[dict[int, int], list]:
    """dataset.label_cues on the bars of the track (index estimate of the duration, as Dataset without features)."""
    grid = record.beat_grid()
    if grid is None or record.duration_s is None:
        return {}, []
    first, last = grid.bar_range(float(record.duration_s))
    return label_cues(record.cues, first, last)


def _tool_paths(
    ledger: Ledger, library_root: Path, scans: ScanCache, digests: DigestCache
) -> tuple[set[str], set[str], list[tuple[WriteEntry, str | None]]]:
    """Keys (_key) of the tracked paths, the blocked ones among them, and the entries for _copies.

    The pass gives one TrackDiff per current path (followed to a renamed or moved file by its
    audio digest); a path is blocked when its diff is no label or its entry is undecided.
    Every entry with an audio digest is returned for _copies: with None when its path is
    blocked, with the path of its file when that file is a label.
    """
    result = corrections.run_pass(ledger, append=False, library_root=library_root, scans=scans, digests=digests)
    entries = ledger.entries()
    tracked: set[str] = set()
    blocked: set[str] = set()
    tool: list[tuple[WriteEntry, str | None]] = []
    for diff in result.diffs:
        entry = entries.get(diff.ref)
        key = _key(diff.path)
        tracked.add(key)
        left_out = not diff.label or entry is None or entry.status == ENTRY_PENDING
        if left_out:
            blocked.add(key)
        if entry is not None and entry.audio_tolerant is not None:
            tool.append((entry, None if left_out else diff.path))
    return tracked, blocked, tool


def _copies(
    records: list[TrackRecord],
    tracked: set[str],
    tool: list[tuple[WriteEntry, str | None]],
    scans: ScanCache,
    digests: DigestCache,
) -> set[str]:
    """Keys of untracked cued files with the audio of a ledger entry that carry its cues (see THE CHOICE).

    tool: (entry, path of its file when that file is a label, else None), as _tool_paths
    gives them. A file with the cues of a label's file as it is now is not blocked.
    Digests come from the digest cache when it has them, else they are computed without
    being remembered (the cache is not saved here). A file that cannot be read now is left
    out as well: in doubt, no example.
    """
    by_audio: dict[tuple[int, str], list[tuple[WriteEntry, str | None]]] = {}
    for entry, label_path in tool:
        by_audio.setdefault(tuple(entry.audio_tolerant), []).append((entry, label_path))
    sizes = {audio[0] for audio in by_audio}
    found: set[str] = set()
    if not sizes:
        return found
    for record in records:
        key = _key(record.path)
        if not record.usable or key in tracked or is_excluded_folder(record.genre_folder):
            continue
        try:
            known = digests.get(record.path)
            if known is None:
                tag_end, audio_end, _size = audio_bounds(Path(record.path))
                if audio_end - tag_end not in sizes:
                    continue
                known = file_digests(Path(record.path))
        except OSError:
            found.add(key)
            continue
        if any(_carries_cues(entry, record.path, scans) and not _same_cues_as(record, label_path, scans)
               for entry, label_path in by_audio.get(tuple(known.tolerant), ())):
            found.add(key)
    return found


def _same_cues_as(record: TrackRecord, label_path: str | None, scans: ScanCache) -> bool:
    """True when record holds exactly the cues (ms, name) of the label's file as it is now; False without one."""
    if label_path is None:
        return False
    try:
        label = scans.record(label_path)
    except OSError:
        return False
    if label.error is not None:
        return False
    return (cue_fingerprint((cue.pos_ms, cue.name) for cue in record.cues)
            == cue_fingerprint((cue.pos_ms, cue.name) for cue in label.cues))


def _key(path: str | os.PathLike) -> str:
    """One spelling of a file's path for comparing scan records with ledger paths (resolved, case as the platform)."""
    try:
        resolved = Path(path).resolve()
    except (OSError, RuntimeError):
        resolved = Path(os.path.abspath(path))
    return os.path.normcase(str(resolved))
