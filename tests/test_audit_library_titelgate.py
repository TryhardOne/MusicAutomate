"""Audit 30.11.2026, Bereich library: Titel-Gate des Library-Abgleichs.

core/library_index.py:563: Im exakten Mix-Zweig reichte ein
Fuzzy-Titel ab der Schwelle. Versions-Zusaetze, die split_mix nicht kennt
('- VIP', '(Intro)'), und andere Songs desselben Artists ('Into The Light')
galten dadurch als vorhanden und flogen UNGELADEN aus der Playlist.

core/library_index.py:551: nicht-lateinische Artist-Namen wurden
nie erkannt — seit dem Kern-Umbau (normalize behaelt die Schrift) erledigt.
"""

import os
import shutil
import tempfile
import unittest

from musicautomate.core.library_index import LibraryIndex


class _LibBase(unittest.TestCase):
    def setUp(self):
        self.lib = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.lib, True)

    def _touch(self, filename):
        path = os.path.join(self.lib, filename)
        open(path, "w").close()
        return path

    def _match(self, artist, title, longer):
        idx = LibraryIndex(self.lib)
        idx.scan()
        return idx.match_tracks(
            [{"id": "t1", "artist": artist, "title": title}],
            threshold=85, accept_longer_version=longer,
        )


class ExactBranchWordGateTests(_LibBase):
    """Audit 30.11.2026, core/library_index.py:563 — der exakte Mix-Zweig
    liess Titel mit einem Wort mehr/weniger oder einem anderen Buchstaben
    per Fuzzy-Score >= 85 als Duplikat durch."""

    def test_unparsed_version_suffix_is_not_the_same_track(self):
        """Audit 30.11.2026, core/library_index.py:563: 'Into The Night - VIP'
        traf vorher 'Artist - Into The Night.mp3' (Score 93,8) und umgekehrt."""
        cases = [
            ("Artist - Into The Night.mp3", "Into The Night - VIP"),
            ("Artist - Into The Night.mp3", "Into The Night (VIP)"),
            ("Artist - Into The Night (VIP).mp3", "Into The Night"),
            ("Artist - Somebody To Love.mp3", "Somebody To Love - VIP"),
            ("Artist - Kingdom Of Heaven.mp3", "Kingdom Of Heaven (Intro)"),
            ("Artist - Kingdom Of Heaven (Outro).mp3", "Kingdom Of Heaven"),
        ]
        for filename, title in cases:
            for longer in (False, True):
                with self.subTest(file=filename, title=title, finder=longer):
                    self._touch(filename)
                    self.assertEqual(self._match("Artist", title, longer), {})
                    os.remove(os.path.join(self.lib, filename))

    def test_other_song_of_the_same_artist_is_not_a_duplicate(self):
        """Audit 30.11.2026, core/library_index.py:563: 'Into The Night' traf
        vorher 'Into The Light' (96,4), 'Meditation' 'Mediation' (97,4)."""
        cases = [
            ("Artist - Into The Light.mp3", "Into The Night"),
            ("Artist - Mediation.mp3", "Meditation"),
            ("Artist - Never Let Go.mp3", "Never Let Me Go"),
            ("Artist - Kingdom Of Heavens.mp3", "Kingdom Of Heaven"),
        ]
        for filename, title in cases:
            for longer in (False, True):
                with self.subTest(file=filename, title=title, finder=longer):
                    self._touch(filename)
                    self.assertEqual(self._match("Artist", title, longer), {})
                    os.remove(os.path.join(self.lib, filename))

    def test_same_words_in_other_spelling_still_match(self):
        """Audit 30.11.2026, core/library_index.py:563: Wortgleichheit bleibt
        schreibweisen-tolerant (Gross/Klein, Akzente, typografischer
        Apostroph, Klammer-Satzzeichen) — echte Duplikate werden erkannt."""
        cases = [
            ("Artist - Déjà Vu.mp3", "Deja Vu"),
            ("Artist - Don't Stop.mp3", "Don’t Stop"),
            ("Artist - INTO THE NIGHT (Extended Mix).mp3", "Into The Night - Extended Mix"),
            ("Artist - Into The Night (Original Mix).mp3", "Into The Night"),
        ]
        for filename, title in cases:
            for longer in (False, True):
                with self.subTest(file=filename, title=title, finder=longer):
                    path = self._touch(filename)
                    dups = self._match("Artist", title, longer)
                    self.assertEqual(dups["t1"]["path"], path)
                    self.assertFalse(dups["t1"]["longer_version"])
                    os.remove(path)


