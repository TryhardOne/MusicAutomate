"""Tests of the machine interface (autocue.commands._common) and the command registry (autocue.commands).

Result documents, --ergebnis on every early exit and its atomic write, the --json stdout
contract, JSON progress, the stop file, --dateiliste, the exception mapping, and the
discovery of command modules including the dispatch hook in cli.main. Command modules for
the registry tests are written into a package under tmp_path.
"""

import argparse
import importlib
import json
import sys
import textwrap
from pathlib import Path

import pytest

from autocue import cli, commands, paths, predict, state
from autocue.commands import _common, register_all
from autocue.commands._common import (
    EXIT_FAILED,
    EXIT_LEDGER,
    EXIT_LOCK,
    EXIT_MACHINE,
    EXIT_NO_MODEL,
    EXIT_OK,
    EXIT_SERATO,
    EXIT_USAGE,
    REASONS,
    SCHEMA,
    DateilisteError,
    JsonProgress,
    ListedFile,
    Result,
    StopFile,
    add_machine_options,
    exit_for,
    read_dateiliste,
    read_dateiliste_entries,
)
from autocue.locks import LockBusyError
from autocue.state import MACHINE_ENV, MachineNotAllowed


class SeratoStartedError(Exception):
    """Stand-in named like tagwrite's class: exit_for maps exceptions by class name."""


class LedgerError(RuntimeError):
    """Stand-in named like autocue.ledger's class."""


class LedgerCorrupt(LedgerError):
    """A subclass is mapped through the MRO."""


class ProvenanceError(RuntimeError):
    """Stand-in named like autocue.trainset's class."""


def args_for(tmp_path: Path, *, json_mode: bool = False, ergebnis: bool = True, **more) -> argparse.Namespace:
    return argparse.Namespace(json=json_mode, ergebnis=tmp_path / "ergebnis.json" if ergebnis else None, **more)


def read_result(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------- exit codes and mapping


def test_exit_codes_and_reasons():
    assert (EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_SERATO, EXIT_NO_MODEL, EXIT_LOCK, EXIT_LEDGER, EXIT_MACHINE) == tuple(range(8))
    assert len(set(REASONS)) == len(REASONS) == 19
    # the contract's reasons (contract_autocue_ma.md, "Exit codes and reasons"; contract_autocue_ma_einrichtung.md, 2.)
    assert set(REASONS) == {
        "ok", "abgebrochen", "stopdatei", "ausgabe_geschlossen", "fehler", "aufruffehler", "serato_laeuft",
        "kein_modell", "sperre_belegt", "ledger_fehler", "maschine_nicht_freigegeben",
        "nicht_faellig", "gpu_belegt", "laeuft_schon", "voraussetzung_fehlt", "nicht_unterstuetzt", "library_fehlt",
        "library_ungeeignet", "fremd_beschrieben",
    }
    assert SCHEMA == "autocue-ma/1"
    for code in range(9):
        assert f" {code} " in _common.EXIT_CODES_TEXT  # the help names every exit code


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (SeratoStartedError("Serato wurde gestartet"), ("serato_laeuft", 3)),
        (predict.ProductionError("kein Modell"), ("kein_modell", 4)),
        (LockBusyError(Path("w.lock"), None), ("sperre_belegt", 5)),
        (LedgerError("kaputt"), ("ledger_fehler", 6)),
        (LedgerCorrupt("Zeile 3"), ("ledger_fehler", 6)),
        (ProvenanceError("Werkzeug-Cues"), ("ledger_fehler", 6)),
        (state.StateError("Zustandsordner"), ("ledger_fehler", 6)),
        (MachineNotAllowed("LAPTOP"), ("maschine_nicht_freigegeben", 7)),  # before its base StateError
        (DateilisteError("Zeile 2"), ("aufruffehler", 2)),
        (KeyboardInterrupt(), ("abgebrochen", 1)),
        (ZeroDivisionError("bug"), ("abgebrochen", 1)),
    ],
    ids=lambda v: type(v).__name__ if isinstance(v, BaseException) else None,
)
def test_exit_for_maps_exceptions(exc, expected):
    assert exit_for(exc) == expected
    assert expected[0] in REASONS


