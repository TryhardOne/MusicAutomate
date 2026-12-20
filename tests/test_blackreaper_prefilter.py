"""Blackreaper: Suchtreffer vor dem Abruf am Produkt-Link aussortieren.

Anlass (Lauf-Log 30.11.2026, Track "sin:port - Recalibrate - Original Mix"):

    BLACKREAPER SEARCH: https://blackreaper.nl/search?q=sin%3Aport%20recalibrate
    BLACKREAPER FOUND LINKS: 24
       https://blackreaper.nl/products/hyper-pants?_pos=4&_sid=eb0627384&_ss=r
       https://blackreaper.nl/products/atonement-bomber?_pos=1&_sid=eb0627384&_ss=r
       ... (Hosen, Shirts, Caps, fremde Tracks)
    Prüfe Blackreaper: .../products/hyper-pants?...
    Blackreaper Error: 429 Client Error: Too Many Requests ...     (22 von 24)
    Suche unvollständig (Shop-Fehler oder deaktivierte Quelle) — Track NICHT in Skip-Liste

Ursache: shops/blackreaper.py find_upgrade rief JEDE
/products/-URL der Suchseite ab — 24 Seiten in 8 Sekunden, ohne Vorfilter und
ohne nach dem ersten 429 aufzuhoeren. Jedes 429 setzt (zu Recht) errored; der
Track kam deshalb nie in die Skip-Liste und loeste bei jedem Lauf dieselbe
Flut wieder aus.

Fix: ein Suchtreffer wird nur abgerufen, wenn ein aussagekraeftiges Wort des
Spotify-Titels im Produkt-Link (Handle) steht. Im Zweifel wird abgerufen
(Handle ohne Buchstaben, Titel mit Nicht-ASCII-Zeichen, Titel ohne
aussagekraeftiges Wort): der Vorfilter sortiert nur aus, was sicher nicht
passt — ein zu Unrecht aussortierter Treffer setzt kein errored, der Track
kaeme still und dauerhaft in die Skip-Liste. Dasselbe Produkt wird nur einmal
abgerufen, und nach dem ersten HTTP 429 ist fuer diesen Track Schluss
(errored bleibt gesetzt).

Review 30.11.2026: die erste Fassung verlangte den zusammengezogenen
Basis-Titel als Teilstring des Handles. clean_base_title schneidet aber
Mix-Woerter auch mitten aus Woertern ("Meditation" -> "m ation"), und der
alte Vergleich am Produkt-Titel war unscharf (>= 80): "&"/"and",
"Pt."/"Part", Artikel und Tippfehler fielen am Vorfilter still durch.
"""

import unittest
from unittest import mock

import requests

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch

BASE = "https://blackreaper.nl/products/"
# Echte Links aus dem Log vom 30.11.2026.
MERCH = [
    BASE + "hyper-pants?_pos=4&_sid=eb0627384&_ss=r",
    BASE + "lekkerfaces-013-event-shirt-copy?_pos=2&_sid=eb0627384&_ss=r",
    BASE + "yoshiko-disturbia?_pos=13&_sid=eb0627384&_ss=r",
    BASE + "atonement-bomber?_pos=1&_sid=eb0627384&_ss=r",
    BASE + "namara-back-2-u?_pos=19&_sid=eb0627384&_ss=r",
    BASE + "deadly-guns-shield-cap?_pos=24&_sid=eb0627384&_ss=r",
]


def _http_response(status):
    fake = mock.Mock(status_code=status, text="")
    fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    return fake


def _ok_page(h1):
    fake = mock.Mock(status_code=200, text=f"<html><body><h1>{h1}</h1></body></html>")
    fake.raise_for_status = mock.Mock()
    return fake


def _find(links, artist="sin:port", title="Recalibrate - Original Mix", all_artists=None, log=None, **get_mock):
    br = BlackreaperSearch(log=log)
    with mock.patch.object(br, "_search", return_value=links), \
         mock.patch.object(br_mod.requests, "get", **get_mock) as get, \
         mock.patch.object(br_mod.traceback, "print_exc"):
        result = br.find_upgrade(artist, title, 335, all_artists=all_artists)
    return br, result, get


