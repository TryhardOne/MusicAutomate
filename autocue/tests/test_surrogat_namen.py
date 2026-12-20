"""Paket A5: file names that cannot be written as UTF-8 end no command any more.

A str path holds a lone surrogate on POSIX when a byte of the name is not UTF-8
(b"kaputt\\xff name.mp3" is "kaputt\\udcff name.mp3") and on Windows when the NTFS name holds a
lone UTF-16 unit ("a\\ud800b.mp3"). Before this package str.encode("utf-8") in
library.track_id ended einrichten --pruefen, status and vorschlag with "Interner Fehler", and
every strict UTF-8 writer (scan and digest cache, ledger, result document, backup record, ...)
would have been the next stop.

Checked here:
- ids and every written line stay byte for byte what they were for names without a lone
  surrogate (fixed values computed with the code before this package, 04.12.2026), and caches
  and ledger lines written before are read and written again unchanged;
- the Windows form, which cannot be a file name on Linux, on the level of the functions (id,
  caches, ledger line, result document, lock info, setup file, feature manifest, run CSV);
- the POSIX form end to end with a real file: einrichten --pruefen (twice, then with a ledger),
  status, vorschlag (dry run, writing), durchgang, ledger-import, zurueck, and a real process.
"""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

import pytest

import serato_fixtures as sf
from autocue import audio_identity, backfill, cli, features, ledger, library, locks, paths, scancache, settings
from autocue.commands._common import Result
from autocue.ledger import PLANNED, RESTORED, WRITTEN, Ledger
from autocue.library import CueRecord, GridMarkers, TrackRecord, track_id
from fake_cue_model import write_production

WINDOWS_NAME = "Techno/a\ud800b.mp3"  # a lone high surrogate, as NTFS can hold it
POSIX_NAME = "Techno/kaputt\udcff name.mp3"  # the byte 0xff of b"kaputt\xff name.mp3" (surrogateescape)

# library.track_id of the code before this package (ac5_start, 04.12.2026): the ledger, the caches and
# the owner's fold file hold these ids, they must never change
NORMAL_IDS = {
    "Techno/Artist - Title.mp3": "b116f08d6614",
    "Techno/Für Elise – Öl & Bär.mp3": "315295786d42",
    "House/Café Señor – Crème brûlée.mp3": "fe7387299bb6",
    "Techno/Кино - Группа крови.mp3": "3fd4987c3890",
    "Other/坂本龍一 - 戦場のメリークリスマス.mp3": "6723da339967",
    "Dance/DJ 🎧 - Party 🎉🔥.mp3": "b2740af7e5e3",
    "Techno/" + "Sehr langer Name " * 14 + ".mp3": "8dff4843ca93",
    "Techno/A (B) [C] {D} - E (Extended Mix).mp3": "356f5d20f8c2",
}
# sha1 of the "surrogatepass" bytes (autocue.surrogates.utf8_bytes), fixed so that a later change shows
SURROGATE_IDS = {WINDOWS_NAME: "cdc77fe4f261", POSIX_NAME: "99edb9d2b9a0"}

