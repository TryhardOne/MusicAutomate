"""Unlesbarer Zustandsordner bei lernen/vorschlag --schreiben (Stufe int2, 04.12.2026).

Anlass: Zusammenbau 04.12.2026. Bei Zustandsordner-Rechten 000
antworteten echtes autocue und Attrappe auf "lernen --neu" mit
maschine_nicht_freigegeben/7 — die App bot "Auto-Cue einrichten" an, erst dort
stand der richtige Text. Ursache: die Einrichtungsdatei liess sich nicht lesen,
der Rechner galt deshalb als nicht eingerichtet. Absicht (Vertrag 2):
ledger_fehler/6 mit dem Text von lernstand; 7 bleibt fuer einen lesbaren
Zustandsordner auf einem wirklich nicht eingerichteten Rechner. Gilt fuer
lernen --neu/--auto und vorschlag --schreiben. Hier gegen die Attrappe ueber
die echte Bruecke; Attrappe = echt haelt tests/test_autocue_contract.py fest.
"""

from __future__ import annotations

import os

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_setup as rules
from tests.test_fake_autocue_setup import fake  # noqa: F401  (Fixture)


@pytest.fixture
def locked(fake):
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    assert bridge.setup_apply(fake.cfg, fake.library, work_dir=fake.work).reason == "ok"
    fake.state.chmod(0)
    yield fake
    fake.state.chmod(0o755)


def _lernstand_message(fake) -> str:
    found = bridge.learning_state(fake.cfg, work_dir=fake.work, require_enabled=False)
    assert (found.reason, found.exit_code) == ("ledger_fehler", 6)
    return found.data["message"]


def test_lernen_neu_is_a_ledger_error_with_the_text_of_lernstand(locked):
    started = bridge.launch_training(locked.cfg, work_dir=locked.work)
    assert (started.reason, started.exit_code) == ("ledger_fehler", 6), started.data
    assert started.data["message"] == _lernstand_message(locked)
    assert started.data["message"].startswith("Zustandsordner nicht lesbar: ")
    # der Dialog zeigt den Text zum Zustandsordner, nicht "nicht eingerichtet"
    assert rules.refusal_text(started.reason, started.data).startswith("Auto-Cue kann seinen Zustandsordner ")


def test_lernen_auto_is_a_ledger_error(locked):
    result = bridge.run(locked.cfg, "lernen", ["--auto"], work_dir=locked.work, require_enabled=False,
                        timeout_s=60)
    assert (result.reason, result.exit_code) == ("ledger_fehler", 6), result.data
    assert result.data["message"] == _lernstand_message(locked)


def test_vorschlag_schreiben_is_a_ledger_error(locked):
    track = locked.track("A - B.mp3")
    result = bridge.run(locked.cfg, "vorschlag", ["--schreiben"], entries=[str(track)], work_dir=locked.work,
                        require_enabled=False, timeout_s=60)
    assert (result.reason, result.exit_code) == ("ledger_fehler", 6), result.data
    message = _lernstand_message(locked)
    assert [(f["status"], f["message"]) for f in result.data["files"]] == [
        ("nicht_geschrieben", f"nicht bearbeitet: Ledger-Fehler ({message})")]


def test_a_readable_folder_of_a_computer_not_set_up_stays_7(fake):
    """Reihenfolge und Grund ohne unlesbaren Zustandsordner unveraendert."""
    assert bridge.launch_training(fake.cfg, work_dir=fake.work).reason == "maschine_nicht_freigegeben"
    result = bridge.run(fake.cfg, "lernen", ["--auto"], work_dir=fake.work, require_enabled=False, timeout_s=60)
    assert (result.reason, result.exit_code) == ("maschine_nicht_freigegeben", 7)
