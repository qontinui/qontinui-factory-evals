"""The pin check: which ratified versions a reading uses, and what proves it.

    python -m pins.ratified --live --status <STATUS.md> --coord-revive <path> --ctc-lib <path> \
        --out pins.json
    python -m pins.ratified --reads <reads.json> --out pins.json   # offline, for tests

Prints the drift count and exactly one of the four states of DEFINITIONS.md
section 2, and writes `pins.json`, the only way the pin state enters
`horizon/compute.py` (so a table re-run later reproduces byte for byte even
after an answer changes).

What it reads (the `reads` object; `--live` gathers it, `--reads` supplies it):

* `documents`: for each of the four documents of DEFINITIONS section 2, the
  served version and the sha256 of the served body, read with
  `coord_get_prompt_document`. `null` is unreadable.
* `questions`: every ratification question it can name, oldest first:
  `5610f541-18ab-40a0-ba00-da40c30ea939`, then each `ratification-question:`
  line of qontinui-dev-notes `ledgers/horizon/STATUS.md` in file order. A line
  may name the set its question ratifies, as
  `ratification-question: <uuid> set=<kind/name>@<version>:<sha256>,...`.
  5610f541 ratifies the 2026-12-07 set of DEFINITIONS section 2. Each is read
  with `coord_get_answer`, whose answer carries `status`, `response` and
  `answered_by`.
* `owner_tenant`: the tenant `ctc_owner_tenant` proves owns
  qontinui/qontinui-dev-notes, or null.

How the door that took an answer is read: `answered_by` absent is an unreadable
door record (`pin UNKNOWN`). A value naming an SSO or user principal (`sso:`,
`user:`) is a door that records a human. Any other value, including coord's
general respond door's `unknown`, cannot prove a human answered.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

FIRST_QUESTION = "5610f541-18ab-40a0-ba00-da40c30ea939"
HORIZON_DOC = "success_metric/autonomous-task-horizon"
EMBEDDED_HORIZON_VERSION = 1

# DEFINITIONS.md section 2: the ratified set of 2026-12-07.
SET_2026_12_07 = {
    "initiative/current-initiative": (22, "12e0e055c2e0d1e72e514e62dbae9d065772b76fb93fc00d592dd9f7c2b90e84"),
    "success_metric/autonomous-task-horizon": (1, "ed8000efa6888c1673e4db612d39fc6a612c70f476542dab4ee3f98048ee7208"),
    "product_intent/vision": (4, "7db77ca3400bc28a9328a806ab0927d58c80b7283720e6327a4f6b015fd718a5"),
    "decision_record/scores-are-read-against-ratified-versions": (
        1, "920397c3a1d0163170b66ae514e5e5c6d63f2aaee282aaddb52c6c00e55f1265"),
}

PROVEN = "ratified (human proven)"
NOT_PROVEN = "ratified, human not proven"
IN_SESSION = "ratified in session, not recorded in coord"
UNKNOWN = "pin UNKNOWN"

LINE = re.compile(r"^ratification-question:\s+([0-9a-f-]{36})(?:\s+set=(\S+))?\s*$")
SET_ITEM = re.compile(r"^([a-z_]+/[a-z0-9-]+)@(\d+):([0-9a-f]{64})$")


def parse_status(text: str) -> list[dict]:
    """The questions STATUS.md names, oldest first, each with the set it ratifies (or None)."""
    out = [{"id": FIRST_QUESTION, "set": {k: list(v) for k, v in SET_2026_12_07.items()}}]
    for line in text.splitlines():
        m = LINE.match(line.strip())
        if not m:
            if line.strip().startswith("ratification-question:"):
                # A question line that cannot be read is a question not read.
                out.append({"id": None, "set": None, "unparseable": line.strip()})
            continue
        qid, raw = m.group(1), m.group(2)
        qset = None
        if raw:
            qset = {}
            for item in raw.split(","):
                im = SET_ITEM.match(item)
                if not im:
                    qset = None
                    break
                qset[im.group(1)] = [int(im.group(2)), im.group(3)]
        if qid != FIRST_QUESTION:
            out.append({"id": qid, "set": qset})
    return out


MACHINE_PREFIXES = ("agent:", "auto:", "policy:", "system:")


def door_proves_human(answered_by) -> bool | None:
    """Whether coord's record of the answering door proves a human.

    Read on coord's own vocabulary: `respond-sso` records the operator's
    email, the general respond door records `unknown`, and machine answers
    carry an `agent:`, `auto:`, `policy:` or `system:` prefix. An email is a
    human; `unknown` or a machine prefix is not proven; anything else, or an
    empty record, cannot be read (None, so pin UNKNOWN).
    """
    if answered_by is None:
        return None
    text = str(answered_by).strip().lower()
    if not text:
        return None
    if text == "unknown" or text.startswith(MACHINE_PREFIXES):
        return False
    if re.fullmatch(r"[^@\s:]+@[^@\s]+\.[^@\s]+", text):
        return True
    return None


def decide(reads: dict) -> dict:
    """The pin state, the set it names, the drift count and why."""
    questions = reads.get("questions") or []
    reasons = []
    if not questions:
        return finish(UNKNOWN, None, reads, ["no ratification question was read"])
    newest_a = None
    for q in questions:
        if q.get("unparseable"):
            return finish(UNKNOWN, None, reads, [f"a STATUS.md question line cannot be read: {q['unparseable']!r}"])
        ans = q.get("answer")
        if ans is None:
            return finish(UNKNOWN, None, reads, [f"question {q['id']}: its answer could not be read"])
        status = ans.get("status")
        if status == "pending":
            continue
        # Section 2 lets only a pending question or a "B" answer leave the
        # in-session state; a withdrawn or retired one is a question whose
        # answer cannot be read as either.
        if status != "answered":
            return finish(UNKNOWN, None, reads, [f"question {q['id']}: status {status!r}"])
        response = str(ans.get("response", "")).strip().upper()
        letter = response[:1]
        if letter not in ("A", "B") or (len(response) > 1 and response[1].isalnum()):
            return finish(UNKNOWN, None, reads, [f"question {q['id']}: answer {response!r} is neither A nor B"])
        if letter == "A":
            newest_a = q
    if newest_a is None:
        reasons.append("no question is answered A; the 2026-12-07 set of DEFINITIONS section 2 is read")
        return finish(IN_SESSION, {k: list(v) for k, v in SET_2026_12_07.items()}, reads, reasons)
    qset = newest_a.get("set")
    if not qset:
        return finish(UNKNOWN, None, reads,
                      [f"question {newest_a['id']} answered A but the set it ratifies is not recorded"])
    if HORIZON_DOC not in qset or qset[HORIZON_DOC][0] != EMBEDDED_HORIZON_VERSION:
        return finish(UNKNOWN, qset, reads,
                      [f"question {newest_a['id']} ratifies a {HORIZON_DOC} version other than the embedded v1"])
    human = door_proves_human(newest_a["answer"].get("answered_by"))
    if human is None:
        return finish(UNKNOWN, qset, reads, [f"question {newest_a['id']}: the door record is absent"])
    return finish(PROVEN if human else NOT_PROVEN, qset, reads,
                  [f"newest A: question {newest_a['id']}, answered_by {newest_a['answer'].get('answered_by')!r}"])


def finish(state: str, qset, reads: dict, reasons: list[str]) -> dict:
    docs = reads.get("documents") or {}
    drift, per_doc = None, {}
    if qset:
        drift = 0
        for name, (version, sha) in sorted(qset.items()):
            served = docs.get(name)
            if not served or served.get("version") is None:
                per_doc[name] = {"ratified_version": version, "served": "UNKNOWN"}
                drift = None
                continue
            edits = max(0, served["version"] - version)
            per_doc[name] = {"ratified_version": version, "ratified_sha256": sha,
                             "served_version": served["version"], "served_sha256": served.get("sha256"),
                             "edits_since": edits,
                             "body_matches": served["version"] == version and served.get("sha256") == sha}
            if drift is not None:
                drift += edits
    return {"state": state, "drift": drift, "set": qset, "documents": per_doc,
            "owner_tenant": reads.get("owner_tenant"),
            "questions": [{"id": q["id"], "status": (q.get("answer") or {}).get("status")} for q in
                          (reads.get("questions") or [])],
            "reasons": reasons}


# --- live reads -------------------------------------------------------------------

def call(coord_revive: str, tenant: str, tool: str, args: dict):
    """One coord MCP read through `coord-revive.sh call`; None when it fails (UNKNOWN)."""
    env = dict(os.environ, QONTINUI_TENANT_ID=tenant)
    try:
        p = subprocess.run(["bash", coord_revive, "call", tool, json.dumps(args)], env=env,
                           capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        return None
    if p.returncode != 0:
        return None  # exit 8 (tenant refusal) and every other failure: UNKNOWN, never empty
    try:
        body = json.loads(p.stdout)
    except json.JSONDecodeError:
        return None
    if body.get("isError"):
        return None
    return body.get("structuredContent")


def owner_tenant(ctc_lib: str, repo: str) -> str | None:
    """ctc_owner_tenant, sourced and called directly in bash; CTC_STATE must read proven."""
    script = '. "$1" || exit 3; ctc_owner_tenant "$2" >/dev/null 2>&1; printf "%s %s\\n" "${CTC_STATE:-}" "${CTC_TENANT:-}"'
    # The function leaves a bearer at $CTC_TMP/bearer.hdr on `proven`. This
    # check needs only the verdict, so it runs in a private directory that is
    # removed, bearer and all, as soon as the verdict is read.
    with tempfile.TemporaryDirectory(prefix="pins-ctc-") as tmp:
        env = dict(os.environ, CTC_TMP=tmp)
        p = subprocess.run(["bash", "-c", script, "pins", ctc_lib, repo], env=env,
                           capture_output=True, text=True, timeout=300, check=False)
    parts = p.stdout.strip().split()
    if len(parts) == 2 and parts[0] == "proven":
        return parts[1]
    return None


def live_reads(status_path: Path, coord_revive: str, ctc_lib: str) -> dict:
    tenant = owner_tenant(ctc_lib, "qontinui/qontinui-dev-notes")
    reads = {"owner_tenant": tenant, "documents": {}, "questions": []}
    if tenant is None:
        return reads  # no question read: pin UNKNOWN
    for name in SET_2026_12_07:
        kind, doc = name.split("/", 1)
        r = call(coord_revive, tenant, "coord_get_prompt_document", {"kind": kind, "name": doc})
        d = (r or {}).get("document") or {}
        body = d.get("body")
        reads["documents"][name] = None if body is None else {
            "version": d.get("current_version") or d.get("version"),
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}
    for q in parse_status(status_path.read_text(encoding="utf-8")):
        if q.get("unparseable"):
            reads["questions"].append({**q, "answer": None})
            continue
        ans = call(coord_revive, tenant, "coord_get_answer", {"question_id": q["id"]})
        reads["questions"].append({**q, "answer": ans})
    return reads


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--live", action="store_true")
    src.add_argument("--reads", type=Path)
    ap.add_argument("--status", type=Path, help="qontinui-dev-notes ledgers/horizon/STATUS.md")
    ap.add_argument("--coord-revive", help="path to coord-revive.sh")
    ap.add_argument("--ctc-lib", help="path to scripts/lib/coord-tenant-credential.sh")
    ap.add_argument("--save-reads", type=Path, help="also write the raw reads (for audit)")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.live:
        if not (args.status and args.coord_revive and args.ctc_lib):
            ap.error("--live needs --status, --coord-revive and --ctc-lib")
        reads = live_reads(args.status, args.coord_revive, args.ctc_lib)
    else:
        reads = json.loads(args.reads.read_text(encoding="utf-8"))
    if args.save_reads:
        args.save_reads.write_text(json.dumps(reads, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    result = decide(reads)
    args.out.write_text(json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"pins: {result['state']} drift={result['drift']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
