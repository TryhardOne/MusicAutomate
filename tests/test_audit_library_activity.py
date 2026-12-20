"""Audit 30.11.2026, Bereich library: Ablage des Artist-Trackers.

core/artist_activity.py:204: Fehlte music_dir beim ersten Zugriff
(Cloud-Laufwerk noch nicht eingehaengt), lief der Tracker die ganze Sitzung auf der
stillgelegten Einzeldatei — aktive Artists erschienen als Kandidat/stale und
bekamen auf dieser Grundlage Gnaden.

core/artist_activity.py:673: War die eigene Datei beim Start kurz
unlesbar, wurde sie beiseitegelegt, nie wieder gelesen und durch eine Datei
ohne die eigenen Treffer ersetzt; scheiterte das Umbenennen, ueberschrieb
_save die intakte Datei.
"""

import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from musicautomate.core import artist_activity as aa
from musicautomate.core.artist_activity import ArtistActivityTracker

NOW = datetime.now()
RECENT = (NOW - timedelta(days=5)).replace(microsecond=0)
OLD = (NOW - timedelta(days=300)).replace(microsecond=0)
OLD_GRACE = (NOW - timedelta(days=100)).replace(microsecond=0)


def _iso(d):
    return d.isoformat(timespec="seconds")


class _FakeConfig:
    values: dict = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def __getitem__(self, key):
        return self.values[key]


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.music_dir = self.root / "P" / "newTracks"
        self.shared = self.music_dir / ".musicautomate" / "artist_activity"
        self.legacy = self.root / "appdata" / "artist_activity.json"
        self.log = self.root / "appdata" / "musicautomate.log"
        self.legacy.parent.mkdir(parents=True)
        # Altdatei: letzter Treffer vor 300 Tagen, eine alte (bei der
        # Migration verworfene) Gnade vor 100 Tagen.
        self.legacy.write_text(json.dumps({
            "tracker_start": "2026-01-01T00:00:00",
            "artists": {"ang": {"name": "Angerfist", "last_seen": _iso(OLD), "source": "zotify"}},
            "grace": {"ang": {"name": "Angerfist", "count": 1, "granted_at": _iso(OLD_GRACE)}},
        }), encoding="utf-8")
        _FakeConfig.values = {"music_dir": str(self.music_dir), "artist_stale_days": 180}
        for p in (
            mock.patch.dict(os.environ, {"COMPUTERNAME": "STUDIOPC"}),
            mock.patch.object(aa, "ARTIST_ACTIVITY_FILE", self.legacy),
            mock.patch.object(aa, "LOG_FILE", self.log),
            mock.patch.object(ArtistActivityTracker, "_instance", None),
            mock.patch("musicautomate.core.config.Config", _FakeConfig),
            mock.patch.object(aa.time, "sleep"),
        ):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop(aa.ACTIVITY_DIR_ENV, None)

    def _tracker(self):
        ArtistActivityTracker._instance = None
        return ArtistActivityTracker()

    def _own_data(self, last_seen=RECENT):
        return {
            "tracker_start": "2026-01-01T00:00:00",
            "artists": {"ang": {"name": "Angerfist", "last_seen": _iso(last_seen), "source": "export"}},
            "grace": {},
            "migrated_appdata": True,
            "export_log_backfill": True,
        }


class MissingMusicDirTests(_Base):
    """Audit 30.11.2026, core/artist_activity.py:204."""

    def test_shared_store_is_picked_up_once_music_dir_appears(self):
        """Audit 30.11.2026, core/artist_activity.py:204: der Einzeldatei-
        Ersatz hielt vorher die ganze Sitzung, auch nachdem das Laufwerk da war."""
        tr = self._tracker()                      # Laufwerk fehlt noch
        self.assertFalse(tr.shared)
        self.shared.mkdir(parents=True)           # Laufwerk ist eingehaengt
        (self.shared / "LAPTOP.json").write_text(json.dumps(self._own_data()), encoding="utf-8")
        tr.reload()                               # vor jedem Watcher-Lauf / jeder Vorschau
        self.assertTrue(tr.shared)
        self.assertEqual(tr.get_last_seen("ang", "Angerfist"), RECENT)
        self.assertFalse(tr.degraded)

    def test_no_grace_is_granted_on_the_fallback_store(self):
        """Audit 30.11.2026, core/artist_activity.py:204: auf Grundlage der
        stillgelegten Altdatei wurde vorher eine Gnade vergeben und gespeichert."""
        tr = self._tracker()
        self.assertTrue(tr.degraded)
        before = self.legacy.read_text(encoding="utf-8")
        tr.grant_grace("ang", "Angerfist")
        self.assertEqual(self.legacy.read_text(encoding="utf-8"), before)
        self.assertEqual(tr.get_grace("ang", "Angerfist")[0], 1)   # nur die alte

    def test_hits_of_the_fallback_session_reach_the_shared_store(self):
        """Audit 30.11.2026, core/artist_activity.py:204: Treffer aus der
        Ersatz-Sitzung gehen beim Umschalten nicht verloren."""
        tr = self._tracker()
        tr.record([{"id": "x1", "name": "Neophyte"}], "export", when=RECENT)
        self.shared.mkdir(parents=True)
        tr.reload()
        self.assertTrue(tr.shared)
        self.assertEqual(tr.get_last_seen("x1", "Neophyte"), RECENT)
        own = json.loads((self.shared / "STUDIOPC.json").read_text(encoding="utf-8"))
        self.assertIn("x1", own["artists"])

    def test_single_file_mode_switched_off_on_purpose_is_not_degraded(self):
        """Audit 30.11.2026, core/artist_activity.py:204: der gewollte
        Einzeldatei-Modus (MUSICAUTOMATE_ACTIVITY_DIR=off, ohne music_dir)
        bleibt voll nutzbar."""
        for env, music_dir in (({aa.ACTIVITY_DIR_ENV: "off"}, str(self.music_dir)), ({}, "")):
            with self.subTest(env=env, music_dir=music_dir):
                _FakeConfig.values["music_dir"] = music_dir
                with mock.patch.dict(os.environ, env):
                    tr = self._tracker()
                    self.assertFalse(tr.shared)
                    self.assertFalse(tr.degraded)
                    tr.record([{"id": "z", "name": "Z"}], "zotify",
                              when=NOW - timedelta(days=400))
                    tr.grant_grace("z", "Z")
                    self.assertEqual(tr.get_grace("z", "Z")[0], 1)
                    self.legacy.unlink()


