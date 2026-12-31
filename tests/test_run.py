"""weekly/run.py: the weekly runner's stops, its publish plan, and where its bearer may and may not appear.

Every test builds a throwaway evaluator checkout (E) holding the real weekly/run.py beside FAKE procedure,
suites, pin check and compute; a throwaway qontinui-claude-config (C) whose coord-tenant-credential.sh and
pinned-read.sh are stubs; and a qontinui-dev-notes clone (D) of a local bare origin. coord's /mcp door is a
loopback HTTP server. Nothing reaches the network.
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUN_PY = ROOT / "weekly" / "run.py"
RESUME_PY = ROOT / "weekly" / "resume.py"
TAKEN_STARTED = "2027-01-04T06:00:01.250000Z"
TENANT = "c231d9da-1111-4222-8333-444455556666"
POST_TENANT = "abcdef01-1111-4222-8333-444455556666"
FINDING_ID = "0f1e2d3c-4b5a-4968-8776-655443322110"
SIG = "SIGNATUREwithheldXYZ987"
PREV_MANIFEST = b'{"date":"2026-12-09","files":{},"prev":null}\n'

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None,
                                reason="needs bash and git")


def b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


TOKEN = f"{b64({'alg': 'none'})}.{b64({'tenant_id': TENANT, 'device_id': 'dev'})}.{SIG}"


def git(*args, cwd: Path) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                           "commit.gpgsign=false", "-c", "init.defaultBranch=main", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def write(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    if mode is not None:
        path.chmod(mode)


# --- the fakes ------------------------------------------------------------------------------------------------

CTC_LIB = r'''
ctc_owner_tenant() {
  echo "$CTC_TMP $(stat -c %a "$CTC_TMP")" >> "$FAKE_LOG/ctc_called"
  CTC_STATE="$FAKE_CTC_STATE"; CTC_TENANT=""; CTC_NOTE="fake note: state $FAKE_CTC_STATE"; CTC_BEARER_SRC=""
  if [ "$CTC_STATE" = proven ]; then
    CTC_TENANT="$FAKE_TENANT"; CTC_BEARER_SRC=env
    printf 'Authorization: Bearer %s\n' "$FAKE_TOKEN" > "$CTC_TMP/bearer.hdr"
  fi
}
ctc_expected_tenant() {
  if [ -n "${FAKE_POST_TENANT:-}" ]; then CTC_EXPECTED_STATE=resolved; CTC_EXPECTED_TENANT="$FAKE_POST_TENANT"
  else CTC_EXPECTED_STATE=unknown; CTC_EXPECTED_TENANT=""; CTC_EXPECTED_NOTE="no binding to act for"; fi
}
ctc_stage_for_tenant() { printf 'Authorization: Bearer %s\n' "$FAKE_TOKEN" > "$CTC_TMP/bearer.hdr"; printf env; }
'''

PINNED_READ = r'''
#!/usr/bin/env bash
root=.
if [ "$1" = --root ]; then root=$2; shift 2; fi
case "$1" in
  sha) git -C "$root" rev-parse --verify "$2^{commit}" || exit 2 ;;
  cat)
    t=$(git -C "$root" cat-file -t "$2:$3" 2>/dev/null) || exit 1
    [ "$t" = blob ] || exit 1
    if [ "${4:-}" = --save ]; then
      git -C "$root" cat-file blob "$2:$3" > "$5"
      # the sidecar in pinned-read.sh's real format: the pin: line, then blob= root= ref= path= raw
      sha=$(git -C "$root" rev-parse --verify "$2^{commit}"); oid=$(git -C "$root" rev-parse "$2:$3")
      printf 'pin: ref=%s sha=%s path=%s state=FOUND type=blob measured=2027-01-04T00:00:00Z\nblob=%s\nroot=%s\nref=%s\npath=%s\n' \
        "$2" "$sha" "$3" "$oid" "$(cd "$root" && pwd)" "$2" "$3" > "$5.pin"
    else git -C "$root" cat-file blob "$2:$3"; fi ;;
  *) exit 2 ;;
esac
'''

SNAPSHOT = r'''
import hashlib, json, os, sys
from pathlib import Path
log = Path(os.environ["FAKE_LOG"])
args = sys.argv[1:]
cmd = args[0]
(log / f"argv-{cmd}.json").write_text(json.dumps(args))
opt = {args[i]: args[i + 1] for i in range(1, len(args) - 1) if args[i].startswith("--")}
if cmd == "take":
    (log / "took").write_text(json.dumps({
        "jwt_is_run_bearer": os.environ.get("COORD_DEVICE_JWT") == os.environ["FAKE_TOKEN"],
        "tenant": os.environ.get("QONTINUI_TENANT_ID"), "prev_ref": opt["--prev-ref"],
        "procedure_commit": opt["--procedure-commit"], "phase": opt["--phase"],
        "coord_http_url": os.environ.get("COORD_HTTP_URL"),
        "plan_library_api_url": os.environ.get("PLAN_LIBRARY_API_URL")}))
    with open(log / "takes", "a") as takes:
        takes.write(opt["--out"] + "\n")
    code = int(os.environ.get("FAKE_TAKE_EXIT", "0"))
    out = Path(opt["--out"]); out.mkdir(parents=True)
    (out / "work-units.jsonl.gz").write_bytes(b"rows")
    prev = hashlib.sha256(Path(os.environ["FAKE_PREV_MANIFEST"]).read_bytes()).hexdigest()
    (out / "manifest.json").write_text(json.dumps({"date": opt["--date"], "prev": prev,
        "procedure": {"commit": opt["--procedure-commit"]}, "taken": {"started": os.environ["FAKE_TAKEN_STARTED"]},
        "files": {"work-units": {"path": "work-units.jsonl.gz"}, "reverts": {"path": None}}}) + "\n")
    sys.exit(code)
if cmd == "verify":
    import subprocess
    rel = f"ledgers/horizon/snapshots/{opt['--date']}/manifest.json"
    ok = subprocess.run(["git", "-C", opt["--root"], "cat-file", "-e", f"{opt['--ref']}:{rel}"]).returncode == 0
    sys.exit(int(os.environ.get("FAKE_VERIFY_EXIT", "0")) if ok else 1)
if cmd == "status":
    snap = Path(opt["--snapshot-dir"])
    sha = hashlib.sha256((snap / "manifest.json").read_bytes()).hexdigest()
    # as the real status does: drop the old chain: line, add this snapshot's line and a chain: line stamped now
    # (FAKE_CHAIN_STAMP stands for now, so a test controls which runs share a stamp)
    lines = [ln for ln in Path(opt["--status-in"]).read_text().splitlines() if not ln.startswith("chain: ")]
    lines += [f"snapshot: {snap.name} manifest={sha} prev=x rows=1",
              f"chain: {sum(ln.startswith('snapshot: ') for ln in lines) + 1} snapshots, verified "
              f"{os.environ['FAKE_CHAIN_STAMP']}"]
    Path(opt["--status-out"]).write_text("\n".join(lines) + "\n")
    sys.exit(int(os.environ.get("FAKE_STATUS_EXIT", "0")))
if cmd == "scan":
    print("scanned")
    sys.exit(int(os.environ.get("FAKE_SCAN_EXIT", "0")))
sys.exit(2)
'''

SUITE = r'''
import os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
log = Path(os.environ["FAKE_LOG"])
(log / f"suite-{name}").write_text("jwt" if os.environ.get("COORD_DEVICE_JWT") else "no-jwt")
if Path("run.pid").is_file():  # the suite runs in the scratch dir: what run.pid holds while the run is live
    (log / "run.pid-during").write_bytes(Path("run.pid").read_bytes())
if os.environ.get("FAKE_SUITE_SLEEP"):
    import time
    (log / "suite-sleeping").write_text("x")
    time.sleep(float(os.environ["FAKE_SUITE_SLEEP"]))
if os.environ.get("SNAPTEST_KEEP"):
    (Path(os.environ["SNAPTEST_KEEP"]) / "2026-12-07").mkdir(parents=True, exist_ok=True)
if os.environ.get("FAKE_SUITE_FAIL") == name:
    print("check R9/x FAILED"); sys.exit(1)
'''

RATIFIED = r'''
import argparse, json, os, sys
from pathlib import Path
(Path(os.environ["FAKE_LOG"]) / "argv-pins.json").write_text(json.dumps(sys.argv[1:]))
ap = argparse.ArgumentParser()
for a in ("--status", "--ctc-state", "--owner-tenant", "--ctc-note", "--bearer-file", "--coord", "--out",
          "--coord-revive"):
    ap.add_argument(a)
ap.add_argument("--live", action="store_true")
a = ap.parse_args()
assert os.environ["FAKE_TOKEN"] in open(a.bearer_file).read()
dead = os.environ.get("FAKE_DOOR") == "dead"
door = {"answered": not dead, "reason": "https://x/mcp answered HTTP 503" if dead else None,
        "reads_sent": 6, "reads_answered": 0 if dead else 6, "url": a.coord + "/mcp"}
state = "pin UNKNOWN" if dead else "ratified in session, not recorded in coord"
json.dump({"state": state, "drift": None if dead else 3, "door": door, "owner_tenant": a.owner_tenant},
          open(a.out, "w"))
if os.environ.get("FAKE_PINS_GARBAGE"):
    open(a.out, "wb").write(b"\xff not json")
print("pins:", state)
'''

COMPUTE = r'''
import argparse, json, os, sys
from pathlib import Path
(Path(os.environ["FAKE_LOG"]) / "argv-compute.json").write_text(json.dumps(sys.argv[1:]))
ap = argparse.ArgumentParser()
ap.add_argument("snapshots_dir"); ap.add_argument("date")
ap.add_argument("--out"); ap.add_argument("--script-commit"); ap.add_argument("--pins")
a = ap.parse_args()
root = Path(a.snapshots_dir)
assert (root / "2026-12-09" / "manifest.json").is_file(), "published snapshot missing"
assert (root / a.date / "manifest.json").is_file(), "new snapshot missing"
out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
kill = os.environ.get("FAKE_KILL_PARENT_ONCE")
once = Path(os.environ["FAKE_LOG"]) / "killed-parent"
def die_here(where):
    if kill == where and not once.exists():
        import signal
        once.write_text(where)
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit(9)
die_here("start")
(out / "table.json").write_text(json.dumps({"script": a.script_commit}) + "\n")
die_here("after-table-json")
(out / "table.md").write_text("# table\n")
'''

OWED = r'''
import argparse, hashlib, json, os, sys
from pathlib import Path
log = Path(os.environ["FAKE_LOG"])
(log / "argv-owed.json").write_text(json.dumps(sys.argv[1:]))
(log / "owed-env.json").write_text(json.dumps({
    "jwt_is_run_bearer": os.environ.get("COORD_DEVICE_JWT") == os.environ["FAKE_TOKEN"],
    "coord_http_url": os.environ.get("COORD_HTTP_URL")}))
with open(log / "owed-runs", "a") as runs:
    runs.write("ran\n")
ap = argparse.ArgumentParser()
ap.add_argument("snapshot_dir")
for a in ("--out", "--as-of", "--coord", "--script-commit", "--rows", "--workers"):
    ap.add_argument(a)
a = ap.parse_args()
assert (Path(a.snapshot_dir) / "manifest.json").is_file()
if os.environ.get("FAKE_OWED_EXIT"):
    sys.exit(int(os.environ["FAKE_OWED_EXIT"]))
if os.environ.get("FAKE_OWED_SLEEP"):
    (log / "owed-pid").write_text(str(os.getpid()))
    import time
    time.sleep(float(os.environ["FAKE_OWED_SLEEP"]))
out = Path(a.out)
if os.environ.get("FAKE_OWED_DIR"):  # an owed "file" run.py cannot hash: its labels step faults
    out.mkdir()
    Path(str(out) + ".meta.json").write_text('{"sha256": "0"}')
    sys.exit(0)
rows = [{"intervention_id": "00000001-0000-4000-8000-000000000001", "row_verdict": "stranded"},
        {"intervention_id": "00000002-0000-4000-8000-000000000002", "row_verdict": "clear"}]
out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
meta = {"sha256": "f" * 64 if os.environ.get("FAKE_OWED_BADMETA") else hashlib.sha256(out.read_bytes()).hexdigest(),
        "rows": 2,
        "row_verdicts": {"stranded": 1, "clear": 1, "unknown": 0}}
Path(str(out) + ".meta.json").write_text(json.dumps(meta, sort_keys=True) + "\n")
'''

RECALL = r'''
import argparse, json, os, sys
from pathlib import Path
log = Path(os.environ["FAKE_LOG"])
(log / "argv-recall.json").write_text(json.dumps(sys.argv[1:]))
(log / "recall-env").write_text("jwt" if os.environ.get("COORD_DEVICE_JWT") else "no-jwt")
ap = argparse.ArgumentParser()
ap.add_argument("snapshot_dir")
for a in ("--out", "--script-commit", "--operator-caught", "--operator-caught-unavailable", "--owed"):
    ap.add_argument(a)
a = ap.parse_args()
if os.environ.get("FAKE_RECALL_EXIT"):
    (Path(a.out) / "recall.json").write_text("partial")
    sys.exit(int(os.environ["FAKE_RECALL_EXIT"]))
(Path(a.out) / "recall.json").write_text(json.dumps({"owed": a.owed is not None}) + "\n")
(Path(a.out) / "recall.md").write_text("## recall\n")
'''
TOUCH = r'''
import argparse, hashlib, json, os, sys
from pathlib import Path
log = Path(os.environ["FAKE_LOG"])
(log / "argv-touch.json").write_text(json.dumps(sys.argv[1:]))
(log / "touch-env.json").write_text(json.dumps({
    "jwt_is_run_bearer": os.environ.get("COORD_DEVICE_JWT") == os.environ["FAKE_TOKEN"],
    "tenant": os.environ.get("QONTINUI_TENANT_ID"), "coord_http_url": os.environ.get("COORD_HTTP_URL")}))
ap = argparse.ArgumentParser()
ap.add_argument("snapshot_dir")
for a in ("--out", "--inputs-out", "--as-of", "--coord", "--script-commit", "--operator-caught",
          "--operator-caught-unavailable", "--prev-touch", "--prev-touch-unavailable", "--github-login"):
    ap.add_argument(a)
a = ap.parse_args()
assert (Path(a.snapshot_dir) / "manifest.json").is_file()
if a.prev_touch:
    (log / "touch-prev.json").write_bytes(Path(a.prev_touch).read_bytes())
if os.environ.get("FAKE_TOUCH_SLEEP"):
    (log / "touch-pid").write_text(str(os.getpid()))
    import time
    time.sleep(float(os.environ["FAKE_TOUCH_SLEEP"]))
inputs, out = Path(a.inputs_out), Path(a.out)
inputs.write_text('{"schema": "horizon-operator-inputs/1"}\n')
if os.environ.get("FAKE_TOUCH_EXIT"):
    out.write_text("partial")
    sys.exit(int(os.environ["FAKE_TOUCH_EXIT"]))
sha = "0" * 64 if os.environ.get("FAKE_TOUCH_BADSHA") else hashlib.sha256(inputs.read_bytes()).hexdigest()
doc = {"schema": "horizon-touch/1", "label": "floor", "operator_inputs_sha256": sha,
       "headline": {"human_inputs": 1219, "emitting_devices": 4, "devices_with_live_sessions": 6},
       "validation": {"seen": 0, "unread": 0, "reference": 7}, "trend": {"pending_operator_questions": 73},
       "reads": {"answered": 10, "failed": {}}}
if os.environ.get("FAKE_TOUCH_UNREAD"):
    doc["headline"]["human_inputs"] = None
out.write_text(json.dumps(doc, sort_keys=True) + "\n")
'''
OPERATOR_CAUGHT = '{"schema": "horizon-operator-caught/1", "rows": []}\n'
RETROSPECTIVE = json.dumps({"p": 0.4, "nominal_rate": 0.05, "decision": {
    "verdict": "placebo-failed", "placebo_passes": False, "field_credit_assignment": "not built"}})


class McpStub:
    """coord's POST /mcp, answering coord_post_finding."""

    def __init__(self, status: int = 200):
        self.calls: list[dict] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def parse_request(self):
                # coord's edge (Cloudflare) answers urllib's default client name 403, error 1010, on every route.
                if not super().parse_request():
                    return False
                if self.headers.get("User-Agent", "").startswith("Python-urllib"):
                    self.send_error(403, "error code: 1010")
                    return False
                return True

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.calls.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                reply = {"jsonrpc": "2.0", "id": body.get("id"), "result": {
                    "content": [], "isError": False,
                    "structuredContent": {"finding": {"finding_id": FINDING_ID}}}}
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()


