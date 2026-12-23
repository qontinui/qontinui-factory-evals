"""The seal's registrations (seal/registrations.py; SEAL.md sections 2, 6 and 7).

Bodies, their canonical form and sha256, the void reasons each kind's
validator decides, the STATUS.md mirror line as first committed, and the
coord findings door with `stood_at` and `names_closure`, over a fake
transport that answers in the shapes coord's `/coord/agent-findings` serves
(qontinui-coord findings.rs: `posted`/`finding` on POST; `findings`,
`finding_id_applied`, `available` and, by id, `superseded_by` on GET).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from replay.eligibility import list_sha256
from seal import drand, registrations as R, schedule, settle
from seal.params import load_seal_params

ROOT = Path(__file__).resolve().parent.parent
P = load_seal_params()
INTERVAL = P["run"]["pool_cutoff_interval_seconds"]
G0 = P["run"]["pool_cutoff_anchor"] + 2970 * INTERVAL  # Monday 2026-12-07T00:00:00Z
SIG = bytes(range(96)).hex()
SIG2 = bytes(range(1, 97)).hex()
H = "ab" * 32
C1 = "1" * 40
C2 = "2" * 40
EVAL = "e" * 40


def ids(n: int) -> list[str]:
    return [str(uuid.UUID(int=i + 1, version=4)) for i in range(n)]


DEF_ID, SCHED_ID, F0, F1, F2, RUN_ID, CLOSE_ID = ids(7)


def iso(t: float) -> str:
    return dt.datetime.fromtimestamp(t, dt.UTC).isoformat().replace("+00:00", "Z")


# --- builders for a coherent programme ---------------------------------------------------


def definitions() -> dict:
    _, body = R.build_definitions(C1, {"DEFINITIONS.md": H, "THRESHOLDS.toml": H, "SEAL.md": H})
    return R.parse(body)


def schedule_reg(g0: int = G0, expiry: int | None = None) -> dict:
    expiry = expiry if expiry is not None else schedule.role_window("g2", G0, P)[1] + 86400
    _, body = R.build_schedule(DEF_ID, g0, "2027-12-01 00:00:00 UTC", expiry)
    return R.parse(body)


STOOD = R.Standing(R.StandingState.STOOD)


def freeze_log(role: str, commit: str, instant: int) -> dict:
    start, end = schedule.role_week(role, G0, P)
    return {
        "schema": settle.FREEZE_SCHEMA, "mode": "freeze", "ok": True, "role": role, "week_start": start,
        "in_window": True,
        "github": {"github_run_id": "11", "github_run_attempt": "1", "github_sha": EVAL,
                   "github_ref": "refs/tags/evaluator-1", "runner_environment": "github-hosted"},
        "items": [
            {"type": "entry", "time_unix": start - 100, "time": iso(start - 100), "kind": "push",
             "before": "0" * 40, "after": C2, "id": 1},
            {"type": "entry", "time_unix": instant - 10, "time": iso(instant - 10), "kind": "push",
             "before": C2, "after": commit, "id": 2},
            {"type": "entry", "time_unix": end + 10, "time": iso(end + 10), "kind": "push",
             "before": commit, "after": "3" * 40, "id": 3},
        ],
    }


def freeze_reg(role: str, *, sig: str = SIG, commit: str = C1, log_sha: str = H,
               land: dict | None = None, week_start: int | None = None, head_sha: str = EVAL,
               instant: int | None = None) -> dict:
    start, _ = schedule.role_week(role, G0, P)
    if instant is None:
        instant = schedule.instant(role, G0, bytes.fromhex(sig), P)
    log = freeze_log(role, commit, instant)
    item = log["items"][1]
    _, body = R.build_freeze(
        role=role, schedule_registration=SCHED_ID, definitions_registration=DEF_ID,
        round_number=schedule.drawing_round(role, G0, P), round_signature=sig, instant=instant,
        commit=commit,
        settle_run={"run_id": 11, "run_attempt": 1, "head_sha": head_sha,
                    "started_at": iso(schedule.role_window(role, G0, P)[0] + 60),
                    "week_start": start if week_start is None else week_start,
                    "html_url": "https://github.com/qontinui/qontinui-factory-evals/actions/runs/11"},
        log={"sha256": log_sha, "path": f"ledgers/horizon/freeze/{role}/freeze-log.json"},
        failed_runs=[{"run_id": 10, "started_at": iso(G0), "conclusion": "failure"}],
        arm_entry=item, land=land, land_read_at=iso(G0),
        attestation_bundle={"sha256": H, "path": "b.json"}, trusted_root={"sha256": H, "path": "r.json"},
        evaluator=EVAL if role == "g0" else None,
    )
    return R.parse(body)


def in_window(role: str) -> float:
    return schedule.role_window(role, G0, P)[0] + 3600.5


def known_programme() -> dict[str, R.Known]:
    return {
        DEF_ID: R.Known(definitions(), G0 - 30 * 86400, STOOD),
        SCHED_ID: R.Known(schedule_reg(), G0 - 8 * 86400, STOOD),
        F0: R.Known(freeze_reg("g0"), in_window("g0"), STOOD),
        F1: R.Known(freeze_reg("g1"), in_window("g1"), STOOD),
        F2: R.Known(freeze_reg("g2"), in_window("g2"), STOOD),
    }


def newest_close(roles=("g0",)) -> int:
    return max(schedule.role_window(r, G0, P)[1] for r in roles)


def run_reg(purpose: str = "calibration", *, arms=None, cutoff: int | None = None, rnd: int | None = None,
            created: float | None = None, fallback: int | None = None, evaluator: str = EVAL) -> tuple[dict, float]:
    roles = {"calibration": ("g0",), "interim": ("g0", "g1"), "verdict": ("g0", "g1", "g2")}[purpose]
    cutoff = cutoff if cutoff is not None else next(schedule.pool_cutoffs(newest_close(roles), P))
    created = created if created is not None else cutoff + 3600.25
    rnd = rnd if rnd is not None else drand.named_round(int(created), P)
    freeze_id = {"g0": F0, "g1": F1, "g2": F2}
    arms = arms if arms is not None else [
        {"label": label, "freeze_registration": freeze_id[role]} for label, role in R.PURPOSE_ARMS[purpose]
    ]
    lst = {"sha256": list_sha256(["qontinui/x#1"]), "count": 1, "path": "ledgers/horizon/run/c.json"}
    _, body = R.build_run(
        purpose=purpose, arms=arms, evaluator=evaluator, pool_cutoff=cutoff, candidates=lst, eligible=lst,
        dropped={"sha256": list_sha256([]), "count": 0, "path": "d.json"},
        image_digest="sha256:" + "c" * 64, round_number=rnd,
        fallback_pulse_time=drand.round_time(rnd, P) if fallback is None else fallback,
    )
    return R.parse(body), created


# --- bodies ------------------------------------------------------------------------------


def test_every_kind_round_trips_through_its_canonical_body():
    run, _ = run_reg()
    _, closing = R.build_closing(registration=RUN_ID, outputs={"scores.json": H},
                                 beacon={"source": "drand", "round": run["round"], "signature": SIG})
    _, retro = R.build_retrospective(prediction_sha256=H, round_number=7, fallback_pulse_time=8)
    regs = [definitions(), schedule_reg(), freeze_reg("g0"), freeze_reg("g1"), run,
            R.parse(closing), R.parse(retro)]
    assert {r["kind"] for r in regs} == set(R.KINDS)
    for reg in regs:
        assert reg["schema"] == "horizon-registration/1"
        title, body = R.render(reg["kind"], {k: v for k, v in reg.items() if k not in ("schema", "kind")})
        assert body.startswith(title + "\n\n```json\n") and body.endswith("\n```")
        assert R.parse(body) == reg
        assert len(body.encode()) <= R.BODY_MAX_BYTES
        assert R.body_sha256(body) == hashlib.sha256(body.encode()).hexdigest()


def test_a_freeze_title_names_its_role_and_g0_alone_names_the_evaluator():
    title, _ = R.build_freeze(**_freeze_kwargs("g1"))
    assert title == "factory-horizon registration: freeze g1"
    with pytest.raises(R.RegistrationError, match="evaluator"):
        R.build_freeze(**_freeze_kwargs("g1", evaluator=EVAL))
    with pytest.raises(R.RegistrationError, match="evaluator"):
        R.build_freeze(**_freeze_kwargs("g0", evaluator=None))


def _freeze_kwargs(role: str, evaluator: str | None = None) -> dict:
    return dict(role=role, schedule_registration=SCHED_ID, definitions_registration=DEF_ID,
                round_number=5, round_signature=SIG, instant=G0, commit=C1,
                settle_run={"run_id": 1, "run_attempt": 1, "head_sha": EVAL, "started_at": iso(G0),
                            "week_start": G0, "html_url": "u"},
                log={"sha256": H, "path": "l"}, failed_runs=[], arm_entry={"type": "entry"},
                land={"pull_request": 3, "merge_commit": C1, "merged_at": iso(G0)}, land_read_at=iso(G0),
                attestation_bundle={"sha256": H, "path": "b"}, trusted_root={"sha256": H, "path": "r"},
                evaluator=evaluator)


@pytest.mark.parametrize("mutate", [
    lambda b: b.replace("registration: schedule", "registration: definitions"),
    lambda b: b.replace('"g0_week_start": ', '"g0_week_start":  '),
    lambda b: b + "\n",
    lambda b: b.replace("horizon-registration/1", "horizon-registration/2"),
    lambda b: b.replace("```json", "```"),
])
def test_parse_refuses_any_body_not_in_canonical_form(mutate):
    _, body = R.build_schedule(DEF_ID, G0, "2027-12-01 00:00:00 UTC", G0 + 10**8)
    R.parse(body)
    with pytest.raises(R.RegistrationError):
        R.parse(mutate(body))


def test_a_body_over_coords_cap_is_refused_before_posting():
    with pytest.raises(R.RegistrationError, match="coord stores at most"):
        R.build_closing(registration=RUN_ID, outputs={f"output-{i:04d}.json": H for i in range(200)},
                        beacon={"source": "drand", "round": 1, "signature": SIG})


def test_builders_refuse_malformed_fields():
    with pytest.raises(R.RegistrationError):
        R.build_definitions("not-a-commit", {"DEFINITIONS.md": H, "THRESHOLDS.toml": H, "SEAL.md": H})
    with pytest.raises(R.RegistrationError):
        R.build_definitions(C1, {"DEFINITIONS.md": H})
    with pytest.raises(R.RegistrationError):
        R.build_schedule(str(uuid.UUID(int=0xABC, version=4)).upper(), G0, "x", 1)
    with pytest.raises(R.RegistrationError):
        R.build_closing(registration=RUN_ID, outputs={"a": H}, beacon={"source": "nist", "pulse_index": 1})


def test_definitions_hash_the_files_at_their_commit(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True)
    git("init", "-q")
    for name in R.DEFINITION_FILES:
        (repo / name).write_bytes(name.encode())
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    commit = git("rev-parse", "HEAD").stdout.strip()
    hashes = R.file_hashes_at(repo, commit)
    assert hashes == {n: hashlib.sha256(n.encode()).hexdigest() for n in R.DEFINITION_FILES}
    reg = R.parse(R.build_definitions(commit, hashes)[1])
    assert R.validate(reg, R.Context(created_at=0, files=hashes, params=P)) == []
    other = dict(hashes, **{"SEAL.md": H})
    assert R.validate(reg, R.Context(created_at=0, files=other, params=P)) != []


# --- schedule -------------------------------------------------------------------------------


def test_schedule_valid_and_each_void_reason():
    ok_created = G0 - P["freeze"]["schedule_notice_seconds"]
    ctx = lambda created: R.Context(created_at=created, params=P)
    assert R.validate(schedule_reg(), ctx(ok_created)) == []
    assert "less than schedule_notice_seconds" in R.validate(schedule_reg(), ctx(ok_created + 1))[0]
    assert "lattice" in R.validate(schedule_reg(g0=G0 + 60), ctx(0))[0]
    g2_close = schedule.role_window("g2", G0, P)[1]
    reasons = R.validate(schedule_reg(expiry=g2_close - 1), ctx(ok_created))
    assert len(reasons) == 1 and "expires" in reasons[0]


# --- freeze ---------------------------------------------------------------------------------


def freeze_ctx(role: str, created: float | None = None, **kw) -> R.Context:
    known = known_programme()
    return R.Context(created_at=in_window(role) if created is None else created, known=known, params=P, **kw)


@pytest.mark.parametrize("role", ["g0", "g1", "g2"])
def test_a_freeze_posted_in_its_window_with_its_drawn_instant_stands(role):
    assert R.validate(freeze_reg(role), freeze_ctx(role)) == []


def test_freeze_void_outside_its_window():
    open_, close = schedule.role_window("g1", G0, P)
    assert "outside" in R.validate(freeze_reg("g1"), freeze_ctx("g1", created=open_ - 1))[0]
    assert "outside" in R.validate(freeze_reg("g1"), freeze_ctx("g1", created=close))[0]


def test_freeze_void_when_its_instant_is_not_the_one_its_round_draws():
    instant = schedule.instant("g0", G0, bytes.fromhex(SIG), P)
    reasons = R.validate(freeze_reg("g0", instant=instant + 1), freeze_ctx("g0"))
    assert any("is not the one its round draws" in r for r in reasons)


def test_freeze_void_when_its_settle_run_read_another_week_or_ran_another_commit():
    reasons = R.validate(freeze_reg("g1", week_start=G0), freeze_ctx("g1"))
    assert any("week start" in r for r in reasons)
    reasons = R.validate(freeze_reg("g1", head_sha="f" * 40), freeze_ctx("g1"))
    assert any("evaluator commit g0's freeze names" in r for r in reasons)
    reasons = R.validate(freeze_reg("g0", head_sha="f" * 40), freeze_ctx("g0"))
    assert any("evaluator commit" in r for r in reasons)


def test_freeze_void_when_coord_serves_a_land_after_the_instant():
    instant = schedule.instant("g0", G0, bytes.fromhex(SIG), P)
    late = {"pull_request": 9, "merge_commit": C1, "merged_at": iso(instant + 1)}
    assert any("after the instant" in r for r in R.validate(freeze_reg("g0", land=late), freeze_ctx("g0")))
    early = dict(late, merged_at=iso(instant))
    assert R.validate(freeze_reg("g0", land=early), freeze_ctx("g0")) == []


def test_freeze_checked_against_its_carried_log():
    instant = schedule.instant("g1", G0, bytes.fromhex(SIG), P)
    log_bytes = json.dumps(freeze_log("g1", C1, instant)).encode()
    digest = hashlib.sha256(log_bytes).hexdigest()
    reg = freeze_reg("g1", log_sha=digest)
    assert R.validate(reg, freeze_ctx("g1", logs={digest: log_bytes})) == []
    wrong_commit = freeze_reg("g1", log_sha=digest, commit=C2)
    assert any("the log gives" in r for r in R.validate(wrong_commit, freeze_ctx("g1", logs={digest: log_bytes})))
    tampered = log_bytes.replace(b'"ok": true', b'"ok": false')
    assert any("does not hash" in r for r in R.validate(reg, freeze_ctx("g1", logs={digest: tampered})))


def test_freeze_reviewed_when_its_instant_falls_in_a_committer_dated_interval():
    instant = schedule.instant("g0", G0, bytes.fromhex(SIG), P)
    log = freeze_log("g0", C1, instant)
    assert R.freeze_reviews(freeze_reg("g0"), log) == []
    log["items"].insert(2, {"type": "bridged", "commit": C2, "time_unix": instant + 5, "time": iso(instant + 5),
                            "dated_by": "committer_date", "interval": [instant - 10, instant + 50]})
    assert "interval" in R.freeze_reviews(freeze_reg("g0"), log)[0]


def test_freeze_round_checked_against_the_pinned_chain_when_an_audit_fetched_it():
    vector = json.loads((ROOT / P["vectors"]["drand_round_file"]).read_text(encoding="utf-8"))
    number = schedule.drawing_round("g0", G0, P)
    other = dict(vector, signature=SIG2)
    reasons = R.validate(freeze_reg("g0"), freeze_ctx("g0", rounds={number: other}))
    assert any("not the one the pinned chain serves" in r for r in reasons)
    # The recorded round 6708597 presented as the drawing round: it signs another round.
    with_sig = freeze_reg("g0", sig=vector["signature"])
    reasons = R.validate(with_sig, freeze_ctx("g0", rounds={number: vector}))
    assert any("does not verify (round_mismatch)" in r for r in reasons)


def _log_for(role: str, **change) -> tuple[bytes, str]:
    """A freeze's carried log (as `freeze_reg` names it), with top-level or `github` fields changed."""
    instant = schedule.instant(role, G0, bytes.fromhex(SIG), P)
    log = freeze_log(role, C1, instant)
    for key, value in change.items():
        if key.startswith("github_"):
            log["github"][key] = value
        else:
            log[key] = value
    raw = json.dumps(log).encode()
    return raw, hashlib.sha256(raw).hexdigest()


