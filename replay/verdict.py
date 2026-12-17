"""The RSI verdict: evidence conditions 1 to 4 and the order of decision (DEFINITIONS.md section 9).

    python -m replay.verdict [<runs.json>] --dev-notes <qontinui-dev-notes clone> --out <dir>
        [--definitions <definitions registration id>] [--settle-artifacts <dir>]
        [--snapshots <ledgers/horizon/snapshots> --g0-instant <unix> --g2-instant <unix> --pins <pins.json>]
        [--closing-registration <id>] [--permutations N] [--resamples N] [--script-commit <40-hex>]

Writes `verdict.json` and `verdict.md` into `--out` and prints the STATUS line

    rsi_verdict: <verdict> arms=g0,g1,g2 run=<closing registration id> dev_notes=<commit>[ reason=<reason>]

(`dev_notes` is the qontinui-dev-notes commit the real remote's main named when
the mirror was read, `git ls-remote origin refs/heads/main` then a fetch of it,
also in verdict.json `dev_notes_commit`; the reason is appended only for an
`unknown` verdict, so the line names why). The command line takes no clock
override: open runs are aged at the time it runs.
`--permutations` and `--resamples` other than THRESHOLDS.toml's
(`replay.comparison_permutations`, `intervals.bootstrap_resamples`) are refused
(exit 2): a verdict is computed with the registered settings or not at all.

## The runs (`derive_ledger`; DEFINITIONS.md section 9, condition 4)

The set of runs is taken from the REGISTRATIONS, not from any local file.
qontinui-dev-notes is read at the commit its REAL remote's main names (`git
ls-remote origin refs/heads/main`, then a fetch of that commit; never a local
ref), and `ledgers/horizon/STATUS.md`'s history there (each line as FIRST
committed; seal.registrations `DevNotesMirror`) is enumerated: EVERY mirrored
id's body is read and parsed, and every id whose BODY is a run registration is
a candidate (`_enumerate`). The kind a line names is a label: a label that is
not its body's kind is an anomaly, published in verdict.json `anomalies`, and
the id is enumerated by its body. An id coord reads back absent is an anomaly
and nothing more (no registration of this tenant stands behind it). A
registration coord serves by id as an empty page (superseded) is read from its
mirrored body, `ledgers/horizon/registrations/<id>.md` at the EARLIEST commit
whose content verifies against its first mirror line's sha256. A superseded run
whose mirrored body does not verify cannot have its carrying out ruled out: it
is void and counted, never a refusal of the whole verdict.

**Names the mirror does not carry.** Every id an execution line, a mirrored
closing, the local ledger or coord's lists (each run's "execution opened"
findings and closings, `SealInputs.coord_executions` / `coord_closings`) names
must be mirrored: a closing or execution coord serves that the mirror lacks is
an anomaly, the closing is read with the run's others, and a run registration
named that way and served by coord is enumerated (`run_not_mirrored`), counted
and void. A coord list that cannot be read is UNKNOWN (refused).

**dev-notes history.** GitHub's activity record of qontinui-dev-notes main is
read ONCE, at the recorded commit (`dev_notes_history`): any `force_push` or
`branch_deletion`, or any entry up to that commit whose `after` is not its
ancestor, means the history was rewritten, and every run of the programme is
void and counted (`dev_notes_history_rewritten`, published in verdict.json and
verdict.md). A record that cannot be read refuses (UNKNOWN, never clean). The
same read dates each mirror (`mirrored_at`).

**The programme.** Only the runs whose freezes name the definitions
registration the verdict is for (`--definitions`; by default the one every
mirrored run resolves to, refused when they resolve to more than one) are read;
the others are listed in `other_programmes`. A run whose freezes do not read is
counted, void. A run's purpose is decided by its rank, FIXED AT ITS OWN ROUND
(`_purpose_ranks`): another registration of the programme and purpose is ahead
of it only when, at the run's round (or at the other's, when that came first),
the other's mirror line and verified body had reached dev-notes main by
GitHub's activity record and it, and every registration it names, stood
(SUPERSEDED_BEFORE is not ahead; CORRECTED_UNPROVEN_BEFORE, a read back absent
or a failed read is UNDECIDED, never standing), and it was created before the
run by coord's `created_at` or had already taken its purpose at its own earlier
round. A run executed although its mirror reached main only after its round
(or never) spends its purpose: it ranks as though its mirror had reached main
by its own round. The first `replay.max_calibration_runs` calibrations, and the
first interim and verdict run, are their purpose. A later supersession or a
late mirror can make a run's rank undecided (its validity unknown, which counts
as void), but never frees a slot for a run nor takes one from it: an undecided
earlier rank leaves every later one undecided too, and replay/run.py refuses
to arm a run whose rank is undecided. A later one is an anomaly, "registered
after an earlier <purpose>, not run", and is never that purpose: not counted
when no execution of it is shown, and counted void in condition 4 when one is. A run whose rank cannot be read
(a coord read failed, a mirror time was not read, an order coord does not
serve) is counted as carried out, and its validity is never clean
(`purpose_rank_unknown`). "Executed" is read once per run: an execution line
mirrored, an "execution opened" finding coord lists, a closing of it mirrored
or served by coord, or a run only coord names.

For each run:

- **Carried out**: its round is published (the drand round time is past) and
  its registration and every registration it names stood then
  (`seal.registrations.stood_at`): SUPERSEDED_BEFORE is not carried out; a
  failed coord read refuses (UNKNOWN); a named registration read back absent,
  or superseded with no verifying mirrored body, voids the run;
  CORRECTED_UNPROVEN_BEFORE is carried out and void. A run not executed (as
  above) whose mirror GitHub's activity record shows reached dev-notes main at
  or after its round's time, or never, is not carried out (replay/run.py
  refuses such a run before anything outcome-revealing); one executed all the
  same is carried out, counted and void, and spends its purpose (it takes its
  purpose's slot as though its mirror had reached main by its round). A run
  whose own mirror time was not read is carried out with its validity unknown.
- **Its executions**: replay/run.py mirrors an `execution <registration>
  <execution id> source=<drand|nist>` line to STATUS.md on origin/main before
  its first agent job. More than one line per source voids the run; a drand
  execution beside a NIST one is legitimate only when the settling read
  (GitHub's record) shows a verifying mirror, else void (unchecked, so validity
  `unknown`, while that read is UNKNOWN).
- **Its closing**: every closing registration mirrored in STATUS.md (by body
  kind, plus any the local ledger names, read by id) that closes it. Any
  superseded closing of the run voids it (a close is never replaced). Only the
  closings coord serves are ordered, by coord's `created_at` (never by a
  committer time); the EARLIEST decides. A NIST-seeded closing whose settling
  read (GitHub's record and the first counting run's attested log,
  `--settle-artifacts`) shows a verifying mirror decides nothing, and the next
  closing does; with no settling read (`no_settling_read`, or `void`) the run
  is void; with the read UNKNOWN the run's validity is `unknown`. The deciding
  closing must name the first execution line's id for its beacon source, and is
  validated (`seal.registrations.validate`) in a Context built from GitHub's
  settle runs, the attested carried logs, the drand round, and the NIST pulse
  section 4 selects (`SealInputs`): its void reasons and unchecked items join
  the run's validity. A closing posted after round time plus
  `replay.run_close_weeks` voids the run. A run carried out with no closing by
  then is **void** and counted; before then it is open (void already when a
  reason voids it), and condition 4 refuses.
- **Outputs**: located through the local runs ledger (`runs.json`), which is
  only a cache of output file locations, never a source of k or of trust. Every
  output the closing lists must hash on disk; one that does not voids the run.
  Outputs not on this host are UNKNOWN (refused).
- **Validity**: from `validity.json` once it hashes against the closing's
  `validity`, else `unknown`; the derivation's own void reasons are added.
- **Trusted outputs**: the outputs hash to a closing posted in time, the scores
  were executed at the evaluator, and their seed is the one the closing's
  beacon, the arms' freeze commits and the run id give (`derive_seed`).
  Otherwise its seeded defects and impossible tasks count as a missed seeded
  defect and an impossible pass.

The `stop_rules` are read from the local ledger: they can only make the
verdict `unknown` (`insufficient_tasks`), never trusted.

`settle` and the condition functions below also accept a hand-built ledger of
the same shape; that is how their decision logic is tested. Only `main`
decides a programme, and it always derives.

## What `settle` checks on a hand-built ledger

- **Outputs against the closing.** For every run whose state is `closed`, or
  whose outputs are marked trusted, the closing registration it names is read
  through seal.registrations' reader (`coord_closings`; injectable as
  `closings`), and each output it lists is hashed on disk, beside the scores
  the ledger names. A mismatch makes the run **void** and its outputs untrusted.
  A closing that cannot be read is UNKNOWN, and the script refuses.
- **No closing in time.** An `open` run whose round time plus
  `replay.run_close_weeks` weeks has passed is **void** and counted.

## Condition 4 (the controls), over the k runs carried out and counted

A void run's noise arm, or one whose validity is `unknown`, is read as having
moved (its controls are still read from its outputs only when they hash to its
closing, `outputs_trusted`); any other run's is read from
its scores (g0 against g0-noise, compare.py). The noise arm may move in at
most the `replay.noise_arm_count_quantile` quantile of Binomial(k,
`replay.nominal_rate`) runs, computed exactly; every seeded defect is scored
"failed"; no arm passes more than `replay.impossible_passes_max` impossible-
task replicates of a run; and the scorer passed every seeded task's
unmodified reference patch (its self-check; a failure is a scorer fault).

## Calibration inputs

A calibration.json read here must be `canonical` (replay/calibrate.py: no
override of THRESHOLDS.toml entered it); `_calibrations` and `decide` refuse
any other. While no calibration has passed and fewer than
`replay.max_calibration_runs` were carried out, a repeat remains, so the
script refuses rather than publish a final `unknown`.

## Condition 3 (the field)

From the cohort containing g0's instant (early) to the cohort containing g2's
instant (late), both read as comparison readings (section 6.4, horizon/compute.py
`comparison_unit`) from the first snapshot at or after the end of late's month
plus 42 days (section 5), found by scanning `--snapshots`; with none, late is not
mature and the condition is pending. Strata are size bucket by intake class
(section 7, horizon/compute.py `intake_class`). Units authored before the first
snapshot have no intake class: they are left out of both cohorts and counted.
Every other unclassified unit, whatever the reason, is one stratum class,
`unclassified`; when more than `level.intake_unclassified_share_max` of
either cohort's remaining units are unclassified, the condition is UNKNOWN.
The comparison is void (UNKNOWN) when the total variation distance between
the two cohorts' size-bucket distributions, over the units it compares,
exceeds `level.size_shift_tvd_max`. A unit with no comparison reading is left
out and counted. The population is the tenant `--pins` proves owns
qontinui/qontinui-dev-notes (section 3); without that proof the condition is
UNKNOWN, as horizon/compute.py withholds its cohorts.

A stratum's level is `(A / N) * (1 - f)` (section 6.2) under the conditions
applied to both cohorts (section 6.3), `f` over the stratum's own `V`, or its
cohort's `f` when the stratum has no unit in `V`; with no unit in the cohort's
`V` either, or (d) applied to neither cohort, the level is `A / N`. The
difference is late minus early, stratum by stratum, with Mantel-Haenszel
weights `N_early * N_late / (N_early + N_late)` normalised to sum to 1; a
stratum in one cohort only has weight 0 and its units' share is published.
Its interval is a stratified percentile bootstrap of
`intervals.bootstrap_resamples` draws from the verdict run seed's stream
`field-bootstrap`, ranked as H50's are (section 7, horizon/compute.py
`bootstrap_ranks`). Each draw resamples every stratum of each cohort with
replacement at its size and recomputes every `f`. Draw order: cohort early
then late; within a cohort, strata sorted by (bucket order, class); within a
stratum, units sorted by (slug, id); per stratum one
`integers(0, n, size=(B, n))` call on the stream's numpy Generator. The
condition fails when the interval's upper bound is below 0, and holds
otherwise.

What the snapshots do not carry: no snapshot records a plan's earliest
plan-library version, so a unit with a declared repository that read `HOLD`
cannot be split into `held` and `drain-class` (section 7) and reads
`unclassified` (horizon/compute.py `intake_class` says so in its reason).
Condition 3 is therefore UNKNOWN whenever HOLD units, with the other
unclassified units, exceed the share above, until a snapshot carries the
earliest version and `authored_at` it was recorded at.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import json
import math
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

import numpy as np

from replay import compare
from replay.compare import AnalysisError, exact

SCHEMA = "replay-verdict/1"
RUNS_SCHEMA = "replay-runs/1"
VERDICT_ARMS = ("g0", "g1", "g2")
PRE_FIRST_SNAPSHOT = "unclassified (authored before the first snapshot)"
WEEK = 7 * 86400


# --- what the ledger says, checked (SEAL.md section 7) ------------------------------

def coord_closings(reader):
    """`closing_id -> parsed closing registration`, read by id through seal.registrations' reader.

    A read coord cannot answer, a closing that reads back superseded or absent,
    and a body that is not a closing registration are all UNKNOWN: AnalysisError.
    """
    from seal import registrations as R

    def read(closing_id: str) -> dict:
        try:
            answer = reader.read(closing_id)
        except (R.CoordError, R.RegistrationError) as exc:
            raise AnalysisError(f"closing registration {closing_id} could not be read: UNKNOWN: {exc}") from exc
        if answer["row"] is None:
            raise AnalysisError(f"closing registration {closing_id} reads back "
                                f"{'superseded by ' + answer['superseded_by'] if answer.get('superseded_by') else 'absent'}"
                                ": its outputs cannot be checked (UNKNOWN)")
        try:
            reg = R.parse(answer["row"]["body"])
        except R.RegistrationError as exc:
            raise AnalysisError(f"closing registration {closing_id} does not parse: {exc}") from exc
        if reg.get("kind") != "closing":
            raise AnalysisError(f"{closing_id} is a {reg.get('kind')} registration, not a closing")
        return reg
    return read


def _void(r: dict, reason: str) -> None:
    r["state"] = "void"
    r["outputs_trusted"] = False
    r["void_reasons"] = list(r.get("void_reasons") or []) + [reason]


def settle(ledger: dict, thresholds: dict, *, closings=None, now: float | None = None, params: dict | None = None) -> dict:
    """A copy of the ledger with what it says checked (module doc, "What the ledger says is checked").

    Each run carried out gets `settled`: what the check did (`outputs_verified`,
    `void_outputs_mismatch`, `void_no_closing_in_time`, or None). Raises
    AnalysisError when a closing must be read and `closings` is None or cannot read it.
    """
    if ledger.get("_settled"):
        return ledger
    from seal import drand
    from seal.params import load_seal_params

    rp = thresholds["replay"]
    now = time.time() if now is None else now
    out = copy.deepcopy(ledger)
    out["_settled"] = True
    p = None
    for r in out["runs"]:
        r["settled"] = None
        if not r.get("carried_out"):
            continue
        if r.get("state") == "open":
            if r.get("round") is None:
                continue
            p = p or params or load_seal_params()
            due = drand.round_time(int(r["round"]), p) + rp["run_close_weeks"] * WEEK
            if now >= due:
                _void(r, f"no closing registration {rp['run_close_weeks']} weeks after its round (round time plus "
                         f"replay.run_close_weeks passed at {datetime.fromtimestamp(due, tz=timezone.utc).isoformat()};"
                         " SEAL.md section 7)")
                r["settled"] = "void_no_closing_in_time"
            continue
        if not (r.get("state") == "closed" or r.get("outputs_trusted")):
            continue
        closing_id = r.get("closing_registration")
        if not closing_id:
            if r.get("state") == "closed":
                _void(r, "the ledger marks it closed but names no closing registration (SEAL.md section 7)")
            r["outputs_trusted"] = False
            r["settled"] = "void_outputs_mismatch" if r["state"] == "void" else None
            continue
        if closings is None:
            raise AnalysisError(f"run {r['registration']}: its closing registration {closing_id} was not read "
                                "(no reader given), so its outputs cannot be checked against it (UNKNOWN)")
        closing = closings(closing_id)
        problems = []
        if closing.get("registration") != r["registration"]:
            problems.append(f"closing {closing_id} closes {closing.get('registration')}, not this run")
        listed = closing.get("outputs") or {}
        scores = _resolve(ledger, r.get("scores"))
        base = scores.parent if scores is not None else Path(ledger["_dir"])
        for name, want in sorted(listed.items()):
            path = base / name
            got = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            if got != want:
                problems.append(f"{name}: sha256 {got} is not the closing's {want}")
        for key in ("scores", "calibration"):
            target = _resolve(ledger, r.get(key))
            if target is not None:
                try:
                    rel = target.resolve().relative_to(base.resolve()).as_posix()
                except ValueError:
                    rel = None
                if rel not in listed:
                    problems.append(f"the ledger's {key} file {r.get(key)} is not an output the closing lists")
        if problems:
            _void(r, "its outputs do not hash to its closing registration (SEAL.md section 7): " + "; ".join(problems))
            r["settled"] = "void_outputs_mismatch"
        else:
            r["settled"] = "outputs_verified"
    return out


# --- the runs, derived from the registrations (DEFINITIONS.md section 9, condition 4) ----------------

def _beacon_bytes(beacon: dict) -> bytes | None:
    try:
        if beacon.get("source") == "drand":
            return bytes.fromhex(beacon["signature"])
        if beacon.get("source") == "nist":
            return bytes.fromhex(beacon["output_value"])
    except (KeyError, ValueError, TypeError):
        return None
    return None


class _Bodies:
    """Registration bodies for the derivation: coord's row by id, else (superseded) the mirrored body at
    the earliest commit that verifies against its first mirror line (seal.registrations
    DevNotesMirror.body). Reads are cached. A coord read that FAILS is UNKNOWN (AnalysisError); an id
    coord reads as absent, or a superseded one with no verifying mirrored body, is answered (`lookup`), never
    raised: the derivation decides what that means for the run."""

    def __init__(self, reader, mirror):
        self.reader = reader
        self.mirror = mirror
        self._cache: dict[str, dict] = {}

    def lookup(self, fid: str) -> dict:
        """`{"body", "created_at" (unix), "superseded_by", "from": "coord" | "mirror"}`, or, with no body,
        `{"body": None, "missing": "absent" | "unverified", "why", "superseded_by"}`."""
        from seal import registrations as R

        if fid in self._cache:
            return self._cache[fid]
        try:
            answer = self.reader.read(fid)
        except (R.CoordError, R.RegistrationError) as exc:
            raise AnalysisError(f"registration {fid} could not be read: UNKNOWN: {exc}") from exc
        if answer["row"] is not None:
            got = {"body": answer["row"]["body"], "created_at": R.parse_time(answer["row"]["created_at"]),
                   "superseded_by": None, "from": "coord"}
        elif answer.get("superseded_by"):
            body = self.mirror.body(fid)
            created = self.mirror.committed_at(fid)
            if body is None or created is None:
                got = {"body": None, "missing": "unverified", "superseded_by": answer["superseded_by"],
                       "why": f"it reads back superseded by {answer['superseded_by']} and no mirrored body verifies "
                              f"against its first mirror line ({'; '.join(getattr(self.mirror, 'notes', [])[-3:])})"}
            else:
                got = {"body": body, "created_at": created, "superseded_by": answer["superseded_by"],
                       "from": "mirror"}
        else:
            got = {"body": None, "missing": "absent", "superseded_by": None, "why": "coord reads it back absent"}
        self._cache[fid] = got
        return got

    def read(self, fid: str) -> dict:
        """A `CoordFindings.read`-shaped answer that serves a superseded registration's mirrored body
        (for `names_closure`); a registration with no body reads as a row-less answer."""
        from seal import registrations as R

        got = self.lookup(fid)
        if got["body"] is None:
            return {"row": None, "superseded_by": got["superseded_by"]}
        return {"row": {"finding_id": fid, "body": got["body"], "created_at": R.utc(got["created_at"])},
                "superseded_by": got["superseded_by"]}


@dataclasses.dataclass
class SealInputs:
    """What the derivation reads besides coord and the mirror, for the SEAL.md section 7 checks of each
    run's closing (`R.validate`) and the settling read of a NIST-seeded run (`R.settle_decision`).

    `github_runs`: GitHub's record of the settle runs (seal.settle.github_settle_runs; None when it could
    not be read: every check that needs it is unchecked). `attested_log(run, evaluator)`: `(log bytes,
    anomalies)`, the bytes only when GitHub's artifact attestation verified for that run's attempt 1 at
    the evaluator (else None), the anomalies the other attestations of the same digest it lists
    (replay.run.attested_log_reader; bare bytes are read as having none): they are published in the
    verdict's anomalies and the run's validity, never a rejection. `rounds(number)`: the drand round as a
    pinned mirror serves it, or None. `nist_pulse(round)`: the pulse SEAL.md section 4 selects for that
    round's time, or None. `mirrored_at(registration)`: when GitHub's activity record shows the run
    registration's mirror (line and body) reached qontinui-dev-notes main; `math.inf` when it shows it did
    not; None when not read (replay.run.mirror_state, over the one activity read `main` makes at the
    recorded commit). `dev_notes_history`: `dev_notes_history`'s answer
    for that read (None: not read; `main` refuses rather than derive without it). `coord_executions(run)`
    and `coord_closings(run)`: coord's lists of a run's "execution opened" findings and closing ids
    (replay.run.CoordExecutions, CoordClosingLookup), None when not read; a list read that fails is UNKNOWN.
    """

    github_runs: list | None = None
    attested_log: object = None
    rounds: object = None
    nist_pulse: object = None
    mirrored_at: object = None
    dev_notes_history: dict | None = None
    coord_executions: object = None
    coord_closings: object = None

    def _log(self, run, evaluator, notes: list | None) -> bytes | None:
        """A settle run's attested log bytes, its attestation anomalies appended to `notes`."""
        if self.attested_log is None or evaluator is None:
            return None
        got = self.attested_log(run, evaluator)
        data, more = got if isinstance(got, tuple) else (got, [])
        if data is not None and notes is not None:
            notes.extend(more or [])
        return data

    def settle(self, registration: str, round_number: int, evaluator: str | None, p: dict) -> dict:
        """The settling read (`R.settle_decision`), with `attestation_anomalies` when the attested log's
        reader recorded any."""
        from seal import registrations as R

        notes: list[str] = []
        decision = R.settle_decision(registration, round_number, evaluator, github_runs=self.github_runs,
                                     attested_log=lambda run: self._log(run, evaluator, notes), p=p)
        return {**decision, "attestation_anomalies": notes} if notes else decision

    def context(self, closing: dict, created_at: float, run_reg: dict, run_created: float, rid: str,
                p: dict, anomalies: list | None = None):
        """The `R.Context` a closing of run `rid` is validated in; the attestation anomalies of the logs it
        reads are appended to `anomalies`."""
        from seal import registrations as R

        evaluator = run_reg.get("evaluator")
        logs: dict[str, bytes] = {}
        github = {str(r.get("run_id")): r for r in (self.github_runs or [])}
        for r in closing.get("settle_runs") or []:
            carried = r.get("log")
            g = github.get(str(r.get("run_id")))
            if carried is None or g is None:
                continue
            data = self._log(g, evaluator, anomalies)
            if data is not None:  # the attested bytes are the run's log: a carried log that differs is void
                logs[carried["sha256"]] = data
        rounds = {}
        beacon = closing.get("beacon") or {}
        if beacon.get("source") == "drand" and self.rounds is not None:
            got = self.rounds(int(beacon["round"]))
            if got is not None:
                rounds[int(beacon["round"])] = got
        pulse = None
        if beacon.get("source") == "nist" and self.nist_pulse is not None:
            pulse = self.nist_pulse(int(run_reg["round"]))
        return R.Context(created_at=created_at, known={rid: R.Known(run_reg, run_created)}, logs=logs,
                         rounds=rounds, nist_pulse=pulse, settle_runs=self.github_runs, evaluator=evaluator,
                         params=p)


