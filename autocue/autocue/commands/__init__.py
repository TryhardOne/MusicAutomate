"""Subcommands of the CLI that live in their own modules; cli.build_parser discovers them here.

Adding a command means adding a module autocue/commands/<name>.py; no shared list is edited.
A command module exposes

    def register(subparsers) -> None:
        parser = subparsers.add_parser("status", help="…", description="…")
        parser.add_argument(...)
        _common.add_machine_options(parser, dateiliste=True)
        parser.set_defaults(handler=run)

    def run(args: argparse.Namespace, serato_check: Callable[[], list[str]]) -> int: ...

subparsers is the BEFEHL action of cli.build_parser, so parsers get the German help and
error messages of the CLI. The handler returns the exit code (see _common for the codes
and the Result helper of the machine interface).

A command module may also name the capabilities it brings (contract: the envelope field
"features"), e.g. FEATURES = ("einrichten/1",). They are announced only when the module
imported and registered without an error (features()); a skipped module's never appear.

Every CLI call imports every command module, so a module keeps heavy imports (predict,
the models, torch) inside its handler. Modules whose name starts with "_" are helpers,
not commands. A module that fails to import or register is skipped with a warning on
stderr, so one broken command never takes the others (above all zurueck) down with it.
"""

import importlib
import pkgutil
import sys
import traceback
from collections.abc import Callable
from types import ModuleType

type Handler = Callable[..., int]

_features: list[str] = []  # FEATURES of the command modules that registered (register_all)


def register_all(subparsers, package: ModuleType | None = None) -> dict[str, Handler]:
    """Let every command module of package (default: autocue.commands) register its parsers.

    Returns {command name or alias: handler} for the parsers the modules added and that
    set a handler default (parsers with nested subcommands set it on their subparsers;
    the CLI then dispatches on args.handler).
    """
    package = package or sys.modules[__name__]
    handlers: dict[str, Handler] = {}
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
        if info.name.startswith("_"):
            continue
        name = f"{package.__name__}.{info.name}"
        before = set(subparsers.choices)
        try:
            module = importlib.import_module(name)
            register = getattr(module, "register", None)
            if register is None:
                continue
            register(subparsers)
        except Exception as exc:  # one broken command module must not break the CLI
            _warn(name, exc)
            continue
        for feature in getattr(module, "FEATURES", ()):
            if feature not in _features:
                _features.append(feature)
        for command in set(subparsers.choices) - before:
            handler = subparsers.choices[command].get_default("handler")
            if handler is not None:
                handlers[command] = handler
    return handlers


def features() -> list[str]:
    """What this autocue can (contract "features"): the core ones and those of the registered command modules."""
    from autocue.commands._common import CORE_FEATURES

    return [*CORE_FEATURES, *(feature for feature in _features if feature not in CORE_FEATURES)]


def _warn(name: str, exc: Exception) -> None:
    detail = "".join(traceback.format_exception_only(exc)).strip()
    try:
        print(f"Warnung: Befehlsmodul {name} nicht geladen: {detail}", file=sys.stderr)
    except OSError:
        pass
