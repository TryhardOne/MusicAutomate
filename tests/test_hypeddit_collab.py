"""Hypeddit: Collab-Credit als Gate-Artist (all_artists).

Anlass (Review 2026-11, im Code nachvollzogen): Fuer den Spotify-Collab
["Benefice", "Enfor"] - "Halloween" fuehrt das Hypeddit-Gate den Artist
"Benefice & Enfor" mit Titel "Halloween". find_track_url bekam nur
"Benefice": Pass 1 verlangt _normalize(artist) == "benefice" (ist
"benefice & enfor"), Pass 2 verlangt "benefice halloween" == Gate-Titel
("halloween") — der Free Download wurde nie gefunden.

Neu: NUR die Artist-Seite wird collab-faehig (artist_credit_matches gegen
all_artists, der Credit muss dafuer echt aus mehreren Teilen bestehen).
Der Titel-Vergleich bleibt exakt so strikt wie bisher. Ohne all_artists
bleibt alles beim Alten.
"""

import unittest

from musicautomate.shops.hypeddit import HypedditSearch

URL = "https://hypeddit.com/benefice/halloween"
DUO = ["Benefice", "Enfor"]


def _find(gate_artist, gate_title, all_artists=DUO, artist="Benefice", title="Halloween"):
    hs = HypedditSearch()
    hs.search = lambda q: [
        {"title": gate_title, "artist": gate_artist, "genre": "",
         "uid": "u1", "hypeddit_url": URL}
    ]
    if all_artists is None:
        return hs.find_track_url(artist, title)
    return hs.find_track_url(artist, title, all_artists=all_artists)


class TestCollabArtistCredit(unittest.TestCase):
    def test_collab_credit_als_gate_artist(self):
        self.assertEqual(_find("Benefice & Enfor", "Halloween"), URL)

    def test_collab_credit_mit_x_und_umgekehrt(self):
        self.assertEqual(_find("Enfor x Benefice", "Halloween"), URL)

    def test_fremde_collab_wird_verworfen(self):
        self.assertIsNone(_find("Benefice & Somebody Else", "Halloween"))

    def test_nur_co_artist_als_gate_artist_wird_verworfen(self):
        # Erst-Artist fehlt im Credit -> kein Match (artist_credit_matches).
        self.assertIsNone(_find("Enfor", "Halloween"))

    def test_subset_doppelgaenger_im_credit_wird_verworfen(self):
        self.assertIsNone(_find("Mbk Heem & Enfor", "Paranoia",
                                all_artists=["MBK", "Enfor"], artist="MBK", title="Paranoia"))

    def test_titel_bleibt_strikt(self):
        # Artist-Credit passt, Titel nur aehnlich -> weiterhin kein Match.
        self.assertIsNone(_find("Benefice & Enfor", "Halloween Night"))
        self.assertIsNone(_find("Benefice & Enfor", "Halloween (Extended Mix)"))

    def test_einzelner_name_wie_im_kern(self):
        # Solo-Credits laufen seit dem Audit 04.12.2026 (HY-03/KA-01) wie der
        # Collab-Weg ueber artist_names_match. Die alte Begruendung
        # ("Fuzzy-Schwelle") war veraltet: artist_names_match hat seit 30.11.
        # keine Fuzzy-Schwelle mehr, ein Tippfehler-Name bleibt abgelehnt.
        self.assertEqual(_find("Benefice", "Halloween"), URL)
        self.assertIsNone(_find("Benefise", "Halloween"))

    def test_legacy_ohne_all_artists_bleibt_strikt(self):
        self.assertIsNone(_find("Benefice & Enfor", "Halloween", all_artists=None))
        self.assertEqual(_find("Benefice", "Halloween", all_artists=None), URL)


class TestFremdeCollabMitKurzname(unittest.TestCase):
    """Nachtrag 2026-11: artist_credit_matches prueft zuerst den
    UNGETEILTEN Credit gegen den Erst-Artist — 'Benefice & JD' bestand das
    ueber die Harmlos-Subset-Regel (Zusatz-Token <= 2 Zeichen) und wurde als
    Collab akzeptiert. Collab-Credits muessen Teil fuer Teil passen."""

    def test_kurzname_als_co_artist_im_gate_artist(self):
        for credit in ("Benefice & JD", "Benefice x MC"):
            for artists in (DUO, ["Benefice"]):
                with self.subTest(credit=credit, artists=artists):
                    self.assertIsNone(_find(credit, "Halloween", all_artists=artists))

    def test_kurzname_als_co_artist_im_gate_titel(self):
        for artists in (DUO, ["Benefice"]):
            with self.subTest(artists=artists):
                self.assertIsNone(_find("Some Label", "Benefice & Al - Halloween",
                                        all_artists=artists))


class TestCollabCreditImGateTitel(unittest.TestCase):
    """Pass 2: Uploader/Label als Gate-Artist, "Credit - Titel" im Gate-Titel."""

    def test_credit_und_titel_im_gate_titel(self):
        self.assertEqual(_find("Some Label", "Benefice & Enfor - Halloween"), URL)

    def test_fremde_collab_im_gate_titel_wird_verworfen(self):
        self.assertIsNone(_find("Some Label", "Benefice & Somebody Else - Halloween"))

    def test_rest_titel_muss_exakt_gleich_sein(self):
        self.assertIsNone(_find("Some Label", "Benefice & Enfor - Halloween Night"))

    def test_legacy_pass2_unveraendert(self):
        self.assertEqual(_find("Some Label", "Benefice - Halloween", all_artists=None), URL)
        self.assertIsNone(_find("Some Label", "Benefice & Enfor - Halloween", all_artists=None))


if __name__ == "__main__":
    unittest.main()
