"""Beatport: das Titel-Tor vergleicht Wort fuer Wort wie die anderen Shops
(Audit 04.12.2026, sechste Welle, Paket bt).

Anlass: Beatport
entschied den Titel mit fuzz.token_sort_ratio(sp_base, bp_base) > 90, die
anderen Shops seit 01.12.2026 Wort fuer Wort ueber utils.base_title_ratio.
Folgen:
A. ein ANDERES Lied desselben Artists mit einem anderen Wort bestand das Tor,
   sobald der Titel lang genug war ('Into The Night' -> 'Into The Light
   [Extended Mix]': Fund; ein Fund entfernt den Track aus der Playlist);
B. dieselben Woerter in anderer Schreibung scheiterten ('Raise & Revolt' /
   'Raise And Revolt', 'Trip Pt. 2' / 'Trip Part 2', 'Hard Style Nation' /
   'Hardstyle Nation', 'The Prophecy' / 'Prophecy': "Beatport: kein exakter
   Titel"), ebenso ein Fassungs-Zusatz des Spotify-Titels, den Beatport im
   Mix-Namen mit weiteren Woertern fuehrt ('Paranoia - Remaster' ->
   [Remastered Extended Mix], "Lookin' Good (Re Rub)" -> [Extended Re Rub];
   QU-07, Rest);
C. ein Nicht-Text in der Artist-Liste brach find_upgrade mit AttributeError ab
   (_spotify_act: a.strip()); der Ausgangsstand lief durch.

Ursache: A/B das rohe token_sort_ratio im Tor; QU-07 schnitt vom Spotify-Titel
nur einen Zusatz ab, der GENAU dem ganzen Mix-Namen entsprach; C a.strip() ohne
Typpruefung.

Absicht: Das Tor entscheidet mit base_title_ratio (Wortpruefung + Zahl, > 90);
ein Spotify-Zusatz (Klammer oder hinter ' - ', nie der Haupttitel), dessen
Woerter alle im Beatport-Mix-Namen stehen, faellt fuer den Titelvergleich weg
(ob es dieselbe und eine laengere Fassung ist, entscheiden wie bisher _mix_ok /
same_version und die Laenge); ein Nicht-Text in all_artists zaehlt nicht mit.
Alles ueber find_upgrade mit festen Antworten, ohne Netz.
"""
import unittest

from musicautomate.shops.beatport import BeatportSearch

ART = "Tester"
KEIN_TITEL = "Beatport: kein exakter Titel"


def _e(tid, name, mix, artists=(ART,), length=330):
    return {"id": tid, "name": name, "mix_name": mix,
            "artists": [{"name": a} for a in artists], "remixers": [],
            "length_ms": length * 1000}


def _fake_search(results, releases=None, release_tracks=None):
    """BeatportSearch mit festen Antworten (ohne Netz), wie in
    test_audit_beatport_echtlauf_1204."""
    logs = []
    s = BeatportSearch(log=logs.append, auth=object())
    s._search = lambda q: list(results)
    s._search_releases = lambda q: list(releases or [])
    s._fetch_release_tracks = lambda rid: list((release_tracks or {}).get(rid, []))
    return s, logs


def _tid(res):
    return int(res[0].rsplit("/", 1)[1]) if res else None


def _run(sp_title, bp_name, bp_mix, all_artists=(ART,), sp_len=200):
    s, logs = _fake_search([_e(1, bp_name, bp_mix)])
    res = s.find_upgrade(ART, sp_title, sp_len, all_artists=list(all_artists))
    return res, logs


class TestAAnderesLiedBestehtDasTorNicht(unittest.TestCase):
    """Tabelle A und README Zeile 74 ('anderes Lied'): ein Wort mehr, eines
    weniger oder ein anderes ist ein anderer Titel — auch bei langen Titeln,
    bei denen die rohe Zahl ueber 90 lag."""

    FAELLE = (
        ("Into The Night", "Into The Light"),                                  # vorher FUND
        ("Welcome To The Jungle Of Love", "Welcome To The Jungle Of Life"),    # vorher FUND
        ("Never Let Me Go", "Never Let Go"),                                   # ein Wort weniger
        ("Never Let Go", "Never Let Me Go"),                                   # ein Wort mehr
        ("Never Let Me Go Tonight", "Never Let Me Go Tonight Again"),          # ein Wort mehr, lang
        ("Revolution", "Revolutions"),
        ("And Then", "Then"),
        ("Vitamin N 2", "Vitamin 2"),
    )

    def test_kein_fund_kein_exakter_titel(self):
        for sp, bp in self.FAELLE:
            with self.subTest(sp=sp, bp=bp):
                res, logs = _run(sp, bp, "Extended Mix")
                self.assertIsNone(res, logs)
                self.assertIn(KEIN_TITEL, logs)

    def test_vorher_fund_jetzt_kein_fund_beide_richtungen(self):
        for sp, bp in (("Into The Light", "Into The Night"),
                       ("Welcome To The Jungle Of Life", "Welcome To The Jungle Of Love")):
            with self.subTest(sp=sp, bp=bp):
                res, logs = _run(sp, bp, "Extended Mix")
                self.assertIsNone(res, logs)