def _runs(role: str, *runs: tuple[int, int, str]) -> dict[str, list[dict]]:
    """GitHub's freeze-mode runs list for a role: (run_id, seconds after the window opens, conclusion)."""
    open_ = schedule.role_window(role, G0, P)[0]
    return {role: [{"run_id": rid, "started_at": iso(open_ + dt_), "conclusion": c} for rid, dt_, c in runs]}


def _full_freeze_ctx(role: str, monkeypatch, **kw) -> tuple[dict, R.Context]:
    """Every input a freeze check reads, supplied; the drawing round's pairing check stubbed, since no
    recorded round draws these synthetic weeks (test_freeze_round_checked_against_the_pinned_chain...
    exercises the real check)."""
    monkeypatch.setattr(drand, "verify_round", lambda round_json, number, p: None)
    raw, digest = _log_for(role, **kw.pop("log", {}))
    reg = freeze_reg(role, log_sha=digest, **kw.pop("reg", {}))
    number = schedule.drawing_round(role, G0, P)
    ctx = freeze_ctx(role, logs={digest: raw}, rounds={number: {"round": number, "signature": SIG}},
                     freeze_runs=kw.pop("runs", _runs(role, (10, 30, "failure"), (11, 60, "success"))),
                     evaluator_files=dict.fromkeys(R.DEFINITION_FILES, H), **kw)
    return reg, ctx


