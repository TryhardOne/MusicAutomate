"""Nur eine laufende Instanz (15.11.2026).

Zwei MusicAutomate-Fenster gleichzeitig teilten sich config.json, Token und
Playlists. Jetzt haelt die erste Instanz einen benannten Windows-Mutex (je
Datenverzeichnis); ein zweiter Start holt ihr Fenster nach vorn und endet.

Aufbau der Tests:
* Entscheidungslogik (acquire_or_activate / activate_window) gegen eine
  Fake-Win32-Schicht — das ECHTE Aktivieren wuerde dem Nutzer waehrend des
  Testlaufs den Fokus wegnehmen und bleibt deshalb draussen.
* Echte Win32-Aufrufe nur, wo sie nichts stoeren: Mutex (auch ueber
  Prozessgrenzen) und Fenster-Property an einem winzigen Fenster ausserhalb
  des Bildschirms, das nie aktiviert wird.
* Verdrahtung: app.main, start.pyw, musicautomate/main.py, MainWindow.closeEvent.

Jeder Test nutzt einen eigenen Zufalls-Schluessel; der Standard-Schluessel
haengt am Temp-APPDATA der Suite (tests/conftest.py) — die echte, laufende App
wird nie beruehrt.
"""

import ast
import ctypes
import json
import os
import pathlib
import runpy
import subprocess
import sys
import threading
import types
import uuid

import pytest

from musicautomate import app as app_mod
from musicautomate import single_instance as si
from musicautomate.core import config as config_mod
from tests import conftest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
win32_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows-Mutex/-Fenster")


def _key() -> str:
    return "test" + uuid.uuid4().hex[:12]


@pytest.fixture(autouse=True)
def _no_leftover_guard(monkeypatch):
    """Kein Test hinterlaesst eine gehaltene Sperre oder gemerkte Warnung."""
    si.release()
    monkeypatch.setattr(si, "_deferred_warning", None)
    yield
    si.release()


# ---------------------------------------------------------------------------
# Fake-Win32-Schicht
# ---------------------------------------------------------------------------

class FakeApi:
    """Bildet Mutex-Tabelle, Fenster und Vordergrund nach. `foreign` sind
    Mutexe anderer Prozesse; `script` laeuft bei jedem sleep() der Warte-
    schleife (ein Eintrag pro Aufruf) und simuliert, was die erste Instanz
    inzwischen tut."""

    def __init__(self):
        self.foreign: set[str] = set()
        self.denied: set[str] = set()
        self.own: dict[int, str] = {}
        self._next_handle = 100
        self.windows: dict[int, dict] = {}
        self.foreground = 0
        self.allow_plain = True
        self.allow_force = True
        self.calls: list[tuple] = []
        self.script: list = []
        self.now = 0.0
        # Wie ShowWindowAsync: das Wiederherstellen wirkt erst nach so vielen
        # sleep()-Schritten (0 = sofort).
        self.restore_delay = 0
        self._restoring: dict[int, int] = {}

    # Uhr + Schlaf fuer die Schleifen
    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.calls.append(("sleep", seconds))
        self.now += seconds
        for hwnd in list(self._restoring):
            self._restoring[hwnd] -= 1
            if self._restoring[hwnd] <= 0:
                del self._restoring[hwnd]
                self._finish_restore(hwnd)
        if self.script:
            self.script.pop(0)()

    def add_window(self, hwnd, *, prop=None, visible=True, iconic=False, popup=0):
        self.windows[hwnd] = {"props": {prop} if prop else set(), "visible": visible,
                              "iconic": iconic, "popup": popup}

    # -- wie _Win32 --
    def create_mutex(self, name):
        self.calls.append(("create_mutex", name))
        if name in self.denied:
            return 0, True
        self._next_handle += 1
        handle = self._next_handle
        existed = name in self.foreign or name in self.own.values()
        self.own[handle] = name
        return handle, existed

    def close_handle(self, handle):
        self.calls.append(("close_handle", handle))
        del self.own[handle]

    def set_prop(self, hwnd, name):
        self.windows[hwnd]["props"].add(name)
        return True

    def remove_prop(self, hwnd, name):
        self.windows[hwnd]["props"].discard(name)

    def find_window(self, prop):
        for hwnd, w in self.windows.items():
            if prop in w["props"] and w["visible"]:
                return hwnd
        return 0

    def is_window(self, hwnd):
        return hwnd in self.windows

    def is_visible(self, hwnd):
        return self.windows[hwnd]["visible"]

    def is_iconic(self, hwnd):
        return self.windows[hwnd]["iconic"]

    def restore(self, hwnd):
        self.calls.append(("restore", hwnd))
        if self.restore_delay:
            self._restoring[hwnd] = self.restore_delay
        else:
            self._finish_restore(hwnd)

    def _finish_restore(self, hwnd):
        w = self.windows[hwnd]
        w["iconic"] = False
        # Mit dem Hauptfenster erscheinen auch seine Dialoge wieder.
        if w["popup"]:
            self.windows[w["popup"]]["visible"] = True

    def last_active_popup(self, hwnd):
        return self.windows[hwnd]["popup"] or hwnd

    def foreground_window(self):
        return self.foreground

    def set_foreground(self, hwnd):
        self.calls.append(("set_foreground", hwnd))
        if self.allow_plain:
            self.foreground = hwnd

    def force_foreground(self, hwnd):
        self.calls.append(("force_foreground", hwnd))
        if self.allow_force:
            self.foreground = hwnd

    def flash(self, hwnd):
        self.calls.append(("flash", hwnd))

    def message_box(self, title, text):
        self.calls.append(("message_box", title, text))

    def names(self, kind):
        return [c for c in self.calls if c[0] == kind]


