"""The stranded-owed check: re-read, from coord, each owed item the overlord left at least 72 hours ago.

Plan 2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve, Phase 7.

    python -m labels.owed <snapshot_dir> --out <file.jsonl> --as-of <ISO> [--coord URL] [--rows ids.json]
        [--workers N] [--script-commit <sha>]

Credential: weekly/snapshot.py's Credential ($COORD_DEVICE_JWT, else ~/.qontinui/coord-device-jwt), sent only to
--coord (default $COORD_HTTP_URL, else https://coord.qontinui.io) over snapshot.py's Coord (POST /mcp). Only two
read doors are used, coord_pr_status and coord_gate_inspect, plus GET /health for the build: nothing is written to
coord.

SCOPE. A chain (the snapshot's interventions.jsonl.gz holds one per chain, its newest row) is in scope when its
newest row is at least 72 h older than --as-of and either has an owed item whose state starts "unproven" ("owed work,
unproven") or has verb `leave` and an owed item whose state starts "owed" ("owed work, left"; a row that is both is
labelled "owed work, unproven"). --rows (a JSON list of intervention ids, or an operator-caught.json whose
rows[].intervention_id are read) re-checks exactly the listed chains whatever the scope rule says; a listed chain out
of scope is still read and marked `in_scope: false`.

ITEMS RE-READ: the owed items whose state starts "owed" or "unproven". References are parsed from the item's JSON
text: `owner/repo#N`; `repo#N` (owner qontinui); a bare `#N`, resolved against the row's evidence.prs only when
exactly one repo is plausible there (else an unresolved reference, which makes the item UNKNOWN unless another
reference settles it); full uuids, read as gate ids (the row's own session and intervention ids excepted); and 8-hex
prefixes, resolved against the uuids anywhere in the row's evidence when exactly one matches (else no reference).

ITEM VERDICT, from every reference read:
  landed       a referenced PR coord reports landed (land_stamp terminal, current_head or terminal_uncorroborated,
               pr_state merged, or GitHub's observed state merged), or a referenced gate cleared with
               consumed_outcome work_completed, or a cleared pr_merged gate (its predicate is the PR's land);
  watched      none landed, and a referenced gate is open, unmuted, unarchived and either will_dispatch or of a
               predicate kind that is itself the watcher (WATCHER_KINDS); or a cleared gate whose continuation is
               still to run (will_dispatch and not consumed) or was spawned and has not reported; or a referenced PR
               is open and coord's card puts it in the merge train (front_of_queue, an open merge proposal under
               land_seam, block_disposition clears_on_its_own or coord_acts, rebase_block_disposition coord_retries)
               or names a continuation watching it;
  not_watched  every reference was read and none lands or watches it: a PR closed with no land and no patch-id
               evidence, an open PR nothing watches, a gate failed, withdrawn, expired or rejected, an open gate that
               is muted or that nothing dispatches, a cleared gate whose continuation ended without completing;
  UNKNOWN      no reference parsed, a reference did not resolve, or a read failed or was not answered, and no other
               reference landed or watched the item. A failed read NEVER becomes not_watched.

Row verdict: `stranded` when any item is not_watched, else `unknown` when any is UNKNOWN, else `clear`.

OUTPUT: one JSON object per chain, sorted by intervention_id, ASCII, sorted keys; the run's provenance (as_of, coord,
coord's build from /health, the script commit, the snapshot manifest's sha256, counts, door failures) goes to the
sibling `<out>.meta.json`, written last: a meta file means the row file is whole.

EXIT: 0 written; 1 an input could not be read; 2 usage; 3 written, but no read was answered (every door failed).
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import gzip
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "horizon-owed/1"
MIN_AGE = dt.timedelta(hours=72)
DEFAULT_COORD = "https://coord.qontinui.io"
LABEL_UNPROVEN = "owed work, unproven"
LABEL_LEFT = "owed work, left"
# Predicate kinds whose open gate is itself the watcher: it clears on the event that discharges the item.
WATCHER_KINDS = frozenset({"pr_merged", "pr_ci_green", "commit_live", "unit_status", "unit_ready", "gate_cleared",
                           "question_answered"})
LANDED_STAMPS = frozenset({"terminal", "current_head", "terminal_uncorroborated"})
ENDED_VERDICTS = frozenset({"failed", "withdrawn", "expired", "rejected"})

UUID_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])")
PREFIX_RE = re.compile(r"(?<![0-9a-zA-Z-])[0-9a-f]{8}(?![0-9a-zA-Z-])")
OWNER_REPO_PR_RE = re.compile(r"(?<![\w.-])([A-Za-z0-9][\w.-]*)/([A-Za-z0-9][\w.-]*)#(\d+)\b")
REPO_PR_RE = re.compile(r"(?<![\w./-])([A-Za-z][\w.-]*)#(\d+)\b")
NOT_REPOS = frozenset({"pr", "prs", "pull", "issue", "issues", "item", "phase", "step"})  # `PR#12` is a bare #12
BARE_PR_RE = re.compile(r"(?<![\w/#.-])#(\d+)\b")


def _load_snapshot():
    """weekly/snapshot.py (its Credential and Coord), loaded by path: weekly/ is no package."""
    spec = importlib.util.spec_from_file_location("horizon_weekly_snapshot", ROOT / "weekly" / "snapshot.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class OwedError(Exception):
    """An input this script cannot read."""


def ts(value: object) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        when = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo is not None else None


def iso(when: dt.datetime) -> str:
    return when.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def now_iso() -> str:
    return iso(dt.datetime.now(dt.timezone.utc).replace(microsecond=0))


# --- the rows -------------------------------------------------------------------------------------------------

def read_chains(snapshot: Path) -> list[dict]:
    for suffix in (".jsonl.gz", ".jsonl"):
        p = snapshot / f"interventions{suffix}"
        if p.is_file():
            try:
                raw = p.read_bytes()
                data = gzip.decompress(raw) if suffix.endswith(".gz") else raw
                rows = [json.loads(ln) for ln in data.decode("utf-8").split("\n") if ln.strip()]
            except (OSError, ValueError, EOFError) as exc:
                raise OwedError(f"{p} could not be read ({type(exc).__name__})") from None
            return [r for r in rows if isinstance(r, dict) and isinstance(r.get("intervention_id"), str)]
    raise OwedError(f"{snapshot} holds no interventions.jsonl.gz")


def read_listed(path: Path) -> list[str]:
    """--rows: a JSON list of intervention ids, or an operator-caught.json (rows[].intervention_id)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OwedError(f"{path} could not be read ({type(exc).__name__})") from None
    if isinstance(doc, dict) and isinstance(doc.get("rows"), list):
        doc = [r.get("intervention_id") if isinstance(r, dict) else None for r in doc["rows"]]
    if not isinstance(doc, list) or not all(isinstance(x, str) and UUID_RE.fullmatch(x) for x in doc):
        raise OwedError(f"{path} is neither a list of intervention ids nor a document with rows[].intervention_id")
    return sorted(set(doc))


