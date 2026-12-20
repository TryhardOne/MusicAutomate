"""Grafikspeicher beim Start belegt: geraet meldet "karte_voll" (Vertrag
Einrichtung 3.4, Paket A9) — Texte, Plan fuer torch, Dialog, Attrappe.

Anlass: Seit Paket A9 meldet autocue geraet "problem": "karte_voll", wenn die
Proberechnung am vollen Grafikspeicher scheitert (z. B. belegt ein Spiel ihn
gerade); ein Lernlauf, der so startet, rechnet ganz auf dem Prozessor
(device "cpu", device_problem "karte_voll"). Ursache der Luecke: die App
kannte den Wert nicht und zeigte das rohe Wort ("Bau würde OHNE Grafikkarte
laufen: karte_voll", "ohne Grafikkarte – nicht empfohlen (karte_voll)"). Dazu
ist "gpu" bei device "cpu" nicht immer gesetzt (null, wenn schon das Lesen
der Kartendaten scheitert; Vertrag 3.4, Ergaenzung A9). Absicht: ein eigener
Klartext (was los ist, was zu tun ist), eine Kurzform fuer den laufenden Bau,
KEIN Installations- oder Treiber-Rat (Karte und torch sind in Ordnung), ein
sichtbarer Knopf zum erneuten Pruefen in Schritt 1 und Schritt 3, und nichts
wirft bei "gpu": null.
"""

from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as setup
from musicautomate.core import autocue_view as view
from musicautomate.core import i18n
from musicautomate.gui.widgets import autocue_setup_dialog as dlg_mod
from tests.test_autocue_service import _german, app, settle, wait_until  # noqa: F401  (Fixtures)
from tests.test_autocue_setup_dialog import RTX_TEST, env, s, shown, at_step_2_ready, launch  # noqa: F401

FULL_TEXT = ("Der Grafikspeicher ist gerade belegt (zum Beispiel durch ein Spiel oder ein anderes Programm). "
             "Schließe es und prüfe erneut.")
FULL_SHORT = "Grafikspeicher war beim Start belegt"
TORCH_DETAIL = "OutOfMemoryError: CUDA out of memory. Tried to allocate 20.00 MiB"
GPU = {"name": "NVIDIA Testkarte 12 GB", "memory_bytes": 12884901888, "capability": "8.9"}
FORMS = [("karte_voll", GPU), ("karte_voll", None), ("karte_nicht_nutzbar", GPU), ("karte_nicht_nutzbar", None)]


def geraet(problem, gpu, detail=TORCH_DETAIL):
    return {"schema": "autocue-ma/1", "format": "autocue-geraet/1", "reason": "ok", "exit": 0,
            "device": "cpu", "problem": problem, "detail": detail, "torch": "2.15.0+cu132", "cuda_build": "13.2",
            "gpu": gpu}


def _env():
    return setup.Environment(python=(3, 13, 1), missing=(), ffmpeg=True, cards=(RTX_TEST,))


# ---------------------------------------------------------------------------
# Texte und Plan (Qt-frei)
# ---------------------------------------------------------------------------

def test_card_full_has_its_own_plain_text_without_the_torch_line():
    assert setup.PROBLEM_CARD_FULL == "karte_voll"
    assert setup.device_problem_text("karte_voll", TORCH_DETAIL) == FULL_TEXT
    assert setup.device_text(_env(), setup.device_info(geraet("karte_voll", GPU)), checked=True) == (
        "Bau würde OHNE Grafikkarte laufen: " + FULL_TEXT)
    i18n._current_language = "en"
    assert setup.device_problem_text("karte_voll") == (
        "The graphics memory is in use right now (for example by a game or another program). Close it and "
        "check again.")


@pytest.mark.parametrize("where", ["running", "last"])
def test_a_build_without_the_card_because_its_memory_was_full(where):
    learning = {"state": "laeuft", "device": "cpu", "device_problem": "karte_voll", "phase": "training",
                "phase_n": 3, "phase_total": 5, "done": 0, "total": 6, "detail": None}
    if where == "last":
        learning = {"result": "uebernommen", "version": "v-1", "trained": 8, "held_out": 2,
                    "device": "cpu", "device_problem": "karte_voll", "message": "Neues Modell aus 8 Tracks gebaut."}
    note = "ohne Grafikkarte – nicht empfohlen (" + FULL_SHORT + ")"
    assert setup.device_note(learning) == note
    if where == "running":
        assert note in setup.progress_lines(learning)
        assert view.build_progress_text(learning).endswith(" – " + note)
    else:
        assert note in setup.result_lines(learning)
    i18n._current_language = "en"
    assert setup.device_note(learning) == "without graphics card – not recommended (graphics memory was in use " \
                                          "at the start)"


@pytest.mark.parametrize("cards", [(), (RTX_TEST,), (setup.GpuCard("GTX 1080", (6, 1), "472.12", 8192),),
                                   (setup.GpuCard("Testkarte 16 GB", (12, 0), "560.10", 16384),)])
def test_card_full_offers_nothing_to_install_and_no_driver_advice(cards):
    """Die Karte und torch sind in Ordnung — gleich, welche Karte nvidia-smi
    nennt und wie alt ihr Treiber ist."""
    for gpu in (GPU, None):
        plan = setup.torch_plan(cards, setup.device_info(geraet("karte_voll", gpu)), torch_installed=True)
        assert plan == setup.TorchPlan(setup.PLAN_NOTHING)
        assert setup.plan_text(plan) == ""
        assert setup.install_specs(_env(), plan) == []
    assert setup.needs_cpu_consent(setup.device_info(geraet("karte_voll", None))) is True


