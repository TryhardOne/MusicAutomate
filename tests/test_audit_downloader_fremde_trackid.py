"""Audit 30.11.2026, core/downloader.py:1315: Eine Datei mit einer
TRACKID, die NICHT in der Playlist steht (Track kam waehrend des Laufs dazu),
wurde unscharf per _match_track zugeordnet — 'Angerfist - Faded (VIP)' griff
den Playlist-Eintrag 'Angerfist - Faded' und der nie geladene Track wurde aus
der Spotify-Playlist entfernt.

Regel: in diesem Zweig nur bei exakter Gleichheit von normalisiertem Artist
und Titel (_clean, ohne _strip_parens, ohne Schwelle) zuordnen.
"""

import os

from musicautomate.core.mp3_integrity import IntegrityResult
from tests.test_downloader_integrity_retry import _Harness, _write_tagged_mp3


P_ID = "P" * 22
N_ID = "N" * 22
PLAYLIST_FADED = [
    {"id": P_ID, "artist": "Angerfist", "title": "Faded",
     "artists": [{"id": "a", "name": "Angerfist"}], "duration_ms": 200_000, "cover_url": None},
]


class FremdeTrackIdTests(_Harness):

    def setUp(self):
        super().setUp()
        self.d._get_playlist_tracks = lambda sp, pid: list(PLAYLIST_FADED)

    def _fake_run_zotify(self, cancel_check=None, progress_cb=None, total=0,
                         playlist_tracks=None, downloaded_names=None, on_downloaded=None):
        """Wie das echte zotify: jede fertige Datei geht SOFORT durch den
        Sofortpfad (on_downloaded -> Sofort-Remove), in Playlist-Reihenfolge."""
        rounds = self.zotify_rounds
        files = rounds[self.zotify_calls] if self.zotify_calls < len(rounds) else []
        self.zotify_calls += 1
        for fname, payload in files:
            payload(os.path.join(self.music_dir, fname))
            self.d._dispatch_downloaded(fname, downloaded_names, on_downloaded)

    def _lade(self, *namen_ids):
        self.zotify_calls = 0
        self.zotify_rounds = [[
            (name, (lambda tid: (lambda p: _write_tagged_mp3(p, tid)))(tid))
            for name, tid in namen_ids
        ]]
        return self._run()

    def test_variante_mit_fremder_id_entfernt_den_playlist_track_nicht(self):
        """Audit 30.11.2026, core/downloader.py:1315 — vorher wurde 'Faded'
        wegen der Datei 'Faded (VIP)' (fremde TRACKID) aus der Playlist
        entfernt, obwohl 'Faded' nie geladen wurde."""
        for variante in ("Angerfist - Faded - VIP.mp3",
                         "Angerfist - Faded (Acoustic).mp3",
                         "Angerfist - Faded Pt. 2.mp3",
                         "Angerfist - Not Faded.mp3",
                         "Angerfist - Fade.mp3"):
            with self.subTest(variante=variante):
                self.removed_ids.clear()
                for f in self._files():
                    os.remove(os.path.join(self.music_dir, f))
                stats = self._lade((variante, N_ID))
                self.assertEqual(self.removed_ids, [])
                self.assertEqual(stats["matched"], 0)

    def _retry_p(self, path):
        self.removed_vor_retry = list(self.removed_ids)
        _write_tagged_mp3(path, P_ID)

    def test_beschaedigtes_original_und_fremde_variante(self):
        """Audit 30.11.2026, core/downloader.py:1315 — vorher kam P
        beschaedigt an, die danach geladene Variante (fremde ID) wurde P
        zugeordnet, P aus der Playlist entfernt und nie neu geladen."""
        self.verdicts = {("Angerfist - Faded.mp3", 1): IntegrityResult(ok=False, reason="kaputt")}
        self.zotify_rounds = [
            [("Angerfist - Faded.mp3", lambda p: _write_tagged_mp3(p, P_ID)),
             ("Angerfist - Faded (VIP).mp3", lambda p: _write_tagged_mp3(p, N_ID))],
            [("Angerfist - Faded.mp3", self._retry_p)],
        ]
        stats = self._run()
        self.assertEqual(self.zotify_calls, 2, "P wird neu geladen")
        # zotify liest die Playlist in der Autofix-Runde neu: P muss dann
        # noch drinstehen, sonst wird es nie neu geladen.
        self.assertEqual(self.removed_vor_retry, [])
        self.assertEqual(self.removed_ids, [P_ID], "erst die intakte P-Datei entfernt P")
        self.assertEqual(stats["redownloaded"], 1)

    def test_gleicher_name_mit_fremder_id_bleibt_zuordenbar(self):
        """Audit 30.11.2026, core/downloader.py:1315 — ein relinkter Track
        mit exakt gleichem Artist und Titel wird weiter zugeordnet (auch mit
        Mix-Angabe, die beim Umbenennen in Klammern wandert)."""
        stats = self._lade(("Angerfist - Faded.mp3", N_ID))
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(self.removed_ids, [P_ID])

    def test_gleicher_name_mit_mix_angabe_bleibt_zuordenbar(self):
        """Audit 30.11.2026, core/downloader.py:1315 — 'Titel - Extended Mix'
        (Spotify) gegen die umbenannte Datei 'Titel (Extended Mix)' gilt als
        exakt gleich."""
        self.d._get_playlist_tracks = lambda sp, pid: [dict(PLAYLIST_FADED[0], title="Faded - Extended Mix")]
        stats = self._lade(("Angerfist - Faded - Extended Mix.mp3", N_ID))
        self.assertEqual(stats["matched"], 1)
        self.assertEqual(self.removed_ids, [P_ID])

    def test_sonderzeichen_im_namen_bleibt_zuordenbar(self):
        """Audit 30.11.2026, core/downloader.py:1949
        — zotify ersetzt '?', '/', ':' und einen Punkt am Ende im Dateinamen
        durch '_', die Playlist-Seite wurde nicht so normalisiert: der
        relinkte 'Rave Is My Religion?' galt als 'Kein Match'."""
        faelle = (
            ("Angerfist", "Rave Is My Religion?", "Angerfist - Rave Is My Religion_.mp3"),
            ("AC/DC", "Faded - Extended Mix", "AC_DC - Faded (Extended Mix).mp3"),
            ("Angerfist", "Hello World.", "Angerfist - Hello World_.mp3"),
        )
        for artist, titel, datei in faelle:
            with self.subTest(datei=datei):
                self.removed_ids.clear()
                for f in self._files():
                    os.remove(os.path.join(self.music_dir, f))
                self.d._get_playlist_tracks = (lambda a, ti: lambda sp, pid: [
                    dict(PLAYLIST_FADED[0], artist=a, title=ti)])(artist, titel)
                stats = self._lade((datei, N_ID))
                self.assertEqual(stats["matched"], 1)
                self.assertEqual(self.removed_ids, [P_ID])

    def test_sonderzeichen_variante_bleibt_abgelehnt(self):
        """Audit 30.11.2026, core/downloader.py:1949
        — die Normalisierung der Playlist-Seite darf keine Variante
        zulassen: 'Rave Is My Religion? (VIP)' greift den Eintrag nicht."""
        self.d._get_playlist_tracks = lambda sp, pid: [
            dict(PLAYLIST_FADED[0], title="Rave Is My Religion?")]
        stats = self._lade(("Angerfist - Rave Is My Religion_ (VIP).mp3", N_ID))
        self.assertEqual(stats["matched"], 0)
        self.assertEqual(self.removed_ids, [])
