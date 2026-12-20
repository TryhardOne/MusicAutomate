"""Tag scans of MP3 files remembered by path, size and mtime (reads music files only).

    scans = ScanCache()                  # <state>/cache/scan.jsonl, library paths.LIBRARY_ROOT
    record = scans.record(path)          # library.scan_track, only when size or mtime_ns changed
    records = scans.scan_all()           # every MP3 under the library, in library.scan_library's order
    scans.save()

A record is what library.scan_track gives for the file: inside the library root relative to
it (rel_path, id, genre folder as in the index); outside it relative to the folder above
the file's folder, so the folder holding the file is its genre folder, as predict.scan_file
does (the genre cluster then follows library.genre_cluster of that folder name).

The cache (JSON lines) is keyed by the resolved path (case-folded on Windows) and holds
size, mtime_ns and the root the record was scanned against; a remembered record is used
only while all three still match. Records with a scan error (record.error) are never
remembered, so a file that was locked or half-written is scanned again on the next call.
A file that changes while it is scanned is returned but not remembered. save() merges with
the file on disk and replaces it atomically; unreadable cache lines are ignored and only
cost a new scan. Nothing here writes music files.
"""

import copy
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from autocue import paths, state
from autocue.library import CueRecord, GridMarkers, TrackRecord, scan_track
from autocue.surrogates import json_text

SCAN_CACHE_VERSION = 1  # of the cache lines (and of the scanner); other versions are ignored


@dataclass(frozen=True)
class _Cached:
    size: int
    mtime_ns: int
    root: str
    record: dict  # asdict(TrackRecord); a fresh TrackRecord is built for every caller


class ScanCache:
    """Scan records by resolved path + size + mtime_ns (see the module docstring).

    hits / scanned count the records served from the cache and the files scanned since
    this object was made. Callers get their own TrackRecord objects and may change them.
    """

    def __init__(
        self, path: Path | None = None, library_root: Path | None = None, *, retried: state.Retried | None = None
    ) -> None:
        self.path = Path(path) if path is not None else state.scan_cache_path()
        self.retried = retried  # given (the training run): save() replaces the file patiently
        root = library_root if library_root is not None else paths.LIBRARY_ROOT
        self.library_root: Path | None = None if root is None else Path(root)  # None: no library
        self._entries: dict[str, _Cached] = _read_cache(self.path)
        self._new: dict[str, _Cached] = {}
        self.hits = 0
        self.scanned = 0

    def record(self, path: str | Path) -> TrackRecord:
        """The scan record of path; OSError (FileNotFoundError, ...) when the file cannot be stat'ed."""
        resolved = Path(path).resolve()
        root = self.root_for(resolved)
        key = _cache_key(resolved)
        before = os.stat(resolved)
        cached = self._entries.get(key)
        if cached is not None and (cached.size, cached.mtime_ns, cached.root) == (
            before.st_size, before.st_mtime_ns, str(root)
        ):
            record = _record_from_dict(cached.record)
            if record is not None:
                self.hits += 1
                return record
        record = scan_track(resolved, root)
        self.scanned += 1
        after = os.stat(resolved)
        if record.error is None and (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns):
            self._entries[key] = self._new[key] = _Cached(before.st_size, before.st_mtime_ns, str(root),
                                                          asdict(record))
        return record

    def scan_all(
        self,
        root: str | Path | None = None,
        *,
        progress: Callable[[int, int, Path], None] | None = None,
        save_every: int | None = None,
        unreadable: list[Path] | None = None,
    ) -> list[TrackRecord]:
        """Records of every MP3 under root (default: the library), sorted as library.scan_library sorts.

        Files that vanish while the folder is walked are left out; other read errors raise,
        or, with an unreadable list, land there. progress(n, total, path) is called before
        each file; save_every saves the cache after every that many files (and the caller
        saves at the end), so a killed scan does not start from scratch.
        Without a root and without a library: [].
        """
        root = root if root is not None else self.library_root
        if root is None:
            return []
        files = mp3_files(root)
        records = []
        for n, path in enumerate(files, 1):
            if progress is not None:
                progress(n, len(files), path)
            try:
                records.append(self.record(path))
            except FileNotFoundError:
                pass
            except OSError:
                if unreadable is None:
                    raise
                unreadable.append(path)
            if save_every and n % save_every == 0:
                self.save()
        return records

    def root_for(self, resolved: Path) -> Path:
        """The root a resolved file path is scanned against (the library, else the folder above its folder)."""
        library = None if self.library_root is None else self.library_root.resolve()
        return library if library is not None and resolved.is_relative_to(library) else resolved.parent.parent

    def save(self) -> None:
        """Write the cache file when something was scanned since the last save."""
        if not self._new:
            return
        merged = {**_read_cache(self.path), **self._new}
        with state.atomic_writer(self.path, patient=self.retried is not None, retried=self.retried) as fh:
            for key, entry in merged.items():
                line = {"v": SCAN_CACHE_VERSION, "key": key, "size": entry.size, "mtime_ns": entry.mtime_ns,
                        "root": entry.root, "record": entry.record}
                fh.write(json_text(line) + "\n")  # a lone surrogate in a path as \udXXX (surrogates)
        self._entries = {**merged, **self._entries}
        self._new = {}


def mp3_files(root: str | Path) -> list[Path]:
    """Every MP3 under root, sorted as library.scan_library sorts (the same rglob: case as the platform has it)."""
    root = Path(root)
    return sorted(root.rglob("*.mp3"), key=lambda p: p.relative_to(root).as_posix().lower())


def _cache_key(resolved: Path) -> str:
    return os.path.normcase(str(resolved))


def _record_from_dict(data: dict) -> TrackRecord | None:
    """A TrackRecord from its asdict() form, None when the dict does not fit (a broken cache line)."""
    try:
        fields = copy.deepcopy(data)  # the caller may change the record; the cache keeps its own copy
        fields["cues"] = [CueRecord(**cue) for cue in fields["cues"]]
        if fields["grid"] is not None:
            fields["grid"] = GridMarkers(**fields["grid"])
        return TrackRecord(**fields)
    except (TypeError, KeyError, ValueError, AttributeError):
        return None


def _read_cache(path: Path) -> dict[str, _Cached]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):  # a missing or broken cache only costs new scans
        return {}
    entries = {}
    for line in text.split("\n"):
        try:
            data = json.loads(line)
            if data.get("v") == SCAN_CACHE_VERSION and isinstance(data.get("record"), dict):
                entries[str(data["key"])] = _Cached(int(data["size"]), int(data["mtime_ns"]), str(data["root"]),
                                                    data["record"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return entries