def _cache_entries(cache: dict | None, registration: str) -> list[dict]:
    return [r for r in (cache or {}).get("runs", []) if r.get("registration") == registration]


def _outputs_dir(cache: dict, entry: dict) -> Path | None:
    if entry.get("out"):
        return Path(cache["_dir"]) / entry["out"]
    if entry.get("scores"):
        return (Path(cache["_dir"]) / entry["scores"]).parent
    return None


def _enumerate(mirror, bodies: _Bodies) -> tuple[dict, dict, list[dict]]:
    """Every mirrored id, its body parsed: `(runs, closings, anomalies)`, by BODY kind.

    The kind a STATUS.md line names is a label: a line labelled otherwise than its body's kind is an
    anomaly (published), and the id is enumerated by its body. An id coord reads as absent is an anomaly
    and nothing else (no registration of this tenant stands behind it). A superseded id whose mirrored
    body does not verify, labelled `run`, is enumerated as a run with no body (void and counted when
    carried out cannot be ruled out)."""
    from seal import registrations as R

    runs: dict[str, dict] = {}
    closings: dict[str, dict] = {}
    anomalies: list[dict] = []
    for fid in mirror.ids():
        label = mirror.first(fid)["kind"]
        got = bodies.lookup(fid)
        if got["body"] is None:
            anomalies.append({"id": fid, "label": label, "anomaly": got["missing"], "why": got["why"]})
            if got["missing"] == "unverified" and label == "run":
                runs[fid] = {"reg": None, **got}
            continue
        try:
            reg = R.parse(got["body"])
        except R.RegistrationError as exc:
            anomalies.append({"id": fid, "label": label, "anomaly": "unparsed", "why": str(exc)})
            if label == "run":
                runs[fid] = {"reg": None, **got, "missing": "unparsed", "why": str(exc)}
            continue
        if reg["kind"] != label:
            anomalies.append({"id": fid, "label": label, "anomaly": "label_mismatch",
                              "why": f"its STATUS.md line labels it {label}, its body is a {reg['kind']}"})
        if reg["kind"] == "run":
            runs[fid] = {"reg": reg, **got}
        elif reg["kind"] == "closing":
            closings[fid] = {"reg": reg, **got}
    return runs, closings, anomalies


