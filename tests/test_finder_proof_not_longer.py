"""Finder: ein Treffer in einem Shop, der nicht laenger ist, beweist "kein
laengerer Mix" - auch wenn ein anderer Shop ausfaellt (12.12.2026).

Anlass: Suchen wurden als unvollstaendig gemeldet, obwohl ein anderer Shop
den Track fuehrte und dort nicht laenger war - das haette als Beweis
gereicht, dass es keinen laengeren Mix gibt; unvollstaendig waren sie nur,
weil ein Shop ausgefallen war.

Log eines solchen Laufs (Version 1.18, 6 Tracks, 3 "Fehler"):
  [2/6] Treffer ... NICHT länger (158s): Spotify 158s, Beatport 158s   + Blackreaper HTTP 403
  [5/6] Treffer ... NICHT länger (281s): Beatport 281s, Hardtunes 281s + Blackreaper ruht
  [4/6] Treffer ... NICHT länger (363s): Beatport 363s, Bandcamp 363s  + Blackreaper ruht
Alle drei endeten "Suche unvollständig (Shop-Fehler)" und waeren bei jedem
Lauf wieder durch alle Shops gegangen.

Regel: Fuehrt ein Shop (Beatport, Bandcamp, Hardtunes) den richtigen Track
und er ist dort nicht laenger, und lief die Suche in DIESEM Shop fehlerfrei,
gilt die Suche als vollstaendig: "Kein Ersatz", Skip-Liste mit allen aktiven
Quellen. Nicht als Beweis zaehlen:
- ein Spotify-Treffer (derselbe Track auf einer anderen Veroeffentlichung
  sagt nichts ueber die Shops - genau dafuer gibt es den Finder),
- ein Treffer aus einem Shop, dessen eigene Suche einen Fehler meldete (ein
  zweiter Kandidat dort konnte der laengere sein),
- irgendetwas, wenn Spotify selbst eine laengere Fassung fand und nur der
  Tausch scheiterte.
"""

import unittest

from musicautomate.core import skip_list
from tests.test_skip_list_sources import ALL, SL, _FinderBase

FULL = "TID1\tsources=" + ",".join(ALL) + f"\tdate=2026-12-01\tstand={SL}"
INCOMPLETE = "Suche unvollständig"
PROOF = "nicht länger"


def _not_longer(stub, seconds):
    """Der Shop fuehrt den richtigen Track, er ist nicht laenger."""
    def find_upgrade(self, *_a, **_k):
        self.not_longer_len = seconds
        return None
    stub.find_upgrade = find_upgrade


class _Base(_FinderBase):
    def fail(self, *names):
        for name in names:
            self.stubs[name + "Search"].errored_flag = True

    def hit(self, name, seconds):
        _not_longer(self.stubs[name + "Search"], seconds)

    def proof_lines(self):
        return [m for m in self.logs if PROOF in m and "gilt" in m]

    def assert_complete(self, result):
        self.assertEqual(result, "not_found", self.logs)
        self.assertEqual(self.lines(), [FULL])
        self.assertEqual(self.states[-1], ("TID1", "bad", "Kein Ersatz"))
        self.assertFalse([m for m in self.logs if INCOMPLETE in m], self.logs)
        self.assertTrue(any("Kein Ersatz gefunden." in m for m in self.logs), self.logs)

    def assert_incomplete(self, result):
        self.assertEqual(result, "error", self.logs)
        self.assertFalse(self.file.exists() and self.lines(), "nichts in die Skip-Liste")
        self.assertEqual(self.states[-1], ("TID1", "warn", "Unvollständig"))
        self.assertEqual(len([m for m in self.logs if INCOMPLETE in m]), 1, self.logs)
        self.assertEqual(self.proof_lines(), [])


class TestFaelleAusDemLog(_Base):
    def test_beatport_treffer_blackreaper_gesperrt(self):
        """[2/6]: Spotify 158s, Beatport 158s; Blackreaper HTTP 403."""
        self.hit("Spotify", 158)
        self.hit("Beatport", 158)
        self.fail("Blackreaper")
        self.assert_complete(self.run_track(self.finder()))
        line, = self.proof_lines()
        self.assertIn("Blackreaper", line)
        self.assertIn("Beatport 158s", line)
        self.assertNotIn("Spotify", line, "Spotify ist kein Beweis und nicht ausgefallen")

    def test_beatport_und_hardtunes_treffer_blackreaper_ruht(self):
        """[5/6]: Beatport 281s, Hardtunes 281s; Blackreaper ruht."""
        self.hit("Beatport", 281)
        self.hit("Hardtunes", 281)
        self.fail("Blackreaper")
        self.assert_complete(self.run_track(self.finder()))
        line, = self.proof_lines()
        self.assertIn("Beatport 281s", line)
        self.assertIn("Hardtunes 281s", line)

    def test_bandcamp_treffer_blackreaper_ruht(self):
        """[4/6] ohne Beatport: der Bandcamp-Treffer allein reicht."""
        self.hit("Bandcamp", 363)
        self.fail("Blackreaper")
        self.assert_complete(self.run_track(self.finder()))


