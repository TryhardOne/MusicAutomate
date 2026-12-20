"""learning.last.activated nach bewusstem Zurueckschalten (Stufe int2, 04.12.2026).

Anlass (Zusammenbau 04.12.2026): Modell 1 bauen und
verwenden, Modell 2 bauen und verwenden, "modell --zurueck" — die App zeigte
dauerhaft "Neues Modell gebaut – noch nicht aktiv", den Chip "Modell nicht
aktiv" und den Knopf "Modell verwenden …" fuer einen Stand, den der Nutzer
absichtlich verlassen hat. Ursache: pending_model liest schon
learning.last.activated, autocue lieferte das Feld aber immer false.
Entschieden: beheben. Regel (Vertrag 5, neu): last.activated ist true, sobald
last.version schon einmal eingeschaltet war (aktiv, "previous" des Zeigers
oder ein model_switched im Ledger). Die Attrappe bildet dieselbe Regel ab; die
Ablaeufe a-e laufen hier gegen sie ueber die echte Bruecke, a und b zusaetzlich
im Verbundtest mit dem echten autocue (tests/test_autocue_real_learning.py).
Dazu die Anzeige: ein gebautes Modell, das schon einmal aktiv war, aber jetzt
NICHT das aktive ist, heisst nicht "Neues Modell aktiv".
"""

from __future__ import annotations

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_view as view
from tests.test_autocue_real_learning import NOW, Side, screen
from tests.test_fake_autocue_setup import FAKE_DIR, fake  # noqa: F401  (Fixture)

PENDING = "Neues Modell gebaut – noch nicht aktiv"
USE = "Modell verwenden …"


@pytest.fixture
def side(fake, monkeypatch):
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    found = Side({"autocue_enabled": False, "autocue_dir": str(FAKE_DIR), "library_dir": str(fake.library)},
                 fake.work, fake.library, None)
    assert bridge.setup_apply(found.cfg, found.library, **found.kw()).reason == "ok"
    return found


def build(side: Side) -> str:
    assert bridge.launch_training(side.cfg, **side.kw()).reason == "ok"
    last = side.learning()["last"]
    assert last["result"] == "uebernommen"
    return last["version"]


def use(side: Side, version: str) -> None:
    assert bridge.use_model(side.cfg, version, **side.kw()).reason == "ok"


def back(side: Side) -> None:
    assert bridge.run(side.cfg, "modell", ["--zurueck"], timeout_s=60, **side.kw()).reason == "ok"


def look(side: Side) -> tuple:
    """(last.version, last.activated, model.version, pending, Anzeige)."""
    side.status()
    last = side.learning()["last"]
    shown = screen(side)
    return last["version"], last["activated"], side.snap.model_version, view.pending_model(side.snap), shown


def no_hint(shown: dict) -> None:
    assert "noch nicht aktiv" not in shown["strip"] and PENDING != shown["empty"], shown
    assert all(text != "Modell nicht aktiv" for text, _v, _t in shown["chips"]), shown
    assert shown["setup"][0] != USE, shown


def test_a_built_model_until_it_is_used(side):
    """Ablauf a: bauen, nicht verwenden -> Hinweis da; verwenden -> weg."""
    v1 = build(side)
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (v1, False, None, v1)
    assert shown["setup"] == (USE, view.SETUP_STEP_RESULT) and "noch nicht aktiv" in shown["strip"]
    use(side, v1)
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (v1, True, v1, None)
    no_hint(shown)


def test_switching_back_from_a_used_build_shows_no_hint(side):
    """Ablauf b: v1 verwenden, v2 bauen + verwenden, --zurueck -> KEIN Hinweis
    (v2 war aktiv) und auch nicht "Neues Modell aktiv" (aktiv ist v1);
    noch einmal --zurueck -> keiner."""
    v1 = build(side)
    use(side, v1)
    v2 = build(side)
    use(side, v2)
    back(side)
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (v2, True, v1, None)
    no_hint(shown)
    assert "Neues Modell aktiv" not in shown["strip"], shown
    back(side)
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (v2, True, v2, None)
    no_hint(shown)