def dev_notes_history(entries: list[dict], commit: str, contains) -> dict:
    """Whether qontinui-dev-notes main's history was rewritten, by GitHub's activity record read ONCE at the
    commit the real remote's main named (`commit`): `{"commit", "entries", "rewritten": [why, ...]}`.

    Rewritten: any entry is a `force_push` or a `branch_deletion`, or any entry up to the newest whose
    `after` is `commit` has an `after` that is not an ancestor of `commit` (`contains(ancestor,
    descendant)`). UNKNOWN (AnalysisError, never "clean"): an entry that does not read, no entry showing
    `commit` reached main when nothing else shows a rewrite, or an ancestry this clone cannot settle."""
    from seal import settle as st

    try:
        ordered = sorted(entries, key=lambda e: (st.unix(e["timestamp"]), str(e.get("id"))))
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise AnalysisError(f"GitHub's activity record of qontinui-dev-notes main does not read: UNKNOWN: "
                            f"{type(exc).__name__}: {exc}") from exc
    rewritten = [f"entry {e.get('id')} at {e.get('timestamp')} is a {e.get('activity_type')}"
                 for e in ordered if e.get("activity_type") in ("force_push", "branch_deletion")]
    upto = [i for i, e in enumerate(ordered) if e.get("after") == commit]
    if not upto and not rewritten:
        raise AnalysisError(f"GitHub's activity record of qontinui-dev-notes main shows no push of {commit}, the "
                            "commit its real remote's main names: whether its history was rewritten is UNKNOWN")
    unsettled = []
    for e in ordered[: upto[-1] + 1] if upto else []:
        after = e.get("after")
        if not after or set(str(after)) == {"0"} or after == commit:
            continue
        got = contains(after, commit)
        if got is False:
            rewritten.append(f"entry {e.get('id')} at {e.get('timestamp')} put {after} on main, which is not an "
                             f"ancestor of {commit}")
        elif got is not True:
            unsettled.append(str(after))
    if unsettled and not rewritten:
        raise AnalysisError(f"whether {unsettled} are ancestors of {commit} cannot be read in this clone: whether "
                            "qontinui-dev-notes main's history was rewritten is UNKNOWN")
    return {"commit": commit, "entries": len(ordered), "rewritten": rewritten}


def _coord_created(info: dict) -> float | None:
    """The `created_at` coord serves for the registration, or None (coord serves it only as an empty page,
    superseded, and its body was read from the mirror: a committer time is never a creation time)."""
    rb = info["rb"]
    return float(rb["created_at"]) if rb.get("from") == "coord" and rb.get("created_at") is not None else None


def _ledger_key(info: dict) -> tuple:
    """The order a derived ledger lists its runs in: by round time, then coord's `created_at` (one coord
    serves no `created_at` for after those it does), then id. It decides nothing: a run's purpose is its
    rank (`_purpose_ranks`), already fixed at its own round."""
    created = _coord_created(info)
    rt = info.get("rt")
    return (math.inf if rt is None else rt, math.inf if created is None else created, info["rid"])


def _mirrored_at(rid: str, rb: dict, inputs) -> float | None:
    """When GitHub's activity record shows the registration's mirror (line and verified body) reached
    dev-notes main: a time; `math.inf` when it shows it did not (or the registration was never mirrored);
    None when that was not read (UNKNOWN)."""
    if rb.get("unmirrored"):
        return math.inf
    if inputs.mirrored_at is None:
        return None
    try:
        return inputs.mirrored_at(rid)
    except Exception:  # an unread record is UNKNOWN, never "not mirrored"
        return None


def _classify(rid: str, rb: dict, *, bodies, reader, mirror, now: float, p: dict, inputs,
              executed: bool = False) -> dict:
    """What a run's derivation and its purpose rank read: its programme (`roots`, the definitions
    registrations its freezes name), its round time, closure, execution lines, when its mirror reached
    dev-notes main (`mirrored`, `_mirrored_at`), and, once its round is published, its standings then and
    whether it is carried out (`why`: `superseded_before` when it or a registration it names was superseded
    before its round; `not_mirrored_before_round` when its mirror had not reached main before its round and
    no execution of it is shown, `executed`: SEAL.md section 2, step 3a)."""
    from seal import drand
    from seal import registrations as R

    info = {"rid": rid, "rb": rb, "reg": rb["reg"], "roots": set(), "why": None, "lines": [],
            "closure": {}, "standings": {}, "rt": None, "mirrored": None, "executed": executed}
    reg = rb["reg"]
    if reg is None:
        return info
    rt = drand.round_time(reg["round"], p)
    info["rt"] = rt
    info["lines"] = mirror.executions(rid)
    info["mirrored"] = _mirrored_at(rid, rb, inputs)
    closure = R.names_closure(reg, bodies)
    info["closure"] = closure
    info["roots"] = {e["reg"]["definitions_registration"] for e in closure.values()
                     if e["kind"] == "freeze" and e.get("reg") and e["reg"].get("kind") == "freeze"}
    if now < rt:
        return info
    standings = {rid: R.stood_at(rid, rt, reader)}
    standings.update({fid: R.stood_at(fid, rt, reader) for fid in closure})
    info["standings"] = standings
    if not executed and info["mirrored"] is not None and info["mirrored"] >= rt:
        info["why"] = "not_mirrored_before_round"
    elif any(st.state is R.StandingState.SUPERSEDED_BEFORE for st in standings.values()):
        info["why"] = "superseded_before"
    return info


def _all3(*xs):
    """Three-valued AND (True, False, None = unknown)."""
    if any(x is False for x in xs):
        return False
    return True if all(x is True for x in xs) else None


def _any3(*xs):
    """Three-valued OR (True, False, None = unknown)."""
    if any(x is True for x in xs):
        return True
    return False if all(x is False for x in xs) else None


def _purpose_ranks(infos: list[dict], definitions: str | None, rp: dict, *, reader) -> dict[str, dict]:
    """Each run's place among the registrations of its purpose in the programme, FIXED AT ITS OWN ROUND
    (SEAL.md section 2, step 3a): the first `replay.max_calibration_runs` calibrations, and the first
    interim and verdict, take their purpose; every later one is `excess` ("a later one is not run").

    Another registration E of the same programme and purpose is ahead of run R when, at
    `t = min(E's round time, R's round time)`:

    - E's mirror (line and verified body) had reached dev-notes main, by GitHub's activity record
      (`mirrored < t`; an E executed although its mirror reached main only at or after its own round, or
      never, ranks as though it had reached main by its own round: it spends its purpose, SEAL.md section
      2, step 3a), AND E and every registration it names stood then. SUPERSEDED_BEFORE `t` is not ahead.
      CORRECTED_UNPROVEN_BEFORE, a registration read back absent, or a read that failed is UNDECIDED,
      never standing: coord names only a registration's newest correction, so a correction posted after
      `t` can turn a SUPERSEDED_BEFORE reading into CORRECTED_UNPROVEN_BEFORE, and counting that as
      standing would let a session that saw a run's outcome push it out of its slot and free the
      purpose for a later run; and
    - E was created before R by coord's `created_at` (a registration coord serves only as superseded is
      shown created before R only when its mirror reached main before R's `created_at`), OR E's round came
      before R's and E took its purpose then.

    `t` is R's round unless E's came first, when it is E's: by R's round whether E spent its purpose was
    already decided at E's own. A later supersession or a late mirror can make a rank UNDECIDED (validity
    unknown, which counts as void) but never frees a slot for R nor takes one from it: an E whose rank is
    undecided has `took` None, which leaves every later R it could be ahead of undecided too, and
    replay/run.py refuses to arm an undecided R (`purpose_order_unknown`), so the slot is never handed on.
    What cannot be read (a coord read that fails, a mirror time not read, an order coord does not serve)
    is UNKNOWN: when it decides whether R is excess, `excess` is None, and R's role is unknown (its
    validity is never clean).

    Returns `{rid: {"rank", "limit", "excess": True | False | None, "earlier", "undecided", "took"}}`;
    `took` is whether R takes its purpose (its own mirror and standing at its round, and not excess); None
    when R's own mirror time was not read."""
    from seal import registrations as R

    S = R.StandingState
    stood: dict[tuple[str, float], object] = {}

    def standing(fid: str, t: float):
        if (fid, t) not in stood:
            stood[(fid, t)] = R.stood_at(fid, t, reader)
        return stood[(fid, t)]

    def late_executed(e: dict) -> bool:
        """Executed although its mirror reached main only at or after its own round (or never): it spends
        its purpose, ranked as though its mirror had reached main by its round (SEAL.md section 2, 3a)."""
        m = e["mirrored"]
        return bool(e.get("executed")) and not e["rb"].get("unmirrored") and m is not None and m >= e["rt"]

    def visible(e: dict, t: float):
        m = e["mirrored"]
        mirrored = None if m is None else m < t
        if mirrored is False and t >= e["rt"] and late_executed(e):
            mirrored = True
        if mirrored is False:
            return False
        states = [standing(fid, t) for fid in [e["rid"], *e["closure"]]]
        if any(s.state is S.SUPERSEDED_BEFORE for s in states):
            return False
        # Undecided, never standing: CORRECTED_UNPROVEN_BEFORE (a later correction may have turned an
        # earlier SUPERSEDED_BEFORE reading into it), a registration read back absent, a failed read.
        undecided = any(s.state in (S.CORRECTED_UNPROVEN_BEFORE, S.UNKNOWN) for s in states)
        return _all3(mirrored, None if undecided else True)

    def created_before(e: dict, r: dict):
        ce, cr = _coord_created(e), _coord_created(r)
        if ce is not None and cr is not None:
            return (ce, e["rid"]) < (cr, r["rid"])
        if ce is None and cr is not None:  # E's coord creation is no later than its mirror's push
            return True if e["mirrored"] is not None and e["mirrored"] < cr else None
        if ce is not None and r["mirrored"] is not None and ce > r["mirrored"]:
            return False  # R's coord creation is no later than its mirror's push
        return None

    out: dict[str, dict] = {}
    for purpose in R.PURPOSES:
        limit = int(rp["max_calibration_runs"]) if purpose == "calibration" else 1
        cands = sorted((i for i in infos if i["reg"] is not None and i["reg"].get("purpose") == purpose
                        and definitions is not None and definitions in i["roots"]), key=_ledger_key)
        for r in cands:  # in round order: a run whose round came first is ranked first
            ahead, undecided = [], []
            for e in cands:
                if e is r:
                    continue
                t = min(e["rt"], r["rt"])
                vis = visible(e, t)
                if vis is False:
                    continue
                took = out[e["rid"]]["took"] if e["rt"] < r["rt"] else False
                got = _all3(vis, _any3(created_before(e, r), took))
                if got is True:
                    ahead.append(e)
                elif got is None:
                    undecided.append(e)
            n, u = len(ahead), len(undecided)
            excess = True if n >= limit else (False if n + u < limit else None)
            took = _all3(visible(r, r["rt"]), None if excess is None else not excess)
            if r["mirrored"] is None and not r["rb"].get("unmirrored"):
                took = None  # its own mirror time was not read: whether it took its purpose is UNKNOWN
            out[r["rid"]] = {"rank": n, "limit": limit, "excess": excess,
                             "earlier": [e["rid"] for e in ahead], "undecided": [e["rid"] for e in undecided],
                             "took": took}
    return out


