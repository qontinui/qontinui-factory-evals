"""The census that runs before the fit: is there anything to compute?

    python -m horizon.census <snapshots dir> <date>

Prints the units in, the units out by DEFINITIONS.md section 3 reason, the
cohort x size-bucket counts of judged units, coverage per cohort, which
conditions each cohort can apply, and the reconciliation with the report's
walk of 4,335 units. Exits 1 when no cohort has a judged cell under
conditions (a) and (b): the horizon table would then be nothing but UNKNOWN,
and plan Phase 3a stops and posts a finding instead of publishing one.
"""

from __future__ import annotations

import sys
import tomllib
from collections import Counter
from pathlib import Path

from horizon.compute import BUCKETS, REPORT_WALK, ROOT, chain, judge


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print(__doc__)
        return 2
    snaps = chain(Path(argv[0]), argv[1])
    thresholds = tomllib.loads((ROOT / "THRESHOLDS.toml").read_text(encoding="utf-8"))
    j = judge(snaps, thresholds)
    print(f"snapshot {snaps[-1].date} (chain of {len(snaps)}), manifest {snaps[-1].manifest_sha256}")
    print(f"units walked {j['units_walked']}; report walk {REPORT_WALK}; without authored_at {j['not_authored']}")
    print(f"judged {len(j['judged'])}; out: " + ", ".join(f"{k} {len(v)}" for k, v in j["out"].items()))
    print(f"(c): {'applied' if j['c_applied'] else 'not applied: ' + j['c_reason']}")
    cells = Counter((u["cohort"], u["bucket"]) for u in j["judged"])
    floor_share = thresholds["verification"]["coverage_floor_share"]
    floor_n = thresholds["verification"]["coverage_floor_min_verdicts"]
    print("cohort  " + " ".join(f"{b:>5}" for b in BUCKETS) + "  coverage  (d)")
    for cohort in sorted({u["cohort"] for u in j["judged"]}):
        units = [u for u in j["judged"] if u["cohort"] == cohort]
        meet_a = [u for u in units if u["a"]]
        sampled = [u for u in meet_a if u["sampled"]]
        cov = len(sampled) / len(meet_a) if meet_a else None
        d = "presence only" if cov is None or cov < floor_share or len(sampled) < floor_n else "applied"
        print(f"{cohort} " + " ".join(f"{cells[(cohort, b)]:>5}" for b in BUCKETS)
              + f"  {'UNKNOWN' if cov is None else f'{cov:.3f}':>8}  {d}")
    if not j["judged"]:
        print("STOP: no cohort has a judged cell under (a) and (b)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
