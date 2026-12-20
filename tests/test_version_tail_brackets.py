"""'Artist - Titel - X Version' wird 'Artist - Titel (X Version)' (02.12.2026).

Anlass (02.12.2026, Beispiel 'Charlotte de Witte, Avalon, GMS, Age of Acid -
The Portal - Techno Version.mp3'): ein solcher Track heisst richtig
"The Portal (Techno Version)"; das gilt generell fuer solche Formate.

Befund (der Dateiname ist projektweit die Wahrheit; der
Titel-Tag in Library und Serato folgt ihm, der falsche Name bleibt dauerhaft):
- core/downloader.py:1680 (_rename_files) und :1728 (_fix_title_tags): die
  Regex kannte nur library_index.MIX_SUFFIXES (Mix, Remix, Edit, Rework,
  Bootleg, Flip, Remastered, Remaster, Live). 'Version' war ausdruecklich
  ausgenommen (Kommentar bei library_index._EXTRA_MIX_TAIL_WORDS), ebenso VIP,
  Dub, Instrumental, Cut ... Ausserdem setzte sie nur EIN Segment in Klammern:
  'Titel - X Remix - Radio Edit' wurde 'Titel - X Remix (Radio Edit)'.
- core/genre_detector.py:552 (_normalize_filename, Scan ALLER Tracks des
  Quellordners) und gui/pages/genre_page.py:1400 (manuelles Umbenennen)
  bereinigten nur Leerzeichen vor '(' — eine Datei, die nicht ueber den
  Downloader kam (Beatport, SoundCloud, von Hand), blieb so liegen.
- gui/widgets/playlist_table.py:26 hielt eine 'bewusst parallele' eigene
  Wortliste fuer dieselbe Frage (ist das letzte Segment eine Fassung?).

Jetzt: EINE Funktion library_index.bracket_version_tail und EINE Wortliste
library_index.VERSION_TAIL_WORDS. MIX_SUFFIXES (Parsen der Library, split_mix)
bleibt wie es ist — siehe test_library_parsing_is_unchanged.

Lauf: python -m pytest tests/test_version_tail_brackets.py -q
"""

import os
import tempfile
import unittest
from pathlib import Path

import mutagen.id3

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from musicautomate.core import i18n
from musicautomate.core.i18n import t
from tests.test_downloader_immediate_remove import _Harness

LEITFALL = "Charlotte de Witte, Avalon, GMS, Age of Acid - The Portal - Techno Version"
LEITFALL_NEU = "Charlotte de Witte, Avalon, GMS, Age of Acid - The Portal (Techno Version)"

# Die Grundliste (02.12.2026) plus die Ergaenzungen (Schreib-
# varianten, und was playlist_table bisher zusaetzlich kannte).
GRUNDLISTE_WOERTER = (
    "Mix", "Remix", "Edit", "Version", "Rework", "Bootleg", "Flip", "VIP", "Dub",
    "Live", "Remaster", "Remastered", "Extended", "Instrumental", "Acapella",
    "A Cappella", "Refix", "Remake", "Remode", "Cut",
)
ERGAENZUNGEN = ("Acappella", "A Capella", "Mashup", "Mash-Up", "Mash Up", "Rerub", "Re-Edit", "Reedit")


def _bracket(name, **kwargs):
    from musicautomate.core.library_index import bracket_version_tail
    return bracket_version_tail(name, **kwargs)


# ----------------------------------------------------------------------
# Die zentrale Funktion
# ----------------------------------------------------------------------

