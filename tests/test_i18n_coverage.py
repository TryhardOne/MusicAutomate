"""i18n ueber das ganze Paket musicautomate/ (29.11.2026: alle
Übersetzungen vollstaendig).

t() faellt still auf den deutschen Schluessel zurueck, wenn i18n._EN ihn
nicht kennt — die englische Oberflaeche zeigt dann Deutsch, und kein
anderer Test merkt es. Diese Tests lesen den Quelltext mit ast (nichts wird
importiert ausser core.i18n) und pruefen:

* Jeder Schluessel, der in einem Uebersetzer-Aufruf landet (t, _t, _tr,
  _translate, i18n.t), steht in _EN — feste Strings, implizit verkettete,
  Format-Strings mit {platzhalter}, beide Zweige von "a if x else b", und
  ueber Namen aufgeloeste: lokale und Modul-Variablen, Schleifen ueber
  Tupel-Tabellen, Werte von Dicts (LABELS[c], STATE_BADGES.get(...)),
  Klassen-Attribute und Parameter (eine Ebene zu den Aufrufern). Was sich so
  nicht aufloesen laesst, steht mit Grund in UNRESOLVED_OK — ein neuer
  solcher Aufruf faellt auf.
* Kein t(f"..."), kein t("..." + x), kein t("...".format(...)): der
  Schluessel waere nie derselbe.
* Jede englische Zuordnung hat dieselben Ersetzungsfelder wie der
  Schluessel, so wie str.format sie liest (auch "{}" und "{n!r}"), laesst
  sich formatieren (keine einzelne "{") und ist nicht leer; das _EN-Literal
  hat keinen Schluessel zweimal mit verschiedenen Werten.
* Deutsch an t() vorbei: jeder deutsch aussehende String im Paket (ohne
  Docstrings, Datei-Logging, Regex) steht entweder in _EN (dann uebersetzt
  ihn ein t(variable)) oder mit Grund in GERMAN_OK (Suchsynonyme, QSS,
  Pfade, Datei-Logs, Programmier-Waechter, Text fuer autocue). Und ein
  deutscher String oder ein _EN-Schluessel direkt als Argument eines
  Oberflaechen-Aufrufs (setText, setToolTip, QMessageBox, QMenu,
  Dateidialoge, Log-Callbacks, ...) ist immer ein Fehler; ebenso eine
  Konstante/ein Parameter mit solchem Text dort (setText(LOGIN_HINT)) und
  ein _EN-Schluessel roh an eine Funktion, die ihn nicht uebersetzt (ausser
  mit Grund in KEY_ARGUMENT_OK).
* Kein t() ist verdeckt: keine Funktion/Comprehension, die t() ruft und t
  selbst bindet (Zuweisung, Schleife, except ... as t, def t, match,
  global), kein lokaler i18n-Import nach einem t(), kein "t = ..." auf
  Modulebene.
* Grenze: "deutsch aussehend" ist eine Heuristik (Umlaut/ß oder ein
  deutsches Funktionswort mit Leerzeichen). Ein einzelnes deutsches Wort ohne
  Umlaut, das NICHT in _EN steht (setText("Speichern")), sieht der Scan
  nicht — test_the_checks_catch_the_review_probes zeigt, was er sieht.

Lauf: PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_i18n_coverage.py -q -p no:cacheprovider
"""

from __future__ import annotations

import ast
import re
import string
from dataclasses import dataclass, field
from pathlib import Path

from musicautomate.core import i18n

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PACKAGE = PROJECT_ROOT / "musicautomate"
I18N_FILE = "musicautomate/core/i18n.py"

WRAPPERS = {"t", "_t", "_tr", "_translate"}

# Aufrufe, deren Argument sich statisch nicht aufloesen laesst — mit Grund.
# Schluessel: (Datei, ast.unparse des Arguments).
UNRESOLVED_OK = {
    ("musicautomate/gui/main_window.py", "key"):
        "Qt-Property i18n_key der Nav-Knoepfe: gesetzt aus _make_nav_button(text) (geprueft)",
    ("musicautomate/gui/main_window.py", "text"):
        "_add_section_header(header) aus sidebar_sections(): test_sidebar_section_headers_have_english_mappings",
    ("musicautomate/gui/pages/settings_page.py", "exc.message"):
        "SecretError.message: die deutschen Texte in core/config.py prueft der Deutsch-Scan (muessen in _EN)",
    ("musicautomate/gui/main_window.py", "text_key"):
        "self._toolbar_buttons (zur Laufzeit gefuellt): die Texte prueft der Deutsch-Scan",
    ("musicautomate/gui/main_window.py", "tip_key"):
        "self._toolbar_buttons (zur Laufzeit gefuellt): die Tooltips prueft der Deutsch-Scan",
    ("musicautomate/gui/pages/settings_page.py", "file_filter"):
        "Dateifilter aus der Feld-Tabelle ueber ein Lambda: die Filter prueft der Deutsch-Scan",
    ("musicautomate/gui/widgets/beatport_widgets.py", "label"):
        "classify_badge(mapping=self._mapping): die Badge-Tabellen prueft der Deutsch-Scan",
}

# Aufrufe, deren Argument der Nutzer sieht: hier gehoert nie ein deutscher
# String ohne t() hinein (Attribut- bzw. Funktionsname).
UI_CALLS = {
    "setText", "setToolTip", "setPlaceholderText", "setWindowTitle", "setStatusTip", "setWhatsThis",
    "setInformativeText", "setDetailedText", "addItem", "addItems", "insertItem", "addAction",
    "addTab", "setTabText", "setHorizontalHeaderLabels", "setVerticalHeaderLabels", "setTitle",
    "showMessage", "set_badge", "setHeaderLabels", "setSuffix", "setPrefix", "setSpecialValueText",
    "setItemText", "setLabelText", "setButtonText", "addMenu",
    "QLabel", "QPushButton", "QCheckBox", "QRadioButton", "QGroupBox", "QAction", "QTableWidgetItem",
    "QMenu", "QToolButton", "QMessageBox", "QListWidgetItem", "QTreeWidgetItem", "QStandardItem",
    "information", "warning", "critical", "question", "about",
    "getExistingDirectory", "getOpenFileName", "getSaveFileName", "getText", "getItem",
    "_log", "log", "_emit_log", "_log_alert", "_log_info", "_emit", "emit", "log_callback", "append_log",
    "_start_loading", "_make_header",
}

