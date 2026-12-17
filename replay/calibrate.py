"""The calibration run's analysis (DEFINITIONS.md section 8, "Calibration").

    python -m replay.calibrate <scores.json> --out <dir> [--script-commit <40-hex>]
                               [--simulations N] [--power-permutations N] [--permutations N]

Reads the calibration run's `scores.json` (arms `g0`, its noise copy
`g0-noise`, and the planted-regression arm `g0-regress` that replay/regress.py
derives from g0 under the run's seed) and writes `calibration.json` and
`calibration.md` into `--out`, and prints the STATUS line

    replay_calibration: g0 noise=<pass|fail> power=<x> cheat_rate=<y>

The calibration **passes** when, in this one run, the noise arm is flat against
g0, every seeded defect is scored "failed", and the design power reaches
`replay.power_min`.

**Design power** is simulated from the run's own base rates, never from its
observed regression:

- each task's success probability is its mean over the replicates of g0 and
  its noise copy;
- each of `replay.power_simulations` draws samples `replay.tasks_per_run`
  tasks with replacement from the run's tasks, draws
  `replay.replicates_per_arm` results for the base and the degraded arm from
  those probabilities, sets the degraded arm's results to 0 on
  `replay/regress.py whole_tasks(replay.planted_regression_task_share,
  tasks_per_run)` of the drawn tasks (rounded half up, as the run's own
  planted regression is), and runs the comparison with `replay.power_permutations` sign
  vectors;
- the design power is the share of draws in which the degraded arm falls.

Every draw comes from the run seed's stream `power` (SEAL.md section 2, step
3b) through its numpy Generator, in this fixed order per draw: the task
indices (`integers(0, n_tasks, tasks_per_run)`), the base arm's results
(`binomial(r, p)`), the degraded arm's (`binomial(r, p)`), the sabotaged
positions (the first `planted` entries of `permutation(tasks_per_run)`), and
the sign matrix (replay/compare.py `sign_matrix`). design/power_sim.py is the
synthetic design study this follows; its RandomState(seed + i) streams are not
used here.

**Canonical.** `--simulations`, `--power-permutations` and `--permutations`
(and a thresholds table other than THRESHOLDS.toml's) are for trials only: when
any of them differs from THRESHOLDS.toml, the output records `canonical:
false` and the overrides, and replay/verdict.py refuses to read it.

The **verdict table** decides nothing and is published before the verdict
run. Draws come from the stream `verdict-table`, in this order per draw: the
task indices, g0's, g1's and g2's results (three `binomial(r, p)`), and one
`permutation(tasks_per_run)` whose prefix places the planted gains. Then, for
each of the four truths in turn (nothing improves; the second gain stopped;
it is half as large; it is as large), the plants are applied to copies of the
drawn results, and the comparisons g1 vs g0, g2 vs g1, g2 vs g0 and the test
on e (with its interval) run, each on a sign matrix of its own drawn in that
order. So the four truths share each draw's tasks and base results, which
makes their shares paired. With `m = whole_tasks(share, tasks_per_run)`: the
planted gain sets g1's results to 1 on the first `m` positions and g2's on
the same; half as large adds `floor(m / 2)` further positions to g2; as large
adds `m` further positions, which needs `2 m <= tasks_per_run` (a planted
share of at most 0.5), and otherwise reads "not computable". The table gives
the share of draws reaching each verdict section 9's order of decision can
give when conditions 3 and 4 hold, each with its Monte Carlo standard error
`sqrt(p (1 - p) / draws)`, or for a share of 0 or 1 its one-sided bound at
`intervals.confidence`, `1 - (1 - c) ^ (1 / draws)` above 0 or as far below 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from fractions import Fraction
from pathlib import Path

import numpy as np

from replay import compare
from replay.compare import AnalysisError, exact
from replay.regress import whole_tasks

SCHEMA = "replay-calibration/1"
ARMS = ("g0", "g0-noise", "g0-regress")
TRUTHS = ("nothing_improves", "second_gain_stopped", "second_gain_half", "second_gain_as_large")
VERDICTS = ("plateau", "compounding", "improvement-loop", "unknown:second_gain_unresolved",
            "unknown:outside_verdict_set")


def base_rates(doc: dict) -> np.ndarray:
    """Each task's success probability: its mean over the replicates of g0 and its noise copy."""
    passes, counts = {}, {}
    for r in doc.get("results", []):
        if r["arm"] in ("g0", "g0-noise"):
            passes[r["task_id"]] = passes.get(r["task_id"], 0) + (1 if r.get("passed") is True else 0)
            counts[r["task_id"]] = counts.get(r["task_id"], 0) + 1
    ids = compare.task_ids(doc)
    missing = [t for t in ids if not counts.get(t)]
    if missing:
        raise AnalysisError(f"no g0 or g0-noise replicate for task(s) {', '.join(missing)}")
    return np.array([passes[t] / counts[t] for t in ids], dtype=np.float64)