class BracketVersionTailTests(unittest.TestCase):
    def test_leitfall(self):
        self.assertEqual(_bracket(LEITFALL), LEITFALL_NEU)

    def test_segment_mit_titelnummer_bleibt_stehen(self):
        """library_index.bracket_version_tail, Gegenpruefung 03.12.2026:
        Dateien im Album-Schema 'Artist - Album - NN Titel' wurden umbenannt,
        wenn der Titel auf ein Fassungswort endet — Titelnummer und Titel
        landeten in der Klammer ('Artist - Album (03 Dub)'). Eine Jahreszahl
        vorn ('2011 Remaster') ist keine Titelnummer."""
        for name in ("Artist - Album - 03 Dub", "Artist - The Remixes - 04 Title Remix",
                     "Artist - Live at Fabric - 01 Intro Mix", "Artist - Album - 7 Something Edit"):
            with self.subTest(name=name):
                self.assertEqual(_bracket(name), name)
        self.assertEqual(_bracket("Artist - Title - 2011 Remaster"), "Artist - Title (2011 Remaster)")
        self.assertEqual(_bracket("Artist - Title - 12\" Mix"), "Artist - Title (12\" Mix)")

    def test_doppelter_trenner_erzeugt_keine_klammer_mit_strich(self):
        """Gegenpruefung 03.12.2026: 'Artist - Title -  - Mix' wurde zu
        'Artist - Title (- Mix)'."""
        for name in ("Artist - Title -  - Mix", "Artist - Title - - Radio Edit"):
            with self.subTest(name=name):
                self.assertEqual(_bracket(name), name)

    def test_jedes_wort_der_liste(self):
        from musicautomate.core.library_index import VERSION_TAIL_WORDS
        for word in GRUNDLISTE_WOERTER + ERGAENZUNGEN:
            self.assertIn(word.casefold(), {w.casefold() for w in VERSION_TAIL_WORDS}, word)
            with self.subTest(word=word):
                self.assertEqual(_bracket(f"A - Titel - X {word}"), f"A - Titel (X {word})")
                self.assertEqual(_bracket(f"A - Titel - {word}"), f"A - Titel ({word})")

    def test_jahreszahl_oder_nummer_hinter_dem_wort(self):
        for tail in ("Remastered 2011", "Version 2", "VIP 2024", "Remix 2.0", "2011 Remaster"):
            with self.subTest(tail=tail):
                self.assertEqual(_bracket(f"A - Titel - {tail}"), f"A - Titel ({tail})")
        # Eine Zahl allein oder hinter einem anderen Wort ist keine Fassung.
        for tail in ("2011", "Part 2", "Vol. 3"):
            with self.subTest(tail=tail):
                self.assertEqual(_bracket(f"A - Titel - {tail}"), f"A - Titel - {tail}")

    def test_mehrere_segmente_von_hinten(self):
        self.assertEqual(_bracket("A - Titel - X Remix - Radio Edit"), "A - Titel (X Remix) (Radio Edit)")
        self.assertEqual(_bracket("A - Titel - Radio Edit - Remastered 2011"),
                         "A - Titel (Radio Edit) (Remastered 2011)")
        # Nur die Fassungen am Ende — ein Titel-Segment davor bleibt stehen.
        self.assertEqual(_bracket("A - Titel - Teil 2 - Extended Mix"), "A - Titel - Teil 2 (Extended Mix)")
        # 'Artist - Titel' bleibt immer uebrig, auch wenn der Titel selbst
        # wie eine Fassung aussieht.
        self.assertEqual(_bracket("A - Extended Mix - Radio Edit"), "A - Extended Mix (Radio Edit)")

    def test_nur_ein_trenner_bleibt_wie_er_ist(self):
        # Heutiger Schutz (Audit 2026-08-31): 'Ibiza Summer Mix' ist der TITEL.
        for name in ("Kalibra - Ibiza Summer Mix", "A - Techno Version", "Techno Version", ""):
            with self.subTest(name=name):
                self.assertEqual(_bracket(name), name)

    def test_gross_und_kleinschreibung_bleibt_wie_getippt(self):
        self.assertEqual(_bracket("charlotte de witte - the portal - techno version"),
                         "charlotte de witte - the portal (techno version)")
        self.assertEqual(_bracket("A - Titel - TECHNO VERSION"), "A - Titel (TECHNO VERSION)")

    def test_leerzeichen(self):
        self.assertEqual(_bracket("A - Titel -  Techno Version  "), "A - Titel (Techno Version)")
        self.assertEqual(_bracket("A - Titel  -  Techno Version"), "A - Titel (Techno Version)")
        # Ein Bindestrich ohne Leerzeichen ist kein Trenner.
        self.assertEqual(_bracket("A - Titel -Techno Version"), "A - Titel -Techno Version")
        self.assertEqual(_bracket("A - Titel-Techno Version"), "A - Titel-Techno Version")

    def test_schon_in_klammern_und_wiederholt_angewandt(self):
        for name in ("A - Titel (Techno Version)", "A - Titel (feat. B) (Extended Mix)", LEITFALL_NEU):
            with self.subTest(name=name):
                self.assertEqual(_bracket(name), name)
        once = _bracket("A - Titel - X Remix - Radio Edit")
        self.assertEqual(_bracket(once), once)
        # Klammer im Titel davor bleibt, wo sie ist.
        self.assertEqual(_bracket("A - Titel (feat. B) - Extended Mix"), "A - Titel (feat. B) (Extended Mix)")

    def test_keine_verschachtelten_klammern(self):
        """core/downloader.py:1680 (alte Regex): aus
        'A - Comeback - Rein (NL) Remix.mp3' wurde 'A - Comeback (Rein (NL)
        Remix).mp3'. Das liest split_mix nicht (verschachtelt): Basis-Titel
        'Comeback (Rein (NL) Remix)', KEINE Fassung — der Library-Abgleich
        faende den Track gegen Spotifys 'Comeback - Rein (NL) Remix' nicht
        mehr und luede ihn erneut. Ein Segment mit runder Klammer bleibt."""
        for name in ("A - Comeback - Rein (NL) Remix", "A - Comeback - Rein (NL) Remix (Radio Edit)"):
            with self.subTest(name=name):
                self.assertEqual(_bracket(name), name)
        self.assertEqual(_bracket("Comeback - Rein (NL) Remix", with_artist=False), "Comeback - Rein (NL) Remix")
        # Eckige Klammern liest split_mix: die duerfen hinein.
        self.assertEqual(_bracket("A - Comeback - Rein [NL] Remix"), "A - Comeback (Rein [NL] Remix)")
        from musicautomate.core.library_index import split_mix
        self.assertEqual(split_mix("Comeback (Rein [NL] Remix)"), ("Comeback", "Rein [NL] Remix"))

    def test_halb_geklammert_vom_alten_downloader(self):
        """Die alte Regex klammerte nur das LETZTE Segment: aus Spotifys
        'Titel - X Remix - Radio Edit' wurde 'A - Titel - X Remix (Radio
        Edit).mp3' — so liegen Dateien noch im Quellordner. Der Scan bringt
        sie in dieselbe Form wie neue Downloads; eine Klammer dahinter, die
        keine Fassung ist, laesst alles stehen."""
        self.assertEqual(_bracket("A - Titel - X Remix (Radio Edit)"), "A - Titel (X Remix) (Radio Edit)")
        self.assertEqual(_bracket("Titel - X Remix (Radio Edit)", with_artist=False), "Titel (X Remix) (Radio Edit)")
        for name in ("A - Titel - X Remix (feat. B)", "A - Titel - Extended Mix (2024)", "A - Titel - Teil 2 (Radio Edit)"):
            with self.subTest(name=name):
                self.assertEqual(_bracket(name), name)

    def test_nur_ganze_woerter(self):
        # 'Haircut' endet auf 'cut', 'Alive' auf 'live' — beides sind Titel.
        for tail in ("Haircut", "Alive", "Backflip", "Subversion", "Remixes", "Megamix"):
            with self.subTest(tail=tail):
                self.assertEqual(_bracket(f"A - Titel - {tail}"), f"A - Titel - {tail}")
        # Ein Bindestrich davor trennt das Wort ab: 'Re-Edit', 'Re-Mix'.
        self.assertEqual(_bracket("A - Titel - X Re-Edit"), "A - Titel (X Re-Edit)")

    def test_artist_mit_trenner(self):
        """Konvention der ganzen App: das ERSTE ' - ' trennt den Artist ab
        (split_artist_title). Ein Artist, der selbst ' - ' enthaelt, ist davon
        nicht zu unterscheiden — die Fassung am Ende wird trotzdem nur dann
        geklammert, wenn davor noch zwei Segmente stehen."""
        self.assertEqual(_bracket("Mike - Ra - Titel - Extended Mix"), "Mike - Ra - Titel (Extended Mix)")
        self.assertEqual(_bracket("Mike - Ra - Titel"), "Mike - Ra - Titel")

    def test_endung_gehoert_nicht_dazu(self):
        # Die Funktion bekommt den Namen OHNE Endung; mit Endung greift sie
        # nicht (die Aufrufer trennen die Endung selbst ab).
        self.assertEqual(_bracket(LEITFALL + ".mp3"), LEITFALL + ".mp3")

    def test_titel_ohne_artist_fuer_den_titel_tag(self):
        self.assertEqual(_bracket("The Portal - Techno Version", with_artist=False), "The Portal (Techno Version)")
        self.assertEqual(_bracket("Song - X Remix - Radio Edit", with_artist=False), "Song (X Remix) (Radio Edit)")
        for title in ("Techno Version", " - Extended Mix", "Song (Extended Mix)", "Song - Haircut"):
            with self.subTest(title=title):
                self.assertEqual(_bracket(title, with_artist=False), title)

    def test_library_parsing_is_unchanged(self):
        """MIX_SUFFIXES treibt split_mix und damit den Library-Abgleich. Die
        neue Wortliste dort einzutragen aenderte den Abgleich: 'Title (Extended
        Dub)' wuerde zur LANGEN Fassung von 'Title - Dub' (mix_core ('dub',
        'long')), der Finder warf den Playlist-Track dann als 'liegt lang vor'
        heraus. Darum eigene Liste fuer die Umbenennung, MIX_SUFFIXES bleibt."""
        from musicautomate.core.library_index import MIX_SUFFIXES, split_mix
        self.assertEqual(MIX_SUFFIXES, ["Mix", "Remix", "Edit", "Rework", "Bootleg", "Flip",
                                        "Remastered", "Remaster", "Live"])
        self.assertEqual(split_mix("Title (Extended Dub)"), ("Title (Extended Dub)", ""))
        self.assertEqual(split_mix("Title (Techno Version)"), ("Title", "Techno Version"))


