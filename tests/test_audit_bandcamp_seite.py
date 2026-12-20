"""Bandcamp: Pruefung einer Track-Seite ueber das ECHTE _parse_page
(Audit 30.11.2026, Blickwinkel bandcamp).

Die aelteren Tests reichen _parse_page als fertiges Dict mit mix=None
herein — das Zerlegen des h2 (Klammern, ' - ') und die Fassungspruefung
liefen nie mit echten h2-Texten. Hier geht jeder Fall durch
einen Fake-Driver: h2.trackTitle, span.time_total, Band-Name, og:title.
"""

import unittest
from unittest import mock

from selenium.common.exceptions import NoSuchElementException

from musicautomate.shops import bandcamp as bc_mod
from musicautomate.shops.bandcamp import BandcampSearch

URL = "https://amazingblaze.bandcamp.com/track/kick-back-x"


class _TrackPage:
    """Selenium-Ersatz einer Track-Seite. time_total=None: Element fehlt."""

    def __init__(self, h2, time_total="06:40", band="Amazingblaze", og=None):
        self.elements = {"h2.trackTitle": h2}
        if time_total is not None:
            self.elements["span.time_total"] = time_total
        if band is not None:
            self.elements["#band-name-location .title"] = band
        self.og = og

    def set_page_load_timeout(self, seconds):
        pass

    def get(self, url):
        pass

    def find_element(self, by, selector):
        if selector not in self.elements:
            raise NoSuchElementException(selector)
        return mock.Mock(text=self.elements[selector])

    def find_elements(self, by, selector):
        return []

    def execute_script(self, script):
        if script == bc_mod._OG_TITLE_JS:
            return self.og
        if script == bc_mod._NAV_STATUS_JS:
            return 200
        raise AssertionError(f"unerwartetes Skript: {script[:60]}")


def _find(h2, spotify_title="Kick Back", spotify_len=200, artist="Amazingblaze", all_artists=None, **page):
    """(Ergebnis, errored, Log) des echten find_upgrade fuer EINEN Kandidaten."""
    lines = []
    bc = BandcampSearch(log=lines.append)
    with mock.patch.object(bc, "_search", return_value=[URL]), \
         mock.patch.object(bc_mod, "make_firefox_driver", side_effect=lambda *a, **k: _TrackPage(h2, **page)), \
         mock.patch.object(bc_mod, "safe_quit_driver"), \
         mock.patch.object(bc_mod.time, "sleep"), \
         mock.patch.object(bc_mod.traceback, "print_exc"):
        result = bc.find_upgrade(artist, spotify_title, spotify_len, all_artists=all_artists or [artist])
    return result, bc.errored, lines


class FassungTests(unittest.TestCase):
    """Audit 30.11.2026, bandcamp.py:249: Versions-Zusaetze
    (Slowed, Live, Remaster ...) wurden gar nicht geprueft — die
    Slowed- oder Live-Fassung ersetzte das Original in der Playlist."""

    def test_versions_zusaetze_sind_kein_upgrade_des_originals(self):
        """Audit 30.11.2026, bandcamp.py:249: '(Slowed + Reverb)', '(Live)',
        '(Remastered)' usw. gingen als Upgrade von 'Kick Back' durch."""
        for h2 in ("Kick Back (Slowed + Reverb)", "Kick Back (Slowed)", "Kick Back (Sped Up)",
                   "Kick Back (Nightcore)", "Kick Back (Live)", "Kick Back (Live at Defqon)",
                   "Kick Back (Acoustic)", "Kick Back (Remastered)", "Kick Back [Instrumental]",
                   "Kick Back (Acapella)"):
            with self.subTest(h2=h2):
                result, errored, _ = _find(h2)
                self.assertIsNone(result)
                self.assertFalse(errored)

    def test_original_ist_kein_upgrade_einer_slowed_fassung(self):
        """Audit 30.11.2026, bandcamp.py:249 (Gegenrichtung): Spotify
        'Kick Back (Slowed)' wurde durch das Original bzw. Extended ersetzt."""
        for h2 in ("Kick Back", "Kick Back (Extended Mix)"):
            with self.subTest(h2=h2):
                self.assertIsNone(_find(h2, spotify_title="Kick Back (Slowed)")[0])

    def test_extended_des_originals_wird_weiter_gefunden(self):
        for h2 in ("Kick Back (Extended Mix)", "Kick Back", "Amazingblaze - Kick Back (Extended Mix)"):
            with self.subTest(h2=h2):
                self.assertEqual(_find(h2)[0], (URL, 400))
        self.assertEqual(_find("Kick Back (Extended Mix)", spotify_title="Kick Back - Radio Edit")[0],
                         (URL, 400))

    def test_gleiche_fassung_auf_beiden_seiten_bleibt_ein_fund(self):
        self.assertEqual(_find("Kick Back (Live) (Extended Mix)", spotify_title="Kick Back - Live")[0],
                         (URL, 400))


