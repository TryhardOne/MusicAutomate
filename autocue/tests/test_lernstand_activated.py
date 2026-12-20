"""learning.last.activated: was the built version ever switched on? (stage int2, 04.12.2026)

Occasion: MusicAutomate reads last.activated to decide whether "new model built - not active yet"
and "use model ..." are shown (core/autocue_view.py pending_model). autocue always sent false
(train.py writes it so; contract 4.2/5). After "modell --zurueck" from a version the user had
switched on, the app showed that hint and button for a version the user had left on purpose.
Rule: last.activated is true as soon as last.version was ever switched on - active now, the
pointer's "previous", or named by a "model_switched" event of the ledger. It is computed when
the learning object is built (no second writer of train/status.json): the pointer first, the
ledger only when the pointer does not decide; an unreadable pointer or ledger never fails
lernstand (then false, as before).
"""

import json
from pathlib import Path

import pytest

from autocue import cli, registry, state, trainstate
from fake_cue_model import write_production

V1, V2, V3 = "v-20261204-1000", "v-20261204-1100", "v-20261204-1200"


@pytest.fixture(autouse=True)
def no_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every computer but the owner's: no factory model."""
    monkeypatch.setattr(registry, "FACTORY_DIR", tmp_path / "kein-werk")


def call(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"], serato_check=lambda: [])
    return code, json.loads(capsys.readouterr().out)


def build(version: str) -> None:
    """A finished run that committed version (inactive, as train.py leaves it)."""
    write_production(registry.stage_dir(version), gain=2.0)
    registry.commit(version, {"status": registry.ACCEPTED, "parent": None, "n_train": 8})
    run = "2026" + version[6:10] + "-" + version[11:] + "00"
    path = trainstate.status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "format": trainstate.STATUS_FORMAT, "state": trainstate.FINISHED, "run": run,
        "last": {"run": run, "finished_at": "2026-12-04T12:00:00+01:00", "result": "uebernommen", "reason": None,
                 "activated": False, "version": version,
                 "message": "Neues Modell aus 8 Tracks gebaut (noch nicht aktiv)."}}), encoding="utf-8")


def use(capsys, version: str) -> None:
    code, document = call(capsys, "modell", "--verwenden", version)
    assert (code, document["reason"]) == (0, "ok"), document


def back(capsys) -> None:
    code, document = call(capsys, "modell", "--zurueck")
    assert (code, document["reason"]) == (0, "ok"), document


def seen(capsys) -> tuple[str, bool, str | None]:
    """(last.version, last.activated, model.version) of lernstand; status gives the same learning."""
    code, document = call(capsys, "lernstand")
    assert (code, document["reason"]) == (0, "ok")
    last = document["learning"]["last"]
    _, status = call(capsys, "status")
    assert status["learning"]["last"] == last
    return last["version"], last["activated"], document["model"]["version"]


def test_a_built_version_is_not_activated_until_it_is_used(capsys):
    """Ablauf a: built, not used -> false; used -> true."""
    build(V1)
    assert seen(capsys) == (V1, False, None)
    use(capsys, V1)
    assert seen(capsys) == (V1, True, V1)


def test_switching_back_from_the_built_version_keeps_it_activated(capsys):
    """Ablauf b: v1 used, v2 built and used, --zurueck -> v2 was active: true; --zurueck again: true."""
    build(V1)
    use(capsys, V1)
    build(V2)
    use(capsys, V2)
    back(capsys)
    assert seen(capsys) == (V2, True, V1)
    back(capsys)
    assert seen(capsys) == (V2, True, V2)


def test_a_newer_build_after_switching_back_is_not_activated(capsys):
    """Ablauf c: as b, then v3 built and not used -> false for v3."""
    build(V1)
    use(capsys, V1)
    build(V2)
    use(capsys, V2)
    back(capsys)
    build(V3)
    assert seen(capsys) == (V3, False, V1)


def test_a_version_neither_active_nor_previous_is_found_in_the_ledger(capsys):
    """Ablauf d: v1, v2, v3 each built and used; then verwenden v2, verwenden v1: v3 is neither
    active nor "previous" - the ledger's model_switched event decides (true)."""
    for version in (V1, V2, V3):
        build(version)
        use(capsys, version)
    use(capsys, V2)
    use(capsys, V1)
    pointer = registry.read_pointer()
    assert (pointer["version"], pointer["previous"]) == (V1, V2)
    assert seen(capsys) == (V3, True, V1)


