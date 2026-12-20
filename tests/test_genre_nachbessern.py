"""Volles Genre: Nachtrag vom 04.12.2026.

Anlass: Die Genre-Anzeige (Techno Peak statt
Techno, tests/test_genre_full_display.py) hatte fuenf Schwaechen:

M1 Der Merker der gelesenen Genre-Tags leerte sich ab 5000 Eintraegen bei
   jedem Laden ganz (clear() beim Erreichen der Grenze) — history_rows liest
   immer in derselben Reihenfolge, also las jeder Aufruf ALLES neu.
M2 Der Verlauf erschien erst, wenn alle Tags gelesen waren ("Lade Verlauf..."
   bis zu Minuten auf einem Netzlaufwerk).
M3 _genre_tag rief vor dem Blick in den Merker os.stat je Zeile auf — gegen
   die Zusage "EIN Ordner-Listing je Genre-Ordner, nie ein Aufruf je Zeile".
M4 Die Auto-Cue-Tabelle sortiert von Hand (AutoRowTable): ein nachgereichtes
   Genre stand nach dem Ersetzen der Zelle an der falschen Stelle.
M5 Ledger-Zeilen der Auto-Cue-Tabelle bekamen das volle Genre nur bei
   sichtbarer Waveform-Spalte (der Tag kam nur aus dem Waveform-Lesen).

Absicht:
* Merker: am laengsten unbenutzte Eintraege einzeln verdraengen, Grenze fuer
  eine grosse Library; Groesse/Aenderungszeit aus dem Ordner-Listing.
* Verlauf in zwei Schritten aus demselben Worker: Zeilen sofort (Ordner bzw.
  schon gemerkter Tag), dann die gelesenen Genres; die Ansicht tauscht nur
  die Genre-Zellen (Auswahl, Sortierung, Suche bleiben richtig); ein
  ueberholtes Laden schreibt nichts mehr.
* Auto-Cue: nach Genre sortiert -> gebuendelt neu sortieren; ohne sichtbare
  Waveform-Spalte liest derselbe Hintergrund-Leser nur den Genre-Tag (keine
  Waveform), nur fuer Zeilen in Sammelordnern ohne aufgezeichneten Tag.

Lauf: python -m pytest tests/test_genre_nachbessern.py -q
"""

import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading
import time
from pathlib import Path
from unittest import mock

import mutagen.id3
import pytest
from PySide6.QtCore import QCoreApplication, Signal
from PySide6.QtWidgets import QApplication

from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import export_history as eh
from musicautomate.core import i18n
from musicautomate.core.exporter import Exporter
from musicautomate.gui.widgets import autocue_waveforms as wf

_MPEG_FRAME = b"\xff\xfb\x90\x00" + b"\x00" * 413


def _mp3(path, genre=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_MPEG_FRAME * 4)
    tags = mutagen.id3.ID3()
    if genre is not None:
        tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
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


@pytest.fixture(autouse=True)
def _clean_table_config():
    """Ausgeblendete Spalten nicht in andere Tests tragen: zwei Tests hier
    blenden die Waveform-Spalte aus, und das steht danach in der Config. Lief
    test_export_history_view.py hinter dieser Datei, sah sein Test der
    ausgeblendeten Host-Spalte den liegengebliebenen Eintrag."""
    yield
    from musicautomate.core.config import Config
    from musicautomate.gui.widgets.auto_row_table import HIDDEN_COLUMNS_KEY
    cfg = Config()
    cfg.set(HIDDEN_COLUMNS_KEY, {})
    cfg.save()


def _record(dst, genre, ts):
    return {"v": 1, "ts": ts, "host": eh.current_host(), "filename": os.path.basename(dst),
            "src": None, "dst": dst, "genre": genre, "ext": os.path.splitext(dst)[1].lower(),
            "overwritten": False, "size": None, "mtime_ns": None, "source": "export"}


def _library(tmp_path, n, genre="Techno Peak"):
    lib = tmp_path / "lib"
    hist = tmp_path / "h.jsonl"
    records = []
    for i in range(n):
        dst = _mp3(lib / "Techno" / f"Artist {i} - Title {i}.mp3", genre)
        records.append(_record(dst, "Techno", f"2026-11-01T10:{i // 60:02d}:{i % 60:02d}"))
    hist.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return lib, hist


