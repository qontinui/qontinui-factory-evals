"""The `settle` workflow's reads: the settling read of a drand round, and the freeze read.

SEAL.md section 4. Run only by `.github/workflows/settle.yml`, dispatched from
a tag at the evaluator commit; GitHub, not a session, records each run's start
time, commit and inputs, and the workflow attests the log this writes.

    python -m seal.settle settle --registration <uuid> --round <n> [--out settle-log.json]

Requests the round from EVERY pinned drand mirror (under the pinned chain
hash), logs each response or failure to answer and whether it verifies
(SEAL.md section 3), and writes `settle-log.json`. Exit 0 once the log is
written, whatever the mirrors answered: the log is the product, and "every
mirror failed" is a reading the closing registration needs. Exit 2 when the
pinned parameters do not hash to the pinned chain.

    python -m seal.settle freeze --role g0|g1|g2 --week-start <unix> [--out freeze-log.json]

Reads GitHub's repository activity record for qontinui-claude-config's
`main` (the repository and the API host are fixed here, never inputs), with
the read-only credential in $CCFG_READ_TOKEN, following every page. Logs every
entry from the newest one at or before the week's start through the week's
end, and the closing entry after it, each with its time, kind, `before` and
`after`. Where an entry's `before` is not the previous `after`, bridges the
gap through the compare API: accepted only when `main` reached the `before`
from the `after` by first parents alone and every commit on that chain
carries a signature GitHub verifies, made by GitHub's `web-flow`. A bridged
commit that is the merge commit of a pull request merged into `main` is dated
by that pull request's `merged_at`; any other by its committer date, with its
interval: from the last change before it whose time GitHub sets (an entry, or
a commit dated by `merged_at`) to the next entry's time. Bridged dates must
fall, in order, between the two entries' times. With no entry after the
week's end yet, the log ends in a bridge to the head of `main` as read, whose
commits take the read's time in place of a next entry's. Logs the
credential's expiry from the `github-authentication-token-expiration` header.
Any other break, or a first entry after the week's start, fails the run:
the log is still written with `"ok": false` and the break, and the exit is 1,
so the workflow does not attest it.

`arm_at(log, instant)` gives the arm a log names for an instant (DEFINITIONS.md
section 8): the `after` commit of the newest entry, or the newest bridged
commit, at or before the instant, and whether the instant falls in a
committer-dated commit's interval (reviewed, SEAL.md section 7).

GitHub API shapes this relies on (checked against docs.github.com and live
answers, 2026-12-17):
- `GET /repos/{o}/{r}/activity?ref=&direction=&per_page=` (max 100): entries
  `id`, `before`, `after`, `ref`, `timestamp`, `activity_type` (push,
  force_push, branch_creation, branch_deletion, pr_merge, merge_queue_merge),
  `actor`; cursor paging through the `Link` header's `rel="next"`.
- `GET /repos/{o}/{r}/compare/{base}...{head}?per_page=&page=`: `status`
  (ahead|behind|diverged|identical), `ahead_by`, `behind_by`,
  `total_commits`, `commits` in chronological order, each with `sha`,
  `parents[].sha`, `commit.committer.date`, `commit.verification`
  (`verified`, `reason`, `signature`, `payload`, `verified_at`) and the
  top-level `committer` user (`login` "web-flow" for GitHub's own commits;
  the verification object names no signer, so "signed as web-flow" is a
  verified signature on a commit whose committer is web-flow, and whose
  signed payload names `committer GitHub <noreply@github.com>`).
- `GET /repos/{o}/{r}/commits/{sha}/pulls`: the merged pull request that
  introduced the commit, with `merged_at`, `base.ref`, `base.repo.full_name`
  and (served though the docs' schema omits it) `merge_commit_sha`; when it
  is absent the pull request is read in full from `/pulls/{n}`.
- `GET /repos/{o}/{r}/git/ref/heads/main`: `object.sha`, the head.
- `github-authentication-token-expiration`: `YYYY-MM-DD HH:MM:SS UTC` or with
  a numeric offset (the two forms go-github's `parseTokenExpiration` accepts).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from seal import drand, schedule
from seal.errors import SealError
from seal.params import load_seal_params

# Fixed in code at the evaluator commit, never dispatch inputs (SEAL.md section 4).
API = "https://api.github.com"
OWNER = "qontinui"
REPO = "qontinui-claude-config"
FULL_NAME = f"{OWNER}/{REPO}"
BRANCH = "main"
REF = f"refs/heads/{BRANCH}"
WEB_FLOW = "web-flow"
WEB_FLOW_COMMITTER = "committer GitHub <noreply@github.com>"
TOKEN_ENV = "CCFG_READ_TOKEN"
EXPIRY_HEADER = "github-authentication-token-expiration"
PER_PAGE = 100
MAX_PAGES = 1000
SETTLE_SCHEMA = "settle-log/1"
FREEZE_SCHEMA = "freeze-log/1"
GITHUB_CONTEXT = ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "GITHUB_REF",
                  "GITHUB_WORKFLOW_REF", "GITHUB_REPOSITORY", "RUNNER_ENVIRONMENT")

# (url, headers) -> (status, lower-cased response headers, body)
HttpGet = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


class FreezeBreak(Exception):
    """A break in the activity record the run may not attest (SEAL.md section 4)."""


def default_http_get(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def unix(value: str) -> int:
    """A GitHub timestamp (`2026-12-16T23:12:03Z`) as integer Unix seconds."""
    return int(dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


def utc(t: int | float) -> str:
    return dt.datetime.fromtimestamp(t, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_token_expiration(value: str) -> int | None:
    """The `github-authentication-token-expiration` value as Unix seconds, or None.

    `2026-03-01 12:00:00 UTC` or `2026-03-01 12:00:00 -0800`.
    """
    value = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %Z", "%Y-%m-%d %H:%M:%S %z"):
        try:
            parsed = dt.datetime.strptime(value, fmt)
        except ValueError:
            continue
        if parsed.tzinfo is None:  # %Z parses "UTC" without attaching a zone
            if not value.endswith("UTC") and not value.endswith("GMT"):
                return None
            parsed = parsed.replace(tzinfo=dt.UTC)
        return int(parsed.timestamp())
    return None


def next_link(link_header: str | None) -> str | None:
    """The `rel="next"` URL of a GitHub `Link` header, or None."""
    if not link_header:
        return None
    for part in link_header.split(","):
        m = re.match(r'\s*<([^>]+)>\s*;\s*rel="([^"]+)"', part)
        if m and m.group(2) == "next":
            return m.group(1)
    return None


def github_context() -> dict[str, str | None]:
    """The GitHub Actions run this log was written in, as the runner's environment names it."""
    return {name.lower(): os.environ.get(name) for name in GITHUB_CONTEXT}


