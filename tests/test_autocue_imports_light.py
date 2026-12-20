"""Auto-Cue-Module bleiben leicht (11/2026).

In einem FRISCHEN Interpreter (Isolation wie tests/test_startup_warmup.py:
eigenes Temp-APPDATA, kein Bootstrap, kein Keyring, User-Site-Packages ueber
PYTHONPATH) darf der Import der Auto-Cue-Module kein Fremdpaket (ausser
PySide6/shiboken6) und kein schweres Paket der Standardbibliothek
nachziehen. Bruecke, Serato-Pruefung und Exportliste sind zudem Qt-frei —
sie laufen in Worker-Threads und werden von config._load (Bruecke) lazy
gebraucht. Das Zeilenmodell (core/autocue_rows) ist nicht Qt-frei: es
uebersetzt ueber core.i18n (PySide6.QtCore).

Der Import der Seite des Moduls Auto-Cue (gui/pages/autocue_page.py, zieht
autocue_rows + autocue_view) ist ueber
tests/test_startup_warmup.py::test_after_the_full_warmup_no_page_import_pulls_heavy_packages
mit abgedeckt; die Export-Seite zieht seit dem Modul nichts mehr von
Auto-Cue nach.

Lauf: python -m pytest tests/test_autocue_imports_light.py -q
"""

import json
import os
import site
import subprocess
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

AUTOCUE_MODULES = (
    "musicautomate.core.autocue_bridge",
    "musicautomate.core.autocue_setup",  # 04.12.2026: Einrichtung, Qt-frei
    "musicautomate.core.serato_watch",
    "musicautomate.core.export_history",
    "musicautomate.core.autocue_view",
    "musicautomate.core.autocue_rows",
    "musicautomate.core.serato_tags",
    "musicautomate.gui.widgets.autocue_service",
    "musicautomate.gui.widgets.autocue_waveforms",
)
QT_FREE = (
    "musicautomate.core.autocue_bridge",
    "musicautomate.core.autocue_setup",  # 04.12.2026: Einrichtung, Qt-frei
    "musicautomate.core.serato_watch",
    "musicautomate.core.export_history",
    "musicautomate.core.serato_tags",
)

_PRELUDE = textwrap.dedent("""
    import atexit, importlib, json, os, shutil, sys, tempfile
    _appdata = tempfile.mkdtemp(prefix="ma-tests-child-")
    atexit.register(shutil.rmtree, _appdata, True)
    os.environ["APPDATA"] = _appdata
    os.environ["MUSICAUTOMATE_NO_BOOTSTRAP"] = "1"
    os.environ["MUSICAUTOMATE_NO_AUTOCUE"] = "1"
    os.environ["MUSICAUTOMATE_ACTIVITY_DIR"] = "off"
    os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    os.environ["MUSICAUTOMATE_NO_VAULT"] = "1"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, {repo!r})

    HEAVY_STDLIB = ("asyncio", "concurrent.futures", "http.server", "socketserver",
                    "multiprocessing", "sqlite3", "unittest")

    def third_party(names):
        out = set()
        for name in names:
            mod = sys.modules.get(name)
            path = (getattr(mod, "__file__", None) or "").replace("\\\\", "/").lower()
            if "site-packages" in path and "/pyside6/" not in path and "/shiboken6/" not in path:
                out.add(name.split(".")[0])
        return sorted(out)

    def heavy(names):
        return third_party(names) + sorted(
            h for h in HEAVY_STDLIB if any(n == h or n.startswith(h + ".") for n in names))
""")


def _child_env() -> dict:
    env = dict(os.environ)
    paths = [site.getusersitepackages()]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_child(body: str) -> dict:
    script = _PRELUDE.format(repo=str(REPO)) + textwrap.dedent(body)
    proc = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=180, cwd=str(REPO), env=_child_env(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert proc.returncode == 0, f"Kindprozess fehlgeschlagen ({proc.returncode}):\n{proc.stderr[-3000:]}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_importing_the_autocue_modules_pulls_no_heavy_package():
    result = _run_child(f"""
        out = {{}}
        for name in {list(AUTOCUE_MODULES)!r}:
            before = set(sys.modules)
            importlib.import_module(name)
            out[name] = heavy(set(sys.modules) - before)
        print(json.dumps({{"heavy": out,
                          "preview_player": "musicautomate.gui.widgets.preview_player" in sys.modules,
                          "workers": "musicautomate.gui.widgets.workers" in sys.modules,
                          "rapidfuzz": "rapidfuzz" in sys.modules}}))
    """)
    assert {k: v for k, v in result["heavy"].items() if v} == {}
    # Der Dienst holt Vorhoer-Player (rapidfuzz ueber library_index) und Worker erst bei Bedarf.
    assert result["preview_player"] is False
    assert result["workers"] is False
    assert result["rapidfuzz"] is False


def test_each_module_alone_is_light_and_the_core_ones_are_qt_free():
    """Jedes Modul fuer sich in einem eigenen frischen Interpreter (parallel)."""
    from concurrent.futures import ThreadPoolExecutor

    def check(name):
        return name, _run_child(f"""
            before = set(sys.modules)
            importlib.import_module({name!r})
            new = set(sys.modules) - before
            print(json.dumps({{
                "heavy": heavy(new),
                "qt": sorted(n for n in new if n.split(".")[0] in ("PySide6", "shiboken6")),
                "gui": sorted(n for n in new if n.startswith("musicautomate.gui")),
            }}))
        """)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(pool.map(check, AUTOCUE_MODULES))
    problems = {}
    for name, info in results.items():
        if info["heavy"]:
            problems[name] = f"schwer: {info['heavy']}"
        if name in QT_FREE and (info["qt"] or info["gui"]):
            problems[name] = f"nicht Qt-frei: {info['qt'] + info['gui']}"
    assert problems == {}
