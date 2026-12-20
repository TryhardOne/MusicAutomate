"""The training run of "lernen --neu": the child process "autocue lernen --lauf <run>".

    code = train.child_main(run, force_cpu=False)   # 0 built and committed, 1 not, 5 lock busy

Binding: docs/contract_autocue_ma_einrichtung.md 4.2 and 5. Five phases, each measured with
time.monotonic into last.phases_s:

    scan       the library (paths.LIBRARY_ROOT) through the scan cache of the state folder, then
               trainset.select - the same choice of examples as "einrichten --pruefen". Fewer
               than trainset.minimum_examples() examples: fehler / zu_wenig_beispiele.
    merkmale   features of the examples into the run's own cache <state>/train/features/
               (features.run_batch). A file that fails, or whose decoded bars hold no label
               (the check counts with the tag duration, training with the decoded one), is a
               skipped file. Then the split: folds.assign_folds in memory (never written); at
               least two held-out tracks (fold -1) and training tracks from two folds, else
               zu_wenig_beispiele.
    training   EnsembleModel(RECIPE).fit on the training tracks (80 %), on the device of
               autocue.device.probe() ("cpu" forced by --cpu).
    bewertung  the held-out tracks (20 %) with exactly what "vorschlag" writes (predict.propose,
               its default end rule), scored by evaluate.evaluate; the same for the simple rule
               baselines.PriorModel; their difference by evaluate.compare_reports. A component
               that runs out of graphics memory here moves to the CPU (fitcontrol.ComponentMoved):
               device_problem, lauf.log and its note at once, nothing is refitted.
    speichern  predict.save_production into registry.stage_dir, training_manifest.jsonl,
               registry.commit as "accepted". NEVER switched to (the user does that with
               "modell --verwenden"), no ledger event, and registry.prune is not called (it
               could delete a version a concurrent "modell --verwenden" switches to: there is
               no lock between them).

The run writes only below <state>/train/ and <state>/models/ - and, like "einrichten
--pruefen", the scan and digest caches of <state>/cache/ (contract 6 lists the scan cache).
Never the library, the data root or the ledger.

STOP: the stop file <state>/train/runs/<run>/stop is checked between tracks (scan, features,
evaluation), between components and epochs (fitcontrol.TrainingStopped) and between the
phases, last before the commit. The staged version is then removed: last.result
"abgebrochen". The patient renames (state.replace_patiently: Windows, a virus scanner holding
a file; the scan and digest caches and index.jsonl of the scan, the save step) do not look at
it - each waits up to state.RENAME_WAIT_S. An unexpected exception: last.result "fehler",
reason "intern", the traceback in lauf.log (stderr of the child).

HARD DEATH (kill -9, power cut): the dying run cannot clean up; a staged version it left in
<state>/models/ (<id>.new, and save_production's <id>.new.new / <id>.new.old) is removed by the
next run when it starts (remove_stale_stages). Only a training run stages a version, and only
while it holds train.lock - so whoever holds the lock owns every staging folder there is.
"""

import re
import shutil
import sys
import time
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from autocue import device, environment, locks, paths, registry, state, trainstate
from autocue.fitcontrol import ComponentMoved, ComponentRestart, ComponentStart, EpochDone, TrackDone, TrainingStopped
from autocue.surrogates import json_text

LOCK_WAIT_S = 10.0  # contract 4.2: a lernstand probing the lock at the same moment must not fail the start
EXIT_DONE, EXIT_NOT_DONE, EXIT_LOCK = 0, 1, 5
MODEL_CLASS = "autocue.ensemble.EnsembleModel"
TOO_FEW, INTERNAL, PACKAGES = "zu_wenig_beispiele", "intern", "voraussetzung_fehlt"  # last.reason
SAVE_STEPS = 3  # production files, training manifest, commit
ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
# a staged version (registry.stage_dir) and what predict.save_production builds next to it
STALE_STAGE = re.compile(r"v-\d{8}-\d{4}" + re.escape(registry.STAGE_SUFFIX) + r"(\.new|\.old)?")