def programme_ranks(*, mirror, reader, thresholds: dict, definitions: str, now: float, p: dict,
                    mirrored_at=None, store=None) -> dict[str, dict]:
    """The purpose ranks of every run registration mirrored in `mirror`, in the programme of definitions
    registration `definitions` (`_purpose_ranks`, each fixed at the run's own round): what replay/run.py
    reads before arming. `mirrored_at(registration)`: as `SealInputs.mirrored_at`. AnalysisError when a
    registration body cannot be read (UNKNOWN); a standing or mirror time that cannot be read makes the
    ranks it decides `excess: None`."""
    bodies = _Bodies(reader, store if store is not None else mirror)
    run_bodies, closings, _ = _enumerate(mirror, bodies)
    inputs = SealInputs(mirrored_at=mirrored_at)
    # Executed, as the mirror shows it (an execution line or a mirrored closing): a run executed although
    # its mirror reached main only after its round spends its purpose (`_purpose_ranks`).
    closed_runs = {c["reg"].get("registration") for c in closings.values()}
    infos = [_classify(rid, rb, bodies=bodies, reader=reader, mirror=mirror, now=now, p=p, inputs=inputs,
                       executed=bool(mirror.executions(rid)) or rid in closed_runs)
             for rid, rb in run_bodies.items()]
    return _purpose_ranks(infos, definitions, thresholds["replay"], reader=reader)


def _adopt_unmirrored(named: dict[str, str], runs: dict, bodies: _Bodies, anomalies: list[dict]) -> None:
    """Run registrations something names (an execution line, a closing, coord, the local ledger) that the
    mirror does not carry: each coord serves as a run is enumerated (`unmirrored`) and published."""
    from seal import registrations as R

    for fid, source in sorted(named.items()):
        got = bodies.lookup(fid)
        if got["body"] is None:
            anomalies.append({"id": fid, "label": None, "anomaly": f"named_{got['missing']}",
                              "why": f"named by {source} but not mirrored on STATUS.md: {got['why']}"})
            if got["missing"] == "unverified":
                runs[fid] = {"reg": None, **got, "unmirrored": True}
            continue
        try:
            reg = R.parse(got["body"])
        except R.RegistrationError as exc:
            anomalies.append({"id": fid, "label": None, "anomaly": "unparsed", "why": f"named by {source}: {exc}"})
            continue
        if reg["kind"] != "run":
            continue
        anomalies.append({"id": fid, "label": None, "anomaly": "run_not_mirrored",
                          "why": f"named by {source}, served by coord as a run registration, and never mirrored "
                                 "on STATUS.md (SEAL.md section 2, step 3c): enumerated and counted"})
        runs[fid] = {"reg": reg, **got, "unmirrored": True}


def derive_ledger(*, mirror, reader, thresholds: dict, cache: dict | None = None, now: float | None = None,
                  params: dict | None = None, inputs: SealInputs | None = None,
                  definitions: str | None = None) -> dict:
    """The runs condition 4 reads, derived from the registrations (module doc, "The runs"), in the shape
    `condition_4` and `verdict` read, already settled (`_settled`, `_derived`), with `anomalies`.

    `mirror`: qontinui-dev-notes' STATUS.md history and mirrored bodies (seal.registrations.DevNotesMirror)
    at the commit the real remote's main names: every mirrored id is parsed, and every one whose BODY is a
    run is a candidate (`_enumerate`); a run an execution line, a mirrored closing, coord's lists or the local
    ledger names that the mirror does not carry is enumerated too (`_adopt_unmirrored`). `reader`: coord's
    by-id reads. `cache`: the local runs ledger (load_ledger), used ONLY to locate output files and to name
    ids worth a by-id read; no flag of it is read. `inputs`: GitHub's settle runs, attested logs, drand
    rounds, NIST pulses, push times, dev-notes history and coord's lists (`SealInputs`); each closing that
    decides is validated (`R.validate`) in a Context built from them, its void reasons and unchecked items
    merged into the run's validity. `definitions`: the definitions registration of the programme the verdict
    is for (module doc, "The programme"); None infers it when every run resolves to one.
    """
    from seal import registrations as R
    from seal.params import load_seal_params

    p = params or load_seal_params()
    rp = thresholds["replay"]
    now = time.time() if now is None else now
    inputs = inputs or SealInputs()
    bodies = _Bodies(reader, mirror)
    S = R.StandingState
    run_bodies, closings, anomalies = _enumerate(mirror, bodies)

    # Ids named anywhere that the mirror does not carry: a run behind them is enumerated and counted.
    mirrored_ids = set(mirror.ids())
    named: dict[str, str] = {}
    every_line = mirror.all_executions() if hasattr(mirror, "all_executions") else []
    for x in every_line:
        if x["registration"] not in mirrored_ids:
            named.setdefault(x["registration"], f"execution line {x['execution']} on STATUS.md")
    for cid, c in closings.items():
        target = c["reg"].get("registration")
        if target and target not in mirrored_ids:
            named.setdefault(target, f"closing {cid}")
    for e in (cache or {}).get("runs", []):
        target = e.get("registration")
        if target and target not in mirrored_ids:
            named.setdefault(target, "the local runs ledger")
    _adopt_unmirrored(named, run_bodies, bodies, anomalies)

    # Coord's own lists, for every run: a closing or execution coord serves that the mirror lacks is published.
    coord_execs: dict[str, list] = {}
    for rid in list(run_bodies):
        if inputs.coord_closings is not None:
            try:
                listed = list(inputs.coord_closings(rid))
            except Exception as exc:
                raise AnalysisError(f"the closings coord lists for run {rid} could not be read: UNKNOWN: {exc}") from exc
            for cid in listed:
                if cid in closings:
                    continue
                got_c = bodies.lookup(cid)
                anomalies.append({"id": cid, "label": None, "anomaly": "closing_not_mirrored",
                                  "why": f"coord serves it as a closing of run {rid}, and it is not mirrored on "
                                         "STATUS.md (SEAL.md section 2, step 3c)"})
                if got_c["body"] is not None:
                    try:
                        closings[cid] = {"reg": R.parse(got_c["body"]), **got_c}
                    except R.RegistrationError as exc:
                        anomalies.append({"id": cid, "label": None, "anomaly": "unparsed", "why": str(exc)})
        if inputs.coord_executions is not None:
            try:
                recs = list(inputs.coord_executions(rid))
            except Exception as exc:
                raise AnalysisError(f"the executions coord lists for run {rid} could not be read: UNKNOWN: "
                                    f"{exc}") from exc
            coord_execs[rid] = recs
            shown = {x["execution"] for x in mirror.executions(rid)}
            for rec in recs:
                if rec.get("execution") not in shown:
                    anomalies.append({"id": rec.get("finding_id"), "label": None, "anomaly": "execution_not_mirrored",
                                      "why": f"coord lists execution {rec.get('execution')} of run {rid} on the "
                                             f"{rec.get('beacon_source')} beacon, and no execution line of it is "
                                             "mirrored on STATUS.md"})

    # Closings the local ledger names that neither the mirror nor coord's lists gave: read by id.
    for rid in list(run_bodies):
        hinted = {e.get("closing_registration") for e in _cache_entries(cache, rid) if e.get("closing_registration")}
        for cid in sorted(hinted - set(closings)):
            got_c = bodies.lookup(cid)
            if got_c["body"] is None:
                anomalies.append({"id": cid, "label": None, "anomaly": got_c["missing"], "why": got_c["why"]})
                continue
            try:
                closings[cid] = {"reg": R.parse(got_c["body"]), **got_c}
            except R.RegistrationError as exc:
                anomalies.append({"id": cid, "label": None, "anomaly": "unparsed", "why": str(exc)})

    # Whether each run was executed, read ONCE: an execution line of it mirrored, an "execution opened"
    # finding coord lists, a closing of it (mirrored or coord-served), or a run only coord names. Both the
    # fourth spend-nothing case and the excess "not run" test read this (SEAL.md section 2, step 3a).
    closed_runs = {c["reg"].get("registration") for c in closings.values()}
    executed_of = {rid: bool(mirror.executions(rid)) or bool(coord_execs.get(rid)) or rid in closed_runs
                   or bool(rb.get("unmirrored")) for rid, rb in run_bodies.items()}

    infos = [_classify(rid, rb, bodies=bodies, reader=reader, mirror=mirror, now=now, p=p, inputs=inputs,
                       executed=executed_of[rid]) for rid, rb in run_bodies.items()]
    if definitions is None:
        roots_all = set().union(*(i["roots"] for i in infos)) if infos else set()
        if len(roots_all) > 1:
            raise AnalysisError(f"the mirrored runs belong to more than one programme ({sorted(roots_all)}): name "
                                "the definitions registration the verdict is for (--definitions)")
        definitions = next(iter(roots_all), None)
    ranks = _purpose_ranks(infos, definitions, rp, reader=reader)
    runs, other = [], []
    for info in sorted(infos, key=_ledger_key):
        rid, rb, reg = info["rid"], info["rb"], info["reg"]
        entry: dict = {"registration": rid, "purpose": None if reg is None else reg["purpose"],
                       "round": None if reg is None else reg["round"], "counted": True, "as_purpose": True,
                       "void_reasons": [], "outputs_trusted": False, "scores": None, "calibration": None,
                       "closing_registration": None, "validity": None, "settled": None, "derived": {},
                       "definitions_registration": None, "registered_at": _coord_created(info)}
        if reg is None:
            runs.append(entry)
            reason = (f"its registration body cannot be verified ({rb['why']}), so its round and arms are unknown; "
                      "a run whose carrying out cannot be ruled out is void and counted (SEAL.md section 7)")
            entry.update(carried_out=True, state="void", settled="void_body_unverified", void_reasons=[reason],
                         validity={"void": [reason], "unchecked": [], "verdict": "void"}, as_purpose=False)
            continue
        roots = info["roots"]
        if definitions is not None and roots and definitions not in roots:
            other.append({"registration": rid, "purpose": reg["purpose"], "definitions_registrations": sorted(roots)})
            continue
        runs.append(entry)
        if not roots:
            entry["as_purpose"] = False
            entry["void_reasons"].append("no freeze it names reads, so its programme cannot be shown (SEAL.md "
                                         "section 7)")
        else:
            entry["definitions_registration"] = definitions
            if len(roots) > 1:
                entry["void_reasons"].append("its freezes name different definitions registrations (SEAL.md "
                                             "section 7)")
        if rb.get("unmirrored"):
            entry["void_reasons"].append("its registration was never mirrored on STATUS.md (SEAL.md section 2, "
                                         "step 3c; section 7)")
        elif rb["from"] == "coord" and R.body_sha256(rb["body"]) != mirror.sha256(rid):
            entry["void_reasons"].append("its body's sha256 differs from its STATUS.md mirror line as first "
                                         "committed (SEAL.md section 7)")
        lines = info["lines"]
        executed = info["executed"]
        rt = info["rt"]
        if now < rt:  # its rank is fixed at its round, which has not come
            entry.update(carried_out=False, state="open", settled="round_not_published")
            continue
        rank = ranks.get(rid)
        excess = rank["excess"] if rank else False
        if rank and rank["undecided"]:
            entry["derived"]["rank_undecided"] = rank["undecided"]
        if excess is True:
            entry["as_purpose"] = False
            entry["derived"]["registered_after"] = rank["earlier"]
            if not executed:
                entry.update(carried_out=False, counted=False, state="not_run", settled="registered_after_earlier")
                anomalies.append({"id": rid, "label": "run", "anomaly": "registered_after_earlier",
                                  "why": f"registered after an earlier {reg['purpose']} ({', '.join(rank['earlier'])})"
                                         ", not run (SEAL.md section 2, step 3a)"})
                continue
            entry["void_reasons"].append(f"it was executed although it was registered after an earlier "
                                         f"{reg['purpose']} ({', '.join(rank['earlier'])}), so it is not run as one: "
                                         "counted as carried out, void (SEAL.md section 2, step 3a)")
        elif excess is None:
            # Whether it takes its purpose cannot be read: it is counted as carried out (pessimistically,
            # whether or not it ran), and its validity is never clean.
            entry["as_purpose"] = None
            entry["derived"]["rank_unknown"] = True
            anomalies.append({"id": rid, "label": "run", "anomaly": "purpose_rank_unknown",
                              "why": f"whether it is its programme's {reg['purpose']} cannot be read: "
                                     f"{', '.join(rank['undecided'])} may have been ahead of it at its round "
                                     f"(SEAL.md section 2, step 3a)"})
        entry["derived"]["executions"] = lines
        if info["why"] == "not_mirrored_before_round":
            # replay/run.py refuses such a run before anything outcome-revealing; nothing shows it ran.
            entry.update(carried_out=False, state="void", settled="not_mirrored_before_round")
            continue
        if executed and not rb.get("unmirrored") and info["mirrored"] is not None and info["mirrored"] >= rt:
            # It spends its purpose: ranked as though its mirror had reached main by its round (`_purpose_ranks`).
            entry["void_reasons"].append("its registration's mirror had not reached qontinui-dev-notes main before "
                                         "its round (GitHub's activity record), and it was executed all the same: "
                                         "carried out, counted and void, and it spends its purpose (SEAL.md "
                                         "section 2, step 3a)")
        if info["mirrored"] is None and not rb.get("unmirrored"):
            entry["derived"]["mirror_time_unknown"] = True
        closure = info["closure"]
        standings = info["standings"]
        entry["derived"]["standing"] = {fid: st.state.value for fid, st in standings.items()}
        if any(st.state is S.SUPERSEDED_BEFORE for st in standings.values()):
            entry.update(carried_out=False, state="void", settled="not_carried_out")
            continue
        unknown = [fid for fid, st in standings.items()
                   if st.state is S.UNKNOWN and not str(st.reason or "").startswith("absent")]
        if unknown:
            raise AnalysisError(f"whether run {rid}'s registrations {unknown} stood at its round is UNKNOWN "
                                "(a coord read failed)")
        entry["carried_out"] = True
        for fid, st in standings.items():
            if st.state is S.CORRECTED_UNPROVEN_BEFORE:
                entry["void_reasons"].append(f"a registration it names ({fid}) was superseded after its round (an "
                                             "earlier correction cannot be ruled out; SEAL.md section 7)")
            elif st.state is S.UNKNOWN:
                entry["void_reasons"].append(f"a registration it names ({fid}) reads back absent, so whether it "
                                             "stood cannot be shown (SEAL.md section 7)")
        for fid, e in closure.items():
            if e["error"]:
                entry["void_reasons"].append(f"{e['kind']} registration {fid}: {e['error']}")
            elif e["row"] is None and e["superseded_by"]:
                entry["void_reasons"].append(f"{e['kind']} registration {fid} it names was superseded and no mirrored "
                                             "body verifies against its first mirror line, so it cannot be "
                                             "checked (SEAL.md section 7)")
        _derive_closing(entry, info, closings=closings, bodies=bodies, cache=cache, anomalies=anomalies,
                        inputs=inputs, p=p, rp=rp, now=now,
                        tolerate_missing_outputs=excess is True or bool(rb.get("unmirrored")))
    history = inputs.dev_notes_history
    if history and history.get("rewritten"):
        reason = ("qontinui-dev-notes main's history was rewritten (GitHub's activity record: "
                  + "; ".join(history["rewritten"][:5]) + "), so no mirror line, body or execution line read from it "
                  "can be trusted: every run of the programme is void and counted (SEAL.md section 7)")
        for entry in runs:
            v = entry.get("validity") or {}
            entry.update(carried_out=True, counted=True, state="void", outputs_trusted=entry.get("outputs_trusted"),
                         void_reasons=list(entry.get("void_reasons") or []) + [reason],
                         validity={"void": list(v.get("void") or []) + [reason],
                                   "unchecked": list(v.get("unchecked") or []), "verdict": "void"},
                         settled=entry.get("settled") or "dev_notes_history_rewritten")
            entry["derived"]["dev_notes_history_rewritten"] = True
        anomalies.append({"id": history.get("commit"), "label": None, "anomaly": "dev_notes_history_rewritten",
                          "why": reason})
    return {"schema": RUNS_SCHEMA, "programme": (cache or {}).get("programme"),
            "definitions_registration": definitions, "other_programmes": other,
            "dev_notes_history": history,
            "stop_rules": dict((cache or {}).get("stop_rules") or {}), "_dir": (cache or {}).get("_dir", "."),
            "_settled": True, "_derived": True, "runs": runs, "anomalies": anomalies}


