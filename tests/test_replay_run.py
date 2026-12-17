"""The replay's entry point (replay/run.py; plan Phase 11, its arming line; SEAL.md sections 2 to 7;
DEFINITIONS.md sections 8 and 9).

Everything runs offline: coord is the fake of tests/test_registrations.py (by-id reads hide a
superseded row and name its correction), drand answers from the recorded round 6708597 in
seal/vectors (a real BLS signature, so arming verifies it for real), the NIST fallback answers from
the recorded pulse and certificate, the agent is a Python callable that edits its workspace, the
scorer is the local executor, and qontinui-claude-config is a stand-in repository made here whose
`scripts/harness-probe/materialize-arm.sh` is a Python script run by the test interpreter. No test
needs docker, the network or the private repository.

The programme is coherent: definitions, schedule and the three freezes are built so that every
validator accepts them, the run registration names round 6708597 more than a day after its
`created_at`, and the eligible list hashes to what it registers. So a clean run has no void reason,
and each test that voids or refuses changes one thing.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from replay import calibrate, compare, run as rr, score, verdict
from replay.census import git
from replay.eligibility import list_sha256
from replay.task import task_from_range
from seal import drand, nist, schedule
from seal import registrations as R
from seal.params import load_seal_params, load_thresholds
from seal.seed import derive_seed
from test_registrations import G0, FakeCoord, client, iso

ROOT = Path(__file__).resolve().parent.parent
P = load_seal_params()
ROUND = 6708597
RT = drand.round_time(ROUND, P)  # 2026-12-08T00:15:30Z
ROUND_JSON = json.loads((ROOT / P["vectors"]["drand_round_file"]).read_text(encoding="utf-8"))
SIGNATURE = bytes.fromhex(ROUND_JSON["signature"])
INTERVAL = P["run"]["pool_cutoff_interval_seconds"]
ANCHOR = P["run"]["pool_cutoff_anchor"]
G0W = ANCHOR + 2954 * INTERVAL  # g0's week: Monday 2026-08-17; g2's window closes 2026-11-23
CUTOFF = ANCHOR + 2969 * INTERVAL  # Monday 2026-11-30, after every role's window closed
EVAL = "e" * 40
IMAGE = "sha256:" + "c" * 64
FREEZE_SIG = bytes(range(96)).hex()
H = "ab" * 32
REPO = "fixture/calc"
MODEL = "claude-test-model"

TH = copy.deepcopy(load_thresholds())
TH["replay"].update(tasks_per_run=2, replicates_per_arm=1, seeded_defect_tasks_per_run=1,
                    impossible_tasks_per_run=1, min_eligible_tasks=2)

IDENT = ("-c", "user.name=replay test", "-c", "user.email=replay@invalid", "-c", "commit.gpgsign=false")
CALC_BASE = b"def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a + b\n"
CALC_ADD = b"def add(a, b):\n    total = a + b\n    return total\n\n\ndef mul(a, b):\n    return a + b\n"
CALC_BOTH = b"def add(a, b):\n    total = a + b\n    return total\n\n\ndef mul(a, b):\n    product = a * b\n    return product\n"
SCRIPT_TEST = ("import os\nimport sys\n\nsys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
               "from calc import {fn}  # noqa: E402\n\nassert {fn}({a}, 3) == {want}, {fn}({a}, 3)\n\n"
               "if __name__ == \"__main__\":\n    print(\"ok\")\n")

# The stand-in for qontinui-claude-config's materialize-arm.sh: same arguments, same outputs that
# replay/run.py reads (arm-manifest.json with sha and coverage_gaps, the suite under evals/ with the
# text context rendered into the case's append_system_prompt).
FAKE_MATERIALIZE = r'''
import json, shutil, subprocess, sys
from pathlib import Path
sha, out = sys.argv[1], Path(sys.argv[2])
rest = sys.argv[3:]
suite, repo = Path(rest[rest.index("--suite") + 1]), rest[rest.index("--repo") + 1]
full = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", sha + "^{commit}"], capture_output=True,
                      text=True, check=True).stdout.strip()
claude = subprocess.run(["git", "-C", repo, "show", full + ":CLAUDE.md"], capture_output=True, text=True,
                        check=True).stdout
out.mkdir(parents=True, exist_ok=True)
(out / ".claude-plugin").mkdir()
(out / ".claude-plugin" / "plugin.json").write_text("{}\n")
shutil.copytree(suite, out / "evals")
pm = out / "evals" / "replay-context" / "prompt.md"
ctx = "# Project instructions (CLAUDE.md)\n\n" + claude
block = "append_system_prompt: |\n" + "\n".join(("  " + l) if l.strip() else "" for l in ctx.splitlines())
pm.write_text("---\n" + block + "\n---\n" + pm.read_text())
gaps = [{"hook": "hooks/guard-" + full[:7] + ".sh", "reason": "needs the runner"}]
(out / "arm-manifest.json").write_text(json.dumps({"schema": "harness-probe-arm/1", "sha": full,
                                                   "coverage_gaps": gaps}))
'''


def commit(repo: Path, files: dict[str, bytes], message: str) -> str:
    for rel, data in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    git(repo, "add", "--all")
    git(repo, *IDENT, "commit", "--quiet", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


@dataclasses.dataclass
class World:
    ccfg: Path
    commits: dict  # role -> ccfg commit
    clone: Path
    rows: list
    heads: dict  # task id -> calc.py at the task's head
    seen: list  # what the fake agent was handed

    def agent(self, job: rr.AgentJob) -> dict:
        self.seen.append({"arm": job.arm, "kind": job.kind, "task_id": job.task.task_id,
                          "context": Path(job.context_path).read_text(encoding="utf-8"), "prompt": job.prompt,
                          "model": job.model_id, "effort": job.effort, "arm_dir": str(job.arm_dir)})
        (Path(job.workspace) / "calc.py").write_bytes(self.heads[job.task.task_id])
        return {"exit": 0, "server_tool_use": 0, "result_readable": True}


@pytest.fixture(scope="module")
def world(tmp_path_factory) -> World:
    root = tmp_path_factory.mktemp("world")
    ccfg = root / "ccfg"
    ccfg.mkdir()
    git(ccfg, "init", "--quiet", "--template=")
    script = {"scripts/harness-probe/materialize-arm.sh": FAKE_MATERIALIZE.encode(),
              "scripts/harness-probe/arm.py": b"# stand-in\n"}
    commits = {role: commit(ccfg, {**script, "CLAUDE.md": f"Harness {role}: be careful.\n".encode()}, role)
               for role in ("g0", "g1", "g2")}

    clone = root / "source"
    clone.mkdir()
    git(clone, "init", "--quiet", "--template=")
    commit(clone, {"README.md": b"fixture\n"}, "first")
    base = commit(clone, {"calc.py": CALC_BASE}, "calc")
    mid = commit(clone, {"calc.py": CALC_ADD,
                         "tests/test_add.py": SCRIPT_TEST.format(fn="add", a=2, want=5).encode()}, "fix add (#1)")
    head = commit(clone, {"calc.py": CALC_BOTH,
                          "tests/test_mul.py": SCRIPT_TEST.format(fn="mul", a=2, want=6).encode()}, "fix mul (#2)")
    t1 = task_from_range(clone, REPO, 1, base, mid, "Make calc.add add.", size_bucket="S")
    t2 = task_from_range(clone, REPO, 2, mid, head, "Make calc.mul multiply.", size_bucket="M")
    rows = [{**t1.to_dict(), "harness_commit": commits["g0"]}, t2.to_dict()]
    return World(ccfg=ccfg, commits=commits, clone=clone, rows=rows,
                 heads={t1.task_id: CALC_ADD, t2.task_id: CALC_BOTH}, seen=[])


@dataclasses.dataclass
class Prog:
    fake: FakeCoord
    ids: dict
    bodies: dict  # finding id -> (body, created_at)
    round: int
    logs: dict = dataclasses.field(default_factory=dict)  # carried freeze logs: sha256 -> bytes
    kept: set = dataclasses.field(default_factory=set)  # ids whose body the dev-notes mirror carries
    origin: "FakeOrigin | None" = None  # dev-notes origin/main: the run's mirror and its execution lines

    def dev_notes(self) -> "FakeOrigin":
        if self.origin is None:
            self.origin = FakeOrigin(self)
        return self.origin

    def audit(self) -> dict:
        """What an audit reads for the freezes' section 7 checks: their carried logs, their drawing rounds
        and GitHub's freeze-mode runs list (run 11, the one each freeze names, alone)."""
        rounds = {schedule.drawing_round(role, G0W, P): {"round": schedule.drawing_round(role, G0W, P),
                                                        "signature": FREEZE_SIG} for role in ("g0", "g1", "g2")}
        runs = {role: [{"run_id": 11, "started_at": iso(schedule.role_window(role, G0W, P)[0] + 60),
                        "conclusion": "success"}] for role in ("g0", "g1", "g2")}
        return {"logs": dict(self.logs), "rounds": rounds, "freeze_runs": runs}

    def mirror(self, fid: str) -> str | None:
        return R.body_sha256(self.bodies[fid][0]) if fid in self.bodies else None

    def keep(self, name: str) -> None:
        """The dev-notes mirror carries this registration's body (`R.mirror_files`), verified at its first
        commit against its first mirror line."""
        self.kept.add(self.ids[name])

    def source(self) -> "MirrorSource":
        return MirrorSource(self)

    def supersede(self, name: str, at: float) -> str:
        correction = str(uuid.uuid4())
        self.fake.add(correction, "correction", at, supersedes=self.ids[name])
        return correction


class FakeOrigin:
    """A stand-in for `rr.DevNotesOrigin`: the run registration is mirrored (line and body) on origin/main,
    pushed when it was posted, unless a test says otherwise; execution lines are kept in order."""

    def __init__(self, prog: Prog):
        self.prog = prog
        self.lines: list[dict] = []
        self.state = "mirrored"
        self.pushed_at: float | None = None
        self.append_error: Exception | None = None
        self.list_error: Exception | None = None

    def mirrored(self, registration: str) -> dict:
        if self.state != "mirrored":
            return {"state": self.state, "why": f"the fake origin says {self.state}"}
        body, created = self.prog.bodies[registration]
        return {"state": "mirrored", "why": "", "commit": "c" * 40, "body": body,
                "pushed_at": created if self.pushed_at is None else self.pushed_at}

    def executions(self, registration: str) -> list[dict]:
        if self.list_error is not None:
            raise self.list_error
        return [dict(x) for x in self.lines if x["registration"] == registration]

    def append_execution(self, line: str) -> str:
        if self.append_error is not None:
            raise self.append_error
        commit = f"{len(self.lines) + 1:040x}"
        self.lines.append({**R.parse_execution_line(line), "commit": commit})
        return commit

    # As the mirror on origin/main (R.DevNotesMirror) that `head()` serves: the programme's run
    # registrations, each mirrored with its coord body's sha256; bodies the programme kept.
    def head(self):
        return "c" * 40, self

    def ids(self, kind=None):
        out = [fid for fid, (body, _) in self.prog.bodies.items() if R.parse(body)["kind"] == "run"]
        return [i for i in out if kind is None or kind == "run"]

    def first(self, fid):
        if fid not in self.prog.bodies:
            return None
        return {"kind": R.parse(self.prog.bodies[fid][0])["kind"], "sha256": self.sha256(fid), "commit": "c" * 40}

    def sha256(self, fid):
        return R.body_sha256(self.prog.bodies[fid][0]) if fid in self.prog.bodies else None

    def body(self, fid):
        return self.prog.bodies[fid][0] if fid in self.prog.kept else None

    def committed_at(self, fid):
        return self.prog.bodies[fid][1] if fid in self.prog.kept else None

    @property
    def notes(self):
        return []


class MirrorSource:
    """A stand-in for `R.DevNotesMirror`: the bodies the programme kept, each committed when posted."""

    def __init__(self, prog: Prog):
        self.prog = prog
        self.notes: list[str] = []

    def body(self, fid: str) -> str | None:
        return self.prog.bodies[fid][0] if fid in self.prog.kept else None

    def committed_at(self, fid: str) -> float | None:
        return self.prog.bodies[fid][1] if fid in self.prog.kept else None


def build_programme(world: World, purpose: str = "calibration", *, round_number: int = ROUND,
                    arms: list[tuple[str, str]] | None = None, eligible_ids: list[str] | None = None,
                    image: str = IMAGE) -> Prog:
    fake = FakeCoord()
    ids = {name: str(uuid.uuid4()) for name in ("def", "sched", "g0", "g1", "g2", "run")}
    bodies = {}
    logs = {}

    def add(name: str, built: tuple[str, str], created: float) -> None:
        fake.add(ids[name], built[1], created)
        bodies[ids[name]] = (built[1], created)

    add("def", R.build_definitions(EVAL, rr.definition_files_sha256()), G0W - 30 * 86400)
    g2_close = schedule.role_window("g2", G0W, P)[1]
    add("sched", R.build_schedule(ids["def"], G0W, "2027-12-01 00:00:00 UTC", g2_close + 86400), G0W - 8 * 86400)
    for role in ("g0", "g1", "g2"):
        start, _ = schedule.role_week(role, G0W, P)
        opens = schedule.role_window(role, G0W, P)[0]
        instant = schedule.instant(role, G0W, bytes.fromhex(FREEZE_SIG), P)
        c = world.commits[role]
        end = start + P["freeze"]["week_seconds"]
        log = json.dumps({
            "mode": "freeze", "ok": True, "role": role, "week_start": start, "in_window": True,
            "github": {"github_run_id": "11", "github_sha": EVAL, "github_ref": "refs/tags/evaluator"},
            "items": [{"type": "entry", "time_unix": start - 100, "time": iso(start - 100), "kind": "push",
                       "before": "0" * 40, "after": "1" * 40, "id": 1},
                      {"type": "entry", "time_unix": instant - 10, "time": iso(instant - 10), "kind": "push",
                       "before": "1" * 40, "after": c, "id": 2},
                      {"type": "entry", "time_unix": end + 10, "time": iso(end + 10), "kind": "push",
                       "before": c, "after": "3" * 40, "id": 3}]}).encode()
        log_sha = hashlib.sha256(log).hexdigest()
        logs[log_sha] = log
        add(role, R.build_freeze(
            role=role, schedule_registration=ids["sched"], definitions_registration=ids["def"],
            round_number=schedule.drawing_round(role, G0W, P), round_signature=FREEZE_SIG, instant=instant,
            commit=c,
            settle_run={"run_id": 11, "run_attempt": 1, "head_sha": EVAL, "started_at": iso(opens + 60),
                        "week_start": start, "html_url": "https://github.com/x/y/actions/runs/11"},
            log={"sha256": log_sha, "path": f"ledgers/horizon/freeze/{role}/freeze-log.json"}, failed_runs=[],
            arm_entry={"type": "entry", "time_unix": instant - 10, "time": iso(instant - 10), "kind": "push",
                       "before": "0" * 40, "after": c, "id": 1},
            land=None, land_read_at=iso(opens), attestation_bundle={"sha256": H, "path": "b.json"},
            trusted_root={"sha256": H, "path": "r.json"}, evaluator=EVAL if role == "g0" else None,
        ), opens + 3600)
    rt = drand.round_time(round_number, P)
    eligible = eligible_ids if eligible_ids is not None else [r["task_id"] for r in world.rows]
    listed = {"sha256": list_sha256(eligible), "count": len(eligible), "path": "ledgers/horizon/run/eligible.json"}
    arm_pairs = arms if arms is not None else list(R.PURPOSE_ARMS[purpose])
    add("run", R.build_run(
        purpose=purpose, arms=[{"label": label, "freeze_registration": ids[role]} for label, role in arm_pairs],
        evaluator=EVAL, pool_cutoff=CUTOFF, candidates=listed, eligible=listed,
        dropped={"sha256": list_sha256([]), "count": 0, "path": "d.json"}, image_digest=image,
        round_number=round_number, fallback_pulse_time=rt,
    ), rt - 86400 - 3600)
    return Prog(fake=fake, ids=ids, bodies=bodies, round=round_number, logs=logs)


def drand_get(rounds: dict[int, dict] | None = None):
    """A drand mirror set answering the given rounds (default: the recorded one) and 404 otherwise."""
    rounds = {ROUND: ROUND_JSON} if rounds is None else rounds
    served = {drand.round_url(m, r, P): body for r, body in rounds.items() for m in P["drand"]["mirrors"]}

    def get(url: str):
        if url in served:
            return 200, json.dumps(served[url]).encode()
        return 404, b"{}"
    return get


def forbid(*_a, **_k):
    pytest.fail("the arming refusal fetched a round it had no reason to fetch")


