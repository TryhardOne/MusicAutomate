"""Hinweise "last 32" und Raster in der Spalte "Hinweis".

Anlass: Bei einem Track fehlte der Cue "last 32" (das Modell lag mit 0,2454
knapp unter seiner Schwelle 0,25), und nichts zeigte das an; ausserdem kamen
falsche Cues bei Tracks vor, deren Serato-Raster nicht zum Audio passt
(Vertrag contract_autocue_ma_einrichtung.md Abschnitt 9). Ursache: MusicAutomate las aus dem
vorschlag-Ergebnis nur die Zahl der Cues; Namen, Scores und grid_check fielen
weg, und die Zeilen der Tabelle entstehen nach jedem Status neu aus dem
status-Dokument, das nur Zahlen kennt.
Absicht: reine Regeln (Qt-frei) in core/autocue_rows — wann das Modell die
Klasse "last 32" kennt (model.named, sonst Modellversion "werk-"), wann ein
"last 32" unsicher ist (Score < 0,5, nur beim Werksmodell), wann das Raster
abweicht — und die Anzeige in der Spalte "Hinweis" (Taktnummern ab 1, wie
Serato; Vertrag Abschnitt 10). Mit dem ALTEN autocue (ohne named, ohne
grid_check) darf nie etwas Falsches erscheinen.
"""

from __future__ import annotations

import os
from dataclasses import fields, replace
from pathlib import Path
from unittest import mock

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import autocue_view as view
from musicautomate.core import i18n

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
WERK = "werk-20261116"
NAMED = {"last 32": 400, "last 24": 120, "last 16": 80}
NO_LAST32 = rows_mod.HINT_NO_LAST32
UNSURE = rows_mod.HINT_LAST32_UNSURE
GRID = rows_mod.HINT_GRID


@pytest.fixture(autouse=True)
def _german():
    with mock.patch.object(i18n, "_current_language", "de"):
        yield


def cues(last32_score=0.8, named=True):
    out = [{"slot": i, "bar": 16 * i, "ms": 1000 * i, "name": "", "score": 0.9} for i in range(1, 5)]
    if named:
        out.append({"slot": 5, "bar": 96, "ms": 180000, "name": "last 32", "score": last32_score})
    else:
        out.append({"slot": 5, "bar": 96, "ms": 180000, "name": "", "score": 0.7})
    return out


def proposal(cue_list=None, grid=None, status="geschrieben"):
    item = {"path": "/x/A.mp3", "status": status, "message": "", "cues": cues() if cue_list is None else cue_list}
    if grid is not None:
        item["grid_check"] = grid
    return item


def hints(item, version=WERK, named=None):
    return rows_mod.proposal_hints(item, model_version=version, model_named=named)


# ---------------------------------------------------------------------------
# Kennt das Modell "last 32"?
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("version,named,expected", [
    ("v-20261201-2214", {"last 32": 400}, True),
    ("v-20261201-2214", {"last 32": 0}, False),
    ("v-20261201-2214", {"last 24": 5}, False),
    (WERK, {"last 32": 0}, False),          # named geht vor: das Modell sagt selbst, es kennt sie nicht
    (WERK, None, True),                     # altes autocue: Werksmodell kennt "last 32"
    ("v-20261201-2214", None, False),       # altes autocue, eigenes Modell: unbekannt -> nein
    ("fake-20261116", None, False),
    (None, None, False),
    (WERK, {"last 32": True}, False),       # kein Zaehler
])
def test_model_knows_last32(version, named, expected):
    assert rows_mod.model_knows_last32(version, named) is expected


# ---------------------------------------------------------------------------
# Hinweise aus einem vorschlag-Eintrag
# ---------------------------------------------------------------------------

def test_no_hint_when_last32_is_set_confidently():
    assert hints(proposal()) == ()
    assert hints(proposal(cues(0.5))) == (), "0,5 selbst ist nicht unsicher (score < 0.5)"


def test_missing_last32_when_the_model_knows_the_class():
    assert hints(proposal(cues(named=False))) == ((NO_LAST32,),)
    assert hints(proposal(cues(named=False)), version="v-1", named=NAMED) == ((NO_LAST32,),)


def test_missing_last32_is_no_hint_when_the_model_does_not_know_the_class():
    assert hints(proposal(cues(named=False)), version="v-1", named=None) == ()
    assert hints(proposal(cues(named=False)), version="v-1", named={"last 32": 0}) == ()
    assert hints(proposal(cues(named=False)), version="fake-20261116") == ()


def test_unsure_last32_only_with_the_factory_model():
    """Die 0,5 ist nur fuer das Werksmodell gemessen (Kreuzvalidierung des
    Werksmodells) — fuer andere Modelle kein "unsicher"."""
    assert hints(proposal(cues(0.3))) == ((UNSURE,),)
    assert hints(proposal(cues(0.3)), named=NAMED) == ((UNSURE,),)
    assert hints(proposal(cues(0.3)), version="v-1", named=NAMED) == ()
    assert hints(proposal(cues(None))) == (), "ohne Score keine Aussage"


