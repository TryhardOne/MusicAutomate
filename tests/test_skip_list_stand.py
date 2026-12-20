"""Skip-Liste mit Suchstand (02.12.2026).

Anlass: 30 Tage Wartezeit bis zur naechsten Suche sind zu lang, veraltete
Eintraege sollen sofort neu gesucht werden. Die Skip-Liste wurde mit der alten
Fundlogik gefuellt (vor dem Umbau vom 02.12.2026: Bandcamp lief seit dem
21.11. praktisch nur ueber einen Ersatzweg, der Titelvergleich verpasste
u. a. "Album Version"/"Video Edit"-Quellen) —
viele Tracks stehen zu Unrecht darauf und wurden nie wieder gesucht.

Neues Feld ``stand=<N>`` je Eintrag; ``skip_list.SEARCH_LOGIC`` ist der Stand
der heutigen Fundlogik. Ein Eintrag ohne ``stand=`` (auch eine reine ID-Zeile)
oder mit kleinerem Stand gilt als mit KEINER Quelle gesucht: der naechste Lauf
sucht ihn mit allen aktiven Quellen neu und schreibt danach genau diese
Quellen (ersetzt, nicht vereinigt) mit dem aktuellen Stand.
"""

import os
import threading
import pathlib
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from musicautomate.core import extended_finder as ef_mod
from musicautomate.core import skip_list
from musicautomate.core.extended_finder import ExtendedFinder
from tests.test_skip_list_sources import ALL, TRACK, _FinderBase, _Nothing, _TmpSkipFile

try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False

# getattr: vor der Umsetzung fehlt die Konstante — die Tests sollen einzeln
# scheitern, nicht schon beim Import.
SL = getattr(skip_list, "SEARCH_LOGIC", 1)
ALL_SOURCES = "sources=spotify,soundcloud,hypeddit,beatport,bandcamp,hardtunes,blackreaper"
HINT_RUN = "älteren Suchlogik"          # Start- und Track-Zeile des Finders
HINT_DIALOG = "Wird im nächsten Lauf neu gesucht"


# ---------------------------------------------------------------------------
# core/skip_list.py: Lesen
# ---------------------------------------------------------------------------