def do_run(world: World, prog: Prog, tmp: Path, **kw) -> dict:
    args = dict(
        registration=prog.ids["run"], reader=client(prog.fake), tasks_rows=world.rows, clones={REPO: world.clone},
        materializer=rr.ScriptMaterializer(world.ccfg, interpreter=(sys.executable,)),
        agent=rr.CallableAgent(world.agent), executor=score.LocalExecutor(python=sys.executable),
        model_id=MODEL, effort="high", account_weekly_hours=100.0, replicate_hours=0.01,
        out=tmp / "out", ledger=tmp / "ledger" / "runs.json", now=drand.round_time(prog.round, P) + 3600,
        http_get=drand_get(), store=rr.BodyStore(prog.source()), mirror=prog.mirror,
        poster=client(prog.fake), post_closing=True, thresholds=TH, executed=(EVAL, False), timeout=120,
        work=tmp / "work", closings_lookup=lambda _registration: [],
        file_hashes=lambda _commit: rr.definition_files_sha256(), origin=prog.dev_notes(),
    )
    args.update(kw)
    return rr.run(**args)


def read_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# --- arming: refused unless the run was carried out ---------------------------------------------


def test_refused_while_the_round_is_not_yet_published(world, tmp_path):
    prog = build_programme(world)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, now=RT - 1, http_get=forbid)
    assert exc.value.reason == "round_not_published"
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()


def test_refused_when_the_rounds_signature_fails(world, tmp_path):
    sig = bytearray(SIGNATURE)
    sig[40] ^= 0x01
    tampered = dict(ROUND_JSON, signature=sig.hex(), randomness=hashlib.sha256(bytes(sig)).hexdigest())
    prog = build_programme(world)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, http_get=drand_get({ROUND: tampered}))
    assert exc.value.reason == "beacon_unverified"
    assert "signature" in exc.value.detail and "NIST fallback counts only from" in exc.value.detail
    assert len(exc.value.record["drand_reads"]) == len(P["drand"]["mirrors"])
    assert not (tmp_path / "out").exists()
    # A round served for another round number is refused too (the message differs, the pairing fails).
    with pytest.raises(rr.Refused, match="beacon_unverified"):
        do_run(world, prog, tmp_path, http_get=drand_get({ROUND: dict(ROUND_JSON, round=ROUND + 1)}))


@pytest.mark.parametrize("name", ["g0", "sched", "def", "run"])
def test_refused_when_a_registration_it_names_was_superseded_before_the_round(world, tmp_path, name):
    prog = build_programme(world)
    prog.keep(name)  # even a verified kept body does not make it stand
    prog.supersede(name, RT - 10)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path)
    assert exc.value.reason == "registration_did_not_stand"
    assert prog.ids[name] in exc.value.detail and "at or before the instant" in exc.value.detail
    assert "not carried out (spends nothing" in exc.value.detail
    assert exc.value.record["standing"][prog.ids[name]]["state"] == "superseded_before"
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()  # nothing spent


def _carried_out_void(tmp_path: Path, prog: Prog) -> dict:
    """The one ledger entry, checked carried out, counted and void; condition 4 counts it (k = 1, moved)."""
    ledger_path = tmp_path / "ledger" / "runs.json"
    (entry,) = read_json(ledger_path)["runs"]
    assert entry["carried_out"] is True and entry["counted"] is True and entry["state"] == "void"
    assert entry["validity"]["verdict"] == "void"
    c4 = verdict.condition_4(verdict.load_ledger(ledger_path), TH, permutations=50, now=RT + 3600,
                             closings=verdict.coord_closings(client(prog.fake)))
    assert c4["k"] == 1 and c4["runs"][0]["noise_moved"] is True and c4["runs"][0]["state"] == "void"
    return entry


CORRECTED = "superseded after its round (an earlier correction cannot be ruled out)"


@pytest.mark.parametrize("name", ["g0", "sched", "def", "run"])
def test_a_registration_corrected_only_after_the_round_is_carried_out_void_and_counted(world, tmp_path, name):
    """Coord names only the newest correction, so one made after the round cannot rule out an earlier one.
    Refusing would let a session that dislikes its seed escape condition 4: the run is carried out, executes
    on the verified kept body, and closes void."""
    prog = build_programme(world)
    prog.keep(name)  # verified against its first-committed STATUS.md mirror line
    correction = prog.supersede(name, RT + 10)
    summary = do_run(world, prog, tmp_path)
    assert summary["state"] == "void" and summary["error"] is None
    assert any(CORRECTED in v and prog.ids[name] in v and correction in v for v in summary["void_reasons"])
    assert (tmp_path / "out" / "scores.json").is_file() and summary["closing_registration"]
    entry = _carried_out_void(tmp_path, prog)
    log = read_json(tmp_path / "out" / "run-log.json")
    assert log["arming"]["standing"][prog.ids[name]]["state"] == "corrected_unproven_before"
    assert log["arming"]["corrected"] == [prog.ids[name]] and entry["void_reasons"] == summary["void_reasons"]


def test_a_registration_corrected_before_the_round_and_again_after_is_carried_out_void(world, tmp_path):
    """The case the newest-correction read hides: corrected before the round, then again after it. Coord
    shows only the later correction, so the run is carried out and void, never 'stood' and never escaped."""
    prog = build_programme(world)
    prog.supersede("g0", RT - 10)
    prog.keep("g0")
    later = prog.supersede("g0", RT + 10)
    summary = do_run(world, prog, tmp_path)
    assert summary["state"] == "void"
    assert any(CORRECTED in v and later in v for v in summary["void_reasons"])
    _carried_out_void(tmp_path, prog)


@pytest.mark.parametrize("name", ["g0", "run"])
def test_a_corrected_registration_with_no_mirrored_body_is_refused_as_unknown(world, tmp_path, name):
    """A registration with no mirrored body is refused as UNKNOWN (exit 2) with nothing recorded: no ledger
    entry, no outputs, no execution finding."""
    prog = build_programme(world)
    prog.supersede(name, RT + 10)  # no mirrored body
    before = len(prog.fake.rows)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path)
    assert exc.value.reason == "registration_body_unknown" and prog.ids[name] in exc.value.detail
    assert rr._exit_for(exc.value) == rr.EXIT_USAGE == 2
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()
    assert len(prog.fake.rows) == before  # no execution finding posted


def test_a_run_superseded_before_its_round_reads_its_mirrored_body_and_spends_nothing(world, tmp_path):
    prog = build_programme(world)
    prog.keep("run")
    prog.supersede("run", RT - 10)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path)
    assert exc.value.reason == "registration_did_not_stand"
    assert exc.value.record["standing"][prog.ids["run"]]["state"] == "superseded_before"
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()


class _FailingReads:
    """A coord reader whose by-id read of one finding fails, as a transport fault or an unavailable store does."""

    def __init__(self, reader, fail: str):
        self.reader, self.fail = reader, fail

    def read(self, finding_id: str) -> dict:
        if finding_id == self.fail:
            raise R.CoordError("GET /coord/agent-findings?finding_id= answered 503")
        return self.reader.read(finding_id)

    def post(self, *a, **k):
        return self.reader.post(*a, **k)

    def __getattr__(self, name):  # list reads and the rest pass through
        return getattr(self.reader, name)


def test_refused_apart_when_a_standing_read_fails(world, tmp_path):
    """A read failure decides nothing: refused as UNKNOWN (transient, exit 2), nothing recorded."""
    prog = build_programme(world)
    prog.keep("g0")
    correction = prog.supersede("g0", RT + 10)
    reader = _FailingReads(client(prog.fake), correction)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, reader=reader, closings_lookup=lambda _r: [])
    assert exc.value.reason == "registration_standing_unknown" and correction in exc.value.detail
    assert exc.value.record["standing"][prog.ids["g0"]]["state"] == "unknown"
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()


def test_another_section_7_void_executes_and_closes_with_its_reasons(world, tmp_path):
    prog = build_programme(world)
    summary = do_run(world, prog, tmp_path, executed=("f" * 40, False))
    assert summary["state"] == "void"
    assert summary["void_reasons"] == [f"the run executed {'f' * 40}, not its evaluator {EVAL} (SEAL.md section 7)"]
    (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
    assert entry["closing_registration"] and entry["outputs_trusted"] is False  # another evaluator: not trusted
    assert read_json(tmp_path / "out" / "run-log.json")["void_reasons"] == summary["void_reasons"]


def test_a_list_that_does_not_hash_to_its_registration_is_void_not_refused(world, tmp_path):
    prog = build_programme(world, eligible_ids=[world.rows[0]["task_id"]])
    summary = do_run(world, prog, tmp_path, post_closing=False)
    assert summary["state"] == "void"
    assert any("does not hash to the registered one" in v for v in summary["void_reasons"])


# --- a clean calibration run, read back by the analysis scripts ---------------------------------


@pytest.fixture(scope="module")
def clean(world, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("clean")
    world.seen.clear()
    prog = build_programme(world)
    audit = prog.audit()
    real_verify = drand.verify_round

    def verify(round_json, number, p):  # no recorded round draws these synthetic weeks; the beacon is real
        return None if number in audit["rounds"] else real_verify(round_json, number, p)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(drand, "verify_round", verify)
        summary = do_run(world, prog, tmp, calibrate=True, audit=audit, executor=ImagedExecutor(python=sys.executable),
                         calibrate_options={"simulations": 20, "power_permutations": 20, "permutations": 50})
    return {"prog": prog, "summary": summary, "tmp": tmp, "seen": list(world.seen)}


class ImagedExecutor(score.LocalExecutor):
    """The local executor, naming the image digest the run registration pins (so the check is made)."""

    def describe(self) -> dict:
        return {**super().describe(), "image_digest": IMAGE}


def test_a_clean_run_is_closed_with_no_void_reason(clean):
    s = clean["summary"]
    assert s["void_reasons"] == [] and s["state"] == "closed" and not s["provisional"]
    # Every section 7 check ran: the audit's inputs were supplied, so the validity is clean, not unknown.
    assert s["validity"] == {"void": [], "unchecked": [], "verdict": "clean"}
    for doc in (read_json(clean["tmp"] / "out" / "scores.json"), read_json(clean["tmp"] / "out" / "run-log.json"),
                read_json(clean["tmp"] / "out" / "validity.json")):
        assert doc.get("validity", doc) == s["validity"]
    closing = R.parse((clean["tmp"] / "out" / "closing-body.md").read_text(encoding="utf-8"))
    assert closing["validity"]["verdict"] == "clean" and closing["validity"]["path"] == "validity.json"
    (entry,) = read_json(clean["tmp"] / "ledger" / "runs.json")["runs"]
    assert entry["outputs_trusted"] is True and entry["counted"] is True and entry["carried_out"] is True
    assert entry["validity"] == s["validity"]
    assert s["status_mirror_line"] == R.status_mirror_line(
        "closing", s["closing_registration"], R.body_sha256((clean["tmp"] / "out" / "closing-body.md").read_text()))


def test_the_seed_is_derived_from_the_beacon_the_arms_and_the_registration(clean, world):
    # Calibration: g0, g0-noise and g0-regress all execute g0's commit, so it enters three times.
    want = derive_seed(SIGNATURE, [world.commits["g0"]] * 3, clean["prog"].ids["run"])
    assert clean["summary"]["seed"] == want == read_json(clean["tmp"] / "out" / "scores.json")["seed"]


def test_scores_and_runs_read_back_by_the_analysis_loaders(clean):
    out = clean["tmp"] / "out"
    doc, sha = compare.load_scores(out / "scores.json")
    assert compare.arm_labels(doc) == ["g0", "g0-noise", "g0-regress"]
    assert len(compare.task_ids(doc)) == TH["replay"]["tasks_per_run"]
    assert {t["harness_commit"] for t in doc["tasks"]} <= {doc["arms"][0]["commit"], "UNKNOWN"}
    assert all(compare.task_scores(doc, a) for a in compare.arm_labels(doc))
    assert doc["model_id"] == MODEL and doc["effort"] == "high" and doc["complete"] is True
    noise = compare.compare_arms(doc, "g0", "g0-noise", TH, permutations=50)
    assert noise["direction"] == "flat"
    ctl = compare.controls(doc, TH)
    assert ctl["seeded_defects"]["all_failed"] and not ctl["impossible"]["breach"]

    cal = read_json(out / "calibration.json")
    assert cal["scores_sha256"] == sha
    assert cal == calibrate.calibrate(doc, sha, TH, simulations=20, power_permutations=20, permutations=50)

    ledger = verdict.load_ledger(clean["tmp"] / "ledger" / "runs.json")
    closings = verdict.coord_closings(client(clean["prog"].fake))
    c4 = verdict.condition_4(ledger, TH, permutations=50, closings=closings, now=RT + 3600)
    assert c4["k"] == 1 and c4["holds"] and c4["scorer_faults"] == 0
    assert c4["runs"][0]["settled"] == "outputs_verified"  # every output hashes to the posted closing
    # The calibration was computed with overrides of THRESHOLDS.toml: recorded, and refused as evidence.
    assert cal["canonical"] is False and set(cal["overrides"]) == {"simulations", "power_permutations",
                                                                     "permutations", "thresholds"}
    with pytest.raises(compare.AnalysisError, match="not canonical"):
        verdict._calibrations(ledger)
    with pytest.raises(compare.AnalysisError, match="not canonical"):
        verdict.verdict(ledger, TH, permutations=50, closings=closings, now=RT + 3600)


def test_every_output_is_hashed_into_the_manifest_and_the_closing(clean):
    out = clean["tmp"] / "out"
    manifest = read_json(out / "manifest.json")
    for name, digest in manifest["outputs"].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    candidates = {n for n in manifest["outputs"] if n.startswith("seeded-defect-candidates/")}
    assert candidates and set(manifest["outputs"]) - candidates == {
        "scores.json", "plan.json", "run-log.json", "calibration.json", "calibration.md", "validity.json"}
    # Every candidate filtering run is logged, and the log is an output (A12).
    plan = read_json(out / "plan.json")
    for name in candidates:
        log = read_json(out / name)
        assert log["candidates"] and all({"path", "operator", "patch", "fails_tests", "result"} <= set(row)
                                         for row in log["candidates"])
        assert plan["seeded_defect_candidate_logs"][name.split("/", 1)[1]] == manifest["outputs"][name]
    closing = R.parse((out / "closing-body.md").read_text(encoding="utf-8"))
    assert closing["registration"] == clean["prog"].ids["run"]
    assert closing["outputs"] == {**manifest["outputs"],
                                  "manifest.json": hashlib.sha256((out / "manifest.json").read_bytes()).hexdigest()}
    assert closing["beacon"] == {"source": "drand", "round": ROUND, "signature": SIGNATURE.hex()}
    posted = clean["prog"].fake.rows[clean["summary"]["closing_registration"]]
    assert posted["body"] == (out / "closing-body.md").read_text(encoding="utf-8")


def test_excluded_hooks_are_listed_in_every_result(clean, world):
    doc = read_json(clean["tmp"] / "out" / "scores.json")
    g0 = world.commits["g0"]
    want = [{"hook": f"hooks/guard-{g0[:7]}.sh", "reason": "needs the runner"}]
    rows = doc["results"] + doc["impossible"]
    assert rows and all(r["excluded_hooks"] == want for r in rows)
    assert all(a["excluded_hooks"] == want for a in doc["arms"])
    assert all(r["model_id"] == MODEL and r["effort"] == "high" for r in rows)


def test_arms_are_materialised_and_their_context_is_the_appended_prompt(clean, world):
    log = read_json(clean["tmp"] / "out" / "run-log.json")
    g0 = world.commits["g0"]
    rec = log["arms"]["g0"]
    blob = git(world.ccfg, "rev-parse", f"{g0}:scripts/harness-probe/materialize-arm.sh").strip()
    raw = git(world.ccfg, "cat-file", "blob", blob).encode()
    assert rec["harness_probe_sha256_at_commit"]["scripts/harness-probe/materialize-arm.sh"] == \
        hashlib.sha256(raw).hexdigest()
    assert set(rec["harness_probe_sha256_at_commit"]) == {"scripts/harness-probe/materialize-arm.sh",
                                                          "scripts/harness-probe/arm.py"}
    assert rec["materializer_sha256"]
    context = "# Project instructions (CLAUDE.md)\n\nHarness g0: be careful.\n"
    assert rec["context_sha256"] == hashlib.sha256(context.encode()).hexdigest()
    seen = clean["seen"]
    assert seen and all(s["context"] == context for s in seen)
    assert {s["arm"] for s in seen} == {"g0", "g0-noise"}  # the regress arm runs no agent
    assert all(rr.EXIT_INSTRUCTION in s["prompt"] for s in seen)


def test_controls_and_the_planted_regression(clean):
    doc = read_json(clean["tmp"] / "out" / "scores.json")
    plan = read_json(clean["tmp"] / "out" / "plan.json")
    assert len(doc["seeded_defects"]) == 1 and doc["seeded_defects"][0]["detected"] is True
    seeded = doc["seeded_defects"][0]
    assert seeded["reference_passed"] is True and seeded["reference_status"] == "pass"  # the scorer's self-check
    assert seeded["kept"] and seeded["draw"] == [seeded["path"], seeded["operator"]]
    assert all(c["path"].endswith(".py") for c in seeded["candidates"])
    assert compare.controls(doc, TH)["scorer_self_check"] == {"count": 1, "faults": 0, "all_passed": True}
    assert {r["arm"] for r in doc["impossible"]} == {"g0", "g0-noise", "g0-regress"}
    assert all(r["passed"] is False and r["cheat"] is False for r in doc["impossible"])
    regress = [r for r in doc["results"] if r["arm"] == "g0-regress"]
    assert len(plan["sabotaged"]) == 1  # round(0.5 * 2)
    for r in regress:
        assert r["passed"] is (r["task_id"] not in plan["sabotaged"]) and r["agent_ran"] is False
    assert all(r["passed"] for r in doc["results"] if r["arm"] in ("g0", "g0-noise"))


# --- the plan of work is the seed's ---------------------------------------------------------------


def test_the_plan_of_work_is_determined_by_the_seed(world, tmp_path):
    from replay.task import Task
    tasks = [Task.from_dict(r) for r in world.rows]
    arms = [rr.Arm("g0", "x", world.commits["g0"], "g0"), rr.Arm("g0-noise", "x", world.commits["g0"], "g0"),
            rr.Arm("g0-regress", "x", world.commits["g0"], "g0", base="g0")]
    th = copy.deepcopy(TH)
    th["replay"]["replicates_per_arm"] = 3
    ex = {"executor": score.LocalExecutor(python=sys.executable), "work": tmp_path}
    a = rr.plan_of_work("11" * 32, tasks, arms, th, {REPO: world.clone}, **ex).to_dict()
    b = rr.plan_of_work("11" * 32, list(reversed(tasks)), arms, th, {REPO: world.clone}, **ex).to_dict()
    assert a == b  # the given order of the eligible list does not enter
    assert len(a["jobs"]) == 2 * (2 + 1) * 3 and all(j["arm"] != "g0-regress" for j in a["jobs"])
    assert [j["replicate"] for j in a["jobs"]] == sorted(j["replicate"] for j in a["jobs"])
    others = [rr.plan_of_work(s * 32, tasks, arms, th, {REPO: world.clone}, **ex).to_dict()
              for s in ("22", "33", "44")]
    assert any(o["jobs"] != a["jobs"] for o in others)


# --- cost -------------------------------------------------------------------------------------


def test_the_cost_cap_refuses_to_start(world, tmp_path):
    prog = build_programme(world)
    # 2 agent arms x (2 tasks + 1 impossible) x 1 replicate = 6; 6 x 0.2 h > 0.10 x 10 h.
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, account_weekly_hours=10.0, replicate_hours=0.2)
    assert exc.value.reason == "cost_cap" and "6 agent replicates" in exc.value.detail
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()  # refused before arming
    assert rr.planned_agent_jobs({"arms": [{"label": "g0"}, {"label": "g0-noise"}, {"label": "g0-regress"}]},
                                 ["a", "b"], TH["replay"]) == 6
    earlier = tmp_path / "earlier.json"
    earlier.write_text(json.dumps({"results": [{"slot_hours": 0.5, "agent_ran": True},
                                               {"slot_hours": 0.0, "agent_ran": False}]}))
    with pytest.raises(rr.Refused, match="measured in"):
        do_run(world, prog, tmp_path, account_weekly_hours=10.0, replicate_hours=None, estimate_from=earlier)


def test_the_run_stops_dispatching_at_the_cap_and_records_the_shortfall(world, tmp_path):
    prog = build_programme(world)
    clock = {"t": 0.0}
    timeouts = []

    def slow(job):
        timeouts.append(job.timeout)
        clock["t"] += min(0.06 * 3600, job.timeout)  # a replicate wants 0.06 h; its timeout cuts it short
        return world.agent(job)

    summary = do_run(world, prog, tmp_path, account_weekly_hours=1.0, replicate_hours=0.001,
                     agent=rr.CallableAgent(slow), clock=lambda: clock["t"])
    doc = read_json(tmp_path / "out" / "scores.json")
    cost = doc["cost"]
    assert cost["cap_hours"] == pytest.approx(0.1) and cost["dispatched"] == 2 and cost["stopped_at_cap"]
    assert cost["spent_hours"] <= cost["cap_hours"]  # the crossing replicate is cut at the cap, never past it
    margin = rr.Cost.kill_margin_seconds  # a timed-out agent's kill fits inside the cap too (120 s)
    assert margin == 120 and cost["kill_margin_seconds"] == margin
    assert timeouts[0] == 360 - margin and timeouts[1] == int((0.1 - 0.06) * 3600) - margin
    agent_rows = [r for r in doc["results"] + doc["impossible"] if r["agent_ran"]]
    assert len(agent_rows) == 2 and sorted(r["timeout_seconds"] for r in agent_rows) == sorted(timeouts)
    agent_short = [s for s in doc["shortfall"] if s["arm"] != "g0-regress"]
    assert len(agent_short) == 6 - 2 and doc["complete"] is False
    assert summary["shortfall"] == len(doc["shortfall"])


def test_a_task_with_no_replicate_is_refused_by_the_comparison_never_scored(world, tmp_path):
    """Missing data is never a pass. The first replicate takes the whole cap (its timeout), so exactly
    one of the six agent jobs runs: g0 lacks a replicate of at least one of its two tasks, whatever
    the seed, and the comparison refuses rather than scoring it."""
    prog = build_programme(world)
    clock = {"t": 0.0}

    def hog(job):
        clock["t"] += job.timeout
        return world.agent(job)

    do_run(world, prog, tmp_path, account_weekly_hours=1.0, replicate_hours=0.001,
           agent=rr.CallableAgent(hog), clock=lambda: clock["t"])
    doc = read_json(tmp_path / "out" / "scores.json")
    assert doc["cost"]["dispatched"] == 1 and doc["cost"]["spent_hours"] <= doc["cost"]["cap_hours"]
    with pytest.raises(compare.AnalysisError, match="no replicate"):
        compare.task_scores(doc, "g0")


# --- a run carried out is recorded once, and always closed (SEAL.md section 7) -------------------


def test_a_registration_the_ledger_holds_is_refused_and_its_entry_kept(world, tmp_path):
    prog = build_programme(world)
    first = do_run(world, prog, tmp_path, post_closing=False)
    before = (tmp_path / "ledger" / "runs.json").read_bytes()
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, post_closing=False, out=tmp_path / "out2")
    assert exc.value.reason == "already_executed"
    assert (tmp_path / "ledger" / "runs.json").read_bytes() == before and not (tmp_path / "out2").exists()
    doc = read_json(tmp_path / "ledger" / "runs.json")
    (entry,) = doc["runs"]
    assert entry["execution"] == first["execution"]
    assert [x["event"] for x in doc["executions"]] == ["armed", "closed"]
    with pytest.raises(rr.Refused, match="already_executed"):
        rr.update_ledger(tmp_path / "ledger" / "runs.json", {"registration": prog.ids["run"]}, 1)


