"""Which device a training run would use NOW: autocue geraet and lernen --neu ask the same function.

    from autocue import device
    found = device.probe()   # {"device", "problem", "detail", "torch", "cuda_build", "gpu"}

Binding: docs/contract_autocue_ma_einrichtung.md 3.4. The order of the checks: torch importable
(else device None, problem "torch_fehlt") -> a CUDA build (torch.version.cuda; else "cpu",
"kein_cuda_build") -> torch.cuda.is_available() (else "keine_karte") -> a tiny computation on
the first card: a small matrix product, read back. When any step of it fails (also reading the
card's data for "gpu"): "karte_voll" if the error says the card's memory ran out - recognised by
card_out_of_memory, the function the CPU fallback of the training asks: the card works, but
another program (a game) holds its memory right now -, else "karte_nicht_nutzbar" (e.g. a card
too old for the installed torch variant, or a wrong result). Only then "cuda" with problem None.
"gpu" (name, memory in bytes, capability "major.minor" of the first card) is filled as soon as
is_available() holds and reading it succeeded. detail is the one-line message of torch behind a
problem (at most DETAIL_MAX characters).

probe() never raises. It imports torch, so commands that must stay quick (status, lernstand,
einrichten --pruefen) never call it.
"""

from typing import Any

DETAIL_MAX = 300
TORCH_MISSING, NO_CUDA_BUILD, NO_CARD, CARD_UNUSABLE = "torch_fehlt", "kein_cuda_build", "keine_karte", "karte_nicht_nutzbar"
FORCED = "erzwungen"  # lernen --cpu (not a result of probe)
CARD_FULL = "karte_voll"  # the probe computation found the card's memory full (device "cpu")
OUT_OF_MEMORY = "speicher_reicht_nicht"  # a component fell back to the CPU during the run (not of probe)
PROBE_SIZE = 8

# How torch reports that the card ran out of memory, besides torch.cuda.OutOfMemoryError (the
# caching allocator): a failed CUDA call says "CUDA error: out of memory" (C10_CUDA_CHECK,
# torch/include/c10/cuda/CUDAException.h:40), cuDNN / cuBLAS / cuFFT / cuSPARSE name their status
# "..._ALLOC_FAILED" (torch/include/ATen/cuda/Exceptions.h:43-76).
_CARD_OUT_OF_MEMORY = ("out of memory", "ALLOC_FAILED")


def card_out_of_memory(exc: RuntimeError) -> bool:
    """True when exc says the card ran out of memory (the CPU fallback of crnn and structnet asks this)."""
    import torch

    return isinstance(exc, torch.cuda.OutOfMemoryError) or any(text in str(exc) for text in _CARD_OUT_OF_MEMORY)


def one_line(exc: BaseException | str) -> str:
    """The first non-empty line of a message, at most DETAIL_MAX characters."""
    text = exc if isinstance(exc, str) else f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    return line if len(line) <= DETAIL_MAX else line[: DETAIL_MAX - 1] + "…"


def probe() -> dict[str, Any]:
    """{"device": "cuda"|"cpu"|None, "problem", "detail", "torch", "cuda_build", "gpu"} (see module docstring)."""
    found: dict[str, Any] = {"device": None, "problem": TORCH_MISSING, "detail": None, "torch": None,
                             "cuda_build": None, "gpu": None}
    try:
        import torch
    except Exception as exc:  # ImportError, or a broken installation (e.g. OSError of a DLL)
        found["detail"] = one_line(exc)
        return found
    found.update(device="cpu", problem=None)
    try:
        found["torch"] = str(getattr(torch, "__version__", "")) or None
        build = getattr(getattr(torch, "version", None), "cuda", None)
        found["cuda_build"] = None if build is None else str(build)
        if build is None:
            found["problem"] = NO_CUDA_BUILD
            return found
        if not torch.cuda.is_available():
            found["problem"] = NO_CARD
            return found
    except Exception as exc:
        found.update(problem=NO_CARD if found["cuda_build"] else NO_CUDA_BUILD, detail=one_line(exc))
        return found
    try:
        found["gpu"] = _gpu(torch)
        a = torch.ones((PROBE_SIZE, PROBE_SIZE), device="cuda:0")
        value = float((a @ a).sum().item())
        if value != float(PROBE_SIZE ** 3):
            raise RuntimeError(f"Proberechnung auf der Grafikkarte ergab {value} statt {PROBE_SIZE ** 3}")
    except Exception as exc:
        found.update(problem=CARD_FULL if _card_full(exc) else CARD_UNUSABLE, detail=one_line(exc))
        return found
    found["device"] = "cuda"
    return found


def _card_full(exc: Exception) -> bool:
    """card_out_of_memory for an error of the probe; False when it cannot tell (probe() never raises).

    Only a RuntimeError counts, as for the training's fallback (crnn and structnet catch
    RuntimeError; every error torch raises for the card is one).
    """
    try:
        return isinstance(exc, RuntimeError) and card_out_of_memory(exc)
    except Exception:  # a torch without cuda.OutOfMemoryError: a broken installation
        return False


def _gpu(torch: Any) -> dict[str, Any]:
    properties = torch.cuda.get_device_properties(0)
    major, minor = torch.cuda.get_device_capability(0)
    return {"name": str(torch.cuda.get_device_name(0)), "memory_bytes": int(properties.total_memory),
            "capability": f"{int(major)}.{int(minor)}"}
