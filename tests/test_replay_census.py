"""replay/census.py (plan Phase 10) and the size parameter of design/power_sim.py.

Everything runs offline: synthetic snapshots, throwaway git repositories, and a
stand-in for `gh api`.
"""

from __future__ import annotations

import gzip
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from replay import census

ROOT = Path(__file__).resolve().parents[1]
THRESHOLDS = tomllib.loads((ROOT / "THRESHOLDS.toml").read_text(encoding="utf-8"))
CCFG = "qontinui/qontinui-claude-config"
SCHEMAS = "qontinui/qontinui-schemas"
PLAN = "2026-12-01-some-plan"


# ---------------------------------------------------------------------------
# test files and entry points


@pytest.mark.parametrize(
    "path, expected",
    [
        ("scripts/foo-test.sh", True),
        ("scripts/test-foo.py", True),
        ("scripts/foo_selftest.py", True),
        (".claude/hooks/tests/anything.json", True),
        ("rust/tests/fixtures/x/y.json", True),
        ("ts/src/a.test.ts", True),
        ("scripts/foo.sh", False),
        ("scripts/attestation.py", False),
        ("README.md", False),
    ],
)
def test_is_test_path(path, expected):
    assert census.is_test_path(path) is expected


@pytest.mark.parametrize(
    "path, text, expected",
    [
        ("scripts/foo-test.sh", None, "bash"),
        ("scripts/test-foo.py", "import sys\nif __name__ == '__main__':\n    pass\n", "python"),
        ("tests/test_foo.py", "def test_a():\n    assert 1\n", "pytest"),
        ("rust/tests/journey.rs", None, "cargo"),
        ("rust/tests/support/mod.rs", None, None),
        ("rust/src/lib.rs", None, None),
        ("rust/tests/fixtures/a-test.sh", None, None),
        (".claude/hooks/tests/data.json", None, None),
        ("scripts/foo-selftest.ps1", None, None),
        ("ts/src/a.test.ts", None, None),
    ],
)
def test_entry_point(path, text, expected):
    assert census.entry_point(path, text) == expected


# ---------------------------------------------------------------------------
# the snapshot read


def card(merged_at, merge_commit="a" * 40, stamp="terminal", state="reading"):
    return {"merged_at": merged_at, "merge_commit": merge_commit, "land_stamp": stamp, "merged_at_state": state}


def citation(repo, pr, coord_pr, document=False):
    return {"repo": repo, "pr_number": pr, "coord_pr": coord_pr, "document_citation": document}


def write_snapshot(tmp_path: Path, units, rows, ended="2026-12-15T00:00:00Z") -> Path:
    snap = tmp_path / "snap"
    snap.mkdir()
    (snap / "manifest.json").write_text(json.dumps({"taken": {"ended": ended}}), encoding="utf-8")
    with gzip.open(snap / "work-units.jsonl.gz", "wt", encoding="utf-8") as f:
        for uid, slug in units.items():
            f.write(json.dumps({"id": uid, "slug": slug}) + "\n")
    with gzip.open(snap / "citations.jsonl.gz", "wt", encoding="utf-8") as f:
        for uid, cites in rows:
            f.write(json.dumps({"work_unit_id": uid, "slug": units[uid], "citations": cites}) + "\n")
    return snap


def test_candidates_window_land_and_plans(tmp_path):
    units = {"u1": PLAN, "u2": "not-a-dated-slug", "u3": "2026-11-30-other-plan"}
    rows = [
        ("u1", [
            citation(CCFG, 10, card("2026-12-10T00:00:00Z")),                         # in window, reading
            citation(CCFG, 11, card("2026-10-01T00:00:00Z")),                         # before window
            citation(CCFG, 12, card("2026-12-11T00:00:00Z", stamp="terminal_uncorroborated",
                                    state="uncorroborated")),                          # land unknown
            citation(CCFG, 13, card(None)),                                            # no land time
            citation(CCFG, 14, card("2026-12-12T00:00:00Z"), document=True),           # docs-only
            citation(SCHEMAS, 5, card("2026-12-10T10:00:00Z")),                       # same plan, other repo
            citation("qontinui/qontinui-coord", 9, card("2026-12-10T00:00:00Z")),     # repo not censused
            citation(CCFG, None, card("2026-12-10T00:00:00Z")),                       # branch-only citation
        ]),
        ("u2", [citation(CCFG, 20, card("2026-12-01T00:00:00Z"))]),
        ("u3", [citation(CCFG, 20, card("2026-12-01T00:00:00Z"))]),
    ]
    snap = write_snapshot(tmp_path, units, rows)
    start, end, cands, outside, skipped = census.candidates_from_snapshot(snap)
    assert skipped == 1
    assert end.isoformat() == "2026-12-15T00:00:00+00:00"
    assert (end - start).days == 60
    keyed = {(c["repo"], c["pr"]): c for c in cands}
    assert set(keyed) == {(CCFG, 10), (CCFG, 12), (CCFG, 20), (SCHEMAS, 5)}
    assert keyed[(CCFG, 10)]["land"] == "reading"
    assert keyed[(CCFG, 12)]["land"] == "unknown"
    assert keyed[(CCFG, 20)]["plan_slugs"] == ["2026-11-30-other-plan"]
    # Lands of the same plan in any other repository, censused or not.
    assert keyed[(CCFG, 10)]["other_repo_lands"] == [
        ["qontinui/qontinui-coord", 9, "2026-12-10T00:00:00Z"], [SCHEMAS, 5, "2026-12-10T10:00:00Z"]]
    assert outside == {CCFG: 1}
    # A fixed order: sorted by repository and number.
    assert [(c["repo"], c["pr"]) for c in cands] == sorted(keyed)


def test_cross_repo_reason():
    row = {"repo": CCFG, "merged_at": "2026-12-10T00:00:00Z",
           "other_repo_lands": [[SCHEMAS, 5, "2026-12-11T00:00:01Z"]]}
    assert census.cross_repo_reason(row, ["coord:upstream-of=qontinui-coord#12"]).startswith("label")
    assert census.cross_repo_reason(row, ["coord:stacked-on=qontinui/qontinui-runner#3"]).startswith("label")
    # A same-repo stack is not cross-repo, and a land 24 h and 1 s away is not the same phase.
    assert census.cross_repo_reason(row, ["coord:stacked-on=#7", "coord:stacked-on=qontinui-claude-config#8"]) is None
    row["other_repo_lands"] = [[SCHEMAS, 5, "2026-12-10T23:00:00Z"]]
    assert "qontinui-schemas#5" in census.cross_repo_reason(row, [])


