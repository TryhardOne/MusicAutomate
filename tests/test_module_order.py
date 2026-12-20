"""Reihenfolge der Module in der Navigation (12.11.2026).

Die Module (Tabs oben bzw. Seitenleiste) lassen sich in den Einstellungen
umsortieren; gespeichert wird die Reihenfolge als Liste stabiler Keys im
Config-Key ``module_order``. Standard seit 12.11.2026: Extended Finder,
Downloader, Artist Watcher, Genre, Cover, MP3Gain, Export — der Arbeitsablauf
von links nach rechts; seit 29.11.2026 folgt Auto-Cue direkt auf Export. Das
erste Modul ist zugleich die Startseite.

Neue Module in einer gespeicherten Reihenfolge (AnchorTests): Auto-Cue
erscheint hinter seinem Anker Export (NEW_MODULE_ANCHORS) — auch in der
vorhandenen Config des Nutzers —, eine gespeicherte Stelle gilt.

Hier der Qt-freie Kern (core/module_order.py): Normalisierung einer
gespeicherten Liste und der Config-Zugriff.
Lauf: python -m pytest tests/test_module_order.py
"""

import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.core import module_order as mo


class NormalizeTests(unittest.TestCase):
    def test_default_order_is_the_workflow(self):
        self.assertEqual(
            list(mo.DEFAULT_MODULE_ORDER),
            ["finder", "download", "watcher", "genre", "cover", "mp3gain", "export", "autocue"],
        )

    def test_default_covers_every_module_exactly_once(self):
        self.assertEqual(sorted(mo.DEFAULT_MODULE_ORDER), sorted(mo.MODULE_KEYS))
        self.assertEqual(len(set(mo.MODULE_KEYS)), len(mo.MODULE_KEYS))

    def test_valid_order_is_kept(self):
        order = ["genre", "cover", "mp3gain", "export", "autocue", "download", "finder", "watcher"]
        self.assertEqual(mo.normalize_module_order(order), order)

    def test_returns_a_fresh_list(self):
        order = ["genre", "cover", "mp3gain", "export", "autocue", "download", "finder", "watcher"]
        result = mo.normalize_module_order(order)
        self.assertIsNot(result, order)
        result.reverse()
        self.assertEqual(order[0], "genre")
        self.assertEqual(mo.normalize_module_order(None)[0], "finder")

    def test_missing_modules_follow_their_anchor_or_are_appended_in_default_order(self):
        # z.B. eine aeltere Config, die ein spaeter hinzugekommenes Modul nicht
        # kennt: Auto-Cue hinter Export (Anker), der Rest hinten an.
        self.assertEqual(
            mo.normalize_module_order(["export", "genre"]),
            ["export", "autocue", "genre", "finder", "download", "watcher", "cover", "mp3gain"],
        )

    def test_unknown_keys_and_duplicates_are_dropped(self):
        self.assertEqual(
            mo.normalize_module_order(
                ["cover", "settings", "cover", "gibtsnicht", 7, None, "genre"]),
            ["cover", "genre", "finder", "download", "watcher", "mp3gain", "export", "autocue"],
        )

    def test_keys_are_matched_case_insensitively_and_trimmed(self):
        # Auto-Cue fehlt der Liste und steht dann hinter seinem Anker Export.
        self.assertEqual(mo.normalize_module_order([" Export ", "GENRE"])[:3], ["export", "autocue", "genre"])

    def test_garbage_falls_back_to_default(self):
        for value in (None, "", "finder,download", 5, {}, {"genre": 1}, [], ()):
            with self.subTest(value=value):
                self.assertEqual(mo.normalize_module_order(value), list(mo.DEFAULT_MODULE_ORDER))

    def test_tuple_is_accepted(self):
        self.assertEqual(mo.normalize_module_order(("watcher", "finder"))[:2], ["watcher", "finder"])


