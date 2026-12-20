"""Auto-Cue-Leiste (core/autocue_view, 11/2026): Snapshot -> StripView.

* strip_view, tabellarisch: ein Fall je Regel (deutsch), Einzahl/Mehrzahl,
  Obergrenze, Serato unbekannt (None) = laeuft, gesperrte Knoepfe mit
  Tooltip, Datum/Uhrzeit im Entfernen-Knopf, der Lern-Zusatz (fehlt, solange
  learning.state "nicht_verfuegbar" ist).
* snapshot_from_status gegen ein Dokument nach dem Vertrag "autocue-ma/1"
  (counts, runs, durchgang.new_corrections, learning, model, serato) und
  gegen BridgeResults ohne Dokument; einmal echt gegen das Fake-autocue
  (tests/fake_autocue) ueber die Bruecke — kein Test startet das echte
  autocue, alle Dateien liegen in tmp_path.
* i18n-Paritaet: jeder t()-String der Auto-Cue-Module (Modul Auto-Cue,
  Zeilenmodell, Ansicht, Dienst — und die Auto-Cue-Zeilen von
  Einstellungen/Export-Seite/MainWindow) hat ein englisches Mapping mit
  denselben Platzhaltern, das sich vom deutschen unterscheidet (Ausnahmen:
  SAME_IN_BOTH, z.B. "Auto-Cue", "Track"). Dazu app-weit: kein fester
  t()-String der ganzen App ohne _EN-Eintrag.
"""

import ast
import json
import os
import re
import site
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_view as view
from musicautomate.core import i18n
from musicautomate.core.autocue_view import Button, Snapshot, snapshot_from_status, strip_view

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
NOW = datetime(2026, 11, 21, 15, 0, 0)

UNDO_TIP = ("Tracks, die du in Serato schon geändert hast, bleiben so. "
            "Entfernte Auto-Cues werden nicht noch einmal vorgeschlagen.")
WRITE_TIP = "Setzt Cues in die Tracks, die eine Serato-Analyse und noch keine Cues haben."
LEARN_TIP = "Lernt aus deinen Korrekturen – läuft im Hintergrund (ca. 1 Stunde)."
WRITE = Button("write", "Cues jetzt setzen", True, WRITE_TIP)
WRITE_SERATO = Button("write", "Cues jetzt setzen", False, "Erst Serato schließen")
UNKNOWN_TIP = "Auto-Cue kann nicht prüfen, ob Serato läuft"
WRITE_UNKNOWN = Button("write", "Cues jetzt setzen", False, UNKNOWN_TIP)
UNKNOWN_CLICK = "Auto-Cue kann nicht prüfen, ob Serato läuft – bitte später erneut."
UNKNOWN_AUTO = "Auto-Cue kann nicht prüfen, ob Serato läuft – Cues werden erst gesetzt, wenn das wieder geht."
RETRY = Button("retry", "Erneut prüfen", True, "")
LEARN = Button("learn", "Jetzt lernen", True, LEARN_TIP)
UNDO_20 = Button("undo", "Auto-Cues vom 20.11.2026 entfernen", True, UNDO_TIP)
UNDO_20_SERATO = Button("undo", "Auto-Cues vom 20.11.2026 entfernen", False,
                        "Erst Serato schließen\n" + UNDO_TIP)
WAIT_3 = ("Auto-Cue: 3 Tracks warten auf die Serato-Analyse – in Serato importieren "
          "und analysieren lassen.")
NOTHING = "Auto-Cue: nichts zu tun."


@pytest.fixture(autouse=True)
def _german():
    with mock.patch.object(i18n, "_current_language", "de"):
        yield


def snap(**kw):
    """Snapshot mit Status, verfuegbar, Serato zu, Klick-Modus."""
    base = dict(enabled=True, available=True, reason="ok", serato_running=False,
                checked_at="2026-11-21T14:00:00", auto_write=False, auto_learn=True)
    base.update(kw)
    return Snapshot(**base)


def ma_run(written=47, undoable=47, finished_at="2026-11-20T21:30:00", origin="musicautomate",
           run="20261120-213000"):
    return {"run": run, "finished_at": finished_at, "origin": origin, "written": written,
            "undoable": undoable}


def learning(state="bereit", **kw):
    return {"state": state, "trusted_new": 0, "threshold": 100, "due": False, "pid": None,
            "last": None, **kw}


# ---------------------------------------------------------------------------
# strip_view: eine Zeile je Regel
# ---------------------------------------------------------------------------

