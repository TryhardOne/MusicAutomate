"""write_zotify_config: gesteuerte Keys auch in bestehender Config nachziehen.

Audit 2026-08-30: Bei vorhandener config.json wurde nur
BULK_WAIT_TIME synchronisiert — ROOT_PATH/OUTPUT/SONG_ARCHIVE_LOCATION
etc. blieben eingefroren. Aenderte sich music_dir (oder hatte zotify
seine eigene Default-Config angelegt), lud zotify still in den ALTEN
Ordner und der Downloader fand keine neuen Dateien.

Fix: alle von MusicAutomate kontrollierten Keys werden nachgezogen;
manuell ergaenzte Fremd-Keys bleiben erhalten.
"""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from musicautomate.core import zotify_config as zc_mod


class _FakeConfig:
    def __init__(self, music_dir):
        self._d = {"music_dir": music_dir, "zotify_bulk_wait_time": 42}

    def get(self, key, default=None):
        return self._d.get(key, default)


class TestConfigSync(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.appdata = pathlib.Path(self._tmp.name)
        self.target = self.appdata / "config.json"
        self._patches = [
            mock.patch.object(zc_mod, "zotify_config_path", lambda: self.target),
            mock.patch.object(zc_mod, "_zotify_appdata_dir", lambda: self.appdata),
            mock.patch.object(zc_mod, "Config", lambda: _FakeConfig("X:/NeuerPfad")),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()

    def test_bestehende_config_wird_nachgezogen(self):
        self.target.write_text(json.dumps({
            "ROOT_PATH": "C:/AlterPfad",
            "OUTPUT": "{song_name}",
            "BULK_WAIT_TIME": "55",
            "MD_ALLGENRES": "True",
        }), encoding="utf-8")
        zc_mod.write_zotify_config()
        data = json.loads(self.target.read_text(encoding="utf-8"))
        self.assertEqual(data["ROOT_PATH"], "X:/NeuerPfad")
        self.assertEqual(data["OUTPUT"], "{artists} - {song_name}")
        self.assertEqual(data["BULK_WAIT_TIME"], "42")
        self.assertEqual(data["SONG_ARCHIVE_LOCATION"], str(self.appdata))
        # Manuell ergaenzte Fremd-Keys bleiben erhalten.
        self.assertEqual(data["MD_ALLGENRES"], "True")

    def test_fehlende_config_wird_angelegt(self):
        zc_mod.write_zotify_config()
        data = json.loads(self.target.read_text(encoding="utf-8"))
        self.assertEqual(data["ROOT_PATH"], "X:/NeuerPfad")


if __name__ == "__main__":
    unittest.main()