@pytest.fixture
def world(tmp_path):
    if sys.platform == "win32":
        pytest.skip("weekly/run.py refuses native Windows; NOT RUN")
    e = tmp_path / "evals"
    write(e / ".gitignore", "__pycache__/\n")
    (e / "weekly").mkdir(parents=True)
    shutil.copyfile(RUN_PY, e / "weekly" / "run.py")
    shutil.copyfile(RESUME_PY, e / "weekly" / "resume.py")
    write(e / "weekly" / "snapshot.py", SNAPSHOT)
    write(e / "tests" / "snapshot_fixes.py", SUITE)
    write(e / "tests" / "snapshot_ledger.py", SUITE)
    write(e / "pins" / "__init__.py", "")
    write(e / "pins" / "ratified.py", RATIFIED)
    write(e / "horizon" / "__init__.py", "")
    write(e / "horizon" / "compute.py", COMPUTE)
    write(e / "labels" / "__init__.py", "")
    write(e / "labels" / "owed.py", OWED)
    write(e / "labels" / "recall.py", RECALL)
    write(e / "labels" / "touch.py", TOUCH)
    git("init", "-q", cwd=e)
    git("add", "-A", cwd=e)
    git("commit", "-qm", "fake evals", cwd=e)

    c = tmp_path / "ccfg"
    write(c / "scripts" / "lib" / "coord-tenant-credential.sh", CTC_LIB)
    write(c / "scripts" / "lib" / "pinned-read.sh", PINNED_READ, 0o755)

    seed = tmp_path / "seed"
    write(seed / "ledgers" / "horizon" / "STATUS.md", f"""
        # Horizon programme status
        snapshot: 2026-12-09 manifest={__import__('hashlib').sha256(PREV_MANIFEST).hexdigest()} prev=none rows=1
        chain: 1 snapshots, verified 2026-12-09T12:43:26Z
        table: 2026-12-09 script={'1' * 40} manifest={'2' * 64} pins="ratified in session, not recorded in coord" drift=3
        """)
    (seed / "ledgers" / "horizon" / "snapshots" / "2026-12-09").mkdir(parents=True)
    write(seed / "ledgers" / "horizon" / "recall" / "operator-caught.json", OPERATOR_CAUGHT)
    write(seed / "ledgers" / "horizon" / "retrospective" / "result.json", RETROSPECTIVE)
    (seed / "ledgers" / "horizon" / "snapshots" / "2026-12-09" / "manifest.json").write_bytes(PREV_MANIFEST)
    git("init", "-q", cwd=seed)
    git("add", "-A", cwd=seed)
    git("commit", "-qm", "seed", cwd=seed)
    origin = tmp_path / "origin.git"
    git("clone", "-q", "--bare", str(seed), str(origin), cwd=tmp_path)
    d = tmp_path / "dev-notes"
    git("clone", "-q", str(origin), str(d), cwd=tmp_path)
    prev_manifest = tmp_path / "prev-manifest.json"
    prev_manifest.write_bytes(PREV_MANIFEST)

    log = tmp_path / "log"
    log.mkdir()
    stub = McpStub()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FAKE_", "QONTINUI_", "COORD_", "CTC_"))}
    env.update(FAKE_LOG=str(log), FAKE_TOKEN=TOKEN, FAKE_TENANT=TENANT, FAKE_CTC_STATE="proven",
               FAKE_PREV_MANIFEST=str(prev_manifest), FAKE_TAKEN_STARTED=TAKEN_STARTED, FAKE_CHAIN_STAMP="2027-01-04T07:00:00.000001Z")
    w = {"e": e, "c": c, "d": d, "origin": origin, "log": log, "stub": stub, "env": env,
         "scratch": tmp_path / "scratch", "tmp": tmp_path}
    yield w
    stub.close()


