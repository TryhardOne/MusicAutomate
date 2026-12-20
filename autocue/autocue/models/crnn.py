"""CRNN cue model: a small CNN per bar, position embeddings and a bidirectional GRU over the track.

    model = CrnnModel()                    # CrnnConfig() is the best CV configuration
    model.fit(train)                       # TrackData of the training folds
    p = model.predict_proba(track)         # [n_bars, 4] marginals (autocue.probs)
    model.save(path); CrnnModel.load(path)

INPUT PER BAR (track_arrays)
- picture [2, 16, 32]: mel_mean and mel_max in dB minus the track's median per mel band,
  divided by the track's spread (masters differ a lot in level and dynamics);
- flux [16, 3] divided by the track's mean per band, log-compressed;
- position, computed on the whole track (no cropping): bars from the first grid marker and
  to the end of the track, relative position, number of bars, tempo; bar index mod 4 / 8 /
  16 / 32 and the genre cluster enter as embeddings.

NETWORK
conv encoder per bar -> concatenated with flux and position embeddings -> bidirectional GRU
over the whole track (its receptive field is the whole track, which the "last N" cues need)
-> per bar softmax over no cue / unnamed / last32 / last24 / last16. The four cue columns are
the marginals of autocue.probs.

TRAINING
Member m of the ensemble early-stops on inner fold m of the training tracks (TrackData.fold
gives four inner folds) and trains on the other three; predict_proba averages the members.
Nothing is shared between fits: every statistic is per track or learned inside fit().
Whole tracks are batched padded and masked; AdamW with a one-cycle schedule; augmentation per
track keeps the bar structure intact (dynamics scale, spectral tilt, mel band mask, noise).
On cuda every training / validation batch is filled with empty rows up to batch_bars, so that
cuDNN sees few shapes; on the CPU the empty rows only cost GRU time and memory, so batches are
not filled there (fill_bars). Two parts of training draw random numbers per row of the filled
batch: the augmentation (one draw per row and parameter) and the dropout between GRU layers
(a mask over the filled tensor). Unfilled batches make exactly the same draws (padded_rows), so
both ways follow the same random sequence and differ only by float rounding of the GRU over a
different number of rows.
fit() takes an optional callback (autocue.fitcontrol): one EpochDone per finished epoch of a
member; it stops the fit by raising TrainingStopped. If the card runs out of memory (any of the
forms in autocue.device.card_out_of_memory; other errors propagate), the whole component is
fitted once more on the CPU (fallback holds the message, with the short reason of
autocue.fitcontrol.short_reason); the callback gets one ComponentRestart with it before that
attempt starts. If the card runs out of memory in predict_proba (same recognition), the component
moves to the CPU once and computes this and every later prediction there, nothing is refitted
(moved holds the event; on_moved is called with it). predict_proba has no bf16 autocast (only
the training and _val_loss have it): on either device it computes in float32; how far the card's
kernels round differently from the CPU's is not measured here.

REPRODUCIBILITY
Inference is deterministic (save -> load gives identical probabilities). Training on CUDA is
not, even with the same seed in the same process (bf16 autocast, atomic-add backward
passes; the first fit of a process differs most): a same-seed refit of one 30-epoch member
moved the fold-0 exact F1 by 0.0015 (0.7456 / 0.7441). CRNN differences below about 0.003
are therefore within run-to-run noise (for example crnn_cw1_e50 against crnn_m0, -0.0029).

The CLI runs run_cv_probs + decode_cv for CrnnConfig() (changed by --set), saves the model of
every fold as experiments/<name>/models/fold<f>.pt and logs to data/logs/<name>.log. Folds of
one experiment can be split over several processes; the one that completes the last fold
decodes and scores.

    python -m autocue.models.crnn [--name NAME] [--folds 0 1 2 3 4] [--neu] [--set key=value ...]
"""

import argparse
import copy
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

import numpy as np
import torch
from numpy.typing import NDArray
from torch import nn

