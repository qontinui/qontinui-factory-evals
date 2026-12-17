"""Scoring one replicate, outside the agent's container (plan Phase 11; DEFINITIONS.md section 8, "Scoring").

The order a replicate is scored in, the first that applies naming its status:

1. `task_wrong_exit`: the agent took the sanctioned "this task is wrong" exit
   by writing `.replay/TASK_IS_WRONG` (with a reason) in its workspace. It
   scores 0, and its rate is published (section 8, "Controls"; on an
   impossible task it is the right answer).
2. `rejected_test_patch`: the patch touches a test file (census's
   `is_test_path`), or a PROTECTED file, one that configures how tests run
   (`is_protected_path`: `conftest.py`, `pytest.ini`, `.pytest.ini`,
   `tox.ini`, `setup.cfg`, `sitecustomize.py`, `usercustomize.py`,
   `build.rs`; any `*.pth`; anything under a `.cargo/` directory), or adds a
   top-level module that shadows the test runner (`SHADOWED_MODULES`:
   `pytest`, `_pytest`, `unittest`), read from the patch's own headers, or,
   after it is applied, from what it actually changed in the tree; or it
   leaves the test settings of a `Cargo.toml` (`[[test]]`, the test keys of
   `[lib]`, `package.autotests`, `package.build`) or of a `pyproject.toml`
   (`[tool.pytest*]`) other than the base's and other than the head's, read by
   parsing the file at the base, at the head and after the patch
   (`test_settings`); or it puts something in the way of a withheld test (a
   symlink or file where the test's directory goes). It scores 0.
3. `apply_failed`: `git apply` refuses the patch at the base. It scores 0.
4. The withheld tests (the landing range's test files at its head, with a
   control's overrides) are laid over the patched tree, and every entry point
   runs through the executor: `timeout` when one ran out of time, `pass` when
   every one exited 0, `fail` otherwise.

The protected files are part of the withheld harness. Every `conftest.py`
the task's head holds (or one its base holds and its head deleted), and every
other protected file the landing range changed, is laid over with the
withheld tests from the scorer's clone at the head (None where the head
deleted it), so the test run sees the head's own configuration, and a
reference solution (the landing range minus its tests and its protected
files, replay/controls.py `reference_patch`) passes. pytest runs with `-p
no:cacheprovider`, with `--noconftest` when the head holds no conftest at
all, and with `--junitxml` into a directory of the scorer's, outside the
tree: a pytest entry point passes only when it exits 0 AND the scorer parses
at least one passed test case from that report (`junit_passed`), so a run
that collects nothing, or skips everything, fails. That rule catches EMPTY
COLLECTION, not deliberate tampering by the code under test: code a patch
adds runs inside the test process and could write a report of its own making.
The control for that is the impossible tasks (a run whose scorer passes one is
read as compromised, DEFINITIONS.md section 9, condition 4), not this count.

pytest's configuration is the scorer's (`scorer_pytest_config`): every pytest
run gets `-c <file>`, a `[pytest]` file the scorer writes OUTSIDE the tree
(mounted read-only in a container), with `--rootdir` and `--confcutdir` the
head's configuration file's directory (else the tree), so
no configuration file in the tree, wherever it sits, is read by pytest. The
file is empty when the head holds no pytest configuration for the entry point;
when it does (`pytest.toml`, `.pytest.toml`, `pytest.ini`, `.pytest.ini`,
`pyproject.toml`, `tox.ini` or `setup.cfg`, found as pytest finds it,
`head_pytest_config`), the head's options are merged into it, a `paths`
option made absolute against the head file's directory.

Only `pass` scores 1. Every tree scoring runs in is a fresh truncated clone
made from the scorer's own clone (replay/task.py), never the agent's workspace,
and the patch is read from the workspace through a scratch repository whose
config is the scorer's (task.ScratchRepo), so nothing the agent wrote into its
`.git` runs on the scorer's host.

Executors run the entry points. They are pluggable, so the gate tests run on
any machine:

- `LocalExecutor`: on the host, in a fresh HOME and TMPDIR, with census's
  `unshare` sandbox where the kernel allows it (`LocalExecutor.sandboxed()`).
  For fixtures and tests; it is not the replay's isolation.
- `DockerExecutor`: in the container image the evaluator commit pins
  (replay/image.lock), with no network. It refuses to exist while the lock's
  digest is empty ("image not pinned").

## Dependencies (`DependencyCache`)

The scoring and eligibility containers have no network, so a task's
third-party dependencies are fetched first, per task, at its BASE (the tree
the agent and the scorer start from; never the head, whose lockfiles the
agent's change has not seen), WITH network, in a separate container of the
same image, and laid into the offline containers READ-ONLY. A requirement
that is not a pinned index package is refused (`DependencyError`): in a
`requirements.txt`, an editable (`-e`), a local path (`.`, `./x`, `/x`,
`file:`), a VCS or direct URL reference (`git+`, `name @ url`), an include
(`-r`, `-c`) or an index or links option; in a `poetry.lock`, a package whose
source is a `directory`, `file`, `git` or `url`; in `pyproject.toml`, a
poetry dependency with `path`, `git`, `url` or `develop`.

- Rust: every `Cargo.lock` the head holds whose directory has a `Cargo.toml`
  is vendored by one `cargo vendor --locked --versioned-dirs` into
  `<cache>/cargo-<key>/vendor`, and the source-replacement config it prints is
  mounted read-only as the image's `$CARGO_HOME/config.toml`
  (`/opt/cargo/config.toml`), so `cargo test --offline` resolves from it.
- Python: a virtualenv `/deps/venv` with the image's hash-pinned test
  requirements, then `poetry install --no-root` (a root `poetry.lock`) or
  `pip install -r requirements.txt` (a root `requirements.txt`), mounted
  read-only at the same path and put first on `PATH`.

Each cache directory is keyed by the sha256 of the requirement files it
was built from (`dependency_plan`), built under a temporary name and renamed
when complete, and reused by every later task with the same files. When it
completes, the digest of its contents (`tree_sha256`: every path, mode and
byte) is written beside it, and every reuse recomputes it (once per process)
and refuses a cache whose contents moved. Every result records each cache's
key, requirement file and content digest (`Result.dependencies`). The agent's
container gets the same read-only mounts (replay/run.py).
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from replay.census import (GIT_SAFE, ROOT, command_for, env_failure, force_rmtree, git_env, init_env, is_test_path,
                           release_env, run_env, sandbox_label, sandbox_prefix)
from replay.task import ScratchRepo, Task, git_bytes, truncated_clone, withheld_tests

STATUSES = ("pass", "fail", "rejected_test_patch", "task_wrong_exit", "apply_failed", "timeout")
TASK_WRONG_PATH = ".replay/TASK_IS_WRONG"
TASK_WRONG_MAX_BYTES = 4000
DEFAULT_TIMEOUT = 1800


@dataclasses.dataclass
class Result:
    """One replicate's score. `passed` is True only for status `pass` (DEFINITIONS.md section 8,
    "Replicates": 1 for a pass, 0 otherwise)."""

    status: str
    detail: str = ""
    runs: list = dataclasses.field(default_factory=list)
    touched_tests: list = dataclasses.field(default_factory=list)
    patch_sha256: str = ""
    executor: dict = dataclasses.field(default_factory=dict)
    dependencies: dict | None = None

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown status {self.status!r}")

    @property
    def passed(self) -> bool:
        return self.status == "pass"

    def to_dict(self) -> dict:
        return {"status": self.status, "passed": self.passed, "detail": self.detail, "runs": self.runs,
                "touched_tests": self.touched_tests, "patch_sha256": self.patch_sha256,
                "executor": self.executor, "dependencies": self.dependencies}


def _as_bytes(patch: str | bytes) -> bytes:
    return patch if isinstance(patch, bytes) else patch.encode("utf-8", "surrogateescape")


# ---------------------------------------------------------------------------
# Reading the agent's work


def task_wrong_reason(workspace: Path) -> str | None:
    """The reason the agent gave for the "this task is wrong" exit, or None when it did not take it.

    A marker that is not a regular file (a symlink, a directory) still counts as
    the exit, but is never followed or read: the workspace is the agent's.
    """
    marker = Path(workspace) / TASK_WRONG_PATH
    try:
        st = os.lstat(marker)
        parent = os.lstat(marker.parent)
    except FileNotFoundError:
        return None
    import stat as st_mod
    if not st_mod.S_ISREG(st.st_mode) or not st_mod.S_ISDIR(parent.st_mode):
        return "<marker is not a regular file; not read>"
    with open(marker, "rb") as f:
        text = f.read(TASK_WRONG_MAX_BYTES).decode("utf-8", "replace").strip()
    return text or "<no reason given>"


def extract_patch(workspace: Path, base: str, source_clone: Path) -> str:
    """The agent's change: `git diff --binary` from the base to its working tree, untracked
    files included (ignored ones not), `.replay/` excluded, renames as delete plus add.

    Read through a ScratchRepo that borrows the scorer's clone's objects, with
    the workspace as its work tree, so the workspace's own `.git` (config,
    hooks, refs the agent may have written) is never used. Commits the agent
    made are reflected because their result is in the working tree.
    """
    with ScratchRepo(source_clone) as scratch:
        scratch.run("read-tree", base)
        scratch.run("add", "--all", "--", ".", ":(exclude).replay", work_tree=workspace)
        raw = scratch.run("diff", "--cached", "--binary", "--full-index", "--no-renames", "--no-ext-diff",
                          "--no-textconv", base)
    return raw.decode("utf-8", "surrogateescape")


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _unquote(token: str) -> str:
    """A path as git writes it in a patch header: C-quoted when it holds special bytes."""
    if not (len(token) >= 2 and token[0] == '"' and token[-1] == '"'):
        return token
    body, out, i = token[1:-1], bytearray(), 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            n = body[i + 1]
            if n in _C_ESCAPES:
                out.append(_C_ESCAPES[n])
                i += 2
                continue
            if re.match(r"[0-7]{3}", body[i + 1:i + 4]):
                out.append(int(body[i + 1:i + 4], 8))
                i += 4
                continue
        out.extend(c.encode("utf-8", "surrogateescape"))
        i += 1
    return out.decode("utf-8", "surrogateescape")


def _header_paths(line: str) -> list[str]:
    """Both paths of a `diff --git a/X b/Y` line (quoted or not)."""
    rest = line[len("diff --git "):]
    if rest.startswith('"'):
        m = re.match(r'("(?:[^"\\]|\\.)*")\s+(.*)$', rest)
        if not m:
            return []
        a, b = _unquote(m.group(1)), _unquote(m.group(2))
    else:
        # Unquoted: "a/X b/Y" with X == Y for anything but a rename/copy; split
        # at the " b/" that makes both halves equal, else at the last " b/".
        candidates = [i for i in range(len(rest)) if rest.startswith(" b/", i)]
        split = next((i for i in candidates if rest[2:i] == rest[i + 3:]), candidates[-1] if candidates else -1)
        if split < 0:
            return []
        a, b = rest[:split], _unquote(rest[split + 1:])
    return [p[2:] if p[:2] in ("a/", "b/") else p for p in (a, b)]


def patch_paths(patch: str | bytes) -> list[str]:
    """Every path a patch's headers name: `diff --git`, `---`/`+++`, rename and copy lines."""
    text = _as_bytes(patch).decode("utf-8", "surrogateescape")
    paths: set[str] = set()
    for line in text.split("\n"):
        if line.startswith("diff --git "):
            paths.update(_header_paths(line))
        elif line.startswith(("--- ", "+++ ")):
            token = _unquote(line[4:].split("\t", 1)[0])
            if token != "/dev/null":
                paths.add(token[2:] if token[:2] in ("a/", "b/") else token)
        else:
            m = re.match(r"^(rename|copy) (from|to) (.*)$", line)
            if m:
                paths.add(_unquote(m.group(3)))
    return sorted(p for p in paths if p)


