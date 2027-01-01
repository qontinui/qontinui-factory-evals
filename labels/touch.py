"""The operator-touch series: how often a human acted on the factory in one week, with the coverage of every source.

Plan 2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve, Phase 8 (report section 6.1
E3). It is a separate series beside the horizon table and NEVER a denominator.

    python -m labels.touch <snapshot_dir> --out <touch.json> --inputs-out <operator-inputs.json> --as-of <ISO>
        [--coord URL] [--operator-caught <file> | --operator-caught-unavailable <why>]
        [--prev-touch <file> | --prev-touch-unavailable <why>] [--github-login LOGIN] [--script-commit <sha>]

Credential: weekly/snapshot.py's Credential ($COORD_DEVICE_JWT, else ~/.qontinui/coord-device-jwt), sent only to
--coord over snapshot.py's Coord. The token must name the tenant $QONTINUI_TENANT_ID names (labels.owed's rule).
Nothing is written to GitHub. No coord read writes, except the prompt-document list: coord records one
coord.session_policy_reads row per call and seeds any built-in document the tenant lacks (ensure_prompt_document_seeds).

THE WEEK is [as_of - 7 days, as_of). Every source is UNKNOWN until it is read, and a source that could not be read is
reported `unread` with the reason, never as zero:

  operator_inputs   coord_query_operator_input_summary over the week (the served summary of coord.operator_inputs,
                    plan 2026-09-20-agents-sustained-per-operator-hour-needs-an-operator-touch-record). The headline.
                    Its answer is kept verbatim in --inputs-out (operator-inputs.json). Human inputs are the series;
                    unknown-actor inputs are published beside them and never added. Its own verdict (measured |
                    insufficient_coverage | could_not_look) and coverage block (emitting vs live devices,
                    first_input_at, unknown-actor share, operator-identity coverage, outbox_dropped) are carried as
                    served. Per shipped unit: the served distribution of human inputs over the covered shipped units.
  review_feed_undo  GET /coord/agent-prompt-documents: document heads stamped `operator:` (coord's operator_actor)
                    whose updated_at falls in the week. The review feed's Undo is an operator PATCH of the prior
                    version, so an undo lands as such a head. HEAD ONLY: an operator edit a later write overwrote,
                    inside or after the week, is not seen, so this counts at least the documents edited.
  agent_write_tier  the same read: each document's (agent_write_effective_tier, agent_write_source), compared with
                    the previous touch file's map. Tier writes are served on operator routes only, and coord names the
                    level that decided (operator = the document's own tier, operator_kind = its kind's, default = the
                    compiled-in answer). A change with `operator` on either side is one document action; a change
                    decided by `operator_kind` is one action per KIND, however many documents it moves; a change
                    between two `default` pairs is a coord deploy, not an operator action; a pair coord served without
                    its access fields (null) is UNKNOWN and not counted. WEEK-OVER-WEEK ONLY: two changes that cancel
                    inside one week are not seen; with no previous file the count is UNKNOWN.
  github            GET /users/<login>/events (gh api). The API serves 300 events at most (a 4th page of 100 answers
                    422 "pagination is limited for this resource", measured 2026-12-18) and 30 days at most
                    (docs.github.com/en/rest/activity/events). gh missing or hung is `unread`. The operator's login is
                    also the login the fleet's agents push and comment under, so EVERY event is unknown-actor: none is
                    counted as human. Events carrying an agent marker (a `Co-Authored-By: Claude` trailer, a
                    `Generated with [Claude Code]` body) are counted apart. covered_share is the part of the week the
                    events read reach back over (the
                    API pages by event id, so that is the created_at of the lowest id read).

The three cross-checks are never summed into the headline: coord already projects /admin/coord writes into
coord.operator_inputs as `admin_edit` inputs, so adding them would count one action twice.

VALIDATION (report section 6.1 E3; THRESHOLDS.toml touch_errors_reference, touch_errors_min_seen). Each row of the
frozen operator-caught list (ledgers/horizon/recall/operator-caught.json) is an error the operator caught between
the intervention's observed_at and the tip that recorded it, so the operator acted in that window. The summary is
read over [min(observed_at, tip_created_at), max(...) + 5 minutes] for each row: `seen` when it holds at least one
human input; `not_covered` when the window ends before the store's first input or no device emitted in it;
`not_seen` when devices emitted and no human input is there; `unread` when the read failed, coord could not look at
its store (coverage.store could_not_look), or it served no human count or no emitting-device count. Fewer than
touch_errors_min_seen `seen` rows: the series is labelled `floor`, unless the `unread` rows could still reach that
count, which leaves it `unvalidated`. No list to check against: `unvalidated`. The check is TENANT-WIDE: `seen` shows
the store recorded a human input in the window, not that it recorded the input that caught that error; a series label
is evidence the emitter ran then, and is published as no more.

Beside it, and never counted in `seen` or the label, each row's `session` is coord's answer about the row's own
claude_code_session_id, sent with the same read as the summary's `session_ids` filter (qontinui-coord#5270). Only
`recorded` is a recorded touch, and it shows that a human input named that session in the window, not that the input
was the correction. `unknown_only`, `none_recorded`, `unverifiable` and `session_unknown` are undecided, never an
absence: a window older than coord's session retention can read `unverifiable`, or `session_unknown` once the session
row is pruned. Two states are this script's own: `not_sent` (the row has no session id, one that is not a UUID, or no
readable window) and `unread` (the read failed, or its answer carries no readable state for the id sent).

NEVER A DENOMINATOR. The count of pending operator-audience questions (coord_pending_agent_questions audience
operator, its `total`; an absent total is UNKNOWN) is published beside the series, with the previous week's headline
and the change, because an absent operator and a capable factory both make the series fall.

OUTPUT: --inputs-out first, then --out (one JSON object naming --inputs-out's sha256), each written whole by rename: an
--out that exists names a whole pair.

EXIT: 0 written; 1 an input could not be read; 2 usage; 3 written, but no coord read was answered; 4 refused before
any read, nothing written (the device JWT does not name $QONTINUI_TENANT_ID's tenant, or that is unset).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
import uuid
from pathlib import Path
from typing import Callable

from labels import owed

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "horizon-touch/1"
INPUTS_SCHEMA = "horizon-operator-inputs/1"
WEEK = dt.timedelta(days=7)
# The summary rounds inputs to 60-second buckets (coord operator_inputs COORD_INPUT_BUCKET_SECS); a tip is written
# after the input that caused it. Five minutes past the tip covers the bucket and the write.
VALIDATION_SLACK = dt.timedelta(minutes=5)
GITHUB_PAGES = 3  # the events API serves at most 300 events: 3 pages of 100
GITHUB_EVENT_CAP = 300
GITHUB_MAX_AGE = dt.timedelta(days=30)  # docs.github.com/en/rest/activity/events, read 2026-12-18
SUMMARY_TOOL = "coord_query_operator_input_summary"
QUESTIONS_TOOL = "coord_pending_agent_questions"
DOCUMENTS_PATH = "/coord/agent-prompt-documents"
OPERATOR_PREFIX = "operator:"
AGENT_PREFIXES = ("session:", "device:", "agent:")
SYSTEM_PREFIXES = ("auto-publisher", "system:")
AGENT_MARKERS = re.compile(r"co-authored-by:\s*claude|generated with \[claude code\]|claude\.com/claude-code", re.I)
COVERAGE_KEYS = ("devices_with_live_sessions", "emitting_devices", "first_input_at", "unknown_actor_share",
                 "operator_identity_coverage", "session_unproven_share", "outbox_dropped")
# The answers coord's session filter serves (qontinui-coord#5270). Only `recorded` is a recorded touch.
SERVED_SESSION_STATES = ("recorded", "unknown_only", "none_recorded", "unverifiable", "session_unknown")
SESSION_STATES = (*SERVED_SESSION_STATES, "not_sent", "unread")  # the last two are this script's own
SESSION_KEYS = ("claude_code_session_id", "reason", "emitter", "coord_session_rows", "human_inputs_in_window",
                "unknown_inputs_in_window", "other_inputs_in_window", "inputs_in_window")

ts, iso, now_iso = owed.ts, owed.iso, owed.now_iso
Runner = Callable[[list[str]], "tuple[int, str, str]"]


class TouchError(Exception):
    """An input this script cannot read."""


def thresholds() -> tuple[int, int]:
    data = tomllib.loads((ROOT / "THRESHOLDS.toml").read_text(encoding="utf-8"))
    flat: dict = {}
    stack = [data]
    while stack:  # the two keys may sit in any table
        table = stack.pop()
        for k, v in table.items():
            (stack.append(v) if isinstance(v, dict) else flat.setdefault(k, v))
    return int(flat["touch_errors_reference"]), int(flat["touch_errors_min_seen"])


# --- coord reads -----------------------------------------------------------------------------------------------

class Reads:
    """Every coord read this run makes, each counted answered or failed (labels.owed's exit-3 rule)."""

    def __init__(self, coord, tenant: str | None):
        self.coord = coord
        self.tenant = tenant
        self.answered = 0
        self.failed: dict[str, int] = {}

    def _fail(self, door: str, why: str) -> tuple[None, str]:
        self.failed[door] = self.failed.get(door, 0) + 1
        return None, why

    def tool(self, name: str, args: dict) -> tuple[dict | None, str | None]:
        try:
            value, why = self.coord.tool(name, args)
        except Exception as exc:  # noqa: BLE001 - one unreadable source must not end the others
            return self._fail(name, f"reader raised {type(exc).__name__}")
        if value is None:
            return self._fail(name, f"read failed: {str(why)[:300]}")
        acting = (value.get("acting_tenant") or {}).get("tenant_id") if isinstance(value.get("acting_tenant"),
                                                                                    dict) else None
        if acting is not None and self.tenant is not None and acting != self.tenant:
            return self._fail(name, f"coord answered in tenant {acting}, not {self.tenant}")
        self.answered += 1
        return value, None

    def get(self, path: str) -> tuple[object, str | None]:
        try:
            status, doc = self.coord.get(path)
        except Exception as exc:  # noqa: BLE001
            return self._fail(path, f"reader raised {type(exc).__name__}")
        if status != 200:
            return self._fail(path, f"http {status}: {str(doc)[:300]}")
        self.answered += 1
        return doc, None


def summary(reads: Reads, since: dt.datetime, until: dt.datetime,
            session_id: str | None = None) -> tuple[dict | None, str | None]:
    args = {"since": iso(since), "until": iso(until)}
    if session_id is not None:
        args["session_ids"] = session_id
    return reads.tool(SUMMARY_TOOL, args)


def _coverage(answer: dict) -> dict:
    cov = answer.get("coverage") if isinstance(answer.get("coverage"), dict) else {}
    return {k: cov.get(k) for k in COVERAGE_KEYS}


def served_verdicts(answer: dict) -> dict:
    """The summary's three reads' verdicts and reasons, as served: this script decides none of them."""
    out = {}
    for read in ("inputs_per_shipped_unit", "touch_free_share", "agents_per_operator_active_hour"):
        part = answer.get(read) if isinstance(answer.get(read), dict) else {}
        out[read] = {"verdict": part.get("verdict"), "reason": part.get("reason")}
    return out


def operator_inputs_source(answer: dict | None, why: str | None) -> dict:
    """The headline source, as served: counts beside the verdicts, never a verdict re-derived here."""
    if answer is None:
        return {"state": "unread", "why": why}
    cov = answer.get("coverage") if isinstance(answer.get("coverage"), dict) else {}
    per_unit = answer.get("inputs_per_shipped_unit") if isinstance(answer.get("inputs_per_shipped_unit"), dict) else {}
    return {
        "state": "read",
        "human_inputs": cov.get("human_inputs_in_window"),
        "unknown_actor_inputs": cov.get("unknown_inputs_in_window"),
        "inputs": cov.get("inputs_in_window"),
        "verdicts": served_verdicts(answer),
        "coverage": _coverage(answer),
        "per_shipped_unit": {
            "human_inputs": per_unit.get("human_inputs"),
            "covered_units": per_unit.get("covered_units"),
            "shipped_units": per_unit.get("shipped_units"),
            "by_session_state": per_unit.get("human_inputs_by_session_state"),
            "verdict": per_unit.get("verdict"),
            "reason": per_unit.get("reason"),
        },
        "operator_active_hours": (answer.get("operator_active_time") or {}).get("operator_active_hours")
        if isinstance(answer.get("operator_active_time"), dict) else None,
    }


def pending_questions(reads: Reads) -> dict:
    value, why = reads.tool(QUESTIONS_TOOL, {"audience": "operator", "limit": 1})
    if value is None:
        return {"count": None, "why": why}
    if "total" not in value:  # coord omits total when it could not count: UNKNOWN, never an empty queue
        return {"count": None, "why": "coord served no total"}
    return {"count": value["total"], "why": None}


# --- the prompt-document heads ------------------------------------------------------------------------------------

def documents(reads: Reads) -> tuple[list[dict] | None, str | None, dict]:
    doc, why = reads.get(DOCUMENTS_PATH)
    if doc is None:
        return None, why, {}
    rows = doc.get("documents") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return None, "the answer carries no documents list", {}
    shown = {"count": doc.get("count"), "total": doc.get("total")}
    # coord's list route serves the whole corpus with total == the rows served; this guards a later paged route.
    if isinstance(doc.get("total"), int) and doc["total"] != len(rows):
        return None, f"the list is truncated: {len(rows)} of {doc['total']} documents served", shown
    return [r for r in rows if isinstance(r, dict) and r.get("kind") and r.get("name")], None, shown


def editor_class(updated_by: object) -> str:
    s = str(updated_by or "")
    if s.startswith(OPERATOR_PREFIX):
        return "operator"
    if s.startswith(AGENT_PREFIXES):
        return "agent"
    if s.startswith(SYSTEM_PREFIXES):
        return "system"
    return "unknown"


def review_feed_source(rows: list[dict] | None, why: str | None, since: dt.datetime, until: dt.datetime,
                       shown: dict) -> dict:
    if rows is None:
        return {"state": "unread", "why": why}
    edited = []
    editors: dict[str, int] = {}
    for r in rows:
        cls = editor_class(r.get("updated_by"))
        editors[cls] = editors.get(cls, 0) + 1
        when = ts(r.get("updated_at"))
        if cls == "operator" and when is not None and since <= when < until:
            edited.append({"document": f"{r['kind']}/{r['name']}", "updated_at": r.get("updated_at"),
                           "current_version": r.get("current_version")})
    edited.sort(key=lambda e: e["document"])
    return {"state": "read", "operator_edited_heads": len(edited), "documents": edited,
            "heads_by_editor": dict(sorted(editors.items())), "documents_read": len(rows), "list": shown,
            "coverage": "head only: an operator edit a later write overwrote is not seen; a floor"}


def tier_map(rows: list[dict]) -> dict[str, list]:
    return {f"{r['kind']}/{r['name']}": [r.get("agent_write_effective_tier"), r.get("agent_write_source")]
            for r in rows}


TIER_SOURCES = ("operator", "operator_kind", "default")  # coord prompt_documents effective_agent_write


def tier_action(doc: str, before: list, after: list) -> tuple[str, str]:
    """(class, key) of one changed pair: ("unknown", doc) when either side lacks a field, ("document", doc) when the
    document's own tier decided either side, ("kind", <kind>) when only the kind's did, ("default", doc) when the
    compiled-in answer decided both (a coord deploy moved it)."""
    if len(before) != 2 or len(after) != 2 or None in before or None in after:
        return "unknown", doc
    sources = [str(before[1]), str(after[1])]
    if any(x not in TIER_SOURCES for x in sources):  # a source coord does not serve today decides nothing here
        return "unknown", doc
    if "operator" in sources:
        return "document", doc
    if "operator_kind" in sources:
        return "kind", doc.split("/", 1)[0]
    return "default", doc


def tier_source(rows: list[dict] | None, why: str | None, prev: dict | None, prev_why: str | None) -> dict:
    if rows is None:
        return {"state": "unread", "why": why, "changes": None, "tiers": None}
    tiers = tier_map(rows)
    base = None
    if isinstance(prev, dict):
        candidate = ((prev.get("sources") or {}).get("agent_write_tier") or {}).get("tiers")
        if isinstance(candidate, dict):
            base = candidate
    if base is None:
        return {"state": "read", "changes": None, "changed": [], "tiers": tiers, "baseline": None,
                "why": prev_why or "the previous touch file carries no tier map",
                "coverage": "week-over-week: with no earlier map the changes are UNKNOWN"}
    changed = []
    by_class: dict[str, set] = {"document": set(), "kind": set(), "default": set(), "unknown": set()}
    for d, t in sorted(tiers.items()):
        if d not in base:
            continue
        before = base[d] if isinstance(base[d], list) else [None, None]
        if list(before) == list(t) and None not in t:
            continue
        cls, key = tier_action(d, list(before), list(t))
        by_class[cls].add(key)
        changed.append({"document": d, "from": base[d], "to": t, "action": cls})
    unreadable = sum(1 for t in tiers.values() if None in t)
    if tiers and unreadable == len(tiers):
        return {"state": "unread", "changes": None, "tiers": tiers, "baseline": prev.get("date"),
                "why": "coord served no access fields on any document this week"}
    # An unknown pair may hide a write, so the count is UNKNOWN, never the count of the pairs that were read.
    counted = len(by_class["document"]) + len(by_class["kind"])
    return {"state": "read", "changes": None if by_class["unknown"] else counted, "changes_read": counted,
            "document_actions": len(by_class["document"]), "kind_actions": sorted(by_class["kind"]),
            "default_moves": len(by_class["default"]), "unknown_pairs": len(by_class["unknown"]),
            "unreadable_pairs_this_week": unreadable, "changed": changed, "tiers": tiers,
            "baseline": prev.get("date") if isinstance(prev, dict) else None,
            "added": sorted(set(tiers) - set(base)), "removed": sorted(set(base) - set(tiers)),
            "coverage": "week-over-week operator tier writes: one per document whose own tier decided either "
                        "side, one per kind whose tier did; compiled-default moves and pairs served without "
                        "access fields are not counted, and changes that cancel inside one week are not seen; "
                        "a floor"}


# --- GitHub ---------------------------------------------------------------------------------------------------

GH_TIMEOUT_SECS = 120


def gh_runner(argv: list[str]) -> tuple[int, str, str]:
    """Run gh without this process's coord bearer (gh needs none of it). A gh that is missing or hangs is a failed
    read (exit 127 / 124 with the reason), never an exception: one unreadable cross-check must not end the series."""
    env = {k: v for k, v in os.environ.items() if k != "COORD_DEVICE_JWT"}
    try:
        p = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=GH_TIMEOUT_SECS, env=env)
    except subprocess.TimeoutExpired:
        return 124, "", f"{argv[0]} did not answer in {GH_TIMEOUT_SECS}s"
    except OSError as exc:
        return 127, "", f"{argv[0]} could not be run ({type(exc).__name__})"
    return p.returncode, p.stdout, p.stderr


