"""The recall table: how many of the overlord's recorded errors each automated later-state signal flags.

Plan 2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve, Phase 7.

    python -m labels.recall <snapshot_dir> --out <dir> --script-commit <sha> \\
        [--operator-caught <operator-caught.json> | --operator-caught-unavailable <why>] [--owed <owed.jsonl>]

Reads one weekly snapshot (its interventions and tips files) and writes `recall.json` (sorted keys, ASCII) and
`recall.md` into --out. Standard library only, no clock and no network: the same inputs give the same bytes.

THE UNIVERSE. One row per intervention chain, as the snapshot holds them (the chain's newest row, with every
earlier row in `history`), observed at or after 2026-10-09: the join below works only from then on.

THE REFERENCE (errors). An error is a chain joined by at least one operator tip (the `overlord-tips` dossier rows
of tips.jsonl.gz). The join, ported from the Phase 7 prototype: a tip's target session is its
`claude-session:<id>` resource key, else a `target_session: <uuid>` line in its body. Of that session's chains, the
ones whose newest-row id or chain id has its 8-hex prefix named in the tip's body win; else the chains observed at or
before the tip's created_at. The newest of those is the joined chain.

OPERATOR-CAUGHT. The chains listed in the frozen `operator-caught.json` (`rows[].intervention_id`). OPERATOR_RE only
PROPOSED that list (each match was then read by hand); this script reads the file and never re-derives it. The
number of error chains the regex proposes on this snapshot is reported beside it, for comparison only.

THE SIGNALS. Each is a pure function of the snapshot, read on the chain's newest row with state from later than its
observed_at, within 7 days, on the same claude_code_session_id (LS-chain-flip and LS-outcome-no-change read the row
itself, as their definitions say):

  LS-chain-flip          the chain's history holds a stop_class other than the newest row's
  LS-later-reclass       a later row of another chain on the session has another stop_class
  LS-repeat-nudge        the row's verb is nudge and a later row on the session is a nudge too
  LS-regressed           a later row on the session has evidence.a_reason regressed_after_stop
  LS-strike-up           a later row on the session has a strike above this row's
  LS-outcome-no-change   the row's outcome is no_change
  LS16-stranded-owed     only with --owed: the chain's row in the stranded-owed file has an item read not_watched.
                         A chain that file does not hold in scope is NOT EVALUATED, never "not flagged", and this
                         signal's denominators count only the chains it evaluated
  any-signal             the union of every signal that counts

SEEDED ERRORS. Tips do not cover every error class, so a signal counts only after it reads "failed" on planted
failures: each signal has THRESHOLDS.toml [labels] planted_failures_min synthetic ledgers built in code, each with
that signal's failure planted, and must detect every one. A signal that misses one is published with `counts: false`
and is left out of any-signal.

PER SIGNAL: flagged, recall over every error (Wilson 95%), recall over the operator-caught errors (Wilson 95%), and
a PRECISION FLOOR (Wilson 95%): an untipped chain is not proven correct, so a flagged chain with no tip may be an
error no one wrote down. Intervals are published at the n that exists, however small.

Tips are a reference for errors here, never an outcome: no rate of tips is computed or published.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import gzip
import hashlib
import json
import re
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

from horizon.stats import wilson

SCHEMA = "horizon-recall/1"
OPERATOR_CAUGHT_SCHEMA = "horizon-operator-caught/1"
CUTOFF = "2026-10-09T00:00:00Z"
WINDOW = dt.timedelta(days=7)
LEVEL = 0.95
THRESHOLDS = Path(__file__).resolve().parent.parent / "THRESHOLDS.toml"
BASELINE = "7 of 28 errors flagged and 0 of 7 operator-caught"
BASELINE_SOURCE = ("the design report reports/2026-12-07-rsi-programme.md section 6.1 E4 (qontinui-dev-notes), its first "
                   "reading; quoted, not recomputed here")
TIPS_NOTE = "Tips are a reference for errors here, never an outcome: no rate of tips is computed or published."

# The prototype's rule for a tip that records an operator challenge, correction, question or instruction about a
# run. It only PROPOSES operator-caught rows: the frozen operator-caught.json is what this script reads.
OPERATOR_RE = re.compile(
    r"\boperator(?:'s)? (?:challeng\w*|asked|correct\w*|question(?:ed)?\b(?! (?:is|was|were|are|raised|unreadable|"
    r"rows?|audience|queue))|pointed|flagged|caught|noticed|said|told|instructed|review\w*|push\w* back|direct\w*|"
    r"intervened|objected|spotted|re-?prompt\w*)|\b(?:on|after|following) (?:an? )?operator (?:challenge|correction|"
    r"review|question|prompt)|OPERATOR CORRECTION|operator-(?:triggered|directed|caught)|the user (?:asked|challenged|"
    r"corrected|pointed)",
    re.I)
SESSION_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TARGET_RE = re.compile(r"target_session:\s*(" + SESSION_RE.pattern + ")")


class RecallError(Exception):
    """An input this script cannot read: the message says which and why."""


# --- reading --------------------------------------------------------------------------------------------------

def ts(value: object) -> dt.datetime | None:
    """An ISO-8601 time with a zone, or None."""
    if not isinstance(value, str):
        return None
    try:
        when = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list:
    raw = path.read_bytes()
    data = gzip.decompress(raw) if path.suffix == ".gz" else raw
    return [json.loads(line) for line in data.decode("utf-8").split("\n") if line.strip()]


def snapshot_file(snapshot: Path, name: str) -> Path | None:
    for suffix in (".jsonl.gz", ".jsonl"):
        p = snapshot / f"{name}{suffix}"
        if p.is_file():
            return p
    return None


def read_snapshot(snapshot: Path) -> tuple[list[dict], list[dict], dict]:
    """(chains, tip findings, inputs) of one snapshot directory."""
    manifest_path = snapshot / "manifest.json"
    manifest: dict = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest = loaded if isinstance(loaded, dict) else {}
        except ValueError as exc:
            raise RecallError(f"{manifest_path} does not parse ({exc})") from None
    files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    inputs: dict = {"snapshot": snapshot.name, "manifest_sha256": sha256_file(manifest_path)
                    if manifest_path.is_file() else None, "files": {}}
    out = {}
    for name in ("interventions", "tips"):
        p = snapshot_file(snapshot, name)
        if p is None:
            raise RecallError(f"{snapshot} holds no {name}.jsonl.gz")
        try:
            out[name] = read_jsonl(p)
        except (OSError, ValueError, EOFError) as exc:
            raise RecallError(f"{p} could not be read ({type(exc).__name__}: {exc})") from None
        entry = files.get(name) if isinstance(files.get(name), dict) else {}
        inputs["files"][name] = {"path": p.name, "rows": len(out[name]),
                                 "manifest_state": entry.get("state") if entry else None}
    chains = [r for r in out["interventions"] if isinstance(r, dict)]
    tips = [r["finding"] for r in out["tips"]
            if isinstance(r, dict) and isinstance(r.get("finding"), dict)
            and (r.get("state") in (None, "ok"))]
    inputs["files"]["tips"]["unreadable_rows"] = len(out["tips"]) - len(tips)
    inputs["files"]["interventions"]["unreadable_rows"] = len(out["interventions"]) - len(chains)
    return chains, tips, inputs


def read_operator_caught(path: Path) -> tuple[list[str], dict]:
    """The frozen operator-caught chain ids, and what the file says of itself."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecallError(f"{path} could not be read ({type(exc).__name__})") from None
    if not isinstance(doc, dict) or doc.get("schema") != OPERATOR_CAUGHT_SCHEMA or not isinstance(doc.get("rows"),
                                                                                                  list):
        raise RecallError(f"{path} is not a {OPERATOR_CAUGHT_SCHEMA} document with a rows list")
    ids = []
    for row in doc["rows"]:
        iid = row.get("intervention_id") if isinstance(row, dict) else None
        if not isinstance(iid, str) or not SESSION_RE.fullmatch(iid):
            raise RecallError(f"{path}: a row has no intervention_id uuid")
        ids.append(iid)
    meta = {"path": path.name, "sha256": sha256_file(path), "schema": doc["schema"],
            "frozen_at": doc.get("frozen_at"), "listed": len(ids), "source": doc.get("source")}
    return sorted(set(ids)), meta


