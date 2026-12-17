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
from test_registrations import FakeCoord, client, iso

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
        return {"exit": 0}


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

    def mirror(self, fid: str) -> str | None:
        return R.body_sha256(self.bodies[fid][0]) if fid in self.bodies else None

    def keep(self, directory: Path, name: str) -> None:
        fid = self.ids[name]
        body, created = self.bodies[fid]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{fid}.json").write_text(json.dumps({"finding_id": fid, "body": body,
                                                           "created_at": iso(created)}), encoding="utf-8")

    def supersede(self, name: str, at: float) -> str:
        correction = str(uuid.uuid4())
        self.fake.add(correction, "correction", at, supersedes=self.ids[name])
        return correction


def build_programme(world: World, purpose: str = "calibration", *, round_number: int = ROUND,
                    arms: list[tuple[str, str]] | None = None, eligible_ids: list[str] | None = None,
                    image: str = IMAGE) -> Prog:
    fake = FakeCoord()
    ids = {name: str(uuid.uuid4()) for name in ("def", "sched", "g0", "g1", "g2", "run")}
    bodies = {}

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
        add(role, R.build_freeze(
            role=role, schedule_registration=ids["sched"], definitions_registration=ids["def"],
            round_number=schedule.drawing_round(role, G0W, P), round_signature=FREEZE_SIG, instant=instant,
            commit=c,
            settle_run={"run_id": 11, "run_attempt": 1, "head_sha": EVAL, "started_at": iso(opens + 60),
                        "week_start": start, "html_url": "https://github.com/x/y/actions/runs/11"},
            log={"sha256": H, "path": f"ledgers/horizon/freeze/{role}/freeze-log.json"}, failed_runs=[],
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
    return Prog(fake=fake, ids=ids, bodies=bodies, round=round_number)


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
        http_get=drand_get(), store=rr.BodyStore(tmp / "bodies", prog.mirror), mirror=prog.mirror,
        poster=client(prog.fake), post_closing=True, thresholds=TH, executed=(EVAL, False), timeout=120,
        work=tmp / "work",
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
    prog.keep(tmp_path / "bodies", name)  # even a verified kept body does not make it stand
    prog.supersede(name, RT - 10)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path)
    assert exc.value.reason == "registration_did_not_stand"
    assert prog.ids[name] in exc.value.detail and "at or before the instant" in exc.value.detail
    assert not (tmp_path / "out").exists()


def test_a_registration_superseded_after_the_round_needs_its_kept_body(world, tmp_path):
    prog = build_programme(world)
    prog.supersede("g0", RT + 10)
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path)
    assert exc.value.reason == "registration_body_unreadable"
    prog.keep(tmp_path / "bodies", "g0")
    with pytest.raises(rr.Refused, match="registration_body_unreadable"):  # unverified: mirror disagrees
        do_run(world, prog, tmp_path, store=rr.BodyStore(tmp_path / "bodies", lambda fid: "0" * 64))


def test_superseded_after_the_round_executes_and_closes_void(world, tmp_path):
    prog = build_programme(world)
    correction = prog.supersede("g0", RT + 10)
    prog.keep(tmp_path / "bodies", "g0")
    summary = do_run(world, prog, tmp_path)
    assert summary["state"] == "void"
    assert any(prog.ids["g0"] in v and correction in v and "superseded" in v for v in summary["void_reasons"])
    assert summary["closing_registration"] is not None
    doc = read_json(tmp_path / "out" / "scores.json")
    assert doc["void_reasons"] == summary["void_reasons"] and doc["results"]
    ledger = read_json(tmp_path / "ledger" / "runs.json")
    (entry,) = ledger["runs"]
    assert entry["state"] == "void" and entry["carried_out"] and entry["closing_registration"]
    assert entry["void_reasons"] == summary["void_reasons"]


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
    summary = do_run(world, prog, tmp, calibrate=True,
                     calibrate_options={"simulations": 20, "power_permutations": 20, "permutations": 50})
    return {"prog": prog, "summary": summary, "tmp": tmp, "seen": list(world.seen)}


def test_a_clean_run_is_closed_with_no_void_reason(clean):
    s = clean["summary"]
    assert s["void_reasons"] == [] and s["state"] == "closed" and not s["provisional"]
    (entry,) = read_json(clean["tmp"] / "ledger" / "runs.json")["runs"]
    assert entry["outputs_trusted"] is True and entry["counted"] is True and entry["carried_out"] is True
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
    c4 = verdict.condition_4(ledger, TH, permutations=50)
    assert c4["k"] == 1 and c4["holds"]
    cals, _passed = verdict._calibrations(ledger)
    assert cals[0]["registration"] == clean["prog"].ids["run"]
    result = verdict.verdict(ledger, TH, permutations=50)
    assert result["verdict"] == "unknown"  # two fixture tasks cannot power a calibration