# Lines written by the code before this package (ac5_start, 04.12.2026: ScanCache.save,
# DigestCache.save, ledger._encode) for a name with umlauts, Cyrillic, CJK and emoji.
OLD_PATH = "C:/Users/x/Musik/Library/Techno/Für Elise – Кино 坂本 🎧 (Extended Mix).mp3"
OLD_KEY = "c:/users/x/musik/library/techno/für elise – кино 坂本 🎧 (extended mix).mp3"
OLD_SCAN_LINE = (
    '{"v": 1, "key": "c:/users/x/musik/library/techno/für elise – кино 坂本 🎧 (extended mix).mp3", "size": 123456, '
    '"mtime_ns": 1764850000500000000, "root": "C:/Users/x/Musik/Library", "record": {"id": "b8c76a2f5f32", '
    '"path": "C:/Users/x/Musik/Library/Techno/Für Elise – Кино 坂本 🎧 (Extended Mix).mp3", '
    '"rel_path": "Techno/Für Elise – Кино 坂本 🎧 (Extended Mix).mp3", "genre_folder": "Techno", '
    '"genre_cluster": "techno", "tcon": "Techno", "bpm_tag": 150.0, "duration_s": 60.0, "size": 123456, '
    '"mtime": 1764850000.5, "grid": {"positions_s": [0.05], "beats_to_next": [], "bpm": 150.0}, '
    '"has_markers2": true, "has_markers_v1": true, "has_grid": true, "usable": true, "cues": [{"slot": 0, '
    '"pos_ms": 6450, "name": "Drop – Über 🎉", "color": "cc0000", "cls": "none", "beat": 16.0, "bar": 4, '
    '"delta_ms": 0.0, "on_bar": true}], "error": null}}\n'
)
OLD_SCAN_SHA256 = "690ea5a3489ac22c1a1c56da25a491edef621c4684a9eb7757e131d9d1974c6f"
OLD_DIGEST_LINE = (
    '{"v": 2, "key": "c:/users/x/musik/library/techno/für elise – кино 坂本 🎧 (extended mix).mp3", '
    '"path": "C:/Users/x/Musik/Library/Techno/Für Elise – Кино 坂本 🎧 (Extended Mix).mp3", "size": 123456, '
    '"mtime_ns": 1764850000500000000, "tag_size": 1034, "strict": {"size": 122000, "sha256": '
    '"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}, "tolerant": {"size": 121872, '
    '"sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}\n'
)
OLD_DIGEST_SHA256 = "ed51d6655ad56c7ae3c9eda58b3ddf9d1f47ba00f124dd442a5cf120d3e20f63"
OLD_LEDGER_LINE = (
    '{"v":1,"seq":1,"event":"planned","id":"e1","time":"2026-12-04T12:00:00+00:00","host":"STUDIOPC",'
    '"origin":"cli","run":"20261204-120000","ref":null,"track":{"path":"C:/Users/x/Musik/Library/Techno/'
    'Für Elise – Кино 坂本 🎧 (Extended Mix).mp3","name":"Für"},"cues":[{"name":"Drop – Über 🎉"}]}\n'
)
OLD_LEDGER_SHA256 = "e30410f4b363a57e521affc6db29c71ebdd95a08cd21f756daaebaa384f7fd0c"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strict_json(path: Path) -> dict:
    """The file as MusicAutomate reads it: strict UTF-8, then JSON."""
    return json.loads(path.read_bytes().decode("utf-8"))


def _record(rel_path: str, root: str = "C:/Users/x/Musik/Library") -> TrackRecord:
    return TrackRecord(
        id=track_id(rel_path), path=f"{root}/{rel_path}", rel_path=rel_path, genre_folder="Techno",
        genre_cluster="techno", tcon=None, bpm_tag=150.0, duration_s=60.0, size=123456, mtime=1764850000.5,
        grid=GridMarkers([0.05], [], 150.0), has_markers2=True, has_markers_v1=True, has_grid=True, usable=True,
        cues=[CueRecord(0, 6450, "Drop", "cc0000", "none", 16.0, 4, 0.0, True)],
    )


# ----------------------------------------------------------------------------- ids: normal names unchanged


@pytest.mark.parametrize("name", NORMAL_IDS)
def test_track_id_of_every_normal_name_is_what_it_always_was(name):
    assert track_id(name) == NORMAL_IDS[name]


@pytest.mark.parametrize("name", [*NORMAL_IDS, "", "ÄÖÜß€", "\U0001f3a7\u200d\ufffd"])
def test_the_helpers_leave_every_normal_name_byte_for_byte(name):
    from autocue.surrogates import json_text, utf8_bytes

    assert utf8_bytes(name) == name.encode("utf-8")
    value = {"path": name, "cues": [name, 1, 2.5, None, True], name: {"x": name}}
    for options in ({}, {"indent": 1}, {"separators": (",", ":"), "allow_nan": False}):
        assert json_text(value, **options) == json.dumps(value, ensure_ascii=False, **options)