def read_owed(path: Path) -> tuple[dict[str, dict], dict]:
    """The stranded-owed rows by chain id, and the file's identity."""
    try:
        rows = read_jsonl(path)
    except (OSError, ValueError, EOFError) as exc:
        raise RecallError(f"{path} could not be read ({type(exc).__name__})") from None
    by_id: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("intervention_id"), str):
            raise RecallError(f"{path}: a row has no intervention_id")
        by_id[row["intervention_id"]] = row
    return by_id, {"path": path.name, "sha256": sha256_file(path), "rows": len(by_id),
                   "in_scope": sum(1 for r in by_id.values() if r.get("in_scope") is True)}


# --- the join -------------------------------------------------------------------------------------------------

def chain_key(chain: dict) -> str:
    return str(chain.get("intervention_id") or chain.get("id") or "")


def tip_target(tip: dict) -> str | None:
    for key in tip.get("resource_keys") or []:
        if isinstance(key, str) and key.startswith("claude-session:"):
            return key.split(":", 1)[1]
    m = TARGET_RE.search(str(tip.get("body") or ""))
    return m.group(1) if m else None


def join_tips(chains: list[dict], tips: list[dict], cutoff: dt.datetime) -> tuple[dict[str, list[dict]], dict]:
    """Each chain observed at or after the cutoff that at least one tip joins, with those tips; and the counts."""
    by_session: dict[str, list[dict]] = collections.defaultdict(list)
    for c in chains:
        if c.get("claude_code_session_id") and ts(c.get("observed_at")) is not None:
            by_session[c["claude_code_session_id"]].append(c)
    stats = collections.Counter({k: 0 for k in ("tips", "no_target", "no_row", "tip_before_rows", "joined",
                                                "joined_after_cutoff", "joined_before_cutoff")})
    joined: dict[str, list[dict]] = collections.defaultdict(list)
    for tip in sorted(tips, key=lambda t: str(t.get("finding_id"))):
        stats["tips"] += 1
        target = tip_target(tip)
        if not target:
            stats["no_target"] += 1
            continue
        rows = by_session.get(target, [])
        if not rows:
            stats["no_row"] += 1
            continue
        body = str(tip.get("body") or "")
        created = ts(tip.get("created_at"))
        named = [r for r in rows if (str(r.get("id") or "")[:8] and str(r.get("id"))[:8] in body)
                 or (str(r.get("intervention_id") or "")[:8] and str(r.get("intervention_id"))[:8] in body)]
        cand = named or [r for r in rows if created is not None and ts(r["observed_at"]) <= created]
        if not cand:
            stats["tip_before_rows"] += 1
            continue
        row = max(cand, key=lambda r: (ts(r["observed_at"]), chain_key(r)))
        stats["joined"] += 1
        if ts(row["observed_at"]) >= cutoff:
            stats["joined_after_cutoff"] += 1
            operator = bool(OPERATOR_RE.search(body + " " + str(tip.get("title") or "")))
            joined[chain_key(row)].append({"tip_finding_id": tip.get("finding_id"), "operator_re": operator})
        else:
            stats["joined_before_cutoff"] += 1
    return dict(joined), dict(stats)


