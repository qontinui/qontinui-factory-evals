"""Post a month's horizon page to the plan library, then read it back.

    # api door (default), under a device JWT that carries `user_id`:
    python -m horizon.publish <table.md> --month YYYY-MM [--door api] \\
        [--bearer-file <hdr> | --jwt-file ~/.qontinui/coord-device-jwt] [--api-base https://api.qontinui.io]
    # runner door, under this session's coord-mcp proxy nonce:
    python -m horizon.publish <table.md> --month YYYY-MM --door runner \\
        --mcp-json <the session's .mcp.json> --shim <scripts/coord-mcp-shim.py> [--runner-base <url>]
    ... [--retry-budget SECONDS] [--dry-run]

The page is a plan-library `investigation_report` with slug
`factory-horizon-<YYYY-MM>`. Its body is `table.md`, followed by the table
directory's `NOTES.md` when one exists, separated by one blank line
(`page_body`; the 2026-12-09 page, export sha256 10366170..., is that join).
A table directory's `recall.md` (plan Phase 7) follows, a line counting
the week's stranded-owed verdicts when `owed/<date>.jsonl` sits beside
`tables/`, and the week's operator-touch section (plan Phase 8) when
`touch/<date>.json` sits beside `tables/`. The brief-version retrospective's
verdict (plan Phase 9) comes last, when `retrospective/result.json` sits beside
`tables/`: it is one result, so every later page carries it. A row's identity is `(organization, kind, slug, source_repo)`, so
`SOURCE_REPO` is a constant: a changed `source_repo` would create a second row
instead of updating the first. Every field is sent, because the write door
defaults an omitted one to empty and rewrites the stored row with it.

Doors (read at qontinui-web 264253e7 and qontinui-runner 2bdf674d):

* `api` (default): `POST <api>/api/v1/plan-library` (`upsert_work_artifact`)
  under a device JWT carrying `user_id`, from `--bearer-file` (a header file
  with an `Authorization: Bearer` line) or `--jwt-file` (a bare token; default
  `~/.qontinui/coord-device-jwt`). It answers `{"changed", "created",
  "artifact": {"id", ...}}`. The read-back is `GET <api>/api/v1/plan-library?
  kind=&slug=` (`items`) and `GET <api>/api/v1/plan-library/{id}/export`.
* `runner`: `POST <runner>/plan-library/artifacts`, which requires this
  session's coord-mcp proxy nonce as `Authorization: Bearer` (`GET
  /plan-library/search` serves `writeRequiresNonce: true`). The nonce is staged
  by `coord-mcp-shim.py --credential <file> --print-door <out>` into a 0600 file
  in a private directory, never printed and never on argv; the shim's stdout
  (the loopback `/coord-mcp` url) gives the runner base. The credential file is
  the `.mcp.json` passed in, or, for a stdio shim entry, the file its
  `--credential` argument names. The runner answers in its `ApiResponse`
  envelope, `{"success": true, "data": {... "artifact": {"id"}}}`; the read-back
  is `GET <runner>/plan-library/search?kind=&slug=` (`data.items`) and the raw
  `GET <runner>/plan-library/artifacts/{id}/export`. That door forwards neither
  `intent_refs` nor `content_sha256` (its `ArtifactWriteRequest` has no such
  field), so on it the read-back's `intent_refs` check fails and names that.

Every request is retried on HTTP 502, 503 or 504 within one retry budget per
run (`--retry-budget`, default 300 s of waiting: 5, 10, 20, then 30 s between
attempts), then read as UNKNOWN. api.qontinui.io answered 503 for about four
minutes on 2026-12-10. The upsert is idempotent on the row's identity and body,
so a retried write cannot fork the row. Redirects are not followed, so a
credential never travels to a second host.

Success is never read from the write's status. The page is read back by slug
(exactly one row with this kind, slug and `source_repo`, the id written, and
`intent_refs` holding the horizon metric), then by `/export`: its
`X-Content-Sha256` and the sha256 of the bytes it serves must both equal the
sha256 of the body sent. Anything else exits 1.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SOURCE_REPO = "qontinui-dev-notes/ledgers/horizon"
KIND = "investigation_report"
INTENT_REFS = ["success_metric/autonomous-task-horizon"]
WORK_UNIT_SLUG = "2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve"
REPOS = ["qontinui/qontinui-factory-evals", "qontinui/qontinui-dev-notes"]
DEFAULT_API = "https://api.qontinui.io"
DEFAULT_JWT_FILE = Path.home() / ".qontinui" / "coord-device-jwt"
RETRY_CODES = frozenset({502, 503, 504})
RETRY_DELAYS = (5, 10, 20, 30)  # then 30 s per further attempt, while the budget lasts
DEFAULT_RETRY_BUDGET = 300
TIMEOUT = 60
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Injected by tests; the real clock otherwise.
_sleep = time.sleep


class PublishError(Exception):
    """A publish that cannot be read as done; the message never carries a credential."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# No proxy, whatever the environment names (a bearer header must not reach an http_proxy), and no redirect.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
