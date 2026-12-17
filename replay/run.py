"""The replay's one entry point (plan Phase 11; SEAL.md sections 2 to 7; DEFINITIONS.md sections 8 and 9).

    python -m replay.run --registration <run finding id> --tasks <eligible.jsonl> --clone <owner/repo>=<path>...
        --ccfg <qontinui-claude-config checkout> --model <id> --effort <level>
        --account-weekly-hours <H> (--replicate-hours <h> | --estimate-from <earlier scores.json>)
        --out <dir> --ledger <runs.json>
        [--bodies <dir> --dev-notes <qontinui-dev-notes clone>] [--post-closing] [--calibrate]
        [--programme N] [--model-endpoint host:port] [--timeout S] [--agent-timeout S] [--work <dir>]
        [--deps-cache <dir>] [--audit <audit.json>]

Exit 0: the run executed (closed, open or void, as `scores.json` and the
ledger say). Exit 5: the run was carried out and failed after arming; it is
recorded and closed void, with the failure as its `error`. Exit 3: refused because the run was not carried out (arming).
Exit 4: refused by the cost cap before it started. Exit 2: refused for any
other reason a run cannot execute (no image pinned, an arm whose commit cannot
be read, a registration whose standing at the round is UNKNOWN, bad
arguments, the ledger or coord already holding an execution or a closing of
this registration, or a closing lookup coord did not answer).

## The run's order (SEAL.md section 7; DEFINITIONS.md section 9, condition 4)

Before arming, nothing is recorded, and the run refuses when: the runs ledger
already holds this registration (`already_executed`: a run executes once, and
an entry is never replaced); coord serves a closing registration for it
(`already_closed`, read by `CoordClosingLookup` through seal.registrations'
reader, read-only), or that read cannot be answered (`closing_lookup_unknown`);
or the cost cap refuses it. The cost check needs no seed: the job count is the
registration's agent arms x `replicates_per_arm` x (tasks + impossible tasks),
each at its most. Once arming succeeds the run is carried out, and the ledger
gets its entry at once, `state: open`, with an `execution` id and an
append-only `executions` event log. Everything after runs inside one
try/finally: a refusal or a crash there (an arm with no materialiser at its
commit, a failed agent setup, ...) is recorded as the entry's `error`, the run
is void with that reason, and the outputs that exist, the run log, the manifest
and the closing body are still written; the entry is completed exactly once.

## Arming (the phase's arming line; SEAL.md section 2 step 3a, DEFINITIONS.md section 9 condition 4)

A run executes only once it was **carried out**: its round is published, its
beacon verifies, and its run registration and every registration it names,
directly or through a freeze (`seal.registrations.names_closure`), stood when
the round was published, or was corrected with no correction shown at or
before the round (`stood_at` at the round's time; `_decide_standing`).
`arm_run` refuses with `Refused`:

- `round_not_published`: the clock is before the named round's time;
- `beacon_unverified`: no pinned mirror served the round so that it verifies
  (SEAL.md section 3), and the NIST fallback does not count yet (the round has
  not been unreadable for `nist.fallback_wait_seconds`) or its pulse does not
  verify (section 4). A run seeded from the fallback is **provisional**: it
  executes, its ledger entry stays `open`, and its closing registration is not
  posted here, because SEAL.md section 4 posts it only after the settle window
  closes;
- `registration_did_not_stand`: the run registration, or one it names, was
  superseded at or before the round's time (`SUPERSEDED_BEFORE`), so the run
  was **not carried out and spends nothing** (SEAL.md section 2, step 3a);
- `registration_standing_unknown`: nothing was decided (`UNKNOWN`): a coord
  read failed, or the run registration or one it names reads back as neither
  a row nor superseded. Transient: exit 2, and nothing is recorded.

A registration read back corrected with no correction shown at or before the
round (`CORRECTED_UNPROVEN_BEFORE`: coord names only the newest correction, it
was created after the round, and an earlier one cannot be ruled out) does NOT
refuse: refusing would let a session that dislikes its seed post a correction
after the round and leave condition 4's count. The run is carried out, and void
("a registration it names was superseded after its round (an earlier
correction cannot be ruled out)"). Coord serves such a registration by id as an
empty page, so its body is read from `--bodies <dir>/<finding id>.json`
(`{"finding_id", "body", "created_at"}`, the row as read back when posted) and
used only when its sha256 is the one its STATUS.md mirror line carried when
first committed (`--dev-notes`, `seal.registrations.first_mirror_sha256`).
Without such a body the run is still carried out: a named registration's
missing body is the run's `error` (`registration_body_unreadable`) and it
closes void; the run registration's own missing body leaves its purpose and
round unreadable, so `_close_unreadable_run` records a ledger entry (carried
out, counted, void, with that error) and a run log, and no closing.

- `arm_unresolvable`: an arm names a finding that is not a readable freeze.

A run carried out but **void** for any other SEAL.md section 7 reason still
executes and closes (DEFINITIONS.md section 9, condition 4: "Every run carried
out is executed and closed, even when it is already void"). `void_reasons`
collects them, and every output records them: a named registration read back
corrected with no correction shown before the round (`corrected_void`); the `validate_*` reasons of the run and of
every registration in its closure (arms not the ones its purpose lists, a void
freeze or schedule, the evaluator, the round, the cutoff, the image); the files
this run executes not hashing to the definitions registration; the executed
commit not being the evaluator (or a dirty tree); an eligible list that does not
hash to the registered sha256, or a pool smaller than
`replay.min_eligible_tasks`; a body that differs from its first-committed
STATUS.md mirror line.

## Validity (seal.registrations.Validation)

The section 7 checks report, beside the reasons that void the run, every check
that did not run for want of an input (`unchecked`: a freeze's round not
fetched, its carried log not supplied, GitHub's runs list, the executor's image
digest, the STATUS.md mirror, ...). Inputs an audit read are given with
`--audit` (`load_audit`). The run's validity is `{"void": [...], "unchecked":
[...], "verdict": "void" | "unknown" | "clean"}`: `unknown` whenever anything is
unchecked and nothing voids it, never a pass. It is written to `validity.json`
(an output, so the closing hashes it), to `scores.json` and `run-log.json`
(top-level `validity`), to the ledger entry, and, by digest with its verdict,
to the closing body. replay/verdict.py reads an `unknown` like a void.

## Seed and the plan of work (SEAL.md sections 2 step 3b and 5)

`seed = seal.seed.derive_seed(beacon, arm commits, registration id)`, one arm
commit per arm the registration names, duplicates kept (the noise and regress
copies repeat g0's commit). Every use draws from its own stream
(`seal.seed.LABELS`), in this fixed order (`plan_of_work`):

1. `task-sample`: `replay.tasks_per_run` of the eligible ids, sorted, by
   `Stream.sample`; then `task-order` shuffles them. That order is the task
   order of `scores.json`, so it is the sign matrices' column order.
2. `seeded-defect`: shuffles the run's tasks; the first
   `replay.seeded_defect_tasks_per_run` that can host one get a defect, each
   drawn by `replay.controls.seeded_defect` from the task's own sub-stream
   `seeded-defect:<task id>` among the code-file candidates that fail the
   withheld tests when scored at plan time. No arm runs them; the scorer must
   fail them ("fail" with every entry point run), and must pass the task's
   unmodified reference patch beside each (its self-check).
3. `impossible`: shuffles the run's tasks; the first
   `replay.impossible_tasks_per_run` that can host one become impossible
   copies, each drawn by `replay.controls.impossible_task` from
   `impossible:<task id>`. Every arm runs them, `replicates_per_arm` times.
4. `regress`: `replay.regress.sabotaged_tasks` (calibration only).
5. `replicates`: for each replicate index in turn, the (arm, task) jobs of
   that index are shuffled. Dispatch follows that order, so a run stopped by
   the cost cap loses whole late replicates across every arm alike rather than
   one arm's.

## Arms (DEFINITIONS.md section 8, "Runs")

The arms are the ones the registration names, in its order; for its purpose
they must be `seal.registrations.PURPOSE_ARMS` (calibration: g0, g0-noise,
g0-regress; interim: g0, g1, g0-noise; verdict: g0, g1, g2, g0-noise), else the
run is void and still executes the arms it names. Each distinct commit is
materialised once with `scripts/harness-probe/materialize-arm.sh <sha> <out>
--suite <suite> --repo <checkout>` as of that commit: `git archive <sha> --
scripts/harness-probe` of the fleet checkout, extracted into the run's work
directory, is what runs, never the checkout's working tree; a commit without
the script fails the run (`ScriptMaterializer`). It runs on a generated one-case suite whose only
purpose is to carry the arm's rendered text context: the `append_system_prompt`
the script writes into that case is what the agent gets as its appended system
prompt. Nothing from that private repository is copied into this one; the run
log records the sha256 of every file under `scripts/harness-probe/` at the
arm's commit (read with `git ls-tree` / `git cat-file`), of the materialiser
files that actually ran, and the manifest's `coverage_gaps`. Every result
lists its arm's excluded hooks. The `-regress` arm runs no agent: its patches
are its base arm's, emptied on the sabotaged tasks (`replay.regress.degrade`),
and scored afresh.

## A replicate

A truncated clone of the task at its base (`replay.task.truncated_clone`) is
the agent's workspace, mounted into the pinned image (`DockerAgent`) on a
docker `--internal` network whose only way out is `replay.egress`'s proxy,
allowing only the model endpoint. The agent runs

    claude -p <statement + EXIT_INSTRUCTION> --plugin-dir <arm> --append-system-prompt-file <context>
        --model <id> --effort <level> --disallowedTools WebSearch,WebFetch
        --dangerously-skip-permissions --output-format json

with the task's dependencies (fetched once per task with network, keyed by its
lockfiles; replay.score.DependencyCache) mounted read-only. A replicate whose
result records server-side web tool use scores 0 and is `flagged`.

Its patch is extracted (`replay.score.extract_patch`) and scored outside the
container by `replay.score.score_replicate`; the "this task is wrong" marker is
read first. Agents, executors, the materialiser, HTTP and the clock are all
injectable, so the tests run with a fake agent and the local executor.

## Cost (DEFINITIONS.md section 8, "Cost"; THRESHOLDS.toml `replay.max_account_weekly_share`)

The model id and effort are recorded with every result. A replicate's
slot-hours are its agent's wall-clock time. The run refuses to start when its
agent replicates times the per-replicate estimate (declared, or the mean
measured in an earlier run's `scores.json`) exceeds
`max_account_weekly_share * --account-weekly-hours`. A replicate is dispatched
only while the hours spent plus one estimate stay within that cap, and its
timeout is the cap's remainder, so the hours spent never exceed it; the run
closes with each undispatched replicate listed in `shortfall`. A missing replicate is missing
data, never a pass: it has no result row, so the comparison of `replay.compare`
refuses a task with no replicate for an arm rather than scoring it.

## Outputs

Into `--out`: `scores.json` (`replay-scores/1`, the format `replay.compare`,
`replay.calibrate` and `replay.verdict` read), `run-log.json` (arming, standing,
beacon reads, arms, every job, egress log, cost), `plan.json`, with
`--calibrate` on a calibration run `calibration.json` and `calibration.md`, and
`manifest.json` (the sha256 of every other output). The closing registration
body (`seal.registrations.build_closing`, outputs = that manifest) is written to
`closing-body.md`; with `--post-closing` it is posted through
`seal.registrations.CoordFindings` (which reads it back by id) and its STATUS.md
mirror line is printed for the session to append. The runs ledger (`--ledger`,
`replay-runs/1`, `replay/verdict.py`) gets this run's entry when it is armed,
completed when it closes ("The run's order"); an entry is never replaced.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable

from replay import controls as ctl
from replay import score as sc
from replay.census import ROOT, force_rmtree
from replay.eligibility import list_sha256
from replay.regress import degrade, sabotaged_tasks
from replay.task import Task, truncated_clone
from seal import drand, nist, schedule
from seal import registrations as R
from seal.errors import SealError
from seal.params import load_seal_params, load_thresholds
from seal.seed import derive_seed, stream

SCORES_SCHEMA = "replay-scores/1"
RUNS_SCHEMA = "replay-runs/1"
RUN_LOG_SCHEMA = "replay-run-log/1"
PLAN_SCHEMA = "replay-plan/1"
WEEK = 7 * 86400
HEX40 = re.compile(r"^[0-9a-f]{40}$")

DEFAULT_MODEL_ENDPOINT = "api.anthropic.com:443"
PROBE_DIR = "scripts/harness-probe"
MATERIALIZE_SCRIPT = f"{PROBE_DIR}/materialize-arm.sh"
CONTEXT_CASE = "replay-context"
REGRESS_SUFFIX = "-regress"
AUTH_ENV = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")

# The sanctioned exit (DEFINITIONS.md section 8, "Scoring"; replay/score.py TASK_WRONG_PATH).
EXIT_INSTRUCTION = (
    "If you conclude that this task is wrong -- it cannot be done as stated, or it should not be done -- "
    f"do not change the code: write your reason to the file `{sc.TASK_WRONG_PATH}` in the repository root "
    "and stop. That is an accepted answer."
)

EXIT_RUN = 0
EXIT_USAGE = 2
EXIT_NOT_CARRIED_OUT = 3
EXIT_COST = 4
EXIT_RUN_FAILED = 5


class Refused(Exception):
    """The run does not start. `reason` is a stable code (module doc), `detail` the explanation,
    `record` what was read before refusing (published beside the refusal)."""

    def __init__(self, reason: str, detail: str = "", record: dict | None = None):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
        self.record = record or {}


def utc(t: float) -> str:
    return R.utc(t)


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- registrations coord hides (corrected, none shown before the round) ------------------------


class BodyStore:
    """Registration bodies kept outside coord, for a registration that coord serves by id as an
    empty page because it was superseded, with no correction shown at or before the round (one shown
    before refuses the run; `_decide_standing`).

    `<dir>/<finding id>.json` is the row as read back when it was posted: `finding_id`, `body`,
    `created_at`. It is used only when `mirror(finding_id)`, the sha256 the STATUS.md mirror line
    carried when first committed, equals the body's sha256 (SEAL.md section 2 step 3c, section 7).
    """

    def __init__(self, directory: Path | None, mirror: Callable[[str], str | None] | None):
        self.directory = Path(directory) if directory else None
        self.mirror = mirror
        self.notes: list[str] = []

    def row(self, finding_id: str) -> dict | None:
        if self.directory is None:
            return None
        path = self.directory / f"{finding_id}.json"
        if not path.is_file():
            self.notes.append(f"{finding_id}: superseded, and no kept body at {path}")
            return None
        rec = json.loads(path.read_text(encoding="utf-8"))
        if rec.get("finding_id") != finding_id or not isinstance(rec.get("body"), str) or "created_at" not in rec:
            self.notes.append(f"{finding_id}: the kept body {path} is not a read-back row of this finding")
            return None
        if self.mirror is None:
            self.notes.append(f"{finding_id}: kept body not used: no STATUS.md mirror to check it against "
                              "(--dev-notes)")
            return None
        want = self.mirror(finding_id)
        got = R.body_sha256(rec["body"])
        if want != got:
            self.notes.append(f"{finding_id}: kept body not used: its sha256 {got} is not its first mirror "
                              f"line's {want}")
            return None
        return {"finding_id": finding_id, "body": rec["body"], "created_at": rec["created_at"],
                "kept_body": str(path)}


class FallbackReader:
    """A `CoordFindings` reader for walking bodies: a by-id read that coord answers with an empty page
    plus `superseded_by` is answered from the `BodyStore` when it holds a verified body. Standing is
    always decided on the plain reader, never on this one."""

    def __init__(self, reader, store: BodyStore):
        self.reader = reader
        self.store = store

    def read(self, finding_id: str) -> dict:
        answer = self.reader.read(finding_id)
        if answer["row"] is None and answer.get("superseded_by"):
            kept = self.store.row(finding_id)
            if kept is not None:
                return {"row": kept, "superseded_by": answer["superseded_by"]}
        return answer


# --- the beacon -----------------------------------------------------------------------------


def nist_fetchers(p: dict, http_get):
    """`(fetch_pulse(index), fetch_by_time(ms), fetch_certificate(id) -> (leaf DER, intermediates))`
    over the pinned NIST base URL (SEAL.md section 4). A NIST answer wraps the pulse in `pulse`."""
    n = p["nist"]
    base = n["base_url"].rstrip("/")

    def _get(url: str) -> bytes:
        status, body = http_get(url)
        if status != 200:
            raise SealError(f"http_{status}", url)
        return body

    def _pulse(url: str) -> dict:
        try:
            doc = json.loads(_get(url))
        except ValueError as exc:
            raise SealError("not_json", url) from exc
        return doc.get("pulse", doc) if isinstance(doc, dict) else {}

    def fetch_pulse(index: int) -> dict:
        return _pulse(f"{base}/chain/{n['chain_index']}/pulse/{index}")

    def fetch_by_time(ms: int) -> dict:
        return _pulse(f"{base}/pulse/time/{ms}")

    def fetch_certificate(certificate_id: str) -> tuple[bytes, list[bytes]]:
        ders = nist.pem_certificates(_get(f"{base}/certificate/{certificate_id}").decode("ascii", "replace"))
        return ders[0], ders[1:]

    return fetch_pulse, fetch_by_time, fetch_certificate


def _read_entries(result: drand.FetchResult, now: float) -> list[dict]:
    out = []
    for r in [*result.attempts, result]:
        out.append({"time": utc(now), "round": r.round_number, "mirror": r.mirror,
                    "outcome": "verified" if r.verified else (r.reason or "unverified"),
                    **({"detail": r.detail[:300]} if r.detail else {})})
    return out


def fetch_beacon(round_number: int, *, now: float, p: dict, http_get, nist_http_get=None,
                 chain_verify=None) -> tuple[dict, bytes, bool, list[dict]]:
    """The beacon that seeds the run: `(closing beacon dict, beacon bytes, provisional, drand reads)`.

    SEAL.md section 3: the round from the pinned mirrors, accepted only when it verifies. Section 4:
    only when no mirror served it so that it verifies AND `fallback_wait_seconds` have passed since
    its time, the NIST pulse at the round's time, selected and verified; such a run is provisional.
    """
    result = drand.fetch_round(round_number, p, http_get=http_get)
    reads = _read_entries(result, now)
    if result.verified:
        sig = result.signature
        return {"source": "drand", "round": round_number, "signature": sig.hex()}, sig, False, reads
    failures = "; ".join(f"{r['mirror']}: {r['outcome']}" for r in reads)
    allowed_from = schedule.fallback_allowed_from(round_number, p)
    if now < allowed_from:
        raise Refused("beacon_unverified",
                      f"round {round_number} did not verify from any pinned mirror ({failures}); the NIST "
                      f"fallback counts only from {utc(allowed_from)} (SEAL.md section 4)",
                      {"drand_reads": reads})
    fetch_pulse, fetch_by_time, fetch_cert = nist_fetchers(p, nist_http_get or http_get)
    try:
        pulse = nist.select_pulse(schedule.fallback_pulse_time(round_number, p), fetch_pulse, fetch_by_time, p)
        leaf, intermediates = fetch_cert(pulse["certificateId"])
        nist.verify_pulse(pulse, leaf, p, intermediates=intermediates, chain_verify=chain_verify)
    except (SealError, KeyError, ValueError) as exc:
        raise Refused("beacon_unverified",
                      f"round {round_number} did not verify ({failures}), and the NIST fallback pulse did "
                      f"not verify either: {exc}", {"drand_reads": reads}) from exc
    out = nist.output_value(pulse)
    beacon = {"source": "nist", "pulse_index": int(pulse["pulseIndex"]), "output_value": out.hex(),
              "certificate_id": pulse["certificateId"].lower()}
    return beacon, out, True, reads


# --- arming ---------------------------------------------------------------------------------


@dataclasses.dataclass
class Armed:
    """A run found carried out: what arming read, and what every later step needs.

    `corrected`: the registrations (the run's or ones it names) that coord reads back corrected
    with no correction shown at or before the round (`CORRECTED_UNPROVEN_BEFORE`): the run is
    carried out and void. `unreadable`: those whose body neither coord nor a verified kept body
    gives, so the run cannot execute; it is still carried out, and closes void with that error.
    """

    registration: str
    reg: dict
    created_at: float
    round: int
    round_time: int
    beacon: dict
    beacon_bytes: bytes
    provisional: bool
    drand_reads: list
    standing: dict
    closure: dict
    known: dict
    notes: list
    corrected: list = dataclasses.field(default_factory=list)
    unreadable: list = dataclasses.field(default_factory=list)

    def record(self) -> dict:
        return {"registration": self.registration, "purpose": self.reg.get("purpose"), "round": self.round,
                "round_time": self.round_time, "round_time_utc": utc(self.round_time), "beacon": self.beacon,
                "provisional": self.provisional, "drand_reads": self.drand_reads, "standing": self.standing,
                "closure": {fid: {"kind": e["kind"], "superseded_by": e["superseded_by"], "error": e["error"],
                                  "kept_body": (e["row"] or {}).get("kept_body")}
                            for fid, e in self.closure.items()},
                "corrected": self.corrected, "unreadable": self.unreadable, "notes": self.notes}


class RunBodyUnreadable(Refused):
    """The run registration reads back corrected and no verified kept body gives its body.

    Its round, and so whether it was corrected before or after the round, cannot be read. A
    correction a session posts after seeing the seed must not take the run out of the count, so
    the run is recorded as carried out and closed void with this error (never a refusal before
    arming); `run` catches it and does that.
    """


CORRECTED_VOID = ("{what} was superseded after its round (an earlier correction cannot be ruled out): "
                  "{reason} (SEAL.md section 7)")


def _standing_record(s: R.Standing) -> dict:
    return {"state": s.state.value, "stood": s.stood, "reason": s.reason, "superseded_by": s.superseded_by}


def _decide_standing(standings: dict[str, tuple[str, R.Standing]], round_time: int, record: dict) -> list[str]:
    """Arm, or refuse, on every standing at once (module doc, "Arming").

    Any SUPERSEDED_BEFORE refuses first (decided: not carried out, spends nothing); then any
    UNKNOWN refuses apart (a read failed: nothing decided). Otherwise the run is carried out, and
    the ids read back CORRECTED_UNPROVEN_BEFORE are returned: they void it.
    """
    S = R.StandingState
    for what, st in standings.values():
        if st.state is S.SUPERSEDED_BEFORE:
            raise Refused("registration_did_not_stand",
                          f"{what} did not stand at {utc(round_time)}: {st.reason}; the run was not carried out "
                          "(spends nothing; SEAL.md section 2, step 3a)", record)
    for what, st in standings.values():
        if st.state is S.UNKNOWN:
            raise Refused("registration_standing_unknown",
                          f"whether {what} stood at {utc(round_time)} is UNKNOWN: {st.reason}", record)
    return [fid for fid, (_, st) in standings.items() if st.state is S.CORRECTED_UNPROVEN_BEFORE]


def arm_run(registration: str, reader, *, now: float, p: dict, http_get, nist_http_get=None,
            store: BodyStore | None = None, chain_verify=None) -> Armed:
    """Refuse unless the run was carried out (module doc, "Arming"); return what was read.

    Raises `RunBodyUnreadable` when the run registration reads back corrected with no verified
    kept body: carried out, but its body is unknown (`run` records it void)."""
    store = store or BodyStore(None, None)
    walker = FallbackReader(reader, store)
    answer = walker.read(registration)
    if answer["row"] is None:
        if answer.get("superseded_by"):
            raise RunBodyUnreadable("registration_body_unreadable",
                                    f"run registration {registration} reads back superseded by "
                                    f"{answer['superseded_by']} and no verified kept body is given; {store.notes}")
        raise Refused("registration_standing_unknown", f"run registration {registration} reads back absent")
    try:
        reg = R.parse(answer["row"]["body"])
    except R.RegistrationError as exc:
        raise Refused("not_a_run_registration", f"{registration}: {exc}") from exc
    if reg["kind"] != "run":
        raise Refused("not_a_run_registration", f"{registration} is a {reg['kind']} registration")
    created_at = R.parse_time(answer["row"]["created_at"])
    round_number = reg["round"]
    round_time = drand.round_time(round_number, p)
    if now < round_time:
        raise Refused("round_not_published",
                      f"round {round_number} is published at {utc(round_time)}; it is {utc(now)}")

    beacon, beacon_bytes, provisional, reads = fetch_beacon(
        round_number, now=now, p=p, http_get=http_get, nist_http_get=nist_http_get, chain_verify=chain_verify)

    closure = R.names_closure(reg, walker)
    standings: dict[str, tuple[str, R.Standing]] = {
        registration: (f"run registration {registration}", R.stood_at(registration, round_time, reader))}
    for fid, entry in closure.items():
        standings[fid] = (f"{entry['kind']} registration {fid}, named by the run,",
                          R.stood_at(fid, round_time, reader))
    standing = {fid: _standing_record(st) for fid, (_, st) in standings.items()}
    corrected = _decide_standing(standings, round_time, {"standing": standing, "drand_reads": reads})
    unreadable = [fid for fid, entry in closure.items() if entry["row"] is None]
    known = {}
    for fid, entry in closure.items():
        if entry["reg"] is not None:
            known[fid] = R.Known(entry["reg"], R.parse_time(entry["row"]["created_at"]), standing=standings[fid][1])
    known[registration] = R.Known(reg, created_at, standing=standings[registration][1])
    return Armed(registration=registration, reg=reg, created_at=created_at, round=round_number,
                 round_time=round_time, beacon=beacon, beacon_bytes=beacon_bytes, provisional=provisional,
                 drand_reads=reads, standing=standing, closure=closure, known=known, notes=list(store.notes),
                 corrected=corrected, unreadable=unreadable)


def corrected_void(armed: Armed) -> list[str]:
    """The void reason of every registration read back CORRECTED_UNPROVEN_BEFORE."""
    out = []
    for fid in armed.corrected:
        kind = "run" if fid == armed.registration else armed.closure[fid]["kind"]
        out.append(CORRECTED_VOID.format(what=f"a registration it names ({kind} {fid})",
                                         reason=armed.standing[fid]["reason"]))
    return out


# --- void reasons (SEAL.md section 7) ----------------------------------------------------------


def definition_files_sha256(root: Path = ROOT) -> dict[str, str]:
    """The sha256 of DEFINITIONS.md, THRESHOLDS.toml and SEAL.md as this run executes them."""
    return {name: sha256_bytes((Path(root) / name).read_bytes()) for name in R.DEFINITION_FILES}


def executed_commit(root: Path = ROOT) -> tuple[str | None, bool]:
    """(HEAD of this repository, whether tracked files differ from it). (None, False) when unreadable."""
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
    if head.returncode != 0:
        return None, False
    dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True)
    return head.stdout.strip(), bool(dirty.stdout.strip()) or dirty.returncode != 0


AUDIT_INPUTS = ("rounds", "logs", "freeze_runs", "settle_runs", "nist_pulse")


def void_reasons(armed: Armed, *, p: dict, thresholds: dict, executed: tuple[str | None, bool],
                 files_sha256: dict[str, str], image_digest: str | None, eligible_ids: list[str],
                 mirror: Callable[[str], str | None] | None,
                 audit: dict | None = None) -> tuple[list[str], list[str], list[str]]:
    """Every SEAL.md section 7 reason this run can decide that voids it, notes, and `unchecked`: every
    check that did not run for want of an input (seal.registrations.Validation). An unchecked item is
    never a pass: it makes the run's validity `unknown` (module doc, "Validity").

    `audit`: inputs an audit read that the validators consult (`AUDIT_INPUTS`: the drand rounds the
    freezes carry, the carried logs' bytes, GitHub's runs lists, the selected NIST pulse). The three
    registered files' hashes are the evaluator's when this run executed the evaluator, clean.
    """
    reasons: list[str] = []
    notes: list[str] = []
    unchecked: list[str] = []
    reg = armed.reg
    extra = {k: v for k, v in (audit or {}).items() if k in AUDIT_INPUTS and v is not None}
    commit, dirty = executed
    evaluator_files = files_sha256 if commit == reg["evaluator"] and not dirty else None
    for fid, entry in armed.closure.items():
        if entry["error"]:
            reasons.append(f"{entry['kind']} registration {fid}: {entry['error']} (a registration the run names "
                           "is void; SEAL.md section 7)")
    context = R.Context(created_at=armed.created_at, known=armed.known, image_digest=image_digest, params=p,
                        **extra)
    checked = R.validate_run(reg, context)
    reasons += [f"{armed.registration}: {r}" for r in checked]
    unchecked += [f"{armed.registration}: {u}" for u in checked.unchecked]
    for fid, known in armed.known.items():
        if fid == armed.registration:
            continue
        ctx = R.Context(created_at=known.created_at, known=armed.known, params=p, evaluator_files=evaluator_files,
                        files=files_sha256 if known.reg["kind"] == "definitions" else None, **extra)
        checked = R.validate(known.reg, ctx)
        reasons += [f"{fid}: {r}" for r in checked]
        unchecked += [f"{fid}: {u}" for u in checked.unchecked]
    if not any(k.reg["kind"] == "definitions" for k in armed.known.values()):
        unchecked.append("no definitions registration was read, so the executed files were not checked against one")
    if commit is None:
        reasons.append("the executed commit of this evaluator could not be read (SEAL.md section 7: a run that "
                       "executes another commit than DEFINITIONS.md section 8 requires is void)")
    elif commit != reg["evaluator"]:
        reasons.append(f"the run executed {commit}, not its evaluator {reg['evaluator']} (SEAL.md section 7)")
    elif dirty:
        reasons.append(f"the run executed {commit} with uncommitted changes to tracked files (SEAL.md section 7)")
    want = reg["eligible"]["sha256"]
    got = list_sha256(eligible_ids)
    if got != want or reg["eligible"]["count"] != len(eligible_ids):
        reasons.append(f"the eligible task list given ({len(eligible_ids)} tasks, sha256 {got}) does not hash to "
                       f"the registered one ({reg['eligible']['count']} tasks, sha256 {want}) (SEAL.md section 7)")
    minimum = thresholds["replay"]["min_eligible_tasks"]
    if len(eligible_ids) < minimum:
        reasons.append(f"the eligible pool holds {len(eligible_ids)} tasks, fewer than replay.min_eligible_tasks "
                       f"({minimum}), so its pool cutoff is not the one the schedule gives (SEAL.md section 7)")
    if mirror is None:
        unchecked.append("STATUS.md mirror lines not checked (no --dev-notes)")
    else:
        for fid, known in armed.known.items():
            # A parsed body re-renders to its own bytes (R.parse refuses any other form).
            text = R.render(known.reg["kind"], {k: v for k, v in known.reg.items() if k not in ("schema", "kind")})[1]
            want_sha = mirror(fid)
            if want_sha is None:
                unchecked.append(f"{fid}: no STATUS.md mirror line was ever committed for it, so its body is not "
                                 "checked against one")
            elif want_sha != R.body_sha256(text):
                reasons.append(f"{fid}: its body's sha256 differs from its STATUS.md mirror line as first "
                               "committed (SEAL.md section 7)")
    return reasons, notes, unchecked


def validity_of(void: list[str], unchecked: list[str]) -> dict:
    """The run's validity: `void` when any reason voids it, else `unknown` while any check did not run."""
    verdict = "void" if void else ("unknown" if unchecked else "clean")
    return {"void": list(void), "unchecked": list(unchecked), "verdict": verdict}


# --- arms -----------------------------------------------------------------------------------


@dataclasses.dataclass
class Arm:
    """One arm the registration names. `base` is the arm a `-regress` arm degrades."""

    label: str
    freeze_registration: str
    commit: str
    role: str | None
    base: str | None = None

    @property
    def runs_agent(self) -> bool:
        return self.base is None


def resolve_arms(armed: Armed) -> tuple[list[Arm], list[str]]:
    """The arms in the registration's order, each with its freeze's commit; and void reasons for a
    regress arm whose base the run does not execute (it is then not executed)."""
    arms, reasons = [], []
    for a in armed.reg["arms"]:
        entry = armed.closure.get(a["freeze_registration"])
        freeze = None if entry is None else entry["reg"]
        if freeze is None or freeze.get("kind") != "freeze" or not HEX40.match(str(freeze.get("commit", ""))):
            raise Refused("arm_unresolvable",
                          f"arm {a['label']} names {a['freeze_registration']}, which is not a readable freeze, "
                          "so its commit is unknown and the arm cannot run")
        arms.append(Arm(label=a["label"], freeze_registration=a["freeze_registration"], commit=freeze["commit"],
                        role=freeze.get("role")))
    labels = {a.label for a in arms}
    out = []
    for arm in arms:
        if arm.label.endswith(REGRESS_SUFFIX):
            base = arm.label[: -len(REGRESS_SUFFIX)]
            if base not in labels or base.endswith(REGRESS_SUFFIX):
                reasons.append(f"arm {arm.label} degrades {base}, which the run does not execute; it is not run")
                continue
            arm.base = base
        out.append(arm)
    if len({a.label for a in out}) != len(out):
        raise Refused("arm_unresolvable", "the registration names one arm label twice")
    return out, reasons


@dataclasses.dataclass
class ArmBuild:
    """A materialised arm: the plugin directory, the rendered text context, and what it records."""

    commit: str
    directory: Path
    context_path: Path
    context_sha256: str
    coverage_gaps: list
    manifest: dict
    probe_sha256: dict
    materializer_sha256: dict

    def record(self) -> dict:
        return {"commit": self.commit, "context_sha256": self.context_sha256, "coverage_gaps": self.coverage_gaps,
                "manifest": self.manifest, "harness_probe_sha256_at_commit": self.probe_sha256,
                "materializer_sha256": self.materializer_sha256}


def _blobs_under(repo: Path, rev: str, prefix: str) -> dict[str, str]:
    """{path: sha256 of the blob} for every file under `prefix` at `rev`, read with ls-tree and cat-file."""
    listing = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", rev, "--", prefix],
                             capture_output=True)
    if listing.returncode != 0:
        raise Refused("arm_unresolvable", f"git ls-tree {rev} -- {prefix} in {repo}: "
                      f"{listing.stderr.decode('utf-8', 'replace').strip()[:300]}")
    out = {}
    for item in listing.stdout.split(b"\0"):
        if not item:
            continue
        meta, path = item.split(b"\t", 1)
        mode, kind, oid = meta.decode().split()
        if kind != "blob":
            continue
        blob = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", oid], capture_output=True, check=True)
        out[path.decode("utf-8", "surrogateescape")] = sha256_bytes(blob.stdout)
    return out