class RemixTests(unittest.TestCase):
    """Audit 30.11.2026, bandcamp.py:610: nur die letzte runde
    Klammer galt als Mix — fremde Remixe, VIPs und Edits ersetzten das
    Original."""

    def test_fremde_remixe_und_edits_sind_kein_upgrade_des_originals(self):
        """Audit 30.11.2026, bandcamp.py:610: '[Someone Remix]', VIP ohne
        Klammer, '(Someone Edit)', '(Mashup)' u.a. galten als Extended des
        Originals."""
        for h2 in ("Kick Back [Someone Remix]", "Kick Back (Someone Remix) (Extended Mix)",
                   "Kick Back (Someone Edit)", "Kick Back VIP", "Kick Back [VIP]",
                   "Kick Back [Someone Rework]", "Kick Back (Hardstyle Edit)", "Kick Back (Mashup)",
                   "Kick Back (Someone VIP) (Extended Mix)", "Kick Back - Someone Remix"):
            with self.subTest(h2=h2):
                result, errored, _ = _find(h2)
                self.assertIsNone(result)
                self.assertFalse(errored)

    def test_original_ist_kein_upgrade_eines_vip(self):
        """Audit 30.11.2026, bandcamp.py:610 (Gegenrichtung): Spotify
        'Kick Back VIP' wurde durch 'Kick Back (Extended Mix)' ersetzt."""
        for h2 in ("Kick Back", "Kick Back (Extended Mix)"):
            with self.subTest(h2=h2):
                self.assertIsNone(_find(h2, spotify_title="Kick Back VIP")[0])

    def test_derselbe_remix_als_extended_wird_gefunden(self):
        spotify = "Kick Back (Someone Remix)"
        for h2 in ("Kick Back (Someone Remix) (Extended Mix)", "Kick Back [Someone Remix] (Extended Mix)",
                   "Kick Back (Someone Extended Remix)"):
            with self.subTest(h2=h2):
                self.assertEqual(_find(h2, spotify_title=spotify)[0], (URL, 400))
        self.assertIsNone(_find("Kick Back (Other Remix) (Extended Mix)", spotify_title=spotify)[0])


class TitelMixSegmentTests(unittest.TestCase):
    """Audit 30.11.2026, Nachtrag 1 (bandcamp.py:615-621)."""

    def test_titel_mit_mix_segment_ohne_artist_wird_gefunden(self):
        """Audit 30.11.2026, Nachtrag 1: 'Kick Back - Extended Mix' wurde am
        ' - ' in Artist 'Kick Back' und Titel 'Extended Mix' zerlegt und als
        'Titel passt nicht' still verworfen."""
        for h2 in ("Kick Back - Extended Mix", "Kick Back - Extended", "Kick Back - Original Mix"):
            with self.subTest(h2=h2):
                result, errored, _ = _find(h2)
                self.assertEqual(result, (URL, 400))
                self.assertFalse(errored)

    def test_artist_titel_mix_wird_weiter_getrennt(self):
        self.assertEqual(_find("Amazingblaze - Kick Back - Extended Mix")[0], (URL, 400))
        # 'Radio Silence' ist ein Titel, kein Mix-Segment.
        self.assertIsNone(_find("Radio - Silence", spotify_title="Silence", artist="Amazingblaze")[0])


class TitelNachbarTests(unittest.TestCase):
    """Audit 30.11.2026, bandcamp.py:219."""

    def test_nachbartitel_desselben_artists_sind_kein_fund(self):
        """Audit 30.11.2026, bandcamp.py:219: Fuzz >= 80 liess 'Into The
        Light' fuer 'Into The Night' (92.9) und aehnliche Nachbartitel als
        Upgrade durch."""
        for sp, h2 in (("Into The Night", "Into The Light"), ("Paranoia", "Paranoid"),
                       ("Without You", "With You"), ("Mind Control", "Mind Controller"),
                       ("Let Go", "Let It Go")):
            with self.subTest(sp=sp, h2=h2):
                self.assertIsNone(_find(h2, spotify_title=sp)[0])

    def test_schreibvarianten_bleiben_ein_fund(self):
        for sp, h2 in (("Colour", "Color (Extended Mix)"), ("Into The Night", "Into Night"),
                       ("Rock & Roll", "Rock and Roll (Extended Mix)"), ("Fire Pt. 2", "Fire Part 2"),
                       ("Kick Back (feat. X)", "Kick Back (Extended Mix)")):
            with self.subTest(sp=sp, h2=h2):
                self.assertEqual(_find(h2, spotify_title=sp)[0], (URL, 400))