@pytest.mark.parametrize("role", ["g0", "g1", "g2"])
def test_a_freeze_with_every_input_supplied_is_clean(role, monkeypatch):
    reg, ctx = _full_freeze_ctx(role, monkeypatch)
    out = R.validate(reg, ctx)
    assert out == [] and out.unchecked == [] and out.verdict == "clean"


def test_a_freeze_whose_inputs_are_missing_is_unknown_not_clean():
    out = R.validate(freeze_reg("g0"), freeze_ctx("g0"))
    assert out == [] and out.verdict == "unknown"
    text = " | ".join(out.unchecked)
    assert "was not fetched" in text  # the round, so the instant rests on an unverified signature
    assert "carried log" in text and "was not supplied" in text
    assert "runs list" in text
    assert "evaluator" in text and "hash to the definitions registration's values is UNKNOWN" in text
    # A freeze whose schedule is not known is unknown, not void.
    known = known_programme()
    del known[SCHED_ID]
    out = R.validate(freeze_reg("g1"), R.Context(created_at=in_window("g1"), known=known, params=P))
    assert out == [] and out.verdict == "unknown" and "is not known" in out.unchecked[0]


def test_freeze_void_when_its_settle_run_started_outside_the_window(monkeypatch):
    open_, close = schedule.role_window("g1", G0, P)
    for started in (open_ - 1, close):
        settle_run = {"run_id": 11, "run_attempt": 1, "head_sha": EVAL, "started_at": iso(started),
                      "week_start": schedule.role_week("g1", G0, P)[0], "html_url": "u"}
        _, body = R.build_freeze(**dict(_freeze_kwargs("g1"), round_number=schedule.drawing_round("g1", G0, P),
                                        instant=schedule.instant("g1", G0, bytes.fromhex(SIG), P),
                                        settle_run=settle_run, land=None))
        assert any("settle run started at" in r for r in R.validate(R.parse(body), freeze_ctx("g1")))


@pytest.mark.parametrize("change, expect", [
    ({"in_window": False}, "did not start in its role's freeze window"),
    ({"github_sha": "f" * 40}, "not settle_run.head_sha"),
    ({"github_ref": "refs/heads/main"}, "not a tag"),
    ({"github_run_id": "12"}, "not settle run 11's"),
])
def test_freeze_void_when_its_carried_log_is_not_the_named_runs_read(change, expect, monkeypatch):
    reg, ctx = _full_freeze_ctx("g1", monkeypatch, log=change)
    reasons = R.validate(reg, ctx)
    assert any(expect in r for r in reasons), reasons


def test_freeze_names_the_first_completed_run_and_every_earlier_failed_one(monkeypatch):
    reg, ctx = _full_freeze_ctx("g1", monkeypatch, runs=_runs("g1", (9, 10, "success"), (11, 60, "success")))
    assert any("not the first completed one (9)" in r for r in R.validate(reg, ctx))
    reg, ctx = _full_freeze_ctx("g1", monkeypatch, runs=_runs("g1", (8, 5, "cancelled"), (10, 30, "failure"),
                                                              (11, 60, "success")))
    assert any("failed_runs omits" in r and "'8'" in r for r in R.validate(reg, ctx))
    # A run started outside the window is not the role's, and a later completed one changes nothing.
    reg, ctx = _full_freeze_ctx("g1", monkeypatch, runs=_runs("g1", (7, -5, "success"), (10, 30, "failure"),
                                                              (11, 60, "success"), (12, 90, "success")))
    assert R.validate(reg, ctx).verdict == "clean"
    reg, ctx = _full_freeze_ctx("g1", monkeypatch, runs=_runs("g1", (10, 30, "failure")))
    assert any("no completed run" in r for r in R.validate(reg, ctx))


def test_g0s_evaluator_files_must_hash_to_the_definitions_registration(monkeypatch):
    reg, ctx = _full_freeze_ctx("g0", monkeypatch)
    ctx.evaluator_files = dict(ctx.evaluator_files, **{"SEAL.md": "0" * 64})
    assert any("do not hash to the definitions registration's values: ['SEAL.md']" in r
               for r in R.validate(reg, ctx))
    del ctx.known[DEF_ID]
    out = R.validate(reg, ctx)
    assert out == [] and any("UNKNOWN" in u for u in out.unchecked)


def test_a_later_roles_freeze_is_checked_against_the_g0_freeze_that_stood(monkeypatch):
    reg, ctx = _full_freeze_ctx("g1", monkeypatch)
    other = str(uuid.UUID(int=99, version=4))
    ctx.known[F0] = R.Known(ctx.known[F0].reg, ctx.known[F0].created_at,
                            R.Standing(R.StandingState.SUPERSEDED_BEFORE, "x"))
    ctx.known[other] = R.Known(freeze_reg("g0", head_sha="f" * 40) | {"evaluator": "f" * 40},
                               in_window("g0"), STOOD)
    # The superseded g0 freeze is skipped; the one that stood names another evaluator.
    assert any("evaluator commit g0's freeze names" in r for r in R.validate(reg, ctx))
    # Two that stood: ambiguous, so unchecked rather than a guess.
    ctx.known[F0] = R.Known(ctx.known[F0].reg, ctx.known[F0].created_at, STOOD)
    out = R.validate(reg, ctx)
    assert out == [] and any("2 g0 freezes" in u for u in out.unchecked)
    # Standing not decided: not the role's freeze either.
    del ctx.known[other]
    ctx.known[F0] = R.Known(ctx.known[F0].reg, ctx.known[F0].created_at)
    out = R.validate(reg, ctx)
    assert out == [] and any("none of them known to have stood" in u for u in out.unchecked)


# --- run ------------------------------------------------------------------------------------


@pytest.mark.parametrize("purpose", ["calibration", "interim", "verdict"])
def test_a_run_naming_its_purposes_arms_with_a_late_enough_round_stands(purpose):
    reg, created = run_reg(purpose)
    ctx = R.Context(created_at=created, known=known_programme(), params=P, image_digest="sha256:" + "c" * 64)
    assert R.validate(reg, ctx) == []


def test_run_void_reasons():
    known = known_programme()
    ctx = lambda created, **kw: R.Context(created_at=created, known=known, params=P, **kw)

    reg, created = run_reg("interim", arms=[{"label": "g0", "freeze_registration": F0},
                                            {"label": "g1", "freeze_registration": F1}])
    assert any("are not the ones" in r for r in R.validate(reg, ctx(created)))

    reg, created = run_reg("calibration", arms=[{"label": "g0", "freeze_registration": F0},
                                                {"label": "g0-noise", "freeze_registration": F1},
                                                {"label": "g0-regress", "freeze_registration": F0}])
    assert any("not g0's freeze" in r for r in R.validate(reg, ctx(created)))

    reg, created = run_reg()
    early = drand.earliest_round(created, P) - 1
    reg, created = run_reg(rnd=early, created=created)
    assert any("earlier than the earliest" in r for r in R.validate(reg, ctx(created)))

    reg, created = run_reg(fallback=1)
    assert any("fallback pulse time" in r for r in R.validate(reg, ctx(created)))

    reg, created = run_reg(evaluator="f" * 40)
    assert any("evaluator" in r for r in R.validate(reg, ctx(created)))

    close = newest_close(("g0",))
    before = close - (close - P["run"]["pool_cutoff_anchor"]) % INTERVAL
    reg, created = run_reg(cutoff=before, created=close + 10 * 86400)
    assert any("not after the newest arm's window closed" in r for r in R.validate(reg, ctx(created)))

    reg, created = run_reg(cutoff=next(schedule.pool_cutoffs(close, P)) + 1)
    assert any("lattice" in r for r in R.validate(reg, ctx(created)))

    reg, created = run_reg()
    assert any("image" in r for r in R.validate(reg, ctx(created, image_digest="sha256:" + "d" * 64)))


