"""autocue.device and the command "geraet" (contract Einrichtung 3.4).

Every problem case runs against a fake torch module (sys.modules); the real torch of the
test machine is the CPU variant, so the real probe answers "cpu" / "kein_cuda_build".
"""

import json
import os
import subprocess
import sys
import time
import types
from collections.abc import Callable

import pytest

from autocue import cli, device, paths


class _Props:
    total_memory = 17179869184


class _OutOfMemoryError(RuntimeError):
    """torch.cuda.OutOfMemoryError of the fake (a RuntimeError, as in torch)."""


def fake_torch(*, cuda_build: str | None = "12.8", available: bool = True, matmul_error: Exception | None = None,
               wrong_result: bool = False, version: str = "2.11.0+cu128",
               fail_at: dict[str, BaseException] | None = None) -> types.ModuleType:
    """A torch module with just what device.probe touches.

    fail_at: the step of the probe (one of PROBE_STEPS) that raises the given error.
    """
    torch = types.ModuleType("torch")
    torch.__version__ = version
    torch.version = types.SimpleNamespace(cuda=cuda_build)
    calls: list[str] = []
    fail_at = fail_at or {}

    def step(name: str) -> None:
        if name in fail_at:
            raise fail_at[name]

    class _Tensor:
        def __init__(self, value: float) -> None:
            self.value = value

        def __matmul__(self, other: "_Tensor") -> "_Tensor":
            if matmul_error is not None:
                raise matmul_error
            step("matmul")
            return _Tensor(self.value * other.value * device.PROBE_SIZE)

        def sum(self) -> "_Tensor":
            step("sum")
            return _Tensor(self.value * device.PROBE_SIZE ** 2 + (1.0 if wrong_result else 0.0))

        def item(self) -> float:
            step("item")
            return self.value

    def ones(shape, device: str = "cpu") -> _Tensor:
        calls.append(device)
        step("ones")
        return _Tensor(1.0)

    def answer(name: str, value: object) -> Callable[[int], object]:
        def call(index: int) -> object:
            step(name)
            return value
        return call

    torch.ones = ones
    torch.cuda = types.SimpleNamespace(
        is_available=lambda: available,
        get_device_name=answer("get_device_name", "NVIDIA Testkarte 16 GB"),
        get_device_properties=answer("get_device_properties", _Props()),
        get_device_capability=answer("get_device_capability", (12, 0)),
        OutOfMemoryError=_OutOfMemoryError,
    )
    torch.calls = calls
    return torch


def test_a_working_card_gives_cuda_and_its_data(monkeypatch):
    torch = fake_torch()
    monkeypatch.setitem(sys.modules, "torch", torch)
    assert device.probe() == {
        "device": "cuda", "problem": None, "detail": None, "torch": "2.11.0+cu128", "cuda_build": "12.8",
        "gpu": {"name": "NVIDIA Testkarte 16 GB", "memory_bytes": 17179869184, "capability": "12.0"},
    }
    assert torch.calls == ["cuda:0"]  # the probe computed on the first card