@pytest.fixture
def count_reads(monkeypatch):
    reads = []
    original = Exporter._read_tags

    def counting(path):
        reads.append(os.path.basename(path))
        return original(path)

    monkeypatch.setattr(Exporter, "_read_tags", staticmethod(counting))
    return reads


# ---------------------------------------------------------------------------
# M1: Merker-Grenze
# ---------------------------------------------------------------------------

def test_m1_over_the_limit_a_second_call_rereads_only_the_displaced_part(tmp_path, monkeypatch, count_reads):
    monkeypatch.setattr(eh, "_GENRE_TAG_CACHE_MAX", 5)
    lib, hist = _library(tmp_path, 8)
    rows = eh.history_rows(str(lib), path=hist, shared_dir=None)
    assert {r.shown_genre for r in rows} == {"Techno Peak"}
    assert len(count_reads) == 8
    for _call in (2, 3):
        count_reads.clear()
        rows = eh.history_rows(str(lib), path=hist, shared_dir=None)
        assert {r.shown_genre for r in rows} == {"Techno Peak"}
        assert 0 < len(count_reads) <= 3, f"nur der verdraengte Teil, nicht alles: {len(count_reads)}"
    assert len(eh._GENRE_TAG_CACHE) <= 5


def test_m1_the_limit_fits_a_large_library():
    assert eh._GENRE_TAG_CACHE_MAX >= 50000


# ---------------------------------------------------------------------------
# M3: kein Zugriff je Zeile bei warmem Merker
# ---------------------------------------------------------------------------

def test_m3_warm_cache_needs_no_access_per_row(tmp_path, monkeypatch, count_reads):
    lib, hist = _library(tmp_path, 30)
    eh.history_rows(str(lib), path=hist, shared_dir=None)
    assert len(count_reads) == 30
    count_reads.clear()
    stats = []
    real_stat = os.stat
    lib_s = str(lib)

    def counting_stat(p, *a, **k):
        if str(p).startswith(lib_s):
            stats.append(str(p))
        return real_stat(p, *a, **k)

    monkeypatch.setattr(os, "stat", counting_stat)
    rows = eh.history_rows(str(lib), path=hist, shared_dir=None)
    assert {r.shown_genre for r in rows} == {"Techno Peak"}
    assert count_reads == []
    # Vergleichsstand: 1 (isdir der Library) — nie einer je Zeile.
    assert len(stats) <= 1, stats


def test_m3_a_changed_file_is_still_read_again(tmp_path, count_reads):
    lib, hist = _library(tmp_path, 2)
    eh.history_rows(str(lib), path=hist, shared_dir=None)
    path = lib / "Techno" / "Artist 0 - Title 0.mp3"
    _mp3(path, "Techno Raw")
    os.utime(path, ns=(time.time_ns(), time.time_ns() + 10**9))
    count_reads.clear()
    rows = {r.filename: r for r in eh.history_rows(str(lib), path=hist, shared_dir=None)}
    assert rows["Artist 0 - Title 0.mp3"].shown_genre == "Techno Raw"
    assert count_reads == ["Artist 0 - Title 0.mp3"]


# ---------------------------------------------------------------------------
# M2: Zeilen zuerst, Genres danach (Kern)
# ---------------------------------------------------------------------------

def test_m2_rows_come_before_any_tag_is_read(tmp_path, count_reads):
    lib, hist = _library(tmp_path, 4)
    early = []
    rows = eh.history_rows(str(lib), path=hist, shared_dir=None,
                           on_rows=lambda r: early.append((list(r), len(count_reads))))
    (first, reads_then), = early
    assert reads_then == 0, "die Zeilen kommen, BEVOR ein Tag gelesen wird"
    assert [r.shown_genre for r in first] == ["Techno"] * 4
    assert [r.shown_genre for r in rows] == ["Techno Peak"] * 4
    assert [r.filename for r in rows] == [r.filename for r in first]
    # Warm: nichts zu lesen, also kein Zwischenstand — die Zeilen sind fertig.
    early.clear()
    again = eh.history_rows(str(lib), path=hist, shared_dir=None, on_rows=lambda r: early.append(r))
    assert early == [] and [r.shown_genre for r in again] == ["Techno Peak"] * 4


