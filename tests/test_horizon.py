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
                   states=None, schema=None, entry_extra=None):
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
    for name, fields in (entry_extra or {}).items():
        entries[name].update(fields)
    manifest = {"date": date, "prev": prev, "taken": {"started": taken, "ended": taken},
                "credential": {"tenant_id": TENANT}, "state": "complete", "files": entries}
    if schema is not None:
        manifest["schema"] = schema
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
                                   "inputs": ["successor (status snapshot 2026-12-20 recorded no edges)"]}]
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
    del us[0]["first_shipped_at"]
    t = build(tmp_path, us)
    assert t["unknown_units"][0]["inputs"] == ["unit record"]
    assert t["reconciliation"]["out"]["unknown"] == 1


def test_unit_without_status_is_out_reason_5(tmp_path):
    us = base_units()
    del us[0]["status"]
    t = build(tmp_path, us)
    assert t["unknown_units"][0]["inputs"] == ["status (no status in status snapshot 2026-12-20)"]


def test_unreadable_verdicts_door_keeps_the_unit_and_makes_d_unknown(tmp_path):
    us = base_units()
    verds = [verdict_row(u) for u in us]
    verds[0]["state"] = "UNKNOWN"
    t = build(tmp_path, us, verds=verds)
    cohort = t["cohorts"]["2026-09"]
    assert t["unknown_units"] == []
    assert sum(c["N"] for c in cohort["cells"].values()) == 12
    assert cohort["label"] == "(d) UNKNOWN" and cohort["d_input_unreadable_units"] == 1


def test_unreadable_citations_door_keeps_the_unit_and_leaves_c_unapplied(tmp_path):
    us = base_units()
    cits = [citation(u) for u in us]
    cits[1]["state"] = "UNKNOWN"
    t = build(tmp_path, us, cits, extra={"reverts": [], "red-main": []})
    cohort = t["cohorts"]["2026-09"]
    assert t["conditions"]["c"].startswith("per cohort") and "c" not in t["headline_conditions"]
    assert "c" not in cohort["conditions"] and cohort["c_input_unreadable_units"] == 1
    assert sum(c["N"] for c in cohort["cells"].values()) == 12


def test_unreadable_land_time_leaves_c_unapplied(tmp_path):
    us = base_units()
    cits = [citation(u) for u in us]
    cits[0]["citations"] = [{"repo": "o/r", "pr_number": 7, "document_citation": False,
                             "coord_pr": {"merged_at": None, "merged_at_state": "UNKNOWN", "pr_state": "merged"}}]
    t = build(tmp_path, us, cits, extra={"reverts": [], "red-main": []})
    cohort = t["cohorts"]["2026-09"]
    assert cohort["c_input_unreadable_units"] == 1 and "c" not in cohort["conditions"]