# Ein Schluessel aus _EN (mit anderem englischen Text) als direktes Argument
# eines Aufrufs, der nicht uebersetzt: nur hier mit Grund erlaubt — der
# Empfaenger uebersetzt ihn selbst. Schluessel: (Datei, aufgerufener Name).
# Ein Oberflaechen-Aufruf (UI_CALLS) ist nie erlaubt.
KEY_ARGUMENT_OK = {
    ("musicautomate/gui/pages/settings_page.py", "_make_group"): "_make_group(title_de) ruft selbst t(title_de)",
    ("musicautomate/core/config.py", "SecretError"):
        "SecretError.message: die Einstellungen zeigen t(exc.message) (UNRESOLVED_OK)",
    ("musicautomate/gui/main_window.py", "append"):
        "self._toolbar_buttons.append((knopf, text_key, tip_key)): _retranslate_chrome ruft t()",
    ("musicautomate/core/autocue_view.py", "get"): "counts.get(\"bereit\"): Zustands-Schluessel von autocue, nie angezeigt",
}
# Datei-Logging: logging.Logger-Methoden (Empfaenger mit "log" im Namen,
# z.B. _log.warning, logging.getLogger(__name__).info, _VAULT_LOGGER.warning)
# und Helfer, die nur ins Datei-Log schreiben.
_FILE_LOGGER_METHODS = {"debug", "info", "warning", "error", "exception", "critical"}
_FILE_LOG_HELPERS = {"print", "_log_vault_error"}

# Deutsch erkennen: Umlaut/ß oder ein deutsches Funktionswort (mit Leerzeichen
# im String — einzelne Woerter sind meist Schluessel wie "kräftig").
_UMLAUT = re.compile(r"[äöüÄÖÜß]")
_GERMAN_WORD = re.compile(
    r"\b(der|die|das|den|dem|des|und|nicht|ist|sind|wird|werden|wurde|mit|für|fuer|kein|keine|keinen|"
    r"auf|noch|schon|oder|bitte|bereits|gefunden|fehlgeschlagen|übersprungen|uebersprungen|Datei|"
    r"Dateien|Ordner|Fehler|nach|vom|beim|ohne|über|ueber|bei|zum|zur|ein|eine|einen|einem|einer|nur|"
    r"auch|jetzt|gerade|erst|erneut|Suche|passt|Seite|existiert|mehr|gesperrt|warte|wartet|versuche|"
    r"abgebrochen|gestartet|Prüfe|Pruefe|Kandidaten|erkannt|Laden|lade|Lade)\b")
_KEYLIKE = re.compile(r"^[a-zäöüß0-9_.\-]+$")
_HAS_LETTER = re.compile(r"[^\W\d_]")  # "?" oder "—" braucht keine Zuordnung

