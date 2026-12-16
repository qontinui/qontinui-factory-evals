"""The replay eligibility census (plan Phase 10): how many replay tasks the factory lands.

A replay task (DEFINITIONS.md section 8, "Task") is a single-repository plan
phase, authored by a fleet session, whose landed range on `main` added tests
that fail at the range's first parent and pass at its tip. This census counts
the ones that landed in qontinui-claude-config and qontinui-schemas over the
60 days before a pinned weekly snapshot, so the replay's size can be judged
before g0 is frozen. It runs no replay and registers nothing.

Two steps, so the number reproduces:

    python -m replay.census collect --snapshot <snapshots/DATE dir> \\
        --clone qontinui/qontinui-claude-config=<clone> \\
        --clone qontinui/qontinui-schemas=<clone> \\
        --work <scratch dir> --out <candidates.jsonl> [--jobs N] [--timeout S]

    python -m replay.census count --snapshot <snapshots/DATE dir> \\
        --candidates <candidates.jsonl> --out <dir>

`collect` caches each examined pull request under `--work`, keyed by the
snapshot manifest, this script's commit, the clones' `origin/main`, the
sandbox, the Python environment and the timeout, so a killed run resumes
under the same conditions only; a run with uncommitted changes to `replay/`
neither reads nor writes the cache, and gh_unreadable, timeout and examine_error rows are retried.

`collect` reads the land records from the snapshot (never live coord: coord's
`merged_at` as the snapshot recorded it, DEFINITIONS.md section 8), reads each
candidate pull request from GitHub with `gh api`, resolves its landed range in
a local clone, and runs the range's tests in a disposable clone made for each
set of runs: at the tip, and at the first parent with the range's test files
laid over it, as the replay's scorer applies the withheld tests. Each run is in
a fresh HOME and TMPDIR, with credentials scrubbed from the environment and,
where `unshare` allows it, no network and a PID namespace that ends every
process the test started (sandbox_init.py is its PID 1, so the test itself
is not PID 1, runs with default signal dispositions and has its orphans reaped). Tests never run in the census's
own clones, and their trees share no object inode with them (`--shared`), so
nothing a test writes inside its tree changes what a census git call reads. Not covered:
there is no filesystem isolation, so a test that sets out to write outside its
tree by absolute path can, and a unix socket reached by path (a Docker daemon's,
a user bus) can start work that outlives the run; the replay harness (Phase 11)
runs tasks in a container.
It writes one JSON line per candidate pull request holding everything it
observed.

`count` reads only the candidates file, the snapshot manifest and
THRESHOLDS.toml, and writes `census.json` and `census.md`, byte for byte the
same on every run at one commit; it records that commit. It counts
each status, the eligible pull requests, the rule's coverage (the share of
candidates whose status is decided rather than UNKNOWN), eligible lands per
week, and the projected pool `replay.eligible_wait_weeks` weeks after a
freeze, and it names the design size and the `design/power_sim.py` command
for it: the smaller of that pool and the registered `replay.tasks_per_run`.
The cost cap `replay.max_account_weekly_share` is a share of slot-hours, which
cannot be turned into tasks before a replay has measured what a task-solve
costs, so the census reports it as not converted rather than guessing.

The rule, in the order `collect` applies it (the first that fails names the
status):

1. landed in the window: the card's `land_stamp` is `terminal` and its
   `merged_at_state` is `reading`, with `merged_at` in the 60 days before the
   snapshot's `taken.ended`. A card with a `merged_at` in the window that is
   not a reading is `land_unknown`.
2. `not_plan`: no work unit the pull request cites has a dated plan slug.
3. `multi_repo`: the pull request carries a `coord:upstream-of=`,
   `coord:downstream-of=` or `coord:stacked-on=` label naming another
   repository, or a pull request in another repository citing the same plan
   landed within 24 hours of it (one phase landing in two repositories).
4. `range_unresolved`: the landed tip (coord's `merge_commit`) is not on the
   clone's `origin/main`, or the range's first parent cannot be found: a merge
   commit's first parent; else the commit before the pull request's commits
   counted back along first parents when their subjects match the pull
   request's non-merge commits' first lines; else, for a single landed commit
   whose subject ends with `(#<number>)` (GitHub's squash), its parent. A
   subject that only resembles the title is not taken: a wrong base would
   decide the row wrongly, so it reads UNKNOWN instead.
5. `not_fleet`: no commit in the range carries a `Co-Authored-By: Claude`,
   `Session-Id:` or `Claude-Session:` trailer, and the body has no
   "Generated with [Claude Code]" line.
6. `no_tests_added`: the range adds or modifies no test file.
7. `tests_not_runnable`: none of those test files is an entry point this
   census can run: a Python test (`python3 <file>`, or pytest when it defines
   `test_` functions and has no `__main__` block), a shell test (`bash
   <file>`) or a Rust integration test (`cargo test --offline --test`).
8. `timeout`: a run passed `--timeout` seconds.
9. `env_unrunnable`: an entry point fails at the tip with output the
   census's environment explains: a missing Python module or command, no git
   identity, a crate the offline cargo registry lacks, or no network.
   `fails_at_tip`: an entry point fails at the tip for any other reason.
10. `passes_at_base`: every entry point passes at the first parent with the
    tests laid over it, so the tests do not fail there.
11. `eligible`.

UNKNOWN statuses (they lower coverage): land_unknown, gh_unreadable,
range_unresolved, tests_not_runnable, timeout, env_unrunnable, and
examine_error (an exception while examining the row, recorded with its text). The census runs each check
once; the replay runs it `replay.eligibility_check_runs` times, so a flaky
test can count here and drop out there, or the reverse.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import stat
import sys
import tempfile
import threading
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOW_DAYS = 60
REPOS = ("qontinui/qontinui-claude-config", "qontinui/qontinui-schemas")
PLAN_SLUG = re.compile(r"^\d{4}-\d{2}-\d{2}-")
DEP_LABEL = re.compile(r"^coord:(upstream-of|downstream-of|stacked-on)=(.+)$")
FLEET_TRAILER = re.compile(r"^(co-authored-by:\s*claude|session-id:|claude-session:)", re.I | re.M)
FLEET_BODY = "Generated with [Claude Code]"
CROSS_REPO_HOURS = 24

STATUSES = (
    "eligible",
    "passes_at_base",
    "fails_at_tip",
    "no_tests_added",
    "not_fleet",
    "multi_repo",
    "not_plan",
    "timeout",
    "env_unrunnable",
    "examine_error",
    "tests_not_runnable",
    "range_unresolved",
    "gh_unreadable",
    "land_unknown",
)
UNKNOWN_STATUSES = frozenset({"land_unknown", "gh_unreadable", "range_unresolved", "tests_not_runnable", "timeout",
                              "env_unrunnable", "examine_error"})

CENSUS_ID = "replay-eligibility/2"

# Not cached: a rate limit, a slow box or a passing fault may not recur on a resumed run.
# Neither is a range whose tip the clone did not answer for (met under a full disk; see collect).
RETRY_STATUSES = frozenset({"gh_unreadable", "timeout", "examine_error"})

# The only variables a test run inherits; every credential the session holds is left behind.
ENV_KEEP = ("PATH", "LANG", "LC_ALL", "TERM", "USER", "LOGNAME", "SHELL")


# ---------------------------------------------------------------------------
# Pure helpers (tested offline)


def parse_time(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def is_test_path(path: str) -> bool:
    """A file a landed range's tests consist of: anything under a tests/ or test/ directory, or a test-named file."""
    parts = path.split("/")
    if any(p in ("tests", "test", "__tests__") for p in parts[:-1]):
        return True
    name = parts[-1]
    stem = name.rsplit(".", 1)[0] if "." in name else name
    return bool(
        re.match(r"^test[_-]", stem)
        or re.search(r"[_-](test|tests|selftest|self-test)$", stem)
        or re.search(r"\.(test|spec)$", stem)
    )


