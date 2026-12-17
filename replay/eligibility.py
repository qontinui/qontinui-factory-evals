"""The run's own eligibility check (plan Phase 11; DEFINITIONS.md section 8, "Sample"; SEAL.md sections 2 and 7).

A run decides its pool by checking every candidate `replay.eligibility_check_runs`
times, in the container image whose digest the evaluator commit pins
(replay/image.lock), and drops a candidate only when no run shows its tests
failing at the base and passing at the head. One run of the check:

- **base**: a fresh truncated clone at the base with the withheld tests laid
  over it, exactly as the scorer scores an empty patch (replay/score.py). It
  shows "fails at base" when every entry point finished and at least one
  exited non-zero.
- **head**: a fresh truncated clone at the head (the tests are there
  natively). It shows "passes at head" when every entry point exited 0.

Both sides run with the task's dependencies (prefetched once per task with
network and mounted read-only, replay.score.DependencyCache, when the executor
has one; their cache key is in every run's log). The base runs pytest with
`--noconftest` unless the withheld set carries the head's conftest.py, and so
does the head (both take `replay.score.pytest_noconftest`, the scorer's own
decision, so every pytest run of the check has exactly the scorer's flags); the
head runs its own tree as it is.

A run shows the candidate eligible when both hold. A timeout anywhere shows
neither. Every run's log is kept, for the dropped candidates' record (SEAL.md
section 6, "Run": "the dropped candidates, with the log of every run of the
check") and for the audit's re-check (`replay.audit_recheck_runs`, the same
function with another count).

The report names the image digest the check ran in and the sha256 of the
candidate and eligible lists (`list_sha256`: the sorted task ids, one per line,
each line ending in a newline, UTF-8).

    python -m replay.eligibility --candidates <tasks.jsonl> --clone <owner/repo>=<clone> ...
        --work <dir> --out <report.json> [--runs N] [--timeout S]

The CLI runs only in the pinned image (DockerExecutor); it refuses while
replay/image.lock names no digest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

from replay.census import force_rmtree
from replay.regress import thresholds
from replay.score import (DEFAULT_TIMEOUT, DockerExecutor, ImageNotPinned, overlay, pytest_noconftest,
                          run_task_tree, withheld_for)
from replay.task import Task, load_tasks, truncated_clone


def list_sha256(task_ids) -> str:
    """sha256 of the sorted task ids, one per line, newline-terminated, UTF-8."""
    return hashlib.sha256("".join(f"{t}\n" for t in sorted(task_ids)).encode("utf-8")).hexdigest()


def check_once(task: Task, executor, clone: Path, work: Path, timeout: int) -> dict:
    """One run of the check on one candidate: both sides' runs and what they show."""
    deps = executor.dependencies(task, clone, work) if hasattr(executor, "dependencies") else None
    holder = Path(tempfile.mkdtemp(prefix="replay-elig-", dir=work))
    try:
        base_tree = truncated_clone(clone, task.base, holder / "base", depth=1)
        files = withheld_for(task, clone)
        overlay(base_tree, files)
        noconftest = pytest_noconftest(files)
        base_status, base_runs = run_task_tree(base_tree, task, executor, timeout, deps=deps, noconftest=noconftest)
        head_tree = truncated_clone(clone, task.head, holder / "head", depth=1)
        head_status, head_runs = run_task_tree(head_tree, task, executor, timeout, deps=deps, noconftest=noconftest)
    finally:
        force_rmtree(holder)
    fails_at_base = base_status == "fail"
    passes_at_head = head_status == "pass"
    return {"base_status": base_status, "head_status": head_status, "fails_at_base": fails_at_base,
            "passes_at_head": passes_at_head, "eligible": fails_at_base and passes_at_head,
            "base_runs": base_runs, "head_runs": head_runs, "dependencies": deps}


def check_candidate(task: Task, executor, clone: Path, work: Path, runs: int,
                    timeout: int = DEFAULT_TIMEOUT) -> dict:
    """`runs` runs of the check; kept when any run shows the candidate eligible."""
    logs = [check_once(task, executor, clone, work, timeout) for _ in range(runs)]
    return {"task_id": task.task_id, "kept": any(r["eligible"] for r in logs),
            "eligible_runs": sum(1 for r in logs if r["eligible"]), "runs": logs}


def run_check(tasks: list[Task], executor, clones: dict[str, Path], work: Path, runs: int | None = None,
              timeout: int = DEFAULT_TIMEOUT) -> dict:
    """The check over every candidate: the eligible list, the dropped list with every run's
    log, the executor (image digest) and the lists' sha256s."""
    if runs is None:
        runs = thresholds()["replay"]["eligibility_check_runs"]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    checked = [check_candidate(t, executor, Path(clones[t.repo]), work, runs, timeout) for t in tasks]
    eligible = sorted(c["task_id"] for c in checked if c["kept"])
    dropped = sorted((c for c in checked if not c["kept"]), key=lambda c: c["task_id"])
    candidates = [t.task_id for t in tasks]
    desc = executor.describe()
    return {
        "schema": "replay-eligibility-check/1",
        "runs_per_candidate": runs,
        "executor": desc,
        "image_digest": desc.get("image_digest"),
        "candidates": sorted(candidates),
        "candidates_sha256": list_sha256(candidates),
        "eligible": eligible,
        "eligible_sha256": list_sha256(eligible),
        "dropped": dropped,
        "kept_logs": {c["task_id"]: [{k: r[k] for k in ("base_status", "head_status", "eligible")}
                                     for r in c["runs"]] for c in checked if c["kept"]},
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m replay.eligibility", description=__doc__.split("\n\n")[0])
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--clone", action="append", default=[], help="owner/repo=<path to the scorer's clone>")
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--runs", type=int, default=None)
    ap.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    args = ap.parse_args(argv)
    try:
        executor = DockerExecutor()
    except ImageNotPinned as exc:
        print(f"eligibility: refused: {exc}", file=sys.stderr)
        return 2
    clones = dict(c.split("=", 1) for c in args.clone)
    tasks = load_tasks(Path(args.candidates))
    missing = sorted({t.repo for t in tasks} - set(clones))
    if missing:
        print(f"eligibility: no --clone for {missing}", file=sys.stderr)
        return 2
    report = run_check(tasks, executor, {k: Path(v) for k, v in clones.items()}, Path(args.work), args.runs,
                       args.timeout)
    Path(args.out).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"eligibility: {len(report['eligible'])} eligible, {len(report['dropped'])} dropped, "
          f"image {report['image_digest']}, eligible sha256 {report['eligible_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
