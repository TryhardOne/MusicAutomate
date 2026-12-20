"""Regeln des Assistenten "Klang-Modell einrichten" (core/genre_setup.py,
15.12.2026).

Anlass: Jeder Nutzer soll aus SEINER Library ein Klang-Modell fuer die
Genre-Vorschlaege bauen koennen — im selben Stil wie "Auto-Cue einrichten".
Die Regeln dafuer (Pakete, torch-Auswahl, Texte zu Grafikkarte, Dauer,
Fortschritt und Ergebnis) stehen Qt-frei in core/genre_setup.py; die
torch-Auswahl und die Installation teilt es sich mit core/autocue_setup.py,
das dafuer die Paketliste als Parameter bekommt — ohne dass sich fuer
Auto-Cue etwas aendert.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from musicautomate.core import autocue_setup as rules
from musicautomate.core import genre_setup as gs
from musicautomate.core import i18n


@pytest.fixture(autouse=True)
def _german():
    old = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = old


def _finder(missing):
    def find(name):
        return None if name in missing else object()
    return find


# ---------------------------------------------------------------------------
# Pakete und Python
# ---------------------------------------------------------------------------

def test_the_packages_of_the_sound_model():
    assert gs.REQUIREMENTS == ("numpy>=2.0", "soundfile>=0.12", "torch>=2.5", "transformers>=5.0",
                               "mutagen>=1.47")
    assert gs.MIN_PYTHON == (3, 11)


def test_the_environment_check_uses_the_genre_packages_and_python_3_11():
    env = gs.check_environment(version_info=(3, 11, 2), find_spec=_finder({"transformers", "soundfile"}),
                               cards=())
    assert env.python_ok
    assert env.missing == ("soundfile", "transformers")
    assert env.start_ready, "Schritt 2 liest nur und braucht keine Pakete"
    assert not env.torch_missing


def test_auto_cue_keeps_its_own_list_and_minimum():
    env = rules.check_environment({}, version_info=(3, 12, 4), find_spec=_finder({"scipy"}), cards=(),
                                  which=lambda name: None)
    assert not env.python_ok
    assert env.missing == ("scipy",)
    assert rules.package_names() == tuple(rules.requirement_name(s) for s in rules.REQUIREMENTS)


def test_install_specs_follow_the_genre_list_and_the_torch_plan():
    env = gs.check_environment(version_info=(3, 14, 0), find_spec=_finder({"torch", "transformers"}), cards=())
    plan = rules.TorchPlan(rules.PLAN_INSTALL, rules.VARIANT_NEW)
    assert gs.install_specs(env, plan) == ["transformers>=5.0", "torch>=2.5"]
    assert gs.install_specs(env, rules.TorchPlan(rules.PLAN_NOTHING)) == ["transformers>=5.0"]


def test_the_install_failure_names_python_3_11():
    text = gs.install_failure_text(rules.InstallResult(False, rules.PHASE_DOWNLOAD, 1, []))
    assert "3.11" in text and "3.13" not in text


def test_the_python_line():
    env = gs.check_environment(version_info=(3, 10, 9), find_spec=_finder(()), cards=())
    assert not env.python_ok
    assert gs.python_text(env) == "Python 3.10.9 – das Klang-Modell braucht Python 3.11 oder neuer."
    assert gs.device_text(env, None, checked=False) == (
        "nicht prüfbar – das Klang-Modell braucht Python 3.11 oder neuer")


# ---------------------------------------------------------------------------
# Grafikkarte: Pflichtsatz, Messwerte, Dauer
# ---------------------------------------------------------------------------

def test_the_sentence_and_the_checkbox_are_the_mandatory_wording():
    assert gs.gpu_sentence() == "Training ohne Grafikkarte wird nicht empfohlen."
    assert gs.cpu_consent_text() == "Trotzdem ohne Grafikkarte bauen (nicht empfohlen)"


def test_the_reason_names_the_measurements_and_that_a_small_card_is_enough():
    text = gs.gpu_reason()
    for part in ("0,15 s", "5,5 s", "Einstiegs-Laptop-Grafikkarte", "0,6 GB", "NVIDIA", "Lesen"):
        assert part in text, part
    i18n._current_language = "en"
    text = gs.gpu_reason()
    for part in ("0.15 s", "5.5 s", "entry-level", "0.6 GB"):
        assert part in text, part


def test_the_estimate_is_a_per_track_calculation():
    gpu = rules.DeviceInfo("cuda", None, "", "2.15.0", "13.2", "Testkarte 4 GB")
    cpu = rules.DeviceInfo("cpu", "keine_karte", "", "2.15.0", None)
    assert gs.estimate_text(1200, gpu).startswith("Rechenzeit für 1200 Tracks: rund 3 min mit Grafikkarte")
    assert "0,15 s je Track" in gs.estimate_text(1200, gpu)
    assert gs.estimate_text(1200, cpu).startswith("Rechenzeit für 1200 Tracks: rund 1 h 50 min ohne Grafikkarte")
    assert gs.estimate_text(100, gpu).startswith("Rechenzeit für 100 Tracks: unter einer Minute mit Grafikkarte")
    both = gs.estimate_text(1200, None)
    assert "rund 3 min mit Grafikkarte" in both and "rund 1 h 50 min ohne" in both
    for text in (gs.estimate_text(1200, gpu), gs.estimate_text(1200, cpu)):
        assert "Lesen der Dateien" in text
        assert "rund 1500 Tracks von einem Netzlaufwerk mit Grafikkarte zusammen knapp 30 min" in text


def test_the_download_note_names_size_and_licence():
    text = gs.download_text()
    for part in ("347 MB", "MAEST", "CC BY-NC-SA 4.0", "nicht kommerziell", "Universitat Pompeu Fabra"):
        assert part in text, part


# ---------------------------------------------------------------------------
# Library pruefen
# ---------------------------------------------------------------------------

def _check(per_genre=None, too_few=(), ready=True, source="serato", tracks=900):
    per_genre = {"Hardcore": 300, "Hard Techno": 120} if per_genre is None else per_genre
    choice = SimpleNamespace(tracks=[object()] * sum(min(n, 100) for n in per_genre.values()), per_genre=per_genre,
                             too_few=list(too_few), ready=ready)
    return gs.LibraryCheck(library_dir="D:/Musik", source=source, tracks=tracks, choice=choice, counts={},
                           min_per_genre=8, min_genres=2)


def test_library_lines_name_source_genres_and_too_few():
    lines = gs.library_lines(_check(too_few=[("Trance", 4), ("Psy", 1)]))
    assert lines[0] == "Genres aus der Serato-Datenbank: 900 Tracks mit Genre"
    assert "Genres mit genug Tracks (für den Bau höchstens 100 je Genre, die neuesten zuerst):" in lines
    assert "Hardcore: 300 Tracks" in lines
    assert "Hard Techno: 120 Tracks" in lines
    assert "Zu wenige Tracks (mindestens 8), nicht gelernt: Trance 4, Psy 1" in lines
    assert gs.library_lines(_check(source="tags"))[0] == "Genres aus den Tags der Dateien: 900 Tracks mit Genre"


def test_the_verdict_names_why_it_cannot_continue():
    ok = _check()
    assert ok.ready and gs.verdict_text(ok) == "Die Library ist bereit: 200 Tracks in 2 Genres."
    few = _check(per_genre={"Hardcore": 40}, too_few=[("Trance", 4)], ready=False)
    assert not few.ready
    assert gs.verdict_text(few) == ("Zu wenige Genres: 1 mit mindestens 8 Tracks, nötig sind mindestens 2. Gib "
                                    "mehr Tracks ein Genre (in Serato oder im Modul Genre) und prüfe erneut.")
    assert gs.build_text(ok) == ("Gebaut wird aus 200 Tracks in 2 Genres (höchstens 100 je Genre, die neuesten "
                                 "zuerst).")


def test_check_library_prefers_serato_and_falls_back_to_tags(monkeypatch):
    calls = []
    track = SimpleNamespace(path="a.mp3", artist="A", title="T", genre="Hardcore", added=None)
    fake_lib = SimpleNamespace(
        serato_database=lambda d: calls.append(("db", d)) or None,
        read_serato=lambda db, d: calls.append(("serato", d)) or [track],
        read_tags=lambda d, on_progress=None, cancel_check=None: calls.append(("tags", d)) or [track, track],
        ArtistGenres=SimpleNamespace(from_tracks=lambda tracks: SimpleNamespace(to_counts=lambda: {"n": 2})),
    )
    fake_client = SimpleNamespace(
        MIN_PER_GENRE=8, MIN_GENRES=2, MAX_PER_GENRE=100,
        select_examples=lambda tracks: SimpleNamespace(tracks=tracks, per_genre={"Hardcore": len(tracks)},
                                                      too_few=[], ready=False))
    monkeypatch.setattr(gs, "_library_module", lambda: fake_lib)
    monkeypatch.setattr(gs, "_client_module", lambda: fake_client)
    found = gs.check_library("D:/Musik")
    assert found.source == "tags" and found.tracks == 2 and found.counts == {"n": 2}
    assert calls == [("db", "D:/Musik"), ("tags", "D:/Musik")]
    fake_lib.serato_database = lambda d: "D:/_Serato_/database V2"
    calls.clear()
    found = gs.check_library("D:/Musik")
    assert found.source == "serato" and found.tracks == 1
    assert calls == [("serato", "D:/Musik")]


# ---------------------------------------------------------------------------
# Bau und Ergebnis
# ---------------------------------------------------------------------------

def test_progress_lines():
    started = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
    status = {"state": "laeuft", "phase": "merkmale", "phase_n": 2, "phase_total": 5, "done": 120, "total": 900,
              "started_at": started.isoformat(), "eta_s": 600, "device": "cuda", "device_problem": None}
    lines = gs.progress_lines(status, now=started + timedelta(minutes=12))
    assert lines[0] == "Schritt 2 von 5: Merkmale berechnen (120/900)"
    assert lines[1] == "läuft seit 12 min, noch etwa 10 min"
    assert lines[2] == "mit Grafikkarte"
    status.update(device="cpu", device_problem="keine_karte", stop_requested=True, started_at=started.timestamp())
    lines = gs.progress_lines(status, now=started + timedelta(minutes=12))
    assert "ohne Grafikkarte – nicht empfohlen (keine nutzbare NVIDIA-Grafikkarte)" in lines
    assert lines[-1] == "wird nach dem laufenden Track beendet …"
    assert gs.progress_lines({"state": "laeuft"})[0] == "Der Bau startet …"


def _last(**metrics):
    base = {"tracks": 420, "unreadable": 3, "top1": 0.62, "top3": 0.88, "baseline_top1": 0.41,
            "baseline_genre": "Hardcore",
            "genres": [{"genre": "Hardcore", "tracks": 300, "top1": 0.8, "top3": 0.95},
                       {"genre": "Hard Techno", "tracks": 120, "top1": 0.3, "top3": 0.7}],
            "too_few": [["Trance", 4]]}
    base.update(metrics)
    return {"result": "fertig", "version": "20261215-1000", "activated": False, "device": "cuda",
            "duration_s": 1500, "metrics": base}


def test_result_lines_of_a_finished_build():
    lines = gs.result_lines(_last())
    assert lines[0] == "Neues Modell 20261215-1000"
    text = "\n".join(lines)
    assert "Gebaut aus 420 Tracks; 3 konnten nicht gelesen werden." in text
    assert "trifft genau bei 62 von 100 Tracks" in text and "88 von 100" in text
    assert "Zum Vergleich die Regel „immer das häufigste Genre“ (Hardcore): 41 von 100." in text
    assert "Hardcore (300 Tracks): 80 genau, 95 unter den ersten drei" in text
    assert "Nicht gelernt (zu wenige Tracks): Trance 4" in text
    assert "Dauer: 25 min" in text
    assert gs.use_advised(_last())
    assert not gs.use_advised(_last(top1=0.40))
    assert not gs.use_advised({"result": "fehler"})


@pytest.mark.parametrize("reason, part", [
    ("karte_voll", "Grafikspeicher war voll"),
    ("unterbrochen", "unterbrochen"),
    ("kein_speicherplatz", "Speicherplatz"),
    ("netz", "Internetverbindung"),
    ("pruefsumme", "Prüfsumme"),
    ("zu_wenig_beispiele", "zu wenige"),
    ("fehler", "build.log"),
])
def test_result_lines_of_a_failed_build(reason, part):
    lines = gs.result_lines({"result": "fehler", "reason": reason, "message": "Traceback intern"},
                            log_path="C:/x/genre/build.log")
    text = "\n".join(lines)
    assert part in text
    assert "Traceback" not in text, "die rohe Meldung steht in build.log, nicht im Dialog"


def test_too_few_examples_names_the_unreadable_tracks():
    # Library-Laufwerk nicht erreichbar: dann hilft "mehr Tracks sammeln" nicht
    last = {"result": "fehler", "reason": "zu_wenig_beispiele",
            "metrics": {"tracks": 0, "unreadable": 20, "too_few": []}}
    text = "\n".join(gs.result_lines(last))
    assert "20 Tracks waren nicht lesbar" in text and "Laufwerk" in text
    last["metrics"]["unreadable"] = 0
    assert "nicht lesbar" not in "\n".join(gs.result_lines(last))
    assert "nicht lesbar" not in "\n".join(gs.result_lines({"result": "fehler", "reason": "zu_wenig_beispiele",
                                                              "metrics": "kaputt"}))


def test_a_cancelled_build_keeps_the_features():
    text = "\n".join(gs.result_lines({"result": "abgebrochen"}))
    assert "abgebrochen" in text and "Merkmale" in text


def test_refusal_texts():
    assert gs.refusal_text(gs.REFUSE_AUTOCUE) == "Auto-Cue baut gerade ein Modell – der Klang-Bau startet erst danach."
    for code in (gs.REFUSE_INSTALL, gs.REFUSE_IN_USE, gs.REFUSE_RUNNING, gs.REFUSE_DEVICE):
        assert gs.refusal_text(code)
    assert gs.sound_busy_text() == ("Während das Klang-Modell der Genre-Erkennung rechnet (Bau, Geräteprüfung oder "
                                    "Genre-Lauf), wird nichts installiert – danach erneut versuchen.")


def test_all_texts_have_an_english_version():
    i18n._current_language = "en"
    samples = [gs.gpu_reason(), gs.intro_text(), gs.download_text(), gs.no_restart_text(), gs.next_steps_text(),
               gs.sound_busy_text(), gs.advice_text(), gs.estimate_text(1200, None),
               *gs.library_lines(_check(too_few=[("Trance", 4)])), gs.verdict_text(_check()),
               gs.verdict_text(_check(per_genre={"A": 20}, ready=False)), gs.build_text(_check()),
               *gs.result_lines(_last()), *gs.progress_lines({"state": "laeuft", "phase": "training", "phase_n": 4,
                                                              "phase_total": 5}),
               *(gs.refusal_text(c) for c in (gs.REFUSE_AUTOCUE, gs.REFUSE_INSTALL, gs.REFUSE_IN_USE,
                                             gs.REFUSE_RUNNING, gs.REFUSE_DEVICE))]
    for reason in ("karte_voll", "unterbrochen", "kein_speicherplatz", "netz", "pruefsumme", "zu_wenig_beispiele",
                   "fehler"):
        samples += gs.result_lines({"result": "fehler", "reason": reason}, log_path="x")
    samples += gs.result_lines({"result": "abgebrochen"})
    samples += gs.result_lines({"result": "fehler", "reason": "zu_wenig_beispiele", "metrics": {"unreadable": 3}})
    german = [s for s in samples if any(ch in s for ch in "äöüßÄÖÜ") or " der " in s or " und " in s]
    assert german == []


def test_the_module_does_not_import_heavy_packages():
    spec = importlib.util.find_spec("musicautomate.core.genre_setup")
    source = open(spec.origin, encoding="utf-8").read()
    for name in ("import torch", "import numpy", "import soundfile", "import transformers", "PySide6"):
        assert name not in source
