"""GenreSoundService: Stand des Klang-Modell-Baus und die Sperren zwischen
Klang-Prozess, Auto-Cue und Installationen (15.12.2026).

Anlass: Der Bau des Klang-Modells laeuft losgeloest als eigener Prozess mit
torch; die App sieht ihn nur ueber status.json im Ablageordner. Zwei
Einrichtungsdialoge (Auto-Cue, Klang-Modell) installieren torch in dieselbe
Python-Umgebung.
Absicht:
- Der Stand wird im Pool gelesen, nie im GUI-Thread; alle 2 s nur, solange ein
  Bau laeuft oder der Dialog offen ist.
- Waehrend einer Installation startet kein Klang-Prozess (Bau, Geraetepruefung).
- Baut Auto-Cue gerade, startet kein Klang-Bau.
- Laeuft ein Klang-Prozess (Bau, Geraetepruefung, Genre-Lauf), lehnt die
  Installationssperre des AutoCueService jede Installation ab.

Kein Test startet einen Kindprozess: Ablage und Client sind nachgestellt.
"""

from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import copy
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from musicautomate.core import genre_setup as gs
from musicautomate.gui.widgets.autocue_service import AutoCueService
from musicautomate.gui.widgets.genre_sound_service import GenreSoundService
from tests.test_autocue_service import _german, app, settle, wait_until  # noqa: F401  (Fixtures)


class FakeStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.wheels_dir = self.root / "wheels"
        self.log_path = self.root / "build.log"
        self.doc = {"state": "bereit", "last": None}
        self.active = None
        self.versions = set()
        self.reads = 0
        self.stops = 0
        self.block: threading.Event | None = None

    def status(self):
        if self.block is not None:
            self.block.wait(5)
        self.reads += 1
        return copy.deepcopy(self.doc)

    def request_stop(self):
        self.stops += 1
        self.doc["stop_requested"] = True

    def active_version(self):
        return self.active

    def use(self, version):
        if version not in self.versions:
            raise ValueError(version)
        self.active = version


class FakeClient:
    def __init__(self, store: FakeStore):
        self.store = store
        self.device_doc = {"device": "cuda", "problem": None, "torch": "2.15.0", "cuda_build": "13.2",
                           "gpu": {"name": "NVIDIA Testkarte 4 GB", "memory_bytes": 4 << 30}}
        self.device_calls = 0
        self.device_block: threading.Event | None = None
        self.written = []
        self.launched = []
        self.fail: Exception | None = None

    def device_info(self, *, runner=None):
        self.device_calls += 1
        if self.device_block is not None:
            self.device_block.wait(5)
        return dict(self.device_doc)

    def write_examples(self, path, library_dir, choice, counts):
        self.written.append((Path(path), library_dir, choice, counts))

    def start_build(self, store, examples_path, *, device="auto", requested_at=None, popen=None):
        if self.fail is not None:
            raise self.fail
        self.launched.append((store, Path(examples_path), device))
        self.requested_at = requested_at
        self.store.doc = {"state": "laeuft", "phase": "modell", "phase_n": 1, "phase_total": 5, "last": None}


class Harness:
    def __init__(self, tmp_path):
        self.store = FakeStore(tmp_path / "genre")
        self.client = FakeClient(self.store)
        self.autocue = AutoCueService(config=lambda: {}, work_dir=tmp_path / "work", serato_probe=lambda: [])
        self.service = GenreSoundService(autocue=self.autocue, store=self.store, client=self.client)
        self.service.POLL_MS = 50
        self.changes = 0
        self.service.changed.connect(self._changed)
        self.failed = []
        self.service.build_failed.connect(self.failed.append)

    def _changed(self):
        self.changes += 1

    def autocue_building(self):
        snap = self.autocue.snapshot()
        self.autocue._set_snapshot(replace(snap, learning={"state": "laeuft", "auto": False}))

    def dispose(self):
        self.service.stop()
        self.service.deleteLater()
        self.autocue.deleteLater()
        settle(0.05)


@pytest.fixture
def h(app, tmp_path):
    found = Harness(tmp_path)
    yield found
    found.dispose()


CHOICE = SimpleNamespace(tracks=[object()] * 40, per_genre={"Hardcore": 20, "Hard Techno": 20}, too_few=[],
                         ready=True)


# ---------------------------------------------------------------------------
# Stand lesen
# ---------------------------------------------------------------------------

def test_the_status_is_read_in_the_background_after_start(h):
    assert not h.service.status_known()
    assert h.service.status() == {}
    h.service.start()
    assert wait_until(h.service.status_known)
    assert h.service.status()["state"] == "bereit" and not h.service.building()
    assert h.changes >= 1


