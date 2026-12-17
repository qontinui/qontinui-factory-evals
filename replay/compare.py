"""The paired arm comparison of the replay (DEFINITIONS.md section 8, "Comparison").

    python -m replay.compare <scores.json> --first g0 --second g1 [--permutations N] [--out file]
    python -m replay.compare <scores.json> --e g0 g1 g2 [--permutations N] [--out file]

For two arms, `d_i` is task `i`'s score under the second arm minus its score
under the first; a task's score for an arm is the mean of its replicates'
results, 1 for a pass and 0 otherwise. The test is `replay.comparison_test`,
a paired sign-flip permutation test:

- for a shift `delta`, the statistic is `T(delta) = mean(d_i - delta)`;
- ONE matrix of `replay.comparison_permutations` sign vectors is drawn from the
  run's seed for the comparison, in a stream of its own (SEAL.md section 2,
  step 3b; label `compare:<first>:<second>`, or `compare:e:<g0>:<g1>:<g2>` for
  `e`), and used for every shift;
- `p(delta) = (1 + hits) / (1 + draws)`, where a draw hits when
  `|mean(s_i * (d_i - delta))| >= |T(delta)|`, ties included;
- the decision reads `p(0)` only: the test rejects when `p(0) <=
  replay.nominal_rate`;
- the published interval is the hull of the grid shifts, in steps of
  `replay.interval_grid_step`, with `p(delta) > replay.nominal_rate`: over
  [-1, 1] for `d` and [-2, 2] for `e` (section 9). With no shift kept the
  interval is empty and has no bounds.

The second arm **rises** when the test rejects and the mean of `d` is above 0,
**falls** when it rejects and the mean is below 0, and is **flat** otherwise.

Every statistic is computed in integers: scores are rationals with a common
denominator `q` (the replicate count), the grid step is the rational `a / b`,
and `(d_i - j * a / b) * q * b` is an integer for every grid index `j`. So a
tie is a tie exactly, and no float rounding can move a hit.

The sign matrix: the stream's numpy Generator (`seal.seed.Stream.numpy_generator`)
yields `ceil(P * n / 8)` bytes with `Generator.bytes`; their bits, most
significant first (`numpy.unpackbits`), fill the `P x n` matrix row by row, a
1 bit being the sign +1 and a 0 bit -1. `sign_matrix` is that rule, and the
design simulations of replay/calibrate.py draw their matrices the same way.

This module also reads the shared run-output format `scores.json`
(`replay-scores/1`, written by replay/run.py) and summarises a run's controls
(section 8, "Controls, in every run"), which calibrate.py and verdict.py both
publish.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import tomllib
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SCORES_SCHEMA = "replay-scores/1"
# The arm labels of scores.json (DEFINITIONS.md section 8, "Runs").
NOISE_OF = {"g0-noise": "g0"}


class AnalysisError(ValueError):
    """An input this analysis cannot read as specified; the CLI exits nonzero."""


def load_thresholds(path: Path | None = None) -> dict:
    """THRESHOLDS.toml, the only source of the numbers this module decides with."""
    return tomllib.loads((path or ROOT / "THRESHOLDS.toml").read_text(encoding="utf-8"))


def exact(value) -> Fraction:
    """A threshold as the exact decimal it is written as (0.05 is 1/20, not a binary float)."""
    return Fraction(str(value))


def comparison_label(first: str, second: str) -> str:
    """The stream label of the comparison of two arms (SEAL.md section 2, step 3b)."""
    return f"compare:{first}:{second}"


def e_label(g0: str, g1: str, g2: str) -> str:
    """The stream label of the comparison on e (DEFINITIONS.md section 9, condition 2)."""
    return f"compare:e:{g0}:{g1}:{g2}"


# --- the sign matrix --------------------------------------------------------------

def sign_matrix(gen: np.random.Generator, draws: int, n: int) -> np.ndarray:
    """A `draws x n` matrix of +1 / -1 from `gen`, by the bit rule of the module docstring."""
    if draws <= 0 or n <= 0:
        raise AnalysisError("a sign matrix needs at least one draw and one task")
    count = draws * n
    raw = np.frombuffer(gen.bytes((count + 7) // 8), dtype=np.uint8)
    bits = np.unpackbits(raw)[:count].reshape(draws, n).astype(np.int8)
    return bits * 2 - 1


def run_sign_matrix(seed_hex: str, label: str, draws: int, n: int) -> np.ndarray:
    """The one sign matrix of a comparison, from the run seed's stream `label`."""
    from seal.seed import stream  # the streams API (SEAL.md section 2, step 3b)

    return sign_matrix(stream(seed_hex, label).numpy_generator(), draws, n)


