"""Audit 04.12.2026, Paket Library-Abgleich (LI-01 bis LI-05).

Der Library-Abgleich entscheidet, ob ein Playlist-Track als "schon
vorhanden" aus der Playlist faellt. Ein falsches "vorhanden" ist ein stiller
Trackverlust (teuer), ein verpasstes "vorhanden" ein Doppel-Download
(billig). Jede Lockerung hier hat darum Gegenproben gegen falsches
"vorhanden": anderer Track desselben Artists, anderer Remix, andere Fassung.

Echte Tracks aus dem Korpus des Audits (04.12.2026): O.B.I. -
Never Look Back, Boris Brejcha - Night & Day, t e s t p r e s s/DOOLIE/
Teletech - GEMINI feat. DOOLIE, The Rocketman/LAWTON/DOOLIE - Amsterdance
(feat. DOOLIE), Danny Fontana/Milla Lehto/Annie Hill - Accelerate feat. Annie
Hill, Restricted/Revoxx - Face Down (Ass Up) [Restricted & Revoxx Rework].

Lauf: py -m pytest tests/test_audit_library_abgleich_1204.py -v
"""

import os
import tempfile
import time
import unittest

from musicautomate.core.library_index import LibraryIndex, split_mix


class _LibTestBase(unittest.TestCase):
    def _match(self, artist, title, files, longer=True, duration_ms=None, threshold=85):
        """Legt leere Dateien an und gibt den Treffer fuer EINEN Track zurueck
        (Dict aus match_tracks oder None)."""
        with tempfile.TemporaryDirectory() as tmp:
            for name in files:
                open(os.path.join(tmp, name), "wb").close()
            idx = LibraryIndex(library_dir=tmp)
            idx.scan()
            track = {"id": "x", "artist": artist, "title": title}
            if duration_ms:
                track["duration_ms"] = duration_ms
            return idx.match_tracks([track], threshold=threshold,
                                    accept_longer_version=longer).get("x")


