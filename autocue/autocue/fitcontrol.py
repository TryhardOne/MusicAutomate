"""Control of long computations in one learning process: progress, stop, threads.

PROGRESS AND STOP
features.run_batch, EnsembleModel.fit, CrnnModel.fit and StructNetModel.fit take an optional
callback (default None: behaviour and results unchanged). It receives one event per finished
track (TrackDone), per started ensemble component (ComponentStart), per finished epoch of a
neural member (EpochDone) and once when crnn or structnet start over without the graphics card
because its memory ran out (ComponentRestart). The callback stops the computation by raising
TrainingStopped; the exception propagates to the caller. Nothing is checkpointed and nothing can
be resumed: a stopped fit leaves no fitted model behind (features already computed stay in their
cache).

OUT OF GRAPHICS MEMORY
A component that learnt on the card and runs out of its memory in predict_proba moves to the CPU
once and goes on there (nothing is refitted); its on_moved callback gets one ComponentMoved. The
note of a fallback or a move names the short reason of torch's message (short_reason); torch's
whole text (whole_text) travels in the event's cause, for lauf.log only.

THREADS
features.run_batch runs its workers with one thread each. set_fit_threads() sets the thread
count of torch and of the native thread pools (BLAS, OpenMP) explicitly before the fits, to the
existing rule of the feature step (features.default_workers(): most CPUs, at most AUTOCUE_THREADS).

No heavy import at module level: commands that only read the learning state import this module.
"""

from collections.abc import Callable
from dataclasses import dataclass, field


class TrainingStopped(Exception):
    """Raised by a progress callback to stop the running computation."""


@dataclass(frozen=True)
class TrackDone:
    """features.run_batch finished one track (done counts from 1)."""

    done: int
    total: int
    path: str
    ok: bool


@dataclass(frozen=True)
class ComponentStart:
    """EnsembleModel.fit starts component index (from 1) of total."""

    index: int
    total: int
    name: str


@dataclass(frozen=True)
class EpochDone:
    """A neural component finished epoch (from 1) of at most epochs, for member (from 1) of members.

    structnet stops a member early when its validation loss stops improving: epochs is the
    maximum, the member's last event may come before it.
    """

    component: str
    member: int
    members: int
    epoch: int
    epochs: int


@dataclass(frozen=True)
class ComponentRestart:
    """A neural component ran out of graphics memory and starts its whole fit over on the CPU now.

    note is the component's fallback message (the same text as its fallback attribute); cause is
    torch's whole message (whole_text), for lauf.log only, and not compared.
    """

    component: str
    note: str
    cause: str = field(default="", compare=False)


@dataclass(frozen=True)
class ComponentMoved:
    """A neural component ran out of graphics memory in predict_proba and computes on the CPU from now on.

    note is the German note for last.message / notes; cause as in ComponentRestart.
    """

    component: str
    note: str
    cause: str = field(default="", compare=False)


ProgressCallback = Callable[[TrackDone | ComponentStart | EpochDone | ComponentRestart], None]

# The reason a fallback note names (-> EnsembleModel.notes -> detail, last.message, notes of
# version.json): one line in the setup dialog of MusicAutomate. A design value, not a measurement;
# the longest first statement of torch known for running out of memory, "CUBLAS_STATUS_ALLOC_FAILED
# when calling `cublasCreate(handle)`", has 62 characters.
REASON_MAX = 80


def short_reason(exc: BaseException) -> str:
    """The first sentence of exc's message (up to ". " or the line end, no final period), at most REASON_MAX.

    torch writes its whole out-of-memory message (advice and web address included) on one line.
    An empty message gives the name of the exception.
    """
    line = next((part.strip() for part in str(exc).splitlines() if part.strip()), "")
    sentence = line.split(". ", 1)[0].strip()
    if sentence.endswith("."):
        sentence = sentence[:-1].rstrip()
    if not sentence:
        return type(exc).__name__
    return sentence if len(sentence) <= REASON_MAX else sentence[: REASON_MAX - 1] + "…"


def whole_text(exc: BaseException) -> str:
    """torch's whole message with the name of the exception (for lauf.log)."""
    return f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__


def set_fit_threads() -> int:
    """Set torch's and the native pools' thread count to features.default_workers(); returns it."""
    import torch
    from threadpoolctl import threadpool_limits

    from autocue.features import default_workers

    threads = default_workers()
    torch.set_num_threads(threads)
    threadpool_limits(threads)
    return threads