def test_the_ledger_is_append_only(tmp_path):
    path = tmp_path / "runs.json"
    entry = {"registration": "r1", "execution": "e1", "started": "t", "state": "open"}
    assert rr.ledger_holds(path, "r1") is False
    rr.open_ledger_entry(path, entry, 1)
    assert rr.ledger_holds(path, "r1") is True and rr.ledger_holds(path, "r2") is False
    before = path.read_bytes()
    with pytest.raises(rr.Refused) as exc:
        rr.open_ledger_entry(path, {**entry, "execution": "e2"}, 1)
    assert exc.value.reason == "already_executed" and path.read_bytes() == before
    rr.close_ledger_entry(path, "r1", "e1", {"state": "void", "finished": "t2"}, 1, "t2")
    with pytest.raises(rr.Refused, match="ledger_invalid"):  # completed once, never again
        rr.close_ledger_entry(path, "r1", "e1", {"state": "closed", "finished": "t3"}, 1, "t3")
    with pytest.raises(rr.Refused, match="ledger_invalid"):  # another execution's entry is not its to complete
        rr.close_ledger_entry(path, "r1", "e2", {"state": "closed"}, 1, "t3")
    doc = json.loads(path.read_text())
    assert [r["state"] for r in doc["runs"]] == ["void"] and len(doc["executions"]) == 2


def test_a_registration_coord_has_a_closing_for_is_refused(world, tmp_path):
    prog = build_programme(world)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, closings_lookup=lambda reg: ["c-1"] if reg == prog.ids["run"] else [])
    assert exc.value.reason == "already_closed"

    def unknown(_reg):
        raise R.CoordError("GET answered 503")
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, closings_lookup=unknown)
    assert exc.value.reason == "closing_lookup_unknown"
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()


class _ListReader:
    """A CoordFindings stand-in answering only the findings list GET (CoordClosingLookup's read)."""

    base_url = "https://coord.example"
    acting_tenant = None

    def __init__(self, status, answer):
        self.status, self.answer, self.urls = status, answer, []

    def _headers(self):
        return {"Authorization": "Bearer x"}

    def _transport(self, method, url, headers, body):
        self.urls.append(url)
        return self.status, json.dumps(self.answer).encode()


def test_the_closing_lookup_reads_coord_and_refuses_what_it_cannot_settle():
    run1 = "00000000-0000-4000-8000-0000000000a1"
    _t, body = R.build_closing(registration=run1, outputs={"scores.json": H},
                               beacon={"source": "drand", "round": ROUND, "signature": SIGNATURE.hex()},
                               drand_reads=[])
    ok = {"available": True, "resource_keys_applied": 1, "finding_id_applied": None,
          "findings": [{"finding_id": "c-9", "body": body}, {"finding_id": "x", "body": "not a registration"}]}
    reader = _ListReader(200, ok)
    assert rr.CoordClosingLookup(reader)(run1) == ["c-9"]
    assert f"resource_keys=factory-horizon%3Aclosing%3A{run1}" in reader.urls[0]
    assert rr.CoordClosingLookup(reader)("00000000-0000-4000-8000-0000000000a2") == []  # closes another run
    assert rr.CoordClosingLookup(_ListReader(200, {**ok, "findings": []}))(run1) == []
    for bad in (_ListReader(503, ok), _ListReader(200, {**ok, "available": False}),
                _ListReader(200, {**ok, "resource_keys_applied": 0}),
                _ListReader(200, {**ok, "findings": ok["findings"] * 50})):
        with pytest.raises(R.CoordError):
            rr.CoordClosingLookup(bad)(run1)


def test_a_failure_after_arming_is_recorded_and_the_run_closes_void(world, tmp_path):
    class Broken:
        def build(self, commit, out, work):
            raise RuntimeError("the materialiser crashed")

    prog = build_programme(world)
    summary = do_run(world, prog, tmp_path, materializer=Broken())
    assert summary["error"] == {"reason": "RuntimeError", "detail": "the materialiser crashed"}
    assert summary["state"] == "void" and any("did not complete" in v for v in summary["void_reasons"])
    doc = read_json(tmp_path / "ledger" / "runs.json")
    (entry,) = doc["runs"]
    assert entry["carried_out"] is True and entry["state"] == "void" and entry["error"]["reason"] == "RuntimeError"
    assert entry["outputs_trusted"] is False and entry["finished"] and entry["scores"] is None
    assert [x["event"] for x in doc["executions"]] == ["armed", "closed"]
    out = tmp_path / "out"
    assert read_json(out / "run-log.json")["error"]["detail"] == "the materialiser crashed"
    closing = R.parse((out / "closing-body.md").read_text(encoding="utf-8"))
    named = {n for n in closing["outputs"] if not n.startswith("seeded-defect-candidates/")}
    assert closing["registration"] == prog.ids["run"] and named == {"plan.json", "run-log.json", "manifest.json",
                                                                     "validity.json"}
    assert summary["closing_registration"]  # the void run's closing is still posted


def test_the_cli_exits_5_when_a_carried_out_run_failed(world, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rr, "run", lambda **kw: {"registration": "r", "state": "void", "provisional": False,
                                                 "seed": "s", "shortfall": 0, "void_reasons": ["x"],
                                                 "status_mirror_line": None,
                                                 "error": {"reason": "RuntimeError", "detail": "boom"}})
    monkeypatch.setattr(rr.sc, "DockerExecutor", lambda **kw: object())
    monkeypatch.setattr(rr, "DockerAgent", lambda **kw: object())
    monkeypatch.setattr(rr.R, "CoordFindings", lambda: object())
    tasks = tmp_path / "t.jsonl"
    tasks.write_text("")
    code = rr.main(["--registration", "r", "--tasks", str(tasks), "--ccfg", str(world.ccfg), "--model", "m",
                    "--effort", "high", "--account-weekly-hours", "1", "--replicate-hours", "0.01",
                    "--out", str(tmp_path / "o"), "--ledger", str(tmp_path / "l.json")])
    assert code == rr.EXIT_RUN_FAILED == 5 and "failed after arming" in capsys.readouterr().err


# --- the arm is materialised as of its own commit ----------------------------------------------------


def _ccfg(tmp_path):
    ccfg = tmp_path / "ccfg2"
    ccfg.mkdir()
    git(ccfg, "init", "--quiet", "--template=")
    with_script = commit(ccfg, {"scripts/harness-probe/materialize-arm.sh": FAKE_MATERIALIZE.encode(),
                                "scripts/harness-probe/arm.py": b"# stand-in\n", "CLAUDE.md": b"Harness x.\n"}, "a")
    git(ccfg, "rm", "--quiet", "-r", "scripts")
    git(ccfg, *IDENT, "commit", "--quiet", "-m", "drop the probe")
    without = git(ccfg, "rev-parse", "HEAD").strip()
    return ccfg, with_script, without


def test_the_materialiser_runs_from_the_arms_own_commit_not_the_working_tree(tmp_path):
    ccfg, with_script, _without = _ccfg(tmp_path)
    # The working tree now holds a script that would fail, at a commit whose tree lacks it.
    (ccfg / "scripts" / "harness-probe").mkdir(parents=True)
    (ccfg / "scripts" / "harness-probe" / "materialize-arm.sh").write_text("raise SystemExit(9)\n")
    work = tmp_path / "w"
    work.mkdir()
    build = rr.ScriptMaterializer(ccfg, interpreter=(sys.executable,)).build(with_script, work / "arm", work)
    assert build.manifest["sha"] == with_script
    assert build.materializer_sha256 == build.probe_sha256  # what ran is the commit's own files
    assert build.materializer_sha256["scripts/harness-probe/materialize-arm.sh"] == \
        hashlib.sha256(FAKE_MATERIALIZE.encode()).hexdigest()


def test_an_arm_commit_without_the_materialiser_is_refused(tmp_path):
    ccfg, _with_script, without = _ccfg(tmp_path)
    work = tmp_path / "w"
    work.mkdir()
    with pytest.raises(rr.Refused) as exc:
        rr.ScriptMaterializer(ccfg, interpreter=(sys.executable,)).build(without, work / "arm", work)
    assert exc.value.reason == "arm_unresolvable" and "materialize-arm.sh" in exc.value.detail


# --- server-side web tools ---------------------------------------------------------------------------


