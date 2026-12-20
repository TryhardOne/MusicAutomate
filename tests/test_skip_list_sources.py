"""Skip-Liste merkt sich, mit welchen Quellen gesucht wurde (01.12.2026).

Audit 30.11.2026, core/extended_finder.py:1077 (teilweise behoben) und der
offene Punkt "Skip-Liste je Quellen-Satz": ein Track ohne Fund landete
dauerhaft in no_replacement_track_ids.txt — egal, welche Quellen bei der
Suche an waren. Eine voruebergehend abgeschaltete Quelle (oder Beatport ohne
Zugangsdaten) suchte diese Tracks nie nach.

Neues Zeilenformat (abwaertskompatibel): nur die ID (Altbestand = mit allen
Quellen gesucht) oder ``ID<TAB>sources=a,b<TAB>date=JJJJ-MM-TT``; unbekannte
Felder bleiben beim Neuschreiben erhalten.

Umgestellt 02.12.2026 (Suchstand der Skip-Liste, tests/test_skip_list_stand.py):
Zeilen tragen jetzt ``stand=<N>``; ohne Stand (auch reine ID-Zeilen) gilt ein
Eintrag als mit KEINER Quelle gesucht. Tests, die einen aktuellen Eintrag
meinen, schreiben ``stand=SL``; "Altbestand = alle Quellen" ist umgedreht.
"""

import os
import pathlib
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import skip_list
from musicautomate.core.extended_finder import ExtendedFinder

ALL = ("spotify", "soundcloud", "hypeddit", "beatport", "bandcamp", "hardtunes", "blackreaper")
# Aktueller Suchstand (02.12.2026); getattr, damit die Datei auch ohne die
# Konstante importierbar bleibt.
SL = getattr(skip_list, "SEARCH_LOGIC", 1)
TRACK = {"id": "TID1", "name": "Song", "artists": [{"name": "Artist", "id": "a1"}], "duration_ms": 200000}

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False


class _TmpSkipFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.file = self.dir / "no_replacement_track_ids.txt"
        for name, path in (("NO_REPLACEMENT_FILE", self.file),
                           ("FOUND_IDS_FILE", self.dir / "found_track_ids.txt")):
            p = mock.patch.object(skip_list, name, path)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(skip_list, "_today", lambda: "2026-12-01")
        p.start()
        self.addCleanup(p.stop)

    def write(self, *lines):
        self.file.write_text("".join(line + "\n" for line in lines), encoding="utf-8")

    def lines(self):
        return self.file.read_text(encoding="utf-8").splitlines()


# ---------------------------------------------------------------------------
# core/skip_list.py: Format, Leser, Schreiber
# ---------------------------------------------------------------------------