class TestBDieselbenWoerterFinden(unittest.TestCase):
    """Tabelle B (ohne QU-07) und README Zeile 74 ('dasselbe'): andere
    Schreibung derselben Woerter ist derselbe Titel."""

    FAELLE = (
        ("Raise & Revolt", "Raise And Revolt"),          # KT-05, 'zusaetzlich uebersehen: Beatport'
        ("Night and Day", "Night & Day"),
        ("Trip Pt. 2", "Trip Part 2"),
        ("Hard Style Nation", "Hardstyle Nation"),
        ("The Prophecy", "Prophecy"),
        ("Fire Rages On", "Rages On Fire"),              # andere Wortfolge
        ("Don't Stop", "Dont Stop"),                     # Apostroph
        ("Fuck Tha Police", "Fuck The Police"),          # Slang
        ("Hypnotized", "Hypnotised"),                    # Schreibvariante
    )

    def test_fund(self):
        for sp, bp in self.FAELLE:
            for a, b in ((sp, bp), (bp, sp)):
                with self.subTest(sp=a, bp=b):
                    res, logs = _run(a, b, "Extended Mix")
                    self.assertEqual(_tid(res), 1, logs)

    def test_andere_zahl_bleibt_fremd(self):
        """numeric_tokens_match bleibt: 'Trip Pt. 2' ist nicht 'Trip Part 3'."""
        res, logs = _run("Trip Pt. 2", "Trip Part 3", "Extended Mix")
        self.assertIsNone(res, logs)
        self.assertIn(KEIN_TITEL, logs)

    def test_mehrzahl_bleibt_fremd(self):
        """Gegenprobe zu _plural_variant: auch ohne sie lehnt der Kern ab."""
        for sp, bp in (("Warrior", "Warriors"), ("Believe", "Believer")):
            with self.subTest(sp=sp, bp=bp):
                res, logs = _run(sp, bp, "Extended Mix")
                self.assertIsNone(res, logs)

    def test_lets_go_bleibt_fund(self):
        res, logs = _run("Let's Go", "Lets Go", "Extended Mix")
        self.assertEqual(_tid(res), 1, logs)


