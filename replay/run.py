"""The replay's one entry point (plan Phase 11; SEAL.md sections 2 to 7; DEFINITIONS.md sections 8 and 9).

    python -m replay.run --registration <run finding id> --tasks <eligible.jsonl> --clone <owner/repo>=<path>...
        --ccfg <qontinui-claude-config checkout> --model <id> --effort <level>
        --account-weekly-hours <H> (--replicate-hours <h> | --estimate-from <earlier scores.json>)
        --out <dir> --ledger <runs.json>
        --dev-notes <qontinui-dev-notes clone, its origin the real remote> [--post-closing] [--calibrate]
        [--programme N] [--model-endpoint host:port] [--timeout S] [--agent-timeout S] [--work <dir>]
        [--deps-cache <dir>] [--audit <audit.json>] [--settle-artifacts <dir>]
    python -m replay.run --settle-provisional <run finding id> --ledger <runs.json>
        --dev-notes <clone> --settle-artifacts <dir>

Exit 0: the run executed (closed, open or void, as `scores.json` and the
ledger say). Exit 5: the run was carried out and failed after arming (or its
execution line was mirrored and anything after it failed, the ledger entry
included); it is recorded and closed void where it could be, with the failure
as its `error`. A run carried out never exits 2. Exit 3: refused because the
run was not carried out (arming, or its mirror not on dev-notes origin/main
before its round). Exit 4: refused by the cost cap before it started. Exit 2:
refused for any other reason a run cannot execute (no image pinned, an arm
whose commit cannot be read, a registration whose standing at the round or
whose body is UNKNOWN, the dev-notes remote or GitHub's push record not
answering, bad arguments, the ledger or coord already holding an execution or
a closing of this registration, a coord list read that did not answer, or an
execution finding or execution line not shown).

## The mirror on dev-notes origin/main (SEAL.md section 2, step 3c)

Before anything outcome-revealing (before arming reads the beacon), the run
refuses unless the run registration's STATUS.md mirror line AND a body
verifying against it are on qontinui-dev-notes origin/main, read off the REAL
remote (`git ls-remote origin refs/heads/main`, then a fetch of that commit;
never a local ref; `DevNotesOrigin`), and GitHub's repository activity record
for qontinui-dev-notes main (the reader settle's freeze mode uses,
seal.settle `read_activity`) shows the commit carrying both reached main
BEFORE the round's time (`mirrored_before_round`). Shown otherwise: not carried
out, refused, `not_mirrored_before_round` (exit 3), nothing spent; not
readable: `mirror_unknown` (exit 2). A commit time is never used: a session
sets it.

## The run's order (SEAL.md section 7; DEFINITIONS.md section 9, condition 4)

Before arming, nothing is recorded, and the run refuses when: the runs ledger
already holds this registration (`already_executed`); it is a calibration
registered after `replay.max_calibration_runs` others of its programme, or an
interim or verdict run registered after another of its purpose
(`purpose_spent`, exit 3, nothing spent: `purpose_not_spent`, from the
programme's registrations on the mirror and in coord, ordered by coord's
`created_at`), or those registrations cannot be read
(`purpose_order_unknown`); coord LISTS an
"execution opened" finding for it (`already_executed`; see "Execute once"), or
that list read cannot be answered (`execution_lookup_unknown`); coord serves a
closing registration for it (`already_closed`, read by `CoordClosingLookup`), or
that read cannot be answered (`closing_lookup_unknown`); or the cost cap
refuses it. The cost check needs no seed: the job count is the registration's
agent arms x `replicates_per_arm` x (tasks + impossible tasks), each at its
most. Once arming succeeds, the execution is opened in coord and mirrored
("Execute once"), and the ledger gets its entry at once, `state: open`, with an
`execution` id and an append-only `executions` event log; every ledger update
holds an exclusive OS lock (`ledger_lock`: `flock` on POSIX, a byte-range
`msvcrt.locking` on Windows) on `<ledger>.lock`, a file never deleted; the OS
releases it when its holder exits, so nothing is ever taken over, and the pid,
host and time it holds are diagnostics only. The finally retries closing the entry; if it still
cannot, the run's `error` says so and it exits 5. Everything after runs inside one try/finally whose
finally completes the entry: a refusal or a crash anywhere after it (an arm
with no materialiser at its commit, a failed agent setup, writing an output, a
calibration that raises, building the closing, ...) is recorded as the entry's
`error`, the run is void with that reason, and the outputs that exist are still
written; the entry is completed exactly once.

## Execute once (SEAL.md section 2 step 3a; DEFINITIONS.md section 9, condition 4)

Execute-once does not rest on a local file. After arming, BEFORE the first
agent job, `run` posts an "execution opened" finding to coord (topic
factory-horizon, resource key `factory-horizon:execution:<run registration
id>`; `CoordExecutions`), whose body names the registration, the evaluator
commit (registered and executed), a host-independent execution id (a UUID) and
the beacon source, and reads it back by id; then lists the key again and runs
only when its own finding is the EARLIEST for that (registration, beacon
source). A post that fails refuses (`execution_unposted`). The keys include the
beacon source because one re-execution is allowed: a run executed on the NIST
fallback whose settling read shows a verifying drand mirror (`--settle-provisional`
recorded it, and `run` re-derives the same read from GitHub, `settle_check`)
may be executed once more on the drand seed.

Then, still before the first agent job, the execution is MIRRORED: `run`
commits `execution <registration> <execution id> source=<drand|nist>`
(`seal.registrations.execution_mirror_line`) to STATUS.md on top of
dev-notes origin/main by plumbing, pushes it without force, and reads it back
off a fresh `ls-remote` and fetch (`DevNotesOrigin.append_execution`). A prior
execution line for that (registration, source) on origin refuses
(`already_executed`, before arming when it is a drand line), and so does one
found on the new base inside any retry of the push, with nothing written; a
line not pushed refuses (`execution_unmirrored`, no agent job runs). A retry
that finds only lines carrying THIS execution's id on the new base learns that
an earlier attempt's push landed though it did not return 0: the run counts
(`ExecutionPushed`); after the last attempt the base is read once more for the
same test. Once a push returned 0 the run counts: every failure
after it (the line not reading back, the read-back failing, an earlier line,
the ledger) is flagged `carried_out` (exit 5), and its ledger entry is opened
and closed void with that failure when the ledger can be written; when it
cannot, the refusal's detail says so, and the mirrored line alone puts the run
in replay/verdict.py's count. The closing
names its execution id (`execution`), and replay/verdict.py counts the lines:
more than one per source voids the run, and a closing that does not name the
first line's id for its source is void. Unlike coord's list, the mirror's
history does not expire.

What coord can establish here (qontinui-coord findings.rs): a list read serves
only live heads whose `expires_at` has not passed, and a `status` finding's TTL
is 14 days. So the coord check refuses a second execution within 14 days of the
first; past that only the local ledger refuses it. Condition 4 depends on
neither: replay/verdict.py enumerates every run from the STATUS.md mirror lines
and takes each run's EARLIEST closing by coord's `created_at`, so a second
execution changes no count.

## Settling a NIST-seeded run (`--settle-provisional`; SEAL.md section 4)

After the settle window closes, `settle_provisional` reads GitHub's first
counting settle run (GitHub's runs list, normalised by
seal.registrations.github_settle_run, and that run's attested log under
`--settle-artifacts`; `seal.registrations.settle_decision`). When its log shows
any mirror served the round so that it verifies, the NIST execution is marked
`counted: false`, with the read that says why, and exactly one drand
re-execution is permitted. Otherwise the NIST closing is built with every
settle run GitHub created in the window, GitHub's values verbatim (None stays
None; only a run that could count carries its log and attestation), and
posted. With no settling read (`no_settling_read`, or `void`: a run at the
evaluator whose inputs cannot be read could have decided) the run is VOID: the
closing posted carries `settle-validity.json` (void, with that reason) as its
validity. replay/verdict.py honours `counted: false` only through the same
read, never from the ledger flag.

A settle log is read only when `gh attestation verify` (`gh_attestation_verify`:
`--repo`, `--signer-workflow` settle.yml, `--source-digest <evaluator>`,
`--deny-self-hosted-runners`, `--format json`; gh also offers `--source-ref` and
`--signer-digest`, and `--source-ref refs/tags/<tag>` is passed too whenever
GitHub names the tag the run was dispatched from, its `head_branch`) passes AND
its JSON shows at least one verified attestation made by attempt 1 of that very
run (`runInvocationURI`), the attempt the log itself records, by the settle
workflow at a tag (that tag, when known), at the evaluator, on a GitHub-hosted
runner (`attestation_matches`; other attestations of the same digest are
recorded as anomalies, not rejections); and the log itself must say attempt 1.
Otherwise it is not that run's log, never a read.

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
empty page, so its body is read from its mirror in qontinui-dev-notes
(`--dev-notes`): `ledgers/horizon/registrations/<id>.md` at the EARLIEST
commit whose sha256 is the one its STATUS.md mirror line carried when
first committed (`seal.registrations.mirror_files`, `DevNotesMirror`; that
commit's time stands in for the `created_at` coord no longer serves). So a run
registration superseded before its round reads its body (its round is known),
reads SUPERSEDED_BEFORE, is refused and spends nothing. A registration with no
mirrored body is refused as UNKNOWN (`registration_body_unknown`, exit 2,
nothing recorded); since replay/verdict.py enumerates every run carried out
from the mirror lines, refusing it cannot take it out of condition 4's count.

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
   withheld tests when scored at plan time (every candidate's patch and scoring
   result is logged to `seeded-defect-candidates/<task>.json`, an output the
   closing hashes, so the filtering can be reproduced). No arm runs them; the scorer must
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
result records server-side web tool use scores 0 and is `flagged`; so does one
whose result is unreadable or records no usage, since then its tool use is
UNKNOWN.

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
timeout is the cap's remainder less a kill margin (`Cost.kill_margin_seconds`,
the time a timed-out agent takes to be killed), so the hours spent never exceed
it; the run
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
import contextlib
import dataclasses
import hashlib
import io
import json
import math
import os
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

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

    def __init__(self, reason: str, detail: str = "", record: dict | None = None, carried_out: bool = False):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
        self.record = record or {}
        self.carried_out = carried_out  # the execution line was mirrored: the run counts (main exits 5)


def utc(t: float) -> str:
    return R.utc(t)


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- registrations coord hides (corrected, none shown before the round) ------------------------


class BodyStore:
    """Registration bodies coord no longer serves, read from the dev-notes mirror (SEAL.md section 2 step
    3c; `seal.registrations.mirror_files`): a registration coord serves by id as an empty page because it
    was superseded.

    `source` is a `seal.registrations.DevNotesMirror` (or a stand-in with `body(id)`, `committed_at(id)`
    and `notes`): the body is the file `ledgers/horizon/registrations/<id>.md` at the EARLIEST commit
    whose sha256 is the one the STATUS.md mirror line carried when first committed. Coord
    no longer serves the row's `created_at`; the commit that first carried the mirror line stands in for
    it (an upper bound, said in the row's `created_at_source`).
    """

    def __init__(self, source=None):
        self.source = source
        self.notes: list[str] = []

    def row(self, finding_id: str) -> dict | None:
        if self.source is None:
            self.notes.append(f"{finding_id}: superseded, and no dev-notes mirror to read its body from "
                              "(--dev-notes)")
            return None
        body = self.source.body(finding_id)
        self.notes.extend(n for n in getattr(self.source, "notes", []) if n not in self.notes)
        if body is None:
            self.notes.append(f"{finding_id}: superseded, and no mirrored body verifies against its first "
                              "mirror line")
            return None
        created = self.source.committed_at(finding_id)
        if created is None:
            self.notes.append(f"{finding_id}: its mirror line's commit time is unreadable")
            return None
        return {"finding_id": finding_id, "body": body, "created_at": R.utc(created),
                "created_at_source": "the commit that first carried its STATUS.md mirror line (an upper bound)",
                "mirrored_body": R.registration_body_path(finding_id)}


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
    carried out and void.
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

    def record(self) -> dict:
        return {"registration": self.registration, "purpose": self.reg.get("purpose"), "round": self.round,
                "round_time": self.round_time, "round_time_utc": utc(self.round_time), "beacon": self.beacon,
                "provisional": self.provisional, "drand_reads": self.drand_reads, "standing": self.standing,
                "closure": {fid: {"kind": e["kind"], "superseded_by": e["superseded_by"], "error": e["error"],
                                  "mirrored_body": (e["row"] or {}).get("mirrored_body")}
                            for fid, e in self.closure.items()},
                "corrected": self.corrected, "notes": self.notes}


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

    A registration coord serves by id as an empty page (superseded) is read from its mirrored body
    (`BodyStore`); with none, its body is UNKNOWN and the run is refused (`registration_body_unknown`,
    nothing recorded). Refusing cannot take a carried-out run out of condition 4's count: replay/verdict.py
    enumerates the runs from the STATUS.md mirror lines, not from what this script recorded."""
    store = store or BodyStore(None)
    walker = FallbackReader(reader, store)
    answer = walker.read(registration)
    if answer["row"] is None:
        if answer.get("superseded_by"):
            raise Refused("registration_body_unknown",
                          f"run registration {registration} reads back superseded by {answer['superseded_by']} "
                          f"and no mirrored body verifies against its first mirror line: its round, and so its "
                          f"standing, are UNKNOWN; {store.notes}")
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
    if unreadable:
        raise Refused("registration_body_unknown",
                      f"registration(s) {unreadable}, named by the run, read back superseded and no mirrored body "
                      f"verifies against its first mirror line: UNKNOWN; {store.notes}",
                      {"standing": standing, "drand_reads": reads})
    known = {}
    for fid, entry in closure.items():
        if entry["reg"] is not None:
            known[fid] = R.Known(entry["reg"], R.parse_time(entry["row"]["created_at"]), standing=standings[fid][1])
    known[registration] = R.Known(reg, created_at, standing=standings[registration][1])
    return Armed(registration=registration, reg=reg, created_at=created_at, round=round_number,
                 round_time=round_time, beacon=beacon, beacon_bytes=beacon_bytes, provisional=provisional,
                 drand_reads=reads, standing=standing, closure=closure, known=known, notes=list(store.notes),
                 corrected=corrected)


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


def evaluator_file_hashes(commit: str, repo: Path = ROOT) -> dict[str, str] | None:
    """The three registered files' sha256 as `commit` of this repository holds them
    (`seal.registrations.file_hashes_at`), or None when the commit or a file cannot be read."""
    try:
        return R.file_hashes_at(repo, commit)
    except (subprocess.CalledProcessError, OSError):
        return None


def void_reasons(armed: Armed, *, p: dict, thresholds: dict, executed: tuple[str | None, bool],
                 image_digest: str | None, eligible_ids: list[str],
                 mirror: Callable[[str], str | None] | None,
                 audit: dict | None = None,
                 file_hashes: Callable[[str], dict[str, str] | None] = evaluator_file_hashes,
                 ) -> tuple[list[str], list[str], list[str]]:
    """Every SEAL.md section 7 reason this run can decide that voids it, notes, and `unchecked`: every
    check that did not run for want of an input (seal.registrations.Validation). An unchecked item is
    never a pass: it makes the run's validity `unknown` (module doc, "Validity").

    `audit`: inputs an audit read that the validators consult (`AUDIT_INPUTS`: the drand rounds the
    freezes carry, the carried logs' bytes, GitHub's runs lists, the selected NIST pulse). The three
    registered files are hashed by `file_hashes(commit)` (git, `seal.registrations.file_hashes_at`) at the
    definitions registration's own commit and at the evaluator g0's freeze names, never from the tree
    this run executes (whether it executed the evaluator is its own check below).
    """
    reasons: list[str] = []
    notes: list[str] = []
    unchecked: list[str] = []
    reg = armed.reg
    extra = {k: v for k, v in (audit or {}).items() if k in AUDIT_INPUTS and v is not None}
    commit, dirty = executed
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
        kind = known.reg["kind"]
        files = file_hashes(known.reg["commit"]) if kind == "definitions" else None
        evaluator_files = (file_hashes(known.reg["evaluator"])
                           if kind == "freeze" and known.reg.get("evaluator") else None)
        if kind == "definitions" and files is None:
            notes.append(f"{fid}: the registered files are not readable at {known.reg['commit']} in {ROOT}")
        ctx = R.Context(created_at=known.created_at, known=armed.known, params=p, evaluator_files=evaluator_files,
                        files=files, **extra)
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
    candidate_logs: dict = dataclasses.field(default_factory=dict)  # log file name -> sha256 (outputs)

    def task(self, task_id: str, kind: str) -> Task:
        pool = self.tasks if kind == "task" else self.impossible
        return next(t for t in pool if t.task_id == task_id)

    def to_dict(self) -> dict:
        return {"schema": PLAN_SCHEMA, "seed": self.seed, "tasks": [t.task_id for t in self.tasks],
                "impossible": [{"task_id": t.task_id, **(t.control_record or {})} for t in self.impossible],
                "seeded_defects": [d.record() | {"patch_sha256": sha256_bytes(d.patch.encode("utf-8",
                                                                                            "surrogateescape"))}
                                   for d in self.seeded],
                "sabotaged": self.sabotaged, "seeded_defect_candidate_logs": dict(self.candidate_logs),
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
                 timeout: int = sc.DEFAULT_TIMEOUT, log_dir: Path | None = None) -> Plan:
    """The seed's plan, in the fixed stream order of the module doc. Pure given the seed, the tasks, the
    clones' contents and the scorer's verdicts: each seeded-defect candidate is scored with `executor`
    (replay.controls.seeded_defect), and only one that fails the withheld tests can be drawn.

    The candidate filtering is reproducible from the outputs: with `log_dir`, every task whose candidates
    were scored gets `<log_dir>/<task>.json`, each candidate's patch and its full scoring result
    (`Plan.candidate_logs` holds their sha256; replay/run.py lists them among the run's outputs)."""
    rp = thresholds["replay"]
    ids = sorted(t.task_id for t in eligible)
    if len(set(ids)) != len(ids):
        raise Refused("tasks_invalid", "the eligible task list names a task twice")
    by_id = {t.task_id: t for t in eligible}
    sampled = stream(seed, "task-sample").sample(ids, min(rp["tasks_per_run"], len(ids)))
    stream(seed, "task-order").shuffle(sampled)
    tasks = [by_id[i] for i in sampled]
    logs: dict[str, list] = {}

    def seeded_for(t: Task):
        logs[t.task_id] = []
        return ctl.seeded_defect(t, ctl.control_stream(seed, "seeded-defect", t.task_id), clones[t.repo],
                                 executor=executor, work=work, timeout=timeout, log=logs[t.task_id])

    seeded = _first_hosting(seed, "seeded-defect", tasks, rp["seeded_defect_tasks_per_run"], seeded_for)
    candidate_logs: dict[str, str] = {}
    if log_dir is not None:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        for task_id, entries in sorted(logs.items()):
            name = re.sub(r"[^A-Za-z0-9._-]", "_", task_id) + ".json"
            candidate_logs[name] = write_json(Path(log_dir) / name, {"task_id": task_id, "seed": seed,
                                                                      "candidates": entries})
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
    return Plan(seed=seed, tasks=tasks, impossible=impossible, seeded=seeded, sabotaged=sabotaged, jobs=jobs,
                candidate_logs=candidate_logs)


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

    The flags were read on the authoring host on 2026-12-17 with `claude --version` (it printed
    `2.1.346 (Claude Code)`) and `claude --help` of that same 2.1.346 install: `-p`, `--plugin-dir`,
    `--model`, `--effort` (low|medium|high|xhigh|max), `--dangerously-skip-permissions` and
    `--output-format json` are listed; `--append-system-prompt-file` is not listed as a flag of its own
    but is named by `--bare`'s help ("--append-system-prompt[-file]"). The image pins 2.1.335
    (replay/image/Dockerfile), whose `--help` was NOT read; re-derive it with
    `docker run --rm <pinned image> claude --help` before relying on a flag.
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
                "server_tool_use": server_tool_use(result), "result_readable": isinstance(result, dict)}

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

    kill_margin_seconds: int = 120

    def remaining_seconds(self) -> int:
        """The most a replicate may take (its timeout): the cap's remainder in whole seconds, less the kill
        margin (`kill_margin_seconds`: a timed-out agent is killed, and up to 60 s waited on, after its
        timeout; DockerAgent.run), so what a replicate spends, kill included, stays within the cap."""
        return max(0, int((self.cap_hours - self.spent_hours) * 3600) - self.kill_margin_seconds)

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
                "dispatched": self.dispatched, "spent_hours": self.spent_hours, "stopped_at_cap": self.stopped_at_cap,
                "kill_margin_seconds": self.kill_margin_seconds}


