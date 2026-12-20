"""core/autocue_setup: Deutung von "nicht_verfuegbar" bei den Befehlen der
Einrichtung (Vertrag contract_autocue_ma_einrichtung.md Abschnitt 1 "features").

Anlass: Ein altes autocue (STUDIOPC, dort bleibt alles wie es war) kennt einrichten/lernen
--neu nicht: argparse endet mit Exit 2 OHNE Dokument, die Bruecke meldet
nicht_verfuegbar. Dasselbe passiert bei einem Tippfehler in einer Option eines
NEUEN autocue. Ursache der Verwechslungsgefahr: beides sieht fuer die Bruecke
gleich aus. Absicht: die reine Funktion unterscheidet ueber "features" des
letzten bekannten Dokuments — Faehigkeit vorhanden = Aufruffehler (mit dem
Ende der Ausgabe als Detail), sonst = altes autocue.
"""

from __future__ import annotations

import pytest

from musicautomate.core import autocue_setup as setup

NEW = ["einrichten/1", "lernen-neu/1", "lernstand/1", "setup/1", "raster/1"]


def test_features_of_documents():
    assert setup.features_of(None) is None
    assert setup.features_of("x") is None
    assert setup.features_of({"schema": "autocue-ma/1"}) == ()
    assert setup.features_of({"features": "einrichten/1"}) == ()
    assert setup.features_of({"features": NEW + [5, None]}) == tuple(NEW)


def test_can_build_model_and_set_up():
    assert setup.can_build_model(NEW) and setup.can_set_up(NEW)
    assert not setup.can_build_model(()) and not setup.can_set_up(())
    assert not setup.can_build_model(None) and not setup.can_set_up(None)


@pytest.mark.parametrize("action, feature", [
    ("setup_check", "einrichten/1"), ("setup_apply", "einrichten/1"),
    ("train", "lernen-neu/1"), ("train_cancel", "lernen-neu/1"), ("lernstand", "lernstand/1"),
])
def test_known_capability_means_a_usage_error(action, feature):
    found = setup.explain_unavailable(action, [feature], ["usage: autocue ...", "autocue: error: --x"])
    assert found.kind == setup.KIND_USAGE
    assert found.detail == "autocue: error: --x"
    assert "Aufruf" in found.text


@pytest.mark.parametrize("features", [None, (), ["setup/1"]])
def test_without_the_capability_it_is_an_old_autocue(features):
    found = setup.explain_unavailable("train", features, ["autocue: error: invalid choice: 'lernen'"])
    assert found.kind == setup.KIND_OLD
    assert found.text == ("dieses autocue kann kein eigenes Modell bauen – in den Einstellungen das "
                          "Ordnerfeld leeren, um das mitgelieferte zu benutzen")
    assert found.detail == "autocue: error: invalid choice: 'lernen'"


def test_an_action_without_a_feature_is_a_usage_error_only_with_features():
    """modell --verwenden gibt es schon im alten autocue: nicht_verfuegbar
    heisst dort immer "Aufruf abgelehnt"."""
    assert setup.explain_unavailable("model_use", None, []).kind == setup.KIND_USAGE
    assert setup.explain_unavailable("model_use", None, []).detail == ""


def test_texts_are_translated_lazily(monkeypatch):
    from musicautomate.core import i18n
    monkeypatch.setattr(i18n, "_current_language", "en")
    found = setup.explain_unavailable("train", (), [])
    assert found.text == ("this autocue cannot build its own model – clear the folder field in "
                          "Settings to use the bundled one")
