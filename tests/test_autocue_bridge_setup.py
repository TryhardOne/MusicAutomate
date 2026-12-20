"""Bruecke zu autocue: mitgeliefertes autocue, Ordnerregel, keine Rechnersperre,
Vorpruefung ohne Einschalt-Pflicht, ffmpeg im PATH und die neuen Befehle der
Einrichtung (Umbau "eigenes Cue-Modell fuer andere Nutzer", 04.12.2026).

Anlass: MusicAutomate soll auf jedem Rechner aus der Library des Nutzers ein
eigenes Cue-Modell bauen (Vertrag contract_autocue_ma_einrichtung.md).
Bis dahin lief autocue nur auf STUDIOPC aus einem fest eingestellten Ordner.
Kein Test startet das echte autocue: Prozesse kommen aus FakePopen (hier) bzw.
aus tests/fake_autocue (test_fake_autocue_setup.py).
"""

from __future__ import annotations

import ntpath
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge as bridge

from tests.test_autocue_bridge import FakePopen, _no_popen, make_doc

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LEGACY = bridge.LEGACY_AUTOCUE_DIR  # der alte Vorgabewert (Altordner auf dem freigegebenen Rechner)
_HEAD, _TAIL = ntpath.split(LEGACY)


@pytest.fixture
def bundled(tmp_path, monkeypatch):
    """Ein mitgeliefertes autocue in tmp_path (BUNDLED_DIR umgebogen)."""
    folder = tmp_path / "repo" / "autocue"
    (folder / "autocue").mkdir(parents=True)
    (folder / "autocue" / "__main__.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    monkeypatch.setattr(bridge, "BUNDLED_DIR", str(folder))
    return folder


@pytest.fixture
def autocue_dir(tmp_path):
    folder = tmp_path / "autocue_tool"
    (folder / "autocue").mkdir(parents=True)
    (folder / "autocue" / "__main__.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    return folder


@pytest.fixture
def cfg(autocue_dir):
    return {"autocue_enabled": True, "autocue_dir": str(autocue_dir)}


@pytest.fixture
def work_dir(tmp_path):
    return tmp_path / "work"


# ---------------------------------------------------------------------------
# Mitgeliefertes autocue und Ordnerregel
# ---------------------------------------------------------------------------

def test_bundled_dir_is_the_autocue_folder_of_the_repo_without_resolve():
    """Anlass: der autocue-Code liegt kuenftig unter <repo>/autocue (Paket
    <repo>/autocue/autocue). Absicht: der Ordner wird aus __file__ mit
    abspath+normpath gebildet, nie mit resolve() (das loest unter Windows
    Laufwerke/Verknuepfungen auf; Vergleiche mit _is_within passten nicht mehr)."""
    expected = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(bridge.__file__)),
                                             "..", "..", "autocue"))
    assert bridge.BUNDLED_DIR == expected
    assert bridge.BUNDLED_DIR == os.path.normpath(str(PROJECT_ROOT / "autocue"))


def test_the_default_of_autocue_dir_is_empty_and_means_bundled():
    from musicautomate.core.config import DEFAULTS
    assert DEFAULTS["autocue_dir"] == ""


def test_empty_folder_runs_the_bundled_autocue(bundled):
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": ""})
    assert (pre.ok, pre.reason, pre.autocue_dir) == (True, "ok", str(bundled))
    assert bridge.preflight({"autocue_enabled": True}).autocue_dir == str(bundled)


@pytest.mark.parametrize("legacy", [LEGACY, LEGACY.replace("\\", "/").swapcase(), LEGACY + "\\", " " + LEGACY + " ",
                                    _HEAD + "\\\\" + _TAIL, ntpath.join(_HEAD, ".", _TAIL),
                                    ntpath.join(_HEAD, "x", "..", _TAIL)],
                         ids=["original", "trenner_und_gross_klein", "schlussstrich", "leerzeichen",
                              "doppelter_trenner", "punkt", "punktpunkt"])