def test_m2_partly_warm_shows_the_known_genres_right_away(tmp_path, count_reads):
    lib, hist = _library(tmp_path, 3)
    eh.history_rows(str(lib), path=hist, shared_dir=None)
    _mp3(lib / "Techno" / "Neu - Track.mp3", "Techno Raw")
    with open(hist, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(_record(str(lib / "Techno" / "Neu - Track.mp3"), "Techno",
                                    "2026-11-02T10:00:00")) + "\n")
    early = []
    eh.history_rows(str(lib), path=hist, shared_dir=None, on_rows=lambda r: early.append(list(r)))
    (first,) = early
    assert {r.filename: r.shown_genre for r in first} == {
        "Neu - Track.mp3": "Techno", "Artist 0 - Title 0.mp3": "Techno Peak",
        "Artist 1 - Title 1.mp3": "Techno Peak", "Artist 2 - Title 2.mp3": "Techno Peak"}


def test_m2_cancel_while_reading_keeps_the_folder(tmp_path, count_reads):
    lib, hist = _library(tmp_path, 4)
    flag = {"stop": False}
    rows = eh.history_rows(str(lib), path=hist, shared_dir=None, cancel=lambda: flag["stop"],
                           on_rows=lambda r: flag.update(stop=True))
    assert count_reads == []
    assert [r.shown_genre for r in rows] == ["Techno"] * 4


def test_m2_load_history_passes_the_early_rows_on(tmp_path, count_reads):
    lib, hist = _library(tmp_path, 2)
    early = []
    rows = eh.load_history(str(lib), path=hist, shared_dir=None, backfill=False, sync=False,
                           on_rows=lambda r: early.append(list(r)))
    assert [r.shown_genre for r in early[0]] == ["Techno", "Techno"]
    assert [r.shown_genre for r in rows] == ["Techno Peak", "Techno Peak"]


# ---------------------------------------------------------------------------
# M2: die Ansicht tauscht nur die Genre-Zellen
# ---------------------------------------------------------------------------

def _hrow(name, genre, tag="", minutes=0, lib="/lib"):
    path = os.path.join(lib, genre, name)
    return eh.HistoryRow(ts=f"2026-12-01T10:{minutes:02d}:00", filename=name, genre=genre, dst=path, path=path,
                         host="PC", overwritten=False, source="export", exists=True, genre_tag=tag)


def _visible(table, col):
    return [table.item(r, col).text() for r in range(table.rowCount()) if not table.isRowHidden(r)]


def test_m2_view_swaps_only_the_genres_and_keeps_sort_search_selection(app):
    from musicautomate.gui.widgets.export_history_view import ExportHistoryView
    view = ExportHistoryView()
    try:
        early = [_hrow("A - One.mp3", "Techno", minutes=3), _hrow("B - Two.mp3", "Hardstyle", minutes=2),
                 _hrow("C - Three.mp3", "Techno", minutes=1)]
        late = [_hrow("A - One.mp3", "Techno", "Techno Raw", 3), early[1],
                _hrow("C - Three.mp3", "Techno", "Techno Peak", 1)]
        view.set_rows(early)
        table = view.table
        table.horizontalHeader().sectionClicked.emit(view.COL_GENRE)      # Genre aufsteigend
        assert _visible(table, view.COL_FILE)[0] == "B - Two.mp3"
        table.selectRow([table.item(r, view.COL_FILE).text() for r in range(3)].index("B - Two.mp3"))
        view.search_field.setText("e")                                     # alle drei
        assert view.update_genres(late) is True
        assert _visible(table, view.COL_FILE) == ["B - Two.mp3", "C - Three.mp3", "A - One.mp3"]
        assert _visible(table, view.COL_GENRE) == ["Hardstyle", "Techno Peak", "Techno Raw"]
        selected = [view._rows[k].filename for k in table.selected_row_keys()]
        assert selected == ["B - Two.mp3"], "die Auswahl bleibt"
        view.search_field.setText("raw")
        assert _visible(table, view.COL_FILE) == ["A - One.mp3"], "die Suche kennt das neue Genre"
        view.search_field.setText("")
        view.search_field.setText("peak")
        assert _visible(table, view.COL_FILE) == ["C - Three.mp3"]
    finally:
        view.deleteLater()


