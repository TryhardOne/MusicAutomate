"""Kein GUI-Haenger beim ersten Klick auf ein Modul (12.11.2026).

Symptom: Klick auf Downloader oder Extended Finder — die GUI blieb erst
haengen, dann erschien das Modul samt Lade-Animation der Playlist. Ursache:
MainWindow._ensure_page importiert das Page-Modul beim ersten Klick auf dem
GUI-Thread, und gui/pages/spotify_page.py zog dabei spotipy -> redis ->
asyncio nach (~0,35 s warm, nach dem Booten Sekunden); Cover und Export
zogen dieselbe Kette ueber core/cover_fetcher.

Abhilfe, hier getestet:
* gui/startup.PAGE_PRELOAD nennt je Seite die schweren, Qt-freien Module,
  die ihr Page-Modul importiert. Die der Startseite laedt die
  StartupSequence waehrend des Splash vor (wie bisher fuer Genre), die der
  uebrigen Seiten nach dem ersten Anzeigen in einem Hintergrund-Thread
  (Aufwaermen) — in Reihenfolge der Tabs.
* spotify_page importiert spotipy nicht mehr beim Modul-Import (nur noch im
  Worker-Thread der Playlist-Vorschau). Deshalb wartet der Splash bei der
  Startseite Extended Finder/Downloader auch NICHT auf spotipy — es wird
  nur im Hintergrund aufgewaermt (BACKGROUND_WARMUP).
* app.run_app baut die Sequenz ueber make_startup_sequence() — ohne den Plan
  liefe nichts davon.

Die Import-Behauptungen laufen in FRISCHEN Interpretern (sys.modules des
Test-Prozesses ist laengst gefuellt).
Lauf: python -m pytest tests/test_startup_warmup.py
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import builtins
import importlib.util
import json
import pathlib
import site
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from musicautomate.core import config as config_mod
from musicautomate.core import module_order as mo

try:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication, QMainWindow
    _QT_OK = True
except Exception:
    _QT_OK = False

REPO = pathlib.Path(__file__).resolve().parents[1]
PAGE_KEYS = list(mo.MODULE_KEYS) + ["settings"]


def _wait_until(predicate, timeout_ms: int = 5000) -> bool:
    """Wie tests/test_startup_splash.py: processEvents + time.sleep (gibt den
    GIL frei) — QTest.qWait liesse die Hintergrund-Threads verhungern."""
    deadline = time.monotonic() + timeout_ms / 1000.0
    while True:
        QCoreApplication.processEvents()
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return predicate()
        time.sleep(0.005)


# ---------------------------------------------------------------------------
# Vorlade-Plan (Qt-frei)
# ---------------------------------------------------------------------------

class PreloadPlanTests(unittest.TestCase):
    def test_every_page_has_a_preload_entry(self):
        from musicautomate.gui import startup
        self.assertEqual(sorted(startup.PAGE_PRELOAD), sorted(PAGE_KEYS))
        for key, modules in startup.PAGE_PRELOAD.items():
            self.assertIsInstance(modules, tuple, key)

    def test_preload_modules_exist_and_are_not_gui_modules(self):
        """Vorgeladen wird im Thread — Qt-Klassen (gui.*) gehoeren nicht hinein."""
        from musicautomate.gui import startup
        groups = dict(startup.PAGE_PRELOAD)
        groups["(background)"] = startup.BACKGROUND_WARMUP
        for key, modules in groups.items():
            for name in modules:
                with self.subTest(page=key, module=name):
                    self.assertIsNotNone(importlib.util.find_spec(name))
                    self.assertFalse(name.startswith("musicautomate.gui"), name)
                    self.assertFalse(name.startswith("PySide6"), name)

    def test_spotify_pages_do_not_make_the_splash_wait_for_spotipy(self):
        """Auf PAGE_PRELOAD der Startseite wartet der Splash. Die Page-Module
        von Finder/Downloader brauchen spotipy nicht mehr — also darf
        core.spotify_session dort nicht stehen (Review 12.11.2026: der Start
        mit dem Standard dauerte sonst ~0,2 s laenger, kalt Sekunden). Es
        wird stattdessen im Hintergrund aufgewaermt."""
        from musicautomate.gui import startup
        for key in ("finder", "download"):
            self.assertNotIn("musicautomate.core.spotify_session", startup.preload_modules_for(key), key)
            self.assertIn("musicautomate.core.spotify_playlist", startup.preload_modules_for(key), key)
        self.assertIn("musicautomate.core.spotify_session", startup.BACKGROUND_WARMUP)
        self.assertEqual(startup.preload_modules_for("gibtsnicht"), ())

    def test_warmup_follows_the_tab_order_and_skips_what_is_loaded(self):
        from musicautomate.gui import startup
        order = ["finder", "download", "watcher", "genre", "cover", "mp3gain", "export", "autocue"]
        preload = startup.preload_modules_for("finder")
        warm = startup.warmup_modules(order[1:] + ["settings"], skip=preload)
        self.assertEqual(len(warm), len(set(warm)), "keine Dubletten")
        self.assertFalse(set(warm) & set(preload), "Startseite ist schon vorgeladen")
        expected = []
        for key in order[1:] + ["settings"]:
            for name in startup.PAGE_PRELOAD[key]:
                if name not in preload and name not in expected:
                    expected.append(name)
        self.assertEqual(list(warm), expected)
        # Zusammen decken Vorladen + Aufwaermen jede Seite ab.
        everything = set(preload) | set(warm)
        for key in PAGE_KEYS:
            self.assertLessEqual(set(startup.PAGE_PRELOAD[key]), everything, key)

    def test_warmup_ignores_unknown_pages(self):
        from musicautomate.gui import startup
        self.assertEqual(startup.warmup_modules(["gibtsnicht"]), ())


class StartupPlanTests(unittest.TestCase):
    """startup_plan() liest die Modul-Reihenfolge aus der Config."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for p in (
            mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(self._tmp.name) / "config.json"),
            mock.patch.object(config_mod, "_keyring", return_value=None),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset_singleton)
        self._reset_singleton()

    @staticmethod
    def _reset_singleton():
        config_mod.Config._instance = None
        config_mod.Config._data = {}

    def test_default_start_page_is_the_finder(self):
        from musicautomate.gui import startup
        preload, warm = startup.startup_plan()
        self.assertEqual(preload, startup.preload_modules_for("finder"))
        self.assertNotIn("musicautomate.core.spotify_session", preload,
                         "der Splash wartet nicht auf spotipy")
        self.assertIn("musicautomate.core.exporter", warm, "Genre wird nachgeladen")
        self.assertIn("musicautomate.core.cover_fetcher", warm, "Cover/Export (spotipy) ebenso")
        self.assertEqual(warm[0], "musicautomate.core.spotify_session",
                         "spotipy (BACKGROUND_WARMUP) wird als Erstes aufgewaermt")
        self.assertFalse(set(preload) & set(warm))
        self.assertEqual(len(warm), len(set(warm)))

    def test_plan_follows_a_changed_order(self):
        from musicautomate.gui import startup
        mo.save_module_order(["genre", "cover", "mp3gain", "export", "download", "finder", "watcher"])
        preload, warm = startup.startup_plan()
        self.assertEqual(preload, startup.preload_modules_for("genre"))
        self.assertEqual(warm[0], "musicautomate.core.spotify_session")
        self.assertLess(warm.index("musicautomate.core.cover_fetcher"),
                        warm.index("musicautomate.core.artist_watch_status"),
                        "danach in Tab-Reihenfolge: Cover vor Watcher")
        self.assertLess(warm.index("musicautomate.core.artist_watch_status"),
                        warm.index("musicautomate.core.settings_search"),
                        "Einstellungen zuletzt")

    def test_plan_covers_every_page(self):
        from musicautomate.gui import startup
        preload, warm = startup.startup_plan()
        everything = set(preload) | set(warm)
        for key in PAGE_KEYS:
            self.assertLessEqual(set(startup.PAGE_PRELOAD[key]), everything, key)
        self.assertLessEqual(set(startup.BACKGROUND_WARMUP), everything)

    def test_broken_order_in_config_still_yields_a_plan(self):
        """Eine kaputte module_order darf den Start nicht verhindern."""
        from musicautomate.gui import startup
        cfg = config_mod.Config()
        cfg["module_order"] = {"kaputt": True}
        cfg.save()
        preload, warm = startup.startup_plan()
        self.assertEqual(preload, startup.preload_modules_for("finder"))
        self.assertTrue(warm)


