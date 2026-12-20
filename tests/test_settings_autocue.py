"""Einstellungen > Auto-Cue und rechnerabhaengiger Erstwert (11/2026).

- core/config.py: fuenf DEFAULTS (autocue_enabled aus, autocue_dir,
  autocue_auto_write aus, autocue_auto_learn an, autocue_learn_threshold 100).
  Config._seed_machine_defaults setzt autocue_enabled EINMALIG, wenn der Key
  in der config.json fehlt: an nur auf STUDIOPC (autocue_bridge.is_autocue_host),
  sonst aus. Ein vorhandener Wert bleibt immer.
- core/settings_search.py: KEY_SYNONYMS der fuenf Keys + GROUP_SYNONYMS["Auto-Cue"].
- gui/pages/settings_page.py: Gruppe "Auto-Cue" direkt nach "Export" mit fuenf
  Feldern, alle mit Auto-Save.

Kein Test startet autocue oder liest den echten autocue-Ordner: config.json
liegt in tmp_path, COMPUTERNAME setzt monkeypatch.

Lauf: QT_QPA_PLATFORM=offscreen python -m pytest tests/test_settings_autocue.py -q
"""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ast
import json
import re
from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge
from musicautomate.core import config as config_mod
from musicautomate.core import i18n
from musicautomate.core.settings_search import GROUP_SYNONYMS, KEY_SYNONYMS, search

from PySide6.QtWidgets import QApplication, QCheckBox, QGroupBox, QLineEdit, QPushButton, QSpinBox

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SETTINGS_PAGE = PROJECT_ROOT / "musicautomate" / "gui" / "pages" / "settings_page.py"
AUTOCUE_KEYS = ("autocue_enabled", "autocue_dir", "autocue_auto_write",
                "autocue_auto_learn", "autocue_learn_threshold")
WIDGET_TYPES = (QCheckBox, QLineEdit, QCheckBox, QCheckBox, QSpinBox)


# ---------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------

@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    """Temp-config.json, frische Config (Singleton und Klassen-Dict zurueckgesetzt)."""
    path = tmp_path / "config.json"
    monkeypatch.setattr(config_mod, "CONFIG_FILE", path)
    monkeypatch.setattr(config_mod.Config, "_instance", None)
    monkeypatch.setattr(config_mod.Config, "_data", {})
    return path


def _fresh_config():
    """Wie ein Neustart: die naechste Config() laedt die Datei neu."""
    config_mod.Config._instance = None
    config_mod.Config._data = {}
    return config_mod.Config()