def test_retrospective_and_closing():
    created = G0 + 0.5
    rnd = drand.named_round(int(created), P)
    _, body = R.build_retrospective(prediction_sha256=H, round_number=rnd, fallback_pulse_time=drand.round_time(rnd, P))
    retro = R.parse(body)
    assert R.validate(retro, R.Context(created_at=created, params=P)) == []
    assert R.validate(retro, R.Context(created_at=created + 3600, params=P)) != []

    run, run_created = run_reg()
    known = dict(known_programme(), **{RUN_ID: R.Known(run, run_created)})
    drand_close = R.parse(R.build_closing(registration=RUN_ID, outputs={"scores.json": H},
                                          beacon={"source": "drand", "round": run["round"], "signature": SIG})[1])
    out = R.validate(drand_close, R.Context(created_at=run_created + 9 * 86400, known=known, params=P))
    assert out == [] and out.verdict == "unknown" and "not verified" in out.unchecked[0]
    wrong = R.parse(R.build_closing(registration=RUN_ID, outputs={"scores.json": H},
                                    beacon={"source": "drand", "round": run["round"] + 1, "signature": SIG})[1])
    assert R.validate(wrong, R.Context(created_at=run_created, known=known, params=P)) != []
    out = R.validate(drand_close, R.Context(created_at=run_created, params=P))
    assert out == [] and out.verdict == "unknown" and "is not known" in out.unchecked[0]


def test_a_drand_close_verifies_its_round_when_the_round_is_in_context():
    vector = json.loads((ROOT / P["vectors"]["drand_round_file"]).read_text(encoding="utf-8"))
    number = vector["round"]
    run, run_created = run_reg(rnd=number, created=drand.round_time(number, P) - 2 * 86400)
    known = {RUN_ID: R.Known(run, run_created)}
    close = lambda sig: R.parse(R.build_closing(registration=RUN_ID, outputs={"scores.json": H},
                                                beacon={"source": "drand", "round": number, "signature": sig})[1])
    ctx = lambda rounds: R.Context(created_at=run_created + 86400 * 3, known=known, params=P, rounds=rounds)
    assert R.validate(close(vector["signature"]), ctx({number: vector})).verdict == "clean"
    assert any("not the one the pinned chain serves" in r for r in R.validate(close(SIG), ctx({number: vector})))
    sig = bytearray(bytes.fromhex(vector["signature"]))
    sig[40] ^= 0x01
    tampered = dict(vector, signature=sig.hex(), randomness=hashlib.sha256(bytes(sig)).hexdigest())
    assert any("does not verify" in r for r in R.validate(close(sig.hex()), ctx({number: tampered})))


NIST_BEACON = dict(source="nist", pulse_index=2054216, output_value="aa" * 64, certificate_id="bb" * 64)


def _settle_log(run_id: int, rnd: int, *, any_verifies: bool, registration: str = RUN_ID, sha: str = EVAL,
                ref: str = "refs/tags/evaluator-1", attempt: str = "1") -> bytes:
    return json.dumps({"mode": "settle", "registration": registration, "round": rnd, "any_verifies": any_verifies,
                       "github": {"github_run_id": str(run_id), "github_run_attempt": attempt, "github_sha": sha,
                                  "github_ref": ref}}).encode()


def _settle_entry(run_id: int, started: float, rnd: int, log: bytes, **change) -> dict:
    return {"run_id": run_id, "started_at": iso(started), "mode": "settle", "registration": RUN_ID, "round": rnd,
            "head_sha": EVAL, "conclusion": "success",
            "log": {"sha256": hashlib.sha256(log).hexdigest(), "path": f"settle/{run_id}.json"},
            "attestation": {"sha256": H, "path": f"settle/{run_id}.bundle"}, **change}


def _gh(entry: dict) -> dict:
    """GitHub's record of a settle run, as seal.registrations.github_settle_run normalises the runs API."""
    return {k: entry.get(k) for k in ("run_id", "started_at", "mode", "registration", "round", "head_sha",
                                      "conclusion")}


def _nist_close(*, runs=None, logs=None, reads=None, created_at=None, pulse=None, listed=None):
    """A NIST-seeded close of the run registration and a context holding every input it reads."""
    run, run_created = run_reg()
    rnd = run["round"]
    open_, close = schedule.settle_window(rnd, P)
    if runs is None:
        log = _settle_log(3, rnd, any_verifies=False)
        runs, logs = [_settle_entry(3, open_ + 60, rnd, log)], {hashlib.sha256(log).hexdigest(): log}
    allowed = schedule.fallback_allowed_from(rnd, P)
    reads = reads if reads is not None else [{"time": iso(allowed + 5), "outcome": "http_503"}]
    reg = R.parse(R.build_closing(registration=RUN_ID, outputs={"scores.json": H}, beacon=NIST_BEACON,
                                  settle_runs=runs, drand_reads=reads)[1])
    ctx = R.Context(created_at=close if created_at is None else created_at,
                    known=dict(known_programme(), **{RUN_ID: R.Known(run, run_created)}), params=P,
                    logs=logs or {}, nist_pulse={"pulseIndex": 2054216, "outputValue": "AA" * 64} if pulse is None
                    else pulse, settle_runs=[_gh(r) for r in runs] if listed is None else listed)
    return reg, ctx, rnd, (open_, close)


def test_a_nist_close_with_every_input_supplied_is_clean():
    reg, ctx, _, _ = _nist_close()
    out = R.validate(reg, ctx)
    assert out == [] and out.verdict == "clean"


def test_a_nist_close_is_void_for_each_section_4_reason():
    reg, ctx, rnd, (open_, close) = _nist_close()
    ctx.created_at = close - 1
    assert any("before the settle window closed" in r for r in R.validate(reg, ctx))

    reg, ctx, _, _ = _nist_close(pulse={"pulseIndex": 2054217, "outputValue": "AA" * 64})
    assert any("not the one section 4 selects" in r for r in R.validate(reg, ctx))

    allowed = schedule.fallback_allowed_from(rnd, P)
    reg, ctx, _, _ = _nist_close(reads=[{"time": iso(allowed - 5), "outcome": "http_503"},
                                        {"time": iso(allowed + 5), "outcome": "verified"}])
    assert any("fallback_wait_seconds" in r for r in R.validate(reg, ctx))

    log = _settle_log(3, rnd, any_verifies=False)
    late = [_settle_entry(3, close + 1, rnd, log)]
    reg, ctx, _, _ = _nist_close(runs=late, logs={hashlib.sha256(log).hexdigest(): log})
    assert any("no counting settle run" in r for r in R.validate(reg, ctx))

    log3 = _settle_log(3, rnd, any_verifies=False)
    reg, ctx, _, _ = _nist_close(listed=[_gh(_settle_entry(3, open_ + 60, rnd, log3)),
                                         _gh(_settle_entry(2, open_ + 30, rnd, log3, mode="freeze"))])
    assert any("omits runs GitHub started in the window: ['2']" in r for r in R.validate(reg, ctx))


def test_the_counting_runs_are_built_from_githubs_record_not_the_closings_fields():
    """A closing that misstates a run (here: calls GitHub's first counting run a freeze run, so that by its
    own fields a later run, whose drand read failed, would decide) is void for the misstatement, and the
    settling read is still decided from GitHub's record: run 4 decides, and its verifying read voids the
    NIST outputs."""
    run, _ = run_reg()
    rnd = run["round"]
    open_, _ = schedule.settle_window(rnd, P)
    verified = _settle_log(4, rnd, any_verifies=True)
    unverified = _settle_log(5, rnd, any_verifies=False)
    logs = {hashlib.sha256(b).hexdigest(): b for b in (verified, unverified)}
    truth = [_settle_entry(4, open_ + 60, rnd, verified), _settle_entry(5, open_ + 600, rnd, unverified)]
    claimed = [dict(truth[0], mode="freeze"), truth[1]]
    reg, ctx, _, _ = _nist_close(runs=claimed, logs=logs, listed=[_gh(r) for r in truth])
    reasons = R.validate(reg, ctx)
    assert any("settle run 4 as the closing records it differs from GitHub's record: mode 'freeze'" in r
               for r in reasons)
    assert any("settle run 4 logged the drand round verifying" in r for r in reasons)
    # A closing that leaves GitHub's first counting run out altogether is void for the omission, and the
    # read is still run 4's.
    reg, ctx, _, _ = _nist_close(runs=[truth[1]], logs=logs, listed=[_gh(r) for r in truth])
    reasons = R.validate(reg, ctx)
    assert any("omits runs GitHub started in the window: ['4']" in r for r in reasons)
    # A run GitHub does not list at all.
    ghost = _settle_entry(9, open_ + 30, rnd, unverified)
    reg, ctx, _, _ = _nist_close(runs=[ghost, *truth], logs=logs, listed=[_gh(r) for r in truth])
    assert any("names settle run 9, which GitHub's record does not list" in r for r in R.validate(reg, ctx))
    # Every other field is compared too: the commit, the start and the conclusion.
    for field, value in (("head_sha", "f" * 40), ("started_at", iso(open_ + 61)), ("conclusion", "failure"),
                         ("round", rnd + 1), ("registration", CLOSE_ID)):
        reg, ctx, _, _ = _nist_close(runs=[dict(truth[0], **{field: value}), truth[1]], logs=logs,
                                     listed=[_gh(r) for r in truth])
        assert any(f"differs from GitHub's record: {field}" in r for r in R.validate(reg, ctx)), field