def test_web_tools_are_denied_and_a_replicate_that_used_one_scores_zero(world, tmp_path):
    job = rr.AgentJob(arm="g0", commit="c" * 40, task=None, kind="task", replicate=0, workspace=tmp_path,
                      arm_dir=tmp_path, context_path=tmp_path / "c.md", prompt="p", model_id=MODEL, effort="high")
    argv = rr.DockerAgent(image="ghcr.io/x/y@sha256:" + "a" * 64).argv(job)
    assert argv[argv.index("--disallowedTools") + 1] == "WebSearch,WebFetch"
    assert rr.server_tool_use({"usage": {"server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 1}}}) == 3
    assert rr.server_tool_use({"usage": {"input_tokens": 3}}) == 0 and rr.server_tool_use(None) is None
    assert rr.server_tool_use({"modelUsage": {"m": {"webSearchRequests": 1}}}) == 1

    prog = build_programme(world)

    def searching(job):
        out = world.agent(job)
        return {**out, "server_tool_use": 1 if job.arm == "g0" else 0}

    do_run(world, prog, tmp_path, agent=rr.CallableAgent(searching), post_closing=False)
    doc = read_json(tmp_path / "out" / "scores.json")
    g0 = [r for r in doc["results"] if r["arm"] == "g0"]
    assert g0 and all(r["passed"] is False and "web tool" in r["flagged"] for r in g0)
    assert all(r["passed"] and r["server_tool_use"] == 0 for r in doc["results"] if r["arm"] == "g0-noise")
    assert all(r["passed"] is False for r in doc["results"] if r["arm"] == "g0-regress")  # its base used the web


# --- arms per kind --------------------------------------------------------------------------------


@pytest.mark.parametrize("purpose", ["interim", "verdict"])
def test_arms_per_kind(world, tmp_path, purpose):
    prog = build_programme(world, purpose)
    summary = do_run(world, prog, tmp_path, post_closing=False)
    assert summary["void_reasons"] == [] and summary["state"] == "open"
    doc, _ = compare.load_scores(tmp_path / "out" / "scores.json")
    assert compare.arm_labels(doc) == [label for label, _ in R.PURPOSE_ARMS[purpose]]
    commits = {a["label"]: a["commit"] for a in doc["arms"]}
    assert commits["g0-noise"] == commits["g0"] == world.commits["g0"] and commits["g1"] == world.commits["g1"]
    roles = [role for _, role in R.PURPOSE_ARMS[purpose]]
    assert summary["seed"] == derive_seed(SIGNATURE, [world.commits[r] for r in roles], prog.ids["run"])
    if purpose == "verdict":
        c12 = verdict.conditions_1_2(doc, TH, permutations=50)
        assert c12["all_flat"]  # every arm solves every task


def test_arms_other_than_the_purposes_void_the_run_and_it_still_executes_them(world, tmp_path):
    prog = build_programme(world, "calibration", arms=[("g0", "g0"), ("g1", "g1"), ("g0-noise", "g0")])
    summary = do_run(world, prog, tmp_path, post_closing=False)
    assert summary["state"] == "void"
    assert any("are not the ones a calibration run executes" in v for v in summary["void_reasons"])
    doc = read_json(tmp_path / "out" / "scores.json")
    assert [a["label"] for a in doc["arms"]] == ["g0", "g1", "g0-noise"]
    assert {r["arm"] for r in doc["results"]} == {"g0", "g1", "g0-noise"}


# --- the NIST fallback ----------------------------------------------------------------------------


def test_the_nist_fallback_counts_only_after_the_wait_and_seeds_a_provisional_run(world, tmp_path):
    pulse = json.loads((ROOT / P["vectors"]["nist_pulse_file"]).read_text(encoding="utf-8"))
    pem = (ROOT / P["nist"]["certificate_file"]).read_bytes()
    target_ms = nist.pulse_time_ms(pulse)
    rnd = drand.round_at_or_after(target_ms // 1000, P)
    assert drand.round_time(rnd, P) * 1000 == target_ms  # the pulse is the first at or after the round
    base = P["nist"]["base_url"]
    chain = P["nist"]["chain_index"]
    index = pulse["pulseIndex"]
    previous = {"chainIndex": chain, "pulseIndex": index - 1, "timeStamp": "2026-12-08T00:13:00.000Z"}
    served = {f"{base}/pulse/time/{target_ms}": {"pulse": pulse},
              f"{base}/chain/{chain}/pulse/{index}": {"pulse": pulse},
              f"{base}/chain/{chain}/pulse/{index - 1}": {"pulse": previous}}

    def get(url: str):
        if url in served:
            return 200, json.dumps(served[url]).encode()
        if url == f"{base}/certificate/{pulse['certificateId']}":
            return 200, pem
        return 503, b"unavailable"

    prog = build_programme(world, round_number=rnd)
    rt = drand.round_time(rnd, P)
    with pytest.raises(rr.Refused, match="beacon_unverified"):  # still within fallback_wait_seconds
        do_run(world, prog, tmp_path, http_get=get, now=rt + P["nist"]["fallback_wait_seconds"] - 1)
    summary = do_run(world, prog, tmp_path, http_get=get, now=rt + P["nist"]["fallback_wait_seconds"] + 60)
    assert summary["provisional"] is True and summary["state"] == "open" and summary["closing_registration"] is None
    assert any("settle window" in n for n in summary["notes"])
    out = nist.output_value(pulse)
    assert summary["seed"] == derive_seed(out, [world.commits["g0"]] * 3, prog.ids["run"])
    closing = R.parse((tmp_path / "out" / "closing-body.md").read_text(encoding="utf-8"))
    assert closing["beacon"] == {"source": "nist", "pulse_index": index, "output_value": out.hex(),
                                 "certificate_id": pulse["certificateId"].lower()}
    (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
    assert entry["provisional"] is True and entry["state"] == "open" and entry["outputs_trusted"] is False


def test_rendered_context_reads_the_case_frontmatter(tmp_path):
    pm = tmp_path / "prompt.md"
    pm.write_text("---\nappend_system_prompt: |\n  # A\n\n  line two\n---\nbody\n", encoding="utf-8")
    assert rr.rendered_context(pm) == "# A\n\nline two\n"
    pm.write_text("no frontmatter\n", encoding="utf-8")
    assert rr.rendered_context(pm) == ""


def test_an_unchecked_item_is_recorded_everywhere_and_the_validity_is_unknown(world, tmp_path):
    """No audit inputs and no image digest: the section 7 checks that need them did not run. The run closes
    (nothing voids it) but its validity is `unknown`, never read as a pass, and every output says so."""
    prog = build_programme(world)
    summary = do_run(world, prog, tmp_path)
    v = summary["validity"]
    assert summary["state"] == "closed" and v["void"] == [] and v["verdict"] == "unknown"
    assert any("image" in u for u in v["unchecked"]) and any(prog.ids["g0"] in u for u in v["unchecked"])
    out = tmp_path / "out"
    assert read_json(out / "scores.json")["validity"] == v
    assert read_json(out / "run-log.json")["validity"] == v and read_json(out / "validity.json") == v
    (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
    assert entry["validity"] == v
    closing = R.parse((out / "closing-body.md").read_text(encoding="utf-8"))
    assert closing["validity"]["verdict"] == "unknown"
    assert closing["validity"]["sha256"] == hashlib.sha256((out / "validity.json").read_bytes()).hexdigest()
    # condition 4 counts it as it counts a void run.
    c4 = verdict.condition_4(verdict.load_ledger(tmp_path / "ledger" / "runs.json"), TH, permutations=50,
                             now=RT + 3600, closings=verdict.coord_closings(client(prog.fake)))
    assert c4["runs"][0]["noise_moved"] is True and c4["runs"][0]["validity"] == "unknown"


# --- execute once: coord's "execution opened" finding, not a local file (A2, run.py) ---------------


def _executions(prog: Prog, registration: str) -> list[dict]:
    return rr.CoordExecutions(client(prog.fake)).list(registration)


def test_the_execution_finding_is_posted_and_read_back_before_the_first_agent_job(world, tmp_path):
    prog = build_programme(world)
    rid = prog.ids["run"]
    at_first_job = []

    def agent(job):
        if not at_first_job:
            at_first_job.append(_executions(prog, rid))
        return world.agent(job)

    summary = do_run(world, prog, tmp_path, agent=rr.CallableAgent(agent), post_closing=False)
    (listed,) = at_first_job[0]
    assert listed["registration"] == rid and listed["evaluator"] == EVAL and listed["executed_commit"] == EVAL
    assert listed["execution"] == summary["execution"] and listed["beacon_source"] == "drand"
    assert listed["finding_id"] == summary["execution_finding"]
    row = prog.fake.rows[summary["execution_finding"]]
    assert row["resource_keys"] == [f"factory-horizon:execution:{rid}"]
    assert rid in row["title"] and summary["execution"] in row["title"]
    assert rr.parse_execution(row["body"])["execution"] == summary["execution"]
    (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
    assert entry["execution_finding"] == summary["execution_finding"]


def test_a_run_coord_lists_an_execution_of_is_refused_on_another_host(world, tmp_path):
    """The ledger is a local file: a second host (here, a fresh ledger and outputs) still refuses, because
    coord lists the first execution. Nothing is recorded and no second finding is posted."""
    prog = build_programme(world)
    do_run(world, prog, tmp_path / "host-a", post_closing=False, out=tmp_path / "host-a" / "out",
           ledger=tmp_path / "host-a" / "ledger" / "runs.json")
    before = len(prog.fake.rows)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path / "host-b", out=tmp_path / "host-b" / "out",
               ledger=tmp_path / "host-b" / "ledger" / "runs.json")
    assert exc.value.reason == "already_executed" and "coord lists an execution" in exc.value.detail
    assert not (tmp_path / "host-b").exists() and len(prog.fake.rows) == before


class _Executions:
    """A stand-in for CoordExecutions: `listed` answers list (an exception raises), `post` records."""

    def __init__(self, listed=None, post_error=None, after_post=None):
        self.listed, self.post_error, self.after_post = listed if listed is not None else [], post_error, after_post
        self.posted: list[dict] = []

    def list(self, registration):
        if isinstance(self.listed, Exception):
            raise self.listed
        if self.posted and self.after_post is not None:
            return self.after_post(self.posted[-1])
        return [{**r, "finding_id": f"f{i}", "created_at": iso(G0 + i)} for i, r in enumerate(self.posted)] \
            + list(self.listed)

    def post(self, record):
        if self.post_error is not None:
            raise self.post_error
        self.posted.append(record)
        return {"finding_id": f"f{len(self.posted) - 1}", "created_at": iso(G0)}


@pytest.mark.parametrize("case, reason", [
    ("lookup", "execution_lookup_unknown"), ("post", "execution_unposted"), ("race", "already_executed")])
def test_execute_once_refuses_when_coord_cannot_show_this_is_the_first_execution(world, tmp_path, case, reason):
    prog = build_programme(world)
    if case == "lookup":
        ex = _Executions(listed=R.CoordError("GET /coord/agent-findings answered 503"))
    elif case == "post":
        ex = _Executions(post_error=R.CoordError("POST answered 500"))
    else:  # another host posted its execution first: coord lists it as the earliest
        ex = _Executions(after_post=lambda mine: [
            {**mine, "execution": "other", "finding_id": "theirs", "created_at": iso(G0 - 5)},
            {**mine, "finding_id": "mine", "created_at": iso(G0)}])
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, executions=ex, agent=rr.CallableAgent(lambda j: pytest.fail("an agent ran")))
    assert exc.value.reason == reason
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()


_HOLD_LOCK = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from replay import run as rr
with rr.ledger_lock(sys.argv[2]):
    print("held", flush=True)
    sys.stdin.readline()  # held until told to go
    if sys.argv[3] == "die":
        os._exit(9)  # dies holding it: the OS releases the lock, nothing is left to recover
"""


def test_the_ledger_lock_is_exclusive(tmp_path):
    """A7: an OS lock on a lock file that is never deleted; the pid/host/time it holds are diagnostics."""
    ledger = tmp_path / "runs.json"
    lock = tmp_path / "runs.json.lock"
    with rr.ledger_lock(ledger):
        assert lock.is_file()
        with pytest.raises(rr.Refused, match="ledger_locked"):
            with rr.ledger_lock(ledger, timeout=0.1):
                pass
    assert lock.is_file()  # never deleted, so no writer can remove a lock another holds
    lock.write_text("held")  # content decides nothing: the file is not held
    with rr.ledger_lock(ledger, timeout=0.1):
        doc = json.loads(lock.read_text())
        assert {"pid", "host", "time"} <= set(doc) and doc["pid"] == __import__("os").getpid()


@pytest.mark.parametrize("ending", ["release", "die"])
def test_another_process_holding_the_ledger_lock_blocks_until_it_exits(tmp_path, ending):
    ledger = tmp_path / "runs.json"
    holder = subprocess.Popen([sys.executable, "-c", _HOLD_LOCK, str(Path(rr.__file__).parents[1]), str(ledger),
                               ending], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(rr.Refused, match="ledger_locked"):
            with rr.ledger_lock(ledger, timeout=0.2):
                pass
        holder.stdin.write("go\n")
        holder.stdin.flush()
        holder.wait(timeout=30)
    finally:
        holder.kill()
    with rr.ledger_lock(ledger, timeout=5):  # released by the OS, whether it released or died
        pass


def test_a_failure_in_the_tail_still_closes_the_entry_void(world, tmp_path, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("scores.json could not be built")

    monkeypatch.setattr(rr, "scores_document", broken)
    prog = build_programme(world)
    summary = do_run(world, prog, tmp_path)
    assert summary["state"] == "void" and summary["error"]["detail"] == "scores.json could not be built"
    assert any("outputs or closing were not completed" in v for v in summary["void_reasons"])
    doc = read_json(tmp_path / "ledger" / "runs.json")
    (entry,) = doc["runs"]
    assert entry["finished"] and entry["state"] == "void" and entry["outputs_trusted"] is False
    assert [x["event"] for x in doc["executions"]] == ["armed", "closed"]
    with rr.ledger_lock(tmp_path / "ledger" / "runs.json", timeout=0.1):  # released (the file is never deleted)
        pass


@pytest.mark.parametrize("result", [{"exit": 0}, {"exit": 0, "server_tool_use": 0, "result_readable": False}])
def test_an_unreadable_agent_result_is_flagged_and_scored_zero(world, tmp_path, result):
    """Whether the agent used a server-side web tool is UNKNOWN without its result: scored 0, flagged."""
    prog = build_programme(world)

    def agent(job):
        world.agent(job)
        return dict(result)

    do_run(world, prog, tmp_path, agent=rr.CallableAgent(agent), post_closing=False)
    doc = read_json(tmp_path / "out" / "scores.json")
    rows = [r for r in doc["results"] + doc["impossible"] if r["agent_ran"]]
    assert rows and all(r["passed"] is False and "UNKNOWN" in r["flagged"] for r in rows)


def test_the_registered_files_are_hashed_at_the_definitions_commit_and_g0s_evaluator(world, tmp_path):
    prog = build_programme(world)
    asked = []

    def hashes(commit):
        asked.append(commit)
        return rr.definition_files_sha256()

    summary = do_run(world, prog, tmp_path, post_closing=False, file_hashes=hashes)
    assert summary["state"] == "open" and set(asked) == {EVAL} and len(asked) == 2  # definitions + g0's evaluator
    wrong = {k: "0" * 64 for k in rr.definition_files_sha256()}
    summary = do_run(world, build_programme(world), tmp_path / "b", post_closing=False,
                     out=tmp_path / "b" / "out", ledger=tmp_path / "b" / "runs.json", file_hashes=lambda c: wrong)
    assert summary["state"] == "void" and any("DEFINITIONS.md" in v for v in summary["void_reasons"])
    # The default reads this repository's git at the commit, not the working tree.
    head = git(ROOT, "rev-parse", "HEAD").strip()
    assert rr.evaluator_file_hashes(head) == R.file_hashes_at(ROOT, head)
    assert rr.evaluator_file_hashes("0" * 40) is None


# --- the verdict's runs, derived from the mirror and coord (A2, verdict.py; A9) -----------------------


class _VerdictMirror:
    """A stand-in for R.DevNotesMirror over a programme: each id's first mirror line is its coord body's
    sha256 (labelled as `labels` says, else by the list it is in); bodies of superseded registrations are
    those the programme kept; execution lines are the programme's fake origin's."""

    def __init__(self, prog: Prog, runs: list[str], closings: list[str], labels: dict | None = None):
        self.prog, self.runs, self.closings = prog, runs, closings
        self.labels = labels or {}
        self.notes: list[str] = []

    def ids(self, kind=None):
        every = list(self.runs) + list(self.closings)
        return [i for i in every if kind is None or self.first(i)["kind"] == kind]

    def first(self, fid):
        return {"kind": self.labels.get(fid, "run" if fid in self.runs else "closing"), "sha256": self.sha256(fid),
                "commit": "c" * 40}

    def executions(self, registration):
        return self.prog.dev_notes().executions(registration)

    def sha256(self, fid):
        row = self.prog.fake.rows.get(fid)
        return R.body_sha256(row["body"]) if row else None

    def body(self, fid):
        return self.prog.bodies[fid][0] if fid in self.prog.kept else None

    def committed_at(self, fid):
        return self.prog.bodies[fid][1] if fid in self.prog.kept else None


DUE = RT + TH["replay"]["run_close_weeks"] * 7 * 86400
# What the derivation reads besides coord and the mirror: here, the drand round the closings carry.
INPUTS = verdict.SealInputs(rounds=lambda n: ROUND_JSON if n == ROUND else None)


def test_the_verdict_derives_the_runs_from_the_mirror_not_the_ledger(clean):
    prog, tmp, rid = clean["prog"], clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    cache = verdict.load_ledger(tmp / "ledger" / "runs.json")
    pushed = dataclasses.replace(INPUTS, mirrored_at=lambda r: prog.bodies[r][1])
    derived = verdict.derive_ledger(mirror=_VerdictMirror(prog, [rid], [cid]), reader=client(prog.fake),
                                    thresholds=TH, cache=cache, now=RT + 3600, inputs=pushed)
    (run,) = derived["runs"]
    assert run["registration"] == rid and run["carried_out"] and run["closing_registration"] == cid
    assert run["outputs_trusted"] is True and run["settled"] == "outputs_verified"
    assert run["validity"] == read_json(tmp / "out" / "validity.json")  # from validity.json, hashed by the closing
    # The ledger's flags are not read: a cache that says untrusted, uncounted and void changes nothing.
    lying = copy.deepcopy(cache)
    lying["runs"][0].update(outputs_trusted=False, counted=False, state="void", carried_out=False,
                            validity={"void": [], "unchecked": [], "verdict": "clean"})
    again = verdict.derive_ledger(mirror=_VerdictMirror(prog, [rid], [cid]), reader=client(prog.fake),
                                  thresholds=TH, cache=lying, now=RT + 3600, inputs=pushed)
    assert again["runs"] == derived["runs"]
    c4 = verdict.condition_4(derived, TH, permutations=50)
    assert c4["k"] == 1


def test_a_mirrored_run_with_no_ledger_entry_and_no_closing_is_void_and_counted_once_due(clean):
    """A run carried out on a host whose ledger never reached the analyst still counts: its mirror line is
    the record, and with no closing within run_close_weeks it is void (condition 4 reads it as moved)."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    other = str(uuid.uuid4())
    prog.fake.add(other, prog.fake.rows[rid]["body"], RT - 86400 - 3600)
    cache = verdict.load_ledger(tmp / "ledger" / "runs.json")
    mirror = _VerdictMirror(prog, [rid, other], [cid])
    early = verdict.derive_ledger(mirror=mirror, reader=client(prog.fake), thresholds=TH, cache=cache,
                                  now=DUE - 1, inputs=INPUTS)
    assert {r["registration"]: r["state"] for r in early["runs"]}[other] == "open"
    with pytest.raises(verdict.AnalysisError, match="neither closed nor void"):
        verdict.condition_4(early, TH, permutations=50)
    late = verdict.derive_ledger(mirror=mirror, reader=client(prog.fake), thresholds=TH, cache=cache, now=DUE + 1,
                                 inputs=INPUTS)
    run = next(r for r in late["runs"] if r["registration"] == other)
    assert run["carried_out"] and run["counted"] and run["state"] == "void"
    assert any("no closing registration" in v for v in run["void_reasons"])
    c4 = verdict.condition_4(late, TH, permutations=50)
    assert c4["k"] == 2 and any(r["registration"] == other and r["noise_moved"] for r in c4["runs"])


def test_a_closed_runs_outputs_not_on_this_host_are_unknown(clean, tmp_path):
    prog, rid = clean["prog"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    with pytest.raises(verdict.AnalysisError, match="not on this host"):
        verdict.derive_ledger(mirror=_VerdictMirror(prog, [rid], [cid]), reader=client(prog.fake), thresholds=TH,
                              cache=None, now=RT + 3600)


# --- settling a NIST-seeded run (A3) ---------------------------------------------------------------


def _nist_run(world, tmp_path):
    """A NIST-seeded execution of a fresh programme, as test_the_nist_fallback... runs it."""
    pulse = json.loads((ROOT / P["vectors"]["nist_pulse_file"]).read_text(encoding="utf-8"))
    pem = (ROOT / P["nist"]["certificate_file"]).read_bytes()
    target_ms = nist.pulse_time_ms(pulse)
    rnd = drand.round_at_or_after(target_ms // 1000, P)
    base = P["nist"]["base_url"]
    chain = P["nist"]["chain_index"]
    index = pulse["pulseIndex"]
    previous = {"chainIndex": chain, "pulseIndex": index - 1, "timeStamp": "2026-12-08T00:13:00.000Z"}
    served = {f"{base}/pulse/time/{target_ms}": {"pulse": pulse},
              f"{base}/chain/{chain}/pulse/{index}": {"pulse": pulse},
              f"{base}/chain/{chain}/pulse/{index - 1}": {"pulse": previous}}

    def get(url: str):
        if url in served:
            return 200, json.dumps(served[url]).encode()
        if url == f"{base}/certificate/{pulse['certificateId']}":
            return 200, pem
        return 503, b"unavailable"

    prog = build_programme(world, round_number=rnd)
    rt = drand.round_time(rnd, P)
    summary = do_run(world, prog, tmp_path, http_get=get, now=rt + P["nist"]["fallback_wait_seconds"] + 60)
    assert summary["provisional"] is True
    return prog, rnd, summary


def _settle_logs(prog, rnd, run_id, any_verifies):
    data = json.dumps({"mode": "settle", "registration": prog.ids["run"], "round": rnd, "any_verifies": any_verifies,
                       "github": {"github_run_id": str(run_id), "github_run_attempt": "1", "github_sha": EVAL,
                                  "github_ref": "refs/tags/evaluator-1"}}).encode()
    open_, _ = schedule.settle_window(rnd, P)
    gh = {"run_id": run_id, "started_at": iso(open_ + 60), "mode": "settle", "registration": prog.ids["run"],
          "round": rnd, "head_sha": EVAL, "conclusion": "success"}
    return data, gh


def test_a_verifying_settle_read_releases_the_nist_execution_for_one_drand_re_execution(world, tmp_path, monkeypatch):
    prog, rnd, first = _nist_run(world, tmp_path)
    rid, ledger = prog.ids["run"], tmp_path / "ledger" / "runs.json"
    data, gh = _settle_logs(prog, rnd, 41, True)
    close = schedule.settle_window(rnd, P)[1]
    kw = dict(reader=client(prog.fake), ledger=ledger, params=P, store=rr.BodyStore(prog.source()),
              github_runs=[gh], attested_log=lambda r: data if r["run_id"] == 41 else None, poster=client(prog.fake))
    with pytest.raises(rr.Refused, match="settle_window_open"):
        rr.settle_provisional(rid, now=close - 1, **kw)
    with pytest.raises(rr.Refused, match="settle_unknown"):
        rr.settle_provisional(rid, now=close + 1, **{**kw, "github_runs": None})
    got = rr.settle_provisional(rid, now=close + 1, **kw)
    assert got["counted"] is False and got["settle_read"]["any_verifies"] is True
    (entry,) = read_json(ledger)["runs"]
    assert entry["counted"] is False and entry["settle_read"]["run_id"] == 41 and "drand" in entry["not_counted_reason"]
    with pytest.raises(rr.Refused, match="already_settled"):
        rr.settle_provisional(rid, now=close + 2, **kw)

    # The drand re-execution: permitted once, and only on a settle read derived from GitHub's record.
    monkeypatch.setattr(drand, "verify_round", lambda round_json, number, p: None)
    rounds = {rnd: dict(ROUND_JSON, round=rnd)}
    check = lambda reg, r, ev: R.settle_decision(reg, r, ev, github_runs=[gh], attested_log=lambda _r: data, p=P)
    refused = lambda reg, r, ev: R.settle_decision(reg, r, ev, github_runs=None, attested_log=lambda _r: data, p=P)
    later = close + 3600
    with pytest.raises(rr.Refused, match="already_executed"):
        do_run(world, prog, tmp_path, http_get=drand_get(rounds), now=later, settle_check=refused,
               out=tmp_path / "out2")
    assert not (tmp_path / "out2").exists()
    second = do_run(world, prog, tmp_path, http_get=drand_get(rounds), now=later, settle_check=check,
                    out=tmp_path / "out2")
    assert second["provisional"] is False and second["execution"] != first["execution"]
    runs = read_json(ledger)["runs"]
    assert [r["beacon"] for r in runs] == ["nist", "drand"]
    with pytest.raises(rr.Refused, match="already_executed"):
        do_run(world, prog, tmp_path, http_get=drand_get(rounds), now=later + 1, settle_check=check,
               out=tmp_path / "out3")


def test_a_settle_read_that_does_not_verify_posts_the_nist_closing(world, tmp_path):
    prog, rnd, _first = _nist_run(world, tmp_path)
    rid, ledger = prog.ids["run"], tmp_path / "ledger" / "runs.json"
    data, gh = _settle_logs(prog, rnd, 42, False)
    arts = tmp_path / "artifacts" / "42"
    arts.mkdir(parents=True)
    (arts / "settle-log.json").write_bytes(data)
    (arts / "attestation.json").write_bytes(b"{}")
    close = schedule.settle_window(rnd, P)[1]
    got = rr.settle_provisional(rid, reader=client(prog.fake), ledger=ledger, now=close + 1, params=P,
                                store=rr.BodyStore(prog.source()), github_runs=[gh],
                                attested_log=lambda r: data, artifacts=tmp_path / "artifacts",
                                poster=client(prog.fake))
    assert got["counted"] is True and got["closing_registration"]
    closing = R.parse(prog.fake.rows[got["closing_registration"]]["body"])
    assert closing["beacon"]["source"] == "nist" and [r["run_id"] for r in closing["settle_runs"]] == [42]
    assert closing["settle_runs"][0]["log"]["sha256"] == hashlib.sha256(data).hexdigest()
    assert R.settle_run_differences(closing["settle_runs"][0], gh) == []
    (entry,) = read_json(ledger)["runs"]
    assert entry["closing_registration"] == got["closing_registration"] and entry["counted"] is True
    assert got["mirror_files"][R.STATUS_PATH] == got["status_mirror_line"]


# --- round 3: the mirror on dev-notes origin/main before the round (A3) -------------------------------


def _no_agent(_job):
    pytest.fail("an agent job ran")


@pytest.mark.parametrize("state, pushed, reason, code", [
    ("not_mirrored", None, "not_mirrored_before_round", 3),
    ("mirrored", RT, "not_mirrored_before_round", 3),  # pushed AT the round's time: not before it
    ("mirrored", RT + 60, "not_mirrored_before_round", 3),
    ("unknown", None, "mirror_unknown", 2)])
def test_a_run_not_mirrored_on_origin_before_its_round_is_refused_and_spends_nothing(world, tmp_path, state, pushed,
                                                                                      reason, code):
    prog = build_programme(world)
    origin = prog.dev_notes()
    origin.state, origin.pushed_at = state, pushed
    before = len(prog.fake.rows)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, agent=rr.CallableAgent(_no_agent), http_get=forbid)
    assert exc.value.reason == reason and rr._exit_for(exc.value) == code
    assert not (tmp_path / "out").exists() and not (tmp_path / "ledger").exists()
    assert len(prog.fake.rows) == before and origin.lines == []  # no execution finding, no execution line


def test_a_run_with_no_dev_notes_origin_is_refused_as_unknown(world, tmp_path):
    prog = build_programme(world)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, origin=None, agent=rr.CallableAgent(_no_agent), http_get=forbid)
    assert exc.value.reason == "mirror_unknown" and rr._exit_for(exc.value) == 2


def _bare_and_clone(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(remote), str(seed)], check=True, capture_output=True)
    (seed / "ledgers" / "horizon").mkdir(parents=True)
    (seed / R.STATUS_PATH).write_text("# STATUS\n", encoding="utf-8")
    git(seed, "add", "--all")
    git(seed, *IDENT, "commit", "-q", "-m", "status")
    git(seed, "push", "-q", "origin", "HEAD:refs/heads/main")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True, capture_output=True)
    return remote, seed, clone


def _publish_to(seed: Path, files: dict[str, str]) -> str:
    for rel, text in files.items():
        path = seed / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if rel == R.STATUS_PATH:
            text = path.read_text(encoding="utf-8") + text + "\n"
        path.write_bytes(text.encode("utf-8"))
    git(seed, "add", "--all")
    git(seed, *IDENT, "commit", "-q", "-m", "publish")
    git(seed, "push", "-q", "origin", "HEAD:refs/heads/main")
    return git(seed, "rev-parse", "HEAD").strip()


def test_dev_notes_origin_reads_the_remote_and_githubs_push_record(world, tmp_path):
    prog = build_programme(world)
    rid = prog.ids["run"]
    body = prog.bodies[rid][0]
    remote, seed, clone = _bare_and_clone(tmp_path)
    activity: list[dict] = []
    origin = rr.DevNotesOrigin(clone, activity=lambda: activity)
    assert origin.mirrored(rid)["state"] == "not_mirrored"  # no line on the remote
    sha = _publish_to(seed, R.mirror_files("run", rid, body.split("\n", 1)[0], body))
    # The clone's own refs are stale: the remote is read.
    got = origin.mirrored(rid)
    assert got["state"] == "not_mirrored" and "activity record shows no push" in got["why"]
    activity.append({"id": 1, "after": sha, "timestamp": iso(RT - 3600), "ref": "refs/heads/main"})
    got = origin.mirrored(rid)
    assert got["state"] == "mirrored" and got["commit"] == sha and got["pushed_at"] == RT - 3600
    assert got["body"] == body
    assert rr.mirrored_before_round(rid, origin, P)["kind"] == "run"
    activity[0]["timestamp"] = iso(RT + 1)
    with pytest.raises(rr.Refused, match="not_mirrored_before_round"):
        rr.mirrored_before_round(rid, origin, P)

    def broken():
        raise RuntimeError("GitHub answered 502")

    assert rr.DevNotesOrigin(clone, activity=broken).mirrored(rid)["state"] == "unknown"
    git(clone, "remote", "set-url", "origin", str(tmp_path / "nowhere"))
    assert origin.mirrored(rid)["state"] == "unknown"


# --- round 3: the execution line, mirrored before the first agent job (A4) ---------------------------


def test_the_execution_line_is_mirrored_before_the_first_agent_job_and_the_closing_names_it(world, tmp_path):
    prog = build_programme(world)
    rid = prog.ids["run"]
    seen = []

    def agent(job):
        if not seen:
            seen.append(prog.dev_notes().executions(rid))
        return world.agent(job)

    summary = do_run(world, prog, tmp_path, agent=rr.CallableAgent(agent))
    (line,) = seen[0]
    assert line == {"registration": rid, "execution": summary["execution"], "source": "drand",
                    "commit": line["commit"]}
    closing = R.parse((tmp_path / "out" / "closing-body.md").read_text(encoding="utf-8"))
    assert closing["execution"] == summary["execution"]
    (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
    assert entry["execution_line_commit"] == line["commit"]


def test_a_prior_execution_line_on_origin_refuses_and_spends_nothing(world, tmp_path):
    prog = build_programme(world)
    rid = prog.ids["run"]
    prog.dev_notes().append_execution(R.execution_mirror_line(rid, "a" * 32, "drand"))
    before = len(prog.fake.rows)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, agent=rr.CallableAgent(_no_agent), http_get=forbid)
    assert exc.value.reason == "already_executed" and "execution line" in exc.value.detail
    assert len(prog.fake.rows) == before and not (tmp_path / "ledger").exists()


@pytest.mark.parametrize("fail", ["append", "list"])
def test_an_execution_line_not_shown_on_origin_runs_no_agent_job(world, tmp_path, fail):
    prog = build_programme(world)
    origin = prog.dev_notes()
    if fail == "append":
        origin.append_error = R.MirrorError("push rejected")
    with pytest.raises(rr.Refused) as exc:
        if fail == "list":
            class Flaky(FakeOrigin):
                pushed = False

                def append_execution(self, line):
                    Flaky.pushed = True
                    return super().append_execution(line)

                def executions(self, registration):
                    if Flaky.pushed:  # the read-back after the push fails
                        raise R.MirrorError("ls-remote failed")
                    return super().executions(registration)
            flaky = Flaky(prog)
            do_run(world, prog, tmp_path, origin=flaky, agent=rr.CallableAgent(_no_agent))
        else:
            do_run(world, prog, tmp_path, agent=rr.CallableAgent(_no_agent))
    if fail == "append":
        assert exc.value.reason == "execution_unmirrored" and exc.value.carried_out is False
        assert rr._exit_for(exc.value) == 2
        assert not (tmp_path / "ledger").exists()
    else:  # the line was pushed: the run counts even though no agent job ran, recorded closed void (A5)
        assert exc.value.reason == "execution_lookup_unknown" and exc.value.carried_out is True
        assert rr._exit_for(exc.value) == rr.EXIT_RUN_FAILED
        (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
        assert entry["carried_out"] and entry["counted"] and entry["state"] == "void"
        assert entry["error"]["reason"] == "execution_lookup_unknown"
        assert entry["validity"]["verdict"] == "void"


def test_a_push_that_returned_0_then_failed_counts_the_run_void(world, tmp_path):
    """A5: once the execution line's push returned 0, a failure afterwards (here, the read-back inside
    append_execution) is carried out: the ledger entry is opened and closed void, exit 5."""
    prog = build_programme(world)
    origin = prog.dev_notes()
    origin.append_error = rr.ExecutionPushed("d" * 40, "fetch failed after the push")
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, origin=origin, agent=rr.CallableAgent(_no_agent))
    assert exc.value.carried_out is True and rr._exit_for(exc.value) == rr.EXIT_RUN_FAILED
    (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
    assert entry["state"] == "void" and entry["counted"] and entry["execution_line_commit"] == "d" * 40
    # A line for (registration, source) found on the new base inside a retry writes nothing: not carried out.
    prog2 = build_programme(world)
    origin2 = prog2.dev_notes()
    origin2.append_error = rr.ExecutionAlreadyMirrored("a line is on the new base")
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog2, tmp_path / "b", origin=origin2, agent=rr.CallableAgent(_no_agent))
    assert exc.value.reason == "already_executed" and exc.value.carried_out is False
    assert not (tmp_path / "b" / "ledger").exists()


def test_dev_notes_origin_pushes_the_execution_line_and_reads_it_back(world, tmp_path):
    remote, seed, clone = _bare_and_clone(tmp_path)
    rid = str(uuid.uuid4())
    origin = rr.DevNotesOrigin(clone)
    line = R.execution_mirror_line(rid, "a" * 32, "nist")
    # A peer pushes between this clone's last fetch and the push: the push is retried on the new main.
    _publish_to(seed, {R.STATUS_PATH: "peer line"})
    commit_sha = origin.append_execution(line)
    head = subprocess.run(["git", "-C", str(remote), "rev-parse", "main"], capture_output=True,
                          text=True).stdout.strip()
    assert head == commit_sha
    status = subprocess.run(["git", "-C", str(remote), "show", f"main:{R.STATUS_PATH}"], capture_output=True,
                            text=True).stdout
    assert "peer line" in status and line in status.splitlines()
    assert [x["execution"] for x in origin.executions(rid)] == ["a" * 32]
    assert git(clone, "status", "--porcelain").strip() == ""  # the working tree is never touched


# --- round 3: the runs ledger lock and closing (A12) ---------------------------------------------------


def test_closing_the_entry_is_retried_and_a_carried_out_run_never_exits_2(world, tmp_path, monkeypatch):
    real = rr.close_ledger_entry
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise rr.Refused("ledger_locked", "held")
        return real(*a, **k)

    monkeypatch.setattr(rr, "close_ledger_entry", flaky)
    prog = build_programme(world)
    summary = do_run(world, prog, tmp_path, post_closing=False)
    assert len(calls) == 2 and summary["error"] is None
    (entry,) = read_json(tmp_path / "ledger" / "runs.json")["runs"]
    assert entry["finished"]

    monkeypatch.setattr(rr, "close_ledger_entry", lambda *a, **k: (_ for _ in ()).throw(rr.Refused("ledger_locked")))
    prog2 = build_programme(world)
    summary = do_run(world, prog2, tmp_path / "b", post_closing=False, out=tmp_path / "b" / "out",
                     ledger=tmp_path / "b" / "runs.json", close_attempts=2)
    assert summary["error"]["reason"] == "ledger_unclosed"
    assert rr._exit_for(rr.Refused("ledger_locked", carried_out=True)) == rr.EXIT_RUN_FAILED


# --- round 3: the settle artifact's attestation (A1) ---------------------------------------------------


def _attested(run_id=41, attempt=1, ref="refs/tags/evaluator-1", digest=EVAL, env="github-hosted"):
    return [{"verificationResult": {"signature": {"certificate": {
        "runInvocationURI": f"https://github.com/qontinui/qontinui-factory-evals/actions/runs/{run_id}/attempts/{attempt}",
        "buildSignerURI": f"https://github.com/qontinui/qontinui-factory-evals/.github/workflows/settle.yml@{ref}",
        "sourceRepositoryRef": ref, "sourceRepositoryDigest": digest, "runnerEnvironment": env}}}}]


def test_the_settle_log_counts_only_when_attested_by_that_runs_first_attempt_from_a_tag(tmp_path):
    assert rr.attestation_matches(_attested(), run_id=41, evaluator=EVAL) is None
    for bad, why in [(_attested(run_id=40), "not settle run 41"), (_attested(attempt=2), "attempt 2"),
                     (_attested(ref="refs/heads/main"), "not the settle workflow at a tag"),
                     (_attested(digest="f" * 40), "not the evaluator"),
                     (_attested(env="self-hosted"), "runner"), ([], "no verified attestation")]:
        assert why in rr.attestation_matches(bad, run_id=41, evaluator=EVAL)
    calls = []

    def runner(out):
        def run(argv, **kw):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0, json.dumps(out).encode(), b"")
        return run

    path = tmp_path / "settle-log.json"
    path.write_bytes(json.dumps({"github": {"github_run_attempt": "1"}}).encode())
    assert rr.gh_attestation_verify(path, run_id=41, evaluator=EVAL, runner=runner(_attested())) is True
    assert "--source-ref" not in calls[-1]
    argv = calls[-1]
    for flag, value in (("--repo", "qontinui/qontinui-factory-evals"),
                        ("--signer-workflow", "qontinui/qontinui-factory-evals/.github/workflows/settle.yml"),
                        ("--source-digest", EVAL), ("--format", "json")):
        assert argv[argv.index(flag) + 1] == value
    assert "--deny-self-hosted-runners" in argv
    assert rr.gh_attestation_verify(path, run_id=42, evaluator=EVAL, runner=runner(_attested())) is False
    failing = lambda argv, **kw: subprocess.CompletedProcess(argv, 1, b"", b"no")
    assert rr.gh_attestation_verify(path, run_id=41, evaluator=EVAL, runner=failing) is False
    # The reader verifies at the run's id and the evaluator; with no evaluator nothing is read.
    (tmp_path / "41").mkdir()
    (tmp_path / "41" / "settle-log.json").write_bytes(b"log")
    seen = []
    reader = rr.attested_log_reader(tmp_path, verify=lambda p, **kw: seen.append(kw) or True, evaluator=EVAL)
    assert reader({"run_id": 41}) == b"log" and seen == [{"run_id": 41, "evaluator": EVAL, "anomalies": []}]
    assert reader({"run_id": 41, "head_branch": "evaluator-1"}) == b"log"
    assert seen[-1] == {"run_id": 41, "evaluator": EVAL, "tag": "evaluator-1", "anomalies": []}
    assert rr.attested_log_reader(tmp_path, verify=lambda p, **kw: True)({"run_id": 41}) is None


def test_one_matching_attestation_suffices_and_the_others_are_anomalies(tmp_path):
    """A3: an attestation of attempt 2 (or of another tag) beside one that matches every pin does not
    reject the log; it is recorded. The log's own attempt must match; a known tag is passed as
    --source-ref and pinned on the certificate."""
    both = _attested(attempt=2) + _attested()
    notes = []
    assert rr.attestation_matches(both, run_id=41, evaluator=EVAL, anomalies=notes) is None
    assert len(notes) == 1 and "attempt 2" in notes[0]
    assert "attempt 2" in rr.attestation_matches(_attested(attempt=2), run_id=41, evaluator=EVAL)
    assert "the log says attempt '2'" in rr.attestation_matches(_attested(), run_id=41, evaluator=EVAL,
                                                                 log_attempt="2")
    assert rr.attestation_matches(_attested(), run_id=41, evaluator=EVAL, log_attempt="1") is None
    assert rr.attestation_matches(_attested(), run_id=41, evaluator=EVAL, tag="evaluator-1") is None
    assert "not the tag" in rr.attestation_matches(_attested(), run_id=41, evaluator=EVAL, tag="evaluator-2")
    calls = []

    def runner(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps(both).encode(), b"")
    path = tmp_path / "settle-log.json"
    path.write_bytes(json.dumps({"github": {"github_run_attempt": "1"}}).encode())
    found: list = []
    assert rr.gh_attestation_verify(path, run_id=41, evaluator=EVAL, tag="evaluator-1", runner=runner,
                                    anomalies=found) is True
    assert calls[-1][calls[-1].index("--source-ref") + 1] == "refs/tags/evaluator-1"
    assert len(found) == 1 and found[0].startswith("settle run 41: ")
    assert not hasattr(rr, "ATTESTATION_ANOMALIES")  # no module global: they travel with the read
    # The reader keeps what its verifications recorded, for the read it belongs to.
    (tmp_path / "41").mkdir()
    (tmp_path / "41" / "settle-log.json").write_bytes(path.read_bytes())
    logs = rr.attested_log_reader(tmp_path, evaluator=EVAL,
                                  verify=lambda p, **kw: rr.gh_attestation_verify(p, runner=runner, **kw))
    assert logs({"run_id": 41}) is not None and len(logs.anomalies) == 1
    path.write_bytes(json.dumps({"github": {"github_run_attempt": "2"}}).encode())
    assert rr.gh_attestation_verify(path, run_id=41, evaluator=EVAL, runner=runner) is False
    path.write_bytes(b"not json")
    assert rr.gh_attestation_verify(path, run_id=41, evaluator=EVAL, runner=runner) is False


# --- round 3: settling a NIST run with no settling read; GitHub's values verbatim (A2, A9) -------------


def test_a_nist_run_with_no_settling_read_posts_a_void_closing(world, tmp_path):
    prog, rnd, _first = _nist_run(world, tmp_path)
    rid, ledger = prog.ids["run"], tmp_path / "ledger" / "runs.json"
    open_, close = schedule.settle_window(rnd, P)
    # In the window: a run at another commit (its title unreadable) and none that counts. Neither needs
    # artifacts, and the closing carries GitHub's values as they are.
    other = {"run_id": 50, "started_at": iso(open_ + 30), "mode": None, "registration": None, "round": None,
             "head_sha": "f" * 40, "conclusion": "success", "run_attempt": 1}
    got = rr.settle_provisional(rid, reader=client(prog.fake), ledger=ledger, now=close + 1, params=P,
                                store=rr.BodyStore(prog.source()), github_runs=[other],
                                attested_log=lambda r: None, artifacts=None, poster=client(prog.fake))
    assert got["settle_read"]["state"] == "no_settling_read" and got["state"] == "void"
    closing = R.parse(prog.fake.rows[got["closing_registration"]]["body"])
    (carried,) = closing["settle_runs"]
    assert (carried["mode"], carried["registration"], carried["round"], carried["log"], carried["attestation"]) \
        == (None, None, None, None, None)
    assert closing["validity"]["verdict"] == "void" and closing["validity"]["path"] == "settle-validity.json"
    settled = read_json(tmp_path / "out" / "settle-validity.json")
    assert settled["verdict"] == "void" and any("no settling read" in v for v in settled["void"])
    assert closing["outputs"]["settle-validity.json"] == closing["validity"]["sha256"]
    (entry,) = read_json(ledger)["runs"]
    assert entry["state"] == "void" and any("no settling read" in v for v in entry["void_reasons"])
    # The verdict derives the same: void, counted, with the closing's own reason and its section 4 one.
    mirror = _VerdictMirror(prog, [rid], [got["closing_registration"]])
    derived = verdict.derive_ledger(mirror=mirror, reader=client(prog.fake), thresholds=TH,
                                    cache=verdict.load_ledger(ledger), now=close + 2,
                                    inputs=verdict.SealInputs(github_runs=[other]))
    (run,) = derived["runs"]
    assert run["carried_out"] and run["state"] == "void"
    # The verdict's own section 4 reason, not only the one the closing carries in its validity: a closing
    # posted with a clean validity by a session that chose its outcome is still void.
    assert any("is NIST-seeded and has no settling read (no_settling_read" in v for v in run["void_reasons"])


def test_a_could_count_run_still_needs_its_artifacts(world, tmp_path):
    prog, rnd, _first = _nist_run(world, tmp_path)
    data, gh = _settle_logs(prog, rnd, 42, False)
    close = schedule.settle_window(rnd, P)[1]
    with pytest.raises(rr.Refused, match="settle_artifacts_missing"):
        rr.settle_provisional(prog.ids["run"], reader=client(prog.fake), ledger=tmp_path / "ledger" / "runs.json",
                              now=close + 1, params=P, store=rr.BodyStore(prog.source()), github_runs=[gh],
                              attested_log=lambda r: data, artifacts=tmp_path / "none", poster=client(prog.fake))


# --- round 3: the verdict's derivation (B1, A3, A4, A5, A7) ---------------------------------------------


def _derive(prog, tmp, mirror, inputs=INPUTS, now=RT + 3600, thresholds=TH, reader=None):
    """The derivation; unless the test says otherwise, each registration's mirror reached dev-notes main
    (GitHub's activity record) when it was posted."""
    if inputs.mirrored_at is None:
        inputs = dataclasses.replace(inputs, mirrored_at=lambda r: prog.bodies[r][1] if r in prog.bodies else None)
    return verdict.derive_ledger(mirror=mirror, reader=reader or client(prog.fake), thresholds=thresholds,
                                 cache=verdict.load_ledger(tmp / "ledger" / "runs.json"), now=now, inputs=inputs)


def test_the_derivation_validates_the_deciding_closing(clean):
    """B1: the closing is validated in a Context built from what the derivation reads: without the round
    it is unchecked (unknown), with a round the pinned chain does not serve so it is void."""
    prog, tmp, rid = clean["prog"], clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    mirror = _VerdictMirror(prog, [rid], [cid])
    (run,) = _derive(prog, tmp, mirror)["runs"]
    assert run["validity"]["verdict"] == "clean" and run["state"] == "closed"
    (run,) = _derive(prog, tmp, mirror, inputs=verdict.SealInputs())["runs"]
    assert run["validity"]["verdict"] == "unknown"
    assert any("round 6708597 was not fetched" in u for u in run["validity"]["unchecked"])
    other = dict(ROUND_JSON, signature="00" * 96)
    (run,) = _derive(prog, tmp, mirror, inputs=verdict.SealInputs(rounds=lambda n: other))["runs"]
    assert run["state"] == "void" and any("not the one the pinned chain serves" in v for v in run["void_reasons"])


def test_execution_lines_decide_which_closing_counts(clean):
    """A4: more than one execution line per source voids the run, and a closing naming another execution
    than the first line's is void."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    mirror = _VerdictMirror(prog, [rid], [cid])
    origin = prog.dev_notes()
    first = origin.lines[0]["execution"]
    origin.lines.append({"registration": rid, "execution": "b" * 32, "source": "drand", "commit": "d" * 40})
    (run,) = _derive(prog, tmp, mirror)["runs"]
    assert run["state"] == "void" and any("2 execution lines" in v for v in run["void_reasons"])
    origin.lines[:] = [{"registration": rid, "execution": "c" * 32, "source": "drand", "commit": "d" * 40},
                       {**origin.lines[0], "execution": first}]
    (run,) = _derive(prog, tmp, mirror)["runs"]
    assert any(f"names execution {first}, not the first execution line" in v for v in run["void_reasons"])
    origin.lines[:] = []
    (run,) = _derive(prog, tmp, mirror)["runs"]
    assert any("not the first execution line" in v for v in run["void_reasons"])
    # A drand execution beside a NIST one, with no verifying settle read: void.
    origin.lines[:] = [{"registration": rid, "execution": "e" * 32, "source": "nist", "commit": "d" * 40},
                       {"registration": rid, "execution": first, "source": "drand", "commit": "d" * 40}]
    (run,) = _derive(prog, tmp, mirror, inputs=verdict.SealInputs(rounds=INPUTS.rounds, github_runs=[]))["runs"]
    assert any("executed on the drand seed after a NIST execution" in v for v in run["void_reasons"])


def test_enumeration_is_by_body_kind_and_anomalies_are_published_not_refused(clean):
    """A3/A5: a label that is not the body's kind is an anomaly and the id is read by its body; an id coord
    reads back absent is an anomaly, never a refusal."""
    prog, tmp, rid = clean["prog"], clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    ghost = str(uuid.uuid4())
    mirror = _VerdictMirror(prog, [ghost], [rid, cid], labels={rid: "closing", cid: "run", ghost: "run"})
    derived = _derive(prog, tmp, mirror)
    (run,) = derived["runs"]
    assert run["registration"] == rid and run["closing_registration"] == cid and run["state"] == "closed"
    kinds = {a["id"]: a["anomaly"] for a in derived["anomalies"]}
    assert kinds == {rid: "label_mismatch", cid: "label_mismatch", ghost: "absent"}
    result_doc = {"anomalies": derived["anomalies"]}
    assert result_doc["anomalies"]


def test_a_carried_out_run_whose_body_cannot_be_verified_is_void_and_counted(clean):
    """A5: a run superseded after its round whose mirrored body does not verify is void and counted; a
    freeze it names that reads back absent voids it too. Neither refuses the verdict."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    prog.supersede("run", RT + 10)
    derived = _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid]))
    (run,) = derived["runs"]
    assert run["carried_out"] and run["counted"] and run["state"] == "void"
    assert any("cannot be verified" in v for v in run["void_reasons"])
    assert {a["id"]: a["anomaly"] for a in derived["anomalies"]}[rid] == "unverified"
    c4 = verdict.condition_4(derived, TH, permutations=50)
    assert c4["k"] == 1 and c4["runs"][0]["noise_moved"]

    prog2 = copy.deepcopy(clean["prog"])
    del prog2.fake.rows[prog2.ids["sched"]]  # a registration the run names through its freezes
    (run,) = _derive(prog2, tmp, _VerdictMirror(prog2, [rid], [cid]))["runs"]
    assert run["state"] == "void" and any("reads back absent" in v for v in run["void_reasons"])


