"""Kopf des Klang-Modells: logistische Regression auf standardisierten Merkmalen.

Jedes Fenster ist ein Beispiel mit dem Genre seines Tracks; die Vorhersage mittelt die Fenster.
Gemessen am 15.12.2026 an einer Stichprobe von Tracks, die neuer sind als alle Beispiele: L2 0,1 (0,02 und 0,3 waren nicht
besser); eine Umrechnung auf die Haeufigkeit der Genres in der Library kostete Treffer (47 statt 55 % genau,
78 statt 82 % unter den ersten drei) und gibt es deshalb nicht.
Trainiert wird mit torch (Karte, sonst CPU); vorhergesagt mit numpy, der Kopf ist klein.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from musicautomate.genre_sound.device import card_out_of_memory

L2 = 0.1
ITERATIONS = 200
FOLDS = 5
_LOG = logging.getLogger("musicautomate.genre_sound.head")
_VERSION_WORDS = re.compile(r"[\(\[][^\)\]]*[\)\]]")


class Head:
    def __init__(self, weight: np.ndarray, bias: np.ndarray, mean: np.ndarray, std: np.ndarray) -> None:
        self.weight = np.asarray(weight, np.float32)  # (C, d)
        self.bias = np.asarray(bias, np.float32)
        self.mean = np.asarray(mean, np.float32)
        self.std = np.asarray(std, np.float32)

    def predict(self, X: np.ndarray) -> np.ndarray:
        """(n, Fenster, d) -> (n, C) Wahrscheinlichkeiten, ueber die Fenster gemittelt."""
        X = np.asarray(X, np.float32)
        n, w, d = X.shape
        z = ((X.reshape(n * w, d) - self.mean) / self.std) @ self.weight.T + self.bias
        z -= z.max(1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(1, keepdims=True)
        p = p.reshape(n, w, -1).mean(1).astype(np.float64)
        return p / p.sum(1, keepdims=True)

    def save(self, path: str | Path) -> None:
        np.savez(path, weight=self.weight, bias=self.bias, mean=self.mean, std=self.std)

    @classmethod
    def load(cls, path: str | Path) -> "Head":
        with np.load(path, allow_pickle=False) as d:
            return cls(d["weight"], d["bias"], d["mean"], d["std"])


def natural_weight(y: np.ndarray, n_classes: int, natural: np.ndarray | None) -> np.ndarray:
    """Gewicht je Klasse fuer die Kennzahlen: Anteil in der Library / Anteil in den Beispielen (1, wenn
    nichts bekannt). Die Beispiele sind je Genre gekappt, die Quote soll fuer die ganze Library gelten."""
    sample = np.bincount(y, minlength=n_classes).astype(np.float64)
    if natural is None or len(natural) != n_classes or np.any(np.asarray(natural) <= 0) or np.any(sample <= 0):
        return np.ones(n_classes)
    nat = np.asarray(natural, np.float64)
    return (nat / nat.sum()) / (sample / sample.sum())


def fit(X: np.ndarray, y: np.ndarray, n_classes: int, *, device: str = "cpu", l2: float = L2,
        iterations: int = ITERATIONS) -> Head:
    import torch

    n, w, d = X.shape
    Xt = torch.as_tensor(np.asarray(X).reshape(n * w, d), device=device).float()
    yt = torch.as_tensor(np.repeat(np.asarray(y), w), device=device).long()
    mean = Xt.mean(0)
    std = Xt.std(0) + 1e-4
    Xt = (Xt - mean) / std
    gen = torch.Generator(device="cpu").manual_seed(0)
    lin = torch.nn.Linear(d, n_classes)
    with torch.no_grad():  # feste Startwerte: derselbe Bau gibt dasselbe Modell
        lin.weight.copy_(torch.empty(n_classes, d).uniform_(-0.01, 0.01, generator=gen))
        lin.bias.zero_()
    lin = lin.to(device)
    opt = torch.optim.LBFGS(lin.parameters(), lr=1, max_iter=iterations, history_size=20,
                            line_search_fn="strong_wolfe")

    def closure():
        opt.zero_grad()
        loss = torch.nn.functional.cross_entropy(lin(Xt), yt) + l2 * (lin.weight ** 2).sum()
        loss.backward()
        return loss

    with torch.enable_grad():
        opt.step(closure)
    head = Head(lin.weight.detach().cpu().numpy(), lin.bias.detach().cpu().numpy(), mean.cpu().numpy(),
                std.cpu().numpy())
    del Xt, yt, lin, opt
    if device != "cpu":
        torch.cuda.empty_cache()
    return head


def fit_with_fallback(X: np.ndarray, y: np.ndarray, n_classes: int, *, device: str,
                      **kw: Any) -> tuple[Head, str]:
    """fit auf device; ist der Grafikspeicher voll, dieselbe Rechnung auf der CPU. (Kopf, genutztes Geraet)."""
    if device != "cpu":
        try:
            return fit(X, y, n_classes, device=device, **kw), device
        except RuntimeError as exc:
            if not card_out_of_memory(exc):
                raise
            _LOG.warning("Grafikspeicher reicht für den Kopf nicht, rechne auf der CPU weiter")
            try:
                import torch

                torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass
    return fit(X, y, n_classes, device="cpu", **kw), "cpu"


# --------------------------------------------------------------------------- Pruefung


def group_key(artist: str, title: str) -> str:
    """Artist + Basistitel: Extended, Radio Edit und Remix desselben Tracks landen im selben Teil."""
    base = _VERSION_WORDS.sub(" ", title or "")
    base = re.sub(r"\s+-\s+.*$", "", base)  # "Titel - Extended Mix"
    return f"{' '.join((artist or '').casefold().split())}|{' '.join(base.casefold().split())}"


def group_folds(groups: Sequence[str], y: np.ndarray, k: int = FOLDS, seed: int = 0) -> np.ndarray:
    """Teil je Beispiel: Gruppen ganz in einem Teil, je Genre reihum verteilt (geschichtet)."""
    rng = np.random.default_rng(seed)
    members: dict[str, list[int]] = {}
    for i, g in enumerate(groups):
        members.setdefault(g, []).append(i)
    by_class: dict[int, list[str]] = {}
    for g, idx in members.items():
        label = int(np.bincount(y[idx]).argmax())
        by_class.setdefault(label, []).append(g)
    fold = np.zeros(len(groups), int)
    offset = 0
    for label in sorted(by_class):
        gs = sorted(by_class[label])
        rng.shuffle(gs)
        for j, g in enumerate(gs):
            fold[members[g]] = (offset + j) % k
        offset += len(gs)
    return fold


def cross_validate(X: np.ndarray, y: np.ndarray, groups: Sequence[str], n_classes: int, *,
                   natural: np.ndarray | None = None, device: str = "cpu", folds: int = FOLDS,
                   on_fold: Callable[[int], Any] | None = None) -> dict[str, Any]:
    """k-fache Pruefung; Quoten gewichtet auf die natuerliche Verteilung der Library.

    baseline_top1: "immer das haeufigste Genre" unter derselben Gewichtung.
    """
    y = np.asarray(y)
    fold = group_folds(groups, y, folds)
    P = np.zeros((len(y), n_classes))
    used = device
    for f in range(folds):
        test = fold == f
        if not test.any():
            if on_fold:
                on_fold(f + 1)
            continue
        model, used = fit_with_fallback(X[~test], y[~test], n_classes, device=used)
        P[test] = model.predict(X[test])
        if on_fold:
            on_fold(f + 1)
    weight = natural_weight(y, n_classes, natural)[y]
    order = np.argsort(-P, 1)
    hit1 = order[:, 0] == y
    hit3 = (order[:, :3] == y[:, None]).any(1)
    nat = np.bincount(y, minlength=n_classes).astype(float) if natural is None else np.asarray(natural, float)
    base = int(nat.argmax())
    per_class = []
    for c in range(n_classes):
        sel = y == c
        per_class.append({"tracks": int(sel.sum()), "top1": float(hit1[sel].mean()) if sel.any() else 0.0,
                          "top3": float(hit3[sel].mean()) if sel.any() else 0.0})
    total = weight.sum()
    return {"top1": float((hit1 * weight).sum() / total), "top3": float((hit3 * weight).sum() / total),
            "baseline_top1": float(((y == base) * weight).sum() / total), "baseline_class": base,
            "per_class": per_class, "device": used}