# ----------------------------------------------------------------------
# Downloader: Dateiname und Titel-Tag
# ----------------------------------------------------------------------

def _downloader(music_dir, logs):
    from musicautomate.core.downloader import Downloader
    d = Downloader.__new__(Downloader)
    d._music_dir = music_dir
    d._log = lambda msg, *a, **k: logs.append(msg)
    return d


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = self._tmp.name
        self.logs = []

    def _touch(self, name):
        p = os.path.join(self.dir, name)
        open(p, "wb").close()
        return p

    def test_leitfall_datei_wird_umbenannt(self):
        p = self._touch(LEITFALL + ".mp3")
        renamed = _downloader(self.dir, self.logs)._rename_files(only={p})
        new = os.path.join(self.dir, LEITFALL_NEU + ".mp3")
        self.assertEqual(renamed, {p: new})
        self.assertTrue(os.path.exists(new))

    def test_mehrere_segmente_und_neue_woerter(self):
        a = self._touch("A - T1 - X Remix - Radio Edit.mp3")
        b = self._touch("B - T2 - VIP 2024.mp3")
        c = self._touch("Kalibra - Ibiza Summer Mix.mp3")
        d = self._touch("C - Comeback - Rein (NL) Remix.mp3")    # nicht verschachteln
        e = self._touch("D - T3 - Extended Mix.mp3.tmp")           # keine Audiodatei
        renamed = _downloader(self.dir, self.logs)._rename_files(only={a, b, c, d, e})
        self.assertEqual(renamed, {
            a: os.path.join(self.dir, "A - T1 (X Remix) (Radio Edit).mp3"),
            b: os.path.join(self.dir, "B - T2 (VIP 2024).mp3"),
        })
        for path in (c, d, e):
            self.assertTrue(os.path.exists(path), path)

    def test_kollision_bleibt_liegen_und_wird_geloggt(self):
        p = self._touch(LEITFALL + ".mp3")
        self._touch(LEITFALL_NEU + ".mp3")
        renamed = _downloader(self.dir, self.logs)._rename_files(only={p})
        self.assertEqual(renamed, {})
        self.assertTrue(os.path.exists(p))
        self.assertIn(
            t("Nicht umbenannt, Zielname existiert schon: {old} -> {new}").format(
                old=LEITFALL + ".mp3", new=LEITFALL_NEU + ".mp3"),
            self.logs,
        )

    def _mp3_with_title(self, name, title):
        p = Path(self._touch(name))
        tags = mutagen.id3.ID3()
        tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[title])
        tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=["Charlotte de Witte"])
        tags.save(str(p), v2_version=3)
        return p

    def test_titel_tag_folgt(self):
        p1 = self._mp3_with_title(LEITFALL_NEU + ".mp3", "The Portal - Techno Version")
        p2 = self._mp3_with_title("A - Song (X Remix) (Radio Edit).mp3", "Song - X Remix - Radio Edit")
        p3 = self._mp3_with_title("A - Ibiza Summer Mix.mp3", "Ibiza Summer Mix")
        _downloader(self.dir, self.logs)._fix_title_tags(only={str(p1), str(p2), str(p3)})
        self.assertEqual(list(mutagen.id3.ID3(str(p1))["TIT2"].text), ["The Portal (Techno Version)"])
        self.assertEqual(list(mutagen.id3.ID3(str(p2))["TIT2"].text), ["Song (X Remix) (Radio Edit)"])
        self.assertEqual(list(mutagen.id3.ID3(str(p3))["TIT2"].text), ["Ibiza Summer Mix"])
        self.assertEqual(mutagen.id3.ID3(str(p1)).version[:2], (2, 3))



