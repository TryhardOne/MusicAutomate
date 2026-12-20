"""Audit 04.12.2026, sechste Welle, Paket kl (Teil 2): Blackreaper, weitere
eindeutige Fassungswoerter im EP-Namen.

Anlass: mit der echten Produktseite 'Dimitri K - Made For War'
nachgestellt: ein EP, dessen Name ein Fassungswort traegt, ersetzte das
Original. 'Made For War Rerubbed', 'Reconstructed', 'Revamped', 'Remade',
'Redux', 'Retouched', 'Reinterpreted', 'Remodelled' und 'Remixe' lieferten
ueber den EP-Zweig 'Blackreaper Upgrade (EP, Variante Push The Limit WAV
(Extended Version))'.

Ursache: der EP-Zweig erkennt eine andere Fassung nur an festen Woertern
(_EP_PLURAL_RE, _EP_OTHER_VERSION_RE) und an den Fassungswoertern von utils;
diese Woerter (bzw. ihre Mehrzahl/Partizipien und Bindestrich-Formen)
standen in keiner Liste.

Absicht: _EP_OTHER_VERSION_RE um genau diese ganzen Woerter erweitern (mit
und ohne Bindestrich hinter 're'). Keine allgemeine Regel 'Re...'/'...ed'
(bewusst so): 'Reloaded', 'Reborn', 'Resurrection', 'Revenge',
'Wasted', 'Twisted' sind normale EP-Namen und bleiben ein Fund.

Kein Netz: Suche und Abrufe sind Attrappen; die Seite ist die echte 'Made
For War' (tests/fixtures).
"""

import unittest

from tests.test_audit_2026_12_04_blackreaper import BASE, _made_for_war_variants, _page, _resp, _run

URL = BASE + "dimitri-k-made-for-war?_pos=12&_sid=y&_ss=r&variant=53356054118742"


def _mfw(extra):
    name = f"Dimitri K - Made For War {extra}".strip()
    return _run("Dimitri K", "Push The Limit", 192, [URL], [_resp(_page(name, _made_for_war_variants()))])