def test_m2_view_rebuilds_when_the_rows_are_not_the_same(app):
    from musicautomate.gui.widgets.export_history_view import ExportHistoryView
    view = ExportHistoryView()
    try:
        view.set_rows([_hrow("A - One.mp3", "Techno")])
        view.update_genres([_hrow("X - Other.mp3", "Techno", "Techno Peak")])
        assert _visible(view.table, view.COL_FILE) == ["X - Other.mp3"]
        assert _visible(view.table, view.COL_GENRE) == ["Techno Peak"]
    finally:
        view.deleteLater()


# ---------------------------------------------------------------------------
# M2: die Seite (echter Worker)
# ---------------------------------------------------------------------------

@pytest.fixture
def export_page(app, tmp_path):
    from musicautomate.gui.pages import export_page as ep
    lib = tmp_path / "Library"
    (lib / "Techno").mkdir(parents=True)
    cfg = {"library_dir": str(lib), "export_copy_to_dump": False}
    patcher = mock.patch.object(ep, "Config", return_value=cfg)
    patcher.start()
    page = ep.ExportPage()
    page._start_discovery = lambda: None
    page._dirty = False
    page.show()
    app.processEvents()
    yield ep, page
    page.stop_workers()
    worker = page._history_worker
    if worker is not None:
        worker.wait(3000)
    page.close()
    page.deleteLater()
    app.processEvents()
    patcher.stop()


