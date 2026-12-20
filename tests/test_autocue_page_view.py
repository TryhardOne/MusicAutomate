"""Modul Auto-Cue: page_view (core/autocue_view, 11/2026) — Snapshot -> PageView.

* Knoepfe, tabellarisch: Cues setzen frei/gesperrt mit jedem Grund im
  Tooltip (Serato laeuft, unbekannt, kein Modell, nichts bereit, in Arbeit,
  Fehler, Sperre, noch kein Status), die Auswahl-Beschriftung, Zurücknehmen
  nur mit zuruecknehmbarem Lauf und Serato zu, Stop nur waehrend eines Laufs,
  Prüfen gesperrt waehrend einer Pruefung, Jetzt lernen.
* Chips fuer jeden Serato-/Modell-/Lern-Zustand; "geprüft" mit Datum, wenn
  nicht heute, "prüft …" waehrend einer Pruefung.
* Leere Ansicht: deaktiviert, nicht gestartet, nicht
  verfuegbar (Prüfen bleibt bedienbar).
* snapshot_from_status fuellt runs/model_version/model_created; ohne runs
  bleiben die vorigen. Positions-Aufrufe des Snapshots bleiben gueltig.
* Englisch: kein deutsches Wort in einem Text von page_view.
"""

from dataclasses import fields, replace
from datetime import datetime
from unittest import mock

import pytest

from musicautomate.core import autocue_view as view
from musicautomate.core import i18n
from musicautomate.core.autocue_view import Button, Chip, Snapshot, page_view, snapshot_from_status

NOW = datetime(2026, 11, 21, 15, 0, 0)

WRITE_ALL_TIP = "Setzt Cues in alle bereiten Tracks (Serato-Analyse da, noch keine Cues)."
WRITE_SEL_TIP = "Setzt Cues nur in die ausgewählten bereiten Tracks."
SERATO_TIP = "Erst Serato schließen"
UNKNOWN_TIP = "Auto-Cue kann nicht prüfen, ob Serato läuft"
NO_MODEL_TIP = "kein Modell gefunden"
NOTHING_TIP = "Keine Tracks bereit – erst in Serato importieren und analysieren lassen."
BUSY_TIP = "Auto-Cue arbeitet gerade …"
ERROR_TIP = "Fehler – Details im Log"
LOCK_TIP = "Auto-Cue läuft schon in einem anderen Fenster – später erneut."
CHECKING = "Auto-Cue prüft …"
# Sagt VOR dem Klick, dass zurueckgenommene Tracks nie wieder Auto-Cues
# bekommen (autocue: schon_bearbeitet, MusicAutomate gibt nie --erneut;
# Review 29.11.2026).
UNDO_TIP = ("Nimmt die Auto-Cues eines Laufs zurück. Tracks, die du in Serato geändert hast, bleiben so. "
            "Zurückgenommene Tracks bekommen keine Auto-Cues mehr.")
NOTHING_TO_UNDO = "Nichts zurückzunehmen."
STOP_TIP = "Hält Auto-Cue nach dem aktuellen Track an."
CHECK_TIP = "Prüft jetzt, welche Tracks Cues bekommen können."
LEARN_TIP = "Lernt aus deinen Korrekturen – läuft im Hintergrund (ca. 1 Stunde)."


@pytest.fixture(autouse=True)
def _german():
    with mock.patch.object(i18n, "_current_language", "de"):
        yield


def a_run(run_id="20261122-021324", finished_at="2026-11-21T02:13:00", origin="cli", written=8,
          undoable=8):
    return {"run": run_id, "finished_at": finished_at, "origin": origin, "written": written,
            "undoable": undoable}


def snap(**kw):
    """Snapshot mit Status von heute 14:00, verfuegbar, Serato zu, Modell da,
    5 bereit, ein zuruecknehmbarer Lauf, Klick-Modus."""
    base = dict(enabled=True, available=True, reason="ok", serato_running=False,
                checked_at="2026-11-21T14:00:00", auto_write=False, auto_learn=True, ready=5,
                model_version="werk-20261116", model_created="2026-11-16T02:00:00",
                runs=(a_run(),))
    base.update(kw)
    return Snapshot(**base)