def _start(api, key, **kwargs):
    kwargs.setdefault("sleep", api.sleep)
    kwargs.setdefault("clock", api.clock)
    return si.acquire_or_activate(key, api=api, **kwargs)


@pytest.fixture
def api():
    return FakeApi()


@pytest.fixture
def fast_activate(monkeypatch, api):
    """activate_window ohne echten Thread/echte Wartezeit (Fake-Uhr)."""
    monkeypatch.setattr(
        si, "_activate_bounded",
        lambda hwnd, api_: si.activate_window(hwnd, api_, sleep=api.sleep, clock=api.clock))


# ---------------------------------------------------------------------------
# Erste Instanz
# ---------------------------------------------------------------------------

def test_first_start_acquires_the_guard(api):
    key = _key()

    assert _start(api, key) is True

    assert list(api.own.values()) == ["Local\\MusicAutomate.SingleInstance." + key]
    assert si._guard is not None and si._guard.held


def test_acquire_is_idempotent_while_held(api):
    key = _key()
    assert _start(api, key) is True

    assert _start(api, key) is True

    assert len(api.names("create_mutex")) == 1, "kein zweiter Mutex im selben Prozess"


def test_release_frees_mutex_and_window_prop_and_is_idempotent(api):
    key = _key()
    api.add_window(11)
    _start(api, key)
    si.mark_main_window(11)
    assert api.windows[11]["props"] == {"MusicAutomate.SingleInstance." + key}

    si.release()
    si.release()

    assert api.own == {}
    assert api.windows[11]["props"] == set()
    assert si._guard is None


def test_release_survives_an_already_destroyed_window(api):
    key = _key()
    api.add_window(11)
    _start(api, key)
    si.mark_main_window(11)
    del api.windows[11]  # Fenster ist schon zerstoert

    si.release()

    assert api.own == {}


def test_marking_a_new_window_unmarks_the_previous_one(api):
    """Nach einem Autoinstall-Neuversuch baut run_app ein neues Hauptfenster —
    ein zweiter Start darf dann nicht mehr das alte (tote) finden."""
    key = _key()
    api.add_window(11)
    api.add_window(12)
    _start(api, key)
    si.mark_main_window(11)

    si.mark_main_window(12)

    assert api.windows[11]["props"] == set()
    assert si._guard.find_window() == 12


def test_mark_and_unmark_are_noops_without_guard(api):
    api.add_window(11)

    si.mark_main_window(11)
    si.unmark_main_window()

    assert api.windows[11]["props"] == set()


def test_unmark_hides_the_window_from_a_second_start(api):
    key = _key()
    api.add_window(11)
    _start(api, key)
    si.mark_main_window(11)
    assert si._guard.find_window() == 11

    si.unmark_main_window()

    assert si._guard.find_window() == 0
    assert si._guard.held, "die Sperre bleibt bis release() bestehen"


# ---------------------------------------------------------------------------
# Zweiter Start
# ---------------------------------------------------------------------------

def _running_instance(api, key, hwnd=11, **window):
    api.foreign.add("Local\\MusicAutomate.SingleInstance." + key)
    api.add_window(hwnd, prop="MusicAutomate.SingleInstance." + key, **window)
    return hwnd


def test_second_start_activates_the_window_and_gives_up(api, fast_activate):
    key = _key()
    hwnd = _running_instance(api, key)

    assert _start(api, key) is False

    assert api.foreground == hwnd
    assert api.own == {}, "das Handle auf den fremden Mutex wird sofort geschlossen"
    assert si._guard is None
    assert api.names("message_box") == []
    assert api.names("restore") == [], "ein sichtbares Fenster wird nicht umgebaut"
    assert api.names("force_foreground") == [] and api.names("flash") == [], (
        "der Ausweichweg bleibt aus, wenn Windows den Wechsel zulaesst")


def test_activate_window_reports_success(api):
    api.add_window(11)

    assert si.activate_window(11, api, sleep=api.sleep, clock=api.clock) is True


def test_second_start_restores_a_minimized_window_first(api, fast_activate):
    key = _key()
    hwnd = _running_instance(api, key, iconic=True)

    assert _start(api, key) is False

    order = [c[0] for c in api.calls if c[0] in ("restore", "set_foreground")]
    assert order == ["restore", "set_foreground"]
    assert api.windows[hwnd]["iconic"] is False
    assert api.foreground == hwnd


def test_open_modal_dialog_gets_the_foreground(api, fast_activate):
    key = _key()
    hwnd = _running_instance(api, key, popup=22)
    api.add_window(22)

    assert _start(api, key) is False

    assert api.foreground == 22, "das gesperrte Hauptfenster nach vorn zu holen nuetzt nichts"


def test_dialog_of_a_minimized_window_is_found_after_restoring(api, fast_activate):
    """Solange das Hauptfenster minimiert ist, sind seine Dialoge versteckt —
    das Ziel darf erst nach dem Wiederherstellen bestimmt werden."""
    key = _key()
    _running_instance(api, key, iconic=True, popup=22)
    api.add_window(22, visible=False)

    assert _start(api, key) is False

    assert api.foreground == 22


def test_waits_for_the_asynchronous_restore(api, fast_activate):
    """ShowWindowAsync kehrt sofort zurueck; wiederhergestellt ist das Fenster
    erst, wenn die erste Instanz die Nachricht verarbeitet hat. Ohne Warten
    waere der Dialog noch versteckt und das gesperrte Hauptfenster das Ziel."""
    key = _key()
    hwnd = _running_instance(api, key, iconic=True, popup=22)
    api.add_window(22, visible=False)
    api.restore_delay = 3

    assert _start(api, key) is False

    assert api.windows[hwnd]["iconic"] is False
    assert api.names("set_foreground") == [("set_foreground", 22)]
    assert api.foreground == 22


