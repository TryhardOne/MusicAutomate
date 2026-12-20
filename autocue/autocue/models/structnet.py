"""StructNet: a self-similarity Transformer over the bars of a track.

IDEA
Cue placement depends on the large-scale structure of a track (intro, drops, breakdowns,
their repetitions), which a bar-to-bar self-similarity matrix (SSM) exposes directly. The
model therefore sees each bar through three views:
1. a compact per-track-normalised descriptor: 8 mel band groups and 3 flux bands over the
   16 sixteenth-note steps, bar loudness per band group, peakiness, kick / hi-hat presence,
   multi-scale before/after loudness contrasts;
2. structure features read off the SSM (cosine similarity of the descriptors): similarity
   to the bars 1, 2, 4, 8, 16, 32 before and after, checkerboard novelty at 2..32 bars,
   best match among earlier / later bars, how often the bar's section recurs;
3. position: bars from the first grid marker and from the end, relative position, phase
   mod 4 / 8 / 16 / 32, distance to the first / last loud bar, tempo, genre cluster.
A small Transformer encoder mixes the bars of the whole track. Its attention logits carry
a learned bias per head for the bar distance (clipped), for "same phrase phase" (distance
divisible by 8, 16, 32) and for the SSM entry of the two bars, so a layer can compare a
transition with the earlier transitions of the same track ("is this the first drop?").

TRAINING
Softmax over 5 classes per bar (no cue, unnamed, last32, last24, last16) with cross
entropy; optionally a listwise term that ranks the true unnamed-cue bars of a track above
its other bars (alternate_rank: only every second seed model, so the ensemble mixes
calibrated and ranking-trained members). Input standardisation comes from the training
tracks. Each of n_seeds models early-stops on one of the folds of its training tracks
(TrackData.fold, a different one per seed); predict_proba averages their probabilities.
fit() takes an optional callback (autocue.fitcontrol): one EpochDone per finished epoch of a
seed model; it stops the fit by raising TrainingStopped. If the card runs out of memory (any of
the forms in autocue.device.card_out_of_memory; other errors propagate), the whole component is
fitted once more on the CPU, every seed model from the start (fallback holds the message, with the
short reason of autocue.fitcontrol.short_reason); the callback gets one ComponentRestart with it
before that attempt starts. If the card runs out of memory in predict_proba (same recognition), the
component moves to the CPU once and computes this and every later prediction there, nothing is
refitted (moved holds the event; on_moved is called with it).

    python -m autocue.models.structnet [--name NAME] [--folds 0 1 2 3 4] [--neu]
"""

import argparse
import copy
import math
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from numpy.typing import NDArray
from torch import nn

from autocue.dataset import N_MELS, STEPS_PER_BAR, TrackData, TrackInput, default_dataset
from autocue.decode import decode_cv
from autocue.device import card_out_of_memory
from autocue.evaluate import summary_text
from autocue.fitcontrol import ComponentMoved, ComponentRestart, EpochDone, ProgressCallback, short_reason, whole_text
from autocue.folds import CV_FOLDS
from autocue.paths import EXPERIMENTS_DIR
from autocue.probs import probs_path, run_cv_probs

GENRE_CLUSTERS = ("techno", "hardcore", "house", "dance", "other")
N_OUT = 5  # 0 no cue, 1 unnamed, 2 last32, 3 last24, 4 last16
N_GROUPS = 8  # mel band groups of the step pattern
SIM_SHIFTS = (1, 2, 4, 8, 16, 32)
NOVELTY_SCALES = (2, 4, 8, 16, 32)
CONTRAST_WIDTHS = (1, 2, 4, 8, 16)
PHASE_PERIODS = (4, 8, 16, 32)
SAME_PHASE = (8, 16, 32)
RECUR_MIN_DIST = 8  # bars: "elsewhere in the track" for the recurrence features
LOUD_MARGIN_DB = 12.0  # a bar is loud when it is at most this far below the track median
POS_SCALE = 64.0  # bars
EPS = 1e-6

type Log = Callable[[str], None]