def _pl(tid, artist, title):
    return {"id": tid, "artist": artist, "title": title,
            "artists": [{"id": "x", "name": a.strip()} for a in artist.split(",")],
            "duration_ms": 200_000, "cover_url": None}


class DownloaderRunTests(_Harness):
    """Nach dem Umbenennen gleicht der Downloader die Datei gegen die Playlist
    ab; ein Treffer entfernt den Track dort (Datei ohne TRACKID-Tag: ueber den
    Dateinamen). core/downloader.py:1370 (_verify_one) nahm dafuer den NEUEN
    Namen: aus 'ArtistB - T2 - VIP' wird jetzt 'ArtistB - T2 (VIP)', und
    _strip_parens macht daraus 'T2' — Gleichstand mit dem Original 'T2' der
    Playlist, kein Treffer, der geladene Track bliebe in der Playlist (Folge
    dieser Umbenennung). Zugeordnet wird darum ueber zotifys
    eigenen Namen (aus dem Spotify-Titel gebaut), wie vor dem Umbenennen."""

    def setUp(self):
        super().setUp()
        artists = "Charlotte de Witte, Avalon, GMS, Age of Acid"
        self.playlist = [
            _pl("portaltechnoaaaaaaaaaa", artists, "The Portal - Techno Version"),
            _pl("portaloriginalaaaaaaaa", artists, "The Portal"),
            _pl("t2vipbbbbbbbbbbbbbbbbb", "ArtistB", "T2 - VIP"),
            _pl("t2originalbbbbbbbbbbbb", "ArtistB", "T2"),
        ]
        self.d._get_playlist_tracks = lambda sp, pid: list(self.playlist)
        self.zotify_rounds = [[(LEITFALL + ".mp3", b"good"), ("ArtistB - T2 - VIP.mp3", b"good")]]

    def test_umbenannte_datei_findet_ihren_playlist_eintrag_weiter(self):
        self._run()
        self.assertEqual(self._files(), sorted([LEITFALL_NEU + ".mp3", "ArtistB - T2 (VIP).mp3"]))
        removed = sorted(tid for call in self.remove_calls for tid in call)
        self.assertEqual(removed, ["portaltechnoaaaaaaaaaa", "t2vipbbbbbbbbbbbbbbbbb"])


