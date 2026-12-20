"""Cue probability models (each implements autocue.probs.ProbModel plus save/load).

    gbm        - engineered bar features + two-stage gradient boosting
    crnn       - per-bar CNN + bidirectional GRU over the track
    structnet  - Transformer over the bars with distance / phrase biases
    endcue     - specialist for the "last 32" / "last 24" / "last 16" cues
"""

import os

# CPU threads of the gradient boosting models (gbm, endcue): AUTOCUE_THREADS, else
# OMP_NUM_THREADS, else 8 (the machine is shared; scikit-learn would otherwise take every core).
N_THREADS = int(os.environ.get("AUTOCUE_THREADS") or os.environ.get("OMP_NUM_THREADS") or "8")
