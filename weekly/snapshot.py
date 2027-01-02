#!/usr/bin/env python3
"""Horizon snapshot ledger: take one snapshot, chain it into STATUS.md, verify it.

Plan 2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve,
Phases 1, 3b and 4. This is the procedure Phase 4's weekly run runs: the evaluator
repo's `weekly/run.py` (Phase 3) drives it, and it lives here, in
qontinui/qontinui-factory-evals at weekly/snapshot.py, since plan Phase 3b moved it
out of qontinui-dev-notes (ledgers/horizon/snapshot.py there took the
horizon-snapshot/8 snapshots, and no longer lives there). Its two offline suites
are tests/snapshot_fixes.py and tests/snapshot_ledger.py beside it, which
`python -m pytest` runs through tests/test_snapshot_suites.py. It needs Python
3.11 or later with its standard library, and the `gzip` binary, which take
compresses with. take, status once STATUS.md holds a snapshot line, and verify
also need bash, git, and the qontinui-claude-config checkout beside the
qontinui-dev-notes one, whose scripts/lib/pinned-read.sh reads every file off a
ref.

    take    read every source and write <out>/<source>.jsonl.gz (gzip -n) + manifest.json
    status  check the snapshot's files against its manifest, then add its line to
            STATUS.md and rewrite the chain line
    verify  re-read a PUBLISHED snapshot off a ref and check it (the Phase 1 gate)
    redact  rewrite the newest published snapshot with its e-mail addresses replaced
    scan    whether qontinui-dev-notes' personal data scan passes files to be published

    python3 -I E/weekly/snapshot.py take   --out <dir>/<date> --date <date> --phase <1|4>
                                  --procedure-commit <40-hex> --evals-root <E>
                                  (--first --tenant <uuid> | --prev-dir <dir>
                                   | --prev-root <dev-notes> [--prev-ref <ref>])
                                  [--rules-root <dev-notes>] [--rules-ref <ref>]
    python3 -I E/weekly/snapshot.py status --status-in <STATUS.md | new> --status-out <file> --snapshot-dir <dir>/<date>
                                  [--root <qontinui-dev-notes checkout> [--ref <ref>]] [--replaces <sha256|none> [--new-chain]]
    python3 -I E/weekly/snapshot.py verify --root <qontinui-dev-notes checkout> --date <date> [--ref <ref>]
                                  [--evals-root <E>]
    python3 -I E/weekly/snapshot.py redact --root <qontinui-dev-notes checkout> [--ref <ref>] --date <date> --out <dir>/<date>
                                  --status-in <STATUS.md at the ref> --status-out <file> --procedure-commit <40-hex>
                                  --evals-root <E> [--rules-ref <ref>]
    python3 -I E/weekly/snapshot.py scan   --root <qontinui-dev-notes checkout> [--ref <ref>] --file <path>=<source> ...

    (E is a qontinui-factory-evals checkout. --prev-ref and --ref default to
    refs/remotes/origin/main. status needs --root with new, which stands for a ref that
    holds no STATUS.md, and once STATUS.md names a snapshot. --rules-root and --rules-ref
    default to --prev-root and --prev-ref; take needs --rules-root without --prev-root.)

Procedure provenance. take refuses to read anything unless --procedure-commit is a
40-hex commit, --evals-root is a qontinui-factory-evals checkout whose HEAD is that
commit with no change to a tracked file, and the running file's bytes are
weekly/snapshot.py at that commit (read through pinned-read.sh). The manifest records
procedure {repo: qontinui/qontinui-factory-evals, commit, path: weekly/snapshot.py,
sha256}, and verify re-reads weekly/snapshot.py at that commit from --evals-root (a
checkout holding the commit: a public repository, so any clone fetched past it) and
compares its sha256: without --evals-root that check is UNREADABLE. A
horizon-snapshot/8 snapshot, taken before the move, verifies as it did: its procedure
is ledgers/horizon/snapshot.py read off qontinui-dev-notes at the commit that last
added or modified its manifest. A horizon-snapshot/9 snapshot was taken here too, with
an unpaged queue read (see queue below); its procedure is read the same way as a
later one. A horizon-snapshot/10 snapshot reads the same sources the same way as this
schema's and was not redacted at take. take chains onto any of the four schemas, status
writes and accepts horizon-snapshot/11 only, and verify judges all four.

Redaction. The rows are published in qontinui-dev-notes, whose personal data scan
(scripts/personal-data-scan.py and its allowlist) refuses an e-mail address that is not on
a reserved domain and not on the allowlist, and what coord serves can quote one. So take
reads that script and its allowlist at one commit of --rules-root, before any other read,
and stops without them, or when --prev-root is given and --prev-ref's history does not hold
that commit: verify refuses rules the published history never held. Without --prev-root take
has no such history to look in, and verify alone checks it. It runs the script in a child
process that is given no credential, and replaces each string the script refuses, object names too, before a row is
serialised: each address by [EMAIL-<n>], numbered within the string; when the string is
still refused, every address in it, allowed ones too; when it still is, the whole string by
[REDACTED-STRING]. Every hash and count describes the redacted bytes, a tip's body_sha256
and the work-units walks' slug digests among them, so no digest of an address is published.
Each file written is then scanned: one still refused, or not read whole by the scanner, is
not kept and its source is UNKNOWN, and a manifest still refused is not written. A snapshot
in which two units' slugs redact to one is UNKNOWN, its work-units entry unchanged. The manifest's `redaction` records the commit, the two files' sha256 and how many
strings of each file changed and were withheld. verify requires the field from
horizon-snapshot/11 and that commit in --ref's history (rules no published ref ever held are not
qontinui-dev-notes' rules), reads the same rules there off --root, scans every file, and redacts coord's body of each sampled tip by them before comparing it.
redact applies the same procedure to a snapshot published before take did (it must be the
newest, so no later prev names its hash). It keeps what the manifest says of the take, its
schema included, and adds redaction.procedure (the procedure that rewrote it) and
redaction.seed_manifest_sha256 (the manifest's hash before), which horizon/compute.py seeds
its intervals from, so the published table still reproduces but for its provenance, which names
the manifest and the chain by hash. redact rewrites the snapshot's own STATUS line and no other:
the table:, owed: and touch: lines still name the old hash, and updating them, with the files
they describe, is the caller's.

The snapshot directory is named by its date, and take refuses an --out whose last
component is not --date: status writes the STATUS line from the manifest's date
and refuses a directory named otherwise, and verify checks the manifest's date
against --date, so the line, the directory and the manifest always agree. The
date is the UTC date the take starts, and later than the previous snapshot's:
take refuses any other, status refuses a line not dated later than the last one,
and verify checks that the snapshot lines run forward in time.

Weekly run (Phase 4; weekly/run.py runs these lines). D is a qontinui-dev-notes
checkout, C the qontinui-claude-config beside it, and E the qontinui-factory-evals
checkout whose weekly/snapshot.py runs, at the commit P the run names, with no change
to a tracked file (take checks all three). Work in a scratch directory, never in D's
working tree, and never pull or rebase D. <date>
is the UTC date the run starts. Run it in one bash, which first defines gitr: every
git the run starts on D (its fetches, pinned-read.sh's reads, the hashes and
plumbing-push.sh's, and the one on E that names P) runs through gitr, under the environment snapshot.py's own reads
run under (git_read_env, below): no variable that points git at another repository,
none of the GIT_CONFIG_* variables that give git configuration through the environment
(an inherited url.<x>.insteadOf would send the fetch, every read and the push to another
repository) except the credential.* pairs of GIT_CONFIG_COUNT, which gitr keeps,
renumbered (gh auth setup-git delivers the GitHub credential helper that way on this
fleet, and the fetch and the push need it), replace refs off, no graft file (/dev/null
is no directory, so /dev/null/grafts cannot exist) and no other list of shallow commits.
Without replace refs off, a replace ref in D would make the week read, hash and push on
another commit's tree than the one R names, with every --based-on matching. gitr reads
the count and the pairs from the exported environment only, as git does, and more
strictly than git: a count it does not read as plain decimal digits (leading zeros
allowed; a trailing newline, which gitr keeps by reading the count with a trailing ".",
is refused, as git refuses it; the pattern lists the ten digits, as a range such as 0-9
can match other scripts' digits in a UTF-8 locale) keeps no pair, a pair whose value is
unset is not kept, and the key's "credential." is matched in ASCII, whatever the locale.
What it does not read keeps no credential, which can make the fetch or the push fail to
authenticate, and never sends them elsewhere. The caller's own configuration is trusted,
not checked: HOME and XDG_CONFIG_HOME choose the ~/.gitconfig git reads, and the
variables that choose git's programs or its transport (GIT_EXEC_PATH, GIT_SSH_COMMAND,
GIT_PROXY_COMMAND, GIT_SSL_NO_VERIFY, a proxy) could send the fetch and the push
elsewhere as a url rewrite could; they are the caller's, as for any git it runs. In this
file's source each long command is continued with a backslash at the line's end; Python
joins those lines, so the module's __doc__ holds each command on one line, which bash
runs the same. A fetch that fails stops the run: a stale R would read and push on
an old tip.

    gitr() { local i n=0 j=0 c k v; local -a keep=() drop=(); c=$(printenv GIT_CONFIG_COUNT && echo .) || c=; c=${c%?.}; \
        case "$c" in ""|*[!0123456789]*) c= ;; *) while [ "${c#0}" != "$c" ]; do c=${c#0}; done ;; esac; \
        case "$c" in "") ;; ?????*) n=1000 ;; *) n=$((c > 1000 ? 1000 : c)) ;; esac; \
        for ((i = 0; i < n; i++)); do k=$(printenv "GIT_CONFIG_KEY_$i") || continue; \
        v=$(printenv "GIT_CONFIG_VALUE_$i") || continue; case "$k" in \
        [Cc][Rr][Ee][Dd][Ee][Nn][Tt][Ii][Aa][Ll].*) keep+=("GIT_CONFIG_KEY_$j=$k" "GIT_CONFIG_VALUE_$j=$v"); \
        j=$((j + 1)) ;; esac; done; [ "$j" -eq 0 ] || keep+=("GIT_CONFIG_COUNT=$j"); \
        for k in $(compgen -e); do case "$k" in GIT_CONFIG_KEY_*|GIT_CONFIG_VALUE_*) drop+=(-u "$k") ;; esac; done; \
        env -u GIT_DIR -u GIT_WORK_TREE -u GIT_COMMON_DIR -u GIT_NAMESPACE -u GIT_OBJECT_DIRECTORY \
        -u GIT_ALTERNATE_OBJECT_DIRECTORIES -u GIT_INDEX_FILE -u GIT_GLOB_PATHSPECS -u GIT_NOGLOB_PATHSPECS \
        -u GIT_ICASE_PATHSPECS -u GIT_LITERAL_PATHSPECS -u GIT_SHALLOW_FILE -u GIT_CONFIG_PARAMETERS \
        -u GIT_CONFIG_COUNT -u GIT_CONFIG_GLOBAL -u GIT_CONFIG_SYSTEM -u GIT_CONFIG \
        "${drop[@]}" GIT_NO_REPLACE_OBJECTS=1 GIT_GRAFT_FILE=/dev/null/grafts "${keep[@]}" "$@"; }
    gitr git -C D fetch origin main || exit 4
    R=$(gitr bash C/scripts/lib/pinned-read.sh --root D sha refs/remotes/origin/main)
    P=$(gitr git -C E rev-parse --verify "HEAD^{commit}")
    gitr bash C/scripts/lib/pinned-read.sh --root D cat "$R" ledgers/horizon/STATUS.md --save STATUS.md
    SNAPTEST_PINNED_READ=C/scripts/lib/pinned-read.sh SNAPTEST_KEEP=suite-fixture \
        python3 -I E/tests/snapshot_fixes.py E/weekly/snapshot.py
    SNAPTEST_PINNED_READ=C/scripts/lib/pinned-read.sh \
        python3 -I E/tests/snapshot_ledger.py E/weekly/snapshot.py suite-fixture/2026-12-07
    python3 -I E/weekly/snapshot.py take --out snapshots/<date> --date <date> --phase 4 --prev-root D --prev-ref "$R" \
        --procedure-commit "$P" --evals-root E
    python3 -I E/weekly/snapshot.py status --status-in STATUS.md --status-out STATUS.new.md \
        --snapshot-dir snapshots/<date> --root D --ref "$R"
    gitr bash C/scripts/plumbing-push.sh --root D --branch main --message-file <msg> \
        --put ledgers/horizon/STATUS.md=STATUS.new.md \
        --based-on ledgers/horizon/STATUS.md=$(gitr git -C D hash-object --no-filters --stdin < STATUS.md) \
        --put ledgers/horizon/snapshots/<date>/<f>=snapshots/<date>/<f> \
        --based-on ledgers/horizon/snapshots/<date>/<f>=new  (manifest.json and each file it names)
    gitr git -C D fetch origin main && python3 -I E/weekly/snapshot.py verify --root D --date <date> --evals-root E

The two suites are the procedure's offline regression checks, run on the very file
take runs. Each exits 0 when every check passes, and a nonzero exit from either stops
the run before take. They find pinned-read.sh through SNAPTEST_PINNED_READ because the
scratch directory is not under the workspace, and snapshot_ledger.py runs against the
snapshot snapshot_fixes.py keeps.

The week reads at one commit, R, resolved once right after the fetch: every file it
reads, take's previous snapshot and status's chain. Nothing after that line names
refs/remotes/origin/main, which any fetch of D moves (plumbing-push.sh fetches origin's
main into D on every run, a peer's included). The push puts STATUS.md, which takes as
its --based-on the blob id of the bytes the week read (hashed raw, as plumbing-push.sh
hashes what it puts), and the snapshot's files, each new. It puts no procedure and no
suite into D: the procedure is E's at P, which the manifest names. Onto a tip where
STATUS.md moved after R, the push is refused (exit 7, CONFLICT, nothing pushed), so no
line another phase added to STATUS.md is dropped. After an exit 7, fetch again (gitr git
-C D fetch origin main); then a snapshot that starts a chain (a first snapshot, or a new
chain's) checks one thing before any branch below: when the newest snapshot line of
STATUS.md at the fresh tip is not the one the week's first R named, a peer published a
snapshot after the first R, so stop as below, whatever else the exit 7 names.
Otherwise, when only STATUS.md moved: resolve R again at that fetch, read STATUS.md at
it, run status again on that copy with --ref at the new R, and push with that copy's
blob. status refusing that copy with "manifest prev ... does not equal the last STATUS
snapshot ...", "STATUS already has a snapshot line for <date>" or "--replaces ... is not
the last STATUS snapshot ..." (a snapshot that starts a chain: a first snapshot, or a
new chain's), or a CONFLICT on a file of the week's own snapshot directory: a peer
published a snapshot after R. Stop, publish nothing of this week, and take the next
snapshot from a fresh fetch on a later date. A refusal that names a read answering
UNKNOWN asks status to be run again once the read answers. Any other refusal, a chain
manifest absent at the ref included (MISSING_AT_REF is an answer), is a defect of the
run: stop, and read its message. verify reads weekly/snapshot.py at the commit P the
manifest names, so the evaluator repo must hold P: run take only at a commit pushed to
its origin.

First snapshot (Phase 1, or a new chain's): the same, except that take starts the chain,
and status runs on the STATUS.md read at R, with its chain read at R (which keeps any
line another phase wrote first).

    python3 -I E/weekly/snapshot.py take --out snapshots/<date> --date <date> --phase 1 --first --tenant <uuid> \
        --rules-root D --rules-ref "$R" --procedure-commit "$P" --evals-root E
    python3 -I E/weekly/snapshot.py status --status-in STATUS.md --status-out STATUS.new.md \
        --snapshot-dir snapshots/<date> --root D --ref "$R" --replaces none
    gitr bash C/scripts/plumbing-push.sh --root D --branch main --message-file <msg> \
        --put ledgers/horizon/STATUS.md=STATUS.new.md \
        --based-on ledgers/horizon/STATUS.md=$(gitr git -C D hash-object --no-filters --stdin < STATUS.md) \
        --put ledgers/horizon/snapshots/<date>/<f>=snapshots/<date>/<f> \
        --based-on ledgers/horizon/snapshots/<date>/<f>=new  (manifest.json and each file it names)

When R holds no STATUS.md (pinned-read.sh answers MISSING_AT_REF, with type=none),
status runs with `--status-in new` in its place, still with --root D --ref "$R", and the
push gives STATUS.md new. status reads R itself: it refuses new without --root, when R
holds a STATUS.md (new would drop its lines, and a push based on its blob would pass),
when R holds a directory there (MISSING_AT_REF with type=tree: no push can give it new),
and when the read does not answer.

A snapshot that starts a chain (taken with --first, prev null) gives status --replaces: the
manifest= of the newest snapshot line in the STATUS.md read at the week's FIRST R, or none
when that copy held no snapshot line (a first snapshot's --replaces none above). Every rerun
of status, on a copy read at a fresh R after exit 7, gives that same value, never one read
off the fresh R, which would name a peer's snapshot and replace it: status refuses a copy
whose newest snapshot is not the one --replaces names, so a peer's snapshot published after
the first R stops the week rather than being dropped. A chained snapshot gives no --replaces.

A new chain (once a tips gap appears, below): take with --first (and the --phase it runs
under, which the manifest records: take infers no phase from --first), then status on the copy
read at R, with --replaces <the newest snapshot line's manifest=, as above> --new-chain. It
drops the earlier chain's snapshot and chain lines, which the file's history keeps, and keeps
every other line, other phases' included. The new chain's first snapshot must be dated later
than the last of the chain it replaces. A snapshot that starts a chain onto a copy holding
one is refused without --new-chain.

`--prev-root` reads the newest snapshot line of STATUS.md off --prev-ref (R, in the
weekly run) and that snapshot's manifest.json, then walks the chain back to the newest snapshot that
has a tips file and carries that file's ids. Every manifest it reads must hash
to the sha256 its STATUS.md line names, all must name one tenant, and each must be
of a schema this procedure chains onto. status verifies the chain before it adds
a line: each earlier snapshot's manifest, read off --ref in --root, must hash to
its line's manifest= and carry its line's prev=, so the chain line's "verified"
says what it did. STATUS.md is written with "\\n" line ends, and read with one
"\\r" dropped from each line. Trust only plumbing-push's PUSHED line. Its exit 7 (CONFLICT)
names each path that moved after R, and the weekly run above says what each asks (a
snapshot that starts a chain first checks whether STATUS.md's newest snapshot line moved
since the first R, and stops if it did, whatever else moved): STATUS.md (another
phase appends to it), status again on a copy read at a fresh R; a file of the week's
snapshot, or status refusing that copy for its
prev, its date or the chain it would replace (the three messages above), a peer's
snapshot: stop, and take the next one on a later date.

Credential. Every read uses a coord device JWT: $COORD_DEVICE_JWT when it is
unexpired, else ~/.qontinui/coord-device-jwt (re-read whenever the file changes,
and after coord answers 401, so a refresh mid-run is picked up). A token must be
three base64url segments and name a tenant_id and a device. The first token read
pins the run to that pair: a later token naming another tenant or device is
refused, and so is a token that expires within 60 s, so each request after that
reads UNKNOWN instead of reading another tenant's rows. A `--prev-root` /
`--prev-dir` run also refuses a token whose tenant is not the previous
snapshot's, and the first snapshot must name its tenant: `--first` requires
`--tenant <uuid>`, the tenant proven to own qontinui-dev-notes. The token travels
only in an Authorization header. It is never printed and never put on argv.
COORD_HTTP_URL may name another coord, but only as https://host[:port] with no
path, and verify re-reads a snapshot only from the coord it was read from. The edges
source reads qontinui-web's plan library (PLAN_LIBRARY_API_URL, default
https://api.qontinui.io, held to the same https://host[:port] rule) with the same
token, sent only to that host. That api resolves a user from the token's user_id claim
and answers 401 to a token without one, so take checks the claim (never its value) on
sight: a token with none, an api base that may not be used, or a credential the api
refuses makes edges UNKNOWN with that reason, never empty.

Retries and the circuit breaker. A transport fault, 429, 502, 503 or 504 is
retried up to 7 times (about 91 s of backoff) and a 500 once, except a 503 from
/health that names a build: coord's own degraded answer, which is read at once and
counts as an answer, not a failure (read_coord_build). A 401 is sent once
more, with the other token ($COORD_DEVICE_JWT or the file's) when that one is
usable, else with the file read again; a 401 or a 403 that stands is that
request's UNKNOWN, and neither counts against the door. A $COORD_DEVICE_JWT that
coord answered 401 to is passed over for the rest of the run, until the variable
changes, so a refused token costs one retry rather than one per request. When 12 consecutive
requests to one door each fail after their retries, that door's breaker opens:
its reads are UNKNOWN at once for 60 s, then one probe request goes through, and
a probe that succeeds closes the breaker while one that fails opens it for
another 60 s; while it is open only the probe's answer moves it. So a door that
answers a deterministic 503 costs minutes, not the credential's lifetime, and a
burst that ends is recovered: every per-row source re-reads its UNKNOWN rows
once, 10 s after its first pass, with that door's breaker reset first. Each
breaker that opened is in manifest.json requests.breakers.

Source state. Each manifest entry has `state` `ok` (every row and every field
read), `partial` (the file is complete, but some rows or fields are UNKNOWN and
each one says so), or `UNKNOWN` (the population itself is not known: a walk that
did not reconcile, a findings window not read whole, a union missing ids only the
chain carried, a reader that failed, or every row UNKNOWN). A row's own `state`
is `ok`, `UNKNOWN`, or, for a citations or verdicts row, `deleted`: the unit
answered 404 to that read, and its own read coord's not-found body ({"error":
"no work-unit with that slug"}), so it was deleted after the walk served it,
which is a reading and not an UNKNOWN. A 404 with any other body is UNKNOWN: a
misrouted or renamed route answers 404 too. A snapshot is `complete` only
when it is a full run (the manifest's `limit_units` is 0; a `--limit-units` run
is SMOKE); `work-units` reconciled; `citations` and `verdicts` each hold exactly
one row per walked unit, under its slug and with the walked unit's id, with no
UNKNOWN row and at most 25 deleted ones each; at most half of the cited PRs have
no land time as of the take (a card coord could not serve, or a card whose
`merged_at_state` is UNKNOWN or `stale`), with the coord_pr_status breaker closed
when the card reads ended (the land stamps are part of citations); `verification-metrics` is read (the plan files
it with verdicts, so it is core too); at least half of the ten other sources
(tips, interventions, reverts, red-main, intake, slot-hours, h-build and held-rows:
every source plan Phase 1 lists but the core; and queue and edges, which plan Phase 3b
added) are `ok` or `partial`, the plan's S0 stop rule ("fewer than half of the other
snapshot sources readable" stops), kept as the plan words it. Its margin is thinner than
ten suggests: reverts and h-build are UNKNOWN in every snapshot (no served door), so 2 of
the 10 are out before any read fails and at least 5 of the other 8 must read. In a
horizon-snapshot/9 snapshot queue was also UNKNOWN by structure whenever coord's
selected_total (with recheck_total) exceeded the door's 100-row limit, since that read
took no cursor; from horizon-snapshot/10 the queue read walks every page, so it is out
only when a page fails, the walk breaks or coord's selection moves in every walk. queue counts in the denominator all the same; edges holds exactly one row per
walked unit whose status is archived, obsolete or superseded; and tips holds at least 5 distinct ok finding ids and work-units 5
slugs, the pool verify samples. A stamp coord serves
with confidence withheld (`merged_at_state` `uncorroborated`) is counted apart
and makes citations partial: it is not counted as no land time, since coord
serves it, and a lead time computed from one inherits coord's caveat. A card
with no land whose confidence coord marks stale (`merged_at_state` `stale`) is
counted apart too and makes citations partial: its no-land was observed at its
last_verified_at, before coord's freshness TTL, and not at the take. status and
verify recompute every one of these from the manifest's entries and the files,
and each entry's counts from its file: every count its rows determine. They also
check each entry's state against the states its rows and counts force: an UNKNOWN
row makes a source at least partial and every row UNKNOWN makes it UNKNOWN, a
count of UNKNOWN fields (an intervention chain whose history coord cut among them)
makes it partial, a population its record does not show whole (a walk that did not
reconcile, a journal whose count is not its list or whose window or held[] list is
not recorded sound, a union of tip ids not recorded whole, a recorded chain gap, a
PR card whose recorded land state is not the one its fields and citations force)
makes it UNKNOWN, and a source is `ok` exactly when it
records no reason. A source with no file records null counts and hashes, never a
zero, and a manifest holds an entry for each of this procedure's sources and no
other; reverts and h-build, which no served door lets this procedure read, are
always entries with no file. What no row holds (ids that are not uuids, the tips
union's gaps and chain gap, the journal's own counts, the served floor)
and the take's own history (re-read recoveries, every attempt, the breaker) are
recorded and not recounted, and each of them that sets a state is held to it
that way. Every source that is not `ok` is listed in `state_reasons`, and status and verify require that list
to be exactly the reasons the entries, the files and `coord_build` give, so none a take stated (a coord build
that changed during it among them) is dropped and none is added. The manifest's `schema` names this contract:
status and verify refuse a manifest of another schema rather than misjudge it.

Sources, each read by id or by a complete walk, and the door each one uses.
coord's MCP_HTTP_DOORS (crates/coord/src/mcp_http_doors.rs, read at ea728d5646da)
records the route named for work-units, the overview, citations,
verification-metrics, tips and held-rows (GET /coord/agent-findings),
interventions, intake and slot-hours as the twin of the MCP tool named with it,
and the shared_core both halves run. The verdicts read, the alerts read and the
unit-by-slug read have no MCP twin there, so a reader that re-runs these reads
through the MCP tools (Phase 3's weekly/run.py) reads those three over HTTP:

    work-units      GET /coord/agent-work-units  (coord_work_unit_list), order=authored_desc,
                    limit=500, next_cursor passed back verbatim until null (a null
                    after_authored_at is omitted, which continues the NULL-authored_at tail,
                    as the door documents). Each attempt walks twice, between two reads of
                    GET /coord/agent-work-units/overview row_count (coord_work_unit_overview).
                    It reconciles when both walks end without error and serve the same slugs
                    (compared by digest), as many as one of those row_counts; the file holds
                    the second walk. A key that moves mid-walk can skip a unit while an insert
                    keeps the count, and the second walk is what tells. No attempt of three
                    reconciling is UNKNOWN, never partial. A page that carries vet_state_error
                    (coord could not read vet freshness) puts it, as coord sent it, on each of
                    its rows as page_vet_state_error: their vet_state is UNKNOWN, not "never
                    checked", and the source is partial.
    citations       GET /coord/agent-work-units/:slug/citations (coord_work_unit_list_citations)
                    for every unit; a 404 that GET /coord/agent-work-units/:slug confirms with
                    coord's not-found body is a `deleted` row, and more than 25 of them is UNKNOWN (a misrouted door, not
                    deletions). An answer naming another work_unit_id than the walk served under
                    the slug (re-created since) is an UNKNOWN row. An answer carrying
                    merged_degraded_reason keeps it, and makes the source partial: coord's merged
                    predicate ran degraded, so a false `merged` there is UNKNOWN. Each cited PR
                    carries coord_pr_status (POST /mcp) land fields: merged_at is coord's land
                    stamp, scoped by land_stamp, with superseded_land holding a superseded head's
                    land. `merged_at_state` is `reading` where coord vouches for it: a stamp
                    that is this PR's land, or no stamp on an open or draft PR whose card coord
                    verified within its freshness TTL (confidence fresh); `uncorroborated` under
                    land_stamp terminal_uncorroborated, where coord serves the stamp and withholds
                    confidence in it; `stale` for no stamp on an open or draft PR whose card
                    coord marks stale, which coord says must be refreshed before acting on (its
                    no-land was observed at last_verified_at); or UNKNOWN where coord's own
                    contract says merged_at is not a reading: a scope that vouches for a land
                    (terminal, current_head, terminal_uncorroborated) with merged_at null, since
                    coord stamps a land on its merge commit alone; superseded_head, where coord
                    cannot place a land at the current head and says that does not show it did
                    not land; no stamp on a PR coord reports landed (pr_state merged, GitHub's
                    observed state merged, or a citation reading merged: true, which coord's
                    citations read also gives a closed PR with a land close_cause, the dying-land
                    shape); no stamp on a PR carrying patch-id evidence (landed_by_patch_id),
                    which coord records only where a rebase of the branch onto its base yields
                    nothing; no stamp on a closed PR, since coord's own rebase-ff land leaves a
                    delivered PR closed unmerged on GitHub and coord probes for a content land
                    only on a PR GitHub reports open, so it holds "no proof of a content-land",
                    never "disproved"; no stamp on
                    a card coord never verified (confidence unknown, or one it does not document);
                    a card whose pr_state coord does not document (none, or not open, draft, merged
                    or closed); a card rebuilt from events with land_stamp none; a card whose merged_at
                    contradicts its scope; or a land_stamp coord does not document. Every state
                    but `reading` carries `merged_at_state_reason`. status and verify re-derive each card's state from its
                    fields and its PR's citations: a card recorded otherwise (land_misjudged), or two
                    differing copies of one PR's card (copies_differ), make citations UNKNOWN. An UNKNOWN card is re-read once. A branch-only citation (pr_number null)
                    has no card: its coord_pr is `no_pr`, and its repo is still a cited repo.
                    Each card keeps acting_tenant, the tenant coord answered it in, as the answer
                    names it (a read naming a repo is routed to the tenant that owns the repo:
                    source owner_routed). Its gate_side_successor alone is confined to that tenant:
                    coord computes it from the declarations stamped for the tenant it answered in
                    (load_declared_successors_for_tenant), while superseded_by lists the PR's live
                    declarations whatever tenant each was stamped for (load_declared_successors,
                    which coord keeps unscoped). gate_side_successor is coord's gate-side verdict
                    on a closed, unstamped PR's declared successors (declared_supersession.rs; null
                    where coord did not compute it): it names the
                    first declared same-repo successor whose land verdict is Cleared, or says none
                    landed. Where acting_tenant is the credential's tenant, the tenant whose units
                    are walked, it can show with the unit's own citations that coord retires the
                    unit's row of that PR, but it cannot rule a retirement out: coord retires
                    through ANY declared same-repo successor whose verdict is Cleared and that
                    the unit cites merged as a delivery (delivery_view.rs retire_superseded_landed,
                    which reads declarations in the unit's tenant). The unit's own answer settles
                    it: coord raises no evidence gap for a row it retires. A card answered in
                    another tenant shows neither.
                    `delivery.phases_declared` is the size.
    verdicts        GET /coord/verification/verdicts?work_unit_slug= for every unit; a 404
                    (work_unit_not_found) that the unit's own read confirms is a `deleted` row,
                    and an answer for another work_unit_id is an UNKNOWN row.
    verification-metrics  GET /coord/verification/metrics (coord_query_verification_metrics); core,
                    since the plan files it with verdicts: a snapshot needs it read.
    tips            the overlord-tips head's evidence.findings + .adjacent, every DOSSIER-CONTRIB
                    row's evidence.findings on topic dossier:overlord-tips, the
                    resource_keys=overlord-gap:overlord-tips window and the ids carried along the
                    chain; each read by finding_id, and an answer for another id is UNKNOWN. An
                    empty page whose superseded_by is a finding uuid is followed; one with
                    superseded_by null records the id UNKNOWN (not visible); one with no
                    superseded_by, or any other value there, is a malformed read, read once more
                    after the first pass, as an unanswered one is. A head or contribution is a row
                    whose title is its prefix, or the prefix and a space; the newest head is
                    chosen by parsed created_at, and
                    is sound only when every head's created_at parses. A head or contribution
                    with no evidence list makes tips UNKNOWN; an id that is not a uuid is
                    counted and makes it partial (an uppercase uuid is read lowercased). Each
                    window is walked by coord's next_cursor to its last page, and after a walk
                    of several pages page 1 is read again for rows that landed meanwhile; one
                    not read whole (its query's `incomplete` says why) makes tips UNKNOWN. The
                    ids carried along the chain are incomplete, and tips is UNKNOWN,
                    when a chained snapshot has no tips file or the union of the one carried from
                    was not known whole: its union_gaps names why, and is [] when it was. A tips
                    entry UNKNOWN only because by-id reads failed still holds a row for every id
                    it asked for, and carries them all. The tips entry's chain_gap names the
                    snapshot where the chain first lost ids and why, and every later snapshot
                    carries it unchanged: a gap is permanent for its chain, and only a new chain
                    (take --first, then status --new-chain) starts whole: status drops the old
                    chain's snapshot and chain lines and keeps every other line.
    interventions   GET /coord/overlord/interventions (coord_overlord_interventions), every page.
                    coord serves a chain's newest 50 history rows and sets history_truncated true
                    when it left older ones out; a chain that does not say false is counted in
                    history_not_whole, and makes the source partial.
    red-main        GET /coord/alerts?kind=red_main&include_resolved=true, every page; the
                    first page's unknown_kinds must be [] (coord establishes the kind), else the
                    count is UNKNOWN.
    intake          GET /coord/launch-budget?repo= (coord_query_launch_budget) for every cited repo.
    slot-hours      GET /coord/session-runs/stats?window=400d&group_by=work_type
                    (coord_query_session_load).
    h-build         no door: the time a PR first went green and conflict-free is served by no
                    door in bulk (coord_pr_status is current state), so the entry has no file and
                    reads UNKNOWN, the plan's "or the column reads UNKNOWN".
    held-rows       the newest (by parsed created_at) findings-steward journal's held[] rows of class
                    at_cap, each read by id (an uppercase uuid is read, and recorded, lowercased, as
                    tips' ids are; an id that is not a uuid is never read, and its row is UNKNOWN
                    with cause id_not_uuid). The journal's own counts.held_at_cap must equal that
                    list, else held-rows is UNKNOWN; so is a window whose created_at values do not
                    all parse (the newest row cannot be chosen) or a newest row with no held[] list,
                    which the entry records as detail_journal window_sound and held_is_list. The
                    served count of sql_count query
                    findings_held_on_at_cap_dossier_head_2d (coord_check_gate_predicate, POST /mcp)
                    is recorded beside it as served_floor and never compared with it: it is a
                    floor over a different population (untriaged rows older than 2 days whose
                    dossier_slug names an at-cap head), and neither population contains the other.
                    It is found by bisection over separate live evaluations, between which the
                    population can move, so served_floor.probes records how many were sent and
                    when the first and the last were: a reading over that window. A probe whose
                    answer carries coord's initial_eval_failed_open: warning (the evaluation errored
                    and coord answered open) or a not_usable one is no answer, and stops the count.
    reverts         UNKNOWN: no revert_probe read door is served (qontinui-coord#3502). The run
                    reads that PR's coord land stamp and records it with the UNKNOWN.
    queue           GET /coord/verification/queue?window=365d&limit=100 (coord_verification_queue,
                    DeviceAgent), then the same with &cursor=<next_cursor> verbatim until coord
                    answers next_cursor null: the candidates coord's verification lane draws
                    from, one row per candidate it lists (rechecks first, then the selected,
                    each arm in work_unit_id order), each as served (work_unit_id, slug,
                    first_ever_shipped_at, selection, bucket, refuted_verdict_id, claim) with
                    `list` naming its array. The entry records page 1's effective_rate_bp,
                    window, population, selected_total, recheck_total, limit and
                    selection_digest, the pages walked, walk_complete, truncated (false only
                    for a whole walk), and the claims coord could not read and the units that
                    are not a claim, summed over the pages (coord counts a recheck it could
                    not judge on every page, so that sum is a ceiling; whole needs it 0). The list is whole only when every
                    page answered 200 under page 1's selection_digest and totals, the last page
                    said walk_complete true, no claim was unreadable, and the rows match the
                    totals once the not-a-claim units are out. When coord's selection moves
                    mid-walk (its selection_changed refusal, or a digest or total that is not
                    page 1's) the rows read so far are dropped and the walk restarts from page
                    1, at most QUEUE_MAX_WALKS walks; the entry records how many (walks). A
                    selection that moves in every walk, a failed page, a degraded answer or an
                    early stop is UNKNOWN,
                    never partial, and DEFINITIONS section 6.2's requested-first draws and
                    completion then read UNKNOWN from it.
    edges           for every walked unit whose status is archived, obsolete or superseded: its
                    plan artifacts, GET /api/v1/plan-library?kind=plan&work_unit_slug=<stem>,
                    then, on an empty page, &slug=<stem>; a page holding any row whose key or
                    kind is not the one asked for is a backend that ignored the filter, UNKNOWN
                    and never absence, and so is a truncated page or a stem neither finds (the
                    plan library may not hold the plan). Each artifact is read with GET
                    /api/v1/plan-library/{id}?include_coord=false, and its incoming supersedes
                    edges are recorded, each with its successor artifact's work_unit_slug,
                    resolved to the walked unit's id. A successor that cannot be read, links no
                    work unit or one the walk did not serve has successor_state UNKNOWN and
                    makes the source partial. One row per ended unit: state ok (its edges,
                    possibly none) or UNKNOWN (a successor not read, never "no successor").

What a source coord does not serve, or that could not be read, is UNKNOWN in
manifest.json -- never an empty file, never a zero: an entry with no file has
rows and unknown_rows null. Every row file is JSON Lines in ASCII (other
characters escaped), one row per "\\n", and every reader splits on "\\n" alone.
Exit codes: `take` 0 when
the snapshot is complete, 3 when it is UNKNOWN or a `--limit-units` SMOKE run
(files are still written, so the reason can be read; an UNKNOWN work-unit walk
stops the run before any other read), 2 on a usage or credential fault, a
procedure that is not weekly/snapshot.py at --procedure-commit in a clean --evals-root, a
previous snapshot that cannot be loaded, redaction rules that cannot be read or applied,
or a manifest that cannot be redacted or written.
`status` 0, or 2 when it refuses: a manifest of another schema, or without a whole
`redaction` field, a file that does
not match its manifest entry, a state that is not complete when recomputed from
the entries and the files, state_reasons that are not the reasons recomputed from
them, a directory not named by the manifest's date, a
STATUS.md whose chain does not verify (a broken prev link, lines out of date
order, or an earlier manifest at --ref that is not the one its line names), or a
line that is not dated later than the last.
`redact` 0, or 2 when it refuses, having written nothing unless a write itself failed (then
delete --out before running it again). `scan` 0 when every file
passes, 1 when one is refused, 2 when the rules or a file cannot be read.
`verify` 0 when every check passes, 1 when
any check fails (a file absent from the ref is a failure), 2 when a check could
not be made (a read that failed, a shallow clone, no credential for the sample,
a coord other than the one the snapshot was read from, a manifest of another
schema). It resolves the ref to one commit, prints it, and reads STATUS.md, every
chained manifest and the snapshot's files at that commit; the procedure of a
horizon-snapshot/9 or later snapshot at the qontinui-factory-evals commit its manifest names, in
--evals-root, and of a horizon-snapshot/8 one (ledgers/horizon/snapshot.py) at the
qontinui-dev-notes commit that last added or modified the snapshot's manifest. It re-hashes every
chained manifest up to this snapshot's, checks every prev link, the lines' date
order and the manifest's date, recomputes each entry's counts from its file and
the snapshot's state and state_reasons from its entries and files, prints the
coord build /health named before and after the reads (coord_build: /health names
the build of the replica that answered it, so the two samples do not prove which
build served each read), and re-reads 5 tip ids and 5
unit slugs in the order the manifest's sample_rule states: each pool sorted, then
shuffled by Fisher-Yates driven only by random.Random(<manifest sha256>).random().
A tip is read by its id, and an answer bearing another id is UNREADABLE; it matches
on its created_at and body (the sha256 of the body as canonical ASCII JSON, which
status and verify first check against the body the row stores); a unit on its id,
slug and created_at. A unit's authored_at is
recorded and not compared: coord's upsert writes COALESCE(explicit, stored, the
slug's date), so it fills a null and an explicit value replaces a stored one, and
it sets updated_at to now() whenever authored_at changes. A null filled is stated
on the unit's PASS line, and so is a move from one timestamp to another under a
later updated_at. A move under the same or an earlier updated_at fails: that says
coord's upsert did not make the move, not that the snapshot's value is wrong
(another writer of the column, an operator UPDATE or a migration, could have), and
the gate passes only a move coord's contract explains. Anything else fails too, and
a move whose live updated_at is not a timestamp is UNREADABLE. An id or slug coord
no longer serves (a tip superseded, at the end of a supersession chain longer
than 10, or not visible; a unit whose read answers a 404 with coord's not-found
body, or a unit re-created since: its slug now names another id, created after
the snapshot's) is a NOTE, and the next one in that order takes its place, at
most 5 times per pool; a 404 with any other body is UNREADABLE, and so is a tip
read whose 200 holds no findings list, or an empty page whose superseded_by is
absent or neither a finding uuid nor null.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures as cf
import contextlib
import datetime as dt
import gzip
import hashlib
import http.client
import json
import math
import os
import random
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zlib
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple, TypeGuard

PLAN = "2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve"
# The manifest contract this procedure writes and checks. Bump it whenever an entry's fields or their
# meaning change: status and verify refuse a manifest of another schema rather than misjudge it.
# The `query` record of a findings window is provenance no reader judges, and is outside that rule: within
# horizon-snapshot/10 it held at_page_cap until 2026-12-29, and since then holds pages and incomplete.
SCHEMA = "horizon-snapshot/11"
# The schema before SCHEMA: the same sources read the same way, but take did not redact, so its manifest records a
# redaction only when `redact` rewrote the snapshot after it was published.
UNREDACTED_SCHEMA = "horizon-snapshot/10"
# The schema before those two, taken by this file in the evaluator repo too: the same sources, but its queue entry is one
# unpaged read of at most QUEUE_LIMIT candidates (whole only when coord answered truncated false). verify judges it.
EVALS_PREV_SCHEMA = "horizon-snapshot/9"
# The schemas whose procedure lives in the evaluator repo, read at the commit the manifest names.
EVALS_SCHEMAS = (SCHEMA, UNREDACTED_SCHEMA, EVALS_PREV_SCHEMA)
# The contract of the snapshots qontinui-dev-notes' copy of this procedure (ledgers/horizon/snapshot.py) took
# before it moved here: their sources are SOURCES_BY_SCHEMA's, and their procedure is read off the
# qontinui-dev-notes commit that added their manifest. verify judges both; take and status write and accept SCHEMA.
LEGACY_SCHEMA = "horizon-snapshot/8"
JUDGED_SCHEMAS = (SCHEMA, UNREDACTED_SCHEMA, EVALS_PREV_SCHEMA, LEGACY_SCHEMA)
# The plan phases that take a snapshot: Phase 1's baseline and Phase 4's weekly run.
TAKE_PHASES = (1, 4)
# the schemas take reads a previous snapshot's ids and tenant from
PREV_SCHEMAS = (SCHEMA, UNREDACTED_SCHEMA, EVALS_PREV_SCHEMA, LEGACY_SCHEMA)
COORD = os.environ.get("COORD_HTTP_URL", "https://coord.qontinui.io").rstrip("/")
# The qontinui-web api the plan library is read through (the edges source). Like COORD_HTTP_URL, another may be
# named, but only as https://host[:port].
PLAN_LIBRARY_API = os.environ.get("PLAN_LIBRARY_API_URL", "https://api.qontinui.io").rstrip("/")
PLAN_LIBRARY_PATH = "/api/v1/plan-library"
# Where this procedure lives, and where it lived for LEGACY_SCHEMA snapshots: an EVALS_SCHEMAS manifest records the repo, the
# commit and the path, and verify reads the file there; a LEGACY_SCHEMA one was read off qontinui-dev-notes.
EVALS_REPO = "qontinui/qontinui-factory-evals"
PROCEDURE_PATH = "weekly/snapshot.py"
LEGACY_PROCEDURE_PATH = "ledgers/horizon/snapshot.py"
QUEUE_WINDOW = "365d"  # coord_verification_queue's window: a year, so every candidate a weekly run can see is in it
QUEUE_LIMIT = 100  # the door's per-page maximum (MAX_QUEUE_LIMIT); the walk pages with next_cursor until it is null
QUEUE_MAX_WALKS = 4  # walks from page 1 when coord's selection moves mid-walk; the rows of an abandoned walk are dropped
ENDED_STATUSES = ("archived", "obsolete", "superseded")  # the unit statuses whose successor DEFINITIONS 6.1 reads
JWT_FILE = os.path.expanduser("~/.qontinui/coord-device-jwt")
# The five patterns that follow, like SNAPSHOT_LINE_RE, TS_RE and verify's chain-line pattern, are matched (re.match)
# against a whole value, so each ends in \Z, never $, which also matches before a trailing newline; and each spells a
# digit [0-9], never \d, which also matches other scripts' digits. WARNING_HEAD_RE, below, is the one prefix match.
# Every pattern this file gives re is written out as a literal, so the suite reads each from this source.
JWT_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*\Z")  # three base64url segments, nothing else
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
UUID_ANY_CASE_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z", re.IGNORECASE)
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
RETRY_AFTER_RE = re.compile(r"^[0-9]{1,6}\Z")  # delta-seconds in ASCII digits; an HTTP date is not honoured
TIPS_TOPIC = "dossier:overlord-tips"
TIPS_RESOURCE_KEY = "overlord-gap:overlord-tips"
TIPS_HEAD_PREFIX = "DOSSIER overlord-tips"
TIPS_CONTRIB_PREFIX = "DOSSIER-CONTRIB overlord-tips"
JOURNAL_TOPIC = "findings-steward:journal"
# A prefix match, the one pattern here without \Z: it reads a warning's head, and the warning's text runs on after it.
WARNING_HEAD_RE = re.compile(r"^([a-z0-9_]+:) \[([a-z_]+)\] ")  # `<prefix> [<reading>] <text>` (registration_warning.rs)
FAILED_OPEN_PREFIX = "initial_eval_failed_open:"  # coord's check core failed an erroring evaluation open
HELD_QUERY_ID = "findings_held_on_at_cap_dossier_head_2d"
REVERT_DOOR_PR = ("qontinui/qontinui-coord", 3502)
WINDOW_PAGE_CAP = 100  # the limit a findings page asks for; coord clamps it to 100 and echoes what it used
WINDOW_MAX_PAGES = 100  # a findings walk longer than this is stopped, and is not whole
PAGE_VET_ERROR = "page_vet_state_error"  # kept on a work-unit row whose page carried vet_state_error
BREAKER_THRESHOLD = 12  # consecutive failed requests that open one door's breaker
BREAKER_COOL_DOWN = 60.0  # seconds an open breaker refuses before it lets one probe request through
REREAD_DELAY = 10.0  # seconds a re-read pass waits, so it does not retry under the load that failed it
TOOL_RETRY_DELAYS = (2.0, 5.0)  # seconds before each further ask of a tool call coord refused as retryable
CORE_SOURCES = ("work-units", "citations", "verdicts")  # the per-unit core: one row per walked unit each
# The plan files verification-metrics under the verdicts bullet, so the S0 stop rule needs it read too.
VERDICTS_DOCUMENT = "verification-metrics"
CORE_ENTRIES = (*CORE_SOURCES, VERDICTS_DOCUMENT)  # the entries a snapshot needs read whole
SAMPLE_SIZE = 5  # tips and units the verify gate re-reads
MAX_DELETED_UNITS = 25  # more units than this answering 404 twice is a misrouted door, not deletions
NOT_FOUND_ERROR = "no work-unit with that slug"  # the error coord's work_unit_not_found() 404 body carries
# What coord's patch-id land evidence (a card's landed_by_patch_id) says, by verdict (merge_scheduler.rs
# PatchIdLandVerdict). coord records the evidence only where a rebase of the branch onto its base yields nothing.
PATCH_ID_VERDICTS = {
    "landed": ("every commit of the branch has an upstream twin and no revert was found, so by patch-id history the "
               "PR landed, a claim coord's land readers admit only when base_on_github reads reachable"),
    "reverted_upstream": "the branch's commits reached the base, which has since reverted one of them",
    "unknown": ("coord did not establish a land: with no revert located, unknown is its verdict when the revert "
                "probe did not run to a clear answer, the base could not be placed on GitHub's main, or the twins do "
                "not cover every dropped commit, so the PR may have landed"),
}
# The probe facts a patch-id reason names, as coord recorded them beside the verdict (tools.rs landed_by_patch_id).
PATCH_ID_FACTS = ("twins_probe", "revert_probe", "base_on_github", "content")
DELETION_SOURCES = ("citations", "verdicts")  # per-unit reads whose rows may be `deleted`
DEFINITE_ROW_STATES = frozenset({"ok", "deleted"})  # a row in any other state is UNKNOWN
ROW_STATE_SOURCES = ("citations", "verdicts", "tips", "intake", "held-rows", "edges")  # files whose rows carry `state`
SAMPLE_SOURCES = ("tips", "work-units")  # the pools verify samples, sized in detail_sample_pool
DOCUMENT_SOURCES = ("verification-metrics", "slot-hours")  # one JSON document each, not rows
TIP_ID_SOURCES = ("head", "head_adjacent", "contrib", "resource_key_window", "previous_snapshot")
STATE_RANK = {"ok": 0, "partial": 1, "UNKNOWN": 2}  # a source's states, from read whole to not known
# How verify draws its sample, stated in every manifest so another implementation draws the same ids.
SAMPLE_RULE = ("verify sorts each pool (tips: the finding ids of its ok rows; work-units: its slugs), orders it by a "
               "Fisher-Yates shuffle driven only by random.Random(<the manifest's sha256, lowercase hex>).random() "
               "(for i from 0 to n-2: j = i + int(random() * (n - i)), then items i and j swap), and compares items "
               f"in that order until {SAMPLE_SIZE} comparisons are made. An item coord no longer serves (a tip "
               "superseded, at the end of a supersession chain longer than 10, or not visible; a unit whose read "
               "answers coord's not-found body, or a unit re-created since: its slug names another id, created after "
               "the snapshot's) is a NOTE and the next "
               f"item takes its place, at most {SAMPLE_SIZE} times per pool; past that the pool is UNREADABLE")
RETRYABLE_FINDING_CAUSES = frozenset({"unanswered", "malformed", "wrong_row"})
# A served intake verdict coord could not settle for a reason other than this one is retried once.
INTAKE_DETERMINISTIC_UNKNOWN = {"repo_not_authority"}
PR_CARD_FIELDS = (
    "repo", "number", "pr_state", "github_observed_state", "merged_at", "merge_commit",
    "land_stamp", "land_citation", "landed_by_patch_id", "head_sha", "head_ref", "base_ref",
    "mergeable", "merge_state_status", "required_checks_satisfied", "block_reason_code",
    "confidence", "last_verified_at", "github_observed_at", "ci_observed_at", "superseded_by",
    "superseded_by_status", "reconstructed_from_events", "verdict_stale", "superseded_land", "gate_side_successor",
    "acting_tenant",
)
# coord's LandStampScope (crates/coord/src/successor_land.rs): whether merged_at describes the current head.
LAND_STAMPS = frozenset({"none", "terminal", "terminal_uncorroborated", "current_head", "superseded_head"})
SNAPSHOT_LINE_RE = re.compile(
    r"^snapshot: ([0-9]{4}-[0-9]{2}-[0-9]{2}) manifest=([0-9a-f]{64}) prev=([0-9a-f]{64}|none) rows=([0-9]+)\Z"
)
TS_RE = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt ]([0-9]{2}):([0-9]{2}):([0-9]{2})"
    r"(?:\.([0-9]{1,9}))?([Zz]|[+-][0-9]{2}:?[0-9]{2})\Z"
)


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def utc_today() -> str:
    """The UTC date now, as YYYY-MM-DD: the date a snapshot taken now is named by."""
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def log(msg: str) -> None:
    print(f"[{now_iso()}] {msg}", file=sys.stderr, flush=True)


def canonical_line(row: object) -> str:
    """One JSON Lines row in ASCII: every other character escaped, so no line separator but the
    trailing "\\n" can appear in the file (str.splitlines would also split on U+2028, U+2029, U+0085)."""
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"


def text_lines(text: str) -> list[str]:
    """The lines of a file this procedure reads: split on "\\n" alone, one trailing newline dropped."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def status_lines(text: str) -> list[str]:
    """STATUS.md's lines, with one "\\r" dropped from the end of each: a copy saved with CRLF line
    ends (an editor, a checkout with autocrlf) reads as the same lines. status writes "\\n" alone."""
    return [line[:-1] if line.endswith("\r") else line for line in text_lines(text)]