class ZotifyPunktAmNamensendeTests(_LibTestBase):
    """LI-01. Anlass: Der echte Track 'O.B.I. - Never Look Back' (290 s)
    liegt als zotify-Datei 'O.B.I_ - Never Look Back.mp3' vor (zotify ersetzt
    den Punkt am Feldende durch '_', downloader.py _ZOTIFY_NAME_RE) und galt
    nicht als vorhanden; der Finder suchte ihn neu. Ursache: hinter der
    beidseitigen Artist-Bestaetigung sass noch token_sort_ratio auf _clean,
    das '.' und '_' stehen laesst ('o.b.i.' gegen 'o.b.i_' = 83,3 < 85).
    Absicht: der Score rechnet auf normalisierten Artist-Namen; die
    Schwelle bleibt wirksam."""

    def test_zotify_datei_mit_unterstrich_ist_vorhanden(self):
        hit = self._match("O.B.I.", "Never Look Back",
                          ["O.B.I_ - Never Look Back.mp3"], duration_ms=290000)
        self.assertIsNotNone(hit)
        self.assertFalse(hit["longer_version"])

    def test_extended_fassung_der_zotify_datei_ist_laengere_fassung(self):
        hit = self._match("O.B.I.", "Never Look Back",
                          ["O.B.I_ - Never Look Back (Extended Mix).mp3"])
        self.assertIsNotNone(hit)
        self.assertTrue(hit["longer_version"])

    def test_auch_der_downloader_modus_findet_die_datei(self):
        hit = self._match("O.B.I.", "Never Look Back",
                          ["O.B.I_ - Never Look Back.mp3"], longer=False)
        self.assertIsNotNone(hit)

    def test_gegenprobe_anderer_artist_bleibt_draussen(self):
        # Gleicher Titel, aehnlich kurzer Name: kein Treffer.
        for other in ("O.B.E_", "OBIT", "O.B.I.K"):
            with self.subTest(other=other):
                self.assertIsNone(self._match(
                    "O.B.I.", "Never Look Back", [f"{other} - Never Look Back.mp3"]))

    def test_gegenprobe_anderer_titel_desselben_artists_bleibt_draussen(self):
        self.assertIsNone(self._match(
            "O.B.I.", "Never Look Back", ["O.B.I_ - Never Look Back Again.mp3"]))
        self.assertIsNone(self._match(
            "O.B.I.", "Never Look Back", ["O.B.I_ - Never Look Back (VIP Mix).mp3"]))

    def test_schwelle_bleibt_wirksam(self):
        # library_dedup_threshold soll ihre Wirkung behalten: mit 100 zaehlt
        # nur ein (normalisiert) gleicher Artist-Name.
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "The YellowHeads - Rave.mp3"), "wb").close()
            idx = LibraryIndex(library_dir=tmp)
            idx.scan()
            track = [{"id": "x", "artist": "YellowHeads", "title": "Rave"}]
            self.assertEqual(idx.match_tracks(track, threshold=100), {})
            self.assertIn("x", idx.match_tracks(track, threshold=50))

    def test_artist_nur_aus_satzzeichen_bleibt_findbar(self):
        # Gegenpruefung 04.12.2026 zu LI-01. Anlass: Artists wie
        # '!!!' (Chk Chk Chk) oder '\u2020\u2020\u2020' (Crosses) wurden
        # vor LI-01 gefunden, danach nicht mehr. Ursache: normalize_artist_name
        # macht den Namen leer, der Score-Schluessel wird '' und _match_one
        # bricht ab. Absicht: Wird ein Einzelname leer, zaehlt der Rohname
        # (wie der Rohname-Fallback in artist_names_match). Nur Zeichen, die
        # auch unter Windows im Dateinamen stehen duerfen.
        for artist in ("!!!", "\u2020\u2020\u2020", "\u00a5$", "+++"):
            with self.subTest(artist=artist):
                hit = self._match(artist, "Song", [f"{artist} - Song.mp3"])
                self.assertIsNotNone(hit)
                self.assertFalse(hit["longer_version"])
                hit = self._match(artist, "Song", [f"{artist} - Song (Extended Mix).mp3"])
                self.assertIsNotNone(hit)
                self.assertTrue(hit["longer_version"])
                self.assertIsNotNone(self._match(
                    artist, "Song", [f"{artist} - Song.mp3"], longer=False))

    def test_gegenprobe_anderer_satzzeichen_artist_bleibt_draussen(self):
        # Zwei verschiedene Satzzeichen-Namen sind verschiedene Artists.
        self.assertIsNone(self._match("!!!", "Song", ["+++ - Song.mp3"]))
        self.assertIsNone(self._match("\u2020\u2020\u2020", "Song", ["!!! - Song.mp3"]))
        self.assertIsNone(self._match("!!!", "Other Song", ["!!! - Song.mp3"]))


