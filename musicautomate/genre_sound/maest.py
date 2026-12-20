"""Grundmodell MAEST: Download mit Pruefsumme, Laden ohne fremden Code, Merkmale aus zwei Ebenen.

Geladen werden nur config.json und model.safetensors der festen Revision; das Modell baut die in
transformers enthaltene AST-Architektur (trust_remote_code bleibt aus). Die Mel-Rechnung ist eigener
Code (mel.py).
"""

from __future__ import annotations

import errno
import hashlib
import http.client
import logging
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from musicautomate.genre_sound import LAYERS, MODEL_FILES, MODEL_REPO, MODEL_REVISION, ModelFile

BASE_URL = f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REVISION}/"
CHUNK = 1 << 20
TIMEOUT_S = 60
USER_AGENT = "MusicAutomate-genre-sound"
# feste Saetze fuer status.json "message" (EN in core/i18n.py); Einzelheiten stehen im build.log
MSG_NET = "Keine Verbindung zum Download des Grundmodells"
MSG_CHECKSUM = "Prüfsumme des Grundmodells passt nicht"
MSG_DISK = "Kein Speicherplatz für das Grundmodell"
_LOG = logging.getLogger("musicautomate.genre_sound.maest")


class DownloadError(Exception):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason  # "netz" | "pruefsumme" | "kein_speicherplatz"


class DownloadStopped(Exception):
    """Stopp-Datei waehrend des Downloads."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def files_present(folder: Path, files: Iterable[ModelFile] = MODEL_FILES) -> bool:
    """Alle Dateien da und gross genug (schnelle Pruefung fuer serve; die Pruefsumme prueft der Bau)."""
    try:
        return all((Path(folder) / f.name).stat().st_size == f.size for f in files)
    except OSError:
        return False


def download(folder: str | os.PathLike, *, base_url: str = BASE_URL, files: Sequence[ModelFile] = MODEL_FILES,
             should_stop: Callable[[], bool] | None = None,
             on_progress: Callable[[int, int], Any] | None = None,
             urlopen: Callable[..., Any] | None = None) -> None:
    """Fehlende oder falsche Dateien laden; vorhandene mit passender Pruefsumme bleiben.

    Geschrieben wird in <name>.part, umbenannt erst nach passender Groesse und Pruefsumme: eine
    falsche oder halbe Datei bleibt nie liegen.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    opener = urlopen or urllib.request.urlopen
    total = sum(f.size for f in files)
    done = 0
    for spec in files:
        target = folder / spec.name
        if target.is_file() and target.stat().st_size == spec.size and _sha256(target) == spec.sha256:
            done += spec.size
            if on_progress:
                on_progress(done, total)
            continue
        part = folder / (spec.name + ".part")
        try:
            done = _fetch(base_url + spec.name, part, spec, opener, done, total, should_stop, on_progress)
            os.replace(part, target)
        finally:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass


def _fetch(url: str, part: Path, spec: ModelFile, opener: Callable[..., Any], done: int, total: int,
           should_stop: Callable[[], bool] | None, on_progress: Callable[[int, int], Any] | None) -> int:
    h = hashlib.sha256()
    got = 0
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with opener(request, timeout=TIMEOUT_S) as response, open(part, "wb") as out:
            while True:
                if should_stop and should_stop():
                    raise DownloadStopped()
                block = response.read(CHUNK)
                if not block:
                    break
                out.write(block)
                h.update(block)
                got += len(block)
                if got > spec.size:
                    break
                if on_progress:
                    on_progress(done + got, total)
    except DownloadStopped:
        raise
    except (OSError, http.client.HTTPException) as exc:  # URLError, HTTPError, Zeitlimit, Platte voll, IncompleteRead
        if getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) == 112:
            _LOG.warning(f"Download {spec.name}: {type(exc).__name__}")
            raise DownloadError("kein_speicherplatz", MSG_DISK) from None
        _LOG.warning(f"Download {spec.name}: {_reason(exc)}")
        raise DownloadError("netz", MSG_NET) from None
    if got < spec.size:  # Verbindung vorzeitig zu: http.client meldet das bei Content-Length nur als leeren Block
        _LOG.warning(f"Download {spec.name}: abgebrochen nach {got} von {spec.size} Byte")
        raise DownloadError("netz", MSG_NET)
    if got != spec.size or h.hexdigest() != spec.sha256:
        _LOG.warning(f"Download {spec.name}: {got} Byte, Prüfsumme {h.hexdigest()}")
        raise DownloadError("pruefsumme", MSG_CHECKSUM)
    return done + got


def _reason(exc: BaseException) -> str:
    """Kurzer Grund ohne Adresse oder Kopfzeilen."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return f"URLError {type(exc.reason).__name__}"
    return type(exc).__name__


# --------------------------------------------------------------------------- Modell


def pool_hidden(hidden_states: Sequence[Any]) -> Any:
    """Je Ebene aus LAYERS: CLS, DIST und Mittel der uebrigen Token -> (b, 4608)."""
    import torch

    parts = []
    for layer in LAYERS:
        h = hidden_states[layer].float()
        parts.append(torch.cat([h[:, 0], h[:, 1], h[:, 2:].mean(1)], dim=1))
    return torch.cat(parts, dim=1)


class MaestEmbedder:
    """MAEST auf einem Geraet; halbe Genauigkeit nur auf CUDA (auf der CPU langsamer und ungenauer)."""

    def __init__(self, model: Any, device: str) -> None:
        self.model = model
        self.device = device

    @classmethod
    def load(cls, folder: str | os.PathLike, device: str) -> "MaestEmbedder":
        import torch
        from transformers import ASTForAudioClassification
        from transformers.utils import logging as hf_logging

        hf_logging.set_verbosity_error()
        hf_logging.disable_progress_bar()  # Ladebalken gehoert nicht ins build.log
        model = ASTForAudioClassification.from_pretrained(str(folder), local_files_only=True)
        backbone = model.audio_spectrogram_transformer.eval().to(device)
        if device == "cuda":
            backbone = backbone.half()
        del model
        torch.set_grad_enabled(False)
        return cls(backbone, device)

    def embed(self, mel_batch: Any) -> Any:
        """(b, 1876, 96) Mel auf self.device -> numpy (b, 4608) float32."""
        import torch

        with torch.inference_mode():
            x = mel_batch.to(self.device)
            if self.device == "cuda":
                x = x.half()
            out = self.model(x, output_hidden_states=True)
            return pool_hidden(out.hidden_states).float().cpu().numpy()

    def close(self) -> None:
        import torch

        self.model = None
        if self.device == "cuda":
            torch.cuda.empty_cache()