# (id, Snapshot-Felder, Text, primary, secondary, tone)
CASES = [
    # 1. unsichtbar
    ("aus", dict(enabled=False), "", None, None, "normal"),
    ("deaktiviert", dict(reason="deaktiviert", available=False), "", None, None, "normal"),
    # 2. nicht verfuegbar
    ("ordner_fehlt", dict(available=False, reason="ordner_fehlt", autocue_dir=r"D:\Tools\autocue"),
     r"Auto-Cue nicht verfügbar: autocue-Ordner nicht gefunden (D:\Tools\autocue)", RETRY, None, "warn"),
    # leer = das mitgelieferte autocue (04.12.2026)
    ("ordner_leer", dict(available=False, reason="ordner_fehlt"),
     f"Auto-Cue nicht verfügbar: mitgeliefertes autocue fehlt ({bridge.BUNDLED_DIR})", RETRY, None, "warn"),
    ("kein_python", dict(available=False, reason="kein_python"),
     "Auto-Cue nicht verfügbar: kein Python für autocue gefunden", RETRY, None, "warn"),
    ("autocue_zu_alt", dict(available=False, reason="nicht_verfuegbar"),
     "Auto-Cue nicht verfügbar: autocue-Version passt nicht – autocue aktualisieren", RETRY, None, "warn"),
    ("version", dict(available=False, reason="version"),
     "Auto-Cue nicht verfügbar: autocue-Version passt nicht – autocue aktualisieren", RETRY, None, "warn"),
    # features=(): ein ALTES autocue (das neue: tests/test_autocue_view_setup.py)
    ("maschine", dict(reason="maschine_nicht_freigegeben", error="Exit 7", features=()),
     "Auto-Cue nicht verfügbar: dieser Rechner ist für autocue nicht freigegeben", RETRY, None, "warn"),
    ("unbekannter_grund", dict(available=False, reason="fehler"),
     "Auto-Cue nicht verfügbar: Fehler – Details im Log", RETRY, None, "warn"),
    ("nicht_verfuegbar_prueft", dict(available=False, reason="ordner_fehlt", checking=True),
     "Auto-Cue prüft …", None, None, "busy"),
    ("vorpruefung_offen", dict(available=False, reason=""), "Auto-Cue prüft …", None, None, "busy"),
    # 3./4. setzt / entfernt gerade
    ("setzt", dict(writing=(3, 70), ready=70, last_run=ma_run()),
     "Auto-Cue setzt Cues … 3/70", None, None, "busy"),
    ("setzt_ohne_zahl", dict(writing=(0, 0)), "Auto-Cue setzt Cues …", None, None, "busy"),
    ("entfernt", dict(undoing=(2, 5), last_run=ma_run()),
     "Auto-Cue nimmt Auto-Cues zurück … 2/5", None, None, "busy"),
    # 5. Fehler des letzten Auftrags
    ("fehler", dict(reason="fehler", error="Traceback ...", ready=3, last_run=ma_run()),
     "Auto-Cue: Fehler – Details im Log.", RETRY, None, "error"),
    ("zeitlimit", dict(reason="zeitlimit", error="antwortete nicht"),
     "Auto-Cue: Fehler – Details im Log.", RETRY, None, "error"),
    ("sperre", dict(reason="sperre_belegt", error="Sperre"),
     "Auto-Cue läuft schon in einem anderen Fenster – später erneut.", RETRY, None, "warn"),
    ("fehler_prueft", dict(reason="fehler", error="x", checking=True),
     "Auto-Cue prüft …", None, None, "busy"),
    ("abbruch_ist_kein_fehler", dict(reason="abgebrochen", error="abgebrochen"),
     NOTHING, None, None, "normal"),
    ("fehler_serato", dict(reason="serato_laeuft", error="Serato", ready=3),
     "Serato läuft – zum Setzen der Cues erst Serato schließen.", WRITE_SERATO, None, "warn"),
    # 6. noch kein Status
    ("kein_status", dict(checked_at=None, checking=True), "Auto-Cue prüft …", None, None, "busy"),
    ("kein_status_ohne_lauf", dict(checked_at=None, ready=5), "Auto-Cue prüft …", None, None, "busy"),
    # 7. kein Modell
    ("kein_modell", dict(model_available=False, ready=3, last_run=ma_run()),
     "Auto-Cue nicht verfügbar: kein Modell gefunden",
     Button("write", "Cues jetzt setzen", False, "Auto-Cue nicht verfügbar: kein Modell gefunden"),
     UNDO_20, "warn"),
    ("kein_modell_nichts_bereit", dict(model_available=False),
     "Auto-Cue nicht verfügbar: kein Modell gefunden", None, None, "warn"),
    ("kein_modell_fehler", dict(reason="kein_modell", error="Exit 4", ready=2),
     "Auto-Cue nicht verfügbar: kein Modell gefunden",
     Button("write", "Cues jetzt setzen", False, "Auto-Cue nicht verfügbar: kein Modell gefunden"),
     None, "warn"),
    # 8. Serato laeuft und Tracks bereit
    ("serato_auto", dict(serato_running=True, ready=3, auto_write=True),
     "Serato läuft – 3 Tracks bekommen ihre Cues, sobald Serato geschlossen ist.", None, None, "normal"),
    ("serato_auto_einer", dict(serato_running=True, ready=1, auto_write=True),
     "Serato läuft – 1 Track bekommt seine Cues, sobald Serato geschlossen ist.", None, None, "normal"),
    ("serato_klick", dict(serato_running=True, ready=3, last_run=ma_run()),
     "Serato läuft – zum Setzen der Cues erst Serato schließen.", WRITE_SERATO, UNDO_20_SERATO, "warn"),
    # unbekannt (beide Pruefungen gescheitert): gesperrt, aber eigener Text —
    # "Serato schliessen" hilft da nicht (Review 11/2026)
    ("serato_unbekannt_klick", dict(serato_running=None, ready=3), UNKNOWN_CLICK, WRITE_UNKNOWN, None, "warn"),
    ("serato_unbekannt_auto", dict(serato_running=None, ready=2, auto_write=True), UNKNOWN_AUTO, None, None, "warn"),
    ("serato_unbekannt_undo", dict(serato_running=None, ready=1, last_run=ma_run()), UNKNOWN_CLICK, WRITE_UNKNOWN,
     Button("undo", "Auto-Cues vom 20.11.2026 entfernen", False, UNKNOWN_TIP + "\n" + UNDO_TIP), "warn"),
    ("serato_auto_ueber_grenze", dict(serato_running=True, ready=81, auto_write=True),
     "Serato läuft – zum Setzen der Cues erst Serato schließen.", WRITE_SERATO, None, "warn"),
    # 9. mehr als die Obergrenze (nur automatisch)
    ("ueber_grenze", dict(ready=81, auto_write=True),
     "Auto-Cue: 81 Tracks bereit – mehr als 80 auf einmal, bitte per Klick setzen.", WRITE, None, "warn"),
    ("eigene_grenze", dict(ready=11, auto_write=True, cap=10),
     "Auto-Cue: 11 Tracks bereit – mehr als 10 auf einmal, bitte per Klick setzen.", WRITE, None, "warn"),
    ("genau_grenze", dict(ready=80, auto_write=True),
     "Auto-Cue: 80 Tracks bereit – die Cues werden gleich gesetzt.", None, None, "normal"),
    ("ueber_grenze_klick", dict(ready=81), "Auto-Cue: 81 Tracks bereit für Cues.", WRITE, None, "normal"),
    # 10. bereit
    ("bereit_klick", dict(ready=5, last_run=ma_run()),
     "Auto-Cue: 5 Tracks bereit für Cues.", WRITE, UNDO_20, "normal"),
    ("bereit_klick_einer", dict(ready=1), "Auto-Cue: 1 Track bereit für Cues.", WRITE, None, "normal"),
    ("bereit_auto", dict(ready=5, auto_write=True),
     "Auto-Cue: 5 Tracks bereit – die Cues werden gleich gesetzt.", None, None, "normal"),
    ("bereit_auto_einer", dict(ready=1, auto_write=True),
     "Auto-Cue: 1 Track bereit – die Cues werden gleich gesetzt.", None, None, "normal"),
    ("bereit_vor_wartend", dict(ready=2, waiting=3), "Auto-Cue: 2 Tracks bereit für Cues.", WRITE, None, "normal"),
    # 11. wartet auf die Serato-Analyse
    ("wartet", dict(waiting=3, last_run=ma_run()), WAIT_3, None, UNDO_20, "normal"),
    ("wartet_einer", dict(waiting=1),
     "Auto-Cue: 1 Track wartet auf die Serato-Analyse – in Serato importieren und analysieren lassen.",
     None, None, "normal"),
    ("wartet_serato_laeuft", dict(waiting=3, serato_running=True), WAIT_3, None, None, "normal"),
    # 12. letzter Lauf in den letzten 7 Tagen
    ("letzter_lauf", dict(last_run=ma_run()),
     "Auto-Cue: 47 Tracks haben am 20.11.2026 um 21:30 Cues bekommen.", None, UNDO_20, "normal"),
    ("letzter_lauf_einer", dict(last_run=ma_run(written=1, undoable=1)),
     "Auto-Cue: 1 Track hat am 20.11.2026 um 21:30 Cues bekommen.", None, UNDO_20, "normal"),
    ("letzter_lauf_serato", dict(last_run=ma_run(), serato_running=True),
     "Auto-Cue: 47 Tracks haben am 20.11.2026 um 21:30 Cues bekommen.", None, UNDO_20_SERATO, "normal"),
    ("letzter_lauf_nichts_zurueck", dict(last_run=ma_run(undoable=0)),
     "Auto-Cue: 47 Tracks haben am 20.11.2026 um 21:30 Cues bekommen.", None, None, "normal"),
    ("lauf_genau_7_tage", dict(last_run=ma_run(finished_at="2026-11-14T15:00:00")),
     "Auto-Cue: 47 Tracks haben am 14.11.2026 um 15:00 Cues bekommen.", None,
     Button("undo", "Auto-Cues vom 14.11.2026 entfernen", True, UNDO_TIP), "normal"),
    # 13. nichts zu tun (Lauf zu alt: Text weg, Entfernen bleibt)
    ("alter_lauf", dict(last_run=ma_run(finished_at="2026-11-13T09:05:00")),
     NOTHING, None, Button("undo", "Auto-Cues vom 13.11.2026 entfernen", True, UNDO_TIP), "normal"),
    ("lauf_aus_id", dict(last_run=ma_run(finished_at=None, run="20261119-070809")),
     "Auto-Cue: 47 Tracks haben am 19.11.2026 um 07:08 Cues bekommen.", None,
     Button("undo", "Auto-Cues vom 19.11.2026 entfernen", True, UNDO_TIP), "normal"),
    ("lauf_ohne_zeit", dict(last_run=ma_run(finished_at="kaputt", run="lauf-x")),
     NOTHING, None, Button("undo", "Auto-Cues des letzten Laufs entfernen", True, UNDO_TIP), "normal"),
    ("nichts", dict(), NOTHING, None, None, "normal"),
]