@dataclass(frozen=True)
class StructNetConfig:
    d_model: int = 64
    n_layers: int = 2
    n_heads: int = 4
    ffn_mult: int = 2
    dropout: float = 0.2
    feat_dropout: float = 0.1
    input_noise: float = 0.1
    max_rel: int = 64  # bar distances beyond this share one bias
    ssm_bias: bool = True
    rank_weight: float = 0.0  # weight of the listwise term for unnamed cues
    alternate_rank: bool = False  # True: only the odd seed models use the listwise term
    lr: float = 2e-3
    weight_decay: float = 0.05
    batch_tracks: int = 16
    max_epochs: int = 40
    patience: int = 6
    n_seeds: int = 3


DEFAULT_CONFIG = StructNetConfig(rank_weight=0.5, alternate_rank=True, n_seeds=4)  # best CV variant (structnet_mix4)


# ---------------------------------------------------------------------------------------
# Per-track inputs (features only, no labels)


@dataclass(frozen=True)
class _Prepared:
    x: NDArray[np.float32]  # [n, n_in] raw model inputs (standardised later)
    z: NDArray[np.float32]  # [n, d_desc] unit-length SSM descriptors


# Inputs of training tracks (derived from features, grid and genre only, never labels): every
# CV fold and every seed model reuses them. Prediction reads it but does not grow it.
_PREP_CACHE: dict[tuple, _Prepared] = {}


def _cache_key(track: TrackInput) -> tuple:
    """Everything _prepare reads: track id, genre, bar grid and a feature fingerprint."""
    f = track.features
    return (
        track.track_id,
        track.genre_cluster,
        track.n_bars,
        int(track.bar_index[0]),
        float(track.bar_time.sum()),
        float(track.grid.bpm),
        float(f.mel_mean[:, 0].astype(np.float32).sum()),
        float(f.flux.astype(np.float32).sum()),
    )


def prepare(track: TrackInput, *, keep: bool = False) -> _Prepared:
    """Model inputs of one track; kept in _PREP_CACHE when keep is set (training tracks)."""
    if track.features is None:
        raise ValueError(f"{track.track_id}: keine Features im Cache, keine Vorhersage möglich")
    key = _cache_key(track)
    prepared = _PREP_CACHE.get(key)
    if prepared is None:
        prepared = _prepare(track)
        if keep:
            _PREP_CACHE[key] = prepared
    return prepared


def _prepare(track: TrackInput) -> _Prepared:
    f = track.features
    n = track.n_bars
    mel = f.mel_mean.astype(np.float32)
    mel_max = f.mel_max.astype(np.float32)
    groups = _db_groups(mel)  # [n, 16, 8]
    groups_max = _db_groups(mel_max)
    flux = np.log1p(np.maximum(f.flux.astype(np.float32), 0.0))  # [n, 16, 3]

    pattern = _band_norm(groups)
    flux_n = _band_norm(flux)
    desc = np.concatenate([pattern.reshape(n, -1), flux_n.reshape(n, -1)], axis=1)
    z = desc - desc.mean(axis=0)
    z = z / (z.std(axis=0) + 0.1)
    z = z / (np.linalg.norm(z, axis=1, keepdims=True) + EPS)
    ssm = z @ z.T

    total = 10.0 * np.log10((10.0 ** (mel / 10.0)).mean(axis=(1, 2)) + 1e-10)
    ref = np.percentile(total, 95)
    loud = (groups.mean(axis=1) - ref) / 10.0  # [n, 8]
    tot = (total - ref) / 10.0
    peak = (groups_max - groups).mean(axis=1) / 10.0
    kick = flux_n[:, 0::4, 0].mean(axis=1) - flux_n[:, :, 0].mean(axis=1)
    hihat = flux_n[:, 2::4, 2].mean(axis=1) - flux_n[:, :, 2].mean(axis=1)
    contrasts = [_contrast(s, w) for s in (tot, loud[:, 0], loud[:, 4:].mean(axis=1)) for w in CONTRAST_WIDTHS]

    cols = [desc, loud, tot[:, None], peak, kick[:, None], hihat[:, None], np.stack(contrasts, axis=1)]
    cols += [_structure(ssm), _position(track, total)]
    x = np.concatenate(cols, axis=1).astype(np.float32)
    return _Prepared(np.nan_to_num(x), z.astype(np.float32))