def write_log(log: dict, out: Path) -> str:
    """Write a log canonically and return its sha256."""
    text = json.dumps(log, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
    out.write_text(text, encoding="utf-8", newline="\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- settle mode (SEAL.md section 4, "When the fallback counts") -------------------------


def settle(registration: str, round_number: int, p: dict,
           http_get: Callable[[str], tuple[int, bytes]] | None = None,
           now: Callable[[], float] = time.time) -> dict:
    """Request the round from every pinned mirror and return the settle log."""
    started = now()
    results = drand.fetch_round_all(round_number, p, http_get=http_get)
    return {
        "schema": SETTLE_SCHEMA,
        "mode": "settle",
        "registration": registration,
        "round": round_number,
        "round_time": drand.round_time(round_number, p),
        "settle_window": list(schedule.settle_window(round_number, p)),
        "chain_hash": p["drand"]["chain_hash"],
        "started_at": utc(started),
        "finished_at": utc(now()),
        "github": github_context(),
        "mirrors": [r.log_entry() for r in results],
        "verified_mirrors": [r.mirror for r in results if r.verified],
        "any_verifies": any(r.verified for r in results),
    }


# --- freeze mode (SEAL.md section 4, "Freeze mode") ------------------------------------


class GitHub:
    """The few GitHub REST reads freeze mode makes, each logging the credential's expiry."""

    def __init__(self, token: str, http_get: HttpGet = default_http_get):
        self._token = token
        self._get = http_get
        self.expiries: list[str] = []
        self.requests = 0

    def get(self, path_or_url: str) -> tuple[Any, dict[str, str]]:
        url = path_or_url if path_or_url.startswith("https://") else API + path_or_url
        if not url.startswith(API + "/"):
            raise FreezeBreak(f"refused a request outside {API}: {url}")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "User-Agent": "qontinui-factory-evals-settle/1",
                   "Authorization": f"Bearer {self._token}"}
        status, response_headers, body = self._get(url, headers)
        self.requests += 1
        expiry = response_headers.get(EXPIRY_HEADER)
        if expiry is not None and expiry not in self.expiries:
            self.expiries.append(expiry)
        if status != 200:
            raise FreezeBreak(f"GitHub answered {status} for {url}")
        try:
            return json.loads(body), response_headers
        except json.JSONDecodeError as e:
            raise FreezeBreak(f"GitHub answered {url} with no JSON") from e


def read_activity(gh: GitHub, owner: str = OWNER, repo: str = REPO, ref: str = REF) -> tuple[list[dict], int]:
    """Every activity entry GitHub serves for `ref` of `owner/repo` (qontinui-claude-config's `main` unless
    told otherwise), following each page; and the page count."""
    query = urllib.parse.urlencode({"ref": ref, "direction": "desc", "per_page": PER_PAGE})
    url: str | None = f"/repos/{owner}/{repo}/activity?{query}"
    entries: list[dict] = []
    pages = 0
    while url:
        pages += 1
        if pages > MAX_PAGES:
            raise FreezeBreak("the activity record has more pages than the run will follow")
        page, headers = gh.get(url)
        if not isinstance(page, list):
            raise FreezeBreak("an activity page is not a JSON array")
        entries.extend(page)
        url = next_link(headers.get("link"))
    return entries, pages


def compare_commits(gh: GitHub, base: str, head: str) -> dict:
    """The compare answer from `base` to `head`, with every page of its commits."""
    commits: list[dict] = []
    page_no = 1
    first: dict | None = None
    while True:
        page, _ = gh.get(f"/repos/{OWNER}/{REPO}/compare/{base}...{head}?per_page={PER_PAGE}&page={page_no}")
        if first is None:
            first = page
        got = page.get("commits") or []
        commits.extend(got)
        if len(commits) >= first["total_commits"] or not got:
            break
        page_no += 1
    if len(commits) != first["total_commits"]:
        raise FreezeBreak(f"compare {base[:12]}...{head[:12]} served {len(commits)} of "
                          f"{first['total_commits']} commits")
    return {"status": first["status"], "ahead_by": first["ahead_by"], "behind_by": first["behind_by"],
            "commits": commits}


def merged_pull_request(gh: GitHub, sha: str) -> dict | None:
    """The pull request merged into `main` whose merge commit is `sha`, or None."""
    pulls, _ = gh.get(f"/repos/{OWNER}/{REPO}/commits/{sha}/pulls?per_page={PER_PAGE}")
    found = []
    for pr in pulls:
        if not pr.get("merged_at") or pr["base"]["ref"] != BRANCH:
            continue
        if pr["base"]["repo"]["full_name"].lower() != FULL_NAME:
            continue
        merge_commit = pr.get("merge_commit_sha")
        if merge_commit is None:
            full, _ = gh.get(f"/repos/{OWNER}/{REPO}/pulls/{pr['number']}")
            merge_commit = full.get("merge_commit_sha")
        if merge_commit == sha:
            found.append(pr)
    if len(found) > 1:
        raise FreezeBreak(f"{sha} is the merge commit of more than one merged pull request")
    return found[0] if found else None


def web_flow_reason(commit: dict) -> str | None:
    """Why a compare commit is not signed by GitHub as `web-flow`, or None when it is."""
    verification = commit["commit"].get("verification") or {}
    if verification.get("verified") is not True or verification.get("reason") != "valid":
        return f"its signature is not verified (reason {verification.get('reason')!r})"
    if (commit.get("committer") or {}).get("login") != WEB_FLOW:
        return f"its committer is {(commit.get('committer') or {}).get('login')!r}, not {WEB_FLOW}"
    payload = verification.get("payload") or ""
    header = payload.split("\n\n", 1)[0].splitlines()
    if not any(line.startswith(WEB_FLOW_COMMITTER + " ") for line in header):
        return "its signed payload does not name GitHub as committer"
    return None


def bridge(gh: GitHub, after: str, before: str, lower: int, upper: int) -> list[dict]:
    """The commits `main` passed from `after` to `before`, dated (SEAL.md section 4).

    `lower` is the time of the entry before the gap, `upper` the next entry's
    time (or the head read's). Raises FreezeBreak unless the first-parent
    chain from `before` reaches `after`, every commit on it is web-flow
    signed, and the dates fall in order inside [lower, upper].
    """
    if after == before:
        return []
    answer = compare_commits(gh, after, before)
    if answer["status"] != "ahead" or answer["behind_by"] != 0:
        raise FreezeBreak(f"{before[:12]} is not ahead of {after[:12]} (compare status {answer['status']})")
    by_sha = {c["sha"]: c for c in answer["commits"]}
    chain: list[dict] = []
    cursor = before
    while cursor != after:
        commit = by_sha.get(cursor)
        if commit is None:
            raise FreezeBreak(f"main did not reach {before[:12]} from {after[:12]} by first parents alone")
        chain.append(commit)
        parents = commit.get("parents") or []
        if not parents:
            raise FreezeBreak(f"{cursor[:12]} has no parent on the way to {after[:12]}")
        cursor = parents[0]["sha"]
    chain.reverse()
    bridged: list[dict] = []
    for commit in chain:
        reason = web_flow_reason(commit)
        if reason is not None:
            raise FreezeBreak(f"bridged commit {commit['sha'][:12]}: {reason}")
        pr = merged_pull_request(gh, commit["sha"])
        if pr is not None:
            item = {"type": "bridged", "commit": commit["sha"], "time": pr["merged_at"],
                    "time_unix": unix(pr["merged_at"]), "dated_by": "merged_at",
                    "pull_request": pr["number"]}
        else:
            date = commit["commit"]["committer"]["date"]
            item = {"type": "bridged", "commit": commit["sha"], "time": date, "time_unix": unix(date),
                    "dated_by": "committer_date"}
        bridged.append(item)
    previous = lower
    for item in bridged:
        if not previous <= item["time_unix"] <= upper:
            raise FreezeBreak(f"bridged commit {item['commit'][:12]} dated {item['time']} is out of order "
                              f"between {utc(lower)} and {utc(upper)}")
        previous = item["time_unix"]
    # Intervals: a committer date does not bound when main reached the commit.
    last_set = lower
    for item in bridged:
        if item["dated_by"] == "merged_at":
            last_set = item["time_unix"]
        else:
            item["interval"] = [last_set, upper]
            item["interval_utc"] = [utc(last_set), utc(upper)]
    return bridged


def entry_item(entry: dict) -> dict:
    return {"type": "entry", "id": entry["id"], "time": entry["timestamp"], "time_unix": unix(entry["timestamp"]),
            "kind": entry["activity_type"], "before": entry["before"], "after": entry["after"],
            "actor": (entry.get("actor") or {}).get("login")}


def freeze(role: str, week_start: int, p: dict, gh: GitHub, now: Callable[[], float] = time.time) -> dict:
    """Read the record for `role`'s week and return the freeze log; raise FreezeBreak on a break.

    On a break the partial log rides the exception (`.log`), so the caller can
    still write it.
    """
    if role not in schedule.ROLES:
        raise FreezeBreak(f"role must be one of {schedule.ROLES}")
    week_end = week_start + p["freeze"]["week_seconds"]
    log: dict[str, Any] = {
        "schema": FREEZE_SCHEMA, "mode": "freeze", "ok": False, "break": None,
        "role": role, "week_start": week_start, "week_end": week_end,
        "week_start_utc": utc(week_start), "week_end_utc": utc(week_end),
        "repository": FULL_NAME, "api": API, "ref": REF, "github": github_context(),
        "items": [], "head": None,
    }
    try:
        if not schedule.is_lattice_point(week_start, p):
            raise FreezeBreak("the week start is not a [run] lattice point")
        started = now()
        log["started_at"] = utc(started)
        if started < week_end:
            raise FreezeBreak("dispatched before the week ended, so the record is not complete")
        g0_start = week_start - schedule.role_offset(role, p)
        log["window"] = [utc(t) for t in schedule.role_window(role, g0_start, p)]
        log["in_window"] = schedule.within(int(started), schedule.role_window(role, g0_start, p))

        raw, pages = read_activity(gh)
        log["activity_pages"], log["activity_entries_read"] = pages, len(raw)
        entries = sorted((e for e in raw if e.get("ref") == REF),
                         key=lambda e: (unix(e["timestamp"]), e["id"]))
        at_or_before = [i for i, e in enumerate(entries) if unix(e["timestamp"]) <= week_start]
        if not at_or_before:
            raise FreezeBreak("the record's first entry is after the week's start")
        first = at_or_before[-1]
        closing = next((i for i, e in enumerate(entries) if unix(e["timestamp"]) > week_end), None)
        chosen = entries[first:] if closing is None else entries[first:closing + 1]
        items: list[dict] = []
        log["items"] = items
        previous: dict | None = None
        for entry in chosen:
            item = entry_item(entry)
            if previous is not None:
                items.extend(bridge(gh, previous["after"], item["before"], previous["time_unix"], item["time_unix"]))
            items.append(item)
            previous = item
        assert previous is not None
        if closing is None:
            read_at = int(now())
            ref, _ = gh.get(f"/repos/{OWNER}/{REPO}/git/ref/heads/{BRANCH}")
            head = ref["object"]["sha"]
            log["head"] = {"sha": head, "read_at": utc(read_at), "read_at_unix": read_at}
            if read_at < previous["time_unix"]:
                raise FreezeBreak("the head was read before the last entry's time")
            for item in bridge(gh, previous["after"], head, previous["time_unix"], read_at):
                item["head_bridge"] = True
                items.append(item)
            log["ends_in"] = "head_bridge"
        else:
            log["ends_in"] = "closing_entry"
        log["ok"] = True
    except FreezeBreak as e:
        log["break"] = str(e)
        e.log = log  # type: ignore[attr-defined]
        raise
    finally:
        log["credential_expiry"] = [{"raw": v, "unix": parse_token_expiration(v)} for v in gh.expiries]
        log["github_requests"] = gh.requests
    return log


# --- GitHub's record of this workflow's own runs (SEAL.md section 4) -----------------------

EVALS_FULL_NAME = "qontinui/qontinui-factory-evals"
SETTLE_WORKFLOW = "settle.yml"


def github_settle_runs(http_get: HttpGet = default_http_get, token: str | None = None) -> list[dict]:
    """Every workflow_dispatch run of this repository's settle workflow, as GitHub records it, every page
    followed, each normalised by `seal.registrations.github_settle_run` AS ITS FIRST ATTEMPT.

    `GET /repos/qontinui/qontinui-factory-evals/actions/workflows/settle.yml/runs?event=workflow_dispatch`
    (repository fixed here, never an input). The list serves a run's LATEST attempt, so a run re-run
    (`run_attempt` above 1) is read again through the attempts route, `GET .../actions/runs/{id}/attempts/1`,
    and that attempt's record (its conclusion, commit and inputs) is the run's: a re-run attempt is ignored
    (SEAL.md section 4: neither re-running nor cancelling a run can choose the read). The record keeps
    `latest_attempt`. Any answer but 200 with a `workflow_runs` list (or a run object for an attempt)
    raises FreezeBreak: an unread record is UNKNOWN, never empty.
    """
    from seal.registrations import github_settle_run

    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
               "User-Agent": "qontinui-factory-evals-settle/1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url: str | None = (f"{API}/repos/{EVALS_FULL_NAME}/actions/workflows/{SETTLE_WORKFLOW}/runs?"
                       + urllib.parse.urlencode({"event": "workflow_dispatch", "per_page": PER_PAGE}))
    out: list[dict] = []
    pages = 0
    while url is not None:
        if not url.startswith(API + "/") or pages >= MAX_PAGES:
            raise FreezeBreak(f"refused to follow {url}")
        status, response_headers, body = http_get(url, headers)
        pages += 1
        if status != 200:
            raise FreezeBreak(f"GitHub answered {status} for {url}")
        try:
            doc = json.loads(body)
        except json.JSONDecodeError as e:
            raise FreezeBreak(f"GitHub answered {url} with no JSON") from e
        runs = doc.get("workflow_runs") if isinstance(doc, dict) else None
        if not isinstance(runs, list):
            raise FreezeBreak(f"GitHub answered {url} with no workflow_runs list")
        for r in runs:
            attempt = r.get("run_attempt")
            if isinstance(attempt, int) and attempt > 1:
                first = _first_attempt(http_get, headers, r.get("id"))
                out.append({**github_settle_run(first), "latest_attempt": attempt})
            else:
                out.append({**github_settle_run(r), "latest_attempt": attempt})
        url = next_link(response_headers.get("link"))
    return out