# ----------------------------------------------------------------------
# Genre-Modul: Scan und manuelles Umbenennen
# ----------------------------------------------------------------------

def _genre_mp3(path: Path, *, title: str, genre: str = "Techno") -> Path:
    tags = mutagen.id3.ID3()
    tags["TIT2"] = mutagen.id3.TIT2(encoding=3, text=[title])
    tags["TPE1"] = mutagen.id3.TPE1(encoding=3, text=["Alt"])
    tags["TCON"] = mutagen.id3.TCON(encoding=3, text=[genre])
    path.write_bytes(b"")
    tags.save(str(path), v2_version=3)
    return path


class GenreScanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.logs = []

    def _detector(self):
        from musicautomate.core.genre_detector import GenreDetector
        return GenreDetector.bare(self.logs.append)

    def test_scan_benennt_um_und_die_tags_folgen(self):
        old = _genre_mp3(self.dir / (LEITFALL + ".mp3"), title="The Portal - Techno Version")
        result = self._detector().detect(old)          # vorbelegtes Genre: kein Netz
        new = self.dir / (LEITFALL_NEU + ".mp3")
        self.assertEqual(result.filepath, new)
        self.assertFalse(old.exists())
        tags = mutagen.id3.ID3(str(new))
        self.assertEqual(list(tags["TIT2"].text), ["The Portal (Techno Version)"])
        self.assertEqual(list(tags["TPE1"].text), ["Charlotte de Witte, Avalon, GMS, Age of Acid"])
        self.assertIn(t("Dateiname bereinigt: {old} -> {new}").format(
            old=LEITFALL + ".mp3", new=LEITFALL_NEU + ".mp3"), self.logs)

    def test_scan_kollision_bleibt_liegen_und_wird_geloggt(self):
        old = _genre_mp3(self.dir / (LEITFALL + ".mp3"), title="egal")
        other = _genre_mp3(self.dir / (LEITFALL_NEU + ".mp3"), title="The Portal (Techno Version)")
        before = other.read_bytes()
        result = self._detector().detect(old)
        self.assertEqual(result.filepath, old)
        self.assertEqual(other.read_bytes(), before)
        self.assertIn(
            t("Nicht umbenannt, Zielname existiert schon: {old} -> {new}").format(
                old=LEITFALL + ".mp3", new=LEITFALL_NEU + ".mp3"),
            self.logs,
        )
        # Dateiname = Wahrheit: der Tag folgt dem Namen, der stehen blieb.
        self.assertEqual(list(mutagen.id3.ID3(str(old))["TIT2"].text), ["The Portal - Techno Version"])

    def test_scan_behaelt_die_endung(self):
        for ext in (".flac", ".wav", ".aiff", ".MP3"):
            with self.subTest(ext=ext):
                old = self.dir / ("A - Titel - Extended" + ext)
                old.write_bytes(b"")
                new = self._detector()._normalize_filename(old)
                self.assertEqual(new.name, "A - Titel (Extended)" + ext)
                self.assertTrue(new.exists())

    def test_scan_laesst_artist_titel_mit_einem_trenner_stehen(self):
        path = self.dir / "Kalibra - Ibiza Summer Mix.mp3"
        path.write_bytes(b"")
        self.assertEqual(self._detector()._normalize_filename(path), path)
        self.assertEqual(self.logs, [])


