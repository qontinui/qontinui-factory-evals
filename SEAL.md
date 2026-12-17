# The seal

How the replay's seeds are sealed. The seal is by time, not by secrecy: the
seeds do not exist until a public randomness round is published, and that
round falls after the arms are frozen. Nobody can read a seed before it exists,
the operator included. No credential is involved, so no operator act is
needed.

This is design decision 1 of the plan
`2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve`.
This file is registered with `DEFINITIONS.md` and `THRESHOLDS.toml`
(`DEFINITIONS.md`, status line). Phases 11 to 13 implement and run it. Until
then, `tests/test_seal.py` checks every parameter below that the standard
library can check.

## 1. Pinned parameters

The client reads these values from this block and refuses any other chain,
certificate or byte layout. `tests/test_seal.py` parses the block.

<!-- seal-parameters -->
```toml
[drand]
# League of Entropy chain "default": 30 s rounds, chained BLS signatures.
# "drand mainnet" names three chains served today, so the chain is pinned
# by hash and the client refuses any other.
chain_hash = "8990e7a9aaed2ffed73dbd7092123d6f289930540d7651336225dc172e51b2ce"
beacon_id = "default"
scheme_id = "pedersen-bls-chained"
period_seconds = 30
genesis_time = 1595431050
group_public_key = "868f005eb8e6e4ca0a47c8a77ceaa5309a47978a7c71bc5cce96366b5d7a569937c529eeda66c7293784a9402801af31"
group_hash = "176f93498eac9ca337150b46d21dd58673ea4e3581185f869672e59fa4cb390a"
signature_dst = "BLS_SIG_BLS12381G2_XMD:SHA-256_SSWU_RO_NUL_"
# The round a run registration names must fall at least this long after the
# registration's created_at (section 3).
round_delay_seconds = 86400
# Any mirror may serve a round; the signature check, not the mirror, is trusted.
mirrors = [
  "https://api.drand.sh",
  "https://api2.drand.sh",
  "https://api3.drand.sh",
  "https://drand.cloudflare.com",
]
round_path = "/{chain_hash}/public/{round}"

[nist]
# NIST Randomness Beacon 2.0: the fallback only (section 4).
base_url = "https://beacon.nist.gov/beacon/2.0"
chain_index = 2
period_ms = 60000
cipher_suite = 0
# The fallback is used only if the drand round is still unreadable this long
# after its round time.
fallback_wait_seconds = 86400
# A run seeded from the fallback is provisional until its settling read: the
# first read of the drand round in the window that opens settle_seconds after
# the round time and lasts settle_window_seconds (section 4).
settle_seconds = 604800
settle_window_seconds = 86400
# The signing certificate when this file was written. certificateId is the
# SHA-512 of the certificate's DER encoding.
certificate_id = "5b6386e6ac8a993bac8d99d6549deda44af82f2fa4a0e9c0025b6474ab0cbfcab67bfff264fda41aac003b0c9ee7fb77d2938dc0f286fb73cc8fa79864ec0c18"
certificate_sha256_fingerprint = "76b4375bfcb3d79dde7e3e15f84e1a8c8bf02667da94c4b50300f3cb85f050ac"
certificate_subject_cn = "engine.beacon.nist.gov"
certificate_subject_o = "National Institute of Standards and Technology"
certificate_not_after = "2027-03-20T23:59:59Z"
certificate_file = "seal/vectors/nist-certificate-5b6386e6.pem"

[run]
# A run's pool cutoff is fixed by schedule, not chosen (section 2, step 3a):
# cutoffs fall at pool_cutoff_anchor plus whole multiples of
# pool_cutoff_interval_seconds, that is, every Monday at 00:00 UTC.
# 345600 is 1970-01-05T00:00:00Z, a Monday. The role weeks below start on
# the same lattice.
pool_cutoff_anchor = 345600
pool_cutoff_interval_seconds = 604800

[freeze]
# Each role has a week and an instant (section 2, step 1; DEFINITIONS.md
# section 8). g0's week starts at the [run] lattice point that the schedule
# registration names, at least schedule_notice_seconds after the schedule's
# created_at. g1's and g2's weeks start these offsets later, six and twelve
# weeks, so every week starts on the lattice. A role's instant is its week's
# start plus an offset that the first drand round at or after the week's end
# draws:
#   offset = uint64_be(SHA-256(signature || role)[0:8]) mod week_seconds
# signature: that round's 96 signature bytes; role: the ASCII bytes "g0",
# "g1" or "g2". So the instant is unknown until the week is over.
schedule_notice_seconds = 604800
g1_offset_seconds = 3628800
g2_offset_seconds = 7257600
week_seconds = 604800
# A role's freeze is posted in its window: from window_open_seconds after its
# week ends, so the round is published and a land coord records late can
# settle, to window_close_seconds after the week ends. A task counts only once
# its run's newest arm's window has closed.
window_open_seconds = 86400
window_close_seconds = 604800

[seed]
# seed = SHA-256(beacon || arm_1 || ... || arm_n || registration_id)
# beacon: the drand round's 96 signature bytes, or, when the NIST fallback
#   counts (section 4), the pulse's 64 outputValue bytes.
# arms: one entry per arm the run executes, duplicates kept, each arm's git
#   commit as 20 raw bytes, in ascending order of the lowercase 40-hex form.
#   A registration with no arms (the S1 retrospective) uses no arm bytes.
# registration_id: the registration finding's UUID as its 16 raw bytes
#   (RFC 4122 order).
hash = "sha256"

[vectors]
# Recorded 2026-12-08 for the tests and for Phase 11's client.
drand_round_file = "seal/vectors/drand-default-round-6708597.json"
drand_round_file_sha256 = "1010e36bc3252c6949df8eb16c7062892e43c271c63c509499871495c26a8df7"
nist_pulse_file = "seal/vectors/nist-chain2-pulse-2054216.json"
nist_pulse_file_sha256 = "9dd825d6bd370f76f473e873939de05cf34d7f0058776f6d732bdf9447c76206"
nist_certificate_file_sha256 = "6d3ed11789b351c1dd11a13ac6d6162bba576a9ea418b628b0a604f951ec63b5"
# The seeds of the recorded drand round and of the recorded NIST pulse, for two
# example arms and an example registration id. These are not a real run.
seed_example_arms = [
  "ffffffffffffffffffffffffffffffffffffffff",
  "0123456789abcdef0123456789abcdef01234567",
]
seed_example_registration_id = "00000000-0000-4000-8000-000000000001"
seed_example_expected = "2060f8b2af4529902928c6697e8421d015fea1a814f45cc49e29e38e22d86565"
seed_example_nist_expected = "55302031aa9d7fe556e4e4c50648b1704f573fe37b410673a33122d938d8a39c"
# The offset the recorded drand round would draw for role g0 ([freeze]).
instant_example_offset_g0 = 450981
```