def test_d_applied_with_hajek_and_kish(tmp_path):
    # 20 units drawn at 2500 bp (weight 4), 2 of them refuted; 20 at 10000 bp
    # (weight 1) by surge. Their ship windows do not overlap, so each group's
    # pi is its own rate.
    a = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-02T00:00:00Z") for i in range(20)]
    b = [unit(20 + i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-28T00:00:00Z") for i in range(20)]
    verds = [verdict_row(u, [("2026-09-02T12:00:00Z", "sampled", "refuted" if i < 2 else "survived", 2500)])
             for i, u in enumerate(a)]
    verds += [verdict_row(u, [("2026-10-25T00:00:00Z", "surge", "survived", 10000)]) for u in b]
    t = build(tmp_path, a + b, verds=verds)
    c = t["cohorts"]["2026-09"]["cells"]["2"]
    assert c["d"] == "applied" and c["V"] == 40
    assert c["f"] == pytest.approx(8 / 100)
    assert c["n_eff"] == pytest.approx(100 ** 2 / (20 * 16 + 20))
    assert c["surge_weight_share"] == pytest.approx(20 / 100)
    assert c["rate"] == pytest.approx(1 - 8 / 100)
    lo1, hi1 = stats.wilson(40, 40, 0.975)
    n_eff = 100 ** 2 / 340
    lo2, hi2 = stats.wilson(n_eff * 0.92, n_eff, 0.975)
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


def test_the_table_keeps_the_touch_unknown_title_that_the_definition_names(tmp_path):
    """DEFINITIONS section 7 says the level is published under this title until compute reads the operator-touch
    series, and nothing in compute reads it, so the title is a constant. A table that names another is a change that
    section's Operator touch bullet must follow, and this is the test that says so. The monthly page's sentence
    (publish.touch_summary) names the same title and is pinned by tests/test_touch.py, against its own text."""
    title = "task horizon, touch UNKNOWN"
    t = build(tmp_path, base_units())
    assert t["title"] == title
    assert f"**{title}.**" in compute.render_md(t)
    definitions = (compute.ROOT / "DEFINITIONS.md").read_text(encoding="utf-8")
    start, end = definitions.find("**Operator touch.**"), definitions.find("**Provenance.**")
    assert 0 <= start < end, "DEFINITIONS.md lost or reordered its Operator touch and Provenance bullets"
    bullet = " ".join(definitions[start:end].split())
    assert f'"{title}"' in bullet and "`horizon/compute.py`" in bullet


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


def test_bootstrap_ranks_are_exact():
    assert compute.bootstrap_ranks(2000, 0.95) == (50, 1950)


def test_firth_converges_with_fractional_weights():
    b0, b1 = stats.firth_logistic([(0.0, 1, 0.5), (1.0, 0, 0.5)])
    # Exact Firth solution for one row each side: p = (m + 1/2) / (m + 1) = 2/3.
    assert b0 == pytest.approx(math.log(2), abs=1e-6) and b1 == pytest.approx(-2 * math.log(2), abs=1e-6)


def test_successor_edges_are_read_from_the_status_snapshot(tmp_path):
    us = base_units() + [unit(61, "2026-11-10T00:00:00Z", status="superseded")]
    sha = write_snapshot(tmp_path, "2026-12-13", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                         taken="2026-12-13T00:00:00Z")
    edges = [{"work_unit_id": us[-1]["id"], "successor_work_unit_id": us[0]["id"]}]
    write_snapshot(tmp_path, "2027-01-30", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                   extra={"edges": edges}, prev=sha, taken="2027-01-30T00:00:00Z")
    t = compute.build(tmp_path, "2027-01-30", "f" * 40, PINS)
    row = [r for r in t["unknown_units"] if r["slug"] == "2026-unit-0061"]
    assert row and row[0]["inputs"] == ["successor (status snapshot 2026-12-13 recorded no edges)"]


def test_stand_in_is_flagged_only_before_the_first_snapshot(tmp_path):
    us = base_units() + [unit(62, "2026-11-20T00:00:00Z", shipped="2026-11-25T00:00:00Z")]
    sha = write_snapshot(tmp_path, "2026-12-13", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                         taken="2026-12-13T00:00:00Z")
    write_snapshot(tmp_path, "2027-01-30", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                   prev=sha, taken="2027-01-30T00:00:00Z")
    t = compute.build(tmp_path, "2027-01-30", "f" * 40, PINS)
    assert t["cohorts"]["2026-09"]["status_stand_in_units"] == 12
    assert t["cohorts"]["2026-11"]["status_stand_in_units"] == 0


def test_unit_absent_from_the_reading_snapshot_is_never_dropped(tmp_path):
    us = base_units()
    sha = write_snapshot(tmp_path, "2026-12-13", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                         taken="2026-12-13T00:00:00Z")
    later = us[1:]
    write_snapshot(tmp_path, "2026-12-20", later, [citation(u) for u in later],
                   [verdict_row(u) for u in later], prev=sha)
    t = compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)
    assert t["unknown_units"] == [{"slug": "2026-unit-0000", "cohort": "2026-09",
                                   "inputs": ["unit record (absent from the reading snapshot 2026-12-20)"]}]


def test_comparison_pair_uses_only_the_common_conditions(tmp_path):
    sep = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-10T00:00:00Z") for i in range(40)]
    aug = [unit(100 + i, "2026-08-01T00:00:00Z", phases=2, shipped="2026-08-05T00:00:00Z") for i in range(12)]
    verds = [verdict_row(u, [("2026-09-20T00:00:00Z", "sampled", "refuted" if i < 4 else "survived", 5000)])
             for i, u in enumerate(sep)] + [verdict_row(u) for u in aug]
    t = build(tmp_path, sep + aug, verds=verds)
    readings, pair = t["comparison"]["readings"], t["comparison"]["pairs"][0]
    assert "d" in readings["2026-09"]["conditions"] and "d" not in readings["2026-08"]["conditions"]
    assert "d" not in pair["conditions_used"]
    assert pair["cells"]["2026-09"]["2"]["d"] == "not applied"
    assert pair["cells"]["2026-09"]["2"]["rate"] == pytest.approx(1.0)


def test_null_slot_hours_reads_unknown(tmp_path):
    t = build(tmp_path, base_units(), extra={"slot-hours": [{"as_of": "x", "groups": [{"slot_hours": None}]}]})
    assert t["guards"]["slot_hours_per_successful_unit"].startswith("UNKNOWN")


def test_readable_file_with_no_sha_is_refused(tmp_path):
    us = base_units()
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us])
    mp = tmp_path / "2026-12-20" / "manifest.json"
    m = json.loads(mp.read_text())
    m["files"]["verdicts"]["sha256"] = None
    mp.write_text(json.dumps(m))
    with pytest.raises(SystemExit, match="no sha256"):
        compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)


