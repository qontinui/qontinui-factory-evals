"""The seal's registrations: their bodies, their checks, and the coord door that holds them.

Every registration the seal names (SEAL.md section 6: definitions, schedule,
freeze, run, retrospective, closing) is a coord finding with topic
`factory-horizon`. This module fixes, for each kind:

- the body: a fixed title line, a blank line, then one fenced ```json block
  holding a JSON object with `"schema": "horizon-registration/1"` and
  `"kind"`, serialized canonically (sorted keys, two-space indent, ASCII), so
  the same registration always has the same bytes and the same
  `body_sha256` (SEAL.md section 2, step 3c; section 7, first bullet);
- `build_<kind>(...) -> (title, body)` and `parse(body) -> dict`;
- `validate_<kind>(reg, context) -> Validation`: the reasons, from SEAL.md
  section 7 and section 2, that void the registration and that can be decided
  from the registrations themselves, the schedule arithmetic of
  `seal.schedule` / `seal.drand`, and what the `Context` supplies. A
  `Validation` is the list of void reasons plus `unchecked`: every check that
  did not run because its input was not supplied (an unfetched round, an
  uncarried log, an absent freeze, GitHub's runs list). An empty void list
  with a non-empty `unchecked` is UNKNOWN, never a pass (`Validation.verdict`).
  Reasons that need an audit's own reads (coord's land records, a re-run of
  the eligibility check, GitHub's live activity record) are not decided here;
- `status_mirror_line(...)`: the one line mirrored to qontinui-dev-notes
  `ledgers/horizon/STATUS.md` (SEAL.md section 2, step 3c), and
  `first_mirror_sha256(...)`, which reads that line as it was FIRST committed
  (SEAL.md section 7: "the file's git history, not the file as it reads now").

`CoordFindings` posts and reads the findings over coord's device-authed HTTP
door (`POST /coord/agent-findings`, `GET /coord/agent-findings?finding_id=`).
`stood_at` decides whether a registration stood at an instant (SEAL.md
section 2, step 3a and section 7): `STOOD`, `SUPERSEDED_BEFORE`,
`CORRECTED_UNPROVEN_BEFORE` (corrected, with no correction shown at or before
the instant; see its docstring) or `UNKNOWN` (a read failed), and `names_closure` collects every registration a
run names, directly or through a freeze (SEAL.md section 7, first bullet).

Size. Coord caps a finding body at 8 KiB for every kind but `dossier`
(qontinui-coord `findings.rs` `FINDING_BODY_MAX_BYTES`). A freeze's whole
settle log, its attestation bundle and the Sigstore trusted root, and a run's
task lists and eligibility-check logs, do not fit. So a body carries each
such artifact as `{"sha256": ..., "path": ...}`: its digest, which the body's
own sha256 then seals, and the path of the published copy (qontinui-dev-notes,
beside `STATUS.md`). A builder refuses a body over the cap rather than let
coord refuse it after the session has committed to its contents.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

SCHEMA = "horizon-registration/1"
TOPIC = "factory-horizon"
# The coord finding kind every registration is posted under. Coord's closed set
# is investigation, caveat, gotcha, status, dossier; a registration is a record
# of state, and `status` keeps the ordinary per-incident TTL, which the by-id
# read ignores (findings.rs `recent`: "It bypasses `expires_at > now()`").
FINDING_KIND = "status"
# qontinui-coord findings.rs FINDING_BODY_MAX_BYTES / FINDING_TITLE_MAX_BYTES.
BODY_MAX_BYTES = 8 * 1024
TITLE_MAX_BYTES = 500

KINDS = ("definitions", "schedule", "freeze", "run", "retrospective", "closing")
ROLES = ("g0", "g1", "g2")
PURPOSES = ("calibration", "interim", "verdict")
# DEFINITIONS.md section 8, "Runs": the arms each purpose executes. A label is
# an arm the run executes; the role is whose freeze it names. The regress arm
# is g0's commit, degraded by replay/regress.py under the run's seed.
PURPOSE_ARMS: dict[str, tuple[tuple[str, str], ...]] = {
    "calibration": (("g0", "g0"), ("g0-noise", "g0"), ("g0-regress", "g0")),
    "interim": (("g0", "g0"), ("g1", "g1"), ("g0-noise", "g0")),
    "verdict": (("g0", "g0"), ("g1", "g1"), ("g2", "g2"), ("g0-noise", "g0")),
}
DEFINITION_FILES = ("DEFINITIONS.md", "THRESHOLDS.toml", "SEAL.md")
STATUS_PATH = "ledgers/horizon/STATUS.md"

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX_SIG = re.compile(r"^[0-9a-f]{192}$")  # a drand signature: 96 bytes
HEX_NIST_OUTPUT = re.compile(r"^[0-9a-f]{128}$")  # a NIST outputValue: 64 bytes
IMAGE_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
MIRROR_LINE = re.compile(
    r"^registration: (?P<kind>[a-z]+) (?P<id>[0-9a-f-]{36}) sha256=(?P<sha>[0-9a-f]{64})$"
)
# The line replay/run.py mirrors to STATUS.md when it opens an execution of a run, BEFORE its first agent
# job (SEAL.md section 2, step 3c; DEFINITIONS.md section 9, condition 4): replay/verdict.py counts them.
EXECUTION_LINE = re.compile(
    r"^execution (?P<registration>[0-9a-f-]{36}) (?P<execution>[0-9a-f]{32}) source=(?P<source>drand|nist)$"
)
BEACON_SOURCES = ("drand", "nist")
HEX32 = re.compile(r"^[0-9a-f]{32}$")
VALIDITY_VERDICTS = ("void", "unknown", "clean")
# What a closing registration records for each `settle` run (SEAL.md section 4).
SETTLE_RUN_KEYS = frozenset({"run_id", "started_at", "mode", "registration", "round", "head_sha", "log",
                             "attestation"})
FENCE_OPEN = "```json\n"
FENCE_CLOSE = "\n```"


class RegistrationError(Exception):
    """A registration body that cannot be built or parsed as this module defines it."""


class CoordError(Exception):
    """A coord read or write whose outcome is not established (UNKNOWN, never 'absent')."""


class MirrorError(Exception):
    """A read or write of qontinui-dev-notes' real remote whose outcome is not established (UNKNOWN)."""


# --- bodies -------------------------------------------------------------------


def body_sha256(body_text: str) -> str:
    """The sha256 of a body's UTF-8 bytes: what STATUS.md mirrors (SEAL.md section 2, step 3c)."""
    return hashlib.sha256(body_text.encode("utf-8")).hexdigest()


def canonical_json(value: Any) -> str:
    """The one serialization every body and every carried list uses."""
    return json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True)


def json_sha256(value: Any) -> str:
    """The sha256 of a value's canonical JSON: how a task list's sha256 is computed."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def title_for(kind: str, role: str | None = None) -> str:
    """The fixed title of a registration; a freeze's names its role."""
    if kind not in KINDS:
        raise RegistrationError(f"unknown registration kind {kind!r}")
    if kind == "freeze":
        if role not in ROLES:
            raise RegistrationError(f"a freeze title needs a role in {ROLES}, not {role!r}")
        return f"{TOPIC} registration: freeze {role}"
    return f"{TOPIC} registration: {kind}"


def render(kind: str, fields: Mapping[str, Any]) -> tuple[str, str]:
    """Serialize one registration: `(title, body)`, the body under BODY_MAX_BYTES.

    Coord trims a posted body (findings.rs `normalize_for_storage`); the body
    built here has no leading or trailing whitespace, so the stored bytes are
    the bytes hashed.
    """
    reg = {"schema": SCHEMA, "kind": kind, **fields}
    title = title_for(kind, reg.get("role") if kind == "freeze" else None)
    body = f"{title}\n\n{FENCE_OPEN}{canonical_json(reg)}{FENCE_CLOSE}"
    if len(body.encode("utf-8")) > BODY_MAX_BYTES:
        raise RegistrationError(
            f"a {kind} body is {len(body.encode('utf-8'))} bytes; coord stores at most "
            f"{BODY_MAX_BYTES}. Carry large artifacts as {{sha256, path}}."
        )
    if len(title.encode("utf-8")) > TITLE_MAX_BYTES:
        raise RegistrationError("title over coord's title cap")
    if body != body.strip():
        raise RegistrationError("a body must carry no leading or trailing whitespace")
    return title, body


def parse(body: str) -> dict:
    """Parse a registration body back to its object, refusing anything not built by `render`.

    The title line must be the kind's fixed title, the JSON block the only
    content after it, and re-rendering the object must give the same bytes, so
    two bodies that parse alike hash alike.
    """
    if "\n\n" not in body:
        raise RegistrationError("a body is a title line, a blank line and a ```json block")
    title, rest = body.split("\n\n", 1)
    if not (rest.startswith(FENCE_OPEN) and rest.endswith(FENCE_CLOSE)):
        raise RegistrationError("the body after the title is not one ```json block")
    try:
        reg = json.loads(rest[len(FENCE_OPEN) : -len(FENCE_CLOSE)])
    except json.JSONDecodeError as e:
        raise RegistrationError(f"the ```json block does not parse: {e}") from e
    if not isinstance(reg, dict):
        raise RegistrationError("the ```json block is not an object")
    if reg.get("schema") != SCHEMA:
        raise RegistrationError(f"schema is {reg.get('schema')!r}, not {SCHEMA!r}")
    kind = reg.get("kind")
    if kind not in KINDS:
        raise RegistrationError(f"unknown registration kind {kind!r}")
    fields = {k: v for k, v in reg.items() if k not in ("schema", "kind")}
    if render(kind, fields) != (title, body):
        raise RegistrationError("the body is not in canonical form (title or serialization differs)")
    return reg


def _uuid(value: str, what: str) -> str:
    try:
        parsed = uuid.UUID(str(value))
    except ValueError as e:
        raise RegistrationError(f"{what} is not a UUID: {value!r}") from e
    if str(parsed) != value:
        raise RegistrationError(f"{what} must be a lowercase hyphenated UUID: {value!r}")
    return value


def _hex(value: str, pattern: re.Pattern, what: str) -> str:
    if not isinstance(value, str) or not pattern.match(value):
        raise RegistrationError(f"{what} is not {pattern.pattern}: {value!r}")
    return value


def _int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RegistrationError(f"{what} must be an integer: {value!r}")
    return value


def _carried(value: Mapping[str, Any], what: str) -> dict:
    """An artifact carried by digest and published path (see the module docstring, 'Size')."""
    if not isinstance(value, Mapping) or set(value) != {"sha256", "path"}:
        raise RegistrationError(f"{what} must be {{'sha256', 'path'}}")
    _hex(value["sha256"], HEX64, f"{what}.sha256")
    if not isinstance(value["path"], str) or not value["path"]:
        raise RegistrationError(f"{what}.path must be a non-empty string")
    return {"sha256": value["sha256"], "path": value["path"]}


