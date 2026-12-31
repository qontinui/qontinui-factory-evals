"""labels/owed.py: the stranded-owed check against a fake coord (no network).

Every row and every coord answer here is made up."""

from __future__ import annotations

import gzip
import json
import threading
import time
from pathlib import Path

import pytest

from labels import owed

AS_OF = "2026-12-16T00:00:00Z"
TENANT = "7e7a0000-0000-4000-8000-000000000001"
OLD = "2026-12-10T00:00:00Z"  # 6 days before AS_OF: old enough
NEW = "2026-12-14T00:00:01Z"  # under 72 h before AS_OF


def uid(n: int, kind: str = "1") -> str:
    return f"{n:08x}-{kind * 4}-4{kind * 3}-8{kind * 3}-{n:012x}"


GATE_OPEN = "a0000001-0000-4000-8000-000000000001"
GATE_MUTED = "a0000002-0000-4000-8000-000000000002"
GATE_DONE = "a0000003-0000-4000-8000-000000000003"
GATE_WITHDRAWN = "a0000004-0000-4000-8000-000000000004"
GATE_PENDING = "a0000005-0000-4000-8000-000000000005"
GATE_FAILS = "a0000006-0000-4000-8000-000000000006"
GATE_TIMER = "a0000007-0000-4000-8000-000000000007"
GATE_NOT_HELD = "a0000009-0000-4000-8000-000000000009"  # coord answers isError: it holds no such gate
PREFIXED = "b1234567-0000-4000-8000-000000000008"

GATES = {
    GATE_OPEN: {"verdict": "open", "muted": False, "predicate_kind": "pr_merged",
                "continuation": {"will_dispatch": False}},
    GATE_MUTED: {"verdict": "open", "muted": True, "predicate_kind": "pr_merged", "continuation": {}},
    GATE_DONE: {"verdict": "cleared", "predicate_kind": "time_elapsed",
                "continuation": {"consumed_outcome": "work_completed", "consumed_at": "x"}},
    GATE_WITHDRAWN: {"verdict": "withdrawn", "predicate_kind": "pr_merged", "continuation": {}},
    GATE_PENDING: {"verdict": "cleared", "predicate_kind": "time_elapsed",
                   "continuation": {"will_dispatch": True, "consumed_at": None}},
    GATE_TIMER: {"verdict": "open", "muted": False, "predicate_kind": "time_elapsed",
                 "continuation": {"will_dispatch": False, "action": "notify_only"}},
    PREFIXED: {"verdict": "open", "muted": False, "predicate_kind": "unit_status", "continuation": {}},
}
CARDS = {
    ("qontinui/qontinui-coord", 1): {"pr_state": "merged", "land_stamp": "terminal"},
    ("qontinui/repo-x", 5): {"pr_state": "closed", "land_stamp": "none", "github_observed_state": "closed",
                             "landed_by_patch_id": None},
    ("qontinui/repo-y", 7): {"pr_state": "open", "land_stamp": "none", "front_of_queue": None, "land_seam": {},
                             "block_disposition": "clears_on_its_own", "watching_continuations": []},
    ("qontinui/repo-y", 8): {"pr_state": "open", "land_stamp": "none", "front_of_queue": None, "land_seam": {},
                             "block_disposition": "author_acts", "watching_continuations": []},
    ("qontinui/repo-y", 9): {"pr_state": "open", "land_stamp": "none", "block_disposition": "author_acts",
                             "watching_continuations": None},
    ("qontinui/repo-z", 3): {"pr_state": "closed", "land_stamp": "none", "landed_by_patch_id": {"verdict": "landed"}},
}