# Deutsch, das kein t() braucht (Datei, Kontext) -> Grund. Kontext = die
# umgebende Funktion/Klasse bzw. die Modul-Variable, "*" = die ganze Datei.
GERMAN_OK = {
    ("musicautomate/core/settings_search.py", "KEY_SYNONYMS"): "Suchsynonyme: werden verglichen, nie angezeigt",
    ("musicautomate/core/settings_search.py", "GROUP_SYNONYMS"): "Suchsynonyme: werden verglichen, nie angezeigt",
    ("musicautomate/core/settings_search.py", "STOPWORDS"): "Stoppwoerter der Suche",
    ("musicautomate/core/export_history.py", "_OVERWRITE_VERBS"): "Verben der Log-Datei (deutsch und englisch)",
    ("musicautomate/gui/styles.py", "*"): "QSS-Stylesheets (Kommentare) und Schluessel der Verlaufsstufen",
    ("musicautomate/core/autocue_bridge.py", "write_dateiliste"): "Kommentarzeile der Dateiliste fuer autocue",
    ("musicautomate/core/autocue_bridge.py", "_check_options"): "Programmier-Waechter (ValueError vor dem Start)",
    ("musicautomate/core/autocue_bridge.py", "build_command"): "Programmier-Waechter (ValueError vor dem Start)",
    ("musicautomate/core/autocue_bridge.py", "dateiliste_entry"): "Programmier-Waechter (Eintrag ohne Pfad)",
    ("musicautomate/core/autocue_bridge.py", "_no_duplicate_keys"): "Pruefgrund der Besitzerdatei (technisches Detail fuers Log)",
    ("musicautomate/core/autocue_bridge.py", "_owner_problem"): "Pruefgrund der Besitzerdatei (technisches Detail fuers Log)",
    ("musicautomate/core/autocue_bridge.py", "read_owner_values"): "Pruefgrund der Besitzerdatei (technisches Detail fuers Log)",
    ("musicautomate/core/autocue_setup.py", "_INTERNAL_ERROR"): "Praefix der autocue-Meldung bei einem Absturz "
                                                                "(commands/_common.py), nur verglichen",
    ("musicautomate/core/audio_formats.py", "*"): "Programmier-Waechter (ValueError bei falscher Endung)",
    ("musicautomate/core/serato_watch.py", "*"): "interne OSError, geht nur ins Datei-Log",
    ("musicautomate/core/spotify_playlist.py", "*"): "SpotifyLoginRequired: die Seite zeigt eigenen Hinweis",
    ("musicautomate/single_instance.py", "acquire_or_activate"): "Warnung fuers Datei-Log (log_deferred_warning)",
    ("musicautomate/core/artist_watch_status.py", "set_follow_state"): "Programmier-Waechter (Artist ohne ID)",
    ("musicautomate/core/autocue_rows.py", "_ERR_VANISHED"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_LOCKED"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_UNREADABLE"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_NOT_MP3"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_SERATO"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERROR_PREFIXES"): "autocues Wortlaut zum Erkennen (wird abgeschnitten)",
    ("musicautomate/core/autocue_rows.py", "_ERR_READ_ONLY"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_NO_WRITE_ACCESS"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_NOTHING_CHANGED"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_VERIFY"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_FATAL_SUFFIX"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_REFUSED"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_NO_PROPOSAL"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_ERR_REWRITTEN"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/core/autocue_rows.py", "_REWRITTEN_HINT"): "autocues Wortlaut zum Erkennen (wird uebersetzt)",
    ("musicautomate/gui/main_window.py", "<module>"): "assert-Text der Modul-Liste (Programmier-Waechter)",
}


# --------------------------------------------------------------------------- Quelltext-Index


@dataclass
class _Module:
    rel: str
    tree: ast.Module
    parents: dict = field(default_factory=dict)
    assigns: dict = field(default_factory=dict)  # Modul-Variable -> [Ausdruck]


def _index_module(rel: str, source: str) -> _Module:
    tree = ast.parse(source, filename=rel)
    mod = _Module(rel, tree)
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            mod.parents[child] = node
    for stmt in tree.body:
        for name, value in _assigned(stmt):
            mod.assigns.setdefault(name, []).append(value)
    return mod


def _load_modules() -> list[_Module]:
    return [_index_module(path.relative_to(PROJECT_ROOT).as_posix(), path.read_text(encoding="utf-8"))
            for path in sorted(PACKAGE.rglob("*.py"))]


def _assigned(stmt):
    """(Name, Wert) einfacher Zuweisungen ("X = ...", "X: T = ...")."""
    if isinstance(stmt, ast.Assign):
        for target in stmt.targets:
            if isinstance(target, ast.Name):
                yield target.id, stmt.value
    elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
        yield stmt.target.id, stmt.value


MODULES = _load_modules()
_GLOBAL_ASSIGNS: dict[str, list] = {}
_CLASS_ASSIGNS: dict[str, list] = {}
_FUNCTIONS: dict[str, list] = {}
_CALLS: dict[str, list] = {}
for _mod in MODULES:
    for _name, _values in _mod.assigns.items():
        _GLOBAL_ASSIGNS.setdefault(_name, []).extend((_mod, v) for v in _values)
    for _node in ast.walk(_mod.tree):
        if isinstance(_node, ast.ClassDef):
            for _stmt in _node.body:
                for _name, _value in _assigned(_stmt):
                    _CLASS_ASSIGNS.setdefault(_name, []).append((_mod, _value))
        elif isinstance(_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _FUNCTIONS.setdefault(_node.name, []).append((_mod, _node))
        elif isinstance(_node, ast.Call):
            _f = _node.func
            _callee = _f.id if isinstance(_f, ast.Name) else _f.attr if isinstance(_f, ast.Attribute) else None
            if _callee:
                _CALLS.setdefault(_callee, []).append((_mod, _node))


def _enclosing(mod: _Module, node, kinds):
    cur = mod.parents.get(node)
    while cur is not None and not isinstance(cur, kinds):
        cur = mod.parents.get(cur)
    return cur


def _func_of(mod, node):
    return _enclosing(mod, node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))


def _callee_name(call: ast.Call) -> str | None:
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None


# --------------------------------------------------------------------------- Aufloesen


class _Unresolved(Exception):
    pass


def _strings(expr, mod: _Module, at, depth=0, index=None) -> set[str]:
    """Alle Strings, die expr (bzw. Element index jedes Werts) annehmen kann.
    _Unresolved, wenn ein Teil statisch nicht bestimmbar ist."""
    if depth > 6:
        raise _Unresolved(ast.unparse(expr))
    if index is not None:
        return _element(expr, mod, at, depth, index)
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return {expr.value}
    if isinstance(expr, ast.IfExp):
        return _strings(expr.body, mod, at, depth + 1) | _strings(expr.orelse, mod, at, depth + 1)
    if isinstance(expr, ast.BoolOp):
        out = set()
        for value in expr.values:
            out |= _strings(value, mod, at, depth + 1)
        return out
    if isinstance(expr, ast.Name):
        return _name_strings(expr.id, mod, at, depth, None)
    if isinstance(expr, ast.Subscript):
        if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, int):
            return _element(expr.value, mod, at, depth + 1, expr.slice.value)  # X[i][0]
        return _values_of(expr.value, mod, at, depth, None)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "get":
        out = _values_of(expr.func.value, mod, at, depth, None)
        if len(expr.args) > 1:
            out |= _strings(expr.args[1], mod, at, depth + 1)
        return out
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name) \
            and expr.value.id in ("self", "cls") and expr.attr in _CLASS_ASSIGNS:
        out = set()
        for owner, value in _CLASS_ASSIGNS[expr.attr]:
            out |= _strings(value, owner, value, depth + 1)
        return out
    raise _Unresolved(ast.unparse(expr))


def _element(expr, mod, at, depth, index) -> set[str]:
    """Element index eines Tupel-Ausdrucks (bzw. jedes Tupels darin)."""
    if isinstance(expr, (ast.Tuple, ast.List)) and len(expr.elts) > index \
            and not all(isinstance(e, (ast.Tuple, ast.List)) for e in expr.elts):
        return _strings(expr.elts[index], mod, at, depth + 1)
    if isinstance(expr, ast.IfExp):
        return _element(expr.body, mod, at, depth + 1, index) | _element(expr.orelse, mod, at, depth + 1, index)
    if isinstance(expr, ast.Name):
        return _name_strings(expr.id, mod, at, depth, index)
    if isinstance(expr, ast.Subscript):
        return _values_of(expr.value, mod, at, depth, index)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "get":
        out = _values_of(expr.func.value, mod, at, depth, index)
        if len(expr.args) > 1:
            out |= _element(expr.args[1], mod, at, depth + 1, index)
        return out
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name) and expr.attr in _CLASS_ASSIGNS:
        out = set()
        for owner, value in _CLASS_ASSIGNS[expr.attr]:
            out |= _element(value, owner, value, depth + 1, index)
        return out
    raise _Unresolved(ast.unparse(expr))