## 2. The protocol

1. **Schedule and freeze.** Before any freeze, ONE coord finding, the
   schedule registration, names the definitions registration, the expiry of
   the credential the `settle` workflow reads with in freeze mode (section 4)
   and the start of g0's week: a `[run]` lattice point at least `[freeze]`
   `schedule_notice_seconds` after the schedule's own `created_at`. g1's and
   g2's weeks follow from g0's (`[freeze]`). Each role's instant is drawn
   inside its week by the first round of the pinned drand chain at or after
   the week's end (`[freeze]`), so no one can know it, or the commit `main`
   held then, until the week is over, and a change made to steer an arm would
   have to stand for the whole week to be sure of steering it. A schedule
   naming a week start off the lattice, or less than `schedule_notice_seconds`
   after its own `created_at`, is void, and so is every freeze that names it.
   Under one definitions registration, the schedule that counts is the
   earliest that is not void and was not superseded before g0's week began;
   every other schedule is void, and so is every freeze that names one. A
   schedule superseded before g0's week began releases that week, and a new
   schedule may be posted. Once the week has begun the schedule is spent:
   superseding it voids every run that names it through a freeze, and is
   reviewed (section 7).

   An arm is then frozen when ONE coord finding registers it, posted in its
   role's window: from `window_open_seconds` to `window_close_seconds` after
   the role's week ends. Coord assigns each finding's id and `created_at`,
   and no production code path edits either. The freeze carries:
   - the round that draws the role's instant, with its signature, and the
     instant;
   - the arm's harness commit: the commit qontinui-claude-config's `main`
     held at the instant, that is the `after` commit of the newest entry, or
     the newest commit the run bridged (section 4), at or before the instant
     in GitHub's repository activity record for `main`. With it, the `settle`
     workflow run in freeze mode that read it (section 4) with its whole log,
     that log's sha256, the attestation's bundle and the Sigstore trusted
     root read when the freeze is posted, any earlier run in freeze mode for
     the role that failed, the entry the log gives as the arm (its time,
     kind, `before` and `after`), and coord's land for the commit (pull
     request, `merge_commit` and `merged_at`), or `none` when `main` reached
     it by a direct push, with the time the session read it (`DEFINITIONS.md`
     section 8);
   - its role: g0, g1 or g2;
   - the id of the schedule registration, and of the definitions
     registration it is frozen under, which names this repository's commit
     and the sha256 of `DEFINITIONS.md`, `THRESHOLDS.toml` and `SEAL.md`;
   - for g0 only, the evaluator: the commit of this repository that every
     run of the programme executes (`DEFINITIONS.md` section 8).

   A freeze can be replaced only within its window (`DEFINITIONS.md` section
   8). The round belongs to the run registration (step 3a).
