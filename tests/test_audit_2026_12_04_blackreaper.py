"""Blackreaper: Fehler aus dem Audit vom 04.12.2026 (BR-01, BR-02, BR-03, QU-02).

Alle Faelle mit echten Seiten (tests/fixtures/blackreaper, abgerufen
01.12.2026), echten Handles aus den Echtlaeufen (01./02.12.2026) und den
echten Spotify-Namen und -Laengen.
Kein Netz: Suche und Abrufe sind Attrappen.
"""

import json
import os
import unittest
from unittest import mock

import requests

from musicautomate.shops import blackreaper as br_mod
from musicautomate.shops.blackreaper import BlackreaperSearch

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "blackreaper")
BASE = "https://blackreaper.nl/products/"


def _fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def _resp(text, status=200):
    fake = mock.Mock(status_code=status, text=text)
    if status >= 400:
        fake.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=fake)
    else:
        fake.raise_for_status = mock.Mock()
    return fake


def _page(h1, variants, handle="x"):
    """Produktseite wie die echten Fixtures: og:type, eingebettetes
    `var meta` mit den Varianten (public_title) und die h1."""
    meta = {"product": {"handle": handle, "variants": [
        {"id": i + 1, "public_title": name} for i, name in enumerate(variants)]}}
    return ("<!doctype html><html><head><title>" + h1 + " Download &ndash; Black Reaper</title>"
            '<meta property="og:type" content="product"><script>var meta = ' + json.dumps(meta)
            + ";</script></head><body><h1>" + h1 + "</h1></body></html>")


def _without_meta(html):
    start = html.index("<script>")
    end = html.index("</script>") + len("</script>")
    return html[:start] + html[end:]


def _made_for_war_variants():
    data = json.loads(_fixture("produkt_made_for_war.json"))
    return [v["title"] for v in data["variants"]]


STD_VARIANTS = ["WAV (Extended Version)", "WAV (Radio Edit)", "MP3 (Extended Version)", "MP3 (Radio Edit)"]


def _run(artist, title, length, links, pages, all_artists=None):
    """find_upgrade mit fester Trefferliste; pages: Antwort je Abruf (Rest:
    'Fremd - Anderes')."""
    lines = []
    br = BlackreaperSearch(log=lines.append)
    queue = list(pages)

    def get(url, **_kw):
        return queue.pop(0) if queue else _resp("<html><body><h1>Fremd - Anderes</h1></body></html>")

    with mock.patch.object(br, "_search", return_value=list(links)), \
         mock.patch.object(br_mod.requests, "get", side_effect=get) as getter, \
         mock.patch.object(br_mod.traceback, "print_exc"):
        result = br.find_upgrade(artist, title, length, all_artists=all_artists or [artist])
    return br, result, getter, lines


def _fetched_urls(getter):
    return [c.args[0] for c in getter.call_args_list]


# Echte Suchtreffer fuer "Deadly Guns left for dead" (aufgezeichnete
# Suchseite), Reihenfolge wie auf der Seite.
BG1_LINKS = [BASE + h for h in (
    "deadly-guns-lil-texas-the-unforgiven?_pos=19&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-x-major-conspiracy-feels-like-heaven?_pos=21&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-hardcore-nation-album?_pos=3&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-airbrush-hoodie-black?_pos=13&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-hardcore-nation-hoodie-black?_pos=4&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-dimitri-k-legacy?_pos=12&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-shield-cap?_pos=11&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-lekkerfaces-live-again?_pos=6&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-left-for-dead?_pos=1&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-dimitri-k-drunk-at-the-rave?_pos=10&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-toza-rebels-at-heart?_pos=14&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-the-afterparty?_pos=15&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-necklace?_pos=9&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-hardcore-nation-album-shirt?_pos=5&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-x-ezg-x-paul-elstak-breek-de-tent-af?_pos=16&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-blow-the-speakers?_pos=23&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-n-vitral-break-your-face?_pos=24&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-adjuzt-save-me?_pos=22&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-fake-shit?_pos=18&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-shorts-zippers-kopie?_pos=7&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-let-you-go?_pos=2&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-the-shootout?_pos=20&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-shorts-zippers-copy?_pos=17&_sid=2f0a1b3c4&_ss=r",
    "deadly-guns-feel-so-good?_pos=8&_sid=2f0a1b3c4&_ss=r",
)]


