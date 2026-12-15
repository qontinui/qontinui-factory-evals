"""weekly/run.py --resume: an interrupted run is resumed on its own scratch dir, never re-taken.

Plan 2026-12-15-horizon-weekly-run-resumes-an-interrupted-run, Phase 1. Reuses tests/test_run.py's throwaway world
(fake procedure, suites, pin check and compute; a local bare dev-notes origin; a loopback coord stub). The headline
test kills a run mid-compute with SIGKILL and asserts the resumed publish plan equals an uninterrupted run's.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_run import argv_of, git, last_line, run, world  # noqa: F401 - world is a fixture

DATE = "2027-01-04"
pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None,
                                reason="needs bash and git")


def report_of(scratch: Path) -> dict:
    return json.loads((scratch / "run.json").read_text())


def plan_of(scratch: Path) -> tuple:
    """What a publish plan publishes: (path, based_on, sha256) per file, the table line, and the gate pair."""
    rep = report_of(scratch)
    files = sorted((f["path"], f["based_on"], f["sha256"]) for f in rep["publish"]["files"])
    return files, rep["publish"]["table_line"], rep["gates"]["register"]


def use_scratch(w, name: str) -> Path:
    w["scratch"] = w["tmp"] / name
    return w["scratch"]


def drop_ctc_tmp(w) -> None:
    """A SIGKILLed run cannot remove its CTC_TMP (the plan's noted follow-up): the test does."""
    called = w["log"] / "ctc_called"
    if called.exists():
        for line in called.read_text().splitlines():
            shutil.rmtree(line.split()[0], ignore_errors=True)


def kill_mid_compute(w, where: str = "start"):
    p = run(w, FAKE_KILL_PARENT_ONCE=where)
    drop_ctc_tmp(w)
    assert p.returncode == -9, p.stdout + p.stderr
    assert (w["log"] / "killed-parent").read_text() == where
    assert not (w["scratch"] / "run.json").exists(), "a SIGKILLed run writes no run.json"
    return p


def reset_markers(w) -> None:
    for name in ("takes", "argv-pins.json", "ctc_called", "argv-compute.json", "argv-verify.json"):
        (w["log"] / name).unlink(missing_ok=True)
    for f in w["log"].glob("suite-*"):
        f.unlink()


def resume(w, *extra, **env):
    return run(w, "--resume", *extra, **env)


def publish_into_origin(w, scratch: Path, keep) -> str:
    """Commit the publish plan's files `keep` selects into the test origin, as plumbing-push.sh would."""
    clone = w["tmp"] / f"pusher-{len(list(w['tmp'].glob('pusher-*')))}"
    git("clone", "-q", str(w["origin"]), str(clone), cwd=w["tmp"])
    for f in report_of(scratch)["publish"]["files"]:
        if keep(f["path"]):
            dest = clone / f["path"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f["source"], dest)
    git("add", "-A", cwd=clone)
    git("commit", "-qm", "publish", cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    return git("rev-parse", "HEAD", cwd=clone)


# --- the headline -----------------------------------------------------------------------------------------------

def test_a_run_killed_mid_compute_resumes_to_the_uninterrupted_plan(world):
    a = use_scratch(world, "scratch-a")
    pa = run(world)
    assert pa.returncode == 0, pa.stdout + pa.stderr
    assert report_of(a)["gates"]["since_source"] == "manifest.taken.started"

    b = use_scratch(world, "scratch-b")
    reset_markers(world)
    kill_mid_compute(world)
    assert len((world["log"] / "takes").read_text().splitlines()) == 1
    assert not (b / "tables" / DATE).exists(), "compute writes into .partial and renames only when whole"
    reset_markers(world)

    pb = resume(world)
    assert pb.returncode == 0, pb.stdout + pb.stderr
    assert last_line(pb).startswith(f"RUN: ok {DATE} snapshot manifest=")
    assert last_line(pb).endswith("resumed (take skipped; compute ran)")
    assert plan_of(b) == plan_of(a)
    gates = report_of(b)["gates"]["register"]
    assert {g["predicate"]["since"] for g in gates} == {"2027-01-04T06:00:01Z"}
    # positive evidence of what ran: no take on resume (the one take was B's killed run), no suite
    assert not (world["log"] / "takes").exists()
    assert not list(world["log"].glob("suite-*"))
    rep = report_of(b)
    assert "take" not in [s["step"] for s in rep["steps"]]
    assert rep["resume"]["artifacts"] == {
        "STATUS.md": "verified", "snapshot": "verified", "STATUS.new.md": "reused", "pins.json": "reused",
        "ledger": "rebuilt", "table": "rebuilt", "publish": "rebuilt"}
    assert rep["resume"]["path"] == "unpublished" and rep["gates"]["since_source"] == "manifest.taken.started"


def test_resume_without_date_takes_the_scratch_snapshot_not_today(world):
    kill_mid_compute(world)
    argv = [a for a in argv_of(world, "--resume") if a not in ("--date", DATE)]
    p = subprocess.run(argv, env=world["env"], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    assert report_of(world["scratch"])["date"] == DATE


# --- the table ----------------------------------------------------------------------------------------------------

def test_a_complete_identical_table_is_verified_and_left_alone(world):
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    tdir = world["scratch"] / "tables" / DATE
    before = {n: ((tdir / n).read_bytes(), (tdir / n).stat().st_ino, (tdir / n).stat().st_mtime_ns)
              for n in ("table.json", "table.md", "pins.json")}
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert last_line(r).endswith("resumed (take skipped; compute verified)")
    assert report_of(world["scratch"])["resume"]["artifacts"]["table"] == "verified"
    after = {n: ((tdir / n).read_bytes(), (tdir / n).stat().st_ino, (tdir / n).stat().st_mtime_ns)
             for n in ("table.json", "table.md", "pins.json")}
    assert after == before
    assert not (world["scratch"] / "tables" / f"{DATE}.resume").exists()


def test_a_kill_between_table_json_and_table_md_is_rebuilt(world):
    a = use_scratch(world, "scratch-a")
    assert run(world).returncode == 0
    b = use_scratch(world, "scratch-b")
    kill_mid_compute(world, "after-table-json")
    partial = b / "tables" / f"{DATE}.partial"
    assert (partial / "table.json").is_file() and not (partial / "table.md").exists()
    assert not (b / "tables" / DATE).exists()
    # the layout a run before compute's atomic rename left: a partial tables/<date> (the incident's own case)
    partial.rename(b / "tables" / DATE)
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert report_of(b)["resume"]["artifacts"]["table"] == "rebuilt"
    assert report_of(b)["resume"]["table_found"] == "partial"
    assert plan_of(b) == plan_of(a)


def test_a_complete_table_that_differs_stops_with_the_table_withheld(world):
    assert run(world).returncode == 0
    (world["scratch"] / "tables" / DATE / "table.json").write_text('{"script": "tampered"}\n')
    r = resume(world)
    assert r.returncode == 10, r.stdout + r.stderr
    assert last_line(r).startswith("RUN: PARTIAL table -- resume table differs (table.json); snapshot ")
    assert "publishable, table withheld" in last_line(r)
    rep = report_of(world["scratch"])
    assert rep["publish"]["table_withheld"] is True and rep["publish"]["table_line"] is None
    assert not any("tables/" in f["path"] for f in rep["publish"]["files"])


# --- reused artifacts ---------------------------------------------------------------------------------------------

def test_a_truncated_status_new_is_not_reused(world):
    a = use_scratch(world, "scratch-a")
    assert run(world).returncode == 0
    b = use_scratch(world, "scratch-b")
    kill_mid_compute(world)
    new = b / "STATUS.new.md"
    new.write_bytes(new.read_bytes()[: len(new.read_bytes()) // 2])
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert report_of(b)["resume"]["artifacts"]["STATUS.new.md"] == "recomputed"
    assert new.read_bytes() == (b / "STATUS.resume-check.md").read_bytes()
    assert plan_of(b) == plan_of(a)


def test_a_present_pins_json_makes_no_pin_check_and_no_coord_call(world):
    kill_mid_compute(world)
    reset_markers(world)
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (world["log"] / "argv-pins.json").exists(), "the pin check ran"
    assert not (world["log"] / "ctc_called").exists(), "the owner was resolved"
    assert world["stub"].calls == []
    assert report_of(world["scratch"])["resume"]["artifacts"]["pins.json"] == "reused"


def test_a_pins_json_that_does_not_parse_is_rerun(world):
    kill_mid_compute(world)
    (world["scratch"] / "pins.json").write_text("{not json")
    reset_markers(world)
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (world["log"] / "argv-pins.json").exists() and (world["log"] / "ctc_called").exists()
    rep = report_of(world["scratch"])
    assert rep["resume"]["artifacts"]["pins.json"] == "recomputed"
    assert rep["resume"]["notes"] == ["pins.json does not parse: treated as absent"]


# --- already published ----------------------------------------------------------------------------------------------

def test_an_already_published_run_prints_only_the_gates(world):
    assert run(world).returncode == 0
    publish_into_origin(world, world["scratch"], lambda path: True)
    reset_markers(world)
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert last_line(r).startswith(f"RUN: ok {DATE} resumed: already published")
    assert "PUBLISH" not in r.stdout and "Phase 4 weekly work 2" in r.stdout
    rep = report_of(world["scratch"])
    assert rep["publish"] is None and rep["resume"]["path"] == "already_published"
    assert (world["log"] / "argv-verify.json").exists()
    assert not (world["log"] / "argv-compute.json").exists()


def test_a_snapshot_published_without_its_table_gets_a_table_only_plan(world):
    assert run(world).returncode == 0
    head = publish_into_origin(world, world["scratch"], lambda path: "/tables/" not in path)
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    line = last_line(r)
    assert not line.startswith(f"RUN: ok {DATE} resumed: already published")
    assert line.startswith(f"RUN: ok {DATE} table-only publish plan") and "its table is not" in line
    rep = report_of(world["scratch"])
    files = {f["path"]: f for f in rep["publish"]["files"]}
    blob = git("rev-parse", f"{head}:ledgers/horizon/STATUS.md", cwd=world["origin"])
    assert files["ledgers/horizon/STATUS.md"]["based_on"] == blob
    assert sorted(files) == ["ledgers/horizon/STATUS.md"] + [
        f"ledgers/horizon/tables/{DATE}/{n}" for n in ("pins.json", "table.json", "table.md")]
    assert all(files[p]["based_on"] == "new" for p in files if "/tables/" in p)
    published = git("show", f"{head}:ledgers/horizon/STATUS.md", cwd=world["origin"])
    status = (world["scratch"] / "publish" / "STATUS.md").read_text()
    assert status == published + "\n" + rep["publish"]["table_line"] + "\n"
    assert rep["resume"]["path"] == "table_only"


def test_a_failing_verify_is_unknown_exit_12(world):
    assert run(world).returncode == 0
    publish_into_origin(world, world["scratch"], lambda path: True)
    r = resume(world, FAKE_VERIFY_EXIT="1")
    assert r.returncode == 12, r.stdout + r.stderr
    assert last_line(r).startswith("RUN: UNKNOWN resume verify")
    assert "PUBLISH" not in r.stdout


def test_the_verify_argv_parses_under_the_real_parser(world, monkeypatch):
    import argparse
    import importlib
    assert run(world).returncode == 0
    publish_into_origin(world, world["scratch"], lambda path: True)
    assert resume(world).returncode == 0
    argv = json.loads((world["log"] / "argv-verify.json").read_text())
    original = argparse.ArgumentParser.parse_args
    seen = {}

    class Parsed(Exception):
        pass

    def stop(self, args=None, namespace=None):
        seen["ns"] = original(self, args, namespace)
        raise Parsed()

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", stop)
    monkeypatch.setattr(sys, "argv", ["snapshot.py", *argv])
    with pytest.raises(Parsed):
        importlib.import_module("weekly.snapshot").main()
    assert seen["ns"].cmd == "verify" and seen["ns"].date == DATE


# --- refusals ---------------------------------------------------------------------------------------------------

def test_resume_on_an_empty_scratch_is_refused(world):
    world["scratch"].mkdir()
    r = resume(world)
    assert r.returncode == 2 and last_line(r).startswith("RUN: REFUSED --resume:"), r.stdout
    assert not (world["log"] / "ctc_called").exists()


def test_resume_on_an_absent_scratch_is_refused(world):
    r = resume(world)
    assert r.returncode == 2 and "does not exist" in last_line(r), r.stdout


def test_resume_without_the_pin_sidecar_is_refused(world):
    kill_mid_compute(world)
    (world["scratch"] / "STATUS.md.pin").unlink()
    r = resume(world)
    assert r.returncode == 2 and "STATUS.md.pin is missing" in last_line(r), r.stdout


def test_resume_at_another_procedure_commit_is_refused(world):
    kill_mid_compute(world)
    (world["e"] / "README.md").write_text("moved on\n")
    git("add", "-A", cwd=world["e"])
    git("commit", "-qm", "a later commit", cwd=world["e"])
    reset_markers(world)
    r = resume(world)
    assert r.returncode == 2 and "is not the snapshot's procedure.commit" in last_line(r), r.stdout
    assert not (world["log"] / "argv-compute.json").exists()


def test_resume_with_until_is_refused(world):
    kill_mid_compute(world)
    r = resume(world, "--until", "pins")
    assert r.returncode == 2 and "--resume and --until pins" in last_line(r), r.stdout


def test_without_resume_a_non_empty_scratch_is_still_refused(world):
    kill_mid_compute(world)
    r = run(world)
    assert r.returncode == 2 and "is not an empty or absent directory" in last_line(r), r.stdout


# --- weekly/resume.py ---------------------------------------------------------------------------------------------

def _resume_mod():
    import importlib
    return importlib.import_module("weekly.resume")


def test_inspect_refuses_several_snapshots_without_a_date(tmp_path):
    for d in ("2027-01-04", "2027-01-11"):
        (tmp_path / "snapshots" / d).mkdir(parents=True)
    st = _resume_mod().inspect(tmp_path, None)
    assert st.date is None and "several snapshots (2027-01-04, 2027-01-11)" in st.problem


def test_compare_tables_names_the_first_file_that_differs(tmp_path):
    rm = _resume_mod()
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
        for n in rm.TABLE_FILES:
            (d / n).write_text(n)
    assert rm.compare_tables(a, b) is None
    (b / "table.md").write_text("other")
    (b / "pins.json").write_text("other")
    assert rm.compare_tables(a, b) == "table.md"
    (b / "table.md").unlink()
    assert rm.compare_tables(a, b) == "table.md"


def test_same_but_chain_ignores_only_the_chain_line(tmp_path):
    rm = _resume_mod()
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("x\nchain: 2 snapshots, verified 2027-01-04T00:00:00Z\ny\n")
    b.write_text("x\nchain: 2 snapshots, verified 2027-01-05T09:00:00Z\ny\n")
    assert rm.same_but_chain(a, b)
    b.write_text("x\nchain: 2 snapshots, verified 2027-01-05T09:00:00Z\n")
    assert not rm.same_but_chain(a, b)