class TestQU07ZusatzImMixNamen(unittest.TestCase):
    """QU-07 (Rest): steht der Fassungs-Zusatz des Spotify-Titels mit weiteren
    Woertern im Beatport-Mix-Namen, besteht der Kandidat das Titel-Tor; die
    Fassung entscheiden _mix_ok / same_version und die Laenge."""

    def test_paranoia_remaster(self):
        for sp, mix in (("Paranoia - Remaster", "Remastered Extended Mix"),
                        ("Paranoia - Remastered", "Remaster Extended Mix"),
                        ("Paranoia (Remaster)", "Extended Remastered Mix")):
            with self.subTest(sp=sp, mix=mix):
                res, logs = _run(sp, "Paranoia", mix)
                self.assertEqual(_tid(res), 1, logs)

    def test_re_rub_jede_form(self):
        for mix in ("Extended Re Rub", "Re Rub Extended Mix", "Re-Rub Extended",
                    "Re Rub (Extended)", "Re-Rub"):
            with self.subTest(mix=mix):
                res, logs = _run("Lookin' Good (Re Rub)", "Lookin' Good", mix, sp_len=245)
                self.assertEqual(_tid(res), 1, logs)

    def test_stil_zusatz(self):
        res, logs = _run("Killer (Uptempo)", "Killer", "Uptempo Extended Mix")
        self.assertEqual(_tid(res), 1, logs)

    def test_nie_im_haupttitel(self):
        """Ein Wort des Haupttitels wird nie gestrichen."""
        for sp, bp, mix in (("Uptempo Killer", "Killer", "Uptempo Extended Mix"),
                            ("Live Forever", "Forever", "Live Extended"),
                            ("Remaster Of The Universe", "Of The Universe", "Remaster")):
            with self.subTest(sp=sp, mix=mix):
                res, logs = _run(sp, bp, mix)
                self.assertIsNone(res, logs)
                self.assertIn(KEIN_TITEL, logs)

    def test_zusatz_nur_teilweise_im_mix_bleibt_kein_titel(self):
        res, logs = _run("Paranoia - 2015 Remaster", "Paranoia", "Remastered Extended Mix")
        self.assertIsNone(res, logs)

    def test_gegenprobe_ohne_spotify_zusatz_kein_ersatz(self):
        """README 77: Spotify 'Paranoia' wird nicht durch eine andere Fassung ersetzt."""
        for mix in ("Remastered Extended Mix", "VIP Extended Mix", "Live Extended",
                    "Re Rub Extended Mix", "2024 Extended Mix"):
            with self.subTest(mix=mix):
                res, logs = _run("Paranoia", "Paranoia", mix)
                self.assertIsNone(res, logs)

    def test_gegenprobe_schlichter_extended_mix_kein_ersatz(self):
        """README 77: '(Re Rub)' (und andere Zusaetze) nicht durch ein schlichtes [Extended Mix]."""
        for sp in ("Lookin' Good (Re Rub)", "Lookin' Good - Remaster", "Lookin' Good (VIP)",
                   "Lookin' Good (Live)"):
            with self.subTest(sp=sp):
                res, logs = _run(sp, "Lookin' Good", "Extended Mix", sp_len=245)
                self.assertIsNone(res, logs)

    def test_gegenprobe_re_rub_findet_re_rub(self):
        """BP-E7 bleibt: '(Re Rub)' findet die gleich benannte Fassung [Re-Rub]."""
        res, logs = _run("Lookin' Good (Re Rub)", "Lookin' Good (Re-Rub)", "Re-Rub", sp_len=245)
        self.assertEqual(_tid(res), 1, logs)

    def test_fremder_remixer_bleibt_fremd(self):
        for mix in ("Brian Extended Remix", "Extended Mix"):
            with self.subTest(mix=mix):
                res, logs = _run("Faith - Rein Remix", "Faith", mix)
                self.assertIsNone(res, logs)
        res, logs = _run("Faith - Rein Remix", "Faith", "Rein Extended Remix")
        self.assertEqual(_tid(res), 1, logs)