class FakeCoord:
    """coord's POST /mcp as snapshot.Coord.request returns it: (status, parsed JSON), status None for no answer.

    GATE_FAILS gets no answer; a gate or PR it does not hold is answered with isError."""

    def __init__(self, dead: bool = False, slow_first: str | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.dead = dead
        self.slow_first = slow_first
        self.lock = threading.Lock()

    def request(self, method, path, params=None, body=None, door=None):
        assert (method, path) == ("POST", "/mcp") and door == f"mcp:{body['params']['name']}"
        name, arguments = body["params"]["name"], body["params"]["arguments"]
        with self.lock:
            self.calls.append((name, dict(arguments)))
            first = sum(1 for c in self.calls if c[1] == arguments) == 1
        if self.slow_first is not None and arguments.get("gate_id") == self.slow_first:
            if first:
                time.sleep(0.3)  # every other worker arrives while this read is in flight
                return None, "transport: ConnectionResetError"
            return 200, {"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": dict(GATES[GATE_OPEN])}}
        if self.dead or arguments.get("gate_id") == GATE_FAILS:
            return None, "transport: ConnectionRefusedError"
        if name == "coord_gate_inspect":
            doc = GATES.get(arguments["gate_id"])
        elif name == "coord_pr_status":
            doc = CARDS.get((arguments["repo"], arguments["number"]))
        else:
            raise AssertionError(f"a door this check never uses: {name}")
        if doc is None:
            return 200, {"jsonrpc": "2.0", "id": 1, "result": {
                "isError": True, "content": [{"type": "text", "text": f"{name}: not found"}]}}
        return 200, {"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": dict(doc, **arguments)}}

    def get(self, path):
        assert path == "/health"
        return 200, {"build_sha": "feedface", "status": "ok"}


class FakeCred:
    def __init__(self, tenant: str | None = TENANT, broken: bool = False):
        self.tenant_id = tenant
        self.broken = broken

    def token(self):
        if self.broken:
            raise RuntimeError("the device JWT expires within 60 s and no fresher one is available")
        return "token"


@pytest.fixture(autouse=True)
def owner_tenant(monkeypatch):
    monkeypatch.setenv("QONTINUI_TENANT_ID", TENANT)


def row(n: int, items: list, *, verb: str = "leave", at: str = OLD, prs=None, **evidence) -> dict:
    return {"id": uid(n, "2"), "intervention_id": uid(n), "claude_code_session_id": uid(n, "3"), "observed_at": at,
            "stop_class": "A", "verb": verb, "evidence": {"owed_items": items, "prs": prs, **evidence}}


def item(text: str, state: str = "owed", **extra) -> dict:
    return {"item": text, "state": state, **extra}


def snapshot(tmp_path: Path, rows: list[dict]) -> Path:
    snap = tmp_path / "snap" / "2026-12-15"
    snap.mkdir(parents=True)
    data = "".join(json.dumps(r) + "\n" for r in rows).encode()
    (snap / "interventions.jsonl.gz").write_bytes(gzip.compress(data, mtime=0))
    (snap / "manifest.json").write_text('{"date":"2026-12-15"}\n')
    return snap


def check(tmp_path: Path, rows: list[dict], *extra: str, coord=None, workers: str = "3") -> tuple[int, dict, dict]:
    snap = snapshot(tmp_path, rows)
    out = tmp_path / "owed" / "2026-12-15.jsonl"
    code = owed.main([str(snap), "--out", str(out), "--as-of", AS_OF, "--coord", "https://coord.example",
                      "--workers", workers, "--script-commit", "c" * 40, *extra], coord=coord or FakeCoord(),
                     cred=FakeCred())
    lines = out.read_text(encoding="ascii").splitlines()
    by_id = {json.loads(ln)["intervention_id"]: json.loads(ln) for ln in lines}
    assert [json.loads(ln)["intervention_id"] for ln in lines] == sorted(by_id)
    meta = json.loads(Path(str(out) + ".meta.json").read_text())
    return code, by_id, meta


def verdicts(r: dict) -> list[str]:
    return [i["verdict"] for i in r["items"]]