def pv(**kw):
    selected = kw.pop("selected_ready", 0)
    return page_view(snap(**kw), selected_ready=selected, now=NOW)


# ---------------------------------------------------------------------------
# Cues setzen
# ---------------------------------------------------------------------------

WRITE_CASES = [
    ("frei", {}, Button("write", "Cues setzen (5)", True, WRITE_ALL_TIP)),
    ("auto_modus", dict(auto_write=True), Button("write", "Cues setzen (5)", True, WRITE_ALL_TIP)),
    ("pruefung_laeuft", dict(checking=True), Button("write", "Cues setzen (5)", True, WRITE_ALL_TIP)),
    ("abbruch_ist_kein_fehler", dict(reason="abgebrochen", error="abgebrochen"),
     Button("write", "Cues setzen (5)", True, WRITE_ALL_TIP)),
    ("serato_laeuft", dict(serato_running=True), Button("write", "Cues setzen (5)", False, SERATO_TIP)),
    ("serato_unbekannt", dict(serato_running=None), Button("write", "Cues setzen (5)", False, UNKNOWN_TIP)),
    ("serato_lauf_abgelehnt", dict(reason="serato_laeuft", error="x"),
     Button("write", "Cues setzen (5)", False, SERATO_TIP)),
    ("kein_modell", dict(model_available=False), Button("write", "Cues setzen (5)", False, NO_MODEL_TIP)),
    ("modell_fehlte_beim_lauf", dict(reason="kein_modell", error="x"),
     Button("write", "Cues setzen (5)", False, NO_MODEL_TIP)),
    ("ohne_modell_hilft_serato_schliessen_nicht", dict(model_available=False, serato_running=True),
     Button("write", "Cues setzen (5)", False, NO_MODEL_TIP)),
    ("nichts_bereit", dict(ready=0), Button("write", "Cues setzen", False, NOTHING_TIP)),
    ("setzt_gerade", dict(writing=(3, 10)), Button("write", "Cues setzen (5)", False, BUSY_TIP)),
    ("nimmt_gerade_zurueck", dict(undoing=(1, 2)), Button("write", "Cues setzen (5)", False, BUSY_TIP)),
    ("fehler", dict(reason="fehler", error="Traceback ..."),
     Button("write", "Cues setzen (5)", False, ERROR_TIP)),
    ("ledger_fehler", dict(reason="ledger_fehler", error="kaputt"),
     Button("write", "Cues setzen (5)", False, ERROR_TIP)),
    ("sperre", dict(reason="sperre_belegt", error="x"), Button("write", "Cues setzen (5)", False, LOCK_TIP)),
    ("noch_kein_status", dict(checked_at=None), Button("write", "Cues setzen (5)", False, CHECKING)),
    ("vorpruefung_offen", dict(available=False, reason=""), Button("write", "Cues setzen (5)", False, CHECKING)),
]


@pytest.mark.parametrize("fields,button", [c[1:] for c in WRITE_CASES], ids=[c[0] for c in WRITE_CASES])
def test_write_button(fields, button):
    assert pv(**fields).write == button


def test_write_follows_the_selection():
    view_ = pv(selected_ready=2)
    assert view_.write == Button("write", "Auswahl: Cues setzen (2)", True, WRITE_SEL_TIP)
    blocked = pv(selected_ready=2, serato_running=True)
    assert blocked.write == Button("write", "Auswahl: Cues setzen (2)", False, SERATO_TIP)
    # Eine Auswahl ohne bereite Tracks (selected_ready 0) setzt alle bereiten.
    assert pv(selected_ready=0).write.label == "Cues setzen (5)"
    assert pv(selected_ready=1, ready=0).write == Button("write", "Auswahl: Cues setzen (1)", True,
                                                          WRITE_SEL_TIP)