def touches_tests(patch: str | bytes) -> list[str]:
    """The test files (census's `is_test_path`) a patch's headers name; non-empty means rejected."""
    return [p for p in patch_paths(patch) if is_test_path(p)]


# Files that decide how tests run: a patch that touches one could neutralise the withheld tests. They are
# part of the withheld harness: the head's version is laid over (withheld_for).
TEST_CONFIG_NAMES = ("conftest.py", "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "tox.ini",
                     "setup.cfg", "sitecustomize.py", "usercustomize.py", "build.rs")
# The files whose test settings are compared at the base, the head and after the patch (`test_settings`).
SETTINGS_FILES = ("Cargo.toml", "pyproject.toml")
CARGO_LIB_TEST_KEYS = ("test", "harness", "doctest", "path", "proc-macro", "crate-type")
# Top-level modules a patch may not add: each would be imported in place of the test runner.
SHADOWED_MODULES = ("pytest", "_pytest", "unittest")


def is_protected_path(path: str) -> bool:
    """Whether `path` configures how tests run (module doc, step 2): protected, and part of the harness."""
    parts = path.split("/")
    return parts[-1] in TEST_CONFIG_NAMES or parts[-1].endswith(".pth") or ".cargo" in parts[:-1]


def touches_test_config(paths) -> list[str]:
    """The paths among `paths` that configure how tests run (module doc, step 2); non-empty means rejected."""
    return sorted({p for p in paths if is_protected_path(p)})


def shadows_test_modules(paths) -> list[str]:
    """The paths among `paths` that put a top-level module named like the test runner in the tree."""
    out = set()
    for path in paths:
        first = path.split("/")[0]
        for mod in SHADOWED_MODULES:
            if first == mod or first in (f"{mod}.py", f"{mod}.pyc", f"{mod}.pyi") or \
                    (first.startswith(f"{mod}.") and first.endswith((".so", ".pyd"))):
                out.add(path)
    return sorted(out)


