"""The design simulation behind the replay numbers in THRESHOLDS.toml.

It reads no factory data: every input is synthetic. Each trial draws the
success probabilities of a run's tasks (30 by default; see `--tasks` below)
from a Beta distribution, draws three replicate results per task and arm from
them, builds the arms the way DEFINITIONS.md sections 8 and 9 build them, and
runs the comparison of section 8 on them:

- the planted regression: the degraded arm fails every replicate on a share of
  the tasks, and the design power is the share of trials in which it falls;
- the noise arm: a second copy of the base arm, under the sign-flip test and,
  for contrast, under a percentile bootstrap of the mean difference;
- condition 2 of section 9, and the verdict table of section 8: g1 gains by
  passing every replicate on some of the tasks, and g2 gains the same way on
  some further tasks. The verdict table's four planted truths are: nothing
  improves (g1 and g2 gain on no task), and, from the calibration's planted
  gain on 15 of the 30 tasks, the second gain stops, is half as large
  (rounded down) or is as large. From a gain on 10 tasks, the second gain is
  as large or twice as large. Each reports the median half-width of the
  interval of e, how often condition 2 holds and fails, and the share of
  trials giving each verdict that section 9's order of decision can give when
  conditions 3 and 4 hold: plateau, compounding, improvement-loop, unknown
  with reason second_gain_unresolved, and unknown with reason
  outside_verdict_set. Each share carries its Monte Carlo standard error, or,
  for a share of 0 or 1, whose standard error is 0, its one-sided 0.95 bound.

It needs numpy, which the tests do not install:

    python design/power_sim.py [--trials N] [--seed S] [--tasks N]

`--tasks` sets the number of tasks per run (default 30, the registered
`replay.tasks_per_run`). The planted truths are fixed as shares of the tasks,
so a different size keeps their meaning: the calibration's planted gain is
`replay.planted_regression_task_share` of the tasks (15 of 30), the half-size
second gain is half of it rounded down (7 of 30), the smaller first gain is a
third of the tasks, rounded (10 of 30), and the larger second gain twice that
(20 of 30). The first gain is capped at half the tasks and the larger second
gain at the tasks left, so the two always fit in the run. At 30 tasks these are the counts the registered figures used, and
the output is unchanged. Plan Phase 10 runs it at the design size its census
names.

The output is fixed for a seed. Each distribution draws from numpy's legacy
RandomState(seed + its index), whose streams numpy keeps unchanged across
releases, so the three can run in parallel without changing a number. Every
test statistic is computed in integers.
"""

from __future__ import annotations

import argparse
import multiprocessing

try:
    import numpy as np
except ModuleNotFoundError:  # scenarios() is used by the tests, which do not install numpy
    np = None