# ---------------------------------------------------------------------------
# StartupSequence: Aufwaermen nach dem ersten Anzeigen
# ---------------------------------------------------------------------------

if _QT_OK:
    class _FakeWindow(QMainWindow):
        def prepare_for_show(self):
            pass

        def showMaximized(self):  # kein echtes Maximieren im Test
            self.show()


@unittest.skipUnless(_QT_OK, "PySide6 nicht verfuegbar")
class WarmupSequenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Wegwerf-Module, die ihren Import (Name + Thread) protokollieren.
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.names = ["ma_warm_test_a", "ma_warm_test_b", "ma_warm_test_c"]
        for name in self.names:
            (pathlib.Path(self._tmp.name) / f"{name}.py").write_text(
                "import builtins, threading\n"
                "builtins._ma_warm_log.append((__name__, threading.current_thread().name))\n",
                encoding="utf-8",
            )
        (pathlib.Path(self._tmp.name) / "ma_warm_test_broken.py").write_text(
            "raise RuntimeError('kaputt')\n", encoding="utf-8")
        builtins._ma_warm_log = []
        sys.path.insert(0, self._tmp.name)
        self.addCleanup(self._cleanup_modules)

    def _cleanup_modules(self):
        try:
            sys.path.remove(self._tmp.name)
        except ValueError:
            pass
        for name in self.names + ["ma_warm_test_broken"]:
            sys.modules.pop(name, None)
        if hasattr(builtins, "_ma_warm_log"):
            del builtins._ma_warm_log

    def _sequence(self, **kwargs):
        from musicautomate.gui.startup import StartupSequence, StartupSplash
        splash = StartupSplash()
        self.addCleanup(lambda: (splash.close(), splash.deleteLater()))
        seq = StartupSequence(splash, _FakeWindow, **kwargs)
        self.done = []
        seq.finished.connect(lambda: self.done.append(True))
        self.addCleanup(self._dispose, seq)
        return seq

    @staticmethod
    def _dispose(seq):
        thread = getattr(seq, "_warmup_thread", None)
        if thread is not None:
            thread.join(5)
        if seq.window is not None:
            seq.window.close()
            seq.window.deleteLater()
        QCoreApplication.processEvents()

    def test_warmup_imports_in_order_in_a_background_thread_after_finished(self):
        from musicautomate.gui.startup import StartupSequence
        seq = self._sequence(preload=(self.names[0],), warmup=tuple(self.names[1:]))
        with mock.patch.object(StartupSequence, "WARMUP_DELAY_MS", 30):
            seq.start()
            self.assertTrue(_wait_until(lambda: bool(self.done)), f"error={seq.error!r}")
            self.assertEqual([n for n, _t in builtins._ma_warm_log], [self.names[0]],
                             "beim Anzeigen ist nur die Startseite vorgeladen")
            self.assertTrue(_wait_until(lambda: len(builtins._ma_warm_log) == 3))
        self.assertEqual([n for n, _t in builtins._ma_warm_log], self.names)
        threads = dict(builtins._ma_warm_log)
        self.assertEqual(threads[self.names[0]], "musicautomate-preload")
        self.assertEqual(threads[self.names[1]], "musicautomate-warmup")
        self.assertEqual(threads[self.names[2]], "musicautomate-warmup")
        self.assertNotEqual(threads[self.names[1]], threading.main_thread().name)
        self.assertTrue(seq._warmup_thread.daemon, "darf das Beenden nie aufhalten")
        self.assertEqual(seq.warmup_errors, {})

    def test_without_warmup_no_thread_is_started(self):
        seq = self._sequence(preload=("json",))
        seq.start()
        self.assertTrue(_wait_until(lambda: bool(self.done)))
        _wait_until(lambda: False, 150)
        self.assertIsNone(seq._warmup_thread)

    def test_default_preload_is_empty(self):
        """StartupSequence kennt keine Startseite — make_startup_sequence
        (run_app) uebergibt den Plan."""
        seq = self._sequence()
        self.assertEqual(seq._preload, ())
        self.assertEqual(seq._warmup, ())

    def test_make_startup_sequence_wires_the_plan(self):
        """Die Verdrahtung, an der der ganze Fix haengt: die von run_app
        benutzte Fabrik gibt Vorladen UND Aufwaermen an die Sequenz."""
        from musicautomate.gui import startup
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (
            mock.patch.object(config_mod, "CONFIG_FILE", pathlib.Path(tmp.name) / "config.json"),
            mock.patch.object(config_mod, "_keyring", return_value=None),
            mock.patch.object(config_mod.Config, "_instance", None),
            mock.patch.object(config_mod.Config, "_data", {}),
        ):
            p.start()
            self.addCleanup(p.stop)
        mo.save_module_order(["cover", "genre"])
        splash = startup.StartupSplash()
        self.addCleanup(lambda: (splash.close(), splash.deleteLater()))
        marker = lambda window: None
        seq = startup.make_startup_sequence(splash, _FakeWindow, before_show=marker)
        self.addCleanup(self._dispose, seq)
        preload, warm = startup.startup_plan()
        self.assertEqual(seq._preload, preload)
        self.assertEqual(seq._preload, startup.preload_modules_for("cover"))
        self.assertEqual(seq._warmup, warm)
        self.assertTrue(seq._warmup)
        self.assertIs(seq._before_show, marker)
        self.assertIs(seq._factory, _FakeWindow)
        everything = set(seq._preload) | set(seq._warmup)
        for key in PAGE_KEYS:
            self.assertLessEqual(set(startup.PAGE_PRELOAD[key]), everything, key)

    def test_run_app_builds_the_sequence_through_the_factory(self):
        """run_app selbst laesst sich nicht gefahrlos ausfuehren (echte
        Config, sys.exit) — deshalb am Quelltext: die Sequenz entsteht ueber
        make_startup_sequence, nicht ueber ein nacktes StartupSequence(...)."""
        import inspect
        from musicautomate import app as app_mod
        source = inspect.getsource(app_mod.run_app)
        self.assertIn("make_startup_sequence(splash, MainWindow, before_show=before_show)", source)
        self.assertNotIn("StartupSequence(", source)

    def test_broken_warmup_module_is_logged_and_the_rest_still_loads(self):
        from musicautomate.gui.startup import StartupSequence
        seq = self._sequence(warmup=("ma_warm_test_broken", "musicautomate.gibt_es_nicht_xyz", self.names[1]))
        with mock.patch.object(StartupSequence, "WARMUP_DELAY_MS", 0), \
                self.assertLogs("musicautomate.gui.startup", level="WARNING"):
            seq.start()
            self.assertTrue(_wait_until(lambda: bool(self.done)))
            self.assertTrue(_wait_until(lambda: len(builtins._ma_warm_log) == 1))
            seq._warmup_thread.join(5)
        self.assertIsNone(seq.error, "Fehler beim Aufwaermen brechen nichts ab")
        self.assertEqual(sorted(seq.warmup_errors), ["ma_warm_test_broken", "musicautomate.gibt_es_nicht_xyz"])
        self.assertIsInstance(seq.warmup_errors["ma_warm_test_broken"], RuntimeError)

    def test_failed_start_does_not_warm_up(self):
        from musicautomate.gui.startup import StartupSequence, StartupSplash

        def broken_factory():
            raise ImportError("fehlt")

        splash = StartupSplash()
        self.addCleanup(lambda: (splash.close(), splash.deleteLater()))
        seq = StartupSequence(splash, broken_factory, warmup=(self.names[0],))
        with mock.patch.object(StartupSequence, "WARMUP_DELAY_MS", 0), \
                mock.patch.object(QApplication, "quit"):
            seq.start()
            self.assertTrue(_wait_until(lambda: seq.error is not None))
            _wait_until(lambda: False, 150)
        self.assertIsNone(seq._warmup_thread)
        self.assertEqual(builtins._ma_warm_log, [])