def utc(unix: int | float) -> str:
    """An informational UTC rendering of a Unix time (the integer is what counts)."""
    return dt.datetime.fromtimestamp(unix, dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value: str) -> float:
    """A coord or GitHub RFC 3339 timestamp as Unix seconds (fractions kept)."""
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


# --- builders (SEAL.md section 6) -----------------------------------------------


def file_hashes_at(repo: Path, commit: str) -> dict[str, str]:
    """The sha256 of DEFINITIONS.md, THRESHOLDS.toml and SEAL.md as `commit` holds them."""
    out = {}
    for name in DEFINITION_FILES:
        blob = subprocess.run(
            ["git", "-C", str(repo), "show", f"{commit}:{name}"],
            check=True, capture_output=True,
        ).stdout
        out[name] = hashlib.sha256(blob).hexdigest()
    return out


def build_definitions(commit: str, sha256: Mapping[str, str]) -> tuple[str, str]:
    """Definitions: the commit, and the sha256 of the three registered files."""
    _hex(commit, HEX40, "commit")
    if set(sha256) != set(DEFINITION_FILES):
        raise RegistrationError(f"sha256 must name exactly {DEFINITION_FILES}")
    for name, digest in sha256.items():
        _hex(digest, HEX64, f"sha256[{name}]")
    return render("definitions", {"commit": commit, "sha256": dict(sha256)})


def build_schedule(definitions_registration: str, g0_week_start: int,
                   credential_expiry: str, credential_expiry_unix: int) -> tuple[str, str]:
    """Schedule: the definitions id, g0's week start, and the freeze credential's expiry.

    `credential_expiry` is the `github-authentication-token-expiration` value
    as GitHub reported it; `credential_expiry_unix` its parse
    (`seal.settle.parse_token_expiration`).
    """
    _uuid(definitions_registration, "definitions_registration")
    _int(g0_week_start, "g0_week_start")
    _int(credential_expiry_unix, "credential_expiry_unix")
    if not isinstance(credential_expiry, str) or not credential_expiry:
        raise RegistrationError("credential_expiry is the header value GitHub reported")
    return render("schedule", {
        "definitions_registration": definitions_registration,
        "g0_week_start": g0_week_start,
        "g0_week_start_utc": utc(g0_week_start),
        "credential_expiry": credential_expiry,
        "credential_expiry_unix": credential_expiry_unix,
    })


def build_freeze(*, role: str, schedule_registration: str, definitions_registration: str,
                 round_number: int, round_signature: str, instant: int, commit: str,
                 settle_run: Mapping[str, Any], log: Mapping[str, str],
                 failed_runs: Iterable[Mapping[str, Any]], arm_entry: Mapping[str, Any],
                 land: Mapping[str, Any] | None, land_read_at: str,
                 attestation_bundle: Mapping[str, str], trusted_root: Mapping[str, str],
                 evaluator: str | None = None) -> tuple[str, str]:
    """Freeze (one per arm): SEAL.md section 2 step 1 and section 6.

    `settle_run`: the first completed `settle` run in freeze mode for the role
    (`run_id`, `run_attempt`, `head_sha`, `started_at`, `week_start`,
    `html_url`). `failed_runs`: every earlier such run that failed, each with
    `run_id`, `started_at` and `conclusion`. `arm_entry`: the log item that
    gives the arm (`seal.settle.arm_at`), as its time, kind, `before` and
    `after` (a bridged commit: its date, how it was dated, and interval).
    `land`: coord's land for the commit (`pull_request`, `merge_commit`,
    `merged_at`) or None for `none`. `evaluator`: g0 only.
    """
    if role not in ROLES:
        raise RegistrationError(f"role must be one of {ROLES}")
    _uuid(schedule_registration, "schedule_registration")
    _uuid(definitions_registration, "definitions_registration")
    _int(round_number, "round")
    _hex(round_signature, HEX_SIG, "round signature")
    _int(instant, "instant")
    _hex(commit, HEX40, "commit")
    run = dict(settle_run)
    for key in ("run_id", "run_attempt", "head_sha", "started_at", "week_start", "html_url"):
        if key not in run:
            raise RegistrationError(f"settle_run needs {key}")
    _int(run["week_start"], "settle_run.week_start")
    _hex(run["head_sha"], HEX40, "settle_run.head_sha")
    failed = []
    for f in failed_runs:
        if not {"run_id", "started_at", "conclusion"} <= set(f):
            raise RegistrationError("each failed run needs run_id, started_at and conclusion")
        failed.append(dict(f))
    entry = dict(arm_entry)
    if entry.get("type") not in ("entry", "bridged"):
        raise RegistrationError("arm_entry is a settle-log item of type entry or bridged")
    if land is None:
        land_value: Any = "none"
    else:
        if not {"pull_request", "merge_commit", "merged_at"} <= set(land):
            raise RegistrationError("land needs pull_request, merge_commit and merged_at")
        land_value = {k: land[k] for k in ("pull_request", "merge_commit", "merged_at")}
    if (role == "g0") != (evaluator is not None):
        raise RegistrationError("g0's freeze, and only g0's, names the evaluator")
    fields: dict[str, Any] = {
        "role": role,
        "schedule_registration": schedule_registration,
        "definitions_registration": definitions_registration,
        "round": {"number": round_number, "signature": round_signature},
        "instant": instant,
        "instant_utc": utc(instant),
        "commit": commit,
        "settle_run": run,
        "log": _carried(log, "log"),
        "failed_runs": failed,
        "arm_entry": entry,
        "land": land_value,
        "land_read_at": land_read_at,
        "attestation_bundle": _carried(attestation_bundle, "attestation_bundle"),
        "trusted_root": _carried(trusted_root, "trusted_root"),
    }
    if evaluator is not None:
        fields["evaluator"] = _hex(evaluator, HEX40, "evaluator")
    return render("freeze", fields)


def build_run(*, purpose: str, arms: Iterable[Mapping[str, str]], evaluator: str,
              pool_cutoff: int, candidates: Mapping[str, Any], eligible: Mapping[str, Any],
              dropped: Mapping[str, Any], image_digest: str, round_number: int,
              fallback_pulse_time: int) -> tuple[str, str]:
    """Run: SEAL.md section 2 step 3a and section 6.

    `arms`: one `{"label", "freeze_registration"}` per arm the run executes, in
    PURPOSE_ARMS order. `candidates`, `eligible`: `{"sha256", "count", "path"}`
    where sha256 is `replay.eligibility.list_sha256` of the task ids (the
    sorted ids, one per line, newline-terminated). `dropped`: `{"sha256", "count",
    "path"}` of the dropped candidates with every check run's log.
    """
    if purpose not in PURPOSES:
        raise RegistrationError(f"purpose must be one of {PURPOSES}")
    arm_list = []
    for arm in arms:
        if set(arm) != {"label", "freeze_registration"}:
            raise RegistrationError("each arm is {label, freeze_registration}")
        arm_list.append({"label": arm["label"],
                         "freeze_registration": _uuid(arm["freeze_registration"], "freeze_registration")})
    _hex(evaluator, HEX40, "evaluator")
    _int(pool_cutoff, "pool_cutoff")
    lists = {}
    for name, value in (("candidates", candidates), ("eligible", eligible), ("dropped", dropped)):
        if set(value) != {"sha256", "count", "path"}:
            raise RegistrationError(f"{name} is {{sha256, count, path}}")
        _hex(value["sha256"], HEX64, f"{name}.sha256")
        _int(value["count"], f"{name}.count")
        lists[name] = dict(value)
    _hex(image_digest, IMAGE_DIGEST, "image_digest")
    _int(round_number, "round")
    _int(fallback_pulse_time, "fallback_pulse_time")
    return render("run", {
        "purpose": purpose,
        "arms": arm_list,
        "evaluator": evaluator,
        "pool_cutoff": pool_cutoff,
        "pool_cutoff_utc": utc(pool_cutoff),
        **lists,
        "image_digest": image_digest,
        "round": round_number,
        "fallback_pulse_time": fallback_pulse_time,
    })


def build_retrospective(*, prediction_sha256: str, round_number: int,
                        fallback_pulse_time: int) -> tuple[str, str]:
    """Retrospective (S1): the prediction's hash, the round, the fallback pulse time."""
    _hex(prediction_sha256, HEX64, "prediction_sha256")
    _int(round_number, "round")
    _int(fallback_pulse_time, "fallback_pulse_time")
    return render("retrospective", {
        "prediction_sha256": prediction_sha256,
        "round": round_number,
        "fallback_pulse_time": fallback_pulse_time,
    })


def build_closing(*, registration: str, outputs: Mapping[str, str], beacon: Mapping[str, Any],
                  settle_runs: Iterable[Mapping[str, Any]] = (),
                  drand_reads: Iterable[Mapping[str, Any]] = (),
                  validity: Mapping[str, Any] | None = None,
                  execution: str | None = None) -> tuple[str, str]:
    """Closing: SEAL.md section 2 step 6, section 4 and section 6.

    `beacon`: `{"source": "drand", "round", "signature"}` or `{"source":
    "nist", "pulse_index", "output_value", "certificate_id"}`. `settle_runs`:
    every `settle` run GitHub created in the settle window, each with GitHub's
    values VERBATIM (None stays None: a value GitHub's record does not let us
    read is never filled in) and what decides whether it counts (SEAL.md
    section 4): `run_id`, `started_at` (GitHub's `created_at`), `mode`,
    `registration`, `round`, `head_sha`, and `log` and `attestation` (each
    {sha256, path}, or None for a run that cannot count); a `conclusion` may
    ride along. `execution`: the execution id replay/run.py mirrored to
    STATUS.md for the execution this closes (`execution_mirror_line`); a
    run's closing names it, and replay/verdict.py voids one that names
    another. `drand_reads`: every other drand read made
    for the run, each with `time` and `outcome`. `validity`: what the run
    could decide about itself, `{"verdict": "void" | "unknown" | "clean",
    "sha256", "path"}`, the full void and unchecked lists carried by digest
    (`replay/run.py` writes them to `validity.json`), so an `unknown` is in
    the closing itself, never read as a pass.
    """
    _uuid(registration, "registration")
    if not outputs:
        raise RegistrationError("a closing registration names at least one output file")
    for name, digest in outputs.items():
        _hex(digest, HEX64, f"outputs[{name}]")
    b = dict(beacon)
    if b.get("source") == "drand":
        if set(b) != {"source", "round", "signature"}:
            raise RegistrationError("a drand beacon is {source, round, signature}")
        _int(b["round"], "beacon.round")
        _hex(b["signature"], HEX_SIG, "beacon.signature")
    elif b.get("source") == "nist":
        if set(b) != {"source", "pulse_index", "output_value", "certificate_id"}:
            raise RegistrationError("a NIST beacon is {source, pulse_index, output_value, certificate_id}")
        _int(b["pulse_index"], "beacon.pulse_index")
        _hex(b["output_value"], HEX_NIST_OUTPUT, "beacon.output_value")
        _hex(b["certificate_id"], HEX_NIST_OUTPUT, "beacon.certificate_id")
    else:
        raise RegistrationError("beacon.source is drand or nist")
    runs = []
    for r in settle_runs:
        if not SETTLE_RUN_KEYS <= set(r):
            raise RegistrationError(f"each settle run needs {sorted(SETTLE_RUN_KEYS)}")
        if r["round"] is not None:
            _int(r["round"], "settle_runs[].round")
        if r["head_sha"] is not None:
            _hex(r["head_sha"], HEX40, "settle_runs[].head_sha")
        runs.append({**r,
                     "attestation": None if r["attestation"] is None
                     else _carried(r["attestation"], "settle_runs[].attestation"),
                     "log": None if r["log"] is None else _carried(r["log"], "settle_runs[].log")})
    reads = []
    for r in drand_reads:
        if not {"time", "outcome"} <= set(r):
            raise RegistrationError("each drand read needs time and outcome")
        reads.append(dict(r))
    fields: dict[str, Any] = {
        "registration": registration,
        "outputs": dict(outputs),
        "beacon": b,
        "settle_runs": runs,
        "drand_reads": reads,
    }
    if validity is not None:
        if set(validity) != {"verdict", "sha256", "path"} or validity["verdict"] not in VALIDITY_VERDICTS:
            raise RegistrationError(f"validity is {{verdict in {VALIDITY_VERDICTS}, sha256, path}}")
        fields["validity"] = {"verdict": validity["verdict"],
                              **_carried({k: validity[k] for k in ("sha256", "path")}, "validity")}
    if execution is not None:
        fields["execution"] = _hex(execution, HEX32, "execution")
    return render("closing", fields)


