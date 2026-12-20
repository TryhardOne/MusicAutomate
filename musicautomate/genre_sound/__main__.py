"""python -m musicautomate.genre_sound <device|build|serve> (siehe __init__).

stdout gehoert bei device und serve allein dem Protokoll (UTF-8, eine JSON-Zeile je Nachricht):
der echte stdout-Kanal wird vor jedem schweren Import beiseitegelegt und Kanal 1 auf stderr
umgebogen. So landen Ausgaben von torch, transformers oder C-Bibliotheken nie im Protokoll.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import os
import sys
from typing import IO

# Vor dem ersten Import von transformers/huggingface_hub: nie ins Netz, keine Fortschrittsbalken.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def _protocol_channels() -> tuple[IO[str], IO[str]]:
    """(stdin, stdout) des Protokolls als UTF-8; Kanal 1 zeigt danach auf stderr."""
    sys.stdout.flush()
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    # backslashreplace: ein Surrogat in einer Fehlermeldung bleibt gueltiges JSON (\udXXX) statt den Dienst zu beenden
    out = io.TextIOWrapper(os.fdopen(proto_fd, "wb", buffering=0), encoding="utf-8", errors="backslashreplace",
                           newline="\n", write_through=True)
    sys.stdout = sys.stderr
    # kaputte Bytes werden zur Anfrage, die scheitert, nicht zum Ende des Dienstes
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace", newline=None)
    return stdin, out


def _configure_logging() -> None:
    """Logzeilen des Pakets mit Zeitstempel nach stderr (beim Bau: build.log); fremde Logger bleiben still."""
    logger = logging.getLogger("musicautomate.genre_sound")
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def _store(path: str | None):
    from musicautomate.genre_sound.store import Store, default_store

    return Store(path) if path else default_store()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m musicautomate.genre_sound")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("device")
    b = sub.add_parser("build")
    b.add_argument("--store")
    b.add_argument("--examples", required=True)
    b.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    b.add_argument("--readers", type=int, default=None)
    b.add_argument("--requested-at", type=float, default=None)
    s = sub.add_parser("serve")
    s.add_argument("--store")
    s.add_argument("--version")
    args = parser.parse_args(argv)
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    except (AttributeError, ValueError):
        pass

    _configure_logging()
    if args.command == "device":
        _, out = _protocol_channels()
        from musicautomate.genre_sound import device

        out.write(json.dumps(device.probe(), ensure_ascii=False) + "\n")
        out.flush()
        return 0
    if args.command == "serve":
        stdin, out = _protocol_channels()
        from musicautomate.genre_sound import serve

        return serve.run(_store(args.store), stdin=stdin, stdout=out, version=args.version)
    from musicautomate.genre_sound import build, features

    readers = args.readers if args.readers and args.readers > 0 else features.READERS
    return build.run(_store(args.store), args.examples, device=args.device, readers=readers,
                     requested_at=args.requested_at)


if __name__ == "__main__":
    sys.exit(main())