def test_unlisted_file_is_not_read_and_corrupt_non_member_is_ignored(tmp_path):
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", status="superseded")]
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us])
    edges = [{"work_unit_id": us[-1]["id"], "successor_work_unit_id": us[0]["id"]}]
    (tmp_path / "2026-12-20" / "edges.jsonl").write_text(json.dumps(edges[0]) + "\n")
    write_snapshot(tmp_path, "2026-11-01", us, [], [])
    (tmp_path / "2026-11-01" / "verdicts.jsonl.gz").write_bytes(gzip.compress(b"{}\n"))
    t = compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)
    assert t["out_lists"]["counted_under_successor"] == []
    assert t["reconciliation"]["out"]["unknown"] == 1


def test_intake_class_from_the_last_snapshot_before_authored(tmp_path):
    us = [unit(80, "2026-12-14T00:00:00Z", shipped="2026-12-15T00:00:00Z", repos=["r"]),
          unit(81, "2026-12-14T00:00:00Z", shipped="2026-12-15T00:00:00Z", repos=["x"]),
          unit(82, "2026-12-14T00:00:00Z", shipped="2026-12-15T00:00:00Z", repos=["y"])]
    intake = [{"repo": "o/r", "repo_intake": {"verdict": "LAUNCH"}},
              {"repo": "o/x", "repo_intake": {"verdict": "HOLD"}},
              {"repo": "o/y", "repo_intake": {"verdict": "UNKNOWN"}}]
    sha = write_snapshot(tmp_path, "2026-12-13", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                         extra={"intake": intake}, taken="2026-12-13T00:00:00Z")
    write_snapshot(tmp_path, "2027-01-30", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                   prev=sha, taken="2027-01-30T00:00:00Z")
    strata = compute.build(tmp_path, "2027-01-30", "f" * 40, PINS)["strata"]["by_intake_class"]
    assert set(strata) == {"not held", "unclassified (HOLD; the plan's earliest version is not in the snapshot)",
                           "unclassified (a declared repository read UNKNOWN)"}


def d_fixture():
    """40 units in 2026-09 at two sampling rates, with (d) applied to their cell."""
    a = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-02T00:00:00Z") for i in range(20)]
    b = [unit(20 + i, "2026-09-01T00:00:00Z", phases=4, shipped="2026-09-28T00:00:00Z") for i in range(20)]
    b += [unit(40 + i, "2026-09-01T00:00:00Z", phases=6) for i in range(5)]
    verds = [verdict_row(u, [("2026-09-02T12:00:00Z", "sampled", "refuted" if i < 2 else "survived", 2500)])
             for i, u in enumerate(a)]
    verds += [verdict_row(u, [("2026-10-25T00:00:00Z", "surge", "survived", 10000)]) for u in b[:20]]
    verds += [verdict_row(u) for u in b[20:]]
    return a + b, verds


def test_h_fit_weights_reproduce_each_cell_rate(tmp_path):
    us, verds = d_fixture()
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], verds)
    t = compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)
    cohort = t["cohorts"]["2026-09"]
    assert cohort["label"] == "verified"
    j = compute.judge(compute.chain(tmp_path, "2026-12-20"), {})
    units = [u for u in j["judged"] if u["cohort"] == "2026-09"]
    cells_d = compute.d_weights(units, cohort["cells"], False)  # the helper build itself calls
    assert set(cells_d) == {"2", "4-5"}
    assert cells_d["2"]["sum_w"] == pytest.approx(20 * 4) and cells_d["4-5"]["sum_w"] == pytest.approx(20)
    rows = compute.horizon_rows(units, cells_d, False)
    for bk, c in cohort["cells"].items():
        x = math.log2({"2": 2, "4-5": 4, "6-8": 6}[bk])
        weighted = sum(w * y for xx, y, w in rows if xx == x)
        assert weighted / c["N"] == pytest.approx(c["rate"]), bk


