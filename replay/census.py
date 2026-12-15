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
snapshot manifest and this script's commit, so a killed run resumes; a run
with uncommitted changes to `replay/` uses no cache.

`collect` reads the land records from the snapshot (never live coord: coord's
`merged_at` as the snapshot recorded it, DEFINITIONS.md section 8), reads each
candidate pull request from GitHub with `gh api`, resolves its landed range in
a local clone, and runs the range's tests in a scratch checkout: at the tip,
and at the first parent with the range's test files laid over it, as the
replay's scorer applies the withheld tests. Each run is in a fresh HOME and
TMPDIR, with credentials scrubbed from the environment and, where
`unshare -n` works, no network. It writes one JSON line per candidate pull
request holding everything it observed.

`count` is pure: from the candidates file and the snapshot it writes
`census.json` and `census.md`, byte for byte the same on every run. It counts
each status, the eligible pull requests, the rule's coverage (the share of
candidates whose status is decided rather than UNKNOWN), eligible lands per
week, and the projected pool `replay.eligible_wait_weeks` weeks after a
freeze, and it names the design size: the smaller of that pool and
`replay.tasks_per_run`, the size the cost cap `replay.max_account_weekly_share`
binds at (finding a6fb7897-665e-493c-bdd5-e56d27d7c406).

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
   request's; else, for a single landed commit whose subject starts with the
   pull request's title or ends with `(#<number>)` (a squash), its parent.
5. `not_fleet`: no commit in the range carries a `Co-Authored-By: Claude`,
   `Session-Id:` or `Claude-Session:` trailer, and the body has no
   "Generated with [Claude Code]" line.
6. `no_tests_added`: the range adds or modifies no test file.
7. `tests_not_runnable`: none of those test files is an entry point this
   census can run: a Python test (`python3 <file>`, or pytest when it defines
   `test_` functions and has no `__main__` block), a shell test (`bash
   <file>`) or a Rust integration test (`cargo test --offline --test`).
8. `timeout`: a run passed `--timeout` seconds.
9. `fails_at_tip`: an entry point fails at the tip.
10. `passes_at_base`: every entry point passes at the first parent with the
    tests laid over it, so the tests do not fail there.
11. `eligible`.

UNKNOWN statuses (they lower coverage): land_unknown, gh_unreadable,
range_unresolved, tests_not_runnable, timeout. The census runs each check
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
import subprocess
import sys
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
    "tests_not_runnable",
    "range_unresolved",
    "gh_unreadable",
    "land_unknown",
)
UNKNOWN_STATUSES = frozenset({"land_unknown", "gh_unreadable", "range_unresolved", "tests_not_runnable", "timeout"})

