"""core/autocue_setup: Regeln des Einrichtungs-Dialogs.

Anlass: Andere Nutzer sollen Auto-Cue selbst einrichten und ein eigenes Modell
bauen (04.12.2026). Der Dialog muss dafuer VOR jedem
autocue-Aufruf wissen, was fehlt: Python-Version, Pakete, ffmpeg, NVIDIA-Karte,
und welche torch-Variante zu installieren ist. Ursache der Vorsicht: autocue
selbst kann das Fehlen von numpy/mutagen nicht melden (der CLI-Start bricht
vorher ab, Vertrag 0.4), und eine falsche torch-Variante rechnet still auf dem
Prozessor ("Training ohne Grafikkarte wird nicht empfohlen"). Absicht: alle Regeln Qt-frei und ohne Prozess testbar —
nvidia-smi, pip und autocue werden hier NIE gestartet (Attrappen fuer den
Prozessstart).
"""

from __future__ import annotations

import subprocess
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from musicautomate.core import autocue_setup as setup
from musicautomate.core import i18n

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = PROJECT_ROOT / "autocue" / "pyproject.toml"

# Beispielwerte (erfunden) einer aktuellen Karte (Compute Capability 12.0, Treiber ab 580).
CARD_SMI = "NVIDIA Testkarte 16 GB, 12.0, 590.00, 16384\n"
CARD_GERAET = {
    "schema": "autocue-ma/1", "format": "autocue-geraet/1", "reason": "ok", "exit": 0,
    "device": "cuda", "problem": None, "detail": None, "torch": "2.11.0+cu128", "cuda_build": "12.8",
    "gpu": {"name": "NVIDIA Testkarte 16 GB", "memory_bytes": 17179869184, "capability": "12.0"},
}


@pytest.fixture(autouse=True)
def _german():
    old = i18n._current_language
    i18n._current_language = "de"
    yield
    i18n._current_language = old


def card(cap=(8, 9), driver="585.00", mem=12288, name="NVIDIA Testkarte 12 GB"):
    return setup.GpuCard(name=name, capability=cap, driver=driver, memory_mib=mem)


def device(dev="cuda", problem=None, cuda_build="13.2", detail=None):
    return setup.device_info({"device": dev, "problem": problem, "detail": detail,
                              "torch": "2.15.0+cu132" if cuda_build else "2.15.0+cpu",
                              "cuda_build": cuda_build, "gpu": None})


# ---------------------------------------------------------------------------
# Konstanten: Python-Version und Paketliste
# ---------------------------------------------------------------------------

def test_minimum_python_and_the_package_list():
    assert setup.MIN_PYTHON == (3, 13)
    assert setup.package_names() == ("numpy", "mutagen", "scipy", "scikit-learn", "torch", "joblib",
                                     "threadpoolctl")
    # Was der CLI-Start braucht (Vertrag 0.4) — davor ruft der Dialog autocue nie auf.
    assert setup.START_PACKAGES == ("numpy", "mutagen")
    assert setup.import_name("scikit-learn") == "sklearn" and setup.import_name("numpy") == "numpy"
    assert setup.requirement_name("scikit-learn>=1.5") == "scikit-learn"
    assert setup.requirement_name("torch") == "torch"


@pytest.mark.skipif(not PYPROJECT.is_file(), reason="<kopie>/autocue/pyproject.toml fehlt")
def test_the_package_list_matches_the_bundled_pyproject():
    """Die Paketliste ist eine Konstante (kein Parsen zur Laufzeit, M-08);
    dieser Test haelt sie mit dem mitgelieferten autocue gleich."""
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]
    assert sorted(setup.REQUIREMENTS) == sorted(project["dependencies"])
    assert project["requires-python"] == ">={}.{}".format(*setup.MIN_PYTHON)


# ---------------------------------------------------------------------------
# Voraussetzungen ohne autocue
# ---------------------------------------------------------------------------

def _env(**kw):
    found = kw.pop("found", {"numpy", "mutagen", "scipy", "sklearn", "torch", "joblib", "threadpoolctl"})
    kw.setdefault("version_info", (3, 13, 7))
    kw.setdefault("which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None)
    kw.setdefault("cards", [])
    return setup.check_environment({}, find_spec=lambda name: object() if name in found else None, **kw)


def test_check_environment_reports_python_packages_and_ffmpeg():
    env = _env()
    assert env.python == (3, 13, 7) and env.python_ok and env.missing == () and env.ffmpeg
    assert env.start_ready and not env.torch_missing
    env = _env(found={"numpy", "scipy"}, which=lambda name: None)
    assert env.missing == ("mutagen", "scikit-learn", "torch", "joblib", "threadpoolctl")
    assert not env.ffmpeg and not env.start_ready and env.torch_missing


def test_python_too_old_blocks_autocue():
    env = _env(version_info=(3, 12, 4))
    assert not env.python_ok and not env.start_ready
    text = setup.python_text(env)
    assert "3.13" in text and "die App selbst läuft weiter" in text


def test_ffmpeg_of_the_app_counts(tmp_path):
    exe = tmp_path / "ffmpeg.exe"
    exe.write_bytes(b"")
    env = setup.check_environment({"ffmpeg_path": str(exe)}, version_info=(3, 13, 0),
                                  find_spec=lambda name: object(), which=lambda name: None, cards=[])
    assert env.ffmpeg


def test_check_environment_finds_cards_through_nvidia_smi():
    calls = []

    def runner(cmd):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout=CARD_SMI)

    env = setup.check_environment({}, version_info=(3, 13, 7), find_spec=lambda name: object(),
                                  which=lambda name: "C:/x/" + name, smi_runner=runner)
    assert env.cards == (setup.GpuCard("NVIDIA Testkarte 16 GB", (12, 0), "590.00", 16384),)
    assert calls and calls[0][0] == "C:/x/nvidia-smi"