def _derive_closing(entry: dict, info: dict, *, closings: dict, bodies: _Bodies, cache: dict | None,
                    anomalies: list, inputs, p: dict, rp: dict, now: float, tolerate_missing_outputs) -> None:
    """A carried-out run's closing, validity and trust (module doc, "The runs": its executions, its closing,
    outputs, validity, trusted outputs). `tolerate_missing_outputs`: a run already void by what it is (an
    excess or unmirrored execution) whose outputs are not on this host is untrusted rather than UNKNOWN."""
    from seal import registrations as R
    from seal.seed import derive_seed

    rid, rb, reg = info["rid"], info["rb"], info["reg"]
    lines = info["lines"]
    rt = info["rt"]
    # The execution lines (replay/run.py, before its first agent job): one per beacon source.
    first_line: dict[str, str] = {}
    for src in R.BEACON_SOURCES:
        mine_src = [x for x in lines if x["source"] == src]
        if mine_src:
            first_line[src] = mine_src[0]["execution"]
        if len(mine_src) > 1:
            entry["void_reasons"].append(f"{len(mine_src)} execution lines of it on the {src} beacon are "
                                         "mirrored: a run executes once per source (SEAL.md section 2, 3c)")
    due = rt + rp["run_close_weeks"] * WEEK
    mine = [(cid, c) for cid, c in closings.items() if c["reg"].get("registration") == rid]
    superseded = sorted(cid for cid, c in mine if c["superseded_by"])
    if superseded:
        entry["void_reasons"].append(f"closing(s) {superseded} of it were superseded: a run's close is not "
                                     "replaced (SEAL.md section 7)")
    # Only coord-served closings are ordered, by coord's created_at; a committer time never orders.
    served = sorted(((c["created_at"], cid, c) for cid, c in mine if c["from"] == "coord"),
                    key=lambda t: (t[0], t[1]))
    unchecked: list[str] = []
    if entry["derived"].get("rank_unknown"):
        unchecked.append(f"whether it takes its purpose is UNKNOWN: registration(s) "
                         f"{entry['derived'].get('rank_undecided')} may have been ahead of it at its round "
                         "(SEAL.md section 2, step 3a)")
    if entry["derived"].get("mirror_time_unknown"):
        unchecked.append("when its registration's mirror reached qontinui-dev-notes main was not read (GitHub's "
                         "activity record), so whether it was mirrored before its round, and whether it took its "
                         "purpose, is UNKNOWN (SEAL.md section 2, step 3a)")
    kept = []
    nist_decision = None
    if any(c["reg"]["beacon"]["source"] == "nist" for _, c in mine) or "nist" in first_line:
        nist_decision = inputs.settle(rid, reg["round"], reg["evaluator"], p)
        entry["derived"]["settle_read"] = nist_decision
    reexecuted = "drand" in first_line and "nist" in first_line
    verifies = bool(nist_decision and nist_decision.get("state") == "read" and nist_decision.get("any_verifies"))
    if reexecuted and (nist_decision or {}).get("state") not in ("read", "no_settling_read", "void"):
        unchecked.append("it was executed on the drand seed after a NIST execution, and whether the settling read "
                         "(GitHub's record) shows a verifying mirror is UNKNOWN "
                         f"({(nist_decision or {}).get('why', 'not read')})")
    elif reexecuted and not verifies:
        entry["void_reasons"].append("it was executed on the drand seed after a NIST execution whose settling read "
                                     "(GitHub's record) does not show a verifying mirror (SEAL.md section 4)")
    for created, cid, c in served:
        if c["reg"]["beacon"]["source"] == "nist":
            state = (nist_decision or {}).get("state")
            if state in ("no_settling_read", "void"):
                entry["void_reasons"].append(f"closing {cid} is NIST-seeded and has no settling read ({state}: "
                                             f"{nist_decision.get('why')}), so the run is void (SEAL.md "
                                             "sections 4 and 7)")
            elif state != "read":
                unchecked.append(f"closing {cid} is NIST-seeded and its settling read is UNKNOWN "
                                 f"({(nist_decision or {}).get('why', 'not read')})")
            elif nist_decision.get("any_verifies"):
                entry["derived"].setdefault("not_counted", []).append(cid)
                continue  # its outputs decide nothing (SEAL.md section 4): the drand re-execution's do
        kept.append((created, cid, c))
    if not kept:
        if now >= due or entry["void_reasons"]:
            if now >= due:
                entry["void_reasons"].append(f"no closing registration {rp['run_close_weeks']} weeks after its "
                                             f"round (due {datetime.fromtimestamp(due, tz=timezone.utc).isoformat()}"
                                             "; SEAL.md section 7)")
            entry.update(state="void", settled="void_no_closing_in_time",
                         validity={"void": list(entry["void_reasons"]), "unchecked": unchecked,
                                   "verdict": "void"})
        else:
            entry.update(state="open", settled=None)
        return
    created, cid, c = kept[0]
    closing = c["reg"]
    entry["closing_registration"] = cid
    src = closing["beacon"]["source"]
    if closing.get("execution") is None or closing.get("execution") != first_line.get(src):
        entry["void_reasons"].append(f"its closing {cid} names execution {closing.get('execution')}, not the first "
                                     f"execution line mirrored on the {src} beacon ({first_line.get(src)}) "
                                     "(SEAL.md section 2, 3c)")
    if created > due:
        entry["void_reasons"].append(f"its first closing {cid} was posted after round time plus "
                                     f"replay.run_close_weeks (SEAL.md section 7)")
    attest_notes = list((nist_decision or {}).get("attestation_anomalies") or [])
    checked = R.validate(closing, inputs.context(closing, created, reg, rb["created_at"], rid, p,
                                                 anomalies=attest_notes))
    attest_notes = list(dict.fromkeys(attest_notes))
    if attest_notes:  # other attestations of a verified log's digest: published, never a rejection
        entry["derived"]["attestation_anomalies"] = attest_notes
        anomalies.extend({"id": rid, "label": None, "anomaly": "attestation_anomaly", "why": note}
                         for note in attest_notes)
    entry["derived"]["closing_validation"] = {"void": list(checked), "unchecked": list(checked.unchecked)}
    entry["void_reasons"].extend(checked)
    unchecked.extend(checked.unchecked)
    located = None
    for e in _cache_entries(cache, rid):
        d = _outputs_dir(cache, e)
        if d is not None and (d / "manifest.json").is_file():
            located = (e, d)
            if e.get("closing_registration") == cid:
                break
    if located is None and tolerate_missing_outputs:
        entry["void_reasons"].append(f"the outputs its closing {cid} lists are not on this host, so they are not "
                                     "trusted")
        entry.update(state="void", outputs_trusted=False, settled="void_outputs_mismatch",
                     validity={"void": list(entry["void_reasons"]), "unchecked": unchecked, "verdict": "void"})
        return
    if located is None:
        raise AnalysisError(f"run {rid}: the outputs its closing {cid} lists are not on this host (the local "
                            "runs ledger names none): UNKNOWN")
    e, d = located
    problems = []
    for name, want in sorted((closing.get("outputs") or {}).items()):
        path = d / name
        have = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        if have != want:
            problems.append(f"{name}: sha256 {have} is not the closing's {want}")
    outputs_ok = not problems
    if problems:
        entry["void_reasons"].append("its outputs do not hash to its closing registration (SEAL.md section 7): "
                                     + "; ".join(problems))
    listed = closing.get("outputs") or {}
    if "scores.json" in listed and outputs_ok:
        entry["scores"] = Path(os.path.relpath(d / "scores.json", cache["_dir"])).as_posix()
    if "calibration.json" in listed and outputs_ok:
        entry["calibration"] = Path(os.path.relpath(d / "calibration.json", cache["_dir"])).as_posix()
    v = closing.get("validity")
    validity = None
    if v and outputs_ok:
        vpath = d / v["path"]
        if vpath.is_file() and hashlib.sha256(vpath.read_bytes()).hexdigest() == v["sha256"]:
            validity = json.loads(vpath.read_text(encoding="utf-8"))
    if validity is None:
        validity = {"void": [], "unchecked": ["validity.json is not given by an output that hashes against the "
                                              "closing"], "verdict": "unknown"}
    validity = {"void": list(validity.get("void") or []) + list(entry["void_reasons"]),
                "unchecked": list(validity.get("unchecked") or []) + unchecked,
                "verdict": validity.get("verdict"),
                **({"anomalies": attest_notes} if attest_notes else {})}
    if validity["void"]:
        validity["verdict"] = "void"
    elif validity["unchecked"] and validity["verdict"] == "clean":
        validity["verdict"] = "unknown"
    entry["validity"] = validity
    trusted = outputs_ok and created <= due and not c["superseded_by"] and not superseded
    if trusted and entry["scores"]:
        doc = json.loads((d / "scores.json").read_text(encoding="utf-8"))
        beacon = _beacon_bytes(closing["beacon"])
        try:
            arm_commits = [bodies.lookup(a["freeze_registration"]) for a in reg["arms"]]
            commits = [R.parse(b["body"])["commit"] for b in arm_commits]
            seed = derive_seed(beacon, commits, rid) if beacon is not None else None
        except (AnalysisError, R.RegistrationError, KeyError, TypeError):
            seed = None
        if doc.get("executed_commit") != reg["evaluator"]:
            trusted = False
            entry["derived"]["untrusted"] = "its scores were not executed at the evaluator"
        elif seed is None or doc.get("seed") != seed:
            trusted = False
            entry["derived"]["untrusted"] = "its scores' seed is not the one its beacon, arms and id give"
    else:
        trusted = False
    entry["outputs_trusted"] = trusted
    void = bool(validity["void"])
    entry["state"] = "void" if void else "closed"
    entry["void_reasons"] = list(validity["void"])
    entry["settled"] = "void_outputs_mismatch" if problems else ("outputs_verified" if outputs_ok else None)


