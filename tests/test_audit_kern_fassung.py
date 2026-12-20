"""Gemeinsame Versionspruefung utils.same_version (Audit 30.11.2026).

Thema "Versionen und Varianten": SoundCloud, Bandcamp, Beatport, Blackreaper,
Hypeddit und Spotify werteten VIP, Dub, Live, Remaster, Nightcore, Mashup,
Part 2, namenlose Remixe usw. als dieselbe Fassung, sobald der Basistitel
passte (z.B. spotify_search.py:163 'Sound of the Underground - VIP' gegen das
Original). same_version ist die EINE Pruefung, die jeder Shop benutzt:
gleiche Fassung oder nur eine laengere Mix-Art (Extended/Original/Club Mix)
derselben Fassung. Die Laenge prueft sie nicht.
"""

import unittest

from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import same_version

GLEICH = (
    ("Fire", "Fire"),
    ("Fire", "Fire (Extended Mix)"),
    ("Fire", "Fire - Extended Mix"),
    ("Fire", "Fire Extended Mix"),
    ("Fire", "Fire (Original Mix)"),
    ("Fire", "Fire (Club Mix)"),
    ("Fire - Radio Edit", "Fire (Extended Mix)"),
    ("Fire (Radio Edit)", "Fire (Original Mix)"),
    ("Fire (Original Mix)", "Fire (Extended Mix)"),
    ("Fire (Extended Mix)", "Fire - Extended"),
    # Zusaetze ohne Aussage
    ("Fire", "Fire [FREE DL]"),
    ("Fire", "Fire | FREE DOWNLOAD"),
    ("Fire", "Fire (Extended Mix) [HN042]"),
    ("Fire", "Fire (Official Audio)"),
    ("Fire", "Fire OUT NOW"),
    ("Fire", "Premiere: Fire"),
    ("Fire", "Fire (Extended Mix) | OUT NOW [FREE DOWNLOAD]"),
    # Remixe desselben Remixers
    ("Fire - Mike Remix", "Fire (Mike Remix)"),
    ("Fire - Mike Remix", "Fire (Mike Extended Remix)"),
    ("Fire - Mike Remix", "Fire [Mike Remix]"),
    ("Fire - Mike Remix", "Fire (Mike Remix) (Extended Mix)"),
    ("Fire - Mike Remix", "Fire (Mike Remix) [FREE DL]"),
    ("Fire - MBK Remix", "Fire (Mbk Remix) | Free Download"),
    ("Fire (Remix)", "Fire (Remix)"),
    # Titelwoerter, die nur wie ein Zusatz aussehen (beide Seiten gleich)
    ("Alive", "Alive (Extended Mix)"),
    ("Live Forever", "Live Forever (Extended Mix)"),
    ("Reverberation", "Reverberation (Extended Mix)"),
    ("Pitch Black", "Pitch Black (Extended Mix)"),
    ("Remastered Soul", "Remastered Soul (Extended Mix)"),
    ("Instrumentalist", "Instrumentalist (Extended Mix)"),
    ("Intro", "Intro (Extended Mix)"),
    ("Mixed Emotions", "Mixed Emotions (Extended Mix)"),
    ("Dub Be Good", "Dub Be Good (Extended Mix)"),
    ("Flipside", "Flipside (Extended Mix)"),
    ("Partition", "Partition (Extended Mix)"),
    # gleiche Fassung auf beiden Seiten
    ("Fire - VIP", "Fire (VIP)"),
    ("Fire - VIP", "Fire (VIP Extended Mix)"),
    ("Fire - Live", "Fire (Live)"),
    ("Fire (Part 2)", "Fire Pt. 2 (Extended Mix)"),
    ("Fire (Part II)", "Fire (Part 2)"),
    ("Fire - Chapter II", "Fire (Chapter 2)"),
    ("Street Fighter II", "Street Fighter II (Extended Mix)"),
    ("Fire (Instrumental)", "Fire (Extended Instrumental)"),
    ("Fire - Slowed + Reverb", "Fire (Slowed & Reverb)"),
    ("Fire (DJ Mix)", "Fire (DJ Mix)"),
)

