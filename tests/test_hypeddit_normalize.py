"""Unit-Tests fuer die ø-/Sonderzeichen-Behandlung der Hypeddit-Suche.

Reproduziert den Bug "Trypdø - The Cult": hypeddit hatte ein EIGENES _normalize
ohne TRANSLIT_MAP, sodass 'ø' (U+00F8, kein kombinierendes Zeichen -> von NFKD
NICHT gefaltet) als 'ø' bzw. (_normalize_strict) ersatzlos zu 'trypd' kollabierte.
Dadurch matchte find_track_url einen Hypeddit-Track mit ASCII-Artist ('Trypdo')
nicht gegen die Spotify-Schreibweise ('Trypdø'); ausserdem fehlte der Discovery
eine ASCII-gefaltete Fallback-Query (anders als bei SoundCloud).

Lauf: py -m unittest tests.test_hypeddit_normalize -v
"""

import unittest

import musicautomate.shops.hypeddit as hyp
from musicautomate.shops.hypeddit import HypedditSearch, _normalize, _normalize_strict


class NormalizeTransliterationTests(unittest.TestCase):
    def test_stroke_o_folds_to_o(self):
        # ø ist kein kombinierendes Zeichen -> NFKD allein faltet es nicht.
        self.assertEqual(_normalize("Trypdø"), "trypdo")

    def test_stroke_symmetry(self):
        # Spotify- (ø) und ASCII-Schreibweise (o) muessen normalisiert kollidieren.
        self.assertEqual(_normalize("Trypdø"), _normalize("Trypdo"))

    def test_strict_stroke_folds_to_o(self):
        # _normalize_strict darf ø NICHT ersatzlos loeschen ('trypd'), sondern -> 'trypdo'.
        self.assertEqual(_normalize_strict("Trypdø"), "trypdo")

    def test_free_download_suffix_still_stripped(self):
        # Regressionsschutz: der Free-Download-Strip darf durch die Translit-Aenderung
        # nicht verloren gehen (KEIN 1:1-Tausch gegen utils.normalize).
        self.assertEqual(_normalize("The Cult (Free Download)"), "the cult")
        self.assertEqual(_normalize("The Cult [FREE DL]"), "the cult")


class FindTrackUrlStrokeMatchTests(unittest.TestCase):
    def test_matches_when_hypeddit_stores_ascii_artist(self):
        hs = HypedditSearch()
        url = "https://hypeddit.com/trypd/thecult"
        # Hypeddit-Gate fuehrt den Artist ASCII ('Trypdo'); Spotify liefert 'Trypdø'.
        hs.search = lambda q: [
            {"title": "The Cult", "artist": "Trypdo", "genre": "",
             "uid": "x1", "hypeddit_url": url}
        ]
        self.assertEqual(hs.find_track_url("Trypdø", "The Cult"), url)


class DiscoveryFoldedQueryTests(unittest.TestCase):
    def test_ddg_issues_ascii_folded_fallback(self):
        # _ddg_search soll NEBEN der rohen Query auch eine ASCII-gefaltete
        # Variante absetzen (analog zum SoundCloud-Fallback), damit die Gate-Seite
        # auch dann auffindbar ist, wenn DDG das ø nicht selbst faltet.
        captured = []

        class FakeDDGS:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def text(self, q, max_results=30):
                captured.append(q)
                return []

        orig_ddgs, orig_sleep = hyp.DDGS, hyp.time.sleep
        hyp.DDGS = FakeDDGS
        hyp.time.sleep = lambda *a, **k: None
        try:
            HypedditSearch()._ddg_search("Trypdø The Cult")
        finally:
            hyp.DDGS, hyp.time.sleep = orig_ddgs, orig_sleep

        self.assertTrue(any("Trypdø The Cult" in c for c in captured),
                        f"rohe Query fehlt: {captured}")
        self.assertTrue(any("Trypdo The Cult" in c for c in captured),
                        f"ASCII-gefaltete Fallback-Query fehlt: {captured}")


if __name__ == "__main__":
    unittest.main()