class TestVorfilterAmProduktLink(unittest.TestCase):
    def test_fremde_produkte_werden_nicht_abgerufen(self):
        """Der Fall aus dem Log: kein einziger Abruf, kein Fehler — die Suche
        ist vollstaendig, der Track darf in die Skip-Liste."""
        lines = []
        br, result, get = _find(MERCH, log=lines.append, return_value=_http_response(429))
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 0, "keine Produktseite abgerufen")
        self.assertFalse(br.errored, "ohne Abruf kein Fehler")
        self.assertIn("Blackreaper: 6 Suchtreffer ohne den Titel im Link übersprungen", lines)
        self.assertFalse(any("Prüfe Blackreaper" in line for line in lines), lines)

    def test_link_mit_titel_wird_abgerufen_und_gefunden(self):
        hit = BASE + "sin-port-gizmo-mac-recalibrate-extended-mix?_pos=1&_sid=x&_ss=r"
        # Spotify-Titel ohne "Original Mix": frueher galt 'Original Mix' als
        # "bereits Extended"; seit dem Audit vom 30.11.2026 wird
        # auch der gefunden (test_audit_hardtunes_blackreaper_titel).
        br, result, get = _find(
            MERCH + [hit], title="Recalibrate", all_artists=["sin:port", "Gizmo & Mac"],
            return_value=_ok_page("sin:port, Gizmo & Mac - Recalibrate (Extended Mix)"))
        self.assertEqual(result, hit)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.args[0], hit)
        self.assertFalse(br.errored)

    def test_titel_im_link_ohne_trenner_und_mit_zahlen(self):
        for title, handle in (
            ("Back 2 U", "namara-back-2-u"),
            ("Don't Stop", "artist-dont-stop-extended"),
            ("Don't Stop", "artist-don-t-stop"),
            ("Disturbia - Original Mix", "yoshiko-disturbia"),
            ("I Could Be Yoshi", "yoshiko-i-could-be-yoshi"),
        ):
            with self.subTest(title=title, handle=handle):
                _br, _result, get = _find([BASE + handle], artist="Artist", title=title,
                                          return_value=_ok_page("Fremd - Anderes"))
                self.assertEqual(get.call_count, 1)

    def test_prozent_kodierter_link(self):
        _br, _result, get = _find([BASE + "artist-re%63alibrate"], return_value=_ok_page("Fremd - Anderes"))
        self.assertEqual(get.call_count, 1)

    def test_im_zweifel_wird_abgerufen(self):
        """Der Vorfilter sortiert nur aus, was sicher nicht passt."""
        cases = (
            ("Recalibrate - Original Mix", BASE + "123", "Handle ohne Buchstaben"),
            ("Für Immer", BASE + "hyper-pants", "Titel mit Umlaut: Schreibweise im Link unbekannt"),
            ("Кино", BASE + "hyper-pants", "Titel ohne lateinische Buchstaben"),
            ("...", BASE + "hyper-pants", "leerer Basis-Titel"),
        )
        for title, link, why in cases:
            with self.subTest(why=why):
                _br, _result, get = _find([link], artist="Artist", title=title,
                                          return_value=_ok_page("Fremd - Anderes"))
                self.assertEqual(get.call_count, 1, why)

    def test_dasselbe_produkt_wird_nur_einmal_abgerufen(self):
        links = [BASE + "artist-recalibrate?_pos=1&_sid=a&_ss=r",
                 BASE + "artist-recalibrate?_pos=1&_sid=b&_ss=r",
                 BASE + "artist-recalibrate"]
        _br, _result, get = _find(links, return_value=_ok_page("Fremd - Anderes"))
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.args[0], links[0])


class TestNachDemErsten429IstSchluss(unittest.TestCase):
    LINKS = [BASE + "artist-recalibrate", BASE + "other-recalibrate-remix", BASE + "third-recalibrate"]

    def test_429_bricht_ab_und_bleibt_ein_fehler(self):
        lines = []
        br, result, get = _find(self.LINKS, log=lines.append, return_value=_http_response(429))
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1, "nach dem ersten 429 kein weiterer Abruf")
        self.assertTrue(br.errored, "429 = Suche unvollstaendig (Skip-Listen-Schutz)")
        self.assertIn("Blackreaper: zu viele Anfragen (HTTP 429) – nicht mehr geprüfte Kandidaten: 2", lines)

    def test_andere_fehler_brechen_nicht_ab(self):
        """503/Verbindungsfehler: wie bisher errored und weiter mit dem
        naechsten Link (ein flakiger Kandidat bricht die anderen nicht ab)."""
        hit = _ok_page("sin:port - Recalibrate (Extended Mix)")
        br, result, get = _find(self.LINKS, title="Recalibrate", side_effect=[_http_response(503), hit])
        self.assertEqual(result, self.LINKS[1])
        self.assertEqual(get.call_count, 2)
        self.assertTrue(br.errored)

    def test_404_zaehlt_weiter_nicht_als_fehler(self):
        br, result, get = _find(self.LINKS, return_value=_http_response(404))
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 3)
        self.assertFalse(br.errored)


