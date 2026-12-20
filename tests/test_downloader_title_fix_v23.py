"""Downloader._fix_title_tags: Titel-Fix nach zotify muss ID3v2.3 schreiben.

Der Fix ('Song - Extended Mix' -> 'Song (Extended Mix)') speicherte mit
mutagen-Default (v2.4) und brach damit das projektweite v2.3-Invariant, das
Cover- und Genre-Modul ueberall erzwingen.

Lauf: py -m pytest tests/test_downloader_title_fix_v23.py
"""

import tempfile
import unittest
from pathlib import Path

import mutagen.id3

from musicautomate.core.downloader import Downloader


def _dl():
    d = Downloader.__new__(Downloader)
    d._log = lambda *a, **k: None
    return d


class FixTitleTagsV23Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def _mp3_with_title(self, title: str, v2_version: int) -> Path:
        p = self.dir / "Artist - Song (Extended Mix).mp3"
        p.write_bytes(b"")
        tags = mutagen.id3.ID3()
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[title])
        tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=["Artist"])
        tags.save(str(p), v2_version=v2_version)
        return p

    def test_fix_converts_title_and_writes_v23(self):
        p = self._mp3_with_title("Song - Extended Mix", v2_version=4)
        _dl()._fix_title_tags(only={str(p)})
        tags = mutagen.id3.ID3(str(p))
        self.assertEqual(list(tags["TIT2"].text), ["Song (Extended Mix)"])
        self.assertEqual(list(tags["TPE1"].text), ["Artist"])
        self.assertEqual(tags.version[:2], (2, 3))

    def test_unchanged_title_is_not_rewritten(self):
        p = self._mp3_with_title("Song (Extended Mix)", v2_version=4)
        before = p.read_bytes()
        _dl()._fix_title_tags(only={str(p)})
        self.assertEqual(p.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