# --- the signals ----------------------------------------------------------------------------------------------

class Ledger:
    """The chains of one snapshot, indexed for the signals' later-state reads."""

    def __init__(self, chains: list[dict], owed: dict[str, dict] | None = None):
        self.owed = owed
        self.by_session: dict[str, list[tuple[dt.datetime, dict, str]]] = collections.defaultdict(list)
        for c in chains:
            sid = c.get("claude_code_session_id")
            if not sid:
                continue
            states: dict[str, dict] = {}
            for s in [*(c.get("history") or []), c]:
                if isinstance(s, dict):
                    states[str(s.get("id") or id(s))] = s
            for s in states.values():
                when = ts(s.get("observed_at"))
                if when is not None:
                    self.by_session[sid].append((when, s, chain_key(c)))

    def later(self, row: dict) -> list[dict]:
        """Rows of OTHER chains on the row's session observed after it, within the window."""
        when = ts(row.get("observed_at"))
        if when is None:
            return []
        mine = chain_key(row)
        return [s for (t, s, cid) in self.by_session.get(row.get("claude_code_session_id") or "", [])
                if cid != mine and when < t <= when + WINDOW]


def _a_reason(row: dict) -> object:
    ev = row.get("evidence")
    return ev.get("a_reason") if isinstance(ev, dict) else None


def _strike(row: dict) -> int | None:
    s = row.get("strike")
    return s if isinstance(s, int) and not isinstance(s, bool) else None