def test_the_pointer_decides_first_and_the_ledger_is_read_only_when_needed(capsys, monkeypatch):
    """Cost: lernstand is asked every few seconds during a build. The ledger (it grows with every
    write) is read only when the pointer does not name the version - once per lernstand."""
    reads: list[str] = []
    real = trainstate._switched_in_ledger
    monkeypatch.setattr(trainstate, "_switched_in_ledger", lambda version: reads.append(version) or real(version))
    build(V1)
    use(capsys, V1)
    build(V2)
    use(capsys, V2)
    back(capsys)
    reads.clear()
    assert seen(capsys)[1] is True  # previous
    assert reads == []
    build(V3)
    _, document = call(capsys, "lernstand")
    assert document["learning"]["last"]["activated"] is False
    assert reads == [V3]


def test_other_outcomes_are_left_alone(capsys):
    """Only a built version ("uebernommen" with a version) is looked up; nothing is read otherwise."""
    path = trainstate.status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    last = {"run": "20261204-100000", "result": "abgebrochen", "reason": None, "activated": False,
            "version": None, "message": "Lernlauf abgebrochen."}
    path.write_text(json.dumps({"state": trainstate.FINISHED, "run": last["run"], "last": last}), encoding="utf-8")
    _, document = call(capsys, "lernstand")
    assert document["learning"]["last"] == last


def test_an_unreadable_pointer_and_ledger_never_fail_lernstand(capsys):
    """current.json broken and the ledger a folder (unreadable): lernstand ok/0, activated false."""
    build(V1)
    registry.pointer_path().parent.mkdir(parents=True, exist_ok=True)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    state.ledger_path().mkdir(parents=True)
    code, document = call(capsys, "lernstand")
    assert (code, document["reason"]) == (0, "ok")
    assert document["learning"]["last"]["activated"] is False


def test_an_unreadable_pointer_is_false_even_when_the_ledger_knows_the_switch(capsys):
    """Stage int2: current.json broken, no factory model (every new user) -
    no model is active. The ledger still names the switch to v1; reading it made last.activated
    true, and MusicAutomate showed "new model active" next to "no model" and offered a new build
    instead of "use model ..." (which repairs the pointer). Rule: an unreadable pointer gives
    false, as before."""
    build(V1)
    use(capsys, V1)
    registry.pointer_path().write_text("{kaputt", encoding="utf-8")
    code, document = call(capsys, "lernstand")
    assert (code, document["learning"]["last"]["activated"], document["model"]["version"]) == (0, False, None)
    _, status = call(capsys, "status")
    assert status["learning"]["last"]["activated"] is False


def test_a_running_build_still_reports_whether_the_earlier_one_was_switched_on(capsys):
    """Stage int2: while a run holds train.lock, last is the outcome before it
    and gets "activated" just the same. v1 used, v2 built and used, --zurueck, a third build runs:
    last is still v2 (it was active, now "previous") - true. Without it the app would offer
    "use model ..." for v2 during the whole build."""
    build(V1)
    use(capsys, V1)
    build(V2)
    use(capsys, V2)
    back(capsys)
    path = trainstate.status_path()
    before = json.loads(path.read_text(encoding="utf-8"))["last"]
    run = "20261204-130000"
    path.write_text(json.dumps({"format": trainstate.STATUS_FORMAT, "state": trainstate.RUNNING, "run": run,
                                "phase": "scan", "phase_n": 1, "last": before}), encoding="utf-8")
    learning = trainstate.learning_object(probe=lambda: (True, {"run": run, "pid": 4242}))
    assert (learning["state"], learning["last"]["version"], learning["last"]["activated"]) == (
        trainstate.RUNNING, V2, True)
    # the run has not written its status yet: the earlier outcome is "last" - also looked up
    path.write_text(json.dumps({"format": trainstate.STATUS_FORMAT, "state": trainstate.FINISHED,
                                "run": "20261204-110000", "last": before}), encoding="utf-8")
    learning = trainstate.learning_object(probe=lambda: (True, {"run": run, "pid": 4242}))
    assert (learning["state"], learning["last"]["version"], learning["last"]["activated"]) == (
        trainstate.RUNNING, V2, True)


def test_a_torn_or_foreign_ledger_line_is_skipped(capsys):
    """A torn last line or a line of another event that names the version (e.g. a planned write
    with model.version) does not count; only a model_switched event to that version does."""
    build(V1)
    ledger = state.ledger_path()
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text(json.dumps({"event": "planned", "model": {"version": V1}}) + "\n"
                      + json.dumps({"event": "model_switched", "previous": V1, "version": V2}) + "\n"
                      + '{"event": "model_switched", "version": "' + V1, encoding="utf-8")
    code, document = call(capsys, "lernstand")
    assert (code, document["learning"]["last"]["activated"]) == (0, False)