@pytest.mark.parametrize("fields, text, primary, secondary, tone",
                         [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_strip_view_rules(fields, text, primary, secondary, tone):
    result = strip_view(snap(**fields), NOW)
    assert result.visible is bool(text)
    assert result.text == text
    assert result.primary == primary
    assert result.secondary == secondary
    assert result.tone == tone


def test_fresh_snapshot_is_hidden():
    # Test-Schalter MUSICAUTOMATE_NO_AUTOCUE: der Dienst startet nie, die
    # Leiste behaelt den Anfangszustand.
    assert strip_view(Snapshot(), NOW) == view.HIDDEN
    assert view.HIDDEN.visible is False and view.HIDDEN.buttons == []


def test_spec_field_order_still_works_positionally():
    s = Snapshot(True, True, "ok", False, False, None, None, 0, 4, 0, True, None, 0,
                 {"state": "nicht_verfuegbar"}, False, True, None, 80, "2026-11-21T14:00:00")
    assert strip_view(s, NOW).text == "Auto-Cue: 4 Tracks bereit für Cues."


def test_buttons_property_lists_primary_then_secondary():
    result = strip_view(snap(ready=2, last_run=ma_run()), NOW)
    assert [b.action for b in result.buttons] == ["write", "undo"]


def test_utc_times_are_shown_in_local_time():
    finished = "2026-11-20T20:30:00+00:00"
    local = datetime.fromisoformat(finished).astimezone().replace(tzinfo=None)
    result = strip_view(snap(last_run=ma_run(finished_at=finished)), NOW)
    assert result.text == (f"Auto-Cue: 47 Tracks haben am {local:%d.%m.%Y} um {local:%H:%M} "
                           "Cues bekommen.")
    assert result.secondary.label == f"Auto-Cues vom {local:%d.%m.%Y} entfernen"


def test_now_with_timezone_is_accepted():
    aware = NOW.astimezone(timezone.utc)
    assert strip_view(snap(last_run=ma_run()), aware).text.startswith("Auto-Cue: 47 Tracks haben am")


def test_cli_and_old_runs_do_not_count_as_last_ma_run():
    runs = [ma_run(origin="cli", finished_at="2026-11-21T11:17:14", run="20261121-111714"),
            ma_run(written=13, finished_at="2026-11-18T10:00:00", run="20261118-100000"),
            ma_run(written=9, finished_at="2026-11-19T10:00:00", run="20261119-100000"),
            ma_run(origin="backfill", finished_at="2026-11-20T10:00:00", run="20261120-100000")]
    assert view.last_ma_run(runs)["run"] == "20261119-100000"
    assert view.last_ma_run([ma_run(origin="cli")]) is None
    assert view.last_ma_run(None) is None


def test_strip_view_survives_odd_values():
    odd = snap(ready="7", waiting=-3, learning=["kein", "dict"], last_run={"run": 5, "undoable": "x"},
               corrections_new=None, cap=0)
    assert strip_view(odd, NOW).text == NOTHING
    assert strip_view(snap(writing=("a", None)), NOW).text == "Auto-Cue setzt Cues …"
    assert strip_view(snap(learning={"state": 3}), NOW).text == NOTHING


# ---------------------------------------------------------------------------
# Lern-Zusatz hinter " · "
# ---------------------------------------------------------------------------

RECENT = "2026-11-20T03:00:00"
OLD = "2026-11-10T03:00:00"

SEGMENTS = [
    ("korrekturen", dict(corrections_new=2), "2 Korrekturen von dir gefunden"),
    ("korrektur_einzeln", dict(corrections_new=1), "1 Korrektur von dir gefunden"),
    ("korrekturen_vor_lernen", dict(corrections_new=2, learning=learning("laeuft")),
     "2 Korrekturen von dir gefunden"),
    ("korrekturen_frisch", dict(corrections_new=3, corrections_at="2026-11-20T16:00:00"),
     "3 Korrekturen von dir gefunden"),
    ("korrekturen_alt", dict(corrections_new=3, corrections_at="2026-11-20T14:59:00",
                             learning=learning(trusted_new=5)), "Lernen: 5 von 100 neuen Beispielen"),
    ("korrekturen_ohne_lernen", dict(corrections_new=2, learning={"state": "nicht_verfuegbar"}),
     "2 Korrekturen von dir gefunden"),
    ("lernen_fehlt", dict(learning={"state": "nicht_verfuegbar", "trusted_new": 50}), ""),
    ("lernen_ohne_zustand", dict(learning={}), ""),
    ("laeuft", dict(learning=learning("laeuft", trusted_new=120)), "Lernt gerade im Hintergrund (ca. 1 Stunde)"),
    ("uebernommen", dict(learning=learning("fertig", last={"finished_at": RECENT, "result": "uebernommen"})),
     "Neues Modell übernommen"),
    ("abgelehnt", dict(learning=learning("fertig", last={"finished_at": RECENT, "result": "abgelehnt"})),
     "Neues Modell war nicht besser – das bisherige bleibt"),
    ("nicht_besser", dict(learning=learning("bereit", last={"finished_at": RECENT, "result": "nicht_besser"})),
     "Neues Modell war nicht besser – das bisherige bleibt"),
    ("ergebnis_alt", dict(learning=learning("bereit", trusted_new=12,
                                            last={"finished_at": OLD, "result": "uebernommen"})),
     "Lernen: 12 von 100 neuen Beispielen"),
    ("ergebnis_ohne_zeit", dict(learning=learning("fertig", last={"result": "uebernommen"})),
     "Neues Modell übernommen"),
    ("fehler_zustand", dict(learning=learning("fehler")), "Lernen fehlgeschlagen – Details im Log"),
    ("fehler_ergebnis", dict(learning=learning("fertig", last={"finished_at": RECENT, "result": "fehler"})),
     "Lernen fehlgeschlagen – Details im Log"),
    ("abgebrochen", dict(learning=learning("bereit", trusted_new=7,
                                           last={"finished_at": RECENT, "result": "abgebrochen"})),
     "Lernen: 7 von 100 neuen Beispielen"),
    ("pausiert", dict(learning=learning("pausiert", trusted_new=7)), "Lernen pausiert"),
    ("beispiele", dict(learning=learning(trusted_new=37)), "Lernen: 37 von 100 neuen Beispielen"),
    # faellig: kein "120 von 100" (Review 11/2026)
    ("faellig", dict(learning=learning(trusted_new=120, due=True)), "Lernen fällig: 120 neue Beispiele"),
    ("faellig_auto", dict(auto_learn=True, learning=learning(trusted_new=130, threshold=100, due=True)),
     "Lernen fällig: 130 neue Beispiele"),
    ("schwelle_aus_einstellung", dict(learning={"state": "bereit", "trusted_new": 37}, learn_threshold=150),
     "Lernen: 37 von 150 neuen Beispielen"),
    ("keine_beispiele", dict(learning=learning(trusted_new=0)), ""),
]


@pytest.mark.parametrize("fields, segment", [c[1:] for c in SEGMENTS], ids=[c[0] for c in SEGMENTS])
def test_learning_segment(fields, segment):
    result = strip_view(snap(**fields), NOW)
    assert result.text == (NOTHING + " · " + segment if segment else NOTHING)


def test_learning_failure_raises_a_normal_tone_to_warn():
    failed = learning("fehler")
    assert strip_view(snap(learning=failed), NOW).tone == "warn"
    assert strip_view(snap(learning=failed, writing=(1, 2)), NOW).tone == "busy"
    assert strip_view(snap(learning=failed, reason="fehler", error="x"), NOW).tone == "error"


def test_segment_follows_the_main_text_but_not_when_unavailable():
    assert strip_view(snap(ready=3, learning=learning("laeuft")), NOW).text == \
        "Auto-Cue: 3 Tracks bereit für Cues. · Lernt gerade im Hintergrund (ca. 1 Stunde)"
    assert strip_view(snap(writing=(1, 4), corrections_new=1), NOW).text == \
        "Auto-Cue setzt Cues … 1/4 · 1 Korrektur von dir gefunden"
    unavailable = snap(available=False, reason="ordner_fehlt", learning=learning("laeuft"))
    assert " · " not in strip_view(unavailable, NOW).text
    no_status = snap(checked_at=None, corrections_new=2)
    assert strip_view(no_status, NOW).text == "Auto-Cue prüft …"


LEARN_CASES = [
    ("faellig_klick", dict(learning=learning(due=True, trusted_new=120)), LEARN),
    ("faellig_auto", dict(auto_learn=True, learning=learning(due=True, trusted_new=120)), None),
    ("faellig_serato", dict(serato_running=True, learning=learning(due=True, trusted_new=120)),
     Button("learn", "Jetzt lernen", False, "Erst Serato schließen")),
    ("faellig_serato_unbekannt", dict(serato_running=None, learning=learning(due=True)),
     Button("learn", "Jetzt lernen", False, UNKNOWN_TIP)),
    ("laeuft_schon", dict(learning=learning("laeuft", due=True)), None),
    ("nicht_faellig", dict(learning=learning(due=False, trusted_new=40)), None),
    ("nicht_verfuegbar", dict(learning={"state": "nicht_verfuegbar", "due": True}), None),
    ("setzen_geht_vor", dict(ready=3, learning=learning(due=True)), WRITE),
    ("fehler_geht_vor", dict(reason="fehler", error="x", learning=learning(due=True)), RETRY),
    ("nicht_beim_setzen", dict(writing=(1, 3), learning=learning(due=True)), None),
]


@pytest.mark.parametrize("fields, primary", [c[1:] for c in LEARN_CASES], ids=[c[0] for c in LEARN_CASES])
def test_learn_button(fields, primary):
    assert strip_view(snap(**{"auto_learn": False, **fields}), NOW).primary == primary


# ---------------------------------------------------------------------------
# Sprache
# ---------------------------------------------------------------------------

def test_english_texts_and_iso_dates():
    with mock.patch.object(i18n, "_current_language", "en"):
        ready = strip_view(snap(ready=5, last_run=ma_run()), NOW)
        assert ready.text == "Auto-Cue: 5 tracks ready for cues."
        assert ready.primary.label == "Set cues now"
        assert ready.secondary.label == "Remove auto cues from 2026-11-20"
        assert ready.secondary.tooltip == ("Tracks you have already changed in Serato stay as they are. "
                                           "Removed auto cues are not proposed again.")
        done = strip_view(snap(last_run=ma_run(), learning=learning(trusted_new=3)), NOW)
        assert done.text == "Auto-Cue: 47 tracks got cues on 2026-11-20 at 21:30. · Learning: 3 of 100 new examples"
        assert strip_view(snap(serato_running=True, ready=1), NOW).primary.tooltip == "Close Serato first"
        unknown = strip_view(snap(serato_running=None, ready=1), NOW)
        assert unknown.primary.tooltip == "Auto-Cue cannot check whether Serato is running"
        assert unknown.text == "Auto-Cue cannot check whether Serato is running – please try again later."
        due = strip_view(snap(learning=learning(due=True, trusted_new=120)), NOW)
        assert due.text == "Auto-Cue: nothing to do. · Learning due: 120 new examples"
        missing = strip_view(snap(available=False, reason="ordner_fehlt", autocue_dir="D:/a"), NOW)
        assert missing.text == "Auto-Cue not available: autocue folder not found (D:/a)"
        assert missing.primary.label == "Check again"


def test_format_date_follows_the_language():
    day = datetime(2026, 3, 7, 8, 5)
    assert view.format_date(day) == "07.03.2026"
    assert view.format_time(day) == "08:05"
    with mock.patch.object(i18n, "_current_language", "en"):
        assert view.format_date(day) == "2026-03-07"


@pytest.mark.parametrize("reason, text", [
    ("ordner_fehlt", f"mitgeliefertes autocue fehlt ({bridge.BUNDLED_DIR})"),
    ("kein_python", "kein Python für autocue gefunden"),
    ("besitzer_fehlt", "Besitzerdatei fehlt – alter autocue-Ordner bleibt aus"),
    ("nicht_verfuegbar", "autocue-Version passt nicht – autocue aktualisieren"),
    ("version", "autocue-Version passt nicht – autocue aktualisieren"),
    ("maschine_nicht_freigegeben", "dieser Rechner ist für autocue nicht freigegeben"),
    ("kein_modell", "kein Modell gefunden"),
    ("ledger_fehler", "Fehler – Details im Log"),
    ("irgendwas", "Fehler – Details im Log"),
])
def test_reason_text(reason, text):
    assert view.reason_text(reason) == text


def test_a_missing_owner_file_makes_auto_cue_unavailable():
    """besitzer_fehlt (Besitzerdatei 20.12.2026): wie ordner_fehlt "nicht verfuegbar", nicht versteckt."""
    assert bridge.BESITZER_FEHLT in view.UNAVAILABLE_REASONS
    assert bridge.BESITZER_FEHLT not in view.HIDDEN_REASONS


# ---------------------------------------------------------------------------
# snapshot_from_status
# ---------------------------------------------------------------------------

def status_doc(**fields):
    """status-Dokument wie im Vertrag "autocue-ma/1" (status --durchgang)."""
    lib = "C:/Users/test/Music/Library/Techno/"
    doc = {
        "schema": "autocue-ma/1", "format": "autocue-status/1", "reason": "ok", "exit": 0,
        "time": "2026-11-21T14:00:00", "host": "STUDIOPC", "state_dir": "C:/x/autocue",
        "model": {"available": True, "version": "werk-20261116", "created": "2026-11-16T02:00:00",
                  "warning": None},
        "serato": {"running": False, "processes": []},
        "files": [
            {"path": lib + "A - Ready.mp3", "exists": True, "state": "bereit", "grid": True, "cues": 0,
             "provenance": None, "tool": None, "message": "bereit für Cues"},
            {"path": lib + "B - Wait.mp3", "exists": True, "state": "wartet_auf_serato", "grid": False,
             "cues": 0, "provenance": None, "tool": None, "message": "wartet auf die Serato-Analyse"},
        ],
        "counts": {"bereit": 3, "wartet_auf_serato": 2, "hat_cues": 4, "schon_bearbeitet": 1},
        "runs": [
            {"run": "20261121-111714", "finished_at": "2026-11-21T11:17:14", "origin": "cli",
             "written": 70, "undoable": 70},
            {"run": "20261120-213000", "finished_at": "2026-11-20T21:30:00", "origin": "musicautomate",
             "written": 47, "undoable": 45},
            {"run": "20261023-180000", "finished_at": "2026-10-23T18:00:00", "origin": "musicautomate",
             "written": 13, "undoable": 13},
        ],
        "durchgang": {
            "tracks": 130, "by_status": {"unveraendert": 125, "korrigiert": 2},
            "labels": 2,
            "new_corrections": [
                {"path": lib + "C.mp3", "status": "korrigiert", "detected_at": "2026-11-21T14:00:00",
                 "changes": {"moved": 1}},
                {"path": lib + "D.mp3", "status": "entfernt", "detected_at": "2026-11-21T14:00:00",
                 "changes": {"deleted": 5}},
                {"path": lib + "E.mp3", "status": "eigene_cues", "detected_at": "2026-11-21T14:00:00",
                 "changes": {}},
                {"path": lib + "F.mp3", "status": "zurueckgenommen", "detected_at": "2026-11-21T14:00:00",
                 "changes": {}},
                {"path": lib + "G.mp3", "status": "fehlt", "detected_at": "2026-11-21T14:00:00",
                 "changes": {}},
                {"path": lib + "H.mp3", "status": "audio_ersetzt", "detected_at": "2026-11-21T14:00:00",
                 "changes": {}},
            ],
        },
        "learning": {"state": "bereit", "trusted_new": 12, "threshold": 100, "due": False,
                     "pid": None, "last": None},
        "unbekanntes_feld": {"wird": "ignoriert"},
    }
    doc.update(fields)
    return doc


CFG = {"autocue_auto_write": False, "autocue_auto_learn": True, "autocue_learn_threshold": 100,
       "autocue_dir": "C:/Tools/autocue"}


def test_snapshot_from_a_contract_status_document():
    prev = Snapshot(enabled=True, checking=True)
    s = snapshot_from_status(status_doc(), prev=prev, cfg=CFG, not_mp3=4, now=NOW)
    assert (s.enabled, s.available, s.reason, s.error, s.checking) == (True, True, "ok", None, False)
    assert (s.ready, s.waiting, s.not_mp3) == (3, 2, 4)
    assert s.model_available is True and s.serato_running is False
    assert s.last_run == {"run": "20261120-213000", "finished_at": "2026-11-20T21:30:00",
                          "origin": "musicautomate", "written": 47, "undoable": 45}
    assert s.corrections_new == 3  # korrigiert, entfernt, eigene_cues — nicht zurueckgenommen/fehlt/audio_ersetzt
    assert s.corrections_at == "2026-11-21T14:00:00"
    assert s.learning == {"state": "bereit", "trusted_new": 12, "threshold": 100, "due": False,
                          "pid": None, "last": None}
    assert s.checked_at == "2026-11-21T14:00:00"
    assert s.autocue_dir == "C:/Tools/autocue"
    result = strip_view(s, NOW)
    assert result.text == "Auto-Cue: 3 Tracks bereit für Cues. · 3 Korrekturen von dir gefunden"
    assert result.primary == WRITE
    assert result.secondary == UNDO_20


def test_snapshot_from_a_bridge_result_with_document():
    result = bridge.BridgeResult(True, "ok", 0, status_doc())
    s = snapshot_from_status(result, prev=Snapshot(), cfg=CFG)
    assert (s.ready, s.waiting, s.corrections_new) == (3, 2, 3)
    assert s.enabled and s.available


def test_snapshot_takes_settings_from_cfg():
    cfg = {"autocue_auto_write": True, "autocue_auto_learn": False, "autocue_learn_threshold": 150,
           "autocue_dir": "D:/autocue"}
    s = snapshot_from_status(status_doc(learning={"state": "bereit", "trusted_new": 9}),
                             prev=Snapshot(), cfg=cfg)
    assert (s.auto_write, s.auto_learn, s.learn_threshold, s.autocue_dir) == (True, False, 150, "D:/autocue")
    assert strip_view(s, NOW).text == ("Auto-Cue: 3 Tracks bereit – die Cues werden gleich gesetzt. · "
                                       "3 Korrekturen von dir gefunden")

    class Cfg:  # wie core.config.Config: get(key, default)
        def get(self, key, default=None):
            return {"autocue_auto_write": True}.get(key, default)

    assert snapshot_from_status(status_doc(), prev=Snapshot(), cfg=Cfg()).auto_write is True
    keep = snapshot_from_status(status_doc(), prev=Snapshot(auto_write=True, learn_threshold=77))
    assert (keep.auto_write, keep.learn_threshold) == (True, 77)


def test_counts_come_from_files_when_the_document_has_none():
    doc = status_doc()
    del doc["counts"]
    s = snapshot_from_status(doc, prev=Snapshot())
    assert (s.ready, s.waiting) == (1, 1)


def test_missing_fields_keep_the_previous_values():
    prev = snap(last_run=ma_run(), corrections_new=2, corrections_at="2026-11-21T13:00:00",
                learning=learning(trusted_new=5), not_mp3=6, serato_running=True, model_available=False)
    doc = status_doc()
    for key in ("runs", "durchgang", "learning", "model", "serato", "time"):
        del doc[key]
    s = snapshot_from_status(doc, prev=prev, now=NOW)
    assert s.last_run == prev.last_run
    assert (s.corrections_new, s.corrections_at) == (2, "2026-11-21T13:00:00")
    assert s.learning == prev.learning
    assert s.not_mp3 == 6
    assert s.serato_running is True and s.model_available is False
    assert s.checked_at == "2026-11-21T15:00:00"


def test_a_pass_without_new_corrections_keeps_the_last_ones():
    prev = snap(corrections_new=2, corrections_at="2026-11-21T13:00:00")
    doc = status_doc(durchgang={"tracks": 3, "by_status": {}, "labels": 0, "new_corrections": []})
    s = snapshot_from_status(doc, prev=prev)
    assert (s.corrections_new, s.corrections_at) == (2, "2026-11-21T13:00:00")
    only_undo = status_doc(durchgang={"new_corrections": [{"path": "x", "status": "zurueckgenommen"}]})
    assert snapshot_from_status(only_undo, prev=Snapshot()).corrections_new == 0


def test_runs_without_a_musicautomate_run_clear_last_run():
    s = snapshot_from_status(status_doc(runs=[ma_run(origin="cli")]), prev=snap(last_run=ma_run()))
    assert s.last_run is None
    assert snapshot_from_status(status_doc(runs=[]), prev=snap(last_run=ma_run())).last_run is None


def test_learning_not_available_in_the_document_omits_the_segment():
    s = snapshot_from_status(status_doc(learning={"state": "nicht_verfuegbar"}, durchgang=None),
                             prev=Snapshot(), now=NOW)
    assert s.learning == {"state": "nicht_verfuegbar"}
    assert strip_view(s, NOW).text == "Auto-Cue: 3 Tracks bereit für Cues."


def test_model_missing_and_serato_running_from_the_document():
    doc = status_doc(model={"available": False, "version": None}, serato={"running": True})
    s = snapshot_from_status(doc, prev=Snapshot())
    assert s.model_available is False and s.serato_running is True
    assert strip_view(s, NOW).text.startswith("Auto-Cue nicht verfügbar: kein Modell gefunden")


def test_a_successful_status_clears_an_earlier_error():
    prev = snap(reason="fehler", error="Traceback")
    s = snapshot_from_status(status_doc(), prev=prev)
    assert (s.reason, s.error) == ("ok", None)


def test_status_document_with_a_failure_reason_keeps_counts_and_shows_the_error():
    doc = status_doc(reason="ledger_fehler", exit=6, message="Ledger nicht lesbar")
    s = snapshot_from_status(doc, prev=Snapshot())
    assert (s.ready, s.reason, s.error) == (3, "ledger_fehler", "Ledger nicht lesbar")
    assert strip_view(s, NOW).text == "Auto-Cue: Fehler – Details im Log."
    locked = snapshot_from_status(status_doc(reason="sperre_belegt", exit=5), prev=Snapshot())
    assert locked.error == "sperre_belegt"
    assert strip_view(locked, NOW).tone == "warn"
    machine = snapshot_from_status(status_doc(reason="maschine_nicht_freigegeben", exit=7), prev=Snapshot())
    assert machine.available is False
    assert strip_view(machine, NOW).text == \
        "Auto-Cue nicht verfügbar: dieser Rechner ist für autocue nicht freigegeben"


@pytest.mark.parametrize("reason, visible, available, error, text", [
    ("nicht_verfuegbar", True, False, "kennt den Befehl nicht",
     "Auto-Cue nicht verfügbar: autocue-Version passt nicht – autocue aktualisieren"),
    ("version", True, False, "Schema 2", "Auto-Cue nicht verfügbar: autocue-Version passt nicht – autocue aktualisieren"),
    ("ordner_fehlt", True, False, "fehlt", "Auto-Cue nicht verfügbar: autocue-Ordner nicht gefunden (C:/Tools/autocue)"),
    ("fehler", True, True, "Exit 1", "Auto-Cue: Fehler – Details im Log."),
    ("zeitlimit", True, True, "180 s", "Auto-Cue: Fehler – Details im Log."),
    ("deaktiviert", False, False, None, ""),
])
def test_snapshot_from_a_bridge_result_without_document(reason, visible, available, error, text):
    prev = snap(ready=4, last_run=ma_run(), checking=True)
    result = bridge.BridgeResult(False, reason, 2, None, error=error)
    s = snapshot_from_status(result, prev=prev, cfg=CFG)
    assert s.ready == 4 and s.last_run == prev.last_run and s.checking is False
    assert s.available is available
    view_ = strip_view(s, NOW)
    assert (view_.visible, view_.text) == (visible, text)


def test_cancelled_run_is_not_an_error():
    prev = snap(ready=2, checking=True)
    s = snapshot_from_status(bridge.BridgeResult(False, "abgebrochen", None, None, error="abgebrochen",
                                                 cancelled=True), prev=prev)
    assert s.error is None and s.checking is False
    assert strip_view(s, NOW).text == "Auto-Cue: 2 Tracks bereit für Cues."


@pytest.mark.parametrize("reason", ["abgebrochen", "stopdatei"])
def test_a_cancel_reason_without_a_cancel_is_an_error(reason):
    """autocue schreibt "abgebrochen" fuer jede unerwartete Ausnahme — ohne
    Abbruch von MusicAutomate (cancelled False) ist das ein Fehler."""
    prev = snap(ready=2, checking=True)
    doc = {"schema": bridge.SCHEMA, "format": "autocue-status/1", "reason": reason, "exit": 1,
           "message": "Interner Fehler: KeyError: 'x'", "files": [], "counts": {}}
    with_doc = snapshot_from_status(bridge.BridgeResult(False, reason, 1, doc, error=doc["message"]), prev=prev)
    assert (with_doc.reason, with_doc.error) == ("fehler", "Interner Fehler: KeyError: 'x'")
    assert strip_view(with_doc, NOW).text == "Auto-Cue: Fehler – Details im Log."
    no_doc = snapshot_from_status(bridge.BridgeResult(False, reason, 1, None), prev=prev)
    assert no_doc.reason == "fehler" and no_doc.error == reason
    plain = snapshot_from_status(doc, prev=prev)
    assert plain.reason == "fehler" and plain.error == "Interner Fehler: KeyError: 'x'"
    timed = snapshot_from_status(bridge.BridgeResult(False, reason, None, None, timed_out=True), prev=prev)
    assert timed.reason == "zeitlimit"


def test_job_reason():
    assert view.job_reason(bridge.BridgeResult(False, "abgebrochen", 1, None, cancelled=True)) == "abgebrochen"
    assert view.job_reason(bridge.BridgeResult(False, "stopdatei", 1, {}, cancelled=True)) == "stopdatei"
    assert view.job_reason(bridge.BridgeResult(False, "abgebrochen", 1, {})) == "fehler"
    assert view.job_reason(bridge.BridgeResult(False, "sperre_belegt", 5, {})) == "sperre_belegt"
    assert view.job_reason(bridge.BridgeResult(True, "ok", 0, {})) == "ok"
    assert view.job_reason(object()) == "fehler"


def test_snapshot_failed_for_preflight_and_write_outcomes():
    prev = snap(ready=3)
    assert view.snapshot_failed(prev, "ordner_fehlt", autocue_dir="E:/ac").autocue_dir == "E:/ac"
    serato = view.snapshot_failed(snap(ready=3, serato_running=False), "serato_laeuft", "Serato gestartet")
    assert serato.serato_running is True and serato.error is None
    assert strip_view(serato, NOW).primary == WRITE_SERATO
    model = view.snapshot_failed(prev, "kein_modell", "Exit 4")
    assert model.model_available is False and model.error is None
    failed = view.snapshot_failed(prev, "fehler")
    assert failed.error == "fehler"
    assert view.snapshot_failed(failed, "ok").error is None


def test_snapshot_with_learning_from_lernstand():
    prev = snap(learning=learning(trusted_new=5))
    missing = bridge.BridgeResult(False, "nicht_verfuegbar", 2, None)
    assert view.snapshot_with_learning(prev, missing).learning == prev.learning
    doc = {"schema": "autocue-ma/1", "format": "autocue-lernstand/1", "reason": "ok", "exit": 0,
           "learning": learning("laeuft", pid=4711)}
    assert view.snapshot_with_learning(prev, doc).learning["state"] == "laeuft"
    fresh = view.snapshot_with_learning(Snapshot(), missing)
    assert fresh.learning == {"state": "nicht_verfuegbar"}


# ---------------------------------------------------------------------------
# Einmal echt: Bruecke + Fake-autocue -> Snapshot -> Leiste
# ---------------------------------------------------------------------------

@pytest.fixture
def fake(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    for name in ("CUDA_VISIBLE_DEVICES", "AUTOCUE_THREADS", "AUTOCUE_LIBRARY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")  # das alte autocue (STUDIOPC)
    lib = tmp_path / "Library" / "Techno"
    lib.mkdir(parents=True)
    # Wie das echte autocue (feste Library-Wurzel): alles ausserhalb = "ausserhalb".
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(tmp_path / "Library"))
    return {"cfg": {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR)},
            "work": tmp_path / "work", "lib": lib}


def test_fake_autocue_flow_status_write_correction(fake):
    cfg, work, lib = fake["cfg"], fake["work"], fake["lib"]
    tracks = [lib / "A - One.mp3", lib / "B - Two.mp3", lib / "C - Grid.mp3"]
    tracks[0].write_bytes(b"")
    tracks[1].write_bytes(b"")
    tracks[2].write_bytes(b"FAKE:NOGRID")
    entries = [str(p) for p in tracks]

    first = bridge.status(cfg, entries, work_dir=work)
    assert first.ok, first.error
    s = snapshot_from_status(first, prev=Snapshot(enabled=True), cfg=CFG)
    assert (s.ready, s.waiting, s.last_run, s.corrections_new) == (2, 1, None, 0)
    assert s.learning == {"state": "nicht_verfuegbar"}
    assert strip_view(s).text == "Auto-Cue: 2 Tracks bereit für Cues."

    written = bridge.write(cfg, entries, work_dir=work)
    assert written.ok, written.error
    s = snapshot_from_status(bridge.status(cfg, entries, work_dir=work), prev=s, cfg=CFG)
    assert (s.ready, s.waiting) == (0, 1)
    assert s.last_run["run"] == written.data["run"]
    assert (s.last_run["written"], s.last_run["undoable"]) == (2, 2)
    when = view.run_time(s.last_run)
    result = strip_view(s)
    assert result.text == ("Auto-Cue: 1 Track wartet auf die Serato-Analyse – in Serato importieren "
                           "und analysieren lassen.")
    assert result.secondary == Button("undo", f"Auto-Cues vom {when:%d.%m.%Y} entfernen", True, UNDO_TIP)

    tracks[0].write_bytes(b"FAKE:CHANGED")  # du verschiebst einen Auto-Cue in Serato
    s = snapshot_from_status(bridge.status(cfg, entries, work_dir=work), prev=s, cfg=CFG)
    assert s.corrections_new == 1
    assert strip_view(s).text.endswith(" · 1 Korrektur von dir gefunden")


# ---------------------------------------------------------------------------
# i18n-Paritaet
# ---------------------------------------------------------------------------

# Module, deren t()-Strings alle Auto-Cue gehoeren (fehlende Dateien: noch nicht gebaut).
AUTOCUE_MODULES = [
    "musicautomate/core/autocue_view.py",
    "musicautomate/core/autocue_rows.py",
    "musicautomate/gui/widgets/autocue_service.py",
    "musicautomate/gui/pages/autocue_page.py",
]
# Gemischte Module: nur t()-Aufrufe auf Zeilen, die Auto-Cue/autocue nennen,
# plus die Auto-Cue-Strings des i18n-Blocks, sobald sie dort stehen.
MIXED_MODULES = [
    "musicautomate/gui/pages/settings_page.py",
    "musicautomate/gui/pages/export_page.py",
    "musicautomate/gui/main_window.py",
]
SPEC_STRINGS = {
    "Auto-Cue verwenden (Cues für exportierte Tracks)", "autocue-Ordner:",
    "Cues automatisch setzen, sobald Serato geschlossen ist", "Automatisch dazulernen (im Hintergrund)",
    "Lernen ab:", " neuen Beispielen",
    "Auf dem Rechner einschalten, auf dem Serato läuft.",
    "An: MusicAutomate prüft nach jedem Export, welche Tracks Cues bekommen können, und zeigt es im "
    "Modul Auto-Cue.",
    "Aus: Cues nur per Klick auf „Cues setzen“ im Modul Auto-Cue.",
    "Gilt nur für ein autocue mit automatischer Lernstufe: An: es lernt im Hintergrund aus deinen "
    "Korrekturen neu, sobald genug neue Beispiele da sind. Aus: nur per Klick auf „Jetzt lernen“ "
    "(Modul Auto-Cue). Das mitgelieferte autocue hat keine Lernstufe – ein eigenes Modell baust du "
    "über „Auto-Cue einrichten …“.",
    "Neue Beispiele sind Tracks, die du selbst gecuet hast, und Tracks, deren Auto-Cues du in Serato "
    "geändert hast. Unveränderte Auto-Cues zählen nie.",
    "Auto-Cues zurücknehmen",
    "Auto-Cue schreibt gerade Cues – bitte gleich noch einmal 'Ausführen'.",
    "MusicAutomate beendet.",
}
SAME_IN_BOTH = {"Auto-Cue", "\U0001f3af  Auto-Cue", "Track", "Genre", "Cues", "MusicAutomate", "⏹  Stop",
                # Spalte "Waveform" (30.11.2026): in beiden Sprachen dasselbe Wort bzw. Muster.
                "Waveform", "Cue {slot}: {time}", "Cue {slot}: {time} · {name}"}
_MENTIONS_AUTOCUE = re.compile(r"auto-?cue", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)[^{}]*\}")