class TestFormatLesen(_TmpSkipFile):
    def test_ids_ohne_felder_aus_gemischter_datei(self):
        """skip_list.py:57, MITTEL — load_list_ids nahm die ganze Zeile als ID;
        eine Zeile mit Feldern waere fuer Zaehler, Markierung und Finder eine
        fremde ID gewesen."""
        self.write("ALT1", "NEU1\tsources=spotify,beatport\tdate=2026-11-30", "", "ALT1")
        self.assertEqual(skip_list.load_skip_ids(), ["ALT1", "NEU1"])
        self.assertEqual(skip_list.load_skip_id_set(), {"ALT1", "NEU1"})
        self.assertEqual(skip_list.load_list_ids("skip"), ["ALT1", "NEU1"])

    def test_eintraege_mit_quellen_und_datum(self):
        """skip_list.py (neu), MITTEL — Altbestand hat keinen Quellen-Satz
        (None = alle Quellen), neue Zeilen tragen Satz und Datum."""
        self.write("ALT1", "NEU1\tsources=spotify,beatport\tdate=2026-11-30\tx=1")
        entries = skip_list.load_skip_entries()
        self.assertEqual(list(entries), ["ALT1", "NEU1"])
        self.assertIsNone(entries["ALT1"].sources)
        self.assertIsNone(entries["ALT1"].date)
        self.assertEqual(entries["NEU1"].sources, frozenset({"spotify", "beatport"}))
        self.assertEqual(entries["NEU1"].date, "2026-11-30")

    def test_altbestand_deckt_keine_quelle(self):
        """skip_list.py (neu), MITTEL — umgestellt 02.12.2026 (Suchstand
        der Skip-Liste): Altbestand galt als mit allen Quellen gesucht und lief
        nie mit der korrigierten Fundlogik; jetzt deckt er keine Quelle und
        wird sofort neu gesucht. Ein aktueller Eintrag deckt seinen Satz."""
        self.write("ALT1", f"NEU1\tsources=spotify\tstand={SL}")
        entries = skip_list.load_skip_entries()
        self.assertFalse(entries["ALT1"].covers(frozenset({"spotify"})))
        self.assertEqual(entries["ALT1"].missing(frozenset(ALL)), frozenset(ALL))
        self.assertTrue(entries["NEU1"].covers(frozenset({"spotify"})))
        self.assertFalse(entries["NEU1"].covers(frozenset({"spotify", "beatport"})))
        self.assertEqual(entries["NEU1"].missing(frozenset({"spotify", "beatport"})), frozenset({"beatport"}))

    def test_feldname_mit_leerraum_wird_erkannt(self):
        """Gegenpruefung 01.12.2026 (core/skip_list.py:_parse_entry): in
        einer von Hand bearbeiteten Datei galt 'sources = beatport' als
        Altbestand (= mit allen Quellen gesucht) und wurde nie nachgesucht."""
        self.write("A\tsources = beatport\tdate = 2026-11-30")
        entry = skip_list.load_skip_entries()["A"]
        self.assertEqual(entry.sources, frozenset({"beatport"}))
        self.assertEqual(entry.date, "2026-11-30")

    def test_ohne_datei(self):
        self.assertEqual(skip_list.load_skip_entries(), {})


