"""Blackreaper: offene Punkte der ersten Welle (Paket br,
04.12.2026), BR-offen-1 und BR-offen-2.

Beide sind neue Fehlfund-Wege des EP-Zweigs (BR-01): im Ausgangsstand vor
der ersten Welle wurden diese Handles uebersprungen bzw. endeten mit
'Titel passt nicht'. Kein Netz: Suche und Abrufe sind Attrappen
(Hilfsfunktionen aus tests/test_audit_2026_12_04_blackreaper.py).

Dritte Welle (BR-01b, 04.12.2026): ein Produkt ohne den Titel im Link wird
nur noch als moegliche EP abgerufen, wenn der Suchtreffer 'variant=<id>'
traegt (frueher: Suchplatz 1-2). Die Links tragen deshalb '&variant=1';
geprueft wird unveraendert die Entscheidung an der SEITE.
"""

import unittest

from tests.test_audit_2026_12_04_blackreaper import BASE, _made_for_war_variants, _page, _resp, _run


class TestBROffen1UeberschriftNenntTrackUnscharf(unittest.TestCase):
    """Anlass: Die Sperre 'Ueberschrift nennt den Track schon'
    (_heading_names_track) verglich jedes Spotify-Wort per exaktem
    startswith, die Varianten in _ep_track_variants aber unscharf
    (base_title_ratio ab 92). Schreiben Spotify und Shop den Titel leicht
    verschieden (Colour/Color, -ized/-ised), lief die Remix-Single 'Titel
    (Remixer)' in den EP-Zweig, die Remixer-Klammer galt als EP-Name und das
    Spotify-ORIGINAL fand das REMIX-Produkt.
    Ursache: zwei verschiedene Vergleiche fuer dieselbe Frage.
    Absicht: die Sperre ist mindestens so unscharf wie der Variantenvergleich
    (derselbe Vergleich)."""

    def test_andere_schreibung_mit_remixer_klammer_kein_fund(self):
        url = BASE + "yoshiko-color-of-night-toxic-machinery?_pos=1&_sid=z&_ss=r&variant=1"
        for title, h1, variants in (
            ("Colour Of Night", "Yoshiko - Color Of Night (Toxic Machinery)",
             ["Color Of Night WAV (Extended Version)", "Color Of Night WAV (Radio Edit)"]),
            ("Hypnotized Again", "Yoshiko - Hypnotised Again (Toxic Machinery)",
             ["Hypnotised Again WAV (Extended Version)", "Hypnotised Again WAV (Radio Edit)"]),
        ):
            with self.subTest(title=title):
                br, result, _, lines = _run("Yoshiko", title, 185, [url], [_resp(_page(h1, variants))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertTrue(any("Titel passt nicht" in line for line in lines), lines)

    def test_andere_schreibung_ohne_klammer_kein_fund(self):
        """Nur die unscharfe Ueberschriften-Sperre haelt diese Faelle auf: der
        EP-Name hat keine Klammer (_ep_name_has_foreign_bracket greift nicht)
        und besteht aus EINEM Segment (die Segment-Sperre greift nicht).
        Mit dem exakten startswith-Vergleich ('colour' ist kein Anfang von
        'color') liefen sie in den EP-Zweig und waren ein FUND (Nachtrag:
        der Test oben pruefte die Aenderung nicht)."""
        url = BASE + "yoshiko-color-of-night-toxic-machinery?_pos=1&_sid=z&_ss=r&variant=1"
        for title, h1, variants in (
            ("Colour Of Night", "Yoshiko - Color Of Night Toxic Machinery",
             ["Color Of Night WAV (Extended Version)", "Color Of Night WAV (Radio Edit)"]),
            ("Hypnotized Again", "Yoshiko - Hypnotised Again Toxic Machinery",
             ["Hypnotised Again WAV (Extended Version)", "Hypnotised Again WAV (Radio Edit)"]),
        ):
            with self.subTest(title=title):
                br, result, _, lines = _run("Yoshiko", title, 185, [url], [_resp(_page(h1, variants))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertTrue(any("Titel passt nicht" in line for line in lines), lines)

    def test_gegenprobe_ep_track_bleibt_fund(self):
        """Push The Limit aus dem EP 'Made For War' (echte Varianten) bleibt
        ein Fund, der Titeltrack ebenso."""
        url = BASE + "dimitri-k-made-for-war?_pos=1&_sid=y&_ss=r&variant=1"
        for title, length in (("Push The Limit", 192), ("Made For War", 156)):
            with self.subTest(title=title):
                page = _page("Dimitri K - Made For War", _made_for_war_variants(), "dimitri-k-made-for-war")
                br, result, _, lines = _run("Dimitri K", title, length, [url], [_resp(page)])
                self.assertEqual(result, url, lines)

    def test_gegenprobe_single_in_anderer_schreibung_bleibt_fund(self):
        """Die Single 'Color Of Night' (ohne Zusatz) ist fuer Spotify 'Colour
        Of Night' weiter ein Fund ueber den Titelvergleich (Schwelle 92)."""
        url = BASE + "yoshiko-color-of-night?_pos=1&_sid=z&_ss=r&variant=1"
        page = _page("Yoshiko - Color Of Night", ["WAV (Extended Version)", "WAV (Radio Edit)"])
        br, result, _, lines = _run("Yoshiko", "Colour Of Night", 185, [url], [_resp(page)])
        self.assertEqual(result, url, lines)


class TestBROffen2EpNameMitRemixerKlammer(unittest.TestCase):
    """Anlass: Ein EP, dessen Ueberschrift eine Klammer ohne das Wort 'Remix'
    traegt (die Shop-Schreibweise 'Titel (Remixer)' aus BR-02), galt als
    Original-EP; seine Extended-Variante ersetzte das Spotify-Original.
    Ursache: same_version/remix_status_matches erkennen eine nackte
    Remixer-Klammer nicht als andere Fassung.
    Absicht (fail-closed): eine Klammer im EP-Namen, die weder Gast/Feat noch
    eine Original-Angabe ist, sperrt den EP-Zweig."""

    URL = BASE + "yoshiko-insolent-toxic-machinery?_pos=1&_sid=z&_ss=r&variant=1"
    VARIANTS = ["Hurt WAV (Extended Version)", "Hurt WAV (Radio Edit)"]

    def test_remixer_klammer_im_ep_namen_kein_fund(self):
        for h1 in ("Yoshiko - Insolent (Toxic Machinery)", "Yoshiko - Insolent [Toxic Machinery]",
                   "Yoshiko - Insolent (Toxic Machinery Remix)", "Yoshiko - Insolent [Toxic Machinery Remixes]"):
            with self.subTest(h1=h1):
                br, result, _, lines = _run("Yoshiko", "Hurt", 185, [self.URL], [_resp(_page(h1, self.VARIANTS))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenprobe_ep_ohne_klammer_und_mit_feat_klammer_bleibt_fund(self):
        for h1 in ("Yoshiko - Insolent", "Yoshiko - Insolent (feat. Toxic Machinery)",
                   "Yoshiko - Insolent (ft. Toxic Machinery)"):
            with self.subTest(h1=h1):
                br, result, _, lines = _run("Yoshiko", "Hurt", 185, [self.URL], [_resp(_page(h1, self.VARIANTS))])
                self.assertEqual(result, self.URL, lines)
                self.assertFalse(br.errored)


class TestRemixerKlammerImVariantennamen(unittest.TestCase):
    """Anlass: Nachtrag. Der Shop schreibt Remixe
    als 'Titel (Remixer)' (BR-02). Steht diese Klammer im Variantennamen
    eines EPs ('Hurt (Toxic Machinery) WAV (Extended Version)'), fand das
    Spotify-Original die Remix-Variante: same_version sieht in '(Toxic
    Machinery)' keine andere Fassung, remix_status_matches prueft nur den
    Vergleichstitel (Variantenkopf + EP-Name), nicht die Zusatzklammern.
    Ursache: gleiche Luecke wie BR-offen-2, nur im Variantennamen.
    Absicht (fail-closed): traegt eine EP-Variante ausser der Mix-Klammer
    eine Klammer, die weder Gast/Feat noch eine Original-Angabe ist, zaehlt
    sie nicht als Fassung des Tracks."""

    URL = BASE + "yoshiko-insolent?_pos=1&_sid=z&_ss=r&variant=1"

    def test_remixer_klammer_in_der_variante_kein_fund(self):
        for title, variants in (
            ("Hurt", ["Hurt WAV (Radio Edit)", "Hurt (Toxic Machinery) WAV (Extended Version)"]),
            ("Hurt", ["Hurt (Toxic Machinery) WAV (Radio Edit)", "Hurt (Toxic Machinery) WAV (Extended Version)"]),
            ("Hurt", ["Hurt WAV (Radio Edit)", "Hurt [Toxic Machinery] WAV (Extended Version)"]),
            ("Colour Of Night", ["Color Of Night WAV (Radio Edit)",
                                 "Color Of Night (Toxic Machinery) WAV (Extended Version)"]),
            ("Hurt - Radio Edit", ["Hurt (Toxic Machinery) WAV (Extended Version)"]),
        ):
            with self.subTest(title=title, variants=variants):
                br, result, _, lines = _run("Yoshiko", title, 185, [self.URL],
                                            [_resp(_page("Yoshiko - Insolent", variants))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenprobe_mix_und_feat_klammer_bleiben_fund(self):
        for variants in (
            ["Hurt WAV (Extended Version)", "Hurt WAV (Radio Edit)"],
            ["Hurt (feat. Toxic Machinery) WAV (Extended Version)", "Hurt (feat. Toxic Machinery) WAV (Radio Edit)"],
            ["Hurt (Original) WAV (Extended Version)", "Hurt WAV (Radio Edit)"],
        ):
            with self.subTest(variants=variants):
                br, result, _, lines = _run("Yoshiko", "Hurt", 185, [self.URL],
                                            [_resp(_page("Yoshiko - Insolent", variants))])
                self.assertEqual(result, self.URL, lines)
        url = BASE + "dimitri-k-made-for-war?_pos=1&_sid=y&_ss=r&variant=1"
        page = _page("Dimitri K - Made For War", _made_for_war_variants(), "dimitri-k-made-for-war")
        br, result, _, lines = _run("Dimitri K", "Push The Limit", 192, [url], [_resp(page)])
        self.assertEqual(result, url, lines)


class TestEpNameAusMehrerenSegmenten(unittest.TestCase):
    """Anlass: Nachtrag. Steht der Remixer als
    eigenes Segment hinter ' - ' oder ' | ' ('Yoshiko - Insolent - Toxic
    Machinery'), fuegte find_upgrade die Segmente mit Leerzeichen zusammen;
    der EP-Name 'Insolent Toxic Machinery' hatte keine Klammer und die
    Extended-Variante ersetzte das Original.
    Ursache: die fail-closed-Regel aus BR-offen-2 kannte nur ()/[].
    Absicht (fail-closed): ein EP-Name aus mehr als einem Segment ausser dem
    Artist sperrt den EP-Zweig wie eine fremde Klammer. Echte Ueberschriften
    des Shops sind 'Artist - Titel' (Replay: 50 von 50)."""

    URL = BASE + "yoshiko-insolent-toxic-machinery?_pos=1&_sid=z&_ss=r&variant=1"
    VARIANTS = ["Hurt WAV (Extended Version)", "Hurt WAV (Radio Edit)"]

    def test_remixer_als_segment_kein_fund(self):
        for h1 in ("Yoshiko - Insolent - Toxic Machinery", "Yoshiko - Insolent | Toxic Machinery",
                   "Yoshiko - Insolent \u2013 Toxic Machinery"):
            with self.subTest(h1=h1):
                br, result, _, lines = _run("Yoshiko", "Hurt", 185, [self.URL], [_resp(_page(h1, self.VARIANTS))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertTrue(any("Titel passt nicht" in line for line in lines), lines)

    def test_gegenprobe_ein_segment_bleibt_fund(self):
        url = BASE + "dimitri-k-made-for-war?_pos=1&_sid=y&_ss=r&variant=1"
        page = _page("Dimitri K - Made For War", _made_for_war_variants(), "dimitri-k-made-for-war")
        br, result, _, lines = _run("Dimitri K", "Push The Limit", 192, [url], [_resp(page)])
        self.assertEqual(result, url, lines)
        br, result, _, lines = _run("Yoshiko", "Hurt", 185, [self.URL],
                                    [_resp(_page("Yoshiko - Insolent", self.VARIANTS))])
        self.assertEqual(result, self.URL, lines)



class TestEpNameMitSatzzeichenOderOffenerKlammer(unittest.TestCase):
    """Anlass: zweiter Nachtrag. Steht
    der Remixer im EP-Namen hinter ' / ' oder ':' oder in '{...}' bzw. in
    einer nicht geschlossenen Klammer ('Yoshiko - Insolent (Toxic
    Machinery'), griff weder die Segment- noch die Klammer-Sperre; die
    Extended-Variante von 'Hurt' ersetzte das Spotify-Original.
    Ursache: _ep_name_has_foreign_bracket kannte nur geschlossene ()/[]-
    Gruppen, die Segment-Sperre nur die Trenner - \u2013 \u2014 |.
    Absicht (fail-closed): Ein EP-Name mit '/', ':' oder einem Klammerzeichen
    ausserhalb einer gueltigen ()/[]-Gruppe sperrt den EP-Zweig. Unbelegt
    (echte Ueberschriften sind 'Artist - Titel'), aber billig zu."""

    URL = BASE + "yoshiko-insolent-toxic-machinery?_pos=1&_sid=z&_ss=r&variant=1"
    VARIANTS = ["Hurt WAV (Extended Version)", "Hurt WAV (Radio Edit)"]

    def test_remixer_hinter_satzzeichen_oder_in_offener_klammer_kein_fund(self):
        for h1 in ("Yoshiko - Insolent / Toxic Machinery", "Yoshiko - Insolent: Toxic Machinery",
                   "Yoshiko - Insolent {Toxic Machinery}", "Yoshiko - Insolent (Toxic Machinery",
                   "Yoshiko - Insolent Toxic Machinery)", "Yoshiko - Insolent/Toxic Machinery"):
            with self.subTest(h1=h1):
                br, result, _, lines = _run("Yoshiko", "Hurt", 185, [self.URL], [_resp(_page(h1, self.VARIANTS))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertTrue(any("Titel passt nicht" in line for line in lines), lines)

    def test_gegenprobe_ep_ohne_satzzeichen_bleibt_fund(self):
        url = BASE + "dimitri-k-made-for-war?_pos=1&_sid=y&_ss=r&variant=1"
        page = _page("Dimitri K - Made For War", _made_for_war_variants(), "dimitri-k-made-for-war")
        br, result, _, lines = _run("Dimitri K", "Push The Limit", 192, [url], [_resp(page)])
        self.assertEqual(result, url, lines)
        for h1 in ("Yoshiko - Insolent", "Yoshiko - Insolent (feat. Someone)"):
            with self.subTest(h1=h1):
                br, result, _, lines = _run("Yoshiko", "Hurt", 185, [self.URL],
                                            [_resp(_page(h1, self.VARIANTS))])
                self.assertEqual(result, self.URL, lines)


if __name__ == "__main__":
    unittest.main()