def test_hidden_popup_is_ignored(api, fast_activate):
    key = _key()
    hwnd = _running_instance(api, key, popup=22)
    api.add_window(22, visible=False)

    assert _start(api, key) is False

    assert api.foreground == hwnd


def test_denied_foreground_falls_back_to_attached_input(api, fast_activate):
    key = _key()
    hwnd = _running_instance(api, key)
    api.allow_plain = False

    assert _start(api, key) is False

    assert api.names("force_foreground") == [("force_foreground", hwnd)]
    assert api.foreground == hwnd
    assert api.names("flash") == []


def test_taskbar_flashes_when_windows_refuses_everything(api):
    hwnd = 11
    api.add_window(hwnd)
    api.allow_plain = api.allow_force = False

    assert si.activate_window(hwnd, api, sleep=api.sleep, clock=api.clock) is False

    assert api.names("flash") == [("flash", hwnd)]


def test_taskbar_entry_of_the_main_window_flashes_not_the_dialog(api):
    """Der Taskleisten-Eintrag gehoert dem Hauptfenster; Dialoge haben keinen."""
    api.add_window(11, popup=22)
    api.add_window(22)
    api.allow_plain = api.allow_force = False

    assert si.activate_window(11, api, sleep=api.sleep, clock=api.clock) is False

    assert api.names("set_foreground") == [("set_foreground", 22)]
    assert api.names("flash") == [("flash", 11)]


def test_bounded_activation_passes_the_result_on(api, monkeypatch):
    monkeypatch.setattr(si, "activate_window", lambda hwnd, api_: True)

    assert si._activate_bounded(11, api) is True


def test_activation_never_blocks_the_second_start(api, monkeypatch):
    """Haengt ein Win32-Aufruf (fremdes Fenster reagiert nicht), endet der
    zweite Start nach ACTIVATE_TIMEOUT_S trotzdem."""
    import threading
    release = threading.Event()
    monkeypatch.setattr(si, "ACTIVATE_TIMEOUT_S", 0.05)
    monkeypatch.setattr(si, "activate_window", lambda hwnd, api_: release.wait(5))
    try:
        assert si._activate_bounded(11, api) is False
    finally:
        release.set()


def test_activation_errors_do_not_escape(api, monkeypatch, caplog):
    def boom(hwnd, api_):
        raise OSError("simuliert")
    monkeypatch.setattr(si, "activate_window", boom)

    with caplog.at_level("WARNING", logger="musicautomate.single_instance"):
        assert si._activate_bounded(11, api) is False

    assert "aktiviert" in caplog.text