class TestNeueFassungswoerter(unittest.TestCase):

    # Am Vergleichsstand jeweils FUND ueber den EP-Zweig (gemessen).
    NEU_GESPERRT = (
        "Rerubbed", "Re-Rubbed", "Rerubs", "Re-Rubs",
        "Redux",
        "Remade", "Re-Made", "Re-Make", "Remakes", "Re-Makes",
        "Reconstructed", "Re-Constructed", "Reconstruction", "Re-Construction", "Reconstructions",
        "Reinterpreted", "Re-Interpreted", "Reinterpretation", "Re-Interpretation", "Reinterpretations",
        "Retouched", "Re-Touched",
        "Remodelled", "Remodeled", "Re-Modelled", "Re-Modeled",
        "Revamped", "Re-Vamped",
        "Remixe", "Re-Mixe",
    )

    def test_neue_woerter_kein_fund(self):
        for extra in self.NEU_GESPERRT:
            with self.subTest(extra=extra):
                br, result, getter, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertEqual(getter.call_count, 1, lines)
                self.assertIn(f"Blackreaper: Titel passt nicht ('Made For War {extra}')", lines)

    def test_redux_sperrt_auch_einen_originaltitel(self):
        """Bewusst: 'Redux' traegt auch ein echtes
        Originalalbum ('Terminal Redux' von Vektor, album_type album, in
        aufgezeichneten Spotify-Antworten). Ein Blackreaper-EP mit so einem Namen gilt
        als andere Fassung: fail-closed, nur Recall (kein echtes
        Blackreaper-Produkt traegt das Wort). Ein Artist-Name mit dem Wort
        ('Redux Rangers') sperrt nicht."""
        br, result, _, lines = _run("Dimitri K", "Push The Limit", 192, [URL],
                                    [_resp(_page("Dimitri K - Terminal Redux", _made_for_war_variants()))])
        self.assertIsNone(result, lines)
        self.assertIn("Blackreaper: Titel passt nicht ('Terminal Redux')", lines)
        br, result, _, lines = _run("Redux Rangers", "Push The Limit", 192, [URL],
                                    [_resp(_page("Redux Rangers - Made For War", _made_for_war_variants()))])
        self.assertEqual(result, URL, lines)

    def test_schon_vorher_gesperrt(self):
        """'Re-Rub', 'Rerub' und 'Remake' (Einzahl) sperrte schon same_version
        ('Fassung passt nicht'); das bleibt so."""
        for extra in ("Re-Rub", "Rerub", "Remake"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenproben_bleiben_fund(self):
        for extra in ("", "Reloaded", "Reborn", "Resurrection", "Revenge", "Wasted", "Twisted",
                      "Re-Loaded", "Remodel Records", "Made", "Constructed", "Touched", "Vamped"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)
                self.assertTrue(any("Blackreaper Upgrade (EP, Variante Push The Limit WAV (Extended Version))"
                                    in line for line in lines), lines)


class TestTrennerZwischenReUndStamm(unittest.TestCase):
    """Audit 04.12.2026, siebte Welle, Paket w7kl (Teil 3).

    Anlass: Grenzfaelle nach der sechsten Welle (Paket kl):
    'Made For War Re Rubbed', 'Re\u2013Made'
    (Halbgeviertstrich), 'Re Mixe' und 'Re Imagined' lieferten weiter den Fund
    ueber die EP-Seite.
    Ursache: _EP_OTHER_VERSION_RE kannte zwischen 're' und dem Wortstamm nur
    den einfachen Bindestrich.
    Absicht: fuer JEDES Wort dieser Liste mit 're' + Stamm gilt dazwischen
    nichts, '-', ein typografischer Strich (U+2010 bis U+2015) oder Leerraum.
    Keine neue Wortfamilie, keine allgemeine Regel 'Re...'/'...ed'."""

    STAEMME = ("Wired", "Imagined", "Visited", "Rubs", "Rubbed", "Made", "Make", "Makes",
               "Constructed", "Construction", "Constructions", "Interpreted", "Interpretation",
               "Interpretations", "Touched", "Modelled", "Modeled", "Vamped", "Mixe")
    TRENNER = (" ", "  ", "\t", "\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015")

    def test_mit_leerraum_oder_strich_kein_fund(self):
        for stamm in self.STAEMME:
            for sep in self.TRENNER:
                extra = f"Re{sep}{stamm}"
                with self.subTest(extra=extra):
                    br, result, getter, lines = _mfw(extra)
                    self.assertIsNone(result, lines)
                    self.assertFalse(br.errored)
                    self.assertEqual(getter.call_count, 1, lines)
                    self.assertFalse(any("Blackreaper Upgrade" in line for line in lines), lines)

    def test_gegenproben_bleiben_fund(self):
        """Gegenproben der sechsten Welle und eigene mit Leerzeichen; dazu
        Stamm-Woerter, die nicht in der Liste stehen ('Re Vamp', 'Re Loaded')."""
        for extra in ("Reloaded", "Reborn", "Released", "Rejected", "Resurrected", "Wasted", "Twisted",
                      "Revamp", "Remodel", "Retouch", "Reconstruct", "We Are Made", "Fire Made",
                      "Re Loaded", "Re Born", "Re Vamp", "Pure Mixe", "Are Made"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)

    def test_apostroph_re_bleibt_fund(self):
        """Anlass: hinter einem Apostroph ist
        're' fuer \\b ebenfalls ein Wortanfang; mit dem Leerraum zwischen 're'
        und Stamm sperrte das Muster normale EP-Namen wie "We're Made For War",
        "You're Touched" und "They're Wired" (am Vergleichsstand ein Fund).
        Absicht: ein 're' direkt hinter einem Apostroph (' oder ’) ist
        die Kurzform von 'are', kein Fassungswort; nur Recall."""
        for name in ("We're Made For War", "We’re Made For War", "You're Touched",
                     "They're Wired", "We're Re Made", "You’re Mixe"):
            with self.subTest(name=name):
                br, result, _, lines = _run("Dimitri K", "Push The Limit", 192, [URL],
                                            [_resp(_page(f"Dimitri K - {name}", _made_for_war_variants()))])
                if "Re Made" in name:
                    self.assertIsNone(result, lines)  # das zweite 'Re Made' bleibt gesperrt
                else:
                    self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)

    def test_core_mixed_unveraendert(self):
        """'Core Mixed' (in der Gegenprobe als Fund genannt) war schon am
        Vergleichsstand KEIN Fund: _EP_PLURAL_RE sperrt das Partizip 'Mixed'
        als ganzes Wort. Unveraendert."""
        br, result, _, lines = _mfw("Core Mixed")
        self.assertIsNone(result, lines)
        self.assertFalse(br.errored)


