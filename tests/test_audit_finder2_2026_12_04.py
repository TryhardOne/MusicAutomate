"""Audit 04.12.2026, zweite Welle, Paket Finder/Skip-Liste (f2_fi):
FI-05 (Neuerscheinungen), Hypeddit-Laenge ueber den Finder (HY-01-Folgearbeit),
SoundCloud-Dauer in der Fundzeile (SC-05/FI-02-Folgearbeit) und den
Spotify-Schritt fuegt einen schon gemeldeten Fund wieder ein).

Quellen sind Attrappen ohne Netz (Geruest aus test_audit_finder_2026_12_04);
Skip-/Fund-Liste laufen ueber den echten core.skip_list-Code gegen Dateien in
einem Temp-Ordner. Tracks aus dem Korpus des Audits (Titel einer Pruefliste).
"""

import threading
import unittest
from unittest import mock

import requests

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import skip_list
from musicautomate.shops import hypeddit as hyp_mod
from musicautomate.shops.hypeddit import HypedditSearch
from tests.test_audit_finder_2026_12_04 import FakeSp, _Env, as_track
from tests.test_audit_hypeddit_2026_12_04 import _seite

SL = skip_list.SEARCH_LOGIC
ALL = ",".join(skip_list.SOURCE_KEYS)
NO_BP = ",".join(k for k in skip_list.SOURCE_KEYS if k != "beatport")

# Korpus C095 / C106: am 04.12.2026 erschienen; Beatport lieferte sie im
# ersten Lauf gegen die echten Shops nicht, 20 Minuten spaeter schon.
THIS_TIME = ("5lUpFtQ2EQfBTHiTgvL2av", "This Time", ["Will Sparks"], 212)
SCHNEE = ("008b4ht7djFxqqZWUGZZ7D", "Schnee Engel", ["KUKO", "panicbaby"], 260)
HINT_NEW = "kurz nach dem Erscheinen"


def new_release(row, release="2026-12-04", precision="day", album=True):
    tr = as_track(row)
    if not album:
        tr.pop("album")
    else:
        tr["album"] = {"images": [], "release_date": release}
        if precision is not None:
            tr["album"]["release_date_precision"] = precision
    return tr


def skip_line(tid, date="2026-12-04", sources=ALL, stand=None):
    fields = [tid]
    if sources is not None:
        fields.append(f"sources={sources}")
    if date is not None:
        fields.append(f"date={date}")
    fields.append(f"stand={SL if stand is None else stand}")
    return "\t".join(fields)


# ---------------------------------------------------------------------------
# FI-05: core/skip_list.py
# ---------------------------------------------------------------------------

