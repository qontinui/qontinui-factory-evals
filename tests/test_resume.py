"""weekly/run.py --resume: an interrupted run is resumed on its own scratch dir, never re-taken.

Plan 2026-12-15-horizon-weekly-run-resumes-an-interrupted-run, Phase 1. Reuses tests/test_run.py's throwaway world
(fake procedure, suites, pin check and compute; a local bare dev-notes origin; a loopback coord stub). The headline
test kills a run mid-compute with SIGKILL and asserts the resumed publish plan equals an uninterrupted run's.
"""

from __future__ import annotations

import hashlib
import json
import os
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


def argv_scan_ref(w) -> str:
    argv = json.loads((w["log"] / "argv-scan.json").read_text())
    return argv[argv.index("--ref") + 1]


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
    original_new = (b / "STATUS.new.md").read_bytes()
    assert (b / "run.pid").is_file(), "the killed run left its pidfile"

    # status's re-check stamps a later chain: line; only that line differs, so the original bytes are published
    pb = resume(world, FAKE_CHAIN_STAMP="2027-01-09T23:59:59.000001Z")
    assert pb.returncode == 0, pb.stdout + pb.stderr
    check = (b / "STATUS.resume-check.md").read_bytes()
    assert check != original_new and b"2027-01-09T23:59:59" in check
    assert (b / "STATUS.new.md").read_bytes() == original_new
    table_line = report_of(b)["publish"]["table_line"]
    owed_line = report_of(b)["publish"]["owed_line"]
    touch_line = report_of(b)["publish"]["touch_line"]
    assert (b / "publish" / "STATUS.md").read_bytes() == (original_new + table_line.encode() + b"\n"
                                                          + owed_line.encode() + b"\n" + touch_line.encode()
                                                          + b"\n")
    assert not (b / "run.pid").exists(), "the resumed run removes its pidfile when it finishes"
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