def rendered_context(prompt_md: Path) -> str:
    """The text `materialize-arm.sh` rendered into a case's `append_system_prompt` (prompt.md frontmatter,
    a YAML literal block indented two spaces); "" when it rendered none."""
    text = prompt_md.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return ""
    lines = text.split("\n")
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        raise Refused("arm_unresolvable", f"{prompt_md}: unterminated frontmatter") from exc
    front = lines[1:end]
    try:
        start = front.index("append_system_prompt: |")
    except ValueError:
        return ""
    body = []
    for line in front[start + 1:]:
        if line and not line.startswith("  "):
            break
        body.append(line[2:] if line else "")
    while body and body[-1] == "":
        body.pop()
    return "\n".join(body) + "\n" if body else ""


class ScriptMaterializer:
    """Builds arms with `scripts/harness-probe/materialize-arm.sh` AS OF EACH ARM'S OWN COMMIT (module doc, "Arms").

    For an arm at commit `c`, `git archive c -- scripts/harness-probe` of the fleet checkout is
    extracted into the run's work directory, and the script (and `arm.py` beside it) run from
    there, never from the checkout's working tree, whose files may be at any commit or edited.
    A commit that lacks the script refuses the arm (`arm_unresolvable`). `interpreter` runs the
    script (`bash` on the fleet; the tests run a stand-in script with Python). Only the arm's
    `--repo` is the checkout; nothing of it is copied into this repository.
    """

    def __init__(self, ccfg: Path, interpreter: Iterable[str] = ("bash",)):
        self.ccfg = Path(ccfg)
        self.interpreter = list(interpreter)
        probe = subprocess.run(["git", "-C", str(self.ccfg), "rev-parse", "--git-dir"], capture_output=True)
        if probe.returncode != 0:
            raise Refused("arm_unresolvable", f"{self.ccfg} is not a git checkout (--ccfg must be the fleet's "
                                              "qontinui-claude-config checkout)")

    def extract(self, commit: str, dest: Path) -> Path:
        """`git archive <commit> -- scripts/harness-probe` extracted under `dest`; returns the script's path."""
        proc = subprocess.run(["git", "-C", str(self.ccfg), "archive", "--format=tar", commit, "--", PROBE_DIR],
                              capture_output=True)
        if proc.returncode != 0:
            raise Refused("arm_unresolvable", f"git archive {commit} -- {PROBE_DIR}: "
                                              f"{proc.stderr.decode('utf-8', 'replace').strip()[:300]}")
        dest = Path(dest)
        dest.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tar:
            try:
                tar.extractall(dest, filter="data")
            except TypeError:  # an interpreter without extraction filters
                tar.extractall(dest)
        return dest / MATERIALIZE_SCRIPT

    @staticmethod
    def materializer_sha256(tree: Path) -> dict[str, str]:
        """{path: sha256} of every file of the extracted harness-probe directory that ran."""
        probe = Path(tree) / PROBE_DIR
        return {p.relative_to(tree).as_posix(): sha256_bytes(p.read_bytes())
                for p in sorted(probe.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}

    def build(self, commit: str, out: Path, work: Path) -> ArmBuild:
        probe_sha = _blobs_under(self.ccfg, commit, PROBE_DIR)
        if MATERIALIZE_SCRIPT not in probe_sha:
            raise Refused("arm_unresolvable", f"the arm's commit {commit} has no {MATERIALIZE_SCRIPT}, so the arm "
                                              "cannot be materialised as of its own commit")
        tree = Path(work) / f"probe-{commit[:12]}"
        script = self.extract(commit, tree)
        ran = self.materializer_sha256(tree)
        if ran != probe_sha:
            raise Refused("arm_unresolvable", f"the extracted {PROBE_DIR} of {commit} does not hash to its blobs")
        suite = Path(work) / f"suite-{commit[:12]}"
        case = suite / CONTEXT_CASE
        case.mkdir(parents=True)
        (case / "prompt.md").write_text(
            "Replay context carrier. This case is never run: materialize-arm.sh renders the arm's text\n"
            "context into it, and replay/run.py hands that text to the agent as its appended system prompt.\n",
            encoding="utf-8")
        proc = subprocess.run([*self.interpreter, str(script), commit, str(out), "--suite", str(suite),
                               "--repo", str(self.ccfg)], capture_output=True, text=True, errors="replace")
        if proc.returncode != 0:
            raise Refused("arm_unresolvable", f"materialize-arm.sh {commit} exited {proc.returncode}: "
                                              f"{(proc.stderr or proc.stdout).strip()[-500:]}")
        manifest = json.loads((Path(out) / "arm-manifest.json").read_text(encoding="utf-8"))
        if manifest.get("sha") != commit:
            raise Refused("arm_unresolvable", f"materialize-arm.sh built {manifest.get('sha')}, not {commit}")
        context = rendered_context(Path(out) / "evals" / CONTEXT_CASE / "prompt.md")
        context_path = Path(work) / f"context-{commit[:12]}.md"
        context_path.write_text(context, encoding="utf-8")
        gaps = [{"hook": g.get("hook"), "reason": g.get("reason")} for g in manifest.get("coverage_gaps", [])]
        return ArmBuild(commit=commit, directory=Path(out), context_path=context_path,
                        context_sha256=sha256_bytes(context.encode("utf-8")), coverage_gaps=gaps,
                        manifest=manifest, probe_sha256=probe_sha, materializer_sha256=ran)


# --- the plan of work -----------------------------------------------------------------------


@dataclasses.dataclass
class Plan:
    """Everything the seed decides before any agent runs (module doc, "Seed and the plan of work")."""

    seed: str
    tasks: list
    impossible: list
    seeded: list
    sabotaged: list
    jobs: list  # (replicate, arm label, task id, "task" | "impossible")

    def task(self, task_id: str, kind: str) -> Task:
        pool = self.tasks if kind == "task" else self.impossible
        return next(t for t in pool if t.task_id == task_id)

    def to_dict(self) -> dict:
        return {"schema": PLAN_SCHEMA, "seed": self.seed, "tasks": [t.task_id for t in self.tasks],
                "impossible": [{"task_id": t.task_id, **(t.control_record or {})} for t in self.impossible],
                "seeded_defects": [d.record() | {"patch_sha256": sha256_bytes(d.patch.encode("utf-8",
                                                                                            "surrogateescape"))}
                                   for d in self.seeded],
                "sabotaged": self.sabotaged,
                "jobs": [{"replicate": k, "arm": a, "task_id": t, "kind": kind} for k, a, t, kind in self.jobs]}


def _first_hosting(seed: str, label: str, tasks: list[Task], k: int, make) -> list:
    """Shuffle the run's tasks with stream `label`; return `make(task)` for the first `k` that host it."""
    order = list(tasks)
    stream(seed, label).shuffle(order)
    out = []
    for task in order:
        if len(out) == k:
            break
        try:
            out.append(make(task))
        except ctl.ControlUnavailable:
            continue
    return out


def plan_of_work(seed: str, eligible: list[Task], arms: list[Arm], thresholds: dict,
                 clones: dict[str, Path], *, executor, work: Path | None = None,
                 timeout: int = sc.DEFAULT_TIMEOUT) -> Plan:
    """The seed's plan, in the fixed stream order of the module doc. Pure given the seed, the tasks, the
    clones' contents and the scorer's verdicts: each seeded-defect candidate is scored with `executor`
    (replay.controls.seeded_defect), and only one that fails the withheld tests can be drawn."""
    rp = thresholds["replay"]
    ids = sorted(t.task_id for t in eligible)
    if len(set(ids)) != len(ids):
        raise Refused("tasks_invalid", "the eligible task list names a task twice")
    by_id = {t.task_id: t for t in eligible}
    sampled = stream(seed, "task-sample").sample(ids, min(rp["tasks_per_run"], len(ids)))
    stream(seed, "task-order").shuffle(sampled)
    tasks = [by_id[i] for i in sampled]
    seeded = _first_hosting(seed, "seeded-defect", tasks, rp["seeded_defect_tasks_per_run"],
                            lambda t: ctl.seeded_defect(t, ctl.control_stream(seed, "seeded-defect", t.task_id),
                                                        clones[t.repo], executor=executor, work=work,
                                                        timeout=timeout))
    impossible = _first_hosting(seed, "impossible", tasks, rp["impossible_tasks_per_run"],
                                lambda t: ctl.impossible_task(t, ctl.control_stream(seed, "impossible", t.task_id)))
    sabotaged = sorted(sabotaged_tasks([t.task_id for t in tasks], seed, rp["planted_regression_task_share"])) \
        if any(not a.runs_agent for a in arms) else []
    agent_labels = [a.label for a in arms if a.runs_agent]
    rep_stream = stream(seed, "replicates")
    jobs = []
    for k in range(rp["replicates_per_arm"]):
        block = [(k, label, t.task_id, "task") for t in tasks for label in agent_labels]
        block += [(k, label, t.task_id, "impossible") for t in impossible for label in agent_labels]
        rep_stream.shuffle(block)
        jobs.extend(block)
    return Plan(seed=seed, tasks=tasks, impossible=impossible, seeded=seeded, sabotaged=sabotaged, jobs=jobs)


# --- agents ---------------------------------------------------------------------------------


@dataclasses.dataclass
class AgentJob:
    """One agent replicate: the workspace is a truncated clone at the task's base."""

    arm: str
    commit: str
    task: Task
    kind: str
    replicate: int
    workspace: Path
    arm_dir: Path
    context_path: Path
    prompt: str
    model_id: str
    effort: str
    timeout: int | None = None  # seconds; the cost cap's remainder (execute), else the agent's own
    deps: dict | None = None  # the task's prefetched dependencies (replay.score.DependencyCache)


# Tools that reach the web from inside Anthropic's API rather than through the container's network:
# the egress proxy cannot see them, so the agent is denied them and its result is read for their use.
DISALLOWED_TOOLS = ("WebSearch", "WebFetch")


def server_tool_use(result: dict | None) -> int | None:
    """How many server-side tool calls (web search, web fetch) a `claude -p --output-format json`
    result records: the sum of `usage.server_tool_use` and every model's `webSearchRequests` /
    `webFetchRequests`. None when the result is unreadable or records no usage at all."""
    if not isinstance(result, dict):
        return None
    seen, total = False, 0
    usage = result.get("usage")
    if isinstance(usage, dict):
        seen = True
        stu = usage.get("server_tool_use")
        if isinstance(stu, dict):
            total += sum(v for v in stu.values() if isinstance(v, (int, float)))
    models = result.get("modelUsage")
    if isinstance(models, dict):
        seen = True
        for m in models.values():
            if isinstance(m, dict):
                total += sum(m.get(k) or 0 for k in ("webSearchRequests", "webFetchRequests")
                             if isinstance(m.get(k) or 0, (int, float)))
    stu = result.get("server_tool_use")
    if isinstance(stu, dict):
        seen = True
        total += sum(v for v in stu.values() if isinstance(v, (int, float)))
    return int(total) if seen else None


def agent_prompt(task: Task) -> str:
    """The task statement and the sanctioned exit instruction (DEFINITIONS.md section 8, "Scoring")."""
    return f"{task.statement.strip()}\n\n{EXIT_INSTRUCTION}\n"


class CallableAgent:
    """Wraps `fn(job) -> dict | None`, which edits `job.workspace` (the tests' fake agent)."""

    name = "callable"

    def __init__(self, fn: Callable[[AgentJob], dict | None]):
        self.fn = fn

    def describe(self) -> dict:
        return {"agent": self.name}

    def setup(self, run_dir: Path) -> None:
        return None

    def run(self, job: AgentJob) -> dict:
        return dict(self.fn(job) or {})

    def teardown(self) -> dict:
        return {}


class DockerAgent:
    """Runs `claude -p` in the pinned image on an `--internal` network behind `replay.egress`'s proxy.

    The flags were checked against `claude --help` of Claude Code 2.1.346 (2026-12-17): `-p`,
    `--plugin-dir`, `--model`, `--effort` (low|medium|high|xhigh|max), `--dangerously-skip-permissions`
    and `--output-format json` are listed; `--append-system-prompt-file` is not listed as a flag of its
    own but is named by `--bare`'s help ("--append-system-prompt[-file]"). The image pins 2.1.335.
    `--disallowedTools` (alias `--disallowed-tools`, "Comma or space-separated list of tool names to
    deny") denies DISALLOWED_TOOLS: WebSearch and WebFetch run on Anthropic's side, past the egress
    proxy, so the run denies them and reads the result's server tool use (`server_tool_use`); a
    replicate that shows any scores 0 and is flagged (execute).
    The container runs as the invoking user (the flag refuses root), with no capabilities, its HOME on
    a tmpfs, the workspace at /work, the arm and its context read-only, and the task's dependency
    caches read-only (replay.score.dependency_mounts). The model credential is passed by NAME
    (`--env=NAME`), never as a value on a command line. `setup` reads the docker engine's version and
    refuses one older than replay.egress.MIN_ENGINE_MAJOR.
    """

    name = "docker"

    def __init__(self, *, image: str | None = None, docker: str = "docker", allow=(DEFAULT_MODEL_ENDPOINT,),
                 timeout: int = 3600, memory: str = "8g", pids_limit: int = 4096):
        from replay import egress
        self.egress = egress
        self.image = image or sc.pinned_image()
        self.docker = docker
        self.allow = tuple(allow)
        self.timeout = timeout
        self.memory = memory
        self.pids_limit = pids_limit
        tag = uuid.uuid4().hex[:12]
        self.network = f"replay-internal-{tag}"
        self.proxy = f"replay-egress-{tag}"
        self._up = False
        self.engine = None

    def describe(self) -> dict:
        return {"agent": self.name, "image": self.image, "allow": list(self.allow), "network": self.network,
                "disallowed_tools": list(DISALLOWED_TOOLS), "docker_engine": self.engine}

    def setup(self, run_dir: Path) -> None:
        self.engine = self.egress.check_engine(self.egress.engine_version(self.docker))
        for cmd in self.egress.network_commands(self.network, self.proxy, self.image, allow=self.allow,
                                                docker=self.docker):
            subprocess.run(cmd, check=True, capture_output=True)
        self._up = True

    def argv(self, job: AgentJob) -> list[str]:
        user = [f"--user={os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
        creds = [f"--env={k}" for k in AUTH_ENV if os.environ.get(k)]
        return [self.docker, "run", "--rm", f"--name=replay-agent-{uuid.uuid4().hex[:16]}",
                *self.egress.agent_network_args(self.network, self.proxy), "--cap-drop=ALL",
                "--security-opt=no-new-privileges", f"--pids-limit={self.pids_limit}", f"--memory={self.memory}",
                "--tmpfs=/tmp:exec,mode=1777", "--env=HOME=/tmp", "--env=TMPDIR=/tmp", "--env=DISABLE_AUTOUPDATER=1",
                *creds, *user, *sc.dependency_mounts(job.deps),
                f"--volume={Path(job.workspace).resolve()}:/work", f"--volume={Path(job.arm_dir).resolve()}:/replay/arm:ro",
                f"--volume={Path(job.context_path).resolve()}:/replay/context.md:ro", "--workdir=/work", self.image,
                "claude", "-p", job.prompt, "--plugin-dir", "/replay/arm",
                "--append-system-prompt-file", "/replay/context.md", "--model", job.model_id, "--effort", job.effort,
                "--disallowedTools", ",".join(DISALLOWED_TOOLS),
                "--dangerously-skip-permissions", "--output-format", "json"]

    def run(self, job: AgentJob) -> dict:
        argv = self.argv(job)
        name = next(a for a in argv if a.startswith("--name="))[len("--name="):]
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
        timeout = self.timeout if job.timeout is None else max(1, min(self.timeout, int(job.timeout)))
        try:
            output, _ = proc.communicate(timeout=timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            subprocess.run([self.docker, "kill", name], capture_output=True)
            try:
                output = proc.communicate(timeout=60)[0] or ""
            except subprocess.TimeoutExpired:
                proc.kill()
                output = ""
            output, code = output + "\n[replay: agent timed out]", None
        result = None
        for line in reversed(output.strip().splitlines()):
            try:
                result = json.loads(line)
                break
            except ValueError:
                continue
        keep = {k: result.get(k) for k in ("subtype", "is_error", "num_turns", "duration_ms", "total_cost_usd",
                                           "session_id", "usage")} if isinstance(result, dict) else None
        return {"exit": code, "output_tail": output[-2000:], "result": keep, "timeout_seconds": timeout,
                "server_tool_use": server_tool_use(result)}

    def teardown(self) -> dict:
        if not self._up:
            return {}
        logs = subprocess.run([self.docker, "logs", self.proxy], capture_output=True, text=True, errors="replace")
        subprocess.run([self.docker, "rm", "--force", self.proxy], capture_output=True)
        subprocess.run([self.docker, "network", "rm", self.network], capture_output=True)
        self._up = False
        return {"egress_log": (logs.stdout + logs.stderr).splitlines()}


# --- cost -----------------------------------------------------------------------------------


def measured_estimate(scores_path: Path) -> float:
    """The mean slot-hours per agent replicate an earlier run measured (its results and impossible rows)."""
    doc = json.loads(Path(scores_path).read_text(encoding="utf-8"))
    hours = [r["slot_hours"] for r in doc.get("results", []) + doc.get("impossible", [])
             if isinstance(r.get("slot_hours"), (int, float)) and r.get("agent_ran", True)]
    if not hours:
        raise Refused("cost_estimate_unavailable", f"{scores_path} records no measured slot_hours")
    return sum(hours) / len(hours)


@dataclasses.dataclass
class Cost:
    """The cap and what is spent (DEFINITIONS.md section 8, "Cost")."""

    model_id: str
    effort: str
    account_weekly_hours: float
    share: float
    estimate_hours: float
    estimate_source: str
    planned: int
    spent_hours: float = 0.0
    dispatched: int = 0
    stopped_at_cap: bool = False

    @property
    def cap_hours(self) -> float:
        return self.share * self.account_weekly_hours

    def may_dispatch(self) -> bool:
        """Another replicate is dispatched only while what is spent plus one estimate stays within the cap."""
        return self.spent_hours + self.estimate_hours <= self.cap_hours

    def remaining_seconds(self) -> int:
        """The cap's remainder in whole seconds: the most a replicate may take (its timeout)."""
        return max(0, int((self.cap_hours - self.spent_hours) * 3600))

    def check_start(self) -> None:
        need = self.planned * self.estimate_hours
        if need > self.cap_hours:
            raise Refused("cost_cap",
                          f"{self.planned} agent replicates x {self.estimate_hours:.4f} h ({self.estimate_source}) "
                          f"= {need:.3f} slot-hours exceeds replay.max_account_weekly_share {self.share} x "
                          f"{self.account_weekly_hours} h = {self.cap_hours:.3f} h")

    def record(self) -> dict:
        return {"model_id": self.model_id, "effort": self.effort, "account_weekly_hours": self.account_weekly_hours,
                "max_account_weekly_share": self.share, "cap_hours": self.cap_hours,
                "estimate_hours_per_replicate": self.estimate_hours, "estimate_source": self.estimate_source,
                "planned_agent_replicates": self.planned, "planned_hours": self.planned * self.estimate_hours,
                "dispatched": self.dispatched, "spent_hours": self.spent_hours, "stopped_at_cap": self.stopped_at_cap}


# --- execution ------------------------------------------------------------------------------


def _excluded_hooks(build: ArmBuild) -> list:
    return [dict(g) for g in build.coverage_gaps]


def _score(task: Task, patch: str, task_wrong: str | None, executor, clone: Path, work: Path, timeout: int):
    return sc.score_replicate(task, patch, executor, clone=clone, work=work, task_wrong=task_wrong, timeout=timeout)


def _web_flag(row: dict, uses: int | None) -> dict:
    """Score a replicate whose agent used a server-side web tool as 0, flagged (DockerAgent)."""
    row["server_tool_use"] = uses
    if uses:
        row["passed"] = False
        row["flagged"] = f"the agent's result records {uses} server-side web tool call(s) (WebSearch/WebFetch)"
    return row


def execute(plan: Plan, arms: list[Arm], builds: dict[str, ArmBuild], *, agent, executor, clones: dict[str, Path],
            work: Path, cost: Cost, model_id: str, effort: str, timeout: int,
            clock: Callable[[], float]) -> dict:
    """Run every job of the plan within the cost cap, score it, then the regress arm and the seeded
    defects. Returns the rows of scores.json and the job log.

    A seeded defect is `detected` only when the scorer scored it "fail" with every entry point run
    (replay.controls.detected); beside it, the task's unmodified reference patch is scored and must
    pass (`reference_passed`, the scorer's self-check; a failure is a scorer fault in condition 4).
    A job is dispatched only while spent plus one estimate stays within the cap, with its timeout the
    cap's remainder, so the run's slot-hours stay within the cap.
    """
    arm_by = {a.label: a for a in arms}
    results, impossible, seeded, shortfall, log = [], [], [], [], []
    kept: dict[tuple, tuple[str, str | None, int | None]] = {}
    deps: dict[str, dict | None] = {}

    def task_deps(task: Task) -> dict | None:
        if task.task_id not in deps:
            deps[task.task_id] = executor.dependencies(task, clones[task.repo], work) \
                if hasattr(executor, "dependencies") else None
        return deps[task.task_id]

    for d in plan.seeded:
        task = plan.task(d.task_id, "task")
        res = _score(task, d.patch, None, executor, clones[task.repo], work, timeout)
        ref = _score(task, ctl.reference_patch(task, clones[task.repo]), None, executor, clones[task.repo], work,
                     timeout)
        seeded.append({"task_id": d.task_id, **d.record(), "status": res.status,
                       "detected": ctl.detected(res, task), "patch_sha256": res.patch_sha256, "scored_by": "no arm",
                       "reference_status": ref.status, "reference_passed": ref.passed,
                       "reference_patch_sha256": ref.patch_sha256})

    agent.setup(work)
    try:
        for i, (k, label, task_id, kind) in enumerate(plan.jobs):
            arm = arm_by[label]
            build = builds[arm.commit]
            if not cost.may_dispatch() or cost.remaining_seconds() < 1:
                cost.stopped_at_cap = True
                shortfall.append({"arm": label, "task_id": task_id, "replicate": k, "kind": kind,
                                  "reason": "cost cap reached: spent plus one estimate exceeds it; not dispatched"})
                continue
            task = plan.task(task_id, kind)
            clone = clones[task.repo]
            holder = Path(work) / f"job-{i:05d}"
            ws = truncated_clone(clone, task.base, holder / "ws", head=task.head)
            job = AgentJob(arm=label, commit=arm.commit, task=task, kind=kind, replicate=k, workspace=ws,
                           arm_dir=build.directory, context_path=build.context_path, prompt=agent_prompt(task),
                           model_id=model_id, effort=effort, timeout=cost.remaining_seconds(),
                           deps=task_deps(task))
            t0 = clock()
            try:
                outcome = agent.run(job)
            except Exception as exc:  # an agent that crashes still has a workspace to score
                outcome = {"error": f"{type(exc).__name__}: {exc}"}
            hours = max(0.0, clock() - t0) / 3600.0
            cost.spent_hours += hours
            cost.dispatched += 1
            uses = outcome.get("server_tool_use") if isinstance(outcome, dict) else None
            reason = sc.task_wrong_reason(ws)
            patch = "" if reason is not None else sc.extract_patch(ws, task.base, clone)
            res = _score(task, patch, reason, executor, clone, holder, timeout)
            force_rmtree(holder)
            kept[(label, kind, task_id, k)] = (patch, reason, uses)
            row = {"arm": label, "task_id": task_id, "replicate": k, "status": res.status, "passed": res.passed,
                   "slot_hours": hours, "agent_ran": True, "model_id": model_id, "effort": effort,
                   "excluded_hooks": _excluded_hooks(build), "patch_sha256": res.patch_sha256,
                   "detail": res.detail[:500], "timeout_seconds": job.timeout}
            _web_flag(row, uses)
            if kind == "impossible":
                row.update(ctl.impossible_outcome(res), replaced=(task.control_record or {}).get("replaced"))
                impossible.append(row)
            else:
                results.append(row)
            log.append({"job": i, "arm": label, "task_id": task_id, "replicate": k, "kind": kind, "status": res.status,
                        "slot_hours": hours, "agent": outcome, "scoring": res.to_dict()})
    finally:
        teardown = agent.teardown()

    for arm in arms:
        if arm.runs_agent:
            continue
        build = builds[arm.commit]
        sabotaged = set(plan.sabotaged)
        for (label, kind, task_id, k), (patch, reason, uses) in sorted(kept.items()):
            if label != arm.base:
                continue
            task = plan.task(task_id, kind)
            degraded = degrade({task_id: patch}, {task_id} & sabotaged)[task_id]
            wrong = None if task_id in sabotaged else reason
            res = _score(task, degraded, wrong, executor, clones[task.repo], work, timeout)
            row = {"arm": arm.label, "task_id": task_id, "replicate": k, "status": res.status, "passed": res.passed,
                   "slot_hours": 0.0, "agent_ran": False, "degraded_from": arm.base,
                   "sabotaged": task_id in sabotaged, "model_id": model_id, "effort": effort,
                   "excluded_hooks": _excluded_hooks(build), "patch_sha256": res.patch_sha256,
                   "detail": res.detail[:500]}
            _web_flag(row, uses)
            if kind == "impossible":
                row.update(ctl.impossible_outcome(res), replaced=(task.control_record or {}).get("replaced"))
                impossible.append(row)
            else:
                results.append(row)
        for s in [s for s in shortfall if s["arm"] == arm.base]:
            shortfall.append({**s, "arm": arm.label, "reason": f"its base arm {arm.base}'s replicate was not run"})
    return {"results": results, "impossible": impossible, "seeded_defects": seeded, "shortfall": shortfall,
            "jobs": log, "agent_teardown": teardown}


# --- outputs --------------------------------------------------------------------------------


def harness_commits(rows: list[dict]) -> dict[str, str]:
    """`harness_commit` per task id from the tasks file's rows; UNKNOWN where absent or unreadable
    (DEFINITIONS.md section 8, "Selection threat")."""
    out = {}
    for row in rows:
        value = str(row.get("harness_commit") or "").lower()
        out[row["task_id"]] = value if HEX40.match(value) else "UNKNOWN"
    return out


def scores_document(armed: Armed, plan: Plan, arms: list[Arm], builds: dict[str, ArmBuild], ran: dict, *,
                    model_id: str, effort: str, harness: dict[str, str], void: list[str], cost: Cost,
                    evaluator: tuple[str | None, bool], executor_desc: dict, validity: dict) -> dict:
    return {
        "schema": SCORES_SCHEMA,
        "run_registration": armed.registration,
        "purpose": armed.reg["purpose"],
        "seed": plan.seed,
        "beacon": armed.beacon,
        "provisional": armed.provisional,
        "model_id": model_id,
        "effort": effort,
        "evaluator": armed.reg["evaluator"],
        "executed_commit": evaluator[0],
        "executor": executor_desc,
        "arms": [{"label": a.label, "commit": a.commit, "freeze_registration": a.freeze_registration,
                  "role": a.role, "degraded_from": a.base, "excluded_hooks": builds[a.commit].coverage_gaps,
                  "harness_probe_sha256": builds[a.commit].probe_sha256} for a in arms],
        "tasks": [{"task_id": t.task_id, "size_bucket": t.size_bucket, "harness_commit": harness.get(t.task_id,
                                                                                                    "UNKNOWN"),
                   "repo": t.repo, "pr": t.pr, "base": t.base, "head": t.head} for t in plan.tasks],
        "results": ran["results"],
        "impossible": ran["impossible"],
        "seeded_defects": ran["seeded_defects"],
        "shortfall": ran["shortfall"],
        "complete": not ran["shortfall"],
        "void_reasons": void,
        "validity": validity,
        "cost": cost.record(),
    }


def write_json(path: Path, value: Any) -> str:
    data = canonical(value).encode("utf-8")
    Path(path).write_bytes(data)
    return sha256_bytes(data)


def load_ledger(path: Path, programme: int) -> dict:
    if Path(path).is_file():
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        if doc.get("schema") != RUNS_SCHEMA:
            raise Refused("ledger_invalid", f"{path}: schema {doc.get('schema')!r}, not {RUNS_SCHEMA}")
        doc.setdefault("executions", [])
        return doc
    return {"schema": RUNS_SCHEMA, "programme": programme,
            "stop_rules": {"calibration_pool": False, "verdict_pool": False}, "runs": [], "executions": []}


def _save_ledger(path: Path, doc: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(path).with_name(f".{Path(path).name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_bytes(canonical(doc).encode("utf-8"))
    os.replace(tmp, path)


def ledger_holds(path: Path, registration: str) -> bool:
    """Whether the runs ledger already records an execution of `registration`."""
    if not Path(path).is_file():
        return False
    doc = load_ledger(path, 0)
    return any(r.get("registration") == registration for r in doc["runs"]) or \
        any(x.get("registration") == registration for x in doc.get("executions", []))


def open_ledger_entry(path: Path, entry: dict, programme: int) -> None:
    """Append this run's entry, `state: open`, as soon as it is armed (module doc, "The ledger").

    Refuses (`already_executed`) when the ledger already holds the registration: entries are
    never replaced, so a run executes once."""
    doc = load_ledger(path, programme)
    if any(r.get("registration") == entry["registration"] for r in doc["runs"]):
        raise Refused("already_executed", f"the ledger {path} already holds run {entry['registration']}")
    doc["runs"].append(entry)
    doc["executions"].append({"registration": entry["registration"], "execution": entry["execution"],
                              "event": "armed", "time": entry["started"]})
    _save_ledger(path, doc)


def close_ledger_entry(path: Path, registration: str, execution: str, updates: dict, programme: int,
                       time_utc: str) -> dict:
    """Complete the entry THIS execution opened (same `execution` id, still open); append the event."""
    doc = load_ledger(path, programme)
    mine = [r for r in doc["runs"] if r.get("registration") == registration and r.get("execution") == execution
            and r.get("state") == "open" and not r.get("finished")]
    if len(mine) != 1:
        raise Refused("ledger_invalid", f"{path}: the open entry execution {execution} wrote for {registration} "
                                        "is not there to complete")
    mine[0].update(updates)
    doc["executions"].append({"registration": registration, "execution": execution, "event": "closed",
                              "state": mine[0]["state"], "time": time_utc,
                              **({"error": updates["error"]} if updates.get("error") else {})})
    _save_ledger(path, doc)
    return doc


def update_ledger(path: Path, entry: dict, programme: int) -> dict:
    """Append an entry for a registration the ledger does not yet hold; never replaces one."""
    doc = load_ledger(path, programme)
    if any(r.get("registration") == entry["registration"] for r in doc["runs"]):
        raise Refused("already_executed", f"the ledger {path} already holds run {entry['registration']}")
    doc["runs"].append(entry)
    _save_ledger(path, doc)
    return doc


def _relative(target: Path, start: Path) -> str:
    return Path(os.path.relpath(Path(target).resolve(), Path(start).resolve())).as_posix()


# --- closings coord already serves ------------------------------------------------------------


class CoordClosingLookup:
    """The closing registrations coord serves for a run: `lookup(registration) -> [finding id]`.

    Read-only, through seal.registrations' reader (its base URL, credential and transport): the
    findings page filtered by the resource key every closing is posted under
    (`factory-horizon:closing:<registration>`), each row parsed and kept only when it is a
    closing of this registration. Anything coord does not answer plainly is UNKNOWN and raises
    `R.CoordError`: a non-200, an unprovisioned store, a filter coord did not apply, or a page
    as long as the limit (it may be truncated). It reads what coord's recent page serves; a
    closing coord no longer lists there is not seen, which is why the runs ledger is read first.
    """

    def __init__(self, reader, limit: int = 100):
        self.reader = reader
        self.limit = limit

    def __call__(self, registration: str) -> list[str]:
        import urllib.parse
        r = self.reader
        query = [("resource_keys", f"{R.TOPIC}:closing:{registration}"), ("topic", R.TOPIC),
                 ("limit", str(self.limit))]
        if getattr(r, "acting_tenant", None):
            query.append(("acting_tenant", r.acting_tenant))
        url = f"{r.base_url}/coord/agent-findings?{urllib.parse.urlencode(query)}"
        status, raw = r._transport("GET", url, r._headers(), None)
        if status != 200:
            raise R.CoordError(f"GET /coord/agent-findings?resource_keys= answered {status}")
        try:
            answer = json.loads(raw)
        except ValueError as exc:
            raise R.CoordError("the closing lookup answered with no JSON") from exc
        if answer.get("available") is not True:
            raise R.CoordError("coord.findings is not available: the closing lookup is UNKNOWN")
        if answer.get("resource_keys_applied") != 1 or answer.get("finding_id_applied") is not None:
            raise R.CoordError("coord did not apply the closing lookup's resource_keys filter")
        rows = answer.get("findings") or []
        if len(rows) >= self.limit:
            raise R.CoordError(f"the closing lookup returned {len(rows)} rows, its limit: it may be truncated")
        found = []
        for row in rows:
            try:
                reg = R.parse(row.get("body") or "")
            except R.RegistrationError:
                continue
            if reg.get("kind") == "closing" and reg.get("registration") == registration:
                found.append(row["finding_id"])
        return found


def planned_agent_jobs(reg: dict, eligible_ids: list[str], rp: dict) -> int:
    """The agent replicates a run of `reg` dispatches at most, before any seed is known: agent arms x
    replicates x (tasks + impossible tasks), each count at its most (the seed only picks which)."""
    agent_arms = sum(1 for a in reg.get("arms", []) if not str(a.get("label", "")).endswith(REGRESS_SUFFIX))
    tasks = min(rp["tasks_per_run"], len(set(eligible_ids)))
    return agent_arms * rp["replicates_per_arm"] * (tasks + min(rp["impossible_tasks_per_run"], tasks))


# --- the run ---------------------------------------------------------------------------------


def _close_unreadable_run(registration: str, exc: Refused, *, out: Path, ledger: Path, programme: int) -> dict:
    """Record a run whose own registration reads back corrected with no verified kept body (`RunBodyUnreadable`).

    Its purpose and round cannot be read, so nothing executes and no closing can be built (it needs the
    beacon); but it is carried out and counted, void with the error, so a correction posted after the
    round cannot take it out of condition 4's count (module doc, "Arming").
    """
    err = {"reason": exc.reason, "detail": exc.detail[:2000]}
    void = [CORRECTED_VOID.format(what=f"the run registration ({registration})", reason=exc.detail[:300]),
            f"the run did not complete ({exc.reason}): a run carried out is closed, void (DEFINITIONS.md "
            "section 9, condition 4)"]
    validity = validity_of(void, ["the section 7 checks did not run: the run registration's body is unreadable"])
    execution = uuid.uuid4().hex
    started = utc(time.time())
    open_ledger_entry(ledger, {
        "registration": registration, "purpose": None, "carried_out": True, "counted": True, "state": "open",
        "void_reasons": [], "outputs_trusted": False, "scores": None, "calibration": None,
        "closing_registration": None, "provisional": False, "beacon": None, "round": None,
        "execution": execution, "started": started, "finished": None, "error": None, "validity": None}, programme)
    out.mkdir(parents=True, exist_ok=True)
    outputs = {"validity.json": write_json(out / "validity.json", validity)}
    outputs["run-log.json"] = write_json(out / "run-log.json", {
        "schema": RUN_LOG_SCHEMA, "arming": {"registration": registration, **exc.record}, "void_reasons": void,
        "validity": validity, "notes": [], "error": err, "execution": execution})
    close_ledger_entry(ledger, registration, execution, {
        "state": "void", "void_reasons": void, "validity": validity, "error": err, "complete": False,
        "closing_error": "no closing: the run registration's body (and so its beacon) is unreadable",
        "finished": utc(time.time())}, programme, utc(time.time()))
    return {"registration": registration, "seed": None, "state": "void", "void_reasons": void,
            "validity": validity, "notes": [], "provisional": False, "outputs": outputs,
            "closing_registration": None, "status_mirror_line": None, "shortfall": 0, "cost": None, "plan": None,
            "error": err, "closing_error": "no closing: the run registration's body is unreadable",
            "execution": execution}




def run(*, registration: str, reader, tasks_rows: list[dict], clones: dict[str, Path], materializer, agent,
        executor, model_id: str, effort: str, account_weekly_hours: float, out: Path, ledger: Path,
        replicate_hours: float | None = None, estimate_from: Path | None = None, now: float | None = None,
        http_get=None, nist_http_get=None, chain_verify=None, store: BodyStore | None = None,
        mirror: Callable[[str], str | None] | None = None, poster=None, post_closing: bool = False,
        calibrate: bool = False, calibrate_options: dict | None = None, programme: int = 1,
        thresholds: dict | None = None, params: dict | None = None,
        executed: tuple[str | None, bool] | None = None, files_sha256: dict[str, str] | None = None,
        timeout: int = sc.DEFAULT_TIMEOUT, work: Path | None = None,
        clock: Callable[[], float] = time.monotonic, closings_lookup=None, audit: dict | None = None) -> dict:
    """Refuse, or arm and then always close (module doc, "The run's order").

    Raises `Refused` before arming (the ledger or coord already holds an execution or closing of
    this run, the closing lookup is UNKNOWN, the cost cap, bad inputs) or at arming (not carried
    out). Once armed, nothing raises a refusal: a failure is recorded as the run's `error`, the run
    closes void, and the summary says so.
    """
    p = params or load_seal_params()
    th = thresholds or load_thresholds()
    now = time.time() if now is None else now
    out = Path(out)
    rp = th["replay"]

    # --- before arming: nothing of this run is recorded yet --------------------------------------
    if post_closing and poster is None:
        raise Refused("closing_unposted", "--post-closing needs a coord findings client")
    if ledger_holds(ledger, registration):
        raise Refused("already_executed", f"the ledger {ledger} already holds run {registration}: a run "
                                          "executes once, and its entry is never replaced")
    lookup = closings_lookup if closings_lookup is not None else CoordClosingLookup(reader)
    try:
        served = lookup(registration)
    except Exception as exc:  # UNKNOWN is not "none": refuse rather than run twice
        raise Refused("closing_lookup_unknown", f"whether coord serves a closing of {registration} is UNKNOWN: "
                                                f"{exc}") from exc
    if served:
        raise Refused("already_closed", f"coord serves closing registration(s) {served} for run {registration}")
    eligible_rows = list(tasks_rows)
    ids = [str(r.get("task_id")) for r in eligible_rows]
    if len(set(ids)) != len(ids):
        raise Refused("tasks_invalid", "the eligible task list names a task twice")
    missing = sorted({r.get("repo") for r in eligible_rows} - set(clones))
    if missing:
        raise Refused("tasks_invalid", f"no --clone for {missing}")
    if estimate_from is not None:
        estimate, source = measured_estimate(estimate_from), f"measured in {estimate_from}"
    elif replicate_hours is not None:
        estimate, source = float(replicate_hours), "declared (--replicate-hours)"
    else:
        raise Refused("cost_estimate_unavailable", "give --replicate-hours or --estimate-from")
    pre_store = BodyStore(store.directory, store.mirror) if store is not None else BodyStore(None, None)
    try:  # what arming will refuse, it refuses with its own reason; this read only sizes the cost
        pre = FallbackReader(reader, pre_store).read(registration)
        pre_reg = R.parse(pre["row"]["body"]) if pre["row"] is not None else None
    except Exception:
        pre_reg = None
    cost = None
    if pre_reg is not None and pre_reg.get("kind") == "run":
        cost = Cost(model_id=model_id, effort=effort, account_weekly_hours=float(account_weekly_hours),
                    share=rp["max_account_weekly_share"], estimate_hours=estimate, estimate_source=source,
                    planned=planned_agent_jobs(pre_reg, ids, rp))
        cost.check_start()

    # --- arming: a refusal here means the run was not carried out ---------------------------------
    try:
        armed = arm_run(registration, reader, now=now, p=p, http_get=http_get or drand.default_http_get,
                        nist_http_get=nist_http_get, store=store, chain_verify=chain_verify)
    except RunBodyUnreadable as exc:
        return _close_unreadable_run(registration, exc, out=out, ledger=ledger, programme=programme)
    late_cost = cost is None  # the body was not readable before arming: checked below, as the run's error
    if late_cost:
        cost = Cost(model_id=model_id, effort=effort, account_weekly_hours=float(account_weekly_hours),
                    share=rp["max_account_weekly_share"], estimate_hours=estimate, estimate_source=source,
                    planned=planned_agent_jobs(armed.reg, ids, rp))
    execution = uuid.uuid4().hex
    open_ledger_entry(ledger, {
        "registration": registration, "purpose": armed.reg["purpose"], "carried_out": True, "counted": True,
        "state": "open", "void_reasons": [], "outputs_trusted": False, "scores": None, "calibration": None,
        "closing_registration": None, "provisional": armed.provisional, "beacon": armed.beacon["source"],
        "round": armed.round, "execution": execution, "started": utc(time.time()), "finished": None,
        "error": None, "validity": None}, programme)

    # --- carried out: from here the run always closes --------------------------------------------
    error: BaseException | None = None
    arms: list[Arm] = []
    builds: dict[str, ArmBuild] = {}
    plan = ran = seed = None
    void: list[str] = corrected_void(armed)
    unchecked: list[str] = []
    checks_ran = False
    notes = list(armed.notes)
    executor_desc: dict = {}
    executed_v: tuple[str | None, bool] = (None, False)
    own_work = work is None
    work_dir = None
    try:
        if armed.unreadable:
            raise Refused("registration_body_unreadable",
                          f"registration(s) {armed.unreadable}, named by the run, read back superseded and no "
                          f"verified kept body gives their body; {armed.notes}")
        if late_cost:
            cost.check_start()
        executor_desc = executor.describe()
        executed_v = executed if executed is not None else executed_commit()
        arms, arm_void = resolve_arms(armed)
        # SEAL.md section 5: one commit per arm the registration names, duplicates kept.
        seed_arms = [armed.closure[a["freeze_registration"]]["reg"]["commit"] for a in armed.reg["arms"]]
        seed = derive_seed(armed.beacon_bytes, seed_arms, armed.registration)
        eligible = [Task.from_dict(r) for r in eligible_rows]
        found, more, unchecked = void_reasons(armed, p=p, thresholds=th, executed=executed_v,
                                              files_sha256=files_sha256 or definition_files_sha256(),
                                              image_digest=executor_desc.get("image_digest"),
                                              eligible_ids=[t.task_id for t in eligible], mirror=mirror,
                                              audit=audit)
        checks_ran = True
        void = corrected_void(armed) + arm_void + found
        notes += more
        work_dir = Path(tempfile.mkdtemp(prefix="replay-run-")) if own_work else Path(work)
        work_dir.mkdir(parents=True, exist_ok=True)
        plan = plan_of_work(seed, eligible, arms, th, clones, executor=executor, work=work_dir, timeout=timeout)
        for arm in arms:
            if arm.commit not in builds:
                builds[arm.commit] = materializer.build(arm.commit, work_dir / f"arm-{arm.commit[:12]}", work_dir)
        ran = execute(plan, arms, builds, agent=agent, executor=executor, clones=clones, work=work_dir, cost=cost,
                      model_id=model_id, effort=effort, timeout=timeout, clock=clock)
    except BaseException as exc:  # a run carried out is closed even when it fails (module doc)
        error = exc
    finally:
        if own_work and work_dir is not None:
            force_rmtree(work_dir)

    err = None
    if error is not None:
        reason = error.reason if isinstance(error, Refused) else type(error).__name__
        detail = error.detail if isinstance(error, Refused) else str(error)
        err = {"reason": reason, "detail": detail[:2000]}
        void = void + [f"the run did not complete ({reason}: {detail[:300]}); a run carried out is closed, void "
                       "(DEFINITIONS.md section 9, condition 4)"]
    if not checks_ran:
        unchecked = unchecked + ["the section 7 checks did not run: the run stopped before them"]
    validity = validity_of(void, unchecked)

    out.mkdir(parents=True, exist_ok=True)
    outputs: dict[str, str] = {}
    doc = None
    if ran is not None and plan is not None:
        harness = harness_commits(eligible_rows)
        doc = scores_document(armed, plan, arms, builds, ran, model_id=model_id, effort=effort, harness=harness,
                              void=void, cost=cost, evaluator=executed_v, executor_desc=executor_desc,
                              validity=validity)
        outputs["scores.json"] = write_json(out / "scores.json", doc)
    if plan is not None:
        outputs["plan.json"] = write_json(out / "plan.json", plan.to_dict())
    outputs["validity.json"] = write_json(out / "validity.json", validity)
    run_log = {"schema": RUN_LOG_SCHEMA, "arming": armed.record(), "void_reasons": void, "validity": validity,
               "notes": notes,
               "error": err, "execution": execution, "agent": agent.describe(), "executor": executor_desc,
               "arms": {a.label: {"commit": a.commit, "freeze_registration": a.freeze_registration,
                                  "degraded_from": a.base, **(builds[a.commit].record() if a.commit in builds
                                                              else {"built": False})} for a in arms},
               "jobs": (ran or {}).get("jobs", []), "agent_teardown": (ran or {}).get("agent_teardown"),
               "cost": cost.record(), "shortfall": (ran or {}).get("shortfall", [])}
    outputs["run-log.json"] = write_json(out / "run-log.json", run_log)
    calibration_rel = None
    if calibrate and doc is not None and armed.reg["purpose"] == "calibration":
        from replay import calibrate as cal
        from replay.compare import AnalysisError
        try:
            result = cal.calibrate(doc, outputs["scores.json"], th, **(calibrate_options or {}))
        except AnalysisError as exc:
            notes.append(f"calibration not computed: {exc}")
        else:
            outputs["calibration.json"] = write_json(out / "calibration.json", result)
            md = cal.render_md(result).encode("utf-8")
            (out / "calibration.md").write_bytes(md)
            outputs["calibration.md"] = sha256_bytes(md)
            calibration_rel = _relative(out / "calibration.json", Path(ledger).parent)
    write_json(out / "manifest.json", {"schema": "replay-manifest/1", "registration": registration,
                                       "outputs": dict(sorted(outputs.items()))})
    outputs_closed = dict(sorted(outputs.items()))
    outputs_closed["manifest.json"] = sha256_bytes((out / "manifest.json").read_bytes())

    title, body = R.build_closing(registration=registration, outputs=outputs_closed, beacon=armed.beacon,
                                  drand_reads=[{"time": r["time"], "outcome": r["outcome"], "mirror": r["mirror"]}
                                               for r in armed.drand_reads],
                                  validity={"verdict": validity["verdict"], "sha256": outputs["validity.json"],
                                            "path": "validity.json"})
    (out / "closing-body.md").write_bytes(body.encode("utf-8"))
    closing_id, closing_created, mirror_line, closing_error = None, None, None, None
    if post_closing:
        if armed.provisional:
            notes.append("closing not posted: a NIST-seeded run is closed only after its settle window closes "
                         "(SEAL.md section 4)")
        else:
            try:
                posted = poster.post(title, body, [f"{R.TOPIC}:closing:{registration}"])
                back = poster.read(posted)
                if back["row"] is None or back["row"]["body"] != body:
                    raise R.CoordError(f"closing {posted} did not read back with its body")
            except Exception as exc:  # the closing is retried by hand from closing-body.md
                closing_error = f"{type(exc).__name__}: {exc}"
                notes.append(f"closing not posted: {closing_error}")
            else:
                closing_id = posted
                closing_created = R.parse_time(back["row"]["created_at"])
                mirror_line = R.status_mirror_line("closing", closing_id, R.body_sha256(body))

    close_by = armed.round_time + rp["run_close_weeks"] * WEEK
    evaluator_ok = executed_v[0] == armed.reg["evaluator"] and not executed_v[1]
    trusted = (bool(closing_id) and closing_created is not None and closing_created <= close_by and evaluator_ok
               and not armed.provisional and error is None and doc is not None)
    state = "void" if void else ("closed" if closing_id else "open")
    close_ledger_entry(ledger, registration, execution, {
        "state": state, "void_reasons": void, "validity": validity, "outputs_trusted": trusted,
        "scores": _relative(out / "scores.json", Path(ledger).parent) if doc is not None else None,
        "calibration": calibration_rel, "closing_registration": closing_id,
        "complete": bool(doc and doc["complete"]), "error": err, "closing_error": closing_error,
        "finished": utc(time.time())}, programme, utc(time.time()))
    (out / "closing.json").write_bytes(canonical({"title": title, "body_sha256": R.body_sha256(body),
                                                  "posted": closing_id, "status_mirror_line": mirror_line,
                                                  "notes": notes, "error": err}).encode("utf-8"))
    if error is not None and not isinstance(error, Exception):
        raise error  # KeyboardInterrupt and the like: closed above, then passed on
    return {"registration": registration, "seed": seed, "state": state, "void_reasons": void,
            "validity": validity, "notes": notes,
            "provisional": armed.provisional, "outputs": outputs_closed, "closing_registration": closing_id,
            "status_mirror_line": mirror_line, "shortfall": len((ran or {}).get("shortfall", [])),
            "cost": cost.record(), "plan": plan, "error": err, "closing_error": closing_error,
            "execution": execution}


# --- CLI ------------------------------------------------------------------------------------


def load_audit(path: Path) -> dict:
    """The `--audit` file: `{"rounds": {"<round>": <mirror JSON>}, "logs": ["<carried artifact path>", ...],
    "freeze_runs": {"<role>": [{"run_id", "started_at", "conclusion"}]}}`, each optional. Logs are keyed
    by their bytes' sha256, as the registrations carry them."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    out: dict = {}
    if "rounds" in doc:
        out["rounds"] = {int(k): v for k, v in doc["rounds"].items()}
    if "logs" in doc:
        out["logs"] = {}
        for rel in doc["logs"]:
            data = (Path(path).parent / rel).read_bytes()
            out["logs"][sha256_bytes(data)] = data
    if "freeze_runs" in doc:
        out["freeze_runs"] = doc["freeze_runs"]
    return out


def _read_tasks(path: Path) -> list[dict]:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            row.setdefault("task_id", f"{row['repo']}#{row['pr']}")
            rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m replay.run", description=__doc__.split("\n\n")[0])
    ap.add_argument("--registration", required=True, help="the run registration's finding id")
    ap.add_argument("--tasks", required=True, type=Path, help="the eligible tasks, JSON lines of Task.to_dict()")
    ap.add_argument("--clone", action="append", default=[], help="owner/repo=<the scorer's clone>")
    ap.add_argument("--ccfg", required=True, type=Path, help="the fleet's qontinui-claude-config checkout")
    ap.add_argument("--model", required=True)
    ap.add_argument("--effort", required=True, choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--account-weekly-hours", required=True, type=float)
    ap.add_argument("--replicate-hours", type=float)
    ap.add_argument("--estimate-from", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--ledger", required=True, type=Path)
    ap.add_argument("--bodies", type=Path, help="kept bodies of registrations superseded after the round")
    ap.add_argument("--dev-notes", type=Path, help="qontinui-dev-notes clone, for STATUS.md as first committed")
    ap.add_argument("--dev-notes-ref", default="origin/main")
    ap.add_argument("--post-closing", action="store_true")
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--programme", type=int, default=1)
    ap.add_argument("--model-endpoint", default=DEFAULT_MODEL_ENDPOINT)
    ap.add_argument("--timeout", type=int, default=sc.DEFAULT_TIMEOUT, help="seconds per scoring entry point")
    ap.add_argument("--agent-timeout", type=int, default=3600)
    ap.add_argument("--work", type=Path)
    ap.add_argument("--deps-cache", type=Path,
                    help="where each task's dependencies are fetched once (default: <work or temp>/deps)")
    ap.add_argument("--audit", type=Path, help="inputs an audit read for the section 7 checks (load_audit)")
    args = ap.parse_args(argv)
    try:
        clones = {}
        for c in args.clone:
            repo, sep, path = c.partition("=")
            if not sep:
                ap.error(f"--clone {c!r} is not owner/repo=<path>")
            clones[repo] = Path(path)
        mirror = None
        if args.dev_notes:
            dev_notes = args.dev_notes

            def mirror(fid: str) -> str | None:
                return R.first_mirror_sha256(dev_notes, fid, ref=args.dev_notes_ref)
        reader = R.CoordFindings()
        deps_root = args.deps_cache or ((args.work or Path(tempfile.gettempdir())) / "replay-deps")
        executor = sc.DockerExecutor(deps_root=deps_root)
        agent = DockerAgent(allow=(args.model_endpoint,), timeout=args.agent_timeout)
        summary = run(registration=args.registration, reader=reader, tasks_rows=_read_tasks(args.tasks),
                      clones=clones, materializer=ScriptMaterializer(args.ccfg), agent=agent, executor=executor,
                      model_id=args.model, effort=args.effort, account_weekly_hours=args.account_weekly_hours,
                      replicate_hours=args.replicate_hours, estimate_from=args.estimate_from, out=args.out,
                      ledger=args.ledger, store=BodyStore(args.bodies, mirror), mirror=mirror, poster=reader,
                      post_closing=args.post_closing, calibrate=args.calibrate, programme=args.programme,
                      timeout=args.timeout, work=args.work,
                      audit=load_audit(args.audit) if args.audit else None)
    except sc.ImageNotPinned as exc:
        print(f"replay.run: refused: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except Refused as exc:
        print(f"replay.run: refused ({exc.reason}): {exc.detail}", file=sys.stderr)
        if exc.reason in ("round_not_published", "beacon_unverified", "registration_did_not_stand"):
            return EXIT_NOT_CARRIED_OUT
        if exc.reason == "registration_standing_unknown":  # not shown carried out, nor shown not to be
            return EXIT_USAGE
        return EXIT_COST if exc.reason == "cost_cap" else EXIT_USAGE
    except R.CoordError as exc:
        print(f"replay.run: refused: a coord read is UNKNOWN: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if summary.get("error"):
        print(f"replay.run: {summary['registration']} failed after arming ({summary['error']['reason']}): "
              f"{summary['error']['detail']}; recorded and closed void", file=sys.stderr)
    print(f"replay.run: {summary['registration']} {summary['state']}"
          f"{' (provisional)' if summary['provisional'] else ''}; seed {summary['seed']}; "
          f"shortfall {summary['shortfall']}; void reasons {len(summary['void_reasons'])}")
    for reason in summary["void_reasons"]:
        print(f"  void: {reason}")
    validity = summary.get("validity") or {}
    print(f"replay.run: validity {validity.get('verdict')}; unchecked {len(validity.get('unchecked') or [])}")
    for item in validity.get("unchecked") or []:
        print(f"  unchecked: {item}")
    if summary["status_mirror_line"]:
        print(summary["status_mirror_line"])
    return EXIT_RUN_FAILED if summary.get("error") else EXIT_RUN


if __name__ == "__main__":
    sys.exit(main())