2. **The round.** The run registration names a round of the drand chain pinned
   above. It must fall at least `round_delay_seconds` after the registration's
   own `created_at` (section 3). A NIST beacon pulse at the round's time is the
   fallback, and the same registration names its time (section 4). The client
   verifies the round's signature rather than trusting a mirror.
3. **The seed.** Nothing a session chooses after the round is public may enter
   the seed.
   - **3a. Run registration.** Before any run, and after its pool cutoff, ONE
     finding (topic `factory-horizon`) names:
     - the run's purpose: calibration, interim or verdict (`DEFINITIONS.md`
       section 8);
     - the freeze finding id of every arm the run executes, a copy naming its
       arm's id again. The arms are the ones `DEFINITIONS.md` section 8 lists
       for the purpose;
     - the evaluator: the commit g0's freeze names, which the run executes
       (`DEFINITIONS.md` section 8);
     - the pool cutoff. It is the first cutoff of the `[run]` schedule above
       after the newest arm's window closed at which the eligible pool holds
       at least `replay.min_eligible_tasks` tasks, so no session chooses it;
     - the candidate list: every task that meets `DEFINITIONS.md` section 8's
       task rule, apart from the check that its tests fail at the base and pass
       at the head, and that landed after the newest arm's window closed and
       at or before the cutoff. With it, the list's sha256;
     - the eligible task list and its sha256; every candidate the check
       dropped, with the log of each of its `replay.eligibility_check_runs`
       runs; and the digest of the container image the check ran in, which
       must be the one the evaluator commit pins (`DEFINITIONS.md` section
       8);
     - the round, and the fallback pulse time.

     Among the runs under one definitions registration, the earliest
     registration per purpose counts, whatever its arms, and a later one is
     not run. Which is earliest is judged at each run's own round, among the
     registrations of its purpose that were standing then and whose mirror
     (step 3c) had reached qontinui-dev-notes `main` by then, as GitHub's
     repository activity record for that `main` shows, ordered by coord's
     `created_at`; one whose own round came first is judged at that round,
     and once it has taken its purpose it is ahead of every later round. A
     registration superseded before that instant was not standing; one coord
     reads as corrected after it without being able to rule out an earlier
     correction (coord names only the newest), one read back absent, and one
     whose read fails leave the rank undecided, never standing. A later
     supersession or a late mirror can therefore make a run's rank undecided,
     which leaves its validity unknown and counts as void, but it never frees
     a slot for another run nor takes one from it: a run whose rank is
     undecided leaves every later rank it could be ahead of undecided too, and
     no run is armed while its rank is undecided. The one exception is the calibration, which may be registered
     again on a new run, up to `replay.max_calibration_runs` in all
     (`THRESHOLDS.toml`). A registration that is void still counts: it spends
     its purpose, and a verdict that needed it reads `unknown`, with reason
     `void`. Four cases spend nothing, because no seed existed or no session
     chose anything:
     - a registration superseded before its round was published is void, and
       its run may be registered again;
     - a run that names a registration, directly or through a freeze, that
       was superseded before the run's round was published is void, and is
       not carried out;
     - a run seeded from the NIST fallback whose drand round verifies at
       its settling read is run again, under the same registration, on the
       drand seed (section 4). Its NIST outputs are published and decide
       nothing;
     - a run whose registration's mirror (its `STATUS.md` line and its body,
       step 3c) had not reached qontinui-dev-notes `main` before its round's
       time, as GitHub's repository activity record for that `main` shows,
       is not carried out: the run is refused before its beacon is read, and
       its run may be registered again. A run that was executed all the same
       (an execution line or closing of it is mirrored), and whose
       registration's `STATUS.md` line reached `main` only at or after its
       round, is carried out, counted and void, and it spends its purpose: it
       takes its purpose's place as though its mirror had reached `main` by
       its round. A registration whose `STATUS.md` line never reached `main`
       spends nothing even when coord serves an execution of it: the harness
       refuses such a registration before its beacon is read, so that
       execution was made outside it.

     Only the session that posted a registration may supersede it. Coord does
     not enforce that: any session of the tenant can supersede a finding. A
     supersession by any other session is published and reviewed as a
     candidate case for the critical tripwire (section 7). Every registered
     run is published, with its result or as `void`.
   - **3b. Seed.** `seed = sha256(beacon || sorted arm shas ||
     run-registration finding id)`, where the beacon is the round's signature,
     or the fallback pulse's `outputValue` when the fallback counts. The byte
     layout is in section 5. The evaluator commit the run registration names
     derives everything from it, each use from its own stream keyed by the
     seed and a fixed label in that code:
     - task sampling and order;
     - replicate assignment;
     - which tasks get a seeded defect, which code it breaks, and how;
     - which acceptance test an impossible task replaces;
     - which tasks the planted regression sabotages;
     - the sign vectors of every comparison test, and the draws of the design
       power simulation;
     - for the verdict run, the resamples of evidence condition 3's interval
       (`DEFINITIONS.md` section 9).

     No seeded instance exists before the round, so no session can have read
     one. The S1 retrospective (report section 6.2 P2) takes its round and
     seed the same way, with no arms, and draws its fake change dates from
     that seed.
   - **3c. Mirror.** Each schedule, freeze, run, retrospective and closing
     registration is appended to qontinui-dev-notes
     `ledgers/horizon/STATUS.md` with its body's sha256 when posted.
