"""Pytest-Grundausstattung fuer die Suite.

Isolation (26.09.2026), in dieser Reihenfolge und VOR jedem musicautomate-Import:
1. %APPDATA% -> Temp-Verzeichnis. Damit liegen config.json, musicautomate.log,
   .spotify_cache, tools/, Beatport-Tokens und der Zotify-Ordner der Suite in
   Temp; das echte %APPDATA%\\MusicAutomate bleibt unberuehrt (bis dahin
   schrieben stehengebliebene MainWindows aus GUI-Tests die echte config.json
   und starteten den Tool-Bootstrap gegen den echten tools-Ordner).
   REAL_APPDATA merkt sich den echten Pfad (fuer tests/test_config_vault_guard).
2. MUSICAUTOMATE_NO_BOOTSTRAP=1: MainWindow startet keinen Tool-Bootstrap
   (der wuerde im leeren Temp-APPDATA Tools herunterladen).
3. Keyring: prozessweit keyring.set_keyring(SESSION_BACKEND) (In-Memory) und
   MUSICAUTOMATE_NO_VAULT=1 — kein Test, keine Collection, kein setUpClass
   erreicht den Windows Credential Manager. Schutzziel: ein Skript, das nur
   APPDATA umbiegt, darf ueber Config()[secret] = ... nie den Credential
   Manager erreichen.
4. Pro Test (Fixture _isolate_keyring): frisches MemoryKeyring-Backend, Vault-
   Freigabe simuliert (config._vault_allowed honoriert nur noch den Kill-
   Switch), damit die Secret-Tests den Codepfad Config -> keyring -> Backend
   durchlaufen. Tests, die config._keyring selbst patchen, tun das weiterhin
   innerhalb dieser Isolation.

gc.collect() nach jedem GUI-Test, auf dem Haupt-Thread: Die GUI-Tests bauen
echte Qt-Objekte (GenrePage-Widgets, Items, Signal-Traeger), die nach dem Test
teils nur noch ueber Referenzzyklen erreichbar sind. Ohne diesen Schritt raeumt
der zyklische Collector sie irgendwann spaeter auf — auch mitten in einem Test,
der einen echten QThreadPool-Worker laufen laesst, und dann auf DESSEN Thread.
Qt-Objekte abseits des GUI-Threads zu zerstoeren ist fuer Qt fatal (Access
Violation / 'Fatal Python error: Aborted', reproduziert 05.09.2026 ab ~217
Tests, abhaengig von der Allokations-Zaehlung). Deterministisches Aufraeumen
hier nimmt dem Collector das Material weg. Nur fuer Test-Module, die PySide6
importieren: ein voller gc.collect() kostet ~30 ms.
"""

import gc
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

import pytest