def test_a_name_with_a_lone_surrogate_gets_a_stable_id_of_its_own():
    for name, expected in SURROGATE_IDS.items():
        assert track_id(name) == track_id(name) == expected
    others = {track_id(n) for n in ("Techno/ab.mp3", "Techno/a\ufffdb.mp3", "Techno/a?b.mp3", "Techno/kaputt name.mp3",
                                    "Techno/kaputt\ufffd name.mp3", "Techno/kaputtÿ name.mp3")}
    assert not others & set(SURROGATE_IDS.values())


def test_json_text_gives_lone_surrogates_back_and_is_valid_utf8():
    from autocue.surrogates import EscapingWriter, json_text

    value = {"path": f"C:/Musik/{WINDOWS_NAME}", "posix": f"/musik/{POSIX_NAME}", WINDOWS_NAME: [POSIX_NAME]}
    for options in ({}, {"indent": 1}, {"separators": (",", ":")}):
        text = json_text(value, **options)
        assert json.loads(text.encode("utf-8").decode("utf-8")) == value
        assert "\\ud800" in text and "\\udcff" in text and "Techno" in text
        stream = io.StringIO()
        json.dump(value, EscapingWriter(stream), ensure_ascii=False, **options)
        assert stream.getvalue() == text


# ----------------------------------------------------------------------------- the Windows form, function by function


def test_the_scan_cache_keeps_a_windows_name(tmp_path):
    record = _record(WINDOWS_NAME)
    cache = scancache.ScanCache(path=tmp_path / "scan.jsonl", library_root=Path("C:/Users/x/Musik/Library"))
    key = record.path.lower()
    cache._new[key] = scancache._Cached(123456, 1764850000500000000, "C:/Users/x/Musik/Library", asdict(record))
    cache.save()
    again = scancache.ScanCache(path=tmp_path / "scan.jsonl")
    assert (tmp_path / "scan.jsonl").read_bytes().decode("utf-8")
    assert again._entries[key].record == asdict(record)
    assert scancache._record_from_dict(again._entries[key].record) == record
    assert TrackRecord.from_json(record.to_json()) == record and record.to_json().encode("utf-8")


def test_the_digest_cache_keeps_a_windows_name(tmp_path):
    path = f"C:/Users/x/Musik/Library/{WINDOWS_NAME}"
    entry = audio_identity.FileDigests(path, 123456, 1764850000500000000, 1034, (122000, "a" * 64), (121872, "b" * 64))
    cache = audio_identity.DigestCache(path=tmp_path / "digests.jsonl")
    cache._new[path.lower()] = entry
    cache.save()
    assert (tmp_path / "digests.jsonl").read_bytes().decode("utf-8")
    assert audio_identity.DigestCache(path=tmp_path / "digests.jsonl")._entries[path.lower()] == entry


def test_a_ledger_line_keeps_a_windows_name():
    path = f"C:/Users/x/Musik/Library/{WINDOWS_NAME}"
    event = ledger.Event(1, 1, PLANNED, "e1", "2026-12-04T12:00:00+00:00", "STUDIOPC", "cli", "20261204-120000",
                         None, {"track": {"path": path}})
    line = ledger._encode(event)
    assert line.decode("utf-8").endswith("\n") and b"\\ud800" in line
    assert ledger._decode_line(line.rstrip(b"\n")) == event


def test_the_result_document_keeps_a_windows_name(tmp_path, capsys):
    path = f"C:/Users/x/Musik/Library/{WINDOWS_NAME}"
    ergebnis = tmp_path / "e.json"
    with Result("autocue-status/1", argparse.Namespace(json=True, ergebnis=ergebnis), items="files") as result:
        result.set(message_path=path)
        result.track({"path": Path(path).as_posix(), "message": f"{Path(path).name}: bereit"})
        result.finish("ok", 0)
    document = _strict_json(ergebnis)
    assert document["files"][0]["path"] == path and document["message_path"] == path
    assert json.loads(capsys.readouterr().out)["files"][0]["path"] == path  # --json on stdout: ASCII