def test_without_torch_the_device_is_unknown(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", None)  # import torch raises ImportError
    found = device.probe()
    assert found["device"] is None and found["problem"] == "torch_fehlt"
    assert found["torch"] is None and found["cuda_build"] is None and found["gpu"] is None
    assert found["detail"] and "\n" not in found["detail"]


def test_the_cpu_variant_of_torch_has_no_cuda_build(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(cuda_build=None, version="2.11.0+cpu"))
    assert device.probe() == {"device": "cpu", "problem": "kein_cuda_build", "detail": None, "torch": "2.11.0+cpu",
                              "cuda_build": None, "gpu": None}


def test_a_cuda_build_without_a_card_has_no_card(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(available=False))
    found = device.probe()
    assert (found["device"], found["problem"], found["gpu"], found["cuda_build"]) == ("cpu", "keine_karte", None, "12.8")


def test_a_card_the_variant_cannot_use_fails_the_probe_computation(monkeypatch):
    message = "CUDA error: no kernel image is available for execution on the device\nmore lines\n" + "x" * 500
    monkeypatch.setitem(sys.modules, "torch", fake_torch(matmul_error=RuntimeError(message)))
    found = device.probe()
    assert found["device"] == "cpu" and found["problem"] == "karte_nicht_nutzbar"
    assert found["gpu"]["name"] == "NVIDIA Testkarte 16 GB"  # is_available() held: the card is named
    assert found["detail"].startswith("RuntimeError: CUDA error: no kernel image")
    assert "\n" not in found["detail"] and len(found["detail"]) <= device.DETAIL_MAX


def test_a_wrong_result_of_the_probe_computation_makes_the_card_unusable(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(wrong_result=True))
    found = device.probe()
    assert found["device"] == "cpu" and found["problem"] == "karte_nicht_nutzbar" and "Proberechnung" in found["detail"]


# ---------------------------------------------------------------- a full card (paket A9 F1)

# The steps of the last try block of probe(), in their order: _gpu (three queries), then the computation.
PROBE_STEPS = ("get_device_properties", "get_device_capability", "get_device_name", "ones", "matmul", "sum", "item")
GPU_STEPS = PROBE_STEPS[:3]
# Every form device.card_out_of_memory knows (the forms of tests/test_fitcontrol_models.py CARD_OUT_OF_MEMORY).
CARD_FULL = [
    _OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 MiB. GPU 0 has a total capacity of 31.84 GiB\nmore"),
    RuntimeError("CUDA error: out of memory\nCUDA kernel errors might be asynchronously reported"),
    RuntimeError("cuDNN error: CUDNN_STATUS_ALLOC_FAILED"),
    RuntimeError("CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling `cublasCreate(handle)`"),
]
# Errors that are not a full card (the forms of tests/test_fitcontrol_models.py OTHER_ERRORS, and the CPU build's).
NOT_FULL = [
    RuntimeError("CUDA error: no kernel image is available for execution on the device"),
    RuntimeError("CUDA error: an illegal memory access was encountered"),
    RuntimeError("cuDNN error: CUDNN_STATUS_NOT_SUPPORTED. This error may appear if you passed in a non-contiguous input."),
    ValueError("out of memory"),  # not a torch error, whatever it says (as card_out_of_memory's callers see it)
    AssertionError("Torch not compiled with CUDA enabled"),
]


def _ids(exc: BaseException) -> str:
    return f"{type(exc).__name__}:{str(exc)[:30]}"


@pytest.mark.parametrize("place", PROBE_STEPS)
@pytest.mark.parametrize("error", CARD_FULL, ids=_ids)
def test_a_full_card_is_its_own_problem_at_every_step_of_the_probe(monkeypatch, error, place):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(fail_at={place: error}))
    assert device.card_out_of_memory(error)  # the very function of the training's fallback says so
    found = device.probe()
    assert (found["device"], found["problem"]) == ("cpu", "karte_voll") == ("cpu", device.CARD_FULL)
    assert found["detail"] == device.one_line(error) and "\n" not in found["detail"]
    assert (found["gpu"] is None) == (place in GPU_STEPS)  # the card is named once _gpu got through
    assert (found["torch"], found["cuda_build"]) == ("2.11.0+cu128", "12.8")


def _gpu_rule_of_the_contract() -> str:
    """The bullet of contract Einrichtung 3.4 that says when "gpu" is null."""
    text = (paths.PROJECT_ROOT / "docs" / "contract_autocue_ma_einrichtung.md").read_text(encoding="utf-8")
    start = text.index("- `torch`: Versionstext oder `null`")
    return text[start:text.index("\n- ", start + 1)]


@pytest.mark.parametrize("error", [CARD_FULL[1], NOT_FULL[0]], ids=_ids)
def test_the_documents_say_that_gpu_is_null_when_reading_the_card_fails(monkeypatch, error):
    """gpu is null at karte_voll / karte_nicht_nutzbar when _gpu itself fails."""
    from autocue.commands import geraet

    monkeypatch.setitem(sys.modules, "torch", fake_torch(fail_at={GPU_STEPS[0]: error}))
    found = device.probe()
    assert found["device"] == "cpu" and found["gpu"] is None  # is_available() held all the same
    rule = _gpu_rule_of_the_contract()
    assert f"`{found['problem']}`" in rule, rule  # the contract names this case of gpu null
    docstring = " ".join(geraet.__doc__.split())
    gpu_part = docstring[docstring.index('"gpu" ({"name"'):]
    assert found["problem"] in gpu_part, gpu_part  # and so does the command's docstring


@pytest.mark.parametrize("place", PROBE_STEPS)
@pytest.mark.parametrize("error", NOT_FULL, ids=_ids)
def test_any_other_error_of_the_probe_keeps_the_card_unusable(monkeypatch, error, place):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(fail_at={place: error}))
    found = device.probe()
    assert (found["device"], found["problem"]) == ("cpu", "karte_nicht_nutzbar")
    assert found["detail"] == device.one_line(error)


def test_the_new_value_is_none_of_the_others():
    values = (device.TORCH_MISSING, device.NO_CUDA_BUILD, device.NO_CARD, device.CARD_UNUSABLE, device.CARD_FULL,
              device.FORCED, device.OUT_OF_MEMORY)
    assert device.CARD_FULL == "karte_voll" and len(set(values)) == len(values)


def test_a_torch_without_out_of_memory_error_still_never_raises(monkeypatch):
    """probe() never raises: a broken torch whose recognition fails counts as an unusable card."""
    torch = fake_torch(fail_at={"matmul": RuntimeError("CUDA error: out of memory")})
    del torch.cuda.OutOfMemoryError
    monkeypatch.setitem(sys.modules, "torch", torch)
    found = device.probe()
    assert (found["device"], found["problem"]) == ("cpu", "karte_nicht_nutzbar")


GERAET_FULL = ("Ein Lernlauf würde OHNE Grafikkarte rechnen – nicht empfohlen: der Grafikspeicher ist gerade voll – "
               "ein anderes Programm belegt ihn (RuntimeError: CUDA error: out of memory).")