# delta_f1 (contract 5) is a paired percentile bootstrap over the held-out tracks
# (evaluate.compare_reports: percentiles 2.5 and 97.5, so a tail of DELTA_TAIL on each side).
# With very few tracks that "range" looks safe and is not: the resamples that repeat ONE track
# n times have together the probability n * n**-n = n**(1 - n) (2 tracks: 50 %, 3 tracks: 11 %,
# 4 tracks: 1.6 %), so below 4 tracks a single track alone still fills a whole tail. The limit
# is a rule of thumb, not a guarantee: the bootstrapped value is the DIFFERENCE of two micro F1
# of summed counts and can lie outside the differences of the single tracks (two tracks with a
# difference of 0 each can give a range up to 0.6), and tracks with equal counts give a range
# of width 0 whatever their number. Fewer held-out tracks: delta_f1 null ("zu wenige Tracks").
DELTA_TAIL = 0.025
DELTA_MIN_TRACKS = next(n for n in range(2, 100) if n ** (1 - n) < DELTA_TAIL)

# The recipe of a run; tests put a small one here. None: autocue.ensemble.RECIPE.
RECIPE: "Sequence[Any] | None" = None


_FROM_PHASE: Any = object()  # TrainingRun._progress: eta_s from the start of the phase


class _Failure(Exception):
    """The run ends with last.result "fehler" and this reason (German message)."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def child_main(run: str, *, force_cpu: bool = False) -> int:
    """The child: take train.lock (LOCK_WAIT_S), run, write the outcome. Busy lock: exit 5, status.json untouched."""
    lock = locks.train_lock(purpose="lernen", timeout_s=LOCK_WAIT_S, run=run)
    try:
        lock.acquire()
    except locks.LockBusyError as exc:
        print(f"Lernlauf {run} nicht gestartet: {exc}", file=sys.stderr, flush=True)
        return EXIT_LOCK
    try:
        return TrainingRun(run, force_cpu=force_cpu).execute()
    finally:
        lock.release()


@dataclass
class _Used:
    """The examples the run computes with after the feature step."""

    records: list[Any]
    skipped: int
    named: dict[str, int]


class TrainingRun:
    """One run (see module docstring); execute() runs it under train.lock, which the caller holds."""

    def __init__(self, run: str, *, force_cpu: bool = False, clock: Callable[[], float] = time.monotonic) -> None:
        self.run = run
        self.force_cpu = force_cpu
        self.clock = clock
        self.folder = trainstate.run_dir(run)
        self.stop_file = trainstate.stop_path(run)
        self.phases_s: dict[str, float] = {}
        self.last: dict[str, Any] = {}
        self.stage: Path | None = None
        self.committed = False
        self.device: str | None = None
        self.device_problem: str | None = None
        self.writer: trainstate.StatusWriter | None = None
        self._phase_started = 0.0
        self._started = 0.0
        self._epoch_seen: dict[str, tuple[int, int]] = {}
        self._restarted: set[str] = set()

    # ------------------------------------------------------------------ the run

    def execute(self) -> int:
        try:
            before = trainstate.read_status()
        except trainstate.StatusUnreadable:
            before = None
        started = self._started = self.clock()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.writer = trainstate.StatusWriter({
            **{key: None for key in trainstate.PROGRESS_FIELDS},
            "state": trainstate.RUNNING, "run": self.run, "pid": _pid(), "phase_total": len(trainstate.PHASES),
            "started_at": trainstate.now_text(), "log": str(trainstate.log_path(self.run)),
            "last": trainstate.previous_last(before),
        })
        self.writer.update(force=True)
        self._log(f"Lernlauf {self.run} gestartet (Zustandsordner {state.state_dir()})")
        awake = _keep_awake(True)
        result, reason, message = trainstate.FAILED, INTERNAL, "Lernlauf mit internem Fehler beendet (siehe lauf.log)"
        try:
            message = self._phases()
            result, reason = trainstate.ACCEPTED, None
        except TrainingStopped:
            result, reason, message = trainstate.STOPPED, None, "Lernlauf abgebrochen – nichts übernommen."
        except _Failure as failure:
            reason, message = failure.reason, str(failure)
        except Exception:  # noqa: BLE001 - every other failure ends the run as "intern", with its traceback
            traceback.print_exc(file=sys.stderr)
        finally:
            if not self.committed:
                self._remove_stage()
            if awake:
                _keep_awake(False)
        self.last.update(
            run=self.run, finished_at=trainstate.now_text(), result=result, reason=reason, activated=False,
            message=message, device=self.device, device_problem=self.device_problem,
            duration_s=round(self.clock() - started, 3), phases_s=dict(self.phases_s),
        )
        self.last.setdefault("version", None)
        self._log(f"Ende: {result}{'' if reason is None else ' (' + reason + ')'} – {message}")
        closing: dict[str, Any] = {key: None for key in trainstate.PROGRESS_FIELDS if key not in ("run", "pid", "log")}
        closing.update(state=trainstate.FINISHED, last=_ordered_last(self.last),
                       status_write_failures=self.writer.failures)
        if not self.writer.finish(closing):  # one step: the writer's timer cannot write in between
            self._log(f"status.json konnte nicht geschrieben werden ({self.writer.failures} Fehlversuche)")
        if self.writer.failures:
            self._log(f"status.json: {self.writer.failures} gescheiterte Schreibversuche (wiederholt)")
        return EXIT_DONE if result == trainstate.ACCEPTED else EXIT_NOT_DONE

    def _phases(self) -> str:
        for name in remove_stale_stages():  # under train.lock (child_main)
            self._log(f"Liegengebliebener Modellstand eines hart beendeten Laufs entfernt: {name}")
        missing = environment.missing()
        if missing:
            raise _Failure(PACKAGES, f"Es fehlt: {', '.join(missing)}")
        examples = self._timed("scan", self._scan)
        used = self._timed("merkmale", lambda: self._features(examples))
        model, split = self._timed("training", lambda: self._training(used))
        quality = self._timed("bewertung", lambda: self._evaluation(model, used, split))
        version = self._timed("speichern", lambda: self._save(model, used, split, quality))
        self.last["version"] = version
        text = f"Neues Modell aus {self.last['trained']} Tracks gebaut (noch nicht aktiv)."
        notes = notes_text(getattr(model, "notes", []))
        return text if notes is None else f"{text} {notes}"

    def _timed(self, phase: str, work: Callable[[], Any]) -> Any:
        self._check_stop()
        index = trainstate.PHASES.index(phase)
        self._phase_started = self.clock()
        self.writer.update(force=True, phase=phase, phase_n=index + 1, unit=trainstate.UNITS[phase], done=0,
                           total=None, detail=None, eta_s=None, phase_started_at=trainstate.now_text())
        self._log(f"Phase {index + 1}/{len(trainstate.PHASES)}: {phase}")
        try:
            return work()
        finally:
            self.phases_s[phase] = round(self.clock() - self._phase_started, 3)

    # ------------------------------------------------------------------ phases

    def _scan(self) -> list[Any]:
        from autocue import library, trainset
        from autocue.audio_identity import DigestCache
        from autocue.ledger import Ledger
        from autocue.scancache import ScanCache

        root = paths.LIBRARY_ROOT
        if root is None or not Path(root).is_dir():
            raise _Failure(INTERNAL, f"Die Library {root} gibt es nicht")
        ledger = Ledger()
        ledger.check_not_lost()  # before the scan: without the ledger autocue's own cues would count as examples
        scans = ScanCache(library_root=Path(root), retried=self._renamed_late)
        first: list[float] = []

        def tick(n: int, total: int, _path: object) -> None:
            # called before file n: n - 1 files are done. eta_s only while every one of them was read;
            # once one came from the scan cache, nothing tells how many of the rest will.
            if not first:
                first.append(self.clock())
            eta = None if scans.hits else self._eta(first[0], n - 1, total - (n - 1))
            self._progress(n, total, eta=eta)

        scan = trainset.scan_library(root, scans=scans, progress=tick)
        self._check_stop()  # the scan asks before each file; this is the check after the last one
        selection = trainset.select(scan, ledger, library_root=Path(root), scans=scans,
                                    digests=DigestCache(retried=self._renamed_late))
        examples = list(selection.examples)
        library.write_index(examples, self.folder / trainstate.INDEX_FILE, retried=self._renamed_late)
        self.last["examples"] = len(examples)
        minimum = trainset.minimum_examples()
        self._log(f"Library {root}: {len(scan.records)} MP3, {len(examples)} Lernbeispiele (mindestens {minimum})")
        if len(examples) < minimum:
            raise _Failure(TOO_FEW, f"Zu wenige Lernbeispiele: {len(examples)} (mindestens {minimum}).")
        return examples

    def _features(self, examples: list[Any]) -> _Used:
        from autocue import features, trainset
        from autocue.dataset import CLASS_CUE_NAME, bar_labels, read_features

        cache = trainstate.features_dir()
        pending = features.pending_records(examples, cache)
        ready = len(examples) - len(pending)
        self._progress(ready, len(examples), eta=None)
        started = self.clock()

        def tick(event: object) -> None:
            # eta_s from the tracks computed now only: the cached ones cost next to nothing
            if isinstance(event, TrackDone):
                self._progress(ready + event.done, len(examples),
                               eta=self._eta(started, event.done, len(pending) - event.done))

        entries = features.run_batch(pending, cache, progress=tick) if pending else []
        failed = {entry.id: entry.error for entry in entries if not entry.ok}
        for tid, error in failed.items():
            self._log(f"übersprungen {tid}: {error}")
        used, named = [], {name: 0 for name in CLASS_CUE_NAME if name}
        for record in examples:
            if record.id in failed:
                continue
            try:
                bars = read_features(features.cache_path(record.id, cache)).bar_index
            except (OSError, ValueError, KeyError) as exc:
                self._log(f"übersprungen {record.rel_path}: Merkmale nicht lesbar ({exc})")
                continue
            y_cue, y_name, _ = bar_labels(record.cues, bars)
            if not y_cue.any():
                self._log(f"übersprungen {record.rel_path}: nach dem Dekodieren kein Cue auf einem Takt")
                continue
            used.append(record)
            for class_id in y_name[y_name > 0]:
                named[CLASS_CUE_NAME[int(class_id)]] += 1
        self.last.update(skipped_files=len(examples) - len(used), named=named)
        minimum = trainset.minimum_examples()
        if len(used) < minimum:  # the minimum counts with the tracks that are left
            raise _Failure(TOO_FEW, f"Zu wenige Lernbeispiele nach dem Merkmalsschritt: {len(used)} von "
                                    f"{len(examples)} ({len(examples) - len(used)} übersprungen; mindestens {minimum}).")
        return _Used(used, len(examples) - len(used), named)

    def _training(self, used: _Used) -> tuple[Any, Any]:
        from autocue import fitcontrol, folds, trainset
        from autocue.dataset import Dataset
        from autocue.ensemble import RECIPE as DEFAULT_RECIPE
        from autocue.ensemble import EnsembleModel

        assignment = folds.assign_folds(used.records, test_fraction=trainset.TEST_FRACTION)
        held = assignment.ids(folds.TEST_FOLD)
        train_ids = sorted(tid for tid, fold in assignment.folds.items() if fold != folds.TEST_FOLD)
        train_folds = {assignment.folds[tid] for tid in train_ids}
        self.last.update(trained=len(train_ids), held_out=len(held))
        if len(held) < 2 or len(train_folds) < 2:
            raise _Failure(TOO_FEW, f"Zu wenige verwertbare Lernbeispiele: {len(used.records)} nach dem "
                                    f"Merkmalsschritt ({len(held)} zurückgehalten, Training aus {len(train_folds)} "
                                    "Gruppen; nötig sind 2 und 2).")
        dataset = Dataset(used.records, assignment, trainstate.features_dir())
        train = [dataset.load_track(tid) for tid in train_ids]
        self._decide_device()
        recipe = tuple(RECIPE if RECIPE is not None else DEFAULT_RECIPE)
        if self.device != "cuda":
            recipe = tuple(_on_cpu(component) for component in recipe)
        threads = fitcontrol.set_fit_threads()  # after run_batch: its workers ran with one thread each
        self._log(f"Training auf {self.device} mit {threads} Threads: {len(train)} Tracks, "
                  f"{len(held)} zurückgehalten, Komponenten {', '.join(c.name for c in recipe)}")
        self.writer.update(force=True, total=len(recipe), done=0, device=self.device,
                           device_problem=self.device_problem)
        model = EnsembleModel(recipe, log=self._log)
        model.fit(train, progress=self._fit_event)
        if model.notes and self.device == "cuda":
            self.device_problem = device.OUT_OF_MEMORY
        self.writer.update(force=True, done=len(recipe), device_problem=self.device_problem,
                           detail=notes_text(model.notes))
        return model, (dataset, held, train)

    def _evaluation(self, model: Any, used: _Used, split: tuple[Any, list[str], list[Any]]) -> dict[str, Any] | None:
        from autocue import decode, evaluate, predict
        from autocue.baselines import PriorModel

        dataset, held, train = split
        production = predict.Production(model, decode.load_default_params(), {}, self.folder, MODEL_CLASS)
        model.on_moved = self._moved
        prior = PriorModel()
        prior.fit(train)
        by_id = {record.id: record for record in used.records}
        ours: dict[str, list[Any]] = {}
        simple: dict[str, list[Any]] = {}
        for n, tid in enumerate(held, 1):
            self._progress(n - 1, len(held))
            record = by_id[tid]
            track_input, _ = predict.input_for_record(record, trainstate.features_dir())
            ours[tid] = predict.propose(production, track_input, end_ms=record.duration_s * 1000.0 - 1.0)
            simple[tid] = prior.predict(track_input)
        self._progress(len(held), len(held))
        ranges = {tid: dataset.bar_range(tid, final=True) for tid in held}
        report = evaluate.evaluate(ours, by_id, bar_ranges=ranges)
        baseline = evaluate.evaluate(simple, by_id, bar_ranges=ranges)
        quality = quality_of(report, baseline)
        self.last["quality"] = quality
        self._log(f"Qualität auf {len(held)} zurückgehaltenen Tracks: {quality}")
        return quality

    def _save(self, model: Any, used: _Used, split: tuple[Any, list[str], list[Any]], quality: Any) -> str:
        from autocue import decode, predict
        from autocue.features import FEATURE_VERSION

        dataset, held, train = split
        version = registry.new_version_id()
        self.stage = registry.stage_dir(version)
        active = registry.active().ref
        self.last["active_before"] = None if active is None else {
            "version": active.id, "quality": _stored_quality(active)}
        meta = {"run": self.run, "trained": len(train), "held_out": len(held), "quality": quality}
        predict.save_production(model, decode.load_default_params(), meta, self.stage, retried=self._renamed_late)
        self.writer.update(total=SAVE_STEPS, done=1)
        write_manifest(self.stage / registry.MANIFEST_FILE, manifest_rows(used.records, dataset),
                       retried=self._renamed_late)
        self.writer.update(done=2)
        self._check_stop()
        # version.json: the duration and the phases up to the commit (what follows is the status write)
        self.phases_s["speichern"] = round(self.clock() - self._phase_started, 3)
        duration_s = round(self.clock() - self._started, 3)
        registry.commit(version, {
            "status": registry.ACCEPTED, "parent": None if active is None else active.id, "run": self.run,
            "n_train": len(train), "held_out": len(held), "examples": self.last.get("examples"),
            "skipped_files": used.skipped, "named": used.named, "quality": quality, "cv_exact": None,
            "device": self.device, "device_problem": self.device_problem, "notes": list(getattr(model, "notes", [])),
            "feature_version": FEATURE_VERSION, "duration_s": duration_s, "phases_s": dict(self.phases_s),
        }, retried=self._renamed_late)  # patient; no stop check while it waits (the model is built)
        # two patient renames (version.json, then the folder) without a progress step between them:
        # done stays at 2 for up to 2 x state.RENAME_WAIT_S when both wait to the end
        self.committed = True
        self.writer.update(force=True, done=SAVE_STEPS)
        self._log(f"Modellversion {version} übernommen (nicht aktiviert)")
        return version

    # ------------------------------------------------------------------ progress, stop, device

    def _check_stop(self) -> None:
        if self.stop_file.exists():
            self._log("Stoppdatei gefunden: Lernlauf wird abgebrochen")
            raise TrainingStopped(str(self.stop_file))

    def _progress(self, done: int, total: int, *, eta: Any = _FROM_PHASE) -> None:
        """Progress of the phase; eta_s from its start and done (default), or as the caller measured it."""
        self._check_stop()
        if eta is _FROM_PHASE:
            eta = self._eta(self._phase_started, done, total - done)
        self.writer.update(done=done, total=total, eta_s=eta)

    def _eta(self, since: float, done: int, remaining: int) -> int | None:
        """Seconds left, extrapolated from done alike steps since since; None before the first one (contract 5)."""
        if self.writer.fields.get("unit") not in trainstate.ESTIMATED_UNITS or done <= 0 or remaining <= 0:
            return None
        return round((self.clock() - since) / done * remaining)

    def _fit_event(self, event: object) -> None:
        self._check_stop()
        if isinstance(event, ComponentStart):
            self.writer.update(force=True, done=event.index - 1, total=event.total, detail=event.name)
        elif isinstance(event, EpochDone):
            self.writer.update(detail=epoch_text(event, self._seen_again(event)))
        elif isinstance(event, ComponentRestart):
            self._restart(event)

    def _restart(self, event: ComponentRestart) -> None:
        """A component starts over on the CPU: say so now, not only when it is done (contract 5)."""
        self._restarted.add(event.component)
        if self.device == "cuda":
            self.device_problem = device.OUT_OF_MEMORY
        self.writer.update(force=True, detail=f"{event.component}: neu ohne Grafikkarte",
                           device_problem=self.device_problem)
        self._log(f"{event.component}: Grafikspeicher reicht nicht – die Komponente wird jetzt ohne Grafikkarte "
                  "neu gerechnet")
        self._log_cause(event.component, event.cause)

    def _moved(self, event: ComponentMoved) -> None:
        """A component moved to the CPU in the evaluation: device_problem and lauf.log at once (contract 5)."""
        if self.device == "cuda":
            self.device_problem = device.OUT_OF_MEMORY
        self.writer.update(force=True, device_problem=self.device_problem)
        self._log(f"{event.component}: Grafikspeicher reicht bei der Bewertung nicht – die Komponente rechnet ab jetzt "
                  "ohne Grafikkarte")
        self._log_cause(event.component, event.cause)

    def _log_cause(self, component: str, cause: str) -> None:
        """torch's whole message behind a fallback: only here, never in status.json, last or version.json."""
        if cause:
            self._log(f"{component}: Meldung von torch: {cause}")

    def _seen_again(self, event: EpochDone) -> bool:
        """True from the moment a component starts over (crnn on the CPU after the card ran out of memory)."""
        position = (event.member, event.epoch)
        before = self._epoch_seen.get(event.component)
        if before is not None and position <= before:
            self._restarted.add(event.component)
        self._epoch_seen[event.component] = position
        return event.component in self._restarted

    def _decide_device(self) -> None:
        if self.force_cpu:
            self.device, self.device_problem = "cpu", device.FORCED
        else:
            found = device.probe()
            self.device, self.device_problem = found["device"] or "cpu", found["problem"]
            self._log(f"Gerät: {found}")
        self.last.update(device=self.device, device_problem=self.device_problem)

    def _remove_stage(self) -> None:
        """Remove the staged version and what save_production builds next to it (<stage>.new, <stage>.old)."""
        if self.stage is None:
            return
        for folder in (self.stage, self.stage.with_name(self.stage.name + ".new"),
                       self.stage.with_name(self.stage.name + ".old")):
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)

    def _renamed_late(self, target: Path, attempts: int) -> None:
        """state.Retried: a file or folder of the run could be renamed only after a retry (Windows)."""
        self._log(f"Umbenennen nach {target} erst im {attempts}. Versuch gelungen (davor Zugriff verweigert, "
                  "z. B. weil ein Virenscanner die Dateien gerade las)")

    def _log(self, text: str) -> None:
        try:
            print(f"{trainstate.now_text()} {text}", flush=True)
        except OSError:
            pass