class WortfolgeTests(_LibTestBase):
    """LI-02. Anlass: 'Boris Brejcha - Day & Night.mp3' in der Library liess
    den Playlist-Track 'Night & Day' als "bereits vorhanden" aus der
    Playlist fallen (stiller Trackverlust). Ursache: _title_words verglich
    SORTIERTE Woerter. Absicht: die Wortfolge zaehlt (wie in
    export_history._identity); die Regel ohne 'and' bleibt ('Rock & Roll'
    gegen 'Rock Roll' wie bisher)."""

    def test_vertauschte_wortfolge_ist_ein_anderer_titel(self):
        self.assertIsNone(self._match(
            "Boris Brejcha", "Night & Day", ["Boris Brejcha - Day & Night.mp3"]))

    def test_vertauschte_wortfolge_ist_keine_laengere_fassung(self):
        self.assertIsNone(self._match(
            "Boris Brejcha", "Night & Day",
            ["Boris Brejcha - Day & Night (Extended Mix).mp3"]))

    def test_love_me_ist_nicht_me_love(self):
        self.assertIsNone(self._match("Artist", "Love Me", ["Artist - Me Love.mp3"]))

    def test_gleiche_folge_trifft_weiter(self):
        hit = self._match("Boris Brejcha", "Night & Day",
                          ["Boris Brejcha - Night and Day.mp3"])
        self.assertIsNotNone(hit)

    def test_regel_ohne_and_bleibt(self):
        # Verbindlich (LI-02): 'Rock & Roll' == 'Rock Roll'.
        self.assertIsNotNone(self._match("Artist", "Rock & Roll", ["Artist - Rock Roll.mp3"]))
        self.assertIsNotNone(self._match("Artist", "Rock Roll", ["Artist - Rock and Roll.mp3"]))

    def test_and_am_titelrand_ist_ein_wort(self):
        """Nachmessung 05.12.2026: 'and' / '&' faellt nur ZWISCHEN zwei
        Titelwoertern weg (die Ankerregel des Shop-Kerns). Am Titelrand
        verbindet es nichts, und ein Wort mit Ziffer ('2', '2k', '4ever')
        verankert keinen Verbinder: 'And Then' in der Playlist galt mit der
        Datei 'Then' als vorhanden und fiel ohne Download aus der Playlist
        (so schon am veroeffentlichten Stand)."""
        for titel, datei in (("And Then", "Then"), ("Then", "And Then"), ("Go And", "Go"), ("& Then", "Then"),
                             ("Vitamin & 2", "Vitamin 2"), ("Vitamin 2", "Vitamin and 2"),
                             ("Love & 4ever", "Love 4ever"), ("Vitamin & 2k", "Vitamin 2k"), ("Gen & Z1", "Gen Z1"),
                             ("And Then We Danced All Night Long", "Then We Danced All Night Long")):
            with self.subTest(titel=titel, datei=datei):
                self.assertIsNone(self._match("Artist", titel, [f"Artist - {datei}.mp3"]))

    def test_and_zwischen_zwei_woertern_faellt_weiter_weg(self):
        """Gegenprobe: zwischen zwei Titelwoertern bleibt die Regel, auch
        wenn eine Zahl dazwischen steht; ein 'and' am Rand steht auf beiden
        Seiten."""
        for titel, datei in (("And Then", "& Then"), ("Night & Day", "Night Day"), ("Night and Day", "Night & Day"),
                             ("And Then And Now", "And Then Now"), ("2 Brothers & Friends", "2 Brothers Friends"),
                             ("Me and 2 Friends", "Me 2 Friends"), ("Me and 2k Friends", "Me 2k Friends"),
                             ("R and B", "R B"), ("Rock and and Roll", "Rock Roll")):
            with self.subTest(titel=titel, datei=datei):
                self.assertIsNotNone(self._match("Artist", titel, [f"Artist - {datei}.mp3"]))

    def test_and_am_rand_eines_titelteils_ist_ein_wort(self):
        """Dritter Nachtrag 05.12.2026: eine Klammer, was hinter
        einem Gedankenstrich zwischen Leerzeichen steht, und ein Gast-Credit
        sind eigene Titelteile. Ein 'and' / '&' am Ende des eigentlichen
        Titels fiel weiter weg, sobald im Basis-Titel noch ein Wort folgte
        (Gast-Credit, Klammer oder ein Zusatz, den split_mix nicht als Mix
        kennt): 'Then And (feat. Kirov)' galt mit der Datei 'Then (feat.
        Kirov)' als vorhanden (so schon am veroeffentlichten Stand)."""
        for titel, datei in (("Then And (feat. Kirov)", "Then (feat. Kirov)"), ("Then (feat. Kirov)", "Then And (feat. Kirov)"),
                             ("Vitamin & 2 (feat. Kirov)", "Vitamin 2 (feat. Kirov)"), ("Me & 2 (feat. Kirov)", "Me 2 (feat. Kirov)"),
                             ("Then And feat. Kirov", "Then feat. Kirov"), ("Then And (Reprise)", "Then (Reprise)"),
                             ("Vitamin & 2 - Sped Up", "Vitamin 2 - Sped Up"), ("Then And - VIP", "Then - VIP"),
                             ("Then And [Free Download]", "Then [Free Download]"), ("Then And (VIP)", "Then (VIP)"),
                             ("Go And (Hardstyle)", "Go (Hardstyle)"), ("Go And [VIP]", "Go [VIP]"),
                             ("Then & (VIP)", "Then (VIP)"), ("Rock (And Roll)", "Rock (Roll)"),
                             ("Sun - And Moon", "Sun - Moon"),
                             # vierter Nachtrag: Geviertstrich, ausgeschriebenes
                             # 'featuring', und 'w/' steht in der Datei als 'w_' (der Export ersetzt '/')
                             ("Then And \u2014 VIP", "Then \u2014 VIP"), ("Then And featuring Kirov", "Then featuring Kirov"),
                             ("Then w/ Kirov", "Then And w_ Kirov"), ("Then And w/ Kirov", "Then w_ Kirov")):
            with self.subTest(titel=titel, datei=datei):
                self.assertIsNone(self._match("Artist", titel, [f"Artist - {datei}.mp3"]))
        # Gegenprobe: zwischen zwei Woertern DESSELBEN Titelteils bleibt die Regel; ein 'and' am Rand
        # steht auf beiden Seiten; ein Doppelpunkt oder ein Bindestrich ohne Leerzeichen trennt keinen Titelteil
        for titel, datei in (("Rock & Roll (feat. Kirov)", "Rock Roll (feat. Kirov)"), ("Rock & Roll - VIP", "Rock Roll - VIP"),
                             ("Then And (Reprise)", "Then & (Reprise)"),
                             ("Me & You (feat. Kirov & Mio)", "Me You (feat. Kirov Mio)"),
                             ("Love: And Hate", "Love And Hate"), ("Love: And Hate", "Love Hate"),
                             ("Rock-And-Roll", "Rock Roll"),
                             # T-2: die Datei, die der Export zu genau diesem Titel schreibt
                             ("Then And w/ Kirov", "Then And w_ Kirov"), ("Rock & Roll w/ Kirov", "Rock Roll w_ Kirov"),
                             ("Life And w/o You", "Life w_o You")):
            with self.subTest(titel=titel, datei=datei):
                self.assertIsNotNone(self._match("Artist", titel, [f"Artist - {datei}.mp3"]))

    def test_titelwoerter_direkt(self):
        from musicautomate.core.library_index import _title_words
        self.assertEqual(_title_words("And Then"), ("and", "then"))
        self.assertEqual(_title_words("Go And"), ("go", "and"))
        self.assertEqual(_title_words("And"), ("and",))
        self.assertEqual(_title_words("Rock & Roll"), ("rock", "roll"))
        self.assertEqual(_title_words("Vitamin & 2"), ("vitamin", "and", "2"))
        self.assertEqual(_title_words("Me and 2 Friends"), ("me", "2", "friends"))
        self.assertEqual(_title_words("And Then And Now And"), ("and", "then", "now", "and"))
        # Wort mit Ziffer: kein Anker, auch wenn es nicht nur aus Ziffern besteht
        self.assertEqual(_title_words("Love & 4ever"), ("love", "and", "4ever"))
        self.assertEqual(_title_words("Me and 2k Friends"), ("me", "2k", "friends"))
        # ein einzelner Buchstabe ist ein Titelwort; mehrere Verbinder hintereinander fallen alle weg
        self.assertEqual(_title_words("R and B"), ("r", "b"))
        self.assertEqual(_title_words("Rock and and Roll"), ("rock", "roll"))

    def test_titelwoerter_je_titelteil(self):
        from musicautomate.core.library_index import _title_words
        for titel, erwartet in (
            ("Then And (feat. Kirov)", ("then", "and", "feat", "kirov")),
            ("Rock & Roll (feat. Kirov)", ("rock", "roll", "feat", "kirov")),
            ("Then And feat. Kirov", ("then", "and", "feat", "kirov")),
            ("Then And ft. Kirov", ("then", "and", "feat", "kirov")),
            ("Then And w/ Kirov", ("then", "and", "w", "kirov")),
            ("Then And w / Kirov", ("then", "and", "w", "kirov")), ("Then And w_ Kirov", ("then", "and", "w", "kirov")),
            ("Then And featuring Kirov", ("then", "and", "feat", "kirov")), ("Life And w_o You", ("life", "w", "o", "you")),
            ("Then And \u2014 VIP", ("then", "and", "vip")),
            # 'w/o' ist "without", kein Credit: kein neuer Titelteil
            ("Life And w/o You", ("life", "w", "o", "you")),
            ("Then And - VIP", ("then", "and", "vip")), ("Then And \u2013 VIP", ("then", "and", "vip")),
            ("Then (And) Now", ("then", "and", "now")), ("Then [And Now]", ("then", "and", "now")),
            ("Then-And-Now", ("then", "now")), ("Love: And Hate", ("love", "hate")),
            ("Lift And Shift", ("lift", "shift")),
        ):
            with self.subTest(titel=titel):
                self.assertEqual(_title_words(titel), erwartet)

    def test_wortfolge_der_datei_identitaet_bleibt(self):
        """Die Titelteile gruppieren nur: _title_word_sequence (Identitaet
        einer Datei im Export-Verlauf) liefert dieselben Woerter wie zuvor."""
        from musicautomate.core.library_index import _title_word_sequence
        for titel, erwartet in (
            ("Then And (feat. Kirov)", ("then", "and", "feat", "kirov")), ("Rock & Roll", ("rock", "and", "roll")),
            ("Title (& Friends)", ("title", "friends")), ("Don't Stop - Live ft. X", ("dont", "stop", "live", "feat", "x")),
            ("A w/ B", ("a", "w", "b")), ("Rock'(n) Roll", ("rock", "n", "roll")), ("", ()),
        ):
            with self.subTest(titel=titel):
                self.assertEqual(_title_word_sequence(titel), erwartet)