# --- validation (SEAL.md section 7) -----------------------------------------------


class Validation(list):
    """A validator's answer: the list of void reasons, plus `unchecked`.

    The list itself holds the SEAL.md section 7 reasons that void the
    registration. `unchecked` names every check that did not run because the
    `Context` did not supply its input (an unfetched round, an uncarried log,
    an absent freeze, GitHub's runs list). So an empty list alone never means
    "pass": `verdict` is `void` when any reason holds, else `unknown` while any
    check is unchecked, else `clean`.
    """

    def __init__(self, void: Iterable[str] = (), unchecked: Iterable[str] = ()):
        super().__init__(void)
        self.unchecked: list[str] = list(unchecked)

    @property
    def verdict(self) -> str:
        if self:
            return "void"
        return "unknown" if self.unchecked else "clean"


@dataclasses.dataclass
class Known:
    """A registration as read from coord: its parsed body, coord's `created_at` (Unix), and,
    when the caller decided it, its `Standing` at the instant that matters to the check."""

    reg: dict
    created_at: float
    standing: "Standing | None" = None


@dataclasses.dataclass
class Context:
    """What a validation may consult besides the registration itself.

    Every field but `created_at` is optional; a check whose input is absent is
    reported in `Validation.unchecked`, never passed.

    `created_at`: coord's `created_at` of the registration being checked (Unix).
    `known`: registrations it names, by finding id, as read from coord (with
    their `Standing` where the caller decided it).
    `logs`: carried artifacts' bytes by sha256, for the checks that read them.
    `files`: for a definitions registration, the three files' sha256 at its commit.
    `evaluator_files`: for g0's freeze, the three files' sha256 at the
    evaluator commit it names (DEFINITIONS.md section 8, "Evaluator").
    `image_digest`: the image the evaluator commit pins (run registrations).
    `rounds`: drand rounds as an audit fetched them (the mirror's JSON, with
    `previous_signature`), by round number, so a round is checked against the
    pinned chain (SEAL.md section 3).
    `freeze_runs`: by role, GitHub's list of the `settle` runs in freeze mode
    for that role that were dispatched from a tag at the evaluator commit, each
    `{"run_id", "started_at", "conclusion"}` (SEAL.md section 4: "a freeze
    names the first such run that completed").
    `nist_pulse`: for a NIST-seeded close, the pulse `seal.nist.select_pulse`
    selects for the round's time, as an audit read it (SEAL.md section 4).
    `settle_runs`: for a NIST-seeded close, GitHub's record of this
    repository's `settle` runs, each as `github_settle_run` normalises the
    runs API's answer: `run_id`, `started_at`, `head_sha`, `conclusion` and
    the dispatch inputs `mode`, `registration` and `round` GitHub recorded
    (None when they cannot be read). The counting runs are built from this
    record, never from the closing's own fields.
    `evaluator`: for a closing of a retrospective, the commit its settle runs
    must have run at (a run registration names its own).
    `params`: SEAL.md's parameters (loaded on first use when None).
    """

    created_at: float
    known: dict[str, Known] = dataclasses.field(default_factory=dict)
    logs: dict[str, bytes] = dataclasses.field(default_factory=dict)
    files: dict[str, str] | None = None
    evaluator_files: dict[str, str] | None = None
    image_digest: str | None = None
    rounds: dict[int, dict] = dataclasses.field(default_factory=dict)
    freeze_runs: dict[str, list[dict]] | None = None
    nist_pulse: dict | None = None
    settle_runs: list[dict] | None = None
    evaluator: str | None = None
    params: dict | None = None

    def p(self) -> dict:
        if self.params is None:
            from seal.params import load_seal_params

            self.params = load_seal_params()
        return self.params


def _check_round(out: Validation, what: str, number: int, signature: str, context: Context) -> None:
    """SEAL.md section 3: a round a registration carries verifies under the pinned chain, or UNKNOWN."""
    from seal import drand
    from seal.errors import SealError

    fetched = context.rounds.get(number)
    if fetched is None:
        out.unchecked.append(f"{what}: round {number} was not fetched, so its signature is not verified "
                             f"(drand.verify_round needs the round in context.rounds)")
        return
    if fetched.get("signature") != signature:
        out.append(f"{what}: its round signature is not the one the pinned chain serves")
        return
    try:
        drand.verify_round(fetched, number, context.p())
    except SealError as e:
        out.append(f"{what}: its round does not verify ({e.reason})")


def _check_definitions_files(out: Validation, what: str, files: Mapping[str, str] | None,
                             definitions_id: str, context: Context, at: str) -> None:
    """The three registered files at `at` hash to the definitions registration's values, or UNKNOWN."""
    defs = context.known.get(definitions_id)
    if files is None or defs is None:
        missing = "the files' sha256 at it" if files is None else f"definitions registration {definitions_id}"
        out.unchecked.append(f"{what}: whether DEFINITIONS.md, THRESHOLDS.toml and SEAL.md at {at} hash to the "
                             f"definitions registration's values is UNKNOWN ({missing} not supplied)")
        return
    if defs.reg.get("kind") != "definitions":
        out.append(f"{what}: definitions_registration does not name a definitions registration")
        return
    if dict(files) != defs.reg["sha256"]:
        differ = sorted(n for n in DEFINITION_FILES if files.get(n) != defs.reg["sha256"].get(n))
        out.append(f"{what}: the files at {at} do not hash to the definitions registration's values: {differ}")


def validate_definitions(reg: dict, context: Context) -> Validation:
    """SEAL.md section 7: the registered files must hash to the definitions registration's values."""
    out = Validation()
    if context.files is None:
        out.unchecked.append(f"definitions: the files at {reg['commit']} were not supplied, so their hashes "
                             "are not checked")
    elif dict(context.files) != reg["sha256"]:
        differ = sorted(n for n in DEFINITION_FILES if context.files.get(n) != reg["sha256"].get(n))
        out.append(f"definitions: files at {reg['commit']} do not hash to the registered values: {differ}")
    return out


def validate_schedule(reg: dict, context: Context) -> Validation:
    """SEAL.md section 2 step 1 and section 4 ("Freeze mode"): the schedule's own void reasons.

    Void when g0's week start is off the `[run]` lattice, less than
    `schedule_notice_seconds` after the schedule's `created_at`, or when the
    recorded credential expiry falls before g2's window closes.
    """
    from seal import schedule

    p = context.p()
    out = Validation()
    start = reg["g0_week_start"]
    if not schedule.is_lattice_point(start, p):
        out.append("schedule: g0's week start is not a [run] lattice point")
        return out
    if not schedule.g0_week_valid(context.created_at, start, p):
        out.append("schedule: g0's week starts less than schedule_notice_seconds after created_at")
    _, g2_close = schedule.role_window("g2", start, p)
    if reg["credential_expiry_unix"] < g2_close:
        out.append(
            f"schedule: the freeze credential expires ({reg['credential_expiry']}) before g2's "
            f"window closes ({utc(g2_close)})"
        )
    defs = context.known.get(reg["definitions_registration"])
    if defs is None:
        out.unchecked.append(f"schedule: definitions registration {reg['definitions_registration']} is not known, "
                             "so its kind is not checked")
    elif defs.reg.get("kind") != "definitions":
        out.append("schedule: definitions_registration does not name a definitions registration")
    return out


def _first_completed(runs: list[dict], window: tuple[int, int]) -> tuple[dict | None, list[dict]]:
    """GitHub's freeze-mode runs for a role, started in its window, ordered by start: the first
    that completed (conclusion `success`) and every run started before it."""
    from seal import schedule

    counting = sorted((r for r in runs if schedule.within(parse_time(r["started_at"]), window)),
                      key=lambda r: (parse_time(r["started_at"]), str(r["run_id"])))
    for i, r in enumerate(counting):
        if r.get("conclusion") == "success":
            return r, counting[:i]
    return None, counting