# --------------------------------------------------------------------------- helpers


def epoch_text(event: EpochDone, restarted: bool = False) -> str:
    """German detail of a finished epoch, e.g. "crnn: Teilmodell 2 von 3, Epoche 17 von 50"."""
    of = "von höchstens" if event.component == "structnet" else "von"  # structnet stops early
    member = f"Teilmodell {event.member} von {event.members}, " if event.members > 1 else ""
    again = "neu ohne Grafikkarte, " if restarted else ""
    return f"{event.component}: {again}{member}Epoche {event.epoch} {of} {event.epochs}"


def notes_text(notes: Sequence[str]) -> str | None:
    """The notes of the components as sentences (detail at the end of the training, last.message); None without one."""
    return " ".join(note if note.endswith(".") else f"{note}." for note in notes) or None


def quality_of(report: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any] | None:
    """last.quality from the reports of the model and of the simple rule (contract 5); None without any cue.

    evaluate counts 0 of 0 as F1 1.0; that is never shown as a quality figure.
    """
    from autocue import evaluate

    n_tracks, n_true = report["n_tracks"], report["n_true"]
    if not n_tracks or not n_true:
        return None
    delta = None  # too few held-out tracks for a range (DELTA_MIN_TRACKS), or not computable
    if n_tracks >= DELTA_MIN_TRACKS:
        try:
            compared = evaluate.compare_reports(baseline, report)
            delta = {"value": compared["delta"], "ci_low": compared["delta_ci95"][0],
                     "ci_high": compared["delta_ci95"][1]}
        except (ValueError, KeyError, IndexError):
            delta = None
    exact, simple = report["exact"], baseline["exact"]
    return {
        "precision": exact["precision"], "recall": exact["recall"], "f1": exact["f1"],
        "n_tracks": n_tracks, "n_cues": n_true,
        "proposed_per_track": round(report["n_pred"] / n_tracks, 3), "cues_per_track": round(n_true / n_tracks, 3),
        "baseline": {"precision": simple["precision"], "recall": simple["recall"], "f1": simple["f1"]},
        "delta_f1": delta,
    }


