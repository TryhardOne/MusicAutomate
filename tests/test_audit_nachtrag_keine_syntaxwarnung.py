"""Audit 04.12.2026, Nachtrag vom 05.12.2026: keine
Python-Datei der App oder der Tests loest beim
Uebersetzen eine SyntaxWarning aus.

Anlass: ein Docstring des Audits nannte eine Zeichenklasse mit Rueckstrich
(Rueckstrich + 'W') in einem nicht rohen String. Python meldet dafuer heute
nur 'invalid escape sequence' als Warnung und kuendigt an, dass daraus ein
Syntaxfehler wird. Die Suite lief gruen; in der Ergebniszeile stand nur
'1 warning', der Text der Warnung wird nicht gespeichert.

Absicht: jede .py-Datei unter musicautomate/ und tests/ uebersetzt sich,
wenn SyntaxWarning als Fehler gilt. Das faengt auch 'is' mit einem Literal
und aehnliche Meldungen, bevor eine neue Python-Version sie zum Fehler macht.
"""

import pathlib
import unittest
import warnings

ROOT = pathlib.Path(__file__).resolve().parent.parent
ORDNER = ("musicautomate", "tests")


class TestKeineSyntaxWarnung(unittest.TestCase):

    def test_jede_datei_uebersetzt_ohne_warnung(self):
        dateien = [p for ordner in ORDNER for p in sorted((ROOT / ordner).rglob("*.py"))]
        self.assertGreater(len(dateien), 50, "Quellbaum nicht gefunden")
        funde = []
        for pfad in dateien:
            with warnings.catch_warnings():
                warnings.simplefilter("error", SyntaxWarning)
                try:
                    compile(pfad.read_bytes(), str(pfad), "exec", dont_inherit=True)
                except (SyntaxWarning, SyntaxError) as fehler:
                    funde.append(f"{pfad.relative_to(ROOT)}: {fehler}")
        self.assertEqual(funde, [])


if __name__ == "__main__":
    unittest.main()
