"""Log-Panel: Track-Dropdown fuellt sich ohne GUI-Ruckler (12.11.2026).

Oeffnet man Downloader oder Extended Finder, kuendigt die Playlist-Vorschau
alle Tracks dem Log-Panel an (AppLogger.announce_tracks ->
LogPanel.register_tracks, GUI-Thread). Das Einsortieren verglich jeden neuen
Track per QComboBox.itemText() mit allen vorhandenen Eintraegen — quadratisch:
gemessen ~30 ms bei 300 und ~250 ms bei 1000 Tracks, als Ruckler genau in dem
Moment, in dem die Kacheln erscheinen. Jetzt per Bisektion auf einer
mitgefuehrten Schluesselliste; die Reihenfolge im Dropdown ist dieselbe.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_log_panel_track_register.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import random
import unittest

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication
    _QT_OK = True
except Exception:
    _QT_OK = False


def _reference_order(tracks: list[str]) -> list[str]:
    """Die bisherige Einsortier-Regel als Referenz: vor dem ersten Eintrag,
    dessen casefold-Schluessel groesser ist; sonst ans Ende. Dubletten und
    leere Namen fallen weg."""
    out: list[str] = []
    seen: set[str] = set()
    for track in tracks:
        if not track or track in seen:
            continue
        seen.add(track)
        key = track.casefold()
        pos = len(out)
        for i, existing in enumerate(out):
            if key < existing.casefold():
                pos = i
                break
        out.insert(pos, track)
    return out


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class TrackRegisterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _panel(self):
        from musicautomate.gui.widgets.log_panel import LogPanel
        panel = LogPanel()

        def dispose():
            panel.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        self.addCleanup(dispose)
        return panel

    @staticmethod
    def _items(panel) -> list[str]:
        combo = panel._track_combo
        return [combo.itemText(i) for i in range(combo.count())]

    def test_tracks_are_sorted_case_insensitively_below_all(self):
        panel = self._panel()
        panel.register_tracks(["zebra - b", "Alpha - a", "mike - c", "ALPHA - z", "beta - x"])
        self.assertEqual(
            self._items(panel),
            ["All", "Alpha - a", "ALPHA - z", "beta - x", "mike - c", "zebra - b"],
        )

    def test_duplicates_and_empty_names_are_ignored(self):
        panel = self._panel()
        panel.register_tracks(["B - 1", "", "A - 1", "B - 1", None, "A - 1"])
        self.assertEqual(self._items(panel), ["All", "A - 1", "B - 1"])

    def test_equal_keys_keep_arrival_order(self):
        """Gleicher casefold-Schluessel (nur Gross/Klein verschieden): der
        spaeter angekommene steht dahinter — wie bisher."""
        panel = self._panel()
        panel.register_tracks(["same - x", "SAME - X", "Same - X"])
        self.assertEqual(self._items(panel), ["All", "same - x", "SAME - X", "Same - X"])

    def test_order_matches_the_previous_rule_for_a_large_shuffled_playlist(self):
        rng = random.Random(20261112)
        tracks = [f"{rng.choice('abcXYZäöüÄÖ ')}{rng.randrange(400)} Artist - Titel {i % 37}"
                  for i in range(1200)]
        tracks += [t.upper() for t in tracks[:150]] + tracks[:50]
        rng.shuffle(tracks)
        panel = self._panel()
        panel.register_tracks(tracks)
        self.assertEqual(self._items(panel)[1:], _reference_order(tracks))

    def test_registering_does_not_scan_the_dropdown(self):
        """Regressionsbremse fuer den quadratischen Aufwand: beim Einsortieren
        darf kein einziges itemText() auf dem Dropdown laufen."""
        panel = self._panel()
        combo = panel._track_combo
        calls = []
        original = combo.itemText
        combo.itemText = lambda i: (calls.append(i), original(i))[1]
        try:
            panel.register_tracks([f"Artist {i:04d} - Titel" for i in range(1500)])
        finally:
            del combo.itemText
        self.assertEqual(calls, [])
        self.assertEqual(combo.count(), 1501)

    def test_tracks_from_log_lines_and_announcements_share_one_order(self):
        panel = self._panel()
        panel.register_tracks(["M - 1", "C - 1"])
        panel.append_log("12:00:00", "Finder", "sucht ...", "", "A - 1")
        panel.append_log("12:00:01", "Finder", "sucht ...", "", "Z - 1")
        panel.register_tracks(["D - 1"])
        self.assertEqual(self._items(panel), ["All", "A - 1", "C - 1", "D - 1", "M - 1", "Z - 1"])

    def test_clear_resets_the_order_state(self):
        panel = self._panel()
        panel.register_tracks(["B - 1", "A - 1"])
        panel.clear()
        self.assertEqual(self._items(panel), ["All"])
        panel.register_tracks(["C - 1", "A - 1", "B - 1"])
        self.assertEqual(self._items(panel), ["All", "A - 1", "B - 1", "C - 1"])

    def test_selected_track_filter_survives_new_registrations(self):
        """Eintraege, die VOR dem gewaehlten Track einsortiert werden, duerfen
        die Auswahl nicht verschieben."""
        panel = self._panel()
        panel.register_tracks(["M - 1", "X - 1"])
        panel._track_combo.setCurrentText("M - 1")
        self.assertEqual(panel._current_track, "M - 1")
        panel.register_tracks(["A - 1", "B - 1"])
        self.assertEqual(panel._track_combo.currentText(), "M - 1")
        self.assertEqual(panel._current_track, "M - 1")


if __name__ == "__main__":
    unittest.main()