def test_an_address_allowlisted_after_exit_13_passes_on_resume(world):
    """The scan's rules come from the fresh origin/main the plan lands on, not from the R the run began at."""
    p = run(world, FAKE_SCAN_EXIT="1")
    assert p.returncode == 13, p.stdout + p.stderr
    began_at = argv_scan_ref(world)
    clone = world["tmp"] / "allowlister"
    git("clone", "-q", str(world["origin"]), str(clone), cwd=world["tmp"])
    (clone / "allowlist-fixed").write_text("x\n")
    git("add", "-A", cwd=clone)
    git("commit", "-qm", "allowlist", cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    tip = git("rev-parse", "HEAD", cwd=clone)
    p = resume(world)
    assert p.returncode == 0, p.stdout + p.stderr
    assert argv_scan_ref(world) == tip != began_at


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
    # the killed run never reached the labels: the owner is resolved once, for the stranded-owed check alone, and
    # nothing is posted
    assert len((world["log"] / "ctc_called").read_text().splitlines()) == 1
    assert world["stub"].calls == []
    rep = report_of(world["scratch"])
    assert rep["resume"]["artifacts"]["pins.json"] == "reused"
    assert rep["labels"]["owed"] == "ok" and rep["labels"]["owed_source"] == "ran"
    assert json.loads((world["log"] / "owed-env.json").read_text())["jwt_is_run_bearer"] is True


def test_a_resume_reuses_a_whole_owed_file_and_reads_no_coord(world):
    assert run(world).returncode == 0
    first = (world["scratch"] / "owed" / f"{DATE}.jsonl").read_bytes()
    reset_markers(world)
    (world["log"] / "owed-runs").unlink()
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    rep = report_of(world["scratch"])
    assert rep["labels"]["owed_source"] == "reused" and rep["labels"]["owed"] == "ok"
    # the touch pair is reused the same way (plan Phase 8), so the resume reads no coord at all
    assert rep["labels"]["touch_source"] == "reused" and rep["labels"]["touch"] == "ok"
    assert not (world["log"] / "owed-runs").exists() and not (world["log"] / "ctc_called").exists()
    assert (world["scratch"] / "owed" / f"{DATE}.jsonl").read_bytes() == first
    assert rep["publish"]["owed_line"] is not None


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
    # the owed file went out with the snapshot, so neither it nor its STATUS line is published again
    assert sorted(files) == ["ledgers/horizon/STATUS.md"] + [
        f"ledgers/horizon/tables/{DATE}/{n}" for n in ("pins.json", "recall.json", "recall.md", "table.json",
                                                         "table.md")]
    assert rep["labels"]["owed_already_published"] is True and rep["publish"]["owed_line"] is None
    # so did the touch series (plan Phase 8): neither its files nor its STATUS line again; the scratch pair IS the
    # published one, so it stays for a month page printed from scratch, as the owed file does
    assert rep["labels"]["touch_already_published"] is True and rep["publish"]["touch_line"] is None
    assert "touch_published_differs" not in rep["labels"]
    assert (git("hash-object", str(world["scratch"] / "touch" / f"{DATE}.json"), cwd=world["origin"])
            == git("rev-parse", f"{head}:ledgers/horizon/touch/{DATE}.json", cwd=world["origin"]))
    assert all(files[p]["based_on"] == "new" for p in files if "/tables/" in p)
    published = git("show", f"{head}:ledgers/horizon/STATUS.md", cwd=world["origin"])
    status = (world["scratch"] / "publish" / "STATUS.md").read_text()
    assert status == published + "\n" + rep["publish"]["table_line"] + "\n"
    assert rep["resume"]["path"] == "table_only"


def test_a_table_only_resume_whose_owed_file_differs_from_the_published_one_drops_recall(world):
    assert run(world).returncode == 0
    publish_into_origin(world, world["scratch"], lambda path: "/tables/" not in path)
    # the scratch owed file is whole (its meta names its sha256) but is not the published file
    owed = world["scratch"] / "owed" / f"{DATE}.jsonl"
    owed.write_bytes(owed.read_bytes() + b'{"row_verdict": "unknown"}\n')
    meta = Path(str(owed) + ".meta.json")
    info = json.loads(meta.read_text())
    info["sha256"] = hashlib.sha256(owed.read_bytes()).hexdigest()
    meta.write_text(json.dumps(info))
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "labels owed=ok recall=error" in last_line(r)
    rep = report_of(world["scratch"])
    assert rep["labels"]["owed_source"] == "reused" and rep["labels"]["owed_published_differs"] is True
    assert rep["labels"]["recall"].startswith("error: the scratch owed file differs")
    files = sorted(f["path"] for f in rep["publish"]["files"])
    assert files == ["ledgers/horizon/STATUS.md"] + [
        f"ledgers/horizon/tables/{DATE}/{n}" for n in ("pins.json", "table.json", "table.md")]
    assert not owed.exists() and not meta.exists()
    assert not (world["scratch"] / "tables" / DATE / "recall.md").exists()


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


# --- review fixes -------------------------------------------------------------------------------------------------

def test_an_unproven_owner_on_resume_says_the_snapshot_is_intact(world):
    kill_mid_compute(world)
    (world["scratch"] / "pins.json").unlink()
    reset_markers(world)
    r = resume(world, FAKE_CTC_STATE="refuted", FAKE_POST_TENANT="abcdef01-1111-4222-8333-444455556666")
    assert r.returncode == 3, r.stdout + r.stderr
    line = last_line(r)
    assert line.startswith("RUN: STOPPED owner-tenant refuted -- resume stopped before its pin check; snapshot ")
    assert f"in {world['scratch']} is intact, re-run --resume once the owner is provable" in line
    [call] = world["stub"].calls
    args = call["body"]["params"]["arguments"]
    assert "stopped before its pin check" in args["title"] and "is intact" in args["title"]
    assert f"re-run weekly/run.py --resume on the same --scratch {world['scratch']}" in args["body"]
    for text in (r.stdout, args["title"], args["body"]):
        assert "no snapshot was taken" not in text and "catch-up take" not in text
    assert not (world["log"] / "takes").exists()


def test_a_status_refusal_on_resume_says_a_fresh_take_is_needed(world):
    kill_mid_compute(world)
    r = resume(world, FAKE_STATUS_EXIT="2")
    assert r.returncode == 8, r.stdout + r.stderr
    line = last_line(r)
    assert line.startswith("RUN: STOPPED status refused (exit 2) on resume")
    assert "needs a fresh take" in line and "new, empty --scratch" in line


def test_a_manifest_blob_that_cannot_be_hashed_is_unknown(world):
    kill_mid_compute(world)
    real_git = shutil.which("git")
    shim = world["tmp"] / "shim"
    shim.mkdir()
    (shim / "git").write_text(f'''#!/usr/bin/env bash
for a in "$@"; do case "$a" in */snapshots/*/manifest.json) [ "$3" = hash-object ] && exit 128 ;; esac; done
exec {real_git} "$@"
''')
    (shim / "git").chmod(0o755)
    r = resume(world, PATH=f"{shim}:{world['env']['PATH']}")
    assert r.returncode == 5, r.stdout + r.stderr
    assert last_line(r).startswith("RUN: STOPPED dev-notes UNKNOWN -- git hash-object of the scratch manifest")
    assert "PUBLISH" not in r.stdout


def test_a_different_manifest_already_at_origin_is_refused(world):
    kill_mid_compute(world)
    clone = world["tmp"] / "other-publisher"
    git("clone", "-q", str(world["origin"]), str(clone), cwd=world["tmp"])
    dest = clone / "ledgers" / "horizon" / "snapshots" / DATE / "manifest.json"
    dest.parent.mkdir(parents=True)
    dest.write_text('{"date": "2027-01-04", "another": "run"}\n')
    git("add", "-A", cwd=clone)
    git("commit", "-qm", "another run's snapshot", cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    reset_markers(world)
    r = resume(world)
    assert r.returncode == 2, r.stdout + r.stderr
    assert last_line(r).startswith("RUN: REFUSED --resume: origin/main ") and "DIFFERENT" in last_line(r)
    assert "PUBLISH" not in r.stdout
    assert not (world["log"] / "argv-verify.json").exists() and not (world["log"] / "argv-compute.json").exists()


def test_a_table_only_resume_whose_pin_check_no_door_answers_posts_the_finding(world):
    assert run(world).returncode == 0
    publish_into_origin(world, world["scratch"], lambda path: "/tables/" not in path)
    (world["scratch"] / "pins.json").unlink()
    r = resume(world, FAKE_DOOR="dead")
    assert r.returncode == 9, r.stdout + r.stderr
    line = last_line(r)
    assert line.startswith("RUN: PARTIAL pins no door answered -- https://x/mcp answered HTTP 503")
    assert "already published" in line and line.endswith("posted")
    [call] = world["stub"].calls
    title = call["body"]["params"]["arguments"]["title"]
    assert "no door answered" in title and "is already published" in title


def _resume_lib():
    import importlib
    return importlib.import_module("weekly.resume")


def _holder(*argv):
    """A live sleeper standing for the run that wrote run.pid, and its creation time as resume.py reads it."""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", *argv])
    started = _resume_lib().process_start(proc.pid)
    assert started is not None, "this platform's creation time is unreadable"
    return proc, started


def _write_pid(w, pid, started_at, **identity):
    (w["scratch"] / "run.pid").write_text(json.dumps({"pid": pid, "started_at": started_at, **identity}) + "\n")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_resume_while_the_owning_run_is_alive_is_refused(world):
    kill_mid_compute(world)
    holder, started = _holder("weekly/run.py")
    try:
        ident = _resume_lib().linux_identity(holder.pid)
        _write_pid(world, holder.pid, started, **ident)
        r = resume(world)
        assert r.returncode == 2, r.stdout + r.stderr
        line = last_line(r)
        assert "may still be running" in line and f"pid {holder.pid} is alive and was created at" in line
        assert f"starttime {ident['starttime_ticks']} in boot {ident['boot_id']}" in line
        assert json.loads((world["scratch"] / "run.pid").read_text())["pid"] == holder.pid, "pidfile untouched"
    finally:
        holder.kill()
        holder.wait()
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (world["scratch"] / "run.pid").exists()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_reused_pid_whose_start_time_differs_does_not_block(world):
    kill_mid_compute(world)
    holder, started = _holder("weekly/run.py")  # names run.py, but was created long after the recorded run
    try:
        _write_pid(world, holder.pid, started - 3600)
        r = resume(world)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        holder.kill()
        holder.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_live_pid_that_is_not_run_py_does_not_block_a_resume(world):
    kill_mid_compute(world)
    holder, started = _holder("not-run.py.bak")  # "run.py" as a substring, not as a file named run.py
    try:
        _write_pid(world, holder.pid, started)
        r = resume(world)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        holder.kill()
        holder.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_an_uncomparable_start_time_refuses_and_names_the_remedy(world):
    kill_mid_compute(world)
    holder, _ = _holder("weekly/run.py")
    try:
        _write_pid(world, holder.pid, "2027-01-04T06:00:00Z")  # a started_at no creation time compares with
        r = resume(world)
        assert r.returncode == 2, r.stdout + r.stderr
        assert (f"confirm the original run is gone, then delete {world['scratch'] / 'run.pid'}"
                in last_line(r))
    finally:
        holder.kill()
        holder.wait()


def test_live_owner_with_an_unreadable_creation_time_names_the_remedy(tmp_path, monkeypatch):
    lib = _resume_lib()
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "weekly/run.py"])
    try:
        pidfile = tmp_path / "run.pid"
        pidfile.write_text(json.dumps({"pid": holder.pid, "started_at": 1.0}) + "\n")
        monkeypatch.setattr(lib, "process_start", lambda pid: None)
        why, judged = lib.live_owner(pidfile)
        assert why is not None and f"confirm the original run is gone, then delete {pidfile}" in why
        assert judged == pidfile.read_bytes()
    finally:
        holder.kill()
        holder.wait()


