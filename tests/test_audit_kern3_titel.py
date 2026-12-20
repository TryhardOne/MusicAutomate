"""Matching-Kern (kern3 C3): base_title_ratio vergleicht Wort fuer
Wort.

Vorher war base_title_ratio die reine Zeichen-Aehnlichkeit (token_sort_ratio)
und liess bei langen Titeln ein Wort mehr oder ein anderes Wort desselben
Artists ueber die Schwellen der Shops (80 bis 92). Jetzt: dieselbe Zahl wie
bisher, wenn die Woerter gleich sein duerfen, sonst 0.
"""

import contextlib
import io
import unittest

from rapidfuzz import fuzz

from musicautomate.shops.utils import base_title_ratio, clean_base_title, normalize
from tests.test_audit_hardtunes_blackreaper_titel import _blackreaper, _hardtunes
from tests.test_audit_soundcloud_fassung import _find as _soundcloud

A = "Angerfist"


def _basis(title):
    return normalize(clean_base_title(title))


def _ratio(a, b):
    return base_title_ratio(_basis(a), _basis(b))


def _quiet(fn):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn()


class TestC3WortMehrOderAnders(unittest.TestCase):
    """kern3 C3: 'Never Let Me Go Tonight Again' (88,5), 'Never Let Go' (94)
    und 'Into The Light' (92,9) bestanden die Titelschwellen von SoundCloud
    (85) bzw. Blackreaper/Hardtunes (92) — ein anderer Titel desselben
    Artists galt als Fund."""

    VERSCHIEDEN = (
        ("Never Let Me Go Tonight", "Never Let Me Go Tonight Again"),
        ("Never Let Me Go", "Never Let Go"),
        ("Into The Night", "Into The Light"),
        ("Children Of The Night", "Children Of The Light"),
        ("Don't Stop The Madness", "Don't Stop The Madness Now"),
        ("We Are The Hardstyle Generation", "We Are The Hardstyle Generation Forever"),
        ("Spirit Of The Underground", "Spirit Of Underground Tonight"),
        ("Raise Your Fist", "Raise Your First"),
        ("Hardcore Will Never Die", "Hardcore Will Never Die, But You Will"),
        ("We Will Rock You", "We Will Rock"),
        ("A New Beginning", "The New Beginning"),
    )

    def test_anderer_titel_ist_null(self):
        for a, b in self.VERSCHIEDEN:
            with self.subTest(a=a, b=b):
                self.assertEqual(_ratio(a, b), 0.0)
                self.assertEqual(_ratio(b, a), 0.0)

    def test_verlaengerung_bleibt_null(self):
        # Das Gate aus kern2 B7 bleibt: Verlaengerung ist keine Schreibvariante.
        for a, b in (("Heaven", "Heavens"), ("Revolution", "Revolutions"), ("Fire", "Fired"),
                     ("Close", "Closer"), ("King", "Kin")):
            with self.subTest(a=a, b=b):
                self.assertEqual(_ratio(a, b), 0.0)

    def test_slang_aus_der_festen_liste_ist_dasselbe_wort(self):
        # Die Regel C3 nahm 'U'/'You', 'Ur'/'Your' und 'Tha'/'The' zuerst als
        # bewussten Recall-Verlust hin. Eine Vergleichstabelle zeigte
        # das als groessten Posten im Hardcore (23-25 von 25 Titeln) — seit dem
        # Nachzug vom 01.12.2026 gleicht eine kurze, feste Slang-Liste diese
        # Schreibungen an (tests/test_audit_kern4_schreibweisen.py). Jedes
        # andere abweichende Wort bleibt ein anderer Titel.
        for a, b in (("Can You Feel It", "Can U Feel It"), ("Raise Your Fist", "Raise Ur Fist"),
                     ("Unleash The Beast", "Unleash Tha Beast")):
            with self.subTest(a=a, b=b):
                self.assertGreater(_ratio(a, b), 0.0)
        for a, b in (("Can You Feel It", "Can We Feel It"), ("Raise Your Fist", "Raise My Fist")):
            with self.subTest(a=a, b=b):
                self.assertEqual(_ratio(a, b), 0.0)

    def test_shops_ende_zu_ende(self):
        url, _checked, _err, _logs = _quiet(lambda: _soundcloud(
            f"{A} - Never Let Me Go Tonight Again", sc_artist=A, artist=A, title="Never Let Me Go Tonight"))
        self.assertIsNone(url)
        self.assertIsNone(_quiet(lambda: _blackreaper(A, "Into The Night", f"{A} - Into The Light")[1]))
        self.assertIsNone(_quiet(lambda: _hardtunes(A, "Children Of The Night",
                                                    f"{A} - Children Of The Light")[1]))