def test_activation_survives_a_thread_that_cannot_start(api, monkeypatch, caplog):
    import threading

    def no_thread(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(threading.Thread, "start", no_thread)

    with caplog.at_level("WARNING", logger="musicautomate.single_instance"):
        assert si._activate_bounded(11, api) is False

    assert "aktiviert" in caplog.text


def test_waits_for_the_window_of_a_starting_instance(api, fast_activate):
    """Doppelstart: die erste Instanz zeigt noch den Splash. Der zweite Start
    wartet und aktiviert das Hauptfenster, sobald es da ist."""
    key = _key()
    api.foreign.add("Local\\MusicAutomate.SingleInstance." + key)
    api.script = [
        lambda: None,
        lambda: None,
        lambda: api.add_window(11, prop="MusicAutomate.SingleInstance." + key),
    ]

    assert _start(api, key) is False

    assert api.foreground == 11
    assert len([c for c in api.calls if c == ("sleep", si.POLL_INTERVAL_S)]) == 3
    assert api.own == {}


def test_not_yet_visible_window_is_not_activated(api, fast_activate):
    """Die Property sitzt schon vor showMaximized() am Fenster — sichtbar ist
    es erst danach."""
    key = _key()
    hwnd = _running_instance(api, key, visible=False)
    api.script = [lambda: api.windows[hwnd].update(visible=True)]

    assert _start(api, key) is False

    assert api.names("set_foreground") == [("set_foreground", hwnd)]
    assert api.calls.index(("sleep", si.POLL_INTERVAL_S)) < api.calls.index(("set_foreground", hwnd))


def test_takes_over_when_the_first_instance_exits(api):
    """Schliessen und sofort neu oeffnen: die alte Instanz hat ihr Fenster
    schon abgemeldet und gibt den Mutex frei — der zweite Start laeuft an."""
    key = _key()
    name = "Local\\MusicAutomate.SingleInstance." + key
    api.foreign.add(name)
    api.script = [lambda: None, lambda: api.foreign.discard(name)]

    assert _start(api, key) is True

    assert list(api.own.values()) == [name]
    assert si._guard is not None and si._guard.held
    assert api.names("message_box") == []


def test_explains_itself_when_no_window_ever_shows(api, tmp_path, monkeypatch):
    key = _key()
    api.foreign.add("Local\\MusicAutomate.SingleInstance." + key)
    _config_with_language(tmp_path, monkeypatch, "de")
    # Binaer exakt darstellbares Intervall: die Fake-Uhr summiert Floats.
    monkeypatch.setattr(si, "POLL_INTERVAL_S", 0.25)

    assert _start(api, key, wait_s=1.0) is False

    boxes = api.names("message_box")
    assert len(boxes) == 1
    assert boxes[0][1] == "MusicAutomate"
    assert boxes[0][2] == si.BUSY_MESSAGE
    assert api.names("sleep") == [("sleep", 0.25)] * 4, "genau bis wait_s warten, nicht laenger"
    assert api.now == 1.0
    assert api.own == {}, "kein Handle bleibt offen"
    assert si._guard is None


def test_default_wait_is_long_enough_for_a_closing_export():
    """closeEvent wartet bei laufendem Export bis ~30 s auf die aktuelle Datei
    (ExportWorker.graceful_wait_ms) — so lange muss ein Neustart mitwarten."""
    assert si.WAIT_FOR_WINDOW_S >= 30


def test_lock_errors_while_waiting_never_start_a_second_instance(api, caplog):
    """Steht fest, dass eine Instanz laeuft, darf ein spaeterer Fehler der
    Sperre nicht mehr in den Fail-open-Zweig fuehren."""
    key = _key()
    name = "Local\\MusicAutomate.SingleInstance." + key
    api.foreign.add(name)
    real_create = api.create_mutex
    attempts = []

    def flaky(mutex_name):
        attempts.append(mutex_name)
        if len(attempts) > 1:
            raise OSError("simuliert")
        return real_create(mutex_name)
    api.create_mutex = flaky
    seen = []

    with caplog.at_level("WARNING", logger="musicautomate.single_instance"):
        assert _start(api, key, wait_s=0.3, notify=seen.append) is False

    assert len(attempts) > 2, "weiter warten statt beim ersten Fehler aufzugeben"
    assert seen == [api], "nach der Frist kommt der Hinweis"
    assert si._guard is None and si._deferred_warning is None


def test_unexpected_error_while_waiting_ends_with_the_hint(api, caplog):
    key = _key()
    api.foreign.add("Local\\MusicAutomate.SingleInstance." + key)

    def boom(prop):
        raise RuntimeError("simuliert")
    api.find_window = boom
    seen = []

    with caplog.at_level("WARNING", logger="musicautomate.single_instance"):
        assert _start(api, key, notify=seen.append) is False

    assert seen == [api]
    assert "Warten auf die laufende Instanz" in caplog.text


def test_broken_hint_still_refuses_the_second_start(api, caplog):
    key = _key()
    api.foreign.add("Local\\MusicAutomate.SingleInstance." + key)

    def boom(api_):
        raise OSError("simuliert")

    with caplog.at_level("WARNING", logger="musicautomate.single_instance"):
        assert _start(api, key, wait_s=0.0, notify=boom) is False

    assert "Hinweis" in caplog.text


def test_custom_notify_replaces_the_message_box(api):
    key = _key()
    api.foreign.add("Local\\MusicAutomate.SingleInstance." + key)
    seen = []

    assert _start(api, key, wait_s=0.0, notify=seen.append) is False

    assert seen == [api]
    assert api.names("message_box") == []


def test_mutex_of_an_elevated_process_counts_as_running(api):
    """CreateMutex liefert ACCESS_DENIED, wenn die laufende Instanz mit
    anderen Rechten (Administrator) gestartet wurde."""
    key = _key()
    api.denied.add("Local\\MusicAutomate.SingleInstance." + key)

    assert _start(api, key, wait_s=0.0, notify=lambda a: None) is False

    assert api.names("close_handle") == []


def test_broken_guard_never_blocks_the_start(api, caplog):
    def boom(name):
        raise OSError("simuliert")
    api.create_mutex = boom

    assert _start(api, _key()) is True

    assert si._guard is None
    assert api.names("message_box") == []


def test_fail_open_warning_is_kept_until_the_log_file_exists(api, caplog):
    """Vor run_app hat der Logger keinen Handler (unter pythonw ginge die
    Warnung verloren) — sie wird gemerkt und nach AppLogger() nachgereicht,
    genau einmal (run_with_autoinstall kann run_app erneut aufrufen)."""
    def boom(name):
        raise OSError("simuliert")
    api.create_mutex = boom

    with caplog.at_level("WARNING", logger="musicautomate.single_instance"):
        _start(api, _key())
        assert caplog.records == [], "noch nichts geloggt"

        si.log_deferred_warning()
        si.log_deferred_warning()

    assert len(caplog.records) == 1
    assert "Einzelinstanz-Sperre nicht verfuegbar" in caplog.text
    assert "OSError: simuliert" in caplog.text


def test_nothing_is_deferred_on_a_normal_start(api, caplog):
    _start(api, _key())

    with caplog.at_level("WARNING", logger="musicautomate.single_instance"):
        si.log_deferred_warning()

    assert caplog.records == []


def test_other_platforms_start_without_guard(monkeypatch):
    monkeypatch.setattr(si, "_default_api", lambda: None)

    assert si.acquire_or_activate(_key()) is True

    assert si._guard is None


# ---------------------------------------------------------------------------
# Schluessel
# ---------------------------------------------------------------------------

def test_key_is_stable_per_data_directory(tmp_path):
    base = tmp_path / "Roaming" / "MusicAutomate"

    key = si.instance_key(base)

    assert key == si.instance_key(str(base) + os.sep)
    assert key == si.instance_key(str(base).upper()) or sys.platform != "win32"
    assert key != si.instance_key(tmp_path / "Other" / "MusicAutomate")
    assert len(key) == 16 and all(c in "0123456789abcdef" for c in key)


def test_default_key_follows_the_app_data_dir_and_spares_the_real_app():
    assert si.instance_key() == si.instance_key(config_mod.APP_DATA_DIR)
    if conftest.REAL_APPDATA:
        real = pathlib.Path(conftest.REAL_APPDATA) / "MusicAutomate"
        assert si.instance_key() != si.instance_key(real), (
            "die Suite darf die Sperre der echten App nie belegen oder sehen")


# ---------------------------------------------------------------------------
# Hinweistext
# ---------------------------------------------------------------------------

def test_message_has_an_english_translation():
    from musicautomate.core import i18n
    assert si.BUSY_MESSAGE in i18n._EN


def _config_with_language(tmp_path, monkeypatch, language):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"language": language}), encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", cfg)