def argv_of(w, *extra, date="2027-01-04", coord=True):
    return [sys.executable, "-I", str(w["e"] / "weekly" / "run.py"), "--dev-notes", str(w["d"]), "--ccfg",
            str(w["c"]), "--scratch", str(w["scratch"]), "--date", date,
            *(["--coord", w["stub"].url] if coord else []), *extra]


def run(w, *extra, date="2027-01-04", coord=True, **env):
    p = subprocess.run(argv_of(w, *extra, date=date, coord=coord), env={**w["env"], **env}, capture_output=True,
                       text=True, timeout=120)
    return p


def last_line(p) -> str:
    return p.stdout.strip().splitlines()[-1]


def assert_bearer_nowhere(w, p):
    assert TOKEN not in p.stdout and TOKEN not in p.stderr
    assert SIG not in p.stdout and SIG not in p.stderr
    if w["scratch"].exists():
        for f in w["scratch"].rglob("*"):
            if f.is_file():
                assert SIG.encode() not in f.read_bytes(), f"bearer written to {f}"


def ctc_tmp_gone(w):
    lines = (w["log"] / "ctc_called").read_text().splitlines()
    tmp, mode = lines[-1].split()
    assert mode == "700"
    assert not Path(tmp).exists(), "CTC_TMP survived the run"