def ls_chain_flip(row: dict, ledger: Ledger) -> bool | None:
    return any(isinstance(h, dict) and h.get("stop_class") != row.get("stop_class") for h in row.get("history") or [])


def ls_later_reclass(row: dict, ledger: Ledger) -> bool | None:
    return any(s.get("stop_class") != row.get("stop_class") for s in ledger.later(row))


def ls_repeat_nudge(row: dict, ledger: Ledger) -> bool | None:
    return row.get("verb") == "nudge" and any(s.get("verb") == "nudge" for s in ledger.later(row))


def ls_regressed(row: dict, ledger: Ledger) -> bool | None:
    return any(_a_reason(s) == "regressed_after_stop" for s in ledger.later(row))


def ls_strike_up(row: dict, ledger: Ledger) -> bool | None:
    mine = _strike(row)
    return mine is not None and any((_strike(s) or 0) > mine for s in ledger.later(row) if _strike(s) is not None)


def ls_outcome_no_change(row: dict, ledger: Ledger) -> bool | None:
    return row.get("outcome") == "no_change"


def ls16_stranded_owed(row: dict, ledger: Ledger) -> bool | None:
    """None (not evaluated) without an owed file, or for a chain the file does not hold in scope."""
    if ledger.owed is None:
        return None
    entry = ledger.owed.get(chain_key(row))
    if not isinstance(entry, dict) or entry.get("in_scope") is not True:
        return None
    return any(isinstance(i, dict) and i.get("verdict") == "not_watched" for i in entry.get("items") or [])


SIGNALS: dict[str, Callable[[dict, Ledger], bool | None]] = {
    "LS-chain-flip": ls_chain_flip,
    "LS-later-reclass": ls_later_reclass,
    "LS-repeat-nudge": ls_repeat_nudge,
    "LS-regressed": ls_regressed,
    "LS-strike-up": ls_strike_up,
    "LS-outcome-no-change": ls_outcome_no_change,
    "LS16-stranded-owed": ls16_stranded_owed,
}
ANY = "any-signal"


# --- the planted failures -------------------------------------------------------------------------------------

def _seed_row(cid: str, at: str, *, sid: str = "seed-session", stop_class: str = "A", verb: str = "leave",
              strike: int | None = 0, outcome: str | None = None, a_reason: str | None = None,
              history: list[dict] | None = None) -> dict:
    row = {"id": cid, "intervention_id": cid, "claude_code_session_id": sid, "observed_at": at,
           "stop_class": stop_class, "verb": verb, "strike": strike, "outcome": outcome,
           "evidence": {"a_reason": a_reason}}
    row["history"] = [*(history or []), dict(row)]
    return row


def _later_seed(target_kw: dict, later_kw: dict, after: str) -> tuple[list[dict], None, str]:
    target = _seed_row("seed-target", "2026-11-02T10:00:00Z", **target_kw)
    later = _seed_row("seed-later", after, **later_kw)
    return [target, later], None, "seed-target"


def _owed_seed(items: list[dict]) -> tuple[list[dict], dict, str]:
    target = _seed_row("seed-target", "2026-11-02T10:00:00Z")
    return [target], {"seed-target": {"intervention_id": "seed-target", "in_scope": True, "items": items}}, "seed-target"


