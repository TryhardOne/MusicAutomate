"""Audit 30.11.2026, core/zotify_config.py:216: unseed_song_archive
und purge_song_archive_entries schrieben das zotify-Song-Archiv mit 'r+' +
truncate direkt um. Ein Abbruch mitten im Schreiben (Worker-terminate beim
Schliessen) hinterliess ein Archiv mit halb ueberschriebenem, doppeltem Ende.
"""

import builtins
import os
import tempfile
import unittest
from unittest import mock

from musicautomate.core import zotify_config as zc


class _Abgewuergt(BaseException):
    """Steht fuer QThread.terminate() mitten im Schreiben."""


class _HalbSchreiber:
    """Datei-Proxy: schreibt die Haelfte und bricht dann ab."""

    def __init__(self, f):
        self._f = f

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._f.close()
        return False

    def write(self, text):
        self._f.write(text[: len(text) // 2])
        self._f.flush()
        raise _Abgewuergt()

    def writelines(self, lines):
        self.write("".join(lines))

    def __getattr__(self, name):
        return getattr(self._f, name)


def _open_mit_abbruch(path, mode="r", *args, **kwargs):
    f = builtins.open(path, mode, *args, **kwargs)
    if any(c in mode for c in "wa+"):
        return _HalbSchreiber(f)
    return f


def _line(track_id, stamp="2026-09-06 21:56:56"):
    return "\t".join((track_id, stamp, "Artist", "Name", r"C:\music\Artist - Name.mp3")) + "\n"


class ArchivAtomarTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.archive = os.path.join(self._tmp.name, ".song_archive")
        lines = [_line(f"id_{i:03d}") for i in range(40)]
        lines.insert(5, _line("id_seed", f"2026-09-06 {zc._MA_SEED_MARKER}"))
        lines.insert(20, _line("id_bad"))
        self.original = "".join(lines)
        with open(self.archive, "w", encoding="utf-8", newline="") as f:
            f.write(self.original)

    def tearDown(self):
        self._tmp.cleanup()

    def _inhalt(self):
        with open(self.archive, encoding="utf-8", newline="") as f:
            return f.read()

    def test_purge_abbruch_beim_schreiben_laesst_archiv_heil(self):
        """Audit 30.11.2026, core/zotify_config.py:216 — vorher blieb nach
        einem Abbruch im Schreiben ein halb ueberschriebenes Archiv zurueck."""
        with mock.patch.object(zc, "open", _open_mit_abbruch, create=True):
            with self.assertRaises(_Abgewuergt):
                zc.purge_song_archive_entries(ids=["id_bad"], archive_path=self.archive)
        self.assertEqual(self._inhalt(), self.original)

    def test_unseed_abbruch_beim_schreiben_laesst_archiv_heil(self):
        """Audit 30.11.2026, core/zotify_config.py:216 — dasselbe fuer das
        Entfernen der Library-Duplikat-Seeds."""
        with mock.patch.object(zc, "open", _open_mit_abbruch, create=True):
            with self.assertRaises(_Abgewuergt):
                zc.unseed_song_archive(archive_path=self.archive)
        self.assertEqual(self._inhalt(), self.original)

    def test_purge_ohne_abbruch_schreibt_und_hinterlaesst_keine_temp(self):
        """Audit 30.11.2026, core/zotify_config.py:216 — der atomare Weg
        liefert dasselbe Ergebnis wie vorher und raeumt seine Temp-Datei weg."""
        n = zc.purge_song_archive_entries(ids=["id_bad"], archive_path=self.archive)
        self.assertEqual(n, 1)
        self.assertEqual(self._inhalt(), self.original.replace(_line("id_bad"), ""))
        self.assertEqual(sorted(os.listdir(self._tmp.name)), [".song_archive"])
        self.assertEqual(zc.unseed_song_archive(archive_path=self.archive), 1)
        self.assertNotIn("id_seed", self._inhalt())
        self.assertEqual(sorted(os.listdir(self._tmp.name)), [".song_archive"])


if __name__ == "__main__":
    unittest.main()