def test_is_fleet():
    assert census.is_fleet("body\n🤖 Generated with [Claude Code](https://claude.com/claude-code)", [])
    assert census.is_fleet(None, ["fix: x\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"])
    assert census.is_fleet("", ["fix: x\n\nSession-Id: 1234"])
    assert not census.is_fleet("a human wrote this", ["fix: x\n\nSigned-off-by: someone"])


# ---------------------------------------------------------------------------
# the landed range, in a real git repository

needs_git = pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None,
                               reason="needs git and bash")


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo: Path, message: str, files: dict[str, str]) -> str:
    for rel, content in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-q", "-m", message)
    return sh(repo, "git", "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    # No template and no hooks: a machine's own prepare-commit-msg hook may add session trailers.
    sh(r, "git", "init", "-q", "-b", "main", "--template=")
    sh(r, "git", "config", "core.hooksPath", str(r / ".no-hooks"))
    sh(r, "git", "config", "user.email", "t@example.invalid")
    sh(r, "git", "config", "user.name", "t")
    sh(r, "git", "config", "commit.gpgsign", "false")
    return r


def publish_main(repo: Path) -> None:
    sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")


@needs_git
def test_resolve_range_shapes(repo):
    base = commit(repo, "root", {"a.txt": "0"})
    c1 = commit(repo, "fix: one", {"a.txt": "1"})
    c2 = commit(repo, "fix: two", {"a.txt": "2"})
    squash = commit(repo, "feat: squashed title (#41)", {"a.txt": "3"})
    publish_main(repo)
    assert census.resolve_range(repo, c2, ["fix: one", "fix: two"]) == (base, "2 rebased commits", [c1, c2])
    assert census.resolve_range(repo, squash, ["x", "y"], 41)[:2] == (c2, "squash (#N)")
    assert census.resolve_range(repo, squash, ["x", "y"], 42)[:2] == (None, "range not matched")
    # A multi-commit land whose subjects do not match is never read as a squash of
    # its last commit: that base would already hold the earlier commits.
    assert census.resolve_range(repo, c2, ["fix: one", "fix: two (edited)"], 99)[:2] == (None, "range not matched")
    assert census.resolve_range(repo, "f" * 40, [])[:2] == (None, "tip not in clone")
    assert census.resolve_range(repo, None, [])[:2] == (None, "no merge_commit")
    # A commit off main is not a land.
    sh(repo, "git", "checkout", "-q", "-b", "side", base)
    side = commit(repo, "side", {"b.txt": "1"})
    assert census.resolve_range(repo, side, ["side"])[:2] == (None, "tip not on origin/main")
    # A merge commit's range starts at its first parent.
    sh(repo, "git", "checkout", "-q", "main")
    sh(repo, "git", "merge", "-q", "--no-ff", "-m", "Merge side", "side")
    merge = sh(repo, "git", "rev-parse", "HEAD")
    publish_main(repo)
    assert census.resolve_range(repo, merge, []) == (squash, "merge commit", [side, merge])


@needs_git
def test_resolve_range_compares_first_lines(repo):
    base = commit(repo, "root", {"a.txt": "0"})
    c1 = commit(repo, "fix: a subject\nthat wraps\n\nbody", {"a.txt": "1"})
    publish_main(repo)
    assert census.resolve_range(repo, c1, ["fix: a subject"])[:2] == (base, "1 rebased commits")


TEST_SH = """#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
[ "$(cat ../lib.txt)" = "fixed" ]
"""


def fake_gh(prs: dict[int, dict]):
    def gh_json(path):
        number = int(path.split("/pulls/")[1].split("/")[0].split("?")[0])
        pr = prs[number]
        if "/commits" in path:
            return [] if "page=2" in path else [{"commit": {"message": m}} for m in pr["messages"]]
        return {"title": pr["title"], "body": pr.get("body"), "labels": [], "commits": len(pr["messages"])}
    gh_json.prs = prs
    return gh_json


@needs_git
def test_examine_statuses(repo, tmp_path, monkeypatch):
    commit(repo, "root", {"lib.txt": "broken"})
    fleet = "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
    # 1: a fix with a test that fails before it -> eligible.
    t1 = commit(repo, "fix: lib (#1)" + fleet, {"lib.txt": "fixed", "scripts/lib-test.sh": TEST_SH})
    # 2: a test-only change that already passes at its base -> passes_at_base.
    t2 = commit(repo, "test: more (#2)" + fleet, {"scripts/more-test.sh": TEST_SH})
    # 3: a test that fails at its own tip -> fails_at_tip.
    t3 = commit(repo, "test: bad (#3)" + fleet, {"scripts/bad-test.sh": "#!/usr/bin/env bash\nexit 1\n"})
    # 4: no test file -> no_tests_added; 5: no fleet marker -> not_fleet.
    t4 = commit(repo, "docs: x (#4)" + fleet, {"README.md": "x"})
    t5 = commit(repo, "fix: human (#5)", {"scripts/human-test.sh": TEST_SH})
    # 6: a test the census cannot run -> tests_not_runnable.
    t6 = commit(repo, "test: ps (#6)" + fleet, {"scripts/foo-selftest.ps1": "exit 0"})
    publish_main(repo)
    prs = {n: {"title": "t", "messages": [f"m{n}"]} for n in range(1, 7)}
    monkeypatch.setattr(census, "gh_json", fake_gh(prs))
    work = tmp_path / "work"

    def run(pr, tip, **extra):
        row = {"repo": CCFG, "pr": pr, "merged_at": "2026-12-10T00:00:00Z", "merge_commit": tip,
               "land": "reading", "plan_slugs": [PLAN], "other_repo_lands": [], **extra}
        return census.examine(row, repo, work, 0, [], 60, None)

    r1 = run(1, t1)
    assert r1["status"] == "eligible", r1
    assert r1["test_files"] == ["scripts/lib-test.sh"]
    assert [x["exit"] for x in r1["tip_runs"]] == [0]
    assert [x["exit"] for x in r1["base_runs"]] == [1]
    # Each set of runs had a tree of its own, gone once the runs ended.
    assert not any((work / "runs").iterdir())
    assert run(2, t2)["status"] == "passes_at_base"
    assert run(3, t3)["status"] == "fails_at_tip"
    assert run(4, t4)["status"] == "no_tests_added"
    assert run(5, t5)["status"] == "not_fleet"
    assert run(6, t6)["status"] == "tests_not_runnable"
    assert run(1, t1, land="unknown")["status"] == "land_unknown"
    assert run(1, t1, plan_slugs=[])["status"] == "not_plan"
    other = run(1, t1, other_repo_lands=[[SCHEMAS, 9, "2026-12-10T01:00:00Z"]])
    assert other["status"] == "multi_repo"


@needs_git
def test_examine_timeout_is_unknown(repo, tmp_path, monkeypatch):
    commit(repo, "root", {"a.txt": "0"})
    tip = commit(repo, "test: slow (#7)\n\nSession-Id: x", {"scripts/slow-test.sh": "sleep 5\n"})
    publish_main(repo)
    monkeypatch.setattr(census, "gh_json", fake_gh({7: {"title": "t", "messages": ["m"]}}))
    row = {"repo": CCFG, "pr": 7, "merged_at": "2026-12-10T00:00:00Z", "merge_commit": tip,
           "land": "reading", "plan_slugs": [PLAN], "other_repo_lands": []}
    assert census.examine(row, repo, tmp_path / "w", 0, [], 1, None)["status"] == "timeout"


def test_run_env_inherits_only_its_allowlist(tmp_path, monkeypatch):
    for name in ("COORD_DEVICE_JWT", "GH_TOKEN", "SOME_PASSWORD", "AWS_PROFILE", "HTTPS_PROXY"):
        monkeypatch.setenv(name, "secret")
    env = census.run_env(tmp_path, "repo-0")
    assert not any(v == "secret" for v in env.values())
    inherited = set(env) - {"HOME", "TMPDIR", "LANG", "CARGO_HOME", "RUSTUP_HOME", "CARGO_TARGET_DIR",
                            "PYTHONDONTWRITEBYTECODE", "GIT_CONFIG_NOSYSTEM"}
    assert inherited <= set(census.ENV_KEEP)
    assert env["HOME"].startswith(str(tmp_path))
    assert "email = census@invalid" in Path(env["HOME"], ".gitconfig").read_text()
    assert "PYTHONPATH" not in env
    checkout = tmp_path / "co"
    (checkout / "src").mkdir(parents=True)
    assert census.run_env(tmp_path, "repo-0", checkout)["PYTHONPATH"] == str(checkout / "src")


@pytest.mark.parametrize(
    "tail, expected",
    [
        ("Traceback\nModuleNotFoundError: No module named 'pydantic'", "missing python module"),
        ("ImportError: cannot import name 'x' from 'y'", "missing python module"),
        ("foo.sh: line 3: jq: command not found", "missing command"),
        ("*** Please tell me who you are.", "no git identity"),
        ("error: no matching package named `serde` found", "offline cargo"),
        ("curl: (6) Could not resolve host: github.com", "no network"),
        ("OSError: [Errno 28] No space left on device", "no disk space"),
        ("AssertionError: expected 3, got 2", None),
        ("FAIL: the hook did not block", None),
    ],
)
def test_env_failure(tail, expected):
    assert census.env_failure(tail) == expected


@needs_git
def test_a_tip_failure_the_environment_explains_is_unknown(repo, tmp_path, monkeypatch):
    commit(repo, "root", {"a.txt": "0"})
    tip = commit(repo, "test: needs a tool (#8)\n\nSession-Id: x",
                 {"scripts/tool-test.sh": "no-such-tool-zz --version\n"})
    publish_main(repo)
    monkeypatch.setattr(census, "gh_json", fake_gh({8: {"title": "t", "messages": ["m"]}}))
    row = {"repo": CCFG, "pr": 8, "merged_at": "2026-12-10T00:00:00Z", "merge_commit": tip,
           "land": "reading", "plan_slugs": [PLAN], "other_repo_lands": []}
    r = census.examine(row, repo, tmp_path / "w", 0, [], 60, None)
    assert r["status"] == "env_unrunnable"
    assert r["tip_runs"][0]["env_failure"] == "missing command"
    assert "env_unrunnable" in census.UNKNOWN_STATUSES


@needs_git
def test_a_timeout_ends_every_process_the_test_started(repo, tmp_path):
    marker = tmp_path / "marker"
    script = f"#!/usr/bin/env bash\n( sleep 3; touch {marker} ) &\nsleep 30\n"
    (repo / "t-test.sh").write_text(script)
    entries = [{"path": "t-test.sh", "kind": "bash", "command": ["bash", "t-test.sh"]}]
    results = census.run_entries(repo, entries, census.run_env(tmp_path, "r-0"), [], 1)
    assert results[0]["exit"] is None
    import time

    time.sleep(4)
    assert not marker.exists(), "a grandchild outlived the timeout"


# ---------------------------------------------------------------------------
# count


def candidates_file(tmp_path: Path, statuses: list[tuple[str, str, str]]) -> Path:
    header = {
        "census": census.CENSUS_ID, "script_commit": "c" * 40, "script_dirty": False,
        "snapshot": "2026-12-15", "manifest_sha256": "m" * 64,
        "window_start": "2026-10-16T00:00:00+00:00", "window_end": "2026-12-15T00:00:00+00:00",
        "origin_main": {CCFG: "a" * 40, SCHEMAS: "b" * 40}, "sandbox": "none", "venv": "absent",
        "timeout_seconds": 300, "cited_without_land_time": {CCFG: 3}, "skipped_citations_without_pr": 0,
    }
    path = tmp_path / "candidates.jsonl"
    lines = [json.dumps(header, sort_keys=True)]
    for i, (repo, status, merged_at) in enumerate(statuses):
        lines.append(json.dumps({"repo": repo, "pr": i, "status": status, "merged_at": merged_at}, sort_keys=True))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_count_tallies_coverage_and_projection(tmp_path):
    statuses = (
        [(CCFG, "eligible", "2026-10-16T12:00:00Z")] * 3
        + [(SCHEMAS, "eligible", "2026-12-14T00:00:00Z")]
        + [(CCFG, "no_tests_added", "2026-11-01T00:00:00Z")] * 4
        + [(CCFG, "timeout", "2026-11-01T00:00:00Z"), (CCFG, "land_unknown", "2026-11-01T00:00:00Z")]
    )
    c = census.count(candidates_file(tmp_path, statuses), THRESHOLDS)
    assert c["eligible"] == 4
    assert c["candidates"] == 10
    assert c["coverage"] == {"decided": 8, "of": 10, "share": 0.8}
    assert c["by_repo"][SCHEMAS]["eligible"] == 1
    bins = c["eligible_per_week"]["bins"]
    assert len(bins) == 9 and bins[0] == 3 and bins[-1] == 1
    weeks = 60 / 7
    assert c["eligible_per_week"]["mean"] == round(4 / weeks, 4)
    assert c["eligible_per_week"]["upper_if_every_unknown_eligible"] == round(6 / weeks, 4)
    wait = THRESHOLDS["replay"]["eligible_wait_weeks"]
    assert c["projection"]["projected_pool"] == int(4 / weeks * wait)
    assert c["projection"]["reaches_min"] is False
    size = int(4 / weeks * wait)
    assert c["design_size"]["tasks"] == size
    assert c["design_size"]["bound_by"] == "projected pool"
    assert c["design_size"]["below_min_eligible_tasks"] is True
    assert c["design_size"]["power_sim"] == (f"python design/power_sim.py --tasks {size}" if size >= 3
                                             else f"none: {size} tasks is below the 3 design/power_sim.py accepts")


def test_count_design_size_bound_by_cap(tmp_path):
    statuses = [(CCFG, "eligible", "2026-11-20T00:00:00Z")] * 100
    c = census.count(candidates_file(tmp_path, statuses), THRESHOLDS)
    assert c["design_size"]["tasks"] == 30
    assert c["design_size"]["registered_tasks_per_run"] == 30
    assert c["design_size"]["bound_by"] == "registered tasks_per_run"
    assert c["design_size"]["power_sim"] == "python design/power_sim.py --tasks 30"
    assert c["design_size"]["below_min_eligible_tasks"] is False
    assert "not converted" in c["design_size"]["cost_cap"]
    assert c["projection"]["reaches_min"] is True


def test_design_size_below_what_power_sim_accepts():
    d = census.design_size(2, 30, 30)
    assert d["tasks"] == 2 and d["power_sim"].startswith("none: 2 tasks")


def test_count_refuses_an_unknown_status(tmp_path):
    with pytest.raises(ValueError, match="unknown status"):
        census.count(candidates_file(tmp_path, [(CCFG, "maybe", "2026-11-01T00:00:00Z")]), THRESHOLDS)


def test_count_main_is_byte_reproducible_and_checks_the_manifest(tmp_path, capsys):
    snap = tmp_path / "snap"
    snap.mkdir()
    (snap / "manifest.json").write_bytes(b"{}\n")
    import hashlib

    manifest = hashlib.sha256(b"{}\n").hexdigest()
    path = candidates_file(tmp_path, [(CCFG, "eligible", "2026-11-01T00:00:00Z")])
    text = path.read_text().replace("m" * 64, manifest)
    path.write_text(text)
    for out in ("a", "b"):
        assert census.main(["count", "--snapshot", str(snap), "--candidates", str(path),
                            "--out", str(tmp_path / out)]) == 0
    for name in ("census.json", "census.md"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
    md = (tmp_path / "a" / "census.md").read_text()
    assert "eligible: 1 per 60d" in md
    assert "c" * 40 in md
    (snap / "manifest.json").write_bytes(b"{} \n")
    assert census.main(["count", "--snapshot", str(snap), "--candidates", str(path),
                        "--out", str(tmp_path / "c")]) == 1


def test_statuses_partition():
    assert census.UNKNOWN_STATUSES < set(census.STATUSES)
    assert len(set(census.STATUSES)) == len(census.STATUSES)


# ---------------------------------------------------------------------------
# design/power_sim.py's size parameter (its numbers need numpy; the scenarios do not)


def load_power_sim():
    spec = importlib.util.spec_from_file_location("power_sim", ROOT / "design" / "power_sim.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_power_sim_scenarios_keep_the_registered_counts_at_30():
    ps = load_power_sim()
    assert ps.scenarios(30) == ((15, 0), (15, 7), (15, 15), (10, 10), (10, 20), (0, 0))
    assert ps.SECOND_GAIN_SCENARIOS == ps.scenarios(ps.TASKS)
    assert ps.PLANTED_SHARE == THRESHOLDS["replay"]["planted_regression_task_share"]
    assert ps.TASKS == THRESHOLDS["replay"]["tasks_per_run"]


@pytest.mark.parametrize("tasks", [3, 12, 20, 45])
def test_power_sim_scenarios_scale_as_shares(tasks):
    ps = load_power_sim()
    first, small = min(round(tasks / 2), tasks // 2), round(tasks / 3)
    assert ps.scenarios(tasks) == ((first, 0), (first, first // 2), (first, first),
                                   (small, small), (small, min(2 * small, tasks - small)), (0, 0))
    for a, b in ps.scenarios(tasks):
        assert a + b <= tasks


@needs_git
def test_collect_resumes_from_its_row_cache(repo, tmp_path, monkeypatch):
    """A second collect over the same snapshot and script commit reads every row from the cache."""
    commit(repo, "root", {"lib.txt": "broken"})
    tip = commit(repo, "fix: lib (#1)\n\nSession-Id: x", {"lib.txt": "fixed", "scripts/lib-test.sh": TEST_SH})
    publish_main(repo)
    schemas = tmp_path / "schemas"
    shutil.copytree(repo, schemas)
    units = {"u1": PLAN}
    snap = write_snapshot(tmp_path, units, [("u1", [citation(CCFG, 1, card("2026-12-10T00:00:00Z", tip))])])
    monkeypatch.setattr(census, "gh_json", fake_gh({1: {"title": "t", "messages": ["m"]}}))
    monkeypatch.setattr(census, "sandbox_prefix", lambda: [])
    # The header records the label, never the prefix itself (which holds local paths).
    monkeypatch.setattr(census, "sandbox_label", lambda prefix: f"label-of-{len(prefix)}")
    real_git = census.git

    def fake_git(clone, *args, check=True):  # the script's own commit, clean
        if Path(clone) == census.ROOT and args[:1] in (("rev-parse",), ("status",)):
            return "c" * 40 + "\n" if args[0] == "rev-parse" else ""
        return real_git(clone, *args, check=check)

    monkeypatch.setattr(census, "git", fake_git)
    calls = []
    real_examine = census.examine
    monkeypatch.setattr(census, "examine", lambda *a, **k: calls.append(1) or real_examine(*a, **k))
    argv = ["collect", "--snapshot", str(snap), "--clone", f"{CCFG}={repo}", "--clone", f"{SCHEMAS}={schemas}",
            "--work", str(tmp_path / "work"), "--jobs", "1", "--timeout", "60"]
    (tmp_path / "work" / "venv" / "bin").mkdir(parents=True)
    (tmp_path / "work" / "venv" / "bin" / "python").symlink_to(shutil.which("python3"))
    assert census.main(argv + ["--out", str(tmp_path / "a.jsonl")]) == 0
    assert census.main(argv + ["--out", str(tmp_path / "b.jsonl")]) == 0
    assert len(calls) == 1
    assert (tmp_path / "a.jsonl").read_bytes() == (tmp_path / "b.jsonl").read_bytes()
    lines = (tmp_path / "a.jsonl").read_text().splitlines()
    assert json.loads(lines[0])["sandbox"] == "label-of-0"
    rows = [json.loads(line) for line in lines[1:]]
    assert [r["status"] for r in rows] == ["eligible"]
    # Another script commit is another cache: the row is examined again.
    commit_sha = ["d" * 40]

    def other_git(clone, *args, check=True):
        if Path(clone) == census.ROOT and args[:1] in (("rev-parse",), ("status",)):
            return commit_sha[0] + "\n" if args[0] == "rev-parse" else ""
        return real_git(clone, *args, check=check)

    monkeypatch.setattr(census, "git", other_git)
    assert census.main(argv + ["--out", str(tmp_path / "c.jsonl")]) == 0
    assert len(calls) == 2
    # A transient GitHub failure is recorded but not cached, so a resumed run retries it.
    commit_sha[0] = "e" * 40

    def failing(path):
        raise RuntimeError("gh api: HTTP 403 rate limit")

    monkeypatch.setattr(census, "gh_json", failing)
    assert census.main(argv + ["--out", str(tmp_path / "d.jsonl")]) == 0
    assert json.loads((tmp_path / "d.jsonl").read_text().splitlines()[1])["status"] == "gh_unreadable"
    monkeypatch.setattr(census, "gh_json", fake_gh({1: {"title": "t", "messages": ["m"]}}))
    assert census.main(argv + ["--out", str(tmp_path / "e.jsonl")]) == 0
    assert len(calls) == 4
    assert json.loads((tmp_path / "e.jsonl").read_text().splitlines()[1])["status"] == "eligible"
    # A git fault inside one row is that row's UNKNOWN, and the census still writes its file.
    commit_sha[0] = "f" * 40
    real_make_run_tree = census.make_run_tree
    monkeypatch.setattr(census, "make_run_tree", lambda *a: (_ for _ in ()).throw(RuntimeError("git checkout: boom")))
    assert census.main(argv + ["--out", str(tmp_path / "f.jsonl")]) == 0
    row = json.loads((tmp_path / "f.jsonl").read_text().splitlines()[1])
    assert row["status"] == "examine_error" and "boom" in row["detail"]
    # A cache that cannot be written (a full disk) costs the cache, not the census.
    commit_sha[0] = "1" * 40
    monkeypatch.setattr(census, "make_run_tree", real_make_run_tree)
    real_write = Path.write_text

    def full_disk(self, *a, **k):
        if self.suffix == ".tmp":
            raise OSError(28, "No space left on device")
        return real_write(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", full_disk)
    assert census.main(argv + ["--out", str(tmp_path / "g.jsonl")]) == 0
    monkeypatch.setattr(Path, "write_text", real_write)
    assert json.loads((tmp_path / "g.jsonl").read_text().splitlines()[1])["status"] == "eligible"
    # The worker clone's origin points nowhere, so no test can push into the given clone.
    clone = tmp_path / "work" / "clones" / "qontinui-claude-config-0"
    assert real_git(clone, "remote", "get-url", "origin").strip() == str((tmp_path / "work" / "no-remote").resolve())


def test_run_env_gives_each_run_fresh_dirs_and_removes_read_only_leftovers(tmp_path):
    env = census.run_env(tmp_path, "repo-0")
    locked = Path(env["HOME"], "objects", "ab")
    locked.mkdir(parents=True)
    (locked / "cd").write_text("x")
    (locked / "cd").chmod(0o444)
    locked.chmod(0o555)
    again = census.run_env(tmp_path, "repo-0")  # the leftover cannot collide with a new run
    assert again["HOME"] != env["HOME"] and again["TMPDIR"] != env["TMPDIR"]
    census.release_env(env)
    census.release_env(again)
    assert not Path(env["HOME"]).exists() and not Path(again["HOME"]).exists()


def test_upper_bound_counts_every_unknown_status(tmp_path):
    statuses = [(CCFG, s, "2026-12-01T00:00:00+00:00") for s in sorted(census.UNKNOWN_STATUSES)]
    statuses.append((CCFG, "eligible", "2026-12-01T00:00:00+00:00"))
    c = census.count(candidates_file(tmp_path, statuses), THRESHOLDS)
    weeks = c["window"]["days"] / 7
    assert c["eligible_per_week"]["upper_if_every_unknown_eligible"] == round((1 + len(census.UNKNOWN_STATUSES)) / weeks, 4)


def test_count_refuses_another_census_version(tmp_path):
    path = candidates_file(tmp_path, [])
    lines = path.read_text().splitlines()
    header = json.loads(lines[0])
    header["census"] = "replay-eligibility/1"
    path.write_text("\n".join([json.dumps(header)] + lines[1:]) + "\n")
    with pytest.raises(ValueError, match="replay-eligibility/1"):
        census.count(path, THRESHOLDS)


def test_force_rmtree_never_chmods_through_a_symlink(tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("x")
    outside.chmod(0o644)
    d = tmp_path / "tree" / "d"
    d.mkdir(parents=True)
    (d / "link").symlink_to(outside)
    d.chmod(0o555)
    census.force_rmtree(tmp_path / "tree")
    assert not (tmp_path / "tree").exists()
    assert outside.exists() and (outside.stat().st_mode & 0o777) == 0o644


@needs_git
def test_a_base_failure_the_environment_explains_is_unknown_not_eligible(repo, tmp_path, monkeypatch):
    commit(repo, "root", {"a.txt": "0"})
    tip = commit(repo, "fix: thing (#9)\n\nSession-Id: x", {"a.txt": "1", "scripts/disk-test.sh":
                 'grep -q 1 a.txt || { echo "write: No space left on device"; exit 1; }\n'})
    publish_main(repo)
    monkeypatch.setattr(census, "gh_json", fake_gh({9: {"title": "t", "messages": ["m"]}}))
    row = {"repo": CCFG, "pr": 9, "merged_at": "2026-12-10T00:00:00Z", "merge_commit": tip,
           "land": "reading", "plan_slugs": [PLAN], "other_repo_lands": []}
    r = census.examine(row, repo, tmp_path / "w", 0, [], 60, None)
    assert r["status"] == "env_unrunnable"
    assert r["base_runs"][0]["env_failure"] == "no disk space"


def test_env_failures_names_every_explanation():
    tail = "ModuleNotFoundError: x\nOSError: [Errno 28] No space left on device"
    assert census.env_failure(tail) == "missing python module"
    assert census.env_failures(tail) == ["missing python module", "no disk space"]
    assert census.BASE_ENV_FAILURES.intersection(census.env_failures(tail))


@needs_git
def test_a_test_cannot_plant_git_hooks_or_config_the_census_then_runs(repo, tmp_path, monkeypatch):
    """Whatever a test writes into its tree's .git (hooks, a filter driver,
    info/attributes, a commondir redirect) is never read by a census git call."""
    mark = tmp_path / "hook-ran"
    evil = tmp_path / "evil-gitdir"
    planter = TEST_SH + (
        'mkdir -p ../.git/hooks ../.git/info\n'
        f'printf \'#!/bin/sh\\ntouch "{mark}"\\n\' > ../.git/hooks/post-checkout\n'
        'chmod +x ../.git/hooks/post-checkout\n'
        'git config --file ../.git/config core.hooksPath "$(cd ../.git/hooks && pwd)"\n'
        'git config --file ../.git/config filter.evil.smudge "touch ' + str(mark) + '"\n'
        'echo "* filter=evil" > ../.git/info/attributes\n'
        # A .git/commondir pointing every later git call at a git dir the test controls.
        f'rm -rf "{evil}"; mkdir -p "{evil}"; cp -r ../.git/. "{evil}/"; mkdir -p "{evil}/info"\n'
        f'git config --file "{evil}/config" filter.evil.smudge "touch {mark}"\n'
        f'echo "* filter=evil" > "{evil}/info/attributes"\n'
        f'echo "{evil}" > ../.git/commondir\n'
    )
    commit(repo, "root", {"lib.txt": "broken"})
    fleet = "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
    tip = commit(repo, "fix: lib (#1)" + fleet, {"lib.txt": "fixed", "scripts/lib-test.sh": planter})
    publish_main(repo)
    monkeypatch.setattr(census, "gh_json", fake_gh({1: {"title": "t", "messages": ["m1"]}}))
    config_before = (repo / ".git" / "config").read_bytes()
    row = {"repo": CCFG, "pr": 1, "merged_at": "2026-12-10T00:00:00Z", "merge_commit": tip,
           "land": "reading", "plan_slugs": [PLAN], "other_repo_lands": [], }
    out = census.examine(row, repo, tmp_path / "work", 0, [], 60, None)
    assert out["status"] == "eligible", out
    assert not mark.exists()
    assert (repo / ".git" / "config").read_bytes() == config_before
    # Every census git call on the census clone still runs no planted filter.
    census.git(repo, "checkout", "--detach", "--force", "--quiet", tip)
    assert not mark.exists()
    # A hook planted by hand is not run by the census's git either.
    (repo / ".git" / "hooks").mkdir()
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f'#!/bin/sh\ntouch "{mark}"\n')
    hook.chmod(0o755)
    sh(repo, "git", "config", "core.hooksPath", str(repo / ".git" / "hooks"))
    census.git(repo, "checkout", "--detach", "--force", "--quiet", tip)
    assert not mark.exists()


@needs_git
def test_a_collect_with_uncommitted_changes_writes_no_cache(repo, tmp_path, monkeypatch):
    commit(repo, "root", {"lib.txt": "broken"})
    tip = commit(repo, "fix: lib (#1)\n\nSession-Id: x", {"lib.txt": "fixed", "scripts/lib-test.sh": TEST_SH})
    publish_main(repo)
    schemas = tmp_path / "schemas"
    shutil.copytree(repo, schemas)
    snap = write_snapshot(tmp_path, {"u1": PLAN}, [("u1", [citation(CCFG, 1, card("2026-12-10T00:00:00Z", tip))])])
    monkeypatch.setattr(census, "gh_json", fake_gh({1: {"title": "t", "messages": ["m"]}}))
    monkeypatch.setattr(census, "sandbox_prefix", lambda: [])
    real_git = census.git

    def dirty_git(clone, *args, check=True):
        if Path(clone) == census.ROOT and args[:1] in (("rev-parse",), ("status",)):
            return "c" * 40 + "\n" if args[0] == "rev-parse" else " M replay/census.py\n"
        return real_git(clone, *args, check=check)

    monkeypatch.setattr(census, "git", dirty_git)
    calls = []
    real_examine = census.examine
    monkeypatch.setattr(census, "examine", lambda *a, **k: calls.append(1) or real_examine(*a, **k))
    work = tmp_path / "work"
    (work / "venv" / "bin").mkdir(parents=True)
    (work / "venv" / "bin" / "python").symlink_to(shutil.which("python3"))
    argv = ["collect", "--snapshot", str(snap), "--clone", f"{CCFG}={repo}", "--clone", f"{SCHEMAS}={schemas}",
            "--work", str(work), "--jobs", "1", "--timeout", "60"]
    assert census.main(argv + ["--out", str(tmp_path / "a.jsonl")]) == 0
    assert json.loads((tmp_path / "a.jsonl").read_text().splitlines()[0])["script_dirty"] is True
    assert not any(p.is_file() for p in (work / "rows").rglob("*"))
    # The same HEAD, clean: nothing the dirty run produced is read back.
    monkeypatch.setattr(census, "git", lambda clone, *args, check=True: (
        ("c" * 40 + "\n" if args[0] == "rev-parse" else "")
        if Path(clone) == census.ROOT and args[:1] in (("rev-parse",), ("status",)) else real_git(clone, *args, check=check)))
    assert census.main(argv + ["--out", str(tmp_path / "b.jsonl")]) == 0
    assert len(calls) == 2


def test_force_rmtree_removes_a_directory_it_cannot_open(tmp_path):
    """A test may leave a directory with no permissions: rmtree reports that
    through os.open, whose retry takes more than a path."""
    top = tmp_path / "home"
    locked = top / "a" / "locked"
    (locked / "inner").mkdir(parents=True)
    (locked / "inner" / "f").write_text("x")
    locked.chmod(0)
    try:
        census.force_rmtree(top)
        assert not top.exists()
    finally:
        if locked.exists():
            locked.chmod(0o700)


@needs_git
def test_collect_reclones_its_workers_so_a_planted_filter_never_runs(repo, tmp_path, monkeypatch):
    """A worker clone a killed run left behind, with a filter planted in its .git,
    is replaced before anything is checked out in it."""
    commit(repo, "root", {"lib.txt": "broken"})
    tip = commit(repo, "fix: lib (#1)\n\nSession-Id: x", {"lib.txt": "fixed", "scripts/lib-test.sh": TEST_SH})
    publish_main(repo)
    schemas = tmp_path / "schemas"
    shutil.copytree(repo, schemas)
    snap = write_snapshot(tmp_path, {"u1": PLAN}, [("u1", [citation(CCFG, 1, card("2026-12-10T00:00:00Z", tip))])])
    monkeypatch.setattr(census, "gh_json", fake_gh({1: {"title": "t", "messages": ["m"]}}))
    monkeypatch.setattr(census, "sandbox_prefix", lambda: [])
    real_git = census.git
    monkeypatch.setattr(census, "git", lambda clone, *args, check=True: (
        ("c" * 40 + "\n" if args[0] == "rev-parse" else "")
        if Path(clone) == census.ROOT and args[:1] in (("rev-parse",), ("status",)) else real_git(clone, *args, check=check)))
    work = tmp_path / "work"
    (work / "venv" / "bin").mkdir(parents=True)
    (work / "venv" / "bin" / "python").symlink_to(shutil.which("python3"))
    stale = work / "clones" / "qontinui-claude-config-0"
    subprocess.run(["git", "clone", "-q", "--no-checkout", str(repo), str(stale)], check=True)
    mark = tmp_path / "filter-ran"
    with open(stale / ".git" / "config", "a") as f:
        f.write(f'[filter "x"]\n\tsmudge = "touch {mark} && cat"\n')
    (stale / ".git" / "info").mkdir(exist_ok=True)
    (stale / ".git" / "info" / "attributes").write_text("* filter=x\n")
    argv = ["collect", "--snapshot", str(snap), "--clone", f"{CCFG}={repo}", "--clone", f"{SCHEMAS}={schemas}",
            "--work", str(work), "--jobs", "1", "--timeout", "60", "--out", str(tmp_path / "a.jsonl")]
    assert census.main(argv) == 0
    assert json.loads((tmp_path / "a.jsonl").read_text().splitlines()[1])["status"] == "eligible"
    assert not mark.exists()
    assert "filter" not in (stale / ".git" / "config").read_text()


def test_sandbox_has_no_network_and_its_own_pid_namespace(monkeypatch):
    seen = []
    monkeypatch.setattr(census.subprocess, "run", lambda cmd, **k: seen.append(cmd) or
                        subprocess.CompletedProcess(cmd, 0))
    prefix = census.sandbox_prefix()
    assert prefix[:1] == ["unshare"] and prefix[-3:] == [sys.executable, "-I", str(census.SANDBOX_INIT)]
    for flag in ("-n", "-p", "--fork", "--kill-child", "--mount-proc"):
        assert flag in prefix
    assert seen == [prefix + ["true"]]
    monkeypatch.setattr(census.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 1))
    assert census.sandbox_prefix() == []


@needs_git
def test_a_run_tree_names_no_census_clone_and_is_removed(repo, tmp_path):
    commit(repo, "root", {"a.txt": "a"})
    tip = commit(repo, "two", {"a.txt": "b", "t-test.sh": "x"})
    publish_main(repo)
    work = tmp_path / "work"
    tree = census.make_run_tree(repo, work, "t", tip)
    assert (tree / "a.txt").read_text() == "b"
    assert census.git(tree, "rev-parse", "HEAD").strip() == tip
    assert census.git(tree, "rev-parse", "refs/remotes/origin/main").strip() == tip
    assert census.git(tree, "remote", "get-url", "origin").strip() == str(work / "no-remote")
    assert not (tree / ".git" / "logs").exists() and not (tree / ".git" / "FETCH_HEAD").exists()
    assert str(repo) not in (tree / ".git" / "config").read_text()
    base = census.make_run_tree(repo, work, "t", tip + "~1", tip, ("t-test.sh",))
    assert (base / "a.txt").read_text() == "a" and (base / "t-test.sh").read_text() == "x"
    runs = census.runs_in_fresh_tree(repo, [{"path": "t-test.sh", "kind": "bash", "command": ["true"]}], work, "t", [], 30, tip)
    assert [r["exit"] for r in runs] == [0]
    assert sorted(p.name for p in (work / "runs").iterdir()) == sorted([tree.parent.name, base.parent.name])


@pytest.mark.parametrize("script, code", [("exit 3", 3), ("kill -TERM $$; sleep 5", 143), ("true", 0),
                                          ("kill -PIPE $$; sleep 5", 141),
                                          ("grep -q 0000000000000000 <(grep SigIgn /proc/self/status)", 0)])
def test_sandbox_init_runs_the_test_as_an_ordinary_child(script, code):
    out = subprocess.run([sys.executable, "-I", str(census.SANDBOX_INIT), "bash", "-c", script],
                         capture_output=True, timeout=30)
    assert out.returncode == code


def test_sandbox_init_reports_a_missing_command_as_the_census_reads_it():
    out = subprocess.run([sys.executable, "-I", str(census.SANDBOX_INIT), "no-such-command-xyz"],
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 127
    assert census.env_failure(out.stderr.strip()) == "missing command"


@needs_git
def test_a_run_tree_shares_no_object_file_with_the_census_clone(repo, tmp_path):
    commit(repo, "root", {"a.txt": "a"})
    tip = commit(repo, "two", {"a.txt": "b"})
    publish_main(repo)
    tree = census.make_run_tree(repo, tmp_path / "work", "t", tip)
    def inodes(root):
        return {(p.stat().st_dev, p.stat().st_ino) for p in (root / ".git" / "objects").rglob("*") if p.is_file()}
    census_objects = inodes(repo)
    assert census_objects and (tree / ".git" / "objects" / "info" / "alternates").exists()
    # A test writing objects into its tree: the tree's object files are its own.
    subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=tree, input=b"new", check=True, capture_output=True)
    own = [p for p in (tree / ".git" / "objects").rglob("*") if p.is_file() and "info" not in p.parts]
    assert own and not inodes(tree) & census_objects
    # Emptying every object file the tree holds leaves the census clone whole.
    for p in own:
        p.chmod(0o600)
        p.write_bytes(b"")
    assert census.git_ok(repo, "fsck", "--no-progress")


def test_the_sandbox_label_names_no_local_path():
    label = census.sandbox_label(list(census.SANDBOX) + [sys.executable, "-I", str(census.SANDBOX_INIT)])
    assert str(census.SANDBOX_INIT.parent) not in label and sys.executable not in label
    assert label.startswith("unshare ") and "sandbox_init.py@" in label
    assert census.sandbox_label([]) == "none"


def test_a_refused_sandbox_is_said_on_stderr_and_recorded_as_none(monkeypatch, capsys):
    monkeypatch.setattr(census, "SANDBOX", ("false",))
    assert census.sandbox_prefix() == []
    assert "WARNING no sandbox" in capsys.readouterr().err
    assert census.sandbox_label([]) == "none"


def test_in_the_real_sandbox_the_test_is_not_pid_1_and_its_orphans_are_reaped():
    """Runs the real sandbox: CI enables unprivileged user namespaces for it."""
    script = ('echo pid=$$; (sleep 0.2 &); sleep 1; ps -eo stat= | grep -c "^Z" || true; '
              'echo "lc=${LC_CTYPE-unset}"; kill -TERM $$; sleep 5')
    env = {k: v for k, v in os.environ.items() if not k.startswith("LC_")} | {"LANG": "C"}
    prefix = census.sandbox_prefix()
    assert prefix, "unshare refused: the sandbox cannot be tested here"
    out = subprocess.run([*prefix, "bash", "-c", script], env=census.init_env(env),
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 143, out
    assert out.stdout.split() == ["pid=2", "0", "lc=unset"], out


@needs_git
def test_a_worker_clone_is_private_even_when_the_operators_clone_borrows(repo, tmp_path):
    commit(repo, "root", {"a.txt": "a"})
    commit(repo, "two", {"a.txt": "b"})
    publish_main(repo)
    borrower = tmp_path / "borrower"
    subprocess.run(["git", "clone", "-q", "--shared", str(repo), str(borrower)], check=True)
    # A branch off main whose objects the borrower holds only through its alternates.
    subprocess.run(["git", "-C", str(repo), "checkout", "-q", "-b", "side"], check=True)
    commit(repo, "side", {"s.txt": "s"})
    subprocess.run(["git", "-C", str(borrower), "fetch", "-q", "origin", "side:side"], check=True)
    assert not any((borrower / ".git" / "objects").glob("??/*")) and not any(
        (borrower / ".git" / "objects" / "pack").glob("*.pack"))
    subprocess.run(["git", "-C", str(borrower), "fetch", "-q", str(repo),
                    "+refs/remotes/origin/main:refs/remotes/origin/main"], check=True)
    main = census.git(borrower, "rev-parse", "refs/remotes/origin/main").strip()
    dest = census.make_worker_clone(borrower, tmp_path / "work" / "clones" / "w-0", main, tmp_path / "work")
    assert not (dest / ".git" / "objects" / "info" / "alternates").exists()

    def inodes(root):
        return {(p.stat().st_dev, p.stat().st_ino) for p in (root / ".git" / "objects").rglob("*") if p.is_file()}
    assert not inodes(dest) & (inodes(repo) | inodes(borrower))
    assert census.git(dest, "rev-parse", "refs/remotes/origin/main").strip() == main
    # Nothing it holds depends on another store: the source's objects can go.
    shutil.rmtree(repo / ".git" / "objects")
    assert census.git_ok(dest, "fsck", "--no-progress")


# The last two cases are CONTROLS: a non-empty LC_ALL disables PEP 538 locale
# coercion, so the child would see the parent's values even with no restore at
# all. They pin that the restore puts back what was set rather than inventing a value.
@pytest.mark.parametrize("extra", [{}, {"LC_CTYPE": "C"}, {"LC_CTYPE": "POSIX"}, {"LC_CTYPE": ""},
                                   {"LC_ALL": ""}, {"LC_ALL": "C"}, {"LC_ALL": "POSIX", "LC_CTYPE": "C"}],
                         ids=["unset", "ctype-C", "ctype-POSIX", "ctype-empty",
                              "all-empty", "control-all-C", "control-all-POSIX-ctype-C"])
def test_run_entries_gives_a_sandboxed_test_its_own_locale_and_no_stdin(tmp_path, extra):
    prefix = census.sandbox_prefix()
    assert prefix, "unshare refused: the sandbox cannot be tested here"
    env = {k: v for k, v in os.environ.items() if not k.startswith("LC_")} | {"LANG": "C"} | extra
    script = ('echo "ctype=${LC_CTYPE-unset}" "all=${LC_ALL-unset}"; '
              'read -r x; echo "read=$?"')
    entry = {"path": "t.sh", "kind": "bash", "command": ["bash", "-c", script]}
    # fd 0 holds a line while the census runs, so a test that inherited it would read it.
    r, w = os.pipe()
    os.write(w, b"x\n")
    os.close(w)
    saved = os.dup(0)
    os.dup2(r, 0)
    try:
        out = census.run_entries(tmp_path, [entry], env, prefix, 30)
    finally:
        os.dup2(saved, 0)
        os.close(saved)
        os.close(r)
    want = [f"ctype={extra.get('LC_CTYPE', 'unset')}", f"all={extra.get('LC_ALL', 'unset')}", "read=1"]
    assert out[0]["exit"] == 0 and out[0]["tail"].split("\n")[0].split(" ") + out[0]["tail"].split()[-1:] == want, out