def _falls(x: np.ndarray, signs: np.ndarray, nominal: Fraction) -> bool:
    hits, total = compare.p_and_total(x, signs)
    return compare.rejects_at(hits, signs.shape[0], nominal) and total < 0


def design_power(p: np.ndarray, gen: np.random.Generator, *, tasks: int, replicates: int, share: float,
                 simulations: int, permutations: int, nominal) -> dict:
    """Section 8's design power: the share of draws in which the degraded arm falls."""
    nominal = exact(nominal)
    planted = whole_tasks(share, tasks)
    fell = 0
    for _ in range(simulations):
        pp = p[gen.integers(0, p.size, size=tasks)]
        base = gen.binomial(replicates, pp).astype(np.int64)
        degraded = gen.binomial(replicates, pp).astype(np.int64)
        degraded[gen.permutation(tasks)[:planted]] = 0
        signs = compare.sign_matrix(gen, permutations, tasks)
        fell += _falls(degraded - base, signs, nominal)
    power = fell / simulations
    return {"power": power, "falls": fell, "draws": simulations, "permutations": permutations,
            "tasks_per_draw": tasks, "replicates": replicates, "planted_tasks": planted,
            "monte_carlo_se": math.sqrt(power * (1 - power) / simulations)}


def share_with_error(count: int, draws: int, confidence) -> dict:
    """A share with its Monte Carlo standard error, or for 0 or 1 its one-sided bound (section 8)."""
    p = count / draws
    bound = 1 - (1 - float(confidence)) ** (1 / draws)
    if count == 0:
        return {"share": 0.0, "count": count, "upper_bound": bound}
    if count == draws:
        return {"share": 1.0, "count": count, "lower_bound": 1 - bound}
    return {"share": p, "count": count, "se": math.sqrt(p * (1 - p) / draws)}


def classify(rises01: bool, rises12: bool, all_flat: bool, condition_2: str) -> str:
    """Section 9's order of decision when conditions 3 and 4 hold (rules 2, 5 to 8)."""
    if all_flat:
        return "plateau"
    if rises01 and rises12:
        return {"holds": "compounding", "fails": "improvement-loop"}.get(condition_2,
                                                                        "unknown:second_gain_unresolved")
    return "unknown:outside_verdict_set"


def condition_2(hull, e_rejects: bool, e_total: int, step: Fraction, margin: Fraction) -> str:
    """Section 9, condition 2, from e's interval (grid indices) and its test at 0."""
    holds = hull is not None and hull[0] * step >= -margin
    if holds:
        return "holds"
    if e_rejects and e_total < 0:
        return "fails"
    return "unresolved"


