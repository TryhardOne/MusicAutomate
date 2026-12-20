"""Volles Genre statt Sammelordner in den Genre-Spalten (04.12.2026).

Anlass (04.12.2026): In vielen Spalten stand statt des ganzen Genres (etwa
"Techno Peak") nur "Techno", obwohl in der Regel Platz fuer den vollen Namen
ist; er soll ganz angezeigt werden.

Ursache: Exporter.GENRE_MAP legt mehrere Genres in EINEN Library-Ordner
("techno peak"/"techno raw" -> "Techno", "psy-trance" -> "Trance"). scan()
legte in die Aktion nur den ORDNER ("genre"), und daraus speisten sich alle
drei Genre-Spalten: Export-Vorschau, Export-Verlauf (der Verlaufseintrag
speicherte nur den Ordner) und die Auto-Cue-Tabelle (Genre des Exports, sonst
der erste Ordner unter der Library).

Absicht:
* Neue Exporte tragen zusaetzlich das Genre laut Tag (Aktion "tag_genre",
  Verlaufseintrag "genre_tag"); "genre" (Ordner) bleibt, wie er ist — daran
  haengen Pfade, das Nachtragen aus dem Log und aeltere App-Staende auf dem
  zweiten Rechner (Format "v": 1 unveraendert, das neue Feld ist optional).
* Alte Verlaufseintraege und Auto-Cue-Zeilen ohne Export: der Genre-Tag der
  Datei — nur, wenn es die Datei gibt UND der Ordner ein Sammelordner ist
  (aus GENRE_MAP abgeleitet), im Hintergrund, einmal je Datei-Stand gemerkt;
  angezeigt nur, wenn der Tag zu diesem Ordner fuehrt. Sonst der Ordner.
* Auto-Cue liest dafuer nichts extra: der Tag kommt aus demselben Lesen wie
  die Waveform (core/serato_tags.read_serato).

Lauf: python -m pytest tests/test_genre_full_display.py -q
"""

import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import mutagen.id3
import pytest
from PySide6.QtWidgets import QApplication

from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import export_history as eh
from musicautomate.core import i18n
from musicautomate.core import serato_tags
from musicautomate.core.exporter import Exporter
from musicautomate.gui.widgets import autocue_waveforms as wf

# Ein gueltiger MPEG-1-Layer-III-Frame (wie tests/test_exporter_safety.py).
_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413


def _mp3(path, genre=None, artist=None, title=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_MPEG_FRAME * 4)
    tags = mutagen.id3.ID3()
    for key, value in (("TCON", genre), ("TPE1", artist), ("TIT2", title)):
        if value is not None:
            tags[key] = getattr(mutagen.id3, key)(encoding=3, text=[value])
    tags.save(str(path), v2_version=3)
    return str(path)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _german():
    old = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = old


@pytest.fixture(autouse=True)
def _fresh_genre_cache():
    eh._GENRE_TAG_CACHE.clear()
    yield
    eh._GENRE_TAG_CACHE.clear()


def _exporter(base, lib, dump):
    ex = Exporter.__new__(Exporter)
    ex._log = lambda *a, **k: None
    ex._base_dir = base
    ex._library_dir = lib
    ex._dump_dir = dump
    ex._reduce_dump_cover = False
    ex._dump_cover_max_px = 300
    ex._run_genre_title_name_adder = lambda: None
    ex._record_artist_activity = lambda filename: None
    return ex


def _record(dst, genre, *, genre_tag=None, ts="2026-12-01T10:00:00", host=None):
    rec = {"v": 1, "ts": ts, "host": host or eh.current_host(), "filename": os.path.basename(dst),
           "src": None, "dst": dst, "genre": genre, "ext": os.path.splitext(dst)[1].lower(),
           "overwritten": False, "size": None, "mtime_ns": None, "source": "export"}
    if genre_tag is not None:
        rec["genre_tag"] = genre_tag
    return rec


def _write_history(path, records):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def _rows(lib, hist, **kw):
    return {r.filename: r for r in eh.history_rows(str(lib), path=hist, shared_dir=None, **kw)}


# ---------------------------------------------------------------------------
# Sammelordner aus GENRE_MAP
# ---------------------------------------------------------------------------

