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
- `validate_<kind>(reg, context) -> list[str]`: the reasons, from SEAL.md
  section 7 and section 2, that void the registration and that can be decided
  from the registrations themselves and the schedule arithmetic of
  `seal.schedule` / `seal.drand`. An empty list means none of those reasons
  holds; reasons that need an audit's own reads (coord's land records, a
  re-run of the eligibility check, GitHub's live activity record) are not
  decided here;
- `status_mirror_line(...)`: the one line mirrored to qontinui-dev-notes
  `ledgers/horizon/STATUS.md` (SEAL.md section 2, step 3c), and
  `first_mirror_sha256(...)`, which reads that line as it was FIRST committed
  (SEAL.md section 7: "the file's git history, not the file as it reads now").

`CoordFindings` posts and reads the findings over coord's device-authed HTTP
door (`POST /coord/agent-findings`, `GET /coord/agent-findings?finding_id=`).
`stood_at` decides whether a registration stood at an instant (unsuperseded,
or superseded by a finding created after the instant; SEAL.md section 2,
step 3a and section 7), and `names_closure` collects every registration a run
names, directly or through a freeze (SEAL.md section 7, first bullet).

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
FENCE_OPEN = "```json\n"
FENCE_CLOSE = "\n```"


class RegistrationError(Exception):
    """A registration body that cannot be built or parsed as this module defines it."""


class CoordError(Exception):
    """A coord read or write whose outcome is not established (UNKNOWN, never 'absent')."""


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
                  drand_reads: Iterable[Mapping[str, Any]] = ()) -> tuple[str, str]:
    """Closing: SEAL.md section 2 step 6, section 4 and section 6.

    `beacon`: `{"source": "drand", "round", "signature"}` or `{"source":
    "nist", "pulse_index", "output_value", "certificate_id"}`. `settle_runs`:
    every `settle` run started in the settle window, each with its attestation
    (`run_id`, `started_at`, `attestation` as {sha256, path}). `drand_reads`:
    every other drand read made for the run, each with `time` and `outcome`.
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
        if not {"run_id", "started_at", "attestation"} <= set(r):
            raise RegistrationError("each settle run needs run_id, started_at and attestation")
        runs.append({**r, "attestation": _carried(r["attestation"], "settle_runs[].attestation")})
    reads = []
    for r in drand_reads:
        if not {"time", "outcome"} <= set(r):
            raise RegistrationError("each drand read needs time and outcome")
        reads.append(dict(r))
    return render("closing", {
        "registration": registration,
        "outputs": dict(outputs),
        "beacon": b,
        "settle_runs": runs,
        "drand_reads": reads,
    })


# --- validation (SEAL.md section 7) -----------------------------------------------


@dataclasses.dataclass
class Known:
    """A registration as read from coord: its parsed body and coord's `created_at` (Unix)."""

    reg: dict
    created_at: float


@dataclasses.dataclass
class Context:
    """What a validation may consult besides the registration itself.

    `created_at`: coord's `created_at` of the registration being checked (Unix).
    `known`: registrations it names, by finding id, as read from coord.
    `logs`: carried artifacts' bytes by sha256, for the checks that read them.
    `files`: for a definitions registration, the three files' sha256 at its commit.
    `image_digest`: the image the evaluator commit pins (run registrations).
    `rounds`: drand rounds as an audit fetched them (the mirror's JSON, with
    `previous_signature`), by round number, so a freeze's round is checked
    against the pinned chain (SEAL.md section 3).
    `params`: SEAL.md's parameters (loaded on first use when None).
    """

    created_at: float
    known: dict[str, Known] = dataclasses.field(default_factory=dict)
    logs: dict[str, bytes] = dataclasses.field(default_factory=dict)
    files: dict[str, str] | None = None
    image_digest: str | None = None
    rounds: dict[int, dict] = dataclasses.field(default_factory=dict)
    params: dict | None = None

    def p(self) -> dict:
        if self.params is None:
            from seal.params import load_seal_params

            self.params = load_seal_params()
        return self.params