def parse_answer(text: str) -> tuple[bool, object]:
    """(True, the answer's JSON) for a JSON body or an SSE-framed one (its first `data:` line),
    parsed whole before anything is cut short; (False, None) when neither parses."""
    try:
        return True, json.loads(text)
    except ValueError:
        pass
    for line in text_lines(text):
        if line.startswith("data:"):
            try:
                return True, json.loads(line[5:].strip())
            except ValueError:
                return False, None
    return False, None


def gzip_n(raw: bytes) -> bytes:
    """Compress exactly as `gzip -n` does: no name, no timestamp, reproducible bytes."""
    return subprocess.run(["gzip", "-n", "-c"], input=raw, stdout=subprocess.PIPE, check=True).stdout


def gunzip(gz: bytes) -> bytes:
    """Decompress one gzip stream; every way it can fail is a ValueError."""
    try:
        return gzip.decompress(gz)
    except (OSError, EOFError, zlib.error) as exc:
        raise ValueError(f"not a whole gzip stream ({type(exc).__name__})") from None


def ts_key(value: object) -> tuple[int, int] | None:
    """(epoch seconds, nanoseconds) of an RFC 3339 timestamp, or None when it does not parse.

    Parsed rather than compared as strings, so two spellings of one instant (fraction digits,
    offsets) order as one."""
    m = TS_RE.match(value) if isinstance(value, str) else None
    if m is None:
        return None
    zone = m.group(8)
    offset = 0
    if zone not in ("Z", "z"):
        digits = zone[1:].replace(":", "")
        offset = (-1 if zone[0] == "-" else 1) * (int(digits[:2]) * 3600 + int(digits[2:]) * 60)
    try:
        base = dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)),
                           int(m.group(5)), int(m.group(6)), tzinfo=dt.UTC)
    except ValueError:
        return None
    return int(base.timestamp()) - offset, int((m.group(7) or "").ljust(9, "0"))


def same_instant(a: object, b: object) -> bool:
    """Two timestamps name one instant: compared parsed when both parse, else as values."""
    ka, kb = ts_key(a), ts_key(b)
    return ka == kb if ka is not None and kb is not None else a == b


def newest(rows: list) -> tuple[dict | None, bool]:
    """The row with the newest created_at, and whether that choice is sound. With several rows it
    is sound only when every created_at parses: one that does not could be the newest."""
    candidates = [r for r in rows if isinstance(r, dict)]
    if not candidates:
        return None, True

    def key(row: dict) -> tuple:
        when = ts_key(row.get("created_at"))
        return when is not None, when or (0, 0), str(row.get("finding_id") or "")

    best = max(candidates, key=key)
    return best, len(candidates) == 1 or all(ts_key(r.get("created_at")) is not None for r in candidates)


def titled(row: dict, prefix: str) -> bool:
    """The row's title is the prefix itself, or the prefix followed by a space."""
    title = str(row.get("title") or "")
    return title == prefix or title.startswith(prefix + " ")


def is_count(value: object) -> TypeGuard[int]:
    """A non-negative integer (a bool is not one)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def count_of(entry: object, key: str) -> int:
    """An entry's integer count; 0 when the entry or the count is missing or not an integer."""
    value = entry.get(key) if isinstance(entry, dict) else None
    return value if is_count(value) else 0


def entry_reasons(entry: dict) -> list[str]:
    """An entry's reasons as text; a reasons field that is not a list is reported, not iterated."""
    reasons = entry.get("reasons")
    if isinstance(reasons, list):
        return [str(r) for r in reasons]
    return [] if reasons is None else [f"(its reasons field is a {type(reasons).__name__}, not a list)"]


def coord_base_problem(base: str) -> str | None:
    """Why a coord base URL may not be used, or None. Only https://host[:port] is: the token must not
    travel in cleartext, and a path would be dropped by the connection while the manifest kept it."""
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


def total_rows(files: dict) -> int:
    """The rows across the files a manifest names: the number its STATUS.md line carries."""
    return sum(count_of(e, "rows") for e in files.values() if isinstance(e, dict) and e.get("path"))


def row_unknown(row: object) -> bool:
    """A row whose state says it could not be read: any state but ok or deleted."""
    return not isinstance(row, dict) or row.get("state") not in DEFINITE_ROW_STATES


def finding_unanswered(row: object) -> bool:
    """A by-id finding read coord did not answer for that id, so one more read may."""
    return isinstance(row, dict) and row.get("state") == "UNKNOWN" and row.get("cause") in RETRYABLE_FINDING_CAUSES


# ── credential ──────────────────────────────────────────────────────────────


class CredentialError(Exception):
    """No usable device JWT: unreadable, malformed, about to expire, or naming no or another tenant or device."""


def jwt_claims(token: str) -> dict:
    """The JWT's payload claims; CredentialError when the token is not a JWT with an object payload.

    The shape is checked first, so a token holding whitespace or a newline never reaches a header
    (http.client's refusal would quote the header, token included, in its message)."""
    if not JWT_RE.match(token):
        raise CredentialError("the device JWT is not three base64url segments (it holds whitespace or other "
                              "characters)")
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError) as exc:  # binascii.Error and UnicodeDecodeError are ValueErrors
        raise CredentialError(f"the device JWT does not parse ({type(exc).__name__})") from None
    if not isinstance(claims, dict):
        raise CredentialError("the device JWT's payload is not a JSON object")
    return claims


def jwt_exp(claims: dict) -> float:
    """The token's exp claim, a finite number; CredentialError otherwise."""
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(exp):
        raise CredentialError(f"the device JWT's exp claim is not a finite number ({type(exp).__name__})")
    return float(exp)


class Credential:
    """The device JWT. Re-read when its file changes, or after coord answers 401; never printed.

    The first token used pins the tenant and device, and every later token must name the same pair.
    A token naming no tenant or no device is refused outright, so a run is never left unpinned."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._file_token: str | None = None
        self._mtime: int | None = None
        self._exp: dict[str, float] = {}  # token -> exp, for tokens whose claims matched the pin
        self._refused_env: str | None = None  # a $COORD_DEVICE_JWT value coord answered 401 to
        self._pinned = False
        self.tenant_id: str | None = None
        self.device_id: str | None = None

    def _check(self, token: str) -> float:
        """The token's exp, once its claims name a tenant and a device that match the pin (pinning
        them first)."""
        if token in self._exp:
            return self._exp[token]
        claims = jwt_claims(token)
        exp = jwt_exp(claims)
        tenant = claims.get("tenant_id")
        device = claims.get("device_id") or claims.get("sub")
        if not isinstance(tenant, str) or not UUID_RE.match(tenant):
            raise CredentialError("the device JWT names no tenant_id, and a token with no tenant cannot pin the run")
        if not isinstance(device, str) or not device:
            raise CredentialError("the device JWT names no device_id")
        if not self._pinned:
            self.tenant_id, self.device_id, self._pinned = tenant, device, True
        elif (tenant, device) != (self.tenant_id, self.device_id):
            raise CredentialError(f"the device JWT now names tenant {tenant} device {device}; this run is "
                                  f"pinned to tenant {self.tenant_id} device {self.device_id}")
        self._exp[token] = exp
        return exp

    def token(self, avoid: str | None = None) -> str:
        """$COORD_DEVICE_JWT when it is unexpired and coord has not refused it, else the file's token.
        `avoid` is a token coord just answered 401 to: the file's token is used instead when it is
        usable, and a refused token is sent again only when nothing else is. A refused
        $COORD_DEVICE_JWT stays passed over for the rest of the run, until the variable changes."""
        with self._lock:
            env = os.environ.get("COORD_DEVICE_JWT", "").strip()
            env_fresh = False
            if env:
                try:
                    env_fresh = jwt_exp(jwt_claims(env)) > time.time() + 60
                except CredentialError:
                    env_fresh = False  # an unparseable $COORD_DEVICE_JWT is passed over, as an expired one is
            if env_fresh and env not in (avoid, self._refused_env):
                self._check(env)
                return env
            try:
                return self._file_token_checked()
            except CredentialError:
                if env_fresh:
                    self._check(env)
                    return env  # coord refused it once, and the file holds no usable token: send it again
                raise

    def _file_token_checked(self) -> str:
        """The file's token, read again whenever the file changed, once its claims match the pin."""
        try:
            mtime = os.stat(JWT_FILE).st_mtime_ns
            if mtime != self._mtime:
                with open(JWT_FILE, encoding="utf-8") as fh:
                    self._file_token = fh.read().strip()
                self._mtime = mtime
        except (OSError, UnicodeDecodeError) as exc:
            self._mtime = None
            raise CredentialError(f"{JWT_FILE} is unreadable ({type(exc).__name__})") from None
        if not self._file_token:
            self._mtime = None
            raise CredentialError(f"{JWT_FILE} is empty")
        try:
            exp = self._check(self._file_token)
        except CredentialError:
            self._mtime = None  # a half-written refresh: read the file again next time
            raise
        if exp <= time.time() + 60:
            raise CredentialError("the device JWT expires within 60 s and no fresher one is available")
        return self._file_token

    def forget(self, refused: str) -> None:
        """Coord refused `refused` (401): read the file again on the next request, and pass over
        $COORD_DEVICE_JWT while it still holds the refused token."""
        with self._lock:
            self._mtime = None
            if refused == os.environ.get("COORD_DEVICE_JWT", "").strip():
                self._refused_env = refused

    def seconds_left(self) -> float:
        token = self.token()
        with self._lock:
            return self._exp[token] - time.time()

    def has_claim(self, name: str) -> bool:
        """Whether the token in use carries a non-empty `name` claim (the plan-library api needs user_id). Only
        the claim's presence is returned: its value is never kept or printed."""
        return bool(jwt_claims(self.token()).get(name))


# ── transport ───────────────────────────────────────────────────────────────


class Coord:
    """Keep-alive HTTPS to coord, one connection per worker thread, with retries and a breaker per door."""

    RETRY_ALWAYS = frozenset({429, 502, 503, 504})

    def __init__(self, cred: Credential, base: str = COORD) -> None:
        parts = urllib.parse.urlsplit(base)
        self.https = parts.scheme == "https"
        self.host = parts.hostname or ""
        self.port = parts.port or (443 if self.https else 80)
        self.cred = cred
        self.local = threading.local()
        self.ctx = ssl.create_default_context()
        self.lock = threading.Lock()
        self.requests = 0
        self.retries = 0
        # door -> {"failing": consecutive requests failed after their retries, "open_until": monotonic
        # time an open breaker refuses until (None while closed), "probing": a half-open probe is in
        # flight, "why", "opened": times it opened, "closed": times a success closed it}
        self.breakers: dict[str, dict] = {}

    def _admit(self, door: str) -> tuple[str | None, bool]:
        """(why the request may not go, or None; whether it is the half-open probe).

        An open breaker refuses at once until its cool-down has passed, then lets ONE probe request
        through, and refuses every other request while that probe is in flight."""
        with self.lock:
            b = self.breakers.get(door)
            if b is None or b["open_until"] is None:
                return None, False
            if b["probing"] or time.monotonic() < b["open_until"]:
                return f"breaker open on {door}: {b['why']}", False
            b["probing"] = True
        log(f"breaker half-open on {door}: one probe request goes through")
        return None, True

    def _settle(self, door: str, failed: bool, why: str, probe: bool) -> None:
        """Count one answered request against its door. While the breaker is open only the half-open
        probe's answer moves it: a request admitted before it opened settles nothing. A success closes
        it; a failed probe, or the BREAKER_THRESHOLD-th consecutive failure, opens it for
        BREAKER_COOL_DOWN."""
        with self.lock:
            b = self.breakers.setdefault(door, {"failing": 0, "open_until": None, "probing": False, "why": "",
                                                "opened": 0, "closed": 0})
            if b["open_until"] is not None and not probe:
                return
            if not failed:
                if b["open_until"] is not None:
                    b["closed"] += 1
                    log(f"breaker closed on {door}: a request succeeded")
                b.update(failing=0, open_until=None, probing=False)
                return
            b["failing"] += 1
            if b["probing"] or (b["open_until"] is None and b["failing"] >= BREAKER_THRESHOLD):
                if b["open_until"] is None:
                    b["opened"] += 1
                b.update(probing=False, open_until=time.monotonic() + BREAKER_COOL_DOWN,
                         why=f"{b['failing']} consecutive requests failed after their retries (last: {why})")
                log(f"breaker open on {door} for {BREAKER_COOL_DOWN:.0f} s: {b['why']}")

    def _release_probe(self, door: str) -> None:
        """A probe that ended without an answer that settles the door: the next request probes instead."""
        with self.lock:
            b = self.breakers.get(door)
            if b is not None:
                b["probing"] = False

    def reset_breaker(self, door: str) -> None:
        """Close the door's breaker before a re-read pass, which it would otherwise refuse outright."""
        with self.lock:
            b = self.breakers.get(door)
            if b is None or b["open_until"] is None:
                return
            b.update(failing=0, open_until=None, probing=False)
        log(f"breaker reset on {door} for a re-read pass")

    def breaker_open(self, door: str) -> bool:
        with self.lock:
            b = self.breakers.get(door)
            return b is not None and b["open_until"] is not None

    def breaker_report(self) -> dict:
        """Every door whose breaker opened during the run: how often, whether it is open now, and why."""
        with self.lock:
            return {door: {"opened": b["opened"], "closed_by_success": b["closed"],
                           "open_now": b["open_until"] is not None, "last_reason": b["why"]}
                    for door, b in sorted(self.breakers.items()) if b["opened"]}

    def _conn(self) -> http.client.HTTPConnection:
        conn = getattr(self.local, "conn", None)
        if conn is None:
            if self.https:
                conn = http.client.HTTPSConnection(self.host, self.port, timeout=120, context=self.ctx)
            else:
                conn = http.client.HTTPConnection(self.host, self.port, timeout=120)
            self.local.conn = conn
        return conn

    def _drop(self) -> None:
        conn = getattr(self.local, "conn", None)
        if conn is not None:
            with contextlib.suppress(OSError):
                conn.close()
        self.local.conn = None

    def request(self, method: str, path: str, params: dict | None = None,
                body: dict | None = None, door: str | None = None,
                final: Callable[[int, object], bool] | None = None) -> tuple[int | None, object]:
        """(status, parsed JSON or text); status None when no answer was had.

        Retries transport faults and 429/502/503/504 up to 7 times, and a 500 once. A 401 reads the
        credential again and is sent once more. A 401 or 403 that stands is returned without counting
        against the door: neither says the door is down. `door` names the breaker this request counts
        against (default: the path). An answer `final` accepts (status, parsed answer) is returned at
        once, retried or not, and counts as an answer to the door."""
        door = door or path
        refusal, probe = self._admit(door)
        if refusal:
            return None, refusal
        settled = False
        try:
            url = path + ("?" + urllib.parse.urlencode(params) if params else "")
            data = json.dumps(body).encode("utf-8") if body is not None else None
            delay = 1.0
            fivehundreds = 0
            refused: str | None = None  # the token coord answered 401 to, which the resend avoids
            for attempt in range(8):
                try:
                    token = self.cred.token(refused)
                except CredentialError as exc:
                    return None, f"credential: {exc}"
                headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
                if data is not None:
                    headers["Content-Type"] = "application/json"
                    headers["Accept"] = "application/json, text/event-stream"
                with self.lock:
                    self.requests += 1
                try:
                    conn = self._conn()
                    conn.request(method, url, body=data, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read()
                    status = resp.status
                    retry_after = resp.getheader("Retry-After")
                except ValueError as exc:
                    # http.client refused to send what it was given; its message can quote the header
                    # it refused, the token included, so only the type is reported. Not the door's fault.
                    self._drop()
                    return None, f"the request could not be sent ({type(exc).__name__})"
                except (OSError, http.client.HTTPException) as exc:
                    self._drop()
                    if attempt == 7:
                        why = f"transport: {type(exc).__name__}"
                        self._settle(door, True, why, probe)
                        settled = True
                        return None, why
                    with self.lock:
                        self.retries += 1
                    time.sleep(delay)
                    delay = min(delay * 2, 30.0)
                    continue
                if status == 401:
                    # coord refused a token the local exp check accepted (clock skew, a revoked token, or a
                    # refresh read mid-write that still parsed): resend once, with the other token when one
                    # is usable, else with the file read again.
                    self.cred.forget(token)
                    if refused is None and attempt < 7:
                        refused = token
                        with self.lock:
                            self.retries += 1
                        time.sleep(1.0)
                        continue
                text = raw.decode("utf-8", "replace")
                parsed, value = parse_answer(text)
                answer = value if parsed else text[:4000]
                if final is not None and final(status, answer):
                    self._settle(door, False, f"http {status}", probe)
                    settled = True
                    return status, answer
                retry = status in self.RETRY_ALWAYS or (status == 500 and fivehundreds < 1)
                if retry and attempt < 7:
                    fivehundreds += status == 500
                    wait = float(retry_after) if retry_after and RETRY_AFTER_RE.match(retry_after) else delay
                    with self.lock:
                        self.retries += 1
                    time.sleep(min(wait, 60.0))
                    delay = min(delay * 2, 30.0)
                    continue
                if status not in (401, 403):
                    self._settle(door, status >= 500 or status == 429, f"http {status}", probe)
                    settled = True
                return status, answer
            return None, "retries exhausted"
        finally:
            if probe and not settled:
                self._release_probe(door)

    def get(self, path: str, params: dict | None = None, door: str | None = None,
            final: Callable[[int, object], bool] | None = None) -> tuple[int | None, object]:
        return self.request("GET", path, params, door=door, final=final)

    def tool(self, name: str, arguments: dict) -> tuple[dict | None, str | None]:
        """One coord MCP tools/call over coord's remote door (POST /mcp, device JWT). A refusal coord marks
        `"retryable": true` (its database pool was full, say) is asked again after each of TOOL_RETRY_DELAYS."""
        for delay in TOOL_RETRY_DELAYS:
            structured, err, retryable = self._tool_once(name, arguments)
            if not retryable:
                return structured, err
            with self.lock:
                self.retries += 1
            time.sleep(delay)
        return self._tool_once(name, arguments)[:2]

    def _tool_once(self, name: str, arguments: dict) -> tuple[dict | None, str | None, bool]:
        """tool()'s one request: (result, error, whether coord refused it as retryable, read from the uncut text)."""
        status, doc = self.request("POST", "/mcp", body={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }, door=f"mcp:{name}")
        if status != 200 or not isinstance(doc, dict):
            return None, f"http {status}: {str(doc)[:300]}", False
        if "error" in doc:
            return None, "jsonrpc error: " + json.dumps(doc["error"])[:300], False
        result = doc.get("result") or {}
        text = "".join(c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict))
        if result.get("isError"):
            return None, text[:600] or "isError", '"retryable":true' in "".join(text.split())
        structured = result.get("structuredContent")
        if structured is None:
            try:
                structured = json.loads(text)
            except ValueError:
                return None, "unparseable tool result", False
        if not isinstance(structured, dict):
            return None, "tool result is not an object", False
        return structured, None, False


def fan_out(items: list, fn, workers: int, label: str, on_error) -> list:
    """Map fn over items with a thread pool; result order follows items.

    An exception in fn becomes on_error(item, reason): one row's UNKNOWN, never the run's end."""
    def guarded(item):
        try:
            return fn(item)
        except Exception as exc:  # a broad except by design: one unreadable item must not lose every other read
            return on_error(item, f"reader raised {type(exc).__name__}: {str(exc)[:200]}")

    out: list = [None] * len(items)
    done = 0
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(guarded, item): i for i, item in enumerate(items)}
        for fut in cf.as_completed(futures):
            out[futures[fut]] = fut.result()
            done += 1
            if done % 500 == 0 or done == len(items):
                log(f"{label}: {done}/{len(items)}")
    return out


def reread_unknown(rows: list, items: list, fn, workers: int, label: str, on_error, coord: Coord, door: str,
                   again: Callable[[object], bool] = row_unknown) -> int:
    """Read once more, in place, every row `again` selects; return how many no longer need it.

    The pass waits REREAD_DELAY first and resets the door's breaker, so a burst that opened it during
    the first pass does not refuse the re-read too. A fresh row replaces the old one only when it was
    read (its state is ok or deleted)."""
    indices = [i for i, row in enumerate(rows) if again(row)]
    if not indices:
        return 0
    log(f"{label}: re-reading {len(indices)} row(s) once, after {REREAD_DELAY:.0f} s")
    time.sleep(REREAD_DELAY)
    coord.reset_breaker(door)
    fresh = fan_out([items[i] for i in indices], fn, workers, f"{label} re-read", on_error)
    recovered = 0
    for i, row in zip(indices, fresh, strict=True):
        if not row_unknown(row):
            rows[i] = row
            if not again(row):
                recovered += 1
    return recovered


# ── per-source readers ──────────────────────────────────────────────────────


class Source:
    """One file of the snapshot and its manifest entry."""

    def __init__(self, name: str, door: str) -> None:
        self.name = name
        self.door = door
        self.rows: list = []
        self.state = "ok"
        self.reasons: list[str] = []
        self.query: dict = {}
        self.extra: dict = {}
        self.started = now_iso()
        self.ended: str | None = None
        self.unknown_rows = 0

    def unknown(self, reason: str) -> None:
        """The population itself is not known."""
        self.state = "UNKNOWN"
        self.reasons.append(reason)

    def partial(self, reason: str) -> None:
        """The population is known, and some rows or fields in it are UNKNOWN, each marked."""
        if self.state == "ok":
            self.state = "partial"
        self.reasons.append(reason)

    def settle_rows(self, what: str) -> None:
        """Count the UNKNOWN rows: every row UNKNOWN is an unread source, some is a partial one."""
        self.unknown_rows = sum(1 for r in self.rows if row_unknown(r))
        if not self.unknown_rows:
            return
        reason = f"{self.unknown_rows} of {len(self.rows)} {what} could not be read: rows with state UNKNOWN"
        if self.unknown_rows == len(self.rows):
            self.unknown(reason)
        else:
            self.partial(reason)

    def finish(self) -> Source:
        self.ended = now_iso()
        return self


