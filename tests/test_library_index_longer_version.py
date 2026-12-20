"""Finder-Modus des Library-Abgleichs: die LANGE Version liegt schon vor.

Bug 19.09.2026, Beispiel: Spotify-Track ['Kayzo', 'Manji'] - 'FKN LOUD'
(180 s) steht in der Finder-Playlist, in der Library liegt schon 'Manji, Kayzo
- FKN LOUD (Extended Mix).mp3'. Der Abgleich verglich nur innerhalb DESSELBEN
Mix-Buckets ('' vs. 'extended mix') -> kein Treffer -> der Finder durchsuchte
alle Shops und oeffnete Beatport fuer genau den Extended Mix, den es laengst
gab. (Ein Track mit 'Original Mix' matchte nur, weil 'Original Mix' == kein
Mix ist.)

Fuer den DOWNLOADER bleibt die exakte Mix-Regel richtig (Radio Edit != Extended
Mix). Der FINDER sucht aber per Definition die LAENGERE Version — liegt die
schon in der Library, ist sein Job erledigt. Darum ein Opt-in:
match_tracks(..., accept_longer_version=True).

Lauf: py -m pytest tests/test_library_index_longer_version.py -v
"""

import os
import tempfile
import unittest

from musicautomate.core.library_index import (
    LibraryIndex, mix_core, split_artist_names, split_mix,
)


class MixCoreTests(unittest.TestCase):
    """mix_core(mix) -> (kern, laengenklasse)."""

    def test_no_mix_and_original_are_standard(self):
        self.assertEqual(mix_core(""), ("", "standard"))
        self.assertEqual(mix_core("Original Mix"), ("", "standard"))

    def test_extended_family_is_long_with_empty_core(self):
        for mix in ("Extended Mix", "Extended", "Extended Version", "Extended Edit",
                    "Original Extended Mix"):
            with self.subTest(mix=mix):
                self.assertEqual(mix_core(mix), ("", "long"))

    def test_extended_remix_keeps_the_remixer(self):
        self.assertEqual(mix_core("Alok Extended Remix"), ("alok remix", "long"))
        self.assertEqual(mix_core("Alok Remix"), ("alok remix", "standard"))

    def test_radio_edit_is_short_with_empty_core(self):
        self.assertEqual(mix_core("Radio Edit"), ("", "short"))
        self.assertEqual(mix_core("Radio Mix"), ("", "short"))

    def test_generic_words_only_collapse_next_to_a_length_word(self):
        # Ohne Laengenwort bleibt der Mix unangetastet: ein nacktes 'Edit' ist
        # eine eigene (gekuerzte) Fassung, KEIN Original.
        self.assertEqual(mix_core("Edit"), ("edit", "standard"))
        self.assertEqual(mix_core("VIP Mix"), ("vip mix", "standard"))
        self.assertEqual(mix_core("VIP Extended Mix"), ("vip mix", "long"))

    def test_club_mix_is_its_own_version(self):
        # 'Club Mix' ist oft musikalisch eine andere Fassung — nie 'lang'.
        self.assertEqual(mix_core("Club Mix"), ("club mix", "standard"))
        self.assertEqual(mix_core("Extended Club Mix"), ("club mix", "long"))

    def test_dj_in_artist_name_is_not_a_length_word(self):
        self.assertEqual(mix_core("DJ Antoine Remix"), ("dj antoine remix", "standard"))

    def test_dj_edit_is_long_only_as_the_whole_mix(self):
        # S3RL & Co. verkaufen die DJ-freundliche Langfassung als '(DJ Edit)'
        # — faktisch ein Extended Mix. Nur als GANZE Bezeichnung: 'dj' allein
        # steckt in Artist-Namen, 'DJ Mix' ist eine gemixte (gekuerzte) Fassung.
        self.assertEqual(mix_core("DJ Edit"), ("", "long"))
        self.assertEqual(mix_core("DJ Mix"), ("dj mix", "standard"))
        self.assertEqual(mix_core("DJ Noreality Edit"), ("dj noreality edit", "standard"))