class TestBR03VorfilterOhneArtistImLink(unittest.TestCase):
    """BR-03 (Audit 04.12.2026, Leistung).

    Anlass: Echtlauf 02.12.2026 'Deadly Guns - Left For Dead': 24 von 24
    Suchtreffern abgerufen (17 s), 23 davon nur, weil das Titelwort 'dead' in
    'deadly-guns' steckt. Ursache: _handle_may_match prueft die Titelwoerter
    als Teilzeichenkette gegen den GANZEN Handle samt Artistnamen. Absicht:
    die Handle-Woerter am Anfang, die einen Quell-Artist bilden, zaehlen
    nicht (je Artist einmal); Shop-Woerter werden NICHT gestrichen."""

    def test_left_for_dead_ruft_nur_das_passende_produkt_ab(self):
        page = _fixture("produkt_let_you_go.html").replace("Let You Go", "Left For Dead")
        br, result, getter, _ = _run("Deadly Guns", "Left For Dead", 152, BG1_LINKS, [_resp(page)])
        urls = _fetched_urls(getter)
        self.assertEqual(urls[0], BG1_LINKS[8], urls)
        self.assertEqual(result, BG1_LINKS[8])
        self.assertEqual(getter.call_count, 1)
        self.assertFalse(br.errored)

    def test_left_for_dead_vip_hoechstens_zwei_abrufe(self):
        """Echtlauf-Fall BG1 (VIP gesucht, Produkt ist die normale Fassung):
        statt 24 nur der Titeltreffer und die Produktkopie des Artists
        ('...-copy', bestehende Kopie-Regel: der neue Titel steht nur auf der
        Seite). Der Artist-Treffer auf Platz 2 ('deadly-guns-let-you-go')
        wird seit der dritten Welle (BR-01b) nicht mehr als moegliche EP
        abgerufen: er traegt kein 'variant='."""
        br, result, getter, _ = _run("Deadly Guns", "Left For Dead - VIP", 152, BG1_LINKS, [])
        self.assertIsNone(result)
        self.assertEqual(_fetched_urls(getter), [BG1_LINKS[8], BG1_LINKS[22]])
        self.assertFalse(br.errored)

    def _fetched(self, title, handle, artists):
        _br, _result, getter, _ = _run(artists[0], title, 180, [BASE + handle], [], all_artists=artists)
        return getter.call_count == 1

    def test_titel_aus_artist_oder_shop_wort_bleibt_erhalten(self):
        """Risiko: 'Black Out' und 'Guns Up' duerfen nicht
        still verloren gehen."""
        for title, handle, artists in (
            ("Black Out", "deadly-guns-black-out", ["Deadly Guns"]),
            ("Guns Up", "deadly-guns-guns-up", ["Deadly Guns"]),
            ("Deadly Fist", "angerfist-deadly-guns-the-deadly-fist", ["Angerfist", "Deadly Guns"]),
            ("Left For Dead", "deadly-guns-left-for-dead", ["Deadly Guns"]),
            ("Recalibrate", "sin-port-gizmo-mac-recalibrate-extended-mix", ["sin:port", "Gizmo & Mac"]),
            ("Recalibrate", "sinport-recalibrate", ["sin:port"]),
            ("Deadly Guns", "deadly-guns", ["Deadly Guns"]),
            ("Dead", "deadly-guns-dead", ["Deadly Guns"]),
        ):
            with self.subTest(title=title, handle=handle):
                self.assertTrue(self._fetched(title, handle, artists))

    def test_anderer_track_desselben_artists_bleibt_draussen(self):
        for title, handle in (("Left For Dead", "deadly-guns-fake-shit"),
                              ("Left For Dead", "deadly-guns-the-afterparty"),
                              ("Left For Dead", "deadly-guns-necklace")):
            with self.subTest(handle=handle):
                self.assertFalse(self._fetched(title, handle, ["Deadly Guns"]))

    def test_artist_wort_nur_am_anfang_und_nur_ganze_woerter(self):
        """Ein Artist, der nur einen Teil eines Handle-Worts bildet ('Dead'
        in 'deadly'), wird nicht gestrichen — sonst ginge 'Deadly' verloren."""
        self.assertTrue(self._fetched("Deadly", "dead-deadly", ["Dead"]))
        self.assertTrue(self._fetched("Deadly", "deadly", ["Dead"]))