class FremderH2ArtistTests(unittest.TestCase):
    """Audit 30.11.2026, bandcamp.py:241."""

    def test_fremder_h2_artist_auf_der_eigenen_seite_ist_kein_fund(self):
        """Audit 30.11.2026, bandcamp.py:241: h2 'Mbk Heem - Paranoia' auf
        mbk.bandcamp.com wurde ueber den Seiten-Artist 'MBK' angenommen."""
        for h2, og in (("Mbk Heem - Paranoia", "Mbk Heem - Paranoia, by MBK"),
                       ("Other Guy - Paranoia (Extended Mix)", None)):
            with self.subTest(h2=h2):
                result, errored, _ = _find(h2, spotify_title="Paranoia", artist="MBK",
                                           band="MBK", og=og)
                self.assertIsNone(result)
                self.assertFalse(errored)

    def test_eigener_name_im_h2_und_label_seite_bleiben_ein_fund(self):
        self.assertEqual(_find("MBK - Paranoia", spotify_title="Paranoia", artist="MBK", band="MBK")[0],
                         (URL, 400))
        self.assertEqual(_find("Paranoia (Extended Mix)", spotify_title="Paranoia", artist="MBK",
                               band="Some Label", og="Paranoia (Extended Mix), by MBK")[0],
                         (URL, 400))


class LaengeTests(unittest.TestCase):
    """Audit 30.11.2026, bandcamp.py:627."""

    def test_unlesbare_laenge_ist_unvollstaendig_statt_nicht_laenger(self):
        """Audit 30.11.2026, bandcamp.py:627: leere, '00:00' oder kaputte
        Laenge galt als 'Nicht länger' ohne errored — der richtige Track
        landete in der Skip-Liste."""
        for total in ("", "00:00", "--:--", "abc"):
            with self.subTest(total=total):
                result, errored, lines = _find("Kick Back (Extended Mix)", time_total=total)
                self.assertIsNone(result)
                self.assertTrue(errored)
                self.assertFalse(any("Nicht länger" in line for line in lines), lines)

    def test_laenge_mit_stunden_wird_gelesen(self):
        """Audit 30.11.2026, bandcamp.py:627: '1:02:03' ergab None.

        Umgestellt 04.12.2026: 3723 s gegen 200 s liegt ueber
        der Laengen-Obergrenze (utils.exceeds_max_len) und ist kein Fund
        mehr; gelesen wird die Laenge weiter (sie steht im Log, kein
        errored). Mit einer Spotify-Laenge, zu der 3723 s passt, bleibt es
        ein Fund."""
        result, errored, lines = _find("Kick Back (Extended Mix)", time_total="1:02:03")
        self.assertIsNone(result)
        self.assertFalse(errored)
        self.assertTrue(any("(3723s)" in line and "zu lang" in line for line in lines), lines)
        result, errored, _ = _find("Kick Back (Extended Mix)", spotify_len=1500, time_total="1:02:03")
        self.assertEqual(result, (URL, 3723))
        self.assertFalse(errored)

    def test_fehlendes_laengen_element_bleibt_sauber_nicht_laenger(self):
        # Nicht abspielbarer Track: keine Laenge wird je lesbar — errored
        # hielte ihn in jedem Lauf fest.
        result, errored, _ = _find("Kick Back (Extended Mix)", time_total=None)
        self.assertIsNone(result)
        self.assertFalse(errored)

    def test_kuerzere_laenge_bleibt_nicht_laenger(self):
        result, errored, lines = _find("Kick Back (Extended Mix)", time_total="03:00")
        self.assertIsNone(result)
        self.assertFalse(errored)
        self.assertTrue(any("Nicht länger" in line for line in lines), lines)