class UnreadableOwnFileTests(_Base):
    """Audit 30.11.2026, core/artist_activity.py:673."""

    def setUp(self):
        super().setUp()
        self.shared.mkdir(parents=True)
        self.own = self.shared / "STUDIOPC.json"

    def test_locked_own_file_is_never_overwritten(self):
        """Audit 30.11.2026, core/artist_activity.py:673: liess sich die Datei
        weder lesen noch umbenennen (gesperrt), ueberschrieb vorher das erste
        _save die intakte Historie."""
        intact = json.dumps(self._own_data())
        self.own.write_text(intact, encoding="utf-8")
        real_load, real_replace = aa._load_json, os.replace

        def locked_load(path):
            return None if Path(path) == self.own else real_load(path)

        def locked_replace(src, dst):
            if Path(src) == self.own:
                raise PermissionError("gesperrt")
            return real_replace(src, dst)

        with mock.patch.object(aa, "_load_json", locked_load), \
                mock.patch.object(aa.os, "replace", locked_replace):
            tr = self._tracker()
            self.assertTrue(tr.degraded)
            tr.record([{"id": "n1", "name": "Neophyte"}], "export")
            tr.grant_grace("ang", "Angerfist")
        self.assertEqual(self.own.read_text(encoding="utf-8"), intact)
        tr = self._tracker()                      # Sperre ist weg
        self.assertEqual(tr.get_last_seen("ang", "Angerfist"), RECENT)
        self.assertFalse(tr.degraded)

    def test_set_aside_file_is_read_back_on_next_start(self):
        """Audit 30.11.2026, core/artist_activity.py:673: eine beiseitegelegte
        .corrupt-Datei wurde vorher nie wieder gelesen — die eigenen Treffer
        waren dauerhaft weg."""
        self.own.write_text(json.dumps(self._own_data()), encoding="utf-8")
        real_load = aa._load_json
        with mock.patch.object(aa, "_load_json",
                               lambda p: None if Path(p) == self.own else real_load(p)):
            tr = self._tracker()                  # kurz gesperrt -> beiseitegelegt
        self.assertEqual(len(list(self.shared.glob("STUDIOPC.json.corrupt-*"))), 1)
        self.assertFalse(self.own.exists())       # diese Sitzung schreibt nichts
        tr = self._tracker()                      # naechster Start
        self.assertEqual(tr.get_last_seen("ang", "Angerfist"), RECENT)
        self.assertTrue(self.own.exists())
        self.assertFalse(tr.degraded)

    def test_truly_broken_file_does_not_bring_back_discarded_graces(self):
        """Audit 30.11.2026, core/artist_activity.py:673: nach dem Beiseitelegen
        wurde die Altdatei samt ihrer verworfenen Gnade neu migriert."""
        self.own.write_text(json.dumps(self._own_data())[:60], encoding="utf-8")
        tr = self._tracker()
        self.assertEqual(tr.get_grace("ang", "Angerfist"), (0, None))
        tr = self._tracker()                      # naechster Start, Sicherung unlesbar
        self.assertEqual(tr.get_grace("ang", "Angerfist"), (0, None))
        self.assertEqual(tr.get_last_seen("ang", "Angerfist"), OLD)   # Treffer der Altdatei zaehlen
        self.assertTrue(self.own.exists())        # neue Datei, Tracker laeuft weiter
        self.assertFalse(tr.degraded)


if __name__ == "__main__":
    unittest.main()