class TestQuerNamenloseMixAngabeImVorfilter(unittest.TestCase):
    """[quer] zu BR-03 (Audit 04.12.2026).

    Anlass: 'Let You Go - Album Version' / '- Video Edit' / '(Official
    Version)' / '- Main Mix': 'Blackreaper: 1 Suchtreffer ohne den Titel im
    Link übersprungen', Abrufe 0, ohne errored. Ursache: _title_words nimmt
    die namenlose Mix-Angabe ('album', 'video', 'official', 'main') als
    einziges aussagekraeftiges Titelwort. Absicht: dieselben Woerter, die
    clean_base_title als namenlose Fassung streicht (utils._nameless_spec_set),
    zaehlen im Vorfilter nicht."""

    def test_namenlose_angabe_verwirft_das_produkt_nicht(self):
        for title in ("Let You Go - Album Version", "Let You Go - Video Edit",
                      "Let You Go (Official Version)", "Let You Go - Main Mix"):
            with self.subTest(title=title):
                _br, _result, getter, lines = _run(
                    "Deadly Guns", title, 180, [BASE + "deadly-guns-let-you-go?_pos=1&_sid=a&_ss=r"],
                    [_resp(_fixture("produkt_let_you_go.html"))])
                self.assertEqual(getter.call_count, 1, lines)

    def test_titelwort_im_haupttitel_bleibt(self):
        """Gegenprobe: 'Main' im Haupttitel ist ein Titelwort."""
        self.assertEqual(br_mod._title_words("Main Event"), ["main", "event"])
        self.assertEqual(br_mod._title_words("Video Killed The Radio Star"), ["video", "killed", "star"])


class TestQU02OriginalMixGegenUeberschriftOhneFassung(unittest.TestCase):
    """QU-02 (Audit 04.12.2026, teilweise).

    Anlass: echte Seite 'Deadly Guns - Let You Go' (Varianten WAV/MP3
    (Extended Version)/(Radio Edit)): 'Let You Go - Original Mix' ergab
    'Blackreaper: Remix-Identitaet passt nicht', ohne errored. Ursache:
    remix_status_matches vergleicht den Mix-Typ 'original' mit der h1, die
    bei Blackreaper NIE eine Fassung nennt (None) — inkompatibel, noch bevor
    die Varianten gelesen werden. Absicht:
    Blackreaper kennt keine Laengen; nur ein KURZER Original/Main Mix (unter
    _ORIGINAL_MIX_MAX_LEN) gilt gegen die Extended-Variante als Upgrade. Ein
    Original Mix von 5-7 Minuten ist meist schon die Langfassung."""

    URL = BASE + "deadly-guns-let-you-go?_pos=1&_sid=a&_ss=r"

    def _run(self, title, length, page=None):
        return _run("Deadly Guns", title, length, [self.URL],
                    [_resp(page or _fixture("produkt_let_you_go.html"))])

    def test_kurzer_original_mix_findet_die_extended_variante(self):
        for title in ("Let You Go - Original Mix", "Let You Go (Original Mix)", "Let You Go - Main Mix"):
            with self.subTest(title=title):
                br, result, _, lines = self._run(title, 180)
                self.assertEqual(result, self.URL, lines)
                self.assertFalse(br.errored)

    def test_langer_original_mix_bleibt_abgelehnt(self):
        """Gegenprobe: alle 12 Korpus-Tracks mit 'Original Mix' sind 314-444 s
        lang (z. B. sin:port - Recalibrate - Original Mix, 335 s)."""
        for length in (335, 240, 0, None):
            with self.subTest(length=length):
                br, result, _, lines = self._run("Let You Go - Original Mix", length)
                self.assertIsNone(result)
                self.assertFalse(br.errored)
                self.assertFalse(any("Upgrade" in line for line in lines), lines)

    def test_original_mix_nur_radio_varianten_kein_fund(self):
        page = _fixture("produkt_let_you_go.html").replace("Extended Version", "Radio Edit")
        br, result, _, _ = self._run("Let You Go - Original Mix", 180, page)
        self.assertIsNone(result)
        self.assertFalse(br.errored)

    def test_original_mix_gegen_andere_fassung_bleibt_abgelehnt(self):
        for h1 in ("Deadly Guns - Let You Go (VIP)", "Deadly Guns - Let You Go (Yoshiko Remix)"):
            with self.subTest(h1=h1):
                page = _fixture("produkt_let_you_go.html").replace(
                    "<h1>Deadly Guns - Let You Go</h1>", f"<h1>{h1}</h1>")
                br, result, _, _ = self._run("Let You Go - Original Mix", 180, page)
                self.assertIsNone(result)