class TestMehrzahlMusterMitTrenner(unittest.TestCase):
    """Audit 04.12.2026, Nachtrag zur siebten Welle (w7kl, Teil 3).

    Anlass: offener Rest aus Paket w7kl, nachgemessen am
    Stand des Pakets: 'Made For War Re Worked', 'Re Fixed', 'Re Works', 'Re Fix'
    und 'Re\u2013Worked' (Halbgeviertstrich) lieferten weiter den Fund ueber die
    EP-Seite, waehrend 'Re-Worked' und 'Reworked' gesperrt waren.
    Ursache: _EP_PLURAL_RE kannte zwischen 're' und 'work'/'fix' nur den
    einfachen Bindestrich; _ep_version_base strich nur ihn.
    Absicht: dieselben Trenner wie in _EP_OTHER_VERSION_RE (nichts, '-',
    U+2010 bis U+2015, Leerraum); die Einzahl 'Re Work'/'Re Fix' braucht wie
    bisher 'Re-Work' einen Trenner ('Rework'/'Refix' sperrt same_version)."""

    STAEMME = ("Work", "Works", "Worked", "Fix", "Fixes", "Fixed")
    TRENNER = TestTrennerZwischenReUndStamm.TRENNER

    def test_rework_refix_mit_leerraum_oder_strich_kein_fund(self):
        for stamm in self.STAEMME:
            for sep in self.TRENNER:
                extra = f"Re{sep}{stamm}"
                with self.subTest(extra=extra):
                    br, result, getter, lines = _mfw(extra)
                    self.assertIsNone(result, lines)
                    self.assertFalse(br.errored)
                    self.assertEqual(getter.call_count, 1, lines)
                    self.assertFalse(any("Blackreaper Upgrade" in line for line in lines), lines)

    def test_schon_vorher_gesperrt(self):
        for extra in ("Reworked", "Re-Worked", "Reworks", "Re-Works", "Refixed", "Re-Fixed", "Refixes", "Re-Fix",
                      "Rework", "Refix"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenproben_bleiben_fund(self):
        """'Work'/'Fix' ohne 're' davor und 're' als Wortende bleiben Namen."""
        for extra in ("Works", "Fixed", "Hard Work", "The Fix", "Fire Works", "More Fixed", "Are Worked",
                      "Re Wind", "Re Load"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)


class TestJedesTrennzeichen(unittest.TestCase):
    """Audit 04.12.2026, Nachtrag zur siebten Welle (w7kl, Teil 3).

    Anlass: Nebenfund zu Paket w7kl: 'Made For War Re_Made',
    'Re.Made', 'Re\u2212Made' (Minuszeichen) und 'Re\u200bMade' (unsichtbares
    Zeichen) lieferten weiter den Fund ueber die EP-Seite.
    Ursache: zwischen 're' und dem Stamm zaehlten nur Bindestrich, U+2010 bis
    U+2015 und Leerraum als Trenner.
    Absicht: jede Folge von Zeichen, die weder Buchstabe noch Ziffer sind,
    ist ein Trenner - in beiden Mustern (fail-closed, nur Recall). Ohne 're'
    als Wortanfang bleibt alles ein Name."""

    TRENNER = ("_", ".", "\u2212", "\u200b", ":", ": ", "/", " / ", "\u00b7", " \u00b7 ", "~", "+", "...")

    def test_andere_fassung_kein_fund(self):
        for stamm in ("Made", "Wired", "Imagined", "Rubbed", "Touched", "Mixe"):
            for sep in self.TRENNER:
                extra = f"Re{sep}{stamm}"
                with self.subTest(extra=extra):
                    br, result, getter, lines = _mfw(extra)
                    self.assertIsNone(result, lines)
                    self.assertFalse(br.errored)
                    self.assertEqual(getter.call_count, 1, lines)

    def test_mehrzahl_und_partizip_kein_fund(self):
        for stamm in ("Worked", "Works", "Fixed", "Fix", "Edits", "Masters"):
            for sep in self.TRENNER:
                extra = f"Re{sep}{stamm}"
                with self.subTest(extra=extra):
                    br, result, _, lines = _mfw(extra)
                    self.assertIsNone(result, lines)
                    self.assertFalse(br.errored)
        for extra in ("Mash_Ups", "Mash.Ups", "Mash\u2212Ups", "(Re)Wired", "(Re)Worked", "[Re]Fixed"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenproben_bleiben_fund(self):
        """Kein Wortanfang 're', ein anderes Wort dazwischen oder die
        Zusammenziehung: weiter normale EP-Namen."""
        for extra in ("Fire.Made", "Core_Works", "Pure.Mixe", "Do Re Mi", "Re Mi Fixed", "Re.Load", "Re_Born",
                      "We're... Made", "You're. Wired", "They're_Touched", "Are.Worked"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)


class TestZusammenziehungIstKeinFassungswort(unittest.TestCase):
    """Audit 04.12.2026, Nachtrag zur siebten Welle (w7kl, Teil 3).

    Anlass: nachgemessen am Stand des Pakets w7kl: seit dort zwischen 're' und
    dem Stamm auch Leerraum gilt, sperrte das 're' einer Zusammenziehung
    ("We're Made For War", "You're Wired", "They're Touched") den EP-Zweig -
    vor der siebten Welle waren das normale EP-Namen mit Fund.
    Ursache: die Wortgrenze vor 're' greift auch hinter dem Apostroph.
    Absicht: Leerraum ist kein Trenner, wenn vor dem 're' Buchstabe +
    Apostroph (' \u2019 \u02bc, dazu Akut \u00b4, Gravis und \u2018 an seiner
    Stelle - Rest zu Paket w7kl) stehen. Ein Fassungswort in
    Anfuehrungszeichen ("'Re Wired'") bleibt gesperrt - dort steht vor dem
    Apostroph kein Buchstabe. Ohne Leerraum ("Rock'n'Reworked") gilt alles
    wie vor der siebten Welle."""

    def test_zusammenziehung_bleibt_fund(self):
        for extra in ("We're Made", "You're Wired", "They're Touched", "We\u2019re Made", "We\u02bcre Made",
                      "You're Fixed", "We're Worked", "They're Mixe", "We're Made For This", "WE'RE MADE",
                      "You're  Wired", "We\u00b4re Made For War", "We\u0060re Made For War",
                      "We\u2018re Made", "You\u00b4re Touched"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)

    def test_fassungswort_in_anfuehrungszeichen_bleibt_gesperrt(self):
        for extra in ("'Rewired'", "'Re Wired'", "\u2018Reimagined\u2019", "\u2018Re Imagined\u2019",
                      "'Reworked'", "'Re Worked'", "\u2019Remade\u2019", "\u2019Re Made\u2019", "'Re-Fixed'",
                      "'Re Fixed'", "\u00b4Re Wired\u00b4", "\u0060Re Wired\u0060",
                      "\u2018Re Made\u2019"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertFalse(any("Blackreaper Upgrade" in line for line in lines), lines)

    def test_ohne_leerraum_wie_vor_der_siebten_welle(self):
        """Fassungswort direkt hinter Buchstabe + Apostroph, ohne Leerraum
        nach 're': war schon vor der siebten Welle gesperrt und bleibt es."""
        for extra in ("Rock'n'Reworked", "Rock'n'Rewired", "Rock'n'Re-Wired", "Rock'n'Remixes", "Rock'n'Re-Fixed"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_re_hinter_einzelnem_buchstaben_ist_fassungswort(self):
        """Neunte Welle, Paket w9, Teil 3.
        Anlass: "Rock'n'Re Wired", "Rock'n'Re Made",
        "Rock'n'Re Worked", "Rock’n’Re Wired" und "Rock'n'Re.Made"
        sperrten den EP-Zweig nicht; die Extended-Variante des Fassungs-EPs
        ersetzte das Original (Fund). Ursache: der Rueckblick in _RE_JOIN hielt
        JEDES 're' hinter Buchstabe + Apostroph fuer eine Zusammenziehung,
        auch hinter dem einzelnen 'n' von "Rock'n'". Absicht: eine
        Zusammenziehung ist nur ein 're' hinter mindestens ZWEI Buchstaben +
        Apostroph (We're, You're, They're)."""
        for extra in ("Rock'n'Re Wired", "Rock’n’Re Made", "Rock'n'Re Worked", "Rock'n'Re.Made",
                      "Rock’n’Re Wired", "Rock'n'Re Made"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertFalse(any("Blackreaper Upgrade" in line for line in lines), lines)

    def test_zusammenziehung_hinter_zwei_buchstaben_bleibt_fund(self):
        """Gegenprobe zu Teil 3: die Zusammenziehung bleibt ein Name."""
        for extra in ("We're Made For War", "They’re Wired", "We´re Made For War",
                      "We`re Made For War"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)


class TestMehrzahlWeitererFassungswoerter(unittest.TestCase):
    """Audit 04.12.2026, Nachtrag zur siebten Welle (w7kl, Teil 3).

    Anlass: Probe ueber Mehrzahl und Partizip aller Fassungswoerter,
    die same_version in der Einzahl kennt (74 Woerter, je 7 Formen): 'Made For
    War Remasters', 'Reedits', 'Reedited', 'Demos', 'Megamixes', 'Megamixed',
    'Reprises', 'Reprised', 'Remodes', 'Remoded', 'Intros', 'Outros' und
    'Mash Ups' lieferten den Fund ueber die EP-Seite, waehrend die Einzahl
    ('Remaster', 'Reedit', 'Demo' ...) gesperrt war.
    Ursache: _EP_PLURAL_RE fuehrte nur einen Teil der Fassungswoerter.
    Absicht: genau diese Formen auf die Grundform zurueckfuehren, kein
    allgemeines '...s'/'...ed'. 'Lives', 'Cuts', 'Singles', 'Originals',
    'Masters' bleiben normale EP-Namen."""

    NEU_GESPERRT = ("Remasters", "Re-Masters", "Re Masters", "Reedits", "Reedited", "Demos", "Megamixes",
                    "Megamixed", "Reprises", "Reprised", "Remodes", "Remoded", "Intros", "Outros", "Mash Ups",
                    "Mash-Ups", "Mash\u2013Ups")

    def test_mehrzahl_und_partizip_kein_fund(self):
        for extra in self.NEU_GESPERRT:
            with self.subTest(extra=extra):
                br, result, getter, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertEqual(getter.call_count, 1, lines)
                self.assertFalse(any("Blackreaper Upgrade" in line for line in lines), lines)

    def test_einzahl_schon_vorher_gesperrt(self):
        for extra in ("Remaster", "Remastered", "Reedit", "Re-Edits", "Demo", "Megamix", "Reprise", "Remode", "Intro",
                      "Outro", "Mashup", "Mashups", "Mash Up"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenproben_bleiben_fund(self):
        for extra in ("Lives", "Cuts", "Singles", "Originals", "Acoustics", "Pianos", "Masters", "Master",
                      "Mastered", "Demon", "Demolition", "Democracy", "Introspection", "Reprisal", "Mash",
                      "Remodel", "Editor", "Outrun"):
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)


class TestAnleitungNenntDieWoerter(unittest.TestCase):
    """Audit 04.12.2026, Nachtrag zur siebten Welle: der Satz
    der README ueber EP-Namen mit Fassungswort ('An EP name that names another
    version without brackets (...) blocks it as well; ... do not.').

    Anlass: der Satz nannte nur Bindestrich-Formen; kein Test las ihn.
    Absicht: jedes dort genannte Wort sperrt wirklich, jedes Gegenbeispiel
    bleibt ein Fund - ueber die echte Suchfunktion (Suche/Abrufe Attrappen)."""

    def _satz(self):
        import pathlib
        import re
        text = (pathlib.Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        found = re.search(r"An EP name that names another version without brackets \((.*?)\) blocks it as well; (.*?) do not\.",
                          text)
        self.assertIsNotNone(found)
        stars = re.compile(r"\*([^*]+)\*")
        return stars.findall(found.group(1)), stars.findall(found.group(2))

    def test_genannte_woerter_sperren(self):
        genannt, _ = self._satz()
        self.assertGreaterEqual(len(genannt), 30, genannt)
        for wort in genannt:
            if wort == "We're Made":
                continue
            extra = wort.replace("\u2026 ", "Uptempo ")
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)

    def test_gegenbeispiele_bleiben_fund(self):
        genannt, gegen = self._satz()
        self.assertIn("We're Made", genannt)
        self.assertEqual(gegen, ["Reloaded", "Reborn", "Masters", "Singles"])
        for extra in gegen + ["We're Made"]:
            with self.subTest(extra=extra):
                br, result, _, lines = _mfw(extra)
                self.assertEqual(result, URL, lines)
                self.assertFalse(br.errored)


if __name__ == "__main__":
    unittest.main()
