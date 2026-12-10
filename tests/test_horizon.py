"""horizon/compute.py on synthetic snapshots: every rule a fixture can make fail.

The fixtures are synthetic. No factory data is read here; the real snapshots
live in qontinui-dev-notes ledgers/horizon/snapshots/.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from pathlib import Path

import pytest

from horizon import compute, stats
from horizon.census import main as census_main

TENANT = "00000000-0000-4000-8000-000000000001"
TAKEN = "2026-12-20T00:00:00Z"


def unit(i, authored, *, phases=3, shipped=None, retracted=None, status="shipped", repos=None):
    return {
        "id": f"00000000-0000-4000-8000-{i:012d}", "slug": f"2026-unit-{i:04d}",
        "authored_at": authored, "created_at": authored, "first_shipped_at": shipped,
        "last_shipped_retracted_at": retracted, "status": status,
        "metadata": {"phases": [{"index": k} for k in range(phases)], **({"repos": repos} if repos else {})},
        "tenant_id": TENANT, "updated_at": authored,
    }


def citation(u, lands=()):
    return {"work_unit_id": u["id"], "slug": u["slug"], "state": "ok", "count": len(lands),
            "delivery": {"phases_declared": len(u["metadata"]["phases"])},
            "citations": [{"repo": "o/r", "pr_number": n, "document_citation": False,
                           "coord_pr": {"merged_at": t, "merged_at_state": "reading", "pr_state": "merged"}}
                          for n, t in lands]}


def verdict_row(u, verdicts=()):
    return {"work_unit_id": u["id"], "slug": u["slug"], "state": "ok", "degraded": False,
            "verdicts": [{"id": f"v{u['id'][-4:]}{k}", "created_at": t, "selection": sel, "verdict": v,
                          "effective_rate_bp": bp, "work_unit_id": u["id"]}
                         for k, (t, sel, v, bp) in enumerate(verdicts)]}


def write_snapshot(root: Path, date: str, units, citations, verdicts, *, extra=None, prev=None, taken=TAKEN,
                   states=None):
    d = root / date
    d.mkdir(parents=True)
    files = {"work-units": units, "citations": citations, "verdicts": verdicts}
    files.update(extra or {})
    entries = {}
    for name, rows in files.items():
        data = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode()
        (d / f"{name}.jsonl.gz").write_bytes(gzip.compress(data, mtime=0))
        entries[name] = {"state": (states or {}).get(name, "ok"), "rows": len(rows),
                         "sha256": hashlib.sha256(data).hexdigest()}
    for name, state in (states or {}).items():
        entries.setdefault(name, {"state": state, "rows": None, "sha256": None})
    entries.setdefault("reverts", {"state": "UNKNOWN", "rows": None, "sha256": None})
    manifest = {"date": date, "prev": prev, "taken": {"started": taken, "ended": taken},
                "credential": {"tenant_id": TENANT}, "state": "complete", "files": entries}
    (d / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
    return hashlib.sha256((d / "manifest.json").read_bytes()).hexdigest()


PINS = {"state": "ratified in session, not recorded in coord", "owner_tenant": TENANT, "drift": 0}


def base_units():
    """Twelve units in 2026-09, sizes 1 to 6, half shipped in time."""
    us = []
    for i in range(12):
        size = i % 6 + 1
        shipped = "2026-09-10T00:00:00Z" if i % 2 == 0 else None
        us.append(unit(i, "2026-09-01T00:00:00Z", phases=size, shipped=shipped))
    return us


def build(tmp_path, units, cits=None, verds=None, **kw):
    cits = cits if cits is not None else [citation(u) for u in units]
    verds = verds if verds is not None else [verdict_row(u) for u in units]
    write_snapshot(tmp_path, "2026-12-20", units, cits, verds, **kw)
    return compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)


def test_wilson_known_value():
    lo, hi = stats.wilson(5, 10, 0.95)
    assert (round(lo, 4), round(hi, 4)) == (0.2366, 0.7634)
    assert stats.wilson(0, 0, 0.95) is None


def test_fisher_known_value():
    # [[3, 1], [1, 3]]: P(a >= 3) = (16 + 1) / 70
    assert math.isclose(stats.fisher_exact_greater(3, 1, 1, 3), 17 / 70)


def test_firth_is_finite_under_separation():
    rows = [(0.0, 1, 1.0), (0.0, 1, 1.0), (1.0, 0, 1.0), (1.0, 0, 1.0)]
    b0, b1 = stats.firth_logistic(rows)
    assert math.isfinite(b0) and math.isfinite(b1) and b1 < 0
    # A replicated row equals a row of multiplicity 2.
    assert stats.firth_logistic([(0.0, 1, 2.0), (1.0, 0, 2.0)]) == pytest.approx((b0, b1), abs=1e-7)


def test_firth_converges_on_all_failures():
    b0, b1 = stats.firth_logistic([(1.0, 0, 1.0), (2.0, 0, 1.0)])
    assert b0 == pytest.approx(math.log(0.25 / 0.75), abs=1e-6) and abs(b1) < 1e-9


def test_headline_without_d(tmp_path):
    t = build(tmp_path, base_units())
    cohort = t["cohorts"]["2026-09"]
    assert cohort["label"] == "presence only"
    assert sum(c["N"] for c in cohort["cells"].values()) == 12
    assert sum(c["A"] for c in cohort["cells"].values()) == 6
    assert all(c["d"] == "not applied" for c in cohort["cells"].values())
    assert t["conditions"]["c"].startswith("not applied")


def test_size_bucket_and_no_size(tmp_path):
    us = base_units() + [unit(99, "2026-09-01T00:00:00Z", phases=0)]
    t = build(tmp_path, us)
    assert t["reconciliation"]["out"]["no_size"] == 1
    assert [compute.bucket(n) for n in (1, 3, 4, 5, 6, 8, 9, 30)] == ["1", "3", "4-5", "4-5", "6-8", "6-8", "9+", "9+"]


def test_immature_unit_is_pending(tmp_path):
    us = base_units() + [unit(50, "2026-12-01T00:00:00Z", shipped="2026-12-05T00:00:00Z")]
    t = build(tmp_path, us)
    assert t["out_lists"]["pending"] == ["2026-unit-0050"]


def test_planted_revert_reads_failed(tmp_path):
    us = base_units()
    cits = [citation(u, [(1000 + i, "2026-09-10T00:00:00Z")] if u["first_shipped_at"] else [])
            for i, u in enumerate(us)]
    reverts = [{"repo": "o/r", "pr_number": 1000, "probed_at": "2026-09-15T00:00:00Z"}]
    red = [{"first_seen_at": "2026-07-01T00:00:00Z", "traced_lands": []}]
    t = build(tmp_path, us, cits, extra={"reverts": reverts, "red-main": red})
    assert t["conditions"]["c"] == "applied"
    cohort = t["cohorts"]["2026-09"]
    assert sum(c["A"] for c in cohort["cells"].values()) == 5  # unit 0 shipped in time but its land was reverted
    assert t["headline_conditions"] == ["a", "b", "c", "status"]


def test_red_main_without_attribution_leaves_c_unapplied(tmp_path):
    us = base_units()
    t = build(tmp_path, us, extra={"reverts": [], "red-main": [{"first_seen_at": "2026-09-01T00:00:00Z"}]})
    assert "no land attribution" in t["conditions"]["c"]


def test_ended_unit_without_edges_is_unknown(tmp_path):
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", status="superseded")]
    t = build(tmp_path, us)
    assert t["unknown_units"] == [{"slug": "2026-unit-0060", "cohort": "2026-09",
                                   "inputs": ["successor (edges.jsonl not in the status snapshot)"]}]
    assert t["reconciliation"]["out"]["unknown"] == 1


def test_ended_unit_with_successor_in_cohort_is_counted_under_it(tmp_path):
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", status="superseded")]
    edges = [{"work_unit_id": us[-1]["id"], "successor_work_unit_id": us[0]["id"]}]
    t = build(tmp_path, us, extra={"edges": edges})
    assert t["out_lists"]["counted_under_successor"] == ["2026-unit-0060"]


def test_ended_unit_with_no_successor_fails(tmp_path):
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", shipped="2026-09-10T00:00:00Z", status="obsolete")]
    t = build(tmp_path, us, extra={"edges": []})
    assert t["failures_with_no_recorded_successor"] == 1
    assert sum(c["A"] for c in t["cohorts"]["2026-09"]["cells"].values()) == 6


def test_unreadable_unit_record_is_out_reason_5(tmp_path):
    us = base_units()
    verds = [verdict_row(u) for u in us]
    verds[0]["state"] = "UNKNOWN"
    t = build(tmp_path, us, verds=verds)
    assert t["unknown_units"][0]["inputs"] == ["verdicts"]


def test_d_applied_with_hajek_and_kish(tmp_path):
    # 40 units, all shipped in time and sampled at rate 0.5; 4 refuted.
    us = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-10T00:00:00Z") for i in range(40)]
    verds = [verdict_row(u, [("2026-09-20T00:00:00Z", "sampled", "refuted" if i < 4 else "survived", 5000)])
             for i, u in enumerate(us)]
    t = build(tmp_path, us, verds=verds)
    c = t["cohorts"]["2026-09"]["cells"]["2"]
    assert c["d"] == "applied" and c["V"] == 40
    assert c["f"] == pytest.approx(0.1) and c["n_eff"] == pytest.approx(40.0)
    assert c["rate"] == pytest.approx(0.9)
    lo1, hi1 = stats.wilson(40, 40, 0.975)
    lo2, hi2 = stats.wilson(36, 40, 0.975)
    assert c["interval"] == pytest.approx([lo1 * lo2, hi1 * hi2])


def test_unverifiable_counts_as_failure(tmp_path):
    us = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-10T00:00:00Z") for i in range(40)]
    verds = [verdict_row(u, [("2026-09-20T00:00:00Z", "surge", "unverifiable" if i == 0 else "survived", 10000)])
             for i, u in enumerate(us)]
    c = build(tmp_path, us, verds=verds)["cohorts"]["2026-09"]["cells"]["2"]
    assert c["f"] == pytest.approx(1 / 40) and c["surge_weight_share"] == pytest.approx(1.0)


def test_unreadable_pi_makes_d_unknown_for_the_cohort(tmp_path):
    us = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-10T00:00:00Z") for i in range(40)]
    verds = [verdict_row(u, [("2026-09-20T00:00:00Z", "sampled", "survived", None if i == 0 else 5000)])
             for i, u in enumerate(us)]
    cohort = build(tmp_path, us, verds=verds)["cohorts"]["2026-09"]
    assert cohort["label"] == "(d) UNKNOWN"
    assert cohort["cells"]["2"]["d"] == "not applied"


def test_requested_verdict_does_not_enter_d(tmp_path):
    us = base_units()
    verds = [verdict_row(u, [("2026-09-20T00:00:00Z", "requested", "refuted", 10000)]) for u in us]
    cohort = build(tmp_path, us, verds=verds)["cohorts"]["2026-09"]
    assert cohort["coverage"]["sampled_units_meeting_a"] == 0
    assert cohort["requested_or_recheck_verdicts_beside"] == 12


def test_membership_frozen_by_first_snapshot(tmp_path):
    first = base_units()
    sha = write_snapshot(tmp_path, "2026-12-13", first, [citation(u) for u in first],
                         [verdict_row(u) for u in first], taken="2026-12-13T00:00:00Z")
    later = [dict(u, metadata={"phases": [{"index": 0}] * 9}) for u in first]
    write_snapshot(tmp_path, "2026-12-20", later, [citation(u) for u in later],
                   [verdict_row(u) for u in later], prev=sha)
    t = compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)
    assert "9+" not in t["cohorts"]["2026-09"]["cells"]
    assert t["drift"]["size_changed_since_first_snapshot"] == 12
    assert [c["date"] for c in t["provenance"]["chain"]] == ["2026-12-13", "2026-12-20"]


def test_broken_chain_refuses(tmp_path):
    us = base_units()
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                   prev="0" * 64)
    with pytest.raises(SystemExit, match="broken chain"):
        compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)


def test_tampered_file_refuses(tmp_path):
    us = base_units()
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us])
    (tmp_path / "2026-12-20" / "verdicts.jsonl.gz").write_bytes(gzip.compress(b"{}\n"))
    with pytest.raises(SystemExit, match="sha256 differs"):
        compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)


def test_population_withheld_when_tenant_not_proven(tmp_path):
    us = base_units()
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us])
    t = compute.build(tmp_path, "2026-12-20", "f" * 40, None)
    assert t["population_tenant"]["state"] == "UNKNOWN"
    assert "withheld" in t["cohorts"]


def test_horizon_reads_no_crossing_when_success_rises_with_size(tmp_path):
    us = [unit(i, "2026-09-01T00:00:00Z", phases=s, shipped="2026-09-10T00:00:00Z" if s > 2 else None)
          for i, s in enumerate([1, 1, 2, 2, 3, 3, 4, 4, 6, 6])]
    h = build(tmp_path, us)["cohorts"]["2026-09"]["horizon"]
    assert h["H50"]["point"] == "no crossing"


def test_comparison_reading_and_size_shift(tmp_path):
    us = base_units() + [unit(100 + i, "2026-08-01T00:00:00Z", phases=1, shipped="2026-08-05T00:00:00Z")
                         for i in range(12)]
    t = build(tmp_path, us)
    assert t["comparison"]["mature_cohorts"] == ["2026-08", "2026-09"]
    pair = t["comparison"]["pairs"][0]
    assert pair["void"] is True and pair["size_shift_tvd"] == pytest.approx(5 / 6)


def test_table_reproduces_byte_for_byte(tmp_path):
    us = base_units()
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us])
    a = compute.dumps(compute.build(tmp_path, "2026-12-20", "f" * 40, PINS))
    b = compute.dumps(compute.build(tmp_path, "2026-12-20", "f" * 40, PINS))
    assert a == b and a.endswith("\n")


def test_cli_writes_both_files(tmp_path):
    us = base_units()
    snaps = tmp_path / "snaps"
    write_snapshot(snaps, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us])
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps(PINS))
    assert compute.main([str(snaps), "2026-12-20", "--out", str(tmp_path / "out"),
                         "--script-commit", "f" * 40, "--pins", str(pins)]) == 0
    assert (tmp_path / "out" / "table.json").exists() and (tmp_path / "out" / "table.md").exists()
    assert census_main([str(snaps), "2026-12-20"]) == 0


def test_e2_scores_every_authored_unit_shipped_in_the_window(tmp_path):
    # Unit 70 is too young to be judged, but E2 still scores it by its earliest draw.
    us = base_units() + [unit(70, "2026-11-01T00:00:00Z", shipped="2026-11-02T00:00:00Z"),
                         unit(71, "2026-10-01T00:00:00Z", shipped="2026-11-03T00:00:00Z")]
    verds = [verdict_row(u) for u in us]
    verds[-2] = verdict_row(us[-2], [("2026-11-20T00:00:00Z", "sampled", "refuted", 5000),
                                     ("2026-11-01T00:00:00Z", "surge", "survived", 10000)])
    verds[-1] = verdict_row(us[-1], [("2026-11-20T00:00:00Z", "sampled", "survived", 5000)])
    e2 = build(tmp_path, us, verds=verds)["validation"]["e2_success_vs_survival"]
    assert e2["units_found"] == 1  # unit 71 shipped on the window's open end, so it is out
    assert e2["table"]["success_survived"] == 1