def test_landed_watched_not_watched_and_unknown(tmp_path):
    rows = [
        row(1, [item("qontinui/qontinui-coord#1 land")]),
        row(2, [item(f"wait on gate {GATE_OPEN}", state="unproven: gate read back")], verb="nudge"),
        row(3, [item("follow-up repo-x#5")]),
        row(4, [item("re-run the acceptance check")]),
        row(5, [item(f"gate {GATE_DONE} work"), item(f"gate {GATE_WITHDRAWN} land"),
                item(f"gate {GATE_PENDING} continuation"), item(f"gate {GATE_MUTED} muted"),
                item(f"gate {GATE_TIMER} reminder")]),
        row(6, [item("repo-y#7 in train"), item("repo-y#8 waiting on its author"), item("repo-y#9 unread watchers"),
                item("repo-z#3 closed with patch-id evidence")]),
    ]
    code, by_id, meta = check(tmp_path, rows)
    assert code == 0
    assert verdicts(by_id[uid(1)]) == ["landed"] and by_id[uid(1)]["row_verdict"] == "clear"
    assert verdicts(by_id[uid(2)]) == ["watched"] and by_id[uid(2)]["scope_label"] == "owed work, unproven"
    assert verdicts(by_id[uid(3)]) == ["not_watched"] and by_id[uid(3)]["row_verdict"] == "stranded"
    assert verdicts(by_id[uid(4)]) == ["UNKNOWN"] and by_id[uid(4)]["row_verdict"] == "unknown"
    assert verdicts(by_id[uid(5)]) == ["landed", "not_watched", "watched", "not_watched", "not_watched"]
    assert verdicts(by_id[uid(6)]) == ["watched", "not_watched", "UNKNOWN", "UNKNOWN"]
    assert by_id[uid(6)]["counts"] == {"landed": 0, "watched": 1, "not_watched": 1, "unknown": 2}
    assert by_id[uid(1)]["scope_label"] == "owed work, left" and all(r["in_scope"] for r in by_id.values())
    assert meta["row_verdicts"] == {"stranded": 3, "unknown": 1, "clear": 2}
    assert meta["coord_build"] == {"build_sha": "feedface"} and meta["script_commit"] == "c" * 40
    assert meta["snapshot_manifest_sha256"] and meta["reads"]["door_failures"] == {}
    assert meta["tenant_id"] == TENANT


def test_a_failed_read_never_becomes_not_watched(tmp_path):
    rows = [row(1, [item(f"repo-x#5 and gate {GATE_FAILS}")]),  # not_watched + a read that failed
            row(2, [item(f"qontinui/qontinui-coord#1 and gate {GATE_FAILS}")])]  # landed wins over a failure
    code, by_id, meta = check(tmp_path, rows)
    assert verdicts(by_id[uid(1)]) == ["UNKNOWN"] and by_id[uid(1)]["row_verdict"] == "unknown"
    assert verdicts(by_id[uid(2)]) == ["landed"]
    failed = [r for r in by_id[uid(1)]["items"][0]["reads"] if not r["answered"]]
    assert failed and failed[0]["verdict"] == "UNKNOWN" and "read failed" in failed[0]["why"]
    assert meta["reads"]["door_failures"] == {"coord_gate_inspect": 1}  # one read per reference, cached
    assert code == 0


def test_every_door_dead_is_exit_3_with_every_item_unknown(tmp_path):
    code, by_id, meta = check(tmp_path, [row(1, [item("repo-x#5")]), row(2, [item(f"gate {GATE_OPEN}")])],
                              coord=FakeCoord(dead=True))
    assert code == 3
    assert {r["row_verdict"] for r in by_id.values()} == {"unknown"}
    assert meta["reads"]["answered"] == 0


def test_an_8_hex_prefix_resolves_against_the_rows_evidence_uuids(tmp_path):
    rows = [row(1, [item("gate b1234567 watches it")], open_gate_ids=[PREFIXED]),
            # two evidence uuids share the prefix: no reference, so UNKNOWN
            row(2, [item("gate b1234567 watches it")], open_gate_ids=[PREFIXED, "b1234567-9999-4000-8000-000000000009"]),
            # a prefix no evidence uuid carries: no reference
            row(3, [item("gate cafebabe watches it")], open_gate_ids=[PREFIXED])]
    _, by_id, _ = check(tmp_path, rows)
    assert by_id[uid(1)]["items"][0]["refs"] == [{"kind": "gate", "gate_id": PREFIXED}]
    assert verdicts(by_id[uid(1)]) == ["watched"]
    assert by_id[uid(2)]["items"][0]["refs"] == [] and verdicts(by_id[uid(2)]) == ["UNKNOWN"]
    assert by_id[uid(3)]["items"][0]["refs"] == []


