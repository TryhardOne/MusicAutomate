"""Matching-Kern: Artist-Vergleich (Audit 30.11.2026).

- utils.py:593 (artist_names_match): Fuzzy >= 85, Zusatz-Tokens <= 2 Zeichen
  hielten fremde Acts fuer gleich (Rebelion/Rebellion, Dimitri K/Dimitri V)
  — bis in den Library-Abgleich. Der DJ/MC-Strip bleibt bewusst (siehe
  GLEICHE_ACTS).
- utils.py:716 (artist_credit_matches): der ungeteilte Shortcut liess fremde
  Collabs durch ('Benefice & KS', 'Gizmo & Max').
"""

import unittest
from unittest import mock

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch
from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import (
    artist_credit_matches, artist_names_match, artists_corroborate,
)

FREMDE_ACTS = (
    ("Rebelion", "Rebellion"),
    ("Dimitri K", "Dimitri V"),
    ("Coone", "Cone"),
    ("Sound Rush", "Sound Push"),
    ("Kronos", "Kronos X"),
    ("B-Front", "Front"),
    ("E-Force", "Force"),
    ("Dr Peacock", "Peacock"),
    ("Benefice", "DJ"),
    ("Tha Watcher", "Watcher MC"),
    ("Jay Z", "Jay"),
    ("Warface", "Warfare"),
    ("Showtek", "Showteck"),
    ("Brennan Heart", "Brennan Hart"),
    ("Mark", "Marky"),
    ("MBK", "Mbk Heem"),
    ("Benefice", "Benefice & KS"),
    ("Benefice", "Benefice x MC"),
    ("Angerfist", "Angerfist & Me"),
)

GLEICHE_ACTS = (
    ("Gaga", "Gaga"),
    ("Eminem UK", "Eminem"),
    ("DubVibe (HU)", "DubVibe"),
    ("The YellowHeads", "YellowHeads"),
    ("Blastoyz", "Blastoys"),
    ("Noise Controllers", "Noisecontrollers"),
    ("Re-Style", "Restyle"),
    ("Dr. Peacock", "Dr Peacock"),
    ("Tiësto", "Tiesto"),
    ("Trypdø", "Trypdo"),
    ("Florence + The Machine", "Florence and the Machine"),
    ("Above & Beyond", "Above and Beyond"),
    ("Gizmo & Mac", "Mac & Gizmo"),
    ("DJ Isaac", "Dj Isaac"),
    # Entscheidung 01.12.2026 (abweichend vom Audit-Vorschlag): ein
    # vorangestelltes 'DJ'/'MC' bleibt harmlos. In Hardcore/Hardstyle fuehren
    # Spotify und die Shops denselben Artist mal mit, mal ohne ('DJ Mad Dog'/
    # 'Mad Dog', 'DJ Paul Elstak'/'Paul Elstak', 'MC Tha Watcher'/'Tha
    # Watcher') — ohne das verliert jeder dieser Tracks still seine Funde.
    # Preis: 'DJ Shadow' gilt weiter als 'Shadow'; der Titel muss ohnehin passen.
    ("DJ Mad Dog", "Mad Dog"),
    ("DJ Paul Elstak", "Paul Elstak"),
    ("MC Tha Watcher", "Tha Watcher"),
    ("DJ Shadow", "Shadow"),
)


class TestArtistNamesMatch(unittest.TestCase):
    """Audit 30.11.2026, utils.py:593: aehnliche fremde Acts galten als gleich."""

    def test_fremde_acts_sind_verschieden(self):
        for a, b in FREMDE_ACTS:
            with self.subTest(a=a, b=b):
                self.assertFalse(artist_names_match(a, b))
                self.assertFalse(artist_names_match(b, a))

    def test_schreibvarianten_bleiben_gleich(self):
        for a, b in GLEICHE_ACTS:
            with self.subTest(a=a, b=b):
                self.assertTrue(artist_names_match(a, b))
                self.assertTrue(artist_names_match(b, a))

    def test_library_korroboration_haelt_fremde_acts_fern(self):
        self.assertFalse(artists_corroborate(["Rebelion"], ["Rebellion"]))
        self.assertFalse(artists_corroborate(["Dimitri V"], ["Dimitri K"]))
        self.assertTrue(artists_corroborate(["Blastoyz"], ["Blastoys"]))