try:
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:  # pragma: no cover
    _QT_OK = False


class _FakePool:
    def __init__(self):
        self.tasks = []

    def start(self, task):
        self.tasks.append(task)


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreManualRenameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.pages.genre_page import GenrePage
        self.page = GenrePage()
        self.addCleanup(self.page.deleteLater)
        self.page._populate_from_payload([("a.mp3", "Techno", "A", None)])
        self.page._threadpool = _FakePool()

    def _rename_to(self, text):
        page = self.page
        old = page._file_paths[0]
        page._populating = True
        page._table.item(0, 0).setText(text)
        page._populating = False
        page._rename_file(0, old)
        self.assertEqual(len(page._threadpool.tasks), 1)
        return page._threadpool.tasks[0]

    def test_getippter_name_wird_geklammert(self):
        task = self._rename_to(LEITFALL)                 # Endung haengt _rename_file an
        self.assertEqual(Path(task._new_path).name, LEITFALL_NEU + ".mp3")

    def test_getippte_endung_bleibt(self):
        task = self._rename_to("A - Titel - Techno Version.MP3")
        self.assertEqual(Path(task._new_path).name, "A - Titel (Techno Version).MP3")

    def test_ein_trenner_bleibt(self):
        task = self._rename_to("Kalibra - Ibiza Summer Mix")
        self.assertEqual(Path(task._new_path).name, "Kalibra - Ibiza Summer Mix.mp3")


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class GenreManualRenameUndoTests(unittest.TestCase):
    """gui/pages/genre_page.py:1404 (_rename_file) mit core/genre_detector.py:562,
    Gegenpruefung 03.12.2026: setzte die Regel einen echten Titel
    mit ' - ' faelschlich in Klammern ('Part One (The Final Cut)'), konnte der
    Nutzer ihn nicht zurueck umbenennen — seine Eingabe wurde wieder in
    Klammern gesetzt, ergab den alten Namen, die Zelle sprang still zurueck,
    nichts wurde gestartet und nichts geloggt. Ursache: _rename_file wendet
    bracket_version_tail auch dann an, wenn die Eingabe genau diese Klammer
    zuruecknimmt. Jetzt gilt dann die Eingabe, mit Hinweis im Log (der naechste
    Scan setzt die Klammer wieder — das sagt der Hinweis)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _page(self, name):
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        self.addCleanup(page.deleteLater)
        page._populate_from_payload([(name, "Techno", "Artist", None)])
        page._threadpool = _FakePool()
        self.logs = []
        page._log = lambda msg, **k: self.logs.append(msg)
        return page

    def _rename(self, page, text):
        old = page._file_paths[0]
        page._populating = True
        page._table.item(0, 0).setText(text)
        page._populating = False
        page._rename_file(0, old)
        return page._threadpool.tasks

    def test_klammer_zuruecknehmen_wird_uebernommen(self):
        page = self._page("Artist - Part One (The Final Cut).mp3")
        tasks = self._rename(page, "Artist - Part One - The Final Cut")
        self.assertEqual(len(tasks), 1)
        self.assertEqual(Path(tasks[0]._new_path).name, "Artist - Part One - The Final Cut.mp3")
        hint = t("Schreibweise wie eingegeben: {name} — ein späterer Genre-Scan "
                 "setzt die Angabe wieder in Klammern.").format(name="Artist - Part One - The Final Cut.mp3")
        self.assertIn(hint, self.logs)

    def test_zuruecknehmen_auch_in_anderer_schreibweise(self):
        page = self._page("Artist - Stay (Never Live).mp3")
        tasks = self._rename(page, "artist - stay - never live.mp3")
        self.assertEqual([Path(task._new_path).name for task in tasks], ["artist - stay - never live.mp3"])

    def test_sonst_wird_weiter_geklammert(self):
        """Gegenprobe: ohne Zuruecknehmen greift die Regel wie bisher."""
        page = self._page("Artist - Stay.mp3")
        tasks = self._rename(page, "Artist - Stay - Never Live")
        self.assertEqual([Path(task._new_path).name for task in tasks], ["Artist - Stay (Never Live).mp3"])


# ----------------------------------------------------------------------
# Anzeige der Playlist: dieselbe Liste
# ----------------------------------------------------------------------

class PlaylistTableTests(unittest.TestCase):
    def test_remixer_spalte_kennt_dieselben_woerter(self):
        from musicautomate.core.library_index import VERSION_TAIL_WORDS
        from musicautomate.gui.widgets.playlist_table import parse_title_remixer
        for word in VERSION_TAIL_WORDS:
            with self.subTest(word=word):
                self.assertEqual(parse_title_remixer(f"Track - X {word}"), ("Track", f"X {word}"))
                self.assertEqual(parse_title_remixer(f"Track (X {word})"), ("Track", f"X {word}"))

    def test_remixer_spalte_wie_bisher(self):
        from musicautomate.gui.widgets.playlist_table import parse_title_remixer
        cases = {
            "Out Of The Way - Da Tweekaz Remix": ("Out Of The Way", "Da Tweekaz Remix"),
            "Rebirth - Extended Mix": ("Rebirth", "Extended Mix"),
            "Survivor (Sub Sonik VIP Mix)": ("Survivor", "Sub Sonik VIP Mix"),
            "Bring The Madness": ("Bring The Madness", ""),
            "Track - X Re-Edit": ("Track", "X Re-Edit"),
            "Track - Mashup": ("Track", "Mashup"),
            "Track (Refix)": ("Track", "Refix"),
            "Track - VIP 2024": ("Track", "VIP 2024"),
            "Track - Alive": ("Track - Alive", ""),
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(parse_title_remixer(title), expected)


class StringsTests(unittest.TestCase):
    def test_neue_texte_haben_englisch(self):
        for key in ("Nicht umbenannt, Zielname existiert schon: {old} -> {new}",
                    "Schreibweise wie eingegeben: {name} — ein späterer Genre-Scan "
                    "setzt die Angabe wieder in Klammern."):
            self.assertIn(key, i18n._EN)
            self.assertNotEqual(i18n._EN[key], key)


if __name__ == "__main__":
    unittest.main()