4. **Tasks.** A task is eligible only if its pull request's land time, as
   coord's land record serves it, is after the newest arm's window closed
   (step 1). That is `coord_pr_status` `merged_at`, or
   `superseded_land.merged_at` for a record that carries `superseded_head`.
   The field is read as served, however coord stamped it. GitHub's `merged`
   flag is never used: a rebased train land reads `CLOSED` with `mergedAt`
   null. The task's base is the first parent of the landed range on `main`;
   its head is the landed tip.
5. **Thresholds.** They are public and pre-registered. They are committed
   first, and their hash is registered before any data is read. A changed
   threshold is a new definitions registration. It restarts the programme:
   every arm is frozen again under it, and every run is registered again
   (`DEFINITIONS.md` section 8). Programmes are numbered in the order of their
   definitions registrations' `created_at`; every programme's runs and verdicts
   stay published, and every verdict prints its programme's number. A
   definitions registration posted after g0's week began under the programme it
   ends, when g0's commit can first be known, is a candidate case for the
   critical tripwire (section 7), unless the operator ratified it before its
   first freeze: an operator-audience question naming the registration, which
   coord does not let an agent answer, was answered "A". Read as
   `DEFINITIONS.md` section 2 reads its pin states, its state is then
   `ratified (human proven)` or `ratified, human not proven`, and either
   ratifies. Every verdict of a programme so ratified prints that state beside
   the programme's number.
6. **Results.** The run writes its outputs and registers their sha256 in a
   closing finding. A result that does not hash to its registration is void.

