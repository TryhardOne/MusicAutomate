import os

# Artist-Watcher-Tracker nie in die geteilte Ablage unter dem ECHTEN
# newTracks-Ordner (music_dir-Default) — auch ohne pytest-conftest.
os.environ.setdefault("MUSICAUTOMATE_ACTIVITY_DIR", "off")
# Dasselbe fuer die geteilte Ablage des Verlaufs (core/export_history).
os.environ.setdefault("MUSICAUTOMATE_HISTORY_DIR", "off")
