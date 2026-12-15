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
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
TABLE_FILES = ("table.json", "table.md", "pins.json")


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