def test_the_old_default_on_another_computer_runs_the_bundled_autocue(bundled, monkeypatch, legacy):
    """Ursache: Config._load fuellte den alten Vorgabewert auf JEDEM
    Rechner in die config.json. Absicht: ausserhalb von STUDIOPC gilt er als
    "mitgeliefert" — ohne die Konfiguration zu aendern. Nachtrag
    04.12.2026: verglichen wurde nur Gross/Klein, Schraegstrich und
    Schlussstrich — ein doppelter Trenner oder ein "."-Segment endete mit
    ORDNER_FEHLT. Absicht: echte Pfad-Normalisierung (ntpath.normpath)."""
    monkeypatch.setenv("COMPUTERNAME", "DJ-LAPTOP")
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": legacy})
    assert (pre.ok, pre.autocue_dir) == (True, str(bundled))


def test_the_old_default_stays_on_studiopc(bundled, monkeypatch):
    """Auf STUDIOPC bleibt alles wie es war: dort laeuft weiter das alte autocue aus dem
    Altordner (hier gibt es ihn nicht: ordner_fehlt, kein stiller Rueckfall)."""
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": LEGACY})
    assert pre.reason == "ordner_fehlt"
    assert pre.autocue_dir == os.path.normpath(os.path.abspath(LEGACY))


def test_another_folder_is_used_as_set_even_when_invalid(bundled, tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "DJ-LAPTOP")
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": str(tmp_path / "gibtsnicht")})
    assert (pre.reason, pre.autocue_dir) == ("ordner_fehlt", str(tmp_path / "gibtsnicht"))


def test_missing_bundled_autocue_names_the_bundled_folder(tmp_path, monkeypatch):
    missing = tmp_path / "repo" / "autocue"
    monkeypatch.setattr(bridge, "BUNDLED_DIR", str(missing))
    result = bridge.run({"autocue_enabled": True, "autocue_dir": ""}, "status", [],
                        work_dir=tmp_path / "work", popen=_no_popen)
    assert result.reason == "ordner_fehlt"
    assert result.error == f"mitgeliefertes autocue fehlt ({missing})"


def test_uses_bundled_helper(bundled, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "DJ-LAPTOP")
    assert bridge.uses_bundled("") and bridge.uses_bundled(None) and bridge.uses_bundled(LEGACY)
    assert not bridge.uses_bundled(r"D:\autocue")
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    assert not bridge.uses_bundled(LEGACY) and bridge.uses_bundled("  ")


# ---------------------------------------------------------------------------
# Ohne Besitzerdatei (20.12.2026): namensfreie Form des alten Vorgabewerts
# ---------------------------------------------------------------------------

OLD_FORMS = [r"C:\Users\x\Tools\autocue", r"D:\Users\owner\Tools\autocue", "c:/users/Studio/tools/autocue",
             r"C:\USERS\X\TOOLS\AUTOCUE" + "\\", r"C:\Users\x\Tools\.\autocue", r"C:\Users\x\Tools\y\..\autocue",
             r"\\?\C:\Users\x\Tools\autocue", r"C:\Users\x\Tools\autocue.", r"C:\Users\x\Tools\autocue. ",
             r"\\localhost\c$\Users\x\Tools\autocue", r"\\?\UNC\localhost\C$\Users\x\Tools\autocue",
             "  " + r"C:\Users\x\Tools\autocue" + "  "]
OLD_IDS = ["original", "anderes_laufwerk", "schraegstriche", "gross_schlussstrich", "punkt", "punktpunkt",
           "praefix", "schlusspunkt", "schlusspunkt_leerzeichen", "admin_freigabe", "praefix_unc", "leerzeichen"]


@pytest.mark.parametrize("old", OLD_FORMS, ids=OLD_IDS)
def test_without_owner_file_a_missing_old_form_runs_the_bundled_autocue(bundled, owner_missing, old):
    """Fremder Rechner mit alter config.json: der Ordner fehlt hier -> mitgeliefert (wie bisher)."""
    assert bridge.uses_bundled(old) and not bridge.blocked_old_dir(old)
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": old})
    assert (pre.ok, pre.autocue_dir) == (True, str(bundled))