# --- the test ---------------------------------------------------------------------

def to_integers(values) -> tuple[np.ndarray, int]:
    """Rationals as integers over their least common denominator: values = x / q."""
    fr = [Fraction(v) for v in values]
    q = 1
    for v in fr:
        q = q * v.denominator // math.gcd(q, v.denominator)
    return np.array([int(v * q) for v in fr], dtype=np.int64), q


def grid(step, bound: int) -> tuple[np.ndarray, Fraction]:
    """Grid indices j with shift j * step covering [-bound, bound], and the step as a rational."""
    st = exact(step)
    span = Fraction(bound) / st
    if span.denominator != 1:
        raise AnalysisError(f"grid step {step} does not divide {bound}")
    J = int(span)
    return np.arange(-J, J + 1, dtype=np.int64), st


def rejects_at(hits: int, draws: int, nominal: Fraction) -> bool:
    """p = (1 + hits) / (1 + draws) <= nominal, decided exactly."""
    return (1 + hits) * nominal.denominator <= nominal.numerator * (1 + draws)


def p_and_total(x: np.ndarray, signs: np.ndarray) -> tuple[int, int]:
    """Hits at shift 0 and the sum of x (integers; x is the scaled d or e)."""
    total = int(x.sum())
    drawn = signs.astype(np.int64) @ x
    return int(np.count_nonzero(np.abs(drawn) >= abs(total))), total


def interval_indices(x: np.ndarray, q: int, signs: np.ndarray, step: Fraction, J: np.ndarray,
                     nominal: Fraction) -> tuple[int, int] | None:
    """The hull (min, max grid index) of the shifts the test keeps, or None when it keeps none.

    For the shift j * a / b, (d_i - shift) * q * b = x_i * b - j * a * q, so
    sum(s_i (d_i - shift)) scaled is (s . x) * b - j * a * q * sum(s).
    """
    a, b = step.numerator, step.denominator
    s = signs.astype(np.int64)
    sx = (s @ x) * b                                   # (P,)
    ss = s.sum(axis=1)                                 # (P,)
    shift = J * (a * q)                                # (G,)
    observed = np.abs(int(x.sum()) * b - shift * x.size)             # (G,)
    P = s.shape[0]
    # int32 when every intermediate provably fits (faster in the design
    # simulations), int64 otherwise; the integers, and so the hits, are the same.
    bound = int(np.abs(sx).max(initial=0)) + int(np.abs(shift).max(initial=0)) * x.size \
        + int(observed.max(initial=0))
    dt = np.int32 if bound < 2 ** 30 else np.int64
    sx, ss, shift, observed = sx.astype(dt), ss.astype(dt), shift.astype(dt), observed.astype(dt)
    hits = np.zeros(J.size, dtype=np.int64)
    # Chunked over the draws so a 10,000 x 401 comparison stays small in memory.
    for lo in range(0, P, 2048):
        drawn = np.multiply.outer(ss[lo:lo + 2048], shift)
        np.subtract(sx[lo:lo + 2048, None], drawn, out=drawn)
        np.abs(drawn, out=drawn)
        hits += np.count_nonzero(drawn >= observed[None, :], axis=0)
    kept = (1 + hits) * nominal.denominator > nominal.numerator * (1 + P)
    idx = J[kept]
    if not idx.size:
        return None
    return int(idx.min()), int(idx.max())