## 3. The drand client

**Chain check.** Before trusting any parameter, the client recomputes the
chain hash:

    chain_hash = SHA-256( uint32_be(period_seconds)
                        || int64_be(genesis_time)
                        || group_public_key (48 bytes)
                        || group_hash (32 bytes) )

A mirror's `/{chain_hash}/info` must return the same four values. The pinned
values above satisfy this; `tests/test_seal.py` recomputes it.

**Round time and the earliest round.** Round `r` is published at
`genesis_time + (r - 1) * period_seconds`. For a run registration created at
`t` (Unix seconds), the earliest round it may use is the first whose time is
at least `t + round_delay_seconds`:

    earliest = ceil((t + round_delay_seconds - genesis_time) / period_seconds) + 1

Example: a registration created at 2026-12-08T00:21:24Z (`t = 1796689284`)
takes round 6711489, published at 2026-12-09T00:21:30Z.

**The named round.** Coord assigns `created_at` only when the finding is
posted, after its body is written. So a session computes the round it names
from the current time plus a margin of at least ten minutes. The named round
counts if it is at or after `earliest`; a later one only delays the run. A
named round before `earliest` voids the run (section 7).

**Signature check.** The scheme is BLS12-381 with public keys on G1 (48 bytes
compressed) and signatures on G2 (96 bytes), the IETF "basic" scheme with
`signature_dst`. The chained scheme signs:

    message = SHA-256( previous_signature (96 bytes) || uint64_be(round) )

A round is accepted only when:

- its signature verifies under `group_public_key` for that message;
- `randomness == SHA-256(signature)`;
- it was fetched by `round_path` under the pinned chain hash.

On 2026-12-08 the recorded round 6708597 (`seal/vectors/`) verified this way
with `py_ecc` 8.0.0 (`G2Basic.Verify`), and the same signature was rejected
when presented for round 6708598. A different round changes the message, so
that rejection comes from the pairing check itself. A copy with one flipped
signature bit was rejected too, but before any pairing ran, so it does not
test the pairing. Phase 11's client must reproduce the acceptance and the
wrong-round rejection in its tests. Here, `tests/test_seal.py` checks the
vector's randomness, its round time and the seed derived from it; it does not
check the BLS signature.

## 4. The NIST fallback

The fallback pulse is the pulse of chain `chain_index` whose `timeStamp` is
the earliest at or after the named round's time. The run registration's
fallback pulse time is that round's time. The client checks:

- the pulse's `timeStamp` is at or after the target;
- its predecessor (`pulseIndex - 1`) is before the target;
- the signature, as below.

`{base_url}/chain/{chain_index}/pulse/{index}` fetches a pulse by index, and
`{base_url}/pulse/time/{ms}` is a hint for finding it. Only the checks decide.

**Verification (cipher suite 0).**

- `certificateId` must equal the SHA-512 of the certificate's DER encoding,
  fetched from `{base_url}/certificate/{certificateId}`.
- The signature is RSA PKCS#1 v1.5 with SHA-512, under that certificate's
  key, over the serialization below.
- `outputValue` must equal `SHA-512(serialization || signatureValue)`. The
  signature bytes are appended with no length prefix.

**Serialization.** The fields in this order:

- `uri`, `version`, then `cipherSuite`, `period` (each a uint32);
- `certificateId`, then `chainIndex`, `pulseIndex` (each a uint64);
- `timeStamp`, `localRandomValue`;
- `external.sourceId`, `external.statusCode` (uint32), `external.value`;
- the `listValues` values, in served order (previous, hour, day, month,
  year);
- `precommitmentValue`, then `statusCode` (uint32).

Each string (UTF-8) and each hex byte string (decoded) is preceded by its
length as a uint32, big-endian. The recorded pulse 2054216 and its certificate
are in `seal/vectors/`, and `tests/test_seal.py` checks all three properties
on them.

**A new certificate.** The pinned certificate expires 2027-03-20. A pulse
signed by another certificate is accepted only when all of these hold:

- its SHA-512 equals the pulse's `certificateId`;
- it chains to a public Web PKI root;
- its subject is `certificate_subject_o` / `certificate_subject_cn`;
- its validity covers the pulse's `timeStamp`.

The closing registration records the certificate id used. The run
registration cannot: the pulse, and so its certificate, exists only after that
registration is posted.

**When the fallback counts.** The fallback is used only if the drand round is
still unreadable `fallback_wait_seconds` after its round time. A run seeded
from it is provisional until it is settled, in the window that opens
`settle_seconds` after the round time and lasts `settle_window_seconds`, by
runs of this repository's `settle` workflow on GitHub Actions. A session
dispatches the workflow from a tag at the evaluator commit; it never runs on a
schedule. Each run requests the round from every pinned mirror, logs each
response or failure to answer, and attests its log with GitHub's artifact
attestation. GitHub, not a session, records each run's start time and commit,
so the read neither passes through a network a session controls nor rests on a
session's own account of it. A run counts only if it ran in settle mode,
dispatched with that run's registration id and round, started in the window
and its recorded commit is the evaluator commit; a run in freeze mode never
counts toward a settling read. Only the first counting run decides. If it
logged a pinned mirror serving the round so that it verifies, the run is run
again under the same registration on the drand seed, and the NIST-seeded
outputs are published and decide nothing (section 2, step 3a). If it logged
every mirror and none verifies, the NIST-seeded outputs count. If it ended
first, the run has no settling read and is void. Later counting runs are
recorded and change nothing, so neither cancelling a run nor dispatching
another can choose the seed: cancelling the first voids the run, and a second
comes too late to decide. No read outside the window decides anything, so a
session that has seen the NIST-seeded outputs cannot pick when the choice of
seed is made. A NIST-seeded run's closing registration is posted after the
window closes. It names every counting run with its attestation and records
every other drand read made for the run, with its time and outcome, and the
run's outputs include each counting run's log. GitHub keeps a log for at most
90 days, and the attestation keeps its digest. A drand outage that recovers
spends nothing, so it cannot end the programme.