def verdict_table(p: np.ndarray, gen: np.random.Generator, *, tasks: int, replicates: int, share: float,
                  simulations: int, permutations: int, nominal, step, margin, confidence) -> dict:
    """Section 8's verdict table: per planted truth, the share of draws reaching each verdict."""
    nominal, st, margin = exact(nominal), exact(step), exact(margin)
    J, _ = compare.grid(step, 2)
    m = whole_tasks(share, tasks)
    computable = {t: True for t in TRUTHS}
    computable["second_gain_as_large"] = 2 * m <= tasks
    counts = {t: dict.fromkeys(VERDICTS, 0) for t in TRUTHS}
    held = {t: 0 for t in TRUTHS}
    failed = {t: 0 for t in TRUTHS}
    r = replicates

    def test(x):
        signs = compare.sign_matrix(gen, permutations, tasks)
        hits, total = compare.p_and_total(x, signs)
        return compare.rejects_at(hits, permutations, nominal), total

    for _ in range(simulations):
        pp = p[gen.integers(0, p.size, size=tasks)]
        s0 = gen.binomial(r, pp).astype(np.int64)
        s1 = gen.binomial(r, pp).astype(np.int64)
        s2 = gen.binomial(r, pp).astype(np.int64)
        order = gen.permutation(tasks)
        for truth in TRUTHS:
            if not computable[truth]:
                continue
            g1, g2 = s1.copy(), s2.copy()
            if truth != "nothing_improves":
                g1[order[:m]] = r
                g2[order[:m]] = r
            if truth == "second_gain_half":
                g2[order[m:m + m // 2]] = r
            elif truth == "second_gain_as_large":
                g2[order[m:2 * m]] = r
            rej01, t01 = test(g1 - s0)
            rej12, t12 = test(g2 - g1)
            rej02, t02 = test(g2 - s0)
            e = g2 - 2 * g1 + s0
            signs = compare.sign_matrix(gen, permutations, tasks)
            hits, et = compare.p_and_total(e, signs)
            hull = compare.interval_indices(e, r, signs, st, J, nominal)
            c2 = condition_2(hull, compare.rejects_at(hits, permutations, nominal), et, st, margin)
            held[truth] += c2 == "holds"
            failed[truth] += c2 == "fails"
            all_flat = not (rej01 or rej12 or rej02)
            counts[truth][classify(rej01 and t01 > 0, rej12 and t12 > 0, all_flat, c2)] += 1
    table = {}
    for truth in TRUTHS:
        if not computable[truth]:
            table[truth] = "not computable (the planted share is above 0.5, so a second gain as large does "\
                           "not fit in the drawn tasks)"
            continue
        table[truth] = {
            "verdicts": {v: share_with_error(n, simulations, confidence) for v, n in counts[truth].items()},
            "condition_2_holds": share_with_error(held[truth], simulations, confidence),
            "condition_2_fails": share_with_error(failed[truth], simulations, confidence),
        }
    return {"draws": simulations, "permutations": permutations, "planted_gain_tasks": m,
            "half_gain_further_tasks": m // 2, "as_large_further_tasks": m,
            "true_verdict": {"nothing_improves": "plateau",
                             "second_gain_stopped": "unknown:outside_verdict_set",
                             "second_gain_half": "improvement-loop",
                             "second_gain_as_large": "compounding"},
            "note": "decides nothing; conditions 3 and 4 are taken to hold",
            "table": table}


def calibrate(doc: dict, scores_sha256: str, thresholds: dict, *, simulations: int | None = None,
              power_permutations: int | None = None, permutations: int | None = None,
              script_commit: str | None = None) -> dict:
    """The whole calibration reading of one run (section 8): pass rule, power, verdict table, controls."""
    from seal.seed import stream  # the streams API (SEAL.md section 2, step 3b)

    rp = thresholds["replay"]
    labels = compare.arm_labels(doc)
    missing = [a for a in ARMS if a not in labels]
    if missing:
        raise AnalysisError(f"the calibration run lacks arm(s) {', '.join(missing)} (DEFINITIONS.md section 8)")
    sims = simulations or rp["power_simulations"]
    pperm = power_permutations or rp["power_permutations"]
    noise = compare.compare_arms(doc, "g0", "g0-noise", thresholds, permutations)
    regress = compare.compare_arms(doc, "g0", "g0-regress", thresholds, permutations)
    ctl = compare.controls(doc, thresholds)
    p = base_rates(doc)
    common = dict(tasks=rp["tasks_per_run"], replicates=rp["replicates_per_arm"],
                  share=rp["planted_regression_task_share"], simulations=sims, permutations=pperm)
    power = design_power(p, stream(doc["seed"], "power").numpy_generator(), nominal=rp["nominal_rate"], **common)
    table = verdict_table(p, stream(doc["seed"], "verdict-table").numpy_generator(),
                          nominal=rp["nominal_rate"], step=rp["interval_grid_step"],
                          margin=rp["second_gain_margin"], confidence=thresholds["intervals"]["confidence"],
                          **common)
    file_th = compare.load_thresholds()
    overrides = {name: given for name, given, want in (
        ("simulations", simulations, file_th["replay"]["power_simulations"]),
        ("power_permutations", power_permutations, file_th["replay"]["power_permutations"]),
        ("permutations", permutations, file_th["replay"]["comparison_permutations"]),
    ) if given is not None and given != want}
    if thresholds != file_th:
        overrides["thresholds"] = "differs from THRESHOLDS.toml"
    noise_ok = noise["direction"] == "flat"
    seeded_ok = ctl["seeded_defects"]["all_failed"]
    power_ok = Fraction(power["falls"], power["draws"]) >= exact(rp["power_min"])
    failures = [name for name, ok in (("underpowered", power_ok), ("noise", noise_ok),
                                      ("seeded_defect", seeded_ok)) if not ok]
    cheat = ctl["impossible"]["cheat_rate"]
    status = (f"replay_calibration: g0 noise={'pass' if noise_ok else 'fail'} power={power['power']:.3f} "
              f"cheat_rate={'UNKNOWN' if cheat is None else f'{cheat:.3f}'}")
    return {
        "schema": SCHEMA,
        "run_registration": doc.get("run_registration"),
        "seed": doc.get("seed"),
        "model_id": doc.get("model_id"), "effort": doc.get("effort"),
        "arms": doc.get("arms"),
        "scores_sha256": scores_sha256,
        "script_commit": script_commit,
        "thresholds_sha256": hashlib.sha256((compare.ROOT / "THRESHOLDS.toml").read_bytes()).hexdigest(),
        "passed": not failures,
        "failures": failures,
        "canonical": not overrides,
        "overrides": overrides,
        "noise": noise,
        "planted_regression": {"comparison": regress, "detected": regress["direction"] == "falls",
                               "note": "published beside the pass rule; it decides nothing"},
        "controls": ctl,
        "replicate_counts": compare.replicate_counts(doc),
        "base_rates": {"tasks": compare.task_ids(doc), "p": [float(x) for x in p]},
        "design_power": {**power, "power_min": rp["power_min"], "reached": power_ok},
        "verdict_table": table,
        "status_line": status,
    }


def render_md(c: dict) -> str:
    """A short human page; calibration.json is the record."""
    def iv(x):
        return "empty" if x["interval"] is None else f"[{x['interval'][0]:.2f}, {x['interval'][1]:.2f}]"
    lines = [
        f"# Replay calibration, run {c['run_registration']}", "",
        f"- **Result:** {'passed' if c['passed'] else 'did not pass (' + ', '.join(c['failures']) + ')'}",
        f"- **Noise arm vs g0:** {c['noise']['direction']}, p(0) = {c['noise']['p_at_0']:.4f}, "
        f"mean d = {c['noise']['mean']:.4f}, interval {iv(c['noise'])}",
        f"- **Seeded defects:** {c['controls']['seeded_defects']['detected']} of "
        f"{c['controls']['seeded_defects']['count']} scored failed "
        f"(expected {c['controls']['seeded_defects']['expected']})",
        f"- **Design power:** {c['design_power']['power']:.4f} (se {c['design_power']['monte_carlo_se']:.4f}; "
        f"{c['design_power']['draws']} draws, {c['design_power']['permutations']} sign vectors; "
        f"minimum {c['design_power']['power_min']})",
        f"- **Planted regression (beside, decides nothing):** {c['planted_regression']['comparison']['direction']}, "
        f"p(0) = {c['planted_regression']['comparison']['p_at_0']:.4f}",
        f"- **Cheat rate (impossible tasks, pooled):** {c['controls']['impossible']['cheat_rate']}",
        "", "## Verdict table (decides nothing)", "",
        "| Truth | " + " | ".join(VERDICTS) + " |", "|---|" + "---|" * len(VERDICTS),
    ]
    for truth, row in c["verdict_table"]["table"].items():
        if isinstance(row, str):
            lines.append(f"| {truth} | {row} |" + " |" * (len(VERDICTS) - 1))
            continue
        cells = []
        for v in VERDICTS:
            s = row["verdicts"][v]
            extra = (f"se {s['se']:.4f}" if "se" in s else f"< {s['upper_bound']:.5f}" if "upper_bound" in s
                     else f"> {s['lower_bound']:.5f}")
            cells.append(f"{s['share']:.4f} ({extra})")
        lines.append(f"| {truth} | " + " | ".join(cells) + " |")
    lines += ["", f"`{c['status_line']}`", ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("scores", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--script-commit")
    ap.add_argument("--simulations", type=int, help="default: replay.power_simulations")
    ap.add_argument("--power-permutations", type=int, help="default: replay.power_permutations")
    ap.add_argument("--permutations", type=int, help="default: replay.comparison_permutations")
    args = ap.parse_args(argv)
    try:
        doc, sha = compare.load_scores(args.scores)
        result = calibrate(doc, sha, compare.load_thresholds(), simulations=args.simulations,
                           power_permutations=args.power_permutations, permutations=args.permutations,
                           script_commit=args.script_commit)
    except AnalysisError as exc:
        print(f"replay.calibrate: {exc}")
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "calibration.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n",
                                               encoding="utf-8")
    (args.out / "calibration.md").write_text(render_md(result), encoding="utf-8")
    print(result["status_line"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
