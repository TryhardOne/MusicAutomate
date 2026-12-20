"""Rueckfall auf den Prozessor waehrend eines Baus (Vertrag Einrichtung 5,
Pakete A8 und A10; Stufe fein F4): Ergebnis, Fortschritt, Attrappe.

Anlass: Ein Lauf auf einer Grafikkarte am 04.12.2026 (Grafikspeicher kuenstlich
auf 32 MiB begrenzt) zeigte im Ergebnis des Dialogs den Satz zum
Grafikspeicher in der Gegenwart ("ein Teil läuft ohne Grafikkarte") und
danach die rohe last.message mit 1.286 Zeichen (zweimal der ganze Text von
torch). Bei "fehler" stand die Meldung doppelt, bei "abgebrochen" wiederholte
sie nur den Ausgang. Ursache: result_lines haengte bei
device_problem "speicher_reicht_nicht" den Satz der laufenden Anzeige und
last.message an — gleich, wie der Lauf endete. Seit A10 ist last.message
kurz, nennt aber interne Bausteine ("crnn", "structnet") auf Deutsch, und
der Rueckfall kann auch erst in der BEWERTUNG kommen. Absicht: im Ergebnis
ein eigener Satz der App in der Vergangenheit, die rohe Meldung nie (bei
keinem Ausgang), keine Meldung doppelt; waehrend des Baus der Satz in der
Gegenwart ab der ersten Abfrage, die device_problem traegt; die Attrappe
spielt den Rueckfall wie das echte autocue (im Training, in der Bewertung,
gemischt; Ausgaenge uebernommen, abgebrochen, fehler).
"""

from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as setup
from musicautomate.core import autocue_view as view
from musicautomate.core import i18n
from musicautomate.gui.widgets import autocue_setup_dialog as dlg_mod
from tests.test_autocue_service import _german, app, settle, wait_until  # noqa: F401  (Fixtures)
from tests.test_autocue_setup_dialog import s, launch  # noqa: F401  (Fixture, Helfer)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
MEMORY = "speicher_reicht_nicht"
NOW_TEXT = "Der Grafikspeicher reichte nicht für alles – ein Teil läuft ohne Grafikkarte und dauert länger."
PAST_TEXT = "Der Grafikspeicher reichte nicht für alles – ein Teil wurde ohne Grafikkarte gerechnet."
# Stufe fein: bei "abgebrochen"/"fehler" wurde nichts ohne Karte FERTIG gerechnet
UNFINISHED_TEXT = "Der Grafikspeicher reichte nicht für alles – ein Teil sollte ohne Grafikkarte gerechnet werden."
FIT = "{}: Grafikspeicher reicht nicht (CUDA out of memory); die Komponente wurde einmal auf der CPU gerechnet"
MOVED = ("{}: Grafikspeicher reichte bei der Bewertung nicht (CUDA out of memory); die Komponente hat ab da auf "
         "der CPU gerechnet")
BUILT = "Neues Modell aus 31 Tracks gebaut (noch nicht aktiv)."
# Form des Vertrags (Abschnitt 5, Paket A10) - Beispiel mit dem echten Grund der Karte
A10_TRAINING = f"{BUILT} {FIT.format('crnn')}. {FIT.format('structnet')}."
A10_EVALUATION = f"{BUILT} {MOVED.format('crnn')}."
INTERN = "Lernlauf mit internem Fehler beendet (siehe lauf.log)"
CANCELLED = "Lernlauf abgebrochen – nichts übernommen."


def last(**kw):
    out = {"run": "20261204-101500", "result": "uebernommen", "reason": None, "activated": False,
           "version": "v-20261204-1130", "message": A10_TRAINING, "examples": 31, "trained": 31, "held_out": 8,
           "skipped_files": 0, "device": "cuda", "device_problem": MEMORY, "active_before": None,
           "quality": {"precision": 0.5, "recall": 0.5, "f1": 0.5, "n_tracks": 8, "n_cues": 30,
                       "proposed_per_track": 4.0, "cues_per_track": 4.0,
                       "baseline": {"precision": 0.4, "recall": 0.4, "f1": 0.4}, "delta_f1": None}}
    out.update(kw)
    return out