def _values_of(container, mod, at, depth, index) -> set[str]:
    """Die Werte eines Dicts bzw. die Elemente einer Liste/eines Tupels
    (container: Name, self.X oder Literal)."""
    literals = []
    if isinstance(container, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
        literals.append((mod, container))
    elif isinstance(container, ast.Name):
        literals += _lookup(container.id, mod, at)
    elif isinstance(container, ast.Attribute) and container.attr in _CLASS_ASSIGNS:
        literals += _CLASS_ASSIGNS[container.attr]
    if not literals:
        raise _Unresolved(ast.unparse(container))
    out = set()
    for owner, literal in literals:
        if isinstance(literal, ast.Dict):
            items = literal.values
        elif isinstance(literal, (ast.List, ast.Tuple, ast.Set)):
            items = literal.elts
        else:
            raise _Unresolved(ast.unparse(container))
        for value in items:
            out |= _strings(value, owner, value, depth + 1, index)
    return out


def _lookup(name, mod, at):
    """Zuweisungen an name: in der umgebenden Funktion, sonst im Modul, sonst
    paketweit (importierte Konstanten)."""
    func = _func_of(mod, at)
    found = []
    if func is not None and not isinstance(func, ast.Lambda):
        for node in ast.walk(func):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target, value in _assigned(node):
                    if target == name:
                        found.append((mod, value))
    if found:
        return found
    if name in mod.assigns:
        return [(mod, v) for v in mod.assigns[name]]
    return list(_GLOBAL_ASSIGNS.get(name, []))


def _name_strings(name, mod, at, depth, index) -> set[str]:
    func = _func_of(mod, at)
    while func is not None:
        if isinstance(func, ast.Lambda):
            args = func.args
            for arg, default in zip(reversed(args.args), reversed(args.defaults)):
                if arg.arg == name:
                    return _strings(default, mod, at, depth + 1, index)
            func = _func_of(mod, func)
            continue
        # Schleifenvariable / Tupel-Zuweisung in dieser Funktion
        for node in ast.walk(func):
            if isinstance(node, (ast.For, ast.comprehension)):
                position = _position(node.target, name)
                if position is not None:
                    pos, nested = position
                    if nested:
                        return _values_of(node.iter, mod, at, depth + 1, pos if index is None else index)
                    return _values_of(node.iter, mod, at, depth + 1, index)
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    position = _position(target, name)
                    if position is not None and position[1]:
                        return _element(node.value, mod, at, depth + 1, position[0])
        local = [(mod, value) for n in ast.walk(func) if isinstance(n, (ast.Assign, ast.AnnAssign))
                 for target, value in _assigned(n) if target == name]
        if local:
            out = set()
            for owner, value in local:
                out |= _strings(value, owner, value, depth + 1, index)
            return out
        params = [a.arg for a in func.args.posonlyargs + func.args.args + func.args.kwonlyargs]
        if name in params:
            return _param_strings(func, name, mod, depth, index)
        func = _func_of(mod, func)
    found = _lookup(name, mod, at)
    if not found:
        raise _Unresolved(name)
    out = set()
    for owner, value in found:
        out |= _strings(value, owner, value, depth + 1, index)
    return out


def _position(target, name):
    """(Index, verschachtelt) von name im Ziel einer Schleife/Zuweisung."""
    if isinstance(target, ast.Name):
        return (0, False) if target.id == name else None
    if isinstance(target, (ast.Tuple, ast.List)):
        for i, elt in enumerate(target.elts):
            if isinstance(elt, ast.Name) and elt.id == name:
                return i, True
    return None


def _param_strings(func, name, mod, depth, index) -> set[str]:
    """Ein Parameter: was die Aufrufer im Paket an dieser Stelle uebergeben."""
    params = [a.arg for a in func.args.posonlyargs + func.args.args]
    method = bool(params) and params[0] in ("self", "cls")
    pos = params.index(name) if name in params else None
    calls = _CALLS.get(func.name, [])
    out, seen = set(), False
    for owner, call in calls:
        arg = None
        for kw in call.keywords:
            if kw.arg == name:
                arg = kw.value
        if arg is None and pos is not None:
            i = pos - (1 if method and isinstance(call.func, ast.Attribute) else 0)
            if 0 <= i < len(call.args) and not any(isinstance(a, ast.Starred) for a in call.args[:i + 1]):
                arg = call.args[i]
        if arg is None:
            continue
        seen = True
        if isinstance(arg, ast.Call) and _callee_name(arg) in WRAPPERS:
            continue  # schon uebersetzt uebergeben (das t() prueft der Scan selbst)
        out |= _strings(arg, owner, call, depth + 1, index)
    if not seen:
        raise _Unresolved(name)
    return out


# --------------------------------------------------------------------------- Scan der Uebersetzer-Aufrufe


def _translator_calls():
    for mod in MODULES:
        for node in ast.walk(mod.tree):
            if isinstance(node, ast.Call) and node.args and _callee_name(node) in WRAPPERS:
                yield mod, node


def _scan_translator_calls():
    keys: dict[str, str] = {}
    unresolved: dict[tuple[str, str], str] = {}
    malformed: list[str] = []
    for mod, call in _translator_calls():
        arg = call.args[0]
        where = f"{mod.rel}:{call.lineno}"
        if isinstance(arg, ast.JoinedStr):
            malformed.append(f"{where}: f-String in {_callee_name(call)}(): {ast.unparse(arg)[:80]}")
            continue
        if isinstance(arg, ast.BinOp):
            malformed.append(f"{where}: zusammengesetzter Schluessel: {ast.unparse(arg)[:80]}")
            continue
        if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format":
            malformed.append(f"{where}: .format() VOR t(): {ast.unparse(arg)[:80]}")
            continue
        try:
            for key in _strings(arg, mod, call):
                keys.setdefault(key, where)
        except _Unresolved:
            unresolved[(mod.rel, ast.unparse(arg))] = where
    return keys, unresolved, malformed


def test_every_translated_key_has_an_english_mapping():
    keys, _unresolved, _malformed = _scan_translator_calls()
    # Der Scan findet die direkten, die verzweigten und die ueber Tabellen
    # aufgeloesten Schluessel (sonst liefe er leer).
    assert "Auto-Cue: nichts zu tun." in keys
    assert "Fertig: {found}/{total} Upgrades gefunden" in keys          # key = (a if x else b)
    assert "Spotify-Login nötig — Einstellungen ▸ Spotify API ▸ „Jetzt anmelden“ (oder einen Lauf " \
           "starten), dann lädt die Playlist." in keys or any(k.startswith("Spotify-Login nötig") for k in keys)
    assert "Läuft" in keys                                              # STATE_BADGES.get(...)
    assert "⚙  Einstellungen" in keys                                   # Parameter -> Aufrufer
    missing = sorted(f"{where}: {key!r}" for key, where in keys.items()
                     if _HAS_LETTER.search(key) and key not in i18n._EN)
    assert missing == []


def test_no_translated_key_is_built_at_runtime():
    _keys, _unresolved, malformed = _scan_translator_calls()
    assert malformed == []


def test_unresolvable_translator_calls_are_known():
    """Ein neuer t(irgendwas), das der Scan nicht aufloesen kann, muss hier
    begruendet werden (und seine Schluessel anderswo geprueft sein)."""
    _keys, unresolved, _malformed = _scan_translator_calls()
    unknown = sorted(f"{where}: {expr}" for (rel, expr), where in unresolved.items()
                     if (rel, expr) not in UNRESOLVED_OK)
    assert unknown == []
    stale = sorted(f"{rel}: {expr}" for rel, expr in UNRESOLVED_OK if (rel, expr) not in unresolved)
    assert stale == []


_FORMATTER = string.Formatter()


def _format_fields(text: str) -> list[tuple[str, str]]:
    """Die Ersetzungsfelder fuer str.format: (Name, Umwandlung), auch "{}"
    (Name "") und die in einer Format-Angabe verschachtelten — so, wie
    .format() sie liest. ValueError bei kaputtem Format (einzelne "{")."""
    fields = []
    for _literal, name, spec, conversion in _FORMATTER.parse(text):
        if name is None:
            continue
        fields.append((name, conversion or ""))
        if spec:
            fields.extend(_format_fields(spec))
    return sorted(fields)


def _placeholder_problems(table) -> list[str]:
    """Leere Werte, andere Felder als der Schluessel (auch positionelle
    "{}"), und Werte, an denen .format() im Englischen scheitern wuerde."""
    problems = []
    for key, value in table.items():
        if not isinstance(value, str) or (key.strip() and not value.strip()):
            problems.append(f"leer: {key!r}")
            continue
        try:
            key_fields = _format_fields(key)
        except ValueError:
            key_fields = None  # nie .format()-iert (wuerde schon im Deutschen scheitern)
        try:
            value_fields = _format_fields(value)
        except ValueError:
            if key_fields is not None:
                problems.append(f"kaputtes Format im Englischen: {key!r} -> {value!r}")
            continue
        if key_fields is not None and key_fields != value_fields:
            problems.append(f"Platzhalter verschieden: {key!r} -> {value!r}")
    return problems


def test_english_mappings_keep_the_placeholders_and_are_not_empty():
    assert _placeholder_problems(i18n._EN) == []


def test_the_english_table_has_no_key_twice_with_different_values():
    """Ein doppelter Schluessel im Dict-Literal ueberschreibt still den
    ersten — mit einem anderen Wert ist eine der beiden Zeilen falsch."""
    tree = next(m.tree for m in MODULES if m.rel == I18N_FILE)
    table = next(node.value for node in ast.walk(tree)
                 if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "_EN")
    seen: dict[str, tuple[str, int]] = {}
    conflicts = []
    for key_node, value_node in zip(table.keys, table.values):
        key, value = key_node.value, ast.literal_eval(value_node)
        if key in seen and seen[key][0] != value:
            conflicts.append(f"Zeile {seen[key][1]} und {key_node.lineno}: {key!r}")
        seen[key] = (value, key_node.lineno)
    assert conflicts == []


# --------------------------------------------------------------------------- Deutsch an t() vorbei


def _context(mod: _Module, node) -> str:
    """Qualifizierter Name der umgebenden Funktion/Klasse; auf Modulebene der
    Name der zugewiesenen Variable (sonst "<module>")."""
    names = []
    cur = mod.parents.get(node)
    top = node
    while cur is not None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.append(cur.name)
        if isinstance(cur, ast.Module):
            break
        top = cur
        cur = mod.parents.get(cur)
    if names:
        return ".".join(reversed(names))
    for name, _value in _assigned(top) if isinstance(top, ast.stmt) else ():
        return name
    return "<module>"


def _is_docstring(mod, node) -> bool:
    return isinstance(mod.parents.get(node), ast.Expr)


def _translated(mod, node) -> bool:
    cur, parent = node, mod.parents.get(node)
    while parent is not None and not isinstance(parent, ast.stmt):
        if isinstance(parent, ast.Call) and _callee_name(parent) in WRAPPERS and parent.args \
                and parent.args[0] is cur:
            return True
        cur, parent = parent, mod.parents.get(parent)
    return False


def _direct_call(mod, node):
    """Der Aufruf, dessen Argument node unmittelbar ist (auch in Listen/
    Tupeln/Verkettungen/.format()), sonst None."""
    cur, parent = node, mod.parents.get(node)
    while isinstance(parent, (ast.List, ast.Tuple, ast.BinOp, ast.JoinedStr, ast.FormattedValue, ast.keyword)) \
            or (isinstance(parent, ast.Attribute) and parent.attr == "format") \
            or (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute)
                and parent.func.attr == "format" and parent.func.value is cur):
        cur, parent = parent, mod.parents.get(parent)
    return parent if isinstance(parent, ast.Call) and cur is not parent.func else None


