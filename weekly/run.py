#!/usr/bin/env python3
"""The weekly horizon run: owner tenant, snapshot, pin check and table, then the publish plan.

Plan 2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve,
Phase 3b ("The runner"), run by Phase 4 each week. It lives in
qontinui/qontinui-factory-evals (E) beside the procedure it drives
(weekly/snapshot.py), and runs at E's HEAD, which it records as the pinned
commit P. It READS and COMPUTES; it publishes nothing, registers no gate and
writes to coord only to post a finding when it stops for an unproven owner or a
pin check no door answered. What to publish and register is printed, and
written to <scratch>/run.json, for the Phase 4 session to carry out.

RECIPE (a Phase 4 session)
==========================

Native Windows is refused (exit 2): `bash` there resolves to WSL's. On a
Windows box, run it inside WSL, with E, D and C cloned in WSL's own filesystem
and $QONTINUI_MACHINE_ID and $COORD_DEVICE_JWT set.

    cd E   # a clean qontinui-factory-evals checkout at the commit to run (origin's main, fetched)
    python3 -I weekly/run.py --dev-notes D --ccfg C --scratch <empty or absent dir> \\
        [--date YYYY-MM-DD] [--phase 4] [--coord https://coord.qontinui.io] [--api https://api.qontinui.io] \\
        [--week <n>] [--owed-timeout <seconds>] [--touch-timeout <seconds>] \\
        [--work-unit-id <this plan's coord work unit>] [--finding-tenant <uuid>] [--until owner|pins | --resume]

D is a qontinui-dev-notes checkout and C a qontinui-claude-config checkout
(its scripts/lib/coord-tenant-credential.sh and scripts/lib/pinned-read.sh
are used where they are, never vendored). The run:

 1. refuses unless E has no tracked change and no untracked file (`git status
    --porcelain`), and records HEAD as P. take checks the same thing again.
 2. resolves the tenant owning qontinui/qontinui-dev-notes: one bash sources
    C's coord-tenant-credential.sh with CTC_TMP a private 0700 directory, calls
    `ctc_owner_tenant qontinui/qontinui-dev-notes` directly (never in `$(...)`)
    and prints CTC_STATE, CTC_TENANT, CTC_NOTE and CTC_BEARER_SRC NUL-delimited.
    Only `proven` goes on. `refuted` or `unknown` stops with no snapshot and
    posts the reason as a coord finding (topic `factory-horizon`, repo
    qontinui/qontinui-dev-notes, so coord files it in the owning tenant)
    through `POST <coord>/mcp` `coord_post_finding`, under a bearer staged for
    the tenant `ctc_expected_tenant` resolves (--finding-tenant, else
    $QONTINUI_TENANT_ID, else the device's sole binding). When no bearer can be
    staged or the post is not confirmed by a finding id, it prints the
    finding's title and body and exits 4: the caller posts it. On `proven`
    the bearer at $CTC_TMP/bearer.hdr is the run's credential: its token is
    read in this process and handed to take only as $COORD_DEVICE_JWT, in that
    child's environment; CTC_TENANT is exported to every child as
    QONTINUI_TENANT_ID. The token is never printed, never on argv and never
    written outside CTC_TMP, which is deleted at exit; every child log is
    scrubbed of it before it is kept; CTC_TMP is removed on SIGINT and
    SIGTERM too. Every child's COORD_HTTP_URL is the coord the owner was
    resolved against, and its PLAN_LIBRARY_API_URL is --api (https://host[:port]
    only, default https://api.qontinui.io, recorded in run.json), whatever the
    environment held: the bearer goes to no host this run did not name.
 3. fetches D (`git fetch origin main`, never pull or rebase), resolves R =
    refs/remotes/origin/main ONCE through pinned-read.sh, and reads
    ledgers/horizon/STATUS.md at R into the scratch directory. Every git it
    runs on D or E runs under the environment snapshot.py's `git_read_env`
    defines (the recipe's gitr): no variable pointing git at another
    repository, no GIT_CONFIG_* but the credential.* pairs, replace refs off,
    no graft file.
 4. runs the procedure's two offline suites (tests/snapshot_fixes.py, then
    tests/snapshot_ledger.py on the snapshot the first keeps) exactly as
    weekly/snapshot.py's docstring recipe does, with no credential in their
    environment; a nonzero exit stops the run before take. Then `take
    --phase 4 --prev-root D --prev-ref R --procedure-commit P --evals-root E`,
    `status` (STATUS.new.md, chain read at R), the pin check (`python -m
    pins.ratified --live --ctc-state proven --owner-tenant T --ctc-note ...
    --bearer-file $CTC_TMP/bearer.hdr --coord <coord> [--coord-revive
    C/.claude/skills/coord-revive/coord-revive.sh]`, writing pins.json; its
    `door` block is read, and `answered: false` is reported as NO DOOR
    ANSWERED with its reason, never as an ordinary pin UNKNOWN), and
    `python -m horizon.compute <scratch>/ledger/snapshots <date> --script-commit
    P --pins pins.json` over a ledger-shaped directory holding every snapshot
    published at R plus the new one.
 4b. once the table is computed, the labels (plan Phase 7), as children like
    the rest: `python -m labels.owed <snapshot> --out <scratch>/owed/<date>.jsonl
    --as-of <run start> --coord <coord> --script-commit P` under the owner's
    bearer (the stranded-owed check: coord_pr_status and coord_gate_inspect
    reads only; its provenance in <date>.jsonl.meta.json), then
    `ledgers/horizon/recall/operator-caught.json` read at R through
    pinned-read.sh, then `python -m labels.recall <snapshot> --out
    <scratch>/tables/<date> --script-commit P --operator-caught <it> --owed
    <the owed file>` (offline: recall.json and recall.md). An operator-caught
    file MISSING_AT_REF (or unreadable) runs recall with
    --operator-caught-unavailable <why> instead. Neither step is fatal: a
    failure is recorded in run.json `labels` and named in the RUN line's
    `labels owed=... recall=...` suffix, and that step's files are left out of
    the publish plan (and an owed file that is not published is deleted from
    the scratch dir, so the month's page never counts it) while the snapshot
    and table stay publishable. labels.owed is killed after --owed-timeout
    seconds (default 20 minutes): `error: labels.owed timed out`. labels.owed
    refuses (exit 4) unless its device JWT names the owner tenant this run
    exports as QONTINUI_TENANT_ID. A --resume
    reuses a whole owed file (its .meta.json names its sha256) rather than
    reading coord again; a resume that reused pins.json resolves the owner
    first, posting nothing.
    Then the operator-touch series (plan Phase 8): `python -m labels.touch
    <snapshot> --out <scratch>/touch/<date>.json --inputs-out
    <scratch>/touch/<date>.operator-inputs.json --as-of <the manifest's
    taken.started, as the gates' since> --coord
    <coord> --script-commit P --operator-caught <it> --prev-touch <the newest
    ledgers/horizon/touch/<d>.json at R dated before this run>` under the
    owner's bearer (reads only; see the audit below), with
    --operator-caught-unavailable / --prev-touch-unavailable <why> when either
    is not at R. Not fatal either: an error is recorded in run.json `labels`
    `touch` and named in the RUN line's `touch=` word, and its two files are
    left out of the publish plan and deleted from the scratch dir. It is
    killed after --touch-timeout seconds (default 10 minutes). A --resume
    reuses a whole pair (the series names operator-inputs.json's sha256)
    rather than reading coord again; a table-only resume whose pair is already
    at origin/main keeps the scratch pair when it is the published one.
 5. runs `snapshot.py scan` at R (on --resume, at the fresh origin/main) over
    every file the plan would put and its commit message (exit 13 when the
    personal data scan refuses one), then prints, without running them, the
    plumbing-push.sh command that publishes
    STATUS.md (based on the blob read at R, with the `table:` line appended as
    `table: <date> script=<P> manifest=<sha256> pins="<state>" drift=<n>`, and
    after it, when the owed check ran, `owed: <date> sha256=<owed file sha256>
    manifest=<snapshot manifest sha256> script=<P> rows=<n> stranded=<k>
    clear=<c> unknown=<u>`, and after that, when the touch series ran, `touch:
    <date> sha256=<series sha256> inputs=<operator-inputs.json sha256>
    manifest=<snapshot manifest sha256> script=<P> label=<floor|series|
    unvalidated> human=<n|UNKNOWN> emitting=<a>/<b> seen=<k>/<7>
    unread=<u>`), the
    snapshot's files, tables/<date>/{table.md,table.json,pins.json} (and
    recall.json and recall.md when recall ran),
    ledgers/horizon/owed/<date>.jsonl with its .meta.json and
    ledgers/horizon/touch/<date>.json with <date>.operator-inputs.json, all
    `new`; the horizon.publish command for the month's page when no `table:`
    line at R is dated in this month, with ledgers/horizon/retrospective/
    result.json at R beside the scratch tables/ so that the page carries it;
    and the next week's gate pair (plan
    Phase 4 step 7). Then the Phase 4 session pushes (trusting only the
    PUSHED line), runs `weekly/snapshot.py verify --root D --date <date>
    --evals-root E` after a fresh fetch, publishes the page, registers the two
    gates and reads them back with `will_dispatch: true`.

DECISION (plan Phase 7): the owed file is bound to its week by the STATUS.md
`owed:` line, which names the snapshot manifest's sha256 beside the file's own.
It is deliberately NOT added to the snapshot manifest: the owed reads are made
after the take, from a later coord, and putting them in the manifest would bump
the snapshot schema and the recount rules of `status` and `verify`. A table-only
resume whose owed file is already at origin/main publishes neither it nor its
line again.

DECISION (plan Phase 8, the same reason): the touch series and its
operator-inputs.json are bound to their week by the STATUS.md `touch:` line
(the series file's sha256, operator-inputs.json's sha256 and the snapshot
manifest's sha256), not hashed into the snapshot manifest as the plan's first
text said: they too are read after the take, from a later coord. A table-only
resume whose touch file is already at origin/main publishes neither again.

The week number n is the count of `snapshot:` lines in STATUS.md at R (the
Phase 1 baseline is one, so the first weekly run is week 1 and registers the
`... 2` pair); --week overrides it. --until owner stops after step 2, --until
pins after the pin check (no suite, no take): both are probes and exit 11.
Each gate's `since` is the snapshot manifest's `taken.started`, on every run,
so a resumed run prints the same pair an uninterrupted one would; run.json
records it as gates.since_source.

RESUMING AN INTERRUPTED RUN (--resume)
======================================

If a run dies after take (killed, the session lost), re-run the SAME command
with `--resume` on the SAME --scratch, from E at the commit the manifest names
as procedure.commit; never start a fresh scratch, because a second take costs
about 30 minutes and reads a later, different coord. Plan
2026-12-15-horizon-weekly-run-resumes-an-interrupted-run. --resume refuses
(exit 2) unless the scratch holds one snapshots/<date>/manifest.json, STATUS.md
and its STATUS.md.pin sidecar (which names R), while the run recorded in
<scratch>/run.pid is alive and was created at run.pid's started_at (every run
claims run.pid with O_EXCL, recording its own creation time (on Linux also
its boot_id and starttime ticks, compared exactly), and removes it
when it finishes; a killed one leaves it; a pid since reused by another
process does not block; a live pid whose creation time cannot be read does,
until someone confirms the original run is gone and deletes run.pid), and unless
E's HEAD is the manifest's procedure.commit; --until is not allowed with it. --date defaults
to the scratch's single snapshot, not to today. No suite and no take run. The
resume restores R from the sidecar and re-checks that STATUS.md hashes to its
blob at R, then fetches D:

  * origin/main holds a DIFFERENT manifest for the date: refused (exit 2),
    since another run published this date and this plan could only CONFLICT.
  * the snapshot's manifest is at origin/main: `snapshot.py verify` re-reads it
    (a failure is exit 12). With its table there too, only the gate pair is
    printed (`RUN: ok <date> resumed: already published`). Without it, the
    table is computed and a TABLE-ONLY plan is printed: STATUS.md based on its
    blob at the fresh origin/main with the `table:` line appended, and the
    three table files `new`.
  * otherwise `status` re-checks every snapshot file into STATUS.resume-check.md
    (a refusal is exit 8: start a fresh scratch, the snapshot is not sound).
    STATUS.new.md is reused when it equals that check on every line but
    `chain:`, else the check output replaces it. pins.json is reused when it
    parses and its door answered, with no coord read at all; else the owner is
    resolved and the pin check runs (an unproven owner stops with exit 3 or 4
    and says the scratch snapshot is intact: keep the scratch and re-run
    --resume, never a new take). ledger/ is rebuilt and the table computed
    into tables/<date>.resume: a complete tables/<date> must equal it byte for
    byte (else exit 10, `resume table differs`), a partial or absent one is
    replaced by it. Then the same publish plan and gate pair as an
    uninterrupted run.

run.json's `resume` block says, per artifact, reused | verified | recomputed |
rebuilt. Before registering the printed gate pair, read coord_gate_list for
this work unit: the interrupted session may already have registered it, and a
second registration is a duplicate dispatch. Re-running a printed publish plan
that was already pushed answers UNCHANGED (plumbing-push.sh), never CONFLICT.

EXIT CODES (every exit path ends with one `RUN: ...` line)
    0  RUN: ok             snapshot, table and publish plan ready
    1  RUN: UNKNOWN        an internal fault (an exception, scrubbed of the bearer), SIGINT or SIGTERM. Nothing
                           to publish, unless the line says the snapshot is publishable: a fault after status
                           wrote STATUS.new.md prints the snapshot's publish plan with the table withheld
    2  RUN: REFUSED        usage, native Windows, a dirty evaluator tree, a scratch dir not empty; under --resume a
                           scratch dir with no snapshot manifest or no STATUS.md.pin, its owning run (run.pid) still alive
                           or not provably gone, an unreadable run.pid, a lost race for run.pid,
                           E's HEAD not the procedure commit, or origin/main holding a DIFFERENT manifest for the date
    3  RUN: STOPPED owner-tenant <refuted|unknown>   finding posted (its id printed)
    4  RUN: STOPPED owner-tenant <refuted|unknown>   finding NOT posted: its body is printed for the caller
                           (3 and 4 under --resume: stopped before the pin check, the scratch snapshot intact;
                           re-run --resume once the owner is provable)
    5  RUN: STOPPED dev-notes   the fetch or the read at R failed (a stale R would read an old tip); under --resume
                           also the scratch STATUS.md not at its blob at R, or the manifest's blob UNKNOWN
    6  RUN: STOPPED suite failed   an offline suite failed; no take
    7  RUN: UNKNOWN take    take exited nonzero (3: an UNKNOWN or SMOKE snapshot; 2: refused)
    8  RUN: STOPPED status refused   status refused the snapshot or the STATUS chain (under --resume: the scratch
                           snapshot is not sound, a fresh scratch and take are needed)
    9  RUN: PARTIAL pins no door answered   snapshot publishable, table withheld, reason posted or printed
   10  RUN: PARTIAL table   the pin check or compute.py failed, or (--resume) a complete table in the scratch dir
                           differs from the recomputed one; snapshot publishable, table withheld
   11  RUN: ok until=<stage>   a probe run stopped where --until asked
   12  RUN: UNKNOWN resume verify   --resume found the snapshot at origin/main and `snapshot.py verify` did not pass
                           it; nothing is printed to publish
   13  RUN: STOPPED addresses   qontinui-dev-notes' personal data scan refuses an e-mail address in a file the plan
                           would publish (or could not be run); no publish plan. The snapshot itself is redacted by
                           take, so the address is in a table, recall, owed or touch file, or the message.
                           A label that failed is not fatal, but one that holds an address is: allowlist the address
                           in qontinui-dev-notes if it may be published, then --resume

EACH CALL WHOSE COORD DOOR WRITES WHEN READ
===========================================

Read against qontinui-coord origin/main 1d14ebd2d646b216f253d8b933929394360579ac and qontinui-web origin/main
264253e75dfe5543fd874b8b555c6a1af29068a8 (2026-12-10), each handler to one level below its helpers. "None found"
means no INSERT/UPDATE/upsert, persisted refresh, stamp, ledger row or durable publish on that path. A later coord
can change any of these: re-read before relying on one.

Shared by many calls:
  * require_jwt (auth.rs), which guards POST /mcp and the HTTP reads marked (+obs), calls
    agent_door_observer::observe after every success. That function is a detached INSERT INTO
    coord.session_events (event_kind coord-transport-rung, BRIDGE_INSERT_SQL, agent_door_observer.rs:653). It
    lands only when the request carries an X-Coord-Caller-Session uuid header and the token's device owns that
    session. Neither this run nor the procedure sends that header, so here it writes nothing.
  * The db_scope census counts every request that takes a database connection. The census_flush worker
    upserts the counts into coord.db_scope_census and coord.db_scope_census_flushes every 60 s
    (census_flush.rs). That write is aggregate and delayed, but every read below feeds it.

Per call (who makes it) -- handler -- write on read:
  * GET /health (take) -- routes.rs health -- none found.
  * GET /coord/agent-work-units/overview (take, +obs) -- work_unit_registry get_overview_agent -- none found.
  * GET /coord/agent-work-units, the walk (take, +obs) -- work_unit_registry get_list_agent -- none found.
  * GET /coord/agent-work-units/:slug (take, verify, +obs) -- work_unit_registry get_by_slug_agent -- none found.
  * GET /coord/agent-work-units/:slug/citations (take, +obs) -- work_unit_registry get_citations_agent -- none
    found. There is no re-enrich, and retire_superseded_landed edits only the answer.
  * POST /mcp coord_pr_status (take) -- mcp/tools.rs pr_status_handler -- no DB write found. A live PR with a
    verdict code makes GitHub API reads, and a worker folds their rate-limit accounting into
    coord.outbound_budget_windows (indirect).
  * GET /coord/verification/verdicts (take, +obs) -- work_unit_verification get_verdicts_agent -- none found.
  * GET /coord/verification/metrics (take) -- work_unit_verification get_metrics_agent -- none found. It uses
    read_salt only, and the route's require_jwt_or_operator calls no observer.
  * GET /coord/agent-findings by finding_id, topic or resource_keys (take, verify, +obs) -- findings
    recent_findings_agent -- none found. There is no read or triage stamp; triage is written only by
    mark_triaged.
  * GET /coord/overlord/interventions (take, +obs) -- overlord_interventions get_interventions -- none found
    (a READ ONLY transaction).
  * GET /coord/alerts?kind=red_main (take) -- fleet_health get_alerts -- none found.
  * GET /coord/launch-budget?repo= (take, +obs) -- launch_budget_store get_launch_budget -- none found. Its
    samples and ledger are written by other doors.
  * GET /coord/session-runs/stats (take, +obs) -- session_runs::routes get_session_run_stats -- none found.
  * POST /mcp coord_check_gate_predicate, sql_count (take) -- mcp/tools.rs check_gate_predicate_handler -- none
    found. The named query runs in a transaction that is rolled back.
  * GET /coord/verification/queue (take, +obs) -- work_unit_verification get_queue_agent -> queue_response ->
    resolve_rate -- WRITES, ONCE PER TENANT. It records no selection or draw row. But a tenant with no salt
    gets ensure_salt (work_unit_verification.rs:676, called at :875): INSERT ... ON CONFLICT into
    coord.tenant_merge_settings.verification_salt.
  * POST /mcp coord_get_prompt_document (pin check) -- mcp/tools.rs get_prompt_document_handler -- WRITES, ONCE
    PER TENANT PER coord PROCESS. prompt_documents::ensure_prompt_document_seeds inserts any missing seed rows
    (ON CONFLICT DO NOTHING) into prompt_documents and prompt_document_versions.
  * POST /mcp coord_get_answer (pin check) -- mcp/tools.rs get_answer_handler -- WRITES WHEN THE QUESTION IS
    ANSWERED. agent_questions::resume_asker_after_answer (agent_questions.rs:3005) runs UPDATE coord.sessions
    SET session_status 'working' for an asker still in waiting_human. So once 5610f541 is answered, this read
    can resume its asker.
  * The POST /mcp door itself (take, pin check) -- mcp/mod.rs mcp_authed / tools_call -- only the observer row,
    under its conditions above.
  * GET /pr-merge/<repo>/0/author-session (ctc_owner_tenant, +obs) -- pr_merge get_author_session -- none found.
  * POST /coord/devices/<id>/tenant-token and POST /agents/credential (ctc staging, when it mints) --
    tenant_token_seed post_device_tenant_token and agent_worktrees post_credential -- none found. There is no
    jti or issuance row; tokens are signed in memory.
  * POST /mcp coord_query_identity with no token argument (ctc_bindings) -- mcp/tools.rs query_identity_handler
    -- none found. Only the admin token-introspection path stamps last_login.
  * qontinui-web GET /api/v1/plan-library?kind=plan&work_unit_slug= (and &slug=), and
    /api/v1/plan-library/{id}?include_coord=false (take, edges) -- endpoints/plan_library.py
    list_work_artifacts and get_work_artifact -- none found. Device-JWT auth is a verify and a SELECT of the
    User, with no JIT provisioning and no last_login.
  * POST /mcp coord_post_finding (this run, only on an unproven owner or a pin check no door answered) -- a
    write by design: one coord.findings row.
  * POST /mcp coord_pr_status and coord_gate_inspect, GET /health (labels.owed, added with plan Phase 7 and not
    part of the delegated audit): coord_pr_status as under take above; coord_gate_inspect is a read of one gate
    row. Re-read both handlers before relying on either being write-free.
  * labels.touch (plan Phase 8; read against qontinui-coord origin/main 60b3d9e13016 on 2026-12-18, not part of the
    delegated audit):
    - POST /mcp coord_query_operator_input_summary -- operator_input_summary summary_core -- none found (its
      INSERTs are in its test module). The 7-error check's calls also carry session_ids (qontinui-coord#5270), which
      adds one SELECT on coord.sessions (read against qontinui-coord origin/main 3252b6c53bbb on 2027-01-01).
    - POST /mcp coord_pending_agent_questions audience operator -- agent_questions pending_agent_page -- none
      found.
    - GET /coord/agent-prompt-documents (+obs) -- prompt_documents get_agent_list -> record_agent_door_read ->
      record_policy_read -- WRITES, ONCE PER CALL: one append-only coord.session_policy_reads row (kind the
      all-kinds sentinel, claude_session_id NULL, as this run sends no X-Coord-Caller-Session). Best-effort. The
      route also runs ensure_prompt_document_seeds, which inserts any built-in document the tenant lacks (as
      coord_get_prompt_document does under take).
    - GET /health -- as under take.
    It also reads GitHub (gh api user, gh api /users/<login>/events): reads only.

This audit was delegated to a fresh-context reader, given the call list and not this file. Its three conditional
writes were then checked against the lines cited.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import importlib.util
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

def _load_resume():
    """weekly/resume.py, beside this file. Loaded by path: under `python3 -I` the script's own directory is not on
    sys.path, and weekly/ is no package."""
    spec = importlib.util.spec_from_file_location("horizon_weekly_resume", Path(__file__).resolve().parent / "resume.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


resume = _load_resume()

PLAN = "2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve"
# coord gate list read 2026-12-10: gates fdaa4c79-238f-45be-9b6e-d0ec01441add ("S0 dispatch: Phase 6") and
# 6a9507c2-c4a2-498c-a663-a568d744d9df ("Phase 4 weekly work 1") are anchored on work_unit_id
# 1313f4f9-1b53-4292-9065-9205dfc5ed41, with work_unit_slug = PLAN, in tenant c231d9da. A default, not a lookup: the
# gate plan says so and names the read that checks it.
PLAN_WORK_UNIT_ID = "1313f4f9-1b53-4292-9065-9205dfc5ed41"
OWNER_REPO = "qontinui/qontinui-dev-notes"
DEFAULT_COORD = "https://coord.qontinui.io"
DEFAULT_API = "https://api.qontinui.io"
STATUS_REL = "ledgers/horizon/STATUS.md"
SNAP_REL = "ledgers/horizon/snapshots"
TABLE_REL = "ledgers/horizon/tables"
OWED_REL = "ledgers/horizon/owed"
TOUCH_REL = "ledgers/horizon/touch"
TOUCH_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")
OPERATOR_CAUGHT_REL = "ledgers/horizon/recall/operator-caught.json"
RETROSPECTIVE_REL = "ledgers/horizon/retrospective/result.json"
FINDING_TOPIC = "factory-horizon"
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SNAPSHOT_LINE = re.compile(r"^snapshot:\s+(\d{4}-\d{2}-\d{2})\s+manifest=([0-9a-f]{64})\b")
TABLE_LINE = re.compile(r"^table:\s+(\d{4}-\d{2}-\d{2})\b")
WEEK_SECS = 7 * 86400
# labels.owed reads coord once per distinct reference (a few hundred reads a week): far longer than that is a hung
# door, and the stranded-owed check is not worth holding the run's publish plan for. Default for --owed-timeout.
OWED_TIMEOUT_SECS = 20 * 60
# labels.touch makes about a dozen coord reads and four gh api reads. Default for --touch-timeout.
TOUCH_TIMEOUT_SECS = 10 * 60
CHECK_SECS = 9 * 86400

EXIT_OK, EXIT_UNKNOWN, EXIT_REFUSED = 0, 1, 2
EXIT_OWNER_POSTED, EXIT_OWNER_UNPOSTED, EXIT_DEV_NOTES = 3, 4, 5
EXIT_SUITE, EXIT_TAKE, EXIT_STATUS, EXIT_NO_DOOR, EXIT_TABLE, EXIT_UNTIL = 6, 7, 8, 9, 10, 11
EXIT_RESUME_VERIFY, EXIT_ADDRESSES = 12, 13

# The owner resolution. ctc_owner_tenant is called directly (never inside $(...), whose subshell would lose
# CTC_STATE). Fields are NUL-delimited: a note may hold any character but NUL. When the owner is not proven and
# a post is wanted, a second record names the tenant a bearer was staged for, for the finding.
OWNER_SH = r'''
lib=$1; repo=$2; post=$3; ptenant=$4
if ! . "$lib" >/dev/null 2>&1; then printf 'unknown\0\0sourcing the credential library failed\0\0'; exit 0; fi
ctc_owner_tenant "$repo" >/dev/null 2>&1
printf '%s\0%s\0%s\0%s\0' "${CTC_STATE:-unknown}" "${CTC_TENANT:-}" "${CTC_NOTE:-}" "${CTC_BEARER_SRC:-}"
[ "${CTC_STATE:-}" = proven ] && exit 0
[ "$post" = post ] || exit 0
if [ -n "$ptenant" ]; then ctc_expected_tenant --tenant "$ptenant" --no-slug >/dev/null 2>&1
else ctc_expected_tenant --no-slug >/dev/null 2>&1; fi
src=""
if [ "${CTC_EXPECTED_STATE:-}" = resolved ]; then src=$(ctc_stage_for_tenant "$CTC_EXPECTED_TENANT" 2>/dev/null); fi
printf '%s\0%s\0%s\0%s\0' "${CTC_EXPECTED_STATE:-unknown}" "${CTC_EXPECTED_TENANT:-}" "${CTC_EXPECTED_NOTE:-}" "$src"
'''

# git configuration given through the environment, and every variable that points git at another repository:
# the same rule as weekly/snapshot.py git_read_env (the recipe's gitr).
GIT_SCOPE_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY",
                  "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_INDEX_FILE", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS",
                  "GIT_ICASE_PATHSPECS", "GIT_LITERAL_PATHSPECS", "GIT_SHALLOW_FILE")
GIT_CONFIG_VARS = ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG")


class Stop(Exception):
    """A planned stop: the exit code and the final line's text."""

    def __init__(self, code: int, line: str, detail: str = ""):
        super().__init__(line)
        self.code, self.line, self.detail = code, line, detail