class TestSuchtagZuFrueh(unittest.TestCase):
    """FI-05 (Audit 04.12.2026). Anlass: C095 'This Time' (Will
    Sparks) und C106 'Schnee Engel' (KUKO, panicbaby), beide am 04.12.
    erschienen, fehlten zuerst in Beatports Suche und standen wenige Minuten
    spaeter auf Rang 0. Ursache: ein Skip-Eintrag mit aktuellem Stand deckte
    fuer immer, das Feld date= wurde nie ausgewertet. Absicht: ein Eintrag
    deckt erst, wenn die letzte Suche mindestens zwei Kalendertage nach dem
    Erscheinungstag lag; davor hoechstens eine Neusuche je Kalendertag."""

    def entry(self, date):
        return skip_list.SkipEntry("x", frozenset(skip_list.SOURCE_KEYS), date, SL)

    def test_regel(self):
        faelle = [
            # (Suchtag, Erscheinungstag, heute, zu frueh?)
            ("2026-12-04", "2026-12-04", "2026-12-04", False),   # heute schon gesucht
            ("2026-12-04", "2026-12-04", "2026-12-05", True),
            ("2026-12-05", "2026-12-04", "2026-12-05", False),
            ("2026-12-05", "2026-12-04", "2026-12-06", True),    # Erscheinungstag + 1
            ("2026-12-06", "2026-12-04", "2026-12-07", False),   # + 2: gedeckt
            ("2026-12-06", "2026-12-04", "2027-03-01", False),
            ("2026-12-03", "2026-12-04", "2026-12-05", True),    # vor dem Erscheinen gesucht
            ("2026-11-01", "2020-01-17", "2026-12-04", False),   # altes Datum
        ]
        for date, release, today, erwartet in faelle:
            with self.subTest(date=date, release=release, today=today):
                self.assertEqual(self.entry(date).searched_too_early(release, today=today), erwartet)

    def test_unbekannt_heisst_wie_bisher(self):
        """Kein/ungenaues Erscheinungsdatum, fehlendes oder kaputtes date=:
        Verhalten wie heute (gedeckt)."""
        for date, release in (("2026-12-04", None), ("2026-12-04", "2026"), ("2026-12-04", "2026-12"),
                              ("2026-12-04", ""), ("2026-12-04", "04.12.2026"), (None, "2026-12-04"),
                              ("gestern", "2026-12-04"), ("2026-12-04", "2026-02-30")):
            with self.subTest(date=date, release=release):
                self.assertFalse(self.entry(date).searched_too_early(release, today="2026-12-05"))

    def test_heute_aus_today(self):
        with mock.patch.object(skip_list, "_today", lambda: "2026-12-05"):
            self.assertTrue(self.entry("2026-12-04").searched_too_early("2026-12-04"))
        with mock.patch.object(skip_list, "_today", lambda: "2026-12-04"):
            self.assertFalse(self.entry("2026-12-04").searched_too_early("2026-12-04"))