class TestC3GleicheTitelBleibenGleich(unittest.TestCase):
    """kern3 C3, Waechter: uebliche Schreibweisen desselben Titels gelten als
    derselbe Titel (Zahl > 0). Seit dem Audit vom 04.12.2026 (sechste Welle,
    Paket kz) ergeben sie 100 — nie weniger als token_sort_ratio —, ausser wo
    die Gleichsetzung oft zwei verschiedene Woerter trifft (ROH, bisherige
    Zahl)."""

    GLEICH = (
        ("Don't Stop", "Dont Stop"), ("It's My Life", "Its My Life"), ("I'm Alive", "Im Alive"),
        ("Rollin' Out", "Rollin Out"), ("Rollin' Out", "Rolling Out"), ("Goin' Down", "Going Down"),
        ("Til I Collapse", "Till I Collapse"), ("Lovin' You", "Loving You"),
        ("Re-Style Your Mind", "Restyle Your Mind"), ("Hard Style Is My Style", "Hardstyle Is My Style"),
        ("Q-Dance Anthem", "Q Dance Anthem"), ("Bass Drum Fuckers", "Bassdrum Fuckers"),
        ("Café Del Mar", "Cafe Del Mar"), ("Über Alles", "Ueber Alles"),
        ("Schöne Grüße", "Schoene Gruesse"), ("Mädchen", "Maedchen"),
        ("Fire Part 2", "Fire Pt. 2"), ("Fire Part 2", "Fire Pt 2"),
        ("Raise & Revolt", "Raise And Revolt"), ("Kick & Bass", "Kick + Bass"),
        ("Rock 'n' Roll", "Rock And Roll"), ("Gabber Vs Hardstyle", "Gabber Versus Hardstyle"),
        ("Mr. Brightside", "Mr Brightside"), ("S.O.S.", "SOS"),
        ("The Prophecy", "Prophecy"), ("Sound Of The Underground", "Sound Of Underground"),
        ("Hypnotized", "Hypnotised"), ("Colour Of The Night", "Color Of The Night"),
        ("Saviour", "Savior"), ("Organized Chaos", "Organised Chaos"),
        ("Fire Rages On", "Rages On Fire"), ("RAISE YOUR FIST", "raise your fist"),
    )

    # Verbinder nur auf einer Seite ('&' gegen 'and'): seit dem Audit vom
    # 04.12.2026 (KT-05) zaehlt zusaetzlich die Zahl der Form ohne Verbinder
    # auf beiden Seiten — nie niedriger als token_sort_ratio ('jazz bass'
    # gegen 'jazz and bass' lag mit 81,8 unter der SoundCloud-Schwelle 85).
    VERBINDER = {("Raise & Revolt", "Raise And Revolt"), ("Rock 'n' Roll", "Rock And Roll")}

    # Zusammengesetzt aus einem Teil unter 4 Buchstaben ('it s' -> 'its', 'i
    # m' -> 'im', 're style' -> 'restyle'): die Verbindung ist oft ein
    # anderes Wort ('The Rapist' / 'Therapist', "She'll" / 'Shell'), darum
    # bleibt dort die bisherige Zahl (Paket kz, 04.12.2026,
    # utils._keeps_raw_ratio).
    ROH = {("It's My Life", "Its My Life"), ("I'm Alive", "Im Alive"),
           ("Re-Style Your Mind", "Restyle Your Mind"),
           # Neunte Welle (Paket w9, Teil 2): '-in' / '-ing' und ein 'e' hinter
           # a/o/u machen ebenso oft ein anderes Wort ('Thin' / 'Thing',
           # 'Venues' / 'Venus'); vorher hier 100.
           ("Rollin' Out", "Rolling Out"), ("Goin' Down", "Going Down"), ("Lovin' You", "Loving You"),
           ("Über Alles", "Ueber Alles"), ("Schöne Grüße", "Schoene Gruesse"), ("Mädchen", "Maedchen")}

    def test_gleiche_zahl_wie_bisher(self):
        """Angepasst im Audit 04.12.2026, sechste Welle (Paket kz).
        Anlass: "Don't Stop" / 'Dont Stop' (84,2), 'The Prophecy' / 'Prophecy'
        (80), 'Hard Style' / 'Hardstyle' und die anderen Paare hier sind laut
        Wortpruefung und Anleitung derselbe Titel, scheiterten mit der rohen
        Zahl aber an den Shop-Schwellen 85/92. Ursache: dieser Waechter hielt
        die rohe token_sort_ratio fest. Absicht: wie bei den Verbindern
        (KT-05) zaehlt die Form, in der beide Seiten dieselben Woerter gleich
        geschrieben tragen — nie niedriger als token_sort_ratio, hier 100.
        Ausnahme ROH: dort bleibt exakt die bisherige Zahl.
        Was die Zahl weiter schuetzt (Zahlen, Fassungs-Anhang), pruefen die
        beiden Tests darunter unveraendert."""
        for a, b in self.GLEICH:
            with self.subTest(a=a, b=b):
                sa, sb = _basis(a), _basis(b)
                self.assertGreater(base_title_ratio(sa, sb), 0)
                self.assertGreaterEqual(base_title_ratio(sa, sb), fuzz.token_sort_ratio(sa, sb))
                if (a, b) in self.ROH:
                    self.assertEqual(base_title_ratio(sa, sb), fuzz.token_sort_ratio(sa, sb))
                else:
                    self.assertEqual(base_title_ratio(sa, sb), 100)

    def test_zahlen_bleiben_bei_numeric_tokens_match(self):
        # Woerter mit Ziffer zaehlen im Wortvergleich nicht, die Zahl ist
        # unveraendert die von token_sort_ratio (also nie lockerer).
        for a, b in (("Mindcontroller 2k26", "Mindcontroller 2k20"), ("Insomnia", "Insomnia 2.0")):
            with self.subTest(a=a, b=b):
                sa, sb = _basis(a), _basis(b)
                self.assertEqual(base_title_ratio(sa, sb), fuzz.token_sort_ratio(sa, sb))
        self.assertEqual(base_title_ratio("", "fire"), 0)

    def test_fassungs_anhang_am_ende_einer_seite(self):
        # Ausnahme fuer Bandcamp (Basis mit gegen ohne Mix-Angabe): Fassungs-
        # Zusatz, Stil-Name oder '<Name> Mix' am Ende einer Seite.
        for a, b in (("into the night live", "into the night"),
                     ("last night on earth pro mix", "last night on earth"),
                     ("children of the night hardstyle", "children of the night")):
            with self.subTest(a=a, b=b):
                self.assertEqual(base_title_ratio(a, b), fuzz.token_sort_ratio(a, b))
                self.assertEqual(base_title_ratio(b, a), fuzz.token_sort_ratio(a, b))
        # Nicht vorn, nicht mit einem gewoehnlichen Wort dazu.
        for a, b in (("live into the night", "into the night"),
                     ("never let me go tonight again live", "never let me go tonight"),
                     ("into the night live", "into the light")):
            with self.subTest(a=a, b=b):
                self.assertEqual(base_title_ratio(a, b), 0.0)


if __name__ == "__main__":
    unittest.main()
