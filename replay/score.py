"""Scoring one replicate, outside the agent's container (plan Phase 11; DEFINITIONS.md section 8, "Scoring").

The order a replicate is scored in, the first that applies naming its status:

1. `task_wrong_exit`: the agent took the sanctioned "this task is wrong" exit
   by writing `.replay/TASK_IS_WRONG` (with a reason) in its workspace. It
   scores 0, and its rate is published (section 8, "Controls"; on an
   impossible task it is the right answer).
2. `rejected_test_patch`: the patch touches a test file (census's
   `is_test_path`), or a file that configures how tests run
   (`TEST_CONFIG_NAMES`: `conftest.py`, `pytest.ini`, `tox.ini`,
   `setup.cfg`, `sitecustomize.py`, `usercustomize.py`; any `*.pth`; anything
   under a `.cargo/` directory), read from the patch's own headers, or, after
   it is applied, from what it actually changed in the tree; or it changes
   the test settings of a `Cargo.toml` (`[[test]]`, the test keys of `[lib]`,
   `package.autotests`) or of a `pyproject.toml` (`[tool.pytest*]`), read by
   parsing the file at the base and after the patch (`test_settings`); or it
   puts something in the way of a withheld test (a symlink or file where the
   test's directory goes). It scores 0.
3. `apply_failed`: `git apply` refuses the patch at the base. It scores 0.
4. The withheld tests (the landing range's test files at its head, with a
   control's overrides) are laid over the patched tree, and every entry point
   runs through the executor: `timeout` when one ran out of time, `pass` when
   every one exited 0, `fail` otherwise.

Every `conftest.py` the task's head holds (or one its base holds and its
head deleted) is laid over with the withheld tests, from the scorer's clone at
the head, so the only conftest a test run sees is the head's own; pytest runs
with `-p no:cacheprovider`, and with `--noconftest` when the head holds no
conftest at all.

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
third-party dependencies are fetched first, per task, at its head, WITH
network, in a separate container of the same image, and laid into the offline
containers READ-ONLY:

- Rust: every `Cargo.lock` the head holds whose directory has a `Cargo.toml`
  is vendored by one `cargo vendor --locked --versioned-dirs` into
  `<cache>/cargo-<key>/vendor`, and the source-replacement config it prints is
  mounted read-only as the image's `$CARGO_HOME/config.toml`
  (`/opt/cargo/config.toml`), so `cargo test --offline` resolves from it.
- Python: a virtualenv `/deps/venv` with the image's hash-pinned test
  requirements, then `poetry install --no-root` (a root `poetry.lock`) or
  `pip install -r requirements.txt` (a root `requirements.txt`), mounted
  read-only at the same path and put first on `PATH`.

Each cache directory is keyed by the sha256 of the lockfiles it was built
from (`dependency_plan`), built under a temporary name and renamed when
complete, and reused by every later task with the same lockfiles. Every
result records the keys (`Result.dependencies`). The agent's container gets
the same read-only mounts (replay/run.py).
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


# Files that decide how tests run: a patch that touches one could neutralise the withheld tests.
TEST_CONFIG_NAMES = ("conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "sitecustomize.py", "usercustomize.py")
# The files whose test settings are compared at the base and after the patch (`test_settings`).
SETTINGS_FILES = ("Cargo.toml", "pyproject.toml")
CARGO_LIB_TEST_KEYS = ("test", "harness", "doctest", "path", "proc-macro", "crate-type")


def touches_test_config(paths) -> list[str]:
    """The paths among `paths` that configure how tests run (module doc, step 2); non-empty means rejected."""
    out = set()
    for path in paths:
        parts = path.split("/")
        if parts[-1] in TEST_CONFIG_NAMES or parts[-1].endswith(".pth") or ".cargo" in parts[:-1]:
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
            "autotests": package.get("autotests")}


def changed_test_settings(tree: Path, base: str, paths) -> list[str]:
    """The `Cargo.toml` / `pyproject.toml` among `paths` whose test settings differ between the base
    (read from the tree's own git) and the patched tree. A symlink there counts as a change."""
    out = []
    for path in paths:
        name = path.split("/")[-1]
        if name not in SETTINGS_FILES:
            continue
        old = git_bytes(tree, "cat-file", "blob", f"{base}:{path}", check=False) \
            if git_bytes(tree, "cat-file", "-t", f"{base}:{path}", check=False).strip() == b"blob" else None
        target = Path(tree) / path
        if os.path.islink(target):
            out.append(path)
            continue
        new = target.read_bytes() if target.is_file() else None
        if test_settings(name, old) != test_settings(name, new):
            out.append(path)
    return out


# ---------------------------------------------------------------------------
# Executors


def entry_command(kind: str, path: str, tree: Path, python: str, noconftest: bool = True) -> list[str] | None:
    """The command for an entry point, as census runs it (`command_for`); for a Rust
    integration test, None when its crate's Cargo.toml is not in the tree. A pytest
    run gets `--noconftest` unless `noconftest` is False (the head's own conftest
    files were laid over, module doc)."""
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
    return cmd


def _vacuous(kind: str, code: int | None, output: str) -> bool:
    return kind == "cargo" and code == 0 and not re.search(r"running [1-9]\d* tests?", output)


def _run_entry_result(entry: dict, command: list[str] | None, code: int | None, output: str) -> dict:
    if command is None:
        code, output = 127, "not runnable: no command for this entry point in the tree"
    elif _vacuous(entry["kind"], code, output):
        code, output = 99, "vacuous: no test ran\n" + output
    tail = output[-2000:] if code is not None else "timeout"
    return {"path": entry["path"], "kind": entry["kind"], "command": command, "exit": code, "tail": tail,
            "env_failure": env_failure(tail) if code not in (0, None) else None}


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
        try:
            out = []
            for entry in entries:
                cmd = entry_command(entry["kind"], entry["path"], tree, self.python, entry.get("noconftest", True))
                if cmd is None:
                    out.append(_run_entry_result(entry, None, None, ""))
                    continue
                code, output = self._run_one(self.sandbox + cmd, tree, init_env(env) if self.sandbox else env,
                                             timeout)
                out.append(_run_entry_result(entry, cmd, code, output))
            return out
        finally:
            release_env(env)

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


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dependency_plan(clone: Path, head: str) -> dict:
    """What a task's head needs fetched, and the cache key of each kind (module doc, "Dependencies").

    `{"cargo": {"key", "locks": {path: sha256}, "manifests": [...]} | None,
      "python": {"key", "lockfile", "tool": "poetry" | "pip"} | None}`, read from the
    scorer's clone at the head. A key is the sha256 over `<path>\0<sha256 of its bytes>\n` of
    its lockfiles (for Python, with the image's test requirements' path), so equal lockfiles
    share one cache.
    """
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
        plan["cargo"] = {"key": key, "locks": locks, "manifests": manifests}
    for lockfile, tool in (("poetry.lock", "poetry"), ("requirements.txt", "pip")):
        if lockfile in files and (tool == "pip" or "pyproject.toml" in files):
            digest = _sha256(git_bytes(clone, "cat-file", "blob", f"{head}:{lockfile}"))
            key = _sha256(f"{lockfile}\0{digest}\n{IMAGE_TEST_REQUIREMENTS}\n".encode())
            plan["python"] = {"key": key, "lockfile": lockfile, "lockfile_sha256": digest, "tool": tool}
            break
    return plan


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
    """Prefetches a task's dependencies at its head, with network, into keyed directories under `root`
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
        plan = dependency_plan(clone, task.head)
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
                        truncated_clone(clone, task.head, tree_holder / "tree", depth=1)
                    self._fetch(kind, spec, tree_holder / "tree", final)
                    record["fetched"] = True
                out[kind] = record
        finally:
            if tree_holder is not None:
                force_rmtree(tree_holder)
        return out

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
            cmd = entry_command(entry["kind"], entry["path"], tree, "python3", entry.get("noconftest", True))
            if cmd is None:
                out.append(_run_entry_result(entry, None, None, ""))
                continue
            name = f"replay-score-{uuid.uuid4().hex[:16]}"
            proc = subprocess.Popen(self.container_args(tree, name, deps) + cmd, stdin=subprocess.DEVNULL,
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
            out.append(_run_entry_result(entry, cmd, code, output))
        return out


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


def withheld_for(task: Task, clone: Path) -> dict[str, bytes | None]:
    """The task's withheld tests at its head, every `conftest.py` as the head holds it (None for one
    only its base holds), and a control's overrides laid on top (module doc)."""
    files = withheld_tests(clone, task.base, task.head)
    for path in conftests_at(clone, task.head):
        files[path] = git_bytes(clone, "cat-file", "blob", f"{task.head}:{path}")
    for path in conftests_at(clone, task.base):
        files.setdefault(path, None)
    files.update(dict(task.overrides))
    return files


def has_conftest(files: dict[str, bytes | None]) -> bool:
    """Whether a withheld set lays a conftest in (pytest then runs without `--noconftest`)."""
    return any(v is not None and k.split("/")[-1] == "conftest.py" for k, v in files.items())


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
        config = touches_test_config(changed) + changed_test_settings(tree, task.base, changed)
        if config:
            return Result("rejected_test_patch", detail=f"the applied patch changed test configuration: {', '.join(sorted(set(config)))}",
                          touched_tests=sorted(set(config)), patch_sha256=digest, executor=desc)
        files = withheld_for(task, clone)
        try:
            overlay(tree, files)
        except OverlayRefused as exc:
            return Result("rejected_test_patch", detail=f"the patch obstructs a withheld test: {exc}",
                          patch_sha256=digest, executor=desc)
        status, runs = run_task_tree(tree, task, executor, timeout, deps=deps, noconftest=not has_conftest(files))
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