def validate_freeze(reg: dict, context: Context) -> Validation:
    """DEFINITIONS.md section 8 "Freezes" and SEAL.md section 2 step 1 / section 4: a freeze's void reasons.

    Decided here: posted outside its role's window; a round other than the one
    drawing its role's instant (the first at or after its week's end), or one
    that does not verify under the pinned chain; an instant other than the one
    that round draws; a settle run dispatched with a week start other than the
    schedule's plus the role's offset, started outside the role's window, or at
    a commit other than the evaluator; for g0, an evaluator whose
    DEFINITIONS.md, THRESHOLDS.toml and SEAL.md do not hash to the definitions
    registration's values; a named run that is not the first completed one,
    or an earlier failed one missing from `failed_runs` (from
    `context.freeze_runs`); against the carried log (when its bytes are in
    `context.logs`): bytes that do not hash to the carried sha256, a log that
    is not a completed freeze-mode log for this role and week, a run that did
    not start in the window, was not dispatched from a tag, ran another commit
    or is another run than the one named, and a commit other than the one the
    log gives at the instant; a land `merged_at` after the instant; a schedule
    or definitions id that names another kind or another definitions
    registration; g0's evaluator missing. Each check whose input is absent is
    in `unchecked`. Reviewed, not void: the instant inside a committer-dated
    commit's interval (reported by `freeze_reviews`).
    """
    from seal import schedule

    p = context.p()
    out = Validation()
    role = reg["role"]
    sched = context.known.get(reg["schedule_registration"])
    if sched is None:
        out.unchecked.append(f"freeze: schedule registration {reg['schedule_registration']} is not known, so "
                             "nothing that depends on its week was checked")
        return out
    if sched.reg.get("kind") != "schedule":
        out.append("freeze: schedule_registration does not name a schedule registration")
        return out
    if sched.reg["definitions_registration"] != reg["definitions_registration"]:
        out.append("freeze: its definitions registration is not the schedule's")
    g0 = sched.reg["g0_week_start"]
    if not schedule.is_lattice_point(g0, p):
        out.append("freeze: its schedule's g0 week start is off the lattice (the schedule is void)")
        return out
    week_start, _ = schedule.role_week(role, g0, p)
    window = schedule.role_window(role, g0, p)
    open_, close = window
    if not schedule.within(context.created_at, window):
        out.append(f"freeze: posted at {utc(context.created_at)}, outside {role}'s window "
                   f"[{utc(open_)}, {utc(close)}]")
    if reg["round"]["number"] != schedule.drawing_round(role, g0, p):
        out.append("freeze: its round is not the first round at or after its week's end")
    _check_round(out, "freeze", reg["round"]["number"], reg["round"]["signature"], context)
    expected_instant = schedule.instant(role, g0, bytes.fromhex(reg["round"]["signature"]), p)
    if reg["instant"] != expected_instant:
        out.append(f"freeze: its instant {reg['instant']} is not the one its round draws ({expected_instant})")
    run = reg["settle_run"]
    if run["week_start"] != week_start or week_start != g0 + schedule.role_offset(role, p):
        out.append("freeze: its settle run's week start is not the schedule's plus the role's offset")
    try:
        started = parse_time(str(run["started_at"]))
    except ValueError:
        out.append(f"freeze: its settle run's started_at {run['started_at']!r} is not a time")
    else:
        if not schedule.within(started, window):
            out.append(f"freeze: its settle run started at {run['started_at']}, outside {role}'s window "
                       f"[{utc(open_)}, {utc(close)}]")
    if role == "g0":
        if "evaluator" not in reg:
            out.append("freeze: g0's freeze names no evaluator")
        else:
            if run["head_sha"] != reg["evaluator"]:
                out.append("freeze: its settle run did not run at the evaluator commit")
            _check_definitions_files(out, "freeze", context.evaluator_files, reg["definitions_registration"],
                                     context, f"the evaluator {reg['evaluator']}")
    else:
        g0_freeze, why = _standing_freeze_for(context, reg["schedule_registration"], "g0")
        if g0_freeze is None:
            out.unchecked.append(f"freeze: the evaluator its settle run ran at is not checked: {why}")
        elif run["head_sha"] != g0_freeze.reg.get("evaluator"):
            out.append("freeze: its settle run did not run at the evaluator commit g0's freeze names")
    runs = None if context.freeze_runs is None else context.freeze_runs.get(role)
    if runs is None:
        out.unchecked.append(f"freeze: whether settle run {run['run_id']} is the first completed run in freeze mode "
                             f"for {role}, and failed_runs every earlier one, needs GitHub's runs list "
                             "(context.freeze_runs)")
    else:
        first, earlier = _first_completed(runs, window)
        if first is None:
            out.append(f"freeze: GitHub lists no completed run in freeze mode for {role} in its window")
        elif str(first["run_id"]) != str(run["run_id"]):
            out.append(f"freeze: it names settle run {run['run_id']}, not the first completed one ({first['run_id']})")
        else:
            recorded = {str(f["run_id"]) for f in reg["failed_runs"]}
            missing = [str(r["run_id"]) for r in earlier if str(r["run_id"]) not in recorded]
            if missing:
                out.append(f"freeze: failed_runs omits earlier runs in freeze mode for {role}: {missing}")
    land = reg["land"]
    if isinstance(land, dict) and land.get("merged_at") is not None:
        if parse_time(land["merged_at"]) > reg["instant"]:
            out.append("freeze: coord serves its commit's land merged_at after the instant")
    log_bytes = context.logs.get(reg["log"]["sha256"])
    if log_bytes is None:
        out.unchecked.append(f"freeze: the carried log {reg['log']['sha256']} was not supplied, so its run, window, "
                             "tag, commit and arm are not checked")
    elif hashlib.sha256(log_bytes).hexdigest() != reg["log"]["sha256"]:
        out.append("freeze: the carried log does not hash to its registered sha256")
    else:
        _check_freeze_log(out, reg, json.loads(log_bytes), role, week_start)
    return out


def _check_freeze_log(out: Validation, reg: dict, log: dict, role: str, week_start: int) -> None:
    """SEAL.md section 4: the carried log is the named run's, read in the window from a tag at the evaluator."""
    from seal.settle import arm_at

    run = reg["settle_run"]
    if log.get("mode") != "freeze" or not log.get("ok"):
        out.append("freeze: the carried log is not a completed freeze-mode log")
        return
    if log.get("role") != role or log.get("week_start") != week_start:
        out.append("freeze: the carried log is for another role or week")
        return
    if log.get("in_window") is not True:
        out.append("freeze: the carried log's run did not start in its role's freeze window")
    github = log.get("github") or {}
    ref = github.get("github_ref") or ""
    if not ref.startswith("refs/tags/"):
        out.append(f"freeze: the carried log's run was dispatched from {ref or 'no ref'}, not a tag")
    if github.get("github_sha") != run["head_sha"]:
        out.append(f"freeze: the carried log's run ran {github.get('github_sha')}, not settle_run.head_sha "
                   f"{run['head_sha']}")
    if str(github.get("github_run_id")) != str(run["run_id"]):
        out.append(f"freeze: the carried log is run {github.get('github_run_id')}'s, not settle run {run['run_id']}'s")
    arm = arm_at(log, reg["instant"])
    if arm["commit"] != reg["commit"]:
        out.append(f"freeze: the log gives {arm['commit']} at the instant, not {reg['commit']}")


def freeze_reviews(reg: dict, log: dict) -> list[str]:
    """SEAL.md section 7: the freeze's review cases its own log decides (never void reasons)."""
    from seal.settle import arm_at

    arm = arm_at(log, reg["instant"])
    if arm["reviewed"]:
        lo, hi = arm["reviewed_interval"]
        return [f"freeze: the instant falls inside the interval [{utc(lo)}, {utc(hi)}] of a "
                f"bridged commit dated by its committer date"]
    return []


def _standing_freeze_for(context: Context, schedule_id: str, role: str) -> tuple[Known | None, str]:
    """The ONE freeze of `role` under `schedule_id` that stood, or (None, why it cannot be named).

    Only a freeze whose `Known.standing` is STOOD counts: a superseded freeze,
    or one whose standing was not decided, is not the role's freeze. More than
    one standing freeze for a role is ambiguous, so none is chosen.
    """
    candidates = [k for k in context.known.values()
                  if k.reg.get("kind") == "freeze" and k.reg.get("role") == role
                  and k.reg.get("schedule_registration") == schedule_id]
    stood = [k for k in candidates if k.standing is not None and k.standing.state is StandingState.STOOD]
    if len(stood) == 1:
        return stood[0], ""
    if len(stood) > 1:
        return None, f"{len(stood)} {role} freezes under schedule {schedule_id} stood, so none is the role's freeze"
    if candidates:
        return None, (f"{len(candidates)} {role} freeze(s) under schedule {schedule_id} are known, none of them "
                      "known to have stood")
    return None, f"no {role} freeze under schedule {schedule_id} is known"


def validate_run(reg: dict, context: Context) -> Validation:
    """SEAL.md section 2 step 3a and section 7: a run registration's void reasons.

    Decided here: arms other than DEFINITIONS.md section 8 lists for the
    purpose, or a freeze naming another role or another definitions
    registration; an evaluator other than g0's freeze names; a named round
    before the earliest for its `created_at` (SEAL.md section 3); a fallback
    pulse time other than the round's time (section 4); a pool cutoff off the
    `[run]` lattice or not after the newest arm's window closed; a check image
    other than the one the evaluator pins (`context.image_digest`; unchecked
    without it). A freeze or schedule not in `context.known` is unchecked. The
    cutoff's pool size, the candidate list's recomputation and the eligibility
    re-runs are an audit's, not decided here.
    """
    from seal import drand, schedule

    p = context.p()
    out = Validation()
    expected = PURPOSE_ARMS[reg["purpose"]]
    labels = tuple(a["label"] for a in reg["arms"])
    if labels != tuple(label for label, _ in expected):
        out.append(f"run: arms {labels} are not the ones a {reg['purpose']} run executes")
    freezes: dict[str, Known] = {}
    for arm, (_, role) in zip(reg["arms"], expected):
        known = context.known.get(arm["freeze_registration"])
        if known is None:
            out.unchecked.append(f"run: freeze {arm['freeze_registration']} is not known, so arm {arm['label']} "
                                 "is not checked")
            continue
        if known.reg.get("kind") != "freeze" or known.reg.get("role") != role:
            out.append(f"run: arm {arm['label']} names a registration that is not {role}'s freeze")
            continue
        freezes[arm["label"]] = known
    roots = {k.reg["definitions_registration"] for k in freezes.values()}
    if len(roots) > 1:
        out.append("run: its freezes name different definitions registrations")
    ids = {a["label"]: a["freeze_registration"] for a in reg["arms"]}
    for label in ("g0-noise", "g0-regress"):
        if label in ids and "g0" in ids and ids[label] != ids["g0"]:
            out.append(f"run: arm {label} names another freeze than g0's")
    g0f = freezes.get("g0")
    if g0f is not None and g0f.reg.get("evaluator") != reg["evaluator"]:
        out.append("run: its evaluator is not the commit g0's freeze names")
    if reg["round"] < drand.earliest_round(context.created_at, p):
        out.append("run: its named round is earlier than the earliest round for its created_at")
    if reg["fallback_pulse_time"] != drand.round_time(reg["round"], p):
        out.append("run: its fallback pulse time is not its round's time")
    if not schedule.is_lattice_point(reg["pool_cutoff"], p):
        out.append("run: its pool cutoff is not a [run] lattice point")
    if freezes:
        sched_ids = {k.reg["schedule_registration"] for k in freezes.values()}
        closes = []
        for sid in sched_ids:
            sched = context.known.get(sid)
            if sched is None:
                out.unchecked.append(f"run: schedule {sid} is not known, so its arms' windows are not checked")
                continue
            if not schedule.is_lattice_point(sched.reg["g0_week_start"], p):
                out.append(f"run: schedule {sid} names an off-lattice week start (void)")
                continue
            for k in freezes.values():
                if k.reg["schedule_registration"] == sid:
                    closes.append(schedule.role_window(k.reg["role"], sched.reg["g0_week_start"], p)[1])
        if closes and reg["pool_cutoff"] <= max(closes):
            out.append("run: its pool cutoff is not after the newest arm's window closed")
    if context.created_at < reg["pool_cutoff"]:
        out.append("run: registered before its pool cutoff")
    if context.image_digest is None:
        out.unchecked.append("run: the image the evaluator commit pins was not supplied, so the check image is "
                             "not compared")
    elif reg["image_digest"] != context.image_digest:
        out.append("run: its check ran in an image other than the one the evaluator commit pins")
    return out