class TestWasAlsBeweisZaehlt(_Base):
    def test_jeder_shop_mit_laengenvergleich(self):
        for proof in ("Beatport", "Bandcamp", "Hardtunes"):
            for failed in ("Spotify", "SoundCloud", "Hypeddit", "Beatport", "Bandcamp", "Hardtunes", "Blackreaper"):
                if failed == proof:
                    continue
                with self.subTest(beweis=proof, ausfall=failed):
                    self.setUp()
                    try:
                        self.hit(proof, 200)
                        self.fail(failed)
                        self.assert_complete(self.run_track(self.finder()))
                        line, = self.proof_lines()
                        self.assertIn(failed, line)
                        self.assertIn(f"{proof} 200s", line)
                    finally:
                        self.doCleanups()

    def test_spotify_treffer_allein_ist_kein_beweis(self):
        self.hit("Spotify", 200)
        self.fail("Blackreaper")
        self.assert_incomplete(self.run_track(self.finder()))

    def test_treffer_aus_dem_shop_der_selbst_einen_fehler_meldet_ist_kein_beweis(self):
        """Bandcamp: ein Kandidat nicht laenger, ein zweiter nicht lesbar -
        der zweite konnte der laengere sein."""
        self.hit("Bandcamp", 200)
        self.fail("Bandcamp")
        self.assert_incomplete(self.run_track(self.finder()))

    def test_fehler_im_beweis_shop_und_ein_zweiter_sauberer_beweis(self):
        self.hit("Bandcamp", 200)
        self.fail("Bandcamp")
        self.hit("Hardtunes", 200)
        self.assert_complete(self.run_track(self.finder()))
        line, = self.proof_lines()
        self.assertIn("Hardtunes 200s", line)
        self.assertNotIn("Bandcamp 200s", line)

    def test_ohne_treffer_bleibt_ein_ausfall_unvollstaendig(self):
        self.fail("Blackreaper")
        self.assert_incomplete(self.run_track(self.finder()))

    def test_mehrere_ausfaelle_werden_alle_genannt(self):
        self.hit("Beatport", 200)
        self.fail("Hypeddit", "Bandcamp", "Blackreaper")
        self.assert_complete(self.run_track(self.finder()))
        line, = self.proof_lines()
        for name in ("Hypeddit", "Bandcamp", "Blackreaper"):
            self.assertIn(name, line)

    def test_gescheiterter_spotify_tausch_bleibt_ein_fehler(self):
        """Spotify HAT eine laengere Fassung, nur der Tausch scheiterte: der
        naechste Lauf muss ihn wiederholen, kein Shop-Treffer aendert das."""
        self.stubs["SpotifySearch"].find_upgrade = lambda *_a, **_k: ("https://open.spotify.com/track/NEU", 400, "NEU")
        self.hit("Beatport", 200)
        f = self.finder()
        f._swap_in_playlist = lambda *_a, **_k: False
        f._build_playlist_entry = lambda _item: None
        self.assert_incomplete(self.run_track(f))

    def test_gescheiterter_tausch_und_ein_ausgefallener_shop(self):
        """Derselbe Fall, dazu faellt ein Shop aus und ein anderer hat den
        Track gleich lang: der Beweis wiegt nur den Shop-Ausfall auf."""
        self.stubs["SpotifySearch"].find_upgrade = lambda *_a, **_k: ("https://open.spotify.com/track/NEU", 400, "NEU")
        self.hit("Beatport", 200)
        self.fail("Blackreaper")
        f = self.finder()
        f._swap_in_playlist = lambda *_a, **_k: False
        f._build_playlist_entry = lambda _item: None
        self.assert_incomplete(self.run_track(f))


class TestUnveraendert(_Base):
    def test_treffer_ohne_ausfall_schreibt_keine_beweis_zeile(self):
        self.hit("Beatport", 200)
        result = self.run_track(self.finder())
        self.assertEqual(result, "not_found")
        self.assertEqual(self.lines(), [FULL])
        self.assertEqual(self.proof_lines(), [])
        self.assertTrue(any("NICHT länger als das Original" in m for m in self.logs))

    def test_fund_bleibt_fund(self):
        self.fail("Beatport")
        self.hit("Bandcamp", 200)
        self.stubs["HardtunesSearch"].find_upgrade = lambda *_a, **_k: ("https://www.hardtunes.com/tunes/x/1", 400)
        f = self.finder()
        f._link_queue = []
        self.assertEqual(self.run_track(f), "found")
        self.assertEqual(self.proof_lines(), [])
        self.assertIn("TID1", skip_list.load_found_ids())

    def test_nachsuche_mit_beweis_ergaenzt_den_eintrag(self):
        """Eintrag mit weniger Quellen: die Nachsuche endet dank Beweis
        vollstaendig, der Satz waechst auf alle aktiven Quellen."""
        self.write(f"TID1\tsources=spotify\tdate=2026-11-01\tstand={SL}")
        self.hit("Beatport", 200)
        self.fail("Blackreaper")
        result = self.run_track(self.finder())
        self.assertEqual(result, "not_found")
        self.assertEqual(self.lines(), [FULL])

    def test_abgeschalteter_beweis_shop_zaehlt_nicht(self):
        self.hit("Beatport", 200)
        self.fail("Blackreaper")
        self.assert_incomplete(self.run_track(self.finder(off=("beatport",))))

    def test_shop_search_meldet_weiter_zwei_werte(self):
        """_shop_search bleibt aufrufbar wie bisher (found, errored); die
        Namen der ausgefallenen Shops kommen ueber failed=."""
        self.fail("Bandcamp", "Blackreaper")
        f = self.finder()
        failed = []
        self.assertEqual(f._shop_search("Song", "Artist", 200, "[1/1]", [], "", failed=failed), (False, True))
        self.assertEqual(failed, ["Bandcamp", "Blackreaper"])
        self.assertEqual(f._shop_search("Song", "Artist", 200, "[1/1]", [], ""), (False, True))


if __name__ == "__main__":
    unittest.main()
