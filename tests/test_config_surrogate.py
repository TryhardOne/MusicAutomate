"""config.json mit einem Ordnernamen, der ein einzelnes Surrogat enthaelt (Stufe int2).

Anlass: Zusammenbau 04.12.2026. Ursache: Config._locked_save
schreibt mit ensure_ascii=False in eine UTF-8-Datei; ein Ordnername mit
einzelnem Surrogat (unter Windows gueltig, z.B. aus einem Ordnerdialog) liesse
das Speichern der Einstellungen mit UnicodeEncodeError abbrechen — alle
Einstellungen gingen dabei verloren. Absicht: derselbe Rueckfall wie fuer
export_history und ui_state (EIN gemeinsamer Helfer): nur wenn ein einzelnes
Surrogat drin ist, ASCII-escaped; sonst Byte fuer Byte wie bisher; Schreiben
bleibt atomar; Laden liefert denselben Wert zurueck.
"""

import json
from pathlib import Path

import pytest

from musicautomate.core import config as config_mod
from musicautomate.core import export_history
from musicautomate.gui.widgets import autocue_service


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(config_mod, "CONFIG_FILE", path)
    monkeypatch.setattr(config_mod.Config, "_instance", None)
    monkeypatch.setattr(config_mod.Config, "_data", {})
    return path


def _fresh_config():
    config_mod.Config._instance = None
    config_mod.Config._data = {}
    return config_mod.Config()


@pytest.mark.parametrize("name", ["Musik \ud800 Ordner", "A\udcff - B"])
def test_a_folder_name_with_a_lone_surrogate_is_saved_and_loaded_back(cfg_file, name):
    cfg = config_mod.Config()
    folder = "C:/Users/x/" + name
    cfg.set("library_dir", folder)
    cfg.set("autocue_dir", "D:/Werkzeuge/Ärger")
    cfg.save()
    raw = cfg_file.read_bytes()
    raw.decode("ascii")  # ASCII-escaped: auch der Umlaut steht als \u-Folge
    assert not list(cfg_file.parent.glob("*.tmp")), "keine Temp-Datei bleibt liegen"
    again = _fresh_config()
    assert again.get("library_dir") == folder
    assert again.get("autocue_dir") == "D:/Werkzeuge/Ärger"


def test_an_ordinary_config_is_written_byte_for_byte_as_before(cfg_file):
    """Ohne Surrogat: genau das, was json.dump(indent=2, ensure_ascii=False)
    bisher schrieb — Umlaute bleiben lesbar."""
    cfg = config_mod.Config()
    cfg.set("library_dir", "D:/Musik/Größe & Übermaß")
    cfg.set("autocue_dir", "")
    cfg.save()
    expected = json.dumps(dict(config_mod.Config._data), indent=2, ensure_ascii=False).encode("utf-8")
    assert cfg_file.read_bytes() == expected
    assert "Größe & Übermaß".encode("utf-8") in cfg_file.read_bytes()


def test_a_failed_save_leaves_the_old_file_untouched(cfg_file, monkeypatch):
    """Atomar: scheitert das Schreiben, bleibt die alte Datei stehen."""
    cfg = config_mod.Config()
    cfg.set("library_dir", "D:/Alt")
    cfg.save()
    before = cfg_file.read_bytes()
    cfg.set("library_dir", "D:/Neu")

    def broken_replace(src, dst):
        raise OSError("gesperrt")

    monkeypatch.setattr(config_mod.os, "replace", broken_replace)
    with pytest.raises(OSError):
        cfg.save()
    assert cfg_file.read_bytes() == before
    assert not list(cfg_file.parent.glob("*.tmp"))


def test_one_helper_for_all_three_writers():
    """EIN gemeinsamer Helfer (nicht kopiert): export_history und ui_state
    benutzen denselben wie die Konfiguration."""
    assert export_history._dumps is config_mod.json_text
    assert autocue_service._dumps is config_mod.json_text
    assert config_mod.json_text({"a": "Ä"}) == '{"a": "Ä"}'
    assert config_mod.json_text({"a": "\ud800"}) == '{"a": "\\ud800"}'
    assert config_mod.json_text({"a": "Ä"}, indent=2) == '{\n  "a": "Ä"\n}'