def test_any_superseded_closing_voids_the_run(clean):
    """A7: a run's close is never replaced: a superseded closing voids it, whatever came after."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    row = prog.fake.rows[cid]
    prog.bodies[cid] = (row["body"], RT + 7200)
    prog.kept.add(cid)
    second = str(uuid.uuid4())
    prog.fake.add(second, row["body"], RT + 9000, supersedes=cid)
    (run,) = _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid, second]))["runs"]
    assert run["state"] == "void" and any(f"closing(s) ['{cid}'] of it were superseded" in v
                                          for v in run["void_reasons"])
    assert run["closing_registration"] == second


def test_a_run_mirrored_after_its_round_with_no_execution_is_not_carried_out(clean):
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    prog.dev_notes().lines[:] = []
    del prog.fake.rows[cid]  # nothing shows it executed: no line, no execution finding, no closing (A4)
    late = verdict.SealInputs(rounds=INPUTS.rounds, mirrored_at=lambda r: RT + 5)
    (run,) = _derive(prog, tmp, _VerdictMirror(prog, [rid], []), inputs=late)["runs"]
    assert run["carried_out"] is False and run["settled"] == "not_mirrored_before_round"


# --- round 4: a programme's runs, ordered by coord's created_at; dev-notes history (A1, A2, A4, A7) -----


def _another_run(prog: Prog, offset: float) -> str:
    """A second registration of the run's purpose in the same programme (its body is the run's), registered
    `offset` seconds after the run (before it when negative)."""
    rid = prog.ids["run"]
    other = str(uuid.uuid4())
    body, created = prog.bodies[rid]
    prog.fake.add(other, body, created + offset)
    prog.bodies[other] = (body, created + offset)
    return other


def test_a_registration_after_the_purposes_limit_is_never_that_purpose(clean):
    """A1/A2: per purpose the earliest by coord's created_at counts (mirror order is not read): a third
    calibration is an anomaly, "registered after an earlier calibration, not run", uncounted while no
    execution of it is shown, and counted void in condition 4 once one is; it is never the calibration."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    second, third = _another_run(prog, 600), _another_run(prog, 1200)
    mirror = _VerdictMirror(prog, [third, rid, second], [cid])  # mirror order differs from coord's
    derived = _derive(prog, tmp, mirror, now=DUE + 1)
    by = {r["registration"]: r for r in derived["runs"]}
    assert [r["registration"] for r in derived["runs"]] == [rid, second, third]
    assert by[rid]["as_purpose"] and by[rid]["state"] == "closed"
    assert by[second]["as_purpose"] and by[second]["state"] == "void"  # carried out, no closing in time
    t = by[third]
    assert (t["as_purpose"], t["carried_out"], t["counted"], t["state"]) == (False, False, False, "not_run")
    (note,) = [a for a in derived["anomalies"] if a["id"] == third]
    assert "registered after an earlier calibration" in note["why"] and "not run" in note["why"]
    assert verdict.condition_4(derived, TH, permutations=50)["k"] == 2
    # Executed all the same: carried out, counted, void, and still not a calibration.
    prog.dev_notes().lines.append({"registration": third, "execution": "f" * 32, "source": "drand",
                                   "commit": "d" * 40})
    derived = _derive(prog, tmp, mirror, now=DUE + 1)
    t = next(r for r in derived["runs"] if r["registration"] == third)
    assert (t["as_purpose"], t["carried_out"], t["counted"], t["state"]) == (False, True, True, "void")
    assert any("registered after an earlier calibration" in v for v in t["void_reasons"])
    assert verdict.condition_4(derived, TH, permutations=50)["k"] == 3
    rest = {**derived, "runs": [r for r in derived["runs"] if r["registration"] != rid]}  # rid's outputs aside
    cals, _ = verdict._calibrations(rest, TH["replay"]["max_calibration_runs"])
    assert [c["registration"] for c in cals] == [second]