def test_collection_folders_come_from_the_genre_map():
    folders = Exporter.collection_folders()
    assert {"techno", "trance", "samples"} <= folders
    assert "hard techno" not in folders and "hardstyle" not in folders
    assert Exporter.genre_in_folder("Techno Peak", "Techno") == "Techno Peak"
    assert Exporter.genre_in_folder("techno raw", "techno") == "techno raw"
    assert Exporter.genre_in_folder("Hard Techno", "Techno") == "Techno", "fuehrt in einen anderen Ordner"
    assert Exporter.genre_in_folder("", "Techno") == "Techno"
    assert Exporter.genre_in_folder(None, "Trance") == "Trance"


# ---------------------------------------------------------------------------
# Spalte 1: Export-Vorschau
# ---------------------------------------------------------------------------

def test_scan_keeps_the_folder_and_adds_the_tag_genre(tmp_path):
    src, lib, dump = tmp_path / "src", tmp_path / "lib", tmp_path / "dump"
    for d in (src, lib, dump):
        d.mkdir()
    _mp3(src / "A - One.mp3", genre="Techno Peak", artist="A", title="One")
    _mp3(src / "B - Two.mp3", genre="Hard Techno", artist="B", title="Two")
    actions, errors = _exporter(str(src), str(lib), str(dump)).scan()
    assert errors == []
    by_name = {a["filename"]: a for a in actions}
    peak = by_name["A - One.mp3"]
    assert (peak["genre"], peak["tag_genre"]) == ("Techno", "Techno Peak")
    assert peak["target_dir"] == os.path.join(str(lib), "Techno")
    hard = by_name["B - Two.mp3"]
    assert (hard["genre"], hard["tag_genre"]) == ("Hard Techno", "Hard Techno")


def test_export_preview_shows_the_tag_genre_and_keeps_the_target_folder(app, tmp_path):
    from musicautomate.gui.pages.export_page import ExportPage
    page = ExportPage()
    try:
        target = os.path.join(str(tmp_path), "lib", "Techno")
        page._populate_from_payload({"planned": [
            {"filename": "A - One.mp3", "src": "x", "dst": os.path.join(target, "A - One.mp3"),
             "genre": "Techno", "tag_genre": "Techno Peak", "target_dir": target,
             "target_dir_exists": True, "exists": False},
            # aeltere Aktion ohne tag_genre (z. B. aus einem Test): der Ordner
            {"filename": "B - Two.mp3", "src": "y", "dst": os.path.join(target, "B - Two.mp3"),
             "genre": "Techno", "target_dir": target, "target_dir_exists": True, "exists": False},
        ], "errors": []})
        table = page._table
        cells = {table.item(r, 0).text(): (table.item(r, 1).text(), table.item(r, 2).text())
                 for r in range(table.rowCount())}
        assert cells["A - One.mp3"] == ("Techno Peak", target)
        assert cells["B - Two.mp3"] == ("Techno", target)
    finally:
        page.deleteLater()


# ---------------------------------------------------------------------------
# Spalte 2: Export-Verlauf
# ---------------------------------------------------------------------------

def test_execute_records_the_tag_genre_next_to_the_folder(tmp_path, monkeypatch):
    src, lib, dump = tmp_path / "src", tmp_path / "lib", tmp_path / "dump"
    for d in (src, lib, dump):
        d.mkdir()
    hist = tmp_path / "appdata" / "export_history.jsonl"
    monkeypatch.setattr(eh, "EXPORT_HISTORY_FILE", hist)
    monkeypatch.setattr(eh, "sync_shared", lambda *a, **k: 0)
    _mp3(src / "A - One.mp3", genre="Techno Peak", artist="A", title="One")
    ex = _exporter(str(src), str(lib), str(dump))
    actions, _errors = ex.scan()
    ex.execute(actions, copy_to_dump=False)
    (line,) = hist.read_text(encoding="utf-8").splitlines()
    rec = json.loads(line)
    assert rec["v"] == eh.VERSION == 1, "Format bleibt v1: das neue Feld ist optional"
    assert (rec["genre"], rec["genre_tag"]) == ("Techno", "Techno Peak")
    (entry,) = eh.load(hist)
    assert (entry.genre, entry.genre_tag) == ("Techno", "Techno Peak")