# ---------------------------------------------------------------------------
# nvidia-smi lesen
# ---------------------------------------------------------------------------

def test_the_query_of_nvidia_smi():
    assert setup.nvidia_smi_command("smi") == [
        "smi", "--query-gpu=name,compute_cap,driver_version,memory.total", "--format=csv,noheader,nounits"]
    assert setup.nvidia_smi_command("smi", with_capability=False) == [
        "smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"]


def test_nvidia_smi_is_found_in_path_or_in_system32():
    assert setup.nvidia_smi_path(which=lambda n: "/p/nvidia-smi", environ={}, isfile=lambda p: False) \
        == "/p/nvidia-smi"
    found = setup.nvidia_smi_path(which=lambda n: None, environ={"SystemRoot": r"C:\Windows"},
                                  isfile=lambda p: True)
    assert found.replace("/", "\\").lower() == r"c:\windows\system32\nvidia-smi.exe"
    assert setup.nvidia_smi_path(which=lambda n: None, environ={}, isfile=lambda p: False) is None


@pytest.mark.parametrize("text, with_cap, expected", [
    (CARD_SMI, True, [setup.GpuCard("NVIDIA Testkarte 16 GB", (12, 0), "590.00", 16384)]),
    ("NVIDIA Testkarte 12 GB, 8.9, 560.00, 12288\nTesla P4, 6.1, 560.00, 7680\n", True,
     [setup.GpuCard("NVIDIA Testkarte 12 GB", (8, 9), "560.00", 12288),
      setup.GpuCard("Tesla P4", (6, 1), "560.00", 7680)]),
    ("Quadro K2200, 472.12, 4096\n", False, [setup.GpuCard("Quadro K2200", None, "472.12", 4096)]),
    ("Weird, Name, With Commas, 7.5, 580.10, [N/A]\n", True,
     [setup.GpuCard("Weird, Name, With Commas", (7, 5), "580.10", None)]),
    ("", True, []),
    ('Field "compute_cap" is not a valid field to query.\n', True, None),
    ("NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.\n", True, None),
])
def test_parse_nvidia_smi(text, with_cap, expected):
    assert setup.parse_nvidia_smi(text, with_capability=with_cap) == expected


def _runner(*answers):
    calls = []

    def run(cmd):
        calls.append(cmd)
        answer = answers[len(calls) - 1]
        if isinstance(answer, BaseException):
            raise answer
        return SimpleNamespace(returncode=answer[0], stdout=answer[1])

    run.calls = calls
    return run


def test_nvidia_cards_one_current_card():
    run = _runner((0, CARD_SMI))
    assert setup.nvidia_cards(runner=run, which=lambda n: "smi") == [
        setup.GpuCard("NVIDIA Testkarte 16 GB", (12, 0), "590.00", 16384)]
    assert len(run.calls) == 1


def test_an_old_nvidia_smi_without_compute_cap_gets_a_second_query():
    run = _runner((6, 'Field "compute_cap" is not a valid field to query.\n'), (0, "Quadro K2200, 472.12, 4096\n"))
    assert setup.nvidia_cards(runner=run, which=lambda n: "smi") == [
        setup.GpuCard("Quadro K2200", None, "472.12", 4096)]
    assert "compute_cap" not in run.calls[1][1]


@pytest.mark.parametrize("answers", [
    ((0, ""),),                                                   # keine Karte
    ((9, "NVIDIA-SMI has failed"), (9, "NVIDIA-SMI has failed")),  # Treiber kaputt
    (subprocess.TimeoutExpired("smi", 15),),                      # Zeitlimit
    (OSError("kaputt"),),
])
def test_nvidia_cards_is_empty_on_no_card_error_or_timeout(answers):
    assert setup.nvidia_cards(runner=_runner(*answers), which=lambda n: "smi") == []


def test_nvidia_cards_without_the_tool_starts_nothing():
    run = _runner()
    assert setup.nvidia_cards(runner=run, which=lambda n: None, environ={}, isfile=lambda p: False) == []
    assert run.calls == []