# ---------------------------------------------------------------------------
# Ergebnis (result_lines)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("message", [A10_TRAINING, A10_EVALUATION, "x" * 2000])
def test_a_built_model_after_a_fallback_says_it_in_the_past_in_the_apps_own_words(message):
    lines = setup.result_lines(last(message=message))
    assert lines.count(PAST_TEXT) == 1
    assert NOW_TEXT not in lines
    text = "\n".join(lines)
    assert "crnn" not in text and "structnet" not in text and "xxxxxxxxxx" not in text
    assert lines == [line for line in setup.result_lines(last(message="")) if line]  # nur eigene Saetze


def test_a_failed_run_after_a_fallback_shows_its_one_message_once():
    lines = setup.result_lines(last(result="fehler", reason="intern", version=None, quality=None, message=INTERN))
    assert lines == ["Der Bau ist fehlgeschlagen.", INTERN, UNFINISHED_TEXT]


def test_a_cancelled_run_after_a_fallback_does_not_repeat_its_outcome():
    lines = setup.result_lines(last(result="abgebrochen", version=None, quality=None, message=CANCELLED))
    assert lines == ["Der Bau wurde abgebrochen. Es wurde nichts eingeschaltet.", UNFINISHED_TEXT]


@pytest.mark.parametrize("result, reason", [("abgebrochen", None), ("fehler", "intern"), ("fehler", "unterbrochen"),
                                            ("uebernommen", None), ("nicht_besser", None), ("abgelehnt", None)])
def test_only_a_finished_build_claims_a_part_was_computed_without_the_card(result, reason):
    """Stufe fein. Anlass: Nach einem Rueckfall sagte das Ergebnis
    eines abgebrochenen Baus und eines Baus, dessen Versuch auf der CPU
    scheiterte, "ein Teil wurde ohne Grafikkarte gerechnet" - fertig gerechnet
    wurde dort nichts. Ursache: finished_device_note waehlte den Satz nur nach
    device/device_problem, nicht nach dem Ausgang. Absicht: nur ein zu Ende
    gerechneter Bau (uebernommen, nicht_besser, abgelehnt) behauptet das;
    abgebrochen/fehler bekommen einen Satz ohne Behauptung ueber ein Ergebnis."""
    lines = setup.result_lines(last(result=result, reason=reason, message=""))
    finished = result not in ("abgebrochen", "fehler")
    assert lines.count(PAST_TEXT) == (1 if finished else 0)
    assert lines.count(UNFINISHED_TEXT) == (0 if finished else 1)
    assert NOW_TEXT not in lines


def test_without_a_fallback_a_failed_run_is_unchanged():
    lines = setup.result_lines(last(result="fehler", reason="intern", version=None, quality=None, message=INTERN,
                                    device_problem=None))
    assert lines == ["Der Bau ist fehlgeschlagen.", INTERN]


@pytest.mark.parametrize("problem, short", [
    ("kein_cuda_build", "torch ohne Grafikkarten-Unterstützung"),
    ("keine_karte", "keine nutzbare NVIDIA-Grafikkarte"),
    ("karte_nicht_nutzbar", "Grafikkarte nicht nutzbar"),
    ("karte_voll", "Grafikspeicher war beim Start belegt"),
    ("erzwungen", "ausdrücklich ohne Grafikkarte gestartet"),
])
@pytest.mark.parametrize("result, message", [("uebernommen", "Neues Modell aus 8 Tracks gebaut (noch nicht aktiv)."),
                                             ("abgebrochen", CANCELLED), ("fehler", INTERN)])
def test_a_build_on_the_processor_keeps_its_note(problem, short, result, message):
    lines = setup.result_lines(last(result=result, reason="intern" if result == "fehler" else None,
                                    device="cpu", device_problem=problem, message=message))
    assert lines[-1] == f"ohne Grafikkarte – nicht empfohlen ({short})"
    assert PAST_TEXT not in lines and NOW_TEXT not in lines
    assert lines.count(INTERN) == (1 if result == "fehler" else 0) and CANCELLED not in lines


def test_the_past_sentence_in_english():
    i18n._current_language = "en"
    assert ("The graphics memory was not enough for everything – part of it was computed without the graphics "
            "card.") in setup.result_lines(last())
    assert ("The graphics memory was not enough for everything – part of it was to be computed without the "
            "graphics card.") in setup.result_lines(last(result="abgebrochen", message=CANCELLED))


# ---------------------------------------------------------------------------
# Waehrend des Baus: jede Abfrage neu
# ---------------------------------------------------------------------------

def running(**kw):
    out = {"state": "laeuft", "auto": False, "run": "20261204-101500", "device": "cuda", "device_problem": None,
           "phase": "training", "phase_n": 3, "phase_total": 5, "unit": "komponenten", "done": 0, "total": 6,
           "detail": "crnn", "started_at": "2026-12-04T10:15:00+01:00", "eta_s": None, "stop_requested": False}
    out.update(kw)
    return out