VERSCHIEDEN = (
    ("Fire", "Fire - VIP"), ("Fire", "Fire VIP"), ("Fire", "Fire (VIP Mix)"),
    ("Fire", "Fire | VIP"), ("Fire", "Fire [VIP] [FREE DL]"),
    ("Fire", "Fire (Dub)"), ("Fire", "Fire - Dub Mix"),
    ("Fire", "Fire (Live)"), ("Alive", "Alive (Live)"), ("Live Forever", "Live Forever (Live)"),
    ("Fire", "Fire - Live at Defqon.1"),
    ("Fire", "Fire (Acoustic)"), ("Fire", "Fire - Unplugged"),
    ("Fire", "Fire - Remastered 2011"), ("Fire", "Fire (Remaster)"),
    ("Remastered Soul", "Remastered Soul - Remastered"),
    ("Fire", "Fire (Re-Recorded)"), ("Fire", "Fire (Rerecorded)"),
    ("Fire", "Fire (Nightcore)"), ("Fire", "Fire (Slowed)"), ("Fire", "Fire (Slowed + Reverb)"),
    ("Fire (Slowed)", "Fire (Ultra Slowed)"),
    ("Fire", "Fire - Sped Up"), ("Fire", "Fire (Speed Up)"), ("Fire", "Fire (Bass Boosted)"),
    ("Fire", "Fire (Reverb)"), ("Fire (Reverb)", "Fire (Reverbed)"),
    ("Reverberation", "Reverberation (Reverbed)"),
    ("Fire", "Fire (Pitched)"), ("Pitch Black", "Pitch Black (Pitched Up)"),
    ("Fire", "Fire (TikTok Version)"), ("Fire", "Fire (Tik Tok Remix)"),
    ("Fire", "Fire (Chipmunk)"), ("Fire", "Fire (8D Audio)"),
    ("Fire", "Fire (Mashup)"), ("Fire", "Fire (Mash-Up)"), ("Fire", "Fire (Megamix)"),
    ("Fire", "Fire (Reprise)"),
    ("Fire", "Fire (Bootleg)"), ("Fire", "Fire (Mike Bootleg)"), ("Fire", "Fire (Rework)"),
    ("Fire", "Fire (Flip)"), ("Fire", "Fire (Re-Edit)"), ("Fire", "Fire (Refix)"),
    ("Fire", "Fire (Remix)"), ("Fire", "Fire - Rmx"), ("Fire", "Fire (Mike Remix)"),
    ("Fire", "Fire (Mike Remix) [FREE DL]"),
    ("Fire - Mike Remix", "Fire (Remix)"), ("Fire - Mike Remix", "Fire"),
    ("Fire - Mike Remix", "Fire (Mikey Remix)"), ("Fire - Ian Remix", "Fire (Brian Remix)"),
    ("Fire - MBK Remix", "Fire (Mbk Heem Remix)"), ("Fire - Mike Remix", "Fire (Mike Bootleg)"),
    ("Fire - Mike Remix", "Fire (Mike Dub Remix)"), ("Fire - Mike Remix", "Fire (Mike VIP Remix)"),
    ("Fire - Mike Remix", "Fire (Mike & Tom Remix)"),
    ("Fire", "Fire (Instrumental)"), ("Fire", "Fire (Acapella)"), ("Fire", "Fire (A Cappella)"),
    ("Instrumentalist", "Instrumentalist (Instrumental)"), ("Fire (Instrumental)", "Fire (Acapella)"),
    ("Fire", "Fire (DJ Mix)"), ("Fire (Original Mix)", "Fire (DJ Mix)"),
    ("Fire (Extended Mix)", "Fire (DJ Mix)"),
    ("Fire", "Fire - Mixed"), ("Fire", "Fire (Mixed)"), ("Fire", "Fire (Continuous Mix)"),
    ("Fire", "Fire (Intro Edit)"), ("Fire", "Fire (Outro)"), ("Fire", "Fire - Intro Mix"),
    ("Fire", "Fire (Part 2)"), ("Fire (Part 1)", "Fire (Part 2)"), ("Fire", "Fire Pt. 2"),
    ("Fire", "Fire - Chapter II"), ("Fire", "Fire II"), ("Fire (Part II)", "Fire (Part III)"),
    ("Fire (Extended Mix)", "Fire (Club Mix)"), ("Fire (Club Mix)", "Fire (Extended Mix)"),
    ("Fire (Extended Mix)", "Fire (Radio Edit)"), ("Fire (Extended Mix)", "Fire"),
    ("Fire", "Fire [FREE DL] (Live)"),
)


class TestSameVersion(unittest.TestCase):
    """Audit 30.11.2026, Thema 'Versionen und Varianten' (spotify_search.py:163,
    soundcloud.py:87/:203, bandcamp.py:249, beatport.py:657): einseitige
    Fassungs-Zusaetze wurden nicht erkannt, eine andere Fassung galt als Fund."""

    def test_gleiche_fassung(self):
        for a, b in GLEICH:
            with self.subTest(a=a, b=b):
                self.assertTrue(same_version(a, b))

    def test_andere_fassung_in_beiden_richtungen(self):
        for a, b in VERSCHIEDEN:
            with self.subTest(a=a, b=b):
                self.assertFalse(same_version(a, b))
                # Umgekehrt ebenfalls eine andere Fassung — ausser beim
                # reinen Mix-Art-Wechsel, den mix_types_compatible bewertet.
                if "Extended Mix" not in a:
                    self.assertFalse(same_version(b, a))

    def test_leere_titel(self):
        self.assertFalse(same_version("", "Fire"))
        self.assertFalse(same_version("Fire", None))


class TestSpotifyStufeNutztSameVersion(unittest.TestCase):
    """Audit 30.11.2026, spotify_search.py:163: 'Sound of the Underground - VIP'
    ersetzte das Original per Swap."""

    def test_vip_dub_und_teil_2_werden_nicht_getauscht(self):
        sps = SpotifySearch(None)
        for cand in ("Sound of the Underground - VIP", "Sound of the Underground - Dub",
                     "Sound of the Underground (Re-Edit)", "Sound of the Underground (Remix)",
                     "Sound of the Underground - Mixed", "Sound of the Underground (Reprise)"):
            with self.subTest(cand=cand):
                self.assertFalse(sps._same_version("Sound of the Underground", cand))
        self.assertTrue(sps._same_version("Sound of the Underground",
                                          "Sound of the Underground (Extended Mix)"))


if __name__ == "__main__":
    unittest.main()
