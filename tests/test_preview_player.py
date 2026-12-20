"""Vorhoer-Player (gui/widgets/preview_player.py, 01.11.2026).

Tracks werden in der App abgespielt statt mit der Standard-Anwendung.
Spotify-Schnitt: Cover + Titel/Artist, Zurueck/Play/Weiter ueber der
Zeitleiste (Position + Restzeit), Ausgabegeraet-Dropdown. Harte Regel: eine
geladene Datei ist unter Windows gesperrt (WinError 32, verifiziert) — vor
rename/delete muss der Player sie freigeben. Seit 21.11.2026 dateigenau statt
pauschal beim Lauf-Start: tests/test_preview_player_claims.py.

Backend-Fake statt QMediaPlayer: dieselben Signale/Methoden, keine Audio-
Ausgabe (Tests laufen offscreen und ohne Soundkarte). Config gefakt, damit
die Geraete-Wahl nicht in die echte config.json schreibt.

Lauf: QT_QPA_PLATFORM=offscreen py -m pytest tests/test_preview_player.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from unittest import mock

try:
    from PySide6.QtCore import QObject, QUrl, Signal
    from PySide6.QtMultimedia import QMediaPlayer
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


if _QT_OK:
    class _FakePlayer(QObject):
        positionChanged = Signal(int)
        durationChanged = Signal(int)
        playbackStateChanged = Signal(object)
        mediaStatusChanged = Signal(object)
        errorOccurred = Signal(object, str)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.source = QUrl()
            self.calls: list[str] = []
            self.pos = 0

        def setSource(self, url):
            self.source = url
            self.calls.append(f"setSource:{url.toLocalFile()}")

        def play(self):
            self.calls.append("play")
            self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PlayingState)

        def pause(self):
            self.calls.append("pause")
            self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.PausedState)

        def stop(self):
            self.calls.append("stop")
            self.playbackStateChanged.emit(QMediaPlayer.PlaybackState.StoppedState)

        def setPosition(self, ms):
            self.pos = ms
            self.calls.append(f"seek:{ms}")

    class _FakeAudio:
        def __init__(self):
            self.devices = []
            self.volumes: list[float] = []   # jede setVolume-Zahl (linear 0..1)

        def setDevice(self, dev):
            self.devices.append(dev)

        def setVolume(self, value):
            self.volumes.append(value)

    class _FakeDevice:
        def __init__(self, ident: bytes, desc: str, default=False):
            self._id, self._desc, self._default = ident, desc, default

        def id(self):
            return self._id

        def description(self):
            return self._desc

        def isDefault(self):
            return self._default


class _Cfg:
    def __init__(self):
        self.data = {}
        self.saves = 0

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        self.saves += 1


DEVICES = [
    _FakeDevice(b"\x01", "Kopfhoerer (USB)", default=True) if _QT_OK else None,
    _FakeDevice(b"\x02", "HDMI-Ausgang") if _QT_OK else None,
]


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from musicautomate.gui.widgets import preview_player as pp
        self.pp = pp
        self.cfg = _Cfg()
        patcher = mock.patch.object(pp, "Config", lambda: self.cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(pp.set_active_player, None)
        self.addCleanup(pp.set_run_guard, None)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.a = os.path.join(self._tmp.name, "Artist - Alpha.mp3")
        self.b = os.path.join(self._tmp.name, "Artist - Beta.mp3")
        self.c = os.path.join(self._tmp.name, "Other - Gamma.mp3")
        for p in (self.a, self.b, self.c):
            open(p, "wb").close()
        self.fakes: list = []

    def _player(self, devices=None):
        def factory(parent):
            self.fakes.append(_FakePlayer(parent))
            self.audio = _FakeAudio()
            return self.fakes[-1], self.audio

        player = self.pp.PreviewPlayer(backend_factory=factory,
                                       devices_source=lambda: list(DEVICES if devices is None else devices))
        self.addCleanup(player.deleteLater)
        # LIFO: vor deleteLater — eine noch ausstehende Lautstaerke-Speicherung
        # feuerte sonst erst in einem spaeteren Test (Config-Patch schon weg).
        self.addCleanup(player._volume_save_timer.stop)
        self.errors = []
        player.error.connect(self.errors.append)
        return player

    @property
    def fake(self):
        return self.fakes[-1] if self.fakes else None


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class PreviewPlayerWidgetTests(_Base):
    def setUp(self):
        super().setUp()
        self.player = self._player()

    def test_hidden_until_first_play(self):
        self.assertFalse(self.player.isVisible())
        self.assertIsNone(self.fake)  # Backend erst bei Bedarf

    def test_play_loads_shows_and_plays(self):
        self.assertTrue(self.player.play(self.a))
        self.assertEqual(self.fake.calls[-2:], [f"setSource:{self.a}".replace(os.sep, "/"), "play"])
        self.assertTrue(self.player.is_playing())
        self.assertEqual(self.player.current_path(), self.a)
        self.assertEqual(self.player._title.text(), "Alpha")
        self.assertEqual(self.player._sub.text(), "Artist")
        self.assertFalse(self.player.isHidden())
        self.assertTrue(self.player._cover.property("placeholder"))  # kein APIC

    def test_play_missing_file_returns_false(self):
        self.assertFalse(self.player.play(os.path.join(self._tmp.name, "nope.mp3")))
        self.assertIsNone(self.fake)

    def test_same_file_restarts_from_start(self):
        self.player.play(self.a)
        self.fake.calls.clear()
        self.player.play(self.a)
        self.assertEqual(self.fake.calls, ["seek:0", "play"])

    def test_toggle_pauses_and_resumes(self):
        self.player.play(self.a)
        self.player.toggle()
        self.assertFalse(self.player.is_playing())
        self.player.toggle()
        self.assertTrue(self.player.is_playing())

    def test_release_matching_path_unloads_and_hides(self):
        self.player.play(self.a)
        self.player.release(self.a)
        self.assertEqual(self.player.current_path(), "")
        self.assertTrue(self.fake.source.isEmpty())
        self.assertTrue(self.player.isHidden())
        self.assertFalse(self.player.is_playing())

    def test_release_other_path_is_noop(self):
        self.player.play(self.a)
        self.player.release(self.b)
        self.assertEqual(self.player.current_path(), self.a)
        self.assertTrue(self.player.is_playing())

    def test_release_without_path_unloads(self):
        self.player.play(self.a)
        self.player.release()
        self.assertEqual(self.player.current_path(), "")

    def test_end_of_media_without_next_stops_and_rewinds(self):
        self.player.play(self.a)
        self.fake.durationChanged.emit(200_000)
        self.fake.positionChanged.emit(199_000)
        self.fake.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertFalse(self.player.is_playing())
        self.assertEqual(self.player._seek.value(), 0)
        self.assertEqual(self.player.current_path(), self.a)  # Leiste bleibt

    def test_end_of_media_does_not_play_the_next_track(self):
        """Anforderung (01.12.2026): der eingebaute Player spielt nicht
        automatisch den naechsten Track ab (gui/widgets/preview_player.py,
        _on_media_status). Am Ende eines
        Tracks bleibt der Player auf DIESEM Track stehen (auf Anfang, Pause) —
        auch wenn die Warteschlange weitere Tracks hat. Weiter/Zurueck von
        Hand laufen wie bisher."""
        self.player.play(self.a, [self.a, self.b, self.c])
        self.fake.durationChanged.emit(200_000)
        self.fake.positionChanged.emit(199_000)
        self.fake.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(self.player.current_path(), self.a)
        self.assertFalse(self.player.is_playing())
        self.assertEqual(self.player._seek.value(), 0)
        self.assertTrue(self.player._next.isEnabled())
        self.assertTrue(self.player.next_track())
        self.assertEqual(self.player.current_path(), self.b)
        self.assertTrue(self.player.is_playing())

    def test_position_duration_and_remaining_time(self):
        self.player.play(self.a)
        self.fake.durationChanged.emit(247_431)
        self.fake.positionChanged.emit(65_000)
        self.assertEqual(self.player._left.text(), "1:05")
        self.assertEqual(self.player._right.text(), "-3:02")  # Restzeit
        self.assertEqual(self.player._right.toolTip(), "4:07")
        self.assertEqual(self.player._seek.maximum(), 247_431)

    def test_error_logs_and_releases(self):
        self.player.play(self.a)
        self.fake.errorOccurred.emit(QMediaPlayer.Error.FormatError, "kaputt")
        self.assertEqual(len(self.errors), 1)
        self.assertIn("Artist - Alpha.mp3", self.errors[0])
        self.assertIn("kaputt", self.errors[0])
        self.assertEqual(self.player.current_path(), "")

    def test_close_button_releases(self):
        # Review 01.11.2026: clicked(bool) reichte False als path durch.
        self.player.play(self.a)
        self.player._close.click()
        self.assertEqual(self.player.current_path(), "")
        self.assertTrue(self.player.isHidden())

    def test_toggle_button_pauses(self):
        self.player.play(self.a)
        self.player._toggle.click()
        self.assertFalse(self.player.is_playing())

    # -- Weiter / Zurueck ---------------------------------------------------

    def test_next_and_previous_walk_the_queue(self):
        self.player.play(self.b, [self.a, self.b, self.c])
        self.assertTrue(self.player.has_next())
        self.assertTrue(self.player.has_previous())
        self.assertTrue(self.player._next.isEnabled())
        self.player._next.click()
        self.assertEqual(self.player.current_path(), self.c)
        self.assertFalse(self.player.has_next())
        self.assertFalse(self.player._next.isEnabled())
        self.player._prev.click()
        self.assertEqual(self.player.current_path(), self.b)
        self.player._prev.click()
        self.assertEqual(self.player.current_path(), self.a)
        self.assertFalse(self.player.previous_track())  # Anfang der Liste

    def test_previous_after_three_seconds_restarts_track(self):
        self.player.play(self.b, [self.a, self.b])
        self.fake.durationChanged.emit(200_000)
        self.fake.positionChanged.emit(5_000)
        self.fake.calls.clear()
        self.player.previous_track()
        self.assertEqual(self.player.current_path(), self.b)
        self.assertIn("seek:0", self.fake.calls)

    def test_next_skips_missing_files(self):
        gone = os.path.join(self._tmp.name, "Artist - Weg.mp3")
        self.player.play(self.a, [self.a, gone, self.c])
        self.player.next_track()
        self.assertEqual(self.player.current_path(), self.c)

    def test_locked_paths_are_never_loaded(self):
        # Audit 01.11.2026: Datei im Papierkorb-/Rename-Vorgang darf der Player
        # nicht (wieder) laden — weder per play noch per Auto-Weiter.
        self.player.play(self.a, [self.a, self.b, self.c])
        self.pp.lock_paths([self.b])
        try:
            self.assertFalse(self.player.play(self.b))
            self.assertFalse(self.pp.preview_file(self.b))
            self.player.next_track()
            self.assertEqual(self.player.current_path(), self.c)  # b uebersprungen
        finally:
            self.pp.unlock_paths([self.b])
        self.assertFalse(self.pp.is_locked(self.b))

    def test_queue_provider_is_asked_again_on_next(self):
        order = [self.a, self.b]
        self.player.play(self.a, lambda: list(order))
        order[:] = [self.a, self.c, self.b]  # Tabelle umsortiert / neue Zeile
        self.player.next_track()
        self.assertEqual(self.player.current_path(), self.c)
        self.assertTrue(self.player.has_next())

    def test_end_of_media_refreshes_next_for_a_changed_table(self):
        """Seit 01.12.2026 geht es am Track-Ende nicht mehr von selbst weiter;
        der Weiter-Knopf kennt aber eine Zeile, die waehrend der Wiedergabe
        dazukam (die Tabelle wird am Ende neu gefragt)."""
        order = [self.a]
        self.player.play(self.a, lambda: list(order))
        self.assertFalse(self.player._next.isEnabled())
        order.append(self.c)  # neue Zeile nach Wiedergabestart
        self.fake.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)
        self.assertEqual(self.player.current_path(), self.a)
        self.assertFalse(self.player.is_playing())
        self.assertTrue(self.player._next.isEnabled())

    def test_wheel_style_move_without_drag_seeks(self):
        from PySide6.QtWidgets import QAbstractSlider
        self.player.play(self.a)
        self.fake.durationChanged.emit(200_000)
        self.player._seek.setSliderPosition(47_000)
        self.player._seek.triggerAction(QAbstractSlider.SliderAction.SliderMove)
        self.assertEqual(self.fake.pos, 47_000)

    def test_dead_queue_provider_falls_back_to_snapshot(self):
        calls = {"n": 0}

        def provider():
            calls["n"] += 1
            if calls["n"] > 1:
                raise RuntimeError("Page abgebaut")
            return [self.a, self.b]

        self.player.play(self.a, provider)
        self.player.next_track()
        self.assertEqual(self.player.current_path(), self.b)

    def test_play_without_queue_keeps_single_track(self):
        self.player.play(self.a)
        self.assertEqual(self.player.queue(), [self.a])
        self.assertFalse(self.player.has_next())

    # -- Zeitleiste -----------------------------------------------------------

    def test_click_on_seek_bar_jumps(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        self.player.play(self.a)
        self.player.show()
        self.fake.durationChanged.emit(200_000)
        seek = self.player._seek
        seek.resize(400, 20)
        QTest.mouseClick(seek, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(300, 10))
        self.assertTrue(any(c.startswith("seek:") for c in self.fake.calls), self.fake.calls)
        self.assertGreater(self.fake.pos, 120_000)
        self.assertLess(self.fake.pos, 180_000)

    def test_keyboard_step_seeks(self):
        from PySide6.QtWidgets import QAbstractSlider
        self.player.play(self.a)
        self.fake.durationChanged.emit(200_000)
        self.player._seek.triggerAction(QAbstractSlider.SliderAction.SliderPageStepAdd)
        self.assertEqual(self.fake.pos, 10_000)

    def test_drag_moves_do_not_seek_per_step(self):
        from PySide6.QtWidgets import QAbstractSlider
        self.player.play(self.a)
        self.fake.durationChanged.emit(200_000)
        self.fake.calls.clear()
        self.player._seek.setSliderDown(True)  # wie ein echter Drag
        try:
            self.player._seek.setSliderPosition(50_000)
            self.player._seek.triggerAction(QAbstractSlider.SliderAction.SliderMove)
            self.assertEqual([c for c in self.fake.calls if c.startswith("seek:")], [])
        finally:
            self.player._seek.setSliderDown(False)

    def test_click_at_right_edge_jumps_once_to_end(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        self.player.play(self.a)
        self.player.show()
        self.fake.durationChanged.emit(200_000)
        seek = self.player._seek
        seek.resize(400, 20)
        QTest.mouseClick(seek, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(399, 10))
        seeks = [c for c in self.fake.calls if c.startswith("seek:")]
        self.assertEqual(len(seeks), 1, self.fake.calls)
        self.assertGreater(self.fake.pos, 190_000)
        self.assertLessEqual(self.fake.pos, 200_000)

    # -- Ausgabegeraet ----------------------------------------------------------

    def test_device_dropdown_lists_outputs_with_default_preselected(self):
        combo = self.player._device
        self.assertEqual(combo.count(), 2)
        self.assertIn("Kopfhoerer", combo.itemText(0))
        self.assertIn("(Standard)", combo.itemText(0))
        self.assertEqual(combo.currentIndex(), 0)

    def test_choosing_device_applies_and_persists(self):
        self.player.play(self.a)
        self.player._device.setCurrentIndex(1)
        self.assertEqual(self.audio.devices[-1].description(), "HDMI-Ausgang")
        self.assertEqual(self.cfg.data["preview_audio_device"], b"\x02".hex())
        self.assertEqual(self.cfg.saves, 1)

    def test_saved_device_is_preselected_and_applied_on_first_play(self):
        self.cfg.data["preview_audio_device"] = b"\x02".hex()
        player = self._player()
        self.assertEqual(player._device.currentIndex(), 1)
        player.play(self.a)
        self.assertEqual(self.audio.devices[-1].description(), "HDMI-Ausgang")

    def test_missing_saved_device_falls_back_to_system_default(self):
        # Audit 01.11.2026: Default steht nicht zwingend an Position 0.
        self.cfg.data["preview_audio_device"] = b"\x99".hex()  # abgesteckt
        devices = [_FakeDevice(b"\x02", "HDMI-Ausgang"),
                   _FakeDevice(b"\x01", "Kopfhoerer (USB)", default=True)]
        player = self._player(devices=devices)
        self.assertEqual(player._device.currentIndex(), 1)
        self.assertEqual(self.cfg.data["preview_audio_device"], b"\x99".hex())  # bleibt gemerkt

    def test_hotplug_refresh_reapplies_device_to_audio_output(self):
        self.player.play(self.a)
        self.audio.devices.clear()
        self.player._populate_devices()
        self.assertEqual(len(self.audio.devices), 1)
        self.assertEqual(self.cfg.saves, 0)  # kein Config-Write durch den Refresh

    def test_no_devices_disables_dropdown(self):
        player = self._player(devices=[])
        self.assertFalse(player._device.isEnabled())
        self.assertTrue(player.play(self.a))  # Wiedergabe trotzdem moeglich

    def test_backend_failure_reports_once_and_returns_false(self):
        def broken(parent):
            raise RuntimeError("kein Audio")

        player = self.pp.PreviewPlayer(backend_factory=broken, devices_source=lambda: [])
        errors = []
        player.error.connect(errors.append)
        self.assertFalse(player.play(self.a))
        self.assertFalse(player.play(self.a))
        self.assertEqual(len(errors), 1)
        self.assertIn("kein Audio", errors[0])
        self.assertIs(player.available, False)
        player.deleteLater()


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class ModuleApiAndPageTests(_Base):
    """preview_file/release_file + BasePage-Verdrahtung."""

    def test_preview_file_without_player_is_false(self):
        self.pp.set_active_player(None)
        self.assertFalse(self.pp.preview_file(self.a))
        self.pp.release_file(self.a)  # kein Fehler ohne Player

    def test_preview_file_uses_active_player_with_queue(self):
        player = self._player()
        self.pp.set_active_player(player)
        self.assertTrue(self.pp.preview_file(self.a, [self.a, self.b]))
        self.assertEqual(player.current_path(), self.a)
        self.assertTrue(player.has_next())
        self.pp.release_file(self.a)
        self.assertEqual(player.current_path(), "")

    def test_base_page_open_file_prefers_player_and_falls_back(self):
        from musicautomate.gui.pages.base_page import BasePage
        page = BasePage()
        self.addCleanup(page.deleteLater)
        # Echte Funktion statt MagicMock auf der Klasse: PySide6 6.11 stuerzt
        # ab (Access Violation), wenn ein Signal erstmals mit einer Methode
        # einer Instanz verbunden wird, deren Klasse einen MagicMock traegt.
        ext = mock.Mock()
        with mock.patch.object(BasePage, "_open_file_external",
                               staticmethod(lambda filepath: ext(filepath))):
            self.pp.set_active_player(None)
            page._open_file(self.a)
            ext.assert_called_once_with(self.a)
            ext.reset_mock()
            player = self._player()
            self.pp.set_active_player(player)
            page._open_file(self.a)
            ext.assert_not_called()
            self.assertEqual(player.current_path(), self.a)

    def test_pages_hand_their_table_order_as_queue(self):
        from pathlib import Path
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        self.addCleanup(page.deleteLater)
        page._populate_from_payload([(self.b, "House", "Artist", None), (self.a, "House", "Artist", None)])
        page._file_paths = [Path(self.b), Path(self.a)]
        queue = page._preview_queue()
        self.assertEqual([os.path.basename(q) for q in queue],
                         [os.path.basename(str(page._file_paths[page._table.row_key(r)]))
                          for r in range(page._table.rowCount())])
        page.stop_workers()
        QApplication.processEvents()

    def test_busy_page_refuses_only_files_the_run_works_on(self):
        """Review 01.11.2026: eine im Player geladene Datei ist gesperrt
        (Quelle nicht loeschbar -> Track doppelt). Bis 21.11.2026 verweigerte
        eine beschaeftigte Datei-Page deshalb JEDES Vorhoeren; jetzt nur noch
        das der Dateien, die der Lauf beansprucht hat (claim_files) — alle
        anderen spielen. Playlist-Pages (PREVIEW_DURING_RUN) wie gehabt."""
        from musicautomate.gui.pages.base_page import BasePage
        page = BasePage()
        self.addCleanup(page.deleteLater)
        alerts = []
        page._log_alert = alerts.append
        page._is_busy = lambda: True
        player = self._player()
        self.pp.set_active_player(player)
        self.pp.claim_files([self.a])
        self.addCleanup(self.pp.unlock_paths, [self.a])
        ext = mock.Mock()   # echte Funktion auf der Klasse, s.o.
        with mock.patch.object(BasePage, "_open_file_external",
                               staticmethod(lambda filepath: ext(filepath))):
            page._open_file(self.a)
            ext.assert_not_called()
        self.assertEqual(player.current_path(), "")
        self.assertEqual(len(alerts), 1)
        self.assertIn("Artist - Alpha.mp3", alerts[0])
        page._open_file(self.b)   # nicht beansprucht -> spielt trotz Lauf
        self.assertEqual(player.current_path(), self.b)
        self.assertEqual(len(alerts), 1)

        class _Playlist(BasePage):
            PREVIEW_DURING_RUN = True

        page2 = _Playlist()
        self.addCleanup(page2.deleteLater)
        page2._is_busy = lambda: True
        page2._open_file(self.c)
        self.assertEqual(player.current_path(), self.c)

    def test_run_guard_explains_a_claimed_file_on_any_page(self):
        """Laeuft auf IRGENDEINER Seite ein dateiveraendernder Lauf, bekommt
        auch eine Playlist-Page fuer eine beanspruchte Datei den Hinweis —
        nicht beanspruchte Dateien spielen (bis 21.11.2026: alles gesperrt)."""
        from musicautomate.gui.pages.base_page import BasePage

        class _Playlist(BasePage):
            PREVIEW_DURING_RUN = True

        page = _Playlist()
        self.addCleanup(page.deleteLater)
        alerts = []
        page._log_alert = alerts.append
        player = self._player()
        self.pp.set_active_player(player)
        self.pp.set_run_guard(lambda: True)
        self.pp.claim_files([self.a])
        self.addCleanup(self.pp.unlock_paths, [self.a])
        page._open_file(self.a)
        self.assertEqual(player.current_path(), "")
        self.assertEqual(len(alerts), 1)
        page._open_file(self.b)
        self.assertEqual(player.current_path(), self.b)
        self.assertEqual(len(alerts), 1)

    def test_main_window_guard_sees_other_pages(self):
        from musicautomate.gui.main_window import MainWindow

        class _Fake:
            def __init__(self, state, allow):
                self._run_state = state
                self.PREVIEW_DURING_RUN = allow

        win = MainWindow.__new__(MainWindow)
        win._pages = {0: _Fake("idle", False), 1: _Fake("running", True)}
        self.assertFalse(MainWindow._file_changing_run_active(win))
        win._pages[2] = _Fake("running", False)
        self.assertTrue(MainWindow._file_changing_run_active(win))

    def test_playlist_pages_allow_preview_during_run(self):
        from musicautomate.gui.pages.spotify_page import SpotifyPlaylistPage
        from musicautomate.gui.pages.genre_page import GenrePage
        from musicautomate.gui.pages.export_page import ExportPage
        self.assertTrue(SpotifyPlaylistPage.PREVIEW_DURING_RUN)
        self.assertFalse(GenrePage.PREVIEW_DURING_RUN)
        self.assertFalse(ExportPage.PREVIEW_DURING_RUN)

    def test_run_start_on_playlist_page_keeps_playing(self):
        from musicautomate.gui.pages.base_page import BasePage

        class _Playlist(BasePage):
            PREVIEW_DURING_RUN = True

        page = _Playlist()
        self.addCleanup(page.deleteLater)
        player = self._player()
        self.pp.set_active_player(player)
        player.play(self.a)
        page._set_run_state("running", 0, 0)
        self.assertEqual(player.current_path(), self.a)

    def test_run_start_on_file_page_keeps_playing_too(self):
        """Bis 21.11.2026 gab der Lauf-START einer Datei-Page den Player
        pauschal frei (test_run_start_releases_player_once). Jetzt bleibt er —
        freigegeben wird nur die Datei, die der Lauf wirklich anfasst
        (tests/test_preview_player_claims.py)."""
        from musicautomate.gui.pages.base_page import BasePage
        page = BasePage()
        self.addCleanup(page.deleteLater)
        player = self._player()
        self.pp.set_active_player(player)
        player.play(self.a)
        page._set_run_state("running", 0, 0)
        self.assertEqual(player.current_path(), self.a)
        page._set_run_state("running", 3, 10)
        page._set_run_state("done", 10, 10)
        self.assertEqual(player.current_path(), self.a)

    def test_rename_dispatch_locks_paths_until_callback(self):
        from pathlib import Path
        from musicautomate.gui.pages.genre_page import GenrePage
        page = GenrePage()
        self.addCleanup(page.deleteLater)

        class _Pool:
            tasks = []

            def start(self, task):
                self.tasks.append(task)

        page._populate_from_payload([(self.a, "House", "Artist", None)])
        page._file_paths = [Path(self.a)]
        page._threadpool = _Pool()
        page._log = lambda *a, **k: None
        new_name = "Artist - Alpha2.mp3"
        item = page._table.item(0, 0)
        item.setText(new_name)  # -> cellChanged -> _rename_file -> Task
        new_path = os.path.join(self._tmp.name, new_name)
        self.assertTrue(self.pp.is_locked(self.a))
        self.assertTrue(self.pp.is_locked(new_path))
        page._on_file_renamed(0, "error", self.a, new_path, "simuliert")
        self.assertFalse(self.pp.is_locked(self.a))
        self.assertFalse(self.pp.is_locked(new_path))
        page.stop_workers()
        QApplication.processEvents()

    def test_trash_releases_file_first(self):
        from PySide6.QtCore import QTimer
        from musicautomate.gui.pages.base_page import BasePage
        page = BasePage()
        self.addCleanup(page.deleteLater)
        player = self._player()
        self.pp.set_active_player(player)
        player.play(self.a)
        released = []
        with mock.patch.object(self.pp, "release_file", side_effect=released.append), \
             mock.patch("musicautomate.gui.widgets.workers.TrashDeleteWorker") as worker_cls:
            worker = worker_cls.return_value
            # Ergebnis erst im Event-Loop melden (loop.exec() startet nach
            # start()) — sonst quit() vor exec() und der Test haengt.
            worker.start.side_effect = lambda: QTimer.singleShot(
                0, lambda: worker.finished_result.connect.call_args[0][0]({"deleted_keys": [0]}))
            page._delete_rows_to_trash([0], lambda k: self.a)
        self.assertEqual(released, [self.a])


class CoverReadTests(unittest.TestCase):
    def test_reads_apic_from_mp3(self):
        import mutagen.id3
        from musicautomate.gui.widgets.preview_player import read_embedded_cover
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "A - B.mp3")
            open(path, "wb").close()
            tags = mutagen.id3.ID3()
            tags["APIC"] = mutagen.id3.APIC(encoding=3, mime="image/png", type=3, desc="", data=b"PNGDATA")
            tags.save(path, v2_version=3)
            self.assertEqual(read_embedded_cover(path), b"PNGDATA")
            other = os.path.join(tmp, "nocover.mp3")
            open(other, "wb").close()
            self.assertIsNone(read_embedded_cover(other))


@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class PlayFromPositionTests(_Base):
    """Ab einer Stelle abspielen und die Position melden (01.12.2026).

    Anforderung: ein Klick in die Waveform spielt ab dieser Stelle, der
    Balken zeigt dabei in Echtzeit, wo der Track gerade spielt, und
    abgespielt wird ueber den eingebauten Player. Der Player bekommt dafuer play(path, queue, start=
    Anteil 0..1) bzw. seek_fraction(Anteil): die Dauer kennt er erst nach dem
    Laden, ein Anteil wird also gemerkt und angewandt, sobald sie da ist.
    position_changed(Pfad, Anteil) meldet die Abspielposition ("" / -1.0:
    nichts geladen bzw. Position unbekannt)."""

    def setUp(self):
        super().setUp()
        self.player = self._player()
        self.positions: list = []
        self.player.position_changed.connect(lambda p, f: self.positions.append((p, f)))

    def test_start_fraction_is_applied_once_the_duration_is_known(self):
        self.assertTrue(self.player.play(self.a, start=0.25))
        self.assertNotIn("seek:50000", self.fake.calls, "Dauer noch unbekannt: noch kein Sprung")
        self.assertIn("play", self.fake.calls)
        self.fake.durationChanged.emit(200_000)
        self.assertEqual([c for c in self.fake.calls if c.startswith("seek:")], ["seek:50000"])
        # Danach gilt der Anteil nicht noch einmal (z.B. eine spaetere Dauer-Meldung).
        self.fake.durationChanged.emit(200_000)
        self.assertEqual([c for c in self.fake.calls if c.startswith("seek:")], ["seek:50000"])

    def test_the_same_track_only_jumps(self):
        self.player.play(self.a)
        self.fake.durationChanged.emit(200_000)
        self.fake.calls.clear()
        self.assertTrue(self.player.play(self.a, start=0.5))
        self.assertEqual(self.fake.calls, ["seek:100000", "play"], "kein neues setSource, kein Sprung auf 0")

    def test_a_pending_fraction_does_not_carry_over_to_another_track(self):
        self.player.play(self.a, start=0.5)
        self.player.play(self.b)                 # vor der Dauer von a
        self.fake.durationChanged.emit(200_000)
        self.assertFalse([c for c in self.fake.calls if c.startswith("seek:") and c != "seek:0"])

    def test_seek_fraction_jumps_in_the_loaded_track(self):
        self.player.play(self.a)
        self.fake.durationChanged.emit(300_000)
        self.fake.calls.clear()
        self.player.seek_fraction(0.1)
        self.assertEqual(self.fake.calls, ["seek:30000"])
        self.player.seek_fraction(7)             # geklemmt
        self.assertEqual(self.fake.calls[-1], "seek:300000")

    def test_position_changed_reports_the_fraction_of_the_loaded_track(self):
        self.player.play(self.a, start=0.4)
        self.assertEqual(self.positions[-1], (self.a, 0.4), "bis zur Dauer: die gewuenschte Stelle")
        self.fake.durationChanged.emit(200_000)
        self.fake.positionChanged.emit(50_000)
        self.assertEqual(self.positions[-1], (self.a, 0.25))
        self.assertEqual(self.player.position_fraction(), 0.25)
        self.player.release()
        self.assertEqual(self.positions[-1], ("", -1.0))
        self.assertEqual(self.player.position_fraction(), -1.0)

    def test_a_seek_reports_the_new_position_at_once(self):
        """Die Zeitleiste des Players springt: die Position kommt sofort,
        nicht erst mit dem naechsten positionChanged des Backends."""
        self.player.play(self.a)
        self.fake.durationChanged.emit(200_000)
        self.player._seek_to(150_000)
        self.assertEqual(self.positions[-1], (self.a, 0.75))

    def test_the_start_waits_until_the_track_can_be_seeked(self):
        """QMediaPlayer.setPosition wirkt erst, wenn der Track springbar ist
        (isSeekable). Kommt die Dauer vorher, wartet der Start-Anteil auf
        seekableChanged."""
        class _Seekable(_FakePlayer):
            seekableChanged = Signal(bool)

            def __init__(self, parent=None):
                super().__init__(parent)
                self.seekable = False

            def isSeekable(self):
                return self.seekable

        fakes = []

        def factory(parent):
            fakes.append(_Seekable(parent))
            return fakes[-1], _FakeAudio()

        player = self.pp.PreviewPlayer(backend_factory=factory, devices_source=lambda: [])
        self.addCleanup(player.deleteLater)
        self.addCleanup(player._volume_save_timer.stop)
        player.play(self.a, start=0.5)
        fake = fakes[-1]
        fake.durationChanged.emit(200_000)
        self.assertFalse([c for c in fake.calls if c.startswith("seek:")], "noch nicht springbar")
        fake.seekable = True
        fake.seekableChanged.emit(True)
        self.assertEqual([c for c in fake.calls if c.startswith("seek:")], ["seek:100000"])
        fake.seekableChanged.emit(True)
        self.assertEqual([c for c in fake.calls if c.startswith("seek:")], ["seek:100000"], "genau einmal")

    def test_the_start_waits_until_the_media_is_loaded(self):
        """Anlass (01.12.2026): der erste Klick in die Waveform spielte von vorn,
        erst der zweite ab der Stelle. Root-Cause (am echten FFmpeg-Backend
        gemessen, tests/test_preview_player_real_backend.py): solange der
        Medienstatus LoadingMedia ist, ignoriert QMediaPlayer setPosition —
        auch wenn isSeekable() schon True meldet (seekableChanged kommt VOR
        LoadedMedia). Der Start-Anteil wurde in diesem Moment angewandt und
        als erledigt abgehakt. Er wartet jetzt auf den geladenen Track."""
        class _Loading(_FakePlayer):
            seekableChanged = Signal(bool)

            def __init__(self, parent=None):
                super().__init__(parent)
                self.status = QMediaPlayer.MediaStatus.LoadingMedia

            def isSeekable(self):
                return True

            def mediaStatus(self):
                return self.status

            def setPosition(self, ms):
                if self.status == QMediaPlayer.MediaStatus.LoadingMedia:
                    self.calls.append(f"ignoriert:{ms}")     # wie das echte Backend
                    return
                super().setPosition(ms)

        fakes = []

        def factory(parent):
            fakes.append(_Loading(parent))
            return fakes[-1], _FakeAudio()

        player = self.pp.PreviewPlayer(backend_factory=factory, devices_source=lambda: [])
        self.addCleanup(player.deleteLater)
        self.addCleanup(player._volume_save_timer.stop)
        player.play(self.a, start=0.5)
        fake = fakes[-1]
        fake.durationChanged.emit(200_000)
        fake.seekableChanged.emit(True)                      # noch LoadingMedia
        self.assertFalse([c for c in fake.calls if c.startswith(("seek:", "ignoriert:"))],
                         "waehrend des Ladens wird nicht gesprungen")
        self.assertEqual(player.position_fraction(), 0.5, "der Anteil bleibt gemerkt")
        fake.status = QMediaPlayer.MediaStatus.LoadedMedia
        fake.mediaStatusChanged.emit(fake.status)
        self.assertEqual([c for c in fake.calls if c.startswith("seek:")], ["seek:100000"])
        fake.status = QMediaPlayer.MediaStatus.BufferedMedia
        fake.mediaStatusChanged.emit(fake.status)
        self.assertEqual([c for c in fake.calls if c.startswith("seek:")], ["seek:100000"], "genau einmal")

    def test_preview_file_passes_the_start_on(self):
        self.pp.set_active_player(self.player)
        self.assertTrue(self.pp.preview_file(self.a, [self.a, self.b], start=0.5))
        self.fake.durationChanged.emit(100_000)
        self.assertIn("seek:50000", self.fake.calls)
        self.assertEqual(self.player.queue(), [self.a, self.b])


class I18nParityTests(unittest.TestCase):
    def test_strings_have_english_mapping(self):
        from musicautomate.core.i18n import _EN
        for key in ("Vorhören", "Abspielen / Pause", "Vorhören beenden", "Vorheriger Track",
                    "Nächster Track", "Ausgabegerät", "Standard",
                    "Vorhör-Player: Audio nicht verfügbar ({err}) — Dateien werden extern geöffnet.",
                    "Vorhör-Player: Wiedergabe fehlgeschlagen ({name}): {err}",
                    "Vorhör-Player: Ausgabegerät nicht setzbar: {err}",
                    # Lautstaerke (22.11.2026, tests/test_preview_player_volume.py)
                    "Lautstärke", "Lautstärke: {pct} %", "Ton aus", "Stummschalten", "Ton an"):
            self.assertIn(key, _EN, key)


if __name__ == "__main__":
    unittest.main()



@unittest.skipUnless(_QT_OK, "PySide6/QtMultimedia nicht verfuegbar")
class ReleaseAtEndTest(_Base):
    """Befund 01.12.2026 (gui/widgets/preview_player.py
    _on_media_status): ein Track aus Auto-Cue (Library-Datei) muss am
    Ende freigegeben werden; ein Doppelklick-Track der anderen Seiten bleibt
    am Ende wie bisher geladen (auf Anfang, Pause) — auch wenn vorher ein
    Auto-Cue-Track lief."""

    def setUp(self):
        super().setUp()
        self.player = self._player()

    def _end(self):
        fake = self.fakes[-1]
        fake.durationChanged.emit(200_000)
        fake.positionChanged.emit(199_000)
        fake.mediaStatusChanged.emit(QMediaPlayer.MediaStatus.EndOfMedia)

    def test_release_at_end_unloads_the_file(self):
        self.assertTrue(self.player.play(self.a, [self.a], start=0.5, release_at_end=True))
        self._end()
        self.assertEqual(self.player.current_path(), "")
        self.assertEqual(self.fakes[-1].calls[-1], "setSource:")

    def test_a_plain_play_after_it_keeps_the_old_behaviour(self):
        self.player.play(self.a, [self.a], release_at_end=True)
        self.player.play(self.b, [self.b])
        self._end()
        self.assertEqual(self.player.current_path(), self.b)
        self.assertEqual(self.player._seek.value(), 0)

    def test_preview_file_passes_it_on(self):
        self.pp.set_active_player(self.player)
        self.assertTrue(self.pp.preview_file(self.a, [self.a], start=0.25, release_at_end=True))
        self._end()
        self.assertEqual(self.player.current_path(), "")
