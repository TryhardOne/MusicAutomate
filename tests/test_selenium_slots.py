"""Selenium-Slot-Verwaltung: Release muss auf DEM Semaphore landen, auf dem
acquired wurde (Audit 2026-08-31, utils.py:497).

reset_selenium_slots() tauscht das Modul-Global _DRIVER_SEMAPHORE aus.
Worker, die davor acquired haben, releasten frueher das NEUE Global —
BoundedSemaphore bemerkt das nur, wenn es dabei ueber die Kapazitaet
laeuft. Haelt gerade ein neuer Worker einen Slot, gibt der Fremd-Release
dessen Slot frei: mehr gleichzeitige Firefox-Instanzen als konfiguriert.
"""

import threading
import unittest
from unittest import mock

from musicautomate.shops import utils as utils_mod


class _FakeDriver:
    def quit(self):
        pass


class TestSlotKopplung(unittest.TestCase):
    def test_release_trifft_den_acquire_semaphore(self):
        fake_driver = _FakeDriver()
        old_sem = threading.BoundedSemaphore(1)
        with mock.patch.object(utils_mod, "_DRIVER_SEMAPHORE", old_sem), \
             mock.patch.object(utils_mod, "_firefox_is_installed", return_value=True), \
             mock.patch.object(utils_mod, "_build_firefox_driver", return_value=fake_driver), \
             mock.patch.object(utils_mod, "make_selenium_options", return_value=object()):
            driver = utils_mod.make_firefox_driver()

        # Reset mitten im Lauf (Bug-Szenario): neues Global, neuer Worker
        # haelt dessen einzigen Slot.
        new_sem = threading.BoundedSemaphore(1)
        new_sem.acquire()
        with mock.patch.object(utils_mod, "_DRIVER_SEMAPHORE", new_sem):
            utils_mod.safe_quit_driver(driver, timeout=0)

        # Der Slot des NEUEN Semaphores darf nicht freigeworden sein ...
        self.assertFalse(new_sem.acquire(blocking=False))
        # ... der des ALTEN (auf dem acquired wurde) muss frei sein.
        self.assertTrue(old_sem.acquire(blocking=False))


if __name__ == "__main__":
    unittest.main()