class TestQU07ZusatzAuchImBeatportNamen(unittest.TestCase):
    """Anlass: zwei Formen des Zusatzes scheiterten
    weiter am Titel-Tor.
    (a) Beatport fuehrt den Zusatz ZUSAETZLICH im Tracknamen ("Lookin' Good
        (Re Rub)" [Re Rub Extended Mix]): der Zusatz fiel nur auf der Spotify-
        Seite weg, der Beatport-Name behielt ihn ("kein exakter Titel"; vor bt
        bestand der Kandidat das Tor und die Logzeile nannte die Fassung).
    (b) 'ReRub' gegen 'Re Rub' / 'Re-Rub': der Abgleich verglich Wortmengen
        ohne Zusammenschreibung.
    Ursache: _strip_additions_in_mix strich nur auf der Spotify-Seite und
    kannte 'rerub' = 're rub' nicht (der Kern same_version kennt es).
    Absicht: derselbe Zusatz faellt auf beiden Seiten weg (Beatport nur, was
    Spotify selbst als Zusatz traegt, nie den Haupttitel), 'ReRub' = 'Re Rub';
    danach entscheiden _mix_ok / same_version und die Laenge wie vorgesehen."""

    FORM_A = (
        ("Lookin' Good (Re Rub)", "Lookin' Good (Re Rub)", "Re Rub Extended Mix"),
        ("Killer (Uptempo)", "Killer (Uptempo)", "Uptempo Extended Mix"),
        ("Paranoia - Remaster", "Paranoia (Remaster)", "Remaster Extended Mix"),
        ("Paranoia - Remaster", "Paranoia (Remastered)", "Remastered Extended Mix"),
        ("Kick Back (2024)", "Kick Back (2024)", "2024 Extended Mix"),
        ("Kick Back - Live", "Kick Back (Live)", "Live Extended Mix"),
        ("Kick Back - Live", "Kick Back - Live", "Live Extended Mix"),
    )

    def test_a_zusatz_auch_im_namen_besteht_das_tor(self):
        for sp, bp, mix in self.FORM_A:
            with self.subTest(sp=sp, bp=bp, mix=mix):
                res, logs = _run(sp, bp, mix, sp_len=245)
                self.assertNotIn(KEIN_TITEL, logs)

    def test_b_zusammenschreibung_re_rub(self):
        for sp, mix in (("Lookin' Good (ReRub)", "Extended Re Rub"),
                        ("Lookin' Good (Re Rub)", "Extended ReRub"),
                        ("Lookin' Good (Rerub)", "Extended Re-Rub"),
                        ("Lookin' Good (ReRub)", "Re-Rub Extended Mix")):
            with self.subTest(sp=sp, mix=mix):
                res, logs = _run(sp, "Lookin' Good", mix, sp_len=245)
                self.assertEqual(_tid(res), 1, logs)

    def test_gegenprobe_zusatz_nur_bei_beatport_bleibt_kein_titel(self):
        """Ohne den Zusatz bei Spotify wird im Beatport-Namen nichts gestrichen."""
        for sp, bp, mix in (("Lookin' Good", "Lookin' Good (Re Rub)", "Re Rub Extended Mix"),
                            ("Paranoia", "Paranoia (Remastered)", "Remastered Extended Mix")):
            with self.subTest(sp=sp, bp=bp):
                res, logs = _run(sp, bp, mix, sp_len=245)
                self.assertIsNone(res, logs)
                self.assertIn(KEIN_TITEL, logs)

    def test_gegenprobe_anderer_zusatz_im_namen_bleibt(self):
        """Gestrichen wird bei Beatport nur der Zusatz, den Spotify traegt:
        '(Live)' im Beatport-Namen bleibt gegen Spotify '- Remaster'."""
        res, logs = _run("Paranoia - Remaster", "Paranoia (Live)", "Remaster Live Extended Mix",
                         sp_len=245)
        self.assertIsNone(res, logs)
        self.assertIn(KEIN_TITEL, logs)

    def test_gegenprobe_haupttitel_bleibt(self):
        res, logs = _run("Uptempo Killer", "Killer (Uptempo)", "Uptempo Extended Mix")
        self.assertIsNone(res, logs)


