"""Versionsangabe der App: EINE Stelle, beide Layouts zeigen sie.

Anlass (01.12.2026): Die Versionsnummer soll mit jeder Aenderung gepflegt werden. Bis
dahin stand "Version 1.7" als fester Text an drei Stellen (zweimal in
gui/main_window.py, einmal in core/i18n.py) und war seit dem 27.05.2026 nie
erhoeht worden. Jetzt fuehrt musicautomate/__init__.py die Nummer
(__version__), und das Hauptfenster baut seine Anzeige daraus.
"""

import re
import unittest
from pathlib import Path

import musicautomate

ROOT = Path(musicautomate.__file__).resolve().parent


class TestVersion(unittest.TestCase):
    def test_version_steht_im_paket(self):
        self.assertRegex(musicautomate.__version__, r"^\d+\.\d+(\.\d+)?$")
        self.assertEqual(musicautomate.__version__, "1.23")

    def test_hauptfenster_baut_die_anzeige_aus_der_paket_version(self):
        """Beide Layouts (Seitenleiste und Leiste oben) nehmen dieselbe Quelle;
        im Quelltext steht keine feste Versionsnummer mehr."""
        src = (ROOT / "gui" / "main_window.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r'"Version \d')
        self.assertEqual(src.count("QLabel(version_text())"), 2)
        from musicautomate.gui.main_window import version_text
        self.assertEqual(version_text(), "Version " + musicautomate.__version__)

    def test_keine_alte_nummer_in_den_uebersetzungen(self):
        src = (ROOT / "core" / "i18n.py").read_text(encoding="utf-8")
        self.assertNotIn('"Version 1.7"', src)


if __name__ == "__main__":
    unittest.main()