def test_a_bare_pr_number_needs_exactly_one_plausible_repo(tmp_path):
    rows = [row(1, [item("follow-up #7")], prs=["qontinui/repo-y#2"]),
            row(2, [item("follow-up #7")], prs=["qontinui/repo-y#2", "qontinui/repo-x#3"]),
            row(3, [item("follow-up PR #7")], prs=None)]
    _, by_id, _ = check(tmp_path, rows)
    assert by_id[uid(1)]["items"][0]["refs"] == [{"kind": "pr", "repo": "qontinui/repo-y", "number": 7}]
    assert verdicts(by_id[uid(1)]) == ["watched"]
    assert by_id[uid(2)]["items"][0]["refs"] == [] and by_id[uid(2)]["items"][0]["unresolved"]
    assert verdicts(by_id[uid(2)]) == ["UNKNOWN"] and verdicts(by_id[uid(3)]) == ["UNKNOWN"]


def test_a_fleet_shorthand_reads_as_the_repo_it_abbreviates(tmp_path):
    rows = [row(1, [item("coord#1 land")]),                              # shorthand: the full repo's card is read
            row(2, [item("CCFG#7, qontinui-coord#1 and coord#1")]),      # any case; one reference for both spellings
            row(3, [item("other/runner#4")]),                            # an owner is given: read as written
            row(4, [item("nosuch#1")]),                                  # no shorthand: read as written
            row(5, [item("follow-up #1")], prs=["coord#2", "qontinui/qontinui-coord#3"])]  # one plausible repo
    _, by_id, _ = check(tmp_path, rows)

    def repos(n):
        return [(r["repo"], r["number"]) for r in by_id[uid(n)]["items"][0]["refs"]]
    assert repos(1) == [("qontinui/qontinui-coord", 1)] and verdicts(by_id[uid(1)]) == ["landed"]
    assert repos(2) == [("qontinui/qontinui-claude-config", 7), ("qontinui/qontinui-coord", 1)]
    assert repos(3) == [("other/runner", 4)]
    assert repos(4) == [("qontinui/nosuch", 1)] and verdicts(by_id[uid(4)]) == ["UNKNOWN"]
    assert repos(5) == [("qontinui/qontinui-coord", 1)] and verdicts(by_id[uid(5)]) == ["landed"]


@pytest.mark.parametrize("text, prs, refs", [
    # the 2026-12-29 row this rule comes from: the evidence names the repo `evals` means there
    ("re-run evals#3", ["qontinui/qontinui-insurance-evals#3", "qontinui/qontinui-runner#2286"],
     [("qontinui/qontinui-insurance-evals", 3)]),
    # the evidence outranks the table, whose reading is another repo's unrelated PR 61
    ("runner#61", ["qontinui/qontinui-automation-runner#61"], [("qontinui/qontinui-automation-runner", 61)]),
    # so does the item's own text
    ("runner#61 (qontinui-automation-runner#61)", None, [("qontinui/qontinui-automation-runner", 61)]),
    # another repo the shorthand fits, with another number: two readings, so none
    ("runner#61", ["qontinui/qontinui-automation-runner#7"], None),
    # both repos carry the number: none
    ("runner#61", ["qontinui/qontinui-automation-runner#61", "qontinui/qontinui-runner#61"], None),
    # the table's own repo is named with another number: one reading
    ("runner#61", ["qontinui/qontinui-runner#7"], [("qontinui/qontinui-runner", 61)]),
    # another repo the shorthand fits, named with no number, in either spelling: two readings, so none
    ("fix in qontinui-automation-runner: land runner#61", None, None),
    ("land runner#61, gh pr view -R qontinui/qontinui-automation-runner", None, None),
    # the table's own repo, named with no number: one reading
    ("in qontinui-runner: land runner#61", None, [("qontinui/qontinui-runner", 61)]),
    # one shorthand is no full name that settles another
    ("insurance-evals#3, i.e. evals#3", ["qontinui/qontinui-insurance-evals#3"],
     [("qontinui/qontinui-insurance-evals", 3)]),
    # except a longer shorthand, which can mean one repo only
    ("automation-runner#61 (runner#61)", None, [("qontinui/qontinui-automation-runner", 61)]),
    ("factory-evals#3", None, [("qontinui/qontinui-factory-evals", 3)]),
    # a shorthand in the evidence that several repos fit leaves a bare number unresolved
    ("follow-up #61", ["qontinui/qontinui-automation-runner#7", "runner#61"], None),
    # no table entry, and the repo it fits carries another number: as written
    ("evals#5", ["qontinui/qontinui-insurance-evals#3"], [("qontinui/evals", 5)]),
    # no table entry and nothing named: as written, which coord refuses
    ("evals#3", None, [("qontinui/evals", 3)]),
])
def test_what_the_row_names_in_full_settles_a_shorthand_before_the_table(text, prs, refs):
    got, unresolved = owed.refs_of(item(text), row(1, [], prs=prs))
    assert sorted((r["repo"], r["number"]) for r in got) == (refs or [])
    assert len(unresolved) == (refs is None)