class TestStandLesen(_TmpSkipFile):
    def test_search_logic_ist_positive_ganzzahl(self):
        """core/skip_list.py (neu), MITTEL — ohne Konstante gibt es keinen
        Stand, gegen den ein Eintrag als veraltet gelten koennte."""
        self.assertIs(type(skip_list.SEARCH_LOGIC), int)
        self.assertGreaterEqual(skip_list.SEARCH_LOGIC, 1)

    def test_stand_fehlt_null_aktuell_muell_doppelt_leerzeichen(self):
        """core/skip_list.py:_parse_entry, HOCH — der Leser kannte kein
        stand=-Feld; eine mit der alten Fundlogik gesuchte Zeile war von einer
        aktuellen nicht zu unterscheiden. Ohne/unlesbarer Stand -> None,
        doppelt -> das erste Feld gilt (wie sources=/date=), Leerraum um Name
        und Wert einer von Hand bearbeiteten Datei wird ignoriert."""
        self.write(
            "A",
            "B\tsources=spotify\tdate=2026-11-30",
            "C\tsources=spotify\tstand=0",
            f"D\tsources=spotify\tstand={SL}",
            "E\tsources=spotify\tstand=abc",
            "F\tsources=spotify\tstand=",
            f"G\tsources=spotify\tstand={SL}\tstand=0",
            f"H\tsources=spotify\tstand=0\tstand={SL}",
            f"I\tstand = {SL} \tsources=spotify",
            "J\tsources=spotify\tstand=-1",
            "K\tsources=spotify\tstand=1.5",
        )
        entries = skip_list.load_skip_entries()
        self.assertEqual({tid: e.stand for tid, e in entries.items()}, {
            "A": None, "B": None, "C": 0, "D": SL, "E": None, "F": None,
            "G": SL, "H": 0, "I": SL, "J": None, "K": None,
        })
        self.assertEqual({tid for tid, e in entries.items() if e.outdated},
                         {"A", "B", "C", "E", "F", "H", "J", "K"})
        self.assertEqual(entries["I"].sources, frozenset({"spotify"}))

    def test_veralteter_eintrag_deckt_keine_quelle(self):
        """core/skip_list.py:SkipEntry.missing, HOCH — eine reine ID-Zeile galt
        als mit ALLEN Quellen gesucht und ein Satz aus alter Logik als gueltig:
        der Track wurde nie mit der korrigierten Fundlogik gesucht."""
        self.write("A", "B\tsources=spotify,beatport\tdate=2026-11-30",
                   "C\tsources=spotify,beatport\tstand=0",
                   f"D\tsources=spotify,beatport\tstand={SL}")
        entries = skip_list.load_skip_entries()
        for tid in "ABC":
            self.assertFalse(entries[tid].covers({"spotify"}), tid)
            self.assertEqual(entries[tid].missing({"spotify", "beatport"}),
                             frozenset({"spotify", "beatport"}), tid)
        self.assertTrue(entries["D"].covers({"spotify", "beatport"}))
        self.assertEqual(entries["D"].missing(ALL), frozenset(ALL) - {"spotify", "beatport"})

    def test_aktueller_stand_ohne_quellenfeld_gilt_als_ungesucht(self):
        """core/skip_list.py:SkipEntry.missing — eine von Hand
        gekuerzte Zeile 'ID<TAB>stand=N' nennt keine Quelle; sie darf nicht
        wie der fruehere Altbestand alles decken."""
        self.write(f"X\tstand={SL}")
        entry = skip_list.load_skip_entries()["X"]
        self.assertFalse(entry.outdated)
        self.assertEqual(entry.missing({"spotify"}), frozenset({"spotify"}))

    def test_neuerer_stand_gilt_als_aktuell(self):
        """core/skip_list.py:SkipEntry.outdated — eine Zeile aus einer
        neueren Programmversion (hoeherer Stand) wird nicht mit der aelteren
        Logik nachgesucht (Praezision vor Recall)."""
        self.write(f"N\tsources=spotify\tstand={SL + 1}")
        entry = skip_list.load_skip_entries()["N"]
        self.assertFalse(entry.outdated)
        self.assertTrue(entry.covers({"spotify"}))

    def test_erhoehter_stand_macht_alle_eintraege_veraltet(self):
        """core/skip_list.py:SEARCH_LOGIC, HOCH — wer die Fundlogik aendert und
        den Stand erhoeht, laesst damit jeden Eintrag im naechsten Lauf neu
        suchen; der Vergleich liest die Konstante zur Laufzeit."""
        self.write(f"D\tsources=spotify\tstand={SL}")
        with mock.patch.object(skip_list, "SEARCH_LOGIC", SL + 1):
            entry = skip_list.load_skip_entries()["D"]
            self.assertTrue(entry.outdated)
            self.assertFalse(entry.covers({"spotify"}))


# ---------------------------------------------------------------------------
# core/skip_list.py: Schreiben (record_skip_search)
# ---------------------------------------------------------------------------