def _first_attempt(http_get: HttpGet, headers: dict[str, str], run_id: Any) -> dict:
    """GitHub's record of attempt 1 of settle run `run_id` (the attempts route); FreezeBreak when unread."""
    url = f"{API}/repos/{EVALS_FULL_NAME}/actions/runs/{int(run_id)}/attempts/1"
    status, _, body = http_get(url, headers)
    if status != 200:
        raise FreezeBreak(f"GitHub answered {status} for {url}")
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as e:
        raise FreezeBreak(f"GitHub answered {url} with no JSON") from e
    if not isinstance(doc, dict) or doc.get("id") != int(run_id) or doc.get("run_attempt") != 1:
        raise FreezeBreak(f"GitHub answered {url} with no record of attempt 1 of run {run_id}")
    return doc


# --- GitHub's record of when a commit reached qontinui-dev-notes main (replay/run.py, A3) ------------

DEV_NOTES_OWNER = "qontinui"
DEV_NOTES_REPO = "qontinui-dev-notes"


def dev_notes_activity(token: str | None, http_get: HttpGet = default_http_get) -> list[dict]:
    """GitHub's repository activity record for qontinui-dev-notes `main` (`read_activity`, the reader freeze
    mode uses), every page followed. FreezeBreak when it cannot be read: UNKNOWN, never empty."""
    entries, _ = read_activity(GitHub(token or "", http_get), DEV_NOTES_OWNER, DEV_NOTES_REPO, REF)
    return [e for e in entries if e.get("ref") == REF]