# --- the tests ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("state", ["refuted", "unknown"])
def test_owner_not_proven_takes_no_snapshot_and_posts_the_reason(world, state):
    p = run(world, FAKE_CTC_STATE=state, FAKE_POST_TENANT=POST_TENANT)
    assert p.returncode == 3, p.stdout + p.stderr
    assert last_line(p).startswith(f"RUN: STOPPED owner-tenant {state}")
    assert FINDING_ID in last_line(p)
    assert not (world["log"] / "took").exists()
    assert not list(world["log"].glob("suite-*"))
    [call] = world["stub"].calls
    assert call["path"] == "/mcp" and call["auth"] == f"Bearer {TOKEN}"
    args = call["body"]["params"]["arguments"]
    assert call["body"]["params"]["name"] == "coord_post_finding"
    assert args["topic"] == "factory-horizon" and args["repo"] == "qontinui/qontinui-dev-notes"
    assert f"CTC_STATE={state}" in args["body"] and f"fake note: state {state}" in args["body"]
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["owner"]["state"] == state and report["findings"][0]["finding_id"] == FINDING_ID
    assert report["outcome"]["exit"] == 3
    assert_bearer_nowhere(world, p)
    ctc_tmp_gone(world)


def test_owner_unknown_with_no_bearer_to_post_prints_the_finding(world):
    p = run(world, FAKE_CTC_STATE="unknown")
    assert p.returncode == 4, p.stdout + p.stderr
    assert last_line(p).startswith("RUN: STOPPED owner-tenant unknown") and "NOT" in last_line(p)
    assert "FINDING (not posted" in p.stdout and "CTC_STATE=unknown" in p.stdout
    assert world["stub"].calls == []
    assert not (world["log"] / "took").exists()
    assert_bearer_nowhere(world, p)


def test_owner_refuted_and_a_failing_door_prints_the_finding(world):
    world["stub"].close()
    world["stub"] = McpStub(status=500)
    p = run(world, FAKE_CTC_STATE="refuted", FAKE_POST_TENANT=POST_TENANT)
    assert p.returncode == 4, p.stdout + p.stderr
    assert "answered HTTP 500" in p.stdout and "FINDING (not posted" in p.stdout
    assert not (world["log"] / "took").exists()
    assert_bearer_nowhere(world, p)


