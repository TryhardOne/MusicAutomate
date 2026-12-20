"""Config/Zotify-Config: Fixes (Audit 2026-08-31).

- config.py:206: python_path-Auto-Detection nahm shutil.which("python")
  (auf Win11 oft der Microsoft-Store-Stub) und persistierte ihn — obwohl
  der Kommentar "Default leer -> exporter nutzt sys.executable" sagt.
- config.py:275: Config.save() lief ohne Lock — parallele Writer
  (resolve_executable_path aus bis zu 4 Selenium-Worker-Threads)
  konnten sich die Temp-Datei zerschreiben.
- zotify_config.py:72: `or 55` machte aus der legitimen Einstellung 0
  ("keine Pause") still 55.
"""

import threading
import unittest
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.core import zotify_config as zc_mod


class _FakeCfg:
    def __init__(self, data=None):
        self._d = dict(data or {})
        self.writes = []

    def get(self, key, default=None):
        return self._d.get(key, default)

    def __getitem__(self, key):
        return self._d.get(key, "")

    def __setitem__(self, key, value):
        self.writes.append((key, value))

    def save(self):
        self.writes.append(("save", None))


class TestPythonPathDetection(unittest.TestCase):
    def test_python_path_wird_nicht_autodetektiert_oder_persistiert(self):
        fake = _FakeCfg()
        with mock.patch.object(config_mod, "Config", return_value=fake):
            found = config_mod.resolve_executable_path("python_path")
        self.assertIsNone(found)
        self.assertEqual(fake.writes, [])


class TestSaveLock(unittest.TestCase):
    def test_save_serialisiert_ueber_lock(self):
        acquired = []
        real_lock = config_mod._SAVE_LOCK

        class _Spy:
            def __enter__(self):
                acquired.append(True)
                return real_lock.__enter__()

            def __exit__(self, *a):
                return real_lock.__exit__(*a)

        cfg = object.__new__(config_mod.Config)
        cfg._data = {"x": 1}
        import pathlib, tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with mock.patch.object(config_mod, "_SAVE_LOCK", _Spy()), \
             mock.patch.object(config_mod, "CONFIG_FILE",
                               pathlib.Path(tmp.name) / "config.json"), \
             mock.patch.object(config_mod, "_keyring", return_value=None):
            cfg.save()
        self.assertTrue(acquired)


class TestBulkWaitZero(unittest.TestCase):
    def test_null_bleibt_null(self):
        with mock.patch.object(zc_mod, "Config",
                               return_value=_FakeCfg({"zotify_bulk_wait_time": 0,
                                                      "music_dir": "N:/Music"})):
            data = zc_mod.build_zotify_config()
        self.assertEqual(data["BULK_WAIT_TIME"], "0")

    def test_none_faellt_auf_default(self):
        with mock.patch.object(zc_mod, "Config",
                               return_value=_FakeCfg({"music_dir": "N:/Music"})):
            data = zc_mod.build_zotify_config()
        self.assertEqual(data["BULK_WAIT_TIME"], "55")


if __name__ == "__main__":
    unittest.main()
