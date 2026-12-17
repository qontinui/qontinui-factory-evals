"""The planted-regression arm (plan Phase 11; DEFINITIONS.md section 8, "Runs" and "Calibration").

The calibration run's third arm is g0 degraded under the run's seed: on
`replay.planted_regression_task_share` of the run's tasks, rounded to whole
tasks, its patch is replaced by an empty patch. An eligible task's tests fail
at its base, so an empty patch scores "fail", and the degraded arm's expected
success is g0's times (1 - share) (THRESHOLDS.toml `[replay]`).

Which tasks: the run's task ids, deduplicated and sorted, then
`seal.seed.stream(seed, "regress").sample(ids, k)` with
k = `whole_tasks(share, n)`, half rounded up (`floor(share * n + 0.5)`), the
one rounding rule the replay uses for "rounded to whole tasks". The same seed
and task list always give the same set; nothing else is read.

    python -m replay.regress --seed <64 hex> --task <id> [--task <id>]... [--tasks-file <file>] [--share S]

prints the sabotaged set as JSON (sorted), with k and n.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tomllib
from pathlib import Path

from replay.census import ROOT

STREAM_LABEL = "regress"


def thresholds(path: Path = ROOT / "THRESHOLDS.toml") -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def whole_tasks(share: float, n: int) -> int:
    """`share` of `n` tasks, rounded to a whole task, half up."""
    if not 0 <= share <= 1:
        raise ValueError(f"share {share} outside [0, 1]")
    return min(n, int(math.floor(share * n + 0.5)))


def sabotaged_tasks(task_ids, seed_hex: str, share: float | None = None) -> set[str]:
    """The tasks whose degraded-arm patch is emptied: `whole_tasks(share, n)` of the sorted
    distinct ids, drawn from the seed's "regress" stream. `share` defaults to THRESHOLDS."""
    from seal.seed import stream
    if share is None:
        share = thresholds()["replay"]["planted_regression_task_share"]
    ids = sorted(set(task_ids))
    k = whole_tasks(share, len(ids))
    return set(stream(seed_hex, STREAM_LABEL).sample(ids, k))


def degrade(patch_by_task: dict[str, str], sabotaged: set[str]) -> dict[str, str]:
    """The degraded arm's patches: the base arm's, with an empty patch on every sabotaged task."""
    unknown = set(sabotaged) - set(patch_by_task)
    if unknown:
        raise ValueError(f"sabotaged tasks with no patch: {sorted(unknown)}")
    return {t: ("" if t in sabotaged else p) for t, p in patch_by_task.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m replay.regress", description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", required=True, help="the run seed, 64 hex")
    ap.add_argument("--task", action="append", default=[], help="a task id (repeatable)")
    ap.add_argument("--tasks-file", help="a file of task ids, one per line, or JSON lines with task_id")
    ap.add_argument("--share", type=float, default=None, help="default: THRESHOLDS [replay] share")
    args = ap.parse_args(argv)
    ids = list(args.task)
    if args.tasks_file:
        for line in Path(args.tasks_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                ids.append(json.loads(line)["task_id"] if line.startswith("{") else line)
    if not ids:
        ap.error("no tasks")
    share = args.share if args.share is not None else thresholds()["replay"]["planted_regression_task_share"]
    chosen = sabotaged_tasks(ids, args.seed, share)
    json.dump({"seed": args.seed, "share": share, "n": len(set(ids)), "k": len(chosen),
               "sabotaged": sorted(chosen)}, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