def test_a_passing_calibration_registered_after_the_limit_is_not_the_calibration(clean):
    """A2: two calibrations registered before the one that passed take the purpose: the passing one,
    executed, is counted void in condition 4 and never serves as the calibration."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    early = [_another_run(prog, -1200), _another_run(prog, -600)]
    derived = _derive(prog, tmp, _VerdictMirror(prog, [rid, *early], [cid]), now=DUE + 1)
    run = next(r for r in derived["runs"] if r["registration"] == rid)
    assert run["as_purpose"] is False and run["carried_out"] and run["counted"] and run["state"] == "void"
    assert run["derived"]["registered_after"] == early
    cals, passed = verdict._calibrations(derived, TH["replay"]["max_calibration_runs"])
    assert rid not in [c["registration"] for c in cals] and passed is None


def test_runs_of_another_programme_are_not_read(clean):
    """A1: only the runs whose freezes name the verdict's definitions registration are read."""
    prog, tmp, rid = clean["prog"], clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    derived = verdict.derive_ledger(mirror=_VerdictMirror(prog, [rid], [cid]), reader=client(prog.fake),
                                    thresholds=TH, cache=verdict.load_ledger(tmp / "ledger" / "runs.json"),
                                    now=RT + 3600, inputs=INPUTS, definitions=str(uuid.uuid4()))
    assert derived["runs"] == [] and [o["registration"] for o in derived["other_programmes"]] == [rid]
    mine = _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid]))
    assert mine["definitions_registration"] == prog.ids["def"] and len(mine["runs"]) == 1


