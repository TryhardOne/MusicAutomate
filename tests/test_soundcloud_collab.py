"""SoundCloud: Collab-Tracks (all_artists) wie bei Bandcamp/Hardtunes.

Anlass (Review 2026-11): Der Finder reichte SoundCloud nur den Erst-Artist.
Fuer einen Spotify-Collab ["Benefice", "Enfor"] - "Halloween" ging dadurch
ein vorhandener Free Download verloren:
(1) Upload "Benefice & Enfor - Halloween" bzw. "Benefice x Enfor - Halloween"
    fiel mit "Titel passt nicht" raus — _strip_artist_from_title strich nur
    das Praefix "benefice<sep>", der Credit blieb im Titel (Score ~51-55).
(2) Upload "Halloween" auf dem Account des CO-Artists "Enfor" bestand den
    Titel-Check, fiel aber mit "Artist passt nicht" raus.

Neu: find_download(..., all_artists=[...]) akzeptiert einen Credit-Abschnitt
vor dem ersten Separator nur per utils.artist_credit_matches (Erst-Artist im
Credit, JEDER Teil ein Quell-Artist) und einen Uploader, der irgendeinem
Quell-Artist per artist_names_match entspricht. Ohne all_artists bleibt
alles wie bisher. Fremde Collabs und Subset-Doppelgaenger ('Mbk Heem' fuer
'MBK', Audit 2026-08-30) bleiben verworfen.
"""

import unittest
from unittest import mock

from musicautomate.shops.soundcloud import SoundCloudSearch

SC_URL = "https://soundcloud.com/enfor/halloween"
DUO = ["Benefice", "Enfor"]


def _find(sc_title, sc_artist, all_artists=DUO, artist="Benefice", title="Halloween"):
    sc = SoundCloudSearch()
    with mock.patch.object(sc, "_search", return_value=[SC_URL]), \
         mock.patch.object(sc, "_parse_page", return_value=(sc_title, sc_artist)), \
         mock.patch.object(sc, "_check_download", return_value=SC_URL) as check:
        if all_artists is None:
            url = sc.find_download(artist, title)
        else:
            url = sc.find_download(artist, title, all_artists=all_artists)
    return url, check.called


class TestCollabCreditImTitel(unittest.TestCase):
    def test_credit_mit_ampersand_wird_gestrichen(self):
        url, _ = _find("Benefice & Enfor - Halloween", "Some Label")
        self.assertEqual(url, SC_URL)

    def test_credit_mit_x_wird_gestrichen(self):
        url, _ = _find("Benefice x Enfor - Halloween", "Some Label")
        self.assertEqual(url, SC_URL)

    def test_credit_in_umgekehrter_reihenfolge(self):
        url, _ = _find("Enfor & Benefice - Halloween [FREE DL]", "Some Label")
        self.assertEqual(url, SC_URL)

    def test_fremder_zweit_artist_im_credit_wird_verworfen(self):
        # "Benefice & Somebody Else" ist eine ANDERE Collab — der Credit wird
        # nicht gestrichen, Titel-Score bleibt unter der Schwelle.
        url, checked = _find("Benefice & Somebody Else - Halloween", "Benefice")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_credit_ohne_erst_artist_wird_nicht_gestrichen(self):
        # Nur der Co-Artist als Credit-Teil allein: kein Collab-Credit im
        # Sinne von artist_credit_matches (Erst-Artist fehlt).
        sc = SoundCloudSearch()
        self.assertEqual(
            sc._strip_artist_from_title("Enfor - Halloween", "Benefice", all_artists=DUO),
            "Enfor - Halloween",
        )

    def test_legacy_ohne_all_artists_bleibt_strikt(self):
        url, checked = _find("Benefice & Enfor - Halloween", "Some Label", all_artists=None)
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_legacy_primary_praefix_weiterhin_gestrichen(self):
        url, _ = _find("Benefice - Halloween", "Benefice", all_artists=None)
        self.assertEqual(url, SC_URL)


class TestCollabUploader(unittest.TestCase):
    def test_upload_auf_account_des_co_artists(self):
        url, _ = _find("Halloween", "Enfor")
        self.assertEqual(url, SC_URL)

    def test_legacy_co_artist_account_bleibt_verworfen(self):
        url, checked = _find("Halloween", "Enfor", all_artists=None)
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_fremder_uploader_wird_verworfen(self):
        url, checked = _find("Halloween", "Somebody Else")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_subset_doppelgaenger_als_uploader_wird_verworfen(self):
        # 'Mbk Heem' ist nicht 'MBK' — auch nicht ueber die Collab-Liste.
        url, checked = _find("Paranoia", "Mbk Heem", all_artists=["MBK", "Enfor"],
                             artist="MBK", title="Paranoia")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_subset_doppelgaenger_im_titel_credit_wird_verworfen(self):
        url, checked = _find("Mbk Heem & Enfor - Paranoia", "Label",
                             all_artists=["MBK", "Enfor"], artist="MBK", title="Paranoia")
        self.assertIsNone(url)
        self.assertFalse(checked)