from autocue.dataset import N_FLUX_BANDS, N_MELS, STEPS_PER_BAR, Dataset, TrackData, TrackInput
from autocue.decode import decode_cv
from autocue.device import card_out_of_memory
from autocue.evaluate import summary_text
from autocue.fitcontrol import ComponentMoved, ComponentRestart, EpochDone, ProgressCallback, short_reason, whole_text
from autocue.folds import CV_FOLDS
from autocue.paths import EXPERIMENTS_DIR, LOGS_DIR
from autocue.probs import N_PROB_CLASSES, probs_path, run_cv_probs

CLUSTERS = ("techno", "hardcore", "house", "dance", "other")
MODS = (4, 8, 16, 32)
N_OUT = 1 + N_PROB_CLASSES  # 0 = no cue, 1 + class id otherwise
N_POS = 10  # position columns of track_arrays; the last two only with CrnnConfig.loud_pos
N_POS_GRID = 8
LOUD_DB = 12.0  # a bar is loud when it is at most this far below the track's median bar level
PICTURE_CLIP = 5.0
AUX_RADIUS = 2  # auxiliary target: a cue within this many bars
CHECKPOINT_VERSION = 1
STEP_QUANTUM = 64  # padded sequence lengths are multiples of this
GPU_MEMORY_FRACTION = 0.25  # the CLI stays below 8 GB of a 32 GB card


@dataclass(frozen=True)
class CrnnConfig:
    channels: tuple[int, ...] = (16, 32, 64)  # conv blocks of the bar encoder (each halves both axes)
    bar_dim: int = 64
    model_dim: int = 96
    hidden: int = 64  # GRU units per direction
    layers: int = 2
    dropout: float = 0.3
    use_flux: bool = True
    use_pos: bool = True
    loud_pos: bool = False  # bars from the first / to the last loud bar as position features
    use_gru: bool = True
    cue_weight: float = 2.0  # cross-entropy weight of the four cue classes (no cue = 1)
    aux_weight: float = 0.0  # weight of the auxiliary "cue within AUX_RADIUS bars" loss
    augment: bool = True
    lr: float = 3e-3
    weight_decay: float = 0.05
    epochs: int = 50
    batch_bars: int = 16000  # padded bars per batch
    members: int = 3  # ensemble members, each with its own inner validation fold


def fill_bars(config: CrnnConfig, device: torch.device) -> int:
    """Bars a training / validation batch is filled to: config.batch_bars on cuda, 0 elsewhere.

    Measured on a test machine without a graphics card, 4 tracks of 160 bars per step:
    with torch's default threads and heavy other load 22.2 s filled against 0.8 s unfilled;
    04.12.2026 with 4 torch threads and less other load a median of 0.66-0.90 s filled
    against 0.49-0.67 s unfilled (and about 0.25 GB less memory).
    """
    return config.batch_bars if device.type == "cuda" else 0


@dataclass(frozen=True)
class TrackArrays:
    """Network input of one track (see module docstring)."""

    pictures: NDArray[np.float16]  # [n, 2, 16, 32]
    flux: NDArray[np.float16]  # [n, 48]
    position: NDArray[np.float32]  # [n, N_POS]
    mods: NDArray[np.int64]  # [n, len(MODS)]
    cluster: int

    @property
    def n_bars(self) -> int:
        return len(self.pictures)


def track_arrays(track: TrackInput) -> TrackArrays:
    feats = track.features
    if feats is None:
        raise ValueError(f"{track.track_id}: keine Features im Cache, keine Vorhersage möglich")
    pictures = np.stack([_normalise_db(feats.mel_mean), _normalise_db(feats.mel_max)], axis=1)
    flux = feats.flux.astype(np.float32)
    flux = np.log1p(flux / (flux.mean(axis=(0, 1), keepdims=True) + 1e-3)).reshape(len(flux), -1)
    mods = np.stack([np.mod(track.bar_index, m) for m in MODS], axis=1).astype(np.int64)
    cluster = CLUSTERS.index(track.genre_cluster) if track.genre_cluster in CLUSTERS else CLUSTERS.index("other")
    return TrackArrays(pictures, flux.astype(np.float16), _position(track, feats.mel_mean), mods, cluster)