def first_push_time(entries: list[dict], commit: str, contains: Callable[[str, str], bool | None]) -> int | None:
    """When `commit` first reached the branch, by GitHub's activity record: the time of the EARLIEST entry
    whose `after` is `commit` or has it as an ancestor (`contains(ancestor, descendant)`, None when that
    cannot be read). None when no entry shows it: the record does not show the commit was pushed (an entry
    the record missed, or one whose `after` this clone cannot read, is never guessed)."""
    for e in sorted(entries, key=lambda e: (unix(e["timestamp"]), str(e.get("id")))):
        after = e.get("after")
        if not after:
            continue
        if after == commit or contains(commit, after):
            return unix(e["timestamp"])
    return None


def item_commit(item: dict) -> str:
    """The commit a log item puts on `main`: an entry's `after`, or the bridged commit."""
    return item["after"] if item["type"] == "entry" else item["commit"]


def arm_at(log: dict, instant: int | float) -> dict:
    """The arm a freeze log gives for `instant` (DEFINITIONS.md section 8, SEAL.md section 2 step 1).

    The `after` commit of the newest entry, or the newest bridged commit, at
    or before the instant; among items at one time, the later in the log.
    `reviewed` is True when the instant falls inside the interval of a bridged
    commit dated by its committer date (SEAL.md section 7); the arm is still
    the commit the rule gives.
    """
    if log.get("mode") != "freeze" or not log.get("ok"):
        raise SealError("log_not_completed", "arm_at reads only a completed freeze-mode log")
    chosen: dict | None = None
    for item in log["items"]:
        if item["time_unix"] <= instant:
            chosen = item
    if chosen is None:
        raise SealError("instant_before_log", "the instant is before the log's first entry")
    reviewed = None
    for item in log["items"]:
        interval = item.get("interval")
        if interval is not None and interval[0] <= instant <= interval[1]:
            reviewed = interval
            break
    return {"commit": item_commit(chosen), "item": chosen, "reviewed": reviewed is not None,
            "reviewed_interval": reviewed}


