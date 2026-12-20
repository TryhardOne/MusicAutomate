"""Bandcamp: Gegenpruefung 01.12.2026 zur wieder laufenden
Suchseite (Vorab-Besuch, Kandidaten-Grenze, Fassungspruefung)."""

import unittest
from unittest import mock

from musicautomate.shops.bandcamp import BandcampSearch
from tests import test_bandcamp_search_blocked as base
from tests.test_audit_bandcamp_seite import _find
from tests.test_bandcamp_vorab_besuch import CookieDriver, WARMUP_URL, SEARCH_URL


class NeuproduktionTests(unittest.TestCase):
    """bandcamp.py:403 (find_upgrade -> utils.same_version): eine
    Neuproduktion mit 'Reboot', 'Reloaded', 'Rebirth', 'Redux', 'Revisited',
    'Rerub' oder 'Version 2' in der LETZTEN Klammer galt als dieselbe Fassung
    wie das Original (same_version kennt die Woerter nicht) und war, laenger,
    ein Upgrade. Die wieder laufende Suchseite liefert solche Kandidaten.
    shops/utils.py bleibt dabei unveraendert -> Sperre in bandcamp.py."""

    def test_neuproduktion_ist_kein_upgrade_des_originals(self):
        for h2 in ("Kick Back (2024 Reboot)", "Kick Back (Reboot)", "Kick Back (Rebooted)",
                   "Kick Back (Reloaded)", "Kick Back (2023 Reloaded)", "Kick Back (Rebirth)",
                   "Kick Back (Redux)", "Kick Back (Revisited)", "Kick Back (Rerub)",
                   "Kick Back (Re-Rub)", "Kick Back (Version 2)", "Kick Back (V2)",
                   "Kick Back (Hardstyle Reboot)"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertIsNone(result, lines)
                self.assertFalse(errored)

    def test_dieselbe_neuproduktion_bleibt_ein_fund(self):
        result, _, lines = _find("Kick Back (2024 Reboot) (Extended Mix)", spotify_title="Kick Back - 2024 Reboot")
        self.assertIsNotNone(result, lines)

    def test_original_ist_kein_upgrade_der_neuproduktion(self):
        result, _, lines = _find("Kick Back", spotify_title="Kick Back (Reloaded) - Radio Edit")
        self.assertIsNone(result, lines)

    def test_extended_des_originals_bleibt_ein_fund(self):
        result, _, lines = _find("Kick Back (Extended Mix)")
        self.assertIsNotNone(result, lines)


class LetzteKlammerTests(unittest.TestCase):
    """bandcamp.py:346-376 (find_upgrade, Titelvergleich), gemessen am
    02.12.2026. Root-Cause: _parse_page trennt die LETZTE Klammer der
    Bandcamp-Seite als 'mix' ab; verglichen wurde der Bandcamp-Titel OHNE sie
    gegen den ganzen Spotify-Titel. Ein unbekannter Zusatz nur auf der
    Bandcamp-Seite ('(Uptempo)', '(Kicks Only)', '(Reimagined)') fiel so unter
    den Tisch, die laengere andere Fassung galt als Upgrade; trugen BEIDE
    Seiten den Zusatz, hiess es 'Titel passt nicht'. Die Sperrliste fuer
    'Reboot' & Co. (01.12.) deckte nur sieben Woerter ab. Jetzt:
    ganzer Titel gegen ganzen Titel wie in den anderen Shops — reine
    Mix-Angaben streicht clean_base_title selbst."""

    def test_unbekannter_zusatz_nur_auf_bandcamp_ist_kein_upgrade(self):
        for h2 in ("Kick Back (Uptempo)", "Kick Back (Kicks Only)", "Kick Back (Reimagined)",
                   "Kick Back (Hardcore)", "Kick Back (Raw)", "Kick Back (Symphonic)", "Kick Back (2024)",
                   "Kick Back (Anniversary Edition)", "Kick Back (Preview)", "Kick Back (Tool)",
                   "Kick Back (Anthem)", "Kick Back (Refresh)", "Kick Back (Encore)"):
            with self.subTest(h2=h2):
                result, errored, lines = _find(h2)
                self.assertIsNone(result, lines)
                self.assertFalse(errored)

    def test_reine_mix_angaben_bleiben_ein_fund(self):
        for h2 in ("Kick Back (Extended Mix)", "Kick Back (Original Mix)", "Kick Back (Extended)",
                   "Kick Back (Club Mix)", "Kick Back (Free Download)", "Kick Back (feat. Someone)",
                   "Kick Back (Full Version)", "Kick Back (Long Version)", "Kick Back (Original)"):
            with self.subTest(h2=h2):
                result, _, lines = _find(h2)
                self.assertIsNotNone(result, lines)

    def test_zusatz_auf_beiden_seiten_bleibt_derselbe_track(self):
        for h2, sp in (("Kick Back (Uptempo)", "Kick Back (Uptempo)"),
                       ("Kick Back (Official Defqon.1 Anthem)", "Kick Back (Official Defqon.1 Anthem)"),
                       ("Kick Back (Uptempo) (Extended Mix)", "Kick Back (Uptempo)"),
                       ("Kick Back (Reimagined)", "Kick Back - Reimagined"),
                       ("Kick Back (Hardstyle Edit)", "Kick Back - Hardstyle Edit"),
                       ("Kick Back (Live)", "Kick Back - Live"),
                       ("Kick Back (2024)", "Kick Back 2024"),
                       ("Kick Back (VIP)", "Kick Back (VIP)")):
            with self.subTest(h2=h2, sp=sp):
                result, _, lines = _find(h2, spotify_title=sp)
                self.assertIsNotNone(result, lines)


class KappungTests(base._Case):
    """bandcamp.py:305-306 (find_upgrade, Kappung auf MAX_SEARCH_LINKS):
    _link_rank ordnete nur nach dem Slug; 14 fremde '<titel>-extended-mix'
    standen vor dem richtigen Track auf der Seite des Artists, er fiel weg,
    und der Track landete ohne errored ('sauber nichts') in der Skip-Liste."""

    def _run(self, anchors, artist, title, sp_len, parse):
        driver = base.FakeDriver({base.SEARCH_URL: {"status": 200, "title": "s", "anchors": anchors}})
        self._patched(driver)
        bc = self._search()
        with mock.patch.object(bc, "_search", return_value=anchors), \
                mock.patch.object(bc, "_parse_page", side_effect=parse) as p:
            result = bc.find_upgrade(artist, title, sp_len)
        return result, bc.errored, [c.args[0] for c in p.call_args_list]

    def test_seite_des_artists_vor_fremden_extended(self):
        own = "https://efesian.bandcamp.com/track/hardcore"
        urls = [f"https://other{i}.bandcamp.com/track/hardcore-extended-mix" for i in range(14)] + [own]

        def parse(u):
            mine = u == own
            return {"title": "Hardcore", "artist": None, "track_artist": "EFESIAN" if mine else "Other",
                    "page_artist": "EFESIAN" if mine else "Other", "length": 284,
                    "mix": None if mine else "Extended Mix", "length_unreadable": False}
        result, errored, checked = self._run(urls, "EFESIAN", "Hardcore - Radio Edit", 180, parse)
        self.assertEqual(result, (own, 284))
        self.assertEqual(checked[0], own)

    def test_amazingblaze_original_laenger_nicht_abgeschnitten(self):
        own = base.TRACK
        urls = [f"https://x{i}.bandcamp.com/track/kick-back-extended-mix" for i in range(14)] + [own]

        def parse(u):
            if u == own:
                return {"title": "Kick Back", "artist": None, "page_artist": "Amazingblaze",
                        "length": 300, "mix": None}
            return {"title": "Kick Back", "artist": None, "page_artist": "Other Guy",
                    "length": 300, "mix": "Extended Mix"}
        result, _, _ = self._run(urls, "Amazingblaze", "Kick Back", 213, parse)
        self.assertEqual(result, (own, 300))

    def test_abgeschnittene_passende_kandidaten_machen_die_suche_unvollstaendig(self):
        """Bleiben nach der Kappung Kandidaten mit passendem Titel ungeprueft
        und gibt es keinen Fund: unvollstaendig (errored), nicht in die
        Skip-Liste."""
        urls = [f"https://other{i}.bandcamp.com/track/hardcore-extended-mix" for i in range(20)]

        def parse(u):
            return {"title": "Hardcore", "artist": None, "track_artist": "Other", "page_artist": "Other",
                    "length": 284, "mix": "Extended Mix", "length_unreadable": False}
        result, errored, checked = self._run(urls, "EFESIAN", "Hardcore - Radio Edit", 180, parse)
        self.assertIsNone(result)
        self.assertEqual(len(checked), BandcampSearch.MAX_SEARCH_LINKS)
        self.assertTrue(errored)

    def test_gesuchter_remix_auf_der_seite_des_artists_faellt_nicht_weg(self):
        """Nachtrag 01.12.2026 (bandcamp.py:330-338, rank()). Root-Cause:
        bei einer Remix-Suche ist der Basistitel 'kick back'; der Slug des
        gesuchten Remixes ('kick-back-someone-remix') galt nicht als passend
        und rutschte hinter 14 fremde '<titel>-extended-mix' — abgeschnitten,
        ohne errored, der Track landete in der Skip-Liste."""
        own = "https://amazingblaze.bandcamp.com/track/kick-back-someone-remix"
        urls = [f"https://x{i}.bandcamp.com/track/kick-back-extended-mix" for i in range(14)] + [own]

        def parse(u):
            if u == own:
                return {"title": "Kick Back", "artist": None, "track_artist": "Amazingblaze",
                        "page_artist": "Amazingblaze", "length": 300, "mix": "Someone Remix",
                        "length_unreadable": False}
            return {"title": "Kick Back", "artist": None, "track_artist": "Other Guy",
                    "page_artist": "Other Guy", "length": 300, "mix": "Extended Mix",
                    "length_unreadable": False}
        result, errored, checked = self._run(urls, "Amazingblaze", "Kick Back - Someone Remix", 213, parse)
        self.assertEqual(checked[0], own)
        self.assertEqual(result, (own, 300))

    def test_seite_des_artists_kommt_immer_zuerst_auch_mit_nummer_im_slug(self):
        """Nachtrag 01.12.2026 (bandcamp.py:330-343, slug_fits): Bandcamp
        haengt bei doppeltem Titel eine laufende Nummer an ('hardcore-2'); so
        ein Link auf der Seite des Artists galt nicht als passend und fiel
        hinter 14 fremden Treffern still weg."""
        own = "https://efesian.bandcamp.com/track/hardcore-2"
        urls = [f"https://other{i}.bandcamp.com/track/hardcore-extended-mix" for i in range(14)] + [own]

        def parse(u):
            mine = u == own
            return {"title": "Hardcore", "artist": None, "track_artist": "EFESIAN" if mine else "Other",
                    "page_artist": "EFESIAN" if mine else "Other", "length": 284,
                    "mix": "Extended Mix", "length_unreadable": False}
        result, errored, checked = self._run(urls, "EFESIAN", "Hardcore - Radio Edit", 180, parse)
        self.assertEqual(checked[0], own)
        self.assertEqual(result, (own, 284))

    def test_label_slug_mit_vorangestelltem_artist_geht_vor_fremde_treffer(self):
        """Nachtrag 01.12.2026 (bandcamp.py:330-343): Label-Seiten
        stellen den Artist in den Slug ('efesian-hardcore-extended-mix'); der
        Link galt nicht als passend, stand hinter 14 fremden und fiel weg."""
        label = "https://somelabel.bandcamp.com/track/efesian-hardcore-extended-mix"
        urls = [f"https://other{i}.bandcamp.com/track/hardcore-extended-mix" for i in range(14)] + [label]

        def parse(u):
            mine = u == label
            return {"title": "Hardcore", "artist": "EFESIAN" if mine else None,
                    "track_artist": "EFESIAN" if mine else "Other", "page_artist": "Some Label" if mine else "Other",
                    "length": 284, "mix": "Extended Mix", "length_unreadable": False}
        result, errored, checked = self._run(urls, "EFESIAN", "Hardcore - Radio Edit", 180, parse)
        self.assertEqual(checked[0], label)

    def test_abgeschnittene_seite_des_artists_macht_die_suche_unvollstaendig(self):
        """Bleibt ein Link auf der Seite des Artists ungeprueft (mehr als die
        Obergrenze) und gibt es keinen Fund: unvollstaendig, nicht Skip-Liste.
        Umgestellt 02.12.2026: der Slug traegt ein Titelwort ('hardcore-anthem');
        eigene Links mit klar anderem Titel zaehlen nicht mehr (Gegenpruefung
        02.12.2026, bandcamp.py:364, test_bandcamp_pruefer_0212)."""
        urls = [f"https://efesian.bandcamp.com/track/hardcore-anthem-{i}" for i in range(BandcampSearch.MAX_SEARCH_LINKS + 3)]

        def parse(u):
            return {"title": "Anderes Stueck", "artist": None, "track_artist": "EFESIAN", "page_artist": "EFESIAN",
                    "length": 284, "mix": None, "length_unreadable": False}
        result, errored, checked = self._run(urls, "EFESIAN", "Hardcore - Radio Edit", 180, parse)
        self.assertIsNone(result)
        self.assertTrue(errored)

    def test_abgeschnittene_fremde_titel_bleiben_sauber(self):
        """Fallen nur Links mit anderem Titel weg, bleibt die Suche vollstaendig."""
        urls = [f"https://other{i}.bandcamp.com/track/something-else-{i}" for i in range(20)]

        def parse(u):
            return {"title": "Something Else", "artist": None, "track_artist": "Other",
                    "page_artist": "Other", "length": 284, "mix": None, "length_unreadable": False}
        result, errored, _ = self._run(urls, "EFESIAN", "Hardcore - Radio Edit", 180, parse)
        self.assertIsNone(result)
        self.assertFalse(errored)


class VorabBesuchFehlerTests(base._Case):
    """bandcamp.py:471-501 (_search, warmups_left ueber beide Versuche):
    ein voruebergehender Fehler (Timeout beim Vorab-Besuch) liess den zweiten
    Versuch in einem frischen Browser OHNE Cookie laufen; der sah sicher die
    Zwischenseite, der Vorab-Besuch war verbraucht -> _block_search() sperrte
    die Suchseite fuer den ganzen Finder-Lauf."""

    def _drivers(self):
        drivers = []

        class D(CookieDriver):
            failed = False

            def get(self, url):
                if url == WARMUP_URL and not D.failed:
                    D.failed = True
                    self.visited.append(url)
                    raise TimeoutError("Timed out receiving message from renderer: 20.000")
                super().get(url)

        def make():
            d = D({WARMUP_URL: {"status": 404, "title": "Bandcamp"}})
            drivers.append(d)
            return d
        self._patched(None)
        self.factory.side_effect = make
        return drivers

    def test_timeout_beim_vorab_besuch_sperrt_nicht_den_lauf(self):
        drivers = self._drivers()
        bc = self._search()
        self.assertEqual(bc._search("Amazingblaze", "kick back"), [])
        self.assertFalse(BandcampSearch._search_blocked)
        visited = [u for d in drivers for u in d.visited]
        # Seit 04.12.2026 (Audit BC-06) kommt der Vorab-Besuch vor der Suche:
        # Timeout dort -> zweiter Browser ohne Cookie sucht einmal.
        self.assertEqual(visited, [WARMUP_URL, SEARCH_URL])

    def test_dieser_track_nimmt_den_ersatzweg_der_naechste_die_suche(self):
        drivers = self._drivers()
        bc = self._search()
        with mock.patch.object(bc, "_discover", return_value=[]) as discover:
            self.assertIsNone(bc.find_upgrade("Amazingblaze", "Kick Back - Radio Edit", 213))
        discover.assert_called_once()
        self.assertFalse(bc.errored)
        # Naechster Track: Suchseite wieder versucht, Vorab-Besuch hebt sie.
        bc2 = self._search()
        self.assertEqual(bc2._search("Amazingblaze", "kick back"), [base.TRACK])
        self.assertEqual(drivers[-1].visited, [WARMUP_URL, SEARCH_URL])


if __name__ == "__main__":
    unittest.main()