def failed_source(name: str, door: str, reason: str) -> Source:
    src = Source(name, door)
    src.unknown(reason)
    return src.finish()


def read_overview(coord: Coord) -> tuple[int | None, dict]:
    status, doc = coord.get("/coord/agent-work-units/overview")
    if status == 200 and isinstance(doc, dict) and is_count(doc.get("row_count")):
        return doc["row_count"], {"row_count": doc["row_count"], "corpus_complete": doc.get("corpus_complete"),
                                  "derive_mode": doc.get("derive_mode"), "read_at": now_iso()}
    return None, {"error": f"http {status}: {str(doc)[:300]}", "read_at": now_iso()}


def walk_work_units(coord: Coord) -> tuple[list, int, str | None]:
    rows: list = []
    seen: set = set()
    cursor: dict | None = None
    pages = 0
    while True:
        params = {"order": "authored_desc", "limit": "500"}
        if cursor is not None:
            # A null after_authored_at is the NULL-authored_at tail: coord's list door says to
            # omit it and keep after_slug (work_unit_registry.rs ListQuery::after_authored_at).
            if not cursor.get("after_slug"):
                return rows, pages, f"next_cursor without after_slug ({cursor}); the position is not total"
            params.update({k: str(v) for k, v in cursor.items() if v is not None})
        status, doc = coord.get("/coord/agent-work-units", params)
        if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get("work_units"), list):
            return rows, pages, f"page {pages + 1}: http {status}: {str(doc)[:300]}"
        pages += 1
        # A page whose vet freshness surface was unreadable carries one vet_state_error, and its rows'
        # null vet_state then means UNKNOWN, not "never checked" (coord's list door). The error is
        # kept, as coord sent it, on each of that page's rows, since the rows are stored and the pages
        # are not.
        vet_error = doc.get("vet_state_error")
        for unit in doc["work_units"]:
            if not isinstance(unit, dict):
                return rows, pages, f"page {pages}: a work unit that is not an object"
            slug = unit.get("slug")
            if slug in seen:
                return rows, pages, f"page {pages}: slug {slug} returned twice"
            seen.add(slug)
            if vet_error is not None:
                unit[PAGE_VET_ERROR] = vet_error
            rows.append(unit)
        cursor = doc.get("next_cursor")
        if not cursor:
            return rows, pages, None
        if pages > 2000:
            return rows, pages, "more than 2000 pages; the walk was stopped"


def slug_digest(rows: list) -> str:
    """The sha256 of a walk's slugs as one sorted JSON array: two walks served the same units
    exactly when their digests are equal."""
    slugs = sorted(str(r.get("slug")) for r in rows if isinstance(r, dict))
    return sha256(json.dumps(slugs, ensure_ascii=True, separators=(",", ":")).encode("ascii"))


def attempt_problem(attempt: object, rows: object, digest: object) -> str | None:
    """Why one work-units attempt does not reconcile a walk of `rows` units whose slugs hash to
    `digest`, or None. It reconciles when both its walks ended without error and each served
    exactly those units, and the overview read it names in reconciled_with (just before or just
    after the walks) counts that many. Comparing the walks' slugs, not only their counts, is what
    catches a unit one walk skipped (its key moved behind the cursor) while another was inserted
    ahead of it: the count holds and the slugs differ."""
    if not isinstance(attempt, dict):
        return "the attempt record is not an object"
    walks = attempt.get("walks")
    if not isinstance(walks, list) or not walks or not all(isinstance(w, dict) for w in walks):
        return "the attempt records no walks"
    for i, walk in enumerate(walks, 1):
        if walk.get("walk_error") is not None:
            return f"walk {i} stopped: {str(walk['walk_error'])[:200]}"
    if len(walks) != 2:
        return f"the attempt records {len(walks)} walk(s), and reconciling takes two"
    if any(w.get("walked") != rows or w.get("slugs_sha256") != digest for w in walks):
        return (f"its walks served {walks[0].get('walked')} and {walks[1].get('walked')} units, and not both "
                f"exactly these {rows} (compared by slug digest)")
    side = attempt.get("reconciled_with")
    overview = attempt.get(side) if side in ("overview_before", "overview_after") else None
    if isinstance(overview, dict) and overview.get("row_count") == rows:
        return None
    around = [attempt[k].get("row_count") if isinstance(attempt.get(k), dict) else None
              for k in ("overview_before", "overview_after")]
    if side is not None:
        return (f"its reconciled_with names {str(side)[:40]}, and that read's row_count is not {rows} ({around[0]} "
                f"before, {around[1]} after)")
    return f"no overview row_count read around the walks is {rows} ({around[0]} before, {around[1]} after)"


def read_work_units(coord: Coord) -> Source:
    src = Source("work-units", "GET /coord/agent-work-units (coord_work_unit_list) order=authored_desc limit=500, "
                               "cursor next_cursor.after_authored_at+after_slug verbatim, walked twice per attempt; "
                               "row_count from GET /coord/agent-work-units/overview (coord_work_unit_overview), "
                               "read before and after the two walks")
    src.query = {"order": "authored_desc", "limit": 500}
    attempts: list = []
    rows: list = []
    for attempt in range(1, 4):
        before, ov_before = read_overview(coord)
        walks: list = []
        for _ in range(2):
            rows, pages, err = walk_work_units(coord)
            walks.append({"pages": pages, "walked": len(rows), "slugs_sha256": slug_digest(rows), "walk_error": err})
            if err is not None:
                break
        after, ov_after = read_overview(coord)
        record: dict = {"attempt": attempt, "walks": walks, "overview_before": ov_before, "overview_after": ov_after}
        if len(rows) in {n for n in (before, after) if n is not None}:
            record["reconciled_with"] = "overview_before" if len(rows) == before else "overview_after"
        attempts.append(record)
        problem = attempt_problem(record, len(rows), slug_digest(rows))
        log(f"work-units attempt {attempt}: walked {' then '.join(str(w['walked']) for w in walks)}; "
            f"overview {before} -> {after}; {problem or 'reconciled'}")
        if problem is None:
            settle_units(src, rows, attempts)  # the second walk's rows: the slugs both walks served
            return src.finish()
    settle_units(src, rows, attempts)
    src.unknown("no attempt's two walks served the same units, as many as a coord_work_unit_overview row_count read "
                "around them (or a walk stopped early): a walk that does not reconcile is UNKNOWN, never partial")
    return src.finish()


def unit_counts(rows: list) -> dict:
    """The counts a work-units entry records, recomputed from its rows: the verify gate's pool, the
    rows that came on a page carrying vet_state_error (whose vet_state is UNKNOWN), and the digest
    of the slugs, which the reconciling attempt's two walks must both have served."""
    return {"sample_pool": len(unit_pool(rows)),
            "vet_state_unknown_rows": sum(1 for r in rows if isinstance(r, dict) and r.get(PAGE_VET_ERROR) is not None),
            "slugs_sha256": slug_digest(rows)}


def settle_units(src: Source, rows: list, attempts: list) -> None:
    src.rows = sorted(rows, key=lambda u: u.get("slug") or "")
    counts = unit_counts(src.rows)
    src.extra.update(reconciliation=attempts, **counts)
    if counts["vet_state_unknown_rows"]:
        src.partial(f"{counts['vet_state_unknown_rows']} of {len(src.rows)} rows came on a page that carried "
                    f"vet_state_error (kept on each as {PAGE_VET_ERROR}): their vet_state is UNKNOWN, not "
                    "never-checked")


def restated(name: str, entry: dict, rows: list) -> dict:
    """The detail_ fields a `name` entry states of the rows redaction left it: every count they determine, and the slug
    digest of each work-units walk. A walk that served the entry's own slugs takes their new digest; one that served
    others gets null, since its slugs are not kept and their digest could be of an address."""
    fields = {f"detail_{k}": v for k, v in recounted(name, rows).items()}
    was, now = entry.get("detail_slugs_sha256"), fields.get("detail_slugs_sha256")
    if name == "work-units" and was != now:
        fields["detail_reconciliation"] = [
            {**attempt, "walks": [{**walk, "slugs_sha256": now if walk["slugs_sha256"] == was else None}
                                  for walk in attempt["walks"]]}
            for attempt in entry["detail_reconciliation"]]
    return fields


def reconciliation_problem(entry: dict) -> str | None:
    """Why a work-units entry does not show a reconciled walk, or None. Read from the entry's own
    attempts and its recorded slug digest (which recount checks against the file), so status and
    verify recompute it: some attempt's two walks both served exactly the entry's units, as many
    as an overview row_count read around them."""
    attempts, rows, digest = entry.get("detail_reconciliation"), entry.get("rows"), entry.get("detail_slugs_sha256")
    if not isinstance(attempts, list) or not attempts or not is_count(rows) or not isinstance(digest, str):
        return "the entry records no reconciliation attempts, row count or slug digest"
    problems = [attempt_problem(attempt, rows, digest) for attempt in attempts]
    if any(problem is None for problem in problems):
        return None
    return f"no attempt reconciled the entry's {rows} units: " + "; ".join(str(p) for p in problems[-3:])


def card_subset(card: dict) -> dict:
    return {k: card.get(k) for k in PR_CARD_FIELDS}


def land_time_state(card: dict, cited_merged: bool) -> tuple[str, str | None]:
    """The card's merged_at_state by coord's own contract, and the reason when it is not `reading`.
    `cited_merged` is whether any citation of the PR reads `merged: true` in coord's citations answer
    (cited_land).

    merged_at is the land stamp scoped by land_stamp (coord's LandStampScope, successor_land.rs).
    coord counts a row as stamped on merge_commit_sha or merged_at alone (land_stamp_scope's
    has_stamp), so a scope can vouch for a land whose time it does not hold. By scope:
    - terminal and current_head: the stamp is this PR's land. merged_at is `reading`, and a null is
      UNKNOWN: the PR landed and coord holds no land time.
    - terminal_uncorroborated: coord serves the stamp and withholds confidence in it, since its land
      records may have aged out, or the stamp may be an earlier PR's land on a reused branch.
      merged_at is `uncorroborated`, and a null is UNKNOWN.
    - superseded_head: coord nulls merged_at and keeps the stamp in superseded_land, because it
      cannot corroborate that the CURRENT head landed. coord says that is "not proof of the opposite
      either": an unevaluable corroboration probe resolves here too. So the null is UNKNOWN.
    - none: coord holds no stamp. The null is UNKNOWN for a PR coord reports landed, since that PR
      landed and coord holds no land time for it: pr_state merged; GitHub's observed state merged;
      or a citation reading merged: true, which coord's citations read also gives a closed PR whose
      close_cause is a land cause (the dying-land shape coord counts as landed: work_unit_pr_citations.rs
      MERGED_ARM_WITH_DEPLOY_STATE and CLOSED_UNMERGED_ARM_WITH_DEPLOY_STATE). It is UNKNOWN for a PR
      carrying patch-id evidence (the card's landed_by_patch_id, tools.rs), which coord records only
      where a rebase of the branch onto its base yields nothing: by its verdict the PR landed by
      patch-id history (a claim coord vouches for only when base_on_github reads reachable), its
      commits reached the base and one was reverted since, or coord did not establish a land
      (PATCH_ID_VERDICTS); the reason names the probe facts coord recorded (PATCH_ID_FACTS).
      It is UNKNOWN for a closed PR: coord's own rebase-ff land pushes under rewritten shas, so GitHub
      reports a delivered PR as closed unmerged exactly as it reports an abandoned one, and coord probes
      for a content land only on a PR GitHub still reports open, recording nothing when the probe
      abstains. So a closed PR's absent land is "no proof of a content-land is on file", never "the
      content-land was disproved" (delivery_view.rs content_land_unprobed_gap), whatever its citations
      read. A card rebuilt from events is UNKNOWN (coord documents that null as UNKNOWN), and a
      merged_at under none contradicts the scope: UNKNOWN. So is a pr_state coord does not document
      (none, or a value other than open, draft, merged and closed). Otherwise, on an open or draft PR, the
      absence of a land is an observation only as of coord's last look at it: `reading` on a card
      coord verified within its freshness TTL (confidence fresh), `stale` on one it marks stale
      ("verified, but must be refreshed before acting": pr_merge/predicate.rs Confidence), and UNKNOWN
      on one it never verified (confidence unknown) or whose confidence it does not document.
      Confidence governs this scope alone: a stamped land does not un-happen, and an absent one is
      only as current as the look that found it absent.
    A land_stamp coord does not document is UNKNOWN."""
    stamp = card.get("land_stamp")
    merged_at = card.get("merged_at")
    if stamp not in LAND_STAMPS:
        return "UNKNOWN", (f"land_stamp {str(stamp)[:40]!r} is not a scope coord documents, so what merged_at "
                           "describes is UNKNOWN")
    if stamp == "superseded_head":
        if merged_at is not None:
            return "UNKNOWN", ("land_stamp superseded_head with merged_at set: coord nulls merged_at under that "
                               "scope, so the card contradicts its own scope")
        return "UNKNOWN", ("land_stamp superseded_head: coord cannot corroborate that the PR's current head landed "
                           "(its stamp describes another revision, kept in superseded_land), and that is not proof "
                           "the current head did not land: an unevaluable corroboration probe resolves here too")
    if stamp == "terminal_uncorroborated":
        if merged_at is None:
            return "UNKNOWN", "land_stamp terminal_uncorroborated says a stamp is served, and merged_at is null"
        return "uncorroborated", ("land_stamp terminal_uncorroborated: coord serves this stamp and withholds "
                                  "confidence in it (its land records may have aged out, or it may be an earlier "
                                  "PR's land on a reused branch)")
    if stamp in ("terminal", "current_head"):
        if merged_at is not None:
            return "reading", None
        return "UNKNOWN", (f"land_stamp {stamp}: coord vouches that this PR landed (its stamp can be a merge commit "
                           "alone), and merged_at is null: the land time is UNKNOWN")
    if merged_at is not None:
        return "UNKNOWN", ("land_stamp none says coord holds no stamp, and merged_at is set: the card contradicts "
                           "its own scope")
    if card.get("reconstructed_from_events"):
        return "UNKNOWN", "a card rebuilt from events with land_stamp none: coord documents its null merged_at as UNKNOWN"
    if card.get("pr_state") == "merged":
        return "UNKNOWN", "pr_state merged with merged_at null: the PR landed and coord holds no land time for it"
    if card.get("github_observed_state") == "merged":
        return "UNKNOWN", ("land_stamp none with merged_at null, and GitHub's observed state is merged: the PR landed "
                           "and coord holds no land time for it")
    if cited_merged:
        return "UNKNOWN", ("land_stamp none with merged_at null, and coord's citations read says merged: true, as it "
                           "does for a closed PR whose close_cause is a land cause (the dying-land shape coord counts "
                           "as landed): the PR landed and coord holds no land time for it")
    patch_id = card.get("landed_by_patch_id")
    if patch_id is not None:
        verdict = patch_id.get("verdict") if isinstance(patch_id, dict) else None
        means = PATCH_ID_VERDICTS.get(verdict) if isinstance(verdict, str) else None
        facts = ("; recorded " + ", ".join(f"{key} {str(patch_id[key])[:40] if key in patch_id else 'absent'}"
                                           for key in PATCH_ID_FACTS)) if isinstance(patch_id, dict) else ""
        return "UNKNOWN", (f"land_stamp none with merged_at null, and coord's patch-id evidence (landed_by_patch_id) "
                           f"reads verdict {str(verdict)[:40]!r}: "
                           + (means or "a verdict coord does not document, on evidence coord records only where a "
                                       "rebase of the branch onto its base yields nothing, so the PR may have landed")
                           + f"{facts}; coord holds no land time for it")
    if "closed" in (card.get("pr_state"), card.get("github_observed_state")):
        return "UNKNOWN", ("land_stamp none with merged_at null on a closed PR: coord's own rebase-ff land leaves a "
                           "delivered PR closed unmerged on GitHub, and coord probes for a content land only on a PR "
                           "GitHub still reports open, so it holds no proof either way (it cannot tell \"not landed\" "
                           "from \"we did not look\": delivery_view.rs content_land_unprobed_gap) and the PR may "
                           "have landed")
    if card.get("pr_state") not in ("open", "draft"):
        return "UNKNOWN", (f"land_stamp none with merged_at null on a card whose pr_state is "
                           f"{str(card.get('pr_state'))[:40]!r}, not a state coord documents (open, draft, merged or "
                           "closed), so the absence of a land is no observation")
    confidence = card.get("confidence")
    if confidence == "fresh":
        return "reading", None
    if confidence == "stale":
        return "stale", (f"land_stamp none with merged_at null on a card coord marks stale (last verified "
                         f"{str(card.get('last_verified_at'))[:40]}, past its freshness TTL): coord says such a card "
                         "must be refreshed before acting on, so this no-land was observed then, not at the take")
    return "UNKNOWN", (f"land_stamp none with merged_at null on a card whose confidence is {str(confidence)[:40]!r}: "
                       "coord never verified this PR against GitHub, or names a confidence it does not document, so "
                       "the absence of a land is no observation")


def cited_land(rows: list) -> set:
    """The cited PRs, as (repo, number), that a citation in an ok citations answer reads `merged: true`
    for. A true is kept under a degraded predicate, whose surviving arms still observe it
    (work_unit_pr_citations.rs mark_unevaluable_delivery_state). Any other value adds nothing:
    land_time_state labels a no-stamp card on the card's own fields, and a closed PR's false is no
    observation by coord's own contract (delivery_view.rs content_land_unprobed_gap). The take labels
    cards by it, and status and verify recount them by it."""
    merged: set = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("state") != "ok" or not isinstance(row.get("citations"), list):
            continue
        for cit in row["citations"]:
            if citation_kind(cit) == "pr" and cit.get("merged") is True:
                merged.add(cited_pr(cit))
    return merged


def label_land(card: dict, cited_merged: bool) -> None:
    """Write a read card's merged_at_state, and its reason when it is not `reading`."""
    card["merged_at_state"], why = land_time_state(card, cited_merged)
    if why is not None:
        card["merged_at_state_reason"] = why


def land_label_wrong(card: dict, cited_merged: bool) -> bool:
    """Whether a read card's recorded merged_at_state is not the one its fields and its PR's citations
    force, or the card carries a reason exactly when it should not."""
    state, why = land_time_state(card, cited_merged)
    return card.get("merged_at_state") != state or (why is None) != (card.get("merged_at_state_reason") is None)