def git_env(base: dict[str, str]) -> dict[str, str]:
    """`base` with git confined to the repository it is run on (snapshot.py git_read_env's rule)."""
    env = {k: v for k, v in base.items() if k not in GIT_SCOPE_VARS + GIT_CONFIG_VARS
           and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    count = base.get("GIT_CONFIG_COUNT", "")
    n = min(int(count), 1000) if re.fullmatch(r"[0123456789]+", count) else 0
    kept = [(base[f"GIT_CONFIG_KEY_{i}"], base[f"GIT_CONFIG_VALUE_{i}"]) for i in range(n)
            if f"GIT_CONFIG_KEY_{i}" in base and f"GIT_CONFIG_VALUE_{i}" in base
            and base[f"GIT_CONFIG_KEY_{i}"].lower().startswith("credential.")]
    for j, (k, v) in enumerate(kept):
        env[f"GIT_CONFIG_KEY_{j}"], env[f"GIT_CONFIG_VALUE_{j}"] = k, v
    if kept:
        env["GIT_CONFIG_COUNT"] = str(len(kept))
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE="/dev/null/grafts")
    return env


def coord_base(url: str) -> str:
    """The coord base, refused unless https or loopback http (a bearer is sent to it)."""
    parts = urllib.parse.urlsplit(url)
    ok = (parts.scheme == "https" and bool(parts.hostname)) or (parts.scheme == "http" and parts.hostname in LOOPBACK)
    if not ok or parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ValueError(f"coord base {url!r} is not https://host[:port] or loopback http")
    return url.rstrip("/")