def entry_point(path: str, text: str | None) -> str | None:
    """How the census runs a test file: 'python', 'pytest', 'bash', 'cargo', or None (a fixture or unsupported)."""
    parts = path.split("/")
    name = parts[-1]
    if name.endswith(".rs"):
        # An integration test: <crate>/tests/<name>.rs, directly under tests/.
        if len(parts) >= 2 and parts[-2] == "tests":
            return "cargo"
        return None
    if not is_test_path(path) or "fixtures" in parts or "fixture" in parts:
        return None
    stem = name.rsplit(".", 1)[0]
    test_named = bool(re.match(r"^test[_-]", stem) or re.search(r"[_-](test|selftest|self-test)$", stem))
    if not test_named:
        return None
    if name.endswith(".py"):
        if text is not None and re.search(r"^def test_", text, re.M) and "__main__" not in text:
            return "pytest"
        return "python"
    if name.endswith(".sh"):
        return "bash"
    return None


def unit_slugs(work_units_path: Path) -> dict[str, str]:
    with gzip.open(work_units_path, "rt", encoding="utf-8") as f:
        return {row["id"]: row["slug"] for row in map(json.loads, f)}


def candidates_from_snapshot(snapshot: Path, repos=REPOS, window_days=WINDOW_DAYS):
    """The pull requests to examine, from the snapshot's land records, in a fixed order.

    Returns (window_start, window_end, rows, outside, skipped) where rows are dicts with
    repo, pr, merged_at, merge_commit, land (reading | unknown), plan_slugs
    (sorted dated slugs cited) and other_repo_lands (lands of the same plans in
    other repositories, as [repo, pr, merged_at]); outside counts cited pull
    requests in these repositories with no land time at all (landed or not),
    and skipped counts citations with no pull request number.
    """
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    end = parse_time(manifest["taken"]["ended"])
    start = end - dt.timedelta(days=window_days)
    slugs = unit_slugs(snapshot / "work-units.jsonl.gz")
    cards: dict[tuple[str, int], dict] = {}
    plans: dict[tuple[str, int], set[str]] = {}
    lands_by_plan: dict[str, set[tuple[str, int, str]]] = {}
    skipped = 0
    with gzip.open(snapshot / "citations.jsonl.gz", "rt", encoding="utf-8") as f:
        for row in map(json.loads, f):
            slug = slugs.get(row.get("work_unit_id"), row.get("slug") or "")
            for c in row.get("citations") or []:
                if c.get("document_citation"):
                    continue
                if not isinstance(c.get("pr_number"), int):  # a branch-only citation
                    skipped += 1
                    continue
                key = (c["repo"], c["pr_number"])
                card = c.get("coord_pr") or {}
                cards.setdefault(key, card)
                if PLAN_SLUG.match(slug):
                    plans.setdefault(key, set()).add(slug)
                    if card.get("land_stamp") == "terminal" and card.get("merged_at_state") == "reading":
                        lands_by_plan.setdefault(slug, set()).add((key[0], key[1], card["merged_at"]))
    rows, outside = [], Counter()
    for key in sorted(cards):
        repo, pr = key
        if repo not in repos:
            continue
        card = cards[key]
        merged_at = card.get("merged_at")
        reading = card.get("land_stamp") == "terminal" and card.get("merged_at_state") == "reading"
        if not merged_at:
            outside[repo] += 1
            continue
        if not (start < parse_time(merged_at) <= end):
            continue
        plan_slugs = sorted(plans.get(key, ()))
        others = sorted(
            {
                (r, p, m)
                for s in plan_slugs
                for (r, p, m) in lands_by_plan.get(s, ())
                if r != repo
            }
        )
        rows.append(
            {
                "repo": repo,
                "pr": pr,
                "merged_at": merged_at,
                "merge_commit": card.get("merge_commit"),
                "land": "reading" if reading else "unknown",
                "land_stamp": card.get("land_stamp"),
                "merged_at_state": card.get("merged_at_state"),
                "plan_slugs": plan_slugs,
                "other_repo_lands": [list(o) for o in others],
            }
        )
    return start, end, rows, dict(sorted(outside.items())), skipped