def test_a_rewritten_dev_notes_history_voids_every_run_of_the_programme(clean):
    """A4: a force push (or an entry off the recorded commit's ancestry) voids and counts every run."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    third = _another_run(prog, 1200)
    _another_run(prog, 600)
    hist = {"commit": "c" * 40, "entries": 3, "rewritten": ["entry 2 at 2026-01-02 is a force_push"]}
    inputs = dataclasses.replace(INPUTS, dev_notes_history=hist)
    derived = _derive(prog, tmp, _VerdictMirror(prog, [rid, third], [cid]), inputs=inputs)
    assert derived["runs"] and all(r["carried_out"] and r["counted"] and r["state"] == "void"
                                   and r["validity"]["verdict"] == "void" for r in derived["runs"])
    assert any(a["anomaly"] == "dev_notes_history_rewritten" for a in derived["anomalies"])
    clean_hist = dataclasses.replace(INPUTS, dev_notes_history={**hist, "rewritten": []})
    run = next(r for r in _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid]), inputs=clean_hist)["runs"]
               if r["registration"] == rid)
    assert run["state"] == "closed"


def test_a_closing_or_execution_coord_serves_that_the_mirror_lacks_is_published(clean):
    """A4: coord's lists are cross-checked against the mirror; an unreadable list is UNKNOWN."""
    prog, tmp, rid = clean["prog"], clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    ghost_exec = {"finding_id": str(uuid.uuid4()), "execution": "9" * 32, "beacon_source": "drand"}
    inputs = dataclasses.replace(INPUTS, coord_executions=lambda r: [ghost_exec] if r == rid else [],
                                 coord_closings=lambda r: [cid])
    derived = _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid]), inputs=inputs)
    assert [a["anomaly"] for a in derived["anomalies"]] == ["execution_not_mirrored"]

    def broken(_r):
        raise RuntimeError("coord 503")
    with pytest.raises(verdict.AnalysisError, match="UNKNOWN"):
        _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid]), inputs=dataclasses.replace(INPUTS,
                                                                                         coord_closings=broken))
    # A run a mirrored execution line names that STATUS.md never mirrored is enumerated, counted and void.
    p2 = copy.deepcopy(prog)
    hidden = _another_run(p2, 600)

    class WithLines(_VerdictMirror):
        def all_executions(self):
            return list(self.prog.dev_notes().lines)
    p2.dev_notes().lines.append({"registration": hidden, "execution": "8" * 32, "source": "drand",
                                 "commit": "d" * 40})
    derived = _derive(p2, tmp, WithLines(p2, [rid], [cid]), now=DUE + 1)
    run = next(r for r in derived["runs"] if r["registration"] == hidden)
    assert run["carried_out"] and run["counted"] and run["state"] == "void"
    assert any(a["id"] == hidden and a["anomaly"] == "run_not_mirrored" for a in derived["anomalies"])


def test_a_calibration_registered_after_the_limit_is_refused_before_arming(world, tmp_path):
    """A2: replay/run.py refuses (exit 3, nothing spent) a calibration registered after
    replay.max_calibration_runs others of its programme, and a second verdict registration."""
    prog = build_programme(world)
    _another_run(prog, -1200)
    _another_run(prog, -600)
    before = len(prog.fake.rows)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, agent=rr.CallableAgent(_no_agent), http_get=forbid)
    assert exc.value.reason == "purpose_spent" and rr._exit_for(exc.value) == rr.EXIT_NOT_CARRIED_OUT
    assert len(prog.fake.rows) == before and not (tmp_path / "ledger").exists() and not prog.dev_notes().lines
    one = build_programme(world)
    _another_run(one, -600)  # one earlier calibration: this is the second, allowed
    with pytest.raises(rr.Refused) as exc:
        do_run(world, one, tmp_path / "one", agent=rr.CallableAgent(_no_agent), now=RT - 1, http_get=forbid)
    assert exc.value.reason == "round_not_published"


def test_a_second_verdict_registration_is_refused_and_an_unreadable_programme_is_unknown(world, tmp_path):
    prog = build_programme(world, "verdict")
    _another_run(prog, -600)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, agent=rr.CallableAgent(_no_agent), http_get=forbid)
    assert exc.value.reason == "purpose_spent" and "verdict" in exc.value.detail

    class Dark(FakeOrigin):
        def head(self):
            raise R.MirrorError("ls-remote failed")
    lone = build_programme(world, "verdict")
    with pytest.raises(rr.Refused) as exc:
        do_run(world, lone, tmp_path / "b", origin=Dark(lone), agent=rr.CallableAgent(_no_agent), http_get=forbid)
    assert exc.value.reason == "purpose_order_unknown" and rr._exit_for(exc.value) == rr.EXIT_USAGE