def _on_disk(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# DEFAULTS
# ---------------------------------------------------------------------------

def test_defaults_of_the_five_keys():
    defaults = config_mod.DEFAULTS
    assert defaults["autocue_enabled"] is False
    # "" = das mitgelieferte autocue (04.12.2026); der alte
    # Wert in einer bestehenden config.json bleibt dort stehen.
    assert defaults["autocue_dir"] == ""
    assert defaults["autocue_auto_write"] is False   # erster Ausbau: Cues per Klick
    assert defaults["autocue_auto_learn"] is True
    assert defaults["autocue_learn_threshold"] == 100
    for key in AUTOCUE_KEYS:
        assert key not in config_mod.SECRET_KEYS


# ---------------------------------------------------------------------------
# Rechnerabhaengiger Erstwert
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("host, expected", [
    ("STUDIOPC", True),
    ("studiopc", True),        # gleiche Normalisierung wie artist_activity._host_id
    ("STUDIOLAPTOP", False),
    ("STUDIO-PC", False),
])
def test_fresh_config_is_seeded_per_computer(cfg_file, monkeypatch, host, expected):
    monkeypatch.setenv("COMPUTERNAME", host)
    cfg = config_mod.Config()
    assert cfg.get("autocue_enabled") is expected
    saved = _on_disk(cfg_file)
    assert saved["autocue_enabled"] is expected
    for key in AUTOCUE_KEYS[1:]:
        assert saved[key] == config_mod.DEFAULTS[key], key


def test_existing_config_without_the_key_is_seeded_and_keeps_its_values(cfg_file, monkeypatch):
    cfg_file.write_text(json.dumps({"music_dir": "X:/neu", "autocue_auto_write": True,
                                    "autocue_learn_threshold": 250}), encoding="utf-8")
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    cfg = config_mod.Config()
    assert cfg.get("autocue_enabled") is True
    assert cfg.get("music_dir") == "X:/neu"
    assert cfg.get("autocue_auto_write") is True
    assert cfg.get("autocue_learn_threshold") == 250
    assert _on_disk(cfg_file)["autocue_enabled"] is True


@pytest.mark.parametrize("host, stored", [
    ("STUDIOPC", False),       # von Hand ausgeschaltet: bleibt aus
    ("STUDIOLAPTOP", True),    # von Hand eingeschaltet: bleibt an
    ("STUDIOPC", None),        # auch ein null-Wert ist "vorhanden"
])
def test_an_existing_value_is_never_changed(cfg_file, monkeypatch, host, stored):
    cfg_file.write_text(json.dumps({"autocue_enabled": stored}), encoding="utf-8")
    monkeypatch.setenv("COMPUTERNAME", host)
    asked = []

    def spy(*args, **kwargs):
        asked.append(args)
        return True

    monkeypatch.setattr(autocue_bridge, "is_autocue_host", spy)
    cfg = config_mod.Config()
    assert cfg.get("autocue_enabled") is stored
    assert _on_disk(cfg_file)["autocue_enabled"] is stored
    assert asked == [], "mit vorhandenem Key wird der Rechner gar nicht erst geprueft"


def test_seeding_happens_once_a_manual_off_survives_restarts(cfg_file, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    cfg = config_mod.Config()
    assert cfg.get("autocue_enabled") is True
    cfg["autocue_enabled"] = False
    cfg.save()
    assert _fresh_config().get("autocue_enabled") is False
    assert _fresh_config().get("autocue_enabled") is False
    assert _on_disk(cfg_file)["autocue_enabled"] is False


def test_unreadable_config_is_seeded_like_a_new_one(cfg_file, monkeypatch):
    cfg_file.write_text("{kaputt", encoding="utf-8")
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    assert config_mod.Config().get("autocue_enabled") is True


def test_a_failing_host_check_seeds_off(cfg_file, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")

    def broken(*args, **kwargs):
        raise OSError("Rechnername nicht lesbar")

    monkeypatch.setattr(autocue_bridge, "is_autocue_host", broken)
    cfg = config_mod.Config()
    assert cfg.get("autocue_enabled") is False
    assert _on_disk(cfg_file)["autocue_enabled"] is False


def test_without_owner_file_no_computer_is_seeded_on(cfg_file, monkeypatch, owner_missing):
    """Fremder Rechner (keine Besitzerdatei, kein alter autocue-Ordner): aus, wie bisher."""
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    cfg = config_mod.Config()
    assert cfg.get("autocue_enabled") is False
    assert _on_disk(cfg_file)["autocue_enabled"] is False


@pytest.mark.parametrize("why", ["kaputt", "fehlt_mit_altordner"])
def test_an_unusable_owner_file_seeds_nothing_and_a_later_start_seeds(cfg_file, monkeypatch, owner_missing, tmp_path,
                                                                      why):
    """Besitzerdatei unbrauchbar, oder sie fehlt (noch), obwohl hier ein alter
    autocue-Ordner liegt: autocue_enabled wird nicht vorbelegt und nicht
    gespeichert (kein dauerhaftes False). Ein spaeterer Start mit gueltiger
    Datei belegt richtig vor; ein von Hand gesetzter Wert wird gespeichert."""
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    if why == "kaputt":
        owner_missing("kein JSON (Zeile 1)")
    else:
        old = tmp_path / "home" / "Tools" / "autocue"
        old.mkdir(parents=True)
        monkeypatch.setattr(autocue_bridge, "_home_old_dirs", lambda: [str(old)])
    cfg = config_mod.Config()
    assert cfg.get("autocue_enabled") is False  # im Speicher der Default
    assert "autocue_enabled" not in _on_disk(cfg_file)
    # Neustart mit gueltiger Datei
    monkeypatch.setattr(autocue_bridge, "AUTOCUE_HOST", "STUDIOPC")
    monkeypatch.setattr(autocue_bridge, "LEGACY_AUTOCUE_DIR", r"C:\Users\Studio\Tools\autocue")
    monkeypatch.setattr(autocue_bridge, "OWNER_STATE", autocue_bridge.OWNER_DA)
    assert _fresh_config().get("autocue_enabled") is True
    assert _on_disk(cfg_file)["autocue_enabled"] is True


def test_with_an_open_seed_a_manual_value_is_saved(cfg_file, monkeypatch, owner_missing):
    owner_missing("kein JSON (Zeile 1)")
    cfg = config_mod.Config()
    assert "autocue_enabled" not in _on_disk(cfg_file)
    cfg["autocue_enabled"] = False
    cfg.save()
    assert _on_disk(cfg_file)["autocue_enabled"] is False
    assert _fresh_config().get("autocue_enabled") is False


def test_config_imports_the_bridge_only_lazily():
    """autocue_bridge darf config nicht auf Modulebene importieren und
    umgekehrt — config holt die Bruecke erst in _seed_machine_defaults."""
    tree = ast.parse((PROJECT_ROOT / "musicautomate" / "core" / "config.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names] + [getattr(node, "module", None) or ""]
            assert not any("autocue" in name for name in names), ast.dump(node)


# ---------------------------------------------------------------------------
# Such-Synonyme (Qt-frei)
# ---------------------------------------------------------------------------

def test_every_autocue_key_has_synonyms_and_the_group_has_some():
    for key in AUTOCUE_KEYS:
        assert KEY_SYNONYMS.get(key, "").strip(), key
        assert key in config_mod.DEFAULTS, key
    assert "serato" in GROUP_SYNONYMS["Auto-Cue"]
    assert "lernen" in GROUP_SYNONYMS["Auto-Cue"]


# ---------------------------------------------------------------------------
# Einstellungsseite
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def make_page(qapp, cfg_file, monkeypatch):
    """Baut SettingsPages auf der Temp-Config; Rechner standardmaessig der
    Laptop (autocue_enabled wird aus), damit der Test ueberall gleich laeuft."""
    monkeypatch.setenv("COMPUTERNAME", "STUDIOLAPTOP")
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
        page.stop_workers()
        page.deleteLater()
    QApplication.processEvents()


def _autocue_group(page) -> QGroupBox:
    for group in page.findChildren(QGroupBox):
        if group.property("group_source") == "Auto-Cue":
            return group
    pytest.fail("Gruppe Auto-Cue fehlt")


def test_group_sits_right_after_export(make_page):
    page = make_page()
    titles = [g.title() for g in page.findChildren(QGroupBox)]
    assert titles.count("Auto-Cue") == 1
    assert titles.index("Auto-Cue") == titles.index("Export") + 1
    assert titles.index("Artist Watcher") == titles.index("Auto-Cue") + 1


def test_group_holds_exactly_the_five_inputs(make_page):
    page = make_page()
    group = _autocue_group(page)
    in_group = [key for key, widget in page._inputs.items() if page._row_context(widget)[0] is group]
    assert in_group == list(AUTOCUE_KEYS)
    for key, kind in zip(AUTOCUE_KEYS, WIDGET_TYPES):
        assert type(page._inputs[key]) is kind, key
        assert page._inputs[key].toolTip().strip(), f"{key}: Tooltip fehlt"
    assert page._row_context(page._inputs["autocue_dir"])[1] == "autocue-Ordner:"
    assert page._row_context(page._inputs["autocue_learn_threshold"])[1] == "Lernen ab:"
    assert page._inputs["autocue_enabled"].text() == "Auto-Cue verwenden (Cues für exportierte Tracks)"


def test_inputs_show_the_config_values(make_page):
    page = make_page()
    inputs = page._inputs
    assert inputs["autocue_enabled"].isChecked() is False   # Laptop: Erstwert aus
    assert inputs["autocue_dir"].text() == ""   # leer = mitgeliefert (Platzhalter)
    assert inputs["autocue_auto_write"].isChecked() is False
    assert inputs["autocue_auto_learn"].isChecked() is True
    assert inputs["autocue_learn_threshold"].value() == 100


def test_on_the_autocue_pc_the_switch_starts_on(make_page, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "STUDIOPC")
    page = make_page()
    assert page._inputs["autocue_enabled"].isChecked() is True


def test_threshold_range_and_suffix(make_page):
    spin = make_page()._inputs["autocue_learn_threshold"]
    assert (spin.minimum(), spin.maximum()) == (20, 1000)
    assert spin.suffix() == " neuen Beispielen"
    spin.setValue(5)
    assert spin.value() == 20
    spin.setValue(5000)
    assert spin.value() == 1000


def test_every_change_is_saved_at_once(make_page, cfg_file, tmp_path):
    page = make_page()
    inputs = page._inputs
    inputs["autocue_enabled"].setChecked(True)
    assert _on_disk(cfg_file)["autocue_enabled"] is True
    inputs["autocue_auto_write"].setChecked(True)
    assert _on_disk(cfg_file)["autocue_auto_write"] is True
    inputs["autocue_auto_learn"].setChecked(False)
    assert _on_disk(cfg_file)["autocue_auto_learn"] is False
    inputs["autocue_learn_threshold"].setValue(250)
    assert _on_disk(cfg_file)["autocue_learn_threshold"] == 250
    folder = str(tmp_path / "autocue-woanders")
    inputs["autocue_dir"].setText(folder)
    inputs["autocue_dir"].editingFinished.emit()
    assert _on_disk(cfg_file)["autocue_dir"] == folder
    cfg = config_mod.Config()
    assert (cfg.get("autocue_enabled"), cfg.get("autocue_auto_write"), cfg.get("autocue_auto_learn"),
            cfg.get("autocue_learn_threshold"), cfg.get("autocue_dir")) == (True, True, False, 250, folder)
    # Zurueckschalten speichert ebenso
    inputs["autocue_enabled"].setChecked(False)
    assert _on_disk(cfg_file)["autocue_enabled"] is False


def test_folder_row_browses_for_a_directory_and_has_no_auto_detect(make_page, cfg_file, tmp_path, monkeypatch):
    from musicautomate.gui.pages import settings_page as page_mod
    assert page_mod.PATH_FIELDS["autocue_dir"]["mode"] == "dir"
    assert "autocue_dir" not in page_mod.AUTO_DETECTABLE
    page = make_page()
    line = page._inputs["autocue_dir"]
    row = page._row_context(line)[2]
    assert [b.text() for b in row.findChildren(QPushButton)] == ["Durchsuchen…"]

    chosen = tmp_path / "gewaehlt"
    calls = []

    class FakeDialog:  # Ersatz fuer das Modul-Attribut, kein Patch der Qt-Klasse
        @staticmethod
        def getExistingDirectory(parent, title, start):
            calls.append(start)
            return chosen.as_posix()

    monkeypatch.setattr(page_mod, "QFileDialog", FakeDialog)
    row.findChildren(QPushButton)[0].click()
    assert calls == [str(Path.home())]   # leeres Feld (mitgeliefert): Start im Home-Ordner
    assert line.text() == str(chosen)
    assert _on_disk(cfg_file)["autocue_dir"] == str(chosen)


def test_search_finds_the_autocue_settings(make_page):
    page = make_page()
    entries = page._search.entries()

    def keys(query):
        return [hit.key for hit in search(query, entries, limit=40)]

    assert set(AUTOCUE_KEYS) <= set(keys("cue"))
    assert set(AUTOCUE_KEYS) <= set(keys("autocue"))
    serato = keys("serato")
    assert serato[0] == "autocue_auto_write"
    assert "autocue_enabled" in serato
    lernen = keys("lernen")
    assert set(lernen[:2]) == {"autocue_learn_threshold", "autocue_auto_learn"}
    assert keys("hot cue")[0] in AUTOCUE_KEYS
    by_key = {e.key: e for e in entries}
    for key in AUTOCUE_KEYS:
        assert by_key[key].group == "Auto-Cue"
        assert by_key[key].group_source == "Auto-Cue"
    assert by_key["autocue_learn_threshold"].label == "Lernen ab"
    assert by_key["autocue_dir"].label == "autocue-Ordner"


def test_jump_to_an_autocue_setting_highlights_it(make_page):
    page = make_page()
    page.show()
    page._jump_to_setting("autocue_learn_threshold")
    assert page._inputs["autocue_learn_threshold"].property("searchHit")
    page._clear_search_highlight()
    page.hide()


def test_english_page(make_page):
    page = make_page("en")
    group = _autocue_group(page)
    assert group.title() == "Auto-Cue"
    inputs = page._inputs
    assert inputs["autocue_enabled"].text() == "Use Auto-Cue (cues for exported tracks)"
    assert inputs["autocue_auto_write"].text() == "Set cues automatically as soon as Serato is closed"
    assert inputs["autocue_auto_learn"].text() == "Learn automatically (in the background)"
    assert inputs["autocue_learn_threshold"].suffix() == " new examples"
    assert page._row_context(inputs["autocue_dir"])[1] == "autocue folder:"
    assert page._row_context(inputs["autocue_learn_threshold"])[1] == "Learn from:"
    german = re.compile(r"[äöüß„]|\b(nur|Rechner|Ordner|Beispiele|Klick|sobald|lernt|schreibt)\b")
    for key in AUTOCUE_KEYS:
        tip = inputs[key].toolTip()
        assert tip and not german.search(tip), (key, tip)
    entries = page._search.entries()
    learn = [hit.key for hit in search("learn", entries, limit=40)]
    assert {"autocue_auto_learn", "autocue_learn_threshold"} <= set(learn)


# ---------------------------------------------------------------------------
# i18n: jeder deutsche String der Gruppe hat ein echtes englisches Mapping
# ---------------------------------------------------------------------------

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)[^{}]*\}")


def _group_strings() -> list[str]:
    """Alle t("...")-Strings im Abschnitt "# --- Auto-Cue" bis zur naechsten
    Gruppe der Einstellungsseite."""
    source = SETTINGS_PAGE.read_text(encoding="utf-8")
    lines = source.splitlines()
    start = next(n for n, line in enumerate(lines, 1) if line.strip().startswith("# --- Auto-Cue"))
    end = next(n for n, line in enumerate(lines, 1) if n > start and line.strip().startswith("# --- "))
    found = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "t"
                and node.args and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str) and start <= node.lineno < end):
            found.append(node.args[0].value)
    return found


def test_every_group_string_has_a_real_english_mapping():
    strings = _group_strings()
    assert "Lernen ab:" in strings and " neuen Beispielen" in strings
    assert len(strings) >= 12
    problems = []
    for key in strings:
        english = i18n._EN.get(key)
        if english is None:
            problems.append(f"kein _EN-Eintrag: {key!r}")
        elif english == key:
            problems.append(f"Englisch gleich Deutsch: {key!r}")
        elif sorted(_PLACEHOLDER.findall(key)) != sorted(_PLACEHOLDER.findall(english)):
            problems.append(f"Platzhalter verschieden: {key!r}")
    assert problems == []
    # Gruppentitel laeuft ueber _make_group (t(variable)) — bewusst gleich.
    assert i18n._EN["Auto-Cue"] == "Auto-Cue"