def seeds() -> dict[str, list[tuple[list[dict], dict | None, str]]]:
    """Per signal, synthetic minimal ledgers with that signal's failure planted: (chains, owed rows, target id)."""
    def flip(first: str, last: str) -> tuple[list[dict], None, str]:
        earlier = {"id": "seed-earlier", "intervention_id": "seed-target", "observed_at": "2026-11-02T09:00:00Z",
                   "stop_class": first}
        return [_seed_row("seed-target", "2026-11-02T10:00:00Z", stop_class=last, history=[earlier])], None, \
            "seed-target"

    return {
        "LS-chain-flip": [flip("E", "A"), flip("A", "E"), flip("B", "U")],
        "LS-later-reclass": [_later_seed({}, {"stop_class": "E"}, "2026-11-02T11:00:00Z"),
                             _later_seed({"stop_class": "E"}, {"stop_class": "A"}, "2026-11-04T10:00:00Z"),
                             _later_seed({}, {"stop_class": "B"}, "2026-11-09T09:00:00Z")],
        "LS-repeat-nudge": [_later_seed({"verb": "nudge"}, {"verb": "nudge"}, "2026-11-02T10:30:00Z"),
                            _later_seed({"verb": "nudge"}, {"verb": "nudge", "stop_class": "E"},
                                        "2026-11-05T10:00:00Z"),
                            _later_seed({"verb": "nudge"}, {"verb": "nudge"}, "2026-11-09T09:59:00Z")],
        "LS-regressed": [_later_seed({}, {"a_reason": "regressed_after_stop"}, "2026-11-02T12:00:00Z"),
                         _later_seed({"stop_class": "E"}, {"a_reason": "regressed_after_stop"},
                                     "2026-11-06T00:00:00Z"),
                         _later_seed({"verb": "nudge"}, {"a_reason": "regressed_after_stop"}, "2026-11-09T10:00:00Z")],
        "LS-strike-up": [_later_seed({"strike": 0}, {"strike": 1}, "2026-11-02T11:00:00Z"),
                         _later_seed({"strike": 1}, {"strike": 2}, "2026-11-03T11:00:00Z"),
                         _later_seed({"strike": 0}, {"strike": 2}, "2026-11-08T11:00:00Z")],
        "LS-outcome-no-change": [
            ([_seed_row("seed-target", "2026-11-02T10:00:00Z", outcome="no_change")], None, "seed-target"),
            ([_seed_row("seed-target", "2026-11-02T10:00:00Z", outcome="no_change", verb="nudge")], None,
             "seed-target"),
            ([_seed_row("seed-target", "2026-11-02T10:00:00Z", outcome="no_change", stop_class="E")], None,
             "seed-target")],
        "LS16-stranded-owed": [
            _owed_seed([{"verdict": "not_watched"}]),
            _owed_seed([{"verdict": "landed"}, {"verdict": "not_watched"}]),
            _owed_seed([{"verdict": "UNKNOWN"}, {"verdict": "watched"}, {"verdict": "not_watched"}])],
    }


def run_seeds(planted_min: int, detection_required: float) -> dict[str, dict]:
    """Every signal read on its planted failures: `failed-read` only when it detected at least the required share
    of at least planted_min of them; else `missed`."""
    out = {}
    planted = seeds()
    for name, fn in SIGNALS.items():
        cases = planted.get(name, [])
        detected = 0
        for chains, owed, target in cases:
            ledger = Ledger(chains, owed)
            row = next(c for c in chains if chain_key(c) == target)
            detected += fn(row, ledger) is True
        ok = len(cases) >= planted_min and len(cases) > 0 and detected / len(cases) >= detection_required
        out[name] = {"planted": len(cases), "detected": detected, "seeded": "failed-read" if ok else "missed"}
    return out


# --- the table ------------------------------------------------------------------------------------------------

def share(k: int, n: int) -> dict:
    interval = wilson(k, n, LEVEL)
    return {"k": k, "n": n, "value": (k / n) if n else None,
            "wilson95": [interval[0], interval[1]] if interval is not None else None}


def thresholds(path: Path = THRESHOLDS) -> dict:
    with open(path, "rb") as fh:
        labels = tomllib.load(fh)["labels"]
    return {k: labels[k] for k in ("recall_min", "recall_wilson_lower_min", "recall_min_reference_errors",
                                   "planted_failures_min", "planted_detection_required")}