def api_base_problem(base: str) -> str | None:
    """Why a qontinui-web api base may not be used, or None: weekly/snapshot.py coord_base_problem's rule, the one
    take applies to PLAN_LIBRARY_API_URL (https://host[:port] only; tests/test_run.py checks the two agree)."""
    try:
        parts = urllib.parse.urlsplit(base)
        port_ok = parts.port is None or parts.port > 0
    except ValueError as exc:
        return f"{base!r} does not parse as a URL ({exc})"
    if parts.scheme != "https" or not parts.hostname or not port_ok:
        return f"{base!r} is not an https://host[:port] URL"
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        return f"{base!r} carries a path, query, fragment or user part; only https://host[:port] is used"
    return None


def read_bearer(path: Path) -> str | None:
    """The token of the `Authorization: Bearer <token>` line of a header file, or None."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        if sep and name.strip().lower() == "authorization":
            scheme, _, token = value.strip().partition(" ")
            token = token.strip()
            if scheme.lower() == "bearer" and token and not any(c.isspace() for c in token):
                return token
    return None


def jwt_claim(token: str, name: str):
    """One claim of a JWT payload (base64, not encrypted), or None. Only the claim is returned."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:
        return None
    return claims.get(name) if isinstance(claims, dict) else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# No proxy, whatever the environment names: a loopback-http coord would otherwise hand the bearer's header to an
