"""autocue: learn a DJ's Serato hot cue style and propose bar-aligned cues.

Core modules:
    paths        - every filesystem location used by the project
    serato_tags  - byte-exact codec for the Serato GEOB frames (no file writes)
    grid         - beat grid math (beat index <-> seconds, bars)
    library      - library scan and the track index in data/index.jsonl
    tagwrite     - the only module that writes audio files (hot cues, with backup and restore)
    audio        - ffmpeg decode, MP3 header and timeline
    features     - bar-synchronous features and their cache
    folds        - locked test set and cross-validation folds (data/folds.json)
    dataset      - model inputs and per-bar labels with the locked-test guard
    evaluate     - the metric, out-of-fold protocol and reports
    baselines    - prior and novelty reference models
    probs        - per-bar class probabilities: the interface between models and the decoder
    decode       - decoder from probabilities to cues, cross-fitted tuning
    models       - cue probability models (autocue.models.*):
      gbm        - engineered bar features + two-stage gradient boosting
      crnn       - per-bar CNN + bidirectional GRU over the track
      structnet  - Transformer over the bars with distance / phrase biases
      endcue     - specialist for the "last 32" / "last 24" / "last 16" cues
    ensemble     - the production recipe: blend of the four model families
    predict      - the production model and cue proposals for any MP3 with a beat grid
    cli          - the command line tool (python -m autocue)
"""

__version__ = "0.1.0"