def test_comparison_reading_ignores_verdicts_after_42_days(tmp_path):
    us = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-10T00:00:00Z") for i in range(40)]
    verds = [verdict_row(u, [("2026-09-20T00:00:00Z", "sampled", "survived", 5000)] +
                         ([("2026-11-01T00:00:00Z", "sampled", "refuted", 5000)] if i < 4 else []))
             for i, u in enumerate(us)]
    t = build(tmp_path, us, verds=verds)
    assert t["cohorts"]["2026-09"]["cells"]["2"]["f"] == pytest.approx(0.1)
    assert t["comparison"]["readings"]["2026-09"]["cells"]["2"]["f"] == pytest.approx(0.0)


def test_successor_with_unreadable_record_is_unknown(tmp_path):
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", status="superseded")]
    edges = [{"work_unit_id": us[-1]["id"], "successor_work_unit_id": "00000000-0000-4000-8000-999999999999"}]
    t = build(tmp_path, us, extra={"edges": edges})
    assert t["unknown_units"] == [{"slug": "2026-unit-0060", "cohort": "2026-09",
                                   "inputs": ["successor (its unit record cannot be read)"]}]


def test_chain_member_without_work_units_is_named(tmp_path):
    us = base_units()
    sha = write_snapshot(tmp_path, "2026-12-13", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                         taken="2026-12-13T00:00:00Z", states={"work-units": "UNKNOWN"})
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us], prev=sha)
    t = compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)
    assert t["provenance"]["chain_members_without_work_units"] == ["2026-12-13"]


def test_table_reproduces_across_processes(tmp_path):
    import os
    import subprocess
    import sys
    us, verds = d_fixture()
    snaps = tmp_path / "snaps"
    write_snapshot(snaps, "2026-12-20", us, [citation(u) for u in us], verds)
    pins = tmp_path / "pins.json"
    pins.write_text(json.dumps(PINS))
    root = Path(compute.__file__).resolve().parent.parent
    outs = []
    for seed in ("1", "2"):
        out = tmp_path / f"out{seed}"
        subprocess.run([sys.executable, "-m", "horizon.compute", str(snaps), "2026-12-20", "--out", str(out),
                        "--script-commit", "f" * 40, "--pins", str(pins)], cwd=root, check=True,
                       env={**os.environ, "PYTHONHASHSEED": seed}, capture_output=True)
        outs.append((out / "table.json").read_bytes())
    assert outs[0] == outs[1]


def test_unreadable_citations_at_the_judging_snapshot_leaves_c_unapplied(tmp_path):
    us = base_units()
    extra = {"reverts": [], "red-main": []}
    sha = write_snapshot(tmp_path, "2026-12-13", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                         extra=extra, taken="2026-12-13T00:00:00Z", states={"citations": "UNKNOWN"})
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                   extra=extra, prev=sha)
    cohort = compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)["cohorts"]["2026-09"]
    assert cohort["c_input_unreadable_units"] == 12 and "c" not in cohort["conditions"]


def test_successor_without_authored_at_means_the_unit_fails(tmp_path):
    succ = unit(90, None, shipped="2026-09-05T00:00:00Z")
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", status="superseded"), succ]
    edges = [{"work_unit_id": us[-2]["id"], "successor_work_unit_id": succ["id"]}]
    t = build(tmp_path, us, extra={"edges": edges})
    assert t["unknown_units"] == [] and t["failures_with_no_recorded_successor"] == 1


def test_comparison_c_counts_only_lands_within_28_days(tmp_path):
    us = base_units()
    cits = [citation(u, [(1000 + i, "2026-09-10T00:00:00Z")] + ([(2000 + i, "2026-10-15T00:00:00Z")] if i == 0 else []))
            if u["first_shipped_at"] else citation(u) for i, u in enumerate(us)]
    # Unit 0's second land (2026-10-15, after authored_at + 28 days) is reverted.
    reverts = [{"repo": "o/r", "pr_number": 2000, "probed_at": "2026-10-20T00:00:00Z"}]
    t = build(tmp_path, us, cits, extra={"reverts": reverts, "red-main": []})
    assert sum(c["A"] for c in t["cohorts"]["2026-09"]["cells"].values()) == 5
    assert sum(c["A"] for c in t["comparison"]["readings"]["2026-09"]["cells"].values()) == 6


