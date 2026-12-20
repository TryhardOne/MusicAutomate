"""Audit 04.12.2026, WS-02: Fremdpakete der App fehlen auf der Erlaubnisliste
des Startprogramms (bootstrap._ALLOWED_MODULES).

Anlass: `ddgs` (importiert in shops/hypeddit.py und shops/bandcamp.py) stand
nicht auf der Liste. Auf einem frischen Rechner endete der erste Finder-Lauf mit
"Modul 'ddgs' ist nicht in der Autoinstall-Allowlist", obwohl das README
verspricht, dass nichts von Hand zu installieren ist.
Ursache: Die Liste entstand am 31.08.2026, die Websuche kam spaeter dazu; nichts
hielt Liste und Importe zusammen.
Absicht: Dieser Test sammelt per ast ALLE Importe (auch die in Funktionen und
die Zeichenketten-Importe ueber importlib.import_module, z.B. das nur unter
Windows geladene pythoncom) unter musicautomate/, in start.pyw und
convert_to_mp3.py ein; jeder Fremdname muss auf der Liste stehen.
"""

import ast
import re
import sys
import unittest
from pathlib import Path

from musicautomate import bootstrap as bs_mod
from musicautomate.core import genre_setup

ROOT = Path(__file__).resolve().parent.parent
# Das Klang-Modell laeuft nur als eigener Prozess; seine grossen Pakete (torch:
# mehrere GB, je nach Grafikkarte eine andere Fassung) installiert der Assistent
# 'Klang-Modell einrichten', nie still das Startprogramm.
SOUND_FOLDER = ROOT / "musicautomate" / "genre_sound"
SOUND_PACKAGES = {re.split(r"[<>=]", r, maxsplit=1)[0] for r in genre_setup.REQUIREMENTS}


def _source_files():
    files = sorted((ROOT / "musicautomate").rglob("*.py"))
    files += [ROOT / "start.pyw", ROOT / "convert_to_mp3.py"]
    return [f for f in files if f.is_file()]


def _imported_names(tree):
    """Absolute Modulnamen aller import-Anweisungen und aller
    importlib.import_module("<literal>")-Aufrufe im Baum."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                yield node.module
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if (name == "import_module" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                    and not node.args[0].value.startswith(".")):
                yield node.args[0].value


def _own_top_level_names():
    """Eigene Module: das Paket selbst und Dateien direkt im Repo-Wurzelordner."""
    names = {"musicautomate"}
    names.update(p.stem for p in ROOT.glob("*.py"))
    names.update(p.stem for p in ROOT.glob("*.pyw"))
    return names


def third_party_imports():
    own = _own_top_level_names()
    found: dict[str, set[str]] = {}
    for path in _source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for mod in _imported_names(tree):
            top = mod.split(".", 1)[0]
            if top in sys.stdlib_module_names or top in own:
                continue
            found.setdefault(top, set()).add(str(path.relative_to(ROOT)))
    return found


class TestAllowlistDecktAlleImporte(unittest.TestCase):
    def test_jeder_fremdimport_steht_auf_der_erlaubnisliste(self):
        """Jedes Fremdpaket, das die App importiert, muss der Bootstrap
        nachinstallieren duerfen (Audit 04.12.2026, WS-02: ddgs fehlte)."""
        missing = {
            top: sorted(paths) for top, paths in third_party_imports().items()
            if top not in bs_mod._ALLOWED_MODULES
        }
        for top in SOUND_PACKAGES & set(missing):
            missing[top] = [p for p in missing[top] if SOUND_FOLDER not in (ROOT / p).parents]
        missing = {top: paths for top, paths in missing.items() if paths}
        self.assertEqual(missing, {}, "Fremdimporte ohne Eintrag in bootstrap._ALLOWED_MODULES")

    def test_sammler_findet_die_bekannten_fremdpakete(self):
        """Gegenprobe: der Sammler sieht wirklich etwas (sonst waere der Test
        oben trivial gruen) - auch den Windows-Import pythoncom, der nur als
        Zeichenkette in core/trash.py steht."""
        found = third_party_imports()
        for top in ("ddgs", "PySide6", "requests", "selenium", "send2trash", "pythoncom"):
            self.assertIn(top, found)
        self.assertNotIn("os", found)
        self.assertNotIn("musicautomate", found)

    def test_ddgs_wird_unter_eigenem_namen_installiert(self):
        """PyPI-Name = Modulname: kein Eintrag in _MODULE_TO_PIP_NAME noetig."""
        self.assertEqual(bs_mod._resolve_pip_name("ddgs"), "ddgs")


if __name__ == "__main__":
    unittest.main()
