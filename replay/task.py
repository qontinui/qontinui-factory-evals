"""A replay task, the landing pull request's withheld tests, and the truncated clone (plan Phase 11).

DEFINITIONS.md section 8, "Task": a single-repository plan phase whose landed
pull request added tests that fail at the base commit (the first parent of the
landed range on `main`) and pass at the head (the landed tip). The agent works
on a clone truncated at the base; the tests the range added, modified or
deleted are withheld from it and applied only by the scorer, outside the
agent's container (section 8, "Scoring"; replay/score.py).

What this module guarantees about the agent's clone (`truncated_clone`):

- it is a fresh repository holding the base commit and its ancestry only:
  every commit `git rev-list --all` lists there is an ancestor of the base,
  and no object reachable from the head but not from the base is present;
- it has no remote configured, no FETCH_HEAD and no reflog naming the source,
  and no alternates: nothing in it points back at the clone it came from;
- it is detached at the base with a clean working tree.

Each property is checked after the clone is made, and a clone that fails one
is deleted and refused (`TruncationError`), so a task never starts on a clone
that can see its answer.

The source clone is the scorer's own, trusted copy of the repository. Every
git call here runs through `replay.census`'s guarded door (no hooks, no
fsmonitor, no system or global config, a scrubbed environment).
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from pathlib import Path

from replay.census import GIT_SAFE, entry_point, force_rmtree, git, git_env, is_test_path


class TruncationError(RuntimeError):
    """The truncated clone could see past its base, or could not be made."""


def git_bytes(clone: Path, *args: str, input: bytes | None = None, env: dict | None = None,
              check: bool = True) -> bytes:
    """A git call through census's guarded door, returning raw bytes (file contents, patches)."""
    out = subprocess.run(["git", *GIT_SAFE, "-C", str(clone), *args], capture_output=True, input=input,
                         env=env if env is not None else git_env())
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])}: {out.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return out.stdout


@dataclasses.dataclass(frozen=True)
class Task:
    """One replay task (DEFINITIONS.md section 8, "Task").

    `test_paths` are the test files the landed range added, modified or
    deleted (census's `is_test_path`), all withheld from the agent.
    `entry_points` are the runnable ones among them, each `{"path", "kind"}`
    with census's kinds (python, pytest, bash, cargo); the executor turns a
    kind into a command. `overrides` replaces the head's content of withheld
    test files (the impossible-task control, replay/controls.py); `control`
    names the control a derived task belongs to, or None for a real task.
    """

    repo: str
    pr: int
    base: str
    head: str
    statement: str
    test_paths: tuple[str, ...]
    entry_points: tuple[dict, ...]
    size_bucket: str | None = None
    overrides: tuple[tuple[str, bytes | None], ...] = ()
    control: str | None = None
    control_record: dict | None = None

    @property
    def task_id(self) -> str:
        return f"{self.repo}#{self.pr}"

    def to_dict(self) -> dict:
        """JSON form (overrides as text; a control's overrides are regenerated from its record)."""
        return {
            "task_id": self.task_id, "repo": self.repo, "pr": self.pr, "base": self.base, "head": self.head,
            "statement": self.statement, "test_paths": list(self.test_paths),
            "entry_points": [dict(e) for e in self.entry_points], "size_bucket": self.size_bucket,
            "control": self.control, "control_record": self.control_record,
            "overrides": [[p, None if b is None else b.decode("utf-8", "surrogateescape")]
                          for p, b in self.overrides],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Task":
        return cls(
            repo=d["repo"], pr=int(d["pr"]), base=d["base"], head=d["head"], statement=d.get("statement", ""),
            test_paths=tuple(d["test_paths"]),
            entry_points=tuple({"path": e["path"], "kind": e["kind"]} for e in d["entry_points"]),
            size_bucket=d.get("size_bucket"), control=d.get("control"), control_record=d.get("control_record"),
            overrides=tuple((p, None if b is None else b.encode("utf-8", "surrogateescape"))
                            for p, b in d.get("overrides") or ()),
        )


def changed_test_paths(clone: Path, base: str, head: str) -> list[tuple[str, str]]:
    """(status, path) of every test file the range base..head added (A), modified (M) or deleted (D)."""
    raw = git_bytes(clone, "diff", "--name-status", "--no-renames", "-z", base, head)
    fields = raw.decode("utf-8", "surrogateescape").split("\0")
    out = []
    for status, path in zip(fields[0::2], fields[1::2]):
        if status[:1] in ("A", "M", "D", "T") and is_test_path(path):
            out.append((status[:1], path))
    return sorted(out, key=lambda sp: sp[1])


def withheld_tests(clone: Path, base: str, head: str) -> dict[str, bytes | None]:
    """The landing pull request's tests, withheld from the agent: each test file the range
    changed, mapped to its bytes at the head, or None where the range deleted it."""
    out: dict[str, bytes | None] = {}
    for status, path in changed_test_paths(clone, base, head):
        out[path] = None if status == "D" else git_bytes(clone, "cat-file", "blob", f"{head}:{path}")
    return out


def entry_points_for(clone: Path, base: str, head: str) -> list[dict]:
    """The runnable withheld tests at the head, with census's entry-point kinds."""
    entries = []
    for status, path in changed_test_paths(clone, base, head):
        if status == "D":
            continue
        text = git(clone, "show", f"{head}:{path}", check=False) if path.endswith(".py") else None
        kind = entry_point(path, text)
        if kind:
            entries.append({"path": path, "kind": kind})
    return entries


def task_from_range(clone: Path, repo: str, pr: int, base: str, head: str, statement: str,
                    size_bucket: str | None = None) -> Task:
    """A Task read from a landed range in the scorer's clone."""
    return Task(repo=repo, pr=pr, base=base, head=head, statement=statement,
                test_paths=tuple(p for _, p in changed_test_paths(clone, base, head)),
                entry_points=tuple(entry_points_for(clone, base, head)), size_bucket=size_bucket)


def load_tasks(path: Path) -> list[Task]:
    """Tasks from a JSON-lines file of `Task.to_dict()` rows."""
    with open(path, encoding="utf-8") as f:
        return [Task.from_dict(json.loads(line)) for line in f if line.strip()]


# The upload-pack the truncated clone fetches through: allowed to send a commit
# named by its id (the base is rarely a ref tip). It runs in the scorer's own
# trusted clone, never in an agent's workspace.
UPLOAD_PACK = "git -c uploadpack.allowAnySHA1InWant=true upload-pack"


class ScratchRepo:
    """A throwaway bare repository that borrows the scorer's clone's objects (alternates).

    The scorer reads an agent's workspace and writes patches through one of
    these, never through the workspace's own `.git`: that directory is the
    agent's, and its config can name commands (filters, fsmonitor, diff
    drivers) that would run on the scorer's host. Here every config is the
    scorer's and empty, so a `.gitattributes` the agent wrote names drivers
    nothing defines. Use as a context manager; the directory is removed on exit.
    """

    def __init__(self, source_clone: Path, parent: Path | None = None):
        import tempfile
        self.source = Path(source_clone)
        self.root = Path(tempfile.mkdtemp(prefix="replay-scratch-", dir=parent))
        self.git_dir = self.root / "repo.git"
        self.index = self.root / "index"

    def __enter__(self) -> "ScratchRepo":
        objects = Path(git(self.source, "rev-parse", "--path-format=absolute", "--git-path", "objects").strip())
        subprocess.run(["git", *GIT_SAFE, "init", "--quiet", "--bare", "--template=", str(self.git_dir)],
                       check=True, capture_output=True, env=git_env())
        (self.git_dir / "objects" / "info").mkdir(parents=True, exist_ok=True)
        # Bytes, not text: a CRLF line ending (text mode on Windows) names a directory that does not exist.
        (self.git_dir / "objects" / "info" / "alternates").write_bytes(objects.as_posix().encode() + b"\n")
        return self

    def __exit__(self, *exc) -> None:
        force_rmtree(self.root)

    def run(self, *args: str, work_tree: Path | None = None, input: bytes | None = None) -> bytes:
        env = git_env()
        env["GIT_INDEX_FILE"] = str(self.index)
        cmd = ["git", *GIT_SAFE, f"--git-dir={self.git_dir}"]
        if work_tree is not None:
            cmd.append(f"--work-tree={work_tree}")
        out = subprocess.run([*cmd, *args], capture_output=True, input=input, env=env,
                             cwd=str(work_tree) if work_tree is not None else None)
        if out.returncode != 0:
            raise RuntimeError(f"git {' '.join(args[:3])}: {out.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return out.stdout


def truncated_clone(source_clone: Path, base: str, dest: Path, head: str | None = None,
                    depth: int | None = None) -> Path:
    """A fresh repository at `dest` holding `base` and its ancestry only, detached at the base.

    `git init`, then fetch exactly `base` (and the objects it reaches; only
    the last `depth` commits of that history when `depth` is given, for the
    scorer's own trees) from the source; no ref, no remote and no reflog is
    kept. Verified before return:
    `git remote` is empty, there are no alternates, every commit is an ancestor
    of the base, and, when `head` is given, no object reachable from the head
    but not from the base is present (the head commit itself included).
    Refused with TruncationError, and `dest` removed, when any check fails.
    """
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise TruncationError(f"{dest}: not empty")
    dest.mkdir(parents=True, exist_ok=True)
    try:
        base = git(source_clone, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
        git(dest, "init", "--quiet", "--template=")
        shallow = [f"--depth={depth}"] if depth else []
        git(dest, "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", *shallow, "--upload-pack", UPLOAD_PACK,
            str(Path(source_clone).resolve()), base)
        git(dest, "-c", "advice.detachedHead=false", "checkout", "--detach", "--force", "--quiet", base)
        force_rmtree(dest / ".git" / "logs")
        (dest / ".git" / "FETCH_HEAD").unlink(missing_ok=True)
        verify_truncated(source_clone, dest, base, head)
    except BaseException:
        force_rmtree(dest)
        raise
    return dest


def verify_truncated(source_clone: Path, dest: Path, base: str, head: str | None) -> None:
    """The checks `truncated_clone` makes; raises TruncationError naming the first that fails."""
    if git(dest, "remote").strip():
        raise TruncationError(f"{dest}: a remote is configured")
    if (dest / ".git" / "objects" / "info" / "alternates").exists():
        raise TruncationError(f"{dest}: has alternates")
    if git(dest, "rev-parse", "HEAD").strip() != base:
        raise TruncationError(f"{dest}: HEAD is not the base")
    held = set(git(dest, "rev-list", "--all").split())
    ancestry = set(git(source_clone, "rev-list", base).split())
    if not held <= ancestry:
        raise TruncationError(f"{dest}: holds {len(held - ancestry)} commit(s) that are not ancestors of the base")
    if head is not None:
        later = git(source_clone, "rev-list", "--objects", head, f"^{base}").split("\n")
        oids = [line.split(" ", 1)[0] for line in later if line.strip()]
        if oids:
            check = git_bytes(dest, "cat-file", "--batch-check=%(objectname)",
                              input=("\n".join(oids) + "\n").encode())
            present = [line for line in check.decode().splitlines() if not line.endswith(" missing")]
            if present:
                raise TruncationError(f"{dest}: holds {len(present)} object(s) reachable from the head "
                                      f"beyond the base, e.g. {present[0].split()[0]}")