def test_the_lock_info_keeps_a_command_line_with_a_lone_surrogate(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["autocue", "vorschlag", f"C:/Musik/{WINDOWS_NAME}", "--schreiben"])
    with locks.write_lock(purpose="test") as lock:
        assert lock.holder()["command"].endswith(f"C:/Musik/{WINDOWS_NAME} --schreiben")


def test_the_setup_file_keeps_a_library_with_a_lone_surrogate(tmp_path):
    library_root = tmp_path / "Musik\ud800"
    setup, _ = settings.write_setup(library_root, folder=tmp_path / "zustand", machine="DJ-LAPTOP")
    assert (tmp_path / "zustand" / "einrichtung.json").read_bytes().decode("utf-8")
    read, warning = settings.read_setup(tmp_path / "zustand", machine="DJ-LAPTOP")
    assert warning is None and read.library_root == setup.library_root == library_root


def test_the_feature_manifest_keeps_a_windows_name(tmp_path):
    record = _record(WINDOWS_NAME, root=str(tmp_path))  # no such file: process_record gives a failed entry
    (entry,) = features.run_batch([record], cache_dir=tmp_path / "features", workers=1)
    assert not entry.ok and entry.path == record.path
    assert (tmp_path / "features" / features.MANIFEST_NAME).read_bytes().decode("utf-8")
    assert features.load_manifest(tmp_path / "features")[record.id] == entry


def test_the_run_csv_names_a_lone_surrogate_as_text(tmp_path):
    target = tmp_path / "lauf.csv"
    cli._write_csv(target, [(f"C:/Musik/{WINDOWS_NAME}", "ok", "1", "4", "0:06.450", "", "0,9000", "")])
    text = target.read_bytes().decode("utf-8-sig")
    assert "C:/Musik/Techno/a\\ud800b.mp3" in text  # readable; the exact path is in the ledger


# ----------------------------------------------------------------------------- files written before this package


def test_a_scan_cache_written_before_is_read_and_kept_byte_for_byte(tmp_path):
    file = tmp_path / "scan.jsonl"
    file.write_bytes(OLD_SCAN_LINE.encode("utf-8"))
    assert _sha256(file.read_bytes()) == OLD_SCAN_SHA256
    cache = scancache.ScanCache(path=file)
    assert cache._entries[OLD_KEY].record == json.loads(OLD_SCAN_LINE)["record"]
    assert scancache._record_from_dict(cache._entries[OLD_KEY].record).path == OLD_PATH
    newer = _record("Techno/Neu – Ärger.mp3")
    cache._new["neu"] = scancache._Cached(1, 2, "C:/Users/x/Musik/Library", asdict(newer))
    cache.save()  # merges with the file: the old line is written again
    assert file.read_bytes().decode("utf-8").splitlines(keepends=True)[0] == OLD_SCAN_LINE


def test_a_digest_cache_written_before_is_read_and_kept_byte_for_byte(tmp_path):
    file = tmp_path / "digests.jsonl"
    file.write_bytes(OLD_DIGEST_LINE.encode("utf-8"))
    assert _sha256(file.read_bytes()) == OLD_DIGEST_SHA256
    cache = audio_identity.DigestCache(path=file)
    assert cache._entries[OLD_KEY].path == OLD_PATH
    cache._new["neu"] = audio_identity.FileDigests("C:/neu – Ä.mp3", 1, 2, 0, (1, "c" * 64), (1, "d" * 64))
    cache.save()
    assert file.read_bytes().decode("utf-8").splitlines(keepends=True)[0] == OLD_DIGEST_LINE


def test_a_ledger_line_written_before_is_read_and_encoded_byte_for_byte():
    raw = OLD_LEDGER_LINE.encode("utf-8")
    assert _sha256(raw) == OLD_LEDGER_SHA256
    event = ledger._decode_line(raw.rstrip(b"\n"))
    assert event.data["track"]["path"] == OLD_PATH and ledger._encode(event) == raw


# ----------------------------------------------------------------------------- end to end with a real POSIX name