def validate_retrospective(reg: dict, context: Context) -> Validation:
    """SEAL.md sections 3 and 4: the round is not before the earliest, the fallback time is its time."""
    from seal import drand

    p = context.p()
    out = Validation()
    if reg["round"] < drand.earliest_round(context.created_at, p):
        out.append("retrospective: its named round is earlier than the earliest round for its created_at")
    if reg["fallback_pulse_time"] != drand.round_time(reg["round"], p):
        out.append("retrospective: its fallback pulse time is not its round's time")
    return out


SETTLE_RUN_COMPARED = ("mode", "registration", "round", "head_sha", "started_at", "conclusion")


def settle_run_differences(named: Mapping[str, Any], github: Mapping[str, Any]) -> list[str]:
    """The fields in which a closing's record of a settle run differs from GitHub's record of it.

    `started_at` is compared as a time; `conclusion` only when the closing records one. A value GitHub's
    record does not give (None) must be None in the closing too: the closing carries GitHub's values
    verbatim.
    """
    out = []
    for key in SETTLE_RUN_COMPARED:
        if key == "conclusion" and "conclusion" not in named:
            continue
        mine, theirs = named.get(key), github.get(key)
        if mine is None or theirs is None:
            same = mine is None and theirs is None
        elif key == "started_at":
            try:
                same = theirs is not None and parse_time(str(mine)) == parse_time(str(theirs))
            except ValueError:
                same = False
        elif key == "round":
            same = theirs is not None and str(mine) == str(theirs)
        else:
            same = mine == theirs
        if not same:
            out.append(f"{key} {mine!r} (GitHub: {theirs!r})")
    return out


def counting_settle_runs(github_runs: Iterable[Mapping[str, Any]], registration: str, round_number: int,
                         evaluator: str | None, window: tuple[int, int],
                         attempt_unknown: list | None = None) -> tuple[list[dict], list[dict]]:
    """SEAL.md section 4, from GitHub's record alone: `(counting runs ordered by GitHub's created_at, in-window
    runs at the evaluator whose dispatch inputs GitHub's record does not let us read)`. An in-window run at
    the evaluator whose `run_attempt` GitHub's record serves as null is neither: whether it is a first
    attempt is UNKNOWN, so it goes to `attempt_unknown` (when given), never to the unreadable runs that void.

    The commit is checked FIRST: a run GitHub recorded at another commit than the evaluator cannot count,
    whatever its inputs, so it is set aside before they are read and never makes a decision UNKNOWN. A run
    counts when GitHub recorded it dispatched in settle mode with this registration and round, at the
    evaluator commit (when one is known), created in the window (`started_at` is GitHub's `created_at`, the
    dispatch time a re-run does not move; `github_settle_run`), and as its FIRST attempt (`run_attempt` 1:
    `seal.settle.github_settle_runs` reads a re-run run's attempt 1, so a re-run attempt is ignored).
    """
    from seal import schedule

    counting, unreadable = [], []
    for r in github_runs:
        if evaluator is not None and r.get("head_sha") != evaluator:
            continue
        try:
            started = parse_time(str(r["started_at"]))
        except (KeyError, ValueError):
            unreadable.append(dict(r))
            continue
        if not schedule.within(started, window):
            continue
        if "run_attempt" in r and r.get("run_attempt") is None:
            if attempt_unknown is not None:
                attempt_unknown.append(dict(r))
            continue
        if r.get("mode") is None or r.get("run_attempt", 1) != 1:
            unreadable.append(dict(r))
            continue
        if (r["mode"] == "settle" and r.get("registration") == registration
                and str(r.get("round")) == str(round_number)):
            counting.append(dict(r))
    counting.sort(key=lambda r: (parse_time(str(r["started_at"])), str(r["run_id"])))
    return counting, unreadable


def _blocking(counting: list[dict], unreadable: list[dict]) -> list[str]:
    """The unreadable runs that could have come before the first counting run (so which run decides is not
    known): created no later than it, or with no readable creation time."""
    first_time = parse_time(str(counting[0]["started_at"])) if counting else None
    out = []
    for r in unreadable:
        try:
            t = parse_time(str(r["started_at"]))
        except (KeyError, ValueError):
            out.append(str(r.get("run_id")))
            continue
        if first_time is None or t <= first_time:
            out.append(str(r.get("run_id")))
    return out


def settle_log_problem(log: Any, registration: str, round_number: int, run: Mapping[str, Any]) -> str | None:
    """Why a settle log is not `run`'s settling read of this registration's round from a tag, as attempt 1
    of that run (SEAL.md section 4), or None when it is."""
    if not isinstance(log, dict):
        return "it is not a JSON object"
    gh = log.get("github") or {}
    if not isinstance(gh, dict):
        return "it records no GitHub context"
    if log.get("mode") != "settle" or log.get("registration") != registration or log.get("round") != round_number:
        return "it is not a settle-mode read of this registration's round"
    if str(gh.get("github_run_id")) != str(run["run_id"]) or gh.get("github_sha") != run.get("head_sha"):
        return "it was written by another run or at another commit"
    if str(gh.get("github_run_attempt")) != "1":
        return f"it was written by attempt {gh.get('github_run_attempt')!r} of the run, not attempt 1"
    if not str(gh.get("github_ref") or "").startswith("refs/tags/"):
        return "it was not dispatched from a tag"
    return None


def settle_decision(registration: str, round_number: int, evaluator: str | None, *,
                    github_runs: Iterable[Mapping[str, Any]] | None,
                    attested_log: Callable[[Mapping[str, Any]], bytes | None], p: dict | None = None) -> dict:
    """SEAL.md section 4, the settling read of a NIST-seeded run, from GitHub's record alone.

    `github_runs`: GitHub's list of this repository's settle runs (`github_settle_run` form, each run's
    attempt 1), None when it could not be read. `attested_log(run)`: the first counting run's log bytes,
    returned only when their GitHub artifact attestation verified for that run's attempt 1 at the evaluator
    (None otherwise). Returns `{"state", "why", ...}`:

    - `read`: the first counting run ended `success` and its attested log is that run's read; carries
      `run_id`, `log_sha256` and `any_verifies` (a mirror served the round so that it verifies: the NIST
      outputs decide nothing, and the run is run again on the drand seed);
    - `no_settling_read`: no counting run, or the first ended other than `success`: the NIST-seeded run is
      VOID (SEAL.md section 7);
    - `void`: a run GitHub recorded at the evaluator, in the window and no later than the first counting
      run, whose dispatch inputs cannot be read (its title does not parse): which run decides cannot be
      shown, and a session could dispatch such a run, so the close is void, never UNKNOWN;
    - `unknown`: GitHub's list, the first run's conclusion or its attested log could not be read, or the
      log is not that run's read. Never read as `no_settling_read`.
    """
    from seal import schedule
    from seal.params import load_seal_params

    p = p or load_seal_params()
    window = schedule.settle_window(round_number, p)
    base = {"registration": registration, "round": round_number, "window": list(window)}
    if github_runs is None:
        return {**base, "state": "unknown", "why": "GitHub's record of the settle runs was not read"}
    runs = list(github_runs)
    attempt_unknown: list[dict] = []
    counting, unreadable = counting_settle_runs(runs, registration, round_number, evaluator, window,
                                                attempt_unknown)
    blocking = _blocking(counting, unreadable)
    pending = _blocking(counting, attempt_unknown)
    if pending and not blocking:
        return {**base, "state": "unknown",
                "why": f"GitHub's record serves no run_attempt for settle run(s) {pending} at the evaluator, created "
                       "in the window no later than any counting run, so which run decides is UNKNOWN"}
    if blocking:
        return {**base, "state": "void",
                "why": f"run(s) {blocking} at the evaluator, created in the window no later than any counting run, "
                       "have dispatch inputs GitHub's record does not let us read, so which run decides cannot be "
                       "shown"}
    if not counting:
        return {**base, "state": "no_settling_read", "why": "no counting settle run started in the window"}
    first = counting[0]
    base["run_id"] = first["run_id"]
    if first.get("conclusion") is None:
        return {**base, "state": "unknown", "why": f"run {first['run_id']} has no conclusion yet"}
    if first["conclusion"] != "success":
        return {**base, "state": "no_settling_read", "why": f"run {first['run_id']} ended {first['conclusion']}"}
    data = attested_log(first)
    if data is None:
        return {**base, "state": "unknown", "why": f"run {first['run_id']}'s attested log was not read"}
    try:
        log = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {**base, "state": "unknown", "why": f"run {first['run_id']}'s log is not JSON"}
    problem = settle_log_problem(log, registration, round_number, first)
    if problem is not None or not isinstance(log.get("any_verifies"), bool):
        return {**base, "state": "unknown",
                "why": f"run {first['run_id']}'s log is not that run's settle read: {problem or 'no any_verifies'}"}
    return {**base, "state": "read", "log_sha256": hashlib.sha256(data).hexdigest(),
            "any_verifies": log["any_verifies"], "why": "the first counting settle run's attested log"}


