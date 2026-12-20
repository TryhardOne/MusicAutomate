"""vorschlag names a move of a loaded model to the CPU exactly once (stage "fein" F6.8, rest of A10).

Since A10 a loaded model that runs out of graphics memory in predict_proba moves to the CPU once instead of
failing (EnsembleModel.load -> _watch). vorschlag said so nowhere: the proposals came slower without a reason.
Rule: after the prediction vorschlag names every move exactly once - one line on stderr in the text output,
in the JSON document additively as model.moved (only when there was a move: otherwise not one byte changes).
With --cpu there is no card, so there is never a note. The exit code and every other field stay.

As in tests/test_rueckfall_meldung.py the card is simulated in-process (_predict_on_card): an attempt on
"cuda" raises the card's real out-of-memory error. A loaded ensemble lands on the card unless --cpu hid it
(CUDA_VISIBLE_DEVICES=-1, cli.CPU_ENV) - that is how torch behaves; only a real card shows the rest.

Stage "fein": the line first repeated the component's note from the
training's evaluation ("Grafikspeicher reichte bei der Bewertung nicht"), but vorschlag evaluates
nothing - it proposes for the user's tracks. vorschlag now says it in its own sentence
(vorschlag_move_text): "Der Grafikspeicher reichte beim Vorschlagen nicht (<Grund>) - der Modellteil
<komponente> hat ab da auf der CPU gerechnet"; the same sentence in model.moved.
"""

import json
import os
from pathlib import Path

import pytest
import torch
from test_cli import default_backups, production, run_cli, tone_mp3, track  # noqa: F401 - fixtures
from test_fitcontrol_models import train  # noqa: F401 - fixture
from test_rueckfall_meldung import CRNN_COMPONENT, REAL, _predict_on_card, moved_note

from autocue import cli, predict
from autocue.decode import DecodeParams
from autocue.ensemble import EnsembleModel
from autocue.models.crnn import CrnnModel


@pytest.fixture
def card(train, monkeypatch, tmp_path):  # noqa: F811
    """The production model: a fitted ensemble (crnn), loaded onto the simulated card unless --cpu hid it."""
    for name in ("CUDA_VISIBLE_DEVICES", "AUTOCUE_THREADS"):  # --cpu sets them with setdefault: restore after
        monkeypatch.setenv(name, "x")
        monkeypatch.delenv(name)
    ensemble = EnsembleModel([CRNN_COMPONENT])
    ensemble.fit(train)
    saved = tmp_path / "modell"
    ensemble.save(saved)
    loaded: list[EnsembleModel] = []

    def load(explicit=None):
        model = EnsembleModel.load(saved)
        if os.environ.get("CUDA_VISIBLE_DEVICES") != "-1":
            model.models[0].device = torch.device("cuda")
        loaded.append(model)
        return predict.Production(model, DecodeParams(), {"recipe": "test"}, saved, "autocue.ensemble.EnsembleModel",
                                  version="test")

    monkeypatch.setattr(predict, "load_production", load)
    # the app's runs (--ergebnis) propose only inside the library
    monkeypatch.setattr(cli, "LIBRARY_ROOT", tmp_path / "music")
    return loaded


def proposing_note(name: str, reason: str = "CUDA out of memory") -> str:
    return (f"Der Grafikspeicher reichte beim Vorschlagen nicht ({reason}) \u2013 der Modellteil {name} hat ab da "
            "auf der CPU gerechnet")


def _vorschlag(run_cli, files, *extra):  # noqa: F811
    return run_cli("vorschlag", *files, *extra, model=False)


@pytest.mark.parametrize("fails", [True, False], ids=["umzug", "ohne_umzug"])
def test_vorschlag_names_a_move_once_in_the_text_and_in_the_document(card, run_cli, track, monkeypatch,  # noqa: F811
                                                                    tmp_path, fails):
    files = [track("Techno/a.mp3"), track("Techno/b.mp3")]
    calls = _predict_on_card(monkeypatch, CrnnModel, torch.cuda.OutOfMemoryError(REAL["crnn"]) if fails else None)
    code, out, err = _vorschlag(run_cli, files)
    note = f"Hinweis: {proposing_note('crnn')}."
    assert err.count(note) == (1 if fails else 0), err
    assert "Bewertung" not in err
    assert "Grafikspeicher" not in out
    assert calls[:2] == ["cuda", "cpu"] if fails else set(calls) == {"cuda"}
    target = tmp_path / "out.json"
    code_json, _, err_json = _vorschlag(run_cli, files, "--ergebnis", target)
    assert code_json == code == 0
    doc = json.loads(target.read_text(encoding="utf-8"))
    if fails:
        assert doc["model"]["moved"] == [proposing_note("crnn")]
    else:
        assert "moved" not in doc["model"]
    assert err_json.count(note) == (1 if fails else 0)  # --ergebnis: the text output is still there


def test_with_cpu_there_is_never_a_note(card, run_cli, track, monkeypatch, tmp_path):  # noqa: F811
    files = [track("Techno/a.mp3")]
    calls = _predict_on_card(monkeypatch, CrnnModel, torch.cuda.OutOfMemoryError(REAL["crnn"]))
    target = tmp_path / "out.json"
    code, _out, err = _vorschlag(run_cli, files, "--cpu", "--ergebnis", target)
    assert code == 0 and set(calls) == {"cpu"}
    assert "Grafikspeicher" not in err
    assert "moved" not in json.loads(target.read_text(encoding="utf-8"))["model"]


def test_the_document_is_the_same_but_for_the_note(card, run_cli, track, monkeypatch, tmp_path):  # noqa: F811
    """Exit code and every other field stay (time, run and paths aside)."""
    files = [track("Techno/a.mp3")]
    docs = {}
    for fails in (False, True):
        _predict_on_card(monkeypatch, CrnnModel, torch.cuda.OutOfMemoryError(REAL["crnn"]) if fails else None)
        target = tmp_path / f"out{fails}.json"
        assert _vorschlag(run_cli, files, "--ergebnis", target)[0] == 0
        doc = json.loads(target.read_text(encoding="utf-8"))
        doc.pop("time", None)
        docs[fails] = doc
    moved = docs[True]["model"].pop("moved")
    assert moved == [proposing_note("crnn")]
    assert docs[True] == docs[False]


@pytest.mark.parametrize("note, expected", [
    (moved_note("crnn"), proposing_note("crnn")),
    (moved_note("structnet", "CUDA error: out of memory"), proposing_note("structnet", "CUDA error: out of memory")),
    ("etwas anderes", "etwas anderes"),  # an unknown form stays as it is (nothing is lost)
])
def test_the_sentence_fits_vorschlag(note, expected):
    assert cli.vorschlag_move_text(note) == expected
