"""Merkmale je Track: Lese-Threads holen die Fenster, der Hauptthread rechnet Mel und Modell.

Gelesen wird parallel, weil ein Cloud-Laufwerk 2-7 s je Datei braucht, die Karte aber nur 0,15 s; die Karte
nutzt nur ein Thread. Gespeichert wird je Track (3, 4608) als float16 (27 KB), benannt nach einem
Hash aus Pfad, Groesse und Aenderungszeit: eine geaenderte Datei bekommt neue Merkmale.
"""

from __future__ import annotations

import hashlib
import os
import queue
import tempfile
import threading
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from musicautomate.genre_sound import CENTERS, FEATURE_DIM, audio

READERS = 8
QUEUE_SIZE = 6  # fertig gelesene Tracks im Speicher (je bis ~6 MB)


def feature_key(path: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    text = f"{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{st.st_mtime_ns}"
    return hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()


class FeatureCache:
    def __init__(self, folder: str | os.PathLike) -> None:
        self.folder = Path(folder)

    def _file(self, key: str) -> Path:
        return self.folder / key[:2] / f"{key}.npy"

    def get(self, key: str | None) -> np.ndarray | None:
        if not key:
            return None
        path = self._file(key)
        try:
            data = np.load(path, allow_pickle=False)
        except OSError:
            return None
        except Exception:  # noqa: BLE001 - 0 Byte: EOFError, zerstoerter Kopf: ValueError oder TokenError
            data = None
        if data is not None and data.shape == (len(CENTERS), FEATURE_DIM):
            return data
        # kaputt oder falsche Form: weg damit, sonst scheitert jeder weitere Bau daran
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return None

    def put(self, key: str, data: np.ndarray) -> None:
        target = self._file(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=key, suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                np.save(fh, np.asarray(data, dtype=np.float16), allow_pickle=False)
                fh.flush()
                os.fsync(fh.fileno())  # erst auf der Platte, dann umbenennen: kein 0-Byte-Rest nach Stromausfall
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def compute(windows: Sequence[np.ndarray], embedder: Any) -> np.ndarray:
    """Drei Fenster -> (3, 4608) float16; Mel auf dem Geraet des Modells."""
    import torch

    from musicautomate.genre_sound import mel

    batch = np.zeros((len(windows), mel.WINDOW_SAMPLES), np.float32)
    for i, w in enumerate(windows):
        batch[i, : min(len(w), mel.WINDOW_SAMPLES)] = w[: mel.WINDOW_SAMPLES]
    waves = torch.from_numpy(batch).to(embedder.device)
    feats = embedder.embed(mel.log_mel(waves))
    return np.asarray(feats, dtype=np.float32).astype(np.float16)


def read_ahead(paths: Iterable[tuple[int, str]], *, readers: int = READERS,
               should_stop: Callable[[], bool] | None = None,
               load: Callable[[str], list[np.ndarray]] = audio.load_windows):
    """(Index, Fenster oder None, Fehlertext) in beliebiger Reihenfolge; Lese-Threads hoeren beim Stopp auf.

    Ein Generator: der Aufrufer darf jederzeit aufhoeren, die Threads enden dann nach ihrem Track.
    """
    items = iter(paths)
    lock = threading.Lock()
    out: queue.Queue = queue.Queue(maxsize=QUEUE_SIZE)
    quit_flag = threading.Event()
    finished = object()

    def put(item: Any) -> bool:
        while not quit_flag.is_set():
            try:
                out.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def work() -> None:
        try:
            while not quit_flag.is_set():
                if should_stop is not None and should_stop():
                    return
                with lock:
                    nxt = next(items, None)
                if nxt is None:
                    return
                index, path = nxt
                try:
                    result = (index, load(path), None)
                except audio.Unreadable as exc:
                    result = (index, None, str(exc))
                except Exception as exc:  # noqa: BLE001 - ein Track darf den Bau nie beenden
                    result = (index, None, f"{type(exc).__name__}: {exc}")
                if not put(result):
                    return
        finally:
            put(finished)

    threads = [threading.Thread(target=work, name=f"genre-reader-{i}", daemon=True) for i in range(max(1, readers))]
    for t in threads:
        t.start()
    alive = len(threads)
    try:
        while alive:
            try:
                item = out.get(timeout=0.25)
            except queue.Empty:
                # ein haengender Lesezugriff darf den Stopp nicht aufhalten; die Lese-Threads sind Daemons
                if should_stop is not None and should_stop():
                    return
                continue
            if item is finished:
                alive -= 1
                continue
            yield item
    finally:
        quit_flag.set()
