"""One function decides the genre folder of a file (stage "fein" F6.6).

Occasion: for Techno/Eigenbau/x.mp3 status said "bereit" but vorschlag "ausgeschlossen". A run of the real
autocue (04.12.2026, both commands with the SAME library, the F2 tree inside and outside it) showed
no difference inside the library: status, vorschlag and the training selection all take the first folder under
the root. Outside the library status says "ausserhalb" and so does vorschlag in the app's runs (--ergebnis /
--herkunft musicautomate); only a plain command-line vorschlag takes the folder that holds the file there
(predict.scan_file), so a vorschlag called without the same library differs. Intent: status and vorschlag
ask ONE function (library.genre_folder_of), so they cannot drift apart.
"""

from pathlib import Path

import pytest

from autocue import library, predict, state
from autocue.commands import status as status_cmd

TREE = ("samples", "Eigenbau", "eigenbau", "Eigen Bau", "Eigen-Bau", "Eigenbau Remixes", "Techno",
        "Techno/Eigenbau", "Techno/samples", "samples/unter")
FIRST = {"samples": "samples", "Eigenbau": "Eigenbau", "eigenbau": "eigenbau", "Eigen Bau": "Eigen Bau",
         "Eigen-Bau": "Eigen-Bau", "Eigenbau Remixes": "Eigenbau Remixes", "Techno": "Techno",
         "Techno/Eigenbau": "Techno", "Techno/samples": "Techno", "samples/unter": "samples"}
HOLDING = {folder: folder.split("/")[-1] for folder in TREE}


def test_inside_the_library_the_first_folder_under_the_root_counts(tmp_path):
    root = tmp_path / "samples" / "Musik"  # folders above the root never count
    for folder in TREE:
        assert library.genre_folder_of(root.joinpath(*folder.split("/"), "x.mp3"), root) == FIRST[folder]
    assert library.genre_folder_of(root / "x.mp3", root) == ""  # directly in the root: none


def test_outside_the_library_the_folder_holding_the_file_counts(tmp_path):
    root, outside = tmp_path / "Musik", tmp_path / "aussen"
    for folder in TREE:
        path = outside.joinpath(*folder.split("/"), "x.mp3")
        assert library.genre_folder_of(path, root) == HOLDING[folder]
        assert library.genre_folder_of(path, None) == HOLDING[folder]


@pytest.mark.parametrize("machine", ["STUDIOPC", "DJ-LAPTOP"])
def test_the_function_gives_what_vorschlag_scans(tmp_path, monkeypatch, machine):
    """predict.scan_file (vorschlag) puts the same folder into the record, inside and outside the library."""
    monkeypatch.setattr(state, "machine_name", lambda: machine)
    root, outside = tmp_path / "Musik", tmp_path / "aussen"
    for base in (root, outside):
        for folder in TREE:
            path = base.joinpath(*folder.split("/"), "x.mp3")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
            record = predict.scan_file(path, root)
            assert record.genre_folder == library.genre_folder_of(path, root), path


def test_status_asks_the_same_function(monkeypatch, tmp_path):
    asked = []
    original = library.genre_folder_of

    def spy(path, root):
        asked.append(Path(path))
        return original(path, root)

    monkeypatch.setattr(status_cmd, "genre_folder_of", spy)
    path = tmp_path / "Musik" / "Techno" / "Eigenbau" / "x.mp3"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    from autocue.audio_identity import DigestCache
    from autocue.ledger import Ledger
    from autocue.scancache import ScanCache
    root = tmp_path / "Musik"
    lookup = status_cmd.Lookup(Ledger(), ScanCache(library_root=root), DigestCache(), root=root, model_version=None,
                               outcome=None)
    status_cmd.file_state(path, lookup)
    assert asked == [path]