def test_the_default_runner_has_a_time_limit_and_no_window(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(setup.subprocess, "run", fake_run)
    setup._run_smi(["smi"])
    assert seen["timeout"] == setup.NVIDIA_SMI_TIMEOUT_S == 15
    assert seen["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert seen["stdin"] is subprocess.DEVNULL


# ---------------------------------------------------------------------------
# geraet (Vertrag 3.4)
# ---------------------------------------------------------------------------

def test_device_info_of_a_current_card():
    info = setup.device_info(CARD_GERAET)
    assert (info.device, info.problem, info.torch, info.cuda_build) == ("cuda", None, "2.11.0+cu128", "12.8")
    assert (info.gpu_name, info.gpu_capability, info.gpu_memory_bytes) == (
        "NVIDIA Testkarte 16 GB", (12, 0), 17179869184)
    assert setup.device_info(None) is None and setup.device_info({"device": 5}).device is None


def test_device_capability_needs_geraet_1():
    assert setup.can_check_device(["einrichten/1", "geraet/1"])
    assert not setup.can_check_device(["einrichten/1"]) and not setup.can_check_device(None)


@pytest.mark.parametrize("problem, detail, expected", [
    ("kein_cuda_build", None, "Das installierte torch ist die Variante ohne Grafikkarten-Unterstützung."),
    ("keine_karte", None, "Keine nutzbare NVIDIA-Grafikkarte gefunden (keine Karte, oder der NVIDIA-Treiber "
                          "fehlt oder ist zu alt)."),
    ("karte_nicht_nutzbar", "CUDA error: no kernel image",
     "Die Grafikkarte wird von der installierten torch-Variante nicht unterstützt oder der Treiber meldet "
     "einen Fehler: CUDA error: no kernel image"),
    ("neu_und_unbekannt", None, "neu_und_unbekannt"),
])
def test_device_problem_texts(problem, detail, expected):
    assert setup.device_problem_text(problem, detail) == expected


def test_device_row_texts():
    env = _env()
    assert setup.device_text(env, device("cuda"), checked=True).startswith("Bau nutzt die Grafikkarte")
    info = setup.device_info(CARD_GERAET)
    assert setup.device_text(env, info, checked=True) == "Bau nutzt die Grafikkarte NVIDIA Testkarte 16 GB"
    assert setup.device_text(env, device("cpu", "kein_cuda_build", None), checked=True) == (
        "Bau würde OHNE Grafikkarte laufen: Das installierte torch ist die Variante ohne "
        "Grafikkarten-Unterstützung.")
    missing = _env(found={"numpy", "mutagen"})
    assert setup.device_text(missing, None, checked=False) == (
        "noch nicht prüfbar – wird nach der Installation geprüft")
    assert setup.device_text(env, None, checked=True) == (
        "unbekannt – ob eine Grafikkarte genutzt wird, zeigt sich erst beim Bau")


def test_card_row_texts():
    assert setup.cards_text([]) == "keine NVIDIA-Grafikkarte gefunden"
    assert setup.cards_text([setup.GpuCard("NVIDIA Testkarte 16 GB", (12, 0), "590.00", 16384)]) == (
        "NVIDIA Testkarte 16 GB – 16,0 GB Grafikspeicher, Treiber 590.00")


def test_cpu_build_needs_consent_only_when_the_device_is_cpu():
    """Ohne Grafikkarte nie ohne zweites Haekchen; Geraet unbekannt
    (kein geraet/1) verlangt keines; mit Grafikkarte gibt es keines."""
    assert setup.needs_cpu_consent(device("cpu", "keine_karte")) is True
    assert setup.needs_cpu_consent(device("cuda")) is False
    assert setup.needs_cpu_consent(None) is False


def test_the_mandatory_sentence_in_both_languages():
    assert setup.gpu_sentence() == "Training ohne Grafikkarte wird nicht empfohlen."
    assert "NVIDIA-Grafikkarte" in setup.gpu_reason() and "andere Grafikkarten" in setup.gpu_reason()
    i18n._current_language = "en"
    assert setup.gpu_sentence() == "Training without a graphics card is not recommended."


# ---------------------------------------------------------------------------
# torch_plan: Karten x Treiber x vorhandenes torch
# ---------------------------------------------------------------------------

NO_TORCH = None
CPU_TORCH = "cpu"
CUDA_OK = "cuda"
NOT_USABLE = "nicht_nutzbar"


def _device_for(torch_state, cuda_build="13.2"):
    if torch_state is NO_TORCH:
        return None
    if torch_state == CPU_TORCH:
        return device("cpu", "kein_cuda_build", None)
    if torch_state == CUDA_OK:
        return device("cuda", None, cuda_build)
    return device("cpu", "karte_nicht_nutzbar", cuda_build, detail="no kernel image")


@pytest.mark.parametrize("cap, driver, torch_state, action, variant, replaces", [
    # keine Karte
    (None, None, NO_TORCH, "installieren", "cpu", False),
    (None, None, CPU_TORCH, "nichts", None, False),
    # Capability 6.1 (Pascal): immer die Variante fuer aeltere Karten
    ((6, 1), "560.00", NO_TORCH, "installieren", "cu126", False),
    ((6, 1), "585.00", NO_TORCH, "installieren", "cu126", False),
    ((6, 1), "585.00", CPU_TORCH, "installieren", "cu126", True),
    ((6, 1), "585.00", CUDA_OK, "nichts", None, False),
    ((6, 1), "585.00", NOT_USABLE, "installieren", "cu126", True),
    # Capability 7.5 (Turing)
    ((7, 5), "560.00", NO_TORCH, "installieren", "cu126", False),
    ((7, 5), "585.00", NO_TORCH, "installieren", "cu132", False),
    ((7, 5), "585.00", CPU_TORCH, "installieren", "cu132", True),
    ((7, 5), "585.00", CUDA_OK, "nichts", None, False),
    # Capability 8.9 (Ada)
    ((8, 9), "560.00", NO_TORCH, "installieren", "cu126", False),
    ((8, 9), "585.00", NO_TORCH, "installieren", "cu132", False),
    ((8, 9), "560.00", CPU_TORCH, "installieren", "cu126", True),
    ((8, 9), "585.00", NOT_USABLE, "treiber", None, False),
    # Capability 12.0 (Blackwell): cu126 kennt sie nicht
    ((12, 0), "560.00", NO_TORCH, "treiber", None, False),
    ((12, 0), "590.00", NO_TORCH, "installieren", "cu132", False),
    ((12, 0), "590.00", CUDA_OK, "nichts", None, False),
    ((12, 0), "560.00", CPU_TORCH, "treiber", None, False),
    # Capability unbekannt (altes nvidia-smi): Variante fuer aeltere Karten
    ("unknown", "472.12", NO_TORCH, "installieren", "cu126", False),
    ("unknown", "585.00", NO_TORCH, "installieren", "cu126", False),
])
def test_torch_plan_table(cap, driver, torch_state, action, variant, replaces):
    cards = [] if cap is None else [card(cap=None if cap == "unknown" else cap, driver=driver)]
    plan = setup.torch_plan(cards, _device_for(torch_state), torch_installed=torch_state is not NO_TORCH)
    assert (plan.action, plan.variant, plan.replaces) == (action, variant, replaces)


def test_torch_plan_with_a_current_card_installs_nothing():
    cards = setup.parse_nvidia_smi(CARD_SMI)
    plan = setup.torch_plan(cards, setup.device_info(CARD_GERAET), torch_installed=True)
    assert plan.action == setup.PLAN_NOTHING


def test_torch_plan_hints_and_sizes():
    plan = setup.torch_plan([card(cap=(8, 9), driver="560.00")], None, torch_installed=False)
    assert plan.newer_driver_hint and plan.index_url == setup.TORCH_INDEX_OLD
    assert plan.size_gb == setup.TORCH_DOWNLOAD_GB["cu126"] == 2.6
    plan = setup.torch_plan([card(cap=(8, 9), driver="585.00")], None, torch_installed=False)
    assert not plan.newer_driver_hint and plan.index_url == setup.TORCH_INDEX_NEW and plan.size_gb == 2.1
    plan = setup.torch_plan([], None, torch_installed=False)
    assert plan.needs_cpu_consent and plan.index_url is None and plan.size_gb == 0.13
    assert setup.TORCH_INDEX_NEW == "https://download.pytorch.org/whl/cu132"
    assert setup.TORCH_INDEX_OLD == "https://download.pytorch.org/whl/cu126"
    assert (setup.NEW_MIN_CAPABILITY, setup.NEW_MIN_DRIVER, setup.OLD_MAX_CAPABILITY) == ((7, 5), 580, (9, 99))


def test_keine_karte_with_a_found_card_advises_the_driver():
    plan = setup.torch_plan([card(cap=(8, 9), driver="585.00")], device("cpu", "keine_karte"),
                            torch_installed=True)
    assert plan.action == setup.PLAN_DRIVER
    assert "Treiber" in setup.plan_text(plan)


def test_plan_texts():
    driver = setup.torch_plan([card(cap=(12, 0), driver="560.00")], None, torch_installed=False)
    assert setup.plan_text(driver) == "NVIDIA-Treiber aktualisieren (580 oder neuer), dann erneut prüfen."
    old = setup.torch_plan([card(cap=(8, 9), driver="560.00")], None, torch_installed=False)
    assert "aktueller NVIDIA-Treiber (580 oder neuer)" in setup.plan_text(old)


# ---------------------------------------------------------------------------
# pip-Befehle (zwei Phasen)
# ---------------------------------------------------------------------------

def test_install_specs_follow_the_plan():
    env = _env(found={"numpy", "mutagen", "scipy", "sklearn", "joblib", "threadpoolctl"})
    plan = setup.torch_plan([card()], None, torch_installed=False)
    assert setup.install_specs(env, plan) == ["torch>=2.5"]
    env = _env(found={"numpy", "scipy"})
    driver = setup.torch_plan([card(cap=(12, 0), driver="560.00")], None, torch_installed=False)
    assert setup.install_specs(env, driver) == ["mutagen>=1.47", "scikit-learn>=1.5", "joblib", "threadpoolctl"]
    env = _env()
    replace = setup.torch_plan([card()], device("cpu", "kein_cuda_build", None), torch_installed=True)
    assert setup.install_specs(env, replace) == ["torch>=2.5"]
    assert setup.install_specs(env, setup.torch_plan([card()], device("cuda"), torch_installed=True)) == []


def test_download_commands_with_graphics_card_support():
    plan = setup.torch_plan([card()], None, torch_installed=False)
    cmds = setup.download_commands("py", "W", ["numpy>=2.0", "torch>=2.5"], plan)
    assert cmds == [
        ["py", "-m", "pip", "download", "--only-binary=:all:", "-d", "W", "--disable-pip-version-check",
         "--no-input", "--progress-bar", "off", "--index-url", "https://download.pytorch.org/whl/cu132",
         "torch>=2.5"],
        ["py", "-m", "pip", "download", "--only-binary=:all:", "-d", "W", "--disable-pip-version-check",
         "--no-input", "--progress-bar", "off", "numpy>=2.0"],
    ]


def test_download_commands_without_graphics_card_take_pypi_only():
    plan = setup.torch_plan([], None, torch_installed=False)
    cmds = setup.download_commands("py", "W", ["numpy>=2.0", "torch>=2.5"], plan)
    assert len(cmds) == 1 and "--index-url" not in cmds[0] and cmds[0][-2:] == ["numpy>=2.0", "torch>=2.5"]
    old = setup.torch_plan([card(cap=(6, 1))], None, torch_installed=False)
    only_torch = setup.download_commands("py", "W", ["torch>=2.5"], old)
    assert len(only_torch) == 1 and "https://download.pytorch.org/whl/cu126" in only_torch[0]


@pytest.mark.parametrize("names, expected", [
    (["torch-2.15.0+cu132-cp313-cp313-win_amd64.whl", "numpy-2.3.5-cp313-cp313-win_amd64.whl"], "2.15.0+cu132"),
    (["torch-2.14.1+cu126-cp313-cp313-win_amd64.whl"], "2.14.1+cu126"),
    (["torch-2.15.0-cp313-cp313-win_amd64.whl"], "2.15.0"),
    (["torchvision-0.20.0-cp313-none-any.whl", "numpy-2.3.5.whl"], None),
    ([], None),
])
def test_torch_version_from_the_downloaded_file(names, expected):
    assert setup.torch_version_of(names) == expected


def test_install_command_pins_the_exact_torch():
    cmd = setup.install_command("py", "W", ["numpy>=2.0", "torch>=2.5"], "2.15.0+cu132")
    assert cmd == ["py", "-m", "pip", "install", "--no-index", "--find-links", "W",
                   "--disable-pip-version-check", "--no-input", "numpy>=2.0", "torch==2.15.0+cu132"]
    assert setup.install_command("py", "W", ["numpy>=2.0"], None)[-1] == "numpy>=2.0"


class FakeProc:
    """Attrappe eines pip-Prozesses: gibt Zeilen aus und endet mit code."""

    def __init__(self, lines, code=0, hang=False):
        import io
        self.stdout = io.StringIO("".join(line + "\n" for line in lines))
        self.returncode = None if hang else code
        self._code = code
        self.killed = False
        self.hang = hang

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class FakePopen:
    def __init__(self, *procs):
        self.procs = list(procs)
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        return self.procs.pop(0)


def test_install_packages_two_phases_and_cleanup(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / "torch-2.15.0+cu132-cp313-cp313-win_amd64.whl").write_bytes(b"")
    popen = FakePopen(FakeProc(["Saved torch"]), FakeProc(["Saved numpy"]), FakeProc(["Successfully installed"]))
    lines = []
    plan = setup.torch_plan([card()], None, torch_installed=False)
    result = setup.install_packages("py", wheels, ["numpy>=2.0", "torch>=2.5"], plan, on_line=lines.append,
                                    cancel_check=lambda: False, popen=popen)
    assert result.ok and result.phase == setup.PHASE_INSTALL and result.torch_version == "2.15.0+cu132"
    assert [c[0][3] for c in popen.calls] == ["download", "download", "install"]
    assert popen.calls[2][0][-1] == "torch==2.15.0+cu132"
    assert all(c[1]["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0) for c in popen.calls)
    assert "Saved torch" in lines and not wheels.exists()  # wheels-Ordner nach Phase 2 geloescht


def test_install_packages_reports_the_phase(tmp_path):
    """Der Dialog sperrt das Schliessen ab Phase 2 — dafuer meldet
    install_packages den Wechsel (on_phase)."""
    popen = FakePopen(FakeProc(["Saved numpy"]), FakeProc(["Successfully installed"]))
    phases = []
    plan = setup.torch_plan([card()], device("cuda"), torch_installed=True)
    setup.install_packages("py", tmp_path / "wheels", ["numpy>=2.0"], plan, on_line=lambda line: None,
                           on_phase=phases.append, popen=popen)
    assert phases == [setup.PHASE_DOWNLOAD, setup.PHASE_INSTALL]


def test_a_failed_download_installs_nothing(tmp_path):
    wheels = tmp_path / "wheels"
    popen = FakePopen(FakeProc(["ERROR: No matching distribution found for torch"], code=1))
    plan = setup.torch_plan([card()], None, torch_installed=False)
    result = setup.install_packages("py", wheels, ["torch>=2.5"], plan, on_line=lambda line: None,
                                    cancel_check=lambda: False, popen=popen)
    assert not result.ok and result.phase == setup.PHASE_DOWNLOAD and result.returncode == 1
    assert result.tail[-1] == "ERROR: No matching distribution found for torch"
    assert len(popen.calls) == 1  # keine Installation nach einem gescheiterten Laden
    text = setup.install_failure_text(result)
    assert "keine Internetverbindung" in text and "Python-Version" in text and "Anleitung" in text


def test_a_failed_install_keeps_the_wheels_for_a_retry(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    popen = FakePopen(FakeProc(["ok"]), FakeProc(["ERROR: Permission denied"], code=1))
    result = setup.install_packages("py", wheels, ["numpy>=2.0"], setup.torch_plan([card()], device("cuda"),
                                                                                    torch_installed=True),
                                    on_line=lambda line: None, cancel_check=lambda: False, popen=popen)
    assert not result.ok and result.phase == setup.PHASE_INSTALL and wheels.exists()
    assert "erneut versuchen" in setup.install_failure_text(result)


def test_only_the_download_can_be_cancelled(tmp_path):
    wheels = tmp_path / "wheels"
    hanging = FakeProc(["Collecting torch"], hang=True)
    popen = FakePopen(hanging)
    result = setup.install_packages("py", wheels, ["numpy>=2.0"], setup.torch_plan([], None, torch_installed=True),
                                    on_line=lambda line: None, cancel_check=lambda: True, popen=popen)
    assert result.cancelled and not result.ok and hanging.killed and result.phase == setup.PHASE_DOWNLOAD
    assert len(popen.calls) == 1


def test_the_install_phase_ignores_cancel(tmp_path):
    """Phase 2 ist nicht abbrechbar (halb ersetzte Pakete in der geteilten
    Umgebung der App, M-09) — auch kein Zeitlimit-Toeten."""
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    install = FakeProc(["Installing"], code=0)
    popen = FakePopen(FakeProc(["ok"]), install)
    asked = []

    def cancel():
        asked.append(len(popen.calls))
        return len(popen.calls) >= 2  # erst waehrend Phase 2 "abbrechen"

    result = setup.install_packages("py", wheels, ["numpy>=2.0"], setup.torch_plan([], None, torch_installed=True),
                                    on_line=lambda line: None, cancel_check=cancel, popen=popen)
    assert result.ok and not install.killed


def test_install_never_uses_the_code_folder():
    """Nie "pip install ./autocue" (schriebe build/ und egg-info in den Code-Ordner)."""
    cmd = setup.install_command("py", "W", ["numpy>=2.0"], None)
    assert not any("autocue" in part for part in cmd)


# ---------------------------------------------------------------------------
# Library pruefen (Schritt 2)
# ---------------------------------------------------------------------------

def check_doc(**library):
    lib = {"root": "D:/Musik/Library", "exists": True, "protected": [], "suitable": True, "problem": None,
           "mp3": 5000, "grid": 4200, "cued": 900, "examples": 850, "tool_only": 12, "excluded": 30,
           "unreadable": 3, "cues": 5400, "cues_reachable": 5100,
           "cues_unreachable": {"off_bar": 250, "outside": 30, "duplicate_bar": 20}, "cues_per_track": 6.0,
           "named": {"last 32": 400, "last 24": 120, "last 16": 80},
           "cue_names_top": [["last 32", 400], ["drop", 180]], "other_audio": {"flac": 120, "m4a": 4},
           "folders": {"Techno": 600}}
    problems = library.pop("problems", [])
    lib.update(library)
    return {"reason": "ok", "library": lib, "minimum": {"examples": 7, "source": "x"},
            "environment": {"missing": library.pop("missing", [])},
            "ready": not problems, "problems": problems}


def test_library_lines_name_every_count():
    text = "\n".join(setup.library_lines(check_doc()))
    for part in ("5000 MP3s", "4200 von Serato analysiert", "900 mit Hot Cues", "850 Lernbeispiele",
                 "5100 Cues auf einem Taktanfang, 300 daneben", "»last 32« 400", "drop (180)",
                 "12 nur mit Cues von Auto-Cue", "30 in ausgeschlossenen Ordnern", "3 nicht lesbar",
                 "124 Dateien in anderen Formaten (flac 120, m4a 4) bleiben außen vor – Auto-Cue kann nur MP3"):
        assert part in text, part


def test_library_lines_skip_missing_optional_fields():
    doc = check_doc()
    for key in ("cues_unreachable", "named", "cue_names_top", "tool_only", "other_audio", "excluded",
                "unreadable", "cues", "cues_reachable"):
        doc["library"].pop(key)
    text = "\n".join(setup.library_lines(doc))
    assert "5000 MP3s" in text and "850 Lernbeispiele" in text
    assert "daneben" not in text and "last 32" not in text and "anderen Formaten" not in text


@pytest.mark.parametrize("problems, extra, needle", [
    (["zu_wenig_beispiele"], {"examples": 3}, "mindestens 7"),
    (["cues_nicht_auf_takt"], {"examples": 2}, "Deine Cues sitzen meist nicht auf einem Taktanfang"),
    (["fremd_beschrieben"], {"suitable": False, "problem": "x"},
     "Diese Library wird schon auf einem anderen Rechner von Auto-Cue beschrieben. Je Library darf das nur EIN "
     "Rechner."),
    (["library_ungeeignet"], {"suitable": False, "problem": "Die Library enthält den Zustandsordner."},
     "Die Library enthält den Zustandsordner. – anderen Ordner wählen"),
    (["library_fehlt"], {"exists": False}, "Diesen Ordner gibt es nicht"),
    (["nicht_unterstuetzt"], {}, "Windows"),
])
def test_library_problems_say_what_to_do(problems, extra, needle):
    doc = check_doc(problems=problems, **extra)
    verdict = setup.library_verdict(doc)
    assert not verdict.ready and any(needle in line for line in verdict.lines), verdict.lines


def test_too_few_examples_is_only_a_technical_floor():
    lines = setup.library_verdict(check_doc(problems=["zu_wenig_beispiele"], examples=3)).lines
    text = " ".join(lines)
    assert "technische Untergrenze" in text and "nicht gemessen" in text


def test_foreign_and_unsuitable_offer_another_folder():
    assert setup.library_verdict(check_doc(problems=["library_ungeeignet"], suitable=False,
                                           problem="p")).choose_other
    assert setup.library_verdict(check_doc(problems=["library_fehlt"], exists=False)).choose_other
    assert not setup.library_verdict(check_doc(problems=["fremd_beschrieben"], suitable=False,
                                               problem="p")).can_continue


def test_missing_packages_in_the_check():
    doc = check_doc(problems=["voraussetzung_fehlt"])
    doc["environment"]["missing"] = ["torch", "ffmpeg"]
    assert any("torch, ffmpeg" in line for line in setup.library_verdict(doc).lines)


def test_ready_library():
    verdict = setup.library_verdict(check_doc())
    assert verdict.ready and verdict.can_continue and verdict.examples == 850


def test_what_is_not_learned():
    text = setup.not_learned_text()
    for part in ("Farben", "Slot-Reihenfolge", "last 32/24/16", "Loops", "Flips", "anderes Werkzeug"):
        assert part in text


# ---------------------------------------------------------------------------
# Fortschritt und Geraet im Lauf (Schritt 3)
# ---------------------------------------------------------------------------

def running(**kw):
    out = {"state": "laeuft", "auto": False, "run": "20261204-101500", "device": None, "phase": "merkmale",
           "phase_n": 2, "phase_total": 5, "unit": "tracks", "done": 312, "total": 850, "detail": None,
           "started_at": "2026-12-04T10:15:00+01:00", "eta_s": None, "stop_requested": False}
    out.update(kw)
    return out


def test_device_note_while_building():
    assert setup.device_note(running(device="cpu", device_problem="keine_karte")) == (
        "ohne Grafikkarte – nicht empfohlen (keine nutzbare NVIDIA-Grafikkarte)")
    assert setup.device_note(running(device="cpu")) == "ohne Grafikkarte – nicht empfohlen"
    assert setup.device_note(running(device="cuda")) == ""
    assert setup.device_note(running(device=None)) == ""
    assert setup.device_note(running(device="cuda", device_problem="speicher_reicht_nicht",
                                     detail="crnn: Grafikspeicher voll")) == (
        "Der Grafikspeicher reichte nicht für alles – ein Teil läuft ohne Grafikkarte und dauert länger.")
    assert setup.device_note(running(device="cuda", device_problem="etwas_neues")) == "etwas_neues"


def test_progress_lines():
    now = datetime(2026, 12, 4, 11, 30, tzinfo=timezone(timedelta(hours=1)))
    lines = setup.progress_lines(running(device="cuda", eta_s=600, detail="Epoche 3 von 50"), now=now)
    text = "\n".join(lines)
    assert "Schritt 2 von 5: Merkmale berechnen (312/850)" in text
    assert "Epoche 3 von 50" in text
    assert "läuft seit 1 h 15 min" in text and "noch etwa 10 min" in text
    assert "mit Grafikkarte" in text
    cpu = "\n".join(setup.progress_lines(running(device="cpu", device_problem="kein_cuda_build"), now=now))
    assert "ohne Grafikkarte – nicht empfohlen" in cpu and "noch etwa" not in cpu
    stop = "\n".join(setup.progress_lines(running(stop_requested=True), now=now))
    assert "wird beendet …" in stop


# ---------------------------------------------------------------------------
# Ergebnis (Schritt 4)
# ---------------------------------------------------------------------------

def last(**kw):
    out = {"run": "20261201-200000", "result": "uebernommen", "reason": None, "activated": False,
           "version": "v-20261201-2214", "message": "Neues Modell aus 680 Tracks gebaut (noch nicht aktiv).",
           "examples": 850, "trained": 680, "held_out": 170, "skipped_files": 0, "device": "cuda",
           "device_problem": None, "active_before": None,
           "quality": {"precision": 0.62, "recall": 0.55, "f1": 0.58, "n_tracks": 170, "n_cues": 1020,
                       "proposed_per_track": 5.1, "cues_per_track": 6.0,
                       "baseline": {"precision": 0.41, "recall": 0.37, "f1": 0.39},
                       "delta_f1": {"value": 0.19, "ci_low": 0.05, "ci_high": 0.31}}}
    out.update(kw)
    return out


def test_result_lines_of_a_normal_build():
    text = "\n".join(setup.result_lines(last()))
    assert "gebaut aus 680 Tracks, geprüft an 170 zurückgehaltenen" in text
    assert "850" not in text  # nie examples als "gebaut aus"
    assert "Von 100 vorgeschlagenen Cues lagen 62 genau auf einem Takt, auf dem auch du einen gesetzt hast; " \
           "von 100 deiner Cues wurden 55 getroffen." in text
    assert "„Cues immer an den häufigsten Stellen“: 41 von 100 bzw. 37 von 100" in text
    assert "5,1 Cues je Track vor, du hast im Mittel 6,0 gesetzt" in text
    assert "Vorsprung vor der Vergleichsregel ist gesichert" in text
    assert "schwanken" in text and "170" in text
    assert setup.use_advised(last()) is True


def test_skipped_files_are_named_only_when_there_are_some():
    text = "\n".join(setup.result_lines(last(skipped_files=3)))
    assert ("3 Tracks konnten nicht gelesen werden oder hatten nach dem Einlesen keinen Cue auf einem Takt"
            in text)
    assert "konnten nicht gelesen" not in "\n".join(setup.result_lines(last()))


@pytest.mark.parametrize("delta, needle, advised", [
    ({"value": 0.0, "ci_low": -0.1, "ci_high": 0.1}, "nicht gesichert", True),
    ({"value": -0.2, "ci_low": -0.3, "ci_high": -0.1}, "schlechter als die Vergleichsregel", False),
])
def test_delta_sentence(delta, needle, advised):
    quality = dict(last()["quality"], delta_f1=delta)
    lines = setup.result_lines(last(quality=quality))
    assert any(needle in line for line in lines)
    assert setup.use_advised(last(quality=quality)) is advised


def test_quality_not_measured():
    assert any("Qualität konnte nicht gemessen werden" in line for line in setup.result_lines(last(quality=None)))
    broken = dict(last()["quality"], precision=None)
    assert any("Qualität konnte nicht gemessen werden" in line for line in setup.result_lines(last(quality=broken)))
    no_delta = dict(last()["quality"], delta_f1=None)
    text = "\n".join(setup.result_lines(last(quality=no_delta)))
    assert "Vorsprung" not in text and "Von 100 vorgeschlagenen" in text


def test_the_previous_model_is_only_a_rough_comparison():
    before = {"version": "werk-20261116", "quality": {"precision": 0.7, "recall": 0.6, "f1": 0.65, "n_tracks": 150}}
    text = "\n".join(setup.result_lines(last(active_before=before)))
    assert "werk-20261116" in text and "70 von 100" in text and "verschiedenen zurückgehaltenen Tracks" in text
    text = "\n".join(setup.result_lines(last(active_before={"version": "v-1", "quality": None})))
    assert "v-1" in text and "keine gespeicherten Zahlen" in text


def test_memory_fallback_in_the_result():
    text = "\n".join(setup.result_lines(last(device="cuda", device_problem="speicher_reicht_nicht",
                                             message="Für crnn reichte der Grafikspeicher nicht.")))
    # Stufe fein F4: im Ergebnis ein eigener Satz in der Vergangenheit, die rohe last.message nicht
    assert "Der Grafikspeicher reichte nicht für alles – ein Teil wurde ohne Grafikkarte gerechnet." in text
    assert "Für crnn reichte der Grafikspeicher nicht." not in text


@pytest.mark.parametrize("result, reason, needle", [
    ("abgebrochen", None, "abgebrochen"),
    ("abgelehnt", None, "zu ungenau"),
    ("fehler", "zu_wenig_beispiele", "zu wenige"),
    ("fehler", "unterbrochen", "unterbrochen"),
    ("fehler", "voraussetzung_fehlt", "Voraussetzungen"),
    ("fehler", "intern", "fehlgeschlagen"),
])
def test_failed_results_explain_and_switch_nothing(result, reason, needle):
    lines = setup.result_lines(last(result=result, reason=reason, version=None, quality=None))
    assert any(needle in line for line in lines), lines
    assert setup.use_advised(last(result=result)) is False


def test_next_steps_after_use():
    text = setup.next_steps_text(previous="werk-20261116")
    for part in ("Export", "Serato analysiert", "Serato schließen", "„Cues setzen“", "werk-20261116"):
        assert part in text
    assert "vorherigen" not in setup.next_steps_text(previous=None)

# ---------------------------------------------------------------------------
# Nachtraege zum Einrichtungsdialog (04.12.2026)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("variant, expected", [
    (setup.VARIANT_NEW, "2.15.0+cu132"),
    (setup.VARIANT_OLD, "2.14.1+cu126"),
    (setup.VARIANT_CPU, "2.15.0"),
])
def test_torch_version_follows_the_variant_of_the_plan(variant, expected):
    """Anlass — der wheels-Ordner bleibt nach
    einem abgebrochenen oder gescheiterten Laden liegen (Phase 2 soll ihn fuer
    einen neuen Versuch behalten). Ursache — torch_version_of nahm die ERSTE
    torch-Datei, die os.listdir fand; lag dort noch eine andere Variante,
    pinnte Phase 2 die falsche (z. B. CPU-torch 2.15.0 statt 2.15.0+cu132 —
    das gaelte bei einem installierten CPU-torch als erfuellt). Absicht: die
    Version wird zur Variante des Plans gewaehlt (lokaler Teil +cuXXX bzw.
    keiner)."""
    names = ["torch-2.15.0-cp313-cp313-win_amd64.whl", "torch-2.14.1+cu126-cp313-cp313-win_amd64.whl",
             "torch-2.15.0+cu132-cp313-cp313-win_amd64.whl", "numpy-2.3.5-cp313-cp313-win_amd64.whl"]
    for order in (names, list(reversed(names))):
        assert setup.torch_version_of(order, variant) == expected


def test_torch_version_takes_the_newest_file_of_the_variant():
    names = ["torch-2.9.0+cu132-cp313-cp313-win_amd64.whl", "torch-2.15.0+cu132-cp313-cp313-win_amd64.whl",
             "torch-2.10.1+cu132-cp313-cp313-win_amd64.whl"]
    assert setup.torch_version_of(names, setup.VARIANT_NEW) == "2.15.0+cu132"
    assert setup.torch_version_of(names, setup.VARIANT_OLD) is None


def test_install_packages_pins_the_variant_even_with_a_stale_file(tmp_path):
    """Ein liegengebliebenes CPU-torch im wheels-Ordner darf Phase 2 der
    Variante mit Grafikkarten-Unterstuetzung nicht umlenken."""
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    (wheels / "torch-2.15.0-cp313-cp313-win_amd64.whl").write_bytes(b"")
    (wheels / "torch-2.15.0+cu132-cp313-cp313-win_amd64.whl").write_bytes(b"")
    popen = FakePopen(FakeProc(["Saved torch"]), FakeProc(["Successfully installed"]))
    plan = setup.torch_plan([card()], device("cpu", "kein_cuda_build", None), torch_installed=True)
    result = setup.install_packages("py", wheels, ["torch>=2.5"], plan, on_line=lambda line: None,
                                    cancel_check=lambda: False, popen=popen)
    assert result.ok and popen.calls[-1][0][-1] == "torch==2.15.0+cu132"


def test_quality_without_a_comparison_rule_says_so():
    """Anlass — ist last.quality.baseline
    null, entfiel die Vergleichszeile kommentarlos. Ursache — _quality_lines
    hatte keinen Zweig fuer eine fehlende Vergleichsregel. Absicht (Regel:
    "ein Wert darin null -> konnte nicht gemessen werden"): eine eigene Zeile."""
    needle = "Vergleich mit der einfachen Regel konnte nicht gemessen werden."
    for base in (None, {"precision": None, "recall": 0.3, "f1": None}):
        quality = dict(last()["quality"], baseline=base, delta_f1=None)
        lines = setup.result_lines(last(quality=quality))
        assert needle in lines and any("Von 100 vorgeschlagenen" in line for line in lines)
    assert needle not in setup.result_lines(last())


def test_device_row_with_too_old_python():
    """Bei zu altem Python stand unter Geraet
    "wird nach der Installation geprueft", obwohl der Dialog dann gar keine
    Installation anbietet. Absicht: ein eigener Text."""
    old = setup.Environment(python=(3, 12, 4), missing=setup.package_names(), ffmpeg=True)
    assert setup.device_text(old, None, checked=False) == "nicht prüfbar – Auto-Cue braucht Python 3.13 oder neuer"


@pytest.mark.parametrize("reason, doc, needle", [
    ("sperre_belegt", {}, "später erneut versuchen"),
    ("ledger_fehler", {"state_dir": "C:/Users/x/AppData/Local/autocue"},
     "Zustandsordner C:/Users/x/AppData/Local/autocue"),
    ("ledger_fehler", {}, "Zustandsordner nicht lesen oder beschreiben"),  # Stufe fein F6.2
    ("nicht_unterstuetzt", {}, "nur unter Windows"),
    ("laeuft_schon", {}, "läuft schon ein Bau"),
    ("library_fehlt", {}, "anderen Ordner wählen"),
    ("fremd_beschrieben", {}, "nur EIN Rechner"),
    ("voraussetzung_fehlt", {"missing": ["scipy", "ffmpeg"]}, "Es fehlen noch: scipy, ffmpeg"),
])
def test_refusals_in_plain_words(reason, doc, needle):
    """Anlass — eine Ablehnung von autocue
    stand als interner Grundname da ("autocue hat abgelehnt: sperre_belegt").
    Absicht: Klartext mit Rat fuer die Gruende aus Vertrag 2; unbekannte
    Gruende liefern "" (der Dialog zeigt dann weiter den Grund roh)."""
    text = setup.refusal_text(reason, doc)
    assert needle in text and reason not in text
    assert setup.refusal_text("etwas_neues", {}) == ""

def test_library_lines_use_the_singular_for_one():
    """Anlass: "1 Dateien in anderen Formaten",
    "1 MP3s", englisch "1 files" und "0 off it". Absicht: Einzahl und Mehrzahl
    getrennt; englisch "off the beat"."""
    doc = check_doc(mp3=1, grid=1, cued=1, examples=1, cues_reachable=1, cues_unreachable={"off_bar": 0},
                    other_audio={"flac": 1})
    text = "\n".join(setup.library_lines(doc))
    for part in ("1 MP3\n", "davon 1 Lernbeispiel (", "1 Cue auf einem Taktanfang, 0 daneben",
                 "1 Datei in einem anderen Format (flac 1) bleibt außen vor – Auto-Cue kann nur MP3"):
        assert part in text + "\n", part
    i18n._current_language = "en"
    text = "\n".join(setup.library_lines(doc))
    for part in ("1 MP3\n", "1 of them a learning example (", "1 cue on a bar start, 0 off the beat",
                 "1 file in another format (flac 1) is left out"):
        assert part in text + "\n", part
    many = "\n".join(setup.library_lines(check_doc()))
    assert "300 off the beat" in many and "124 files in other formats" in many