class TestRecordSearch(_TmpSkipFile):
    def test_neuer_track_bekommt_quellen_und_datum(self):
        """extended_finder.py:1164, MITTEL — der Nicht-Fund wurde ohne Quellen
        angehaengt; jetzt steht der Satz der aktiven Quellen in fester
        Reihenfolge dabei."""
        self.write("ALT1")
        skip_list.record_skip_search("NEU1", {"beatport", "spotify", "hardtunes"})
        # Umgestellt 02.12.2026: neue Zeilen tragen den Suchstand gleich mit.
        self.assertEqual(self.lines(), ["ALT1", f"NEU1\tsources=spotify,beatport,hardtunes\tdate=2026-12-01\tstand={SL}"])

    def test_vereinigung_neues_datum_fremde_felder_bleiben(self):
        """extended_finder.py:1164, MITTEL — nach der Nachsuche steht die
        Vereinigung der Quellen im Eintrag; unbekannte Felder und andere
        Zeilen bleiben unveraendert. Umgestellt 02.12.2026: Vereinigung nur
        bei aktuellem Stand (stand=SL in der Eingabe)."""
        self.write("ALT1", f"NEU1\tfoo=bar\tsources=spotify\tdate=2026-01-01\tstand={SL}\tzz", "N2\tsources=soundcloud")
        skip_list.record_skip_search("NEU1", {"beatport"})
        self.assertEqual(self.lines(), [
            "ALT1",
            f"NEU1\tfoo=bar\tsources=spotify,beatport\tdate=2026-12-01\tstand={SL}\tzz",
            "N2\tsources=soundcloud",
        ])

    def test_feldname_mit_leerraum_wird_beim_vereinigen_ersetzt(self):
        """Gegenpruefung 01.12.2026 (core/skip_list.py:record_skip_search).
        Root-Cause: der Leser nahm 'sources = spotify' als sources-Feld, der
        Schreiber erkannte es nicht und haengte ein zweites 'sources=' an —
        beim Lesen gewinnt das erste, die Vereinigung ging verloren und der
        Track wurde in jedem Lauf neu gesucht. Umgestellt 02.12.2026: mit
        (ebenfalls von Hand bearbeitetem) aktuellem Stand, damit es eine
        Vereinigung bleibt; auch 'stand = N' wird erkannt und nicht doppelt
        angehaengt."""
        self.write(f"ID1\tsources = spotify\tx=1\tdate = 2026-11-01\tstand = {SL}", "ID2")
        skip_list.record_skip_search("ID1", {"spotify", "beatport"})
        self.assertEqual(self.lines(), [f"ID1\tsources=spotify,beatport\tx=1\tdate=2026-12-01\tstand={SL}", "ID2"])
        entry = skip_list.load_skip_entries()["ID1"]
        self.assertEqual(entry.sources, frozenset({"spotify", "beatport"}))
        self.assertTrue(entry.covers({"spotify", "beatport"}))
        skip_list.record_skip_search("ID1", {"spotify", "beatport"})        # deckt schon alles: kein Schreiben
        self.assertEqual(self.lines(), [f"ID1\tsources=spotify,beatport\tx=1\tdate=2026-12-01\tstand={SL}", "ID2"])

    def test_altbestand_wird_mit_stand_neu_geschrieben(self):
        """skip_list.py (neu), MITTEL — umgestellt 02.12.2026 (Suchstand
        der Skip-Liste): Altbestand blieb nach einer Suche unveraendert (galt
        als 'deckt schon alles') und lief so nie neu. Jetzt traegt er danach
        genau die gesuchten Quellen, Datum und Stand; andere Zeilen bleiben."""
        self.write("ALT1", "ALT2")
        skip_list.record_skip_search("ALT1", {"spotify", "beatport"})
        self.assertEqual(self.lines(), [f"ALT1\tsources=spotify,beatport\tdate=2026-12-01\tstand={SL}", "ALT2"])

    def test_neuschreiben_ist_atomar(self):
        """skip_list.py (neu), MITTEL — scheitert das Ersetzen, bleibt die
        Liste wie sie war (tmp + os.replace)."""
        self.write("NEU1\tsources=spotify")
        with mock.patch.object(skip_list.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                skip_list.record_skip_search("NEU1", {"beatport"})
        self.assertEqual(self.lines(), ["NEU1\tsources=spotify"])

    def test_nutzt_das_gemeinsame_lock(self):
        """skip_list.py (neu), MITTEL — Lost-Update-Schutz: der Schreiber
        haelt das prozessweite Lock."""
        seen = []
        real_replace = skip_list.os.replace

        def spy(*a):
            seen.append(skip_list._LOCK._is_owned())
            return real_replace(*a)

        self.write("NEU1\tsources=spotify")
        with mock.patch.object(skip_list.os, "replace", spy):
            skip_list.record_skip_search("NEU1", {"beatport"})
        self.assertEqual(seen, [True])


class TestAndereSchreiberBehaltenFelder(_TmpSkipFile):
    def test_rewrite_skip_ids_behaelt_felder(self):
        """skip_list_dialog.py:265, MITTEL — das Entfernen im Dialog schrieb
        nur nackte IDs zurueck; die Quellen der uebrigen Eintraege waeren
        verloren (= Altbestand, nie mehr nachgesucht)."""
        self.write("A\tsources=spotify\tdate=2026-11-30\tx=1", "B", "C\tsources=beatport")
        skip_list.rewrite_skip_ids(["A", "C", "D"])
        self.assertEqual(self.lines(), ["A\tsources=spotify\tdate=2026-11-30\tx=1", "C\tsources=beatport", "D"])

    def test_remove_list_id_trifft_zeile_mit_feldern(self):
        """skip_list.py:117, HOCH — remove_list_id verglich die ganze Zeile mit
        der ID; ein Eintrag mit Feldern liess sich per Klick nicht entfernen."""
        self.write("A\tsources=spotify", "B\tsources=beatport\tdate=2026-11-30", "A")
        self.assertTrue(skip_list.remove_list_id("skip", "A"))
        self.assertEqual(self.lines(), ["B\tsources=beatport\tdate=2026-11-30"])

    def test_clear_list_leert_atomar_unter_lock(self):
        """finder_page.py:538 — 'Reset Skip-Liste' schrieb die Datei
        an skip_list und seinem Lock vorbei leer."""
        self.write("A\tsources=spotify")
        seen = []
        real_replace = skip_list.os.replace

        def spy(*a):
            seen.append(skip_list._LOCK._is_owned())
            return real_replace(*a)

        with mock.patch.object(skip_list.os, "replace", spy):
            skip_list.clear_list("skip")
        self.assertEqual(seen, [True])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "")

    def test_fund_liste_bleibt_bei_reinen_ids(self):
        """Die Fund-Liste behaelt reine IDs."""
        skip_list.append_found_id("F1")
        self.assertEqual((self.dir / "found_track_ids.txt").read_text(encoding="utf-8"), "F1\n")