# A client name of our own: coord's edge (Cloudflare) answers urllib's default `Python-urllib/3.x` 403, error 1010.
_OPENER.addheaders = [("User-Agent", "qontinui-factory-evals-publish/1")]


def owed_summary(table_md: Path) -> str | None:
    """One line counting the week's stranded-owed verdicts, from `owed/<date>.jsonl` beside `tables/` (the layout
    of qontinui-dev-notes ledgers/horizon/ and of the weekly run's scratch dir), or None when there is none."""
    date = table_md.parent.name
    owed = table_md.parent.parent.parent / "owed" / f"{date}.jsonl"
    if not owed.is_file():
        return None
    try:
        rows = [json.loads(line) for line in owed.read_bytes().decode("utf-8").split("\n") if line.strip()]
    except ValueError:  # UnicodeDecodeError and JSONDecodeError both: an unreadable file is UNKNOWN, never zero
        return f"Stranded-owed check {date}: counts UNKNOWN ({owed.name} does not parse).\n"
    count = {k: sum(1 for r in rows if isinstance(r, dict) and r.get("row_verdict") == k)
             for k in ("stranded", "clear", "unknown")}
    return (f"Stranded-owed check {date}: {len(rows)} chains re-read from coord, {count['stranded']} stranded, "
            f"{count['clear']} clear, {count['unknown']} unknown.\n")


def _word(value: object) -> str:
    return "UNKNOWN" if value is None else str(value)


# The 7-error check's verdict, printed first, by the series' label.
CHECK_VERDICTS = {
    "floor": "- **7-error check: the series is a floor.** The count may be too low: too few of the errors the operator "
             "is known to have caught have any human input recorded in their window.",
    "unvalidated": "- **7-error check: the series is unvalidated.** Unread rows could still decide it.",
    "series": "- **7-error check: passed.** Enough of the known errors have some human input recorded in their "
              "window; this does not say the week was fully measured.",
}
# Why coord's per-session answer could not tell, in the order printed.
SESSION_CAUSES = (
    "an input was recorded but not proven to be a person's",
    "no input was recorded, which does not prove there was none",
    "the error is older than the period coord keeps all session records for",
    "coord's input store was empty",
    "not proven that every computer the session ran on could record input",
    "coord could not verify it",
    "coord has no record of the session (never registered, or removed since)",
    "the session could not be asked about",
    "the check itself failed to read an answer",
)


def _session_cause(session: dict) -> str:
    state, reason = str(session.get("state")), str(session.get("reason") or "")
    if state == "unverifiable":
        return SESSION_CAUSES[2 if reason == "window_predates_session_retention" else 3 if reason == "store_empty"
                              else 4 if reason.startswith("device_") else 5]
    return SESSION_CAUSES[{"unknown_only": 0, "none_recorded": 1, "session_unknown": 6, "not_sent": 7}.get(state, 8)]