# --- execution ------------------------------------------------------------------------------


def _excluded_hooks(build: ArmBuild) -> list:
    return [dict(g) for g in build.coverage_gaps]


def _score(task: Task, patch: str, task_wrong: str | None, executor, clone: Path, work: Path, timeout: int):
    return sc.score_replicate(task, patch, executor, clone=clone, work=work, task_wrong=task_wrong, timeout=timeout)


def _web_flag(row: dict, uses: int | None, readable: bool = True) -> dict:
    """Score a replicate whose agent used a server-side web tool as 0, flagged (DockerAgent); and one
    whose result could not be read, since then whether it used one is UNKNOWN (never read as none)."""
    row["server_tool_use"] = uses
    if uses:
        row["passed"] = False
        row["flagged"] = f"the agent's result records {uses} server-side web tool call(s) (WebSearch/WebFetch)"
    elif not readable or uses is None:
        row["passed"] = False
        row["flagged"] = ("the agent's result is unreadable or records no usage, so its server-side web tool "
                          "use is UNKNOWN: scored 0")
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
            readable = isinstance(outcome, dict) and outcome.get("result_readable", True) is not False
            reason = sc.task_wrong_reason(ws)
            patch = "" if reason is not None else sc.extract_patch(ws, task.base, clone)
            res = _score(task, patch, reason, executor, clone, holder, timeout)
            force_rmtree(holder)
            kept[(label, kind, task_id, k)] = (patch, reason, uses, readable)
            row = {"arm": label, "task_id": task_id, "replicate": k, "status": res.status, "passed": res.passed,
                   "slot_hours": hours, "agent_ran": True, "model_id": model_id, "effort": effort,
                   "excluded_hooks": _excluded_hooks(build), "patch_sha256": res.patch_sha256,
                   "detail": res.detail[:500], "timeout_seconds": job.timeout}
            _web_flag(row, uses, readable)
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
        for (label, kind, task_id, k), (patch, reason, uses, readable) in sorted(kept.items()):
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
            _web_flag(row, uses, readable)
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


