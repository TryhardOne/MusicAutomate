"""Klang-Modell fuer Genre-Vorschlaege: laeuft nur als Kindprozess der App.

    python -m musicautomate.genre_sound device                 # eine JSON-Zeile: welches Geraet ein Bau nutzt
    python -m musicautomate.genre_sound build --examples X     # Bau, abgekoppelt; Zustand in status.json
    python -m musicautomate.genre_sound serve                  # Vorhersagen zeilenweise ueber stdin/stdout

Grundmodell ist MAEST (mtg-upf/discogs-maest-30s-pw-73e-ts, CC BY-NC-SA 4.0): der Nutzer laedt es
selbst, die App liefert es nicht mit. Aus zwei Ebenen des Modells entstehen Merkmale je Track; ein
kleiner Kopf (logistische Regression) lernt darauf die Genres der eigenen Library.

Dieses Modul und store.py nutzen nur die Standardbibliothek: die App liest Zustand und Ablage, ohne
numpy oder torch zu laden. Alles Schwere steckt in den uebrigen Modulen und laeuft nur im Kindprozess.
"""

from typing import NamedTuple


class ModelFile(NamedTuple):
    name: str
    size: int
    sha256: str


MODEL_REPO = "mtg-upf/discogs-maest-30s-pw-73e-ts"
MODEL_REVISION = "538a6779fb4584fa9d5cdaf1f3092511b4c9506f"
MODEL_LICENSE = "CC BY-NC-SA 4.0"
# Feste Revision mit Pruefsummen: nur genau diese Dateien werden geladen, fremder Code nie.
MODEL_FILES = (
    ModelFile("config.json", 27632, "d2ef79304345f799fc1ed4bfdf478549583d22a275f6ee1520e3802c85d37a59"),
    ModelFile("model.safetensors", 347461216, "5a0ee4d0a990b5f01ff2fce35da92693436e9085d2ce1da2ccac843d308675b2"),
)
DOWNLOAD_BYTES = sum(f.size for f in MODEL_FILES)

SAMPLE_RATE = 16000
WINDOW_S = 30.0
CENTERS = (0.35, 0.5, 0.65)  # drei Fenster um diese Anteile der Laenge
LAYERS = (7, 12)  # Ebenen des Modells (hidden_states, 0 = Patch-Einbettung); gemessen am besten
FEATURE_DIM = len(LAYERS) * 3 * 768  # je Ebene CLS, DIST und Mittel der uebrigen Token

EXAMPLES_FORMAT = "musicautomate-genre-examples/1"