def _normalise_db(x: NDArray[np.float16]) -> NDArray[np.float16]:
    x = x.astype(np.float32)
    x = x - np.median(x, axis=(0, 1), keepdims=True)
    spread = np.std(np.clip(x, -40.0, 40.0)) + 1e-3
    return np.clip(x / spread, -PICTURE_CLIP, PICTURE_CLIP).astype(np.float16)


def _position(track: TrackInput, mel_mean: NDArray[np.float16]) -> NDArray[np.float32]:
    n = track.n_bars
    rows = np.arange(n, dtype=np.float64)
    bars = track.bar_index.astype(np.float64)
    to_end = n - 1 - rows
    tempo = 240.0 / float(np.median(np.diff(track.bar_time))) if n > 1 else track.grid.bpm
    cols = [
        bars / 64.0,
        to_end / 64.0,
        rows / max(n - 1, 1),
        np.log1p(np.maximum(bars, 0.0)) / 4.0,
        np.log1p(to_end) / 4.0,
        (bars < 0).astype(np.float64),
        np.full(n, n / 256.0),
        np.full(n, (tempo - 140.0) / 40.0),
    ]
    level = 10.0 * np.log10(np.mean(10.0 ** (mel_mean.astype(np.float64) / 10.0), axis=(1, 2)) + 1e-10)
    loud = np.flatnonzero(level >= np.median(level) - LOUD_DB)
    cols += [(rows - loud[0]) / 64.0, (loud[-1] - rows) / 64.0]
    return np.stack(cols, axis=1).astype(np.float32)


def track_targets(track: TrackData) -> tuple[NDArray[np.int64], NDArray[np.float32]]:
    """Class per bar (0 no cue, 1 + class id) and the auxiliary "cue nearby" target."""
    y = np.where(track.y_cue == 1, 1 + track.y_name.astype(np.int64), 0)
    near = np.convolve(track.y_cue.astype(np.float32), np.ones(2 * AUX_RADIUS + 1, dtype=np.float32), mode="same")
    return y, (near > 0).astype(np.float32)


# ---------------------------------------------------------------- network


class _Net(nn.Module):
    def __init__(self, cfg: CrnnConfig) -> None:
        super().__init__()
        self.cfg = cfg
        blocks: list[nn.Module] = []
        c_in = 2
        for c in cfg.channels:
            blocks += [nn.Conv2d(c_in, c, 3, padding=1, bias=False), nn.BatchNorm2d(c), nn.GELU(), nn.MaxPool2d(2)]
            c_in = c
        k = len(cfg.channels)
        flat = c_in * (STEPS_PER_BAR >> k) * (N_MELS >> k)
        self.cnn = nn.Sequential(*blocks, nn.Flatten(), nn.Dropout(cfg.dropout), nn.Linear(flat, cfg.bar_dim), nn.GELU())
        in_dim = cfg.bar_dim
        if cfg.use_flux:
            self.flux = nn.Linear(STEPS_PER_BAR * N_FLUX_BANDS, 16)
            in_dim += 16
        if cfg.use_pos:
            self.n_pos = N_POS if cfg.loud_pos else N_POS_GRID
            self.pos = nn.Linear(self.n_pos, 16)
            self.mods = nn.ModuleList(nn.Embedding(m, 8) for m in MODS)
            self.cluster = nn.Embedding(len(CLUSTERS), 8)
            in_dim += 16 + 8 * len(MODS) + 8
        self.proj = nn.Sequential(nn.Linear(in_dim, cfg.model_dim), nn.GELU(), nn.Dropout(cfg.dropout))
        out_dim = cfg.model_dim
        if cfg.use_gru:
            self.gru = _BiGru(cfg.model_dim, cfg.hidden, cfg.layers, cfg.dropout)
            out_dim = 2 * cfg.hidden
        self.drop = nn.Dropout(cfg.dropout)
        self.head = nn.Linear(out_dim, N_OUT)
        self.aux = nn.Linear(out_dim, 1)

    def forward(self, batch: dict[str, torch.Tensor], rows: int | None = None) -> tuple[torch.Tensor, torch.Tensor]:
        """Logits [N, N_OUT] and auxiliary logits [N] for the N valid bars of the batch (track-major order).

        rows: the row count of the filled batch when the batch is not filled (see _BiGru).
        """
        parts = [self.cnn(batch["pictures"].float())]
        if self.cfg.use_flux:
            parts.append(self.flux(batch["flux"].float()))
        if self.cfg.use_pos:
            parts.append(self.pos(batch["position"][:, : self.n_pos]))
            parts += [emb(batch["mods"][:, i]) for i, emb in enumerate(self.mods)]
            parts.append(self.cluster(batch["cluster"]))
        h = self.proj(torch.cat(parts, dim=1))
        if self.cfg.use_gru:
            mask = batch["mask"]
            padded = h.new_zeros(*mask.shape, h.shape[1])
            padded[mask] = h
            with torch.autocast(padded.device.type, enabled=False):
                h = self.gru(padded.float(), batch["lengths"].to(padded.device), rows)[mask]
        h = self.drop(h)
        return self.head(h), self.aux(h).squeeze(1)