# ---------------------------------------------------------------------------
# core/extended_finder.py: Regel beim Ueberspringen und Schreiben
# ---------------------------------------------------------------------------

class _Nothing:
    created: list = []
    errored_flag = False

    def __init__(self, *_a, **_k):
        _Nothing.created.append(type(self).__name__)
        self.errored = type(self).errored_flag
        self.not_longer_len = None
        self.gate_url = None
        self.best_item = None
        self.blocked = False

    def find_upgrade(self, *_a, **_k):
        return None

    def find_download(self, *_a, **_k):
        return None

    def find_track_url(self, *_a, **_k):
        return None

    def resolve_gate_url(self, *_a, **_k):
        return None


class _FinderBase(_TmpSkipFile):
    def setUp(self):
        super().setUp()
        _Nothing.created = []
        self.logs: list[str] = []
        self.states: list[tuple] = []
        patches = [
            mock.patch.object(ef_mod, "FOUND_UPGRADES_FILE", self.dir / "found_upgrades.txt"),
            mock.patch.object(ef_mod, "ArtistActivityTracker", lambda: mock.Mock()),
        ]
        self.stubs = {}
        for name in ("SpotifySearch", "SoundCloudSearch", "HypedditSearch", "BeatportSearch",
                     "BandcampSearch", "HardtunesSearch", "BlackreaperSearch"):
            stub = type(name, (_Nothing,), {})
            self.stubs[name] = stub
            patches.append(mock.patch.object(ef_mod, name, stub))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def finder(self, off=()):
        f = ExtendedFinder.__new__(ExtendedFinder)
        f._log = lambda msg, track="": self.logs.append(msg)
        f._upgrade_cb = lambda _line: None
        f._stop_event = threading.Event()
        f._file_lock, f._no_replacement_lock = threading.Lock(), threading.Lock()
        f._found_lock, f._playlist_lock = threading.Lock(), threading.Lock()
        f._found_ids, f._library_dup_ids = set(), {}
        f._track_removed_cb = f._track_inserted_cb = None
        f._track_state_cb = lambda tid, state, label: self.states.append((tid, state, label))
        f._remove_on_found = True
        f._save_no_match = True
        f._beatport_auth = None
        for src in ALL:
            setattr(f, f"_{src}_active", src not in off)
        f._load_skip_list()
        return f

    def run_track(self, f):
        return f._process_track(mock.Mock(), "PL", dict(TRACK), 1, 1)