class GastCreditImTitelTests(_LibTestBase):
    """LI-03. Anlass: echte Tracks 'GEMINI feat. DOOLIE' (t e s t p r e s s,
    DOOLIE, Teletech), 'Amsterdance (feat. DOOLIE)' (The Rocketman, LAWTON,
    DOOLIE) und 'Accelerate feat. Annie Hill' (Danny Fontana, Milla Lehto,
    Annie Hill): eine Library-Datei OHNE den Gast im Titel (so benennen Shops
    die Langfassung meist; der Gast steht in der Artist-Liste) galt nicht als
    vorhanden. Ursache: der Abgleich behielt 'feat doolie' als Titelwoerter.
    Absicht: der Credit faellt nur weg, wenn ALLE Gaeste unter den Artists
    stehen und nur EINE Seite einen Credit hat; 'feat. X' gegen 'feat. Y'
    und 'feat. X Uptempo' bleiben verschieden (Risiko)."""

    def test_gemini_ohne_credit_ist_laengere_fassung(self):
        hit = self._match("t e s t p r e s s, DOOLIE, Teletech", "GEMINI feat. DOOLIE",
                          ["t e s t p r e s s, DOOLIE, Teletech - GEMINI (Extended Mix).mp3"])
        self.assertIsNotNone(hit)
        self.assertTrue(hit["longer_version"])

    def test_amsterdance_ohne_credit_ist_laengere_fassung(self):
        hit = self._match("The Rocketman, LAWTON, DOOLIE", "Amsterdance (feat. DOOLIE)",
                          ["The Rocketman, LAWTON, DOOLIE - Amsterdance (Extended Mix).mp3"])
        self.assertIsNotNone(hit)
        self.assertTrue(hit["longer_version"])

    def test_accelerate_ohne_credit_ist_laengere_fassung(self):
        hit = self._match("Danny Fontana, Milla Lehto, Annie Hill", "Accelerate feat. Annie Hill",
                          ["Danny Fontana, Milla Lehto, Annie Hill - Accelerate (Extended Mix).mp3"])
        self.assertIsNotNone(hit)
        self.assertTrue(hit["longer_version"])

    def test_credit_nur_in_der_datei_wird_ebenso_erkannt(self):
        hit = self._match("The Rocketman, LAWTON, DOOLIE", "Amsterdance",
                          ["The Rocketman, LAWTON, DOOLIE - Amsterdance (feat. DOOLIE).mp3"])
        self.assertIsNotNone(hit)
        self.assertFalse(hit["longer_version"])

    def test_credit_auf_beiden_seiten_trifft_wie_bisher(self):
        hit = self._match("t e s t p r e s s, DOOLIE, Teletech", "GEMINI feat. DOOLIE",
                          ["t e s t p r e s s, DOOLIE, Teletech - GEMINI feat. DOOLIE (Extended Mix).mp3"])
        self.assertIsNotNone(hit)

    def test_gegenprobe_anderer_gast_bleibt_draussen(self):
        # Gleiche Artist-Liste, aber anderer Gast im Titel: verschieden.
        self.assertIsNone(self._match(
            "A, X, Y", "Title feat. X", ["A, X, Y - Title feat. Y (Extended Mix).mp3"]))

    def test_gegenprobe_gast_nicht_unter_den_artists(self):
        # Der Gast steht nirgends als Artist: der Credit bleibt Titelteil.
        self.assertIsNone(self._match(
            "A, B", "Title feat. Z", ["A, B - Title (Extended Mix).mp3"]))

    def test_gegenprobe_credit_ohne_klammer_mit_zusatz(self):
        # strip_credit schneidet einen Credit ohne Klammer bis zum Ende ab:
        # 'GEMINI feat. DOOLIE Uptempo' darf nicht zu 'GEMINI' werden.
        self.assertIsNone(self._match(
            "t e s t p r e s s, DOOLIE, Teletech", "GEMINI feat. DOOLIE Uptempo",
            ["t e s t p r e s s, DOOLIE, Teletech - GEMINI (Extended Mix).mp3"]))

    def test_gegenprobe_anderer_titel_bleibt_draussen(self):
        self.assertIsNone(self._match(
            "t e s t p r e s s, DOOLIE, Teletech", "GEMINI feat. DOOLIE",
            ["t e s t p r e s s, DOOLIE, Teletech - GEMINI II (Extended Mix).mp3"]))

    def test_gegenprobe_andere_fassung_bleibt_draussen(self):
        self.assertIsNone(self._match(
            "The Rocketman, LAWTON, DOOLIE", "Amsterdance (feat. DOOLIE)",
            ["The Rocketman, LAWTON, DOOLIE - Amsterdance (Radio Edit).mp3"]))
        self.assertIsNone(self._match(
            "The Rocketman, LAWTON, DOOLIE", "Amsterdance (feat. DOOLIE)",
            ["The Rocketman, LAWTON, DOOLIE - Amsterdance (X Extended Remix).mp3"]))

    def test_gegenprobe_reiner_credit_titel_ist_kein_wortloser_titel(self):
        # Gegenpruefung 04.12.2026 zu LI-03. Anlass: die Datei
        # 'A, B - (feat. B).mp3' liess jeden wortlosen Titel derselben
        # Artists ('???', '\u2026') als vorhanden gelten. Ursache:
        # _credit_free_words lieferte () statt None, und () == () galt als
        # gleicher Titel. Absicht: fail-closed, ein Titel ohne Woerter nach
        # dem Credit hat keine credit-freie Form.
        for title in ("???", "\u2026"):
            with self.subTest(title=title):
                self.assertIsNone(self._match("A, B", title, ["A, B - (feat. B).mp3"]))
                self.assertIsNone(self._match(
                    "A, B", title, ["A, B - (feat. B).mp3"], longer=False))
        # und umgekehrt: Playlist-Titel nur aus Credit gegen wortlose Datei
        self.assertIsNone(self._match("A, B", "(feat. B)", ["A, B - \u2026.mp3"]))

    def test_titel_nur_aus_verbinder_folgt_der_gastregel(self):
        """Dritter Nachtrag 05.12.2026: 'And' ist ein Titel aus
        einem Wort. Der einseitige Gast-Credit darf fehlen, wenn der Gast
        unter den Artists steht - sonst nicht; und ein wortloser Titel ist
        nicht 'And'."""
        self.assertIsNotNone(self._match("A, X", "And (feat. X)", ["A, X - And.mp3"]))
        self.assertIsNone(self._match("A", "And (feat. X)", ["A - And.mp3"]))
        self.assertIsNone(self._match("A", "And", ["A - \u2026.mp3"]))
        self.assertIsNone(self._match("A", "\u2026", ["A - And.mp3"]))


