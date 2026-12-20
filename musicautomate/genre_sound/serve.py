"""Vorhersage-Dienst fuer einen Genre-Lauf: eine JSON-Zeile je Anfrage auf stdin, eine je Antwort auf stdout.

    -> {"ready": true, "device": "cuda", "version": "v-..."}     erste Zeile, sobald das Modell geladen ist
    <- {"id": 1, "path": "N:/..."}
    -> {"id": 1, "probs": {"Hardcore": 0.61, ...}}  oder  {"id": 1, "error": "..."}

Endet mit dem Ende von stdin (die App schliesst die Leitung am Ende des Laufs). Kein Cache: der Lauf
fragt neue Downloads, die danach ohnehin den Ort wechseln.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import IO, Any

import numpy as np

from musicautomate.genre_sound import audio, features, head, maest
from musicautomate.genre_sound import device as device_mod
from musicautomate.genre_sound.store import HEAD_FILE, Store

DECIMALS = 4
# Fehler-Codes der Antwort; "detail" ist technischer Text ohne Uebersetzung
ERR_REQUEST, ERR_UNREADABLE, ERR_FAILED = "anfrage", "nicht_lesbar", "fehler"


def _send(stdout: IO[str], doc: dict) -> None:
    stdout.write(json.dumps(doc, ensure_ascii=False) + "\n")
    stdout.flush()


def run(store: Store, *, stdin: IO[str], stdout: IO[str], version: str | None = None,
        embedder_factory: Callable[[str], Any] | None = None,
        probe: Callable[[], dict] | None = None) -> int:
    version = version or store.active_version()
    meta = store.meta(version) if version else None
    if not version or not meta or not isinstance(meta.get("classes"), list):
        print("Kein verwendbares Klang-Modell", file=sys.stderr, flush=True)
        return 2
    classes = [str(c) for c in meta["classes"]]
    model = head.Head.load(store.models_dir / version / HEAD_FILE)
    found = (probe or device_mod.probe)()
    dev = "cuda" if found.get("device") == "cuda" else "cpu"
    if embedder_factory is None:
        if not maest.files_present(store.maest_dir):
            print("Grundmodell fehlt", file=sys.stderr, flush=True)
            return 2
        embedder_factory = lambda d: maest.MaestEmbedder.load(store.maest_dir, d)  # noqa: E731
    try:
        embedder = embedder_factory(dev)
    except RuntimeError as exc:
        if dev != "cuda" or not device_mod.card_out_of_memory(exc):
            raise
        dev = "cpu"  # Karte belegt: langsamer, aber der Lauf bekommt Vorschlaege
        embedder = embedder_factory(dev)
    _send(stdout, {"ready": True, "device": dev, "version": version})
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            rid = request.get("id") if isinstance(request, dict) else None
            path = request.get("path") if isinstance(request, dict) else None
            if not isinstance(path, str) or not path:
                raise ValueError("path")
        except ValueError as exc:
            _send(stdout, {"id": None, "error": ERR_REQUEST, "detail": type(exc).__name__})
            continue
        try:
            windows = audio.load_windows(path)
            try:
                feats = features.compute(windows, embedder)
            except RuntimeError as exc:
                if embedder.device != "cuda" or not device_mod.card_out_of_memory(exc):
                    raise
                print("Grafikspeicher voll, rechne auf der CPU weiter", file=sys.stderr, flush=True)
                close = getattr(embedder, "close", None)
                if close:
                    close()
                embedder = embedder_factory("cpu")
                feats = features.compute(windows, embedder)
            p = model.predict(np.asarray(feats, np.float32)[None])[0]
        except audio.Unreadable as exc:
            _send(stdout, {"id": rid, "error": ERR_UNREADABLE, "detail": str(exc)[:300]})
            continue
        except Exception as exc:  # noqa: BLE001 - eine Datei beendet den Dienst nie
            _send(stdout, {"id": rid, "error": ERR_FAILED, "detail": device_mod.one_line(exc)})
            continue
        _send(stdout, {"id": rid, "probs": {c: round(float(v), DECIMALS) for c, v in zip(classes, p)}})
    return 0