def test_the_rows_own_ids_are_not_gate_references():
    r = row(1, [])
    refs, unresolved = owed.refs_of(item(f"session {uid(1, '3')} chain {uid(1)}"), r)
    assert refs == [] and unresolved == []


def test_the_scope_rule_and_its_72_hour_age(tmp_path):
    rows = [row(1, [item("repo-x#5")]),                                   # left, old: in
            row(2, [item("repo-x#5")], at=NEW),                           # left, too new: out
            row(3, [item("repo-x#5")], verb="nudge"),                     # owed but not left: out
            row(4, [item("repo-x#5", state="unproven")], verb="nudge"),   # unproven: in
            row(5, [item("repo-x#5", state="landed")]),                   # nothing owed: out
            row(6, ["a string item, not an object"])]                     # no item object: out
    _, by_id, meta = check(tmp_path, rows)
    assert sorted(by_id) == [uid(1), uid(4)]
    assert meta["selection"] == "scope rule" and meta["in_scope"] == 2


def test_listed_rows_are_rechecked_whatever_the_scope(tmp_path):
    rows = [row(1, [item("repo-x#5")]), row(2, [item("repo-x#5")], at=NEW), row(3, [item("repo-x#5")], verb="nudge")]
    listed = tmp_path / "listed.json"
    listed.write_text(json.dumps({"schema": "horizon-operator-caught/1",
                                  "rows": [{"intervention_id": uid(2)}, {"intervention_id": uid(3)},
                                           {"intervention_id": uid(77)}]}))
    _, by_id, meta = check(tmp_path, rows, "--rows", str(listed))
    assert sorted(by_id) == [uid(2), uid(3)]
    assert by_id[uid(2)]["in_scope"] is False and by_id[uid(3)]["in_scope"] is False
    assert by_id[uid(3)]["scope_label"] is None and verdicts(by_id[uid(3)]) == ["not_watched"]
    assert meta["listed_missing_from_snapshot"] == [uid(77)] and meta["selection"] == "--rows"
    plain = tmp_path / "plain.json"
    plain.write_text(json.dumps([uid(1)]))
    assert owed.read_listed(plain) == [uid(1)]


def test_a_bad_as_of_is_usage(tmp_path):
    snap = snapshot(tmp_path, [])
    assert owed.main([str(snap), "--out", str(tmp_path / "o.jsonl"), "--as-of", "yesterday"], coord=FakeCoord(),
                     cred=FakeCred()) == 2
    assert owed.main([str(snap), "--out", str(tmp_path / "o.jsonl"), "--as-of", AS_OF, "--coord",
                      "http://coord.example"], coord=FakeCoord(), cred=FakeCred()) == 2