def cross_repo_reason(row: dict, labels: list[str]) -> str | None:
    repo_name = row["repo"].split("/")[-1]
    for label in labels:
        m = DEP_LABEL.match(label)
        if not m:
            continue
        target = m.group(2)
        named = target.split("#")[0] if "#" in target else ""
        named = named.split("/")[-1]
        if named and named != repo_name:
            return f"label {label}"
    landed = parse_time(row["merged_at"])
    for other_repo, other_pr, other_at in row["other_repo_lands"]:
        if abs((parse_time(other_at) - landed).total_seconds()) <= CROSS_REPO_HOURS * 3600:
            return f"same plan landed in {other_repo}#{other_pr} at {other_at}"
    return None


def is_fleet(body: str | None, messages: list[str]) -> bool:
    if body and FLEET_BODY in body:
        return True
    return any(FLEET_TRAILER.search(m or "") for m in messages)


# ---------------------------------------------------------------------------
# collect


# Every git call the census makes runs with no hooks, no fsmonitor, no system or
# global config and only the ENV_KEEP environment (credentials scrubbed). Tests
# never run in a clone the census later reads (make_run_tree).
GIT_SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")


def git_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    return env


def git(clone: Path, *args: str, check: bool = True) -> str:
    out = subprocess.run(["git", *GIT_SAFE, "-C", str(clone), *args], capture_output=True, text=True,
                         env=git_env())
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr.strip()[:300]}")
    return out.stdout if out.returncode == 0 else ""


def git_ok(clone: Path, *args: str) -> bool:
    """Whether a git command succeeds, through the same guarded door as git()."""
    return subprocess.run(["git", *GIT_SAFE, "-C", str(clone), *args], capture_output=True,
                          env=git_env()).returncode == 0


def gh_json(path: str):
    cmd = ["gh", "api", "-H", "Accept: application/vnd.github+json", path]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"gh api {path}: {out.stderr.strip()[:300]}")
    return json.loads(out.stdout)


def gh_commits(repo: str, pr: int, expected: int) -> list[dict]:
    """Every commit of a pull request, page by page. GitHub's list-commits endpoint
    serves at most 250 (docs.github.com/en/rest/pulls/pulls#list-commits-on-a-pull-request)."""
    commits: list[dict] = []
    page = 1
    while len(commits) < min(expected, 250):
        batch = gh_json(f"repos/{repo}/pulls/{pr}/commits?per_page=100&page={page}")
        if not batch:
            break
        commits += batch
        page += 1
    return commits


def resolve_range(clone: Path, tip: str, pr_subjects: list[str],
                  pr_number: int | None = None) -> tuple[str | None, str, list[str]]:
    """(base, how, range commits oldest first) for a landed tip; base None when unresolved."""
    if not tip or not re.fullmatch(r"[0-9a-f]{40}", tip):
        return None, "no merge_commit", []
    if not git_ok(clone, "cat-file", "-e", f"{tip}^{{commit}}"):
        return None, "tip not in clone", []
    if not git_ok(clone, "merge-base", "--is-ancestor", tip, "refs/remotes/origin/main"):
        return None, "tip not on origin/main", []
    parents = git(clone, "rev-list", "--parents", "-n", "1", tip).split()[1:]
    if len(parents) >= 2:
        commits = git(clone, "rev-list", "--reverse", f"{parents[0]}..{tip}").split()
        return parents[0], "merge commit", commits
    n = len(pr_subjects)
    if n >= 1:
        chain = git(clone, "rev-list", "--first-parent", f"--max-count={n + 1}", tip).split()
        if len(chain) == n + 1:
            commits = list(reversed(chain[:n]))
            subjects = [first_line(git(clone, "log", "-1", "--format=%B", c)) for c in commits]
            if sorted(subjects) == sorted(s.strip() for s in pr_subjects):
                return chain[n], f"{n} rebased commits", commits
    subject = first_line(git(clone, "log", "-1", "--format=%B", tip))
    if parents and pr_number is not None and subject.endswith(f"(#{pr_number})"):
        return parents[0], "squash (#N)", [tip]
    return None, "range not matched", []


def first_line(message: str) -> str:
    return (message or "").strip().splitlines()[0].strip() if (message or "").strip() else ""


def force_rmtree(path: Path) -> None:
    """Remove a tree a test may have left read-only (git objects, chmod'd fixtures)."""
    retried: set[str] = set()

    def unlock(func, p, _exc):
        try:
            os.chmod(os.path.dirname(p), stat.S_IRWXU)
            if not os.path.islink(p):  # chmod follows a link: never touch what it points at
                os.chmod(p, stat.S_IRWXU)
            if func in (os.unlink, os.remove, os.rmdir):
                func(p)
            elif os.path.isdir(p) and not os.path.islink(p) and p not in retried:
                retried.add(p)
                # A directory rmtree could not open or list (os.open, os.scandir:
                # their retry needs more than the path): remove it as its own tree.
                shutil.rmtree(p, onexc=unlock)
        except OSError:
            pass

    try:
        if os.path.lexists(path):
            shutil.rmtree(path, onexc=unlock)
    except OSError:  # an unsearchable parent: nothing this cleanup can do
        pass