class TestTitelDerWieDerCreditAussieht(unittest.TestCase):
    """Track 'Love & Peace' von ['Love', 'Peace']: der SoundCloud-Titel liest
    sich wie der Credit der eigenen Artists. Ohne ein zweites Segment (den
    eigentlichen Titel) belegt er keinen Artist — sonst ginge JEDER Uploader
    durch (Review 19.11.2026)."""

    DUO_LP = ["Love", "Peace"]

    def test_fremder_uploader_bleibt_verworfen(self):
        url, checked = _find("Love & Peace", "RandomGuy",
                             all_artists=self.DUO_LP, artist="Love", title="Love & Peace")
        self.assertIsNone(url)
        self.assertFalse(checked)

    def test_uploader_ist_einer_der_artists(self):
        url, _ = _find("Love & Peace", "Peace",
                       all_artists=self.DUO_LP, artist="Love", title="Love & Peace")
        self.assertEqual(url, SC_URL)

    def test_credit_plus_titel_zaehlt_weiter(self):
        url, _ = _find("Love & Peace - Love & Peace", "RandomGuy",
                       all_artists=self.DUO_LP, artist="Love", title="Love & Peace")
        self.assertEqual(url, SC_URL)


class TestKeinAufweichenFuerSoloUndKurznamen(unittest.TestCase):
    """Nachtrag 2026-11: Der Credit-Strip darf NUR echte Mehrteiler
    streichen und muss jeden Teil einzeln pruefen. Der ungeteilte Fuzzy-
    Shortcut von artist_credit_matches strich sonst einen fremden, nur
    aehnlichen Einzelnamen ('Dimitri V' fuer 'Dimitri K') bzw. eine fremde
    Collab mit Kurznamen ('Benefice & KS', Zusatz-Token <= 2 Zeichen) —
    beides kam dann als "Upgrade" durch. HEAD/None lieferte jeweils None."""

    def _assert_verworfen(self, sc_title, sc_artist, all_artists, artist, title="Halloween"):
        url, checked = _find(sc_title, sc_artist, all_artists=all_artists,
                             artist=artist, title=title)
        self.assertIsNone(url, sc_title)
        self.assertFalse(checked, sc_title)

    def test_fuzzy_aehnlicher_einzelname_wird_nicht_gestrichen(self):
        for sc_title, artist in (
            ("Dimitri V - Halloween", "Dimitri K"),
            ("Sound Push - Halloween", "Sound Rush"),
            ("Kronos X - Halloween", "Kronos"),
        ):
            with self.subTest(sc_title=sc_title):
                self._assert_verworfen(sc_title, "Some Label", [artist], artist)

    def test_fuzzy_aehnlicher_uploader_und_praefix_solo(self):
        # 'Rebellion' ist ein anderer Act als 'Rebelion'.
        self._assert_verworfen("Rebellion - Unleashed", "Rebellion",
                               ["Rebelion"], "Rebelion", title="Unleashed")

    def test_fremde_collab_mit_kurzname_wird_verworfen(self):
        for sc_title in ("Benefice & KS - Halloween", "Benefice & JD - Halloween",
                         "Benefice x MC - Halloween"):
            for artists in (DUO, ["Benefice"]):
                with self.subTest(sc_title=sc_title, artists=artists):
                    self._assert_verworfen(sc_title, "Some Label", artists, "Benefice")

    def test_strip_helfer_direkt(self):
        sc = SoundCloudSearch()
        self.assertEqual(
            sc._strip_artist_from_title("Dimitri V - Halloween", "Dimitri K", all_artists=["Dimitri K"]),
            "Dimitri V - Halloween",
        )
        self.assertEqual(
            sc._strip_artist_from_title("Benefice & KS - Halloween", "Benefice", all_artists=DUO),
            "Benefice & KS - Halloween",
        )
        # Echter Collab-Credit wird weiterhin gestrichen.
        self.assertEqual(
            sc._strip_artist_from_title("Benefice & Enfor - Halloween", "Benefice", all_artists=DUO),
            "Halloween",
        )


class TestArtistHelfer(unittest.TestCase):
    def setUp(self):
        self.sc = SoundCloudSearch()

    def test_title_contains_artist_mit_credit_segment(self):
        self.assertTrue(self.sc._title_contains_artist("Benefice & Enfor - Halloween", "Benefice", all_artists=DUO))
        self.assertFalse(self.sc._title_contains_artist("Benefice & Enfor - Halloween", "Benefice"))
        self.assertFalse(self.sc._title_contains_artist("Benefice & Somebody Else - Halloween", "Benefice", all_artists=DUO))

    def test_artist_matches_mit_co_artist(self):
        self.assertTrue(self.sc._artist_matches("Enfor", "Benefice", all_artists=DUO))
        self.assertFalse(self.sc._artist_matches("Enfor", "Benefice"))
        self.assertFalse(self.sc._artist_matches("Mbk Heem", "MBK", all_artists=["MBK", "Enfor"]))


if __name__ == "__main__":
    unittest.main()
