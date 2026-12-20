"""autocue modell: show the active model version, list the versions, switch back or to another one.

    autocue modell                   the active version (where, when, trained on how many tracks, CV quality)
    autocue modell --liste           every version, the active one marked with "*"
    autocue modell --zurueck         back to the version that was active before (autocue.registry.rollback)
    autocue modell --verwenden ID    make version ID active, e.g. werk-20261116 (registry.switch)

Without any model (no factory, nothing switched to yet: every computer but the owner's
before its first own version) showing and listing still end with exit 0: "current" null,
"versions" [], "model" {"available": false, "version": null, ...}.

Switching changes only which model later proposals load; it writes no music file, so Serato
may run. Like every ledger append it needs the machine gate and the write lock, and it adds
a "model_switched" event to the ledger. Showing and listing only read and work anywhere.

Exit codes (commands._common): 0 fine (also "schon aktiv"), 2 unknown or unusable version or
nothing to switch back to, 5 write lock busy, 6 registry, state or ledger error (e.g. a
broken current.json for --zurueck), 7 this computer may not switch.

Result document (--json / --ergebnis), items "versions":
    {"schema": "autocue-ma/1", "format": "autocue-modell/1", "reason": "ok", "exit": 0, "time": "…",
     "host": "STUDIOPC", "state_dir": "…",
     "model": {"available", "version", "created", "warning"} (the active version, as status gives it),
     "action": "zeigen" | "liste" | "zurueck" | "verwenden",
     "current": {…version…}, "pointer": {…current.json…} | null, "warning": null | "…",
     "changed": false, "switched_from": null | "<id>",
     "versions": [{"id", "status", "created", "parent", "n_train", "cv_exact", "path", "active", "previous"}]}
"""

import argparse
import sys
from collections.abc import Callable
from datetime import datetime
from typing import Any

from autocue import registry, state, trainstate
from autocue.commands._common import EXIT_LEDGER, EXIT_OK, EXIT_USAGE, Result, add_machine_options

FORMAT = "autocue-modell/1"
ORIGIN = "cli"  # ledger origin of a switch made with this command
STATUS_LABELS = {
    registry.FACTORY: "Werksmodell",
    registry.ACCEPTED: "übernommen",
    registry.REJECTED: "abgelehnt",
    registry.CANDIDATE: "Kandidat",
}


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        "modell",
        help="aktives Modell anzeigen, Modellversionen auflisten oder umschalten",
        description=(
            "Zeigt, welches Modell Vorschläge verwenden, listet alle Modellversionen auf oder schaltet um.\n"
            + _factory_help()
            + "Umschalten ändert keine\nMusikdatei, nur das Modell späterer Vorschläge, und wird im Ledger vermerkt."
        ),
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--liste", action="store_true", help="alle Modellversionen auflisten")
    actions.add_argument("--zurueck", action="store_true", help="zum vorher aktiven Modell zurückschalten")
    example = registry.FACTORY_VERSION if registry.factory_available() else "v-20270301-0310"
    actions.add_argument("--verwenden", metavar="ID", help=f"Modellversion ID verwenden (z. B. {example})")
    add_machine_options(parser)
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace, serato_check: Callable[[], list[str]] | None = None) -> int:
    """The handler of "modell" (serato_check is not needed: no music file is written)."""
    action = "zurueck" if args.zurueck else "verwenden" if args.verwenden else "liste" if args.liste else "zeigen"
    with Result(FORMAT, args, items="versions") as result:
        result.set(action=action, changed=False, switched_from=None, host=state.machine_name(),
                   state_dir=_state_dir_text())
        before = _describe(result)
        if action == "zeigen":
            _print_lines(_current_lines(before))
            _warn(before.warning)
            return result.finish("ok", EXIT_OK)
        if action == "liste":
            _print_lines(_list_lines(before))
            _warn(before.warning)
            return result.finish("ok", EXIT_OK)
        if action == "verwenden" and (unreadable := trainstate.state_unreadable()):
            # the state folder cannot be read: whether the version exists cannot be told (stage "fein" F6.1;
            # before: "gibt es nicht" (2), under Python 3.13 an internal error) - the text of lernstand
            return result.fail("ledger_fehler", EXIT_LEDGER, unreadable)
        try:  # the target is checked before the ledger is opened: a wrong id is a usage error everywhere
            registry.usable_version(registry.rollback_target() if action == "zurueck" else args.verwenden)
            ledger = _open_ledger()
            if action == "zurueck":
                target = registry.rollback(ledger=ledger, origin=ORIGIN)
            else:
                target = registry.switch(args.verwenden, reason="verwenden", ledger=ledger, origin=ORIGIN)
        except registry.VersionError as exc:
            return result.fail("aufruffehler", EXIT_USAGE, str(exc))
        if ledger.appended:
            ledger.mirror_now()  # a failure is a warning on stderr only
        after = _describe(result)
        changed = after.pointer != before.pointer
        before_id = None if before.ref is None else before.ref.id
        result.set(changed=changed, switched_from=before_id if changed else None)
        if changed and before_id != target.id:
            lines = [
                f"Umgeschaltet: {before_id or 'kein Modell'} -> {_name(target)}.",
                "Neue Vorschläge verwenden ab jetzt dieses Modell (rückgängig: modell --zurueck).",
            ]
        elif changed:
            lines = [f"Modellzeiger repariert: es gilt {_name(target)}."]
        else:
            lines = [f"{_name(target)} ist schon aktiv; nichts geändert."]
        _print_lines(lines)
        _warn(after.warning)
        return result.finish("ok", EXIT_OK)
    return result.exit_code  # an exception mapped by exit_for ended the block


