"""Modul Auto-Cue: Zeilen der Tabelle (core/autocue_rows, 11/2026).

* build_rows: Export, Ledger und beides in EINER Zeile je Track (Schluessel
  normcase/abspath — Gross/Klein und Trenner egal), Quelle, Genre-Rueckfall
  aus dem Ordner, keine MP3 -> kein_mp3, Export ohne Dokument -> ungeprueft,
  das tool-Objekt flach; Exportzeilen auch aus export_history.ExportEntry
  (pending_entries) und HistoryRow (history_rows).
* Natuerliche Reihenfolge: der zuletzt exportierte Track zuerst (wie der
  Verlauf der Export-Seite), der Zustand spielt keine Rolle.
* Filter und Zaehler, Zusammenfassung, bereite Tracks mit/ohne Auswahl.
* Badges und Texte deutsch und englisch; Unbekanntes bleibt roh/neutral.
* run_choices: Menue der Laeufe (Herkunft, gesperrt, Vorauswahl, UTC lokal).
* Leicht: der Import zieht nichts Schweres nach (frischer Interpreter).

Kein Test liest echte Dateien: alles sind Pfade als Text bzw. tmp_path.
"""

import json
import os
import site
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

import pytest

from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import export_history, i18n
from musicautomate.core.autocue_rows import (
    FILTERS, RunChoice, build_rows, display_time, filter_counts, matches, ready_count,
    ready_paths, run_choices, sort_time, summary_text,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LIB = r"C:\Music\Library"


@pytest.fixture(autouse=True)
def _german():
    with mock.patch.object(i18n, "_current_language", "de"):
        yield


def lib(*parts):
    return os.path.join(LIB, *parts)


def export(path, exported_at="2026-11-21T03:04:00", genre="Techno", **kw):
    row = {"path": path, "exported_at": exported_at, "genre": genre,
           "filename": os.path.basename(path), "ext": os.path.splitext(path)[1].lower(),
           "overwritten": False}
    row.update(kw)
    return row


def tool(status="unveraendert", run="20261121-111714", written_at="2026-11-21T10:18:00+00:00",
         origin="backfill", **kw):
    obj = {"entry": "e1", "run": run, "written_at": written_at, "model_version": "werk-20261116",
           "end_rule": "never", "grid_source": "serato", "cues_written": 5, "status": status,
           "label": False, "changes": {"moved": 0, "added": 0, "deleted": 0, "renamed": 0, "nudged": 0},
           "origin": origin, "reason": "unverändert"}
    obj.update(kw)
    return obj


def item(path, state="hat_cues", provenance="hand", cues=8, tool_obj=None, source=None, **kw):
    obj = {"path": path, "exists": state != "fehlt", "state": state, "grid": state != "wartet_auf_serato",
           "cues": cues, "provenance": provenance, "tool": tool_obj, "message": f"Hinweis {state}"}
    if source is not None:
        obj["source"] = source
    obj.update(kw)
    return obj


def one(rows, name):
    found = [r for r in rows if r.name == name]
    assert len(found) == 1, [r.name for r in rows]
    return found[0]


# ---------------------------------------------------------------------------
# build_rows
# ---------------------------------------------------------------------------

def test_export_only_ledger_only_and_both():
    a = lib("Techno", "A - One.mp3")
    b = lib("Hardstyle", "B - Two.mp3")
    c = lib("Hardcore", "C - Three.mp3")
    files = [
        item(a, "bereit", provenance=None, cues=0, source="liste"),
        item(c, "hat_cues", provenance="tool", cues=5, tool_obj=tool(), source="ledger"),
    ]
    rows = build_rows([export(a), export(b, genre="Hardstyle")], files, LIB)
    assert len(rows) == 3
    ra, rb, rc = one(rows, "A - One"), one(rows, "B - Two"), one(rows, "C - Three")

    assert (ra.source, ra.state, ra.genre, ra.exported_at) == ("export", "bereit", "Techno",
                                                              "2026-11-21T03:04:00")
    assert (ra.cues, ra.provenance, ra.tool_status, ra.message) == (0, None, None, "Hinweis bereit")
    assert ra.exported is True and ra.path == a

    # Export ohne Eintrag im Dokument (noch kein Status): ungeprueft.
    assert (rb.source, rb.state, rb.message, rb.exists) == ("export", rows_mod.STATE_NOT_CHECKED, "", True)

    # Nur im Ledger: Quelle ledger, Genre aus dem Ordner, kein Exportdatum.
    assert (rc.source, rc.state, rc.genre, rc.exported_at) == ("ledger", "hat_cues", "Hardcore", None)
    assert rc.exported is False
    assert (rc.provenance, rc.tool_status, rc.tool_run, rc.tool_origin, rc.tool_model) == (
        "tool", "unveraendert", "20261121-111714", "backfill", "werk-20261116")
    assert (rc.tool_written_at, rc.tool_cues_written, rc.tool_label, rc.tool_changes) == (
        "2026-11-21T10:18:00+00:00", 5, False, (0, 0, 0, 0, 0))


@pytest.mark.skipif(os.name != "nt", reason="Windows-Pfade sind case-insensitiv")
def test_one_row_per_track_even_when_case_and_slashes_differ():
    exported = lib("Techno", "A - One.mp3")
    in_doc = exported.upper().replace("\\", "/")
    rows = build_rows([export(exported)], [item(in_doc, "bereit", provenance=None, cues=0)], LIB)
    assert len(rows) == 1
    assert rows[0].source == "export" and rows[0].state == "bereit"
    assert rows[0].path == exported  # MusicAutomates eigener Pfad bleibt
    assert rows[0].key == os.path.normcase(os.path.abspath(in_doc))


def test_a_ledger_path_with_forward_slashes_is_normalized_for_display():
    path = LIB.replace("\\", "/") + "/Hardcore/C - Three.mp3"
    (row,) = build_rows([], [item(path, provenance="tool", tool_obj=tool())], LIB)
    assert row.path == os.path.normpath(path)
    assert row.name == "C - Three"


def test_a_file_item_without_export_is_a_ledger_row_even_when_listed():
    path = lib("Techno", "A - One.mp3")
    (row,) = build_rows([], [item(path, "bereit", source="liste")], LIB)
    assert row.source == "ledger"


def test_non_mp3_export_is_kein_mp3():
    flac = lib("Techno", "A - One.flac")
    (row,) = build_rows([export(flac)], [], LIB)
    assert row.state == "kein_mp3"
    assert row.message == "keine MP3 – Auto-Cue setzt Cues nur in MP3s"
    assert row.name == "A - One.flac"  # nur ".mp3" faellt weg


def test_export_whose_file_is_gone_without_document_is_missing():
    gone = lib("Techno", "A - One.mp3")
    (row,) = build_rows([export(gone, exists=False)], [], LIB)
    assert (row.state, row.exists) == ("fehlt", False)


def test_the_document_wins_over_the_export_list_for_the_state():
    path = lib("Techno", "A - One.mp3")
    (row,) = build_rows([export(path, overwritten=True)], [item(path, "fehlt", provenance=None, cues=0)], LIB)
    assert (row.state, row.exists, row.overwritten) == ("fehlt", False, True)


def test_genre_falls_back_to_the_first_folder_under_the_library_then_the_parent():
    deep = lib("Hardcore", "Classics", "D - Four.mp3")
    outside = r"D:\Elsewhere\Mixes\E - Five.mp3"
    files = [item(deep), item(outside, "ausserhalb")]
    rows = build_rows([export(lib("Techno", "A.mp3"), genre="")], files, LIB)
    assert one(rows, "D - Four").genre == "Hardcore"
    assert one(rows, "E - Five").genre == "Mixes"
    assert one(rows, "A").genre == "Techno"  # Export ohne Genre: Ordner
    # Ohne library_dir: der Elternordner.
    assert build_rows([], [item(deep)])[0].genre == "Classics"


def test_the_newest_export_and_the_first_file_item_win():
    path = lib("Techno", "A - One.mp3")
    older = export(path, exported_at="2026-10-01T10:00:00", genre="Alt")
    newer = export(path.upper() if os.name == "nt" else path, exported_at="2026-11-01T10:00:00",
                   genre="Neu")
    files = [item(path, "bereit"), item(path, "hat_cues")]
    (row,) = build_rows([newer, older], files, LIB)
    assert (row.genre, row.exported_at, row.state) == ("Neu", "2026-11-01T10:00:00", "bereit")


def test_odd_values_do_not_break_the_rows():
    path = lib("Techno", "A - One.mp3")
    files = [None, "kaputt", {"path": ""}, {"path": 5},
             {"path": path, "state": None, "cues": "viele", "grid": "ja", "provenance": 3,
              "tool": {"status": 7, "changes": {"moved": -2, "added": True, "deleted": 2.0}},
              "message": None}]
    exports = [None, {"path": ""}, {"genre": "x"}]
    (row,) = build_rows(exports, files, LIB)
    assert (row.state, row.cues, row.grid, row.provenance, row.message) == (
        rows_mod.STATE_NOT_CHECKED, 0, False, None, "")
    assert (row.tool_status, row.tool_changes) == (None, (0, 0, 2, 0, 0))


def test_export_rows_from_the_current_export_history_api(tmp_path):
    path = str(tmp_path / "Library" / "Techno" / "A - One.mp3")
    entry = export_history.ExportEntry(ts="2026-11-21T03:04:00", filename="A - One.mp3", dst=path,
                                       genre="Techno", ext=".mp3", overwritten=True, source="export")
    hist = export_history.HistoryRow(ts="2026-11-22T03:04:00", filename="B - Two.mp3",
                                     genre="Hardstyle", dst=r"Q:\Other\Hardstyle\B - Two.mp3",
                                     path=str(tmp_path / "Library" / "Hardstyle" / "B - Two.mp3"),
                                     host="LAPTOP", overwritten=False, source="export", exists=False)
    assert rows_mod.export_row(entry) == {
        "path": path, "exported_at": "2026-11-21T03:04:00", "genre": "Techno",
        "filename": "A - One.mp3", "ext": ".mp3", "overwritten": True}
    as_row = rows_mod.export_row(hist)
    assert as_row["path"] == hist.path  # Ort auf DIESEM Rechner, nicht dst
    assert (as_row["exported_at"], as_row["exists"]) == ("2026-11-22T03:04:00", False)
    # Die Eintraege selbst gehen auch direkt in build_rows.
    rows = build_rows([entry, hist], [], str(tmp_path / "Library"))
    assert sorted((r.name, r.state) for r in rows) == [("A - One", rows_mod.STATE_NOT_CHECKED),
                                                        ("B - Two", "fehlt")]
    assert rows_mod.export_row({"genre": "x"}) is None


def test_dateiliste_entries_work_as_export_rows():
    # Der Dienst hat heute dateiliste_entry-dicts (path, exported_at, overwritten, source).
    path = lib("Techno", "A - One.mp3")
    entry = {"path": path, "exported_at": "2026-11-21T03:04:00", "overwritten": False,
             "source": "musicautomate"}
    (row,) = build_rows([entry], [], LIB)
    assert (row.name, row.genre, row.source, row.state) == (
        "A - One", "Techno", "export", rows_mod.STATE_NOT_CHECKED)


# ---------------------------------------------------------------------------
# Reihenfolge
# ---------------------------------------------------------------------------

def test_natural_order_is_newest_export_first_like_the_export_history():
    """Anforderung (01.12.2026): Standardsortierung im Modul Auto-Cue ist der
    zuletzt verarbeitete Track zuerst, auch ohne eigene Spalte dafuer - wie
    der Verlauf der Export-Seite (core/autocue_rows.py,
    natural_key). Vorher stand zuerst, was zu tun ist (Zustand), erst danach
    das Alter. Jetzt zaehlt nur noch die Zeit: der juengste Export zuerst;
    ein Track ohne Export zaehlt mit dem Zeitpunkt, zu dem Auto-Cue schrieb;
    Tracks ganz ohne Zeit stehen am Ende, nach Name."""
    def p(name, genre="Techno"):
        return lib(genre, name + ".mp3")
    exports = [
        export(p("hat alt"), exported_at="2026-10-01T10:00:00"),
        export(p("hat neu"), exported_at="2026-11-20T10:00:00"),
        export(p("bereit alt"), exported_at="2026-09-01T10:00:00"),
        export(p("bereit neu"), exported_at="2026-11-01T10:00:00"),
        export(p("ungeprueft"), exported_at="2026-11-25T10:00:00"),
        export(lib("Techno", "flac.flac"), exported_at="2026-11-25T10:00:00"),
    ]
    files = [
        item(p("hat alt")), item(p("hat neu")),
        item(p("bereit alt"), "bereit"), item(p("bereit neu"), "bereit"),
        item(p("wartet"), "wartet_auf_serato"),
        item(p("fehler"), "fehler"), item(p("fehlt"), "fehlt"),
        item(p("schon"), "schon_bearbeitet"), item(p("aus"), "ausgeschlossen"),
        item(p("draussen"), "ausserhalb"),
        item(p("ledger alt"), provenance="tool", tool_obj=tool(written_at="2026-08-01T10:00:00")),
        item(p("ledger neu"), provenance="tool", tool_obj=tool(written_at="2026-11-10T10:00:00")),
        item(p("komisch"), "neuer_zustand"),
    ]
    names = [r.name for r in build_rows(exports, files, LIB)]
    assert names == [
        "flac.flac", "ungeprueft",          # 25.11. (gleiche Zeit: nach Name)
        "hat neu",                          # 20.11.
        "ledger neu",                       # 10.11. (kein Export: wann Auto-Cue schrieb)
        "bereit neu",                       # 01.11.
        "hat alt",                          # 01.10.
        "bereit alt",                       # 01.09.
        "ledger alt",                       # 01.08.
        "aus", "draussen", "fehler", "fehlt", "komisch", "schon", "wartet",   # ohne Zeit: nach Name
    ]


def test_state_rank_and_sort_time():
    assert rows_mod.state_rank("bereit") == 0
    assert rows_mod.state_rank("ungeprueft") == len(rows_mod.STATE_ORDER) - 1
    assert rows_mod.state_rank("unbekannt") == rows_mod.state_rank(None) == len(rows_mod.STATE_ORDER)
    assert sort_time(None) == sort_time("kaputt") == 0.0
    assert sort_time("2026-11-21T10:00:00") < sort_time("2026-11-21T10:00:01")
    utc = "2026-11-21T10:00:00+00:00"
    local = datetime.fromisoformat(utc).astimezone().replace(tzinfo=None)
    assert sort_time(utc) == sort_time(local.isoformat())


# ---------------------------------------------------------------------------
# Filter, Zaehler, Zusammenfassung, bereite Tracks
# ---------------------------------------------------------------------------

def _filter_rows():
    def p(name):
        return lib("Techno", name + ".mp3")
    exports = [export(p("bereit")), export(p("hand")), export(lib("Techno", "flac.flac"))]
    files = [
        item(p("bereit"), "bereit", provenance=None, cues=0),
        item(p("wartet"), "wartet_auf_serato", provenance=None, cues=0),
        item(p("hand"), "hat_cues", provenance="hand"),
        item(p("auto"), "hat_cues", provenance="tool", tool_obj=tool()),
        item(p("korrigiert"), "hat_cues", provenance="tool", tool_obj=tool("korrigiert")),
        item(p("eigene"), "hat_cues", provenance="hand", tool_obj=tool("eigene_cues")),
        item(p("geloescht"), "schon_bearbeitet", provenance=None, cues=0, tool_obj=tool("entfernt")),
        item(p("zurueck"), "schon_bearbeitet", provenance=None, cues=0, tool_obj=tool("zurueckgenommen")),
        item(p("fehlt"), "fehlt", provenance=None, cues=0, tool_obj=tool("fehlt")),
        item(p("fehler"), "fehler", provenance=None, cues=0),
        item(p("draussen"), "ausserhalb", provenance="hand"),
        item(p("unlesbar"), "hat_cues", provenance="tool", tool_obj=tool("nicht_lesbar")),
    ]
    return build_rows(exports, files, LIB)


@pytest.mark.parametrize("key,names", [
    ("alle", None),
    ("bereit", {"bereit"}),
    ("wartet", {"wartet"}),
    ("auto", {"auto", "korrigiert", "unlesbar"}),
    ("geaendert", {"korrigiert", "eigene", "geloescht"}),
    ("hand", {"hand", "eigene", "draussen"}),
    ("erledigt", {"geloescht", "zurueck"}),
    ("probleme", {"fehlt", "fehler", "draussen", "flac.flac", "unlesbar"}),
    ("unbekannt", None),
])
def test_matches(key, names):
    rows = _filter_rows()
    found = {r.name for r in rows if matches(r, key)}
    assert found == (names if names is not None else {r.name for r in rows})


def test_filter_counts_cover_every_filter():
    rows = _filter_rows()
    counts = filter_counts(rows)
    assert list(counts) == [key for key, _ in FILTERS]
    assert counts == {"alle": 13, "bereit": 1, "wartet": 1, "auto": 3, "geaendert": 3, "hand": 3,
                      "erledigt": 2, "probleme": 5}
    assert filter_counts([]) == {key: 0 for key, _ in FILTERS}


def test_filter_keys_and_labels():
    assert [key for key, _ in FILTERS] == ["alle", "bereit", "wartet", "auto", "geaendert", "hand",
                                           "erledigt", "probleme"]
    assert [rows_mod.filter_label(key) for key, _ in FILTERS] == [label for _, label in FILTERS]
    assert rows_mod.filter_label("unbekannt") == "unbekannt"


def test_summary_text():
    rows = _filter_rows()
    # Nach der Herkunft benannt (Review 29.11.2026): eine Ledger-Zeile hat
    # nicht unbedingt noch Auto-Cues (zurueckgenommen, geloescht, fehlt).
    assert summary_text(rows) == "13 Tracks · 3 exportiert · 10 aus Auto-Cue-Läufen"
    only_exports = [r for r in rows if r.exported]
    assert summary_text(only_exports) == "3 Tracks · 3 exportiert"
    assert summary_text(only_exports[:1]) == "1 Track · 1 exportiert"
    assert summary_text([]) == "0 Tracks"


def _changes(moved=0, added=0, deleted=0, renamed=0, nudged=0):
    return {"moved": moved, "added": added, "deleted": deleted, "renamed": renamed, "nudged": nudged}


# Spalte "Hinweis" aus den FELDERN des status-Eintrags (Vertrag
# autocue-ma/1: state, provenance, tool.status, tool.changes, tool.label) —
# deutsch und englisch. message ist absichtlich autocues ECHTER deutscher
# Wortlaut (commands/status.py bzw. corrections.py), damit der Test zeigt,
# dass er nicht durchgereicht wird. (id, state, provenance, tool, message,
# deutsch, englisch)
NOTE_CASES = [
    # Wiederholt nur, was Zustand / Cues von / Auto-Cue-Status schon sagen: leer.
    ("bereit", "bereit", None, None, "bereit für Cues", "", ""),
    ("eigene Cues ohne Auto-Cue", "hat_cues", "hand", None, "hat schon 8 Cues", "", ""),
    ("Auto-Cues unveraendert", "hat_cues", "tool", tool("unveraendert"),
     "5 Cues von autocue – unverändert", "", ""),
    ("wartet auf Serato-Beatgrid", "hat_cues", "tool", tool("wartet_auf_serato_grid"),
     "5 Cues von autocue – wartet auf das Beatgrid von Serato", "", ""),
    ("noch nicht geprueft", "ungeprueft", None, None, "", "", ""),
    # Auto-Cues mit Kleinigkeiten (tool.changes nudged / renamed)
    ("leicht verschoben", "hat_cues", "tool", tool("unveraendert", changes=_changes(nudged=2)),
     "5 Cues von autocue – unverändert (nur leicht verschoben)", "nur leicht verschoben", "only nudged"),
    ("verschoben und umbenannt", "hat_cues", "tool",
     tool("unveraendert", changes=_changes(nudged=1, renamed=1)),
     "5 Cues von autocue – unverändert (nur leicht verschoben, umbenannt)",
     "nur leicht verschoben, umbenannt", "only nudged, renamed"),
    # Korrekturen von dir: jede Aenderungsart, Lernbeispiel ja/nein
    ("korrigiert, Lernbeispiel", "hat_cues", "tool",
     tool("korrigiert", label=True, changes=_changes(moved=1, added=2)),
     "5 Cues von autocue – von dir geändert: 1 verschoben, 2 neu",
     "1 verschoben, 2 neu – Lernbeispiel", "1 moved, 2 new – learning example"),
    ("korrigiert, jede Art", "hat_cues", "tool",
     tool("korrigiert", changes=_changes(moved=1, added=1, deleted=3, renamed=2, nudged=4)),
     "5 Cues von autocue – von dir geändert: 1 verschoben, 3 gelöscht, 1 neu, 2 umbenannt – kein "
     "Lernbeispiel (dieselben Takte und Cue-Arten)",
     "1 verschoben, 3 gelöscht, 1 neu, 2 umbenannt – kein Lernbeispiel",
     "1 moved, 3 deleted, 1 new, 2 renamed – not a learning example"),
    ("eigene statt Auto-Cues", "hat_cues", "hand", tool("eigene_cues", label=True),
     "6 Cues, eigene statt der von autocue", "deine Cues statt der Auto-Cues – Lernbeispiel",
     "your own cues instead of the auto cues – learning example"),
    ("eigene statt Auto-Cues, kein Beispiel", "hat_cues", "hand", tool("eigene_cues"),
     "6 Cues, eigene statt der von autocue", "deine Cues statt der Auto-Cues – kein Lernbeispiel",
     "your own cues instead of the auto cues – not a learning example"),
    ("Beatgrid geaendert", "hat_cues", "tool", tool("grid_geaendert"),
     "5 Cues von autocue – Beatgrid in Serato geändert, Cues gleich", "Cues gleich geblieben",
     "cues stayed the same"),
    ("Audio ersetzt", "hat_cues", "hand", tool("audio_ersetzt"), "hat schon 4 Cues",
     "zählt als neuer Track", "counts as a new track"),
    ("Audio nicht lesbar", "hat_cues", "tool", tool("nicht_lesbar"),
     "5 Cues von autocue – nicht lesbar – nächster Durchgang prüft neu",
     "Audio nicht lesbar – nächstes Prüfen versucht es neu",
     "audio unreadable – the next check tries again"),
    # Keine neuen Auto-Cues mehr
    ("von dir geloescht", "schon_bearbeitet", None, tool("entfernt"),
     "Auto-Cues von dir gelöscht – bekommt keine neuen",
     "Auto-Cues von dir gelöscht – bekommt keine neuen", "auto cues deleted by you – gets no new ones"),
    ("zurueckgenommen", "schon_bearbeitet", None, tool("zurueckgenommen"),
     "Auto-Cues zurückgenommen – bekommt keine neuen",
     "Auto-Cues zurückgenommen – bekommt keine neuen", "auto cues taken back – gets no new ones"),
    ("kein Vorschlag des Modells", "schon_bearbeitet", None, None,
     "das Modell hatte hier keine Vorschläge – wird nicht noch einmal versucht",
     "Modell fand keine Cues – kein zweiter Versuch", "the model found no cues – no second try"),
    # Warten, Probleme, nicht bearbeitet
    ("wartet auf Serato", "wartet_auf_serato", None, None, "kein Beatgrid – erst in Serato analysieren",
     "noch kein Beatgrid – in Serato analysieren lassen", "no beatgrid yet – let Serato analyse it"),
    ("fehlt", "fehlt", None, None, "nicht gefunden",
     "nicht gefunden – verschoben oder gelöscht?", "not found – moved or deleted?"),
    ("fehlt, Auto-Cue-Track", "fehlt", None, tool("fehlt"), "nicht gefunden",
     "nicht gefunden – verschoben oder gelöscht?", "not found – moved or deleted?"),
    ("ausserhalb", "ausserhalb", None, None,
     "liegt nicht in der Bibliothek – wird nie automatisch bearbeitet",
     "nicht in der Library – bekommt keine Auto-Cues", "not in the library – gets no auto cues"),
    ("ausgeschlossen", "ausgeschlossen", None, None, "Ordner „Eigenbau“ wird nicht bearbeitet",
     "Ordner „Eigenbau“ wird nicht bearbeitet", "folder “Eigenbau” is left out"),
    ("ausgeschlossen, Ordner klein", "ausgeschlossen", None, None, "Ordner „samples“ wird nicht bearbeitet",
     "Ordner „samples“ wird nicht bearbeitet", "folder “samples” is left out"),
    ("kein MP3", "kein_mp3", None, None, "keine MP3-Datei – Auto-Cue setzt Cues nur in MP3s",
     "keine MP3 – Auto-Cue setzt Cues nur in MP3s", "not an MP3 – Auto-Cue sets cues in MP3s only"),
    # Lesefehler: autocues bekannte Texte uebersetzt, das Detail bleibt
    ("Fehler: verschwunden", "fehler", None, None, "Datei während des Lesens verschwunden",
     "Datei beim Lesen verschwunden", "file vanished while reading"),
    ("Fehler: gesperrt", "fehler", None, None,
     "Datei nicht lesbar: in einem anderen Programm geöffnet oder keine Leserechte",
     "Datei nicht lesbar – in einem anderen Programm offen oder keine Leserechte",
     "file unreadable – open in another program or no read permission"),
    ("Fehler: OS-Text", "fehler", None, None, "Datei nicht lesbar: Invalid argument",
     "Datei nicht lesbar (Invalid argument)", "file unreadable (Invalid argument)"),
    ("Fehler: keine MP3", "fehler", None, None, "keine lesbare MP3-Datei (mp3: no sync)",
     "keine lesbare MP3 (mp3: no sync)", "not a readable MP3 (mp3: no sync)"),
    ("Fehler: keine MP3 ohne Detail", "fehler", None, None, "keine lesbare MP3-Datei",
     "keine lesbare MP3", "not a readable MP3"),
    ("Fehler: Serato-Daten", "fehler", None, tool("nicht_lesbar"),
     "Serato-Daten beschädigt: in Serato neu analysieren (grid: bad header)",
     "Serato-Daten beschädigt – in Serato neu analysieren (grid: bad header)",
     "Serato data damaged – analyse it again in Serato (grid: bad header)"),
    ("Fehler ohne Text", "fehler", None, None, "", "Datei nicht lesbar", "file unreadable"),
]


def _note_row(state, provenance, tool_obj, message, genre="Techno"):
    path = lib("Techno", "A.mp3")
    cues = 0 if state in ("bereit", "wartet_auf_serato", "fehlt", "schon_bearbeitet") else 5
    files = [item(path, state, provenance, cues=cues, tool_obj=tool_obj, message=message)]
    row, = build_rows([export(path, genre=genre)], files, LIB)
    return row


@pytest.mark.parametrize("state,provenance,tool_obj,message,german,english",
                         [case[1:] for case in NOTE_CASES], ids=[case[0] for case in NOTE_CASES])
def test_note_text_is_built_from_the_fields_in_german_and_english(state, provenance, tool_obj, message,
                                                                  german, english):
    """Spalte "Hinweis" (29.11.2026: Uebersetzungen vervollstaendigt):
    im Englischen stand autocues deutscher Text ("bereit für Cues", "von dir
    geändert: 1 verschoben", "Ordner „Eigenbau“ wird nicht bearbeitet").
    Jetzt baut note_text ihn aus den Feldern, zur Zeichenzeit in der Sprache
    der Oberflaeche — leer, wo er nur den Zustand wiederholen wuerde."""
    row = _note_row(state, provenance, tool_obj, message)
    assert rows_mod.note_text(row) == german
    with mock.patch.object(i18n, "_current_language", "en"):
        text = rows_mod.note_text(row)
        assert text == english
        if english:
            _assert_english(text)


def test_note_cases_cover_every_state_tool_status_and_change_kind():
    """Die Tabelle oben deckt jeden Zustand, jeden tool.status und jede
    Aenderungsart des Vertrags ab (contract_autocue_ma.md)."""
    states = {case[1] for case in NOTE_CASES}
    assert states == set(rows_mod.STATE_ORDER)
    statuses = {case[3]["status"] for case in NOTE_CASES if case[3]}
    assert statuses == {"unveraendert", "korrigiert", "eigene_cues", "entfernt", "zurueckgenommen",
                        "grid_geaendert", "audio_ersetzt", "fehlt", "nicht_lesbar",
                        "wartet_auf_serato_grid"}
    kinds = {kind for case in NOTE_CASES if case[3]
             for kind, n in (case[3].get("changes") or {}).items() if n}
    assert kinds == set(rows_mod.CHANGE_KEYS)
    assert {case[2] for case in NOTE_CASES} == {None, "hand", "tool"}


def test_note_text_keeps_an_unknown_error_and_an_unknown_state_as_autocue_wrote_them():
    """Was die Felder nicht sagen koennen, bleibt autocues Text. Ein
    unbekannter Lesefehler steht im Englischen nie nackt deutsch da: "file
    unreadable (<autocues Text>)" (Review 29.11.2026: "Tags nicht lesbar" in der
    englischen Oberflaeche)."""
    odd = _note_row("fehler", None, None, "Tags nicht lesbar")
    new_state = _note_row("ganz_neu", None, None, "ein neuer Zustand von autocue")
    assert rows_mod.note_text(odd) == "Tags nicht lesbar"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert rows_mod.note_text(odd) == "file unreadable (Tags nicht lesbar)"
    for language in ("de", "en"):
        with mock.patch.object(i18n, "_current_language", language):
            assert rows_mod.note_text(new_state) == "ein neuer Zustand von autocue"


def test_excluded_folder_without_autocues_text_comes_from_the_genre_folder():
    row = _note_row("ausgeschlossen", None, None, "", genre="Eigenbau")
    assert rows_mod.note_text(row) == "Ordner „Eigenbau“ wird nicht bearbeitet"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert rows_mod.note_text(row) == "folder “Eigenbau” is left out"
    # Ohne Text und ohne Genre (build_rows nimmt sonst den Ordner): ohne Namen.
    nothing = replace(row, genre="")
    assert rows_mod.note_text(nothing) == "Ordner wird nicht bearbeitet"


def test_already_handled_track_with_cues_claims_nothing_the_fields_do_not_say():
    """schon_bearbeitet MIT Cues und ohne entfernt/zurueckgenommen kommt bei
    autocue nicht vor — dann kein "Modell fand keine Cues"."""
    row = replace(_note_row("schon_bearbeitet", None, tool("unveraendert"), "x"), cues=5)
    assert rows_mod.note_text(row) == "bekommt keine neuen Auto-Cues"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert rows_mod.note_text(row) == "gets no new auto cues"


def test_error_text_for_the_service_log():
    """vorschlag schreibt "Fehler: ..." davor; leer -> der Ersatz des Aufrufers."""
    assert rows_mod.error_text("Fehler: Datei nicht lesbar: Zugriff verweigert") == \
        "Datei nicht lesbar (Zugriff verweigert)"
    assert rows_mod.error_text("Schreiben fehlgeschlagen") == "Schreiben fehlgeschlagen"
    assert rows_mod.error_text(None, "Fehler") == "Fehler"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert rows_mod.error_text("Fehler: Datei während des Lesens verschwunden") == \
            "file vanished while reading"


# Schreib- und Zuruecknehm-Fehler im Wortlaut von autocue/cli.py (_describe,
# plan_write, _propose, _restore, _conflict) und predict.py: (autocues Text,
# Deutsch, Englisch). Review 29.11.2026: im Englischen stand im Log
# "not written – Datei ist schreibgeschützt ...".
WRITE_ERROR_CASES = [
    ("Datei ist schreibgeschützt oder in einem anderen Programm geöffnet – nichts geändert",
     "Datei schreibgeschützt oder in einem anderen Programm offen – nichts geändert",
     "file is read-only or open in another program – nothing changed"),
    ("kein Schreibzugriff auf C:/Music/x.tmp – nichts geändert",
     "kein Schreibzugriff auf C:/Music/x.tmp – nichts geändert",
     "no write access to C:/Music/x.tmp – nothing changed"),
    ("Prüfung nach dem Schreiben fehlgeschlagen, Original zurückgeschrieben: Markers2 weicht ab",
     "Prüfung nach dem Schreiben fehlgeschlagen – Original zurückgeschrieben (Markers2 weicht ab)",
     "check after writing failed – original restored (Markers2 weicht ab)"),
    ("SCHWERWIEGEND: Rückschreiben fehlgeschlagen – die Sicherung bleibt im Sicherungsordner",
     "SCHWERWIEGEND: Rückschreiben fehlgeschlagen – die Sicherung bleibt im Sicherungsordner",
     "SERIOUS: Rückschreiben fehlgeschlagen – the backup stays in the backup folder"),
    ("Dateifehler: No space left on device", "Dateifehler: No space left on device",
     "file error: No space left on device"),
    ("Dateifehler (C:/Music/A (1).mp3.bak): Permission denied",
     "Dateifehler bei C:/Music/A (1).mp3.bak: Permission denied",
     "file error with C:/Music/A (1).mp3.bak: Permission denied"),
    ("Schreiben abgelehnt: Beatgrid passt nicht", "Schreiben abgelehnt (Beatgrid passt nicht)",
     "write refused (Beatgrid passt nicht)"),
    ("Schreiben würde abgelehnt: Beatgrid passt nicht", "Schreiben abgelehnt (Beatgrid passt nicht)",
     "write refused (Beatgrid passt nicht)"),
    ("Vorschlag nicht möglich: ffmpeg exit 1", "Vorschlag nicht möglich (ffmpeg exit 1)",
     "no proposal possible (ffmpeg exit 1)"),
    ("Datei nicht gefunden", "Datei nicht gefunden", "file not found"),
    # zurueck: "  Fehler: ..." bzw. "  nicht wiederhergestellt: ..." (message = line.strip())
    ("Fehler: Datei ist schreibgeschützt oder in einem anderen Programm geöffnet – nichts geändert",
     "Datei schreibgeschützt oder in einem anderen Programm offen – nichts geändert",
     "file is read-only or open in another program – nothing changed"),
    ("nicht wiederhergestellt: autocue hat die Datei danach noch einmal beschrieben (erst die neueren "
     "Sicherungen dieser Datei zurückspielen (neueste zuerst): C:/b/2.json, C:/b/1.json)",
     "autocue hat die Datei danach noch einmal beschrieben – erst die neueren Sicherungen zurückspielen, "
     "neueste zuerst: C:/b/2.json, C:/b/1.json",
     "autocue wrote to the file again later – restore the newer backups first, newest first: "
     "C:/b/2.json, C:/b/1.json"),
]


def _write_error(message):
    """Wie der Dienst nach vorschlag: error_text mit den Ersatztexten in der
    Sprache der Oberflaeche (t() beim Aufruf)."""
    return rows_mod.error_text(message, i18n.t("Fehler"), i18n.t("Schreiben fehlgeschlagen"))


@pytest.mark.parametrize("message,german,english", WRITE_ERROR_CASES,
                         ids=[case[0][:40] for case in WRITE_ERROR_CASES])
def test_error_text_translates_autocues_write_and_undo_errors(message, german, english):
    assert _write_error(message) == german
    with mock.patch.object(i18n, "_current_language", "en"):
        text = _write_error(message)
        assert text == english
        _assert_english(text.replace("Markers2 weicht ab", "").replace("Beatgrid passt nicht", "")
                        .replace("Rückschreiben fehlgeschlagen", ""))


def test_the_fake_autocue_writes_autocues_wording_and_every_error_is_recognised():
    """Der Fake (tests/fake_autocue) schreibt autocues echten Wortlaut, und
    jeder seiner Fehlertexte wird erkannt — im Englischen steht weder in der
    Spalte "Hinweis" noch im Log Deutsch (Review 29.11.2026: der Fake schrieb
    "Tags nicht lesbar", das stand in der englischen Oberflaeche)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_fake_autocue_wording", PROJECT_ROOT / "tests" / "fake_autocue" / "autocue" / "__init__.py")
    fake = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fake)
    messages = [*fake.VORSCHLAG_FAILURES.values(), fake.WRITE_FAILURE]
    with mock.patch.object(i18n, "_current_language", "en"):
        for message in messages:
            text = _write_error(message)
            assert message not in text and "write failed" not in text, (message, text)
            _assert_english(text)
        note = rows_mod.note_text(_note_row("fehler", None, None, fake.STATE_MESSAGES["fehler"]))
        assert note == "not a readable MP3 (mp3: can't sync to MPEG frame)"
        excluded = _note_row("ausgeschlossen", None, None,
                             fake.STATE_MESSAGES["ausgeschlossen"].replace("{folder}", "Eigenbau"), genre="X")
        assert rows_mod.note_text(excluded) == "folder “Eigenbau” is left out"


def test_an_unknown_error_is_never_bare_german_in_english():
    """Ein Text, den error_text nicht kennt: im Deutschen wie autocue ihn
    schreibt, im Englischen mit der Art des Fehlers davor."""
    odd = "nicht wiederhergestellt: Konflikt in Markers2"
    assert _write_error(odd) == "Konflikt in Markers2"
    assert rows_mod.error_text("Tags kaputt", i18n.t("Fehler")) == "Tags kaputt"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert _write_error(odd) == "write failed (Konflikt in Markers2)"
        assert rows_mod.error_text("Tags kaputt", i18n.t("Fehler")) == "Error (Tags kaputt)"
        assert _write_error("") == "Error"


def test_note_text_keeps_our_own_hint_for_non_mp3s():
    row, = build_rows([export(lib("Techno", "A.flac"))], [], LIB)
    assert rows_mod.note_text(row) == "keine MP3 – Auto-Cue setzt Cues nur in MP3s"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert rows_mod.note_text(row) == "not an MP3 – Auto-Cue sets cues in MP3s only"


def test_ready_count_and_paths_with_and_without_a_selection():
    a, b = lib("Techno", "A.mp3"), lib("Techno", "B.mp3")
    c = lib("Techno", "C.mp3")
    rows = build_rows([export(a)], [item(a, "bereit"), item(b, "bereit"), item(c)], LIB)
    keys = {r.name: r.key for r in rows}
    assert ready_count(rows) == 2
    assert ready_count(rows, [keys["A"]]) == 1
    assert ready_count(rows, [keys["C"]]) == 0
    assert ready_count(rows, []) == 0
    assert ready_count(rows, [b]) == 1  # Pfade gehen auch
    assert ready_paths(rows) == [a, b]
    assert ready_paths(rows, [keys["B"], keys["C"]]) == [b]


# ---------------------------------------------------------------------------
# Badges und Texte
# ---------------------------------------------------------------------------

def test_badges_in_german():
    assert rows_mod.state_badge("bereit") == ("bereit", "neu")
    assert rows_mod.state_badge("wartet_auf_serato") == ("wartet auf Serato", "warn")
    assert rows_mod.state_badge("hat_cues") == ("hat Cues", "ok")
    assert rows_mod.state_badge("schon_bearbeitet") == ("schon bearbeitet", "neutral")
    assert rows_mod.state_badge("ausgeschlossen") == ("ausgeschlossen", "neutral")
    assert rows_mod.state_badge("fehlt") == ("fehlt", "bad")
    assert rows_mod.state_badge("kein_mp3") == ("kein MP3", "neutral")
    assert rows_mod.state_badge("fehler") == ("Fehler", "bad")
    assert rows_mod.state_badge("ausserhalb") == ("außerhalb der Library", "neutral")
    assert rows_mod.state_badge("ungeprueft") == ("nicht geprüft", "neutral")

    assert rows_mod.provenance_badge("hand") == ("du", "orange")
    assert rows_mod.provenance_badge("tool") == ("Auto-Cue", "ok")
    assert rows_mod.provenance_badge(None) == ("—", "neutral")

    assert rows_mod.tool_badge("unveraendert") == ("unverändert", "ok")
    assert rows_mod.tool_badge("korrigiert") == ("von dir korrigiert", "orange")
    assert rows_mod.tool_badge("eigene_cues") == ("eigene Cues", "orange")
    assert rows_mod.tool_badge("entfernt") == ("von dir gelöscht", "warn")
    assert rows_mod.tool_badge("zurueckgenommen") == ("zurückgenommen", "neutral")
    assert rows_mod.tool_badge("grid_geaendert") == ("Beatgrid geändert", "warn")
    assert rows_mod.tool_badge("audio_ersetzt") == ("Audio ersetzt", "neutral")
    assert rows_mod.tool_badge("fehlt") == ("fehlt", "bad")
    assert rows_mod.tool_badge("nicht_lesbar") == ("nicht lesbar", "bad")
    assert rows_mod.tool_badge("wartet_auf_serato_grid") == ("wartet auf Beatgrid", "warn")
    assert rows_mod.tool_badge(None) == ("", "neutral")

    assert rows_mod.live_badge("geschrieben") == ("Cues gesetzt", "ok")
    assert rows_mod.live_badge("kein_vorschlag") == ("kein Vorschlag", "neutral")
    assert rows_mod.live_badge("nicht_geschrieben") == ("nicht geschrieben", "neutral")
    assert rows_mod.live_badge("cues_zurueck") == ("zurückgenommen", "ok")
    assert rows_mod.live_badge("schon") == ("schon zurückgenommen", "neutral")
    assert rows_mod.live_badge("identisch") == ("schon zurückgenommen", "neutral")
    assert rows_mod.live_badge("von_dir_geaendert") == ("von dir geändert – bleibt", "orange")
    assert rows_mod.live_badge("wartet_auf_serato") == ("wartet auf Serato", "warn")
    assert rows_mod.live_badge("fehler") == ("Fehler", "bad")

    assert rows_mod.origin_text("musicautomate") == "MusicAutomate"
    assert rows_mod.origin_text("cli") == "Befehlszeile"
    assert rows_mod.origin_text("backfill") == "nachgetragen"
    assert rows_mod.origin_text(None) == "—"


@pytest.mark.parametrize("func", [rows_mod.state_badge, rows_mod.provenance_badge,
                                  rows_mod.tool_badge, rows_mod.live_badge])
def test_unknown_values_fall_back_to_the_raw_value_and_neutral(func):
    assert func("ganz_neu") == ("ganz_neu", "neutral")
    assert func(7) == ("7", "neutral")


def test_unknown_origin_is_shown_raw():
    assert rows_mod.origin_text("demo") == "demo"


GERMAN_WORDS = ("bereit", "wartet", "Analyse", "hat Cues", "bearbeitet", "ausgeschlossen", "fehlt",
                "kein ", "Fehler", "außerhalb", "geprüft", "gesetzt", "Vorschlag", "geschrieben",
                "zurück", "geändert", "bleibt", "unverändert", "korrigiert", "eigene", "gelöscht",
                "ersetzt", "lesbar", "Befehlszeile", "nachgetragen", "Alle", "Probleme", "dir ",
                "exportiert", "nur mit", "Lauf ", "Läufen")


def _assert_english(text):
    for word in GERMAN_WORDS:
        assert word not in text, (word, text)


def test_badges_and_texts_in_english():
    states = list(rows_mod.STATE_ORDER)
    tools = ["unveraendert", "korrigiert", "eigene_cues", "entfernt", "zurueckgenommen",
             "grid_geaendert", "audio_ersetzt", "fehlt", "nicht_lesbar", "wartet_auf_serato_grid"]
    live = ["geschrieben", "kein_vorschlag", "nicht_geschrieben", "cues_zurueck", "identisch", "schon",
            "von_dir_geaendert"]
    with mock.patch.object(i18n, "_current_language", "en"):
        texts = [rows_mod.state_badge(s)[0] for s in states]
        texts += [rows_mod.tool_badge(s)[0] for s in tools]
        texts += [rows_mod.live_badge(s)[0] for s in live]
        texts += [rows_mod.provenance_badge(p)[0] for p in ("hand", "tool")]
        texts += [rows_mod.origin_text(o) for o in ("musicautomate", "cli", "backfill")]
        texts += [rows_mod.filter_label(key) for key, _ in FILTERS]
        texts.append(summary_text(_filter_rows()))
        texts.append(summary_text(_filter_rows()[:1]))
        texts.append(build_rows([export(lib("Techno", "A.flac"))], [], LIB)[0].message)
        choices = run_choices([{"run": "20261122-021324", "finished_at": "2026-11-22T01:13:24+00:00",
                                "origin": "cli", "written": 8, "undoable": 8}])
        texts += [choices[0].label, choices[0].tooltip]
        for text in texts:
            assert text, texts
            _assert_english(text)
        # Wortlaut wie im i18n-Block "Auto-Cue: Modul".
        assert rows_mod.state_badge("wartet_auf_serato")[0] == "waiting for Serato"
        assert rows_mod.tool_badge("korrigiert")[0] == "corrected by you"
        assert rows_mod.origin_text("cli") == "command line"
        assert rows_mod.origin_text("backfill") == "backfilled"
        assert rows_mod.state_badge("fehlt")[0] == "missing"
        assert rows_mod.provenance_badge("tool")[0] == "Auto-Cue"
        assert choices[0].label.endswith("· command line · 8 written, 8 can be taken back")


def test_display_time_follows_the_language_and_shows_utc_locally():
    assert display_time("2026-11-21T03:04:00") == "21.11.2026 03:04"
    assert display_time(None) == display_time("") == "—"
    assert display_time("kaputt") == "kaputt"
    utc = "2026-11-21T10:18:00+00:00"
    local = datetime.fromisoformat(utc).astimezone().replace(tzinfo=None)
    assert display_time(utc) == f"{local:%d.%m.%Y %H:%M}"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert display_time("2026-11-21T03:04:00") == "2026-11-21 03:04"


# ---------------------------------------------------------------------------
# Laeufe
# ---------------------------------------------------------------------------

def run(run_id, finished_at, origin="cli", written=8, undoable=8):
    return {"run": run_id, "finished_at": finished_at, "origin": origin, "written": written,
            "undoable": undoable}


def test_run_choices_labels_enabled_and_default():
    runs = [
        run("20261121-041530", "2026-11-21T04:16:00", "backfill", 120, 119),
        run("20261122-030000", "2026-11-22T03:00:00", "musicautomate", 3, 0),
        run("20261122-021324", "2026-11-22T02:13:00", "cli", 8, 8),
        run("20261121-033344", "2026-11-21T03:33:44", "backfill", 4, 4),
    ]
    choices = run_choices(runs)
    assert [c.run_id for c in choices] == ["20261122-030000", "20261122-021324", "20261121-041530",
                                           "20261121-033344"]
    assert [c.label for c in choices] == [
        "22.11.2026 03:00 · MusicAutomate · 3 geschrieben, 0 zurücknehmbar",
        "22.11.2026 02:13 · Befehlszeile · 8 geschrieben, 8 zurücknehmbar",
        "21.11.2026 04:16 · nachgetragen · 120 geschrieben, 119 zurücknehmbar",
        "21.11.2026 03:33 · nachgetragen · 4 geschrieben, 4 zurücknehmbar",
    ]
    assert [c.enabled for c in choices] == [False, True, True, True]
    assert [c.is_default for c in choices] == [False, True, False, False]
    assert choices[1].tooltip == "Lauf 20261122-021324"
    assert (choices[1].written, choices[1].undoable, choices[1].origin) == (8, 8, "cli")
    assert choices[1].when == datetime(2026, 11, 22, 2, 13)
    assert rows_mod.default_run(runs) == "20261122-021324"


def test_run_choices_without_runs_or_without_anything_to_undo():
    assert run_choices([]) == [] and run_choices(()) == [] and run_choices(None) == []
    assert rows_mod.default_run([]) is None
    nothing = run_choices([run("20261122-021324", "2026-11-22T02:13:00", undoable=0)])
    assert [(c.enabled, c.is_default) for c in nothing] == [(False, False)]
    assert rows_mod.default_run([run("20261122-021324", "2026-11-22T02:13:00", undoable=0)]) is None


def test_run_choices_show_utc_in_local_time():
    finished = "2026-11-22T01:13:24+00:00"
    local = datetime.fromisoformat(finished).astimezone().replace(tzinfo=None)
    (choice,) = run_choices([run("20261122-011324", finished)])
    assert choice.label.startswith(f"{local:%d.%m.%Y} {local:%H:%M} · Befehlszeile")
    assert choice.when == local


def test_run_choices_skip_runs_without_id_and_duplicates_and_use_the_id_as_time():
    runs = [
        {"finished_at": "2026-11-22T02:13:00", "undoable": 3},
        "kaputt",
        run("20261120-101500", None, written=2, undoable=1),
        run("20261120-101500", "2026-11-25T00:00:00", written=9, undoable=9),
        {"run": "ohne-zeit", "origin": None, "written": "x", "undoable": None},
    ]
    choices = run_choices(runs)
    assert [c.run_id for c in choices] == ["20261120-101500", "ohne-zeit"]
    assert choices[0].label == "20.11.2026 10:15 · Befehlszeile · 2 geschrieben, 1 zurücknehmbar"
    assert choices[1].label == "ohne-zeit · — · 0 geschrieben, 0 zurücknehmbar"
    assert (choices[1].enabled, choices[1].when) == (False, None)
    assert isinstance(choices[0], RunChoice)


# ---------------------------------------------------------------------------
# Leicht: der Import zieht nichts Schweres nach
# ---------------------------------------------------------------------------

def test_import_is_light_in_a_fresh_interpreter():
    code = (
        "import json, sys\n"
        "before = set(sys.modules)\n"
        "import musicautomate.core.autocue_rows\n"
        "new = sorted(set(sys.modules) - before)\n"
        "third = sorted({n.split('.')[0] for n in new\n"
        "                if 'site-packages' in (getattr(sys.modules[n], '__file__', None) or '').replace('\\\\', '/').lower()\n"
        "                and n.split('.')[0] not in ('PySide6', 'shiboken6')})\n"
        "print(json.dumps({'new': new, 'third': third}))\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(PROJECT_ROOT), site.getusersitepackages(),
                                                    env.get("PYTHONPATH", "")) if p)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         cwd=str(PROJECT_ROOT), env=env,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert out.returncode == 0, out.stderr
    loaded = json.loads(out.stdout.strip().splitlines()[-1])
    assert loaded["third"] == []
    heavy = ("asyncio", "concurrent.futures", "http.server", "socketserver", "multiprocessing",
             "sqlite3", "unittest", "musicautomate.core.config", "musicautomate.core.export_history",
             "musicautomate.gui")
    assert [n for n in loaded["new"] if any(n == h or n.startswith(h + ".") for h in heavy)] == []