# ---------------------------------------------------------------------------
# Frische Interpreter: was importiert ein Klick wirklich?
# ---------------------------------------------------------------------------

_CHILD_PRELUDE = textwrap.dedent("""
    import atexit, importlib, json, os, shutil, sys, tempfile
    # Isolation wie tests/conftest.py — IM Kindprozess, nicht per Umgebung:
    # die User-Site-Packages liegen unter dem echten %APPDATA%. Das
    # Temp-Verzeichnis raeumt der Kindprozess am Ende selbst weg (als erster
    # atexit-Eintrag registriert -> laeuft zuletzt, nach logging.shutdown).
    _appdata = tempfile.mkdtemp(prefix="ma-tests-child-")
    atexit.register(shutil.rmtree, _appdata, True)
    os.environ["APPDATA"] = _appdata
    os.environ["MUSICAUTOMATE_NO_BOOTSTRAP"] = "1"
    os.environ["MUSICAUTOMATE_ACTIVITY_DIR"] = "off"
    os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    os.environ["MUSICAUTOMATE_NO_VAULT"] = "1"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, {repo!r})

    def third_party(names):
        out = set()
        for name in names:
            mod = sys.modules.get(name)
            path = (getattr(mod, "__file__", None) or "").replace("\\\\", "/").lower()
            if "site-packages" in path and "/pyside6/" not in path and "/shiboken6/" not in path:
                out.add(name.split(".")[0])
        return sorted(out)

    # Schwere Pakete der Standardbibliothek, die ein Seiten-Import ebenfalls
    # nicht nachziehen darf — asyncio war der groesste Brocken der gemessenen
    # Kette (spotipy -> redis -> asyncio) und liegt nicht in site-packages.
    HEAVY_STDLIB = ("asyncio", "concurrent.futures", "http.server", "socketserver",
                    "multiprocessing", "sqlite3", "unittest")

    def heavy_stdlib(names):
        return sorted(h for h in HEAVY_STDLIB
                      if any(n == h or n.startswith(h + ".") for n in names))

    def heavy(names):
        return third_party(names) + heavy_stdlib(names)

    import musicautomate.gui.main_window as mw
    from musicautomate.gui import startup
    PAGE_KEYS = list(mw._PAGE_KEYS)
""")