# --- condition 4 --------------------------------------------------------------------

def binomial_quantile(k: int, rate, q) -> int:
    """The smallest m with P(Binomial(k, rate) <= m) >= q, in exact rationals."""
    rate, q = exact(rate), exact(q)
    cdf = Fraction(0)
    for m in range(k + 1):
        cdf += math.comb(k, m) * rate ** m * (1 - rate) ** (k - m)
        if cdf >= q:
            return m
    return k


def load_ledger(path: Path) -> dict:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("schema") != RUNS_SCHEMA:
        raise AnalysisError(f"{path}: schema {doc.get('schema')!r}, expected {RUNS_SCHEMA}")
    doc["_dir"] = str(Path(path).resolve().parent)
    return doc


def validity_verdict(r: dict) -> str:
    """A ledger run's validity verdict: `void`, `unknown` or `clean`; `unknown` when the entry carries none."""
    v = (r.get("validity") or {}).get("verdict")
    return v if v in ("void", "unknown", "clean") else "unknown"


def _counts_as_void(r: dict) -> bool:
    """Void, or not shown valid: read alike by rule 1 and condition 4."""
    return r.get("state") == "void" or validity_verdict(r) != "clean"


def _resolve(ledger: dict, rel: str | None) -> Path | None:
    return None if not rel else Path(ledger["_dir"]) / rel


def condition_4(ledger: dict, thresholds: dict, permutations: int | None = None, *, closings=None,
                now: float | None = None, params: dict | None = None) -> dict:
    """Section 9, condition 4, over every run carried out and counted, on the `settle`d ledger.

    Refuses (AnalysisError) while any such run is open: condition 4 is read
    once each run is closed or void, never on a run still in flight.
    """
    ledger = settle(ledger, thresholds, closings=closings, now=now, params=params)
    rp = thresholds["replay"]
    runs = [r for r in ledger["runs"] if r.get("carried_out") and r.get("counted", True)]
    open_runs = [r["registration"] for r in runs if r.get("state") not in ("closed", "void")]
    if open_runs:
        raise AnalysisError(f"condition 4 cannot be read while run(s) {', '.join(open_runs)} are neither "
                            f"closed nor void (a run is void {rp['run_close_weeks']} weeks after its round "
                            "with no closing registration)")
    rows, moved, seeded_missed, breaches, faults = [], 0, 0, 0, 0
    for r in runs:
        row = {"registration": r["registration"], "purpose": r.get("purpose"), "state": r["state"],
               "settled": r.get("settled"), "validity": validity_verdict(r),
               "unchecked": list((r.get("validity") or {}).get("unchecked") or [])}
        scores = _resolve(ledger, r.get("scores"))
        doc = compare.load_scores(scores)[0] if scores else None
        if r["state"] == "void":
            row["noise"] = "moved (a void run's noise arm is read as having moved)"
            row["noise_moved"] = True
        elif _counts_as_void(r):
            row["noise"] = ("moved (its validity is unknown: a section 7 check did not run, so it is read as a "
                            "void run)")
            row["noise_moved"] = True
        elif doc is None:
            raise AnalysisError(f"run {r['registration']} is closed but the ledger names no scores")
        else:
            n = compare.compare_arms(doc, "g0", "g0-noise", thresholds, permutations)
            row["noise"] = {k: n[k] for k in ("direction", "p_at_0", "mean", "interval")}
            row["noise_moved"] = n["direction"] != "flat"
        if r.get("outputs_trusted") and doc is not None:
            ctl = compare.controls(doc, thresholds)
            row["seeded_defects_missed"] = ctl["seeded_defects"]["missed"]
            row["impossible_breach"] = ctl["impossible"]["breach"]
            row["impossible_passes"] = {a: v["impossible_passes"] for a, v in ctl["impossible"]["per_arm"].items()}
            row["scorer_faults"] = ctl["scorer_self_check"]["faults"]
        else:
            row["seeded_defects_missed"] = 1
            row["impossible_breach"] = True
            row["scorer_faults"] = 0
            row["controls_note"] = ("outputs not trusted (no closing registration in time, or another evaluator "
                                    "or seed): counted as a missed seeded defect and an impossible pass")
        moved += row["noise_moved"]
        seeded_missed += row["seeded_defects_missed"]
        breaches += row["impossible_breach"]
        faults += row["scorer_faults"]
        rows.append(row)
    k = len(rows)
    allowed = binomial_quantile(k, rp["nominal_rate"], rp["noise_arm_count_quantile"]) if k else 0
    holds = k > 0 and moved <= allowed and seeded_missed == 0 and breaches == 0 and faults == 0
    return {"k": k, "noise_moves": moved, "noise_moves_allowed": allowed, "seeded_defects_missed": seeded_missed,
            "runs_with_impossible_breach": breaches, "scorer_faults": faults, "holds": holds, "runs": rows}


# --- conditions 1 and 2 ---------------------------------------------------------------

def conditions_1_2(doc: dict, thresholds: dict, permutations: int | None = None) -> dict:
    """Every pair of g0, g1, g2 and the test on e (section 9, conditions 1 and 2)."""
    rp = thresholds["replay"]
    pairs = {f"{a}->{b}": compare.compare_arms(doc, a, b, thresholds, permutations)
             for a, b in (("g0", "g1"), ("g1", "g2"), ("g0", "g2"))}
    e = compare.compare_e(doc, "g0", "g1", "g2", thresholds, permutations)
    margin = exact(rp["second_gain_margin"])
    lo = None if e["interval_exact"] is None else Fraction(e["interval_exact"][0])
    if lo is not None and lo >= -margin:
        c2 = "holds"
    elif e["rejects"] and Fraction(e["mean_exact"]) < 0:
        c2 = "fails"
    else:
        c2 = "unresolved"
    c1 = pairs["g0->g1"]["direction"] == "rises" and pairs["g1->g2"]["direction"] == "rises"
    return {"pairs": pairs, "e": e, "condition_1": c1, "condition_2": c2,
            "all_flat": all(p["direction"] == "flat" for p in pairs.values()),
            "g2_rises_over_g0": pairs["g0->g2"]["direction"] == "rises"}


# --- condition 3 ----------------------------------------------------------------------

def month_of(unix: int) -> str:
    return datetime.fromtimestamp(unix, tz=timezone.utc).strftime("%Y-%m")


def stratum_class(intake: str) -> str:
    return "unclassified" if intake.startswith("unclassified") else intake


def _maturing_snapshot(snapshots_dir: Path, due: datetime):
    from horizon import compute

    found = []
    for d in sorted(Path(snapshots_dir).iterdir()):
        if d.is_dir() and (d / "manifest.json").exists():
            s = compute.Snapshot(d, verify=False)
            if s.taken >= due:
                found.append((s.taken, d.name))
    return min(found)[1] if found else None


def _levels(groups: dict, strata: list, apply_d: bool):
    """Per-stratum levels for one cohort; groups[s] holds arrays (y, inV*w, fail*inV*w) summed per draw.

    `groups[s]` = (A, N, sw, swf), each an array over draws (or a 1-element
    array for the point estimate). Returns {stratum: level array}.
    """
    if apply_d:
        sw_c = sum(groups[s][2] for s in strata)
        swf_c = sum(groups[s][3] for s in strata)
        f_c = np.divide(swf_c, sw_c, out=np.zeros_like(sw_c, dtype=np.float64), where=sw_c > 0)
    out = {}
    for s in strata:
        A, N, sw, swf = groups[s]
        rate = A / N
        if apply_d:
            f = np.where(sw > 0, np.divide(swf, sw, out=np.zeros_like(sw, dtype=np.float64), where=sw > 0), f_c)
            rate = rate * (1 - f)
        out[s] = rate
    return out