# ----------------------------------------------------------------------------- Result


def test_finish_writes_the_document_and_returns_the_exit_code(tmp_path):
    result = Result("autocue-test/1", args_for(tmp_path))
    result.set(run="20261122-101500", counts={"ok": 1})
    result.track({"path": "C:/a.mp3", "status": "ok"})
    assert result.finish("ok", EXIT_OK) == EXIT_OK
    document = read_result(tmp_path / "ergebnis.json")
    assert list(document)[:5] == ["schema", "format", "reason", "exit", "time"]
    assert list(document)[5:7] == ["features", "setup"]  # the envelope of contract_autocue_ma_einrichtung.md, 1.
    assert document | {"time": None, "features": None, "setup": None} == {
        "schema": SCHEMA, "format": "autocue-test/1", "reason": "ok", "exit": 0, "time": None, "features": None,
        "setup": None, "run": "20261122-101500", "counts": {"ok": 1}, "tracks": [{"path": "C:/a.mp3", "status": "ok"}],
    }
    assert result.finished and result.exit_code == 0 and result.reason == "ok"
    with pytest.raises(RuntimeError):
        result.finish("ok", EXIT_OK)


def test_without_options_nothing_is_written_or_printed(tmp_path, capsys):
    assert Result("autocue-test/1", argparse.Namespace()).finish("ok", EXIT_OK) == 0
    assert Result("autocue-test/1").finish("abgebrochen", EXIT_FAILED) == 1
    assert capsys.readouterr() == ("", "")
    assert list(tmp_path.iterdir()) == []


def test_paths_become_strings_other_types_are_refused(tmp_path, capsys):
    result = Result("autocue-test/1", args_for(tmp_path, json_mode=True))
    result.set(backup_dir=tmp_path / "Sicherung äö")
    result.track({"path": tmp_path / "a.mp3"})
    result.finish("ok", EXIT_OK)
    document = read_result(tmp_path / "ergebnis.json")
    assert document["backup_dir"] == str(tmp_path / "Sicherung äö") and document["tracks"] == [{"path": str(tmp_path / "a.mp3")}]
    assert json.loads(capsys.readouterr().out) == document
    with pytest.raises(TypeError, match="set ist im Ergebnisdokument nicht erlaubt"):
        broken = Result("autocue-test/1", args_for(tmp_path))
        broken.set(counts={1, 2})
        broken.finish("ok", EXIT_OK)
    assert read_result(tmp_path / "ergebnis.json") == document  # the earlier result stays


def test_items_key_and_reserved_fields(tmp_path):
    result = Result("autocue-status/1", args_for(tmp_path), items="files")
    item = {"path": "x", "state": "bereit"}
    result.track(item)
    item["state"] = "geändert"  # track() keeps a copy
    for reserved in ("schema", "format", "reason", "exit", "files"):
        with pytest.raises(ValueError):
            result.set(**{reserved: 1})
    result.finish("ok", EXIT_OK)
    document = read_result(tmp_path / "ergebnis.json")
    assert document["files"] == [{"path": "x", "state": "bereit"}] and "tracks" not in document


def _raise_lock(tmp_path, monkeypatch):
    raise LockBusyError(tmp_path / "write.lock", {"pid": 4711, "purpose": "anderer Lauf", "host": "STUDIOPC"})


def _raise_machine(tmp_path, monkeypatch):
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    state.require_machine()


def _raise_no_model(tmp_path, monkeypatch):
    predict.load_production(tmp_path / "kein_modell")


def _raise_serato(tmp_path, monkeypatch):
    raise SeratoStartedError("Serato wurde gestartet (Serato DJ Pro.exe)")


def _raise_ledger(tmp_path, monkeypatch):
    raise LedgerCorrupt("Ledger Zeile 12 unlesbar")


def _raise_ctrl_c(tmp_path, monkeypatch):
    raise KeyboardInterrupt


def _raise_dateiliste(tmp_path, monkeypatch):
    read_dateiliste(tmp_path / "gibt_es_nicht.txt")