def test_message_follows_the_configured_language(tmp_path, monkeypatch):
    from musicautomate.core import i18n
    _config_with_language(tmp_path, monkeypatch, "en")
    # set_language ohne Signal (stehengebliebene Fenster anderer Tests sollen
    # sich nicht neu aufbauen); monkeypatch stellt die Sprache zurueck.
    monkeypatch.setattr(i18n, "set_language",
                        lambda lang: monkeypatch.setattr(i18n, "_current_language", lang))

    text = si._translate(si.BUSY_MESSAGE)

    assert text == i18n._EN[si.BUSY_MESSAGE]
    assert text.startswith("MusicAutomate is already running")
    assert text.count("\n\n") == si.BUSY_MESSAGE.count("\n\n") == 1


def test_message_stays_german_for_german_or_unreadable_config(tmp_path, monkeypatch):
    _config_with_language(tmp_path, monkeypatch, "de")
    assert si._translate(si.BUSY_MESSAGE) == si.BUSY_MESSAGE

    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "fehlt.json")
    assert si._translate(si.BUSY_MESSAGE) == si.BUSY_MESSAGE

    broken = tmp_path / "kaputt.json"
    broken.write_text("{nicht json", encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", broken)
    assert si._translate(si.BUSY_MESSAGE) == si.BUSY_MESSAGE


def test_translating_never_writes_the_config(tmp_path, monkeypatch):
    _config_with_language(tmp_path, monkeypatch, "de")
    before = config_mod.CONFIG_FILE.read_bytes()

    si._translate(si.BUSY_MESSAGE)

    assert config_mod.CONFIG_FILE.read_bytes() == before
    assert list(tmp_path.iterdir()) == [config_mod.CONFIG_FILE]


# ---------------------------------------------------------------------------
# Echtes Win32: Mutex
# ---------------------------------------------------------------------------

@win32_only
def test_real_mutex_excludes_a_second_guard_until_release():
    win = si._default_api()
    key = _key()
    first, second = si.InstanceGuard(key, win), si.InstanceGuard(key, win)
    try:
        assert first.try_acquire() is True
        assert first.try_acquire() is True, "idempotent"
        assert second.try_acquire() is False
        assert second.held is False

        first.release()

        assert second.try_acquire() is True
    finally:
        first.release()
        second.release()


@win32_only
def test_rejected_guard_does_not_keep_the_mutex_alive():
    """Ein wartender zweiter Start darf den Mutex der beendeten ersten Instanz
    nicht am Leben halten — sonst blockierten sich zwei Wartende gegenseitig."""
    win = si._default_api()
    key = _key()
    first, waiting, third = (si.InstanceGuard(key, win) for _ in range(3))
    try:
        assert first.try_acquire() is True
        assert waiting.try_acquire() is False
        first.release()

        assert third.try_acquire() is True
    finally:
        for guard in (first, waiting, third):
            guard.release()


@win32_only
def test_mutex_handle_is_not_inherited_by_child_processes():
    """Selenium startet geckodriver mit vererbten Handles — ein vererbbarer
    Mutex liesse ein verwaistes Firefox die App dauerhaft blockieren."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetHandleInformation.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    handle_flag_inherit = 0x1
    guard = si.InstanceGuard(_key(), si._default_api())
    try:
        assert guard.try_acquire() is True
        flags = ctypes.c_uint32(0xFFFFFFFF)

        assert kernel32.GetHandleInformation(guard._handle, ctypes.byref(flags))

        assert flags.value & handle_flag_inherit == 0
    finally:
        guard.release()


@win32_only
def test_real_mutex_of_another_security_context_counts_as_running():
    """Laeuft die erste Instanz mit anderen Rechten (als Administrator),
    scheitert CreateMutexW an ihrem Mutex mit ACCESS_DENIED. Das muss als
    "laeuft bereits" zaehlen — im Fail-open-Zweig startete sonst eine zweite
    Instanz. Nachgestellt mit einem Mutex, dessen Zugriffsliste LEER ist
    (niemand darf ihn oeffnen; eine fehlende Liste hiesse: jeder darf)."""
    win = si._default_api()
    key = _key()
    name = si.InstanceGuard(key, win).mutex_name
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", ctypes.c_uint32), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", ctypes.c_int)]

    descriptor = ctypes.create_string_buffer(64)
    acl = ctypes.create_string_buffer(64)
    assert advapi32.InitializeSecurityDescriptor(descriptor, 1)
    assert advapi32.InitializeAcl(acl, len(acl), 2)
    assert advapi32.SetSecurityDescriptorDacl(descriptor, True, acl, False)
    attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes),
                                    ctypes.cast(descriptor, ctypes.c_void_p), False)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    locked = kernel32.CreateMutexW(ctypes.byref(attributes), False, name)
    assert locked, "Mutex mit leerer Zugriffsliste nicht angelegt"
    seen = []
    try:
        assert win.create_mutex(name) == (0, True)

        assert si.acquire_or_activate(key, api=win, wait_s=0.0, notify=seen.append) is False

        assert seen == [win]
        assert si._guard is None and si._deferred_warning is None
    finally:
        kernel32.CloseHandle(locked)


@win32_only
def test_real_name_clash_fails_open_instead_of_blocking_the_app():
    """Belegt ein anderes Kernel-Objekt den Namen (hier ein Event), kann der
    Mutex nie entstehen — die App startet dann ohne Sperre, statt fuer immer
    unstartbar zu sein, und merkt sich die Warnung fuers Log."""
    win = si._default_api()
    key = _key()
    name = si.InstanceGuard(key, win).mutex_name
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.restype = ctypes.c_void_p
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    event = kernel32.CreateEventW(None, True, False, name)
    assert event, "Event nicht angelegt"
    try:
        with pytest.raises(OSError) as error:
            win.create_mutex(name)
        assert error.value.winerror == 6  # ERROR_INVALID_HANDLE

        assert si.acquire_or_activate(key, api=win, wait_s=0.0, notify=lambda a: None) is True

        assert si._guard is None
        assert "Einzelinstanz-Sperre nicht verfuegbar" in si._deferred_warning
    finally:
        kernel32.CloseHandle(event)


@win32_only
def test_other_guards_use_other_mutexes():
    win = si._default_api()
    a, b = si.InstanceGuard(_key(), win), si.InstanceGuard(_key(), win)
    try:
        assert a.try_acquire() is True
        assert b.try_acquire() is True
    finally:
        a.release()
        b.release()


_HOLDER = (
    "import sys\n"
    "from musicautomate import single_instance as si\n"
    "guard = si.InstanceGuard(sys.argv[1], si._default_api())\n"
    "print(guard.try_acquire(), flush=True)\n"
    "sys.stdin.readline()\n"
)


@win32_only
def test_mutex_spans_processes_and_dies_with_its_owner():
    """Die Sperre gilt ueber Prozessgrenzen — und verschwindet, wenn der
    Besitzer hart beendet wird (keine liegengebliebene Sperrdatei)."""
    win = si._default_api()
    key = _key()
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, key], cwd=str(PROJECT_ROOT),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        creationflags=subprocess.CREATE_NO_WINDOW)
    guard = si.InstanceGuard(key, win)
    # readline() hat kein Timeout (und select() kann unter Windows keine
    # Pipes): haengt das Kind, beendet der Timer es — readline liefert dann ''.
    watchdog = threading.Timer(30, holder.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        assert holder.stdout.readline().strip() == "True"
        assert guard.try_acquire() is False

        holder.kill()
        holder.wait(timeout=10)

        assert guard.try_acquire() is True
    finally:
        watchdog.cancel()
        if holder.poll() is None:
            holder.kill()
            holder.wait(timeout=10)
        holder.stdin.close()
        holder.stdout.close()
        guard.release()


@win32_only
def test_second_process_reports_running_instance_and_exits(tmp_path):
    """Der echte Ablauf eines zweiten Starts in einem eigenen Prozess — ohne
    Fenster der ersten Instanz endet er nach wait_s mit dem Hinweis."""
    win = si._default_api()
    key = _key()
    first = si.InstanceGuard(key, win)
    assert first.try_acquire() is True
    code = (
        "import sys\n"
        "from musicautomate import single_instance as si\n"
        "seen = []\n"
        "ok = si.acquire_or_activate(sys.argv[1], wait_s=0.3, notify=seen.append)\n"
        "print(ok, len(seen), 'PySide6' in sys.modules, flush=True)\n"
    )
    try:
        out = subprocess.run(
            [sys.executable, "-c", code, key], cwd=str(PROJECT_ROOT),
            capture_output=True, text=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        first.release()

    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["False", "1", "False"], (
        "abgewiesen, Hinweis gezeigt, und das ganz ohne Qt-Import")


# ---------------------------------------------------------------------------
# Echtes Win32: Fenster-Property
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.CreateWindowExW.restype = ctypes.c_void_p
    _user32.CreateWindowExW.argtypes = [
        ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]
    _user32.DestroyWindow.argtypes = [ctypes.c_void_p]
    _user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]

_WS_POPUP, _WS_VISIBLE = 0x80000000, 0x10000000
_WS_EX_TOOLWINDOW, _WS_EX_NOACTIVATE = 0x00000080, 0x08000000
_SW_HIDE, _SW_SHOWNOACTIVATE = 0, 4


@pytest.fixture
def native_window():
    """1x1-Fenster weit ausserhalb des Bildschirms: sichtbar im Sinne von
    Windows, ohne Taskleisten-Eintrag und nie aktiv (stiehlt keinen Fokus)."""
    hwnd = _user32.CreateWindowExW(
        _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE, "STATIC", "musicautomate-single-instance-test",
        _WS_POPUP | _WS_VISIBLE, -32000, -32000, 1, 1, None, None, None, None)
    assert hwnd, "CreateWindowExW fehlgeschlagen"
    yield hwnd
    _user32.DestroyWindow(hwnd)


@win32_only
def test_marked_window_is_found_through_its_property(native_window):
    win = si._default_api()
    guard = si.InstanceGuard(_key(), win)
    other = si.InstanceGuard(_key(), win)
    try:
        assert guard.try_acquire() is True
        assert guard.find_window() == 0

        guard.mark_window(native_window)

        assert guard.find_window() == native_window
        assert other.find_window() == 0, "andere Schluessel sehen das Fenster nicht"

        _user32.ShowWindow(native_window, _SW_HIDE)
        assert guard.find_window() == 0, "ein verstecktes Fenster zaehlt nicht"
        _user32.ShowWindow(native_window, _SW_SHOWNOACTIVATE)
        assert guard.find_window() == native_window

        guard.unmark_window()
        assert guard.find_window() == 0
    finally:
        guard.release()


@win32_only
def test_window_is_only_marked_while_the_guard_is_held(native_window):
    win = si._default_api()
    guard = si.InstanceGuard(_key(), win)

    guard.mark_window(native_window)  # Sperre nicht gehalten

    assert guard.find_window() == 0


@win32_only
def test_release_removes_the_property_from_the_real_window(native_window):
    win = si._default_api()
    guard = si.InstanceGuard(_key(), win)
    assert guard.try_acquire() is True
    guard.mark_window(native_window)

    guard.release()

    assert win.find_window(guard.window_prop) == 0
    assert guard.held is False


@win32_only
def test_real_window_state_queries(native_window):
    win = si._default_api()

    assert win.is_window(native_window) is True
    assert win.is_visible(native_window) is True
    assert win.is_iconic(native_window) is False
    assert win.last_active_popup(native_window) == native_window
    assert isinstance(win.foreground_window(), int)
    assert win.is_window(0) is False


# ---------------------------------------------------------------------------
# _Win32 mit ausgetauschten DLL-Objekten: die Aufrufe, die im Test nie echt
# laufen duerfen (Vordergrund wechseln, MessageBox)
# ---------------------------------------------------------------------------

@pytest.fixture
def stubbed_win():
    """Frisches _Win32, dessen user32/kernel32 nur mitschreiben. Nie das
    gecachte si._default_api() umbauen — die Echt-Tests benutzen es weiter."""
    win = si._Win32()
    log: list[tuple] = []
    state = {"foreground": 500, "fg_thread": 77, "own_thread": 11, "attach_ok": True,
             "set_foreground": lambda hwnd: True}

    def attach(own, other, on):
        log.append(("attach", own, other, bool(on)))
        return state["attach_ok"]

    def set_foreground(hwnd):
        log.append(("set_foreground", hwnd))
        return state["set_foreground"](hwnd)

    win._u32 = types.SimpleNamespace(
        GetForegroundWindow=lambda: state["foreground"],
        GetWindowThreadProcessId=lambda hwnd, pid: state["fg_thread"],
        AttachThreadInput=attach,
        BringWindowToTop=lambda hwnd: log.append(("bring_to_top", hwnd)) or True,
        SetForegroundWindow=set_foreground,
        MessageBoxW=lambda owner, text, title, flags: log.append(("box", owner, text, title, flags)) or 1,
    )
    win._k32 = types.SimpleNamespace(GetCurrentThreadId=lambda: state["own_thread"])
    return win, log, state


@win32_only
def test_force_foreground_attaches_raises_the_window_and_detaches(stubbed_win):
    win, log, _state = stubbed_win

    win.force_foreground(42)

    assert log == [("attach", 11, 77, True), ("bring_to_top", 42),
                   ("set_foreground", 42), ("attach", 11, 77, False)]


@win32_only
def test_force_foreground_detaches_even_when_the_switch_fails(stubbed_win):
    """Bliebe die Eingabe am fremden Thread haengen, teilten sich beide
    Prozesse Tastatur- und Fokuszustand."""
    win, log, state = stubbed_win

    def boom(hwnd):
        raise OSError("simuliert")
    state["set_foreground"] = boom

    with pytest.raises(OSError):
        win.force_foreground(42)

    assert log[-1] == ("attach", 11, 77, False)


@win32_only
@pytest.mark.parametrize("change", [
    {"foreground": 0},      # kein Fenster im Vordergrund
    {"fg_thread": 0},       # Thread nicht ermittelbar
    {"fg_thread": 11},      # der eigene Thread
    {"attach_ok": False},   # Windows lehnt das Anhaengen ab
])
def test_force_foreground_does_nothing_without_a_foreign_input_thread(stubbed_win, change):
    win, log, state = stubbed_win
    state.update(change)

    win.force_foreground(42)

    assert [entry for entry in log if entry[0] != "attach"] == []
    assert ("attach", 11, state["fg_thread"], False) not in log, "nie loesen, was nicht angehaengt ist"


@win32_only
def test_message_box_is_ownerless_informational_and_topmost(stubbed_win):
    """TOPMOST: der Hinweis erscheint erst nach WAIT_FOR_WINDOW_S — ohne das
    Flag laege er hinter dem Fenster, in dem der Nutzer inzwischen arbeitet."""
    win, log, _state = stubbed_win

    win.message_box("MusicAutomate", "Hinweis")

    (_kind, owner, text, title, flags), = log
    assert (owner, text, title) == (None, "Hinweis", "MusicAutomate")
    assert flags & 0x40000, "MB_TOPMOST"
    assert flags & 0x10000, "MB_SETFOREGROUND"
    assert flags & 0xF0 == 0x40, "MB_ICONINFORMATION"
    assert flags & 0xF == 0, "nur ein OK-Knopf"


# ---------------------------------------------------------------------------
# Verdrahtung: app.main und die Entry-Points
# ---------------------------------------------------------------------------

@pytest.fixture
def launcher(monkeypatch):
    """app.main mit protokollierten Schritten statt echter Sperre/GUI."""
    log: list[str] = []
    state = {"first": True, "run": lambda: None}
    monkeypatch.setattr(app_mod, "configure_windows_process", lambda: log.append("configure"))
    monkeypatch.setattr(si, "acquire_or_activate",
                        lambda: (log.append("acquire"), state["first"])[1])
    monkeypatch.setattr(si, "release", lambda: log.append("release"))
    monkeypatch.setattr(app_mod, "run_app", lambda: (log.append("run_app"), state["run"]())[1])
    return log, state


def test_main_starts_the_app_under_the_guard(launcher):
    log, _state = launcher

    app_mod.main()

    assert log == ["configure", "acquire", "run_app", "release"]


def test_main_exits_quietly_when_already_running(launcher):
    log, state = launcher
    state["first"] = False

    with pytest.raises(SystemExit) as exit_info:
        app_mod.main()

    assert exit_info.value.code == 0
    assert log == ["configure", "acquire"], "weder GUI noch release() einer fremden Sperre"


def test_main_releases_the_guard_when_the_app_exits(launcher):
    """run_app endet immer per sys.exit(rc) — die Sperre muss trotzdem weg,
    bevor der Interpreter auf restliche Threads wartet."""
    log, state = launcher

    def exit_app():
        raise SystemExit(3)
    state["run"] = exit_app

    with pytest.raises(SystemExit) as exit_info:
        app_mod.main()

    assert exit_info.value.code == 3
    assert log[-1] == "release"


def test_main_releases_the_guard_when_the_app_crashes(launcher):
    log, state = launcher

    def crash():
        raise RuntimeError("simuliert")
    state["run"] = crash

    with pytest.raises(RuntimeError):
        app_mod.main()

    assert log[-1] == "release"


def test_guard_is_held_across_an_autoinstall_retry(launcher, monkeypatch):
    """run_with_autoinstall ruft run_app nach einem pip-Install erneut auf —
    die Sperre wird dabei nicht neu angefordert oder zwischendurch frei."""
    from musicautomate import bootstrap
    log, state = launcher
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise ImportError("No module named 'send2trash'", name="send2trash")
    state["run"] = flaky
    real_find_spec = bootstrap.importlib.util.find_spec
    monkeypatch.setattr(
        bootstrap.importlib.util, "find_spec",
        lambda name, *a, **kw: None if name == "send2trash" else real_find_spec(name, *a, **kw))
    monkeypatch.setattr(bootstrap, "_pip_install", lambda pip_name: True)

    app_mod.main()

    assert log == ["configure", "acquire", "run_app", "run_app", "release"]


def test_start_pyw_delegates_to_app_main(monkeypatch):
    calls = []
    monkeypatch.setattr(app_mod, "main", lambda: calls.append("main"))
    monkeypatch.setattr(sys, "path", list(sys.path))  # start.pyw ergaenzt sys.path

    runpy.run_path(str(PROJECT_ROOT / "start.pyw"), run_name="__main__")

    assert calls == ["main"]


def test_module_entry_point_delegates_to_app_main(monkeypatch):
    calls = []
    monkeypatch.setattr(app_mod, "main", lambda: calls.append("main"))

    runpy.run_path(str(PROJECT_ROOT / "musicautomate" / "main.py"), run_name="__main__")

    assert calls == ["main"]


def test_entry_points_do_nothing_on_import(monkeypatch):
    calls = []
    monkeypatch.setattr(app_mod, "main", lambda: calls.append("main"))
    monkeypatch.setattr(sys, "path", list(sys.path))

    runpy.run_path(str(PROJECT_ROOT / "start.pyw"), run_name="start")
    runpy.run_path(str(PROJECT_ROOT / "musicautomate" / "main.py"), run_name="musicautomate.main")

    assert calls == []


def test_run_app_marks_the_window_before_it_is_shown():
    """run_app selbst laesst sich nicht gefahrlos ausfuehren (echte
    QApplication + Event-Loop) — wie tests/test_startup_warmup.py am Quelltext
    festgemacht: die Kennzeichnung haengt im before_show-Hook, also nach
    prepare_for_show() und vor showMaximized()."""
    run_app = _run_app_ast()
    hook = next(node for node in ast.walk(run_app)
                if isinstance(node, ast.FunctionDef) and node.name == "before_show")

    marks = _calls(hook, "single_instance", "mark_main_window")
    assert len(marks) == 1, "genau ein (nicht auskommentierter) Aufruf im before_show-Hook"
    assert [ast.unparse(arg) for arg in marks[0].args] == ["hwnd"]


def test_run_app_reports_a_deferred_guard_warning_once_the_log_exists():
    """Die Warnung der Sperre entsteht vor run_app, also bevor AppLogger die
    Log-Datei anhaengt — run_app reicht sie direkt danach nach."""
    run_app = _run_app_ast()

    logger_calls = [node for node in ast.walk(run_app)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "AppLogger"]
    deferred = _calls(run_app, "single_instance", "log_deferred_warning")
    assert len(logger_calls) == 1 and len(deferred) == 1
    assert deferred[0].lineno > logger_calls[0].lineno


def _run_app_ast() -> ast.FunctionDef:
    import inspect
    import textwrap
    tree = ast.parse(textwrap.dedent(inspect.getsource(app_mod.run_app)))
    return tree.body[0]


def _calls(node, owner: str, attr: str) -> list:
    """Echte Aufrufe owner.attr(...) unterhalb von node — Kommentare und
    Strings zaehlen im Syntaxbaum nicht."""
    return [n for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == attr and isinstance(n.func.value, ast.Name)
            and n.func.value.id == owner]


def test_importing_the_launcher_needs_no_qt():
    """Der zweite Start soll in Millisekunden enden: bis zur Entscheidung darf
    weder PySide6 noch ein anderes Drittpaket geladen werden."""
    code = (
        "import sys\n"
        "import musicautomate.app, musicautomate.single_instance as si\n"
        "si.instance_key()\n"
        "heavy = [m for m in ('PySide6', 'spotipy', 'mutagen', 'keyring', 'requests') if m in sys.modules]\n"
        "print(heavy)\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=str(PROJECT_ROOT),
        capture_output=True, text=True, timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)

    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"