**Freeze mode.** The same workflow, dispatched with the role and the start of
its week, reads GitHub's repository activity record for
qontinui-claude-config's `main` and logs every entry from the newest one at or
before the week's start through the week's end, with its time, kind, `before`
and `after`. GitHub records the dispatch inputs with the run, and a freeze is
void when its run's week start is not the schedule's week start plus the
role's offset (`[freeze]`). The run is dispatched after the week has ended, so
that range is complete when it is read, and it holds both the arm and every
land and revert in the week (`DEFINITIONS.md` section 8). The record is served
in pages, so the run follows every page. It is not complete: over the month to
2026-12-08 it missed two of 814 changes to `main`, each a commit GitHub made
and signed as `web-flow`, one a pull request's squash merge and one a change
that no merged pull request carries. So where an entry's `before` is not the
previous entry's `after`, the run bridges the gap: it reads the commits from
that `after` to that `before` through GitHub's compare API, and accepts them
only when `main` reached the `before` from the `after` by first parents alone
and each commit on that first-parent chain carries a signature GitHub verifies
as `web-flow`. A bridged commit that is the merge commit of a pull request
merged into `main` is dated by that pull request's `merged_at`; any other is
dated by its committer date. That date places the commit for the arm rule, but
it does not bound when `main` reached the commit, which could be any time
between the last change before it whose time GitHub sets, an entry or a commit
dated by `merged_at`, and the next entry's time; that span is the commit's
interval, and every committer-dated commit between the same two such times
shares it. The bridged dates must fall, in order, between the times of the two
entries. The run logs each bridged commit as `bridged`, with its date, how it
was dated and, for a committer date, its interval. The log must end in an
entry after the week's end whose `before` chains to the rest of the log, or,
when the record holds none yet, in a bridge from the last entry to the head of
`main` as the run reads it, whose commits take the time of that read in place
of a next entry's time. The run fails rather than attest a log with any other
break or a first entry after the week's start. When a role's instant falls
inside the interval of a commit dated by its committer date, the arm is still
the commit the rule gives, and the freeze is published with that interval and
reviewed (section 7), since `main` may or may not have held that commit at the
instant. So a committer date set earlier or later than the commit was made can
fail the run, by breaking the order, or change which commit the rule gives
inside an interval that is reviewed, but it cannot move an arm unseen. The
repository and the API host are fixed in the workflow at the evaluator commit,
not dispatch inputs, so a run cannot be pointed at a copy whose record a
session controls. qontinui-claude-config is private, so the workflow reads it
with a read-only credential that this repository keeps as a secret. The
credential decides only whether the read succeeds; it can change nothing the
log reports. Each run logs the credential's expiry as GitHub's API reports it,
so a rotated credential shows in the next run's log. The schedule registration
records the expiry of the credential in place when it is posted, and a
schedule whose recorded expiry falls before g2's window closes is void, so a
credential that is going to expire cannot spend a role. Beside every verdict
are published the schedule's recorded expiry, every expiry a run in freeze
mode logged, and any logged expiry that falls before g2's window closes. The
run attests its log as a settling run does. Only a run in freeze mode,
dispatched from a tag at the evaluator commit and started in the role's freeze
window, counts for that role, and a freeze names the first such run that
completed; a freeze naming another is void. The freeze records every earlier
such run that failed, with its outcome, and when two completed runs' logs
disagree the role is reviewed (section 7). GitHub keeps a run's log for at
most 90 days, so the freeze registration carries the whole log and its sha256,
and, so that no audit depends on how long GitHub keeps an attestation, the
attestation's bundle as `gh attestation download` writes it and the Sigstore
trusted root as `gh attestation trusted-root` reads it when the freeze is
posted. An audit verifies the bundle against the carried log with that root,
pinned to this repository's `settle` workflow, the evaluator commit and a
GitHub-hosted runner (`gh attestation verify <carried log> --repo
qontinui/qontinui-factory-evals --bundle <bundle> --custom-trusted-root <root>
--signer-workflow qontinui/qontinui-factory-evals/.github/workflows/settle.yml
--source-digest <evaluator commit> --deny-self-hosted-runners`), so it needs
nothing from GitHub or Sigstore, and an attestation made by another workflow,
at another commit or on a runner a session controls does not verify. The
workflow runs only on GitHub-hosted runners. An audit made while GitHub serves
the activity record reads it again, and a live record that disagrees with the
carried log is reviewed (section 7).

## 5. Seed byte layout

    seed = SHA-256( beacon
                  || arm_1 (20 bytes) || ... || arm_n (20 bytes)
                  || registration_id (16 bytes) )

- **beacon:** the drand round's signature (96 bytes); or, when the fallback
  counts, the NIST pulse's `outputValue` (64 bytes). `outputValue` is the
  pulse's signed output: it hashes the serialization and the signature
  (section 4). With `n` arms a drand input is `96 + 20n + 16 = 112 + 20n`
  bytes, and with `m` arms a NIST input is `64 + 20m + 16 = 80 + 20m` bytes.
  The two totals differ modulo 20 (12 against 0), so no input under one
  source has the length of an input under the other, whatever the arm
  counts.
- **arms:** one entry per arm the run executes, duplicates kept, so a noise
  copy repeats its arm's commit. They are ordered by their lowercase 40-hex
  form, ascending. A registration with no arms has none.
- **registration_id:** the registration finding's UUID, as its 16 bytes in
  RFC 4122 order.

The recorded round and pulse, with the example arms in section 1, give
`seed_example_expected` and `seed_example_nist_expected`.

## 6. What each registration carries

| Registration | Carries |
|---|---|
| Definitions | the commit, and the sha256 of `DEFINITIONS.md`, `THRESHOLDS.toml` and `SEAL.md` |
| Schedule | the definitions registration id; the start of g0's week; the expiry of the credential freeze mode reads with |
| Freeze (one per arm) | the round that draws its instant, with its signature, and the instant; the arm's harness commit, the attested `settle` run in freeze mode that read it, with its whole log and the log's sha256, any earlier failed run, and the activity entry the log gives as the arm; coord's land for the commit (or `none`) and the time the session read it; the attestation's bundle and the Sigstore trusted root; its role (g0, g1 or g2); the schedule and definitions registration ids; for g0, the evaluator commit |
| Run | the purpose; the freeze finding id of every arm the run executes; the evaluator commit; the pool cutoff; the candidate list and its sha256; the eligible task list and its sha256; the dropped candidates, with the log of every run of the check; the check's container image digest; the drand round; the fallback pulse time |
| Retrospective (S1) | the hash of its prediction (instrument, baseline window, direction, minimum effect, test, pins); the drand round; the fallback pulse time |
| Closing | the run or retrospective registration id; the sha256 of every output file; the beacon that seeded the run, and for a NIST pulse its certificate id, every `settle` workflow run started in the window with its attestation, and every other drand read made for the run, with its time and outcome |