# --- 1./2. APPDATA + Bootstrap, VOR dem ersten musicautomate-Import -----------
REAL_APPDATA = os.environ.get("APPDATA")
TEST_APPDATA = tempfile.mkdtemp(prefix="ma-tests-appdata-")
os.environ["APPDATA"] = TEST_APPDATA
os.environ["MUSICAUTOMATE_NO_BOOTSTRAP"] = "1"
# Icon-Cache der Shell (06.12.2026): kein MainWindow der Suite ruft unter
# Windows SHChangeNotify auf (MainWindow._refresh_shell_icon); die Tests der
# Naht nehmen die Variable fuer sich weg und setzen eine Attrappe ein.
os.environ["MUSICAUTOMATE_NO_SHELL_REFRESH"] = "1"
# Auto-Cue: kein MainWindow der Suite startet den AutoCueService (er riefe
# sonst autocue aus Config autocue_dir auf, sobald autocue_enabled an ist).
# Tests des Dienstes nehmen die Variable per monkeypatch weg und
# geben ihm eine Fake-Bruecke; LOCALAPPDATA ist NICHT umgebogen — kein Test
# darf das echte autocue starten.
os.environ["MUSICAUTOMATE_NO_AUTOCUE"] = "1"
# Mitgeliefertes autocue (04.12.2026): autocue_dir "" meint
# <repo>/autocue — ein versehentlich gestartetes ECHTES autocue erreicht so nie
# den echten Zustandsordner (%LOCALAPPDATA%\autocue) oder die echte Library.
os.environ["AUTOCUE_STATE_DIR"] = tempfile.mkdtemp(prefix="ma-tests-autocue-state-")
os.environ["AUTOCUE_LIBRARY"] = tempfile.mkdtemp(prefix="ma-tests-autocue-library-")
# Echtes autocue in Kindprozessen: STUDIOPC ist der freigegebene Rechner
# (autocue/paths.py beachtet die Variable nur im Testmodus).
os.environ["AUTOCUE_ALLOWED_MACHINES"] = "STUDIOPC"
# Besitzerdatei (20.12.2026): die echte <repo>/besitzer.lokal.json liest KEIN
# Test. Bruecke und autocue lesen im Testmodus nur die Datei aus
# AUTOCUE_OWNER_FILE — hier eine neutrale (TEST_OWNER: STUDIOPC,
# C:\Users\Studio\..., ausgenommener Ordner "Eigenbau"). Kindprozesse erben die Variable; mit
# PYTEST_CURRENT_TEST sind sie im Testmodus. Ein Kind AUSSERHALB des
# Testmodus bekommt AUTOCUE_OWNER_FILE=off (Lint-Test in
# tests/test_autocue_bridge.py), _never_the_real_owner_file prueft die Wahl.
OWNER_HOST = "STUDIOPC"
TEST_OWNER = {
    "_hinweis": "neutrale Besitzerdatei der Suite (tests/conftest.py)",
    "schema": "musicautomate-besitzer/1",
    "AUTOCUE_HOST": OWNER_HOST,
    "LEGACY_AUTOCUE_DIR": "C:\\Users\\Studio\\Tools\\autocue",
    "ALLOWED_MACHINES": [OWNER_HOST],
    "LEGACY_ROOT": "C:/Users/Studio/Tools/autocue",
    "DEFAULT_LIBRARY_ROOT": "C:/Users/Studio/Music/Library",
    "OWNER_EXCLUDED_FOLDERS": ["Eigenbau"],
}
TEST_OWNER_FILE = os.path.join(tempfile.mkdtemp(prefix="ma-tests-owner-"), "besitzer.test.json")
with open(TEST_OWNER_FILE, "w", encoding="utf-8") as _owner_handle:
    json.dump(TEST_OWNER, _owner_handle, indent=1)
os.environ["AUTOCUE_OWNER_FILE"] = TEST_OWNER_FILE
# Artist-Watcher-Tracker: keine geteilte Ablage unter <music_dir>/.musicautomate
# (der Default von music_dir kann ein echter, synchronisierter Ordner sein) — Tests nutzen die Einzeldatei im Temp-APPDATA. Tests der
# geteilten Ablage setzen die Variable selbst auf ein Temp-Verzeichnis.
os.environ["MUSICAUTOMATE_ACTIVITY_DIR"] = "off"
# Verlauf (core/export_history): dieselbe Regel fuer die geteilte Ablage
# <music_dir>/.musicautomate/export_history — kein Exporter-Test spiegelt
# seine Datensaetze in den echten newTracks-Ordner. Tests der geteilten
# Ablage uebergeben ihr Temp-Verzeichnis selbst.
os.environ["MUSICAUTOMATE_HISTORY_DIR"] = "off"

# --- 3. Keyring prozessweit --------------------------------------------------
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"  # Kindprozesse
os.environ["MUSICAUTOMATE_NO_VAULT"] = "1"

try:
    import keyring
    import keyring.backend
    import keyring.core
    import keyring.errors
except Exception:  # keyring fehlt -> Config nutzt ohnehin den Klartext-Fallback
    keyring = None


if keyring is not None:

    class MemoryKeyring(keyring.backend.KeyringBackend):
        """In-Memory-Backend mit der echten keyring-API — nie der Windows-Vault."""

        priority = 1

        def __init__(self):
            super().__init__()
            self.store: dict[tuple[str, str], str] = {}

        def get_password(self, service, username):
            return self.store.get((service, username))

        def set_password(self, service, username, password):
            self.store[(service, username)] = str(password)

        def delete_password(self, service, username):
            try:
                del self.store[(service, username)]
            except KeyError:
                raise keyring.errors.PasswordDeleteError(service) from None

    SESSION_BACKEND = MemoryKeyring()
    keyring.set_keyring(SESSION_BACKEND)
else:
    MemoryKeyring = None
    SESSION_BACKEND = None

import musicautomate.core.config as _config_mod  # noqa: E402  (jetzt mit Temp-APPDATA)

assert str(_config_mod.APP_DATA_DIR).startswith(TEST_APPDATA), "APPDATA-Umleitung greift nicht"
TEST_LOG_FILE = _config_mod.LOG_FILE
if "musicautomate.core.logger" in sys.modules:  # pragma: no cover - Reihenfolge-Schutz
    sys.modules["musicautomate.core.logger"].LOG_FILE = TEST_LOG_FILE