def validate_closing(reg: dict, context: Context) -> Validation:
    """SEAL.md sections 3, 4 and 7: a closing registration's void reasons for its run.

    Decided here: the registration it closes is not a run or retrospective
    (unchecked when not in `context.known`). A drand beacon: another round
    than the registration names, or a round that does not verify under the
    pinned chain (unchecked without the round in `context.rounds`). A NIST
    beacon: a close posted before the settle window closed; a pulse other than
    the one section 4 selects (`context.nist_pulse`, else unchecked); no drand
    read recorded as failing `fallback_wait_seconds` after the round's time;
    and the settling read, decided from the FIRST counting run alone.

    The counting runs are built from GITHUB'S record (`context.settle_runs`,
    `github_settle_run`), never from the closing's own fields: a settle run
    counts when GitHub recorded it dispatched in settle mode with this
    registration and round, at the evaluator commit, and started in the
    window, ordered by start (`counting_settle_runs`). Without GitHub's record
    nothing about the settling read is decided (unchecked). Against it, the
    closing is void when it names a run GitHub does not list, records a run
    whose mode, registration, round, commit, start or conclusion differ from
    GitHub's, or omits any run GitHub started in the window (so a counting run
    left out voids it). A run GitHub recorded at another commit than the
    evaluator is set aside before its inputs are read. An in-window run at the
    evaluator whose inputs GitHub's record does not let us read (its title does
    not parse), created no later than the first counting run, VOIDS the close:
    which run decides cannot be shown, and a session could dispatch such a run.
    With no counting run, the run has no settling read.
    GitHub's conclusion of the first decides whether it ended; its carried log
    (`context.logs`, else unchecked) must be that run's read, and when it
    logged a mirror serving the round so that it verifies (`any_verifies`),
    the NIST outputs decide nothing and the run must be run again on the drand
    seed. No close `replay.run_close_weeks` weeks after the round is an
    absence, decided by whoever reads at that time.
    """
    from seal import schedule

    p = context.p()
    out = Validation()
    target = context.known.get(reg["registration"])
    if target is None:
        out.unchecked.append(f"closing: registration {reg['registration']} is not known, so nothing that depends "
                             "on it was checked")
        return out
    if target.reg.get("kind") not in ("run", "retrospective"):
        out.append("closing: it does not close a run or retrospective registration")
        return out
    beacon = reg["beacon"]
    if beacon["source"] == "drand":
        if beacon["round"] != target.reg["round"]:
            out.append("closing: its drand beacon is not the registration's round")
        _check_round(out, "closing", beacon["round"], beacon["signature"], context)
        return out
    round_number = target.reg["round"]
    window = schedule.settle_window(round_number, p)
    open_, close = window
    if context.created_at < close:
        out.append("closing: a NIST-seeded close posted before the settle window closed")
    if context.nist_pulse is None:
        out.unchecked.append(f"closing: the pulse section 4 selects for round {round_number}'s time was not "
                             "supplied, so pulse index and outputValue are not checked")
    else:
        selected = context.nist_pulse
        if int(selected.get("pulseIndex", -1)) != beacon["pulse_index"]:
            out.append(f"closing: it used pulse {beacon['pulse_index']}, not the one section 4 selects "
                       f"({selected.get('pulseIndex')})")
        elif str(selected.get("outputValue", "")).lower() != beacon["output_value"]:
            out.append("closing: its outputValue is not the selected pulse's")
    allowed_from = schedule.fallback_allowed_from(round_number, p)
    failing = [r for r in reg["drand_reads"]
               if r.get("outcome") != "verified" and parse_time(str(r["time"])) >= allowed_from]
    if not failing:
        out.append(f"closing: no drand read recorded as failing at or after {utc(allowed_from)}, "
                   "fallback_wait_seconds after the round's time, so the NIST fallback did not count")
    evaluator = target.reg.get("evaluator") or context.evaluator
    if evaluator is None:
        out.unchecked.append("closing: no evaluator is known for a retrospective close, so its settle runs' commit "
                             "is not checked (context.evaluator)")
    if context.settle_runs is None:
        out.unchecked.append("closing: the counting settle runs are built from GitHub's record of this "
                             "repository's settle runs (context.settle_runs), which was not supplied, so the "
                             "settling read and whether the closing names GitHub's runs truly are UNKNOWN")
        return out
    github = {str(r["run_id"]): r for r in context.settle_runs}
    named = {str(r["run_id"]): r for r in reg["settle_runs"]}
    for run_id, r in sorted(named.items()):
        g = github.get(run_id)
        if g is None:
            out.append(f"closing: it names settle run {run_id}, which GitHub's record does not list")
            continue
        differ = settle_run_differences(r, g)
        if differ:
            out.append(f"closing: settle run {run_id} as the closing records it differs from GitHub's record: "
                       + "; ".join(differ))
    omitted = []
    for run_id, g in sorted(github.items()):
        try:
            started = parse_time(str(g["started_at"]))
        except (KeyError, ValueError):
            continue
        if schedule.within(started, window) and run_id not in named:
            omitted.append(run_id)
    if omitted:
        out.append(f"closing: settle_runs omits runs GitHub started in the window: {omitted}")
    attempt_unknown: list[dict] = []
    counting, unreadable = counting_settle_runs(context.settle_runs, reg["registration"], round_number,
                                                evaluator, window, attempt_unknown)
    blocking = _blocking(counting, unreadable)
    pending = _blocking(counting, attempt_unknown)
    if pending and not blocking:
        out.unchecked.append(f"closing: GitHub's record serves no run_attempt for settle run(s) {pending} at the "
                             "evaluator, created in the window no later than any counting run, so which run decides "
                             "is UNKNOWN")
        return out
    if blocking:
        out.append(f"closing: GitHub's record does not let the dispatch inputs of settle run(s) {blocking} at the "
                   "evaluator be read, and they were created in the window no later than any counting run, so which "
                   "run decides cannot be shown (SEAL.md section 4)")
        return out
    if not counting:
        out.append("closing: a NIST-seeded run with no counting settle run started in the window (GitHub's record)")
        return out
    first = counting[0]
    if first.get("conclusion") is None:
        out.unchecked.append(f"closing: GitHub records no conclusion for the first counting settle run "
                             f"{first['run_id']} (still in progress), so the settling read is UNKNOWN")
        return out
    if first["conclusion"] != "success":
        out.append(f"closing: the first counting settle run {first['run_id']} ended {first['conclusion']} "
                   "(GitHub's record), so the run has no settling read")
        return out
    carried = named.get(str(first["run_id"]))
    if carried is None:  # omitted from the closing: already void above
        return out
    if carried.get("log") is None:
        out.append(f"closing: it carries no log for the first counting settle run {first['run_id']}")
        return out
    log_bytes = context.logs.get(carried["log"]["sha256"])
    if log_bytes is None:
        out.unchecked.append(f"closing: the first counting settle run {first['run_id']}'s log was not supplied, so "
                             "whether the NIST outputs count is UNKNOWN")
        return out
    if hashlib.sha256(log_bytes).hexdigest() != carried["log"]["sha256"]:
        out.append(f"closing: settle run {first['run_id']}'s carried log does not hash to its recorded sha256")
        return out
    try:
        log = json.loads(log_bytes)
    except json.JSONDecodeError:
        out.append(f"closing: settle run {first['run_id']}'s carried log is not JSON")
        return out
    problem = settle_log_problem(log, reg["registration"], round_number, first)
    if problem is not None:
        out.append(f"closing: settle run {first['run_id']}'s carried log is not that run's settling read of "
                   f"this registration's round from a tag: {problem}")
        return out
    if log.get("any_verifies") is True:
        out.append(f"closing: the first counting settle run {first['run_id']} logged the drand round verifying, "
                   "so the NIST-seeded outputs decide nothing and the run must be run again on the drand seed")
    elif log.get("any_verifies") is not False:
        out.unchecked.append(f"closing: settle run {first['run_id']}'s log records no any_verifies")
    return out


VALIDATORS: dict[str, Callable[[dict, Context], Validation]] = {
    "definitions": validate_definitions,
    "schedule": validate_schedule,
    "freeze": validate_freeze,
    "run": validate_run,
    "retrospective": validate_retrospective,
    "closing": validate_closing,
}


def validate(reg: dict, context: Context) -> Validation:
    """Dispatch to the kind's validator."""
    return VALIDATORS[reg["kind"]](reg, context)


# --- the STATUS.md mirror (SEAL.md section 2, step 3c) -------------------------------


def status_mirror_line(kind: str, finding_id: str, sha256: str) -> str:
    """The one STATUS.md line that mirrors a registration with its body's sha256."""
    if kind not in KINDS:
        raise RegistrationError(f"unknown registration kind {kind!r}")
    _uuid(finding_id, "finding_id")
    _hex(sha256, HEX64, "sha256")
    return f"registration: {kind} {finding_id} sha256={sha256}"


def parse_mirror_line(line: str) -> dict | None:
    """A STATUS.md mirror line as {kind, id, sha256}, or None for any other line."""
    m = MIRROR_LINE.match(line.strip())
    if m is None or m["kind"] not in KINDS:
        return None
    return {"kind": m["kind"], "id": m["id"], "sha256": m["sha"]}


def execution_mirror_line(registration: str, execution: str, source: str) -> str:
    """The STATUS.md line replay/run.py commits when it opens an execution of `registration` on the
    `source` beacon, before its first agent job (`EXECUTION_LINE`)."""
    _uuid(registration, "registration")
    _hex(execution, HEX32, "execution")
    if source not in BEACON_SOURCES:
        raise RegistrationError(f"source is one of {BEACON_SOURCES}, not {source!r}")
    return f"execution {registration} {execution} source={source}"


def parse_execution_line(line: str) -> dict | None:
    """An execution mirror line as {registration, execution, source}, or None for any other line."""
    m = EXECUTION_LINE.match(line.strip())
    if m is None:
        return None
    return {"registration": m["registration"], "execution": m["execution"], "source": m["source"]}


def first_mirror_sha256(repo: Path, finding_id: str, ref: str = "origin/main",
                        path: str = STATUS_PATH) -> str | None:
    """The sha256 a finding's mirror line carried in the FIRST commit of `path` that held one.

    SEAL.md section 7: a registration is compared with its mirror line "as that
    line was first committed (the file's git history, not the file as it reads
    now)". Walks `path`'s history at `ref` oldest first. None when no commit
    ever held a line for the id (the registration was never mirrored).
    """
    commits = subprocess.run(
        ["git", "-C", str(repo), "log", "--reverse", "--format=%H", ref, "--", path],
        check=True, capture_output=True, text=True,
    ).stdout.split()
    for commit in commits:
        shown = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{path}"],
                               capture_output=True, text=True)
        if shown.returncode != 0:
            continue  # the commit deleted the file
        for line in shown.stdout.splitlines():
            parsed = parse_mirror_line(line)
            if parsed is not None and parsed["id"] == finding_id:
                return parsed["sha256"]
    return None


REGISTRATIONS_DIR = "ledgers/horizon/registrations"


def registration_body_path(finding_id: str) -> str:
    """Where the mirror publishes a registration's body beside STATUS.md (`mirror_files`)."""
    return f"{REGISTRATIONS_DIR}/{_uuid(finding_id, 'finding_id')}.md"


def mirror_files(kind: str, finding_id: str, title: str, body: str) -> dict[str, str]:
    """What SEAL.md section 2 step 3c publishes in qontinui-dev-notes for one registration.

    `{STATUS_PATH: <the line to append>, registration_body_path(id): <the body, byte for byte>}`.
    The body is published with the line, so a registration coord later serves by id as an empty page
    (superseded) is still readable, from the body file at the EARLIEST commit in the repository's history that
    verifies against the sha256 the STATUS.md line carried when first committed (`DevNotesMirror.body`).
    """
    reg = parse(body)
    if reg["kind"] != kind:
        raise RegistrationError(f"the body is a {reg['kind']} registration, not a {kind}")
    if body.split("\n", 1)[0] != title:
        raise RegistrationError("the title is not the body's title line")
    return {STATUS_PATH: status_mirror_line(kind, finding_id, body_sha256(body)),
            registration_body_path(finding_id): body}