def validate_definitions(reg: dict, context: Context) -> list[str]:
    """SEAL.md section 7: the registered files must hash to the definitions registration's values."""
    reasons = []
    if context.files is not None and dict(context.files) != reg["sha256"]:
        differ = sorted(n for n in DEFINITION_FILES if context.files.get(n) != reg["sha256"].get(n))
        reasons.append(f"definitions: files at {reg['commit']} do not hash to the registered values: {differ}")
    return reasons


def validate_schedule(reg: dict, context: Context) -> list[str]:
    """SEAL.md section 2 step 1 and section 4 ("Freeze mode"): the schedule's own void reasons.

    Void when g0's week start is off the `[run]` lattice, less than
    `schedule_notice_seconds` after the schedule's `created_at`, or when the
    recorded credential expiry falls before g2's window closes.
    """
    from seal import schedule

    p = context.p()
    reasons = []
    start = reg["g0_week_start"]
    if not schedule.is_lattice_point(start, p):
        return ["schedule: g0's week start is not a [run] lattice point"]
    if not schedule.g0_week_valid(context.created_at, start, p):
        reasons.append("schedule: g0's week starts less than schedule_notice_seconds after created_at")
    _, g2_close = schedule.role_window("g2", start, p)
    if reg["credential_expiry_unix"] < g2_close:
        reasons.append(
            f"schedule: the freeze credential expires ({reg['credential_expiry']}) before g2's "
            f"window closes ({utc(g2_close)})"
        )
    defs = context.known.get(reg["definitions_registration"])
    if defs is not None and defs.reg.get("kind") != "definitions":
        reasons.append("schedule: definitions_registration does not name a definitions registration")
    return reasons