class TestFinderRegel(_FinderBase):
    def test_satz_deckt_alle_aktiven_quellen_wird_uebersprungen(self):
        """extended_finder.py:917, MITTEL — Gegenprobe: jede aktive Quelle steht
        im Satz -> kein Suchlauf, Eintrag unveraendert. Umgestellt 02.12.2026:
        mit aktuellem Stand (ohne ihn wird der Eintrag neu gesucht)."""
        self.write(f"TID1\tsources=spotify,soundcloud,hypeddit\tdate=2026-11-30\tstand={SL}")
        result = self.run_track(self.finder(off=("beatport", "bandcamp", "hardtunes", "blackreaper")))
        self.assertEqual(result, "skipped")
        self.assertEqual(_Nothing.created, [])
        self.assertEqual(self.lines(), [f"TID1\tsources=spotify,soundcloud,hypeddit\tdate=2026-11-30\tstand={SL}"])

    def test_altbestand_wird_neu_gesucht(self):
        """extended_finder.py:961, HOCH — umgestellt 02.12.2026 (Suchstand
        der Skip-Liste; vorher test_altbestand_wird_wie_bisher_uebersprungen):
        Altbestand (nur ID) galt als mit allen Quellen gesucht und lief nie mit
        der korrigierten Fundlogik. Jetzt: Suche mit allen aktiven Quellen,
        danach Zeile mit genau diesen Quellen und aktuellem Stand."""
        self.write("TID1")
        result = self.run_track(self.finder())
        self.assertEqual(result, "not_found")
        self.assertIn("BeatportSearch", _Nothing.created)
        self.assertIn("BlackreaperSearch", _Nothing.created)
        self.assertEqual(self.lines(), [
            "TID1\tsources=spotify,soundcloud,hypeddit,beatport,bandcamp,hardtunes,blackreaper"
            f"\tdate=2026-12-01\tstand={SL}",
        ])

    def test_neu_aktive_quelle_sucht_nach_und_vereinigt(self):
        """extended_finder.py:917, HOCH — ein Track, der ohne Beatport gesucht
        wurde, wurde nie mit Beatport nachgesucht. Jetzt: Nachsuche, EINE
        Logzeile nennt die fehlende Quelle, danach Vereinigung + neues Datum.
        Umgestellt 02.12.2026: Vereinigung nur bei aktuellem Stand."""
        self.write(f"TID1\tsources=spotify,soundcloud\tdate=2026-11-01\tx=1\tstand={SL}")
        result = self.run_track(self.finder(off=("hypeddit", "bandcamp", "hardtunes", "blackreaper")))
        self.assertEqual(result, "not_found")
        self.assertIn("BeatportSearch", _Nothing.created)
        hits = [m for m in self.logs if "Beatport" in m and "STEP" not in m]
        self.assertEqual(len(hits), 1, self.logs)
        self.assertEqual(self.lines(), [f"TID1\tsources=spotify,soundcloud,beatport\tdate=2026-12-01\tx=1\tstand={SL}"])

    def test_unvollstaendige_nachsuche_aendert_den_eintrag_nicht(self):
        """extended_finder.py:1151, MITTEL — schlaegt die Nachsuche fehl,
        bleibt der Eintrag wie er war."""
        self.write("TID1\tsources=spotify\tdate=2026-11-01")
        self.stubs["BeatportSearch"].errored_flag = True
        result = self.run_track(self.finder(off=("soundcloud", "hypeddit", "bandcamp", "hardtunes", "blackreaper")))
        self.assertEqual(result, "error")
        self.assertEqual(self.lines(), ["TID1\tsources=spotify\tdate=2026-11-01"])

    def test_neuer_nicht_fund_mit_satz_der_aktiven_quellen(self):
        """extended_finder.py:1164, MITTEL — der Eintrag nennt genau die
        aktiven Quellen (umgestellt 02.12.2026: und den aktuellen Stand)."""
        result = self.run_track(self.finder(off=("beatport", "blackreaper")))
        self.assertEqual(result, "not_found")
        self.assertEqual(self.lines(), [
            f"TID1\tsources=spotify,soundcloud,hypeddit,bandcamp,hardtunes\tdate=2026-12-01\tstand={SL}",
        ])
        f2 = self.finder(off=("beatport", "blackreaper"))
        self.assertEqual(f2._no_replacement_sources["TID1"],
                         frozenset({"spotify", "soundcloud", "hypeddit", "bandcamp", "hardtunes"}))

    def test_fund_bei_nachsuche_nimmt_den_alten_eintrag_aus_der_skip_liste(self):
        """Gegenpruefung 01.12.2026 (extended_finder.py:1140). Root-Cause:
        fand die Nachsuche ueber eine neu aktive Quelle doch einen Ersatz, blieb
        der alte Eintrag "ohne Ersatz" stehen — die Kachel trug "Skip- &
        Fund-Liste", und der Listen-Dialog fuehrte einen gefundenen Track
        weiter als "ohne Ersatz". Andere Eintraege bleiben unberuehrt."""
        self.write("TID1\tsources=spotify,soundcloud\tdate=2026-11-01", "TID2\tsources=spotify\tx=1")
        self.stubs["BeatportSearch"].find_upgrade = lambda *_a, **_k: ("https://www.beatport.com/track/x/1", 400)
        f = self.finder(off=("hypeddit", "bandcamp", "hardtunes", "blackreaper"))
        f._link_queue = []
        result = self.run_track(f)
        self.assertEqual(result, "found")
        self.assertEqual(self.lines(), ["TID2\tsources=spotify\tx=1"])
        self.assertNotIn("TID1", f._no_replacement_ids)
        self.assertNotIn("TID1", f._no_replacement_sources)
        self.assertIn("TID1", skip_list.load_found_ids())

    def test_fund_ohne_vermerk_laesst_den_skip_eintrag_stehen(self):
        """Waechter: scheitert das Entfernen aus der Playlist, wird der Fund
        nicht vermerkt (Audit 30.11.2026) — dann bleibt auch der
        Skip-Eintrag, wie er war."""
        self.write("TID1\tsources=spotify,soundcloud\tdate=2026-11-01")
        self.stubs["BeatportSearch"].find_upgrade = lambda *_a, **_k: ("https://www.beatport.com/track/x/1", 400)
        f = self.finder(off=("hypeddit", "bandcamp", "hardtunes", "blackreaper"))
        f._link_queue = []
        f._remove_track_from_playlist = lambda *_a, **_k: False
        self.run_track(f)
        self.assertEqual(self.lines(), ["TID1\tsources=spotify,soundcloud\tdate=2026-11-01"])
        self.assertEqual(skip_list.load_found_ids(), [])

    def test_dublette_im_lauf_schreibt_einmal(self):
        """extended_finder.py:1162 — derselbe Track zweimal in der
        Playlist: der zweite Nicht-Fund schreibt nichts mehr."""
        f = self.finder()
        self.run_track(f)
        with mock.patch.object(skip_list, "record_skip_search") as rec:
            self.run_track(f)
        rec.assert_not_called()


