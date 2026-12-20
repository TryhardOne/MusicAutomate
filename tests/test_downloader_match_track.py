"""Downloader._match_track: Artist-Korroboration, Mix-Treue, Ambiguitaet.

Audit 2026-08-30:
- downloader.py:993: token_set_ratio auf dem Artist — Teilmengen
  scoren 100, eine Datei von 'MBK Heem' matchte den Playlist-Track von
  'MBK' und der falsche Track wurde aus der Playlist entfernt.
- downloader.py:999: 'Faded' und 'Faded - Extended Mix' scoren
  beide 100 (t_score nimmt das Maximum inkl. Basis-Titel) — bei
  Gleichstand gewann die Playlist-Reihenfolge und der falsche Eintrag
  wurde entfernt. Mix-Bezeichnung ist jetzt hartes Kriterium; echte
  Gleichstaende liefern KEINEN Match (kein Remove) statt zu raten.

Audit 30.11.2026 (tests/test_downloader_match_track.py:29): die Pfade waren
Windows-Pfade ('N:\\Music\\newTracks\\...'). Unter Linux zerlegt
os.path.basename sie nicht, _match_track lieferte fuer JEDE Eingabe
(None, 0) — die negativen Tests prueften dort nichts. Jetzt nur Dateinamen.
"""

import unittest

from musicautomate.core.downloader import Downloader


def _dl():
    return Downloader.__new__(Downloader)


def _track(tid, artist, title):
    return {"id": tid, "artist": artist, "title": title}


class TestArtistKorroboration(unittest.TestCase):
    def test_namens_teilmenge_matcht_nicht(self):
        matched, _ = _dl()._match_track(
            "Mbk Heem - Paranoia.mp3",
            [_track("t1", "MBK", "Paranoia")],
        )
        self.assertIsNone(matched)

    def test_gleiche_besetzung_matcht(self):
        matched, score = _dl()._match_track(
            "MBK, WetNLoud - Paranoia.mp3",
            [_track("t1", "MBK, WetNLoud", "Paranoia")],
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["id"], "t1")


class TestMixTreue(unittest.TestCase):
    def test_extended_datei_matcht_extended_eintrag(self):
        tracks = [
            _track("plain", "Alan Walker", "Faded"),
            _track("ext", "Alan Walker", "Faded - Extended Mix"),
        ]
        matched, _ = _dl()._match_track(
            "Alan Walker - Faded (Extended Mix).mp3", tracks,
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["id"], "ext")

    def test_plain_datei_matcht_plain_eintrag(self):
        tracks = [
            _track("plain", "Alan Walker", "Faded"),
            _track("ext", "Alan Walker", "Faded - Extended Mix"),
        ]
        matched, _ = _dl()._match_track(
            "Alan Walker - Faded.mp3", tracks,
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["id"], "plain")


class TestAmbiguitaetUndExclude(unittest.TestCase):
    def test_echter_gleichstand_liefert_keinen_match(self):
        # Zwei identische Playlist-Eintraege (Doppel-Add) — raten waere
        # falsch, remove_all wuerde ohnehin beide treffen.
        tracks = [
            _track("t1", "MBK", "Paranoia"),
            _track("t2", "MBK", "Paranoia"),
        ]
        matched, _ = _dl()._match_track(
            "MBK - Paranoia.mp3", tracks,
        )
        self.assertIsNone(matched)

    def test_exclude_ids_werden_uebersprungen(self):
        tracks = [_track("t1", "MBK", "Paranoia")]
        matched, _ = _dl()._match_track(
            "MBK - Paranoia.mp3", tracks,
            exclude_ids={"t1"},
        )
        self.assertIsNone(matched)


if __name__ == "__main__":
    unittest.main()