class TestJahresFassungIstKeinVariantenName(unittest.TestCase):
    """Anlass: Gegenprobe zu README Zeile 77 (Paket bt) — Spotify
    'Paranoia' (nackt) wurde durch [2024 Extended Mix] ersetzt (schon am
    Ausgangsstand basis). Ursache: die Ausnahme fuer einen nackten Titel ohne
    Standard-Version (bewusste Regel, variant_free) las '2024' wie einen
    Varianten-Namen ('Festival'). Absicht: ein Wort mit Ziffer im Mix-Namen
    ist eine Jahres-/Versions-Fassung und nie ein Ersatz; die Genre-Variante
    bleibt wie vorgegeben ein Fund."""

    def test_jahr_oder_nummer_kein_ersatz(self):
        for mix in ("2024 Extended Mix", "2024 Mix", "2k24 Extended Mix", "V2 Extended Mix"):
            with self.subTest(mix=mix):
                res, logs = _run("Paranoia", "Paranoia", mix)
                self.assertIsNone(res, logs)

    def test_genre_variante_bleibt_fund(self):
        res, logs = _run("Paranoia", "Paranoia", "Festival Extended Mix")
        self.assertEqual(_tid(res), 1, logs)

    def test_gleiches_jahr_bleibt_fund(self):
        """BP-E8 unberuehrt: 'Love Story 2026' -> [2026 Mix]."""
        res, logs = _run("Love Story 2026", "Love Story", "2026 Mix")
        self.assertEqual(_tid(res), 1, logs)

    # --- Neunte Welle, Paket w9, Teil 1:
    # Anlass Spotify 'Kick Back' (210 s), Beatport fuehrt
    # nur 'Kick Back' [2k24] (420 s) -> Fund, ebenso '2024', 'V2', '2', '2K26'
    # (schon am Stand basis). Ursache: die dritte Probe in _mix_ok verhinderte
    # nur das Wegfallen des Ziffer-Worts; same_version nimmt eine nackte
    # Zahlklammer '(2k24)' nicht als Fassung. Gegenprobe: 'Kick Back 2024'
    # fand [2024] nicht, obwohl 'Love Story 2026' [2026 Mix] findet. Absicht:
    # ein Mix-Name, der nur die Zahl ist, ist eine Jahres-/Versions-Fassung wie
    # '2024 Extended Mix' und nur fuer den Spotify-Titel mit GENAU dieser Zahl
    # am Ende ein Fund (derselbe Weg wie BP-E8, _year_as_mix).

    def test_nur_zahl_ist_kein_ersatz(self):
        for mix in ("2024", "2k24", "2K24", "V2", "2", "2K26"):
            with self.subTest(mix=mix):
                res, logs = _run("Kick Back", "Kick Back", mix, sp_len=210)
                self.assertIsNone(res, logs)

    def test_zahl_mit_fassungswort_kein_ersatz(self):
        """Wie bisher; '2024 Edit' nachgemessen (am Vergleichsstand: kein Fund)."""
        for mix in ("2024 Extended Mix", "2024 Remaster", "2024 Edit", "2024 Mix"):
            with self.subTest(mix=mix):
                res, logs = _run("Kick Back", "Kick Back", mix, sp_len=210)
                self.assertIsNone(res, logs)

    def test_gleiche_zahl_am_titelende_ist_fund(self):
        for sp, mix in (("Kick Back 2024", "2024"), ("Kick Back 2k24", "2K24"),
                        ("Kick Back V2", "V2")):
            with self.subTest(sp=sp, mix=mix):
                res, logs = _run(sp, "Kick Back", mix, sp_len=210)
                self.assertEqual(_tid(res), 1, logs)

    def test_andere_zahl_oder_schreibung_kein_fund(self):
        """Keine Jahres-Arithmetik, keine andere Schreibung derselben Zahl."""
        for mix in ("2025", "2k24", "V2"):
            with self.subTest(mix=mix):
                res, logs = _run("Kick Back 2024", "Kick Back", mix, sp_len=210)
                self.assertIsNone(res, logs)

    def test_zahl_auch_im_beatport_namen_ist_fund(self):
        """Beatport fuehrt die Zahl auch OHNE
        Klammer im Tracknamen ('Kick Back 2024' [2024]). Spotify 'Kick Back
        2024' fand das am Vergleichsstand, nach Teil 1 nicht mehr: _year_as_mix
        machte 'Kick Back (2024)' daraus, das Titel-Tor verglich 'kick back'
        mit 'kick back 2024'. Ursache: _year_as_mix sah den Beatport-Namen
        nicht an, und die Sperre in _mix_ok galt auch fuer eine Zahl, die
        zum Namen gehoert. Absicht: steht der Mix-Name (ein Wort mit Ziffer)
        als letztes Wort im Beatport-Namen, bleibt der Spotify-Titel und die
        Zahl sperrt nicht (Urteil wie am Vergleichsstand); der nackte Titel und
        eine andere Zahl bleiben kein Fund."""
        for sp, name, mix, soll in (
                ("Kick Back 2024", "Kick Back 2024", "2024", 1),
                ("CHAMP 2K26", "CHAMP 2K26", "2K26", 1),
                ("Party Like 1999", "Party Like 1999", "1999", 1),
                ("Kick Back 2k24", "Kick Back 2K24", "2K24", 1),
                ("Kick Back V2", "Kick Back v2", "V2", 1),
                ("CHAMP 2K26", "CHAMP (2K26)", "2K26", 1),
                ("Kick Back", "Kick Back 2024", "2024", None),
                ("Kick Back 2025", "Kick Back 2024", "2024", None),
                ("Kick Back 2024", "Kick Back 2024", "2025", None),
                ("Kick Back 2024", "Kick Back 2024", "V2", None),
                # '2024 Mix': am Ausgangsstand ein Fund, nach der sechsten Welle
                # nicht mehr; seit dem Nachtrag vom 05.12.2026 wieder
                # (tests/test_audit_nachtrag_beatport_zahl_im_mix.py).
                ("Kick Back 2024", "Kick Back 2024", "2024 Mix", 1),
                ("2024", "2024", "2024", 1),
                ("Kick Back 2024 (Radio Edit)", "Kick Back 2024", "2024", 1)):
            with self.subTest(sp=sp, name=name, mix=mix):
                res, logs = _run(sp, name, mix, sp_len=210)
                self.assertEqual(_tid(res), soll, logs)

    def test_jahr_mit_mix_wie_bisher(self):
        for mix, soll in (("2026 Mix", 1), ("2019 Mix", None), ("Original Mix", None)):
            with self.subTest(mix=mix):
                res, logs = _run("Love Story 2026", "Love Story", mix, sp_len=210)
                self.assertEqual(_tid(res), soll, logs)

    def test_genre_variante_ohne_standard_bleibt_fund(self):
        res, logs = _run("Fire", "Fire", "Hardstyle Extended Mix", sp_len=210)
        self.assertEqual(_tid(res), 1, logs)

    def test_original_mix_vor_jahresfassung(self):
        s, logs = _fake_search([_e(1, "Kick Back", "2k24", length=420),
                                _e(2, "Kick Back", "Original Mix", length=300)])
        res = s.find_upgrade(ART, "Kick Back", 210, all_artists=[ART])
        self.assertEqual(_tid(res), 2, logs)


