"""Verbundtest: die echte Bruecke steuert das echte mitgelieferte autocue durch
einen ganzen Lernlauf (Zusammenbau, Stufe int, 04.12.2026).

Anlass: Bis zum Zusammenbau arbeitete die App nur gegen die Attrappe
tests/fake_autocue und das autocue nur gegen seine eigenen Tests. Ursache der
Sorge: ein Feld, das die App anders deutet, als das echte autocue es meint,
faellt in keinem der beiden Testsaetze auf. Absicht: einmal Ende zu Ende ueber
die Brueckenfunktionen der App — Library pruefen, einrichten, Geraet, Bau
starten, lernstand bis fertig, Ergebnis deuten, "Modell verwenden", status
zeigt das neue Modell, vorschlag (Probelauf) auf zwei neuen Tracks gibt Zeilen,
die core/autocue_rows verarbeitet — und an JEDEM Schritt bilden die
Anzeige-Funktionen der App (Statuszeile, Chips, Texte des Dialogs) mit dem
echten Dokument dieselben Texte wie mit der Attrappe fuer denselben Fall
(Ziffern, Pfade und Versionsnamen ausgeblendet). Zweiter Durchlauf: Bau
starten, abbrechen, Ergebnis "abgebrochen". Dazu (Paket A4, Punkt B1): ein
Setz-Lauf der App fuer eine Datei ausserhalb der Library meldet "ausserhalb"
und laesst die Datei unberuehrt.

Laeuft nur mit MA_AUTOCUE_PYTHON (der Python-Interpreter einer Umgebung mit den
autocue-Paketen und ffmpeg im selben Ordner) und <repo>/autocue; ein Lernlauf
mit der Mini-Library aus <repo>/autocue/tests/lernlauf_audio.py (im
Unterprozess erzeugt, nichts davon in die App kopiert), hoechstens 4
Rechen-Threads, Zeitlimit je Lauf 10 min. Zustand, Library und Arbeitsordner
liegen in tmp_path.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import autocue_setup as rules
from musicautomate.core import autocue_view as view
from tests.test_autocue_contract import FAKE_DIR, MACHINE, REAL_DIR, assert_agree, fixed_text, real_python

TRAIN_LIMIT_S = 600  # Zeitlimit 10 min je Lernlauf
POLL_S = 2.0
RULE_TRACKS = 12  # Mini-Library wie im Lernlauf-Test des autocue (lernlauf_audio)
THREADS = "4"
NOW = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
# Ein Track der Mini-Library in Kunst-Audio wird mit diesem Code erzeugt (im
# Interpreter des echten autocue; Argumente: tests-Ordner, Library, Cache, n).
MAKE_LIBRARY = """
import sys
from pathlib import Path
tests, root, cache, n = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
sys.path[:0] = [tests, str(Path(tests).parent)]
import lernlauf_audio as la
la.write_library(root, la.rule_tracks(n), cache)
for spec in la.new_tracks():
    la.write_track(spec, root / "Neu" / spec.name, cache)