# http_proxy in cleartext. And no redirect: following one would carry the bearer elsewhere.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
# A client name of our own: coord's edge (Cloudflare) answers urllib's default `Python-urllib/3.x` 403, error 1010.
_OPENER.addheaders = [("User-Agent", "qontinui-factory-evals-weekly-run/1")]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Run:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.evals = Path(__file__).resolve().parent.parent
        self.dev_notes = Path(args.dev_notes).resolve()
        self.ccfg = Path(args.ccfg).resolve()
        self.scratch = Path(args.scratch).resolve()
        self.ctc_lib = self.ccfg / "scripts/lib/coord-tenant-credential.sh"
        self.pinned_read = self.ccfg / "scripts/lib/pinned-read.sh"
        revive = self.ccfg / ".claude/skills/coord-revive/coord-revive.sh"
        self.coord_revive = revive if revive.is_file() else None
        self.py = sys.executable
        self.started = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        self.date = args.date or self.started.date().isoformat()
        self.ctc_tmp: Path | None = None
        self.owed_path: Path | None = None
        self.touch_paths: tuple[Path, Path] | None = None
        self._token: str | None = None
        self.tenant: str | None = None
        self.report: dict = {
            "schema": "horizon-weekly-run/1", "plan": PLAN, "date": self.date, "phase": args.phase,
            "started_at": self.started.isoformat().replace("+00:00", "Z"), "python": platform.python_version(),
            "evals_root": str(self.evals), "dev_notes": str(self.dev_notes), "ccfg": str(self.ccfg),
            "coord": None, "plan_library_api": None, "procedure_commit": None, "dev_notes_ref": None,
            "owner": None, "steps": [], "findings": [], "publish": None, "gates": None, "monthly_page": None,
            "labels": None, "outcome": None}

    # --- plumbing ---------------------------------------------------------------------------------------------

    def log(self, msg: str) -> None:
        print(msg, flush=True)

    def scrub(self, text: str) -> str:
        return text.replace(self._token, "[bearer withheld]") if self._token else text

    def child_env(self, *, credential: bool = False, extra: dict[str, str] | None = None) -> dict[str, str]:
        """Every child's environment: no inherited device JWT unless this run hands it its own, and the hosts that
        JWT may go to always this run's own -- the coord it resolved the owner against and the --api it was given
        -- never an ambient COORD_HTTP_URL or PLAN_LIBRARY_API_URL."""
        env = git_env(dict(os.environ))
        env.update(extra or {})
        env.pop("COORD_DEVICE_JWT", None)
        if self.tenant:
            env["QONTINUI_TENANT_ID"] = self.tenant
        if credential and self._token:
            env["COORD_DEVICE_JWT"] = self._token
        env["COORD_HTTP_URL"] = self.report["coord"]
        env["PLAN_LIBRARY_API_URL"] = self.report["plan_library_api"]
        return env

    def run(self, name: str, argv: list[str], *, cwd: Path | None = None, credential: bool = False,
            capture: bool = False, extra_env: dict[str, str] | None = None,
            timeout: float | None = None) -> subprocess.CompletedProcess:
        """Run one child, its output kept (scrubbed of the bearer) at <scratch>/logs/<name>.log. A child still running
        after `timeout` seconds is killed and reaped; it returns with returncode None and `timed_out` set."""
        logs = self.scratch / "logs"
        logs.mkdir(exist_ok=True)
        log = logs / f"{name}.log"
        timed_out = False
        with tempfile.TemporaryFile() as out:
            try:
                p = subprocess.run(argv, cwd=cwd or self.scratch,
                                   env=self.child_env(credential=credential, extra=extra_env),
                                   stdout=subprocess.PIPE if capture else out, stderr=out, check=False,
                                   timeout=timeout)
            except subprocess.TimeoutExpired as exc:  # subprocess.run has killed and reaped the child
                timed_out = True
                p = subprocess.CompletedProcess(argv, None, exc.stdout or b"", None)  # type: ignore[arg-type]
            out.seek(0)
            text = self.scrub(out.read().decode("utf-8", "replace"))
        stdout = self.scrub(p.stdout.decode("utf-8", "replace")) if capture else ""
        log.write_text((stdout + "\n" if capture else "") + text, encoding="utf-8")
        self.report["steps"].append({"step": name, "exit": "timeout" if timed_out else p.returncode, "log": str(log)})
        p.timed_out = timed_out  # type: ignore[attr-defined]
        p.stdout = stdout  # type: ignore[assignment]
        p.stderr = text  # type: ignore[assignment]
        return p

    def tail(self, p: subprocess.CompletedProcess, n: int = 15) -> str:
        lines = (str(p.stdout or "") + "\n" + str(p.stderr or "")).strip().splitlines()
        return "\n".join("    " + ln for ln in lines[-n:])

    # --- steps ------------------------------------------------------------------------------------------------

    def check_platform(self) -> None:
        """Every bash child is found by name. On Windows CreateProcess searches System32 before PATH, so `bash` is
        WSL's, which cannot read a D:\\ path: the owner then reads `unknown` for a reason that is not about the owner."""
        if sys.platform == "win32":
            raise Stop(EXIT_REFUSED, "RUN: REFUSED native Windows is not supported (`bash` resolves to WSL's); run "
                                     "it inside WSL or on Linux, on checkouts in that filesystem")

    def check_evals(self) -> None:
        g = ["git", "-C", str(self.evals)]
        st = subprocess.run(g + ["status", "--porcelain", "--untracked-files=normal"], capture_output=True,
                            text=True, env=git_env(dict(os.environ)), check=False)
        if st.returncode != 0:
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED the evaluator repo {self.evals} is not a readable git checkout")
        if st.stdout.strip():
            changed = ", ".join(ln[3:] for ln in st.stdout.splitlines()[:8])
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED the evaluator tree is not clean ({changed}); "
                                     "run only at a pushed commit with no change")
        head = subprocess.run(g + ["rev-parse", "--verify", "HEAD^{commit}"], capture_output=True, text=True,
                              env=git_env(dict(os.environ)), check=False).stdout.strip()
        if not HEX40.match(head):
            raise Stop(EXIT_REFUSED, "RUN: REFUSED the evaluator repo's HEAD does not resolve to a commit")
        self.commit = head
        self.report["procedure_commit"] = head
        self.log(f"run: evaluator {self.evals} clean at {head}")

    def owner_fields(self, post: bool) -> tuple[list[str], dict]:
        """Run ctc_owner_tenant in a fresh private CTC_TMP; (the NUL fields, the owner record). On `proven` with a
        usable bearer for that tenant the run's token and tenant are set."""
        if self.ctc_tmp is not None:
            shutil.rmtree(self.ctc_tmp, ignore_errors=True)
        self.ctc_tmp = Path(tempfile.mkdtemp(prefix="horizon-run-ctc-"))
        os.chmod(self.ctc_tmp, 0o700)
        env = dict(os.environ, CTC_TMP=str(self.ctc_tmp), CTC_COORD_URL=self.report["coord"],
                   COORD_HTTP_URL=self.report["coord"])
        try:
            p = subprocess.run(["bash", "-c", OWNER_SH, "horizon-run", str(self.ctc_lib), OWNER_REPO,
                                "post" if post else "nopost", self.args.finding_tenant or ""], env=env,
                               capture_output=True, timeout=600, check=False)
            fields = p.stdout.decode("utf-8", "replace").split("\0")
        except (subprocess.TimeoutExpired, OSError) as exc:
            fields = ["unknown", "", f"ctc_owner_tenant did not finish ({type(exc).__name__})", ""]
        fields += [""] * 8
        state, tenant, note, src = (f.strip() for f in fields[:4])
        state = state if state in ("proven", "refuted", "unknown") else "unknown"
        note = " ".join(note.split())
        owner = {"state": state, "tenant": tenant or None, "note": note, "bearer_source": src or None}
        self.report["owner"] = owner
        self.log(f"run: owner of {OWNER_REPO}: {state}{' ' + tenant if tenant else ''} -- {note}")
        if state == "proven" and UUID.match(tenant or ""):
            token = read_bearer(self.ctc_tmp / "bearer.hdr")
            if token is None:
                owner.update(state="unknown", note=note + "; the proven bearer file holds no usable bearer")
            elif jwt_claim(token, "tenant_id") not in (None, tenant):
                owner.update(state="unknown", note=note + "; the staged bearer claims another tenant")
            else:
                self._token, self.tenant = token, tenant
        return fields, owner

    def resolve_owner(self) -> None:
        fields, owner = self.owner_fields(post=True)
        if self._token is not None:
            return
        post = {"state": fields[4].strip() or "unknown", "tenant": fields[5].strip() or None,
                "note": " ".join(fields[6].split()), "bearer_source": fields[7].strip() or None}
        state = owner["state"]
        if self.args.resume:
            self.owner_unproven_on_resume(state, owner, post)
        title = (f"Horizon weekly run {self.date} stopped before its snapshot: the tenant owning {OWNER_REPO} "
                 f"is {state}, not proven, so no snapshot was taken")
        body = (f"EVIDENCE: weekly/run.py at qontinui/qontinui-factory-evals {self.commit} resolved the owner of "
                f"{OWNER_REPO} with ctc_owner_tenant (C={self.ccfg}): CTC_STATE={state}, CTC_TENANT="
                f"{owner['tenant'] or '-'}, CTC_NOTE: {owner['note']}\n"
                f"METHOD: python3 -I weekly/run.py --dev-notes D --ccfg C --scratch <dir> --until owner re-runs "
                f"the same resolution and nothing else.\n"
                f"WHAT TO DO: make the owning tenant provable on this device (a credential for it: "
                f"$COORD_DEVICE_JWT, ~/.qontinui/coord-device-jwt, the local runner, or the per-binding door), then "
                f"re-run Phase 4 of plan {PLAN}. Until then this week has no snapshot; the check gate's catch-up "
                f"take covers it.")
        posted = self.post_finding(title, body, post, extra_keys=[f"plan:{PLAN}", "weekly-run:owner-tenant"])
        if posted:
            raise Stop(EXIT_OWNER_POSTED, f"RUN: STOPPED owner-tenant {state} -- no snapshot; finding {posted} posted")
        raise Stop(EXIT_OWNER_UNPOSTED, f"RUN: STOPPED owner-tenant {state} -- no snapshot; the finding was NOT "
                                        "posted: post the FINDING above (topic factory-horizon)")

    def owner_unproven_on_resume(self, state: str, owner: dict, post: dict) -> None:
        """A --resume that must re-run the pin check and cannot prove the owner: the snapshot is already taken and
        intact in the scratch dir, so the finding says so and points at --resume, never at a catch-up take."""
        title = (f"Horizon weekly run {self.date} (--resume) stopped before its pin check: the tenant owning "
                 f"{OWNER_REPO} is {state}, not proven; snapshot {self.manifest_sha[:12]} in {self.scratch} is "
                 "intact")
        body = (f"EVIDENCE: weekly/run.py --resume at qontinui/qontinui-factory-evals {self.commit} resumed the "
                f"interrupted run in {self.scratch}, whose snapshot {self.date} (manifest {self.manifest_sha}) "
                f"re-checked, and had to re-run the pin check. ctc_owner_tenant (C={self.ccfg}) answered "
                f"CTC_STATE={state}, CTC_TENANT={owner['tenant'] or '-'}, CTC_NOTE: {owner['note']}\n"
                f"METHOD: python3 -I weekly/run.py --dev-notes D --ccfg C --scratch <dir> --until owner re-runs "
                f"the same resolution and nothing else.\n"
                f"WHAT TO DO: make the owning tenant provable on this device (a credential for it: "
                f"$COORD_DEVICE_JWT, ~/.qontinui/coord-device-jwt, the local runner, or the per-binding door), then "
                f"re-run weekly/run.py --resume on the same --scratch {self.scratch}. Keep that scratch "
                f"directory: its snapshot is this week's, and a new take would replace it with a later reading.")
        posted = self.post_finding(title, body, post, extra_keys=[f"plan:{PLAN}", "weekly-run:owner-tenant"])
        tail = (f"finding {posted} posted" if posted
                else "the finding was NOT posted: post the FINDING above (topic factory-horizon)")
        raise Stop(EXIT_OWNER_POSTED if posted else EXIT_OWNER_UNPOSTED,
                   f"RUN: STOPPED owner-tenant {state} -- resume stopped before its pin check; snapshot "
                   f"{self.manifest_sha} in {self.scratch} is intact, re-run --resume once the owner is provable; "
                   + tail)

    def post_finding(self, title: str, body: str, door: dict, extra_keys: list[str]) -> str | None:
        """POST <coord>/mcp coord_post_finding under the bearer staged for `door`; the finding id, or None.

        `door` is {"state","tenant","note","bearer_source"} for the bearer in $CTC_TMP/bearer.hdr (or the run's
        proven bearer when this run has one). A post that fails or returns no finding id prints the finding."""
        finding = {"title": title, "body": body, "topic": FINDING_TOPIC, "kind": "status", "repo": OWNER_REPO,
                   "resource_keys": [f"date:{self.date}", *extra_keys]}
        record = {"title": title, "topic": FINDING_TOPIC, "posted": False, "finding_id": None, "why": None}
        self.report["findings"].append(record)
        token = self._token
        if token is None:
            src = door.get("bearer_source") or ""
            if door.get("state") == "resolved" and src and not src.startswith("rejected") and self.ctc_tmp:
                token = read_bearer(self.ctc_tmp / "bearer.hdr")
            if token is None:
                record["why"] = (f"no bearer could be staged to post it (tenant to act for: "
                                 f"{door.get('state')} {door.get('tenant') or ''} {src} {door.get('note') or ''})")
        if token is not None:
            msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "coord_post_finding", "arguments": finding}}
            req = urllib.request.Request(self.report["coord"] + "/mcp", data=json.dumps(msg).encode("utf-8"),
                                         method="POST", headers={
                                             "Content-Type": "application/json", "Accept": "application/json",
                                             "Authorization": f"Bearer {token}", "x-qontinui-transport": "remote_mcp",
                                             "x-qontinui-reporter": "factory-evals-weekly-run"})
            try:
                with _OPENER.open(req, timeout=60) as resp:
                    reply = json.loads(resp.read())
                result = reply.get("result") if isinstance(reply, dict) else None
                sc = (result or {}).get("structuredContent") or {}
                fid = (sc.get("finding") or {}).get("finding_id") if isinstance(sc.get("finding"), dict) else None
                fid = fid or sc.get("finding_id")
                if result and not result.get("isError") and isinstance(fid, str) and UUID.match(fid):
                    record.update(posted=True, finding_id=fid)
                    self.log(f"run: finding {fid} posted (topic {FINDING_TOPIC})")
                    return fid
                err = reply.get("error") if isinstance(reply, dict) else None
                record["why"] = (f"JSON-RPC error {err.get('code')}: {err.get('message')}" if isinstance(err, dict)
                                 else "the reply carried no finding id")
            except urllib.error.HTTPError as exc:
                record["why"] = f"{self.report['coord']}/mcp answered HTTP {exc.code}"
            except (urllib.error.URLError, OSError, ValueError) as exc:
                record["why"] = f"{self.report['coord']}/mcp gave no readable answer ({type(exc).__name__})"
        record["body"] = body
        self.log(f"FINDING (not posted: {record['why']}) topic={FINDING_TOPIC} repo={OWNER_REPO}\n"
                 f"  title: {title}\n  body:\n" + "\n".join("    " + ln for ln in body.splitlines()))
        return None

    def read_dev_notes(self) -> None:
        f = self.run("fetch-dev-notes", ["git", "-C", str(self.dev_notes), "fetch", "origin", "main"])
        if f.returncode != 0:
            raise Stop(EXIT_DEV_NOTES, f"RUN: STOPPED dev-notes fetch failed (exit {f.returncode}); a stale R "
                                       "would read and publish on an old tip", self.tail(f))
        r = self.run("resolve-r", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "sha",
                                   "refs/remotes/origin/main"], capture=True)
        sha = str(r.stdout).strip().splitlines()[-1:] if r.returncode == 0 else []
        if not sha or not HEX40.match(sha[0]):
            raise Stop(EXIT_DEV_NOTES, "RUN: STOPPED dev-notes refs/remotes/origin/main did not resolve", self.tail(r))
        self.ref = sha[0]
        self.report["dev_notes_ref"] = self.ref
        self.status_in = self.scratch / "STATUS.md"
        c = self.run("read-status", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "cat", self.ref,
                                     STATUS_REL, "--save", str(self.status_in)])
        if c.returncode != 0 or not self.status_in.is_file():
            what = "is not at R (MISSING_AT_REF)" if c.returncode == 1 else "could not be read (UNKNOWN)"
            raise Stop(EXIT_DEV_NOTES, f"RUN: STOPPED dev-notes {STATUS_REL} {what} at {self.ref}; a weekly take "
                                       "chains onto a published snapshot", self.tail(c))
        blob = self.run("hash-status", ["git", "-C", str(self.dev_notes), "hash-object", "--no-filters",
                                        str(self.status_in)], capture=True)
        at_ref = self.run("blob-at-r", ["git", "-C", str(self.dev_notes), "rev-parse", f"{self.ref}:{STATUS_REL}"],
                          capture=True)
        self.status_blob = str(blob.stdout).strip()
        if blob.returncode != 0 or self.status_blob != str(at_ref.stdout).strip():
            raise Stop(EXIT_DEV_NOTES, "RUN: STOPPED dev-notes the STATUS.md read does not hash to its blob at R")
        self.read_status_lines()
        self.log(f"run: dev-notes R={self.ref}; STATUS.md blob {self.status_blob}, "
                 f"{len(self.snapshot_lines)} snapshot line(s)")

    def read_status_lines(self) -> None:
        """The `snapshot:` and `table:` lines of the STATUS.md read at R (the week number and the month's page)."""
        lines = self.status_in.read_text(encoding="utf-8").splitlines()
        self.snapshot_lines = [m.groups() for m in (SNAPSHOT_LINE.match(ln.rstrip("\r")) for ln in lines) if m]
        self.table_dates = [m.group(1) for m in (TABLE_LINE.match(ln.rstrip("\r")) for ln in lines) if m]

    def pin_check(self) -> dict:
        pins = self.scratch / "pins.json"
        argv = [self.py, "-s", "-E", "-m", "pins.ratified", "--live", f"--status={self.status_for_pins}",
                "--ctc-state=proven", f"--owner-tenant={self.tenant}", f"--ctc-note={self.report['owner']['note']}",
                f"--bearer-file={self.ctc_tmp / 'bearer.hdr'}", f"--coord={self.report['coord']}", f"--out={pins}"]
        if self.coord_revive:
            argv.append(f"--coord-revive={self.coord_revive}")
        p = self.run("pin-check", argv, cwd=self.evals, capture=True)
        if p.returncode != 0 or not pins.is_file():
            return {"ok": False, "why": f"pins.ratified exited {p.returncode}", "tail": self.tail(p)}
        result = json.loads(pins.read_text(encoding="utf-8"))
        door = result.get("door") or {}
        self.log(f"run: pins {result.get('state')} drift={result.get('drift')}")
        self.report["pins"] = {"state": result.get("state"), "drift": result.get("drift"),
                               "door_answered": door.get("answered"), "door_reason": door.get("reason"),
                               "sha256": sha256_file(pins)}
        if not door.get("answered"):
            self.log(f"run: pins: NO DOOR ANSWERED -- {door.get('reason')}")
            return {"ok": False, "no_door": True, "why": door.get("reason"), "path": pins, "result": result}
        return {"ok": True, "path": pins, "result": result}

    def suites(self) -> None:
        fixture = self.scratch / "suite-fixture"
        pinned = {"SNAPTEST_PINNED_READ": str(self.pinned_read)}
        a = self.run("suite-fixes", [self.py, "-I", str(self.evals / "tests/snapshot_fixes.py"),
                                     str(self.evals / "weekly/snapshot.py")],
                     extra_env={**pinned, "SNAPTEST_KEEP": str(fixture)})
        if a.returncode != 0:
            raise Stop(EXIT_SUITE, f"RUN: STOPPED suite failed tests/snapshot_fixes.py exit {a.returncode}; no take",
                       self.tail(a))
        b = self.run("suite-ledger", [self.py, "-I", str(self.evals / "tests/snapshot_ledger.py"),
                                      str(self.evals / "weekly/snapshot.py"), str(fixture / "2026-12-07")],
                     extra_env=pinned)
        if b.returncode != 0:
            raise Stop(EXIT_SUITE, f"RUN: STOPPED suite failed tests/snapshot_ledger.py exit {b.returncode}; no take",
                       self.tail(b))
        self.log("run: both offline suites passed")

    def take(self) -> None:
        self.snap_dir = self.scratch / "snapshots" / self.date
        self.snap_dir.parent.mkdir(exist_ok=True)
        p = self.run("take", [self.py, "-I", str(self.evals / "weekly/snapshot.py"), "take", "--out",
                              str(self.snap_dir), "--date", self.date, "--phase", str(self.args.phase),
                              "--prev-root", str(self.dev_notes), "--prev-ref", self.ref, "--pinned-read",
                              str(self.pinned_read), "--procedure-commit", self.commit, "--evals-root",
                              str(self.evals)], credential=True)
        if p.returncode != 0:
            kind = "an UNKNOWN or SMOKE snapshot" if p.returncode == 3 else "refused"
            raise Stop(EXIT_TAKE, f"RUN: UNKNOWN take exited {p.returncode} ({kind}); nothing to publish",
                       self.tail(p))
        self.manifest_path = self.snap_dir / "manifest.json"
        self.manifest_sha = sha256_file(self.manifest_path)
        self.log(f"run: take complete, manifest {self.manifest_sha}")

    def status(self, out_name: str = "STATUS.new.md") -> None:
        self.status_new = self.scratch / out_name
        p = self.run("status", [self.py, "-I", str(self.evals / "weekly/snapshot.py"), "status", "--status-in",
                                str(self.status_in), "--status-out", str(self.status_new), "--snapshot-dir",
                                str(self.snap_dir), "--root", str(self.dev_notes), "--ref", self.ref,
                                "--pinned-read", str(self.pinned_read)])
        if p.returncode != 0 or not self.status_new.is_file():
            if self.args.resume:
                raise Stop(EXIT_STATUS, f"RUN: STOPPED status refused (exit {p.returncode}) on resume -- the scratch "
                                        f"snapshot {self.manifest_sha} does not re-check, so this scratch directory "
                                        "needs a fresh take: start again with a new, empty --scratch; publish "
                                        "nothing from this one", self.tail(p))
            raise Stop(EXIT_STATUS, f"RUN: STOPPED status refused (exit {p.returncode}); read its message",
                       self.tail(p))

    def ledger(self) -> Path:
        """<scratch>/ledger/snapshots: every snapshot published at R, read through pinned-read.sh, plus the new one."""
        root = self.scratch / "ledger" / "snapshots"
        root.mkdir(parents=True)
        ls = self.run("ls-snapshots", ["git", "-C", str(self.dev_notes), "ls-tree", "-r", "--name-only", self.ref,
                                       "--", SNAP_REL + "/"], capture=True)
        if ls.returncode != 0:
            raise RuntimeError("the published snapshots could not be listed at R")
        for rel in str(ls.stdout).splitlines():
            rel = rel.strip()
            if not rel.startswith(SNAP_REL + "/"):
                continue
            dest = root / rel[len(SNAP_REL) + 1:]
            dest.parent.mkdir(parents=True, exist_ok=True)
            c = self.run("read-snapshot-file", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "cat",
                                                self.ref, rel, "--save", str(dest)])
            if c.returncode != 0:
                raise RuntimeError(f"{rel} could not be read at R")
            Path(str(dest) + ".pin").unlink(missing_ok=True)
        shutil.copytree(self.snap_dir, root / self.date)
        return root

    def compute(self, pins: Path, out: Path | None = None) -> Path | None:
        """The table, written into <out>.partial and renamed to <out> only once whole: a run killed mid-compute
        never leaves a partial <out> (horizon.compute writes table.json, then table.md, non-atomically)."""
        out = out or self.scratch / "tables" / self.date
        partial = out.with_name(out.name + ".partial")
        shutil.rmtree(partial, ignore_errors=True)
        try:
            root = self.ledger()
        except RuntimeError as exc:
            self.report["table_error"] = str(exc)
            return None
        p = self.run("compute", [self.py, "-s", "-E", "-m", "horizon.compute", str(root), self.date, "--out",
                                 str(partial), "--script-commit", self.commit, "--pins", str(pins)], cwd=self.evals)
        if p.returncode != 0 or not (partial / "table.json").is_file():
            self.report["table_error"] = f"horizon.compute exited {p.returncode}"
            self.log("run: compute failed\n" + self.tail(p))
            return None
        shutil.copyfile(pins, partial / "pins.json")
        partial.rename(out)
        return out

    # --- the labels (plan Phase 7) -------------------------------------------------------------------------------

    def labels(self, table_dir: Path) -> None:
        """run_labels, with any fault it raises recorded as the labels' error: the labels never end the run."""
        try:
            self.run_labels(table_dir)
        except Exception as exc:  # noqa: BLE001 - the snapshot and table stay publishable whatever the labels do
            rep = self.report.setdefault("labels", None) or {}
            self.report["labels"] = rep
            why = f"error: internal fault {type(exc).__name__}: {self.scrub(str(exc))[:200]}"
            for key in ("owed", "recall"):
                if rep.get(key) != "ok":
                    rep[key] = why
            if rep.get("owed") != "ok":
                rep.pop("owed_detail", None)
                try:
                    self.drop_owed()
                except OSError as drop:
                    self.log(f"run: the scratch owed file could not be removed ({type(drop).__name__}); it is not "
                             "in the publish plan, but horizon.publish would count it: delete it before a page")
            if rep.get("recall") != "ok":
                for name in ("recall.json", "recall.md"):
                    (table_dir / name).unlink(missing_ok=True)
            self.log(f"run: labels faulted (not fatal): {why}")
        try:
            self.run_touch()
        except Exception as exc:  # noqa: BLE001 - the touch series never ends the run either
            rep = self.report.get("labels") or {}
            self.report["labels"] = rep
            rep["touch"] = f"error: internal fault {type(exc).__name__}: {self.scrub(str(exc))[:200]}"
            rep.pop("touch_detail", None)
            try:
                self.drop_touch()
            except OSError as drop:
                self.log(f"run: the scratch touch files could not be removed ({type(drop).__name__}); they are not "
                         "in the publish plan, but horizon.publish would read them: delete them before a page")
            self.log(f"run: the touch series faulted (not fatal): {rep['touch']}")

    def run_labels(self, table_dir: Path) -> None:
        """The stranded-owed check (labels.owed, live coord reads under the owner's bearer) into
        <scratch>/owed/<date>.jsonl, then the recall table (labels.recall, offline) into the table dir. Neither is
        fatal: a failure is recorded in report["labels"] and the RUN line, and its files are not published."""
        rep: dict = {"owed": None, "recall": None}
        self.report["labels"] = rep
        owed = self.scratch / "owed" / f"{self.date}.jsonl"
        meta = Path(str(owed) + ".meta.json")
        owed.parent.mkdir(exist_ok=True)
        self.owed_path = None
        reusable = resume.read_json(meta) if self.args.resume and owed.is_file() and meta.is_file() else None
        if isinstance(reusable, dict) and reusable.get("sha256") == sha256_file(owed):
            rep["owed_source"] = "reused"
            self.log(f"run: resume: {owed} reused (its .meta.json names its sha256)")
        else:
            self.drop_owed()
            rep["owed_source"] = "ran"
            if self._token is None:  # a resume that reused pins.json resolved no owner: resolve it, posting nothing
                self.owner_fields(post=False)
            if self._token is None:
                rep["owed"] = (f"error: the owner of {OWNER_REPO} is {self.report['owner']['state']}, so no bearer "
                               "may read coord for the stranded-owed check")
            else:
                p = self.run("labels-owed", [self.py, "-s", "-E", "-m", "labels.owed", str(self.snap_dir), "--out",
                                             str(owed), "--as-of", self.report["started_at"], "--coord",
                                             self.report["coord"], "--script-commit", self.commit],
                             cwd=self.evals, credential=True, capture=True, timeout=self.args.owed_timeout)
                if getattr(p, "timed_out", False):
                    rep["owed"] = "error: labels.owed timed out"
                    self.log(f"run: labels.owed ran past {self.args.owed_timeout} s and was killed (not fatal)")
                    self.drop_owed()
                elif p.returncode != 0 or not meta.is_file():
                    rep["owed"] = f"error: labels.owed exited {p.returncode}"
                    self.log("run: labels.owed failed (not fatal)\n" + self.tail(p))
                    self.drop_owed()
        if rep["owed"] is None:
            info = resume.read_json(meta)
            if not isinstance(info, dict) or info.get("sha256") != sha256_file(owed):
                rep["owed"] = "error: the owed file's .meta.json does not name its sha256"
                self.drop_owed()
            else:
                verdicts = info.get("row_verdicts") or {}
                rep["owed"] = "ok"
                rep["owed_detail"] = {"path": str(owed), "sha256": info["sha256"], "rows": info.get("rows"),
                                      "stranded": verdicts.get("stranded"), "clear": verdicts.get("clear"),
                                      "unknown": verdicts.get("unknown"), "reads": info.get("reads")}
                self.owed_path = owed
        # The frozen operator-caught list, read at R.
        oc_args, rep["operator_caught"] = self.operator_caught(self.scratch / "operator-caught.json")
        for name in ("recall.json", "recall.md"):
            (table_dir / name).unlink(missing_ok=True)
        p = self.run("labels-recall", [self.py, "-s", "-E", "-m", "labels.recall", str(self.snap_dir), "--out",
                                       str(table_dir), "--script-commit", self.commit, *oc_args,
                                       *(["--owed", str(self.owed_path)] if self.owed_path else [])],
                     cwd=self.evals, capture=True)
        if p.returncode == 0 and all((table_dir / n).is_file() for n in ("recall.json", "recall.md")):
            rep["recall"] = "ok"
        else:
            rep["recall"] = f"error: labels.recall exited {p.returncode}"
            self.log("run: labels.recall failed (not fatal)\n" + self.tail(p))
            for name in ("recall.json", "recall.md"):
                (table_dir / name).unlink(missing_ok=True)
        self.log(f"run: labels owed={rep['owed']} recall={rep['recall']}")

    def operator_caught(self, dest: Path) -> tuple[list[str], dict]:
        """The frozen operator-caught list read at R into `dest`: (the args recall and touch take, its record)."""
        dest.unlink(missing_ok=True)
        c = self.run(f"read-{dest.stem}", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "cat",
                                           self.ref, OPERATOR_CAUGHT_REL, "--save", str(dest)])
        if c.returncode == 0 and dest.is_file():
            return ["--operator-caught", str(dest)], {"state": "FOUND", "ref": self.ref, "sha256": sha256_file(dest)}
        why = (f"MISSING_AT_REF: {OPERATOR_CAUGHT_REL} is not at qontinui-dev-notes {self.ref}"
               if c.returncode == 1 else
               f"UNKNOWN: pinned-read.sh could not read {OPERATOR_CAUGHT_REL} at {self.ref} (exit {c.returncode})")
        return ["--operator-caught-unavailable", why], {"state": why.split(":")[0], "why": why}

    def retrospective(self) -> str:
        """The retrospective's result (plan Phase 9) read at R to where publish.py page_body looks for it, beside
        the scratch `tables/`: its state, FOUND, MISSING_AT_REF or UNKNOWN with why. A read that failed leaves
        `{"unread": why}` there, so the page says UNKNOWN and not nothing, which means "no result exists"."""
        dest = self.scratch / "retrospective" / "result.json"
        dest.parent.mkdir(exist_ok=True)
        dest.unlink(missing_ok=True)
        c = self.run("read-retrospective", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "cat",
                                            self.ref, RETROSPECTIVE_REL, "--save", str(dest)])
        if c.returncode == 0 and dest.is_file():
            return "FOUND"
        if c.returncode == 1:
            return "MISSING_AT_REF"
        why = f"pinned-read.sh could not read {RETROSPECTIVE_REL} at {self.ref} (exit {c.returncode})"
        dest.write_text(json.dumps({"unread": why}), encoding="utf-8")
        return f"UNKNOWN: {why}"

    # --- the operator-touch series (plan Phase 8) ---------------------------------------------------------------

    def touch_files(self) -> tuple[Path, Path]:
        d = self.scratch / "touch"
        return d / f"{self.date}.json", d / f"{self.date}.operator-inputs.json"

    def drop_touch(self) -> None:
        """Delete the scratch touch files, whatever they are: a series that is not published must not sit where
        horizon.publish's touch_summary would put it on the month's page."""
        self.touch_paths = None
        for path in self.touch_files():
            for p in (path, path.with_name(path.name + ".tmp")):
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink(missing_ok=True)

    def prev_touch(self) -> list[str]:
        """The newest touch/<d>.json at R dated before this run, read into the scratch dir: the args touch takes."""
        ls = self.run("ls-touch", ["git", "-C", str(self.dev_notes), "ls-tree", "--name-only", f"{self.ref}:{TOUCH_REL}"],
                      capture=True)
        if ls.returncode != 0:
            # ls-tree of a tree the ref does not hold exits 128: no touch file was ever published
            return ["--prev-touch-unavailable", f"no {TOUCH_REL}/ at qontinui-dev-notes {self.ref}"]
        dates = sorted(m.group(1) for n in str(ls.stdout).split() if (m := TOUCH_FILE.match(n)) and m.group(1) < self.date)
        if not dates:
            return ["--prev-touch-unavailable", f"no touch file dated before {self.date} at {self.ref}"]
        dest = self.scratch / "touch-prev.json"
        dest.unlink(missing_ok=True)
        c = self.run("read-touch-prev", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "cat", self.ref,
                                         f"{TOUCH_REL}/{dates[-1]}.json", "--save", str(dest)])
        if c.returncode == 0 and dest.is_file():
            return ["--prev-touch", str(dest)]
        return ["--prev-touch-unavailable", f"{TOUCH_REL}/{dates[-1]}.json could not be read at {self.ref} "
                                            f"(pinned-read.sh exit {c.returncode})"]

    def run_touch(self) -> None:
        """labels.touch under the owner's bearer into <scratch>/touch/: the week's series and the served summary.
        Not fatal: an error is recorded in report["labels"]["touch"] and its files are not published."""
        rep = self.report.get("labels") or {}
        self.report["labels"] = rep
        rep["touch"] = None
        rep.pop("touch_detail", None)
        self.touch_paths = None
        series, inputs = self.touch_files()
        if self.args.resume and series.is_file() and inputs.is_file():
            doc = resume.read_json(series)
            # labels.touch writes operator-inputs.json first and the series last, each whole: a series naming the
            # inputs file's sha256 is a whole pair, so a resume publishes what the interrupted run read
            if isinstance(doc, dict) and doc.get("operator_inputs_sha256") == sha256_file(inputs):
                rep["touch_source"] = "reused"
                self.log(f"run: resume: {series} reused (it names its operator-inputs.json's sha256)")
                self.accept_touch(doc, series, inputs)
                return
        self.drop_touch()
        rep["touch_source"] = "ran"
        series.parent.mkdir(exist_ok=True)
        if self._token is None:  # a resume that reused pins.json resolved no owner: resolve it, posting nothing
            self.owner_fields(post=False)
        if self._token is None:
            rep["touch"] = (f"error: the owner of {OWNER_REPO} is {self.report['owner']['state']}, so no bearer may "
                            "read coord for the touch series")
            return
        oc_args, _ = self.operator_caught(self.scratch / "operator-caught.touch.json")
        # The week ends at the snapshot's taken.started, as the gates' since does, so a resumed run reads the same
        # week as an uninterrupted one (consecutive files abut only when the snapshots are 7 days apart).
        as_of, rep["touch_as_of_source"] = self.gate_since()
        p = self.run("labels-touch", [self.py, "-s", "-E", "-m", "labels.touch", str(self.snap_dir), "--out",
                                      str(series), "--inputs-out", str(inputs), "--as-of", as_of,
                                      "--coord", self.report["coord"], "--script-commit", self.commit, *oc_args,
                                      *self.prev_touch()],
                     cwd=self.evals, credential=True, capture=True, timeout=self.args.touch_timeout)
        if getattr(p, "timed_out", False):
            rep["touch"] = "error: labels.touch timed out"
            self.log(f"run: labels.touch ran past {self.args.touch_timeout} s and was killed (not fatal)")
            self.drop_touch()
            return
        if p.returncode != 0:
            rep["touch"] = f"error: labels.touch exited {p.returncode}"
            self.log("run: labels.touch failed (not fatal)\n" + self.tail(p))
            self.drop_touch()
            return
        doc = resume.read_json(series)
        if (not isinstance(doc, dict) or not inputs.is_file()
                or doc.get("operator_inputs_sha256") != sha256_file(inputs)):
            rep["touch"] = "error: the touch series does not name its operator-inputs.json's sha256"
            self.drop_touch()
            return
        self.accept_touch(doc, series, inputs)

    def accept_touch(self, doc: dict, series: Path, inputs: Path) -> None:
        """Record a whole touch pair as this run's: run.json's detail, and the two files the publish plan carries."""
        rep = self.report["labels"]
        head = doc.get("headline") or {}
        val = doc.get("validation") or {}
        rep["touch"] = "ok"
        rep["touch_detail"] = {"path": str(series), "sha256": sha256_file(series), "inputs_sha256": sha256_file(inputs),
                               "label": doc.get("label"), "human": head.get("human_inputs"),
                               "emitting": head.get("emitting_devices"), "live": head.get("devices_with_live_sessions"),
                               "seen": val.get("seen"), "unread": val.get("unread"), "reference": val.get("reference"),
                               "pending_operator_questions": (doc.get("trend") or {}).get("pending_operator_questions"),
                               "reads": doc.get("reads")}
        self.touch_paths = (series, inputs)
        self.log(f"run: touch {doc.get('label')}: human {head.get('human_inputs')}, seen {val.get('seen')}/"
                 f"{val.get('reference')}")

    def touch_line(self) -> str | None:
        d = (self.report.get("labels") or {}).get("touch_detail")
        if not d or self.touch_paths is None:
            return None

        def word(v: object) -> str:
            return "UNKNOWN" if v is None else str(v)
        return (f"touch: {self.date} sha256={d['sha256']} inputs={d['inputs_sha256']} manifest={self.manifest_sha} "
                f"script={self.commit} label={d['label']} human={word(d['human'])} "
                f"emitting={word(d['emitting'])}/{word(d['live'])} seen={word(d['seen'])}/{word(d['reference'])} "
                f"unread={word(d.get('unread'))}")

    def drop_owed(self) -> None:
        """Delete the scratch owed file and its meta, whatever they are: an owed file that is not published must not
        sit where horizon.publish's owed_summary would count it on the month's page."""
        self.owed_path = None
        owed = self.scratch / "owed" / f"{self.date}.jsonl"
        for path in (owed, Path(str(owed) + ".meta.json")):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)

    def labels_suffix(self) -> str:
        rep = self.report.get("labels")
        if not rep:
            return ""
        keys = [k for k in ("owed", "recall", "touch") if k in rep]
        failed = any(str(rep.get(k)).startswith("error") for k in keys)
        return ("; labels " + " ".join(f"{k}={'ok' if rep.get(k) == 'ok' else 'error'}" for k in keys)
                + (" (not fatal; run.json labels says why)" if failed else ""))

    def owed_line(self) -> str | None:
        detail = (self.report.get("labels") or {}).get("owed_detail")
        if not detail:
            return None
        return (f"owed: {self.date} sha256={detail['sha256']} manifest={self.manifest_sha} script={self.commit} "
                f"rows={detail['rows']} stranded={detail['stranded']} clear={detail['clear']} "
                f"unknown={detail['unknown']}")

    # --- the plan -----------------------------------------------------------------------------------------------

    def scan_puts(self, files: list[tuple[str, Path]]) -> None:
        """Stop unless qontinui-dev-notes' own personal data scan passes every file the plan would publish and its
        commit message: the scan at R, or on a resume at the fresh origin/main the plan lands on, so an address that
        was allowlisted after an exit 13 passes. take redacts the snapshot; the table, recall, owed and touch files
        are made elsewhere."""
        ref = (self.report.get("resume") or {}).get("fresh_ref") or self.ref
        argv = [self.py, "-I", str(self.evals / "weekly/snapshot.py"), "scan", "--root", str(self.dev_notes), "--ref",
                ref, "--pinned-read", str(self.pinned_read)]
        for rel, src in files:
            argv += ["--file", f"{rel}={src}"]
        p = self.run("scan-publish", argv, capture=True)
        if p.returncode == 0:
            return
        said = str(p.stdout).strip().splitlines()
        what = ("refuses an e-mail address in a file to publish" if p.returncode == 1
                else f"did not run (exit {p.returncode})")
        raise Stop(EXIT_ADDRESSES, f"RUN: STOPPED addresses the personal data scan at {ref} {what}; no publish "
                                   f"plan ({'; '.join(said[:5]) or 'it printed nothing'})", self.tail(p))

    def publish_plan(self, table_dir: Path | None, pins: dict | None, *, snapshot: bool = True) -> None:
        """The plumbing-push.sh command. `snapshot=False` (a resume whose snapshot is already at origin/main) leaves
        the snapshot's files out: STATUS.md, then based on its blob at the fresh origin/main, and the table."""
        publish = self.scratch / "publish"
        publish.mkdir(exist_ok=True)
        status_out = publish / "STATUS.md"
        text = self.status_new.read_text(encoding="utf-8")
        table_line = None
        if table_dir is not None and pins is not None:
            drift = pins.get("drift")
            table_line = (f"table: {self.date} script={self.commit} manifest={self.manifest_sha} "
                          f'pins="{pins.get("state")}" drift={"UNKNOWN" if drift is None else drift}')
            text = (text if text.endswith("\n") else text + "\n") + table_line + "\n"
        owed_line = self.owed_line() if table_dir is not None else None
        owed_rel = f"{OWED_REL}/{self.date}.jsonl"
        published = (self.blob_at(self.report["resume"]["fresh_ref"], owed_rel)
                     if owed_line and not snapshot else None)
        if published is not None:
            owed_line = None  # published beside the snapshot already: neither the file nor its line again
            self.report["labels"]["owed_already_published"] = True
            if self.owed_path is None or self.blob_of(self.owed_path) != published:
                # The scratch owed file is not the published one (re-read from coord on this resume), so the recall
                # table built from it, and the month page's count line, would describe a file nobody can read.
                self.report["labels"]["recall"] = ("error: the scratch owed file differs from the one already "
                                                   "published, so recall is not published from it")
                self.report["labels"]["owed_published_differs"] = True
                for name in ("recall.json", "recall.md"):
                    (table_dir / name).unlink(missing_ok=True)
                self.drop_owed()
        if owed_line:
            text = (text if text.endswith("\n") else text + "\n") + owed_line + "\n"
        touch_line = self.touch_line() if table_dir is not None else None
        touch_rel = f"{TOUCH_REL}/{self.date}.json"
        touch_published = (self.blob_at(self.report["resume"]["fresh_ref"], touch_rel)
                           if touch_line and not snapshot else None)
        if touch_published is not None:
            touch_line = None  # published beside the snapshot already: neither the files nor the line again
            self.report["labels"]["touch_already_published"] = True
            if self.touch_paths is None or self.blob_of(self.touch_paths[0]) != touch_published:
                # Not the published pair (re-read from coord on this resume): a month page printed from scratch
                # must not show a week nobody can read. The published pair itself stays, as owed's does.
                self.report["labels"]["touch_published_differs"] = True
                self.drop_touch()
        if touch_line:
            text = (text if text.endswith("\n") else text + "\n") + touch_line + "\n"
        status_out.write_text(text, encoding="utf-8", newline="\n")
        puts = [(STATUS_REL, status_out, self.status_blob)]
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        names = ["manifest.json"] + sorted(e["path"] for e in (manifest.get("files") or {}).values()
                                           if isinstance(e, dict) and e.get("path"))
        for name in names if snapshot else []:
            puts.append((f"{SNAP_REL}/{self.date}/{name}", self.snap_dir / name, "new"))
        if table_dir is not None:
            for name in ("table.md", "table.json", "pins.json"):
                puts.append((f"{TABLE_REL}/{self.date}/{name}", table_dir / name, "new"))
            if (self.report.get("labels") or {}).get("recall") == "ok":
                for name in ("recall.json", "recall.md"):
                    puts.append((f"{TABLE_REL}/{self.date}/{name}", table_dir / name, "new"))
        if owed_line and self.owed_path is not None:
            puts.append((owed_rel, self.owed_path, "new"))
            puts.append((owed_rel + ".meta.json", Path(str(self.owed_path) + ".meta.json"), "new"))
        if touch_line and self.touch_paths is not None:
            series, inputs = self.touch_paths
            puts.append((touch_rel, series, "new"))
            puts.append((f"{TOUCH_REL}/{inputs.name}", inputs, "new"))
        msg = self.scratch / "commit-msg.txt"
        msg.write_text((f"chore: horizon weekly snapshot {self.date}"
                        f"{' and table' if table_dir is not None else ''}" if snapshot
                        else f"chore: horizon weekly table {self.date}") + "\n\n"
                       f"Plan {PLAN}, Phase 4. Taken by qontinui/qontinui-factory-evals weekly/run.py at "
                       f"{self.commit}; manifest sha256 {self.manifest_sha}; read at qontinui-dev-notes {self.ref}.\n",
                       encoding="utf-8")
        argv = ["bash", str(self.ccfg / "scripts/plumbing-push.sh"), "--root", str(self.dev_notes), "--branch", "main",
                "--message-file", str(msg)]
        for rel, src, base in puts:
            argv += ["--put", f"{rel}={src}", "--based-on", f"{rel}={base}"]
        files = [{"path": rel, "source": str(src), "based_on": base, "sha256": sha256_file(src)} for rel, src, base in puts]
        self.scan_puts([*((rel, src) for rel, src, _ in puts), ("commit-message.txt", msg)])
        self.report["publish"] = {"command": argv, "files": files, "table_line": table_line, "owed_line": owed_line,
                                  "touch_line": touch_line, "table_withheld": table_dir is None}
        self.log("\nPUBLISH (not done; run it through gitr, trust only its PUSHED line):")
        head = argv[:argv.index("--put")] if "--put" in argv else argv
        rows = [" ".join(_quote(a) for a in head)]
        rows += [" ".join(_quote(a) for a in argv[i:i + 4]) for i in range(len(head), len(argv), 4)]
        self.log("  " + " \\\n    ".join(rows))
        if table_line:
            self.log(f"  STATUS.md gains: {table_line}")
        if owed_line:
            self.log(f"  STATUS.md gains: {owed_line}")
        if touch_line:
            self.log(f"  STATUS.md gains: {touch_line}")
        month = self.date[:7]
        if table_dir is not None and not any(d.startswith(month) for d in self.table_dates):
            # The page body is table.md plus its directory's NOTES.md and recall.md, if any, the week's owed
            # verdict counts, its operator-touch section and the retrospective's verdict (publish.py page_body):
            # publish from the pushed copy when a NOTES.md is added beside it before the push.
            retrospective = self.retrospective()
            cmd = [self.py, "-m", "horizon.publish", str(table_dir / "table.md"), "--month", month, "--door", "api",
                   "--bearer-file", "<a header file staged by ctc_owner_tenant qontinui/qontinui-dev-notes>"]
            self.report["monthly_page"] = {"first_run_of_month": True, "command": cmd, "cwd": str(self.evals),
                                           "retrospective": retrospective}
            self.log(f"\nMONTHLY PAGE (first table of {month}; after the push, from {self.evals}):\n  "
                     + " ".join(_quote(a) for a in cmd))
            if retrospective != "FOUND":
                self.log(f"  the page would carry no retrospective verdict: {retrospective}")
        else:
            self.report["monthly_page"] = {"first_run_of_month": False}
        self.gate_plan()

    def gate_plan(self) -> None:
        n = self.args.week if self.args.week is not None else len(self.snapshot_lines)
        since, since_source = self.gate_since()
        unit = self.args.work_unit_id or PLAN_WORK_UNIT_ID
        gates = []
        for label, secs, extra in (("work", WEEK_SECS, []), ("check", CHECK_SECS, [f"check {n + 1}"])):
            gates.append({"work_unit_id": unit, "phase_name": f"Phase 4 weekly {label} {n + 1}",
                          "predicate": {"kind": "time_elapsed", "since": since, "duration_secs": secs},
                          "continuation": {"action": "run_skill", "skill": "implement-phase",
                                           "args": [PLAN, "Phase 4", *extra]}})
        self.report["gates"] = {"week": n, "week_source": "--week" if self.args.week is not None
                                else "snapshot lines in STATUS.md at R", "register": gates,
                                "since_source": since_source}
        self.report["gates"]["work_unit_source"] = "--work-unit-id" if self.args.work_unit_id else "default"
        self.log(f"\nGATES (not registered; coord_register_gate each, then coord_gate_inspect: will_dispatch true; "
                 f"give the check gate another target_device_id when two runner devices are online):")
        if self.args.work_unit_id:
            self.log(f"  work unit {unit} (--work-unit-id)")
        else:
            self.log(f"  work unit {unit} (default; verify with coord_work_unit_list slug_prefix={PLAN})")
        for g in gates:
            self.log("  " + json.dumps(g, sort_keys=True))

    def gate_since(self) -> tuple[str, str]:
        """The gates' `since`: the snapshot manifest's taken.started, whole seconds, on every run, so a resumed run
        and an uninterrupted one print the same pair. A manifest without a readable one falls back to this run's
        start, and says so in since_source."""
        try:
            started = json.loads(self.manifest_path.read_text(encoding="utf-8"))["taken"]["started"]
            when = dt.datetime.fromisoformat(str(started).replace("Z", "+00:00"))
            if when.tzinfo is None:
                raise ValueError("no timezone")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return (self.started.isoformat().replace("+00:00", "Z"),
                    f"run.started (the manifest's taken.started is unreadable: {type(exc).__name__})")
        return (when.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                "manifest.taken.started")

    # --- the whole run ------------------------------------------------------------------------------------------

    def execute(self) -> tuple[int, str]:
        self.check_platform()
        if self.args.resume:
            return self.execute_resume()
        self.check_evals()
        self.resolve_owner()
        if self.args.until == "owner":
            return EXIT_UNTIL, f"RUN: ok until=owner -- tenant {self.tenant} proven to own {OWNER_REPO}"
        self.read_dev_notes()
        if self.args.until == "pins":
            self.status_for_pins = self.status_in
            pins = self.pin_check()
            if pins.get("no_door"):
                return EXIT_UNTIL, f"RUN: ok until=pins -- pins NO DOOR ANSWERED: {pins.get('why')}"
            return EXIT_UNTIL, (f"RUN: ok until=pins -- pins {(pins.get('result') or {}).get('state')} "
                                f"drift={(pins.get('result') or {}).get('drift')}" if pins["ok"]
                                else f"RUN: ok until=pins -- pin check failed: {pins.get('why')}")
        self.suites()
        self.take()
        self.status()
        self.status_for_pins = self.status_new
        pins = self.pin_check()
        table_dir = self.compute(pins["path"]) if pins["ok"] else None
        if table_dir is not None:
            self.labels(table_dir)
        self.publish_plan(table_dir, pins.get("result") if table_dir is not None else None)
        return self.conclude(pins, table_dir, self.labels_suffix())

    def conclude(self, pins: dict, table_dir: Path | None, suffix: str = "") -> tuple[int, str]:
        """The final line once the plan is printed: a pin check no door answered, a withheld table, or ok."""
        if pins.get("no_door"):
            fid = self.post_no_door(pins, "is publishable")
            return EXIT_NO_DOOR, (f"RUN: PARTIAL pins no door answered -- {pins.get('why')}; snapshot "
                                  f"{self.manifest_sha} publishable, table withheld; "
                                  + (f"finding {fid} posted" if fid else "finding NOT posted (printed above)"))
        if table_dir is None:
            why = pins.get("why") if not pins["ok"] else self.report.get("table_error")
            return EXIT_TABLE, (f"RUN: PARTIAL table -- {why}; snapshot {self.manifest_sha} publishable, "
                                "table withheld" + suffix)
        return EXIT_OK, (f"RUN: ok {self.date} snapshot manifest={self.manifest_sha} pins=\""
                         f"{pins['result'].get('state')}\" drift={pins['result'].get('drift')} -- publish plan and "
                         f"gates printed; run.json at {self.scratch / 'run.json'}" + suffix)

    def post_no_door(self, pins: dict, snapshot_is: str) -> str | None:
        """The finding for a pin check no door answered; its id, or None (then it is printed)."""
        title = (f"Horizon weekly run {self.date}: no door answered the pin check, so this week's table is "
                 f"withheld (snapshot {self.manifest_sha[:12]} {snapshot_is})")
        body = (f"EVIDENCE: pins.ratified --live at qontinui/qontinui-factory-evals {self.commit} sent its reads to "
                f"{self.report['coord']}/mcp under the owner tenant {self.tenant}'s bearer and none was answered: "
                f"{pins.get('why')}\nMETHOD: python3 -I weekly/run.py ... --until pins re-runs the owner "
                f"resolution and the pin check alone.\nWHAT TO DO: restore the door, then re-run the pin check "
                f"and horizon.compute on snapshot {self.date} and publish its table. A table must not be "
                f"published with a pin state no door read.")
        return self.post_finding(title, body, {}, extra_keys=[f"plan:{PLAN}", "weekly-run:pins-no-door"])

    # --- --resume -----------------------------------------------------------------------------------------------

    def execute_resume(self) -> tuple[int, str]:
        """Resume an interrupted run on its own scratch dir: no suite and no take; every reused artifact re-checked."""
        st = self.resume_state
        artifacts: dict[str, str] = {}
        self.report["resume"] = {"artifacts": artifacts, "path": None, "notes": list(st.notes)}
        # 0. Restore the run's state: its date (not today's), R from the sidecar, STATUS.md re-checked at R.
        self.date = self.report["date"] = st.date
        self.ref = self.report["dev_notes_ref"] = st.pin["sha"]
        self.status_in = st.status_md
        blob = self.run("hash-status", ["git", "-C", str(self.dev_notes), "hash-object", "--no-filters",
                                        str(self.status_in)], capture=True)
        at_ref = self.run("blob-at-r", ["git", "-C", str(self.dev_notes), "rev-parse", f"{self.ref}:{STATUS_REL}"],
                          capture=True)
        self.status_blob = str(blob.stdout).strip()
        if blob.returncode != 0 or self.status_blob != str(at_ref.stdout).strip() or self.status_blob != st.pin["blob"]:
            raise Stop(EXIT_DEV_NOTES, f"RUN: STOPPED dev-notes the scratch STATUS.md does not hash to its blob at R "
                                       f"{self.ref} (nor to the blob its .pin sidecar names); start a fresh scratch")
        self.read_status_lines()
        artifacts["STATUS.md"] = "verified"
        self.log(f"run: resume {self.date}: R={self.ref} (from STATUS.md.pin); STATUS.md blob {self.status_blob}")
        # 1. P must be the commit the snapshot was taken at.
        self.check_evals()
        taken_at = (st.manifest.get("procedure") or {}).get("commit") if isinstance(st.manifest, dict) else None
        if self.commit != taken_at:
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED --resume: the evaluator HEAD {self.commit} is not the snapshot's "
                                     f"procedure.commit {taken_at}; resume from a clean E checkout at that commit")
        self.snap_dir, self.manifest_path, self.manifest_sha = st.snap_dir, st.manifest_path, st.manifest_sha
        # 2. Already published? A fresh fetch of D decides.
        f = self.run("fetch-dev-notes", ["git", "-C", str(self.dev_notes), "fetch", "origin", "main"])
        r = self.run("resolve-fresh", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "sha",
                                       "refs/remotes/origin/main"], capture=True)
        fresh = str(r.stdout).strip().splitlines()[-1:] if f.returncode == 0 and r.returncode == 0 else []
        if not fresh or not HEX40.match(fresh[0]):
            raise Stop(EXIT_DEV_NOTES, "RUN: STOPPED dev-notes the fetch or refs/remotes/origin/main failed; whether "
                                       "the snapshot is already published is unknown",
                       self.tail(r if f.returncode == 0 else f))
        fresh_ref = fresh[0]
        self.report["resume"]["fresh_ref"] = fresh_ref
        snap_rel = f"{SNAP_REL}/{self.date}/manifest.json"
        local_blob = self.blob_of(self.manifest_path)
        if local_blob is None:
            raise Stop(EXIT_DEV_NOTES, f"RUN: STOPPED dev-notes UNKNOWN -- git hash-object of the scratch manifest "
                                       f"{self.manifest_path} failed, so whether snapshot {self.date} is already "
                                       "published is unknown; nothing printed to publish")
        published_blob = self.blob_at(fresh_ref, snap_rel)
        if published_blob == local_blob:
            return self.resume_published(fresh_ref, artifacts)
        if published_blob is not None:
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED --resume: origin/main {fresh_ref} already holds a DIFFERENT "
                                     f"{snap_rel} (blob {published_blob}; this scratch's is {local_blob}): another "
                                     "run published this date's snapshot, and this one could only CONFLICT; "
                                     "nothing to publish from this scratch")
        self.report["resume"]["path"] = "unpublished"
        # 3. The snapshot, re-checked offline; STATUS.new.md reused only when it is what status writes.
        self.status("STATUS.resume-check.md")
        check = self.status_new
        new = self.scratch / "STATUS.new.md"
        if st.status_new is not None and resume.same_but_chain(new, check):
            artifacts["STATUS.new.md"] = "reused"
        else:
            shutil.copyfile(check, new)
            artifacts["STATUS.new.md"] = "recomputed"
        self.status_new = new
        artifacts["snapshot"] = "verified"
        self.log(f"run: resume: snapshot {self.manifest_sha} re-checked by status; STATUS.new.md "
                 f"{artifacts['STATUS.new.md']}")
        pins, table_dir, compute_word = self.resume_table(st, artifacts)
        if table_dir is not None:
            self.labels(table_dir)
        self.publish_plan(table_dir, pins.get("result") if table_dir is not None else None)
        artifacts["publish"] = "rebuilt"
        return self.conclude(pins, table_dir,
                             self.labels_suffix() + f"; resumed (take skipped; compute {compute_word})")

    def blob_at(self, ref: str, rel: str) -> str | None:
        p = subprocess.run(["git", "-C", str(self.dev_notes), "rev-parse", "--verify", "-q", f"{ref}:{rel}"],
                           capture_output=True, text=True, env=git_env(dict(os.environ)), check=False)
        return p.stdout.strip() if p.returncode == 0 and HEX40.match(p.stdout.strip()) else None

    def blob_of(self, path: Path) -> str | None:
        p = subprocess.run(["git", "-C", str(self.dev_notes), "hash-object", "--no-filters", str(path)],
                           capture_output=True, text=True, env=git_env(dict(os.environ)), check=False)
        return p.stdout.strip() if p.returncode == 0 and HEX40.match(p.stdout.strip()) else None

    def resume_table(self, st, artifacts: dict[str, str]) -> tuple[dict, Path | None, str]:
        """Steps 4-5: pins.json reused when its door answered (no coord read), else the pin check; then the table
        recomputed into tables/<date>.resume and kept, compared or adopted. Returns (pins, table dir, compute word)."""
        self.status_for_pins = self.status_new
        if st.pins_answered:
            result = st.pins
            self.report["pins"] = {"state": result.get("state"), "drift": result.get("drift"),
                                   "door_answered": True, "door_reason": result["door"].get("reason"),
                                   "sha256": resume.sha256_file(st.pins_path)}
            pins = {"ok": True, "path": st.pins_path, "result": result}
            artifacts["pins.json"] = "reused"
            self.log(f"run: resume: pins.json reused (door answered): {result.get('state')} drift={result.get('drift')}")
        else:
            self.resolve_owner()
            pins = self.pin_check()
            artifacts["pins.json"] = "recomputed"
        if not pins["ok"]:
            return pins, None, "not run"
        shutil.rmtree(self.scratch / "ledger", ignore_errors=True)
        artifacts["ledger"] = "rebuilt"
        final = self.scratch / "tables" / self.date
        fresh_dir = final.with_name(self.date + ".resume")
        shutil.rmtree(fresh_dir, ignore_errors=True)
        made = self.compute(pins["path"], fresh_dir)
        if made is None:
            return pins, None, "failed"
        state = resume.table_state(final, pins["path"])
        self.report["resume"]["table_found"] = state
        if state == "complete":
            differs = resume.compare_tables(final, made)
            if differs is not None:
                self.report["table_error"] = f"resume table differs ({differs})"
                self.log(f"run: resume: the scratch table and the recomputed one differ in {differs}; both kept "
                         f"({final}, {made})")
                artifacts["table"] = "differs"
                return pins, None, "differs"
            shutil.rmtree(made)
            artifacts["table"] = "verified"
            return pins, final, "verified"
        shutil.rmtree(final, ignore_errors=True)
        made.rename(final)
        artifacts["table"] = "rebuilt"
        return pins, final, "ran"

    def resume_published(self, fresh_ref: str, artifacts: dict[str, str]) -> tuple[int, str]:
        """The snapshot's manifest is at origin/main: verify it there, then the gate pair alone, or a table-only plan
        when its table never landed."""
        self.snapshot_published = True
        v = self.run("verify", [self.py, "-I", str(self.evals / "weekly/snapshot.py"), "verify", "--root",
                                str(self.dev_notes), "--date", self.date, "--ref", fresh_ref, "--pinned-read",
                                str(self.pinned_read), "--evals-root", str(self.evals)])
        if v.returncode != 0:
            raise Stop(EXIT_RESUME_VERIFY, f"RUN: UNKNOWN resume verify -- snapshot {self.date} is at origin/main "
                                           f"{fresh_ref} but snapshot.py verify exited {v.returncode}; nothing to "
                                           "publish, read its log", self.tail(v))
        artifacts["snapshot"] = "verified"
        if self.blob_at(fresh_ref, f"{TABLE_REL}/{self.date}/table.json") is not None:
            self.report["resume"]["path"] = "already_published"
            self.gate_plan()
            return EXIT_OK, (f"RUN: ok {self.date} resumed: already published -- snapshot manifest={self.manifest_sha} "
                             f"and its table are at origin/main {fresh_ref}; gates printed (check coord_gate_list "
                             f"first); run.json at {self.scratch / 'run.json'}")
        # The snapshot landed and its table did not: the table, then a table-only plan on the fresh tip.
        self.report["resume"]["path"] = "table_only"
        published = self.scratch / "STATUS.published.md"
        c = self.run("read-status-fresh", ["bash", str(self.pinned_read), "--root", str(self.dev_notes), "cat",
                                           fresh_ref, STATUS_REL, "--save", str(published)])
        blob = self.blob_of(published) if c.returncode == 0 and published.is_file() else None
        if blob is None or blob != self.blob_at(fresh_ref, STATUS_REL):
            raise Stop(EXIT_DEV_NOTES, f"RUN: STOPPED dev-notes {STATUS_REL} could not be read at origin/main "
                                       f"{fresh_ref}; the table-only plan needs its blob", self.tail(c))
        self.status_new = self.status_in = published
        week_lines = self.snapshot_lines  # the week is the count at R, as the interrupted run counted it
        self.read_status_lines()
        self.snapshot_lines = week_lines
        artifacts["STATUS.md"] = "recomputed"
        pins, table_dir, compute_word = self.resume_table(self.resume_state, artifacts)
        if table_dir is None:
            self.gate_plan()
            if pins.get("no_door"):
                fid = self.post_no_door(pins, "is already published")
                return EXIT_NO_DOOR, (f"RUN: PARTIAL pins no door answered -- {pins.get('why')}; snapshot "
                                      f"{self.manifest_sha} already published, its table withheld; "
                                      + (f"finding {fid} posted" if fid else "finding NOT posted (printed above)"))
            why = pins.get("why") if not pins["ok"] else self.report.get("table_error")
            return EXIT_TABLE, (f"RUN: PARTIAL table -- {why}; snapshot {self.manifest_sha} already published, "
                                "table withheld")
        self.status_blob = blob
        self.labels(table_dir)
        self.publish_plan(table_dir, pins["result"], snapshot=False)
        artifacts["publish"] = "rebuilt"
        return EXIT_OK, (f"RUN: ok {self.date} table-only publish plan and gates printed -- snapshot "
                         f"manifest={self.manifest_sha} is at origin/main {fresh_ref}, its table is not; pins=\""
                         f"{pins['result'].get('state')}\" drift={pins['result'].get('drift')}; run.json at "
                         f"{self.scratch / 'run.json'}{self.labels_suffix()}; resumed (take skipped; compute "
                         f"{compute_word})")

    def salvage(self) -> str:
        """After an internal fault: the snapshot part of the publish plan, when that is sound, as a suffix for the
        final line. Sound only once take succeeded and status wrote STATUS.new.md (its chain checked) and no plan was
        recorded yet: the plan is then printed with the table withheld, as exit 10 prints it. A fault after a plan
        was recorded keeps that plan; one before status leaves nothing to publish."""
        if self.report.get("publish") is not None:
            return "; the publish plan printed above was recorded before the fault"
        if getattr(self, "snapshot_published", False):
            return "; the snapshot is already at origin/main, so nothing to publish for it"
        if getattr(self, "manifest_sha", None) is None or not getattr(self, "status_new", Path("")).is_file():
            return "; nothing to publish"
        try:
            self.publish_plan(None, None)
        except Exception as exc:  # noqa: BLE001 - the fault being reported is the first one
            self.report["publish"] = None
            return (f"; the snapshot's publish plan could not be written either ({type(exc).__name__}): "
                    "nothing to publish")
        return (f"; snapshot {self.manifest_sha} publishable, table withheld -- its publish plan is printed above")

    def drop_credential(self) -> None:
        """Remove CTC_TMP (it holds bearer.hdr) and forget the token. Idempotent; runs on every exit path."""
        if self.ctc_tmp is not None:
            shutil.rmtree(self.ctc_tmp, ignore_errors=True)
        self._token = None

    def finish(self, code: int, line: str) -> int:
        self.report["outcome"] = {"exit": code, "line": line.splitlines()[0]}
        pidfile = self.scratch / resume.PIDFILE
        if (resume.read_pidfile(pidfile) or {}).get("pid") == os.getpid():
            pidfile.unlink(missing_ok=True)
        try:
            if self.scratch.is_dir():
                (self.scratch / "run.json").write_text(
                    self.scrub(json.dumps(self.report, indent=1, sort_keys=True)) + "\n", encoding="utf-8")
        finally:
            self.drop_credential()
        print(line, flush=True)
        return code


