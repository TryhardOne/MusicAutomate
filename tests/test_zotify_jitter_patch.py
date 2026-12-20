"""Tests fuer den Bulk-Wait-Jitter-Patch (V2) in zotify_config.

Der Patch schreibt in zotify/utils.py einen Zufallsaufschlag auf
BULK_WAIT_TIME mit Mindestabstand zur vorherigen Pause. Getestet wird gegen
eine Fake-utils.py mit derselben Anker-Zeile wie das echte zotify — die
gepatchte Funktion gibt die Wartezeit zurueck statt zu schlafen, damit wir
die Verteilung direkt samplen koennen.
"""

import random

from musicautomate.core import zotify_config as zc


FAKE_UTILS = """def wait_between_downloads():
    waittime = Zotify.CONFIG.get_bulk_wait_time()
    if not waittime or waittime <= 0:
        return
    return waittime
"""

# Nachbau einer bereits mit V1 gepatchten Datei (alter 3-Zeilen-Block).
FAKE_UTILS_V1 = """def wait_between_downloads():
    waittime = Zotify.CONFIG.get_bulk_wait_time()
    if waittime and waittime > 0:  # _MA_PATCH_JITTER
        import random as _ma_random  # _MA_PATCH_JITTER
        waittime += _ma_random.uniform(6, 17)  # _MA_PATCH_JITTER
    if not waittime or waittime <= 0:
        return
    return waittime
"""

BASE = 55


class _Cfg:
    @staticmethod
    def get_bulk_wait_time():
        return BASE


class _Zotify:
    CONFIG = _Cfg()


def _load_wait_fn(path):
    ns = {"Zotify": _Zotify}
    exec(path.read_text(encoding="utf-8"), ns)
    return ns["wait_between_downloads"]


def _sample(fn, n=60):
    return [fn() for _ in range(n)]


def test_patch_applies_and_respects_range_and_min_delta(tmp_path):
    p = tmp_path / "utils.py"
    p.write_text(FAKE_UTILS, encoding="utf-8")

    assert zc._patch_one_utils_file(p) is True
    src = p.read_text(encoding="utf-8")
    assert zc._ZOTIFY_JITTER_MARKER in src

    fn = _load_wait_fn(p)
    random.seed(1234)  # Patch nutzt das globale random-Modul -> deterministisch
    waits = _sample(fn)

    lo = BASE + zc._ZOTIFY_JITTER_MIN
    hi = BASE + zc._ZOTIFY_JITTER_MAX
    assert all(lo <= w <= hi for w in waits), f"Wert ausserhalb [{lo},{hi}]: {waits}"
    # Auf 1 Nachkommastelle gerundet (lesbare PAUSED-Zeile im Log).
    assert all(w == round(w, 1) for w in waits)
    # Kern der V2-Aenderung: aufeinanderfolgende Pausen unterscheiden sich spuerbar.
    deltas = [abs(a - b) for a, b in zip(waits, waits[1:])]
    assert all(d >= zc._ZOTIFY_JITTER_MIN_DELTA for d in deltas), f"zu aehnliche Folgewerte: {deltas}"


def test_patch_migrates_v1_block(tmp_path):
    p = tmp_path / "utils.py"
    p.write_text(FAKE_UTILS_V1, encoding="utf-8")

    assert zc._patch_one_utils_file(p) is True
    src = p.read_text(encoding="utf-8")
    # Keine reine V1-Zeile mehr (V1-Marker nur noch als Substring von V2 erlaubt).
    v1_only = [
        line for line in src.splitlines()
        if zc._ZOTIFY_JITTER_MARKER_OLD in line and zc._ZOTIFY_JITTER_MARKER not in line
    ]
    assert v1_only == [], f"V1-Reste nicht entfernt: {v1_only}"
    assert zc._ZOTIFY_JITTER_MARKER in src

    # Gepatchte Datei bleibt lauffaehig und liefert Werte im neuen Bereich.
    fn = _load_wait_fn(p)
    random.seed(99)
    waits = _sample(fn, n=20)
    assert all(BASE + zc._ZOTIFY_JITTER_MIN <= w <= BASE + zc._ZOTIFY_JITTER_MAX for w in waits)


def test_patch_is_idempotent(tmp_path):
    p = tmp_path / "utils.py"
    p.write_text(FAKE_UTILS, encoding="utf-8")

    assert zc._patch_one_utils_file(p) is True
    once = p.read_text(encoding="utf-8")
    assert zc._patch_one_utils_file(p) is False
    assert p.read_text(encoding="utf-8") == once


def test_patch_noop_without_anchor(tmp_path):
    p = tmp_path / "utils.py"
    p.write_text("def wait_between_downloads():\n    return 0\n", encoding="utf-8")

    assert zc._patch_one_utils_file(p) is False
    assert zc._ZOTIFY_JITTER_MARKER not in p.read_text(encoding="utf-8")


def test_zero_wait_stays_zero(tmp_path):
    p = tmp_path / "utils.py"
    p.write_text(FAKE_UTILS, encoding="utf-8")
    zc._patch_one_utils_file(p)

    fn = _load_wait_fn(p)
    global BASE
    old = BASE
    try:
        BASE = 0  # BULK_WAIT_TIME=0 ("keine Pause") darf keinen Jitter bekommen
        assert fn() is None
    finally:
        BASE = old
