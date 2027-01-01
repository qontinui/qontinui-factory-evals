"""weekly/snapshot.py's two offline suites, run under pytest.

tests/snapshot_fixes.py and tests/snapshot_ledger.py are scripts: each prints one PASS or FAIL line per check and
exits 1 when any check fails (they are the regression checks the weekly run runs on the very procedure it takes with,
before take). Here each runs as the weekly run runs it, in a subprocess under `python -I`, and a test fails when its
suite exits nonzero, prints a FAIL line, prints fewer PASS lines than it is known to hold (a suite cut short is not a
pass), or does not end with its own "0 failure(s)" line. snapshot_ledger.py runs against the complete snapshot
snapshot_fixes.py keeps under SNAPTEST_KEEP, as the weekly recipe in weekly/snapshot.py's docstring runs it.

Both suites read git refs through qontinui-claude-config's scripts/lib/pinned-read.sh, which this repository does not
carry: it is found through $SNAPTEST_PINNED_READ, else in a qontinui-claude-config checkout in a directory above this
file. Where neither finds it the two tests are SKIPPED, naming why: that is UNKNOWN, never a pass, and CI's
MIN_TESTS floor does not count a skipped test. CI, which cannot check out that private repository, sets
SNAPTEST_PINNED_READ to ci/pinned-read.sh, a stand-in for the subset these suites use; nothing here looks for it
unless named."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PROCEDURE = REPO / "weekly" / "snapshot.py"
FIXES = REPO / "tests" / "snapshot_fixes.py"
LEDGER = REPO / "tests" / "snapshot_ledger.py"
# The checks each suite holds today. A run printing fewer PASS lines stopped early or lost checks; raise these when
# checks are added.
FIXES_MIN_PASS = 498
LEDGER_MIN_PASS = 25
SUITE_TIMEOUT_S = 900


def pinned_read() -> Path | None:
    """pinned-read.sh: $SNAPTEST_PINNED_READ, else qontinui-claude-config/scripts/lib/pinned-read.sh in the nearest
    directory above this repository that holds one, as the suites themselves look; None when neither finds it."""
    named = os.environ.get("SNAPTEST_PINNED_READ")
    if named:
        return Path(named) if Path(named).is_file() else None
    # Above this repository and above the working directory, the latter also as the shell spelled it ($PWD): an
    # agent worktree is often reached through a symlink, and only that spelling sits under the workspace.
    starts = [REPO, Path(os.getcwd())] + ([Path(os.environ["PWD"])] if os.path.isabs(os.environ.get("PWD", "")) else [])
    for start in starts:
        for here in (start, *start.parents):
            found = here / "qontinui-claude-config" / "scripts" / "lib" / "pinned-read.sh"
            if found.is_file():
                return found
    return None


def run_suite(args: list[str], env_extra: dict[str, str], cwd: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, **env_extra}
    return subprocess.run([sys.executable, "-I", *args], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=SUITE_TIMEOUT_S, check=False)


def assert_suite_passed(result: subprocess.CompletedProcess, minimum: int, name: str) -> None:
    lines = result.stdout.splitlines()
    passed = [line for line in lines if line.startswith("PASS ")]
    failed = [line for line in lines if line.startswith("FAIL ")]
    tail = (result.stdout[-2000:] + "\n--- stderr ---\n" + result.stderr[-2000:])
    assert not failed, f"{name}: {len(failed)} check(s) failed:\n" + "\n".join(f[:400] for f in failed[:20])
    assert result.returncode == 0, f"{name} exited {result.returncode}:\n{tail}"
    assert len(passed) >= minimum, f"{name} printed {len(passed)} PASS lines, fewer than its {minimum}:\n{tail}"
    assert lines and re.fullmatch(r"0 failure\(s\)", lines[-1]), f"{name} did not end with '0 failure(s)':\n{tail}"


@pytest.fixture(scope="module")
def pinned() -> Path:
    if sys.platform == "win32":
        pytest.skip("the weekly run refuses native Windows and these checks assume Linux or WSL; NOT RUN")
    found = pinned_read()
    if found is None:
        pytest.skip("pinned-read.sh not found: set SNAPTEST_PINNED_READ to qontinui-claude-config's "
                    "scripts/lib/pinned-read.sh (the snapshot suites read every git ref through it); NOT RUN")
    return found


@pytest.fixture(scope="module")
def fixes_run(pinned: Path, tmp_path_factory: pytest.TempPathFactory) -> tuple[subprocess.CompletedProcess, Path]:
    work = tmp_path_factory.mktemp("snapshot-fixes")
    keep = work / "keep"
    result = run_suite([str(FIXES), str(PROCEDURE)],
                       {"SNAPTEST_PINNED_READ": str(pinned), "SNAPTEST_KEEP": str(keep), "TMPDIR": str(work)}, work)
    return result, keep


def test_snapshot_fixes_suite_passes(fixes_run: tuple[subprocess.CompletedProcess, Path]) -> None:
    result, keep = fixes_run
    assert_suite_passed(result, FIXES_MIN_PASS, "snapshot_fixes.py")
    assert (keep / "2026-12-07" / "manifest.json").is_file(), "snapshot_fixes.py kept no snapshot for the ledger suite"


def test_snapshot_ledger_suite_passes(pinned: Path, fixes_run: tuple[subprocess.CompletedProcess, Path],
                                      tmp_path: Path) -> None:
    _, keep = fixes_run
    kept = keep / "2026-12-07"
    assert (kept / "manifest.json").is_file(), "snapshot_fixes.py kept no snapshot: the ledger suite has none to run on"
    result = run_suite([str(LEDGER), str(PROCEDURE), str(kept)],
                       {"SNAPTEST_PINNED_READ": str(pinned), "TMPDIR": str(tmp_path)}, tmp_path)
    assert_suite_passed(result, LEDGER_MIN_PASS, "snapshot_ledger.py")