def owed_items(row: dict) -> list[dict]:
    ev = row.get("evidence")
    items = ev.get("owed_items") if isinstance(ev, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def state_of(item: dict) -> str:
    return str(item.get("state") or "").strip().lower()


def scope_label(row: dict) -> str | None:
    items = owed_items(row)
    if any(state_of(i).startswith("unproven") for i in items):
        return LABEL_UNPROVEN
    if row.get("verb") == "leave" and any(state_of(i).startswith("owed") for i in items):
        return LABEL_LEFT
    return None


def in_scope(row: dict, as_of: dt.datetime) -> bool:
    when = ts(row.get("observed_at"))
    return scope_label(row) is not None and when is not None and when <= as_of - MIN_AGE


# --- references -----------------------------------------------------------------------------------------------

def _repos_in(value: object) -> list[tuple[str, int]]:
    text = json.dumps(value) if not isinstance(value, str) else value
    out = [(f"{o}/{r}", int(n)) for o, r, n in OWNER_REPO_PR_RE.findall(text)]
    stripped = OWNER_REPO_PR_RE.sub(" ", text)
    out += [(f"qontinui/{r}", int(n)) for r, n in REPO_PR_RE.findall(stripped) if r.lower() not in NOT_REPOS]
    return out


def refs_of(item: dict, row: dict) -> tuple[list[dict], list[str]]:
    """(references, unresolved) parsed from one owed item's JSON text, against its row's evidence."""
    text = json.dumps(item, sort_keys=True)
    ev = row.get("evidence") if isinstance(row.get("evidence"), dict) else {}
    refs: dict[tuple, dict] = {}
    unresolved: list[str] = []
    prs = _repos_in(text)
    for repo, number in prs:
        refs[("pr", repo, number)] = {"kind": "pr", "repo": repo, "number": number}
    rest = REPO_PR_RE.sub(lambda m: "#" + m.group(2) if m.group(1).lower() in NOT_REPOS else " ",
                          OWNER_REPO_PR_RE.sub(" ", text))
    plausible = sorted({repo for repo, _ in _repos_in(ev.get("prs"))})
    for n in sorted({int(x) for x in BARE_PR_RE.findall(rest)}):
        if len(plausible) == 1:
            refs[("pr", plausible[0], n)] = {"kind": "pr", "repo": plausible[0], "number": n}
        else:
            unresolved.append(f"#{n}: {len(plausible)} repos plausible in evidence.prs")
    own = {str(row.get(k)) for k in ("claude_code_session_id", "session_id", "intervention_id", "id")}
    full = set(UUID_RE.findall(text)) - own
    for gid in sorted(full):
        refs[("gate", gid)] = {"kind": "gate", "gate_id": gid}
    known = sorted(set(UUID_RE.findall(json.dumps(ev, sort_keys=True))) - own)
    for prefix in sorted(set(PREFIX_RE.findall(UUID_RE.sub(" ", text)))):
        matches = [u for u in known if u.startswith(prefix)]
        if len(matches) == 1:
            refs[("gate", matches[0])] = {"kind": "gate", "gate_id": matches[0]}
    return [refs[k] for k in sorted(refs, key=str)], unresolved


# --- reading a reference ----------------------------------------------------------------------------------------

def read_pr(card: dict) -> tuple[str, str]:
    """(landed | watched | not_watched | UNKNOWN, why) from one coord_pr_status card."""
    stamp = card.get("land_stamp")
    state, gh = card.get("pr_state"), card.get("github_observed_state")
    if stamp in LANDED_STAMPS or state == "merged" or gh == "merged":
        return "landed", f"land_stamp {stamp}, pr_state {state}, github {gh}"
    if stamp == "superseded_head":
        return "UNKNOWN", "an earlier head landed; coord cannot place a land at the current head"
    if state in ("open", "draft"):
        seam = card.get("land_seam")
        train = [why for why, on in (
            ("front_of_queue", card.get("front_of_queue") not in (None, {}, [])),
            ("an open merge proposal (land_seam)", isinstance(seam, dict) and bool(seam)),
            (f"block_disposition {card.get('block_disposition')}",
             card.get("block_disposition") in ("clears_on_its_own", "coord_acts")),
            ("rebase_block_disposition coord_retries", card.get("rebase_block_disposition") == "coord_retries"),
        ) if on]
        if train:
            return "watched", "in the merge train: " + ", ".join(train)
        watching = card.get("watching_continuations")
        if isinstance(watching, list) and watching:
            return "watched", f"{len(watching)} continuation(s) watch it"
        if watching is None:
            return "UNKNOWN", "open, not in the train, and coord could not read what watches it"
        return "not_watched", f"open ({state}), not in the merge train, no continuation watches it"
    if state == "closed":
        if card.get("landed_by_patch_id") is not None or card.get("reconstructed_from_events"):
            return "UNKNOWN", "closed with patch-id evidence or rebuilt from events: it may have landed"
        return "not_watched", f"closed with no land (land_stamp {stamp}, github {gh})"
    return "UNKNOWN", f"pr_state {str(state)[:40]!r} is not one coord documents"


def read_gate(gate: dict) -> tuple[str, str]:
    """(landed | watched | not_watched | UNKNOWN, why) from one coord_gate_inspect answer."""
    verdict, kind = gate.get("verdict"), gate.get("predicate_kind")
    cont = gate.get("continuation") if isinstance(gate.get("continuation"), dict) else {}
    outcome = str(cont.get("consumed_outcome") or "")
    if verdict == "cleared":
        if outcome.startswith("work_completed"):
            return "landed", "cleared, consumed_outcome work_completed"
        if kind == "pr_merged":
            return "landed", "a pr_merged gate cleared: its PR landed"
        if cont.get("will_dispatch") and not cont.get("consumed_at") and not cont.get("expired_at") \
                and not cont.get("cancelled_at"):
            return "watched", "cleared; its continuation is still to run"
        if outcome == "spawned":
            return "watched", "cleared; its continuation was spawned and has not reported"
        return "not_watched", f"cleared ({kind}) and its continuation ended without completing the work " \
                              f"(consumed_outcome {outcome or 'none'})"
    if verdict in ENDED_VERDICTS:
        return "not_watched", f"gate {verdict}"
    if verdict == "open":
        if gate.get("archived_at"):
            return "UNKNOWN", "open but archived by the stale-open backstop"
        if gate.get("muted"):
            return "not_watched", "open but muted: the sweep skips it"
        if cont.get("will_dispatch"):
            return "watched", f"open, unmuted, will_dispatch ({kind})"
        if kind in WATCHER_KINDS:
            return "watched", f"open, unmuted, a {kind} gate"
        return "not_watched", f"open, unmuted, a {kind} gate that dispatches nothing"
    return "UNKNOWN", f"gate verdict {str(verdict)[:40]!r} is not one this check reads"


class Reader:
    """The reads, each made once per reference, under one coord transport."""

    def __init__(self, coord):
        self.coord = coord
        self.cache: dict[tuple, dict] = {}
        self.lock = threading.Lock()
        self.failures: collections.Counter = collections.Counter()
        self.answered = 0

    def read(self, ref: dict) -> dict:
        key = (ref["kind"], ref.get("repo"), ref.get("number"), ref.get("gate_id"))
        with self.lock:
            if key in self.cache:
                return self.cache[key]
        if ref["kind"] == "pr":
            door, args = "coord_pr_status", {"repo": ref["repo"], "number": ref["number"]}
        else:
            door, args = "coord_gate_inspect", {"gate_id": ref["gate_id"]}
        try:
            doc, err = self.coord.tool(door, args)
        except Exception as exc:  # noqa: BLE001 - one unreadable reference must not end every other read
            doc, err = None, f"reader raised {type(exc).__name__}"
        if doc is None:
            result = {"door": door, "args": args, "verdict": "UNKNOWN", "why": f"read failed: {str(err)[:300]}",
                      "answered": False}
        else:
            verdict, why = (read_pr if ref["kind"] == "pr" else read_gate)(doc)
            result = {"door": door, "args": args, "verdict": verdict, "why": why, "answered": True}
        with self.lock:
            self.cache[key] = result
            if result["answered"]:
                self.answered += 1
            else:
                self.failures[door] += 1
        return result


def item_verdict(reads: list[dict], refs: list[dict], unresolved: list[str]) -> str:
    verdicts = [r["verdict"] for r in reads]
    if "landed" in verdicts:
        return "landed"
    if "watched" in verdicts:
        return "watched"
    if not refs or unresolved or "UNKNOWN" in verdicts:
        return "UNKNOWN"
    return "not_watched"


def check_row(row: dict, reader: Reader, as_of: dt.datetime) -> dict:
    items = []
    for item in owed_items(row):
        if not state_of(item).startswith(("owed", "unproven")):
            continue
        refs, unresolved = refs_of(item, row)
        reads = [reader.read(r) for r in refs]
        verdict = item_verdict(reads, refs, unresolved)
        items.append({"item": item.get("item"), "state_at_stop": item.get("state"), "refs": refs,
                      "unresolved": unresolved, "reads": reads, "verdict": verdict})
    counts = {k: sum(1 for i in items if i["verdict"] == v) for k, v in
              (("landed", "landed"), ("watched", "watched"), ("not_watched", "not_watched"), ("unknown", "UNKNOWN"))}
    row_verdict = "stranded" if counts["not_watched"] else "unknown" if counts["unknown"] else "clear"
    return {"intervention_id": row["intervention_id"], "claude_code_session_id": row.get("claude_code_session_id"),
            "observed_at": row.get("observed_at"), "scope_label": scope_label(row), "in_scope": in_scope(row, as_of),
            "items": items, "counts": counts, "row_verdict": row_verdict, "read_at": now_iso()}


# --- the run ---------------------------------------------------------------------------------------------------

def select(chains: list[dict], as_of: dt.datetime, listed: list[str] | None) -> tuple[list[dict], list[str]]:
    """(the chains to re-check, the listed ids the snapshot does not hold)."""
    if listed is None:
        return sorted((c for c in chains if in_scope(c, as_of)), key=lambda c: c["intervention_id"]), []
    by_id = {c["intervention_id"]: c for c in chains}
    return [by_id[i] for i in listed if i in by_id], [i for i in listed if i not in by_id]


def run(snapshot: Path, out: Path, as_of: dt.datetime, coord, *, listed: list[str] | None, workers: int,
        coord_url: str, coord_build: object, script_commit: str | None) -> int:
    chains = read_chains(snapshot)
    chosen, missing = select(chains, as_of, listed)
    reader = Reader(coord)
    rows: list[dict] = [None] * len(chosen)  # type: ignore[list-item]
    if chosen:
        import concurrent.futures as cf
        with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for i, result in enumerate(pool.map(lambda c: check_row(c, reader, as_of), chosen)):
                rows[i] = result
    rows.sort(key=lambda r: r["intervention_id"])
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n"
                           for r in rows), encoding="ascii", newline="\n")
    tmp.replace(out)
    manifest = snapshot / "manifest.json"
    reads = reader.answered + sum(reader.failures.values())
    verdicts = collections.Counter(r["row_verdict"] for r in rows)
    meta = {
        "schema": SCHEMA, "as_of": iso(as_of), "min_age_hours": MIN_AGE.total_seconds() / 3600, "coord": coord_url,
        "coord_build": coord_build, "script_commit": script_commit, "snapshot": snapshot.name,
        "snapshot_manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else None,
        "selection": "--rows" if listed is not None else "scope rule", "listed_missing_from_snapshot": missing,
        "rows": len(rows), "in_scope": sum(1 for r in rows if r["in_scope"]),
        "row_verdicts": {k: verdicts.get(k, 0) for k in ("stranded", "unknown", "clear")},
        "item_verdicts": {k: sum(r["counts"][k] for r in rows) for k in ("landed", "watched", "not_watched",
                                                                         "unknown")},
        "reads": {"distinct": reads, "answered": reader.answered, "door_failures": dict(sorted(reader.failures.items()))},
        "sha256": hashlib.sha256(out.read_bytes()).hexdigest(), "finished_at": now_iso(),
    }
    meta_path = Path(str(out) + ".meta.json")
    mtmp = meta_path.with_name(meta_path.name + ".tmp")
    mtmp.write_text(json.dumps(meta, sort_keys=True, ensure_ascii=True, indent=1) + "\n", encoding="ascii")
    mtmp.replace(meta_path)
    print(f"owed: {len(rows)} rows ({meta['in_scope']} in scope): {meta['row_verdicts']['stranded']} stranded, "
          f"{meta['row_verdicts']['clear']} clear, {meta['row_verdicts']['unknown']} unknown; {reads} reads, "
          f"{reader.answered} answered")
    return 3 if reads and not reader.answered else 0


