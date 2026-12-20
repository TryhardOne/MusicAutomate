"""AutoCueService: Hinweise "last 32" und Raster.

Anlass: Nach "Cues setzen" fehlte einem Track der Cue "last 32",
und nichts zeigte das an; Tracks mit falschem Serato-Raster bekamen Cues neben
dem Schlag (Vertrag Abschnitt 9). Ursache: der Dienst las aus dem
vorschlag-Ergebnis nur die Zahl der Cues, und die Zeilen der Tabelle entstehen
nach jedem Status neu aus dem status-Dokument, das keine Namen, Scores oder
grid_check kennt — ein Hinweis haette den Lauf nicht ueberdauert.
Absicht: der Dienst haelt Schluessel -> Hinweise aus dem vorschlag-Ergebnis,
speichert sie wie seen_corrections in ui_state.json (andere Schluessel
bleiben), haengt sie an die Zeilen jedes Status, loescht sie, sobald
tool.status der Datei nicht mehr "unveraendert" ist oder ihr Lauf
zurueckgenommen wurde, und schreibt je Lauf EINE Logzeile mit der Zahl der
betroffenen Tracks. Mit dem alten autocue (ohne named/grid_check, keine
Werksversion) entsteht nichts.

Fakes wie in test_autocue_service.py (die Harness wird von dort geliehen).
"""

import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import threading

import pytest

from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import i18n
from musicautomate.gui.widgets import preview_player
from tests.test_autocue_service import (  # noqa: F401  (Fixtures app, harness, _german)
    RUN_ID, _german, _ready_history, app, harness, make_doc, status_doc, tool, wait_until,
)

NO_LAST32 = rows_mod.HINT_NO_LAST32
UNSURE = rows_mod.HINT_LAST32_UNSURE
GRID = rows_mod.HINT_GRID
GRID_OFF = {"state": "abweichung", "confidence": "hoch", "from_bar": 122}
GRID_OK = {"state": "ok", "confidence": None, "from_bar": None}
LOG_LINE = ("Auto-Cue-Hinweise: 2 Tracks ohne sicheres »last 32«, 1 Track, dessen Raster nicht zum Audio "
            "passt – in Serato prüfen (Spalte „Hinweis“).")


@pytest.fixture(autouse=True)
def _no_player(monkeypatch):
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)


def cues(last32=0.8):
    out = [{"slot": i, "bar": 16 * i, "ms": 1000 * i, "name": "", "score": 0.9} for i in range(1, 5)]
    if last32 is not None:
        out.append({"slot": 5, "bar": 96, "ms": 180000, "name": "last 32", "score": last32})
    return out


def written(path, cue_list, grid=None):
    item = {"path": str(path), "status": "geschrieben", "message": "", "cues": cue_list, "ledger": "e1"}
    if grid is not None:
        item["grid_check"] = grid
    return item


def write_doc(files, **fields):
    return make_doc("vorschlag", run=RUN_ID, writing=True, origin="musicautomate", files=files,
                    undo={"run": RUN_ID, "command": "autocue.cmd zurueck --lauf " + RUN_ID},
                    counts={"geschrieben": len(files)}, **fields)


def after(paths, status="unveraendert", **fields):
    return status_doc([(p, "hat_cues", {"provenance": "tool", "cues": 5,
                                        "tool": tool(RUN_ID, status=status, origin="musicautomate")})
                       for p in paths], **fields)


def ui_state(h):
    path = h.work / "ui_state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def row_hints(h):
    return {r.name: r.hints for r in h.service.rows()}


def _write_four(h, paths, **doc_fields):
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), after(paths)]
    h.fake.write_doc = write_doc([
        written(paths[0], cues(None), GRID_OK),
        written(paths[1], cues(0.3), GRID_OK),
        written(paths[2], cues(0.8), GRID_OK),
        written(paths[3], cues(0.8), GRID_OFF),
    ], **doc_fields)


def _run_write(h, monkeypatch, n_status=2):
    h.start(monkeypatch)
    assert wait_until(lambda: h.snap().has_status and h.idle())
    h.service.write_now()
    assert wait_until(lambda: h.fake.count("write") == 1 and h.fake.count("status") == n_status and h.idle())