def github_login(run: Runner) -> tuple[str | None, str]:
    rc, out, err = run(["gh", "api", "user", "--jq", ".login"])
    login = out.strip()
    if rc != 0 or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
        return None, f"gh api user failed (exit {rc}): {err.strip()[:200]}"
    return login, "gh api user (the login the evaluating box's gh token belongs to)"


def agent_marked(event: dict) -> bool:
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    texts = [c.get("message", "") for c in payload.get("commits") or [] if isinstance(c, dict)]
    for key in ("pull_request", "comment", "review", "issue"):
        part = payload.get(key)
        if isinstance(part, dict):
            texts.append(str(part.get("body") or ""))
    return any(AGENT_MARKERS.search(t) for t in texts if t)


def github_source(login: str | None, login_source: str, since: dt.datetime, until: dt.datetime,
                  run: Runner) -> dict:
    if login is None:
        return {"state": "unread", "why": login_source}
    events: list[dict] = []
    short: str | None = None  # why the read stopped before the API's own end
    for page in range(1, GITHUB_PAGES + 1):
        rc, out, err = run(["gh", "api", f"/users/{login}/events?per_page=100&page={page}"])
        if rc != 0:
            if not events:
                return {"state": "unread", "login": login,
                        "why": f"gh api events failed (exit {rc}): {err.strip()[:200]}"}
            short = f"page {page} failed (exit {rc}); the pages before it stand"
            break
        try:
            batch = json.loads(out or "[]")
        except ValueError:
            return {"state": "unread", "login": login, "why": f"page {page} of the events did not parse"}
        if not isinstance(batch, list) or not batch:
            break
        events += [e for e in batch if isinstance(e, dict)]
    times = [t for t in (ts(e.get("created_at")) for e in events) if t is not None]
    capped = len(events) >= GITHUB_EVENT_CAP
    # The API serves 300 events or 30 days, whichever ends first, paged by event id (its ingestion order), not by
    # created_at: a straggler created long ago can sit among the newest ids. So a read cut short (by the cap or by
    # a failed page) reaches back to the created_at of its LOWEST-id event, and a whole read to 30 days before the READ (not before the week's end).
    ids = [(int(e["id"]), t) for e in events if str(e.get("id", "")).isdigit() and (t := ts(e.get("created_at")))]
    if (capped or short) and not ids and times:
        short = (short or "") + "; no event carries a numeric id, so the oldest created_at bounds the reach"
    reach = (min(ids)[1] if ids else min(times)) if (capped or short) and times else dt.datetime.now(dt.timezone.utc) - GITHUB_MAX_AGE
    span = (until - since).total_seconds()
    covered = max(0.0, min(1.0, (until - max(since, reach)).total_seconds() / span)) if span > 0 else 0.0
    inside = [e for e in events if (t := ts(e.get("created_at"))) is not None and since <= t < until]
    by_type: dict[str, int] = {}
    for e in inside:
        by_type[str(e.get("type"))] = by_type.get(str(e.get("type")), 0) + 1
    marked = sum(1 for e in inside if agent_marked(e))
    return {"state": "read", "login": login, "login_source": login_source, "events_read": len(events),
            "cap_reached": capped, "cut_short": short, "reaches_back_to": iso(reach), "covered_share": round(covered, 4),
            "in_window": len(inside), "by_type": dict(sorted(by_type.items())), "agent_marked": marked,
            "unmarked": len(inside) - marked,
            "attribution": "unknown: the fleet's agents act under this login, so no event is counted as human"}