def read_pr_cards(coord: Coord, pairs: list, workers: int) -> tuple[dict, int]:
    """Each cited PR's card, keyed (repo, number), and how many the re-read pass recovered. A read card
    is labelled with its merged_at_state by read_citations, once its PR's citations are known."""
    def one(pair):
        repo, number = pair
        card, err = coord.tool("coord_pr_status", {"repo": repo, "number": number})
        if err is not None or card is None:
            return {"state": "UNKNOWN", "error": (err or "no card")[:600], "read_at": now_iso()}
        sub = card_subset(card)
        sub["state"] = "ok"
        sub["read_at"] = now_iso()
        return sub

    def failed(pair, reason):
        return {"state": "UNKNOWN", "error": reason, "read_at": now_iso()}

    cards = fan_out(pairs, one, workers, "coord_pr_status", failed)
    recovered = reread_unknown(cards, pairs, one, max(1, workers // 4), "coord_pr_status", failed, coord,
                               "mcp:coord_pr_status")
    return dict(zip(pairs, cards, strict=True)), recovered


def answered_row(unit: dict, doc: dict, read: str) -> dict:
    """A per-unit read's 200 as the unit's row. coord resolved the slug to a unit id and names it in
    work_unit_id; an answer for another id than the walk served (the unit was re-created under its
    slug since) is not this unit's row, and is UNKNOWN."""
    if doc.get("work_unit_id") != unit.get("id"):
        return {"slug": unit["slug"], "work_unit_id": unit.get("id"), "state": "UNKNOWN",
                "answered_work_unit_id": doc.get("work_unit_id"),
                "error": f"the {read} answer names work unit {str(doc.get('work_unit_id'))[:60]}, and the walk "
                         f"served {unit.get('id')} under this slug: it was re-created since, or the door misread it"}
    row = dict(doc)
    row["slug"] = unit["slug"]
    row["state"] = "ok"
    return row


def per_unit_failure(unit, reason: str) -> dict:
    return {"slug": unit.get("slug") if isinstance(unit, dict) else None,
            "work_unit_id": unit.get("id") if isinstance(unit, dict) else None,
            "state": "UNKNOWN", "error": reason}


def coord_not_found(status: int | None, doc: object) -> bool:
    """Whether an answer is coord's own not-found for a work-unit slug: 404 with the body its
    work_unit_not_found() writes (work_unit_registry.rs), the one 404 the by-slug and citations reads give
    for a slug they cannot resolve. A 404 with any other body (a misrouted or renamed route) is not."""
    return status == 404 and isinstance(doc, dict) and doc.get("error") == NOT_FOUND_ERROR


def deleted_or_unknown(coord: Coord, unit: dict, read: str, doc: object) -> dict:
    """The row for a unit whose `read` answered 404: `deleted` when the unit's own read answers
    coord's not-found body (it was deleted after the walk served it), else UNKNOWN."""
    slug = unit["slug"]
    status, unit_doc = coord.get(f"/coord/agent-work-units/{urllib.parse.quote(slug, safe='')}",
                                 door="work-unit-by-slug")
    if coord_not_found(status, unit_doc):
        return {"slug": slug, "work_unit_id": unit.get("id"), "state": "deleted", "read_at": now_iso(),
                "note": f"its {read} read answered 404 and its own read coord's not-found body: the unit was deleted "
                        "after the walk served it"}
    which = "a 404 that is not coord's not-found body" if status == 404 else f"http {status}"
    return {"slug": slug, "work_unit_id": unit.get("id"), "state": "UNKNOWN", "http_status": 404,
            "error": f"the {read} read answered 404 and the unit's own read {which}: {str(unit_doc)[:200]}; "
                     f"{str(doc)[:300]}"}


def deletion_problem(entry: dict) -> str | None:
    """Why a per-unit source's deleted rows make it UNKNOWN, or None: the entry must count them, and
    more than MAX_DELETED_UNITS is a misrouted door rather than deletions."""
    deleted = entry.get("detail_units_deleted")
    if not is_count(deleted):
        return "the entry records no count of deleted units"
    if deleted > MAX_DELETED_UNITS:
        return (f"{deleted} units answered 404 to this read and to their own read, more than the "
                f"{MAX_DELETED_UNITS} deletions one run's read window plausibly holds: the door may be misrouted")
    return None


def card_rule(entry: dict) -> str | None:
    """Why citations is UNKNOWN on its PR cards' account, or None. The land stamps are part of the
    source: it is UNKNOWN when more than half the distinct cited PRs have no land time as of the
    take (an UNKNOWN card, or an ok card whose merged_at_state is UNKNOWN or stale: a stale no-land
    was observed before coord's freshness TTL), or when the coord_pr_status breaker was open as the
    card reads ended (the door was down, not a few PRs). An `uncorroborated` stamp is not counted as
    no land time, since coord serves it: it makes the source partial, and its count is recorded.
    Reads a manifest entry's detail_ fields, so status and verify recompute it."""
    if entry.get("detail_card_breaker_open") is not False:
        return ("the coord_pr_status breaker was open when the card reads ended"
                if entry.get("detail_card_breaker_open") else "the entry does not record the card breaker's state")
    distinct, unknown, land, stale = (entry.get("detail_distinct_prs"), entry.get("detail_pr_cards_unknown"),
                                      entry.get("detail_pr_cards_land_unknown"),
                                      entry.get("detail_pr_cards_land_stale"))
    if not (is_count(distinct) and is_count(unknown) and is_count(land) and is_count(stale)
            and is_count(entry.get("detail_pr_cards_land_uncorroborated"))):
        return "the entry records no PR-card counts"
    if (unknown + land + stale) * 2 > distinct:
        return (f"{unknown} cited PR cards UNKNOWN, {land} more with merged_at_state UNKNOWN and {stale} with "
                f"merged_at_state stale, of {distinct} cited PRs: more than half have no land time as of the take")
    return None


def cited_pr(cit: object) -> tuple[str, int] | None:
    """A citation's (repo, pr_number), or None when it does not name one."""
    if not isinstance(cit, dict):
        return None
    repo, number = cit.get("repo"), cit.get("pr_number")
    if isinstance(repo, str) and repo and isinstance(number, int) and not isinstance(number, bool):
        return repo, number
    return None


def citation_kind(cit: object) -> str:
    """`pr` (it names a repo and a PR number), `no_pr` (a branch-only citation: a repo and a null
    pr_number, so there is no card to read) or `malformed`."""
    if cited_pr(cit) is not None:
        return "pr"
    if isinstance(cit, dict) and cit.get("pr_number") is None and isinstance(cit.get("repo"), str) and cit["repo"]:
        return "no_pr"
    return "malformed"


def citation_counts(rows: list) -> dict:
    """The counts a citations entry records, recomputed from its rows: distinct cited PRs, their
    cards that are UNKNOWN, ok cards whose merged_at_state is UNKNOWN, ok cards whose stamp is
    uncorroborated and ok cards whose no-land is stale, ok cards whose recorded merged_at_state is
    not the one their fields and their PR's citations force (land_misjudged), PRs whose citations
    carry differing copies of the card (copies_differ), branch-only and malformed citations, deleted
    units, and units whose answer carried merged_degraded_reason. status and verify recount a
    published file with this."""
    cards: dict = {}
    copies_differ: set = set()
    no_pr = malformed = deleted = degraded = 0
    for row in rows:
        if isinstance(row, dict) and row.get("state") == "deleted":
            deleted += 1
        if not isinstance(row, dict) or row.get("state") != "ok" or not isinstance(row.get("citations"), list):
            continue
        if row.get("merged_degraded_reason") is not None:
            degraded += 1
        for cit in row["citations"]:
            kind = citation_kind(cit)
            if kind == "pr":
                key = cited_pr(cit)
                if key in cards and cards[key] != cit.get("coord_pr"):
                    copies_differ.add(key)
                cards.setdefault(key, cit.get("coord_pr"))
            elif kind == "no_pr":
                no_pr += 1
            else:
                malformed += 1
    read = {key: card for key, card in cards.items() if not row_unknown(card)}
    cited_merged = cited_land(rows)
    return {"distinct_prs": len(cards),
            "pr_cards_unknown": len(cards) - len(read),
            "pr_cards_land_unknown": sum(1 for card in read.values()
                                         if card.get("merged_at_state") not in ("reading", "uncorroborated", "stale")),
            "pr_cards_land_uncorroborated": sum(1 for card in read.values()
                                                if card.get("merged_at_state") == "uncorroborated"),
            "pr_cards_land_stale": sum(1 for card in read.values() if card.get("merged_at_state") == "stale"),
            "pr_cards_land_misjudged": sum(1 for key, card in read.items()
                                           if land_label_wrong(card, key in cited_merged)),
            "pr_cards_copies_differ": len(copies_differ),
            "citations_no_pr": no_pr, "citations_malformed": malformed, "units_deleted": deleted,
            "units_merged_degraded": degraded}


def verdict_counts(rows: list) -> dict:
    """The counts a verdicts entry records, recomputed from its rows. units_read and
    units_with_verdicts count the rows that were read: an UNKNOWN row is neither "has verdicts"
    nor "has none"."""
    read_rows = [r for r in rows if isinstance(r, dict) and r.get("state") == "ok"]
    return {"units_read": len(read_rows), "units_with_verdicts": sum(1 for r in read_rows if r.get("verdicts")),
            "degraded_rows": sum(1 for r in rows if isinstance(r, dict) and r.get("degraded")),
            "units_deleted": sum(1 for r in rows if isinstance(r, dict) and r.get("state") == "deleted")}


def tip_counts(rows: list) -> dict:
    """The counts a tips entry records, recomputed from its rows: the verify gate's pool, the rows
    read through a superseded_by chain, the UNKNOWN rows by cause, and the ids by where they were
    named (a row's id_sources)."""
    causes: dict[str, int] = {}
    for row in rows:
        if isinstance(row, dict) and row.get("state") != "ok":
            cause = str(row.get("cause", "unanswered"))
            causes[cause] = causes.get(cause, 0) + 1
    return {"sample_pool": len(tip_pool(rows)),
            "followed_superseded": sum(1 for r in rows if isinstance(r, dict) and r.get("followed")),
            "unknown_by_cause": causes,
            "ids_by_source": {label: sum(1 for r in rows if isinstance(r, dict)
                                         and isinstance(r.get("id_sources"), list) and label in r["id_sources"])
                              for label in TIP_ID_SOURCES}}


def intake_class_counts(rows: list) -> dict[str, int]:
    """The repos read ok whose served intake class is UNKNOWN, by coord's reason."""
    classes: dict[str, int] = {}
    for row in rows:
        if isinstance(row, dict) and row.get("state") == "ok" and row.get("intake_class") == "UNKNOWN":
            reason = str(row.get("intake_class_reason") or "no reason")
            classes[reason] = classes.get(reason, 0) + 1
    return classes


def read_citations(coord: Coord, units: list, workers: int, mcp_workers: int) -> tuple[Source, list]:
    """The citations source, and the repos its rows cite (branch-only citations included)."""
    src = Source("citations",
                 "GET /coord/agent-work-units/:slug/citations (coord_work_unit_list_citations) per unit, a 404 "
                 "confirmed by GET /coord/agent-work-units/:slug answering coord's not-found body; each cited PR's land fields "
                 "from coord_pr_status (POST /mcp), merged_at = coord's land stamp, merged_at_state whether "
                 "coord's contract makes it a reading (reading, uncorroborated, stale or UNKNOWN)")

    def one(unit):
        slug = unit["slug"]
        status, doc = coord.get(f"/coord/agent-work-units/{urllib.parse.quote(slug, safe='')}/citations",
                                door="citations")
        if status == 200 and isinstance(doc, dict) and isinstance(doc.get("citations"), list):
            return answered_row(unit, doc, "citations")
        if status == 404:
            return deleted_or_unknown(coord, unit, "citations", doc)
        return {"slug": slug, "work_unit_id": unit.get("id"), "state": "UNKNOWN",
                "http_status": status, "error": str(doc)[:600]}

    rows = fan_out(units, one, workers, "citations", per_unit_failure)
    recovered = reread_unknown(rows, units, one, max(1, workers // 4), "citations", per_unit_failure, coord,
                               "citations")
    ok_citations = [c for r in rows if r["state"] == "ok" for c in r["citations"]]
    pairs = sorted({pr for c in ok_citations if (pr := cited_pr(c))})
    repos = sorted({c["repo"] for c in ok_citations if citation_kind(c) != "malformed"})
    log(f"citations: {len(pairs)} distinct cited PRs in {len(repos)} repos")
    cards, cards_recovered = read_pr_cards(coord, pairs, mcp_workers)
    cited_merged = cited_land(rows)
    for key, card in cards.items():
        if not row_unknown(card):
            label_land(card, key in cited_merged)
    for cit in ok_citations:
        if not isinstance(cit, dict):
            continue
        kind = citation_kind(cit)
        if kind == "pr":
            key = cited_pr(cit)
            assert key is not None
            cit["coord_pr"] = cards[key]
        elif kind == "no_pr":
            cit["coord_pr"] = {"state": "no_pr", "note": "a branch-only citation names no PR, so there is no card"}
        else:
            cit["coord_pr"] = {"state": "UNKNOWN", "error": "not a (repo, pr_number) citation"}
    src.rows = sorted(rows, key=lambda r: r.get("slug") or "")
    src.settle_rows("units' citations")
    counts = citation_counts(src.rows)
    src.extra = {**counts, "rows_recovered_on_reread": recovered, "pr_cards_recovered_on_reread": cards_recovered,
                 "card_breaker_open": coord.breaker_open("mcp:coord_pr_status")}
    deletion = deletion_problem({"detail_units_deleted": counts["units_deleted"]})
    if deletion is not None:
        src.unknown(deletion)
    why = card_rule({f"detail_{k}": v for k, v in src.extra.items()})
    if why is not None:
        src.unknown(f"{why}: the land stamps are part of this source")
    else:
        if counts["pr_cards_unknown"]:
            src.partial(f"{counts['pr_cards_unknown']} of {len(pairs)} cited PR card(s) coord could not serve: "
                        "their citations carry coord_pr.state UNKNOWN")
        if counts["pr_cards_land_unknown"]:
            src.partial(f"{counts['pr_cards_land_unknown']} of {len(pairs)} cited PR card(s) carry a merged_at "
                        "that coord's contract does not make a reading: merged_at_state UNKNOWN, each with its "
                        "merged_at_state_reason")
    if counts["pr_cards_land_uncorroborated"]:
        src.partial(f"{counts['pr_cards_land_uncorroborated']} of {len(pairs)} cited PR card(s) carry a land stamp "
                    "coord serves under land_stamp terminal_uncorroborated, confidence withheld: merged_at_state "
                    "uncorroborated, and a lead time computed from one inherits that caveat")
    if counts["pr_cards_land_stale"]:
        src.partial(f"{counts['pr_cards_land_stale']} of {len(pairs)} cited PR card(s) hold no land on a card coord "
                    "marks stale: merged_at_state stale, each with its last_verified_at, a no-land observed before "
                    "coord's freshness TTL that coord says must be refreshed before acting on")
    if counts["units_merged_degraded"]:
        src.partial(f"{counts['units_merged_degraded']} unit(s)' citations answers carried merged_degraded_reason: "
                    "coord's merged predicate ran degraded, so a false `merged` on their citations is UNKNOWN, not "
                    "an observation")
    if counts["citations_malformed"]:
        src.partial(f"{counts['citations_malformed']} citation(s) name neither a PR nor a branch: coord_pr UNKNOWN")
    return src.finish(), repos


def read_verdicts(coord: Coord, units: list, workers: int) -> Source:
    src = Source("verdicts", "GET /coord/verification/verdicts?work_unit_slug= per unit (device JWT), a 404 "
                             "(work_unit_not_found) confirmed by GET /coord/agent-work-units/:slug answering coord's not-found body")

    def one(unit):
        slug = unit["slug"]
        status, doc = coord.get("/coord/verification/verdicts", {"work_unit_slug": slug}, door="verdicts")
        if status == 200 and isinstance(doc, dict) and doc.get("degraded") is True:
            # coord could not look (its verdict store is not provisioned): verdicts null, never [].
            return {"slug": slug, "work_unit_id": unit.get("id"), "state": "UNKNOWN", "degraded": True,
                    "degraded_reason": str(doc.get("reason"))[:600]}
        if status == 200 and isinstance(doc, dict) and isinstance(doc.get("verdicts"), list):
            return answered_row(unit, doc, "verdicts")
        if status == 404:
            return deleted_or_unknown(coord, unit, "verdicts", doc)
        return {"slug": slug, "work_unit_id": unit.get("id"), "state": "UNKNOWN",
                "http_status": status, "error": str(doc)[:600]}

    rows = fan_out(units, one, workers, "verdicts", per_unit_failure)
    recovered = reread_unknown(rows, units, one, max(1, workers // 4), "verdicts", per_unit_failure, coord,
                               "verdicts")
    src.rows = sorted(rows, key=lambda r: r.get("slug") or "")
    src.settle_rows("units' verdicts")
    src.extra = {**verdict_counts(src.rows), "rows_recovered_on_reread": recovered}
    deletion = deletion_problem({"detail_units_deleted": src.extra["units_deleted"]})
    if deletion is not None:
        src.unknown(deletion)
    return src.finish()


def read_document(coord: Coord, name: str, door: str, path: str, params: dict | None) -> Source:
    src = Source(name, door)
    src.query = params or {}
    status, doc = coord.get(path, params)
    if status == 200 and isinstance(doc, dict):
        src.rows = [doc]
        if doc.get("degraded") is True:
            # A degraded answer's numbers are nulls meaning "could not look", not a reading.
            src.unknown(f"coord answered degraded: {str(doc.get('reason'))[:300]}")
    else:
        src.unknown(f"http {status}: {str(doc)[:300]}")
    return src.finish()


def body_digest(finding: dict) -> str:
    """The sha256 of the finding's body as canonical ASCII JSON, so a null, an empty string, a string
    and a body of another type each hash differently (and a lone surrogate cannot fail the encode).
    A finding with no body key hashes as a null one."""
    return sha256(json.dumps(finding.get("body"), sort_keys=True, ensure_ascii=True,
                             separators=(",", ":")).encode("ascii"))


def read_finding(coord: Coord, finding_id: str) -> dict:
    """One finding by id, superseded_by followed. An UNKNOWN result names its `cause`:
    `unanswered` (no 200), `unavailable` (coord.findings not provisioned), `malformed` (a 200 whose
    body holds no findings list, or an empty page whose superseded_by is absent or not what coord
    serves there, a finding uuid or null: findings.rs superseded_by_for_answer), `wrong_row` (coord
    answered rows for other ids only), `not_visible` (an empty page with superseded_by null) or
    `chain_too_long`."""
    followed: list = []
    current = finding_id
    for _ in range(10):
        status, doc = coord.get("/coord/agent-findings", {"finding_id": current}, door="findings-by-id")
        if status != 200 or not isinstance(doc, dict):
            return {"state": "UNKNOWN", "cause": "unanswered", "reason": f"http {status}: {str(doc)[:300]}",
                    "followed": followed}
        if doc.get("available") is False:
            return {"state": "UNKNOWN", "cause": "unavailable",
                    "reason": "coord answered available: false (coord.findings is not provisioned)",
                    "followed": followed}
        found = doc.get("findings")
        if not isinstance(found, list):
            return {"state": "UNKNOWN", "cause": "malformed",
                    "reason": f"a 200 whose body holds no findings list: {str(doc)[:200]}", "followed": followed}
        found = [r for r in found if isinstance(r, dict)]
        match = next((r for r in found if r.get("finding_id") == current), None)
        if match is not None:
            return {"state": "ok", "finding": match, "followed": followed, "body_sha256": body_digest(match)}
        if found:
            return {"state": "UNKNOWN", "cause": "wrong_row",
                    "reason": f"coord answered {len(found)} row(s) for finding_id {current}, none of them that id",
                    "followed": followed}
        if "superseded_by" not in doc:
            return {"state": "UNKNOWN", "cause": "malformed",
                    "reason": f"an empty by-id page with no superseded_by: {str(doc)[:200]}", "followed": followed}
        nxt = doc["superseded_by"]
        if nxt is None:
            return {"state": "UNKNOWN", "cause": "not_visible", "reason": "empty page with superseded_by null",
                    "followed": followed}
        if not isinstance(nxt, str) or not UUID_RE.match(nxt):
            return {"state": "UNKNOWN", "cause": "malformed",
                    "reason": f"an empty by-id page whose superseded_by is not a finding uuid: {str(nxt)[:120]!r}",
                    "followed": followed}
        followed.append(nxt)
        current = nxt
    return {"state": "UNKNOWN", "cause": "chain_too_long", "reason": "supersession chain longer than 10",
            "followed": followed}


def window(coord: Coord, params: dict, newest_page_only: bool = False) -> tuple[list | None, dict]:
    """One findings window, newest first, walked page by page: coord's next_cursor is passed back verbatim with the
    same filters until a page says truncated false. None when page 1 could not be read, or coord said available:
    false. meta["incomplete"] is None when the window was read whole, else why it was not; the rows read before a
    walk stopped are kept, each once. A row that is not an object is dropped, counted in meta["rows_not_objects"], and
    leaves the window not whole. A page is the last one when it serves no next_cursor and says truncated false, or does
    not carry truncated at all and is short of the cap.

    A walk is not a snapshot: a row superseded mid-walk leaves the unread pages, and its correction, like any newer
    row, lands ahead of the cursor. So after a walk of more than one page, page 1 is read again and its new rows
    are added; if that page is not the last and none of its rows had been read, more may lie between it and the walk.

    `newest_page_only` reads page 1 alone, for a caller that wants only the newest row; there meta["incomplete"]
    says how much was read, not that a read failed."""
    query = dict(params, limit=str(WINDOW_PAGE_CAP))
    meta: dict = {"query": query, "read_at": now_iso(), "pages": 0, "incomplete": None}
    rows: list = []
    seen: set = set()

    def page(cursor: str | None) -> tuple[dict | None, str | None]:
        """One page, or why it could not be read."""
        status, doc = coord.get("/coord/agent-findings", query if cursor is None else dict(query, cursor=cursor))
        if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get("findings"), list):
            return None, f"http {status}: {str(doc)[:300]}"
        if doc.get("available") is False:
            return None, "coord answered available: false (coord.findings is not provisioned)"
        for row in doc["findings"]:
            if not isinstance(row, dict):
                meta["rows_not_objects"] = meta.get("rows_not_objects", 0) + 1
                continue
            fid = row.get("finding_id")
            if isinstance(fid, str):
                if fid in seen:
                    continue
                seen.add(fid)
            rows.append(row)
        return doc, None

    def last(doc: dict) -> bool:
        """An answer that does not say whether it was cut was not, when it is short of the cap. A truncated that is
        there and is not false (null among them) does not say the page was the last."""
        if doc.get("next_cursor") is not None:
            return False
        if "truncated" in doc:
            return doc["truncated"] is False
        return len(doc["findings"]) < meta["page_cap"]

    cursor: str | None = None
    used: set = set()
    while True:
        doc, error = page(cursor)
        if doc is None:
            if meta["pages"] == 0:
                meta["error"] = error
                return None, meta
            meta["incomplete"] = f"page {meta['pages'] + 1} could not be read ({error})"
            break
        meta["pages"] += 1
        if meta["pages"] == 1:
            # coord clamps the limit and echoes the one it used
            echoed = doc.get("limit")
            meta["page_cap"] = echoed if is_count(echoed) and echoed > 0 else WINDOW_PAGE_CAP
            meta["limit_echoed"] = echoed
        if last(doc):
            break
        nxt = doc.get("next_cursor")
        if newest_page_only:
            meta["incomplete"] = "only the newest page was asked for"
            break
        if nxt is not None and (not isinstance(nxt, str) or not nxt):
            meta["incomplete"] = f"page {meta['pages']} served a next_cursor that is not a cursor"
            break
        if nxt is None:
            why = (f"page {meta['pages']} answered truncated {str(doc['truncated'])[:20]}" if "truncated" in doc
                   else f"it filled coord's {meta['page_cap']}-row page")
            meta["incomplete"] = f"{why}, and coord served no next_cursor"
            break
        if nxt in used:
            meta["incomplete"] = f"page {meta['pages']} served a next_cursor already followed"
            break
        if meta["pages"] >= WINDOW_MAX_PAGES:
            meta["incomplete"] = f"it was still truncated after {WINDOW_MAX_PAGES} pages"
            break
        used.add(nxt)
        cursor = nxt
    if meta["pages"] > 1:
        before = len(rows)
        doc, error = page(None)
        meta["rows_added_on_reread"] = len(rows) - before
        if doc is None:
            meta["incomplete"] = meta["incomplete"] or f"page 1 could not be read again after the walk ({error})"
        elif meta["rows_added_on_reread"] >= meta["page_cap"]:
            meta["incomplete"] = meta["incomplete"] or "every row of page 1 was new when it was read again after the walk"
        elif not last(doc) and meta["rows_added_on_reread"] == len(doc["findings"]):
            meta["incomplete"] = meta["incomplete"] or ("page 1, read again after the walk, was not the last page and "
                                                        "held no row already read")
    if meta.get("rows_not_objects"):
        meta["incomplete"] = meta["incomplete"] or "coord served a row that is not an object"
    meta["rows"] = len(rows)
    return rows, meta


def evidence_list(row: dict, key: str) -> list | None:
    """The row's artifact_refs.evidence.<key> list, or None when the row carries no such list."""
    refs = row.get("artifact_refs")
    evidence = refs.get("evidence") if isinstance(refs, dict) else None
    ids = evidence.get(key) if isinstance(evidence, dict) else None
    return ids if isinstance(ids, list) else None


def read_tips(coord: Coord, prev_ids: list, prev_gap: dict | None, workers: int) -> Source:
    """`prev_gap` is None when the ids carried along the chain are whole, else where the chain first
    lost ids ({"since": <that snapshot's date>, "cause": <why>}). It is recorded as chain_gap and
    carried unchanged by every later snapshot: a gap is permanent for its chain. Each reason the
    union of ids is not known whole is recorded in union_gaps ([] when it is whole): that, not the
    entry's state, is what the next snapshot's load_prev starts a gap from."""
    src = Source("tips", "ids from the overlord-tips head (evidence.findings + .adjacent), DOSSIER-CONTRIB rows on "
                         f"topic {TIPS_TOPIC} (evidence.findings), the resource_keys={TIPS_RESOURCE_KEY} window and "
                         "the ids carried along the chain; each read by GET /coord/agent-findings?finding_id= "
                         "(coord_recent_findings by id), superseded_by followed")
    sources: dict[str, set] = {}
    not_uuid: dict[str, int] = {}
    missing_lists: list[str] = []
    union_gaps: list[str] = []

    def lost(reason: str) -> None:
        """A reason the union of ids is not known whole: tips is UNKNOWN, and a chain gap starts here."""
        union_gaps.append(reason)
        src.unknown(reason)

    def add(ids, label):
        for fid in ids:
            if isinstance(fid, str) and UUID_ANY_CASE_RE.match(fid):
                sources.setdefault(fid.lower(), set()).add(label)
            else:
                not_uuid[label] = not_uuid.get(label, 0) + 1

    def add_evidence(row: dict, key: str, label: str) -> None:
        ids = evidence_list(row, key)
        if ids is None:
            missing_lists.append(f"{row.get('finding_id')} carries no artifact_refs.evidence.{key} list")
        else:
            add(ids, label)

    dossier_rows, dossier_meta = window(coord, {"topic": TIPS_TOPIC})
    key_rows, key_meta = window(coord, {"resource_keys": TIPS_RESOURCE_KEY})
    src.query = {"dossier_window": dossier_meta, "resource_key_window": key_meta}
    if dossier_rows is None:
        lost(f"the dossier topic window could not be read ({dossier_meta.get('error')}), so the head's and the "
             "contributions' evidence ids are missing from the union")
    else:
        if dossier_meta["incomplete"] is not None:
            lost(f"the dossier topic window was not read whole: {dossier_meta['incomplete']}. Older contributions may "
                 "be missing from the union")
        heads = [r for r in dossier_rows if titled(r, TIPS_HEAD_PREFIX)]
        contribs = [r for r in dossier_rows if titled(r, TIPS_CONTRIB_PREFIX)]
        head, sound = newest(heads)
        if head is None:
            lost("no overlord-tips head in the dossier topic window")
        else:
            if not sound:
                lost(f"{len(heads)} overlord-tips heads, not every one with a created_at that parses, so the newest "
                     "cannot be chosen")
            add_evidence(head, "findings", "head")
            add_evidence(head, "adjacent", "head_adjacent")
            src.extra["head_id"] = head.get("finding_id")
            src.extra["older_heads_in_window"] = sorted(str(h.get("finding_id")) for h in heads if h is not head)
        for contrib in contribs:
            add_evidence(contrib, "findings", "contrib")
        src.extra["contrib_ids"] = sorted(str(c.get("finding_id")) for c in contribs)
        if missing_lists:
            lost("the ids a head or contribution names are not known: " + "; ".join(missing_lists[:5]))
    if key_rows is None:
        lost(f"the resource-key window could not be read ({key_meta.get('error')}); its ids are missing from the "
             "union")
    else:
        if key_meta["incomplete"] is not None:
            lost(f"the resource-key window was not read whole: {key_meta['incomplete']}. Older rows may be missing "
                 "from the union")
        add([r.get("finding_id") for r in key_rows], "resource_key_window")
    add(prev_ids, "previous_snapshot")
    src.extra["chain_gap"] = prev_gap
    if prev_gap is not None:
        lost(f"the ids carried along the chain may be incomplete since the {prev_gap.get('since')} snapshot: "
             f"{prev_gap.get('cause')}. A gap is permanent for its chain: only a new chain (take --first, then "
             "status --new-chain) starts whole")
    src.extra["union_gaps"] = union_gaps
    ids = sorted(sources)

    def one(fid):
        result = read_finding(coord, fid)
        result["requested_id"] = fid
        result["id_sources"] = sorted(sources[fid])
        return result

    def failed(fid, reason):
        return {"state": "UNKNOWN", "cause": "unanswered", "reason": reason, "followed": [],
                "requested_id": fid, "id_sources": sorted(sources[fid])}

    src.rows = fan_out(ids, one, workers, "tips", failed)
    src.extra["rows_recovered_on_reread"] = reread_unknown(src.rows, ids, one, max(1, workers // 4), "tips", failed,
                                                           coord, "findings-by-id", again=finding_unanswered)
    counts = tip_counts(src.rows)
    src.extra.update(counts)
    src.settle_rows("tip ids (by cause: " + ", ".join(f"{k} {v}" for k, v in sorted(counts["unknown_by_cause"].items()))
                    + ")")
    src.extra["ids_not_uuid"] = not_uuid
    if not_uuid:
        src.partial(f"{sum(not_uuid.values())} named id(s) are not uuids and were not read, by where they were "
                    "named: " + ", ".join(f"{k} {v}" for k, v in sorted(not_uuid.items())))
    return src.finish()


def walk_offset(coord: Coord, path: str, list_key: str, limit: int) -> tuple[list, dict, str | None]:
    rows: list = []
    offset = 0
    total = None
    pages = 0
    while True:
        status, doc = coord.get(path, {"limit": str(limit), "offset": str(offset)})
        if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get(list_key), list):
            return rows, {"pages": pages, "total_matching": total}, f"offset {offset}: http {status}: {str(doc)[:300]}"
        pages += 1
        page = doc[list_key]
        total = doc.get("total_matching", total)
        rows.extend(page)
        offset += len(page)
        if not page or not doc.get("truncated") or (isinstance(total, int) and offset >= total):
            return rows, {"pages": pages, "total_matching": total}, None
        if pages > 1000:
            return rows, {"pages": pages, "total_matching": total}, "more than 1000 pages"


def intervention_key(row: dict) -> str:
    """The chain id. Each item is one chain with its newest row flattened in, so the row's own `id`
    changes when the chain grows; `intervention_id` does not."""
    key = row.get("intervention_id")
    return str(key) if key is not None else "row:" + canonical_line(row)


def history_not_whole(rows: list) -> int:
    """Intervention chains whose history coord did not serve whole: it serves a chain's newest 50
    rows, and history_truncated true says older ones were left out (mcp/tools.rs). A row that
    does not say false is not known whole, so it counts too."""
    return sum(1 for r in rows if not isinstance(r, dict) or r.get("history_truncated") is not False)


def read_interventions(coord: Coord) -> Source:
    src = Source("interventions", "GET /coord/overlord/interventions (coord_overlord_interventions), limit=200, "
                                  "offset paging until total_matching; one row per intervention_id chain")
    src.query = {"limit": 200}
    unique: dict = {}
    for attempt in range(1, 4):
        rows, meta, err = walk_offset(coord, "/coord/overlord/interventions", "interventions", 200)
        unique = {intervention_key(r): r for r in rows if isinstance(r, dict)}
        total = meta.get("total_matching")
        meta.update({"attempt": attempt, "rows": len(rows), "unique": len(unique), "error": err})
        src.extra.setdefault("attempts", []).append(meta)
        log(f"interventions attempt {attempt}: {len(unique)} unique of total_matching {total}; {err or 'complete'}")
        if err is None and isinstance(total, int) and len(unique) == total == len(rows):
            break
    else:
        src.unknown("the paged chains never equalled total_matching with no chain served twice (chains were added "
                    "or grew mid-walk, or a page failed)")
    src.rows = sorted(unique.values(), key=intervention_key)
    cut = src.extra["history_not_whole"] = history_not_whole(src.rows)
    if cut:
        src.partial(f"{cut} chains whose history coord did not serve whole (history_truncated not false: coord "
                    "serves a chain's newest 50 rows), so their older rows are not in the file")
    return src.finish()


def alert_order(row: dict) -> tuple:
    rid = row.get("id")
    return (0, rid, "") if isinstance(rid, int) else (1, 0, str(rid))


def read_red_main(coord: Coord) -> Source:
    src = Source("red-main", "GET /coord/alerts?kind=red_main&include_resolved=true (red-main episodes, resolved "
                             "included), limit=200, cursor paging until next_cursor is null")
    params = {"kind": "red_main", "include_resolved": "true", "limit": "200"}
    src.query = dict(params)
    for attempt in range(1, 4):
        rows: list = []
        cursor = None
        total = None
        err = None
        pages = 0
        while True:
            query = dict(params)
            if cursor:
                query["cursor"] = cursor
            status, doc = coord.get("/coord/alerts", query)
            if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get("alerts"), list):
                err = f"page {pages + 1}: http {status}: {str(doc)[:300]}"
                break
            pages += 1
            if pages == 1:
                total = doc.get("total_count")
                # coord reports, and does not reject, a requested kind that matches neither its registry
                # nor its live table; null means it could not tell. Only [] makes a count of red_main a reading.
                if doc.get("unknown_kinds") != []:
                    err = (f"coord answered unknown_kinds {str(doc.get('unknown_kinds'))[:80]}: whether kind red_main "
                           "matches any alert is not established, so its count is not a reading")
                    break
            rows.extend(doc["alerts"])
            cursor = doc.get("next_cursor")
            if not cursor:
                break
            if pages > 1000:
                err = "more than 1000 pages"
                break
        unique = {str(r.get("id")): r for r in rows if isinstance(r, dict)}
        src.extra.setdefault("attempts", []).append({"attempt": attempt, "pages": pages, "rows": len(rows),
                                                     "unique": len(unique), "total_count": total, "error": err})
        log(f"red-main attempt {attempt}: {len(unique)} unique of total_count {total}; {err or 'complete'}")
        if err is None and isinstance(total, int) and len(unique) == total:
            src.rows = sorted(unique.values(), key=alert_order)
            return src.finish()
    src.rows = sorted(unique.values(), key=alert_order)
    src.unknown("the paged alerts never equalled total_count with every page read (a page failed, coord did not "
                "establish the kind, or episodes opened mid-walk); total_count null is UNKNOWN, never zero"
                + (f". The last attempt: {err}" if err else ""))
    return src.finish()


def served_intake_class(row: dict) -> tuple[str, str | None]:
    """The served repo_intake verdict and, when coord could not settle it, coord's reason."""
    intake = row.get("repo_intake")
    if not isinstance(intake, dict) or not isinstance(intake.get("verdict"), str):
        return "UNKNOWN", "no repo_intake verdict in the answer"
    verdict = intake["verdict"]
    return verdict, (str(intake.get("reason")) if verdict == "UNKNOWN" else None)


def read_intake(coord: Coord, repos: list, workers: int, cited_repos_gap: str | None) -> Source:
    """`cited_repos_gap` is None when every unit's citations were read, else why the repo set is
    incomplete: then the rows read are kept and the source is UNKNOWN."""
    src = Source("intake", "GET /coord/launch-budget?repo= (coord_query_launch_budget) per cited repo; "
                           "repo_intake is the intake class read at snapshot time")
    if cited_repos_gap is not None:
        src.unknown(f"the cited-repo set is incomplete ({cited_repos_gap}), so repos cited only by an "
                    "unread unit are missing from this file")

    def one(repo):
        status, doc = coord.get("/coord/launch-budget", {"repo": repo}, door="launch-budget")
        if status == 200 and isinstance(doc, dict):
            row = {"repo": repo, "state": "ok", "read_at": now_iso(), "repo_intake": doc.get("repo_intake"),
                   "verdict": doc.get("verdict"), "basis": doc.get("basis"), "reason": doc.get("reason")}
            row["intake_class"], row["intake_class_reason"] = served_intake_class(row)
            return row
        return {"repo": repo, "state": "UNKNOWN", "http_status": status, "error": str(doc)[:600]}

    def failed(repo, reason):
        return {"repo": repo, "state": "UNKNOWN", "error": reason}

    def unsettled(row: object) -> bool:
        """A row coord could not read, or read with a verdict it could not settle for a reason that may pass."""
        if row_unknown(row):
            return True
        assert isinstance(row, dict)
        return row["intake_class"] == "UNKNOWN" and row["intake_class_reason"] not in INTAKE_DETERMINISTIC_UNKNOWN

    rows = fan_out(repos, one, workers, "intake", failed)
    src.extra["rows_settled_on_reread"] = reread_unknown(rows, repos, one, max(1, workers // 4), "intake", failed,
                                                         coord, "launch-budget", again=unsettled)
    src.rows = sorted(rows, key=lambda r: r["repo"])
    src.settle_rows("cited repos' intake")
    classes = intake_class_counts(src.rows)
    src.extra["intake_class_unknown_by_reason"] = classes
    if classes:
        src.partial(f"{sum(classes.values())} repo(s) whose served intake class is UNKNOWN, by coord's reason: "
                    + ", ".join(f"{k} {v}" for k, v in sorted(classes.items())))
    return src.finish()


def voiding_warning(warnings: object) -> str | None:
    """Why a predicate check's warnings make its verdict no answer, or None. coord's check core turns
    an evaluation that errored into `open` with no reason, and adds the initial_eval_failed_open:
    warning (gates.rs check_predicate_core); a warning read `not_usable` marks a verdict coord says
    cannot be used. Each warning renders `<prefix> [<reading>] <text>` (registration_warning.rs),
    and coord serves the list on every check, so a missing list, or a warning of another shape, is
    no answer either."""
    if not isinstance(warnings, list):
        return f"warnings {str(warnings)[:60]}, not a list"
    for warning in warnings:
        head = WARNING_HEAD_RE.match(warning) if isinstance(warning, str) else None
        if head is None or head.group(1) == FAILED_OPEN_PREFIX or head.group(2) == "not_usable":
            return f"the warning {str(warning)[:160]!r}"
    return None


def served_held_count(coord: Coord) -> tuple[int | None, str, dict]:
    """The served sql_count, found by bisecting `gte n` (cleared iff count >= n); how it was found;
    and the probes: how many evaluations were sent, and when the first and the last were.

    Only a bare `open` (initial_verdict_reason null) is a "count < n". coord flattens an
    Indeterminate evaluation (a failed or timed-out query) to `open` WITH a reason, and that
    is no answer at all: the bisection stops and the count is UNKNOWN. A verdict beside a warning
    voiding_warning names is no answer either. Every probe is a separate
    live evaluation, and the population can move between two of them, so the count is a reading
    over the probe window, not one instant's count."""
    sent: list[str] = []

    def probes() -> dict:
        return {"evaluations": len(sent), "first_sent_at": sent[0] if sent else None,
                "last_sent_at": sent[-1] if sent else None}

    def gte(n: int) -> tuple[bool | None, str]:
        sent.append(now_iso())
        result, err = coord.tool("coord_check_gate_predicate", {
            "predicate": {"kind": "sql_count", "query_id": HELD_QUERY_ID, "op": "gte", "n": n}})
        if err is not None or result is None:
            return None, f"gte {n}: {err or 'no result'}"
        if not result.get("valid"):
            return None, f"gte {n}: predicate rejected: {str(result.get('rejection'))[:200]}"
        verdict, reason = result.get("initial_verdict"), result.get("initial_verdict_reason")
        void = voiding_warning(result.get("warnings"))
        if void is not None:
            return None, f"gte {n}: {verdict}, beside {void}, which is not a count"
        if verdict == "cleared":
            return True, ""
        if verdict == "open" and reason is None:
            return False, ""
        return None, f"gte {n}: {verdict} ({str(reason)[:200]}), which is not a count"

    zero, why = gte(0)
    if zero is not True:
        return None, f"gte 0 did not clear, so the query itself did not answer: {why or 'open'}", probes()
    lo, hi = 0, 1
    while True:
        ok, why = gte(hi)
        if ok is None:
            return None, why, probes()
        if not ok:
            break
        lo, hi = hi, hi * 2
        if hi > 1_000_000:
            return None, "count above 1,000,000; bisection stopped", probes()
    while hi - lo > 1:
        mid = (lo + hi) // 2
        ok, why = gte(mid)
        if ok is None:
            return None, why, probes()
        lo, hi = (mid, hi) if ok else (lo, mid)
    return lo, f"gte {lo} cleared and gte {lo + 1} stayed open with no reason (a definite open)", probes()


def read_held_rows(coord: Coord, workers: int) -> Source:
    src = Source("held-rows", f"the newest {JOURNAL_TOPIC} row (by parsed created_at)'s artifact_refs.held[] of "
                              "class at_cap, each read by GET /coord/agent-findings?finding_id=; beside it, recorded "
                              f"and not compared: the served floor sql_count {HELD_QUERY_ID} via "
                              "coord_check_gate_predicate (POST /mcp)")
    journals, meta = window(coord, {"topic": JOURNAL_TOPIC}, newest_page_only=True)
    src.query = {"journal_window": meta}
    if journals is None:
        src.unknown(f"the findings-steward journal window could not be read ({meta.get('error')})")
        return src.finish()
    if meta.get("rows_not_objects"):
        src.unknown("the findings-steward journal window served a row that is not an object, so which row is the newest "
                    "is UNKNOWN")
    journal, sound = newest(journals)
    if journal is None:
        src.unknown("the findings-steward journal window holds no row")
        return src.finish()
    if not sound:
        src.unknown(f"{len(journals)} journal rows, not every one with a created_at that parses, so the newest "
                    "cannot be chosen")
    refs: dict = journal["artifact_refs"] if isinstance(journal.get("artifact_refs"), dict) else {}
    all_held: list = refs["held"] if isinstance(refs.get("held"), list) else []
    held = [h for h in all_held if isinstance(h, dict) and h.get("class") == "at_cap"]
    counts: dict = refs["counts"] if isinstance(refs.get("counts"), dict) else {}
    src.extra["journal"] = {"finding_id": journal.get("finding_id"), "created_at": journal.get("created_at"),
                            "title": journal.get("title"), "held_total": len(all_held),
                            "held_at_cap": len(held), "counts_held_at_cap": counts.get("held_at_cap"),
                            "window_sound": sound, "held_is_list": isinstance(refs.get("held"), list)}
    if not isinstance(refs.get("held"), list):
        src.unknown("the newest journal row carries no artifact_refs.held list, so its held rows are UNKNOWN")
    elif not is_count(counts.get("held_at_cap")):
        src.unknown("the newest journal row states no counts.held_at_cap, so whether its held[] list names every "
                    "row it held at the cap is UNKNOWN")
    elif counts["held_at_cap"] != len(held):
        src.unknown(f"the newest journal row counts {counts['held_at_cap']} rows held at the cap and lists "
                    f"{len(held)} of class at_cap: which rows it held is UNKNOWN")

    def held_key(entry):
        """The journal's held id: lowercased when it is a uuid in any case, as tips' ids are, else as written."""
        held_id = entry.get("id")
        return held_id.lower() if isinstance(held_id, str) and UUID_ANY_CASE_RE.match(held_id) else held_id

    def one(entry):
        held_id = held_key(entry)
        if not isinstance(held_id, str) or not UUID_RE.match(held_id):
            # The journal's defect, not coord's answer: no read was made, so no re-read can recover it.
            result: dict = {"state": "UNKNOWN", "cause": "id_not_uuid",
                            "reason": "the journal's held id is not a uuid", "followed": []}
        else:
            result = read_finding(coord, held_id)
        result.update({"held_id": held_id, "class": entry.get("class"), "dossier_slug": entry.get("slug"),
                       "journal_id": journal.get("finding_id")})
        return result

    def failed(entry, reason):
        return {"state": "UNKNOWN", "cause": "unanswered", "reason": reason, "followed": [],
                "held_id": held_key(entry), "class": entry.get("class"), "dossier_slug": entry.get("slug"),
                "journal_id": journal.get("finding_id")}

    rows = fan_out(held, one, workers, "held-rows", failed)
    src.extra["rows_recovered_on_reread"] = reread_unknown(rows, held, one, max(1, workers // 4), "held-rows", failed,
                                                           coord, "findings-by-id", again=finding_unanswered)
    src.rows = sorted(rows, key=lambda r: str(r["held_id"] or ""))
    src.settle_rows("held ids")
    served, how, probes = served_held_count(coord)
    # Recorded beside the journal and never compared with it: the two count different populations,
    # and neither contains the other, so no difference between them says either one is wrong.
    src.extra["served_floor"] = {
        "query": HELD_QUERY_ID, "count": served, "how": how, "compared": False, "probes": probes,
        "population": "coord.findings alone: the tenant's untriaged live findings older than 2 days whose "
                      "dossier_slug names an at-cap dossier head, as a floor. The journal's list is what the "
                      "steward held at its cycle time, at any age, by its own routing",
        "window": "found by bisection over the probes' separate live evaluations, between which the population "
                  "can move (a row passes the 2-day boundary, or the steward triages one): a reading over the "
                  "probe window, not one instant's count",
    }
    log(f"held-rows: {len(held)} at_cap in journal {journal.get('finding_id')}; served floor {served} ({how})")
    return src.finish()


def read_revert_door(coord: Coord) -> dict:
    repo, number = REVERT_DOOR_PR
    card, err = coord.tool("coord_pr_status", {"repo": repo, "number": number})
    reading: dict = {"pr": f"{repo}#{number}", "read_at": now_iso()}
    if err is not None or card is None:
        reading.update({"state": "UNKNOWN", "error": (err or "no card")[:300]})
        reason = (f"no revert_probe reader in this procedure, and whether qontinui-coord#{number} (its door) "
                  "has landed is UNKNOWN: its coord_pr_status read failed")
    else:
        reading.update({k: card.get(k) for k in ("pr_state", "merged_at", "land_stamp", "head_ref",
                                                 "reconstructed_from_events")})
        if card.get("merged_at"):
            reason = (f"qontinui-coord#{number} has landed (merged_at {card.get('merged_at')}), but this "
                      "procedure has no reader for its revert_probe door yet")
        elif card.get("pr_state") == "open":
            reason = f"no revert_probe read door is served: qontinui-coord#{number} is open"
        else:
            # merged_at null on a closed or rebuilt card is coord's UNKNOWN, not "never landed".
            reason = (f"no revert_probe reader in this procedure, and whether qontinui-coord#{number} landed is "
                      f"UNKNOWN: pr_state {card.get('pr_state')} with merged_at null")
    return {"state": "UNKNOWN", "reason": reason, "door_pr": reading}


def queue_counts(rows: list) -> dict:
    """The counts a queue entry records that its rows determine: the candidates listed, by the list coord served
    each in (selected or recheck) and by selection."""
    lists: dict[str, int] = {}
    selections: dict[str, int] = {}
    for row in rows:
        lst = str(row.get("list")) if isinstance(row, dict) else "not an object"
        sel = str(row.get("selection")) if isinstance(row, dict) else "not an object"
        lists[lst] = lists.get(lst, 0) + 1
        selections[sel] = selections.get(sel, 0) + 1
    return {"listed_by_list": lists, "listed_by_selection": selections}


def queue_problem(entry: dict) -> str | None:
    """Why a queue entry does not record coord's candidate list whole, or None. Read from the entry's detail_
    fields, which recount checks against the file, so status and verify recompute it.

    A SCHEMA entry is a paged walk (it records detail_pages): coord serves at most `limit` candidates a page and a
    next_cursor until the last, so the list is whole only when the walk reached coord's last page
    (walk_complete true, which take records only when every page answered 200 under one selection_digest and the
    same totals), truncated false, no claim coord could not read on any page, and as many selected and recheck
    rows as coord's totals once the not-a-claim units are out. An EVALS_PREV_SCHEMA entry is one unpaged read of
    at most `limit` candidates: whole only when coord answered truncated false over totals within the limit, with
    the same claim and count checks."""
    sel, rec, limit = (entry.get("detail_selected_total"), entry.get("detail_recheck_total"),
                       entry.get("detail_limit"))
    truncated, unreadable, not_claim = (entry.get("detail_truncated"), entry.get("detail_claims_unreadable"),
                                        entry.get("detail_not_a_claim"))
    if not (is_count(sel) and is_count(rec) and is_count(limit)):
        return "the entry records no selected_total, recheck_total and limit counts"
    paged = "detail_pages" in entry
    if paged:
        pages, complete = entry.get("detail_pages"), entry.get("detail_walk_complete")
        if not is_count(pages) or not pages:
            return f"the entry records a paged walk of {str(pages)[:20]} pages"
        if complete is not True:
            return (f"the walk did not reach coord's last page (walk_complete {str(complete)[:20]} after {pages} "
                    f"page(s) of at most {limit}), so the candidates past it are not listed")
        if truncated is not False:
            return f"the walk records truncated {str(truncated)[:20]} beside walk_complete true"
    else:
        if truncated is not False:
            return (f"coord answered truncated {str(truncated)[:20]}: {sel} selected and {rec} recheck candidates "
                    f"over the door's limit {limit}, and this read did not page, so the candidates past the limit "
                    "are not listed")
        if sel + rec > limit:
            return f"the entry records truncated false over {sel} + {rec} candidates, more than its limit {limit}"
    if not is_count(unreadable) or unreadable:
        return f"coord could not read {unreadable} drawn candidates' claims and left them out of the list"
    listed = entry.get("detail_listed_by_list")
    listed = listed if isinstance(listed, dict) else {}
    if not is_count(not_claim) or listed.get("selected", 0) + listed.get("recheck", 0) + not_claim != sel + rec:
        return (f"the file lists {listed.get('selected', 0)} selected and {listed.get('recheck', 0)} recheck "
                f"candidates, and with {not_claim} not-a-claim units left out that is not coord's {sel} + {rec}")
    return None


def read_queue(coord: Coord) -> Source:
    """coord's verification queue: the candidates its lane draws from, as coord_verification_queue's HTTP twin
    serves them (DeviceAgent; work_unit_verification.rs queue_response), walked page by page. Each page carries
    `limit` candidates at most (rechecks first, then the selected, each arm in work_unit_id order) and a
    next_cursor, passed back verbatim until it is null. One row per candidate listed, in coord's order, each as
    served with `list` naming the array it came in.

    The walk is whole only when every page answers 200, not degraded, under the selection_digest and totals of the
    first page, and the last page says walk_complete true: a page that fails, a cursor coord refuses, or a walk
    longer than the totals allow stops it, and the entry records walk_complete false and the source is UNKNOWN,
    never partial: DEFINITIONS section 6.2 needs the whole draw or nothing. When coord's selection moves mid-walk (a
    400 selection_changed, or a digest or total that is not page 1's) joining the pages would mix two selections, so
    every row read is dropped and the walk restarts from page 1, as that refusal says to; after QUEUE_MAX_WALKS
    walks that all moved, the source is UNKNOWN too."""
    src = Source("queue", f"GET /coord/verification/queue (coord_verification_queue) window={QUEUE_WINDOW} "
                          f"limit={QUEUE_LIMIT} a page, next_cursor passed back verbatim until null")
    src.query = {"window": QUEUE_WINDOW, "limit": QUEUE_LIMIT, "paged": "cursor"}

    def count(value: object) -> int | None:
        return value if is_count(value) else None

    def claims(page: dict, key: str) -> int | None:
        block = page.get(key)
        return count(block.get("count")) if isinstance(block, dict) else None

    first: dict | None = None
    pages = 0
    cursor: str | None = None
    complete = False
    stop: str | None = None
    moved: str | None = None  # why coord's selection is no longer page 1's: this walk is dropped
    unreadable_sum: int | None = 0
    not_claim_sum: int | None = 0
    max_pages: int | None = None
    walks = 1
    while True:
        if moved is not None:
            if walks >= QUEUE_MAX_WALKS:
                stop = f"{moved} (walk {walks} of at most {QUEUE_MAX_WALKS}, each from page 1)"
                break
            log(f"queue: {moved}; walk {walks} dropped, restarting from page 1")
            walks += 1
            src.rows.clear()
            first, cursor, max_pages, moved = None, None, None, None
            pages, unreadable_sum, not_claim_sum = 0, 0, 0
        params = {"window": QUEUE_WINDOW, "limit": str(QUEUE_LIMIT)}
        if cursor is not None:
            params["cursor"] = cursor
        status, doc = coord.get("/coord/verification/queue", params, door="verification-queue")
        if cursor is not None and status == 400 and isinstance(doc, dict) and doc.get("error") == "selection_changed":
            moved = f"page {pages + 1}: http {status}: {str(doc)[:300]}"
            continue
        if status != 200 or not isinstance(doc, dict):
            stop = f"page {pages + 1}: http {status}: {str(doc)[:300]}"
            break
        if doc.get("degraded") is not False:
            # coord could not look (selected null): never an empty queue.
            stop = (f"page {pages + 1}: coord answered degraded {str(doc.get('degraded'))[:20]}: "
                    f"{str(doc.get('reason'))[:300]}")
            break
        if not isinstance(doc.get("selected"), list) or not isinstance(doc.get("recheck"), list):
            stop = f"page {pages + 1}: the answer carries no selected and recheck lists"
            break
        if first is None:
            first = doc
            sel0, rec0 = count(doc.get("selected_total")), count(doc.get("recheck_total"))
            if sel0 is not None and rec0 is not None:
                max_pages = (sel0 + rec0) // QUEUE_LIMIT + 1
        else:
            for key in ("selection_digest", "selected_total", "recheck_total"):
                if doc.get(key) != first.get(key):
                    moved = (f"page {pages + 1}: {key} {str(doc.get(key))[:70]} is not page 1's "
                             f"{str(first.get(key))[:70]}: coord's selection moved mid-walk")
                    break
            if moved is not None:
                continue
        if not isinstance(doc.get("selection_digest"), str) or not doc.get("selection_digest"):
            stop = f"page {pages + 1}: the answer carries no selection_digest, so the pages cannot be joined"
            break
        pages += 1  # counted once its rows are joined: a page refused above holds no row in the file
        for lst in ("recheck", "selected"):
            for item in doc[lst]:
                src.rows.append({**item, "list": lst} if isinstance(item, dict) else {"list": lst, "item": item})
        u, n = claims(doc, "claims_unreadable"), claims(doc, "not_a_claim")
        unreadable_sum = None if u is None or unreadable_sum is None else unreadable_sum + u
        not_claim_sum = None if n is None or not_claim_sum is None else not_claim_sum + n
        nxt = doc.get("next_cursor")
        if nxt is None:
            if doc.get("walk_complete") is not True or doc.get("truncated") is not False:
                stop = (f"page {pages}: next_cursor null beside walk_complete {str(doc.get('walk_complete'))[:20]} "
                        f"and truncated {str(doc.get('truncated'))[:20]}")
            else:
                complete = True
            break
        if not isinstance(nxt, str) or not nxt:
            stop = f"page {pages}: next_cursor {str(nxt)[:40]} is not a cursor"
            break
        if max_pages is None or pages >= max_pages:
            stop = (f"page {pages}: coord served another next_cursor past the {max_pages} page(s) its totals "
                    "allow, so the walk stopped rather than loop")
            break
        cursor = nxt

    if first is None:
        src.extra = {"walks": walks}
        src.unknown(f"walk {walks}: {stop or 'no page was read'}")
        return src.finish()
    ids = [str(r.get("work_unit_id")) for r in src.rows]
    if stop is None and len(set(ids)) != len(ids):
        # Counts can reconcile over a repeated row that hides an omitted one: the joined list must be distinct.
        stop = f"the {pages} page(s) list {len(ids) - len(set(ids))} work unit(s) more than once"
        complete = False
    src.extra = {"window_requested": QUEUE_WINDOW, "window": first.get("window"),
                 "generated_at": first.get("generated_at"), "population_query_id": first.get("population_query_id"),
                 "effective_rate_bp": first.get("effective_rate_bp"),
                 "configured_rate_bp": first.get("configured_rate_bp"),
                 "rate_source": first.get("rate_source"), "surge_reason": first.get("surge_reason"),
                 "population": first.get("population"), "already_verdicted": first.get("already_verdicted"),
                 "selected_total": count(first.get("selected_total")),
                 "recheck_total": count(first.get("recheck_total")),
                 "limit": count(first.get("limit")), "truncated": False if complete else True,
                 "pages": pages, "walks": walks, "walk_complete": complete,
                 "selection_digest": first.get("selection_digest"),
                 "claims_unreadable": unreadable_sum, "not_a_claim": not_claim_sum,
                 **queue_counts(src.rows)}
    why = stop if stop is not None else queue_problem({f"detail_{k}": v for k, v in src.extra.items()})
    if why is not None:
        src.unknown(f"{why}: the candidate list is not whole, so DEFINITIONS section 6.2's requested-first draws "
                    "and completion read UNKNOWN from it")
    log(f"queue: {len(src.rows)} candidates listed over {pages} page(s), walk {walks}; selected_total "
        f"{src.extra['selected_total']}, recheck_total {src.extra['recheck_total']}, walk_complete {complete}")
    return src.finish()


def edge_counts(rows: list) -> dict:
    """The counts an edges entry records that its rows determine: rows by state, units by status, the supersedes
    edges recorded into the ended units' artifacts, those whose successor work unit is UNKNOWN, and units whose
    stem names more than one plan artifact."""
    states: dict[str, int] = {}
    statuses: dict[str, int] = {}
    edges = successors_unknown = several = 0
    for row in rows:
        if not isinstance(row, dict):
            states["not an object"] = states.get("not an object", 0) + 1
            continue
        states[str(row.get("state"))] = states.get(str(row.get("state")), 0) + 1
        statuses[str(row.get("status"))] = statuses.get(str(row.get("status")), 0) + 1
        if row.get("state") != "ok":
            continue
        found = row.get("edges") if isinstance(row.get("edges"), list) else []
        edges += len(found)
        successors_unknown += sum(1 for e in found if not isinstance(e, dict) or e.get("successor_state") != "ok")
        several += isinstance(row.get("artifacts"), list) and len(row["artifacts"]) > 1
    return {"rows_by_state": states, "units_by_status": statuses, "supersedes_edges": edges,
            "successors_unknown": successors_unknown, "units_with_several_artifacts": several}


def plan_artifacts(api: Coord, stem: str) -> tuple[list | None, str, str | None]:
    """(the plan artifacts that name a work unit's stem, the key that found them, None), or (None, the key last
    asked, why not). Asked first by work_unit_slug, the soft link the scanner writes, then, on an empty page, by the
    artifact's own slug. A page holding a row whose key or kind is not the one asked for is a backend that ignored the
    filter, so an empty answer cannot be read from it: UNKNOWN, never absence. A truncated page is not whole. A stem
    neither finds is UNKNOWN too: the plan library may not hold the plan (a frozen corpus, a plan never captured)."""
    for key in ("work_unit_slug", "slug"):
        status, doc = api.get(PLAN_LIBRARY_PATH, {"kind": "plan", key: stem, "limit": "200"}, door="plan-library-list")
        if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
            return None, key, f"the plan-library list by {key} answered http {status}: {str(doc)[:300]}"
        items = doc["items"]
        odd = [i for i in items if not (isinstance(i, dict) and i.get(key) == stem and i.get("kind") == "plan"
                                        and isinstance(i.get("id"), str) and UUID_ANY_CASE_RE.match(i["id"]))]
        if odd:
            return None, key, (f"the plan-library list by {key} holds {len(odd)} of {len(items)} rows whose {key} or "
                               "kind is not the one asked for: the backend did not apply the filter, so its page "
                               "says nothing about this stem")
        if doc.get("truncated") is not False:
            return None, key, f"the plan-library list by {key} answered truncated {str(doc.get('truncated'))[:20]}"
        if items:
            return items, key, None
    return None, "slug", ("no plan artifact names this stem, by work_unit_slug or by slug: the plan library may not "
                          "hold the plan, so whether any supersedes edge points at it is UNKNOWN, not 'no edges'")


def read_artifact(api: Coord, artifact_id: str) -> tuple[dict | None, str | None]:
    """One plan-library artifact (GET /api/v1/plan-library/{id}, include_coord=false: no coord hop), or (None, why).
    An answer for another id is not this artifact's."""
    status, doc = api.get(f"{PLAN_LIBRARY_PATH}/{urllib.parse.quote(artifact_id, safe='')}",
                          {"include_coord": "false"}, door="plan-library-artifact")
    if status != 200 or not isinstance(doc, dict):
        return None, f"artifact {artifact_id} answered http {status}: {str(doc)[:300]}"
    if str(doc.get("id")).lower() != artifact_id.lower():
        return None, f"the read of artifact {artifact_id} answered id {str(doc.get('id'))[:60]}"
    if not isinstance(doc.get("edges"), list):
        return None, f"artifact {artifact_id} answered with no edges list"
    return doc, None


ARTIFACT_FIELDS = ("id", "slug", "kind", "work_unit_slug", "source_repo", "status", "content_sha256", "updated_at")
EDGE_FIELDS = ("id", "from_id", "to_id", "relation", "direction", "note", "created_by", "created_at", "peer_kind",
               "peer_slug", "peer_title")


def read_edges(api: Coord, units: list, walked: list, workers: int, refusal: str | None) -> Source:
    """The edges source: for every unit in `units` whose status is archived, obsolete or superseded, the supersedes
    edges into its plan artifact (DEFINITIONS section 6.1), each with the work unit its successor artifact links,
    resolved to an id against `walked` (the whole walk). `refusal` is why no read may be sent (an api base that may not
    be used, a credential the api refuses on sight): every unit's row is then UNKNOWN with it."""
    src = Source("edges", f"GET {PLAN_LIBRARY_PATH}?kind=plan&work_unit_slug=<stem> (then &slug=<stem>) for each "
                          "archived, obsolete or superseded unit, then GET "
                          f"{PLAN_LIBRARY_PATH}/{{id}}?include_coord=false for its incoming supersedes edges and "
                          "for each edge's successor artifact (qontinui-web, device JWT with a user_id claim)")
    src.query = {"statuses": list(ENDED_STATUSES), "relation": "supersedes", "direction": "incoming"}
    ended = [u for u in units if isinstance(u, dict) and u.get("status") in ENDED_STATUSES]
    by_slug = {u.get("slug"): u.get("id") for u in walked if isinstance(u, dict)}

    def base(unit: dict) -> dict:
        return {"slug": unit.get("slug"), "work_unit_id": unit.get("id"), "status": unit.get("status"),
                "read_at": now_iso()}

    def failed(unit, reason: str, transient: bool = True) -> dict:
        """An UNKNOWN row. `transient` marks a read that failed (a transport fault, an http status, a reader that
        raised), which the re-read pass sends again; an answer that settles nothing (no artifact, an unfiltered or
        truncated page) is not sent again."""
        return {**base(unit if isinstance(unit, dict) else {}), "state": "UNKNOWN", "error": reason,
                "transient": transient}

    def transient(why: str | None) -> bool:
        return why is not None and "answered http" in why and "answered http 404" not in why

    def successor(edge: dict) -> dict:
        rec = {k: edge.get(k) for k in EDGE_FIELDS}
        peer = edge.get("from_id")
        if not isinstance(peer, str) or not UUID_ANY_CASE_RE.match(peer):
            return {**rec, "successor_state": "UNKNOWN", "successor_error": "the edge names no from_id artifact"}
        doc, why = read_artifact(api, peer)
        if doc is None:
            return {**rec, "successor_state": "UNKNOWN", "successor_error": why}
        stem = doc.get("work_unit_slug")
        rec.update(successor_kind=doc.get("kind"), successor_work_unit_slug=stem)
        if not isinstance(stem, str) or not stem:
            return {**rec, "successor_state": "UNKNOWN",
                    "successor_error": "the successor artifact links no work unit (work_unit_slug null)"}
        if stem not in by_slug:
            return {**rec, "successor_state": "UNKNOWN",
                    "successor_error": f"the successor artifact links work unit {stem[:120]}, which the walk did not "
                                       "serve"}
        return {**rec, "successor_state": "ok", "successor_work_unit_id": by_slug[stem]}

    def one(unit: dict) -> dict:
        if refusal is not None:
            return failed(unit, refusal, False)
        found, key, why = plan_artifacts(api, str(unit.get("slug")))
        if found is None:
            return {**failed(unit, str(why), transient(why)), "lookup": key}
        artifacts, edges = [], []
        for item in sorted(found, key=lambda i: str(i.get("id"))):
            doc, why = read_artifact(api, item["id"])
            if doc is None:
                return {**failed(unit, str(why), transient(why)), "lookup": key}
            artifacts.append({k: doc.get(k) for k in ARTIFACT_FIELDS})
            for edge in doc["edges"]:
                if not isinstance(edge, dict):
                    return {**failed(unit, f"artifact {item['id']} served an edge that is not an object", False),
                            "lookup": key}
                if edge.get("relation") != "supersedes" or edge.get("direction") != "incoming":
                    continue
                if str(edge.get("to_id")).lower() != str(doc.get("id")).lower():
                    return {**failed(unit, f"artifact {item['id']} served an incoming edge to "
                                           f"{str(edge.get('to_id'))[:60]}", False), "lookup": key}
                edges.append(successor(edge))
        return {**base(unit), "state": "ok", "lookup": key, "artifacts": artifacts,
                "edges": sorted(edges, key=lambda e: (str(e.get("created_at")), str(e.get("id"))))}

    rows = fan_out(ended, one, workers, "edges", failed)
    if refusal is None:
        api.reset_breaker("plan-library-artifact")  # reread_unknown resets the list door; a row reads both
        src.extra["rows_recovered_on_reread"] = reread_unknown(
            rows, ended, one, max(1, workers // 4), "edges", failed, api, "plan-library-list",
            again=lambda row: row_unknown(row) and row.get("transient") is True)
    src.rows = sorted(rows, key=lambda r: str(r.get("slug")))
    src.settle_rows("ended units' plan artifacts")
    counts = edge_counts(src.rows)
    src.extra.update(counts)
    if refusal is not None and ended:
        src.unknown(f"no edge read was sent: {refusal}")
    if counts["successors_unknown"]:
        src.partial(f"{counts['successors_unknown']} of {counts['supersedes_edges']} supersedes edges name a successor "
                    "whose work unit could not be read: successor_state UNKNOWN on each")
    log(f"edges: {len(ended)} ended units, {counts['supersedes_edges']} supersedes edges, "
        f"{src.unknown_rows} units UNKNOWN")
    return src.finish()


# ── redaction ───────────────────────────────────────────────────────────────

# The snapshot is published in qontinui-dev-notes, whose personal data scan refuses an e-mail address that is neither
# on a reserved domain nor on its allowlist, and coord's rows can quote one. So take replaces each before a row is
# serialised, and every hash describes the redacted bytes. What counts as an address, and which are allowed, is the
# scanner's own answer: the script and its allowlist are read at one commit of a qontinui-dev-notes checkout.
RULES_REPO = "qontinui/qontinui-dev-notes"
SCANNER_PATH = "scripts/personal-data-scan.py"
ALLOWLIST_PATH = "scripts/personal-data-allowlist.txt"
WITHHELD = "[REDACTED-STRING]"
ANSWER_SECONDS = 600  # how long the scanner's process may take over one request: a take's whole tips file is one
# The scanner runs in a child process (python -I, an environment holding no credential), never in the one that holds
# the device JWT: argv is this file, the scanner and the allowlist, and the child answers serve_rules' requests.
RULES_CHILD = """
import importlib.util
import sys


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sys.exit(load("horizon_snapshot", sys.argv[1]).serve_rules(load("personal_data_scan", sys.argv[2]), sys.argv[3]))
"""


def may_hold_address(text: str) -> bool:
    """Whether a text holds an `@` or an encoded one (%40, %2540, ...), without which the scanner finds nothing."""
    return "@" in text or re.search(r"%(?:25)*40", text) is not None


def string_refused(scan: Any, allow: set[str], text: str) -> bool:
    """Whether the scanner refuses the string as a file holds it: as a JSON string, escaped to ASCII (a row file) and
    not (the manifest). The two can differ from the string itself: a newline is written \\n, and its n joins the
    local part of an address straight after it."""
    for ascii_only in (True, False):
        tally = scan.Tally(allow, 0)
        tally.scan_text(json.dumps(text, ensure_ascii=ascii_only).encode("utf-8", "surrogatepass"), "snapshot", 1, None)
        if tally.third_party:
            return True
    return False


def replace_addresses(scan: Any, allow: set[str], text: str, every: bool) -> str:
    """The string with each address in it written [EMAIL-<n>]: those the scanner does not allow, or with `every` all
    of them. One address keeps one number, and the numbers count on from any the string already holds, so a redacted
    string redacts to itself."""
    raw = text.encode("utf-8", "surrogatepass")
    spans: list[tuple[int, int, bytes]] = []
    for encoded_at in (False, True):
        for local, matched, start, end, via_encoded in scan.address_matches(raw, pct40=encoded_at):
            if via_encoded != encoded_at:
                continue  # the encoded pass yields the plain ones too, to bound the others
            domain = scan.address_domain(matched.decode("ascii").lower())
            if domain is None or scan.is_code_token(local, matched):
                continue
            address = local.lower() + b"@" + domain.encode("ascii")
            if every or not (scan.domain_is_reserved(domain) or sha256(address) in allow):
                spans.append((start, end - (len(matched) - len(domain)), address))
    number = max((int(n) for n in re.findall(r"\[EMAIL-([0-9]{1,9})\]", text)), default=0)
    numbers: dict[bytes, int] = {}
    out, at = b"", 0
    for start, end, address in sorted(spans):
        if start >= at:
            if address not in numbers:
                number += 1
                numbers[address] = number
            out += raw[at:start] + b"[EMAIL-%d]" % numbers[address]
        at = max(at, end)
    return (out + raw[at:]).decode("utf-8", "surrogatepass")


def redact_string(scan: Any, allow: set[str], text: str, counts: dict[str, int]) -> str:
    """The string as the snapshot may hold it: unchanged when the scanner passes it, else with the addresses it does
    not allow replaced, else with every address replaced, else withheld whole. Which one depends on the string and the
    rules alone, so verify reproduces it from coord's row."""
    if not may_hold_address(text) or not string_refused(scan, allow, text):
        return text
    counts["changed"] += 1
    for every in (False, True):
        redacted = replace_addresses(scan, allow, text, every)
        if not string_refused(scan, allow, redacted):
            return redacted
    counts["withheld"] += 1
    return WITHHELD


def redact_value(scan: Any, allow: set[str], value: Any, counts: dict[str, int]) -> Any:
    """A JSON value with every string in it redacted, the names of its objects included. Two names that redact to one
    are told apart by a #<n> after it, in the order of the original names."""
    if isinstance(value, str):
        return redact_string(scan, allow, value, counts)
    if isinstance(value, list):
        return [redact_value(scan, allow, item, counts) for item in value]
    if not isinstance(value, dict):
        return value
    names = {name: redact_string(scan, allow, name, counts) for name in sorted(value)}
    taken = {name for name, redacted in names.items() if name == redacted}
    for name, redacted in names.items():
        if name == redacted:
            continue
        unique, n = redacted, 1
        while unique in taken:
            n += 1
            unique = f"{redacted}#{n}"
        names[name] = unique
        taken.add(unique)
    return {names[name]: redact_value(scan, allow, item, counts) for name, item in value.items()}


def refused_in(scan: Any, allow: set[str], data: bytes, path: str) -> int:
    """How many addresses the scanner refuses in a file's bytes, read as it reads the blob published at `path`."""
    tally, coverage = scan.Tally(allow, 0), scan.Coverage()
    scan.read_blob(tally, coverage, data, path, None, scan.decompress_cap())
    if coverage.binary or coverage.members_not_read:
        raise ValueError("the scanner did not read the whole file, so it refused nothing it did not see")
    return len(tally.third_party)


def serve_rules(scan: Any, allowlist: str) -> int:
    """The child process RULES_CHILD starts: one JSON request a line on stdin, one JSON answer a line on stdout, and an
    `error` naming only the exception's type (its text could quote an address). It first shows that the scanner answers
    as this procedure uses it: a scanner that refuses nothing, or lacks a function, is not rules that can be applied."""
    with open(allowlist, encoding="utf-8") as fh:
        allow = scan.parse_allowlist(fh.read(), ALLOWLIST_PATH)
    host = "rules-self-check.com"
    for probe in (f"to nobody@{host}", f"to=nobody%40{host}"):
        counts = {"changed": 0, "withheld": 0}
        if (refused_in(scan, allow, gzip_n(probe.encode("ascii")), "snapshot.gz") != 1
                or redact_value(scan, allow, {probe: [probe]}, counts) != {probe[:3] + "[EMAIL-1]": [probe[:3] + "[EMAIL-1]"]}
                or counts != {"changed": 2, "withheld": 0}):
            return 1
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        answer: dict
        try:
            asked = json.loads(line)
            if "values" in asked:
                counts = {"changed": 0, "withheld": 0}
                answer = {"values": [redact_value(scan, allow, value, counts) for value in asked["values"]], **counts}
            else:
                with open(asked["file"], "rb") as data:
                    answer = {"refused": refused_in(scan, allow, data.read(), asked["path"])}
        except Exception as exc:  # a broad except by design: the answer is the only channel, and names no text
            answer = {"error": type(exc).__name__}
        print(json.dumps(answer), flush=True)
    return 0


class RulesError(Exception):
    """The scanner's process did not answer, or answered an error: nothing it was asked about may be published."""


class Rules:
    """The personal data scan's rules at one qontinui-dev-notes commit, applied by a child process that holds the
    scanner."""

    def __init__(self, commit: str, scanner: bytes, allowlist: bytes) -> None:
        self.commit = commit
        self.scanner_sha, self.allowlist_sha = sha256(scanner), sha256(allowlist)
        self.dir = tempfile.TemporaryDirectory()
        paths = [os.path.join(self.dir.name, name) for name in ("personal_data_scan.py", "allowlist.txt")]
        for path, data in zip(paths, (scanner, allowlist), strict=True):
            with open(path, "wb") as fh:
                fh.write(data)
        env = {key: value for key, value in os.environ.items() if key in ("PATH", "LANG", "LC_ALL", "TMPDIR",
                                                                        "SYSTEMROOT")}
        self.child = subprocess.Popen([sys.executable, "-I", "-B", "-c", RULES_CHILD, os.path.abspath(__file__), *paths],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      text=True, encoding="ascii", env=env)

    @contextlib.contextmanager
    def deadline(self) -> Iterator[None]:
        """Kill the process when the block outlasts ANSWER_SECONDS, which ends a read or a write waiting on it."""
        timer = threading.Timer(ANSWER_SECONDS, self.child.kill)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()

    def answer(self, *fields: str) -> dict:
        """The process's next answer, which must hold `fields`."""
        assert self.child.stdout is not None
        with self.deadline():
            line = self.child.stdout.readline()
        if not line.endswith("\n"):
            raise RulesError(f"the {SCANNER_PATH} process ended without an answer, or gave none in {ANSWER_SECONDS} s")
        try:
            answer = json.loads(line)
        except ValueError:
            answer = None
        if isinstance(answer, dict) and "error" in answer:
            raise RulesError(f"{SCANNER_PATH} raised {answer['error']}")
        if not isinstance(answer, dict) or any(field not in answer for field in fields):
            raise RulesError(f"the {SCANNER_PATH} process gave an answer that is not one")
        return answer

    def ask(self, request: dict, *fields: str) -> dict:
        assert self.child.stdin is not None
        try:
            with self.deadline():
                self.child.stdin.write(json.dumps(request) + "\n")
                self.child.stdin.flush()
        except OSError as exc:
            raise RulesError(f"the {SCANNER_PATH} process is gone ({type(exc).__name__})") from exc
        return self.answer(*fields)

    def redact(self, values: list) -> tuple[list, dict[str, int]]:
        """The values redacted, and how many of their strings changed and how many of those were withheld whole."""
        if not may_hold_address(json.dumps(values)):
            return values, {"changed": 0, "withheld": 0}
        answer = self.ask({"values": values}, "values", "changed", "withheld")
        return answer["values"], {"changed": answer["changed"], "withheld": answer["withheld"]}

    def refused(self, data: bytes, path: str) -> int:
        """How many addresses the scanner refuses in the bytes to be published at `path`."""
        held = os.path.join(self.dir.name, "scanned")
        with open(held, "wb") as fh:
            fh.write(data)
        return self.ask({"file": held, "path": path}, "refused")["refused"]

    def record(self, files: dict[str, dict[str, int]]) -> dict:
        """The manifest's redaction field. It holds counts, never an address or a digest of one: a digest would let a
        guessed address be confirmed."""
        return {"ran": True, "repo": RULES_REPO, "commit": self.commit,
                "scanner": {"path": SCANNER_PATH, "sha256": self.scanner_sha},
                "allowlist": {"path": ALLOWLIST_PATH, "sha256": self.allowlist_sha}, "files": files}

    def close(self) -> None:
        self.child.kill()
        self.child.wait()
        for pipe in (self.child.stdin, self.child.stdout):
            if pipe is not None:
                with contextlib.suppress(OSError):
                    pipe.close()
        self.dir.cleanup()


def load_rules(pinned_read: str, root: str, ref: str) -> tuple[Rules | None, str]:
    """(the rules at `ref` in the qontinui-dev-notes checkout `root`, ""), or (None, why they cannot be applied). The
    ref is resolved once, so the scanner and its allowlist are of one commit."""
    commit, why = resolve_ref(pinned_read, root, ref)
    if commit is None:
        return None, why
    held: list[bytes] = []
    with tempfile.TemporaryDirectory() as tmp:
        for n, path in enumerate((SCANNER_PATH, ALLOWLIST_PATH)):
            state, data = pinned_cat(pinned_read, root, commit, path, os.path.join(tmp, str(n)))
            if data is None:
                return None, f"{path} is {state} at {commit} in {root}"
            held.append(data)
    rules = Rules(commit, held[0], held[1])
    try:
        rules.answer("ready")
    except RulesError as exc:
        rules.close()
        return None, (f"{SCANNER_PATH} at {commit} in {root} does not load and refuse an address as this procedure "
                      f"uses it ({exc})")
    return rules, ""


def redacted_rows(rules: Rules, name: str, rows: list) -> tuple[list, dict[str, int]]:
    """A source's rows as its file may hold them. A tip's body_sha256 is of the body the row then holds: a digest of
    the body as coord serves it would let a guessed address be confirmed."""
    at = [i for i, row in enumerate(rows) if may_hold_address(canonical_line(row))]
    values, counts = rules.redact([rows[i] for i in at])
    if not counts["changed"]:
        return rows, counts
    out = list(rows)
    for i, row in zip(at, values, strict=True):
        if name == "tips" and isinstance(row, dict) and isinstance(row.get("finding"), dict) and "body_sha256" in row:
            row["body_sha256"] = body_digest(row["finding"])
        out[i] = row
    return out, counts


def redaction_problem(manifest: dict) -> str | None:
    """Why a manifest's redaction field does not say how its files were redacted, or None: that it ran, the
    qontinui-dev-notes commit and the sha256 of the scanner and the allowlist there, and a count for the manifest and
    for each file it names. A snapshot `redact` rewrote also names the procedure that did, and the hash it replaced."""
    field = manifest.get("redaction")
    if not isinstance(field, dict):
        return f"the manifest's redaction is not an object: a {SCHEMA} snapshot records how it was redacted"

    def is_hex(value: object, digits: int) -> bool:
        return isinstance(value, str) and len(value) == digits and re.fullmatch(r"[0-9a-f]+", value) is not None

    def names(part: object, path: str) -> bool:
        return isinstance(part, dict) and part.get("path") == path and is_hex(part.get("sha256"), 64)

    counts, entries = field.get("files"), manifest["files"].values()
    published = {"manifest.json"} | {str(e["path"]) for e in entries if isinstance(e, dict) and e.get("path")}
    repaired = "procedure" in field or "seed_manifest_sha256" in field
    procedure = field.get("procedure")
    wrong = [what for what, ok in (
        ("ran", field.get("ran") is True), ("repo", field.get("repo") == RULES_REPO),
        ("commit", is_hex(field.get("commit"), 40)), ("scanner", names(field.get("scanner"), SCANNER_PATH)),
        ("allowlist", names(field.get("allowlist"), ALLOWLIST_PATH)),
        ("files", isinstance(counts, dict) and set(counts) == published and all(
            isinstance(c, dict) and is_count(c.get("changed")) and is_count(c.get("withheld"))
            for c in counts.values())),
        ("procedure", not repaired or procedure_field_problem(procedure) is None),
        ("seed_manifest_sha256", not repaired or is_hex(field.get("seed_manifest_sha256"), 64))) if not ok]
    return f"the manifest's redaction does not record its {', '.join(wrong)}" if wrong else None


# ── take ────────────────────────────────────────────────────────────────────


def source_bytes(name: str, rows: list) -> bytes:
    """A source's rows as its file holds them, before gzip."""
    if name in DOCUMENT_SOURCES:
        return (json.dumps(rows[0], sort_keys=True, indent=1, ensure_ascii=True) + "\n").encode("utf-8") if rows else b""
    return "".join(canonical_line(r) for r in rows).encode("utf-8")


def write_source(out_dir: str, src: Source, rows: list) -> dict:
    """Write the source's file whole or not at all (a .part file renamed into place), holding `rows`: the source's
    own as redacted. Return its entry. A source that read no row and is not ok gets no file, and its counts are null: never a zero."""
    raw = source_bytes(src.name, rows)
    fname = source_file(src.name)
    entry: dict = {"door": src.door, "state": src.state, "reasons": src.reasons, "query": src.query,
                   "read_window": {"started": src.started, "ended": src.ended}, "rows": len(src.rows),
                   "unknown_rows": src.unknown_rows}
    entry.update({f"detail_{k}": v for k, v in src.extra.items()})
    if rows is not src.rows:  # a count keyed by a text the redaction changed is keyed by the text the file holds
        entry.update(restated(src.name, entry, rows))
    if not src.rows and src.state != "ok":
        entry.update({"path": None, "sha256": None, "sha256_gz": None, "rows": None, "unknown_rows": None})
        return entry
    gz = gzip_n(raw)
    path = os.path.join(out_dir, fname)
    part = path + ".part"
    try:
        with open(part, "wb") as fh:
            fh.write(gz)
        os.replace(part, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(part)
        raise
    entry.update({"path": fname, "sha256": sha256(raw), "sha256_gz": sha256(gz),
                  "bytes": len(raw), "bytes_gz": len(gz)})
    return entry


def manifest_text(manifest: dict) -> bytes:
    """A manifest as its file holds it."""
    return (json.dumps(manifest, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def default_pinned_read(root: str) -> str:
    """qontinui-claude-config/scripts/lib/pinned-read.sh beside the qontinui-dev-notes checkout."""
    return os.path.join(os.path.dirname(os.path.abspath(root)), "qontinui-claude-config",
                        "scripts", "lib", "pinned-read.sh")


def source_file(name: str) -> str:
    """The one file name take writes a source's rows to: a document source's one JSON document, any
    other source's JSON lines. A manifest entry naming any other path does not name that source's file."""
    return f"{name}.json.gz" if name in DOCUMENT_SOURCES else f"{name}.jsonl.gz"


def fetch_prev(root: str, ref: str, pinned_read: str, dest: str) -> tuple[list[str], str]:
    """Copy the chain's manifests off `ref` into `dest`, newest first, down to the newest snapshot
    with a tips file (and that file). Returns the directories, newest first, or ([], why).

    Every manifest must hash to the sha256 its STATUS.md line names; load_prev checks the rest."""
    sha, why = resolve_ref(pinned_read, root, ref)
    if sha is None:
        return [], why
    state, status = pinned_cat(pinned_read, root, sha, "ledgers/horizon/STATUS.md", os.path.join(dest, "STATUS.md"))
    if status is None:
        return [], f"ledgers/horizon/STATUS.md is {state} at {ref} ({sha})"
    try:
        text = status.decode("utf-8")
    except UnicodeDecodeError:
        return [], f"ledgers/horizon/STATUS.md at {ref} ({sha}) is not UTF-8"
    lines = [m for m in (SNAPSHOT_LINE_RE.match(t) for t in status_lines(text)) if m]
    if not lines:
        return [], f"STATUS.md at {ref} ({sha}) has no snapshot line (the first snapshot takes --first)"
    dirs: list[str] = []
    for line in reversed(lines):
        date, manifest_sha = line.group(1), line.group(2)
        base = f"ledgers/horizon/snapshots/{date}"
        snap_dir = os.path.join(dest, date)
        os.makedirs(snap_dir, exist_ok=True)
        state, manifest_bytes = pinned_cat(pinned_read, root, sha, f"{base}/manifest.json",
                                           os.path.join(snap_dir, "manifest.json"))
        if manifest_bytes is None:
            return [], f"{base}/manifest.json is {state} at {ref} ({sha})"
        if sha256(manifest_bytes) != manifest_sha:
            return [], f"{base}/manifest.json at {ref} ({sha}) does not hash to {manifest_sha}"
        dirs.append(snap_dir)
        manifest = parse_manifest(manifest_bytes)
        if manifest is None:
            return [], f"{base}/manifest.json at {ref} ({sha}) is not a snapshot manifest"
        tips = manifest["files"].get("tips")
        path = tips.get("path") if isinstance(tips, dict) else None
        if not path:
            continue
        if path != source_file("tips"):
            return [], f"{base}/manifest.json names tips path {str(path)[:80]!r}, not {source_file('tips')}"
        state, tips_bytes = pinned_cat(pinned_read, root, sha, f"{base}/{path}", os.path.join(snap_dir, path))
        if tips_bytes is None:
            return [], f"{base}/{path} is {state} at {ref} ({sha})"
        break
    return dirs, ""


class Prev(NamedTuple):
    """The previous snapshot, as the next one chains onto it."""
    sha: str  # its manifest's sha256: the next manifest's prev
    date: str
    tenant: str | None  # the tenant it was taken for
    ids: list  # tip ids carried from the newest chained snapshot that has a tips file
    note: str
    gap: dict | None  # where the chain first lost ids, {"since": <date>, "cause": <why>}, or None


def load_prev(dirs: list[str]) -> Prev:
    """The previous snapshot, dirs[0], and the tip ids to carry from the first of `dirs` whose
    manifest names a tips file. `dirs` runs newest first along the chain, and every manifest in it
    must name the tenant the first one does.

    Raises ValueError when a manifest is not one, names another tenant, or a tips file does not
    match its manifest entry."""
    manifests = []
    for d in dirs:
        with open(os.path.join(d, "manifest.json"), "rb") as fh:
            data = fh.read()
        manifest = parse_manifest(data)
        if manifest is None:
            raise ValueError(f"{d}/manifest.json is not a snapshot manifest")
        if manifest.get("schema") not in PREV_SCHEMAS:
            raise ValueError(f"{d}/manifest.json is schema {str(manifest.get('schema'))[:40]!r}, and this procedure "
                             f"chains onto {', '.join(PREV_SCHEMAS)} only")
        manifests.append((d, data, manifest))
    first_dir, first_bytes, first = manifests[0]
    credential = first.get("credential")
    tenant = credential.get("tenant_id") if isinstance(credential, dict) else None
    for _, _, manifest in manifests[1:]:
        other = manifest.get("credential")
        if (other.get("tenant_id") if isinstance(other, dict) else None) != tenant:
            raise ValueError(f"the {manifest.get('date')} snapshot names another tenant than the "
                             f"{first.get('date')} one: a chain holds one tenant's population")
    sha, date = sha256(first_bytes), str(first.get("date"))
    skipped: list[str] = []  # chained snapshots newer than the one carried from, with no tips file
    for d, _, manifest in manifests:
        tips = manifest["files"].get("tips")
        if not isinstance(tips, dict) or not tips.get("path"):
            skipped.append(str(manifest.get("date")))
            continue
        path = tips["path"]
        if path != source_file("tips"):
            raise ValueError(f"the {manifest.get('date')} manifest names tips path {str(path)[:80]!r}, not "
                             f"{source_file('tips')}")
        with open(os.path.join(d, path), "rb") as fh:
            gz = fh.read()
        raw = gunzip(gz)
        if sha256(gz) != tips.get("sha256_gz") or sha256(raw) != tips.get("sha256"):
            raise ValueError(f"{path} of the {manifest.get('date')} snapshot does not match its manifest entry")
        ids = []
        for line in text_lines(raw.decode("utf-8")):
            row = json.loads(line)
            if isinstance(row, dict):
                ids.append(row.get("requested_id"))
                if isinstance(row.get("finding"), dict):
                    ids.append(row["finding"].get("finding_id"))
        carried = sorted({i for i in ids if isinstance(i, str) and UUID_RE.match(i)})
        # The first gap is kept: one this snapshot inherited, else its own, else the oldest chained
        # snapshot after it with no tips file. A gap is permanent for its chain. Its own gap is a union
        # not known whole (detail_union_gaps), not its state: a tips entry UNKNOWN only because by-id
        # reads failed still holds a row for every id it was asked for, and carries them all.
        gap: dict | None = None
        inherited, union_gaps = tips.get("detail_chain_gap"), tips.get("detail_union_gaps")
        if inherited is not None:
            gap = ({"since": inherited["since"], "cause": str(inherited.get("cause"))[:600]}
                   if isinstance(inherited, dict) and isinstance(inherited.get("since"), str)
                   else {"since": str(manifest.get("date")),
                         "cause": f"its tips entry records a chain gap that is not {{since, cause}}: "
                                  f"{str(inherited)[:200]}"})
        elif union_gaps != []:
            why = ("; ".join(str(g) for g in union_gaps) if isinstance(union_gaps, list)
                   else f"its detail_union_gaps is {str(union_gaps)[:80]}, not a list of reasons")
            gap = {"since": str(manifest.get("date")), "cause": f"its union of tip ids was not known whole: {why}"[:600]}
        elif skipped:
            gap = {"since": skipped[-1], "cause": f"no tips file in the {', '.join(reversed(skipped))} snapshot(s), "
                                                  "so ids named only there are missing from the union"}
        return Prev(sha, date, tenant, carried,
                    f"{len(carried)} ids carried from the tips file of the {manifest.get('date')} snapshot", gap)
    oldest = str(manifests[-1][2].get("date"))
    return Prev(sha, date, tenant, [], "no ids carried",
                {"since": oldest, "cause": f"none of the {len(dirs)} chained snapshot(s) read back from {first_dir} "
                                           "has a tips file, so ids reachable only through the chain are missing"})


# The S0 stop rule's other snapshot sources: every source plan Phase 1 lists but the core, and the two plan Phase 3b
# added (the verification queue and the supersedes edges of the ended units). queue walks every page from
# horizon-snapshot/10, so it is out only when the walk breaks or coord's selection moves in every walk; with reverts and
# h-build never read, 5 of the remaining 8 must read. The margin arithmetic is in the module docstring's completeness rule.
LEGACY_OTHER_SOURCES = ("tips", "interventions", "reverts", "red-main", "intake", "slot-hours", "h-build", "held-rows")
OTHER_SOURCES = (*LEGACY_OTHER_SOURCES, "queue", "edges")
SOURCES = (*CORE_ENTRIES, *OTHER_SOURCES)  # the entries a manifest's files holds: each one, and no other
# Each judged schema's other sources and sources: a LEGACY_SCHEMA manifest holds the eight, and no queue or edges.
OTHER_SOURCES_BY_SCHEMA = {SCHEMA: OTHER_SOURCES, UNREDACTED_SCHEMA: OTHER_SOURCES,
                           EVALS_PREV_SCHEMA: OTHER_SOURCES, LEGACY_SCHEMA: LEGACY_OTHER_SOURCES}
SOURCES_BY_SCHEMA = {schema: (*CORE_ENTRIES, *others) for schema, others in OTHER_SOURCES_BY_SCHEMA.items()}
# The sources no served door lets this procedure read: take writes each as an UNKNOWN entry with no file.
UNREAD_SOURCES = ("reverts", "h-build")
H_BUILD_UNKNOWN = ("H-build (the time a PR first went green and conflict-free) is served by no door in bulk: "
                   "coord_pr_status is current state, so citations.jsonl.gz holds only each card's current "
                   "required_checks_satisfied, mergeable and merge_state_status, and the column reads UNKNOWN")
COMPLETENESS_RULE = ("complete = a full run (limit_units 0); work-units reconciled with coord's overview (an attempt "
                     "in the entry walked twice, both walks serving exactly the file's slugs, as many as an overview "
                     "row_count read around them); citations and verdicts each "
                     "holding exactly one row per walked unit, under its slug and the walked unit's id, with no "
                     "UNKNOWN row and at most 25 deleted ones each; at most half of the cited PRs with no land time "
                     "as of the take (an UNKNOWN card, or merged_at_state UNKNOWN or stale: a no-land on a card coord "
                     "marks stale is merged_at_state stale, counted apart, and makes citations partial; a stamp coord "
                     "serves under terminal_uncorroborated is merged_at_state uncorroborated, counted apart, and makes "
                     "citations partial rather than counting as no land time), with the coord_pr_status breaker "
                     "closed when "
                     "the card reads ended; verification-metrics ok or partial (the plan files it with verdicts); "
                     "at least half of the 10 other sources (tips, interventions, reverts, red-main, intake, "
                     "slot-hours, h-build, held-rows: every source plan Phase 1 lists but the core; and queue and "
                     "edges, which plan Phase 3b added) ok or partial (the plan's S0 stop rule); edges holding "
                     "exactly one row per walked unit whose status is archived, obsolete or superseded; and at least "
                     "5 distinct ok finding ids in tips and 5 work-unit slugs, the pool the "
                     "verify gate samples. status and verify recompute all of it from the entries and the files, every "
                     "count an entry records that its rows determine from the files, and check each entry's state "
                     "against the states its rows and counts force. Every source that is not ok is listed in "
                     "state_reasons, and so is a coord build (coord_build, read off coord's /health before and after "
                     "the reads) that could not be read or that changed during the take; status and verify require "
                     "state_reasons to be exactly the reasons the entries, the files and coord_build give")


def unread_entry(reason: str, door: str | None = None) -> dict:
    """The entry of a source that was not read: no file, and null counts (never a zero)."""
    return {"path": None, "sha256": None, "sha256_gz": None, "rows": None, "unknown_rows": None, "state": "UNKNOWN",
            "door": door, "reasons": [reason]}


def guarded_read(name: str, door: str, fn) -> Source:
    """Run one reader; an exception is that source's UNKNOWN, never the end of every other read."""
    try:
        return fn()
    except Exception as exc:  # a broad except by design: one reader's defect must not lose the run
        log(f"{name}: the reader raised {type(exc).__name__}; the source is UNKNOWN")
        return failed_source(name, door, f"the reader raised {type(exc).__name__}: {str(exc)[:200]}")


def core_short(name: str, entry: object) -> str | None:
    """Why a core source's entry is not read whole, or None. The one test snapshot_state and the
    manifest's sources_readable.core_whole both apply."""
    if not isinstance(entry, dict):
        return "no manifest entry"
    if entry.get("state") not in ("ok", "partial"):
        return f"state {entry.get('state')}"
    if entry.get("unknown_rows") != 0:
        return f"unknown_rows {entry.get('unknown_rows')}"
    if name == "work-units":
        return reconciliation_problem(entry)
    if name in DELETION_SOURCES and (why := deletion_problem(entry)) is not None:
        return why
    return card_rule(entry) if name == "citations" else None


def population_problems(rows: dict[str, list]) -> list[str]:
    """Why citations and verdicts do not each hold exactly one row per walked work unit, or []: every
    row names a slug the walk served, every walked slug has one row, and each row's work_unit_id is
    the id the walk served under that slug. `rows` maps a core source to its rows."""
    missing = [name for name in CORE_SOURCES if name not in rows]
    if missing:
        return [f"the population cross-check needs the rows of {', '.join(missing)}"]
    problems: list[str] = []
    walked: dict[str, object] = {}
    for unit in rows["work-units"]:
        slug = unit.get("slug") if isinstance(unit, dict) else None
        if not isinstance(slug, str) or slug in walked:
            problems.append("work-units holds a row with no slug" if not isinstance(slug, str)
                            else f"work-units holds slug {slug} twice")
            continue
        walked[slug] = unit.get("id")
    for name in ("citations", "verdicts"):
        seen: set[str] = set()
        stray: list[str] = []
        twice: list[str] = []
        other_id: list[str] = []
        for row in rows[name]:
            slug = row.get("slug") if isinstance(row, dict) else None
            if not isinstance(slug, str) or slug not in walked:
                stray.append(str(slug)[:80])
            elif slug in seen:
                twice.append(slug)
            else:
                seen.add(slug)
                if row.get("work_unit_id") != walked[slug]:
                    other_id.append(slug)
        unread = sorted(set(walked) - seen)
        if unread:
            problems.append(f"{name} has no row for {len(unread)} of the {len(walked)} walked units "
                            f"(first: {', '.join(unread[:3])})")
        for what, slugs in (("rows naming no slug the walk served", stray), ("slugs with more than one row", twice),
                            ("rows naming another work unit id than the walk served", other_id)):
            if slugs:
                problems.append(f"{name} holds {len(slugs)} {what} (first: {', '.join(sorted(slugs)[:3])})")
    return problems


def state_reasons_problem(recomputed: list[str], recorded: object) -> str | None:
    """Why a manifest's state_reasons are not the reasons snapshot_state recomputes from its entries,
    files and coord_build, or None when they are the same list. status and verify require them equal,
    so every reason take stated (a coord build that changed during the take among them) is one its
    published inputs give, and none of those is left out."""
    if recorded == recomputed:
        return None
    if not isinstance(recorded, list):
        return (f"manifest state_reasons is {type(recorded).__name__}, not the list of the {len(recomputed)} reasons "
                "its entries, files and coord_build give")
    missing = [r for r in recomputed if r not in recorded]
    extra = [r for r in recorded if r not in recomputed]
    return (f"manifest state_reasons ({len(recorded)}) are not the {len(recomputed)} reasons its entries, files and "
            "coord_build give"
            + (f"; left out: {missing[0][:160]!r}" if missing else "")
            + (f"; not given by them: {str(extra[0])[:160]!r}" if extra else "")
            + ("" if missing or extra else "; the same reasons in another order or count"))


def health_answered(status: int, doc: object) -> bool:
    """A 503 from /health that names a commit sha: coord's own degraded answer (routes.rs), not a fault."""
    return (status == 503 and isinstance(doc, dict) and isinstance(doc.get("build_sha"), str)
            and re.fullmatch(r"[0-9a-f]{40}", doc["build_sha"]) is not None)


def read_coord_build(coord: Coord) -> dict:
    """The coord build as coord's /health names it (build_sha, built_at, schema_version), with when
    it was read, the HTTP status and /health's own status, or why it could not be read. /health names
    the build of the replica that answered it: a sample of the build serving the take, not a record of
    which build served each read. A degraded /health (coord's database or redis probe failed) answers
    503 and still names the answering process's build (routes.rs), so it is a read of the build too.
    The coord_build_info MCP tool serves the same build_sha, behind the introspect scope a device
    credential need not carry. That degraded answer is final at once (health_answered), where a 503
    naming no build, such as a proxy's, is retried as any other."""
    read_at = now_iso()
    status, doc = coord.get("/health", door="health", final=health_answered)
    if status not in (200, 503) or not isinstance(doc, dict):
        return {"read_at": read_at, "error": f"http {status}: {str(doc)[:200]}"}
    health = doc.get("status")
    build = {"read_at": read_at, "http_status": status, "health": None if health is None else str(health)[:40],
             **{key: doc.get(key) for key in ("build_sha", "built_at", "schema_version")}}
    if not (isinstance(build["build_sha"], str) and re.fullmatch(r"[0-9a-f]{40}", build["build_sha"])):
        build["error"] = f"http {status}: build_sha {str(build['build_sha'])[:60]!r} is not a commit sha"
    return build


def build_problems(build: object) -> list[str]:
    """Why a manifest's coord_build does not show /health naming one build before and after the take's
    reads: a read before or after them that failed, or /health naming one build before the reads and
    another after them (a deploy during the take, so its rows may come from either build)."""
    def unread(read: object) -> str | None:
        if not isinstance(read, dict):
            return "no record of the read"
        if read.get("error") is not None:
            return str(read.get("error"))[:200]
        if not (isinstance(read.get("build_sha"), str) and re.fullmatch(r"[0-9a-f]{40}", read["build_sha"])):
            return f"build_sha {str(read.get('build_sha'))[:60]!r} is not a commit sha"
        return None

    ends = {end: build.get(end) if isinstance(build, dict) else None for end in ("before", "after")}
    problems = [f"coord's build could not be read {end} the take ({why})"
                for end, read in ends.items() if (why := unread(read)) is not None]
    if not problems and ends["before"].get("build_sha") != ends["after"].get("build_sha"):
        problems.append(f"coord's build changed during the take: /health named {ends['before']['build_sha'][:12]} "
                        f"before the reads and {ends['after']['build_sha'][:12]} after them, so its rows may come from "
                        "either build")
    return problems


def edges_population_problem(rows: dict[str, list]) -> str | None:
    """Why edges does not hold exactly one row per walked unit whose status is archived, obsolete or
    superseded, under its slug and the walked unit's id, or None. Checked only when both files' rows
    are at hand (an edges entry with no file is UNKNOWN on its own)."""
    if "edges" not in rows or "work-units" not in rows:
        return None
    ended = {u.get("slug"): u.get("id") for u in rows["work-units"]
             if isinstance(u, dict) and u.get("status") in ENDED_STATUSES}
    seen: dict = {}
    for row in rows["edges"]:
        slug = row.get("slug") if isinstance(row, dict) else None
        if slug in seen or slug not in ended or row.get("work_unit_id") != ended[slug]:
            return (f"edges holds a row (slug {str(slug)[:80]}) that is not one per walked unit whose status is "
                    f"{', '.join(ENDED_STATUSES)}, under its slug and id")
        seen[slug] = True
    if len(seen) != len(ended):
        return f"edges holds {len(seen)} rows, and the walk served {len(ended)} units whose status ended them"
    return None


def snapshot_state(files: dict, limit_units: object, rows: dict[str, list],
                   build: object, schema: str = SCHEMA) -> tuple[str, list[str]]:
    """The snapshot's state, from its manifest entries and the rows of its core files (take passes
    the rows it wrote, status and verify the published files'), so status and verify recompute it.
    `build` is the manifest's coord_build: a build that could not be read, or one that changed during
    the take, is stated among the reasons and leaves the state as it is. `schema` is the manifest's,
    one of JUDGED_SCHEMAS: it decides which sources the manifest holds."""
    others, sources = OTHER_SOURCES_BY_SCHEMA[schema], SOURCES_BY_SCHEMA[schema]

    def entry(name: str) -> dict:
        found = files.get(name)
        return found if isinstance(found, dict) else {"state": "UNKNOWN", "reasons": ["no manifest entry"]}

    state = "complete"
    reasons: list[str] = []
    short = [f"{name} ({why})" for name in CORE_ENTRIES if (why := core_short(name, files.get(name))) is not None]
    if short:
        state = "UNKNOWN"
        reasons.append(f"core source(s) not read whole: {', '.join(short)}; a snapshot needs work-units reconciled, "
                       "citations and verdicts with no UNKNOWN row, the cited PRs' land stamps, and "
                       "verification-metrics read")
    elif problems := population_problems(rows):
        state = "UNKNOWN"
        reasons.append("citations and verdicts do not cover the walked work units one row each: "
                       + "; ".join(problems))
    readable = [name for name in others if entry(name).get("state") in ("ok", "partial")]
    if len(readable) * 2 < len(others):
        state = "UNKNOWN"
        reasons.append(f"only {len(readable)} of {len(others)} other sources are readable; the plan's S0 "
                       "stop rule needs at least half")
    if limit_units == 0 and (why_edges := edges_population_problem(rows)) is not None:
        state = "UNKNOWN"
        reasons.append(f"the edges source does not cover the walk: {why_edges}")
    pools = {name: count_of(entry(name), "detail_sample_pool") if entry(name).get("path") else 0
             for name in SAMPLE_SOURCES}
    if any(n < SAMPLE_SIZE for n in pools.values()):
        state = "UNKNOWN"
        reasons.append(f"the verify gate samples {SAMPLE_SIZE} distinct ok tip finding ids and {SAMPLE_SIZE} "
                       f"work-unit slugs, and this snapshot holds {pools['tips']} and {pools['work-units']}")
    if not is_count(limit_units):
        state = "UNKNOWN"
        reasons.append(f"the manifest's limit_units is {str(limit_units)[:40]}, so whether every unit was read is "
                       "not stated")
    elif limit_units:
        state = "SMOKE"
        reasons.append(f"--limit-units {limit_units}: a smoke run, never a snapshot")
    reasons.extend(build_problems(build))
    for name in sorted(set(files) | set(sources)):
        e = entry(name)
        if e.get("state") != "ok":
            reasons.append(f"{name} ({e.get('state')}): " + "; ".join(entry_reasons(e)))
    return state, reasons


def take_usage_problem(args: argparse.Namespace) -> str | None:
    """Why take's arguments cannot make a snapshot, or None: checked before the credential or any read."""
    if args.first and not args.tenant:
        return ("--first needs --tenant <uuid>: the first snapshot pins the chain to a tenant, and it must be the "
                "one proven to own qontinui-dev-notes, not whichever one the device credential names")
    if not (args.rules_root or args.prev_root):
        return ("--rules-root is required without --prev-root: the qontinui-dev-notes checkout whose personal data scan "
                "says which e-mail addresses the snapshot may not hold")
    if args.tenant and not UUID_RE.match(args.tenant):
        return f"--tenant {args.tenant!r} is not a lowercase uuid"
    if not isinstance(args.date, str) or not DATE_RE.match(args.date):
        return f"--date {args.date!r} is not YYYY-MM-DD"
    if args.date != (today := utc_today()):
        return (f"--date {args.date} is not the UTC date this run starts on ({today}): a snapshot is named by the "
                "date it was taken")
    if os.path.basename(os.path.normpath(args.out)) != args.date:
        return (f"--out {args.out} is not named by --date {args.date}: status writes the STATUS line from the "
                "manifest's date and refuses a directory named otherwise")
    if args.workers < 1 or args.mcp_workers < 1 or args.limit_units < 0:
        return "--workers and --mcp-workers must be at least 1, and --limit-units at least 0"
    if isinstance(args.phase, bool) or not isinstance(args.phase, int) or args.phase not in TAKE_PHASES:
        return (f"--phase {args.phase!r} is not a plan phase that takes a snapshot: 1 (the baseline) or 4 (the "
                "weekly run)")
    if not isinstance(args.procedure_commit, str) or not re.fullmatch(r"[0-9a-f]{40}", args.procedure_commit):
        return (f"--procedure-commit {str(args.procedure_commit)[:60]!r} is not a 40-hex commit: a snapshot records the "
                f"{EVALS_REPO} commit whose {PROCEDURE_PATH} took it, and verify reads the procedure there")
    if not args.evals_root:
        return (f"--evals-root is required: the {EVALS_REPO} checkout at --procedure-commit, which take checks is "
                "that commit, clean, and holds the bytes that run")
    return coord_base_problem(COORD)


def procedure_problem(args: argparse.Namespace, running: bytes) -> str | None:
    """Why the bytes that run are not the procedure at --procedure-commit in --evals-root, or None. The checkout's
    HEAD must be that commit, its tracked files unchanged (an edited file there would be a procedure no commit holds),
    and the running file's bytes the commit's PROCEDURE_PATH, read through pinned-read.sh. Every git runs under
    git_read_env(), as verify's reads do."""
    root, commit = args.evals_root, args.procedure_commit
    head = own_git(root, "rev-parse", "--verify", "HEAD^{commit}")
    if head.returncode != 0:
        return f"--evals-root {root}: git rev-parse HEAD failed ({git_said(head)})"
    if head.stdout.strip() != commit:
        return (f"--evals-root {root} is at {head.stdout.strip()[:40]}, not --procedure-commit {commit}: check out the "
                "commit the run names")
    dirty = own_git(root, "status", "--porcelain", "--untracked-files=no")
    if dirty.returncode != 0:
        return f"--evals-root {root}: git status failed ({git_said(dirty)})"
    if dirty.stdout.strip():
        return (f"--evals-root {root} has changes to tracked files ({dirty.stdout.strip().splitlines()[0][:120]}): a "
                "procedure taken from a dirty tree is one no commit holds")
    pinned_read = args.pinned_read or default_pinned_read(args.prev_root or root)
    with tempfile.TemporaryDirectory() as tmp:
        state, recorded = pinned_cat(pinned_read, root, commit, PROCEDURE_PATH, os.path.join(tmp, "procedure.py"))
    if recorded is None:
        return f"{PROCEDURE_PATH} is {state} at {commit} in {root}"
    if recorded != running:
        return (f"the running file ({os.path.abspath(__file__)}, sha256 {sha256(running)[:16]}) is not {PROCEDURE_PATH} "
                f"at {commit} (sha256 {sha256(recorded)[:16]}): run the procedure the commit holds")
    return None


def cmd_take(args: argparse.Namespace) -> int:
    problem = take_usage_problem(args)
    if problem is not None:
        log(f"{problem}; nothing read")
        return 2
    with open(os.path.abspath(__file__), "rb") as fh:
        running = fh.read()  # the bytes that run, read once: checked against the commit, then hashed
    if (problem := procedure_problem(args, running)) is not None:
        log(f"{problem}; nothing read")
        return 2
    rules_root = args.rules_root or args.prev_root
    rules, why = load_rules(args.pinned_read or default_pinned_read(rules_root), rules_root,
                            args.rules_ref or args.prev_ref)
    if rules is None:
        log(f"the personal data scan's rules cannot be applied ({why}), so no row could be redacted; nothing read")
        return 2
    with contextlib.closing(rules):
        if args.prev_root:  # the repository the snapshot is published to, whose history verify looks for the rules in
            sha, why = resolve_ref(args.pinned_read or default_pinned_read(args.prev_root), args.prev_root, args.prev_ref)
            known = None
            if sha is not None:
                known, why = rules_history(args.prev_root, rules.commit, sha)
            if not known:
                log(f"verify at {args.prev_ref} could not accept a snapshot redacted by these rules ({why}); nothing read")
                return 2
        return take_snapshot(args, running, rules)


def take_snapshot(args: argparse.Namespace, running: bytes, rules: Rules) -> int:
    """take, once its arguments, its procedure and the redaction rules are known good."""
    cred = Credential()
    try:
        left = cred.seconds_left()
    except CredentialError as exc:
        log(f"no usable device credential ({exc}); nothing read")
        return 2
    if left < args.min_credential_minutes * 60:
        log(f"the device credential expires in {int(left // 60)} min, under the {args.min_credential_minutes} min "
            "this run needs; refresh it and re-run")
        return 2
    if args.tenant and args.tenant != cred.tenant_id:
        log(f"the device credential names tenant {cred.tenant_id}, not --tenant {args.tenant}; nothing read")
        return 2
    procedure_sha = sha256(running)  # the bytes that run, hashed before any read
    try:
        os.makedirs(args.out, exist_ok=True)
        not_empty = bool(os.listdir(args.out))
    except OSError as exc:
        log(f"--out {args.out} cannot be used as a directory ({type(exc).__name__}: {exc}); nothing read")
        return 2
    if not_empty:
        log(f"{args.out} is not empty; a snapshot is written into an empty directory only")
        return 2
    prev: Prev | None = None
    try:
        if args.prev_root:
            with tempfile.TemporaryDirectory() as tmp:
                dirs, why = fetch_prev(args.prev_root, args.prev_ref,
                                       args.pinned_read or default_pinned_read(args.prev_root), tmp)
                if not dirs:
                    log(f"no previous snapshot: {why}")
                    return 2
                prev = load_prev(dirs)
        elif args.prev_dir:
            prev = load_prev([args.prev_dir])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        log(f"the previous snapshot cannot be loaded ({type(exc).__name__}: {exc}); nothing read")
        return 2
    if prev is not None:
        log(f"previous snapshot {prev.date}: manifest {prev.sha}; {prev.note}")
        if not args.date > prev.date:
            log(f"--date {args.date} is not later than the previous snapshot's {prev.date}; a chain runs forward in "
                "time; nothing read")
            return 2
        if prev.tenant != cred.tenant_id:
            log(f"the previous snapshot was taken for tenant {prev.tenant} and the device credential names tenant "
                f"{cred.tenant_id}: a chain holds one tenant's population; nothing read")
            return 2
    coord = Coord(cred, COORD)
    api = Coord(cred, PLAN_LIBRARY_API)  # the same device JWT, sent to qontinui-web's plan library alone
    started = now_iso()
    log(f"snapshot {args.date}: tenant {cred.tenant_id} device {cred.device_id}")
    build_before = read_coord_build(coord)
    log(f"coord build before the reads: {build_before.get('build_sha')} ({build_before.get('error') or 'read'})")

    files: dict = {}
    written: dict[str, list] = {}  # the rows of each core source whose file was written, as the file holds them
    redactions: dict[str, dict[str, int]] = {}  # each written file's redaction counts

    def keep(src: Source) -> Source:
        """Write the source's file, redacted, as soon as it is read; one that cannot be redacted or written is that
        source's UNKNOWN. The source's own rows stay as coord served them, for the reads that follow."""
        try:
            rows, counts = redacted_rows(rules, src.name, src.rows)
            entry = write_source(args.out, src, rows)
            if entry.get("path"):
                with open(os.path.join(args.out, entry["path"]), "rb") as fh:
                    refused = rules.refused(fh.read(), entry["path"])
                if refused:
                    raise RulesError(f"the personal data scan refuses {refused} address(es) in the redacted file")
                redactions[entry["path"]] = counts
                if src.name in (*CORE_SOURCES, "edges"):
                    written[src.name] = rows
            files[src.name] = entry
        except Exception as exc:  # a broad except by design: see guarded_read
            with contextlib.suppress(OSError):
                os.remove(os.path.join(args.out, source_file(src.name)))
            log(f"{src.name}: its file could not be written ({type(exc).__name__}); the source is UNKNOWN")
            files[src.name] = unread_entry(f"read, but its file could not be written ({type(exc).__name__}: "
                                           f"{str(exc)[:200]})", src.door)
        return src

    units_src = keep(guarded_read("work-units", "GET /coord/agent-work-units", lambda: read_work_units(coord)))
    reverts: dict | None = None
    if files["work-units"]["state"] not in ("ok", "partial"):
        for name in (n for n in SOURCES if n != "work-units"):
            files[name] = unread_entry("not read: the work-unit walk is UNKNOWN, so the run stopped before any "
                                       "other read")
    else:
        units = units_src.rows[: args.limit_units] if args.limit_units else units_src.rows
        try:
            citations_src, repos = read_citations(coord, units, args.workers, args.mcp_workers)
        except Exception as exc:  # a broad except by design: see guarded_read
            citations_src, repos = failed_source("citations", "GET /coord/agent-work-units/:slug/citations",
                                                 f"the reader raised {type(exc).__name__}: {str(exc)[:200]}"), []
        keep(citations_src)
        keep(guarded_read("verdicts", "GET /coord/verification/verdicts",
                          lambda: read_verdicts(coord, units, args.workers)))
        keep(guarded_read("verification-metrics", "GET /coord/verification/metrics", lambda: read_document(
            coord, "verification-metrics",
            "GET /coord/verification/metrics (coord_query_verification_metrics), default window",
            "/coord/verification/metrics", None)))
        keep(guarded_read("tips", "GET /coord/agent-findings?finding_id=", lambda: read_tips(
            coord, prev.ids if prev else [], prev.gap if prev else None, args.workers)))
        keep(guarded_read("interventions", "GET /coord/overlord/interventions", lambda: read_interventions(coord)))
        keep(guarded_read("red-main", "GET /coord/alerts?kind=red_main", lambda: read_red_main(coord)))
        # The cited-repo set is whole when every unit has a definite citations row (ok or deleted).
        unread_units = len(units) - sum(1 for r in citations_src.rows if not row_unknown(r))
        cited_repos_gap = f"{unread_units} of {len(units)} units' citations UNKNOWN" if unread_units else None
        keep(guarded_read("intake", "GET /coord/launch-budget?repo=",
                          lambda: read_intake(coord, repos, args.workers, cited_repos_gap)))
        keep(guarded_read("slot-hours", "GET /coord/session-runs/stats", lambda: read_document(
            coord, "slot-hours",
            "GET /coord/session-runs/stats (coord_query_session_load view=stats), window=400d group_by=work_type",
            "/coord/session-runs/stats", {"window": "400d", "group_by": "work_type"})))
        keep(guarded_read("held-rows", "GET /coord/agent-findings?topic=findings-steward:journal",
                          lambda: read_held_rows(coord, args.workers)))
        keep(guarded_read("queue", "GET /coord/verification/queue", lambda: read_queue(coord)))
        api_refusal = coord_base_problem(PLAN_LIBRARY_API)
        if api_refusal is not None:
            api_refusal = f"PLAN_LIBRARY_API_URL may not be used: {api_refusal}"
        else:
            try:
                if not cred.has_claim("user_id"):
                    api_refusal = ("the device JWT carries no user_id claim, and the plan-library api answers 401 to "
                                   "one without it (qontinui-web deps.py: \"Device token missing user_id claim.\")")
            except CredentialError as exc:
                api_refusal = f"no usable device credential ({exc})"
        keep(guarded_read("edges", f"GET {PLAN_LIBRARY_PATH}", lambda: read_edges(
            api, units, units_src.rows, args.workers, api_refusal)))
        try:
            reverts = read_revert_door(coord)
        except Exception as exc:  # a broad except by design: see guarded_read
            reverts = {"state": "UNKNOWN", "reason": f"the revert-door reader raised {type(exc).__name__}",
                       "door_pr": None}
        files["reverts"] = {**unread_entry(reverts["reason"], "none served"), "detail_door_pr": reverts["door_pr"]}
        files["h-build"] = unread_entry(H_BUILD_UNKNOWN, "none served")
    build_after = read_coord_build(coord)
    log(f"coord build after the reads: {build_after.get('build_sha')} ({build_after.get('error') or 'read'})")
    try:
        # An entry's reasons and coord's /health answer can quote an address too: redacted before the state is
        # computed, so its state_reasons are the ones the published entries give.
        (files, coord_build), counts = rules.redact([files, {"before": build_before, "after": build_after}])
    except RulesError as exc:
        log(f"the manifest's entries could not be redacted ({exc}); no manifest written")
        return 2
    state, reasons = snapshot_state(files, args.limit_units, written, coord_build)
    breakers = coord.breaker_report()
    api_breakers = api.breaker_report()
    manifest = {
        "schema": SCHEMA,
        "plan": PLAN,
        "phase": f"Phase {args.phase}",
        "date": args.date,
        "limit_units": args.limit_units,
        "state": state,
        "state_reasons": reasons,
        "completeness_rule": COMPLETENESS_RULE,
        "sample_rule": SAMPLE_RULE,
        "sources_readable": {"core_whole": [n for n in CORE_ENTRIES if core_short(n, files.get(n)) is None],
                             "others_readable": sum(1 for n in OTHER_SOURCES
                                                    if files[n]["state"] in ("ok", "partial")),
                             "others": len(OTHER_SOURCES)},
        "taken": {"started": started, "ended": now_iso()},
        "prev": prev.sha if prev else None,
        "prev_note": prev.note if prev else "the first snapshot: no ids carried",
        "procedure": {"repo": EVALS_REPO, "commit": args.procedure_commit, "path": PROCEDURE_PATH,
                      "sha256": procedure_sha},
        "coord": COORD,
        "plan_library_api": PLAN_LIBRARY_API,
        "coord_build": coord_build,
        "credential": {"kind": "coord device JWT", "tenant_id": cred.tenant_id, "device_id": cred.device_id},
        "requests": {"sent": coord.requests, "retried": coord.retries, "breakers": breakers,
                     "breakers_open": {door: b["last_reason"] for door, b in breakers.items() if b["open_now"]},
                     "plan_library_api": {"sent": api.requests, "retried": api.retries, "breakers": api_breakers,
                                          "breakers_open": {door: b["last_reason"] for door, b in api_breakers.items()
                                                            if b["open_now"]}}},
        "columns": {
            "red_main_episodes": "red-main.jsonl.gz",
            "intake_class": "intake.jsonl.gz (repo_intake at snapshot time; a unit's class over time is not served)",
            "slot_hours": "slot-hours.json.gz",
            "h_build": "UNKNOWN (see files.h-build): the time a PR first went green and conflict-free is served by "
                       "no door in bulk. citations.jsonl.gz holds each card's current required_checks_satisfied, "
                       "mergeable, merge_state_status and merged_at (scoped by land_stamp, with merged_at_state "
                       "saying whether coord's contract makes it a reading)",
            "size": "citations.jsonl.gz delivery.phases_declared (null is UNKNOWN, never 0)",
            "reverts": "UNKNOWN (see files.reverts)",
            "queue": "queue.jsonl.gz (coord's verification-queue candidates, each with selection and bucket; "
                     "files.queue records effective_rate_bp, window, population, selected_total, limit and "
                     "truncated, and while truncated is not false the list is not whole and the entry is UNKNOWN)",
            "successor": "edges.jsonl.gz (one row per archived, obsolete or superseded unit: its plan artifacts and "
                         "the supersedes edges into them, each with the successor's work unit; a row whose state is "
                         "UNKNOWN is a successor not read, never 'no successor')",
        },
        "files": files,
    }
    try:
        (manifest,), rest = rules.redact([manifest])
        redactions["manifest.json"] = {key: counts[key] + rest[key] for key in counts}
        manifest["redaction"] = rules.record(redactions)
        manifest_bytes = manifest_text(manifest)
        if refused := rules.refused(manifest_bytes, "manifest.json"):
            raise RulesError(f"the personal data scan refuses {refused} address(es) in the redacted manifest")
    except RulesError as exc:
        log(f"manifest.json could not be redacted ({exc}); no manifest written")
        return 2
    try:
        with open(os.path.join(args.out, "manifest.json"), "wb") as out:
            out.write(manifest_bytes)
    except OSError as exc:
        log(f"manifest.json could not be written ({type(exc).__name__}: {exc})")
        return 2
    summary_files = {k: {"rows": v.get("rows"), "state": v.get("state"), "unknown_rows": v.get("unknown_rows")}
                     for k, v in files.items()}
    print(json.dumps({"state": state, "manifest_sha256": sha256(manifest_bytes), "rows": total_rows(files),
                      "files": summary_files}, sort_keys=True))
    return 0 if state == "complete" else 3


# ── checking a snapshot's files against its manifest (status and verify) ───


def parse_manifest(data: bytes) -> dict | None:
    """The manifest as a dict with a `files` object, or None when it is not one."""
    try:
        manifest = json.loads(data)
    except ValueError:
        return None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
        return None
    return manifest


def decode_rows(path: str, raw: bytes) -> list:
    """A file's rows: one JSON document for a .json.gz, one per line for a .jsonl.gz.
    ValueError when they do not parse."""
    text = raw.decode("utf-8")
    if path.endswith(".json.gz"):
        return [json.loads(text)]
    return [json.loads(line) for line in text_lines(text)]


def walk_problem(name: str, entry: dict) -> str | None:
    """Why an interventions or red-main entry records no walk that reconciled with its file, or
    None: an attempt with no error whose distinct rows equal both the total coord served and the
    file's rows (for interventions, with no chain walked twice)."""
    attempts, rows = entry.get("detail_attempts"), entry.get("rows")
    total = "total_matching" if name == "interventions" else "total_count"
    for attempt in attempts if isinstance(attempts, list) else []:
        if not isinstance(attempt, dict) or attempt.get("error") is not None or not is_count(rows):
            continue
        if attempt.get("unique") == attempt.get(total) == rows and (name != "interventions"
                                                                    or attempt.get("rows") == rows):
            return None
    return f"no attempt walked {rows} distinct rows, equal to coord's {total}, without error"


def state_floors(name: str, entry: dict, rows: list) -> list[tuple[str, str]]:
    """The states a source's own rows and counts force on it, each with why. Rows or fields counted
    UNKNOWN make it at least partial; a population its record does not show whole makes it
    UNKNOWN. A state can sit above these for a reason no count records (a findings window not read
    whole), which its reasons then name; recount fails a state below one."""
    floors: list[tuple[str, str]] = []

    def total(key: str) -> int:
        value = entry.get(f"detail_{key}")
        return sum(v for v in value.values() if is_count(v)) if isinstance(value, dict) else 0

    if name in ROW_STATE_SOURCES:
        unknown = sum(1 for r in rows if row_unknown(r))
        if unknown:
            floors.append(("UNKNOWN" if unknown == len(rows) else "partial", f"{unknown} of {len(rows)} rows UNKNOWN"))
    if name in DELETION_SOURCES and (why := deletion_problem(entry)) is not None:
        floors.append(("UNKNOWN", why))
    if name == "work-units":
        if (why := reconciliation_problem(entry)) is not None:
            floors.append(("UNKNOWN", why))
        if count_of(entry, "detail_vet_state_unknown_rows"):
            floors.append(("partial", f"{entry['detail_vet_state_unknown_rows']} rows whose vet_state is UNKNOWN"))
    elif name == "citations":
        if (why := card_rule(entry)) is not None:
            floors.append(("UNKNOWN", why))
        for key in ("pr_cards_unknown", "pr_cards_land_unknown", "pr_cards_land_uncorroborated",
                    "pr_cards_land_stale", "units_merged_degraded", "citations_malformed"):
            if count_of(entry, f"detail_{key}"):
                floors.append(("partial", f"detail_{key} {entry[f'detail_{key}']}"))
        for key in ("pr_cards_land_misjudged", "pr_cards_copies_differ"):
            if count_of(entry, f"detail_{key}"):
                floors.append(("UNKNOWN", f"detail_{key} {entry[f'detail_{key}']}: its PR cards' land states are not "
                                          "the ones their own fields and citations force"))
    elif name == "tips":
        if total("ids_not_uuid"):
            floors.append(("partial", f"{total('ids_not_uuid')} named ids that are not uuids, not read"))
        if entry.get("detail_union_gaps") != []:
            floors.append(("UNKNOWN", "its union of ids is not recorded whole (detail_union_gaps "
                                      f"{str(entry.get('detail_union_gaps'))[:120]})"))
        if entry.get("detail_chain_gap") is not None:
            floors.append(("UNKNOWN", f"a chain gap is recorded (detail_chain_gap "
                                      f"{str(entry.get('detail_chain_gap'))[:120]})"))
    elif name == "intake" and total("intake_class_unknown_by_reason"):
        floors.append(("partial", f"{total('intake_class_unknown_by_reason')} repos whose served intake class is "
                                  "UNKNOWN"))
    elif name == "held-rows":
        journal = entry.get("detail_journal")
        stated, listed = ((journal.get("counts_held_at_cap"), journal.get("held_at_cap")) if isinstance(journal, dict)
                          else (None, None))
        if not (is_count(stated) and stated == listed):
            floors.append(("UNKNOWN", f"the journal's counts.held_at_cap {stated} is not the number of at_cap rows "
                                      "it lists"))
        if not (isinstance(journal, dict) and journal.get("window_sound") is True):
            floors.append(("UNKNOWN", "the journal window's created_at values are not recorded as all parsing, so "
                                      "its newest row was not soundly chosen"))
        if not (isinstance(journal, dict) and journal.get("held_is_list") is True):
            floors.append(("UNKNOWN", "the newest journal row is not recorded as carrying an artifact_refs.held "
                                      "list"))
    elif name in ("interventions", "red-main"):
        if (why := walk_problem(name, entry)) is not None:
            floors.append(("UNKNOWN", why))
        if name == "interventions" and count_of(entry, "detail_history_not_whole"):
            floors.append(("partial", f"{entry['detail_history_not_whole']} chains whose history coord did not "
                                      "serve whole"))
    elif name == "queue":
        if (why := queue_problem(entry)) is not None:
            floors.append(("UNKNOWN", why))
        # Deliberately for every schema, /9 included: coord pages strictly after (arm, work_unit_id), so a unit
        # listed twice is a list that cannot be trusted whole whichever procedure read it. str(): a tampered id
        # that is not hashable must read as a FAIL, never crash status or verify.
        ids = [str(r.get("work_unit_id")) for r in rows if isinstance(r, dict)]
        if len(set(ids)) != len(ids):
            floors.append(("UNKNOWN", f"the file lists {len(ids) - len(set(ids))} work unit(s) more than once"))
    elif name == "edges" and count_of(entry, "detail_successors_unknown"):
        floors.append(("partial", f"{entry['detail_successors_unknown']} supersedes edges whose successor is UNKNOWN"))
    elif name in DOCUMENT_SOURCES and rows and isinstance(rows[0], dict) and rows[0].get("degraded") is True:
        floors.append(("UNKNOWN", "coord answered degraded"))
    return floors


def recounted(name: str, rows: list) -> dict:
    """Every detail_ count a `name` entry records that its file's rows determine, from the rows."""
    if name == "citations":
        return citation_counts(rows)
    if name == "verdicts":
        return verdict_counts(rows)
    if name == "tips":
        return tip_counts(rows)
    if name == "intake":
        return {"intake_class_unknown_by_reason": intake_class_counts(rows)}
    if name == "work-units":
        return unit_counts(rows)
    if name == "interventions":
        return {"history_not_whole": history_not_whole(rows)}
    if name == "queue":
        return queue_counts(rows)
    if name == "edges":
        return edge_counts(rows)
    return {}


def recount(name: str, entry: dict, rows: list) -> list[str]:
    """Where a file's rows disagree with its manifest entry; empty when they agree. Checks the row
    counts, every detail_ count the rows determine (recounted), the held-rows journal's list against
    the file, each ok tip row's body_sha256 against the body it stores (the digest the verify gate
    compares coord's body with), and the entry's state: ok exactly when it records no reason, and
    never below a state its rows and counts force (state_floors)."""
    problems = []
    if len(rows) != entry.get("rows"):
        problems.append(f"{len(rows)} rows in the file, rows={entry.get('rows')} in the manifest")
    if name in ROW_STATE_SOURCES:
        unknown = sum(1 for r in rows if row_unknown(r))
        if unknown != entry.get("unknown_rows"):
            problems.append(f"{unknown} UNKNOWN rows in the file, unknown_rows={entry.get('unknown_rows')} in the "
                            "manifest")
    for key, value in sorted(recounted(name, rows).items()):
        if entry.get(f"detail_{key}") != value:
            problems.append(f"{key} {value} in the file, detail_{key}={entry.get(f'detail_{key}')} in the manifest")
    if name == "held-rows":
        journal = entry.get("detail_journal")
        listed = journal.get("held_at_cap") if isinstance(journal, dict) else None
        if listed != len(rows):
            problems.append(f"{len(rows)} held rows in the file, and the entry's journal lists {listed} of class "
                            "at_cap")
    if name == "tips":
        wrong = [str(r["finding"].get("finding_id"))[:36] for r in rows
                 if isinstance(r, dict) and r.get("state") == "ok" and isinstance(r.get("finding"), dict)
                 and r.get("body_sha256") != body_digest(r["finding"])]
        if wrong:
            problems.append(f"{len(wrong)} ok tip rows whose body_sha256 is not the digest of the body they store "
                            f"(first: {', '.join(wrong[:3])}): the verify gate compares coord's body with that digest")
    state, reasons = entry.get("state"), entry_reasons(entry)
    if state not in STATE_RANK:
        problems.append(f"state {str(state)[:40]!r} is none of ok, partial or UNKNOWN")
        return problems
    if (state == "ok") == bool(reasons):
        problems.append(f"state {state} with {len(reasons)} reason(s): a source is ok exactly when it records none")
    for floor, why in state_floors(name, entry, rows):
        if STATE_RANK[state] < STATE_RANK[floor]:
            problems.append(f"state {state}, and its rows and counts make it at least {floor} ({why})")
    return problems


def check_entries(files: dict, load: Callable[[str], bytes | None],
                  schema: str = SCHEMA) -> tuple[list[tuple[str, str]], dict[str, list]]:
    """Check each manifest entry against its file: both hashes, then the counts recomputed from its rows.
    The manifest must hold an entry for every source and no other, and an entry with no file must be
    UNKNOWN, with null counts and hashes (an UNKNOWN is never rendered as a zero). An entry for a source
    this procedure has no reader for (UNREAD_SOURCES) must be one with no file: take never writes one.

    `load(path)` returns the file's bytes, or None when it could not be read, having recorded why. `schema` is the
    manifest's, one of JUDGED_SCHEMAS: it decides which sources the manifest must hold.
    Returns the result lines and the rows of every file whose hashes matched and whose rows parsed."""
    sources = SOURCES_BY_SCHEMA[schema]
    results: list[tuple[str, str]] = [("FAIL", f"{name}: the manifest has no entry for it, and take writes one for "
                                               "every source") for name in sources if name not in files]
    decoded: dict[str, list] = {}
    for name in sorted(files):
        entry = files[name]
        if name not in sources:
            results.append(("FAIL", f"{str(name)[:80]}: the manifest names a source this procedure does not read"))
            continue
        if not isinstance(entry, dict):
            results.append(("FAIL", f"{name}: the manifest entry is not an object"))
            continue
        path = entry.get("path")
        if path and name in UNREAD_SOURCES:
            results.append(("FAIL", f"{name}: the entry names a file, and no served door lets this procedure read "
                                    "this source: take writes it UNKNOWN with no file"))
            continue
        if not path:
            wrong = ([] if entry.get("state") == "UNKNOWN" else ["only an UNKNOWN source may have no file"]) + [
                f"{key} is {str(entry.get(key))[:20]}: a source with no file records null, never a count or a hash"
                for key in ("rows", "unknown_rows", "sha256", "sha256_gz") if entry.get(key) is not None]
            results.append(("FAIL" if wrong else "PASS", f"{name}: no file, state {entry.get('state')}"
                            + "".join(f"; {w}" for w in wrong)))
            continue
        if path != source_file(name):
            results.append(("FAIL", f"{name}: path {str(path)[:80]!r} is not {source_file(name)}, the one file take "
                                    "writes this source to"))
            continue
        gz = load(path)
        if gz is None:
            continue
        try:
            raw = gunzip(gz)
        except ValueError as exc:
            results.append(("FAIL", f"{name}: {path} is {exc}"))
            continue
        same = sha256(gz) == entry.get("sha256_gz") and sha256(raw) == entry.get("sha256")
        results.append(("PASS" if same else "FAIL", f"{name}: gz {sha256(gz)[:16]} raw {sha256(raw)[:16]}; manifest "
                        f"{str(entry.get('sha256_gz'))[:16]} {str(entry.get('sha256'))[:16]}"))
        if not same:
            continue
        try:
            rows = decode_rows(path, raw)
        except ValueError as exc:
            results.append(("FAIL", f"{name}: its rows do not parse ({type(exc).__name__})"))
            continue
        decoded[name] = rows
        problems = recount(name, entry, rows)
        results.append(("FAIL", f"{name}: " + "; ".join(problems)) if problems
                       else ("PASS", f"{name}: {len(rows)} rows; the counts its entry records match the file"))
    return results, decoded


# ── status ──────────────────────────────────────────────────────────────────

STATUS_TITLE = "# Horizon snapshot ledger"
STATUS_ABOUT = """Plan `2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve`.
One `snapshot:` line per weekly snapshot under `snapshots/<date>/`. A snapshot of
schema `horizon-snapshot/9` or later is taken by `weekly/snapshot.py` in
qontinui/qontinui-factory-evals at the commit its manifest's `procedure.commit`
names, and its `procedure.sha256` is that file's; one of schema
`horizon-snapshot/8` was taken by `ledgers/horizon/snapshot.py` as it stood here
at the commit that last added or modified its `manifest.json` (that history
keeps it; the file no longer lives here). `manifest=` is the sha256 of the
manifest, `prev=` the previous snapshot's, `rows=` the rows across its files.
A manifest with a `redaction` field describes files in which each e-mail address
this repo's personal data scan refuses was replaced by `[EMAIL-<n>]` before they
were hashed; one whose `redaction.procedure` is set was rewritten so after it was
published, by `snapshot.py redact`, and `redaction.seed_manifest_sha256` is the
hash it had. The `chain:` line counts the snapshot lines and says when the `prev` links were
last verified. Other phases of the plan add their own lines (`registration:`,
`a5:`, `ratified:`, `table:`): keep every line you did not write.
"""
# The description sits between these two lines, which only this procedure writes.
STATUS_ABOUT_OPEN = ("<!-- horizon snapshot ledger description: snapshot.py status rewrites the lines up to the "
                     "closing marker -->")
STATUS_ABOUT_CLOSE = "<!-- end of the horizon snapshot ledger description -->"
STATUS_HEADER = f"{STATUS_TITLE}\n\n{STATUS_ABOUT_OPEN}\n{STATUS_ABOUT}{STATUS_ABOUT_CLOSE}\n\n"


class StatusFileError(ValueError):
    """A STATUS.md whose description block status cannot place: its markers are not one opening line
    followed by one closing line."""


def with_status_header(lines: list[str]) -> list[str]:
    """A STATUS.md's lines with the ledger's description in them exactly once, and no line of anyone else's
    dropped. The description sits between STATUS_ABOUT_OPEN and STATUS_ABOUT_CLOSE, lines only this
    procedure writes: when each is there once, in that order, what they enclose is replaced by the
    current STATUS_ABOUT (an edited description updates in place); when neither is, the block is
    added. Another phase may create the file first: one that gave it a title (a first line opening
    `# `) keeps that title, and the block goes below it; a file with no title gets the whole header
    above its lines. Any other count or order of the markers raises StatusFileError: status does not
    guess which lines are its own."""
    opens = [i for i, line in enumerate(lines) if line == STATUS_ABOUT_OPEN]
    closes = [i for i, line in enumerate(lines) if line == STATUS_ABOUT_CLOSE]
    block = [STATUS_ABOUT_OPEN, *text_lines(STATUS_ABOUT), STATUS_ABOUT_CLOSE]
    if len(opens) == len(closes) == 1 and opens[0] < closes[0]:
        return [*lines[:opens[0]], *block, *lines[closes[0] + 1:]]
    if opens or closes:
        raise StatusFileError(f"its description markers are {len(opens)} opening and {len(closes)} closing line(s)"
                              + (", the closing one first" if len(opens) == len(closes) == 1 else "")
                              + ": status writes one opening marker followed by one closing marker, and does not "
                              "guess which lines are its own")
    if lines and lines[0].startswith("# "):
        below = 1
        while below < len(lines) and not lines[below].strip():
            below += 1
        return [*lines[:below], *([""] if below == 1 else []), *block, "", *lines[below:]]
    return text_lines(STATUS_HEADER) + lines


def schema_problem(manifest: dict, judged: tuple[str, ...] = (SCHEMA,)) -> str | None:
    """Why this procedure cannot judge the manifest, or None: status judges SCHEMA alone (it adds the line of a
    snapshot this procedure took), verify any of JUDGED_SCHEMAS, and both draw verify's sample by the one rule the
    manifest must state."""
    if manifest.get("schema") not in judged:
        return (f"the manifest is schema {str(manifest.get('schema'))[:40]!r} and this procedure implements {SCHEMA}"
                + (f" (and judges {', '.join(s for s in judged if s != SCHEMA)})" if len(judged) > 1 else "")
                + ": judge it with the snapshot.py its procedure field names")
    if manifest.get("sample_rule") != SAMPLE_RULE:
        return ("the manifest's sample_rule is not the rule this procedure draws verify's sample by, so its sample "
                "cannot be drawn here: judge it with the snapshot.py whose sha256 its procedure field names")
    return None


def procedure_field_problem(procedure: object) -> str | None:
    """Why a SCHEMA manifest's procedure field does not name the procedure that took it, or None: the repo, a
    40-hex commit, the path, and a sha256, which verify reads and compares at that commit."""
    if not isinstance(procedure, dict):
        return "the manifest's procedure is not an object"
    wrong = [f"{key} {str(procedure.get(key))[:60]!r}" for key, ok in (
        ("repo", procedure.get("repo") == EVALS_REPO), ("path", procedure.get("path") == PROCEDURE_PATH),
        ("commit", isinstance(procedure.get("commit"), str) and re.fullmatch(r"[0-9a-f]{40}", procedure["commit"])),
        ("sha256", isinstance(procedure.get("sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", procedure["sha256"])))
        if not ok]
    if wrong:
        return (f"the manifest's procedure names {', '.join(wrong)}: a {SCHEMA} snapshot names {EVALS_REPO}, a 40-hex "
                f"commit, {PROCEDURE_PATH} and its sha256")
    return None


def chain_links(lines: list[re.Match[str]]) -> list[tuple[bool, str]]:
    """Each snapshot line's link to the line before it, as (holds, what): its prev names that line's
    manifest (the first line's names none), and its date is later than that line's."""
    links: list[tuple[bool, str]] = []
    for i, line in enumerate(lines):
        want = lines[i - 1].group(2) if i else "none"
        links.append((line.group(3) == want, f"STATUS {line.group(1)} prev={line.group(3)}; "
                      + (f"the line before it names manifest {want}" if i else "the first line's prev must be none")))
        if i:
            links.append((line.group(1) > lines[i - 1].group(1),
                          f"STATUS {line.group(1)} follows {lines[i - 1].group(1)}; each snapshot is dated later than "
                          "the one before it"))
    return links


def manifest_link(line: re.Match[str], data: bytes) -> tuple[bool, str]:
    """Whether a published manifest is the one its STATUS line names: it hashes to the line's
    manifest= and its own prev is the line's prev=."""
    older = parse_manifest(data)
    older_prev = (older.get("prev") or "none") if older is not None else "<not a manifest>"
    return (sha256(data) == line.group(2) and older_prev == line.group(3),
            f"snapshot {line.group(1)}: manifest.json hashes to {sha256(data)} with prev {older_prev}; STATUS names "
            f"{line.group(2)} prev={line.group(3)}")


STATUS_PATH = "ledgers/horizon/STATUS.md"


def status_new_problem(args: argparse.Namespace) -> str | None:
    """Why `--status-in new` may not start STATUS.md, or None. new stands for a ref that holds no STATUS.md, and only a
    read of the ref shows that: so status refuses new without --root, when --ref holds a STATUS.md (another phase may
    have written it first, and a file started anew would drop its lines while a push based on its blob passed), when
    it holds a directory at that path (no push can give it new), and when the read does not answer (UNKNOWN is not
    absence)."""
    if not args.root:
        return ("--status-in new stands for a ref that holds no STATUS.md, which only a read of it shows: give --root "
                "<a fetched qontinui-dev-notes checkout> and --ref <the commit the run read>")
    pinned_read = args.pinned_read or default_pinned_read(args.root)
    sha, why = resolve_ref(pinned_read, args.root, args.ref)
    if sha is None:
        return why
    state, kind = pinned_kind(pinned_read, args.root, sha, STATUS_PATH)
    if state == "MISSING_AT_REF" and kind != "none":
        return (f"--status-in new, and {args.ref} ({sha}) holds {STATUS_PATH} as a {kind}, not a file: a push giving "
                "it new would be refused, and nothing here can start the file")
    if state == "FOUND":
        return (f"--status-in new, and {args.ref} ({sha}) holds {STATUS_PATH}: run status on the copy read there, "
                "which keeps every line it holds, and base the push's STATUS.md on that copy's blob")
    if state != "MISSING_AT_REF":
        return f"whether {args.ref} ({sha}) holds {STATUS_PATH} is {state}: --status-in new needs it read as absent"
    return None


def published_chain_problems(args: argparse.Namespace, lines: list[re.Match[str]]) -> list[str]:
    """Why the snapshot lines STATUS.md already holds are not a hash chain of the manifests published
    at --ref in --root, or []: each manifest is read there and must be the one its line names."""
    if not args.root:
        return [f"STATUS.md names {len(lines)} earlier snapshot(s), and status re-hashes their published manifests "
                "to verify the chain: give --root <a fetched qontinui-dev-notes checkout>"]
    pinned_read = args.pinned_read or default_pinned_read(args.root)
    sha, why = resolve_ref(pinned_read, args.root, args.ref)
    if sha is None:
        return [why]
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, line in enumerate(lines):
            rel = f"ledgers/horizon/snapshots/{line.group(1)}/manifest.json"
            state, data = pinned_cat(pinned_read, args.root, sha, rel, os.path.join(tmp, f"{i}.json"))
            if data is None:
                problems.append(f"{rel} is {state} at {args.ref} ({sha})")
                continue
            holds, what = manifest_link(line, data)
            if not holds:
                problems.append(f"{what} (at {args.ref}, {sha})")
    return problems


def cmd_status(args: argparse.Namespace) -> int:
    try:
        with open(os.path.join(args.snapshot_dir, "manifest.json"), "rb") as fh:
            manifest_bytes = fh.read()
    except OSError as exc:
        log(f"refused: the snapshot's manifest.json cannot be read ({type(exc).__name__}: {exc})")
        return 2
    manifest = parse_manifest(manifest_bytes)
    if manifest is None:
        log("refused: the snapshot's manifest.json is not a snapshot manifest")
        return 2
    if (problem := schema_problem(manifest)) is not None:
        log(f"refused: {problem}")
        return 2
    files: dict = manifest["files"]
    problems: list[str] = []
    if (problem := procedure_field_problem(manifest.get("procedure"))) is not None:
        problems.append(problem)
    if (problem := redaction_problem(manifest)) is not None:
        problems.append(problem)

    def load(path: str) -> bytes | None:
        try:
            with open(os.path.join(args.snapshot_dir, path), "rb") as fh:
                return fh.read()
        except OSError as exc:
            problems.append(f"{path} cannot be read ({type(exc).__name__})")
            return None

    entry_results, decoded = check_entries(files, load)
    problems.extend(line for verdict, line in entry_results if verdict != "PASS")
    recomputed, why = snapshot_state(files, manifest.get("limit_units"), decoded, manifest.get("coord_build"))
    if recomputed != "complete" or manifest.get("state") != "complete":
        problems.append(f"manifest state {manifest.get('state')}, recomputed from its entries and files {recomputed}: "
                        "only a complete snapshot gets a STATUS line"
                        + ("" if recomputed == "complete" else " (" + "; ".join(why[:2]) + ")"))
    if (reasons_wrong := state_reasons_problem(why, manifest.get("state_reasons"))) is not None:
        problems.append(reasons_wrong)
    date = manifest.get("date")
    if not isinstance(date, str) or not DATE_RE.match(date):
        problems.append(f"manifest date {date!r} is not YYYY-MM-DD")
    elif os.path.basename(os.path.normpath(args.snapshot_dir)) != date:
        problems.append(f"the snapshot directory {args.snapshot_dir} is not named by the manifest's date {date}: "
                        "the STATUS line would name a directory that is not published")
    if problems:
        for problem in problems:
            log(f"refused: {problem}")
        return 2
    assert isinstance(date, str)
    if args.status_in == "new":
        if (why_not := status_new_problem(args)) is not None:
            log(f"refused: {why_not}")
            return 2
        lines = text_lines(STATUS_HEADER)
    else:
        try:
            with open(args.status_in, encoding="utf-8", newline="") as status_in:
                lines = status_lines(status_in.read())
        except (OSError, UnicodeDecodeError) as exc:
            log(f"refused: {args.status_in} cannot be read ({type(exc).__name__})")
            return 2
        try:
            lines = with_status_header(lines)
        except StatusFileError as exc:
            log(f"refused: {args.status_in}: {exc}")
            return 2
    snapshots = [m for m in (SNAPSHOT_LINE_RE.match(line) for line in lines) if m]
    newest = max(snapshots, key=lambda m: m.group(1), default=None)
    replaced = newest.group(2) if newest else "none"
    if manifest.get("prev") is not None:
        if args.new_chain or args.replaces is not None:
            log(f"refused: --new-chain and --replaces are for a snapshot that starts a chain, and this snapshot chains "
                f"onto {manifest.get('prev')}: only a snapshot taken with --first starts one")
            return 2
    else:
        if args.replaces is None:
            log("refused: this snapshot starts a chain (taken with --first, prev null): give --replaces <the manifest "
                "sha256 of the newest snapshot line in the STATUS.md read at the week's first commit, or none when it "
                "held none>, the same value on every rerun")
            return 2
        if args.replaces != replaced:
            log(f"refused: --replaces {args.replaces} is not the last STATUS snapshot {replaced}: a peer published a "
                "snapshot after the commit the run read")
            return 2
        if newest is not None and not args.new_chain:
            log(f"refused: this snapshot starts a chain, and the STATUS.md read at the week's first commit held one "
                f"(its newest {replaced}, which --replaces names): give --new-chain to replace that chain's lines and "
                "keep every other")
            return 2
    if args.new_chain:
        latest = newest.group(1) if newest else None
        if latest is not None and date <= latest:
            log(f"refused: a new chain's first snapshot must be dated later than the last of the chain it "
                f"replaces ({latest}), or its directory would be that snapshot's")
            return 2
        # The earlier chain's lines stay in the file's history; every other line is kept.
        lines = [line for line in lines if not SNAPSHOT_LINE_RE.match(line) and not line.startswith("chain: ")]
        snapshots = []
    broken = [what for holds, what in chain_links(snapshots) if not holds]
    if snapshots and not broken:
        broken = published_chain_problems(args, snapshots)
    if broken:
        for what in broken:
            log(f"refused: the chain STATUS.md holds does not verify: {what}")
        return 2
    prev_expected = snapshots[-1].group(2) if snapshots else None
    if manifest.get("prev") != prev_expected:
        log(f"refused: manifest prev {manifest.get('prev')} does not equal the last STATUS snapshot {prev_expected}")
        return 2
    if any(m.group(1) == date for m in snapshots):
        log(f"refused: STATUS already has a snapshot line for {date}")
        return 2
    if snapshots and date <= snapshots[-1].group(1):
        log(f"refused: the snapshot is dated {date}, not later than the last STATUS snapshot {snapshots[-1].group(1)}")
        return 2
    new_line = (f"snapshot: {date} manifest={sha256(manifest_bytes)} "
                f"prev={manifest.get('prev') or 'none'} rows={total_rows(files)}")
    body = [line for line in lines if not line.startswith("chain: ")]
    last_snapshot = max((i for i, line in enumerate(body) if SNAPSHOT_LINE_RE.match(line)), default=None)
    if last_snapshot is None:
        body.append(new_line)
    else:
        body.insert(last_snapshot + 1, new_line)
    n = len(snapshots) + 1
    insert_at = max(i for i, line in enumerate(body) if SNAPSHOT_LINE_RE.match(line)) + 1
    # Every link is now verified: each earlier manifest re-hashed at --ref, and this one read here.
    body.insert(insert_at, f"chain: {n} snapshots, verified {now_iso()}")
    try:
        with open(args.status_out, "w", encoding="utf-8", newline="\n") as status_out:
            status_out.write("\n".join(body).rstrip("\n") + "\n")
    except OSError as exc:
        log(f"refused: {args.status_out} cannot be written ({type(exc).__name__})")
        return 2
    print(new_line)
    return 0


# ── verify ──────────────────────────────────────────────────────────────────

# Every git this procedure runs to read published files (pinned-read.sh's, for take --prev-root, status --root and
# verify, and verify's own shallow check and log) must answer about the repository its root names, as that
# repository's commits hold it. So each runs under git_read_env():
# - without a variable the caller set that redirects a read to another repository (GIT_DIR skips discovery, so -C
#   never applies to it) or reinterprets a pathspec: the variables pinned-read.sh drops (lib/git-scope.sh
#   GIT_SCOPE_ENV_VARS);
# - with replace refs off (GIT_NO_REPLACE_OBJECTS), those under refs/replace/ (which a clone can fetch) and those
#   under any namespace GIT_REPLACE_REF_BASE names alike: a replace ref stands another object for the one a name
#   resolves to, so a read would name one commit and return what another holds. A box's core.useReplaceRefs does not
#   turn them back on (the suite checks it against the git it runs);
# - with a graft file that cannot exist (GIT_GRAFT_FILE: a path inside this procedure's own file, which no directory
#   can be, so git reads no grafts and warns of nothing), so neither the repository's info/grafts nor a graft file
#   the caller names gives a commit other parents;
# - and without GIT_SHALLOW_FILE, which stands another list of shallow commits for the repository's own, and so could
#   make a complete repository read as shallow or a shallow clone read as complete.
GIT_SCOPE_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY",
                  "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_INDEX_FILE", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS",
                  "GIT_ICASE_PATHSPECS", "GIT_LITERAL_PATHSPECS")
# - and without the GIT_CONFIG_* variables that give configuration through the environment: an inherited
#   url.<x>.insteadOf, as GIT_CONFIG_PARAMETERS (git -c) or GIT_CONFIG_COUNT with its keys and values, or a
#   GIT_CONFIG_GLOBAL or GIT_CONFIG_SYSTEM naming another file, would send every read to another repository with every
#   check passing. Only the credential.* pairs of GIT_CONFIG_COUNT are kept, renumbered from 0 (gh auth setup-git
#   delivers the GitHub credential helper that way on this fleet; a credential helper redirects nothing), of its first
#   CONFIG_COUNT_CAP indexes, as the recipe's gitr keeps them. The repository's own config, the user's ~/.gitconfig
#   (which HOME and XDG_CONFIG_HOME choose) and the system's are trusted and read as git reads them, and so are the
#   variables that choose git's programs or its transport (GIT_EXEC_PATH, GIT_SSL_NO_VERIFY, a proxy).
GIT_CONFIG_VARS = ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG")
CONFIG_COUNT_CAP = 1000


def replaces_arg(value: str) -> str:
    """--replaces: a manifest sha256 (64 lowercase hex) or none."""
    if value != "none" and not re.fullmatch(r"[0-9a-f]{64}", value):
        raise argparse.ArgumentTypeError("a manifest sha256 (64 lowercase hex digits) or none")
    return value


def kept_config_pairs(environ: dict[str, str]) -> list[tuple[str, str]]:
    """The credential.* (key, value) pairs of <environ>'s GIT_CONFIG_COUNT family, in order: what git_read_env() and
    the recipe's gitr keep of configuration given through the environment. The count is read as plain decimal digits,
    leading zeros dropped (anything else keeps no pair); one of five digits or more after that is the cap (bash's
    arithmetic, which gitr counts with, overflows on a long one). A pair whose key or value is unset is not kept, and
    "credential." is matched whatever the locale: str.lower() maps no character outside ASCII onto a letter of it, as
    gitr's bracket pattern matches none."""
    count = environ.get("GIT_CONFIG_COUNT", "")  # a trailing newline included, as gitr reads it
    if not (count.isascii() and count.isdigit()):
        return []
    digits = count.lstrip("0")
    n = CONFIG_COUNT_CAP if len(digits) > 4 else min(int(digits or "0"), CONFIG_COUNT_CAP)
    # Trailing newlines are dropped, as bash's $(printenv ...) drops them in gitr.
    pairs = [(environ[f"GIT_CONFIG_KEY_{i}"].rstrip("\n"), environ[f"GIT_CONFIG_VALUE_{i}"].rstrip("\n"))
             for i in range(n) if f"GIT_CONFIG_KEY_{i}" in environ and f"GIT_CONFIG_VALUE_{i}" in environ]
    return [(key, value) for key, value in pairs if key[:11].lower() == "credential."]


def git_read_env() -> dict[str, str]:
    """The environment every git read of published files runs under (above)."""
    env = {key: value for key, value in os.environ.items()
           if key not in GIT_SCOPE_VARS + GIT_CONFIG_VARS and key != "GIT_SHALLOW_FILE"
           and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.path.join(os.path.abspath(__file__), "grafts"))
    kept = kept_config_pairs(dict(os.environ))
    for j, (key, value) in enumerate(kept):
        env[f"GIT_CONFIG_KEY_{j}"], env[f"GIT_CONFIG_VALUE_{j}"] = key, value
    if kept:
        env["GIT_CONFIG_COUNT"] = str(len(kept))
    return env


def own_git(root: str, *args: str) -> subprocess.CompletedProcess:
    """git -C <root> <args>, under git_read_env(); stdout and stderr captured, never raising."""
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, check=False, env=git_read_env())


def bash() -> str:
    """"bash", except on Windows, where System32's (WSL) is found first: there, the one installed with the git on PATH."""
    git = shutil.which("git") if os.name == "nt" else None
    if git:
        # <root>\cmd\git.exe or <root>\mingw64\bin\git.exe
        for root in (os.path.dirname(os.path.dirname(git)), os.path.dirname(os.path.dirname(os.path.dirname(git)))):
            found = os.path.join(root, "bin", "bash.exe")
            if os.path.isfile(found):
                return found
    return "bash"


def rules_history(root: str, commit: str, sha: str) -> tuple[bool | None, str]:
    """(whether the rules' commit is in the history of `sha`, why not), or (None, why git did not say)."""
    known = own_git(root, "merge-base", "--is-ancestor", commit, sha)
    if known.returncode in (0, 1):
        return known.returncode == 0, (f"{commit[:12]} is not in the history of {sha[:12]}: {RULES_REPO} never "
                                       "published those rules there")
    return None, f"git merge-base, asked whether {sha[:12]} holds the commit, failed: {git_said(known)}"


def pinned_cat(pinned_read: str, root: str, ref: str, path: str, dest: str) -> tuple[str, bytes | None]:
    """(state, bytes): FOUND with the bytes, else MISSING_AT_REF (a measured absence) or UNKNOWN."""
    rc = subprocess.run([bash(), pinned_read, "--root", root, "cat", ref, path, "--save", dest.replace(os.sep, "/")],
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False, env=git_read_env()).returncode
    if rc == 1:
        return "MISSING_AT_REF", None
    if rc != 0:
        return "UNKNOWN", None
    with open(dest, "rb") as fh:
        return "FOUND", fh.read()


def pinned_kind(pinned_read: str, root: str, ref: str, path: str) -> tuple[str, str]:
    """(state, type) of <path> at <ref>, as pinned-read.sh's pin line names them: FOUND with blob; MISSING_AT_REF with
    none (no such path) or tree (a directory there); else UNKNOWN, with the type the line named or UNKNOWN."""
    with tempfile.TemporaryDirectory() as tmp:
        res = subprocess.run([bash(), pinned_read, "--root", root, "cat", ref, path, "--save", os.path.join(tmp, "f").replace(os.sep, "/")],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, check=False,
                             env=git_read_env())
    pins = re.findall(r"(?m)^pin: .* state=(\S+) type=(\S+) ", res.stderr)
    state, kind = pins[-1] if pins else ("UNKNOWN", "UNKNOWN")
    if res.returncode == 0 and state == "FOUND" and kind == "blob":
        return "FOUND", "blob"
    if res.returncode == 1 and state == "MISSING_AT_REF" and kind in ("none", "tree"):
        return "MISSING_AT_REF", kind
    return "UNKNOWN", kind


def resolve_ref(pinned_read: str, root: str, ref: str) -> tuple[str | None, str]:
    """The commit `ref` names in `root`, resolved once, so every later read is of one commit."""
    res = subprocess.run([bash(), pinned_read, "--root", root, "sha", ref],
                         capture_output=True, text=True, check=False, env=git_read_env())
    sha = res.stdout.strip()
    if res.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        return None, f"{ref} did not resolve in {root} (pinned-read sha exit {res.returncode})"
    return sha, ""


def stable_sample(items: list, k: int, seed: str) -> list:
    """Up to k items by a partial Fisher-Yates driven only by random.Random(seed).random().

    random() is the generator Python keeps reproducible across versions for a given seed;
    Random.sample's algorithm is not promised, so a re-run elsewhere could draw other ids.
    With k = len(items) it is a full stable order whose first k items are the k-sample."""
    rng = random.Random(seed)
    pool = list(items)
    for i in range(min(k, len(pool))):
        j = i + int(rng.random() * (len(pool) - i))
        pool[i], pool[j] = pool[j], pool[i]
    return pool[: min(k, len(pool))]


def tip_pool(rows: list) -> dict:
    """The tip rows the gate may re-read: read ok, with the finding and its id."""
    return {r["finding"]["finding_id"]: r for r in rows
            if isinstance(r, dict) and r.get("state") == "ok" and isinstance(r.get("finding"), dict)
            and isinstance(r["finding"].get("finding_id"), str)}


def unit_pool(rows: list) -> dict:
    """The work-unit rows the gate may re-read, by slug."""
    return {r["slug"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("slug"), str)}


def compare_tip(coord: Coord, fid: str, then: dict, rules: Rules | None = None) -> tuple[str, str]:
    """A sampled tip re-read by id against the snapshot's row, at the row's created_at instant and
    with the row's body digest, which status and verify have checked against the body the row stores
    (recount). The read itself compares the id: read_finding answers ok only for a row bearing the id
    it asked for, and an answer bearing another is wrong_row, UNREADABLE. Each field that differs is
    named. A tip superseded since, or no longer served, is a NOTE, and the next id in the sample
    order takes its place; one coord did not answer, or answered with no findings list, is UNREADABLE.
    `rules` are those a redacted snapshot was redacted by: coord's body is redacted by them before it is compared,
    since the row's digest is of the redacted body. They redact one string by that string alone, so the answer is the
    same as take's."""
    now = read_finding(coord, fid)
    if now["state"] == "ok" and now.get("followed"):
        return "NOTE", (f"tip {fid}: superseded since the snapshot (now {now['followed'][-1]}), so coord no longer "
                        "serves it by id; the next id in the sample order is compared in its place")
    if now["state"] != "ok":
        if now.get("cause") in ("not_visible", "chain_too_long"):
            return "NOTE", (f"tip {fid}: coord no longer serves it ({now.get('reason')}); the next id in the sample "
                            "order is compared in its place")
        return "UNREADABLE", f"tip {fid}: {now.get('reason')}"
    recorded = then.get("finding")
    if not isinstance(recorded, dict):
        recorded = {}
    body_sha = now.get("body_sha256")
    if rules is not None:
        try:
            (finding,), _ = rules.redact([{"body": now["finding"].get("body")}])
        except RulesError as exc:
            return "UNREADABLE", f"tip {fid}: coord's body could not be redacted to compare it ({exc})"
        body_sha = body_digest(finding)
    differ = [name for name, same in (
        ("created_at", same_instant(now["finding"].get("created_at"), recorded.get("created_at"))),
        ("body sha256", body_sha == then.get("body_sha256"))) if not same]
    if differ:
        return "FAIL", f"tip {fid}: {', '.join(differ)} DIFFER from the snapshot's row"
    return "PASS", f"tip {fid}: served by its id; created_at and body sha256 match"


def authored_at_change(then: object, now: object, updated_then: object, updated_now: object) -> tuple[str, str]:
    """Whether a unit's authored_at may have moved from `then` to `now`, as a verdict (PASS, FAIL or
    UNREADABLE) and what to say of it; `updated_then` and `updated_now` are the unit's updated_at
    in the snapshot row and in coord's answer.

    coord's upsert writes COALESCE(explicit, stored, the slug's date) (work_unit_registry.rs), so it fills a
    null on the unit's next write, and an explicit value replaces a stored one: authored_at is
    recorded, not immutable. The upsert also sets updated_at to now() whenever authored_at changes,
    so a move from one timestamp to another is the upsert's only under a later updated_at: that move
    is stated, and one under the same or an earlier updated_at fails. That FAIL says the upsert did
    not make the move, not that the snapshot's value is wrong: another writer of the column (an
    operator UPDATE, a migration) could have, and the gate passes only a move coord's contract
    explains. A null filled is stated whatever updated_at says (a backfill can
    fill a null without touching it). coord never clears a stored value, so a timestamp gone null
    fails, as does a value on either side that is not a timestamp. A move whose updated_at in coord's
    answer is not a timestamp is UNREADABLE: that answer cannot show the move is coord's."""
    if same_instant(then, now):
        return "PASS", ""
    if ts_key(now) is None:
        return "FAIL", f"authored_at was {str(then)[:40]} and is now {str(now)[:40]}, which coord's upsert never writes"
    if then is None:
        return "PASS", f"; authored_at was null and coord has since filled it ({now})"
    if ts_key(then) is None:
        return "FAIL", f"authored_at was {str(then)[:40]}, not a timestamp, when the snapshot read it"
    moved = f"authored_at moved from {then} to {now}"
    was, is_now = ts_key(updated_then), ts_key(updated_now)
    if was is None:
        return "FAIL", (f"{moved}, and the snapshot row's updated_at {str(updated_then)[:40]} is not a timestamp, so "
                        "the move cannot be shown to be coord's")
    if is_now is None:
        return "UNREADABLE", (f"{moved}, and coord's updated_at {str(updated_now)[:40]} is not a timestamp, so the "
                              "move cannot be shown to be coord's")
    if is_now <= was:
        return "FAIL", (f"{moved} while updated_at went from {updated_then} to {updated_now}: coord's upsert sets "
                        "updated_at to now() whenever authored_at changes, so the move is not attributable to the "
                        "upsert. Another writer of the column (an operator UPDATE, a migration) could have made it, "
                        "or the snapshot recorded the value wrong: the gate passes only a move coord's contract "
                        "explains")
    return "PASS", (f"; {moved} under a later updated_at ({updated_then} to {updated_now}), which coord's upsert "
                    "allows (an explicit value replaces a stored one), so it is recorded and not compared")


def recreated_since(unit: dict, then: dict) -> bool:
    """Whether the slug coord serves now names another unit, created after the one the snapshot read:
    deleted and re-created under its slug since, which take reads the same way (answered_row). The
    unit the snapshot read can no longer be re-read, so it is no evidence either way. Another id
    under the same or an earlier created_at, or one whose created_at does not parse, stays a FAIL."""
    created_now, created_then = ts_key(unit.get("created_at")), ts_key(then.get("created_at"))
    return (unit.get("slug") == then.get("slug") and unit.get("id") != then.get("id")
            and created_now is not None and created_then is not None and created_now > created_then)


def compare_unit(coord: Coord, slug: str, then: dict) -> tuple[str, str]:
    """A unit re-read by slug against the snapshot's row: id, slug and created_at must match, and
    its authored_at may move as authored_at_change allows. A 404 is a deletion only with coord's
    own not-found body; any other 404 is a door that did not answer. A slug re-created since
    (recreated_since) is a NOTE, as a deletion is: the unit the snapshot read is no longer served."""
    status, doc = coord.get(f"/coord/agent-work-units/{urllib.parse.quote(slug, safe='')}", door="work-unit-by-slug")
    if coord_not_found(status, doc):
        return "NOTE", (f"unit {slug}: deleted since the snapshot (404 with coord's not-found body); the next slug in "
                        "the sample order is compared in its place")
    if status != 200 or not isinstance(doc, dict):
        return "UNREADABLE", f"unit {slug}: http {status}: {str(doc)[:200]}"
    unit = doc.get("work_unit", doc)
    if not isinstance(unit, dict):
        return "UNREADABLE", f"unit {slug}: the answer holds no work unit object"
    if recreated_since(unit, then):
        return "NOTE", (f"unit {slug}: re-created since the snapshot (it read id {then.get('id')}, created "
                        f"{then.get('created_at')}; coord now serves id {unit.get('id')}, created "
                        f"{unit.get('created_at')}); the next slug in the sample order is compared in its place")
    differ = [f for f in ("id", "slug") if unit.get(f) != then.get(f)]
    differ += [f for f in ("created_at",) if not same_instant(unit.get(f), then.get(f))]
    verdict, said = authored_at_change(then.get("authored_at"), unit.get("authored_at"), then.get("updated_at"),
                                       unit.get("updated_at"))
    if differ:
        return "FAIL", f"unit {slug}: {', '.join(differ)} DIFFER" + (said if verdict == "PASS" else f"; {said}")
    if verdict != "PASS":
        return verdict, f"unit {slug}: id, slug and created_at match; {said}"
    return "PASS", f"unit {slug}: id, slug and created_at match{said or '; authored_at unchanged'}"


def compare_redacted_unit(coord: Coord, slug: str, then: dict) -> tuple[str, str]:
    """compare_unit for a redacted snapshot, whose slug may be one coord does not know: it cannot be asked for that."""
    if "[EMAIL-" in slug or WITHHELD in slug:
        return "NOTE", (f"unit {slug}: its slug was redacted, so coord cannot be asked for it; the next slug in the "
                        "sample order is compared in its place")
    return compare_unit(coord, slug, then)


def compare_sample(order: list, compare: Callable[[str], tuple[str, str]], label: str) -> list[tuple[str, str]]:
    """Compare items in `order` until SAMPLE_SIZE comparisons are made. One coord no longer serves
    is a NOTE, and the next item takes its place, at most SAMPLE_SIZE times: past that, the pool is
    not being served (a door answering not-found for everything), and the sample is UNREADABLE
    rather than a walk of the whole pool. One coord did not answer counts, as UNREADABLE."""
    results: list[tuple[str, str]] = []
    made = notes = 0
    for item in order:
        if made == SAMPLE_SIZE:
            break
        verdict, line = compare(item)
        results.append((verdict, line))
        if verdict != "NOTE":
            made += 1
            continue
        notes += 1
        if notes > SAMPLE_SIZE:
            results.append(("UNREADABLE", f"{label}: {notes} sampled items are no longer served, more than the "
                                          f"{SAMPLE_SIZE} one sample replaces; the rest of the pool is not walked"))
            return results
    if made < SAMPLE_SIZE:
        results.append(("UNREADABLE", f"{label}: {made} of the {SAMPLE_SIZE} sample re-reads could be made; coord no "
                                      "longer serves the rest of the pool"))
    return results


def report(results: list[tuple[str, str]]) -> int:
    """Print every line. Exit 1 when any check failed, else 2 when any could not be made, else 0;
    a NOTE is information and counts toward neither."""
    for verdict, line in results:
        print(f"{verdict} {line}")
    if any(verdict == "FAIL" for verdict, _ in results):
        return 1
    if any(verdict == "UNREADABLE" for verdict, _ in results):
        return 2
    return 0


def git_said(proc: subprocess.CompletedProcess) -> str:
    """What a git that failed said: its exit status and the first line of its stderr."""
    first = (proc.stderr.strip().splitlines() or [""])[0]
    return f"exit {proc.returncode}" + (f" ({first[:200]!r})" if first else "")


def cmd_verify(args: argparse.Namespace) -> int:
    with contextlib.ExitStack() as held:
        return verify_published(args, held)


def verify_published(args: argparse.Namespace, held: contextlib.ExitStack) -> int:
    """verify; `held` closes the redaction rules it loads, if any."""
    base = f"ledgers/horizon/snapshots/{args.date}"
    if args.pinned_read is None:
        args.pinned_read = default_pinned_read(args.root)
    shallow = own_git(args.root, "rev-parse", "--is-shallow-repository")
    if shallow.returncode != 0 or shallow.stdout.strip() != "false":
        if shallow.returncode != 0:
            said = git_said(shallow)
        elif shallow.stdout.strip():
            said = repr(shallow.stdout.strip()[:160])
        else:
            said = f"nothing ({git_said(shallow)})"
        return report([("UNREADABLE", f"{args.root}: git rev-parse --is-shallow-repository answered {said}, not "
                                      "false; in a shallow clone the commit that last wrote the manifest cannot be "
                                      "established, so verify reads nothing unless git answers that the repository "
                                      "is complete")])
    sha, why = resolve_ref(args.pinned_read, args.root, args.ref)
    if sha is None:
        return report([("UNREADABLE", why)])
    pinned: str = sha
    print(f"ref {args.ref} = {pinned}; every file below is read at that commit; the procedure of a {' or '.join(EVALS_SCHEMAS)} "
          f"snapshot at the {EVALS_REPO} commit its manifest names, in --evals-root, and that of a {LEGACY_SCHEMA} one "
          f"({LEGACY_PROCEDURE_PATH}) at the commit that last added or modified the snapshot's manifest")
    results: list[tuple[str, str]] = []

    def check(ok: bool, line: str) -> None:
        results.append(("PASS" if ok else "FAIL", line))

    with tempfile.TemporaryDirectory() as tmp:
        def read(rel: str, at: str = pinned, root: str = args.root) -> bytes | None:
            dest = os.path.join(tmp, f"{len(os.listdir(tmp))}-{rel.replace('/', '__')}")
            state, data = pinned_cat(args.pinned_read, root, at, rel, dest)
            if data is None:
                results.append(("FAIL" if state == "MISSING_AT_REF" else "UNREADABLE",
                                f"{rel} is {state} at {at}" + ("" if root == args.root else f" in {root}")))
            return data

        manifest_bytes = read(f"{base}/manifest.json")
        status_bytes = read("ledgers/horizon/STATUS.md")
        parsed = parse_manifest(manifest_bytes) if manifest_bytes is not None else None
        script_bytes = None
        published = ""
        if parsed is not None and parsed.get("schema") in EVALS_SCHEMAS:
            # The procedure lives in the evaluator repo: read at the commit the manifest names, which pins its bytes
            # whatever any later commit or this ref holds.
            procedure = parsed.get("procedure")
            problem = procedure_field_problem(procedure)
            if problem is not None:
                check(False, problem)
            elif not args.evals_root:
                results.append(("UNREADABLE", f"the snapshot was taken by {PROCEDURE_PATH} at {EVALS_REPO} "
                                              f"{procedure['commit']}: give --evals-root <a checkout of {EVALS_REPO} that "
                                              "holds that commit> to read it"))
            else:
                data = read(PROCEDURE_PATH, procedure["commit"], args.evals_root)
                if data is not None:
                    check(sha256(data) == procedure["sha256"],
                          f"procedure {EVALS_REPO} {PROCEDURE_PATH} at {procedure['commit'][:12]} sha256 {sha256(data)}; "
                          f"manifest procedure {procedure['sha256']}")
        else:
            # A LEGACY_SCHEMA snapshot (or a manifest this procedure cannot judge, which is UNREADABLE below): its
            # procedure is read at the commit that last added or modified the manifest, not at the ref: a later
            # snapshot may run a newer snapshot.py, and this one must stay verifiable. The box's git
            # config must not change which commit that is, so the log states each option a config key would otherwise
            # set: --no-follow, because log.follow makes a one-path log follow copies, and to git each week's manifest
            # is a copy of an earlier one, so it would answer the first week's commit; --root, because
            # log.showRoot=false hides a root commit's additions; and --no-show-signature, because log.showSignature
            # prints a signature check before the sha. A command-line option wins over every config file and over -c. A
            # git that fails is UNREADABLE, naming what it said, and anything it prints that is not one commit sha is
            # UNREADABLE, never a ref handed on.
            log = own_git(args.root, "log", "--no-follow", "--root", "--no-show-signature", "--format=%H",
                          "--diff-filter=AM", "-n", "1", pinned, "--", f"{base}/manifest.json")
            published = log.stdout.strip()
            if log.returncode != 0:
                results.append(("UNREADABLE", f"git log, asked for the commit that last added or modified "
                                              f"{base}/manifest.json in {pinned}'s history, failed: {git_said(log)}"))
            elif published and not re.fullmatch(r"[0-9a-f]{40}", published):
                results.append(("UNREADABLE", f"git log printed {published[:160]!r} for the commit that last added or "
                                              f"modified {base}/manifest.json, which is not one commit sha"))
            elif manifest_bytes is not None and not published:
                results.append(("UNREADABLE", f"no commit adding or modifying {base}/manifest.json is in {pinned}'s "
                                              "history here"))
            elif published:
                script_bytes = read(LEGACY_PROCEDURE_PATH, published)
        if manifest_bytes is None or status_bytes is None:
            return report(results)
        manifest_sha = sha256(manifest_bytes)
        if parsed is None:
            check(False, f"{base}/manifest.json at {pinned[:12]} is not a snapshot manifest")
            return report(results)
        manifest: dict = parsed
        files: dict = manifest["files"]
        try:
            status_text = status_lines(status_bytes.decode("utf-8"))
        except UnicodeDecodeError:
            check(False, "ledgers/horizon/STATUS.md is not UTF-8")
            return report(results)
        check(manifest.get("date") == args.date,
              f"manifest date {manifest.get('date')}; it is published under snapshots/{args.date}")

        # The chain: every prev link and date order in STATUS.md, then every manifest up to this one,
        # re-hashed.
        lines = [m for m in (SNAPSHOT_LINE_RE.match(text) for text in status_text) if m]
        for holds, what in chain_links(lines):
            check(holds, what)
        mine = [i for i, m in enumerate(lines) if m.group(1) == args.date]
        check(len(mine) == 1, f"STATUS.md holds {len(mine)} snapshot line(s) for {args.date}")
        if len(mine) == 1:
            line = lines[mine[0]]
            check(line.group(2) == manifest_sha,
                  f"STATUS manifest={line.group(2)}; manifest.json at {pinned[:12]} hashes to {manifest_sha}")
            check((manifest.get("prev") or "none") == line.group(3),
                  f"manifest prev {manifest.get('prev') or 'none'}; STATUS prev={line.group(3)}")
            rows = total_rows(files)
            check(int(line.group(4)) == rows, f"STATUS rows={line.group(4)}; the manifest's files hold {rows}")
            for earlier in lines[: mine[0]]:
                data = read(f"ledgers/horizon/snapshots/{earlier.group(1)}/manifest.json")
                if data is not None:
                    check(*manifest_link(earlier, data))
        chain = [text for text in status_text if text.startswith("chain: ")]
        counted = re.match(r"^chain: ([0-9]+) snapshots, verified \S+\Z", chain[0]) if len(chain) == 1 else None
        check(counted is not None and int(counted.group(1)) == len(lines),
              f"chain line {chain[0] if len(chain) == 1 else chain!r}; STATUS.md holds {len(lines)} snapshot lines")
        procedure = manifest.get("procedure")
        recorded = procedure.get("sha256") if isinstance(procedure, dict) else None
        if script_bytes is not None:
            check(sha256(script_bytes) == recorded,
                  f"snapshot.py at {published[:12]} (the commit that last wrote the manifest) sha256 "
                  f"{sha256(script_bytes)}; manifest procedure {recorded}")

        # Every entry against its file, then the state recomputed from the entries and the files. Only
        # the schema this procedure implements can be judged so.
        if (problem := schema_problem(manifest, JUDGED_SCHEMAS)) is not None:
            results.append(("UNREADABLE", problem))
            return report(results)
        schema = manifest["schema"]
        rules, unredacted = None, True  # whether tips are compared with coord's bodies as they are
        published_files = {"manifest.json": manifest_bytes}
        if schema == SCHEMA or "redaction" in manifest:
            unredacted = False
            if (problem := redaction_problem(manifest)) is not None:
                check(False, problem)
            else:
                redaction = manifest["redaction"]
                known, why = rules_history(args.root, redaction["commit"], pinned)
                if known is False:
                    check(False, f"redaction rules {why}, so they are not run")
                else:
                    if known:
                        rules, why = load_rules(args.pinned_read, args.root, redaction["commit"])
                    if rules is None:
                        results.append(("UNREADABLE", f"the rules the snapshot was redacted by cannot be applied: {why}"))
                    else:
                        held.callback(rules.close)
                        check((rules.scanner_sha, rules.allowlist_sha)
                              == (redaction["scanner"]["sha256"], redaction["allowlist"]["sha256"]),
                              f"redaction rules {RULES_REPO} at {rules.commit[:12]}: {SCANNER_PATH} sha256 {rules.scanner_sha}, "
                              f"{ALLOWLIST_PATH} {rules.allowlist_sha}; the manifest names "
                              f"{redaction['scanner']['sha256']} and {redaction['allowlist']['sha256']}")
                if "procedure" in redaction:
                    by = redaction["procedure"]
                    if not args.evals_root:
                        results.append(("UNREADABLE", f"the snapshot was rewritten by {PROCEDURE_PATH} at {EVALS_REPO} "
                                                      f"{by['commit']}: give --evals-root to read it"))
                    elif (data := read(PROCEDURE_PATH, by["commit"], args.evals_root)) is not None:
                        check(sha256(data) == by["sha256"],
                              f"redaction procedure {EVALS_REPO} {PROCEDURE_PATH} at {by['commit'][:12]} sha256 "
                              f"{sha256(data)}; the manifest names {by['sha256']}")
                    # The seed is the hash of the manifest that was replaced, so the history holds that manifest.
                    seed, path = redaction["seed_manifest_sha256"], f"{base}/manifest.json"
                    wrote = own_git(args.root, "log", "--no-follow", "--root", "--no-show-signature", "--format=%H",
                                    "--diff-filter=AM", pinned, "--", path)
                    if wrote.returncode != 0:
                        results.append(("UNREADABLE", f"git log, asked for the commits that wrote {path}, failed: "
                                                      f"{git_said(wrote)}"))
                    else:
                        held_then = (read(path, commit) for commit in wrote.stdout.split())
                        check(any(data is not None and sha256(data) == seed for data in held_then),
                              f"redaction seed_manifest_sha256 {seed}; it must be the sha256 of a manifest.json that "
                              f"{pinned[:12]}'s history published for {args.date}")
        else:
            results.append(("NOTE", f"a {schema} snapshot without a redaction field: it predates redaction, and its "
                                    "files were not scanned for addresses"))

        def load(path: str) -> bytes | None:
            data = read(f"{base}/{path}")
            if data is not None:
                published_files[path] = data
            return data

        entry_results, decoded = check_entries(files, load, schema)
        results.extend(entry_results)
        if rules is not None:
            try:
                refused = {path: n for path, data in published_files.items()
                           if (n := rules.refused(data, f"{base}/{path}"))}
                check(not refused, f"the personal data scan at {rules.commit[:12]} refuses "
                      + (", ".join(f"{n} address(es) in {path}" for path, n in sorted(refused.items())) if refused
                         else f"no address in the {len(published_files)} published files"))
            except RulesError as exc:
                results.append(("UNREADABLE", f"the published files could not be scanned for addresses: {exc}"))
        recomputed, state_why = snapshot_state(files, manifest.get("limit_units"), decoded,
                                               manifest.get("coord_build"), schema)
        check(recomputed == manifest.get("state") == "complete",
              f"manifest state {manifest.get('state')}; recomputed from its entries and files: {recomputed}"
              + ("" if recomputed == "complete" else " (" + "; ".join(state_why[:2]) + ")"))
        reasons_wrong = state_reasons_problem(state_why, manifest.get("state_reasons"))
        check(reasons_wrong is None, reasons_wrong or (f"manifest state_reasons are the {len(state_why)} reasons its "
                                                       "entries, files and coord_build give"))
        build = manifest.get("coord_build")
        stated = build_problems(build)
        recorded_reasons = manifest.get("state_reasons")
        if not stated:
            degraded = [end for end in ("before", "after") if build[end].get("health") not in (None, "ok")]
            results.append(("PASS", f"coord build: /health named {build['before']['build_sha']} before the reads and "
                                    "after them; it names the build of the replica that answered, so this samples "
                                    "the build serving the take and does not prove that no other build served a read"
                                    + "".join(f"; /health answered {str(build[end].get('health'))[:40]} {end} the "
                                              "reads, naming its build" for end in degraded)))
        elif isinstance(recorded_reasons, list) and all(p in recorded_reasons for p in stated):
            results.append(("PASS", "coord build: " + "; ".join(stated) + " (stated among the state_reasons)"))
        else:
            results.append(("FAIL", "coord build: " + "; ".join(stated) + ", which the manifest's state_reasons leave "
                                                                          "out"))

    # The sample re-reads: SAMPLE_SIZE tips and SAMPLE_SIZE units in the stable order seeded with
    # the manifest's sha256, compared on fields coord never rewrites.
    pools: dict[str, dict] = {}
    for name, pool_of in (("tips", tip_pool), ("work-units", unit_pool)):
        entry = files.get(name)
        if name in decoded:
            pools[name] = pool_of(decoded[name])
            check(len(pools[name]) >= SAMPLE_SIZE,
                  f"{len(pools[name])} {name} rows to sample; the gate re-reads {SAMPLE_SIZE}")
        elif not (isinstance(entry, dict) and entry.get("path")):
            check(False, f"{name}: no file, and the gate re-reads {SAMPLE_SIZE} of its rows")
        # else the file could not be read or did not match: its line above says which
    sampled = {name: pool for name, pool in pools.items() if len(pool) >= SAMPLE_SIZE}
    if not sampled:
        return report(results)
    problem = coord_base_problem(COORD)
    if problem is not None or manifest.get("coord") != COORD:
        results.append(("UNREADABLE", f"the snapshot was read from coord {manifest.get('coord')} and this run's coord "
                                      f"is {COORD}{'' if problem is None else ' (' + problem + ')'}: its rows can be "
                                      "re-read only from the coord they were read from"))
        return report(results)
    cred = Credential()
    try:
        cred.seconds_left()
    except CredentialError as exc:
        results.append(("UNREADABLE", f"the sample re-reads need a device credential: {exc}"))
        return report(results)
    credential = manifest.get("credential")
    taken_for = credential.get("tenant_id") if isinstance(credential, dict) else None
    if cred.tenant_id != taken_for:
        results.append(("UNREADABLE", f"the device credential names tenant {cred.tenant_id} and the snapshot was "
                                      f"taken for {taken_for}: its rows cannot be re-read here"))
        return report(results)
    coord = Coord(cred, COORD)
    tips = sampled.get("tips")
    if tips is not None and rules is None and not unredacted:
        results.append(("UNREADABLE", "tips: coord's bodies cannot be compared with redacted ones without the rules "
                                      "that redacted them"))
    elif tips is not None:
        results.extend(compare_sample(stable_sample(sorted(tips), len(tips), manifest_sha),
                                      lambda fid: compare_tip(coord, fid, tips[fid], rules), "tips"))
    units = sampled.get("work-units")
    if units is not None:
        results.extend(compare_sample(stable_sample(sorted(units), len(units), manifest_sha),
                                      lambda slug: (compare_unit if unredacted else compare_redacted_unit)(
                                          coord, slug, units[slug]), "work-units"))
    return report(results)


# ── redact and scan ─────────────────────────────────────────────────────────


def redact_target_problem(args: argparse.Namespace, sha: str, status: bytes) -> tuple[re.Match[str] | None, str]:
    """(the STATUS line of the snapshot to rewrite, ""), or (None, why it may not be): --status-in must be the
    STATUS.md at --ref, its chain must verify there, and --date must be its newest snapshot, since a later one's prev
    names the hash the rewrite replaces."""
    state, at_ref = pinned_cat(args.pinned_read, args.root, sha, STATUS_PATH, os.path.join(args.scratch, "STATUS.md"))
    if at_ref is None:
        return None, f"{STATUS_PATH} is {state} at {args.ref} ({sha})"
    if at_ref != status:
        return None, f"{args.status_in} is not {STATUS_PATH} as {args.ref} ({sha}) holds it"
    lines = [m for m in (SNAPSHOT_LINE_RE.match(line) for line in status_lines(status.decode("utf-8"))) if m]
    if not lines or lines[-1].group(1) != args.date:
        return None, (f"--date {args.date} is not the newest snapshot STATUS.md names "
                      f"({lines[-1].group(1) if lines else 'none'}): a later snapshot's prev names the hash a rewrite "
                      "would replace")
    broken = [what for holds, what in chain_links(lines) if not holds] or published_chain_problems(args, lines)
    if broken:
        return None, f"the chain STATUS.md holds does not verify: {broken[0]}"
    return lines[-1], ""


def redacted_snapshot(manifest: dict, manifest_sha: str, raw: dict[str, bytes], rules: Rules,
                      procedure: dict) -> dict[str, bytes]:
    """The published snapshot's files as redacted, its manifest among them. A file no string of which changed keeps its
    bytes. ValueError when the snapshot does not match its own manifest, or the redacted one would not."""
    schema = manifest["schema"]
    results, decoded = check_entries(manifest["files"], raw.get, schema)
    bad = [line for verdict, line in results if verdict != "PASS"] + [
        f"{e['path']} cannot be read" for e in manifest["files"].values()
        if isinstance(e, dict) and e.get("path") and e["path"] not in raw]
    if bad:
        raise ValueError(f"the published snapshot does not match its manifest: {bad[0]}")
    # Checked before the rewrite, which replaces the reasons by the ones the redacted entries give.
    if snapshot_state(manifest["files"], manifest.get("limit_units"), decoded, manifest.get("coord_build"),
                      schema) != (manifest.get("state"), manifest.get("state_reasons")):
        raise ValueError("the published snapshot does not match its manifest: its state and state_reasons are not the "
                         "ones its entries, files and coord_build give (verify names the difference, and can quote an address)")
    out: dict[str, bytes] = {}
    files, counts = dict(manifest["files"]), {}
    for name, rows in decoded.items():
        path = files[name]["path"]
        new_rows, counts[path] = redacted_rows(rules, name, rows)
        if new_rows is rows:
            out[path] = raw[path]
            continue
        plain = source_bytes(name, new_rows)
        out[path] = gzip_n(plain)
        files[name] = {**files[name], **restated(name, files[name], new_rows),
                       "sha256": sha256(plain), "sha256_gz": sha256(out[path]), "bytes": len(plain),
                       "bytes_gz": len(out[path])}
        decoded[name] = new_rows
    (new,), counts["manifest.json"] = rules.redact([{**manifest, "files": files}])
    new["redaction"] = {**rules.record(counts), "procedure": procedure, "seed_manifest_sha256": manifest_sha}
    results, decoded = check_entries(new["files"], out.get, schema)
    state, reasons = snapshot_state(new["files"], new.get("limit_units"), decoded, new.get("coord_build"), schema)
    bad = [line for verdict, line in results if verdict != "PASS"]
    if state != new.get("state"):
        bad.append(f"its state is recomputed as {state}")
    # Addresses are numbered within one string, and a state reason joins several of an entry's: the reasons are the ones
    # the redacted entries give, as take's are, not the published ones redacted.
    new["state_reasons"] = reasons
    if bad:
        raise ValueError(f"the redacted snapshot does not match its manifest: {bad[0]}")
    if (problem := redaction_problem(new)) is not None:
        raise ValueError(problem)
    out["manifest.json"] = manifest_text(new)
    base = f"ledgers/horizon/snapshots/{manifest['date']}"
    for path, data in out.items():
        if refused := rules.refused(data, f"{base}/{path}"):
            raise ValueError(f"the personal data scan refuses {refused} address(es) in the redacted {path}")
    return out


def cmd_redact(args: argparse.Namespace) -> int:
    """Rewrite the newest published snapshot with its addresses replaced: its files and manifest under --out, and its
    STATUS.md line. It reads --root at --ref and nothing from coord; publishing is the caller's."""
    if not DATE_RE.match(args.date) or os.path.basename(os.path.normpath(args.out)) != args.date:
        log(f"refused: --date {args.date!r} is not YYYY-MM-DD, or --out {args.out} is not named by it")
        return 2
    if not re.fullmatch(r"[0-9a-f]{40}", args.procedure_commit):
        log(f"refused: --procedure-commit {args.procedure_commit[:60]!r} is not a 40-hex commit")
        return 2
    args.pinned_read = args.pinned_read or default_pinned_read(args.root)
    with open(os.path.abspath(__file__), "rb") as fh:
        running = fh.read()
    if (problem := procedure_problem(args, running)) is not None:
        log(f"refused: {problem}")
        return 2
    sha, why = resolve_ref(args.pinned_read, args.root, args.ref)
    if sha is None:
        log(f"refused: {why}")
        return 2
    rules, why = load_rules(args.pinned_read, args.root, args.rules_ref or sha)
    if rules is None:
        log(f"refused: the personal data scan's rules cannot be applied ({why})")
        return 2
    known, why = rules_history(args.root, rules.commit, sha)
    if not known:
        rules.close()
        log(f"refused: verify could not accept the rewritten snapshot ({why})")
        return 2
    base = f"ledgers/horizon/snapshots/{args.date}"
    with contextlib.closing(rules), tempfile.TemporaryDirectory() as args.scratch:
        try:
            with open(args.status_in, "rb") as fh:
                status = fh.read()
            line, why = redact_target_problem(args, sha, status)
            if line is None:
                raise ValueError(why)

            def read(name: str) -> bytes:
                state, data = pinned_cat(args.pinned_read, args.root, sha, f"{base}/{name}",
                                         os.path.join(args.scratch, "file"))
                if data is None:
                    raise ValueError(f"{base}/{name} is {state} at {args.ref} ({sha})")
                return data

            manifest_bytes = read("manifest.json")
            manifest = parse_manifest(manifest_bytes)
            if manifest is None:
                raise ValueError(f"{base}/manifest.json is not a snapshot manifest")
            # A LEGACY_SCHEMA snapshot's procedure is found by the commit that last wrote its manifest, which a
            # rewrite would change.
            if (problem := schema_problem(manifest, EVALS_SCHEMAS)) is not None:
                raise ValueError(problem)
            if "redaction" in manifest:
                raise ValueError(f"the {args.date} snapshot already records a redaction: its bodies are numbered by "
                                 "the rules it names, and verify could not reproduce a second pass over them")
            raw = {name: read(name) for name in sorted({e["path"] for n, e in manifest["files"].items()
                                                        if isinstance(e, dict) and e.get("path") == source_file(n)})}
            out = redacted_snapshot(manifest, sha256(manifest_bytes), raw, rules, {
                "repo": EVALS_REPO, "commit": args.procedure_commit, "path": PROCEDURE_PATH, "sha256": sha256(running)})
            counts = parse_manifest(out["manifest.json"])["redaction"]["files"]  # type: ignore[index]
            if not any(c["changed"] for c in counts.values()):
                raise ValueError(f"the {args.date} snapshot holds no address the scan at {rules.commit} refuses")
            new_sha = sha256(out["manifest.json"])
            text = [each.replace(f"manifest={line.group(2)}", f"manifest={new_sha}") if each == line.string else each
                    for each in status_lines(status.decode("utf-8"))]
            n = sum(1 for each in text if SNAPSHOT_LINE_RE.match(each))
            text = [f"chain: {n} snapshots, verified {now_iso()}" if each.startswith("chain: ") else each
                    for each in text]
            os.makedirs(args.out, exist_ok=True)
            if os.listdir(args.out):
                raise ValueError(f"--out {args.out} is not empty")
            for name, data in out.items():
                with open(os.path.join(args.out, name), "wb") as fh:
                    fh.write(data)
            with open(args.status_out, "w", encoding="utf-8", newline="\n") as fh_out:
                fh_out.write("\n".join(text) + "\n")
        except (OSError, ValueError, RulesError) as exc:
            try:  # a refusal can quote the unredacted manifest or rows
                (said,), _ = rules.redact([str(exc)])
            except RulesError as gone:
                said = f"{type(exc).__name__}, not quoted: it could not be redacted ({gone})"
            log(f"refused: {said}")
            return 2
    print(json.dumps({"date": args.date, "replaces": line.group(2), "manifest_sha256": new_sha,
                      "rules_commit": rules.commit, "redacted": counts}, sort_keys=True))
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    """Whether the personal data scan at --ref passes each file about to be published. 0 when it passes them all, 1
    when it refuses one, 2 when the rules or a file cannot be read. It names paths and counts, never an address."""
    rules, why = load_rules(args.pinned_read or default_pinned_read(args.root), args.root, args.ref)
    if rules is None:
        print(f"UNREADABLE the personal data scan's rules cannot be applied: {why}")
        return 2
    worst = 0
    with contextlib.closing(rules):
        for item in args.file:
            path, _, source = item.partition("=")
            try:
                with open(source, "rb") as fh:
                    refused = rules.refused(fh.read(), path)
            except (OSError, RulesError) as exc:
                print(f"UNREADABLE {path}: {type(exc).__name__}")
                return 2
            if refused:
                print(f"REFUSED {path}: {refused} address(es)")
                worst = 1
    if not worst:
        print(f"PASS {len(args.file)} file(s) under the rules at {rules.commit}")
    return worst


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    take = sub.add_parser("take", help="read every source and write the snapshot")
    take.add_argument("--out", required=True, help="an empty or absent directory named by --date")
    take.add_argument("--date", required=True,
                      help="YYYY-MM-DD, the UTC date the run starts (any other is refused); names --out")
    group = take.add_mutually_exclusive_group(required=True)
    group.add_argument("--first", action="store_true", help="the first snapshot: prev is null; needs --tenant")
    group.add_argument("--prev-root", help="a fetched qontinui-dev-notes checkout: chain onto the newest "
                       "snapshot STATUS.md names on --prev-ref")
    group.add_argument("--prev-dir", help="the previous snapshot's directory (its manifest.json and tips)")
    take.add_argument("--prev-ref", default="refs/remotes/origin/main")
    take.add_argument("--rules-root", default=None,
                      help=f"the qontinui-dev-notes checkout whose {SCANNER_PATH} and {ALLOWLIST_PATH} say which "
                           "addresses to redact (default: --prev-root); take stops before any read without them")
    take.add_argument("--rules-ref", default=None, help="the ref they are read at (default: --prev-ref)")
    take.add_argument("--pinned-read", default=None,
                      help="default: qontinui-claude-config/scripts/lib/pinned-read.sh beside --prev-root")
    take.add_argument("--workers", type=int, default=8)
    take.add_argument("--mcp-workers", type=int, default=10)
    take.add_argument("--min-credential-minutes", type=int, default=60)
    take.add_argument("--tenant", default=None,
                      help="the tenant the device credential must name (refused otherwise); required with --first")
    take.add_argument("--limit-units", type=int, default=0, help="smoke runs only; the manifest then reads SMOKE")
    take.add_argument("--phase", type=int, required=True, choices=TAKE_PHASES,
                      help="the plan phase this take runs under (1 for the baseline, 4 for the weekly run), which the "
                           "manifest records as its phase")
    take.add_argument("--procedure-commit", required=True,
                      help=f"the 40-hex {EVALS_REPO} commit whose {PROCEDURE_PATH} this is; the manifest records it")
    take.add_argument("--evals-root", required=True,
                      help=f"a {EVALS_REPO} checkout at --procedure-commit with no change to a tracked file; take "
                           f"refuses unless this running file's bytes are its {PROCEDURE_PATH} at that commit")
    status = sub.add_parser("status", help="check the snapshot's files, then add its line and rewrite the chain line")
    status.add_argument("--status-in", required=True,
                        help="the STATUS.md read at --ref, or 'new' when --ref holds none (status reads --root to "
                             "check it)")
    status.add_argument("--status-out", required=True)
    status.add_argument("--snapshot-dir", required=True)
    status.add_argument("--root", default=None,
                        help="a fetched qontinui-dev-notes checkout; needed with --status-in new, and once STATUS.md names "
                             "a snapshot, whose published manifests status re-hashes to verify the chain")
    status.add_argument("--ref", default="refs/remotes/origin/main")
    status.add_argument("--new-chain", action="store_true",
                        help="the snapshot (take --first) starts a new chain: drop the earlier chain's snapshot and "
                             "chain lines, and keep every other line")
    status.add_argument("--replaces", default=None, type=replaces_arg,
                        help="required for a snapshot that starts a chain (take --first), refused for any other: the "
                             "manifest sha256 of the newest snapshot line in the STATUS.md read at the week's FIRST "
                             "commit, or none; a rerun gives the same value. status refuses a copy whose newest "
                             "snapshot is another")
    status.add_argument("--pinned-read", default=None,
                        help="default: qontinui-claude-config/scripts/lib/pinned-read.sh beside --root")
    verify = sub.add_parser("verify", help="re-read a published snapshot off a ref (the Phase 1 gate)")
    verify.add_argument("--root", required=True, help="a qontinui-dev-notes checkout, fetched")
    verify.add_argument("--date", required=True)
    verify.add_argument("--ref", default="refs/remotes/origin/main")
    verify.add_argument("--pinned-read", default=None,
                        help="default: qontinui-claude-config/scripts/lib/pinned-read.sh beside --root")
    verify.add_argument("--evals-root", default=None,
                        help=f"a {EVALS_REPO} checkout holding the commit a {SCHEMA} manifest's procedure names "
                             "(fetched; any branch): verify reads the procedure there. Without it such a snapshot's "
                             "procedure is UNREADABLE")
    redact = sub.add_parser("redact", help="rewrite the newest published snapshot with its e-mail addresses replaced")
    redact.add_argument("--root", required=True, help="a qontinui-dev-notes checkout, fetched")
    redact.add_argument("--ref", default="refs/remotes/origin/main")
    redact.add_argument("--date", required=True, help="the snapshot's date: the newest STATUS.md names")
    redact.add_argument("--out", required=True, help="an empty or absent directory named by --date")
    redact.add_argument("--status-in", required=True, help="the STATUS.md read at --ref")
    redact.add_argument("--status-out", required=True)
    redact.add_argument("--rules-ref", default=None, help="the --root ref the scan's rules are read at (default: --ref)")
    redact.add_argument("--procedure-commit", required=True, help=f"the 40-hex {EVALS_REPO} commit this file is of")
    redact.add_argument("--evals-root", required=True, help="a clean checkout at --procedure-commit, as for take")
    redact.add_argument("--pinned-read", default=None)
    redact.set_defaults(prev_root=None)
    scan = sub.add_parser("scan", help="whether qontinui-dev-notes' personal data scan passes files to be published")
    scan.add_argument("--root", required=True, help="a qontinui-dev-notes checkout, fetched")
    scan.add_argument("--ref", default="refs/remotes/origin/main")
    scan.add_argument("--pinned-read", default=None)
    scan.add_argument("--file", action="append", required=True, metavar="PATH=SOURCE",
                      help="the path a file will be published at, and where its bytes are now")
    args = parser.parse_args()
    if args.cmd == "redact":
        return cmd_redact(args)
    if args.cmd == "scan":
        return cmd_scan(args)
    if args.cmd == "take":
        return cmd_take(args)
    if args.cmd == "status":
        return cmd_status(args)
    return cmd_verify(args)


if __name__ == "__main__":
    sys.exit(main())
