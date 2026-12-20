"""Taskleisten-Relaunch-Eigenschaften (27.09.2026).

Hintergrund: Beim "An Taskleiste anheften" aus dem laufenden Fenster erzeugt
Windows die angeheftete Verknuepfung aus dem Prozess-Image — bei uns also
pythonw.exe OHNE Argumente und mit Python-Icon ("Python.lnk"). Abhilfe sind die
Shell-Eigenschaften System.AppUserModel.Relaunch* am Top-Level-Fenster: daraus
baut Windows Befehl, Anzeigename und Icon der angehefteten Verknuepfung.
"""

import ctypes
import logging
import os
import sys

import pytest

from musicautomate import app as app_mod


def test_relaunch_command_prefers_pythonw(tmp_path):
    exe_dir = tmp_path / "py"
    exe_dir.mkdir()
    (exe_dir / "python.exe").write_bytes(b"")
    (exe_dir / "pythonw.exe").write_bytes(b"")
    root = tmp_path / "proj"
    root.mkdir()

    cmd = app_mod.relaunch_command(str(exe_dir / "python.exe"), str(root))

    assert cmd == f'"{exe_dir / "pythonw.exe"}" "{root / "start.pyw"}"'


def test_relaunch_command_keeps_exe_without_pythonw(tmp_path):
    exe_dir = tmp_path / "py"
    exe_dir.mkdir()
    (exe_dir / "python.exe").write_bytes(b"")
    root = tmp_path / "proj"
    root.mkdir()

    cmd = app_mod.relaunch_command(str(exe_dir / "python.exe"), str(root))

    assert cmd == f'"{exe_dir / "python.exe"}" "{root / "start.pyw"}"'


def test_relaunch_command_defaults_point_to_project_start_pyw():
    cmd = app_mod.relaunch_command()

    exe, script = [part for part in cmd.split('"') if part.strip()]
    assert os.path.basename(exe).lower() in ("python.exe", "pythonw.exe")
    assert os.path.basename(script) == "start.pyw"
    assert os.path.isfile(script), "start.pyw muss im Projektroot liegen"


def test_relaunch_icon_resource_points_to_app_icon():
    icon = app_mod.relaunch_icon_resource()

    path, index = icon.rsplit(",", 1)
    assert index == "0"
    assert os.path.basename(path) == "app_icon.ico"
    assert os.path.isfile(path)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-Shell-API")
def test_configure_window_relaunch_sets_shell_properties():
    pytest.importorskip("win32com.propsys")
    from win32com.propsys import propsys, pscon

    user32 = ctypes.windll.user32
    user32.CreateWindowExW.restype = ctypes.c_void_p
    user32.CreateWindowExW.argtypes = [
        ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]
    user32.DestroyWindow.argtypes = [ctypes.c_void_p]
    # Unsichtbares Top-Level-Fenster (kein WS_VISIBLE) — braucht kein Qt.
    hwnd = user32.CreateWindowExW(
        0, "STATIC", "musicautomate-relaunch-test", 0,
        0, 0, 10, 10, None, None, None, None,
    )
    assert hwnd, "CreateWindowExW fehlgeschlagen"
    try:
        ok = app_mod.configure_window_relaunch(
            hwnd,
            command='"C:\\py\\pythonw.exe" "C:\\proj\\start.pyw"',
            icon_resource="C:\\proj\\app_icon.ico,0",
            display_name="MusicAutomate Test",
        )
        assert ok is True

        store = propsys.SHGetPropertyStoreForWindow(hwnd)
        read = lambda key: store.GetValue(key).GetValue()  # noqa: E731
        assert read(pscon.PKEY_AppUserModel_ID) == app_mod.APP_USER_MODEL_ID
        assert read(pscon.PKEY_AppUserModel_RelaunchCommand) == (
            '"C:\\py\\pythonw.exe" "C:\\proj\\start.pyw"'
        )
        assert read(pscon.PKEY_AppUserModel_RelaunchIconResource) == (
            "C:\\proj\\app_icon.ico,0"
        )
        assert read(pscon.PKEY_AppUserModel_RelaunchDisplayNameResource) == (
            "MusicAutomate Test"
        )
    finally:
        user32.DestroyWindow(hwnd)


def test_configure_window_relaunch_rejects_null_hwnd_early():
    # Kein Handle -> False, ohne die Shell-API ueberhaupt anzufassen.
    assert app_mod.configure_window_relaunch(0) is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-Shell-API")
def test_configure_window_relaunch_is_best_effort_when_shell_api_fails(
        monkeypatch, caplog):
    # Der Shell-Aufruf scheitert (simuliert) -> Warnung + False, kein Raise.
    # Bewusst KEIN willkuerliches HWND: das koennte ein fremdes Fenster sein.
    class _FailingShellApi:
        restype = None
        argtypes = None

        def __call__(self, *args, **kwargs):
            raise OSError("simulierter Shell-Fehler")

    monkeypatch.setattr(ctypes.windll.shell32, "SHGetPropertyStoreForWindow",
                        _FailingShellApi())
    with caplog.at_level(logging.WARNING, logger="musicautomate.app"):
        assert app_mod.configure_window_relaunch(0x1234) is False
    assert "Relaunch" in caplog.text