def _quote(s: str) -> str:
    return shlex.quote(s)


def parse(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dev-notes", required=True, help="a qontinui-dev-notes checkout (fetched here, never pulled)")
    ap.add_argument("--ccfg", required=True, help="a qontinui-claude-config checkout (its scripts/lib are used in place)")
    ap.add_argument("--scratch", required=True, help="an empty or absent output directory")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD; default the UTC date now (take refuses any other)")
    ap.add_argument("--phase", type=int, default=4, choices=(4,))
    ap.add_argument("--coord", default=None, help=f"coord base (default {DEFAULT_COORD})")
    ap.add_argument("--api", default=DEFAULT_API, help="the qontinui-web api take reads the plan library through, "
                    f"https://host[:port] only (default {DEFAULT_API}); handed to take as PLAN_LIBRARY_API_URL")
    ap.add_argument("--week", type=int, default=None, help="this run's week n (default: snapshot lines at R)")
    ap.add_argument("--work-unit-id", default=None,
                    help=f"this plan's coord work unit, named in the printed gates (default {PLAN_WORK_UNIT_ID})")
    ap.add_argument("--finding-tenant", default=None, help="the tenant to post a stop finding under when the owner "
                    "is not proven (default $QONTINUI_TENANT_ID, else the device's sole binding)")
    ap.add_argument("--until", choices=("owner", "pins"), default=None,
                    help="stop after the owner resolution, or after the pin check (no suite, no take)")
    ap.add_argument("--owed-timeout", type=float, default=OWED_TIMEOUT_SECS,
                    help=f"seconds labels.owed may run before it is killed (default {OWED_TIMEOUT_SECS}); a timeout "
                    "is reported as the labels' error, never the run's")
    ap.add_argument("--touch-timeout", type=float, default=TOUCH_TIMEOUT_SECS,
                    help=f"seconds labels.touch may run before it is killed (default {TOUCH_TIMEOUT_SECS}); a timeout "
                    "is reported as the labels' error, never the run's")
    ap.add_argument("--resume", action="store_true",
                    help="resume an interrupted run on its own --scratch: reuse its snapshot, re-check every "
                    "artifact, re-emit the publish plan (no suite, no take)")
    return ap.parse_args(argv)


class Terminated(BaseException):
    """SIGTERM, raised in the main thread so every `finally` runs (CTC_TMP, which holds the bearer, is removed)."""


def _raise_terminated(signum, frame):  # noqa: ARG001 - the signal handler's signature
    raise Terminated()


def validate(run: Run, args: argparse.Namespace) -> None:
    """Usage: every refusal is a Stop(EXIT_REFUSED). The only place a ValueError means usage."""
    try:
        run.report["coord"] = coord_base(args.coord or DEFAULT_COORD)
    except ValueError as exc:
        raise Stop(EXIT_REFUSED, f"RUN: REFUSED {exc}") from None
    if (why := api_base_problem(args.api)) is not None:
        raise Stop(EXIT_REFUSED, f"RUN: REFUSED --api {why}")
    run.report["plan_library_api"] = args.api.rstrip("/")
    if args.date and not DATE.match(args.date):
        raise Stop(EXIT_REFUSED, f"RUN: REFUSED --date {args.date!r} is not YYYY-MM-DD")
    for u in (args.finding_tenant, args.work_unit_id):
        if u is not None and not UUID.match(u):
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED {u!r} is not a lowercase uuid")
    for path, what in ((run.ctc_lib, "coord-tenant-credential.sh"), (run.pinned_read, "pinned-read.sh")):
        if not path.is_file():
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED --ccfg has no scripts/lib/{what}")
    if args.resume:
        if args.until is not None:
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED --resume and --until {args.until} do not go together: a probe "
                                     "takes no snapshot to resume")
        state = resume.inspect(run.scratch, args.date)
        if state.problem is not None:
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED --resume: {state.problem}")
        live, judged = resume.live_owner(run.scratch / resume.PIDFILE)
        if live is not None:
            raise Stop(EXIT_REFUSED, f"RUN: REFUSED --resume: {live}")
        run.resume_state = state
    elif run.scratch.exists() and (not run.scratch.is_dir() or any(run.scratch.iterdir())):
        raise Stop(EXIT_REFUSED, f"RUN: REFUSED --scratch {run.scratch} is not an empty or absent directory")
    run.scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        resume.claim_pidfile(run.scratch / resume.PIDFILE, judged if args.resume else None)
    except FileExistsError:
        raise Stop(EXIT_REFUSED, f"RUN: REFUSED --scratch {run.scratch}: another run claimed its run.pid first "
                                 "(two resumes raced); let that one finish") from None