class TestBR02RemixerKlammerOhneRemixWort(unittest.TestCase):
    """BR-02 (Audit 04.12.2026, teilweise).

    Anlass: Echtlauf 02.12.2026 B6.NEU, Produkt yoshiko-hurt-toxic-machinery,
    h1 'Yoshiko - Hurt (Toxic Machinery)'; Spotify 'Hurt (Toxic Machinery
    Remix)' von Yoshiko, Toxic Machinery (151 s): "Blackreaper: Titel passt
    nicht ('Hurt (Toxic Machinery)')". Ursache: der Shop schreibt den Remix
    als 'Titel (Remixer)', clean_base_title laesst die Klammer als Titelteil
    stehen. Absicht (eng): nur wenn der Spotify-Titel einen Remixer X nennt
    und eine Klammer der Ueberschrift GENAU X ist, gilt sie als '(X Remix)'.
    Die Varianten des echten Produkts sind unbekannt (403-Sperre); hier das
    Shop-Standardmuster."""

    URL = BASE + "yoshiko-hurt-toxic-machinery?_pos=3&_sid=z&_ss=r"
    ARTISTS = ["Yoshiko", "Toxic Machinery"]

    def _run(self, title, length, h1="Yoshiko - Hurt (Toxic Machinery)", artists=None, variants=None):
        page = _page(h1, variants or ["WAV (Full Version)", "WAV (Radio Edit)"], "yoshiko-hurt-toxic-machinery")
        return _run((artists or self.ARTISTS)[0], title, length, [self.URL], [_resp(page)],
                    all_artists=artists or self.ARTISTS)

    def test_remix_von_spotify_findet_das_produkt(self):
        for title in ("Hurt (Toxic Machinery Remix)", "Hurt - Toxic Machinery Remix"):
            with self.subTest(title=title):
                br, result, _, lines = self._run(title, 151)
                self.assertEqual(result, self.URL, lines)
                self.assertFalse(br.errored)

    def test_original_bleibt_abgelehnt(self):
        """Gegenprobe aus dem Replay: 'Hurt' (185 s) — auch mit Toxic
        Machinery als zweitem Spotify-Artist."""
        for artists in (["Yoshiko"], self.ARTISTS):
            with self.subTest(artists=artists):
                br, result, _, _ = self._run("Hurt", 185, artists=artists)
                self.assertIsNone(result)
                self.assertFalse(br.errored)

    def test_anderer_remixer_oder_andere_klammer_bleibt_abgelehnt(self):
        for title, h1 in (
            ("Hurt (Other Artist Remix)", "Yoshiko - Hurt (Toxic Machinery)"),
            ("Hurt (Toxic Remix)", "Yoshiko - Hurt (Toxic Machinery)"),
            ("Hurt (Toxic Machinery Remix)", "Yoshiko - Hurt (Toxic)"),
            ("Hurt (Toxic Machinery Remix)", "Yoshiko - Hurt (feat. Toxic Machinery)"),
            ("Hurt (Toxic Machinery Remix)", "Yoshiko - Hurt (Toxic Machinery VIP)"),
            ("Hurt (Toxic Machinery VIP)", "Yoshiko - Hurt (Toxic Machinery)"),
        ):
            with self.subTest(title=title, h1=h1):
                br, result, _, _ = self._run(title, 151, h1=h1)
                self.assertIsNone(result)

    def test_nur_radio_variante_kein_fund(self):
        br, result, _, _ = self._run("Hurt (Toxic Machinery Remix)", 151, variants=["WAV (Radio Edit)"])
        self.assertIsNone(result)
        self.assertFalse(br.errored)


