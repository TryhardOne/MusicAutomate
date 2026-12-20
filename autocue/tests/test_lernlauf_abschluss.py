"""The end of a training run and the timer of status.json (contract Einrichtung 4).

StatusWriter holds back an update that comes within a second of the last write and lets a timer
thread write it later. When the run ends, that timer may fire while the run puts its closing
fields together (state "beendet", the progress fields null, "last"). The closing fields and the
final write are one step for the timer: status.json never shows a half closed state (still
"laeuft", but without phase and progress), and the last thing written is the final state.
"""

import json
import threading

from autocue import paths, train, trainstate


class _Fields(dict):
    """The writer's fields; fires the "timer" at the moment the run merges its closing fields."""

    def __init__(self, writer: "Racing", fields: dict) -> None:
        super().__init__(fields)
        self.writer = writer

    def update(self, *args, **kwargs) -> None:
        merged = dict(*args, **kwargs)
        closing = merged.get("state") == trainstate.FINISHED or (
            "phase" in merged and all(value is None for value in merged.values()))
        super().update(merged)
        if closing and self.writer.racer is None:
            # a held back update is still waiting, and its timer fires right now
            self.writer.closing_began = len(self.writer.seen)
            self.writer._pending = True
            self.writer.racer = threading.Thread(target=self.writer._flush, daemon=True)
            self.writer.racer.start()
            self.writer.racer.join(0.5)  # it writes at once - or waits for the lock the run holds


class Racing(trainstate.StatusWriter):
    """A StatusWriter that records every write and lets a timer flush race the end of the run."""

    instances: list["Racing"] = []

    def __init__(self, fields, **kwargs) -> None:
        super().__init__(fields, **kwargs)
        self.fields = _Fields(self, self.fields)
        self.seen: list[tuple[bool, str | None, str | None]] = []
        self.closing_began: int | None = None
        self.racer: threading.Thread | None = None
        Racing.instances.append(self)

    def _write(self, final: bool) -> bool:
        self.seen.append((final, self.fields.get("state"), self.fields.get("phase")))
        return super()._write(final)


def test_a_timer_write_cannot_fall_between_the_closing_fields_and_the_final_write(tmp_path, monkeypatch):
    root = tmp_path / "Library"  # no track: the run ends in its first phase
    root.mkdir()
    monkeypatch.setattr(paths, "LIBRARY_ROOT", root)
    monkeypatch.setenv(paths.PLATFORM_ENV, "win32")
    monkeypatch.setattr(Racing, "instances", [])
    monkeypatch.setattr(trainstate, "StatusWriter", Racing)
    run = trainstate.new_run_id()
    trainstate.run_dir(run).mkdir(parents=True)

    assert train.child_main(run) == train.EXIT_NOT_DONE

    (writer,) = Racing.instances
    assert writer.racer is not None, "the run never merged closing fields"
    writer.racer.join(10)
    assert not writer.racer.is_alive()
    after = writer.seen[writer.closing_began:]
    assert after == [(True, trainstate.FINISHED, None)], after  # no write of a half closed state, nothing after the end
    status = json.loads(trainstate.status_path().read_text(encoding="utf-8"))
    assert status["state"] == trainstate.FINISHED and status["phase"] is None
    assert status["last"]["run"] == run and status["last"]["result"] == trainstate.FAILED


def test_finish_merges_the_closing_fields_and_writes_the_final_state(tmp_path):
    path = tmp_path / "status.json"
    writer = trainstate.StatusWriter({"state": trainstate.RUNNING, "phase": "scan", "done": 3}, path=path)
    assert writer.update(force=True) is True
    assert writer.update(done=4) is False  # held back: a timer is waiting now

    assert writer.finish({"state": trainstate.FINISHED, "phase": None, "done": None}) is True

    writer._flush()  # a late timer writes nothing
    document = json.loads(path.read_text(encoding="utf-8"))
    assert (document["state"], document["phase"], document["done"]) == (trainstate.FINISHED, None, None)
    assert writer.writes == 2 and writer.failures == 0
