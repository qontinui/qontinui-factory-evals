"""What an interrupted weekly run left in its scratch directory: weekly/run.py --resume reads it through here.

Plan 2026-12-15-horizon-weekly-run-resumes-an-interrupted-run, Phase 1. Pure functions over a scratch directory:
they read files and decide nothing about coord, git or the network. weekly/run.py owns every re-check that runs
a child (status, the STATUS.md blob at R, verify) and every decision about what to rebuild.

What a scratch directory of weekly/run.py holds, in the order the run writes it:

    STATUS.md, STATUS.md.pin   read_dev_notes: STATUS.md at R through pinned-read.sh --save, R in the sidecar
    snapshots/<date>/          take: manifest.json and the snapshot's files
    STATUS.new.md              status: STATUS.md with this snapshot's line
    pins.json                  the pin check
    ledger/snapshots/          compute's input, derived
    tables/<date>/             compute's output plus a copy of pins.json
    publish/, commit-msg.txt, run.json   the plan, written last
    run.pid                    the pid of the run that owns the directory, removed when that run finishes
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
TABLE_FILES = ("table.json", "table.md", "pins.json")
PIDFILE = "run.pid"


@dataclass
class ResumeState:
    """What inspect() found. `problem` names the first missing piece that makes a resume impossible, or is None."""

    scratch: Path
    date: str | None = None
    problem: str | None = None
    snap_dir: Path | None = None
    manifest_path: Path | None = None
    manifest_sha: str | None = None
    manifest: dict | None = None
    status_md: Path | None = None
    pin: dict | None = None
    status_new: Path | None = None
    pins_path: Path | None = None
    pins: dict | None = None
    table_dir: Path | None = None
    table_state: str = "absent"  # absent | partial | complete
    notes: list[str] = field(default_factory=list)

    @property
    def pins_answered(self) -> bool:
        """pins.json parses and its door answered: the only pins.json a resume reuses."""
        door = (self.pins or {}).get("door")
        return isinstance(door, dict) and door.get("answered") is True


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_date(scratch: Path, date: str | None) -> tuple[str | None, str | None]:
    """The snapshot date to resume, and None; or None and why not. --date wins; else the single snapshots/* dir."""
    snaps = scratch / "snapshots"
    if date is not None:
        if not (snaps / date).is_dir():
            return None, f"{snaps / date} does not exist: no snapshot of --date {date} to resume"
        return date, None
    found = sorted(p.name for p in snaps.iterdir() if p.is_dir()) if snaps.is_dir() else []
    found = [d for d in found if DATE.match(d)]
    if not found:
        return None, f"{snaps} holds no snapshots/<YYYY-MM-DD> directory: take never wrote one, nothing to resume"
    if len(found) > 1:
        return None, f"{snaps} holds several snapshots ({', '.join(found)}): name the one to resume with --date"
    return found[0], None


def parse_pin(path: Path) -> dict | None:
    """A pinned-read.sh `--save` sidecar: its `pin:` line's fields plus the raw blob/root/ref/path lines, or None.

    Line 1 is `pin: ref=... sha=<sha> path=... state=FOUND type=blob measured=...`; then `blob=`, `root=`, `ref=`
    and `path=`, one per line, raw (qontinui-claude-config scripts/lib/pinned-read.sh, `cat ... --save`)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if not lines or not lines[0].startswith("pin: "):
        return None
    head = dict(tok.split("=", 1) for tok in lines[0][len("pin: "):].split() if "=" in tok)
    raw = dict(ln.split("=", 1) for ln in lines[1:] if "=" in ln)
    sha, blob = head.get("sha", ""), raw.get("blob", "")
    if head.get("state") != "FOUND" or not HEX40.match(sha) or not HEX40.match(blob):
        return None
    return {"sha": sha, "blob": blob, "state": head["state"], "root": raw.get("root"), "ref": raw.get("ref"),
            "path": raw.get("path")}


def read_json(path: Path) -> dict | None:
    """A JSON object file, or None when it is absent or does not parse (a file that does not parse is absent)."""
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def table_state(table_dir: Path, pins_path: Path) -> str:
    """`complete` when all three files are there, table.json parses and the table's pins.json is byte for byte the
    scratch pins.json; `partial` when the directory exists otherwise; `absent` when it does not."""
    if not table_dir.is_dir():
        return "absent"
    if not all((table_dir / name).is_file() for name in TABLE_FILES):
        return "partial"
    if read_json(table_dir / "table.json") is None:
        return "partial"
    try:
        if (table_dir / "pins.json").read_bytes() != pins_path.read_bytes():
            return "partial"
    except OSError:
        return "partial"
    return "complete"


def compare_tables(a: Path, b: Path) -> str | None:
    """The first of table.json, table.md and pins.json whose bytes differ between two table dirs, or None."""
    for name in TABLE_FILES:
        try:
            if (a / name).read_bytes() != (b / name).read_bytes():
                return name
        except OSError:
            return name
    return None


def same_but_chain(a: Path, b: Path) -> bool:
    """Two STATUS files hold the same lines, except a `chain:` line (status stamps the time it verified the chain).

    A file that cannot be read compares unequal. A truncated STATUS.new.md lacks lines, so it compares unequal."""
    try:
        la = a.read_bytes().split(b"\n")
        lb = b.read_bytes().split(b"\n")
    except OSError:
        return False
    if len(la) != len(lb):
        return False
    return all(x == y or (x.startswith(b"chain: ") and y.startswith(b"chain: ")) for x, y in zip(la, lb))


def inspect(scratch: Path, date: str | None) -> ResumeState:
    """Read which artifacts an interrupted run left. Sets `problem` when a resume cannot start: no scratch dir, no
    single snapshot, no manifest.json that parses, no STATUS.md or no STATUS.md.pin sidecar naming R."""
    st = ResumeState(scratch=scratch)
    if not scratch.is_dir():
        st.problem = f"--scratch {scratch} does not exist: there is no interrupted run to resume"
        return st
    st.date, st.problem = find_date(scratch, date)
    if st.date is None:
        return st
    st.snap_dir = scratch / "snapshots" / st.date
    manifest = st.snap_dir / "manifest.json"
    if not manifest.is_file():
        st.problem = f"{manifest} is missing: take did not finish, so a fresh take is needed (a fresh scratch dir)"
        return st
    st.manifest_path = manifest
    st.manifest_sha = sha256_file(manifest)
    st.manifest = read_json(manifest)
    if st.manifest is None:
        st.problem = f"{manifest} does not parse: take was cut short writing it; start a fresh scratch dir"
        return st
    st.status_md = scratch / "STATUS.md"
    if not st.status_md.is_file():
        st.problem = f"{st.status_md} is missing: R and the STATUS.md read at it cannot be restored"
        return st
    pin_path = scratch / "STATUS.md.pin"
    if not pin_path.is_file():
        st.problem = f"{pin_path} is missing: R, the dev-notes commit the snapshot chained onto, is not recorded"
        return st
    st.pin = parse_pin(pin_path)
    if st.pin is None:
        st.problem = f"{pin_path} is not a pinned-read.sh FOUND sidecar: R cannot be read from it"
        return st
    new = scratch / "STATUS.new.md"
    st.status_new = new if new.is_file() else None
    st.pins_path = scratch / "pins.json"
    st.pins = read_json(st.pins_path)
    if st.pins_path.exists() and st.pins is None:
        st.notes.append("pins.json does not parse: treated as absent")
    st.table_dir = scratch / "tables" / st.date
    st.table_state = table_state(st.table_dir, st.pins_path)
    return st


# --- the run that owns a scratch dir ---------------------------------------------------------------------------
#
# Every run claims <scratch>/run.pid with {"pid", "started_at"}: started_at is the process's creation time in epoch
# seconds, read the same way a later --resume reads a live pid's, so a pid the kernel has since handed to another
# process is told apart from the run that wrote the file.

START_TOLERANCE_SECS = 2.0  # creation times are whole seconds on macOS and btime-based on Linux


def process_start(pid: int) -> float | None:
    """A process's creation time in epoch seconds, or None where it cannot be read."""
    try:
        if sys.platform.startswith("linux"):
            stat = Path(f"/proc/{pid}/stat").read_text()
            fields = stat[stat.rindex(")") + 2:].split()  # fields 3.. of proc(5); the comm may hold spaces
            ticks = int(fields[22 - 3])
            btime = next(int(ln.split()[1]) for ln in Path("/proc/stat").read_text().splitlines()
                         if ln.startswith("btime "))
            return btime + ticks / os.sysconf("SC_CLK_TCK")
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            try:
                times = [wintypes.FILETIME() for _ in range(4)]
                if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                    return None
                created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                return created / 1e7 - 11644473600  # FILETIME is 100 ns ticks since 1601-01-01
            finally:
                kernel32.CloseHandle(handle)
        if sys.platform == "darwin":
            out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                                 timeout=10, check=False, env=dict(os.environ, LC_ALL="C"))
            text = " ".join(out.stdout.split())
            return time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")) if out.returncode == 0 and text else None
    except (OSError, ValueError, IndexError, StopIteration, subprocess.SubprocessError):
        return None
    return None


def read_pidfile(path: Path) -> dict | None:
    data = read_json(path)
    return data if data is not None and isinstance(data.get("pid"), int) and data["pid"] > 0 else None


def release_stale(path: Path, judged: bytes | None) -> None:
    """Remove run.pid only if it still holds the bytes judged stale: a claim another run made since is kept."""
    if judged is None:
        return
    try:
        if path.read_bytes() == judged:
            path.unlink()
    except FileNotFoundError:
        pass


def claim_pidfile(path: Path, judged: bytes | None) -> None:
    """Claim the scratch dir for this process: drop the stale record judged dead, then create run.pid with
    O_CREAT|O_EXCL. FileExistsError means another run claimed it first."""
    release_stale(path, judged)
    started = process_start(os.getpid())
    record = {"pid": os.getpid(), "started_at": started if started is not None else time.time(),
              "started_source": "process creation time" if started is not None else "time written (creation "
              "time unreadable)"}
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def pid_alive(pid: int) -> bool:
    """Whether a process with this pid exists. A pid this process may not signal or open exists."""
    if os.name == "nt":  # os.kill would terminate it there; ask the kernel instead
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: it exists, as POSIX's PermissionError
        code = ctypes.c_ulong()
        try:
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def pid_argv(pid: int) -> list[str] | None:
    """The process's arguments from /proc, or None where they cannot be read."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]


def live_owner(path: Path) -> tuple[str | None, bytes | None]:
    """(why the run recorded in run.pid may still be running, or None; the pidfile bytes judged).

    Not running: no pidfile, a dead pid, this process, a live pid none of whose arguments is a file named run.py,
    or a live pid whose creation time differs from the recorded started_at (the pid was reused). Running: a live pid
    created at started_at. A live pid whose creation time cannot be compared is UNKNOWN and counts as running,
    because resuming under a live writer would race it; the reason then names the remedy."""
    try:
        judged = path.read_bytes()
    except FileNotFoundError:
        return None, None
    except OSError:
        judged = None
    rec = read_pidfile(path)
    if rec is None or rec["pid"] == os.getpid() or not pid_alive(rec["pid"]):
        return None, judged
    pid = rec["pid"]
    argv = pid_argv(pid)
    if argv is not None and not any(os.path.basename(a) == "run.py" for a in argv):
        return None, judged
    recorded, actual = rec.get("started_at"), process_start(pid)
    if isinstance(recorded, (int, float)) and not isinstance(recorded, bool) and actual is not None:
        if abs(actual - recorded) > START_TOLERANCE_SECS:
            return None, judged
        return (f"pid {pid} is alive and was created at the recorded started_at {recorded}: it is the run that owns "
                "this scratch dir; resume only once it has died"), judged
    return (f"pid {pid} is alive and its creation time cannot be compared with run.pid's started_at "
            f"({recorded!r}): confirm the original run is gone, then delete {path}"), judged