class TestStandSchreiben(_TmpSkipFile):
    def test_veraltete_quellen_werden_ersetzt_nicht_vereinigt(self):
        """core/skip_list.py:record_skip_search, HOCH — der Satz eines
        veralteten Eintrags wurde mit der neuen Suche vereinigt; die alten
        Quellen (alte Logik) zaehlten weiter, ein spaeter abgeschalteter Shop
        wuerde nie neu gesucht. Jetzt: genau die gesuchten Quellen + Stand;
        unbekannte Felder und andere Zeilen bleiben."""
        self.write("V\tfoo=bar\tsources=spotify,soundcloud\tdate=2026-01-01\tzz",
                   f"W\tsources=beatport\tstand={SL}")
        skip_list.record_skip_search("V", {"beatport"})
        self.assertEqual(self.lines(), [
            f"V\tfoo=bar\tsources=beatport\tdate=2026-12-01\tzz\tstand={SL}",
            f"W\tsources=beatport\tstand={SL}",
        ])
        entry = skip_list.load_skip_entries()["V"]
        self.assertFalse(entry.outdated)
        self.assertEqual(entry.sources, frozenset({"beatport"}))

    def test_altes_stand_feld_wird_an_ort_und_stelle_ersetzt(self):
        """core/skip_list.py:record_skip_search, MITTEL — das vorhandene
        stand=-Feld bekommt den neuen Wert an seiner Stelle (kein zweites
        Feld, das beim Lesen verloren ginge)."""
        self.write("V\tstand=0\tsources=spotify,hypeddit\tdate=2026-01-01")
        skip_list.record_skip_search("V", {"soundcloud"})
        self.assertEqual(self.lines(), [f"V\tstand={SL}\tsources=soundcloud\tdate=2026-12-01"])

    def test_veraltet_und_schon_gedeckt_wird_trotzdem_geschrieben(self):
        """core/skip_list.py:record_skip_search, HOCH — 'Satz deckt schon
        alles -> kein Schreiben' galt auch fuer veraltete Eintraege: nach der
        Neusuche bliebe der alte Stand stehen und der Track liefe in JEDEM
        Lauf erneut."""
        self.write("V\tsources=spotify,beatport\tdate=2026-11-30")
        skip_list.record_skip_search("V", {"spotify"})
        self.assertEqual(self.lines(), [f"V\tsources=spotify\tdate=2026-12-01\tstand={SL}"])

    def test_doppeltes_und_von_hand_bearbeitetes_stand_feld(self):
        """core/skip_list.py:record_skip_search — 'stand = 0' (von
        Hand) wird als Stand-Feld erkannt und ersetzt; ein doppeltes Feld
        dahinter bleibt stehen, gelesen wird das erste."""
        self.write("V\tsources = spotify\tstand = 0\tstand=7")
        skip_list.record_skip_search("V", {"beatport"})
        self.assertEqual(self.lines(), [f"V\tsources=beatport\tstand={SL}\tstand=7\tdate=2026-12-01"])
        entry = skip_list.load_skip_entries()["V"]
        self.assertEqual(entry.stand, SL)
        self.assertEqual(entry.sources, frozenset({"beatport"}))

    def test_aktueller_eintrag_wird_vereinigt(self):
        """core/skip_list.py:record_skip_search, MITTEL — bei aktuellem Stand
        bleibt es bei der Vereinigung wie seit dem 01.12."""
        self.write(f"C\tsources=spotify\tdate=2026-11-01\tstand={SL}\tx=1")
        skip_list.record_skip_search("C", {"beatport"})
        self.assertEqual(self.lines(), [f"C\tsources=spotify,beatport\tdate=2026-12-01\tstand={SL}\tx=1"])

    def test_aktuell_und_gedeckt_schreibt_nicht(self):
        """core/skip_list.py:record_skip_search — aktueller Stand,
        Satz deckt alles: kein Neuschreiben."""
        self.write(f"C\tsources=spotify,beatport\tdate=2026-11-01\tstand={SL}")
        with mock.patch.object(skip_list.os, "replace") as replace:
            skip_list.record_skip_search("C", {"spotify"})
        replace.assert_not_called()
        self.assertEqual(self.lines(), [f"C\tsources=spotify,beatport\tdate=2026-11-01\tstand={SL}"])

    def test_neuerer_stand_wird_bei_vereinigung_auf_den_eigenen_gesetzt(self):
        """core/skip_list.py:record_skip_search — schreibt eine
        aeltere Logik eine neue Quelle dazu, traegt die Zeile danach ihren
        (kleineren) Stand; die neuere Version sucht sie dann neu."""
        self.write(f"N\tsources=spotify\tstand={SL + 1}")
        skip_list.record_skip_search("N", {"beatport"})
        self.assertEqual(self.lines(), [f"N\tsources=spotify,beatport\tstand={SL}\tdate=2026-12-01"])

    def test_leerer_quellen_satz_laesst_veralteten_eintrag_stehen(self):
        """core/skip_list.py:record_skip_search — ohne eine einzige
        Quelle ist nichts gesucht; der alte Stand bleibt."""
        self.write("V\tsources=spotify")
        with mock.patch.object(skip_list.os, "replace") as replace:
            skip_list.record_skip_search("V", ())
        replace.assert_not_called()
        self.assertEqual(self.lines(), ["V\tsources=spotify"])

    def test_ersetzen_ist_atomar_und_haelt_das_lock(self):
        """core/skip_list.py:record_skip_search, MITTEL — auch der Ersetz-Weg
        schreibt unter dem prozessweiten Lock und atomar."""
        self.write("V\tsources=spotify", "W")
        seen = []

        def spy(*a):
            seen.append(skip_list._LOCK._is_owned())
            raise OSError("boom")

        with mock.patch.object(skip_list.os, "replace", spy):
            with self.assertRaises(OSError):
                skip_list.record_skip_search("V", {"beatport"})
        self.assertEqual(seen, [True])
        self.assertEqual(self.lines(), ["V\tsources=spotify", "W"])

    def test_bom_am_dateianfang_gehoert_nicht_zur_id(self):
        """core/skip_list.py:115 (_read_lines_unlocked), MITTEL — gelesen mit
        encoding="utf-8": ein UTF-8-BOM am Dateianfang (von Hand mit einem
        Editor gespeichert) wurde Teil der ersten ID ('\\ufeffA'). Skip-Liste:
        der Eintrag traf nie die echte ID; Fund-Liste: derselbe Fund wurde in
        jedem Lauf erneut gemeldet. Lesen mit utf-8-sig wie
        core/autocue_bridge.py:496."""
        self.file.write_bytes(f"\ufeffA\tsources=spotify\tstand={SL}\nB\n".encode("utf-8"))
        self.assertEqual(skip_list.load_skip_ids(), ["A", "B"])
        entries = skip_list.load_skip_entries()
        self.assertEqual(list(entries), ["A", "B"])
        self.assertFalse(entries["A"].outdated)
        (self.dir / "found_track_ids.txt").write_bytes("\ufeffF1\nF2\n".encode("utf-8"))
        self.assertEqual(skip_list.load_found_id_set(), {"F1", "F2"})
        self.assertTrue(skip_list.remove_list_id("skip", "A"))
        self.assertEqual(self.file.read_bytes(), b"B\n")

    def test_entfernen_und_neuschreiben_behalten_den_stand(self):
        """Waechter (core/skip_list.py:remove_list_id/rewrite_skip_ids) —
        Klick auf einen Track und Entfernen im Dialog lassen das stand=-Feld
        der uebrigen Zeilen stehen."""
        self.write(f"A\tsources=spotify\tstand={SL}", "B\tsources=beatport\tstand=0\tdate=2026-11-30", "C")
        self.assertTrue(skip_list.remove_list_id("skip", "C"))
        skip_list.rewrite_skip_ids(["B", "A"])
        self.assertEqual(self.lines(), ["B\tsources=beatport\tstand=0\tdate=2026-11-30",
                                        f"A\tsources=spotify\tstand={SL}"])