@pytest.mark.parametrize(
    ("cause", "reason", "code", "message"),
    [
        (_raise_serato, "serato_laeuft", EXIT_SERATO, "Serato wurde gestartet"),
        (_raise_no_model, "kein_modell", EXIT_NO_MODEL, "kein_modell"),
        (_raise_lock, "sperre_belegt", EXIT_LOCK, "anderer Lauf"),
        (_raise_machine, "maschine_nicht_freigegeben", EXIT_MACHINE, "LAPTOP"),
        (_raise_ledger, "ledger_fehler", EXIT_LEDGER, "Zeile 12"),
        (_raise_ctrl_c, "abgebrochen", EXIT_FAILED, "Strg+C"),
        (_raise_dateiliste, "aufruffehler", EXIT_USAGE, "Dateiliste nicht gefunden"),
    ],
    ids=["serato", "kein-modell", "sperre", "maschine", "ledger", "strg-c", "dateiliste"],
)
@pytest.mark.parametrize("json_mode", [False, True], ids=["text", "json"])
def test_ergebnis_is_written_on_every_early_exit(tmp_path, monkeypatch, capsys, cause, reason, code, message, json_mode):
    def handler(args: argparse.Namespace) -> int:
        with Result("autocue-test/1", args) as result:
            result.track({"path": "C:/erster.mp3", "status": "ok"})
            cause(tmp_path, monkeypatch)
            return result.finish("ok", EXIT_OK)  # never reached
        return result.exit_code

    assert handler(args_for(tmp_path, json_mode=json_mode)) == code
    document = read_result(tmp_path / "ergebnis.json")
    assert (document["schema"], document["reason"], document["exit"]) == (SCHEMA, reason, code)
    assert message in document["message"]
    assert document["tracks"] == [{"path": "C:/erster.mp3", "status": "ok"}]  # what was done before the exit
    out, err = capsys.readouterr()
    if json_mode:
        assert json.loads(out) == document and message not in err  # the message is in the document only
    else:
        assert out == "" and message in err


def test_ergebnis_is_written_when_the_stop_file_appears(tmp_path):
    stop_path = tmp_path / "stop"
    args = args_for(tmp_path, stopdatei=stop_path)
    stop = StopFile.for_args(args)
    with Result("autocue-test/1", args) as result:
        for number in range(1, 4):
            if stop.requested():
                code = result.finish("stopdatei", EXIT_FAILED, message=f"angehalten vor Track {number}")
                break
            result.track({"n": number})
            if number == 2:
                stop_path.write_text("", encoding="utf-8")
    assert code == EXIT_FAILED
    document = read_result(tmp_path / "ergebnis.json")
    assert (document["reason"], document["exit"], len(document["tracks"])) == ("stopdatei", 1, 2)


def test_ergebnis_is_written_atomically(tmp_path, monkeypatch):
    target = tmp_path / "ergebnis.json"
    Result("autocue-test/1", args_for(tmp_path)).finish("ok", EXIT_OK)
    earlier = target.read_bytes()

    def crashing_dump(document, fh, **kwargs):
        fh.write('{"schema": "autocue-ma/1", "halb')
        raise RuntimeError("Absturz mitten in json.dump")

    monkeypatch.setattr(_common.json, "dump", crashing_dump)
    with pytest.raises(RuntimeError, match="Absturz"):
        with Result("autocue-test/1", args_for(tmp_path)) as result:
            result.finish("ok", EXIT_OK)
    assert target.read_bytes() == earlier  # the earlier result is untouched
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ergebnis.json"]  # no temporary file left

    target.unlink()
    with pytest.raises(RuntimeError):
        Result("autocue-test/1", args_for(tmp_path)).finish("ok", EXIT_OK)
    assert list(tmp_path.iterdir()) == []  # no partial file either