def test_after_a_write_the_rows_carry_the_hints_and_the_log_counts_them(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    (h.work).mkdir(parents=True, exist_ok=True)
    (h.work / "ui_state.json").write_text(json.dumps({"v": 1, "seen_corrections": ["x|korrigiert|t"]}),
                                          encoding="utf-8")
    _write_four(h, paths)
    _run_write(h, monkeypatch)
    assert row_hints(h) == {"T0 - Track": ((NO_LAST32,),), "T1 - Track": ((UNSURE,),),
                            "T2 - Track": (), "T3 - Track": ((GRID, 122),)}
    notes = {r.name: rows_mod.note_text(r) for r in h.service.rows()}
    assert notes["T0 - Track"] == "kein »last 32« gesetzt – in Serato prüfen"
    assert notes["T3 - Track"] == "Raster passt etwa ab Takt 123 nicht – in Serato prüfen"
    assert h.texts().count(LOG_LINE) == 1
    state = ui_state(h)
    assert state["seen_corrections"] == ["x|korrigiert|t"], "andere Schluessel bleiben"
    stored = {os.path.basename(k): v for k, v in state["cue_hints"].items()}
    assert stored == {"T0 - Track.mp3": {"run": RUN_ID, "hints": [["kein_last32"]]},
                      "T1 - Track.mp3": {"run": RUN_ID, "hints": [["last32_unsicher"]]},
                      "T3 - Track.mp3": {"run": RUN_ID, "hints": [["raster", 122]]}}


def test_the_log_line_is_english_in_the_english_log(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    _write_four(h, paths)
    monkeypatch.setattr(i18n, "_current_language", "en")
    _run_write(h, monkeypatch)
    assert ("Auto-Cue notes: 2 tracks without a sure “last 32”, 1 track whose beatgrid does not match the "
            "audio – check in Serato (column “Note”).") in h.texts()


def test_the_hints_survive_a_restart(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    _write_four(h, paths)
    _run_write(h, monkeypatch)
    again = harness(history_entries=hist)
    again.fake.status_docs = [after(paths)]
    again.start(monkeypatch)
    assert wait_until(lambda: again.snap().has_status and again.idle())
    assert row_hints(again)["T3 - Track"] == ((GRID, 122),)
    assert row_hints(again)["T0 - Track"] == ((NO_LAST32,),)
    assert again.fake.count("write") == 0


def test_a_hint_goes_once_the_tool_status_is_no_longer_unchanged(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    _write_four(h, paths)
    changed = status_doc(
        [(paths[0], "hat_cues", {"provenance": "tool", "tool": tool(RUN_ID, status="korrigiert")})]
        + [(p, "hat_cues", {"provenance": "tool", "tool": tool(RUN_ID)}) for p in paths[1:]])
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), after(paths), changed]
    _run_write(h, monkeypatch)
    h.service.request_status("test")
    assert wait_until(lambda: h.fake.count("status") == 3 and h.idle())
    hints = row_hints(h)
    assert hints["T0 - Track"] == ()
    assert hints["T1 - Track"] == ((UNSURE,),)
    stored = {os.path.basename(k) for k in ui_state(h)["cue_hints"]}
    assert stored == {"T1 - Track.mp3", "T3 - Track.mp3"}


def test_a_track_the_status_does_not_judge_keeps_its_hint(harness, monkeypatch, tmp_path):
    """Kommt ein Track im Status nicht vor (oder "ungeprueft"), bleibt der Hinweis."""
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    _write_four(h, paths)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), after(paths), after(paths[1:2])]
    _run_write(h, monkeypatch)
    h.service.request_status("test")
    assert wait_until(lambda: h.fake.count("status") == 3 and h.idle())
    assert len(ui_state(h)["cue_hints"]) == 3


def test_undoing_the_run_drops_its_hints(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    _write_four(h, paths)
    runs = [{"run": RUN_ID, "finished_at": "2026-12-04T10:00:00+00:00", "origin": "musicautomate",
             "written": 4, "undoable": 4}]
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), after(paths, runs=runs)]
    h.fake.undo_doc = make_doc("zurueck", run=RUN_ID, files=[
        {"path": str(p), "result": "cues_zurueck", "message": "", "kept": []} for p in paths],
        counts={"cues_zurueck": 4})
    _run_write(h, monkeypatch)
    assert len(ui_state(h)["cue_hints"]) == 3
    h.fake.status_block = threading.Event()      # der Status danach haengt: Zwischenstand ansehen
    h.service.undo_run(RUN_ID)
    assert wait_until(lambda: h.fake.count("undo") == 1 and h.fake.count("status") == 3)
    assert ui_state(h)["cue_hints"] == {}
    h.fake.status_block.set()
    assert wait_until(h.idle)


def test_old_autocue_without_factory_version_shows_nothing(harness, monkeypatch, tmp_path):
    """Altes autocue: kein named, kein grid_check — ohne Werksversion kein Urteil."""
    paths, hist = _ready_history(tmp_path, 2)
    h = harness(history_entries=hist)
    model = {"available": True, "version": "v-20261120-0915", "created": None, "warning": None}
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths], model=model), after(paths, model=model)]
    h.fake.write_doc = write_doc([written(paths[0], cues(None)), written(paths[1], cues(0.3))], model=model)
    _run_write(h, monkeypatch)
    assert row_hints(h) == {"T0 - Track": (), "T1 - Track": ()}
    assert not any(x.startswith("Auto-Cue-Hinweise") for x in h.texts())
    assert "cue_hints" not in ui_state(h)


