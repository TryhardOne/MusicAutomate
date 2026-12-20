"""Welches Geraet ein Bau JETZT nutzen wuerde (nachgebaut nach autocue/device.py, nicht importiert).

probe() -> {"device": "cuda"|"cpu"|None, "problem", "detail", "torch", "cuda_build", "gpu"}: die Felder,
die core.autocue_setup.device_info liest. Reihenfolge: torch importierbar (sonst "torch_fehlt") ->
CUDA-Build (sonst "kein_cuda_build") -> Karte da (sonst "keine_karte") -> kleine Proberechnung auf
der Karte ("karte_voll", wenn ihr Speicher gerade belegt ist, sonst "karte_nicht_nutzbar").
probe() wirft nie.
"""

from __future__ import annotations

from typing import Any

DETAIL_MAX = 300
TORCH_MISSING, NO_CUDA_BUILD, NO_CARD = "torch_fehlt", "kein_cuda_build", "keine_karte"
CARD_UNUSABLE, CARD_FULL = "karte_nicht_nutzbar", "karte_voll"
PROBE_SIZE = 8
PROBE_WRONG = "Proberechnung auf der Grafikkarte ergab ein falsches Ergebnis"  # EN in core/i18n.py
# So meldet torch vollen Grafikspeicher ausserhalb von OutOfMemoryError (CUDA-Aufrufe, cuDNN/cuBLAS).
_OUT_OF_MEMORY_TEXTS = ("out of memory", "ALLOC_FAILED")


def card_out_of_memory(exc: BaseException) -> bool:
    if not isinstance(exc, RuntimeError):
        return False
    try:
        import torch

        if isinstance(exc, torch.cuda.OutOfMemoryError):
            return True
    except Exception:  # noqa: BLE001 - kaputtes torch: nur der Text zaehlt
        pass
    return any(text in str(exc) for text in _OUT_OF_MEMORY_TEXTS)


def one_line(exc: BaseException | str) -> str:
    text = exc if isinstance(exc, str) else (f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    return line if len(line) <= DETAIL_MAX else line[: DETAIL_MAX - 1] + "…"


def probe() -> dict[str, Any]:
    found: dict[str, Any] = {"device": None, "problem": TORCH_MISSING, "detail": None, "torch": None,
                             "cuda_build": None, "gpu": None}
    try:
        import torch
    except Exception as exc:  # ImportError oder kaputte DLL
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
    except Exception as exc:  # noqa: BLE001
        found.update(problem=NO_CARD if found["cuda_build"] else NO_CUDA_BUILD, detail=one_line(exc))
        return found
    try:
        props = torch.cuda.get_device_properties(0)
        major, minor = torch.cuda.get_device_capability(0)
        found["gpu"] = {"name": str(torch.cuda.get_device_name(0)), "memory_bytes": int(props.total_memory),
                        "capability": f"{int(major)}.{int(minor)}"}
        a = torch.ones((PROBE_SIZE, PROBE_SIZE), device="cuda:0")
        value = float((a @ a).sum().item())
        if value != float(PROBE_SIZE ** 3):
            raise RuntimeError(PROBE_WRONG)
    except Exception as exc:  # noqa: BLE001
        found.update(problem=CARD_FULL if card_out_of_memory(exc) else CARD_UNUSABLE, detail=one_line(exc))
        return found
    found["device"] = "cuda"
    return found
