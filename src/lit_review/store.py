"""JSONL storage under the project's data folder. Files are append-only; the latest record
per id counts."""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from litkit.results import Failure, StepResult

LEADS = "leads.jsonl"
FAILURES = "failures.jsonl"
DONE = "done"


def load(path: Path, model):
    if not path.exists():
        return []
    return [model.model_validate_json(line) for line in path.read_text().splitlines() if line.strip()]


def append(path: Path, items) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        for x in items:
            f.write(x.model_dump_json() + "\n")


def write(path: Path, items) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(x.model_dump_json() + "\n" for x in items))


def latest(items, key: Callable) -> dict:
    return {key(x): x for x in items}


def log_failures(data: Path, step: str, run_id: str, failures: list[Failure]) -> None:
    data.mkdir(parents=True, exist_ok=True)
    with (data / FAILURES).open("a") as f:
        for x in failures:
            f.write(json.dumps({"step": step, "run_id": run_id, **x.model_dump(mode="json")}) + "\n")


def save(data: Path, result: StepResult, out: str) -> StepResult:
    """A StepResult lives in memory only: its outputs, failures and leads are saved here."""
    append(data / out, result.outputs)
    append(data / LEADS, result.leads)
    log_failures(data, result.step, result.run_id, result.failures)
    return result


def done_ids(data: Path, step: str) -> set[str]:
    """Inputs a step has finished without failures (also those with no outputs)."""
    path = data / DONE / f"{step}.txt"
    return set(path.read_text().split()) if path.exists() else set()


def mark_done(data: Path, step: str, ids: list[str]) -> None:
    path = data / DONE / f"{step}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.writelines(f"{i}\n" for i in ids)


def save_complete(data: Path, result: StepResult, out: str, done_step: str, item_ids: list[str],
                  item_of: Callable) -> StepResult:
    """For steps with several outputs per input: an input with any failure keeps none of its
    outputs (it is retried on the next run); inputs without failures are marked done, also
    when they gave no outputs. item_of(output) is the input id the output came from."""
    failed = {f.item_id for f in result.failures}
    result.outputs = [o for o in result.outputs if item_of(o) not in failed]
    save(data, result, out)
    mark_done(data, done_step, [i for i in item_ids if i not in failed])
    return result