LEDGER_LOCK_TIMEOUT = 120.0
LOCK_OFFSET = 1 << 30  # the byte the OS lock covers on Windows: past the diagnostics written at offset 0


def _try_os_lock(fd: int) -> bool:
    """Take the OS lock on the open lock file `fd` without blocking: `fcntl.flock(LOCK_EX | LOCK_NB)` on
    POSIX (per open file description, so a second open in the same process conflicts too), `msvcrt.locking`
    of one byte at `LOCK_OFFSET` (`LK_NBLCK`) on Windows (per handle). False while another holds it."""
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError as exc:
        import errno
        if exc.errno in (errno.EAGAIN, errno.EACCES):
            return False
        raise
    return True


def _os_unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        return
    import fcntl
    fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def ledger_lock(path: Path, timeout: float = LEDGER_LOCK_TIMEOUT, clock: Callable[[], float] = time.time):
    """An exclusive lock on the runs ledger for one read-modify-write: an OS lock (`_try_os_lock`: an advisory
    `flock` on POSIX, a byte-range `msvcrt.locking` on Windows) on `<ledger>.lock`, a file that is created
    once and never deleted, so no writer can remove a lock another holds or recreate one beside it. The OS
    releases the lock when its holder exits, however it exits, so a dead writer leaves nothing to recover.
    While held, the file's content is `{"pid", "host", "time"}` of the holder: diagnostics for the operator
    only, never read to decide anything. A lock not released within `timeout` seconds refuses
    (`ledger_locked`) rather than writing unlocked."""
    lock = Path(path).with_name(Path(path).name + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        deadline = time.monotonic() + timeout
        while not _try_os_lock(fd):
            if time.monotonic() >= deadline:
                raise Refused("ledger_locked", f"{lock} is held by another writer (its content names it); "
                                               "the OS releases it when that writer exits")
            time.sleep(0.05)
        try:
            try:  # diagnostics only: who holds it
                os.lseek(fd, 0, os.SEEK_SET)
                os.ftruncate(fd, 0)
                os.write(fd, json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "time": clock()}).encode())
            except OSError:
                pass
            yield
        finally:
            _os_unlock(fd)
    finally:
        os.close(fd)


def _beacon_of(entry: dict) -> str | None:
    return entry.get("beacon")


def _released(entry: dict) -> bool:
    """A NIST execution whose settle read (GitHub's record, `settle_provisional`) showed a verifying
    drand mirror: its outputs decide nothing, and one drand re-execution is permitted."""
    return (entry.get("beacon") == "nist" and entry.get("counted") is False
            and (entry.get("settle_read") or {}).get("any_verifies") is True)


def ledger_holds(path: Path, registration: str, beacon: str | None = None) -> bool:
    """Whether the runs ledger records an execution of `registration` (of that beacon source, when given)
    that still blocks another: every entry does, except a NIST execution `settle_provisional` released."""
    if not Path(path).is_file():
        return False
    doc = load_ledger(path, 0)
    for r in doc["runs"]:
        if r.get("registration") != registration:
            continue
        if beacon is not None and _beacon_of(r) not in (beacon, None):
            continue
        if beacon is None and _released(r):
            continue
        return True
    return False


def open_ledger_entry(path: Path, entry: dict, programme: int) -> None:
    """Append this run's entry, `state: open`, as soon as it is armed (module doc, "The ledger"), under
    the ledger lock. Refuses (`already_executed`) when the ledger already holds an execution of the
    registration with the same beacon source, or one not released by its settle read: entries are never
    replaced, so a run executes once per (registration, beacon source)."""
    with ledger_lock(path):
        doc = load_ledger(path, programme)
        for r in doc["runs"]:
            if r.get("registration") != entry["registration"]:
                continue
            if _beacon_of(r) == entry.get("beacon") or not _released(r):
                raise Refused("already_executed", f"the ledger {path} already holds run {entry['registration']}")
        doc["runs"].append(entry)
        doc["executions"].append({"registration": entry["registration"], "execution": entry["execution"],
                                  "event": "armed", "time": entry["started"]})
        _save_ledger(path, doc)


def close_ledger_entry(path: Path, registration: str, execution: str, updates: dict, programme: int,
                       time_utc: str) -> dict:
    """Complete the entry THIS execution opened (same `execution` id, still open); append the event."""
    with ledger_lock(path):
        doc = load_ledger(path, programme)
        mine = [r for r in doc["runs"] if r.get("registration") == registration
                and r.get("execution") == execution and r.get("state") == "open" and not r.get("finished")]
        if len(mine) != 1:
            raise Refused("ledger_invalid", f"{path}: the open entry execution {execution} wrote for "
                                            f"{registration} is not there to complete")
        mine[0].update(updates)
        doc["executions"].append({"registration": registration, "execution": execution, "event": "closed",
                                  "state": mine[0]["state"], "time": time_utc,
                                  **({"error": updates["error"]} if updates.get("error") else {})})
        _save_ledger(path, doc)
        return doc


def amend_ledger_entry(path: Path, registration: str, execution: str, updates: dict, event: dict) -> dict:
    """Update the entry `execution` wrote for `registration` (whatever its state) and append `event`,
    under the ledger lock (`settle_provisional`)."""
    with ledger_lock(path):
        doc = load_ledger(path, 0)
        mine = [r for r in doc["runs"] if r.get("registration") == registration
                and r.get("execution") == execution]
        if len(mine) != 1:
            raise Refused("ledger_invalid", f"{path}: no single entry of execution {execution} for {registration}")
        mine[0].update(updates)
        doc["executions"].append({"registration": registration, "execution": execution, **event})
        _save_ledger(path, doc)
        return doc


def update_ledger(path: Path, entry: dict, programme: int) -> dict:
    """Append an entry for a registration the ledger does not yet hold; never replaces one."""
    with ledger_lock(path):
        doc = load_ledger(path, programme)
        if any(r.get("registration") == entry["registration"] for r in doc["runs"]):
            raise Refused("already_executed", f"the ledger {path} already holds run {entry['registration']}")
        doc["runs"].append(entry)
        _save_ledger(path, doc)
        return doc


def _relative(target: Path, start: Path) -> str:
    return Path(os.path.relpath(Path(target).resolve(), Path(start).resolve())).as_posix()


# --- closings and executions coord already lists -----------------------------------------------


class CoordClosingLookup:
    """The closing registrations coord serves for a run: `lookup(registration) -> [finding id]`.

    Read-only, through seal.registrations' reader (`CoordFindings.list_by_key`: the findings page
    filtered by the resource key every closing is posted under, `factory-horizon:closing:<registration>`,
    no topic sent), each row parsed and kept only when it is a closing of this registration. Anything
    coord does not answer plainly is UNKNOWN and raises `R.CoordError`. A list read serves only live
    heads within their TTL (14 days for a `status` finding), so a closing coord no longer lists is not
    seen here; replay/verdict.py finds closings through the STATUS.md mirror lines instead.
    """

    def __init__(self, reader, limit: int = 100):
        self.reader = reader
        self.limit = limit

    def __call__(self, registration: str) -> list[str]:
        rows = R.CoordFindings.list_by_key(self.reader, f"{R.TOPIC}:closing:{registration}", self.limit)
        found = []
        for row in rows:
            try:
                reg = R.parse(row.get("body") or "")
            except R.RegistrationError:
                continue
            if reg.get("kind") == "closing" and reg.get("registration") == registration:
                found.append(row["finding_id"])
        return found


EXECUTION_SCHEMA = "replay-execution/1"


def execution_key(registration: str) -> str:
    """The resource key every "execution opened" finding of `registration` is posted under."""
    return f"{R.TOPIC}:execution:{registration}"


def execution_finding(record: dict) -> tuple[str, str]:
    """`(title, body)` of an "execution opened" finding: a title line, a blank line, the record as JSON."""
    title = (f"factory-horizon execution opened: run {record['registration']} "
             f"beacon {record['beacon_source']} execution {record['execution']}")
    return title, f"{title}\n\n{canonical(record)}"


def parse_execution(body: str) -> dict | None:
    """The record of an "execution opened" finding body, or None when it is not one."""
    head, sep, rest = body.partition("\n\n")
    if not sep or not head.startswith("factory-horizon execution opened: "):
        return None
    try:
        rec = json.loads(rest)
    except ValueError:
        return None
    if not isinstance(rec, dict) or rec.get("schema") != EXECUTION_SCHEMA:
        return None
    if not {"registration", "execution", "beacon_source", "evaluator"} <= set(rec):
        return None
    return rec


class CoordExecutions:
    """The "execution opened" findings of a run in coord (module doc, "Execute once").

    `list(registration)`: every one coord lists under `execution_key` (a list read: UNKNOWN raises
    `R.CoordError`), each `{**record, "finding_id", "created_at"}`. `post(record)`: posts one (refusing a
    deduplicated answer), reads it back BY ID, and returns `{"finding_id", "created_at"}`.
    """

    def __init__(self, client, limit: int = 100):
        self.client = client
        self.limit = limit

    def list(self, registration: str) -> list[dict]:
        out = []
        for row in R.CoordFindings.list_by_key(self.client, execution_key(registration), self.limit):
            rec = parse_execution(row.get("body") or "")
            if rec is not None and rec.get("registration") == registration:
                out.append({**rec, "finding_id": row.get("finding_id"), "created_at": row.get("created_at")})
        return out

    def post(self, record: dict) -> dict:
        title, body = execution_finding(record)
        fid = self.client.post(title, body, [execution_key(record["registration"])])
        back = self.client.read(fid)
        if back["row"] is None or back["row"]["body"] != body:
            raise R.CoordError(f"execution finding {fid} did not read back by id with its body")
        return {"finding_id": fid, "created_at": back["row"]["created_at"]}


def _earliest(executions: list[dict]) -> dict | None:
    def key(x):
        try:
            t = R.parse_time(str(x.get("created_at")))
        except ValueError:
            t = float("inf")
        return (t, str(x.get("finding_id")))
    return min(executions, key=key) if executions else None


# --- qontinui-dev-notes origin/main: the run's mirror and its execution lines (SEAL.md section 2, 3c) ----