class EckigeFassungsklammerTests(_LibTestBase):
    """LI-04 (bestaetigter Teil) und 'uebersehen' [library-skip]. Anlass:
    der echte Spotify-Titel 'Face Down (Ass Up) [Restricted & Revoxx Rework]'
    (Restricted, Revoxx, 228 s) liess sich nicht zerlegen; die Datei '...
    (Restricted & Revoxx Rework).mp3' galt nicht einmal als dieselbe Fassung,
    die Extended-Fassung nicht als laenger. Ursache: split_mix las nur eine
    RUNDE Schlussklammer. Absicht: eine eckige Schlussklammer mit
    Fassungsangabe zaehlt wie eine runde; Playlist und Datei werden gleich
    zerlegt. Die Doppelklammer 'X (Y Remix) (Extended Mix)' bleibt bewusst
    unveraendert (nur konstruiert belegt)."""

    TRACK = ("Restricted, Revoxx", "Face Down (Ass Up) [Restricted & Revoxx Rework]")

    def test_split_mix_liest_eckige_klammer(self):
        self.assertEqual(split_mix(self.TRACK[1]),
                         ("Face Down (Ass Up)", "Restricted & Revoxx Rework"))
        self.assertEqual(split_mix("X [Extended Mix]"), ("X", "Extended Mix"))

    def test_split_mix_laesst_andere_eckige_klammern_stehen(self):
        self.assertEqual(split_mix("Song [Explicit]"), ("Song [Explicit]", ""))
        self.assertEqual(split_mix("Song [feat. X]"), ("Song [feat. X]", ""))

    def test_datei_mit_runder_klammer_ist_dieselbe_fassung(self):
        hit = self._match(*self.TRACK,
                          ["Restricted, Revoxx - Face Down (Ass Up) (Restricted & Revoxx Rework).mp3"],
                          longer=False)
        self.assertIsNotNone(hit)

    def test_zotify_datei_mit_eckiger_klammer_trifft_weiter(self):
        hit = self._match(*self.TRACK,
                          ["Restricted, Revoxx - Face Down (Ass Up) [Restricted & Revoxx Rework].mp3"],
                          longer=False)
        self.assertIsNotNone(hit)

    def test_extended_rework_ist_laengere_fassung(self):
        for name in ("Restricted, Revoxx - Face Down (Ass Up) (Restricted & Revoxx Extended Rework).mp3",
                     "Restricted, Revoxx - Face Down (Ass Up) [Restricted & Revoxx Extended Rework].mp3"):
            with self.subTest(name=name):
                hit = self._match(*self.TRACK, [name])
                self.assertIsNotNone(hit)
                self.assertTrue(hit["longer_version"])

    def test_extended_mix_in_eckiger_klammer_ist_laengere_fassung(self):
        hit = self._match("Boris Brejcha", "Night & Day",
                          ["Boris Brejcha - Night & Day [Extended Mix].mp3"])
        self.assertIsNotNone(hit)
        self.assertTrue(hit["longer_version"])

    def test_gegenprobe_original_ist_nicht_der_rework(self):
        self.assertIsNone(self._match(
            *self.TRACK, ["Restricted, Revoxx - Face Down (Ass Up).mp3"], longer=False))
        self.assertIsNone(self._match(
            *self.TRACK, ["Restricted, Revoxx - Face Down (Ass Up) (Extended Mix).mp3"]))

    def test_gegenprobe_anderer_remix_in_eckiger_klammer(self):
        self.assertIsNone(self._match(
            *self.TRACK, ["Restricted, Revoxx - Face Down (Ass Up) [Other Extended Remix].mp3"]))
        self.assertIsNone(self._match(
            "Artist", "Song", ["Artist - Song [Radio Edit].mp3"], longer=True))