def remove_stale_stages() -> list[str]:
    """Remove the staged versions a run that died hard left in <state>/models/; their names.

    Call it only holding train.lock (see HARD DEATH in the module docstring). Committed versions
    and current.json do not match STALE_STAGE and stay.
    """
    folder = state.models_dir()
    if not folder.is_dir():
        return []
    removed = []
    for entry in sorted(folder.iterdir()):
        if STALE_STAGE.fullmatch(entry.name) and entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
            removed.append(entry.name)
    return removed


def manifest_rows(records: Sequence[Any], dataset: Any) -> list[dict[str, Any]]:
    """training_manifest.jsonl: every track of the run (training and held out) with its fold, sorted by id."""
    assignment = dataset.folds  # the FoldAssignment of the run (Dataset.folds)
    return [
        {"id": record.id, "rel_path": record.rel_path, "fold": assignment.folds[record.id],
         "group": assignment.groups[record.id], "cluster": record.genre_cluster, "origin": "hand",
         "fingerprint": registry.label_fingerprint(record)}
        for record in sorted(records, key=lambda r: r.id)
    ]


def write_manifest(path: Path, rows: Iterable[Mapping[str, Any]], *, retried: state.Retried | None = None) -> None:
    """training_manifest.jsonl: one JSON line per row, replacing path only when all are written (patiently).

    A file name that is not valid UTF-8 reaches rel_path as a lone surrogate; json_text writes it as
    \\udXXX, so the file stays UTF-8 and reads back as the same name (autocue.surrogates).
    """
    with state.atomic_writer(path, patient=True, retried=retried) as fh:
        for row in rows:
            fh.write(json_text(row) + "\n")