def session_check(val: dict) -> str:
    """coord's answer about each error's own session, beside the registered counts. Anything but `recorded` is said
    to be undecided, never an absence."""
    if "session_states" not in val:
        return " Session check: UNKNOWN. This week was read before the check existed."
    rows = val.get("rows")
    if not isinstance(val["session_states"], dict) or not isinstance(rows, list):
        return " Session check: UNKNOWN. The week's file does not parse here."
    sessions = [r.get("session") if isinstance(r, dict) else None for r in rows]
    sessions = [s if isinstance(s, dict) else {} for s in sessions]
    if not sessions:
        return ""
    causes = [_session_cause(s) for s in sessions if s.get("state") != "recorded"]
    n, recorded = len(sessions), len(sessions) - len(causes)
    why = "; ".join(f"{c} ({causes.count(c)})" for c in SESSION_CAUSES if c in causes)
    if not recorded:
        return f' Session check: it could not tell for any of the {n} errors, which is not a "no": {why}.'
    return (f" Session check, beside it and never counted in it: for {recorded} of {n} errors coord recorded a human "
            "input naming the error's own session between the error and the note that recorded it (plus five "
            "minutes). That does not show the input was the correction."
            + (f' For the other {len(causes)} it could not tell, which is not a "no": {why}.' if causes else ""))


