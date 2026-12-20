"""Ausgenommene Ordner je Rechner (Paket A9, Stufe fein F2): Attrappe und App.

Anlass: Seit Paket A9 nimmt das echte autocue "samples" auf jedem Rechner aus,
die Ordner der Besitzerdatei (OWNER_EXCLUDED_FOLDERS; in der Suite der neutrale
Ordner "Eigenbau" aus tests/conftest.py TEST_OWNER) aber nur auf einem
freigegebenen Rechner (paths.ALLOWED_MACHINES; library.excluded_folders, Rechnername
zur Laufzeit). Verglichen wird ohne
Gross/Klein, Leerzeichen, "-" und "_" (library.folder_key), und innerhalb der
Library zaehlt NUR der erste Ordner unter der Wurzel. Ursache der Luecke: die
Attrappe nahm auf JEDEM Rechner jeden Pfadteil aus, der klein geschrieben
"samples" oder wie der Ordner der Besitzerdatei hiess (auch Unterordner und Teile des Pfads
oberhalb der Library), und kannte die Schreibweisen-Regel nicht — Tests der
App liefen so gegen ein anderes Verhalten als im Betrieb. Absicht: dieselbe
Regel wie echt (eine Funktion fuer status, vorschlag und einrichten
--pruefen) und ein Beleg, dass die App auf einem fremden Rechner eine Datei
im Ordner der Besitzerdatei wie jede andere zeigt und zaehlt.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from musicautomate.core import autocue_bridge as bridge
from musicautomate.core import autocue_rows as rows_mod
from musicautomate.core import autocue_view as view
from tests import conftest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FAKE_DIR = PROJECT_ROOT / "tests" / "fake_autocue"
OWNER, FOREIGN = "STUDIOPC", "DJ-LAPTOP"
# Der Ordnerbaum der Regel (Stufe fein F2), je eine Datei x.mp3 darin.
TREE = ("samples", "Eigenbau", "eigenbau", "Eigen Bau", "Eigen-Bau", "Eigenbau Remixes", "Techno",
        "Techno/Eigenbau", "Techno/samples", "samples/unter")
# Was echt ausgenommen ist (erster Ordner unter der Wurzel, folder_key).
EXCLUDED = {
    OWNER: {"samples", "Eigenbau", "eigenbau", "Eigen Bau", "Eigen-Bau", "samples/unter"},
    FOREIGN: {"samples", "samples/unter"},
}


def test_the_fake_uses_the_folder_of_the_neutral_owner_file():
    """Die Attrappe liest keine Besitzerdatei: ihr OWNER_EXCLUDED_FOLDERS ist
    der Wert der Testdatei der Suite, und der Baum oben benutzt ihn."""
    tree = ast.parse((FAKE_DIR / "autocue" / "__init__.py").read_text(encoding="utf-8"))
    names = ("OWNER_EXCLUDED_FOLDERS", "OLD_EXCLUDED_FOLDERS")
    values = {t.id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
              for t in n.targets if isinstance(t, ast.Name) and t.id in names}
    owner = tuple(conftest.TEST_OWNER["OWNER_EXCLUDED_FOLDERS"])
    assert values["OWNER_EXCLUDED_FOLDERS"] == owner == ("Eigenbau",)
    assert values["OLD_EXCLUDED_FOLDERS"] == ("samples", owner[0].lower())


def make_tree(library: Path, content: bytes = b"") -> dict[str, Path]:
    found = {}
    for folder in TREE:
        path = library.joinpath(*folder.split("/"), "x.mp3")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        found[folder] = path
    return found


@pytest.fixture
def fake(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("FAKE_AUTOCUE_"):
            monkeypatch.delenv(name)
    # Teile des absoluten Pfads OBERHALB der Library heissen wie ausgenommene
    # Ordner: sie zaehlen nie (echt: nur der erste Ordner unter der Wurzel).
    library = tmp_path / "samples" / "Eigenbau" / "Musik"
    library.mkdir(parents=True)

    class Fake:
        cfg = {"autocue_enabled": False, "autocue_dir": str(FAKE_DIR)}
        lib = library
        files = make_tree(library)

        def machine(self, name):
            monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", name)
            monkeypatch.setenv("FAKE_AUTOCUE_STATE_DIR", str(tmp_path / name / "state"))
            assert self.run("einrichten", "--library", str(self.lib)).ok

        def run(self, sub, *args):
            return bridge.run(self.cfg, sub, list(args), work_dir=tmp_path / "work", require_enabled=False,
                              timeout_s=60)

    return Fake()


@pytest.mark.parametrize("machine", [OWNER, FOREIGN])
def test_status_and_check_of_the_fake_follow_the_real_rule(fake, machine):
    fake.machine(machine)
    status = bridge.status(fake.cfg, [str(p) for p in fake.files.values()], work_dir=fake.lib.parent / "w",
                           require_enabled=False)
    states = {folder: next(i["state"] for i in status.data["files"] if Path(i["path"]) == path)
              for folder, path in fake.files.items()}
    assert {f for f, s in states.items() if s == "ausgeschlossen"} == EXCLUDED[machine], states
    assert all(s == "bereit" for f, s in states.items() if f not in EXCLUDED[machine]), states
    messages = {i["message"] for i in status.data["files"] if i["state"] == "ausgeschlossen"}
    expected = {f"Ordner „{f.split('/')[0]}“ wird nicht bearbeitet" for f in EXCLUDED[machine]}
    assert messages == expected
    check = fake.run("einrichten", "--pruefen", "--library", str(fake.lib)).data
    assert check["library"]["excluded"] == len(EXCLUDED[machine])
    assert check["library"]["mp3"] == len(TREE)


def test_on_a_foreign_computer_the_owner_folder_is_named_nowhere(fake):
    fake.machine(FOREIGN)
    status = bridge.status(fake.cfg, [str(p) for p in fake.files.values()], work_dir=fake.lib.parent / "w",
                           require_enabled=False)
    assert all("Eigenbau" not in (i.get("message") or "") for i in status.data["files"])


def test_vorschlag_of_the_fake_follows_the_same_rule(fake, tmp_path):
    """vorschlag (Probelauf, wie ihn der Vertragstest ruft — die Bruecke
    nimmt fuer --dateiliste nur den Schreibweg)."""
    import json
    import subprocess
    import sys
    fake.machine(OWNER)  # Werksmodell der Attrappe nur auf dem freigegebenen Rechner
    liste, target = tmp_path / "liste.txt", tmp_path / "out.json"
    liste.write_text("".join(json.dumps({"path": str(p)}) + "\n" for p in fake.files.values()), encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(FAKE_DIR))
    subprocess.run([sys.executable, "-P", "-B", "-m", "autocue", "vorschlag", "--dateiliste", str(liste), "--cpu",
                    "--ergebnis", str(target)], cwd=str(FAKE_DIR), env=env, capture_output=True, timeout=60)
    doc = json.loads(target.read_text(encoding="utf-8"))
    got = {folder: next(i["status"] for i in doc["files"] if Path(i["path"]) == path)
           for folder, path in fake.files.items()}
    assert {f for f, s in got.items() if s == "ausgeschlossen"} == EXCLUDED[OWNER], got


def test_the_old_autocue_keeps_its_rule(fake, monkeypatch):
    """Das alte autocue (Altordner auf STUDIOPC) bleibt, wie es war."""
    monkeypatch.setenv("FAKE_AUTOCUE_OLD", "1")
    monkeypatch.setenv("FAKE_AUTOCUE_LIBRARY", str(fake.lib))
    monkeypatch.setenv("FAKE_AUTOCUE_MACHINE", FOREIGN)
    status = bridge.status(fake.cfg, [str(fake.files["Techno/Eigenbau"])], work_dir=fake.lib.parent / "w",
                           require_enabled=False)
    assert status.data["files"][0]["state"] == "ausgeschlossen"


def test_the_app_shows_and_counts_an_owner_folder_track_on_a_foreign_computer_like_any_other(fake):
    """Die App verdrahtet keinen Ordnernamen: meldet autocue die Datei als
    bereit, ist sie eine bereite Zeile wie jede andere und zaehlt mit."""
    fake.machine(FOREIGN)
    paths = [str(fake.files["Eigenbau"]), str(fake.files["Techno"]), str(fake.files["samples"])]
    status = bridge.status(fake.cfg, paths, work_dir=fake.lib.parent / "w", require_enabled=False)
    rows = rows_mod.build_rows((), status.data["files"], str(fake.lib))
    by_genre = {row.genre: row for row in rows}
    eigenbau, techno = by_genre["Eigenbau"], by_genre["Techno"]
    assert (eigenbau.state, techno.state) == ("bereit", "bereit")
    assert rows_mod.state_badge(eigenbau.state) == rows_mod.state_badge(techno.state)
    assert rows_mod.note_text(eigenbau) == rows_mod.note_text(techno)
    assert rows_mod.ready_count(rows) == 2
    assert {os.path.normpath(p) for p in rows_mod.ready_paths(rows)} == {os.path.normpath(p) for p in paths[:2]}
    assert rows_mod.filter_counts(rows)["bereit"] == 2
    snap = view.snapshot_from_status(status, cfg=fake.cfg)
    assert snap.ready == 2