_GUI_MODULE_CACHE: dict[str, bool] = {}


def _is_gui_test_module(path: str) -> bool:
    cached = _GUI_MODULE_CACHE.get(path)
    if cached is None:
        try:
            cached = "PySide6" in Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            cached = True  # im Zweifel sammeln
        _GUI_MODULE_CACHE[path] = cached
    return cached


@pytest.fixture(autouse=True)
def _collect_garbage_on_main_thread(request):
    yield
    node_path = getattr(request.node, "path", None) or getattr(request.node, "fspath", "")
    if _is_gui_test_module(str(node_path)):
        gc.collect()


def _vault_allowed_for_tests() -> bool:
    """Ersatz fuer config._vault_allowed waehrend eines Tests: Pfadpruefungen
    (Roaming-AppData, CONFIG_FILE) sind hier immer 'fremd' — Tests patchen
    CONFIG_FILE auf Temp-Dateien —, der Kill-Switch soll aber weiter wirken."""
    return os.environ.get("MUSICAUTOMATE_NO_VAULT", "") in ("", "0")


@pytest.fixture(autouse=True)
def _isolate_keyring(monkeypatch):
    if keyring is None:
        yield None
        return
    backend = MemoryKeyring()
    monkeypatch.setattr(keyring.core, "_keyring_backend", backend)
    monkeypatch.delenv("MUSICAUTOMATE_NO_VAULT", raising=False)
    monkeypatch.setattr(_config_mod, "_vault_allowed", _vault_allowed_for_tests)
    monkeypatch.setattr(_config_mod, "_import_keyring", lambda: keyring)
    # Vault-Warnungen werden pro Prozess nur einmal geloggt — pro Test frisch,
    # damit assertLogs in jedem Test greift.
    monkeypatch.setattr(_config_mod, "_VAULT_ERRORS_LOGGED", set())
    monkeypatch.setattr(_config_mod, "_VAULT_DISABLED_LOGGED", False)
    yield backend


# Der freigegebene Rechner heisst in der Suite neutral STUDIOPC (wie
# autocue/tests/conftest.py TEST_MACHINE): die Bruecke liest ihn aus der
# neutralen Besitzerdatei TEST_OWNER_FILE (oben).


def real_owner_file() -> str:
    """Wo die echte Besitzerdatei laege (<repo>/besitzer.lokal.json) — kein Test liest sie."""
    return os.path.join(str(Path(__file__).resolve().parent.parent), "besitzer.lokal.json")


@pytest.fixture(autouse=True, scope="session")
def _never_the_real_owner_file():
    """Einmal je Sitzung: die Bruecke hat die neutrale Testdatei gelesen, nie
    die echte (auch owner_file_path() waehlt sie nicht)."""
    from musicautomate.core import autocue_bridge
    real = os.path.realpath(real_owner_file())
    for chosen in (autocue_bridge.owner_file_path(), autocue_bridge._OWNER_PATH):
        assert chosen is not None and os.path.realpath(chosen) != real, "Tests lesen nie die echte Besitzerdatei"
    assert autocue_bridge.OWNER_STATE == autocue_bridge.OWNER_DA
    assert autocue_bridge.AUTOCUE_HOST == OWNER_HOST


@pytest.fixture
def owner_missing(monkeypatch):
    """Bruecke wie ohne Besitzerdatei (Fremdrechner bzw. Datei noch nicht
    synchronisiert): AUTOCUE_HOST/LEGACY_AUTOCUE_DIR None, kein Neulesen
    (_OWNER_PATH None) und kein alter autocue-Ordner im Benutzerordner
    (_home_old_dirs leer; Tests setzen ihn selbst). Gibt eine Funktion
    zurueck, die stattdessen eine unbrauchbare Datei vortaeuscht."""
    from musicautomate.core import autocue_bridge
    monkeypatch.setattr(autocue_bridge, "AUTOCUE_HOST", None)
    monkeypatch.setattr(autocue_bridge, "LEGACY_AUTOCUE_DIR", None)
    monkeypatch.setattr(autocue_bridge, "OWNER_STATE", autocue_bridge.OWNER_FEHLT)
    monkeypatch.setattr(autocue_bridge, "OWNER_PROBLEM", None)
    monkeypatch.setattr(autocue_bridge, "_OWNER_PATH", None)
    monkeypatch.setattr(autocue_bridge, "_home_old_dirs", lambda: [])

    def broken(problem="kein JSON (Zeile 1)"):
        monkeypatch.setattr(autocue_bridge, "OWNER_STATE", autocue_bridge.OWNER_KAPUTT)
        monkeypatch.setattr(autocue_bridge, "OWNER_PROBLEM", problem)
    return broken