def _wait(app, cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def test_m2_page_shows_rows_before_the_genres_and_then_swaps_them(app, export_page):
    ep, page = export_page
    gate = threading.Event()
    early = [_hrow("A - One.mp3", "Techno", minutes=2), _hrow("B - Two.mp3", "Hardstyle", minutes=1)]
    late = [_hrow("A - One.mp3", "Techno", "Techno Peak", 2), early[1]]

    def fake_load(library_dir, on_rows=None, cancel=None, **kw):
        if on_rows is not None:
            on_rows(list(early))
        gate.wait(5)
        return list(late)

    view = page._history_view
    with mock.patch.object(ep.export_history, "load_history", fake_load):
        page._btn_historyBtn.click()
        try:
            assert _wait(app, lambda: _visible(view.table, view.COL_FILE) == ["A - One.mp3", "B - Two.mp3"]), \
                "die Zeilen stehen da, bevor die Genres gelesen sind"
            assert _visible(view.table, view.COL_GENRE) == ["Techno", "Hardstyle"]
            assert view.info_text() != i18n.t("Lade Verlauf...")
            view.table.selectRow(1)
        finally:
            gate.set()
        assert _wait(app, lambda: _visible(view.table, view.COL_GENRE) == ["Techno Peak", "Hardstyle"])
        assert [view._rows[k].filename for k in view.table.selected_row_keys()] == ["B - Two.mp3"]
        assert _wait(app, lambda: not page._history_worker.isRunning())


def test_m2_a_reload_while_genres_are_read_writes_no_stale_genres(app, export_page):
    ep, page = export_page
    calls = []
    cancelled = threading.Event()

    def fake_load(library_dir, on_rows=None, cancel=None, **kw):
        calls.append(1)
        if len(calls) == 1:
            on_rows([_hrow("A - One.mp3", "Techno")])
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if cancel():
                    cancelled.set()
                    break
                time.sleep(0.01)
            return [_hrow("A - One.mp3", "Techno", "Veraltet Peak")]
        on_rows([_hrow("A - One.mp3", "Techno")])
        return [_hrow("A - One.mp3", "Techno", "Techno Raw")]

    view = page._history_view
    seen = []
    with mock.patch.object(ep.export_history, "load_history", fake_load):
        page._btn_historyBtn.click()
        assert _wait(app, lambda: _visible(view.table, view.COL_FILE) == ["A - One.mp3"])
        page._btn_reloadBtn.click()                     # waehrend die Genres gelesen werden
        assert cancelled.wait(3), "das ueberholte Laden hoert mit dem Lesen auf"

        def done():
            seen.extend(_visible(view.table, view.COL_GENRE))
            return _visible(view.table, view.COL_GENRE) == ["Techno Raw"]

        assert _wait(app, done)
    assert "Veraltet Peak" not in seen
    assert len(calls) == 2


def test_m2_stale_genres_of_an_old_load_are_dropped(app, export_page):
    ep, page = export_page
    view = page._history_view
    page._history_seq += 1
    seq = page._history_seq
    page._on_history_rows({"payload": {"seq": seq, "rows": [_hrow("A - One.mp3", "Techno")]}})
    page._history_seq += 1                                   # inzwischen neu geladen
    page._on_history_loaded({"payload": {"seq": seq, "rows": [_hrow("A - One.mp3", "Techno", "Alt Peak")],
                                         "notes": [], "errors": []}})
    assert _visible(view.table, view.COL_GENRE) == ["Techno"]


# ---------------------------------------------------------------------------
# M4: Auto-Cue-Tabelle nach Genre sortiert
# ---------------------------------------------------------------------------

def _autocue(app, rows, service_cls=None):
    from musicautomate.gui.pages.autocue_page import AutoCuePage
    from tests.test_autocue_waveform_column import WaveService
    from tests.test_autocue_page import snap
    page = AutoCuePage()
    service = (service_cls or WaveService)(snap(), rows)
    page.attach_autocue(service)
    return page, service


def _genres(page):
    t = page._table
    return [t.item(r, page.COL_GENRE).text() for r in range(t.rowCount())]


def _data(genre):
    return wf.WaveData(wf.STATUS_NO_WAVEFORM, None, (), 100.0, (), genre)


def test_m4_sorted_by_genre_the_late_genre_is_sorted_in_once(app):
    from tests.test_autocue_page import _dispose
    lib = "/lib"
    a = os.path.join(lib, "Techno", "A - One.mp3")
    c = os.path.join(lib, "Techno", "C - Three.mp3")
    b = os.path.join(lib, "Techno Q", "B - Two.mp3")
    rows = rows_mod.build_rows([], [{"path": p, "exists": True} for p in (a, b, c)], lib)
    page, service = _autocue(app, rows)
    try:
        t = page._table
        t.horizontalHeader().sectionClicked.emit(page.COL_GENRE)        # aufsteigend
        assert _genres(page) == ["Techno", "Techno", "Techno Q"]
        t.selectRow(_genres(page).index("Techno Q"))
        sorts = []
        original = t._apply_sort
        t._apply_sort = lambda: (sorts.append(1), original())[1]
        service.waveform_ready.emit(rows_mod.row_key(os.path.normpath(a)), _data("Techno Raw"))
        service.waveform_ready.emit(rows_mod.row_key(os.path.normpath(c)), _data("Techno Raw"))
        assert _wait(app, lambda: _genres(page) == ["Techno Q", "Techno Raw", "Techno Raw"], 2.0)
        assert len(sorts) == 1, "gebuendelt, nicht je Zeile"
        assert t.selected_row_keys() == [rows_mod.row_key(os.path.normpath(b))], "die Auswahl bleibt"
    finally:
        _dispose(page)


def test_m4_not_sorted_by_genre_nothing_is_resorted(app):
    from tests.test_autocue_page import _dispose
    lib = "/lib"
    a = os.path.join(lib, "Techno", "A - One.mp3")
    rows = rows_mod.build_rows([], [{"path": a, "exists": True}], lib)
    page, service = _autocue(app, rows)
    try:
        t = page._table
        sorts = []
        original = t._apply_sort
        t._apply_sort = lambda: (sorts.append(1), original())[1]
        service.waveform_ready.emit(rows_mod.row_key(os.path.normpath(a)), _data("Techno Raw"))
        _wait(app, lambda: False, 0.3)
        assert _genres(page) == ["Techno Raw"] and sorts == []
    finally:
        _dispose(page)


# ---------------------------------------------------------------------------
# M5: Genre ohne sichtbare Waveform-Spalte
# ---------------------------------------------------------------------------

def test_m5_loader_reads_only_the_genre_without_a_waveform(app, tmp_path, count_reads):
    path = _mp3(tmp_path / "lib" / "Techno" / "A - One.mp3", "Techno Peak")
    serato = []
    loader = wf.WaveformLoader(read=lambda p: serato.append(p))
    got = []
    loader.genre_ready.connect(lambda k, g: got.append((k, g)))
    waves = []
    loader.ready.connect(lambda k, d: waves.append(k))
    try:
        loader.request([], genres=[("k", path)])
        assert _wait(app, lambda: got and loader.is_idle())
        assert got == [("k", "Techno Peak")] and serato == [] and waves == []
        assert count_reads == ["A - One.mp3"]
        loader.request([], genres=[("k", path)])
        assert _wait(app, lambda: len(got) == 2 and loader.is_idle())
        assert count_reads == ["A - One.mp3"], "gemerkt (derselbe Merker wie der Verlauf)"
    finally:
        loader.stop()


def test_m5_service_asks_for_genres_of_collection_rows_only(harness, monkeypatch, tmp_path):
    from tests.test_autocue_service import status_doc, wait_until, _ready_history
    from tests.test_autocue_waveform_column import FakeLoader

    class GenreLoader(FakeLoader):
        genre_ready = Signal(str, object)

        def __init__(self):
            super().__init__()
            self.genre_requests = []

        def request(self, items, genres=()):
            self.requests.append(list(items))
            self.genre_requests.append(list(genres))

    paths, hist = _ready_history(tmp_path, 2)        # Ordner "Techno", ohne aufgezeichneten Tag
    h = harness(history_entries=hist)
    loader = GenreLoader()
    h.service._waveforms = loader
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert loader.requests == [], "ohne Wunsch der Seite nichts"
    h.service.request_genres()
    assert loader.requests[-1] == [], "keine Waveform"
    assert sorted(k for k, _p in loader.genre_requests[-1]) == sorted(r.key for r in h.service.rows())
    got = []
    h.service.genre_ready.connect(lambda k, g: got.append((k, g)))
    loader.genre_ready.emit("k", "Techno Peak")
    assert got == [("k", "Techno Peak")]


def test_m5_page_without_wave_column_asks_for_genres_and_shows_them(app):
    from tests.test_autocue_page import _dispose
    from tests.test_autocue_waveform_column import WaveService

    class GenreService(WaveService):
        genre_ready = Signal(str, object)

        def request_genres(self, first_keys=()):
            self.calls.append(("request_genres", list(first_keys)))

    lib = "/lib"
    a = os.path.join(lib, "Techno", "A - One.mp3")
    h = os.path.join(lib, "Hardstyle", "B - Two.mp3")
    rows = rows_mod.build_rows([], [{"path": p, "exists": True} for p in (a, h)], lib)
    page, service = _autocue(app, rows, GenreService)
    try:
        page._table.set_column_user_visible(page.COL_WAVE, False)
        asked = [c for c in service.calls if isinstance(c, tuple) and c[0] == "request_genres"]
        assert asked, service.calls
        assert service.calls.index("stop_waveforms") < service.calls.index(asked[-1])
        service.genre_ready.emit(rows_mod.row_key(os.path.normpath(a)), "Techno Peak")
        service.genre_ready.emit(rows_mod.row_key(os.path.normpath(h)), "Hardstyle Raw")
        cells = dict(zip([page._table.item(r, page.COL_TRACK).text() for r in range(2)], _genres(page)))
        assert cells == {"A - One": "Techno Peak", "B - Two": "Hardstyle"}
    finally:
        _dispose(page)
        QCoreApplication.processEvents()



# ---------------------------------------------------------------------------
# Zweiter Nachtrag 04.12.2026
# ---------------------------------------------------------------------------
#
# Anlass: vier kleine Schwaechen:
# G1 Ohne sichtbare Waveform-Spalte meldet der Dienst nach JEDEM Status alle
#    Sammelordner-Zeilen erneut (genre_ready); _on_genre suchte vor dem
#    Vergleich die Ansichts-Zeile (row_for_key, linear) — O(n^2) im GUI-Thread
#    (gemessen 1,5 s fuer 2000 unveraenderte Genres).
# G2 Beim Verlassen des Verlaufs (zurueck zur Export-Tabelle, Modulwechsel)
#    las der Worker die fehlenden Tags weiter (Netzlast fuer eine verborgene
#    Ansicht).
# G3 Der erste Aufruf zeigte die Zeilen spaeter als im Vergleichsstand: das
#    Tag-Lesen startete sofort nach dem Zwischenstand und stritt mit dem
#    GUI-Thread, der die Tabelle baut, um den GIL.
# G4 Testluecken: Scroll-Position beim Nachreichen, stop_workers waehrend des
#    Nachreichens, Seite mit echten Tags statt nachgebautem load_history.
# Absicht: unveraenderte Genres kosten keine Suche; Verlassen bricht das
# Nachreichen ab (ein spaeterer Blick liest neu und nutzt den Merker); der
# Worker liest erst, wenn die Seite die Zeilen gezeigt hat.

def _genre_service():
    from tests.test_autocue_waveform_column import WaveService

    class GenreService(WaveService):
        genre_ready = Signal(str, object)

        def request_genres(self, first_keys=()):
            self.calls.append(("request_genres", list(first_keys)))

    return GenreService


def test_g1_unchanged_genres_cost_no_row_lookup(app):
    from tests.test_autocue_page import _dispose
    lib = "/lib"
    a = os.path.join(lib, "Techno", "A - One.mp3")
    h = os.path.join(lib, "Hardstyle", "B - Two.mp3")
    rows = rows_mod.build_rows([], [{"path": p, "exists": True} for p in (a, h)], lib)
    page, service = _autocue(app, rows, _genre_service())
    key_a = rows_mod.row_key(os.path.normpath(a))
    key_h = rows_mod.row_key(os.path.normpath(h))
    try:
        page._table.set_column_user_visible(page.COL_WAVE, False)
        service.genre_ready.emit(key_a, "Techno Peak")
        lookups = []
        original = page._table.row_for_key
        page._table.row_for_key = lambda k: (lookups.append(k), original(k))[1]
        # Der Dienst meldet nach dem naechsten Status dasselbe noch einmal.
        service.genre_ready.emit(key_a, "Techno Peak")
        service.genre_ready.emit(key_h, None)            # kein Tag: nichts Neues
        service.genre_ready.emit(key_h, "")
        assert lookups == [], "unveraendert: keine Suche nach der Zeile"
        service.genre_ready.emit(key_a, "Techno Raw")    # geaendert: die Zelle folgt
        assert lookups == [key_a]
        cells = dict(zip([page._table.item(r, page.COL_TRACK).text() for r in range(2)], _genres(page)))
        assert cells == {"A - One": "Techno Raw", "B - Two": "Hardstyle"}
    finally:
        _dispose(page)
        QCoreApplication.processEvents()


@pytest.fixture
def real_history_page(app, tmp_path, monkeypatch):
    """Export-Seite mit echtem load_history ueber echte Dateien mit Tags;
    jedes Tag-Lesen dauert 10 ms (Netzlaufwerk im Kleinen)."""
    from musicautomate.gui.pages import export_page as ep
    lib, hist = _library(tmp_path, 300)
    events = []
    original = Exporter._read_tags

    def slow(path):
        events.append(os.path.basename(path))
        time.sleep(0.01)
        return original(path)

    monkeypatch.setattr(Exporter, "_read_tags", staticmethod(slow))
    real_load = eh.load_history

    def load(library_dir, **kw):
        kw.update(path=hist, shared_dir=None, backfill=False, sync=False)
        return real_load(library_dir, **kw)

    cfg = {"library_dir": str(lib), "export_copy_to_dump": False}
    with mock.patch.object(ep, "Config", return_value=cfg), \
            mock.patch.object(ep.export_history, "load_history", load):
        page = ep.ExportPage()
        page._start_discovery = lambda: None
        page._dirty = False
        page.resize(1000, 500)
        page.show()
        app.processEvents()
        try:
            yield page, events
        finally:
            page.stop_workers()
            worker = page._history_worker
            if worker is not None:
                worker.wait(5000)
            page.close()
            page.deleteLater()
            app.processEvents()


def _reads(events):
    return [e for e in events if e.endswith(".mp3")]


def _start_filling(app, page, events):
    view = page._history_view
    page._btn_historyBtn.click()
    assert _wait(app, lambda: view.table.rowCount() == 300 and len(_reads(events)) >= 5, 5.0)
    assert page._history_filling == page._history_seq, "die Genres werden noch nachgereicht"
    return page._history_worker


def _all_genres_arrive(app, page):
    view = page._history_view
    return _wait(app, lambda: (page._history_worker is not None and not page._history_worker.isRunning()
                               and view.table.rowCount() == 300
                               and set(_visible(view.table, view.COL_GENRE)) == {"Techno Peak"}), 15.0)


def test_g2_leaving_the_history_stops_reading_tags(app, real_history_page):
    page, events = real_history_page
    worker = _start_filling(app, page, events)
    page._btn_historyBtn.click()                         # zurueck zur Export-Tabelle
    assert not page.history_visible()
    assert _wait(app, lambda: not worker.isRunning(), 1.0), "das Nachreichen hoert auf"
    n = len(_reads(events))
    time.sleep(0.2)
    app.processEvents()
    assert len(_reads(events)) == n < 300
    # Ein spaeterer Blick liest den Rest; Gelesenes kommt aus dem Merker.
    page._btn_historyBtn.click()
    assert _all_genres_arrive(app, page)
    assert sorted(_reads(events)) == sorted(set(_reads(events))), "nichts doppelt gelesen"
    assert len(_reads(events)) == 300


def test_g2_switching_the_module_stops_reading_tags(app, real_history_page):
    page, events = real_history_page
    worker = _start_filling(app, page, events)
    page.hide()                                          # anderes Modul
    assert _wait(app, lambda: not worker.isRunning(), 1.0), "das Nachreichen hoert auf"
    n = len(_reads(events))
    time.sleep(0.2)
    app.processEvents()
    assert len(_reads(events)) == n < 300
    page.show()                                          # zurueck: liest neu
    assert _all_genres_arrive(app, page)
    assert len(_reads(events)) == 300


def test_g3_the_worker_reads_tags_only_after_the_rows_are_shown(app, real_history_page, monkeypatch):
    page, events = real_history_page
    view = page._history_view
    original = view.set_rows

    def set_rows(rows):
        result = original(rows)
        events.append("<Zeilen gezeigt>")
        return result

    monkeypatch.setattr(view, "set_rows", set_rows)
    page._btn_historyBtn.click()
    assert _all_genres_arrive(app, page)
    assert "<Zeilen gezeigt>" in events
    first_read = next(i for i, e in enumerate(events) if e.endswith(".mp3"))
    assert events.index("<Zeilen gezeigt>") < first_read, events[:5]


def test_g3_a_stale_early_result_does_not_block_the_worker(app, export_page):
    """Verwirft die Seite den Zwischenstand (veraltet), liest der Worker
    trotzdem weiter — das Warten auf die Seite haengt nie."""
    ep, page = export_page
    shown = threading.Event()
    page._history_seq += 5
    page._on_history_rows({"payload": {"seq": page._history_seq - 1, "rows": [], "shown": shown}})
    assert shown.is_set()


def test_g4_stop_workers_while_genres_are_read_ends_the_thread(app, real_history_page):
    page, events = real_history_page
    worker = _start_filling(app, page, events)
    started = time.monotonic()
    page.stop_workers()
    # Abgebrochen, nicht erst nach der Gnadenfrist (3 s) beendet.
    assert time.monotonic() - started < 1.0
    assert not worker.isRunning()
    n = len(_reads(events))
    time.sleep(0.2)
    app.processEvents()
    assert len(_reads(events)) == n < 300, "keine Lesung nach dem Anhalten"


def test_g4_real_tags_arrive_in_the_open_history(app, real_history_page):
    page, events = real_history_page
    view = page._history_view
    page._btn_historyBtn.click()
    assert _wait(app, lambda: view.table.rowCount() == 300, 5.0)
    assert "Techno" in _visible(view.table, view.COL_GENRE), "erst der Ordner"
    assert _all_genres_arrive(app, page)
    assert sorted(_reads(events)) == sorted(set(_reads(events))) and len(_reads(events)) == 300


def test_g4_update_genres_keeps_the_scroll_position(app):
    from musicautomate.gui.widgets.export_history_view import ExportHistoryView
    view = ExportHistoryView()
    try:
        early = [_hrow(f"A{i} - T{i}.mp3", "Techno", minutes=i % 60) for i in range(200)]
        late = [replace_tag(r, "Techno Peak") for r in early]
        view.set_rows(early)
        view.resize(800, 300)
        view.show()
        app.processEvents()
        bar = view.table.verticalScrollBar()
        assert bar.maximum() > 0
        bar.setValue(bar.maximum() // 2)
        before = bar.value()
        view.table.selectRow(view.table.rowAt(view.table.viewport().height() // 2))
        selected = view.table.selected_row_keys()
        assert selected
        assert view.update_genres(late) is True
        app.processEvents()
        assert set(_visible(view.table, view.COL_GENRE)) == {"Techno Peak"}
        assert bar.value() == before
        assert view.table.selected_row_keys() == selected, "kein Neuaufbau"
    finally:
        view.deleteLater()
        app.processEvents()


def replace_tag(row, tag):
    from dataclasses import replace
    return replace(row, genre_tag=tag)


from tests.test_autocue_service import harness  # noqa: E402,F401  (Fixture)
