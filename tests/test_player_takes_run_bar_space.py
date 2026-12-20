"""Kein Lauf aktiv -> der Vorhoer-Player nimmt den Platz der Lauf-Leiste mit
(20.12.2026).

Unten im Fenster stehen zwei Leisten: der Vorhoer-Player (84 px, nur wenn
etwas geladen ist) und darunter die Lauf-Leiste (64 px, immer; ohne Lauf
"Kein Lauf aktiv"). Regel im Hauptfenster (MainWindow._sync_bottom_bars):

    Player offen und kein Lauf laeuft  -> Lauf-Leiste weg, Player gross (148 px)
    Player offen und ein Lauf laeuft   -> Player klein, Lauf-Leiste darunter
    Player zu                          -> Lauf-Leiste wie bisher

Die Hoehe des Bereichs unten ist mit offenem Player in beiden Faellen gleich
(84 + 64 = 148) — die Seite darueber springt nicht. In der grossen Ansicht
steht das Cover links ueber die ganze Hoehe, die Zeitleiste laeuft darunter
ueber die ganze Breite, der Titel darf zwei Zeilen haben; Knoepfe,
Lautstaerke, Geraeteliste und Schliessen bleiben waagerecht, wo sie sind.

Fake-Backend/-Config aus tests/test_preview_player.py, Fenster-Aufbau aus
tests/test_beatport_wiring.py.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_player_takes_run_bar_space.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from tests.test_preview_player import _QT_OK, _Base

if _QT_OK:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPoint, Qt
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from tests.test_beatport_wiring import _WindowBase
    from tests.test_preview_player import DEVICES, _FakeAudio, _FakePlayer
else:  # pragma: no cover - ohne Qt werden die Klassen uebersprungen
    _WindowBase = unittest.TestCase


LONG_TITLE = "Ein ausgesprochen langer Titel der nicht passt (Original Extended Club Mix) und noch viel mehr Text dahinter"


def _png(width=200, height=120) -> bytes:
    pixmap = QPixmap(width, height)
    pixmap.fill(QColor("#c0392b"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buffer, "PNG")
    buffer.close()
    return bytes(data)


def _geo(widget, ancestor):
    """Geometrie eines Kind-Widgets in Koordinaten des Vorfahren."""
    top_left = widget.mapTo(ancestor, QPoint(0, 0))
    return (top_left.x(), top_left.y(), widget.width(), widget.height())


def _center_x(widget, ancestor) -> int:
    return widget.mapTo(ancestor, QPoint(widget.width() // 2, 0)).x()


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class PlayerLargeViewTests(_Base):
    WIDTH = 1200

    def setUp(self):
        super().setUp()
        self.player = self._player()
        self.pp_mod = self.pp

    def _open(self, width=None, expanded=False):
        player = self.player
        self.assertTrue(player.play(self.a))
        player.set_expanded(expanded)
        player.resize(width or self.WIDTH, player.height())
        player.show()
        QApplication.processEvents()
        return player

    # -- Ausgangslage: ohne Hauptfenster bleibt der Player die 84-px-Leiste --
    def test_standalone_player_is_the_compact_bar(self):
        pp = self.pp_mod
        player = self._open()
        self.assertFalse(player.is_expanded())
        self.assertEqual(player.height(), pp.BAR_H)
        self.assertEqual(pp.BAR_H, 84)
        self.assertEqual(player.layout().count(), 3)            # links | Mitte | rechts
        self.assertIs(player._cover.parentWidget(), player._left_box)
        self.assertIs(player._text_box.parentWidget(), player._left_box)
        self.assertIs(player._timeline.parentWidget(), player._center)
        self.assertEqual(player._cover.size().width(), pp.COVER_PX)
        self.assertEqual(player._title.shown_lines(), [player._title.text()])

    def test_large_height_is_player_plus_run_bar(self):
        from musicautomate.gui.widgets.beatport_widgets import PlayerBar
        pp = self.pp_mod
        bar = PlayerBar()
        self.addCleanup(bar.deleteLater)
        self.assertEqual(pp.RUN_BAR_H, bar.height())
        self.assertEqual(pp.EXPANDED_H, pp.BAR_H + bar.height())

    # -- grosse Ansicht ---------------------------------------------------
    def test_large_view_grows_and_places_cover_and_timeline(self):
        pp = self.pp_mod
        player = self._open(expanded=True)
        self.assertTrue(player.is_expanded())
        self.assertEqual(player.height(), pp.EXPANDED_H)
        self.assertEqual(player.property("expanded"), True)
        # Cover: links, ueber die ganze Hoehe (mit Rand)
        self.assertEqual(_geo(player._cover, player),
                         (pp.BAR_MARGIN, pp.BAR_MARGIN, pp.COVER_PX_LARGE, pp.COVER_PX_LARGE))
        self.assertEqual(pp.COVER_PX_LARGE, pp.EXPANDED_H - 2 * pp.BAR_MARGIN)
        # Zeitleiste: unter der Hauptzeile, von der Cover-Kante bis zum rechten Rand
        x, y, w, h = _geo(player._timeline, player)
        self.assertEqual(x, pp.BAR_MARGIN + pp.COVER_PX_LARGE + pp.COVER_GAP_LARGE)
        self.assertEqual(x + w, player.width() - pp.BAR_MARGIN)
        self.assertGreaterEqual(y, pp.BAR_H)
        self.assertLessEqual(y + h, pp.EXPANDED_H)
        self.assertLessEqual(abs((y + h / 2) - pp.TIMELINE_CENTER_Y), 1)
        self.assertTrue(player._timeline.isVisible())
        self.assertTrue(player._seek.isVisible())
        # Titelblock: rechts vom Cover, endet vor dem Zurueck-Knopf
        tx, _ty, tw, _th = _geo(player._text_box, player)
        self.assertEqual(tx, x)
        self.assertLess(tx + tw, _geo(player._prev, player)[0])
        self.assertTrue(player._title.isVisible())

    def test_large_view_is_wider_for_the_timeline_than_the_bar(self):
        player = self._open()
        compact_width = player._seek.width()
        player.set_expanded(True)
        QApplication.processEvents()
        self.assertGreater(player._seek.width(), compact_width + 200)

    def test_controls_keep_their_horizontal_place(self):
        """Play, Lautstaerke, Geraeteliste und Schliessen wandern beim Wechsel
        nicht zur Seite — nur die Hoehe aendert sich. Zurueck/Weiter ruecken
        mit den groesseren Knoepfen gleichmaessig um Play herum."""
        player = self._open()
        names = ("_toggle", "_volume", "_mute", "_device", "_close")
        widgets = [getattr(player, n) for n in names]
        before = [_center_x(w, player) for w in widgets]
        player.set_expanded(True)
        QApplication.processEvents()
        after = [_center_x(w, player) for w in widgets]
        for name, a, b in zip(names, before, after):
            self.assertLessEqual(abs(a - b), 1, (name, a, b))
        play = _center_x(player._toggle, player)
        left, right = _center_x(player._prev, player), _center_x(player._next, player)
        self.assertLess(left, play)
        self.assertLessEqual(abs((play - left) - (right - play)), 1, (left, play, right))
        # und alles bleibt in der oberen Zeile
        for w in widgets + [player._prev, player._next]:
            self.assertLess(_geo(w, player)[1] + w.height(), self.pp_mod.BAR_H + 1)

    def test_buttons_are_larger_in_the_large_view(self):
        pp = self.pp_mod
        player = self._open()
        self.assertEqual(player._toggle.width(), pp.PLAY_BTN)
        player.set_expanded(True)
        self.assertEqual(player._toggle.width(), pp.PLAY_BTN_LARGE)
        self.assertEqual(player._prev.width(), pp.SKIP_BTN_LARGE)
        self.assertEqual(player._next.width(), pp.SKIP_BTN_LARGE)
        player.set_expanded(False)
        self.assertEqual(player._toggle.width(), pp.PLAY_BTN)
        self.assertEqual(player._prev.width(), pp.SKIP_BTN)

    def test_round_trip_restores_the_bar_exactly(self):
        pp = self.pp_mod
        player = self._open()
        watched = (player._cover, player._text_box, player._title, player._sub, player._timeline,
                   player._seek, player._toggle, player._prev, player._next)
        before = [_geo(w, player) for w in watched]
        for _ in range(3):
            player.set_expanded(True)
            QApplication.processEvents()
            player.set_expanded(False)
            QApplication.processEvents()
        self.assertEqual([_geo(w, player) for w in watched], before)
        self.assertEqual(player.height(), pp.BAR_H)
        self.assertEqual(player.layout().count(), 3)
        self.assertIs(player._cover.parentWidget(), player._left_box)
        self.assertIs(player._text_box.parentWidget(), player._left_box)
        self.assertIs(player._timeline.parentWidget(), player._center)
        self.assertEqual(player._left_row.count(), 2)            # Cover + Titelblock, kein Rest
        self.assertIn(player.property("expanded"), (False, None))
        self.assertEqual(player._title.shown_lines(), [player._title.text()])

    def test_set_expanded_twice_is_a_noop(self):
        player = self._open(expanded=True)
        geo = _geo(player._timeline, player)
        player.set_expanded(True)
        QApplication.processEvents()
        self.assertEqual(_geo(player._timeline, player), geo)
        self.assertEqual(player._left_row.count(), 0)

    def test_large_view_follows_the_window_width(self):
        pp = self.pp_mod
        player = self._open(expanded=True)
        for width in (900, 1600, 1100):
            player.resize(width, player.height())
            QApplication.processEvents()
            x, _y, w, _h = _geo(player._timeline, player)
            self.assertEqual(x + w, width - pp.BAR_MARGIN, width)
            tx, _ty, tw, _th = _geo(player._text_box, player)
            self.assertLess(tx + tw, _geo(player._prev, player)[0], width)

    def test_large_view_can_be_set_before_the_player_is_shown(self):
        pp = self.pp_mod
        player = self.player
        player.set_expanded(True)
        self.assertTrue(player.isHidden())                       # gross heisst nicht sichtbar
        self.assertTrue(player.play(self.a))
        player.resize(self.WIDTH, player.height())
        player.show()
        QApplication.processEvents()
        self.assertEqual(player.height(), pp.EXPANDED_H)
        self.assertEqual(_geo(player._cover, player)[:2], (pp.BAR_MARGIN, pp.BAR_MARGIN))
        self.assertTrue(player._cover.isVisible())
        self.assertTrue(player._timeline.isVisible())

    # -- Cover ------------------------------------------------------------
    def test_cover_is_rendered_again_in_the_size_of_the_view(self):
        pp = self.pp_mod
        player = self._open()
        player._set_cover(_png())
        self.assertEqual(player._cover.pixmap().width(), pp.COVER_PX)
        self.assertFalse(player._cover.property("placeholder"))
        player.set_expanded(True)
        self.assertEqual((player._cover.pixmap().width(), player._cover.pixmap().height()),
                         (pp.COVER_PX_LARGE, pp.COVER_PX_LARGE))
        self.assertFalse(player._cover.property("placeholder"))
        player.set_expanded(False)
        self.assertEqual(player._cover.pixmap().width(), pp.COVER_PX)

    def test_placeholder_cover_stays_a_placeholder(self):
        player = self._open()
        self.assertTrue(player._cover.property("placeholder"))
        small = player._cover.pixmap().width()
        player.set_expanded(True)
        self.assertTrue(player._cover.property("placeholder"))
        self.assertGreater(player._cover.pixmap().width(), small)
        player.set_expanded(False)
        self.assertEqual(player._cover.pixmap().width(), small)

    # -- Titel ------------------------------------------------------------
    def test_long_title_gets_two_lines_and_an_ellipsis_in_the_large_view(self):
        player = self._open(width=1100, expanded=True)
        player._title.setText(LONG_TITLE)
        QApplication.processEvents()
        lines = player._title.shown_lines()
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[-1].endswith("…"), lines)
        self.assertTrue(LONG_TITLE.startswith(lines[0]), lines)
        metrics = player._title.fontMetrics()
        for line in lines:
            self.assertLessEqual(metrics.horizontalAdvance(line), player._title.contentsRect().width(), line)
        # der Titelblock ragt nicht in die Knoepfe
        tx, _ty, tw, _th = _geo(player._text_box, player)
        self.assertLess(tx + tw, _geo(player._prev, player)[0])

    def test_short_title_stays_one_line_in_the_large_view(self):
        player = self._open(expanded=True)
        self.assertEqual(player._title.shown_lines(), ["Alpha"])
        self.assertEqual(player._sub.shown_lines(), ["Artist"])

    def test_long_artist_is_cut_with_an_ellipsis_in_the_large_view(self):
        player = self._open(width=1100, expanded=True)
        player._sub.setText("Ein sehr langer Kuenstlername feat. Noch Jemand & Dritter & Vierter & Fuenfter & Sechster")
        QApplication.processEvents()
        lines = player._sub.shown_lines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith("…"), lines)

    def test_bar_keeps_the_unshortened_single_line(self):
        player = self._open(width=1100)
        player._title.setText(LONG_TITLE)
        QApplication.processEvents()
        self.assertEqual(player._title.shown_lines(), [LONG_TITLE])

    # -- Bedienung in der grossen Ansicht -----------------------------------
    def test_click_on_the_wide_timeline_seeks(self):
        player = self._open(expanded=True)
        self.fake.durationChanged.emit(200_000)
        seek = player._seek
        QApplication.processEvents()
        QTest.mouseClick(seek, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(seek.width() * 0.75), seek.height() // 2))
        self.assertTrue(any(c.startswith("seek:") for c in self.fake.calls), self.fake.calls)
        self.assertGreater(self.fake.pos, 120_000)
        self.assertLess(self.fake.pos, 180_000)

    def test_buttons_work_in_the_large_view(self):
        player = self._open(expanded=True)
        self.assertTrue(player.is_playing())
        QTest.mouseClick(player._toggle, Qt.MouseButton.LeftButton)
        self.assertFalse(player.is_playing())
        QTest.mouseClick(player._close, Qt.MouseButton.LeftButton)
        self.assertTrue(player.isHidden())
        self.assertEqual(player.current_path(), "")

    # -- Meldung "Leiste sichtbar" ------------------------------------------
    def test_shown_changed_reports_open_and_close_once_each(self):
        player = self.player
        seen = []
        player.shown_changed.connect(seen.append)
        self.assertTrue(player.play(self.a))
        self.assertEqual(seen, [True])
        self.assertTrue(player.play(self.b))                     # schon offen: keine zweite Meldung
        self.assertTrue(player.play(self.b))
        self.assertEqual(seen, [True])
        player.release()
        self.assertEqual(seen, [True, False])
        player.release()                                         # schon zu
        self.assertEqual(seen, [True, False])
        self.assertTrue(player.play(self.a))
        self.assertEqual(seen, [True, False, True])

    def test_missing_file_does_not_report_shown(self):
        player = self.player
        seen = []
        player.shown_changed.connect(seen.append)
        self.assertFalse(player.play(os.path.join(self._tmp.name, "fehlt.mp3")))
        self.assertEqual(seen, [])
        self.assertTrue(player.isHidden())


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class BottomBarsInTheWindowTests(_WindowBase):
    """Hauptfenster: wer bekommt den Platz unten?"""

    def setUp(self):
        super().setUp()
        self.track = os.path.join(self._tmp.name, "Artist - Alpha.mp3")
        self.other = os.path.join(self._tmp.name, "Artist - Beta.mp3")
        for path in (self.track, self.other):
            open(path, "wb").close()

    def _win(self, width=1400, height=900):
        w = self._window(width, height)
        player = w._preview_player
        fakes = []

        def factory(parent):
            fakes.append(_FakePlayer(parent))
            return fakes[-1], _FakeAudio()

        player._backend_factory = factory
        player._devices_source = lambda: list(DEVICES)
        self.addCleanup(player._volume_save_timer.stop)
        self.addCleanup(player.release)
        return w

    def _settle(self):
        QTest.qWait(30)

    def _bottom(self, w):
        """(Hoehe Player, Hoehe Lauf-Leiste) — 0 fuer eine ausgeblendete Leiste."""
        player, bar = w._preview_player, w._player_bar
        return (0 if player.isHidden() else player.height(), 0 if bar.isHidden() else bar.height())

    def _run(self, w, state="running", current=3, total=10):
        w._player_bar.on_run("Finder", "Suche Tracks ...", current, total, state)
        self._settle()

    def test_without_player_the_run_bar_stays_as_it_was(self):
        w = self._win()
        self.assertEqual(self._bottom(w), (0, 64))
        self.assertTrue(w._player_bar.isVisible())
        self.assertFalse(w._preview_player.is_expanded())
        self._run(w)
        self.assertEqual(self._bottom(w), (0, 64))
        self._run(w, "done", 10, 10)
        self.assertEqual(self._bottom(w), (0, 64))

    def test_player_without_a_run_takes_the_run_bar_space(self):
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win()
        self.assertTrue(w._preview_player.play(self.track))
        self._settle()
        self.assertTrue(w._preview_player.is_expanded())
        self.assertEqual(self._bottom(w), (pp.EXPANDED_H, 0))
        self.assertTrue(w._preview_player.isVisible())
        self.assertFalse(w._player_bar.isVisible())
        # der Player reicht bis an den unteren Fensterrand der rechten Seite
        player = w._preview_player
        self.assertEqual(player.mapTo(w, QPoint(0, player.height())).y(),
                         w._player_bar.parentWidget().mapTo(w, QPoint(0, w._player_bar.parentWidget().height())).y())

    def test_a_starting_run_gets_its_bar_back_and_the_player_shrinks(self):
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win()
        w._preview_player.play(self.track)
        self._settle()
        self._run(w)
        self.assertFalse(w._preview_player.is_expanded())
        self.assertEqual(self._bottom(w), (pp.BAR_H, 64))
        self.assertTrue(w._player_bar.isVisible())
        self.assertTrue(w._player_bar.is_running())
        # Fortschritt aendert nichts an der Aufteilung
        self._run(w, "running", 7, 10)
        self.assertEqual(self._bottom(w), (pp.BAR_H, 64))

    def test_when_the_run_ends_the_player_takes_the_space_again(self):
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win()
        w._preview_player.play(self.track)
        self._run(w)
        for end_state in ("done", "stopped"):
            self._run(w, "running")
            self.assertEqual(self._bottom(w), (pp.BAR_H, 64), end_state)
            self._run(w, end_state, 10, 10)
            self.assertEqual(self._bottom(w), (pp.EXPANDED_H, 0), end_state)
            self.assertTrue(w._preview_player.is_expanded())

    def test_closing_the_player_brings_the_run_bar_back(self):
        w = self._win()
        w._preview_player.play(self.track)
        self._settle()
        QTest.mouseClick(w._preview_player._close, Qt.MouseButton.LeftButton)
        self._settle()
        self.assertEqual(self._bottom(w), (0, 64))
        self.assertTrue(w._player_bar.isVisible())
        self.assertFalse(w._preview_player.is_expanded())        # naechstes Oeffnen beginnt sauber
        w._preview_player.play(self.other)
        self._settle()
        self.assertEqual(self._bottom(w)[1], 0)
        self.assertTrue(w._preview_player.is_expanded())

    def test_opening_the_player_during_a_run_keeps_both_bars(self):
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win()
        self._run(w)
        w._preview_player.play(self.track)
        self._settle()
        self.assertEqual(self._bottom(w), (pp.BAR_H, 64))
        self.assertFalse(w._preview_player.is_expanded())

    def test_the_area_above_does_not_jump(self):
        """Mit offenem Player ist der Bereich unten immer 148 px hoch — ob ein
        Lauf laeuft oder nicht. Die Seite darueber behaelt ihre Hoehe."""
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win()
        w._preview_player.play(self.track)
        self._settle()
        above = w._player_bar.parentWidget().layout().itemAt(0).widget()
        heights = set()
        for state in ("running", "done", "running", "stopped"):
            self._run(w, state)
            heights.add(above.height())
            self.assertEqual(sum(self._bottom(w)), pp.EXPANDED_H, state)
        self.assertEqual(len(heights), 1, heights)

    def test_a_page_run_drives_the_bars(self):
        """Der echte Weg: eine Seite meldet ihren Lauf (run_changed)."""
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win()
        w._preview_player.play(self.track)
        self._settle()
        self.assertEqual(self._bottom(w), (pp.EXPANDED_H, 0))
        page = w._ensure_page(1)
        page._set_running(True)
        page._progress_reset(page._progress)
        page._progress.setMaximum(5)
        page._progress.setValue(1)
        page._status.setText("Cover 1/5")
        QTest.qWait(60)
        self.assertEqual(self._bottom(w), (pp.BAR_H, 64))
        page._set_running(False)
        page._set_run_state("done")
        QTest.qWait(60)
        self.assertEqual(self._bottom(w), (pp.EXPANDED_H, 0))
        self.assertFalse(w._player_bar.is_running())

    def test_language_change_keeps_the_split(self):
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win()
        w._preview_player.play(self.track)
        self._settle()
        w._retranslate_chrome()
        self._settle()
        self.assertEqual(self._bottom(w), (pp.EXPANDED_H, 0))
        w._preview_player.release()
        self._settle()
        w._retranslate_chrome()
        self._settle()
        self.assertEqual(self._bottom(w), (0, 64))

    def test_narrow_window_still_fits(self):
        from musicautomate.gui.widgets import preview_player as pp
        w = self._win(1100, 720)
        player = w._preview_player
        player.play(self.track)
        player._title.setText(LONG_TITLE)
        self._settle()
        self.assertEqual(self._bottom(w), (pp.EXPANDED_H, 0))
        x, _y, width, _h = _geo(player._timeline, player)
        self.assertEqual(x + width, player.width() - pp.BAR_MARGIN)
        tx, _ty, tw, _th = _geo(player._text_box, player)
        self.assertLess(tx + tw, _geo(player._prev, player)[0])
        self.assertLessEqual(len(player._title.shown_lines()), 2)


if __name__ == "__main__":
    unittest.main()