def test_json_prints_exactly_one_document_and_nothing_else(tmp_path, capsys):
    args = args_for(tmp_path, json_mode=True)
    progress = JsonProgress.for_args(args)
    with Result("autocue-test/1", args) as result:
        print("eine menschliche Zeile, die unterdrückt wird")
        sys.stdout.write("noch eine\n")
        for n, name in enumerate(["Ä – b.mp3", "c 😀.mp3"], 1):
            progress.progress(n, 2, Path("C:/Musik") / name)
            progress.track(Path("C:/Musik") / name, "ok")
            result.track({"path": f"C:/Musik/{name}", "status": "ok"})
        code = result.finish("ok", EXIT_OK)
    print("nach dem Block wieder sichtbar")
    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert code == 0 and lines[1:] == ["nach dem Block wieder sichtbar"]
    document = json.loads(lines[0])
    assert lines[0].isascii()  # survives any console code page
    assert document == read_result(tmp_path / "ergebnis.json")
    assert [t["path"] for t in document["tracks"]] == ["C:/Musik/Ä – b.mp3", "C:/Musik/c 😀.mp3"]
    events = [json.loads(line) for line in err.splitlines()]
    assert events == [
        {"event": "progress", "n": 1, "total": 2, "path": str(Path("C:/Musik/Ä – b.mp3"))},
        {"event": "track", "path": str(Path("C:/Musik/Ä – b.mp3")), "status": "ok"},
        {"event": "progress", "n": 2, "total": 2, "path": str(Path("C:/Musik/c 😀.mp3"))},
        {"event": "track", "path": str(Path("C:/Musik/c 😀.mp3")), "status": "ok"},
    ]
    assert "😀" in (tmp_path / "ergebnis.json").read_text(encoding="utf-8")  # the file is real UTF-8


def test_fail_prints_the_message_only_in_text_mode(tmp_path, capsys):
    assert Result("autocue-test/1", args_for(tmp_path)).fail("aufruffehler", EXIT_USAGE, "--trotz-serato geht nicht mit --json") == 2
    out, err = capsys.readouterr()
    assert out == "" and "--trotz-serato geht nicht mit --json" in err
    assert read_result(tmp_path / "ergebnis.json")["message"] == "--trotz-serato geht nicht mit --json"


def test_an_unmapped_exception_is_recorded_and_raised(tmp_path, capsys):
    with pytest.raises(ZeroDivisionError):
        with Result("autocue-test/1", args_for(tmp_path, json_mode=True)):
            1 / 0
    document = read_result(tmp_path / "ergebnis.json")
    assert (document["reason"], document["exit"]) == ("abgebrochen", EXIT_FAILED)
    assert "ZeroDivisionError" in document["message"]
    assert json.loads(capsys.readouterr().out) == document


@pytest.mark.parametrize(
    ("code", "reason", "exit_code"),
    [(2, "aufruffehler", 2), (5, "sperre_belegt", 5), (None, "ok", 0), (0, "ok", 0), ("Text", "abgebrochen", 1)],
    ids=["2", "5", "none", "0", "text"],
)
def test_a_system_exit_is_recorded_with_the_code_the_process_ends_with(tmp_path, capsys, code, reason, exit_code):
    """Fixed bug: sys.exit(2) inside the block was recorded as 'abgebrochen', exit 1, while the process
    ended with 2; now the document carries the real exit code (sys.exit semantics) and SystemExit goes on."""
    with pytest.raises(SystemExit) as caught:
        with Result("autocue-test/1", args_for(tmp_path, json_mode=True)):
            sys.exit(code)
    assert caught.value.code == code
    document = read_result(tmp_path / "ergebnis.json")
    assert (document["reason"], document["exit"]) == (reason, exit_code)
    assert json.loads(capsys.readouterr().out) == document


def test_a_block_ending_without_finish_is_an_error_with_a_document(tmp_path):
    with pytest.raises(RuntimeError, match="ohne finish"):
        with Result("autocue-test/1", args_for(tmp_path)):
            pass
    assert read_result(tmp_path / "ergebnis.json")["reason"] == "abgebrochen"


def test_an_exception_after_finish_is_not_swallowed(tmp_path):
    with pytest.raises(LockBusyError):
        with Result("autocue-test/1", args_for(tmp_path)) as result:
            result.finish("ok", EXIT_OK)
            raise LockBusyError(tmp_path / "x", None)
    assert read_result(tmp_path / "ergebnis.json")["reason"] == "ok"