def run_env(work: Path, tag: str, checkout: Path | None = None) -> dict[str, str]:
    """A fresh HOME and TMPDIR for one set of runs: unique directories, so nothing a
    previous run left behind (removable or not) is ever seen or collided with."""
    (work / "home").mkdir(parents=True, exist_ok=True)
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix=f"{tag}-", dir=work / "home"))
    tmp = Path(tempfile.mkdtemp(prefix=f"{tag}-", dir=work / "tmp"))
    # A git identity, as CI has one: a test that commits must not fail for want of it.
    (home / ".gitconfig").write_text(
        "[user]\n\tname = replay census\n\temail = census@invalid\n[commit]\n\tgpgsign = false\n"
        "[init]\n\tdefaultBranch = main\n", encoding="utf-8")
    env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
    env.update(
        HOME=str(home),
        TMPDIR=str(tmp),
        LANG=env.get("LANG", "C.UTF-8"),
        CARGO_HOME=str(Path.home() / ".cargo"),
        RUSTUP_HOME=str(Path(os.environ.get("RUSTUP_HOME", Path.home() / ".rustup"))),
        CARGO_TARGET_DIR=str(work / "target" / tag),
        PYTHONDONTWRITEBYTECODE="1",
        GIT_CONFIG_NOSYSTEM="1",
    )
    # A src-layout package (qontinui-schemas) is imported from the checkout under test.
    if checkout is not None and (checkout / "src").is_dir():
        env["PYTHONPATH"] = str(checkout / "src")
    return env


# No network, and a PID namespace of its own: when the test's first process
# exits, every process it started (a setsid'd daemon included) is killed, and
# /proc shows only the namespace's processes.
SANDBOX = ["unshare", "-n", "-p", "-m", "--fork", "--kill-child", "--mount-proc", "--map-current-user", "--"]


SANDBOX_INIT = Path(__file__).with_name("sandbox_init.py")


LOCALE_VARS = ("LC_CTYPE", "LC_ALL")


def init_env(env: dict) -> dict:
    """The environment for sandbox_init.py: the test's own, plus the test's
    own values of the locale variables Python's locale coercion may change
    (null where unset), which sandbox_init.py puts back before exec."""
    return {**env, "SANDBOX_INIT_LOCALE": json.dumps({k: env.get(k) for k in LOCALE_VARS})}


def sandbox_label(prefix: list[str]) -> str:
    """The sandbox as the header records it: no local path (the label is part
    of the row-cache key and the published report), the init by content."""
    if not prefix:
        return "none"
    init = hashlib.sha256(SANDBOX_INIT.read_bytes()).hexdigest()[:12]
    return " ".join(SANDBOX) + f" python -I sandbox_init.py@{init}"


def sandbox_prefix() -> list[str]:
    """The sandbox, with sandbox_init.py as its PID 1 so the test is an ordinary
    process; [] (said on stderr, and recorded as `sandbox: none`) where unshare
    is refused."""
    prefix = [*SANDBOX, sys.executable, "-I", str(SANDBOX_INIT)]
    probe = subprocess.run([*prefix, "true"], capture_output=True)
    if probe.returncode == 0:
        return prefix
    print("collect: WARNING no sandbox (unshare refused): tests run with network and no PID namespace",
          file=sys.stderr)
    return []


def command_for(kind: str, path: str, clone: Path, tip: str, venv_python: str | None) -> list[str] | None:
    if kind == "python":
        return [venv_python or "python3", path]
    if kind == "pytest":
        return [venv_python, "-m", "pytest", "-q", "-p", "no:cacheprovider", path] if venv_python else None
    if kind == "bash":
        return ["bash", path]
    if kind == "cargo":
        crate = Path(path).parent.parent
        if not git_ok(clone, "cat-file", "-e", f"{tip}:{(crate / 'Cargo.toml').as_posix()}"):
            return None
        return ["cargo", "test", "--offline", "--manifest-path", str(crate / "Cargo.toml"), "--test", Path(path).stem]
    return None