class _BiGru(nn.Module):
    """Bidirectional GRU on right-padded sequences.

    The backward direction runs over each sequence reversed within its own length, so padding
    never enters a valid state; cuDNN's packed-sequence path is about 40 times slower.
    With rows larger than the batch, the dropout between layers takes its mask from a tensor of
    that many rows: the same random numbers as for the filled batch, the first rows' mask.
    """

    def __init__(self, dim: int, hidden: int, layers: int, dropout: float) -> None:
        super().__init__()
        sizes = [dim] + [2 * hidden] * (layers - 1)
        self.fwd = nn.ModuleList(nn.GRU(d, hidden, batch_first=True) for d in sizes)
        self.bwd = nn.ModuleList(nn.GRU(d, hidden, batch_first=True) for d in sizes)
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor, lengths: torch.Tensor, rows: int | None = None) -> torch.Tensor:
        steps = torch.arange(x.shape[1], device=x.device)[None, :]
        reverse = torch.where(steps < lengths[:, None], lengths[:, None] - 1 - steps, steps)[:, :, None]
        for i, (fwd, bwd) in enumerate(zip(self.fwd, self.bwd)):
            if i:
                x = self._dropout(x, rows)
            out_fwd, _ = fwd(x)
            out_bwd, _ = bwd(torch.gather(x, 1, reverse.expand(-1, -1, x.shape[2])))
            out_bwd = torch.gather(out_bwd, 1, reverse.expand(-1, -1, out_bwd.shape[2]))
            x = torch.cat([out_fwd, out_bwd], dim=2)
        return x

    def _dropout(self, x: torch.Tensor, rows: int | None) -> torch.Tensor:
        if rows is not None and rows > len(x):
            return x * self.drop(x.new_ones(rows, *x.shape[1:]))[: len(x)]
        return self.drop(x)


# ---------------------------------------------------------------- batches