def test_old_autocue_with_the_factory_model_gets_the_last32_hints_only(harness, monkeypatch, tmp_path):
    """STUDIOPC (altes autocue, Werksmodell): "last 32" ja, Raster nie."""
    paths, hist = _ready_history(tmp_path, 2)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), after(paths)]
    h.fake.write_doc = write_doc([written(paths[0], cues(None)), written(paths[1], cues(0.8))])
    _run_write(h, monkeypatch)
    assert row_hints(h) == {"T0 - Track": ((NO_LAST32,),), "T1 - Track": ()}
    assert "Auto-Cue-Hinweise: 1 Track ohne sicheres »last 32« – in Serato prüfen (Spalte „Hinweis“)." \
        in h.texts()


def test_a_write_document_without_model_uses_the_status_model(harness, monkeypatch, tmp_path):
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    model = {"available": True, "version": "v-20261201-2214", "created": None, "warning": None,
             "named": {"last 32": 6}}
    h.fake.status_docs = [status_doc([(paths[0], "bereit")], model=model), after(paths, model=model)]
    doc = write_doc([written(paths[0], cues(None))])
    del doc["model"]
    h.fake.write_doc = doc
    _run_write(h, monkeypatch)
    assert row_hints(h) == {"T0 - Track": ((NO_LAST32,),)}


def test_a_new_write_without_hints_clears_the_old_hint(harness, tmp_path):
    """Wird eine Datei erneut beschrieben und hat dann keinen Hinweis mehr,
    gilt der alte nicht weiter (Setz-Lauf direkt ausgewertet)."""
    paths, _hist = _ready_history(tmp_path, 1)
    h = harness()
    h.service._note_hints([written(paths[0], cues(None))], write_doc([]), RUN_ID)
    assert len(ui_state(h)["cue_hints"]) == 1
    h.service._note_hints([written(paths[0], cues(0.9))], write_doc([]), "20261204-120000")
    assert ui_state(h)["cue_hints"] == {}


def test_the_page_shows_the_hint_and_its_tooltip(app):
    """Spalte "Hinweis" der Seite: Text und Tooltip aus rows_mod (Raster: keine Gewissheit)."""
    from tests.test_autocue_page import FakeService, _dispose, snap
    from musicautomate.gui.pages.autocue_page import AutoCuePage
    item = {"path": "/x/Techno/A.mp3", "state": "hat_cues", "grid": True, "cues": 5, "provenance": "tool",
            "tool": {"status": "unveraendert", "run": RUN_ID, "cues_written": 5}, "message": ""}
    row, = rows_mod.build_rows([], [item], "/x")
    row = rows_mod.attach_hints((row,), {row.key: ((GRID, 122),)})[0]
    page = AutoCuePage()
    try:
        page.attach_autocue(FakeService(snap(), (row,)))
        cell = page._table.item(page._table.row_for_key(row.key), page.COL_MESSAGE)
        assert cell.text() == "Raster passt etwa ab Takt 123 nicht – in Serato prüfen"
        assert cell.toolTip().endswith("Hinweis aus dem Audio, keine Gewissheit – Cues dort und kurz davor "
                                       "können daneben liegen.")
    finally:
        _dispose(page)


OTHER_RUN = "20261201-090000"