class GegenpruefungTests(unittest.TestCase):
    """Gegenpruefung 01.12.2026."""

    def test_fremder_og_artist_auf_der_eigenen_seite_ist_kein_fund(self):
        """Audit 30.11.2026, bandcamp.py:304: h2 'Paranoia' ohne
        Artist, og 'Paranoia, by Mbk Heem' auf mbk.bandcamp.com — der
        Seiten-Artist 'MBK' ueberstimmte den fremden Track-Artist."""
        for h2, og in (("Paranoia", "Paranoia, by Mbk Heem"),
                       ("Paranoia (Extended Mix)", "Paranoia (Extended Mix), by Other Guy")):
            with self.subTest(h2=h2):
                result, errored, _ = _find(h2, spotify_title="Paranoia", artist="MBK",
                                           band="MBK", og=og)
                self.assertIsNone(result)
                self.assertFalse(errored)

    def test_label_name_in_og_bleibt_ein_fund(self):
        # Label-Compilation: og nennt das Label (= Seiten-Artist), der h2 den Artist.
        self.assertEqual(_find("MBK - Paranoia", spotify_title="Paranoia", artist="MBK",
                               band="Some Label", og="MBK - Paranoia, by Some Label")[0],
                         (URL, 400))
        self.assertEqual(_find("Paranoia", spotify_title="Paranoia", artist="MBK",
                               band="MBK", og="Paranoia, by MBK")[0], (URL, 400))

    def test_h2_credit_ohne_erst_artist_ist_kein_fund(self):
        """Audit 30.11.2026, bandcamp.py:304: der Kommentar sprach
        nur vom 'fremden' Artist; verworfen wird auch ein h2-Credit ohne den
        Erst-Artist (artist_credit_matches) — so gewollt, hier festgehalten."""
        result, errored, _ = _find("Ran-D - Kick Back", all_artists=["Amazingblaze", "Ran-D"],
                                   band="Some Label", og="Kick Back, by Amazingblaze")
        self.assertIsNone(result)
        self.assertFalse(errored)

    def test_kurze_nachbartitel_sind_kein_fund(self):
        """Audit 30.11.2026, bandcamp.py:152: Plural/Praefix
        (ratio >= 90), wiederholte Woerter (Mengenvergleich) und vertauschte
        Wortfolge galten als derselbe Titel."""
        for sp, h2 in (("Closer", "Close"), ("Ghost", "Ghosts"), ("Angel", "Angels"),
                       ("Monster", "Monsters"), ("Lights", "Light"), ("Believe", "Believer"),
                       ("Unstoppable", "Stoppable"), ("Na Na Na", "Na Na Na Na"),
                       ("Yeah Yeah Yeah", "Yeah Yeah Yeah Yeah"), ("You And Me", "Me And You")):
            with self.subTest(sp=sp, h2=h2):
                result, errored, _ = _find(h2, spotify_title=sp)
                self.assertIsNone(result)
                self.assertFalse(errored)

    def test_weggelassenes_g_bleibt_ein_fund(self):
        self.assertEqual(_find("Loving You (Extended Mix)", spotify_title="Lovin' You")[0], (URL, 400))

    def test_feat_im_h2_artist_wird_getrennt(self):
        """Audit 30.11.2026, bandcamp.py:758: 'Artist feat. X -
        Titel' wurde nicht mehr getrennt (clean_base_title schneidet ab
        'feat.' alles ab), der richtige Label-Track galt als 'Titel passt
        nicht'."""
        for h2 in ("Amazingblaze feat. Jabul - Kick Back", "Amazingblaze ft. Jabul - Kick Back",
                   "Amazingblaze featuring Jabul - Kick Back (Extended Mix)"):
            with self.subTest(h2=h2):
                self.assertEqual(_find(h2, all_artists=["Amazingblaze", "Jabul"], band="Some Label",
                                       og="Kick Back, by Amazingblaze")[0], (URL, 400))

    def test_fassungs_wort_in_der_letzten_klammer_bleibt_ein_fund(self):
        """Audit 30.11.2026, bandcamp.py:271: die BC-Basis ohne
        letzte Klammer verlor 'VIP'/'Live'/'Hardstyle', die Spotify-Basis
        nicht — dieselbe Fassung galt als 'Titel passt nicht'."""
        for sp, h2 in (("Kick Back (VIP)", "Kick Back (VIP)"),
                       ("Into The Night - Live", "Into The Night (Live)"),
                       ("Last Night On Earth - Pro Mix", "Last Night On Earth (Pro Mix)"),
                       ("Children Of The Night (Hardstyle Edit)",
                        "Children Of The Night (Hardstyle Extended Mix)")):
            with self.subTest(sp=sp, h2=h2):
                self.assertEqual(_find(h2, spotify_title=sp)[0], (URL, 400))

    def test_apostroph_schreibweisen_bleiben_ein_fund(self):
        """Audit 30.11.2026, bandcamp.py:149: "Don't" wurde zu
        'don t', 'Dont' zu 'dont' — das Fragment 't' fand kein Gegenwort."""
        for sp, h2 in (("Don't Stop", "Dont Stop (Extended Mix)"), ("It's My Life", "Its My Life"),
                       ("Its My Life", "It’s My Life"), ("I'm Alive", "Im Alive")):
            with self.subTest(sp=sp, h2=h2):
                self.assertEqual(_find(h2, spotify_title=sp)[0], (URL, 400))

if __name__ == "__main__":
    unittest.main()
