"""Beatport-Theme: Farbverlaeufe als Einstellung (Lieferung 05.09.2026, 22:02).

Drei Stufen (kräftig / dezent / aus) ueber __G_*__-Platzhalter im Beatport-QSS
(styles.GRADIENT_ROLES), Default 'kräftig'. Einstellungen > Darstellung >
Farbverläufe ist eine QComboBox, gespeichert unter dem Config-Key ui_gradients
und live angewendet wie die Schriftgroessen (_reapply_theme).

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_gradient_setting.py
"""

import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pathlib
import re
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.gui import styles


class _IsolatedConfig(unittest.TestCase):
    """Config-Singleton auf eine leere Temp-Datei umbiegen (kein Keyring)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_file = pathlib.Path(self._tmp.name) / "config.json"
        self._patches = [
            mock.patch.object(config_mod, "CONFIG_FILE", self.cfg_file),
            mock.patch.object(config_mod, "_keyring", return_value=None),
        ]
        for p in self._patches:
            p.start()
        self._reset_singleton()

    def tearDown(self):
        self._reset_singleton()
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    @staticmethod
    def _reset_singleton():
        # _data ist ein Klassen-Dict: existiert beim Laden noch keine Datei,
        # schreibt die Instanz in genau dieses geteilte Dict — ohne Reset
        # saehe der naechste Test die Werte des vorigen.
        config_mod.Config._instance = None
        config_mod.Config._data = {}


class GradientLevelsTests(unittest.TestCase):
    def test_default_is_kraeftig_everywhere(self):
        self.assertEqual(styles.ACTIVE_GRADIENTS, "kräftig")
        self.assertEqual(styles.GRADIENT_CHOICES[0][0], "kräftig")
        self.assertEqual(config_mod.DEFAULTS["ui_gradients"], "kräftig")
        self.assertEqual([k for k, _ in styles.GRADIENT_CHOICES], list(styles.GRADIENT_ROLES))

    def test_every_level_resolves_all_placeholders(self):
        for level in styles.GRADIENT_ROLES:
            css = styles.build_theme(theme="beatport", gradients=level)
            self.assertEqual(re.findall(r"__G_[A-Z_]+__", css), [], level)
            self.assertEqual(re.findall(r"__[A-Z_]+__", css), [], level)

    def test_levels_differ_in_gradient_intensity(self):
        counts = {lvl: styles.build_theme(theme="beatport", gradients=lvl).count("qlineargradient")
                  for lvl in ("kräftig", "dezent", "aus")}
        self.assertEqual(counts["aus"], 0, "'aus' muss flach sein")
        self.assertGreater(counts["dezent"], 0)
        self.assertGreaterEqual(counts["kräftig"], counts["dezent"])

    def test_unknown_level_falls_back_to_default(self):
        self.assertEqual(
            styles.build_theme(theme="beatport", gradients="quatsch"),
            styles.build_theme(theme="beatport", gradients=styles.ACTIVE_GRADIENTS),
        )

    def test_other_themes_carry_no_placeholders(self):
        for theme in ("clean", "classic"):
            css = styles.build_theme(theme=theme, gradients="aus")
            self.assertEqual(re.findall(r"__[A-Z_]+__", css), [], theme)


class ThemedStylesheetHonoursConfigTests(_IsolatedConfig):
    def test_config_level_is_applied(self):
        cfg = config_mod.Config()
        cfg["ui_gradients"] = "aus"
        self.assertEqual(styles.themed_stylesheet().count("qlineargradient"), 0)
        cfg["ui_gradients"] = "kräftig"
        self.assertGreater(styles.themed_stylesheet().count("qlineargradient"), 0)

    def test_missing_key_uses_default(self):
        cfg = config_mod.Config()
        self.assertEqual(cfg.get("ui_gradients"), "kräftig")
        self.assertEqual(styles.themed_stylesheet(), styles.build_theme(
            {k: cfg.get(k, v) for k, v in styles.FONT_DEFAULTS.items()}, gradients="kräftig"))


try:
    from PySide6.QtWidgets import QApplication, QComboBox
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class SettingsPageGradientComboTests(_IsolatedConfig):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self):
        from musicautomate.gui.pages.settings_page import SettingsPage
        page = SettingsPage()
        self.addCleanup(lambda: (page.setParent(None), page.deleteLater()))
        return page

    def test_combo_exists_with_three_levels_default_kraeftig(self):
        page = self._page()
        combo = page._inputs.get("ui_gradients")
        self.assertIsInstance(combo, QComboBox)
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], ["kräftig", "dezent", "aus"])
        self.assertEqual(combo.currentData(), "kräftig")

    def test_changing_combo_saves_key_and_reapplies_theme(self):
        page = self._page()
        applied = []
        page._reapply_theme = lambda: applied.append(True)
        combo = page._inputs["ui_gradients"]
        combo.setCurrentIndex(combo.findData("aus"))
        self.assertEqual(applied, [True], "Theme muss live neu angewendet werden")
        saved = json.loads(self.cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(saved.get("ui_gradients"), "aus")

    def test_saved_level_is_preselected_on_load(self):
        cfg = config_mod.Config()
        cfg["ui_gradients"] = "dezent"
        cfg.save()
        page = self._page()
        self.assertEqual(page._inputs["ui_gradients"].currentData(), "dezent")


if __name__ == "__main__":
    unittest.main()
