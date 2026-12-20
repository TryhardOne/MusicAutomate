"""Anleitung (README.md): Saetze, die nicht Wort fuer Wort stimmten (Audit
04.12.2026, neunte Welle, Paket w9, Teil 5).

Anlass: die README wurde gegen den Code gelesen:
(A2) 'The Spotify search compares titles more strictly than the shops'
stimmte nicht fuer Bandcamp (gleiche Wortfolge) und Hypeddit (genauer Titel);
(A3) die Liste 'Still the same title: ...' und der Satz 'All shops share one
set of rules' galten auch fuer Hypeddit, das den genauen Titel vergleicht
('Night and Day' ist dort nicht 'Night & Day'); (A4) die zitierte Logzeile
'... checked as a possible EP' steht in keinem englischen Text am Stueck;
(5.4) 'The search results are checked in the shop's own ranking' - moegliche
EPs prueft Blackreaper bewusst NACH den Titeltreffern; dazu die Markierung
'(audit 04.12.2026)' in zwei Ueberschriften und der fehlende Halbsatz, dass
der Spotify-Schritt einen zusaetzlichen Artist am Kandidaten zulaesst.
Ursache: Saetze aus den Wellen 1 bis 8, die mehr oder anderes versprachen als
der Code.
Absicht: jeder geaenderte Satz steht so in der README, und jedes Beispiel
darin wird hier ueber die echte Funktion ausgefuehrt (Waechter). Der Code
bleibt (ausser den Teilen 1 bis 4 dieses Pakets, die eigene Tests haben).
"""
import ast
import pathlib
import re
import unittest

from musicautomate.shops.bandcamp import BandcampSearch
from musicautomate.shops.blackreaper import BlackreaperSearch, _rank_key
from musicautomate.shops.hypeddit import _gate_match_pass
from musicautomate.shops.spotify_search import SpotifySearch
from musicautomate.shops.utils import base_title_ratio, clean_base_title, normalize
from tests.test_audit_w6_kern_zahl import _br_findet, _gd_findet, _ht_findet, _sc_findet
from tests.test_audit_w7_artikel_am_ende import _bc_findet, _bp_findet

ROOT = pathlib.Path(__file__).resolve().parents[1]
README = ROOT / "README.md"


def _readme():
    return README.read_text(encoding="utf-8")


def _zeile(anfang):
    return next(z for z in _readme().splitlines() if z.lstrip().startswith(anfang))