def test_without_githubs_record_the_settling_read_is_unchecked():
    reg, ctx, _, _ = _nist_close()
    ctx.settle_runs = None
    out = R.validate(reg, ctx)
    assert out == [] and out.verdict == "unknown"
    assert any("GitHub's record" in u and "UNKNOWN" in u for u in out.unchecked)


def test_github_settle_run_reads_the_inputs_from_the_run_name():
    title = f"settle-dispatch mode=settle registration={RUN_ID} round=6708597 role= week_start="
    api = {"id": 77, "head_sha": EVAL, "run_started_at": "2026-12-16T00:00:05Z", "created_at": "2026-12-16T00:00:00Z",
           "status": "completed", "conclusion": "success", "event": "workflow_dispatch", "display_title": title}
    got = R.github_settle_run(api)
    # started_at is GitHub's created_at (the dispatch time a re-run does not move), never run_started_at.
    assert (got["run_id"], got["mode"], got["registration"], got["round"], got["head_sha"], got["conclusion"],
            got["started_at"], got["run_started_at"]) == (77, "settle", RUN_ID, 6708597, EVAL, "success",
                                                          "2026-12-16T00:00:00Z", "2026-12-16T00:00:05Z")
    for bad in (dict(api, display_title=title + " "), dict(api, display_title="Settle"),
                dict(api, event="push"), dict(api, display_title=title.replace("settle ", "settle  "))):
        assert R.github_settle_run(bad)["mode"] is None  # unreadable, never guessed
    # The workflow's run-name renders exactly the form the pattern reads.
    workflow = (ROOT / ".github" / "workflows" / "settle.yml").read_text(encoding="utf-8")
    assert ('run-name: "settle-dispatch mode=${{ inputs.mode }} registration=${{ inputs.registration }} '
            'round=${{ inputs.round }} role=${{ inputs.role }} week_start=${{ inputs.week_start }}"') in workflow


def test_settle_decision_reads_githubs_first_counting_run():
    run, _ = run_reg()
    rnd = run["round"]
    open_, _ = schedule.settle_window(rnd, P)
    verified = _settle_log(4, rnd, any_verifies=True)
    runs = [_gh(_settle_entry(4, open_ + 60, rnd, verified))]
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=runs, attested_log=lambda r: verified, p=P)
    assert d["state"] == "read" and d["any_verifies"] is True and d["run_id"] == 4
    assert R.settle_decision(RUN_ID, rnd, EVAL, github_runs=None, attested_log=lambda r: verified,
                             p=P)["state"] == "unknown"
    assert R.settle_decision(RUN_ID, rnd, EVAL, github_runs=runs, attested_log=lambda r: None,
                             p=P)["state"] == "unknown"
    assert R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[], attested_log=lambda r: None,
                             p=P)["state"] == "no_settling_read"


def test_a_run_at_another_commit_is_set_aside_before_its_inputs_are_read():
    """A8: a run GitHub recorded at another commit never counts and never makes the decision UNKNOWN,
    even with a title that does not parse; one AT the evaluator whose title does not parse, created no
    later than the first counting run, voids the close (never UNKNOWN)."""
    run, _ = run_reg()
    rnd = run["round"]
    open_, _ = schedule.settle_window(rnd, P)
    good = _settle_log(4, rnd, any_verifies=False)
    counting = _gh(_settle_entry(4, open_ + 60, rnd, good))
    foreign = dict(_gh(_settle_entry(3, open_ + 10, rnd, good)), head_sha="f" * 40, mode=None, registration=None,
                   round=None)
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[foreign, counting], attested_log=lambda r: good, p=P)
    assert d["state"] == "read" and d["run_id"] == 4
    unparsed = dict(foreign, head_sha=EVAL)
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[unparsed, counting], attested_log=lambda r: good, p=P)
    assert d["state"] == "void" and "['3']" in d["why"]
    # The closing that carries such a run is void, not unknown.
    log3 = _settle_log(3, rnd, any_verifies=False)
    entry3 = dict(_settle_entry(3, open_ + 10, rnd, log3, mode=None, registration=None, round=None),
                  log=None, attestation=None)
    reg, ctx, _, _ = _nist_close(runs=[entry3, _settle_entry(4, open_ + 60, rnd, good)],
                                 logs={hashlib.sha256(good).hexdigest(): good})
    out = R.validate(reg, ctx)
    assert out.verdict == "void" and any("which run decides cannot be shown" in r for r in out)
    # A run created after the first counting run decides nothing either way.
    later = dict(unparsed, started_at=iso(open_ + 600))
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[later, counting], attested_log=lambda r: good, p=P)
    assert d["state"] == "read"


def test_a_re_run_attempt_is_never_the_read():
    """A6: GitHub's record is read as attempt 1 (seal.settle.github_settle_runs); a run whose record is a
    later attempt is unreadable, and a log written by a later attempt is not the run's read."""
    run, _ = run_reg()
    rnd = run["round"]
    open_, _ = schedule.settle_window(rnd, P)
    good = _settle_log(4, rnd, any_verifies=False)
    counting = _gh(_settle_entry(4, open_ + 60, rnd, good))
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[dict(counting, run_attempt=2)],
                          attested_log=lambda r: good, p=P)
    assert d["state"] == "void"
    second = _settle_log(4, rnd, any_verifies=False, attempt="2")
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[dict(counting, run_attempt=1)],
                          attested_log=lambda r: second, p=P)
    assert d["state"] == "unknown" and "attempt '2'" in d["why"]
    # Runs are ordered and windowed by GitHub's created_at (`started_at`), not by when an attempt started.
    api = {"id": 5, "head_sha": EVAL, "created_at": iso(open_ - 30), "run_started_at": iso(open_ + 30),
           "run_attempt": 1, "status": "completed", "conclusion": "success", "event": "workflow_dispatch",
           "display_title": f"settle-dispatch mode=settle registration={RUN_ID} round={rnd} role= week_start="}
    assert R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[R.github_settle_run(api)],
                             attested_log=lambda r: good, p=P)["state"] == "no_settling_read"


def test_a_closing_carries_githubs_values_verbatim():
    """A9: a value GitHub's record does not give stays None in the closing, and compares equal only to None."""
    assert R.settle_run_differences({"mode": None, "registration": None, "round": None, "head_sha": EVAL,
                                     "started_at": iso(G0)},
                                    {"mode": None, "registration": None, "round": None, "head_sha": EVAL,
                                     "started_at": iso(G0)}) == []
    assert R.settle_run_differences({"mode": "settle", "registration": None, "round": None, "head_sha": EVAL,
                                     "started_at": iso(G0)},
                                    {"mode": None, "registration": None, "round": None, "head_sha": EVAL,
                                     "started_at": iso(G0)})


def test_the_first_counting_settle_run_decides_and_a_verified_drand_read_voids_the_nist_outputs():
    run, _ = run_reg()
    rnd = run["round"]
    open_, _ = schedule.settle_window(rnd, P)
    verified = _settle_log(4, rnd, any_verifies=True)
    unverified = _settle_log(5, rnd, any_verifies=False)
    foreign_log = _settle_log(2, rnd, any_verifies=False, registration=CLOSE_ID)
    logs = {hashlib.sha256(b).hexdigest(): b for b in (verified, unverified, foreign_log)}
    runs = [
        _settle_entry(5, open_ + 600, rnd, unverified),  # listed first, started later: does not decide
        _settle_entry(4, open_ + 60, rnd, verified),  # the first counting run: its drand read verified
        _settle_entry(2, open_ + 10, rnd, foreign_log, registration=CLOSE_ID),  # another registration's: no count
        _settle_entry(1, open_ + 5, rnd, unverified, mode="freeze"),  # freeze mode never counts
    ]
    reg, ctx, _, _ = _nist_close(runs=runs, logs=logs)
    reasons = R.validate(reg, ctx)
    assert any("settle run 4 logged the drand round verifying" in r and "decide nothing" in r for r in reasons)
    # The same runs with the first one's read failing: the NIST outputs count.
    runs[1] = _settle_entry(4, open_ + 60, rnd, _settle_log(4, rnd, any_verifies=False))
    logs[runs[1]["log"]["sha256"]] = _settle_log(4, rnd, any_verifies=False)
    reg, ctx, _, _ = _nist_close(runs=runs, logs=logs)
    assert R.validate(reg, ctx).verdict == "clean"
    # A first counting run that ended first: no settling read.
    runs[1] = dict(runs[1], conclusion="cancelled")
    reg, ctx, _, _ = _nist_close(runs=runs, logs=logs)
    assert any("ended cancelled" in r for r in R.validate(reg, ctx))