@pytest.mark.parametrize("problem, gpu", FORMS)
def test_gpu_null_breaks_nothing_in_the_rules(problem, gpu):
    info = setup.device_info(geraet(problem, gpu))
    assert info.device == "cpu" and info.problem == problem
    assert (info.gpu_name is None) == (gpu is None)
    text = setup.device_text(_env(), info, checked=True)
    assert text.startswith("Bau würde OHNE Grafikkarte laufen: ")
    assert "None" not in text and "{" not in text and "  " not in text
    setup.torch_plan((RTX_TEST,), info, torch_installed=True)
    setup.torch_plan((), info, torch_installed=True)


# ---------------------------------------------------------------------------
# Attrappe: geraet mit karte_voll / karte_nicht_nutzbar, gpu gefuellt und null
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("problem, gpu", FORMS)
def test_the_fake_answers_every_form(s, monkeypatch, problem, gpu):
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", problem)
    if gpu is None:
        monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_GPU", "none")
    doc = bridge.device_check(s.cfg, work_dir=s.tmp / "work").data
    assert (doc["device"], doc["problem"]) == ("cpu", problem)
    assert doc["gpu"] == (None if gpu is None else GPU)
    assert isinstance(doc["detail"], str) and doc["detail"]
    if problem == "karte_voll":
        assert "out of memory" in doc["detail"]


# ---------------------------------------------------------------------------
# Dialog: Schritt 1 und Schritt 3
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("problem, gpu", FORMS)
def test_step_1_shows_the_reason_and_the_recheck_button(s, monkeypatch, problem, gpu):
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", problem)
    if gpu is None:
        monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_GPU", "none")
    d = s.open()
    assert wait_until(lambda: d._device is not None, 10)
    d._refresh()
    text = d._device_value.text()
    assert text.startswith("Bau würde OHNE Grafikkarte laufen: ") and "None" not in text
    assert d._cards_value.text() == "NVIDIA Testkarte 16 GB – 16,0 GB Grafikspeicher, Treiber 590.00"
    if problem == "karte_voll":
        assert text == "Bau würde OHNE Grafikkarte laufen: " + FULL_TEXT
        assert "karte_voll" not in text and "out of memory" not in text
        assert not shown(d._install_btn) and not shown(d._plan_hint)
    # "Schließe es und prüfe erneut": der Knopf dazu ist sichtbar und bedienbar
    assert shown(d._recheck_btn) and d._recheck_btn.isEnabled()


def test_step_1_recheck_asks_geraet_again(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "karte_voll")
    d = s.open()
    assert wait_until(lambda: d._device is not None, 10)
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cuda")
    d._recheck_btn.click()
    assert wait_until(lambda: d._device is not None and d._device.device == "cuda", 10)
    d._refresh()
    assert d._device_value.text() == "Bau nutzt die Grafikkarte NVIDIA Testkarte 12 GB"


@pytest.mark.parametrize("gpu", [GPU, None])
def test_step_3_card_full_needs_the_checkbox_and_offers_the_recheck(s, monkeypatch, gpu):
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "karte_voll")
    if gpu is None:
        monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_GPU", "none")
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    assert shown(d._cpu_frame) and d._cpu_frame.title() == "Training ohne Grafikkarte wird nicht empfohlen."
    assert d._cpu_reason.text() == "Der Bau würde ohne Grafikkarte laufen: " + FULL_TEXT
    d._machine_box.setChecked(True)
    assert not d._start_btn.isEnabled()  # das Haekchen bleibt Pflicht
    assert shown(d._device_retry_btn) and d._device_retry_btn.isEnabled()
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cuda")
    d._device_retry_btn.click()
    assert wait_until(lambda: d._device is not None and d._device.device == "cuda", 10)
    assert not shown(d._cpu_frame) and d._start_btn.isEnabled()


def test_step_3_offers_no_recheck_for_other_reasons(s, monkeypatch):
    """Kein neuer Knopf: bei den uebrigen Gruenden bleibt "Gerät erneut
    prüfen" wie bisher nur bei einer gescheiterten Abfrage."""
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "keine_karte")
    s.tracks(8)
    d = s.open()
    at_step_2_ready(s, d)
    d._next_btn.click()
    assert shown(d._cpu_frame) and not shown(d._device_retry_btn)


def test_a_running_build_with_a_full_card_in_dialog_and_status_line(s, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE_PROBLEM", "karte_voll")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "4")
    s.start()
    launch(s)
    d = s.open(dlg_mod.view.SETUP_STEP_BUILD)
    note = "ohne Grafikkarte – nicht empfohlen (" + FULL_SHORT + ")"
    seen, status = [], []
    assert wait_until(lambda: seen.append(d._progress_label.text())
                      or status.append(view.learning_segment(s.service.snapshot())[0])
                      or d.step() == dlg_mod.STEP_RESULT, 20)
    assert any(note in text for text in seen), seen
    assert any(note in text for text in status), status
    last = s.service.snapshot().learning["last"]
    assert (last["device"], last["device_problem"]) == ("cpu", "karte_voll")
    assert note in d._result_lines.text()
    assert "karte_voll" not in d._result_lines.text()