# ---------------------------------------------------------------------------
# core/extended_finder.py: Ueberspringen, Neusuche, Schreiben
# ---------------------------------------------------------------------------

class TestFinderStand(_FinderBase):
    def hint_lines(self):
        return [m for m in self.logs if HINT_RUN in m]

    def test_veralteter_eintrag_wird_mit_den_aktiven_quellen_neu_gesucht_und_ersetzt(self):
        """core/extended_finder.py:961, HOCH — ein Eintrag aus alter Logik mit
        allen Quellen wurde uebersprungen. Jetzt: Neusuche mit den aktiven
        Quellen, eine eigene Logzeile statt 'Übersprungen (bereits ohne
        Ersatz)', danach genau die gesuchten Quellen mit aktuellem Stand."""
        self.write(f"TID1\t{ALL_SOURCES}\tdate=2026-11-20\tstand=0\tx=1")
        result = self.run_track(self.finder(off=("beatport", "blackreaper")))
        self.assertEqual(result, "not_found")
        self.assertIn("BandcampSearch", _Nothing.created)
        self.assertNotIn("BeatportSearch", _Nothing.created)
        self.assertEqual(len(self.hint_lines()), 1, self.logs)
        self.assertFalse(any("bereits ohne Ersatz" in m for m in self.logs), self.logs)
        self.assertFalse(any("noch nicht gesucht mit" in m for m in self.logs), self.logs)
        self.assertEqual(self.lines(), [
            f"TID1\tsources=spotify,soundcloud,hypeddit,bandcamp,hardtunes\tdate=2026-12-01\tstand={SL}\tx=1",
        ])

    def test_aktueller_eintrag_mit_allen_aktiven_quellen_wird_uebersprungen(self):
        """Waechter (core/extended_finder.py:961) — aktueller Stand, jede
        aktive Quelle im Satz: keine Suche, Eintrag unveraendert."""
        line = f"TID1\t{ALL_SOURCES}\tdate=2026-11-30\tstand={SL}"
        self.write(line)
        self.assertEqual(self.run_track(self.finder()), "skipped")
        self.assertEqual(_Nothing.created, [])
        self.assertEqual(self.hint_lines(), [])
        self.assertTrue(any("bereits ohne Ersatz" in m for m in self.logs), self.logs)
        self.assertEqual(self.lines(), [line])

    def test_dublette_nach_neusuche_wird_uebersprungen(self):
        """core/extended_finder.py:1220, MITTEL — nach der Neusuche ist der
        Eintrag auch im Speicher aktuell: die zweite Kopie desselben Tracks im
        selben Lauf sucht nicht noch einmal und schreibt nichts."""
        self.write("TID1")
        f = self.finder()
        self.assertEqual(self.run_track(f), "not_found")
        with mock.patch.object(skip_list, "record_skip_search") as rec:
            self.assertEqual(self.run_track(f), "skipped")
        rec.assert_not_called()
        self.assertEqual(len(self.hint_lines()), 1, self.logs)
        self.assertEqual(self.lines(), [f"TID1\t{ALL_SOURCES}\tdate=2026-12-01\tstand={SL}"])

    def test_unvollstaendige_neusuche_laesst_den_eintrag_veraltet(self):
        """core/extended_finder.py:1207, MITTEL — schlaegt die Neusuche fehl,
        bleibt die Zeile samt altem Stand stehen; dieselbe Finder-Instanz
        sucht beim naechsten Mal wieder."""
        line = "TID1\tsources=spotify\tdate=2026-11-01\tstand=0"
        self.write(line)
        self.stubs["BeatportSearch"].errored_flag = True
        f = self.finder()
        self.assertEqual(self.run_track(f), "error")
        self.assertEqual(self.run_track(f), "error")
        self.assertEqual(_Nothing.created.count("BeatportSearch"), 2)
        self.assertEqual(self.lines(), [line])

    def test_stop_waehrend_der_neusuche_laesst_den_eintrag_stehen(self):
        """core/extended_finder.py:1197, MITTEL — Stop mitten in der Neusuche:
        kein Schreiben, alter Stand bleibt."""
        self.write("TID1\tstand=0")
        f = self.finder()

        def stop(*_a, **_k):
            f._stop_event.set()
            return None

        self.stubs["SpotifySearch"].find_upgrade = stop
        with self.assertRaises(KeyboardInterrupt):
            self.run_track(f)
        self.assertEqual(self.lines(), ["TID1\tstand=0"])

    def test_nicht_durchsuchbar_und_keine_quelle_lassen_den_eintrag_stehen(self):
        """core/extended_finder.py:980/1001 — ohne Suche (kein
        suchbarer Titel, keine Quelle aktiv) bleibt der veraltete Eintrag."""
        self.write("TID1")
        f = self.finder()
        track = dict(TRACK, name="?")
        self.assertEqual(f._process_track(mock.Mock(), "PL", track, 1, 1), "error")
        self.assertEqual(self.run_track(self.finder(off=ALL)), "skipped")
        self.assertEqual(self.lines(), ["TID1"])

    def test_bom_zeile_wird_neu_gesucht_und_an_ort_und_stelle_ersetzt(self):
        """core/skip_list.py:115 (_read_lines_unlocked), MITTEL — mit
        encoding="utf-8" gelesen blieb ein UTF-8-BOM an der ersten ID haengen
        ('\\ufeffTID1'). Die Neusuche traf diese Zeile nicht: record_skip_search
        haengte eine ZWEITE Zeile an, der Scheineintrag blieb dauerhaft
        veraltet (Startzeile und Dialog meldeten ihn in jedem Lauf). Jetzt:
        eine Zeile mit aktuellem Stand, der BOM faellt beim Neuschreiben weg."""
        self.file.write_bytes("\ufeffTID1\nTID2\n".encode("utf-8"))
        self.assertEqual(self.run_track(self.finder()), "not_found")
        self.assertEqual(self.file.read_bytes()[:3], b"TID")
        self.assertEqual(self.lines(), [f"TID1\t{ALL_SOURCES}\tdate=2026-12-01\tstand={SL}", "TID2"])
        self.assertEqual([tid for tid, e in skip_list.load_skip_entries().items() if e.outdated], ["TID2"])

    def test_fund_bei_neusuche_nimmt_die_zeile_raus(self):
        """Waechter (core/extended_finder.py:1163) — Fund bei der Neusuche:
        Zeile weg, Track auf der Fund-Liste, andere Zeilen unberuehrt."""
        self.write("TID1\tsources=spotify\tstand=0", f"TID2\tsources=spotify\tstand={SL}")
        self.stubs["BeatportSearch"].find_upgrade = lambda *_a, **_k: ("https://www.beatport.com/track/x/1", 400)
        f = self.finder()
        f._link_queue = []
        self.assertEqual(self.run_track(f), "found")
        self.assertEqual(self.lines(), [f"TID2\tsources=spotify\tstand={SL}"])
        self.assertIn("TID1", skip_list.load_found_ids())