def _t_calls(path: Path):
    """(Zeilen von-bis, String) jedes t("...")-Aufrufs mit einem festen String."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "t"
                and node.args and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            yield range(node.lineno, (node.end_lineno or node.lineno) + 1), node.args[0].value


def _autocue_strings() -> dict[str, str]:
    found: dict[str, str] = {}
    for rel in AUTOCUE_MODULES:
        path = PROJECT_ROOT / rel
        if path.is_file():
            for _, key in _t_calls(path):
                found.setdefault(key, rel)
    for rel in MIXED_MODULES:
        path = PROJECT_ROOT / rel
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        for span, key in _t_calls(path):
            mentions = any(_MENTIONS_AUTOCUE.search(lines[n - 1]) for n in span if n <= len(lines))
            if mentions or key in SPEC_STRINGS:
                found.setdefault(key, rel)
    return found


def test_every_autocue_string_has_a_real_english_mapping():
    found = _autocue_strings()
    assert "Auto-Cue: nichts zu tun." in found  # der Scan findet die Ansicht
    problems = []
    for key, rel in sorted(found.items()):
        if key not in i18n._EN:
            problems.append(f"{rel}: kein _EN-Eintrag: {key!r}")
        elif i18n._EN[key] == key and key not in SAME_IN_BOTH:
            problems.append(f"{rel}: Englisch gleich Deutsch: {key!r}")
        elif sorted(_PLACEHOLDER.findall(key)) != sorted(_PLACEHOLDER.findall(i18n._EN[key])):
            problems.append(f"{rel}: Platzhalter verschieden: {key!r} -> {i18n._EN[key]!r}")
    assert problems == []


def test_no_t_string_of_the_whole_app_lacks_an_english_mapping():
    """App-weit (29.11.2026, mit dem Modul Auto-Cue): jeder feste String in
    t(...) — und in den Huellen export_history._tr / single_instance.
    _translate — steht in i18n._EN. Sonst zeigt die englische Oberflaeche
    still Deutsch (t() faellt auf den Schluessel zurueck). Gruendlicher
    (aufgeloeste Variablen/Tabellen/Parameter, Deutsch an t() vorbei):
    tests/test_i18n_coverage.py."""
    wrappers = {"t", "_tr", "_translate"}
    missing = []
    for path in sorted((PROJECT_ROOT / "musicautomate").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            arg = node.args[0]
            if (name in wrappers and isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                    and arg.value not in i18n._EN):
                missing.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}:{node.lineno}: {arg.value!r}")
    assert missing == []


def test_view_strings_are_complete_in_english():
    # Jeder Text, den strip_view baut, ist im Englischen wirklich englisch.
    samples = [c[1] for c in CASES] + [c[1] for c in SEGMENTS] + [c[1] for c in LEARN_CASES]
    with mock.patch.object(i18n, "_current_language", "en"):
        for fields in samples:
            fields = dict(fields)
            fields.setdefault("auto_learn", False)
            result = strip_view(snap(**fields), NOW)
            texts = [result.text] + [x for b in result.buttons for x in (b.label, b.tooltip)]
            for text in texts:
                for german in ("Tracks bereit", "nicht verfügbar", "prüft", "läuft", "schließen",
                               "Korrektur", "Lernen", "entfernen", "Fehler", "nichts zu tun"):
                    assert german not in text, (fields, text)


# ---------------------------------------------------------------------------
# Leicht: der Import zieht nichts Schweres nach
# ---------------------------------------------------------------------------

def test_import_is_light_in_a_fresh_interpreter():
    code = (
        "import json, sys\n"
        "before = set(sys.modules)\n"
        "import musicautomate.core.autocue_view\n"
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
             "sqlite3", "unittest", "musicautomate.core.config", "musicautomate.gui")
    assert [n for n in loaded["new"] if any(n == h or n.startswith(h + ".") for h in heavy)] == []