def _db_groups(mel: NDArray[np.float32]) -> NDArray[np.float32]:
    """[n, 16, 32] dB -> [n, 16, 8] dB of the mean power of adjacent mel band groups."""
    n = mel.shape[0]
    power = (10.0 ** (mel / 10.0)).reshape(n, STEPS_PER_BAR, N_GROUPS, N_MELS // N_GROUPS).mean(axis=3)
    return 10.0 * np.log10(power + 1e-10)


def _band_norm(x: NDArray[np.float32]) -> NDArray[np.float32]:
    """Per-track z-score of each band over all bars and steps (keeps the step pattern)."""
    med = np.median(x, axis=(0, 1), keepdims=True)
    sd = x.std(axis=(0, 1), keepdims=True)
    return (x - med) / (sd + 0.5)


def _contrast(s: NDArray[np.float32], w: int) -> NDArray[np.float32]:
    """Mean of the next w bars (from this one) minus mean of the w bars before, edge-clamped."""
    n = len(s)
    c = np.concatenate([[0.0], np.cumsum(s, dtype=np.float64)])
    idx = np.arange(n)
    hi, lo = np.minimum(idx + w, n), np.maximum(idx - w, 0)
    nxt = (c[hi] - c[idx]) / np.maximum(hi - idx, 1)
    prv = np.where(idx > lo, (c[idx] - c[lo]) / np.maximum(idx - lo, 1), s[0])
    return (nxt - prv).astype(np.float32)


def _structure(ssm: NDArray[np.float32]) -> NDArray[np.float32]:
    """Per-bar features of the self-similarity matrix (see module docstring)."""
    n = ssm.shape[0]
    idx = np.arange(n)
    cols = []
    for k in SIM_SHIFTS:
        for sign in (-1, 1):
            j = idx + sign * k
            ok = (j >= 0) & (j < n)
            cols.append(np.where(ok, ssm[idx, np.clip(j, 0, n - 1)], 0.0))
    integral = np.zeros((n + 1, n + 1))
    integral[1:, 1:] = ssm.cumsum(axis=0).cumsum(axis=1)
    for scale in NOVELTY_SCALES:
        lo, hi = np.maximum(idx - scale, 0), np.minimum(idx + scale, n)
        before = _block_mean(integral, lo, idx, lo, idx)
        after = _block_mean(integral, idx, hi, idx, hi)
        cross = _block_mean(integral, lo, idx, idx, hi)
        cols.append(np.where((idx > lo) & (hi > idx), before + after - 2.0 * cross, 0.0))
    dist = np.abs(idx[:, None] - idx[None, :])
    far = dist >= RECUR_MIN_DIST
    earlier = far & (idx[None, :] < idx[:, None])
    later = far & (idx[None, :] > idx[:, None])
    cols.append(np.where(earlier, ssm, -1.0).max(axis=1, initial=-1.0))
    cols.append(np.where(later, ssm, -1.0).max(axis=1, initial=-1.0))
    off = ssm[far]
    level = np.quantile(off, 0.9) if off.size else 1.0
    cols.append((far & (ssm >= level)).sum(axis=1) / max(n, 1))
    return np.stack(cols, axis=1).astype(np.float32)


def _block_mean(integral: NDArray, r0: NDArray, r1: NDArray, c0: NDArray, c1: NDArray) -> NDArray:
    total = integral[r1, c1] - integral[r0, c1] - integral[r1, c0] + integral[r0, c0]
    return total / np.maximum((r1 - r0) * (c1 - c0), 1)


def _position(track: TrackInput, total_db: NDArray[np.float32]) -> NDArray[np.float32]:
    n = track.n_bars
    rows = np.arange(n, dtype=np.float64)
    bar = track.bar_index.astype(np.float64)
    loud = np.flatnonzero(total_db > np.median(total_db) - LOUD_MARGIN_DB)
    first_loud, last_loud = (loud[0], loud[-1]) if len(loud) else (0, n - 1)
    bar_s = np.median(np.diff(track.bar_time)) if n > 1 else 240.0 / track.grid.bpm
    cols = [
        bar / POS_SCALE,
        (n - 1 - rows) / POS_SCALE,
        rows / max(n - 1, 1),
        np.full(n, n / 256.0),
        (rows - first_loud) / POS_SCALE,
        (last_loud - rows) / POS_SCALE,
        np.full(n, 240.0 / bar_s / 150.0 - 1.0),
    ]
    for period in PHASE_PERIODS:
        cols += [np.sin(2 * math.pi * bar / period), np.cos(2 * math.pi * bar / period)]
    cols += [(np.mod(bar, 4) == k).astype(np.float64) for k in range(4)]
    cols += [np.full(n, float(track.genre_cluster == g)) for g in GENRE_CLUSTERS]
    return np.stack(cols, axis=1).astype(np.float32)


# ---------------------------------------------------------------------------------------
# Network


class _Block(nn.Module):
    """Pre-norm Transformer layer whose attention logits carry distance / phase / SSM biases."""

    def __init__(self, cfg: StructNetConfig) -> None:
        super().__init__()
        d, h = cfg.d_model, cfg.n_heads
        self.n_heads, self.max_rel, self.p_drop = h, cfg.max_rel, cfg.dropout
        self.norm1, self.norm2 = nn.LayerNorm(d), nn.LayerNorm(d)
        self.qkv = nn.Linear(d, 3 * d)
        self.out = nn.Linear(d, d)
        self.ffn = nn.Sequential(nn.Linear(d, cfg.ffn_mult * d), nn.GELU(), nn.Dropout(cfg.dropout), nn.Linear(cfg.ffn_mult * d, d))
        self.drop = nn.Dropout(cfg.dropout)
        self.rel = nn.Parameter(torch.zeros(h, 2 * cfg.max_rel + 1))
        self.phase = nn.Parameter(torch.zeros(h, len(SAME_PHASE)))
        self.ssm_w = nn.Parameter(torch.zeros(h)) if cfg.ssm_bias else None

    def forward(self, x: torch.Tensor, ssm: torch.Tensor, key_mask: torch.Tensor) -> torch.Tensor:
        b, n, d = x.shape
        dist = torch.arange(n, device=x.device)[None, :] - torch.arange(n, device=x.device)[:, None]
        bias = self.rel[:, dist.clamp(-self.max_rel, self.max_rel) + self.max_rel]  # [h, n, n]
        same = torch.stack([(dist % m == 0).float() for m in SAME_PHASE])  # [3, n, n]
        bias = (bias + torch.einsum("hk,knm->hnm", self.phase, same))[None]
        if self.ssm_w is not None:
            bias = bias + self.ssm_w[None, :, None, None] * ssm[:, None]
        bias = bias.masked_fill(~key_mask[:, None, None, :], float("-inf"))
        q, k, v = self.qkv(self.norm1(x)).view(b, n, 3, self.n_heads, d // self.n_heads).permute(2, 0, 3, 1, 4)
        att = F.scaled_dot_product_attention(q, k, v, attn_mask=bias, dropout_p=self.p_drop if self.training else 0.0)
        x = x + self.drop(self.out(att.transpose(1, 2).reshape(b, n, d)))
        return x + self.drop(self.ffn(self.norm2(x)))


class _Net(nn.Module):
    def __init__(self, n_in: int, cfg: StructNetConfig) -> None:
        super().__init__()
        d = cfg.d_model
        self.inp = nn.Sequential(nn.Dropout(cfg.feat_dropout), nn.Linear(n_in, d), nn.GELU(), nn.Dropout(cfg.dropout), nn.Linear(d, d))
        self.blocks = nn.ModuleList(_Block(cfg) for _ in range(cfg.n_layers))
        self.norm = nn.LayerNorm(d)
        self.head = nn.Linear(d, N_OUT)

    def forward(self, x: torch.Tensor, z: torch.Tensor, key_mask: torch.Tensor) -> torch.Tensor:
        """x [b, n, n_in], z [b, n, d_desc], key_mask [b, n] (True = real bar) -> logits [b, n, 5]."""
        ssm = z @ z.transpose(1, 2)
        h = self.inp(x)
        for block in self.blocks:
            h = block(h, ssm, key_mask)
        return self.head(self.norm(h))


# ---------------------------------------------------------------------------------------
# Model


@dataclass
class _Batch:
    x: torch.Tensor
    z: torch.Tensor
    mask: torch.Tensor
    y: torch.Tensor  # [b, n] class 0..4, -1 on padding


class StructNetModel:
    """autocue.probs.ProbModel: seed-averaged self-similarity Transformer (see module docstring)."""

    def __init__(self, config: StructNetConfig = DEFAULT_CONFIG, seed: int = 0, log: Log | None = None) -> None:
        self.config = config
        self.seed = seed
        self.log = log or (lambda _msg: None)
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.mean: NDArray[np.float32] | None = None
        self.std: NDArray[np.float32] | None = None
        self.nets: list[_Net] = []
        self.fallback: str | None = None  # set when CUDA ran out of memory and the fit ran on the CPU
        self.moved: ComponentMoved | None = None  # set when CUDA ran out of memory in predict_proba
        self.on_moved: Callable[[ComponentMoved], None] | None = None

    # -- ProbModel ------------------------------------------------------------------

    def fit(self, train: Sequence[TrackData], progress: ProgressCallback | None = None) -> None:
        if not train:
            raise ValueError("StructNet braucht mindestens einen Trainingstrack")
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
        self.fallback = f"structnet: Grafikspeicher reicht nicht ({reason}); die Komponente wurde einmal auf der CPU gerechnet"
        self.log(self.fallback)
        if progress is not None:
            progress(ComponentRestart("structnet", self.fallback, cause))
        self._fit_on_device(train, progress)

    def _fit_on_device(self, train: Sequence[TrackData], progress: ProgressCallback | None) -> None:
        self.nets = []
        prepared = [prepare(t.input, keep=True) for t in train]
        x_all = np.concatenate([p.x for p in prepared])
        self.mean = x_all.mean(axis=0).astype(np.float32)
        self.std = (x_all.std(axis=0) + 1e-3).astype(np.float32)
        tensors = [self._to_device(p) for p in prepared]
        labels = [torch.as_tensor(_targets(t), device=self.device) for t in train]
        folds = np.array([t.fold for t in train])
        nets = []
        for k in range(self.config.n_seeds):
            val = _val_split(folds, k, self.seed * 1000 + k)
            rank_weight = 0.0 if self.config.alternate_rank and k % 2 == 0 else self.config.rank_weight
            nets.append(self._fit_one(tensors, labels, val, self.seed * 1000 + k, rank_weight, k + 1, progress))
        self.nets = nets  # only a complete fit: a stopped one leaves no model

    def predict_proba(self, track: TrackInput) -> NDArray[np.float32]:
        if not self.nets:
            raise RuntimeError("StructNetModel ist nicht trainiert: erst fit() oder load()")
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
        self.moved = ComponentMoved("structnet", f"structnet: Grafikspeicher reichte bei der Bewertung nicht ({reason}); "
                                    "die Komponente hat ab da auf der CPU gerechnet", cause)
        self.log(self.moved.note)
        if self.on_moved is not None:
            self.on_moved(self.moved)
        return self._predict_on_device(track)

    def _predict_on_device(self, track: TrackInput) -> NDArray[np.float32]:
        x, z = self._to_device(prepare(track))
        mask = torch.ones(1, track.n_bars, dtype=torch.bool, device=self.device)
        probs = torch.zeros(track.n_bars, N_OUT, device=self.device)
        with torch.no_grad():
            for net in self.nets:
                net.eval()
                probs += torch.softmax(net(x[None], z[None], mask)[0], dim=-1)
        return (probs[:, 1:] / len(self.nets)).cpu().numpy().astype(np.float32)

    # -- persistence ----------------------------------------------------------------

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(
            {
                "config": asdict(self.config),
                "seed": self.seed,
                "mean": torch.from_numpy(self.mean),
                "std": torch.from_numpy(self.std),
                "states": [{k: v.detach().cpu() for k, v in net.state_dict().items()} for net in self.nets],
            },
            path,
        )

    @classmethod
    def load(cls, path: Path) -> "StructNetModel":
        data = torch.load(Path(path), map_location="cpu", weights_only=True)
        model = cls(StructNetConfig(**data["config"]), seed=data["seed"])
        model.mean, model.std = data["mean"].numpy(), data["std"].numpy()
        for state in data["states"]:
            net = _Net(len(model.mean), model.config).to(model.device)
            net.load_state_dict(state)
            net.eval()
            model.nets.append(net)
        return model

    # -- training -------------------------------------------------------------------

    def _to_device(self, p: _Prepared) -> tuple[torch.Tensor, torch.Tensor]:
        x = (p.x - self.mean) / self.std
        return torch.from_numpy(np.ascontiguousarray(x)).to(self.device), torch.from_numpy(p.z).to(self.device)

    def _fit_one(
        self,
        tensors: list[tuple[torch.Tensor, torch.Tensor]],
        labels: list[torch.Tensor],
        val: NDArray[np.bool_],
        seed: int,
        rank_weight: float,
        member: int = 1,
        progress: ProgressCallback | None = None,
    ) -> _Net:
        cfg = self.config
        torch.manual_seed(seed)
        rng = np.random.default_rng(seed)
        net = _Net(tensors[0][0].shape[1], cfg).to(self.device)
        opt = torch.optim.AdamW(net.parameters(), lr=cfg.lr, weight_decay=cfg.weight_decay)
        train_idx, val_idx = np.flatnonzero(~val), np.flatnonzero(val)
        lengths = np.array([len(y) for y in labels])
        val_batches = [self._batch(tensors, labels, b) for b in _length_batches(val_idx, lengths, cfg.batch_tracks, None)]
        best, best_loss, best_epoch, bad = copy.deepcopy(net.state_dict()), math.inf, 0, 0
        t0 = time.time()
        for epoch in range(cfg.max_epochs):
            net.train()
            for b in _length_batches(train_idx, lengths, cfg.batch_tracks, rng):
                batch = self._batch(tensors, labels, b)
                x = batch.x + cfg.input_noise * torch.randn_like(batch.x) if cfg.input_noise > 0 else batch.x
                loss = _loss(net(x, batch.z, batch.mask), batch.y, rank_weight)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                nn.utils.clip_grad_norm_(net.parameters(), 1.0)
                opt.step()
            val_loss = self._val_loss(net, val_batches) if val_batches else -epoch
            stop = False
            if val_loss < best_loss - 1e-5:
                best, best_loss, best_epoch, bad = copy.deepcopy(net.state_dict()), val_loss, epoch, 0
            else:
                bad += 1
                stop = bad >= cfg.patience
            if progress is not None:
                progress(EpochDone("structnet", member, cfg.n_seeds, epoch + 1, cfg.max_epochs))
            if stop:
                break
        net.load_state_dict(best)
        net.eval()
        self.log(f"  Seed {seed}: beste Epoche {best_epoch + 1} von {epoch + 1}, Val-Verlust {best_loss:.4f}, {time.time() - t0:.0f} s")
        return net

    def _val_loss(self, net: _Net, batches: list[_Batch]) -> float:
        net.eval()
        total, count = 0.0, 0
        with torch.no_grad():
            for batch in batches:
                logits = net(batch.x, batch.z, batch.mask)
                total += F.cross_entropy(logits.reshape(-1, N_OUT), batch.y.reshape(-1), ignore_index=-1, reduction="sum").item()
                count += int((batch.y >= 0).sum())
        return total / max(count, 1)

    def _batch(self, tensors: list[tuple[torch.Tensor, torch.Tensor]], labels: list[torch.Tensor], idx: Sequence[int]) -> _Batch:
        x = nn.utils.rnn.pad_sequence([tensors[i][0] for i in idx], batch_first=True)
        z = nn.utils.rnn.pad_sequence([tensors[i][1] for i in idx], batch_first=True)
        y = nn.utils.rnn.pad_sequence([labels[i] for i in idx], batch_first=True, padding_value=-1)
        return _Batch(x, z, y >= 0, y)


def _targets(track: TrackData) -> NDArray[np.int64]:
    return np.where(track.y_cue == 1, 1 + track.y_name.astype(np.int64), 0).astype(np.int64)


def _val_split(folds: NDArray[np.integer], k: int, seed: int) -> NDArray[np.bool_]:
    """Inner validation tracks of seed model k: one training fold, or a random fifth without folds."""
    distinct = np.unique(folds)
    if len(distinct) >= 2:
        return folds == distinct[k % len(distinct)]
    if len(folds) < 2:
        return np.zeros(len(folds), dtype=bool)
    rng = np.random.default_rng(seed)
    return rng.random(len(folds)) < 0.2


def _length_batches(idx: NDArray[np.int64], lengths: NDArray[np.int64], size: int, rng: np.random.Generator | None) -> list[NDArray[np.int64]]:
    """Batches of similar length (less padding); shuffled when rng is given."""
    if rng is None:
        order = idx[np.argsort(lengths[idx], kind="stable")]
        return [order[i : i + size] for i in range(0, len(order), size)]
    shuffled = rng.permutation(idx)
    chunk = size * 8
    batches = []
    for start in range(0, len(shuffled), chunk):
        part = shuffled[start : start + chunk]
        part = part[np.argsort(lengths[part], kind="stable")]
        batches += [part[i : i + size] for i in range(0, len(part), size)]
    return [batches[i] for i in rng.permutation(len(batches))]


def _loss(logits: torch.Tensor, y: torch.Tensor, rank_weight: float) -> torch.Tensor:
    """Per-bar cross entropy plus, optionally, a listwise term over each track's unnamed cues."""
    loss = F.cross_entropy(logits.reshape(-1, N_OUT), y.reshape(-1), ignore_index=-1)
    if rank_weight <= 0:
        return loss
    score = torch.log_softmax(logits, dim=-1)[..., 1].masked_fill(y < 0, float("-inf"))
    log_choice = torch.log_softmax(score, dim=1)  # over the bars of each track
    target = (y == 1).float()
    has = target.sum(dim=1) > 0
    if not bool(has.any()):
        return loss
    listwise = -(log_choice.masked_fill(y < 0, 0.0) * target).sum(dim=1)[has] / target.sum(dim=1)[has]
    return loss + rank_weight * listwise.mean()


# ---------------------------------------------------------------------------------------
# CLI


def run(name: str, folds: Sequence[int], *, config: StructNetConfig = DEFAULT_CONFIG, fresh: bool = False, log: Log = print) -> dict | None:
    """run_cv_probs + decode_cv for one configuration; returns the report once all folds exist."""
    ds = default_dataset()
    t0 = time.time()
    run_cv_probs(name, lambda f: StructNetModel(config, seed=0, log=log), ds, folds=folds, resume=not fresh, log=log)
    log(f"Wahrscheinlichkeiten in {time.time() - t0:.0f} s")
    if not all(probs_path(name, f, EXPERIMENTS_DIR).exists() for f in CV_FOLDS):
        log("Nicht alle Folds vorhanden – Dekodierung übersprungen")
        return None
    return decode_cv(name, ds, log=log)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="StructNet (Selbstähnlichkeits-Transformer) per Kreuzvalidierung trainieren und auswerten.")
    parser.add_argument("--name", default="structnet", help="Experimentname unter experiments/")
    parser.add_argument("--folds", type=int, nargs="+", default=list(CV_FOLDS), help="CV-Folds, die berechnet werden")
    parser.add_argument("--neu", action="store_true", help="vorhandene Fold-Dateien neu berechnen")
    sys.stdout.reconfigure(encoding="utf-8")
    args = parser.parse_args(argv)
    torch.set_num_threads(8)
    report = run(args.name, args.folds, fresh=args.neu, log=lambda msg: print(msg, flush=True))
    if report is not None:
        print(summary_text(report))


if __name__ == "__main__":
    main()