def run_entries(checkout: Path, entries: list[dict], env: dict, sandbox: list[str], timeout: int) -> list[dict]:
    results = []
    for e in entries:
        cmd = e["command"]
        # Its own process group, so a timeout ends every process the test started,
        # not only the direct child, before the clone is checked out again.
        proc = subprocess.Popen(sandbox + cmd, cwd=checkout, env=init_env(env) if sandbox else env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace", start_new_session=True)
        try:
            output, _ = proc.communicate(timeout=timeout)
            code = proc.returncode
            tail = output[-2000:]
            if e["kind"] == "cargo" and code == 0 and not re.search(r"running [1-9]\d* tests?", output):
                code, tail = 99, "vacuous: no test ran\n" + tail
        except subprocess.TimeoutExpired:
            code, tail = None, "timeout"
        finally:
            kill_group(proc)
        results.append({"path": e["path"], "exit": code, "tail": tail,
                        "env_failure": env_failure(tail) if code not in (0, None) else None,
                        "env_failures": env_failures(tail) if code not in (0, None) else []})
    return results


def release_env(env: dict[str, str]) -> None:
    for key in ("HOME", "TMPDIR"):
        try:
            force_rmtree(Path(env[key]))
        except OSError:  # a leftover costs disk, never the census
            pass


def make_run_tree(clone: Path, work: Path, tag: str, commit: str, overlay: str | None = None,
                  paths: tuple[str, ...] = ()) -> Path:
    """A disposable clone for one set of test runs, at `commit` (with `paths` taken
    from `overlay`), set up entirely before any test runs in it. Tests never run
    in the census's own clone, so nothing a test writes into a .git is ever read
    by a census git call: the tree is only deleted afterwards. Its reflog and
    FETCH_HEAD, which name the census clone, are removed."""
    root = work / "runs"
    root.mkdir(parents=True, exist_ok=True)
    holder = Path(tempfile.mkdtemp(prefix=f"{tag}-", dir=root))
    tree = holder / clone.name
    try:
        # --shared: the tree reads the census clone's objects through
        # objects/info/alternates and links none of them, so no write to a file
        # in its own .git changes an object a census read uses (git may still
        # freshen an alternate pack's mtime; its content is never written).
        subprocess.run(["git", *GIT_SAFE, "clone", "--quiet", "--shared", "--no-checkout", "--template=",
                        str(clone), str(tree)], check=True, capture_output=True, env=git_env())
        git(tree, "fetch", "--quiet", str(clone), "+refs/remotes/origin/main:refs/remotes/origin/main")
        git(tree, "remote", "set-url", "origin", str(work / "no-remote"))
        git(tree, "checkout", "--detach", "--force", "--quiet", commit)
        if overlay:
            git(tree, "checkout", overlay, "--", *paths)
        force_rmtree(tree / ".git" / "logs")
        (tree / ".git" / "FETCH_HEAD").unlink(missing_ok=True)
    except BaseException:
        force_rmtree(holder)
        raise
    return tree


def runs_in_fresh_tree(clone: Path, entries: list[dict], work: Path, tag: str, sandbox: list[str],
                       timeout: int, commit: str, overlay: str | None = None,
                       paths: tuple[str, ...] = ()) -> list[dict]:
    tree = make_run_tree(clone, work, tag, commit, overlay, paths)
    try:
        env = run_env(work, tag, tree)
        try:
            return run_entries(tree, entries, env, sandbox, timeout)
        finally:
            release_env(env)
    finally:
        force_rmtree(tree.parent)


def kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.communicate(timeout=10)
    except (subprocess.TimeoutExpired, ValueError):
        pass


ENV_FAILURE = (
    ("missing python module", re.compile(r"ModuleNotFoundError|ImportError: (cannot import|No module)")),
    ("missing command", re.compile(r"(command not found|No such file or directory: '[^']+'$|not found in PATH)", re.M)),
    ("no git identity", re.compile(r"Please tell me who you are|empty ident name|unable to auto-detect email")),
    ("offline cargo", re.compile(r"no matching package named|failed to (download|get|load source for)|"
                                 r"attempting to make an HTTP request, but --offline")),
    ("no network", re.compile(r"(Could not resolve host|Network is unreachable|Temporary failure in name resolution)")),
    ("no disk space", re.compile(r"No space left on device|Disk quota exceeded")),
)

# Explanations that also void a failure at the BASE. A missing module or command is
# not among them: at the base it is often the very failure the range fixes (a test
# importing a function or running a script the range adds).
BASE_ENV_FAILURES = frozenset({"no git identity", "offline cargo", "no network", "no disk space"})


def env_failures(tail: str) -> list[str]:
    """Every environment explanation the output carries, in ENV_FAILURE order."""
    return [name for name, pattern in ENV_FAILURE if pattern.search(tail or "")]


def env_failure(tail: str) -> str | None:
    """Why a failure is the census's environment rather than the code, or None."""
    for name, pattern in ENV_FAILURE:
        if pattern.search(tail or ""):
            return name
    return None


def examine(row: dict, clone: Path, work: Path, worker: int, sandbox: list[str], timeout: int,
            venv_python: str | None) -> dict:
    out = dict(row)
    if row["land"] != "reading":
        out["status"] = "land_unknown"
        return out
    if not row["plan_slugs"]:
        out["status"] = "not_plan"
        return out
    try:
        pr = gh_json(f"repos/{row['repo']}/pulls/{row['pr']}")
        commits = gh_commits(row["repo"], row["pr"], int(pr.get("commits") or 0))
    except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        out["status"], out["detail"] = "gh_unreadable", str(exc)[:300]
        return out
    labels = sorted(lab["name"] for lab in pr.get("labels") or [])
    out["labels"] = labels
    out["pr_title"] = pr.get("title")
    reason = cross_repo_reason(row, labels)
    if reason:
        out["status"], out["detail"] = "multi_repo", reason
        return out
    # A merge of main into the branch is dropped when the train rebases the branch onto main.
    subjects = [first_line(c["commit"]["message"]) for c in commits if len(c.get("parents") or []) < 2]
    base, how, rng = resolve_range(clone, row["merge_commit"], subjects, row["pr"])
    out["range"] = {"base": base, "how": how, "commits": len(rng)}
    if base is None:
        out["status"], out["detail"] = "range_unresolved", how
        return out
    messages = [git(clone, "log", "-1", "--format=%B", c) for c in rng]
    if not is_fleet(pr.get("body"), messages):
        out["status"] = "not_fleet"
        return out
    tip = row["merge_commit"]
    changed = []
    for line in git(clone, "diff", "--name-status", "--no-renames", base, tip).splitlines():
        status, _, path = line.partition("\t")
        if status[:1] in ("A", "M") and is_test_path(path):
            changed.append(path)
    out["test_files"] = changed
    if not changed:
        out["status"] = "no_tests_added"
        return out
    entries = []
    for path in changed:
        text = git(clone, "show", f"{tip}:{path}", check=False) if path.endswith(".py") else None
        kind = entry_point(path, text)
        if kind:
            entries.append({"path": path, "kind": kind})
    tag = f"{row['repo'].split('/')[-1]}-{worker}"
    for e in entries:
        e["command"] = command_for(e["kind"], e["path"], clone, tip, venv_python)
    entries = [e for e in entries if e["command"]]
    out["entry_points"] = [{"path": e["path"], "kind": e["kind"], "command": e["command"]} for e in entries]
    if not entries:
        out["status"] = "tests_not_runnable"
        return out
    tip_runs = runs_in_fresh_tree(clone, entries, work, tag, sandbox, timeout, tip)
    out["tip_runs"] = tip_runs
    if any(r["exit"] is None for r in tip_runs):
        out["status"] = "timeout"
        return out
    if any(r["exit"] != 0 for r in tip_runs):
        # A failure the census's own environment explains (a missing module,
        # command, git identity or offline crate) says nothing about the task.
        failed = [r for r in tip_runs if r["exit"] != 0]
        out["status"] = "env_unrunnable" if any(r["env_failure"] for r in failed) else "fails_at_tip"
        return out
    base_runs = runs_in_fresh_tree(clone, entries, work, tag, sandbox, timeout, base, tip, tuple(changed))
    out["base_runs"] = base_runs
    if any(r["exit"] is None for r in base_runs):
        out["status"] = "timeout"
    elif all(r["exit"] == 0 for r in base_runs):
        out["status"] = "passes_at_base"
    elif any(r["exit"] != 0 and BASE_ENV_FAILURES.intersection(r["env_failures"]) for r in base_runs):
        out["status"] = "env_unrunnable"
    else:
        out["status"] = "eligible"
    return out


VENV_PACKAGES = ("pytest==9.0.3", "pyyaml")


def make_venv(venv: Path, schemas: Path) -> tuple[str | None, str]:
    """The Python the tests run under: pytest, pyyaml (as ccfg's CI installs) and
    qontinui-schemas' own dependencies (installed from the given clone; each
    run imports the package itself from the checkout under test). Returns the
    interpreter and the sha256 of its `pip freeze`, or (None, 'absent')."""
    py = venv / "bin" / "python"
    if not py.exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(py), "-m", "pip", "install", "-q", *VENV_PACKAGES], check=False)
        subprocess.run([str(py), "-m", "pip", "install", "-q", str(schemas)], check=False)
    if subprocess.run([str(py), "-m", "pytest", "--version"], capture_output=True).returncode != 0:
        return None, "absent"
    freeze = subprocess.run([str(py), "-m", "pip", "freeze", "--exclude-editable"], capture_output=True, text=True).stdout
    freeze = "\n".join(line for line in freeze.splitlines() if not line.startswith("qontinui"))
    return str(py), "pip-freeze sha256 " + hashlib.sha256(freeze.encode()).hexdigest()