def _factory_help() -> str:
    """The help's sentence on the factory model: only where there is one."""
    if registry.factory_available():
        return f"Das Werksmodell ({registry.FACTORY_VERSION}) bleibt immer erhalten. "
    return ""


def _open_ledger():
    """The ledger a switch is recorded in (a function, so tests can replace it)."""
    from autocue.ledger import Ledger  # only switching needs it

    return Ledger()


def _describe(result: Result) -> registry.ActiveVersion:
    """Put the registry state into the document (current, pointer, warning, versions); returns it."""
    resolved = registry.active()
    previous = (resolved.pointer or {}).get("previous")
    active_id = None if resolved.ref is None else resolved.ref.id
    current = None if resolved.ref is None else _version_doc(resolved.ref, active_id, previous)
    result.set(current=current, pointer=resolved.pointer, warning=resolved.warning, model=_model_doc(resolved))
    result.items = [_version_doc(ref, active_id, previous) for ref in registry.list_versions()]
    return resolved


def _model_doc(resolved: registry.ActiveVersion) -> dict[str, Any]:
    """The contract's "model" field of the active version, without loading it (available: its files exist)."""
    ref = resolved.ref
    if ref is None:
        from autocue.commands.status import no_model_text

        return {"available": False, "version": None, "created": None, "warning": no_model_text(resolved.warning)}
    available = all((ref.path / name).exists() for name in (registry.PRODUCTION_FILE, registry.MODEL_SUBPATH))
    model = {"available": available, "version": ref.id, "created": ref.created, "warning": resolved.warning}
    if ref.named is not None:
        model["named"] = dict(ref.named)
    return model


def _state_dir_text() -> str | None:
    try:
        return str(state.state_dir())
    except state.StateError:
        return None


def _version_doc(ref: registry.VersionRef, active_id: str, previous_id: str | None) -> dict[str, Any]:
    return {
        "id": ref.id,
        "status": ref.status,
        "created": ref.created,
        "parent": ref.parent,
        "n_train": ref.n_train,
        "cv_exact": ref.cv_exact,
        "path": str(ref.path),
        "active": ref.id == active_id,
        "previous": ref.id == previous_id,
    }