def test_write_label_singular_count():
    assert pv(ready=1).write.label == "Cues setzen (1)"


# ---------------------------------------------------------------------------
# Zuruecknehmen, Stop, Pruefen, Lernen
# ---------------------------------------------------------------------------

UNDO_CASES = [
    ("frei", {}, True, UNDO_TIP),
    ("ohne_modell_geht", dict(model_available=False), True, UNDO_TIP),
    ("auch_aeltere_laeufe", dict(runs=(a_run(undoable=0), a_run("20261121-041530", undoable=119))),
     True, UNDO_TIP),
    ("keine_laeufe", dict(runs=()), False, NOTHING_TO_UNDO),
    ("nichts_mehr_zurueckzunehmen", dict(runs=(a_run(undoable=0),)), False, NOTHING_TO_UNDO),
    ("lauf_ohne_id", dict(runs=({"undoable": 3},)), False, NOTHING_TO_UNDO),
    ("serato_laeuft", dict(serato_running=True), False, SERATO_TIP),
    ("serato_unbekannt", dict(serato_running=None), False, UNKNOWN_TIP),
    ("setzt_gerade", dict(writing=(1, 5)), False, BUSY_TIP),
    ("nimmt_gerade_zurueck", dict(undoing=(1, 5)), False, BUSY_TIP),
]


@pytest.mark.parametrize("fields,enabled,tooltip", [c[1:] for c in UNDO_CASES],
                         ids=[c[0] for c in UNDO_CASES])
def test_undo_button(fields, enabled, tooltip):
    assert pv(**fields).undo == Button("undo", "Zurücknehmen", enabled, tooltip)


def test_stop_only_while_writing_or_undoing():
    assert pv().stop == Button("stop", "Stop", False, STOP_TIP)
    assert pv(writing=(0, 0)).stop == Button("stop", "Stop", True, STOP_TIP)
    assert pv(undoing=(2, 8)).stop.enabled is True
    # Auch wenn die Ansicht leer ist: anhalten geht.
    assert pv(available=False, reason="ordner_fehlt", writing=(1, 3)).stop.enabled is True
    assert view.ACTION_STOP == "stop"


def test_check_is_disabled_while_checking():
    assert pv().check == Button("retry", "Prüfen", True, CHECK_TIP)
    assert pv(checking=True).check == Button("retry", "Prüfen", False, CHECK_TIP)
    assert pv(writing=(1, 3)).check.enabled is True


def test_learn_button():
    due = {"state": "bereit", "trusted_new": 120, "threshold": 100, "due": True, "pid": None, "last": None}
    learn = Button("learn", "Jetzt lernen", True, LEARN_TIP)
    # Faellig, automatisches Lernen aus: sichtbar — auch neben bereiten Tracks.
    assert pv(learning=due, auto_learn=False).learn == learn
    assert pv(learning=due, auto_learn=False, ready=0).learn == learn
    assert pv(learning=due, auto_learn=True).learn is None
    assert pv(learning=dict(due, due=False), auto_learn=False).learn is None
    assert pv(learning=dict(due, state="laeuft"), auto_learn=False).learn is None
    assert pv(learning={"state": "nicht_verfuegbar"}, auto_learn=False).learn is None
    assert pv(learning=due, auto_learn=False, serato_running=True).learn == Button(
        "learn", "Jetzt lernen", False, SERATO_TIP)
    assert pv(learning=due, auto_learn=False, writing=(1, 2)).learn == Button(
        "learn", "Jetzt lernen", False, BUSY_TIP)
    assert pv(learning=due, auto_learn=False, checked_at=None).learn is None


def test_progress_and_busy_kind():
    assert (pv().progress, pv().busy_kind) == (None, "")
    assert (pv(writing=(3, 10)).progress, pv(writing=(3, 10)).busy_kind) == ((3, 10), "write")
    assert (pv(undoing=(1, 4)).progress, pv(undoing=(1, 4)).busy_kind) == ((1, 4), "undo")
    assert pv(writing=("x",)).progress == (0, 0)