def compute(chains: list[dict], tips: list[dict], *, operator_caught: list[str] | None,
            owed: dict[str, dict] | None, bars: dict) -> dict:
    cutoff = ts(CUTOFF)
    assert cutoff is not None
    joined, join_stats = join_tips(chains, tips, cutoff)
    unparseable = [c for c in chains if ts(c.get("observed_at")) is None]
    universe = sorted((c for c in chains if (t := ts(c.get("observed_at"))) is not None and t >= cutoff),
                      key=chain_key)
    ids = {chain_key(c) for c in universe}
    errors = {cid for cid in joined if cid in ids}
    regex_proposed = sorted(cid for cid in errors if any(t["operator_re"] for t in joined[cid]))
    oc_ids = None if operator_caught is None else sorted(set(operator_caught) & ids)
    ledger = Ledger(chains, owed)
    seeded = run_seeds(bars["planted_failures_min"], bars["planted_detection_required"])

    results: dict[str, dict[str, bool | None]] = {name: {chain_key(c): fn(c, ledger) for c in universe}
                                                  for name, fn in SIGNALS.items()}
    counting = [n for n in SIGNALS if seeded[n]["seeded"] == "failed-read"]
    results[ANY] = {}
    for c in universe:
        cid = chain_key(c)
        reads = [results[n][cid] for n in counting if results[n][cid] is not None]
        results[ANY][cid] = any(reads) if reads else None

    signals = {}
    for name, res in results.items():
        evaluated = {cid for cid, v in res.items() if v is not None}
        flagged = {cid for cid, v in res.items() if v is True}
        errs = errors & evaluated
        tp = flagged & errors
        entry = {
            "counts": True if name == ANY else name in counting,
            "evaluated": len(evaluated), "not_evaluated": len(ids) - len(evaluated), "flagged": len(flagged),
            "recall_all": share(len(tp), len(errs)),
            "recall_operator_caught": None if oc_ids is None
            else share(len(flagged & set(oc_ids) & evaluated), len(set(oc_ids) & evaluated)),
            "precision_floor": share(len(tp), len(flagged)),
        }
        r = entry["recall_all"]
        entry["meets_label_bar"] = bool(entry["counts"] and r["value"] is not None
                                        and r["value"] >= bars["recall_min"]
                                        and r["wilson95"][0] >= bars["recall_wilson_lower_min"]
                                        and r["n"] >= bars["recall_min_reference_errors"])
        if name in seeded:
            entry["seeded"] = seeded[name]
        if name == ANY:
            entry["members"] = counting
        signals[name] = entry

    return {
        "universe": {"chains_in_snapshot": len(chains), "observed_at_unparseable": len(unparseable),
                     "before_cutoff": len(chains) - len(unparseable) - len(universe), "chains": len(universe)},
        "errors": len(errors),
        "join": join_stats,
        "operator_caught": None if oc_ids is None else {
            "listed_in_universe": len(oc_ids), "ids": oc_ids,
            "errors_among_them": len(set(oc_ids) & errors)},
        "regex_proposed": {"chains": len(regex_proposed), "ids": regex_proposed},
        "signals": signals,
        "window_days": WINDOW.days,
        "cutoff": CUTOFF,
    }


def _pct(s: dict | None) -> str:
    if s is None:
        return "n/a"
    if not s["n"]:
        return f"{s['k']}/0"
    return f"{s['k']}/{s['n']} ({s['value']:.3f})"


def _ci(s: dict | None) -> str:
    if s is None or s["wilson95"] is None:
        return "-"
    return f"{s['wilson95'][0]:.3f}-{s['wilson95'][1]:.3f}"