class DevNotesMirror:
    """The STATUS.md mirror and the published bodies, read from qontinui-dev-notes' git HISTORY at `ref`.

    `first(id)`: the mirror line for `id` as FIRST committed (`{"kind", "sha256", "commit"}`), or None.
    `ids(kind)`: every mirrored id whose LINE names `kind`, in first-commit order (`ids()` every one; the
    kind a line names is a label, and replay/verdict.py enumerates by the parsed body's kind).
    `executions(registration)`: every execution line (`execution_mirror_line`) committed for it, each
    distinct line once, in first-commit order, with the commit that first carried it.
    `body(id)`: the body file (`registration_body_path`) at the EARLIEST commit of its history whose content
    verifies against the sha256 the first-committed line carries (a first commit with other bytes, a later
    correction of it, or a later rewrite changes nothing: the earliest verifying content is the body); else
    None, with why in `notes`. `body_commit(id)`: that commit. Nothing is read from the working tree, so a
    later edit of either file changes nothing (SEAL.md section 7, first bullet). `ref` is read as given:
    replay/run.py and replay/verdict.py pass the sha `git ls-remote` gave for the real remote's main
    (`resolve_remote_main`), never a local ref.
    """

    def __init__(self, repo: Path, ref: str = "origin/main", status_path: str = STATUS_PATH):
        self.repo = Path(repo)
        self.ref = ref
        self.status_path = status_path
        self.notes: list[str] = []
        self._lines: dict[str, dict] | None = None
        self._order: list[str] = []
        self._executions: list[dict] = []
        self._body_commits: dict[str, str] = {}

    def _git(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, check=check)

    def _history(self) -> dict[str, dict]:
        if self._lines is None:
            lines: dict[str, dict] = {}
            seen_exec: set[tuple[str, str, str]] = set()
            commits = self._git("log", "--reverse", "--format=%H", self.ref, "--",
                                self.status_path).stdout.decode().split()
            for commit in commits:
                shown = self._git("show", f"{commit}:{self.status_path}", check=False)
                if shown.returncode != 0:
                    continue
                for line in shown.stdout.decode("utf-8", "replace").splitlines():
                    parsed = parse_mirror_line(line)
                    if parsed is not None and parsed["id"] not in lines:
                        lines[parsed["id"]] = {"kind": parsed["kind"], "sha256": parsed["sha256"],
                                               "commit": commit}
                        self._order.append(parsed["id"])
                        continue
                    ex = parse_execution_line(line)
                    if ex is not None:
                        key = (ex["registration"], ex["execution"], ex["source"])
                        if key not in seen_exec:
                            seen_exec.add(key)
                            self._executions.append({**ex, "commit": commit})
            self._lines = lines
        return self._lines

    def first(self, finding_id: str) -> dict | None:
        return self._history().get(finding_id)

    def committed_at(self, finding_id: str) -> float | None:
        """The committer time of the commit that first carried `finding_id`'s mirror line, or None."""
        line = self.first(finding_id)
        if line is None:
            return None
        shown = self._git("show", "-s", "--format=%ct", line["commit"], check=False)
        try:
            return float(shown.stdout.decode().strip())
        except ValueError:
            return None

    def sha256(self, finding_id: str) -> str | None:
        line = self.first(finding_id)
        return None if line is None else line["sha256"]

    def ids(self, kind: str | None = None) -> list[str]:
        lines = self._history()
        return [i for i in self._order if kind is None or lines[i]["kind"] == kind]

    def executions(self, registration: str) -> list[dict]:
        self._history()
        return [dict(e) for e in self._executions if e["registration"] == registration]

    def all_executions(self) -> list[dict]:
        """Every execution line committed, whatever registration it names, in first-commit order."""
        self._history()
        return [dict(e) for e in self._executions]

    def body(self, finding_id: str) -> str | None:
        want = self.sha256(finding_id)
        if want is None:
            self.notes.append(f"{finding_id}: no STATUS.md mirror line was ever committed for it")
            return None
        path = registration_body_path(finding_id)
        commits = self._git("log", "--reverse", "--format=%H", self.ref, "--", path).stdout.decode().split()
        rejected = []
        for commit in commits:
            shown = self._git("show", f"{commit}:{path}", check=False)
            if shown.returncode != 0:
                continue
            try:
                text = shown.stdout.decode("utf-8")
            except UnicodeDecodeError:
                rejected.append(f"{commit} (not UTF-8)")
                continue
            if body_sha256(text) != want:
                rejected.append(commit)
                continue
            if rejected:
                self.notes.append(f"{finding_id}: its mirrored body at {rejected} does not hash to its first mirror "
                                  f"line's sha256; the earliest that does ({commit}) is read")
            self._body_commits[finding_id] = commit
            return text
        if rejected:
            self.notes.append(f"{finding_id}: no commit of its mirrored body ({rejected}) hashes to its first mirror "
                              f"line's sha256 {want}")
            return None
        self.notes.append(f"{finding_id}: no body was ever committed at {path}")
        return None

    def body_commit(self, finding_id: str) -> str | None:
        """The commit `body` read the verified body at (None until a body verified)."""
        if finding_id not in self._body_commits:
            self.body(finding_id)
        return self._body_commits.get(finding_id)


def resolve_remote_main(repo: Path, remote: str = "origin", branch: str = "main",
                        runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> str:
    """The commit the REAL remote's `branch` names, fetched into `repo`: `git ls-remote <remote>
    refs/heads/<branch>` (the remote, never a local ref), then `git fetch <remote> <sha>` so its history can
    be read. Raises MirrorError (UNKNOWN) when either fails."""
    ls = runner(["git", "-C", str(repo), "ls-remote", "--exit-code", remote, f"refs/heads/{branch}"],
                capture_output=True, text=True)
    sha = (ls.stdout or "").split()[0] if ls.returncode == 0 and (ls.stdout or "").strip() else None
    if sha is None or not HEX40.match(sha):
        raise MirrorError(f"git ls-remote {remote} refs/heads/{branch} in {repo} did not answer a commit: "
                         f"{(ls.stderr or '').strip()[:300]}")
    fetched = runner(["git", "-C", str(repo), "fetch", "--quiet", "--no-tags", remote, sha],
                     capture_output=True, text=True)
    if fetched.returncode != 0:
        raise MirrorError(f"git fetch {remote} {sha} in {repo}: {(fetched.stderr or '').strip()[:300]}")
    return sha


# --- GitHub's record of the settle workflow's runs (SEAL.md section 4) --------------------------

# The `run-name` .github/workflows/settle.yml gives every run. GitHub computes it from the dispatch
# inputs it records and serves it as the run's `display_title`; the runs API serves no `inputs`.
SETTLE_RUN_NAME = re.compile(
    r"^settle-dispatch mode=(?P<mode>settle|freeze) registration=(?P<registration>[0-9a-f-]{36}|) "
    r"round=(?P<round>[0-9]{1,15}|) role=(?P<role>g[012]|) week_start=(?P<week_start>[0-9]{1,15}|)$"
)


def github_settle_run(api_run: Mapping[str, Any]) -> dict:
    """One run as GitHub's runs API serves it (`GET .../actions/workflows/settle.yml/runs`, or one attempt
    of it, `.../runs/{id}/attempts/{n}`), normalised.

    `{"run_id", "head_sha", "started_at", "created_at", "run_started_at", "run_attempt", "head_branch",
    "status", "conclusion", "event", "display_title", "mode", "registration", "round", "role", "week_start"}`
    (`head_branch`: for a dispatch from a tag, the tag's name).
    `started_at` is GitHub's `created_at`, the dispatch time: a re-run moves `run_started_at` but never
    `created_at`, so the window and the order are read from it (SEAL.md section 4). The dispatch inputs are
    read from `display_title` (SETTLE_RUN_NAME); a title that does not match, or a run not dispatched by
    hand, leaves them None (unreadable), never guessed.
    """
    title = str(api_run.get("display_title") or "")
    m = SETTLE_RUN_NAME.match(title) if api_run.get("event") == "workflow_dispatch" else None
    inputs: dict[str, Any] = {"mode": None, "registration": None, "round": None, "role": None, "week_start": None}
    if m is not None:
        inputs = {"mode": m["mode"], "registration": m["registration"] or None,
                  "round": int(m["round"]) if m["round"] else None, "role": m["role"] or None,
                  "week_start": int(m["week_start"]) if m["week_start"] else None}
    return {"run_id": api_run.get("id"), "head_sha": api_run.get("head_sha"),
            "started_at": api_run.get("created_at"), "created_at": api_run.get("created_at"),
            "run_started_at": api_run.get("run_started_at"), "run_attempt": api_run.get("run_attempt"),
            "head_branch": api_run.get("head_branch"), "status": api_run.get("status"),
            "conclusion": api_run.get("conclusion"), "event": api_run.get("event"), "display_title": title,
            **inputs}


# --- coord's findings door ---------------------------------------------------------


Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not a hop: following one would carry the bearer elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# No proxy, whatever the environment names (the bearer must not reach an http_proxy), and no redirect.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
# A client name of our own: coord's edge (Cloudflare) answers urllib's default `Python-urllib/3.x` 403, error 1010.
_OPENER.addheaders = [("User-Agent", "qontinui-factory-evals-seal/1")]


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=60) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def device_jwt() -> str:
    """The coord device bearer: $COORD_DEVICE_JWT, else ~/.qontinui/coord-device-jwt.

    It is read into the process and sent as a request header, never placed on
    a command line.
    """
    token = os.environ.get("COORD_DEVICE_JWT", "").strip()
    if not token:
        path = Path.home() / ".qontinui" / "coord-device-jwt"
        if path.is_file():
            token = path.read_text(encoding="utf-8").strip()
    if not token:
        raise CoordError("no coord device JWT: set $COORD_DEVICE_JWT or ~/.qontinui/coord-device-jwt")
    return token