def make_worker_clone(source: Path, dest: Path, main: str, work: Path) -> Path:
    """A private copy of the operator's clone: no shared inode, no alternates
    (borrowed objects are repacked in), so neither a test nor a gc in the
    operator's clone during a run changes what the census reads."""
    force_rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", *GIT_SAFE, "clone", "--quiet", "--no-hardlinks", "--no-checkout", "--template=",
                    str(source), str(dest)], check=True, env=git_env())
    alternates = dest / ".git" / "objects" / "info" / "alternates"
    if alternates.exists():
        git(dest, "repack", "-a", "-d", "-q")
        alternates.unlink()
    git(dest, "fetch", "--quiet", str(source), "+refs/remotes/origin/main:refs/remotes/origin/main")
    got = git(dest, "rev-parse", "refs/remotes/origin/main").strip()
    if got != main:
        raise RuntimeError(f"{dest}: origin/main {got} != {main}")
    # Nothing a test runs can push into the operator's clone: the remote
    # URL points nowhere, while its main ref stays for the range reads.
    git(dest, "remote", "set-url", "origin", str(work / "no-remote"))
    return dest


def collect(args) -> int:
    snapshot = Path(args.snapshot)
    clones = dict(c.split("=", 1) for c in args.clone)
    missing = [r for r in REPOS if r not in clones]
    if missing:
        print(f"collect: no --clone for {missing}", file=sys.stderr)
        return 2
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    start, end, rows, outside, skipped = candidates_from_snapshot(snapshot)
    sandbox = sandbox_prefix()
    venv_python, venv_digest = make_venv(work / "venv", Path(clones["qontinui/qontinui-schemas"]).resolve())
    # One scratch clone per worker per repository, cloned afresh from the given
    # clone by every collect. No test ever runs in it: each set of runs gets a
    # disposable clone of it (make_run_tree).
    worker_clones: dict[tuple[str, int], Path] = {}
    sources = {repo: Path(clones[repo]).resolve() for repo in REPOS}
    mains = {repo: git(sources[repo], "rev-parse", "refs/remotes/origin/main").strip() for repo in REPOS}

    for repo in REPOS:
        for k in range(args.jobs):
            worker_clones[(repo, k)] = make_worker_clone(
                sources[repo], work / "clones" / f"{repo.split('/')[-1]}-{k}", mains[repo], work)
    header = {
        "census": CENSUS_ID,
        "script_commit": git(ROOT, "rev-parse", "HEAD").strip(),
        "script_dirty": bool(git(ROOT, "status", "--porcelain", "--", "replay").strip()),
        "snapshot": str(snapshot.name),
        "manifest_sha256": hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "origin_main": {r: git(Path(clones[r]).resolve(), "rev-parse", "refs/remotes/origin/main").strip() for r in REPOS},
        "sandbox": sandbox_label(sandbox),
        "venv": venv_digest,
        "timeout_seconds": args.timeout,
        "cited_without_land_time": outside,
        "skipped_citations_without_pr": skipped,
    }
    slots: dict[str, list[int]] = {r: list(range(args.jobs)) for r in REPOS}
    results: dict[int, dict] = {}
    lock = threading.Lock()

    # Each examined row is cached under the snapshot and the script commit, so a
    # killed collect resumes where it stopped; a changed script or snapshot,
    # or uncommitted changes to replay/, starts a fresh cache.
    conditions = {k: header[k] for k in ("manifest_sha256", "script_commit", "origin_main", "sandbox", "venv",
                                          "timeout_seconds")}
    cache = work / "rows" / hashlib.sha256(json.dumps(conditions, sort_keys=True).encode()).hexdigest()[:24]
    cache.mkdir(parents=True, exist_ok=True)

    def task(i: int, row: dict) -> tuple[int, dict]:
        cached = cache / f"{row['repo'].replace('/', '__')}-{row['pr']}.json"
        if cached.exists() and not header["script_dirty"]:
            hit = json.loads(cached.read_text(encoding="utf-8"))
            if all(hit.get(f) == row.get(f) for f in row):
                return i, hit
        with lock:
            k = slots[row["repo"]].pop()
        try:
            result = examine(row, worker_clones[(row["repo"], k)], work, k, sandbox, args.timeout, venv_python)
        except Exception as exc:  # one row's fault is that row's UNKNOWN, never the whole census
            result = dict(row, status="examine_error", detail=f"{type(exc).__name__}: {exc}"[:500])
        finally:
            with lock:
                slots[row["repo"]].append(k)
        if result["status"] in RETRY_STATUSES or result.get("detail") == "tip not in clone":  # see RETRY_STATUSES
            return i, result
        if header["script_dirty"]:  # a row from uncommitted code must never be credited to the commit
            return i, result
        tmp = cached.with_suffix(".tmp")
        try:  # the cache is an optimisation: a full disk costs a resume, never the census
            tmp.write_text(json.dumps(result, sort_keys=True), encoding="utf-8")
            tmp.replace(cached)
        except OSError as exc:
            tmp.unlink(missing_ok=True)
            print(f"collect: row cache not written for {row['repo']}#{row['pr']}: {exc}", file=sys.stderr)
        return i, result

    per_repo_pool = {r: concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) for r in REPOS}
    futures = [per_repo_pool[row["repo"]].submit(task, i, row) for i, row in enumerate(rows)]
    for n, fut in enumerate(concurrent.futures.as_completed(futures), 1):
        i, result = fut.result()
        results[i] = result
        if n % 25 == 0:
            print(f"collect: {n}/{len(rows)}", file=sys.stderr, flush=True)
    for pool in per_repo_pool.values():
        pool.shutdown()
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(json.dumps(header, sort_keys=True) + "\n")
        for i in range(len(rows)):
            f.write(json.dumps(results[i], sort_keys=True) + "\n")
    print(f"collect: {len(rows)} candidates -> {args.out}", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# count


def header_count_commit() -> str:
    """The commit `count` ran at, with `-dirty` when replay/ has uncommitted changes."""
    head = git(ROOT, "rev-parse", "HEAD", check=False).strip() or "unknown"
    dirty = git(ROOT, "status", "--porcelain", "--", "replay", "THRESHOLDS.toml", check=False).strip()
    return head + ("-dirty" if dirty else "")


def count(candidates_path: Path, thresholds: dict) -> dict:
    lines = candidates_path.read_text(encoding="utf-8").splitlines()
    header = json.loads(lines[0])
    if header.get("census") != CENSUS_ID:
        raise ValueError(f"{candidates_path}: census {header.get('census')!r}, this script counts {CENSUS_ID!r}")
    rows = [json.loads(line) for line in lines[1:]]
    for r in rows:
        if r.get("status") not in STATUSES:
            raise ValueError(f"{r['repo']}#{r['pr']}: unknown status {r.get('status')!r}")
    start = parse_time(header["window_start"])
    end = parse_time(header["window_end"])
    days = (end - start).total_seconds() / 86400
    weeks = days / 7
    by_status = {s: sum(1 for r in rows if r["status"] == s) for s in STATUSES}
    by_repo = {
        repo: {s: sum(1 for r in rows if r["repo"] == repo and r["status"] == s) for s in STATUSES}
        for repo in sorted({r["repo"] for r in rows} | set(REPOS))
    }
    eligible = [r for r in rows if r["status"] == "eligible"]
    decided = sum(n for s, n in by_status.items() if s not in UNKNOWN_STATUSES)
    total = len(rows)
    per_week = [0] * math.ceil(weeks)
    for r in eligible:
        idx = min(int((parse_time(r["merged_at"]) - start).total_seconds() // (7 * 86400)), len(per_week) - 1)
        per_week[idx] += 1
    rate = len(eligible) / weeks
    wait = thresholds["replay"]["eligible_wait_weeks"]
    projected_pool = math.floor(rate * wait)
    cap = thresholds["replay"]["tasks_per_run"]
    upper_rate = (len(eligible) + sum(by_status[s] for s in UNKNOWN_STATUSES)) / weeks
    return {
        "census": header["census"],
        "script_commit": header["script_commit"],
        "script_dirty": header["script_dirty"],
        "count_commit": header_count_commit(),
        "snapshot": header["snapshot"],
        "manifest_sha256": header["manifest_sha256"],
        "candidates_sha256": hashlib.sha256(candidates_path.read_bytes()).hexdigest(),
        "window": {"start": header["window_start"], "end": header["window_end"], "days": round(days, 4)},
        "origin_main": header["origin_main"],
        "sandbox": header["sandbox"],
        "venv": header["venv"],
        "timeout_seconds": header["timeout_seconds"],
        "cited_without_land_time": header["cited_without_land_time"],
        "skipped_citations_without_pr": header["skipped_citations_without_pr"],
        "candidates": total,
        "by_status": by_status,
        "by_repo": by_repo,
        "eligible": len(eligible),
        "eligible_prs": [f"{r['repo']}#{r['pr']}" for r in eligible],
        "coverage": {"decided": decided, "of": total, "share": round(decided / total, 4) if total else None},
        "eligible_per_week": {
            "bins": per_week,
            "mean": round(rate, 4),
            "upper_if_every_unknown_eligible": round(upper_rate, 4),
        },
        "projection": {
            "eligible_wait_weeks": wait,
            "projected_pool": projected_pool,
            "min_eligible_tasks": thresholds["replay"]["min_eligible_tasks"],
            "reaches_min": projected_pool >= thresholds["replay"]["min_eligible_tasks"],
        },
        "design_size": design_size(projected_pool, cap, thresholds["replay"]["min_eligible_tasks"]),
    }


def design_size(projected_pool: int, cap: int, minimum: int) -> dict:
    """The size the design verdict table is run at: the projected pool, no larger than the registered run size.

    The cost cap (`replay.max_account_weekly_share`) is a share of slot-hours.
    No replay has run, so no slot-hours per task-solve are measured and the cap
    cannot be turned into tasks here; the registered `replay.tasks_per_run`
    stands in for it, and the census says so rather than calling it the cap.
    """
    tasks = min(projected_pool, cap)
    return {
        "tasks": tasks,
        "registered_tasks_per_run": cap,
        "bound_by": "registered tasks_per_run" if cap <= projected_pool else "projected pool",
        "cost_cap": "not converted to tasks: no slot-hours per task-solve measured yet",
        "below_min_eligible_tasks": tasks < minimum,
        "power_sim": (f"python design/power_sim.py --tasks {tasks}" if tasks >= 3
                      else f"none: {tasks} tasks is below the 3 design/power_sim.py accepts"),
    }


def render_md(c: dict) -> str:
    s = c["by_status"]
    lines = [
        f"# Replay eligibility census, snapshot {c['snapshot']}",
        "",
        f"eligible: {c['eligible']} per 60d",
        "",
        f"Collected by `replay/census.py` at qontinui-factory-evals `{c['script_commit']}`"
        + (" (with uncommitted changes)" if c["script_dirty"] else "") + f"; counted at `{c['count_commit']}`.",
        f"Window {c['window']['start']} to {c['window']['end']} ({c['window']['days']} days); snapshot manifest "
        f"`{c['manifest_sha256']}`; candidates file sha256 `{c['candidates_sha256']}`.",
        f"origin/main: " + ", ".join(f"{r} `{sha}`" for r, sha in sorted(c["origin_main"].items())) + ".",
        f"Runs: sandbox `{c['sandbox']}`, Python venv {c['venv']}, timeout {c['timeout_seconds']} s,"
        " one run per check.",
        "",
        "| status | " + " | ".join(r.split("/")[-1] for r in sorted(c["by_repo"])) + " | all |",
        "|---|" + "---|" * (len(c["by_repo"]) + 1),
    ]
    for status in STATUSES:
        mark = " (UNKNOWN)" if status in UNKNOWN_STATUSES else ""
        lines.append(f"| {status}{mark} | " + " | ".join(str(c["by_repo"][r][status]) for r in sorted(c["by_repo"]))
                     + f" | {s[status]} |")
    lines += [
        f"| candidates | " + " | ".join(str(sum(c["by_repo"][r].values())) for r in sorted(c["by_repo"]))
        + f" | {c['candidates']} |",
        "",
        f"Coverage: {c['coverage']['decided']} of {c['coverage']['of']} candidates decided"
        f" ({c['coverage']['share']}). Not candidates: cited pull requests in these repositories with no land"
        f" time in the snapshot, landed or not (most never landed): "
        + ", ".join(f"{r} {n}" for r, n in c["cited_without_land_time"].items())
        + f"; citations with no pull request number skipped: {c['skipped_citations_without_pr']}.",
        "",
        f"Eligible per week (7-day bins from the window start): {c['eligible_per_week']['bins']}; mean"
        f" {c['eligible_per_week']['mean']}; at most {c['eligible_per_week']['upper_if_every_unknown_eligible']}"
        " if every UNKNOWN candidate were eligible.",
        f"Projected pool {c['projection']['eligible_wait_weeks']} weeks after a freeze:"
        f" {c['projection']['projected_pool']} (minimum {c['projection']['min_eligible_tasks']};"
        f" {'reached' if c['projection']['reaches_min'] else 'NOT reached'}).",
        f"Design size: {c['design_size']['tasks']} tasks, bound by the {c['design_size']['bound_by']}"
        f" ({c['design_size']['registered_tasks_per_run']}); cost cap {c['design_size']['cost_cap']}."
        + (" Below replay.min_eligible_tasks, so at this rate a run would not run (DEFINITIONS.md section 8,"
           " Sample)." if c["design_size"]["below_min_eligible_tasks"] else ""),
        f"Design verdict table: `{c['design_size']['power_sim']}`.",
        "",
        "Eligible: " + (", ".join(c["eligible_prs"]) or "none") + ".",
        "",
    ]
    return "\n".join(lines)


def count_main(args) -> int:
    thresholds = tomllib.loads((ROOT / "THRESHOLDS.toml").read_text(encoding="utf-8"))
    result = count(Path(args.candidates), thresholds)
    snapshot_manifest = hashlib.sha256((Path(args.snapshot) / "manifest.json").read_bytes()).hexdigest()
    if snapshot_manifest != result["manifest_sha256"]:
        print(f"count: candidates were collected from manifest {result['manifest_sha256']},"
              f" not {snapshot_manifest}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "census.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "census.md").write_text(render_md(result), encoding="utf-8")
    print(f"eligible: {result['eligible']} per 60d; design size {result['design_size']['tasks']}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--snapshot", required=True)
    c.add_argument("--clone", action="append", default=[], help="owner/repo=path, once per repository")
    c.add_argument("--work", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--jobs", type=int, default=4)
    c.add_argument("--timeout", type=int, default=300)
    k = sub.add_parser("count")
    k.add_argument("--snapshot", required=True)
    k.add_argument("--candidates", required=True)
    k.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    return collect(args) if args.cmd == "collect" else count_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