class _Cfg:
    def __init__(self, extra):
        self._d = {"playlist_url": "", "spotify_client_id": "", "spotify_client_secret": "",
                   "spotify_redirect_uri": ""}
        self._d.update(extra)

    def __getitem__(self, key):
        return self._d.get(key, "")

    def get(self, key, default=None):
        return self._d.get(key, default)


class TestBeatportOhneZugangsdaten(_FinderBase):
    def test_kommt_ohne_beatport_in_die_liste_und_wird_spaeter_nachgesucht(self):
        """extended_finder.py:152, MITTEL — der Sonderweg 'Suche unvollstaendig
        (Beatport ohne Zugangsdaten) — NICHT in Skip-Liste' suchte jeden
        Nicht-Fund in JEDEM Lauf erneut durch alle Quellen. Jetzt traegt die
        Regel ihn: Eintrag OHNE Beatport, Nachsuche sobald Beatport aktiv ist."""
        with mock.patch.object(ef_mod, "Config", return_value=_Cfg({"beatport_username": ""})):
            real = ExtendedFinder(log=lambda msg, track="": self.logs.append(msg))
        self.assertFalse(real._beatport_active)
        self.assertNotIn("beatport", real._active_sources())
        f = self.finder(off=("beatport",))
        self.assertEqual(self.run_track(f), "not_found")
        self.assertFalse(any("unvollständig" in m for m in self.logs), self.logs)
        self.assertEqual(skip_list.load_skip_entries()["TID1"].sources,
                         frozenset(ALL) - {"beatport"})
        # Spaeter mit Zugangsdaten: Beatport sucht nach.
        _Nothing.created = []
        self.assertEqual(self.run_track(self.finder()), "not_found")
        self.assertEqual(_Nothing.created.count("BeatportSearch"), 1)
        self.assertEqual(skip_list.load_skip_entries()["TID1"].sources, frozenset(ALL))


