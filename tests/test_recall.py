"""labels/recall.py: the recall table on synthetic ledgers whose recall is known.

Every row here is made up; no snapshot row from the factory is committed."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from horizon.stats import wilson
from labels import recall

CUT_BEFORE = "2026-10-01T10:00:00Z"


def sid(i: int) -> str:
    return f"5e55{i:04x}-0000-4000-8000-{i:012x}"


def cid(i: int) -> str:
    return f"c4a1{i:04x}-1111-4111-8111-{i:012x}"


def chain(i: int, at: str, *, session: str | None = None, stop_class: str = "A", verb: str = "leave",
          strike: int | None = 0, outcome: str | None = None, a_reason: str | None = None,
          history: list[dict] | None = None) -> dict:
    row = {"id": cid(i), "intervention_id": cid(i), "claude_code_session_id": session or sid(i), "observed_at": at,
           "stop_class": stop_class, "verb": verb, "strike": strike, "outcome": outcome,
           "evidence": {"a_reason": a_reason}}
    row["history"] = [*(history or []), {k: v for k, v in row.items()}]
    return row


def tip(n: int, session: str, created: str, body: str = "the overlord misread the stop", title: str = "a tip",
        keyed: bool = True) -> dict:
    finding = {"finding_id": f"71900000-0000-4000-8000-{n:012x}", "created_at": created, "title": title,
               "body": body if keyed else f"target_session: {session}\n{body}",
               "resource_keys": ([f"claude-session:{session}"] if keyed else []) + ["overlord-gap:overlord-tips"]}
    return {"finding": finding, "state": "ok"}


def ledger_known() -> tuple[list[dict], list[dict]]:
    """10 chains after the cutoff, 4 of them errors (c0..c3). LS-outcome-no-change flags c0, c1, c2 (errors) and
    c4 (clean): recall 3/4, precision 3/4. Every chain is alone on its session, so no later-state signal fires.
    One more chain (c10) predates the cutoff and is joined by a tip: it is outside the universe."""
    chains = []
    for i in range(10):
        chains.append(chain(i, f"2026-11-{i + 1:02d}T10:00:00Z", outcome="no_change" if i in (0, 1, 2, 4) else None))
    chains.append(chain(10, CUT_BEFORE, outcome="no_change"))
    tips = [tip(i, sid(i), f"2026-11-{i + 1:02d}T12:00:00Z", keyed=i != 3) for i in range(4)]
    tips.append(tip(10, sid(10), "2026-10-01T12:00:00Z"))
    tips.append(tip(11, sid(99), "2026-11-20T12:00:00Z"))  # a session with no chain
    return chains, tips


def write_snapshot(root: Path, chains: list[dict], tips: list[dict], date: str = "2026-12-15") -> Path:
    snap = root / date
    snap.mkdir(parents=True)
    for name, rows in (("interventions", chains), ("tips", tips)):
        data = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode()
        (snap / f"{name}.jsonl.gz").write_bytes(gzip.compress(data, mtime=0))
    (snap / "manifest.json").write_text(json.dumps({"date": date, "files": {
        "interventions": {"path": "interventions.jsonl.gz", "state": "ok"},
        "tips": {"path": "tips.jsonl.gz", "state": "ok"}}}) + "\n")
    return snap


def operator_caught(path: Path, ids: list[str]) -> Path:
    path.write_text(json.dumps({"schema": "horizon-operator-caught/1", "frozen_at": "2026-12-16",
                                "rows": [{"intervention_id": i} for i in ids]}))
    return path


def run_recall(tmp_path: Path, *extra: str, chains=None, tips=None, out: str = "out") -> dict:
    if chains is None:
        chains, tips = ledger_known()
    snap = tmp_path / "snaps" / "2026-12-15"
    if not snap.exists():
        write_snapshot(tmp_path / "snaps", chains, tips)
    code = recall.main([str(snap), "--out", str(tmp_path / out), "--script-commit", "a" * 40, *extra])
    assert code == 0
    return json.loads((tmp_path / out / "recall.json").read_text())


def test_known_recall_and_precision_are_exact(tmp_path):
    oc = operator_caught(tmp_path / "oc.json", [cid(0), cid(3)])
    doc = run_recall(tmp_path, "--operator-caught", str(oc))
    t = doc["table"]
    assert t["universe"] == {"chains_in_snapshot": 11, "observed_at_unparseable": 0, "before_cutoff": 1, "chains": 10}
    assert t["errors"] == 4
    assert t["join"]["joined_after_cutoff"] == 4 and t["join"]["joined_before_cutoff"] == 1
    assert t["join"]["no_row"] == 1
    s = t["signals"]["LS-outcome-no-change"]
    assert s["flagged"] == 4 and s["counts"] is True
    assert (s["recall_all"]["k"], s["recall_all"]["n"], s["recall_all"]["value"]) == (3, 4, 0.75)
    assert (s["precision_floor"]["k"], s["precision_floor"]["n"], s["precision_floor"]["value"]) == (3, 4, 0.75)
    assert (s["recall_operator_caught"]["k"], s["recall_operator_caught"]["n"]) == (1, 2)
    lo, hi = s["recall_all"]["wilson95"]
    assert (lo, hi) == pytest.approx(wilson(3, 4, 0.95)) and lo == pytest.approx(0.3006, abs=5e-4) \
        and hi == pytest.approx(0.9544, abs=5e-4)
    assert s["recall_operator_caught"]["wilson95"] == pytest.approx(list(wilson(1, 2, 0.95)))
    for name in ("LS-chain-flip", "LS-later-reclass", "LS-repeat-nudge", "LS-regressed", "LS-strike-up"):
        assert t["signals"][name]["flagged"] == 0, name
        assert t["signals"][name]["precision_floor"]["wilson95"] is None  # n = 0 has no interval, never a zero
    assert t["signals"]["any-signal"]["recall_all"]["k"] == 3
    # LS16 without an owed file is evaluated nowhere
    assert t["signals"]["LS16-stranded-owed"]["evaluated"] == 0
    assert t["signals"]["LS16-stranded-owed"]["not_evaluated"] == 10
    assert t["operator_caught"] == {"listed_in_universe": 2, "ids": [cid(0), cid(3)], "errors_among_them": 2}
    assert doc["inputs"]["operator_caught"]["listed"] == 2


def test_the_baseline_is_quoted_and_a_tip_rate_is_never_published(tmp_path):
    run_recall(tmp_path)
    md = (tmp_path / "out" / "recall.md").read_text()
    js = (tmp_path / "out" / "recall.json").read_text()
    assert "7 of 28 errors flagged and 0 of 7 operator-caught" in md
    assert json.loads(js)["baseline"]["reading"] == "7 of 28 errors flagged and 0 of 7 operator-caught"
    for text in (md, js):
        low = text.lower()
        assert "tip rate" not in low and "tips per" not in low and "tip_rate" not in low
    assert "never an outcome" in md
    assert "Operator-caught: not available" in md
    assert json.loads(js)["table"]["signals"]["any-signal"]["recall_operator_caught"] is None


def test_two_runs_are_byte_identical(tmp_path):
    run_recall(tmp_path, out="a")
    run_recall(tmp_path, out="b")
    for name in ("recall.json", "recall.md"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    (tmp_path / "a" / "recall.json").read_bytes().decode("ascii")


def test_a_named_id_prefix_wins_over_the_newest_prior_chain():
    s = sid(50)
    older = chain(50, "2026-11-01T10:00:00Z", session=s)
    newer = chain(51, "2026-11-03T10:00:00Z", session=s)
    later = chain(52, "2026-11-09T10:00:00Z", session=s)  # after the tip: never the time-rule pick
    cutoff = recall.ts(recall.CUTOFF)
    named = tip(1, s, "2026-11-05T10:00:00Z", body=f"row {cid(50)[:8]} was misclassified")["finding"]
    plain = tip(2, s, "2026-11-05T10:00:00Z")["finding"]
    joined, _ = recall.join_tips([older, newer, later], [named], cutoff)
    assert list(joined) == [cid(50)]
    joined, _ = recall.join_tips([older, newer, later], [plain], cutoff)
    assert list(joined) == [cid(51)]


def test_a_tip_older_than_every_chain_of_its_session_joins_nothing():
    s = sid(60)
    joined, stats = recall.join_tips([chain(60, "2026-11-10T00:00:00Z", session=s)],
                                     [tip(1, s, "2026-11-01T00:00:00Z")["finding"]], recall.ts(recall.CUTOFF))
    assert joined == {} and stats["tip_before_rows"] == 1


def test_later_state_is_read_within_seven_days_on_the_same_session_only():
    s = sid(70)
    target = chain(70, "2026-11-01T10:00:00Z", session=s, verb="nudge", strike=0)
    inside = chain(71, "2026-11-07T10:00:00Z", session=s, stop_class="E", verb="nudge", strike=1,
                   a_reason="regressed_after_stop")
    other_session = chain(72, "2026-11-02T10:00:00Z", stop_class="E", verb="nudge", strike=3)
    ledger = recall.Ledger([target, inside, other_session])
    assert recall.ls_later_reclass(target, ledger) and recall.ls_repeat_nudge(target, ledger)
    assert recall.ls_regressed(target, ledger) and recall.ls_strike_up(target, ledger)
    outside = chain(71, "2026-11-08T10:00:01Z", session=s, stop_class="E", verb="nudge", strike=1,
                    a_reason="regressed_after_stop")
    ledger = recall.Ledger([target, outside, other_session])
    for fn in (recall.ls_later_reclass, recall.ls_repeat_nudge, recall.ls_regressed, recall.ls_strike_up):
        assert fn(target, ledger) is False, fn.__name__
    # an earlier chain is not later state
    ledger = recall.Ledger([target, chain(73, "2026-10-30T10:00:00Z", session=s, stop_class="E")])
    assert recall.ls_later_reclass(target, ledger) is False


def test_chain_flip_reads_the_chains_own_history():
    flipped = chain(80, "2026-11-01T10:00:00Z", history=[{"id": "x", "observed_at": "2026-11-01T09:00:00Z",
                                                          "stop_class": "E"}])
    assert recall.ls_chain_flip(flipped, recall.Ledger([flipped])) is True
    assert recall.ls_chain_flip(chain(81, "2026-11-01T10:00:00Z"), recall.Ledger([])) is False


def test_a_signal_whose_seed_is_missed_does_not_count(tmp_path, monkeypatch):
    planted = recall.seeds()
    # plant nothing: a "failure" the signal cannot read
    planted["LS-outcome-no-change"] = [([chain(90, "2026-11-01T10:00:00Z")], None, cid(90))] * 3
    monkeypatch.setattr(recall, "seeds", lambda: planted)
    doc = run_recall(tmp_path)
    s = doc["table"]["signals"]["LS-outcome-no-change"]
    assert s["counts"] is False and s["seeded"] == {"planted": 3, "detected": 0, "seeded": "missed"}
    assert s["meets_label_bar"] is False
    assert s["recall_all"]["k"] == 3  # still published, just not counted
    anys = doc["table"]["signals"]["any-signal"]
    assert "LS-outcome-no-change" not in anys["members"] and anys["recall_all"]["k"] == 0
    assert "missed a planted failure" in (tmp_path / "out" / "recall.md").read_text()


def test_too_few_planted_failures_is_a_miss(monkeypatch):
    planted = recall.seeds()
    planted["LS-chain-flip"] = planted["LS-chain-flip"][:2]
    monkeypatch.setattr(recall, "seeds", lambda: planted)
    assert recall.run_seeds(3, 1.0)["LS-chain-flip"]["seeded"] == "missed"


def test_every_shipped_signal_reads_its_planted_failures():
    bars = recall.thresholds()
    seeded = recall.run_seeds(bars["planted_failures_min"], bars["planted_detection_required"])
    assert set(seeded) == set(recall.SIGNALS)
    assert all(s["seeded"] == "failed-read" and s["planted"] >= bars["planted_failures_min"] for s in seeded.values())


def test_stranded_owed_counts_only_the_chains_it_evaluated(tmp_path):
    owed = tmp_path / "owed.jsonl"
    rows = [{"intervention_id": cid(0), "in_scope": True, "items": [{"verdict": "not_watched"}]},
            {"intervention_id": cid(4), "in_scope": True, "items": [{"verdict": "landed"}]},
            {"intervention_id": cid(5), "in_scope": False, "items": [{"verdict": "not_watched"}]}]
    owed.write_text("".join(json.dumps(r) + "\n" for r in rows))
    doc = run_recall(tmp_path, "--owed", str(owed))
    s = doc["table"]["signals"]["LS16-stranded-owed"]
    assert (s["evaluated"], s["not_evaluated"], s["flagged"]) == (2, 8, 1)
    assert (s["recall_all"]["k"], s["recall_all"]["n"]) == (1, 1)  # c0 is the only error it evaluated
    assert doc["inputs"]["owed"]["in_scope"] == 2
    assert "its denominators count those alone" in (tmp_path / "out" / "recall.md").read_text()


def test_operator_caught_is_read_from_the_file_not_rederived(tmp_path):
    chains, tips = ledger_known()
    # the regex proposes c1 (its tip quotes an operator correction); the frozen file lists c2 alone
    tips[1]["finding"]["body"] = "OPERATOR CORRECTION: the session was not finished"
    oc = operator_caught(tmp_path / "oc.json", [cid(2)])
    doc = run_recall(tmp_path, "--operator-caught", str(oc), chains=chains, tips=tips)
    assert doc["table"]["regex_proposed"] == {"chains": 1, "ids": [cid(1)]}
    assert doc["table"]["operator_caught"]["ids"] == [cid(2)]


def test_an_operator_caught_file_of_another_schema_is_refused(tmp_path, capsys):
    chains, tips = ledger_known()
    snap = write_snapshot(tmp_path / "snaps", chains, tips)
    bad = tmp_path / "oc.json"
    bad.write_text(json.dumps({"schema": "something-else", "rows": []}))
    code = recall.main([str(snap), "--out", str(tmp_path / "out"), "--script-commit", "a" * 40,
                        "--operator-caught", str(bad)])
    assert code == 1 and "horizon-operator-caught/1" in capsys.readouterr().err
    assert not (tmp_path / "out" / "recall.json").exists()


def test_the_unavailable_reason_is_recorded(tmp_path):
    doc = run_recall(tmp_path, "--operator-caught-unavailable", "MISSING_AT_REF: not at R")
    assert doc["inputs"]["operator_caught"] == {"unavailable": "MISSING_AT_REF: not at R"}
    assert "MISSING_AT_REF: not at R" in (tmp_path / "out" / "recall.md").read_text()


def test_a_snapshot_without_tips_is_an_error(tmp_path):
    snap = tmp_path / "2026-12-15"
    snap.mkdir()
    (snap / "interventions.jsonl.gz").write_bytes(gzip.compress(b""))
    assert recall.main([str(snap), "--out", str(tmp_path / "out"), "--script-commit", "a" * 40]) == 1