class _RunCfg:
    _D = {"playlist_url": "https://open.spotify.com/playlist/x", "spotify_client_id": "id",
          "spotify_client_secret": "sec", "spotify_redirect_uri": "http://127.0.0.1:8888/callback",
          "finder_beatport_active": False, "library_dedup_enabled": False, "finder_max_workers": 1}

    def __getitem__(self, key):
        return self._D.get(key, "")

    def get(self, key, default=None):
        return self._D.get(key, default)


class TestStartzeile(_TmpSkipFile):
    def run_logs(self, ids=None, library=None, sources_off=False):
        """Logzeilen mit dem Startzeilen-Text; ids = Track-IDs der Playlist
        (Standard: nur TRACK); library = {ID: Treffer} des Library-Abgleichs;
        sources_off = keine Quelle aktiv."""
        logs: list[str] = []
        tracks = [dict(TRACK, id=i) for i in ids] if ids is not None else [dict(TRACK)]
        with mock.patch.object(ef_mod, "Config", return_value=_RunCfg()):
            finder = ExtendedFinder(log=lambda msg, track="": logs.append(msg))
        if library is not None:
            finder._library_dedup_enabled = True
            finder._library_dedup_remove = False
            finder._check_library_duplicates = lambda tr, cb=None: dict(library)
        if sources_off:
            for key in skip_list.SOURCE_KEYS:
                setattr(finder, f"_{key}_active", False)
        with mock.patch.object(finder, "_create_spotify", return_value=mock.Mock()), \
             mock.patch.object(finder, "_fetch_playlist_tracks", return_value=tracks), \
             mock.patch.object(finder, "_process_track", return_value="skipped"), \
             mock.patch.object(ef_mod, "reset_selenium_slots", lambda **k: None), \
             mock.patch.object(ef_mod, "kill_all_active_drivers", lambda: 0):
            finder.run()
        return [m for m in logs if HINT_RUN in m]

    def test_startzeile_nennt_die_zahl_der_veralteten_eintraege(self):
        """core/extended_finder.py:283, MITTEL — der Lauf sagte nicht, dass
        Eintraege aus alter Logik neu gesucht werden. Jetzt EINE Zeile mit
        der Zahl (gezaehlt ueber die Skip-Liste, IDs einmal)."""
        self.write("A", "B\tsources=spotify\tdate=2026-11-30", f"C\tsources=spotify\tstand={SL}",
                   "D\tstand=0", "A", "E")
        hits = self.run_logs(["A", "B", "C", "D", "X"])
        self.assertEqual(len(hits), 1, hits)
        self.assertTrue(hits[0].startswith("3 "), hits)

    def test_startzeile_zaehlt_nur_tracks_die_wirklich_gesucht_werden(self):
        """Gegenpruefung 02.12.2026: die Zeile stand VOR dem
        Library-Abgleich und zaehlte auch Library-Treffer, Tracks der
        Fund-Liste und Laeufe ohne aktive Quelle mit — die werden nie neu
        gesucht, der Eintrag bleibt veraltet, die Zahl sank nie."""
        self.write("A", "B", "C")
        with mock.patch.object(skip_list, "load_found_id_set", return_value={"C"}):
            hits = self.run_logs(["A", "B", "C"], library={"A": {"filename": "a.mp3"}})
        self.assertEqual(len(hits), 1, hits)
        self.assertTrue(hits[0].startswith("1 "), hits)

    def test_ohne_aktive_quelle_keine_startzeile(self):
        self.write("A", "B")
        self.assertEqual(self.run_logs(["A", "B"], sources_off=True), [])

    def test_startzeile_zaehlt_nur_tracks_dieser_playlist(self):
        """Gegenpruefung 02.12.2026: gezaehlt ueber die ganze Skip-Liste
        blieb die Zahl fuer Tracks, die nicht mehr in der Playlist stehen
        (oder als Library-Treffer schon entfernt wurden), in jedem Lauf
        stehen und sank nie. Jetzt nur die veralteten Eintraege der Playlist."""
        self.write("A", "E", "F")
        self.assertEqual(self.run_logs(["X", "Y"]), [])
        hits = self.run_logs(["A", "X"])
        self.assertEqual(len(hits), 1, hits)
        self.assertTrue(hits[0].startswith("1 "), hits)

    def test_ohne_veraltete_eintraege_keine_startzeile(self):
        """core/extended_finder.py:283 — Gegenprobe."""
        self.write(f"C\tsources=spotify\tstand={SL}")
        self.assertEqual(self.run_logs(), [])

    def test_bom_am_dateianfang_zaehlt_keinen_scheineintrag(self):
        """core/skip_list.py:115 (_read_lines_unlocked) mit
        core/extended_finder.py:290, MITTEL — die Datei wurde mit
        encoding="utf-8" gelesen; ein UTF-8-BOM (Datei von Hand mit einem
        Editor gespeichert, der einen BOM schreibt) blieb an der ersten ID
        haengen. Der Scheineintrag '\\ufeffC' traf nie die echte ID, bekam nie
        stand= und meldete in JEDEM Lauf einen veralteten Eintrag, obwohl alle
        echten Eintraege aktuell sind (Gegenpruefung 02.12.2026). Hier: reine
        ID-Zeile mit BOM, danach das Ergebnis der Neusuche geschrieben."""
        self.file.write_bytes("\ufeffC\n".encode("utf-8"))
        skip_list.record_skip_search("C", ALL)
        self.assertEqual(self.run_logs(), [])