@pytest.fixture(autouse=True)
def _autocue_start_packages_present(monkeypatch):
    """Die Vorpruefung der Bruecke prueft numpy/mutagen im Interpreter der App
    (Vertrag 0.4). Der Interpreter der Testumgebung hat
    kein numpy, die Attrappe braucht es nicht: fuer die Suite gelten sie als
    da. tests/test_autocue_start_packages.py prueft den Fall selbst."""
    from musicautomate.core import autocue_bridge
    monkeypatch.setattr(autocue_bridge, "start_packages_missing", lambda: ())


@pytest.fixture(autouse=True)
def _hardtunes_rest_reset():
    """Hardtunes ruht nach einer Sperre fuer den Rest des Finder-Laufs
    (Klassen-Zustand, erkannt am Selenium-Slot-Pool, Audit 04.12.2026). In
    der Suite gibt es keinen Laufstart, der den Pool erneuert: ohne Reset
    ruhte Hardtunes nach dem ersten 403/429-Test fuer alle folgenden."""
    from musicautomate.shops.hardtunes import HardtunesSearch
    HardtunesSearch._rest_pool = None
    yield
    HardtunesSearch._rest_pool = None


@pytest.fixture(autouse=True)
def _web_search_reset():
    """Die Websuche (shops/utils.web_search) zaehlt prozessweit ausgeschoepfte
    Suchen und ruht nach dreien in Folge 300 s (Audit 04.12.2026, WS-01).
    Ohne Reset ruhte sie nach einem Test mit Totalausfall fuer die folgenden."""
    from musicautomate.shops.utils import reset_web_search_state
    reset_web_search_state()
    yield
    reset_web_search_state()


@pytest.fixture(autouse=True)
def _blackreaper_rest_reset():
    """Blackreaper ruht nach einer Sperre fuer den Rest des Finder-Laufs
    (Klassen-Zustand wie Hardtunes, Audit 04.12.2026, dritte Welle): ohne
    Reset ruhte Blackreaper nach dem ersten 403/429-Test fuer alle folgenden."""
    from musicautomate.shops.blackreaper import BlackreaperSearch
    # _browser_pool (12.12.2026): nach einer Cloudflare-Pruefseite laufen die
    # Produktseiten des Laufs ueber den Browser - derselbe Klassen-Zustand.
    BlackreaperSearch._rest_pool = BlackreaperSearch._browser_pool = None
    yield
    BlackreaperSearch._rest_pool = BlackreaperSearch._browser_pool = None


@pytest.fixture(autouse=True)
def _bandcamp_search_block_reset():
    """Bandcamp sperrt seine Suchseite nach Captcha/HTTP-Fehler fuer den Rest
    des Finder-Laufs (Klassen-Zustand, erkannt am Selenium-Slot-Pool, Audit
    30.11./04.12.2026). Ohne Reset blieb sie nach dem ersten solchen Test fuer
    alle folgenden gesperrt (Zusammenbau 04.12.2026;
    tests/test_bandcamp_search_block_reset.py)."""
    from musicautomate.shops.bandcamp import BandcampSearch

    def reset():
        BandcampSearch._search_blocked = False
        BandcampSearch._search_blocked_pool = None
        BandcampSearch._search_blocked_reason = None
    reset()
    yield
    reset()


@pytest.fixture(scope="session", autouse=True)
def _close_app_logging():
    """Am Ende der Session die Handler des 'musicautomate'-Loggers schliessen
    (FileHandler auf das Temp-Log, StreamHandler auf pytests Capture-Stream),
    sonst meldet spaetes Logging aus Rest-Workern 'I/O operation on closed file'."""
    yield
    log = logging.getLogger("musicautomate")
    for handler in list(log.handlers):
        try:
            handler.close()
        except Exception:
            pass
        log.removeHandler(handler)
    try:
        from musicautomate.core.logger import AppLogger
        AppLogger._instance = None
    except Exception:
        pass
    # Temp-APPDATA der Session entsorgen (erst nach dem Schliessen der Handler,
    # sonst blockiert der offene FileHandler das Loeschen unter Windows).
    import shutil
    shutil.rmtree(TEST_APPDATA, ignore_errors=True)