def _ignore_signals() -> None:
    """From here on SIGTERM and SIGINT are ignored, so the cleanup that writes the RUN line always finishes."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse(argv)
    except SystemExit as exc:
        print(f"RUN: REFUSED usage", flush=True)
        return EXIT_REFUSED if exc.code else EXIT_OK
    run = Run(args)
    previous = signal.signal(signal.SIGTERM, _raise_terminated)
    previous_int = signal.getsignal(signal.SIGINT)
    try:
        try:
            validate(run, args)
            code, line = run.execute()
        except Stop as stop:
            code, line = stop.code, stop.line
            if stop.detail:
                print(run.scrub(stop.detail), flush=True)
        except (KeyboardInterrupt, Terminated) as exc:
            what = "SIGTERM" if isinstance(exc, Terminated) else "SIGINT"
            code, line = EXIT_UNKNOWN, f"RUN: UNKNOWN interrupted by {what}; nothing to publish"
        except Exception as exc:  # noqa: BLE001 - every exit path states its outcome
            _ignore_signals()  # salvage and finish run to their RUN line; a second signal cannot cut them short
            detail = run.scrub("".join(traceback.format_exception(exc)))
            print(detail, file=sys.stderr)
            code, line = EXIT_UNKNOWN, (f"RUN: UNKNOWN internal fault {type(exc).__name__}: "
                                        f"{run.scrub(str(exc))[:300]}{run.salvage()}")
        _ignore_signals()
        return run.finish(code, line)
    finally:
        run.drop_credential()
        signal.signal(signal.SIGTERM, previous)
        signal.signal(signal.SIGINT, previous_int)

if __name__ == "__main__":
    sys.exit(main())