def _stored_quality(ref: registry.VersionRef) -> dict[str, Any] | None:
    """The quality figure stored when ref was built: version.json "quality" (precision, recall, f1, n_tracks)."""
    import json

    try:
        data = json.loads((ref.path / registry.VERSION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    quality = data.get("quality") if isinstance(data, dict) else None
    if not isinstance(quality, dict):
        return None
    return {key: quality.get(key) for key in ("precision", "recall", "f1", "n_tracks")}


LAST_ORDER = ("run", "finished_at", "result", "reason", "activated", "version", "message", "examples", "trained",
              "held_out", "named", "skipped_files", "device", "device_problem", "duration_s", "phases_s",
              "active_before", "quality")


def _ordered_last(last: dict[str, Any]) -> dict[str, Any]:
    """Every field of contract 5 (None where the run did not get there), in the contract's order."""
    return {key: last.get(key) for key in LAST_ORDER}


def _on_cpu(component: Any) -> Any:
    """The component as a _CpuComponent: its model is built for the CPU, whatever torch.cuda says."""
    from dataclasses import asdict

    return _cpu_component_class()(**asdict(component))


_CPU_CLASS: Any = None


def _cpu_component_class() -> Any:
    global _CPU_CLASS
    if _CPU_CLASS is None:
        from autocue.ensemble import Component

        class _CpuComponent(Component):
            """A recipe component whose model computes on the CPU (asdict and the saved recipe stay the same)."""

            def build(self) -> Any:
                model = super().build()
                if hasattr(model, "device"):
                    import torch

                    model.device = torch.device("cpu")
                return model

        _CPU_CLASS = _CpuComponent
    return _CPU_CLASS


def _pid() -> int:
    import os

    return os.getpid()


def _keep_awake(on: bool) -> bool:
    """Windows: keep the computer from sleeping while the run goes on (SetThreadExecutionState); True when set."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))
    except (AttributeError, OSError):
        return False