@pytest.mark.parametrize("old", OLD_FORMS, ids=OLD_IDS)
def test_without_owner_file_an_existing_old_form_starts_nothing(bundled, owner_missing, monkeypatch, tmp_path, old):
    """Gibt es den Ordner hier (freigegebener Rechner, Datei noch nicht da),
    startet weder das alte noch das mitgelieferte autocue: besitzer_fehlt."""
    monkeypatch.setattr(bridge, "_exists_here", lambda raw: True)
    assert not bridge.uses_bundled(old) and bridge.blocked_old_dir(old)
    cfg = {"autocue_enabled": True, "autocue_dir": old}
    pre = bridge.preflight(cfg)
    assert (pre.ok, pre.reason) == (False, "besitzer_fehlt")
    result = bridge.run(cfg, "status", [], work_dir=tmp_path / "work", popen=_no_popen)
    assert result.reason == "besitzer_fehlt"
    assert "besitzer" in result.error.lower() and bridge.OWNER_FILE_NAME in result.error
    assert not bridge.preflight(dict(cfg, autocue_enabled=False)).reason == "besitzer_fehlt"  # aus bleibt aus


def test_without_owner_file_the_real_folder_is_found_in_every_spelling(bundled, owner_missing, monkeypatch, tmp_path):
    """Ohne Ersatz von _exists_here: ~, %USERPROFILE% und derselbe Ordner unter
    anderem Namen (os.path.samefile mit <Benutzerordner>/Tools/autocue)."""
    home = tmp_path / "home"
    old = home / "Tools" / "autocue"
    (old / "autocue").mkdir(parents=True)
    (old / "autocue" / "__main__.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(bridge, "_home_old_dirs", lambda: [str(old)])
    link = tmp_path / "verknuepfung"
    try:
        link.symlink_to(old, target_is_directory=True)
        spellings = [str(link)]
    except OSError:  # keine Rechte fuer Verknuepfungen (Windows ohne Entwicklermodus)
        spellings = []
    for raw in ["~/Tools/autocue", "%USERPROFILE%/Tools/autocue", str(old), *spellings]:
        assert bridge.blocked_old_dir(raw), raw
        assert bridge.preflight({"autocue_enabled": True, "autocue_dir": raw}).reason == "besitzer_fehlt", raw
    assert bridge.owner_folder_here()


@pytest.mark.parametrize("other", [r"C:\Users\x\Tools\autocue2", r"D:\autocue", r"C:\Users\x\autocue",
                                   r"C:\Tools\autocue", r"C:\Users\x\Tools\autocue\autocue"])
def test_without_owner_file_another_folder_is_used_as_set(bundled, owner_missing, monkeypatch, other):
    monkeypatch.setattr(bridge, "_exists_here", lambda raw: True)
    assert not bridge.uses_bundled(other) and not bridge.blocked_old_dir(other)
    pre = bridge.preflight({"autocue_enabled": True, "autocue_dir": other})
    assert pre.reason == "ordner_fehlt" and pre.autocue_dir == os.path.normpath(os.path.abspath(other))


def test_without_owner_file_empty_means_bundled(bundled, owner_missing, monkeypatch):
    monkeypatch.setattr(bridge, "_exists_here", lambda raw: True)
    for raw in ("", "  ", None):
        assert bridge.uses_bundled(raw) and not bridge.blocked_old_dir(raw)
    assert bridge.preflight({"autocue_enabled": True, "autocue_dir": ""}).autocue_dir == str(bundled)


def test_a_broken_owner_file_counts_as_missing_and_names_its_problem(bundled, owner_missing, monkeypatch, tmp_path):
    owner_missing("kein JSON (Zeile 3)")
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    assert not bridge.is_autocue_host()
    assert bridge.uses_bundled(r"C:\Users\x\Tools\autocue")  # fehlt hier: mitgeliefert
    monkeypatch.setattr(bridge, "_exists_here", lambda raw: True)
    result = bridge.run({"autocue_enabled": True, "autocue_dir": r"C:\Users\x\Tools\autocue"}, "status", [],
                        work_dir=tmp_path / "work", popen=_no_popen)
    assert result.reason == "besitzer_fehlt" and "kein JSON (Zeile 3)" in result.error


def test_with_owner_file_the_old_default_rule_is_unchanged(bundled, monkeypatch):
    """Mit Besitzerdatei gilt nur der exakte Wert (normalisiert), wie bisher:
    eine andere Altform startet wie eingestellt, nie besitzer_fehlt."""
    monkeypatch.setattr(bridge, "_exists_here", lambda raw: True)
    for host in ("DJ-LAPTOP", "STUDIOPC"):
        monkeypatch.setenv("COMPUTERNAME", host)
        assert not bridge.blocked_old_dir(LEGACY) and not bridge.blocked_old_dir(r"C:\Users\x\Tools\autocue")
        assert not bridge.uses_bundled(r"C:\Users\x\Tools\autocue")
    assert not bridge.uses_bundled(LEGACY)
    monkeypatch.setenv("COMPUTERNAME", "DJ-LAPTOP")
    assert bridge.uses_bundled(LEGACY)


# ---------------------------------------------------------------------------
# Keine Rechnersperre mehr
# ---------------------------------------------------------------------------

def test_preflight_has_no_computer_gate(cfg, monkeypatch):
    """Ob ein Rechner schreiben darf, sagt kuenftig autocue (setup bzw. Exit 7)."""
    monkeypatch.setenv("COMPUTERNAME", "DJ-LAPTOP")
    assert bridge.preflight(cfg).ok
    assert not hasattr(bridge, "ANDERER_RECHNER")
    # pakete_fehlen: numpy/mutagen fehlen im Interpreter der App (Vertrag 0.4)
    # besitzer_fehlt: ohne Besitzerdatei ein vorhandener Ordner in der Form des alten Vorgabewerts (20.12.2026)
    assert bridge.PREFLIGHT_REASONS == ("ok", "deaktiviert", "ordner_fehlt", "kein_python", "pakete_fehlen",
                                        "besitzer_fehlt")


# ---------------------------------------------------------------------------
# Vorpruefung, Umgebung
# ---------------------------------------------------------------------------

def test_preflight_can_skip_the_switch(cfg):
    """M-01: der Einrichtungs-Dialog muss autocue aufrufen koennen, solange
    Auto-Cue noch aus ist."""
    cfg["autocue_enabled"] = False
    assert bridge.preflight(cfg).reason == "deaktiviert"
    assert bridge.preflight(cfg, require_enabled=False).ok


def test_run_passes_require_enabled_and_executable(cfg, work_dir, tmp_path):
    """M-13: der Verbundtest braucht einen anderen Interpreter als die App."""
    exe = tmp_path / "py" / "python.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    cfg["autocue_enabled"] = False
    assert bridge.run(cfg, "status", [], work_dir=work_dir, popen=_no_popen).reason == "deaktiviert"
    popen = FakePopen()
    result = bridge.run(cfg, "status", [], work_dir=work_dir, popen=popen,
                        require_enabled=False, executable=str(exe))
    assert result.ok, result.error
    assert popen.proc.cmd[0] == str(exe)


def test_build_env_appends_the_ffmpeg_folder_to_path(tmp_path):
    """M-10: autocue braucht ffmpeg; die App kennt seinen Pfad. Ein ffmpeg im
    PATH des Nutzers behaelt Vorrang (der Ordner kommt ans ENDE)."""
    folder = str(tmp_path / "tools" / "ffmpeg")
    base = {"PATH": os.pathsep.join(["/usr/bin", "/opt/user-ffmpeg"])}
    env = bridge.build_env(str(tmp_path), base, ffmpeg_dir=folder)
    assert env["PATH"].split(os.pathsep) == ["/usr/bin", "/opt/user-ffmpeg", folder]
    assert base["PATH"] == os.pathsep.join(["/usr/bin", "/opt/user-ffmpeg"])
    assert bridge.build_env(str(tmp_path), {}, ffmpeg_dir=folder)["PATH"] == folder
    assert "PATH" not in bridge.build_env(str(tmp_path), {})


def test_build_env_finds_the_path_key_without_regard_to_case_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(bridge, "_IS_WINDOWS", True)
    env = bridge.build_env(str(tmp_path), {"Path": r"C:\Windows"}, ffmpeg_dir=r"C:\ff")
    assert env == {**env, "Path": r"C:\Windows" + os.pathsep + r"C:\ff"}
    assert "PATH" not in env


def test_run_gives_the_folder_of_an_existing_ffmpeg_path(cfg, work_dir, tmp_path):
    ffmpeg = tmp_path / "ff" / "ffmpeg.exe"
    ffmpeg.parent.mkdir()
    ffmpeg.write_bytes(b"")
    cfg["ffmpeg_path"] = str(ffmpeg)
    popen = FakePopen()
    bridge.run(cfg, "status", [], work_dir=work_dir, popen=popen)
    assert popen.proc.kwargs["env"]["PATH"].split(os.pathsep)[-1] == str(ffmpeg.parent)
    cfg["ffmpeg_path"] = str(tmp_path / "weg" / "ffmpeg.exe")
    bridge.run(cfg, "status", [], work_dir=work_dir, popen=popen)
    assert str(tmp_path / "weg") not in popen.proc.kwargs["env"].get("PATH", "")


# ---------------------------------------------------------------------------
# Neue Befehle
# ---------------------------------------------------------------------------

def test_exit_8_and_the_new_reasons():
    assert bridge.EXIT_REASONS[8] == "voraussetzung_fehlt"
    assert (bridge.VORAUSSETZUNG_FEHLT, bridge.NICHT_UNTERSTUETZT, bridge.LIBRARY_FEHLT,
            bridge.LIBRARY_UNGEEIGNET, bridge.FREMD_BESCHRIEBEN, bridge.LAEUFT_SCHON,
            bridge.MASCHINE_NICHT_FREIGEGEBEN) == (
        "voraussetzung_fehlt", "nicht_unterstuetzt", "library_fehlt", "library_ungeeignet",
        "fremd_beschrieben", "laeuft_schon", "maschine_nicht_freigegeben")


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake_run(cfg_, sub, args=(), **kw):
        seen.append(dict(sub=sub, args=list(args), **kw))
        return bridge.BridgeResult(True, "ok", 0, {})

    monkeypatch.setattr(bridge, "run", fake_run)
    return seen


@pytest.mark.parametrize("call, sub, args, timeout", [
    (lambda c, w: bridge.setup_check(c, "D:/Musik", work_dir=w), "einrichten",
     ["--pruefen", "--library", "D:/Musik"], None),
    (lambda c, w: bridge.setup_apply(c, "D:/Musik", work_dir=w), "einrichten",
     ["--library", "D:/Musik"], bridge.LEARNING_TIMEOUT_S),
    (lambda c, w: bridge.launch_training(c, work_dir=w), "lernen", ["--neu"], bridge.LEARNING_TIMEOUT_S),
    (lambda c, w: bridge.cancel_training(c, work_dir=w), "lernen", ["--abbrechen"], bridge.LEARNING_TIMEOUT_S),
    (lambda c, w: bridge.use_model(c, "v-20261201-2214", work_dir=w), "modell",
     ["--verwenden", "v-20261201-2214"], bridge.LEARNING_TIMEOUT_S),
])
def test_setup_commands(cfg, work_dir, calls, call, sub, args, timeout):
    """Vertrag 3/4: Ergebnisdatei (run), nie --json, nie --cpu beim Lernen
    (V16), Einrichtung auch bei ausgeschaltetem Auto-Cue (M-01)."""
    call(cfg, work_dir)
    seen = calls[-1]
    assert (seen["sub"], seen["args"], seen["timeout_s"]) == (sub, args, timeout)
    assert seen["require_enabled"] is False
    assert "--cpu" not in seen["args"] and "--json" not in seen["args"]


def test_setup_check_hands_progress_and_cancel_to_run(cfg, work_dir, calls):
    progress, cancel = (lambda n, t: None), (lambda: False)
    bridge.setup_check(cfg, "D:/Musik", work_dir=work_dir, progress_cb=progress, cancel_check=cancel)
    assert calls[-1]["on_progress"] is progress and calls[-1]["cancel_check"] is cancel


def test_training_never_takes_a_cancel_check(cfg, work_dir, calls):
    """Ein Lernlauf ist nie abbrechbar: ein Abbruch per kill_tree traefe das abgekoppelte Kind."""
    bridge.launch_training(cfg, work_dir=work_dir, cancel_check=lambda: True)
    assert "cancel_check" not in calls[-1]
    assert calls[-1]["kill_on_timeout"] is False
    bridge.launch_learning(cfg, work_dir=work_dir)
    assert calls[-1]["kill_on_timeout"] is False


@pytest.mark.parametrize("bad", ["", None, "a b", "--x", "v;del", 5])
def test_use_model_refuses_bad_versions(cfg, work_dir, bad):
    result = bridge.use_model(cfg, bad, work_dir=work_dir, popen=_no_popen)
    assert (result.ok, result.reason) == (False, "aufruffehler")


def test_setup_check_refuses_an_empty_library(cfg, work_dir):
    for bad in ("", "   ", None):
        assert bridge.setup_check(cfg, bad, work_dir=work_dir, popen=_no_popen).reason == "aufruffehler"
        assert bridge.setup_apply(cfg, bad, work_dir=work_dir, popen=_no_popen).reason == "aufruffehler"


@pytest.mark.parametrize("name", ["launch_training", "launch_learning"])
def test_a_time_limit_while_launching_never_kills(cfg, work_dir, monkeypatch, name):
    """M-03/V5: das Zeitlimit des Startbefehls beendet nie den Prozessbaum
    (kill_tree /T traefe das gerade abgekoppelte Kind). MusicAutomate wartet
    nur nicht laenger und meldet zeitlimit."""
    launch = getattr(bridge, name)
    killed = []
    monkeypatch.setattr(bridge, "kill_tree", lambda proc, timeout_s=0: killed.append(proc))
    popen = FakePopen(forever=True)
    started = time.monotonic()
    try:
        result = launch(cfg, work_dir=work_dir, popen=popen, timeout_s=0.4)
        took = time.monotonic() - started
        assert (result.ok, result.reason, result.timed_out) == (False, "zeitlimit", True)
        assert killed == [] and not popen.proc.killed
        assert took < 3, "wartet nicht auf das Prozessende"
        assert "nicht beendet" in result.error
    finally:
        popen.proc.kill()


def test_setup_check_has_no_time_limit_but_can_be_cancelled(cfg, work_dir, monkeypatch):
    killed = []

    def fake_kill(proc, timeout_s=0):
        killed.append(proc)
        proc.kill()

    monkeypatch.setattr(bridge, "kill_tree", fake_kill)
    popen = FakePopen(forever=True)
    flag = threading.Event()
    threading.Timer(0.5, flag.set).start()
    result = bridge.setup_check(cfg, "D:/Musik", work_dir=work_dir, popen=popen, cancel_check=flag.is_set)
    assert (result.reason, result.cancelled) == ("abgebrochen", True)
    assert killed == [popen.proc]


def test_setup_check_reports_progress_and_events(cfg, work_dir):
    lines = ['{"event":"phase","name":"liste"}',
             '{"event":"progress","n":1,"total":2,"path":"a.mp3"}',
             '{"event":"progress","n":2,"total":2,"path":"b.mp3"}']
    doc = make_doc(command="einrichten", action="pruefen", ready=True)
    popen = FakePopen(lines=lines, document=doc)
    progress, events = [], []
    result = bridge.setup_check(cfg, "D:/Musik", work_dir=work_dir, popen=popen,
                                progress_cb=lambda n, t: progress.append((n, t)), on_event=events.append)
    assert result.ok and result.data["action"] == "pruefen"
    assert progress == [(1, 2), (2, 2)]
    assert events[0] == {"event": "phase", "name": "liste"}
