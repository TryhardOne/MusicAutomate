"""Grafikkarte beim Bau: geraet (Vertrag 3.4), device/device_problem im
Lernlauf (Vertrag 5) — Bruecke, Attrappe, Dienst und Statuszeile.

Regel (04.12.2026): der Einrichtungsdialog muss ausdruecklich
sagen, dass Training ohne Grafikkarte nicht empfohlen wird. Der
Dialog muss dafuer VOR dem Start wissen, womit gebaut wuerde (autocue geraet),
und ein laufender Bau ohne Grafikkarte muss in Dialog UND Statuszeile
"ohne Grafikkarte – nicht empfohlen" zeigen; reicht nur der Grafikspeicher
nicht, ist das KEIN Fehler, sondern ein Hinweis. Ursache der Luecke: bisher
gab es weder den Befehl noch eine Anzeige des Geraets. Absicht: die Bruecke
fragt geraet (Ergebnisdatei, Zeitlimit 180 s, abbrechbar), der Dienst fuehrt
es als Einrichtungs-Auftrag, die Attrappe spielt alle Faelle.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_view as view
from musicautomate.gui.widgets.workers import AutoCueWorker

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
NOW = datetime(2026, 12, 4, 12, 0, 0)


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
    cfg = {"autocue_enabled": False, "autocue_dir": str(FAKE_DIR)}

    def run(sub, *args):
        return bridge.run(cfg, sub, list(args), work_dir=tmp_path / "work", require_enabled=False,
                          timeout_s=60)

    def device():
        return bridge.device_check(cfg, work_dir=tmp_path / "work")

    return type("Fake", (), {"run": staticmethod(run), "device": staticmethod(device), "cfg": cfg})


# ---------------------------------------------------------------------------
# Bruecke
# ---------------------------------------------------------------------------

def test_device_check_calls_geraet_with_its_own_time_limit(monkeypatch):
    seen = {}
    monkeypatch.setattr(bridge, "run", lambda cfg, sub, args=(), **kw: seen.update(sub=sub, args=list(args), **kw))
    cancel = lambda: False  # noqa: E731
    bridge.device_check({"autocue_enabled": False}, work_dir="W", cancel_check=cancel)
    assert (seen["sub"], seen["args"], seen["timeout_s"], seen["require_enabled"]) == ("geraet", [], 180, False)
    assert seen["cancel_check"] is cancel and seen["work_dir"] == "W"
    assert bridge.DEVICE_TIMEOUT_S == 180


def test_geraet_of_the_fake_is_a_full_document(fake):
    result = fake.device()
    doc = result.data
    assert result.ok and doc["format"] == "autocue-geraet/1" and "geraet/1" in doc["features"]
    assert (doc["device"], doc["problem"], doc["detail"]) == ("cuda", None, None)
    assert set(doc) >= {"torch", "cuda_build", "gpu", "setup", "model", "serato"}
    assert set(doc["gpu"]) == {"name", "memory_bytes", "capability"}


@pytest.mark.parametrize("device, problem, expected", [
    ("cpu", "kein_cuda_build", ("cpu", "kein_cuda_build", None)),
    ("cpu", "keine_karte", ("cpu", "keine_karte", None)),
    ("cpu", "karte_nicht_nutzbar", ("cpu", "karte_nicht_nutzbar", "{...}")),
    ("none", None, (None, "torch_fehlt", None)),
])
def test_geraet_problem_cases(fake, monkeypatch, device, problem, expected):
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", device)
    if problem:
        monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", problem)
    doc = fake.device().data
    assert (doc["device"], doc["problem"]) == expected[:2]
    if expected[2]:
        assert isinstance(doc["detail"], str) and doc["detail"]
    if expected[0] != "cuda":
        assert doc["gpu"] is None or expected[1] == "karte_nicht_nutzbar"
    if device == "none":
        assert (doc["torch"], doc["cuda_build"]) == (None, None)


def test_without_geraet_1_the_command_is_unknown(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_UNKNOWN", "geraet")
    assert "geraet/1" not in fake.run("status").data["features"]
    result = fake.device()
    assert result.reason == bridge.NICHT_VERFUEGBAR and result.data is None


def test_the_old_autocue_knows_no_geraet(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    assert fake.device().reason == bridge.NICHT_VERFUEGBAR


def test_a_running_build_reports_device_and_problem(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "9")
    assert fake.run("lernen", "--neu").ok
    for _ in range(3):
        learning = fake.run("lernstand").data["learning"]
    assert (learning["state"], learning["device"], learning["device_problem"]) == ("laeuft", "cpu", "keine_karte")


def test_memory_fallback_running_and_in_the_result(fake, monkeypatch):
    """Nachtrag 04.12.2026 (Vertrag 5): device cuda + speicher_reicht_nicht —
    der Satz dazu steht in detail (laufend) und in last.message."""
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE", "cuda")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE_PROBLEM", "speicher_reicht_nicht")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "4")
    assert fake.run("lernen", "--neu").ok
    seen = [fake.run("lernstand").data["learning"] for _ in range(4)]
    training = next(item for item in seen if item.get("phase") == "training")
    assert (training["device"], training["device_problem"]) == ("cuda", "speicher_reicht_nicht")
    # Form wie echt seit A8/A10 (Stufe fein F4): detail "<komponente>: neu ohne Grafikkarte"
    assert training["detail"] == "crnn: neu ohne Grafikkarte"
    last = seen[-1]["last"]
    assert seen[-1]["state"] == "bereit" and last["result"] == "uebernommen"
    assert (last["device"], last["device_problem"]) == ("cuda", "speicher_reicht_nicht")
    assert "crnn: Grafikspeicher reicht nicht (CUDA out of memory)" in last["message"]


# ---------------------------------------------------------------------------
# Worker und Dienst
# ---------------------------------------------------------------------------

def test_worker_and_service_know_device_check():
    from musicautomate.gui.widgets import autocue_service
    assert AutoCueWorker.ACTIONS["device_check"] == ("device_check", False, True)
    assert "device_check" in autocue_service.SETUP_ACTIONS


def test_explain_unavailable_for_device_check():
    from musicautomate.core import autocue_setup as setup
    assert setup.explain_unavailable("device_check", ["einrichten/1"]).kind == setup.KIND_OLD
    assert setup.explain_unavailable("device_check", ["geraet/1"]).kind == setup.KIND_USAGE


# ---------------------------------------------------------------------------
# Statuszeile und Chip
# ---------------------------------------------------------------------------

NEW = ("einrichten/1", "lernen-neu/1", "lernstand/1", "setup/1", "raster/1", "geraet/1")


def snap(learning):
    return view.Snapshot(enabled=True, available=True, reason="ok", checked_at="2026-12-04T11:59:00",
                         serato_running=False, model_available=True, model_version="fake-20261116",
                         features=NEW, learning=learning)


def build(**kw):
    out = {"state": "laeuft", "auto": False, "due": False, "trusted_new": 0, "threshold": None,
           "phase": "training", "phase_n": 3, "phase_total": 5, "done": 1, "total": 4, "detail": None,
           "last": None}
    out.update(kw)
    return out


def test_a_build_without_graphics_card_warns_in_the_status_line_and_chip():
    s = snap(build(device="cpu", device_problem="kein_cuda_build"))
    text, failed = view.learning_segment(s, NOW)
    assert text == ("Modell wird gebaut – Schritt 3 von 5: Modell trainieren (1/4) – ohne Grafikkarte – nicht "
                    "empfohlen (torch ohne Grafikkarten-Unterstützung)") and not failed
    chip = next(c for c in view.page_view(s, now=NOW).chips if c.key == view.CHIP_LEARNING)
    assert "ohne Grafikkarte – nicht empfohlen" in chip.tooltip


def test_memory_fallback_is_a_note_not_an_error():
    s = snap(build(device="cuda", device_problem="speicher_reicht_nicht",
                   detail="crnn: Grafikspeicher voll, rechnet auf dem Prozessor"))
    text, failed = view.learning_segment(s, NOW)
    assert not failed
    assert text == ("Modell wird gebaut – Schritt 3 von 5: Modell trainieren (1/4) – Der Grafikspeicher reichte "
                    "nicht für alles – ein Teil läuft ohne Grafikkarte und dauert länger. – crnn: Grafikspeicher "
                    "voll, rechnet auf dem Prozessor")
    assert view.strip_view(s, NOW).tone != view.TONE_ERROR


def test_a_build_with_graphics_card_has_no_note():
    s = snap(build(device="cuda", device_problem=None))
    assert view.learning_segment(s, NOW)[0] == "Modell wird gebaut – Schritt 3 von 5: Modell trainieren (1/4)"


@pytest.mark.parametrize("reason, message, error, expected", [
    ("abgebrochen", "Interner Fehler: ModuleNotFoundError: No module named 'torch'", None,
     "die Geräteprüfung von Auto-Cue ist abgestürzt (ModuleNotFoundError: No module named 'torch')"),
    ("fehler", "Interner Fehler: RuntimeError: CUDA", None,
     "die Geräteprüfung von Auto-Cue ist abgestürzt (RuntimeError: CUDA)"),
    ("abgebrochen", None, "autocue endete ohne Ergebnis", "die Geräteprüfung von Auto-Cue ist abgestürzt "
                                                         "(autocue endete ohne Ergebnis)"),
    ("zeitlimit", None, "Zeitlimit 180 s", "die Geräteprüfung von Auto-Cue hat nicht rechtzeitig geantwortet"),
    ("ledger_fehler", None, None, "Auto-Cue kann seinen Zustandsordner nicht lesen oder beschreiben – "
                                  "Speicherplatz und Zugriffsrechte prüfen."),  # Stufe fein F6.2
    ("seltsam", "", None, "autocue hat abgelehnt: seltsam"),
])
def test_device_failure_text(reason, message, error, expected):
    """Zusammenbau 04.12.2026: ein abgestuerztes geraet
    zeigte "autocue hat abgelehnt: abgebrochen – Interner Fehler: …" (ein
    Absturz ist keine Ablehnung). Absicht: eigener Text mit dem Kern der
    Meldung, Zeitlimit eigens, bekannte Gruende wie refusal_text."""
    from musicautomate.core import autocue_setup as setup
    doc = {"reason": reason, "message": message} if message is not None else None
    assert setup.device_failure_text(reason, doc, error) == expected