def touch_summary(table_md: Path) -> str | None:
    """The week's operator-touch section, from `touch/<date>.json` beside `tables/` (plan Phase 8): the series with
    the coverage of each source, the 7-error check, the pending operator questions beside it, and how the series
    stands beside the table's title (which it never changes). None when there is no such file; an unreadable one is
    UNKNOWN, never zero."""
    date = table_md.parent.name
    path = table_md.parent.parent.parent / "touch" / f"{date}.json"
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_bytes().decode("utf-8"))
        if not isinstance(doc, dict):
            raise ValueError("not an object")
    except ValueError:
        return f"## Operator touch {date}\n\nUNKNOWN: {path.name} does not parse.\n"
    src = doc.get("sources") or {}
    head = doc.get("headline") or {}
    oi = src.get("operator_inputs") or {}
    label = doc.get("label")
    lines = [f"## Operator touch {date} ({_word(label)})", "",
             "A separate series, never a denominator (report section 6.1 E3). Window "
             f"{_word((doc.get('window') or {}).get('since'))} to {_word((doc.get('window') or {}).get('until'))}.", ""]
    if oi.get("state") == "read":
        verdicts = ", ".join(f"{k} {_word((v or {}).get('verdict'))}" for k, v in sorted((oi.get("verdicts") or {}).items()))
        cov = oi.get("coverage") or {}
        pu = oi.get("per_shipped_unit") or {}
        hi = pu.get("human_inputs") or {}
        lines += [f"- **Operator inputs (served summary):** {_word(head.get('human_inputs'))} human, "
                  f"{_word(head.get('unknown_actor_inputs'))} unknown-actor (never added). Coverage: "
                  f"{_word(cov.get('emitting_devices'))} of {_word(cov.get('devices_with_live_sessions'))} devices "
                  f"emitting, unknown-actor share {_word(cov.get('unknown_actor_share'))}, first input "
                  f"{_word(cov.get('first_input_at'))}, outbox_dropped {_word(cov.get('outbox_dropped'))}. "
                  f"Verdicts: {verdicts}.",
                  f"- **Per shipped unit:** human inputs mean {_word(hi.get('mean'))}, p50 {_word(hi.get('p50'))}, "
                  f"p90 {_word(hi.get('p90'))} over {_word(pu.get('covered_units'))} covered of "
                  f"{_word(pu.get('shipped_units'))} shipped units ({_word(pu.get('verdict'))})."]
    else:
        lines.append(f"- **Operator inputs (served summary):** UNKNOWN, unread: {_word(oi.get('why'))}.")
    rf, tier, gh = src.get("review_feed_undo") or {}, src.get("agent_write_tier") or {}, src.get("github") or {}
    lines.append("- **Review-feed undo (cross-check):** " + (
        f"{_word(rf.get('operator_edited_heads'))} document heads operator-edited in the week ({rf.get('coverage')})."
        if rf.get("state") == "read" else f"UNKNOWN, unread: {_word(rf.get('why'))}."))
    lines.append("- **agent_write_tier changes (cross-check):** " + (
        f"{_word(tier.get('changes'))} operator tier writes since the touch file of {_word(tier.get('baseline'))}"
        f" ({_word(tier.get('default_moves'))} compiled-default moves and {_word(tier.get('unknown_pairs'))} "
        f"unreadable pairs not counted; {tier.get('coverage')})."
        if tier.get("state") == "read" else f"UNKNOWN, unread: {_word(tier.get('why'))}."))
    lines.append("- **GitHub events under the operator's login (cross-check):** " + (
        f"{_word(gh.get('in_window'))} in the window ({_word(gh.get('agent_marked'))} agent-marked), covering "
        f"{_word(gh.get('covered_share'))} of the week; all unknown-actor, none counted as human."
        if gh.get("state") == "read" else f"UNKNOWN, unread: {_word(gh.get('why'))}."))
    val = doc.get("validation") or {}
    if val.get("state") == "checked":
        lines.append(CHECK_VERDICTS.get(label, f"- **7-error check: {_word(label)}.**")
                     + f" {_word(val.get('seen'))} of {_word(val.get('rows_checked'))} operator-"
                     f"caught errors seen as a touch in their window (need {_word(val.get('min_seen'))}); not covered "
                     f"{_word(val.get('not_covered'))}, not seen {_word(val.get('not_seen'))}, unread "
                     f"{_word(val.get('unread'))}. Tenant-wide: a seen row shows the store recorded a human input in "
                     "that window, not the input that caught the error." + session_check(val))
    else:
        lines.append(f"- **7-error check:** not run ({_word(val.get('why'))}); the series is unvalidated.")
    tr = doc.get("trend") or {}
    lines.append(f"- **Beside it:** {_word(tr.get('pending_operator_questions'))} pending operator questions; "
                 f"the previous touch file ({_word(tr.get('previous_date'))}) "
                 f"{_word(tr.get('previous_human_inputs'))} human inputs, change "
                 f"{_word(tr.get('change'))}. A fall is read beside the questions: an absent operator and a capable "
                 "factory look the same here.")
    measured = all((v or {}).get("verdict") == "measured" for v in (oi.get("verdicts") or {}).values()) \
        and bool(oi.get("verdicts"))
    state = ("measured and validated" if measured and label == "series" else "a floor" if label == "floor"
             else "unvalidated" if label != "series" else "validated but not measured")
    tail = (f"This week the series is {state}. It is the first kind of week that could lift the title, but the "
            "level does not read the series yet, so the title still stands." if state == "measured and validated"
            else f"This week the series is {state}, so the title stands.")
    lines += ["", "The table keeps its title \"task horizon, touch UNKNOWN\" until the level reads the series "
                  "(DEFINITIONS.md section 7, Operator touch); the series sits beside the level and is never its "
                  "denominator. " + tail]
    return "\n".join(lines) + "\n"