class AnchorTests(unittest.TestCase):
    """Ein neues Modul erscheint in einer gespeicherten Reihenfolge hinter
    seinem Anker (NEW_MODULE_ANCHORS), nicht ganz am Ende."""

    OLD_DEFAULT = ["finder", "download", "watcher", "genre", "cover", "mp3gain", "export"]
    LEGACY = ["genre", "cover", "mp3gain", "export", "download", "finder", "watcher"]

    def test_auto_cue_is_anchored_to_export(self):
        self.assertEqual(mo.NEW_MODULE_ANCHORS, {"autocue": "export"})
        for key, anchor in mo.NEW_MODULE_ANCHORS.items():
            self.assertIn(key, mo.MODULE_KEYS)
            self.assertIn(anchor, mo.MODULE_KEYS)
            self.assertNotEqual(key, anchor)

    def test_the_old_seven_key_default_gets_auto_cue_after_export(self):
        # Die Config des Nutzers (vor dem Modul Auto-Cue gespeichert).
        self.assertEqual(mo.normalize_module_order(self.OLD_DEFAULT), list(mo.DEFAULT_MODULE_ORDER))

    def test_the_legacy_order_gets_auto_cue_after_export_not_at_the_end(self):
        self.assertEqual(
            mo.normalize_module_order(self.LEGACY),
            ["genre", "cover", "mp3gain", "export", "autocue", "download", "finder", "watcher"],
        )

    def test_a_stored_place_of_auto_cue_is_respected(self):
        first = ["autocue", "finder", "download", "watcher", "genre", "cover", "mp3gain", "export"]
        self.assertEqual(mo.normalize_module_order(first), first)
        self.assertEqual(
            mo.normalize_module_order(["autocue", "genre"]),
            ["autocue", "genre", "finder", "download", "watcher", "cover", "mp3gain", "export"],
        )

    def test_without_export_in_the_stored_list_auto_cue_goes_to_the_end(self):
        # Export fehlt der rohen Liste: kein Anker, beide in Standard-Reihenfolge hinten an.
        self.assertEqual(
            mo.normalize_module_order(["genre", "finder"]),
            ["genre", "finder", "download", "watcher", "cover", "mp3gain", "export", "autocue"],
        )

    def test_anchor_matching_is_case_insensitive_like_the_keys(self):
        self.assertEqual(mo.normalize_module_order([" EXPORT ", "genre"])[:3], ["export", "autocue", "genre"])

    def test_several_modules_on_one_anchor_keep_the_default_order(self):
        with mock.patch.object(mo, "MODULE_KEYS", mo.MODULE_KEYS + ("neu",)), \
                mock.patch.object(mo, "DEFAULT_MODULE_ORDER", mo.DEFAULT_MODULE_ORDER + ("neu",)), \
                mock.patch.dict(mo.NEW_MODULE_ANCHORS, {"neu": "export"}):
            self.assertEqual(
                mo.normalize_module_order(["export", "genre"]),
                ["export", "autocue", "neu", "genre", "finder", "download", "watcher", "cover", "mp3gain"],
            )


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._file = pathlib.Path(self._tmp.name) / "config.json"
        for p in (
            mock.patch.object(config_mod, "CONFIG_FILE", self._file),
            mock.patch.object(config_mod, "_keyring", return_value=None),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset_singleton)
        self._reset_singleton()

    @staticmethod
    def _reset_singleton():
        config_mod.Config._instance = None
        config_mod.Config._data = {}

    def test_defaults_contain_the_new_order(self):
        self.assertEqual(config_mod.DEFAULTS["module_order"], list(mo.DEFAULT_MODULE_ORDER))

    def test_fresh_config_gets_the_default_order(self):
        self.assertEqual(mo.configured_module_order(), list(mo.DEFAULT_MODULE_ORDER))

    def test_existing_config_without_the_key_gets_the_default(self):
        self._file.write_text('{"language": "de"}', encoding="utf-8")
        self.assertEqual(mo.configured_module_order(), list(mo.DEFAULT_MODULE_ORDER))

    def test_saved_order_is_read_back_normalized(self):
        self._file.write_text(
            '{"module_order": ["genre", "kaputt", "genre", "export"]}', encoding="utf-8")
        self.assertEqual(
            mo.configured_module_order(),
            ["genre", "export", "autocue", "finder", "download", "watcher", "cover", "mp3gain"],
        )

    def test_broken_value_in_config_falls_back(self):
        self._file.write_text('{"module_order": "genre"}', encoding="utf-8")
        self.assertEqual(mo.configured_module_order(), list(mo.DEFAULT_MODULE_ORDER))

    def test_save_module_order_persists_normalized_and_returns_it(self):
        saved = mo.save_module_order(["export", "export", "genre"])
        self.assertEqual(saved[:3], ["export", "autocue", "genre"])
        self._reset_singleton()
        self.assertEqual(mo.configured_module_order(), saved)

    def test_default_list_is_not_shared_with_the_config_data(self):
        """Config fuellt fehlende Keys aus DEFAULTS — eine geteilte Liste
        liesse eine In-place-Aenderung den Default selbst verbiegen."""
        cfg = config_mod.Config()
        cfg.get("module_order").append("kaputt")
        self.assertEqual(config_mod.DEFAULTS["module_order"], list(mo.DEFAULT_MODULE_ORDER))

    def test_a_stored_seven_key_order_reads_back_with_auto_cue_after_export(self):
        """Die config.json des Nutzers vor dem Modul: keine Migration noetig,
        das Lesen setzt Auto-Cue hinter Export."""
        self._file.write_text(
            '{"module_order": ["finder", "download", "watcher", "genre", "cover", "mp3gain", "export"]}',
            encoding="utf-8")
        self.assertEqual(mo.configured_module_order(), list(mo.DEFAULT_MODULE_ORDER))

    def test_start_module_is_the_first_of_the_order(self):
        self.assertEqual(mo.start_module_key(), "finder")
        mo.save_module_order(["mp3gain"])
        self.assertEqual(mo.start_module_key(), "mp3gain")


if __name__ == "__main__":
    unittest.main()