def validate_freeze(reg: dict, context: Context) -> list[str]:
    """DEFINITIONS.md section 8 "Freezes" and SEAL.md section 2 step 1: a freeze's void reasons.

    Decided here: posted outside its role's window; a round other than the one
    drawing its role's instant (the first at or after its week's end); an
    instant other than the one that round draws; a settle run dispatched with a
    week start other than the schedule's plus the role's offset, or at a commit
    other than the evaluator; a commit other than the one the carried log gives
    at the instant (when the log's bytes are in `context.logs`); a log whose
    bytes do not hash to the carried sha256; a land `merged_at` after the
    instant; a schedule or definitions id that names another kind or another
    definitions registration; g0's evaluator missing. Reviewed, not void: the
    instant inside a committer-dated commit's interval (reported by
    `freeze_reviews`).
    """
    from seal import schedule

    p = context.p()
    reasons: list[str] = []
    role = reg["role"]
    sched = context.known.get(reg["schedule_registration"])
    if sched is None:
        return [f"freeze: schedule registration {reg['schedule_registration']} is not known"]
    if sched.reg.get("kind") != "schedule":
        return ["freeze: schedule_registration does not name a schedule registration"]
    if sched.reg["definitions_registration"] != reg["definitions_registration"]:
        reasons.append("freeze: its definitions registration is not the schedule's")
    g0 = sched.reg["g0_week_start"]
    if not schedule.is_lattice_point(g0, p):
        return reasons + ["freeze: its schedule's g0 week start is off the lattice (the schedule is void)"]
    week_start, _ = schedule.role_week(role, g0, p)
    open_, close = schedule.role_window(role, g0, p)
    if not schedule.within(context.created_at, (open_, close)):
        reasons.append(f"freeze: posted at {utc(context.created_at)}, outside {role}'s window "
                       f"[{utc(open_)}, {utc(close)}]")
    if reg["round"]["number"] != schedule.drawing_round(role, g0, p):
        reasons.append("freeze: its round is not the first round at or after its week's end")
    fetched = context.rounds.get(reg["round"]["number"])
    if fetched is not None:
        from seal import drand
        from seal.errors import SealError

        if fetched.get("signature") != reg["round"]["signature"]:
            reasons.append("freeze: its round signature is not the one the pinned chain serves")
        else:
            try:
                drand.verify_round(fetched, reg["round"]["number"], p)
            except SealError as e:
                reasons.append(f"freeze: its round does not verify ({e.reason})")
    expected_instant = schedule.instant(role, g0, bytes.fromhex(reg["round"]["signature"]), p)
    if reg["instant"] != expected_instant:
        reasons.append(f"freeze: its instant {reg['instant']} is not the one its round draws ({expected_instant})")
    run = reg["settle_run"]
    if run["week_start"] != week_start or week_start != g0 + schedule.role_offset(role, p):
        reasons.append("freeze: its settle run's week start is not the schedule's plus the role's offset")
    if role == "g0":
        if "evaluator" not in reg:
            reasons.append("freeze: g0's freeze names no evaluator")
        elif run["head_sha"] != reg["evaluator"]:
            reasons.append("freeze: its settle run did not run at the evaluator commit")
    else:
        g0_freeze = _standing_freeze_for(context, reg["schedule_registration"], "g0")
        if g0_freeze is not None and run["head_sha"] != g0_freeze.reg.get("evaluator"):
            reasons.append("freeze: its settle run did not run at the evaluator commit g0's freeze names")
    land = reg["land"]
    if isinstance(land, dict) and land.get("merged_at") is not None:
        if parse_time(land["merged_at"]) > reg["instant"]:
            reasons.append("freeze: coord serves its commit's land merged_at after the instant")
    log_bytes = context.logs.get(reg["log"]["sha256"])
    if log_bytes is not None:
        if hashlib.sha256(log_bytes).hexdigest() != reg["log"]["sha256"]:
            reasons.append("freeze: the carried log does not hash to its registered sha256")
        else:
            from seal.settle import arm_at

            log = json.loads(log_bytes)
            if log.get("mode") != "freeze" or not log.get("ok"):
                reasons.append("freeze: the carried log is not a completed freeze-mode log")
            elif log.get("role") != role or log.get("week_start") != week_start:
                reasons.append("freeze: the carried log is for another role or week")
            else:
                arm = arm_at(log, reg["instant"])
                if arm["commit"] != reg["commit"]:
                    reasons.append(f"freeze: the log gives {arm['commit']} at the instant, not {reg['commit']}")
    return reasons


def freeze_reviews(reg: dict, log: dict) -> list[str]:
    """SEAL.md section 7: the freeze's review cases its own log decides (never void reasons)."""
    from seal.settle import arm_at

    arm = arm_at(log, reg["instant"])
    if arm["reviewed"]:
        lo, hi = arm["reviewed_interval"]
        return [f"freeze: the instant falls inside the interval [{utc(lo)}, {utc(hi)}] of a "
                f"bridged commit dated by its committer date"]
    return []


def _standing_freeze_for(context: Context, schedule_id: str, role: str) -> Known | None:
    for known in context.known.values():
        r = known.reg
        if r.get("kind") == "freeze" and r.get("role") == role and r.get("schedule_registration") == schedule_id:
            return known
    return None