def test_a_transient_unreadable_or_missing_file_keeps_its_hint(harness, monkeypatch, tmp_path):
    """Anlass: meldete autocue eine Datei einmal
    "nicht_lesbar" (z.B. Netzlaufwerk noch nicht eingehaengt, Datei kurz
    gesperrt) oder "fehlt", war ihr Hinweis fuer immer weg, obwohl der
    naechste Status sie wieder "unveraendert" nannte. Ursache: geloescht
    wurde bei JEDEM tool.status ausser "unveraendert". Absicht: diese zwei
    sagen nichts ueber die Auto-Cues (autocue: "naechster Durchgang prueft
    neu") — der Hinweis bleibt gespeichert, wird dabei aber nicht gezeigt."""
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    _write_four(h, paths)
    transient = status_doc(
        [(paths[0], "fehlt", {"exists": False, "grid": False,
                              "tool": tool(RUN_ID, status="fehlt", origin="musicautomate")})]
        + [(p, "hat_cues", {"provenance": "tool", "cues": 5,
                            "tool": tool(RUN_ID, origin="musicautomate")}) for p in paths[1:3]]
        + [(paths[3], "fehler", {"provenance": "tool", "cues": 5,
                                 "tool": tool(RUN_ID, status="nicht_lesbar", origin="musicautomate")})])
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), after(paths), transient, after(paths)]
    _run_write(h, monkeypatch)
    h.service.request_status("test")
    assert wait_until(lambda: h.fake.count("status") == 3 and h.idle())
    notes = {r.name: rows_mod.note_text(r) for r in h.service.rows()}
    assert "Raster" not in notes["T3 - Track"] and "last 32" not in notes["T0 - Track"], "nicht gezeigt"
    assert len(ui_state(h)["cue_hints"]) == 3, "aber gespeichert"
    h.service.request_status("test")
    assert wait_until(lambda: h.fake.count("status") == 4 and h.idle())
    hints = row_hints(h)
    assert hints["T0 - Track"] == ((NO_LAST32,),)
    assert hints["T3 - Track"] == ((GRID, 122),)


def test_auto_cues_from_another_run_at_the_same_path_drop_the_hint(harness, monkeypatch, tmp_path):
    """Anlass: nannte der Status unter demselben Pfad
    Auto-Cues eines ANDEREN Laufs (eine andere Datei dorthin umbenannt, oder
    nach einem Zuruecknehmen per CLI neu beschrieben), blieb der Hinweis des
    alten Laufs stehen. Ursache: der gespeicherte Lauf wurde nie mit
    tool.run verglichen. Absicht: anderer Lauf = andere Auto-Cues = kein
    Hinweis (lieber keiner als ein falscher)."""
    paths, hist = _ready_history(tmp_path, 4)
    h = harness(history_entries=hist)
    _write_four(h, paths)
    other = status_doc(
        [(paths[0], "hat_cues", {"provenance": "tool", "cues": 5, "tool": tool(OTHER_RUN)})]
        + [(p, "hat_cues", {"provenance": "tool", "cues": 5,
                            "tool": tool(RUN_ID, origin="musicautomate")}) for p in paths[1:]])
    h.fake.status_docs = [status_doc([(p, "bereit") for p in paths]), other]
    _run_write(h, monkeypatch)
    hints = row_hints(h)
    assert hints["T0 - Track"] == ()
    assert hints["T1 - Track"] == ((UNSURE,),)
    stored = {os.path.basename(k) for k in ui_state(h)["cue_hints"]}
    assert stored == {"T1 - Track.mp3", "T3 - Track.mp3"}


def test_a_written_entry_without_path_does_not_stop_the_write_result(harness, monkeypatch, tmp_path):
    """Anlass: ein "geschrieben"-Eintrag ohne "path" in
    einem Dokument ohne Lauf-ID warf in _note_hints einen KeyError — der
    Dienst blieb auf "schreibt" stehen, der Status danach kam nie. Ursache:
    _note_hints las item["path"] ungeprueft. Absicht: solche Eintraege
    (Vertragsbruch) ueberspringen, wie der uebrige Slot es tut."""
    paths, hist = _ready_history(tmp_path, 1)
    h = harness(history_entries=hist)
    h.fake.status_docs = [status_doc([(paths[0], "bereit")]), after(paths)]
    h.fake.write_doc = make_doc("vorschlag", writing=True, origin="musicautomate", counts={"geschrieben": 2},
                                files=[{"status": "geschrieben", "message": "", "cues": cues(None)},
                                       written(paths[0], cues(None))])
    _run_write(h, monkeypatch)
    assert h.snap().writing is None
    stored = {os.path.basename(k) for k in ui_state(h)["cue_hints"]}
    assert stored == {"T0 - Track.mp3"}


def test_the_store_keeps_only_the_newest_hints(harness, monkeypatch, tmp_path):
    """Anlass: die Obergrenze CUE_HINTS_MAX war ungeprueft.
    Absicht: waechst der Speicher ueber die Grenze, entfallen die aeltesten
    Eintraege zuerst; ein neu beschriebener Track zaehlt als juengster."""
    from musicautomate.gui.widgets import autocue_service as service_mod
    monkeypatch.setattr(service_mod, "CUE_HINTS_MAX", 2)
    paths, _hist = _ready_history(tmp_path, 3)
    h = harness()
    for i, path in enumerate((paths[0], paths[1], paths[0], paths[2])):
        h.service._note_hints([written(path, cues(None))], write_doc([]), f"2026120{i + 1}-100000")
    stored = {os.path.basename(k) for k in ui_state(h)["cue_hints"]}
    assert stored == {"T0 - Track.mp3", "T2 - Track.mp3"}