def test_unwritable_ergebnis_is_a_warning(tmp_path, capsys):
    blocker = tmp_path / "datei"
    blocker.write_text("", encoding="utf-8")
    args = argparse.Namespace(json=True, ergebnis=blocker / "ergebnis.json")  # its "folder" is a file
    assert Result("autocue-test/1", args).finish("ok", EXIT_OK) == EXIT_OK
    out, err = capsys.readouterr()
    assert json.loads(out)["reason"] == "ok" and "Ergebnisdatei nicht geschrieben" in err


def test_closed_stdout_does_not_break_finish(tmp_path, monkeypatch):
    class Closed:
        def write(self, text):
            raise OSError(22, "Invalid argument")

        def flush(self):
            raise OSError(22, "Invalid argument")

    monkeypatch.setattr(sys, "stdout", Closed())
    assert Result("autocue-test/1", args_for(tmp_path, json_mode=True)).finish("ok", EXIT_OK) == EXIT_OK
    assert read_result(tmp_path / "ergebnis.json")["reason"] == "ok"


# ----------------------------------------------------------------------------- options


def parser_with_options(**flags) -> argparse.ArgumentParser:
    parser = cli._Parser(prog="autocue test")
    add_machine_options(parser, **flags)
    return parser


def test_machine_options(tmp_path):
    full = parser_with_options(dateiliste=True, stopdatei=True)
    args = full.parse_args(["--json", "--ergebnis", str(tmp_path / "e.json"), "--dateiliste", "l.txt", "--stopdatei", "s"])
    assert args.json and args.ergebnis == (tmp_path / "e.json").resolve()
    assert args.dateiliste == Path("l.txt") and args.stopdatei == Path("s")
    plain = parser_with_options().parse_args([])
    assert not plain.json and plain.ergebnis is None and not hasattr(plain, "dateiliste") and not hasattr(plain, "stopdatei")
    with pytest.raises(SystemExit):
        parser_with_options().parse_args(["--dateiliste", "l.txt"])


def _refused(capsys, *argv: str) -> str:
    with pytest.raises(SystemExit) as caught:
        parser_with_options().parse_args(list(argv))
    assert caught.value.code == EXIT_USAGE
    return capsys.readouterr().err


def test_ergebnis_needs_a_json_name(tmp_path, capsys):
    assert "--ergebnis: braucht einen Dateinamen mit der Endung .json" in _refused(capsys, "--ergebnis", str(tmp_path / "e.txt"))


