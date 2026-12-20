"""Unit-Tests fuer den ' x '-Artist-Split + Title-Floor im Cover-Fetcher.

Reproduziert den Bug "JRD x LUCAVANROSSEM - As mean as they come (Original Mix)":
parse_filename splittete Artists nur an [,&] — "JRD x LUCAVANROSSEM" blieb EIN
Artist-String. Die Query artist:"JRD x LUCAVANROSSEM" fand 0 Treffer (auf
Spotify sind das ZWEI Artists: lucavanrøssem + JRD), die Freitext-Fallback-Query
lieferte nur Fuzzy-Muell (Joyner Lucas etc.), und score_candidate akzeptierte
"Joyner Lucas - Best For Me" mit 45.5 >= Threshold 38 -> falsches Cover
eingebettet. Korrekt waere Album 7xFmLYittkdgJSpMCQ35PU (lucavanrøssem, JRD -
AS MEAN AS THEY COME); artist:"JRD" track:"As mean as they come" findet ihn
als einzigen Treffer.

Zwei Fixes werden abgedeckt:
1. Artist-Split an " x " / " X " / "×" / " vs " (Kollab-Konvention Hardstyle).
2. Title-Floor in score_candidate: ohne Mindest-Titel-Aehnlichkeit kann ein
   Kandidat nicht mehr ueber Artist-Score + Basis-Offset (+10) matchen.

Lauf: py -m unittest tests.test_cover_artist_split -v
"""

import unittest

from musicautomate.core.cover_fetcher import (
    build_queries,
    parse_filename,
    score_candidate,
)


def _sp_item(name, artists):
    return {"name": name, "artists": [{"name": a} for a in artists]}