def test_cues_without_names_say_nothing_about_last32():
    """Ohne Namensfeld (fremdes/kaputtes Dokument) kein Urteil — nie etwas Falsches."""
    assert hints(proposal([{"slot": i} for i in range(1, 6)])) == ()
    assert hints(proposal([])) == ()
    assert hints({"path": "/x/A.mp3", "status": "geschrieben"}) == ()
    assert hints({"path": "/x/A.mp3", "status": "geschrieben", "cues": "5"}) == ()


@pytest.mark.parametrize("grid,expected", [
    ({"state": "abweichung", "confidence": "hoch", "from_bar": 122}, ((GRID, 122),)),
    ({"state": "abweichung", "confidence": "mittel", "from_bar": 0}, ((GRID, 0),)),
    ({"state": "ok", "confidence": None, "from_bar": None}, ()),
    ({"state": "unbekannt", "confidence": None, "from_bar": None}, ()),
    ({"state": "abweichung", "confidence": "hoch", "from_bar": None}, ()),
    ({"state": "abweichung", "confidence": "hoch", "from_bar": -1}, ()),
    ({"state": "abweichung", "confidence": "hoch", "from_bar": True}, ()),
    ("abweichung", ()),
])
def test_grid_hint_from_grid_check(grid, expected):
    assert hints(proposal(grid=grid)) == expected


def test_without_grid_check_there_is_no_grid_hint():
    assert hints(proposal()) == ()


def test_both_hints_last32_first():
    item = proposal(cues(named=False), grid={"state": "abweichung", "confidence": "hoch", "from_bar": 7})
    assert hints(item) == ((NO_LAST32,), (GRID, 7))


def test_hints_from_stored_json_are_checked():
    assert rows_mod.hints_of([["kein_last32"], ["raster", 122]]) == ((NO_LAST32,), (GRID, 122))
    assert rows_mod.hints_of([["raster", "x"], ["unbekannt"], "kein_last32", None, ["raster", -3]]) == ()
    assert rows_mod.hints_of(None) == ()


# ---------------------------------------------------------------------------
# Texte (Taktnummern ab 1)
# ---------------------------------------------------------------------------

def test_hint_texts_count_bars_from_one():
    assert rows_mod.hint_text(((NO_LAST32,),)) == "kein »last 32« gesetzt – in Serato prüfen"
    assert rows_mod.hint_text(((UNSURE,),)) == "»last 32« unsicher – in Serato prüfen"
    assert rows_mod.hint_text(((GRID, 122),)) == "Raster passt etwa ab Takt 123 nicht – in Serato prüfen"
    assert rows_mod.hint_text(((GRID, 0),)) == "Raster passt etwa ab Takt 1 nicht – in Serato prüfen"
    assert rows_mod.hint_text(((NO_LAST32,), (GRID, 7))) == (
        "kein »last 32« gesetzt – in Serato prüfen · Raster passt etwa ab Takt 8 nicht – in Serato prüfen")
    assert rows_mod.hint_text(()) == ""


def test_hint_texts_in_english():
    with mock.patch.object(i18n, "_current_language", "en"):
        text = rows_mod.hint_text(((NO_LAST32,), (UNSURE,), (GRID, 122)))
    assert text == ("no “last 32” set – check in Serato · “last 32” uncertain – check in Serato · "
                    "beatgrid off from about bar 123 – check in Serato")


# ---------------------------------------------------------------------------
# Zeile und Spalte "Hinweis"
# ---------------------------------------------------------------------------

def _row(state="hat_cues", tool_status="unveraendert", nudged=0):
    tool = None
    if tool_status is not None:
        tool = {"status": tool_status, "run": "20261204-101500", "cues_written": 5,
                "changes": {"moved": 0, "added": 0, "deleted": 0, "renamed": 0, "nudged": nudged}}
    item = {"path": "/x/Techno/A.mp3", "state": state, "grid": True, "cues": 5, "provenance": "tool",
            "tool": tool, "message": ""}
    row, = rows_mod.build_rows([], [item], "/x")
    return row


def test_row_has_a_hints_field_at_the_end_with_an_empty_default():
    assert [f.name for f in fields(rows_mod.Row)][-1] == "hints"
    assert _row().hints == ()


def test_note_shows_the_hints_at_has_cues_and_unchanged():
    row = replace(_row(), hints=((NO_LAST32,), (GRID, 122)))
    assert rows_mod.note_text(row) == ("kein »last 32« gesetzt – in Serato prüfen · "
                                       "Raster passt etwa ab Takt 123 nicht – in Serato prüfen")
    nudged = replace(_row(nudged=1), hints=((UNSURE,),))
    assert rows_mod.note_text(nudged) == "»last 32« unsicher – in Serato prüfen · nur leicht verschoben"