def validate_run(reg: dict, context: Context) -> list[str]:
    """SEAL.md section 2 step 3a and section 7: a run registration's void reasons.

    Decided here: arms other than DEFINITIONS.md section 8 lists for the
    purpose, or a freeze naming another role or another definitions
    registration; an evaluator other than g0's freeze names; a named round
    before the earliest for its `created_at` (SEAL.md section 3); a fallback
    pulse time other than the round's time (section 4); a pool cutoff off the
    `[run]` lattice or not after the newest arm's window closed; a check image
    other than the one the evaluator pins (when `context.image_digest` is
    given). The cutoff's pool size, the candidate list's recomputation and the
    eligibility re-runs are an audit's, not decided here.
    """
    from seal import drand, schedule

    p = context.p()
    reasons: list[str] = []
    expected = PURPOSE_ARMS[reg["purpose"]]
    labels = tuple(a["label"] for a in reg["arms"])
    if labels != tuple(label for label, _ in expected):
        reasons.append(f"run: arms {labels} are not the ones a {reg['purpose']} run executes")
    freezes: dict[str, Known] = {}
    for arm, (_, role) in zip(reg["arms"], expected):
        known = context.known.get(arm["freeze_registration"])
        if known is None:
            reasons.append(f"run: freeze {arm['freeze_registration']} is not known")
            continue
        if known.reg.get("kind") != "freeze" or known.reg.get("role") != role:
            reasons.append(f"run: arm {arm['label']} names a registration that is not {role}'s freeze")
            continue
        freezes[arm["label"]] = known
    roots = {k.reg["definitions_registration"] for k in freezes.values()}
    if len(roots) > 1:
        reasons.append("run: its freezes name different definitions registrations")
    ids = {a["label"]: a["freeze_registration"] for a in reg["arms"]}
    for label in ("g0-noise", "g0-regress"):
        if label in ids and "g0" in ids and ids[label] != ids["g0"]:
            reasons.append(f"run: arm {label} names another freeze than g0's")
    g0f = freezes.get("g0")
    if g0f is not None and g0f.reg.get("evaluator") != reg["evaluator"]:
        reasons.append("run: its evaluator is not the commit g0's freeze names")
    if reg["round"] < drand.earliest_round(context.created_at, p):
        reasons.append("run: its named round is earlier than the earliest round for its created_at")
    if reg["fallback_pulse_time"] != drand.round_time(reg["round"], p):
        reasons.append("run: its fallback pulse time is not its round's time")
    if not schedule.is_lattice_point(reg["pool_cutoff"], p):
        reasons.append("run: its pool cutoff is not a [run] lattice point")
    if freezes:
        sched_ids = {k.reg["schedule_registration"] for k in freezes.values()}
        closes = []
        for sid in sched_ids:
            sched = context.known.get(sid)
            if sched is None:
                reasons.append(f"run: schedule {sid} is not known")
                continue
            if not schedule.is_lattice_point(sched.reg["g0_week_start"], p):
                reasons.append(f"run: schedule {sid} names an off-lattice week start (void)")
                continue
            for k in freezes.values():
                if k.reg["schedule_registration"] == sid:
                    closes.append(schedule.role_window(k.reg["role"], sched.reg["g0_week_start"], p)[1])
        if closes and reg["pool_cutoff"] <= max(closes):
            reasons.append("run: its pool cutoff is not after the newest arm's window closed")
    if context.created_at < reg["pool_cutoff"]:
        reasons.append("run: registered before its pool cutoff")
    if context.image_digest is not None and reg["image_digest"] != context.image_digest:
        reasons.append("run: its check ran in an image other than the one the evaluator commit pins")
    return reasons


def validate_retrospective(reg: dict, context: Context) -> list[str]:
    """SEAL.md sections 3 and 4: the round is not before the earliest, the fallback time is its time."""
    from seal import drand

    p = context.p()
    reasons = []
    if reg["round"] < drand.earliest_round(context.created_at, p):
        reasons.append("retrospective: its named round is earlier than the earliest round for its created_at")
    if reg["fallback_pulse_time"] != drand.round_time(reg["round"], p):
        reasons.append("retrospective: its fallback pulse time is not its round's time")
    return reasons


def validate_closing(reg: dict, context: Context) -> list[str]:
    """SEAL.md sections 4 and 7: a closing registration's void reasons for its run.

    Decided here: the registration it closes is not a run or retrospective; a
    drand beacon for another round than the registration names; a NIST-seeded
    close posted before the settle window closed, or with no settle run
    started in the window; no close `replay.run_close_weeks` weeks after the
    round is an absence, decided by whoever reads at that time.
    """
    from seal import schedule

    p = context.p()
    reasons: list[str] = []
    target = context.known.get(reg["registration"])
    if target is None:
        return [f"closing: registration {reg['registration']} is not known"]
    if target.reg.get("kind") not in ("run", "retrospective"):
        return ["closing: it does not close a run or retrospective registration"]
    beacon = reg["beacon"]
    if beacon["source"] == "drand":
        if beacon["round"] != target.reg["round"]:
            reasons.append("closing: its drand beacon is not the registration's round")
    else:
        open_, close = schedule.settle_window(target.reg["round"], p)
        if context.created_at < close:
            reasons.append("closing: a NIST-seeded close posted before the settle window closed")
        started = [parse_time(r["started_at"]) for r in reg["settle_runs"]]
        if not any(schedule.within(s, (open_, close)) for s in started):
            reasons.append("closing: a NIST-seeded run with no settle run started in the window")
    return reasons