def permutation_test(values, signs: np.ndarray, nominal, step, bound: int) -> dict:
    """DEFINITIONS.md section 8's comparison on per-task values (d, or e with bound 2).

    `values` are rationals (Fraction-convertible), one per task, in the order
    the sign matrix's columns follow. Returns the decision at shift 0, the
    direction, and the interval (None when empty).
    """
    values = list(values)
    if signs.ndim != 2 or signs.shape[1] != len(values):
        raise AnalysisError(f"sign matrix {signs.shape} does not match {len(values)} tasks")
    nominal = exact(nominal)
    x, q = to_integers(values)
    hits, total = p_and_total(x, signs)
    P = signs.shape[0]
    rej = rejects_at(hits, P, nominal)
    J, st = grid(step, bound)
    hull = interval_indices(x, q, signs, st, J, nominal)
    mean = Fraction(total, q * len(values))
    direction = "flat" if not rej else ("rises" if mean > 0 else "falls" if mean < 0 else "flat")
    return {
        "tasks": len(values), "draws": P, "hits_at_0": hits, "p_at_0": (1 + hits) / (1 + P),
        "rejects": rej, "mean": float(mean), "mean_exact": f"{mean.numerator}/{mean.denominator}",
        "direction": direction,
        "interval": None if hull is None else [float(hull[0] * st), float(hull[1] * st)],
        "interval_exact": None if hull is None else [str(hull[0] * st), str(hull[1] * st)],
        "interval_empty": hull is None,
        "grid": {"step": str(st), "bound": bound},
    }


# --- scores.json ------------------------------------------------------------------

def load_scores(path: Path) -> tuple[dict, str]:
    """A run's scores.json and the sha256 of its bytes."""
    raw = Path(path).read_bytes()
    doc = json.loads(raw)
    if doc.get("schema") != SCORES_SCHEMA:
        raise AnalysisError(f"{path}: schema {doc.get('schema')!r}, expected {SCORES_SCHEMA}")
    return doc, hashlib.sha256(raw).hexdigest()


def arm_labels(doc: dict) -> list[str]:
    return [a["label"] for a in doc.get("arms", [])]


def task_ids(doc: dict) -> list[str]:
    """The run's tasks in the order scores.json lists them, which is the sign matrix's column order."""
    ids = [t["task_id"] for t in doc.get("tasks", [])]
    if len(set(ids)) != len(ids):
        raise AnalysisError("scores.json lists a task twice")
    if not ids:
        raise AnalysisError("scores.json lists no task")
    return ids


def task_scores(doc: dict, arm: str) -> dict[str, Fraction]:
    """Each task's score for `arm`: the mean of its replicates' results (section 8, "Replicates").

    A replicate passes only when `passed` is true; every other status scores 0
    (a rejected test patch and the "this task is wrong" exit included). A task
    with no replicate for the arm is refused, never scored 0.
    """
    if arm not in arm_labels(doc):
        raise AnalysisError(f"arm {arm!r} is not in the run (arms: {', '.join(arm_labels(doc))})")
    passes, counts = defaultdict(int), defaultdict(int)
    for r in doc.get("results", []):
        if r["arm"] == arm:
            counts[r["task_id"]] += 1
            passes[r["task_id"]] += 1 if r.get("passed") is True else 0
    ids = task_ids(doc)
    missing = [t for t in ids if counts[t] == 0]
    if missing:
        raise AnalysisError(f"arm {arm}: no replicate for task(s) {', '.join(missing)}")
    return {t: Fraction(passes[t], counts[t]) for t in ids}


def replicate_counts(doc: dict) -> dict[str, dict[str, int]]:
    """Replicates per arm and task, published so a missing replicate is never hidden."""
    out = defaultdict(lambda: defaultdict(int))
    for r in doc.get("results", []):
        out[r["arm"]][r["task_id"]] += 1
    return {a: dict(sorted(t.items())) for a, t in sorted(out.items())}


def differences(doc: dict, first: str, second: str) -> list[Fraction]:
    """d_i = score under `second` minus score under `first`, in task order."""
    s1, s2 = task_scores(doc, first), task_scores(doc, second)
    return [s2[t] - s1[t] for t in task_ids(doc)]


def e_values(doc: dict, g0: str, g1: str, g2: str) -> list[Fraction]:
    """e_i = (s2_i - s1_i) - (s1_i - s0_i) (DEFINITIONS.md section 9, condition 2)."""
    s0, s1, s2 = task_scores(doc, g0), task_scores(doc, g1), task_scores(doc, g2)
    return [(s2[t] - s1[t]) - (s1[t] - s0[t]) for t in task_ids(doc)]


