"""The pin check: which ratified versions a reading uses, and what proves it.

    # the caller resolved the owner (weekly/run.py, after ctc_owner_tenant):
    python -m pins.ratified --live --status <STATUS.md> --ctc-state "$CTC_STATE" \
        --owner-tenant "$CTC_TENANT" --ctc-note "$CTC_NOTE" --bearer-file "$CTC_TMP/bearer.hdr" \
        [--coord https://coord.qontinui.io] [--coord-revive <path>] --out pins.json
    # standalone: resolve the owner here, sourcing the library at a path passed in:
    python -m pins.ratified --live --status <STATUS.md> --ctc-lib <coord-tenant-credential.sh> \
        [--coord <url>] [--coord-revive <path>] --out pins.json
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
  `actor_class`, the actor class coord's own operator-input record holds for
  that answer. When that is null, `actor_class_unknown_reason` may say why. A
  coord that does not serve `actor_class` makes every "A" read `pin UNKNOWN`.
* `owner_tenant`: the tenant `ctc_owner_tenant` proves owns
  qontinui/qontinui-dev-notes, or null.
* `door` (live reads only): which door carried the reads, how many were sent
  and answered, and, when none answered, the reason. It is copied into
  `pins.json` so a run in which no door answered is never read as an ordinary
  `pin UNKNOWN`.

The door is passed in, never discovered: every read goes to coord's remote
MCP door `POST <coord>/mcp` under the owner tenant's bearer, read from a
header file (`Authorization: Bearer <token>`, as ctc_owner_tenant leaves it at
`$CTC_TMP/bearer.hdr`). Nothing depends on the working directory or on any
`.mcp.json`. The bearer is never printed, never on argv and never in
`pins.json`; the coord base must be https or loopback http, and a redirect is
not followed. `coord-revive.sh call` is used only for a read `/mcp` does not
serve to this principal, and its exit 8 makes that read UNKNOWN.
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


def door_proves_human(actor_class) -> bool | None:
    """Whether coord's record of the answering door proves a human.

    `human` proves one and `unknown` does not. Absent, null or any other value
    is a record that cannot be read (None, so pin UNKNOWN). `answered_by` may
    be free text the caller supplied and does not say which door wrote it, so
    it is never evidence.
    """
    if actor_class == "human":
        return True
    if actor_class == "unknown":
        return False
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
    answer = newest_a["answer"]
    actor_class = answer.get("actor_class")
    human = door_proves_human(actor_class)
    if human is None:
        why = answer.get("actor_class_unknown_reason")
        return finish(UNKNOWN, qset, reads,
                      [f"question {newest_a['id']} answered A but coord's actor_class for the answer is "
                       f"{actor_class!r}, neither 'human' nor 'unknown'" + (f" ({why})" if why else "")])
    return finish(PROVEN if human else NOT_PROVEN, qset, reads,
                  [f"newest A: question {newest_a['id']}, actor_class {actor_class!r}"])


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
    door = reads.get("door")
    if door is not None and not door.get("answered"):
        reasons = [f"no door answered: {door.get('reason')}"] + reasons
    out = {"state": state, "drift": drift, "set": qset, "documents": per_doc,
            "owner_tenant": reads.get("owner_tenant"),
            "questions": [{"id": q["id"], "status": (q.get("answer") or {}).get("status")} for q in
                          (reads.get("questions") or [])],
            "reasons": reasons}
    if door is not None:
        out["door"] = door
    return out


# --- live reads -------------------------------------------------------------------

DEFAULT_COORD = "https://coord.qontinui.io"
OWNER_REPO = "qontinui/qontinui-dev-notes"
CTC_STATES = ("proven", "refuted", "unknown")
READ_TIMEOUT = 60
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# coord's /mcp answers a tool closed to this principal with this structured
# error (crates/coord/src/mcp/mod.rs `masked_tool_refusal`), and a tool it does
# not serve at all with the text `unknown tool: <name>`.
NOT_SERVED = "tool_not_available_to_principal"


class DoorError(ValueError):
    """A door that cannot be used; the message never carries a credential."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not a hop: following one would carry the bearer elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# No proxy, whatever the environment names (a loopback-http door would otherwise hand the bearer to an http_proxy in
# cleartext), and no redirect.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
# A client name of our own: coord's edge (Cloudflare) answers urllib's default `Python-urllib/3.x` 403, error 1010.
_OPENER.addheaders = [("User-Agent", "qontinui-factory-evals-pins/1")]