def test_a_record_with_the_new_field_reads_like_before(tmp_path):
    """Geteilter Verlauf: der Leser liest Datensaetze per .get() und kennt
    keine Feldliste — ein Eintrag mit "genre_tag" (und ueberhaupt einem
    unbekannten Feld) ergibt fuer einen aelteren Stand denselben Eintrag wie
    ohne. Dieser Test war schon VOR der Aenderung gruen (bisheriger Leser)."""
    lib = tmp_path / "lib"
    dst = str(lib / "Techno" / "A - One.mp3")
    new = _record(dst, "Techno", genre_tag="Techno Peak")
    new["zukunft"] = {"egal": 1}
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [new])
    (entry,) = eh.load(hist)
    assert (entry.filename, entry.dst, entry.genre, entry.ext, entry.source) == (
        "A - One.mp3", dst, "Techno", ".mp3", "export")
    (row,) = eh.history_rows(str(lib), path=hist, shared_dir=None, check_exists=False)
    assert (row.filename, row.genre, row.dst) == ("A - One.mp3", "Techno", dst)


def test_history_row_shows_the_recorded_tag_genre(tmp_path):
    lib = tmp_path / "lib"
    dst = _mp3(lib / "Techno" / "A - One.mp3", genre="Techno")   # Tag inzwischen anders: egal
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [_record(dst, "Techno", genre_tag="Techno Peak")])
    row = _rows(lib, hist)["A - One.mp3"]
    assert (row.genre, row.shown_genre) == ("Techno", "Techno Peak")


def test_old_history_entry_reads_the_genre_tag_of_the_file(tmp_path):
    lib = tmp_path / "lib"
    dst = _mp3(lib / "Techno" / "A - One.mp3", genre="Techno Peak")
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [_record(dst, "Techno")])
    row = _rows(lib, hist)["A - One.mp3"]
    assert (row.genre, row.shown_genre) == ("Techno", "Techno Peak")


def test_old_history_entry_without_file_keeps_the_folder(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    (lib / "Techno").mkdir(parents=True)
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [_record(str(lib / "Techno" / "A - One.mp3"), "Techno")])
    reads = []
    monkeypatch.setattr(Exporter, "_read_tags", staticmethod(lambda p: reads.append(p) or (None,) * 4))
    row = _rows(lib, hist)["A - One.mp3"]
    assert (row.exists, row.shown_genre) == (False, "Techno")
    assert reads == []


def test_tag_that_leads_to_another_folder_keeps_the_folder(tmp_path):
    lib = tmp_path / "lib"
    dst = _mp3(lib / "Techno" / "A - One.mp3", genre="Hard Techno")   # von Hand verschoben
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [_record(dst, "Techno")])
    assert _rows(lib, hist)["A - One.mp3"].shown_genre == "Techno"


def test_unreadable_tag_keeps_the_folder(tmp_path):
    lib = tmp_path / "lib"
    dst = lib / "Techno" / "A - One.mp3"
    dst.parent.mkdir(parents=True)
    dst.write_bytes(b"kein mp3")
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [_record(str(dst), "Techno")])
    assert _rows(lib, hist)["A - One.mp3"].shown_genre == "Techno"


def test_no_file_is_touched_outside_a_collection_folder(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    hard = _mp3(lib / "Hardstyle" / "A - One.mp3", genre="Hardstyle")
    peak = _mp3(lib / "Techno" / "B - Two.mp3", genre="Techno Peak")
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [_record(hard, "Hardstyle"), _record(peak, "Techno")])
    reads = []
    original = Exporter._read_tags

    def counting(path):
        reads.append(os.path.basename(path))
        return original(path)

    monkeypatch.setattr(Exporter, "_read_tags", staticmethod(counting))
    rows = _rows(lib, hist)
    assert rows["A - One.mp3"].shown_genre == "Hardstyle"
    assert rows["B - Two.mp3"].shown_genre == "Techno Peak"
    assert reads == ["B - Two.mp3"], "nur die Datei im Sammelordner wird gelesen"
    # Ein zweites Laden liest die unveraenderte Datei nicht noch einmal.
    _rows(lib, hist)
    assert reads == ["B - Two.mp3"]
    # Geaendert (Groesse/Zeit): neu gelesen.
    _mp3(lib / "Techno" / "B - Two.mp3", genre="Techno Raw", title="laenger")
    assert _rows(lib, hist)["B - Two.mp3"].shown_genre == "Techno Raw"
    assert reads == ["B - Two.mp3", "B - Two.mp3"]