# --------------------------------------------------------------------------- German text


def _current_lines(resolved: registry.ActiveVersion) -> list[str]:
    ref, pointer = resolved.ref, resolved.pointer
    if ref is None:
        lines = ["Kein Modell aktiv: auf diesem Rechner ist noch keines gebaut und aktiviert."]
        if resolved.warning is not None:
            lines.append("  Modellzeiger ungültig (siehe Warnung)")
        return lines
    lines = [f"Aktives Modell: {_name(ref)}", f"  Ordner: {ref.path}"]
    if ref.created:
        lines.append(f"  erstellt: {_date_text(ref.created)}")
    if ref.n_train is not None:
        lines.append(f"  trainiert auf: {ref.n_train} Tracks mit Cues und Beatgrid")
    if ref.parent:
        lines.append(f"  Vorgänger: {ref.parent}")
    if ref.cv_exact:
        lines.append(f"  Kreuzvalidierung: {_quality_text(ref.cv_exact)}")
    if resolved.warning is not None:
        lines.append("  Modellzeiger ungültig (siehe Warnung)")
    elif pointer is None:
        lines.append("  bisher nicht umgeschaltet: es gilt das Werksmodell")
    else:
        reason = f" (Grund: {pointer['reason']})" if pointer.get("reason") else ""
        lines.append(f"  aktiv seit: {_date_text(pointer.get('switched'))}{reason}")
        if pointer.get("previous"):
            lines.append(f"  vorher aktiv: {pointer['previous']} (zurückschalten: modell --zurueck)")
    return lines


def _list_lines(resolved: registry.ActiveVersion) -> list[str]:
    previous = (resolved.pointer or {}).get("previous")
    rows = []
    for ref in registry.list_versions():
        details = [STATUS_LABELS.get(ref.status, ref.status)]
        if ref.created:
            details.append(f"erstellt {_date_text(ref.created)}")
        if ref.n_train is not None:
            details.append(f"{ref.n_train} Tracks")
        if ref.cv_exact and _number(ref.cv_exact.get("f1")) is not None:
            details.append(f"F1 {_metric(ref.cv_exact['f1'])}")
        if ref.id == previous:
            details.append("vorher aktiv")
        rows.append(("*" if resolved.ref is not None and ref.id == resolved.ref.id else " ", ref.id, details))
    if not rows:
        return ["Modellversionen: keine (noch kein Modell gebaut)."]
    width = max(len(version_id) for _, version_id, _ in rows)
    lines = [f"Modellversionen ({len(rows)}; * = aktiv):"]
    lines += [f"{mark} {version_id:<{width}}  " + "  ".join(details) for mark, version_id, details in rows]
    return lines


def _name(ref: registry.VersionRef) -> str:
    return f"{ref.id} (Werksmodell)" if ref.status == registry.FACTORY else ref.id


def _quality_text(scores: dict) -> str:
    parts = [f"{label} {_metric(scores.get(key))}" for key, label in (("precision", "Präzision"), ("recall", "Recall"), ("f1", "F1"))]
    return "  ".join(parts)


def _metric(value: object) -> str:
    number = _number(value)
    return "–" if number is None else f"{number:.3f}".replace(".", ",")


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _date_text(value: object) -> str:
    """"16.11.2026, 02:00 Uhr" for an ISO time (shown in local time), other values as they are."""
    if value is None:
        return "–"
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return f"{moment:%d.%m.%Y, %H:%M} Uhr"


def _print_lines(lines: list[str]) -> None:
    try:
        for line in lines:
            print(line)
    except OSError:  # the reader went away; the document (--ergebnis) is still written
        pass


def _warn(warning: str | None) -> None:
    if warning is None:
        return
    try:
        print(f"Warnung: {warning}", file=sys.stderr)
    except OSError:
        pass