def coord_build(coord) -> object:
    """coord's build from GET /health, or what kept it from being read."""
    try:
        status, doc = coord.get("/health")
    except Exception as exc:  # noqa: BLE001 - the build is provenance, never a reason to stop
        return {"unread": type(exc).__name__}
    if status != 200 or not isinstance(doc, dict):
        return {"unread": f"http {status}"}
    return {k: doc.get(k) for k in ("build_sha", "built_at", "schema_version", "build_id", "git_sha", "version")
            if k in doc} or \
        {"keys": sorted(doc)[:20]}


def head_commit() -> str | None:
    p = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", "HEAD^{commit}"], capture_output=True,
                       text=True, check=False)
    return p.stdout.strip() if p.returncode == 0 else None


def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("snapshot_dir")
    ap.add_argument("--out", required=True, help="the row file; its provenance goes to <out>.meta.json")
    ap.add_argument("--as-of", required=True, help="ISO-8601 time with a zone: rows at least 72 h older are in scope")
    ap.add_argument("--coord", default=None, help=f"coord base (default $COORD_HTTP_URL, else {DEFAULT_COORD})")
    ap.add_argument("--rows", default=None, help="re-check exactly these chains: a JSON list of intervention ids, or "
                    "an operator-caught.json")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--script-commit", default=None, help="this repository's commit (default: its HEAD)")
    return ap.parse_args(argv)