@pytest.mark.parametrize("state,tool_status", [
    ("hat_cues", "korrigiert"), ("hat_cues", None), ("schon_bearbeitet", "zurueckgenommen"),
    ("bereit", None), ("fehlt", "fehlt"),
])
def test_note_ignores_hints_elsewhere(state, tool_status):
    row = _row(state, tool_status)
    assert rows_mod.note_text(replace(row, hints=((NO_LAST32,),))) == rows_mod.note_text(row)


def test_the_tooltip_of_a_grid_hint_says_it_is_no_certainty():
    row = replace(_row(), hints=((GRID, 122),))
    assert rows_mod.note_tooltip(row) == (
        "Raster passt etwa ab Takt 123 nicht – in Serato prüfen\n"
        "Hinweis aus dem Audio, keine Gewissheit – Cues dort und kurz davor können daneben liegen.")
    plain = replace(_row(), hints=((NO_LAST32,),))
    assert rows_mod.note_tooltip(plain) == rows_mod.note_text(plain)
    hidden = replace(_row(tool_status="korrigiert"), hints=((GRID, 122),))
    assert rows_mod.note_tooltip(hidden) == rows_mod.note_text(hidden)


def test_attach_hints_sets_them_by_key():
    row = _row()
    out = rows_mod.attach_hints((row,), {row.key: ((GRID, 3),)})
    assert out[0].hints == ((GRID, 3),)
    assert rows_mod.attach_hints((row,), {}) == (row,)


# ---------------------------------------------------------------------------
# Snapshot: model.named
# ---------------------------------------------------------------------------

def _status(model):
    return {"schema": bridge.SCHEMA, "format": "autocue-status/1", "reason": "ok", "exit": 0,
            "time": "2026-12-04T10:00:00+00:00", "model": model, "serato": {"running": False},
            "files": [], "runs": []}


def test_snapshot_keeps_model_named_and_drops_it_for_an_old_autocue():
    snap = view.snapshot_from_status(_status({"available": True, "version": "v-1", "named": NAMED}),
                                     cfg={"autocue_enabled": True})
    assert snap.model_named == NAMED
    old = view.snapshot_from_status(_status({"available": True, "version": WERK}), prev=snap,
                                    cfg={"autocue_enabled": True})
    assert old.model_named is None, "ein Dokument ohne named: das Modell nennt keine Klassen"
    assert [f.name for f in fields(view.Snapshot)][-1] == "model_named"


# ---------------------------------------------------------------------------
# Echte Bruecke + Attrappe (altes und neues autocue)
# ---------------------------------------------------------------------------

@pytest.fixture
def fake(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "STUDIOPC")
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(tmp_path / "Musik"))
    lib = tmp_path / "Musik" / "Techno"
    lib.mkdir(parents=True)

    def run(content):
        path = lib / "x.mp3"
        path.write_bytes(content)
        result = bridge.run({"autocue_enabled": True, "autocue_dir": str(FAKE_DIR)}, "vorschlag", [],
                            entries=[str(path)], work_dir=tmp_path / "work", timeout_s=60)
        doc = result.data
        assert isinstance(doc, dict), (result.reason, result.error)
        model = doc.get("model") or {}
        return rows_mod.proposal_hints(doc["files"][0], model_version=model.get("version"),
                                       model_named=model.get("named"))
    return run


def test_new_autocue_through_the_real_bridge(fake, monkeypatch):
    assert fake(b"") == ()
    assert fake(b"FAKE:NOLAST32") == ((NO_LAST32,),), "model.named kennt last 32"
    assert fake(b"FAKE:LAST32LOW") == (), "kein Werksmodell: kein unsicher"
    assert fake(b"FAKE:GRIDOFF") == ((GRID, 122),)
    assert fake(b"FAKE:GRIDUNKNOWN") == ()
    monkeypatch.setenv("FAKE_AUTOCUE_MODEL_VERSION", WERK)
    assert fake(b"FAKE:LAST32LOW") == ((UNSURE,),)
    monkeypatch.setenv("FAKE_AUTOCUE_NAMED", "none")
    monkeypatch.setenv("FAKE_AUTOCUE_MODEL_VERSION", "v-20261201-2214")
    assert fake(b"FAKE:NOLAST32") == (), "eigenes Modell ohne named: unbekannt -> nichts"


def test_old_autocue_through_the_real_bridge(fake, monkeypatch):
    """Altes autocue (STUDIOPC): last 32 ja (Werksmodell), Raster nie."""
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    monkeypatch.setenv("FAKE_AUTOCUE_MODEL_VERSION", WERK)
    assert fake(b"") == ()
    assert fake(b"FAKE:NOLAST32") == ((NO_LAST32,),)
    assert fake(b"FAKE:LAST32LOW") == ((UNSURE,),)
    assert fake(b"FAKE:GRIDOFF") == (), "altes autocue hat kein grid_check"
    monkeypatch.delenv("FAKE_AUTOCUE_MODEL_VERSION")
    assert fake(b"FAKE:NOLAST32") == (), "keine Werksversion, kein named: nichts"
