"""tool_installer: Integritaet der Auto-Installs (Audit 2026-08-31).

- tool_installer.py:177: zotify wurde vom ungepinnten
  GitHub-main-Branch installiert — der Inhalt konnte sich zwischen zwei
  Starts beliebig aendern (Supply-Chain-Risiko, unbeaufsichtigt).
  Jetzt: auf einen konkreten Commit-SHA gepinnt.
- tool_installer.py:64: Binaries wurden ohne jede Pruefung
  geladen und ausgefuehrt. Jetzt: https-Pflicht (inkl. Redirect-Ziel),
  Groessenlimit und SHA256-Pins fuer die versionierten Assets
  (geckodriver, mp3gain).
"""

import io
import re
import unittest
from unittest import mock

from musicautomate.core import tool_installer as ti_mod


class _FakeResp(io.BytesIO):
    def __init__(self, data, url="https://example.com/x.zip"):
        super().__init__(data)
        self._url = url

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class TestZotifyPin(unittest.TestCase):
    def test_quelle_ist_auf_commit_sha_gepinnt(self):
        self.assertRegex(
            ti_mod._ZOTIFY_PIP_SOURCE,
            r"/archive/[0-9a-f]{40}\.zip$",
        )


    def test_quelle_ist_die_zotify_linie_auf_die_die_app_gebaut_ist(self):
        """Nebenbefund 01.12.2026 (core/tool_installer.py:72,
        wichtig fuer eine Neuinstallation). Root-Cause: der Installer war auf
        DraftKinner/zotify 08d844f gepinnt — das ist zotify 0.6.14 vom
        01.09.2024 OHNE zotify/api.py. Die App patcht aber api.py und ist
        gegen Googolplexed-zotify >= 0.17 gebaut (core/zotify_config.py,
        core/downloader.py; am PC laeuft 0.17.3). Ein frisch eingerichteter
        Rechner bekam damit ein zotify, zu dem weder die Patches noch die
        Aufraeum-Regel der Reste passen. Jetzt: Googolplexed0/zotify am
        Commit "version bump v0.17.3" (211647d, 26.04.2026; pyproject.toml
        version = "0.17.3", zotify/api.py vorhanden — am 01.12.2026 an
        GitHub nachgesehen)."""
        self.assertEqual(
            ti_mod._ZOTIFY_PIP_SOURCE,
            "https://github.com/Googolplexed0/zotify/archive/"
            "211647da0fc446f2309cb01e9bcddce1fd6ee992.zip",
        )
        self.assertEqual(ti_mod.ZOTIFY_PINNED_VERSION, "0.17.3")


class TestDownloadHaertung(unittest.TestCase):
    def test_http_wird_abgelehnt(self):
        with self.assertRaises(ValueError):
            ti_mod._download("http://example.com/x.zip", lambda m: None)

    def test_redirect_auf_http_wird_abgelehnt(self):
        resp = _FakeResp(b"data", url="http://mirror.example.com/x.zip")
        with mock.patch.object(ti_mod.urllib.request, "urlopen", return_value=resp):
            with self.assertRaises(ValueError):
                ti_mod._download("https://example.com/x.zip", lambda m: None)

    def test_sha256_mismatch_wird_abgelehnt(self):
        resp = _FakeResp(b"boese bytes")
        with mock.patch.object(ti_mod.urllib.request, "urlopen", return_value=resp):
            with self.assertRaises(ValueError):
                ti_mod._download(
                    "https://example.com/x.zip", lambda m: None,
                    sha256="0" * 64,
                )

    def test_groessenlimit_greift(self):
        resp = _FakeResp(b"x" * (2 * 1024 * 1024))
        with mock.patch.object(ti_mod.urllib.request, "urlopen", return_value=resp), \
             mock.patch.object(ti_mod, "_MAX_DOWNLOAD_BYTES", 1024):
            with self.assertRaises(ValueError):
                ti_mod._download("https://example.com/x.zip", lambda m: None)

    def test_korrekter_hash_passiert(self):
        import hashlib
        payload = b"gute bytes"
        resp = _FakeResp(payload)
        with mock.patch.object(ti_mod.urllib.request, "urlopen", return_value=resp):
            data = ti_mod._download(
                "https://example.com/x.zip", lambda m: None,
                sha256=hashlib.sha256(payload).hexdigest(),
            )
        self.assertEqual(data, payload)

    def test_versionierte_assets_haben_hash_pins(self):
        self.assertIn("geckodriver", ti_mod._SHA256)
        self.assertIn("mp3gain", ti_mod._SHA256)
        for h in ti_mod._SHA256.values():
            self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", h))


if __name__ == "__main__":
    unittest.main()