def test_losing_the_pidfile_race_is_refused(world, monkeypatch):
    """Another resume claims run.pid after this one judged the old holder dead: O_EXCL fails, exit 2."""
    import importlib
    kill_mid_compute(world)
    run_mod = importlib.import_module("weekly.run")
    pidfile = world["scratch"] / "run.pid"
    real_live_owner = run_mod.resume.live_owner

    def judged_then_beaten(path):
        verdict = real_live_owner(path)
        assert verdict[0] is None  # the killed run's pid is dead
        path.write_text(json.dumps({"pid": 1, "started_at": 0.0}) + "\n")  # the winner's claim
        return verdict

    monkeypatch.setattr(run_mod.resume, "live_owner", judged_then_beaten)
    args = run_mod.parse(argv_of(world, "--resume")[3:])
    with pytest.raises(run_mod.Stop) as stop:
        run_mod.validate(run_mod.Run(args), args)
    assert stop.value.code == 2 and "another run claimed its run.pid first" in stop.value.line
    assert json.loads(pidfile.read_text())["pid"] == 1, "the winner's claim is kept"


def test_every_run_holds_run_pid_while_live_and_removes_it_when_it_finishes(world):
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    during = json.loads((world["log"] / "run.pid-during").read_text())
    assert isinstance(during["pid"], int) and during["pid"] > 0
    assert isinstance(during["started_at"], float)
    if sys.platform.startswith("linux"):
        assert during["boot_id"] == _resume_lib().current_boot_id()
        assert isinstance(during["starttime_ticks"], int)
    assert not (world["scratch"] / "run.pid").exists()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_same_boot_different_starttime_ticks_is_a_reused_pid(world):
    """The seconds agree (they would refuse), the exact ticks do not: another process, so the resume proceeds."""
    kill_mid_compute(world)
    holder, started = _holder("weekly/run.py")
    try:
        ident = _resume_lib().linux_identity(holder.pid)
        _write_pid(world, holder.pid, started, boot_id=ident["boot_id"],
                   starttime_ticks=ident["starttime_ticks"] - 1)
        r = resume(world)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        holder.kill()
        holder.wait()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_a_pid_recorded_in_another_boot_is_dead(world):
    kill_mid_compute(world)
    holder, started = _holder("weekly/run.py")
    try:
        ident = _resume_lib().linux_identity(holder.pid)
        _write_pid(world, holder.pid, started, boot_id="00000000-0000-0000-0000-000000000000",
                   starttime_ticks=ident["starttime_ticks"])
        r = resume(world)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        holder.kill()
        holder.wait()


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads a mode-000 file")
def test_an_unreadable_pidfile_refuses_with_its_own_message(world):
    kill_mid_compute(world)
    pidfile = world["scratch"] / "run.pid"
    pidfile.chmod(0)
    try:
        r = resume(world)
    finally:
        pidfile.chmod(0o600)
    assert r.returncode == 2, r.stdout + r.stderr
    line = last_line(r)
    assert line.startswith(f"RUN: REFUSED --resume: {pidfile} exists and cannot be read (PermissionError")
    assert "raced" not in line and "claimed its run.pid first" not in line