@pytest.mark.parametrize("before, after", [
    (running(detail="crnn: Teilmodell 1 von 3, Epoche 5 von 50"),
     running(device_problem=MEMORY, detail="crnn: neu ohne Grafikkarte, Teilmodell 1 von 3, Epoche 6 von 50")),
    (running(phase="bewertung", phase_n=4, unit="tracks", done=2, total=8, detail=None),
     running(phase="bewertung", phase_n=4, unit="tracks", done=3, total=8, detail=None, device_problem=MEMORY)),
])
def test_the_note_appears_with_the_first_document_that_carries_it(before, after):
    lines = setup.progress_lines(before)
    assert "mit Grafikkarte" in lines and NOW_TEXT not in lines
    lines = setup.progress_lines(after)
    assert "mit Grafikkarte" not in lines and NOW_TEXT in lines and PAST_TEXT not in lines
    if after["detail"]:
        assert after["detail"] in lines  # ganz, mit dem Zusatz
        assert view.build_progress_text(after).endswith(" – " + NOW_TEXT + " – " + after["detail"])
    else:
        assert view.build_progress_text(after).endswith(" – " + NOW_TEXT)
    assert NOW_TEXT not in view.build_progress_text(before)


# ---------------------------------------------------------------------------
# Attrappe: FAKE_AUTOCUE_FALLBACK (training | bewertung | gemischt)
# ---------------------------------------------------------------------------

@pytest.fixture
def fake(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
    monkeypatch.setenv("FAKE_AUTOCUE_ALLOWED", "*")
    lib = tmp_path / "Musik"
    lib.mkdir()
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(lib))
    monkeypatch.setenv("FAKE_AUTOCUE_PHASE_POLLS", "3")
    cfg = {"autocue_enabled": False, "autocue_dir": str(FAKE_DIR)}

    def run(sub, *args):
        return bridge.run(cfg, sub, list(args), work_dir=tmp_path / "work", require_enabled=False, timeout_s=60)

    def sequence(mode, polls, result=None):
        monkeypatch.setenv("FAKE_AUTOCUE_FALLBACK", mode)
        monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", str(polls))
        if result:
            monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_RESULT", result)
        assert run("lernen", "--neu").ok
        seen = []
        while True:
            learning = run("lernstand").data["learning"]
            if learning["state"] != "laeuft":
                return seen, learning["last"]
            seen.append(learning)
            assert len(seen) < 40

    return type("Fake", (), {"run": staticmethod(run), "sequence": staticmethod(sequence)})


def _first_with_problem(seen):
    return next(i for i, item in enumerate(seen) if item["device_problem"] == MEMORY)


def test_fake_fallback_in_the_training(fake):
    seen, done = fake.sequence("training", 15)
    first = _first_with_problem(seen)
    assert seen[first]["phase"] == "training" and seen[first]["detail"] == "crnn: neu ohne Grafikkarte"
    assert all(item["device_problem"] is None for item in seen[:first])
    assert all(item["device_problem"] == MEMORY and item["device"] == "cuda" for item in seen[first:])
    end = [item for item in seen if item["phase"] == "training"][-1]
    assert end["detail"] == f"{FIT.format('crnn')}. {FIT.format('structnet')}."  # Ende der Trainingsphase
    assert all(item["detail"] is None for item in seen if item["phase"] == "bewertung")
    assert (done["result"], done["device"], done["device_problem"]) == ("uebernommen", "cuda", MEMORY)
    assert done["message"] == ("Neues Modell aus 8 Tracks gebaut (noch nicht aktiv). "
                               f"{FIT.format('crnn')}. {FIT.format('structnet')}.")


def test_fake_fallback_in_the_training_after_a_start_on_the_card(fake, monkeypatch):
    """Vier Abfragen je Phase: wie echt beginnt die Komponente auf der Karte
    (device cuda, device_problem null), dann faengt sie ohne Karte neu an."""
    monkeypatch.setenv("FAKE_AUTOCUE_PHASE_POLLS", "4")
    seen, done = fake.sequence("training", 20)
    training = [item for item in seen if item["phase"] == "training"]
    assert [(i["device"], i["device_problem"], i["detail"]) for i in training] == [
        (None, None, None), ("cuda", None, "crnn"), ("cuda", MEMORY, "crnn: neu ohne Grafikkarte"),
        ("cuda", MEMORY, f"{FIT.format('crnn')}. {FIT.format('structnet')}.")]
    assert done["device_problem"] == MEMORY