# --- validation -------------------------------------------------------------------------------------------------

def read_operator_caught(path: Path) -> list[dict]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TouchError(f"{path} could not be read ({type(exc).__name__})") from None
    rows = doc.get("rows") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        raise TouchError(f"{path} carries no rows list")
    return [r for r in rows if isinstance(r, dict)]


def validation_window(row: dict) -> tuple[dt.datetime, dt.datetime] | None:
    a, b = ts(row.get("observed_at")), ts(row.get("tip_created_at"))
    if a is None or b is None:
        return None
    return min(a, b), max(a, b) + VALIDATION_SLACK


def _uuid(value: object) -> str | None:
    """The canonical (lower-case) form of a UUID string, or None."""
    try:
        return str(uuid.UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def session_to_send(row: dict) -> tuple[str | None, str | None]:
    """(the row's harness session id, None), or (None, why it is not sent). coord refuses the whole call for an id
    that is not a UUID, which would cost the row its tenant-wide answer too."""
    raw = row.get("claude_code_session_id")
    if not raw:
        return None, "the row carries no claude_code_session_id"
    sent = _uuid(raw)
    return (sent, None) if sent is not None else (None, "the row's claude_code_session_id is not a UUID")


def session_answer(sent: str, answer: dict | None, why: str | None) -> dict:
    """coord's answer about one session, as served, or `unread` with the reason. No state is turned into another."""
    if answer is None:
        return {"state": "unread", "why": why}
    block = answer.get("session_filter")
    if not isinstance(block, dict):
        return {"state": "unread", "why": "coord served no session_filter block"}
    entries = block.get("sessions")
    if not isinstance(entries, list):
        looked = block.get("verdict") != "could_not_look"
        return {"state": "unread", "why": "the session_filter block carries no sessions list" if looked else
                f"coord could not look: {block.get('reason')}"}
    entry = next((e for e in entries if isinstance(e, dict) and _uuid(e.get("claude_code_session_id")) == sent), None)
    if entry is None:
        return {"state": "unread", "why": "coord's answer does not name the session sent"}
    if entry.get("state") not in SERVED_SESSION_STATES:
        return {"state": "unread", "why": "coord served a state this script does not know",
                "served_state": entry.get("state")}
    return {"state": entry["state"], **{k: entry.get(k) for k in SESSION_KEYS}}


def check_row(reads: Reads, row: dict) -> dict:
    out = {"intervention_id": row.get("intervention_id"), "observed_at": row.get("observed_at"),
           "tip_created_at": row.get("tip_created_at")}
    window = validation_window(row)
    sent, not_sent = session_to_send(row)
    held = {"claude_code_session_id": row.get("claude_code_session_id")}
    if sent is None or window is None:
        out["session"] = {**held, "state": "not_sent", "why": not_sent or "no window to read"}
    if window is None:
        return {**out, "state": "unread", "why": "the row carries no readable observed_at and tip_created_at"}
    since, until = window
    out["window"] = {"since": iso(since), "until": iso(until)}
    answer, why = summary(reads, since, until, sent)
    if sent is not None:
        out["session"] = {**held, **session_answer(sent, answer, why)}
    if answer is None:
        return {**out, "state": "unread", "why": why}
    cov = answer.get("coverage") if isinstance(answer.get("coverage"), dict) else {}
    human, emitting = cov.get("human_inputs_in_window"), cov.get("emitting_devices")
    first = ts(cov.get("first_input_at"))
    out.update(human_inputs=human, inputs=cov.get("inputs_in_window"), emitting_devices=emitting,
               devices_with_live_sessions=cov.get("devices_with_live_sessions"), first_input_at=cov.get("first_input_at"))
    if isinstance(human, int) and human > 0:
        return {**out, "state": "seen"}
    if cov.get("store") == "could_not_look":
        return {**out, "state": "unread", "why": "coord could not look at coord.operator_inputs for the window"}
    if not isinstance(human, int):
        return {**out, "state": "unread", "why": "the summary served no human_inputs_in_window"}
    if first is None or until <= first:
        return {**out, "state": "not_covered", "why": "the window ends before coord.operator_inputs holds its first input"}
    if not isinstance(emitting, int):
        return {**out, "state": "unread", "why": "the summary served no emitting-device count for the window"}
    if emitting == 0:
        return {**out, "state": "not_covered", "why": "no device emitted operator inputs in the window"}
    return {**out, "state": "not_seen"}


def validate(reads: Reads, rows: list[dict] | None, unavailable: str | None) -> dict:
    reference, min_seen = thresholds()
    if rows is None:
        return {"state": "unvalidated", "why": unavailable, "reference": reference, "min_seen": min_seen,
                "seen": None, "session_states": None, "rows": []}
    checked = [check_row(reads, r) for r in rows]
    counts = {k: sum(1 for c in checked if c["state"] == k) for k in ("seen", "not_seen", "not_covered", "unread")}
    sessions = {k: sum(1 for c in checked if c["session"]["state"] == k) for k in SESSION_STATES}
    return {"state": "checked", "reference": reference, "min_seen": min_seen, "rows_checked": len(checked),
            "reference_matches": len(checked) == reference, **counts, "session_states": sessions,
            "rows": checked,
            "falsifier": f"fewer than {min_seen} of {reference} seen: the series is a floor",
            "scope": "tenant-wide: a row is seen when coord.operator_inputs holds any human input in its window, "
                     "which shows the emitter ran then, not that it recorded the input that caught the error. Beside "
                     "it, and never counted in seen or the label, each row's session is coord's answer about the "
                     "row's own claude_code_session_id: only recorded is a recorded touch, and it shows that a human "
                     "input named that session in the window, not that the input was the correction. Every other "
                     "state is undecided, never an absence; a window older than coord's session retention can read "
                     "unverifiable or session_unknown"}


def label_of(validation: dict) -> str:
    """floor only when the unread rows could not lift the count to min_seen: an unknown row is never a miss."""
    if validation["state"] != "checked":
        return "unvalidated"
    seen, unread, min_seen = validation["seen"], validation["unread"], validation["min_seen"]
    if seen >= min_seen:
        return "series"
    return "unvalidated" if seen + unread >= min_seen else "floor"


# --- the run ---------------------------------------------------------------------------------------------------

def read_prev(path: Path | None) -> tuple[dict | None, str | None]:
    if path is None:
        return None, None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"the previous touch file {path.name} could not be read ({type(exc).__name__})"
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return None, f"the previous touch file {path.name} is not {SCHEMA}"
    return doc, None


def trend(headline: object, prev: dict | None, prev_why: str | None, questions: dict) -> dict:
    before = (((prev or {}).get("sources") or {}).get("operator_inputs") or {}).get("human_inputs")
    known = isinstance(headline, int) and isinstance(before, int)
    return {"previous_date": (prev or {}).get("date"), "previous_human_inputs": before,
            "change": headline - before if known else None, "fall": (headline < before) if known else None,
            "previous_why": prev_why if prev is None else None,
            "pending_operator_questions": questions["count"], "pending_operator_questions_why": questions["why"],
            "reading": "never a denominator: a fall is read beside the pending operator questions, because an "
                       "absent operator and a capable factory both make the series fall"}


def write_whole(path: Path, doc: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(doc, sort_keys=True, ensure_ascii=True, indent=1) + "\n").encode("ascii")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return hashlib.sha256(data).hexdigest()


def run(snapshot: Path, out: Path, inputs_out: Path, as_of: dt.datetime, coord, *, coord_url: str,
        coord_build: object, tenant: str | None, script_commit: str | None, caught: list[dict] | None,
        caught_why: str | None, prev: dict | None, prev_why: str | None, login: str | None, login_source: str,
        gh: Runner) -> int:
    manifest = snapshot / "manifest.json"
    if not manifest.is_file():
        raise TouchError(f"{snapshot} holds no manifest.json")
    since, until = as_of - WEEK, as_of
    reads = Reads(coord, tenant)
    answer, why = summary(reads, since, until)
    inputs_doc = {"schema": INPUTS_SCHEMA, "read_at": now_iso(), "coord": coord_url, "tenant_id": tenant,
                  "window": {"since": iso(since), "until": iso(until)}, "state": "unread" if answer is None else "read",
                  "why": why, "answer": answer}
    rows, doc_why, shown = documents(reads)
    source = operator_inputs_source(answer, why)
    validation = validate(reads, caught, caught_why)
    questions = pending_questions(reads)
    doc = {
        "schema": SCHEMA, "date": snapshot.name, "as_of": iso(as_of), "window": inputs_doc["window"],
        "coord": coord_url, "coord_build": coord_build, "tenant_id": tenant, "script_commit": script_commit,
        "snapshot_manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "label": label_of(validation),
        "headline": {"human_inputs": source.get("human_inputs"), "source": "operator_inputs",
                     "unknown_actor_inputs": source.get("unknown_actor_inputs"),
                     "emitting_devices": (source.get("coverage") or {}).get("emitting_devices"),
                     "devices_with_live_sessions": (source.get("coverage") or {}).get("devices_with_live_sessions"),
                     "verdicts": source.get("verdicts")},
        "sources": {
            "operator_inputs": source,
            "review_feed_undo": review_feed_source(rows, doc_why, since, until, shown),
            "agent_write_tier": tier_source(rows, doc_why, prev, prev_why),
            "github": github_source(login, login_source, since, until, gh),
        },
        "cross_checks": "review_feed_undo, agent_write_tier and github are never added to the headline: coord "
                        "projects /admin/coord writes into operator_inputs as admin_edit inputs already",
        "validation": validation,
        "trend": trend(source.get("human_inputs"), prev, prev_why, questions),
        "reads": {"answered": reads.answered, "failed": dict(sorted(reads.failed.items()))},
        "finished_at": now_iso(),
    }
    doc["operator_inputs_file"] = inputs_out.name
    doc["operator_inputs_sha256"] = write_whole(inputs_out, inputs_doc)
    write_whole(out, doc)
    v = doc["validation"]
    h = doc["headline"]
    print(f"touch: {doc['label']}; human inputs {h['human_inputs']} (emitting devices {h['emitting_devices']} of "
          f"{h['devices_with_live_sessions']}); "
          f"validation {v.get('seen')}/{v['reference']} seen ({v.get('unread')} unread); {reads.answered} reads answered, "
          f"{sum(reads.failed.values())} failed")
    return 3 if not reads.answered else 0


def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot_dir")
    ap.add_argument("--out", required=True, help="the week's series file (touch/<date>.json)")
    ap.add_argument("--inputs-out", required=True, help="the served summary, verbatim (operator-inputs.json)")
    ap.add_argument("--as-of", required=True, help="ISO-8601 time with a zone: the week ends here")
    ap.add_argument("--coord", default=None, help=f"coord base (default $COORD_HTTP_URL, else {owed.DEFAULT_COORD})")
    oc = ap.add_mutually_exclusive_group()
    oc.add_argument("--operator-caught", default=None, help="the frozen operator-caught.json")
    oc.add_argument("--operator-caught-unavailable", default=None, help="why there is no list to validate against")
    pv = ap.add_mutually_exclusive_group()
    pv.add_argument("--prev-touch", default=None, help="the newest touch file published before this week")
    pv.add_argument("--prev-touch-unavailable", default=None, help="why there is none")
    ap.add_argument("--github-login", default=None, help="the operator's GitHub login (default: gh api user)")
    ap.add_argument("--script-commit", default=None, help="this repository's commit (default: its HEAD)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None, coord=None, cred=None, gh: Runner | None = None) -> int:
    args = parse(argv)
    as_of = ts(args.as_of)
    if as_of is None:
        print(f"touch: --as-of {args.as_of!r} is not an ISO-8601 time with a zone", file=sys.stderr)
        return 2
    url = (args.coord or os.environ.get("COORD_HTTP_URL") or owed.DEFAULT_COORD).rstrip("/")
    if not owed.coord_url_ok(url):
        print(f"touch: --coord {url!r} is not https://host[:port] or loopback http", file=sys.stderr)
        return 2
    gh = gh or gh_runner
    try:
        caught = read_operator_caught(Path(args.operator_caught)) if args.operator_caught else None
        caught_why = None if caught is not None else (args.operator_caught_unavailable or "no --operator-caught")
        prev, prev_why = read_prev(Path(args.prev_touch)) if args.prev_touch else \
            (None, args.prev_touch_unavailable or "no --prev-touch")
        snap = owed._load_snapshot() if cred is None or coord is None else None
        if cred is None:
            cred = snap.Credential()
        tenant, refusal = owed.credential_tenant(cred)
        if refusal is not None:
            print(f"touch: REFUSED -- {refusal}; nothing written", file=sys.stderr)
            return 4
        if coord is None:
            coord = snap.Coord(cred, url)
        login, login_source = (args.github_login, "--github-login") if args.github_login else github_login(gh)
        return run(Path(args.snapshot_dir), Path(args.out), Path(args.inputs_out), as_of, coord, coord_url=url,
                   coord_build=owed.coord_build(coord), tenant=tenant,
                   script_commit=args.script_commit or owed.head_commit(), caught=caught, caught_why=caught_why,
                   prev=prev, prev_why=prev_why, login=login, login_source=login_source, gh=gh)
    except TouchError as exc:
        print(f"touch: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
