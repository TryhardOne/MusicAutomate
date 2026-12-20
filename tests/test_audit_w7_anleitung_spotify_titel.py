"""Audit 04.12.2026, Nachtrag zur siebten Welle: README, Absatz
'Spotify step' - der Satz 'The Spotify search compares titles more strictly
than the shops: ...'.

Anlass: Hinweis aus Paket w7kz: die README zaehlt unter 'Titles
are compared word by word' auf, was in allen Shops noch derselbe Titel ist
(zusammen/getrennt, Pt./Part, ein The mehr oder weniger, Apostroph,
Schreibvarianten). Die Spotify-Suche der App vergleicht strenger - 'The
Prophecy' findet dort 'Prophecy (Extended Mix)' nicht -, und kein Satz der
README sagte das.
Ursache: SpotifySearch._title_ok verlangt nach clean_base_title dieselben
Woerter (Reihenfolge egal, Verbinder und Satzzeichen im Wort zaehlen nicht),
ohne die Gleichsetzungen von base_title_ratio.
Absicht: der Satz steht in der README, und jedes seiner Beispiele stimmt am
Code (Waechter). Am Vergleich selbst aendert sich nichts.
"""

import pathlib
import re
import unittest

from musicautomate.shops.spotify_search import SpotifySearch

README = pathlib.Path(__file__).resolve().parents[1] / "README.md"


def _satz():
    text = README.read_text(encoding="utf-8")
    # Neunte Welle (Paket w9, Teil 5.1): vorher "more strictly than the
    # shops: " - stimmte nicht fuer Bandcamp (gleiche Wortfolge) und
    # Hypeddit (genauer Titel); die genannten Shops prueft
    # tests/test_audit_w9_anleitung.py. Nachtrag w9: Hardtunes
    # und Blackreaper nur bis auf ein einzelnes '&'; der Vergleich steht
    # seitdem im eigenen Satz 'In the Spotify search ...'.
    found = re.search(r"The Spotify search compares titles more strictly than SoundCloud and Beatport, and than "
                      r"Hardtunes and Blackreaper except for a lone `&` [^\r\n]*?\. In the Spotify search "
                      r"(.*?) make no difference\. "
                      r"(.*?) are different titles there: (.*?)\.(?= [A-Z]|\r?\n|$)", text)
    if not found:
        raise AssertionError("README: Satz 'The Spotify search compares titles more strictly' fehlt")
    return found.group(1), found.group(3)


class TestSpotifySucheVergleichtStrenger(unittest.TestCase):

    def setUp(self):
        self.search = SpotifySearch(None)

    def _gleich(self, a, b):
        return self.search._title_ok(a, b), self.search._title_ok(b, a)

    def test_was_gleich_bleibt(self):
        gleich, _ = _satz()
        paare = re.findall(r"\*([^*]+)\* = \*([^*]+)\*", gleich)
        self.assertEqual(paare, [("Day & Night", "Night & Day"), ("Mr. Brightside", "Mr Brightside")])
        for a, b in paare + [("Night & Day", "Night and Day"), ("Night & Day", "Night Day")]:
            with self.subTest(a=a, b=b):
                self.assertEqual(self._gleich(a, b), (True, True))
                self.assertEqual(self._gleich(a, f"{b} (Extended Mix)"), (True, True))

    def test_was_ein_anderer_titel_ist(self):
        _, anders = _satz()
        paare = re.findall(r"\*([^*]+)\* (?:is )?not \*([^*]+)\*", anders)
        self.assertEqual(paare, [("Hard Style", "Hardstyle"), ("Trip Pt. 2", "Trip Part 2"),
                                 ("The Prophecy", "Prophecy"), ("Don't Stop", "Dont Stop"),
                                 ("Hypnotized", "Hypnotised")])
        for a, b in paare + [("A Plan", "Plan"), ("Rollin'", "Rolling"), ("Colour", "Color"),
                             ("Tha Bomb", "The Bomb"), ("Good Vs Evil", "Good Versus Evil")]:
            with self.subTest(a=a, b=b):
                self.assertEqual(self._gleich(a, b), (False, False))
                self.assertEqual(self._gleich(a, f"{b} (Extended Mix)"), (False, False))


if __name__ == "__main__":
    unittest.main()