class TestBR01EpTrackNichtTiteltrack(unittest.TestCase):
    """BR-01 (Audit 04.12.2026, teilweise).

    Anlass: Blackreaper verkauft EPs als EIN Produkt ('Dimitri K - Made For
    War', 'Yoshiko - Atonement'), die Varianten nennen den Track ('Push The
    Limit WAV (Extended Version)'). Spotify 'Dimitri K - Push The Limit'
    (192 s, ohne Mix-Angabe): 'Blackreaper: 1 Suchtreffer ohne den Titel im
    Link übersprungen'; ohne Vorfilter "Titel passt nicht ('Made For War')".
    Ursache: Vorfilter (Handle ohne Titelwort) und Titelvergleich gegen die
    EP-Ueberschrift verwerfen das Produkt, bevor _long_variant die Variante
    mit dem Tracknamen pruefen kann. Absicht:
    - Vorfilter nur gezielt: ein Treffer, der mit einem Quell-Artist beginnt,
      kein Merch-Wort traegt und auf den vorderen Suchplaetzen steht
      (dritte Welle, BR-01b: statt Artist und Suchplatz zaehlt 'variant=' im
      Link, siehe tests/test_audit_welle3_blackreaper.py).
    - Fund nur mit Absicherung: die Variante nennt den Track UND ist erkennbar
      laenger — das Produkt fuehrt vom selben Track auch eine Kurzfassung
      (Radio Edit), oder der Spotify-Titel ist selbst eine Kurzfassung.
      'Yoshiko - Atonement' hat NUR Extended-Varianten: 'Rush' (209 s) und
      'Change Will Come' (169 s) bleiben ohne Fund.
    - Der Zusatz der Ueberschrift ('Atonement (Remixes)') geht nicht verloren."""

    # Dritte Welle (BR-01b): moegliche EP nur mit 'variant=' im Suchtreffer
    # (echte Links 04.12.2026: Platz 12 bzw. 8 mit variant=), nicht mehr nach
    # Suchplatz.
    URL = BASE + "dimitri-k-made-for-war?_pos=12&_sid=y&_ss=r&variant=53356054118742"
    ATON = BASE + "yoshiko-atonement?_pos=8&_sid=y&_ss=r&variant=55470433665366"

    def _mfw(self, title, length=192, h1="Dimitri K - Made For War", variants=None, url=None):
        page = _page(h1, variants or _made_for_war_variants(), "dimitri-k-made-for-war")
        return _run("Dimitri K", title, length, [url or self.URL], [_resp(page)])

    def test_push_the_limit_findet_das_ep(self):
        br, result, getter, lines = self._mfw("Push The Limit")
        self.assertEqual(result, self.URL, lines)
        self.assertFalse(br.errored)
        self.assertEqual(getter.call_count, 1)
        self.assertTrue(any("Push The Limit WAV (Extended Version)" in line for line in lines), lines)

    def test_push_the_limit_ohne_eingebettete_varianten(self):
        """Wie beim Titeltrack: ohne Varianten-JSON auf der Seite EIN Abruf
        von /products/<handle>.js (echte Antwort: produkt_made_for_war.json)."""
        page = _without_meta(_page("Dimitri K - Made For War", []))
        br, result, getter, lines = _run("Dimitri K", "Push The Limit", 192, [self.URL],
                                         [_resp(page), _resp(_fixture("produkt_made_for_war.json"))])
        self.assertEqual(result, self.URL, lines)
        self.assertEqual(_fetched_urls(getter)[1], BASE + "dimitri-k-made-for-war.js")
        self.assertFalse(br.errored)

    def test_titeltrack_bleibt_fund(self):
        br, result, _, _ = self._mfw("Made For War", 156)
        self.assertEqual(result, self.URL)

    def test_rush_und_change_will_come_ohne_kurzfassung_kein_fund(self):
        """VERBINDLICH: das EP hat NUR Extended-Varianten — ohne Kurzfassung
        ist nicht gesichert, dass Spotify nicht schon die lange Fassung hat."""
        for title, length in (("Rush", 209), ("Change Will Come", 169)):
            with self.subTest(title=title):
                br, result, getter, lines = _run("Yoshiko", title, length, [self.ATON],
                                                 [_resp(_fixture("produkt_yoshiko_atonement.html"))])
                self.assertIsNone(result)
                self.assertFalse(br.errored)
                self.assertEqual(getter.call_count, 1, "das EP wird geprueft")
                self.assertTrue(any("Kurzfassung" in line for line in lines), lines)

    def test_spotify_radio_edit_gegen_ep_mit_nur_extended(self):
        """Nennt Spotify selbst die Kurzfassung, ist die Extended-Variante
        erkennbar laenger."""
        br, result, _, lines = _run("Yoshiko", "Rush - Radio Edit", 180, [self.ATON],
                                    [_resp(_fixture("produkt_yoshiko_atonement.html"))])
        self.assertEqual(result, self.ATON, lines)

    def test_aehnliche_titel_bleiben_abgelehnt(self):
        """Gegen-Titel."""
        for title in ("Push The Limits", "Push It To The Limit", "Push The Limit - VIP",
                      "Push The Limit (Yoshiko Remix)", "Push", "Limit"):
            with self.subTest(title=title):
                br, result, _, _ = self._mfw(title)
                self.assertIsNone(result)
                self.assertFalse(br.errored)

    def test_spotify_schon_extended(self):
        for title in ("Push The Limit - Extended Version", "Push The Limit (Extended Mix)"):
            with self.subTest(title=title):
                br, result, _, _ = self._mfw(title)
                self.assertIsNone(result)

    def test_zusatz_der_ueberschrift_geht_nicht_verloren(self):
        """Risiko: 'X - Atonement (Remixes)' mit Variante
        'Rush (Extended Version)' ist kein Fund fuer das Original 'Rush'.
        Nachtrag 04.12.2026: 'VIPs' wie 'VIP'; eine Zahl im EP-Namen
        ('2026') sperrt wie an der Ueberschrift einer Single
        (numeric_tokens_match)."""
        for h1 in ("Dimitri K - Made For War (Remixes)", "Dimitri K - Made For War Remixes",
                   "Dimitri K - Made For War (The Remixes)", "Dimitri K - Made For War VIP",
                   "Dimitri K - Made For War (Remix EP)", "Dimitri K - Made For War Bootlegs",
                   "Dimitri K - Made For War (Live)", "Dimitri K - Made For War VIPs",
                   "Dimitri K - Made For War (VIPs)", "Dimitri K - Made For War 2026",
                   "Dimitri K - Made For War (2026 Remaster)"):
            with self.subTest(h1=h1):
                br, result, _, lines = self._mfw("Push The Limit", h1=h1)
                self.assertIsNone(result, lines)

    def test_ueberschrift_nennt_den_track_schon_kein_ep(self):
        """Nachtrag 04.12.2026.

        Anlass: Der EP-Zweig lief fuer JEDES Produkt, das am Titelvergleich
        scheiterte. Nennt die Ueberschrift den Track mit Zusatz ('Hurt (Toxic
        Machinery)', 'Let You Go 2.0') und eine Variante den nackten Track,
        wurde der Zusatz zum 'EP-Namen' und das Original fand die fremde
        Fassung. Ursache: kein Unterschied zwischen 'Ueberschrift nennt ein
        EP' und 'Ueberschrift nennt den Track in anderer Fassung'. Absicht:
        der EP-Zweig nur, wenn die Ueberschrift den Track NICHT nennt;
        sonst bleibt die Titelsperre ('Titel passt nicht')."""
        hurt = BASE + "yoshiko-hurt-toxic-machinery?_pos=1&_sid=z&_ss=r"
        for artist, title, length, h1, variants in (
            ("Yoshiko", "Hurt", 185, "Yoshiko - Hurt (Toxic Machinery)",
             ["Hurt WAV (Extended Version)", "Hurt WAV (Radio Edit)"]),
            ("Yoshiko", "Hurt", 185, "Yoshiko - Hurt (Toxic Machinery)",
             ["Hurt (Toxic Machinery) WAV (Extended Version)", "Hurt (Toxic Machinery) WAV (Radio Edit)"]),
            ("Yoshiko", "Hurt", 185, "Yoshiko - Hurt (Toxic Machinery)",
             ["Hurt WAV (Full Version)", "Hurt WAV (Radio Edit)"]),
            ("Deadly Guns", "Let You Go", 180, "Deadly Guns - Let You Go 2.0",
             ["Let You Go WAV (Extended Version)", "Let You Go WAV (Radio Edit)"]),
            ("Deadly Guns", "Let You Go", 180, "Deadly Guns - Let You Go Again",
             ["Let You Go WAV (Extended Version)", "Let You Go WAV (Radio Edit)"]),
            ("Deadly Guns", "Let You Go", 180, "Deadly Guns - Let You Go (Lekkerfaces)",
             ["Let You Go WAV (Extended Version)", "Let You Go WAV (Radio Edit)"]),
        ):
            with self.subTest(h1=h1, variant=variants[0]):
                br, result, _, lines = _run(artist, title, length, [hurt], [_resp(_page(h1, variants))])
                self.assertIsNone(result, lines)
                self.assertFalse(br.errored)
                self.assertTrue(any("Titel passt nicht" in line for line in lines), lines)

    def test_kurzer_original_mix_eines_ep_tracks(self):
        """Nachtrag 04.12.2026: die
        QU-02-Regel gilt auch im EP-Zweig. 'Push The Limit - Original Mix'
        (180 s) gegen 'Made For War' (Radio Edit + Extended des Tracks)
        ergab 'Remix-Identitaet passt nicht', dieselbe Quelle gegen eine
        Single einen Fund. Lang (300 s) oder ohne Laenge: kein Fund, mit
        demselben Grund wie auf dem Titelpfad."""
        for title in ("Push The Limit - Original Mix", "Push The Limit (Original Mix)",
                      "Push The Limit - Main Mix"):
            with self.subTest(title=title):
                br, result, _, lines = self._mfw(title, 180)
                self.assertEqual(result, self.URL, lines)
        for length in (300, 0):
            with self.subTest(length=length):
                br, result, _, lines = self._mfw("Push The Limit - Original Mix", length)
                self.assertIsNone(result, lines)
                self.assertTrue(any("Langfassung" in line for line in lines), lines)
        # Ohne Kurzfassung im EP bleibt es ungesichert (wie 'Rush').
        br, result, _, lines = _run("Yoshiko", "Rush - Original Mix", 180, [self.ATON],
                                    [_resp(_fixture("produkt_yoshiko_atonement.html"))])
        self.assertIsNone(result, lines)

    def test_ep_variante_ohne_tracknamen_zaehlt_nicht(self):
        """Ein anderes Produkt des Artists mit Standard-Varianten (ohne
        Tracknamen) ist nie ein EP-Fund."""
        br, result, _, _ = self._mfw("Push The Limit", h1="Dimitri K - Legacy", variants=STD_VARIANTS)
        self.assertIsNone(result)
        self.assertFalse(br.errored)

    def test_anderer_artist_bleibt_abgelehnt(self):
        br, result, _, _ = self._mfw("Push The Limit", h1="Deadly Guns - Made For War")
        self.assertIsNone(result)