@pytest.mark.parametrize("resume", [False, True])
def test_native_windows_is_refused_by_name_before_anything_is_read(monkeypatch, resume):
    """`bash` on native Windows is WSL's: the credential library cannot be sourced, which read as an unknown owner."""
    spec = importlib.util.spec_from_file_location("horizon_weekly_run", ROOT / "weekly" / "run.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    run = object.__new__(module.Run)  # no __init__: a refusal that comes first needs no other state
    run.args = argparse.Namespace(resume=resume)

    class Reached(Exception):
        pass

    def reached(self):
        raise Reached

    monkeypatch.setattr(module.Run, "check_evals", reached)
    monkeypatch.setattr(module.Run, "execute_resume", reached)
    monkeypatch.setattr(module.sys, "platform", "win32")
    with pytest.raises(module.Stop) as stop:
        run.execute()
    assert stop.value.code == 2 and stop.value.line.startswith("RUN: REFUSED native Windows")
    monkeypatch.setattr(module.sys, "platform", "linux")
    with pytest.raises(Reached):
        run.execute()


def test_dirty_evaluator_tree_is_refused_before_any_read(world):
    (world["e"] / "horizon" / "compute.py").write_text("# edited\n")
    p = run(world)
    assert p.returncode == 2, p.stdout + p.stderr
    assert last_line(p).startswith("RUN: REFUSED the evaluator tree is not clean")
    assert not (world["log"] / "ctc_called").exists()


def test_untracked_file_in_evaluator_tree_is_refused(world):
    (world["e"] / "weekly" / "extra.py").write_text("x = 1\n")
    p = run(world)
    assert p.returncode == 2 and "not clean" in last_line(p)


def test_non_empty_scratch_is_refused(world):
    world["scratch"].mkdir()
    (world["scratch"] / "old").write_text("x")
    p = run(world)
    assert p.returncode == 2 and "--scratch" in last_line(p)


@pytest.mark.parametrize("suite", ["snapshot_fixes.py", "snapshot_ledger.py"])
def test_suite_failure_stops_before_take(world, suite):
    p = run(world, FAKE_SUITE_FAIL=suite)
    assert p.returncode == 6, p.stdout + p.stderr
    assert last_line(p).startswith(f"RUN: STOPPED suite failed tests/{suite}")
    assert not (world["log"] / "took").exists()
    assert_bearer_nowhere(world, p)
    ctc_tmp_gone(world)


def test_take_unknown_stops_with_nothing_to_publish(world):
    p = run(world, FAKE_TAKE_EXIT="3")
    assert p.returncode == 7 and last_line(p).startswith("RUN: UNKNOWN take exited 3")
    assert "PUBLISH" not in p.stdout


def test_happy_path_prints_the_publish_plan_and_the_gate_pair(world):
    p = run(world, "--work-unit-id", "01234567-89ab-4def-8123-456789abcdef")
    assert p.returncode == 0, p.stdout + p.stderr
    assert last_line(p).startswith("RUN: ok 2027-01-04 snapshot manifest=")
    evals_head = git("rev-parse", "HEAD", cwd=world["e"])
    r = git("rev-parse", "refs/remotes/origin/main", cwd=world["d"])
    took = json.loads((world["log"] / "took").read_text())
    assert took == {"jwt_is_run_bearer": True, "tenant": TENANT, "prev_ref": r, "procedure_commit": evals_head,
                    "phase": "4", "coord_http_url": world["stub"].url,
                    "plan_library_api_url": "https://api.qontinui.io"}
    # the suites ran without the credential
    assert {f.read_text() for f in world["log"].glob("suite-*")} == {"no-jwt"}

    report = json.loads((world["scratch"] / "run.json").read_text())
    blob = git("rev-parse", f"{r}:ledgers/horizon/STATUS.md", cwd=world["d"])
    files = {f["path"]: f for f in report["publish"]["files"]}
    assert files["ledgers/horizon/STATUS.md"]["based_on"] == blob
    assert f"--based-on ledgers/horizon/STATUS.md={blob}" in p.stdout
    for rel in ("snapshots/2027-01-04/manifest.json", "snapshots/2027-01-04/work-units.jsonl.gz",
                "tables/2027-01-04/table.md", "tables/2027-01-04/table.json", "tables/2027-01-04/pins.json",
                "tables/2027-01-04/recall.json", "tables/2027-01-04/recall.md", "owed/2027-01-04.jsonl",
                "owed/2027-01-04.jsonl.meta.json", "touch/2027-01-04.json", "touch/2027-01-04.operator-inputs.json"):
        assert files[f"ledgers/horizon/{rel}"]["based_on"] == "new"
    assert len(files) == 12
    manifest_sha = report["publish"]["table_line"].split("manifest=")[1].split()[0]
    line = report["publish"]["table_line"]
    assert re.fullmatch(rf'table: 2027-01-04 script={evals_head} manifest=[0-9a-f]{{64}} '
                        r'pins="ratified in session, not recorded in coord" drift=3', line)
    status = (world["scratch"] / "publish" / "STATUS.md").read_text()
    owed_sha = files["ledgers/horizon/owed/2027-01-04.jsonl"]["sha256"]
    owed_line = report["publish"]["owed_line"]
    assert owed_line == (f"owed: 2027-01-04 sha256={owed_sha} manifest={manifest_sha} script={evals_head} rows=2 "
                         "stranded=1 clear=1 unknown=0")
    touch_sha = files["ledgers/horizon/touch/2027-01-04.json"]["sha256"]
    inputs_sha = files["ledgers/horizon/touch/2027-01-04.operator-inputs.json"]["sha256"]
    touch_line = report["publish"]["touch_line"]
    assert touch_line == (f"touch: 2027-01-04 sha256={touch_sha} inputs={inputs_sha} manifest={manifest_sha} "
                          f"script={evals_head} label=floor human=1219 emitting=4/6 seen=0/7 unread=0")
    assert status.endswith(line + "\n" + owed_line + "\n" + touch_line + "\n")
    assert f"snapshot: 2027-01-04 manifest={manifest_sha}" in status
    assert "plumbing-push.sh" in p.stdout

    # the labels: owed under the run's bearer and coord, recall offline with the frozen list read at R
    assert report["labels"]["owed"] == "ok" and report["labels"]["recall"] == "ok"
    assert report["labels"]["operator_caught"]["state"] == "FOUND"
    assert json.loads((world["log"] / "owed-env.json").read_text()) == {
        "jwt_is_run_bearer": True, "coord_http_url": world["stub"].url}
    assert (world["log"] / "recall-env").read_text() == "no-jwt"
    owed_argv = json.loads((world["log"] / "argv-owed.json").read_text())
    assert owed_argv[owed_argv.index("--as-of") + 1] == report["started_at"]
    assert owed_argv[owed_argv.index("--script-commit") + 1] == evals_head
    recall_argv = json.loads((world["log"] / "argv-recall.json").read_text())
    assert recall_argv[recall_argv.index("--owed") + 1] == str(world["scratch"] / "owed" / "2027-01-04.jsonl")
    assert recall_argv[recall_argv.index("--operator-caught") + 1] == str(world["scratch"] / "operator-caught.json")
    # the touch series: under the run's bearer, the frozen list read at R, no earlier touch file at R
    assert report["labels"]["touch"] == "ok" and report["labels"]["touch_detail"]["label"] == "floor"
    assert json.loads((world["log"] / "touch-env.json").read_text()) == {
        "jwt_is_run_bearer": True, "tenant": TENANT, "coord_http_url": world["stub"].url}
    touch_argv = json.loads((world["log"] / "argv-touch.json").read_text())
    # the week ends at the manifest's taken.started (whole seconds), as the gates' since does, not at this run's start
    assert touch_argv[touch_argv.index("--as-of") + 1] == "2027-01-04T06:00:01Z" != report["started_at"]
    assert report["labels"]["touch_as_of_source"] == "manifest.taken.started"
    assert touch_argv[touch_argv.index("--script-commit") + 1] == evals_head
    assert touch_argv[touch_argv.index("--out") + 1] == str(world["scratch"] / "touch" / "2027-01-04.json")
    assert touch_argv[touch_argv.index("--inputs-out") + 1] == str(
        world["scratch"] / "touch" / "2027-01-04.operator-inputs.json")
    assert touch_argv[touch_argv.index("--operator-caught") + 1] == str(
        world["scratch"] / "operator-caught.touch.json")
    assert touch_argv[touch_argv.index("--prev-touch-unavailable") + 1].startswith(
        "no ledgers/horizon/touch/ at qontinui-dev-notes ")
    assert last_line(p).endswith("; labels owed=ok recall=ok touch=ok")

    gates = report["gates"]["register"]
    assert [g["phase_name"] for g in gates] == ["Phase 4 weekly work 2", "Phase 4 weekly check 2"]
    assert [g["predicate"]["duration_secs"] for g in gates] == [7 * 86400, 9 * 86400]
    assert all(g["predicate"]["kind"] == "time_elapsed" for g in gates)
    assert gates[0]["continuation"] == {"action": "run_skill", "skill": "implement-phase", "args": [
        "2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve", "Phase 4"]}
    assert gates[1]["continuation"]["args"][-1] == "check 2"
    assert all(g["work_unit_id"] == "01234567-89ab-4def-8123-456789abcdef" for g in gates)
    assert "Phase 4 weekly work 2" in p.stdout and "Phase 4 weekly check 2" in p.stdout
    # the first table of 2027-01: the month's page is part of the plan
    assert report["monthly_page"]["first_run_of_month"] is True and "MONTHLY PAGE" in p.stdout
    # ... and carries the retrospective's result read at R, where page_body looks for it
    assert report["monthly_page"]["retrospective"] == "FOUND"
    from horizon import publish
    assert "- **Verdict:** placebo-failed, p 0.4000 " in publish.page_body(Path(report["monthly_page"]["command"][3]))
    assert report["pins"]["door_answered"] is True
    assert world["stub"].calls == []  # nothing written to coord
    assert_bearer_nowhere(world, p)
    ctc_tmp_gone(world)


def test_a_later_run_in_the_month_publishes_no_page_and_week_overrides(world):
    p = run(world, "--week", "5", date="2026-12-16")
    assert p.returncode == 0, p.stdout + p.stderr
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["monthly_page"]["first_run_of_month"] is False and "MONTHLY PAGE" not in p.stdout
    assert [g["phase_name"] for g in report["gates"]["register"]] == ["Phase 4 weekly work 6",
                                                                      "Phase 4 weekly check 6"]


def test_no_door_answered_is_reported_distinctly_and_withholds_the_table(world):
    p = run(world, FAKE_DOOR="dead")
    assert p.returncode == 9, p.stdout + p.stderr
    assert last_line(p).startswith("RUN: PARTIAL pins no door answered -- https://x/mcp answered HTTP 503")
    assert "NO DOOR ANSWERED" in p.stdout
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["publish"]["table_withheld"] is True and report["publish"]["table_line"] is None
    assert not any("tables/" in f["path"] for f in report["publish"]["files"])
    [call] = world["stub"].calls
    assert "no door answered" in call["body"]["params"]["arguments"]["title"]
    assert_bearer_nowhere(world, p)


def test_until_owner_is_a_probe(world):
    p = run(world, "--until", "owner")
    assert p.returncode == 11 and last_line(p).startswith(f"RUN: ok until=owner -- tenant {TENANT}")
    assert not (world["log"] / "took").exists()
    assert_bearer_nowhere(world, p)


# --- review fixes ---------------------------------------------------------------------------------------------

def test_ambient_coord_and_api_urls_never_reach_take(world):
    """The bearer goes only to the coord the owner was resolved against and the --api the run was given."""
    ambient = {"COORD_HTTP_URL": "https://coord.ambient.invalid", "PLAN_LIBRARY_API_URL": "https://api.ambient.invalid"}
    p = run(world, coord=False, **ambient)
    assert p.returncode == 0, p.stdout + p.stderr
    took = json.loads((world["log"] / "took").read_text())
    assert took["coord_http_url"] == "https://coord.qontinui.io"
    assert took["plan_library_api_url"] == "https://api.qontinui.io"
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["coord"] == "https://coord.qontinui.io" and report["plan_library_api"] == "https://api.qontinui.io"


def test_api_flag_is_handed_to_take_and_recorded(world):
    p = run(world, "--api", "https://api.example.test:8443/", PLAN_LIBRARY_API_URL="https://api.ambient.invalid")
    assert p.returncode == 0, p.stdout + p.stderr
    took = json.loads((world["log"] / "took").read_text())
    assert took["coord_http_url"] == world["stub"].url
    assert took["plan_library_api_url"] == "https://api.example.test:8443"
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["plan_library_api"] == "https://api.example.test:8443"


@pytest.mark.parametrize("api", ["http://api.qontinui.io", "http://127.0.0.1:8000", "https://api.qontinui.io/v1",
                                 "https://u:p@api.qontinui.io", "https://api.qontinui.io?x=1"])
def test_an_api_that_is_not_https_host_port_is_refused(world, api):
    p = run(world, "--api", api)
    assert p.returncode == 2 and last_line(p).startswith("RUN: REFUSED --api"), p.stdout
    assert not (world["log"] / "ctc_called").exists()


def test_run_and_snapshot_hold_the_same_api_rule():
    import importlib
    run_mod = importlib.import_module("weekly.run")
    snap = importlib.import_module("weekly.snapshot")
    for base in ("https://api.qontinui.io", "https://api.qontinui.io/", "https://h:8443", "http://api.qontinui.io",
                 "https://h/x", "https://u@h", "https://h?q", "https://h#f", "https://h:0", "https://h:99999",
                 "ftp://h", "https://", "https://[::1"):
        assert (run_mod.api_base_problem(base) is None) == (snap.coord_base_problem(base) is None), base


def test_an_internal_fault_after_status_is_unknown_and_keeps_the_snapshot_plan(world):
    """pins.json that is not UTF-8 JSON is an internal fault (exit 1), never a usage REFUSED (exit 2)."""
    p = run(world, FAKE_PINS_GARBAGE="1")
    assert p.returncode == 1, p.stdout + p.stderr
    line = last_line(p)
    assert line.startswith("RUN: UNKNOWN internal fault UnicodeDecodeError")
    assert "publishable, table withheld" in line
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["outcome"]["exit"] == 1
    assert report["publish"]["table_withheld"] is True and report["publish"]["table_line"] is None
    assert not any("tables/" in f["path"] for f in report["publish"]["files"])
    assert "PUBLISH" in p.stdout
    assert_bearer_nowhere(world, p)
    ctc_tmp_gone(world)


def test_an_internal_fault_before_take_has_nothing_to_publish(world):
    # take exits 0 and writes no manifest: reading it is an internal fault before status, so nothing is publishable.
    (world["e"] / "weekly" / "snapshot.py").write_text("raise SystemExit(0)\n")
    git("commit", "-qam", "take writes nothing", cwd=world["e"])
    p = run(world)
    assert p.returncode == 1, p.stdout + p.stderr
    assert last_line(p).startswith("RUN: UNKNOWN internal fault FileNotFoundError")
    assert last_line(p).endswith("; nothing to publish") and "PUBLISH" not in p.stdout
    ctc_tmp_gone(world)


@pytest.mark.parametrize("sig", ["SIGTERM", "SIGINT"])
def test_a_signal_mid_run_removes_ctc_tmp(world, sig):
    import signal
    import time
    proc = subprocess.Popen(argv_of(world), env={**world["env"], "FAKE_SUITE_SLEEP": "60"},
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 60
        while not (world["log"] / "suite-sleeping").exists():
            assert proc.poll() is None and time.monotonic() < deadline, "the run never reached the suite"
            time.sleep(0.1)
        proc.send_signal(getattr(signal, sig))
        out, err = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 1, out + err
    assert out.strip().splitlines()[-1] == f"RUN: UNKNOWN interrupted by {sig}; nothing to publish"
    assert json.loads((world["scratch"] / "run.json").read_text())["outcome"]["exit"] == 1
    ctc_tmp_gone(world)


def test_the_default_work_unit_is_printed_as_a_default_to_verify(world):
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    plan = "2026-12-07-nothing-measures-whether-the-factory-improves-its-own-ability-to-improve"
    assert (f"work unit 1313f4f9-1b53-4292-9065-9205dfc5ed41 (default; verify with coord_work_unit_list "
            f"slug_prefix={plan})") in p.stdout
    assert json.loads((world["scratch"] / "run.json").read_text())["gates"]["work_unit_source"] == "default"


class _Parsed(Exception):
    pass


def test_every_child_argv_parses_under_the_real_parser(world, monkeypatch):
    """The fakes accept any argv; the real parsers must accept the argv run.py actually builds."""
    import argparse
    import importlib
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    report = json.loads((world["scratch"] / "run.json").read_text())
    publish = report["monthly_page"]["command"]
    assert publish[1:3] == ["-m", "horizon.publish"]
    argvs = {
        "take": ("weekly.snapshot", json.loads((world["log"] / "argv-take.json").read_text())),
        "status": ("weekly.snapshot", json.loads((world["log"] / "argv-status.json").read_text())),
        "scan": ("weekly.snapshot", json.loads((world["log"] / "argv-scan.json").read_text())),
        "pins": ("pins.ratified", json.loads((world["log"] / "argv-pins.json").read_text())),
        "compute": ("horizon.compute", json.loads((world["log"] / "argv-compute.json").read_text())),
        "owed": ("labels.owed", json.loads((world["log"] / "argv-owed.json").read_text())),
        "recall": ("labels.recall", json.loads((world["log"] / "argv-recall.json").read_text())),
        "touch": ("labels.touch", json.loads((world["log"] / "argv-touch.json").read_text())),
        "publish": ("horizon.publish", publish[3:]),
    }
    original = argparse.ArgumentParser.parse_args
    parsed = {}

    def stop_after_parse(self, args=None, namespace=None):
        parsed[current] = original(self, args, namespace)
        raise _Parsed()

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", stop_after_parse)
    for current, (module, argv) in argvs.items():
        mod = importlib.import_module(module)
        try:
            if module == "weekly.snapshot":
                monkeypatch.setattr(sys, "argv", ["snapshot.py", *argv])
                mod.main()
            else:
                mod.main(argv)
        except _Parsed:
            pass
        except SystemExit as exc:
            pytest.fail(f"{current}: the real {module} parser refused {argv}: exit {exc.code}")
        assert current in parsed, f"{current}: {module}.main returned before parsing"
    assert parsed["take"].cmd == "take" and parsed["status"].cmd == "status"


def test_every_file_the_plan_puts_and_its_message_are_scanned_for_addresses(world):
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    argv = json.loads((world["log"] / "argv-scan.json").read_text())
    scanned = {argv[i + 1] for i, a in enumerate(argv) if a == "--file"}
    command = json.loads((world["scratch"] / "run.json").read_text())["publish"]["command"]
    puts = {command[i + 1] for i, a in enumerate(command) if a == "--put"}
    message = command[command.index("--message-file") + 1]
    assert len(puts) > 5 and scanned == puts | {f"commit-message.txt={message}"}
    assert argv[argv.index("--ref") + 1] == json.loads((world["log"] / "took").read_text())["prev_ref"]


@pytest.mark.parametrize("code, said", [("1", "refuses an e-mail address"), ("2", "did not run (exit 2)")])
def test_no_plan_is_printed_when_the_scan_does_not_pass(world, code, said):
    p = run(world, FAKE_SCAN_EXIT=code)
    assert p.returncode == 13, p.stdout + p.stderr
    assert last_line(p).startswith("RUN: STOPPED addresses") and said in last_line(p)
    assert "plumbing-push.sh" not in p.stdout
    assert json.loads((world["scratch"] / "run.json").read_text())["publish"] is None


# --- the labels (plan Phase 7) ----------------------------------------------------------------------------------

def test_a_failing_owed_check_is_not_fatal_and_is_not_published(world):
    p = run(world, FAKE_OWED_EXIT="1")
    assert p.returncode == 0, p.stdout + p.stderr
    assert last_line(p).startswith("RUN: ok 2027-01-04 snapshot manifest=")
    assert last_line(p).endswith("; labels owed=error recall=ok touch=ok (not fatal; run.json labels says why)")
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["owed"] == "error: labels.owed exited 1" and report["labels"]["recall"] == "ok"
    paths = [f["path"] for f in report["publish"]["files"]]
    assert not any("/owed/" in x for x in paths) and report["publish"]["owed_line"] is None
    assert "ledgers/horizon/tables/2027-01-04/recall.json" in paths
    assert "--owed" not in json.loads((world["log"] / "argv-recall.json").read_text())
    assert "owed:" not in (world["scratch"] / "publish" / "STATUS.md").read_text()


def test_a_failing_recall_is_not_fatal_and_leaves_no_partial_file(world):
    p = run(world, FAKE_RECALL_EXIT="1")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "labels owed=ok recall=error" in last_line(p)
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert not any("recall" in f["path"] for f in report["publish"]["files"])
    assert not (world["scratch"] / "tables" / "2027-01-04" / "recall.json").exists()
    assert any("/owed/" in f["path"] for f in report["publish"]["files"])


def test_a_missing_operator_caught_file_runs_recall_without_it(world):
    clone = world["tmp"] / "pusher"
    git("clone", "-q", str(world["origin"]), str(clone), cwd=world["tmp"])
    git("rm", "-q", "ledgers/horizon/recall/operator-caught.json", cwd=clone)
    git("rm", "-q", "ledgers/horizon/retrospective/result.json", cwd=clone)
    git("commit", "-qm", "drop", cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["operator_caught"]["state"] == "MISSING_AT_REF"
    argv = json.loads((world["log"] / "argv-recall.json").read_text())
    assert "--operator-caught" not in argv
    assert argv[argv.index("--operator-caught-unavailable") + 1].startswith(
        "MISSING_AT_REF: ledgers/horizon/recall/operator-caught.json is not at qontinui-dev-notes ")
    assert report["labels"]["recall"] == "ok"
    assert report["monthly_page"]["retrospective"] == "MISSING_AT_REF"  # nor a retrospective: the page has no section


@pytest.mark.parametrize(("code", "state"), [(0, "FOUND"), (1, "MISSING_AT_REF"), (2, "UNKNOWN: ")])
def test_the_retrospective_read_keeps_missing_and_unread_apart(tmp_path, code, state):
    r = object.__new__(importlib.import_module("weekly.run").Run)
    r.scratch, r.pinned_read, r.dev_notes, r.ref = tmp_path, "pinned-read.sh", tmp_path, "0" * 40

    def read(name, argv):
        if code == 0:
            Path(argv[-1]).write_text("{}")
        return subprocess.CompletedProcess(argv, code)
    r.run = read
    assert r.retrospective().startswith(state)
    assert (tmp_path / "retrospective" / "result.json").exists() is (code != 1)
    if code == 2:  # the page says so: an absent section would read as "no result exists"
        from horizon import publish
        table = tmp_path / "tables" / "2026-12-22" / "table.md"
        assert publish.retrospective_summary(table) == (
            "## Brief-version retrospective\n\nUNKNOWN: pinned-read.sh could not read "
            f"ledgers/horizon/retrospective/result.json at {'0' * 40} (exit 2).\n")


def test_no_labels_run_when_the_table_is_withheld(world):
    p = run(world, FAKE_DOOR="dead")
    assert p.returncode == 9
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"] is None and not (world["log"] / "argv-owed.json").exists()
    assert not (world["log"] / "argv-touch.json").exists()
    assert "labels" not in last_line(p)


def _owed_gone(world):
    """No owed file or meta is left in the scratch dir, so horizon.publish's page cannot count one."""
    from horizon import publish
    owed = world["scratch"] / "owed" / "2027-01-04.jsonl"
    assert not owed.exists() and not Path(str(owed) + ".meta.json").exists()
    assert publish.owed_summary(world["scratch"] / "tables" / "2027-01-04" / "table.md") is None


def test_an_owed_meta_that_does_not_name_the_files_sha256_drops_the_file(world):
    p = run(world, FAKE_OWED_BADMETA="1")
    assert p.returncode == 0, p.stdout + p.stderr
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["owed"] == "error: the owed file's .meta.json does not name its sha256"
    assert not any("/owed/" in f["path"] for f in report["publish"]["files"])
    assert "--owed" not in json.loads((world["log"] / "argv-recall.json").read_text())
    _owed_gone(world)


def test_a_fault_in_the_labels_step_drops_the_owed_file_and_is_not_fatal(world):
    p = run(world, FAKE_OWED_DIR="1")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "; labels owed=error recall=error touch=ok (not fatal" in last_line(p)
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["owed"].startswith("error: internal fault IsADirectoryError")
    assert not any("/owed/" in f["path"] or "recall" in f["path"] for f in report["publish"]["files"])
    assert any(f["path"].endswith("/table.json") for f in report["publish"]["files"])
    _owed_gone(world)


def test_a_hung_owed_check_is_killed_at_its_timeout(world):
    import time
    started = time.monotonic()
    p = run(world, "--owed-timeout", "2", FAKE_OWED_SLEEP="120")
    assert p.returncode == 0, p.stdout + p.stderr
    assert time.monotonic() - started < 60
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["owed"] == "error: labels.owed timed out"
    assert [s["exit"] for s in report["steps"] if s["step"] == "labels-owed"] == ["timeout"]
    pid = int((world["log"] / "owed-pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert report["labels"]["recall"] == "ok"
    _owed_gone(world)


# --- the operator-touch series (plan Phase 8) ---------------------------------------------------------------------

def _touch_gone(world):
    """No touch file is left in the scratch dir, so horizon.publish's page cannot show an unpublished series."""
    from horizon import publish
    d = world["scratch"] / "touch"
    assert not (d / "2027-01-04.json").exists() and not (d / "2027-01-04.operator-inputs.json").exists()
    assert publish.touch_summary(world["scratch"] / "tables" / "2027-01-04" / "table.md") is None


def _no_touch_published(report):
    assert not any("/touch/" in f["path"] for f in report["publish"]["files"]) and report["publish"]["touch_line"] is None


@pytest.mark.parametrize("env,error", [
    ({"FAKE_TOUCH_EXIT": "3"}, "error: labels.touch exited 3"),
    ({"FAKE_TOUCH_BADSHA": "1"}, "error: the touch series does not name its operator-inputs.json's sha256"),
])
def test_a_failing_touch_series_is_not_fatal_and_is_not_published(world, env, error):
    p = run(world, **env)
    assert p.returncode == 0, p.stdout + p.stderr
    assert last_line(p).endswith("; labels owed=ok recall=ok touch=error (not fatal; run.json labels says why)")
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["touch"] == error and "touch_detail" not in report["labels"]
    assert report["labels"]["owed"] == "ok" and report["labels"]["recall"] == "ok"
    _no_touch_published(report)
    assert "touch:" not in (world["scratch"] / "publish" / "STATUS.md").read_text()
    assert any("/owed/" in f["path"] for f in report["publish"]["files"])
    _touch_gone(world)


def test_an_unread_headline_is_unknown_on_the_status_line(world):
    p = run(world, FAKE_TOUCH_UNREAD="1")
    assert p.returncode == 0, p.stdout + p.stderr
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert " human=UNKNOWN " in report["publish"]["touch_line"]


def test_a_hung_touch_series_is_killed_at_its_timeout(world):
    import time
    started = time.monotonic()
    p = run(world, "--touch-timeout", "2", FAKE_TOUCH_SLEEP="120")
    assert p.returncode == 0, p.stdout + p.stderr
    assert time.monotonic() - started < 60
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["touch"] == "error: labels.touch timed out"
    assert [s["exit"] for s in report["steps"] if s["step"] == "labels-touch"] == ["timeout"]
    pid = int((world["log"] / "touch-pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    _no_touch_published(report)
    _touch_gone(world)


def test_the_newest_earlier_touch_file_at_r_is_the_baseline(world):
    clone = world["tmp"] / "pusher"
    git("clone", "-q", str(world["origin"]), str(clone), cwd=world["tmp"])
    for date, n in (("2026-12-21", 1), ("2026-12-28", 2), ("2027-01-11", 3)):  # the last is after the run: ignored
        write(clone / "ledgers" / "horizon" / "touch" / f"{date}.json", json.dumps({"n": n}) + "\n")
    write(clone / "ledgers" / "horizon" / "touch" / "2026-12-28.operator-inputs.json", "{}\n")
    git("add", "-A", cwd=clone)
    git("commit", "-qm", "touch", cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    argv = json.loads((world["log"] / "argv-touch.json").read_text())
    assert argv[argv.index("--prev-touch") + 1] == str(world["scratch"] / "touch-prev.json")
    assert json.loads((world["log"] / "touch-prev.json").read_text()) == {"n": 2}
    assert "--prev-touch-unavailable" not in argv


def test_a_missing_operator_caught_file_runs_touch_unvalidated(world):
    clone = world["tmp"] / "pusher"
    git("clone", "-q", str(world["origin"]), str(clone), cwd=world["tmp"])
    git("rm", "-q", "ledgers/horizon/recall/operator-caught.json", cwd=clone)
    git("commit", "-qm", "drop", cwd=clone)
    git("push", "-q", "origin", "main", cwd=clone)
    p = run(world)
    assert p.returncode == 0, p.stdout + p.stderr
    argv = json.loads((world["log"] / "argv-touch.json").read_text())
    assert "--operator-caught" not in argv
    assert argv[argv.index("--operator-caught-unavailable") + 1].startswith("MISSING_AT_REF: ")


def test_a_manifest_without_taken_started_ends_the_touch_week_at_the_run_start_and_says_so(world):
    p = run(world, FAKE_TAKEN_STARTED="not a time")
    report = json.loads((world["scratch"] / "run.json").read_text())
    assert report["labels"]["touch"] == "ok"
    touch_argv = json.loads((world["log"] / "argv-touch.json").read_text())
    assert report["labels"]["touch_as_of_source"].startswith("run.started (the manifest's taken.started is unreadable")
    assert touch_argv[touch_argv.index("--as-of") + 1] == report["started_at"]
    assert p.returncode == 0
