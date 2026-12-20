"""Unterstuetzte Audio-Formate — EINE Quelle fuer alle Endungslisten.

Frueher stand {mp3, flac, wav} sechsmal inhaltsgleich im Code (Genre-Modul,
Exporter, Library-Index, Cover-Modul + Cover-Page, Verzeichniswaechter); als
AIFF dazukam (21.11.2026: AIFF-Dateien in newTracks wurden weder erkannt
noch konvertiert), haette jede Kopie einzeln nachgezogen werden
muessen. Die Konstanten sind Tupel, damit sie direkt in str.endswith passen;
wer ein set braucht, baut es sich (set(AUDIO_EXTENSIONS)).

Leaf-Modul: beim Import NUR stdlib — main_window holt die Liste von hier,
und der Start darf mutagen erst bei Bedarf laden (test_startup_warmup).
"""

from __future__ import annotations

import os

# Alles, was die App als Track erkennt (Dateilisten, Scans, Waechter).
AUDIO_EXTENSIONS = (".mp3", ".flac", ".wav", ".aiff", ".aif")

# Was das Cover-Modul nach MP3 320 kbit konvertiert.
CONVERT_TO_MP3_EXTENSIONS = (".flac", ".wav", ".aiff", ".aif")

# Container mit ID3 als Chunk IM Container (RIFF bzw. FORM/AIFF) — gelesen
# und geschrieben ueber open_id3_chunk_file(...).tags, nie per ID3(pfad).
ID3_CHUNK_EXTENSIONS = (".wav", ".aiff", ".aif")


def open_id3_chunk_file(path):
    """mutagen-Objekt fuer einen ID3-Chunk-Container: WAVE fuer .wav, AIFF
    fuer .aiff/.aif. Beide haben dieselbe Schnittstelle (tags None ohne
    Chunk, add_tags(), save(v2_version=3)). ValueError bei anderer Endung —
    WAVE() auf einer AIFF wuerde InvalidChunk werfen."""
    ext = os.path.splitext(str(path))[1].lower()
    if ext == ".wav":
        import mutagen.wave
        return mutagen.wave.WAVE(str(path))
    if ext in (".aiff", ".aif"):
        import mutagen.aiff
        return mutagen.aiff.AIFF(str(path))
    raise ValueError(f"kein ID3-Chunk-Container: {ext or path!r}")