# ---------------------------------------------------------------------------
# gui/widgets/skip_list_dialog.py
# ---------------------------------------------------------------------------

@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TestDialogStand(_TmpSkipFile):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, rows):
        import musicautomate.gui.widgets.skip_list_dialog as sld
        with mock.patch.object(sld, "_ResolveRunnable"), \
             mock.patch.object(sld.QThreadPool, "start", lambda *_a, **_k: None):
            dlg = sld.SkipListDialog(list_key="skip")
        self.addCleanup(lambda: (dlg.deleteLater(), self.app.processEvents()))
        dlg._on_resolved(dlg._gen, [{"id": tid, "title": tid.lower(), "artist": "X"} for tid in rows])
        return sld, dlg

    def tip(self, dlg, row):
        return dlg._table.item(row, dlg._table.COL_TITLE).toolTip()

    def test_tooltip_nennt_die_neusuche_bei_veraltetem_eintrag(self):
        """gui/widgets/skip_list_dialog.py:68 (skip_entry_tooltip), MITTEL —
        der Dialog nannte einen reinen ID-Eintrag 'Gesucht mit: allen
        Quellen' und zeigte nicht, dass ein Eintrag aus alter Logik neu
        gesucht wird."""
        self.write("A\tsources=spotify,beatport\tdate=2026-11-30", "B",
                   f"C\tsources=spotify\tdate=2026-12-01\tstand={SL}")
        _sld, dlg = self.dialog(["A", "B", "C"])
        tip_a, tip_b, tip_c = self.tip(dlg, 0), self.tip(dlg, 1), self.tip(dlg, 2)
        for part in ("Spotify", "Beatport", "2026-11-30", HINT_DIALOG):
            self.assertIn(part, tip_a)
        self.assertIn(HINT_DIALOG, tip_b)
        self.assertNotIn("allen Quellen", tip_b)
        self.assertIn("Spotify", tip_c)
        self.assertNotIn(HINT_DIALOG, tip_c)

    def test_entfernen_im_dialog_behaelt_den_stand_der_uebrigen(self):
        """Waechter (gui/widgets/skip_list_dialog.py:_remove_selected) —
        Entfernen per Knopf funktioniert weiter und laesst Felder samt Stand
        der uebrigen Zeilen stehen."""
        self.write("A\tsources=spotify\tstand=0", f"B\tsources=beatport\tdate=2026-11-30\tstand={SL}")
        sld, dlg = self.dialog(["A", "B"])
        dlg._table.selectRow(0)
        with mock.patch.object(sld.QThreadPool, "start", lambda *_a, **_k: None):
            dlg._remove_selected()
        self.assertTrue(dlg.was_modified())
        self.assertEqual(self.lines(), [f"B\tsources=beatport\tdate=2026-11-30\tstand={SL}"])