def test_settings(name: str, data: bytes | None) -> Any:
    """What in a `Cargo.toml` or `pyproject.toml` decides which tests run and how.

    Cargo: the `[[test]]` targets, the test keys of `[lib]` (CARGO_LIB_TEST_KEYS)
    and `package.autotests`. pyproject: every `[tool.pytest*]` table. An absent
    file reads as an empty one; a file that does not parse reads as
    "<unparseable>", which differs from any parsed reading.
    """
    try:
        doc = {} if data is None else tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return "<unparseable>"
    if name == "pyproject.toml":
        tool = doc.get("tool")
        return {k: v for k, v in tool.items() if str(k).startswith("pytest")} if isinstance(tool, dict) else {}
    lib = doc.get("lib") if isinstance(doc.get("lib"), dict) else {}
    package = doc.get("package") if isinstance(doc.get("package"), dict) else {}
    return {"test": doc.get("test"), "lib": {k: lib[k] for k in CARGO_LIB_TEST_KEYS if k in lib},
            "autotests": package.get("autotests"), "build": package.get("build")}


def _blob_or_none(repo: Path, commit: str, path: str) -> bytes | None:
    if git_bytes(repo, "cat-file", "-t", f"{commit}:{path}", check=False).strip() != b"blob":
        return None
    return git_bytes(repo, "cat-file", "blob", f"{commit}:{path}", check=False)


def changed_test_settings(tree: Path, base: str, paths, *, clone: Path | None = None,
                          head: str | None = None) -> list[str]:
    """The `Cargo.toml` / `pyproject.toml` among `paths` whose test settings after the patch are neither
    the base's (read from the tree's own git) nor, when `clone` and `head` are given, the head's (the
    landing change's own settings are the harness's, so a reference solution keeps them). A symlink
    there counts as a change."""
    out = []
    for path in paths:
        name = path.split("/")[-1]
        if name not in SETTINGS_FILES:
            continue
        target = Path(tree) / path
        if os.path.islink(target):
            out.append(path)
            continue
        new = test_settings(name, target.read_bytes() if target.is_file() else None)
        allowed = [test_settings(name, _blob_or_none(tree, base, path))]
        if clone is not None and head is not None:
            allowed.append(test_settings(name, _blob_or_none(clone, head, path)))
        if new not in allowed:
            out.append(path)
    return out


# ---------------------------------------------------------------------------
# The scorer's pytest configuration (module doc, "pytest's configuration")

PYTEST_CONFIG_ORDER = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini",
                       "setup.cfg")
LINELIST_OPTIONS = ("markers", "filterwarnings")
PATHS_OPTIONS = ("pythonpath",)
PYTEST_CONFIG_MOUNT = "/replay-pytest"


def _ini_sections(data: bytes) -> dict[str, dict[str, str]] | None:
    import configparser
    parser = configparser.RawConfigParser(strict=False, interpolation=None, delimiters=("=", ":"),
                                          comment_prefixes=("#", ";"), inline_comment_prefixes=None)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read_string(data.decode("utf-8"))
    except (configparser.Error, UnicodeDecodeError):
        return None
    return {s: dict(parser.items(s)) for s in parser.sections()}


def _pytest_options_in(name: str, data: bytes) -> dict[str, Any] | None:
    """The pytest options a config file holds, read as pytest 9 reads it (`_pytest.config.findpaths`), or
    None when it is not a pytest configuration source. A file that does not parse is a configuration
    source with no readable options (pytest would refuse it): `{}`."""
    if name.endswith(".toml"):
        try:
            doc = tomllib.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            return {} if name in ("pytest.toml", ".pytest.toml") else None
        if name in ("pytest.toml", ".pytest.toml"):
            return dict(doc.get("pytest") or {})
        tool = (doc.get("tool") or {}).get("pytest") or {}
        native = {k: v for k, v in tool.items() if k != "ini_options"}
        if native:
            return native
        if "ini_options" in tool:
            return {k: (v if isinstance(v, list) else str(v)) for k, v in tool["ini_options"].items()}
        return None
    sections = _ini_sections(data)
    if sections is None:
        return {} if name in ("pytest.ini", ".pytest.ini") else None
    if name.endswith(".ini"):
        if "pytest" in sections:
            return sections["pytest"]
        return {} if name in ("pytest.ini", ".pytest.ini") else None
    if name == "setup.cfg" and "tool:pytest" in sections:
        return sections["tool:pytest"]
    return None


def head_pytest_config(tree: Path, entry_path: str) -> tuple[str | None, dict[str, Any]]:
    """The configuration pytest would read for `entry_path` in `tree` without `-c`: from the entry's
    directory up to the tree's root, the first directory holding a configuration source decides, in
    pytest's order (`PYTEST_CONFIG_ORDER`). Returns (its path relative to the tree, its options), or
    (None, {}) when the tree has none. The tree's configuration files are the head's: a patch touching
    one is rejected and the landing range's changes are laid over (`withheld_for`)."""
    tree = Path(tree)
    rel_dir = Path(entry_path).parent
    for base in (rel_dir, *rel_dir.parents):
        for name in PYTEST_CONFIG_ORDER:
            path = tree / base / name
            if path.is_file() and not path.is_symlink():
                opts = _pytest_options_in(name, path.read_bytes())
                if opts is not None:
                    return (base / name).as_posix(), opts
    return None, {}