class TestArtistCreditMatches(unittest.TestCase):
    """Audit 30.11.2026, utils.py:716: der ungeteilte Shortcut verglich den
    ganzen Collab-Credit fuzzy mit dem Erst-Artist."""

    def test_fremde_collabs_werden_verworfen(self):
        for src, credit in (
            (["Benefice"], "Benefice & KS"),
            (["Benefice"], "Benefice x MC"),
            (["Benefice"], "Benefice & JD"),
            (["Angerfist"], "Angerfist & Me"),
            (["Gizmo & Mac"], "Gizmo & Max"),
            (["Gizmo & Mac"], "Gizmo & Mack"),
            (["Gizmo & Mac"], "Mac & Gizmo"),
            (["Dimitri K", "Enfor"], "Dimitri V & Enfor"),
        ):
            with self.subTest(credit=credit):
                self.assertFalse(artist_credit_matches(credit, src))

    def test_passende_credits_bleiben(self):
        for src, credit in (
            (["Florence + The Machine"], "Florence and the Machine"),
            (["Gizmo & Mac"], "Gizmo & Mac"),
            (["Benefice", "Enfor"], "Benefice & Enfor"),
            (["Lil Texas", "Gezellige Uptempo"], "Lil Texas & Gezellige Uptempo"),
            # Laenderkuerzel nur am Spotify-Namen = derselbe Act; nur am
            # Shop-Credit = anderer Act (Audit 04.12.2026, vierte Welle,
            # Paket lk, Richtungsregel; vorher galt es in beide Richtungen).
            (["Eminem UK"], "Eminem"),
            (["DubVibe (HU)"], "DubVibe"),
            (["DubVibe (HU)"], "DubVibe (HU)"),
            (["Blastoyz"], "Blastoys"),
        ):
            with self.subTest(credit=credit):
                self.assertTrue(artist_credit_matches(credit, src))

    def test_kuerzel_nur_am_shop_credit_ist_fremd(self):
        """Umgestellt (vierte Welle, Paket lk): bis dahin standen diese Paare
        unter test_passende_credits_bleiben."""
        for src, credit in ((["Eminem"], "Eminem UK"), (["DubVibe"], "DubVibe (HU)")):
            with self.subTest(credit=credit):
                self.assertFalse(artist_credit_matches(credit, src))


def _blackreaper(h1, artist, title="Halloween", all_artists=None):
    br = BlackreaperSearch()
    fake = mock.Mock(text=f"<html><h1>{h1}</h1></html>", status_code=200)
    fake.raise_for_status = mock.Mock()
    url = "https://blackreaper.nl/products/" + "-".join(h1.lower().replace("&", "").split())
    with mock.patch.object(br, "_search", return_value=[url]), \
         mock.patch.object(br_mod.requests, "get", return_value=fake):
        return br.find_upgrade(artist, title, 200, all_artists=all_artists or [artist])


class TestShopsEndeZuEnde(unittest.TestCase):
    def test_blackreaper_fremde_collab_ist_kein_fund(self):
        """Audit 30.11.2026, utils.py:716: Blackreaper wertete 'Benefice & KS -
        Halloween (Extended Mix)' als Fund fuer Benefice."""
        self.assertIsNone(_blackreaper("Benefice & KS - Halloween (Extended Mix)", "Benefice"))
        self.assertIsNone(_blackreaper("Gizmo & Max - Recalibrate (Extended Mix)", "Gizmo & Mac",
                                       title="Recalibrate"))
        self.assertIsNotNone(_blackreaper("Benefice - Halloween (Extended Mix)", "Benefice"))

    def test_blackreaper_aehnlicher_fremder_act_ist_kein_fund(self):
        """Audit 30.11.2026, utils.py:593: 'Rebellion' galt als 'Rebelion'."""
        self.assertIsNone(_blackreaper("Rebellion - Unleashed (Extended Mix)", "Rebelion",
                                       title="Unleashed"))

    def test_spotify_tauscht_nicht_gegen_aehnlichen_act(self):
        """Audit 30.11.2026, utils.py:593: Spotify tauschte 'Rebelion - Unleashed'
        gegen 'Rebellion - Unleashed'."""
        item = {"id": "c", "name": "Unleashed (Extended Mix)", "duration_ms": 300000,
                "artists": [{"name": "Rebellion"}],
                "external_urls": {"spotify": "https://open.spotify.com/track/c"}}
        fake = mock.Mock()
        fake.search.return_value = {"tracks": {"items": [item]}}
        self.assertIsNone(SpotifySearch(fake).find_upgrade("Rebelion", "Unleashed", 200))


if __name__ == "__main__":
    unittest.main()