def test_a_nist_close_whose_inputs_are_missing_is_unknown():
    reg, ctx, _, _ = _nist_close()
    ctx.logs, ctx.nist_pulse, ctx.settle_runs = {}, None, None
    out = R.validate(reg, ctx)
    assert out == [] and out.verdict == "unknown"
    text = " | ".join(out.unchecked)
    assert "pulse" in text and "GitHub's record" in text
    reg, ctx, _, _ = _nist_close()
    ctx.logs = {}
    out = R.validate(reg, ctx)
    assert out == [] and any("log was not supplied" in u for u in out.unchecked)
    # A carried log that is not the run's own read decides nothing either way: void.
    rnd = reg["settle_runs"][0]["round"]
    log = _settle_log(3, rnd, any_verifies=False, ref="refs/heads/main")
    open_ = schedule.settle_window(rnd, P)[0]
    reg, ctx, _, _ = _nist_close(runs=[_settle_entry(3, open_ + 60, rnd, log)],
                                 logs={hashlib.sha256(log).hexdigest(): log})
    assert any("is not that run's settling read" in r for r in R.validate(reg, ctx))


def test_a_closing_settle_run_must_record_what_decides_whether_it_counts():
    with pytest.raises(R.RegistrationError, match="each settle run needs"):
        R.build_closing(registration=RUN_ID, outputs={"a": H}, beacon=NIST_BEACON,
                        settle_runs=[{"run_id": 3, "started_at": iso(G0), "attestation": {"sha256": H, "path": "a"}}])


def test_validators_report_unchecked_inputs_instead_of_passing():
    reg = definitions()
    out = R.validate(reg, R.Context(created_at=0, params=P))
    assert out == [] and out.verdict == "unknown"
    out = R.validate(schedule_reg(), R.Context(created_at=G0 - P["freeze"]["schedule_notice_seconds"], params=P))
    assert out == [] and out.verdict == "unknown" and "definitions registration" in out.unchecked[0]
    run, created = run_reg()
    out = R.validate(run, R.Context(created_at=created, known=known_programme(), params=P))
    assert out == [] and out.verdict == "unknown" and "image" in out.unchecked[0]
    out = R.validate(run, R.Context(created_at=created, params=P, image_digest="sha256:" + "c" * 64))
    assert out == [] and any("is not known" in u for u in out.unchecked)


# --- the STATUS.md mirror ---------------------------------------------------------------------


def test_status_mirror_line_round_trips():
    line = R.status_mirror_line("freeze", F0, H)
    assert line == f"registration: freeze {F0} sha256={H}"
    assert R.parse_mirror_line(line) == {"kind": "freeze", "id": F0, "sha256": H}
    assert R.parse_mirror_line("registration: nonsense " + F0 + " sha256=" + H) is None
    assert R.parse_mirror_line("prose") is None