def test_a_build_running_at_start_is_seen_and_polled_until_it_ends(h):
    """Fall: App waehrend eines Baus geschlossen und neu geoeffnet."""
    h.store.doc = {"state": "laeuft", "phase": "merkmale", "phase_n": 2, "phase_total": 5, "done": 3, "total": 9}
    h.service.start()
    assert wait_until(h.service.building)
    reads = h.store.reads
    assert wait_until(lambda: h.store.reads >= reads + 2, 3), "solange ein Bau laeuft: regelmaessig lesen"
    h.store.doc = {"state": "bereit", "last": {"result": "fertig", "version": "v1"}}
    assert wait_until(lambda: not h.service.building(), 3)
    reads = h.store.reads
    settle(0.3)
    assert h.store.reads == reads, "ohne Bau und ohne Dialog: kein Takt"


def test_the_open_dialog_keeps_the_poll_running(h):
    h.service.start()
    assert wait_until(h.service.status_known)
    h.service.set_dialog_open(True)
    reads = h.store.reads
    assert wait_until(lambda: h.store.reads >= reads + 2, 3)
    h.service.set_dialog_open(False)
    settle(0.15)
    reads = h.store.reads
    settle(0.3)
    assert h.store.reads == reads


def test_the_active_version_comes_with_the_status(h):
    h.store.active = "v7"
    h.service.start()
    assert wait_until(h.service.status_known)
    assert h.service.active_version() == "v7"


# ---------------------------------------------------------------------------
# Bau starten
# ---------------------------------------------------------------------------

def test_start_build_writes_the_examples_and_launches_detached(h):
    h.service.start()
    assert wait_until(h.service.status_known)
    assert h.service.start_build("D:/Musik", CHOICE, {"artists": {}}) is None
    assert h.service.install_guard() == gs.GUARD_BUILD, "ab dem Klick gilt der Bau als laufend"
    assert wait_until(lambda: h.client.launched, 3)
    path, library_dir, choice, counts = h.client.written[0]
    assert path.parent == h.store.root and library_dir == "D:/Musik" and choice is CHOICE
    assert counts == {"artists": {}}
    store, examples, device = h.client.launched[0]
    assert store is h.store and examples == path and device == "auto"
    assert wait_until(h.service.building)
    assert h.service.start_build("D:/Musik", CHOICE, {}) == gs.REFUSE_RUNNING


def test_the_build_gets_the_time_of_the_click(h):
    """Eine Stopp-Datei vom Abbrechen gleich nach dem Klick darf der Bau nicht fuer alt halten."""
    h.service.start()
    assert wait_until(h.service.status_known)
    before = time.time()
    h.service.start_build("D:/Musik", CHOICE, {})
    after = time.time()
    assert wait_until(lambda: h.client.launched, 3)
    assert before <= h.client.requested_at <= after


def test_a_failed_start_is_reported_and_nothing_counts_as_running(h):
    h.client.fail = OSError("kein Python")
    h.service.start()
    assert wait_until(h.service.status_known)
    assert h.service.start_build("D:/Musik", CHOICE, {}) is None
    assert wait_until(lambda: h.failed, 3)
    assert "kein Python" in h.failed[0]
    assert not h.service.building() and h.service.install_guard() is None


def test_an_old_read_does_not_hide_a_just_started_build(h):
    h.service.start()
    assert wait_until(h.service.status_known)
    h.store.block = threading.Event()
    h.service.refresh()                  # liest noch "bereit" ...
    settle(0.05)
    h.service.start_build("D:/Musik", CHOICE, {})
    h.store.block.set()                  # ... und liefert es erst nach dem Start
    assert wait_until(lambda: h.client.launched, 3)
    settle(0.1)
    assert h.service.building()


def test_no_build_while_auto_cue_builds(h):
    h.service.start()
    assert wait_until(h.service.status_known)
    h.autocue_building()
    assert h.service.start_refusal() == gs.REFUSE_AUTOCUE
    assert h.service.start_build("D:/Musik", CHOICE, {}) == gs.REFUSE_AUTOCUE
    settle(0.1)
    assert h.client.launched == []


def test_no_sound_process_during_an_installation(h):
    h.service.start()
    assert wait_until(h.service.status_known)
    token = h.autocue.begin_install()
    assert token is not None
    assert h.service.start_build("D:/Musik", CHOICE, {}) == gs.REFUSE_INSTALL
    assert h.service.check_device() is False
    assert h.service.sound_blocker() == gs.REFUSE_INSTALL
    settle(0.1)
    assert h.client.launched == [] and h.client.device_calls == 0
    h.autocue.release_install(token)
    assert wait_until(lambda: not h.autocue.install_running())
    assert h.service.sound_blocker() is None
    assert h.service.check_device() is True