def test_non_ok_citation_row_at_the_judging_snapshot_leaves_c_unapplied(tmp_path):
    us = base_units()
    extra = {"reverts": [], "red-main": []}
    cits = [citation(u) for u in us]
    cits[0]["state"] = "UNKNOWN"
    sha = write_snapshot(tmp_path, "2026-12-13", us, cits, [verdict_row(u) for u in us],
                         extra=extra, taken="2026-12-13T00:00:00Z")
    write_snapshot(tmp_path, "2026-12-20", us, [citation(u) for u in us], [verdict_row(u) for u in us],
                   extra=extra, prev=sha)
    cohort = compute.build(tmp_path, "2026-12-20", "f" * 40, PINS)["cohorts"]["2026-09"]
    assert cohort["c_input_unreadable_units"] == 1


def test_schema_9_edges_with_no_rows_leave_an_ended_unit_unknown_not_failed(tmp_path):
    # The shape is the manifest's schema, not the rows': an empty schema-9 file read no ended unit.
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", shipped="2026-09-10T00:00:00Z", status="obsolete")]
    t = build(tmp_path, us, extra={"edges": []}, schema="horizon-snapshot/9")
    assert t["failures_with_no_recorded_successor"] == 0
    assert t["unknown_units"] == [{"slug": "2026-unit-0060", "cohort": "2026-09", "inputs": [
        "successor (status snapshot 2026-12-20 recorded no edges row for the unit)"]}]


def test_schema_9_edges_row_with_no_edges_list_is_unread(tmp_path):
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", shipped="2026-09-10T00:00:00Z", status="obsolete")]
    t = build(tmp_path, us, extra={"edges": [{"work_unit_id": us[-1]["id"], "state": "ok"}]},
              schema="horizon-snapshot/9")
    assert t["failures_with_no_recorded_successor"] == 0
    assert t["unknown_units"][0]["inputs"] == ["successor (status snapshot 2026-12-20 could not read the unit's edges)"]


def test_schema_9_edges_row_with_an_empty_list_reads_no_successor(tmp_path):
    us = base_units() + [unit(60, "2026-09-01T00:00:00Z", shipped="2026-09-10T00:00:00Z", status="obsolete")]
    t = build(tmp_path, us, extra={"edges": [{"work_unit_id": us[-1]["id"], "state": "ok", "edges": []}]},
              schema="horizon-snapshot/9")
    assert t["failures_with_no_recorded_successor"] == 1 and t["unknown_units"] == []


def test_comparison_requested_first_counts_only_verdicts_by_42_days(tmp_path):
    # DEFINITIONS 6.2 and 6.4: a comparison reading counts only verdicts recorded by authored_at + 42 days
    # (2026-10-13 here), so a unit first verified through `requested` on 2026-11-01 is not requested-first in it.
    us = [unit(i, "2026-09-01T00:00:00Z", phases=2, shipped="2026-09-10T00:00:00Z") for i in range(40)]
    verds = [verdict_row(u, [("2026-11-01T00:00:00Z", "requested", "survived", 5000)] if i < 4 else
                         [("2026-09-20T00:00:00Z", "sampled", "survived", 5000)]) for i, u in enumerate(us)]
    queue = [{"work_unit_id": u["id"], "list": "selected"} for u in us[4:8]]
    t = build(tmp_path, us, verds=verds, extra={"queue": queue}, schema="horizon-snapshot/9",
              entry_extra={"queue": {"detail_truncated": False, "detail_window": {"from": "2026-09-01T00:00:00Z"}}})
    headline = t["cohorts"]["2026-09"]["cells"]["2"]["requested_first"]
    assert headline["units"] == 4 and headline["draw_unknown"] == 4  # no queue read before 2026-11-01
    cmp = t["comparison"]["readings"]["2026-09"]["cells"]["2"]["requested_first"]
    assert cmp == {"units": 0, "listed_as_drawn": 0, "not_listed": 0, "draw_unknown": 0}