print(",".join(spec.name for spec in la.new_tracks()))
"""
_DIGITS = re.compile(r"\d+")


def make_library(python: str, root: Path, cache: Path, n: int) -> list[Path]:
    """Mini-Library (n Tracks mit Cues unter Techno/, zwei neue ohne Cues
    unter Neu/); die Pfade der neuen Tracks."""
    proc = subprocess.run([python, "-I", "-B", "-c", MAKE_LIBRARY, str(REAL_DIR / "tests"), str(root), str(cache),
                           str(n)], capture_output=True, text=True, timeout=600,
                          env=dict(os.environ, PATH=os.pathsep.join([os.path.dirname(python), os.environ["PATH"]]),
                                   PYTHONDONTWRITEBYTECODE="1"))
    assert proc.returncode == 0, proc.stderr[-2000:]
    return [root / "Neu" / name for name in proc.stdout.strip().split(",")]


class Side:
    """Eine Seite des Vergleichs: Konfiguration der App, Arbeitsordner,
    Library, Interpreter und der zuletzt bekannte Zustand der Anzeige."""

    def __init__(self, cfg: dict, work: Path, library: Path, python: str | None) -> None:
        self.cfg, self.work, self.library, self.python = cfg, work, library, python
        self.snap = view.Snapshot()

    def kw(self, **extra) -> dict:
        found = {"work_dir": self.work, "require_enabled": False}
        if self.python:
            found["executable"] = self.python
        return {**found, **extra}

    def status(self, entries=()) -> bridge.BridgeResult:
        result = bridge.status(self.cfg, list(entries), **self.kw(with_ledger=True))
        assert result.reason == "ok", (result.error, result.tail)
        self.snap = view.snapshot_from_status(result, prev=self.snap, cfg=self.cfg, now=NOW)
        return result

    def learning(self) -> dict:
        result = bridge.learning_state(self.cfg, **self.kw())
        assert result.ok, (result.error, result.tail)
        self.snap = view.snapshot_with_learning(view.snapshot_with_setup(self.snap, result.data), result)
        return result.data["learning"]


def mask(value) -> object:
    """Ziffern, Pfade und Versionsnamen ausgeblendet — was bleibt, ist der Text,
    den die App fuer diesen Fall bildet."""
    if isinstance(value, (list, tuple)):
        return [mask(v) for v in value]
    if not isinstance(value, str):
        return value
    return _DIGITS.sub("#", value)


def screen(side: Side | view.Snapshot) -> dict:
    """Was der Nutzer von Auto-Cue sieht: Statuszeile, Chips, Einstieg."""
    snap = side.snap if isinstance(side, Side) else side
    strip = view.strip_view(snap, NOW)
    page = view.page_view(snap, now=NOW)
    button, step = view.setup_button(snap)
    return {"strip": mask(strip.text), "tone": strip.tone,
            "chips": [(mask(c.text), c.variant, mask(c.tooltip)) for c in page.chips],
            "empty": mask(page.empty_text), "setup": (mask(button.label) if button else None, step)}


def same_detail(learning: dict) -> dict:
    """detail ist freier Text von autocue, den die App unveraendert zeigt — fuer
    den Vergleich steht auf beiden Seiten derselbe. eta_s ebenso: das echte
    autocue liefert es, sobald es den Rest DIESER Phase hochrechnen kann (eine
    Frage der Zeit, nicht des Vertrags; Vertrag 5), die Attrappe nie — der
    Vergleich laesst es auf beiden Seiten weg."""
    found = dict(learning)
    if found.get("detail"):
        found["detail"] = "Detail"
    found["eta_s"] = None
    return found


def test_same_detail_leaves_out_what_depends_on_timing():
    """Anlass: Zusammenbau 04.12.2026 — der Verbundtest
    war unter Last rot ("laeuft seit # min, noch etwa # min" gegen "laeuft seit
    # min"). Ursache: same_detail glich detail an, eta_s nicht. Absicht: zwei
    Staende derselben Phase, die sich nur in detail und eta_s unterscheiden,
    ergeben dieselben Fortschrittszeilen. Braucht kein echtes autocue."""
    base = {"state": "laeuft", "auto": False, "phase": "merkmale", "phase_n": 2, "phase_total": 5,
            "unit": "tracks", "done": 3, "total": 10, "started_at": "2026-12-04T11:50:00+00:00",
            "phase_started_at": "2026-12-04T11:55:00+00:00", "device": None, "stop_requested": False}
    real = dict(base, detail="crnn: Epoche 3 von 50", eta_s=420)
    fake = dict(base, detail="crnn: Epoche 1 von 2", eta_s=None)
    assert mask(rules.progress_lines(same_detail(real), now=NOW)) == \
        mask(rules.progress_lines(same_detail(fake), now=NOW))


@pytest.fixture
def sides(tmp_path, monkeypatch):
    python = real_python()
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    monkeypatch.delenv("AUTOCUE_LIBRARY", raising=False)  # conftest: ein neuer Nutzer hat keine
    # AUTOCUE_THREADS begrenzt die Merkmals-Prozesse und die Threads des
    # Trainings im Kind (features.default_workers; die Bruecke reicht es durch);
    # OMP/BLAS allein galten dort nicht (gesehen: "mit 12 Threads").
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "AUTOCUE_THREADS"):
        monkeypatch.setenv(name, THREADS)
    monkeypatch.setenv("AUTOCUE_STATE_DIR", str(tmp_path / "echt" / "state"))
    monkeypatch.setenv("AUTOCUE_MACHINE", MACHINE)
    monkeypatch.setenv("AUTOCUE_PLATFORM", "win32")
    library = tmp_path / "echt" / "welt" / "Musik"
    new = make_library(python, library, tmp_path / "render", RULE_TRACKS)
    real = Side({"autocue_enabled": False, "autocue_dir": str(REAL_DIR), "library_dir": str(library),
                 "ffmpeg_path": os.path.join(os.path.dirname(python), "ffmpeg")},
                tmp_path / "echt" / "work", library, python)
    real.new = new
    # Dieselben Faelle bei der Attrappe: Rechner DJ-LAPTOP, Bau auf dem
    # Prozessor mit der CPU-Variante von torch (wie hier), Qualitaet ohne
    # delta_f1 (zwei zurueckgehaltene Tracks: zu wenige, Vertrag 5).
    monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / "fake" / "state"))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", MACHINE)
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "5")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_DEVICE_PROBLEM", "kein_cuda_build")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE", "cpu")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_DEVICE_PROBLEM", "kein_cuda_build")
    monkeypatch.setenv("FAKE_AUTOCUE_QUALITY", (
        '{"precision": 1.0, "recall": 0.6, "f1": 0.75, "n_tracks": 2, "n_cues": 6, "proposed_per_track": 2.0,'
        ' "cues_per_track": 3.0, "baseline": {"precision": 0.4, "recall": 1.0, "f1": 0.6}, "delta_f1": null}'))
    fake_lib = tmp_path / "fake" / "welt" / "Musik"
    for i in range(RULE_TRACKS):
        path = fake_lib / "Techno" / f"Artist{i} - Title{i}.mp3"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"FAKE:CUES")
    fake_new = [fake_lib / "Neu" / "Neu0 - Title0.mp3", fake_lib / "Neu" / "Neu1 - Title1.mp3"]
    for path in fake_new:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"FAKE:NOLAST32")
    fake = Side({"autocue_enabled": False, "autocue_dir": str(FAKE_DIR), "library_dir": str(fake_lib)},
                tmp_path / "fake" / "work", fake_lib, None)
    fake.new = fake_new
    return real, fake


def wait_for_end(side: Side, limit_s: float, seen: dict) -> dict:
    """lernstand abfragen, bis kein Lauf mehr laeuft; je Phase das erste
    laufende learning-Objekt in seen. Ergebnis: das letzte learning-Objekt."""
    deadline = time.monotonic() + limit_s
    while True:
        learning = side.learning()
        if learning["state"] != "laeuft":
            return learning
        # je Phase und "Zahl bekannt": das echte autocue meldet zu Beginn einer
        # Phase total null (gemessen 04.12.2026: merkmale, done 0, total null)
        seen.setdefault((learning.get("phase"), learning.get("total") is not None),
                        (learning, screen(replace(side.snap, learning=same_detail(side.snap.learning)))))
        assert time.monotonic() < deadline, f"Lernlauf nach {limit_s:g} s nicht fertig: {learning}"
        if side.python:
            time.sleep(POLL_S)


def test_a_whole_training_run_through_the_real_bridge(sides, monkeypatch):
    real, fake = sides
    # Stufe int2: die Attrappe steht je Phase einen
    # lernstand am Anfang (done 0, total null - echt zu Beginn JEDER Phase) und
    # einen mit Zahl; so hat sie jeden Stand, den das echte autocue zeigen kann.
    monkeypatch.setenv("FAKE_AUTOCUE_PHASE_POLLS", "2")
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "10")
    env = rules.Environment(python=(3, 13, 1), missing=(), ffmpeg=True, cards=())

    # 1. Library pruefen
    checked = {}
    for side in sides:
        result = bridge.setup_check(side.cfg, side.library, **side.kw())
        assert result.reason == "ok", (result.error, result.tail)
        checked[side is real] = result.data
    assert checked[True]["ready"] is True and checked[True]["library"]["examples"] == RULE_TRACKS
    for side_doc in checked.values():
        side_doc["library"]["root"] = "Library"
    assert mask(rules.library_lines(checked[True])) == mask(rules.library_lines(checked[False]))
    verdicts = [rules.library_verdict(checked[k]) for k in (True, False)]
    assert [(v.ready, v.can_continue, v.choose_other, mask(list(v.lines))) for v in verdicts][0] == \
        [(v.ready, v.can_continue, v.choose_other, mask(list(v.lines))) for v in verdicts][1]

    # Status vor der Einrichtung: "nicht eingerichtet" mit Einstieg
    for side in sides:
        side.status()
    assert screen(real) == screen(fake)
    assert real.snap.setup["machine_allowed"] is False and not real.snap.model_available

    # 2. einrichten
    for side in sides:
        applied = bridge.setup_apply(side.cfg, side.library, **side.kw())
        assert (applied.reason, applied.data["changed"]) == ("ok", True), applied.error
        side.status()
    assert screen(real) == screen(fake)

    # 3. Geraet (hier: CPU-Variante von torch, keine Karte)
    infos = []
    for side in sides:
        device = bridge.device_check(side.cfg, **side.kw())
        assert device.reason == "ok", (device.error, device.tail)
        infos.append(rules.device_info(device.data))
    assert infos[0].device == "cpu" and infos[0].problem == "kein_cuda_build"
    assert mask(rules.device_text(env, infos[0], checked=True)) == mask(rules.device_text(env, infos[1], checked=True))
    assert rules.needs_cpu_consent(infos[0]) and rules.needs_cpu_consent(infos[1])

    # 4. Bau starten, lernstand bis fertig
    started = {}
    for side in sides:
        launched = bridge.launch_training(side.cfg, **side.kw())
        assert launched.reason == "ok", (launched.error, launched.tail)
        started[side is real] = launched.data
    assert started[True]["learning"]["state"] == "laeuft"
    # Feldvergleich auch fuer einen laufenden Bau
    assert_agree(started[True], started[False], 0, 0, ["lernen", "--neu"])
    # Stufe int2: am Anfang einer Phase ist total null - beide
    # Seiten zeigen dann dieselben Fortschrittszeilen (die Attrappe steht beim
    # Start immer am Anfang von scan; echt haengt die Phase vom Zeitpunkt ab).
    begun = {k: v["learning"] for k, v in started.items()}
    assert begun[False]["total"] is None
    if (begun[True]["phase"], begun[True]["total"]) == (begun[False]["phase"], None):
        assert mask(rules.progress_lines(same_detail(begun[True]), now=NOW)) == \
            mask(rules.progress_lines(same_detail(begun[False]), now=NOW))
    phases = {True: {}, False: {}}
    began = time.monotonic()
    final = {side is real: wait_for_end(side, TRAIN_LIMIT_S, phases[side is real]) for side in sides}
    print(f"\nLernlauf (echt, {RULE_TRACKS} Mini-Tracks, {THREADS} Threads) bis bereit: "
          f"{time.monotonic() - began:.1f} s")
    log_text = Path(started[True]["log"]).read_text(encoding="utf-8", errors="replace")
    assert re.findall(r"mit (\d+) Threads", log_text) == [THREADS], log_text[-2000:]
    shared = set(phases[True]) & set(phases[False])
    assert shared, (list(phases[True]), list(phases[False]))
    # jeder Stand des echten autocue (ausser dem Start, oben) wird verglichen
    every = {(name, known) for name in ("scan", "merkmale", "training", "bewertung", "speichern")
             for known in (False, True)}
    assert every - {("scan", False)} <= set(phases[False]), sorted(phases[False])
    assert {key for key in phases[True] if key[0] and key != ("scan", False)} <= shared, sorted(phases[True])
    for phase in shared:
        (real_learning, real_screen), (fake_learning, fake_screen) = phases[True][phase], phases[False][phase]
        assert mask(rules.progress_lines(same_detail(real_learning), now=NOW)) == \
            mask(rules.progress_lines(same_detail(fake_learning), now=NOW)), phase
        assert mask(rules.device_note(real_learning)) == mask(rules.device_note(fake_learning)), phase
        assert real_screen == fake_screen, phase

    # 5. Ergebnis deuten: gebaut, NICHT aktiv
    last = {k: v["last"] for k, v in final.items()}
    assert (last[True]["result"], last[True]["activated"]) == ("uebernommen", False), last[True]
    assert last[True]["trained"] + last[True]["held_out"] == last[True]["examples"] - last[True]["skipped_files"]
    assert set(last[True]) == set(last[False]), set(last[True]) ^ set(last[False])
    # Stufe int2: Sekunden als float, dieselben Phasen,
    # delta_f1 null bei 2 zurueckgehaltenen Tracks, created/finished_at in Ortszeit
    for side_last in last.values():
        assert isinstance(side_last["duration_s"], float), side_last
        assert all(isinstance(v, float) for v in side_last["phases_s"].values()), side_last
        assert side_last["quality"]["delta_f1"] is None and side_last["held_out"] == 2, side_last
        moment = datetime.fromisoformat(side_last["finished_at"])
        assert moment.utcoffset() == moment.astimezone().utcoffset(), side_last["finished_at"]
    assert list(last[True]["phases_s"]) == list(last[False]["phases_s"])
    assert mask(rules.result_lines(last[True])) == mask(rules.result_lines(last[False]))
    assert rules.use_advised(last[True]) == rules.use_advised(last[False]) is True
    for side in sides:
        side.status()
    assert view.pending_model(real.snap) == last[True]["version"]
    assert screen(real) == screen(fake)
    assert not real.snap.model_available

    # 6. "Modell verwenden" -> status zeigt das neue Modell aktiv
    used_docs = {}
    for side in sides:
        version = last[side is real]["version"]
        used = bridge.use_model(side.cfg, version, **side.kw())
        assert used.reason == "ok", (used.error, used.tail)
        used_docs[side is real] = used.data
        side.status()
        assert (side.snap.model_available, side.snap.model_version) == (True, version)
    assert view.pending_model(real.snap) is None
    assert screen(real) == screen(fake)
    assert_agree(used_docs[True], used_docs[False], 0, 0, ["modell", "--verwenden"])  # auch modell --verwenden
    # Ablauf a der Stufe int2: eingeschaltet -> last.activated true
    for side in sides:
        assert side.learning()["last"]["activated"] is True, side.snap.learning
    assert screen(real) == screen(fake)

    # 7. vorschlag (Probelauf) auf zwei neuen Tracks -> Zeilen der Tabelle
    tables = []
    for side in sides:
        began = time.monotonic()
        proposed = bridge.run(side.cfg, "vorschlag", ["--cpu"], entries=[str(p) for p in side.new],
                              timeout_s=bridge.write_timeout_s(len(side.new)), **side.kw())
        took = time.monotonic() - began
        assert proposed.reason == "ok", (proposed.error, proposed.tail)
        if side is real:
            # Zeitlimit der Bruecke fuer einen Setz-Lauf (write_timeout_s): hier
            # nur Mini-Tracks — die Dauer an echten Tracks misst der PC.
            print(f"\nvorschlag (echt, {len(side.new)} Mini-Tracks): {took:.1f} s, Zeitlimit "
                  f"{bridge.write_timeout_s(len(side.new)):g} s")
            assert took < bridge.write_timeout_s(len(side.new))
        files = proposed.data["files"]
        assert [f["status"] for f in files] == ["vorschlag", "vorschlag"], files
        assert all(f["grid_check"]["state"] in ("ok", "abweichung", "unbekannt") for f in files)
        hints = {rows_mod.row_key(f["path"]): rows_mod.proposal_hints(
            f, model_version=side.snap.model_version, model_named=side.snap.model_named) for f in files}
        status = side.status([str(p) for p in side.new])
        built = rows_mod.attach_hints(rows_mod.build_rows([], status.data["files"], str(side.library)), hints)
        assert len(built) == 2
        tables.append([(mask(rows_mod.state_badge(r.state)[0]), mask(rows_mod.note_text(r)),
                        mask(rows_mod.note_tooltip(r)), mask(rows_mod.live_badge(f["status"])[0]))
                       for r, f in zip(sorted(built, key=lambda r: r.key), files)])
    assert tables[0] == tables[1]

    # 8. Ablauf b der Stufe int2: ein zweites
    # Modell bauen und verwenden, dann zweimal "modell --zurueck" — der Stand,
    # den der Nutzer absichtlich verlassen hat, ist kein "noch nicht aktiv".
    second = {}
    for side in sides:
        launched = bridge.launch_training(side.cfg, **side.kw())
        assert launched.reason == "ok", (launched.error, launched.tail)
        built = wait_for_end(side, TRAIN_LIMIT_S, {})["last"]
        assert (built["result"], built["activated"]) == ("uebernommen", False), built
        assert bridge.use_model(side.cfg, built["version"], **side.kw()).reason == "ok"
        second[side is real] = built["version"]
    for turn in (1, 2):
        for side in sides:
            back = bridge.run(side.cfg, "modell", ["--zurueck"], timeout_s=60, **side.kw())
            assert back.reason == "ok", (back.error, back.tail)
            side.status()
            learning = side.learning()
            active = last[side is real]["version"] if turn == 1 else second[side is real]
            assert (learning["last"]["version"], learning["last"]["activated"], side.snap.model_version) == (
                second[side is real], True, active), turn
            assert view.pending_model(side.snap) is None, turn
        assert screen(real) == screen(fake), turn
        assert "noch nicht aktiv" not in screen(real)["strip"], turn

    # 9. Stufe int2: current.json kaputt, kein
    # Werksmodell (jeder neue Nutzer) -> KEIN Modell aktiv. activated false,
    # "Modell verwenden …" (stellt den Zeiger wieder her) statt "Modell bauen …",
    # nie "Neues Modell aktiv"; verwenden repariert, danach kein Hinweis.
    pointers = {True: Path(os.environ["AUTOCUE_STATE_DIR"]) / "models" / "current.json",
                False: Path(os.environ["FAKE_AUTOCUE_STATE_DIR"]) / "models" / "current.json"}
    for side in sides:
        pointers[side is real].parent.mkdir(parents=True, exist_ok=True)
        pointers[side is real].write_text("{kaputt", encoding="utf-8")
        side.status()
        learning = side.learning()
        assert (learning["last"]["version"], learning["last"]["activated"], side.snap.model_version) == (
            second[side is real], False, None), learning["last"]
        assert view.pending_model(side.snap) == second[side is real]
    assert screen(real) == screen(fake)
    assert screen(real)["setup"] == ("Modell verwenden …", view.SETUP_STEP_RESULT), screen(real)
    assert "Neues Modell aktiv" not in screen(real)["strip"], screen(real)
    for side in sides:
        assert bridge.use_model(side.cfg, second[side is real], **side.kw()).reason == "ok"
        side.status()
        side.learning()
        assert (side.snap.model_version, view.pending_model(side.snap)) == (second[side is real], None)
    assert screen(real) == screen(fake)


def _reach(side: Side, phase_n: int | None, limit_s: float) -> int:
    """lernstand, bis der Lauf in Phase phase_n steht; None: im Training mit
    festgelegtem Geraet und Detail (echt erst nach dem Laden der Daten bzw. dem
    Start der ersten Komponente) oder spaeter. Die erreichte Phase."""
    deadline = time.monotonic() + limit_s
    while True:
        learning = side.learning()
        assert learning["state"] == "laeuft", f"Lauf schon zu Ende, bevor abgebrochen wurde: {learning['last']}"
        n = learning["phase_n"] or 0
        trained = n > 3 or (n == 3 and learning["device"] is not None and learning["detail"] is not None)
        if trained if phase_n is None else (n == phase_n):
            return n
        assert phase_n is None or n < phase_n, (n, phase_n)
        assert time.monotonic() < deadline, learning
        if side.python:
            time.sleep(0.5)


def test_a_cancelled_build_ends_as_abgebrochen(sides, monkeypatch):
    """Stufe int2: abgebrochen wird, sobald das echte
    autocue im Training steht (oder spaeter); die Attrappe wird bis in dieselbe
    Phase gefuehrt. Dann tragen beide Abbruch-Dokumente dasselbe Geraet und
    beide ein Detail, und last.phases_s nennt dieselben Phasen."""
    real, fake = sides
    monkeypatch.setenv("FAKE_AUTOCUE_TRAIN_POLLS", "6")  # die Attrappe erreicht jede Phase vor dem Ende
    last, stops = {}, {}
    for side in sides:
        assert bridge.setup_apply(side.cfg, side.library, **side.kw()).reason == "ok"
        launched = bridge.launch_training(side.cfg, **side.kw())
        assert launched.reason == "ok", (launched.error, launched.tail)
    _reach(real, None, TRAIN_LIMIT_S)
    for side in sides:  # erst echt abbrechen; die Attrappe dann in die Phase seines Abbruch-Dokuments
        if side is fake:
            _reach(fake, stops[True]["learning"]["phase_n"], TRAIN_LIMIT_S)
        stop = bridge.cancel_training(side.cfg, **side.kw())
        assert (stop.reason, stop.data["stop_requested"]) == ("ok", True), (stop.error, stop.data)
        stops[side is real] = stop.data
        assert rules.progress_lines(stop.data["learning"], now=NOW)[-1] == "wird beendet …"
    for side in sides:
        final = wait_for_end(side, TRAIN_LIMIT_S, {})
        last[side is real] = final["last"]
        side.status()
    assert last[True]["result"] == "abgebrochen", last[True]
    assert_agree(stops[True], stops[False], 0, 0, ["lernen", "--abbrechen"])  # laufend
    stopped = {k: v["learning"] for k, v in stops.items()}
    assert (stopped[True]["phase_n"], stopped[True]["device"], stopped[True]["device_problem"]) == \
        (stopped[False]["phase_n"], stopped[False]["device"], stopped[False]["device_problem"]), stopped
    if stopped[True]["phase_n"] == 3:  # im Training: beide mit Detail (Komponente bzw. Epoche)
        assert isinstance(stopped[True]["detail"], str) and isinstance(stopped[False]["detail"], str), stopped
    assert list(last[True]["phases_s"]) == list(last[False]["phases_s"]), (last[True], last[False])
    assert (last[True]["device"], last[True]["device_problem"]) == (last[False]["device"], last[False]["device_problem"])
    assert mask(rules.result_lines(last[True])) == mask(rules.result_lines(last[False]))
    # Stufe int2: auch last.message woertlich
    assert fixed_text(last[True]["message"]) == fixed_text(last[False]["message"]), (last[True], last[False])
    assert screen(real) == screen(fake)
    assert not real.snap.model_available


def test_a_build_cancelled_right_after_the_start_ends_as_abgebrochen(sides):
    """Der Ablauf von vor der Stufe int2, wieder als eigener Test:
    abbrechen gleich nach dem Start - ueber die echte
    Bruecke, bevor das Kind weit gekommen ist (stop_requested, ehe es seinen
    Stand schreibt bzw. im Scan). Der Abbruch im Training steht im Test davor."""
    real, fake = sides
    last, stops = {}, {}
    for side in sides:
        assert bridge.setup_apply(side.cfg, side.library, **side.kw()).reason == "ok"
        launched = bridge.launch_training(side.cfg, **side.kw())
        assert launched.reason == "ok", (launched.error, launched.tail)
        stop = bridge.cancel_training(side.cfg, **side.kw())
        assert (stop.reason, stop.data["stop_requested"]) == ("ok", True), (stop.error, stop.data)
        stops[side is real] = stop.data
        assert rules.progress_lines(stop.data["learning"], now=NOW)[-1] == "wird beendet …"
        final = wait_for_end(side, TRAIN_LIMIT_S, {})
        last[side is real] = final["last"]
        side.status()
    assert last[True]["result"] == "abgebrochen", last[True]
    assert_agree(stops[True], stops[False], 0, 0, ["lernen", "--abbrechen"])  # laufend
    assert mask(rules.result_lines(last[True])) == mask(rules.result_lines(last[False]))
    assert fixed_text(last[True]["message"]) == fixed_text(last[False]["message"]), (last[True], last[False])
    assert screen(real) == screen(fake)
    assert not real.snap.model_available


def test_a_run_of_the_app_leaves_a_file_outside_the_library_alone(sides, tmp_path):
    """Paket A4, Punkt B1: ein Lauf der App (--ergebnis) meldet eine Datei
    ausserhalb der Library als "ausserhalb" und fasst sie nicht an — auf
    einem eingerichteten Rechner mit aktivem Modell. Als Probelauf: einen
    Schreiblauf laesst das echte autocue unter pytest nie zu (cli.py
    _new_backup_dir: StateError, "unter pytest wird ... data/backups nie
    beschrieben"); der Schreibweg ist dort mit eigenen Tests abgedeckt."""
    real, _fake = sides
    assert bridge.setup_apply(real.cfg, real.library, **real.kw()).reason == "ok"
    assert bridge.launch_training(real.cfg, **real.kw()).reason == "ok"
    final = wait_for_end(real, TRAIN_LIMIT_S, {})
    assert bridge.use_model(real.cfg, final["last"]["version"], **real.kw()).reason == "ok"
    outside = tmp_path / "anderswo" / real.new[0].name
    outside.parent.mkdir()
    outside.write_bytes(real.new[0].read_bytes())
    before = hashlib.sha256(outside.read_bytes()).hexdigest(), outside.stat().st_mtime_ns
    proposed = bridge.run(real.cfg, "vorschlag", ["--cpu"], entries=[str(outside), str(real.new[0])],
                          timeout_s=bridge.write_timeout_s(2), **real.kw())
    assert proposed.reason == "ok", (proposed.reason, proposed.error, proposed.tail)
    assert [f["status"] for f in proposed.data["files"]] == ["ausserhalb", "vorschlag"], proposed.data["files"]
    assert "grid_check" not in proposed.data["files"][0]  # Vertrag 9: nur wo ein Vorschlag gerechnet wurde
    assert (hashlib.sha256(outside.read_bytes()).hexdigest(), outside.stat().st_mtime_ns) == before