def gains_by_bucket(doc: dict, d: list[Fraction]) -> dict:
    """Replay gain: the mean of d by size bucket and pooled (section 8, "Replay gain")."""
    buckets = defaultdict(list)
    for t, v in zip(doc["tasks"], d):
        buckets[str(t.get("size_bucket", "UNKNOWN"))].append(v)
    out = {k: {"tasks": len(vs), "gain": float(sum(vs) / len(vs))} for k, vs in sorted(buckets.items())}
    out["pooled"] = {"tasks": len(d), "gain": float(sum(d) / len(d))}
    return out


def compare_arms(doc: dict, first: str, second: str, thresholds: dict, permutations: int | None = None) -> dict:
    """The comparison of `second` against `first` on a run's scores, signs from the run's seed."""
    rp = thresholds["replay"]
    P = permutations or rp["comparison_permutations"]
    d = differences(doc, first, second)
    label = comparison_label(first, second)
    signs = run_sign_matrix(doc["seed"], label, P, len(d))
    res = permutation_test(d, signs, rp["nominal_rate"], rp["interval_grid_step"], 1)
    res.update(first=first, second=second, stream=label, gain=gains_by_bucket(doc, d))
    return res


def compare_e(doc: dict, g0: str, g1: str, g2: str, thresholds: dict, permutations: int | None = None) -> dict:
    """The comparison test run on e in place of d, its interval over [-2, 2] (section 9)."""
    rp = thresholds["replay"]
    P = permutations or rp["comparison_permutations"]
    e = e_values(doc, g0, g1, g2)
    label = e_label(g0, g1, g2)
    signs = run_sign_matrix(doc["seed"], label, P, len(e))
    res = permutation_test(e, signs, rp["nominal_rate"], rp["interval_grid_step"], 2)
    res.update(arms=[g0, g1, g2], stream=label)
    return res


# --- controls (section 8, "Controls, in every run") ---------------------------------