def test_status_text_and_tone_come_from_strip_view():
    assert (pv().status_text, pv().tone) == ("Auto-Cue: 5 Tracks bereit für Cues.", "normal")
    running = pv(serato_running=True)
    assert (running.status_text, running.tone) == (
        "Serato läuft – zum Setzen der Cues erst Serato schließen.", "warn")
    busy = pv(writing=(3, 10))
    assert (busy.status_text, busy.tone) == ("Auto-Cue setzt Cues … 3/10", "busy")
    for fields in (dict(), dict(serato_running=True), dict(ready=0, waiting=3), dict(reason="fehler", error="x")):
        s = snap(**fields)
        assert page_view(s, now=NOW).status_text == view.strip_view(s, NOW).text


# ---------------------------------------------------------------------------
# Chips
# ---------------------------------------------------------------------------

def chips(**kw):
    return {c.key: c for c in pv(**kw).chips}


def test_chips_come_in_a_fixed_order():
    assert [c.key for c in pv().chips] == list(view.CHIP_ORDER)
    assert view.CHIP_ORDER == ("serato", "model", "learning", "checked")


@pytest.mark.parametrize("fields,chip", [
    (dict(serato_running=False), Chip("Serato geschlossen", "ok")),
    (dict(serato_running=True), Chip("Serato läuft", "warn",
                                     "Cues werden erst gesetzt, wenn Serato geschlossen ist.")),
    (dict(serato_running=None), Chip("Serato: unbekannt", "bad", UNKNOWN_TIP)),
    (dict(serato_running=None, checked_at=None), Chip("Serato: wird geprüft …", "neutral")),
])
def test_serato_chip(fields, chip):
    assert chips(**fields)["serato"] == chip


@pytest.mark.parametrize("fields,chip", [
    ({}, Chip("Modell werk-20261116", "neutral", "erstellt 16.11.2026")),
    (dict(model_created=None), Chip("Modell werk-20261116", "neutral")),
    (dict(model_version=None), Chip("Modell vorhanden", "neutral", "erstellt 16.11.2026")),
    (dict(model_available=False), Chip("kein Modell", "bad")),
    (dict(reason="kein_modell", error="x"), Chip("kein Modell", "bad")),
    (dict(checked_at=None), Chip("Modell: wird geprüft …", "neutral")),
])
def test_model_chip(fields, chip):
    assert chips(**fields)["model"] == chip


def _learning(state="bereit", **kw):
    return {"state": state, "trusted_new": 40, "threshold": 100, "due": False, "pid": None,
            "last": None, **kw}


@pytest.mark.parametrize("learning,chip", [
    ({"state": "nicht_verfuegbar"}, Chip("Lernen: noch nicht verfügbar", "neutral")),
    ({}, Chip("Lernen: noch nicht verfügbar", "neutral")),
    (_learning("laeuft"), Chip("lernt gerade", "ok", "Lernt gerade im Hintergrund (ca. 1 Stunde)")),
    (_learning("fehler"), Chip("Lernen fehlgeschlagen", "bad", "Lernen fehlgeschlagen – Details im Log")),
    (_learning(last={"finished_at": "2026-11-20T03:00:00", "result": "fehler"}),
     Chip("Lernen fehlgeschlagen", "bad", "Lernen fehlgeschlagen – Details im Log")),
    (_learning(last={"finished_at": "2026-11-01T03:00:00", "result": "fehler"}),
     Chip("Lernen: 40 von 100", "neutral", "Lernen: 40 von 100 neuen Beispielen")),
    (_learning("pausiert", due=True), Chip("Lernen pausiert", "neutral")),
    (_learning(trusted_new=120, due=True), Chip("Lernen fällig", "warn", "Lernen fällig: 120 neue Beispiele")),
    (_learning(trusted_new=0, due=True), Chip("Lernen fällig", "warn")),
    (_learning(), Chip("Lernen: 40 von 100", "neutral", "Lernen: 40 von 100 neuen Beispielen")),
    (_learning(threshold=None, trusted_new=0), Chip("Lernen: 0 von 150", "neutral",
                                                     "Lernen: 0 von 150 neuen Beispielen")),
])
def test_learning_chip(learning, chip):
    assert chips(learning=learning, learn_threshold=150)["learning"] == chip