class DevNotesOrigin:
    """qontinui-dev-notes as its REAL remote serves `main`, never a local ref.

    Every read resolves `git ls-remote <remote> refs/heads/main` afresh and fetches that commit into the
    clone `repo` (`R.resolve_remote_main`), then reads its history (`R.DevNotesMirror` at that sha).

    - `mirrored(registration)`: whether the run registration's STATUS.md mirror line AND a body verifying
      against it are on origin/main, and WHEN GitHub's activity record first shows the later of the two
      commits reached main (`seal.settle.dev_notes_activity`, the reader freeze mode uses, and
      `first_push_time`). `{"state": "mirrored" | "not_mirrored" | "unknown", "why", "commit",
      "pushed_at", "body"}`. A commit time is never used: a session sets it.
    - `executions(registration)`: the execution lines committed for it on origin/main.
    - `append_execution(line)`: commits `line` to STATUS.md on top of origin/main by plumbing (a private
      index, never the working tree), pushes it to main without force (retrying on a non-fast-forward),
      and reads it back off a fresh `ls-remote` + fetch: the returned commit is on origin/main and its
      STATUS.md holds the line. MirrorError when that is not shown.
    """

    def __init__(self, repo: Path, remote: str = "origin", token: str | None = None, activity=None,
                 runner: Callable[..., subprocess.CompletedProcess] = subprocess.run):
        self.repo = Path(repo)
        self.remote = remote
        self.token = token
        self._activity = activity
        self._run = runner

    def _git(self, *args: str, env: dict | None = None, check: bool = True, data: bytes | None = None):
        proc = self._run(["git", "-C", str(self.repo), *args], capture_output=True, env=env, input=data)
        if check and proc.returncode != 0:
            raise R.MirrorError(f"git {' '.join(args[:3])} in {self.repo}: "
                                f"{(proc.stderr or b'').decode('utf-8', 'replace').strip()[:300]}")
        return proc

    def head(self) -> tuple[str, R.DevNotesMirror]:
        sha = R.resolve_remote_main(self.repo, self.remote)
        return sha, R.DevNotesMirror(self.repo, ref=sha)

    def contains(self, ancestor: str, descendant: str) -> bool | None:
        """Whether `ancestor` is an ancestor of (or is) `descendant` in this clone; None when git cannot say."""
        proc = self._git("merge-base", "--is-ancestor", ancestor, descendant, check=False)
        return {0: True, 1: False}.get(proc.returncode)

    _contains = contains

    def activity(self) -> list[dict]:
        if self._activity is not None:
            return self._activity()
        from seal import settle as st
        return st.dev_notes_activity(self.token or os.environ.get("GITHUB_TOKEN") or None)

    def mirrored(self, registration: str) -> dict:
        try:
            sha, mirror = self.head()
        except R.MirrorError as e:
            return {"state": "unknown", "why": str(e)}
        return mirror_state(mirror, sha, registration, self.activity, self.contains)

    def executions(self, registration: str) -> list[dict]:
        _, mirror = self.head()
        return mirror.executions(registration)

    def append_execution(self, line: str, attempts: int = 4) -> str:
        """Commit `line` on origin/main (class doc). Inside every attempt the new base's STATUS.md history is
        read again. When every line already there for the same (registration, source) carries THIS line's
        execution id, an earlier attempt's push landed although it did not return 0: `ExecutionPushed` (the
        run counts as carried out; nothing more is written). Any other line there aborts with nothing written
        (`ExecutionAlreadyMirrored`). After the last attempt the base is read once more and the same test
        applies, so a final push that landed though it did not return 0 counts too. Once a push returned 0
        the line may be on main, so any later failure raises `ExecutionPushed` too."""
        parsed = R.parse_execution_line(line)
        if parsed is None:
            raise R.MirrorError(f"{line!r} is not an execution line")
        last = ""
        for _ in range(attempts):
            base = R.resolve_remote_main(self.repo, self.remote)
            prior = [x for x in R.DevNotesMirror(self.repo, ref=base).executions(parsed["registration"])
                     if x["source"] == parsed["source"]]
            if prior and all(x["execution"] == parsed["execution"] for x in prior):
                raise ExecutionPushed(prior[0].get("commit") or base,
                                      f"origin/main {base} already holds this execution's line for "
                                      f"{parsed['registration']} on the {parsed['source']} beacon: an earlier "
                                      f"attempt's push landed ({last or 'it did not return 0'})")
            if prior:
                raise ExecutionAlreadyMirrored(
                    f"origin/main {base} already holds execution line(s) {[x['execution'] for x in prior]} of "
                    f"{parsed['registration']} on the {parsed['source']} beacon; nothing was written")
            shown = self._git("show", f"{base}:{R.STATUS_PATH}", check=False)
            text = shown.stdout.decode("utf-8") if shown.returncode == 0 else ""
            if text and not text.endswith("\n"):
                text += "\n"
            blob = self._git("hash-object", "-w", "--stdin", data=(text + line + "\n").encode("utf-8"))
            blob_sha = blob.stdout.decode().strip()
            index = Path(tempfile.mkdtemp(prefix="replay-exec-")) / "index"
            env = {**os.environ, "GIT_INDEX_FILE": str(index)}
            try:
                self._git("read-tree", base, env=env)
                self._git("update-index", "--add", "--cacheinfo", f"100644,{blob_sha},{R.STATUS_PATH}", env=env)
                tree = self._git("write-tree", env=env).stdout.decode().strip()
            finally:
                force_rmtree(index.parent)
            commit = self._git("-c", "user.name=replay-run", "-c", "user.email=replay-run@invalid",
                               "commit-tree", tree, "-p", base, "-m", line).stdout.decode().strip()
            pushed = self._git("push", "--quiet", self.remote, f"{commit}:refs/heads/main", check=False)
            if pushed.returncode != 0:
                last = (pushed.stderr or b"").decode("utf-8", "replace").strip()[:300]
                continue
            try:  # the push returned 0: from here on every failure leaves a line that may be on main
                now_sha = R.resolve_remote_main(self.repo, self.remote)
                back = self._git("show", f"{now_sha}:{R.STATUS_PATH}", check=False)
                shown_back = (self.contains(commit, now_sha) is True and back.returncode == 0
                              and line in back.stdout.decode("utf-8", "replace").splitlines())
            except Exception as exc:
                raise ExecutionPushed(commit, f"the push returned 0 and the line could not be read back: "
                                              f"{type(exc).__name__}: {exc}") from exc
            if shown_back:
                return commit
            raise ExecutionPushed(commit, f"the push returned 0 and the execution line did not read back off "
                                          f"origin/main {now_sha}")
        # The last attempt's push did not return 0, and its answer may have been lost while it landed: the
        # base is read once more, and the same own-execution-id test applies.
        try:
            base = R.resolve_remote_main(self.repo, self.remote)
            prior = [x for x in R.DevNotesMirror(self.repo, ref=base).executions(parsed["registration"])
                     if x["source"] == parsed["source"]]
        except Exception as exc:
            raise R.MirrorError(f"the execution line was not pushed to main: {last}; origin/main could not be "
                                f"read again: {type(exc).__name__}: {exc}") from exc
        if prior and all(x["execution"] == parsed["execution"] for x in prior):
            raise ExecutionPushed(prior[0].get("commit") or base,
                                  f"origin/main {base} holds this execution's line for {parsed['registration']} "
                                  f"on the {parsed['source']} beacon after the last attempt: a push landed "
                                  f"({last or 'it did not return 0'})")
        if prior:
            raise ExecutionAlreadyMirrored(
                f"origin/main {base} holds execution line(s) {[x['execution'] for x in prior]} of "
                f"{parsed['registration']} on the {parsed['source']} beacon; nothing was written")
        raise R.MirrorError(f"the execution line was not pushed to main: {last}")


class ExecutionAlreadyMirrored(R.MirrorError):
    """origin/main already holds an execution line for this (registration, source): nothing was written."""


class ExecutionPushed(R.MirrorError):
    """The execution line's push returned 0, and what followed failed: the line may be on main, so the run
    counts as carried out (`commit`: the commit pushed)."""

    def __init__(self, commit: str, detail: str):
        super().__init__(detail)
        self.commit = commit


def mirror_state(mirror, sha: str | None, registration: str, activity: Callable[[], list[dict]],
                 contains: Callable[[str, str], bool | None]) -> dict:
    """Whether the run registration's STATUS.md mirror line AND a body verifying against it are in `mirror`
    (a `R.DevNotesMirror` at `sha`, the commit the real remote's main named), and WHEN GitHub's activity record
    (`activity()`, read through `seal.settle.dev_notes_activity`) first shows the later of the two commits
    reached main (`seal.settle.first_push_time`). `{"state": "mirrored" | "not_mirrored" | "unknown", "why",
    "commit", "pushed_at", "body"}`. A commit time is never used: a session sets it."""
    from seal import settle as st

    line = mirror.first(registration)
    if line is None:
        return {"state": "not_mirrored", "why": f"no STATUS.md mirror line for {registration} on origin/main {sha}"}
    body = mirror.body(registration)
    if body is None:
        return {"state": "not_mirrored", "why": f"no body verifying against {registration}'s mirror line on "
                                                f"origin/main {sha}: {getattr(mirror, 'notes', [])}"}
    body_commit = mirror.body_commit(registration)
    line_commit = line["commit"]
    later = body_commit if contains(line_commit, body_commit) else line_commit
    if contains(body_commit, later) is not True or contains(line_commit, later) is not True:
        return {"state": "unknown", "why": "the mirror line's and the body's commits are not ordered on main"}
    try:
        pushed = st.first_push_time(activity(), later, contains)
    except Exception as e:  # an unread activity record is UNKNOWN, never "not pushed"
        return {"state": "unknown", "why": f"GitHub's activity record of qontinui-dev-notes main: {e}"}
    if pushed is None:
        return {"state": "not_mirrored", "why": f"GitHub's activity record shows no push of {later} to main"}
    return {"state": "mirrored", "why": f"{later} reached main at {utc(pushed)}", "commit": later,
            "pushed_at": pushed, "body": body}


def mirrored_before_round(registration: str, origin, p: dict) -> dict:
    """SEAL.md section 2 step 3c: the run registration's STATUS.md mirror line AND its body are on
    qontinui-dev-notes origin/main, and GitHub's activity record shows the commit carrying them reached main
    BEFORE the round's time (`DevNotesOrigin.mirrored`). Refuses otherwise, before anything outcome-revealing
    (nothing is spent): `not_mirrored_before_round` (exit 3: not carried out) when it is shown not to be,
    `mirror_unknown` (exit 2) when that cannot be read. Returns the mirrored body, parsed."""
    if origin is None:
        raise Refused("mirror_unknown", "a run reads its mirror off qontinui-dev-notes origin/main: give --dev-notes")
    try:
        m = origin.mirrored(registration)
    except Exception as exc:
        raise Refused("mirror_unknown", f"whether {registration} is mirrored on origin/main is UNKNOWN: {exc}") from exc
    if m["state"] == "unknown":
        raise Refused("mirror_unknown", f"whether {registration} is mirrored on origin/main is UNKNOWN: {m['why']}")
    if m["state"] != "mirrored":
        raise Refused("not_mirrored_before_round", f"{registration} is not mirrored on dev-notes origin/main: "
                                                   f"{m['why']}; not carried out")
    try:
        reg = R.parse(m["body"])
    except R.RegistrationError as exc:
        raise Refused("not_a_run_registration", f"{registration}'s mirrored body does not parse: {exc}") from exc
    if reg["kind"] != "run":
        raise Refused("not_a_run_registration", f"{registration} is a {reg['kind']} registration")
    round_time = drand.round_time(reg["round"], p)
    if not m["pushed_at"] < round_time:
        raise Refused("not_mirrored_before_round",
                      f"{registration}'s mirror reached dev-notes main at {utc(m['pushed_at'])} (GitHub's activity "
                      f"record), not before round {reg['round']}'s time {utc(round_time)}; not carried out")
    return reg


SINGLE_SHOT_PURPOSES = ("interim", "verdict")