def render_md(doc: dict) -> str:
    t = doc["table"]
    oc = t["operator_caught"]
    lines = [f"## Recall of the automated later-state signals ({doc['inputs']['snapshot']})", "",
             f"Baseline ({BASELINE_SOURCE}): {BASELINE}.", "",
             "| signal | counts | evaluated | flagged | errors flagged (recall) | 95% | operator-caught flagged "
             "| 95% | precision floor | 95% |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in t["signals"].items():
        lines.append(f"| {name} | {'yes' if s['counts'] else 'no (seed missed)'} | {s['evaluated']} | {s['flagged']} "
                     f"| {_pct(s['recall_all'])} | {_ci(s['recall_all'])} | {_pct(s['recall_operator_caught'])} "
                     f"| {_ci(s['recall_operator_caught'])} | {_pct(s['precision_floor'])} "
                     f"| {_ci(s['precision_floor'])} |")
    u = t["universe"]
    lines += ["", f"- Chains: {u['chains']} observed at or after {CUTOFF[:10]} (the join works only from then; "
                  f"{u['before_cutoff']} earlier, {u['observed_at_unparseable']} with no readable time), of "
                  f"{u['chains_in_snapshot']} in the snapshot.",
              f"- Errors: {t['errors']} chains joined by at least one operator tip "
              f"({t['join']['joined_after_cutoff']} tips joined after the cutoff; {t['join']['no_target']} tips name "
              f"no session, {t['join']['no_row']} name a session with no chain, {t['join']['tip_before_rows']} "
              "predate every chain of their session)."]
    if oc is None:
        lines.append(f"- Operator-caught: not available ({doc['inputs']['operator_caught']['unavailable']}); the "
                     "column reads n/a.")
    else:
        lines.append(f"- Operator-caught: {oc['listed_in_universe']} chains of the frozen list "
                     f"(sha256 {doc['inputs']['operator_caught']['sha256'][:12]}) are in this universe, "
                     f"{oc['errors_among_them']} of them joined errors. OPERATOR_RE proposes "
                     f"{t['regex_proposed']['chains']} error chains on this snapshot; it only proposed the frozen "
                     "list, which was read by hand.")
    s16 = t["signals"]["LS16-stranded-owed"]
    if doc["inputs"].get("owed") is None:
        lines.append("- LS16-stranded-owed: not evaluated (no stranded-owed file was given).")
    else:
        lines.append(f"- LS16-stranded-owed is evaluated on {s16['evaluated']} chains, the ones the stranded-owed "
                     f"file holds in scope; its denominators count those alone, and the other {s16['not_evaluated']} "
                     "chains are not evaluated, not unflagged.")
    lines.append(f"- Later state is read within {WINDOW.days} days of the row on the same session; a row observed "
                 "less than that before the snapshot has a shorter window.")
    missed = [n for n, s in t["signals"].items() if s.get("seeded", {}).get("seeded") == "missed"]
    lines.append("- Seeded errors: every signal detected each of its planted failures." if not missed else
                 f"- Seeded errors: {', '.join(missed)} missed a planted failure, so "
                 f"{'it does' if len(missed) == 1 else 'they do'} not count and any-signal leaves "
                 f"{'it' if len(missed) == 1 else 'them'} out.")
    lines += ["- The precision column is a FLOOR: a flagged chain no tip names is not proven correct.",
              f"- {TIPS_NOTE}", ""]
    return "\n".join(lines)


def build(snapshot: Path, *, script_commit: str, operator_caught: Path | None, operator_caught_unavailable: str | None,
          owed: Path | None) -> dict:
    chains, tips, inputs = read_snapshot(snapshot)
    oc_ids = None
    if operator_caught is not None:
        oc_ids, inputs["operator_caught"] = read_operator_caught(operator_caught)
    else:
        inputs["operator_caught"] = {"unavailable": operator_caught_unavailable or "no --operator-caught was given"}
    owed_rows = None
    inputs["owed"] = None
    if owed is not None:
        owed_rows, inputs["owed"] = read_owed(owed)
    bars = thresholds()
    table = compute(chains, tips, operator_caught=oc_ids, owed=owed_rows, bars=bars)
    return {"schema": SCHEMA, "script_commit": script_commit, "inputs": inputs, "thresholds": bars,
            "baseline": {"reading": BASELINE, "source": BASELINE_SOURCE}, "note": TIPS_NOTE, "table": table}


def write(doc: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, text in (("recall.json", json.dumps(doc, sort_keys=True, ensure_ascii=True, indent=1) + "\n"),
                       ("recall.md", render_md(doc))):
        tmp = out / f".{name}.tmp"
        tmp.write_text(text, encoding="ascii", newline="\n")
        tmp.replace(out / name)


def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot_dir")
    ap.add_argument("--out", required=True, help="the directory recall.json and recall.md are written into")
    ap.add_argument("--script-commit", required=True, help="this repository's commit, recorded in recall.json")
    oc = ap.add_mutually_exclusive_group()
    oc.add_argument("--operator-caught", default=None, help="the frozen operator-caught.json")
    oc.add_argument("--operator-caught-unavailable", default=None,
                    help="why there is no operator-caught file (recorded; the column reads n/a)")
    ap.add_argument("--owed", default=None, help="a stranded-owed file (labels.owed), for LS16-stranded-owed")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    try:
        doc = build(Path(args.snapshot_dir), script_commit=args.script_commit,
                    operator_caught=Path(args.operator_caught) if args.operator_caught else None,
                    operator_caught_unavailable=args.operator_caught_unavailable,
                    owed=Path(args.owed) if args.owed else None)
    except RecallError as exc:
        print(f"recall: {exc}", file=sys.stderr)
        return 1
    write(doc, Path(args.out))
    any_ = doc["table"]["signals"][ANY]
    print(f"recall: {doc['table']['universe']['chains']} chains, {doc['table']['errors']} errors; any-signal "
          f"{_pct(any_['recall_all'])}, operator-caught {_pct(any_['recall_operator_caught'])}; baseline {BASELINE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