class ArtistSplitTests(unittest.TestCase):
    def test_x_collab_is_split(self):
        parsed = parse_filename("JRD x LUCAVANROSSEM - As mean as they come (Original Mix).mp3")
        self.assertEqual(parsed["artists"], ["JRD", "LUCAVANROSSEM"])

    def test_uppercase_x_collab_is_split(self):
        parsed = parse_filename("BASSWELL X ROOLER - Gangsta.mp3")
        self.assertEqual(parsed["artists"], ["BASSWELL", "ROOLER"])

    def test_multiplication_sign_is_split(self):
        parsed = parse_filename("A × B - Titel.mp3")
        self.assertEqual(parsed["artists"], ["A", "B"])

    def test_vs_collab_is_split(self):
        parsed = parse_filename("D-Block & S-te-Fan vs Evil Activities - Track.mp3")
        self.assertEqual(parsed["artists"], ["D-Block", "S-te-Fan", "Evil Activities"])

    def test_comma_and_ampersand_still_split(self):
        parsed = parse_filename("Rocco, Pulsedriver & Ninkid - Take Me to the Rave.mp3")
        self.assertEqual(parsed["artists"], ["Rocco", "Pulsedriver", "Ninkid"])

    def test_x_inside_name_not_split(self):
        # Kein Split ohne Leerzeichen um das x — Namen wie Xzibit/Charli XCX
        # bleiben intakt.
        parsed = parse_filename("Charli XCX - Track.mp3")
        self.assertEqual(parsed["artists"], ["Charli XCX"])
        parsed = parse_filename("Xzibit - Paparazzi.mp3")
        self.assertEqual(parsed["artists"], ["Xzibit"])

    def test_remix_parsing_unaffected_by_split(self):
        parsed = parse_filename("A x B - Titel (C Remix).mp3")
        self.assertEqual(parsed["artists"], ["A", "B"])
        self.assertTrue(parsed["is_remix"])
        self.assertEqual(parsed["remix_artist"], "C")

    def test_feat_artists_split_on_x(self):
        parsed = parse_filename("A - Titel (feat. B x C).mp3")
        self.assertEqual(parsed["feat_artists"], ["B", "C"])

    def test_trailing_x_in_name_not_swallowed(self):
        # Fehler: " X " am NAMENSENDE vor ,/& wurde als Separator
        # gefressen ("Ziggy X" ist ein echter Hardstyle-Act).
        parsed = parse_filename("Ziggy X & Timbo - Track.mp3")
        self.assertEqual(parsed["artists"], ["Ziggy X", "Timbo"])
        parsed = parse_filename("Lil Nas X & Jack Harlow - INDUSTRY BABY.mp3")
        self.assertEqual(parsed["artists"], ["Lil Nas X", "Jack Harlow"])

    def test_feat_in_artist_position_is_split(self):
        # Echte Datei in newTracks: "S3RL ft Beanie - Internet Baby (DJ Edit)".
        parsed = parse_filename("S3RL ft Beanie - Internet Baby (DJ Edit).mp3")
        self.assertEqual(parsed["artists"], ["S3RL", "Beanie"])
        parsed = parse_filename("A feat. B - Titel.mp3")
        self.assertEqual(parsed["artists"], ["A", "B"])

    def test_separator_only_artist_returns_none(self):
        # split_artists() leer -> Datei als nicht parsebar behandeln statt
        # IndexError in build_queries (haette den ganzen Lauf abgebrochen).
        self.assertIsNone(parse_filename("& - Titel.mp3"))

    def test_dash_mix_suffix_stripped_from_base_title(self):
        # Zotify-Dash-Form: Suffix NICHT in Klammern. Ohne Strip fiele
        # "Rave - Extended Mix" vs. Spotify-Basis "Rave" unter den Title-Floor.
        parsed = parse_filename("Rebelion - Rave - Extended Mix.mp3")
        self.assertEqual(parsed["base_title"], "Rave")
        parsed = parse_filename("Laidback Luke, Tujamo - S.A.X. - Original Mix.mp3")
        self.assertEqual(parsed["base_title"], "S.A.X.")

    def test_dash_remix_suffix_parsed_as_remix(self):
        parsed = parse_filename("A - Neon Sky - XYZ Remix.mp3")
        self.assertEqual(parsed["base_title"], "Neon Sky")
        self.assertTrue(parsed["is_remix"])
        self.assertEqual(parsed["remix_artist"], "XYZ")

    def test_unbracketed_feat_stripped_from_base_title(self):
        # "Alive feat. Roxanne Emery" vs. Spotify "Alive" fiel unter den Floor.
        parsed = parse_filename("Da Tweekaz - Alive feat. Roxanne Emery.mp3")
        self.assertEqual(parsed["base_title"], "Alive")
        self.assertEqual(parsed["feat_artists"], ["Roxanne Emery"])


class BuildQueriesTests(unittest.TestCase):
    def test_primary_artist_query_uses_first_split_artist(self):
        parsed = parse_filename("JRD x LUCAVANROSSEM - As mean as they come (Original Mix).mp3")
        queries = build_queries(parsed)
        self.assertEqual(queries[0], 'artist:"JRD" track:"As mean as they come"')

    def test_secondary_artist_gets_own_track_query(self):
        # Kontroll-Query bewiesen: artist:"lucavanrossem" track:"..." findet den
        # Ziel-Track als einzigen Treffer — die Query muss gebaut werden.
        parsed = parse_filename("JRD x LUCAVANROSSEM - As mean as they come (Original Mix).mp3")
        queries = build_queries(parsed)
        self.assertIn('artist:"LUCAVANROSSEM" track:"As mean as they come"', queries)

    def test_remix_secondary_query_before_free_text(self):
        # Fehler: _search_spotify bricht beim 30-Kandidaten-Cap nach
        # ~3 Queries ab — Sekundaer-Artist-Queries muessen im Remix-Zweig VOR
        # den Freitext-Queries stehen, sonst laufen sie nie.
        parsed = parse_filename("A x B - Titel (C Remix).mp3")
        queries = build_queries(parsed)
        sec = queries.index('artist:"B" track:"Titel"')
        first_free = next(
            i for i, q in enumerate(queries) if not q.startswith("artist:")
        )
        self.assertLess(sec, first_free)
        self.assertLess(sec, 4)

    def test_no_duplicate_queries(self):
        # Remixer == Kollab-Artist erzeugte doppelte Queries (1 API-Call
        # verschenkt pro Datei).
        parsed = parse_filename("A x B - Titel (B Remix).mp3")
        queries = build_queries(parsed)
        self.assertEqual(len(queries), len(set(queries)))