TASKS = 30
PLANTED_SHARE = 0.5
REPLICATES = 3
ALPHA = 0.05
PERMUTATIONS = 2000
BOOTSTRAP = 2000
# Interval shifts in hundredths. Only the interval of e is computed here, and
# each e_i lies in [-2, 2], so its grid runs from -2 to 2 in steps of 0.01.
GRID_E = np.arange(-200, 201, dtype=np.int64) if np is not None else None
DISTRIBUTIONS = (
    ("Beta(1, 1), mean 0.5", 1.0, 1.0),
    ("Beta(2, 2), mean 0.5", 2.0, 2.0),
    ("Beta(1.5, 3.5), mean 0.3", 1.5, 3.5),
)
REGRESSION_SHARES = (0.2, 0.3, 0.4, 0.5)
# Condition 2: (tasks g1 gains on, further tasks g2 gains on). The first three
# start from the calibration's planted gain, planted_regression_task_share of
# the tasks, and are three of the verdict table's planted truths: the second
# gain stopped, half as large (rounded down) and as large. The next two start
# from a smaller gain, to show how large a second gain condition 2 needs. The
# last is the fourth truth, nothing improves. It comes last because each
# scenario draws from the same stream in turn, so appending it changed no
# earlier draw.
def scenarios(tasks: int) -> tuple[tuple[int, int], ...]:
    """The condition 2 scenarios for a run of `tasks` tasks, as shares of the tasks.

    At 30 tasks: ((15, 0), (15, 7), (15, 15), (10, 10), (10, 20), (0, 0)).
    """
    # Capped so that a first gain plus a second gain never needs more tasks than
    # the run has (rounding alone would ask for 4 of 3, or 7 + 14 of 20).
    first = min(round(PLANTED_SHARE * tasks), tasks // 2)
    small = round(tasks / 3)
    return ((first, 0), (first, first // 2), (first, first), (small, small),
            (small, min(2 * small, tasks - small)), (0, 0))


SECOND_GAIN_SCENARIOS = scenarios(TASKS)
MARGINS = (0.05, 0.10)
# The verdicts conditions 1 and 2 decide when conditions 3 and 4 hold.
VERDICTS = ("plateau", "compounding", "improvement-loop", "second_gain_unresolved", "outside_verdict_set")


def pass_counts(rng: np.random.RandomState, p: np.ndarray, planted: np.ndarray | None = None) -> np.ndarray:
    """Passes per task over REPLICATES runs; a planted task passes every one."""
    counts = rng.binomial(REPLICATES, p).astype(np.int64)
    if planted is not None:
        counts = np.where(planted, REPLICATES, counts)
    return counts


def sign_matrix(rng: np.random.RandomState) -> np.ndarray:
    return rng.randint(0, 2, size=(PERMUTATIONS, TASKS)).astype(np.int64) * 2 - 1


def test_at_zero(rng: np.random.RandomState, x: np.ndarray) -> tuple[float, int]:
    """The section 8 test at shift 0 on per-task differences x, in units of 1/REPLICATES.

    Returns p(0) and the sum of x, whose sign is the direction.
    """
    total = int(x.sum())
    draws = sign_matrix(rng) @ x
    hits = int(np.count_nonzero(np.abs(draws) >= abs(total)))
    return (1 + hits) / (1 + PERMUTATIONS), total


def test_with_interval(
    rng: np.random.RandomState, x: np.ndarray
) -> tuple[float, int, int | None, int | None]:
    """As test_at_zero, plus the interval's lower and upper bounds in hundredths, on GRID_E.

    For the shift k / 100, the statistic sum(s_i * (d_i - k / 100)) is scaled by
    100 * REPLICATES so that it stays an integer.
    """
    signs = sign_matrix(rng)
    total = int(x.sum())
    hits0 = int(np.count_nonzero(np.abs(signs @ x) >= abs(total)))
    a = signs @ (100 * x)
    b = signs.sum(axis=1)
    drawn = np.abs(a[:, None] - REPLICATES * GRID_E[None, :] * b[:, None])
    observed = np.abs(100 * total - REPLICATES * GRID_E * TASKS)
    hits = np.count_nonzero(drawn >= observed[None, :], axis=0)
    kept = GRID_E[(1 + hits) / (1 + PERMUTATIONS) > ALPHA]
    if not kept.size:
        return (1 + hits0) / (1 + PERMUTATIONS), total, None, None
    return (1 + hits0) / (1 + PERMUTATIONS), total, int(kept.min()), int(kept.max())


def bootstrap_rejects(rng: np.random.RandomState, x: np.ndarray) -> bool:
    """A percentile bootstrap of the mean difference, the method THRESHOLDS.toml rejects."""
    sums = x[rng.randint(0, TASKS, size=(BOOTSTRAP, TASKS))].sum(axis=1)
    low, high = np.quantile(sums, [ALPHA / 2, 1 - ALPHA / 2])
    return bool(low > 0 or high < 0)


def falls(p: float, total: int) -> bool:
    return p <= ALPHA and total < 0


def rises(p: float, total: int) -> bool:
    return p <= ALPHA and total > 0


def flat(p: float, total: int) -> bool:
    return p > ALPHA


def verdict(rise01: bool, rise12: bool, all_flat: bool, condition_2: str) -> str:
    """Section 9's order of decision, with conditions 3 and 4 holding."""
    if all_flat:
        return "plateau"
    if rise01 and rise12:
        return {"holds": "compounding", "fails": "improvement-loop"}.get(condition_2, "second_gain_unresolved")
    return "outside_verdict_set"


def regression_power(rng: np.random.RandomState, a: float, b: float, share: float, trials: int) -> float:
    planted = round(share * TASKS)
    fell = 0
    for _ in range(trials):
        p = rng.beta(a, b, TASKS)
        base = pass_counts(rng, p)
        degraded = pass_counts(rng, p)
        sabotaged = np.zeros(TASKS, dtype=bool)
        sabotaged[rng.permutation(TASKS)[:planted]] = True
        degraded = np.where(sabotaged, 0, degraded)
        fell += falls(*test_at_zero(rng, degraded - base))
    return fell / trials


def noise_rates(rng: np.random.RandomState, a: float, b: float, trials: int) -> tuple[float, float]:
    """How often a copy of the base arm differs from it: sign-flip test, percentile bootstrap."""
    sign_flip = bootstrap = 0
    for _ in range(trials):
        p = rng.beta(a, b, TASKS)
        x = pass_counts(rng, p) - pass_counts(rng, p)
        sign_flip += test_at_zero(rng, x)[0] <= ALPHA
        bootstrap += bootstrap_rejects(rng, x)
    return sign_flip / trials, bootstrap / trials


def second_gain(
    rng: np.random.RandomState, a: float, b: float, first_tasks: int, more_tasks: int, trials: int
) -> tuple[dict[float, tuple[float, float, dict[str, float]]], float]:
    """Condition 2 and the verdicts per margin, and the median half-width of e's interval.

    Per margin: the shares of trials in which condition 2 holds and fails, and
    the share giving each of VERDICTS. Every trial runs all four comparisons,
    so the random stream never depends on an outcome.
    """
    half_widths = []
    held = {m: 0 for m in MARGINS}
    failed = {m: 0 for m in MARGINS}
    counts = {m: dict.fromkeys(VERDICTS, 0) for m in MARGINS}
    for _ in range(trials):
        p = rng.beta(a, b, TASKS)
        order = rng.permutation(TASKS)
        first = np.zeros(TASKS, dtype=bool)
        first[order[:first_tasks]] = True
        second = first.copy()
        second[order[first_tasks : first_tasks + more_tasks]] = True
        s0 = pass_counts(rng, p)
        s1 = pass_counts(rng, p, first)
        s2 = pass_counts(rng, p, second)
        t01 = test_at_zero(rng, s1 - s0)
        t12 = test_at_zero(rng, s2 - s1)
        t02 = test_at_zero(rng, s2 - s0)
        all_flat = flat(*t01) and flat(*t12) and flat(*t02)
        p0, total, low, high = test_with_interval(rng, s2 - 2 * s1 + s0)
        if low is not None:
            half_widths.append((high - low) / 200)
        for m in MARGINS:
            holds = low is not None and low >= -round(100 * m)
            fails = (not holds) and falls(p0, total)
            held[m] += holds
            failed[m] += fails
            condition_2 = "holds" if holds else "fails" if fails else "unresolved"
            counts[m][verdict(rises(*t01), rises(*t12), all_flat, condition_2)] += 1
    shares = {
        m: (held[m] / trials, failed[m] / trials, {v: n / trials for v, n in counts[m].items()})
        for m in MARGINS
    }
    return shares, float(np.median(half_widths))


def with_error(share: float, trials: int) -> str:
    """A share with its Monte Carlo standard error, sqrt(p (1 - p) / trials).

    A share of 0 or 1 has a standard error of 0, which reads as certainty, so it
    carries instead its one-sided bound at 1 - ALPHA: 1 - ALPHA ** (1 / trials),
    about 3 / trials (the rule of three), above 0 or below 1. Any other share
    that would print as 0.000 or 1.000 is printed to as many decimals as trials
    has digits, at least five, so it does not read as 0 or 1.
    """
    digits = max(5, len(str(trials)))
    bound = 1 - ALPHA ** (1 / trials)
    se = np.sqrt(share * (1 - share) / trials)
    if share == 0:
        return f"0.000 (upper bound {bound:.{digits}f})"
    if share == 1:
        return f"1.000 (lower bound {1 - bound:.{digits}f})"
    if f"{share:.3f}" in ("0.000", "1.000"):
        return f"{share:.{digits}f} (se {se:.{digits}f})"
    return f"{share:.3f} (se {se:.4f})"


def set_tasks(tasks: int) -> None:
    """Size every function below for `tasks` tasks. Each pool worker is a fresh
    process (the spawn context), so it is set again there, from the job."""
    global TASKS, SECOND_GAIN_SCENARIOS
    TASKS = tasks
    SECOND_GAIN_SCENARIOS = scenarios(tasks)


def run_distribution(job: tuple[int, int, int, int]) -> list[str]:
    index, trials, seed, tasks = job
    set_tasks(tasks)
    name, a, b = DISTRIBUTIONS[index]
    rng = np.random.RandomState(seed + index)
    lines = [f"\n{name}, RandomState({seed + index})"]
    for share in REGRESSION_SHARES:
        power = regression_power(rng, a, b, share, trials)
        lines.append(f"  planted regression share {share:.1f}: power {power:.3f}")
    sign_flip, bootstrap = noise_rates(rng, a, b, trials)
    lines.append(f"  noise arm moves: sign-flip {sign_flip:.3f}, percentile bootstrap {bootstrap:.3f}")
    for first_tasks, more_tasks in SECOND_GAIN_SCENARIOS:
        outcomes, half_width = second_gain(rng, a, b, first_tasks, more_tasks, trials)
        lines.append(
            f"  condition 2, g1 gains on {first_tasks} tasks, g2 on {more_tasks} more:"
            f" median half-width of the interval of e {half_width:.3f}"
        )
        for m, (holds, fails, verdicts) in outcomes.items():
            lines.append(
                f"  condition 2, g1 gains on {first_tasks} tasks, g2 on {more_tasks} more,"
                f" margin {m:.2f}: holds {holds:.3f}, fails {fails:.3f}"
            )
            lines.append(
                "    verdicts: " + ", ".join(f"{v} {with_error(verdicts[v], trials)}" for v in VERDICTS)
            )
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--trials", type=int, default=20000)
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--tasks", type=int, default=TASKS)
    args = parser.parse_args()
    if np is None:
        parser.error("needs numpy")
    if args.tasks < 3:
        parser.error("--tasks must be at least 3")
    set_tasks(args.tasks)
    print(f"tasks={TASKS} replicates={REPLICATES} alpha={ALPHA} sign_vectors={PERMUTATIONS}")
    print(f"bootstrap_resamples={BOOTSTRAP} trials={args.trials} seed={args.seed}", flush=True)
    jobs = [(index, args.trials, args.seed, args.tasks) for index in range(len(DISTRIBUTIONS))]
    with multiprocessing.get_context("spawn").Pool(len(jobs)) as pool:
        for lines in pool.map(run_distribution, jobs):
            print("\n".join(lines), flush=True)


if __name__ == "__main__":
    main()