# ---------------------------------------------------------------------------
# GUI: Dialog-Tooltip, Reset der Finder-Seite
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TestGui(_TmpSkipFile):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dialog_tooltip_zeigt_quellen_und_datum(self):
        """skip_list_dialog.py:229 — der Dialog zeigte nicht, mit
        welchen Quellen ein Track gesucht wurde; jetzt im Zeilen-Tooltip."""
        import musicautomate.gui.widgets.skip_list_dialog as sld
        self.write("A\tsources=spotify,beatport\tdate=2026-11-30", "B")
        with mock.patch.object(sld, "_ResolveRunnable"), \
             mock.patch.object(sld.QThreadPool, "start", lambda *_a, **_k: None):
            dlg = sld.SkipListDialog(list_key="skip")
        self.addCleanup(lambda: (dlg.deleteLater(), self.app.processEvents()))
        dlg._on_resolved(dlg._gen, [{"id": "A", "title": "Eins", "artist": "X"},
                                    {"id": "B", "title": "Zwei", "artist": "Y"}])
        tip_a = dlg._table.item(0, dlg._table.COL_TITLE).toolTip()
        self.assertIn("Spotify", tip_a)
        self.assertIn("Beatport", tip_a)
        self.assertIn("2026-11-30", tip_a)
        tip_b = dlg._table.item(1, dlg._table.COL_TITLE).toolTip()
        # Umgestellt 02.12.2026 (Suchstand der Skip-Liste): Altbestand ist nicht
        # mehr "mit allen Quellen gesucht", sondern wird neu gesucht.
        self.assertNotIn("allen Quellen", tip_b)
        self.assertIn("Wird im nächsten Lauf neu gesucht", tip_b)

    def test_dialog_fragt_die_liste_zur_laufzeit_ueber_das_modul(self):
        """Gegenpruefung 01.12.2026 (gui/widgets/skip_list_dialog.py:35,
        nur Tests betroffen). Root-Cause: der Dialog band load_skip_entries
        beim Import an seinen eigenen Namen — wurde er zum ersten Mal geladen,
        waehrend ein anderer Test skip_list.load_skip_entries ersetzt hatte,
        blieb die Attrappe fuer immer an ihm haengen (Fehlschlag je nach
        Reihenfolge der Testdateien). Jetzt fragt er das Modul beim Aufruf."""
        import musicautomate.gui.widgets.skip_list_dialog as sld
        self.write("A")
        fake = {"A": skip_list.SkipEntry("A", frozenset({"hardtunes"}), "2026-10-10")}
        with mock.patch.object(sld, "_ResolveRunnable"), \
             mock.patch.object(sld.QThreadPool, "start", lambda *_a, **_k: None), \
             mock.patch.object(skip_list, "load_skip_entries", lambda: fake):
            dlg = sld.SkipListDialog(list_key="skip")
        self.addCleanup(lambda: (dlg.deleteLater(), self.app.processEvents()))
        dlg._on_resolved(dlg._gen, [{"id": "A", "title": "Eins", "artist": "X"}])
        tip = dlg._table.item(0, dlg._table.COL_TITLE).toolTip()
        self.assertIn("Hardtunes", tip)
        self.assertIn("2026-10-10", tip)

    def _remove_mit_worker_dazwischen(self, list_key, loader_name, worker):
        """Entfernt 'A' im Dialog; zwischen Laden und Neuschreiben laeuft der
        Finder-Worker (`worker`) in einem zweiten Thread an."""
        import musicautomate.gui.widgets.skip_list_dialog as sld
        with mock.patch.object(sld, "_ResolveRunnable"), \
             mock.patch.object(sld.QThreadPool, "start", lambda *_a, **_k: None):
            dlg = sld.SkipListDialog(list_key=list_key)
        self.addCleanup(lambda: (dlg.deleteLater(), self.app.processEvents()))
        dlg._on_resolved(dlg._gen, [{"id": "A", "title": "Eins", "artist": "X"},
                                    {"id": "B", "title": "Zwei", "artist": "Y"}])
        dlg._table.selectRow(0)
        real_load = getattr(sld, loader_name)
        threads = []

        def load_then_worker():
            ids = real_load()
            if threads:  # nur beim Entfernen, nicht beim Neuladen danach
                return ids
            th = threading.Thread(target=worker)
            th.start()
            th.join(0.3)        # ohne Lock-Griff im Dialog ist der Worker hier fertig
            threads.append(th)
            return ids

        with mock.patch.object(sld, loader_name, load_then_worker), \
             mock.patch.object(sld.QThreadPool, "start", lambda *_a, **_k: None):
            dlg._remove_selected()
        for th in threads:
            th.join(5)

    def test_entfernen_verliert_keinen_parallelen_nicht_fund(self):
        """skip_list_dialog.py:289-290 (_remove_selected), MITTEL — Lesen
        (load_skip_ids) und Neuschreiben (rewrite_skip_ids) lagen in zwei
        getrennten Lock-Griffen. Haengte der Finder-Worker dazwischen einen
        neuen Nicht-Fund an (record_skip_search), schrieb der Dialog ihn mit
        dem veralteten Stand weg (Lost Update) — der Track wurde im naechsten
        Lauf erneut gesucht."""
        self.write("A\tsources=spotify", "B\tsources=beatport")
        self._remove_mit_worker_dazwischen(
            "skip", "load_skip_ids",
            lambda: skip_list.record_skip_search("N1", {"spotify"}))
        self.assertEqual(self.lines(), ["B\tsources=beatport",       # umgestellt 02.12.2026: mit Stand
                                        f"N1\tsources=spotify\tdate=2026-12-01\tstand={SL}"])

    def test_entfernen_verliert_keinen_parallelen_fund(self):
        """skip_list_dialog.py:289-290 (_remove_selected), MITTEL — dieselbe
        Luecke fuer die Fund-Liste: ein append_found_id des Workers zwischen
        load_found_ids und rewrite_found_ids ging verloren (der Fund wuerde
        erneut gemeldet)."""
        found = self.dir / "found_track_ids.txt"
        found.write_text("A\nB\n", encoding="utf-8")
        self._remove_mit_worker_dazwischen(
            "found", "load_found_ids", lambda: skip_list.append_found_id("F1"))
        self.assertEqual(found.read_text(encoding="utf-8").splitlines(), ["B", "F1"])

    def test_reset_geht_ueber_skip_list(self):
        """finder_page.py:538 — der Reset leerte den Pfad aus
        config direkt, an skip_list vorbei."""
        from musicautomate.gui.pages.finder_page import FinderPage
        self.write("A\tsources=spotify")
        page = FinderPage()
        self.addCleanup(lambda: (page.deleteLater(), self.app.processEvents()))
        page._reset_skip_list()
        self.assertEqual(self.file.read_text(encoding="utf-8"), "")


if __name__ == "__main__":
    unittest.main()