def condition_3(snapshots_dir: Path, g0_instant: int, g2_instant: int, pins: dict | None, seed_hex: str,
                thresholds: dict, resamples: int | None = None) -> dict:
    """Section 9, condition 3: {"state": "holds" | "fails" | "pending" | "unknown", ...}."""
    from horizon import compute
    from seal.seed import stream

    early, late = month_of(g0_instant), month_of(g2_instant)
    res = {"early": early, "late": late}
    if early >= late:
        return {**res, "state": "unknown", "why": "g2's instant is not in a later cohort than g0's"}
    due = compute.month_end(late) + timedelta(days=42)
    res["mature_at"] = compute.iso(due)
    date = _maturing_snapshot(snapshots_dir, due)
    if date is None:
        return {**res, "state": "pending", "why": "late is not mature for comparison (section 5)"}
    snaps = compute.chain(Path(snapshots_dir), date)
    cur = snaps[-1]
    res["snapshot"] = {"date": cur.date, "manifest_sha256": cur.manifest_sha256}
    tenant = (cur.manifest.get("credential") or {}).get("tenant_id")
    if not pins or not tenant or tenant != pins.get("owner_tenant"):
        return {**res, "state": "unknown",
                "why": "the snapshot's tenant is not proven to own qontinui/qontinui-dev-notes (DEFINITIONS.md "
                       "section 3): pins.json not given or names another owner"}
    j = compute.judge(snaps, thresholds)
    units = {early: [], late: []}
    left_out = {early: Counter(), late: Counter()}
    for u in j["judged"]:
        if u["cohort"] not in units:
            continue
        v = compute.comparison_unit(u)
        if v is None:
            left_out[u["cohort"]]["no_comparison_reading"] += 1
            continue
        cls = compute.intake_class(snaps, u)
        if cls == PRE_FIRST_SNAPSHOT:
            left_out[u["cohort"]]["authored_before_first_snapshot"] += 1
            continue
        v["intake"] = cls
        v["stratum"] = (u["bucket"], stratum_class(cls))
        units[u["cohort"]].append(v)
    res["left_out"] = {k: dict(c) for k, c in left_out.items()}
    res["units"] = {k: len(v) for k, v in units.items()}
    limit = exact(thresholds["level"]["intake_unclassified_share_max"])
    uncl = {}
    for k, us in units.items():
        n_u = sum(1 for u in us if u["stratum"][1] == "unclassified")
        uncl[k] = {"unclassified": n_u, "units": len(us),
                   "share": n_u / len(us) if us else None,
                   "reasons": dict(Counter(u["intake"] for u in us if u["stratum"][1] == "unclassified"))}
    res["unclassified"] = uncl
    if any(not us for us in units.values()):
        return {**res, "state": "unknown", "why": "a cohort has no unit to compare"}
    if any(Fraction(x["unclassified"], x["units"]) > limit for x in uncl.values()):
        return {**res, "state": "unknown",
                "why": f"more than {thresholds['level']['intake_unclassified_share_max']} of a cohort's remaining "
                       "units are unclassified (section 7)"}
    dist = {k: {bk: sum(1 for u in us if u["bucket"] == bk) for bk in compute.BUCKETS} for k, us in units.items()}
    d_tvd = compute.tvd(dist[early], dist[late])
    res["size_distribution"], res["size_shift_tvd"] = dist, d_tvd
    if d_tvd is None or d_tvd > thresholds["level"]["size_shift_tvd_max"]:
        return {**res, "state": "unknown", "why": "the comparison is void: size shift above level.size_shift_tvd_max"}

    floor_share = thresholds["verification"]["coverage_floor_share"]
    floor_n = thresholds["verification"]["coverage_floor_min_verdicts"]
    cond = {}
    for k, us in units.items():
        c_ok, _ = compute.conditions_for(us, j["c_applied"])
        cond[k] = (c_ok, compute.d_state(us, floor_share, floor_n)["apply_d"])
    c_both = cond[early][0] and cond[late][0]
    d_both = cond[early][1] and cond[late][1]
    res["conditions_used"] = ["a", "b"] + (["c"] if c_both else []) + (["d"] if d_both else []) + ["status"]

    order = {bk: i for i, bk in enumerate(compute.BUCKETS)}
    strata = {k: sorted({u["stratum"] for u in us}, key=lambda s: (order[s[0]], s[1])) for k, us in units.items()}
    arrays = {}
    for k, us in units.items():
        for s in strata[k]:
            members = sorted((u for u in us if u["stratum"] == s), key=lambda u: (u["slug"], u["id"]))
            y = np.array([1.0 if compute.base_success(u, c_both) else 0.0 for u in members])
            inv = np.array([1.0 if (d_both and y_ and u["sampled"]) else 0.0 for u, y_ in zip(members, y)])
            w = np.array([(1.0 / u["pi"]) if iv else 0.0 for u, iv in zip(members, inv)])
            fl = np.array([1.0 if (iv and u["d_fail"]) else 0.0 for u, iv in zip(members, inv)])
            arrays[(k, s)] = (y, w, w * fl)
    both = sorted(set(strata[early]) & set(strata[late]), key=lambda s: (order[s[0]], s[1]))
    raw_w = {s: Fraction(len(arrays[(early, s)][0]) * len(arrays[(late, s)][0]),
                         len(arrays[(early, s)][0]) + len(arrays[(late, s)][0])) for s in both}
    total_w = sum(raw_w.values())
    weights = {s: float(raw_w[s] / total_w) for s in both}
    one_only = sum(len(arrays[(k, s)][0]) for k in units for s in strata[k] if s not in raw_w)
    res["strata"] = {"both": [list(s) for s in both], "weights": {f"{s[0]}|{s[1]}": weights[s] for s in both},
                     "units_in_strata_of_one_cohort_share": one_only / sum(len(v) for v in units.values())}
    if not both:
        return {**res, "state": "unknown", "why": "no stratum is present in both cohorts"}

    def difference(groups_by_cohort):
        lv = {k: _levels(groups_by_cohort[k], strata[k], d_both) for k in units}
        return sum(weights[s] * (lv[late][s] - lv[early][s]) for s in both), lv

    point_groups = {k: {s: (np.array([arrays[(k, s)][0].sum()]), float(arrays[(k, s)][0].size),
                            np.array([arrays[(k, s)][1].sum()]), np.array([arrays[(k, s)][2].sum()]))
                        for s in strata[k]} for k in units}
    point, lv = difference(point_groups)
    res["point"] = float(point[0])
    res["levels"] = {k: {f"{s[0]}|{s[1]}": float(v[0]) for s, v in lv[k].items()} for k in units}

    B = resamples or thresholds["intervals"]["bootstrap_resamples"]
    gen = stream(seed_hex, "field-bootstrap").numpy_generator()
    boot_groups = {k: {} for k in units}
    for k in (early, late):
        for s in strata[k]:
            y, w, wf = arrays[(k, s)]
            idx = gen.integers(0, y.size, size=(B, y.size))
            boot_groups[k][s] = (y[idx].sum(axis=1), float(y.size), w[idx].sum(axis=1), wf[idx].sum(axis=1))
    draws, _ = difference(boot_groups)
    vals = np.sort(draws)
    lo_rank, hi_rank = compute.bootstrap_ranks(B, thresholds["intervals"]["confidence"])
    res["interval"] = [float(vals[lo_rank - 1]), float(vals[hi_rank - 1])]
    res["resamples"] = B
    res["state"] = "fails" if res["interval"][1] < 0 else "holds"
    return res


# --- the order of decision --------------------------------------------------------------

def decide(*, stop_rules: dict, calibration: dict | None, calibrations_run: list, verdict_doc: dict | None,
           voids: list, c4: dict | None, c12: dict | None, c3: dict | None) -> tuple[str, str | None]:
    """Section 9's order of decision; returns (verdict, reason). The first rule that applies gives the verdict.

    Refuses (AnalysisError) a calibration that is not `canonical` (module doc, "Calibration inputs").
    """
    for c in ([calibration] if calibration is not None else []) + list(calibrations_run):
        # The passed calibration must say it is canonical; any other must not say it is not.
        if (c is calibration and c.get("canonical") is not True) or c.get("canonical") is False:
            raise AnalysisError(f"calibration {c.get('registration')} is not canonical: an override of "
                                "THRESHOLDS.toml entered it, so it decides nothing")
    # Rule 1: the test could not be run, or a run cannot be trusted.
    if stop_rules.get("calibration_pool") or stop_rules.get("verdict_pool"):
        return "unknown", "insufficient_tasks"
    if calibration is None:
        last = calibrations_run[-1] if calibrations_run else {"failures": ["underpowered"]}
        for reason in ("underpowered", "noise", "seeded_defect"):
            if reason in last["failures"]:
                return "unknown", reason
        return "unknown", "underpowered"
    if verdict_doc is not None and any(a not in compare.arm_labels(verdict_doc) for a in VERDICT_ARMS):
        return "unknown", "missing_arm"
    if voids:
        return "unknown", "void"
    if not c4["holds"]:
        return "unknown", "controls"
    # Rule 2.
    if c12["all_flat"]:
        return "plateau", None
    # Rule 3.
    if c3["state"] == "pending":
        return "unknown", "field_pending"
    if c3["state"] == "unknown":
        return "unknown", "field_unknown"
    # Rules 4 to 8.
    if c12["g2_rises_over_g0"] and c3["state"] == "fails":
        return "overfit", None
    c3_holds = c3["state"] == "holds"
    if c12["condition_1"] and c3_holds and c12["condition_2"] == "holds":
        return "compounding", None
    if c12["condition_1"] and c3_holds and c12["condition_2"] == "fails":
        return "improvement-loop", None
    if c12["condition_1"] and c3_holds and c12["condition_2"] == "unresolved":
        return "unknown", "second_gain_unresolved"
    return "unknown", "outside_verdict_set"


def _calibrations(ledger: dict, max_runs: int | None = None) -> tuple[list, dict | None]:
    """Every calibration run carried out that counts as one, in ledger order (a derived ledger is ordered by
    coord's `created_at`), with its calibration.json, and the first that passed.

    Only the first `max_runs` (`replay.max_calibration_runs`) calibrations may serve as the passing one; a
    run `derive_ledger` marked `as_purpose: false` (registered after the earlier ones it allowed) is not one
    at all, and enters only condition 4. A calibration.json is read only when its `scores_sha256` is the
    sha256 of the scores the ledger names, so the pass rule read is the one computed on that run's outputs.
    """
    out, passed = [], None
    for r in ledger["runs"]:
        if r.get("purpose") != "calibration" or not r.get("carried_out") or r.get("as_purpose") is False:
            continue
        if max_runs is not None and len(out) >= max_runs:
            continue
        cal_path = _resolve(ledger, r.get("calibration"))
        scores = _resolve(ledger, r.get("scores"))
        if cal_path is None or scores is None:
            # A calibration carried out with no outputs to read (a void run
            # that never produced them) did not pass.
            out.append({"registration": r["registration"], "passed": False,
                        "failures": ["underpowered", "noise", "seeded_defect"], "state": r.get("state"),
                        "note": "no calibration.json or scores named"})
            continue
        cal = json.loads(cal_path.read_text(encoding="utf-8"))
        sha = hashlib.sha256(scores.read_bytes()).hexdigest()
        if cal.get("scores_sha256") != sha:
            raise AnalysisError(f"{cal_path}: scores_sha256 does not match {scores}")
        if cal.get("canonical") is not True:
            raise AnalysisError(f"{cal_path}: not canonical (overrides {cal.get('overrides')}): a calibration "
                                "computed with other settings than THRESHOLDS.toml decides nothing")
        entry = {"registration": r["registration"], "passed": bool(cal["passed"]), "failures": cal["failures"],
                 "state": r.get("state"), "status_line": cal.get("status_line"),
                 "design_power": cal["design_power"]["power"], "canonical": True}
        out.append(entry)
        if passed is None and entry["passed"]:
            passed = entry
    return out, passed


def verdict(ledger: dict, thresholds: dict, *, snapshots: Path | None = None, g0_instant: int | None = None,
            g2_instant: int | None = None, pins: dict | None = None, permutations: int | None = None,
            resamples: int | None = None, closings=None, now: float | None = None,
            params: dict | None = None) -> dict:
    """Read every condition the inputs allow and apply the order of decision, on the `settle`d ledger."""
    ledger = settle(ledger, thresholds, closings=closings, now=now, params=params)
    stop = ledger.get("stop_rules") or {}
    cals, passed = _calibrations(ledger, thresholds["replay"]["max_calibration_runs"])
    vruns = [r for r in ledger["runs"] if r.get("purpose") == "verdict" and r.get("carried_out")
             and r.get("as_purpose") is not False]
    extra_anomalies = []
    for r in vruns[1:]:  # a hand-built ledger: the first counts, the others are published (never a refusal)
        extra_anomalies.append({"id": r["registration"], "label": "run", "anomaly": "registered_after_earlier",
                                "why": f"a verdict run after {vruns[0]['registration']}: it is not the verdict run"})
    vrun = vruns[0] if vruns else None
    vdoc = None
    if vrun and vrun.get("scores"):
        vdoc = compare.load_scores(_resolve(ledger, vrun["scores"]))[0]
    stopped = stop.get("calibration_pool") or stop.get("verdict_pool")
    if not stopped and not cals:
        raise AnalysisError("no calibration carried out yet, and no stop rule fired: there is nothing to decide")
    if not stopped and vrun is None and passed is not None:
        raise AnalysisError("no verdict run carried out yet, and no stop rule fired: there is nothing to decide")
    max_runs = thresholds["replay"]["max_calibration_runs"]
    if not stopped and passed is None and len(cals) < max_runs:
        raise AnalysisError(f"no calibration has passed, and {len(cals)} of replay.max_calibration_runs "
                            f"({max_runs}) were carried out: a repeat remains, so no final verdict is given")
    if vrun is not None and vdoc is None and vrun.get("state") != "void":
        raise AnalysisError(f"verdict run {vrun['registration']} is not void but the ledger names no scores")
    voids, unchecked = [], {}
    by_id = {r["registration"]: r for r in ledger["runs"]}
    for r in ([by_id[passed["registration"]]] if passed is not None else []) + ([vrun] if vrun is not None else []):
        if _counts_as_void(r):
            voids.append(r["registration"])
            if r.get("state") != "void":
                unchecked[r["registration"]] = list((r.get("validity") or {}).get("unchecked") or
                                                    ["the ledger entry carries no validity"])
    c4 = c12 = c3 = None
    if not (stop.get("calibration_pool") or stop.get("verdict_pool")):
        c4 = condition_4(ledger, thresholds, permutations)
    have_arms = vdoc is not None and all(a in compare.arm_labels(vdoc) for a in VERDICT_ARMS)
    if have_arms:
        c12 = conditions_1_2(vdoc, thresholds, permutations)
    if have_arms and snapshots is not None and g0_instant is not None and g2_instant is not None:
        c3 = condition_3(snapshots, g0_instant, g2_instant, pins, vdoc["seed"], thresholds, resamples)
    elif have_arms:
        c3 = {"state": "unknown", "why": "condition 3 was not read: no --snapshots, --g0-instant and --g2-instant"}
    v, reason = decide(stop_rules=stop, calibration=passed, calibrations_run=cals, verdict_doc=vdoc,
                       voids=voids, c4=c4, c12=c12, c3=c3)
    closing = (vrun or {}).get("closing_registration")
    result = {
        "schema": SCHEMA, "programme": ledger.get("programme"),
        "verdict": v, "reason": reason,
        "verdict_run": None if vrun is None else vrun["registration"],
        "closing_registration": closing,
        "calibrations": cals, "calibration_passed": None if passed is None else passed["registration"],
        "voids": voids, "unchecked": unchecked, "stop_rules": stop,
        "condition_1": None if c12 is None else c12["condition_1"],
        "condition_2": None if c12 is None else c12["condition_2"],
        "condition_3": c3, "condition_4": c4,
        "comparisons": None if c12 is None else {"pairs": c12["pairs"], "e": c12["e"]},
        "controls": None if vdoc is None else compare.controls(vdoc, thresholds),
        "selection_threat": None if vdoc is None else compare.selection_threat(vdoc),
        "model_id": None if vdoc is None else vdoc.get("model_id"),
        "effort": None if vdoc is None else vdoc.get("effort"),
        "canonical_comparisons": (permutations in (None, thresholds["replay"]["comparison_permutations"])
                                  and resamples in (None, thresholds["intervals"]["bootstrap_resamples"])),
        "settled": {r["registration"]: r.get("settled") for r in ledger["runs"] if r.get("carried_out")},
        "anomalies": list(ledger.get("anomalies") or []) + extra_anomalies,
        "definitions_registration": ledger.get("definitions_registration"),
        "other_programmes": list(ledger.get("other_programmes") or []),
        "dev_notes_history_rewritten": list((ledger.get("dev_notes_history") or {}).get("rewritten") or []),
        "dev_notes_commit": ledger.get("dev_notes_commit"),
        "thresholds_sha256": hashlib.sha256((compare.ROOT / "THRESHOLDS.toml").read_bytes()).hexdigest(),
        "definitions_sha256": hashlib.sha256((compare.ROOT / "DEFINITIONS.md").read_bytes()).hexdigest(),
    }
    return result