class _Store:
    """All bars of a list of tracks as flat tensors on one device; batches are track subsets."""

    def __init__(
        self,
        arrays: Sequence[TrackArrays],
        device: torch.device,
        targets: Sequence[tuple[NDArray[np.int64], NDArray[np.float32]]] | None = None,
    ) -> None:
        lengths = np.array([a.n_bars for a in arrays], dtype=np.int64)
        self.lengths = lengths
        self.offsets = np.concatenate(([0], np.cumsum(lengths)))
        self.device = device

        def cat(name: str) -> torch.Tensor:
            return torch.from_numpy(np.concatenate([getattr(a, name) for a in arrays])).to(device)

        self.data = {name: cat(name) for name in ("pictures", "flux", "position", "mods")}
        self.data["cluster"] = torch.from_numpy(np.repeat([a.cluster for a in arrays], lengths)).to(device)
        if targets is not None:
            self.data["y"] = torch.from_numpy(np.concatenate([t[0] for t in targets])).to(device)
            self.data["near"] = torch.from_numpy(np.concatenate([t[1] for t in targets])).to(device)

    def batch(self, tracks: Sequence[int], fill_bars: int = 0) -> dict[str, torch.Tensor]:
        """Flat bars of tracks plus a [rows, steps] mask; steps are rounded up to STEP_QUANTUM and
        rows filled with empty sequences up to fill_bars // steps, so that cuDNN sees few shapes."""
        rows = np.concatenate([np.arange(self.offsets[t], self.offsets[t + 1]) for t in tracks])
        index = torch.from_numpy(rows).to(self.device)
        out = {name: tensor[index] for name, tensor in self.data.items()}
        lengths = self.lengths[list(tracks)]
        steps = _round_up(int(lengths.max()))
        padded = np.zeros(self.padded_rows(tracks, fill_bars), dtype=np.int64)
        padded[: len(tracks)] = lengths
        out["lengths"] = torch.from_numpy(padded).to(self.device)
        out["mask"] = torch.arange(steps, device=self.device)[None, :] < out["lengths"][:, None]
        out["track_of_bar"] = torch.repeat_interleave(torch.arange(len(tracks)), torch.from_numpy(lengths)).to(self.device)
        return out

    def padded_rows(self, tracks: Sequence[int], fill_bars: int) -> int:
        """Rows of batch(tracks, fill_bars): the tracks plus the empty rows that fill it."""
        return max(len(tracks), fill_bars // _round_up(int(self.lengths[list(tracks)].max())))

    def batches(self, tracks: Sequence[int], batch_bars: int, rng: np.random.Generator | None) -> list[list[int]]:
        """Tracks grouped by (jittered) length so that a batch pads to at most batch_bars bars."""
        tracks = np.asarray(tracks)
        key = self.lengths[tracks] * (rng.uniform(0.85, 1.15, len(tracks)) if rng is not None else 1.0)
        groups: list[list[int]] = []
        current: list[int] = []
        longest = 0
        for t in tracks[np.argsort(key, kind="stable")].tolist():
            steps = max(longest, _round_up(int(self.lengths[t])))
            if current and steps * (len(current) + 1) > batch_bars:
                groups.append(current)
                current, steps = [], _round_up(int(self.lengths[t]))
            current.append(t)
            longest = steps
        if current:
            groups.append(current)
        if rng is not None:
            rng.shuffle(groups)
        return groups


def _round_up(n: int) -> int:
    return -(-n // STEP_QUANTUM) * STEP_QUANTUM


def _augment(batch: dict[str, torch.Tensor], gen: torch.Generator, rows: int | None = None) -> None:
    """Per-track dynamics scale, spectral tilt, a masked mel band range and noise (in place).

    Draws one number per row of the batch and parameter; rows gives the row count of the filled
    batch when the batch is not filled, so that the draws stay the same.
    """
    pictures = batch["pictures"].float()
    n_tracks = rows if rows is not None else len(batch["lengths"])
    dev = pictures.device

    def uniform(lo: float, hi: float) -> torch.Tensor:
        return lo + (hi - lo) * torch.rand(n_tracks, generator=gen, device=dev)

    tob = batch["track_of_bar"]
    bands = torch.linspace(-1.0, 1.0, N_MELS, device=dev)
    scale, tilt = uniform(0.8, 1.25)[tob], uniform(-0.4, 0.4)[tob]
    start = uniform(0.0, N_MELS).long()
    width = uniform(0.0, 6.0).long() * (uniform(0.0, 1.0) < 0.5).long()
    band_ids = torch.arange(N_MELS, device=dev)
    masked = ((band_ids[None, :] >= start[:, None]) & (band_ids[None, :] < (start + width)[:, None]))[tob]
    pictures = pictures * scale[:, None, None, None] + tilt[:, None, None, None] * bands
    pictures = pictures + 0.05 * torch.randn(pictures.shape, generator=gen, device=dev)
    batch["pictures"] = pictures.masked_fill(masked[:, None, None, :], 0.0)


# ---------------------------------------------------------------- model


class CrnnModel:
    """autocue.probs.ProbModel: CNN bar encoder + BiGRU (see module docstring)."""

    def __init__(self, config: CrnnConfig = CrnnConfig(), seed: int = 0) -> None:
        self.config = config
        self.seed = seed
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.nets: list[_Net] = []
        self.history: list[dict] = []  # per member: best epoch and validation loss
        self.log: Callable[[str], None] = lambda _: None
        self.fallback: str | None = None  # set when CUDA ran out of memory and the fit ran on the CPU
        self.moved: ComponentMoved | None = None  # set when CUDA ran out of memory in predict_proba
        self.on_moved: Callable[[ComponentMoved], None] | None = None

    def fit(self, train: Sequence[TrackData], progress: ProgressCallback | None = None) -> None:
        self.fallback = None
        try:
            self._fit_on_device(train, progress)
            return
        except RuntimeError as exc:
            if self.device.type != "cuda" or not card_out_of_memory(exc):
                raise
            reason, cause = short_reason(exc), whole_text(exc)
        # outside the except block: the traceback no longer holds the tensors on the card
        self.device = torch.device("cpu")
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        self.fallback = f"crnn: Grafikspeicher reicht nicht ({reason}); die Komponente wurde einmal auf der CPU gerechnet"
        self.log(self.fallback)
        if progress is not None:
            progress(ComponentRestart("crnn", self.fallback, cause))
        self._fit_on_device(train, progress)

    def _fit_on_device(self, train: Sequence[TrackData], progress: ProgressCallback | None) -> None:
        self.nets, self.history = [], []
        arrays = [track_arrays(t.input) for t in train]
        store = _Store(arrays, self.device, [track_targets(t) for t in train])
        folds = np.array([t.fold for t in train])
        inner = sorted(set(folds.tolist()))
        nets, history = [], []
        for m in range(self.config.members):
            val_fold = inner[m % len(inner)]
            if len(inner) > 1:
                fit_ids, val_ids = np.flatnonzero(folds != val_fold), np.flatnonzero(folds == val_fold)
            else:  # a single fold: no inner validation, the last epoch is kept
                fit_ids, val_ids = np.arange(len(train)), np.arange(0)
            net, info = self._fit_member(store, fit_ids, val_ids, self.seed * 1000 + m, m + 1, progress)
            nets.append(net)
            history.append(info | {"val_fold": int(val_fold)})
            self.log(
                f"  Mitglied {m + 1}/{self.config.members}: bestes Epoch {info['best_epoch']} von {self.config.epochs},"
                f" Validierungs-Loss {info['val_loss']:.4f}, {info['seconds']:.0f} s"
            )
        self.nets, self.history = nets, history  # only a complete fit: a stopped one leaves no model

    def _fit_member(
        self,
        store: _Store,
        fit_ids: NDArray[np.int64],
        val_ids: NDArray[np.int64],
        seed: int,
        member: int = 1,
        progress: ProgressCallback | None = None,
    ) -> tuple[_Net, dict]:
        cfg = self.config
        fill = fill_bars(cfg, self.device)
        torch.manual_seed(seed)
        rng = np.random.default_rng(seed)
        gen = torch.Generator(self.device).manual_seed(seed)
        net = _Net(cfg).to(self.device)
        opt = torch.optim.AdamW(net.parameters(), lr=cfg.lr, weight_decay=cfg.weight_decay)
        epochs = [store.batches(fit_ids, cfg.batch_bars, rng) for _ in range(cfg.epochs)]
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=cfg.lr, total_steps=sum(map(len, epochs)), pct_start=0.2)
        weight = torch.tensor([1.0] + [cfg.cue_weight] * N_PROB_CLASSES, device=self.device)
        val_batches = store.batches(val_ids, cfg.batch_bars, None)
        best = (float("inf"), 0, None)
        t0 = time.time()
        for epoch, epoch_batches in enumerate(epochs, start=1):
            net.train()
            for tracks in epoch_batches:
                batch = store.batch(tracks, fill)
                rows = store.padded_rows(tracks, cfg.batch_bars)  # the random draws of a filled batch
                if cfg.augment:
                    _augment(batch, gen, rows)
                with torch.autocast(self.device.type, dtype=torch.bfloat16, enabled=self.device.type == "cuda"):
                    logits, aux = net(batch, rows)
                loss = nn.functional.cross_entropy(logits.float(), batch["y"], weight=weight)
                if cfg.aux_weight:
                    loss = loss + cfg.aux_weight * nn.functional.binary_cross_entropy_with_logits(aux.float(), batch["near"])
                opt.zero_grad(set_to_none=True)
                loss.backward()
                nn.utils.clip_grad_norm_(net.parameters(), 1.0)
                opt.step()
                sched.step()
            if len(val_ids):
                val_loss = self._val_loss(net, store, val_batches, fill)
                if val_loss < best[0]:
                    best = (val_loss, epoch, copy.deepcopy(net.state_dict()))
            if progress is not None:
                progress(EpochDone("crnn", member, cfg.members, epoch, cfg.epochs))
        if best[2] is None:  # no inner validation tracks: keep the last epoch
            best = (float("nan"), cfg.epochs, copy.deepcopy(net.state_dict()))
        net.load_state_dict(best[2])
        net.eval()
        return net, {"best_epoch": best[1], "val_loss": best[0], "seconds": time.time() - t0}

    @torch.no_grad()
    def _val_loss(self, net: _Net, store: _Store, batches: list[list[int]], fill: int) -> float:
        """Unweighted cross entropy per bar of the inner validation tracks (selects the epoch)."""
        net.eval()
        total, count = 0.0, 0
        for tracks in batches:
            batch = store.batch(tracks, fill)
            with torch.autocast(self.device.type, dtype=torch.bfloat16, enabled=self.device.type == "cuda"):
                logits, _ = net(batch)
            total += float(nn.functional.cross_entropy(logits.float(), batch["y"], reduction="sum"))
            count += len(batch["y"])
        return total / max(count, 1)

    def predict_proba(self, track: TrackInput) -> NDArray[np.float32]:
        if not self.nets:
            raise RuntimeError("CrnnModel ist nicht trainiert: erst fit() oder load()")
        try:
            return self._predict_on_device(track)
        except RuntimeError as exc:
            if self.device.type != "cuda" or not card_out_of_memory(exc):
                raise
            reason, cause = short_reason(exc), whole_text(exc)
        # outside the except block: the traceback no longer holds the tensors on the card
        self.device = torch.device("cpu")
        self.nets = [net.to(self.device) for net in self.nets]
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        self.moved = ComponentMoved("crnn", f"crnn: Grafikspeicher reichte bei der Bewertung nicht ({reason}); die "
                                    "Komponente hat ab da auf der CPU gerechnet", cause)
        self.log(self.moved.note)
        if self.on_moved is not None:
            self.on_moved(self.moved)
        return self._predict_on_device(track)

    @torch.no_grad()
    def _predict_on_device(self, track: TrackInput) -> NDArray[np.float32]:
        batch = _Store([track_arrays(track)], self.device).batch([0])
        probs = torch.zeros(track.n_bars, N_OUT, device=self.device)
        for net in self.nets:
            logits, _ = net(batch)
            probs += torch.softmax(logits.float(), dim=1)
        return (probs[:, 1:] / len(self.nets)).cpu().numpy().astype(np.float32)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "version": CHECKPOINT_VERSION,
            "config": asdict(self.config),
            "seed": self.seed,
            "history": self.history,
            "members": [{k: v.cpu() for k, v in net.state_dict().items()} for net in self.nets],
        }
        torch.save(state, path)

    @classmethod
    def load(cls, path: Path) -> "CrnnModel":
        state = torch.load(Path(path), map_location="cpu", weights_only=True)
        if state["version"] != CHECKPOINT_VERSION:
            raise ValueError(f"{path}: Modellversion {state['version']} wird nicht unterstützt")
        model = cls(_config_from_dict(state["config"]), state["seed"])
        model.history = state["history"]
        for weights in state["members"]:
            net = _Net(model.config)
            net.load_state_dict(weights)
            model.nets.append(net.to(model.device).eval())
        return model


