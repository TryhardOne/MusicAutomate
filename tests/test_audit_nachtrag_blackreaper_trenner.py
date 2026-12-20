"""Audit 04.12.2026, Nachtrag vom 05.12.2026: Blackreaper,
Trenner zwischen 'Re' und Stamm bei ALLEN Fassungswoertern des EP-Namens.

Anlass: die Anleitung sagt allgemein, Formen mit Bindestrich, Gedankenstrich,
Leerzeichen oder einem anderen Zeichen zwischen 'Re' und Stamm zaehlten
gleich. Nachgemessen am Stand nach der neunten Welle, echte Produktseite
'Dimitri K - Made For War': 'Re-Prise', 'Re-Mode' (auch Mehrzahl und
Partizip, mit jedem Trenner), 'Re_Mixes', 'Re.Edit', 'Re.Master',
'Re.Mastered' und 'Re.Rub' lieferten weiter den EP-Fund - ein EP mit so
einem Namen ersetzte das Original.

Ursache: _EP_PLURAL_RE kannte den Trenner nur bei work, fix, edit und master
(Mehrzahl) bzw. work, fix und edit (Partizip), die Einzahl mit Trenner nur
bei work und fix; 'remix', 'remode' und 'reprise' standen ohne Trenner da.
Die uebrigen Formen fing bisher nur der Kern ab, und der kennt als Trenner
nur Bindestrich und Leerzeichen.

Absicht: derselbe Trenner (_RE_JOIN) fuer jeden Stamm der Liste, in
Einzahl, Mehrzahl und Partizip. Keine allgemeine Regel 'Re...' (bewusst
so): 'Reloaded', 'Reborn', 'Fire Mode', 'Rare Edit' bleiben Namen.

Kein Netz: Suche und Abrufe sind Attrappen; die Seite ist die echte 'Made
For War' (tests/fixtures).
"""

import unittest

from tests.test_audit_w6_blackreaper_ep_woerter import _mfw

# Trenner zwischen 'Re' und Stamm: Bindestrich, Halbgeviertstrich, Leerzeichen,
# Punkt, Unterstrich, Doppelpunkt, Minuszeichen, zwei Leerzeichen.
TRENNER = ("-", "\u2013", " ", ".", "_", ":", "\u2212", "  ")

# Stamm -> (Einzahl, Mehrzahl, Partizip) hinter 'Re' + Trenner
STAEMME = {
    "Work": ("Work", "Works", "Worked"),
    "Fix": ("Fix", "Fixes", "Fixed"),
    "Edit": ("Edit", "Edits", "Edited"),
    "Master": ("Master", "Masters", "Mastered"),
    "Mix": ("Mix", "Mixes", "Mixed"),
    "Mode": ("Mode", "Modes", "Moded"),
    "Prise": ("Prise", "Prises", "Prised"),
    "Rub": ("Rub", "Rubs", "Rubbed"),
    "Make": ("Make", "Makes", "Made"),
}


class TestJederStammMitJedemTrenner(unittest.TestCase):

    def test_kein_fund(self):
        for stamm, formen in STAEMME.items():
            for form in formen:
                for trenner in TRENNER:
                    extra = f"Re{trenner}{form}"
                    with self.subTest(extra=extra):
                        br, result, _getter, lines = _mfw(extra)
                        self.assertIsNone(result, lines)
                        self.assertFalse(br.errored, lines)

    def test_ohne_trenner_wie_bisher_kein_fund(self):
        for stamm, formen in STAEMME.items():
            for form in formen:
                extra = f"Re{form.lower()}"
                with self.subTest(extra=extra):
                    br, result, _getter, lines = _mfw(extra)
                    self.assertIsNone(result, lines)
                    self.assertFalse(br.errored, lines)

    def test_redux_mit_trenner_kein_fund(self):
        """Jedes Wort der Liste, das mit 're' beginnt, gilt mit Trenner
        gleich - auch 'Redux' (die Anleitung sagt es so allgemein)."""
        for trenner in ("",) + TRENNER:
            extra = f"Re{trenner}Dux"
            with self.subTest(extra=extra):
                br, result, _getter, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored, lines)

    def test_grossschreibung_egal(self):
        for extra in ("RE-PRISE", "re_mixes", "RE.EDIT", "re.mastered", "Re-MODE", "RE.RUB"):
            with self.subTest(extra=extra):
                br, result, _getter, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored, lines)


class TestNamenBleibenFund(unittest.TestCase):
    """Gegenproben: kein Wortanfang 're', eine Zusammenziehung oder ein
    anderes Wort - der EP-Zweig liefert weiter den Fund."""

    BLEIBT_FUND = (
        "Fire Mode", "Core Master", "Dare Mode", "Reloaded", "Reborn", "We're Mode", "They\u2019re Prise",
        "Remodel", "Reprisal", "Remission", "Premaster Area", "Mode", "Prise", "Rub", "Area Mode",
        "Pre-Mode", "Tre Prise", "Are Rub",
    )

    def test_bleibt_fund(self):
        for extra in self.BLEIBT_FUND:
            with self.subTest(extra=extra):
                br, result, _getter, lines = _mfw(extra)
                self.assertIsNotNone(result, lines)
                self.assertFalse(br.errored, lines)


# U+02BC (MODIFIER LETTER APOSTROPHE): steht in der Apostroph-Klasse von
# _RE_JOIN, ist nach Unicode aber ein Buchstabe (Kategorie Lm).
AB = chr(0x02BC)


class TestBuchstabenApostroph(unittest.TestCase):
    """Rest der neunten Welle.

    Anlass: 'Rock' + U+02BC + 'n' + U+02BC + 'Re Wired' lieferte weiter den
    EP-Fund, waehrend dieselbe Form mit jedem anderen Apostroph gesperrt ist.
    Ursache: der Rueckblick in _RE_JOIN verlangt vor Apostroph + 're' zwei
    Buchstaben; U+02BC zaehlt fuer die Buchstabenklasse des Musters selbst
    als Buchstabe, die Folge U+02BC + 'n' galt deshalb als die zwei
    Buchstaben einer Zusammenziehung.
    Absicht: U+02BC ist dort kein Buchstabe; die Zusammenziehung mit U+02BC
    als Apostroph ('We' + U+02BC + 're Made') bleibt ein Name."""

    def test_rock_n_re_kein_fund(self):
        for extra in (f"Rock{AB}n{AB}Re Wired", f"Rock{AB}n{AB}Re Made", f"Rock{AB}n{AB}Re.Made",
                      f"Rock{AB}n{AB}Re Worked", f"Rock{AB}n'Re Wired", f"Rock{AB}N{AB}Re Wired",
                      f"Rock{AB}n{AB}Re Mixes", f"Rock{AB}n{AB}Re Prise"):
            with self.subTest(extra=ascii(extra)):
                br, result, _getter, lines = _mfw(extra)
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored, lines)
                self.assertFalse(any("Blackreaper Upgrade" in line for line in lines), lines)

    def test_zusammenziehung_bleibt_fund(self):
        for extra in (f"We{AB}re Made", f"You{AB}re Wired", f"They{AB}re Touched", f"WE{AB}RE MADE",
                      f"We{AB}re Mode", f"You{AB}re Touched"):
            with self.subTest(extra=ascii(extra)):
                br, result, _getter, lines = _mfw(extra)
                self.assertIsNotNone(result, lines)
                self.assertFalse(br.errored, lines)


if __name__ == "__main__":
    unittest.main()