def test_without_existence_check_nothing_is_read(tmp_path, monkeypatch):
    lib = tmp_path / "lib"
    peak = _mp3(lib / "Techno" / "B - Two.mp3", genre="Techno Peak")
    hist = tmp_path / "h.jsonl"
    _write_history(hist, [_record(peak, "Techno")])
    reads = []
    monkeypatch.setattr(Exporter, "_read_tags", staticmethod(lambda p: reads.append(p) or (None,) * 4))
    row = _rows(lib, hist, check_exists=False)["B - Two.mp3"]
    assert (row.shown_genre, reads) == ("Techno", [])


def test_history_view_shows_sorts_and_finds_the_full_genre(app):
    from musicautomate.gui.widgets.export_history_view import ExportHistoryView
    view = ExportHistoryView()
    try:
        def row(name, genre, tag, minutes):
            path = os.path.join("/lib", genre, name)
            return eh.HistoryRow(ts=f"2026-12-01T10:{minutes:02d}:00", filename=name, genre=genre, dst=path,
                                 path=path, host="PC", overwritten=False, source="export", exists=True,
                                 genre_tag=tag)
        view.set_rows([row("A - One.mp3", "Techno", "Techno Peak", 1),
                       row("B - Two.mp3", "Hardstyle", "", 2)])
        table = view.table
        col = view.COL_GENRE
        cells = {table.item(r, view.COL_FILE).text(): table.item(r, col).text() for r in range(table.rowCount())}
        assert cells == {"A - One.mp3": "Techno Peak", "B - Two.mp3": "Hardstyle"}
        view.search_field.setText("peak")
        shown = [table.item(r, view.COL_FILE).text() for r in range(table.rowCount()) if not table.isRowHidden(r)]
        assert shown == ["A - One.mp3"]
    finally:
        view.deleteLater()


# ---------------------------------------------------------------------------
# Spalte 3: Auto-Cue-Tabelle
# ---------------------------------------------------------------------------

def test_export_row_carries_the_tag_genre_into_the_autocue_row(tmp_path):
    lib = str(tmp_path / "Library")
    path = os.path.join(lib, "Techno", "A - One.mp3")
    entry = eh.ExportEntry(ts="2026-12-01T10:00:00", filename="A - One.mp3", dst=path, genre="Techno",
                           ext=".mp3", overwritten=False, source="export", genre_tag="Techno Peak")
    assert rows_mod.export_row(entry)["genre_tag"] == "Techno Peak"
    (row,) = rows_mod.build_rows([entry], [], lib)
    assert (row.genre, row.genre_tag) == ("Techno", "Techno Peak")
    assert rows_mod.display_genre(row) == "Techno Peak"


def test_pending_entries_keep_the_recorded_tag_genre(tmp_path):
    lib = tmp_path / "lib"
    dst = _mp3(lib / "Techno" / "A - One.mp3", genre="Techno Peak")
    hist = tmp_path / "h.jsonl"
    from datetime import datetime
    _write_history(hist, [_record(dst, "Techno", genre_tag="Techno Peak",
                                  ts=datetime.now().isoformat(timespec="seconds"))])
    mp3, _other = eh.pending_entries(str(lib), path=hist, backfill=False)
    assert [(e.genre, e.genre_tag) for e in mp3] == [("Techno", "Techno Peak")]


def test_display_genre_takes_the_file_tag_only_in_a_collection_folder(tmp_path):
    lib = str(tmp_path / "Library")
    techno = os.path.join(lib, "Techno", "A - One.mp3")
    hard = os.path.join(lib, "Hardstyle", "B - Two.mp3")
    rows = {r.path: r for r in rows_mod.build_rows([], [{"path": techno}, {"path": hard}], lib)}
    ledger = rows[os.path.normpath(techno)]
    assert ledger.source == rows_mod.SOURCE_LEDGER and ledger.genre == "Techno"
    assert rows_mod.display_genre(ledger) == "Techno"
    assert rows_mod.display_genre(ledger, "Techno Peak") == "Techno Peak"
    assert rows_mod.display_genre(ledger, "Hard Techno") == "Techno", "Tag passt nicht zum Ordner"
    other = rows[os.path.normpath(hard)]
    assert rows_mod.display_genre(other, "Hardstyle Raw") == "Hardstyle", "kein Sammelordner"