class CoordFindings:
    """Post and read registrations over coord's device-authed findings door."""

    def __init__(self, base_url: str | None = None, token: Callable[[], str] = device_jwt,
                 transport: Transport = _urllib_transport, acting_tenant: str | None = None):
        self.base_url = (base_url or os.environ.get("COORD_HTTP_URL") or "https://coord.qontinui.io").rstrip("/")
        # The device JWT rides every request, so the base is held to https://host[:port] with no
        # path (weekly/snapshot.py's rule): a cleartext or odd COORD_HTTP_URL is refused before
        # any token is read, never sent to.
        if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?", self.base_url):
            raise CoordError(f"coord base {self.base_url!r} is not https://host[:port]: refusing to send the device JWT")
        self._token = token
        self._transport = transport
        self.acting_tenant = acting_tenant

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json",
                "Accept": "application/json"}

    def post(self, title: str, body: str, resource_keys: Iterable[str] = ()) -> str:
        """Post a registration and read it back; return coord's finding id.

        Refuses unless coord answers 201 with the finding stored, and the
        by-id read returns the same body (SEAL.md section 6: "read back by id
        when posted"). A deduplicated answer (coord's `finding.deduplicated`:
        an identical live finding by this device already existed, and nothing
        was inserted) is refused: a registration must be a FRESH finding,
        because its own `created_at` decides its window, its earliest round
        and its notice (SEAL.md sections 2 and 3), and the old finding's
        `created_at` is not the one this post was built against.
        """
        payload: dict[str, Any] = {"title": title, "body": body, "kind": FINDING_KIND,
                                   "topic": TOPIC, "resource_keys": list(resource_keys)}
        if self.acting_tenant:
            payload["acting_tenant"] = self.acting_tenant
        status, raw = self._transport("POST", f"{self.base_url}/coord/agent-findings", self._headers(),
                                      json.dumps(payload).encode("utf-8"))
        try:
            answer = json.loads(raw)
        except json.JSONDecodeError as e:
            raise CoordError(f"POST /coord/agent-findings answered {status} with no JSON") from e
        if status != 201 or not isinstance(answer, dict) or not answer.get("posted"):
            raise CoordError(f"POST /coord/agent-findings answered {status}: {answer}")
        finding = answer.get("finding") or {}
        if finding.get("deduplicated"):
            raise CoordError(f"POST /coord/agent-findings deduplicated onto finding {finding.get('finding_id')}: "
                             "a registration must be a fresh finding with its own created_at")
        finding_id = finding.get("finding_id")
        if not isinstance(finding_id, str):
            raise CoordError(f"POST /coord/agent-findings answered {status} with no finding id: {answer}")
        back = self.read(finding_id)
        if back["row"] is None or back["row"]["body"] != body:
            raise CoordError(f"finding {finding_id} did not read back with the posted body")
        return finding_id

    def read(self, finding_id: str) -> dict:
        """Read one finding by id: {"row": row or None, "superseded_by": id or None}.

        A superseded finding reads by id as an empty page plus `superseded_by`
        (SEAL.md section 7). An unprovisioned store (`available: false`) or
        any non-200 answer is UNKNOWN and raises, never reads as absent.
        """
        _uuid(finding_id, "finding_id")
        query = {"finding_id": finding_id}
        if self.acting_tenant:
            query["acting_tenant"] = self.acting_tenant
        url = f"{self.base_url}/coord/agent-findings?{urllib.parse.urlencode(query)}"
        status, raw = self._transport("GET", url, self._headers(), None)
        if status != 200:
            raise CoordError(f"GET /coord/agent-findings?finding_id= answered {status}")
        try:
            answer = json.loads(raw)
        except json.JSONDecodeError as e:
            raise CoordError(f"GET /coord/agent-findings?finding_id= answered {status} with no JSON") from e
        if not isinstance(answer, dict):
            raise CoordError("GET /coord/agent-findings?finding_id= answered with no JSON object")
        if answer.get("available") is False:
            raise CoordError("coord.findings is not available: the read is UNKNOWN")
        if answer.get("finding_id_applied") != finding_id:
            raise CoordError("coord did not apply the finding_id filter")
        rows = answer.get("findings") or []
        if len(rows) > 1:
            raise CoordError("a by-id read returned more than one row")
        return {"row": rows[0] if rows else None, "superseded_by": answer.get("superseded_by")}

    def list_by_key(self, resource_key: str, limit: int = 100) -> list[dict]:
        """The findings coord LISTS under one resource key (no topic is sent: coord ORs a topic filter in,
        which would widen the page). Anything coord does not answer plainly is UNKNOWN and raises: a
        non-200, an unprovisioned store, a filter coord did not apply, or a page as long as the limit.

        What a list read can establish (qontinui-coord findings.rs): it serves only live heads, so a
        finding that was superseded, or whose `expires_at` passed (a `status` finding's TTL is 14 days),
        is not listed. An empty answer means "none listed now", never "none was ever posted"."""
        query = [("resource_keys", resource_key), ("limit", str(limit))]
        if self.acting_tenant:
            query.append(("acting_tenant", self.acting_tenant))
        url = f"{self.base_url}/coord/agent-findings?{urllib.parse.urlencode(query)}"
        status, raw = self._transport("GET", url, self._headers(), None)
        if status != 200:
            raise CoordError(f"GET /coord/agent-findings?resource_keys= answered {status}")
        try:
            answer = json.loads(raw)
        except json.JSONDecodeError as e:
            raise CoordError("GET /coord/agent-findings?resource_keys= answered with no JSON") from e
        if not isinstance(answer, dict) or answer.get("available") is not True:
            raise CoordError("coord.findings is not available: the list read is UNKNOWN")
        if answer.get("resource_keys_applied") != 1 or answer.get("finding_id_applied") is not None:
            raise CoordError("coord did not apply the resource_keys filter")
        rows = answer.get("findings") or []
        if not isinstance(rows, list) or len(rows) >= limit:
            raise CoordError(f"the list read returned {len(rows)} rows, its limit: it may be truncated")
        return [r for r in rows if isinstance(r, dict)]


class StandingState(enum.Enum):
    """Whether a registration stood at an instant (SEAL.md section 2, step 3a).

    - STOOD: coord reads it back unsuperseded, so no correction existed at the instant.
    - SUPERSEDED_BEFORE: a correction was created at or before the instant. The run was not
      carried out and spends nothing.
    - CORRECTED_UNPROVEN_BEFORE: coord's answer shows it WAS corrected, but no correction is
      shown at or before the instant: the newest correction coord names was created after it
      (coord names only the newest, so an earlier one cannot be ruled out), or the correction
      chain could not be followed to a readable time. A correction made after the round must
      not let a session escape the count, so such a run IS carried out, and void.
    - UNKNOWN: nothing was decided: a coord read failed (transport, malformed answer, store
      unavailable), or the registration reads back as neither a row nor superseded.
    """

    STOOD = "stood"
    SUPERSEDED_BEFORE = "superseded_before"
    CORRECTED_UNPROVEN_BEFORE = "corrected_unproven_before"
    UNKNOWN = "unknown"


@dataclasses.dataclass(frozen=True)
class Standing:
    """A registration's standing at an instant: more than two-valued, so it has no truth value.

    `bool(standing)` raises: a two-valued reading would fold the other states into one of two.
    Compare `state` (or read `stood`, true only for STOOD).
    """

    state: StandingState
    reason: str | None = None
    superseded_by: str | None = None

    def __bool__(self) -> bool:
        raise TypeError("a Standing has no truth value (STOOD, SUPERSEDED_BEFORE, CORRECTED_UNPROVEN_BEFORE, "
                        "UNKNOWN); compare .state")

    @property
    def stood(self) -> bool:
        return self.state is StandingState.STOOD


def stood_at(finding_id: str, instant: float, reader: CoordFindings, max_hops: int = 16) -> Standing:
    """SEAL.md section 2 step 3a: did the registration stand when `instant` came?

    The rule: it stood only if NO finding superseding it has `created_at` at
    or before the instant; it was superseded before the instant if one has.

    What coord can establish (qontinui-coord findings.rs, read on origin/main
    2026-12-17). A by-id read of a superseded finding is an empty page plus
    `superseded_by`, which `superseded_by()` computes as the NEWEST finding
    whose `supersedes` names it (`ORDER BY s.created_at DESC LIMIT 1`). A
    finding can be superseded more than once, and no coord read lists every
    finding that supersedes a given id: the list read (`recent`) serves only
    live, unexpired heads (`NOT EXISTS (... s.supersedes = f.finding_id)` and
    `expires_at > now()`), so a correction that was itself corrected, or that
    expired, is on no list; and a `resource_keys` convention
    (`supersedes:<id>`) binds only the sessions that follow it, while the
    session this rule guards against is the one that would not. So:

    - the finding reads back as a row: nothing supersedes it now, so nothing
      did at the instant: STOOD;
    - it reads back superseded by `by`, and `by` was created at or before the
      instant: SUPERSEDED_BEFORE. When `by` was itself corrected, its own
      `created_at` is hidden, but a correction is posted after what it
      corrects, so any finding down `by`'s chain created at or before the
      instant puts `by` there too;
    - `by` (or the first readable finding down its chain) was created after
      the instant, or the chain breaks or runs past `max_hops`: it was
      corrected, and no correction is shown at or before the instant, so
      CORRECTED_UNPROVEN_BEFORE (an earlier correction may exist and no read
      can show it). This is the case a session could otherwise exploit:
      correct a registration before the round, see the seed, then correct it
      again after;
    - a coord read fails (`CoordError`), or the finding reads back as neither
      a row nor superseded (absent, or another tenant's): UNKNOWN.
    """
    try:
        first = reader.read(finding_id)
    except CoordError as e:
        return Standing(StandingState.UNKNOWN, f"unknown: the read of {finding_id} failed: {e}")
    if first["row"] is not None:
        return Standing(StandingState.STOOD)
    by = first["superseded_by"]
    if by is None:
        return Standing(StandingState.UNKNOWN, "absent: the finding reads back as neither a row nor superseded")
    hop = by
    for _ in range(max_hops):
        try:
            answer = reader.read(hop)
        except CoordError as e:
            return Standing(StandingState.UNKNOWN, f"unknown: the read of correction {hop} failed: {e}", by)
        if answer["row"] is not None:
            created_text = answer["row"]["created_at"]
            via = "" if hop == by else f", whose own correction chain reaches {hop}, created"
            if parse_time(created_text) <= instant:
                return Standing(StandingState.SUPERSEDED_BEFORE,
                                f"superseded by {by}{via} at {created_text}, at or before the instant", by)
            return Standing(StandingState.CORRECTED_UNPROVEN_BEFORE,
                            f"superseded by {by}{via} at {created_text}, after the instant; coord names only the "
                            "newest correction and lists no other, so an earlier one at or before the instant "
                            "cannot be ruled out", by)
        if answer["superseded_by"] is None:
            return Standing(StandingState.CORRECTED_UNPROVEN_BEFORE,
                            f"superseded by {by}; correction {hop} reads back as neither a row nor superseded, so "
                            "no correction is shown at or before the instant", by)
        hop = answer["superseded_by"]
    return Standing(StandingState.CORRECTED_UNPROVEN_BEFORE,
                    f"superseded by {by}; the correction chain is longer than max_hops, so no correction is "
                    "shown at or before the instant", by)


def names_closure(run_registration: dict, reader: CoordFindings) -> dict[str, dict]:
    """Every registration a run names, directly or through a freeze (SEAL.md section 7).

    A run names its freezes; a freeze names its schedule and definitions
    registrations; a schedule names its definitions registration. Returns
    `{finding_id: {"kind": expected kind, "row": row or None, "reg": parsed or
    None, "superseded_by": ..., "error": ...}}`. A row that does not read
    (superseded, or absent) is still listed: the run names it, and
    `stood_at` decides what that means.
    """
    out: dict[str, dict] = {}
    pending: list[tuple[str, str]] = [(a["freeze_registration"], "freeze") for a in run_registration["arms"]]
    while pending:
        fid, kind = pending.pop(0)
        if fid in out:
            continue
        answer = reader.read(fid)
        entry: dict[str, Any] = {"kind": kind, "row": answer["row"], "reg": None,
                                 "superseded_by": answer["superseded_by"], "error": None}
        out[fid] = entry
        if answer["row"] is None:
            continue
        try:
            reg = parse(answer["row"]["body"])
        except RegistrationError as e:
            entry["error"] = str(e)
            continue
        entry["reg"] = reg
        if reg["kind"] != kind:
            entry["error"] = f"names a {reg['kind']} registration where a {kind} is expected"
            continue
        if kind == "freeze":
            pending.append((reg["schedule_registration"], "schedule"))
            pending.append((reg["definitions_registration"], "definitions"))
        elif kind == "schedule":
            pending.append((reg["definitions_registration"], "definitions"))
    return out