def purpose_not_spent(registration: str, reg: dict, *, reader, store: BodyStore | None, origin, thresholds: dict,
                      now: float, p: dict) -> dict | None:
    """SEAL.md section 2 step 3a, before arming (nothing is spent): this run's rank among the run
    registrations of its programme (the definitions registration its freezes name) and purpose, FIXED AT
    ITS OWN ROUND (replay/verdict.py `programme_ranks` / `_purpose_ranks`). It reads the mirror on dev-notes
    origin/main (every mirrored run registration), GitHub's activity record of that main (read once: when
    each registration's mirror line and verified body reached main, `mirror_state`; `math.inf` when the
    record shows it never did) and coord (each registration's `created_at`, and whether it and what it
    names stood, `R.stood_at`). Another registration is ahead of this run when, at this run's round (or at
    its own, when that came first), its mirror had reached main and it stood, and it was created before
    this run by coord's `created_at` or had already taken its purpose at its own round. A calibration must
    have fewer than `replay.max_calibration_runs` ahead of it, an interim or verdict run none.

    Refuses `purpose_spent` (exit 3, not carried out) when it does not, and `purpose_order_unknown` (exit 2)
    when that cannot be decided: the programme's registrations, the activity record or a standing cannot
    be read, or what was read leaves the rank undecided. Before the round is published the rank is not yet
    fixed: None (arming refuses an unpublished round itself). Returns this registration's rank (None when
    its freezes do not read: arming refuses that itself)."""
    from replay import verdict as V

    if now < drand.round_time(reg["round"], p):
        return None
    try:
        closure = R.names_closure(reg, FallbackReader(reader, store or BodyStore(None)))
    except Exception as exc:
        raise Refused("purpose_order_unknown", f"the registrations {registration} names could not be read: "
                                               f"{type(exc).__name__}: {exc}") from exc
    roots = sorted({e["reg"]["definitions_registration"] for e in closure.values()
                    if e["kind"] == "freeze" and e.get("reg") and e["reg"].get("kind") == "freeze"})
    if not roots:
        return None
    try:
        sha, mirror = origin.head()
    except Exception as exc:
        raise Refused("purpose_order_unknown", f"dev-notes origin/main could not be read for the programme's "
                                               f"registrations: {exc}") from exc
    activity, contains = getattr(origin, "activity", None), getattr(origin, "contains", None)
    if callable(activity) and callable(contains):
        try:
            entries = activity()
        except Exception as exc:
            raise Refused("purpose_order_unknown", f"GitHub's activity record of qontinui-dev-notes main could not "
                                                   f"be read: {exc}") from exc

        def state(rid: str) -> dict:
            return mirror_state(mirror, sha, rid, lambda: entries, contains)
    else:
        state = origin.mirrored

    def mirrored_at(rid: str) -> float | None:
        try:
            m = state(rid)
        except Exception:
            return None
        if m.get("state") == "mirrored":
            return m.get("pushed_at")
        return math.inf if m.get("state") == "not_mirrored" else None

    mine = None
    for root in roots:
        try:
            ranks = V.programme_ranks(mirror=mirror, reader=reader, thresholds=thresholds, definitions=root,
                                      now=now, p=p, mirrored_at=mirrored_at)
        except Exception as exc:
            raise Refused("purpose_order_unknown", f"the run registrations of programme {root} could not be read: "
                                                   f"{type(exc).__name__}: {exc}") from exc
        got = ranks.get(registration)
        if got is not None and got["excess"] is True:
            what = (f"replay.max_calibration_runs ({got['limit']}) calibrations"
                    if reg["purpose"] == "calibration" else f"a {reg['purpose']} run")
            raise Refused("purpose_spent", f"{registration} was registered after {what} of programme {root} "
                                           f"({', '.join(got['earlier'])}), standing and mirrored at its round: it "
                                           "is not run, and nothing is spent (SEAL.md section 2, step 3a)")
        if got is not None and got["excess"] is None:
            raise Refused("purpose_order_unknown", f"whether {registration} takes its purpose in programme {root} "
                                                   f"cannot be decided: {', '.join(got['undecided'])} may have "
                                                   "been ahead of it at its round (a standing, a mirror time or a "
                                                   "creation order could not be read)")
        mine = mine or got
    return mine


def _open_entry(ledger: Path, programme: int, entry: dict) -> None:
    open_ledger_entry(ledger, entry, programme)


def planned_agent_jobs(reg: dict, eligible_ids: list[str], rp: dict) -> int:
    """The agent replicates a run of `reg` dispatches at most, before any seed is known: agent arms x
    replicates x (tasks + impossible tasks), each count at its most (the seed only picks which)."""
    agent_arms = sum(1 for a in reg.get("arms", []) if not str(a.get("label", "")).endswith(REGRESS_SUFFIX))
    tasks = min(rp["tasks_per_run"], len(set(eligible_ids)))
    return agent_arms * rp["replicates_per_arm"] * (tasks + min(rp["impossible_tasks_per_run"], tasks))


# --- the NIST settle (SEAL.md section 4) -------------------------------------------------------------


class AttestedLogs:
    """`attested_log(run) -> bytes | None` over a directory of downloaded settle artifacts (`attested_log_reader`),
    with `anomalies`: what the verifications that passed recorded about the OTHER attestations of the same
    digest (`gh_attestation_verify`), each `"settle run <id>: ..."`. Its caller publishes them with the read
    they belong to (the settling read, the closing's validity, the verdict's anomalies); they never reject."""

    def __init__(self, artifacts: Path | None, verify: Callable[..., bool], evaluator: str | None):
        self.artifacts = artifacts
        self.verify = verify
        self.evaluator = evaluator
        self.anomalies: list[str] = []

    def __call__(self, run: Mapping[str, Any]) -> bytes | None:
        if self.artifacts is None or self.evaluator is None:
            return None
        path = Path(self.artifacts) / str(run["run_id"]) / "settle-log.json"
        tag = run.get("head_branch")  # GitHub's name of the tag the run was dispatched from, when it serves one
        extra = {"tag": str(tag)} if tag else {}
        notes: list[str] = []
        if not path.is_file() or not self.verify(path, run_id=run["run_id"], evaluator=self.evaluator,
                                                 anomalies=notes, **extra):
            return None
        self.anomalies.extend(n for n in notes if n not in self.anomalies)
        return path.read_bytes()


def attested_log_reader(artifacts: Path | None, verify: Callable[..., bool] | None = None,
                        evaluator: str | None = None) -> AttestedLogs:
    """`attested_log(run) -> bytes | None` (an `AttestedLogs`) over a directory of downloaded settle artifacts:
    `<artifacts>/<run id>/settle-log.json`, returned only when `verify(path, run_id=, evaluator=, anomalies=)`
    passes (default `gh_attestation_verify`: GitHub's artifact attestation of that file, signed by this
    repository's settle workflow from a tag, at `evaluator`, on a GitHub-hosted runner, by attempt 1 of that
    very run); what it appends to `anomalies` is kept on the reader's `anomalies`. With no evaluator nothing
    verifies: a log whose commit cannot be pinned is never read."""
    return AttestedLogs(artifacts, verify or gh_attestation_verify, evaluator)


EVALS_REPO = "qontinui/qontinui-factory-evals"
SETTLE_WORKFLOW = f"{EVALS_REPO}/.github/workflows/settle.yml"
RUN_INVOCATION = re.compile(r"^https://github\.com/(?P<repo>[^/]+/[^/]+)/actions/runs/(?P<run>[0-9]+)"
                            r"/attempts/(?P<attempt>[0-9]+)$")


_UNSET = object()


def _attestation_problem(item: Any, *, run_id: Any, evaluator: str, log_attempt: Any, tag: str | None) -> str | None:
    """Why one verified attestation is not of attempt 1 of settle run `run_id` (and of the log's own attempt),
    by the settle workflow from a tag (`tag`, when known) at `evaluator` on a GitHub-hosted runner."""
    cert = (((item or {}).get("verificationResult") or {}).get("signature") or {}).get("certificate") \
        if isinstance(item, dict) else None
    if not isinstance(cert, dict):
        return "a verified attestation carries no certificate summary"
    m = RUN_INVOCATION.match(str(cert.get("runInvocationURI") or ""))
    if m is None or m["repo"] != EVALS_REPO:
        return f"its run invocation {cert.get('runInvocationURI')!r} is not a run of {EVALS_REPO}"
    if m["run"] != str(run_id):
        return f"it was made by run {m['run']}, not settle run {run_id}"
    if m["attempt"] != "1":
        return f"it was made by attempt {m['attempt']} of run {run_id}, not attempt 1"
    if log_attempt is not _UNSET and str(log_attempt) != m["attempt"]:
        return f"it was made by attempt {m['attempt']}, and the log says attempt {log_attempt!r}"
    signer = str(cert.get("buildSignerURI") or "")
    if not signer.startswith(f"https://github.com/{SETTLE_WORKFLOW}@refs/tags/"):
        return f"its signer {signer!r} is not the settle workflow at a tag"
    ref = str(cert.get("sourceRepositoryRef") or "")
    if not ref.startswith("refs/tags/"):
        return f"its source ref {cert.get('sourceRepositoryRef')!r} is not a tag"
    if tag is not None and (ref != f"refs/tags/{tag}" or signer != f"https://github.com/{SETTLE_WORKFLOW}@{ref}"):
        return f"its source ref {ref!r} is not the tag GitHub dispatched the run from (refs/tags/{tag})"
    if cert.get("sourceRepositoryDigest") != evaluator:
        return f"its source digest {cert.get('sourceRepositoryDigest')!r} is not the evaluator {evaluator}"
    if cert.get("runnerEnvironment") != "github-hosted":
        return f"it ran on a {cert.get('runnerEnvironment')!r} runner"
    return None


def attestation_matches(results: Any, *, run_id: Any, evaluator: str, log_attempt: Any = _UNSET,
                        tag: str | None = None, anomalies: list | None = None) -> str | None:
    """Why `gh attestation verify --format json` output shows no attestation of attempt 1 of settle run
    `run_id` (and, when `log_attempt` is given, of the attempt the log itself names), made by the settle
    workflow from a tag (`tag`, GitHub's name of it, when known) at `evaluator` on a GitHub-hosted runner;
    None when at least one verified attestation it lists matches every pin. The other attestations of the
    same digest it lists are not rejections: each is appended to `anomalies` (when given) with why."""
    if not isinstance(results, list) or not results:
        return "the verify output lists no verified attestation"
    problems = [_attestation_problem(item, run_id=run_id, evaluator=evaluator, log_attempt=log_attempt, tag=tag)
                for item in results]
    if all(pr is not None for pr in problems):
        return problems[0]
    if anomalies is not None:
        anomalies.extend(f"another attestation of the same digest: {pr}" for pr in problems if pr is not None)
    return None


def _log_attempt(path: Path) -> str:
    """The attempt the settle log itself records (`github.github_run_attempt`), or "unreadable"."""
    try:
        doc = json.loads(Path(path).read_bytes())
        return str(((doc.get("github") or {}) if isinstance(doc, dict) else {}).get("github_run_attempt"))
    except (OSError, ValueError, AttributeError):
        return "unreadable"