def retrospective_summary(table_md: Path) -> str | None:
    """The brief-version retrospective's verdict (plan Phase 9) and what it decides for the successor plan (Phase
    14), from `retrospective/result.json` beside `tables/`. None when there is no such file; one that
    does not parse, or that weekly/run.py left as `{"unread": why}` because its read failed, is UNKNOWN."""
    path = table_md.parent.parent.parent / "retrospective" / "result.json"
    if not path.is_file():
        return None
    head = "## Brief-version retrospective\n\n"
    try:
        doc = json.loads(path.read_bytes().decode("utf-8"))
        if "unread" in doc:
            return head + f"UNKNOWN: {doc['unread']}.\n"
        decision = doc["decision"]
        verdict, passed, credit = decision["verdict"], decision["placebo_passes"], decision["field_credit_assignment"]
        p = "UNKNOWN" if doc["p"] is None else f"{doc['p']:.4f}"
        line = f"- **Verdict:** {verdict}, p {p} against a nominal {doc['nominal_rate']}. Field credit " \
               f"assignment: {credit}.\n"
    except (ValueError, KeyError, TypeError):
        return head + f"UNKNOWN: {path.name} does not parse as a result.\n"
    if passed is False:
        line += ("- **Successor plan:** none. Stage S4 arms an actuator only if the S1 placebo passed, and it did "
                 "not. The weekly measurement continues.\n")
    elif passed is True:
        line += ("- **Successor plan:** undecided here. The S1 placebo passed, which is one of stage S4's entry "
                 "conditions; the others are read separately.\n")
    else:
        line += "- **Successor plan:** UNKNOWN: the placebo could not be read, so stage S4's entry is not met.\n"
    return head + line


def page_body(table_md: Path) -> str:
    """`table.md`, then the directory's `NOTES.md`, then its `recall.md`, then the week's owed verdict counts
    (owed_summary), then its operator-touch section (touch_summary), then the retrospective's verdict
    (retrospective_summary), each after one blank line and only when it exists; bytes kept as committed."""
    body = table_md.read_bytes().decode("utf-8")
    for extra in (table_md.parent / "NOTES.md", table_md.parent / "recall.md"):
        if extra.is_file():
            body = body.rstrip("\n") + "\n\n" + extra.read_bytes().decode("utf-8")
    for summary in (owed_summary(table_md), touch_summary(table_md), retrospective_summary(table_md)):
        if summary is not None:
            body = body.rstrip("\n") + "\n\n" + summary
    return body


def payload(body: str, month: str) -> dict:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError(f"month {month!r} is not YYYY-MM")
    return {
        "kind": KIND, "slug": f"factory-horizon-{month}", "source_repo": SOURCE_REPO,
        "title": f"Factory horizon — {month}", "status": "published", "body": body,
        "content_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "work_unit_slug": WORK_UNIT_SLUG, "intent_refs": list(INTENT_REFS), "repos": list(REPOS),
    }


def checked_base(url: str, loopback_only: bool = False) -> str:
    """A base url a credential may go to: https, or loopback http (loopback only, for the runner)."""
    parts = urllib.parse.urlsplit(url)
    loopback = parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS
    secure = parts.scheme == "https" and bool(parts.hostname) and not loopback_only
    if not (loopback or secure) or parts.username or parts.password or parts.query or parts.fragment:
        kind = "loopback http" if loopback_only else "https or loopback http"
        raise PublishError(f"base {url!r} is not {kind}; no credential is sent to it")
    return url.rstrip("/")


# --- credentials ------------------------------------------------------------------

