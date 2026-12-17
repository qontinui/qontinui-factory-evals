"""The `settle` workflow's reads (seal/settle.py; SEAL.md section 4).

Freeze mode replays SYNTHETIC activity records, never the private repository's
real one. The records are shaped like the two gaps measured over the month to
2026-12-08 (SEAL.md section 4): a missing web-flow squash merge of a pull
request, dated by its `merged_at`, and a missing web-flow commit that no
merged pull request carries, dated by its committer date with an interval.
The fake GitHub serves the response shapes checked against docs.github.com and
live answers (the module docstring of seal/settle.py lists them).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import urllib.parse
from pathlib import Path

import pytest

from seal import settle
from seal.errors import SealError
from seal.params import load_seal_params

ROOT = Path(__file__).resolve().parent.parent
P = load_seal_params()
LATTICE = P["run"]["pool_cutoff_anchor"]
WEEK = P["freeze"]["week_seconds"]
W = LATTICE + 2970 * P["run"]["pool_cutoff_interval_seconds"]  # Monday 2026-12-07T00:00:00Z
W_END = W + WEEK
NOW = W_END + 2 * 86400  # inside g0's window (it opens one day after the week ends)
BASE = f"/repos/{settle.OWNER}/{settle.REPO}"


def sha(name: str) -> str:
    return hashlib.sha1(name.encode()).hexdigest()


def iso(t: int) -> str:
    return dt.datetime.fromtimestamp(t, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeGitHub:
    """A synthetic qontinui-claude-config: commits, an activity record, pull requests, a head."""

    def __init__(self, page_size: int = 2):
        self.commits: dict[str, dict] = {}
        self.entries: list[dict] = []
        self.pulls: dict[str, list[dict]] = {}
        self.full_pulls: dict[int, dict] = {}
        self.head: str | None = None
        self.page_size = page_size
        self.expiry = "2027-12-01 00:00:00 UTC"
        self.urls: list[str] = []
        self._next_id = 1000

    def commit(self, name: str, parents: list[str], date: int, *, web_flow: bool = True,
               verified: bool = True, reason: str | None = None) -> str:
        s = sha(name)
        committer = "GitHub <noreply@github.com>" if web_flow else "A Person <a@example.com>"
        self.commits[s] = {
            "sha": s,
            "parents": [{"sha": sha(p)} for p in parents],
            "commit": {
                "committer": {"name": committer.split(" <")[0], "email": committer.split("<")[1][:-1],
                              "date": iso(date)},
                "verification": {
                    "verified": verified,
                    "reason": reason or ("valid" if verified else "unsigned"),
                    "signature": "-----BEGIN PGP SIGNATURE-----\n..." if verified else None,
                    "payload": (f"tree {'0' * 40}\nparent {sha(parents[0]) if parents else ''}\n"
                                f"author Someone <s@example.com> {date} +0000\n"
                                f"committer {committer} {date} +0000\n\nmessage") if verified else None,
                    "verified_at": iso(date + 5) if verified else None,
                },
            },
            "committer": {"login": "web-flow" if web_flow else "a-person", "type": "User"},
            "_date": date,
        }
        return s

    def entry(self, before: str, after: str, t: int, kind: str = "push", ref: str = settle.REF) -> None:
        self._next_id += 1
        self.entries.append({
            "id": self._next_id, "node_id": "x", "before": sha(before) if before else "0" * 40,
            "after": sha(after), "ref": ref, "timestamp": iso(t), "activity_type": kind,
            "actor": {"login": "qontinui-merge-orchestrator[bot]"},
        })

    def pr(self, number: int, commit: str, merged_at: int | None, *, merge_commit: str | None = None,
           base: str = "main", serve_merge_commit_sha: bool = True) -> None:
        record = {"number": number, "state": "closed", "merged_at": iso(merged_at) if merged_at else None,
                  "base": {"ref": base, "repo": {"full_name": "qontinui/qontinui-claude-config"}}}
        full = dict(record, merge_commit_sha=sha(merge_commit or commit))
        if serve_merge_commit_sha:
            record["merge_commit_sha"] = full["merge_commit_sha"]
        self.pulls.setdefault(sha(commit), []).append(record)
        self.full_pulls[number] = full

    def ancestors(self, s: str) -> set[str]:
        seen, stack = set(), [s]
        while stack:
            c = stack.pop()
            if c in seen or c not in self.commits:
                continue
            seen.add(c)
            stack.extend(p["sha"] for p in self.commits[c]["parents"])
        return seen

    def __call__(self, url: str, headers: dict[str, str]):
        assert headers["Authorization"] == "Bearer test-token"
        self.urls.append(url)
        parsed = urllib.parse.urlparse(url)
        assert f"{parsed.scheme}://{parsed.netloc}" == settle.API
        q = dict(urllib.parse.parse_qsl(parsed.query))
        out_headers = {settle.EXPIRY_HEADER: self.expiry}
        path = parsed.path
        if path == f"{BASE}/activity":
            assert q["ref"] == "refs/heads/main" and q["direction"] == "desc"
            ordered = sorted(self.entries, key=lambda e: (e["timestamp"], e["id"]), reverse=True)
            start = int(q.get("after", 0))
            page = ordered[start:start + self.page_size]
            if start + self.page_size < len(ordered):
                nq = dict(q, after=str(start + self.page_size))
                out_headers["link"] = (f'<{settle.API}{path}?{urllib.parse.urlencode(nq)}>; rel="next", '
                                       f'<{settle.API}{path}?ref=x>; rel="first"')
            return 200, out_headers, json.dumps(page).encode()
        if path.startswith(f"{BASE}/compare/"):
            base, head = path.rsplit("/", 1)[1].split("...")
            ahead = self.ancestors(head) - self.ancestors(base)
            behind = self.ancestors(base) - self.ancestors(head)
            status = "identical" if base == head else ("ahead" if not behind else "diverged")
            commits = sorted((self.commits[c] for c in ahead), key=lambda c: c["_date"])
            per_page, page_no = int(q.get("per_page", 30)), int(q.get("page", 1))
            chunk = commits[(page_no - 1) * per_page: page_no * per_page]
            body = {"status": status, "ahead_by": len(ahead), "behind_by": len(behind),
                    "total_commits": len(ahead),
                    "commits": [{k: v for k, v in c.items() if k != "_date"} for c in chunk]}
            return 200, out_headers, json.dumps(body).encode()
        if path.startswith(f"{BASE}/commits/") and path.endswith("/pulls"):
            return 200, out_headers, json.dumps(self.pulls.get(path.split("/")[-2], [])).encode()
        if path.startswith(f"{BASE}/pulls/"):
            return 200, out_headers, json.dumps(self.full_pulls[int(path.split("/")[-1])]).encode()
        if path == f"{BASE}/git/ref/heads/main":
            return 200, out_headers, json.dumps({"ref": "refs/heads/main", "object": {"sha": self.head}}).encode()
        return 404, out_headers, b'{"message":"Not Found"}'


def both_gaps() -> FakeGitHub:
    """A week whose record misses both measured kinds of change.

    c2: a pull request's web-flow squash merge (#7) with no entry, dated by merged_at.
    c4: a web-flow commit no merged pull request carries, with no entry, dated by committer date.
    """
    g = FakeGitHub()
    g.commit("old", [], W - 9000)
    g.commit("c0", ["old"], W - 3600)
    g.commit("c1", ["c0"], W + 1000)
    g.commit("c2", ["c1"], W + 1999)
    g.commit("c3", ["c2"], W + 3000)
    g.commit("c4", ["c3"], W + 4000)
    g.commit("c5", ["c4"], W + 5000)
    g.commit("c6", ["c5"], W_END + 100)
    g.entry("", "old", W - 9000, kind="branch_creation")
    g.entry("old", "c0", W - 3600)
    g.entry("c0", "c1", W + 1000)
    g.pr(7, "c2", W + 2000)
    g.entry("c2", "c3", W + 3000, kind="pr_merge")
    g.entry("c4", "c5", W + 5000)
    g.entry("c5", "c6", W_END + 100)
    g.entry("c5", "c6", W + 4000, ref="refs/heads/other")  # another ref: ignored
    g.head = sha("c6")
    return g


def run_freeze(g: FakeGitHub, role: str = "g0", week_start: int = W, now: int = NOW) -> dict:
    return settle.freeze(role, week_start, P, settle.GitHub("test-token", g), now=lambda: now)


def break_of(g: FakeGitHub, **kw) -> tuple[str, dict]:
    with pytest.raises(settle.FreezeBreak) as info:
        run_freeze(g, **kw)
    return str(info.value), info.value.log


# --- freeze mode: both measured gaps --------------------------------------------------


def test_freeze_bridges_a_squash_merge_by_merged_at_and_a_web_flow_commit_by_committer_date():
    log = run_freeze(both_gaps())
    assert log["ok"] and log["break"] is None and log["ends_in"] == "closing_entry"
    kinds = [(i["type"], i.get("after") or i.get("commit")) for i in log["items"]]
    assert kinds == [("entry", sha("c0")), ("entry", sha("c1")), ("bridged", sha("c2")),
                     ("entry", sha("c3")), ("bridged", sha("c4")), ("entry", sha("c5")),
                     ("entry", sha("c6"))]
    c2, c4 = log["items"][2], log["items"][4]
    assert c2["dated_by"] == "merged_at" and c2["pull_request"] == 7
    assert c2["time_unix"] == W + 2000 and "interval" not in c2
    assert c4["dated_by"] == "committer_date" and c4["time_unix"] == W + 4000
    assert c4["interval"] == [W + 3000, W + 5000]
    assert log["items"][0]["time_unix"] == W - 3600  # the newest entry at or before the week's start
    assert log["items"][-1]["time_unix"] > W_END      # the closing entry
    assert log["activity_pages"] == 4 and log["activity_entries_read"] == 7
    assert log["credential_expiry"] == [{"raw": "2027-12-01 00:00:00 UTC",
                                         "unix": int(dt.datetime(2027, 12, 1, tzinfo=dt.UTC).timestamp())}]
    assert log["in_window"] is True


def test_arm_at_gives_the_newest_item_at_or_before_the_instant_and_flags_intervals():
    log = run_freeze(both_gaps())
    assert settle.arm_at(log, W + 500)["commit"] == sha("c0")
    at = settle.arm_at(log, W + 2500)
    assert at["commit"] == sha("c2") and at["item"]["dated_by"] == "merged_at" and not at["reviewed"]
    at = settle.arm_at(log, W + 3500)  # c3, but inside c4's interval: main may already hold c4
    assert at["commit"] == sha("c3") and at["reviewed"] and at["reviewed_interval"] == [W + 3000, W + 5000]
    at = settle.arm_at(log, W + 4500)
    assert at["commit"] == sha("c4") and at["reviewed"]
    at = settle.arm_at(log, W + 6000)
    assert at["commit"] == sha("c5") and not at["reviewed"]
    with pytest.raises(SealError):
        settle.arm_at(dict(log, ok=False), W + 6000)


def test_a_merge_commit_reached_through_the_pull_request_record_when_the_list_omits_it():
    g = both_gaps()
    g.pulls.clear()
    g.pr(7, "c2", W + 2000, serve_merge_commit_sha=False)
    log = run_freeze(g)
    assert log["items"][2]["dated_by"] == "merged_at"
    assert any(u.endswith(f"{BASE}/pulls/7") for u in g.urls)


def test_a_pull_request_that_only_contains_the_commit_does_not_date_it():
    g = both_gaps()
    g.pulls.clear()
    g.pr(7, "c2", W + 2000, merge_commit="c3")  # c2 is in the PR, but not its merge commit
    g.pr(8, "c2", None)                          # an unmerged PR naming it
    log = run_freeze(g)
    assert log["items"][2]["dated_by"] == "committer_date"
    assert log["items"][2]["interval"] == [W + 1000, W + 3000]


def test_freeze_without_a_closing_entry_bridges_to_the_live_head_at_the_read_time():
    g = both_gaps()
    g.entries = [e for e in g.entries if e["after"] != sha("c6")]
    g.commit("c7", ["c6"], W_END + 200)
    g.head = sha("c7")
    log = run_freeze(g)
    assert log["ends_in"] == "head_bridge"
    assert log["head"] == {"sha": sha("c7"), "read_at": iso(NOW), "read_at_unix": NOW}
    tail = log["items"][-2:]
    assert [i["commit"] for i in tail] == [sha("c6"), sha("c7")]
    assert all(i["head_bridge"] and i["interval"] == [W + 5000, NOW] for i in tail)


def test_freeze_without_a_closing_entry_and_the_head_already_logged():
    g = both_gaps()
    g.entries = [e for e in g.entries if e["after"] != sha("c6")]
    g.head = sha("c5")
    log = run_freeze(g)
    assert log["ends_in"] == "head_bridge" and log["items"][-1]["after"] == sha("c5")


# --- freeze mode: the breaks that must fail --------------------------------------------


def test_break_a_gap_not_bridged_by_first_parents_alone():
    g = both_gaps()
    # c2 becomes a merge whose FIRST parent is a side branch off c0, c1 only its second.
    g.commit("side", ["c0"], W + 1500)
    g.commit("c2", ["side", "c1"], W + 1999)
    reason, log = break_of(g)
    assert "first parents alone" in reason and log["ok"] is False and log["break"] == reason


def test_break_an_unverified_bridged_commit():
    g = both_gaps()
    g.commit("c4", ["c3"], W + 4000, verified=False)
    reason, _ = break_of(g)
    assert "not verified" in reason


def test_break_a_verified_commit_not_made_by_web_flow():
    g = both_gaps()
    g.commit("c4", ["c3"], W + 4000, web_flow=False)
    reason, _ = break_of(g)
    assert "web-flow" in reason


def test_break_a_bridged_date_out_of_order():
    g = both_gaps()
    g.commit("c4", ["c3"], W + 2500)  # committer date before the entry it follows
    reason, _ = break_of(g)
    assert "out of order" in reason


def test_break_a_merged_at_after_the_next_entry():
    g = both_gaps()
    g.pulls.clear()
    g.pr(7, "c2", W + 3500)
    reason, _ = break_of(g)
    assert "out of order" in reason


def test_break_a_gap_with_no_closing_entry_whose_head_bridge_does_not_verify():
    g = both_gaps()
    g.entries = [e for e in g.entries if e["after"] != sha("c6")]
    g.commit("c6", ["c5"], W_END + 100, web_flow=False, verified=False)  # a push the record missed
    reason, log = break_of(g)
    assert "not verified" in reason and log["head"]["sha"] == sha("c6")


def test_break_a_diverged_gap():
    g = both_gaps()
    g.commit("x3", ["c0"], W + 2800)
    g.entries = [dict(e, before=sha("x3")) if e["after"] == sha("c3") else e for e in g.entries]
    reason, _ = break_of(g)
    assert "first parents alone" in reason or "not ahead" in reason


def test_break_a_first_entry_after_the_week_start():
    g = both_gaps()
    g.entries = [e for e in g.entries if settle.unix(e["timestamp"]) > W]
    reason, _ = break_of(g)
    assert "after the week's start" in reason


def test_break_dispatched_before_the_week_ended():
    reason, _ = break_of(both_gaps(), now=W_END - 1)
    assert "before the week ended" in reason


def test_break_a_week_start_off_the_lattice():
    reason, _ = break_of(both_gaps(), week_start=W + 1)
    assert "lattice" in reason


def test_break_a_github_error():
    g = both_gaps()
    real = g.__call__

    def failing(url, headers):
        if "/compare/" in url:
            return 500, {}, b"{}"
        return real(url, headers)

    with pytest.raises(settle.FreezeBreak, match="answered 500"):
        settle.freeze("g0", W, P, settle.GitHub("test-token", failing), now=lambda: NOW)


def test_requests_outside_the_fixed_api_host_are_refused():
    gh = settle.GitHub("test-token", both_gaps())
    with pytest.raises(settle.FreezeBreak, match="outside"):
        gh.get("https://example.com/repos/qontinui/qontinui-claude-config/activity")


# --- the CLI ---------------------------------------------------------------------------


def test_cli_freeze_writes_the_log_and_exits_zero(tmp_path, monkeypatch):
    monkeypatch.setenv(settle.TOKEN_ENV, "test-token")
    out = tmp_path / "freeze-log.json"
    code = settle.main(["freeze", "--role", "g0", "--week-start", str(W), "--out", str(out)],
                       http_get=both_gaps(), now=lambda: NOW)
    assert code == 0
    log = json.loads(out.read_text(encoding="utf-8"))
    assert log["ok"] and log["role"] == "g0" and log["week_start"] == W
    assert settle.arm_at(log, W + 2500)["commit"] == sha("c2")


def test_cli_freeze_on_a_break_writes_the_failed_log_and_exits_nonzero(tmp_path, monkeypatch):
    monkeypatch.setenv(settle.TOKEN_ENV, "test-token")
    g = both_gaps()
    g.commit("c4", ["c3"], W + 4000, verified=False)
    out = tmp_path / "freeze-log.json"
    code = settle.main(["freeze", "--role", "g0", "--week-start", str(W), "--out", str(out)],
                       http_get=g, now=lambda: NOW)
    assert code == 1
    log = json.loads(out.read_text(encoding="utf-8"))
    assert log["ok"] is False and "not verified" in log["break"]


def test_cli_freeze_refuses_without_the_credential(tmp_path, monkeypatch):
    monkeypatch.delenv(settle.TOKEN_ENV, raising=False)
    assert settle.main(["freeze", "--role", "g1", "--week-start", str(W), "--out", str(tmp_path / "x")],
                       http_get=both_gaps(), now=lambda: NOW) == 2


# --- settle mode ------------------------------------------------------------------------


def drand_vector() -> dict:
    return json.loads((ROOT / P["vectors"]["drand_round_file"]).read_text(encoding="utf-8"))


def test_cli_settle_asks_every_pinned_mirror_and_logs_each_answer(tmp_path):
    vector = drand_vector()
    mirrors = P["drand"]["mirrors"]
    asked = []

    def get(url):
        asked.append(url)
        assert f"/{P['drand']['chain_hash']}/public/{vector['round']}" in url
        if url.startswith(mirrors[0]):
            return 200, json.dumps(vector).encode()
        if url.startswith(mirrors[1]):
            return 500, b"oops"
        if url.startswith(mirrors[2]):
            tampered = dict(vector, signature=vector["previous_signature"])
            tampered["randomness"] = hashlib.sha256(bytes.fromhex(tampered["signature"])).hexdigest()
            return 200, json.dumps(tampered).encode()
        raise OSError("connection refused")

    out = tmp_path / "settle-log.json"
    registration = "00000000-0000-4000-8000-000000000001"
    code = settle.main(["settle", "--registration", registration, "--round", str(vector["round"]),
                        "--out", str(out)], drand_get=get, now=lambda: NOW)
    assert code == 0
    assert len(asked) == len(mirrors)
    log = json.loads(out.read_text(encoding="utf-8"))
    assert log["registration"] == registration and log["round"] == vector["round"]
    assert log["verified_mirrors"] == [mirrors[0]] and log["any_verifies"] is True
    by_mirror = {m["mirror"]: m for m in log["mirrors"]}
    assert by_mirror[mirrors[0]]["verified"] is True
    assert by_mirror[mirrors[1]]["reason"] == "http_500"
    assert by_mirror[mirrors[2]]["verified"] is False and by_mirror[mirrors[2]]["reason"] in (
        "signature_invalid", "signature_malformed")
    assert by_mirror[mirrors[3]]["reason"] == "transport_error"


def test_cli_settle_when_no_mirror_verifies_still_writes_the_log(tmp_path):
    out = tmp_path / "settle-log.json"
    code = settle.main(["settle", "--registration", "00000000-0000-4000-8000-000000000001",
                        "--round", "6708598", "--out", str(out)],
                       drand_get=lambda url: (200, json.dumps(drand_vector()).encode()), now=lambda: NOW)
    assert code == 0
    log = json.loads(out.read_text(encoding="utf-8"))
    assert log["any_verifies"] is False
    assert {m["reason"] for m in log["mirrors"]} == {"round_mismatch"}


def test_cli_settle_refuses_a_malformed_registration_id(tmp_path):
    assert settle.main(["settle", "--registration", "not-a-uuid", "--round", "1",
                        "--out", str(tmp_path / "x")], drand_get=lambda u: (500, b"")) == 2


# --- helpers ----------------------------------------------------------------------------


@pytest.mark.parametrize("value,expected", [
    ("2026-03-01 12:00:00 UTC", int(dt.datetime(2026, 3, 1, 12, tzinfo=dt.UTC).timestamp())),
    ("2026-03-01 12:00:00 -0800", int(dt.datetime(2026, 3, 1, 20, tzinfo=dt.UTC).timestamp())),
    ("next tuesday", None),
    ("2026-03-01 12:00:00 PST", None),
])
def test_parse_token_expiration(value, expected):
    assert settle.parse_token_expiration(value) == expected


def test_next_link_reads_only_rel_next():
    header = ('<https://api.github.com/repositories/1/activity?after=abc>; rel="next", '
              '<https://api.github.com/repositories/1/activity?before=x>; rel="prev"')
    assert settle.next_link(header) == "https://api.github.com/repositories/1/activity?after=abc"
    assert settle.next_link('<https://x>; rel="prev"') is None
    assert settle.next_link(None) is None


def test_a_committer_dated_commit_after_a_merged_at_one_takes_its_interval_from_that_merged_at():
    g = both_gaps()
    g.commit("c2b", ["c2"], W + 2600)
    g.commit("c3", ["c2b"], W + 3000)
    g.entries = [dict(e, before=sha("c2b")) if e["after"] == sha("c3") else e for e in g.entries]
    log = run_freeze(g)
    c2, c2b = log["items"][2], log["items"][3]
    assert c2["commit"] == sha("c2") and c2["dated_by"] == "merged_at"
    assert c2b["commit"] == sha("c2b") and c2b["interval"] == [W + 2000, W + 3000]


def test_break_a_signature_github_does_not_call_valid():
    g = both_gaps()
    g.commit("c4", ["c3"], W + 4000, reason="unknown_key")
    reason, _ = break_of(g)
    assert "unknown_key" in reason


def test_break_a_web_flow_committer_whose_signed_payload_names_someone_else():
    g = both_gaps()
    v = g.commits[sha("c4")]["commit"]["verification"]
    v["payload"] = v["payload"].replace("committer GitHub <noreply@github.com>", "committer Mallory <m@example.com>")
    reason, _ = break_of(g)
    assert "signed payload" in reason


# --- GitHub's record of the settle runs, read as each run's attempt 1 (SEAL.md section 4; A6) --------------


def test_a_re_run_settle_run_is_read_as_its_first_attempt():
    rid = "00000000-0000-4000-8000-0000000000aa"
    title = f"settle-dispatch mode=settle registration={rid} round=5 role= week_start="
    latest = {"id": 9, "run_attempt": 2, "head_sha": "a" * 40, "created_at": "2026-12-16T00:00:00Z",
              "run_started_at": "2026-12-16T05:00:00Z", "status": "completed", "conclusion": "success",
              "event": "workflow_dispatch", "display_title": title}
    first = dict(latest, run_attempt=1, run_started_at="2026-12-16T00:00:01Z", conclusion="failure")
    plain = dict(latest, id=8, run_attempt=1)
    seen = []

    def get(url, headers):
        seen.append(url)
        if url.endswith("/actions/runs/9/attempts/1"):
            return 200, {}, json.dumps(first).encode()
        return 200, {}, json.dumps({"workflow_runs": [latest, plain]}).encode()

    runs = settle.github_settle_runs(get)
    by_id = {r["run_id"]: r for r in runs}
    assert by_id[9]["conclusion"] == "failure" and by_id[9]["run_attempt"] == 1 and by_id[9]["latest_attempt"] == 2
    assert by_id[9]["started_at"] == "2026-12-16T00:00:00Z"  # GitHub's created_at, which a re-run never moves
    assert by_id[8]["conclusion"] == "success"
    assert any(u.endswith("/attempts/1") for u in seen)

    def broken(url, headers):
        if "/attempts/" in url:
            return 404, {}, b"{}"
        return get(url, headers)

    with pytest.raises(settle.FreezeBreak):
        settle.github_settle_runs(broken)


def test_first_push_time_is_the_earliest_activity_entry_that_carries_the_commit():
    entries = [{"id": 1, "after": "c1", "timestamp": "2026-12-10T00:00:00Z", "ref": "refs/heads/main"},
               {"id": 2, "after": "c3", "timestamp": "2026-12-12T00:00:00Z", "ref": "refs/heads/main"},
               {"id": 3, "after": "c4", "timestamp": "2026-12-13T00:00:00Z", "ref": "refs/heads/main"}]
    ancestry = {("c2", "c3"), ("c2", "c4"), ("c3", "c4"), ("c1", "c3"), ("c1", "c4")}
    contains = lambda a, d: (a, d) in ancestry
    assert settle.first_push_time(entries, "c2", contains) == settle.unix("2026-12-12T00:00:00Z")
    assert settle.first_push_time(entries, "c1", contains) == settle.unix("2026-12-10T00:00:00Z")
    assert settle.first_push_time(entries, "c9", contains) is None


def test_read_activity_reads_the_repository_it_is_given():
    seen = []

    def get(url, headers):
        seen.append(url)
        return 200, {}, b"[]"

    entries, pages = settle.read_activity(settle.GitHub("t", get), "qontinui", "qontinui-dev-notes")
    assert entries == [] and "/repos/qontinui/qontinui-dev-notes/activity?" in seen[0]