def _posix_bad_file(folder: Path, make: Callable[..., Path]) -> Path:
    """A tagged MP3 renamed to b"<folder>/kaputt\\xff name.mp3"; skips where that name cannot exist."""
    if sys.platform == "win32":
        pytest.skip("POSIX file names (bytes); the Windows form is checked function by function above")
    source = make()
    target = os.fsencode(folder) + b"/kaputt\xff name.mp3"
    try:
        os.rename(os.fsencode(source), target)
    except OSError as exc:
        pytest.skip(f"das Dateisystem nimmt den Namen nicht an: {exc}")
    path = Path(os.fsdecode(target))
    assert path.name == "kaputt\udcff name.mp3" and path.is_file()
    return path


@pytest.fixture
def surrogate_library(tmp_path, monkeypatch, serato_mp3) -> tuple[Path, Path]:
    """tmp_path/Musik/Library: Techno/gut.mp3, Techno/cued.mp3 (cues on bars) and the POSIX bad name."""
    root = tmp_path / "Musik" / "Library"
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", root)
    monkeypatch.setattr(cli, "BACKUPS_DIR", tmp_path / "backups")
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    serato_mp3("Musik/Library/Techno/gut.mp3")
    serato_mp3("Musik/Library/Techno/cued.mp3", cues=[(sf.bar_ms(2), ""), (sf.bar_ms(6), "last 32")])
    bad = _posix_bad_file(root / "Techno", lambda: serato_mp3("Musik/Library/Techno/wird umbenannt.mp3",
                                                              cues=[(sf.bar_ms(3), ""), (sf.bar_ms(8), "")]))
    return root, bad


@pytest.fixture
def run(tmp_path, capsys):
    """In-process autocue with --ergebnis: (exit code, document read as MusicAutomate reads it, stdout)."""
    ergebnis = tmp_path / "ergebnis.json"

    def call(*argv: object) -> tuple[int, dict, str]:
        ergebnis.unlink(missing_ok=True)
        code = cli.main([*map(str, argv), "--ergebnis", str(ergebnis)], serato_check=list)
        out, _ = capsys.readouterr()
        return code, _strict_json(ergebnis), out

    return call


def _by_name(document: dict) -> dict[str, dict]:
    return {Path(item["path"]).name: item for item in document["files"]}


def test_pruefen_counts_the_file_and_a_second_run_gives_the_same_numbers(surrogate_library, run, state_dir):
    root, bad = surrogate_library
    code, first, _ = run("einrichten", "--pruefen", "--library", root)
    assert (code, first["reason"], first["exit"]) == (0, "ok", 0), first.get("message")
    assert first["library"]["mp3"] == 3 and first["library"]["grid"] == 3 and first["library"]["cued"] == 2
    assert first["library"]["unreadable"] == 0 and first["library"]["examples"] == 2
    cache = state_dir / "cache" / "scan.jsonl"
    lines = [json.loads(line) for line in cache.read_bytes().decode("utf-8").splitlines()]
    assert {line["record"]["path"] for line in lines} >= {bad.as_posix()}
    code, second, _ = run("einrichten", "--pruefen", "--library", root)  # from the scan cache now
    assert code == 0 and second["library"] == first["library"]


def test_status_and_the_dry_run_list_the_file_like_any_other(surrogate_library, run, tmp_path):
    root, bad = surrogate_library
    code, document, out = run("status", root)
    assert code == 0 and _by_name(document)[bad.name]["state"] == "hat_cues"
    assert document["counts"]["hat_cues"] == 2 and document["counts"]["bereit"] == 1
    listing = tmp_path / "liste.txt"  # how MusicAutomate can name such a file: a JSON line, ASCII escapes
    listing.write_text(json.dumps({"path": str(bad)}) + "\n", encoding="utf-8")
    code, document, out = run("status", "--dateiliste", listing)
    assert code == 0 and [(item["path"], item["state"]) for item in document["files"]] == [(str(bad), "hat_cues")]
    production = write_production(tmp_path / "prod")
    code, document, out = run("vorschlag", root, "--modell", production, "--alle", "--csv", tmp_path / "lauf.csv")
    assert code == 0 and document["reason"] == "ok", document.get("message")
    assert _by_name(document)[bad.name]["status"] == "hat_cues" and _by_name(document)["gut.mp3"]["status"] == "vorschlag"
    assert "kaputt" in out
    assert "kaputt\\udcff name.mp3" in (tmp_path / "lauf.csv").read_bytes().decode("utf-8-sig")