def coord_url_ok(url: str) -> bool:
    import urllib.parse
    parts = urllib.parse.urlsplit(url)
    return ((parts.scheme == "https" and bool(parts.hostname)) or
            (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1"))) \
        and not (parts.username or parts.password or parts.query or parts.fragment) and parts.path in ("", "/")


def main(argv: list[str] | None = None, coord=None) -> int:
    args = parse(argv)
    as_of = ts(args.as_of)
    if as_of is None:
        print(f"owed: --as-of {args.as_of!r} is not an ISO-8601 time with a zone", file=sys.stderr)
        return 2
    url = (args.coord or os.environ.get("COORD_HTTP_URL") or DEFAULT_COORD).rstrip("/")
    if not coord_url_ok(url):
        print(f"owed: --coord {url!r} is not https://host[:port] or loopback http", file=sys.stderr)
        return 2
    try:
        listed = read_listed(Path(args.rows)) if args.rows else None
        if coord is None:
            snap = _load_snapshot()
            coord = snap.Coord(snap.Credential(), url)
        return run(Path(args.snapshot_dir), Path(args.out), as_of, coord, listed=listed, workers=args.workers,
                   coord_url=url, coord_build=coord_build(coord),
                   script_commit=args.script_commit or head_commit())
    except OwedError as exc:
        print(f"owed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