def bearer_from_header_file(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PublishError(f"the bearer file {str(path)!r} is unreadable ({type(exc).__name__})") from None
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        if sep and name.strip().lower() == "authorization":
            scheme, _, token = value.strip().partition(" ")
            token = token.strip()
            if scheme.lower() == "bearer" and token and not any(c.isspace() for c in token):
                return token
    raise PublishError(f"the bearer file {str(path)!r} carries no `Authorization: Bearer <token>` line")


def bearer_from_jwt_file(path: Path) -> str:
    try:
        token = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise PublishError(f"the JWT file {str(path)!r} is unreadable ({type(exc).__name__})") from None
    if not token or any(c.isspace() for c in token):
        raise PublishError(f"the JWT file {str(path)!r} does not hold one token")
    return token


def preflight_device_jwt(token: str, now: float | None = None) -> None:
    """Refuse, before sending, a readable JWT the api door would refuse: expired, or without `user_id`.

    The write route's `get_audit_actor_user` answers 401 "Device token missing
    user_id claim." to such a token. An opaque token is sent as is.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:
        return
    if not isinstance(claims, dict):
        return
    if not claims.get("user_id"):
        raise PublishError("the device JWT carries no user_id claim; the api door refuses it (use one that does)")
    exp = claims.get("exp")
    if isinstance(exp, (int, float)) and exp <= (time.time() if now is None else now):
        raise PublishError("the device JWT has expired; mint a fresh one")


def shim_credential_path(mcp_json: Path) -> Path:
    """The credential file `--print-door` reads for this `.mcp.json`.

    A proxy-shaped `.mcp.json` is itself the credential (the shim's
    `load_credential` reads a whole `.mcp.json`). A stdio coord-mcp-shim entry
    names its credential file with `--credential <path>` in `args`;
    `${NAME:-default}` there is expanded as Claude Code expands it.
    """
    try:
        doc = json.loads(mcp_json.read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise PublishError(f"{str(mcp_json)!r} is not a readable .mcp.json ({type(exc).__name__})") from None
    servers = doc.get("mcpServers") if isinstance(doc, dict) else None
    entry = servers.get("coord-mcp") if isinstance(servers, dict) else None
    args = entry.get("args") if isinstance(entry, dict) else None
    if isinstance(args, list) and "--credential" in args:
        i = args.index("--credential")
        if i + 1 >= len(args) or not isinstance(args[i + 1], str):
            raise PublishError(f"the stdio coord-mcp entry of {str(mcp_json)!r} names no credential path")
        def expand(m: re.Match) -> str:
            return os.environ.get(m.group(1)) or (m.group(2) or "")

        return Path(re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}", expand, args[i + 1]))
    return mcp_json


def stage_runner_nonce(mcp_json: Path, shim: Path, tmp: Path) -> tuple[dict, str]:
    """The nonce header(s) for the runner's write door, and the runner base, via `--print-door`.

    The shim writes the credential's headers to a 0600 file in `tmp` (a private
    directory) and prints only the loopback `/coord-mcp` url. Only the nonce is
    kept (from `Authorization: Bearer` or the legacy `X-Coord-Mcp-Proxy-Key`),
    and it is sent as `Authorization: Bearer`; nothing read here is printed.
    """
    out = tmp / "door.hdr"
    cred = shim_credential_path(mcp_json)
    try:
        p = subprocess.run([sys.executable, str(shim), "--credential", str(cred), "--print-door", str(out)],
                           capture_output=True, text=True, timeout=60, check=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise PublishError(f"coord-mcp-shim --print-door did not run ({type(exc).__name__})") from None
    if p.returncode != 0:
        why = (p.stderr.strip().splitlines() or ["no reason given"])[-1][:300]
        raise PublishError(f"coord-mcp-shim --print-door exit {p.returncode}: {why}")
    nonce = {}
    for line in out.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition(":")
        value = value.strip()
        if sep and name.strip().lower() == "authorization":
            scheme, _, token = value.partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                nonce["authorization"] = token.strip()
        elif sep and name.strip().lower() == "x-coord-mcp-proxy-key" and value:
            nonce["proxy-key"] = value
    # The runner reads either header (`proxy_nonce_from_request`) and prefers
    # `Authorization: Bearer`; the legacy key header is sent in that form.
    token = nonce.get("authorization") or nonce.get("proxy-key")
    if not token:
        raise PublishError("coord-mcp-shim --print-door staged no proxy nonce header")
    headers = {"Authorization": f"Bearer {token}"}
    door_url = urllib.parse.urlsplit(p.stdout.strip())
    if door_url.scheme != "http" or door_url.hostname not in LOOPBACK_HOSTS:
        raise PublishError("coord-mcp-shim --print-door printed no loopback url")
    return headers, f"{door_url.scheme}://{door_url.netloc}"


# --- transport --------------------------------------------------------------------

class Transport:
    """HTTP with one retry budget per run: a 502, 503 or 504 waits and retries while the budget lasts."""

    def __init__(self, budget: float):
        self.budget = budget
        self.waited = 0.0
        self.retries = 0

    def request(self, method: str, url: str, headers: dict, data: bytes | None = None):
        """(status, headers, body bytes) of the first answer that is not a retried code."""
        attempt = 0
        while True:
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with _OPENER.open(req, timeout=TIMEOUT) as resp:
                    return resp.status, resp.headers, resp.read()
            except urllib.error.HTTPError as exc:
                if exc.code not in RETRY_CODES:
                    raise PublishError(f"{method} {url} answered HTTP {exc.code}") from None
                delay = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]
                if self.waited + delay > self.budget:
                    raise PublishError(f"{method} {url} answered HTTP {exc.code} after {attempt + 1} attempt(s); "
                                       f"the {self.budget:g} s retry budget is spent") from None
                _sleep(delay)
                self.waited += delay
                self.retries += 1
                attempt += 1
            except urllib.error.URLError as exc:
                raise PublishError(f"{method} {url} did not answer ({exc.reason})") from None
            except OSError as exc:
                raise PublishError(f"{method} {url} did not answer ({type(exc).__name__})") from None


def _json(raw: bytes, what: str):
    try:
        return json.loads(raw)
    except ValueError:
        raise PublishError(f"{what}: the reply is not JSON") from None


class Door:
    """One plan-library door: where it writes, where it reads back, and the shape of each reply."""

    def __init__(self, name: str, base: str, write_headers: dict, read_headers: dict, transport: Transport):
        self.name, self.base, self.transport = name, base, transport
        self._write_headers, self._read_headers = write_headers, read_headers

    def _unwrap(self, data, what: str):
        if self.name == "runner":  # the runner's ApiResponse envelope
            if not isinstance(data, dict) or data.get("success") is not True or "data" not in data:
                raise PublishError(f"{what}: the runner's reply is not a successful ApiResponse "
                                   f"({(data or {}).get('error') if isinstance(data, dict) else 'not an object'})")
            return data["data"]
        return data

    def write(self, body: dict) -> str:
        url = f"{self.base}/plan-library/artifacts" if self.name == "runner" else f"{self.base}/api/v1/plan-library"
        _, _, raw = self.transport.request("POST", url, {**self._write_headers, "Content-Type": "application/json",
                                                         "Accept": "application/json"},
                                           json.dumps(body).encode("utf-8"))
        data = self._unwrap(_json(raw, "write"), "write")
        artifact = data.get("artifact") if isinstance(data, dict) else None
        artifact_id = artifact.get("id") if isinstance(artifact, dict) else None
        if not isinstance(artifact_id, str) or not artifact_id.strip():
            raise PublishError("write: the reply carries no artifact.id; the row may have been written")
        return artifact_id.strip()

    def rows_by_slug(self, slug: str) -> list[dict]:
        query = urllib.parse.urlencode({"kind": KIND, "slug": slug, "limit": 200})
        url = (f"{self.base}/plan-library/search?{query}" if self.name == "runner"
               else f"{self.base}/api/v1/plan-library?{query}")
        _, _, raw = self.transport.request("GET", url, {**self._read_headers, "Accept": "application/json"})
        data = self._unwrap(_json(raw, "by-slug read"), "by-slug read")
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise PublishError("by-slug read: the reply carries no items list")
        # A backend that ignores the slug filter returns an unfiltered page: match exactly here.
        return [r for r in items if isinstance(r, dict) and r.get("slug") == slug and r.get("kind") == KIND
                and r.get("source_repo") == SOURCE_REPO]

    def export(self, artifact_id: str) -> tuple[str | None, bytes]:
        quoted = urllib.parse.quote(artifact_id, safe="")
        url = (f"{self.base}/plan-library/artifacts/{quoted}/export" if self.name == "runner"
               else f"{self.base}/api/v1/plan-library/{quoted}/export")
        _, headers, raw = self.transport.request("GET", url, dict(self._read_headers))
        return headers.get("X-Content-Sha256"), raw


def read_back(door: Door, artifact_id: str, body: dict) -> str:
    """The served sha256 once every read-back check holds; PublishError naming the first that does not."""
    rows = door.rows_by_slug(body["slug"])
    if len(rows) != 1:
        raise PublishError(f"by-slug read: {len(rows)} rows hold ({KIND}, {body['slug']}, {SOURCE_REPO}), not 1")
    row = rows[0]
    if str(row.get("id")) != artifact_id:
        raise PublishError(f"by-slug read: the row is {row.get('id')}, not the {artifact_id} written")
    missing = [ref for ref in INTENT_REFS if ref not in (row.get("intent_refs") or [])]
    if missing:
        hint = " (the runner door forwards no intent_refs; publish through --door api)" if door.name == "runner" else ""
        raise PublishError(f"by-slug read: the row's intent_refs lack {missing}{hint}")
    served, raw = door.export(artifact_id)
    actual = hashlib.sha256(raw).hexdigest()
    if served != body["content_sha256"] or actual != body["content_sha256"]:
        raise PublishError(f"read-back sha256 {served} (bytes {actual}) differs from the body sent "
                           f"{body['content_sha256']}")
    return served


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("table_md", type=Path)
    ap.add_argument("--month", required=True)
    ap.add_argument("--door", choices=("api", "runner"), default="api")
    ap.add_argument("--api-base", default=DEFAULT_API)
    ap.add_argument("--bearer-file", type=Path, help="api door: header file with an `Authorization: Bearer` line")
    ap.add_argument("--jwt-file", type=Path, help=f"api door: a bare device JWT (default {DEFAULT_JWT_FILE})")
    ap.add_argument("--mcp-json", type=Path, help="runner door: this session's .mcp.json")
    ap.add_argument("--shim", type=Path, help="runner door: qontinui-claude-config scripts/coord-mcp-shim.py")
    ap.add_argument("--runner-base", help="runner door: override the base the shim's door url gives")
    ap.add_argument("--retry-budget", type=float, default=DEFAULT_RETRY_BUDGET,
                    help="seconds of waiting allowed for 502/503/504 retries across the run")
    ap.add_argument("--dry-run", action="store_true", help="print the payload and send nothing")
    args = ap.parse_args(argv)
    try:
        body = payload(page_body(args.table_md), args.month)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        ap.error(str(exc))
    if args.dry_run:
        print(json.dumps({k: v for k, v in body.items() if k != "body"}, indent=1))
        return 0
    if args.door == "runner" and not (args.mcp_json and args.shim):
        ap.error("--door runner needs --mcp-json and --shim")
    if args.door == "api" and args.bearer_file and args.jwt_file:
        ap.error("give --bearer-file or --jwt-file, not both")
    transport = Transport(args.retry_budget)
    try:
        if args.door == "api":
            token = (bearer_from_header_file(args.bearer_file) if args.bearer_file
                     else bearer_from_jwt_file(args.jwt_file or DEFAULT_JWT_FILE))
            preflight_device_jwt(token)
            auth = {"Authorization": f"Bearer {token}"}
            door = Door("api", checked_base(args.api_base), auth, auth, transport)
            artifact_id = door.write(body)
            served = read_back(door, artifact_id, body)
        else:
            with tempfile.TemporaryDirectory(prefix="publish-door-") as tmp:
                nonce, shim_base = stage_runner_nonce(args.mcp_json, args.shim, Path(tmp))
                base = checked_base(args.runner_base or shim_base, loopback_only=True)
                door = Door("runner", base, nonce, {}, transport)
                artifact_id = door.write(body)
            served = read_back(door, artifact_id, body)
    except PublishError as exc:
        print(f"publish: UNKNOWN — {exc}", file=sys.stderr)
        return 1
    note = f" retries={transport.retries}" if transport.retries else ""
    print(f"PUBLISHED {artifact_id} {body['slug']} sha256={served}{note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
