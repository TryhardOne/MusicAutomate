"""make_spotify: Token-Beschaffung des geteilten Clients serialisieren.

Audit (extended_finder.py:201): derselbe spotipy-Client
wird an bis zu 32 Finder-Worker gereicht. spotipy holt pro Request
auth_manager.get_access_token(); der darin liegende Refresh + Cache-Write
ist nicht thread-sicher — parallele Refreshes konnten Token/Cache-Datei
zerschreiben. make_spotify legt jetzt ein Lock um die Token-Beschaffung
(die API-Requests selbst bleiben parallel).
"""

import threading
import time
import unittest
from unittest import mock

from musicautomate.core.spotify_session import make_spotify


class _FakeAuth:
    def __init__(self):
        self.cache_handler = mock.Mock()
        self.cache_handler.get_cached_token.return_value = None
        self._busy = False
        self.overlaps = 0

    def get_access_token(self, *a, **k):
        if self._busy:
            self.overlaps += 1
        self._busy = True
        time.sleep(0.03)
        self._busy = False
        return "tok"


class TestTokenLock(unittest.TestCase):
    def test_parallele_token_calls_ueberlappen_nicht(self):
        fake = _FakeAuth()
        sp = make_spotify("id", "sec", "http://127.0.0.1/cb",
                          _build_auth=lambda: fake, log=None)
        threads = [
            threading.Thread(target=sp.auth_manager.get_access_token)
            for _ in range(6)
        ]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(fake.overlaps, 0)


if __name__ == "__main__":
    unittest.main()
