"""Beatport-Bausteine (gui/widgets/beatport_widgets.py) + BasePage-Verdrahtung.

Diese Tests decken die Kernpfade der Beatport-Widgets offscreen ab: Badge-
Klassifikation, Delegates zeichnen ohne Fehler, HeroHeader-Zustand,
PlayButton, RunProgressBar-Signal, PlaylistTiles-API (Ersatz fuer
PlaylistTable), PlayerBar-Zustaende sowie den Lauf-Zustandsautomaten der
BasePage (run_changed, verzoegerte Endmeldung mit finalem Statustext) und die
Genre-Spalte, die Pill-Darstellung UND Enter-Weiter in einem Delegate braucht.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_beatport_widgets.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

try:
    from PySide6.QtWidgets import QApplication, QLabel, QTableWidget, QTableWidgetItem
    from PySide6.QtTest import QTest
    _QT_OK = True
except Exception:
    _QT_OK = False


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class _QtBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _keep(self, widget):
        self.addCleanup(lambda: (widget.setParent(None), widget.deleteLater()))
        return widget


class ClassifyBadgeTests(unittest.TestCase):
    def test_mapping_wins_then_check_and_cross_fallbacks(self):
        from musicautomate.gui.widgets.beatport_widgets import classify_badge, EXPORT_DIR_BADGES
        self.assertEqual(classify_badge("✔ ja", EXPORT_DIR_BADGES), ("Vorhanden", "ok"))
        self.assertEqual(classify_badge("✔ irgendwas"), ("irgendwas", "ok"))
        self.assertEqual(classify_badge("✘ kaputt"), ("kaputt", "bad"))
        self.assertEqual(classify_badge("Sonstiges"), ("Sonstiges", "neutral"))
        self.assertEqual(classify_badge(""), ("", ""))
        self.assertEqual(classify_badge(None), ("", ""))


class DelegateTests(_QtBase):
    def _table(self, rows):
        from musicautomate.gui.widgets.beatport_widgets import install_badges, install_pills, GENRE_SOURCE_BADGES
        table = self._keep(QTableWidget(len(rows), 3))
        for r, (a, b, c) in enumerate(rows):
            for col, val in enumerate((a, b, c)):
                table.setItem(r, col, QTableWidgetItem(val))
        install_pills(table, [1])
        install_badges(table, {2: GENRE_SOURCE_BADGES})
        table.resize(600, 200)
        table.show()
        return table

    def test_delegates_paint_and_keep_item_text(self):
        table = self._table([("a.mp3", "Hard Techno", "vorhanden"), ("b.mp3", "?", "—"), ("c.mp3", "", "")])
        QTest.qWait(50)
        pm = table.grab()
        self.assertFalse(pm.isNull())
        # Darstellung aendert sich, Daten bleiben (Sortierung/Tests/Logs sehen den Text).
        self.assertEqual(table.item(0, 1).text(), "Hard Techno")
        self.assertEqual(table.item(1, 2).text(), "—")

    def test_delegate_size_hints_grow_with_text(self):
        table = self._table([("a.mp3", "Techno", "vorhanden"), ("b.mp3", "Melodic House & Techno", "vorhanden")])
        d = table.itemDelegateForColumn(1)
        from PySide6.QtWidgets import QStyleOptionViewItem
        opt = QStyleOptionViewItem()
        opt.font = table.font()
        short = d.sizeHint(opt, table.model().index(0, 1))
        long_ = d.sizeHint(opt, table.model().index(1, 1))
        self.assertGreater(long_.width(), short.width())
        self.assertGreater(short.height(), 0)


class HeroHeaderTests(_QtBase):
    def test_state_texts_and_progress_visibility(self):
        from musicautomate.gui.widgets.beatport_widgets import HeroHeader
        hero = self._keep(HeroHeader("Titel", "Untertitel", eyebrow="Verarbeitung"))
        self.assertEqual(hero.eyebrow.text(), "VERARBEITUNG")
        self.assertFalse(hero.progress.isVisibleTo(hero))
        hero.set_state("running", 3, 10)
        self.assertEqual(hero.stat.text(), "3 / 10")
        self.assertTrue(hero.progress.isVisibleTo(hero))
        hero.set_state("running", 0, 0)
        self.assertEqual(hero.stat.text(), "…")
        hero.set_state("done", 10, 10, text="Fertig")
        self.assertEqual(hero.stat.text(), "Fertig", "explizite Kennzahl bleibt moeglich")
        hero.set_state("done", 10, 10)
        self.assertEqual(hero.stat.text(), "", "ohne Text: nach dem Lauf keine Kennzahl")
        self.assertFalse(hero.stat.isVisibleTo(hero))
        hero.set_state("idle")
        self.assertEqual(hero.stat.text(), "")
        self.assertFalse(hero.progress.isVisibleTo(hero))

    def test_status_label_is_adopted(self):
        from musicautomate.gui.widgets.beatport_widgets import HeroHeader
        hero = self._keep(HeroHeader("T"))
        label = QLabel("Bereit")
        hero.set_status_label(label)
        self.assertIs(hero.status, label)
        self.assertIs(label.parentWidget(), hero)
        # Feste Spaltenbreite (280-480) + zwei Zeilen Mindesthoehe, damit ein
        # umbrechender Status in verschachtelten Layouts nicht abgeschnitten wird.
        self.assertEqual(label.minimumWidth(), 280)
        self.assertEqual(label.maximumWidth(), 480)
        self.assertGreaterEqual(label.minimumHeight(), label.fontMetrics().lineSpacing() * 2)


class PlayButtonTests(_QtBase):
    def test_paints_clicks_and_reports_size(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayButton
        btn = self._keep(PlayButton("Start", glyph="play", variant="primary"))
        btn.show()
        clicks = []
        btn.clicked.connect(lambda: clicks.append(1))
        QTest.qWait(30)
        self.assertGreaterEqual(btn.sizeHint().height(), PlayButton.DIAM)
        self.assertGreater(btn.sizeHint().width(), PlayButton.DIAM)
        self.assertFalse(btn.grab().isNull())
        btn.click()
        self.assertEqual(clicks, [1])
        btn.setEnabled(False)
        self.assertFalse(btn.grab().isNull(), "disabled muss ebenfalls zeichnen")
        ghost = self._keep(PlayButton("Stop", glyph="square", variant="ghost"))
        ghost.show(); QTest.qWait(20)
        self.assertFalse(ghost.grab().isNull())


class RunProgressBarTests(_QtBase):
    def test_emits_on_value_and_maximum(self):
        from musicautomate.gui.widgets.beatport_widgets import RunProgressBar
        bar = self._keep(RunProgressBar())
        seen = []
        bar.changed.connect(lambda c, m: seen.append((c, m)))
        bar.setMaximum(10)
        bar.setValue(4)
        # Frischer QProgressBar steht auf -1 (Qt-'reset'); BasePage klemmt das auf 0.
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0][1], 10)
        self.assertEqual(seen[1], (4, 10))


class PlaylistTilesTests(_QtBase):
    def _tracks(self, n=3):
        return [{"id": f"t{i}", "title": f"Track {i} - Extended Mix" if i % 2 else f"Track {i}",
                 "artist": "HERESYS", "duration_ms": 168000 + i * 1000, "cover_url": None} for i in range(1, n + 1)]

    def test_fill_api_matches_playlist_table(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles, TRACK_ID_ROLE, RANK_ROLE, REMIXER_ROLE
        tiles = self._keep(PlaylistTiles())
        for name in ("set_tracks", "clear_tracks", "shutdown_pool"):
            self.assertTrue(callable(getattr(tiles, name)), name)
        tiles.set_tracks(self._tracks(3))
        self.assertEqual(tiles.count(), 3)
        self.assertEqual(tiles.item(0).data(RANK_ROLE), "01")
        self.assertEqual(tiles.item(0).data(REMIXER_ROLE), "Extended Mix")
        self.assertEqual(tiles.item(1).data(REMIXER_ROLE), "")
        self.assertEqual(tiles.item(2).data(TRACK_ID_ROLE), "t3")
        tiles.set_tracks(self._tracks(2))
        self.assertEqual(tiles.count(), 2, "set_tracks ersetzt, haengt nicht an")
        tiles.clear_tracks()
        self.assertEqual(tiles.count(), 0)
        tiles.shutdown_pool()

    def test_badges_and_no_selection(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QAbstractItemView
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles, BADGE_LABEL_ROLE, BADGE_VARIANT_ROLE
        tiles = self._keep(PlaylistTiles())
        tiles.resize(800, 500); tiles.show()
        tiles.set_tracks(self._tracks(4))
        tiles.set_track_badge("t2", "Länger", "neu")
        tiles.set_track_badge("unbekannt", "x", "ok")  # darf nicht werfen
        self.assertEqual(tiles.item(1).data(BADGE_LABEL_ROLE), "Länger")
        self.assertEqual(tiles.item(1).data(BADGE_VARIANT_ROLE), "neu")
        # Nicht anklickbar (09.10.2026): keine Auswahl per Maus/Tastatur/API,
        # kein Fokus — den "angewaehlten" Zustand setzt nur der Lauf
        # (set_track_state, tests/test_playlist_track_state.py).
        self.assertEqual(tiles.selectionMode(), QAbstractItemView.SelectionMode.NoSelection)
        self.assertEqual(tiles.focusPolicy(), Qt.FocusPolicy.NoFocus)
        tiles.item(0).setSelected(True)
        tiles.item(2).setSelected(True)
        self.assertEqual(tiles.selected_track_ids(), [])
        QTest.qWait(30)
        self.assertFalse(tiles.grab().isNull())

    def test_no_cover_url_starts_no_download(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles
        tiles = self._keep(PlaylistTiles())
        started = []
        tiles._pool.start = lambda runnable: started.append(runnable)
        tiles.set_tracks(self._tracks(2))
        self.assertEqual(started, [])
        tiles.set_tracks([{"id": "c1", "title": "T", "artist": "A", "duration_ms": 1000, "cover_url": "http://x/c.jpg"},
                          {"id": "c2", "title": "T2", "artist": "A", "duration_ms": 1000, "cover_url": "http://x/c.jpg"}])
        self.assertEqual(len(started), 1, "gleiche URL nur einmal laden")
        # Abonnenten sind LISTENINDIZES (nicht IDs): Dubletten/ID-lose Tracks
        # bekommen so jeder ihr eigenes Cover.
        self.assertEqual(tiles._subscribers["http://x/c.jpg"], [0, 1])

    def test_duplicate_and_missing_ids_each_get_their_cover(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles, COVER_ROLE
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QPixmap, QColor
        tiles = self._keep(PlaylistTiles())
        tiles._pool.start = lambda runnable: None   # kein Netz
        tiles.set_tracks([
            {"id": "abc", "title": "A", "artist": "X", "duration_ms": 1000, "cover_url": "u1"},
            {"id": "abc", "title": "A", "artist": "X", "duration_ms": 1000, "cover_url": "u1"},
            {"id": None, "title": "Local 1", "artist": "X", "duration_ms": 1000, "cover_url": "u2"},
            {"id": None, "title": "Local 2", "artist": "X", "duration_ms": 1000, "cover_url": "u3"},
        ])
        def png(color):
            pm = QPixmap(64, 48); pm.fill(QColor(color))
            buf = QBuffer(); buf.open(QIODevice.OpenModeFlag.WriteOnly); pm.save(buf, "PNG")
            return bytes(buf.data())
        tiles._on_cover_loaded("u1", png("#ff0000"))
        tiles._on_cover_loaded("u3", png("#0000ff"))
        tiles._on_cover_loaded("u2", png("#00ff00"))
        covers = [tiles.item(i).data(COVER_ROLE) for i in range(4)]
        self.assertTrue(all(c is not None and not c.isNull() for c in covers), "jede Kachel hat ein Cover")
        rgb = [c.toImage().pixelColor(5, 5).name() for c in covers]
        self.assertEqual(rgb, ["#ff0000", "#ff0000", "#00ff00", "#0000ff"])
        # Badge trifft ALLE Dubletten derselben ID
        from musicautomate.gui.widgets.beatport_widgets import BADGE_LABEL_ROLE
        tiles.set_track_badge("abc", "Geladen", "ok")
        self.assertEqual([tiles.item(i).data(BADGE_LABEL_ROLE) for i in range(2)], ["Geladen", "Geladen"])

    def test_cover_is_center_cropped_square_not_squashed(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles, TILE_W, COVER_ROLE
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QPixmap, QColor, QPainter
        tiles = self._keep(PlaylistTiles())
        tiles._pool.start = lambda runnable: None
        tiles.set_tracks([{"id": "w", "title": "Wide", "artist": "X", "duration_ms": 1, "cover_url": "wide"}])
        pm = QPixmap(640, 480); pm.fill(QColor("#ffffff"))
        p = QPainter(pm); p.fillRect(0, 0, 80, 480, QColor("#ff0000")); p.fillRect(560, 0, 80, 480, QColor("#0000ff")); p.end()
        buf = QBuffer(); buf.open(QIODevice.OpenModeFlag.WriteOnly); pm.save(buf, "PNG")
        tiles._on_cover_loaded("wide", bytes(buf.data()))
        cover = tiles.item(0).data(COVER_ROLE)
        dpr = tiles.devicePixelRatioF() or 1.0
        self.assertEqual((cover.width(), cover.height()), (round(TILE_W * dpr), round(TILE_W * dpr)), "quadratisch")
        img = cover.toImage()
        # Mitte weiss, die roten/blauen Raender sind weggeschnitten statt hineingequetscht
        self.assertEqual(img.pixelColor(img.width() // 2, img.height() // 2).name(), "#ffffff")
        self.assertEqual(img.pixelColor(2, img.height() // 2).name(), "#ffffff")

    def test_tile_size_and_grid_follow_font(self):
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles, tile_text_height, TILE_W
        from PySide6.QtGui import QFont
        tiles = self._keep(PlaylistTiles())
        small = QFont(tiles.font()); small.setPixelSize(13)
        big = QFont(tiles.font()); big.setPixelSize(22)
        self.assertGreater(tile_text_height(big), tile_text_height(small))
        tiles.setFont(small); QTest.qWait(10)
        grid_small = tiles.gridSize().height()
        tiles.setFont(big); QTest.qWait(10)
        grid_big = tiles.gridSize().height()
        self.assertGreater(grid_big, grid_small, "Gitter waechst mit der Schrift")
        self.assertEqual(grid_big, TILE_W + tile_text_height(big) + 16)
        # Spacing bleibt (Scroll-Rand/-Schritt); der Halo-Test deckt den
        # paintEvent-Clamp ab, den genau dieses Spacing ausloest.
        self.assertEqual(tiles.spacing(), 12)
        # Mindesthoehe bewusst UNTER einer Reihe (halbe Kachel, Rest scrollt) —
        # eine volle Reihe passte in kleinen Fenstern nicht neben das untere
        # Panel (tests/test_playlist_splitter_layout.py).
        self.assertLess(tiles.minimumHeight(), grid_big, "Mindesthoehe unter einer Reihe")
        self.assertGreaterEqual(tiles.minimumHeight(), TILE_W // 2)
        # Cache-Begrenzung: alte URLs fliegen beim naechsten set_tracks raus
        tiles._cover_cache["old"] = tiles.grab()
        tiles.set_tracks([{"id": "n", "title": "N", "artist": "X", "duration_ms": 1, "cover_url": None}])
        self.assertNotIn("old", tiles._cover_cache)

    def test_state_halo_encloses_pill_row_in_short_single_row_viewport(self):
        """Regression 13.10.2026: EINE Kachelreihe und ein Viewport, der
        niedriger als Reihe + 2*spacing ist (Finder-Splitter; hier gescrollt).
        QListView::paintEvent kuerzt option.rect bei LeftToRight-Flow auf
        max(Viewport, Inhalt) - 2*spacing — der Lauf-Halo darf sich daran nicht
        orientieren, sonst endet sein Rand mitten in der Pill-/Laengenzeile.
        Gegenprobe: der Halo bleibt im Item-Rect (Clipping-Bug 09.10.2026)."""
        from musicautomate.gui.widgets.beatport_widgets import PlaylistTiles, TILE_W, TILE_PAD, tile_text_height
        from PySide6.QtGui import QImage
        tiles = self._keep(PlaylistTiles())
        tiles._pool.start = lambda runnable: None
        tiles.resize(600, 150)  # niedriger als eine Reihe
        tiles.set_tracks([{"id": f"t{i}", "title": f"T{i}", "artist": "A", "duration_ms": 187000}
                          for i in range(3)])
        tiles.set_track_state("t1", "done", "UPGRADE")
        tiles.show(); QTest.qWait(20)
        sb = tiles.verticalScrollBar()
        self.assertGreater(sb.maximum(), 0, "eine Reihe ist hoeher als der Viewport -> scrollt")
        sb.setValue(sb.maximum()); QTest.qWait(20)
        rect = tiles.visualItemRect(tiles.item(1))  # volles Item-Rect in Viewport-Koordinaten
        hint = TILE_W + tile_text_height(tiles.font()) + 2 * TILE_PAD
        self.assertEqual(rect.height(), hint, "Item-Rect = sizeHint")
        img = QImage(tiles.viewport().size(), QImage.Format.Format_ARGB32)
        img.fill(0xFF000000)
        tiles.viewport().render(img)

        def greenish(c):
            return c.green() > 120 and c.green() - c.red() > 60

        # Unterster gruener Rand-Pixel unterhalb des Covers, quer ueber die Kachel
        xs = range(rect.left() + 20, rect.right() - 20)
        y_from = max(0, rect.top() + TILE_PAD + TILE_W)
        green_rows = [y for y in range(y_from, min(img.height(), rect.bottom() + 4))
                      if any(greenish(img.pixelColor(x, y)) for x in xs)]
        self.assertTrue(green_rows, "Halo-Rand (gruen) muss unter dem Cover sichtbar sein")
        self.assertLessEqual(max(green_rows), rect.bottom(), "Halo ragt aus dem Item-Rect (Clipping bei update(index))")
        pill_bottom = rect.top() + hint - TILE_PAD - 4  # Unterkante Pill-/Laengenzeile (wie paint)
        self.assertGreaterEqual(max(green_rows), pill_bottom + 2,
                                f"Halo-Rand endet bei y={max(green_rows)}, Pill-Zeile reicht bis {pill_bottom}: "
                                "Rand laeuft durch Mix-Typ und Laenge")


class PlayerBarTests(_QtBase):
    def test_states_and_stop_request(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        bar = self._keep(PlayerBar())
        stops = []
        bar.stop_requested.connect(lambda: stops.append(1))
        self.assertFalse(bar._stop.isEnabled())
        bar.on_run("Genre", "Verarbeite 3/10...", 3, 10, "running")
        self.assertEqual(bar._title.text(), "Verarbeite 3/10...")
        self.assertEqual(bar._sub.text(), "Genre")
        self.assertEqual(bar._bar.maximum(), 10)
        self.assertEqual(bar._bar.value(), 3)
        self.assertTrue(bar._stop.isEnabled())
        bar._stop.click()
        self.assertEqual(stops, [1])
        bar.on_run("Genre", "", 0, 0, "running")
        self.assertEqual(bar._bar.maximum(), 0, "unbestimmt ohne Total")
        self.assertEqual(bar._title.text(), "Genre", "ohne Status faellt der Titel auf das Modul")
        bar.on_run("Genre", "Fertig: 10/10", 10, 10, "done")
        self.assertFalse(bar._stop.isEnabled())
        self.assertEqual(bar._badge.text(), "FERTIG")
        bar.set_idle()
        self.assertEqual(bar._badge.text(), "BEREIT")

    def test_not_stoppable_run_keeps_stop_disabled(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        bar = self._keep(PlayerBar())
        bar.on_run("Export", "Exportiere...", 2, 9, "running", stoppable=False)
        self.assertFalse(bar._stop.isEnabled(), "Export hat keinen Stop-Button — Leiste darf keinen anbieten")
        bar.on_run("Genre", "Verarbeite", 2, 9, "running", stoppable=True)
        self.assertTrue(bar._stop.isEnabled())

    def test_idle_after_a_run_clears_the_counter(self):
        # Export-Page: Pruefung lief (17/17), der Nutzer lehnt den Export ab ->
        # 'idle'. Die Leiste darf dann nicht weiter "17 ... 17" zeigen, als
        # waere ein Lauf halb fertig.
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        bar = self._keep(PlayerBar())
        bar.on_run("Export", "Prüfe Export-Kriterien...", 17, 17, "running", stoppable=False)
        bar.on_run("Export", "17 Dateien gefunden.", 0, 0, "idle", stoppable=False)
        self.assertEqual((bar._left.text(), bar._right.text()), ("0", "—"))
        self.assertEqual(bar._bar.value(), 0)

    def test_long_title_is_elided_with_tooltip_and_badge_keeps_own_height(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        bar = self._keep(PlayerBar())
        bar.resize(900, 64); bar.show(); QTest.qWait(40)
        long = "Fertig: 128 von 130 Dateien verarbeitet - 2 ohne Treffer, siehe Log fuer Details und mehr"
        bar.on_run("Export", long, 130, 130, "done", stoppable=False); QTest.qWait(30)
        shown = bar._title.text()
        self.assertNotEqual(shown, long)
        self.assertTrue(shown.endswith("…"), f"elidiert erwartet, war {shown!r}")
        self.assertEqual(bar._title.toolTip(), long)
        self.assertLess(bar._badge.height(), 40, "Badge in Eigenhoehe, nicht auf 64px gestreckt")
        self.assertLessEqual(abs(bar._badge.geometry().center().y() - bar.height() // 2), 1)

    def test_retranslate_updates_idle_texts(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        from musicautomate.core import i18n
        bar = self._keep(PlayerBar())
        old = i18n.get_language()
        try:
            i18n.set_language("en"); bar.retranslate()
            self.assertEqual(bar._badge.text(), "READY")
            self.assertEqual(bar._title.text(), "No run active")
        finally:
            i18n.set_language(old); bar.retranslate()


class BasePageRunStateTests(_QtBase):
    def _page(self):
        from musicautomate.gui.pages.base_page import BasePage
        page = self._keep(BasePage())
        page._make_header("▶  Titel", "Untertitel")
        page._make_button_row([("▶  Start", "startBtn", lambda: None), ("⏹  Stop", "stopBtn", lambda: None)])
        page._status = QLabel("Bereit")
        page._hero.set_status_label(page._status)
        return page

    def test_buttons_live_in_hero_and_progress_is_hero_bar(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayButton, RunProgressBar
        page = self._page()
        self.assertIsInstance(page._btn_startBtn, PlayButton)
        self.assertIsInstance(page._btn_stopBtn, PlayButton)
        self.assertIsInstance(page._progress, RunProgressBar)
        self.assertIs(page._progress, page._hero.progress)
        self.assertIs(page._make_progress_bar(), page._progress)
        self.assertEqual(page._hero.title.text(), "Titel")

    def test_run_changed_reports_after_pages_updated_their_status(self):
        page = self._page()
        seen = []
        page.run_changed.connect(lambda *a: seen.append(a))
        page._progress_reset(page._progress)
        page._progress.setMaximum(10)
        page._progress.setValue(3)
        page._status.setText("Verarbeite 3/10...")   # Pages: Text NACH setValue
        self.assertEqual(seen, [], "Meldung kommt erst einen Tick spaeter")
        QTest.qWait(30)
        self.assertEqual(seen[-1][2:], (3, 10, "running"))
        # Zaehler-Statustext wird fuer die Player-Leiste durch den Seitentitel
        # ersetzt (die Leiste zeigt den Zaehler selbst).
        self.assertEqual(seen[-1][1], "Titel")
        self.assertEqual(page._hero.stat.text(), "3 / 10")
        page._status.setText("Wird gestoppt...")
        page._progress.setValue(4)
        QTest.qWait(30)
        self.assertEqual(seen[-1][1], "Wird gestoppt...", "Text mit Mehrwert wird durchgereicht")
        page._progress_done(page._progress, success=True)
        page._status.setText("Fertig: 10/10 erkannt")   # Pages setzen den Endtext NACH _progress_done
        before = list(seen)
        # Nach dem Lauf traegt allein die Statuszeile das Ergebnis — keine
        # zweite grosse Kennzahl 'Fertig' mehr darueber.
        self.assertEqual(page._hero.stat.text(), "")
        QTest.qWait(30)
        self.assertGreater(len(seen), len(before), "Endmeldung kommt einen Tick spaeter")
        self.assertEqual(seen[-1][1], "Fertig: 10/10 erkannt")
        self.assertEqual(seen[-1][4], "done")
        self.assertFalse(page._hero.stat.isVisibleTo(page._hero))
        self.assertTrue(page._status.isVisibleTo(page._hero))

    def test_stopped_state_on_failure(self):
        page = self._page()
        page._progress_reset(page._progress)
        page._progress_done(page._progress, success=False)
        QTest.qWait(30)
        self.assertEqual(page._hero.stat.text(), "")
        self.assertTrue(page._status.isVisibleTo(page._hero))
        self.assertTrue(page._hero.progress.isVisibleTo(page._hero))

    def test_status_hidden_while_running_only_if_it_repeats_the_counter(self):
        page = self._page()
        page._progress_reset(page._progress)
        page._progress.setMaximum(10)
        page._progress.setValue(3)
        page._status.setText("Verarbeite 3/10...")   # Pages setzen den Text NACH setValue
        QTest.qWait(30)
        self.assertEqual(page._hero.stat.text(), "3 / 10")
        self.assertFalse(page._status.isVisibleTo(page._hero), "doppelter Zaehler ausgeblendet")
        page._progress.setValue(4)
        page._status.setText("Wird gestoppt...")
        QTest.qWait(30)
        self.assertTrue(page._status.isVisibleTo(page._hero), "Text mit Mehrwert bleibt sichtbar")
        page._progress_done(page._progress, success=False)
        page._status.setText("Abgebrochen: 4/10 verarbeitet")
        QTest.qWait(30)
        self.assertTrue(page._status.isVisibleTo(page._hero), "nach dem Lauf immer sichtbar")

    def test_two_line_status_is_not_clipped_after_run(self):
        page = self._page()
        page.resize(1200, 160); page.show(); QTest.qWait(80)
        page._progress_reset(page._progress)
        page._progress.setMaximum(10); page._progress.setValue(9)
        page._progress_done(page._progress, success=True)
        page._status.setText("Fertig: 9/10 Genres erkannt und geschrieben")
        QTest.qWait(60)
        lbl = page._status
        need = lbl.heightForWidth(lbl.width())
        self.assertGreaterEqual(lbl.height(), need, f"Label {lbl.height()}px, Text braucht {need}px")
        self.assertGreaterEqual(lbl.width(), 280)

    def test_idle_hero_has_no_metric_and_centers_status(self):
        page = self._page()
        page.resize(1200, 160); page.show(); QTest.qWait(80)
        self.assertFalse(page._hero.stat.isVisibleTo(page._hero))
        status_c = page._status.geometry().center().y()
        btn_c = page._btn_startBtn.geometry().center().y()
        self.assertLessEqual(abs(status_c - btn_c), 4, f"Status {status_c} vs Button {btn_c}")


class GenreColumnDelegateTests(_QtBase):
    def test_genre_column_has_pills_and_enter_advance(self):
        from musicautomate.gui.pages.genre_page import GenrePage, _EnterAdvancePillDelegate, _EnterAdvanceDelegate
        from musicautomate.gui.widgets.beatport_widgets import PillDelegate, BadgeDelegate
        page = self._keep(GenrePage())
        col2 = page._table.itemDelegateForColumn(2)
        self.assertIsInstance(col2, _EnterAdvancePillDelegate)
        self.assertIsInstance(col2, PillDelegate)
        self.assertTrue(hasattr(col2, "enter_committed"))
        self.assertIsInstance(page._table.itemDelegateForColumn(1), _EnterAdvanceDelegate)
        self.assertIsInstance(page._table.itemDelegateForColumn(3), BadgeDelegate)


if __name__ == "__main__":
    unittest.main()