def test_geraet_names_a_full_card_with_its_own_text(monkeypatch, capsys, state_dir):
    error = RuntimeError("CUDA error: out of memory\nCUDA kernel errors might be asynchronously reported")
    monkeypatch.setitem(sys.modules, "torch", fake_torch(fail_at={"ones": error}))
    assert cli.main(["geraet"], serato_check=lambda: []) == 0
    assert capsys.readouterr().out.splitlines()[-1] == GERAET_FULL

    code = cli.main(["geraet", "--json"], serato_check=lambda: [])
    document = json.loads(capsys.readouterr().out)
    assert code == 0 and (document["reason"], document["exit"]) == ("ok", 0)  # as for every other reason
    assert (document["device"], document["problem"], document["detail"]) == (
        "cpu", "karte_voll", "RuntimeError: CUDA error: out of memory")
    assert document["gpu"]["name"] == "NVIDIA Testkarte 16 GB"
    assert not state_dir.exists() or not any(state_dir.rglob("*"))  # wrote nothing, held no lock


def test_geraet_keeps_the_text_of_an_unusable_card(monkeypatch, capsys, state_dir):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(fail_at={"matmul": RuntimeError("CUDA error: no kernel image")}))
    assert cli.main(["geraet"], serato_check=lambda: []) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "Ein Lernlauf würde OHNE Grafikkarte rechnen – nicht empfohlen: die Grafikkarte lässt sich mit dieser "
        "torch-Variante nicht nutzen (RuntimeError: CUDA error: no kernel image).")


def test_every_problem_of_probe_has_a_text_in_geraet():
    from autocue.commands import geraet

    assert set(geraet.TEXT) == {device.TORCH_MISSING, device.NO_CUDA_BUILD, device.NO_CARD, device.CARD_UNUSABLE,
                                device.CARD_FULL}


def test_a_detail_is_cut_to_one_line_of_at_most_300_characters():
    assert device.one_line(ValueError("a\nb")) == "ValueError: a"
    assert len(device.one_line("y" * 1000)) == device.DETAIL_MAX


def test_the_real_torch_of_the_test_machine_is_the_cpu_variant():
    """Measured on a test machine (no NVIDIA card, torch CPU build); on another computer this test says so."""
    found = device.probe()
    if found["cuda_build"] is not None:
        pytest.skip(f"torch mit CUDA-Unterstützung ({found['cuda_build']}): nicht der Testrechner")
    assert found["device"] == "cpu" and found["problem"] == "kein_cuda_build" and found["gpu"] is None
    assert found["torch"]


def test_geraet_gives_the_probe_in_the_envelope(monkeypatch, capsys, state_dir):
    monkeypatch.setitem(sys.modules, "torch", fake_torch(available=False))
    code = cli.main(["geraet", "--json"], serato_check=lambda: [])
    document = json.loads(capsys.readouterr().out)
    assert code == 0 and document["reason"] == "ok" and document["exit"] == 0
    assert document["format"] == "autocue-geraet/1" and "geraet/1" in document["features"]
    assert document["host"] == "STUDIOPC" and document["state_dir"] == str(state_dir)
    assert {"model", "serato", "setup"} <= document.keys()
    assert (document["device"], document["problem"], document["torch"]) == ("cpu", "keine_karte", "2.11.0+cu128")
    assert not state_dir.exists() or not any(state_dir.rglob("*"))  # wrote nothing, held no lock


def test_geraet_as_a_process_with_the_real_torch(tmp_path):
    env = {**os.environ, paths.STATE_ENV: str(tmp_path / "state"), "PYTHONPATH": str(paths.PROJECT_ROOT)}
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-P", "-B", "-m", "autocue", "geraet", "--json"], cwd=paths.PROJECT_ROOT,
                          env=env, capture_output=True, text=True, timeout=180)
    document = json.loads(done.stdout)
    assert done.returncode == 0 and document["format"] == "autocue-geraet/1", done.stderr
    assert document["device"] in ("cpu", "cuda") and document["torch"]
    assert not (tmp_path / "state").exists() or not any((tmp_path / "state").rglob("*"))
    print(f"geraet als Prozess: {time.monotonic() - started:.2f} s")


@pytest.mark.parametrize("argv", [["lernstand", "--json"], ["status", "--json"],
                                  ["einrichten", "--pruefen", "--library", "{tmp}", "--json"]])
def test_the_quick_commands_never_import_torch(tmp_path, argv):
    """lernstand, status and einrichten --pruefen answer within the bridge's limits also after a reboot: no torch."""
    argv = [part.replace("{tmp}", str(tmp_path)) for part in argv]
    code = ("import sys\nfrom autocue import cli\ncode = cli.main(sys.argv[1:], serato_check=list)\n"
            "print('TORCH' if 'torch' in sys.modules else 'OHNE', code, file=sys.stderr)")
    env = {**os.environ, paths.STATE_ENV: str(tmp_path / "state")}
    done = subprocess.run([sys.executable, "-B", "-c", code, *argv], cwd=paths.PROJECT_ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.stderr.strip().splitlines()[-1] == "OHNE 0", done.stderr