def test_no_build_while_a_genre_run_uses_the_sound_model(h):
    h.service.start()
    assert wait_until(h.service.status_known)
    h.service.worker_started()
    h.service.worker_started()
    assert h.service.in_use()
    assert h.service.start_build("D:/Musik", CHOICE, {}) == gs.REFUSE_IN_USE
    h.service.worker_finished()
    assert h.service.in_use()
    h.service.worker_finished()
    h.service.worker_finished()          # doppelt: zaehlt nicht unter null
    assert not h.service.in_use()
    h.service.worker_started()
    assert h.service.in_use()


def test_cancel_build_asks_the_store_to_stop(h):
    h.store.doc = {"state": "laeuft"}
    h.service.start()
    assert wait_until(h.service.building)
    assert h.service.cancel_build() is True
    assert wait_until(lambda: h.store.stops == 1, 3)


# ---------------------------------------------------------------------------
# Installationssperre in beide Richtungen
# ---------------------------------------------------------------------------

def test_the_guard_names_each_sound_process(h):
    h.service.start()
    assert wait_until(h.service.status_known)
    assert h.service.install_guard() is None
    h.service.worker_started()
    assert h.service.install_guard() == gs.GUARD_RUN
    h.service.worker_finished()
    h.client.device_block = threading.Event()
    assert h.service.check_device() is True
    assert h.service.install_guard() == gs.GUARD_DEVICE
    results = []
    h.service.device_done.connect(results.append)
    h.client.device_block.set()
    assert wait_until(lambda: results, 3)
    assert results[0]["device"] == "cuda"
    assert h.service.install_guard() is None
    h.store.doc = {"state": "laeuft"}
    h.service.refresh()
    assert wait_until(h.service.building)
    assert h.service.install_guard() == gs.GUARD_BUILD


def test_the_auto_cue_service_refuses_installations_while_the_guard_answers(h):
    code = {"value": None}
    h.autocue.set_install_guard(lambda: code["value"])
    assert h.autocue.install_blocker() is None
    token = h.autocue.begin_install()
    assert token is not None
    h.autocue.release_install(token)
    code["value"] = gs.GUARD_BUILD
    assert h.autocue.install_blocker() == gs.GUARD_BUILD
    assert h.autocue.begin_install() is None
    h.autocue.set_install_guard(lambda: 1 / 0)
    assert h.autocue.install_blocker() is None, "ein kaputter Pruefer sperrt nicht dauerhaft"


def test_use_model_switches_the_store(h):
    h.store.versions = {"v1"}
    h.service.use_model("v1")
    assert h.store.active == "v1" and h.service.active_version() == "v1"
    with pytest.raises(ValueError):
        h.service.use_model("v9")


def test_stop_ends_polling(h):
    h.store.doc = {"state": "laeuft"}
    h.service.start()
    assert wait_until(h.service.building)
    h.service.stop()
    settle(0.1)
    reads = h.store.reads
    settle(0.3)
    assert h.store.reads == reads
    assert h.service.start_build("D:/Musik", CHOICE, {}) is not None


def test_a_just_launched_build_counts_as_running_until_the_child_takes_over(h):
    """Zwischen Popen und der Sperrdatei des Kindprozesses (Python-Start)
    meldet status.json noch "bereit" mit dem ALTEN Ergebnis. Absicht: das gilt
    nicht als "Bau zu Ende" (der Dialog spraenge sonst auf das alte Ergebnis),
    bis das Kind uebernimmt, ein neues Ergebnis erscheint oder die Frist um ist."""
    old = {"result": "fertig", "version": "v1", "run": "r1"}
    h.store.doc = {"state": "bereit", "last": old}
    h.service.start()
    assert wait_until(h.service.status_known)

    def slow_child(store, examples_path, *, device="auto", requested_at=None, popen=None):
        h.client.launched.append(examples_path)     # Kind gestartet, Sperre noch nicht genommen

    h.client.start_build = slow_child
    h.service.start_build("D:/Musik", CHOICE, {})
    assert wait_until(lambda: h.client.launched, 3)
    reads = h.store.reads
    assert wait_until(lambda: h.store.reads >= reads + 3, 3)
    assert h.service.building(), "altes Ergebnis: weiter als laufend zaehlen"
    h.store.doc = {"state": "bereit", "last": {"result": "fehler", "reason": "zu_wenig_beispiele", "run": "r2"}}
    assert wait_until(lambda: not h.service.building(), 3), "neues Ergebnis: der Bau ist zu Ende"


def test_the_launch_grace_ends(h):
    h.store.doc = {"state": "bereit", "last": None}
    h.service.LAUNCH_GRACE_S = 0.3
    h.service.start()
    assert wait_until(h.service.status_known)
    h.client.start_build = lambda store, path, *, device="auto", requested_at=None, popen=None: None
    h.service.start_build("D:/Musik", CHOICE, {})
    assert wait_until(h.service.building, 3)
    assert wait_until(lambda: not h.service.building(), 3)