def test_excluded_note_keeps_naming_the_folder(tmp_path):
    lib = str(tmp_path / "Library")
    path = os.path.join(lib, "Techno", "A - One.mp3")
    exports = [{"path": path, "exported_at": "2026-12-01T10:00:00", "genre": "Techno",
                "genre_tag": "Techno Peak", "ext": ".mp3"}]
    (row,) = rows_mod.build_rows(exports, [{"path": path, "state": rows_mod.STATE_EXCLUDED, "message": ""}], lib)
    assert rows_mod.note_text(row) == "Ordner „Techno“ wird nicht bearbeitet"


def test_read_serato_returns_the_genre_tag(tmp_path):
    path = _mp3(tmp_path / "A - One.mp3", genre="Techno Peak")
    assert serato_tags.read_serato(path).genre == "Techno Peak"
    bare = _mp3(tmp_path / "B - Two.mp3")
    assert serato_tags.read_serato(bare).genre is None


def test_the_waveform_reader_hands_on_the_genre(tmp_path):
    info = serato_tags.SeratoInfo(length_s=1.0, overview=None, cues=(), problems=(), genre="Psy-Trance")
    assert wf._wave_from_info(info).genre == "Psy-Trance"


def _autocue_page(app, rows, cache=None):
    from musicautomate.gui.pages.autocue_page import AutoCuePage
    from tests.test_autocue_waveform_column import WaveService
    from tests.test_autocue_page import snap
    page = AutoCuePage()
    service = WaveService(snap(), rows)
    service.cache.update(cache or {})
    page.attach_autocue(service)
    return page, service


def _genre_cell(page, path):
    r = page._table.row_for_key(rows_mod.row_key(path))
    return page._table.item(r, page.COL_GENRE).text()


def test_autocue_column_shows_the_export_tag_genre(app, tmp_path):
    from tests.test_autocue_page import _dispose
    lib = str(tmp_path / "Library")
    path = os.path.join(lib, "Techno", "A - One.mp3")
    rows = rows_mod.build_rows([{"path": path, "exported_at": "2026-12-01T10:00:00", "genre": "Techno",
                                 "genre_tag": "Techno Peak", "ext": ".mp3"}], [], lib)
    page, _service = _autocue_page(app, rows)
    try:
        assert _genre_cell(page, path) == "Techno Peak"
    finally:
        _dispose(page)


def test_autocue_ledger_row_takes_the_genre_from_the_waveform_read(app, tmp_path):
    from tests.test_autocue_page import _dispose
    lib = str(tmp_path / "Library")
    peak = os.path.join(lib, "Techno", "A - One.mp3")
    moved = os.path.join(lib, "Techno", "B - Two.mp3")
    hard = os.path.join(lib, "Hardstyle", "C - Three.mp3")
    cached = os.path.join(lib, "Trance", "D - Four.mp3")
    rows = rows_mod.build_rows([], [{"path": p, "exists": True} for p in (peak, moved, hard, cached)], lib)

    def data(genre):
        return wf.WaveData(wf.STATUS_NO_WAVEFORM, None, (), 100.0, (), genre)

    page, service = _autocue_page(app, rows, {rows_mod.row_key(os.path.normpath(cached)): data("Psy-Trance")})
    try:
        # Ohne gelesene Datei: der Ordner (auch, wenn die Spalte ausgeblendet ist).
        assert [_genre_cell(page, p) for p in (peak, moved, hard)] == ["Techno", "Techno", "Hardstyle"]
        # Schon gelesen (Cache des Dienstes, z. B. nach dem Sprachwechsel): sofort.
        assert _genre_cell(page, cached) == "Psy-Trance"
        service.waveform_ready.emit(rows_mod.row_key(os.path.normpath(peak)), data("Techno Peak"))
        service.waveform_ready.emit(rows_mod.row_key(os.path.normpath(moved)), data("Hard Techno"))
        service.waveform_ready.emit(rows_mod.row_key(os.path.normpath(hard)), data("Hardstyle Raw"))
        assert _genre_cell(page, peak) == "Techno Peak"
        assert _genre_cell(page, moved) == "Techno", "Tag fuehrt in einen anderen Ordner"
        assert _genre_cell(page, hard) == "Hardstyle", "kein Sammelordner"
        r = page._table.row_for_key(rows_mod.row_key(os.path.normpath(peak)))
        from musicautomate.gui.widgets.auto_row_table import SORT_KEY_ROLE
        assert page._table.item(r, page.COL_GENRE).data(SORT_KEY_ROLE) == "techno peak"
    finally:
        _dispose(page)