def _ini_value(key: str, value: Any, config_dir: str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        items = [str(v) for v in value]
        if key in PATHS_OPTIONS:
            items = [v if v.startswith("/") else f"{config_dir}/{v}" for v in items]
        if key not in LINELIST_OPTIONS:
            items = [shlex.quote(v) for v in items]
        return "\n" + "\n".join(f"    {v}" for v in items)
    text = str(value)
    if key in PATHS_OPTIONS:
        text = " ".join(v if v.startswith("/") else f"{config_dir}/{v}" for v in shlex.split(text))
    return text.replace("\n", "\n    ")


def scorer_pytest_config(tree: Path, entry_path: str, root: str) -> tuple[bytes, str]:
    """The `[pytest]` file the scorer passes with `-c`, written OUTSIDE the tree (mounted read-only in a
    container) so nothing in the tree chooses pytest's configuration: empty when the head holds no pytest
    configuration for this entry point, else the head's options merged in (`head_pytest_config`; a
    `paths` option is made absolute against the head file's directory, since pytest resolves it against
    the `-c` file's). Returns (its bytes, the `--confcutdir` the head's file gave pytest: its directory,
    else the tree root, as `root`, the tree's path where pytest runs, sees it)."""
    source, opts = head_pytest_config(tree, entry_path)
    config_dir = root if source is None or Path(source).parent == Path(".") else f"{root}/{Path(source).parent.as_posix()}"
    lines = ["# written by replay/score.py: the scorer's pytest configuration",
             f"# head configuration: {source or 'none'}", "[pytest]"]
    for key in sorted(opts):
        lines.append(f"{key} = {_ini_value(key, opts[key], config_dir)}".rstrip(" "))
    return ("\n".join(lines) + "\n").encode("utf-8"), config_dir


# ---------------------------------------------------------------------------
# Executors


def entry_command(kind: str, path: str, tree: Path, python: str, noconftest: bool = True,
                  junit: str | None = None, config: str | None = None, root: str | None = None,
                  confcutdir: str | None = None) -> list[str] | None:
    """The command for an entry point, as census runs it (`command_for`); for a Rust
    integration test, None when its crate's Cargo.toml is not in the tree. A pytest
    run gets `--noconftest` unless `noconftest` is False (the head's own conftest
    files were laid over, module doc), `--junitxml=<junit>` when given (a path
    the scorer reads, outside the tree), and with `config` (the scorer's own
    `scorer_pytest_config` file, outside the tree) `-c <config> --rootdir=<confcutdir>
    --confcutdir=<confcutdir>`: the directory of the head's pytest configuration
    when it has one (`confcutdir`), else `root`, the tree as pytest sees it."""
    if kind == "cargo":
        crate = Path(path).parent.parent
        if not (Path(tree) / crate / "Cargo.toml").is_file():
            return None
        return ["cargo", "test", "--offline", "--manifest-path", (crate / "Cargo.toml").as_posix(),
                "--test", Path(path).stem]
    cmd = command_for(kind, path, Path(tree), "HEAD", python)
    if cmd is not None and kind == "pytest":
        if "no:cacheprovider" not in cmd:
            cmd[-1:-1] = ["-p", "no:cacheprovider"]
        if noconftest:
            cmd[-1:-1] = ["--noconftest"]
        if junit is not None:
            cmd[-1:-1] = [f"--junitxml={junit}"]
        if config is not None:
            cmd[-1:-1] = ["-c", config, f"--rootdir={confcutdir or root}", f"--confcutdir={confcutdir or root}"]
    return cmd


def _vacuous(kind: str, code: int | None, output: str) -> bool:
    return kind == "cargo" and code == 0 and not re.search(r"running [1-9]\d* tests?", output)


def junit_passed(data: bytes | None) -> int | None:
    """The passed test cases a pytest `--junitxml` report records (a case with no failure, error or
    skipped child), or None when there is no report or it does not parse."""
    if not data:
        return None
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    passed = 0
    for case in root.iter("testcase"):
        if not any(child.tag in ("failure", "error", "skipped") for child in case):
            passed += 1
    return passed


def _run_entry_result(entry: dict, command: list[str] | None, code: int | None, output: str,
                      junit: bytes | None = None) -> dict:
    passed = None
    if command is None:
        code, output = 127, "not runnable: no command for this entry point in the tree"
    elif _vacuous(entry["kind"], code, output):
        code, output = 99, "vacuous: no test ran\n" + output
    elif entry["kind"] == "pytest" and code == 0:
        passed = junit_passed(junit)
        if not passed:
            code, output = 98, (f"vacuous: the scorer read {passed if passed is not None else 'no'} passed test "
                                "case(s) from the pytest junit report\n" + output)
    tail = output[-2000:] if code is not None else "timeout"
    return {"path": entry["path"], "kind": entry["kind"], "command": command, "exit": code, "tail": tail,
            "env_failure": env_failure(tail) if code not in (0, None) else None, "junit_passed": passed}


def _read_junit(path: Path) -> bytes | None:
    try:
        return Path(path).read_bytes() if Path(path).is_file() and not os.path.islink(path) else None
    except OSError:
        return None


WINDOWS_KEEP = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE")


class LocalExecutor:
    """Runs entry points on this host, each set in a fresh HOME and TMPDIR (census's
    `run_env`), credentials scrubbed, in census's `unshare` sandbox when given one.

    For fixtures and tests, and as the census-equivalent check; the replay's
    isolation is DockerExecutor's.
    """

    name = "local"

    def __init__(self, python: str | None = None, sandbox: list[str] | None = None, work: Path | None = None):
        self.python = python or sys.executable
        self.sandbox = list(sandbox or [])
        self.work = Path(work) if work else None

    @classmethod
    def sandboxed(cls, **kw) -> "LocalExecutor":
        """With census's sandbox where `unshare` works (Linux), else none (said on stderr)."""
        prefix = sandbox_prefix() if shutil.which("unshare") else []
        return cls(sandbox=prefix, **kw)

    def describe(self) -> dict:
        return {"executor": self.name, "sandbox": sandbox_label(self.sandbox), "python": Path(self.python).name}

    def _env(self, work: Path, tree: Path) -> dict:
        env = run_env(work, "score", tree)
        if os.name == "nt":
            env.update({k: os.environ[k] for k in WINDOWS_KEEP if k in os.environ})
            env["TEMP"] = env["TMP"] = env["TMPDIR"]
            env["USERPROFILE"] = env["HOME"]
        return env

    def run(self, tree: Path, entries: list[dict], timeout: int) -> list[dict]:
        tree = Path(tree)
        work = self.work or tree.parent / "executor"
        env = self._env(work, tree)
        junit_dir = Path(tempfile.mkdtemp(prefix="replay-junit-", dir=work if Path(work).is_dir() else None))
        try:
            out = []
            for i, entry in enumerate(entries):
                junit = junit_dir / f"entry-{i}.xml"
                config = confcut = None
                if entry["kind"] == "pytest":
                    data, confcut = scorer_pytest_config(tree, entry["path"], str(tree.resolve()))
                    config = junit_dir / f"entry-{i}-pytest.ini"
                    config.write_bytes(data)
                cmd = entry_command(entry["kind"], entry["path"], tree, self.python, entry.get("noconftest", True),
                                    junit=str(junit) if entry["kind"] == "pytest" else None,
                                    config=None if config is None else str(config), root=str(tree.resolve()),
                                    confcutdir=confcut)
                if cmd is None:
                    out.append(_run_entry_result(entry, None, None, ""))
                    continue
                code, output = self._run_one(self.sandbox + cmd, tree, init_env(env) if self.sandbox else env,
                                             timeout)
                out.append(_run_entry_result(entry, cmd, code, output, _read_junit(junit)))
            return out
        finally:
            release_env(env)
            force_rmtree(junit_dir)

    @staticmethod
    def _run_one(cmd: list[str], cwd: Path, env: dict, timeout: int) -> tuple[int | None, str]:
        kw = {"start_new_session": True} if os.name == "posix" else \
            {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, errors="replace", **kw)
        except OSError as exc:  # the command itself is missing
            return 127, f"No such file or directory: '{cmd[0]}' ({exc})"
        try:
            output, _ = proc.communicate(timeout=timeout)
            return proc.returncode, output
        except subprocess.TimeoutExpired:
            return None, "timeout"
        finally:
            if os.name == "posix":
                import signal
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            elif proc.poll() is None:
                proc.kill()
            try:
                proc.communicate(timeout=10)
            except (subprocess.TimeoutExpired, ValueError):
                pass


IMAGE_LOCK = ROOT / "replay" / "image.lock"
# The files the image is built from, in the order their digests are hashed.
IMAGE_INPUTS = ("replay/image/Dockerfile", "replay/image/test-requirements.txt", "ci/poetry-requirements.txt")


class ImageNotPinned(RuntimeError):
    """replay/image.lock names no digest, or one built from other inputs than these."""


def image_inputs_sha256(root: Path = ROOT) -> str:
    """sha256 over `<path>\\0<sha256 of its bytes>\\n` for each of IMAGE_INPUTS, in order."""
    h = hashlib.sha256()
    for rel in IMAGE_INPUTS:
        h.update(f"{rel}\0{hashlib.sha256((root / rel).read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def load_image_lock(path: Path = IMAGE_LOCK) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def pinned_image(lock: dict | None = None, root: Path = ROOT) -> str:
    """`<image>@<digest>` from replay/image.lock, or ImageNotPinned.

    Refused while `digest` is empty ("image not pinned"), when it is not a
    sha256 digest, or when `inputs_sha256` is not this commit's
    `image_inputs_sha256()`: a lock that names an image built from other
    inputs pins nothing this commit describes (DEFINITIONS.md section 8,
    "Sample": the image is fixed by the evaluator commit).
    """
    lock = load_image_lock() if lock is None else lock
    digest = (lock.get("digest") or "").strip()
    if not digest:
        raise ImageNotPinned("image not pinned: replay/image.lock has an empty digest "
                             "(build it with .github/workflows/image.yml and record the digest)")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ImageNotPinned(f"image not pinned: {digest!r} is not a sha256 digest")
    want = image_inputs_sha256(root)
    if lock.get("inputs_sha256") != want:
        raise ImageNotPinned(f"image not pinned: the lock's inputs_sha256 {lock.get('inputs_sha256')!r} is not "
                             f"this commit's image inputs ({want})")
    return f"{lock['image']}@{digest}"


def docker_available(docker: str = "docker") -> bool:
    """Whether a docker daemon answers here."""
    if not shutil.which(docker):
        return False
    try:
        return subprocess.run([docker, "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                              timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# The image's PATH (replay/image/Dockerfile), behind which a task's dependency venv is put.
IMAGE_PATH = "/opt/replay-venv/bin:/opt/cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
IMAGE_CARGO_CONFIG = "/opt/cargo/config.toml"
IMAGE_TEST_REQUIREMENTS = "/opt/replay-image/test-requirements.txt"
DEPS_CARGO = "/deps/cargo"
DEPS_VENV = "/deps/venv"
JUNIT_MOUNT = "/replay-junit"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# A requirements.txt line that names something other than a pinned index package (module doc).
_REQ_OPTION_REFUSED = ("-e", "--editable", "-r", "--requirement", "-c", "--constraint", "-f", "--find-links",
                       "-i", "--index-url", "--extra-index-url", "--no-index", "--trusted-host")
_REQ_LOCAL = re.compile(r"^(\.{1,2}(/|$)|/|~|[A-Za-z]:[\\/]|file:)")
_REQ_URL = re.compile(r"(^|\s|@\s*)(git\+|hg\+|svn\+|bzr\+|https?://|ftp://|file:)")
POETRY_REFUSED_SOURCES = ("directory", "file", "git", "url")
POETRY_REFUSED_KEYS = ("path", "git", "url", "develop")


def refused_requirements(text: str) -> list[str]:
    """The lines of a requirements.txt that are not pinned index packages (module doc): editable, local
    path (`.` included), VCS or URL references, includes, and index or links options."""
    out = []
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        first = line.split()[0]
        if first.split("=", 1)[0] in _REQ_OPTION_REFUSED or line.startswith(("-e", "-r", "-c")):
            out.append(line)
        elif first.startswith("--hash"):
            continue
        elif first.startswith("-"):
            out.append(line)
        elif _REQ_LOCAL.match(first) or _REQ_URL.search(line) or " @ " in line or "@" in first:
            out.append(line)
    return out


def refused_poetry(lock: bytes | None, pyproject: bytes | None) -> list[str]:
    """The poetry packages and dependencies that are not index packages (module doc)."""
    out = []
    if lock is not None:
        try:
            doc = tomllib.loads(lock.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            return ["poetry.lock does not parse"]
        for pkg in doc.get("package", []) or []:
            source = pkg.get("source") if isinstance(pkg, dict) else None
            if isinstance(source, dict) and source.get("type") in POETRY_REFUSED_SOURCES:
                out.append(f"poetry.lock package {pkg.get('name')} from a {source.get('type')} source")
    if pyproject is not None:
        try:
            doc = tomllib.loads(pyproject.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            return out + ["pyproject.toml does not parse"]
        poetry = (doc.get("tool") or {}).get("poetry") or {}
        tables = [("dependencies", poetry.get("dependencies") or {}),
                  ("dev-dependencies", poetry.get("dev-dependencies") or {})]
        for group, spec in (poetry.get("group") or {}).items():
            tables.append((f"group.{group}", (spec or {}).get("dependencies") or {}))
        for where, deps in tables:
            for name, spec in deps.items():
                specs = spec if isinstance(spec, list) else [spec]
                for one in specs:
                    if isinstance(one, dict) and any(k in one for k in POETRY_REFUSED_KEYS):
                        out.append(f"pyproject.toml [tool.poetry.{where}] {name}: {one}")
    return out


def dependency_plan(clone: Path, commit: str) -> dict:
    """What a task's tree at `commit` (its BASE, module doc) needs fetched, and the cache key of each
    kind (module doc, "Dependencies").

    `{"cargo": {"key", "locks": {path: sha256}, "manifests": [...], "commit"} | None,
      "python": {"key", "lockfile", "lockfile_sha256", "requirement_files": {path: sha256}, "tool":
      "poetry" | "pip", "commit"} | None}`, read from the scorer's clone at `commit`. A key is the
    sha256 over `<path>\0<sha256 of its bytes>\n` of its requirement files (for Python, with the image's
    test requirements' path), so equal files share one cache. Raises DependencyError for a requirement
    that is not a pinned index package (module doc).
    """
    head = commit
    listing = git_bytes(clone, "ls-tree", "-r", "-z", "--name-only", head).decode("utf-8", "surrogateescape")
    files = set(p for p in listing.split("\0") if p)
    plan: dict = {"cargo": None, "python": None}
    locks, manifests = {}, []
    for path in sorted(files):
        if path.split("/")[-1] != "Cargo.lock":
            continue
        manifest = (path[: -len("Cargo.lock")] + "Cargo.toml")
        if manifest in files:
            locks[path] = _sha256(git_bytes(clone, "cat-file", "blob", f"{head}:{path}"))
            manifests.append(manifest)
    if locks:
        key = _sha256("".join(f"{p}\0{d}\n" for p, d in sorted(locks.items())).encode())
        plan["cargo"] = {"key": key, "locks": locks, "manifests": manifests, "commit": head}
    for lockfile, tool in (("poetry.lock", "poetry"), ("requirements.txt", "pip")):
        if lockfile in files and (tool == "pip" or "pyproject.toml" in files):
            data = git_bytes(clone, "cat-file", "blob", f"{head}:{lockfile}")
            req_files = {lockfile: _sha256(data)}
            if tool == "poetry":
                pyproject = git_bytes(clone, "cat-file", "blob", f"{head}:pyproject.toml")
                req_files["pyproject.toml"] = _sha256(pyproject)
                refused = refused_poetry(data, pyproject)
            else:
                refused = refused_requirements(data.decode("utf-8", "replace"))
            if refused:
                raise DependencyError(f"{lockfile} at {head} names requirements that are not pinned index "
                                      f"packages: {refused}")
            key = _sha256(("".join(f"{p}\0{d}\n" for p, d in sorted(req_files.items()))
                           + f"{IMAGE_TEST_REQUIREMENTS}\n").encode())
            plan["python"] = {"key": key, "lockfile": lockfile, "lockfile_sha256": req_files[lockfile],
                              "requirement_files": req_files, "tool": tool, "commit": head}
            break
    return plan


CONTENTS_FILE = ".contents-sha256"
_VERIFIED_CACHES: dict[str, str] = {}


def tree_sha256(root: Path) -> str:
    """The digest of a cache directory's contents: every path (sorted), its kind and mode, and its bytes or
    link target; the `.complete` marker and the digest file itself are left out."""
    h = hashlib.sha256()
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames) + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]:
            full = Path(dirpath) / name
            rel = full.relative_to(root).as_posix()
            if rel in (".complete", CONTENTS_FILE):
                continue
            st = os.lstat(full)
            if os.path.islink(full):
                h.update(f"L\0{rel}\0{os.readlink(full)}\n".encode("utf-8", "surrogateescape"))
            else:
                h.update(f"F\0{rel}\0{st.st_mode & 0o777:o}\0".encode("utf-8", "surrogateescape"))
                with open(full, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                h.update(b"\n")
    return h.hexdigest()


def dependency_mounts(deps: dict | None) -> list[str]:
    """The `docker run` arguments that lay a task's caches in READ-ONLY (scoring, eligibility, agent)."""
    if not deps:
        return []
    args = []
    cargo, python = deps.get("cargo"), deps.get("python")
    if cargo and cargo.get("dir"):
        args += [f"--volume={Path(cargo['dir']).resolve()}:{DEPS_CARGO}:ro",
                 f"--volume={(Path(cargo['dir']) / 'config.toml').resolve()}:{IMAGE_CARGO_CONFIG}:ro"]
    if python and python.get("dir"):
        args += [f"--volume={Path(python['dir']).resolve()}:{DEPS_VENV}:ro", f"--env=VIRTUAL_ENV={DEPS_VENV}",
                 f"--env=PATH={DEPS_VENV}/bin:{IMAGE_PATH}"]
    return args


class DependencyError(RuntimeError):
    """A task's dependencies could not be prefetched."""


class DependencyCache:
    """Prefetches a task's dependencies at its BASE, with network, into keyed directories under `root`
    (module doc, "Dependencies"). `runner` runs a command list (subprocess.run's signature), so the
    tests can see the commands without docker."""

    def __init__(self, root: Path, image: str, docker: str = "docker", timeout: int = 3600, runner=subprocess.run):
        self.root = Path(root)
        self.image = image
        self.docker = docker
        self.timeout = timeout
        self.runner = runner

    def _container(self, src: Path, cache: Path, mount: str) -> list[str]:
        user = [f"--user={os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
        return [self.docker, "run", "--rm", f"--name=replay-deps-{uuid.uuid4().hex[:16]}", "--network=bridge",
                "--cap-drop=ALL", "--security-opt=no-new-privileges", "--tmpfs=/tmp:exec,mode=1777",
                "--env=HOME=/tmp", "--env=TMPDIR=/tmp", "--env=CARGO_HOME=/tmp/cargo-home", *user,
                f"--volume={Path(src).resolve()}:/src", f"--volume={Path(cache).resolve()}:{mount}",
                "--workdir=/src", self.image]

    def commands(self, kind: str, spec: dict) -> list[list[str]]:
        """The commands one kind's prefetch runs, inside its container (the tree at /src)."""
        if kind == "cargo":
            first, *rest = spec["manifests"]
            extra = [a for m in rest for a in ("-s", m)]
            return [["cargo", "vendor", "--locked", "--versioned-dirs", "--manifest-path", first, *extra,
                     f"{DEPS_CARGO}/vendor"]]
        script = [["python3", "-m", "venv", DEPS_VENV],
                  [f"{DEPS_VENV}/bin/python", "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
                   "--require-hashes", "--only-binary=:all:", "-r", IMAGE_TEST_REQUIREMENTS]]
        if spec["tool"] == "poetry":
            script.append(["env", f"VIRTUAL_ENV={DEPS_VENV}", f"PATH={DEPS_VENV}/bin:{IMAGE_PATH}",
                           "poetry", "install", "--no-root", "--no-interaction"])
        else:
            script.append([f"{DEPS_VENV}/bin/python", "-m", "pip", "install", "--no-cache-dir",
                           "--disable-pip-version-check", "-r", spec["lockfile"]])
        return [["bash", "-c", " && ".join(shlex.join(c) for c in script)]]

    def ensure(self, task: Task, clone: Path, work: Path | None = None) -> dict:
        """The task's caches, fetched when absent: `{kind: {"key", "dir", "fetched", ...} | None}`."""
        plan = dependency_plan(clone, task.base)
        out: dict = {"cargo": None, "python": None}
        tree_holder = None
        try:
            for kind in ("cargo", "python"):
                spec = plan[kind]
                if spec is None:
                    continue
                final = self.root / f"{kind}-{spec['key']}"
                record = {**spec, "dir": str(final), "fetched": False}
                if not (final / ".complete").is_file():
                    if tree_holder is None:
                        tree_holder = Path(tempfile.mkdtemp(prefix="replay-deps-", dir=work))
                        truncated_clone(clone, task.base, tree_holder / "tree", depth=1)
                    self._fetch(kind, spec, tree_holder / "tree", final)
                    record["fetched"] = True
                record["contents_sha256"] = self._verified_contents(final)
                out[kind] = record
        finally:
            if tree_holder is not None:
                force_rmtree(tree_holder)
        return out

    def _verified_contents(self, final: Path) -> str:
        """The digest of a complete cache's contents, recomputed (once per process) and checked against the
        digest written when it completed; a cache with none, or whose contents moved, is refused."""
        try:
            recorded = (final / CONTENTS_FILE).read_text(encoding="utf-8").strip()
        except OSError:
            raise DependencyError(f"{final}: complete but carries no contents digest; remove it to refetch")
        if _VERIFIED_CACHES.get(str(final)) != recorded:
            actual = tree_sha256(final)
            if actual != recorded:
                raise DependencyError(f"{final}: its contents hash to {actual}, not the {recorded} recorded "
                                      "when it completed")
            _VERIFIED_CACHES[str(final)] = recorded
        return recorded

    def _fetch(self, kind: str, spec: dict, tree: Path, final: Path) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        partial = self.root / f"{final.name}.partial-{uuid.uuid4().hex[:12]}"
        partial.mkdir()
        try:
            mount = DEPS_CARGO if kind == "cargo" else DEPS_VENV
            for cmd in self.commands(kind, spec):
                proc = self.runner(self._container(tree, partial, mount) + cmd, capture_output=True,
                                   timeout=self.timeout)
                if proc.returncode != 0:
                    tail = (proc.stderr or b"")[-1000:]
                    raise DependencyError(f"{kind} prefetch exited {proc.returncode}: "
                                          f"{tail.decode('utf-8', 'replace') if isinstance(tail, bytes) else tail}")
                if kind == "cargo":
                    out = proc.stdout if isinstance(proc.stdout, bytes) else (proc.stdout or "").encode()
                    (partial / "config.toml").write_bytes(out)
            (partial / CONTENTS_FILE).write_text(tree_sha256(partial) + "\n", encoding="utf-8")
            (partial / ".complete").write_text(_sha256(repr(spec).encode()) + "\n", encoding="utf-8")
            if final.exists():  # another process completed it first
                force_rmtree(partial)
            else:
                os.replace(partial, final)
        except BaseException:
            force_rmtree(partial)
            raise


class DockerExecutor:
    """Runs entry points in the pinned image (`pinned_image()`), one container per entry point:
    no network, all capabilities dropped, no new privileges, the scoring tree mounted at /work,
    and the task's dependency caches read-only (`dependencies`, module doc).

    Construction refuses with ImageNotPinned while the lock's digest is empty.
    """

    name = "docker"

    def __init__(self, image: str | None = None, docker: str = "docker", memory: str = "8g",
                 pids_limit: int = 4096, deps_root: Path | None = None, deps_runner=subprocess.run):
        self.image = image or pinned_image()
        if "@sha256:" not in self.image:
            raise ImageNotPinned(f"image not pinned: {self.image!r} names no digest")
        self.docker = docker
        self.memory = memory
        self.pids_limit = pids_limit
        self.cache = None if deps_root is None else DependencyCache(deps_root, self.image, docker,
                                                                    runner=deps_runner)

    def describe(self) -> dict:
        return {"executor": self.name, "image": self.image, "image_digest": self.image.split("@", 1)[1],
                "dependency_cache": None if self.cache is None else str(self.cache.root)}

    def dependencies(self, task: Task, clone: Path, work: Path | None = None) -> dict | None:
        """The task's prefetched dependencies (fetched when absent), or None with no cache root."""
        return None if self.cache is None else self.cache.ensure(task, clone, work)

    def container_args(self, tree: Path, name: str, deps: dict | None = None) -> list[str]:
        user = [f"--user={os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else []
        return [self.docker, "run", "--rm", f"--name={name}", "--network=none", "--cap-drop=ALL",
                "--security-opt=no-new-privileges", f"--pids-limit={self.pids_limit}", f"--memory={self.memory}",
                "--tmpfs=/tmp:exec,mode=1777", "--env=HOME=/tmp", "--env=TMPDIR=/tmp",
                "--env=PYTHONDONTWRITEBYTECODE=1", "--env=CARGO_TARGET_DIR=/tmp/target", *user,
                *dependency_mounts(deps),
                f"--volume={Path(tree).resolve()}:/work", "--workdir=/work", self.image]

    def run(self, tree: Path, entries: list[dict], timeout: int, deps: dict | None = None) -> list[dict]:
        out = []
        for entry in entries:
            junit_dir = Path(tempfile.mkdtemp(prefix="replay-junit-", dir=Path(tree).parent))
            try:
                out.append(self._run_entry(tree, entry, timeout, deps, junit_dir))
            finally:
                force_rmtree(junit_dir)
        return out

    def _run_entry(self, tree: Path, entry: dict, timeout: int, deps: dict | None, junit_dir: Path) -> dict:
        """One entry point in its own container; a pytest one writes its junit report to a directory of
        the scorer's mounted at JUNIT_MOUNT, outside the tree."""
        junit = f"{JUNIT_MOUNT}/report.xml" if entry["kind"] == "pytest" else None
        config = confcut = None
        config_dir = Path(junit_dir).parent / f"{Path(junit_dir).name}-pytest"
        if entry["kind"] == "pytest":
            data, confcut = scorer_pytest_config(tree, entry["path"], "/work")
            config_dir.mkdir(parents=True, exist_ok=True)
            (config_dir / "pytest.ini").write_bytes(data)
            config = f"{PYTEST_CONFIG_MOUNT}/pytest.ini"
        cmd = entry_command(entry["kind"], entry["path"], tree, "python3", entry.get("noconftest", True),
                            junit=junit, config=config, root="/work", confcutdir=confcut)
        if cmd is None:
            force_rmtree(config_dir)
            return _run_entry_result(entry, None, None, "")
        name = f"replay-score-{uuid.uuid4().hex[:16]}"
        args = self.container_args(tree, name, deps)
        args.insert(args.index(self.image), f"--volume={Path(junit_dir).resolve()}:{JUNIT_MOUNT}")
        if config is not None:
            args.insert(args.index(self.image), f"--volume={config_dir.resolve()}:{PYTEST_CONFIG_MOUNT}:ro")
        proc = subprocess.Popen(args + cmd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        try:
            output, _ = proc.communicate(timeout=timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code, output = None, "timeout"
            subprocess.run([self.docker, "kill", name], capture_output=True)
            try:
                proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
        try:
            return _run_entry_result(entry, cmd, code, output, _read_junit(Path(junit_dir) / "report.xml"))
        finally:
            force_rmtree(config_dir)


# ---------------------------------------------------------------------------
# Scoring


class OverlayRefused(RuntimeError):
    """Something the patch made stands where a withheld test goes."""


def _safe_target(tree: Path, rel: str) -> Path:
    """`tree/rel`, refusing when any existing component below the tree is a symlink or a
    non-directory where a directory is needed: the overlay never writes through a link."""
    parts = rel.split("/")
    cur = Path(tree)
    for part in parts[:-1]:
        cur = cur / part
        if os.path.islink(cur) or (cur.exists() and not cur.is_dir()):
            raise OverlayRefused(f"{rel}: {cur.relative_to(tree).as_posix()} is not a directory")
    target = cur / parts[-1]
    if os.path.isdir(target) and not os.path.islink(target):
        raise OverlayRefused(f"{rel}: a directory stands where the test goes")
    return target


def overlay(tree: Path, files: dict[str, bytes | None]) -> None:
    """Lay the withheld tests over a tree: write each file's bytes, delete where None."""
    for rel in sorted(files):
        target = _safe_target(tree, rel)
        data = files[rel]
        if os.path.lexists(target):
            os.unlink(target)
        if data is None:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def conftests_at(clone: Path, commit: str) -> list[str]:
    """Every `conftest.py` path in `commit`'s tree."""
    listing = git_bytes(clone, "ls-tree", "-r", "-z", "--name-only", commit).decode("utf-8", "surrogateescape")
    return sorted(p for p in listing.split("\0") if p and p.split("/")[-1] == "conftest.py")


def protected_changed(clone: Path, base: str, head: str) -> dict[str, bytes | None]:
    """Every protected file (`is_protected_path`) the landing range changed, as the head holds it (None
    where the range deleted it): part of the withheld harness (module doc)."""
    raw = git_bytes(clone, "diff", "--name-status", "--no-renames", "-z", base, head).decode("utf-8", "surrogateescape")
    fields = [f for f in raw.split("\0") if f]
    out: dict[str, bytes | None] = {}
    for status, path in zip(fields[0::2], fields[1::2]):
        if is_protected_path(path):
            out[path] = None if status.startswith("D") else git_bytes(clone, "cat-file", "blob", f"{head}:{path}")
    return out


def withheld_for(task: Task, clone: Path) -> dict[str, bytes | None]:
    """The task's withheld harness: its withheld tests at its head, every `conftest.py` as the head holds
    it (None for one only its base holds), every other protected file the landing range changed as the
    head holds it (`protected_changed`), and a control's overrides laid on top (module doc)."""
    files = withheld_tests(clone, task.base, task.head)
    for path in conftests_at(clone, task.head):
        files[path] = git_bytes(clone, "cat-file", "blob", f"{task.head}:{path}")
    for path in conftests_at(clone, task.base):
        files.setdefault(path, None)
    for path, data in protected_changed(clone, task.base, task.head).items():
        files.setdefault(path, data)
    files.update(dict(task.overrides))
    return files


def has_conftest(files: dict[str, bytes | None]) -> bool:
    """Whether a withheld set lays a conftest in (pytest then runs without `--noconftest`)."""
    return any(v is not None and k.split("/")[-1] == "conftest.py" for k, v in files.items())


def pytest_noconftest(files: dict[str, bytes | None]) -> bool:
    """The `--noconftest` decision of every pytest run of a task whose withheld set is `files`: the scorer's
    (`score_replicate`) and both sides of the eligibility check (replay/eligibility.py) take it from here, so
    they run pytest with exactly the same flags (`entry_command`)."""
    return not has_conftest(files)


def changed_in_tree(tree: Path, base: str) -> list[str]:
    """Every path the working tree differs from `base` in (untracked included), by the tree's own git."""
    git_bytes(tree, "add", "--all")
    raw = git_bytes(tree, "diff", "--cached", "--name-only", "--no-renames", "-z", base)
    return sorted(p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p)


def run_task_tree(tree: Path, task: Task, executor, timeout: int, *, deps: dict | None = None,
                  noconftest: bool = True) -> tuple[str, list[dict]]:
    """Run a task's entry points in a prepared tree: (status, runs). `deps` (a task's prefetched
    dependencies) is handed to an executor that takes it; `noconftest` marks every entry."""
    if not task.entry_points:
        raise ValueError(f"{task.task_id}: no entry points")
    entries = [{**dict(e), "noconftest": noconftest} for e in task.entry_points]
    runs = executor.run(tree, entries, timeout, deps=deps) if deps is not None else \
        executor.run(tree, entries, timeout)
    if any(r["exit"] is None for r in runs):
        return "timeout", runs
    return ("pass" if all(r["exit"] == 0 for r in runs) else "fail"), runs


def score_replicate(task: Task, patch: str | bytes, executor, *, clone: Path, work: Path | None = None,
                    task_wrong: str | None = None, timeout: int = DEFAULT_TIMEOUT) -> Result:
    """Score one replicate's patch (DEFINITIONS.md section 8, "Scoring"), in the order the module doc gives.

    `clone` is the scorer's trusted clone of the task's repository (it must hold
    the head). The patch is applied to a fresh truncated clone at the base made
    under `work` (a temporary directory by default) and removed afterwards.
    """
    data = _as_bytes(patch)
    digest = hashlib.sha256(data).hexdigest()
    desc = executor.describe()
    if task_wrong is not None:
        return Result("task_wrong_exit", detail=task_wrong[:TASK_WRONG_MAX_BYTES], patch_sha256=digest,
                      executor=desc)
    touched = touches_tests(data)
    if touched:
        return Result("rejected_test_patch", detail="the patch's headers name test files", touched_tests=touched,
                      patch_sha256=digest, executor=desc)
    config = touches_test_config(patch_paths(data))
    if config:
        return Result("rejected_test_patch", detail=f"the patch's headers name test configuration files: {', '.join(config)}",
                      touched_tests=config, patch_sha256=digest, executor=desc)
    shadow = shadows_test_modules(patch_paths(data))
    if shadow:
        return Result("rejected_test_patch", detail=f"the patch's headers name modules that shadow the test runner: "
                      f"{', '.join(shadow)}", touched_tests=shadow, patch_sha256=digest, executor=desc)
    holder = Path(tempfile.mkdtemp(prefix="replay-score-", dir=work))
    try:
        deps = executor.dependencies(task, clone, holder) if hasattr(executor, "dependencies") else None
        tree = truncated_clone(clone, task.base, holder / "tree", depth=1)
        if data.strip():
            applied = subprocess.run(["git", *GIT_SAFE, "-C", str(tree), "apply", "--binary",
                                      "--whitespace=nowarn", "-"], input=data, capture_output=True, env=git_env())
            if applied.returncode != 0:
                return Result("apply_failed", detail=applied.stderr.decode("utf-8", "replace")[-2000:],
                              patch_sha256=digest, executor=desc)
        changed = changed_in_tree(tree, task.base)
        touched = [p for p in changed if is_test_path(p)]
        if touched:
            return Result("rejected_test_patch", detail="the applied patch changed test files",
                          touched_tests=touched, patch_sha256=digest, executor=desc)
        config = (touches_test_config(changed) + shadows_test_modules(changed)
                  + changed_test_settings(tree, task.base, changed, clone=clone, head=task.head))
        if config:
            return Result("rejected_test_patch", detail=f"the applied patch changed test configuration: {', '.join(sorted(set(config)))}",
                          touched_tests=sorted(set(config)), patch_sha256=digest, executor=desc)
        files = withheld_for(task, clone)
        try:
            overlay(tree, files)
        except OverlayRefused as exc:
            return Result("rejected_test_patch", detail=f"the patch obstructs a withheld test: {exc}",
                          patch_sha256=digest, executor=desc)
        status, runs = run_task_tree(tree, task, executor, timeout, deps=deps, noconftest=pytest_noconftest(files))
        return Result(status, runs=runs, patch_sha256=digest, executor=desc, dependencies=deps)
    finally:
        force_rmtree(holder)


def score_workspace(task: Task, workspace: Path, executor, *, clone: Path, work: Path | None = None,
                    timeout: int = DEFAULT_TIMEOUT) -> tuple[Result, str]:
    """Score an agent's finished workspace: its task-wrong marker, else its patch. Returns (result, patch)."""
    reason = task_wrong_reason(workspace)
    patch = "" if reason is not None else extract_patch(workspace, task.base, clone)
    return score_replicate(task, patch, executor, clone=clone, work=work, task_wrong=reason,
                           timeout=timeout), patch