def test_checked_chip_shows_the_date_when_not_today():
    assert chips()["checked"] == Chip("geprüft 14:00", "neutral")
    assert chips(checked_at="2026-11-20T23:59:00")["checked"] == Chip("geprüft 20.11.2026 23:59", "neutral")
    assert chips(checking=True)["checked"] == Chip("prüft …", "neutral")
    assert chips(checked_at=None)["checked"] == Chip("prüft …", "neutral")
    utc = "2026-11-21T13:00:00+00:00"
    local = datetime.fromisoformat(utc).astimezone().replace(tzinfo=None)
    expected = (f"geprüft {local:%H:%M}" if local.date() == NOW.date()
                else f"geprüft {local:%d.%m.%Y} {local:%H:%M}")
    assert chips(checked_at=utc)["checked"].text == expected


def test_chip_equality_ignores_the_key():
    assert Chip("a", "ok", key="serato") == Chip("a", "ok")


# ---------------------------------------------------------------------------
# Leere Ansicht
# ---------------------------------------------------------------------------

def _assert_all_disabled(result):
    assert [b.enabled for b in (result.check, result.write, result.undo, result.stop)] == [False] * 4
    assert result.learn is None and result.chips == ()


def test_not_started_shows_the_start_text():
    result = page_view(Snapshot(), now=NOW)
    assert (result.show_table, result.empty_text, result.status_text) == (False, "Auto-Cue startet …", "")
    _assert_all_disabled(result)
    assert result.write.tooltip == "Auto-Cue startet …"


@pytest.mark.parametrize("fields,text", [
    # Seit 04.12.2026 mit Einstieg in die Einrichtung; fuer ein
    # bekanntes ALTES autocue (features ()) der bisherige Text.
    (dict(enabled=False, available=False, reason="deaktiviert"),
     "Auto-Cue ist noch nicht eingerichtet oder ausgeschaltet."),
    (dict(enabled=False, available=False, reason="deaktiviert", features=()),
     "Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue."),
    (dict(enabled=False, reason="ok"),
     "Auto-Cue ist ausgeschaltet – einschalten unter Einstellungen ▸ Auto-Cue."),
])
def test_hidden_states_show_an_explanation(fields, text):
    result = pv(**fields)
    assert (result.show_table, result.empty_text, result.status_text) == (False, text, "")
    _assert_all_disabled(result)


@pytest.mark.parametrize("fields,text", [
    (dict(available=False, reason="ordner_fehlt", autocue_dir=r"D:\Tools\autocue"),
     r"Auto-Cue nicht verfügbar: autocue-Ordner nicht gefunden (D:\Tools\autocue)"),
    (dict(available=False, reason="kein_python"), "Auto-Cue nicht verfügbar: kein Python für autocue gefunden"),
    (dict(available=False, reason="nicht_verfuegbar"),
     "Auto-Cue nicht verfügbar: autocue-Version passt nicht – autocue aktualisieren"),
    (dict(reason="maschine_nicht_freigegeben", error="Exit 7", features=()),  # altes autocue
     "Auto-Cue nicht verfügbar: dieser Rechner ist für autocue nicht freigegeben"),
    (dict(available=False, reason="fehler"), "Auto-Cue nicht verfügbar: Fehler – Details im Log"),
])
def test_unavailable_hides_the_table_but_keeps_pruefen(fields, text):
    result = pv(**fields)
    assert (result.show_table, result.empty_text, result.status_text, result.tone) == (False, text, text, "warn")
    assert result.check.enabled is True
    assert result.write == Button("write", "Cues setzen (5)", False, text)
    assert (result.undo.enabled, result.stop.enabled, result.learn, result.chips) == (False, False, None, ())