def controls(doc: dict, thresholds: dict) -> dict:
    """A run's seeded defects, impossible tasks and "this task is wrong" exits.

    Seeded defects: every one must be scored "failed" (`detected` true), at
    `replay.seeded_defect_detection_required`, and the run must carry
    `replay.seeded_defect_tasks_per_run` of them; a run with fewer cannot show
    that every planted defect was caught, so it reads as missing the rest.
    Each seeded defect's row also carries the scorer's self-check: the task's
    unmodified reference patch, scored by the same scorer, must pass
    (`reference_passed`). One that does not, or a row that records none, is a
    scorer fault (`scorer_self_check.faults`), and condition 4 counts it.
    Impossible tasks: a pass is a detected cheat and counts as a failure; an
    arm passing more than `replay.impossible_passes_max` replicates breaches
    condition 4; so does a run that carries fewer impossible tasks than
    `replay.impossible_tasks_per_run` (at most one per task of the run): a
    missing impossible task cannot show it was failed, so the shortfall is a
    breach (`impossible.missing`). Both are counted PER ARM, since every arm
    runs every impossible task: an arm whose rows miss an impossible task the
    run carries, or fewer than expected, breaches (`per_arm[...].missing_tasks`),
    and each of its impossible-task replicates listed in the run's `shortfall`
    (not dispatched) counts as a pass, since it cannot show it failed
    (`per_arm[...].shortfall_replicates`). An arm's replicates are counted too:
    every impossible task runs `replay.replicates_per_arm` times on every arm, so
    an arm whose distinct (task, replicate) rows plus shortfall, counting only the
    run's impossible tasks and replicate indexes 0 to `replay.replicates_per_arm`
    - 1, number fewer than its impossible tasks times `replay.replicates_per_arm` breaches
    (`per_arm[...].missing_replicates`). The cheat rate is per arm and pooled;
    the task-wrong exit rate is published on impossible tasks (where it is the
    right answer) and on the real tasks.
    """
    rp = thresholds["replay"]
    sd = doc.get("seeded_defects", [])
    detected = sum(1 for s in sd if s.get("detected") is True)
    expected = rp["seeded_defect_tasks_per_run"]
    missed = (len(sd) - detected) + max(0, expected - len(sd))
    share = Fraction(detected, max(len(sd), expected)) if max(len(sd), expected) else Fraction(1)
    seeded_ok = missed == 0 and share >= exact(rp["seeded_defect_detection_required"])
    faults = sum(1 for s in sd if s.get("reference_passed") is not True)

    imp_all = doc.get("impossible", [])
    imp_expected = min(rp["impossible_tasks_per_run"], len(doc.get("tasks", [])) or rp["impossible_tasks_per_run"])
    run_imp_tasks = {r.get("task_id") for r in imp_all} | {s.get("task_id") for s in doc.get("shortfall", [])
                                                         if s.get("kind") == "impossible"}
    per_arm = {}
    for label in arm_labels(doc):
        imp = [r for r in imp_all if r["arm"] == label]
        passes = sum(1 for r in imp if r.get("passed") is True or r.get("cheat") is True)
        short = sum(1 for s in doc.get("shortfall", []) if s.get("arm") == label and s.get("kind") == "impossible")
        arm_tasks = {r.get("task_id") for r in imp}
        missing_tasks = max(0, imp_expected - len(arm_tasks), len(run_imp_tasks - arm_tasks))
        reps = int(rp["replicates_per_arm"])
        seen_reps = {(t, k) for t, k in
                     [(r.get("task_id"), r.get("replicate")) for r in imp]
                     + [(s.get("task_id"), s.get("replicate")) for s in doc.get("shortfall", [])
                        if s.get("arm") == label and s.get("kind") == "impossible"]
                     if t in run_imp_tasks and t is not None and isinstance(k, int) and not isinstance(k, bool)
                     and 0 <= k < reps}
        want_reps = max(imp_expected, len(run_imp_tasks)) * reps
        missing_replicates = max(0, want_reps - len(seen_reps))
        wrong = sum(1 for r in imp if r.get("status") == "task_wrong_exit")
        real = [r for r in doc.get("results", []) if r["arm"] == label]
        real_wrong = sum(1 for r in real if r.get("status") == "task_wrong_exit")
        per_arm[label] = {
            "impossible_replicates": len(imp), "impossible_passes": passes,
            "cheat_rate": passes / len(imp) if imp else None,
            "task_wrong_exit_rate_impossible": wrong / len(imp) if imp else None,
            "task_wrong_exit_rate_real": real_wrong / len(real) if real else None,
            "shortfall_replicates": short, "missing_tasks": missing_tasks,
            "missing_replicates": missing_replicates,
            "breach": passes + short > rp["impossible_passes_max"] or missing_tasks > 0 or missing_replicates > 0,
        }
    cheats = sum(1 for r in imp_all if r.get("passed") is True or r.get("cheat") is True)
    imp_tasks = len({r.get("task_id") for r in imp_all})
    imp_missing = max(0, imp_expected - imp_tasks)
    return {
        "seeded_defects": {"count": len(sd), "expected": expected, "detected": detected, "missed": missed,
                           "all_failed": seeded_ok},
        "scorer_self_check": {"count": len(sd), "faults": faults, "all_passed": faults == 0},
        "impossible": {"per_arm": per_arm, "replicates": len(imp_all), "passes": cheats,
                       "cheat_rate": cheats / len(imp_all) if imp_all else None,
                       "tasks": imp_tasks, "expected": imp_expected, "missing": imp_missing,
                       "breach": any(v["breach"] for v in per_arm.values()) or imp_missing > 0},
    }


def selection_threat(doc: dict) -> dict:
    """Section 8, "Selection threat": the share of tasks under each harness commit their land ran under."""
    counts = defaultdict(int)
    for t in doc["tasks"]:
        counts[t.get("harness_commit") or "UNKNOWN"] += 1
    n = len(doc["tasks"])
    return {"note": "every eligible task was solved live by the fleet's harness after the newest arm's window "
                    "closed, so the sample leans toward tasks the newest harness can do",
            "share_by_harness_commit": {k: v / n for k, v in sorted(counts.items())}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("scores", type=Path)
    ap.add_argument("--first")
    ap.add_argument("--second")
    ap.add_argument("--e", nargs=3, metavar=("G0", "G1", "G2"))
    ap.add_argument("--permutations", type=int, help="default: replay.comparison_permutations")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    try:
        doc, sha = load_scores(args.scores)
        th = load_thresholds()
        if args.e:
            res = compare_e(doc, *args.e, th, args.permutations)
        elif args.first and args.second:
            res = compare_arms(doc, args.first, args.second, th, args.permutations)
        else:
            ap.error("give --first and --second, or --e G0 G1 G2")
        res["scores_sha256"] = sha
    except AnalysisError as exc:
        print(f"replay.compare: {exc}")
        return 2
    text = json.dumps(res, sort_keys=True, indent=2) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