def _file_logging(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id in _FILE_LOG_HELPERS
    if isinstance(f, ast.Attribute) and f.attr in _FILE_LOGGER_METHODS:
        return "log" in ast.unparse(f.value).lower()
    return False


def _regex(call: ast.Call) -> bool:
    f = call.func
    return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "re"


def _looks_german(text: str) -> bool:
    if len(text.strip()) <= 2 or _KEYLIKE.match(text):
        return False
    return bool(_UMLAUT.search(text) or (" " in text.strip() and _GERMAN_WORD.search(text)))


def _translation_key(text: str) -> bool:
    """Ein Schluessel aus _EN, dessen englischer Text anders ist ("Lauf
    stoppen" -> "Stop run"): roh angezeigt bliebe er deutsch, auch wenn er
    nicht deutsch aussieht."""
    return text in i18n._EN and i18n._EN[text] != text and bool(_HAS_LETTER.search(text))


def _german_literals(modules=None, include_keys=False):
    """(Modul, Knoten, Text, Aufruf) jedes deutsch aussehenden Strings (mit
    include_keys auch jedes _EN-Schluessels), der nicht Docstring,
    Uebersetzer-Argument, Datei-Log oder Regex ist."""
    for mod in MODULES if modules is None else modules:
        if mod.rel == I18N_FILE:
            continue
        for node in ast.walk(mod.tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if isinstance(mod.parents.get(node), ast.JoinedStr):
                    continue
                text = node.value
                key = include_keys and _translation_key(text)
            elif isinstance(node, ast.JoinedStr):
                text = "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
                key = False
            else:
                continue
            if not (key or _looks_german(text)) or _is_docstring(mod, node) or _translated(mod, node):
                continue
            call = _direct_call(mod, node)
            if call is not None and (_file_logging(call) or _regex(call)):
                continue
            yield mod, node, text, call


def _allowed_by(mod, node):
    """Der GERMAN_OK-Eintrag, der diesen String erlaubt (oder None)."""
    context = _context(mod, node)
    for entry in ((mod.rel, "*"), (mod.rel, context)):
        if entry in GERMAN_OK:
            return entry
    for rel, ctx in GERMAN_OK:
        if rel == mod.rel and ctx != "*" and context.startswith(ctx + "."):
            return rel, ctx
    return None


def _allowed(mod, node, call) -> bool:
    return _allowed_by(mod, node) is not None


def test_german_text_outside_t_is_translated_elsewhere_or_explicitly_allowed():
    """Ein deutscher String ohne t() drumherum muss entweder ein Schluessel
    in _EN sein (dann uebersetzt ihn ein t(variable)) oder mit Grund in
    GERMAN_OK stehen."""
    problems = []
    for mod, node, text, call in _german_literals():
        if isinstance(node, ast.Constant) and text in i18n._EN:
            continue
        if _allowed(mod, node, call):
            continue
        problems.append(f"{mod.rel}:{node.lineno} [{_context(mod, node)}]: {text[:90]!r}")
    assert problems == []


def _ui_literal_problems(modules=None) -> list[str]:
    """Deutsch bzw. ein _EN-Schluessel direkt in einem Oberflaechen-Aufruf."""
    problems = []
    for mod, node, text, call in _german_literals(modules, include_keys=True):
        if call is None or _callee_name(call) not in UI_CALLS or _allowed(mod, node, call):
            continue
        problems.append(f"{mod.rel}:{node.lineno} {_callee_name(call)}(): {text[:90]!r}")
    return problems


def test_no_german_text_goes_straight_into_the_user_interface():
    """setText("Fertig"), self._log(f"Prüfe {x}"), QMenu("Löschen …") usw.:
    auch ein Schluessel, der in _EN steht, bleibt so deutsch — er muss durch
    t(). Ein _EN-Schluessel zaehlt hier auch ohne Umlaut und Funktionswort
    (setText("Lauf stoppen"), Review 29.11.2026)."""
    assert _ui_literal_problems() == []


def _raw_key_arguments(modules=None):
    """(Eintrag, Fundstelle) jedes _EN-Schluessels, der direkt an einen
    Aufruf geht, der nicht uebersetzt (und kein Oberflaechen-Aufruf ist —
    die prueft der Test davor)."""
    for mod, node, text, call in _german_literals(modules, include_keys=True):
        if not isinstance(node, ast.Constant) or not _translation_key(text) or call is None:
            continue
        name = _callee_name(call)
        if name is None or name in UI_CALLS or _allowed(mod, node, call):
            continue
        yield (mod.rel, name), f"{mod.rel}:{node.lineno} {name}(): {text[:70]!r}"


def test_translation_keys_go_only_to_callers_that_translate_them():
    """Ein _EN-Schluessel roh an eine Funktion: die muss ihn selbst durch t()
    schicken — sonst steht er deutsch in der Oberflaeche. Erlaubt nur mit
    Grund in KEY_ARGUMENT_OK (ein veralteter Eintrag faellt auf)."""
    found = list(_raw_key_arguments())
    assert sorted(where for entry, where in found if entry not in KEY_ARGUMENT_OK) == []
    assert sorted(set(KEY_ARGUMENT_OK) - {entry for entry, _where in found}) == []


def _ui_name_problems(modules=None) -> list[str]:
    """Ein Oberflaechen-Aufruf mit einem Namen (Konstante, Parameter,
    self.X) als Argument, der zu deutschem Text bzw. einem _EN-Schluessel
    aufgeloest wird — setText(LOGIN_HINT) statt setText(t(LOGIN_HINT))."""
    problems = []
    for mod in MODULES if modules is None else modules:
        if mod.rel == I18N_FILE:
            continue
        for call in ast.walk(mod.tree):
            if not isinstance(call, ast.Call) or _callee_name(call) not in UI_CALLS or _file_logging(call):
                continue
            for arg in [*call.args, *(kw.value for kw in call.keywords)]:
                if not isinstance(arg, (ast.Name, ast.Attribute, ast.Subscript)):
                    continue
                try:
                    values = _strings(arg, mod, call)
                except _Unresolved:
                    continue
                shown = sorted(v for v in values if _looks_german(v) or _translation_key(v))
                if shown and _allowed_by(mod, arg) is None:
                    problems.append(f"{mod.rel}:{call.lineno} {_callee_name(call)}({ast.unparse(arg)}): "
                                    f"{shown[0][:60]!r}")
    return problems


def test_no_untranslated_constant_goes_into_the_user_interface():
    assert _ui_name_problems() == []


def test_every_german_exception_is_still_needed():
    """Kein GERMAN_OK-Eintrag ohne Fund (sonst deckt er spaeter still neuen
    Text zu)."""
    used = {_allowed_by(mod, node) for mod, node, _text, _call in _german_literals()}
    assert sorted(set(GERMAN_OK) - used) == []


def test_sidebar_section_headers_have_english_mappings():
    """_add_section_header(header): die Ueberschriften kommen aus
    main_window._MODULE_SECTION (der Aufruf ist fuer den Scan nicht
    aufloesbar, siehe UNRESOLVED_OK)."""
    mod = next(m for m in MODULES if m.rel == "musicautomate/gui/main_window.py")
    table, = mod.assigns["_MODULE_SECTION"]
    headers = {ast.literal_eval(v) for v in table.values}
    assert headers == {"VERARBEITUNG", "EXPORT", "SPOTIFY"}
    assert sorted(h for h in headers if h not in i18n._EN) == []


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
           ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _calls_t(node) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "t"


def _i18n_import_of_t(node) -> bool:
    """from musicautomate.core.i18n import t (auch relativ: from .i18n import t)."""
    return isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == "i18n" \
        and any(alias.name == "t" and (alias.asname or "t") == "t" for alias in node.names)


def _binds_t(node) -> bool:
    """Bindet node den Namen t im umgebenden Gueltigkeitsbereich (ausser
    durch den Import aus core.i18n)? Zuweisung, del, Schleifen-/with-Ziel,
    "except ... as t", "def t"/"class t", match-Muster, global/nonlocal,
    ein Import eines anderen t."""
    if isinstance(node, ast.Name):
        return node.id == "t" and isinstance(node.ctx, (ast.Store, ast.Del))
    if isinstance(node, ast.ExceptHandler):
        return node.name == "t"
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name == "t"
    if isinstance(node, (ast.MatchAs, ast.MatchStar)):
        return node.name == "t"
    if isinstance(node, ast.MatchMapping):
        return node.rest == "t"
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return "t" in node.names
    if isinstance(node, (ast.Import, ast.ImportFrom)) and not _i18n_import_of_t(node):
        return any((alias.asname or alias.name.split(".")[0]) == "t" for alias in node.names)
    return False


def _scope_nodes(body):
    """Die Knoten eines Gueltigkeitsbereichs ohne die verschachtelten (deren
    Kopf — Name, Standardwerte — gehoert noch dazu)."""
    stack = list(body)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            stack.extend([*node.decorator_list, *node.args.defaults,
                          *(d for d in node.args.kw_defaults if d is not None)])
        elif isinstance(node, ast.ClassDef):
            stack.extend([*node.decorator_list, *node.bases, *(kw.value for kw in node.keywords)])
        elif isinstance(node, ast.Lambda):
            stack.extend([*node.args.defaults, *(d for d in node.args.kw_defaults if d is not None)])
        elif isinstance(node, _COMPREHENSIONS):
            stack.append(node.generators[0].iter)  # der erste iter laeuft aussen
        else:
            stack.extend(ast.iter_child_nodes(node))


def _arg_names(args: ast.arguments) -> set[str]:
    names = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
    names |= {a.arg for a in (args.vararg, args.kwarg) if a is not None}
    return names


def _shadow_problems(modules=None) -> list[str]:
    """Wo t() nicht die Uebersetzung ist: eine Funktion (Lambda,
    Comprehension), die t() ruft und t selbst bindet — UnboundLocalError bzw.
    der falsche Aufruf —, ein lokaler i18n-Import erst NACH einem t(), und
    ein Modul, das t() ruft und t auf Modulebene neu bindet (t = None,
    def t, except ... as t: TypeError/falscher Aufruf in jeder Funktion)."""
    problems = []
    for mod in MODULES if modules is None else modules:
        if mod.rel == I18N_FILE:
            continue
        module_calls = False
        for scope in ast.walk(mod.tree):
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                body = scope.body if isinstance(scope.body, list) else [scope.body]
                binds = "t" in _arg_names(scope.args)
            elif isinstance(scope, _COMPREHENSIONS):
                gens = scope.generators
                body = [*(g.target for g in gens), *(g.iter for g in gens[1:]),
                        *(cond for g in gens for cond in g.ifs),
                        *((scope.key, scope.value) if isinstance(scope, ast.DictComp) else (scope.elt,))]
                binds = False
            else:
                continue
            calls: list[int] = []
            imports: list[int] = []
            for node in _scope_nodes(body):
                if _calls_t(node):
                    calls.append(node.lineno)
                if _binds_t(node):
                    binds = True
                if _i18n_import_of_t(node):
                    imports.append(node.lineno)
            if calls and (binds or (imports and min(calls) < min(imports))):
                name = getattr(scope, "name", type(scope).__name__)
                problems.append(f"{mod.rel}:{scope.lineno} {name}")
        module_binds = []
        for node in ast.walk(mod.tree):
            module_calls = module_calls or _calls_t(node)
            if isinstance(node, ast.Global) and "t" in node.names:  # "global t" in einer Funktion
                module_binds.append(node.lineno)
        for node in _scope_nodes(mod.tree.body):
            if _binds_t(node) and not isinstance(node, (ast.Global, ast.Nonlocal)):
                module_binds.append(node.lineno)
        if module_calls and module_binds:
            problems.append(f"{mod.rel}:{min(module_binds)} <module>: t neu gebunden")
    return problems


def test_no_function_hides_t_behind_a_local_variable():
    """Eine Funktion, die t() ruft und irgendwo "t = ..." (oder eine
    Schleifenvariable t) hat, wirft UnboundLocalError — in bandcamp._parse_page
    hiess die Spielzeit-Zelle t (29.11.2026 beim Uebersetzen gefunden). Ein
    lokales "from ... import t" ist nur erlaubt, wenn kein t() davor steht
    (trash.send_to_trash hatte es in einem spaeteren Zweig). Ebenso: "except
    ... as t", ein verschachteltes "def t", match-Muster, global t und ein
    "t = ..." auf Modulebene (Review 29.11.2026)."""
    assert _shadow_problems() == []


def test_the_german_scan_sees_hard_coded_text():
    """Gegenprobe: der Scan erkennt einen deutschen Text ohne t() an einer
    Oberflaechen-Stelle (sonst liefe er leer)."""
    tree = ast.parse('label.setText("Datei nicht gefunden")\nlabel.setText(t("Datei nicht gefunden"))\n')
    mod = _Module("probe.py", tree)
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            mod.parents[child] = node
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and _looks_german(node.value) and not _translated(mod, node):
            hits.append(_callee_name(_direct_call(mod, node)))
    assert hits == ["setText"]


def _probe(source: str) -> _Module:
    return _index_module("musicautomate/probe.py", source)


def test_the_checks_catch_the_review_probes():
    """Gegenprobe zu den Luecken, die das Review 29.11.2026 mit Proben im
    Quelltext gezeigt hat (alle Tests blieben damals gruen)."""
    # (a) Oberflaechen-Aufrufe, die UI_CALLS nicht kannte
    ui = _probe(
        'from musicautomate.core.i18n import t\n'
        'menu = QMenu("Löschen läuft bereits — bitte warten.")\n'
        'combo.setItemText(0, "Fertig: {found}/{total} Upgrades gefunden")\n'
        'QFileDialog.getExistingDirectory(self, "Zielordner")\n'
        'QListWidgetItem("Papierkorb-Fehler bei {name}")\n'
        'panel.append_log("App", "Löschen läuft bereits — bitte warten.")\n'
        # (b) ein _EN-Schluessel ohne Umlaut und Funktionswort
        'button.setText("Lauf stoppen")\n'
        'ok.setText(t("Lauf stoppen"))\n'
    )
    found = [line.split(" ")[1] for line in _ui_literal_problems([ui])]
    assert found == ["QMenu():", "setItemText():", "getExistingDirectory():", "QListWidgetItem():",
                     "append_log():", "setText():"], found
    # (c) eine Konstante ohne t() in der Oberflaeche
    names = _probe(
        'from musicautomate.core.i18n import t\n'
        'LOGIN_HINT = "Spotify-Login nötig — bitte anmelden"\n'
        'label.setText(LOGIN_HINT)\n'
        'label.setText(t(LOGIN_HINT))\n'
    )
    assert [p.split(" ")[1] for p in _ui_name_problems([names])] == ["setText(LOGIN_HINT):"]
    # Ein _EN-Schluessel roh an eine fremde Funktion
    keys = _probe('helper("Lauf stoppen")\nhelper(t("Lauf stoppen"))\n')
    assert [where for _entry, where in _raw_key_arguments([keys])] == \
        ["musicautomate/probe.py:1 helper(): 'Lauf stoppen'"]
    # (d) t verdeckt: except-Name, verschachteltes def, match, global, Modulebene
    shadows = {
        "except": "def f():\n    try:\n        pass\n    except Exception as t:\n        pass\n    return t('x')\n",
        "nested def": "def f():\n    def t():\n        return 1\n    return t('x')\n",
        "match": "def f(v):\n    match v:\n        case [t]:\n            pass\n    return t('x')\n",
        "global": "def f():\n    global t\n    t = None\n\ndef g():\n    return t('x')\n",
        "module": "from musicautomate.core.i18n import t\nt = None\n\ndef f():\n    return t('x')\n",
        "comprehension": "def f(rows):\n    return [t('x') for t in rows]\n",
        "late import": "def f():\n    a = t('x')\n    from musicautomate.core.i18n import t\n    return a\n",
    }
    for kind, source in shadows.items():
        assert _shadow_problems([_probe(source)]), kind
    fine = "from musicautomate.core.i18n import t\n\ndef f(rows):\n    return [t(r) for r in rows]\n"
    assert _shadow_problems([_probe(fine)]) == []
    # (e) positionelle Felder, (f) eine einzelne "{" im englischen Wert
    assert _placeholder_problems({"Lade {} Probedateien": "Loading test files"})
    assert _placeholder_problems({"Probe {n} fertig": "Probe {n} done {"})
    assert _placeholder_problems({"Probe {n!r} fertig": "Probe {n} done"})
    assert _placeholder_problems({"Lade {} von {n}": "Loading {} of {n}", "{{x}} {n}": "{{x}} {n}"}) == []