def test_unavailable_while_checking_again():
    result = pv(available=False, reason="ordner_fehlt", checking=True)
    assert (result.show_table, result.empty_text) == (False, CHECKING)
    assert result.check.enabled is False


def test_open_preflight_shows_the_table():
    result = pv(available=False, reason="", checked_at=None)
    assert (result.show_table, result.empty_text, result.status_text) == (True, "", CHECKING)
    assert len(result.chips) == 4


# ---------------------------------------------------------------------------
# Snapshot: runs, model_version, model_created
# ---------------------------------------------------------------------------

def status_doc(**fields):
    doc = {
        "schema": "autocue-ma/1", "format": "autocue-status/1", "reason": "ok", "exit": 0,
        "time": "2026-11-21T14:00:00",
        "model": {"available": True, "version": "werk-20261116", "created": "2026-11-16T02:00:00",
                  "warning": None},
        "serato": {"running": False, "processes": []},
        "files": [], "counts": {"bereit": 2},
        "runs": [
            a_run("20261121-111714", "2026-11-21T11:18:00", "backfill", 70, 70),
            a_run("20261122-021324", "2026-11-22T02:13:00", "cli", 8, 8),
            a_run("20261120-213000", "2026-11-20T21:30:00", "musicautomate", 47, 45),
        ],
        "learning": {"state": "nicht_verfuegbar"},
    }
    doc.update(fields)
    return doc


def test_snapshot_from_status_fills_runs_and_the_model():
    s = snapshot_from_status(status_doc(), prev=Snapshot(enabled=True), now=NOW)
    assert [r["run"] for r in s.runs] == ["20261122-021324", "20261121-111714", "20261120-213000"]
    assert s.runs[0] == a_run("20261122-021324", "2026-11-22T02:13:00", "cli", 8, 8)
    assert s.last_run["run"] == "20261120-213000"  # last_run bleibt der juengste MA-Lauf
    assert (s.model_version, s.model_created) == ("werk-20261116", "2026-11-16T02:00:00")
    assert isinstance(s.runs, tuple)


def test_runs_are_copies():
    doc = status_doc()
    s = snapshot_from_status(doc, prev=Snapshot(enabled=True), now=NOW)
    doc["runs"][0]["undoable"] = 0
    assert {r["run"]: r["undoable"] for r in s.runs}["20261121-111714"] == 70


def test_a_document_without_runs_or_model_keeps_the_previous_values():
    prev = snapshot_from_status(status_doc(), prev=Snapshot(enabled=True), now=NOW)
    doc = status_doc()
    del doc["runs"], doc["model"]
    s = snapshot_from_status(doc, prev=prev, now=NOW)
    assert s.runs == prev.runs
    assert (s.model_version, s.model_created) == ("werk-20261116", "2026-11-16T02:00:00")
    # Eine leere Liste ist eine Antwort: keine Laeufe mehr.
    assert snapshot_from_status(status_doc(runs=[]), prev=prev, now=NOW).runs == ()


def test_a_model_without_version_clears_it():
    prev = snapshot_from_status(status_doc(), prev=Snapshot(enabled=True), now=NOW)
    s = snapshot_from_status(status_doc(model={"available": False, "version": None, "created": None}),
                             prev=prev, now=NOW)
    assert (s.model_available, s.model_version, s.model_created) == (False, None, None)


def test_failures_keep_the_runs():
    prev = snapshot_from_status(status_doc(), prev=Snapshot(enabled=True), now=NOW)
    failed = view.snapshot_failed(prev, "sperre_belegt", "x")
    assert failed.runs == prev.runs and failed.model_version == "werk-20261116"


