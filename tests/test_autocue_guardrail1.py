"""Auf STUDIOPC bleibt alles wie es war (Zusammenbau, Stufe int, 04.12.2026).

Anlass: Mit dem autocue im Repo hat die App zwei Wege — ein ausdruecklich
eingestellter Ordner (auf STUDIOPC das alte autocue) und "" = das
mitgelieferte <repo>/autocue. Ursache der Sorge: die Tests der Bruecke biegen
BUNDLED_DIR fuer "" immer auf einen tmp-Ordner um; dass "" WIRKLICH das
mitgelieferte autocue startet, prueft keiner. Absicht: (1) eingestellter Ordner
+ Attrappe als altes autocue -> Statuszeile, Knoepfe und Einstieg wie in der
Basis (kein "Auto-Cue einrichten", keine Lern-Knoepfe); (2) autocue_dir = ""
startet <repo>/autocue (nur mit MA_AUTOCUE_PYTHON: die Merkmale des echten
autocue kommen zurueck).
"""

from __future__ import annotations

import os

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_view as view
from tests.test_autocue_contract import FAKE_DIR, MACHINE, REAL_DIR, real_python


@pytest.fixture
def clean(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    for name in ("CUDA_VISIBLE_DEVICES", "AUTOCUE_THREADS", "AUTOCUE_LIBRARY"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def test_an_explicit_folder_with_the_old_autocue_looks_like_the_basis(clean, monkeypatch):
    tmp_path = clean
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    lib = tmp_path / "Library"
    (lib / "Techno").mkdir(parents=True)
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(lib))
    track = lib / "Techno" / "A - One.mp3"
    track.write_bytes(b"")
    cfg = {"autocue_enabled": True, "autocue_dir": str(FAKE_DIR), "library_dir": str(lib)}
    assert not bridge.uses_bundled(cfg)
    result = bridge.status(cfg, [str(track)], work_dir=tmp_path / "work")
    assert result.ok, result.error
    assert "features" not in result.data and "setup" not in result.data
    snap = view.snapshot_from_status(result, prev=view.Snapshot(enabled=True), cfg=cfg)
    assert view.setup_button(snap) == (None, view.SETUP_STEP_START)
    page = view.page_view(snap)
    assert page.learn is None and page.setup is None
    assert view.strip_view(snap).text == "Auto-Cue: 1 Track bereit für Cues."


def test_an_empty_folder_starts_the_bundled_autocue_of_the_repo(clean, monkeypatch):
    python = real_python()
    tmp_path = clean
    assert bridge.BUNDLED_DIR == os.path.normpath(str(REAL_DIR))
    monkeypatch.setenv("AUTOCUE_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("AUTOCUE_MACHINE", MACHINE)
    monkeypatch.setenv("AUTOCUE_PLATFORM", "win32")
    cfg = {"autocue_enabled": True, "autocue_dir": ""}
    result = bridge.status(cfg, [], work_dir=tmp_path / "work", executable=python)
    assert result.reason == "ok", (result.error, result.tail)
    assert result.data["features"] == ["setup/1", "raster/1", "einrichten/1", "geraet/1", "lernen-neu/1",
                                       "lernstand/1"]
    assert result.data["host"] == MACHINE