class ScoreCandidateTests(unittest.TestCase):
    PARSED = None

    @classmethod
    def setUpClass(cls):
        cls.PARSED = parse_filename(
            "JRD x LUCAVANROSSEM - As mean as they come (Original Mix).mp3"
        )

    def test_target_track_scores_above_threshold(self):
        target = _sp_item("AS MEAN AS THEY COME", ["lucavanrøssem", "JRD"])
        self.assertGreaterEqual(score_candidate(self.PARSED, target), 38)

    def test_fuzzy_junk_rejected(self):
        # Der reale Fehlgriff: voellig anderer Titel + anderer Artist darf den
        # Threshold 38 nicht mehr erreichen.
        junk = _sp_item("Best For Me", ["Joyner Lucas", "Jelly Roll"])
        self.assertLess(score_candidate(self.PARSED, junk), 38)

    def test_title_floor_blocks_artist_only_match(self):
        # Selbst bei perfektem Artist-Match darf ein komplett anderer Titel
        # nicht akzeptiert werden (Title-Floor).
        wrong_title = _sp_item("Best For Me", ["JRD", "lucavanrøssem"])
        self.assertLess(score_candidate(self.PARSED, wrong_title), 38)

    def test_target_beats_junk(self):
        target = _sp_item("AS MEAN AS THEY COME", ["lucavanrøssem", "JRD"])
        junk = _sp_item("Best For Me", ["Joyner Lucas", "Jelly Roll"])
        self.assertGreater(
            score_candidate(self.PARSED, target),
            score_candidate(self.PARSED, junk),
        )

    def test_dash_form_file_matches_its_own_spotify_track(self):
        # Fehler: eine "S.A.X. - Original Mix"-Datei
        # gegen den EIGENEN Spotify-Track fiel unter den Floor (Score 0).
        parsed = parse_filename("Rebelion - Rave - Extended Mix.mp3")
        target = _sp_item("Rave - Extended Mix", ["Rebelion"])
        self.assertGreaterEqual(score_candidate(parsed, target), 38)

    def test_unbracketed_feat_file_matches_spotify(self):
        parsed = parse_filename("Da Tweekaz - Alive feat. Roxanne Emery.mp3")
        target = _sp_item("Alive", ["Da Tweekaz", "Roxanne Emery"])
        self.assertGreaterEqual(score_candidate(parsed, target), 38)

    def test_spotify_non_feat_parens_stripped_in_dash_branch(self):
        # parse_spotify_title behielt Nicht-feat-Klammern im " - "-Zweig —
        # "(with X)"-Titel fielen dann unter den Floor.
        parsed = parse_filename("A - Song.mp3")
        target = _sp_item("Song (with Somebody) - Radio Edit", ["A"])
        self.assertGreaterEqual(score_candidate(parsed, target), 38)

    def test_non_latin_title_not_hard_rejected(self):
        # normalize() leert nicht-lateinische Titel — der Floor darf dann
        # nicht blind ablehnen, sondern muss roh vergleichen.
        parsed = parse_filename("TRYM - ナルト.mp3")
        target = _sp_item("ナルト", ["TRYM"])
        self.assertGreaterEqual(score_candidate(parsed, target), 38)

    def test_non_latin_junk_still_rejected(self):
        parsed = parse_filename("TRYM - ナルト.mp3")
        junk = _sp_item("こんにちは世界", ["TRYM"])
        self.assertLess(score_candidate(parsed, junk), 38)


if __name__ == "__main__":
    unittest.main()