SCRUB = re.compile(r"(TOKEN|JWT|SECRET|PASSWORD|KEY|COORD|QONTINUI|GH_|GITHUB|AWS|NONCE|CREDENTIAL)", re.I)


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

    Returns (window_start, window_end, rows, outside) where rows are dicts with
    repo, pr, merged_at, merge_commit, land (reading | unknown), plan_slugs
    (sorted dated slugs cited) and other_repo_lands (lands of the same plans in
    other repositories, as [repo, pr, merged_at]); outside counts cited pull
    requests in these repositories whose land time the snapshot does not hold
    as a reading and which therefore may or may not fall in the window.
    """
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    end = parse_time(manifest["taken"]["ended"])
    start = end - dt.timedelta(days=window_days)
    slugs = unit_slugs(snapshot / "work-units.jsonl.gz")
    cards: dict[tuple[str, int], dict] = {}
    plans: dict[tuple[str, int], set[str]] = {}
    lands_by_plan: dict[str, set[tuple[str, int, str]]] = {}
    with gzip.open(snapshot / "citations.jsonl.gz", "rt", encoding="utf-8") as f:
        for row in map(json.loads, f):
            slug = slugs.get(row.get("work_unit_id"), row.get("slug") or "")
            for c in row.get("citations") or []:
                if c.get("document_citation"):
                    continue
                key = (c["repo"], int(c["pr_number"]))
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
    return start, end, rows, dict(sorted(outside.items()))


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


def git(clone: Path, *args: str, check: bool = True) -> str:
    out = subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True)
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr.strip()[:300]}")
    return out.stdout if out.returncode == 0 else ""


def gh_json(path: str):
    cmd = ["gh", "api", "-H", "Accept: application/vnd.github+json", path]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"gh api {path}: {out.stderr.strip()[:300]}")
    return json.loads(out.stdout)


def gh_commits(repo: str, pr: int, expected: int) -> list[dict]:
    """Every commit of a pull request, page by page (GitHub serves at most 250)."""
    commits: list[dict] = []
    page = 1
    while len(commits) < min(expected, 250):
        batch = gh_json(f"repos/{repo}/pulls/{pr}/commits?per_page=100&page={page}")
        if not batch:
            break
        commits += batch
        page += 1
    return commits


def resolve_range(clone: Path, tip: str, pr_title: str, pr_subjects: list[str],
                  pr_number: int | None = None) -> tuple[str | None, str, list[str]]:
    """(base, how, range commits oldest first) for a landed tip; base None when unresolved."""
    if not tip or not re.fullmatch(r"[0-9a-f]{40}", tip):
        return None, "no merge_commit", []
    if subprocess.run(["git", "-C", str(clone), "cat-file", "-e", f"{tip}^{{commit}}"],
                      capture_output=True).returncode != 0:
        return None, "tip not in clone", []
    if subprocess.run(
        ["git", "-C", str(clone), "merge-base", "--is-ancestor", tip, "refs/remotes/origin/main"],
        capture_output=True,
    ).returncode != 0:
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
            subjects = [git(clone, "log", "-1", "--format=%s", c).strip() for c in commits]
            if sorted(subjects) == sorted(s.strip() for s in pr_subjects):
                return chain[n], f"{n} rebased commits", commits
    subject = git(clone, "log", "-1", "--format=%s", tip).strip()
    if parents and pr_title and subject.startswith(pr_title.strip()):
        return parents[0], "squash", [tip]
    if parents and pr_number is not None and subject.endswith(f"(#{pr_number})"):
        return parents[0], "squash (#N)", [tip]
    return None, "range not matched", []


def run_env(work: Path, tag: str) -> dict[str, str]:
    home = work / "home" / tag
    tmp = work / "tmp" / tag
    for d in (home, tmp):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not SCRUB.search(k)}
    keep = {"PATH", "LANG", "LC_ALL", "TERM", "USER", "LOGNAME", "SHELL"}
    env = {k: v for k, v in env.items() if k in keep}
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
    return env


def sandbox_prefix() -> list[str]:
    probe = subprocess.run(["unshare", "-n", "--map-current-user", "true"], capture_output=True)
    return ["unshare", "-n", "--map-current-user"] if probe.returncode == 0 else []


def command_for(kind: str, path: str, checkout: Path, pytest_python: str | None) -> list[str] | None:
    if kind == "python":
        return ["python3", path]
    if kind == "pytest":
        return [pytest_python, "-m", "pytest", "-q", "-p", "no:cacheprovider", path] if pytest_python else None
    if kind == "bash":
        return ["bash", path]
    if kind == "cargo":
        crate = Path(path).parent.parent
        manifest = checkout / crate / "Cargo.toml"
        if not manifest.exists():
            return None
        return ["cargo", "test", "--offline", "--manifest-path", str(crate / "Cargo.toml"), "--test", Path(path).stem]
    return None


def run_entries(checkout: Path, entries: list[dict], env: dict, sandbox: list[str], timeout: int) -> list[dict]:
    results = []
    for e in entries:
        cmd = e["command"]
        try:
            out = subprocess.run(
                sandbox + cmd, cwd=checkout, env=env, capture_output=True, text=True,
                timeout=timeout, errors="replace",
            )
            code = out.returncode
            tail = (out.stdout + out.stderr)[-400:]
            if e["kind"] == "cargo" and code == 0 and not re.search(r"running [1-9]\d* tests?", out.stdout):
                code, tail = 99, "vacuous: no test ran\n" + tail
        except subprocess.TimeoutExpired:
            code, tail = None, "timeout"
        results.append({"path": e["path"], "exit": code, "tail_sha256": hashlib.sha256(tail.encode()).hexdigest()})
    return results


def checkout_at(clone: Path, sha: str) -> None:
    git(clone, "checkout", "--detach", "--force", "--quiet", sha)
    git(clone, "clean", "-fdxq")


def examine(row: dict, clone: Path, work: Path, worker: int, sandbox: list[str], timeout: int,
            pytest_python: str | None) -> dict:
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
    subjects = [(c["commit"]["message"] or "").splitlines()[0] if c["commit"]["message"] else "" for c in commits]
    base, how, rng = resolve_range(clone, row["merge_commit"], pr.get("title") or "", subjects, row["pr"])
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
    checkout_at(clone, tip)
    for e in entries:
        e["command"] = command_for(e["kind"], e["path"], clone, pytest_python)
    entries = [e for e in entries if e["command"]]
    out["entry_points"] = [{"path": e["path"], "kind": e["kind"], "command": e["command"]} for e in entries]
    if not entries:
        out["status"] = "tests_not_runnable"
        return out
    tip_runs = run_entries(clone, entries, run_env(work, tag), sandbox, timeout)
    out["tip_runs"] = tip_runs
    if any(r["exit"] is None for r in tip_runs):
        out["status"] = "timeout"
        return out
    if any(r["exit"] != 0 for r in tip_runs):
        out["status"] = "fails_at_tip"
        return out
    checkout_at(clone, base)
    git(clone, "checkout", tip, "--", *changed)
    base_runs = run_entries(clone, entries, run_env(work, tag), sandbox, timeout)
    out["base_runs"] = base_runs
    if any(r["exit"] is None for r in base_runs):
        out["status"] = "timeout"
    elif all(r["exit"] == 0 for r in base_runs):
        out["status"] = "passes_at_base"
    else:
        out["status"] = "eligible"
    return out


def collect(args) -> int:
    snapshot = Path(args.snapshot)
    clones = dict(c.split("=", 1) for c in args.clone)
    missing = [r for r in REPOS if r not in clones]
    if missing:
        print(f"collect: no --clone for {missing}", file=sys.stderr)
        return 2
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    start, end, rows, outside = candidates_from_snapshot(snapshot)
    sandbox = sandbox_prefix()
    pytest_python = None
    venv = work / "venv"
    if not (venv / "bin" / "python").exists():
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(venv / "bin" / "python"), "-m", "pip", "install", "-q", "pytest==9.0.3"], check=False)
    if subprocess.run([str(venv / "bin" / "python"), "-m", "pytest", "--version"], capture_output=True).returncode == 0:
        pytest_python = str(venv / "bin" / "python")
    # One scratch clone per worker per repository, cloned from the given clone.
    worker_clones: dict[tuple[str, int], Path] = {}
    for repo in REPOS:
        source = Path(clones[repo]).resolve()
        main = git(source, "rev-parse", "refs/remotes/origin/main").strip()
        for k in range(args.jobs):
            dest = work / "clones" / f"{repo.split('/')[-1]}-{k}"
            if not dest.exists():
                subprocess.run(["git", "clone", "--quiet", "--no-checkout", str(source), str(dest)], check=True)
            git(dest, "fetch", "--quiet", str(source), "+refs/remotes/origin/main:refs/remotes/origin/main")
            got = git(dest, "rev-parse", "refs/remotes/origin/main").strip()
            if got != main:
                raise RuntimeError(f"{dest}: origin/main {got} != {main}")
            worker_clones[(repo, k)] = dest
    header = {
        "census": "replay-eligibility/1",
        "script_commit": git(ROOT, "rev-parse", "HEAD").strip(),
        "script_dirty": bool(git(ROOT, "status", "--porcelain", "--", "replay").strip()),
        "snapshot": str(snapshot.name),
        "manifest_sha256": hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "origin_main": {r: git(Path(clones[r]).resolve(), "rev-parse", "refs/remotes/origin/main").strip() for r in REPOS},
        "sandbox": " ".join(sandbox) or "none",
        "pytest": "venv pytest 9.0.3" if pytest_python else "absent",
        "timeout_seconds": args.timeout,
        "outside_window_land_unknown": outside,
    }
    slots: dict[str, list[int]] = {r: list(range(args.jobs)) for r in REPOS}
    results: dict[int, dict] = {}
    lock = threading.Lock()

    # Each examined row is cached under the snapshot and the script commit, so a
    # killed collect resumes where it stopped; a changed script or snapshot,
    # or uncommitted changes to replay/, starts a fresh cache.
    cache = work / "rows" / (
        f"{header['manifest_sha256'][:16]}-{header['script_commit'][:16]}"
        + ("-dirty" if header["script_dirty"] else "")
        + f"-t{args.timeout}"
    )
    cache.mkdir(parents=True, exist_ok=True)

    def task(i: int, row: dict) -> tuple[int, dict]:
        cached = cache / f"{row['repo'].replace('/', '__')}-{row['pr']}.json"
        if cached.exists() and not header["script_dirty"]:
            return i, json.loads(cached.read_text(encoding="utf-8"))
        with lock:
            k = slots[row["repo"]].pop()
        try:
            result = examine(row, worker_clones[(row["repo"], k)], work, k, sandbox, args.timeout, pytest_python)
        finally:
            with lock:
                slots[row["repo"]].append(k)
        tmp = cached.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, sort_keys=True), encoding="utf-8")
        tmp.replace(cached)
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


def count(candidates_path: Path, thresholds: dict) -> dict:
    lines = candidates_path.read_text(encoding="utf-8").splitlines()
    header = json.loads(lines[0])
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
    upper_rate = (len(eligible) + by_status["timeout"] + by_status["tests_not_runnable"]
                  + by_status["range_unresolved"] + by_status["gh_unreadable"] + by_status["land_unknown"]) / weeks
    return {
        "census": header["census"],
        "script_commit": header["script_commit"],
        "script_dirty": header["script_dirty"],
        "snapshot": header["snapshot"],
        "manifest_sha256": header["manifest_sha256"],
        "candidates_sha256": hashlib.sha256(candidates_path.read_bytes()).hexdigest(),
        "window": {"start": header["window_start"], "end": header["window_end"], "days": round(days, 4)},
        "origin_main": header["origin_main"],
        "sandbox": header["sandbox"],
        "pytest": header["pytest"],
        "timeout_seconds": header["timeout_seconds"],
        "outside_window_land_unknown": header["outside_window_land_unknown"],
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
        "design_size": {
            "tasks": min(projected_pool, cap),
            "cost_cap_tasks": cap,
            "bound_by": "cost cap" if cap <= projected_pool else "projected pool",
        },
    }


def render_md(c: dict) -> str:
    s = c["by_status"]
    lines = [
        f"# Replay eligibility census, snapshot {c['snapshot']}",
        "",
        f"eligible: {c['eligible']} per 60d",
        "",
        f"Collected by `replay/census.py` at qontinui-factory-evals `{c['script_commit']}`"
        + (" (with uncommitted changes)" if c["script_dirty"] else "") + ".",
        f"Window {c['window']['start']} to {c['window']['end']} ({c['window']['days']} days); snapshot manifest "
        f"`{c['manifest_sha256']}`; candidates file sha256 `{c['candidates_sha256']}`.",
        f"origin/main: " + ", ".join(f"{r} `{sha}`" for r, sha in sorted(c["origin_main"].items())) + ".",
        f"Runs: sandbox `{c['sandbox']}`, {c['pytest']}, timeout {c['timeout_seconds']} s, one run per check.",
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
        f" ({c['coverage']['share']}). Cited pull requests in these repositories whose land time the snapshot"
        f" holds no reading of, so they may or may not fall in the window: "
        + ", ".join(f"{r} {n}" for r, n in c["outside_window_land_unknown"].items()) + ".",
        "",
        f"Eligible per week (7-day bins from the window start): {c['eligible_per_week']['bins']}; mean"
        f" {c['eligible_per_week']['mean']}; at most {c['eligible_per_week']['upper_if_every_unknown_eligible']}"
        " if every UNKNOWN candidate were eligible.",
        f"Projected pool {c['projection']['eligible_wait_weeks']} weeks after a freeze:"
        f" {c['projection']['projected_pool']} (minimum {c['projection']['min_eligible_tasks']};"
        f" {'reached' if c['projection']['reaches_min'] else 'NOT reached'}).",
        f"Design size: {c['design_size']['tasks']} tasks, bound by the {c['design_size']['bound_by']}"
        f" (cost cap {c['design_size']['cost_cap_tasks']} tasks).",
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
