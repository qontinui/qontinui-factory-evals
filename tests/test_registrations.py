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
import uuid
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


def freeze_log(role: str, commit: str, instant: int) -> dict:
    start, end = schedule.role_week(role, G0, P)
    return {
        "schema": settle.FREEZE_SCHEMA, "mode": "freeze", "ok": True, "role": role, "week_start": start,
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
        DEF_ID: R.Known(definitions(), G0 - 30 * 86400),
        SCHED_ID: R.Known(schedule_reg(), G0 - 8 * 86400),
        F0: R.Known(freeze_reg("g0"), in_window("g0")),
        F1: R.Known(freeze_reg("g1"), in_window("g1")),
        F2: R.Known(freeze_reg("g2"), in_window("g2")),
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
    assert R.validate(drand_close, R.Context(created_at=run_created + 9 * 86400, known=known, params=P)) == []
    wrong = R.parse(R.build_closing(registration=RUN_ID, outputs={"scores.json": H},
                                    beacon={"source": "drand", "round": run["round"] + 1, "signature": SIG})[1])
    assert R.validate(wrong, R.Context(created_at=run_created, known=known, params=P)) != []

    open_, close = schedule.settle_window(run["round"], P)
    nist = dict(source="nist", pulse_index=2054216, output_value="aa" * 64, certificate_id="bb" * 64)
    settled = [{"run_id": 3, "started_at": iso(open_ + 60), "attestation": {"sha256": H, "path": "a"}}]
    nist_close = R.parse(R.build_closing(registration=RUN_ID, outputs={"scores.json": H}, beacon=nist,
                                         settle_runs=settled)[1])
    assert R.validate(nist_close, R.Context(created_at=close, known=known, params=P)) == []
    assert any("before the settle window closed" in r
               for r in R.validate(nist_close, R.Context(created_at=close - 1, known=known, params=P)))
    unsettled = R.parse(R.build_closing(registration=RUN_ID, outputs={"scores.json": H}, beacon=nist,
                                        settle_runs=[dict(settled[0], started_at=iso(close + 1))])[1])
    assert any("no settle run" in r for r in R.validate(unsettled, R.Context(created_at=close, known=known, params=P)))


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


# --- the coord door ---------------------------------------------------------------------------


class FakeCoord:
    """Coord's /coord/agent-findings, by-id reads hiding a superseded row and naming its correction."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.supersedes: dict[str, str] = {}  # superseded id -> correcting id
        self.available = True
        self.posted: list[dict] = []
        self.tamper = False

    def add(self, fid: str, body: str, created: float, supersedes: str | None = None) -> None:
        self.rows[fid] = {"finding_id": fid, "body": body, "title": "t", "created_at": iso(created),
                          "topic": R.TOPIC, "kind": R.FINDING_KIND}
        if supersedes:
            self.supersedes[supersedes] = fid

    def __call__(self, method, url, headers, body):
        assert headers["Authorization"] == "Bearer device-jwt"
        if method == "POST":
            assert url.endswith("/coord/agent-findings")
            payload = json.loads(body)
            self.posted.append(payload)
            fid = str(uuid.uuid4())
            self.add(fid, payload["body"] + ("x" if self.tamper else ""), G0)
            return 201, json.dumps({"posted": True, "finding": self.rows[fid]}).encode()
        fid = url.split("finding_id=")[1].split("&")[0]
        if not self.available:
            return 200, json.dumps({"findings": [], "available": False, "finding_id_applied": fid}).encode()
        hidden = fid in self.supersedes
        rows = [self.rows[fid]] if fid in self.rows and not hidden else []
        return 200, json.dumps({"count": len(rows), "findings": rows, "available": True,
                                "finding_id_applied": fid,
                                "superseded_by": self.supersedes.get(fid)}).encode()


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
    fake = FakeCoord()
    a, b, c, d = ids(4)
    fake.add(a, "body", G0)
    assert R.stood_at(a, G0 + 10, client(fake))

    fake.add(b, "body", G0 + 100, supersedes=a)  # superseded after the instant: it stood
    stood = R.stood_at(a, G0 + 10, client(fake))
    assert stood and stood.superseded_by == b
    stood = R.stood_at(a, G0 + 100, client(fake))  # superseded at the instant: it did not
    assert not stood and "at or before the instant" in stood.reason

    fake.add(c, "body", G0 + 200, supersedes=b)  # the correction itself corrected: its time is hidden
    stood = R.stood_at(a, G0 + 10, client(fake))
    assert not stood and stood.reason.startswith("unknown")
    assert not R.stood_at(a, G0 + 300, client(fake))  # the chain's head precedes the instant

    stood = R.stood_at(d, G0, client(fake))
    assert not stood and stood.reason.startswith("absent")
    assert not bool(R.Standing(False, "x"))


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