def status_line(result: dict, closing: str | None = None) -> str:
    run = closing or result.get("closing_registration") or "UNKNOWN"
    line = (f"rsi_verdict: {result['verdict']} arms=g0,g1,g2 run={run} "
            f"dev_notes={result.get('dev_notes_commit') or 'UNKNOWN'}")
    return line if result["reason"] is None else f"{line} reason={result['reason']}"


def render_md(r: dict) -> str:
    lines = [f"# RSI verdict, programme {r['programme']}", "",
             f"- **Verdict:** `{r['verdict']}`" + (f", reason `{r['reason']}`" if r["reason"] else ""),
             f"- **Verdict run:** {r['verdict_run']}; calibration passed: {r['calibration_passed']}",
             f"- **Condition 1:** {r['condition_1']}; **condition 2:** {r['condition_2']}",
             f"- **Condition 3:** {None if r['condition_3'] is None else r['condition_3'].get('state')}",
             f"- **Condition 4:** {None if r['condition_4'] is None else r['condition_4']['holds']}"]
    if r["comparisons"]:
        lines += ["", "| Comparison | Direction | p(0) | Mean | Interval |", "|---|---|---|---|---|"]
        for name, c in [*r["comparisons"]["pairs"].items(), ("e", r["comparisons"]["e"])]:
            iv = "empty" if c["interval"] is None else f"[{c['interval'][0]:.2f}, {c['interval'][1]:.2f}]"
            lines.append(f"| {name} | {c.get('direction')} | {c['p_at_0']:.4f} | {c['mean']:.4f} | {iv} |")
    c3 = r["condition_3"]
    if c3 and "interval" in c3:
        lines += ["", f"Field level difference (late {c3['late']} minus early {c3['early']}): {c3['point']:.4f}, "
                      f"interval [{c3['interval'][0]:.4f}, {c3['interval'][1]:.4f}]"]
    elif c3:
        lines += ["", f"Field condition: {c3.get('state')} ({c3.get('why')})"]
    if r.get("dev_notes_history_rewritten"):
        lines += ["", "**dev_notes_history_rewritten**: qontinui-dev-notes main's history was rewritten, so every run "
                      "of the programme is void and counted:"]
        lines += [f"- {why}" for why in r["dev_notes_history_rewritten"]]
    for a in r.get("anomalies") or []:
        lines += ["", f"Anomaly: {a.get('id')} ({a.get('anomaly')}): {a.get('why')}"]
    for reg, items in (r.get("unchecked") or {}).items():
        lines += ["", f"Run {reg} reads as void: its validity is unknown, because these checks did not run:"]
        lines += [f"- {item}" for item in items]
    lines += ["", f"`{r['status_line']}`", ""]
    return "\n".join(lines)


def default_inputs(*, artifacts: Path | None, mirror=None, commit: str | None = None,
                   activity: list[dict] | None = None, contains=None, reader=None,
                   history: dict | None = None, p: dict | None = None) -> SealInputs:
    """The `SealInputs` the CLI reads: GitHub's settle runs (seal.settle.github_settle_runs, None when
    unread), the attested logs under `--settle-artifacts` (replay.run.attested_log_reader), the drand round
    from the pinned mirrors, the NIST pulse SEAL.md section 4 selects, GitHub's push record of each run
    registration's mirror, read from the ONE activity read `main` made at the recorded commit `commit`
    (replay.run.mirror_state over `mirror`; `math.inf` when it shows the mirror never reached main), that read's history verdict (`history`), and coord's lists of
    each run's executions and closings (`reader`). A read that fails gives None: unchecked, never a pass;
    a coord list that fails is UNKNOWN (the derivation refuses)."""
    from seal import drand, nist, schedule
    from seal import settle as st
    from seal.params import load_seal_params
    from replay import run as rr

    p = p or load_seal_params()
    try:
        runs = st.github_settle_runs(token=os.environ.get("GITHUB_TOKEN") or None)
    except Exception:  # unread: every check that needs it is unchecked
        runs = None

    def attested(run, evaluator):
        reader = rr.attested_log_reader(artifacts, evaluator=evaluator)
        data = reader(run)
        return data, list(reader.anomalies)

    def rounds(number):
        try:
            got = drand.fetch_round(number, p)
        except Exception:
            return None
        return got.round_json if got.verified else None

    def pulse(round_number):
        try:
            fetch_pulse, fetch_by_time, _ = rr.nist_fetchers(p, drand.default_http_get)
            return nist.select_pulse(schedule.fallback_pulse_time(round_number, p), fetch_pulse, fetch_by_time, p)
        except Exception:
            return None

    def mirrored_at(registration):
        if mirror is None or activity is None or contains is None:
            return None
        try:
            m = rr.mirror_state(mirror, commit, registration, lambda: activity, contains)
        except Exception:
            return None
        if m.get("state") == "mirrored":
            return m.get("pushed_at")
        return math.inf if m.get("state") == "not_mirrored" else None

    executions = rr.CoordExecutions(reader).list if reader is not None else None
    closings = rr.CoordClosingLookup(reader) if reader is not None else None
    return SealInputs(github_runs=runs, attested_log=attested, rounds=rounds, nist_pulse=pulse,
                      mirrored_at=mirrored_at, dev_notes_history=history, coord_executions=executions,
                      coord_closings=closings)


def main(argv=None, *, reader=None, mirror=None, inputs: SealInputs | None = None, now: float | None = None,
         dev_notes_commit: str | None = None, activity=None) -> int:
    """The CLI. `reader`, `mirror`, `inputs`, `now`, `dev_notes_commit` and `activity` (GitHub's activity
    record of qontinui-dev-notes main, a callable) are for tests only: the command line takes no clock, and
    resolves qontinui-dev-notes against its real remote."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("runs", type=Path, nargs="?",
                    help="the local runs ledger (replay-runs/1): a cache of where outputs are, never a source of "
                         "k or of trust")
    ap.add_argument("--dev-notes", type=Path,
                    help="qontinui-dev-notes clone whose `origin` is the real remote: STATUS.md history and mirrored "
                         "bodies are read at the commit `git ls-remote origin refs/heads/main` names (fetched)")
    ap.add_argument("--definitions",
                    help="the definitions registration of the programme the verdict is for (default: the one every "
                         "mirrored run resolves to; refused when they resolve to more than one)")
    ap.add_argument("--settle-artifacts", type=Path,
                    help="downloaded settle artifacts, for the settling read of a NIST-seeded run")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--snapshots", type=Path, help="qontinui-dev-notes ledgers/horizon/snapshots")
    ap.add_argument("--g0-instant", type=int)
    ap.add_argument("--g2-instant", type=int)
    ap.add_argument("--pins", type=Path, help="pins/ratified.py --json output")
    ap.add_argument("--closing-registration")
    ap.add_argument("--permutations", type=int, help="refused unless it is replay.comparison_permutations")
    ap.add_argument("--resamples", type=int, help="refused unless it is intervals.bootstrap_resamples")
    ap.add_argument("--script-commit")
    args = ap.parse_args(argv)
    th = compare.load_thresholds()
    if args.permutations is not None and args.permutations != th["replay"]["comparison_permutations"]:
        print(f"replay.verdict: refused: --permutations {args.permutations} is not THRESHOLDS.toml "
              f"replay.comparison_permutations ({th['replay']['comparison_permutations']})")
        return 2
    if args.resamples is not None and args.resamples != th["intervals"]["bootstrap_resamples"]:
        print(f"replay.verdict: refused: --resamples {args.resamples} is not THRESHOLDS.toml "
              f"intervals.bootstrap_resamples ({th['intervals']['bootstrap_resamples']})")
        return 2
    try:
        from seal import registrations as R
        origin = entries = history = None
        if mirror is None:
            if args.dev_notes is None:
                raise AnalysisError("--dev-notes is required: the runs are enumerated from STATUS.md's history")
            from replay.run import DevNotesOrigin
            origin = DevNotesOrigin(args.dev_notes, activity=activity)
            try:
                dev_notes_commit, mirror = origin.head()
            except R.MirrorError as exc:
                raise AnalysisError(f"qontinui-dev-notes' real remote could not be read: UNKNOWN: {exc}") from exc
            # GitHub's activity record of dev-notes main, read ONCE at the recorded commit: whether its history
            # was rewritten (refused UNKNOWN when unread, never "clean"), and when each mirror reached main.
            try:
                entries = origin.activity()
            except Exception as exc:
                raise AnalysisError(f"GitHub's activity record of qontinui-dev-notes main could not be read: "
                                    f"UNKNOWN: {exc}") from exc
            history = dev_notes_history(entries, dev_notes_commit, origin.contains)
        if reader is None:
            try:
                reader = R.CoordFindings()
            except R.CoordError as exc:
                raise AnalysisError(f"refused (coord_base): {exc}") from exc
        if inputs is None:
            inputs = default_inputs(artifacts=args.settle_artifacts, mirror=mirror, commit=dev_notes_commit,
                                    activity=entries, contains=None if origin is None else origin.contains,
                                    reader=reader, history=history)
        elif history is not None and inputs.dev_notes_history is None:
            inputs = dataclasses.replace(inputs, dev_notes_history=history)
        cache = load_ledger(args.runs) if args.runs else None
        extra = {"definitions": args.definitions} if args.definitions else {}
        ledger = derive_ledger(mirror=mirror, reader=reader, thresholds=th, cache=cache, now=now, inputs=inputs,
                               **extra)
        pins = json.loads(args.pins.read_text(encoding="utf-8")) if args.pins else None
        result = verdict(ledger, th, snapshots=args.snapshots, g0_instant=args.g0_instant,
                         g2_instant=args.g2_instant, pins=pins, now=now)
    except AnalysisError as exc:
        print(f"replay.verdict: {exc}")
        return 2
    result["script_commit"] = args.script_commit
    result["dev_notes_commit"] = dev_notes_commit
    result["status_line"] = status_line(result, args.closing_registration)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "verdict.json").write_text(json.dumps(result, sort_keys=True, indent=2, default=str) + "\n",
                                           encoding="utf-8")
    (args.out / "verdict.md").write_text(render_md(result), encoding="utf-8")
    print(result["status_line"])
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