def test_writing_checking_and_undoing_the_file(surrogate_library, run, tmp_path, state_dir, monkeypatch):
    root, bad = surrogate_library
    sf.set_markers(bad, cues=())  # no cues: it gets a proposal
    before = bad.read_bytes()
    production = write_production(tmp_path / "prod")
    code, document, _ = run("vorschlag", root, "--modell", production, "--schreiben")
    assert code == 0 and document["reason"] == "ok", document.get("message")
    item = _by_name(document)[bad.name]
    assert item["status"] == "geschrieben" and item["path"] == str(bad) and sf.read_cues(bad)
    planned = {Path(e.data["track"]["path"]).name: e for e in Ledger().events() if e.event == PLANNED}
    written = {e.ref for e in Ledger().events() if e.event == WRITTEN}
    entry = planned[bad.name]
    assert entry.data["track"]["path"] == str(bad) and entry.id in written and item["ledger"] == entry.id
    record = Path(entry.data["backup_record"])
    assert record.name.endswith(f"_{hashlib.sha1(str(bad).encode('utf-8', 'surrogatepass')).hexdigest()[:12]}.json")
    assert _strict_json(record)["path"] == str(bad)
    assert (state_dir / "ledger" / "ledger.jsonl").read_bytes().decode("utf-8")

    code, document, _ = run("durchgang")
    assert code == 0 and document["counts"]["unveraendert"] == 2, document
    code, document, _ = run("status", "--durchgang", root)
    item = _by_name(document)[bad.name]
    assert code == 0 and (item["state"], item["provenance"], item["cues"]) == ("hat_cues", "tool", len(entry.data["cues"]))
    assert (item["tool"]["entry"], item["tool"]["status"]) == (entry.id, "unveraendert")
    monkeypatch.setattr(backfill, "BACKUPS_DIR", tmp_path / "backups")  # as test_cli_ledger.import_paths
    monkeypatch.setattr(backfill, "DEMO_DIR", tmp_path / "keine_demo")
    monkeypatch.setattr(backfill, "DEFAULT_RUN_CSVS", {})
    monkeypatch.setattr(backfill, "INDEX_PATH", tmp_path / "kein_index.jsonl")
    code, document, _ = run("ledger-import", "--trocken")
    assert code == 0 and document["counts"]["vorhanden"] == 2 and document["counts"]["fehler"] == 0, document
    code, document, _ = run("einrichten", "--pruefen", "--library", root)  # with a ledger: the digest cache too
    assert code == 0 and document["library"]["tool_only"] == 2 and document["library"]["mp3"] == 3
    assert (state_dir / "cache" / "digests.jsonl").read_bytes().decode("utf-8")

    code, document, _ = run("zurueck", "--lauf", entry.run)
    assert code == 0 and _by_name(document)[bad.name]["result"] == "identisch", document
    assert bad.read_bytes() == before
    assert any(e.event == RESTORED and e.ref == entry.id for e in Ledger().events())


def test_an_undo_refused_because_the_user_changed_the_cues_ends_the_run_normally(surrogate_library, run):
    """The refused restore looks for newer backups of the file by the name tagwrite gives them (cli._newer_records)."""
    root, bad = surrogate_library
    sf.set_markers(bad, cues=())
    code, document, _ = run("vorschlag", root, "--modell", write_production(root.parent / "prod"), "--schreiben")
    assert code == 0 and {_by_name(document)[name]["status"] for name in (bad.name, "gut.mp3")} == {"geschrieben"}
    entry = next(e for e in Ledger().events() if e.event == PLANNED and Path(e.data["track"]["path"]).name == bad.name)
    sf.set_markers(bad, cues=[(sf.bar_ms(5), "")])  # the user moved the cues in Serato
    changed = bad.read_bytes()

    code, document, _ = run("zurueck", "--lauf", entry.run)
    assert (code, document["reason"]) == (0, "ok"), document.get("message")
    results = {name: item["result"] for name, item in _by_name(document).items()}
    assert results == {bad.name: "von_dir_geaendert", "gut.mp3": "identisch"}
    assert bad.read_bytes() == changed


