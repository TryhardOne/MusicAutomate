"""ledger_fehler im Log des Dienstes: der Rat kommt beim Nutzer an (Stufe fein2, 05.12.2026).

Anlass: offener Rest der Stufe fein. Scheitert ein Auftrag des Dienstes (Cues setzen,
Zuruecknehmen, Status, lernen --auto) mit ledger_fehler, zeigte die
Kopfzeile "Fehler – Details im Log", und im Log stand nur "Auto-Cue-Fehler:
<rohe deutsche Meldung von autocue>". Den Klartext mit Rat
(autocue_setup.refusal_text: Zustandsordner, Speicherplatz, Zugriffsrechte)
sah der Nutzer nur im Einrichtungsdialog.
Ursache: AutoCueService._log_error kannte nur den Grund und die Meldung, nie
das Dokument (state_dir) und nie refusal_text.
Absicht: dasselbe Muster wie der Dialog (_failure): "Auto-Cue-Fehler:
<Klartext> – <Meldung von autocue>", die Meldung bleibt deutsch (auch in der
englischen Oberflaeche). Andere Gruende bleiben Zeichen fuer Zeichen.

Gegen die Attrappe tests/fake_autocue ueber die echte Bruecke, mit einem
Zustandsordner ohne Rechte (wie tests/test_autocue_fein_reste.py) — nie das
echte autocue, nie die echte Library.
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import i18n
from musicautomate.gui.widgets import preview_player
from musicautomate.gui.widgets.autocue_service import AutoCueService
from tests.test_autocue_service import app, entry, wait_until  # noqa: F401  (Fixtures)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
ADVICE = {
    "de": "Auto-Cue kann seinen Zustandsordner {path} nicht lesen oder beschreiben – Speicherplatz und "
          "Zugriffsrechte prüfen.",
    "en": "Auto-Cue cannot read or write its state folder {path} – check free space and access permissions.",
}
PREFIX = {"de": "Auto-Cue-Fehler: ", "en": "Auto-Cue error: "}


@pytest.fixture
def world(app, tmp_path, monkeypatch):
    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("Rechte lassen sich hier nicht entziehen")
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(state))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", "DJ-LAPTOP")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "1")
    monkeypatch.delenv("MUSICAUTOMATE_NO_AUTOCUE", raising=False)
    monkeypatch.setattr(preview_player, "claim_files", lambda p, *a, **k: None)
    monkeypatch.setattr(preview_player, "unlock_paths", lambda p: None)
    lib = tmp_path / "Musik"
    track = lib / "Techno" / "A - One.mp3"
    track.parent.mkdir(parents=True)
    track.write_bytes(b"")
    cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR), "autocue_auto_write": False,
           "autocue_auto_learn": False, "autocue_learn_threshold": 100, "library_dir": str(lib)}
    # ein eingerichteter Rechner mit eigenem, eingeschaltetem Modell (Cues setzen geht)
    w0 = tmp_path / "w0"
    assert bridge.setup_apply(cfg, str(lib), work_dir=w0).ok
    assert bridge.launch_training(cfg, work_dir=w0).ok
    last = None
    for _ in range(10):
        found = bridge.learning_of(bridge.learning_state(cfg, work_dir=w0, require_enabled=False))
        last = found.get("last")
        if found.get("state") != "laeuft" and isinstance(last, dict) and last.get("version"):
            break
    assert isinstance(last, dict) and last.get("result") == "uebernommen", last
    assert bridge.use_model(cfg, last["version"], work_dir=w0).ok
    history = type("H", (), {"pending_entries": staticmethod(lambda _lib, **kw: ([entry(track)], []))})()
    service = AutoCueService(serato_probe=lambda: [], history=history, config=lambda: cfg,
                             work_dir=tmp_path / "work")
    logs, snaps = [], []
    service.log.connect(lambda text, level: logs.append((text, level)))
    service.changed.connect(snaps.append)

    class World:
        pass

    w = World()
    w.service, w.logs, w.snaps, w.state = service, logs, snaps, state
    yield w
    state.chmod(0o755)
    service.stop()
    wait_until(lambda: service._job is None and service._probe_worker is None, 5)
    service.deleteLater()
    QCoreApplication.processEvents()


def _idle(service):
    return service._job is None and service._want_status is None


def _start_ready(w):
    w.service.start()
    assert wait_until(lambda: w.service.snapshot().has_status and _idle(w.service), 30), w.logs
    assert w.service.snapshot().ready == 1, w.logs


def _raw_message(w):
    """Die Meldung von autocue zum ersten ledger_fehler: so steht sie als
    Einzelheit im Snapshot (snapshot_failed), unveraendert von autocue."""
    assert wait_until(lambda: any(s.reason == "ledger_fehler" for s in w.snaps), 30), w.logs
    raw = next(s.error for s in w.snaps if s.reason == "ledger_fehler")
    assert raw
    return raw


def _expected(language, raw_message, state):
    return PREFIX[language] + ADVICE[language].format(path=str(state)) + " – " + raw_message


@pytest.mark.parametrize("language", ["de", "en"])
def test_a_failed_write_with_a_ledger_error_logs_the_advice_with_the_path(world, monkeypatch, language):
    monkeypatch.setattr(i18n, "_current_language", language)
    _start_ready(world)
    world.state.chmod(0)
    world.service.write_now()
    raw = _raw_message(world)
    line = _expected(language, raw, world.state)
    assert wait_until(lambda: (line, "alert") in world.logs, 30), world.logs
    assert world.service.snapshot().reason == "ledger_fehler"   # die Kopfzeile bleibt ein Fehler


@pytest.mark.parametrize("language", ["de", "en"])
def test_a_failed_undo_with_a_ledger_error_logs_the_advice_with_the_path(world, monkeypatch, language):
    monkeypatch.setattr(i18n, "_current_language", language)
    _start_ready(world)
    world.service.write_now()
    assert wait_until(lambda: world.service.snapshot().last_run is not None and _idle(world.service), 30), \
        world.logs
    run_id = world.service.snapshot().last_run["run"]
    assert run_id
    world.state.chmod(0)
    world.service.undo_last()
    raw = _raw_message(world)
    line = _expected(language, raw, world.state)
    assert wait_until(lambda: (line, "alert") in world.logs, 30), world.logs
    assert world.service.snapshot().reason == "ledger_fehler"


def test_without_a_message_only_the_advice_stands_and_the_same_error_is_logged_once(app, tmp_path, monkeypatch):
    """Fehlt die Meldung, steht nur der Klartext da; die Regel "derselbe
    Fehler hintereinander nur einmal" (_logged_error) bleibt."""
    monkeypatch.setattr(i18n, "_current_language", "de")
    service = AutoCueService(serato_probe=lambda: [], config=lambda: {}, work_dir=tmp_path / "work")
    logs = []
    service.log.connect(lambda text, level: logs.append((text, level)))
    try:
        service._log_error("ledger_fehler", None, {"state_dir": "C:/st"})
        service._log_error("ledger_fehler", None, {"state_dir": "C:/st"})
        assert logs == [(PREFIX["de"] + ADVICE["de"].format(path="C:/st"), "alert")]
    finally:
        service.deleteLater()
        QCoreApplication.processEvents()
