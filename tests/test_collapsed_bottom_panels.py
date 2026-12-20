"""Finder und Downloader: das untere Panel ist eingeklappt und laesst sich bei
Bedarf ausklappen (19.12.2026).

Anforderung (19.12.2026): Das Panel "Gefundene Upgrades" im Finder ist nicht
sichtbar, sondern nur bei Bedarf ausklappbar; dasselbe gilt fuer das Panel
"Heruntergeladene Dateien" im Downloader.

Bis dahin stand unter der Playlist immer ein Panel — im Finder "Gefundene
Upgrades (found_upgrades.txt)" (ein Sechstel der Hoehe, mindestens Kopfzeile
+ drei Textzeilen), im Downloader "Heruntergeladene Dateien" (zwei Fuenftel)
— auch leer. Jetzt bleibt von ihm nur die Kopfzeile (Pfeil + Titel + Zahl der
Eintraege), und die ist klickbar: ein Klick klappt das Panel aus, ein
weiterer wieder ein. Ein Fund bzw. ein Download klappt es NICHT von selbst
aus: der Kopf zaehlt ihn, und er steht weiter im Log und auf der Kachel.

Geprueft wird am echten Widget (offscreen), fuer beide Seiten dieselben
Pruefungen: Sichtbarkeit, Hoehen im Splitter, dass sich die eingeklappte
Kopfzeile nicht aufziehen laesst, dass die ausgeklappte Seite aussieht wie
vor dem Umbau, dass eine gezogene Hoehe das Einklappen ueberlebt und dass
Eintraege bei eingeklapptem Panel ankommen. Dazu der Baustein allein
(gui/widgets/collapsible_panel.py). Die Geometrie bei Mindestfenstergroesse
(beide Zustaende) steht in tests/test_playlist_splitter_layout.py.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_collapsed_bottom_panels.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import importlib
import unittest
from unittest import mock

try:
    from PySide6.QtCore import QPoint, Qt, QUrl
    from PySide6.QtWidgets import QApplication, QLabel, QSplitter, QTextBrowser, QWidget
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False


ZU = "▸"     # Pfeil nach rechts: eingeklappt
OFFEN = "▾"  # Pfeil nach unten: ausgeklappt (wie "Listen anzeigen")
PUNKT = "·"

TRACKS = [
    {"id": f"id{i}", "title": f"Track {i} - Extended Mix", "artist": f"Artist {i}",
     "duration_ms": 200_000, "cover_url": None}
    for i in range(40)
]

FUND_A = "\U0001f7e2 Artist A - Titel A | 200s -> 320s (beatport) https://shop.example/a"
FUND_B = "\U0001f7e1 Artist B - Titel B | 200s -> 200s (hardtunes) https://shop.example/b"


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _PanelPageBase(unittest.TestCase):
    PAGE_MODULE = ""
    PAGE_CLASS = ""
    PANEL = ""            # Attribut der Seite: das CollapsiblePanel
    TOGGLE = ""           # Attribut der Seite: seine Kopfzeile
    CONTENT = ""          # Attribut der Seite: der Inhalt des Panels
    SPLIT = (0, 0)        # setSizes der Seite, als das Panel immer sichtbar war
    TITLE = {"de": "", "en": ""}
    TIPS = {"de": ("", ""), "en": ("", "")}   # (anzeigen, ausblenden)

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Echtes App-Stylesheet: es bestimmt die Hoehe der Kopfzeile.
        from musicautomate.gui import styles
        cls.app.setStyleSheet(styles.themed_stylesheet())

    @classmethod
    def tearDownClass(cls):
        cls.app.setStyleSheet("")

    # --- je Seite ------------------------------------------------------------

    def _fill(self, page, count):
        """count Eintraege so ins Panel bringen, wie die Seite es im Lauf tut."""
        raise NotImplementedError

    @staticmethod
    def _note(count, lang="de"):
        """Vermerk der Kopfzeile fuer count Eintraege."""
        raise NotImplementedError

    # --- Helfer ----------------------------------------------------------------

    def _make_page(self, width=1300, height=900):
        module = importlib.import_module(self.PAGE_MODULE)
        page = getattr(module, self.PAGE_CLASS)()
        page.resize(width, height)
        page.show()
        QTest.qWait(50)
        page._playlist_table.set_tracks([dict(t) for t in TRACKS])
        QTest.qWait(250)   # QListView (IconMode/Adjust) layoutet verzoegert
        self.addCleanup(self._teardown, page)
        return page

    def _teardown(self, page):
        page.close()
        page.stop_workers()
        page.setParent(None)
        page.deleteLater()
        self.app.processEvents()

    def _toggle(self, page):
        return getattr(page, self.TOGGLE)

    def _content(self, page):
        return getattr(page, self.CONTENT)

    def _click(self, page):
        QTest.mouseClick(self._toggle(page), Qt.MouseButton.LeftButton)
        self.app.processEvents()

    @staticmethod
    def _lower(page):
        splitter = page.findChild(QSplitter)
        return splitter, splitter.widget(splitter.count() - 1)

    def _head(self, arrow, count=0, lang="de"):
        text = f"{arrow}  {self.TITLE[lang]}"
        if count:
            text += f"  {PUNKT}  {self._note(count, lang)}"
        return text

    def _erwartet(self, splitter):
        """Hoehe des ausgeklappten Panels, wie der Splitter sie aus SPLIT
        macht: anteilig, aber nie unter der Mindesthoehe eines Bereichs."""
        oben, unten = splitter.widget(0), splitter.widget(1)
        gesamt = sum(splitter.sizes())
        anteil = gesamt * self.SPLIT[1] / sum(self.SPLIT)
        return min(max(anteil, unten.minimumSizeHint().height()),
                   gesamt - oben.minimumSizeHint().height())

    # --- Startzustand ----------------------------------------------------------

    def test_panel_ist_beim_start_eingeklappt(self):
        page = self._make_page()
        self.assertFalse(self._content(page).isVisible(),
                         "das untere Panel ist beim Start sichtbar")
        toggle = self._toggle(page)
        self.assertTrue(toggle.isVisible(), "die Kopfzeile zum Ausklappen fehlt")
        self.assertEqual(toggle.text(), self._head(ZU))
        self.assertIs(self._lower(page)[1], getattr(page, self.PANEL))

    def test_eingeklappt_belegt_das_panel_nur_die_kopfzeile(self):
        page = self._make_page()
        splitter, lower = self._lower(page)
        toggle = self._toggle(page)
        self.assertEqual(lower.height(), toggle.height(),
                         "unter der Kopfzeile bleibt leerer Platz")
        self.assertLess(lower.height(), 40)
        # Nicht gequetscht: die Zeile hat die Hoehe, die ihr Text braucht
        # (ein Knopf mit eigenem Polster wurde hier auf 10 px gedrueckt).
        self.assertEqual(toggle.height(), toggle.sizeHint().height(), "Kopfzeile gequetscht")
        self.assertGreaterEqual(toggle.height(), 18)
        # Der Rest der Hoehe gehoert der Playlist.
        self.assertEqual(splitter.sizes()[0],
                         splitter.height() - splitter.handleWidth() - lower.height())

    def test_die_kopfzeile_sieht_aus_wie_die_ueberschrift_der_playlist(self):
        """Dieselbe Schrift wie "Spotify Playlist" darueber, linksbuendig, und
        ueber die ganze Breite klickbar (Hand-Zeiger)."""
        page = self._make_page()
        toggle = self._toggle(page)
        lower = self._lower(page)[1]
        self.assertEqual(toggle.width(), lower.width(), "die Zeile ist nicht ueber die ganze Breite klickbar")
        self.assertEqual(toggle.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertTrue(toggle.alignment() & Qt.AlignmentFlag.AlignLeft)
        oben = [lab for lab in page.findChildren(QLabel) if lab.text() == "Spotify Playlist"]
        self.assertEqual(len(oben), 1)
        for was in ("pixelSize", "weight", "letterSpacing", "family"):
            self.assertEqual(getattr(toggle.font(), was)(), getattr(oben[0].font(), was)(), was)
        self.assertEqual(toggle.height(), oben[0].height())

    # --- Aus- und Einklappen ---------------------------------------------------

    def test_klick_klappt_aus_und_der_naechste_wieder_ein(self):
        page = self._make_page()
        splitter, lower = self._lower(page)
        toggle, content = self._toggle(page), self._content(page)
        zu_hoehe = lower.height()

        self._click(page)
        self.assertTrue(content.isVisible(), "Klick klappt das Panel nicht aus")
        self.assertEqual(toggle.text(), self._head(OFFEN))
        self.assertGreaterEqual(content.height(), 60)
        self.assertGreaterEqual(lower.height(), toggle.height() + 60)

        self._click(page)
        self.assertFalse(content.isVisible(), "zweiter Klick klappt das Panel nicht ein")
        self.assertEqual(toggle.text(), self._head(ZU))
        self.assertEqual(lower.height(), zu_hoehe)
        self.assertEqual(sum(splitter.sizes()) + splitter.handleWidth(), splitter.height())

    def test_ausgeklappt_ist_die_aufteilung_wie_vor_dem_umbau(self):
        """Als das Panel immer sichtbar war, teilte setSizes(SPLIT) den
        Splitter (anteilig, mit den Mindesthoehen). Genau so klappt es jetzt
        aus — am 19.12.2026 fuer beide Seiten und sechs Seitengroessen gegen
        den alten Stand gemessen: gleiche Groessen."""
        for width, height in ((1052, 496), (1300, 700), (1500, 900), (1880, 1000)):
            page = self._make_page(width, height)
            with self.subTest(geometry=f"{width}x{height}"):
                splitter, lower = self._lower(page)
                self._click(page)
                self.assertEqual(sum(splitter.sizes()) + splitter.handleWidth(), splitter.height())
                self.assertAlmostEqual(lower.height(), self._erwartet(splitter), delta=1)
                self.assertGreater(splitter.sizes()[0], splitter.sizes()[1],
                                   "das ausgeklappte Panel nimmt der Playlist den groesseren Teil")

    def test_fenster_vergroessert_waehrend_eingeklappt(self):
        """Ohne gezogenen Griff bleibt es beim Verhaeltnis SPLIT, auch wenn
        das Panel in einem kleinen Fenster schon einmal ausgeklappt war. Am
        Stand mit immer sichtbarem Panel gemessen (19.12.2026, Finder):
        1300x700 [357, 87] (Panel auf Mindesthoehe gestutzt), nach dem
        Vergroessern auf 1880x1000 [620, 124] — nicht [598, 146], was aus
        dem gestutzten Verhaeltnis 357:87 folgen wuerde."""
        page = self._make_page(1300, 700)
        splitter, lower = self._lower(page)
        self._click(page)
        klein = lower.height()
        self._click(page)
        page.resize(1880, 1000)
        QTest.qWait(50)
        self._click(page)
        self.assertGreater(lower.height(), klein)
        self.assertAlmostEqual(lower.height(), self._erwartet(splitter), delta=1)

    def test_tastatur_klappt_aus_und_ein(self):
        page = self._make_page()
        toggle, content = self._toggle(page), self._content(page)
        self.assertTrue(toggle.focusPolicy() & Qt.FocusPolicy.TabFocus, "per Tab nicht erreichbar")
        toggle.setFocus()
        QTest.keyClick(toggle, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertTrue(content.isVisible())
        QTest.keyClick(toggle, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertFalse(content.isVisible())
        # Andere Tasten tun nichts.
        QTest.keyClick(toggle, Qt.Key.Key_A)
        self.app.processEvents()
        self.assertFalse(content.isVisible())

    def test_nur_ein_linksklick_auf_der_zeile_zaehlt(self):
        """Wie bei einem Knopf: rechte Maustaste tut nichts, und wer die
        linke Taste neben der Zeile loslaesst, hat nicht geklickt."""
        page = self._make_page()
        toggle, content = self._toggle(page), self._content(page)
        QTest.mouseClick(toggle, Qt.MouseButton.RightButton)
        self.app.processEvents()
        self.assertFalse(content.isVisible())
        QTest.mousePress(toggle, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(toggle, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           QPoint(10, -200))
        self.app.processEvents()
        self.assertFalse(content.isVisible())
        # Loslassen ohne Druecken auf der Zeile (der Druck ging z.B. an ein
        # offenes Menue, das sich dabei schloss) ist auch kein Klick.
        QTest.mouseRelease(toggle, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertFalse(content.isVisible())
        # Der naechste echte Klick klappt aus.
        self._click(page)
        self.assertTrue(content.isVisible())

    def test_gezogene_hoehe_bleibt_ueber_ein_und_ausklappen_erhalten(self):
        page = self._make_page(1300, 900)
        splitter, lower = self._lower(page)
        self._click(page)
        vorher = lower.height()
        splitter.moveSplitter(splitter.height() - 400, 1)
        self.app.processEvents()
        gezogen = lower.height()
        self.assertGreater(gezogen, vorher + 50, "Vorbedingung: das Panel liess sich aufziehen")

        self._click(page)   # ein
        self._click(page)   # aus
        self.assertEqual(lower.height(), gezogen)

    def test_der_tooltip_sagt_was_ein_klick_tut(self):
        page = self._make_page()
        toggle = self._toggle(page)
        anzeigen, ausblenden = self.TIPS["de"]
        self.assertEqual(toggle.toolTip(), anzeigen)
        self._click(page)
        self.assertEqual(toggle.toolTip(), ausblenden)

    # --- Die eingeklappte Kopfzeile ist kein Splitter-Bereich ------------------

    def test_eingeklappt_laesst_sich_die_kopfzeile_nicht_aufziehen(self):
        page = self._make_page()
        splitter, lower = self._lower(page)
        content = self._content(page)
        zu_hoehe = lower.height()
        griff = splitter.handle(1)
        self.assertFalse(griff.isEnabled(), "der Griff ueber der Kopfzeile ist noch ziehbar")
        for pos in (5, 60, splitter.height() // 2, splitter.height() - 5):
            splitter.moveSplitter(pos, 1)
            self.app.processEvents()
            self.assertEqual(lower.height(), zu_hoehe, f"Kopfzeile bei pos={pos} aufgezogen")
            self.assertFalse(content.isVisible())

        self._click(page)
        self.assertTrue(griff.isEnabled(), "ausgeklappt muss der Griff wieder ziehbar sein")
        self._click(page)
        self.assertFalse(griff.isEnabled())

    def test_ziehversuch_im_eingeklappten_zustand_verstellt_nichts(self):
        """moveSplitter bei eingeklapptem Panel darf die gemerkte Aufteilung
        nicht ueberschreiben — sonst klappte das Panel danach falsch aus."""
        page = self._make_page(1300, 900)
        splitter, lower = self._lower(page)
        splitter.moveSplitter(40, 1)
        self.app.processEvents()
        self._click(page)
        self.assertAlmostEqual(lower.height(), self._erwartet(splitter), delta=1)

    def test_eingeklappt_waechst_die_kopfzeile_nicht_mit_dem_fenster(self):
        page = self._make_page(1300, 600)
        splitter, lower = self._lower(page)
        zu_hoehe = lower.height()
        page.resize(1300, 1000)
        QTest.qWait(50)
        self.assertEqual(lower.height(), zu_hoehe)
        self.assertEqual(splitter.sizes()[0],
                         splitter.height() - splitter.handleWidth() - zu_hoehe)

    # --- Eintraege -------------------------------------------------------------

    def test_ohne_eintrag_steht_keine_zahl_im_kopf(self):
        page = self._make_page()
        self.assertEqual(self._toggle(page).text(), self._head(ZU))
        self.assertNotIn(PUNKT, self._toggle(page).text())

    def test_ein_eintrag_klappt_das_panel_nicht_auf_und_wird_im_kopf_gezaehlt(self):
        page = self._make_page()
        toggle, content = self._toggle(page), self._content(page)

        self._fill(page, 1)
        self.app.processEvents()
        self.assertFalse(content.isVisible(), "ein Eintrag hat das Panel von selbst ausgeklappt")
        self.assertEqual(toggle.text(), self._head(ZU, 1))

        self._fill(page, 1)
        self.app.processEvents()
        self.assertEqual(toggle.text(), self._head(ZU, 2))
        self.assertFalse(content.isVisible())

        self._click(page)
        self.assertTrue(content.isVisible())
        self.assertEqual(toggle.text(), self._head(OFFEN, 2))

    def test_eintrag_bei_ausgeklapptem_panel_bleibt_ausgeklappt(self):
        page = self._make_page()
        self._click(page)
        self._fill(page, 1)
        self.app.processEvents()
        self.assertTrue(self._content(page).isVisible())
        self.assertEqual(self._toggle(page).text(), self._head(OFFEN, 1))

    # --- Englische Oberflaeche -------------------------------------------------

    def test_englische_oberflaeche(self):
        from musicautomate.core import i18n
        vorher = i18n.get_language()
        self.addCleanup(i18n.set_language, vorher)
        i18n.set_language("en")
        page = self._make_page()
        toggle = self._toggle(page)
        show, hide = self.TIPS["en"]
        self.assertEqual(toggle.text(), self._head(ZU, lang="en"))
        self.assertEqual(toggle.toolTip(), show)
        self._fill(page, 1)
        self.assertEqual(toggle.text(), self._head(ZU, 1, lang="en"))
        self._click(page)
        self.assertEqual(toggle.toolTip(), hide)


class FinderUpgradesPanelTests(_PanelPageBase):
    PAGE_MODULE = "musicautomate.gui.pages.finder_page"
    PAGE_CLASS = "FinderPage"
    PANEL = "_upgrades_panel"
    TOGGLE = "_upgrades_toggle"
    CONTENT = "_upgrades_text"
    SPLIT = (700, 140)
    TITLE = {"de": "Gefundene Upgrades (found_upgrades.txt)",
             "en": "Found upgrades (found_upgrades.txt)"}
    TIPS = {"de": ("Gefundene Upgrades anzeigen", "Gefundene Upgrades ausblenden"),
            "en": ("Show found upgrades", "Hide found upgrades")}

    def _fill(self, page, count):
        for _ in range(count):
            page._on_upgrade(FUND_A)

    @staticmethod
    def _note(count, lang="de"):
        return f"{count} neu" if lang == "de" else f"{count} new"

    def test_die_funde_stehen_nach_dem_ausklappen_im_panel(self):
        page = self._make_page()
        page._on_upgrade(FUND_A)
        page._on_upgrade(FUND_B)
        self._click(page)
        text = page._upgrades_text.toPlainText()
        self.assertIn("https://shop.example/a", text)
        self.assertIn("https://shop.example/b", text)
        self.assertEqual(len([z for z in text.splitlines() if z.strip()]), 2)

    def test_nach_dem_ausklappen_steht_die_neueste_zeile_im_blick(self):
        """Funde, die bei eingeklapptem Panel kamen: beim Ausklappen steht es
        am Ende, bei der neuesten Zeile."""
        page = self._make_page()
        for i in range(40):
            page._on_upgrade(FUND_A.replace("/a", f"/a{i}"))
        self._click(page)
        bar = page._upgrades_text.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0, "Vorbedingung: mehr Zeilen als ins Panel passen")
        self.assertEqual(bar.value(), bar.maximum())

    def test_neueste_zeile_im_blick_auch_wenn_das_fenster_kleiner_wurde(self):
        """Das versteckte Textfeld rollt fuer seine ALTE Hoehe mit. War das
        Panel hoch aufgezogen und ist das Fenster beim Ausklappen kleiner,
        laege die neueste Zeile ohne Nachhilfe unter dem Rand."""
        page = self._make_page(1300, 1000)
        splitter, lower = self._lower(page)
        self._click(page)
        splitter.moveSplitter(120, 1)            # Panel sehr hoch
        self.app.processEvents()
        hoch = page._upgrades_text.height()
        self._click(page)                        # einklappen
        page.resize(1300, 560)                   # Fenster kleiner
        QTest.qWait(50)
        for i in range(80):                      # Funde bei eingeklapptem Panel
            page._on_upgrade(FUND_A.replace("/a", f"/a{i}"))
        self._click(page)
        self.assertLess(page._upgrades_text.height(), hoch - 100, "Vorbedingung: Panel jetzt niedriger")
        bar = page._upgrades_text.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), bar.maximum(), "die neueste Zeile liegt unter dem Rand")

    def test_ohne_neue_funde_bleibt_die_stelle_beim_wiederausklappen(self):
        """Wer nach oben gerollt hat, einklappt und wieder ausklappt, steht
        an derselben Stelle — solange kein neuer Fund kam."""
        page = self._make_page()
        self._click(page)
        for i in range(40):
            page._on_upgrade(FUND_A.replace("/a", f"/a{i}"))
        bar = page._upgrades_text.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0, "Vorbedingung: mehr Zeilen als ins Panel passen")
        bar.setValue(0)
        self._click(page)   # ein
        self._click(page)   # aus
        self.assertEqual(bar.value(), 0, "das Panel ist beim Wiederausklappen ans Ende gesprungen")
        # Kommt bei eingeklapptem Panel ein Fund dazu, gilt wieder: neueste Zeile.
        self._click(page)   # ein
        page._on_upgrade(FUND_B)
        self._click(page)   # aus
        self.assertEqual(bar.value(), bar.maximum())
        # ... aber nur fuer dieses eine Ausklappen: danach bleibt die Stelle wieder.
        bar.setValue(0)
        self._click(page)   # ein
        self._click(page)   # aus
        self.assertEqual(bar.value(), 0, "ein alter Fund loest noch einmal den Sprung ans Ende aus")

    def test_link_im_ausgeklappten_panel_oeffnet_den_browser(self):
        import musicautomate.gui.pages.finder_page as fp
        page = self._make_page()
        page._on_upgrade(FUND_A)
        self._click(page)
        geoeffnet = []
        with mock.patch.object(fp.webbrowser, "open", lambda url, *_a, **_k: geoeffnet.append(url)):
            page._upgrades_text.anchorClicked.emit(QUrl("https://shop.example/a"))
        self.assertEqual(geoeffnet, ["https://shop.example/a"])


class DownloadResultsPanelTests(_PanelPageBase):
    PAGE_MODULE = "musicautomate.gui.pages.download_page"
    PAGE_CLASS = "DownloadPage"
    PANEL = "_results_panel"
    TOGGLE = "_results_toggle"
    CONTENT = "_table"
    SPLIT = (400, 260)
    TITLE = {"de": "Heruntergeladene Dateien", "en": "Downloaded files"}
    TIPS = {"de": ("Heruntergeladene Dateien anzeigen", "Heruntergeladene Dateien ausblenden"),
            "en": ("Show downloaded files", "Hide downloaded files")}

    def _fill(self, page, count):
        for _ in range(count):
            nummer = page._table.rowCount() + 1
            page._append_result_row(f"Artist {nummer} - Titel {nummer}.mp3", "✔", "97")

    @staticmethod
    def _note(count, lang="de"):
        return str(count)

    def test_die_logzeile_eines_downloads_zaehlt_im_kopf(self):
        """Der echte Weg: der Lauf meldet "[Match 97] datei -> ..." bzw.
        "[Kein Match 41] datei" ueber das Log, die Seite macht daraus eine
        Zeile der Tabelle — auch bei eingeklapptem Panel."""
        from musicautomate.core.i18n import t
        page = self._make_page()
        page._on_track_log(
            t("  [Match {score}] {fname} -> {artist} - {title}").format(
                score=97, fname="Artist A - Titel A.mp3", artist="Artist A", title="Titel A"), "")
        page._on_track_log(
            t("  [Kein Match {score}] {fname}").format(score=41, fname="Unbekannt.mp3"), "")
        self.assertEqual(page._table.rowCount(), 2)
        self.assertFalse(page._table.isVisible())
        self.assertEqual(page._results_toggle.text(), self._head(ZU, 2))

    def test_die_zahl_folgt_der_tabelle(self):
        """Shift+Entf nimmt Zeilen heraus, ein neuer Lauf leert die Tabelle
        (setRowCount(0) in _start): der Kopf zeigt immer die Zahl der Zeilen."""
        page = self._make_page()
        self._fill(page, 3)
        self.assertEqual(page._results_toggle.text(), self._head(ZU, 3))
        page._table.removeRow(1)
        self.assertEqual(page._results_toggle.text(), self._head(ZU, 2))
        page._table.setRowCount(0)
        self.assertEqual(page._results_toggle.text(), self._head(ZU))

    def test_die_tabelle_ist_nach_dem_ausklappen_benutzbar(self):
        """Zeilen, die bei eingeklapptem Panel ankamen, stehen nach dem
        Ausklappen da: alle drei Spalten mit Breite, Zeilen mit Hoehe, der
        Dateiname in Spalte 0."""
        page = self._make_page()
        self._fill(page, 3)
        self._click(page)
        QTest.qWait(50)
        table = page._table
        self.assertTrue(table.isVisible())
        self.assertEqual(table.rowCount(), 3)
        self.assertEqual(table.item(0, 0).text(), "Artist 1 - Titel 1.mp3")
        for col in range(3):
            self.assertGreater(table.columnWidth(col), 20, f"Spalte {col} ohne Breite")
        self.assertGreater(table.columnWidth(0), table.columnWidth(1), "Datei-Spalte fuellt nicht")
        for row in range(3):
            self.assertGreaterEqual(table.rowHeight(row), 20)
        self.assertGreater(table.horizontalHeader().height(), 0)


del _PanelPageBase


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class CollapsiblePanelWidgetTests(unittest.TestCase):
    """Der Baustein allein, in einem nackten Splitter."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _build(self, title="Titel", split=(300, 100), attach=True, panel_first=False):
        from musicautomate.gui.widgets.collapsible_panel import CollapsiblePanel
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        oben = QWidget()
        oben.setMinimumHeight(50)
        inhalt = QTextBrowser()
        inhalt.setMinimumHeight(40)
        panel = CollapsiblePanel(title, inhalt, split=split, show_tip="zeigen", hide_tip="weg")
        for w in ((panel, oben) if panel_first else (oben, panel)):
            splitter.addWidget(w)
        if attach:
            panel.attach(splitter)
        # 400 px fuer die beiden Bereiche, dazu der Griff dazwischen.
        splitter.resize(400, 400 + splitter.handleWidth())
        splitter.show()
        QTest.qWait(30)
        self.addCleanup(splitter.deleteLater)
        return splitter, panel, inhalt

    def test_attach_klappt_ein_und_meldet_den_zustand(self):
        splitter, panel, inhalt = self._build()
        self.assertFalse(panel.is_open())
        self.assertFalse(inhalt.isVisible())
        self.assertEqual(panel.height(), panel.header.height())
        self.assertEqual(panel.minimumHeight(), panel.maximumHeight())
        self.assertEqual(splitter.sizes(), [400 - panel.header.height(), panel.header.height()])

    def test_die_groessen_stehen_sofort(self):
        """set_open kehrt mit fertigen Groessen zurueck (und toggled kommt
        erst danach) — ohne dass erst die Ereignisschleife laufen muss.
        Darauf verlaesst sich, wer im toggled-Slot Hoehen liest (Finder:
        ans Ende rollen)."""
        splitter, panel, inhalt = self._build()
        kopf = panel.header.height()
        beim_signal = []
        panel.toggled.connect(lambda _offen: beim_signal.append(splitter.sizes()))
        panel.set_open(True)                     # KEIN processEvents dazwischen
        self.assertEqual(splitter.sizes(), [300, 100])
        panel.set_open(False)
        self.assertEqual(panel.maximumHeight(), kopf, "Hoechsthoehe erst mit der naechsten Layout-Runde")
        self.assertEqual(splitter.sizes(), [400 - kopf, kopf])
        self.assertEqual(beim_signal, [[300, 100], [400 - kopf, kopf]])

    def test_toggled_meldet_jedes_aus_und_einklappen(self):
        splitter, panel, inhalt = self._build()
        gemeldet = []
        panel.toggled.connect(gemeldet.append)
        panel.toggle()
        panel.toggle()
        panel.set_open(True)
        self.assertEqual(gemeldet, [True, False, True])
        self.assertTrue(panel.is_open())
        self.assertEqual(splitter.sizes(), [300, 100])
        self.assertGreater(panel.maximumHeight(), 10000, "ausgeklappt ist die Hoehe nach oben offen")

    def test_kopfzeile_pfeil_titel_vermerk_tooltip(self):
        splitter, panel, inhalt = self._build()
        self.assertEqual(panel.header.text(), f"{ZU}  Titel")
        self.assertEqual(panel.header.toolTip(), "zeigen")
        panel.set_note("3 neu")
        self.assertEqual(panel.note(), "3 neu")
        self.assertEqual(panel.header.text(), f"{ZU}  Titel  {PUNKT}  3 neu")
        panel.set_open(True)
        self.assertEqual(panel.header.text(), f"{OFFEN}  Titel  {PUNKT}  3 neu")
        self.assertEqual(panel.header.toolTip(), "weg")
        panel.set_note("")
        self.assertEqual(panel.header.text(), f"{OFFEN}  Titel")
        panel.set_note(None)
        self.assertEqual(panel.header.text(), f"{OFFEN}  Titel")

    def test_der_titel_ist_reiner_text(self):
        """Ein Titel mit spitzen Klammern wird nicht als HTML gelesen."""
        splitter, panel, inhalt = self._build(title="<b>fett</b>")
        self.assertEqual(panel.header.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(panel.header.text(), f"{ZU}  <b>fett</b>")

    def test_ohne_attach_klappt_nur_der_inhalt(self):
        """Ohne Splitter (attach nie gerufen) gibt es keinen Fehler: Inhalt
        und Kopfzeile schalten um, Groessen fasst niemand an."""
        splitter, panel, inhalt = self._build(attach=False)
        self.assertFalse(inhalt.isVisible())
        panel.toggle()
        self.assertTrue(panel.is_open())
        self.assertTrue(inhalt.isVisible())
        self.assertTrue(splitter.handle(1).isEnabled())

    def test_unpassende_aufteilung_wird_nicht_gesetzt(self):
        """split mit falscher Laenge (nicht ein Wert je Bereich): ausklappen
        geht trotzdem, der Splitter verteilt nach seinen Mindesthoehen."""
        splitter, panel, inhalt = self._build(split=(1, 2, 3))
        panel.set_open(True)
        self.assertTrue(inhalt.isVisible())
        self.assertGreaterEqual(panel.height(), panel.header.height() + 40)
        self.assertEqual(sum(splitter.sizes()), 400)

    def test_panel_als_oberer_bereich_laesst_den_splitter_in_ruhe(self):
        """Gedacht ist das Panel als unterer Bereich. Steht es oben, gibt es
        keinen Griff ueber ihm: kein Fehler, kein gesperrter fremder Griff."""
        splitter, panel, inhalt = self._build(panel_first=True)
        self.assertFalse(panel.is_open())
        self.assertTrue(splitter.handle(1).isEnabled())
        panel.toggle()
        self.assertTrue(inhalt.isVisible())


if __name__ == "__main__":
    unittest.main()
