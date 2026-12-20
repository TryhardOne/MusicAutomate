"""zotify und die eigene Client-ID: MusicAutomate gibt zotify nie eine mit (05.12.2026).

Verlauf am 05.12.2026:
 1. Befund aus einem Lauf unter Windows — die Einstellung versprach ein eigenes
    Rate-Limit, das es mit dem installierten zotify nicht gibt, und die Vorgabe
    "dieselbe Client-ID wie fuer Spotify" konnte den ersten zotify-Login kaputt
    machen. Version 1.15: Vorgabe aus, Erstlogin ohne eigene ID, ehrliche Texte.
 2. Die zwei Einstellungen sind ganz entfernt worden, weil sie mit dem
    installierten zotify keine Wirkung haben. Seitdem gibt es sie nicht mehr,
    und zotify bekommt in keinem Aufruf ein --client-id.

Belegt an der Quelle von Googolplexed0/zotify 0.17.3, Commit 211647d (die
Version, die core/tool_installer.py installiert):
 - config.py:638 FORCE_LIBRE_METADATA = True, :566-567 permit_client_api()
   damit immer False — eine eigene Client-ID wird fuer Playlist- und
   Track-Daten nie benutzt.
 - config.py:715-727: ein Login mit --client-id speichert OAuth-Zugangsdaten
   dieser App (mit "client_id") und baut damit die Sitzung. Der Entwickler von
   zotify am 22.08.2026 (Issue 233): Spotify nimmt das nur noch fuer eine
   einzige, die eingebaute Client-ID an.
 - config.py:680-691: zotify nimmt fuer die Sitzung die Client-ID aus den
   gespeicherten Zugangsdaten oder gar keine — ein mitgegebenes --client-id
   aendert im normalen Lauf nichts. Es wegzulassen aendert darum auch nichts.

Kein Test startet zotify oder oeffnet einen Browser.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_zotify_client_id_login.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
from pathlib import Path
from unittest import mock

import pytest

from musicautomate.core import config as config_mod
from musicautomate.core import downloader as dl_mod
from musicautomate.core import i18n
from musicautomate.core import zotify_config
from musicautomate.core.downloader import Downloader
from musicautomate.core.settings_search import KEY_SYNONYMS

from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit

from tests.test_downloader_pause_countdown import _bare_downloader, _run_zotify

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAME = "zotify_client_id_same_as_spotify"
OWN = "zotify_client_id"
REMOVED = (SAME, OWN)
HEX_A = "0123456789abcdef0123456789abcdef"
HEX_B = "fedcba9876543210fedcba9876543210"

# Was in einer config.json aus Version 1.15 und aelter stehen kann.
OLD_SETTINGS = [
    {SAME: True, OWN: ""},        # Vorgabe bis 1.14 + eingetragene Spotify-Client-ID: die Falle
    {SAME: True, OWN: HEX_B},
    {SAME: False, OWN: HEX_B},    # abweichende ID eingetragen
    {SAME: False, OWN: ""},
]


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(config_mod, "CONFIG_FILE", path)
    monkeypatch.setattr(config_mod.Config, "_instance", None)
    monkeypatch.setattr(config_mod.Config, "_data", {})
    monkeypatch.setenv("COMPUTERNAME", "STUDIOLAPTOP")
    return path


@pytest.fixture
def german(monkeypatch):
    monkeypatch.setattr(i18n, "_current_language", "de")


def _downloader(logged, spotify_id=HEX_A):
    d = object.__new__(Downloader)
    d._log = lambda msg, track="": logged.append(msg)
    d._client_id = spotify_id
    d._proc = None
    return d


# ---------------------------------------------------------------------------
# Die zwei Einstellungen gibt es nicht mehr
# ---------------------------------------------------------------------------

def test_the_two_settings_no_longer_exist():
    for key in REMOVED:
        assert key not in config_mod.DEFAULTS, key
        assert key not in config_mod.CREDENTIAL_FORMATS, key
        assert key not in KEY_SYNONYMS, key
    assert not hasattr(Downloader, "_client_id_args")


def test_a_fresh_config_does_not_contain_them(cfg_file):
    cfg = config_mod.Config()
    stored = json.loads(cfg_file.read_text(encoding="utf-8"))
    for key in REMOVED:
        assert key not in stored, key
        assert cfg.get(key) is None, key


@pytest.mark.parametrize("old", OLD_SETTINGS)
def test_stored_values_of_the_removed_settings_leave_the_config(cfg_file, old):
    """Eine config.json aus 1.15 und aelter: die zwei Keys verschwinden beim
    Laden, alles andere bleibt, wie es war."""
    kept = {"spotify_client_id": HEX_A, "zotify_bulk_wait_time": 40, "export_copy_to_dump": True}
    cfg_file.write_text(json.dumps({**old, **kept}), encoding="utf-8")
    cfg = config_mod.Config()
    stored = json.loads(cfg_file.read_text(encoding="utf-8"))
    for key in REMOVED:
        assert key not in stored, key
        assert cfg.get(key) is None, key
    for key, value in kept.items():
        assert stored[key] == value and cfg.get(key) == value, key


# ---------------------------------------------------------------------------
# zotify bekommt in keinem Aufruf eine Client-ID
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("settings", OLD_SETTINGS)
def test_first_login_never_passes_a_client_id(settings, german):
    logged, calls = [], []

    def fake_popen(argv, **kwargs):
        calls.append(list(argv))
        raise OSError("kein zotify im Test")

    d = _downloader(logged)
    with mock.patch.object(dl_mod, "Config", return_value=settings), \
            mock.patch.object(dl_mod, "resolve_executable_path", return_value=None), \
            mock.patch("musicautomate.core.zotify_config.write_zotify_config"), \
            mock.patch.object(dl_mod.subprocess, "Popen", side_effect=fake_popen):
        d._interactive_first_login()
    assert calls == [["zotify", "--no-splash"]]
    assert not [m for m in logged if HEX_A in m or HEX_B in m]


@pytest.mark.parametrize("settings", OLD_SETTINGS)
def test_normal_run_never_passes_a_client_id(settings, german):
    """Auch nicht, wenn eine alte Config die Werte noch liefert."""
    logged, calls = [], []
    d = _bare_downloader(logged)
    d._client_id = HEX_A
    with mock.patch.object(dl_mod, "Config", return_value=settings):
        _run_zotify(d, ["irgendeine Zeile von zotify\n"], popen_calls=calls)
    assert calls, "zotify wurde gar nicht gestartet"
    for argv in calls:
        assert argv == ["zotify", d._playlist_url]


def test_no_zotify_call_in_the_code_carries_a_client_id():
    for path in sorted((PROJECT_ROOT / "musicautomate").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert '"--client-id"' not in text and "'--client-id'" not in text, path.name
        if path.name != "config.py":   # dort nur noch in der Liste der entfallenen Keys
            assert "zotify_client_id" not in text, path.name


# ---------------------------------------------------------------------------
# Hinweis bei Zugangsdaten aus einem Login mit eigener Client-ID
# ---------------------------------------------------------------------------

OWN_CREDS = {"type": "AUTHENTICATION_SPOTIFY_TOKEN", "client_id": HEX_A, "refresh_token": "x"}
BUILT_IN_CREDS = {"username": "u", "credentials": "c", "type": "AUTHENTICATION_STORED_SPOTIFY_CREDENTIALS"}


@pytest.mark.parametrize("content, expected", [
    (json.dumps(OWN_CREDS), True),
    (json.dumps(BUILT_IN_CREDS), False),
    (json.dumps({"client_id": ""}), False),
    ("[]", False),
    ("kein json", False),
    ("", False),
])
def test_credentials_from_own_client_id(tmp_path, content, expected):
    path = tmp_path / "credentials.json"
    path.write_text(content, encoding="utf-8")
    assert zotify_config.credentials_from_own_client_id(path) is expected


def test_missing_credentials_file_is_not_own_client(tmp_path):
    assert zotify_config.credentials_from_own_client_id(tmp_path / "fehlt.json") is False


def test_ensure_logged_in_explains_credentials_of_an_own_client_once(tmp_path, german):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps(OWN_CREDS), encoding="utf-8")
    logged = []
    d = _downloader(logged)
    d._interactive_first_login = lambda cancel_check=None: pytest.fail("kein Login, die Datei gibt es")
    with mock.patch("musicautomate.core.zotify_config.zotify_credentials_path", return_value=path):
        assert d.ensure_logged_in() is True
        assert d.ensure_logged_in() is True
    hints = [m for m in logged if "eigener Client-ID" in m]
    assert len(hints) == 1, logged
    assert str(path) in hints[0] and "löschen" in hints[0]
    assert HEX_A not in hints[0]
    assert path.exists(), "die Datei wird nie von selbst geloescht"


def test_ensure_logged_in_is_silent_for_built_in_credentials(tmp_path, german):
    path = tmp_path / "credentials.json"
    path.write_text(json.dumps(BUILT_IN_CREDS), encoding="utf-8")
    logged = []
    d = _downloader(logged)
    with mock.patch("musicautomate.core.zotify_config.zotify_credentials_path", return_value=path):
        assert d.ensure_logged_in() is True
    assert logged == []


# ---------------------------------------------------------------------------
# Meldung, wenn zotify wegen eines Limits nichts laedt
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lines", [
    ["Error 429 rate limit exceeded\n"],
    ["###   ERROR:  FAILED TO FETCH AUDIO KEY\n", "MAY BE CAUSED BY RATE LIMITS - CONSIDER INCREASING `BULK_WAIT_TIME`\n"],
])
def test_give_up_message_does_not_blame_a_shared_client(lines, german):
    logged = []
    d = _bare_downloader(logged)
    _run_zotify(d, lines, returncode=1, patch_sleep=True)
    text = "\n".join(logged)
    assert "geteilte" not in text and "nicht deine Nutzung" not in text
    # Seit es die Einstellungen nicht mehr gibt, redet die Meldung auch nicht mehr von einer eigenen Client-ID.
    assert "Client-ID" not in text
    final = [m for m in logged if "später" in m]
    assert final == ["Spotify-Rate-Limit — zotify hat nichts geladen (HTTP 429, oder der Audio-Schlüssel wurde verweigert). "
                     "Bitte später (Minuten bis Stunde) erneut versuchen."]
    assert i18n._EN[final[0]] == ("Spotify rate limit — zotify downloaded nothing (HTTP 429, or the audio key was refused). "
                                  "Please try again later (minutes to an hour).")


# ---------------------------------------------------------------------------
# Einstellungen, Suche, Anleitung
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def make_page(qapp, cfg_file, monkeypatch):
    pages = []

    def build(language="de"):
        monkeypatch.setattr(i18n, "_current_language", language)
        from musicautomate.gui.pages.settings_page import SettingsPage
        page = SettingsPage()
        pages.append(page)
        return page

    yield build
    for page in pages:
        page._search.close_popup()
        page.deleteLater()
    qapp.processEvents()


REMOVED_TEXTS = (
    "Für zotify dieselbe Client-ID wie für Spotify nutzen",
    "Abweichende zotify Client-ID:",
    "leer lassen — mit zotify 0.17.x ohne Wirkung",
)


def _page_texts(page):
    texts = []
    for widget in page.findChildren(QLabel) + page.findChildren(QCheckBox):
        texts += [widget.text(), widget.toolTip()]
    for widget in page.findChildren(QLineEdit):
        texts += [widget.placeholderText(), widget.toolTip()]
    return [text for text in texts if text]


@pytest.mark.parametrize("language", ["de", "en"])
def test_settings_page_has_no_zotify_client_id_any_more(make_page, language):
    page = make_page(language)
    for key in REMOVED:
        assert key not in page._inputs, key
    assert "zotify_bulk_wait_time" in page._inputs, "die Gruppe Spotify Downloader bleibt"
    assert "spotify_client_id" in page._inputs, "die Client-ID der Spotify API bleibt"
    for text in _page_texts(page):
        low = text.lower()
        assert not ("zotify" in low and "client" in low), text


def test_removed_texts_are_gone_from_the_translation_table():
    for text in REMOVED_TEXTS:
        assert text not in i18n._EN, text
    assert not [key for key in i18n._EN if "0.17.x" in key]


def test_search_no_longer_offers_a_zotify_client_id(make_page):
    page = make_page()
    page.show()
    QApplication.processEvents()
    for query in ("zotify client", "client id", "keymaster"):
        page._search.set_text(query)
        keys = [hit.key for hit in page._search.hits()]
        assert not set(REMOVED) & set(keys), (query, keys)
    page._search.set_text("client id")
    assert "spotify_client_id" in [hit.key for hit in page._search.hits()]
    assert "429" in KEY_SYNONYMS["zotify_bulk_wait_time"].split()


def test_pause_tooltip_names_the_real_random_range(make_page):
    low, high = zotify_config._ZOTIFY_JITTER_MIN, zotify_config._ZOTIFY_JITTER_MAX
    assert (low, high) == (5, 25)
    for language, word in (("de", "addiert"), ("en", "added")):
        tip = make_page(language)._inputs["zotify_bulk_wait_time"].toolTip()
        assert f"{low}–{high} s" in tip and word in tip, tip
        assert "6–17" not in tip


def test_no_stale_claim_is_left_in_the_code_comments():
    sources = {
        name: (PROJECT_ROOT / "musicautomate" / name).read_text(encoding="utf-8")
        for name in ("core/config.py", "core/downloader.py", "core/zotify_config.py", "gui/pages/settings_page.py")
    }
    for name, text in sources.items():
        # ("Die alte 6-17s-Spanne war zu schmal" in zotify_config.py ist Geschichte und bleibt.)
        for claim in ("eigenen Rate-Bucket", "Zufallsaufschlag (6-17s)", "pro Track 6-17s", "6–17 s", "GETEILTEN Client",
                      "geteilter librespot-Keymaster", "geteilte zotify-Client-Limit", "_client_id_args"):
            assert claim not in text, (name, claim)


def test_readme_says_zotify_never_gets_an_own_client_id():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert "to bypass the globally shared" not in readme
    assert "4381/login" not in readme
    assert "client-ID settings" not in readme
    line = next(row for row in readme.splitlines() if "built-in client" in row)
    assert "never hands Zotify an own Spotify client ID" in line
    assert "no rate limit of its own" in line
    assert "credentials file to delete" in line