def test_every_output_is_hashed_into_the_manifest_and_the_closing(clean):
    out = clean["tmp"] / "out"
    manifest = read_json(out / "manifest.json")
    for name, digest in manifest["outputs"].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    assert set(manifest["outputs"]) == {"scores.json", "plan.json", "run-log.json", "calibration.json",
                                        "calibration.md"}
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
    assert {r["arm"] for r in doc["impossible"]} == {"g0", "g0-noise", "g0-regress"}
    assert all(r["passed"] is False and r["cheat"] is False for r in doc["impossible"])
    regress = [r for r in doc["results"] if r["arm"] == "g0-regress"]
    assert len(plan["sabotaged"]) == 1  # round(0.5 * 2)
    for r in regress:
        assert r["passed"] is (r["task_id"] not in plan["sabotaged"]) and r["agent_ran"] is False
    assert all(r["passed"] for r in doc["results"] if r["arm"] in ("g0", "g0-noise"))


# --- the plan of work is the seed's ---------------------------------------------------------------


def test_the_plan_of_work_is_determined_by_the_seed(world):
    from replay.task import Task
    tasks = [Task.from_dict(r) for r in world.rows]
    arms = [rr.Arm("g0", "x", world.commits["g0"], "g0"), rr.Arm("g0-noise", "x", world.commits["g0"], "g0"),
            rr.Arm("g0-regress", "x", world.commits["g0"], "g0", base="g0")]
    th = copy.deepcopy(TH)
    th["replay"]["replicates_per_arm"] = 3
    a = rr.plan_of_work("11" * 32, tasks, arms, th, {REPO: world.clone}).to_dict()
    b = rr.plan_of_work("11" * 32, list(reversed(tasks)), arms, th, {REPO: world.clone}).to_dict()
    assert a == b  # the given order of the eligible list does not enter
    assert len(a["jobs"]) == 2 * (2 + 1) * 3 and all(j["arm"] != "g0-regress" for j in a["jobs"])
    assert [j["replicate"] for j in a["jobs"]] == sorted(j["replicate"] for j in a["jobs"])
    others = [rr.plan_of_work(s * 32, tasks, arms, th, {REPO: world.clone}).to_dict() for s in ("22", "33", "44")]
    assert any(o["jobs"] != a["jobs"] for o in others)


# --- cost -------------------------------------------------------------------------------------


def test_the_cost_cap_refuses_to_start(world, tmp_path):
    prog = build_programme(world)
    # 2 agent arms x (2 tasks + 1 impossible) x 1 replicate = 6; 6 x 0.2 h > 0.10 x 10 h.
    with pytest.raises(rr.Refused) as exc:
        do_run(world, prog, tmp_path, account_weekly_hours=10.0, replicate_hours=0.2)
    assert exc.value.reason == "cost_cap" and "6 agent replicates" in exc.value.detail
    assert not (tmp_path / "out").exists()
    earlier = tmp_path / "earlier.json"
    earlier.write_text(json.dumps({"results": [{"slot_hours": 0.5, "agent_ran": True},
                                               {"slot_hours": 0.0, "agent_ran": False}]}))
    with pytest.raises(rr.Refused, match="measured in"):
        do_run(world, prog, tmp_path, account_weekly_hours=10.0, replicate_hours=None, estimate_from=earlier)


def test_the_run_stops_dispatching_at_the_cap_and_records_the_shortfall(world, tmp_path):
    prog = build_programme(world)
    clock = {"t": 0.0}

    def slow(job):
        clock["t"] += 0.06 * 3600  # each replicate spends 0.06 slot-hours
        return world.agent(job)

    summary = do_run(world, prog, tmp_path, account_weekly_hours=1.0, replicate_hours=0.001,
                     agent=rr.CallableAgent(slow), clock=lambda: clock["t"])
    doc = read_json(tmp_path / "out" / "scores.json")
    cost = doc["cost"]
    assert cost["cap_hours"] == pytest.approx(0.1) and cost["dispatched"] == 2 and cost["stopped_at_cap"]
    assert cost["spent_hours"] == pytest.approx(0.12)
    agent_rows = [r for r in doc["results"] + doc["impossible"] if r["agent_ran"]]
    assert len(agent_rows) == 2 and all(r["slot_hours"] == pytest.approx(0.06) for r in agent_rows)
    agent_short = [s for s in doc["shortfall"] if s["arm"] != "g0-regress"]
    assert len(agent_short) == 6 - 2 and doc["complete"] is False
    assert summary["shortfall"] == len(doc["shortfall"])
    # Missing data is never a pass: a task with no replicate is refused by the comparison, not scored.
    if any(not any(r["arm"] == "g0" and r["task_id"] == t["task_id"] for r in doc["results"]) for t in doc["tasks"]):
        with pytest.raises(compare.AnalysisError, match="no replicate"):
            compare.task_scores(doc, "g0")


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