class TestVorfilterIstGrosszuegig(unittest.TestCase):
    """Review 30.11.2026: alles, was der Vergleich
    am Produkt-Titel bisher als Treffer gewertet haette, muss den Vorfilter
    passieren."""

    def _fetched(self, title, handle, artist="Artist", all_artists=None):
        _br, _result, get = _find([BASE + handle], artist=artist, title=title, all_artists=all_artists,
                                  return_value=_ok_page("Fremd - Anderes"))
        return get.call_count == 1

    def test_titel_mit_mix_wort_mitten_im_wort(self):
        """clean_base_title macht aus "Meditation" 'm ation' (schneidet
        "edit"), aus "Executioner" 'exe ioner' ("cut")."""
        for title, handle in (
            ("Meditation", "artist-meditation-extended-mix"),
            ("Executioner - Extended Mix", "artist-executioner-extended-mix"),
            ("Expedition", "artist-expedition"),
            ("Persecution", "artist-persecution-original-mix"),
        ):
            with self.subTest(title=title):
                self.assertTrue(self._fetched(title, handle))

    def test_andere_schreibweise_im_shop(self):
        for title, handle in (
            ("Rise & Fall", "artist-rise-and-fall-extended-mix"),
            ("Darkness Pt. 2", "artist-darkness-part-2"),
            ("The Final Countdown", "artist-final-countdown"),
            ("Rhythm Of The Night", "artist-rythm-of-the-night"),
            ("Mr. Brightside", "artist-mister-brightside"),
            ("Hold On - Y Remix", "artist-hold-on-y-remix"),
        ):
            with self.subTest(title=title):
                self.assertTrue(self._fetched(title, handle))

    def test_akzente_im_link(self):
        self.assertTrue(self._fetched("Deja Vu", "a-d%C3%A9j%C3%A0-vu"))

    def test_titel_ohne_aussagekraeftiges_wort_filtert_nicht(self):
        for title in ("Go", "U", "1", "Original Mix", "The One"):
            with self.subTest(title=title):
                self.assertTrue(self._fetched(title, "hyper-pants"))

    def test_kopie_eines_produkts_desselben_artists(self):
        """Shopify behaelt den Handle, wenn ein Produkt dupliziert und
        umbenannt wird ("...-copy" — im Log: lekkerfaces-013-event-shirt-copy).
        Traegt der Handle den Artist, wird die Seite abgerufen."""
        self.assertTrue(self._fetched("Neuer Titel", "yoshiko-disturbia-copy", artist="Yoshiko"))
        self.assertTrue(self._fetched("Neuer Titel", "copy-of-yoshiko-disturbia", artist="Yoshiko"))
        self.assertFalse(self._fetched("Neuer Titel", "lekkerfaces-013-event-shirt-copy", artist="Yoshiko"))
        self.assertFalse(self._fetched("Neuer Titel", "yoshiko-disturbia", artist="Yoshiko"),
                         "ohne 'copy' entscheidet der Titel")

    def test_andere_schreibung_bei_ein_wort_titeln(self):
        """Audit 30.11.2026: bei Titeln mit nur EINEM
        aussagekraeftigen Wort fiel jede andere Schreibung im Shop still durch
        (Hypnotized/Hypnotised) — am Produkt-Titel haette der unscharfe
        Vergleich gepasst."""
        for title, handle in (
            ("Hypnotized", "artist-hypnotised-extended-mix"),
            ("Paralyzed", "artist-paralysed"),
            ("Traumatized", "artist-traumatised-original-mix"),
            ("Kaleidoscope", "artist-kaleidescope"),
            ("Colour", "artist-color-extended"),
            ("Rhythm", "artist-rythm"),
        ):
            with self.subTest(title=title):
                self.assertTrue(self._fetched(title, handle))

    def test_unscharf_holt_das_merch_nicht_zurueck(self):
        """Nachtrag zur Korrektur (30.11.2026): der erste unscharfe
        Vergleich (partial_ratio gegen den ganzen Link, ab 80) liess bei
        kurzen Titeln nahe "black"/"reaper" wieder das Merch des Shops durch —
        genau die Abruf-Flut, die der Vorfilter verhindern soll."""
        merch = ("black-reaper-comic-hoodie-black", "deadly-guns-hardcore-nation-hoodie-black",
                 "blackreaper-snapback-cap", "black-reaper-flag", "reaper-crew-shirt")
        for title in ("Bleak", "Block", "Blank", "Slack", "Cream", "Eager", "Rapier"):
            for handle in merch:
                with self.subTest(title=title, handle=handle):
                    self.assertFalse(self._fetched(title, handle))

    def test_unscharf_haengt_nicht_an_der_lage_im_link(self):
        """Nachtrag zur Korrektur (30.11.2026): partial_ratio
        bewertete ein Wort am Ende des Links hoeher als mitten darin —
        "artist-nitemare" kam durch, "artist-nitemare-extended-mix" nicht."""
        for title, word in (("Nightmare", "nitemare"), ("Hypnotized", "hypnotised"), ("Realize", "realise"),
                            ("Colour", "color")):
            with self.subTest(title=title):
                self.assertEqual(self._fetched(title, f"artist-{word}"),
                                 self._fetched(title, f"artist-{word}-extended-mix"))
        for title, word in (("Hypnotized", "hypnotised"), ("Realize", "realise"), ("Colour", "color")):
            with self.subTest(rescued=title):
                self.assertTrue(self._fetched(title, f"artist-{word}-original-mix"))

    def test_fremdes_bleibt_draussen(self):
        for handle in ("hyper-pants", "atonement-bomber", "deadly-guns-shield-cap", "namara-back-2-u",
                       "lekkerfaces-013-event-shirt-copy", "yoshiko-disturbia", "black-reaper-comic-hoodie-black",
                       "lekkerfaces-revealer-dmt", "insolent-album", "deadly-guns-hardcore-nation-hoodie-black"):
            with self.subTest(handle=handle):
                self.assertFalse(self._fetched("Recalibrate - Original Mix", handle, artist="sin:port"))


if __name__ == "__main__":
    unittest.main()