class TestBR01VorfilterGezielt(unittest.TestCase):
    """BR-01, Vorfilter: Risiko — nicht die Merch- und
    Fremdtrack-Flut wieder oeffnen (24 Abrufe in 8 s, 22x 429 am 30.11.)."""

    def _fetched(self, url, artist="Dimitri K", title="Push The Limit"):
        _br, _result, getter, _ = _run(artist, title, 192, [url], [])
        return getter.call_count == 1

    def test_ep_mit_variante_im_link(self):
        """Dritte Welle (BR-01b): frueher 'Platz 1 oder 2'. Im echten Shop
        (04.12.2026) stand die EP auf Platz 12 bzw. 8 und trug 'variant='."""
        self.assertTrue(self._fetched(BASE + "dimitri-k-made-for-war?_pos=12&_sid=y&_ss=r&variant=53356054118742"))
        self.assertTrue(self._fetched(BASE + "dimitri-k-made-for-war?_pos=2&_sid=y&_ss=r&variant=1"))
        self.assertTrue(self._fetched(BASE + "dimitri-k-made-for-war?variant=1"))

    def test_ohne_variante_oder_merch_nicht(self):
        """Dritte Welle (BR-01b): ohne 'variant=' wird nichts mehr als EP
        abgerufen, auch nicht auf Platz 1; Merch und ein Handle ohne
        Buchstaben auch mit 'variant=' nicht."""
        for url in (BASE + "dimitri-k-made-for-war?_pos=1&_sid=y&_ss=r",
                    BASE + "dimitri-k-made-for-war?_pos=3&_sid=y&_ss=r",
                    BASE + "dimitri-k-made-for-war",
                    BASE + "atonement-bomber?_pos=1&_sid=y&_ss=r&variant=1",
                    BASE + "yoshiko-atonement?_pos=1&_sid=y&_ss=r",
                    BASE + "dimitri-k-hoodie-black?_pos=1&_sid=y&_ss=r&variant=1",
                    BASE + "dimitri-k?_pos=1&_sid=y&_ss=r"):
            with self.subTest(url=url):
                self.assertFalse(self._fetched(url))

    def test_echter_merch_lauf_bleibt_ohne_abruf(self):
        """Lauf-Log 30.11.2026 (sin:port - Recalibrate): kein Handle beginnt
        mit dem Artist — weiterhin kein einziger Abruf."""
        links = [BASE + "hyper-pants?_pos=4&_sid=eb0627384&_ss=r",
                 BASE + "lekkerfaces-013-event-shirt-copy?_pos=2&_sid=eb0627384&_ss=r",
                 BASE + "atonement-bomber?_pos=1&_sid=eb0627384&_ss=r"]
        _br, _result, getter, _ = _run("sin:port", "Recalibrate - Original Mix", 335, links, [],
                                       all_artists=["sin:port", "Gizmo & Mac"])
        self.assertEqual(getter.call_count, 0)

    def test_titeltreffer_zuerst(self):
        links = [BASE + "dimitri-k-made-for-war?_pos=2&_sid=y&_ss=r&variant=1",
                 BASE + "dimitri-k-push-the-limit?_pos=1&_sid=y&_ss=r"]
        _br, _result, getter, _ = _run("Dimitri K", "Push The Limit", 192, links, [])
        self.assertEqual(_fetched_urls(getter), [links[1], links[0]])


if __name__ == "__main__":
    unittest.main()