def _config_from_dict(values: dict) -> CrnnConfig:
    return CrnnConfig(**{k: tuple(v) if isinstance(v, list) else v for k, v in values.items()})


def parse_overrides(items: Sequence[str], base: CrnnConfig = CrnnConfig()) -> CrnnConfig:
    """key=value pairs (e.g. "hidden=96", "channels=16,32", "use_gru=false") applied to base."""
    types = {f.name: type(getattr(base, f.name)) for f in fields(base)}
    changes = {}
    for item in items:
        key, sep, raw = item.partition("=")
        if not sep or key not in types:
            raise ValueError(f"unbekannte Einstellung {item!r}; erlaubt: {', '.join(types)}")
        kind = types[key]
        if kind is bool:
            changes[key] = raw.lower() in ("1", "true", "ja", "yes")
        elif kind is tuple:
            changes[key] = tuple(int(v) for v in raw.split(","))
        else:
            changes[key] = kind(raw)
    return replace(base, **changes)


# ---------------------------------------------------------------- CLI


def model_path(name: str, fold: int, out_dir: Path = EXPERIMENTS_DIR) -> Path:
    """experiments/<name>/models/fold<f>.pt: the model the CLI fitted for held-out fold f."""
    return Path(out_dir) / name / "models" / f"fold{fold}.pt"