def test_the_mirror_line_counts_as_first_committed_not_as_it_reads_now(tmp_path):
    repo = tmp_path / "notes"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True)
    git("init", "-q", "-b", "main")
    status = repo / R.STATUS_PATH
    status.parent.mkdir(parents=True)
    status.write_text("# STATUS\n", encoding="utf-8")
    commit = lambda m: (git("add", "."), git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", m))
    commit("start")
    first, later = "1" * 64, "2" * 64
    status.write_text(f"# STATUS\n{R.status_mirror_line('run', RUN_ID, first)}\n", encoding="utf-8")
    commit("mirror")
    status.write_text(f"# STATUS\n{R.status_mirror_line('run', RUN_ID, later)}\n", encoding="utf-8")
    commit("rewrite")
    assert R.first_mirror_sha256(repo, RUN_ID, ref="main") == first
    assert R.first_mirror_sha256(repo, F0, ref="main") is None


def _notes_repo(tmp_path):
    repo = tmp_path / "notes"
    repo.mkdir(parents=True)
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True)
    git("init", "-q", "-b", "main")
    commit = lambda m: (git("add", "."), git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", m))
    return repo, commit


def _publish(repo, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if rel == R.STATUS_PATH:
            old = path.read_text(encoding="utf-8") if path.exists() else "# STATUS\n"
            text = old + text + "\n"
        path.write_bytes(text.encode("utf-8"))


def test_mirror_files_publish_the_line_and_the_body_read_back_at_their_first_commit(tmp_path):
    title, body = R.build_definitions(C1, {"DEFINITIONS.md": H, "THRESHOLDS.toml": H, "SEAL.md": H})
    files = R.mirror_files("definitions", F0, title, body)
    assert files == {R.STATUS_PATH: R.status_mirror_line("definitions", F0, R.body_sha256(body)),
                     f"ledgers/horizon/registrations/{F0}.md": body}
    with pytest.raises(R.RegistrationError):
        R.mirror_files("run", F0, title, body)
    repo, commit = _notes_repo(tmp_path)
    _publish(repo, files)
    commit("mirror")
    mirror = R.DevNotesMirror(repo, ref="main")
    assert mirror.body(F0) == body and mirror.ids("definitions") == [F0] and mirror.ids("run") == []
    assert mirror.committed_at(F0) is not None
    # A later rewrite of the body file changes nothing: the first commit is what is read.
    (repo / f"ledgers/horizon/registrations/{F0}.md").write_text(body + "edited\n", encoding="utf-8")
    commit("rewrite")
    assert R.DevNotesMirror(repo, ref="main").body(F0) == body
    # A body first committed with other bytes than the line's sha256 is refused, never used.
    repo2, commit2 = _notes_repo(tmp_path / "2")
    _publish(repo2, {R.STATUS_PATH: files[R.STATUS_PATH], f"ledgers/horizon/registrations/{F0}.md": body + "x"})
    commit2("bad")
    m2 = R.DevNotesMirror(repo2, ref="main")
    assert m2.body(F0) is None and any("hashes to its first mirror line's sha256" in n for n in m2.notes)
    assert R.DevNotesMirror(repo2, ref="main").body(CLOSE_ID) is None  # never mirrored


def test_the_body_is_the_earliest_commit_that_verifies_not_only_the_first(tmp_path):
    """A5: a body first committed with other bytes, then corrected to the bytes the first mirror line
    carries, reads at the correction; a later rewrite to other bytes changes nothing."""
    title, body = R.build_definitions(C1, {"DEFINITIONS.md": H, "THRESHOLDS.toml": H, "SEAL.md": H})
    files = R.mirror_files("definitions", F0, title, body)
    path = f"ledgers/horizon/registrations/{F0}.md"
    repo, commit = _notes_repo(tmp_path)
    _publish(repo, {R.STATUS_PATH: files[R.STATUS_PATH], path: body + "x"})
    commit("bad bytes first")
    (repo / path).write_bytes(body.encode("utf-8"))
    commit("corrected")
    fixed = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / path).write_bytes((body + "later\n").encode("utf-8"))
    commit("rewritten after")
    m = R.DevNotesMirror(repo, ref="main")
    assert m.body(F0) == body and m.body_commit(F0) == fixed
    assert any("the earliest that does" in n for n in m.notes)


def test_execution_lines_are_read_from_the_mirror_history(tmp_path):
    repo, commit = _notes_repo(tmp_path)
    one = R.execution_mirror_line(RUN_ID, "a" * 32, "nist")
    two = R.execution_mirror_line(RUN_ID, "b" * 32, "drand")
    _publish(repo, {R.STATUS_PATH: one})
    commit("one")
    _publish(repo, {R.STATUS_PATH: two})
    commit("two")
    _publish(repo, {R.STATUS_PATH: R.execution_mirror_line(CLOSE_ID, "c" * 32, "drand")})
    commit("other")
    got = R.DevNotesMirror(repo, ref="main").executions(RUN_ID)
    assert [(x["execution"], x["source"]) for x in got] == [("a" * 32, "nist"), ("b" * 32, "drand")]
    assert R.parse_execution_line(one) == {"registration": RUN_ID, "execution": "a" * 32, "source": "nist"}
    with pytest.raises(R.RegistrationError):
        R.execution_mirror_line(RUN_ID, "a" * 32, "other")


def test_resolve_remote_main_reads_the_remote_never_a_local_ref(tmp_path):
    remote, commit = _notes_repo(tmp_path / "remote")
    _publish(remote, {R.STATUS_PATH: "x"})
    commit("one")
    head = subprocess.run(["git", "-C", str(remote), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True, capture_output=True)
    _publish(remote, {R.STATUS_PATH: "y"})
    commit("two")
    newer = subprocess.run(["git", "-C", str(remote), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert newer != head
    # The clone's origin/main still names the old commit; the remote's main is what is read, fetched.
    assert R.resolve_remote_main(clone) == newer
    assert subprocess.run(["git", "-C", str(clone), "cat-file", "-e", newer]).returncode == 0
    subprocess.run(["git", "-C", str(clone), "remote", "set-url", "origin", str(tmp_path / "nowhere")], check=True)
    with pytest.raises(R.MirrorError):
        R.resolve_remote_main(clone)


def test_list_by_key_sends_no_topic_and_reads_only_live_heads():
    fake = FakeCoord()
    seen = []

    def transport(method, url, headers, body):
        seen.append(url)
        return fake(method, url, headers, body)
    c = R.CoordFindings(base_url="https://coord.example", token=lambda: "device-jwt", transport=transport)
    fake.add(F0, "one", G0, resource_keys=["k:1"])
    fake.add(CLOSE_ID, "two", G0 + 1, resource_keys=["k:2"])
    assert [r["finding_id"] for r in c.list_by_key("k:1")] == [F0]
    assert "topic=" not in seen[-1]
    fake.add(RUN_ID, "fix", G0 + 2, supersedes=F0, resource_keys=["k:3"])
    assert c.list_by_key("k:1") == []  # superseded: no longer listed
    fake.available = False
    with pytest.raises(R.CoordError, match="UNKNOWN"):
        c.list_by_key("k:1")
    fake.available = True
    for n in range(3):
        fake.add(str(uuid.uuid4()), "x", G0, resource_keys=["k:many"])
    with pytest.raises(R.CoordError, match="truncated"):
        c.list_by_key("k:many", limit=3)


# --- the coord door ---------------------------------------------------------------------------


class FakeCoord:
    """Coord's /coord/agent-findings, by-id reads hiding a superseded row and naming its correction.

    A finding can be superseded more than once; as coord's `superseded_by()` does
    (findings.rs: `ORDER BY s.created_at DESC LIMIT 1`), a by-id read names only
    the NEWEST of its correctors.
    """

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.correctors: dict[str, list[str]] = {}  # superseded id -> every correcting id
        self.created: dict[str, float] = {}
        self.available = True
        self.posted: list[dict] = []
        self.tamper = False
        self.dedup = False
        self.clock = lambda: G0  # the created_at a POST gets

    def add(self, fid: str, body: str, created: float, supersedes: str | None = None,
            resource_keys: list | None = None) -> None:
        self.rows[fid] = {"finding_id": fid, "body": body, "title": "t", "created_at": iso(created),
                          "topic": R.TOPIC, "kind": R.FINDING_KIND, "resource_keys": list(resource_keys or [])}
        self.created[fid] = created
        if supersedes:
            self.correctors.setdefault(supersedes, []).append(fid)

    def superseded_by(self, fid: str) -> str | None:
        by = self.correctors.get(fid)
        return max(by, key=lambda c: self.created[c]) if by else None

    def __call__(self, method, url, headers, body):
        assert headers["Authorization"] == "Bearer device-jwt"
        if method == "POST":
            assert url.endswith("/coord/agent-findings")
            payload = json.loads(body)
            self.posted.append(payload)
            fid = str(uuid.uuid4())
            self.add(fid, payload["body"] + ("x" if self.tamper else ""), self.clock(),
                     resource_keys=payload.get("resource_keys"))
            self.rows[fid]["title"] = payload.get("title", "t")
            finding = dict(self.rows[fid], **({"deduplicated": True} if self.dedup else {}))
            return 201, json.dumps({"posted": True, "finding": finding}).encode()
        if "acting_tenant=" in url:  # coord's findings read takes no acting tenant (acting_tenant/http.rs)
            return 400, json.dumps({"error": "acting_tenant_in_query"}).encode()
        if "finding_id=" not in url:  # a list read: live heads under one resource key (findings.rs `recent`)
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            key = query["resource_keys"][0]
            if not self.available:
                return 200, json.dumps({"findings": [], "available": False}).encode()
            rows = [r for fid, r in self.rows.items() if key in r["resource_keys"] and self.superseded_by(fid) is None]
            rows.sort(key=lambda r: r["created_at"], reverse=True)
            return 200, json.dumps({"findings": rows[: int(query["limit"][0])], "available": True,
                                    "resource_keys_applied": 1, "finding_id_applied": None}).encode()
        fid = url.split("finding_id=")[1].split("&")[0]
        if not self.available:
            return 200, json.dumps({"findings": [], "available": False, "finding_id_applied": fid}).encode()
        by = self.superseded_by(fid)
        rows = [self.rows[fid]] if fid in self.rows and by is None else []
        return 200, json.dumps({"count": len(rows), "findings": rows, "available": True,
                                "finding_id_applied": fid, "superseded_by": by}).encode()


def client(fake: FakeCoord) -> R.CoordFindings:
    return R.CoordFindings(base_url="https://coord.example", token=lambda: "device-jwt", transport=fake)


def test_post_reads_back_the_body_it_posted():
    fake = FakeCoord()
    title, body = R.build_definitions(C1, {"DEFINITIONS.md": H, "THRESHOLDS.toml": H, "SEAL.md": H})
    fid = client(fake).post(title, body, ["factory-horizon:definitions"])
    assert fake.rows[fid]["body"] == body
    assert fake.posted[0] == {"title": title, "body": body, "kind": "status", "topic": "factory-horizon",
                              "resource_keys": ["factory-horizon:definitions"]}
    fake.tamper = True
    with pytest.raises(R.CoordError, match="did not read back"):
        client(fake).post(title, body)


def test_an_unavailable_store_or_a_refusal_is_unknown_never_absent():
    fake = FakeCoord()
    fake.available = False
    with pytest.raises(R.CoordError, match="UNKNOWN"):
        client(fake).read(F0)
    refusing = R.CoordFindings(base_url="https://c", token=lambda: "device-jwt",
                               transport=lambda *a: (401, b'{"error":"no"}'))
    with pytest.raises(R.CoordError, match="401"):
        refusing.read(F0)


def test_stood_at():
    S = R.StandingState
    fake = FakeCoord()
    a, b, c, d = ids(4)
    fake.add(a, "body", G0)
    assert R.stood_at(a, G0 + 10, client(fake)).state is S.STOOD

    # Superseded after the instant: coord names only the newest correction, so an earlier one at or
    # before the instant cannot be ruled out. Corrected, not shown before: never "stood".
    fake.add(b, "body", G0 + 100, supersedes=a)
    st = R.stood_at(a, G0 + 10, client(fake))
    assert st.state is S.CORRECTED_UNPROVEN_BEFORE and st.superseded_by == b and "after the instant" in st.reason
    st = R.stood_at(a, G0 + 100, client(fake))  # superseded at the instant: it did not stand
    assert st.state is S.SUPERSEDED_BEFORE and "at or before the instant" in st.reason

    # The correction itself corrected: its time is hidden, its chain bounds it from above.
    fake.add(c, "body", G0 + 200, supersedes=b)
    st = R.stood_at(a, G0 + 10, client(fake))
    assert st.state is S.CORRECTED_UNPROVEN_BEFORE and c in st.reason
    st = R.stood_at(a, G0 + 300, client(fake))  # the chain's head precedes the instant
    assert st.state is S.SUPERSEDED_BEFORE and c in st.reason

    st = R.stood_at(d, G0, client(fake))
    assert st.state is S.UNKNOWN and st.reason.startswith("absent")
    with pytest.raises(TypeError):
        bool(st)  # no truth value to misread
    assert not any(R.Standing(s).stood for s in (S.UNKNOWN, S.SUPERSEDED_BEFORE, S.CORRECTED_UNPROVEN_BEFORE))


def test_stood_at_a_registration_corrected_before_and_again_after_the_instant_is_not_stood():
    """The session that corrects its registration before the round, sees the seed, then corrects it
    again after: coord's by-id read names only the NEWEST correction, which postdates the instant."""
    S = R.StandingState
    fake = FakeCoord()
    reg, early, late = ids(3)
    fake.add(reg, "body", G0)
    fake.add(early, "body", G0 + 50, supersedes=reg)
    st = R.stood_at(reg, G0 + 100, client(fake))
    assert st.state is S.SUPERSEDED_BEFORE and st.superseded_by == early
    fake.add(late, "body", G0 + 500, supersedes=reg)
    assert client(fake).read(reg)["superseded_by"] == late  # coord hides the earlier correction
    st = R.stood_at(reg, G0 + 100, client(fake))
    assert st.state is S.CORRECTED_UNPROVEN_BEFORE and st.superseded_by == late


def test_stood_at_a_chain_that_breaks_or_runs_long_is_corrected_not_shown_before():
    S = R.StandingState
    fake = FakeCoord()
    reg, ghost = ids(2)
    fake.add(reg, "body", G0)
    fake.correctors[reg] = [ghost]  # a correction that reads back as neither a row nor superseded
    fake.created[ghost] = G0 + 1
    st = R.stood_at(reg, G0 + 100, client(fake))
    assert st.state is S.CORRECTED_UNPROVEN_BEFORE and "neither a row nor superseded" in st.reason

    fake = FakeCoord()
    chain = ids(5)
    fake.add(chain[0], "body", G0)
    for prev, nxt in zip(chain, chain[1:]):
        fake.add(nxt, "body", G0 + 1, supersedes=prev)
    st = R.stood_at(chain[0], G0 + 100, client(fake), max_hops=2)
    assert st.state is S.CORRECTED_UNPROVEN_BEFORE and "max_hops" in st.reason


def test_stood_at_is_unknown_when_a_coord_read_fails():
    """A read that fails decides nothing: UNKNOWN, apart from every decided state."""
    S = R.StandingState
    fake = FakeCoord()
    reg, corr = ids(2)
    fake.add(reg, "body", G0)
    fake.add(corr, "body", G0 + 500, supersedes=reg)
    fake.available = False  # coord.findings unavailable: the read raises CoordError
    st = R.stood_at(reg, G0 + 100, client(fake))
    assert st.state is S.UNKNOWN and "failed" in st.reason
    garbled = R.CoordFindings(base_url="https://c", token=lambda: "device-jwt",
                              transport=lambda *a: (502, b"bad gateway"))
    assert R.stood_at(reg, G0 + 100, garbled).state is S.UNKNOWN
    # The first hop reads; the correction's read fails.
    calls = []

    def flaky(method, url, headers, body):
        calls.append(url)
        return fake(method, url, headers, body) if len(calls) == 1 else (503, b"{}")

    fake.available = True
    st = R.stood_at(reg, G0 + 100, R.CoordFindings(base_url="https://c", token=lambda: "device-jwt",
                                                    transport=flaky))
    assert st.state is S.UNKNOWN and corr in st.reason and st.superseded_by == corr


def test_a_deduplicated_post_and_a_non_json_read_are_errors():
    fake = FakeCoord()
    title, body = R.build_definitions(C1, {"DEFINITIONS.md": H, "THRESHOLDS.toml": H, "SEAL.md": H})
    fake.dedup = True
    with pytest.raises(R.CoordError, match="fresh finding"):
        client(fake).post(title, body)
    garbled = R.CoordFindings(base_url="https://c", token=lambda: "device-jwt",
                              transport=lambda *a: (200, b"<html>gateway</html>"))
    with pytest.raises(R.CoordError, match="no JSON"):
        garbled.read(F0)


def test_names_closure_follows_freezes_to_their_schedule_and_definitions():
    fake = FakeCoord()
    fake.add(DEF_ID, R.render("definitions", {k: v for k, v in definitions().items()
                                               if k not in ("schema", "kind")})[1], G0)
    sched = schedule_reg()
    fake.add(SCHED_ID, R.render("schedule", {k: v for k, v in sched.items() if k not in ("schema", "kind")})[1], G0)
    f0 = freeze_reg("g0")
    fake.add(F0, R.render("freeze", {k: v for k, v in f0.items() if k not in ("schema", "kind")})[1], G0)
    run, _ = run_reg()
    closure = R.names_closure(run, client(fake))
    assert set(closure) == {F0, SCHED_ID, DEF_ID}
    assert {k: v["kind"] for k, v in closure.items()} == {F0: "freeze", SCHED_ID: "schedule", DEF_ID: "definitions"}
    assert all(v["reg"] is not None and v["error"] is None for v in closure.values())

    fake.add(str(uuid.uuid4()), "x", G0, supersedes=F0)
    closure = R.names_closure(run, client(fake))
    assert set(closure) == {F0} and closure[F0]["row"] is None and closure[F0]["superseded_by"]

    interim, _ = run_reg("interim")
    closure = R.names_closure(interim, client(fake))
    assert closure[F1]["row"] is None and closure[F1]["superseded_by"] is None


def test_a_closing_carries_the_runs_validity_by_digest():
    validity = {"verdict": "unknown", "sha256": H, "path": "validity.json"}
    closing = R.parse(R.build_closing(registration=RUN_ID, outputs={"validity.json": H},
                                      beacon={"source": "drand", "round": 1, "signature": SIG},
                                      validity=validity)[1])
    assert closing["validity"] == validity
    with pytest.raises(R.RegistrationError, match="validity"):
        R.build_closing(registration=RUN_ID, outputs={"a": H}, beacon={"source": "drand", "round": 1, "signature": SIG},
                        validity=dict(validity, verdict="pass"))


def test_a_run_whose_attempt_github_does_not_serve_is_unknown_not_void():
    """A11: a counting candidate whose `run_attempt` GitHub's record serves as null, created no later than
    any counting run, makes the decision UNKNOWN (never an unreadable run that voids it)."""
    run, _ = run_reg()
    rnd = run["round"]
    open_, _ = schedule.settle_window(rnd, P)
    good = _settle_log(4, rnd, any_verifies=False)
    counting = _gh(_settle_entry(4, open_ + 60, rnd, good))
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[dict(counting, run_attempt=None)],
                          attested_log=lambda r: good, p=P)
    assert d["state"] == "unknown" and "run_attempt" in d["why"]
    unknown_first = dict(counting, run_id=3, started_at=iso(open_ + 10), run_attempt=None)
    d = R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[unknown_first, counting], attested_log=lambda r: good, p=P)
    assert d["state"] == "unknown"
    pending: list = []
    counted, unreadable = R.counting_settle_runs([dict(counting, run_attempt=None)], RUN_ID, rnd, EVAL,
                                                 schedule.settle_window(rnd, P), pending)
    assert counted == [] and unreadable == [] and len(pending) == 1
    # Created after the first counting run, it decides nothing.
    later = dict(counting, run_id=9, started_at=iso(open_ + 600), run_attempt=None)
    assert R.settle_decision(RUN_ID, rnd, EVAL, github_runs=[later, counting], attested_log=lambda r: good,
                             p=P)["state"] == "read"


@pytest.mark.parametrize("base", ["http://coord.example", "https://coord.example/path", "ftp://coord.example",
                                  "https://user@coord.example", "coord.example"])
def test_coord_findings_refuses_a_base_that_is_not_https_host(base, monkeypatch):
    """The device JWT rides every request, so a cleartext or pathful coord base is refused before
    any token is read (a token callable that would fail proves it is never called)."""
    def token():
        raise AssertionError("token read for a refused base")
    with pytest.raises(R.CoordError, match="not https://host"):
        R.CoordFindings(base_url=base, token=token, transport=lambda *a, **k: None)
    monkeypatch.setenv("COORD_HTTP_URL", base)
    with pytest.raises(R.CoordError, match="not https://host"):
        R.CoordFindings(token=token, transport=lambda *a, **k: None)


def test_coord_findings_accepts_https_host_and_port():
    assert R.CoordFindings(base_url="https://coord.example:8443/", token=lambda: "t",
                           transport=lambda *a, **k: None).base_url == "https://coord.example:8443"


def test_the_default_transport_names_its_client_and_follows_no_redirect():
    """coord's edge answers urllib's default `Python-urllib/3.x` 403 (error 1010) on every route; and a redirect
    would carry the bearer to another url."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append((self.path, self.headers.get("User-Agent"), self.headers.get("Authorization")))
            self.send_response(302 if self.path == "/moved" else 200)
            if self.path == "/moved":
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        assert R._urllib_transport("GET", base + "/", {"Authorization": "Bearer t"}, None) == (200, b"{}")
        assert R._urllib_transport("GET", base + "/moved", {"Authorization": "Bearer t"}, None) == (302, b"{}")
    finally:
        server.shutdown()
    assert seen == [(path, "qontinui-factory-evals-seal/1", "Bearer t") for path in ("/", "/moved")]
