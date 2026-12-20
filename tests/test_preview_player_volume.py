"""Lautstaerke-Regler des Vorhoer-Players (Anforderung vom 22.11.2026: dem
Player fehlte ein kleiner Lautstaerke-Regler).

Rechts in der Leiste: [Lautsprecher] [Regler] [Ausgabegeraet] [x]. Der
Lautsprecher schaltet stumm (Regler auf 0) und zurueck auf die vorige
Stellung; sein Symbol folgt der Stellung (volume-x / volume-1 / volume-2).
Reglerstellung 0-100 % -> QAudioOutput ueber QtAudio.convertVolume
(logarithmisch -> linear), live auch waehrend der Wiedergabe. Gemerkt in der
Config wie das Ausgabegeraet — gespeichert beim Loslassen bzw. kurz nach
Mausrad/Pfeiltasten, nicht pro Drag-Pixel.

Fake-Backend, Fake-Config und Fake-Geraete aus tests/test_preview_player.py.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_preview_player_volume.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import contextlib
import sys
import unittest
from unittest import mock

from tests.test_preview_player import _QT_OK, _Base

if _QT_OK:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtMultimedia import QtAudio
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from tests.test_preview_player import _FakeDevice


def _qt_curve(level: int) -> float:
    scale = QtAudio.VolumeScale
    return max(0.0, float(QtAudio.convertVolume(level / 100.0, scale.LogarithmicVolumeScale,
                                                scale.LinearVolumeScale)))


@contextlib.contextmanager
def _without_qtmultimedia():
    """Import von PySide6.QtMultimedia scheitern lassen (None in sys.modules)
    — ohne sys.modules zu leeren (mock.patch.dict raeumt per clear() auf)."""
    name = "PySide6.QtMultimedia"
    saved = sys.modules.get(name)
    sys.modules[name] = None
    try:
        yield
    finally:
        if saved is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = saved


def _wheel(widget, dy: int = 0, dx: int = 0, modifiers=None):
    pos = QPointF(widget.width() / 2, widget.height() / 2)
    event = QWheelEvent(pos, QPointF(widget.mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(dx, dy),
                        Qt.MouseButton.NoButton, modifiers or Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    return event


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class VolumeCurveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # get_icon rendert in ein QPixmap — ohne QApplication stuerzt Qt ab.
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.widgets import preview_player as pp
        self.pp = pp

    def test_curve_is_qtaudio_log_to_linear(self):
        for level in (1, 5, 25, 50, 70, 90, 99):
            with self.subTest(level=level):
                self.assertAlmostEqual(self.pp.output_volume(level), _qt_curve(level), places=6)
        self.assertEqual(self.pp.output_volume(0), 0.0)
        self.assertEqual(self.pp.output_volume(100), 1.0)
        # Gehoerrichtig, nicht linear: die Reglermitte ist deutlich leiser als 0.5.
        self.assertLess(self.pp.output_volume(50), 0.25)

    def test_curve_rises_monotonically_and_clamps(self):
        values = [self.pp.output_volume(level) for level in range(101)]
        self.assertEqual(values, sorted(values))
        self.assertLess(values[98], values[99])
        self.assertEqual(self.pp.output_volume(150), 1.0)
        self.assertEqual(self.pp.output_volume(-5), 0.0)
        self.assertEqual(self.pp.output_volume("laut"), 1.0)

    def test_fallback_without_qtmultimedia_matches_qt(self):
        expected = [_qt_curve(level) for level in range(101)]
        with _without_qtmultimedia():
            with self.assertRaises(ImportError):
                from PySide6.QtMultimedia import QtAudio as _probe  # noqa: F401
            fallback = [self.pp.output_volume(level) for level in range(101)]
        for level, (want, got) in enumerate(zip(expected, fallback)):
            self.assertAlmostEqual(got, want, places=6, msg=f"Stellung {level}")

    def test_icon_follows_the_level(self):
        from musicautomate.gui.icons import get_icon
        cases = {0: "volume-x", 1: "volume-1", 49: "volume-1", 50: "volume-2", 100: "volume-2"}
        for level, name in cases.items():
            with self.subTest(level=level):
                self.assertEqual(self.pp.volume_icon_name(level), name)
        for name in set(cases.values()):
            self.assertFalse(get_icon(name, "#b3b3b3", 16).isNull(), f"Icon {name} fehlt in icons.py")


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class VolumeControlTests(_Base):
    def setUp(self):
        super().setUp()
        self.player = self._player()

    @property
    def slider(self):
        return self.player._volume

    # -- Regler -> Ausgabe ------------------------------------------------------

    def test_default_is_full_volume(self):
        self.assertEqual(self.player.volume(), 100)
        self.assertEqual(self.player._mute._icon_name, "volume-2")
        self.assertEqual(self.slider.toolTip(), "Lautstärke: 100 %")
        self.assertEqual(self.player._mute.toolTip(), "Stummschalten")
        self.player.play(self.a)
        self.assertEqual(self.audio.volumes, [1.0])
        self.assertEqual(self.cfg.saves, 0)   # Start/Abspielen schreibt nichts

    def test_slider_sets_audio_volume_through_the_curve(self):
        self.player.play(self.a)
        self.slider.setValue(50)
        self.assertAlmostEqual(self.audio.volumes[-1], _qt_curve(50), places=6)
        self.slider.setValue(0)
        self.assertEqual(self.audio.volumes[-1], 0.0)
        self.slider.setValue(100)
        self.assertEqual(self.audio.volumes[-1], 1.0)

    def test_live_change_while_playing_keeps_playing(self):
        self.player.play(self.a)
        self.fake.calls.clear()
        self.player.set_volume(30)
        self.assertAlmostEqual(self.audio.volumes[-1], _qt_curve(30), places=6)
        self.assertTrue(self.player.is_playing())
        self.assertEqual(self.fake.calls, [])   # kein stop/seek/setSource
        self.assertEqual(self.player.current_path(), self.a)

    def test_value_set_before_backend_is_applied_on_creation(self):
        self.player.set_volume(20)
        self.assertIsNone(self.fake)            # Backend gibt es noch nicht
        self.player.play(self.a)
        self.assertEqual(len(self.audio.volumes), 1)
        self.assertAlmostEqual(self.audio.volumes[0], _qt_curve(20), places=6)

    def test_drag_is_live_and_saves_once_on_release(self):
        self.player.play(self.a)
        self.slider.setSliderDown(True)          # wie ein echter Drag
        for value in (80, 60, 40):
            self.slider.setValue(value)
            self.assertAlmostEqual(self.audio.volumes[-1], _qt_curve(value), places=6)
        self.assertFalse(self.player._volume_save_timer.isActive())
        self.assertEqual(self.cfg.saves, 0)
        self.slider.setSliderDown(False)         # Loslassen
        self.assertEqual(self.cfg.saves, 1)
        self.assertEqual(self.cfg.data["preview_volume"], 40)
        self.assertEqual(self.cfg.data["preview_volume_restore"], 40)

    def test_click_on_the_groove_jumps_there(self):
        self.player.play(self.a)
        self.player.resize(1400, 84)
        QApplication.processEvents()
        self.slider.setValue(0)
        width = self.slider.width()
        self.assertEqual(width, self.pp.VOLUME_W)
        QTest.mouseClick(self.slider, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(width * 0.75), self.slider.height() // 2))
        self.assertGreater(self.slider.value(), 60)
        self.assertLess(self.slider.value(), 90)
        self.assertAlmostEqual(self.audio.volumes[-1], _qt_curve(self.slider.value()), places=6)

    # -- Mausrad / Tasten -------------------------------------------------------

    def test_wheel_steps_five_percent_per_notch(self):
        self.slider.setValue(50)
        self.assertTrue(_wheel(self.slider, dy=120).isAccepted())
        self.assertEqual(self.slider.value(), 55)
        _wheel(self.slider, dy=-120)
        self.assertEqual(self.slider.value(), 50)
        _wheel(self.slider, dy=360)                  # drei Rasten auf einmal
        self.assertEqual(self.slider.value(), 65)
        # Strg/Umschalt: QSlider machte daraus einen PageStep — hier nicht.
        _wheel(self.slider, dy=120, modifiers=Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.slider.value(), 70)
        _wheel(self.slider, dx=-120)                 # Touchpad nach rechts
        self.assertEqual(self.slider.value(), 75)

    def test_fine_touchpad_deltas_add_up_to_one_step(self):
        self.slider.setValue(50)
        _wheel(self.slider, dy=60)
        self.assertEqual(self.slider.value(), 50)
        _wheel(self.slider, dy=60)
        self.assertEqual(self.slider.value(), 55)
        _wheel(self.slider, dy=40)
        _wheel(self.slider, dy=-40)                  # Richtungswechsel hebt auf
        _wheel(self.slider, dy=60)
        self.assertEqual(self.slider.value(), 55)

    def test_wheel_stops_at_the_ends(self):
        self.slider.setValue(100)
        _wheel(self.slider, dy=120)
        self.assertEqual(self.slider.value(), 100)
        self.slider.setValue(5)
        _wheel(self.slider, dy=-240)
        self.assertEqual(self.slider.value(), 0)
        self.assertEqual(self.player._mute._icon_name, "volume-x")

    def test_arrow_keys_step_five_percent(self):
        self.slider.setValue(50)
        for key, expected in ((Qt.Key.Key_Right, 55), (Qt.Key.Key_Up, 60),
                              (Qt.Key.Key_Left, 55), (Qt.Key.Key_Down, 50)):
            QTest.keyClick(self.slider, key)
            self.assertEqual(self.slider.value(), expected, key)

    # -- Stumm ------------------------------------------------------------------

    def test_mute_toggle_restores_previous_level_and_icons(self):
        self.player.play(self.a)
        self.player.set_volume(70)
        self.assertEqual(self.player._mute._icon_name, "volume-2")
        self.player.set_volume(30)
        self.assertEqual(self.player._mute._icon_name, "volume-1")
        self.player._mute.click()
        self.assertTrue(self.player.is_muted())
        self.assertEqual(self.player.volume(), 0)
        self.assertEqual(self.player._mute._icon_name, "volume-x")
        self.assertEqual(self.slider.toolTip(), "Ton aus")
        self.assertEqual(self.player._mute.toolTip(), "Ton an")
        self.assertEqual(self.audio.volumes[-1], 0.0)
        self.assertTrue(self.player.is_playing())    # stumm, nicht pausiert
        # Eindeutige Aktion: sofort gespeichert, ohne die Pause abzuwarten.
        self.assertEqual(self.cfg.saves, 1)
        self.assertEqual(self.cfg.data["preview_volume"], 0)
        self.assertEqual(self.cfg.data["preview_volume_restore"], 30)
        self.assertFalse(self.player._volume_save_timer.isActive())
        self.player._mute.click()
        self.assertEqual(self.player.volume(), 30)
        self.assertEqual(self.player._mute._icon_name, "volume-1")
        self.assertAlmostEqual(self.audio.volumes[-1], _qt_curve(30), places=6)
        self.assertEqual(self.cfg.saves, 2)
        self.assertEqual(self.cfg.data["preview_volume"], 30)

    def test_mute_survives_a_restart_and_unmutes_to_the_saved_level(self):
        self.player.set_volume(35)
        self.player.toggle_mute()
        player = self._player()                      # "Neustart" mit derselben Config
        self.assertEqual(player.volume(), 0)
        self.assertEqual(player._mute._icon_name, "volume-x")
        player.toggle_mute()
        self.assertEqual(player.volume(), 35)

    def test_drag_to_zero_then_click_restores_the_last_saved_level(self):
        self.player.set_volume(60)
        self.player.release()                        # ausstehende Speicherung erledigen
        self.slider.setSliderDown(True)
        self.slider.setValue(0)
        self.slider.setSliderDown(False)
        self.assertEqual(self.cfg.data["preview_volume"], 0)
        self.assertEqual(self.cfg.data["preview_volume_restore"], 60)
        self.player._mute.click()
        self.assertEqual(self.player.volume(), 60)

    def test_volume_survives_device_switch_and_hotplug(self):
        # Review 22.11.2026: ein Wechsel des Ausgabegeraets (Combo bzw.
        # Hot-Plug-Refresh) darf die Lautstaerke nicht auf 1.0 zuruecksetzen —
        # auch nicht, falls er kuenftig ein neues QAudioOutput baut.
        self.player.play(self.a)
        self.player.set_volume(30)
        expected = _qt_curve(30)
        self.player._device.setCurrentIndex(1)
        self.assertEqual(self.audio.devices[-1].description(), "HDMI-Ausgang")
        self.assertAlmostEqual(self.audio.volumes[-1], expected, places=6)
        self.player._populate_devices()              # Hot-Plug-Refresh
        self.assertEqual(self.audio.devices[-1].description(), "HDMI-Ausgang")
        self.assertAlmostEqual(self.audio.volumes[-1], expected, places=6)
        self.assertEqual(self.player.volume(), 30)
        self.assertEqual(self.player._mute._icon_name, "volume-1")
        self.assertTrue(self.player.is_playing())

    def test_unmute_without_saved_level_uses_the_default(self):
        self.cfg.data["preview_volume"] = 0          # alter Stand ohne restore-Key
        player = self._player()
        self.assertTrue(player.is_muted())
        player.toggle_mute()
        self.assertEqual(player.volume(), self.pp.DEFAULT_VOLUME)

    # -- Config ---------------------------------------------------------------

    def test_saved_level_is_restored_on_a_new_player(self):
        self.cfg.data["preview_volume"] = 40
        player = self._player()
        self.assertEqual(player.volume(), 40)
        self.assertEqual(player._mute._icon_name, "volume-1")
        self.assertEqual(player._volume.toolTip(), "Lautstärke: 40 %")
        self.assertEqual(self.cfg.saves, 0)          # Wiederherstellen schreibt nicht
        player.play(self.a)
        self.assertAlmostEqual(self.audio.volumes[-1], _qt_curve(40), places=6)

    def test_broken_config_values_fall_back(self):
        for stored, expected in (("laut", 100), (None, 100), (250, 100), (-5, 0), (70.0, 70), ("45", 45)):
            with self.subTest(stored=stored):
                self.cfg.data["preview_volume"] = stored
                self.cfg.data["preview_volume_restore"] = "kaputt"
                player = self._player()
                self.assertEqual(player.volume(), expected)
                player.toggle_mute()
                if expected:
                    self.assertEqual(player.volume(), 0)
                else:
                    self.assertEqual(player.volume(), self.pp.DEFAULT_VOLUME)

    def test_wheel_and_keys_save_once_after_a_short_pause(self):
        self.assertGreaterEqual(self.pp.VOLUME_SAVE_DELAY_MS, 100)
        self.assertLessEqual(self.pp.VOLUME_SAVE_DELAY_MS, 1000)
        with mock.patch.object(self.pp, "VOLUME_SAVE_DELAY_MS", 30):
            player = self._player()
        slider = player._volume
        slider.setValue(50)
        _wheel(slider, dy=120)
        _wheel(slider, dy=120)
        QTest.keyClick(slider, Qt.Key.Key_Right)
        self.assertEqual(self.cfg.saves, 0)          # noch in der Pause
        self.assertTrue(player._volume_save_timer.isActive())
        QTest.qWait(150)
        self.assertEqual(self.cfg.saves, 1)
        self.assertEqual(self.cfg.data["preview_volume"], 65)
        self.assertEqual(self.cfg.data["preview_volume_restore"], 65)
        QTest.qWait(80)
        self.assertEqual(self.cfg.saves, 1)          # kein zweiter Write

    def test_release_flushes_a_pending_save(self):
        # MainWindow.closeEvent ruft release() — auch ohne geladenen Track.
        _wheel(self.slider, dy=-120)
        self.assertTrue(self.player._volume_save_timer.isActive())
        self.player.release()
        self.assertFalse(self.player._volume_save_timer.isActive())
        self.assertEqual(self.cfg.saves, 1)
        self.assertEqual(self.cfg.data["preview_volume"], 95)

    def test_unchanged_level_is_not_written_again(self):
        self.player.set_volume(80)
        self.player.release()
        self.assertEqual(self.cfg.saves, 1)
        self.player.set_volume(75)
        self.player.set_volume(80)                   # zurueck auf den gespeicherten Wert
        self.player.release()
        self.assertEqual(self.cfg.saves, 1)

    # -- Sprache ----------------------------------------------------------------

    def test_tooltips_follow_the_language(self):
        from musicautomate.core import i18n
        self.player.set_volume(70)
        self.assertEqual(self.slider.toolTip(), "Lautstärke: 70 %")
        self.assertEqual(self.slider.accessibleName(), "Lautstärke")
        with mock.patch.object(i18n, "_current_language", "en"):
            self.player.retranslate()
            self.assertEqual(self.slider.toolTip(), "Volume: 70%")
            self.assertEqual(self.player._mute.toolTip(), "Mute")
            self.assertEqual(self.slider.accessibleName(), "Volume")
            self.player.toggle_mute()
            self.assertEqual(self.slider.toolTip(), "Muted")
            self.assertEqual(self.player._mute.toolTip(), "Unmute")
        self.player.retranslate()
        self.assertEqual(self.slider.toolTip(), "Ton aus")


_FONTS_LOADED = False


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class VolumeLayoutTests(_Base):
    """Der Regler passt in die 84-px-Leiste und nimmt bei der App-Mindest-
    breite (1100 px; Topbar-Layout: die Leiste ist so breit wie das Fenster)
    weder dem Titel noch der Geraeteliste Platz — er kommt aus der Zeitleiste.
    Echte App-Schrift wie in tests/test_fixed_columns_follow_font.py."""

    MIN_WINDOW_W = 1100
    # Lange, echte Geraetenamen: die Liste will breiter sein, als sie darf.
    LONG_DEVICES = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from musicautomate.gui.styles import load_bundled_fonts, ui_font
        global _FONTS_LOADED
        if not _FONTS_LOADED:
            load_bundled_fonts()
            _FONTS_LOADED = True
        cls._old_app_font = cls.app.font()
        cls.app.setFont(ui_font(10))
        cls.LONG_DEVICES = [
            _FakeDevice(b"\x01", "Lautsprecher (Realtek(R) Audio)", default=True),
            _FakeDevice(b"\x02", "XY TV AB100 (NVIDIA High Definition Audio)"),
        ]

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls._old_app_font)

    def setUp(self):
        super().setUp()
        self.addCleanup(self._restore_stylesheet, self.app.styleSheet())
        self.long = os.path.join(self._tmp.name,
                                 "Angerfist & Miss K8 - Raise Your Fist (Extended Mix).mp3")
        open(self.long, "wb").close()

    def _restore_stylesheet(self, css):
        self.app.setStyleSheet(css)
        QApplication.processEvents()

    def _bar(self, width, theme="beatport", px=13):
        from musicautomate.gui.styles import FONT_DEFAULTS, build_theme
        fonts = dict(FONT_DEFAULTS)
        fonts.update(font_status=px, font_body=px, font_input=px)
        self.app.setStyleSheet(build_theme(fonts, theme=theme))
        player = self._player(devices=self.LONG_DEVICES)
        # Nur ausblenden: _Base raeumt danach (deleteLater) noch selbst auf.
        self.addCleanup(player.hide)
        player.play(self.long)
        player.resize(width, 84)
        player.show()
        for _ in range(4):
            QApplication.processEvents()
        return player

    @staticmethod
    def _rect(player, widget):
        top_left = widget.mapTo(player, widget.rect().topLeft())
        return top_left.x(), top_left.y(), widget.width(), widget.height()

    def _old_side(self, player, width):
        """Breite einer Seite vor dem Regler (1:2:1, Mitte max. 760 px)."""
        row = player.layout()
        margins = row.contentsMargins()
        space = width - margins.left() - margins.right() - 2 * row.spacing()
        return int(max(space / 4, (space - 760) / 2))

    def test_fits_at_minimum_window_width_without_squeezing(self):
        for theme in ("beatport", "clean", "classic"):
            for px in (12, 13, 17):
                with self.subTest(theme=theme, font=px):
                    player = self._bar(self.MIN_WINDOW_W, theme, px)
                    side = self._old_side(player, self.MIN_WINDOW_W)
                    # Bisher: Seite = Titel-Block (Cover 48 + 12 Abstand + Titel)
                    # bzw. Symbol 16 + 10 + Geraeteliste + 10 + Schliessen 32.
                    self.assertGreaterEqual(player._title.width(), side - self.pp.COVER_PX - 12,
                                            "Titel schmaler als vor dem Regler")
                    self.assertGreaterEqual(player._device.width(), side - 16 - 10 - 10 - 32,
                                            "Geraeteliste schmaler als vor dem Regler")
                    self.assertGreaterEqual(player._device.width(), player._device.minimumWidth())
                    self.assertEqual(player._volume.width(), self.pp.VOLUME_W)
                    self.assertGreaterEqual(player._seek.width(), 200, "Zeitleiste kaum noch bedienbar")
                    # Rechts der Reihe nach, ohne Ueberlappung, alles in der Leiste.
                    order = [player._mute, player._volume, player._device, player._close]
                    rects = [self._rect(player, w) for w in order]
                    for (x1, _y1, w1, _h1), (x2, _y2, _w2, _h2) in zip(rects, rects[1:]):
                        self.assertLessEqual(x1 + w1, x2, rects)
                    self.assertLessEqual(rects[-1][0] + rects[-1][2], self.MIN_WINDOW_W)
                    # ... und rechts von der Restzeit (player._right) der Mitte.
                    remaining = self._rect(player, player._right)
                    self.assertGreater(rects[0][0], remaining[0] + remaining[2])
                    for widget, (_x, y, _w, h) in zip(order, rects):
                        self.assertTrue(widget.isVisible())
                        self.assertGreaterEqual(y, 0)
                        self.assertLessEqual(y + h, 84)
                    self.assertEqual(player.height(), 84)

    def test_bar_does_not_raise_the_window_minimum(self):
        player = self._bar(self.MIN_WINDOW_W, px=17)
        # Auch im Sidebar-Layout (Leiste = Fenster minus ~260 px Sidebar).
        self.assertLessEqual(player.minimumSizeHint().width(), self.MIN_WINDOW_W - 260)

    def test_wide_window_stays_symmetric(self):
        # Mit Luft rechts bekommt die rechte Seite nichts extra: Play bleibt mittig.
        for width in (1920, 2560):
            with self.subTest(width=width):
                player = self._bar(width)
                row = player.layout()
                left, right = row.itemAt(0).widget(), row.itemAt(2).widget()
                self.assertLessEqual(abs(left.width() - right.width()), 1)
                toggle = player._toggle
                center_x = toggle.mapTo(player, toggle.rect().center()).x()
                self.assertLessEqual(abs(center_x - width // 2), 2)
                self.assertEqual(player._seek.width(),
                                 760 - player._left.width() - player._right.width() - 20)

    def test_mid_width_takes_the_room_from_the_seek_bar_only(self):
        player = self._bar(1280)
        side = self._old_side(player, 1280)
        row = player.layout()
        self.assertEqual(row.itemAt(0).widget().width(), side)   # Titel-Seite wie vorher
        self.assertGreaterEqual(player._device.width(), side - 16 - 10 - 10 - 32)

    def test_right_side_grows_only_by_the_net_width_of_the_slider(self):
        # Review 22.11.2026: die rechte Seite bekam den ganzen Cluster (130 px
        # samt Abstand) von der Mitte, obwohl sie netto nur um 104 px waechst
        # (das alte 16-px-Symbol samt Abstand faellt weg) — die Geraeteliste
        # wurde 26 px breiter als vorher, die Zeitleiste 26 px schmaler.
        growth = self.pp.MUTE_BTN + self.pp.VOLUME_GAP + self.pp.VOLUME_W - 16
        self.assertEqual(growth, 104)
        self.assertEqual(self.pp.VOLUME_GROWTH_W, growth)
        for width in (1100, 1280, 1600):
            with self.subTest(width=width):
                player = self._bar(width)
                side = self._old_side(player, width)
                row = player.layout()
                margins = row.contentsMargins()
                space = width - margins.left() - margins.right() - 2 * row.spacing()
                device = player._device
                # Vorher: Liste in Wunschbreite (max. 300 px), hoechstens so
                # breit wie die Seite minus Symbol 16 + 10 + 10 + Schliessen 32.
                wish = max(device.minimumWidth(), min(device.sizeHint().width(), device.maximumWidth()))
                old_device = min(side - 16 - 10 - 10 - 32, wish)
                self.assertLessEqual(abs(device.width() - old_device), 1,
                                     f"Geraeteliste {device.width()} statt {old_device} px wie vorher")
                self.assertLessEqual(row.itemAt(2).widget().width(), side + growth + 1)
                old_seek = (space - 2 * side) - player._left.width() - player._right.width() - 20
                self.assertGreaterEqual(player._seek.width(), old_seek - growth - 1,
                                        "Zeitleiste gibt mehr ab, als der Regler braucht")


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class LightImportTests(unittest.TestCase):
    def test_module_import_does_not_load_qtmultimedia(self):
        """QtMultimedia (FFmpeg-Backend) erst beim ersten Abspielen bzw. beim
        Bau der Leiste — nicht schon beim Import des Moduls (Startzeit)."""
        from tests.test_autocue_imports_light import _run_child
        result = _run_child("""
            import importlib
            importlib.import_module("musicautomate.gui.widgets.preview_player")
            print(json.dumps({"qtmm": sorted(n for n in sys.modules if n.startswith("PySide6.QtMultimedia"))}))
        """)
        self.assertEqual(result["qtmm"], [])


if __name__ == "__main__":
    unittest.main()