class TestCNichtTextInAllArtists(unittest.TestCase):
    """C: ein Nicht-Text in all_artists zaehlt nicht mit, die Suche laeuft
    durch wie am Ausgangsstand (dort Fund)."""

    def test_nicht_text_kein_abbruch(self):
        for extra in (None, 5, "", ["x"], {"name": "x"}, 1.5):
            with self.subTest(extra=extra):
                res, logs = _run("Song", "Song", "Extended Mix", all_artists=(ART, extra))
                self.assertEqual(_tid(res), 1, logs)

    def test_nicht_text_vorn(self):
        res, logs = _run("Song", "Song", "Extended Mix", all_artists=(5, ART))
        self.assertEqual(_tid(res), 1, logs)

    def test_nicht_text_mit_anker_regel(self):
        """Die Anker-Regel (_drop_other_acts) arbeitet mit den Text-Eintraegen
        weiter: eine andere Zusammenarbeit neben dem Anker bleibt kein Ersatz."""
        s, logs = _fake_search([_e(1, "Song", "Extended Mix", (ART, "Fremd"), 400),
                                _e(2, "Song", "Extended Mix", (ART, "Gast"), 180)])
        res = s.find_upgrade(ART, "Song", 200, all_artists=[ART, 7, "Gast"])
        self.assertIsNone(res, logs)
        self.assertTrue(any("andere Zusammenarbeit" in x for x in logs), logs)


class TestReadmeBeatport(unittest.TestCase):
    """Die Anleitung (Beatport-Absatz) nennt den Wortvergleich und die
    Beispiele, die die Tests oben ausfuehren."""

    def test_satz_steht_im_beatport_absatz(self):
        import os
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            absatz = next(z for z in fh.read().splitlines() if z.startswith("- **Beatport**"))
        for teil in ("Beatport compares titles word by word like the other shops",
                     "*Into The Light [Extended Mix]*", "*Paranoia - Remaster*",
                     "*Uptempo Killer* is not *Killer [Uptempo Extended Mix]*",
                     "*[2024 Extended Mix]*",
                     "*Re-Rub* equals *Re Rub* and *ReRub*"):
            with self.subTest(teil=teil):
                self.assertIn(teil, absatz)

    def test_mix_nur_aus_der_zahl(self):
        """Neunte Welle, Paket w9, Teil 1: beide Saetze nennen den Mix, der
        nur die Zahl ist; die Beispiele fuehrt find_upgrade aus."""
        import os
        readme = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "README.md")
        with open(readme, encoding="utf-8") as fh:
            absatz = next(z for z in fh.read().splitlines() if z.startswith("- **Beatport**"))
        self.assertIn("a number in the mix name is a year version, never a variant for a plain title (*Paranoia* "
                      "is not replaced by *[2024 Extended Mix]*, nor *Kick Back* by a mix name that is only the "
                      "number, *[2k24]*)", absatz)
        self.assertIn("just as a number at the end matches a mix name that is only that number (*Kick Back 2k24* "
                      "→ *Kick Back [2K24]*, never *[2024]*)", absatz)
        self.assertIsNone(_run("Kick Back", "Kick Back", "2k24")[0])
        self.assertEqual(_tid(_run("Kick Back 2k24", "Kick Back", "2K24")[0]), 1)
        self.assertIsNone(_run("Kick Back 2k24", "Kick Back", "2024")[0])


if __name__ == "__main__":
    unittest.main()