def test_a_newer_build_after_switching_back_gets_the_hint(side):
    """Ablauf c: wie b, dann v3 bauen (nicht verwenden) -> Hinweis fuer v3."""
    v1 = build(side)
    use(side, v1)
    v2 = build(side)
    use(side, v2)
    back(side)
    v3 = build(side)
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (v3, False, v1, v3)
    assert shown["setup"] == (USE, view.SETUP_STEP_RESULT) and "noch nicht aktiv" in shown["strip"]


def test_a_build_used_long_ago_shows_no_hint(side):
    """Ablauf d: v1, v2, v3 je gebaut und verwendet; dann verwenden v2,
    verwenden v1 (v3 ist weder aktiv noch "previous") -> kein Hinweis fuer v3."""
    versions = []
    for _ in range(3):
        versions.append(build(side))
        use(side, versions[-1])
    use(side, versions[1])
    use(side, versions[0])
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (versions[2], True, versions[0], None)
    no_hint(shown)
    assert "Neues Modell aktiv" not in shown["strip"], shown


def break_pointer(side: Side) -> None:
    """models/current.json kaputt — wie beim echten autocue (registry.read_pointer)."""
    import os
    pointer = os.path.join(os.environ["FAKE_AUTOCUE_STATE_DIR"], "models", "current.json")
    os.makedirs(os.path.dirname(pointer), exist_ok=True)
    with open(pointer, "w", encoding="utf-8") as fh:
        fh.write("{kaputt")


def test_a_broken_pointer_without_factory_model_offers_use_model(side):
    """Anlass (Stufe int2): current.json kaputt, kein
    Werksmodell (jeder neue Nutzer): es ist KEIN Modell aktiv. Das echte
    autocue sah im Ledger nach und meldete activated true; die App zeigte
    "Neues Modell aktiv" neben "kein Modell" und bot "Modell bauen …" an.
    Absicht (unlesbarer Zeiger -> false): activated false, der
    Hinweis und "Modell verwenden …" sind da; verwenden stellt den Zeiger
    wieder her, danach kein Hinweis."""
    v1 = build(side)
    use(side, v1)
    break_pointer(side)
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (v1, False, None, v1)
    assert shown["setup"] == (USE, view.SETUP_STEP_RESULT), shown
    assert "Neues Modell aktiv" not in shown["strip"] and "noch nicht aktiv" in shown["strip"], shown
    warning = side.status().data["model"]["warning"]
    assert "ist beschädigt" in warning and "kein Modell aktiv" in warning, warning
    use(side, v1)
    version, activated, model, pending, shown = look(side)
    assert (version, activated, model, pending) == (v1, True, v1, None)
    no_hint(shown)


def test_the_old_autocue_is_unchanged(fake, monkeypatch):
    """Ablauf e: altes autocue (Attrappe im Modus "altes autocue", ausdruecklich
    eingestellter Ordner): kein learning im neuen Schema, kein Hinweis, kein
    Einstieg — modell --verwenden/--zurueck aendern daran nichts (wie am
    Vergleichsstand vor der Stufe int2 gemessen)."""
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    monkeypatch.setenv("FAKE_AUTOCUE_MODEL_VERSION", "werk-20261116")
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "STUDIOPC")
    old = Side({"autocue_enabled": True, "autocue_dir": str(FAKE_DIR), "library_dir": str(fake.library)},
               fake.work, fake.library, None)
    old.status()
    before = screen(old)
    assert bridge.use_model(old.cfg, "werk-20261116", **old.kw()).reason == "ok"
    assert bridge.run(old.cfg, "modell", ["--zurueck"], timeout_s=60, **old.kw()).reason == "ok"
    old.status()
    assert screen(old) == before
    assert view.pending_model(old.snap) is None and old.snap.learning == {"state": "nicht_verfuegbar"}
    assert before["setup"] == (None, "") and before["strip"] == "Auto-Cue: nichts zu tun.", before