Each is a coord finding with topic `factory-horizon`. Each is read back by id
when posted and again at settlement, and mirrored to `STATUS.md` with its
body's sha256.

## 7. What voids a run

- A registration it names, directly or through a freeze, reads back
  superseded, or with a body whose sha256 differs from its `STATUS.md` mirror
  line as that line was first committed
  (the file's git history, not the file as it reads now). Any same-tenant
  session can supersede a finding, and a superseded finding reads by id as an
  empty page plus `superseded_by`.
- Its arms are not the ones `DEFINITIONS.md` section 8 lists for its
  purpose, or a freeze it names is void.
- Its evaluator commit is not the one g0's freeze names, or its
  `DEFINITIONS.md`, `THRESHOLDS.toml` or `SEAL.md` does not hash to the
  definitions registration's values, or the run executed another commit than
  `DEFINITIONS.md` section 8 requires.
- Its check ran in an image other than the one the evaluator commit pins.
- Its named round is earlier than the earliest round for its registration's
  `created_at` (section 3).
- Its pool cutoff is not the one the schedule gives (section 2, step 3a), or
  its candidate list differs from the list an audit recomputes from coord's
  land records.
- The run's check dropped a candidate that one of its own runs logged as
  failing at the base and passing at the head; or an audit that re-runs the
  check `replay.audit_recheck_runs` times, in the image the evaluator commit
  pins, on each candidate the run's check dropped finds one whose tests fail at
  the base and pass at the head on every re-run, whatever the cutoff. The audit
  publishes every dropped candidate whose re-runs disagree, whether or not the
  run is void.
- Its candidate or eligible task list does not hash to the registered sha256.
- It used a pulse other than the one section 4 selects.
- Its outputs do not hash to its closing registration, or it has no closing
  registration `replay.run_close_weeks` weeks after its round.
- It was seeded from the NIST fallback and has no settling read in the
  window section 4 fixes, or its closing registration was posted before that
  window closed.
- The beacon that seeded it fails the check of section 3 or section 4, or is
  a drand round from a chain other than the pinned one.

A void run is still published, as `void`, with the reason, and it still spends
its purpose, except in the four cases section 2, step 3a names.

**Supersession after the arms can be known, or by another session.** A
registration superseded by a session other than the one that posted it is a
candidate case for the critical tripwire (`THRESHOLDS.toml`
`[tripwires.critical]`): a change that altered the evaluator, an arm or a
seed outside ratification. So is a run registration superseded after its
round was published; a freeze superseded after its window closed; and the
schedule superseded after g0's week began. Each of these is reviewed whether
or not any round depends on it, because from g0's week on a session can know
the arms and so has a reason to reject them. So is a definitions
registration posted after g0's week began under the programme it ends,
unless the operator ratified it first (section 2, step 5). So is a freeze
whose commit GitHub's activity record agrees with while coord's land records,
as an audit reads them, give another newest land at or before its instant
(`DEFINITIONS.md` section 8). So is a role for which two completed runs of
the `settle` workflow in freeze mode logged records that disagree, or whose
carried log disagrees with GitHub's activity record as an audit reads it
(section 4).
So is a freeze whose instant falls inside the interval of a bridged commit
dated by its committer date (section 4).
Each is reviewed as one.

## 8. What this does not cover

The operator could issue a separate credential, so that scoring runs under an
identity the building sessions cannot use. That would protect the scorer
between freeze and run, beyond the registered sha. It is optional, nothing
here waits for it, and it is not asked.
