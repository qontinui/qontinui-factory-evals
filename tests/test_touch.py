"""labels/touch.py: the operator-touch series against a fake coord and a fake gh (no network).

Every answer here is made up; the shapes are the ones coord and GitHub serve (read 2026-12-18)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from horizon import publish
from labels import touch

AS_OF = "2026-12-18T00:00:00Z"
SINCE = "2026-12-11T00:00:00Z"
TENANT = "7e7a0000-0000-4000-8000-000000000001"
OTHER = "0ther000-0000-4000-8000-000000000002"


def summary_answer(human=12, unknown=5, emitting=4, live=6, first="2026-11-26T15:12:00Z", verdict="insufficient_coverage",
                   tenant=TENANT) -> dict:
    reason = None if verdict == "measured" else "devices_with_live_sessions_not_emitting"
    part = {"verdict": verdict, "reason": reason}
    return {
        "acting_tenant": {"tenant_id": tenant}, "ok": True,
        "coverage": {"human_inputs_in_window": human, "unknown_inputs_in_window": unknown,
                     "inputs_in_window": human + unknown, "emitting_devices": emitting,
                     "devices_with_live_sessions": live, "first_input_at": first, "unknown_actor_share": 0.3,
                     "operator_identity_coverage": 0.001, "session_unproven_share": 0.09, "outbox_dropped": None},
        "inputs_per_shipped_unit": {**part, "covered_units": 55, "shipped_units": 151,
                                    "human_inputs": {"mean": 0.9, "p50": 0, "p90": 3, "max": 7},
                                    "human_inputs_by_session_state": {"at_prompt": 40, "unknown": 0, "working": 11}},
        "touch_free_share": dict(part), "agents_per_operator_active_hour": dict(part),
        "operator_active_time": {"operator_active_hours": 11.4},
    }


def doc_row(kind, name, by="session:x", at="2026-12-01T00:00:00Z", tier="allow_with_notification",
            source="operator_kind") -> dict:
    return {"kind": kind, "name": name, "updated_by": by, "updated_at": at, "current_version": 2,
            "agent_write_effective_tier": tier, "agent_write_source": source}


DOCS = [
    doc_row("policy", "a"),
    doc_row("policy", "b", by="operator:jo@example.com", at="2026-12-15T10:00:00Z"),  # in the week: counted
    doc_row("policy", "c", by="operator:jo@example.com", at="2026-12-01T10:00:00Z"),  # before the week
    doc_row("decision_record", "d", by="device:abc", at="2026-12-16T00:00:00Z"),       # an agent, not the operator
    doc_row("prompt_template", "e", by="auto-publisher", at="2026-12-16T00:00:00Z"),
]


class FakeCoord:
    """snapshot.Coord's tool() and get(): the week's summary, per-window summaries, the questions and the list."""

    def __init__(self, *, week=None, windows=None, docs=None, questions=None, dead=False, fail=()):
        self.calls: list[tuple[str, dict]] = []
        self.week = summary_answer() if week is None else week
        self.windows = windows or {}  # since -> answer (or None: the read fails)
        self.docs = DOCS if docs is None else docs
        self.questions = {"total": 73, "count": 1} if questions is None else questions
        self.dead = dead
        self.fail = set(fail)

    def tool(self, name, args):
        self.calls.append((name, dict(args)))
        if self.dead or name in self.fail:
            return None, "http None: transport: ConnectionRefusedError"
        if name == touch.SUMMARY_TOOL:
            if args["since"] == SINCE and args["until"] == AS_OF:
                return self.week, None
            answer = self.windows.get(args["since"], summary_answer(human=0, emitting=0, live=1))
            return (answer, None) if answer is not None else (None, "jsonrpc error: boom")
        if name == touch.QUESTIONS_TOOL:
            assert args == {"audience": "operator", "limit": 1}
            return {"acting_tenant": {"tenant_id": TENANT}, **self.questions}, None
        raise AssertionError(f"a door touch never uses: {name}")

    def get(self, path):
        if path == "/health":
            return 200, {"build_sha": "feedface"}
        assert path == touch.DOCUMENTS_PATH
        if self.dead or path in self.fail:
            return None, "transport: ConnectionRefusedError"
        if isinstance(self.docs, tuple):
            return self.docs
        return 200, {"documents": self.docs, "count": len(self.docs), "total": len(self.docs)}


class FakeCred:
    def __init__(self, tenant: str | None = TENANT):
        self.tenant_id = tenant

    def token(self):
        return "token"


def event(n: int, at: str, kind: str = "PushEvent", body: str | None = None, commit: str | None = None) -> dict:
    payload: dict = {}
    if body is not None:
        payload["pull_request"] = {"body": body}
    if commit is not None:
        payload["commits"] = [{"message": commit}]
    return {"id": str(n), "type": kind, "created_at": at, "payload": payload}


class FakeGh:
    def __init__(self, pages=None, login="op-login", fail_page=None, fail_user=False):
        self.pages = pages if pages is not None else [[
            event(10, "2026-12-15T00:00:00Z", "PullRequestEvent", body="x\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)"),
            event(9, "2026-12-14T00:00:00Z", commit="fix\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"),
            event(8, "2026-12-13T00:00:00Z", "IssueCommentEvent"),
            event(7, "2026-12-01T00:00:00Z"),  # before the week
        ]]
        self.login = login
        self.fail_page = fail_page
        self.fail_user = fail_user
        self.calls: list[list[str]] = []

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[:3] == ["gh", "api", "user"]:
            return (1, "", "gh: not logged in") if self.fail_user else (0, self.login + "\n", "")
        page = int(argv[2].rsplit("page=", 1)[1])
        if page == self.fail_page:
            return 1, "", "HTTP 502"
        return 0, json.dumps(self.pages[page - 1] if page <= len(self.pages) else []), ""


@pytest.fixture(autouse=True)
def owner_tenant(monkeypatch):
    monkeypatch.setenv("QONTINUI_TENANT_ID", TENANT)


def caught_rows() -> list[dict]:
    """Seven made-up operator-caught rows, each a window the fake summary answers by its own since."""
    return [{"intervention_id": f"0000000{i}-0000-4000-8000-00000000000{i}", "observed_at": f"2026-12-0{i}T10:00:00Z",
             "tip_created_at": f"2026-12-0{i}T11:00:00Z"} for i in range(1, 8)]


def setup(tmp_path: Path, rows=None, prev=None) -> dict:
    snap = tmp_path / "snap" / "2026-12-18"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text('{"date": "2026-12-18"}\n')
    paths = {"snap": snap, "out": tmp_path / "touch" / "2026-12-18.json",
             "inputs": tmp_path / "touch" / "2026-12-18.operator-inputs.json"}
    if rows is not None:
        paths["oc"] = tmp_path / "operator-caught.json"
        paths["oc"].write_text(json.dumps({"schema": "horizon-operator-caught/1", "rows": rows}))
    if prev is not None:
        paths["prev"] = tmp_path / "prev.json"
        paths["prev"].write_text(json.dumps(prev))
    return paths


def argv(p: dict, *extra: str) -> list[str]:
    out = [str(p["snap"]), "--out", str(p["out"]), "--inputs-out", str(p["inputs"]), "--as-of", AS_OF,
           "--coord", "https://coord.example", "--script-commit", "c" * 40]
    out += ["--operator-caught", str(p["oc"])] if "oc" in p else ["--operator-caught-unavailable", "none in test"]
    out += ["--prev-touch", str(p["prev"])] if "prev" in p else ["--prev-touch-unavailable", "first week"]
    return out + list(extra)


def run(p: dict, coord=None, gh=None, *extra: str) -> tuple[int, dict | None]:
    code = touch.main(argv(p, *extra), coord=coord or FakeCoord(), cred=FakeCred(), gh=gh or FakeGh())
    doc = json.loads(p["out"].read_text()) if p["out"].is_file() else None
    return code, doc


# --- the headline and the file pair --------------------------------------------------------------------------

def test_the_week_is_written_with_its_served_summary_kept_verbatim(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    code, doc = run(p)
    assert code == 0
    inputs = json.loads(p["inputs"].read_text())
    assert inputs["schema"] == touch.INPUTS_SCHEMA and inputs["answer"] == summary_answer()
    assert inputs["window"] == {"since": SINCE, "until": AS_OF} == doc["window"]
    assert doc["operator_inputs_sha256"] == hashlib.sha256(p["inputs"].read_bytes()).hexdigest()
    assert doc["operator_inputs_file"] == p["inputs"].name
    assert doc["snapshot_manifest_sha256"] == hashlib.sha256((p["snap"] / "manifest.json").read_bytes()).hexdigest()
    h = doc["headline"]
    assert (h["human_inputs"], h["unknown_actor_inputs"], h["emitting_devices"], h["devices_with_live_sessions"]) == \
        (12, 5, 4, 6)
    assert h["verdicts"]["inputs_per_shipped_unit"]["verdict"] == "insufficient_coverage"
    oi = doc["sources"]["operator_inputs"]
    assert oi["per_shipped_unit"]["human_inputs"]["p90"] == 3 and oi["per_shipped_unit"]["covered_units"] == 55
    assert oi["coverage"]["outbox_dropped"] is None  # UNKNOWN as served, never 0
    assert doc["date"] == "2026-12-18" and doc["script_commit"] == "c" * 40 and doc["tenant_id"] == TENANT
    assert not list(p["out"].parent.glob("*.tmp"))


def test_the_cross_checks_are_never_added_to_the_headline(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p)
    assert doc["sources"]["review_feed_undo"]["operator_edited_heads"] == 1
    assert doc["sources"]["github"]["in_window"] == 3
    assert doc["headline"]["human_inputs"] == 12  # the summary's human count alone
    assert "never added" in doc["cross_checks"]


def test_an_unread_summary_is_unknown_never_zero(tmp_path):
    p = setup(tmp_path)
    code, doc = run(p, FakeCoord(fail={touch.SUMMARY_TOOL}))
    assert code == 0  # the other reads were answered
    oi = doc["sources"]["operator_inputs"]
    assert oi["state"] == "unread" and "ConnectionRefusedError" in oi["why"]
    assert doc["headline"]["human_inputs"] is None and doc["headline"]["verdicts"] is None
    inputs = json.loads(p["inputs"].read_text())
    assert inputs["state"] == "unread" and inputs["answer"] is None


def test_an_answer_from_another_tenant_is_not_read(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p, FakeCoord(week=summary_answer(tenant=OTHER)))
    oi = doc["sources"]["operator_inputs"]
    assert oi["state"] == "unread" and OTHER in oi["why"]
    assert doc["reads"]["failed"] == {touch.SUMMARY_TOOL: 1}


def test_no_answered_read_writes_the_files_and_exits_3(tmp_path):
    p = setup(tmp_path)
    code, doc = run(p, FakeCoord(dead=True))
    assert code == 3 and doc["reads"]["answered"] == 0
    assert all(s["state"] == "unread" for k, s in doc["sources"].items() if k != "github")


def test_a_credential_for_another_tenant_is_refused_and_nothing_written(tmp_path, capsys):
    p = setup(tmp_path)
    coord = FakeCoord()
    code = touch.main(argv(p), coord=coord, cred=FakeCred(OTHER), gh=FakeGh())
    assert code == 4 and "not QONTINUI_TENANT_ID" in capsys.readouterr().err
    assert not p["out"].exists() and not p["inputs"].exists() and coord.calls == []


def test_a_snapshot_without_a_manifest_is_an_input_error(tmp_path):
    p = setup(tmp_path)
    (p["snap"] / "manifest.json").unlink()
    code, doc = run(p)
    assert code == 1 and doc is None


@pytest.mark.parametrize("as_of", ["2026-12-18", "yesterday"])
def test_an_as_of_without_a_zone_is_usage(tmp_path, as_of):
    p = setup(tmp_path)
    args = argv(p)
    args[args.index("--as-of") + 1] = as_of
    assert touch.main(args, coord=FakeCoord(), cred=FakeCred(), gh=FakeGh()) == 2


# --- validation (report section 6.1 E3) ---------------------------------------------------------------------------

def windows(states: list[str]) -> dict:
    """One summary per caught row (keyed by its window's since), answering the given state."""
    answers = {"seen": summary_answer(human=2, emitting=3, live=3),
               "not_seen": summary_answer(human=0, emitting=3, live=3),
               "no_device": summary_answer(human=0, emitting=0, live=2),
               "before_store": summary_answer(human=0, emitting=0, live=1, first="2026-12-30T00:00:00Z"),
               "empty_store": summary_answer(human=0, emitting=0, live=1, first=None),
               "could_not_look": {"acting_tenant": {"tenant_id": TENANT}, "coverage": {
                   "first_input_at": None, "outbox_dropped": None, "store": "could_not_look"}},
               "no_device_count": summary_answer(human=0, emitting=None, live=None),
               "fails": None}
    return {f"2026-12-0{i}T10:00:00Z": answers[s] for i, s in enumerate(states, start=1)}


def test_fewer_than_four_seen_labels_the_series_a_floor(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    states = ["seen", "seen", "seen", "not_seen", "no_device", "before_store", "not_seen"]
    _, doc = run(p, FakeCoord(windows=windows(states)))
    v = doc["validation"]
    assert [r["state"] for r in v["rows"]] == ["seen", "seen", "seen", "not_seen", "not_covered", "not_covered",
                                               "not_seen"]
    assert (v["seen"], v["not_seen"], v["not_covered"], v["unread"]) == (3, 2, 2, 0)
    assert (v["reference"], v["min_seen"], v["reference_matches"]) == (7, 4, True)
    assert doc["label"] == "floor" and v["scope"].startswith("tenant-wide")


@pytest.mark.parametrize("states, label", [
    (["seen", "seen", "seen", "fails", "not_seen", "not_seen", "not_seen"], "unvalidated"),
    (["fails"] * 7, "unvalidated"),
    (["seen", "fails", "not_seen", "not_seen", "not_seen", "not_seen", "not_seen"], "floor"),
])
def test_a_floor_is_called_only_when_the_unread_rows_could_not_lift_it(tmp_path, states, label):
    p = setup(tmp_path, rows=caught_rows())
    _, doc = run(p, FakeCoord(windows=windows(states)))
    assert doc["label"] == label


def test_a_window_coord_could_not_look_at_is_unread_not_uncovered(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    _, doc = run(p, FakeCoord(windows=windows(["could_not_look"] + ["seen"] * 6)))
    row = doc["validation"]["rows"][0]
    assert row["state"] == "unread" and "could not look" in row["why"]


def test_a_window_with_no_device_count_is_unread_not_unseen(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    _, doc = run(p, FakeCoord(windows=windows(["no_device_count"] + ["seen"] * 6)))
    row = doc["validation"]["rows"][0]
    assert row["state"] == "unread" and "emitting-device count" in row["why"]


def test_four_seen_makes_a_series(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    _, doc = run(p, FakeCoord(windows=windows(["seen"] * 4 + ["not_seen", "empty_store", "seen"])))
    assert doc["validation"]["seen"] == 5 and doc["label"] == "series"


def test_each_window_runs_from_the_error_to_its_tip_plus_the_slack(tmp_path):
    rows = caught_rows()
    rows[0]["observed_at"], rows[0]["tip_created_at"] = "2026-12-01T12:00:00Z", "2026-12-01T10:00:00Z"  # inverted
    p = setup(tmp_path, rows=rows)
    coord = FakeCoord()
    run(p, coord)
    asked = [a for n, a in coord.calls if n == touch.SUMMARY_TOOL and a["since"] != SINCE]
    assert asked[0] == {"since": "2026-12-01T10:00:00Z", "until": "2026-12-01T12:05:00Z"}
    assert asked[1] == {"since": "2026-12-02T10:00:00Z", "until": "2026-12-02T11:05:00Z"}
    assert len(asked) == 7


def test_a_row_without_times_is_unread_not_unseen(tmp_path):
    rows = caught_rows()
    rows[2].pop("tip_created_at")
    p = setup(tmp_path, rows=rows)
    _, doc = run(p)
    r = doc["validation"]["rows"][2]
    assert r["state"] == "unread" and "observed_at" in r["why"]


def test_no_operator_caught_list_leaves_the_series_unvalidated(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p)
    assert doc["validation"]["state"] == "unvalidated" and doc["validation"]["why"] == "none in test"
    assert doc["label"] == "unvalidated" and doc["validation"]["seen"] is None


def test_thresholds_come_from_the_registered_file():
    assert touch.thresholds() == (7, 4)


# --- the cross-checks -------------------------------------------------------------------------------------------

def test_review_feed_counts_operator_heads_in_the_week_only(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p)
    rf = doc["sources"]["review_feed_undo"]
    assert rf["documents"] == [{"document": "policy/b", "updated_at": "2026-12-15T10:00:00Z", "current_version": 2}]
    assert rf["heads_by_editor"] == {"agent": 2, "operator": 2, "system": 1}
    assert "head only" in rf["coverage"]


def test_a_truncated_document_list_is_unread(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p, FakeCoord(docs=(200, {"documents": DOCS[:2], "count": 2, "total": 9})))
    for key in ("review_feed_undo", "agent_write_tier"):
        assert doc["sources"][key]["state"] == "unread" and "truncated" in doc["sources"][key]["why"]


def test_tier_changes_are_unknown_without_a_previous_file(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p)
    tier = doc["sources"]["agent_write_tier"]
    assert tier["changes"] is None and tier["why"] == "first week" and tier["tiers"]["policy/a"] == [
        "allow_with_notification", "operator_kind"]


def test_tier_changes_are_counted_against_the_previous_file(tmp_path):
    prev = {"schema": touch.SCHEMA, "date": "2026-12-11",
            "sources": {"agent_write_tier": {"tiers": {"policy/a": ["allow", "default"],
                                                       "policy/b": ["allow_with_notification", "operator_kind"],
                                                       "policy/gone": ["allow", "default"]}},
                        "operator_inputs": {"human_inputs": 20}}}
    p = setup(tmp_path, prev=prev)
    _, doc = run(p)
    tier = doc["sources"]["agent_write_tier"]
    assert tier["changes"] == 1 and tier["baseline"] == "2026-12-11" and tier["kind_actions"] == ["policy"]
    assert tier["changed"] == [{"document": "policy/a", "from": ["allow", "default"],
                                "to": ["allow_with_notification", "operator_kind"], "action": "kind"}]
    assert tier["removed"] == ["policy/gone"] and "decision_record/d" in tier["added"]
    tr = doc["trend"]
    assert (tr["previous_human_inputs"], tr["change"], tr["fall"], tr["pending_operator_questions"]) == (20, -8, True,
                                                                                                         73)


def test_tier_writes_count_per_document_or_per_kind_and_never_deploys_or_unread_pairs(tmp_path):
    docs = [doc_row("policy", n, tier="allow", source="operator_kind") for n in ("a", "b", "c")]  # one kind write
    docs += [doc_row("rule", "own", tier="deny", source="operator"),        # the document's own tier: one action
             doc_row("rule", "moved", tier="allow", source="default"),      # a compiled default moved: no action
             doc_row("rule", "was_null", tier="allow", source="default")]   # last week served no access fields
    base = {f"policy/{n}": ["deny", "operator_kind"] for n in ("a", "b", "c")}
    base.update({"rule/own": ["allow", "operator_kind"], "rule/moved": ["deny", "default"],
                 "rule/was_null": [None, None]})
    p = setup(tmp_path, prev={"schema": touch.SCHEMA, "date": "2026-12-11",
                              "sources": {"agent_write_tier": {"tiers": base}}})
    _, doc = run(p, FakeCoord(docs=docs))
    tier = doc["sources"]["agent_write_tier"]
    assert (tier["changes_read"], tier["document_actions"], tier["kind_actions"]) == (2, 1, ["policy"])
    assert (tier["default_moves"], tier["unknown_pairs"]) == (1, 1)
    assert tier["changes"] is None  # an unknown pair may hide a write: the count is UNKNOWN, never 2


def test_a_week_served_without_access_fields_counts_no_tier_change(tmp_path):
    docs = [{**doc_row("policy", n), "agent_write_effective_tier": None, "agent_write_source": None}
            for n in ("a", "b")]
    base = {"policy/a": ["allow", "default"], "policy/b": ["deny", "operator"]}
    p = setup(tmp_path, prev={"schema": touch.SCHEMA, "date": "2026-12-11",
                              "sources": {"agent_write_tier": {"tiers": base}}})
    _, doc = run(p, FakeCoord(docs=docs))
    tier = doc["sources"]["agent_write_tier"]
    assert tier["state"] == "unread" and tier["changes"] is None


def test_an_unrecognised_source_or_a_malformed_baseline_is_unknown_never_a_deploy(tmp_path):
    docs = [doc_row("policy", "a", tier="allow", source="operator_tenant"), doc_row("policy", "b", tier="allow",
                                                                                   source="default")]
    base = {"policy/a": ["deny", "default"], "policy/b": "garbage"}
    p = setup(tmp_path, prev={"schema": touch.SCHEMA, "date": "2026-12-11",
                              "sources": {"agent_write_tier": {"tiers": base}}})
    _, doc = run(p, FakeCoord(docs=docs))
    tier = doc["sources"]["agent_write_tier"]
    assert (tier["unknown_pairs"], tier["default_moves"], tier["changes"]) == (2, 0, None)


def test_a_previous_file_of_another_schema_is_no_baseline(tmp_path):
    p = setup(tmp_path, prev={"schema": "something/9"})
    _, doc = run(p)
    assert doc["sources"]["agent_write_tier"]["changes"] is None
    assert "is not horizon-touch/1" in doc["trend"]["previous_why"]


def test_github_events_are_never_human(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p)
    gh = doc["sources"]["github"]
    assert (gh["in_window"], gh["agent_marked"], gh["unmarked"]) == (3, 2, 1)
    assert gh["by_type"] == {"IssueCommentEvent": 1, "PullRequestEvent": 1, "PushEvent": 1}
    assert gh["login"] == "op-login" and gh["covered_share"] == 1.0 and gh["cap_reached"] is False
    assert gh["attribution"].startswith("unknown")


def test_a_capped_events_read_reaches_back_to_its_lowest_id(tmp_path):
    # 300 events; the lowest id was created on 2026-12-17T12:00Z although an older straggler sits among them
    page = [event(1000 + i, "2026-12-17T18:00:00Z") for i in range(100)]
    pages = [page, page, page[:98] + [event(5, "2026-11-20T00:00:00Z"), event(1, "2026-12-17T12:00:00Z")]]
    p = setup(tmp_path)
    _, doc = run(p, gh=FakeGh(pages=pages))
    gh = doc["sources"]["github"]
    assert gh["events_read"] == 300 and gh["cap_reached"] is True
    assert gh["reaches_back_to"] == "2026-12-17T12:00:00Z" and gh["covered_share"] == round(12 / (7 * 24), 4)


def test_a_failed_later_page_keeps_what_was_read_and_says_so(tmp_path):
    pages = [[event(9, "2026-12-16T00:00:00Z"), event(8, "2026-12-15T00:00:00Z")], [event(1, "2026-12-14T00:00:00Z")]]
    p = setup(tmp_path)
    _, doc = run(p, gh=FakeGh(pages=pages, fail_page=2))
    gh = doc["sources"]["github"]
    assert gh["state"] == "read" and gh["events_read"] == 2 and "page 2 failed" in gh["cut_short"]
    assert gh["reaches_back_to"] == "2026-12-15T00:00:00Z"


@pytest.mark.parametrize("fake,why", [(FakeGh(fail_user=True), "gh api user failed"),
                                      (FakeGh(fail_page=1), "gh api events failed")])
def test_an_unreadable_github_is_unread(tmp_path, fake, why):
    p = setup(tmp_path)
    _, doc = run(p, gh=fake)
    assert doc["sources"]["github"]["state"] == "unread" and why in doc["sources"]["github"]["why"]


def test_a_missing_or_hung_gh_is_a_failed_read_not_a_lost_week(tmp_path, monkeypatch):
    assert touch.gh_runner(["/nonexistent/gh-for-test", "api", "user"])[0] == 127
    monkeypatch.setattr(touch, "GH_TIMEOUT_SECS", 0.2)
    rc, _, why = touch.gh_runner(["sleep", "5"])
    assert rc == 124 and "did not answer" in why
    p = setup(tmp_path)
    code, doc = run(p, None, lambda a: touch.gh_runner(["/nonexistent/gh-for-test", *a[1:]]))
    assert code == 0 and doc["sources"]["github"]["state"] == "unread"
    assert doc["headline"]["human_inputs"] == 12  # the week's series stands without its cross-check


def test_gh_runs_without_the_coord_bearer(monkeypatch):
    import sys
    monkeypatch.setenv("COORD_DEVICE_JWT", "secret-bearer")
    rc, out, _ = touch.gh_runner([sys.executable, "-c", "import os; print(os.environ.get('COORD_DEVICE_JWT', 'absent'))"])
    assert rc == 0 and out.strip() == "absent"


def test_a_named_login_skips_the_gh_user_read(tmp_path):
    p = setup(tmp_path)
    gh = FakeGh()
    run(p, None, gh, "--github-login", "named")
    assert ["gh", "api", "user", "--jq", ".login"] not in gh.calls
    assert gh.calls[0][2].startswith("/users/named/events")


def test_pending_questions_without_a_total_are_unknown(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p, FakeCoord(questions={"count": 0, "questions": []}))
    tr = doc["trend"]
    assert tr["pending_operator_questions"] is None and tr["pending_operator_questions_why"] == "coord served no total"
    assert tr["change"] is None and tr["fall"] is None and tr["previous_why"] == "first week"


# --- each error's own session, beside the check ---------------------------------------------------------------------

def sid(i: int) -> str:
    return f"abcdef0{i}-0000-4000-8000-00000000000{i}"


def session_rows() -> list[dict]:
    return [{**row, "claude_code_session_id": sid(i)} for i, row in enumerate(caught_rows(), start=1)]


def entry(i: int, state: str, reason: str | None = None) -> dict:
    """One `session_filter.sessions` entry in coord's shape (qontinui-coord#5270)."""
    known = state != "session_unknown"
    human, unknown = (2 if state == "recorded" else 0), (1 if state in ("recorded", "unknown_only") else 0)
    return {"claude_code_session_id": sid(i), "state": state, "reason": reason,
            "coord_session_rows": 1 if known else 0, "emitter": "emitting" if known else None,
            "human_inputs_in_window": human if known else None, "unknown_inputs_in_window": unknown if known else None,
            "other_inputs_in_window": 0 if known else None, "inputs_in_window": human + unknown if known else None}


def with_sessions(base: dict, blocks: list) -> dict:
    """windows() with a session_filter block on each answer; a dict with `state` is the one entry, None no block."""
    out = {}
    for i, block in enumerate(blocks, start=1):
        since = f"2026-12-0{i}T10:00:00Z"
        answer = None if base[since] is None else dict(base[since])
        if answer is not None and block is not None:
            answer["session_filter"] = {"requested": [sid(i)], "sessions": [block]} if "state" in block else block
        out[since] = answer
    return out


def one_session(tmp_path: Path, block: dict | None, **row) -> dict:
    """The published first row, its window `seen`, when coord serves `block` for it."""
    rows = session_rows()
    rows[0].update(row)
    p = setup(tmp_path, rows=rows)
    blocks = [block] + [entry(i, "recorded") for i in range(2, 8)]
    _, doc = run(p, FakeCoord(windows=with_sessions(windows(["seen"] * 7), blocks)))
    return doc["validation"]["rows"][0]


def test_each_error_sends_its_own_session_and_the_week_read_sends_none(tmp_path):
    rows = session_rows()
    rows[1]["claude_code_session_id"] = "ABCDEF02-0000-4000-8000-000000000002"
    rows[2].pop("claude_code_session_id")
    coord = FakeCoord()
    run(setup(tmp_path, rows=rows), coord)
    asked = [a for n, a in coord.calls if n == touch.SUMMARY_TOOL]
    assert len(asked) == 8
    assert asked[0] == {"since": SINCE, "until": AS_OF}
    assert asked[1] == {"since": "2026-12-01T10:00:00Z", "until": "2026-12-01T11:05:00Z",
                        "session_ids": "abcdef01-0000-4000-8000-000000000001"}
    assert asked[2]["session_ids"] == "abcdef02-0000-4000-8000-000000000002"
    assert asked[3] == {"since": "2026-12-03T10:00:00Z", "until": "2026-12-03T11:05:00Z"}


def test_coords_session_states_are_published_as_served_and_counted_apart(tmp_path):
    blocks = [entry(1, "recorded"), entry(2, "unknown_only"), entry(3, "none_recorded"),
              entry(4, "unverifiable", "window_predates_session_retention"),
              entry(5, "session_unknown", "no_session_row_in_this_tenant_or_pruned"), None, entry(7, "recorded")]
    rows = session_rows()
    rows[6].pop("claude_code_session_id")
    _, doc = run(setup(tmp_path, rows=rows), FakeCoord(windows=with_sessions(windows(["not_seen"] * 7), blocks)))
    v = doc["validation"]
    assert [r["session"] for r in v["rows"][:5]] == blocks[:5]
    assert v["session_states"] == {"recorded": 1, "unknown_only": 1, "none_recorded": 1, "unverifiable": 1,
                                   "session_unknown": 1, "not_sent": 1, "unread": 1}
    assert sum(v["session_states"].values()) == v["rows_checked"] == 7
    assert v["seen"] == 0 and v["not_seen"] == 7
    assert "only recorded is a recorded touch" in v["scope"] and "never an absence" in v["scope"]


@pytest.mark.parametrize("raw, why", [
    (None, "the row carries no claude_code_session_id"),
    ("", "the row carries no claude_code_session_id"),
    ("not-a-uuid", "the row's claude_code_session_id is not a UUID"),
    (17, "the row's claude_code_session_id is not a UUID"),
])
def test_a_row_without_a_usable_session_id_is_not_sent_and_still_checked_tenant_wide(tmp_path, raw, why):
    row = one_session(tmp_path, entry(1, "recorded"), claude_code_session_id=raw)
    assert row["session"] == {"claude_code_session_id": raw, "state": "not_sent", "why": why}
    assert row["state"] == "seen"


@pytest.mark.parametrize("raw, why", [
    (sid(1), "no window to read"),
    ("not-a-uuid", "the row's claude_code_session_id is not a UUID"),
    (None, "the row carries no claude_code_session_id"),
])
def test_a_row_without_a_window_asks_about_no_session(tmp_path, raw, why):
    row = one_session(tmp_path, entry(1, "recorded"), claude_code_session_id=raw, tip_created_at=None)
    assert row["session"] == {"claude_code_session_id": raw, "state": "not_sent", "why": why}
    assert row["state"] == "unread"


@pytest.mark.parametrize("block, why", [
    (None, "coord served no session_filter block"),
    ({"requested": [sid(1)], "verdict": "could_not_look", "reason": "store_unreadable"},
     "coord could not look: store_unreadable"),
    ({"requested": [sid(1)]}, "the session_filter block carries no sessions list"),
    ({"requested": [sid(1)], "sessions": []}, "coord's answer does not name the session sent"),
    ({"requested": [sid(1)], "sessions": [entry(2, "recorded")]}, "coord's answer does not name the session sent"),
])
def test_an_answer_that_says_nothing_about_the_session_is_unread(tmp_path, block, why):
    row = one_session(tmp_path, block)
    assert row["session"] == {"claude_code_session_id": sid(1), "state": "unread", "why": why}
    assert row["state"] == "seen"


def test_a_state_this_script_does_not_know_is_unread_and_kept(tmp_path):
    assert one_session(tmp_path, entry(1, "probably"))["session"] == {
        "claude_code_session_id": sid(1), "state": "unread", "served_state": "probably",
        "why": "coord served a state this script does not know"}


def test_a_failed_read_leaves_the_session_unread_with_its_reason(tmp_path):
    base = windows(["fails"] + ["seen"] * 6)
    _, doc = run(setup(tmp_path, rows=session_rows()), FakeCoord(windows=with_sessions(base, [None] * 7)))
    row = doc["validation"]["rows"][0]
    assert row["session"] == {"claude_code_session_id": sid(1), "state": "unread",
                              "why": "read failed: jsonrpc error: boom"}
    assert row["state"] == "unread"


def test_letter_case_does_not_hide_coords_answer(tmp_path):
    upper = {**entry(1, "recorded"), "claude_code_session_id": sid(1).upper()}
    assert one_session(tmp_path, upper)["session"]["state"] == "recorded"
    assert one_session(tmp_path / "b", entry(1, "recorded"),
                       claude_code_session_id=sid(1).upper())["session"]["state"] == "recorded"


@pytest.mark.parametrize("state", ["recorded", "session_unknown"])
def test_the_session_answer_never_moves_the_registered_check(tmp_path, state):
    base = windows(["seen", "seen", "seen", "not_seen", "no_device", "before_store", "not_seen"])
    _, doc = run(setup(tmp_path, rows=session_rows()),
                 FakeCoord(windows=with_sessions(base, [entry(i, state) for i in range(1, 8)])))
    v = doc["validation"]
    assert v["session_states"][state] == 7
    assert [r["state"] for r in v["rows"]] == ["seen", "seen", "seen", "not_seen", "not_covered", "not_covered",
                                               "not_seen"]
    assert v["seen"] == 3 and doc["label"] == "floor"


def test_no_list_to_check_leaves_no_session_counts(tmp_path):
    _, doc = run(setup(tmp_path))
    assert doc["validation"]["session_states"] is None


# --- the month's page ---------------------------------------------------------------------------------------------

def page_tree(tmp_path: Path, doc: dict | bytes | None) -> Path:
    table = tmp_path / "ledger" / "tables" / "2026-12-18" / "table.md"
    table.parent.mkdir(parents=True)
    table.write_text("# table\n")
    if doc is not None:
        t = tmp_path / "ledger" / "touch" / "2026-12-18.json"
        t.parent.mkdir(parents=True)
        t.write_bytes(doc if isinstance(doc, bytes) else json.dumps(doc).encode())
    return table


def test_the_page_carries_the_series_with_its_coverage_per_source(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    _, doc = run(p, FakeCoord(windows=windows(["seen", "not_seen", "no_device", "no_device", "no_device",
                                                "no_device", "fails"])))
    body = publish.page_body(page_tree(tmp_path, doc))
    assert body.startswith("# table\n\n## Operator touch 2026-12-18 (floor)\n")
    assert "12 human, 5 unknown-actor (never added)" in body and "4 of 6 devices emitting" in body
    assert "outbox_dropped UNKNOWN" in body
    assert "1 document heads operator-edited" in body
    assert "UNKNOWN operator tier writes since the touch file of UNKNOWN" in body
    assert "3 in the window (2 agent-marked), covering 1.0 of the week" in body
    assert "1 of 7 operator-caught errors seen" in body
    assert "- **7-error check: the series is a floor.** The count may be too low: too few of the errors the operator is " \
           "known to have caught have any human input recorded in their window. 1 of 7 operator-caught errors seen as a touch in their window (need 4)" in body
    assert "73 pending operator questions" in body and "the previous touch file (UNKNOWN)" in body
    assert "Tenant-wide: a seen row" in body
    assert body.endswith('keeps its title "task horizon, touch UNKNOWN" until the level reads the series (DEFINITIONS.md '
                         "section 7, Operator touch); the series sits beside the level and is never its denominator. "
                         "This week the series is a floor, so the title stands.\n")


def test_a_measured_validated_series_is_said_so_beside_the_unchanged_title(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    _, doc = run(p, FakeCoord(week=summary_answer(verdict="measured"), windows=windows(["seen"] * 7)))
    body = publish.page_body(page_tree(tmp_path, doc))
    assert "This week the series is measured and validated. It is the first kind of week that could lift the " \
           "title, but the level does not read the series yet, so the title still stands.\n" in body
    assert body.endswith("so the title still stands.\n") and "no longer" not in body
    assert "- **7-error check: passed.** Enough of the known errors have some human input recorded in their " \
           "window; this does not say the week was fully measured. 7 of 7 operator-caught errors seen" in body


def test_an_unreadable_touch_file_is_unknown_on_the_page(tmp_path):
    body = publish.page_body(page_tree(tmp_path, b"\xff not json"))
    assert body.endswith("## Operator touch 2026-12-18\n\nUNKNOWN: 2026-12-18.json does not parse.\n")


def test_no_touch_file_adds_nothing_to_the_page(tmp_path):
    assert publish.page_body(page_tree(tmp_path, None)) == "# table\n"


def test_an_unread_summary_reads_unknown_on_the_page(tmp_path):
    p = setup(tmp_path)
    _, doc = run(p, FakeCoord(fail={touch.SUMMARY_TOOL}))
    body = publish.page_body(page_tree(tmp_path, doc))
    assert "**Operator inputs (served summary):** UNKNOWN, unread:" in body
    assert "not run (none in test); the series is unvalidated." in body


def test_the_page_says_unread_rows_could_still_lift_an_unvalidated_series(tmp_path):
    p = setup(tmp_path, rows=caught_rows())
    _, doc = run(p, FakeCoord(windows=windows(["seen", "seen", "seen", "fails", "not_seen", "not_seen", "not_seen"])))
    body = publish.page_body(page_tree(tmp_path, doc))
    assert doc["label"] == "unvalidated" and "## Operator touch 2026-12-18 (unvalidated)" in body
    assert "- **7-error check: the series is unvalidated.** Unread rows could still decide it. 3 of 7 operator-caught" in body
    assert "the series is a floor" not in body and body.endswith("This week the series is unvalidated, so the title stands.\n")


def session_page(tmp_path: Path, blocks: list) -> str:
    base = windows(["not_seen"] * 7)
    _, doc = run(setup(tmp_path, rows=session_rows()), FakeCoord(windows=with_sessions(base, blocks)))
    return publish.page_body(page_tree(tmp_path, doc))


def test_the_page_counts_recorded_sessions_and_says_the_rest_is_undecided(tmp_path):
    body = session_page(tmp_path, [entry(1, "recorded"), entry(2, "none_recorded"), entry(3, "none_recorded")]
                        + [entry(i, "session_unknown", "no_session_row_in_this_tenant_or_pruned") for i in range(4, 8)])
    assert "not the input that caught the error. Session check, beside it and never counted in it: for 1 of 7 errors " \
           "coord recorded a human input naming the error's own session between the error and the note that recorded " \
           "it (plus five minutes). That does not show the input was the correction. For the other 6 it could not tell, which is not a \"no\": no input was " \
           "recorded, which does not prove there was none (2); coord has no record of the session (never registered, " \
           "or removed since) (4).\n" in body


def test_the_page_with_no_recorded_session_prints_only_that_it_could_not_tell(tmp_path):
    body = session_page(tmp_path, [entry(i, "none_recorded") for i in range(1, 8)])
    assert "Session check: it could not tell for any of the 7 errors, which is not a \"no\": no input was recorded, " \
           "which does not prove there was none (7).\n" in body
    assert "coord recorded a human input naming" not in body


def test_the_page_with_every_session_recorded_names_no_other(tmp_path):
    body = session_page(tmp_path, [entry(i, "recorded") for i in range(1, 8)])
    assert "for 7 of 7 errors coord recorded a human input" in body and "For the other" not in body


def test_a_touch_file_from_before_the_session_check_is_unknown_on_the_page(tmp_path):
    _, doc = run(setup(tmp_path, rows=session_rows()), FakeCoord())
    del doc["validation"]["session_states"]
    for row in doc["validation"]["rows"]:
        del row["session"]
    body = publish.page_body(page_tree(tmp_path, doc))
    assert "Session check: UNKNOWN. This week was read before the check existed.\n" in body


@pytest.mark.parametrize("block, cause", [
    (entry(1, "unknown_only"), "an input was recorded but not proven to be a person's"),
    (entry(1, "none_recorded"), "no input was recorded, which does not prove there was none"),
    (entry(1, "unverifiable", "window_predates_session_retention"),
     "the error is older than the period coord keeps all session records for"),
    (entry(1, "unverifiable", "store_empty"), "coord's input store was empty"),
    (entry(1, "unverifiable", "device_emitter_mixed"),
     "not proven that every computer the session ran on could record input"),
    (entry(1, "unverifiable", "device_not_emitting"),
     "not proven that every computer the session ran on could record input"),
    (entry(1, "unverifiable", "device_emitter_unknown"),
     "not proven that every computer the session ran on could record input"),
    (entry(1, "unverifiable", "something_new"), "coord could not verify it"),
    (entry(1, "session_unknown", "no_session_row_in_this_tenant_or_pruned"),
     "coord has no record of the session (never registered, or removed since)"),
    (None, "the check itself failed to read an answer"),
])
def test_the_page_names_each_cause(tmp_path, block, cause):
    body = session_page(tmp_path, [block] + [entry(i, "recorded") for i in range(2, 8)])
    assert f'For the other 1 it could not tell, which is not a "no": {cause} (1).\n' in body


def test_the_page_names_a_session_that_was_not_sent(tmp_path):
    _, doc = run(setup(tmp_path, rows=caught_rows()), FakeCoord())
    body = publish.page_body(page_tree(tmp_path, doc))
    assert 'for any of the 7 errors, which is not a "no": the session could not be asked about (7).\n' in body


def test_an_empty_list_of_errors_prints_no_session_text(tmp_path):
    _, doc = run(setup(tmp_path, rows=[]), FakeCoord())
    assert doc["validation"]["session_states"]["recorded"] == 0
    assert "Session check" not in publish.page_body(page_tree(tmp_path, doc))


@pytest.mark.parametrize("change, text", [
    ({"session_states": 7}, "Session check: UNKNOWN. The week's file does not parse here."),
    ({"rows": "x"}, "Session check: UNKNOWN. The week's file does not parse here."),
    ({"rows": ["x", {"session": "x"}, {"session": {"state": ["recorded"]}}]},
     'for any of the 3 errors, which is not a "no": the check itself failed to read an answer (3).'),
])
def test_a_malformed_session_part_is_unknown_and_keeps_the_page(tmp_path, change, text):
    _, doc = run(setup(tmp_path, rows=session_rows()), FakeCoord())
    doc["validation"].update(change)
    assert text in publish.page_body(page_tree(tmp_path, doc))