def test_run_menu_and_undo_button_agree():
    from musicautomate.core import autocue_rows
    s = snapshot_from_status(status_doc(), prev=Snapshot(enabled=True), now=NOW)
    assert page_view(s, now=NOW).undo.enabled is True
    assert autocue_rows.default_run(s.runs) == "20261122-021324"
    none_left = replace(s, runs=tuple(dict(r, undoable=0) for r in s.runs))
    assert page_view(none_left, now=NOW).undo.enabled is False
    assert autocue_rows.default_run(none_left.runs) is None


def test_positional_construction_still_works():
    s = Snapshot(True, True, "ok", False, False, None, None, 0, 4, 0, True, None, 0,
                 {"state": "nicht_verfuegbar"}, False, True, None, 80, "2026-11-21T14:00:00")
    assert (s.runs, s.model_version, s.model_created) == ((), None, None)
    assert page_view(s, now=NOW).write == Button("write", "Cues setzen (4)", True, WRITE_ALL_TIP)
    assert [f.name for f in fields(Snapshot)][-7:] == ["runs", "model_version", "model_created",
                                                        "features", "setup", "library_dir", "model_named"]


# ---------------------------------------------------------------------------
# Englisch
# ---------------------------------------------------------------------------

GERMAN_WORDS = ("Prüf", "prüf", "geprüft", "Cues setzen", "Auswahl", "Zurück", "zurück", "Nichts",
                "läuft", "geschlossen", "unbekannt", "Modell", "erstellt", "Lernen", "lernt", "fällig",
                "fehlgeschlagen", "pausiert", "verfügbar", "ausgeschaltet", "startet", "Rechner",
                "Keine", "arbeitet", "Hält", "bereit", "Setzt", "Erst ", "schließen", "Fehler")

ENGLISH_SAMPLES = [
    {}, dict(selected_ready=2), dict(ready=0), dict(serato_running=True), dict(serato_running=None),
    dict(serato_running=None, checked_at=None), dict(model_available=False), dict(model_version=None),
    dict(writing=(3, 10)), dict(undoing=(1, 2)), dict(checking=True), dict(runs=()),
    dict(reason="fehler", error="x"), dict(reason="sperre_belegt", error="x"),
    dict(checked_at="2026-11-20T10:00:00"),
    dict(learning=_learning("laeuft")), dict(learning=_learning("fehler")),
    dict(learning=_learning("pausiert")), dict(learning=_learning(trusted_new=120, due=True), auto_learn=False),
    dict(learning=_learning()), dict(learning={"state": "nicht_verfuegbar"}),
    dict(enabled=False, available=False, reason="deaktiviert"),
    dict(available=False, reason="maschine_nicht_freigegeben", error="x"),
    dict(available=False, reason="ordner_fehlt", autocue_dir="D:/autocue"),
]


def test_every_page_view_text_is_english():
    with mock.patch.object(i18n, "_current_language", "en"):
        results = [pv(**dict(fields)) for fields in ENGLISH_SAMPLES]
        results.append(page_view(Snapshot(), now=NOW))
        for result in results:
            texts = [result.empty_text, result.status_text]
            buttons = [result.check, result.write, result.undo, result.stop]
            if result.learn is not None:
                buttons.append(result.learn)
            texts += [x for b in buttons for x in (b.label, b.tooltip)]
            texts += [x for c in result.chips for x in (c.text, c.tooltip)]
            for text in texts:
                for german in GERMAN_WORDS:
                    assert german not in text, (german, text)
        # Wortlaut wie im i18n-Block "Auto-Cue: Modul".
        assert pv().write.label == "Set cues (5)"
        assert pv(selected_ready=2).write.label == "Selection: set cues (2)"
        assert pv().check.label == "Check"
        assert pv().undo.label == "Take back"
        assert pv(checked_at="2026-11-20T10:00:00").chips[3].text.endswith("2026-11-20 10:00")