def test_the_gridcheck_tool_prints_a_line_for_every_file(surrogate_library, tmp_path):
    """python -m autocue.gridcheck on a strict UTF-8 stdout: the name is escaped, the files after it still get a line."""
    root, bad = surrogate_library
    normal = root / "Techno" / "Für Elise – Кино 🎧.mp3"
    (root / "Techno" / "cued.mp3").rename(normal)
    files = [root / "Techno" / "gut.mp3", bad, normal]
    env = os.environ | {"PYTHONPATH": str(cli.PROJECT_ROOT), "PYTHONIOENCODING": "utf-8:strict"}
    done = subprocess.run([sys.executable, "-P", "-B", "-m", "autocue.gridcheck", *map(str, files)], cwd=tmp_path,
                          env=env, capture_output=True, timeout=300)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    lines = done.stdout.decode("utf-8").splitlines()
    assert [json.loads(line)["path"] for line in lines] == [str(path) for path in files]
    assert "\\udcff" in lines[1]
    normal_line = json.loads(lines[2])
    assert lines[2] == json.dumps(normal_line, ensure_ascii=False)  # a normal name: the line as before, byte for byte


def test_a_real_process_prints_the_document_and_the_progress(surrogate_library, tmp_path):
    root, bad = surrogate_library
    env = os.environ | {"AUTOCUE_LIBRARY": str(root), "PYTHONPATH": str(cli.PROJECT_ROOT), "AUTOCUE_PLATFORM": "win32"}
    env.pop("PYTHONIOENCODING", None)

    def autocue(*args: object) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-P", "-B", "-m", "autocue", *map(str, args)], cwd=tmp_path, env=env,
                              capture_output=True, timeout=300)

    done = autocue("einrichten", "--pruefen", "--library", root, "--json")
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert json.loads(done.stdout.decode("utf-8"))["library"]["mp3"] == 3
    progress = [json.loads(line) for line in done.stderr.decode("utf-8").splitlines() if line.startswith("{")]
    assert str(bad) in {event.get("path") for event in progress}
    done = autocue("status", root, "--alle")  # the console lines of a person
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert b"kaputt" in done.stdout


# ----------------------------------------------------------------------------- contract 3.2: what --pruefen reads


def test_with_a_ledger_pruefen_also_reads_the_files_it_points_to_outside_the_library(
    tmp_path, monkeypatch, serato_mp3, run, state_dir
):
    """Checked for the sentence added to contract 3.2: read (and digested), never changed."""
    library_a = tmp_path / "Musik" / "Library"
    monkeypatch.setattr(paths, "LIBRARY_ROOT", library_a)
    monkeypatch.setattr(cli, "LIBRARY_ROOT", library_a)
    monkeypatch.setattr(cli, "BACKUPS_DIR", tmp_path / "backups")
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    written = serato_mp3("Musik/Library/Techno/a.mp3").resolve()
    code, document, _ = run("vorschlag", written, "--modell", write_production(tmp_path / "prod"), "--schreiben")
    assert code == 0 and document["files"][0]["status"] == "geschrieben"
    (state_dir / "cache" / "digests.jsonl").unlink(missing_ok=True)
    other = tmp_path / "Andere"
    serato_mp3("Andere/Techno/b.mp3")
    before = sf.snapshot([written])
    code, document, _ = run("einrichten", "--pruefen", "--library", other)
    assert code == 0 and document["library"]["mp3"] == 1
    digested = [json.loads(line)["path"] for line in (state_dir / "cache" / "digests.jsonl").read_text("utf-8").splitlines()]
    assert str(written) in digested and sf.snapshot([written]) == before