class AbgleichTempoTests(_LibTestBase):
    """LI-05. Anlass: 3000 Extended-Dateien fremder Artists gegen einige
    hundert Playlist-Tracks brauchten mehrere Sekunden, zehntausende ueber eine Minute;
    jeder Finder- und Downloader-Lauf wartete so lange. Ursache: jeder
    Track wurde linear gegen alle Eintraege derselben Mix-Gruppe geprueft,
    mit der teuren Artist-Bestaetigung je Paar. Absicht: Eintraege zusaetzlich
    nach Titelwoertern ablegen; geprueft werden nur noch passende Eintraege,
    das Ergebnis bleibt gleich."""

    def test_grosse_fremde_library_ist_schnell(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(3000):
                open(os.path.join(
                    tmp, f"Fremd{n % 700} Artist{n % 37} - Track Nummer {n} (Extended Mix).mp3"
                ), "wb").close()
            open(os.path.join(tmp, "O.B.I_ - Never Look Back (Extended Mix).mp3"), "wb").close()
            idx = LibraryIndex(library_dir=tmp)
            idx.scan()
            tracks = [{"id": f"t{n}", "artist": f"Quelle{n % 50}, Gast{n % 7}",
                       "title": f"Titel {n} - Radio Edit"} for n in range(255)]
            tracks.append({"id": "obi", "artist": "O.B.I.", "title": "Never Look Back"})
            start = time.perf_counter()
            res = idx.match_tracks(tracks, threshold=85, accept_longer_version=True)
            elapsed = time.perf_counter() - start
        self.assertEqual(set(res), {"obi"})
        self.assertLess(elapsed, 1.0)


if __name__ == "__main__":
    unittest.main()