def gh_attestation_verify(path: Path, *, run_id: Any, evaluator: str, tag: str | None = None,
                          runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                          anomalies: list | None = None) -> bool:
    """`gh attestation verify <path> --repo qontinui/qontinui-factory-evals --signer-workflow
    qontinui/qontinui-factory-evals/.github/workflows/settle.yml --source-digest <evaluator>
    --deny-self-hosted-runners --format json`, exit 0, AND its JSON shows every verified attestation was
    made by attempt 1 of settle run `run_id` (its run invocation URI), by the settle workflow at a tag
    (signer and source ref under refs/tags/), at the evaluator, on a GitHub-hosted runner
    (`attestation_matches`), and of the attempt the log itself records. gh's --signer-workflow cannot carry
    the ref constraint (it is exclusive with --cert-identity-regex), but gh also offers --source-ref and
    --signer-digest: when GitHub names the tag the run was dispatched from (`tag`, its `head_branch`),
    `--source-ref refs/tags/<tag>` is passed as well, and the ref is checked on the certificate summary gh
    prints in every case. One matching attestation suffices; the others of the same digest are appended to
    `anomalies` (when given, and only when the log verifies), for the reader that asked (`AttestedLogs`) to
    publish with its read. Anything else: the log is not that run's log, never a read."""
    argv = ["gh", "attestation", "verify", str(path), "--repo", EVALS_REPO,
            "--signer-workflow", SETTLE_WORKFLOW, "--source-digest", evaluator,
            "--deny-self-hosted-runners", "--format", "json"]
    if tag:
        argv[-2:-2] = ["--source-ref", f"refs/tags/{tag}"]
    try:
        proc = runner(argv, capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if proc.returncode != 0:
        return False
    try:
        results = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return False
    others: list[str] = []
    ok = attestation_matches(results, run_id=run_id, evaluator=evaluator, log_attempt=_log_attempt(path), tag=tag,
                             anomalies=others) is None
    if ok and anomalies is not None:
        anomalies.extend(f"settle run {run_id}: {a}" for a in others)
    return ok


def default_settle_check(artifacts: Path | None = None, p: dict | None = None, github_runs=None):
    """`check(registration, round, evaluator) -> settle decision`: GitHub's runs list (seal.settle
    `github_settle_runs`, UNKNOWN when it cannot be read; `github_runs()` when given) and the first counting
    run's attested log (`attested_log_reader` at the registration's evaluator)."""
    def check(registration: str, round_number: int, evaluator: str | None) -> dict:
        from seal import settle as st
        try:
            runs = github_runs() if github_runs is not None else \
                st.github_settle_runs(token=os.environ.get("GITHUB_TOKEN") or None)
        except Exception:  # an unread record is UNKNOWN, decided below
            runs = None
        logs = attested_log_reader(artifacts, evaluator=evaluator)
        decision = R.settle_decision(registration, round_number, evaluator, github_runs=runs, attested_log=logs, p=p)
        return {**decision, "attestation_anomalies": list(logs.anomalies)} if logs.anomalies else decision
    return check


def settle_provisional(registration: str, *, reader, ledger: Path, now: float | None = None,
                       params: dict | None = None, store: BodyStore | None = None,
                       github_runs: list[dict] | None, attested_log, artifacts: Path | None = None,
                       poster=None) -> dict:
    """`--settle-provisional` (SEAL.md section 4): after the settle window of a NIST-seeded run closes,
    read GitHub's first counting settle run (its list and that run's attested log; `R.settle_decision`).

    - It logged a mirror serving the round so that it verifies (`any_verifies`): the NIST execution is
      marked `counted: false` with the read that says why (`settle_read`), and exactly one drand
      re-execution of the registration is permitted (`run` re-derives the same read before it runs).
    - Otherwise: the NIST closing is built with every settle run GitHub created in the window, GitHub's
      values verbatim (each run that could count carries its log and attestation from
      `<artifacts>/<run id>/settle-log.json` and `attestation.json`; no other run needs them) and posted,
      read back by id; the entry records it. With no settling read (`no_settling_read`, or `void`: an
      unreadable run at the evaluator could have decided) the run is VOID, and the closing posted carries
      `settle-validity.json` (void, with that reason) as its validity.

    An UNKNOWN read refuses (`settle_unknown`), and so does a window still open.
    """
    p = params or load_seal_params()
    now = time.time() if now is None else now
    store = store or BodyStore(None)
    answer = FallbackReader(reader, store).read(registration)
    if answer["row"] is None:
        raise Refused("registration_body_unknown", f"run registration {registration}: no body; {store.notes}")
    reg = R.parse(answer["row"]["body"])
    if reg["kind"] != "run":
        raise Refused("not_a_run_registration", f"{registration} is a {reg['kind']} registration")
    window = schedule.settle_window(reg["round"], p)
    if now < window[1]:
        raise Refused("settle_window_open", f"the settle window of round {reg['round']} closes at {utc(window[1])}")
    doc = load_ledger(ledger, 0)
    entries = [r for r in doc["runs"] if r.get("registration") == registration and r.get("beacon") == "nist"]
    if len(entries) != 1:
        raise Refused("ledger_invalid", f"{ledger} holds {len(entries)} NIST execution(s) of {registration}, not one")
    entry = entries[0]
    if entry.get("settle_read") is not None or entry.get("closing_registration"):
        raise Refused("already_settled", f"the NIST execution of {registration} was already settled")
    if attested_log is None:
        attested_log = attested_log_reader(artifacts, evaluator=reg["evaluator"])
    decision = R.settle_decision(registration, reg["round"], reg["evaluator"], github_runs=github_runs,
                                 attested_log=attested_log, p=p)
    notes = list(getattr(attested_log, "anomalies", None) or [])
    if notes:  # other attestations of the verified log's digest: recorded with the read, never a rejection
        decision = {**decision, "attestation_anomalies": notes}
    if decision["state"] == "unknown":
        raise Refused("settle_unknown", f"the settling read of {registration} is UNKNOWN: {decision['why']}",
                      {"settle_read": decision})
    if decision["state"] == "read" and decision["any_verifies"]:
        amend_ledger_entry(ledger, registration, entry["execution"], {
            "counted": False, "settle_read": decision,
            "not_counted_reason": (f"settle run {decision['run_id']} logged a mirror serving round {reg['round']} "
                                   "so that it verifies: the NIST outputs decide nothing, and the run is run again "
                                   "on the drand seed (SEAL.md section 4)")},
            {"event": "settled", "time": utc(now), "settle_read": decision})
        return {"registration": registration, "settle_read": decision, "counted": False, "closing_registration": None}
    out = Path(ledger).parent / entry["out"] if entry.get("out") else None
    if out is None or not (out / "closing-body.md").is_file():
        raise Refused("settle_outputs_missing", f"the NIST execution's outputs ({out}) are not on this host")
    old = R.parse((out / "closing-body.md").read_text(encoding="utf-8"))
    in_window = [r for r in (github_runs or []) if r.get("started_at") is not None
                 and schedule.within(R.parse_time(str(r["started_at"])), window)]
    could_count = {str(r["run_id"]) for r in
                   R.counting_settle_runs(github_runs or [], registration, reg["round"], reg["evaluator"], window)[0]}
    settle_runs = []
    for r in sorted(in_window, key=lambda r: (R.parse_time(str(r["started_at"])), str(r["run_id"]))):
        carried: dict[str, Any] = {"settle-log.json": None, "attestation.json": None}
        if str(r["run_id"]) in could_count:  # only a run that could count carries its artifacts
            for name in carried:
                path = Path(artifacts) / str(r["run_id"]) / name if artifacts else None
                if path is None or not path.is_file():
                    raise Refused("settle_artifacts_missing",
                                  f"no {name} for settle run {r['run_id']} under {artifacts}")
                carried[name] = {"sha256": sha256_bytes(path.read_bytes()),
                                 "path": f"ledgers/horizon/settle/{registration}/{r['run_id']}/{name}"}
        # GitHub's values verbatim: None stays None (SEAL.md section 4).
        settle_runs.append({"run_id": r["run_id"], "started_at": r["started_at"], "mode": r.get("mode"),
                            "registration": r.get("registration"), "round": r.get("round"),
                            "head_sha": r.get("head_sha"), "conclusion": r.get("conclusion"),
                            "log": carried["settle-log.json"], "attestation": carried["attestation.json"]})
    outputs = dict(old["outputs"])
    validity_ref = old.get("validity")
    state_after = entry["state"] if entry["state"] != "open" else "closed"
    updates: dict[str, Any] = {}
    if decision["state"] in ("no_settling_read", "void"):
        # SEAL.md section 7: a NIST-seeded run with no settling read is VOID. The closing says so itself:
        # `settle-validity.json` (an output it hashes) carries the run's own reasons plus this one.
        before = {}
        vpath = out / "validity.json"
        if vpath.is_file():
            try:
                before = json.loads(vpath.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                before = {}
        reason = (f"the NIST-seeded run has no settling read ({decision['state']}: {decision['why']}), so it is "
                  "void (SEAL.md sections 4 and 7)")
        settled_validity = validity_of(list(before.get("void") or []) + [reason], list(before.get("unchecked") or []))
        if notes:
            settled_validity["anomalies"] = notes
        outputs["settle-validity.json"] = write_json(out / "settle-validity.json", settled_validity)
        validity_ref = {"verdict": "void", "sha256": outputs["settle-validity.json"], "path": "settle-validity.json"}
        state_after = "void"
        updates = {"void_reasons": list(entry.get("void_reasons") or []) + [reason], "validity": settled_validity}
    title, body = R.build_closing(registration=registration, outputs=outputs, beacon=old["beacon"],
                                  settle_runs=settle_runs, drand_reads=old["drand_reads"],
                                  validity=validity_ref, execution=old.get("execution"))
    (out / "closing-body.md").write_bytes(body.encode("utf-8"))
    if poster is None:
        raise Refused("closing_unposted", "settling a NIST run posts its closing: a coord findings client is needed")
    posted = poster.post(title, body, [f"{R.TOPIC}:closing:{registration}"])
    back = poster.read(posted)
    if back["row"] is None or back["row"]["body"] != body:
        raise R.CoordError(f"closing {posted} did not read back with its body")
    mirror_line = R.status_mirror_line("closing", posted, R.body_sha256(body))
    amend_ledger_entry(ledger, registration, entry["execution"], {
        "settle_read": decision, "closing_registration": posted, "state": state_after, **updates},
        {"event": "settled", "time": utc(now), "settle_read": decision, "closing_registration": posted})
    return {"registration": registration, "settle_read": decision, "counted": True, "closing_registration": posted,
            "state": state_after, "status_mirror_line": mirror_line,
            "mirror_files": R.mirror_files("closing", posted, title, body)}


# --- the run ---------------------------------------------------------------------------------


def run(*, registration: str, reader, tasks_rows: list[dict], clones: dict[str, Path], materializer, agent,
        executor, model_id: str, effort: str, account_weekly_hours: float, out: Path, ledger: Path,
        replicate_hours: float | None = None, estimate_from: Path | None = None, now: float | None = None,
        http_get=None, nist_http_get=None, chain_verify=None, store: BodyStore | None = None,
        mirror: Callable[[str], str | None] | None = None, poster=None, post_closing: bool = False,
        calibrate: bool = False, calibrate_options: dict | None = None, programme: int = 1,
        thresholds: dict | None = None, params: dict | None = None,
        executed: tuple[str | None, bool] | None = None,
        file_hashes: Callable[[str], dict[str, str] | None] = evaluator_file_hashes,
        timeout: int = sc.DEFAULT_TIMEOUT, work: Path | None = None,
        clock: Callable[[], float] = time.monotonic, closings_lookup=None, audit: dict | None = None,
        executions=None, settle_check=None, origin=None, close_attempts: int = 3) -> dict:
    """Refuse, or arm and then close (module doc, "The run's order").

    Raises `Refused` before arming (the ledger or coord already holds an execution or closing of
    this run, a coord list read is UNKNOWN, the cost cap, bad inputs), at arming (not carried
    out, or a registration body UNKNOWN), or while opening the execution (its "execution opened"
    finding not posted and read back, or an earlier one listed). Once the entry is open, nothing
    raises a refusal: a failure is recorded as the run's `error`, the run closes void, and the
    summary says so.
    """
    p = params or load_seal_params()
    th = thresholds or load_thresholds()
    now = time.time() if now is None else now
    out = Path(out)
    rp = th["replay"]
    executions = executions if executions is not None else CoordExecutions(reader)

    # --- before arming: nothing of this run is recorded yet --------------------------------------
    if post_closing and poster is None:
        raise Refused("closing_unposted", "--post-closing needs a coord findings client")
    if ledger_holds(ledger, registration):
        raise Refused("already_executed", f"the ledger {ledger} already holds run {registration}: a run "
                                          "executes once, and its entry is never replaced")
    try:
        prior = executions.list(registration)
    except Exception as exc:  # UNKNOWN is not "none": refuse rather than run twice
        raise Refused("execution_lookup_unknown", f"whether coord lists an execution of {registration} is "
                                                  f"UNKNOWN: {exc}") from exc
    if any(x.get("beacon_source") != "nist" for x in prior):
        raise Refused("already_executed", f"coord lists an execution of {registration}: "
                                          f"{[x.get('finding_id') for x in prior]}")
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
    pre_store = BodyStore(store.source) if store is not None else BodyStore(None)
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

    # --- the mirror on dev-notes origin/main, before anything outcome-revealing (SEAL.md section 2, 3c) ----
    mreg = mirrored_before_round(registration, origin, p)
    try:
        prior_lines = origin.executions(registration)
    except Exception as exc:
        raise Refused("execution_lookup_unknown", f"the execution lines of {registration} on dev-notes origin/main "
                                                  f"could not be read: {exc}") from exc
    if any(x["source"] != "nist" for x in prior_lines):
        raise Refused("already_executed", f"dev-notes origin/main holds an execution line of {registration} on the "
                                          "drand beacon")
    purpose_not_spent(registration, mreg, reader=reader, store=store, origin=origin, thresholds=th, now=now, p=p)

    # --- arming: a refusal here means the run was not carried out, or that is UNKNOWN ---------------
    armed = arm_run(registration, reader, now=now, p=p, http_get=http_get or drand.default_http_get,
                    nist_http_get=nist_http_get, store=store, chain_verify=chain_verify)
    beacon_source = armed.beacon["source"]
    if armed.round != mreg["round"]:
        raise Refused("registration_body_unknown", f"the body arming read names round {armed.round}, the body "
                                                   f"mirrored on origin/main round {mreg['round']}")
    if any(x["source"] == beacon_source for x in prior_lines):
        raise Refused("already_executed", f"dev-notes origin/main holds an execution line of {registration} on the "
                                          f"{beacon_source} beacon")
    if prior or prior_lines or (Path(ledger).is_file() and any(r.get("registration") == registration
                                                for r in load_ledger(ledger, programme)["runs"])):
        # Only a drand re-execution of a NIST execution whose settling read showed a verifying mirror.
        if beacon_source != "drand":
            raise Refused("already_executed", f"{registration} was already executed on the {beacon_source} beacon")
        check = settle_check if settle_check is not None else default_settle_check(p=p)
        decision = check(registration, armed.round, armed.reg["evaluator"])
        if decision.get("state") != "read" or decision.get("any_verifies") is not True:
            raise Refused("already_executed",
                          f"{registration} was executed on the NIST fallback, and its settling read does not show "
                          f"a verifying mirror ({decision.get('state')}: {decision.get('why')}): the NIST execution "
                          "counts, so no drand re-execution is permitted (SEAL.md section 4)", {"settle_read": decision})
    executed_v: tuple[str | None, bool] = executed if executed is not None else executed_commit()
    execution = uuid.uuid4().hex
    record = {"schema": EXECUTION_SCHEMA, "registration": registration, "evaluator": armed.reg["evaluator"],
              "executed_commit": executed_v[0], "execution": execution, "beacon_source": beacon_source,
              "round": armed.round, "opened_at": utc(time.time())}
    try:
        opened = executions.post(record)
    except Exception as exc:
        raise Refused("execution_unposted", f"the execution-opened finding of {registration} was not posted and "
                                            f"read back: {exc}") from exc
    try:
        listed = executions.list(registration)
    except Exception as exc:
        raise Refused("execution_lookup_unknown", f"the executions of {registration} could not be listed after "
                                                  f"posting {opened['finding_id']}: {exc}") from exc
    first = _earliest([x for x in listed if x.get("beacon_source") == beacon_source])
    if first is None or first.get("execution") != execution:
        raise Refused("already_executed", f"coord lists an earlier execution of {registration} on the "
                                          f"{beacon_source} beacon ({(first or {}).get('finding_id')}) than "
                                          f"this one ({opened['finding_id']})")
    # The execution-opened line, mirrored on dev-notes origin/main before the first agent job: what
    # replay/verdict.py counts (more than one per source voids the run; the closing names the first).
    try:
        if any(x["source"] == beacon_source for x in origin.executions(registration)):
            raise Refused("already_executed", f"dev-notes origin/main holds an execution line of {registration} on "
                                              f"the {beacon_source} beacon")
    except Refused:
        raise
    except Exception as exc:
        raise Refused("execution_lookup_unknown", f"the execution lines of {registration} could not be read: "
                                                  f"{exc}") from exc
    exec_line = R.execution_mirror_line(registration, execution, beacon_source)

    def entry_of(line_commit: str | None) -> dict:
        return {"registration": registration, "purpose": armed.reg["purpose"], "carried_out": True, "counted": True,
                "state": "open", "void_reasons": [], "outputs_trusted": False, "scores": None, "calibration": None,
                "closing_registration": None, "provisional": armed.provisional, "beacon": beacon_source,
                "round": armed.round, "execution": execution, "execution_finding": opened["finding_id"],
                "out": _relative(out, Path(ledger).parent), "started": utc(time.time()), "finished": None,
                "error": None, "validity": None, "execution_line_commit": line_commit}

    def pushed_failure(reason: str, detail: str, line_commit: str | None) -> Refused:
        """The execution line's push returned 0, then something failed: the run was carried out. Its ledger
        entry is opened and closed void with the failure (DEFINITIONS.md section 9, condition 4; exit 5)."""
        failed = Refused(reason, detail, carried_out=True)
        why = (f"the run stopped after its execution line was pushed ({reason}: {detail[:300]}); a run carried out "
               "is closed, void (DEFINITIONS.md section 9, condition 4)")
        try:
            open_ledger_entry(ledger, entry_of(line_commit), programme)
            close_ledger_entry(ledger, registration, execution, {
                "state": "void", "void_reasons": [why], "validity": validity_of([why], []), "outputs_trusted": False,
                "error": {"reason": reason, "detail": detail[:2000]}, "finished": utc(time.time())},
                programme, utc(time.time()))
        except Exception as exc:
            failed.detail += f"; its ledger entry could not be recorded void: {type(exc).__name__}: {exc}"
        return failed

    try:
        exec_commit = origin.append_execution(exec_line)
    except ExecutionAlreadyMirrored as exc:  # nothing was written
        raise Refused("already_executed", f"dev-notes origin/main holds an execution line of {registration} on the "
                                          f"{beacon_source} beacon: {exc}") from exc
    except ExecutionPushed as exc:  # the push returned 0: the line may be on main, so the run counts
        raise pushed_failure("execution_unshown", f"the execution line {exec_line!r}: {exc}", exc.commit) from exc
    except Exception as exc:  # not pushed: no agent job runs
        raise Refused("execution_unmirrored", f"the execution line {exec_line!r} was not shown on dev-notes "
                                              f"origin/main: {exc}") from exc
    try:
        mine = [x for x in origin.executions(registration) if x["source"] == beacon_source]
    except Exception as exc:
        raise pushed_failure("execution_lookup_unknown", f"the execution lines of {registration} could not be "
                                                         f"read back: {exc}", exec_commit) from exc
    if not mine or mine[0]["execution"] != execution:
        raise pushed_failure("already_executed", f"dev-notes origin/main holds an earlier execution line of "
                                                 f"{registration} on the {beacon_source} beacon than {execution}",
                             exec_commit)
    late_cost = cost is None  # the body was not readable before arming: checked below, as the run's error
    if late_cost:
        cost = Cost(model_id=model_id, effort=effort, account_weekly_hours=float(account_weekly_hours),
                    share=rp["max_account_weekly_share"], estimate_hours=estimate, estimate_source=source,
                    planned=planned_agent_jobs(armed.reg, ids, rp))
    try:
        _open_entry(ledger, programme, entry_of(exec_commit))
    except Refused as exc:  # the execution line is mirrored: this run counts even though it never ran
        exc.carried_out = True
        raise

    # --- carried out: from here the finally completes the entry (or records why it could not) ----
    error: BaseException | None = None
    arms: list[Arm] = []
    builds: dict[str, ArmBuild] = {}
    plan = ran = seed = None
    void: list[str] = corrected_void(armed)
    unchecked: list[str] = []
    checks_ran = False
    notes = list(armed.notes)
    executor_desc: dict = {}
    own_work = work is None
    work_dir = None
    outputs: dict[str, str] = {}
    outputs_closed: dict[str, str] = {}
    doc = None
    validity = validity_of(void, ["the section 7 checks did not run: the run stopped before them"])
    calibration_rel = None
    closing_id, closing_created, mirror_line, closing_error = None, None, None, None
    title = body = None
    err = None
    state = "void"
    try:
        try:
            if late_cost:
                cost.check_start()
            executor_desc = executor.describe()
            arms, arm_void = resolve_arms(armed)
            # SEAL.md section 5: one commit per arm the registration names, duplicates kept.
            seed_arms = [armed.closure[a["freeze_registration"]]["reg"]["commit"] for a in armed.reg["arms"]]
            seed = derive_seed(armed.beacon_bytes, seed_arms, armed.registration)
            eligible = [Task.from_dict(r) for r in eligible_rows]
            found, more, unchecked = void_reasons(armed, p=p, thresholds=th, executed=executed_v,
                                                  image_digest=executor_desc.get("image_digest"),
                                                  eligible_ids=[t.task_id for t in eligible], mirror=mirror,
                                                  audit=audit, file_hashes=file_hashes)
            checks_ran = True
            void = corrected_void(armed) + arm_void + found
            notes += more
            work_dir = Path(tempfile.mkdtemp(prefix="replay-run-")) if own_work else Path(work)
            work_dir.mkdir(parents=True, exist_ok=True)
            plan = plan_of_work(seed, eligible, arms, th, clones, executor=executor, work=work_dir, timeout=timeout,
                                log_dir=out / "seeded-defect-candidates")
            for arm in arms:
                if arm.commit not in builds:
                    builds[arm.commit] = materializer.build(arm.commit, work_dir / f"arm-{arm.commit[:12]}", work_dir)
            ran = execute(plan, arms, builds, agent=agent, executor=executor, clones=clones, work=work_dir,
                          cost=cost, model_id=model_id, effort=effort, timeout=timeout, clock=clock)
        except BaseException as exc:  # a run carried out is closed even when it fails (module doc)
            error = exc
        finally:
            if own_work and work_dir is not None:
                force_rmtree(work_dir)

        if error is not None:
            err = _error_record(error)
            void = void + [f"the run did not complete ({err['reason']}: {err['detail'][:300]}); a run carried out "
                           "is closed, void (DEFINITIONS.md section 9, condition 4)"]
        if not checks_ran:
            unchecked = unchecked + ["the section 7 checks did not run: the run stopped before them"]
        validity = validity_of(void, unchecked)

        out.mkdir(parents=True, exist_ok=True)
        if ran is not None and plan is not None:
            harness = harness_commits(eligible_rows)
            doc = scores_document(armed, plan, arms, builds, ran, model_id=model_id, effort=effort, harness=harness,
                                  void=void, cost=cost, evaluator=executed_v, executor_desc=executor_desc,
                                  validity=validity)
            outputs["scores.json"] = write_json(out / "scores.json", doc)
        if plan is not None:
            outputs["plan.json"] = write_json(out / "plan.json", plan.to_dict())
            for name, digest in plan.candidate_logs.items():
                outputs[f"seeded-defect-candidates/{name}"] = digest
        outputs["validity.json"] = write_json(out / "validity.json", validity)
        run_log = {"schema": RUN_LOG_SCHEMA, "arming": armed.record(), "void_reasons": void, "validity": validity,
                   "notes": notes, "error": err, "execution": execution, "execution_finding": opened,
                   "agent": agent.describe(), "executor": executor_desc,
                   "arms": {a.label: {"commit": a.commit, "freeze_registration": a.freeze_registration,
                                      "degraded_from": a.base, **(builds[a.commit].record() if a.commit in builds
                                                                  else {"built": False})} for a in arms},
                   "jobs": (ran or {}).get("jobs", []), "agent_teardown": (ran or {}).get("agent_teardown"),
                   "cost": cost.record(), "shortfall": (ran or {}).get("shortfall", [])}
        outputs["run-log.json"] = write_json(out / "run-log.json", run_log)
        if calibrate and doc is not None and armed.reg["purpose"] == "calibration":
            from replay import calibrate as cal
            try:
                result = cal.calibrate(doc, outputs["scores.json"], th, **(calibrate_options or {}))
                cal_json = write_json(out / "calibration.json", result)
                md = cal.render_md(result).encode("utf-8")
                (out / "calibration.md").write_bytes(md)
            except Exception as exc:  # recorded; the run still closes
                notes.append(f"calibration not computed: {type(exc).__name__}: {exc}")
            else:
                outputs["calibration.json"] = cal_json
                outputs["calibration.md"] = sha256_bytes(md)
                calibration_rel = _relative(out / "calibration.json", Path(ledger).parent)
        write_json(out / "manifest.json", {"schema": "replay-manifest/1", "registration": registration,
                                           "outputs": dict(sorted(outputs.items()))})
        outputs_closed = dict(sorted(outputs.items()))
        outputs_closed["manifest.json"] = sha256_bytes((out / "manifest.json").read_bytes())

        title, body = R.build_closing(registration=registration, outputs=outputs_closed, beacon=armed.beacon,
                                      drand_reads=[{"time": r["time"], "outcome": r["outcome"],
                                                    "mirror": r["mirror"]} for r in armed.drand_reads],
                                      validity={"verdict": validity["verdict"], "sha256": outputs["validity.json"],
                                                "path": "validity.json"}, execution=execution)
        (out / "closing-body.md").write_bytes(body.encode("utf-8"))
        if post_closing:
            if armed.provisional:
                notes.append("closing not posted: a NIST-seeded run is closed only after its settle window "
                             "closes (SEAL.md section 4; --settle-provisional)")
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
    except BaseException as exc:  # the tail failed: the entry still closes, void, with this error
        if error is None:
            error = exc
        tail = _error_record(exc)
        err = err or tail
        void = void + [f"the run's outputs or closing were not completed ({tail['reason']}: {tail['detail'][:300]})"]
        validity = validity_of(void, unchecked)
        notes.append(f"the tail failed: {tail['reason']}: {tail['detail'][:300]}")
    finally:
        state = "void" if void else ("closed" if closing_id else "open")
        close_by = armed.round_time + rp["run_close_weeks"] * WEEK
        evaluator_ok = executed_v[0] == armed.reg["evaluator"] and not executed_v[1]
        trusted = (bool(closing_id) and closing_created is not None and closing_created <= close_by
                   and evaluator_ok and not armed.provisional and error is None and doc is not None)
        ledger_error = None
        for attempt in range(max(1, close_attempts)):
            try:
                close_ledger_entry(ledger, registration, execution, {
                    "state": state, "void_reasons": void, "validity": validity, "outputs_trusted": trusted,
                    "scores": _relative(out / "scores.json", Path(ledger).parent) if doc is not None else None,
                    "calibration": calibration_rel, "closing_registration": closing_id,
                    "complete": bool(doc and doc["complete"]), "error": err, "closing_error": closing_error,
                    "finished": utc(time.time())}, programme, utc(time.time()))
            except Exception as exc:  # retried; a run carried out never ends as a refusal
                ledger_error = f"{type(exc).__name__}: {exc}"
                time.sleep(min(2.0, 0.1 * (attempt + 1)))
            else:
                ledger_error = None
                break
        if ledger_error is not None:
            notes.append(f"the ledger entry was not closed after {close_attempts} attempts: {ledger_error}")
            err = err or {"reason": "ledger_unclosed", "detail": ledger_error[:2000]}
    files = R.mirror_files("closing", closing_id, title, body) if closing_id else None
    try:  # a convenience copy of what the ledger entry and closing-body.md already hold
        out.mkdir(parents=True, exist_ok=True)
        (out / "closing.json").write_bytes(canonical({
            "title": title, "body_sha256": R.body_sha256(body) if body else None, "posted": closing_id,
            "status_mirror_line": mirror_line, "notes": notes, "error": err}).encode("utf-8"))
    except OSError as exc:
        notes.append(f"closing.json not written: {exc}")
    if error is not None and not isinstance(error, Exception):
        raise error  # KeyboardInterrupt and the like: closed above, then passed on
    return {"registration": registration, "seed": seed, "state": state, "void_reasons": void,
            "validity": validity, "notes": notes,
            "provisional": armed.provisional, "outputs": outputs_closed, "closing_registration": closing_id,
            "status_mirror_line": mirror_line, "mirror_files": files,
            "shortfall": len((ran or {}).get("shortfall", [])),
            "cost": cost.record(), "plan": plan, "error": err, "closing_error": closing_error,
            "execution": execution, "execution_finding": opened["finding_id"]}


def _error_record(error: BaseException) -> dict:
    reason = error.reason if isinstance(error, Refused) else type(error).__name__
    detail = error.detail if isinstance(error, Refused) else str(error)
    return {"reason": reason, "detail": detail[:2000]}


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


def _exit_for(exc: Refused) -> int:
    if getattr(exc, "carried_out", False):
        return EXIT_RUN_FAILED  # the execution line is mirrored: the run was carried out
    if exc.reason in ("round_not_published", "beacon_unverified", "registration_did_not_stand",
                      "not_mirrored_before_round", "purpose_spent"):
        return EXIT_NOT_CARRIED_OUT
    return EXIT_COST if exc.reason == "cost_cap" else EXIT_USAGE


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m replay.run", description=__doc__.split("\n\n")[0])
    ap.add_argument("--registration", help="the run registration's finding id")
    ap.add_argument("--settle-provisional", metavar="REGISTRATION",
                    help="settle a NIST-seeded run after its settle window closed (SEAL.md section 4)")
    ap.add_argument("--settle-artifacts", type=Path,
                    help="downloaded settle artifacts: <dir>/<run id>/settle-log.json and attestation.json")
    ap.add_argument("--tasks", type=Path, help="the eligible tasks, JSON lines of Task.to_dict()")
    ap.add_argument("--clone", action="append", default=[], help="owner/repo=<the scorer's clone>")
    ap.add_argument("--ccfg", type=Path, help="the fleet's qontinui-claude-config checkout")
    ap.add_argument("--model")
    ap.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--account-weekly-hours", type=float)
    ap.add_argument("--replicate-hours", type=float)
    ap.add_argument("--estimate-from", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--ledger", required=True, type=Path)
    ap.add_argument("--dev-notes", type=Path,
                    help="qontinui-dev-notes clone whose `origin` is the real remote: STATUS.md and the mirrored "
                         "registration bodies are read from origin's main (git ls-remote + fetch, never a local "
                         "ref), and the execution line is pushed there")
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
    origin = DevNotesOrigin(args.dev_notes) if args.dev_notes else None
    dev = None
    if origin is not None:
        try:
            _, dev = origin.head()
        except R.MirrorError as exc:
            print(f"replay.run: refused (mirror_unknown): {exc}", file=sys.stderr)
            return EXIT_USAGE
    mirror = dev.sha256 if dev is not None else None
    store = BodyStore(dev)
    try:
        reader = R.CoordFindings()
    except R.CoordError as exc:
        print(f"replay.run: refused (coord_base): {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.settle_provisional:
        try:
            from seal import settle as st
            try:
                runs = st.github_settle_runs(token=os.environ.get("GITHUB_TOKEN") or None)
            except Exception as exc:
                print(f"replay.run: GitHub's settle runs could not be read: {exc}", file=sys.stderr)
                runs = None
            res = settle_provisional(args.settle_provisional, reader=reader, ledger=args.ledger, store=store,
                                     github_runs=runs, attested_log=None,
                                     artifacts=args.settle_artifacts, poster=reader)
        except Refused as exc:
            print(f"replay.run: refused ({exc.reason}): {exc.detail}", file=sys.stderr)
            return EXIT_USAGE
        except R.CoordError as exc:
            print(f"replay.run: refused: a coord read is UNKNOWN: {exc}", file=sys.stderr)
            return EXIT_USAGE
        print(f"replay.run: settled {res['registration']}: {res['settle_read']['state']}; counted {res['counted']}; "
              f"closing {res['closing_registration']}")
        if res.get("status_mirror_line"):
            print(res["status_mirror_line"])
        return EXIT_RUN
    missing = [f"--{n.replace('_', '-')}" for n in ("registration", "tasks", "ccfg", "model", "effort",
                                                    "account_weekly_hours", "out") if getattr(args, n) is None]
    if missing:
        ap.error(f"a run needs {', '.join(missing)}")
    try:
        clones = {}
        for c in args.clone:
            repo, sep, path = c.partition("=")
            if not sep:
                ap.error(f"--clone {c!r} is not owner/repo=<path>")
            clones[repo] = Path(path)
        deps_root = args.deps_cache or ((args.work or Path(tempfile.gettempdir())) / "replay-deps")
        executor = sc.DockerExecutor(deps_root=deps_root)
        agent = DockerAgent(allow=(args.model_endpoint,), timeout=args.agent_timeout)
        summary = run(registration=args.registration, reader=reader, tasks_rows=_read_tasks(args.tasks),
                      clones=clones, materializer=ScriptMaterializer(args.ccfg), agent=agent, executor=executor,
                      model_id=args.model, effort=args.effort, account_weekly_hours=args.account_weekly_hours,
                      replicate_hours=args.replicate_hours, estimate_from=args.estimate_from, out=args.out,
                      ledger=args.ledger, store=store, mirror=mirror, poster=reader,
                      post_closing=args.post_closing, calibrate=args.calibrate, programme=args.programme,
                      timeout=args.timeout, work=args.work,
                      audit=load_audit(args.audit) if args.audit else None,
                      settle_check=default_settle_check(args.settle_artifacts), origin=origin)
    except sc.ImageNotPinned as exc:
        print(f"replay.run: refused: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except Refused as exc:
        print(f"replay.run: refused ({exc.reason}): {exc.detail}", file=sys.stderr)
        return _exit_for(exc)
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
        print(f"replay.run: also publish {R.registration_body_path(summary['closing_registration'])} "
              "(closing-body.md) in qontinui-dev-notes with the line")
    return EXIT_RUN_FAILED if summary.get("error") else EXIT_RUN


if __name__ == "__main__":
    sys.exit(main())