VALIDATORS: dict[str, Callable[[dict, Context], list[str]]] = {
    "definitions": validate_definitions,
    "schedule": validate_schedule,
    "freeze": validate_freeze,
    "run": validate_run,
    "retrospective": validate_retrospective,
    "closing": validate_closing,
}


def validate(reg: dict, context: Context) -> list[str]:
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


# --- coord's findings door ---------------------------------------------------------


Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def _urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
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
        when posted"). A deduplicated answer means an identical live finding
        already exists; its id is returned, since that finding IS this body.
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
        if status != 201 or not answer.get("posted"):
            raise CoordError(f"POST /coord/agent-findings answered {status}: {answer}")
        finding_id = answer["finding"]["finding_id"]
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
        answer = json.loads(raw)
        if answer.get("available") is False:
            raise CoordError("coord.findings is not available: the read is UNKNOWN")
        if answer.get("finding_id_applied") != finding_id:
            raise CoordError("coord did not apply the finding_id filter")
        rows = answer.get("findings") or []
        if len(rows) > 1:
            raise CoordError("a by-id read returned more than one row")
        return {"row": rows[0] if rows else None, "superseded_by": answer.get("superseded_by")}


@dataclasses.dataclass
class Standing:
    """Whether a registration stood at an instant; truthy only when it did."""

    stood: bool
    reason: str | None = None
    superseded_by: str | None = None

    def __bool__(self) -> bool:
        return self.stood


def stood_at(finding_id: str, instant: float, reader: CoordFindings, max_hops: int = 16) -> Standing:
    """SEAL.md section 2 step 3a: did the registration stand when `instant` came?

    It stood when it reads back unsuperseded, or superseded by a finding whose
    `created_at` is after the instant. A by-id read of a superseded finding is
    empty plus `superseded_by`, naming the IMMEDIATE correction; when that
    correction was itself corrected, its own read is empty too and its
    `created_at` cannot be read. A correction is posted after what it
    corrects, so the first readable finding down the chain bounds the first
    correction's `created_at` from above: at or before the instant means the
    registration was superseded before it; after the instant leaves the first
    correction's time UNKNOWN, and the registration is not shown to have stood.
    """
    first = reader.read(finding_id)
    if first["row"] is not None:
        return Standing(True)
    by = first["superseded_by"]
    if by is None:
        return Standing(False, "absent: the finding reads back as neither a row nor superseded")
    hop, hops = by, 0
    while True:
        hops += 1
        if hops > max_hops:
            return Standing(False, "unknown: the supersession chain is longer than max_hops", by)
        answer = reader.read(hop)
        if answer["row"] is not None:
            created = parse_time(answer["row"]["created_at"])
            if hop == by:
                if created > instant:
                    return Standing(True, None, by)
                return Standing(False, f"superseded by {by} at {answer['row']['created_at']}, "
                                       f"at or before the instant", by)
            if created <= instant:
                return Standing(False, f"superseded by {by}, whose own correction chain reaches "
                                       f"{hop} created at or before the instant", by)
            return Standing(False, f"unknown: superseded by {by}, itself superseded, so its "
                                   f"created_at cannot be read", by)
        if answer["superseded_by"] is None:
            return Standing(False, f"unknown: correction {hop} reads back as neither a row nor superseded", by)
        hop = answer["superseded_by"]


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