class NonLatinArtistTests(_LibBase):
    """Audit 30.11.2026, core/library_index.py:551 — schon durch den Kern-Umbau
    erledigt: normalize entfernte nicht-lateinische Schrift, ein identisch
    benannter Track wurde nie als vorhanden erkannt."""

    def test_identical_non_latin_names_match(self):
        """Audit 30.11.2026, core/library_index.py:551: 'Кино - Группа крови'
        lieferte vorher keinen Treffer, obwohl die Datei genau so heisst."""
        path = self._touch("Кино - Группа крови.mp3")
        self.assertEqual(self._match("Кино", "Группа крови", False)["t1"]["path"], path)
        path2 = self._touch("米津玄師 - Lemon.mp3")
        self.assertEqual(self._match("米津玄師", "Lemon", False)["t1"]["path"], path2)

    def test_other_non_latin_artist_is_no_match(self):
        """Audit 30.11.2026, core/library_index.py:551: die Gegenrichtung
        bleibt dicht — ein anderer kyrillischer Artist trifft nicht."""
        self._touch("Ария - Группа крови.mp3")
        self.assertEqual(self._match("Кино", "Группа крови", False), {})
        self.assertEqual(self._match("Кино", "Группа крови", True), {})


class NonLatinTitleWordsTests(_LibBase):
    """Gegenpruefung 01.12.2026 (core/library_index.py:115): das
    Wort-Gate entfernte jedes Kombinationszeichen — auch Dakuten/Handakuten
    der Kana und das Breve im kyrillischen 'й'. Andere Songs desselben
    Artists galten als vorhanden und flogen ungeladen aus der Playlist."""

    def test_voicing_marks_and_short_i_make_a_different_title(self):
        """Audit 30.11.2026 (core/library_index.py:115): 'ハート'
        (Heart) traf vorher die Playlist 'バード' (Bird), 'Мой' traf 'Мои'."""
        cases = [
            ("米津玄師 - ハート.mp3", "米津玄師", "バード"),
            ("米津玄師 - パン.mp3", "米津玄師", "バン"),
            ("米津玄師 - ガラス.mp3", "米津玄師", "カラス"),
            ("Кино - Мой.mp3", "Кино", "Мои"),
            ("Artist - Край.mp3", "Artist", "Краи"),
        ]
        for filename, artist, title in cases:
            for longer in (False, True):
                with self.subTest(file=filename, title=title, finder=longer):
                    self._touch(filename)
                    self.assertEqual(self._match(artist, title, longer), {})
                    os.remove(os.path.join(self.lib, filename))

    def test_same_non_latin_title_still_matches(self):
        """Audit 30.11.2026: gleich geschriebene Titel mit Dakuten
        bzw. 'й' treffen weiter, auch in anderer Gross-/Kleinschreibung oder
        mit Halbbreiten-Kana."""
        cases = [
            ("米津玄師 - バード.mp3", "米津玄師", "バード"),
            ("米津玄師 - バード.mp3", "米津玄師", "ﾊﾞｰﾄﾞ"),
            ("Кино - Мой.mp3", "Кино", "мой"),
            ("Кино - Группа крови.mp3", "Кино", "Группа Крови"),
        ]
        for filename, artist, title in cases:
            for longer in (False, True):
                with self.subTest(file=filename, title=title, finder=longer):
                    path = self._touch(filename)
                    self.assertEqual(self._match(artist, title, longer)["t1"]["path"], path)
                    os.remove(path)


class ConnectorWordsTests(_LibBase):
    """Gegenpruefung 01.12.2026 (core/library_index.py:566): das
    Wort-Gate verlor '&' gegen 'and' und 'feat.' gegen 'ft.' im Titel — der
    vorhandene Track wurde doppelt gesucht bzw. geladen."""

    def test_ampersand_and_feat_spellings_are_the_same_title(self):
        """Audit 30.11.2026: 'Rock and Roll Party' traf vorher die
        Datei 'Rock & Roll Party' nicht mehr (vor dem Wort-Gate Score 94,1)."""
        cases = [
            ("Artist - Rock & Roll Party.mp3", "Rock and Roll Party"),
            ("Artist - Drum and Bass Killer.mp3", "Drum & Bass Killer"),
            ("Artist - Lose Yourself (feat. Rihanna).mp3", "Lose Yourself (ft. Rihanna)"),
            ("Artist - Lose Yourself (featuring Rihanna).mp3", "Lose Yourself (feat. Rihanna)"),
        ]
        for filename, title in cases:
            for longer in (False, True):
                with self.subTest(file=filename, title=title, finder=longer):
                    path = self._touch(filename)
                    self.assertEqual(self._match("Artist", title, longer)["t1"]["path"], path)
                    os.remove(path)

    def test_other_featured_artist_is_still_a_different_title(self):
        """Audit 30.11.2026: die Vereinheitlichung lockert nur die
        Verbinder — ein anderer Gast im Titel bleibt ein anderer Track."""
        self._touch("Artist - Lose Yourself (feat. Rihanna).mp3")
        self.assertEqual(self._match("Artist", "Lose Yourself (ft. Drake)", False), {})
        self.assertEqual(self._match("Artist", "Lose Yourself (ft. Drake)", True), {})


if __name__ == "__main__":
    unittest.main()