def test_fake_fallback_only_in_the_evaluation(fake):
    seen, done = fake.sequence("bewertung", 15)
    first = _first_with_problem(seen)
    assert seen[first]["phase"] == "bewertung" and seen[first - 1]["phase"] == "bewertung"
    assert seen[first - 1]["device_problem"] is None
    assert seen[first]["detail"] == seen[first - 1]["detail"]  # detail bekommt keinen Zusatz
    assert all(item["device"] == "cuda" for item in seen if item["phase_n"] >= 3 and item["done"])
    training = [item for item in seen if item["phase"] == "training"]
    assert all("ohne Grafikkarte" not in (item["detail"] or "") for item in training)
    assert (done["result"], done["device"], done["device_problem"]) == ("uebernommen", "cuda", MEMORY)
    assert done["message"] == f"Neues Modell aus 8 Tracks gebaut (noch nicht aktiv). {MOVED.format('crnn')}."


def test_fake_fallback_mixed(fake):
    seen, done = fake.sequence("gemischt", 15)
    end = [item for item in seen if item["phase"] == "training"][-1]
    assert end["detail"] == f"{FIT.format('crnn')}."  # nur der Hinweis zum Training
    assert done["message"] == ("Neues Modell aus 8 Tracks gebaut (noch nicht aktiv). "
                               f"{FIT.format('crnn')}. {MOVED.format('structnet')}.")


@pytest.mark.parametrize("mode, polls, result, expected_problem", [
    ("training", 11, "fehler:intern", MEMORY),     # endet in der Bewertung
    ("bewertung", 11, "fehler:intern", MEMORY),    # die Vorhersage scheiterte auch auf der CPU
    ("bewertung", 8, "fehler:intern", None),       # endet noch im Training: kein Rueckfall
])
def test_fake_fallback_then_failed(fake, mode, polls, result, expected_problem):
    seen, done = fake.sequence(mode, polls, result)
    assert (done["result"], done["reason"], done["message"]) == ("fehler", "intern", INTERN)
    assert done["device_problem"] == expected_problem and done["device"] == "cuda"


def test_fake_fallback_in_the_training_then_cancelled(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_FALLBACK", "training")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "99")
    assert fake.run("lernen", "--neu").ok
    for _ in range(8):  # bis in die Trainingsphase (Phase 3, nach dem Rueckfall)
        learning = fake.run("lernstand").data["learning"]
    assert (learning["phase"], learning["device_problem"]) == ("training", MEMORY)
    assert fake.run("lernen", "--abbrechen").ok
    while learning["state"] == "laeuft":
        learning = fake.run("lernstand").data["learning"]
    done = learning["last"]
    assert (done["result"], done["message"], done["device_problem"]) == ("abgebrochen", CANCELLED, MEMORY)


# ---------------------------------------------------------------------------
# Dialog und Statuszeile gegen die Attrappe
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["training", "bewertung"])
def test_dialog_and_status_line_follow_every_query(s, monkeypatch, mode):
    monkeypatch.setenv("FAKE_AUTOCUE_FALLBACK", mode)
    # vier Abfragen je Phase: im Training erst "mit Grafikkarte", dann der Neuanfang
    monkeypatch.setenv("FAKE_AUTOCUE_PHASE_POLLS", "4")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "20")
    s.start()
    launch(s)
    d = s.open(dlg_mod.view.SETUP_STEP_BUILD)
    seen, status = [], []

    def look():
        seen.append(d._progress_label.text())
        status.append(view.learning_segment(s.service.snapshot())[0])
        return d.step() == dlg_mod.STEP_RESULT

    assert wait_until(look, 60)
    with_card = [i for i, text in enumerate(seen) if "mit Grafikkarte" in text.split("\n")]
    noted = [i for i, text in enumerate(seen) if NOW_TEXT in text]
    assert with_card and noted and max(with_card) < min(noted), (sorted(set(seen)), sorted(set(status)))
    assert all("mit Grafikkarte" not in seen[i].split("\n") for i in noted)
    assert any(NOW_TEXT in text for text in status), status
    if mode == "training":
        assert any("crnn: neu ohne Grafikkarte" in text.split("\n") for text in seen), seen
    result = d._result_lines.text()
    assert PAST_TEXT in result and NOW_TEXT not in result
    assert "crnn" not in result and "structnet" not in result