class TestRecordRefresh(unittest.TestCase):
    """FI-05: nach einer Neusuche ohne Fund muss date= auf den Suchtag gehen,
    auch wenn die Quellen schon gedeckt waren — sonst suchte jeder Lauf neu."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "skip.txt"
        for p in (mock.patch.object(skip_list, "NO_REPLACEMENT_FILE", self.file),
                  mock.patch.object(skip_list, "_today", lambda: "2026-12-05")):
            p.start()
            self.addCleanup(p.stop)

    def test_refresh_schreibt_datum_felder_bleiben(self):
        self.file.write_text(skip_line("A", "2026-12-04") + "\tx=1\n" + skip_line("B") + "\n", encoding="utf-8")
        skip_list.record_skip_search("A", skip_list.SOURCE_KEYS, refresh=True)
        self.assertEqual(self.file.read_text(encoding="utf-8").splitlines(),
                         [skip_line("A", "2026-12-05") + "\tx=1", skip_line("B")])

    def test_refresh_ersetzt_quellen(self):
        """Bei refresh zaehlen nur die heute gesuchten
        Quellen - Beatport (heute aus) faellt aus sources= heraus."""
        self.file.write_text(skip_line("A", "2026-12-04") + "\n", encoding="utf-8")
        skip_list.record_skip_search("A", [k for k in skip_list.SOURCE_KEYS if k != "beatport"], refresh=True)
        self.assertEqual(self.file.read_text(encoding="utf-8").splitlines(),
                         [skip_line("A", "2026-12-05", sources=NO_BP)])

    def test_ohne_refresh_wie_bisher(self):
        self.file.write_text(skip_line("A", "2026-12-04") + "\n", encoding="utf-8")
        skip_list.record_skip_search("A", skip_list.SOURCE_KEYS)
        self.assertEqual(self.file.read_text(encoding="utf-8").splitlines(), [skip_line("A", "2026-12-04")])


# ---------------------------------------------------------------------------
# FI-05: ueber ExtendedFinder.run()
# ---------------------------------------------------------------------------

class TestNeuerscheinungImFinder(_Env):
    def lauf(self, tracks, today, workers=1, aus=()):
        with mock.patch.object(skip_list, "_today", lambda: today):
            f = self.finder(workers=workers)
            for src in aus:
                setattr(f, f"_{src}_active", False)
            self.calls.clear()
            stats, sp = self.run_finder(f, tracks)
        return stats, sp

    def write_skip(self, *lines):
        self.skip_file.write_text("".join(l + "\n" for l in lines), encoding="utf-8")

    def test_c095_erscheinungstag_gedeckt_am_folgetag_neu_gesucht(self):
        """C095 'This Time' (Will Sparks, 212 s), erschienen und gesucht am
        04.12.: am selben Tag gedeckt, am 05.12. und 06.12. je einmal neu
        gesucht (mit Logzeile und neuem date=), ab dem 07.12. gedeckt."""
        tr = new_release(THIS_TIME)
        self.write_skip(skip_line(tr["id"], "2026-12-04"))

        stats, _ = self.lauf([tr], "2026-12-04")
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.calls, [])

        stats, _ = self.lauf([tr], "2026-12-05")
        self.assertEqual(stats["not_found"], 1, self.logs)
        self.assertEqual(len(self.calls), 7)
        self.assertTrue(any(HINT_NEW in m and "2026-12-04" in m for m in self.logs), self.logs)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-05")])

        stats, _ = self.lauf([tr], "2026-12-05")      # zweiter Lauf am selben Tag
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.calls, [])

        stats, _ = self.lauf([tr], "2026-12-06")
        self.assertEqual(stats["not_found"], 1)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-06")])

        stats, _ = self.lauf([tr], "2026-12-07")
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.calls, [])
        self.assertFalse(any(HINT_NEW in m for m in self.logs))

    def test_c106_spaeter_gelistete_fassung_wird_gefunden(self):
        """C106 'Schnee Engel' (KUKO, panicbaby, 260 s): am 05.12. liefert
        Beatport die Extended Version -> Fund, Eintrag faellt von der
        Skip-Liste, Track aus der Playlist."""
        tr = new_release(SCHNEE)
        self.write_skip(skip_line(tr["id"], "2026-12-04"))
        self.behaviour["beatport"] = "found"
        stats, sp = self.lauf([tr], "2026-12-05")
        self.assertEqual(stats["found"], 1, self.logs)
        self.assertEqual(self.lines(self.skip_file), [])
        self.assertEqual(sp.items, [])

    def test_suchtag_zwei_tage_nach_erscheinen_gedeckt(self):
        tr = new_release(THIS_TIME)
        self.write_skip(skip_line(tr["id"], "2026-12-06"))
        stats, _ = self.lauf([tr], "2026-12-20")
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.calls, [])

    def test_gedeckt_wie_bisher(self):
        """Altes Erscheinungsdatum, nur Jahr/Monat, fehlendes Album, fehlendes
        date=: gedeckt wie heute (kein Aufruf, Datei unveraendert)."""
        faelle = [
            (new_release(THIS_TIME, release="2019-05-03"), skip_line(THIS_TIME[0], "2026-12-04")),
            (new_release(THIS_TIME, release="2026", precision="year"), skip_line(THIS_TIME[0], "2026-12-04")),
            (new_release(THIS_TIME, release="2026-12", precision="month"), skip_line(THIS_TIME[0], "2026-12-04")),
            (new_release(THIS_TIME, precision="year"), skip_line(THIS_TIME[0], "2026-12-04")),
            (new_release(THIS_TIME, album=False), skip_line(THIS_TIME[0], "2026-12-04")),
            (new_release(THIS_TIME), skip_line(THIS_TIME[0], None)),
        ]
        for tr, line in faelle:
            with self.subTest(album=tr.get("album"), line=line):
                self.write_skip(line)
                stats, _ = self.lauf([tr], "2026-12-05")
                self.assertEqual(stats["skipped"], 1)
                self.assertEqual(self.calls, [])
                self.assertEqual(self.lines(self.skip_file), [line])

    def test_fehlende_quelle_unveraendert(self):
        """Zusammenspiel mit sources=: fehlt Beatport, gilt die bisherige
        Zeile ('noch nicht gesucht mit: Beatport'), nicht die neue."""
        tr = new_release(THIS_TIME)
        self.write_skip(skip_line(tr["id"], "2026-12-04", sources=NO_BP))
        stats, _ = self.lauf([tr], "2026-12-05")
        self.assertEqual(stats["not_found"], 1)
        self.assertTrue(any("noch nicht gesucht mit: Beatport" in m for m in self.logs), self.logs)
        self.assertFalse(any(HINT_NEW in m for m in self.logs), self.logs)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-05")])

    def test_veralteter_stand_unveraendert(self):
        tr = new_release(THIS_TIME)
        self.write_skip(skip_line(tr["id"], "2026-12-04", stand=0))
        stats, _ = self.lauf([tr], "2026-12-05")
        self.assertEqual(stats["not_found"], 1)
        self.assertTrue(any("älteren Suchlogik — wird neu gesucht" in m for m in self.logs), self.logs)
        self.assertFalse(any(HINT_NEW in m for m in self.logs), self.logs)

    def test_shop_fehler_kein_neues_datum(self):
        """Neusuche mit Shop-Fehler: Eintrag bleibt unveraendert stehen."""
        tr = new_release(THIS_TIME)
        line = skip_line(tr["id"], "2026-12-04")
        self.write_skip(line)
        self.behaviour["hardtunes"] = "err"
        stats, _ = self.lauf([tr], "2026-12-05")
        self.assertEqual(stats["errors"], 1)
        self.assertEqual(self.lines(self.skip_file), [line])

    def test_dublette_sucht_nur_einmal(self):
        tr = new_release(THIS_TIME)
        self.write_skip(skip_line(tr["id"], "2026-12-04"))
        stats, _ = self.lauf([tr, dict(tr)], "2026-12-05", workers=2)
        self.assertEqual(len(self.calls), 7)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-05")])

    def test_neuer_track_ohne_eintrag_unveraendert(self):
        tr = new_release(THIS_TIME)
        stats, _ = self.lauf([tr], "2026-12-04")
        self.assertEqual(stats["not_found"], 1)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-04")])
        stats, _ = self.lauf([tr], "2026-12-04")
        self.assertEqual(stats["skipped"], 1)

    def test_quelle_am_neusuchtag_aus_wird_spaeter_gesucht(self):
        """FI-05: C095 am 04.12. mit allen
        Quellen gesucht; am 05.12. und 06.12. Neusuche OHNE Beatport (ohne
        Zugangsdaten automatisch aus). Ursache: date= ging fuer den ganzen
        Eintrag auf den Suchtag, Beatport blieb in sources= -> galt als nach
        dem Erscheinen gesucht. Absicht: eine Quelle, die bei der Neusuche
        nicht gesucht hat, faellt aus sources= heraus und wird nachgesucht,
        sobald sie wieder an ist - hier findet Beatport am 07.12."""
        tr = new_release(THIS_TIME)
        self.write_skip(skip_line(tr["id"], "2026-12-04"))
        self.lauf([tr], "2026-12-05", aus=("beatport",))
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-05", sources=NO_BP)])
        stats, _ = self.lauf([tr], "2026-12-06", aus=("beatport",))
        self.assertEqual(stats["not_found"], 1)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-06", sources=NO_BP)])
        stats, _ = self.lauf([tr], "2026-12-07", aus=("beatport",))   # weiter aus: gedeckt
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.calls, [])
        self.behaviour["beatport"] = "found"
        stats, sp = self.lauf([tr], "2026-12-08")
        self.assertEqual(stats["found"], 1, self.logs)
        self.assertIn("beatport", self.calls_for(THIS_TIME[1]))
        self.assertEqual(sp.items, [])

    def test_quelle_nur_am_letzten_neusuchtag_aus(self):
        """Wie oben, aber Beatport nur am 06.12. (Erscheinungstag + 2) aus:
        die Neusuche vom 05.12. deckt Beatport nicht, die vom 06.12. ohne
        Beatport darf es auch nicht."""
        tr = new_release(THIS_TIME)
        self.write_skip(skip_line(tr["id"], "2026-12-05"))
        self.lauf([tr], "2026-12-06", aus=("beatport",))
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-06", sources=NO_BP)])
        self.behaviour["beatport"] = "found"
        stats, _ = self.lauf([tr], "2026-12-09")
        self.assertEqual(stats["found"], 1, self.logs)

    def test_nachsuche_einer_quelle_datiert_andere_nicht_vor(self):
        """Derselbe Fehler ueber den Nachsuche-Weg (fehlende Quelle statt
        Neusuche): am Erscheinungstag ohne Bandcamp gesucht; am 08.12. ist
        Bandcamp an, Beatport aus. Vorher: sources= behielt Beatport mit
        date=2026-12-08. Jetzt: Beatport faellt heraus und wird gesucht,
        sobald es wieder an ist."""
        tr = new_release(THIS_TIME)
        no_bc = ",".join(k for k in skip_list.SOURCE_KEYS if k != "bandcamp")
        self.write_skip(skip_line(tr["id"], "2026-12-04", sources=no_bc))
        stats, _ = self.lauf([tr], "2026-12-08", aus=("beatport",))
        self.assertEqual(stats["not_found"], 1)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-08", sources=NO_BP)])
        self.behaviour["beatport"] = "found"
        stats, _ = self.lauf([tr], "2026-12-09")
        self.assertEqual(stats["found"], 1, self.logs)

    def test_gegenprobe_spaete_suche_behaelt_quellen(self):
        """Gegenprobe: lag die letzte Suche schon >= 2 Tage nach dem
        Erscheinen, bleibt die Vereinigung wie bisher (Beatport bleibt
        gedeckt, auch wenn die Nachsuche ohne Beatport lief)."""
        tr = new_release(THIS_TIME)
        no_bc = ",".join(k for k in skip_list.SOURCE_KEYS if k != "bandcamp")
        self.write_skip(skip_line(tr["id"], "2026-12-06", sources=no_bc))
        stats, _ = self.lauf([tr], "2026-12-08", aus=("beatport",))
        self.assertEqual(stats["not_found"], 1)
        self.assertEqual(self.lines(self.skip_file), [skip_line(tr["id"], "2026-12-08")])
        self.behaviour["beatport"] = "found"
        stats, _ = self.lauf([tr], "2026-12-09")
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(self.calls, [])


# ---------------------------------------------------------------------------
# HY-01 (Folgearbeit): Spotify-Laenge an die Hypeddit-Stufe
# ---------------------------------------------------------------------------

def _resp(text):
    r = requests.Response()
    r.status_code = 200
    r._content = text.encode("utf-8")
    r.url = "https://hypeddit.com/x"
    return r


class TestHypedditLaengeUeberFinder(_Env):
    """Anlass: HY-01 (Audit 04.12.2026): die echte Gate-Seite benefice/
    sweat-freedl mit 60 s statt 168 s galt fuer 'Benefice - Sweat' (168 s)
    als Fund. Paket hy gab HypedditSearch den Parameter spotify_len; der
    Finder uebergab ihn nicht, die Pruefung wirkte nie. Absicht: ueber den
    Finder-Weg ist ein mehr als 5 s kuerzeres Gate kein Fund, ein gleich
    langes/laengeres bleibt einer."""

    URL = "https://hypeddit.com/benefice/sweat-freedl"

    def lauf(self, duration_ms):
        track = as_track(("hyp-sweat", "Sweat", ["Benefice"], 168))
        page = _seite("Benefice", "Sweat [FREE DOWNLOAD]", duration=duration_ms)
        for p in (mock.patch.object(ef_mod, "HypedditSearch", HypedditSearch),
                  mock.patch.object(HypedditSearch, "_ddg_search", lambda *a, **k: [TestHypedditLaengeUeberFinder.URL]),
                  mock.patch.object(hyp_mod.requests, "get", lambda url, **k: _resp(page)),
                  mock.patch.object(hyp_mod.time, "sleep", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)
        f = self.finder(workers=1)
        stats, _sp = self.run_finder(f, [track])
        return stats

    def test_kuerzeres_gate_kein_fund(self):
        stats = self.lauf("60000")
        self.assertEqual(stats["found"], 0, self.logs)
        self.assertEqual(stats["not_found"], 1, self.logs)
        self.assertEqual(self.lines(self.upg_file), [])

    def test_gleich_lang_und_laenger_bleiben_fund(self):
        # Marker seit der vierten Welle (HY-01, Rest) nach der Gate-Laenge:
        # gelb, wenn nicht laenger; gruen, wenn laenger.
        for ms, marker in (("168000", "\U0001f7e1"), ("163000", "\U0001f7e1"), ("260000", "\U0001f7e2")):
            with self.subTest(ms=ms):
                self.setUp()
                stats = self.lauf(ms)
                self.assertEqual(stats["found"], 1, self.logs)
                self.assertEqual(self.lines(self.upg_file)[0].split("  |  ")[0], marker + " " + self.URL)




# ---------------------------------------------------------------------------
# SC-05 / FI-02 (Folgearbeit): bekannte Dauer des SoundCloud-Uploads
# ---------------------------------------------------------------------------

MORTARIUM = ("sc-take", "TAKE CONTROL", ["MORTARIUM", "Andy the Core"], 210)
SC_URL = "https://soundcloud.com/hiddenhell_records/mortarium-x-andy-the-core-take"


class TestSoundCloudDauer(_Env):
    """Anlass: SC-05 (Audit 04.12.2026), Echtlauf K04 MORTARIUM, Andy the
    Core - TAKE CONTROL (210 s): die Fundzeile stand gruen ('nachweislich
    laenger') ohne Laenge. Paket f2_sc legt die Dauer als SoundCloudSearch.
    found_len ab. Absicht: Laenge bekannt -> Marker nach
    Laenge und '210s -> 210s (soundcloud DL)'; unbekannt -> wie bisher."""

    def lauf(self, found_len, set_attr=True):
        class FakeSC:
            def __init__(self, *a, **k):
                self.errored = False
                self.gate_url = None
                if set_attr:
                    self.found_len = None

            def find_download(self, artist, name, **k):
                if set_attr:
                    self.found_len = found_len
                return SC_URL

        p = mock.patch.object(ef_mod, "SoundCloudSearch", FakeSC)
        p.start()
        self.addCleanup(p.stop)
        lines = []
        f = self.finder(workers=1)
        f._upgrade_cb = lines.append
        stats, _sp = self.run_finder(f, [as_track(MORTARIUM)])
        self.assertEqual(stats["found"], 1, self.logs)
        self.assertEqual(self.lines(self.upg_file), lines)
        return lines[0]

    def test_gleich_lang_gelb_mit_laenge(self):
        self.assertEqual(self.lauf(210),
                         f"\U0001f7e1 {SC_URL}  |  MORTARIUM - TAKE CONTROL  |  210s -> 210s (soundcloud DL)")

    def test_laenger_gruen_mit_laenge(self):
        self.assertEqual(self.lauf(331),
                         f"\U0001f7e2 {SC_URL}  |  MORTARIUM - TAKE CONTROL  |  210s -> 331s (soundcloud DL)")

    def test_unbekannt_wie_bisher(self):
        for kw in ({"found_len": None}, {"found_len": None, "set_attr": False}, {"found_len": "210"},
                   {"found_len": True}):
            with self.subTest(**kw):
                self.setUp()
                self.assertEqual(self.lauf(**kw),
                                 f"\U0001f7e2 {SC_URL}  |  MORTARIUM - TAKE CONTROL  |  210s -> (soundcloud DL)")


# ---------------------------------------------------------------------------
# Spotify-Schritt fuegt einen schon gemeldeten Fund wieder ein
# ---------------------------------------------------------------------------

ATW_A = ("6M13rru1yByqJG8NqCNha2", "Around The World (La La La La La)", ["MATTN", "BEAUZ"], 126)
ATW_B = ("4nq69TWokgbWznkhID9zKx", "Around The World (La La La La La) - Extended Mix", ["MATTN", "BEAUZ"], 226)


class TestSpotifyFuegtGemeldetenFundNichtWiederEin(_Env):
    """Audit 04.12.2026. Anlass: Radio-Fassung A
    (MATTN, BEAUZ - Around The World, 126 s) und Extended B (226 s) stehen in
    der Playlist; Bandcamp findet fuer B etwas Laengeres und entfernt B; der
    Spotify-Schritt fuer A findet B und fuegte B wieder ein (Probe: im selben
    Lauf, wenn B vor A dran ist, oder im Folgelauf nach einem Spotify-Fehler
    fuer A). B steht danach dauerhaft in der Playlist (Fund-Liste: nie wieder
    gesucht). Kein Pendeln, aber ein Rest. Ursache: der Spotify-Schritt
    prueft die Fund-Liste nicht. Absicht: ist B schon als Fund gemeldet,
    wird B nicht wieder eingefuegt; A gilt als Fund und wird entfernt."""

    def setUp(self):
        super().setUp()
        a_name, b_id = ATW_A[1], ATW_B[0]
        self.b_id = b_id

        orig = self._make

        def make(src):
            cls = orig(src)
            if src != "spotify":
                return cls

            class Sp(cls):
                def find_upgrade(self, artist, name, spotify_len, **k):
                    r = super().find_upgrade(artist, name, spotify_len, **k)
                    if r and name == a_name:
                        self.best_item = {"id": b_id, "name": ATW_B[1], "artists": [],
                                          "duration_ms": 226000}
                        return (f"https://open.spotify.com/track/{b_id}", 226, b_id)
                    return r
            return Sp

        p = mock.patch.object(ef_mod, "SpotifySearch", make("spotify"))
        p.start()
        self.addCleanup(p.stop)
        self.behaviour["spotify"] = lambda n: "found" if n == a_name else "none"
        self.behaviour["bandcamp"] = lambda n: "found" if n == ATW_B[1] else "none"

    def test_selber_lauf_b_vor_a(self):
        f = self.finder(workers=1)
        stats, sp = self.run_finder(f, [as_track(ATW_B), as_track(ATW_A)])
        self.assertEqual(sp.items, [], sp.calls)
        self.assertNotIn(("add", [f"spotify:track:{self.b_id}"], 0), sp.calls)
        self.assertEqual(stats["found"], 2)
        self.assertEqual(sorted(self.lines(self.found_file)), sorted([ATW_A[0], ATW_B[0]]))
        self.assertTrue(any("schon als Fund gemeldet" in m for m in self.logs), self.logs)

    def test_folgelauf_nach_spotify_fehler(self):
        self.found_file.write_text(self.b_id + "\n", encoding="utf-8")
        f = self.finder(workers=1)
        stats, sp = self.run_finder(f, [as_track(ATW_A)])
        self.assertEqual(sp.items, [], sp.calls)
        self.assertEqual(stats["found"], 1)
        self.assertEqual(self.calls, [("spotify", ATW_A[1])])     # kein Shop danach
        self.assertIn(ATW_A[0], self.lines(self.found_file))

    def test_gegenprobe_b_nicht_gemeldet_wird_eingefuegt(self):
        """Ohne Fund fuer B bleibt der Tausch wie bisher."""
        self.behaviour["bandcamp"] = "none"
        f = self.finder(workers=1)
        stats, sp = self.run_finder(f, [as_track(ATW_A)])
        self.assertEqual(sp.items, [self.b_id])

    def test_gegenprobe_remove_on_found_aus(self):
        """finder_remove_on_found=False: B bleibt nach seinem Fund ohnehin in
        der Playlist; A bleibt auch (wie bisher), kein Einfuegen."""
        self.found_file.write_text(self.b_id + "\n", encoding="utf-8")
        f = self.finder(workers=1, remove_on_found=False)
        stats, sp = self.run_finder(f, [as_track(ATW_A)])
        self.assertEqual(sp.items, [ATW_A[0]])
        self.assertEqual(stats["found"], 1)


if __name__ == "__main__":
    unittest.main()