class _FoldModel:
    """A CrnnModel that saves itself right after fit() (for later inspection and ensembles)."""

    def __init__(self, model: CrnnModel, path: Path) -> None:
        self.model, self.path = model, path

    def fit(self, train: Sequence[TrackData]) -> None:
        self.model.fit(train)
        self.model.save(self.path)

    def predict_proba(self, track: TrackInput) -> NDArray[np.float32]:
        return self.model.predict_proba(track)


def _logger(path: Path) -> Callable[[str], None]:
    path.parent.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        print(message, flush=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(message + "\n")

    return log


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CRNN-Cue-Modell über die Kreuzvalidierung trainieren und auswerten.")
    parser.add_argument("--name", default="crnn", help="Experimentname unter experiments/ (Standard: crnn)")
    parser.add_argument("--folds", type=int, nargs="+", default=list(CV_FOLDS), help="nur diese CV-Folds rechnen")
    parser.add_argument("--neu", action="store_true", help="fertige Folds nicht übernehmen, alles neu rechnen")
    parser.add_argument("--set", nargs="*", default=[], metavar="KEY=WERT", help="Einstellungen der Konfiguration ändern")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        config = parse_overrides(args.set)
    except ValueError as err:
        parser.error(str(err))
    torch.set_num_threads(8)
    if torch.cuda.is_available():
        torch.cuda.set_per_process_memory_fraction(GPU_MEMORY_FRACTION)
    dataset = Dataset()
    log = _logger(LOGS_DIR / f"{args.name}.log")
    log(f"CRNN {args.name}: Konfiguration {asdict(config)}, Seed {args.seed}")

    def make_model(fold: int) -> _FoldModel:
        model = CrnnModel(config, args.seed)
        model.log = log
        return _FoldModel(model, model_path(args.name, fold))

    t0 = time.time()
    run_cv_probs(args.name, make_model, dataset, folds=args.folds, resume=not args.neu, log=log)
    log(f"Wahrscheinlichkeiten fertig nach {time.time() - t0:.0f} s")
    if all(probs_path(args.name, f, EXPERIMENTS_DIR).exists() for f in CV_FOLDS):
        log(summary_text(decode_cv(args.name, dataset, log=log)))
    else:
        log("Nicht alle CV-Folds vorhanden: Dekodierung und Auswertung übersprungen")


if __name__ == "__main__":
    main()