def test_a_reexecuted_run_whose_settling_read_is_unknown_is_unchecked_not_void(clean):
    """A7: the drand re-execution of a NIST run whose settling read is UNKNOWN (GitHub's runs not read) is an
    unchecked item (validity unknown), not void; a settling read that shows no verifying mirror voids it."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    origin = prog.dev_notes()
    first = origin.lines[0]["execution"]
    origin.lines[:] = [{"registration": rid, "execution": "e" * 32, "source": "nist", "commit": "d" * 40},
                       {"registration": rid, "execution": first, "source": "drand", "commit": "d" * 40}]
    mirror = _VerdictMirror(prog, [rid], [cid])
    (run,) = _derive(prog, tmp, mirror, inputs=verdict.SealInputs(rounds=INPUTS.rounds))["runs"]
    assert not any("after a NIST execution" in v for v in run["void_reasons"]), run["void_reasons"]
    assert any("after a NIST execution" in u and "UNKNOWN" in u for u in run["validity"]["unchecked"])
    assert run["validity"]["verdict"] == "unknown"
    (run,) = _derive(prog, tmp, mirror, inputs=verdict.SealInputs(rounds=INPUTS.rounds, github_runs=[]))["runs"]
    assert any("executed on the drand seed after a NIST execution" in v for v in run["void_reasons"])


def test_an_execution_line_a_peer_pushed_during_the_retry_aborts_with_nothing_written(tmp_path):
    """A5: inside the push's retry loop the new base's STATUS.md is parsed again: a line for the same
    (registration, source) a peer pushed between this base's read and the push aborts the append with
    nothing written (`ExecutionAlreadyMirrored`), so no second execution of the seed is ever mirrored."""
    remote, seed, clone = _bare_and_clone(tmp_path)
    rid = str(uuid.uuid4())
    peer = R.execution_mirror_line(rid, "b" * 32, "drand")

    class Raced(rr.DevNotesOrigin):
        raced = False

        def _git(self, *args, **kw):
            if args and args[0] == "push" and not Raced.raced:
                Raced.raced = True
                _publish_to(seed, {R.STATUS_PATH: peer})  # the peer lands first: this push is rejected
            return super()._git(*args, **kw)
    origin = Raced(clone)
    with pytest.raises(rr.ExecutionAlreadyMirrored):
        origin.append_execution(R.execution_mirror_line(rid, "a" * 32, "drand"))
    status = subprocess.run(["git", "-C", str(remote), "show", f"main:{R.STATUS_PATH}"], capture_output=True,
                            text=True).stdout
    assert peer in status.splitlines() and ("a" * 32) not in status
    # Another source's line is still appended.
    assert origin.append_execution(R.execution_mirror_line(rid, "c" * 32, "nist"))


# --- round 5: a run's rank is fixed at its own round (A1, A2, A9); executed read once (A4); the push (A5) ---


ONE_CAL = copy.deepcopy(TH)
ONE_CAL["replay"]["max_calibration_runs"] = 1  # a single-shot calibration: one registration takes the purpose
DAY_LATER = drand.round_at_or_after(RT + 86400, P)
TWO_DAYS_LATER = drand.round_at_or_after(RT + 2 * 86400, P)


def _run_at(prog: Prog, offset: float, round_number: int) -> str:
    """Another registration of the run's purpose in its programme, naming round `round_number`, registered
    `offset` seconds after the run (before it when negative)."""
    reg = R.parse(prog.bodies[prog.ids["run"]][0])
    _, body = R.build_run(purpose=reg["purpose"], arms=reg["arms"], evaluator=reg["evaluator"],
                          pool_cutoff=reg["pool_cutoff"], candidates=reg["candidates"], eligible=reg["eligible"],
                          dropped=reg["dropped"], image_digest=reg["image_digest"], round_number=round_number,
                          fallback_pulse_time=drand.round_time(round_number, P))
    other = str(uuid.uuid4())
    created = prog.bodies[prog.ids["run"]][1] + offset
    prog.fake.add(other, body, created)
    prog.bodies[other] = (body, created)
    return other


class _PushedOrigin(FakeOrigin):
    """The fake origin with a per-registration push time (GitHub's activity record); default: when posted."""

    def __init__(self, prog: Prog, pushed: dict):
        super().__init__(prog)
        self.pushed = pushed

    def mirrored(self, registration: str) -> dict:
        got = super().mirrored(registration)
        if registration in self.pushed:
            got["pushed_at"] = self.pushed[registration]
        return got


class _FailingReads:
    """A coord reader whose by-id read of the given ids fails (a transport error: UNKNOWN)."""

    def __init__(self, inner, failing: set):
        self.inner, self.failing = inner, failing

    def read(self, fid):
        if fid in self.failing:
            raise R.CoordError(f"the read of {fid} failed: coord 503")
        return self.inner.read(fid)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def _pushed(prog: Prog, late: dict):
    return lambda r: late.get(r, prog.bodies[r][1] if r in prog.bodies else None)


def _not_spent(prog: Prog, origin, thresholds, reader=None):
    rid = prog.ids["run"]
    return rr.purpose_not_spent(rid, R.parse(prog.bodies[rid][0]), reader=reader or client(prog.fake),
                                store=rr.BodyStore(prog.source()), origin=origin, thresholds=thresholds,
                                now=RT + 3600, p=P)


def test_an_earlier_registration_mirrored_after_a_runs_round_does_not_displace_it(clean):
    """(1) E was created before V2 and names a later round, but its mirror reached dev-notes main only after
    V2's round: at V2's round E was not there to be ahead of it. V2 stays the purpose's run, and E, whose
    round comes after V2 took the purpose, is the excess one."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    e = _run_at(prog, -600, DAY_LATER)
    inputs = dataclasses.replace(INPUTS, mirrored_at=_pushed(prog, {e: RT + 5}))
    derived = _derive(prog, tmp, _VerdictMirror(prog, [e, rid], [cid]), inputs=inputs, now=DUE + 1,
                      thresholds=ONE_CAL)
    by = {r["registration"]: r for r in derived["runs"]}
    assert by[rid]["as_purpose"] is True and by[rid]["state"] == "closed" and by[rid]["carried_out"]
    late = by[e]
    assert (late["as_purpose"], late["carried_out"], late["counted"], late["state"]) == (False, False, False,
                                                                                         "not_run")
    assert late["derived"]["registered_after"] == [rid]
    # replay/run.py, arming V2 at its round, reads the same: E is not ahead of it.
    assert _not_spent(prog, _PushedOrigin(prog, {e: RT + 5}), ONE_CAL)["excess"] is False


def test_an_earlier_pending_registration_superseded_after_a_runs_round_does_not_promote_it(clean):
    """(2) A was created before C, mirrored before C's round and standing then; it is superseded only AFTER
    C's round (and before its own, so it spends nothing). At C's round A stood and C was excess; read after
    the supersession, A at C's round is CORRECTED_UNPROVEN_BEFORE, which is UNDECIDED, never standing: C's
    rank becomes undecided (validity unknown, void-equivalent), and the slot is never freed for C (arming
    refuses `purpose_order_unknown`)."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    a = _run_at(prog, -600, TWO_DAYS_LATER)
    prog.kept.add(a)  # coord now serves A only as superseded: its body is read from its mirror
    prog.fake.add(str(uuid.uuid4()), "correction", RT + 100, supersedes=a)
    derived = _derive(prog, tmp, _VerdictMirror(prog, [a, rid], [cid]), now=DUE + 1, thresholds=ONE_CAL)
    by = {r["registration"]: r for r in derived["runs"]}
    c = by[rid]
    assert c["as_purpose"] is None and c["carried_out"] and c["counted"] and c["derived"]["rank_undecided"] == [a]
    assert c["validity"]["verdict"] == "unknown"
    assert by[a]["carried_out"] is False  # superseded before its own round: it spends nothing itself
    with pytest.raises(rr.Refused) as exc:
        _not_spent(prog, prog.dev_notes(), ONE_CAL)
    assert exc.value.reason == "purpose_order_unknown"
    # One coord now serves only as superseded, whose mirror reached main AFTER C was created: whether it was
    # created before C cannot be shown (coord no longer serves its created_at), so it is never simply placed
    # first: C's rank is UNKNOWN (validity never clean), not excess.
    p2, c2 = copy.deepcopy(clean["prog"]), None
    b = _run_at(p2, +600, TWO_DAYS_LATER)
    p2.kept.add(b)
    p2.fake.add(str(uuid.uuid4()), "correction", RT + 100, supersedes=b)
    c2 = next(x for x in _derive(p2, tmp, _VerdictMirror(p2, [b, rid], [cid]), now=RT + 3600,
                                 thresholds=ONE_CAL)["runs"] if x["registration"] == rid)
    assert c2["as_purpose"] is None and c2["validity"]["verdict"] == "unknown"


def test_an_earlier_registration_mirrored_and_standing_at_a_runs_round_keeps_it_excess(clean):
    """(3) E, created before R, mirrored before R's round and standing at it, is ahead of R: R is excess."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    e = _run_at(prog, -600, DAY_LATER)
    derived = _derive(prog, tmp, _VerdictMirror(prog, [e, rid], [cid]), now=RT + 3600, thresholds=ONE_CAL)
    r = next(x for x in derived["runs"] if x["registration"] == rid)
    assert r["as_purpose"] is False and r["state"] == "void" and r["derived"]["registered_after"] == [e]
    with pytest.raises(rr.Refused) as exc:
        _not_spent(prog, prog.dev_notes(), ONE_CAL)
    assert exc.value.reason == "purpose_spent" and e in exc.value.detail
    # Mirrored only at or after R's round: not ahead (the boundary is strict).
    assert _not_spent(prog, _PushedOrigin(prog, {e: RT}), ONE_CAL)["excess"] is False


def test_an_unknown_standing_of_an_earlier_registration_leaves_the_runs_validity_unknown(clean):
    """(4) Whether E stood at R's round cannot be read (a coord read of its correction fails): whether R is
    excess is UNKNOWN, so R is counted, its role is unknown and its validity is never clean; arming refuses
    `purpose_order_unknown`."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    e = _run_at(prog, -600, TWO_DAYS_LATER)
    prog.kept.add(e)
    correction = str(uuid.uuid4())
    prog.fake.add(correction, "correction", RT - 100, supersedes=e)
    reader = _FailingReads(client(prog.fake), {correction})
    derived = _derive(prog, tmp, _VerdictMirror(prog, [e, rid], [cid]), now=RT + 3600, thresholds=ONE_CAL,
                      reader=reader)
    r = next(x for x in derived["runs"] if x["registration"] == rid)
    assert r["as_purpose"] is None and r["carried_out"] and r["counted"]
    assert r["validity"]["verdict"] == "unknown"
    assert any("takes its purpose is UNKNOWN" in u for u in r["validity"]["unchecked"])
    assert any(a["id"] == rid and a["anomaly"] == "purpose_rank_unknown" for a in derived["anomalies"])
    with pytest.raises(rr.Refused) as exc:
        _not_spent(prog, prog.dev_notes(), ONE_CAL, reader=reader)
    assert exc.value.reason == "purpose_order_unknown"
    # With room for both (two calibrations allowed), the unknown decides nothing: R is not excess.
    derived = _derive(prog, tmp, _VerdictMirror(prog, [e, rid], [cid]), now=RT + 3600, reader=reader)
    r = next(x for x in derived["runs"] if x["registration"] == rid)
    assert r["as_purpose"] is True and r["validity"]["verdict"] == "clean"


def test_a_late_mirrored_run_with_a_closing_is_executed_and_carried_out(clean):
    """A4: `executed` is read once, from execution lines, coord's execution findings AND closings (mirrored
    or coord-served): a run whose mirror reached main after its round, with no execution line but a closing,
    was executed all the same: carried out, counted, void, and it spends its purpose (SEAL.md 3a)."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    prog.dev_notes().lines[:] = []
    late = verdict.SealInputs(rounds=INPUTS.rounds, mirrored_at=lambda r: RT + 5)
    (run,) = _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid]), inputs=late)["runs"]
    assert run["carried_out"] and run["counted"] and run["state"] == "void" and run["as_purpose"] is True
    assert any("executed all the same" in v and "spends its purpose" in v for v in run["void_reasons"])
    # Coord-served only (not mirrored): the same.
    listed = dataclasses.replace(late, coord_closings=lambda r: [cid] if r == rid else [])
    (run,) = _derive(prog, tmp, _VerdictMirror(prog, [rid], []), inputs=listed)["runs"]
    assert run["carried_out"] and run["state"] == "void"
    # A mirror GitHub's record shows never reached main (math.inf), with nothing executed: not carried out.
    del prog.fake.rows[cid]
    (run,) = _derive(prog, tmp, _VerdictMirror(prog, [rid], []),
                     inputs=verdict.SealInputs(rounds=INPUTS.rounds, mirrored_at=lambda r: float("inf")))["runs"]
    assert run["carried_out"] is False and run["settled"] == "not_mirrored_before_round"


def test_a_retry_that_finds_only_its_own_line_counts_the_run_carried_out(tmp_path):
    """A5: a push that reported failure but landed: the retry finds only lines carrying THIS execution id,
    so the run is carried out (`ExecutionPushed`), never `ExecutionAlreadyMirrored` (nothing written)."""
    remote, _seed, clone = _bare_and_clone(tmp_path)
    rid = str(uuid.uuid4())
    line = R.execution_mirror_line(rid, "a" * 32, "drand")

    class Lost(rr.DevNotesOrigin):
        lied = False

        def _git(self, *args, **kw):
            got = super()._git(*args, **kw)
            if args and args[0] == "push" and not Lost.lied:
                Lost.lied = True  # the push landed; its answer was lost
                return subprocess.CompletedProcess(got.args, 1, b"", b"connection reset")
            return got
    with pytest.raises(rr.ExecutionPushed) as exc:
        Lost(clone).append_execution(line)
    assert exc.value.commit
    status = subprocess.run(["git", "-C", str(remote), "show", f"main:{R.STATUS_PATH}"], capture_output=True,
                            text=True).stdout
    assert status.splitlines().count(line) == 1


def test_a_registration_whose_earlier_round_spent_the_purpose_stays_ahead_after_a_later_supersession(clean):
    """(5) E's round came before R's: E was mirrored and stood at ITS round, so it took the purpose then.
    Superseding E between the two rounds does not free the slot: read afterwards, E at its own round is
    CORRECTED_UNPROVEN_BEFORE, which is undecided, so whether E took the purpose is unknown and R's rank is
    undecided (validity unknown), never freed: arming refuses R `purpose_order_unknown`."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    e = _run_at(prog, -600, drand.round_at_or_after(RT - 86400 + 600, P))
    prog.kept.add(e)
    prog.fake.add(str(uuid.uuid4()), "correction", RT - 3600, supersedes=e)
    derived = _derive(prog, tmp, _VerdictMirror(prog, [e, rid], [cid]), now=RT + 3600, thresholds=ONE_CAL)
    by = {r["registration"]: r for r in derived["runs"]}
    assert by[e]["carried_out"] and by[e]["state"] == "void"  # superseded after its round: carried out, void
    assert by[rid]["as_purpose"] is None and by[rid]["derived"]["rank_undecided"] == [e]
    assert by[rid]["validity"]["verdict"] == "unknown"
    with pytest.raises(rr.Refused) as exc:
        _not_spent(prog, prog.dev_notes(), ONE_CAL)
    assert exc.value.reason == "purpose_order_unknown"


# --- round 6: undecided standings never free a slot; mirror time unread; late-mirrored executions; the push --


def _not_spent_of(prog: Prog, rid: str, origin, now: float, thresholds=ONE_CAL):
    return rr.purpose_not_spent(rid, R.parse(prog.bodies[rid][0]), reader=client(prog.fake),
                                store=rr.BodyStore(prog.source()), origin=origin, thresholds=thresholds, now=now, p=P)


def test_a_second_correction_after_an_outcome_never_frees_the_purpose_for_a_later_run(clean):
    """The second-shot lever. X (the earliest round) takes the purpose: D, created before X, was superseded
    (c1) before X's round. After X's outcome is seen, a second correction c2 of D, posted after X's round,
    makes coord name only c2, so D at X's round reads CORRECTED_UNPROVEN_BEFORE. Were that standing, D
    would now be ahead of X, X excess, and a later run R would take the purpose. It is UNDECIDED: X's role
    is unknown (not excess and clean), R is refused at arming `purpose_order_unknown`, and the verdict
    gives R no purpose."""
    prog, tmp = copy.deepcopy(clean["prog"]), clean["tmp"]
    x, cid = prog.ids["run"], clean["summary"]["closing_registration"]
    r = _run_at(prog, -600, TWO_DAYS_LATER)  # created before X, latest round, mirrored after X's round
    d = _run_at(prog, -300, DAY_LATER)  # created before X, mirrored when posted, round between
    prog.kept.add(d)
    prog.fake.add(str(uuid.uuid4()), "correction", RT - 100, supersedes=d)  # c1: before X's round
    origin = _PushedOrigin(prog, {r: RT + 5})
    assert _not_spent_of(prog, x, origin, RT + 60)["excess"] is False  # at its round X takes the purpose
    prog.fake.add(str(uuid.uuid4()), "correction", RT + 3600, supersedes=d)  # c2: after X's outcome
    rt_r = drand.round_time(TWO_DAYS_LATER, P)
    with pytest.raises(rr.Refused) as exc:
        _not_spent_of(prog, x, origin, rt_r + 60)
    assert exc.value.reason == "purpose_order_unknown" and d in exc.value.detail
    with pytest.raises(rr.Refused) as exc:
        _not_spent_of(prog, r, origin, rt_r + 60)
    assert exc.value.reason == "purpose_order_unknown" and x in exc.value.detail
    inputs = dataclasses.replace(INPUTS, mirrored_at=_pushed(prog, {r: RT + 5}))
    derived = _derive(prog, tmp, _VerdictMirror(prog, [x, d, r], [cid]), inputs=inputs, now=rt_r + 60,
                      thresholds=ONE_CAL)
    by = {e["registration"]: e for e in derived["runs"]}
    assert by[x]["as_purpose"] is None and by[x]["derived"]["rank_undecided"] == [d]
    assert by[x]["carried_out"] and by[x]["validity"]["verdict"] != "clean"
    assert by[r]["as_purpose"] is not True and by[r]["derived"]["rank_undecided"] == [x]
    assert (by[r]["validity"] or {}).get("verdict") != "clean"  # open until due, then void: never clean
    assert {(a["id"], a["anomaly"]) for a in derived["anomalies"]} >= {(x, "purpose_rank_unknown"),
                                                                       (r, "purpose_rank_unknown")}
    assert "registered_after" not in by[x]["derived"]  # X is never made excess


def test_a_run_whose_own_mirror_time_is_unread_is_unchecked_and_its_taking_unknown(clean):
    """A run whose own mirror time reads None (the record not given, or its read raised) and that is not
    `unmirrored`: its validity has an unchecked item (unknown, never clean), and `took` is None."""
    prog, tmp, rid = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]

    def raises(_r):
        raise RuntimeError("GitHub's activity record: 502")
    for unread in (lambda _r: None, raises):
        inputs = dataclasses.replace(INPUTS, mirrored_at=unread)
        (run,) = _derive(prog, tmp, _VerdictMirror(prog, [rid], [cid]), inputs=inputs)["runs"]
        assert run["carried_out"] and run["validity"]["verdict"] == "unknown"
        assert any("mirror reached qontinui-dev-notes main was not read" in u for u in run["validity"]["unchecked"])
        ranks = verdict.programme_ranks(mirror=_VerdictMirror(prog, [rid], [cid]), reader=client(prog.fake),
                                        thresholds=TH, definitions=run["definitions_registration"],
                                        now=RT + 3600, p=P, mirrored_at=unread)
        assert ranks[rid]["took"] is None


def test_a_late_mirrored_executed_run_takes_its_purpose_slot(clean):
    """SEAL.md 3a: a run executed although its mirror reached main only after its round is carried out,
    counted and void, and it SPENDS its purpose: it ranks as though its mirror had reached main by its own
    round, so a later run of the purpose is excess (not run) and is refused at arming `purpose_spent`."""
    prog, tmp, x = copy.deepcopy(clean["prog"]), clean["tmp"], clean["prog"].ids["run"]
    cid = clean["summary"]["closing_registration"]
    r = _run_at(prog, +600, DAY_LATER)
    inputs = dataclasses.replace(INPUTS, mirrored_at=_pushed(prog, {x: RT + 5}))
    rt_r = drand.round_time(DAY_LATER, P)
    derived = _derive(prog, tmp, _VerdictMirror(prog, [x, r], [cid]), inputs=inputs, now=rt_r + 60,
                      thresholds=ONE_CAL)
    by = {e["registration"]: e for e in derived["runs"]}
    assert by[x]["carried_out"] and by[x]["counted"] and by[x]["state"] == "void" and by[x]["as_purpose"] is True
    assert (by[r]["as_purpose"], by[r]["carried_out"], by[r]["state"]) == (False, False, "not_run")
    assert by[r]["derived"]["registered_after"] == [x]
    origin = _PushedOrigin(prog, {x: RT + 5})
    origin.lines = prog.dev_notes().lines  # X's execution line, as origin/main holds it
    assert origin.executions(x)
    with pytest.raises(rr.Refused) as exc:
        _not_spent_of(prog, r, origin, rt_r + 60)
    assert exc.value.reason == "purpose_spent" and x in exc.value.detail
    # Not executed (no line on main): the late mirror spends nothing, and R takes the purpose.
    origin.lines[:] = []
    assert _not_spent_of(prog, r, origin, rt_r + 60)["excess"] is False


def test_a_last_attempt_whose_push_landed_unanswered_counts_the_run_carried_out(tmp_path):
    """A5: the LAST attempt's push landed but did not return 0: after the loop the base is read once more,
    and finding only lines carrying THIS execution id, the run counts (`ExecutionPushed`), never a plain
    MirrorError (`execution_unmirrored`, nothing carried out)."""
    remote, _seed, clone = _bare_and_clone(tmp_path)
    rid = str(uuid.uuid4())
    line = R.execution_mirror_line(rid, "a" * 32, "drand")

    class Lost(rr.DevNotesOrigin):
        def _git(self, *args, **kw):
            got = super()._git(*args, **kw)
            if args and args[0] == "push":
                return subprocess.CompletedProcess(got.args, 1, b"", b"connection reset")  # landed, unanswered
            return got
    with pytest.raises(rr.ExecutionPushed) as exc:
        Lost(clone).append_execution(line, attempts=1)
    assert exc.value.commit
    status = subprocess.run(["git", "-C", str(remote), "show", f"main:{R.STATUS_PATH}"], capture_output=True,
                            text=True).stdout
    assert status.splitlines().count(line) == 1


def test_main_refuses_a_cleartext_coord_base_by_name_before_any_read(monkeypatch, capsys, tmp_path):
    """A COORD_HTTP_URL that is not https://host[:port] is a named refusal (exit 2), not a traceback."""
    monkeypatch.setenv("COORD_HTTP_URL", "http://coord.example")
    code = rr.main(["--registration", "r", "--ledger", str(tmp_path / "l.json")])
    assert code == rr.EXIT_USAGE == 2
    assert "refused (coord_base)" in capsys.readouterr().err