def _child_env() -> dict:
    """Umgebung fuer den Kindprozess. tests/conftest.py hat %APPDATA% auf ein
    Temp-Verzeichnis umgebogen — ein neuer Interpreter faende darunter seine
    User-Site-Packages (PySide6, mutagen, ...) nicht mehr. Statt das echte
    %APPDATA% zurueckzugeben, wandert deren Pfad (beim Start DIESES Prozesses
    ermittelt) in PYTHONPATH."""
    env = dict(os.environ)
    paths = [site.getusersitepackages()]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def _run_child(body: str) -> dict:
    script = _CHILD_PRELUDE.format(repo=str(REPO)) + textwrap.dedent(body)
    proc = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180, cwd=str(REPO),
        env=_child_env(),
    )
    if proc.returncode != 0:
        raise AssertionError(f"Kindprozess fehlgeschlagen ({proc.returncode}):\n{proc.stderr[-3000:]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


class FreshInterpreterTests(unittest.TestCase):
    def test_spotify_pages_do_not_import_spotipy(self):
        """Der Seiten-Import (GUI-Thread, beim Klick) laesst spotipy liegen —
        es kommt erst im Worker-Thread der Vorschau bzw. beim Aufwaermen."""
        result = _run_child("""
            before = set(sys.modules)
            importlib.import_module("musicautomate.gui.pages.download_page")
            importlib.import_module("musicautomate.gui.pages.finder_page")
            new = set(sys.modules) - before
            print(json.dumps({
                "spotipy": "spotipy" in sys.modules,
                "redis": "redis" in sys.modules,
                "asyncio": "asyncio" in sys.modules,
                "spotify_session": "musicautomate.core.spotify_session" in sys.modules,
                "heavy": heavy(new),
            }))
        """)
        self.assertFalse(result["spotipy"], result)
        self.assertFalse(result["redis"], result)
        self.assertFalse(result["asyncio"], result)
        self.assertFalse(result["spotify_session"], result)
        self.assertEqual(result["heavy"], [], "Seiten-Import zieht schwere Pakete nach")

    def test_spotify_start_page_preload_does_not_load_spotipy(self):
        """Auf das Vorladen der Startseite wartet der Splash: fuer Extended
        Finder (Standard) und Downloader darf es spotipy nicht anfassen —
        und reicht trotzdem, damit der Seiten-Import nichts Schweres zieht."""
        result = _run_child("""
            out = {}
            for key in ("finder", "download"):
                for name in startup.PAGE_PRELOAD[key]:
                    importlib.import_module(name)
                loaded = sorted(n for n in ("spotipy", "redis", "asyncio") if n in sys.modules)
                before = set(sys.modules)
                importlib.import_module(mw._PAGE_SPECS[PAGE_KEYS.index(key)][1])
                out[key] = {"after_preload": loaded, "page": heavy(set(sys.modules) - before)}
            print(json.dumps(out))
        """)
        for key in ("finder", "download"):
            self.assertEqual(result[key], {"after_preload": [], "page": []}, key)

    def test_after_the_full_warmup_no_page_import_pulls_heavy_packages(self):
        """Nach Vorladen + Aufwaermen importiert der erste Klick auf IRGENDEIN
        Modul nur noch Projekt-Code (Qt-Klassen der Seite) — kein Fremdpaket
        und kein schweres Paket der Standardbibliothek."""
        result = _run_child("""
            preload, warm = startup.startup_plan()
            for name in preload + warm:
                importlib.import_module(name)
            leaks = {}
            for idx, key in enumerate(PAGE_KEYS):
                before = set(sys.modules)
                importlib.import_module(mw._PAGE_SPECS[idx][1])
                found = heavy(set(sys.modules) - before)
                if found:
                    leaks[key] = found
            print(json.dumps({"leaks": leaks, "spotipy": "spotipy" in sys.modules}))
        """)
        self.assertEqual(result["leaks"], {})
        self.assertTrue(result["spotipy"], "das Aufwaermen laedt spotipy (Cover/Export, Vorschau-Worker)")

    def test_each_page_preload_alone_covers_its_own_page(self):
        """Fuer JEDE moegliche Startseite: ihr PAGE_PRELOAD-Eintrag genuegt,
        damit prepare_for_show() auf dem GUI-Thread kein schweres Paket mehr
        importiert (ein Kindprozess je Seite, parallel gestartet)."""
        def check(index_and_key):
            idx, key = index_and_key
            return key, _run_child(f"""
                for name in startup.PAGE_PRELOAD[{key!r}]:
                    importlib.import_module(name)
                before = set(sys.modules)
                importlib.import_module(mw._PAGE_SPECS[{idx}][1])
                print(json.dumps({{"heavy": heavy(set(sys.modules) - before)}}))
            """)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = dict(pool.map(check, enumerate(PAGE_KEYS)))
        self.assertEqual({k: v["heavy"] for k, v in results.items() if v["heavy"]}, {})

    def test_preload_modules_create_no_qt_objects_and_import_no_gui_code(self):
        """Das Aufwaermen laeuft im Thread: die Module duerfen kein GUI-Modul
        des Projekts und keine weiteren Qt-Module nachziehen."""
        result = _run_child("""
            before = set(sys.modules)
            preload, warm = startup.startup_plan()
            for key in PAGE_KEYS:
                for name in startup.PAGE_PRELOAD[key]:
                    importlib.import_module(name)
            for name in preload + warm:
                importlib.import_module(name)
            new = set(sys.modules) - before
            print(json.dumps({
                "gui": sorted(n for n in new if n.startswith("musicautomate.gui")),
                "qt": sorted(n for n in new if n.startswith("PySide6")),
            }))
        """)
        self.assertEqual(result["gui"], [])
        self.assertEqual(result["qt"], [])

    def test_opening_a_page_after_the_warmup_imports_nothing_heavy(self):
        """Der ganze Klick, nicht nur der Modul-Import: nach dem Aufwaermen
        baut und oeffnet _switch_page jede Seite (Konstruktor + refresh), ohne
        dass auf dem GUI-Thread noch ein schweres Paket importiert wird.
        Ohne Token/Netz, ohne Zotify-Login, Verzeichnisse im Temp-Ordner."""
        result = _run_child("""
            import faulthandler
            # Haengt der Kindprozess doch einmal: nach 60 s alle Thread-
            # Tracebacks nach stderr und Abbruch (statt stummem Timeout).
            faulthandler.dump_traceback_later(60, exit=True)
            from unittest import mock
            from PySide6.QtWidgets import QApplication
            app = QApplication([])
            from musicautomate.core.config import Config
            cfg = Config()
            for key in ("music_dir", "library_dir", "dump_dir"):
                path = os.path.join(_appdata, key)
                os.makedirs(path, exist_ok=True)
                cfg[key] = path
            cfg.save()
            preload, warm = startup.startup_plan()
            for name in preload + warm:
                importlib.import_module(name)
            creds = mock.patch("musicautomate.core.zotify_config.zotify_credentials_path")
            creds.start().return_value.exists.return_value = True
            window = mw.MainWindow()
            leaks, classes = {}, {}
            order = [window.start_page_index()] + [
                i for i in range(len(PAGE_KEYS)) if i != window.start_page_index()]
            for idx in order:
                before = set(sys.modules)
                window._switch_page(idx)
                found = heavy(set(sys.modules) - before)
                classes[PAGE_KEYS[idx]] = type(window._pages[idx]).__name__
                if found:
                    leaks[PAGE_KEYS[idx]] = found
            print(json.dumps({"leaks": leaks, "classes": classes}))
            sys.stdout.flush()
            # Sofort beenden — kein Qt-Abbau und kein stop_workers() mit
            # laufenden Scan-Threads der Seiten: dessen terminate()-Notnagel
            # kann einen Thread treffen, der gerade den GIL haelt, und der
            # Kindprozess hinge dann bis zum Timeout (einmal beobachtet).
            import logging
            logging.shutdown()   # gibt musicautomate.log frei (sonst bleibt der Ordner liegen)
            shutil.rmtree(_appdata, True)
            os._exit(0)
        """)
        self.assertEqual(result["leaks"], {})
        self.assertEqual(result["classes"]["finder"], "FinderPage")
        self.assertEqual(result["classes"]["autocue"], "AutoCuePage")
        self.assertEqual(len(result["classes"]), len(PAGE_KEYS), "jede Seite wurde wirklich gebaut")
        self.assertEqual(len(PAGE_KEYS), 9, "8 Module + Einstellungen (seit dem Modul Auto-Cue)")


if __name__ == "__main__":
    unittest.main()