class ExtendedTailParsingTests(unittest.TestCase):
    """'(Extended)' / '(Extended Version)' enden auf kein Wort aus
    MIX_SUFFIXES und blieben frueher im Basis-Titel — mehrere Library-
    Dateien waren so als Langversion unsichtbar (Review 21.09.2026).
    MIX_SUFFIXES selbst bleibt unangetastet: die Liste treibt die Rename-/
    Tag-Regex des Downloaders."""

    def test_bare_extended_and_extended_version_are_mix_tails(self):
        self.assertEqual(split_mix("Title (Extended)"), ("Title", "Extended"))
        self.assertEqual(split_mix("Title (Extended Version)"), ("Title", "Extended Version"))
        self.assertEqual(split_mix("Title - Extended Version"), ("Title", "Extended Version"))
        self.assertEqual(split_mix("Title - Extended"), ("Title", "Extended"))

    def test_mix_suffixes_list_is_untouched(self):
        from musicautomate.core.library_index import MIX_SUFFIXES
        self.assertNotIn("Version", MIX_SUFFIXES)
        self.assertNotIn("Extended", MIX_SUFFIXES)

    def test_non_mix_tails_still_stay_in_the_title(self):
        self.assertEqual(split_mix("Title (feat. X)"), ("Title (feat. X)", ""))
        self.assertEqual(split_mix("B - Part 2"), ("B - Part 2", ""))
        self.assertEqual(split_mix("Title - Sped Up"), ("Title - Sped Up", ""))


class ArtistCreditSplitTests(unittest.TestCase):
    """Dateinamen tragen Collabs auch als 'A ft B' / 'A feat. B' / 'A x B'.
    Ohne Trennung blieb das EIN Name, die bidirektionale Korroboration gegen
    Spotifys Einzel-Artists scheiterte — 62 der 689 Langversionen waren
    unerreichbar, darunter 35 der 64 S3RL-'(DJ Edit)'-Dateien."""

    def test_feat_ft_x_vs_are_connectors(self):
        self.assertEqual(split_artist_names("S3RL ft Beanie"), ("S3RL", "Beanie"))
        self.assertEqual(split_artist_names("S3RL feat. Beanie"), ("S3RL", "Beanie"))
        self.assertEqual(split_artist_names("Dubdogz x Cat Dealers"), ("Dubdogz", "Cat Dealers"))
        self.assertEqual(split_artist_names("S3RL & Atef ft Hannah Fortune & lowstattic"),
                         ("S3RL", "Atef", "Hannah Fortune", "lowstattic"))

    def test_connector_needs_surrounding_whitespace(self):
        # 'x'/'ft' IM Namen sind keine Verbinder.
        self.assertEqual(split_artist_names("LUM!X"), ("LUM!X",))
        self.assertEqual(split_artist_names("Dexter"), ("Dexter",))
        self.assertEqual(split_artist_names("Softy"), ("Softy",))

    def test_and_with_stay_part_of_the_name(self):
        # Bewusst NICHT getrennt: 'Gin and Sonic', 'Florence and the Machine'.
        self.assertEqual(split_artist_names("Gin and Sonic"), ("Gin and Sonic",))

    def test_x_am_namensende_ist_kein_verbinder_wenn_ein_verbinder_folgt(self):
        # ' X ' vor '&' / 'feat.' / 'vs' gehoert zum Namen: frueher schluckte
        # der x-Zweig das 'X' samt Leerzeichen — 'Mr. X & Y' wurde
        # ('Mr.', 'Y'), 'Lil Nas X feat. B' ('Lil Nas', 'feat. B'), und die
        # Genre-Suche fragte Last.fm nach dem fremden Artist 'Mr.'
        # (Review 19.11.2026).
        self.assertEqual(split_artist_names("Mr. X & Y"), ("Mr. X", "Y"))
        self.assertEqual(split_artist_names("Generation X ; Z"), ("Generation X", "Z"))
        self.assertEqual(split_artist_names("Lil Nas X feat. Billy Ray Cyrus"),
                         ("Lil Nas X", "Billy Ray Cyrus"))
        self.assertEqual(split_artist_names("DJ X ft Beanie"), ("DJ X", "Beanie"))
        self.assertEqual(split_artist_names("Mr. X vs Y"), ("Mr. X", "Y"))
        self.assertEqual(split_artist_names("Mr. X vs. Y"), ("Mr. X", "Y"))
        self.assertEqual(split_artist_names("Mr. X featuring Y"), ("Mr. X", "Y"))

    def test_kleines_x_bleibt_immer_ein_verbinder(self):
        # Nur ein GROSSES X vor einem weiteren Verbinder ist Namensende. Das
        # kleine x ist der Collab-Verbinder — auch vor '&ME' ('Rampa x &ME')
        # oder vor einem Namen, der mit 'FT' beginnt.
        self.assertEqual(split_artist_names("Rampa x &ME"), ("Rampa", "ME"))
        self.assertEqual(split_artist_names("Black Coffee x &ME"), ("Black Coffee", "ME"))
        self.assertEqual(split_artist_names("A x , B"), ("A", "B"))
        self.assertEqual(split_artist_names("A x FT Island"), ("A", "FT Island"))

    def test_x_am_namensende_auch_mit_doppeltem_leerzeichen(self):
        self.assertEqual(split_artist_names("Mr. X  & Y"), ("Mr. X", "Y"))
        self.assertEqual(split_artist_names("Lil Nas X  feat. Billy Ray Cyrus"),
                         ("Lil Nas X", "Billy Ray Cyrus"))

    def test_x_als_verbinder_bleibt_ein_verbinder(self):
        self.assertEqual(split_artist_names("Benefice X Enfor"), ("Benefice", "Enfor"))
        self.assertEqual(split_artist_names("A x B & C"), ("A", "B", "C"))
        self.assertEqual(split_artist_names("A x X Ambassadors"), ("A", "X Ambassadors"))
        self.assertEqual(split_artist_names("Malcolm X"), ("Malcolm X",))
        self.assertEqual(split_artist_names("Malcolm X, DJ Y"), ("Malcolm X", "DJ Y"))


class LongerVersionMatchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.library_dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _touch(self, *relparts):
        path = os.path.join(self.library_dir, *relparts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path

    def _match(self, artist, title, **kwargs):
        index = LibraryIndex(library_dir=self.library_dir)
        index.scan()
        kwargs.setdefault("accept_longer_version", True)
        return index.match_tracks(
            [{"id": "t1", "artist": artist, "title": title}], threshold=85, **kwargs,
        )

    # -- der gemeldete Fall ------------------------------------------------

    def test_fkn_loud_extended_in_library_satisfies_plain_spotify_track(self):
        path = self._touch("Hardcore", "Manji, Kayzo - FKN LOUD (Extended Mix).mp3")
        dups = self._match("Kayzo, Manji", "FKN LOUD")
        self.assertIn("t1", dups)
        self.assertEqual(dups["t1"]["path"], path)
        self.assertTrue(dups["t1"]["longer_version"])

    def test_default_stays_exact_for_the_downloader(self):
        self._touch("Hardcore", "Manji, Kayzo - FKN LOUD (Extended Mix).mp3")
        self.assertEqual(self._match("Kayzo, Manji", "FKN LOUD",
                                     accept_longer_version=False), {})

    def test_exact_match_is_not_flagged_as_longer_version(self):
        self._touch("Trance", "A - B.mp3")
        dups = self._match("A", "B - Original Mix")
        self.assertFalse(dups["t1"]["longer_version"])

    def test_exact_match_wins_over_longer_version(self):
        exact = self._touch("Trance", "A - B.mp3")
        self._touch("Trance", "A - B (Extended Mix).mp3")
        dups = self._match("A", "B")
        self.assertEqual(dups["t1"]["path"], exact)
        self.assertFalse(dups["t1"]["longer_version"])

    # -- Richtung: nur LAENGER zaehlt ---------------------------------------

    def test_radio_edit_on_spotify_is_satisfied_by_extended(self):
        self._touch("Dance", "A - B (Extended Mix).mp3")
        self.assertIn("t1", self._match("A", "B - Radio Edit"))

    def test_plain_library_file_does_not_satisfy_extended_playlist_track(self):
        self._touch("Dance", "A - B.mp3")
        self.assertEqual(self._match("A", "B - Extended Mix"), {})

    def test_plain_library_file_does_not_satisfy_radio_edit(self):
        # Ein Library-File ohne Mix kann selbst die kurze Spotify-Fassung
        # sein (Zotify-Download) — ohne Laengenbeleg kein Treffer.
        self._touch("Dance", "A - B.mp3")
        self.assertEqual(self._match("A", "B - Radio Edit"), {})

    # -- Version muss dieselbe bleiben ---------------------------------------

    def test_extended_remix_satisfies_the_same_remix_only(self):
        self._touch("House", "A - B (Alok Extended Remix).mp3")
        self.assertIn("t1", self._match("A", "B - Alok Remix"))
        self.assertEqual(self._match("A", "B - Tiësto Remix"), {})
        self.assertEqual(self._match("A", "B"), {})

    def test_plain_extended_does_not_satisfy_a_remix(self):
        self._touch("House", "A - B (Extended Mix).mp3")
        self.assertEqual(self._match("A", "B - Alok Remix"), {})

    def test_vip_stays_vip(self):
        self._touch("Bass", "A - B (VIP Extended Mix).mp3")
        self.assertEqual(self._match("A", "B"), {})
        self.assertIn("t1", self._match("A", "B - VIP Mix"))

    def test_s3rl_dj_edit_in_library_satisfies_plain_track(self):
        path = self._touch("Happy Hardcore", "Lexi, S3RL - Earth Bb (DJ Edit).mp3")
        dups = self._match("S3RL, Lexi", "Earth Bb")
        self.assertEqual(dups["t1"]["path"], path)
        self.assertTrue(dups["t1"]["longer_version"])

    def test_dj_edit_does_not_satisfy_a_remix(self):
        self._touch("Happy Hardcore", "Lexi, S3RL - Earth Bb (DJ Edit).mp3")
        self.assertEqual(self._match("S3RL, Lexi", "Earth Bb - Hixxy Remix"), {})

    def test_club_mix_in_library_does_not_satisfy_plain_track(self):
        self._touch("Dance", "A - B (Club Mix).mp3")
        self.assertEqual(self._match("A", "B"), {})

    # -- Titel muss WORTGLEICH sein (Review 21.09.2026) ----------------------
    # Der Langversions-Zweig erbte zuerst das lockere 85er-Fuzzy-Gate: gegen
    # eine Library "erfuellte" der Extended Mix dann auch 'Title - VIP',
    # 'Title - Sped Up', 'Title (Reprise)' und den Nachfolger 'Title 2'
    # (jeweils viele Faelle) — alles andere Aufnahmen, die still aus der
    # Playlist geflogen waeren. Unbekannte Versions-Zusaetze parst split_mix
    # nicht; sie bleiben im Basis-Titel, und genau dort faengt sie die
    # Wortgleichheit ab.

    def test_unparsed_version_suffix_is_a_different_recording(self):
        self._touch("Hardcore", "Angerfist - The Nightmare Man (Extended Mix).mp3")
        for title in ("The Nightmare Man - VIP", "The Nightmare Man - Sped Up",
                      "The Nightmare Man (Reprise)", "The Nightmare Man - Acoustic",
                      "The Nightmare Man - Instrumental"):
            with self.subTest(title=title):
                self.assertEqual(self._match("Angerfist", title), {})
        self.assertIn("t1", self._match("Angerfist", "The Nightmare Man"))

    def test_numeric_sequel_is_a_different_song(self):
        self._touch("Hardstyle", "Maddix - Sound of the Underground (Extended Mix).mp3")
        self.assertEqual(self._match("Maddix", "Sound of the Underground 2"), {})
        self.assertEqual(self._match("Maddix", "Sound of the Underground Pt. 2"), {})

    def test_case_and_bracket_punctuation_do_not_break_word_equality(self):
        self._touch("Hardcore", "Coone - 4 BY 4 BEATS (I Don't Care) (Extended Mix).mp3")
        self.assertIn("t1", self._match("Coone", "4 by 4 Beats (I Don't Care)"))

    def test_typographic_apostrophe_and_accents_are_the_same_words(self):
        # Spotify liefert oft ’ statt ' — token_sort_ratio faellt dafuer auf
        # 94, ein nacktes "== 100" haette echte Treffer verloren.
        self._touch("Hardcore", "Coone - 4 BY 4 BEATS (I Don't Care) (Extended Mix).mp3")
        self.assertIn("t1", self._match("Coone", "4 By 4 Beats (I Don’t Care)"))
        self._touch("House", "A - Déjà Vu (Extended Mix).mp3")
        self.assertIn("t1", self._match("A", "Deja Vu"))

    def test_sequel_in_the_library_does_not_satisfy_the_original(self):
        # Wortgleichheit gilt in BEIDE Richtungen.
        self._touch("Hardstyle", "Maddix - Sound of the Underground 2 (Extended Mix).mp3")
        self.assertEqual(self._match("Maddix", "Sound of the Underground"), {})

    def test_exact_mix_branch_keeps_its_fuzzy_title_gate(self):
        # Seit dem Audit 30.11.2026 ist auch der exakte Mix wortgenau: das
        # Fuzzy-Gate liess 'Title - VIP' und andere Songs ('Into The Light')
        # als vorhanden durch. Preis (bewusst): ein Tippfehler-Duplikat wird
        # doppelt geladen statt als vorhanden zu gelten.
        self._touch("Trance", "A - Adagio For Strings.mp3")
        self.assertEqual(self._match("A", "Adagio For String"), {})
        self.assertIn("t1", self._match("A", "Adagio for Strings"))

    def test_other_spelling_of_the_long_version_is_the_same_file(self):
        # 'Extended Version' (Spotify) == '(Extended Mix)' (Library).
        self._touch("Dance", "A - B (Extended Mix).mp3")
        dups = self._match("A", "B - Extended Version")
        self.assertIn("t1", dups)

    # -- Artist-Gate bleibt unveraendert streng ------------------------------

    def test_ft_credit_in_filename_matches_spotify_artist_list(self):
        path = self._touch("Happy Hardcore", "S3RL feat. Beanie - Internet Baby (DJ Edit).mp3")
        dups = self._match("S3RL, Beanie", "Internet Baby")
        self.assertEqual(dups["t1"]["path"], path)

    def test_ft_credit_does_not_loosen_the_lineup_rule(self):
        # Gast fehlt auf Spotify-Seite -> weiterhin Teilbesetzung -> kein Match.
        self._touch("Happy Hardcore", "S3RL ft Beanie - Internet Baby (DJ Edit).mp3")
        self.assertEqual(self._match("S3RL", "Internet Baby"), {})
        self.assertEqual(self._match("S3RL, Sara", "Internet Baby"), {})

    def test_partial_lineup_is_still_no_match(self):
        self._touch("Hardcore", "Manji, Kayzo - FKN LOUD (Extended Mix).mp3")
        self.assertEqual(self._match("Kayzo", "FKN LOUD"), {})

    def test_different_artist_same_title_is_no_match(self):
        self._touch("Hardcore", "Somebody Else - FKN LOUD (Extended Mix).mp3")
        self.assertEqual(self._match("Kayzo, Manji", "FKN LOUD"), {})


if __name__ == "__main__":
    unittest.main()