def coord_base(url: str) -> str:
    """The coord base, refused unless https or loopback (a bearer is sent to it)."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname
    secure = parts.scheme == "https" and bool(host)
    loopback = parts.scheme == "http" and host in LOOPBACK_HOSTS
    if not (secure or loopback) or parts.username or parts.password or parts.query or parts.fragment:
        raise DoorError(f"coord base {url!r} is neither https nor loopback http; no bearer is sent to it")
    return url.rstrip("/")


def read_bearer(path: Path) -> str:
    """The token of the `Authorization: Bearer <token>` line of a header file (curl's `-H @file` grammar)."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DoorError(f"the bearer file {str(path)!r} is unreadable ({type(exc).__name__})") from None
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        if not sep or name.strip().lower() != "authorization":
            continue
        scheme, _, token = value.strip().partition(" ")
        token = token.strip()
        if scheme.lower() == "bearer" and token and not any(c.isspace() for c in token):
            return token
    raise DoorError(f"the bearer file {str(path)!r} carries no `Authorization: Bearer <token>` line")


def jwt_claim(token: str, name: str):
    """One claim of a JWT's payload, or None when the token is not a readable JWT.

    A JWT payload is base64, not encrypted; only the claim is returned, never the token.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:
        return None
    return claims.get(name) if isinstance(claims, dict) else None


class McpDoor:
    """coord's generic remote MCP door: `POST <coord>/mcp`, one JSON-RPC 2.0 `tools/call` per read.

    The route is `mcp_authed` in qontinui-coord `crates/coord/src/mcp/mod.rs`
    (read at 1d14ebd2): `require_jwt`, then `tools/call`, answered as
    `{"jsonrpc":"2.0","id":..,"result":{"content":[..],"isError":..,"structuredContent":{..}}}`
    over HTTP 200; a protocol fault is a JSON-RPC `error`. The bearer goes in a
    header only. A read /mcp does not serve to this principal falls back to
    `coord-revive.sh call` when one was given; its exit 8 (TENANT_MISMATCH,
    TENANT_UNKNOWN, TENANT_INVALID) makes that read UNKNOWN. A tool refusal that
    says `"retryable": true` is asked again, after each of RETRY_DELAYS.
    """

    RETRY_DELAYS = (2.0, 5.0)

    def __init__(self, coord: str, bearer: str, tenant: str, coord_revive: str | None = None):
        self.url = coord + "/mcp"
        self._bearer = bearer
        self.tenant = tenant
        self.coord_revive = coord_revive
        self.sent = self.answered = self.fallback = self.retries = 0
        self.failures: list[str] = []

    def _fail(self, tool: str, reason: str):
        self.failures.append(f"{tool}: {reason}")
        return None

    def call(self, tool: str, args: dict):
        """The `structuredContent` of one read, or None (UNKNOWN, never empty)."""
        self.sent += 1
        fallbacks = self.fallback
        for delay in (*self.RETRY_DELAYS, None):
            answer, retryable = self._call_once(tool, args)
            if not retryable or delay is None:
                self.fallback = min(self.fallback, fallbacks + 1)  # reads, not attempts
                return answer
            self.failures.pop()  # asked again: only the last answer is the read's outcome
            self.retries += 1
            time.sleep(delay)

    def _call_once(self, tool: str, args: dict):
        """(the read or None, whether coord refused it as retryable)."""
        msg = {"jsonrpc": "2.0", "id": self.sent, "method": "tools/call",
               "params": {"name": tool, "arguments": args}}
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode("utf-8"), method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "Authorization": f"Bearer {self._bearer}",
            "x-qontinui-transport": "remote_mcp", "x-qontinui-reporter": "factory-evals-pins"})
        try:
            with _OPENER.open(req, timeout=READ_TIMEOUT) as resp:
                body = json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return self._fail(tool, f"{self.url} answered HTTP {exc.code}"), False
        except urllib.error.URLError as exc:
            return self._fail(tool, f"{self.url} did not answer ({exc.reason})"), False
        except (OSError, ValueError) as exc:
            return self._fail(tool, f"{self.url} gave no readable answer ({type(exc).__name__})"), False
        if not isinstance(body, dict):
            return self._fail(tool, "the reply is not a JSON-RPC object"), False
        if body.get("error") is not None:
            err = body["error"] if isinstance(body["error"], dict) else {}
            return self._fail(tool, f"JSON-RPC error {err.get('code')}: {err.get('message')}"), False
        result = body.get("result")
        if not isinstance(result, dict):
            return self._fail(tool, "the reply carries no JSON-RPC result"), False
        structured = result.get("structuredContent")
        if result.get("isError"):
            text = " ".join(str(c.get("text", "")) for c in result.get("content") or [] if isinstance(c, dict))
            if (isinstance(structured, dict) and structured.get("error") == NOT_SERVED) \
                    or text.startswith("unknown tool:"):
                return self._fallback(tool, args)
            return (self._fail(tool, f"the tool refused: {text[:200]}"),
                    '"retryable":true' in "".join(text.split()))
        if not isinstance(structured, dict):
            return self._fail(tool, "the result carries no structuredContent"), False
        self.answered += 1
        return structured, False

    def _fallback(self, tool: str, args: dict):
        if not self.coord_revive:
            return self._fail(tool, "/mcp does not serve it to this principal, and no --coord-revive was given"), False
        self.fallback += 1
        env = dict(os.environ, QONTINUI_TENANT_ID=self.tenant)
        try:
            p = subprocess.run(["bash", self.coord_revive, "call", tool, json.dumps(args)], env=env,
                               capture_output=True, text=True, timeout=120, check=False)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return self._fail(tool, f"coord-revive call failed ({type(exc).__name__})"), False
        if p.returncode == 8:
            why = next((ln.strip() for ln in p.stderr.splitlines() if "TENANT_" in ln), "tenant refusal")
            return self._fail(tool, f"coord-revive call exit 8 ({why[:200]})"), False
        if p.returncode != 0:
            return self._fail(tool, f"coord-revive call exit {p.returncode}"), False
        try:
            body = json.loads(p.stdout)
        except json.JSONDecodeError:
            return self._fail(tool, "coord-revive call printed no JSON"), False
        if not isinstance(body, dict):
            return self._fail(tool, "coord-revive call printed JSON that is not an object"), False
        structured = body.get("structuredContent")
        if body.get("isError") or not isinstance(structured, dict):
            text = "".join(str(c.get("text", "")) for c in body.get("content") or [] if isinstance(c, dict))
            return (self._fail(tool, "coord-revive call returned no usable result"),
                    bool(body.get("isError")) and '"retryable":true' in "".join(text.split()))
        self.answered += 1
        return structured, False

    def report(self) -> dict:
        return {"transport": "remote_mcp", "url": self.url, "reads_sent": self.sent,
                "reads_answered": self.answered, "fallback_reads": self.fallback, "retries": self.retries,
                "answered": self.answered > 0, "failures": self.failures[:20],
                "reason": None if self.answered else
                (self.failures[0] + (f" (and {len(self.failures) - 1} more failed reads)"
                                     if len(self.failures) > 1 else "")
                 if self.failures else "no read was sent")}


def owner_from_ctc_lib(ctc_lib: str, coord: str, tmp: str) -> dict:
    """ctc_owner_tenant, sourced from `ctc_lib` and called directly in bash (never in `$(...)`).

    On `proven` the function leaves the owner tenant's bearer at
    `<tmp>/bearer.hdr`; the caller removes `tmp` once its reads are done.
    """
    script = ('. "$1" || { printf "unknown\\n\\nsourcing %s failed\\n" "$1"; exit 0; }\n'
              'ctc_owner_tenant "$2" >/dev/null 2>&1\n'
              'printf "%s\\n%s\\n%s\\n" "${CTC_STATE:-}" "${CTC_TENANT:-}" "${CTC_NOTE:-}"\n')
    env = dict(os.environ, CTC_TMP=tmp, CTC_COORD_URL=coord)
    try:
        p = subprocess.run(["bash", "-c", script, "pins", ctc_lib, OWNER_REPO], env=env,
                           capture_output=True, text=True, timeout=300, check=False)
        out = p.stdout
    except (subprocess.TimeoutExpired, OSError) as exc:
        out = f"unknown\n\nctc_owner_tenant did not finish ({type(exc).__name__})\n"
    state, tenant, note = (out.split("\n", 2) + ["", "", ""])[:3]
    return {"state": state.strip() or "unknown", "tenant": tenant.strip() or None,
            "note": " ".join(note.split()), "bearer_file": Path(tmp) / "bearer.hdr"}


def live_reads(status_path: Path, coord: str, owner: dict, coord_revive: str | None = None) -> dict:
    """Every read of the pin check, over the owner tenant's bearer; independent of the working directory.

    `owner` is `{"state", "tenant", "note", "bearer_file"}`: ctc_owner_tenant's
    CTC_STATE, CTC_TENANT and CTC_NOTE, and the header file holding the bearer
    it staged. `reads["door"]` says whether any door answered, and why not.
    """
    reads = {"owner_tenant": None, "documents": {}, "questions": []}
    blank = {"transport": "remote_mcp", "url": coord + "/mcp", "reads_sent": 0, "reads_answered": 0,
             "fallback_reads": 0, "retries": 0, "answered": False, "failures": []}
    state, tenant = owner.get("state"), owner.get("tenant")
    if state != "proven" or not tenant or not UUID.match(tenant):
        note = f": {owner['note']}" if owner.get("note") else ""
        reads["door"] = {**blank, "reason": f"the tenant that owns {OWNER_REPO} is not proven "
                                            f"(CTC_STATE={state}{note}); no read was sent"}
        return reads
    reads["owner_tenant"] = tenant
    try:
        bearer = read_bearer(Path(owner["bearer_file"]))
    except DoorError as exc:
        reads["door"] = {**blank, "reason": f"{exc}; no read was sent"}
        return reads
    claimed = jwt_claim(bearer, "tenant_id")
    if claimed is not None and str(claimed) != tenant:
        reads["door"] = {**blank, "reason": f"the bearer claims tenant {claimed}, not the owner tenant "
                                            f"{tenant}; no read was sent"}
        return reads
    door = McpDoor(coord, bearer, tenant, coord_revive)
    for name in SET_2026_12_07:
        kind, doc = name.split("/", 1)
        r = door.call("coord_get_prompt_document", {"kind": kind, "name": doc})
        d = (r or {}).get("document") or {}
        body = d.get("body")
        reads["documents"][name] = None if body is None else {
            "version": d.get("current_version") or d.get("version"),
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest()}
    for q in parse_status(status_path.read_text(encoding="utf-8")):
        if q.get("unparseable"):
            reads["questions"].append({**q, "answer": None})
            continue
        reads["questions"].append({**q, "answer": door.call("coord_get_answer", {"question_id": q["id"]})})
    reads["door"] = door.report()
    return reads


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--live", action="store_true")
    src.add_argument("--reads", type=Path)
    ap.add_argument("--status", type=Path, help="qontinui-dev-notes ledgers/horizon/STATUS.md")
    ap.add_argument("--coord", default=DEFAULT_COORD, help="coord base (https, or loopback http)")
    ap.add_argument("--bearer-file", type=Path,
                    help="header file with the owner tenant's `Authorization: Bearer` line ($CTC_TMP/bearer.hdr)")
    ap.add_argument("--owner-tenant", help="CTC_TENANT from the caller's ctc_owner_tenant")
    ap.add_argument("--ctc-state", choices=CTC_STATES, help="CTC_STATE from the caller's ctc_owner_tenant")
    ap.add_argument("--ctc-note", default="", help="CTC_NOTE from the caller's ctc_owner_tenant")
    ap.add_argument("--ctc-lib", help="path to scripts/lib/coord-tenant-credential.sh (standalone: resolve here)")
    ap.add_argument("--coord-revive", help="coord-revive.sh, only for a read /mcp does not serve")
    ap.add_argument("--save-reads", type=Path, help="also write the raw reads (for audit)")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.live:
        if not args.status:
            ap.error("--live needs --status")
        if bool(args.ctc_state) == bool(args.ctc_lib):
            ap.error("--live needs exactly one of --ctc-state (the caller resolved the owner) or --ctc-lib")
        if args.ctc_state == "proven" and not (args.owner_tenant and args.bearer_file):
            ap.error("--ctc-state proven needs --owner-tenant and --bearer-file")
        try:
            coord = coord_base(args.coord)
        except DoorError as exc:
            ap.error(str(exc))
        if args.ctc_state:
            owner = {"state": args.ctc_state, "tenant": args.owner_tenant, "note": args.ctc_note,
                     "bearer_file": args.bearer_file}
            reads = live_reads(args.status, coord, owner, args.coord_revive)
        else:
            with tempfile.TemporaryDirectory(prefix="pins-ctc-") as tmp:
                reads = live_reads(args.status, coord, owner_from_ctc_lib(args.ctc_lib, coord, tmp),
                                   args.coord_revive)
    else:
        reads = json.loads(args.reads.read_text(encoding="utf-8"))
    if args.save_reads:
        args.save_reads.write_text(json.dumps(reads, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    result = decide(reads)
    args.out.write_text(json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    door = result.get("door")
    if door is not None:
        if door["answered"]:
            print(f"pins: door {door['url']} answered {door['reads_answered']}/{door['reads_sent']} reads")
        else:
            print(f"pins: NO DOOR ANSWERED — {door['reason']}")
    print(f"pins: {result['state']} drift={result['drift']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