def test_the_meta_names_the_row_files_sha256(tmp_path):
    import hashlib
    _, _, meta = check(tmp_path, [row(1, [item("repo-x#5")])])
    out = tmp_path / "owed" / "2026-12-15.jsonl"
    assert meta["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert meta["as_of"] == AS_OF and meta["schema"] == "horizon-owed/1"


@pytest.mark.parametrize("card,expected", [
    ({"pr_state": "open", "land_stamp": "current_head"}, "landed"),
    ({"pr_state": "closed", "github_observed_state": "merged", "land_stamp": "none"}, "landed"),
    ({"pr_state": "open", "land_stamp": "superseded_head"}, "UNKNOWN"),
    ({"pr_state": "open", "land_stamp": "none", "front_of_queue": {"rank": 1}, "watching_continuations": []},
     "watched"),
    ({"pr_state": "draft", "land_stamp": "none", "watching_continuations": [{"gate_id": GATE_OPEN}]}, "watched"),
    ({"pr_state": "open", "land_stamp": "none", "rebase_block_disposition": "coord_retries",
      "watching_continuations": []}, "watched"),
    ({"pr_state": "closed", "land_stamp": "none", "reconstructed_from_events": True}, "UNKNOWN"),
    ({"pr_state": None, "land_stamp": "none"}, "UNKNOWN"),
])
def test_pr_card_readings(card, expected):
    assert owed.read_pr(card)[0] == expected


@pytest.mark.parametrize("gate,expected", [
    ({"verdict": "cleared", "predicate_kind": "pr_merged", "continuation": {}}, "landed"),
    ({"verdict": "cleared", "predicate_kind": "time_elapsed", "continuation": {"consumed_outcome": "spawned"}},
     "watched"),
    ({"verdict": "cleared", "predicate_kind": "time_elapsed",
      "continuation": {"consumed_outcome": "work_abandoned: no"}}, "not_watched"),
    ({"verdict": "expired", "predicate_kind": "pr_merged", "continuation": {}}, "not_watched"),
    ({"verdict": "open", "muted": False, "predicate_kind": "time_elapsed", "continuation": {"will_dispatch": True}},
     "watched"),
    ({"verdict": "open", "muted": False, "archived_at": "2026-12-01T00:00:00Z", "predicate_kind": "pr_merged",
      "continuation": {}}, "UNKNOWN"),
    ({"verdict": "weird", "continuation": {}}, "UNKNOWN"),
])
def test_gate_readings(gate, expected):
    assert owed.read_gate(gate)[0] == expected


# --- one read per reference (review A1) ------------------------------------------------------------------------

def test_concurrent_rows_naming_one_gate_share_one_read(tmp_path):
    gate = "a000000a-0000-4000-8000-00000000000a"
    rows = [row(n, [item(f"wait on gate {gate}")]) for n in range(1, 9)]
    coord = FakeCoord(slow_first=gate)
    code, by_id, meta = check(tmp_path, rows, coord=coord, workers="8")
    assert [c for c in coord.calls if c[1].get("gate_id") == gate] == [("coord_gate_inspect", {"gate_id": gate})]
    readings = {json.dumps(r["items"][0]["reads"], sort_keys=True) for r in by_id.values()}
    assert len(readings) == 1 and {verdicts(r)[0] for r in by_id.values()} == {"UNKNOWN"}
    assert meta["reads"] == {"distinct": 1, "answered": 0, "refused_by_coord": 0,
                             "door_failures": {"coord_gate_inspect": 1}}
    assert code == 3


# --- the credential is pinned to the owner tenant (review A2) ----------------------------------------------------

@pytest.mark.parametrize("env,cred,why", [
    (TENANT, FakeCred("0ther000-0000-4000-8000-000000000002"), "not QONTINUI_TENANT_ID"),
    (None, FakeCred(), "QONTINUI_TENANT_ID is unset"),
    (TENANT, FakeCred(broken=True), "no usable device JWT"),
])
def test_a_credential_for_another_tenant_is_refused_and_nothing_written(tmp_path, monkeypatch, capsys, env, cred,
                                                                         why):
    if env is None:
        monkeypatch.delenv("QONTINUI_TENANT_ID")
    snap = snapshot(tmp_path, [row(1, [item("repo-x#5")])])
    out = tmp_path / "owed" / "o.jsonl"
    coord = FakeCoord()
    code = owed.main([str(snap), "--out", str(out), "--as-of", AS_OF, "--coord", "https://coord.example"],
                     coord=coord, cred=cred)
    assert code == 4 and why in capsys.readouterr().err
    assert not out.exists() and not Path(str(out) + ".meta.json").exists() and coord.calls == []


# --- an isError answer is an answer; uuids are gates only in a gate context (review A5) -------------------------

class BusyCoord(FakeCoord):
    """The first `busy` answers are coord's own retryable refusal, as it words one when its database pool is full."""

    def __init__(self, busy: int):
        super().__init__()
        self.busy = busy

    def request(self, method, path, params=None, body=None, door=None):
        with self.lock:
            self.busy -= 1
            busy = self.busy >= 0
        if busy:
            text = 'owner_unknown: pool: no database connection within 2s; UNKNOWN\n\n' + json.dumps(
                {"error": "owner_unknown", "reason": "x" * 400, "retryable": True}, indent=2)
            return 200, {"jsonrpc": "2.0", "id": 1, "result": {
                "isError": True, "content": [{"type": "text", "text": text}]}}
        return super().request(method, path, params=params, body=body, door=door)


def test_a_retryable_refusal_is_asked_again_and_then_is_a_door_failure(tmp_path, monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(owed.time, "sleep", waits.append)
    rows = [row(1, [item("qontinui/qontinui-coord#1 land")])]
    code, by_id, meta = check(tmp_path / "a", rows, coord=BusyCoord(2))
    assert code == 0 and verdicts(by_id[uid(1)]) == ["landed"] and waits == list(owed.RETRY_DELAYS)
    assert meta["reads"]["answered"] == 1 and meta["reads"]["door_failures"] == {}
    code, by_id, meta = check(tmp_path / "b", rows, coord=BusyCoord(3))
    assert code == 3 and verdicts(by_id[uid(1)]) == ["UNKNOWN"]
    assert meta["reads"]["answered"] == 0 and meta["reads"]["refused_by_coord"] == 0
    assert meta["reads"]["door_failures"] == {"coord_pr_status": 1}


@pytest.mark.parametrize("text", ["coord_pr_status: not found", '{"error": "x", "retryable": false}'])
def test_a_refusal_not_marked_retryable_is_asked_once(monkeypatch, text):
    monkeypatch.setattr(owed.time, "sleep", lambda s: pytest.fail("it waited to ask again"))
    asked = []

    class Refusing:
        def request(self, *args, **kwargs):
            asked.append(args)
            return 200, {"result": {"isError": True, "content": [{"type": "text", "text": text}]}}
    assert owed.call_tool(Refusing(), "coord_pr_status", {})[0] == "refused" and len(asked) == 1


def test_coord_answering_with_an_error_is_answered_not_a_door_failure(tmp_path):
    code, by_id, meta = check(tmp_path, [row(1, [item(f"gate {GATE_NOT_HELD} land")]),
                                         row(2, [item("repo-q#404 land")])])
    assert code == 0  # every read was answered, if only with an error: not "no door answered"
    assert {verdicts(r)[0] for r in by_id.values()} == {"UNKNOWN"}
    read = by_id[uid(1)]["items"][0]["reads"][0]
    assert read["answered"] is True and read["refused"] is True and "not found" in read["why"]
    assert meta["reads"] == {"distinct": 2, "answered": 2, "refused_by_coord": 2, "door_failures": {}}


def test_a_uuid_is_a_gate_reference_only_in_a_gate_context(tmp_path):
    other = "f1d10000-0000-4000-8000-00000000000f"
    rows = [row(1, [item(f"see finding {other} and session {uid(9, '3')}")]),
            row(2, [item("landing", proof={"gate": {"gate_id": GATE_OPEN}, "finding": other})]),
            row(3, [item(f"pr_merged gate: {GATE_OPEN} read back open")]),
            row(4, [item("watch: a0000001")], wait_gates=[{"gate_id": GATE_OPEN, "item": "x"}],
                blocker_findings=["a0000001-9999-4000-8000-000000000099"])]
    _, by_id, _ = check(tmp_path, rows)
    assert by_id[uid(1)]["items"][0]["refs"] == [] and verdicts(by_id[uid(1)]) == ["UNKNOWN"]
    for n in (2, 3, 4):
        assert by_id[uid(n)]["items"][0]["refs"] == [{"kind": "gate", "gate_id": GATE_OPEN}], n
        assert verdicts(by_id[uid(n)]) == ["watched"]
    assert owed.gate_uuids({"open_gate_ids": [GATE_OPEN, GATE_MUTED], "note": f"x {other}"}) == {GATE_OPEN,
                                                                                              GATE_MUTED}
