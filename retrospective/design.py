"""The design simulation of the brief-version retrospective: how often its decision fires on made-up outcomes.

    python -m retrospective.design --snapshot <dir> --owed <owed.jsonl> [--truth <name>] [--trials N]

Uses only which days hold evaluated rows: the real flags are computed in memory to learn which rows are evaluated, then
dropped. The simulated flags are drawn here, at the prediction's assumed rates, under each planted truth:
  null         one rate throughout
  drift <x>    the log-odds take a daily normal step of sd x, blind to the change days
  shift <x>    at each real change day the log-odds move to the base plus a fresh normal draw of sd x

Per truth: the share of trials in which the registered rank test passes alone (`rank`), in which the calibrated p is at
most the nominal rate (`calibrated`), and in which the whole decision reads `effect`. The statistic is the one
retrospective/brief.py computes exactly, here in numpy floats, with a tolerance for ties; tests/test_retrospective.py
holds the two together.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from retrospective import brief

TIE = 1e-9
TRUTHS = ("null", "drift 0.15", "drift 0.3", "shift 0.5", "shift 1.0", "shift 1.5", "shift 2.0")


def masks(cut_sets: list[list[int]], days: int) -> np.ndarray:
    """(sets, segments, days) of 0/1: which days each segment of each set holds."""
    out = np.zeros((len(cut_sets), len(cut_sets[0]) + 1, days))
    for i, cuts in enumerate(cut_sets):
        edges = [0, *sorted(cuts), days]
        for j, (a, b) in enumerate(zip(edges, edges[1:])):
            out[i, j, a:b] = 1
    return out


def q_values(flags_by_day: np.ndarray, counts: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Q for every (outcome series, cut set). `flags_by_day` is (series, days)."""
    n = mask @ counts
    k = np.tensordot(flags_by_day, mask, axes=([1], [2]))
    share = np.divide(k * k, n, out=np.zeros_like(k), where=n > 0).sum(axis=2)
    total, rows = flags_by_day.sum(axis=1), counts.sum()
    scale = total * (rows - total)
    q = (share - (total * total / rows)[:, None]) * rows * rows
    return np.divide(q, scale[:, None], out=np.zeros_like(q), where=scale[:, None] > 0)


def shifted(flags: np.ndarray, day_of: np.ndarray, offsets: np.ndarray, days: int) -> np.ndarray:
    """(1 + offsets, days): flags per day unshifted, then with the row-ordered flags rotated by each offset."""
    rows = len(flags)
    series = np.stack([flags, *(np.roll(flags, int(o)) for o in offsets)])
    out = np.zeros((len(series), days))
    np.add.at(out, (np.repeat(np.arange(len(series)), rows), np.tile(day_of, len(series))), series.ravel())
    return out


def trial(prediction: dict, window: brief.Window, day_counts: dict[str, np.ndarray], truth: str, draws: int,
          shifts: int, rng: np.random.Generator) -> tuple[bool, bool, bool]:
    nominal, minimum = prediction["design"]["nominal_rate"], prediction["minimum_effect"]["value"]
    kind, _, size = truth.partition(" ")
    cut_sets = [window.changes] + [list(rng.choice(window.candidates, len(window.changes), replace=False))
                                   for _ in range(draws)]
    mask = masks(cut_sets, window.days)
    total, excess = 0, []
    for name, counts in day_counts.items():
        rate = prediction["design"]["assumed_rates"][name]
        level = np.full(window.days, np.log(rate / (1 - rate)))
        if kind == "drift":
            level += np.cumsum(rng.normal(0, float(size), window.days))
        elif kind == "shift":
            edges = [*window.changes, window.days]
            for a, b in zip(edges, edges[1:]):
                level[a:b] += rng.normal(0, float(size))
        day_of = np.repeat(np.arange(window.days), counts.astype(int))
        flags = (rng.random(len(day_of)) < 1 / (1 + np.exp(-level[day_of]))).astype(float)
        by_day = shifted(flags, day_of, rng.integers(0, len(flags), shifts), window.days)
        q = q_values(by_day, counts, mask)
        total = total + q
        r = flags.mean()
        sd = np.sqrt(np.maximum(q[0], 0) / len(flags) * r * (1 - r))
        excess.append(sd[0] - np.median(sd[1:]))
    rank = (1 + (total[0, 1:] >= total[0, 0] - TIE).sum()) / (1 + draws)
    spread = total[:, 1:].std(axis=1, ddof=1)
    gap = np.divide(total[:, 0] - total[:, 1:].mean(axis=1), spread, out=np.zeros(1 + shifts), where=spread > 0)
    calibrated = (1 + (gap[1:] >= gap[0] - TIE).sum()) / (1 + shifts)
    rank_ok, cal_ok = bool(rank <= nominal), bool(calibrated <= nominal)
    return rank_ok, cal_ok, rank_ok and cal_ok and max(excess) >= minimum


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m retrospective.design")
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--owed", type=Path, required=True)
    parser.add_argument("--truth", choices=TRUTHS, action="append")
    parser.add_argument("--trials", type=int, default=2000)
    args = parser.parse_args(argv)
    prediction, _ = brief.load_prediction()
    window, design = brief.Window(prediction), prediction["design"]
    rows, ledger = brief.load_inputs(prediction, args.snapshot, args.owed)
    counts = {name: np.bincount([d for d, _ in p], minlength=window.days).astype(float)
              for name, p in brief.points(rows, ledger).items()}
    for truth in args.truth or TRUTHS:
        rng = np.random.default_rng([design["seed"], TRUTHS.index(truth)])
        got = np.array([trial(prediction, window, counts, truth, design["simulated_draws"], design["simulated_shifts"],
                              rng) for _ in range(args.trials)])
        print(json.dumps({truth: dict(zip(("rank", "calibrated", "effect"), got.mean(axis=0).round(4).tolist()))}),
              flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