# --- CLI -----------------------------------------------------------------------------------


def main(argv: list[str] | None = None, http_get: HttpGet | None = None,
         drand_get: Callable[[str], tuple[int, bytes]] | None = None,
         now: Callable[[], float] = time.time) -> int:
    parser = argparse.ArgumentParser(prog="python -m seal.settle", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    s = sub.add_parser("settle", help="request a drand round from every pinned mirror")
    s.add_argument("--registration", required=True)
    s.add_argument("--round", type=int, required=True)
    s.add_argument("--out", type=Path, default=Path("settle-log.json"))
    f = sub.add_parser("freeze", help="read qontinui-claude-config main's activity record for a role's week")
    f.add_argument("--role", required=True, choices=schedule.ROLES)
    f.add_argument("--week-start", type=int, required=True)
    f.add_argument("--out", type=Path, default=Path("freeze-log.json"))
    args = parser.parse_args(argv)
    p = load_seal_params()

    if args.mode == "settle":
        try:
            if str(uuid.UUID(args.registration)) != args.registration:
                raise ValueError
        except ValueError:
            print(f"--registration must be a lowercase hyphenated UUID: {args.registration!r}", file=sys.stderr)
            return 2
        try:
            log = settle(args.registration, args.round, p, http_get=drand_get, now=now)
        except SealError as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
        digest = write_log(log, args.out)
        print(f"settle: round {args.round} verifies on {len(log['verified_mirrors'])} of "
              f"{len(log['mirrors'])} mirrors; {args.out} sha256={digest}")
        return 0

    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        print(f"freeze mode reads with ${TOKEN_ENV}, which is not set", file=sys.stderr)
        return 2
    gh = GitHub(token, http_get or default_http_get)
    try:
        log = freeze(args.role, args.week_start, p, gh, now=now)
    except FreezeBreak as e:
        digest = write_log(getattr(e, "log"), args.out)
        print(f"freeze: BREAK, not attestable: {e}; {args.out} sha256={digest}", file=sys.stderr)
        return 1
    digest = write_log(log, args.out)
    bridged = sum(1 for i in log["items"] if i["type"] == "bridged")
    print(f"freeze: {args.role} week {log['week_start_utc']}..{log['week_end_utc']}: {len(log['items'])} items "
          f"({bridged} bridged), ends in {log['ends_in']}; credential expiry "
          f"{[x['raw'] for x in log['credential_expiry']]}; {args.out} sha256={digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