def test_ergebnis_is_refused_in_the_music_folder(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(paths, "LIBRARY_ROOT", tmp_path / "Musik" / "Library")
    assert "liegt im Musikordner" in _refused(capsys, "--ergebnis", str(tmp_path / "Musik" / "Library" / "x.json"))
    assert "liegt im Musikordner" in _refused(capsys, "--ergebnis", str(tmp_path / "Musik" / "x.json"))
    real = paths.DEFAULT_LIBRARY_ROOT.parent / "ergebnis.json"  # the real music folder: only checked, never written
    assert "liegt im Musikordner" in _refused(capsys, "--ergebnis", str(real))
    assert not (tmp_path / "Musik").exists()


def test_ergebnis_overwrites_only_empty_files_and_earlier_results(tmp_path, capsys):
    foreign = tmp_path / "fremd.json"
    foreign.write_text('{"wichtig": true}', encoding="utf-8")
    assert "gibt es schon und ist kein Ergebnis von autocue" in _refused(capsys, "--ergebnis", str(foreign))
    folder = tmp_path / "ordner.json"
    folder.mkdir()
    assert "ist ein Ordner" in _refused(capsys, "--ergebnis", str(folder))
    empty = tmp_path / "leer.json"
    empty.write_bytes(b"")  # as tempfile.mkstemp leaves it
    assert parser_with_options().parse_args(["--ergebnis", str(empty)]).ergebnis == empty.resolve()
    Result("autocue-test/1", argparse.Namespace(ergebnis=empty)).finish("ok", EXIT_OK)
    assert parser_with_options().parse_args(["--ergebnis", str(empty)]).ergebnis == empty.resolve()
    assert foreign.read_text(encoding="utf-8") == '{"wichtig": true}'


# ----------------------------------------------------------------------------- progress and stop file


def test_json_progress_is_silent_without_json(capsys):
    progress = JsonProgress.for_args(argparse.Namespace(json=False))
    progress.progress(1, 2, Path("a.mp3"))
    progress.track(Path("a.mp3"), "ok")
    assert capsys.readouterr() == ("", "")
    assert not JsonProgress.for_args(argparse.Namespace(json=False, ergebnis=None)).enabled


def test_json_progress_runs_with_ergebnis_alone(tmp_path, capsys):
    """Contract: progress lines on stderr whenever --ergebnis or --json is given (MusicAutomate uses --ergebnis)."""
    args = argparse.Namespace(json=False, ergebnis=tmp_path / "e.json")
    assert _common.machine_mode(args) and not _common.machine_mode(argparse.Namespace(json=False, ergebnis=None))
    progress = JsonProgress.for_args(args)
    progress.progress(1, 1, Path("a.mp3"))
    progress.track(Path("a.mp3"), "geschrieben")
    out, err = capsys.readouterr()
    assert out == ""
    assert [json.loads(line) for line in err.splitlines()] == [
        {"event": "progress", "n": 1, "total": 1, "path": "a.mp3"},
        {"event": "track", "path": "a.mp3", "status": "geschrieben"},
    ]


def test_add_machine_options_returns_its_group():
    parser = cli._Parser(prog="autocue test")
    group = add_machine_options(parser)
    group.add_argument("--extra", action="store_true")
    assert parser.parse_args(["--extra"]).extra


def test_json_progress_extra_fields_and_a_broken_stream():
    class Broken:
        def write(self, text):
            raise OSError("weg")

    progress = JsonProgress(True, Broken())
    progress.track(Path("a.mp3"), "fehler", message="kaputt")  # no exception
    assert not progress.enabled


def test_stop_file(tmp_path):
    assert not StopFile(None).requested()
    stop = StopFile(tmp_path / "stop")
    assert not stop.requested()
    (tmp_path / "stop").write_text("", encoding="utf-8")
    assert stop.requested()
    (tmp_path / "stop").unlink()
    assert stop.requested()  # stays requested
    assert StopFile.for_args(argparse.Namespace()).path is None


# ----------------------------------------------------------------------------- --dateiliste


def test_dateiliste_bom_crlf_comments_umlauts(tmp_path):
    listing = tmp_path / "liste.txt"
    lines = [
        "# exportiert von MusicAutomate",
        r"C:\Musik\Techno\Ärger – Über.mp3",
        "",
        "   ",
        r"  C:\Musik\Hardcore\Rushin' Around!.mp3  ",
        "relativ/datei mit # zeichen.mp3",
        "#C:\\auskommentiert.mp3",
    ]
    listing.write_bytes(b"\xef\xbb\xbf" + "\r\n".join(lines).encode("utf-8") + b"\r\n")
    assert read_dateiliste(listing) == [
        Path(r"C:\Musik\Techno\Ärger – Über.mp3"),
        Path(r"C:\Musik\Hardcore\Rushin' Around!.mp3"),
        Path("relativ/datei mit # zeichen.mp3"),
    ]


def test_dateiliste_json_lines_keep_origin_information(tmp_path):
    listing = tmp_path / "liste.jsonl"
    rows = [
        {"path": "C:/Musik/Techno/A – B.mp3", "exported_at": "2026-11-22T10:15:00", "overwritten": True, "source": "beatport"},
        {"path": "C:/Musik/House/C.mp3"},
    ]
    listing.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\nC:/Musik/blank.mp3\n", encoding="utf-8")
    assert read_dateiliste_entries(listing) == [
        ListedFile(Path("C:/Musik/Techno/A – B.mp3"), {"exported_at": "2026-11-22T10:15:00", "overwritten": True, "source": "beatport"}),
        ListedFile(Path("C:/Musik/House/C.mp3"), {}),
        ListedFile(Path("C:/Musik/blank.mp3"), {}),
    ]
    assert read_dateiliste(listing)[0] == Path("C:/Musik/Techno/A – B.mp3")


def test_dateiliste_with_400_paths_beyond_the_command_line_limit(tmp_path):
    paths_in = [tmp_path / "Musik" / f"Künstler {i:03d}" / (f"Ein sehr langer Titel – Remix {i} " * 3 + ".mp3") for i in range(400)]
    listing = tmp_path / "liste.txt"
    listing.write_text("\n".join(map(str, paths_in)), encoding="utf-8")
    assert sum(len(str(p)) + 1 for p in paths_in) > 32_767  # would not fit on a Windows command line
    assert read_dateiliste(listing) == paths_in


@pytest.mark.parametrize(
    ("content", "match"),
    [
        (b'C:/a.mp3\n{"path": "C:/b.mp3",\n', "Zeile 2: kein gültiges JSON"),
        (b'{"pfad": "C:/b.mp3"}\n', 'Zeile 1: JSON-Objekt ohne "path"'),
        (b'{"path": ""}\n', 'JSON-Objekt ohne "path"'),
        (b'{"path": 3}\n', 'JSON-Objekt ohne "path"'),
        (b"C:/a.mp3\nC:/\xe4rger.mp3\n", r"nicht UTF-8-kodiert \(Zeile 2\)"),
    ],
    ids=["json-kaputt", "ohne-path", "leerer-path", "path-zahl", "latin-1"],
)
def test_dateiliste_errors_name_the_line(tmp_path, content, match):
    listing = tmp_path / "liste.txt"
    listing.write_bytes(content)
    with pytest.raises(DateilisteError, match=match):
        read_dateiliste(listing)


def test_missing_dateiliste(tmp_path):
    with pytest.raises(DateilisteError, match="nicht gefunden"):
        read_dateiliste(tmp_path / "fehlt.txt")
    with pytest.raises(DateilisteError, match="nicht lesbar"):
        read_dateiliste(tmp_path)  # a folder
    empty = tmp_path / "leer.txt"
    empty.write_text("# nur ein Kommentar\n", encoding="utf-8")
    assert read_dateiliste(empty) == []


# ----------------------------------------------------------------------------- command registry and the cli hook

FAKE_COMMAND = '''
"""A test command (written by test_commands_common)."""

from autocue.commands import _common

HANDLER = None  # the test sets the behaviour


def register(subparsers):
    parser = subparsers.add_parser("probe", aliases=["pr"], help="Testbefehl")
    _common.add_machine_options(parser, dateiliste=True, stopdatei=True)
    parser.set_defaults(handler=run)


def run(args, serato_check):
    return HANDLER(args, serato_check)
'''

NESTED_COMMAND = '''
def register(subparsers):
    parser = subparsers.add_parser("gruppe", help="Befehl mit Unterbefehlen")
    inner = parser.add_subparsers(dest="unterbefehl", required=True)
    for name in ("eins", "zwei"):
        inner.add_parser(name).set_defaults(handler=lambda args, check, name=name: {"eins": 11, "zwei": 12}[name])
'''


@pytest.fixture
def command_package(tmp_path, monkeypatch):
    """A package autocue_testbefehle in tmp_path with command modules, imported fresh."""
    package = tmp_path / "pkg" / "autocue_testbefehle"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('"""Test commands."""\n', encoding="utf-8")
    (package / "probe.py").write_text(FAKE_COMMAND, encoding="utf-8")
    (package / "gruppe.py").write_text(NESTED_COMMAND, encoding="utf-8")
    (package / "_hilfe.py").write_text("raise RuntimeError('ein Hilfsmodul ist kein Befehl')\n", encoding="utf-8")
    (package / "kaputt.py").write_text("import gibt_es_nicht_ueberhaupt\n", encoding="utf-8")
    (package / "ohne_register.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path / "pkg"))
    for name in [m for m in sys.modules if m.startswith("autocue_testbefehle")]:
        monkeypatch.delitem(sys.modules, name)
    module = importlib.import_module("autocue_testbefehle")
    yield module
    for name in [m for m in sys.modules if m.startswith("autocue_testbefehle")]:
        del sys.modules[name]


def test_register_all_discovers_command_modules(command_package, capsys):
    parser = cli._Parser(prog="autocue")
    subparsers = parser.add_subparsers(dest="befehl", required=True)
    handlers = register_all(subparsers, command_package)
    probe = sys.modules["autocue_testbefehle.probe"]
    assert handlers == {"probe": probe.run, "pr": probe.run}  # nested parsers set handler on their subparsers
    assert {"probe", "pr", "gruppe"} <= set(subparsers.choices)
    assert "autocue_testbefehle._hilfe" not in sys.modules
    err = capsys.readouterr().err
    assert "Warnung: Befehlsmodul autocue_testbefehle.kaputt nicht geladen" in err and "gibt_es_nicht_ueberhaupt" in err
    assert "_hilfe" not in err and "ohne_register" not in err
    assert parser.parse_args(["gruppe", "zwei"]).handler(None, None) == 12


def test_the_real_command_package_skips_its_helpers():
    subparsers = cli._Parser(prog="autocue").add_subparsers(dest="befehl")
    handlers = register_all(subparsers)
    assert "_common" not in handlers and "_common" not in subparsers.choices
    assert register_all.__module__ == commands.__name__


@pytest.fixture
def cli_with_test_commands(command_package, monkeypatch):
    monkeypatch.setattr(cli, "register_all", lambda subparsers: register_all(subparsers, command_package))
    monkeypatch.setattr(cli, "_COMMANDS", dict(cli._COMMANDS))
    return importlib.import_module("autocue_testbefehle.probe")  # register_all reuses this module object


def test_cli_dispatches_to_command_modules(cli_with_test_commands, tmp_path, capsys):
    seen = []

    def handler(args, serato_check):
        seen.append((args.befehl, args.json, serato_check()))
        with Result("autocue-probe/1", args) as result:
            print("Text, der bei --json nicht auf stdout darf")
            return result.finish("ok", EXIT_OK)

    cli_with_test_commands.HANDLER = handler
    assert cli.main(["probe", "--json", "--ergebnis", str(tmp_path / "e.json")], serato_check=lambda: ["Serato.exe"]) == 0
    assert cli.main(["pr"], serato_check=list) == 0
    assert seen == [("probe", True, ["Serato.exe"]), ("pr", False, [])]
    out = capsys.readouterr().out
    first, rest = out.split("\n", 1)
    assert json.loads(first) == read_result(tmp_path / "e.json") and json.loads(first)["format"] == "autocue-probe/1"
    assert rest == "Text, der bei --json nicht auf stdout darf\n"  # the second run is a text run
    assert cli.main(["gruppe", "eins"]) == 11 and cli.main(["gruppe", "zwei"]) == 12


def test_cli_early_exit_through_a_command_module(cli_with_test_commands, tmp_path, monkeypatch, capsys):
    def handler(args, serato_check):
        with Result("autocue-probe/1", args) as result:
            state.require_machine()
            return result.finish("ok", EXIT_OK)
        return result.exit_code

    cli_with_test_commands.HANDLER = handler
    monkeypatch.setenv(MACHINE_ENV, "LAPTOP")
    assert cli.main(["probe", "--json", "--ergebnis", str(tmp_path / "e.json")]) == EXIT_MACHINE
    out, _ = capsys.readouterr()
    assert json.loads(out)["reason"] == "maschine_nicht_freigegeben" == read_result(tmp_path / "e.json")["reason"]


def test_cli_keeps_its_own_commands(cli_with_test_commands, capsys):
    assert cli.main(["--hilfe"]) == 0
    out = capsys.readouterr().out
    for name in ("vorschlag", "zurueck", "info", "probe", "gruppe"):
        assert name in out
    assert cli._COMMANDS["vorschlag"] is cli._cmd_vorschlag
    assert cli.main(["probe", "--ergebnis", "x.txt"]) == EXIT_USAGE  # a parse error of a module's option
    assert "--ergebnis: braucht einen Dateinamen mit der Endung .json" in capsys.readouterr().err