def _en_eintraege():
    """core/i18n._EN als Woerterbuch Schluessel -> englischer Text (ast)."""
    tree = ast.parse((ROOT / "musicautomate" / "core" / "i18n.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "_EN":
            return {k.value: v.value for k, v in zip(node.value.keys, node.value.values)
                    if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)}
    raise AssertionError("_EN fehlt")


def _n(t):
    return normalize(clean_base_title(t))


def _hy(sp, gate):
    return _gate_match_pass("Artist", gate, "Artist", sp, ["Artist"])


class TestSpotifySchrittVergleich(unittest.TestCase):
    """Teil 5.1 (A2): strenger als SoundCloud und Beatport, und als Hardtunes
    und Blackreaper bis auf ein einzelnes '&', vor oder hinter dem kein Wort
    ohne Ziffer steht (Nachtrag w9: 'Vitamin & 2' / 'Vitamin 2' und
    '& Then' / 'Then' nimmt die Spotify-Suche an, Hardtunes und Blackreaper
    nicht - der Satz versprach 'strenger als Hardtunes, Blackreaper'
    ohne Ausnahme); Bandcamp und Hypeddit mit eigenen Regeln. Vierte
    Nachtrag 05.12.2026: 'neben einem Wort mit Ziffer' war zu
    weit - steht auf beiden Seiten ein Wort ohne Ziffer ('Me & 2 Friends'),
    lassen auch Hardtunes und Blackreaper das '&' fallen."""

    SATZ = ("The Spotify search compares titles more strictly than SoundCloud and Beatport, and than Hardtunes "
            "and Blackreaper except for a lone `&` that has no word without a digit before it or none after it, "
            "which it "
            "drops while those two reject it (*& Then* = *Then*, *Vitamin & 2* = *Vitamin 2*; with such a word "
            "on both sides they drop it too: *Me & 2 Friends* = *Me 2 Friends*); Bandcamp and "
            "Hypeddit follow their own rules described above (Bandcamp needs the same word order, Hypeddit the "
            "exact title). In the Spotify search the words must be the same, in any order")

    def test_satz(self):
        text = _readme()
        self.assertIn(self.SATZ, text)
        self.assertNotIn("more strictly than the shops", text)
        self.assertNotIn("more strictly than SoundCloud, Hardtunes, Blackreaper and Beatport", text)

    def test_die_genannten_shops_sind_lockerer(self):
        """Was die Spotify-Suche ablehnt, nehmen die vier genannten Shops an."""
        sp = SpotifySearch(None)
        for a, b in (("Hard Style", "Hardstyle"), ("The Prophecy", "Prophecy"), ("Trip Pt. 2", "Trip Part 2")):
            with self.subTest(a=a, b=b):
                self.assertFalse(sp._title_ok(a, b))
                for findet in (_sc_findet, _ht_findet, _br_findet, _bp_findet):
                    self.assertTrue(findet(a, b), findet.__name__)

    def test_einzelnes_und_zeichen_nur_hardtunes_und_blackreaper_strenger(self):
        """Die Ausnahme im Satz (W9A-1): die Spotify-Suche, SoundCloud und
        Beatport lassen das '&' fallen, Hardtunes und Blackreaper nicht."""
        sp = SpotifySearch(None)
        for a, b in (("& Then", "Then"), ("Vitamin & 2", "Vitamin 2"), ("Then &", "Then"),
                     ("Love & 4ever", "Love 4ever"), ("Me & U2", "Me U2")):
            with self.subTest(a=a, b=b):
                self.assertTrue(sp._title_ok(a, b))
                self.assertTrue(sp._title_ok(b, a))
                for findet in (_sc_findet, _bp_findet):
                    self.assertTrue(findet(a, b), findet.__name__)
                for findet in (_ht_findet, _br_findet):
                    self.assertFalse(findet(a, b), findet.__name__)
        # NP4-A1: ein Wort ohne Ziffer auf BEIDEN Seiten - dann lassen es alle fallen
        for a, b in (("Me & 2 Friends", "Me 2 Friends"), ("Me & U2 Friends", "Me U2 Friends")):
            with self.subTest(a=a, b=b):
                self.assertTrue(sp._title_ok(a, b))
                for findet in (_sc_findet, _bp_findet, _ht_findet, _br_findet):
                    self.assertTrue(findet(a, b), findet.__name__)

    def test_bandcamp_gleiche_wortfolge_hypeddit_genauer_titel(self):
        sp = SpotifySearch(None)
        self.assertTrue(sp._title_ok("Day & Night", "Night & Day"))
        self.assertEqual(BandcampSearch._title_problem(_n("Day & Night"), "Night & Day (Extended Mix)")[0], "anders")
        self.assertIsNone(_hy("Day & Night", "Night & Day"))
        self.assertTrue(sp._title_ok("Night & Day", "Night and Day"))
        self.assertIsNone(_hy("Night & Day", "Night and Day"))


class TestHypedditInDerTitelRegel(unittest.TestCase):
    """Teil 5.2 (A3): die Liste 'Still the same title' nennt Hypeddit als
    Ausnahme, mit dem, was 'genau' dort heisst (gemessen ueber
    hypeddit._gate_match_pass)."""

    def test_saetze(self):
        text = _readme()
        self.assertIn("All shops share one set of rules (reworked 12/2026 after an audit of the shop logic), "
                      "except where a point below names a shop's own rule — Hypeddit, for one, compares the "
                      "exact title:", text)
        self.assertIn("Still the same title (in every shop except Hypeddit, which needs the exact title: the "
                      "same words in the same order, where only case, accents, a plain *Original Mix*, a "
                      "free-download tag (*Free Download*, *Free DL*, *No Copyright*) and a guest credit whose "
                      "every name is proven (on the gate by the track's artists, in the Spotify title by the gate's "
                      "artist) do not count and a punctuation mark counts as a space — *Mr. Brightside* = "
                      "*Mr Brightside*, but *S.O.S* is not *SOS*, *Don't* not "
                      "*Dont*, *Night Day* not *Day Night*; for the Spotify search see **Spotify step**, and "
                      "Bandcamp is stricter about word order, joined words, slang spellings and spelling variants, "
                      "see below):", text)
        # Der Halbsatz zu Bandcamp kam mit dem Nachtrag
        # (05.12.2026): die Liste nannte nur Hypeddit als Ausnahme, die strengere
        # Bandcamp-Regel stand erst einige Saetze weiter unten.
        self.assertIn("in every shop except Hypeddit and in the Spotify search; at Hypeddit only `&` and no connector are the "
                      "same, *Night and Day* is another title there;", text)

    def test_hypeddit_urteile(self):
        for sp, gate, soll in (("Night and Day", "Night & Day", None), ("Night & Day", "Night and Day", None),
                               ("Night Day", "Night & Day", 1), ("Night & Day", "Night Day", 1),
                               ("Day Night", "Night Day", None), ("Hard Style", "Hardstyle", None),
                               ("Mr. Brightside", "Mr Brightside", 1), ("S.O.S", "SOS", None),
                               ("Don't Stop", "Dont Stop", None), ("KICK BACK", "kick back", 1),
                               ("Café", "Cafe", 1), ("Recalibrate - Original Mix", "Recalibrate", 1),
                               ("Recalibrate", "Recalibrate (Original Mix)", 1),
                               ("Recalibrate", "Recalibrate (Extended Mix)", None),
                               ("Trip Pt. 2", "Trip Part 2", None), ("The Night", "Night", None)):
            with self.subTest(sp=sp, gate=gate):
                self.assertEqual(_hy(sp, gate), soll)

    def test_gast_eines_track_artists_zaehlt_nicht(self):
        self.assertEqual(_gate_match_pass("Artist", "Kick Back (feat. Guest)", "Artist", "Kick Back",
                                          ["Artist", "Guest"]), 1)
        self.assertIsNone(_gate_match_pass("Artist", "Kick Back (feat. Other)", "Artist", "Kick Back",
                                           ["Artist", "Guest"]))

    def test_gast_nur_belegt_und_jeder_name(self):
        """Nachtrag w9: ein Gast im SPOTIFY-Titel zaehlt mit,
        wenn der Gate-Artist ihn nicht nennt, auch wenn er ein Track-Artist
        ist; ein Gast-Credit mit einem weiteren, unbelegten Namen zaehlt mit.
        Der Satz sagte 'a guest credit naming one of the track's artists'."""
        g = _gate_match_pass
        self.assertIsNone(g("Artist", "Kick Back", "Artist", "Kick Back (feat. Guest)", ["Artist", "Guest"]))
        self.assertEqual(g("Artist & Guest", "Kick Back", "Artist", "Kick Back (feat. Guest)",
                           ["Artist", "Guest"]), 1)
        self.assertIsNone(g("Artist & Guest", "Kick Back", "Artist", "Kick Back (feat. Guest & Other)",
                            ["Artist", "Guest"]))
        self.assertIsNone(g("Artist", "Kick Back (feat. Guest & Other)", "Artist", "Kick Back",
                            ["Artist", "Guest"]))

    def test_free_download_zusatz_zaehlt_nicht(self):
        """Nachtrag w9: Hypeddit streicht einen
        Free-Download-Zusatz (hypeddit._FREE_DOWNLOAD_PATTERN, seit basis);
        der Satz mit 'only' nannte ihn nicht. Andere Zusaetze zaehlen mit."""
        for gate, soll in (("Kick Back (Free Download)", 1), ("Kick Back [FREE DL]", 1),
                           ("Kick Back - Free Download", 1), ("Kick Back (No Copyright)", 1),
                           ("Kick Back (Free)", None), ("Kick Back [Out Now]", None), ("Kick Back (HQ)", None)):
            with self.subTest(gate=gate):
                self.assertEqual(_hy("Kick Back", gate), soll)
        self.assertEqual(_hy("Kick Back (Free Download)", "Kick Back"), 1)


class TestBlackreaperLogzeilen(unittest.TestCase):
    """Teil 5.3 (A4): jedes zitierte Stueck steht woertlich in EINEM englischen
    Text, in dieser Reihenfolge."""

    def test_zitate(self):
        zeile = _zeile("- **Blackreaper: EP tracks")
        m = re.search(r"\(log: \*(.+?)\*, above the limit \*(.+?)\*\)", zeile)
        self.assertIsNotNone(m, "Logzitat fehlt")
        self.assertEqual(m.group(1), "checked … as a possible EP")
        self.assertEqual(m.group(2), "… possible EPs above the limit (…) not checked")
        # Nachtrag w9: nur gegen den Text, den blackreaper.py
        # wirklich an t() uebergibt - nicht gegen irgendeinen _EN-Text (der
        # verwaiste Eintrag '... des Artists ohne den Titel ...' erfuellte
        # die Stuecke auch, wenn sich der benutzte Text aenderte).
        quelle = (ROOT / "musicautomate" / "shops" / "blackreaper.py").read_text(encoding="utf-8")
        schluessel = re.findall(r't\("(Blackreaper: [^"]*mögliche EPs? [^"]*)"\)', quelle)
        geprueft = [k for k in schluessel if "Obergrenze" not in k]
        obergrenze = [k for k in schluessel if "Obergrenze" in k]
        self.assertEqual((len(geprueft), len(obergrenze)), (1, 1), schluessel)
        en = _en_eintraege()
        for zitat, key in zip(m.groups(), (geprueft[0], obergrenze[0])):
            stuecke = [s.strip() for s in zitat.split("…") if s.strip()]
            with self.subTest(zitat=zitat):
                self.assertIn(key, en)
                self.assertTrue(self._in_folge(stuecke, en[key]), (stuecke, en[key]))
        self.assertNotIn("checked as a possible EP", _readme())

    @staticmethod
    def _in_folge(stuecke, text):
        pos = 0
        for s in stuecke:
            pos = text.find(s, pos)
            if pos < 0:
                return False
            pos += len(s)
        return True


class TestBlackreaperReihenfolge(unittest.TestCase):
    """Teil 5.4: Titeltreffer in der Rangfolge des Shops, moegliche EPs
    danach (blackreaper._candidates, Docstring). Der Code bleibt."""

    def test_satz(self):
        zeile = _zeile("- **Blackreaper only opens products")
        self.assertIn("Search results with a title word in their link are checked in the shop's own ranking "
                      "(best match first) instead of a random order; possible EPs (see below) are checked after "
                      "them.", zeile)
        self.assertNotIn("The search results are checked in the shop's own ranking", zeile)

    def test_ep_auf_platz_eins_kommt_nach_den_titeltreffern(self):
        base = "https://blackreaper.nl/products/"
        links = [base + "deadly-guns-left-for-dead?_pos=5&_sid=a&_ss=r",
                 base + "deadly-guns-hardcore-nation?_pos=1&_sid=a&_ss=r&variant=9",
                 base + "deadly-guns-left-for-dead-remixes?_pos=3&_sid=a&_ss=r"]
        ranked = sorted(links, key=_rank_key)
        self.assertIn("variant=9", ranked[0])
        lines = []
        br = BlackreaperSearch(log=lines.append)
        out = br._candidates(ranked, "Left For Dead", ["Deadly Guns"])
        self.assertEqual(out, [base + "deadly-guns-left-for-dead-remixes?_pos=3&_sid=a&_ss=r",
                               base + "deadly-guns-left-for-dead?_pos=5&_sid=a&_ss=r",
                               base + "deadly-guns-hardcore-nation?_pos=1&_sid=a&_ss=r&variant=9"], lines)


class TestKeineAuditMarkierungInDerReadme(unittest.TestCase):
    """Teil 5.5: keine Audit-Markierung in der README;
    der Halbsatz aus dem veroeffentlichten Stand darf bleiben. Der Abschnitt
    'Auto-Cue: set it up on your computer' nennt den 04.12.2026 als Tag
    seiner Messungen und als Stand der torch-Tabelle - dort ist der Tag
    Inhalt, keine Markierung; ueberall sonst bleibt er verboten."""

    def test_keine_markierung(self):
        text = _readme()
        anfang = text.index("### Auto-Cue: set it up on your computer")
        ende = text.index("### Tests", anfang)
        for marke in ("audit 0", "05.12.2026", "2026-12-04", "2026-12-05", "4.12.2026 ", "5.12.2026"):
            with self.subTest(marke=marke):
                self.assertNotIn(marke, text.replace("04.12.2026", ""))
        self.assertNotIn("04.12.2026", text[:anfang] + text[ende:])
        # im Abschnitt zur Einrichtung nur als Messtag bzw. Stand der Tabelle
        for stelle in text[anfang:ende].split("04.12.2026")[:-1]:
            self.assertRegex(stelle[-40:], r"(?<![\w-])(on|as of) $")
        self.assertIn("**The web search behind Hypeddit and Bandcamp asks again**:", text)
        self.assertIn("**Blackreaper: EP tracks, short Original Mix, remixer in brackets, fewer page loads**:", text)
        self.assertIn("(reworked 12/2026 after an audit of the shop logic)", text)


class _Sp:
    def __init__(self, artists):
        self.artists = artists

    def search(self, q, type, limit):
        return {"tracks": {"items": [{"id": "x1", "name": "Faith (Extended Mix)", "duration_ms": 300000,
                                      "artists": [{"name": a} for a in self.artists]}]}}


def _spotify_findet(src, cand):
    s = SpotifySearch(_Sp(cand), log=lambda *_: None)
    return s.find_upgrade(src[0], "Faith", 200, all_artists=list(src)) is not None


class TestSpotifySchrittZusaetzlicherArtist(unittest.TestCase):
    """Teil 5.6 (Hinweis): der Spotify-Schritt laesst einen zusaetzlichen
    Artist am Kandidaten zu (utils.artists_corroborate), anders als die Shops;
    gemessen ueber das echte find_upgrade mit Attrappe der Suche."""

    def test_satz(self):
        zeile = _zeile("- **Spotify step**")
        self.assertIn("Every artist of the Spotify track must be credited on the candidate, and an additional "
                      "artist there is allowed (*Faith* by *Mike* finds *Faith (Extended Mix)* by *Mike* & *Tom*, "
                      "but not the one by *Tom* alone, and *Faith* by *Mike* & *Tom* does not find the one by "
                      "*Mike* alone).", zeile)

    def test_beispiele(self):
        self.assertTrue(_spotify_findet(["Mike"], ["Mike", "Tom"]))
        self.assertFalse(_spotify_findet(["Mike"], ["Tom"]))
        self.assertFalse(_spotify_findet(["Mike", "Tom"], ["Mike"]))


class TestFolgesaetzeSchreibvarianten(unittest.TestCase):
    """Teil 5.7: nach Teil 2 entscheidet auch bei '-in'/'-ing' und beim 'e'
    hinter a/o/u die Aehnlichkeit gegen die Schwelle jedes Shops."""

    def test_saetze(self):
        zeile = _zeile("- **Titles are compared word by word**")
        self.assertIn("apostrophe forms (*Dont* / *Don't*, *Rollin'* / *Rolling*)", zeile)
        self.assertIn("spelling variants such as *Hypnotized* / *Hypnotised* or *Colour* / *Color* (not "
                      "*Morning* / *Mourning*)", zeile)

    def test_morning_ist_keine_schreibvariante(self):
        self.assertEqual(base_title_ratio(_n("Good Morning"), _n("Good Mourning")), 0)
        self.assertEqual(base_title_ratio(_n("Colour"), _n("Color")), 100)

    def test_nur_die_lockereren_shops(self):
        for a, b in (("Later", "Latter"), ("Lovin'", "Loving"), ("Venues", "Venus")):
            with self.subTest(a=a, b=b):
                self.assertFalse(_ht_findet(a, b))
                self.assertFalse(_br_findet(a, b))
                for findet in (_sc_findet, _bc_findet, _bp_findet, _gd_findet):
                    self.assertTrue(findet(a, b), findet.__name__)

    def test_jeder_shop(self):
        for a, b in (("Rollin'", "Rolling"), ("Desert Rose", "Dessert Rose")):
            for findet in (_sc_findet, _bc_findet, _ht_findet, _br_findet, _gd_findet, _bp_findet):
                with self.subTest(a=a, shop=findet.__name__):
                    self.assertTrue(findet(a, b))

    def test_ueber_alles_ausser_bandcamp(self):
        self.assertFalse(_bc_findet("Ueber Alles", "Uber Alles"))
        for findet in (_sc_findet, _ht_findet, _br_findet, _gd_findet, _bp_findet):
            with self.subTest(shop=findet.__name__):
                self.assertTrue(findet("Ueber Alles", "Uber Alles"))

    def test_thin_thing_ist_kein_gleiches_wort_mehr_mit_100(self):
        self.assertLess(base_title_ratio(_n("Thin"), _n("Thing")), 90)


if __name__ == "__main__":
    unittest.main()