def test_a_resume_reads_coord_again_for_a_touch_series_that_is_not_whole(world):
    assert run(world).returncode == 0
    series = world["scratch"] / "touch" / f"{DATE}.json"
    doc = json.loads(series.read_text())
    doc["operator_inputs_sha256"] = "0" * 64  # an interrupted write: the series does not name its inputs file
    series.write_text(json.dumps(doc))
    (world["log"] / "argv-touch.json").unlink()
    reset_markers(world)
    r = resume(world)
    assert r.returncode == 0, r.stdout + r.stderr
    rep = report_of(world["scratch"])
    assert rep["labels"]["touch_source"] == "ran" and rep["labels"]["touch"] == "ok"
    assert (world["log"] / "argv-touch.json").exists() and (world["log"] / "ctc_called").exists()
    sha = json.loads(series.read_text())["operator_inputs_sha256"]
    assert sha == hashlib.sha256((series.parent / f"{DATE}.operator-inputs.json").read_bytes()).hexdigest()
    # the resumed read covers the same week as the uninterrupted one: it ends at the manifest's taken.started
    argv = json.loads((world["log"] / "argv-touch.json").read_text())
    assert argv[argv.index("--as-of") + 1] == "2027-01-04T06:00:01Z"


def test_a_table_only_resume_drops_a_scratch_touch_pair_that_is_not_the_published_one(world):
    assert run(world).returncode == 0
    publish_into_origin(world, world["scratch"], lambda path: "/tables/" not in path)
    series = world["scratch"] / "touch" / f"{DATE}.json"
    doc = json.loads(series.read_text())
    doc["operator_inputs_sha256"] = "0" * 64  # not whole, so the resume reads coord again and gets another answer
    series.write_text(json.dumps(doc))
    r = resume(world, FAKE_TOUCH_UNREAD="1")
    assert r.returncode == 0, r.stdout + r.stderr
    rep = report_of(world["scratch"])
    assert rep["labels"]["touch_already_published"] is True and rep["labels"]["touch_published_differs"] is True
    assert rep["publish"]["touch_line"] is None and not series.exists()
