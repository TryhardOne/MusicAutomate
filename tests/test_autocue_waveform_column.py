"""Modul Auto-Cue: Spalte "Waveform" mit einem Strich je Hot-Cue (30.11.2026).

Anforderung (30.11.2026): Im Modul Auto-Cue zeigt eine Tabellenzelle die
Waveform des Tracks, mit Markierungen, wo die Cues gesetzt wurden.

Die Daten kommen aus den Serato-Tags der Datei (core/serato_tags.py:
"Serato Overview" + "Serato Markers2"), gelesen im Hintergrund
(gui/widgets/autocue_waveforms.py — beides eigene Testdateien). Hier:

* AutoCueService: liest erst, wenn die Seite es verlangt (die Spalte kann
  ausgeblendet sein — dann kein Zugriff auf die Library), sichtbare Zeilen
  zuerst; nach jedem Status erneut (geaenderte Dateien); ruht, solange
  Auto-Cue Cues schreibt oder zuruecknimmt; endet mit dem Dienst.
* AutoCuePage: Spalte direkt hinter "Track", gemerkte Breiten aus der Zeit
  davor bleiben an ihren Spalten, die Zelle zeigt Huellkurve und Cue-Striche
  in der Serato-Farbe, der Tooltip nennt die Cues.

Echte, von Serato analysierte Dateien lagen beim Schreiben dieser Tests nicht
vor: gezeichnet und gelesen wird nach der oeffentlichen Formatbeschreibung
(https://github.com/Holzhaus/serato-tags).

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_autocue_waveform_column.py -q -p no:cacheprovider
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading

import pytest
from PySide6.QtCore import QCoreApplication, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import i18n
from musicautomate.core.config import Config
from musicautomate.core.serato_tags import Cue
from musicautomate.gui.pages import autocue_page
from musicautomate.gui.pages.autocue_page import AutoCuePage, WAVE_ROLE
from musicautomate.gui.widgets import autocue_waveforms as wf
from musicautomate.gui.widgets.auto_row_table import COLUMN_WIDTHS_KEY, HIDDEN_COLUMNS_KEY
from tests.test_autocue_page import (
    FakeService, PATH_A, PATH_B, PATH_C, PATH_D, PATH_E, PATH_F, PATH_G,
    _dispose, build_rows, snap, view_row,
)
from tests.test_autocue_service import (  # noqa: F401  (harness ist ein Fixture)
    _ready_history, harness, status_doc, wait_until,
)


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
def _clean_table_config():
    """Gemerkte Breiten/ausgeblendete Spalten nicht in andere Tests tragen."""
    yield
    cfg = Config()
    cfg.set(COLUMN_WIDTHS_KEY, {})
    cfg.set(HIDDEN_COLUMNS_KEY, {})
    cfg.save()


def key(path) -> str:
    return rows_mod.row_key(str(path))


def levels(n=240, loud=(60, 180)) -> tuple:
    """Leise - laut - leise: 240 Pegel 0..255."""
    return tuple(220 if loud[0] <= i < loud[1] else 20 for i in range(n))


CUES = (Cue(0, 0, (204, 0, 0), ""), Cue(1, 30000, (204, 136, 0), "Drop"), Cue(4, 150000, (0, 204, 0), "Outro"))


def wave(status=wf.STATUS_OK, cues=CUES, length_s=200.0, lv=None):
    if lv is None:
        lv = levels() if status == wf.STATUS_OK else ()
    return wf.WaveData(status, None, tuple(cues), length_s, tuple(lv))


# ---------------------------------------------------------------------------
# Dienst
# ---------------------------------------------------------------------------

class FakeLoader(QObject):
    """Schnittstelle von gui.widgets.autocue_waveforms.WaveformLoader."""

    ready = Signal(object, object)  # wie WaveformLoader (ein Surrogat im Pfad bleibt)

    def __init__(self):
        super().__init__()
        self.requests: list[list] = []
        self.pauses: list[bool] = []
        self.stopped = None
        self.cache: dict = {}

    def request(self, items):
        self.requests.append(list(items))

    def pause(self, on):
        self.pauses.append(bool(on))

    def cached(self, k):
        return self.cache.get(k)

    def stop(self, wait_ms=3000):
        self.stopped = wait_ms
        return True


def _started(harness, monkeypatch, tmp_path, n=3, states=None):
    paths, hist = _ready_history(tmp_path, n)
    h = harness(history_entries=hist)
    loader = FakeLoader()
    h.service._waveforms = loader
    h.fake.status_docs = [status_doc([(p, (states or {}).get(i, "bereit")) for i, p in enumerate(paths)])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    return h, loader, paths


def test_nothing_is_read_until_the_page_asks(harness, monkeypatch, tmp_path):
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    assert len(h.service.rows()) == len(paths)
    assert loader.requests == [], "ohne sichtbare Waveform-Spalte kein Zugriff auf die Library"


def test_request_lists_the_mp3_rows_with_the_asked_keys_first(harness, monkeypatch, tmp_path):
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    h.service.request_waveforms([key(paths[2])])
    rows = h.service.rows()
    expected = [(key(paths[2]), rows_by_key(rows)[key(paths[2])].path)]
    expected += [(r.key, r.path) for r in rows if r.key != key(paths[2])]
    assert loader.requests == [expected]
    assert all(path.lower().endswith(".mp3") for _k, path in loader.requests[0])


def rows_by_key(rows):
    return {r.key: r for r in rows}


def test_rows_without_a_readable_mp3_are_not_requested(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 3)
    h = harness(history_entries=hist)
    loader = FakeLoader()
    h.service._waveforms = loader
    doc = status_doc([(paths[0], "bereit"), (paths[1], "fehlt", {"exists": False}), (paths[2], "bereit")])
    h.fake.status_docs = [doc]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.request_waveforms([])
    assert [k for k, _p in loader.requests[-1]] == [key(paths[0]), key(paths[2])], "die fehlende Datei nicht"


def test_after_every_status_the_list_is_read_again(harness, monkeypatch, tmp_path):
    """Serato schreibt Overview und Cues erst nach seiner Analyse in die
    Datei: nach jedem Status wird nachgesehen (der Leser liest nur neu, was
    sich geaendert hat)."""
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    h.service.request_waveforms([key(paths[1])])
    assert len(loader.requests) == 1
    h.fake.status_docs = [status_doc([(p, "hat_cues") for p in paths])]
    h.service.retry()
    assert wait_until(lambda: len(loader.requests) == 2 and h.idle())
    assert loader.requests[1][0][0] == key(paths[1]), "die zuletzt gewuenschte Reihenfolge gilt weiter"


def test_stop_waveforms_empties_the_queue_and_ends_the_rereading(harness, monkeypatch, tmp_path):
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    h.service.request_waveforms([])
    h.service.stop_waveforms()
    assert loader.requests[-1] == []
    n = len(loader.requests)
    h.fake.status_docs = [status_doc([(p, "hat_cues") for p in paths])]
    h.service.retry()
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert len(loader.requests) == n, "Spalte ausgeblendet: nach dem Status wird nichts gelesen"


def test_reading_rests_while_cues_are_written(harness, monkeypatch, tmp_path):
    """Windows: ein offenes Handle kann das Ersetzen der Datei durch autocue
    scheitern lassen."""
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    h.service.request_waveforms([])
    h.fake.write_block = threading.Event()
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1)
    assert loader.pauses == [True]
    h.fake.write_block.set()
    assert wait_until(lambda: not h.service.is_writing() and h.idle())
    assert loader.pauses[:2] == [True, False]
    assert loader.pauses.count(True) == loader.pauses.count(False)


def test_a_reader_first_used_during_a_write_starts_paused(harness, monkeypatch, tmp_path):
    """Audit 30.11.2026: pausiert wurde nur beim Start des
    Laufs — ein Leser, der erst WAEHREND des Laufs entsteht (Modul zum ersten
    Mal geoeffnet, waehrend der automatische Schreib-Lauf nach einem Export
    laeuft), las sofort in den Dateien, die autocue gerade ersetzt."""
    paths, hist = _ready_history(tmp_path, 2)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.fake.write_block = threading.Event()
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1)
    loader = FakeLoader()
    h.service._waveforms = loader                 # der Leser entsteht erst jetzt
    h.service.request_waveforms([])
    assert loader.pauses == [True], "sofort pausiert"
    assert loader.pauses.index(True) == 0 and len(loader.requests) == 1
    h.fake.write_block.set()
    assert wait_until(lambda: not h.service.is_writing() and h.idle())
    assert loader.pauses[-1] is False


def test_a_status_run_does_not_pause_the_reading(harness, monkeypatch, tmp_path):
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    h.service.request_waveforms([])
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths])]
    h.service.retry()
    assert wait_until(lambda: h.fake.count("status") == 2 and h.idle())
    assert loader.pauses == []


def test_results_are_passed_on_and_the_cache_is_reachable(harness, monkeypatch, tmp_path):
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    got = []
    h.service.waveform_ready.connect(lambda k, data: got.append((k, data)))
    assert h.service.waveform("k") is None
    h.service.request_waveforms([])
    data = wave()
    loader.cache["k"] = data
    loader.ready.emit("k", data)
    assert got == [("k", data)]
    assert h.service.waveform("k") is data


def test_stopping_the_service_stops_the_reader(harness, monkeypatch, tmp_path):
    h, loader, paths = _started(harness, monkeypatch, tmp_path)
    h.service.request_waveforms([])
    h.service.stop()
    assert loader.stopped is not None
    n = len(loader.requests)
    h.service.request_waveforms([])
    assert len(loader.requests) == n, "nach stop() nichts mehr"


def test_the_real_reader_is_only_created_when_first_needed(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")])]
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    assert h.service._waveforms is None
    h.service.request_waveforms([])
    assert isinstance(h.service._waveforms, wf.WaveformLoader)
    assert wait_until(h.service._waveforms.is_idle)


# ---------------------------------------------------------------------------
# Seite
# ---------------------------------------------------------------------------

class WaveService(FakeService):
    waveform_ready = Signal(object, object)  # wie AutoCueService

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.cache: dict = {}

    def request_waveforms(self, first_keys=()):
        self.calls.append(("request_waveforms", list(first_keys)))

    def stop_waveforms(self):
        self.calls.append("stop_waveforms")

    def waveform(self, k):
        return self.cache.get(k)


def requests(service):
    return [c[1] for c in service.calls if isinstance(c, tuple) and c[0] == "request_waveforms"]


@pytest.fixture
def page(app):
    p = AutoCuePage()
    yield p
    _dispose(p)


@pytest.fixture
def attached(page):
    service = WaveService(snap(), build_rows())
    page.attach_autocue(service)
    return page, service


def wave_item(page, path):
    return page._table.item(view_row(page, path), page.COL_WAVE)


def test_the_wave_column_sits_right_after_the_track(page):
    table = page._table
    assert table.columnCount() == 10
    assert [table.horizontalHeaderItem(c).text() for c in range(10)] == [
        "Track", "Waveform", "Genre", "Exportiert", "Zustand", "Cues von", "Auto-Cue-Status", "Cues",
        "Auto-Cue-Lauf", "Hinweis"]
    assert page.COL_WAVE == 1 and page.COL_MESSAGE == 9
    assert table._column_ids == page.COLUMN_IDS
    assert page.COLUMN_IDS[page.COL_WAVE] == "wave"
    assert table._note_col() == page.COL_MESSAGE, "gedeckelt und gestreckt bleibt der Hinweis"
    assert page.COL_WAVE in table._no_sort_cols, "nach einem Bild sortiert man nicht"


def test_widths_saved_before_the_column_existed_stay_on_their_columns(app):
    """Bis 30.11.2026 standen Breiten unter der Spaltennummer: "1" war Genre,
    "3" Zustand. Die neue Spalte steht auf Platz 1 — die Breiten gehoeren
    weiter zu Genre und Zustand, nicht zu ihren neuen Nachbarn."""
    cfg = Config()
    cfg.set(COLUMN_WIDTHS_KEY, {"autocue": {"1": 151, "3": 173}})
    cfg.save()
    p = AutoCuePage()
    try:
        table = p._table
        assert table.columnWidth(p.COL_GENRE) == 151
        assert table.columnWidth(p.COL_STATE) == 173
        assert table.columnWidth(p.COL_WAVE) not in (151, 173)
        table.flush_widths()
        assert Config().get(COLUMN_WIDTHS_KEY)["autocue"] == {"genre": 151, "state": 173}
    finally:
        _dispose(p)


def test_the_page_asks_for_the_visible_rows_in_view_order(attached):
    page, service = attached
    asked = requests(service)
    assert asked, "beim Anhaengen angefordert"
    table = page._table
    in_view = [table.row_key(r) for r in range(table.rowCount()) if not table.isRowHidden(r)]
    assert asked[-1] == in_view
    assert key(PATH_F) in asked[-1], "welche Zeile lesbar ist, entscheidet der Dienst"


def test_a_filter_puts_the_shown_rows_first_on_the_next_request(attached):
    page, service = attached
    page._filter.setCurrentIndex(page._filter.findData("bereit"))
    page.refresh()
    assert requests(service)[-1] == [key(PATH_A), key(PATH_B)]


def test_new_rows_are_requested_again(attached):
    page, service = attached
    n = len(requests(service))
    service.push_rows(build_rows()[:3])
    assert len(requests(service)) == n + 1


def test_with_the_column_hidden_nothing_is_requested(attached):
    page, service = attached
    table = page._table
    table.set_column_user_visible(page.COL_WAVE, False)
    assert service.calls[-1] == "stop_waveforms"
    n = len(requests(service))
    service.push_rows(build_rows()[:3])
    page.refresh()
    assert len(requests(service)) == n, "ausgeblendet: kein Lesen der Library"
    table.set_column_user_visible(page.COL_WAVE, True)
    assert len(requests(service)) == n + 1, "wieder eingeblendet: sofort lesen"


def test_a_result_lands_in_its_row_even_after_sorting(attached):
    page, service = attached
    table = page._table
    table.horizontalHeader().sectionClicked.emit(page.COL_TRACK)
    table.horizontalHeader().sectionClicked.emit(page.COL_TRACK)     # absteigend
    data = wave()
    service.waveform_ready.emit(key(PATH_D), data)
    assert wave_item(page, PATH_D).data(WAVE_ROLE) is data
    others = [wave_item(page, p).data(WAVE_ROLE) for p in (PATH_A, PATH_B, PATH_C, PATH_E, PATH_G)]
    assert others == [None] * 5
    service.waveform_ready.emit("gibt/es/nicht.mp3", data)      # keine Zeile: still


def test_the_tooltip_lists_the_cues_with_time_and_name(attached):
    page, service = attached
    service.waveform_ready.emit(key(PATH_D), wave())
    assert wave_item(page, PATH_D).toolTip() == "Cue 1: 0:00\nCue 2: 0:30 · Drop\nCue 5: 2:30 · Outro"


@pytest.mark.parametrize("data,text", [
    (None, "Waveform wird gelesen …"),
    (wave(cues=()), "Keine Cues gesetzt"),
    (wave(wf.STATUS_NO_WAVEFORM, cues=()), "Noch keine Waveform – erst in Serato analysieren"),
    (wave(wf.STATUS_NO_WAVEFORM, cues=CUES[:1]),
     "Noch keine Waveform – erst in Serato analysieren\nCue 1: 0:00"),
    (wave(wf.STATUS_LOCKED, cues=()), "Datei gesperrt – wird später erneut gelesen"),
    (wave(wf.STATUS_UNREADABLE, cues=()), "Waveform nicht lesbar"),
    (wave(wf.STATUS_MISSING, cues=()), ""),
])
def test_tooltip_per_status(attached, data, text):
    page, service = attached
    if data is not None:
        service.waveform_ready.emit(key(PATH_A), data)
    assert wave_item(page, PATH_A).toolTip() == text


def test_rows_that_are_no_mp3_have_no_waveform_and_no_hint(attached):
    page, service = attached
    assert wave_item(page, PATH_F).toolTip() == ""
    assert wave_item(page, PATH_F).data(WAVE_ROLE) is None


def test_a_locked_read_keeps_the_picture_already_shown(attached):
    page, service = attached
    good = wave()
    service.waveform_ready.emit(key(PATH_D), good)
    service.waveform_ready.emit(key(PATH_D), wave(wf.STATUS_LOCKED, cues=()))
    assert wave_item(page, PATH_D).data(WAVE_ROLE) is good
    assert wave_item(page, PATH_D).toolTip().startswith("Cue 1: 0:00")


def test_a_rebuilt_page_shows_what_the_service_already_read(app):
    """Sprachwechsel baut die Seite neu: was der Leser schon hat, steht
    sofort da (nicht erst nach dem naechsten Lesen)."""
    service = WaveService(snap(), build_rows())
    data = wave()
    service.cache[key(PATH_E)] = data
    p = AutoCuePage()
    try:
        p.attach_autocue(service)
        assert wave_item(p, PATH_E).data(WAVE_ROLE) is data
        assert wave_item(p, PATH_E).toolTip().startswith("Cue 1")
    finally:
        _dispose(p)


def test_results_of_rows_that_left_the_table_are_dropped(attached):
    """Audit 30.11.2026: die Seite behielt jedes je gemeldete
    Ergebnis, auch fuer Zeilen, die es nicht mehr gibt."""
    page, service = attached
    service.waveform_ready.emit(key(PATH_A), wave())
    service.waveform_ready.emit(key(PATH_G), wave())
    service.push_rows(tuple(r for r in build_rows() if r.name != "Artist G - Ledger Only"))  # ohne PATH_G
    assert key(PATH_A) in page._waves
    assert key(PATH_G) not in page._waves


def test_filling_in_waveforms_does_not_refit_the_columns(attached):
    """Audit 30.11.2026: jedes Ergebnis loeste ein volles
    Neuanpassen aller Spalten ueber alle Zeilen aus."""
    page, service = attached
    page.resize(1500, 700)
    page.show()
    QCoreApplication.processEvents()
    table = page._table
    runs = []
    table._autosize_timer.start = lambda *a: runs.append(1)     # jedes Anstossen des Neuanpassens
    for path in (PATH_A, PATH_B, PATH_C, PATH_D, PATH_E, PATH_G):
        service.waveform_ready.emit(key(path), wave())
        QCoreApplication.processEvents()
    assert runs == []
    assert wave_item(page, PATH_E).data(WAVE_ROLE) is not None


def test_results_survive_a_refill_of_the_table(attached):
    page, service = attached
    data = wave()
    service.waveform_ready.emit(key(PATH_A), data)
    service.push_rows(build_rows()[:3])
    assert wave_item(page, PATH_A).data(WAVE_ROLE) is data


# ---------------------------------------------------------------------------
# Zeichnen
# ---------------------------------------------------------------------------

def _alpha(img, x, y):
    return QColor.fromRgba(img.pixel(x, y)).alpha()


def _rgb(img, x, y):
    c = QColor.fromRgba(img.pixel(x, y))
    return (c.red(), c.green(), c.blue())


def test_render_draws_a_mirrored_envelope(app):
    img = autocue_page.render_wave(wave(cues=()), 240, 20)
    assert (img.width(), img.height()) == (240, 20)
    mid = 10
    assert _alpha(img, 120, mid) > 0 and _alpha(img, 120, 1) > 0, "laute Stelle: fast volle Hoehe"
    assert _alpha(img, 10, mid) > 0, "leise Stelle: nur ein duenner Streifen in der Mitte"
    assert _alpha(img, 10, 1) == 0 and _alpha(img, 10, 18) == 0
    # gespiegelt um die Mitte
    assert _alpha(img, 120, 3) == _alpha(img, 120, 16)


def test_render_scales_with_the_width(app):
    narrow = autocue_page.render_wave(wave(cues=()), 60, 20)
    assert narrow.width() == 60
    assert _alpha(narrow, 30, 1) > 0 and _alpha(narrow, 2, 1) == 0, "Viertel 1 leise, Mitte laut"


def test_render_normalises_to_the_loudest_column(app):
    """Ein insgesamt leiser Track zeigt trotzdem seine Form."""
    quiet = wave(cues=(), lv=tuple(40 if 60 <= i < 180 else 4 for i in range(240)))
    img = autocue_page.render_wave(quiet, 240, 20)
    assert _alpha(img, 120, 1) > 0


def test_render_puts_a_line_in_the_cue_colour_at_the_cue_position(app):
    img = autocue_page.render_wave(wave(), 201, 20)        # 200 s -> 1 px je Sekunde
    for cue, x in ((CUES[0], 0), (CUES[1], 30), (CUES[2], 150)):
        assert _rgb(img, x, 0) == cue.rgb, f"Cue {cue.slot} oben"
        assert _rgb(img, x, 19) == cue.rgb, f"Cue {cue.slot} unten: volle Hoehe"
    assert _rgb(img, 90, 0) not in [c.rgb for c in CUES]


def test_render_without_overview_still_marks_the_cues(app):
    img = autocue_page.render_wave(wave(wf.STATUS_NO_WAVEFORM, cues=CUES[1:2]), 201, 20)
    assert _rgb(img, 30, 2) == CUES[1].rgb
    assert _alpha(img, 100, 10) > 0, "Grundlinie statt Huellkurve"
    assert _alpha(img, 100, 2) == 0


def test_render_skips_cues_outside_the_track_and_without_length(app):
    late = (Cue(0, 999_000, (204, 0, 0), ""),)
    img = autocue_page.render_wave(wave(cues=late), 201, 20)
    assert all(_rgb(img, x, 0) != (204, 0, 0) for x in range(201))
    img = autocue_page.render_wave(wave(cues=CUES, length_s=None), 201, 20)
    assert all(_rgb(img, x, 0) not in [c.rgb for c in CUES] for x in range(201))


def test_a_black_cue_colour_is_drawn_visibly(app):
    img = autocue_page.render_wave(wave(cues=(Cue(0, 30000, (0, 0, 0), ""),)), 201, 20)
    assert _rgb(img, 30, 0) == (255, 255, 255)


@pytest.mark.parametrize("data", [None, wave(wf.STATUS_LOCKED, cues=()), wave(wf.STATUS_MISSING, cues=()),
                                  wave(wf.STATUS_UNREADABLE, cues=())])
def test_render_of_nothing_is_empty(app, data):
    img = autocue_page.render_wave(data, 100, 20)
    assert all(_alpha(img, x, y) == 0 for x in range(0, 100, 7) for y in range(20))


def test_the_cell_shows_the_cue_line(attached):
    """Durchstich: Ergebnis -> Zelle -> gemalte Tabelle. In der Waveform-Zelle
    der Zeile steht ein senkrechter Strich in der Cue-Farbe."""
    page, service = attached
    page.resize(1500, 700)
    page.show()
    QCoreApplication.processEvents()
    table = page._table
    table.setColumnWidth(page.COL_WAVE, 220)
    QCoreApplication.processEvents()
    green = (0, 250, 10)
    service.waveform_ready.emit(key(PATH_A), wave(cues=(Cue(0, 100000, green, ""),)))
    QCoreApplication.processEvents()
    rect = table.visualItemRect(wave_item(page, PATH_A))
    shot = table.viewport().grab(rect).toImage()
    hits = [(x, y) for x in range(shot.width()) for y in range(shot.height()) if _rgb(shot, x, y) == green]
    assert hits, "kein Cue-Strich in der Zelle"
    xs = sorted({x for x, _y in hits})
    assert xs[-1] - xs[0] <= 3, "ein schmaler Strich"
    assert abs((xs[0] + xs[-1]) / 2 - shot.width() / 2) <= 4, "100 s von 200 s: in der Mitte der Zelle"
    other = table.viewport().grab(table.visualItemRect(wave_item(page, PATH_B))).toImage()
    assert not any(_rgb(other, x, y) == green for x in range(other.width()) for y in range(other.height()))


def test_the_column_does_not_change_the_minimum_width_of_the_page(app):
    """Die Mindestbreite der Seite haengt an Kopf und Leisten, nicht an den
    Spalten der Tabelle (29.11.2026 bewusst klein gehalten; der Vergleich mit
    der Watcher-Seite steht in tests/test_autocue_page.py): mit und ohne die
    Waveform-Spalte dieselbe Mindestbreite."""
    p = AutoCuePage()
    try:
        with_column = p.minimumSizeHint().width()
        p._table.set_column_user_visible(p.COL_WAVE, False)
        QCoreApplication.processEvents()
        assert p.minimumSizeHint().width() == with_column
    finally:
        _dispose(p)


def test_new_texts_have_english_mappings():
    for text in ("Waveform", "Waveform wird gelesen …", "Keine Cues gesetzt",
                 "Noch keine Waveform – erst in Serato analysieren",
                 "Datei gesperrt – wird später erneut gelesen", "Waveform nicht lesbar",
                 "Cue {slot}: {time}", "Cue {slot}: {time} · {name}"):
        assert text in i18n._EN, text
