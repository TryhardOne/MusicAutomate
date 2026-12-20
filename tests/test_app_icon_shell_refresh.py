"""Neues Logo unter demselben Dateinamen: die Windows-Shell einmal auffrischen (06.12.2026).

Anlass (06.12.2026, nach dem neuen Logo): die Taskleiste zeigte unter
Windows noch das alte Symbol — im Fenstertitel stand schon das neue. Windows merkt sich Icons je Dateipfad (Icon-Cache der
Shell); app_icon.ico hat einen neuen Inhalt, aber denselben Pfad.

Abhilfe nach der Dokumentation von SHChangeNotify: SHCNE_UPDATEITEM fuer die
Datei und SHCNE_ASSOCCHANGED (die Shell verwirft ihren Icon-Cache). Das
passiert einmal je neuem Logo und Rechner — gemerkt wird ein Fingerabdruck des
Icon-Inhalts neben der config.json.

Dazu ein Fund unter Windows (06.12.2026): eine Desktop-Verknuepfung nimmt
ihr Icon aus einer eigenen Kopie %LOCALAPPDATA%\\Icons\\app_icon.ico. Solche
Kopien werden mit ersetzt — aber nur, wenn ihr Inhalt genau ein frueheres Logo
von MusicAutomate ist.

Kein Test ruft die echte Shell auf; auf Linux gibt es sie nicht, unter Windows
steht eine Attrappe an ihrer Stelle.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_app_icon_shell_refresh.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ctypes
import hashlib
import logging
import types
from unittest import mock

import pytest

from musicautomate import app as app_mod
from musicautomate.core import config as config_mod


@pytest.fixture
def windows(monkeypatch):
    # Nicht sys.platform verbiegen (das saehe jeder): nur die eine Frage der App.
    monkeypatch.setattr(app_mod, "_on_windows", lambda: True)


@pytest.fixture(autouse=True)
def no_real_icon_copies(tmp_path, monkeypatch):
    """Kein Test sieht den echten Ordner %LOCALAPPDATA%\\Icons."""
    monkeypatch.setattr(app_mod, "_shortcut_icon_dir", lambda: str(tmp_path / "kein-icons-ordner"))


@pytest.fixture
def icon(tmp_path):
    path = tmp_path / "app_icon.ico"
    path.write_bytes(b"altes logo")
    return path


# ---------------------------------------------------------------------------
# Fingerabdruck
# ---------------------------------------------------------------------------

def test_fingerprint_follows_the_content_not_the_name(tmp_path, icon):
    first = app_mod.icon_fingerprint(str(icon))
    assert len(first) == 16 and first == app_mod.icon_fingerprint(str(icon))
    twin = tmp_path / "anders.ico"
    twin.write_bytes(b"altes logo")
    assert app_mod.icon_fingerprint(str(twin)) == first
    icon.write_bytes(b"neues logo")
    assert app_mod.icon_fingerprint(str(icon)) != first


def test_fingerprint_of_a_missing_file_is_empty(tmp_path):
    assert app_mod.icon_fingerprint(str(tmp_path / "fehlt.ico")) == ""


def test_fingerprint_defaults_to_the_app_icon():
    assert app_mod.icon_fingerprint() == app_mod.icon_fingerprint(app_mod._ICON_PATH) != ""


# ---------------------------------------------------------------------------
# Einmal je neuem Logo
# ---------------------------------------------------------------------------

def test_first_start_refreshes_once_and_remembers(windows, icon, tmp_path):
    marker = tmp_path / "appdata" / "app_icon_seen.txt"
    calls = []
    notify = lambda *paths: calls.append(paths) or True  # noqa: E731
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify) is True
    assert calls == [(str(icon),)]
    assert marker.read_text(encoding="utf-8") == app_mod.icon_fingerprint(str(icon))
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify) is False
    assert calls == [(str(icon),)], "beim naechsten Start nicht noch einmal"


def test_a_new_logo_refreshes_again(windows, icon, tmp_path):
    marker = tmp_path / "app_icon_seen.txt"
    calls = []
    notify = lambda *paths: calls.append(paths) or True  # noqa: E731
    app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify)
    icon.write_bytes(b"neues logo")
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify) is True
    assert len(calls) == 2
    assert marker.read_text(encoding="utf-8") == app_mod.icon_fingerprint(str(icon))
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify) is False


def test_a_failed_refresh_is_tried_again_next_start(windows, icon, tmp_path):
    marker = tmp_path / "app_icon_seen.txt"
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), lambda *paths: False) is False
    assert not marker.exists()
    calls = []
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), lambda *paths: calls.append(paths) or True) is True
    assert calls == [(str(icon),)]


def test_missing_icon_does_nothing(windows, tmp_path):
    marker = tmp_path / "app_icon_seen.txt"
    notify = mock.Mock(return_value=True)
    assert app_mod.refresh_shell_icon_if_changed(str(tmp_path / "fehlt.ico"), str(marker), notify) is False
    notify.assert_not_called()
    assert not marker.exists()


def test_unwritable_marker_does_not_raise(windows, icon, tmp_path):
    blocker = tmp_path / "datei"
    blocker.write_text("x", encoding="utf-8")
    marker = blocker / "app_icon_seen.txt"          # Ordner laesst sich nicht anlegen
    notify = mock.Mock(return_value=True)
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify) is True
    notify.assert_called_once_with(str(icon))


def test_garbage_in_the_marker_counts_as_changed(windows, icon, tmp_path):
    marker = tmp_path / "app_icon_seen.txt"
    marker.write_bytes(b"\xff\xfe kaputt")
    notify = mock.Mock(return_value=True)
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify) is True
    assert marker.read_text(encoding="utf-8") == app_mod.icon_fingerprint(str(icon))


def test_default_marker_lies_next_to_the_config(windows, icon, tmp_path, monkeypatch):
    monkeypatch.setattr(config_mod, "APP_DATA_DIR", tmp_path / "MusicAutomate")
    assert app_mod.refresh_shell_icon_if_changed(str(icon), None, lambda *paths: True) is True
    assert (tmp_path / "MusicAutomate" / app_mod.ICON_SEEN_NAME).read_text(encoding="utf-8") \
        == app_mod.icon_fingerprint(str(icon))


def test_other_systems_are_left_alone(icon, tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "_on_windows", lambda: False)
    marker = tmp_path / "app_icon_seen.txt"
    notify = mock.Mock(return_value=True)
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker), notify) is False
    notify.assert_not_called()
    assert not marker.exists()
    assert app_mod.notify_shell_icon_changed(str(icon)) is False


# ---------------------------------------------------------------------------
# Alte Kopien des Logos fuer Verknuepfungen
# ---------------------------------------------------------------------------

NAMES = ("app_icon.ico", "app_icon.png", "app_icon_512.png")


def _sum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def copies(tmp_path, monkeypatch):
    """Ordner mit Kopien eines 'frueheren Logos' und ein Quellordner mit dem neuen."""
    old = {name: b"altes " + name.encode() for name in NAMES}
    new = {name: b"neues " + name.encode() for name in NAMES}
    monkeypatch.setattr(app_mod, "_OLD_ICON_SHA256", {name: frozenset({_sum(data)}) for name, data in old.items()})
    folder, source = tmp_path / "Icons", tmp_path / "resources"
    folder.mkdir()
    source.mkdir()
    for name in NAMES:
        (folder / name).write_bytes(old[name])
        (source / name).write_bytes(new[name])
    return types.SimpleNamespace(folder=folder, source=source, old=old, new=new)


def test_old_logo_copies_are_replaced(copies):
    replaced = app_mod.update_stale_icon_copies(str(copies.folder), str(copies.source))
    assert sorted(replaced) == sorted(str(copies.folder / name) for name in NAMES)
    for name in NAMES:
        assert (copies.folder / name).read_bytes() == copies.new[name]
    assert sorted(p.name for p in copies.folder.iterdir()) == sorted(NAMES), "keine Reste, nichts Neues angelegt"
    assert app_mod.update_stale_icon_copies(str(copies.folder), str(copies.source)) == [], "zweiter Lauf: nichts mehr zu tun"


def test_files_with_other_content_are_never_touched(copies):
    foreign = b"das Icon eines anderen Programms"
    (copies.folder / "app_icon.ico").write_bytes(foreign)
    (copies.folder / "fremd.ico").write_bytes(copies.old["app_icon.ico"])     # altes Logo, aber anderer Name
    replaced = app_mod.update_stale_icon_copies(str(copies.folder), str(copies.source))
    assert sorted(replaced) == sorted(str(copies.folder / name) for name in NAMES[1:])
    assert (copies.folder / "app_icon.ico").read_bytes() == foreign
    assert (copies.folder / "fremd.ico").read_bytes() == copies.old["app_icon.ico"]


def test_only_existing_copies_are_replaced(copies):
    (copies.folder / "app_icon.png").unlink()
    (copies.folder / "app_icon_512.png").unlink()
    assert app_mod.update_stale_icon_copies(str(copies.folder), str(copies.source)) == [str(copies.folder / "app_icon.ico")]
    assert sorted(p.name for p in copies.folder.iterdir()) == ["app_icon.ico"]


def test_missing_folder_or_source_changes_nothing(copies, tmp_path):
    assert app_mod.update_stale_icon_copies(str(tmp_path / "fehlt"), str(copies.source)) == []
    assert app_mod.update_stale_icon_copies("", str(copies.source)) == []
    assert not (tmp_path / "fehlt").exists()
    (copies.source / "app_icon.ico").unlink()
    replaced = app_mod.update_stale_icon_copies(str(copies.folder), str(copies.source))
    assert str(copies.folder / "app_icon.ico") not in replaced
    assert (copies.folder / "app_icon.ico").read_bytes() == copies.old["app_icon.ico"], "ohne Quelle bleibt die alte Kopie"


def test_a_copy_that_cannot_be_replaced_stays_and_leaves_no_leftovers(copies, monkeypatch):
    real_replace = os.replace

    def locked(src, dst):
        if os.path.basename(dst) == "app_icon.ico":
            raise PermissionError("gesperrt")
        return real_replace(src, dst)

    monkeypatch.setattr(app_mod.os, "replace", locked)
    replaced = app_mod.update_stale_icon_copies(str(copies.folder), str(copies.source))
    assert sorted(replaced) == sorted(str(copies.folder / name) for name in NAMES[1:])
    assert (copies.folder / "app_icon.ico").read_bytes() == copies.old["app_icon.ico"]
    assert sorted(p.name for p in copies.folder.iterdir()) == sorted(NAMES), "keine .neu-Datei bleibt liegen"


def test_default_folder_is_localappdata_icons(monkeypatch):
    monkeypatch.undo()        # die Schutz-Attrappe dieser Datei weg: hier geht es um die echte Funktion (nur Pfad, kein Zugriff)
    monkeypatch.setenv("LOCALAPPDATA", os.path.join("X:", "Local"))
    assert app_mod._shortcut_icon_dir() == os.path.join("X:", "Local", "Icons")
    monkeypatch.delenv("LOCALAPPDATA")
    assert app_mod._shortcut_icon_dir() == ""


def test_known_old_logos_are_listed_and_the_current_one_is_not():
    table = app_mod._OLD_ICON_SHA256
    assert sorted(table) == sorted(NAMES)
    assert "9ba19e7cbd93c1184b1b24c0629375ecd59ab1c57de4be0b933f225399405893" in table["app_icon.ico"]
    assert "dbba29c82bb35d311889d16efaa50d592535c704f4761bb38121893aa0ee19e4" in table["app_icon.ico"]
    assert "f56ae102345a5a64bd0e102ef509480ae4dde9027aefd4ae0b4f7235f1ddecb2" in table["app_icon.png"]
    assert "bdaa27c807560a683a27d204ce62bfb1793b692028dd193e13edd76e0d611af2" in table["app_icon_512.png"]
    resources = os.path.dirname(app_mod._ICON_PATH)
    for name in NAMES:
        with open(os.path.join(resources, name), "rb") as f:
            assert _sum(f.read()) not in table[name], f"{name}: das aktuelle Logo steht in der Liste der alten"


def test_refresh_replaces_copies_and_reports_them_to_the_shell(windows, copies, tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod, "_shortcut_icon_dir", lambda: str(copies.folder))
    monkeypatch.setattr(app_mod, "_ICON_PATH", str(copies.source / "app_icon.ico"))
    marker = tmp_path / "app_icon_seen.txt"
    calls = []
    assert app_mod.refresh_shell_icon_if_changed(None, str(marker), lambda *paths: calls.append(paths) or True) is True
    assert len(calls) == 1
    assert calls[0][0] == str(copies.source / "app_icon.ico")
    assert sorted(calls[0][1:]) == sorted(str(copies.folder / name) for name in NAMES)
    assert (copies.folder / "app_icon.ico").read_bytes() == copies.new["app_icon.ico"]
    # Unveraendertes Logo beim naechsten Start: weder Shell noch Kopien.
    (copies.folder / "app_icon.ico").write_bytes(copies.old["app_icon.ico"])
    assert app_mod.refresh_shell_icon_if_changed(None, str(marker), lambda *paths: calls.append(paths) or True) is False
    assert len(calls) == 1
    assert (copies.folder / "app_icon.ico").read_bytes() == copies.old["app_icon.ico"]


# ---------------------------------------------------------------------------
# Der Aufruf an die Shell (Attrappe statt shell32)
# ---------------------------------------------------------------------------

class _FakeNotify:
    restype = "ungesetzt"
    argtypes = "ungesetzt"

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, *args):
        if self.error:
            raise self.error
        self.calls.append(args)


def _fake_shell(monkeypatch, fake):
    windll = types.SimpleNamespace(shell32=types.SimpleNamespace(SHChangeNotify=fake))
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)


def test_notify_sends_update_item_then_assoc_changed(windows, icon, monkeypatch):
    fake = _FakeNotify()
    _fake_shell(monkeypatch, fake)
    assert app_mod.notify_shell_icon_changed(str(icon)) is True
    assert fake.restype is None
    assert fake.argtypes == [ctypes.c_long, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    (event1, flags1, item1, rest1), (event2, flags2, item2, rest2) = fake.calls
    # SHCNE_UPDATEITEM mit SHCNF_PATHW: der Pfad als breite Zeichenkette.
    assert (event1, flags1, rest1) == (0x00002000, 0x0005, None)
    assert isinstance(item1, ctypes.c_wchar_p) and item1.value == str(icon)
    # SHCNE_ASSOCCHANGED: SHCNF_IDLIST (0) ist Pflicht, beide Items leer; FLUSHNOWAIT wartet nicht.
    assert (event2, flags2, item2, rest2) == (0x08000000, 0x3000, None, None)
    # Was als Zeiger uebergeben wird, nimmt c_void_p auch wirklich an.
    for value in (item1, None):
        ctypes.c_void_p.from_param(value)
    for value, kind in ((event1, ctypes.c_long), (event2, ctypes.c_long), (flags1, ctypes.c_uint), (flags2, ctypes.c_uint)):
        assert kind(value).value == value


def test_notify_reports_every_path_then_assoc_changed_once(windows, icon, tmp_path, monkeypatch):
    fake = _FakeNotify()
    _fake_shell(monkeypatch, fake)
    other = str(tmp_path / "Icons" / "app_icon.ico")
    assert app_mod.notify_shell_icon_changed(str(icon), other) is True
    assert [(call[0], call[1]) for call in fake.calls] == [(0x00002000, 0x0005), (0x00002000, 0x0005), (0x08000000, 0x3000)]
    assert [call[2].value for call in fake.calls[:2]] == [str(icon), other]


def test_notify_is_best_effort_when_the_shell_call_fails(windows, icon, monkeypatch, caplog):
    _fake_shell(monkeypatch, _FakeNotify(error=OSError("simulierter Shell-Fehler")))
    with caplog.at_level(logging.WARNING, logger="musicautomate.app"):
        assert app_mod.notify_shell_icon_changed(str(icon)) is False
    assert "Icon" in caplog.text


def test_refresh_uses_the_real_notifier_by_default(windows, icon, tmp_path, monkeypatch):
    fake = _FakeNotify()
    _fake_shell(monkeypatch, fake)
    marker = tmp_path / "app_icon_seen.txt"
    assert app_mod.refresh_shell_icon_if_changed(str(icon), str(marker)) is True
    assert len(fake.calls) == 2 and marker.exists()


# ---------------------------------------------------------------------------
# Hauptfenster: nach dem ersten Anzeigen, nie mit Absturz
# ---------------------------------------------------------------------------

from tests.test_beatport_wiring import _WindowBase  # noqa: E402

from PySide6.QtTest import QTest  # noqa: E402


class WindowWiringTests(_WindowBase):
    """tests/conftest.py setzt MUSICAUTOMATE_NO_SHELL_REFRESH=1: kein Testfenster
    fasst die echte Shell an. Hier wird die Naht selbst geprueft."""

    def test_test_runs_are_guarded(self):
        self.assertNotEqual(os.environ.get("MUSICAUTOMATE_NO_SHELL_REFRESH", ""), "")
        w = self._window()
        with mock.patch.object(app_mod, "refresh_shell_icon_if_changed") as refresh:
            w._refresh_shell_icon()
        refresh.assert_not_called()

    def test_refresh_runs_once_after_the_first_show(self):
        from musicautomate.gui.main_window import MainWindow
        with mock.patch.dict(os.environ, {"MUSICAUTOMATE_NO_SHELL_REFRESH": ""}), \
                mock.patch.object(MainWindow, "SHELL_ICON_REFRESH_MS", 20), \
                mock.patch.object(app_mod, "refresh_shell_icon_if_changed", return_value=False) as refresh:
            w = self._window()
            QTest.qWait(120)
            refresh.assert_called_once_with(w._icon_path)
            w.hide()
            w.show()
            QTest.qWait(120)
            refresh.assert_called_once()

    def test_refresh_never_breaks_the_window(self):
        w = self._window()
        with mock.patch.dict(os.environ, {"MUSICAUTOMATE_NO_SHELL_REFRESH": ""}), \
                mock.patch.object(app_mod, "refresh_shell_icon_if_changed", side_effect=RuntimeError("kaputt")) as refresh:
            w._refresh_shell_icon()     # darf nicht werfen
        refresh.assert_called_once_with(w._icon_path)