class AnhaengenOhneZeilenumbruchTests(unittest.TestCase):
    """core/skip_list.py record_skip_search / append_list_id (Anhaengen),
    Gegenpruefung 02.12.2026 (schon in v19): endete die Datei ohne
    Zeilenumbruch (von Hand im Windows-Editor gespeichert), klebte die neue
    Zeile an der letzten — 'stand=1NEUE_ID': beide Eintraege unlesbar."""

    def setUp(self):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.file = self.dir / "no_replacement_track_ids.txt"
        found = self.dir / "found_track_ids.txt"
        for name, value in (("NO_REPLACEMENT_FILE", self.file), ("FOUND_IDS_FILE", found)):
            patcher = mock.patch.object(skip_list, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.found = found

    def test_skip_eintrag_wird_auf_eigener_zeile_angehaengt(self):
        self.file.write_bytes(f"A\tsources=spotify\tstand={SL}".encode("utf-8"))
        skip_list.record_skip_search("B", ("spotify",))
        entries = skip_list.load_skip_entries()
        self.assertEqual(set(entries), {"A", "B"})
        self.assertEqual(entries["A"].sources, frozenset({"spotify"}))

    def test_fund_wird_auf_eigener_zeile_angehaengt(self):
        self.found.write_bytes(b"F1")
        skip_list.append_found_id("F2")
        self.assertEqual(skip_list.load_found_ids(), ["F1", "F2"])


if __name__ == "__main__":
    unittest.main()
